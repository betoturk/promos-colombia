import sys
import asyncio
import json
import os
import random
import aiohttp
from dotenv import load_dotenv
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
load_dotenv()

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

HISTORY_FILE = "EXpublicados.json"
MIN_DISCOUNT_PERCENT = 50.0
MAX_SAFE_PAGES = 50

DELAY_MIN = 8
DELAY_MAX = 15

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Accept": "application/json",
    "Referer": "https://www.exito.com/ofertas"
}

API_ENDPOINT = "https://www.exito.com/api/catalog_system/pub/products/search"

# ==========================================
# 2. MANEJO DE HISTORIAL Y UTILIDADES
# ==========================================
def clean_url_for_history(url: str) -> str:
    if not url:
        return ""
    if not url.startswith("http"):
        url = f"https://www.exito.com{url if url.startswith('/') else '/' + url}"
    return url.split("?")[0].split("#")[0].rstrip("/")

def load_history() -> set:
    if os.path.exists(HISTORY_FILE):
        try:
            with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                return set(json.load(f))
        except Exception as e:
            print(f"⚠️ Error leyendo {HISTORY_FILE}: {e}")
    return set()

def save_history(published_urls: set):
    try:
        with open(HISTORY_FILE, "w", encoding="utf-8") as f:
            json.dump(list(published_urls), f, indent=4)
    except Exception as e:
        print(f"⚠️ Error guardando el historial: {e}")

def convert_to_affiliate_link(original_url: str) -> str:
    base_url = clean_url_for_history(original_url)
    affiliate_tag = "utm_source=afiliados&utm_medium=canal_ofertas"
    sep = "&" if "?" in base_url else "?"
    return f"{base_url}{sep}{affiliate_tag}"

# ==========================================
# 3. EXTRAER PRODUCTOS VÍA API REST VTEX
# ==========================================
async def scrape_deals() -> list:
    deals = []
    seen_urls = set()
    page_size = 40

    print(f"🔍 Escaneando Éxito Colombia vía API REST (paginación dinámica hasta agotar)...")

    async with aiohttp.ClientSession(headers=HEADERS) as session:
        page_idx = 0
        while page_idx < MAX_SAFE_PAGES:
            _from = page_idx * page_size
            _to = _from + page_size - 1

            url = f"{API_ENDPOINT}?_from={_from}&_to={_to}&O=OrderByBestDiscountDESC"

            try:
                print(f"📄 Consultando página {page_idx + 1} (Índices {_from} a {_to})...")
                async with session.get(url, timeout=20) as resp:
                    if resp.status not in (200, 206):
                        print(f"⚠️ La API devolvió el estado HTTP {resp.status}. Finalizando búsquedas.")
                        break

                    text = await resp.text()
                    if not text or text.strip() == "":
                        print(f"⚠️ La respuesta HTTP estuvo vacía en la página {page_idx + 1}.")
                        break

                    try:
                        products = json.loads(text)
                    except Exception as json_err:
                        print(f"❌ Error al parsear JSON: {json_err}")
                        break

                    if not isinstance(products, list) or len(products) == 0:
                        print(f"🏁 No se recibieron más productos en la página {page_idx + 1}. Fin del catálogo.")
                        break

                    found_in_page = 0
                    for prod in products:
                        title = prod.get("productName")
                        link_text = prod.get("linkText")

                        if not title or not link_text:
                            continue

                        full_url = f"https://www.exito.com/{link_text.lstrip('/')}/p"
                        clean_url = clean_url_for_history(full_url)

                        if clean_url in seen_urls:
                            continue

                        items = prod.get("items", [])
                        if not items:
                            continue

                        sellers = items[0].get("sellers", [])
                        if not sellers:
                            continue

                        comm_offer = sellers[0].get("commertialOffer", {})
                        list_price = float(comm_offer.get("ListPrice", 0))
                        spot_price = float(comm_offer.get("Price", 0))

                        discount_num = 0.0
                        if list_price > spot_price and list_price > 0:
                            discount_num = round(((list_price - spot_price) / list_price) * 100)

                        if discount_num < MIN_DISCOUNT_PERCENT:
                            continue

                        seen_urls.add(clean_url)
                        formatted_price = f"{int(spot_price):,}".replace(",", ".")

                        images = items[0].get("images", [])
                        img_url = images[0].get("imageUrl") if images else None

                        deals.append({
                            "title": title,
                            "price": formatted_price,
                            "discount": discount_num,
                            "url": full_url,
                            "image": img_url
                        })
                        found_in_page += 1

                    print(f"   -> {found_in_page} ofertas capturadas en esta página.")

                    if len(products) < page_size:
                        print(f"   🏁 Última página alcanzada (menos de {page_size} productos devueltos).")
                        break

            except Exception as e:
                print(f"❌ Error inesperado durante la petición HTTP: {e}")
                break

            page_idx += 1
            await asyncio.sleep(0.5)

    return deals

# ==========================================
# 4. PUBLICACIÓN EN WEB Y TELEGRAM
# ==========================================
async def main():
    print("🚀 Iniciando proceso de scraping para Éxito...")

    published_urls = load_history()
    deals = await scrape_deals()

    total_encontradas = len(deals)
    print(f"\n📊 RESUMEN DE LA EJECUCIÓN:")
    print(f"👉 Total de promociones superiores al {MIN_DISCOUNT_PERCENT:.0f}% en Éxito: {total_encontradas}")

    if total_encontradas == 0:
        print("ℹ️ No se capturaron productos con descuento mayor al nivel configurado.")
        return

    # 🌐 1. REGISTRAR TODAS LAS OFERTAS ACTIVAS EN EL BLOG (SIN FILTRAR POR HISTORIAL)
    try:
        import web_publisher
        for deal in deals:
            affiliate_url = convert_to_affiliate_link(deal["url"])
            web_publisher.publish_deal_to_web(
                comercio="Éxito",
                title=deal["title"],
                price=f"${deal['price']} COP",
                discount=int(deal["discount"]),
                url=affiliate_url,
                image=deal.get("image")
            )
        web_publisher.sync_and_push_web()
        print("🌐 [WEB] Catálogo de Éxito sincronizado con el blog y GitHub.")
    except Exception as web_err:
        print(f"⚠️ Error al enviar a web: {web_err}")

    # 📲 2. FILTRAR OFERTAS NUEVAS PARA TELEGRAM
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        print("❌ Error: No se encontraron las credenciales de Telegram en el archivo .env")
        return

    ofertas_a_enviar = [d for d in deals if clean_url_for_history(d["url"]) not in published_urls]
    total_a_enviar = len(ofertas_a_enviar)
    print(f"👉 Ofertas NO publicadas previamente en Telegram: {total_a_enviar}\n")

    if total_a_enviar == 0:
        print("ℹ️ No hay alertas nuevas para Telegram.")
        return

    async with Bot(token=TELEGRAM_BOT_TOKEN) as bot:
        enviadas_con_exito = 0

        for idx, deal in enumerate(ofertas_a_enviar, start=1):
            clean_url = clean_url_for_history(deal["url"])
            if clean_url in published_urls:
                continue

            affiliate_url = convert_to_affiliate_link(deal["url"])

            message = (
                f"💛🔴 <b>¡OFERTA ÉXITO — {deal['discount']:.0f}% OFF!</b>\n\n"
                f"📦 <b>{deal['title']}</b>\n\n"
                f"✅ <b>Precio Oferta: ${deal['price']} COP</b>\n\n"
                f"🛒 <a href='{affiliate_url}'><b>¡VER OFERTA EN ÉXITO!</b></a>"
            )

            try:
                if deal["image"] and deal["image"].startswith("http"):
                    await bot.send_photo(
                        chat_id=TELEGRAM_CHAT_ID,
                        photo=deal["image"],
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
                    delay = random.uniform(DELAY_MIN, DELAY_MAX)
                    await asyncio.sleep(delay)

            except Exception as e:
                print(f"❌ Error enviando '{deal['title']}': {e}")

        print(f"\n🎉 Proceso finalizado. Se enviaron {enviadas_con_exito} publicaciones a Telegram.")

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except Exception as err:
        print(f"❌ Error en la ejecución principal: {err}")