import sys
import asyncio
import json
import os
import random
import re
import warnings
from dotenv import load_dotenv
import aiohttp
from telegram import Bot
from telegram.constants import ParseMode

warnings.filterwarnings("ignore", category=DeprecationWarning)

if sys.platform == 'win32':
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

HISTORY_FILE = "GEFpublicados.json"
MIN_DISCOUNT_PERCENT = 50.0
DELAY_MIN = 8
DELAY_MAX = 15

CATEGORIES = [
    {"name": "Rebajas General", "base_url": "https://www.gef.co/collections/rebajas/products.json"},
    {"name": "Mujeres Rebajas", "base_url": "https://www.gef.co/collections/mujeres-rebajas/products.json"},
    {"name": "Hombres Rebajas", "base_url": "https://www.gef.co/collections/hombres-rebajas/products.json"},
    {"name": "Niñas Rebajas", "base_url": "https://www.gef.co/collections/ninas-rebajas/products.json"},
    {"name": "Niños Rebajas", "base_url": "https://www.gef.co/collections/ninos-rebajas/products.json"}
]

# ==========================================
# 2. FUNCIONES DE UTILIDAD E HISTORIAL
# ==========================================
def clean_string(text: str) -> str:
    if not text:
        return ""
    return re.sub(r'[^a-z0-9]', '', text.lower())

def make_product_signature(title: str, price: str) -> str:
    clean_title = clean_string(title)
    clean_price = re.sub(r'[^\d]', '', str(price))
    return f"{clean_title}_{clean_price}"

def clean_url_for_history(url: str) -> str:
    if not url:
        return ""
    if not url.startswith("http"):
        url = f"https://www.gef.co{url if url.startswith('/') else '/' + url}"
    return url.split("?")[0].split("#")[0].rstrip("/")

def load_history() -> set:
    if os.path.exists(HISTORY_FILE):
        try:
            with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                return set(json.load(f))
        except Exception as e:
            print(f"⚠️ Error leyendo {HISTORY_FILE}: {e}")
    return set()

def save_history(published_items: set):
    try:
        with open(HISTORY_FILE, "w", encoding="utf-8") as f:
            json.dump(list(published_items), f, indent=4)
    except Exception as e:
        print(f"⚠️ Error guardando el historial: {e}")

def convert_to_affiliate_link(original_url: str) -> str:
    base_url = clean_url_for_history(original_url)
    affiliate_tag = "utm_source=afiliados&utm_medium=canal_ofertas"
    sep = "&" if "?" in base_url else "?"
    return f"{base_url}{sep}{affiliate_tag}"

# ==========================================
# 3. EXTRACCIÓN VÍA API SHOPIFY
# ==========================================
async def fetch_page_json(session, base_url, page_num, limit=250):
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
        "Accept": "application/json"
    }
    url = f"{base_url}?limit={limit}&page={page_num}"
    try:
        async with session.get(url, headers=headers, timeout=15) as resp:
            if resp.status == 200:
                data = await resp.json()
                return data.get("products", [])
    except Exception as e:
        print(f"⚠️ Error consultando página {page_num} en {base_url}: {e}")
    return []

async def scrape_gef_shopify_api() -> list:
    deals = []
    seen_signatures = set()

    print("🚀 Iniciando extracción directa vía API de Collections Shopify (con paginación dinámica)...")

    async with aiohttp.ClientSession() as session:
        for cat in CATEGORIES:
            print(f"\n📂 === EXPLORANDO CATEGORÍA: {cat['name']} ===")
            
            page_num = 1
            limit = 250
            max_safe_pages = 10
            cat_count = 0

            while page_num <= max_safe_pages:
                print(f"   📄 Consultando página {page_num} (límite {limit})...")
                products = await fetch_page_json(session, cat["base_url"], page_num, limit)

                if not products or not isinstance(products, list) or len(products) == 0:
                    print(f"   ℹ️ No se obtuvieron más productos. Fin de la categoría.")
                    break

                print(f"   📦 Productos recibidos en esta página: {len(products)}")

                for prod in products:
                    try:
                        title = prod.get("title", "Prenda Gef")
                        handle = prod.get("handle", "")
                        
                        variants = prod.get("variants", [])
                        if not variants or not handle:
                            continue

                        variant = variants[0]
                        url = f"https://www.gef.co/products/{handle}"

                        price_str = variant.get("price", "0")
                        compare_price_str = variant.get("compare_at_price") or "0"

                        final_price = float(price_str)
                        compare_price = float(compare_price_str) if compare_price_str else 0.0

                        discount = 0
                        if compare_price > final_price and compare_price > 0:
                            discount = round(((compare_price - final_price) / compare_price) * 100)

                        if discount >= MIN_DISCOUNT_PERCENT and final_price > 0:
                            images = prod.get("images", [])
                            img_url = images[0].get("src", "") if images else ""

                            formatted_price = f"{int(final_price):,}".replace(",", ".")
                            clean_url = clean_url_for_history(url)
                            signature = make_product_signature(title, formatted_price)

                            if signature not in seen_signatures:
                                seen_signatures.add(signature)
                                cat_count += 1
                                deals.append({
                                    "title": title,
                                    "price": formatted_price,
                                    "discount": discount,
                                    "url": clean_url,
                                    "image": img_url,
                                    "signature": signature
                                })
                    except Exception:
                        continue

                if len(products) < limit:
                    print(f"   🏁 Última página alcanzada (menos de {limit} productos devueltos).")
                    break

                page_num += 1
                await asyncio.sleep(0.5)

            print(f"   ✅ Ofertas >= {MIN_DISCOUNT_PERCENT:.0f}% detectadas en total: {cat_count}")

    return deals

# ==========================================
# 4. PUBLICACIÓN EN WEB Y TELEGRAM
# ==========================================
async def main():
    print("🚀 Iniciando proceso de scraping para Gef Colombia...")

    published_history = load_history()
    print(f"ℹ️ Historial cargado: {len(published_history)} registros en '{HISTORY_FILE}'")

    deals = await scrape_gef_shopify_api()

    total_encontradas = len(deals)
    print(f"\n📊 RESUMEN DE LA EJECUCIÓN:")
    print(f"👉 Total de promociones superiores al {MIN_DISCOUNT_PERCENT:.0f}% en Gef: {total_encontradas}")

    if total_encontradas == 0:
        print("ℹ️ No se encontraron productos que superen el umbral configurado.")
        return

    # 🌐 1. REGISTRAR TODAS LAS OFERTAS ACTIVAS EN EL BLOG (SIN FILTRAR POR HISTORIAL)
    try:
        import web_publisher
        for deal in deals:
            affiliate_url = convert_to_affiliate_link(deal["url"])
            web_publisher.publish_deal_to_web(
                comercio="Gef",
                title=deal["title"],
                price=f"${deal['price']} COP",
                discount=int(deal["discount"]),
                url=affiliate_url,
                image=deal.get("image")
            )
        web_publisher.sync_and_push_web()
        print("🌐 [WEB] Catálogo de Gef sincronizado con el blog y GitHub.")
    except Exception as web_err:
        print(f"⚠️ Error al enviar a web: {web_err}")

    # 📲 2. FILTRAR OFERTAS NUEVAS PARA TELEGRAM
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        print("❌ Error: No se encontraron las credenciales de Telegram en el archivo .env")
        return

    ofertas_a_enviar = [
        d for d in deals 
        if d["signature"] not in published_history and d["url"] not in published_history
    ]
    
    total_a_enviar = len(ofertas_a_enviar)
    print(f"👉 Ofertas NO publicadas previamente en Telegram: {total_a_enviar}\n")

    if total_a_enviar == 0:
        print(f"ℹ️ Todas las ofertas encontradas ya existen en '{HISTORY_FILE}'.")
        return

    async with Bot(token=TELEGRAM_BOT_TOKEN) as bot:
        enviadas_con_exito = 0

        for idx, deal in enumerate(ofertas_a_enviar, start=1):
            sig = deal["signature"]
            url = deal["url"]
            affiliate_url = convert_to_affiliate_link(url)

            message = (
                f"🟢 <b>¡OFERTA GEF — {deal['discount']:.0f}% OFF!</b>\n\n"
                f"📦 <b>{deal['title']}</b>\n\n"
                f"✅ <b>Precio Oferta: ${deal['price']} COP</b>\n\n"
                f"🛒 <a href='{affiliate_url}'><b>¡VER OFERTA EN GEF!</b></a>"
            )

            sent = False
            if deal["image"] and deal["image"].startswith("http"):
                try:
                    await bot.send_photo(
                        chat_id=TELEGRAM_CHAT_ID,
                        photo=deal["image"],
                        caption=message,
                        parse_mode=ParseMode.HTML
                    )
                    sent = True
                except Exception as img_err:
                    print(f"⚠️ Error enviando foto para '{deal['title']}': {img_err}. Reintentando como texto...")

            if not sent:
                try:
                    text_fallback = f"<a href='{deal['image']}'>&#8203;</a>" + message if deal["image"] else message
                    await bot.send_message(
                        chat_id=TELEGRAM_CHAT_ID,
                        text=text_fallback,
                        parse_mode=ParseMode.HTML,
                        disable_web_page_preview=False
                    )
                    sent = True
                except Exception as txt_err:
                    print(f"❌ Error enviando mensaje para '{deal['title']}': {txt_err}")

            if sent:
                print(f"[{idx}/{total_a_enviar}] ✅ Publicado en Telegram: {deal['title']}")
                enviadas_con_exito += 1
                published_history.add(sig)
                published_history.add(url)
                save_history(published_history)

            if sent and idx < total_a_enviar:
                await asyncio.sleep(random.uniform(DELAY_MIN, DELAY_MAX))

        print(f"\n🎉 Proceso finalizado. Ofertas enviadas con éxito: {enviadas_con_exito}/{total_a_enviar}")

if __name__ == "__main__":
    asyncio.run(main())