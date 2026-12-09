import sqlite3
import json
import os
import subprocess

DB_PATH = "promos_web.db"
OUTPUT_JSON = "web_data.json"

def init_web_db():
    """Inicializa la base de datos SQLite para la web si no existe."""
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS promociones_web (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            comercio TEXT NOT NULL,
            titulo TEXT,
            precio_oferta TEXT,
            descuento_percent INTEGER,
            url_product TEXT UNIQUE,
            url_final TEXT,
            imagen_url TEXT,
            timestamp TEXT DEFAULT (datetime('now', 'localtime'))
        )
    ''')
    conn.commit()
    conn.close()

def publish_deal_to_web(comercio: str, title: str, price: str, discount: int, url: str, image: str):
    """
    Guarda o actualiza una oferta activa en la BD local y regenera el JSON.
    """
    init_web_db()
    
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    
    try:
        cursor.execute('''
            INSERT INTO promociones_web (comercio, titulo, precio_oferta, descuento_percent, url_product, url_final, imagen_url)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(url_product) DO UPDATE SET
                precio_oferta = excluded.precio_oferta,
                descuento_percent = excluded.descuento_percent,
                imagen_url = excluded.imagen_url,
                timestamp = datetime('now', 'localtime')
        ''', (
            comercio,
            title,
            str(price),
            discount,
            url,
            url,
            image
        ))
        conn.commit()
    except Exception as e:
        print(f"⚠️ [WEB_PUBLISHER] Error guardando {comercio}: {e}")
    finally:
        conn.close()

def sync_and_push_web():
    """Genera el JSON final y realiza el push a GitHub Pages."""
    _generate_json_for_web()
    push_to_github()

def push_to_github():
    """Sube automáticamente el web_data.json a GitHub."""
    try:
        print("🔄 [WEB] Subiendo web_data.json a GitHub...")
        subprocess.run(["git", "add", "web_data.json"], check=False, capture_output=True)
        subprocess.run(["git", "commit", "-m", "Auto-update promociones web"], check=False, capture_output=True)
        result = subprocess.run(["git", "push"], check=False, capture_output=True, text=True)
        if result.returncode == 0:
            print("🚀 [WEB] ¡GitHub Pages actualizado con éxito!")
        else:
            print(f"ℹ️ [WEB] Git Push respuesta: {result.stderr.strip() or result.stdout.strip()}")
    except Exception as e:
        print(f"⚠️ [WEB] No se pudo ejecutar Git Push: {e}")

def _generate_json_for_web():
    """Exporta los últimos 100 productos activos a web_data.json."""
    if not os.path.exists(DB_PATH):
        return
        
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("SELECT comercio, titulo, precio_oferta, descuento_percent, url_product, url_final, imagen_url, timestamp FROM promociones_web ORDER BY timestamp DESC LIMIT 100")
    rows = cursor.fetchall()
    conn.close()
    
    promos_json = []
    for row in rows:
        promos_json.append({
            "comercio": row[0],
            "titulo": row[1],
            "precio_oferta": row[2],
            "descuento_percent": row[3],
            "url_product": row[4],
            "url_final": row[5],
            "imagen_url": row[6],
            "fecha": row[7]
        })
        
    with open(OUTPUT_JSON, 'w', encoding='utf-8') as f:
        json.dump(promos_json, f, ensure_ascii=False, indent=4)

if __name__ == "__main__":
    init_web_db()
    sync_and_push_web()
    print("✅ Módulo Web Publisher ejecuto sincronización completa.")