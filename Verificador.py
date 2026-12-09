import asyncio
from telegram import Bot

TOKEN = "8919303478:AAGnkgWKRtckOQm4LCLRwFTZhcnKMdIHiOA"
CHAT_ID = "-1004492137661"

async def test_bot():
    bot = Bot(token=TOKEN)
    await bot.send_message(
        chat_id=CHAT_ID,
        text="🚀 ¡Bot de Ofertas conectado correctamente a Telegram!"
    )

asyncio.run(test_bot())