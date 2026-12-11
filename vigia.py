import os
import json
import requests
import feedparser
from datetime import datetime, timezone, timedelta
from google import genai
from google.genai import types

GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]
NTFY_TOPIC = os.environ["NTFY_TOPIC"]
HISTORIAL_FILE = "vistos.json"
FEED_OUTPUT_FILE = "feed.json"

client = genai.Client(api_key=GEMINI_API_KEY)

def cargar_json(ruta, defecto):
    if os.path.exists(ruta):
        with open(ruta, "r", encoding="utf-8") as f:
            return json.load(f)
    return defecto

def guardar_json(ruta, datos):
    with open(ruta, "w", encoding="utf-8") as f:
        json.dump(datos, f, ensure_ascii=False, indent=2)

def obtener_epic_gratis():
    url = "https://store-site-backend-static.ak.epicgames.com/freeGamesPromotions?locale=es-MX&country=MX"
    items = []
    try:
        data = requests.get(url, timeout=15).json()
        juegos = data["data"]["Catalog"]["searchStore"]["elements"]
        for j in juegos:
            promos = j.get("promotions")
            if promos and promos.get("promotionalOffers"):
                slug = j.get("productSlug") or j.get("urlSlug")
                oferta = promos["promotionalOffers"][0]["promotionalOffers"][0]
                items.append({
                    "apartado": "Juegos y Ofertas",
                    "titulo": f"[EPIC GRATIS] {j['title']}",
                    "enlace": f"https://store.epicgames.com/es-MX/p/{slug}",
                    "resumen": j.get("description", "")[:250],
                    "expira": oferta.get("endDate", "")
                })
    except Exception as e:
        print("Error Epic:", e)
    return items

def recolectar_novedades(vistos):
    fuentes = cargar_json("fuentes.json", {})
    nuevos = []
    headers = {"User-Agent": "Mozilla/5.0 (VigiaPersonal/1.0)"}

    for item in obtener_epic_gratis():
        if item["enlace"] not in vistos:
            nuevos.append(item)

    for apartado, urls in fuentes.items():
        for url in urls:
            try:
                resp = requests.get(url, headers=headers, timeout=15)
                feed = feedparser.parse(resp.content)
                for entry in feed.entries[:5]:
                    link = entry.get("link", "")
                    if link and link not in vistos:
                        nuevos.append({
                            "apartado": apartado,
                            "titulo": entry.get("title", ""),
                            "enlace": link,
                            "resumen": entry.get("summary", "")[:250],
                            "expira": ""
                        })
            except Exception as e:
                print(f"Error leyendo {url}: {e}")
    return nuevos

def analizar_con_gemini(items):
    ahora_iso = datetime.now(timezone.utc).isoformat()
    prompt = f"""
    Fecha actual UTC: {ahora_iso}.
    Analiza esta lista de novedades.
    REGLA DE URGENCIA:
 - "urgente": true SOLO si es algo gratis o con descuento fuerte por TIEMPO LIMITADO o cupo corto (juegos gratis Epic/Steam/GOG/Prime, cursos gratis temporales, software de pago gratis temporalmente, campañas espaciales participativas gratis como enviar tu nombre, foto o un píxel al espacio, pases de abordaje de misiones o ciencia ciudadana, ebooks gratis, ofertas flash).
- "urgente": false si es solo una noticia general (ingeniería, robótica, tecnología, juegos de moda, avances científicos sin registro público) sin regalo ni límite corto.

    Devuelve ÚNICAMENTE un arreglo JSON válido con objetos que tengan:
    - "apartado": string
    - "titulo": string (traducido al español, claro y atractivo)
    - "resumen": string (máximo 2 líneas en español explicando qué es y cómo obtenerlo)
    - "enlace": string
    - "urgente": boolean
    - "cupon": string (código promocional si aparece en el texto, si no existe pon "")
    - "expira": string (fecha ISO-8601 UTC estimada si es urgente, ej. sumar 24h o 7 días a la fecha actual si no viene explícita; si no es urgente pon "")
    - "relevante": boolean (false si es spam o basura)

    Lista:
    {json.dumps(items, ensure_ascii=False)}
    """
    response = client.models.generate_content(
        model="gemini-3.8-flash",
        contents=prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            temperature=0.2
        )
    )
    return json.loads(response.text)

def enviar_ntfy(alerta):
    titulo = f"[{alerta['apartado']}] {alerta['titulo']}"
    requests.post(
        f"https://ntfy.sh/{NTFY_TOPIC}",
        data=alerta["resumen"].encode("utf-8"),
        headers={
            "Title": titulo.encode("utf-8"),
            "Click": alerta["enlace"],
            "Priority": "high",
            "Tags": "rotating_light,gift"
        }
    )

def main():
    vistos = set(cargar_json(HISTORIAL_FILE, []))
    feed_actual = cargar_json(FEED_OUTPUT_FILE, [])
    nuevos = recolectar_novedades(vistos)

    if not nuevos:
        print("Sin novedades.")
        return

    resultados = analizar_con_gemini(nuevos)
    ahora = datetime.now(timezone.utc).isoformat()

    for idx, res in enumerate(resultados):
        if not res.get("relevante", True):
            continue
        if res.get("urgente"):
            enviar_ntfy(res)
        
        feed_actual.insert(0, {
            "id": f"item_{int(datetime.now().timestamp())}_{idx}",
            "apartado": res["apartado"],
            "titulo": res["titulo"],
            "resumen": res["resumen"],
            "enlace": res["enlace"],
            "urgente": res["urgente"],
            "cupon": res.get("cupon", ""),
            "expira": res.get("expira", ""),
            "fecha": ahora
        })

    for item in nuevos:
        vistos.add(item["enlace"])

    guardar_json(HISTORIAL_FILE, list(vistos)[-1000:])
    guardar_json(FEED_OUTPUT_FILE, feed_actual[:80])

if __name__ == "__main__":
    main()
