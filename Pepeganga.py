import asyncio
import json
import os
import random
import sys
from dotenv import load_dotenv
from playwright.async_api import async_playwright
from telegram import Bot
from telegram.constants import ParseMode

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

BASE_URL = "https://www.pepeganga.com/outlet"
HISTORY_FILE = "PGpublicados.json"
MIN_DISCOUNT_PERCENT = 50
MAX_SAFE_PAGES = 20
DELAY_MIN = 8
DELAY_MAX = 15

IGNORE_TAGS = [
    "click me", "exclusivo pp gg", "exclusivo", "oferta",
    "descuento", "nuevo", "outlet", "envío gratis", "envio gratis"
]

# ==========================================
# 2. FUNCIONES DE UTILIDAD E HISTORIAL
# ==========================================
def clean_url_for_history(url: str) -> str:
    if not url:
        return ""
    if not url.startswith("http"):
        url = f"https://www.pepeganga.com{url if url.startswith('/') else '/' + url}"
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
# 3. SCRAPING CON PLAYWRIGHT
# ==========================================
async def scrape_all_deals() -> list:
    deals = []
    seen_urls = set()

    print(f"🔍 Escaneando Pepe Ganga Outlet con paginación dinámica (hasta {MAX_SAFE_PAGES} páginas)...")

    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=True,
            args=["--disable-blink-features=AutomationControlled", "--no-sandbox"]
        )
        context = await browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
            viewport={"width": 1280, "height": 800},
            locale="es-CO"
        )
        page = await context.new_page()

        page_num = 1
        empty_page_streak = 0

        while page_num <= MAX_SAFE_PAGES:
            page_url = f"{BASE_URL}?page={page_num}" if page_num > 1 else BASE_URL
            print(f"\n📄 Cargando página {page_num}: {page_url}")

            try:
                response = await page.goto(page_url, wait_until="domcontentloaded", timeout=30000)
                if response and response.status in (404, 500):
                    break

                await page.wait_for_timeout(3000)

                for _ in range(4):
                    await page.evaluate("window.scrollBy(0, 800)")
                    await page.wait_for_timeout(800)

                cards = await page.query_selector_all("a[href*='/p']")
                if not cards:
                    break

                found_in_page = 0
                valid_discount_in_page = 0

                for card in cards:
                    try:
                        href = await card.get_attribute("href")
                        if not href or "/p" not in href:
                            continue

                        full_url = href if href.startswith("http") else f"https://www.pepeganga.com{href if href.startswith('/') else '/' + href}"
                        clean_url = clean_url_for_history(full_url)

                        if not clean_url or clean_url in seen_urls:
                            continue

                        found_in_page += 1

                        parent = await card.evaluate_handle(
                            "node => node.closest('.vtex-product-summary-2-x-container') || node.closest('article') || node.parentElement"
                        )

                        img_elem = await parent.query_selector("img")
                        img_url = await img_elem.get_attribute("src") if img_elem else None
                        if img_url and img_url.startswith("//"):
                            img_url = f"https:{img_url}"

                        title = None
                        if img_elem:
                            title = await img_elem.get_attribute("alt") or await img_elem.get_attribute("title")

                        if not title or len(title.strip()) < 3:
                            title_elem = await parent.query_selector(
                                ".vtex-product-summary-2-x-brandName, .vtex-product-summary-2-x-productBrand, h2, h3, span[class*='productName']"
                            )
                            if title_elem:
                                title = await title_elem.inner_text()

                        text_content = await parent.evaluate("node => node.innerText")
                        if not text_content:
                            continue

                        lines = [line.strip() for line in text_content.split("\n") if line.strip()]

                        if not title:
                            for line in lines:
                                clean_line = line.lower()
                                if any(tag in clean_line for tag in IGNORE_TAGS):
                                    continue
                                if "%" in line or "$" in line or clean_line.startswith("-"):
                                    continue
                                title = line
                                break

                        if not title and lines:
                            title = lines[0]

                        title = title.strip() if title else "Producto en oferta"

                        prices = []
                        for line in lines:
                            if "$" in line:
                                clean_price = line.replace("$", "").replace(".", "").replace(",", "").strip()
                                if clean_price.isdigit():
                                    prices.append(int(clean_price))

                        if len(prices) >= 2:
                            list_price = max(prices)
                            spot_price = min(prices)

                            if list_price > spot_price and list_price > 0:
                                discount_num = round(((list_price - spot_price) / list_price) * 100)

                                if discount_num >= MIN_DISCOUNT_PERCENT:
                                    seen_urls.add(clean_url)
                                    formatted_price = f"{spot_price:,}".replace(",", ".")
                                    deals.append({
                                        "title": title,
                                        "price": formatted_price,
                                        "discount": discount_num,
                                        "url": full_url,
                                        "image": img_url
                                    })
                                    valid_discount_in_page += 1
                    except Exception:
                        continue

                print(f"   -> Encontradas {valid_discount_in_page} ofertas >={MIN_DISCOUNT_PERCENT}% en página {page_num}.")

                if found_in_page == 0:
                    empty_page_streak += 1
                    if empty_page_streak >= 2:
                        break
                else:
                    empty_page_streak = 0

                page_num += 1
                await asyncio.sleep(1)

            except Exception as e:
                print(f"⚠️ Error cargando página {page_num}: {e}")
                break

        await browser.close()

    return deals

# ==========================================
# 4. PUBLICACIÓN EN WEB Y TELEGRAM
# ==========================================
async def main():
    published_urls = load_history()
    deals = await scrape_all_deals()

    total_encontradas = len(deals)
    print(f"\n📊 RESUMEN DE LA EJECUCIÓN:")
    print(f"👉 Total promociones capturadas: {total_encontradas}")

    if total_encontradas == 0:
        print("ℹ️ No se capturaron productos.")
        return

    # 🌐 1. REGISTRAR TODAS LAS OFERTAS ACTIVAS EN EL BLOG (INDEPENDIENTEMENTE DE TELEGRAM)
    try:
        import web_publisher
        for deal in deals:
            web_publisher.publish_deal_to_web(
                comercio="Pepe Ganga",
                title=deal["title"],
                price=f"${deal['price']} COP",
                discount=int(deal["discount"]),
                url=convert_to_affiliate_link(deal["url"]),
                image=deal.get("image")
            )
        web_publisher.sync_and_push_web()
        print("🌐 [WEB] Catálogo de Pepe Ganga sincronizado con el blog y GitHub.")
    except Exception as web_err:
        print(f"⚠️ Error actualizando catálogo web: {web_err}")

    # 📲 2. FILTRAR OFERTAS NUEVAS PARA TELEGRAM
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        print("❌ Error: Credenciales de Telegram no configuradas.")
        return

    ofertas_a_enviar = [d for d in deals if clean_url_for_history(d["url"]) not in published_urls]
    total_a_enviar = len(ofertas_a_enviar)
    print(f"👉 Ofertas nuevas para publicar en Telegram: {total_a_enviar}\n")

    if total_a_enviar == 0:
        print(f"ℹ️ No hay alertas nuevas para Telegram.")
        return

    async with Bot(token=TELEGRAM_BOT_TOKEN) as bot:
        enviadas_con_exito = 0

        for idx, deal in enumerate(ofertas_a_enviar, start=1):
            clean_url = clean_url_for_history(deal["url"])
            if clean_url in published_urls:
                continue

            affiliate_url = convert_to_affiliate_link(deal["url"])

            message = (
                f"🟡🟡 <b>¡OFERTA PEPE GANGA — {deal['discount']:.0f}% OFF!</b>\n\n"
                f"📦 <b>{deal['title']}</b>\n\n"
                f"✅ <b>Precio Oferta: ${deal['price']} COP</b>\n\n"
                f"🛒 <a href='{affiliate_url}'><b>¡VER OFERTA EN PEPE GANGA!</b></a>"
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
                    await asyncio.sleep(random.uniform(DELAY_MIN, DELAY_MAX))

            except Exception as e:
                print(f"❌ Error enviando '{deal['title']}': {e}")

        print(f"\n🎉 Proceso Pepe Ganga finalizado ({enviadas_con_exito} enviadas).")

if __name__ == "__main__":
    asyncio.run(main())