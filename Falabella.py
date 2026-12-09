import sys
import asyncio
import io
import json
import logging
import os
import random
import re
from typing import Any, Dict, List, Optional
import aiohttp
from bs4 import BeautifulSoup
from dotenv import load_dotenv
from playwright.async_api import async_playwright
from telegram import Bot
from telegram.constants import ParseMode
from telegram.request import HTTPXRequest

if sys.platform == 'win32':
    try:
        asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
    except Exception:
        pass

# ==========================================
# 1. CONFIGURACIÓN Y VARIABLES DE ENTORNO
# ==========================================
load_dotenv()

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "8919303478:AAGnkgWKRtckOQm4LCLRwFTZhcnKMdIHiOA")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "-1004492137661")
BASE_URL = "https://www.falabella.com.co/falabella-co/search?Ntt=ofertas&s=DERIVED_DISCOUNT_DESC"
HISTORY_FILE = "Falabella_publicados.json"
MIN_DISCOUNT_PERCENT = 50.0
MAX_SAFE_PAGES = 15
DELAY_MIN = 8
DELAY_MAX = 15

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/128.0.0.0 Safari/537.36"
    )
}

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")

# ==========================================
# 2. HISTORIAL Y UTILIDADES
# ==========================================
def clean_url_for_history(url: str) -> str:
    if not url:
        return ""
    return url.split("?")[0].split("#")[0].rstrip("/")


def convert_to_affiliate_link(original_url: str) -> str:
    base_url = clean_url_for_history(original_url)
    sep = "&" if "?" in base_url else "?"
    return f"{base_url}{sep}utm_source=afiliados&utm_medium=canal_ofertas"


def load_history() -> set:
    if os.path.exists(HISTORY_FILE):
        try:
            with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                return set(json.load(f))
        except Exception as e:
            logging.warning(f"Error leyendo {HISTORY_FILE}: {e}")
    return set()


def save_history(published_urls: set):
    try:
        with open(HISTORY_FILE, "w", encoding="utf-8") as f:
            json.dump(list(published_urls), f, indent=4)
    except Exception as e:
        logging.warning(f"Error guardando el historial: {e}")


async def download_image_bytes(session: aiohttp.ClientSession, image_url: str) -> Optional[io.BytesIO]:
    if not image_url or not image_url.startswith("http"):
        return None
    try:
        async with session.get(image_url, headers=HEADERS, timeout=15) as resp:
            if resp.status == 200:
                data = await resp.read()
                image_buffer = io.BytesIO(data)
                image_buffer.name = "product.jpg"
                return image_buffer
    except Exception as e:
        logging.warning(f"No se pudo descargar la imagen {image_url}: {e}")
    return None

# ==========================================
# 3. EXTRACCIÓN Y PARSEO DE JSON (__NEXT_DATA__)
# ==========================================
def extract_next_data(html_content: str) -> Optional[Dict[str, Any]]:
    soup = BeautifulSoup(html_content, "html.parser")
    script_tag = soup.find("script", id="__NEXT_DATA__")
    if not script_tag or not script_tag.string:
        return None
    try:
        return json.loads(script_tag.string)
    except json.JSONDecodeError as e:
        logging.error(f"Error al decodificar JSON de __NEXT_DATA__: {e}")
        return None


def _find_key_recursive(data: Any, target_key: str) -> Optional[Any]:
    if isinstance(data, dict):
        for key, value in data.items():
            if key == target_key and isinstance(value, list) and len(value) > 0:
                if isinstance(value[0], dict) and ("productId" in value[0] or "id" in value[0]):
                    return value
            result = _find_key_recursive(value, target_key)
            if result:
                return result
    elif isinstance(data, list):
        for item in data:
            result = _find_key_recursive(item, target_key)
            if result:
                return result
    return None


def get_products_from_json(next_data: Dict[str, Any]) -> List[Dict[str, Any]]:
    page_props = next_data.get("props", {}).get("pageProps", {})
    results = page_props.get("searchResult", {}).get("results", [])
    if not results:
        results = page_props.get("results", [])
    if not results:
        results = _find_key_recursive(page_props, "results") or []
    return results if isinstance(results, list) else []


def _clean_price_value(val: Any) -> Optional[float]:
    if isinstance(val, list) and len(val) > 0:
        val = val[0]
    if not val:
        return None
    clean_str = re.sub(r"[^\d]", "", str(val))
    return float(clean_str) if clean_str else None


def _extract_image_url(item: Dict[str, Any]) -> str:
    image_url = ""
    media_urls = item.get("mediaUrls")
    if isinstance(media_urls, list) and len(media_urls) > 0 and media_urls[0]:
        image_url = media_urls[0]
    if not image_url:
        multimedia = item.get("multimedia")
        if isinstance(multimedia, list) and len(multimedia) > 0:
            first_media = multimedia[0]
            if isinstance(first_media, dict):
                image_url = first_media.get("url") or first_media.get("src", "")
    if not image_url:
        image_url = item.get("imageUrl") or item.get("image") or ""

    if image_url:
        if image_url.startswith("//"):
            image_url = f"https:{image_url}"
        elif not image_url.startswith("http"):
            image_url = f"https://www.falabella.com.co{image_url}"
    return image_url


def parse_product_item(item: Dict[str, Any]) -> Dict[str, Any]:
    product_id = item.get("productId") or item.get("id", "")
    title = item.get("displayName") or item.get("title", "Sin título")
    url = item.get("url", "")
    if url and not url.startswith("http"):
        url = f"https://www.falabella.com.co{url}"

    prices_list = item.get("prices", [])
    parsed_prices = []
    explicit_discount = 0

    for price_info in prices_list:
        num_val = _clean_price_value(price_info.get("price"))
        if num_val is not None and num_val > 0:
            parsed_prices.append(num_val)

        discount_raw = price_info.get("discount")
        if discount_raw:
            disc_clean = re.sub(r"[^\d]", "", str(discount_raw))
            if disc_clean:
                explicit_discount = max(explicit_discount, int(disc_clean))

    normal_price = None
    offer_price = None
    if parsed_prices:
        offer_price = min(parsed_prices)
        max_price = max(parsed_prices)
        if max_price > offer_price:
            normal_price = max_price

    discount_percent = explicit_discount
    if not discount_percent and normal_price and offer_price:
        try:
            discount_percent = int(round(((normal_price - offer_price) / normal_price) * 100))
        except ZeroDivisionError:
            discount_percent = 0

    return {
        "id": product_id,
        "title": title,
        "url": url,
        "normal_price": f"{normal_price:,.0f}".replace(",", ".") if normal_price else None,
        "price": f"{offer_price:,.0f}".replace(",", ".") if offer_price else "0",
        "discount": float(discount_percent),
        "image": _extract_image_url(item)
    }


async def scrape_deals() -> list:
    deals = []
    seen_urls = set()

    logging.info(f"🔍 Escaneando Falabella con paginación dinámica (hasta {MAX_SAFE_PAGES} páginas)...")

    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=True,
            args=["--disable-blink-features=AutomationControlled", "--no-sandbox"]
        )
        context = await browser.new_context(
            user_agent=HEADERS["User-Agent"],
            viewport={"width": 1366, "height": 768},
            locale="es-CO"
        )
        page = await context.new_page()

        page_num = 1
        while page_num <= MAX_SAFE_PAGES:
            page_url = f"{BASE_URL}&page={page_num}" if page_num > 1 else BASE_URL
            logging.info(f"📄 Cargando página {page_num}: {page_url}")

            try:
                response = await page.goto(page_url, wait_until="domcontentloaded", timeout=60000)
                if response and response.status in (404, 500):
                    break

                try:
                    await page.wait_for_selector("script#__NEXT_DATA__", state="attached", timeout=15000)
                except Exception:
                    pass

                html_content = await page.content()
                next_data = extract_next_data(html_content)

                if not next_data:
                    break

                raw_products = get_products_from_json(next_data)
                if not raw_products:
                    break

                valid_discount_in_page = 0
                for item in raw_products:
                    try:
                        prod = parse_product_item(item)
                        clean_url = clean_url_for_history(prod["url"])

                        if clean_url in seen_urls:
                            continue

                        if prod["title"] and prod["url"] and prod["discount"] >= MIN_DISCOUNT_PERCENT:
                            seen_urls.add(clean_url)
                            deals.append(prod)
                            valid_discount_in_page += 1
                    except Exception:
                        continue

                if valid_discount_in_page == 0:
                    break

                page_num += 1
                await asyncio.sleep(1)

            except Exception as e:
                logging.error(f"❌ Error en la página {page_num}: {e}")
                break

        await browser.close()

    return deals

# ==========================================
# 4. PUBLICACIÓN EN WEB Y TELEGRAM
# ==========================================
async def main():
    published_urls = load_history()
    deals = await scrape_deals()
    
    total_encontradas = len(deals)
    print(f"\n📊 RESUMEN DE LA EJECUCIÓN:")
    print(f"👉 Total de promociones encontradas: {total_encontradas}")
    
    if total_encontradas == 0:
        print("ℹ️ No se encontraron ofertas que cumplan el criterio.")
        return

    # 🌐 1. REGISTRAR TODAS LAS OFERTAS ACTIVAS EN EL BLOG (SIN FILTRAR)
    try:
        import web_publisher
        for deal in deals:
            affiliate_url = convert_to_affiliate_link(deal["url"])
            web_publisher.publish_deal_to_web(
                comercio="Falabella",
                title=deal["title"],
                price=f"${deal['price']} COP",
                discount=int(deal["discount"]),
                url=affiliate_url,
                image=deal.get("image")
            )
        web_publisher.sync_and_push_web()
        print("🌐 [WEB] Catálogo de Falabella sincronizado con el blog y GitHub.")
    except Exception as web_err:
        print(f"⚠️ Error al enviar a web: {web_err}")

    # 📲 2. FILTRAR OFERTAS NUEVAS PARA TELEGRAM
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        print("❌ Error: No se encontraron las credenciales de Telegram.")
        return

    ofertas_a_enviar = [d for d in deals if clean_url_for_history(d["url"]) not in published_urls]
    total_a_enviar = len(ofertas_a_enviar)
    print(f"👉 Ofertas nuevas para Telegram: {total_a_enviar}\n")

    if total_a_enviar == 0:
        print("ℹ️ No hay alertas nuevas para Telegram.")
        return

    request_config = HTTPXRequest(connect_timeout=30.0, read_timeout=60.0, write_timeout=60.0)

    async with Bot(token=TELEGRAM_BOT_TOKEN, request=request_config) as bot, aiohttp.ClientSession() as http_session:
        enviadas_con_exito = 0
        
        for idx, deal in enumerate(ofertas_a_enviar, start=1):
            clean_url = clean_url_for_history(deal["url"])
            if clean_url in published_urls:
                continue

            affiliate_url = convert_to_affiliate_link(deal["url"])

            message = (
                f"🔥 <b>¡OFERTA FALABELLA — {deal['discount']:.0f}% OFF!</b> 🔥\n\n"
                f"📦 <b>{deal['title']}</b>\n\n"
                f"✅ <b>Precio Oferta: ${deal['price']} COP</b>\n"
            )
            if deal.get('normal_price'):
                message += f"❌ <b>Precio Normal: ${deal['normal_price']} COP</b>\n\n"
            else:
                message += "\n"

            message += f"🛒 <a href='{affiliate_url}'><b>¡COMPRAR AHORA EN FALABELLA!</b></a>"

            try:
                img_buffer = await download_image_bytes(http_session, deal.get("image"))
                
                if img_buffer:
                    await bot.send_photo(
                        chat_id=TELEGRAM_CHAT_ID,
                        photo=img_buffer,
                        caption=message,
                        parse_mode=ParseMode.HTML
                    )
                else:
                    await bot.send_message(
                        chat_id=TELEGRAM_CHAT_ID,
                        text=message,
                        parse_mode=ParseMode.HTML,
                        disable_web_page_preview=False
                    )
                
                print(f"[{idx}/{total_a_enviar}] ✅ Publicado en Telegram: {deal['title']}")
                published_urls.add(clean_url)
                save_history(published_urls)
                enviadas_con_exito += 1
                
                if idx < total_a_enviar:
                    await asyncio.sleep(random.uniform(DELAY_MIN, DELAY_MAX))
                
            except Exception as e:
                print(f"❌ Error enviando oferta en Telegram: {e}")
                
        print(f"\n🎉 Proceso Telegram finalizado ({enviadas_con_exito} enviadas).")

if __name__ == "__main__":
    asyncio.run(main())