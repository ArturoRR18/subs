"""Imagen de una biblioteca en "Mis medios": mosaico con fondos de varias peliculas/series
y el nombre encima (mismo estilo que la que Jellyfin genera para Series).

    py tema/imagen_biblioteca.py "Peliculas" --texto "Películas"            # solo genera tema/biblioteca_<nombre>.jpg
    py tema/imagen_biblioteca.py "Peliculas" --texto "Películas" --subir    # respalda la actual y la sube

Usa JELLYFIN_URL + JELLYFIN_API_KEY de RUTAS.txt. Requiere Pillow.
"""
import argparse, base64, io, json, random, sys, urllib.request
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

RAIZ = Path(__file__).resolve().parent.parent
TEMA = RAIZ / "tema"
W, H = 960, 540
COLS, FILAS = 4, 4


def rutas():
    d = {}
    for l in (RAIZ / "RUTAS.txt").read_text(encoding="utf-8-sig").splitlines():
        if "=" in l and not l.lstrip().startswith("#"):
            k, v = l.split("=", 1)
            d[k.strip().upper()] = v.strip()
    return d["JELLYFIN_URL"].rstrip("/"), d["JELLYFIN_API_KEY"]


def pedir(url, clave, ruta, datos=None, tipo=None, metodo=None):
    h = {"Authorization": f'MediaBrowser Token="{clave}"'}
    if tipo:
        h["Content-Type"] = tipo
    req = urllib.request.Request(url + ruta, data=datos, headers=h, method=metodo)
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("biblioteca", help='nombre de la biblioteca en Jellyfin (ej. "Peliculas")')
    ap.add_argument("--texto", help="texto encima (por defecto el nombre)")
    ap.add_argument("--subir", action="store_true", help="respalda la imagen actual y sube la nueva")
    ap.add_argument("--semilla", type=int, help="para repetir el mismo mosaico")
    a = ap.parse_args()

    url, clave = rutas()
    libs = json.loads(pedir(url, clave, "/Library/VirtualFolders"))
    lib = next((l for l in libs if l["Name"].lower() == a.biblioteca.lower()), None)
    if not lib:
        sys.exit("No existe la biblioteca. Hay: " + ", ".join(l["Name"] for l in libs))
    tipo = {"movies": "Movie", "tvshows": "Series"}.get(lib.get("CollectionType"), "Movie,Series")
    items = json.loads(pedir(url, clave, f"/Items?ParentId={lib['ItemId']}&Recursive=true"
                             f"&IncludeItemTypes={tipo}&HasBackdrop=true&Fields=BackdropImageTags"))["Items"]
    items = [i for i in items if i.get("BackdropImageTags")]
    if not items:
        sys.exit("La biblioteca no tiene fondos (backdrops) para el mosaico.")
    random.Random(a.semilla).shuffle(items)
    n = COLS * FILAS
    elegidos = (items * (n // len(items) + 1))[:n]

    tw, th = W // COLS, H // FILAS
    lienzo = Image.new("RGB", (W, H))
    for k, it in enumerate(elegidos):
        img = Image.open(io.BytesIO(pedir(url, clave, f"/Items/{it['Id']}/Images/Backdrop/0?maxWidth=480"))).convert("RGB")
        r = max(tw / img.width, th / img.height)
        img = img.resize((round(img.width * r) + 1, round(img.height * r) + 1), Image.LANCZOS)
        x0, y0 = (img.width - tw) // 2, (img.height - th) // 2
        lienzo.paste(img.crop((x0, y0, x0 + tw, y0 + th)), ((k % COLS) * tw, (k // COLS) * th))
    lienzo = ImageEnhance.Brightness(lienzo).enhance(0.55)

    texto = a.texto or lib["Name"]
    fuente = ImageFont.truetype("verdanab.ttf", 120)  # parecida a la DejaVu Sans Bold de Jellyfin
    d = ImageDraw.Draw(lienzo)
    x0, y0, x1, y1 = d.textbbox((0, 0), texto, font=fuente)
    pos = ((W - (x1 - x0)) // 2 - x0, (H - (y1 - y0)) // 2 - y0)
    sombra = Image.new("L", (W, H))
    ImageDraw.Draw(sombra).text(pos, texto, font=fuente, fill=200)
    lienzo.paste(Image.new("RGB", (W, H)), (0, 0), sombra.filter(ImageFilter.GaussianBlur(10)))
    d.text(pos, texto, font=fuente, fill="white")

    salida = TEMA / f"biblioteca_{lib['Name']}.jpg"
    lienzo.save(salida, quality=92)
    print(f"{salida}  ({len(set(i['Id'] for i in elegidos))} titulos distintos)")

    if a.subir:
        resp = TEMA / "respaldos"
        resp.mkdir(exist_ok=True)
        try:
            viejo = pedir(url, clave, f"/Items/{lib['ItemId']}/Images/Primary")
            r = resp / f"biblioteca_{lib['Name']}_{datetime.now():%Y%m%d_%H%M%S}.jpg"
            r.write_bytes(viejo)
            print(f"Respaldo: {r}")
        except Exception:
            print("No tenia imagen previa.")
        pedir(url, clave, f"/Items/{lib['ItemId']}/Images/Primary",
              base64.b64encode(salida.read_bytes()), "image/jpeg", "POST")
        print("Subida. Recarga Jellyfin con Ctrl+Shift+R.")


if __name__ == "__main__":
    main()
