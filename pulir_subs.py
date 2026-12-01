#!/usr/bin/env python3
"""Pule y coteja subtitulos (.srt).

1. Limpieza (siempre, en cualquier idioma):
   - quita descripciones de sonido: "(SE ABRE LATA)", "[MUSICA SUSPENSO]", lineas de solo "♪";
   - quita nombres de hablante en mayusculas ("TONY: ...");
   - quita texto en otros alfabetos (japones, coreano, chino, ruso, arabe...);
   - guiones de dialogo: "- Hola." / "- Adios." una persona por linea; si queda una
     sola persona, sin guion; "¿Quien es? - Nadie." en una linea se parte en dos;
   - puntuacion: espacios antes/despues de signos, "....", y en espanol abre los
     "¿" y "¡" que falten; mayuscula al inicio de oracion.
2. Cotejo contra el subtitulo en ingles del mismo video (el ingles es la referencia):
   - sincronia: calcula el desfase (y el cambio de FPS) que mejor alinea ambos;
   - contenido: traduce el ingles (traducir_subs) y compara palabra por palabra
     cada linea en espanol con la inglesa del mismo momento: marca las que no dicen
     lo mismo y las inglesas que no tienen traduccion (lineas que faltan).
3. Hoja de revision (--hoja): pares EN/ES numerados en revision\\ para corregirlos
   (Claude o a mano) en un archivo "N = texto" que se aplica con --corregir.

Uso:
  py pulir_subs.py <carpeta|archivo.spa.srt> ...          # simulacion: reporte
  py pulir_subs.py <...> --aplicar                        # escribe la limpieza (respalda antes)
  py pulir_subs.py <...> --bajar-ingles                   # baja el .eng.srt si falta (referencia)
  py pulir_subs.py <...> --sincronizar                    # ffsubsync si el cotejo dice desfasado
  py pulir_subs.py <...> --hoja [todo]                    # hoja EN/ES (solo dudosas, o todo)
  py pulir_subs.py <...> --juntar                         # junta las hojas en revision\\DIFERENCIAS.txt
  py pulir_subs.py <carpeta> --corregir revision\\DIFERENCIAS.txt --aplicar   # con las lineas ES: editadas
Sin rutas: BIBLIOTECA_PELICULAS y BIBLIOTECA_SERIES de RUTAS.txt.
"""
from __future__ import annotations

import argparse
import bisect
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
REVISION = RAIZ / "revision"          # hojas y respaldos (gitignored)
CACHE_SYNC = Path(tempfile.gettempdir()) / "jellyfin_subs_sync"

# --------------------------------------------------------------------------- srt

RE_TS = re.compile(r"(\d{1,2}):(\d{1,2}):(\d{1,2})[,.](\d{1,3})\s*-->\s*(\d{1,2}):(\d{1,2}):(\d{1,2})[,.](\d{1,3})")


@dataclass
class Bloque:
    ini: float
    fin: float
    lineas: list[str]

    @property
    def texto(self) -> str:
        return " ".join(sin_etiquetas(l) for l in self.lineas).strip()


def _seg(h, m, s, ms) -> float:
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 10 ** len(ms)


def leer(texto: str) -> list[Bloque]:
    bloques = []
    for b in re.split(r"\n\s*\n", texto.replace("﻿", "").replace("\r\n", "\n").replace("\r", "\n").strip()):
        lineas = b.split("\n")
        i = next((k for k, l in enumerate(lineas) if RE_TS.search(l)), None)
        if i is None:
            if bloques:   # texto suelto tras una linea en blanco: es del bloque anterior
                bloques[-1].lineas += [l for l in lineas if l.strip()]
            continue
        g = RE_TS.search(lineas[i]).groups()
        bloques.append(Bloque(_seg(*g[:4]), _seg(*g[4:]), [l.rstrip() for l in lineas[i + 1:] if l.strip()]))
    return bloques


def fmt_srt(seg: float) -> str:
    ms = max(0, round(seg * 1000))
    return f"{ms // 3600000:02d}:{ms % 3600000 // 60000:02d}:{ms % 60000 // 1000:02d},{ms % 1000:03d}"


def escribir(bloques: list[Bloque]) -> str:
    return "\n\n".join(f"{n}\n{fmt_srt(b.ini)} --> {fmt_srt(b.fin)}\n" + "\n".join(b.lineas)
                       for n, b in enumerate(bloques, 1)) + "\n"


RE_ETIQUETA = re.compile(r"</?(?:i|b|u|font)[^>]*>|\{\\[^}]*\}", re.I)


def sin_etiquetas(s: str) -> str:
    return RE_ETIQUETA.sub("", s)


def sin_acentos(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


# --------------------------------------------------------------------------- limpieza

# cirilico, hebreo, arabe, tailandes, hangul, kana, CJK, signos de ancho completo
RE_AJENO = re.compile(r"[Ѐ-ӿ֐-׿؀-ۿ฀-๿ᄀ-ᇿ⺀-⿟"
                      r"　-ヿ㄰-㆏㐀-䶿一-鿿가-힯豈-﫿＀-￯]")
RE_DESCRIPCION = re.compile(r"\([^()]*\)|\[[^\[\]]*\]")
RE_SOLO_MUSICA = re.compile(r"^[\s♪♫#*~-]*$")
MAYUS = "A-ZÁÉÍÓÚÑÜ"
# "TONY:", "- MAN 2:", "<i>NARRATOR:</i>"
RE_HABLANTE = re.compile(rf"^((?:<[^>]+>|\{{\\[^}}]*\}})*\s*-?\s*)[{MAYUS}][{MAYUS}0-9 .'&#/-]*[{MAYUS}0-9]\s*:(?!\d)\s*")
RE_INICIO = re.compile(r"^((?:<[^>]+>|\{\\[^}]*\})*)\s*")          # etiquetas al inicio de la linea
RE_GUION = re.compile(r"^((?:<[^>]+>|\{\\[^}]*\})*)\s*[-–—]+\s*")
FIN_ORACION = (".", "?", "!", "…", '"', "”", "»", "♪")


def _tiene_letras(s: str) -> bool:
    return any(c.isalnum() for c in sin_etiquetas(s))


def _cierra_etiquetas(lineas: list[str]) -> list[str]:
    """Quita etiquetas que quedaron vacias ("<i></i>") o huerfanas por borrar texto."""
    texto = "\n".join(lineas)
    texto = re.sub(r"<(i|b|u)>\s*</\1>", "", texto, flags=re.I)
    for t in ("i", "b", "u"):
        abre, cierra = len(re.findall(f"<{t}>", texto, re.I)), len(re.findall(f"</{t}>", texto, re.I))
        if abre > cierra:
            texto += f"</{t}>"
        elif cierra > abre:
            texto = f"<{t}>" + texto
    return [l for l in texto.split("\n") if _tiene_letras(l)]


def _guion(linea: str, poner: bool) -> str:
    m = RE_GUION.match(linea)
    if m:
        resto = linea[m.end():]
        return f"{m.group(1)}- {resto}" if poner else m.group(1) + resto
    if poner:
        m = RE_INICIO.match(linea)
        return f"{m.group(1)}- {linea[m.end():]}"
    return linea


def arreglar_guiones(lineas: list[str]) -> list[str]:
    # "¿Quien es? - Nadie." -> dos lineas
    partidas = []
    for l in lineas:
        trozos = re.split(r"(?<=[.?!…\"'”])\s+[-–—]\s*(?=\S)", l)
        if len(trozos) > 1 and (RE_GUION.match(l) or len(trozos) == 2):
            partidas += [_guion(t, True) for t in trozos]
        else:
            partidas.append(l)
    lineas = partidas
    con = [bool(RE_GUION.match(l)) for l in lineas]
    if not any(con):
        return lineas
    if len(lineas) == 1 or sum(con) == 1 and con[0] and len(lineas) > 1 \
            and not sin_etiquetas(lineas[0]).rstrip().endswith(FIN_ORACION):
        # una sola persona (la otra era una descripcion que se borro): sin guion
        return [_guion(l, False) for l in lineas]
    if not con[0] and con[1] and sin_etiquetas(lineas[0]).rstrip().endswith(FIN_ORACION):
        con[0] = True   # "Hola.\n- Adios." -> son dos personas
    return [_guion(l, c) if c else l for l, c in zip(lineas, con)]


RE_ABREVIATURA = re.compile(r"(?:\b(?:Sr|Sra|Srta|Sres|Dr|Dra|Ud|Uds|Lic|Ing|Mr|Mrs|Ms|St|Jr|vs)|\b[A-Z])$")


def ocr_espanol(linea: str) -> str:
    """Errores tipicos de subs sacados por OCR: 'Ilamó'/'éI' (I por l) y 'ltalia'/'lsla' (l por I)."""
    linea = re.sub(r"éI\b", "él", linea)
    linea = re.sub(r"\bIl(?=[aá]|[oó](?!g)|e[vn]|eg(?!al|ít)|uev|uvi)",
                   lambda m: "ll" if re.search(r"[a-záéíóúñ,]\s+$", linea[:m.start()]) else "Ll", linea)
    return re.sub(r"\bl(?=[nstv][a-záéíóú])", "I", linea)


def _abrir_signos(texto: str, abre: str, cierra: str, pendiente: bool) -> str:
    """Pone el "¿"/"¡" que falte al inicio de cada oracion que termina en "?"/"!".
    `pendiente`: el bloque anterior dejo una pregunta abierta (continua aqui)."""
    salida, inicio = texto, 0
    k = 0
    while k < len(salida):
        c = salida[k]
        if c in ".…" and not (c == "." and 0 < k < len(salida) - 1 and salida[k - 1].isdigit()
                               and salida[k + 1].isdigit()) \
                and not (c == "." and RE_ABREVIATURA.search(salida[:k])) or c in "?!" and c != cierra:
            inicio = k + 1
        elif c == "\n" and RE_GUION.match(salida[k + 1:]):
            inicio = k + 1
        elif c == cierra:
            tramo = salida[inicio:k]
            if abre not in tramo and not (pendiente and inicio == 0):
                m = re.match(r"(\s*(?:<[^>]+>|\{\\[^}]*\})*\s*(?:-\s+)?(?:<[^>]+>)*[\"'“«]?)", tramo)
                pos = inicio + m.end()
                continuacion = inicio == 0 and salida[pos:pos + 1].islower()   # viene del bloque anterior
                if pos < k and not continuacion:
                    salida = salida[:pos] + abre + salida[pos:]
                    k += 1
            pendiente = False
            while k + 1 < len(salida) and salida[k + 1] in "?!":
                k += 1
            inicio = k + 1
        k += 1
    return salida


def _abierta(texto: str) -> bool:
    return texto.count("¿") > texto.count("?") or texto.count("¡") > texto.count("!")


def puntuacion(lineas: list[str], espanol: bool, pendiente: bool) -> list[str]:
    texto = "\n".join(lineas)
    texto = re.sub(r"[ \t]+([,.;:?!…])", r"\1", texto)                 # "hola ," -> "hola,"
    texto = re.sub(r"([¿¡])[ \t]+", r"\1", texto)                       # "¿ hola" -> "¿hola"
    texto = re.sub(r"([,;])(?=[^\W\d_])", r"\1 ", texto)                # "hola,que" -> "hola, que"
    texto = re.sub(r"([?!])(?=[^\W\d_¿¡])", r"\1 ", texto)
    texto = re.sub(r"\.{4,}", "...", texto)
    texto = re.sub(r"¿{2,}", "¿", re.sub(r"¡{2,}", "¡", texto))
    texto = re.sub(r"[ \t]{2,}", " ", texto)
    if espanol:
        texto = _abrir_signos(texto, "¿", "?", pendiente)
        texto = _abrir_signos(texto, "¡", "!", pendiente)
    return [l.strip() for l in texto.split("\n")]


def _mayuscula(linea: str) -> str:
    m = re.match(r"((?:<[^>]+>|\{\\[^}]*\})*\s*(?:-\s+)?(?:<[^>]+>)*[¿¡\"'“«]*)([a-zñáéíóú])", linea)
    return linea[:m.start(2)] + m.group(2).upper() + linea[m.end(2):] if m else linea


def limpiar_bloques(bloques: list[Bloque], idioma: str = "es") -> tuple[list[Bloque], dict[str, int]]:
    """Devuelve (bloques limpios, contador de cambios)."""
    espanol = idioma.startswith("es")
    cambios = {"descripciones": 0, "hablantes": 0, "alfabeto ajeno": 0, "ocr": 0, "guiones": 0, "puntuacion": 0,
               "bloques vacios": 0}
    salida: list[Bloque] = []
    anterior = ""
    for b in bloques:
        lineas = list(b.lineas)
        texto = "\n".join(lineas)
        if RE_AJENO.search(texto):
            cambios["alfabeto ajeno"] += 1
            lineas = [RE_AJENO.sub("", l).strip() if RE_AJENO.search(l) else l for l in lineas]
            lineas = [l for l in lineas if _tiene_letras(l)]
            texto = "\n".join(lineas)
        sin_desc = RE_DESCRIPCION.sub("", texto)
        while sin_desc != (s := RE_DESCRIPCION.sub("", sin_desc)):
            sin_desc = s
        if sin_desc != texto:
            cambios["descripciones"] += 1
        lineas = [l for l in sin_desc.split("\n") if not RE_SOLO_MUSICA.match(sin_etiquetas(l))]
        nuevas = [RE_HABLANTE.sub(r"\1", l) for l in lineas]
        if nuevas != lineas:
            cambios["hablantes"] += 1
        lineas = [re.sub(r"\s{2,}", " ", l).strip() for l in nuevas]
        lineas = [l for l in lineas if _tiene_letras(l) and sin_etiquetas(l).strip(" -–—.,") != ""]
        lineas = _cierra_etiquetas(lineas)
        if espanol:
            o = [ocr_espanol(l) for l in lineas]
            if o != lineas:
                cambios["ocr"] += 1
                lineas = o
        if not lineas:
            cambios["bloques vacios"] += 1
            continue
        g = arreglar_guiones(lineas)
        if g != lineas:
            cambios["guiones"] += 1
        m = list(g)
        if not anterior or sin_etiquetas(anterior).rstrip().endswith((".", "?", "!")) \
                and not sin_etiquetas(anterior).rstrip().endswith(".."):
            m[0] = _mayuscula(m[0])
        m = [_mayuscula(l) if RE_GUION.match(l) else l for l in m]
        p = puntuacion(m, espanol, _abierta(anterior))
        if p != g:
            cambios["puntuacion"] += 1
        salida.append(Bloque(b.ini, b.fin, p))
        anterior = "\n".join(p)
    return salida, cambios


def limpiar_srt(texto: str, idioma: str = "es") -> tuple[str, dict[str, int]]:
    bloques, cambios = limpiar_bloques(leer(texto), idioma)
    return escribir(bloques), cambios


def resumen_cambios(cambios: dict[str, int]) -> str:
    return ", ".join(f"{k} {v}" for k, v in cambios.items() if v)


# --------------------------------------------------------------------------- cotejo

ESCALAS = (1.0, 25 / 23.976, 23.976 / 25, 25 / 24, 24 / 25, 24 / 23.976, 23.976 / 24)
VACIAS = set("""a al algo alla alli asi aun como con de del el ella ellas ellos en era es esa ese eso esta este
esto estoy fue ha han hay la las le les lo los me mi muy nada no nos o para pero por que se si sin son su sus
te ti tu tus un una uno unos y ya yo eh oh ah bueno pues mas esta estas estan""".split())


def _coincide_tiempo(es: list[Bloque], en: list[Bloque], off: float, esc: float) -> float:
    """Fraccion de bloques en espanol cuyo centro cae dentro de algun bloque ingles."""
    if not es or not en:
        return 0.0
    ini = [b.ini for b in en]
    ok = 0
    for b in es:
        c = (b.ini + b.fin) / 2 * esc + off
        i = bisect.bisect_right(ini, c) - 1
        if any(0 <= j < len(en) and en[j].ini - 0.25 <= c <= en[j].fin + 0.25 for j in (i, i + 1)):
            ok += 1
    return ok / len(es)


def desfase(es: list[Bloque], en: list[Bloque], maximo: float = 600.0) -> tuple[float, float]:
    """(desfase en s, escala) que mejor lleva el espanol al ingles: histograma de
    diferencias entre inicios + afinado por coincidencia."""
    if not es or not en:
        return 0.0, 1.0
    ini_en = sorted(b.ini for b in en)
    mejor = (_coincide_tiempo(es, en, 0.0, 1.0), 0.0, 1.0)
    for esc in ESCALAS:
        votos: dict[int, int] = {}
        for b in es:
            t = b.ini * esc
            for x in ini_en[bisect.bisect_left(ini_en, t - maximo):bisect.bisect_right(ini_en, t + maximo)]:
                k = round((x - t) * 10)
                votos[k] = votos.get(k, 0) + 1
        if not votos:
            continue
        pico = max(votos, key=lambda k: sum(votos.get(k + d, 0) for d in (-2, -1, 0, 1, 2)))
        for d in range(-5, 6):   # +-0.5 s
            off = (pico + d) / 10
            s = _coincide_tiempo(es, en, off, esc)
            if s > mejor[0] + 0.005:
                mejor = (s, off, esc)
    # afina al 0.05 s maximizando cuanto tiempo se solapan los dialogos
    _, off, esc = mejor
    finos = [off + d / 20 for d in range(-30, 31)]
    off = max(finos, key=lambda o: (_solape(es, en, o, esc), -abs(o)))
    return round(off, 2), esc


def _solape(es: list[Bloque], en: list[Bloque], off: float, esc: float) -> float:
    total, j = 0.0, 0
    for b in es:
        a, z = b.ini * esc + off, b.fin * esc + off
        while j < len(en) and en[j].fin < a:
            j += 1
        k = j
        while k < len(en) and en[k].ini < z:
            total += max(0.0, min(z, en[k].fin) - max(a, en[k].ini))
            k += 1
    return total


def _raices(texto: str) -> set[str]:
    palabras = re.findall(r"[a-z0-9]+", sin_acentos(texto.lower()))
    return {w[:5] for w in palabras if (len(w) >= 3 or w.isdigit()) and w not in VACIAS}


def _nombres(texto_en: str) -> set[str]:
    """Nombres propios y numeros del ingles (deben aparecer igual en espanol)."""
    sin_inicio = re.sub(r"(^|[.?!]\s+|-\s*)[A-Z][a-z']*", " ", texto_en)
    return {sin_acentos(w.lower()) for w in re.findall(r"\b(?:[A-Z][a-z]{2,}|\d+)\b", sin_inicio)
            if w.lower() not in {"i'm", "okay", "yeah", "hey", "god"}}


@dataclass
class Cotejo:
    desfase: float = 0.0
    escala: float = 1.0
    tiempo_ok: float = 0.0         # fraccion en sincronia tal como esta
    tiempo_corregido: float = 0.0  # fraccion en sincronia aplicando desfase/escala
    concordancia: float = 0.0      # fraccion de pares que dicen lo mismo
    pares: list[tuple[int, Bloque, str, str, bool]] = field(default_factory=list)  # (n, bloque es, en, en traducido, dudosa)
    faltantes: list[Bloque] = field(default_factory=list)   # lineas inglesas sin traduccion

    @property
    def desfasado(self) -> bool:
        return (self.desfase != 0.0 or self.escala != 1.0) and self.tiempo_corregido >= 0.8

    @property
    def veredicto(self) -> str:
        if not self.desfasado and self.tiempo_ok >= 0.8:
            base = "en sincronia con el ingles"
        elif self.tiempo_corregido >= 0.8:
            base = f"DESFASADO {self.desfase:+.1f} s" + (f" (FPS x{self.escala:.4f})" if self.escala != 1 else "") \
                   + " respecto al ingles"
        else:
            return f"NO COINCIDE con el ingles (solo {self.tiempo_corregido:.0%} de lineas alineables)"
        dudosas = sum(1 for p in self.pares if p[4])
        return (f"{base}; dicen lo mismo {self.concordancia:.0%}"
                f" ({dudosas} dudosas, {len(self.faltantes)} lineas del ingles sin traducir)")


_cache_mt: dict[str, list[str]] = {}


def traducir_ingles(textos: list[str]) -> list[str]:
    """Traduccion automatica del ingles (solo para comparar), con cache en memoria y disco."""
    clave = hashlib.sha1("\n".join(textos).encode()).hexdigest()
    if clave in _cache_mt:
        return _cache_mt[clave]
    archivo = CACHE_SYNC / f"mt_{clave}.json"
    if archivo.exists():
        _cache_mt[clave] = json.loads(archivo.read_text(encoding="utf-8"))
        return _cache_mt[clave]
    try:
        import traducir_subs
        if traducir_subs.disponible("en") is not None:
            return textos
        print(f"Traduciendo el ingles para cotejar ({len(textos)} lineas)...", file=sys.stderr, flush=True)
        trad = traducir_subs.traducir_textos(textos, "en")
    except Exception:  # noqa: BLE001 - sin traductor se compara solo por nombres/numeros
        return textos
    CACHE_SYNC.mkdir(parents=True, exist_ok=True)
    archivo.write_text(json.dumps(trad, ensure_ascii=False), encoding="utf-8")
    _cache_mt[clave] = trad
    return trad


# Concordancia con el ingles (traducido) medida en Sopranos T4: sub humano bueno ~87 %,
# humano de otra edicion (PAL) ~75 %, traduccion literal/automatica ~71 %.
CONCORDANCIA_DUDOSA = 0.80
# Un humano nunca coincide tanto: >= esto es la traduccion automatica del mismo ingles
# (comparar Opus-MT contra Opus-MT). Medido: traducidos ~97-98 %, humanos <= 88 %.
CONCORDANCIA_MAQUINA = 0.93


def puntuar(es: list[Bloque], en: list[Bloque]) -> tuple[Cotejo, float, str]:
    """(cotejo, puntos extra, problema). Puntos: hasta +4 segun cuanto dice lo mismo
    que el ingles (pesa mas que latino/castellano). problema != "" -> no coincide."""
    c = cotejar(es, en)
    if c.tiempo_corregido < 0.5:
        return c, 0.0, c.veredicto
    if c.concordancia >= CONCORDANCIA_MAQUINA:
        return c, 0.0, ""   # es la traduccion automatica de este mismo ingles: no suma
    return c, 4 * c.concordancia, ""


def cotejar(es: list[Bloque], en: list[Bloque], traducir: bool = True) -> Cotejo:
    c = Cotejo()
    c.tiempo_ok = _coincide_tiempo(es, en, 0.0, 1.0)
    c.desfase, c.escala = desfase(es, en)
    if abs(c.desfase) < DESFASE_MINIMO and c.escala == 1.0:
        c.desfase = 0.0
    c.tiempo_corregido = _coincide_tiempo(es, en, c.desfase, c.escala)
    if c.tiempo_corregido < 0.5:
        return c
    textos_en = [b.texto for b in en]
    trad = traducir_ingles(textos_en) if traducir else textos_en
    usados = set()
    comparables = iguales = 0
    for n, b in enumerate(es, 1):
        a, z = b.ini * c.escala + c.desfase, b.fin * c.escala + c.desfase
        idx = [j for j in range(len(en)) if min(z, en[j].fin) - max(a, en[j].ini) > 0.15]
        usados.update(idx)
        txt_en = " ".join(textos_en[j] for j in idx)
        txt_tr = " ".join(trad[j] for j in idx)
        dudosa = False
        if txt_en:
            r_es, r_tr = _raices(b.texto), _raices(txt_tr)
            nombres = _nombres(txt_en)
            falta_nombre = any(nm[:5] not in _raices(b.texto) for nm in nombres)
            if min(len(r_es), len(r_tr)) >= 2 or nombres:
                comparables += 1
                comun = len(r_es & r_tr) / max(1, min(len(r_es), len(r_tr)))
                dudosa = (comun == 0 and min(len(r_es), len(r_tr)) >= 3) or falta_nombre
                iguales += not dudosa
        c.pares.append((n, b, txt_en, txt_tr, dudosa))
    c.concordancia = iguales / comparables if comparables else 0.0
    c.faltantes = [en[j] for j in range(len(en)) if j not in usados and len(en[j].texto.split()) >= 3]
    return c


def mover_tiempos(bloques: list[Bloque], off: float, esc: float) -> list[Bloque]:
    return [Bloque(b.ini * esc + off, b.fin * esc + off, b.lineas) for b in bloques if b.fin * esc + off > 0]


# --------------------------------------------------------------------------- ffsubsync

DESFASE_MINIMO = 0.3   # s; menos que esto no se nota


def ffsubsync(referencia: Path, sub: str) -> tuple[str, float, float] | None:
    """Alinea el texto .srt `sub` con `referencia` (video = audio, o un .srt).
    Devuelve (texto alineado, desfase, escala de FPS). Cache por contenido."""
    try:
        import ffsubsync as _  # noqa: F401
    except ImportError:
        return None
    clave = hashlib.sha1(f"{referencia}|".encode() + sub.encode("utf-8")).hexdigest()
    salida, log = CACHE_SYNC / f"{clave}.srt", CACHE_SYNC / f"{clave}.log"
    if not salida.exists():
        CACHE_SYNC.mkdir(parents=True, exist_ok=True)
        entrada = CACHE_SYNC / f"{clave}.in.srt"
        entrada.write_text(sub, encoding="utf-8")
        print(f"Comparando con el audio (ffsubsync): {referencia.name} ...", file=sys.stderr, flush=True)
        try:
            r = subprocess.run([sys.executable, "-m", "ffsubsync.ffsubsync", str(referencia), "-i", str(entrada),
                                "-o", str(salida)], capture_output=True, timeout=1800, text=True,
                               encoding="utf-8", errors="replace")
        except (OSError, subprocess.TimeoutExpired):
            return None
        finally:
            entrada.unlink(missing_ok=True)
        log.write_text(r.stderr or "", encoding="utf-8")
        if not salida.exists():
            return None
    texto_log = log.read_text(encoding="utf-8") if log.exists() else ""
    off = re.search(r"offset seconds: (-?[\d.]+)", texto_log)
    esc = re.search(r"framerate scale factor: ([\d.]+)", texto_log)
    sys.path.insert(0, str(RAIZ))
    from jellyfin_subs import leer_texto
    return leer_texto(salida)[0], float(off.group(1)) if off else 0.0, float(esc.group(1)) if esc else 1.0


# --------------------------------------------------------------------------- hoja de revision

def hoja(nombre: str, c: Cotejo, todo: bool) -> str:
    L = [f"# Revision de {nombre}",
         "# Formato de correcciones (otro archivo): 'N = texto corregido'  ( ' / ' separa renglones ;",
         "# 'N = -' borra la linea ). Solo escribe las lineas que cambian.", ""]
    for n, b, en, tr, dudosa in c.pares:
        if not todo and not dudosa:
            continue
        L.append(f"{'!' if dudosa else ' '}{n:4d} {fmt_srt(b.ini)[:8]} EN: {en or '(nada)'}")
        L.append(f"           ES: {' / '.join(b.lineas)}")
    if c.faltantes:
        L.append("\n# Lineas del ingles sin traduccion (agregarlas con 'N+ = texto' para insertar despues de N):")
        for b in c.faltantes:
            L.append(f"  {fmt_srt(b.ini)[:8]}-{fmt_srt(b.fin)[:8]} EN: {b.texto}")
    return "\n".join(L) + "\n"


RE_CORRECCION = re.compile(r"^\s*(\d+)(\+?)\s*=\s*(.*)$")
RE_PAR_EN = re.compile(r"^[! ]\s*(\d+) \d\d:\d\d:\d\d EN: ")
RE_PAR_ES = re.compile(r"^\s+ES: (.*)$")
DIFERENCIAS = "DIFERENCIAS.txt"


def juntar_hojas(bases: list[str]) -> Path | None:
    """Junta las hojas de varios videos en revision\\DIFERENCIAS.txt (solo lo que no coincide)."""
    partes = []
    for base in bases:
        h = REVISION / f"{base}.hoja.txt"
        if not h.exists():
            continue
        cuerpo = [l for l in h.read_text(encoding="utf-8").splitlines() if not l.startswith("# Revision")
                  and not l.startswith("# Formato") and not l.startswith("# 'N = -'")]
        partes.append(f"== {base}\n" + "\n".join(cuerpo).strip("\n") + "\n")
    if not partes:
        return None
    destino = REVISION / DIFERENCIAS
    destino.write_text(
        "# Lineas donde el espanol NO dice lo mismo que el ingles (EN = referencia, ES = el sub).\n"
        "# Para corregir: cambia el texto despues de 'ES:' ( ' / ' separa renglones; 'ES: -' borra la linea).\n"
        "# Lo que no toques se queda igual. Aplica con:\n"
        "#   py pulir_subs.py <carpeta> --corregir revision\\DIFERENCIAS.txt --aplicar\n\n"
        + "\n".join(partes), encoding="utf-8")
    return destino


def secciones_hoja(texto: str) -> dict[str, str]:
    """{base: texto} de un DIFERENCIAS.txt (secciones '== base'); sin secciones -> {'': texto}."""
    sec: dict[str, list[str]] = {}
    actual = ""
    for l in texto.splitlines():
        if l.startswith("== "):
            actual = l[3:].strip()
            continue
        sec.setdefault(actual, []).append(l)
    return {k: "\n".join(v) for k, v in sec.items()}


def correcciones_de_hoja(texto: str, bloques: list[Bloque]) -> str:
    """Convierte una hoja editada (lineas 'ES:' cambiadas) en 'N = texto'; respeta 'N = ...' escritos a mano."""
    salida, n = [], None
    for l in texto.splitlines():
        m = RE_PAR_EN.match(l)
        if m:
            n = int(m.group(1))
            continue
        m = RE_PAR_ES.match(l)
        if m and n is not None:
            nuevo = m.group(1).strip()
            if 1 <= n <= len(bloques):
                # se compara ya limpio: una diferencia que la limpieza arregla sola no cuenta
                limpio = limpiar_bloques([Bloque(0, 1, [x.strip() for x in nuevo.split(" / ")])], "es")[0]
                limpio = " / ".join(limpio[0].lineas) if limpio and nuevo != "-" else "-"
                if " / ".join(bloques[n - 1].lineas) not in (nuevo, limpio):
                    salida.append(f"{n} = {nuevo}")
            n = None
        elif RE_CORRECCION.match(l):
            salida.append(l)
    return "\n".join(salida)


def corregir(bloques: list[Bloque], texto: str, en: list[Bloque] | None = None) -> tuple[list[Bloque], int]:
    """Aplica 'N = texto' (reemplaza), 'N = -' (borra) y 'N+ = texto' (inserta tras N,
    con los tiempos de la linea inglesa que falta en ese hueco)."""
    import traducir_subs
    cambios: dict[int, str] = {}
    inserciones: dict[int, list[str]] = {}
    for l in texto.splitlines():
        m = RE_CORRECCION.match(l)
        if not m or l.lstrip().startswith("#"):
            continue
        n, mas, t = int(m.group(1)), m.group(2), m.group(3).strip()
        (inserciones.setdefault(n, []).append(t) if mas else cambios.__setitem__(n, t))
    hechos = 0
    salida: list[Bloque] = []
    for n, b in enumerate(bloques, 1):
        if n in cambios:
            hechos += 1
            t = cambios[n]
            if t != "-":
                lineas = [x.strip() for x in t.split(" / ")] if " / " in t else traducir_subs.partir_lineas(t).split("\n")
                salida.append(Bloque(b.ini, b.fin, lineas))
        else:
            salida.append(b)
        for t in inserciones.get(n, []):
            sig = bloques[n].ini if n < len(bloques) else b.fin + 3
            hueco = [x for x in (en or []) if x.ini >= b.fin - 0.1 and x.fin <= sig + 0.1]
            ini, fin = (hueco[0].ini, hueco[-1].fin) if hueco else (b.fin + 0.05, min(sig - 0.05, b.fin + 2.5))
            lineas = [x.strip() for x in t.split(" / ")] if " / " in t else traducir_subs.partir_lineas(t).split("\n")
            salida.append(Bloque(ini, fin, lineas))
            hechos += 1
    return salida, hechos


# --------------------------------------------------------------------------- archivos

VIDEO_EXT = {".mkv", ".mp4", ".avi", ".m4v", ".mov", ".wmv", ".ts", ".webm"}
RE_SPA = re.compile(r"\.(spa|es|es-419|es-mx)\.srt$", re.I)


def base_de(sub: Path) -> str:
    return RE_SPA.sub("", sub.name)


def pareja(sub_es: Path) -> tuple[Path | None, Path | None]:
    """(video, sub en ingles) junto al sub en espanol."""
    base = base_de(sub_es)
    video = next((sub_es.with_name(base + e) for e in VIDEO_EXT if sub_es.with_name(base + e).exists()), None)
    ingles = next((sub_es.with_name(base + e) for e in (".eng.srt", ".en.srt") if sub_es.with_name(base + e).exists()),
                  None)
    return video, ingles


def buscar_subs(rutas: list[Path]) -> list[Path]:
    out = []
    for r in rutas:
        if r.is_file():
            out.append(r)
        elif r.is_dir():
            out += sorted(p for p in r.rglob("*.srt") if RE_SPA.search(p.name) and ".traducido" not in p.name.lower()
                          and not re.search(r"\.\w+\d+\.(es|es-MX)\.srt$", p.name))
    return out


def respaldar(p: Path) -> Path:
    destino = REVISION / "respaldo" / datetime.now().strftime("%Y%m%d") / p.name
    destino.parent.mkdir(parents=True, exist_ok=True)
    if not destino.exists():
        shutil.copy2(p, destino)
    return destino


def bajar_ingles(video: Path, rutas: dict[str, str], ff: str | None, guardar: bool) -> Path | None:
    """Baja un sub en ingles que cuadre con el video y lo guarda como <base>.eng.srt
    (en simulacion, en la cache temporal en vez de junto al video)."""
    import jellyfin_subs as js
    carpeta = video.parent if guardar else CACHE_SYNC / "ingles"
    destino = carpeta / f"{video.stem}.eng.srt"
    if destino.exists():
        return destino
    tmp = CACHE_SYNC / "candidatos_en"
    shutil.rmtree(tmp, ignore_errors=True)
    r = js.Resultado(video, js.analizar_nombre(video.stem), None)
    js.descargar([r], rutas, "en", carpeta=tmp, maximo=3, todos=True)
    dur, _ = js.probar_video(ff, video)
    candidatos = sorted(tmp.glob("*.srt"))
    elegido = None
    for p in candidatos:
        s = js.analizar_sub(p)
        s.idioma = "en" if s.idioma not in ("es", "es-419") else s.idioma
        js.validar_contra_video(s, dur)
        if s.fuente and (elegido is None or s.dialogos > elegido[1].dialogos):
            elegido = (p, s)
    if elegido:
        texto = js.leer_texto(elegido[0])[0]
        carpeta.mkdir(parents=True, exist_ok=True)
        destino.write_text(limpiar_srt(texto, "en")[0], encoding="utf-8")
    shutil.rmtree(tmp, ignore_errors=True)
    return destino if elegido else None


def mejorar(sub: Path, video: Path, actual: list[Bloque], en: list[Bloque], rutas: dict[str, str],
            ff: str | None, L: list[str]) -> list[Bloque] | None:
    """Baja los subs en espanol que haya en linea, los coteja con el ingles junto con el
    actual y devuelve los bloques del mejor si no es el actual (None = se queda el actual)."""
    import jellyfin_subs as js
    tmp = CACHE_SYNC / "candidatos" / hashlib.sha1(str(sub).encode()).hexdigest()[:12]
    shutil.rmtree(tmp, ignore_errors=True)
    r = js.Resultado(video, js.analizar_nombre(video.stem), None)
    js.descargar([r], rutas, "es", carpeta=tmp, maximo=10, todos=True)
    dur, _ = js.probar_video(ff, video)
    opciones: list[tuple[float, str, list[Bloque], Cotejo]] = []
    for nombre, bloques in [("actual", actual)] + [(p.name, limpiar_bloques(leer(js.leer_texto(p)[0]), "es")[0])
                                                    for p in sorted(tmp.glob("*.srt"))]:
        if not bloques:
            continue
        s = js.Sub(ruta=None)
        js.medir_sub(s, escribir(bloques), ".srt")
        c, extra, problema = puntuar(bloques, en)
        if problema:
            L.append(f"   candidato {nombre}: {problema}")
            continue
        if c.desfasado:
            bloques = mover_tiempos(bloques, c.desfase, c.escala)
            js.medir_sub(s, escribir(bloques), ".srt")
        if s.idioma not in ("es", "es-419") or js.motivo_tiempos(s, dur):
            L.append(f"   candidato {nombre}: {s.idioma if s.idioma not in ('es', 'es-419') else js.motivo_tiempos(s, dur)}")
            continue
        puntos = extra + (0.2 if s.idioma == "es-419" else 0) + (0.1 if nombre == "actual" else 0)
        opciones.append((puntos, nombre, bloques, c))
    shutil.rmtree(tmp, ignore_errors=True)
    if not opciones:
        return None
    opciones.sort(key=lambda o: -o[0])
    for puntos, nombre, _, c in opciones[:4]:
        L.append(f"   candidato {nombre}: dice lo mismo {c.concordancia:.0%}"
                 + (f", desfase {c.desfase:+.1f} s" if c.desfasado else "") + f" -> {puntos:.2f}")
    mejor = opciones[0]
    if mejor[1] == "actual":
        L.append("   el actual es el mejor disponible")
        return None
    L.append(f"   REEMPLAZO: {mejor[1]}")
    return mejor[2]


def procesar(sub: Path, a, rutas: dict[str, str], ff: str | None) -> list[str]:
    import jellyfin_subs as js
    L = [f"== {sub.name}"]
    texto_orig = js.leer_texto(sub)[0]
    bloques, cambios = limpiar_bloques(leer(texto_orig), "es")
    video, ingles = pareja(sub)
    if not ingles and (a.bajar_ingles or a.mejorar) and video:
        ingles = bajar_ingles(video, rutas, ff, a.aplicar)
        L.append(f"   ingles bajado: {ingles.name}" if ingles else "   no se encontro sub en ingles que cuadre")
    en_bloques = None
    if ingles:
        texto_en = js.leer_texto(ingles)[0]
        en_bloques, cambios_en = limpiar_bloques(leer(texto_en), "en")
        if any(cambios_en.values()):
            L.append(f"   limpieza ingles: {resumen_cambios(cambios_en)}")
        if a.sincronizar and video:   # la referencia tambien puede venir de otra edicion: manda el audio
            r = ffsubsync(video, escribir(en_bloques))
            if r and (abs(r[1]) >= DESFASE_MINIMO or abs(r[2] - 1) > 0.001):
                en_bloques = leer(r[0])
                cambios_en["sincronia"] = 1
                L.append(f"   ingles alineado con el audio: {r[1]:+.2f} s" + (f", FPS x{r[2]:.4f}" if r[2] != 1 else ""))
            elif r:
                L.append("   ingles: en sincronia con el audio")
        if any(cambios_en.values()) and a.aplicar and ingles.parent == sub.parent:
            respaldar(ingles)
            ingles.write_text(escribir(en_bloques), encoding="utf-8")
        elif a.aplicar and ingles.parent != sub.parent:   # bajado a la cache en simulacion
            sub.with_name(base_de(sub) + ".eng.srt").write_text(escribir(en_bloques), encoding="utf-8")
    if a.mejorar and video and en_bloques:
        nuevo = mejorar(sub, video, bloques, en_bloques, rutas, ff, L)
        if nuevo:
            bloques = nuevo
    if a.corregir:
        secciones = secciones_hoja(Path(a.corregir).read_text(encoding="utf-8-sig"))
        texto_corr = secciones.get(base_de(sub), secciones.get("", "") if len(secciones) == 1 else "")
        bloques, n = corregir(bloques, correcciones_de_hoja(texto_corr, bloques), en_bloques)
        bloques, _ = limpiar_bloques(bloques, "es")
        L.append(f"   correcciones aplicadas: {n}")
    L.append(f"   limpieza: {resumen_cambios(cambios) or 'nada que limpiar'}")

    c = cotejar(bloques, en_bloques) if en_bloques else None
    if c:
        L.append(f"   cotejo: {c.veredicto}")
        if c.desfasado:
            bloques = mover_tiempos(bloques, c.desfase, c.escala)   # el ingles es la referencia
            c = cotejar(bloques, en_bloques)
            L.append(f"   desfase corregido segun el ingles -> {c.veredicto}")
    if a.sincronizar and video and c is None:
        # sin ingles de referencia: se alinea el espanol directo con el audio
        r = ffsubsync(video, escribir(bloques))
        if r and (abs(r[1]) >= DESFASE_MINIMO or abs(r[2] - 1) > 0.001):
            bloques = leer(r[0])
            L.append(f"   sincronizado con el audio: desfase {r[1]:+.2f} s"
                     + (f", FPS x{r[2]:.4f}" if r[2] != 1 else ""))
        elif r:
            L.append("   audio: ya estaba en sincronia")
    if a.hoja and c and c.pares:
        REVISION.mkdir(exist_ok=True)
        h = REVISION / f"{base_de(sub)}.hoja.txt"
        h.write_text(hoja(base_de(sub), c, a.hoja == "todo"), encoding="utf-8")
        L.append(f"   hoja: {h}")

    nuevo = escribir(bloques)
    if nuevo != escribir(leer(texto_orig)) or not texto_orig.startswith(("1\n", "1\r\n")):
        if a.aplicar:
            respaldar(sub)
            sub.write_text(nuevo, encoding="utf-8")
            L.append("   [ESCRITO]")
        else:
            L.append("   (simulacion: usa --aplicar para escribir)")
    return L


def main() -> int:
    ap = argparse.ArgumentParser(description="Limpia y coteja subtitulos en espanol contra el ingles")
    ap.add_argument("rutas", nargs="*", help="Carpetas o .spa.srt (sin nada: bibliotecas de RUTAS.txt)")
    ap.add_argument("--aplicar", action="store_true", help="Escribir los cambios (respalda en revision\\respaldo)")
    ap.add_argument("--bajar-ingles", action="store_true", help="Bajar un .eng.srt de referencia si falta")
    ap.add_argument("--sincronizar", action="store_true", help="ffsubsync con el audio si no esta en sincronia")
    ap.add_argument("--mejorar", action="store_true",
                    help="Bajar los subs en espanol en linea y quedarse con el que mas coincide con el ingles")
    ap.add_argument("--hoja", nargs="?", const="dudosas", choices=["dudosas", "todo"],
                    help="Escribir hoja EN/ES en revision\\ (dudosas o todo)")
    ap.add_argument("--corregir", help="DIFERENCIAS.txt/hoja editada (lineas ES: cambiadas) o archivo 'N = texto'")
    ap.add_argument("--juntar", action="store_true",
                    help="Solo juntar las hojas existentes en revision\\DIFERENCIAS.txt")
    a = ap.parse_args()

    sys.path.insert(0, str(RAIZ))
    import jellyfin_subs as js
    rutas = js.leer_rutas()
    ff = js.ffprobe_bin(rutas)
    entradas = [Path(r) for r in a.rutas] or [Path(rutas[k]) for k in ("BIBLIOTECA_PELICULAS", "BIBLIOTECA_SERIES")
                                              if rutas.get(k)]
    subs = buscar_subs(entradas)
    if not subs:
        print("No se encontraron subtitulos .spa.srt")
        return 1
    if a.juntar:
        d = juntar_hojas([base_de(s) for s in subs])
        print(f"Diferencias de todos: {d}" if d else "No hay hojas en revision\\ (corre antes con --hoja)")
        return 0
    if a.corregir:
        secciones = secciones_hoja(Path(a.corregir).read_text(encoding="utf-8-sig"))
        if "" in secciones and len(secciones) == 1 and len(subs) != 1:
            print("--corregir con un archivo sin secciones '== video' es para un solo .spa.srt")
            return 2
        if len(secciones) > 1 or "" not in secciones:
            subs = [s for s in subs if base_de(s) in secciones]
    for s in subs:
        try:
            print("\n".join(procesar(s, a, rutas, ff)), flush=True)
        except Exception as e:  # noqa: BLE001 - uno roto no detiene el lote
            print(f"== {s.name}\n   ERROR: {e}", flush=True)
    if a.hoja:
        d = juntar_hojas([base_de(s) for s in subs])
        if d:
            print(f"Diferencias de todos: {d}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
