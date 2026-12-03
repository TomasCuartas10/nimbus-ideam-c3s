"""Módulo de adquisición C3S vía CDS API (Sprint 1)."""

from __future__ import annotations

import datetime as dt
import json
import logging
import os
import shutil
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from . import config

log = logging.getLogger("nimbus.descarga")


@dataclass
class Solicitud:
    sistema: str            # clave de config.SISTEMAS
    variable: str           # alias de config.VARIABLES
    modo: str               # "hindcast" | "forecast"
    anios: list[int]
    mes_init: int
    leads: list[int]
    producto: str = config.PRODUCTO_DEFECTO
    formato: str = config.FORMATO_DEFECTO
    area: list[float] | None = None   # [N, W, S, E]
    extra: dict = field(default_factory=dict)

    # ------------------------------------------------------------------
    def peticion_cds(self) -> dict:
        s = config.SISTEMAS[self.sistema]
        req = {
            "originating_centre": s["centre"],
            "system": s["system"],
            "variable": [config.VARIABLES[self.variable]],
            "product_type": [self.producto],
            "year": [str(a) for a in self.anios],
            "month": [f"{self.mes_init:02d}"],
            "leadtime_month": [str(l) for l in self.leads],
            "data_format": self.formato,
        }
        if self.area:
            req["area"] = self.area
        req.update(self.extra)
        return req

    def ruta_salida(self, raiz: Path) -> Path:
        ext = "grib" if self.formato == "grib" else "nc"
        a0, a1 = min(self.anios), max(self.anios)
        periodo = f"{a0}" if a0 == a1 else f"{a0}-{a1}"
        leads = f"L{min(self.leads)}-{max(self.leads)}"
        nombre = (f"{self.sistema}_{self.variable}_{self.modo}_"
                  f"{periodo}_init{self.mes_init:02d}_{leads}.{ext}")
        return raiz / self.sistema / self.modo / nombre


# ----------------------------------------------------------------------
def forecast_mas_reciente(hoy: dt.date | None = None) -> tuple[int, int]:
    """(año, mes) del último forecast publicado (día 13 de cada mes)."""
    hoy = hoy or dt.datetime.utcnow().date()
    anio, mes = hoy.year, hoy.month
    if hoy.day < config.DIA_PUBLICACION:
        mes -= 1
        if mes == 0:
            anio, mes = anio - 1, 12
    return anio, mes


def validar(sol: Solicitud) -> list[str]:
    """Advertencias según la disponibilidad documentada de cada sistema."""
    s = config.SISTEMAS[sol.sistema]
    avisos = []
    if sol.modo == "hindcast":
        h0, h1 = s["hindcast"]
        fuera = [a for a in sol.anios if a < h0 or a > h1]
        if fuera:
            avisos.append(f"{s['nombre']}: hindcast disponible {h0}-{h1}; "
                          f"años fuera de rango: {fuera}")
    else:
        fa, fm = s["forecast_desde"]
        for a in sol.anios:
            if (a, sol.mes_init) < (fa, fm):
                avisos.append(f"{s['nombre']}: forecast operativo desde "
                              f"{fa}-{fm:02d}; {a}-{sol.mes_init:02d} no existe")
    return avisos


def construir_solicitudes(sistemas, variables, modo, mes_init, leads,
                          hindcast=config.HINDCAST_DEFECTO, anio_forecast=None,
                          bloque_anios=config.BLOQUE_ANIOS_DEFECTO, **kw) -> list[Solicitud]:
    sols = []
    for sis in sistemas:
        for var in variables:
            if modo in ("hindcast", "ambos"):
                anios = list(range(hindcast[0], hindcast[1] + 1))
                paso = bloque_anios if bloque_anios and bloque_anios > 0 else len(anios)
                for i in range(0, len(anios), paso):
                    sols.append(Solicitud(sis, var, "hindcast",
                                          anios[i:i + paso],
                                          mes_init, leads, **kw))
            if modo in ("forecast", "ambos"):
                sols.append(Solicitud(sis, var, "forecast", [anio_forecast],
                                      mes_init, leads, **kw))
    return sols


# ----------------------------------------------------------------------
def _cliente():
    try:
        import cdsapi
    except ImportError as e:  # pragma: no cover
        raise SystemExit("Falta cdsapi: pip install -r requirements.txt") from e
    # Orden: CDSAPI_URL/CDSAPI_KEY -> CDSAPI_RC -> .cdsapirc del proyecto -> ~/.cdsapirc.
    # Nunca credenciales en el código.
    local = Path(__file__).resolve().parent.parent / ".cdsapirc"
    if "CDSAPI_KEY" not in os.environ and "CDSAPI_RC" not in os.environ:
        if config.CDSAPIRC:                       # nimbus.ini -> rutas.cdsapirc
            if not Path(config.CDSAPIRC).exists():
                raise SystemExit(f"No existe el archivo de credenciales {config.CDSAPIRC} "
                                 "(rutas.cdsapirc en nimbus.ini)")
            os.environ["CDSAPI_RC"] = config.CDSAPIRC
        elif local.exists():
            os.environ["CDSAPI_RC"] = str(local)
    return cdsapi.Client(quiet=True, progress=True)


def descargar(sols: list[Solicitud], raiz: Path, dry_run=False,
              sobrescribir=False, reintentos=3) -> list[dict]:
    raiz = Path(raiz)
    resultados = []
    cliente = None if dry_run else _cliente()

    for i, sol in enumerate(sols, 1):
        destino = sol.ruta_salida(raiz)
        req = sol.peticion_cds()
        reg = {"archivo": str(destino), "peticion": req, "estado": None,
               "version_modelo": config.SISTEMAS[sol.sistema].get("version")}
        for a in validar(sol):
            log.warning(a)
        log.info("[%d/%d] %s", i, len(sols), destino.name)

        if destino.exists() and not sobrescribir:
            log.info("  ya existe, se omite")
            reg["estado"] = "omitido"
        elif dry_run:
            log.info("  DRY-RUN %s", json.dumps(req))
            reg["estado"] = "dry-run"
        else:
            destino.parent.mkdir(parents=True, exist_ok=True)
            tmp = destino.with_suffix(destino.suffix + ".part")
            for intento in range(1, reintentos + 1):
                try:
                    t0 = time.time()
                    cliente.retrieve(config.DATASET, req).download(str(tmp))
                    _finalizar(tmp, destino)
                    reg.update(estado="ok", segundos=round(time.time() - t0),
                               bytes=destino.stat().st_size)
                    log.info("  OK (%.1f MB)", destino.stat().st_size / 1e6)
                    break
                except Exception as e:  # noqa: BLE001
                    log.error("  intento %d/%d falló: %s", intento, reintentos, e)
                    reg.update(estado="error", error=str(e))
                    if tmp.exists():
                        tmp.unlink()
                    if intento < reintentos:
                        time.sleep(30 * intento)
        resultados.append(reg)

    _escribir_manifiesto(raiz, resultados)
    return resultados


def _finalizar(tmp: Path, destino: Path):
    """Mueve la descarga a su nombre final.

    En NetCDF el CDS a veces entrega un .zip (cuando separa campos). En ese
    caso se extrae: si trae un solo .nc se usa como destino; si trae varios
    se dejan en una carpeta con el mismo nombre base.
    """
    if zipfile.is_zipfile(tmp):
        with zipfile.ZipFile(tmp) as z:
            ncs = [n for n in z.namelist() if not n.endswith("/")]
            if len(ncs) == 1:
                with z.open(ncs[0]) as src, open(destino, "wb") as dst:
                    shutil.copyfileobj(src, dst)
            else:
                carpeta = destino.with_suffix("")
                carpeta.mkdir(parents=True, exist_ok=True)
                z.extractall(carpeta)
                log.warning("  el CDS devolvió %d archivos; quedaron en %s",
                            len(ncs), carpeta)
                destino.write_text("\n".join(ncs))  # marcador para reanudar
        tmp.unlink()
    else:
        os.replace(tmp, destino)


def _escribir_manifiesto(raiz: Path, resultados: list[dict]):
    raiz.mkdir(parents=True, exist_ok=True)
    ruta = raiz / "manifiesto_descargas.jsonl"
    marca = dt.datetime.now().isoformat(timespec="seconds")
    with open(ruta, "a", encoding="utf-8") as f:
        for r in resultados:
            f.write(json.dumps({"fecha": marca, **r}, ensure_ascii=False) + "\n")
