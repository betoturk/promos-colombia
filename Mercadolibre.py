import asyncio
import json
import os
import re
import sys
from bs4 import BeautifulSoup
from playwright.async_api import async_playwright
from lib_telegram import enviar_oferta
from lib_history import ya_fue_publicado, marcar_como_publicado

if sys.platform == "win32":
    try:
        asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
    except Exception:
        pass

MIN_DISCOUNT_PERCENT = 50.0


def clean_url(url: str) -> str:
    """Limpia la URL quitando parámetros de rastreo innecesarios."""
    if not url:
        return ""
    return url.split("?")[0].split("#")[0].strip()


def convert_to_affiliate_link(original_url: str) -> str:
    """
    Formatea la URL limpia para uso web/afiliados.
    """
    base = clean_url(original_url)
    if not base:
        return ""
    sep = "&" if "?" in base else "?"
    return f"{base}{sep}tag=ofertas_colombia-20"


# ==========================================
# SCRAPING CON PLAYWRIGHT
# ==========================================
async def scrape_deals() -> list:
    deals = []
    seen_urls = set()
    target_url = "https://www.mercadolibre.com.co/ofertas"
    print(f"🔍 Escaneando la tienda: {target_url}")

    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=True,
            args=["--disable-blink-features=AutomationControlled", "--no-sandbox"]
        )
        context = await browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
            viewport={"width": 1366, "height": 768},
            locale="es-CO"
        )
        page = await context.new_page()
        await page.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")

        try:
            await page.goto(target_url, wait_until="domcontentloaded", timeout=60000)
            await page.wait_for_selector("a", timeout=15000)

            # Scroll progresivo para cargar imágenes perezosas (lazy loading)
            for _ in range(5):
                await page.evaluate("window.scrollBy(0, 850)")
                await page.wait_for_timeout(1500)

            html_content = await page.content()
        except Exception as e:
            print(f"❌ Error durante la navegación con Playwright: {e}")
            await browser.close()
            return []

        await browser.close()

    soup = BeautifulSoup(html_content, "html.parser")
    products = soup.select(".poly-card") or soup.select(".ui-search-layout__item")

    for prod in products:
        try:
            title_elem = prod.select_one(".poly-component__title") or prod.select_one(".ui-search-item__title")
            title = title_elem.get_text(strip=True) if title_elem else None

            link_elem = prod.select_one("a.poly-component__title") or prod.select_one("a.ui-search-link") or prod.select_one("a[href]")
            raw_url = link_elem.get("href") if link_elem else None
            clean_prod_url = clean_url(raw_url)
            if not clean_prod_url or clean_prod_url in seen_urls:
                continue

            discount_elem = prod.select_one(".poly-component__discount") or prod.select_one(".ui-search-price__second-line__label")
            discount_text = discount_elem.get_text(strip=True) if discount_elem else "0%"
            discount_digits = re.findall(r"\d+", discount_text)
            discount_num = float(discount_digits[0]) if discount_digits else 0.0

            price_box = prod.select_one(".poly-component__price") or prod
            current_price_elem = price_box.select_one(".andes-money-amount__fraction") or price_box.select_one(".price-tag-fraction")
            if current_price_elem and current_price_elem.get_text(strip=True):
                price = current_price_elem.get_text(strip=True)
            else:
                found_numbers = re.findall(r"\b\d{1,3}(?:\.\d{3})+\b|\b\d{4,}\b", price_box.get_text())
                price = found_numbers[0] if found_numbers else "Consultar"

            img_elem = prod.select_one("img")
            img_url = (img_elem.get("data-src") or img_elem.get("src")) if img_elem else None
            if img_url and img_url.startswith("//"):
                img_url = f"https:{img_url}"

            if title and clean_prod_url and discount_num >= MIN_DISCOUNT_PERCENT:
                seen_urls.add(clean_prod_url)
                deals.append({
                    "title": title,
                    "price": price,
                    "discount": discount_num,
                    "url": clean_prod_url,
                    "image": img_url
                })
        except Exception:
            continue

    return deals


# ==========================================
# PUBLICACIÓN EN WEB Y TELEGRAM
# ==========================================
async def main():
    deals = await scrape_deals()
    if not deals:
        print("ℹ️ No se capturaron ofertas en esta iteración de Mercado Libre.")
        return

    # ----------------------------------------------------------
    # 1️⃣ Publicación en la BD Local y sincronización con GitHub
    # ----------------------------------------------------------
    try:
        import web_publisher
        for deal in deals:
            aff_url = convert_to_affiliate_link(deal["url"])
            formatted_price = str(deal["price"]).strip()
            if not formatted_price.startswith("$"):
                formatted_price = f"${formatted_price} COP"
            elif not formatted_price.endswith("COP"):
                formatted_price = f"{formatted_price} COP"

            web_publisher.publish_deal_to_web(
                comercio="Mercado Libre",
                title=deal["title"],
                price=formatted_price,
                discount=int(deal["discount"]),
                url=aff_url,
                image=deal.get("image")
            )
        web_publisher.sync_and_push_web()
        print("🌐 [WEB] Catálogo de Mercado Libre sincronizado con el blog y GitHub.")
    except Exception as web_err:
        print(f"⚠️ Error actualizando catálogo web: {web_err}")

    # ----------------------------------------------------------
    # 2️⃣ Enviar ofertas no publicadas previamente a Telegram
    # ----------------------------------------------------------
    for deal in deals:
        if not ya_fue_publicado(deal["url"], "mercadolibre"):
            await enviar_oferta(deal, affiliate_tag="tag=ofertas_colombia-20")
            marcar_como_publicado(deal["url"], "mercadolibre")
            await asyncio.sleep(5)


if __name__ == "__main__":
    asyncio.run(main())