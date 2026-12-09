import sys
import asyncio
import json
import os
import random
import re
from dotenv import load_dotenv
from telegram import Bot
from telegram.constants import ParseMode

if sys.platform == 'win32':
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

HISTORY_FILE = "PATpublicados.json"
MIN_DISCOUNT_PERCENT = 50.0
MAX_SAFE_PAGES = 15
PAGE_SIZE = 96

DELAY_MIN = 8
DELAY_MAX = 15

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "es-CO,es;q=0.9,en-US;q=0.8,en;q=0.7"
}

BASE_URL = "https://www.patprimo.com/ropa-en-oferta?cgid=P4000000&srule=Mayor-descuento"

# ==========================================
# 2. MANEJO DE HISTORIAL Y LINKS
# ==========================================
def clean_url_for_history(url: str) -> str:
    if not url:
        return ""
    if not url.startswith("http"):
        url = f"https://www.patprimo.com{url if url.startswith('/') else '/' + url}"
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
# 3. EXTRACCIÓN DE PRODUCTOS (PLAYWRIGHT + SFCC PARAMS)
# ==========================================
async def scrape_deals() -> list:
    from playwright.async_api import async_playwright
    
    deals = []
    seen_urls = set()

    print("🚀 Iniciando motor Playwright con paginación dinámica Salesforce (sz=96)...")
    
    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(
                headless=True,
                args=[
                    "--no-sandbox",
                    "--disable-setuid-sandbox",
                    "--disable-dev-shm-usage",
                    "--disable-blink-features=AutomationControlled"
                ]
            )
            
            context = await browser.new_context(
                user_agent=HEADERS["User-Agent"],
                viewport={"width": 1280, "height": 900}
            )
            page = await context.new_page()

            page_idx = 0
            stop_scraping = False

            while page_idx < MAX_SAFE_PAGES and not stop_scraping:
                start_offset = page_idx * PAGE_SIZE
                url_pagina = f"{BASE_URL}&start={start_offset}&sz={PAGE_SIZE}"
                print(f"📄 [Página {page_idx + 1}] Consultando bloque (start={start_offset}): {url_pagina}")

                try:
                    await page.goto(url_pagina, wait_until="domcontentloaded", timeout=30000)
                    await page.wait_for_timeout(3000)

                    for _ in range(5):
                        await page.mouse.wheel(0, 1500)
                        await page.wait_for_timeout(400)

                    cards_page = await page.evaluate('''() => {
                        const results = [];
                        const mainContent = document.querySelector('main') || document.body;
                        const cards = mainContent.querySelectorAll('.product-tile, .product, div[data-pid]');

                        cards.forEach(card => {
                            if (card.closest('footer') || card.closest('header') || card.closest('nav')) {
                                return;
                            }

                            const aTag = card.querySelector('a.link, a[href*=".html"], a[href*="/p"]');
                            let link = aTag ? aTag.getAttribute('href') : null;
                            if (!link && card.tagName === 'A') link = card.getAttribute('href');
                            if (!link) return;

                            const titleElem = card.querySelector('.pdp-link, .product-name, .tile-body .link, h2, h3');
                            const title = titleElem ? titleElem.innerText.trim() : "";

                            const imgElem = card.querySelector('img.tile-image, img');
                            const image = imgElem ? (imgElem.getAttribute('src') || imgElem.getAttribute('data-src')) : null;

                            const listPriceElem = card.querySelector('.strike-through, del, .pricing .list, .price .strike-through');
                            const salePriceElem = card.querySelector('.sales, .price-sales, .value, .price .sales');
                            
                            const listPriceText = listPriceElem ? listPriceElem.innerText : "";
                            const salePriceText = salePriceElem ? salePriceElem.innerText : "";
                            const rawText = card.innerText || "";

                            results.push({
                                link: link,
                                title: title,
                                image: image,
                                rawText: rawText,
                                listPriceText: listPriceText,
                                salePriceText: salePriceText
                            });
                        });

                        return results;
                    }''')

                    print(f"   -> Se capturaron {len(cards_page)} productos en este bloque.")

                    if len(cards_page) == 0:
                        print("   🏁 Alcanzado el final del catálogo de ofertas.")
                        break

                    valid_deals_in_page = 0
                    block_had_valid_discount = False

                    for item in cards_page:
                        title = item.get("title", "")
                        raw_text = item.get("rawText", "")
                        link = item.get("link", "")
                        l_text = item.get("listPriceText", "")
                        s_text = item.get("salePriceText", "")

                        title_lower = (title + " " + raw_text).lower()
                        if any(bad in title_lower for bad in ["terminos", "condiciones", "politica", "devoluciones", "contacto"]):
                            continue

                        if not title or len(title) < 3:
                            lines = [l.strip() for l in raw_text.split("\n") if len(l.strip()) > 3]
                            valid_lines = [l for l in lines if not any(x in l.lower() for x in ["$", "off", "%", "envío", "agregar", "talla"])]
                            title = valid_lines[0] if valid_lines else ""

                        if not title or len(title) < 3:
                            continue

                        full_url = f"https://www.patprimo.com{link}" if link.startswith("/") else link
                        clean_url = clean_url_for_history(full_url)

                        if clean_url in seen_urls:
                            continue

                        list_price = 0
                        spot_price = 0

                        try:
                            l_digits = "".join(filter(str.isdigit, l_text))
                            s_digits = "".join(filter(str.isdigit, s_text))
                            if l_digits and s_digits:
                                list_price = int(l_digits)
                                spot_price = int(s_digits)
                        except Exception:
                            pass

                        if list_price == 0 or spot_price == 0:
                            prices = re.findall(r'\$\s*([\d\.]+)', raw_text)
                            numeric_prices = []
                            for p in prices:
                                try:
                                    num = int(p.replace(".", ""))
                                    if num > 5000:
                                        numeric_prices.append(num)
                                except ValueError:
                                    pass
                            
                            if len(numeric_prices) >= 2:
                                sorted_p = sorted(list(set(numeric_prices)), reverse=True)
                                list_price = sorted_p[0]
                                spot_price = sorted_p[-1]

                        discount_num = 0.0
                        if list_price > spot_price and list_price > 0:
                            discount_num = round(((list_price - spot_price) / list_price) * 100)
                        else:
                            continue

                        if discount_num < MIN_DISCOUNT_PERCENT:
                            continue

                        block_had_valid_discount = True
                        seen_urls.add(clean_url)
                        formatted_price = f"{int(spot_price):,}".replace(",", ".")

                        img_url = item.get("image")
                        if img_url and img_url.startswith("//"):
                            img_url = "https:" + img_url

                        deals.append({
                            "title": title.strip(),
                            "price": formatted_price,
                            "discount": discount_num,
                            "url": clean_url,
                            "image": img_url
                        })
                        valid_deals_in_page += 1

                    print(f"   ✅ Ofertas >= {MIN_DISCOUNT_PERCENT:.0f}% en este bloque: {valid_deals_in_page}")

                    if not block_had_valid_discount and len(cards_page) > 0:
                        print("   📉 El bloque actual ya no contiene descuentos >= 50%. Finalizando paginación.")
                        break

                    if len(cards_page) < PAGE_SIZE:
                        print("   🏁 Última página del catálogo alcanzada.")
                        break

                    page_idx += 1
                    await asyncio.sleep(1)

                except Exception as e:
                    print(f"   ⚠️ Error cargando bloque start={start_offset}: {e}")
                    break

            await browser.close()

    except Exception as e:
        print(f"❌ Error en Playwright: {e}")

    return deals

# ==========================================
# 4. PUBLICACIÓN EN WEB Y TELEGRAM
# ==========================================
async def main():
    print("🚀 Iniciando proceso de scraping para PatPrimo (Salesforce CC)...")

    published_urls = load_history()
    deals = await scrape_deals()

    total_encontradas = len(deals)
    print(f"\n📊 RESUMEN DE LA EJECUCIÓN:")
    print(f"👉 Total de promociones superiores al {MIN_DISCOUNT_PERCENT:.0f}% en PatPrimo: {total_encontradas}")

    if total_encontradas == 0:
        print("ℹ️ No se capturaron productos con descuento mayor al nivel configurado.")
        return

    # 🌐 1. REGISTRAR TODAS LAS OFERTAS ACTIVAS EN EL BLOG (SIN FILTRAR POR HISTORIAL)
    try:
        import web_publisher
        for deal in deals:
            affiliate_url = convert_to_affiliate_link(deal["url"])
            web_publisher.publish_deal_to_web(
                comercio="Patprimo",
                title=deal["title"],
                price=f"${deal['price']} COP",
                discount=int(deal["discount"]),
                url=affiliate_url,
                image=deal.get("image")
            )
        web_publisher.sync_and_push_web()
        print("🌐 [WEB] Catálogo de Patprimo sincronizado con el blog y GitHub.")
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
        print(f"ℹ️ Todas las ofertas encontradas ya existen en '{HISTORY_FILE}'.")
        return

    async with Bot(token=TELEGRAM_BOT_TOKEN) as bot:
        enviadas_con_exito = 0

        for idx, deal in enumerate(ofertas_a_enviar, start=1):
            clean_url = clean_url_for_history(deal["url"])
            if clean_url in published_urls:
                continue

            affiliate_url = convert_to_affiliate_link(deal["url"])

            message = (
                f"🔵🔴 <b>¡OFERTA PATPRIMO — {deal['discount']:.0f}% OFF!</b>\n\n"
                f"📦 <b>{deal['title']}</b>\n\n"
                f"✅ <b>Precio Oferta: ${deal['price']} COP</b>\n\n"
                f"🛒 <a href='{affiliate_url}'><b>¡VER OFERTA EN PATPRIMO!</b></a>"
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

                print(f"[{idx}/{total_a_enviar}] ✅ Publicado: {deal['title']} (${deal['price']} COP)")
                published_urls.add(clean_url)
                save_history(published_urls)
                enviadas_con_exito += 1

                if idx < total_a_enviar:
                    delay = random.uniform(DELAY_MIN, DELAY_MAX)
                    await asyncio.sleep(delay)

            except Exception as e:
                print(f"❌ Error enviando '{deal['title']}': {e}")

        print(f"\n🎉 Proceso Patprimo finalizado. Se enviaron {enviadas_con_exito} publicaciones a Telegram.")

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except Exception as err:
        print(f"❌ Error en la ejecución principal: {err}")