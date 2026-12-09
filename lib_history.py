import json
import os

def ya_fue_publicado(url, tienda):
    archivo = f"{tienda}_publicados.json"
    if not os.path.exists(archivo):
        return False
    with open(archivo, "r", encoding="utf-8") as f:
        history = set(json.load(f))
    return url in history

def marcar_como_publicado(url, tienda):
    archivo = f"{tienda}_publicados.json"
    history = set()
    if os.path.exists(archivo):
        with open(archivo, "r", encoding="utf-8") as f:
            history = set(json.load(f))
    
    history.add(url)
    with open(archivo, "w", encoding="utf-8") as f:
        json.dump(list(history), f, indent=4)
