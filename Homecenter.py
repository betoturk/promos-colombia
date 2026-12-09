import asyncio
import io
import json as json_mod
import os
import random
import re
from dotenv import load_dotenv
from PIL import Image
from telegram import Bot
from telegram.constants import ParseMode
from telegram.request import HTTPXRequest
from playwright.async_api import async_playwright

# --------------------------------------------------------------
# 1️⃣  CARGA DE VARIABLES DE ENTORNO
# --------------------------------------------------------------
load_dotenv()

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
HISTORY_FILE = os.path.join(BASE_DIR, "HomecenterPublicados.json")

MIN_DISCOUNT_PERCENT = 50
DELAY_SECONDS = 10          # Tiempo exacto de 10 s entre publicaciones

# --------------------------------------------------------------
# 2️⃣  UTILIDADES DE URL Y HISTORIAL
# --------------------------------------------------------------
def clean_url(url: str) -> str:
    """Normaliza la URL eliminando parámetros y barra final."""
    if not url:
        return ""
    if not url.startswith("http"):
        url = f"https://www.homecenter.com.co{url}"
    clean = url.split("?")[0].split("#")[0]
    if clean.endswith("/"):
        clean = clean[:-1]
    return clean

def load_history() -> set:
    """Carga el conjunto de URLs ya publicadas."""
    if os.path.exists(HISTORY_FILE):
        try:
            with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                data = json_mod.load(f)
                return set(data) if isinstance(data, list) else set()
        except Exception:
            pass
    return set()

def save_history(published_urls: set):
    """Guarda el conjunto de URLs publicadas en disco."""
    try:
        with open(HISTORY_FILE, "w", encoding="utf-8") as f:
            json_mod.dump(list(published_urls), f, indent=4)
    except Exception as e:
        print(f"⚠️ Error guardando el historial: {e}")

def clean_title(raw_text: str) -> str:
    """Limpia el texto bruto eliminando precios, códigos y botones de la tarjeta."""
    if not raw_text:
        return "Producto Homecenter"

    cleaned = re.split(r'\$\s*[\d\.,]+', raw_text)[0]
    cleaned = re.split(r'agregar al carrito', cleaned, flags=re.IGNORECASE)[0]
    cleaned = re.sub(r'^(comparar\s*)+', '', cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r'^(nuevo\s*)+', '', cleaned, flags=re.IGNORECASE)
    cleaned = re.split(r'\(\d+\)', cleaned)[0]
    cleaned = re.split(r'-\d+%', cleaned)[0]
    cleaned = re.sub(r'\s+', ' ', cleaned).strip()
    return cleaned if len(cleaned) > 3 else "Producto Homecenter"

# --------------------------------------------------------------
# 3️⃣  UTILIDADES DE ENLACE AFILIADO
# --------------------------------------------------------------
def clean_url_for_history(url: str) -> str:
    if not url:
        return ""
    if not url.startswith("http"):
        url = f"https://www.homecenter.com.co{url if url.startswith('/') else '/' + url}"
    return url.split("?")[0].split("#")[0].rstrip("/")

def convert_to_affiliate_link(original_url: str) -> str:
    base_url = clean_url_for_history(original_url)
    sep = "&" if "?" in base_url else "?"
    return f"{base_url}{sep}utm_source=afiliados&utm_medium=canal_ofertas"

# --------------------------------------------------------------
# 4️⃣  EXTRACCIÓN DE PRODUCTOS (PLAYWRIGHT)
# --------------------------------------------------------------
async def extract_products_from_current_page(page, category_name):
    return await page.evaluate(
        r"""() => {
            const results = [];
            const links = document.querySelectorAll("a[href*='/product/']");
            
            links.forEach(a => {
                const href = a.href || "";
                if (href.includes("/content/") || href.includes("/cart") || href.includes("falabella.com") || href.includes("cmrpuntos")) {
                    return;
                }

                const card = a.closest("div[class*='card'], div[class*='pod'], article") || a.parentElement.parentElement;
                if (!card) return;

                const cardText = card.innerText || "";
                if (!cardText.includes("$")) return;

                let discountText = "No especificado";
                const badges = card.querySelectorAll("span, div, p, strong, badge");
                for (const b of badges) {
                    const t = b.textContent ? b.textContent.trim() : "";
                    const match = t.match(/^-\d+%$/);
                    if (match) {
                        discountText = match[0];
                        break;
                    }
                }

                if (!results.some(r => r.url === href)) {
                    results.push({
                        url: href,
                        cardText: cardText.replace(/\s+/g, " "),
                        discount: discountText
                    });
                }
            });
            return results;
        }"""
    )

async def get_exact_screenshot_for_deal(page, url):
    try:
        print(f"      🌐 Navegando a la oferta: {url}")
        await page.goto(url, wait_until="domcontentloaded", timeout=15000)
        await asyncio.sleep(2.5)
        
        try:
            close_btn = await page.query_selector("button[aria-label*='Cerrar'], .geoloc-notice__close, div[class*='close'] button")
            if close_btn:
                await close_btn.click()
                await asyncio.sleep(0.5)
        except Exception:
            pass

        await page.evaluate("window.scrollTo(0, 0)")
        await asyncio.sleep(0.5)

        return await page.screenshot(type="jpeg", quality=90, clip={"x": 50, "y": 0, "width": 1180, "height": 720})
    except Exception as e:
        print(f"      ⚠ No se pudo generar captura visual para {url}: {e}")
        return None

async def crawl_category(page, cat_info):
    cat_name = cat_info["name"]
    base_url = cat_info["url"]
    print(f"\n📂 Barrido masivo de categoría: {cat_name}")
    
    current_page_url = base_url
    page_num = 1
    all_category_products = []
    max_safe_pages = 5

    while current_page_url and page_num <= max_safe_pages:
        print(f"   📄 Leyendo página {page_num}: {current_page_url}")
        try:
            await page.goto(current_page_url, wait_until="domcontentloaded", timeout=15000)
            await asyncio.sleep(1.5)

            for _ in range(2):
                await page.mouse.wheel(0, 1000)
                await asyncio.sleep(0.3)

            products_in_page = await extract_products_from_current_page(page, cat_name)
            if not products_in_page:
                print(f"   ℹ No se encontraron productos en esta página o fin del catálogo.")
                break

            all_category_products.extend(products_in_page)

            next_page_url = await page.evaluate(
                r"""() => {
                    const nextBtn = Array.from(document.querySelectorAll("a, button")).find(el => {
                        const aria = el.getAttribute("aria-label") || "";
                        const text = el.textContent || "";
                        return aria.toLowerCase().includes("siguiente") || text.trim() === ">" || text.trim() === "Siguiente";
                    });
                    if (nextBtn && nextBtn.href) return nextBtn.href;
                    return null;
                }"""
            )

            if next_page_url and next_page_url != current_page_url:
                current_page_url = next_page_url
                page_num += 1
            else:
                break
        except Exception as e:
            print(f"   ⚠ Error en paginación de {cat_name}: {e}")
            break

    return all_category_products

# --------------------------------------------------------------
# 5️⃣  PUBLICACIÓN EN WEB Y TELEGRAM
# --------------------------------------------------------------
async def main():
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        print("❌ Faltan credenciales de Telegram en el archivo .env")
        return

    base_seed_urls = [
        "https://www.homecenter.com.co/homecenter-co/category/cat10330/sillas-de-escritorio-y-oficina/",
        "https://www.homecenter.com.co/homecenter-co/category/cat5230016/arboles-de-navidad/",
        "https://www.homecenter.com.co/homecenter-co/category/cat740116/televisores-y-smart-tv/",
        "https://www.homecenter.com.co/homecenter-co/category/cat290011/herramientas-y-maquinarias/?f.product.brandName=bauker",
        "https://www.homecenter.com.co/homecenter-co/category/cat10030/asadores-parrillas-y-bbq/",
        "https://www.homecenter.com.co/homecenter-co/category/cat10116/espejos/"
    ]

    history = load_history()
    print(f"📌 Historial cargado: {len(history)} productos ya publicados previamente.")

    telegram_request = HTTPXRequest(connect_timeout=30.0, read_timeout=30.0)

    bot = None
    for attempt in range(3):
        try:
            bot = Bot(token=TELEGRAM_BOT_TOKEN, request=telegram_request)
            await bot.initialize()
            print("🤖 Conexión con Telegram establecida exitosamente.")
            break
        except Exception as e:
            print(f"⚠ Intento {attempt+1} fallido al conectar con Telegram: {e}")
            if attempt == 2:
                print("❌ No se pudo establecer conexión con Telegram. Verifique su red.")
                return
            await asyncio.sleep(3)

    async with async_playwright() as p, bot:
        print("🚀 Iniciando navegador en segundo plano (headless)...")
        browser = await p.chromium.launch(
            headless=True,
            args=["--disable-blink-features=AutomationControlled", "--no-sandbox", "--disable-dev-shm-usage"]
        )
        
        context = await browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
            viewport={"width": 1280, "height": 800},
            locale="es-CO"
        )
        
        page = await context.new_page()

        for seed_url in base_seed_urls:
            clean_seed = clean_url(seed_url)
            
            category_products = await crawl_category(page, {"name": clean_seed.split("/")[-2], "url": clean_seed})
            print(f"   ✅ Productos totales escaneados en bloque: {len(category_products)}")

            category_deals_to_process = []

            for prod in category_products:
                try:
                    card_text = prod["cardText"]
                    clean_card_text = re.sub(r'[\u202a\u202c\u200e\u200f\xa0]', ' ', card_text)
                    money_matches = re.findall(r'\$\s*([\d\.,]+)', clean_card_text)
                    
                    prices = []
                    for m in money_matches:
                        base_val = m.split(',')[0]
                        digits = "".join(filter(str.isdigit, base_val))
                        if digits:
                            val = float(digits)
                            if val > 60000 and val not in prices:
                                prices.append(val)

                    spot_price = min(prices) if prices else 0
                    if spot_price == 0:
                        continue

                    price_str = f"{int(spot_price):,}".replace(",", ".")
                    title = clean_title(card_text)

                    real_disc = prod["discount"]
                    numeric_disc = 0
                    match_real = re.search(r'(\d+)', real_disc)
                    if match_real:
                        numeric_disc = int(match_real.group(1))

                    if numeric_disc >= MIN_DISCOUNT_PERCENT:
                        u = clean_url(prod["url"])
                        if not any(d["url"] == u for d in category_deals_to_process):
                            deal_item = {
                                "title": title,
                                "price": price_str,
                                "discount": real_disc,
                                "numeric_discount": numeric_disc,
                                "url": u
                            }
                            category_deals_to_process.append(deal_item)

                            # 🌐 Registrar siempre en el blog
                            try:
                                import web_publisher
                                affiliate_url = convert_to_affiliate_link(u)
                                web_publisher.publish_deal_to_web(
                                    comercio="Homecenter",
                                    title=title,
                                    price=f"${price_str} COP",
                                    discount=numeric_disc,
                                    url=affiliate_url,
                                    image=None
                                )
                            except Exception as web_err:
                                print(f"         ⚠️ Error al enviar a web: {web_err}")

                            print(f"         🔥 ¡OFERTA Detectada [{real_disc}]! {title[:30]}...")
                except Exception:
                    continue

            if category_deals_to_process:
                print(f"\n   📸 Procesando imágenes y publicaciones en Telegram para {len(category_deals_to_process)} ofertas...")
                
                for idx, deal in enumerate(category_deals_to_process, 1):
                    deal_url = deal["url"]

                    if deal_url in history:
                        print(f"         ℹ El producto ya fue publicado en Telegram anteriormente, se omite: {deal['title'][:30]}...")
                        continue

                    disc_clean = deal["discount"].replace("-", "").replace("%", "")
                    msg = f"<b>¡OFERTA HOMECENTER - {disc_clean}% OFF!</b>\n\n<b>{deal['title']}</b>\n\nPrecio Oferta: ${deal['price']} COP\n\n<a href='{deal['url']}'>VER OFERTA</a>"
                    
                    try:
                        history.add(deal_url)
                        save_history(history)

                        img_bytes = await get_exact_screenshot_for_deal(page, deal_url)
                        
                        if img_bytes:
                            try:
                                img = Image.open(io.BytesIO(img_bytes))
                                if img.mode in ("RGBA", "P"):
                                    background = Image.new("RGB", img.size, (255, 255, 255))
                                    if img.mode == "RGBA":
                                        background.paste(img, mask=img.split()[3])
                                    else:
                                        background.paste(img)
                                    img = background

                                target_size = (1000, 1000)
                                img.thumbnail(target_size, Image.Resampling.LANCZOS)
                                
                                new_img = Image.new("RGB", target_size, (255, 255, 255))
                                paste_x = (target_size[0] - img.width) // 2
                                paste_y = (target_size[1] - img.height) // 2
                                new_img.paste(img, (paste_x, paste_y))

                                buf = io.BytesIO()
                                new_img.save(buf, format="JPEG", quality=95)
                                buf.seek(0)

                                await bot.send_photo(chat_id=TELEGRAM_CHAT_ID, photo=buf, caption=msg, parse_mode=ParseMode.HTML)
                                print(f"         ✅ [Publicado con foto {idx}/{len(category_deals_to_process)}] {deal['title'][:30]}...")

                                if idx < len(category_deals_to_process):
                                    print(f"         ⏳ Esperando {DELAY_SECONDS} segundos para la siguiente publicación...")
                                    await asyncio.sleep(DELAY_SECONDS)
                            except Exception as e_img:
                                print(f"         ⚠ Error procesando imagen visual: {e_img}, se omite la oferta.")
                        else:
                            print(f"         ⚠ No se obtuvo captura visual, se omite la oferta.")
                    except Exception as e:
                        print(f"         ❌ Error general al publicar oferta: {e}")
            else:
                print(f"   ℹ No hay ofertas válidas para procesar en esta categoría.")

        await browser.close()

    # 🌐 Sincronizar y hacer push a GitHub de todo lo acumulado en Homecenter
    try:
        import web_publisher
        web_publisher.sync_and_push_web()
        print("🌐 [WEB] Catálogo de Homecenter sincronizado con el blog y GitHub.")
    except Exception as push_err:
        print(f"⚠️ Error en sync_and_push_web de Homecenter: {push_err}")

    print(f"\n==================================================")
    print(f"🎯 BARRIDO Y PUBLICACIÓN GLOBAL FINALIZADA.")
    print(f"==================================================")

if __name__ == "__main__":
    asyncio.run(main())