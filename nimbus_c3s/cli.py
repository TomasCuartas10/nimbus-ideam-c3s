"""Interfaz de consola: python -m nimbus_c3s <comando> --help

Los valores por defecto de las opciones salen de nimbus.ini (ver ajustes.py);
lo que se escriba en el comando siempre tiene prioridad.
"""

from __future__ import annotations

import argparse
import datetime as dt
import logging
import sys
from pathlib import Path

from . import ajustes, config
from .descarga import construir_solicitudes, descargar, forecast_mas_reciente


def _rango(txt: str) -> list[int]:
    """'1-6' -> [1..6]; '1,3,5' -> [1,3,5]"""
    out = []
    for parte in txt.split(","):
        if "-" in parte:
            a, b = parte.split("-")
            out.extend(range(int(a), int(b) + 1))
        else:
            out.append(int(parte))
    return sorted(set(out))


def _peso(txt: str) -> float:
    v = float(txt.replace(",", "."))
    if not 0 <= v <= 1:
        raise argparse.ArgumentTypeError("debe estar entre 0 y 1 (0.5 = 50/50)")
    return v


def _construir_parser(aj: ajustes.Ajustes) -> argparse.ArgumentParser:
    sis_def = aj.lista("descarga", "sistemas")
    var_def = aj.lista("descarga", "variables")
    p = argparse.ArgumentParser(
        prog="nimbus_c3s",
        description="Predictores estacionales de Copernicus C3S (JMA CPS4, Météo-France "
                    "System 9, CMCC SPS4) en formato CPT, con ensambles C3S y C3S+NMME. "
                    "Los valores por defecto se ajustan en nimbus.ini.")
    p.add_argument("--config", metavar="ARCHIVO.ini",
                   help="Archivo de configuración (defecto: nimbus.ini en la carpeta actual)")
    sub = p.add_subparsers(dest="cmd", required=True)

    def comunes(sp, sistemas=True, variables=True):
        if sistemas:
            sp.add_argument("--sistemas", nargs="+", default=sis_def, choices=list(config.SISTEMAS),
                            help=f"Defecto: {' '.join(sis_def)}")
        if variables:
            sp.add_argument("--variables", nargs="+", default=var_def, choices=list(config.VARIABLES),
                            help=f"Defecto: {' '.join(var_def)}. Opcionales: u10 v10 ssrd")
        sp.add_argument("-v", "--verbose", action="store_true")

    # ---- descargar
    d = sub.add_parser("descargar", help="Descargar hindcast y/o forecast del CDS")
    comunes(d)
    d.add_argument("--modo", choices=["hindcast", "forecast", "ambos"], default="ambos")
    d.add_argument("--init-anio", type=int, help="Año de inicialización (defecto: el más reciente)")
    d.add_argument("--init-mes", type=int, help="Mes de inicialización 1-12 (defecto: el más reciente)")
    d.add_argument("--leads", type=_rango, default=config.LEADS_DEFECTO,
                   help="Meses de anticipación, ej. 1-3 o 1,2,3 (defecto 1-6)")
    d.add_argument("--hindcast", type=_rango, metavar="AAAA-AAAA", default=None,
                   help=f"Periodo hindcast (defecto {aj.texto('descarga', 'hindcast')})")
    d.add_argument("--bloque-anios", type=int, default=config.BLOQUE_ANIOS_DEFECTO,
                   help="Años de hindcast por petición (0 = todo el periodo en un archivo)")
    d.add_argument("--producto", default=config.PRODUCTO_DEFECTO, choices=["monthly_mean", "ensemble_mean"])
    d.add_argument("--formato", choices=["netcdf", "grib"], default=config.FORMATO_DEFECTO)
    d.add_argument("--area", nargs=4, type=float, metavar=("N", "W", "S", "E"),
                   help="Recorte opcional solo de la descarga (el IDEAM usa global)")
    d.add_argument("--salida", type=Path, default=aj.ruta("descargas"))
    d.add_argument("--dry-run", action="store_true", help="Mostrar las peticiones sin descargar")
    d.add_argument("--sobrescribir", action="store_true")

    # ---- convertir
    c = sub.add_parser("convertir", help="Convertir descargas NetCDF a archivos CPT (PtorX/PtorZ)")
    comunes(c)
    c.add_argument("--init-anio", type=int, help="Año del forecast (defecto: el más reciente)")
    c.add_argument("--init-mes", type=int, help="Mes de inicialización (defecto: el más reciente)")
    c.add_argument("--temporada", required=True,
                   help="Meses objetivo: '10-12' (estacional), '11' (mensual), '11-1' (cruza año)")
    c.add_argument("--modo", choices=["hindcast", "forecast", "ambos"], default="ambos")
    c.add_argument("--hindcast", type=_rango, metavar="AAAA-AAAA", default=None)
    c.add_argument("--rejilla", choices=["ideam", "nativa"], default="ideam",
                   help="ideam = 1° 181x360 como NMME (defecto); nativa = la del modelo")
    c.add_argument("--entrada", type=Path, default=aj.ruta("descargas"))
    c.add_argument("--salida", type=Path, default=aj.ruta("salida_cpt"))

    # ---- validar
    v = sub.add_parser("validar", help="Revisar archivos CPT y compararlos con una referencia")
    v.add_argument("archivos", nargs="+", type=Path)
    v.add_argument("--referencia", type=Path, help="Archivo CPT del IDEAM para comparar")
    v.add_argument("-v", "--verbose", action="store_true")

    def ensamble_opts(sp):
        sp.add_argument("--nmme", type=Path, default=aj.ruta("nmme"),
                        help=f"Carpeta con los archivos CPT de NMME de la NOAA (se busca en subcarpetas). "
                             f"Defecto: {aj.texto('rutas', 'nmme')}")
        sp.add_argument("--peso-nmme", type=_peso, default=aj.peso_nmme,
                        help=f"Peso de NMME en el ensamble C3S+NMME, entre 0 y 1 "
                             f"(defecto {aj.peso_nmme}; 0.5 = 50/50, 0.25 = 1 de 4 modelos)")
        sp.add_argument("--modo", choices=["fuentes", "modelos"], default=None,
                        help="Atajo: fuentes = --peso-nmme 0.5; modelos = NMME como un modelo más")

    # ---- ensamblar
    e = sub.add_parser("ensamblar", help="Ensamble C3S (3 modelos) y ensamble C3S + NMME")
    comunes(e)
    e.add_argument("--init-anio", type=int)
    e.add_argument("--init-mes", type=int)
    e.add_argument("--temporada", required=True)
    ensamble_opts(e)
    e.add_argument("--entrada", type=Path, default=aj.ruta("salida_cpt"))
    e.add_argument("--salida", type=Path, default=aj.ruta("ensambles"))

    # ---- actualizar
    m = sub.add_parser("actualizar", help="Ciclo mensual completo: descargar + convertir + ensamblar")
    comunes(m)
    m.add_argument("--init-anio", type=int)
    m.add_argument("--init-mes", type=int)
    m.add_argument("--temporadas", choices=["trimestres", "meses", "todas"],
                   default=aj.texto("temporadas", "tipo"))
    m.add_argument("--incluir-mes-inicio", action=argparse.BooleanOptionalAction,
                   default=aj.incluir_mes_inicio,
                   help="Incluir las temporadas que empiezan en el mes de emisión (lead 1 de C3S)")
    ensamble_opts(m)
    m.add_argument("--revisar", action="store_true",
                   help="Solo revisar qué está listo y qué falta para el mes (no descarga ni convierte)")
    m.add_argument("--sin-descarga", action="store_true", help="Usar solo lo ya descargado")

    # ---- config
    g = sub.add_parser("config", help="Ver la configuración en uso o crear nimbus.ini")
    g.add_argument("--crear", action="store_true",
                   help="Crear nimbus.ini con los valores por defecto (no sobrescribe uno existente)")
    g.add_argument("-v", "--verbose", action="store_true")
    return p


def _registro(aj: ajustes.Ajustes, verbose: bool, a_archivo: bool):
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    raiz = logging.getLogger()
    raiz.setLevel(logging.DEBUG if verbose else logging.INFO)
    consola = logging.StreamHandler()
    consola.setFormatter(fmt)
    raiz.addHandler(consola)
    carpeta = aj.ruta("logs")
    if a_archivo and carpeta:
        try:
            carpeta.mkdir(parents=True, exist_ok=True)
            fh = logging.FileHandler(carpeta / f"nimbus_{dt.date.today():%Y-%m}.log", encoding="utf-8")
            fh.setFormatter(fmt)
            raiz.addHandler(fh)
        except OSError as ex:
            logging.warning("No se pudo abrir el registro en %s: %s", carpeta, ex)


def main(argv=None):
    # En Windows la consola o un log redirigido pueden no ser UTF-8 (tildes, ✓ ✗).
    for flujo in (sys.stdout, sys.stderr):
        try:
            flujo.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    pre = argparse.ArgumentParser(add_help=False)
    pre.add_argument("--config")
    conocidos, _ = pre.parse_known_args(argv)
    aj = ajustes.cargar(conocidos.config)

    a = _construir_parser(aj).parse_args(argv)
    _registro(aj, a.verbose, a.cmd in ("descargar", "convertir", "ensamblar", "actualizar"))
    if aj.archivo and a.cmd != "config":
        logging.info("Configuración: %s", aj.archivo)

    if getattr(a, "modo", None) in ("fuentes", "modelos") and a.cmd in ("ensamblar", "actualizar"):
        a.peso_nmme = 0.5 if a.modo == "fuentes" else 1 / (len(a.sistemas) + 1)

    if a.cmd == "config":
        return _cmd_config(aj, a)
    if a.cmd == "convertir":
        return _cmd_convertir(a)
    if a.cmd == "validar":
        return _cmd_validar(a)
    if a.cmd == "ensamblar":
        return _cmd_ensamblar(a)
    if a.cmd == "actualizar":
        return _cmd_actualizar(aj, a)
    return _cmd_descargar(a)


def _cmd_config(aj, a):
    if a.crear:
        destino = Path(ajustes.ARCHIVO)
        if destino.exists():
            print(f"Ya existe {destino.resolve()}; no se sobrescribe. Edítelo con: notepad {destino}")
            return 1
        destino.write_text(ajustes.plantilla(), encoding="utf-8")
        print(f"Creado {destino.resolve()}. Edítelo con: notepad {destino}")
        return 0
    print(ajustes.mostrar(aj))
    return 0


def _cmd_descargar(a):
    anio_rec, mes_rec = forecast_mas_reciente()
    init_anio = a.init_anio or anio_rec
    init_mes = a.init_mes or mes_rec
    hind = (min(a.hindcast), max(a.hindcast)) if a.hindcast else config.HINDCAST_DEFECTO
    logging.info("Init forecast: %d-%02d | hindcast %d-%d | leads %s", init_anio, init_mes, *hind, a.leads)
    sols = construir_solicitudes(
        a.sistemas, a.variables, a.modo, init_mes, a.leads,
        hindcast=hind, anio_forecast=init_anio, bloque_anios=a.bloque_anios,
        producto=a.producto, formato=a.formato, area=a.area)
    res = descargar(sols, a.salida, dry_run=a.dry_run, sobrescribir=a.sobrescribir)
    errores = [r for r in res if r["estado"] == "error"]
    logging.info("Fin: %d peticiones, %d errores", len(res), len(errores))
    return 1 if errores else 0


def _cmd_actualizar(aj, a):
    from .mensual import ciclo, revisar
    comun = dict(nmme=a.nmme, incluir_mes_inicio=a.incluir_mes_inicio,
                 raiz=aj.ruta("descargas"), salida=aj.ruta("salida_cpt"), ensambles=aj.ruta("ensambles"))
    if a.revisar:
        r = revisar(a.init_anio, a.init_mes, a.sistemas, a.variables, a.temporadas, **comun)
        return 0 if r["completas"] == r["temporadas"] else 1
    r = ciclo(a.init_anio, a.init_mes, a.sistemas, a.variables, a.temporadas,
              hindcast=config.HINDCAST_DEFECTO, peso_nmme=a.peso_nmme,
              descargar_datos=not a.sin_descarga, **comun)
    return 1 if (r["errores"] or r["descargas_error"]) else 0


def _cmd_convertir(a):
    from .convertir import convertir, parse_temporada
    anio_rec, mes_rec = forecast_mas_reciente()
    init_anio = a.init_anio or anio_rec
    init_mes = a.init_mes or mes_rec
    hind = (min(a.hindcast), max(a.hindcast)) if a.hindcast else config.HINDCAST_DEFECTO
    meses = parse_temporada(a.temporada)
    errores, hechos = 0, []
    for sis in a.sistemas:
        for var in a.variables:
            try:
                hechos += convertir(sis, var, init_mes, meses, init_anio, hind,
                                    a.entrada, a.salida, a.modo, a.rejilla)
            except (FileNotFoundError, ValueError) as e:
                errores += 1
                logging.error("%s/%s: %s", sis, var, e)
    logging.info("Fin: %d archivos CPT generados, %d errores", len(hechos), errores)
    return 1 if errores else 0


def _cmd_ensamblar(a):
    from .convertir import parse_temporada
    from .ensamble import ensamblar
    anio_rec, mes_rec = forecast_mas_reciente()
    init_anio = a.init_anio or anio_rec
    init_mes = a.init_mes or mes_rec
    nmme = a.nmme if a.nmme and a.nmme.exists() else None
    if nmme is None:
        logging.warning("No existe la carpeta NMME %s: solo se hace el ensamble C3S", a.nmme)
    errores, hechos = 0, []
    for var in a.variables:
        try:
            hechos += ensamblar(var, init_mes, parse_temporada(a.temporada), init_anio,
                                a.sistemas, a.entrada, a.salida, nmme, a.peso_nmme)
        except (FileNotFoundError, ValueError) as e:
            errores += 1
            logging.error("%s: %s", var, e)
    logging.info("Fin: %d archivos de ensamble, %d errores", len(hechos), errores)
    return 1 if errores else 0


def _cmd_validar(a):
    from .convertir import validar
    malos = 0
    for f in a.archivos:
        info, problemas = validar(f, a.referencia)
        print("\n".join(info))
        for pr in problemas:
            print("  ✗", pr)
        if not problemas:
            print("  ✓ estructura correcta" + (" y compatible con la referencia" if a.referencia else ""))
        malos += bool(problemas)
    return 1 if malos else 0


if __name__ == "__main__":
    sys.exit(main())
