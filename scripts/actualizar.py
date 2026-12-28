"""Actualiza data/noticias.json para FastFact.

1. Lee los RSS de todos los medios de config/medios.json.
2. Si hay suficientes noticias nuevas, pide a Claude que agrupe los titulares
   que hablan del mismo hecho, elija los más relevantes y escriba un resumen
   neutral de cada uno.
3. Guarda el resultado para que la app lo lea.

Variables de entorno:
  ANTHROPIC_API_KEY   clave de la API de Claude (secreto de GitHub).
  ANTHROPIC_WORKSPACE_ID  solo si la clave no pertenece a un espacio de trabajo.
  FASTFACT_MODELO     modelo de Claude (por defecto claude-haiku-5-5).
  FASTFACT_ESFUERZO   low | medium | high (por defecto low).
  FASTFACT_MIN_NUEVAS noticias nuevas necesarias para volver a llamar a la IA (por defecto 10).
  FASTFACT_FORZAR     "1" para llamar a la IA aunque no haya novedades, sea de noche o ya se haya llamado esta hora.
"""

from __future__ import annotations

import calendar
import hashlib
import html
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

RAIZ = Path(__file__).resolve().parent.parent
CONFIG = RAIZ / "config" / "medios.json"
SALIDA = RAIZ / "data" / "noticias.json"
ESTADO = RAIZ / "data" / "estado.json"

MODELO = os.environ.get("FASTFACT_MODELO") or "claude-haiku-5-5"
ESFUERZO = os.environ.get("FASTFACT_ESFUERZO") or "low"
MIN_NUEVAS = int(os.environ.get("FASTFACT_MIN_NUEVAS") or 10)
FORZAR = os.environ.get("FASTFACT_FORZAR") == "1"

VENTANA_HORAS = 18          # solo noticias de las últimas 18 horas
MAX_POR_MEDIO = 25          # para acotar el tamaño de la petición a la IA
MAX_ESPERA_S = 110 * 60     # aunque haya pocas novedades, refrescar cada 2 h (con margen para no saltar a 3)
ZONA = ZoneInfo("Europe/Madrid")
PRIMERA_HORA, ULTIMA_HORA = 7, 23   # la IA solo trabaja de 7:00 a 23:00 (hora de Madrid)
MARGEN_ULTIMA_MIN = 15      # la actualización de las 23:00 puede retrasarse hasta las 23:15
MAX_HISTORIAS = 15
MAX_POR_CATEGORIA = 4
# En estas basta un medio: si no, casi nunca salen porque las portadas van de política.
UN_MEDIO_BASTA = {"Ciencia", "Cultura", "Mundo online"}
MIN_DEPORTES, MAX_DEPORTES = 2, 3
AGENTE = "FastFactBot/1.0 (+lector de RSS)"

CATEGORIAS = ["Política", "Economía", "Internacional", "Sociedad", "Mundo online",
              "Ciencia", "Deportes", "Cultura"]


def motivo_para_no_llamar(ahora: int, ultimo_intento: int) -> str | None:
    """Como mucho una llamada a la IA por hora de reloj, y ninguna de noche."""
    local = datetime.fromtimestamp(ahora, ZONA)
    if not PRIMERA_HORA <= local.hour <= ULTIMA_HORA or (
            local.hour == ULTIMA_HORA and local.minute >= MARGEN_ULTIMA_MIN):
        return f"Son las {local:%H:%M} en Madrid: la IA descansa hasta las {PRIMERA_HORA}:00"
    if ahora // 3600 == ultimo_intento // 3600:
        return "Ya se ha llamado a la IA esta hora"
    return None


def cargar_json(ruta: Path, defecto):
    try:
        return json.loads(ruta.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return defecto


def guardar_json(ruta: Path, datos) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(json.dumps(datos, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def limpiar(texto: str, maximo: int) -> str:
    texto = html.unescape(re.sub(r"<[^>]+>", " ", texto or ""))
    texto = re.sub(r"\s+", " ", texto).strip()
    return texto if len(texto) <= maximo else texto[: maximo - 1].rstrip() + "…"


def descargar(url: str) -> bytes:
    """Descarga un RSS y arregla los fallos de formato más comunes."""
    if not url.startswith("http"):
        datos = Path(url).read_bytes()
    else:
        import urllib.request
        peticion = urllib.request.Request(url, headers={
            "User-Agent": AGENTE,
            "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml;q=0.9, */*;q=0.8",
        })
        with urllib.request.urlopen(peticion, timeout=20) as r:
            datos = r.read()
    datos = datos.lstrip(b"\xef\xbb\xbf").lstrip()          # BOM o espacios antes de <?xml
    return re.sub(rb"[\x00-\x08\x0b\x0c\x0e-\x1f]", b"", datos)  # caracteres no válidos en XML


def descubrir_rss(web: str) -> list[str]:
    """Busca en la portada del medio los enlaces a sus RSS (<link rel="alternate">)."""
    from urllib.parse import urljoin
    portada = descargar(web).decode("utf-8", "ignore")
    urls = []
    for etiqueta in re.findall(r"<link\b[^>]*>", portada, flags=re.I):
        if re.search(r"application/(rss|atom)\+xml", etiqueta, flags=re.I):
            m = re.search(r"href=[\"']([^\"']+)", etiqueta, flags=re.I)
            if m:
                urls.append(urljoin(web, html.unescape(m.group(1))))
    return urls[:3]


def leer_rss(medios: list[dict]) -> tuple[list[dict], dict]:
    """Devuelve (noticias, fallos) con las noticias recientes de todos los medios."""
    import feedparser

    limite = time.time() - VENTANA_HORAS * 3600
    noticias, fallos, vistos = [], {}, set()
    for medio in medios:
        propias = []
        urls = list(medio.get("rss", []))
        descubiertas = False
        while True:
            if not urls and not propias and not descubiertas and medio.get("web"):
                # Ninguna dirección ha funcionado: probamos con las que anuncia su portada.
                descubiertas = True
                try:
                    urls = [u for u in descubrir_rss(medio["web"]) if u not in medio.get("rss", [])]
                    if urls:
                        print(f"  {medio['id']}: probando RSS de su portada: {', '.join(urls)}")
                except Exception as error:
                    fallos[medio["web"]] = str(error)[:200]
            if not urls:
                break
            url = urls.pop(0)
            try:
                feed = feedparser.parse(descargar(url))
            except Exception as error:  # red caída, XML roto...
                fallos[url] = str(error)[:200]
                continue
            if feed.get("bozo") and not feed.entries:
                fallos[url] = str(feed.get("bozo_exception", "RSS no válido"))[:200]
                continue
            for e in feed.entries:
                enlace = e.get("link") or ""
                titulo = limpiar(e.get("title", ""), 200)
                if not enlace or not titulo:
                    continue
                fecha = e.get("published_parsed") or e.get("updated_parsed")
                ts = calendar.timegm(fecha) if fecha else time.time()
                if ts < limite:
                    continue
                nid = hashlib.sha1(enlace.encode()).hexdigest()[:10]
                if nid in vistos:
                    continue
                vistos.add(nid)
                propias.append({
                    "id": nid, "medio": medio["id"], "titulo": titulo,
                    "resumen": limpiar(e.get("summary", ""), 350),
                    "enlace": enlace, "ts": int(ts),
                })
        propias.sort(key=lambda n: n["ts"], reverse=True)
        tope = MAX_POR_MEDIO + 10 if medio.get("tipo") == "deportivo" else MAX_POR_MEDIO
        noticias.extend(propias[:tope])
    return noticias, fallos


HISTORIA = {
    "type": "object",
    "properties": {
        "titulo": {"type": "string"},
        "categoria": {"type": "string", "enum": CATEGORIAS},
        "entradilla": {"type": "string"},
        "contexto": {"type": "string"},
        "esencial": {"type": "array", "items": {"type": "string"}},
        "enfoque_izquierda": {"type": "string"},
        "enfoque_derecha": {"type": "string"},
        "coincidencias": {"type": "string"},
        "minutos": {"type": "integer"},
        "noticias": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["titulo", "categoria", "entradilla", "contexto", "esencial", "enfoque_izquierda",
                 "enfoque_derecha", "coincidencias", "minutos", "noticias"],
    "additionalProperties": False,
}

# Los deportes van en su propia lista para que no se queden fuera por competir con la política.
ESQUEMA = {
    "type": "object",
    "properties": {
        "historias": {"type": "array", "items": HISTORIA},
        "deportes": {"type": "array", "items": HISTORIA},
    },
    "required": ["historias", "deportes"],
    "additionalProperties": False,
}

INSTRUCCIONES = f"""Eres el editor de FastFact, una app que resume la actualidad española para gente con poco tiempo y muestra cómo la cuenta cada periódico.

Recibirás titulares y entradillas de varios medios. Cada línea lleva un identificador, el medio y su posición aproximada (izquierda, centro, derecha, agencia o deportivo).

Tu trabajo:
1. Agrupa las noticias que hablan del mismo hecho.
2. Rellena dos listas:
   - historias: como máximo {MAX_HISTORIAS} hechos de actualidad general (sin deportes). El objetivo de FastFact es que quien la lea salga con una idea general de lo que pasa a su alrededor en todos los ámbitos, no solo en política. Reparte: como máximo {MAX_POR_CATEGORIA} hechos por categoría, y al menos uno de cada categoría (Política, Economía, Internacional, Sociedad, Mundo online, Ciencia, Cultura) para la que haya material. Dentro de cada categoría, elige lo más relevante para un lector en España y lo que cubren más medios.
   - deportes: de {MIN_DEPORTES} a {MAX_DEPORTES} hechos deportivos, los más importantes del día (partidos, fichajes, lesiones, competiciones), con categoria "Deportes". MARCA y AS son medios distintos: un hecho que cuentan los dos ya vale. Déjala vacía solo si no hay ningún hecho deportivo contado por dos medios.
   Cada hecho debe venir de al menos dos medios distintos, salvo los de Ciencia, Cultura y Mundo online, donde basta uno si no hay nada mejor.
3. Para cada hecho escribe, en español neutro y sin adjetivos valorativos:
   - titulo: titular propio, informativo y neutral, de 90 caracteres como máximo. Escríbelo de una vez y en limpio, sin puntos suspensivos ni rectificaciones.
   - categoria: una de las categorías permitidas. "Mundo online" es lo que pasa en internet y redes (plataformas, creadores, virales, bulos).
   - entradilla: dos frases con lo que ha pasado (se muestra en la portada).
   - contexto: un párrafo de 4 a 6 frases que amplía la entradilla sin repetirla: quién, qué, cuándo, por qué importa, qué antecedentes citan los medios y qué viene después. Junta los datos que aporta cada medio. Si los textos no dan para tanto, escribe menos antes que inventar.
   - esencial: de tres a cinco puntos breves con los datos clave (cifras, nombres, fechas).
   - enfoque_izquierda y enfoque_derecha: en una frase, qué destacan los medios de cada lado según sus titulares. Cuenta solo los medios marcados como izquierda o derecha: las agencias, los deportivos y los de centro no pertenecen a ningún lado. Si no hay medios de un lado o no se aprecia diferencia, deja la cadena vacía.
   - coincidencias: una frase con lo que cuentan todos igual.
   - minutos: 1 si se entiende en un minuto, 2 si necesita más.
   - noticias: los identificadores de todas las noticias del grupo.
Usa solo la información de los textos recibidos: no añadas datos que no aparezcan. Ordena los hechos de más a menos relevante, alternando ámbitos para que no vayan seguidos muchos de la misma categoría."""


def pedir_a_la_ia(noticias: list[dict], medios: dict) -> dict:
    import anthropic

    def lado(m: dict) -> str:
        if m.get("pos") is None:
            return "deportivo" if m.get("tipo") == "deportivo" else "agencia"
        return "izquierda" if m["pos"] < 4.5 else "derecha" if m["pos"] > 5.5 else "centro"

    lineas = [
        f"{n['id']} | {medios[n['medio']]['n']} ({lado(medios[n['medio']])}) | {n['titulo']} | {n['resumen']}"
        for n in noticias
    ]
    espacio = os.environ.get("ANTHROPIC_WORKSPACE_ID")
    # Las claves que no pertenecen a un espacio de trabajo necesitan indicar cuál usar.
    cliente = anthropic.Anthropic(default_headers={"anthropic-workspace-id": espacio} if espacio else None)
    peticion = dict(
        model=MODELO,
        max_tokens=32000,
        system=INSTRUCCIONES,
        output_config={"effort": ESFUERZO, "format": {"type": "json_schema", "schema": ESQUEMA}},
        messages=[{"role": "user", "content": "Noticias de las últimas horas:\n" + "\n".join(lineas)}],
    )
    if MODELO.startswith("claude-haiku"):
        # Haiku no tiene modelo de respaldo en el servidor: si rechaza, se mantiene la versión anterior.
        # Con respuestas largas el SDK pide usar streaming para no agotar el tiempo de espera.
        with cliente.messages.stream(**peticion) as flujo:
            respuesta = flujo.get_final_message()
    else:
        with cliente.beta.messages.stream(
                **peticion, betas=["server-side-fallback-2026-07-01"], fallbacks="default") as flujo:
            respuesta = flujo.get_final_message()
    if respuesta.stop_reason == "refusal":
        raise RuntimeError(f"La IA rechazó la petición: {respuesta.stop_details}")
    if respuesta.stop_reason == "max_tokens":
        raise RuntimeError("La respuesta de la IA se cortó por longitud")
    texto = "".join(b.text for b in respuesta.content if b.type == "text")
    datos = json.loads(texto)
    datos["_uso"] = {"entrada": respuesta.usage.input_tokens, "salida": respuesta.usage.output_tokens}
    return datos


def construir(historias_ia: list[dict], noticias: list[dict], medios: dict) -> list[dict]:
    por_id = {n["id"]: n for n in noticias}
    orden = {mid: (m["pos"] if m.get("pos") is not None else 99) for mid, m in medios.items()}
    salida = []
    for h in historias_ia:
        grupo = [por_id[i] for i in h.get("noticias", []) if i in por_id]
        enlaces = {}
        for n in sorted(grupo, key=lambda n: n["ts"]):
            enlaces.setdefault(n["medio"], n["enlace"])
        cat = h["categoria"] if h["categoria"] in CATEGORIAS else "Sociedad"
        if len(enlaces) < (1 if cat in UN_MEDIO_BASTA else 2):
            continue
        if sum(1 for x in salida if x["c"] == cat) >= MAX_POR_CATEGORIA:
            continue
        if re.search(r"\.\.\.|…", h.get("titulo", "")):
            continue  # titular con rectificaciones o cortado: mejor no publicarlo
        clave = min(n["id"] for n in grupo)
        salida.append({
            "id": "h" + clave,
            "c": cat,
            "min": 2 if h.get("minutos", 1) >= 2 else 1,
            "t": h["titulo"].strip(),
            "l": h["entradilla"].strip(),
            "x": h.get("contexto", "").strip(),
            "e": [p.strip() for p in h.get("esencial", [])][:5],
            "izq": h.get("enfoque_izquierda", "").strip(),
            "der": h.get("enfoque_derecha", "").strip(),
            "co": h.get("coincidencias", "").strip(),
            "o": sorted(enlaces, key=lambda m: orden.get(m, 99)),
            "links": enlaces,
            "ts": max(n["ts"] for n in grupo),
        })
    return salida[:MAX_HISTORIAS]


def main() -> int:
    config = cargar_json(CONFIG, {"medios": []})
    medios = {m["id"]: m for m in config["medios"]}
    estado = cargar_json(ESTADO, {})

    motivo = motivo_para_no_llamar(int(time.time()), estado.get("ultimo_intento", 0))
    if motivo and not FORZAR:
        print(motivo)
        return 0

    noticias, fallos = leer_rss(config["medios"])
    ids = [n["id"] for n in noticias]
    nuevas = len(set(ids) - set(estado.get("ids", [])))
    ahora = int(time.time())
    estado.update({
        "ultima_lectura": ahora,
        "noticias_leidas": len(noticias),
        "medios_con_noticias": sorted({n["medio"] for n in noticias}),
        "feeds_fallidos": fallos,
    })
    print(f"{len(noticias)} noticias leídas, {nuevas} nuevas, {len(fallos)} RSS con fallos")
    for url, motivo in fallos.items():
        print(f"  RSS con fallo: {url} ({motivo})")
    sin = [m["id"] for m in config["medios"] if m["id"] not in estado["medios_con_noticias"]]
    if sin:
        print("  Medios sin noticias recientes: " + ", ".join(sin))

    hace = ahora - estado.get("ultima_ia", 0)
    if not FORZAR and nuevas < MIN_NUEVAS and hace < MAX_ESPERA_S:
        print("Pocas novedades: no se llama a la IA esta vez")
        return 0
    if len({n["medio"] for n in noticias}) < 2:
        print("Menos de dos medios con noticias: se mantiene la versión anterior")
        return 0

    if not os.environ.get("ANTHROPIC_API_KEY"):
        print("Falta el secreto ANTHROPIC_API_KEY: se leen los RSS pero no se llama a la IA")
        return 0

    # Se apunta antes de llamar: un intento fallido también cuenta, para no gastar dos veces en la misma hora.
    # El estado solo se guarda cuando hay intento; el workflow lo sube aunque no cambien las noticias.
    estado["ultimo_intento"] = ahora
    guardar_json(ESTADO, estado)
    try:
        resultado = pedir_a_la_ia(noticias, medios)
    except Exception as error:  # se mantiene la versión anterior de las noticias
        print(f"Error al llamar a la IA: {error}", file=sys.stderr)
        estado["ultimo_error"] = str(error)[:300]
        guardar_json(ESTADO, estado)
        return 1

    crudas = resultado.get("historias", [])
    historias = construir(crudas, noticias, medios)
    deportes = construir(resultado.get("deportes", []), noticias, medios)[:MAX_DEPORTES]
    for d in deportes:
        d["c"] = "Deportes"
    vistas = {h["id"] for h in historias}
    historias += [d for d in deportes if d["id"] not in vistas]
    print(f"Deportes: {len(deportes)}")
    print(f"La IA propuso {len(crudas)} historias; {len(historias)} válidas (con al menos dos medios)")
    if not historias:
        for h in crudas[:3]:
            print(f"  Descartada: {h.get('titulo', '')[:60]!r} -> {h.get('noticias')}")
        print("La IA no devolvió historias válidas: se mantiene la versión anterior")
        guardar_json(ESTADO, estado)
        return 0

    guardar_json(SALIDA, {
        "actualizado": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "modelo": MODELO,
        "historias": historias,
    })
    estado.update({"ultima_ia": ahora, "ids": ids, "uso_ultima_ia": resultado.get("_uso"),
                   "ultimo_error": None})
    guardar_json(ESTADO, estado)
    print(f"{len(historias)} historias guardadas")
    return 0


if __name__ == "__main__":
    sys.exit(main())
