import asyncio
from telegram import Bot

TOKEN = "8919303478:AAGnkgWKRtckOQm4LCLRwFTZhcnKMdIHiOA"

async def descubrir_chat_id():
    async with Bot(token=TOKEN) as bot:
        updates = await bot.get_updates()
        if not updates:
            print("⚠️ No hay eventos recientes.")
            print("👉 Envía un mensaje en tu canal/grupo (o reenvía uno al bot) y vuelve a ejecutar este script.")
            return

        for u in updates:
            if u.channel_post:
                print(f"✅ ¡Canal Detectado!")
                print(f"   Nombre: {u.channel_post.chat.title}")
                print(f"   CHAT_ID exacto: {u.channel_post.chat.id}")
            elif u.message:
                print(f"✅ ¡Chat Detectado!")
                print(f"   De: {u.message.chat.first_name}")
                print(f"   CHAT_ID exacto: {u.message.chat.id}")

if __name__ == "__main__":
    asyncio.run(descubrir_chat_id())