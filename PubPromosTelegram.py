import json
import os
import asyncio
from telegram import Bot
from dotenv import load_dotenv
from MLscraper_playwright import scrape_deals as extract_deals_playwright

load_dotenv()
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

# Archivo local para evitar enviar productos repetidos
HISTORY_FILE = "publicados.json"

def load_history():
    if os.path.exists(HISTORY_FILE):
        with open(HISTORY_FILE, "r") as f:
            return set(json.load(f))
    return set()

def save_history(published_urls):
    with open(HISTORY_FILE, "w") as f:
        json.dump(list(published_urls), f)

def convert_to_affiliate_link(original_url: str) -> str:
    # Aquí agregas tus parámetros de afiliado según la plataforma
    # Ejemplo básico:
    separator = "&" if "?" in original_url else "?"
    return f"{original_url}{separator}tag=tu_tag_afiliado-20"

async def main():
    bot = Bot(token=TELEGRAM_BOT_TOKEN)
    published_urls = load_history()
    
    # URL de la sección de ofertas a escanear
    target_url = "https://listado.mercadolibre.com.co/descuentos-50-o-mas"
    
    deals = await extract_deals_playwright()
    print(f"Se encontraron {len(deals)} ofertas con >= 50% de descuento.")

    for deal in deals:
        if deal["url"] in published_urls:
            continue # Omitir si ya fue publicada previamente
        
        affiliate_url = convert_to_affiliate_link(deal["url"])
        
        message = (
            f"🔥 <b>¡SUPER DESCUENTO — {deal['discount']:.0f}% OFF!</b> 🔥\n\n"
            f"📦 <b>{deal['title']}</b>\n"
            f"💰 <b>Precio: ${deal['price']}</b>\n\n"
            f"🛒 <a href='{affiliate_url}'><b>¡COMPRAR AHORA!</b></a>"
        )
        
        try:
            if deal["image"]:
                await bot.send_photo(chat_id=TELEGRAM_CHAT_ID, photo=deal["image"], caption=message, parse_mode="HTML")
            else:
                await bot.send_message(chat_id=TELEGRAM_CHAT_ID, text=message, parse_mode="HTML")
            
            print(f"Publicado: {deal['title']}")
            published_urls.add(deal["url"])
            save_history(published_urls)
            
            # Pausa respetuosa para evitar rate-limits de Telegram
            await asyncio.sleep(3)
        except Exception as e:
            print(f"Error publicando mensaje: {e}")

if __name__ == "__main__":
    asyncio.run(main())