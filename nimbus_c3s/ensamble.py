"""Sprint 3 – Ensambles multimodelo a partir de archivos CPT.

1. Ensamble C3S: promedio simple de JMA CPS4, Météo-France S9 y CMCC SPS4.
2. Ensamble C3S + NMME: une el ensamble C3S con los predictores NMME del IDEAM.
   C3S+NMME = (1 - p)·C3S + p·NMME, con p = peso_nmme (nimbus.ini o --peso-nmme).
   - p = 0.5 (defecto, pedido por el IDEAM): 50 % C3S y 50 % NMME
   - p = 0.25: NMME cuenta como un modelo más -> (JMA+MF+CMCC+NMME)/4

Los archivos NMME pueden tener el nombre oficial de la NOAA
(nmme_precip_fcst_Novic_12-2_2026-2027.txt, carpetas *_nmme_*_in_cpt_format/ de
https://ftp.cpc.ncep.noaa.gov/International/nmme/) o el del IDEAM (PtorX_nmme_...).
Solo se ensamblan los meses que coinciden: mismo mes de inicio y misma temporada objetivo.

Solo se usan los años que tienen TODAS las fuentes (hoy 1993-2020). La ponderación
estadística y la calibración se hacen después en CPT.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

import numpy as np

from . import config, cpt
from .convertir import MESES_EN, etiqueta_temporada

log = logging.getLogger("nimbus.ensamble")

# Nombre de la variable en los archivos NMME del IDEAM (por si cambia de un mes a otro).
NOMBRES_NMME = {
    "prec": ["precip", "prec", "prcp"],
    "t2m": ["tmp2m", "tref", "t2m", "temp"],
    "sst": ["sst"],
}


def _tag(init_mes, meses):
    return f"{MESES_EN[init_mes - 1]}ic_{etiqueta_temporada(meses)}"


def _buscar(carpeta: Path, prefijo: str, nombres, tipo: str, tag: str, anio=None):
    for n in nombres:
        patron = f"{prefijo}_{n}_{tipo}_{tag}_*.txt"
        encontrados = sorted(Path(carpeta).glob(patron))
        if anio is not None:
            encontrados = [f for f in encontrados if f.stem.endswith(f"{anio}-{anio}")
                           or f.stem.endswith(f"_{anio}")]
        if encontrados:
            return encontrados[-1]
    return None


def _primer_T(ruta: Path) -> str | None:
    """Lee solo la primera cabecera de un archivo CPT y devuelve su cpt:T."""
    with open(ruta, encoding="ascii", errors="replace") as f:
        for _ in range(5):
            m = re.search(r"cpt:T=([^,]+)", f.readline())
            if m:
                return m.group(1).strip()
    return None


def _buscar_nmme(carpeta: Path, nombres, tipo: str, tag: str, T_objetivo: str | None = None):
    """Busca el archivo NMME en la carpeta y sus subcarpetas.

    Acepta el nombre oficial de la NOAA (nmme_<var>_<tipo>_<tag>_<años>.txt) y el
    del IDEAM (PtorX_nmme_... / PtorZ_nmme_...). Para el forecast elige el archivo
    cuyo cpt:T coincide con el del pronóstico C3S (misma temporada y año).
    """
    pref = "PtorX" if tipo == "hcst" else "PtorZ"
    candidatos = []
    for n in nombres:
        for patron in (f"nmme_{n}_{tipo}_{tag}_*.txt", f"{pref}_nmme_{n}_{tipo}_{tag}_*.txt"):
            candidatos += sorted(Path(carpeta).rglob(patron))
    if T_objetivo is not None:
        candidatos = [c for c in candidatos if _primer_T(c) == T_objetivo]
    return candidatos[-1] if candidatos else None


def _homologar_nmme(alias: str, a: cpt.ArchivoCPT, ref_unidades: str) -> cpt.ArchivoCPT:
    """Revisa que NMME venga en las mismas unidades que C3S (mm/día, °C)."""
    media = float(np.nanmean(a.datos))
    if alias == "t2m" and media > 150:          # viene en Kelvin
        log.warning("  NMME t2m parece estar en Kelvin (media %.1f): se convierte a °C", media)
        a.datos = a.datos - 273.15
    elif alias == "prec" and media < 0.01:      # viene como tasa (kg m-2 s-1 o m/s)
        raise ValueError(f"NMME precip con media {media:.3g}: no parece mm/día "
                         f"(unidades '{a.unidades}'). Revisar el archivo NMME.")
    if a.unidades != ref_unidades:
        log.info("  unidades NMME '%s' / C3S '%s' (valores verificados)", a.unidades, ref_unidades)
    return a


def _por_T(archivo: cpt.ArchivoCPT) -> dict:
    return {c["T"]: archivo.datos[i] for i, c in enumerate(archivo.cabeceras)}


def _unir(fuentes: dict[str, cpt.ArchivoCPT], pesos: dict[str, float]):
    """Promedio ponderado bloque a bloque usando solo los T comunes."""
    nombres = list(fuentes)
    ref = fuentes[nombres[0]]
    for n in nombres[1:]:
        f = fuentes[n]
        if f.lats.shape != ref.lats.shape or not np.allclose(f.lats, ref.lats) \
                or not np.allclose(f.lons, ref.lons):
            raise ValueError(f"La rejilla de {n} no coincide con la de {nombres[0]}")
        if f.unidades != ref.unidades:
            log.warning("  unidades distintas: %s='%s' vs %s='%s'",
                        nombres[0], ref.unidades, n, f.unidades)
    tablas = {n: _por_T(f) for n, f in fuentes.items()}
    comunes = [t for t in tablas[nombres[0]] if all(t in tablas[n] for n in nombres)]
    if not comunes:
        raise ValueError("Las fuentes no tienen ningún periodo (cpt:T) en común")
    for n in nombres:
        sobran = [t for t in tablas[n] if t not in comunes]
        if sobran:
            log.info("  %s: se descartan %d años sin las demás fuentes (%s…%s)",
                     n, len(sobran), sobran[0][:4], sobran[-1][:4])
    s = sum(pesos.values())
    bloques = []
    for t in comunes:
        acum = sum(pesos[n] * tablas[n][t] for n in nombres) / s
        S = next(c["S"] for c in ref.cabeceras if c["T"] == t)
        bloques.append(cpt.Campo(t, S, acum))
    return bloques, ref


def ensamblar(alias: str, init_mes: int, meses: list[int], anio_forecast: int,
              sistemas=tuple(config.SISTEMAS), entrada=Path("data/cpt"),
              salida=Path("data/cpt/ensambles"), nmme: Path | None = None,
              peso_nmme: float = 0.5) -> list[Path]:
    tag = _tag(init_mes, meses)
    hechos = []
    for tipo, pref, anio in (("hcst", "PtorX", None), ("fcst", "PtorZ", anio_forecast)):
        modelos = {}
        for s in sistemas:
            f = _buscar(Path(entrada) / s, f"{pref}_{s}", [alias], tipo, tag, anio)
            if f is None:
                raise FileNotFoundError(
                    f"Falta {pref} de {s}/{alias} ({tag}). Corre primero: python -m nimbus_c3s "
                    f"convertir --sistemas {s} --variables {alias} --init-mes {init_mes} "
                    f"--temporada {etiqueta_temporada(meses)}")
            modelos[s] = cpt.leer(f)
        log.info("%s %s %s: %s", alias, tipo, tag, ", ".join(modelos))

        # 1) Ensamble C3S
        bloques, ref = _unir(modelos, {s: 1.0 for s in modelos})
        a0, a1 = bloques[0].S[:4], bloques[-1].S[:4]
        nombre = f"{pref}_c3s_{alias}_{tipo}_{tag}_{a0}-{a1}.txt"
        hechos.append(cpt.escribir(Path(salida) / nombre, ref.campo, ref.unidades,
                                   ref.lats, ref.lons, bloques))
        log.info("  -> %s (%d bloques)", nombre, len(bloques))

        # 2) Ensamble C3S + NMME
        if nmme is None:
            continue
        nombres_nmme = NOMBRES_NMME.get(alias, [alias])
        T_c3s = bloques[0].T if tipo == "fcst" else None
        fn = _buscar_nmme(nmme, nombres_nmme, tipo, tag, T_c3s)
        if fn is None:
            sub = (f"{'seasonal' if len(meses) > 1 else 'monthly'}_nmme_"
                   f"{'hindcast' if tipo == 'hcst' else 'forecast'}_in_cpt_format")
            anios_txt = "<años>" if tipo == "hcst" else T_c3s
            ejemplo = f"nmme_{nombres_nmme[0]}_{tipo}_{tag}_<años>.txt"
            otros = ", ".join(nombres_nmme[1:])
            log.warning("  NMME no encontrado para %s %s (%s%s). Se generaron los archivos de cada "
                        "modelo y el ensamble C3S, pero NO el ensamble C3S+NMME.\n"
                        "    Carpeta donde debe estar (o en una subcarpeta): %s\n"
                        "    Nombre esperado:  %s   (también sirve %s_nmme_…)\n"
                        "    Origen NOAA:      https://ftp.cpc.ncep.noaa.gov/International/nmme/%s/%s",
                        alias, "hindcast" if tipo == "hcst" else "forecast", tag,
                        "" if tipo == "hcst" else f", cpt:T={anios_txt}",
                        Path(nmme).resolve(), ejemplo, pref, sub,
                        f"\n    (en lugar de '{nombres_nmme[0]}' también sirve: {otros})" if otros else "")
            continue
        log.info("  NMME: %s", fn.name)
        a_nmme = _homologar_nmme(alias, cpt.leer(fn), ref.unidades)
        c3s = cpt.ArchivoCPT(Path("c3s"), [{"T": b.T, "S": b.S, "units": ref.unidades,
                                            "field": ref.campo} for b in bloques],
                             ref.lons, ref.lats, np.stack([b.datos for b in bloques]))
        fuentes, pesos = {"c3s": c3s, "nmme": a_nmme}, {"c3s": 1.0 - peso_nmme, "nmme": peso_nmme}
        bloques2, ref2 = _unir(fuentes, pesos)
        a0, a1 = bloques2[0].S[:4], bloques2[-1].S[:4]
        nombre = f"{pref}_c3s-nmme_{alias}_{tipo}_{tag}_{a0}-{a1}.txt"
        hechos.append(cpt.escribir(Path(salida) / nombre, ref.campo, ref.unidades,
                                   ref.lats, ref.lons, bloques2))
        log.info("  -> %s (%d bloques, %.0f %% C3S + %.0f %% NMME)", nombre, len(bloques2),
                 100 * (1 - peso_nmme), 100 * peso_nmme)
    return hechos
