"""Sprint 2 – Conversión de las descargas C3S (NetCDF) a archivos CPT v10.

Por cada sistema y variable genera:
  PtorX_<sis>_<var>_hcst_<Mes>ic_<temporada>_<a0>-<a1>.txt   (hindcast, un bloque por año)
  PtorZ_<sis>_<var>_fcst_<Mes>ic_<temporada>_<a>-<a>.txt     (forecast, un bloque)

Pasos: promedio del ensamble -> promedio de los meses objetivo -> unidades ->
interpolación a la rejilla del IDEAM (1°, 181x360) -> escritura CPT.
"""

from __future__ import annotations

import logging
from pathlib import Path

import numpy as np

from . import config, cpt

log = logging.getLogger("nimbus.convertir")

MESES_EN = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
            "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

# Rejilla de los predictores NMME del IDEAM: lat 90..-90, lon 0..359 (1°).
LATS_IDEAM = np.arange(90.0, -90.5, -1.0)
LONS_IDEAM = np.arange(0.0, 360.0, 1.0)

DIMS_TIEMPO = ("indexing_time", "forecast_reference_time", "time")
DIMS_LEAD = ("forecastMonth", "leadtime_month")
DIMS_LAT = ("latitude", "lat")
DIMS_LON = ("longitude", "lon")


# ----------------------------------------------------------------------
# Temporadas y leads
def parse_temporada(txt: str) -> list[int]:
    """'10-12' -> [10,11,12]; '11' -> [11]; '11-1' -> [11,12,1]"""
    if "-" not in txt:
        return [int(txt)]
    a, b = (int(x) for x in txt.split("-"))
    meses, m = [a], a
    while m != b:
        m = m % 12 + 1
        meses.append(m)
    return meses


def leads_para(init_mes: int, meses: list[int]) -> list[int]:
    """En C3S el lead 1 es el propio mes de inicio (init sep -> oct = lead 2)."""
    leads = [((m - init_mes) % 12) + 1 for m in meses]
    if max(leads) > 6:
        raise ValueError(f"La temporada {meses} queda fuera de los 6 meses del "
                         f"pronóstico iniciado en el mes {init_mes}")
    return leads


def etiqueta_T(anio_init: int, init_mes: int, meses: list[int]) -> str:
    """Etiqueta cpt:T como en los archivos IDEAM: 1991-10/12, 1991-11, 1991-11/1992-01."""
    def anio_de(m):
        return anio_init + (1 if m < init_mes else 0)
    a0, m0 = anio_de(meses[0]), meses[0]
    if len(meses) == 1:
        return f"{a0}-{m0:02d}"
    a1, m1 = anio_de(meses[-1]), meses[-1]
    return f"{a0}-{m0:02d}/{m1:02d}" if a0 == a1 else f"{a0}-{m0:02d}/{a1}-{m1:02d}"


def etiqueta_temporada(meses: list[int]) -> str:
    return f"{meses[0]}" if len(meses) == 1 else f"{meses[0]}-{meses[-1]}"


# ----------------------------------------------------------------------
def _dim(da, opciones):
    for d in opciones:
        if d in da.dims:
            return d
    raise KeyError(f"No encontré ninguna dimensión {opciones} en {da.dims}")


def _variable(ds):
    vs = [v for v in ds.data_vars if ds[v].ndim >= 3]
    if len(vs) != 1:
        raise ValueError(f"Se esperaba una variable de datos y hay {vs}")
    return ds[vs[0]]


def _unidades(alias: str, da, u: str):
    """Convierte unidades. Devuelve (DataArray, nombre_campo, texto_unidades).

    `u` son las unidades originales, leídas ANTES de promediar (xarray borra
    los atributos al reducir).
    """
    u = str(u).replace("**", "^")
    if alias == "prec":
        if "m s" in u or u in ("m/s",):
            da = da * 86400.0 * 1000.0
        return da, "precip", "millimeters per day"
    if alias == "t2m":
        if u.strip() in ("K", "kelvin"):
            da = da - 273.15
        # Mismo texto que usan los archivos SST del IDEAM, ya probados en CPT.
        return da, "t2m", "Degrees Celcius"
    if alias in ("u10", "v10"):
        return da, alias, "m/s"
    if alias == "ssrd":
        if "J" in u:          # acumulado diario -> flujo medio
            da = da / 86400.0
        return da, "ssrd", "W/m2"
    return da, alias, u


RANGOS = {"precip": (0.2, 10.0), "t2m": (-30.0, 40.0)}   # media global plausible


def _chequeo_rango(campo, da):
    if campo in RANGOS:
        m = float(da.mean())
        lo, hi = RANGOS[campo]
        if not lo <= m <= hi:
            raise ValueError(f"media de {campo} = {m:.4g}, fuera del rango esperado "
                             f"{lo}-{hi}: revisar conversión de unidades")


def regrillar(da, lats=LATS_IDEAM, lons=LONS_IDEAM):
    """Interpolación bilineal a la rejilla destino, con continuidad en longitud.

    Los puntos fuera del rango original (p. ej. ±90° cuando el modelo llega a
    ±89.5°) toman el valor de la fila del borde.
    """
    import xarray as xr
    dlat, dlon = _dim(da, DIMS_LAT), _dim(da, DIMS_LON)
    da = da.sortby(dlat)
    lon = da[dlon].values
    da = xr.concat([da.isel({dlon: [-1]}).assign_coords({dlon: [lon[-1] - 360]}),
                    da,
                    da.isel({dlon: [0]}).assign_coords({dlon: [lon[0] + 360]})],
                   dim=dlon)
    # Si el modelo no llega a los polos (p. ej. ±89.5°), se copia la fila del
    # borde en ±90° para poder interpolar sin dejar faltantes.
    la = da[dlat].values
    partes = []
    if la[0] > lats.min():
        partes.append(da.isel({dlat: [0]}).assign_coords({dlat: [float(lats.min())]}))
    partes.append(da)
    if la[-1] < lats.max():
        partes.append(da.isel({dlat: [-1]}).assign_coords({dlat: [float(lats.max())]}))
    if len(partes) > 1:
        da = xr.concat(partes, dim=dlat)
    destino = {dlat: lats, dlon: lons}
    return da.interp(destino, method="linear").transpose(..., dlat, dlon)


# ----------------------------------------------------------------------
def buscar_archivo(raiz: Path, sistema: str, alias: str, modo: str,
                   init_mes: int, leads: list[int], anio: int | None = None) -> Path:
    import xarray as xr
    patron = f"{sistema}_{alias}_{modo}_*_init{init_mes:02d}_*.nc"
    candidatos = sorted((Path(raiz) / sistema / modo).glob(patron))
    for c in candidatos:
        with xr.open_dataset(c) as ds:
            da = _variable(ds)
            disp = set(int(x) for x in da[_dim(da, DIMS_LEAD)].values)
            if not set(leads) <= disp:
                continue
            if anio is not None:
                anios = da[_dim(da, DIMS_TIEMPO)].dt.year.values
                if anio not in anios:
                    continue
            return c
    raise FileNotFoundError(
        f"No hay descarga de {sistema}/{alias}/{modo} con init mes {init_mes:02d}"
        f" y leads {leads}" + (f" del año {anio}" if anio else "") + ".\n"
        f"  Descárgala con: python -m nimbus_c3s descargar --modo {modo} "
        f"--sistemas {sistema} --variables {alias} --init-mes {init_mes} "
        f"--leads {min(leads)}-{max(leads)}" + (f" --init-anio {anio}" if anio else ""))


def procesar(ruta: Path, alias: str, leads: list[int], anios=None,
             rejilla: str = "ideam"):
    """Abre un NetCDF de C3S y devuelve (años, campo 3D numpy, lats, lons, campo, unidades)."""
    import xarray as xr
    with xr.open_dataset(ruta) as ds:
        da = _variable(ds)
        unidades_orig = da.attrs.get("units", "")
        dt_, dl = _dim(da, DIMS_TIEMPO), _dim(da, DIMS_LEAD)
        da = da.sel({dl: leads})
        if anios is not None:
            da = da.where(da[dt_].dt.year.isin(list(anios)), drop=True)
        n_miembros = da.sizes.get("number", 1)
        if "number" in da.dims:
            da = da.mean("number", skipna=True)      # promedio del ensamble
        da = da.mean(dl, skipna=True)                # promedio de la temporada
        da, campo, unidades = _unidades(alias, da, unidades_orig)
        _chequeo_rango(campo, da)
        if rejilla == "ideam":
            da = regrillar(da)
        else:
            da = da.sortby(_dim(da, DIMS_LAT), ascending=False)
        da = da.load()
        anios_out = [int(a) for a in da[dt_].dt.year.values]
        lats = da[_dim(da, DIMS_LAT)].values
        lons = da[_dim(da, DIMS_LON)].values
        log.info("  %s: %d años, %d miembros promediados, rejilla %dx%d",
                 ruta.name, len(anios_out), n_miembros, len(lats), len(lons))
        return anios_out, da.values, lats, lons, campo, unidades


def convertir(sistema: str, alias: str, init_mes: int, meses: list[int],
              anio_forecast: int, hindcast=config.HINDCAST_DEFECTO,
              raiz=Path("data/raw"), salida=Path("data/cpt"), modo="ambos",
              rejilla="ideam") -> list[Path]:
    leads = leads_para(init_mes, meses)
    tag_mes = MESES_EN[init_mes - 1] + "ic"
    tag_temp = etiqueta_temporada(meses)
    S = lambda a: f"{a}-{init_mes:02d}-01"  # noqa: E731
    hechos = []
    log.info("%s %s · init %s · temporada %s · leads %s", sistema, alias,
             MESES_EN[init_mes - 1], tag_temp, leads)

    if modo in ("hindcast", "ambos"):
        ruta = buscar_archivo(raiz, sistema, alias, "hindcast", init_mes, leads)
        rango = range(hindcast[0], hindcast[1] + 1)
        anios, datos, lats, lons, campo, unid = procesar(ruta, alias, leads, rango, rejilla)
        bloques = [cpt.Campo(etiqueta_T(a, init_mes, meses), S(a), datos[i])
                   for i, a in enumerate(anios)]
        a0 = int(bloques[0].S[:4])
        nombre = f"PtorX_{sistema}_{alias}_hcst_{tag_mes}_{tag_temp}_{a0}-{anios[-1]}.txt"
        hechos.append(cpt.escribir(Path(salida) / sistema / nombre, campo, unid,
                                   lats, lons, bloques))
        log.info("  -> %s (%d bloques)", nombre, len(bloques))

    if modo in ("forecast", "ambos"):
        ruta = buscar_archivo(raiz, sistema, alias, "forecast", init_mes, leads, anio_forecast)
        anios, datos, lats, lons, campo, unid = procesar(ruta, alias, leads, [anio_forecast], rejilla)
        bloques = [cpt.Campo(etiqueta_T(anio_forecast, init_mes, meses), S(anio_forecast), datos[0])]
        nombre = (f"PtorZ_{sistema}_{alias}_fcst_{tag_mes}_{tag_temp}_"
                  f"{anio_forecast}-{anio_forecast}.txt")
        hechos.append(cpt.escribir(Path(salida) / sistema / nombre, campo, unid,
                                   lats, lons, bloques))
        log.info("  -> %s", nombre)
    return hechos


# ----------------------------------------------------------------------
def validar(ruta: Path, referencia: Path | None = None) -> tuple[list[str], list[str]]:
    """Revisa estructura de un archivo CPT y, si se da, lo compara con una referencia."""
    a = cpt.leer(ruta)
    problemas, info = [], []
    info.append(f"{Path(ruta).name}: {len(a.cabeceras)} bloques, campo={a.campo}, "
                f"unidades={a.unidades}, rejilla {len(a.lats)}x{len(a.lons)}")
    for k in ("field", "T", "S", "nrow", "ncol", "row", "col", "units", "missing"):
        if any(k not in c for c in a.cabeceras):
            problemas.append(f"falta cpt:{k} en alguna cabecera")
    validos = np.isfinite(a.datos)
    info.append(f"  valores: min={np.nanmin(a.datos):.3f} max={np.nanmax(a.datos):.3f} "
                f"media={np.nanmean(a.datos):.3f} faltantes={100 * (1 - validos.mean()):.2f}%")
    if a.campo in RANGOS:
        lo, hi = RANGOS[a.campo]
        if not lo <= float(np.nanmean(a.datos)) <= hi:
            problemas.append(f"media {np.nanmean(a.datos):.4g} fuera de lo esperado para "
                             f"{a.campo} ({lo}-{hi} {a.unidades})")
    info.append(f"  T: {a.cabeceras[0]['T']} … {a.cabeceras[-1]['T']} · "
                f"S: {a.cabeceras[0]['S']} … {a.cabeceras[-1]['S']}")
    if referencia:
        r = cpt.leer(referencia, con_datos=False)
        if not np.allclose(a.lats, r.lats):
            problemas.append("las latitudes no coinciden con la referencia")
        if not np.allclose(a.lons, r.lons):
            problemas.append("las longitudes no coinciden con la referencia")
        for k in ("nrow", "ncol", "row", "col", "missing"):
            if a.cabeceras[0].get(k) != r.cabeceras[0].get(k):
                problemas.append(f"cpt:{k} = {a.cabeceras[0].get(k)} "
                                 f"(referencia {r.cabeceras[0].get(k)})")
        ta, tr = a.cabeceras[0]["T"], r.cabeceras[0]["T"]
        if ta[4:] != tr[4:]:
            problemas.append(f"temporada distinta: {ta} vs {tr}")
        if a.cabeceras[0]["S"][4:] != r.cabeceras[0]["S"][4:]:
            problemas.append("fecha de inicio (S) distinta a la referencia")
        info.append(f"  referencia {Path(referencia).name}: {len(r.cabeceras)} bloques, "
                    f"{r.cabeceras[0]['T']} … {r.cabeceras[-1]['T']}")
    return info, problemas
