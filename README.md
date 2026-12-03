# Nimbus – Herramienta C3S → CPT (IDEAM)

Descarga automatizada de predictores estacionales de Copernicus C3S
(dataset `seasonal-monthly-single-levels`) para el proyecto IDEAM – Nimbus.

| Clave          | Sistema               | CDS `originating_centre` / `system` | Hindcast en CDS |
|----------------|-----------------------|-------------------------------------|-----------------|
| `jma`          | JMA CPS4              | `jma` / `4`                         | 1993–2020       |
| `meteo_france` | Météo-France System 9 | `meteo_france` / `9`                | 1993–2024       |
| `cmcc`         | CMCC SPS4             | `cmcc` / `4`                        | 1993–2024       |

Periodo común por defecto: **1993–2020** (configurable con `--hindcast`).
Se usa la versión más reciente de cada sistema; hindcast y forecast se piden con el
mismo `system`, así ambos vienen de la misma versión del modelo.

## 0. Configuración (`nimbus.ini`)

Los valores que el IDEAM puede querer cambiar están en `nimbus.ini`, en la carpeta del proyecto.
Se edita con el Bloc de notas (`notepad nimbus.ini`). **Prioridad: comando > nimbus.ini > valores por defecto.**

| Sección | Parámetro | Defecto | Para qué |
|---|---|---|---|
| rutas | `nmme` | `nmme` | Carpeta donde el IDEAM descarga los archivos CPT de la NOAA (se busca en subcarpetas) |
| rutas | `descargas`, `salida_cpt`, `ensambles`, `logs` | `data/raw`, `data/cpt`, … | Otro disco o carpeta de red |
| rutas | `cdsapirc` | vacío | Archivo con el token de la cuenta institucional del CDS |
| ensamble | `peso_nmme` | `0.5` | Peso de NMME en C3S+NMME (0.5 = 50/50; 0.25 = NMME como 1 de 4 modelos) |
| descarga | `sistemas`, `variables`, `hindcast` | 3 sistemas · `prec, t2m` · `1993-2020` | Qué se descarga cada mes (opcionales: `u10, v10, ssrd`) |
| temporadas | `tipo`, `incluir_mes_inicio` | `todas` · `no` | Trimestres, meses o ambos; lead 1 de C3S |
| modelos | `<sistema>_system`, `<sistema>_version` | versiones actuales | Cuando Copernicus publique una versión nueva de un modelo |

```bash
python -m nimbus_c3s config            # ver la configuración en uso y de dónde sale cada valor
python -m nimbus_c3s config --crear    # crear nimbus.ini con los valores por defecto
python -m nimbus_c3s --config otro.ini actualizar   # usar otro archivo
```

Cada ejecución de `descargar`, `convertir`, `ensamblar` y `actualizar` deja registro en `logs/nimbus_AAAA-MM.log`.

## 1. Crear la cuenta del CDS (una sola vez)

1. Entra a https://cds.climate.copernicus.eu y haz clic en **Login - Register**
   (es una cuenta ECMWF; usa el correo del proyecto).
2. Ya logueado, ve a tu perfil (https://cds.climate.copernicus.eu/profile) y copia
   el **Personal Access Token**.
3. Abre https://cds.climate.copernicus.eu/datasets/seasonal-monthly-single-levels?tab=download,
   baja hasta **Terms of use** y acepta la licencia *Licence to use Copernicus Products*.
   Sin esto la API responde con error 403.
4. Crea el archivo `~/.cdsapirc` (fuera del repositorio):

   ```
   url: https://cds.climate.copernicus.eu/api
   key: TU-TOKEN-AQUI
   ```

   También sirve un `.cdsapirc` en la raíz de esta carpeta (ignorado por git),
   o las variables de entorno `CDSAPI_URL` y `CDSAPI_KEY`.

## 2. Instalación

macOS / Linux:
```bash
cd Nimbus_IDEAM_C3S
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

Windows (PowerShell):
```powershell
cd C:\Nimbus_IDEAM_C3S
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

En Windows el `.cdsapirc` puede ir en la raíz de la carpeta del proyecto (sin extensión .txt).
Más detalle en `ESTADO_Y_TRASPASO.md`, sección 6.

## 3. Uso

```bash
# Ver qué se pediría sin descargar nada
python -m nimbus_c3s descargar --dry-run

# Forecast más reciente + hindcast 1993-2020, prec y t2m, 3 sistemas, leads 1-6
python -m nimbus_c3s descargar

# Forecast inicializado en octubre 2026, leads 1-3 (OND), solo JMA
python -m nimbus_c3s descargar --modo forecast --init-anio 2026 --init-mes 10 --leads 1-3 --sistemas jma

# Hindcast para la misma inicialización, otro periodo
python -m nimbus_c3s descargar --modo hindcast --init-mes 10 --hindcast 1993-2016
```

Opciones principales (`--help` para todas):

| Opción | Defecto | Descripción |
|---|---|---|
| `--sistemas` | los 3 | `jma meteo_france cmcc` |
| `--variables` | `prec t2m` | también `u10 v10 ssrd` (extensibles) |
| `--modo` | `ambos` | `hindcast`, `forecast`, `ambos` |
| `--init-anio/--init-mes` | último publicado (día 13) | inicialización |
| `--leads` | `1-6` | meses de anticipación |
| `--hindcast` | `1993-2020` | periodo retrospectivo |
| `--producto` | `monthly_mean` | todos los miembros; o `ensemble_mean` |
| `--formato` | `netcdf` | también `grib`. Si el CDS entrega un .zip, se extrae solo |
| `--bloque-anios` | `0` | 0 = todo el hindcast en un solo archivo por sistema y variable |
| `--area N W S E` | global | recorte opcional |
| `--salida` | `data/raw` | carpeta destino |

Los archivos quedan en `data/raw/<sistema>/<hindcast|forecast>/` y cada ejecución
agrega un registro a `data/raw/manifiesto_descargas.jsonl`. Si un archivo ya existe
se omite (usa `--sobrescribir` para forzar). Las descargas se escriben como `.part`
y se renombran sólo al completarse.

## 4. Conversión a CPT (Sprint 2)

Toma las descargas NetCDF y genera los archivos que se cargan manualmente en CPT,
con el mismo formato de los predictores NMME del IDEAM:

| Archivo | Contenido |
|---|---|
| `PtorX_<sis>_<var>_hcst_<Mes>ic_<temporada>_1993-2020.txt` | Hindcast: un bloque por año |
| `PtorZ_<sis>_<var>_fcst_<Mes>ic_<temporada>_2026-2026.txt` | Forecast: un bloque |

```bash
# Inicio septiembre, temporada octubre-diciembre (como la referencia NMME)
python -m nimbus_c3s convertir --init-anio 2026 --init-mes 9 --temporada 10-12

# Mensual: solo noviembre
python -m nimbus_c3s convertir --init-anio 2026 --init-mes 9 --temporada 11

# Temporada que cruza el año (nov-ene)
python -m nimbus_c3s convertir --init-mes 10 --temporada 11-1
```

La temporada se da en meses objetivo; el programa calcula los leads
(en C3S el lead 1 es el propio mes de inicio: init sep → oct = lead 2).
La descarga debe incluir esos leads (`descargar --init-mes 9 --leads 2-4`).

Proceso por archivo: promedio de todos los miembros → promedio de los meses de la
temporada → unidades (precipitación en mm/día, temperatura en °C) → interpolación
bilineal a la rejilla del IDEAM (1°, 181×360, lat 90→−90, lon 0→359) → texto CPT v10.
Con `--rejilla nativa` se deja la rejilla del modelo.

Los archivos quedan en `data/cpt/<sistema>/`.

### Validar antes de subir a CPT

```bash
python -m nimbus_c3s validar data/cpt/jma/*.txt --referencia referencia/PtorX_nmme_precip_hcst_Sepic_10-12_1991-2020.txt
```

Revisa cabeceras, rejilla, número de bloques, rango de valores y que la rejilla y la
temporada coincidan con el archivo de referencia del IDEAM.

## 5. Ensambles (Sprint 3)

```bash
# Ensamble de los 3 modelos C3S y, si hay archivos NMME en nmme/, ensamble C3S + NMME
python -m nimbus_c3s ensamblar --init-anio 2026 --init-mes 9 --temporada 10-12 --nmme nmme
```

| Archivo | Contenido |
|---|---|
| `PtorX_c3s_<var>_hcst_…` / `PtorZ_c3s_<var>_fcst_…` | Promedio simple JMA + Météo-France + CMCC |
| `PtorX_c3s-nmme_<var>_hcst_…` / `PtorZ_c3s-nmme_<var>_fcst_…` | C3S + NMME |

- C3S+NMME = (1 − p)·C3S + p·NMME, con p = `peso_nmme` (nimbus.ini) o `--peso-nmme`. Por defecto **0.5** (pedido por el IDEAM: NMME ya es un ensamble independiente).
- `--peso-nmme 0.25` (o el atajo `--modo modelos`) equivale a NMME como un modelo más → (JMA + MF + CMCC + NMME) / 4.
- Los archivos NMME pueden tener el **nombre oficial de la NOAA** (`nmme_precip_fcst_Novic_12-2_2026-2027.txt`,
  `nmme_tmp2m_hcst_…`) o el del IDEAM (`PtorX_nmme_…`). Se buscan en `nmme/` **y sus subcarpetas**, así que se puede
  copiar tal cual la estructura de https://ftp.cpc.ncep.noaa.gov/International/nmme/
  (`seasonal_nmme_forecast_in_cpt_format/`, `monthly_nmme_hindcast_in_cpt_format/`, etc.).
- Solo se ensamblan los meses que coinciden: mismo mes de inicio y misma temporada objetivo (`cpt:T`).
  Si falta el NMME de una temporada, se generan igual los modelos y el ensamble C3S, y el aviso dice el nombre y la carpeta esperados.
- Solo se usan los años que tienen todas las fuentes (1993–2020); los de NMME de 1991–1992 se descartan.
- Los archivos NMME del IDEAM se dejan en la carpeta `nmme/` con su nombre original
  (`PtorX_nmme_precip_hcst_Sepic_10-12_….txt`). Si no hay NMME para una variable, solo se hace el ensamble C3S.
- Quedan en `data/cpt/ensambles/`.

## 6. Ciclo mensual (servidor)

Un solo comando hace todo el mes: descarga (3 sistemas, precipitación y temperatura, leads 1–6), convierte
las temporadas y arma los ensambles.

```bash
python -m nimbus_c3s actualizar                                   # último pronóstico publicado, prec y t2m
python -m nimbus_c3s actualizar --variables prec t2m u10 v10 ssrd # con viento y radiación (más lento)
python -m nimbus_c3s actualizar --sin-descarga --peso-nmme 0.3      # otro peso para NMME
python -m nimbus_c3s actualizar --sin-descarga                    # solo reconvertir lo ya descargado
python -m nimbus_c3s actualizar --revisar                         # solo revisar qué está listo y qué falta
```

`--revisar` no descarga ni convierte: muestra una tabla por variable y temporada (descarga C3S, archivos CPT por
modelo, ensamble C3S, NMME y ensamble C3S+NMME) y al final el comando o los archivos NMME que faltan. Termina con
código 0 si todo está listo y 1 si falta algo, así una tarea programada puede detectarlo.

**Convención de meses (acordada con el IDEAM).** NMME llama mes 1 al mes *siguiente* a la emisión; C3S llama
lead 1 al *propio* mes de emisión. Por defecto la herramienta sigue la convención del IDEAM: las temporadas
empiezan el mes siguiente a la emisión. Con los 6 leads de C3S eso da **3 trimestres móviles** (leads 2-4, 3-5, 4-6)
y **5 meses** (leads 2 a 6), que son los que coinciden con NMME. Ejemplo, emisión diciembre: JFM, FMA, MAM y
enero a mayo (NMME llega hasta junio y su cuarto trimestre, AMJ, no tiene par en C3S).
`--incluir-mes-inicio` agrega las temporadas que arrancan en el mes de emisión (solo C3S).
`--temporadas`: `trimestres`, `meses` o `todas` (defecto).

**Cuándo correrlo.** NMME se publica alrededor del día 8 y C3S el día 13. Para que el ensamble use el mismo mes de
inicio en ambas fuentes, el ciclo debe correr **después del día 13**.

Programación en un servidor Linux (día 14 de cada mes, 7:40 a. m.):

```
40 7 14 * * cd /ruta/Nimbus_IDEAM_C3S && .venv/bin/python -m nimbus_c3s actualizar >> logs/mensual.log 2>&1
```

Requisitos del servidor: Python 3.10+, salida a internet hacia `cds.climate.copernicus.eu`,
el archivo `.cdsapirc` con la cuenta del CDS y unos 5 GB libres por mes procesado.

## Notas

- Rejillas nativas: JMA 1,25°, Météo-France y CMCC 1° centrada (±89,5°). Todas se llevan a la rejilla del IDEAM.
- Miembros: JMA 10 (hindcast) / 155 (forecast), Météo-France 31 / 51.
- El número de miembros difiere entre hindcast y forecast, y entre sistemas.
