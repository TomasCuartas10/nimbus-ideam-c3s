"""Lectura y escritura de archivos de texto CPT v10 (rejilla), sin librerías de CPT.

El formato replica los archivos de referencia entregados por el IDEAM
(PtorX_nmme_*_hcst_*.txt / PtorZ_nmme_*_fcst_*.txt):

    xmlns:cpt=http://iri.columbia.edu/CPT/v10/
    cpt:nfields=1
    cpt:field=precip, cpt:T=1991-10/12, cpt:S=1991-09-01, cpt:nrow=181, ...
    <TAB>0.00000000<TAB>1.00000000 ... 359.000000
    90.0000000<TAB>v<TAB>v ...
    ...
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np

XMLNS = "xmlns:cpt=http://iri.columbia.edu/CPT/v10/"
MISSING = -999.0
MISSING_TXT = "-999.00000000000000"
COLA_CABECERA = " " * 15          # los archivos del IDEAM traen 15 espacios al final


def fmt(x: float) -> str:
    """Número con 9 cifras significativas, al estilo Fortran G de los archivos IDEAM.

    0.754541576 · 90.0000000 · 356.000000 · 9.73295346E-02 · 0.00000000
    """
    if x == 0:
        return "0.00000000"
    a = abs(x)
    if 0.1 <= a < 1e9:
        return "%#.9g" % x
    return "%.8E" % x


def _fila(valores) -> str:
    return "\t".join(fmt(float(v)) for v in valores)


@dataclass
class Campo:
    """Un bloque del archivo CPT: un año (o un tiempo) de una variable."""
    T: str                      # "1991-10/12", "1991-11", "1991-11/1992-01"
    S: str                      # "1991-09-01"
    datos: np.ndarray           # (nlat, nlon), NaN = faltante


def escribir(ruta: Path, campo: str, unidades: str, lats, lons,
             bloques: list[Campo]) -> Path:
    ruta = Path(ruta)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    lats = np.asarray(lats, dtype=float)
    lons = np.asarray(lons, dtype=float)
    linea_lon = "\t" + _fila(lons)
    tmp = ruta.with_suffix(ruta.suffix + ".part")
    with open(tmp, "w", encoding="ascii", newline="\n") as f:
        f.write(XMLNS + "\n")
        f.write("cpt:nfields=1\n")
        for b in bloques:
            d = np.where(np.isfinite(b.datos), b.datos, MISSING)
            f.write(f"cpt:field={campo}, cpt:T={b.T}, cpt:S={b.S}, "
                    f"cpt:nrow={len(lats)}, cpt:ncol={len(lons)}, "
                    f"cpt:row=Y, cpt:col=X, cpt:units={unidades}, "
                    f"cpt:missing={MISSING_TXT}{COLA_CABECERA}\n")
            f.write(linea_lon + "\n")
            for i, lat in enumerate(lats):
                f.write(fmt(lat) + "\t" + _fila(d[i]) + "\n")
    tmp.replace(ruta)
    return ruta


# ----------------------------------------------------------------------
_RE_KV = re.compile(r"cpt:(\w+)=([^,]*)")


@dataclass
class ArchivoCPT:
    ruta: Path
    cabeceras: list[dict]
    lons: np.ndarray
    lats: np.ndarray
    datos: np.ndarray | None    # (nbloques, nlat, nlon) si se leyeron

    @property
    def campo(self):
        return self.cabeceras[0].get("field")

    @property
    def unidades(self):
        return self.cabeceras[0].get("units")


def leer(ruta: Path, con_datos: bool = True) -> ArchivoCPT:
    """Lee un archivo CPT v10 de rejilla (como los de NMME del IDEAM)."""
    ruta = Path(ruta)
    cabeceras, bloques = [], []
    lons = lats = None
    with open(ruta, encoding="ascii", errors="replace") as f:
        primera = f.readline().strip()
        if not primera.startswith("xmlns:cpt"):
            raise ValueError(f"{ruta.name}: no parece un archivo CPT v10")
        linea = f.readline()
        while linea:
            if linea.startswith("cpt:field"):
                cab = {k: v.strip() for k, v in _RE_KV.findall(linea)}
                cabeceras.append(cab)
                nrow, ncol = int(cab["nrow"]), int(cab["ncol"])
                fila_lon = f.readline().rstrip("\n").split("\t")[1:]
                if lons is None:
                    lons = np.array(fila_lon, dtype=float)
                la, vals = [], []
                for _ in range(nrow):
                    partes = f.readline().rstrip("\n").split("\t")
                    la.append(float(partes[0]))
                    if con_datos:
                        vals.append(np.array(partes[1:ncol + 1], dtype=float))
                if lats is None:
                    lats = np.array(la)
                if con_datos:
                    m = float(cab.get("missing", MISSING))
                    blk = np.vstack(vals)
                    blk[np.isclose(blk, m)] = np.nan
                    bloques.append(blk)
            linea = f.readline()
    datos = np.stack(bloques) if con_datos and bloques else None
    return ArchivoCPT(ruta, cabeceras, lons, lats, datos)
