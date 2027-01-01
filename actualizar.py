"""Recoge las noticias de vigilancia tecnológica de Geminis y las deja listas para la app.

Uso: python actualizar.py
Lee empresas.json y escribe app/noticias.json (y vistos.json, para no repetir).
Fuentes: web de cada competidor, revistas del sector (RSS), Bing Noticias y OpenAlex (artículos científicos).
"""
import hashlib
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urljoin, urlparse

RAIZ = Path(__file__).parent
CONFIG = json.loads((RAIZ / "empresas.json").read_text(encoding="utf-8"))
SALIDA = RAIZ / "app" / "noticias.json"
VISTOS = RAIZ / "vistos.json"  # enlaces ya leídos en las webs de empresa y huellas de páginas sin enlaces

AHORA = datetime.now(timezone.utc)
DIAS_NOVEDAD = 365      # en revistas y buscadores, solo lo publicado en estos días
DIAS_EN_APP = 365       # lo que se conserva en la app (1 año; la app quita además las leídas a los 7 días)
DIAS_CIENCIA = 365
MAX_POR_WEB = 8         # noticias que se miran de cada web de empresa
LARGO_RESUMEN = 320
NAVEGADOR = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"

GRUPOS = {"competencia", "maquina", "proveedores", "ciencia"}
avisos = []


# ---------- utilidades ----------
def descargar(url, intentos=2, certificado_incompleto=False):
    """certificado_incompleto: para webs con el certificado mal instalado (les falta el intermedio).
    Windows lo completa solo, pero los servidores de GitHub no. Se usa solo para leer noticias públicas
    de las webs marcadas en empresas.json, nunca para enviar datos."""
    contexto = None
    if certificado_incompleto:
        import ssl
        contexto = ssl._create_unverified_context()
    for i in range(intentos):
        try:
            peticion = urllib.request.Request(url, headers={"User-Agent": NAVEGADOR, "Accept-Language": "en,de;q=0.8,es;q=0.6"})
            with urllib.request.urlopen(peticion, timeout=30, context=contexto) as r:
                datos = r.read()
                juego = r.headers.get_content_charset() or "utf-8"
                return datos.decode(juego, "replace"), r.geturl()
        except Exception:
            if i == intentos - 1:
                raise
            time.sleep(3)


def solo_texto(codigo):
    codigo = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", codigo or "")
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", codigo)).split())


def recortar(texto, largo=LARGO_RESUMEN):
    texto = " ".join((texto or "").split())
    return texto if len(texto) <= largo else texto[:largo].rsplit(" ", 1)[0] + "…"


def identificador(enlace):
    return hashlib.sha1(enlace.split("#")[0].rstrip("/").encode()).hexdigest()[:12]


def meta(pagina, *nombres):
    for nombre in nombres:
        for patron in (rf'<meta[^>]+(?:property|name)=["\']{nombre}["\'][^>]*content=(["\'])(.*?)\1',
                       rf'<meta[^>]+content=(["\'])(.*?)\1[^>]*(?:property|name)=["\']{nombre}["\']'):
            m = re.search(patron, pagina, re.I | re.S)
            if m and m[2].strip():
                return html.unescape(m[2]).strip()
    return ""


MESES = {m: i + 1 for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split())}
MESES.update({"jän": 1, "mär": 3, "mai": 5, "okt": 10, "dez": 12, "ene": 1, "abr": 4, "ago": 8, "dic": 12,
              "gen": 1, "mag": 5, "giu": 6, "lug": 7, "set": 9, "ott": 10})


def fecha_iso(c):
    try:
        f = datetime.fromisoformat(c.strip().replace("Z", "+00:00")[:25])
        return f if f.tzinfo else f.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def fecha_meta(pagina):
    """Fecha indicada en las etiquetas de la página (la más fiable), o None."""
    candidatas = [meta(pagina, "article:published_time", "og:published_time", "date", "DC.date", "publish-date")]
    candidatas += re.findall(r'"datePublished"\s*:\s*"([^"]+)"', pagina)[:1]
    candidatas += re.findall(r'datetime=["\'](20\d\d-\d\d-\d\d[^"\']*)', pagina)[:1]
    return next((f for c in candidatas if c and (f := fecha_iso(c))), None)


def fecha_junto_al_enlace(lista, url, base):
    """En la página de la lista, la fecha que aparece más cerca del enlace a la noticia."""
    ruta = urlparse(url).path
    for href in (url, ruta, ruta.rstrip("/")):
        pos = lista.find(f'"{href}') if href else -1
        if pos >= 0:
            break
    if pos < 0:
        return None
    ventana = lista[max(0, pos - 900): pos + 900]
    centro = min(900, pos)
    fechas = [(abs(m.start() - centro), m) for m in re.finditer(
        r'datetime=["\'](20\d\d-\d\d-\d\d)|\b(\d{1,2})[./](\d{1,2})[./](20\d\d)\b', ventana)]
    for _, m in sorted(fechas, key=lambda x: x[0]):
        try:
            return fecha_iso(m[1]) if m[1] else datetime(int(m[4]), int(m[3]), int(m[2]), tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def fecha_texto(pagina):
    """Primera fecha escrita en el texto de la página (la menos fiable), o None."""
    texto = solo_texto(pagina[:200000])
    m = re.search(r"\b(\d{1,2})[./](\d{1,2})[./](20\d\d)\b", texto)
    if m:
        try:
            return datetime(int(m[3]), int(m[2]), int(m[1]), tzinfo=timezone.utc)
        except ValueError:
            pass
    m = re.search(r"\b(\d{1,2})\.?\s+([A-Za-zäÄ]{3})[a-zäé]*\.?\s+(20\d\d)\b", texto) or \
        re.search(r"\b([A-Za-z]{3})[a-z]*\.?\s+(\d{1,2}),\s+(20\d\d)\b", texto)
    if m:
        dia, mes = (m[1], m[2]) if m[1].isdigit() else (m[2], m[1])
        if mes[:3].lower() in MESES:
            try:
                return datetime(int(m[3]), MESES[mes[:3].lower()], int(dia), tzinfo=timezone.utc)
            except ValueError:
                pass
    return None


def fecha_rss(item):
    texto = item.findtext("pubDate") or item.findtext("{http://www.w3.org/2005/Atom}updated") or ""
    try:
        f = parsedate_to_datetime(texto)
    except (TypeError, ValueError):
        try:
            f = datetime.fromisoformat(texto.replace("Z", "+00:00"))
        except ValueError:
            return None
    return f if f.tzinfo else f.replace(tzinfo=timezone.utc)


def noticia(titulo, resumen, fecha, enlace, fuente, tipo, grupo, empresa=None, fecha_aprox=False):
    return {
        "id": identificador(enlace),
        "titulo": recortar(html.unescape(titulo), 200),
        "resumen": recortar(html.unescape(resumen)),
        "fecha": (fecha or AHORA).isoformat(),
        "fechaAprox": fecha_aprox or fecha is None,
        "enlace": enlace,
        "fuente": fuente,
        "tipo": tipo,
        "grupo": grupo,
        "empresa": empresa,
        "alta": AHORA.date().isoformat(),  # cuándo la encontramos: la app usa esto para saber qué es nuevo esta semana
    }


# ---------- idioma: solo castellano, inglés, alemán, francés e italiano ----------
PALABRAS = {
    "es": "el la los las de del que y en para con una por se su al es como más sobre",
    "en": "the and of to in for with on is by from at new its an as are this that",
    "de": "der die das und mit für von den im ist auf zu ein eine des dem bei neue sich nicht",
    "fr": "le la les et des du pour avec une un est sur dans par au aux nouvelle sa",
    "it": "il la di che e per con del della un una gli nel alla sono dei delle nuovo",
    "pl": "i w z na się do oraz dla jest przez od że po nowa nowy roku spółki",
    "cs": "a v se na je s z do pro že jsou byl také které podle nový",
    "pt": "o a de que e do da em para com não os uma mais pela pelo novo",
    "nl": "de het een en van voor met op is in zijn naar bij nieuwe",
    "tr": "ve bir bu ile için da de olarak yeni",
    "id": "dan yang di untuk dengan pada dari ini berdasarkan terhadap dalam siswa",
}
PALABRAS = {k: set(v.split()) for k, v in PALABRAS.items()}
PERMITIDOS = {"es", "en", "de", "fr", "it"}
LETRAS_DE_FUERA = re.compile(r"[ąłśźżńćőűşğãõĄŁŚŹŻŃĆŐŰŞĞÃÕ]")  # letras propias de idiomas no permitidos (sin re.I: la ı turca se confundiría con la i)


def idioma(texto):
    """Idioma más probable ('?' si no hay pistas suficientes)."""
    if not texto:
        return "?"
    letras = [c for c in texto if c.isalpha()]
    if letras and sum(not ("a" <= c.lower() <= "z" or c in "äöüßàâçéèêëîïôûùÿñáíóúœ") for c in letras) / len(letras) > 0.3:
        return "otro"  # chino, ruso, japonés...
    palabras = re.findall(r"\w+", texto.lower())
    cuentas = {k: sum(p in v for p in palabras) for k, v in PALABRAS.items()}
    cuentas["pl"] += 2 * len(LETRAS_DE_FUERA.findall(texto))
    cuentas["cs"] += len(re.findall(r"[řěůŘĚŮ]", texto)) * 2
    mejor = max(cuentas, key=cuentas.get)
    return mejor if cuentas[mejor] >= 2 else "?"


def en_idioma_permitido(n):
    """Decide el título; si no da pistas, el resumen. Un resumen en otro idioma se quita."""
    del_titulo, del_resumen = idioma(n["titulo"]), idioma(n["resumen"])
    if del_titulo == "?":
        return del_resumen in PERMITIDOS or del_resumen == "?"
    if del_titulo not in PERMITIDOS:
        return False
    if del_resumen not in PERMITIDOS and del_resumen != "?":
        n["resumen"] = ""
    return True


def intentar(nombre, funcion, *args):
    """Si una fuente falla, se avisa y las demás siguen."""
    try:
        return funcion(*args)
    except Exception as e:
        avisos.append(f"{nombre}: {type(e).__name__}: {str(e)[:120]}")
        print(f"  Aviso: {avisos[-1]}")
        return []


# ---------- 1. Web de cada empresa ----------
EXCLUIR = re.compile(r"\.(jpe?g|png|gif|svg|webp|pdf|zip|mp4|css|js)(\?|$)|/(page|seite)/\d|[?&](page|p)=\d|/(tag|category|kategorie|author)/", re.I)


def enlaces_de_noticias(pagina, base, empresa):
    dominio = urlparse(base).netloc
    ruta_lista = urlparse(empresa["web_noticias"]).path.rstrip("/")
    patron = re.compile(empresa["enlaces"]) if empresa.get("enlaces") else None
    encontrados = []
    for href in re.findall(r'<a[^>]+href=["\']([^"\'#]+)', pagina, re.I):
        url = urljoin(base, html.unescape(href)).split("#")[0]
        p = urlparse(url)
        if p.netloc != dominio or EXCLUIR.search(url) or url in encontrados:
            continue
        ruta = p.path.rstrip("/")
        if patron:
            ok = bool(patron.search(p.path))
        else:
            ok = ruta.startswith(ruta_lista + "/") and len(ruta) > len(ruta_lista) + 3
        if ok:
            encontrados.append(url)
    return encontrados


def web_empresa(empresa, vistos):
    pagina, base = descargar(empresa["web_noticias"], certificado_incompleto=empresa.get("certificado_incompleto", False))
    enlaces = enlaces_de_noticias(pagina, base, empresa)
    fuente = f"Web de {empresa['nombre']}"
    if not enlaces:
        # Web sin páginas de detalle: se avisa cuando cambia el texto de la sección de noticias
        huella = hashlib.sha1(solo_texto(pagina).encode()).hexdigest()
        clave = "huella:" + empresa["web_noticias"]
        anterior = vistos.get(clave)
        vistos[clave] = huella
        if anterior and anterior != huella:
            return [noticia(f"Novedades en la web de {empresa['nombre']}",
                            "Ha cambiado su sección de noticias. Ábrela para ver qué hay nuevo.",
                            AHORA, empresa["web_noticias"], fuente, "web", empresa["grupo"], empresa["nombre"])]
        if not anterior:
            print(f"  {empresa['nombre']}: sin enlaces a noticias; se vigilarán cambios en la página")
        return []
    # La primera vez que se lee una web, sus noticias sin fecha son antiguas: van al final de la lista
    dominio = urlparse(base).netloc
    primera_vez = not any(urlparse(k).netloc == dominio for k in vistos if k.startswith("http"))
    nuevas = []
    for url in enlaces[:MAX_POR_WEB]:
        if url in vistos:
            continue
        time.sleep(1)
        try:
            detalle, final = descargar(url, certificado_incompleto=empresa.get("certificado_incompleto", False))
        except Exception as e:
            print(f"  Aviso: {empresa['nombre']}: no se pudo abrir {url} ({e})")
            continue
        vistos[url] = AHORA.date().isoformat()
        titulo = meta(detalle, "og:title") or (re.search(r"(?is)<title>(.*?)</title>", detalle) or [None, url])[1]
        titulo = solo_texto(titulo)
        if empresa.get("quitar_titulo"):
            titulo = re.sub(empresa["quitar_titulo"], "", titulo).strip()
        if len(titulo.split()) < 2:
            continue  # página sin título propio
        resumen = meta(detalle, "og:description", "description")
        if resumen and resumen == meta(pagina, "og:description", "description"):
            resumen = ""  # descripción genérica de toda la web, no de la noticia
        if not resumen:
            # Primer párrafo propio de la noticia: lo que también sale en la lista (pie, dirección...) no vale
            texto_lista = solo_texto(pagina)
            parrafos = [solo_texto(p) for p in re.findall(r"(?is)<p[^>]*>(.*?)</p>", detalle)]
            resumen = next((p for p in parrafos if len(p) > 80 and p not in texto_lista), "")
        if empresa.get("filtro") and not re.search(empresa["filtro"], f"{titulo} {resumen} {url}", re.I):
            continue
        fecha = fecha_meta(detalle) or fecha_junto_al_enlace(pagina, url, base) or fecha_texto(detalle)
        if fecha and fecha < AHORA - timedelta(days=DIAS_EN_APP):
            continue
        n = noticia(titulo, resumen, fecha, final, fuente, "web", empresa["grupo"], empresa["nombre"])
        if not fecha and primera_vez:
            n["fecha"], n["sinFecha"] = (AHORA - timedelta(days=DIAS_EN_APP - 30)).isoformat(), True
        nuevas.append(n)
    return nuevas


# ---------- 2. Revistas del sector ----------
def nombrada(empresa, texto):
    """Los alias escritos todo en mayúsculas (PAMA, FANUC...) exigen mayúsculas, para no confundirse con palabras."""
    alias = empresa["alias"]
    return re.search(alias, texto, 0 if re.sub(r"\\[a-z]", "", alias).isupper() else re.I)


def empresa_que_aparece(texto, empresas):
    orden = {"competencia": 0, "maquina": 1, "proveedores": 2}
    for e in sorted(empresas, key=lambda e: orden[e["grupo"]]):
        if nombrada(e, texto):
            return e
    return None


def revista(nombre, url, empresas, grupo_fijo=None):
    """Revista: entra lo que nombra a una empresa vigilada o un tema vigilado.
    Con grupo_fijo (asociaciones como la VDW) entra todo, en ese grupo si no nombra a nadie."""
    tipo = "asociacion" if grupo_fijo else "revista"
    texto, _ = descargar(url)
    raiz = ET.fromstring(texto.encode("utf-8"))
    items = raiz.findall(".//item") or raiz.findall(".//{http://www.w3.org/2005/Atom}entry")
    temas = re.compile(CONFIG["temas_revistas"], re.I)
    nuevas = []
    for item in items:
        titulo = item.findtext("title") or ""
        enlace = (item.findtext("link") or "").strip()
        resumen = solo_texto(item.findtext("description") or "")
        fecha = fecha_rss(item)
        if not enlace or (fecha and fecha < AHORA - timedelta(days=DIAS_NOVEDAD)):
            continue
        cuerpo = item.findtext("{http://purl.org/rss/1.0/modules/content/}encoded") or ""
        e = empresa_que_aparece(f"{titulo} {resumen}", empresas) or empresa_que_aparece(solo_texto(cuerpo), empresas)
        if e:
            nuevas.append(noticia(titulo, resumen, fecha, enlace, nombre, tipo, e["grupo"], e["nombre"]))
        elif grupo_fijo:
            nuevas.append(noticia(titulo, resumen, fecha, enlace, nombre, tipo, grupo_fijo))
        elif temas.search(f"{titulo} {resumen}"):
            nuevas.append(noticia(titulo, resumen, fecha, enlace, nombre, tipo, "proveedores"))
    return nuevas


# ---------- 3. Bing Noticias ----------
BOLSA = re.compile(r"\b(stock|shares?|earnings|quarter(ly)?|Q[1-4]\b|fiscal|analysts?|FTSE|NYSE|NASDAQ|LSE:|dividend|"
                   r"Aktie|Börse|Quartal|price target|trading statement|akcj|umow[ay]|zgromadzeni|poręczeni)", re.I)
MEDIOS_FUERA = ("finance.yahoo", "stocktitan", "kalkinemedia", "theglobeandmail", "marketscreener", "investing.com",
                "tipranks", "bankier.pl", "stockwatch.pl", "finanznachrichten", "github.com", "xing.com", "economy.ac",
                "marketbeat", "seekingalpha", "zacks.com", "simplywall.st", "archdaily", "metalocus")


def bing(empresa):
    nuevas = []
    for consulta in empresa["buscar"]:
        time.sleep(2)
        url = "https://www.bing.com/news/search?" + urllib.parse.urlencode({"q": consulta, "format": "rss", "count": 20})
        for intento in range(3):
            texto, _ = descargar(url)
            try:
                raiz = ET.fromstring(texto.encode("utf-8"))
                break
            except ET.ParseError:
                if intento == 2:
                    raise
                time.sleep(10)  # a veces Bing devuelve una respuesta cortada: se reintenta
        for item in raiz.findall(".//item"):
            titulo = item.findtext("title") or ""
            resumen = solo_texto(item.findtext("description") or "")
            enlace = item.findtext("link") or ""
            real = urllib.parse.parse_qs(urlparse(enlace).query).get("url")
            enlace = real[0] if real else enlace
            fecha = fecha_rss(item)
            if not fecha or fecha < AHORA - timedelta(days=DIAS_NOVEDAD):
                continue
            if not nombrada(empresa, f"{titulo} {resumen}"):
                continue  # resultado que no habla de la empresa
            medio = urlparse(enlace).netloc.removeprefix("www.")
            if len(titulo.split()) < 5 or BOLSA.search(titulo) or any(b in medio for b in MEDIOS_FUERA):
                continue  # ficha de empresa, bolsa o resultados: no es vigilancia tecnológica
            nuevas.append(noticia(titulo, resumen, fecha, enlace, f"Bing · {medio}", "buscador",
                                  empresa["grupo"], empresa["nombre"]))
    return nuevas


# ---------- 4. Artículos científicos (OpenAlex) ----------
DOCENCIA = re.compile(r"student|learning outcome|vocational|e-?module|teaching|education|simulator|curriculum|school", re.I)
DE_MAQUINA = re.compile(r"machine[- ]tools?|lathes?\b|machining|turning (process|operation|tool|center|centre)|"
                        r"cutting (tool|force|process)|spindle|chatter|boring bar|hydrostatic (guide|bearing)|workpiece", re.I)


def resumen_openalex(indice):
    if not indice:
        return ""
    palabras = sorted((pos, palabra) for palabra, posiciones in indice.items() for pos in posiciones)
    return " ".join(p for _, p in palabras)


def ciencia(consulta):
    desde = (AHORA - timedelta(days=DIAS_CIENCIA)).date().isoformat()
    parametros = {"search": consulta, "filter": f"from_publication_date:{desde},type:article",
                  "sort": "relevance_score:desc", "per-page": 6}
    # Sin clave, OpenAlex da un cupo diario pequeño y compartido; con clave gratuita (secreto OPENALEX_KEY), uno propio
    if os.environ.get("OPENALEX_KEY"):
        parametros["api_key"] = os.environ["OPENALEX_KEY"]
    url = "https://api.openalex.org/works?" + urllib.parse.urlencode(parametros)
    texto, _ = descargar(url)
    nuevas = []
    for w in json.loads(texto).get("results", []):
        resumen = resumen_openalex(w.get("abstract_inverted_index"))
        if not DE_MAQUINA.search(f"{w.get('display_name')} {resumen}"):
            continue  # habla de otra cosa (baterías, rutas, etc.)
        if DOCENCIA.search(w.get("display_name") or ""):
            continue  # trabajos sobre enseñanza o de estudiantes
        if (((w.get("primary_location") or {}).get("source") or {}).get("display_name") or "").startswith("Zenodo"):
            continue  # repositorio abierto sin revisión: mucho trabajo de clase
        enlace = w.get("doi") or w.get("id")
        revista_ = ((w.get("primary_location") or {}).get("source") or {}).get("display_name") or "OpenAlex"
        fecha = datetime.fromisoformat(w["publication_date"]).replace(tzinfo=timezone.utc)
        nuevas.append(noticia(w.get("display_name") or "", resumen, fecha, enlace, revista_, "ciencia", "ciencia"))
    return nuevas


# ---------- 5. Patentes (Oficina Europea de Patentes, servicio OPS) ----------
OPS = "https://ops.epo.org/3.2"
DIAS_PATENTES = 30  # patentes publicadas en este plazo (la primera vez, un año)


def token_ops():
    """Pide permiso a la EPO con la clave gratuita (secretos OPS_KEY y OPS_SECRET). None si no hay clave."""
    clave, secreto = os.environ.get("OPS_KEY"), os.environ.get("OPS_SECRET")
    if not clave or not secreto:
        return None
    import base64
    peticion = urllib.request.Request(
        OPS + "/auth/accesstoken", data=b"grant_type=client_credentials",
        headers={"Authorization": "Basic " + base64.b64encode(f"{clave}:{secreto}".encode()).decode(),
                 "Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(peticion, timeout=30) as r:
        return json.loads(r.read())["access_token"]


def hijos(elemento, nombre):
    """Elementos con ese nombre, sin importar el espacio de nombres del XML."""
    return [e for e in elemento.iter() if e.tag.rsplit("}", 1)[-1] == nombre]


def patentes(nombre, consulta, token, empresas, primera_vez):
    cfg = CONFIG["patentes"]
    dias = DIAS_NOVEDAD if primera_vez else DIAS_PATENTES
    desde, hasta = (AHORA - timedelta(days=dias)).strftime("%Y%m%d"), AHORA.strftime("%Y%m%d")
    paises = " or ".join(f"pn={p}" for p in cfg["paises"])
    cql = f'({consulta}) and pd within "{desde} {hasta}" and ({paises})'
    url = f"{OPS}/rest-services/published-data/search/biblio?" + urllib.parse.urlencode({"q": cql, "Range": "1-25"})
    peticion = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}", "Accept": "application/xml"})
    try:
        with urllib.request.urlopen(peticion, timeout=60) as r:
            raiz = ET.fromstring(r.read())
    except urllib.error.HTTPError as e:
        if e.code == 404:  # la EPO responde 404 cuando no hay resultados
            return []
        raise
    nuevas = []
    for doc in hijos(raiz, "exchange-document"):
        numero = f"{doc.get('country')}{doc.get('doc-number')}{doc.get('kind')}"
        titulos = {t.get("lang"): "".join(t.itertext()).strip() for t in hijos(doc, "invention-title")}
        titulo = titulos.get("en") or titulos.get("de") or titulos.get("fr") or next(iter(titulos.values()), "")
        resumenes = {a.get("lang"): " ".join("".join(p.itertext()) for p in hijos(a, "p")) for a in hijos(doc, "abstract")}
        resumen = resumenes.get("en") or resumenes.get("de") or resumenes.get("fr") or ""
        solicitantes = [" ".join("".join(n.itertext()).split()) for s in hijos(doc, "applicant")
                        if s.get("data-format") == "epodoc" for n in hijos(s, "name")]
        fecha = None
        for d in hijos(doc, "publication-reference"):
            for f in hijos(d, "date"):
                fecha = datetime.strptime(f.text.strip(), "%Y%m%d").replace(tzinfo=timezone.utc)
                break
            break
        if not titulo:
            continue
        quien = ", ".join(dict.fromkeys(solicitantes))[:80]
        e = empresa_que_aparece(quien, empresas)
        enlace = "https://worldwide.espacenet.com/patent/search?q=pn%3D" + numero
        n = noticia(titulo[:1].upper() + titulo[1:].lower() if titulo.isupper() else titulo,
                    (f"{quien}. " if quien else "") + resumen, fecha, enlace, f"Patente {numero}", "patente",
                    "ciencia", e["nombre"] if e else None)
        nuevas.append(n)
    return nuevas


# ---------- principal ----------
def main():
    empresas = CONFIG["empresas"]
    vistos = json.loads(VISTOS.read_text(encoding="utf-8")) if VISTOS.exists() else {}
    anteriores = {}
    if SALIDA.exists():
        anteriores = {n["id"]: n for n in json.loads(SALIDA.read_text(encoding="utf-8"))["noticias"]
                      if en_idioma_permitido(n)}
        for n in anteriores.values():
            n.setdefault("alta", AHORA.date().isoformat())

    print("Buscando noticias...")
    tareas = []
    tareas += [(f"Web de {e['nombre']}", web_empresa, e, vistos) for e in empresas if e.get("web_noticias")]
    tareas += [(f"Revista {n}", revista, n, u, empresas) for n, u in CONFIG["revistas"].items()]
    tareas += [(f"Asociación {n}", revista, n, a["rss"], empresas, a["grupo"])
               for n, a in CONFIG.get("asociaciones", {}).items()]
    with ThreadPoolExecutor(max_workers=8) as grupo:
        resultados = list(grupo.map(lambda t: intentar(*t), tareas))
    # Bing y OpenAlex de uno en uno para no saturarlos
    resultados += [intentar(f"Bing {e['nombre']}", bing, e) for e in empresas]
    for c in CONFIG["ciencia"]:
        time.sleep(4)  # OpenAlex corta si se le pregunta muy seguido
        resultados.append(intentar(f"Ciencia '{c}'", ciencia, c))
    token = intentar("Patentes (permiso EPO)", token_ops) if CONFIG.get("patentes") else None
    if token:
        primera_vez = not any(n.get("tipo") == "patente" for n in anteriores.values())
        for nombre, consulta in CONFIG["patentes"]["busquedas"].items():
            time.sleep(2)
            resultados.append(intentar(f"Patentes '{nombre}'", patentes, nombre, consulta, token, empresas, primera_vez))
    elif CONFIG.get("patentes"):
        print("  Patentes: sin clave de la EPO (OPS_KEY / OPS_SECRET); se omiten")

    nuevas = 0
    descartadas_idioma = []
    noticias = dict(anteriores)
    titulos = {n["titulo"].lower() for n in anteriores.values()}
    for n in (n for r in resultados for n in r):
        if n["id"] in noticias or n["titulo"].lower() in titulos or not n["titulo"]:
            continue
        if not en_idioma_permitido(n):
            descartadas_idioma.append(n["titulo"])
            continue
        noticias[n["id"]] = n
        titulos.add(n["titulo"].lower())
        nuevas += 1

    limite = AHORA - timedelta(days=DIAS_EN_APP)
    lista = sorted((n for n in noticias.values() if datetime.fromisoformat(n["fecha"]) >= limite),
                   key=lambda n: n["fecha"], reverse=True)
    contenido = {
        "actualizado": AHORA.isoformat(),
        "edicion": AHORA.date().isoformat(),  # cada recogida es una edición nueva en la app
        "avisos": avisos,
        "empresas": [{k: e.get(k) for k in ("nombre", "grupo")} for e in empresas],  # para el formulario de compartir
        "noticias": lista,
    }
    for ruta, datos in ((SALIDA, contenido), (VISTOS, vistos)):
        temporal = ruta.with_suffix(".tmp")
        temporal.write_text(json.dumps(datos, ensure_ascii=False, indent=None if ruta == SALIDA else 1), encoding="utf-8")
        temporal.replace(ruta)

    por_grupo = {g: sum(n["grupo"] == g for n in lista) for g in sorted(GRUPOS)}
    print(f"{nuevas} nuevas, {len(lista)} en total {por_grupo}. Avisos: {len(avisos)}")
    if descartadas_idioma:
        print(f"Quitadas por idioma ({len(descartadas_idioma)}):", *descartadas_idioma[:40], sep="\n  ")
    return 0


if __name__ == "__main__":
    sys.exit(main())
