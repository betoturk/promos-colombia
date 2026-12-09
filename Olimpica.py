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

load_dotenv()

# ==========================================
# 1. CONFIGURACIÓN Y CREDENCIALES
# ==========================================
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

HISTORY_FILE = "OLpublicados.json"
MIN_DISCOUNT_PERCENT = 50

PRODUCTS_PER_PAGE = 20
MAX_SAFE_PAGES = 50

DELAY_MIN = 8
DELAY_MAX = 15

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Accept": "application/json",
    "Content-Type": "application/json"
}

# ==========================================
# 2. MANEJO DE HISTORIAL Y ENLACES
# ==========================================
def clean_url_for_history(url: str) -> str:
    if not url:
        return ""
    if not url.startswith("http"):
        url = f"https://www.olimpica.com{url if url.startswith('/') else '/' + url}"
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
# 3. EXTRAER PRODUCTOS VIA API REST VTEX
# ==========================================
async def fetch_vtex_rest_page(session: aiohttp.ClientSession, page_idx: int) -> list:
    from_idx = page_idx * PRODUCTS_PER_PAGE
    to_idx = from_idx + PRODUCTS_PER_PAGE - 1

    urls = [
        f"https://www.olimpica.com/api/catalog_system/pub/products/search?fq=H:nueva-vitrina-por-hora&_from={from_idx}&_to={to_idx}",
        f"https://www.olimpica.com/api/catalog_system/pub/products/search?O=OrderByBestDiscountDESC&_from={from_idx}&_to={to_idx}"
    ]

    for url in urls:
        try:
            async with session.get(url, headers=HEADERS, timeout=12) as resp:
                if resp.status in (200, 206):
                    data = await resp.json()
                    if isinstance(data, list) and len(data) > 0:
                        return data
                elif resp.status == 400:
                    continue
                else:
                    print(f"⚠️ Status HTTP {resp.status} al consultar rango {from_idx}-{to_idx}")
        except Exception:
            continue
            
    return []

async def scrape_deals() -> list:
    deals = []
    raw_products = []

    print("🔍 Escaneando Olímpica vía API REST (Búsqueda dinámica hasta agotar páginas)...")

    async with aiohttp.ClientSession() as session:
        page_idx = 0
        while page_idx < MAX_SAFE_PAGES:
            print(f"📄 Paginando catálogo (Lote {page_idx + 1}, índice {page_idx * PRODUCTS_PER_PAGE})...")
            products = await fetch_vtex_rest_page(session, page_idx)
            
            if not products:
                print("ℹ️ No se obtuvieron más resultados en esta página. Fin del catálogo de Olímpica.")
                break

            raw_products.extend(products)
            await asyncio.sleep(0.4)
            page_idx += 1

    print(f"\n📦 Objetos JSON de productos capturados en total: {len(raw_products)}")

    seen_urls = set()
    for prod in raw_products:
        try:
            title = prod.get("productName") or prod.get("brand")
            link_path = prod.get("linkText")
            
            if not title or not link_path:
                continue

            full_url = f"https://www.olimpica.com/{link_path.lstrip('/')}/p"
            clean_url = clean_url_for_history(full_url)

            if clean_url in seen_urls:
                continue
            seen_urls.add(clean_url)

            items = prod.get("items", [])
            if not items:
                continue

            sellers = items[0].get("sellers", [])
            if not sellers:
                continue

            comm_offer = sellers[0].get("commertialOffer", {})
            list_price = comm_offer.get("ListPrice", 0)
            spot_price = comm_offer.get("Price", 0)

            discount_num = 0.0
            if list_price > spot_price and list_price > 0:
                discount_num = round(((list_price - spot_price) / list_price) * 100)

            if discount_num < MIN_DISCOUNT_PERCENT:
                continue

            formatted_price = f"{int(spot_price):,}".replace(",", ".")
            images = items[0].get("images", [])
            img_url = images[0].get("imageUrl") if images else None
            if img_url and img_url.startswith("//"):
                img_url = f"https:{img_url}"

            deals.append({
                "title": title,
                "price": formatted_price,
                "discount": discount_num,
                "url": full_url,
                "image": img_url
            })
        except Exception:
            continue

    return deals

# ==========================================
# 4. PUBLICACIÓN EN WEB Y TELEGRAM
# ==========================================
async def main():
    published_urls = load_history()
    deals = await scrape_deals()
    
    total_encontradas = len(deals)
    print(f"\n📊 RESUMEN DE LA EJECUCIÓN:")
    print(f"👉 Total de promociones superiores al {MIN_DISCOUNT_PERCENT}% en Olímpica: {total_encontradas}")
    
    if total_encontradas == 0:
        print(f"ℹ️ No se capturaron productos con descuento mayor al {MIN_DISCOUNT_PERCENT}%.")
        return

    # 🌐 1. REGISTRAR TODAS LAS OFERTAS ACTIVAS EN EL BLOG (SIN FILTRAR POR HISTORIAL)
    try:
        import web_publisher
        for deal in deals:
            affiliate_url = convert_to_affiliate_link(deal["url"])
            web_publisher.publish_deal_to_web(
                comercio="Olímpica",
                title=deal["title"],
                price=f"${deal['price']} COP",
                discount=int(deal["discount"]),
                url=affiliate_url,
                image=deal.get("image")
            )
        web_publisher.sync_and_push_web()
        print("🌐 [WEB] Catálogo de Olímpica sincronizado con el blog y GitHub.")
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
                f"🔴⚪ <b>¡OFERTA OLÍMPICA — {deal['discount']:.0f}% OFF!</b>\n\n"
                f"📦 <b>{deal['title']}</b>\n\n"
                f"✅ <b>Precio Oferta: ${deal['price']} COP</b>\n\n"
                f"🛒 <a href='{affiliate_url}'><b>¡VER OFERTA EN OLÍMPICA!</b></a>"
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