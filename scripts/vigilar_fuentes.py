"""Vigilante de fuentes: comprueba si las fuentes oficiales han publicado datos más recientes que los de la web.

Uso:
    python scripts/vigilar_fuentes.py                     # informe en pantalla (no toca nada)
    python scripts/vigilar_fuentes.py --issues            # además abre un issue en GitHub por cada novedad
    python scripts/vigilar_fuentes.py --simular-desfase   # prueba: finge que la web va un periodo por detrás
    python scripts/vigilar_fuentes.py --hoy 2027-10-02    # prueba: fecha para los recordatorios (octubre)
    python scripts/vigilar_fuentes.py --todas             # incluye las fuentes que solo se comprueban en local

Lo ejecuta GitHub Actions (.github/workflows/vigilante.yml) con --issues el día 2 de febrero, junio y octubre. No cambia
datos ni publica nada: solo avisa. Usa solo la biblioteca estándar de Python y no depende de datos-originales/ (que no
está en GitHub).

Cómo compara: lo que «ya tiene la web» se lee de src/data (gasto.json, igae.json, ipc.json), así que no hay un estado
aparte que mantener. Excepción: la portada de las liquidaciones de Hacienda da la fecha de su última actualización y las
descargas no la traen; se compara con FECHA_LIQUIDACIONES (actualizarla al cargar los datos).
Lo que publica cada fuente se lee del propio dato, no de los bytes del fichero:
  - Hacienda, liquidaciones: «Datos hasta AAAA» e «Información actualizada a DD/MM/AAAA» en su portada.
  - Hacienda, sistema de financiación: enlaces cuadros-liquidacion-AAAA.xlsx de la página índice (solo en local: la web
    de Hacienda no responde desde GitHub).
  - Banco de España: última fila «DIC AAAA» del CSV del cuadro 13.9, y si cambian las cifras de los años de la web.
  - IGAE: fecha de actualización y estado (provisional o definitivo) escritos dentro de cada libro de los años de la web.
  - INE: población a 1 de julio de los años que muestra la web (revisiones) y último año completo del IPC.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

RAIZ = Path(__file__).resolve().parent.parent
DATOS = RAIZ / "src" / "data"
UA = {"User-Agent": "Mozilla/5.0 (compatible; vigilante-fuentes)"}
ETIQUETA = "vigilante"
# Recordatorio de las fuentes solo_local en la primera ejecución tras su publicación habitual (sistema de financiación:
# 07/08/2025 y 30/07/2026). Si las liquidaciones pasan a solo_local (Hacienda las actualizó el 29/05/2026), añadir junio.
MESES_RECORDATORIO = {10: "octubre"}

# «Información actualizada a» de la portada de las liquidaciones cuando se descargaron los datos de la web.
FECHA_LIQUIDACIONES = dt.date(2026, 5, 29)

HACIENDA_LIQ = "https://serviciostelematicosext.hacienda.gob.es/SGCIEF/PublicacionLiquidaciones/aspx"
HACIENDA_SFA = ("https://www.hacienda.gob.es/es-ES/CDI/Paginas/SistemasFinanciacionDeuda/InformacionCCAAs/"
                "Informes%20financiacion%20comunidades%20autonomas2.aspx")
BDE_CSV = "https://www.bde.es/webbe/es/estadisticas/compartido/datos/csv/be1309.csv"
IGAE = ("https://www.igae.pap.hacienda.gob.es/sitios/igae/es-ES/Contabilidad/ContabilidadNacional/Publicaciones/"
        "Documents/CCAA-A/")
INE_SERIE = "https://servicios.ine.es/wstempus/js/ES/DATOS_SERIE/{}?nult={}"
SERIES_POBLACION = {"MD": "ECP115490", "CT": "ECP115494"}  # las mismas que extraer_liquidaciones.py
NOMBRES_BDE = {"MD": "Comunidad de Madrid", "CT": "Cataluña"}
RAMA = "Después: `npm test` y `npm run build`, en una rama; publicar solo tras revisarlo."


# --- Lo que ya tiene la web -------------------------------------------------------------------------------------------

def leer(nombre: str) -> dict:
    return json.loads((DATOS / nombre).read_text(encoding="utf-8"))


def gasto() -> dict:
    return leer("gasto.json")


def ultimo_anio_liquidaciones() -> int:
    return max(gasto()["anios"])


def anios_mostrados() -> range:
    """Años en los que la web usa la población: la evolución desde 2002 y los años con gasto."""
    g = gasto()
    ultimo = max([*g["anios"], *(int(a) for d in g["serie"].values() for a in d["gastos"])])
    return range(2002, ultimo + 1)


# --- Lectura de las fuentes ----------------------------------------------------------------------------------------

def abrir(url: str, metodo: str = "GET", timeout: int = 120, intentos: int = 3):
    """Abre una dirección con reintentos y espera creciente (30 s, 60 s): un fallo pasajero no debe dar la fuente por
    caída. Un error HTTP (404, 500…) no se reintenta: es una respuesta del servidor."""
    for n in range(1, intentos + 1):
        try:
            return urllib.request.urlopen(urllib.request.Request(url, headers=UA, method=metodo), timeout=timeout)
        except urllib.error.HTTPError:
            raise
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if n == intentos:
                raise
            time.sleep(30 * n)


def descargar(url: str, timeout: int = 120) -> bytes:
    with abrir(url, timeout=timeout) as r:
        return r.read()


def texto_html(url: str) -> str:
    """Texto visible de una página (sin etiquetas ni espacios repetidos)."""
    with abrir(url) as r:
        crudo, juego = r.read(), r.headers.get_content_charset() or "utf-8"
    html = crudo.decode(juego, "replace")
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)).replace("&nbsp;", " ")


def enlaces(url: str) -> list[str]:
    """Nombres de fichero enlazados en una página (sin la ruta)."""
    html = descargar(url).decode("utf-8", "ignore")
    return [urllib.parse.unquote(h.split("/")[-1]) for h in re.findall(r'href="([^"#?]+)"', html, re.I)]


def textos_hoja(datos: bytes, hoja: str) -> list[str]:
    """Textos de una hoja de un Excel (.xlsx) sin bibliotecas externas. Cada hoja de un libro de la IGAE puede tener
    su propia fecha de actualización: hay que leer la que usa la web, no todo el libro."""
    with zipfile.ZipFile(io.BytesIO(datos)) as z:
        compartidas = [re.sub(r"<[^>]+>", "", s) for s in
                       re.findall(r"<si>(.*?)</si>", z.read("xl/sharedStrings.xml").decode("utf-8"), re.S)]
        libro = z.read("xl/workbook.xml").decode("utf-8")
        rels = z.read("xl/_rels/workbook.xml.rels").decode("utf-8")
        m = re.search(rf'<sheet [^>]*name="{re.escape(hoja)}"[^>]*r:id="([^"]+)"', libro)
        if not m:
            raise RuntimeError(f"el libro no tiene la hoja {hoja}")
        destino = re.search(rf'<Relationship [^>]*Id="{m.group(1)}"[^>]*Target="([^"]+)"', rels) or \
            re.search(rf'<Relationship [^>]*Target="([^"]+)"[^>]*Id="{m.group(1)}"', rels)
        ruta = destino.group(1).lstrip("/")
        xml = z.read(ruta if ruta.startswith("xl/") else f"xl/{ruta}").decode("utf-8")
    textos = [compartidas[int(i)] for i in re.findall(r'<c [^>]*t="s"[^>]*>\s*<v>(\d+)</v>', xml)]
    return textos + [re.sub(r"<[^>]+>", "", t) for t in re.findall(r"<is>(.*?)</is>", xml, re.S)]


def fecha_es(texto: str) -> dt.date:
    return dt.datetime.strptime(texto, "%d/%m/%Y").date()


# --- Hallazgos y avisos -----------------------------------------------------------------------------------------------

@dataclass
class Hallazgo:
    titulo: str  # el mismo título no se repite mientras haya un issue abierto con él
    que: str  # qué ha salido
    donde: str
    hacer: str  # qué descargar, a qué carpeta y qué script ejecutar


def aviso(h: Hallazgo) -> tuple[str, str]:
    return h.titulo, f"**Qué ha salido**\n\n{h.que}\n\n**Dónde**\n\n{h.donde}\n\n**Qué hacer**\n\n{h.hacer}"


# --- Qué se vigila ---------------------------------------------------------------------------------------------------

DESCARGAS_HACIENDA = (
    f"En {HACIENDA_LIQ}/SelDescargaDC.aspx («Descarga Datos Consolidados»), para **Madrid y Cataluña**, descargar: "
    "«Clasificación Funcional», «Clasificación Funcional por capítulos», «Organismos y Entidades incluidos "
    "consolidación», «Ingresos y Gastos por capítulos» y «Ingresos y Gastos por capítulos depurados IFL y PAC» de "
    "cada año, y la «Serie Consolidados» de cada comunidad. Guardarlas en `datos-originales/` (el nombre da igual: el "
    "script las reconoce por su contenido)")


def liquidaciones(desfase: int) -> list[Hallazgo]:
    pagina = f"{HACIENDA_LIQ}/menuInicio.aspx"
    texto = texto_html(pagina)
    hasta = re.search(r"Datos hasta (\d{4})", texto)
    fecha = re.search(r"actualizada a (\d{2}/\d{2}/\d{4})", texto)
    if not hasta or not fecha:
        raise RuntimeError("la portada ya no dice «Datos hasta AAAA» ni «Información actualizada a…» (¿ha cambiado?)")
    publicado, actualizado = int(hasta.group(1)), fecha_es(fecha.group(1))
    web = ultimo_anio_liquidaciones() - desfase
    conocida = FECHA_LIQUIDACIONES - dt.timedelta(days=desfase)
    if publicado < web:
        raise RuntimeError(f"la portada dice «Datos hasta {publicado}» y la web llega a {web}: ¿ha cambiado la página?")
    if publicado > web:
        return [Hallazgo(
            f"Liquidaciones de Hacienda: datos de {publicado}",
            f"La liquidación definitiva de las comunidades llega a **{publicado}** (actualizada el {actualizado:%d/%m/%Y}); "
            f"la web, a **{web}**.",
            pagina,
            f"1. {DESCARGAS_HACIENDA}. La «Serie Consolidados» nueva sustituye a la anterior: mover las viejas fuera de "
            "`datos-originales/`.\n"
            f"2. El script exige también los cuadros de la liquidación del sistema de financiación de {publicado} "
            "(Hacienda los publica después; en 2026, a finales de julio) y la población del INE de ese año.\n"
            "3. `python scripts/extraer_liquidaciones.py`.\n"
            f"4. Añadir {publicado} al bucle de años de `scripts/extraer_igae.py` y ejecutarlo.\n"
            f"5. Poner `FECHA_LIQUIDACIONES = dt.date({actualizado.year}, {actualizado.month}, {actualizado.day})` en "
            "`scripts/vigilar_fuentes.py`.\n" + RAMA)]
    if actualizado > conocida:
        return [Hallazgo(
            f"Liquidaciones de Hacienda: datos actualizados a {actualizado:%d/%m/%Y}",
            f"Mismo último año (**{publicado}**), pero la portada dice «Información actualizada a "
            f"**{actualizado:%d/%m/%Y}**»; la web usa la actualización del **{FECHA_LIQUIDACIONES:%d/%m/%Y}**. Puede ser una "
            "corrección de cualquier año: hay que comparar el contenido.",
            pagina,
            f"1. Mover las descargas actuales fuera de `datos-originales/` (copia de seguridad).\n2. {DESCARGAS_HACIENDA}, "
            "para todos los años de la web.\n3. `python scripts/extraer_liquidaciones.py` y `git diff src/data/gasto.json` "
            "para ver qué ha cambiado.\n"
            f"4. Poner `FECHA_LIQUIDACIONES = dt.date({actualizado.year}, {actualizado.month}, {actualizado.day})` en "
            "`scripts/vigilar_fuentes.py` (aunque no cambie nada, para no repetir el aviso).\n" + RAMA)]
    return []


def financiacion(desfase: int) -> list[Hallazgo]:
    anios = sorted({int(m.group(1)) for n in enlaces(HACIENDA_SFA) if (m := re.fullmatch(r"cuadros[-_]liquidacion[-_](\d{4})\.xlsx", n, re.I))})
    if not anios:
        raise RuntimeError("no se encuentran los cuadros de la liquidación en la página de Hacienda")
    web = max(int(a) for d in gasto()["financiacion"].values() for a in d) - desfase
    if anios[-1] <= web:
        return []
    a = anios[-1]
    return [Hallazgo(
        f"Sistema de financiación (Hacienda): liquidación de {a}",
        f"Hacienda publica los cuadros de la liquidación de **{a}**; la web llega a **{web}**.",
        HACIENDA_SFA,
        f"1. Descargar `cuadros-liquidacion-{a}.xlsx` (y el PDF `liquidacion-de-los-recursos-sfa-{a}.pdf`) a "
        "`datos-originales/liquidacion-sfa/`. El Excel debe llamarse `cuadros-liquidacion-AAAA.xlsx`.\n"
        "2. `python scripts/extraer_liquidaciones.py` (comprueba que los cuadros cuadran entre sí; si cambia el nombre "
        "de una hoja o de una columna, se para). Se puede cargar ya: la web lo usa cuando tenga la liquidación de "
        "presupuestos de ese año.\n" + RAMA)]


def deuda(desfase: int) -> list[Hallazgo]:
    with abrir(BDE_CSV) as r:
        fecha_fichero = r.headers.get("Last-Modified", "")
        filas = list(csv.reader(io.StringIO(r.read().decode("latin-1"))))
    desc = filas[3]
    web = gasto()["deuda"]
    publicado, revisados = {}, []
    for c, nombre in NOMBRES_BDE.items():
        i = next((i for i, d in enumerate(desc) if f"CCAA. {nombre}. Deuda PDE. Total" in d), None)
        if i is None:
            raise RuntimeError(f"el CSV ya no tiene la columna «CCAA. {nombre}. Deuda PDE. Total»")
        for f in filas[6:]:
            m = re.match(r"^DIC (\d{4})$", f[0].strip())
            if m and f[i].strip():
                publicado.setdefault(c, {})[m.group(1)] = float(f[i])
        revisados += [f"{c} {a}: {v:,.0f} → {publicado[c].get(a, 0):,.0f}".replace(",", ".") for a, v in web[c].items()
                      if publicado[c].get(a) != v]
    ultimo = min(max(int(a) for a in d) for d in publicado.values())
    en_web = min(max(int(a) for a in d) for d in web.values()) - desfase
    if ultimo < en_web:
        raise RuntimeError(f"el CSV llega a diciembre de {ultimo} y la web a {en_web}: ¿ha cambiado el fichero?")
    hacer = (f"1. Descargar {BDE_CSV} a `datos-originales/bde/be1309.csv`.\n"
             "2. `python scripts/extraer_liquidaciones.py`.\n" + RAMA)
    out = []
    if ultimo > en_web:
        out.append(Hallazgo(f"Deuda (Banco de España): diciembre de {ultimo}",
                            f"El cuadro 13.9 llega a **diciembre de {ultimo}**; la web, a **diciembre de {en_web}**. "
                            "La web solo muestra la deuda de los años que tienen liquidación de presupuestos.",
                            BDE_CSV, hacer))
    if revisados:
        sello = email_fecha(fecha_fichero)
        out.append(Hallazgo(f"Deuda (Banco de España): cifras revisadas (fichero del {sello})",
                            "El Banco de España ha cambiado deuda de años que tiene la web (miles de euros):\n\n"
                            + "\n".join(f"- {x}" for x in revisados), BDE_CSV, hacer))
    return out


def email_fecha(cabecera: str) -> str:
    import email.utils
    try:
        return f"{email.utils.parsedate_to_datetime(cabecera):%d/%m/%Y}"
    except (TypeError, ValueError):
        return "fecha desconocida"


def igae(desfase: int) -> list[Hallazgo]:
    """Ediciones nuevas de los libros de la IGAE de los años que tiene la web. Los años posteriores no se avisan: no se
    pueden usar hasta que Hacienda publique la liquidación de ese año (que ya avisa)."""
    out = []
    for anio, ej in sorted(leer("igae.json")["ejercicios"].items()):
        for clave, nombre in (("operaciones", "operaciones (SEC)"), ("cofog", "COFOG")):
            web = ej[clave]
            libro = descargar(web["url"])
            # Las hojas que lee extraer_igae.py: Tabla1a (operaciones) y la de cada comunidad (COFOG)
            hojas = ["Tabla1a"] if clave == "operaciones" else [t["hoja"] for t in web["territorios"].values()]
            textos = [t for h in hojas for t in textos_hoja(libro, h)]
            fechas = {fecha_es(m.group(1)) for t in textos if (m := re.search(r"Fecha de actualización: (\d{2}/\d{2}/\d{4})", t))}
            if not fechas:
                raise RuntimeError(f"{web['url'].rsplit('/', 1)[1]}: no se encuentra la fecha de actualización")
            fecha = max(fechas)
            estado = "Provisional" if any(f"{anio}(P)" in t.replace(" ", "") for t in textos) else "Definitivo"
            conocida = dt.date.fromisoformat(web["fecha"]) - dt.timedelta(days=desfase)
            if fecha > conocida or estado != web["estado"]:
                cambio = f"; pasa de {web['estado'].lower()} a **{estado.lower()}**" if estado != web["estado"] else ""
                out.append(Hallazgo(
                    f"IGAE: {nombre} de {anio}, edición del {fecha:%d/%m/%Y}",
                    f"El libro de {nombre} de **{anio}** tiene fecha de actualización **{fecha:%d/%m/%Y}**{cambio}; la web "
                    f"usa la del **{dt.date.fromisoformat(web['fecha']):%d/%m/%Y}** ({web['estado'].lower()}).",
                    web["url"],
                    "1. Si hay copias en `datos-originales/igae/`, borrarlas (el script descarga lo que falta).\n"
                    "2. `python scripts/extraer_igae.py` y `git diff src/data/igae.json`.\n"
                    "3. Revisar `tests/igae.test.ts` (tiene cifras fijadas de cada edición).\n" + RAMA))
    return out


def poblacion(desfase: int) -> list[Hallazgo]:
    """Revisiones de la población a 1 de julio de los años que usa la web (siempre tiene años de sobra)."""
    web = gasto()["poblacion"]
    anios = anios_mostrados()
    cambios = []
    for c, serie in SERIES_POBLACION.items():
        datos = json.loads(descargar(INE_SERIE.format(serie, 400), 300))
        # La fecha es la medianoche en hora española: +12 h para que en UTC (GitHub) siga siendo el mismo día
        fechas = [(dt.datetime.fromtimestamp(x["Fecha"] / 1000 + 43200, dt.timezone.utc), x["Valor"]) for x in datos["Data"]]
        julio = {str(f.year): int(v) for f, v in fechas if f.month == 7 and f.day == 1}
        for a in anios:
            antes = web[c].get(str(a)) - (desfase if a == anios[-1] else 0)  # la simulación finge una revisión
            if str(a) not in julio:
                raise RuntimeError(f"la serie {serie} del INE no trae julio de {a}")
            if julio[str(a)] != antes:
                cambios.append((a, f"{c} {a}: {antes:,} → {julio[str(a)]:,}".replace(",", ".")))
    if not cambios:
        return []
    anios_cambiados = sorted({a for a, _ in cambios})
    return [Hallazgo(
        f"Población (INE): cifras revisadas de {', '.join(map(str, anios_cambiados))}",
        "El INE ha revisado la población a 1 de julio de años que usa la web (Estadística Continua de Población):\n\n"
        + "\n".join(f"- {x}" for _, x in cambios),
        "https://www.ine.es/jaxiT3/Tabla.htm?t=56940",
        "1. Descargar a `datos-originales/ine/`:\n"
        f"   - {INE_SERIE.format('ECP115490', 400)} → `serie-ECP115490.json`\n"
        f"   - {INE_SERIE.format('ECP115494', 400)} → `serie-ECP115494.json`\n"
        "   - https://servicios.ine.es/wstempus/js/ES/DATOS_TABLA/56940 → `ine-56940-poblacion-ccaa.json` (el script "
        "comprueba que coinciden).\n"
        "2. `python scripts/extraer_liquidaciones.py`. Cambian las cifras por habitante de esos años.\n" + RAMA)]


def ipc(desfase: int) -> list[Hallazgo]:
    web = leer("ipc.json")
    serie = web["serie"]
    datos = json.loads(descargar(INE_SERIE.format(serie, 24)))
    meses: dict[int, int] = {}
    for d in datos["Data"]:
        meses[d["Anyo"]] = meses.get(d["Anyo"], 0) + 1
    ultimo_dato = max((d["Anyo"], d["FK_Periodo"]) for d in datos["Data"])
    hoy = dt.date.today()
    if (hoy.year - ultimo_dato[0]) * 12 + hoy.month - ultimo_dato[1] > 4:
        raise RuntimeError(f"la serie {serie} no tiene datos desde {ultimo_dato[1]:02d}/{ultimo_dato[0]}: puede haber "
                           "dejado de actualizarse (como IPC251852 en 2025); buscar la serie enlazada en la tabla 24077")
    completo = max(a for a, n in meses.items() if n == 12)
    en_web = max(int(a) for a in web["medias"]) - desfase
    if completo <= en_web:
        return []
    return [Hallazgo(
        f"IPC (INE): año completo {completo}",
        f"La serie {serie} tiene ya los doce meses de **{completo}**; la web llega a **{en_web}**.",
        "https://www.ine.es/jaxiT3/Tabla.htm?t=24077",
        "1. `python scripts/extraer_ipc.py`.\n2. No cambia nada visible hasta que la web tenga gasto de ese año (los "
        "euros «sin inflación» son del último año con gasto), pero conviene tenerlo.\n" + RAMA)]


@dataclass
class Fuente:
    nombre: str
    comprobar: Callable[[int], list[Hallazgo]]
    solo_local: bool = False  # webs que no responden desde los servidores de GitHub: van al recordatorio


FUENTES: list[Fuente] = [
    Fuente("Hacienda: liquidación de presupuestos (consolidados)", liquidaciones),
    # www.hacienda.gob.es agotó el tiempo de espera desde GitHub en sanidad-ccaa (dos ejecuciones, 3 intentos cada una).
    Fuente("Hacienda: liquidación del sistema de financiación", financiacion, solo_local=True),
    Fuente("Banco de España: deuda (cuadro 13.9)", deuda),
    Fuente("IGAE: operaciones y COFOG", igae),
    Fuente("INE: población a 1 de julio", poblacion),
    Fuente("INE: IPC", ipc),
]


# --- Recordatorio ----------------------------------------------------------------------------------------------------

def texto_recordatorio() -> str:
    lineas = [f"- **{f.nombre}**: no responde desde GitHub. Comprobar en local con "
              "`python scripts/vigilar_fuentes.py --todas` (desde la carpeta del proyecto)." for f in FUENTES if f.solo_local]
    return ("Fuentes que el vigilante no puede comprobar desde GitHub. En 2026, Hacienda actualizó las liquidaciones de "
            "presupuestos el 29/05 y publicó los cuadros del sistema de financiación el 30/07:\n\n" + "\n".join(lineas)
            + "\n\nSi el comando informa de una novedad, abrir un issue con lo que diga o pedir la actualización.")


# --- GitHub ------------------------------------------------------------------------------------------------------------

def api_github() -> str:
    return os.environ.get("GITHUB_API_URL", "https://api.github.com")  # GitHub Actions la define; en pruebas, un servidor local


def github(metodo: str, ruta: str, cuerpo: dict | None = None) -> object:
    repo, token = os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_TOKEN"]
    req = urllib.request.Request(f"{api_github()}/repos/{repo}{ruta}", method=metodo,
                                 data=json.dumps(cuerpo).encode() if cuerpo else None,
                                 headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                                          "Content-Type": "application/json", "User-Agent": "vigilante-fuentes"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read() or b"null")


def asegurar_etiqueta() -> None:
    try:
        github("POST", "/labels", {"name": ETIQUETA, "color": "1d76db", "description": "Avisos del vigilante de fuentes"})
        print(f"  etiqueta «{ETIQUETA}» creada")
    except urllib.error.HTTPError as e:
        if e.code != 422:  # 422 = ya existe
            raise


def titulos_abiertos() -> set[str]:
    """Títulos de todos los issues abiertos (con o sin etiqueta), para no repetir avisos."""
    titulos, pagina = set(), 1
    while True:
        lote = github("GET", f"/issues?state=open&per_page=100&page={pagina}")
        titulos |= {i["title"] for i in lote}
        if len(lote) < 100:
            return titulos
        pagina += 1


def abrir_issue(titulo: str, cuerpo: str, abiertos: set[str]) -> None:
    if titulo in abiertos:
        print(f"  (ya hay un issue abierto: «{titulo}»)")
        return
    pie = ("\n\n---\nAviso automático del vigilante de fuentes (`scripts/vigilar_fuentes.py`). No cambia la web: la "
           "actualización se hace en una rama y se publica solo tras revisarla. Ciérralo cuando esté resuelto.")
    github("POST", "/issues", {"title": titulo, "body": cuerpo + pie, "labels": [ETIQUETA]})
    abiertos.add(titulo)
    print(f"  issue abierto: «{titulo}»")


# --- Principal -----------------------------------------------------------------------------------------------------------

def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")  # acentos bien en Windows y en GitHub
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--issues", action="store_true", help="abrir issues en GitHub (necesita GITHUB_TOKEN y GITHUB_REPOSITORY)")
    p.add_argument("--simular-desfase", action="store_true", help="prueba: fingir que la web va un periodo por detrás")
    p.add_argument("--hoy", help="fecha AAAA-MM-DD (para probar los recordatorios)")
    p.add_argument("--todas", action="store_true", help="comprobar también las fuentes que no responden desde GitHub")
    a = p.parse_args()
    desfase = 1 if a.simular_desfase else 0
    if a.issues and desfase and urllib.parse.urlparse(api_github()).hostname not in ("127.0.0.1", "localhost"):
        p.error("--simular-desfase con --issues solo contra un servidor de pruebas local (GITHUB_API_URL)")
    hoy = dt.date.fromisoformat(a.hoy) if a.hoy else dt.date.today()

    hallazgos, fallos, comprobadas = [], [], 0
    for f in FUENTES:
        if f.solo_local and not a.todas:
            print(f"[local]    {f.nombre}: solo se comprueba con --todas")
            continue
        comprobadas += 1
        try:
            r = f.comprobar(desfase)
        except (Exception, SystemExit) as e:  # una fuente caída no debe impedir comprobar las demás
            fallos.append((f.nombre, f"{type(e).__name__}: {e}"))
            print(f"[ERROR]    {f.nombre}: {e}")
            continue
        hallazgos += r
        print(f"[NOVEDAD]  {f.nombre}: " + " | ".join(h.titulo for h in r) if r else f"[al día]   {f.nombre}")

    novedades = [aviso(h) for h in hallazgos]
    recordatorio = None
    if hoy.month in MESES_RECORDATORIO and any(f.solo_local for f in FUENTES):
        recordatorio = (f"Recordatorio de {MESES_RECORDATORIO[hoy.month]} de {hoy.year}: comprobar Hacienda en local",
                        texto_recordatorio())

    print()
    for t, _ in novedades:
        print(f"[AVISO]    {t}")
    if recordatorio:
        print(f"[RECORDAR] {recordatorio[0]}")

    if a.issues:
        asegurar_etiqueta()
        abiertos = titulos_abiertos()
        for t, cuerpo in novedades + ([recordatorio] if recordatorio else []):
            abrir_issue(t, cuerpo, abiertos)
        if fallos:
            abrir_issue("Vigilante: fuentes que no se pudieron comprobar",
                        "La última comprobación no pudo leer estas fuentes (puede ser un fallo pasajero de la web oficial "
                        "o un cambio de dirección o de formato):\n\n" + "\n".join(f"- **{n}**: {e}" for n, e in fallos)
                        + "\n\nQué hacer: lanzar el vigilante a mano (Actions → «Vigilante de fuentes» → Run workflow) "
                        "o en local (`python scripts/vigilar_fuentes.py`). Si una web falla siempre desde GitHub y en local "
                        "no, marcarla con `solo_local=True` en el script: pasará al recordatorio.", abiertos)

    print(f"\n{comprobadas} comprobaciones: {len(novedades)} avisos de novedad, {len(fallos)} fuentes sin comprobar.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
