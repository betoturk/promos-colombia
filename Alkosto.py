import asyncio
import io
import json
import logging
import os
import random
import re
import sys
from typing import Optional
import aiohttp
from playwright.async_api import async_playwright
from telegram import Bot
from telegram.constants import ParseMode

if sys.platform == "win32":
    try:
        asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
    except Exception:
        pass

# ==========================================
# 1. CONFIGURACIÓN Y CREDENCIALES
# ==========================================
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "8919303478:AAGnkgWKRtckOQm4LCLRwFTZhcnKMdIHiOA")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "-1004492137661")
BASE_URL = "https://www.alkosto.com/ofertas/c/ofertas"
HISTORY_FILE = "ALKOSTOPublicados.json"
MIN_DISCOUNT_PERCENT = 50.0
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


def _parse_cop_number(value) -> float:
    if value is None or value == "":
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    digits = re.sub(r"[^\d]", "", str(value))
    return float(digits) if digits else 0.0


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
        timeout = aiohttp.ClientTimeout(total=15)
        async with session.get(image_url, headers=HEADERS, timeout=timeout) as resp:
            if resp.status == 200:
                data = await resp.read()
                image_buffer = io.BytesIO(data)
                image_buffer.name = "product.jpg"
                return image_buffer
    except Exception as e:
        logging.warning(f"No se pudo descargar la imagen {image_url}: {e}")
    return None

# ==========================================
# 3. SCRAPING DINÁMICO (HASTA AGOTAR PÁGINAS)
# ==========================================
async def scrape_deals() -> list:
    deals = []
    seen_urls = set()

    logging.info("🔍 Escaneando Alkosto Ofertas mediante motor Algolia (hasta agotar páginas)...")

    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=True,
            args=["--disable-blink-features=AutomationControlled", "--no-sandbox"]
        )
        context = await browser.new_context(
            user_agent=HEADERS["User-Agent"],
            viewport={"width": 1366, "height": 900},
            locale="es-CO"
        )
        page = await context.new_page()

        algolia_hits_cache = []

        async def handle_response(response):
            try:
                url = response.url
                if "algolia.net" in url and "/queries" in url:
                    if "application/json" in response.headers.get("content-type", ""):
                        data = await response.json()
                        results = data.get("results", [])
                        for res in results:
                            hits = res.get("hits", [])
                            if hits:
                                algolia_hits_cache.extend(hits)
                                logging.info(f"   [Algolia Interceptado] Capturados {len(hits)} productos de la API.")
            except Exception:
                pass

        page.on("response", handle_response)

        page_num = 1
        max_safe_pages = 50

        while page_num <= max_safe_pages:
            page_url = f"{BASE_URL}?page={page_num}" if page_num > 1 else BASE_URL
            logging.info(f"📄 Cargando página {page_num}: {page_url}")

            try:
                algolia_hits_cache.clear()
                await page.goto(page_url, wait_until="domcontentloaded", timeout=30000)
                await asyncio.sleep(5)

                if not algolia_hits_cache:
                    logging.info(f"🏁 No se detectaron más resultados en Algolia en la página {page_num}. Fin del catálogo.")
                    break

                parsed_products = []

                for hit in algolia_hits_cache:
                    try:
                        name = hit.get("name_text_es") or hit.get("name")
                        if not name:
                            continue

                        url_path = hit.get("url_es_string", "")
                        if url_path.startswith("http"):
                            url = url_path
                        elif url_path.startswith("/"):
                            url = f"https://www.alkosto.com{url_path}"
                        else:
                            slug = hit.get("code_string") or hit.get("objectID")
                            url = f"https://www.alkosto.com/p/{slug}" if slug else "https://www.alkosto.com"

                        raw_price = hit.get("discountprice_double") or hit.get("lowestprice_double") or 0
                        raw_normal = hit.get("pricevalue_cop_double") or hit.get("baseprice_cop_string") or 0
                        price_val = _parse_cop_number(raw_price)
                        normal_val = _parse_cop_number(raw_normal)

                        if price_val < 30000:
                            continue

                        img_url = hit.get("img-750wx750h_string") or hit.get("img-820wx820h_string") or ""
                        if img_url.startswith("//"):
                            img_url = f"https:{img_url}"
                        elif img_url and not img_url.startswith("http"):
                            img_url = f"https://www.alkosto.com{img_url}"

                        discount = 0
                        disc_str = hit.get("percentagediscount_string", "")
                        if disc_str:
                            num_disc = re.sub(r"[^\d]", "", str(disc_str))
                            if num_disc:
                                discount = int(num_disc)

                        if not discount and normal_val > price_val:
                            discount = int(round(((normal_val - price_val) / normal_val) * 100))

                        parsed_products.append({
                            "title": name,
                            "url": url,
                            "normal_price": f"{normal_val:,.0f}".replace(",", ".") if normal_val > price_val else None,
                            "price": f"{price_val:,.0f}".replace(",", "."),
                            "discount": float(discount),
                            "image": img_url
                        })
                    except Exception:
                        continue

                found_in_page = 0
                for prod in parsed_products:
                    clean_url = clean_url_for_history(prod["url"])
                    if not clean_url or clean_url in seen_urls:
                        continue

                    if prod["discount"] >= MIN_DISCOUNT_PERCENT:
                        seen_urls.add(clean_url)
                        deals.append(prod)
                        found_in_page += 1

                logging.info(f"   -> Encontradas {found_in_page} ofertas >= {MIN_DISCOUNT_PERCENT:.0f}% en la página {page_num}.")

            except Exception as e:
                logging.error(f"❌ Error en la página {page_num}: {e}")
                break

            page_num += 1

        await browser.close()

    return deals

# ==========================================
# 4. PUBLICACIÓN EN TELEGRAM Y WEB
# ==========================================
async def main():
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        logging.error("❌ Faltan credenciales de Telegram.")
        return

    published_urls = load_history()
    deals = await scrape_deals()

    if not deals:
        logging.info("ℹ️ No se encontraron ofertas en Alkosto.")
        return

    # ----------------------------------------------------------
    #  Publicar en la Base de Datos Local y sincronizar JSON/GitHub
    # ----------------------------------------------------------
    try:
        import web_publisher
        for deal in deals:
            aff_url = convert_to_affiliate_link(deal["url"])
            web_publisher.publish_deal_to_web(
                comercio="Alkosto",
                title=deal["title"],
                price=f"${deal['price']} COP",
                discount=int(deal["discount"]),
                url=aff_url,
                image=deal.get("image")
            )
        web_publisher.sync_and_push_web()
        logging.info("🌐 [WEB] Catálogo de Alkosto sincronizado con la BD y GitHub.")
    except Exception as web_err:
        logging.error(f"⚠️ Error al enviar a la web: {web_err}")

    # ----------------------------------------------------------
    #  Enviar a Telegram (solo ofertas no publicadas)
    # ----------------------------------------------------------
    to_send = [d for d in deals if clean_url_for_history(d["url"]) not in published_urls]
    logging.info(f"🚀 Ofertas nuevas para enviar a Telegram: {len(to_send)}")

    async with aiohttp.ClientSession() as http_session:
        async with Bot(token=TELEGRAM_BOT_TOKEN) as bot:
            for idx, deal in enumerate(to_send, 1):
                aff_url = convert_to_affiliate_link(deal["url"])
                
                msg = (
                    f"<b>¡OFERTA ALKOSTO - {deal['discount']:.0f}% OFF!</b>\n\n"
                    f"<b>{deal['title']}</b>\n\n"
                    f"Precio Oferta: ${deal['price']} COP\n"
                )
                if deal.get("normal_price"):
                    msg += f"Precio Normal: ${deal['normal_price']} COP\n"
                msg += f"\n<a href='{aff_url}'>VER OFERTA</a>"

                try:
                    img_buffer = await download_image_bytes(http_session, deal.get("image"))

                    if img_buffer:
                        await bot.send_photo(
                            chat_id=TELEGRAM_CHAT_ID,
                            photo=img_buffer,
                            caption=msg,
                            parse_mode=ParseMode.HTML
                        )
                    else:
                        await bot.send_message(
                            chat_id=TELEGRAM_CHAT_ID,
                            text=msg,
                            parse_mode=ParseMode.HTML
                        )

                    published_urls.add(clean_url_for_history(deal["url"]))
                    save_history(published_urls)
                    logging.info(f"   ✅ [Telegram {idx}/{len(to_send)}] {deal['title'][:30]}...")

                    if idx < len(to_send):
                        await asyncio.sleep(random.uniform(DELAY_MIN, DELAY_MAX))

                except Exception as e:
                    logging.error(f"   ❌ Error al enviar mensaje a Telegram: {e}")


if __name__ == "__main__":
    asyncio.run(main())