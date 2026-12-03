"""Configuración de sistemas C3S y variables para el proyecto Nimbus (IDEAM).

Fuente: Copernicus Knowledge Base, "Description of the C3S seasonal multi-system"
y "Start dates available in the CDS per forecast system" (consultado oct-2026).
"""

DATASET = "seasonal-monthly-single-levels"

# Sistemas asignados al equipo Nimbus (versión más reciente de cada centro).
# Hindcast y forecast se piden SIEMPRE con el mismo `system`, así ambos
# provienen de la misma versión del modelo. `centre` y `system` son los valores
# exactos que espera la API del CDS.
SISTEMAS = {
    "jma": {
        "nombre": "JMA CPS4",
        "centre": "jma",
        "system": "4",
        "version": "cps4-v20260101",
        "hindcast": (1993, 2020),   # 1991-1992 no disponibles en el CDS
        "forecast_desde": (2026, 4),
    },
    "meteo_france": {
        "nombre": "Météo-France System 9",
        "centre": "meteo_france",
        "system": "9",
        "version": "system9-v20250101",
        "hindcast": (1993, 2024),
        "forecast_desde": (2025, 5),
    },
    "cmcc": {
        "nombre": "CMCC SPS4",
        "centre": "cmcc",
        "system": "4",
        "version": "cmcc-cm3-v20231101",
        "hindcast": (1993, 2024),
        "forecast_desde": (2025, 8),
    },
}

# Alias cortos -> nombre de variable en el CDS.
# Ojo: total_precipitation en medias mensuales viene como TASA (m/s);
# la conversión a mm/día se hace en el Sprint 2 (x 86400 x 1000).
VARIABLES = {
    "prec": "total_precipitation",
    "t2m": "2m_temperature",
    # Extensibles (ET-04):
    "u10": "10m_u_component_of_wind",
    "v10": "10m_v_component_of_wind",
    "ssrd": "surface_solar_radiation_downwards",
}

VARIABLES_DEFECTO = ["prec", "t2m"]

# Periodo común entre los tres sistemas (limitado por JMA CPS4).
HINDCAST_DEFECTO = (1993, 2020)

PRODUCTO_DEFECTO = "monthly_mean"   # todos los miembros del ensamble
FORMATO_DEFECTO = "netcdf"

# 0 = todo el periodo de hindcast en una sola petición (un archivo por
# sistema y variable). Usar un valor > 0 solo si el CDS rechaza la petición.
BLOQUE_ANIOS_DEFECTO = 0
LEADS_DEFECTO = [1, 2, 3, 4, 5, 6]

# Día del mes en que el CDS publica los forecasts nuevos (12 UTC).
DIA_PUBLICACION = 13

# Ruta del archivo con el token del CDS; la fija nimbus.ini (rutas.cdsapirc).
CDSAPIRC = None
