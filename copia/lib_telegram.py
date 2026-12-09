import os
from telegram import Bot
from dotenv import load_dotenv

load_dotenv()

BOT = Bot(token=os.getenv("TELEGRAM_BOT_TOKEN"))
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

async def enviar_oferta(deal, affiliate_tag="tag=tu_tag_default-20"):
    separator = "&" if "?" in deal["url"] else "?"
    affiliate_url = f"{deal['url']}{separator}{affiliate_tag}"
    
    message = (
        f"🔥 <b>¡SUPER DESCUENTO — {deal['discount']:.0f}% OFF!</b> 🔥\n\n"
        f"📦 <b>{deal['title']}</b>\n"
        f"💰 <b>Precio: ${deal['price']}</b>\n\n"
        f"🛒 <a href='{affiliate_url}'><b>¡COMPRAR AHORA!</b></a>"
    )
    
    if deal.get("image"):
        await BOT.send_photo(chat_id=CHAT_ID, photo=deal["image"], caption=message, parse_mode="HTML")
    else:
        await BOT.send_message(chat_id=CHAT_ID, text=message, parse_mode="HTML")
