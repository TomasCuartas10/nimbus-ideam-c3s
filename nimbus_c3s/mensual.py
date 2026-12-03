"""Ciclo mensual completo: descargar -> convertir -> ensamblar.

Pensado para correr en el servidor del IDEAM una vez al mes, después del día 13
(cuando C3S publica el pronóstico nuevo).
"""

from __future__ import annotations

import logging
from pathlib import Path

from . import config
from .convertir import convertir, etiqueta_temporada
from .descarga import construir_solicitudes, descargar, forecast_mas_reciente
from .ensamble import ensamblar

log = logging.getLogger("nimbus.mensual")


def temporadas(init_mes: int, tipo: str, incluir_mes_inicio: bool = False) -> list[list[int]]:
    """Meses objetivo a partir del mes de inicio.

    Por defecto sigue la convención del IDEAM/NMME: las temporadas empiezan el mes
    SIGUIENTE al de emisión (en C3S el lead 1 es el propio mes de emisión). Con 6
    leads de C3S quedan 3 trimestres móviles (leads 2-4, 3-5, 4-6) y 5 meses
    (leads 2..6), que son los que coinciden con NMME para el ensamble.
    Con incluir_mes_inicio=True se agregan las temporadas que empiezan en el lead 1.
    """
    mes = lambda lead: (init_mes + lead - 2) % 12 + 1  # noqa: E731
    l0 = 1 if incluir_mes_inicio else 2
    tri = [[mes(l), mes(l + 1), mes(l + 2)] for l in range(l0, 5)]
    uno = [[mes(l)] for l in range(l0, 7)]
    return {"trimestres": tri, "meses": uno, "todas": tri + uno}[tipo]


def ciclo(init_anio=None, init_mes=None, sistemas=tuple(config.SISTEMAS),
          variables=tuple(config.VARIABLES_DEFECTO), tipo_temporadas="todas",
          hindcast=config.HINDCAST_DEFECTO, raiz=Path("data/raw"),
          salida=Path("data/cpt"), nmme=Path("nmme"), peso_nmme=0.5,
          descargar_datos=True, incluir_mes_inicio=False, ensambles=None) -> dict:
    a_rec, m_rec = forecast_mas_reciente()
    init_anio, init_mes = init_anio or a_rec, init_mes or m_rec
    resumen = {"init": f"{init_anio}-{init_mes:02d}", "descargas_error": 0,
               "archivos": [], "errores": []}
    ensambles = Path(ensambles) if ensambles else Path(salida) / "ensambles"
    log.info("=== Ciclo mensual · inicio %d-%02d · variables %s · NMME %.0f %% ===",
             init_anio, init_mes, ", ".join(variables), 100 * peso_nmme)

    if descargar_datos:
        sols = construir_solicitudes(list(sistemas), list(variables), "ambos", init_mes,
                                     config.LEADS_DEFECTO, hindcast=hindcast,
                                     anio_forecast=init_anio)
        res = descargar(sols, raiz)
        resumen["descargas_error"] = sum(r["estado"] == "error" for r in res)

    temps = temporadas(init_mes, tipo_temporadas, incluir_mes_inicio)
    nmme_dir = Path(nmme) if nmme and Path(nmme).exists() else None
    if nmme and nmme_dir is None:
        log.warning("No existe la carpeta NMME %s: se generan los modelos y el ensamble C3S, "
                    "pero no el ensamble C3S+NMME. Cree la carpeta y deje ahí los archivos "
                    "NMME del IDEAM (nombres de la NOAA, p. ej. nmme_precip_fcst_Novic_12-2_2026-2027.txt; origen: "
                    "https://ftp.cpc.ncep.noaa.gov/International/nmme/).",
                    Path(nmme).resolve())
    for var in variables:
        for meses in temps:
            etq = f"{var} {etiqueta_temporada(meses)}"
            try:
                for s in sistemas:
                    resumen["archivos"] += convertir(s, var, init_mes, meses, init_anio,
                                                     hindcast, raiz, salida)
                resumen["archivos"] += ensamblar(var, init_mes, meses, init_anio, sistemas,
                                                 salida, ensambles, nmme_dir, peso_nmme)
            except (FileNotFoundError, ValueError) as e:
                log.error("%s: %s", etq, e)
                resumen["errores"].append(f"{etq}: {e}")
    log.info("=== Fin: %d archivos CPT, %d errores de conversión, %d descargas con error ===",
             len(resumen["archivos"]), len(resumen["errores"]), resumen["descargas_error"])
    return resumen


# ---------------------------------------------------------------------------
# Revisión: qué hay y qué falta para un mes, sin descargar ni convertir nada
# ---------------------------------------------------------------------------
def _hay_descarga(raiz: Path, sistema: str, var: str, modo: str, init_mes: int,
                  leads: list[int], init_anio: int) -> bool:
    import re
    carpeta = Path(raiz) / sistema / modo
    for f in carpeta.glob(f"{sistema}_{var}_{modo}_*_init{init_mes:02d}_L*.nc"):
        if modo == "forecast" and f"_{init_anio}_" not in f.name:
            continue
        m = re.search(r"_L(\d+)-(\d+)\.nc$", f.name)
        if m and int(m.group(1)) <= min(leads) and max(leads) <= int(m.group(2)):
            return True
    return False


def revisar(init_anio=None, init_mes=None, sistemas=tuple(config.SISTEMAS),
            variables=tuple(config.VARIABLES_DEFECTO), tipo_temporadas="todas",
            raiz=Path("data/raw"), salida=Path("data/cpt"), nmme=Path("nmme"),
            incluir_mes_inicio=False, ensambles=None) -> dict:
    """Revisa, sin descargar ni convertir, qué está listo para el mes y qué falta."""
    from .convertir import leads_para
    from .ensamble import NOMBRES_NMME, _buscar_nmme, _primer_T, _tag

    a_rec, m_rec = forecast_mas_reciente()
    init_anio, init_mes = init_anio or a_rec, init_mes or m_rec
    salida = Path(salida)
    ens = Path(ensambles) if ensambles else salida / "ensambles"
    nmme_dir = Path(nmme) if nmme and Path(nmme).exists() else None
    ok, no = "OK", "--"
    filas, faltas = [], {"descarga": False, "convertir": False, "nmme": [], "ensamblar": False}

    def existe(carpeta, patron):
        return any(Path(carpeta).glob(patron))

    for var in variables:
        for meses in temporadas(init_mes, tipo_temporadas, incluir_mes_inicio):
            leads = leads_para(init_mes, meses)
            tag = _tag(init_mes, meses)
            d = all(_hay_descarga(raiz, s, var, m, init_mes, leads, init_anio)
                    for s in sistemas for m in ("hindcast", "forecast"))
            c = all(existe(salida / s, f"PtorX_{s}_{var}_hcst_{tag}_*.txt") and
                    existe(salida / s, f"PtorZ_{s}_{var}_fcst_{tag}_{init_anio}-*.txt") for s in sistemas)
            e = (existe(ens, f"PtorX_c3s_{var}_hcst_{tag}_*.txt") and
                 existe(ens, f"PtorZ_c3s_{var}_fcst_{tag}_{init_anio}-*.txt"))
            zc3s = next(iter(sorted(ens.glob(f"PtorZ_c3s_{var}_fcst_{tag}_{init_anio}-*.txt"))), None)
            T = _primer_T(zc3s) if zc3s else None
            nombres = NOMBRES_NMME.get(var, [var])
            nh = bool(nmme_dir and _buscar_nmme(nmme_dir, nombres, "hcst", tag))
            nf = bool(nmme_dir and _buscar_nmme(nmme_dir, nombres, "fcst", tag, T))
            en = (existe(ens, f"PtorX_c3s-nmme_{var}_hcst_{tag}_*.txt") and
                  existe(ens, f"PtorZ_c3s-nmme_{var}_fcst_{tag}_{init_anio}-*.txt"))
            filas.append((var, tag.split("_", 1)[1], d, c, e, nh and nf, en))
            faltas["descarga"] |= not d
            faltas["convertir"] |= d and not c
            if not (nh and nf):
                for tipo, hay in (("hcst", nh), ("fcst", nf)):
                    if not hay:
                        faltas["nmme"].append(f"nmme_{nombres[0]}_{tipo}_{tag}_<años>.txt")
            faltas["ensamblar"] |= c and (not e or (nh and nf and not en))

    print(f"\nRevisión del ciclo · inicio {init_anio}-{init_mes:02d} · NMME en: "
          f"{nmme_dir.resolve() if nmme_dir else '(no existe la carpeta ' + str(nmme) + ')'}\n")
    print(f"{'Variable':<9}{'Temporada':<11}{'Descarga':<10}{'CPT modelos':<13}"
          f"{'Ens. C3S':<10}{'NMME':<7}{'Ens. C3S+NMME'}")
    print("-" * 74)
    for var, temp, d, c, e, n, en in filas:
        print(f"{var:<9}{temp:<11}{ok if d else no:<10}{ok if c else no:<13}"
              f"{ok if e else no:<10}{ok if n else no:<7}{ok if en else no}")
    completo = sum(all(f[2:]) for f in filas)
    print("-" * 74)
    print(f"{completo} de {len(filas)} temporadas completas.\n")
    base = f"python -m nimbus_c3s actualizar --init-anio {init_anio} --init-mes {init_mes}"
    if faltas["descarga"]:
        print(f"* Falta descargar de C3S:   {base}")
    if faltas["convertir"] or faltas["ensamblar"]:
        print(f"* Falta convertir/ensamblar: {base} --sin-descarga")
    if faltas["nmme"]:
        print(f"* Faltan {len(faltas['nmme'])} archivos NMME (bajarlos de "
              f"https://ftp.cpc.ncep.noaa.gov/International/nmme/ a la carpeta nmme/), por ejemplo:")
        for f in faltas["nmme"][:6]:
            print(f"    {f}")
        if len(faltas["nmme"]) > 6:
            print(f"    … y {len(faltas['nmme']) - 6} más")
    if completo == len(filas):
        print("Todo listo: los archivos de data/cpt/ y data/cpt/ensambles/ se pueden cargar en CPT.")
    return {"temporadas": len(filas), "completas": completo}
