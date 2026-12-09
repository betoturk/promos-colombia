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

if "PLAYWRIGHT_BROWSERS_PATH" in os.environ:
    del os.environ["PLAYWRIGHT_BROWSERS_PATH"]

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
HISTORY_FILE = "VELEZpublicados.json"
MIN_DISCOUNT_PERCENT = 50.0
DELAY_MIN = 8
DELAY_MAX = 15

OUTLET_URLS = [
    {"name": "Outlet Mujer Ropa", "url": "https://www.velez.com.co/outlet/mujer/ropa"},
    {"name": "Outlet Mujer Zapatos", "url": "https://www.velez.com.co/outlet/mujer/zapatos"},
    {"name": "Outlet Hombre Ropa", "url": "https://www.velez.com.co/outlet/hombre/ropa"},
    {"name": "Outlet Hombre Zapatos", "url": "https://www.velez.com.co/outlet/hombre/zapatos"}
]

# ==========================================
# 2. FUNCIONES DE UTILIDAD E HISTORIAL
# ==========================================
def clean_string(text: str) -> str:
    return re.sub(r'[^a-z0-9]', '', text.lower()) if text else ""

def make_product_signature(title: str, price: str) -> str:
    clean_price = re.sub(r'[^\d]', '', str(price))
    return f"{clean_string(title)}_{clean_price}"

def clean_url_for_history(url: str) -> str:
    if not url:
        return ""
    if not url.startswith("http"):
        url = f"https://www.velez.com.co{url if url.startswith('/') else '/' + url}"
    return url.split("?")[0].split("#")[0].rstrip("/")

def load_history() -> set:
    if os.path.exists(HISTORY_FILE):
        try:
            with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                return set(json.load(f))
        except Exception:
            return set()
    return set()

def save_history(published_items: set):
    try:
        with open(HISTORY_FILE, "w", encoding="utf-8") as f:
            json.dump(list(published_items), f, indent=4)
    except Exception as e:
        print(f"⚠️ Error guardando historial de Vélez: {e}")

def convert_to_affiliate_link(original_url: str) -> str:
    base_url = clean_url_for_history(original_url)
    sep = "&" if "?" in base_url else "?"
    return f"{base_url}{sep}utm_source=afiliados&utm_medium=canal_ofertas"

# ==========================================
# 3. SCRAPING CON PLAYWRIGHT
# ==========================================
async def scrape_velez_with_images() -> list:
    deals = []
    seen_signatures = set()

    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=True,
            args=["--disable-blink-features=AutomationControlled", "--no-sandbox"]
        )
        context = await browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
            viewport={"width": 1280, "height": 800},
            locale="es-CO"
        )
        page = await context.new_page()

        for cat in OUTLET_URLS:
            try:
                print(f"🔎 Escaneando categoría: {cat['name']}...")
                await page.goto(cat["url"], wait_until="domcontentloaded", timeout=45000)
                await asyncio.sleep(3)

                for _ in range(4):
                    await page.evaluate("window.scrollBy(0, 800)")
                    await asyncio.sleep(0.8)

                products_data = await page.evaluate("""() => {
                    const products = [];
                    document.querySelectorAll('.vtex-product-summary-2-x-container').forEach(c => {
                        const title = c.querySelector('.vtex-product-summary-2-x-productBrand')?.innerText;
                        const linkEl = c.querySelector('a');
                        const url = linkEl ? linkEl.href : null;
                        const imgEl = c.querySelector('img');
                        const img = imgEl ? (imgEl.getAttribute('src') || imgEl.getAttribute('data-src')) : null;
                        const prices = c.innerText.match(/\\$\\s*([\\d\\.]+)/g);
                        if (title && url && prices && prices.length >= 2) {
                            products.push({
                                title: title.trim(),
                                url: url,
                                original: prices[0],
                                final: prices[1],
                                image: img
                            });
                        }
                    });
                    return products;
                }""")

                for prod in products_data:
                    try:
                        final_digits = re.sub(r'[^\d]', '', str(prod.get("final", "")))
                        orig_digits = re.sub(r'[^\d]', '', str(prod.get("original", "")))
                        if not final_digits or not orig_digits:
                            continue

                        final_val = float(final_digits)
                        orig_val = float(orig_digits)
                        if orig_val <= final_val or orig_val <= 0 or final_val <= 0:
                            continue

                        disc = round(((orig_val - final_val) / orig_val) * 100)
                        if disc >= MIN_DISCOUNT_PERCENT:
                            sig = make_product_signature(prod["title"], str(int(final_val)))
                            clean_url = clean_url_for_history(prod["url"])
                            img_url = prod.get("image")
                            if img_url and img_url.startswith("//"):
                                img_url = f"https:{img_url}"

                            if sig not in seen_signatures and clean_url:
                                seen_signatures.add(sig)
                                deals.append({
                                    "title": prod["title"],
                                    "price": f"{int(final_val):,}".replace(",", "."),
                                    "original": f"{int(orig_val):,}".replace(",", "."),
                                    "discount": disc,
                                    "url": clean_url,
                                    "image": img_url,
                                    "signature": sig
                                })
                    except Exception:
                        continue
            except Exception as e:
                print(f"⚠️ Error escaneando categoría {cat['name']}: {e}")
                continue

        await browser.close()

    return deals

# ==========================================
# 4. PUBLICACIÓN EN WEB Y TELEGRAM
# ==========================================
async def main():
    print("🚀 Iniciando proceso de scraping para Vélez...")
    history = load_history()
    deals = await scrape_velez_with_images()

    if not deals:
        print("ℹ️ No se encontraron ofertas en Vélez.")
        return

    # ----------------------------------------------------------
    # 1️⃣ Publicar ofertas en la Base de Datos y sincronizar GitHub
    # ----------------------------------------------------------
    try:
        import web_publisher
        for deal in deals:
            affiliate_url = convert_to_affiliate_link(deal["url"])
            web_publisher.publish_deal_to_web(
                comercio="Vélez",
                title=deal["title"],
                price=f"${deal['price']} COP",
                discount=int(deal["discount"]),
                url=affiliate_url,
                image=deal.get("image")
            )
        web_publisher.sync_and_push_web()
        print("🌐 [WEB] Catálogo de Vélez sincronizado con el blog y GitHub.")
    except Exception as web_err:
        print(f"⚠️ Error al enviar a web: {web_err}")

    # ----------------------------------------------------------
    # 2️⃣ Enviar ofertas nuevas a Telegram
    # ----------------------------------------------------------
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        print("❌ Error: Credenciales de Telegram no configuradas.")
        return

    ofertas_a_enviar = [d for d in deals if d["signature"] not in history and d["url"] not in history]
    print(f"👉 Ofertas nuevas para Telegram: {len(ofertas_a_enviar)}\n")

    if not ofertas_a_enviar:
        print("ℹ️ No hay alertas nuevas para Telegram.")
        return

    async with Bot(token=TELEGRAM_BOT_TOKEN) as bot:
        for idx, deal in enumerate(ofertas_a_enviar, start=1):
            affiliate_url = convert_to_affiliate_link(deal["url"])
            msg = (
                f"🔥 <b>¡OFERTA VÉLEZ — {deal['discount']}% OFF!</b>\n\n"
                f"📦 <b>{deal['title']}</b>\n\n"
                f"❌ Antes: <s>${deal['original']} COP</s>\n"
                f"✅ <b>Ahora: ${deal['price']} COP</b>\n\n"
                f"🛒 <a href='{affiliate_url}'>VER OFERTA</a>"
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

                print(f"[{idx}/{len(ofertas_a_enviar)}] ✅ Publicado en Telegram: {deal['title']}")
                history.add(deal["signature"])
                history.add(deal["url"])
                save_history(history)

                if idx < len(ofertas_a_enviar):
                    await asyncio.sleep(random.uniform(DELAY_MIN, DELAY_MAX))
            except Exception as e:
                print(f"❌ Error enviando a Telegram: {e}")

if __name__ == "__main__":
    asyncio.run(main())