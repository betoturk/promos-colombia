import sys
import asyncio
import time
import warnings
import importlib
import web_publisher          # <--  NUEVO: importamos el módulo que gestiona la BD y el push a GitHub

# Silenciar advertencias de EventLoop en Windows
warnings.filterwarnings("ignore", category=DeprecationWarning)

if sys.platform == 'win32':
    try:
        asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
    except Exception:
        pass

# Lista de todos los comercios planificados y sus nombres de archivo correspondientes
POTENTIAL_SCRAPERS = [
    {"name": "Vélez", "module": "Velez"},
    {"name": "Gef", "module": "Gef"},
    {"name": "Éxito", "module": "Exito"},
    {"name": "Olímpica", "module": "Olimpica"},
    {"name": "Falabella", "module": "Falabella"},
    {"name": "Patprimo", "module": "Patprimo"},
    {"name": "Bosi", "module": "Bosi"},
    {"name": "Easy", "module": "Easy"},
    {"name": "Pepe Ganga", "module": "Pepeganga"},
    {"name": "Arturo Calle", "module": "Arturocalle"},
    {"name": "Mercado Libre", "module": "Mercadolibre"},
    {"name": "Alkosto", "module": "Alkosto"},
    {"name": "Homecenter", "module": "Homecenter"},
    {"name": "Jumbo", "module": "Jumbo"},
]

async def run_suite():
    active_scrapers = []    
    
    # Carga dinámica: solo agrega los scrapers cuyos archivos existan físicamente
    for item in POTENTIAL_SCRAPERS:
        try:
            mod = importlib.import_module(item["module"])
            if hasattr(mod, "main"):
                active_scrapers.append({"name": item["name"], "module": item["module"], "func": mod.main})
            else:
                print(f"⚠️ El archivo '{item['module']}.py' existe pero no expone una función 'main()'.")
        except ModuleNotFoundError:
            print(f"ℹ️ Archivo '{item['module']}.py' no encontrado todavía. Se omitirá por ahora.")

    total = len(active_scrapers)
    if total == 0:
        print("\n❌ No se encontró ningún script de scraping disponible para ejecutar.")
        return

    print("\n" + "=" * 50)
    print(f"🚀 INICIANDO SUITE DE SCRAPING ({total} TIENDAS DISPONIBLES)")
    print("==================================================\n")

    start_global = time.time()

    for idx, scraper in enumerate(active_scrapers, start=1):
        name = scraper["name"]
        print(f"\n▶️ [{idx}/{total}] EJECUTANDO TIENDA: {name.upper()}")
        print("-" * 50)

        start_time = time.time()
        try:
            # Soporta tanto funciones asíncronas como síncronas
            if asyncio.iscoroutinefunction(scraper["func"]):
                await scraper["func"]()
            else:
                await asyncio.to_thread(scraper["func"])
                
            elapsed = time.time() - start_time
            print(f"\n✅ [{name}] Finalizado con éxito en {elapsed:.2f} segundos.")

        except Exception as e:
            print(f"\n❌ [{name}] Error durante la ejecución: {e}")

        # Pausa de cortesía entre tiendas
        if idx < total:
            print("\n⏳ Esperando 10 segundos antes de pasar a la siguiente tienda...")
            await asyncio.sleep(10)

    total_time = time.time() - start_global
    print("\n==================================================")
    print(f"🎉 SUITE COMPLETA FINALIZADA EN {total_time / 60:.2f} MINUTOS.")
    print("==================================================")

async def main_loop():
    # Bucle infinito para reiniciar la suite automáticamente al finalizar
    while True:
        await run_suite()
        # ---- NUEVO: publicar en el blog ----
        import web_publisher               # import local para evitar problemas de carga circular
        web_publisher.sync_and_push_web()  # genera web_data.json y hace git push
        # --------------------------------
        print("\n🔄 Ciclo completado. Pausando 5 minutos antes de reiniciar la suite completa...\n")
        await asyncio.sleep(300)

if __name__ == "__main__":
    try:
        asyncio.run(main_loop())
    except KeyboardInterrupt:
        print("\n⛔ Proceso cancelado por el usuario.")
    except Exception as err:
        print(f"\n❌ Error fatal en el orquestador: {err}")