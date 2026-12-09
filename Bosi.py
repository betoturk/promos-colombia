import sys
import asyncio
import json
import os
import random
import re
import warnings
from dotenv import load_dotenv
from playwright.async_api import async_playwright
from telegram import Bot
from telegram.constants import ParseMode

warnings.filterwarnings("ignore", category=DeprecationWarning)

if sys.platform == 'win32':
    try:
        asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
    except Exception:
        pass

# ==========================================
# 1. CONFIGURACIÓN Y VARIABLES DE ENTORNO
# ==========================================
load_dotenv()

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

HISTORY_FILE = "BOSIpublicados.json"
MIN_DISCOUNT_PERCENT = 50.0
DELAY_MIN = 8
DELAY_MAX = 15

CATEGORIES = [
    {
        "name": "Bosi Ofertas",
        "url": "https://www.bosi.com.co/ofertas"
    }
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
        url = f"https://www.bosi.com.co{url if url.startswith('/') else '/' + url}"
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
    sep = "&" if "?" in base_url else "?"
    return f"{base_url}{sep}utm_source=afiliados&utm_medium=canal_ofertas"

def parse_vtex_product(prod) -> dict:
    try:
        title = prod.get("productName") or prod.get("productTitle", "Producto Bosi")
        link = prod.get("linkText") or prod.get("link", "")
        if link and not link.startswith("http"):
            url = f"https://www.bosi.com.co/{link.lstrip('/')}/p"
        else:
            url = link

        items = prod.get("items", [])
        if not items:
            return None

        sellers = items[0].get("sellers", [])
        if not sellers:
            return None

        comm = sellers[0].get("commertialOffer", {})
        list_price = comm.get("ListPrice", 0)
        price = comm.get("Price", 0)
        spot_price = comm.get("spotPrice", price)

        final_price = spot_price if spot_price > 0 else price

        discount = 0
        if list_price > final_price and list_price > 0:
            discount = round(((list_price - final_price) / list_price) * 100)

        images = items[0].get("images", [])
        img_url = images[0].get("imageUrl", "") if images else ""

        if final_price > 0:
            return {
                "title": title,
                "price": final_price,
                "discount": discount,
                "url": url,
                "image": img_url
            }
    except Exception:
        pass
    return None

# ==========================================
# 3. SCRAPING CON API VTEX VÍA PLAYWRIGHT
# ==========================================
async def scrape_bosi_hybrid() -> list:
    deals = []
    seen_signatures = set()

    print("🚀 Iniciando extracción VTEX para Bosi Colombia (paginación dinámica hasta agotar)...")

    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=True,
            args=["--no-sandbox", "--disable-setuid-sandbox", "--disable-dev-shm-usage"]
        )
        context = await browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
            viewport={"width": 1440, "height": 900}
        )

        page = await context.new_page()

        print("📄 Inicializando sesión en bosi.com.co...")
        try:
            await page.goto("https://www.bosi.com.co/", wait_until="domcontentloaded", timeout=45000)
            await asyncio.sleep(2)
        except Exception as e:
            print(f"⚠️ Error inicializando home: {e}")

        for cat in CATEGORIES:
            print(f"\n📂 === EXPLORANDO CATEGORÍA: {cat['name']} ===")

            page_idx = 0
            page_size = 50
            max_safe_pages = 20
            cat_count = 0

            while page_idx < max_safe_pages:
                from_idx = page_idx * page_size
                to_idx = from_idx + page_size - 1

                print(f"   📄 Consultando lote {page_idx + 1} (desde {from_idx} hasta {to_idx})...")

                js_script = f"""
                async () => {{
                    const endpoints = [
                        '/api/catalog_system/pub/products/search?ft=ofertas&O=OrderByBestDiscountDESC&_from={from_idx}&_to={to_idx}',
                        '/api/catalog_system/pub/products/search?fq=H:ofertas&O=OrderByBestDiscountDESC&_from={from_idx}&_to={to_idx}',
                        '/api/catalog_system/pub/products/search?O=OrderByBestDiscountDESC&_from={from_idx}&_to={to_idx}'
                    ];
                    for (const ep of endpoints) {{
                        try {{
                            const res = await fetch(ep);
                            if (res.ok) {{
                                const data = await res.json();
                                if (Array.isArray(data) && data.length > 0) return data;
                            }}
                        }} catch (e) {{}}
                    }}
                    return [];
                }}
                """

                raw_products = await page.evaluate(js_script)

                if not raw_products or not isinstance(raw_products, list) or len(raw_products) == 0:
                    print(f"   ℹ️ No se obtuvieron más productos en este lote. Fin de la categoría.")
                    break

                print(f"   📦 Productos recibidos en este lote: {len(raw_products)}")

                for prod in raw_products:
                    parsed = parse_vtex_product(prod)
                    if not parsed:
                        continue

                    if parsed["discount"] >= MIN_DISCOUNT_PERCENT:
                        formatted_price = f"{int(parsed['price']):,}".replace(",", ".")
                        clean_url = clean_url_for_history(parsed["url"])
                        signature = make_product_signature(parsed["title"], formatted_price)

                        if signature not in seen_signatures:
                            seen_signatures.add(signature)
                            cat_count += 1
                            deals.append({
                                "title": parsed["title"],
                                "price": formatted_price,
                                "discount": parsed["discount"],
                                "url": clean_url,
                                "image": parsed["image"],
                                "signature": signature
                            })

                if len(raw_products) < page_size:
                    print(f"   🏁 Última página alcanzada (menos de {page_size} productos devueltos).")
                    break

                page_idx += 1
                await asyncio.sleep(0.5)

            print(f"   ✅ Ofertas >= {MIN_DISCOUNT_PERCENT:.0f}% detectadas en total: {cat_count}")

        await browser.close()

    return deals

# ==========================================
# 4. PUBLICACIÓN EN WEB Y TELEGRAM
# ==========================================
async def main():
    print("🚀 Iniciando proceso de scraping para Bosi Colombia...")

    published_history = load_history()
    print(f"ℹ️ Historial cargado: {len(published_history)} registros en '{HISTORY_FILE}'")

    deals = await scrape_bosi_hybrid()

    total_encontradas = len(deals)
    print(f"\n📊 RESUMEN DE LA EJECUCIÓN:")
    print(f"👉 Total de promociones superiores al {MIN_DISCOUNT_PERCENT:.0f}% en Bosi: {total_encontradas}")

    if total_encontradas == 0:
        print("ℹ️ No se encontraron productos que superen el umbral configurado.")
        return

    # 🌐 1. REGISTRAR TODAS LAS OFERTAS ACTIVAS EN EL BLOG (SIN FILTRAR)
    try:
        import web_publisher
        for deal in deals:
            affiliate_url = convert_to_affiliate_link(deal["url"])
            web_publisher.publish_deal_to_web(
                comercio="Bosi",
                title=deal["title"],
                price=f"${deal['price']} COP",
                discount=int(deal["discount"]),
                url=affiliate_url,
                image=deal.get("image")
            )
        web_publisher.sync_and_push_web()
        print("🌐 [WEB] Catálogo de Bosi sincronizado con el blog y GitHub.")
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
    print(f"👉 Ofertas nuevas para Telegram: {total_a_enviar}\n")

    if total_a_enviar == 0:
        print("ℹ️ No hay alertas nuevas para Telegram.")
        return

    async with Bot(token=TELEGRAM_BOT_TOKEN) as bot:
        enviadas_con_exito = 0

        for idx, deal in enumerate(ofertas_a_enviar, start=1):
            sig = deal["signature"]
            url = deal["url"]
            affiliate_url = convert_to_affiliate_link(url)

            message = (
                f"🟢 <b>¡OFERTA BOSI — {deal['discount']:.0f}% OFF!</b>\n\n"
                f"📦 <b>{deal['title']}</b>\n\n"
                f"✅ <b>Precio Oferta: ${deal['price']} COP</b>\n\n"
                f"🛒 <a href='{affiliate_url}'><b>¡VER OFERTA EN BOSI!</b></a>"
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
                published_history.add(sig)
                published_history.add(url)
                save_history(published_history)
                enviadas_con_exito += 1

                if idx < total_a_enviar:
                    delay = random.uniform(DELAY_MIN, DELAY_MAX)
                    await asyncio.sleep(delay)

        print(f"\n🎉 Proceso Telegram finalizado ({enviadas_con_exito} enviadas).")

if __name__ == "__main__":
    asyncio.run(main())