"""Configuración editable de la herramienta: archivo nimbus.ini.

Orden de prioridad (de mayor a menor):
  1. Lo que se escribe en el comando  (ej. --peso-nmme 0.3)
  2. El archivo nimbus.ini            (se edita con el Bloc de notas)
  3. Los valores por defecto de este módulo

El archivo se busca en este orden: opción --config, variable de entorno
NIMBUS_CONFIG, y nimbus.ini en la carpeta desde donde se ejecuta el comando.
Las rutas relativas del archivo se interpretan respecto a la carpeta del archivo.
"""

from __future__ import annotations

import configparser
import os
from dataclasses import dataclass, field
from pathlib import Path

from . import config

ARCHIVO = "nimbus.ini"

# Sección -> clave -> (valor por defecto, descripción)
DEFECTO = {
    "rutas": {
        "descargas": ("data/raw", "Descargas NetCDF de Copernicus"),
        "salida_cpt": ("data/cpt", "Archivos CPT por modelo"),
        "ensambles": ("data/cpt/ensambles", "Archivos CPT de los ensambles"),
        "nmme": ("nmme", "Archivos CPT de NMME descargados de la NOAA (se busca en subcarpetas)"),
        "logs": ("logs", "Registros de cada ejecución"),
        "cdsapirc": ("", "Archivo con el token del CDS (vacío = el del usuario o el del proyecto)"),
    },
    "ensamble": {
        "peso_nmme": ("0.5", "Peso de NMME en el ensamble C3S+NMME (0.5 = 50/50; 0.25 = 1 de 4 modelos)"),
    },
    "descarga": {
        "sistemas": ("jma, meteo_france, cmcc", "Modelos de Copernicus que se descargan"),
        "variables": ("prec, t2m", "Variables por defecto (opcionales: u10, v10, ssrd)"),
        "hindcast": ("1993-2020", "Periodo del hindcast"),
    },
    "temporadas": {
        "tipo": ("todas", "trimestres, meses o todas"),
        "incluir_mes_inicio": ("no", "si = agrega las temporadas que empiezan en el mes de emisión"),
    },
    "modelos": {
        f"{s}_{k}": (str(v[k]), f"{'Número de sistema' if k == 'system' else 'Versión'} de {v['nombre']} en el CDS")
        for s, v in config.SISTEMAS.items() for k in ("system", "version")
    },
}


@dataclass
class Ajustes:
    archivo: Path | None
    valores: dict = field(default_factory=dict)   # (sección, clave) -> texto
    origen: dict = field(default_factory=dict)    # (sección, clave) -> "nimbus.ini" | "defecto"

    def texto(self, sec, clave):
        return self.valores[(sec, clave)]

    def ruta(self, clave) -> Path | None:
        t = self.valores[("rutas", clave)].strip()
        if not t:
            return None
        p = Path(os.path.expandvars(os.path.expanduser(t)))
        if not p.is_absolute() and self.archivo is not None:
            p = self.archivo.parent / p
        return p

    def lista(self, sec, clave) -> list[str]:
        return [x.strip() for x in self.valores[(sec, clave)].replace(";", ",").split(",") if x.strip()]

    @property
    def peso_nmme(self) -> float:
        return float(self.valores[("ensamble", "peso_nmme")].replace(",", "."))

    @property
    def hindcast(self) -> tuple[int, int]:
        a, b = self.valores[("descarga", "hindcast")].split("-")
        return int(a), int(b)

    @property
    def incluir_mes_inicio(self) -> bool:
        return self.valores[("temporadas", "incluir_mes_inicio")].strip().lower() in ("si", "sí", "yes", "true", "1")


def buscar_archivo(explicito: str | None = None) -> Path | None:
    for c in (explicito, os.environ.get("NIMBUS_CONFIG"), ARCHIVO):
        if c and Path(c).is_file():
            return Path(c).resolve()
    if explicito:
        raise SystemExit(f"No existe el archivo de configuración {explicito}")
    return None


def cargar(explicito: str | None = None) -> Ajustes:
    ruta = buscar_archivo(explicito)
    aj = Ajustes(ruta)
    cp = configparser.ConfigParser(inline_comment_prefixes=("#", ";"))
    if ruta:
        cp.read(ruta, encoding="utf-8")
    for sec, claves in DEFECTO.items():
        for clave, (defecto, _) in claves.items():
            if cp.has_option(sec, clave):
                aj.valores[(sec, clave)] = cp.get(sec, clave).strip()
                aj.origen[(sec, clave)] = ruta.name
            else:
                aj.valores[(sec, clave)] = defecto
                aj.origen[(sec, clave)] = "defecto"
    _validar(aj)
    _aplicar(aj)
    return aj


def _validar(aj: Ajustes):
    errores = []
    try:
        if not 0 <= aj.peso_nmme <= 1:
            errores.append("peso_nmme debe estar entre 0 y 1")
    except ValueError:
        errores.append(f"peso_nmme no es un número: {aj.texto('ensamble', 'peso_nmme')}")
    for s in aj.lista("descarga", "sistemas"):
        if s not in config.SISTEMAS:
            errores.append(f"sistema desconocido: {s} (válidos: {', '.join(config.SISTEMAS)})")
    for v in aj.lista("descarga", "variables"):
        if v not in config.VARIABLES:
            errores.append(f"variable desconocida: {v} (válidas: {', '.join(config.VARIABLES)})")
    if aj.texto("temporadas", "tipo") not in ("trimestres", "meses", "todas"):
        errores.append("tipo de temporadas debe ser trimestres, meses o todas")
    try:
        aj.hindcast
    except ValueError:
        errores.append("hindcast debe tener la forma AAAA-AAAA")
    if errores:
        donde = aj.archivo or "valores por defecto"
        raise SystemExit("Error en la configuración (" + str(donde) + "):\n  - " + "\n  - ".join(errores))


def _aplicar(aj: Ajustes):
    """Lleva al módulo config lo que el resto del código lee de ahí."""
    for s, v in config.SISTEMAS.items():
        v["system"] = aj.texto("modelos", f"{s}_system")
        v["version"] = aj.texto("modelos", f"{s}_version")
    config.VARIABLES_DEFECTO = aj.lista("descarga", "variables")
    config.HINDCAST_DEFECTO = aj.hindcast
    rc = aj.ruta("cdsapirc")
    config.CDSAPIRC = str(rc) if rc else None


def mostrar(aj: Ajustes) -> str:
    lineas = [f"Configuración en uso · archivo: {aj.archivo or '(ninguno: valores por defecto)'}", ""]
    for sec, claves in DEFECTO.items():
        lineas.append(f"[{sec}]")
        for clave in claves:
            val = aj.valores[(sec, clave)]
            if sec == "rutas" and val:
                val = f"{val}  →  {aj.ruta(clave)}"
            lineas.append(f"  {clave:<20} = {val or '(vacío)':<45} [{aj.origen[(sec, clave)]}]")
        lineas.append("")
    lineas.append("Prioridad: comando > nimbus.ini > defecto.  Editar con: notepad nimbus.ini")
    return "\n".join(lineas)


def plantilla() -> str:
    """Texto de un nimbus.ini con todos los valores por defecto y comentarios."""
    out = ["# Configuración de la herramienta Nimbus (nimbus_c3s).",
           "# Lo que se escriba en el comando tiene prioridad sobre este archivo.",
           "# Ver la configuración en uso:  python -m nimbus_c3s config", ""]
    for sec, claves in DEFECTO.items():
        out.append(f"[{sec}]")
        for clave, (defecto, desc) in claves.items():
            out.append(f"# {desc}")
            out.append(f"{clave} = {defecto}")
        out.append("")
    return "\n".join(out)
