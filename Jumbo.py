import asyncio
import json as json_mod
import os
import random
import sys
import aiohttp
from dotenv import load_dotenv
from telegram import Bot
from telegram.constants import ParseMode

# --------------------------------------------------------------
#  Windows‑specific event‑loop configuration (solo si se ejecuta en Windows)
# --------------------------------------------------------------
if sys.platform == "win32":
    try:
        asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
    except Exception:
        pass

# --------------------------------------------------------------
#  Carga de variables de entorno
# --------------------------------------------------------------
load_dotenv()

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

# --------------------------------------------------------------
#  Constantes y configuración
# --------------------------------------------------------------
HISTORY_FILE = "JumboPublicados.json"
MIN_DISCOUNT_PERCENT = 50
DELAY_MIN = 8
DELAY_MAX = 15

CATEGORIES = [
    {"name": "Supermercado", "path": "supermercado"},
    {"name": "Celulares", "path": "celulares"},
    {"name": "Televisores y Audio", "path": "televisores-y-audio"},
    {"name": "Tecnología", "path": "tecnologia"},
    {"name": "Electrodomésticos", "path": "electrodomesticos"},
    {"name": "Mascotas", "path": "mascotas"},
    {"name": "Mundo Bebés", "path": "mundo-bebes"},
    {"name": "Ropa Y Accesorios", "path": "ropa-y-accesorios"},
    {"name": "Hogar Y Decoración", "path": "hogar-y-decoracion"},
    {"name": "Salud Y Bienestar", "path": "salud-y-bienestar"},
    {"name": "Deportes Y Tiempo Libre", "path": "deportes-y-tiempo-libre"},
    {"name": "Juguetería", "path": "jugueteria"},
    {"name": "Automóvil", "path": "automovil"},
    {"name": "Herramientas Y Ferretería", "path": "herramientas-y-ferreteria"},
    {"name": "Libros Y Papelería", "path": "libros-y-papeleria"}
]

IGNORE_TAGS = [
    "click me", "exclusivo", "oferta", "descuento",
    "nuevo", "envío gratis", "envio gratis", "super descuento", "descuentos"
]


def clean_url_for_history(url: str) -> str:
    """Normaliza una URL para guardarla en el historial."""
    if not url:
        return ""
    if not url.startswith("http"):
        url = f"https://www.jumbocolombia.com{url if url.startswith('/') else '/' + url}"
    return url.split("?")[0].split("#")[0].rstrip("/")


def load_history() -> set:
    """Carga el conjunto de URLs ya publicadas desde el archivo JSON."""
    if os.path.exists(HISTORY_FILE):
        try:
            with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                return set(json_mod.load(f))
        except Exception:
            pass
    return set()


def save_history(published_urls: set):
    """Guarda el conjunto de URLs publicadas en disco."""
    try:
        with open(HISTORY_FILE, "w", encoding="utf-8") as f:
            json_mod.dump(list(published_urls), f, indent=4)
    except Exception:
        pass


def convert_to_affiliate_link(original_url: str) -> str:
    """
    Añade los parámetros UTM a la URL original para que el registro en la BD
    apunte al enlace de afiliado que usará el blog.
    """
    base_url = clean_url_for_history(original_url)
    sep = "&" if "?" in base_url else "?"
    return f"{base_url}{sep}utm_source=afiliados&utm_medium=canal_ofertas"


# --------------------------------------------------------------
#  Funciones de scraping
# --------------------------------------------------------------
async def fetch_category_deals(session, category) -> list:
    cat_name = category["name"]
    cat_path = category["path"]
    deals = []

    api_url = (
        f"https://www.jumbocolombia.com/api/catalog_system/pub/products/search/"
        f"{cat_path}?_from=0&_to=49&O=OrderByBestDiscountDESC"
    )

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "es-ES,es;q=0.9",
        "Referer": "https://www.jumbocolombia.com/",
        "Sec-Ch-Ua": '"Chromium";v="128", "Not;A=Brand";v="24", "Google Chrome";v="128"',
        "Sec-Ch-Ua-Mobile": "?0",
        "Sec-Ch-Ua-Platform": '"Windows"'
    }

    timeout = aiohttp.ClientTimeout(total=30)
    print(f"\n📁 Analizando categoría via API: {cat_name}")

    try:
        async with session.get(api_url, headers=headers, timeout=timeout) as response:
            if response.status not in [200, 206]:
                return []

            products = await response.json()
            if not isinstance(products, list):
                return []

            for prod in products:
                try:
                    product_name = prod.get("productName", "").strip()
                    if (
                        not product_name
                        or any(tag in product_name.lower() for tag in IGNORE_TAGS)
                        or len(product_name) < 4
                    ):
                        continue

                    link = prod.get("link", "")
                    if not link:
                        continue

                    items = prod.get("items", [])
                    if not items:
                        continue

                    images = items[0].get("images", [])
                    image_url = images[0].get("imageUrl", "") if images else ""
                    if image_url and image_url.startswith("//"):
                        image_url = f"https:{image_url}"

                    sellers = items[0].get("sellers", [])
                    if not sellers:
                        continue

                    commertial_offer = sellers[0].get("commertialOffer", {})
                    list_price = commertial_offer.get("ListPrice", 0)
                    spot_price = commertial_offer.get("Price", 0)

                    if list_price <= 0 or spot_price <= 0 or list_price <= spot_price:
                        continue

                    discount_num = round(((list_price - spot_price) / list_price) * 100)

                    if discount_num < MIN_DISCOUNT_PERCENT:
                        continue

                    formatted_price = f"{int(spot_price):,}".replace(",", ".")

                    deals.append({
                        "title": product_name,
                        "price": formatted_price,
                        "discount": discount_num,
                        "url": link,
                        "image": image_url
                    })
                except Exception:
                    continue
    except Exception as e:
        print(f"   ⚠️ Excepción en categoría {cat_name}: {e}")

    return deals


async def scrape_all_deals() -> list:
    all_deals = []
    seen = set()
    async with aiohttp.ClientSession() as session:
        for cat in CATEGORIES:
            res = await fetch_category_deals(session, cat)
            for d in res:
                u = clean_url_for_history(d["url"])
                if u and u not in seen:
                    seen.add(u)
                    all_deals.append(d)
            await asyncio.sleep(1.5)
    return all_deals


# --------------------------------------------------------------
#  Función principal (envío a Telegram + publicación en la web)
# --------------------------------------------------------------
async def main():
    # ----------------------------------------------------------
    #  1️⃣  Verificar credenciales de Telegram
    # ----------------------------------------------------------
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        print("❌ Faltan credenciales de Telegram en el archivo .env")
        return

    # ----------------------------------------------------------
    #  2️⃣  Cargar historial de URLs ya enviadas
    # ----------------------------------------------------------
    history = load_history()

    # ----------------------------------------------------------
    #  3️⃣  Obtener todas las ofertas de Jumbo
    # ----------------------------------------------------------
    deals = await scrape_all_deals()

    if not deals:
        print("ℹ️ No se encontraron ofertas en Jumbo.")
        return

    # ----------------------------------------------------------
    #  4️⃣  Publicar cada oferta en la base de datos web
    # ----------------------------------------------------------
    try:
        import web_publisher                     # <-- NUEVO: importamos el módulo que gestiona la BD y el push a GitHub
        for deal in deals:
            url = convert_to_affiliate_link(deal["url"])
            web_publisher.publish_deal_to_web(
                comercio="Jumbo",
                title=deal["title"],
                price=f"${deal['price']} COP",
                discount=int(deal["discount"]),
                url=url,
                image=deal.get("image")
            )
        # Después de haber insertado todas las ofertas, generamos el JSON y hacemos push a GitHub
        web_publisher.sync_and_push_web()
        print("🌐 [WEB] Catálogo de Jumbo sincronizado con el blog y GitHub.")
    except Exception as web_err:
        print(f"⚠️ Error al enviar a web: {web_err}")

    # ----------------------------------------------------------
    #  5️⃣  Enviar nuevas ofertas a Telegram (solo aquellas que no estén en el historial)
    # ----------------------------------------------------------
    to_send = [d for d in deals if clean_url_for_history(d["url"]) not in history]
    print(f"\n🚀 Ofertas nuevas para Telegram: {len(to_send)}")

    async with Bot(token=TELEGRAM_BOT_TOKEN) as bot:
        for idx, deal in enumerate(to_send, 1):
            url = convert_to_affiliate_link(deal["url"])
            msg = (
                f"<b>¡OFERTA JUMBO - {deal['discount']:.0f}% OFF!</b>\n\n"
                f"<b>{deal['title']}</b>\n\n"
                f"Precio Oferta: ${deal['price']} COP\n\n"
                f"<a href='{url}'>VER OFERTA</a>"
            )

            try:
                if deal["image"] and deal["image"].startswith("http"):
                    await bot.send_photo(
                        chat_id=TELEGRAM_CHAT_ID,
                        photo=deal["image"],
                        caption=msg,
                        parse_mode=ParseMode.HTML
                    )
                else:
                    await bot.send_message(
                        chat_id=TELEGRAM_CHAT_ID,
                        text=msg,
                        parse_mode=ParseMode.HTML
                    )

                # Marcar la URL como ya enviada y guardarla en el historial
                history.add(clean_url_for_history(deal["url"]))
                save_history(history)
                print(f"   ✅ [Enviado a Telegram {idx}/{len(to_send)}] {deal['title'][:30]}...")

                # Pequeña pausa entre mensajes para no saturar el bot
                if idx < len(to_send):
                    await asyncio.sleep(random.uniform(DELAY_MIN, DELAY_MAX))

            except Exception as e:
                print(f"   ❌ Error al enviar mensaje a Telegram: {e}")


# --------------------------------------------------------------
#  Punto de entrada
# --------------------------------------------------------------
if __name__ == "__main__":
    asyncio.run(main())