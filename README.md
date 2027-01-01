# deli-anura-cdr-etl — CDRs Anura → Azure SQL

[![tests](https://github.com/Nicaleluc/deli-anura-cdr-etl/actions/workflows/tests.yml/badge.svg)](https://github.com/Nicaleluc/deli-anura-cdr-etl/actions/workflows/tests.yml)

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
![Python](https://img.shields.io/badge/python-3.12%2B-blue)

Importación **incremental** de Call Detail Records (CDRs) desde la API GCAPI de
Anura hacia SQL Server / Azure SQL (`anura.Llamada`). Cada ejecución trae solo
las llamadas nuevas desde la última importación y las vuelca normalizadas, con
el JSON original de cada fila en `anura.LlamadaCrudo`. Corre como **CLI** o como **Azure Function** (timer).
Incluye además el pipeline de **voice-ID** (whisper + ECAPA, con revisión humana).

---

## Índice

- [Qué hace](#qué-hace)
- [Cómo funciona](#cómo-funciona)
- [Requisitos](#requisitos)
- [Instalación y uso (local)](#instalación-y-uso-local)
- [Configuración (`.env`)](#configuración-env)
- [Esquema SQL](#esquema-sql)
- [Voz: voice-ID y transcripción](#voz-voice-id-y-transcripción)
- [Contactos](#contactos)
- [Azure Function (timer)](#azure-function-timer)
- [Estructura](#estructura)
- [Seguridad](#seguridad)
- [Solución de problemas](#solución-de-problemas)
- [Licencia](#licencia)

---

## Qué hace

1. Se autentica contra Anura (OAuth2 Keycloak → token GCAPI).
2. Descarga el CSV de CDRs (`ExportCdrs`) con ventana incremental.
3. Normaliza columnas, deduce `FechaHora`, deduplica y hace `APPEND` a
   `[anura].[Llamada]` (las tablas se crean antes con los scripts de `sql/`).
4. El reporting sale de las vistas del esquema `reporte` (`reporte.LlamadaPerdida`,
   `reporte.PerdidaRacha`, ...).
5. **Voz** (opcional): descarga la grabación, la transcribe, diariza hablantes y
   atribuye el técnico por voz; lo dudoso queda en cola para revisión humana.

## Cómo funciona

```
MAX(FechaHora) en anura.Llamada + 1ms  →  ahora
        │                                │
        ▼                                ▼
  GET GCAPI/Download/ExportCdrs (CSV)
        │
        ▼
  pandas: normalizar columnas → FechaHora → dedup
        │
        ▼
  to_sql(APPEND) → anura.Llamada + anura.LlamadaCrudo
```

* **Auth** (`etl/conn/anura_client.py`): `POST openid-connect/token` con
  `Basic CLIENT_ID:PASSWORD` → `access_token`; luego
  `AdminService.getDownloadToken` → token de descarga. Timeout 60 s y 3
  reintentos con backoff exponencial (`2^intento`).
* **Ventana incremental** (`etl/dominios/anura/importar.py`): si la tabla está
  vacía arranca en `2026-01-01`; si no, desde `MAX(FechaHora) + 1 milisegundo`.
* **Idempotencia**: filtro `FechaHora > ultima_fecha` + dedup por `FechaHora`
  (milisegundo). Re-correr es seguro.
* **Columnas fijas**: solo se cargan las columnas mapeadas en `importar.py`. No crea
  columnas al vuelo: las demás quedan en el crudo.
* **Crudo**: `anura.LlamadaCrudo` guarda el JSON original de cada fila.

## Requisitos

* Python **≥ 3.12**
* **ODBC Driver 18 for SQL Server**
* SQL Server / Azure SQL con permiso de escritura en el esquema `anura`
* Credenciales Anura (`CLIENT_ID` / `CLIENT_PASSWORD`)

## Instalación y uso (local)

```bash
pip install -e .
copy .env.template .env   # completar las 6 variables (nunca commitear .env)
py -u -m cli.importar_anura
```

Salida esperada: tablero con `LLAMADAS AGREGADAS` y `ERRORES: 0`.

Para producción podés usar la **Azure Function** (ver abajo) o programarlo
(Task Scheduler / cron) cada 15–60 min; cada corrida posterior es incremental
y liviana.

## Configuración (`.env`)

| Variable | Uso |
|---|---|
| `CLIENT_ID` / `CLIENT_PASSWORD` | OAuth Keycloak → GCAPI Anura |
| `SQL_SERVER` / `SQL_DATABASE` | Destino (tabla `anura.Llamada`) |
| `SQL_USERNAME` / `SQL_PASSWORD` | Auth SQL Server |
| `VOZ_*` (opcional) | Rutas, modelo y umbrales del pipeline de voz; defaults en `config/settings.py` |

Si falta alguna de las 6 credenciales, el proceso **aborta con mensaje claro**
(fail-fast) en vez de fallar más tarde con un 401 o un error de conexión. Las
variables opcionales nunca rompen el ETL de CDRs.

## Vocabulario propio (opcional)

Las siglas y los roles propios de cada negocio se cargan de
`config/rubro.local.json` (no se versiona). Copiá `config/rubro.example.json`
con ese nombre y completalo. Sin el archivo se usan solo los genéricos.

## Esquema SQL

DDL en [`sql/`](sql/README.md): `001_esquema_anura.sql` (tablas y `fn_TelNorm`)
`002_vistas_reporte.sql` (vistas `reporte.*`), `003_llamada_voz.sql` y
`004_vista_llamada_voz.sql` (técnico por voz). Tablas que usa el
ETL: `anura.LlamadaVoz`, `anura.Llamada`, `anura.LlamadaCrudo`, `anura.Conversacion`,
`anura.ConversacionTurno`, `anura.ConversacionVoz`, `anura.Voz`,
`anura.RachaPerdida`. El ETL no crea ni modifica columnas.

## Voz: voice-ID y transcripción

```bash
py -u -m cli.atribuir_voz --semilla --desde 2026-09-28 --hasta 2026-09-28 --limite 20
```

Por llamada con grabación (IN + MULTIDIAL/DIAL + `wasRecorded`; más fallback a
la pierna OUT si la IN no se expone en la API, con guard anti-duplicados por
Fecha/Duración): descarga el `.ogg` a `<VOZ_AUDIO_ROOT>/YYYY-MM-DD/` (default:
`audios/` del pack en el repo hermano `deli-support-docs`), transcribe con
faster-whisper (calidad OK/DUDOSA/MALA por llamada), diariza en hablantes,
matchea el lado técnico contra `anura.Voz` (umbral por persona) y vuelca
`anura.Conversacion` + turnos + `anura.ConversacionVoz`. Sin match no inventa nombre:
queda `desconocido`/`BAJA` para revisión. `--semilla` carga las plantillas desde
`voiceprints.json` del pack. Idempotente por `CdrId` (re-correr es seguro).
Corre como batch nocturno, no en el timer horario; `--workers 2-4` paraleliza
el backfill (default 1 = secuencial). `--cdr-id` procesa CDRs puntuales.
`decode_audio` resamplea a 16 k (hay CDRs en 8 kHz) y las grabaciones traen una
pierna por canal (ver `docs/canales-estereo.md`).

```bash
py -u -m cli.atribuir_voz --semilla --desde 2026-09-28 --hasta 2026-09-28 --limite 20 --workers 2
py -u -m cli.atribuir_voz --cdr-id 1234567890
py -u -m cli.atribuir_voz --bautizar          # dry-run: bautiza clientes (nunca tecnicos)
py -u -m cli.atribuir_voz --fusionar          # fusiona candidatos que eran cliente
py -u -m cli.chequear_completitud --dias 7 --voz   # cobertura API vs CSV + faltantes
```

Normalizar voces: vista de cola de voces (cola con sugerencia ESCUCHAR/BAUTIZAR/REVISAR),
`enrolar.bautizar_clientes` (nombre dicho + teléfono con historia + voz coincidente),
`--nombrar-id ID --nombre "..."` (técnicos, solo oído humano), `--fusionar`.
El pack de clips/voiceprints/escucha vive fuera de este repo (`deli-support-docs`).

El roster de técnicos (nombres y umbrales calibrados) es **dato personal y no se
versiona**: se carga de `config/roster.json` (ignorado por git); sin ese archivo
el pipeline funciona pero no bloquea bautismos por nombre de técnico. Copiar
`config/roster.example.json` como plantilla.

## Voz sin transcripción (ONNX)

Para saber **qué técnico habló** sin transcribir la llamada:

```bash
py -u -m cli.identificar_llamadas --desde 2026-12-30 --hasta 2026-12-31 --limite 25
py -u -m cli.identificar_llamadas --cdr-id 1234567890 --aplicar
```

- `etl/dominios/voz/onnx_ecapa.py`: FBank en numpy (idéntico al de speechbrain)
  + ECAPA ONNX (`onnxruntime`, sin `torch`); `decode_estereo` con PyAV a 16 kHz;
  tramos puros por canal; centroide L/R; reglas ALTA ≤ 0,45, rechazo > 0,40,
  candidato ≤ 0,60, margen L/R ≥ 0,10.
- `etl/dominios/voz/identificar.py`: recorre las llamadas grabadas de la API de
  Anura (`conversaciones_grabadas`), idempotente por `IdAnura`, y escribe
  `anura.LlamadaVoz` (DDL en `sql/003_llamada_voz.sql`).
- Modelo: `ecapa_emb.onnx` (exportado con `tools/exportar_ecapa_onnx.py` desde
  el mismo `spkrec-ecapa-voxceleb`; reproduce los vectores de speechbrain con
  diferencia ~1e-7). Ruta por `--modelo`, `VOZ_ONNX_MODEL` o
  `etl/dominios/voz/ecapa_emb.onnx`.
- Corre como timer `anura_voz_cada_30min` (cada 30 min, hasta 25
  llamadas de los últimos 2 días). Sin `--aplicar` es dry-run.
- Filtros: un canal con menos de 5 s de habla útil no se usa para atribuir
  (`VOZ_MIN_SEG_CANAL`); si el canal matchea una voz de sistema (`Operadora`,
  `Buzon Claro`) queda `RECHAZO` (buzón, no técnico).
- `--reprocesar --desde X --hasta Y [--aplicar]`: re-evalúa las filas existentes
  con `VozId NULL` (por ejemplo después de reforzar plantillas), sin tocar las
  ya atribuidas.
- El camino con transcripción (`cli.atribuir_voz` + `anura.Conversacion*`) sigue
  igual; `anura.LlamadaVoz` es el camino rápido sin texto.

## Contactos

`cli.contactos` arma contactos a partir del origen de cada llamada. Sin
`--aplicar` solo muestra lo que haría.

```bash
py -u -m cli.contactos                        # dry-run, últimos 30 días
py -u -m cli.contactos --desde 2026-09-22 --aplicar
py -u -m cli.contactos --buscar 1100001111    # diagnóstico de un teléfono
```

Este comando y el pipeline de voz usan además `contacto.Contacto`,
`contacto.Telefono` y `contacto.ContactoDetectado`, que este repo no crea.
`cli.contactos` también lee `arca.Padron`
([deli-arca-padron-etl](https://github.com/Nicaleluc/deli-arca-padron-etl)). La
importación de CDRs y el timer no necesitan ninguna de estas tablas.

## Azure Function (timer)

El repo también corre como **Azure Function** (Python v2, dos timers).
No usa `.env` en Azure: las credenciales se cargan como **Application settings**.

| Archivo | Rol |
|---|---|
| `function_app.py` | Timer `0 0 * * * *` (cada hora, minuto 0) → llama a `etl.dominios.anura.importar.main`. Toma un lock de SQL: si la corrida anterior sigue viva, se omite. Segundo timer `0 */30 * * * *` → técnico por voz (25 llamadas por corrida; necesita `ecapa_emb.onnx`). |
| `host.json` | Configuración del runtime (bundle de extensiones v4). |
| `requirements.txt` | Dependencias del deployment. |
| `.funcignore` | Excluye del deploy `.env`, tests, `__pycache__`, etc. |

No desplegar junto con otra Function App que ya importe estos CDRs: se
duplicaría la carga.

### Requisitos en Azure

1. **Function App** Python (runtime 3.12) — Linux o Windows.
2. **ODBC Driver 18 for SQL Server** en el host (necesario para `pyodbc`).
3. **Application settings** con: `CLIENT_ID`, `CLIENT_PASSWORD`,
   `SQL_SERVER`, `SQL_DATABASE`, `SQL_USERNAME`, `SQL_PASSWORD`.

### Deploy

```bash
func azure functionapp publish <FUNCION_APP>
```

### Verificación

* Log en vivo: `func azure functionapp logstream <FUNCION_APP>`.
* El log de la invocación debe terminar con
  `importar_anura_timer: fin OK`.
* Chequear en la base: `SELECT MAX(FechaHora) FROM anura.Llamada;` (debe avanzar).

## Estructura

```
function_app.py                 # Azure Function: ETL horario y voz cada 30 min
host.json                       # config del runtime de Functions
requirements.txt                # dependencias del deployment
.funcignore                     # qué NO se sube al deploy
cli/importar_anura.py           # entrypoint: python -m cli.importar_anura
cli/contactos.py                # contactos desde el origen de las llamadas
cli/atribuir_voz.py             # entrypoint voz: python -m cli.atribuir_voz --semilla ...
cli/chequear_completitud.py     # cobertura API vs CSV por día (--voz)
cli/chequear_plantillas.py      # higiene de plantillas (débiles/colisiones)
cli/menu.py                     # menú interactivo del pipeline de voz (menu.bat)
cli/identificar_llamadas.py     # técnico por voz sin transcribir (ONNX)
config/settings.py              # lee .env (local) o Application settings (Azure)
config/roster.example.json      # plantilla del roster local (el real NO se versiona)
config/rubro.example.json       # vocabulario propio (copiar a rubro.local.json)
config/rubro.py                 # lee rubro.local.json si existe
docs/canales-estereo.md         # hallazgo de una pierna por canal L/R
etl/conn/anura_client.py        # OAuth + descarga CSV (timeout/retry)
etl/conn/db.py                  # engine SQLAlchemy/pyodbc
etl/dominios/anura/importar.py  # ETL pandas -> anura.Llamada
etl/dominios/voz/audio.py       # descarga de grabaciones (getCdrs -> getRecordingURL -> .ogg)
etl/dominios/voz/modelos.py     # whisper + ECAPA (carga diferida), diarización, matching
etl/dominios/voz/conversaciones.py  # pipeline voz -> anura.Conversacion (+ seed de plantillas)
etl/dominios/voz/roster.py      # carga el roster local (umbrales + excluidos)
etl/dominios/voz/onnx_ecapa.py  # FBank numpy + ECAPA ONNX
etl/dominios/voz/identificar.py # llamadas grabadas -> anura.LlamadaVoz
tools/exportar_ecapa_onnx.py    # exporta el modelo ONNX
etl/dominios/tickets/stats.py   # panel de progreso
sql/001_esquema_anura.sql        # DDL idempotente: fn_TelNorm + tablas
sql/002_vistas_reporte.sql       # vistas reporte.*
sql/003_llamada_voz.sql          # anura.LlamadaVoz
sql/004_vista_llamada_voz.sql    # reporte.LlamadaVoz
```

## Seguridad

* `.env` está en `.gitignore` y **nunca** se commitea (ver `.env.template`).
* Datos personales fuera del repo: `config/roster.json` (nombres/umbrales del
  roster), `voiceprints.json` (plantillas) y `audios/` (grabaciones).
* Las vistas exponen teléfonos/nombres: restringir `GRANT SELECT` en la DB y
  usar una cuenta SQL de mínimos privilegios.
* Se recomienda activar *Secret scanning + Push protection* en GitHub.

## Solución de problemas

| Síntoma | Causa / solución |
|---|---|
| `Faltan variables en .env ...` | Completar `.env` local o los *Application settings* en Azure. |
| `401` de Anura | `CLIENT_ID` / `CLIENT_PASSWORD` incorrectos o vencidos. |
| `Can't open lib 'ODBC Driver 18 for SQL Server'` | Falta el ODBC Driver 18 en el host. |
| Duplicados | No debería: el ETL filtra `FechaHora > ultima_fecha` y dedup por `FechaHora`. Si pasa, revisar la ventana y el tipo de `FechaHora`. |
| Cortes de red / timeouts | Los reintentos con backoff ya cubren transitorios; re-correr es seguro (idempotente). |

## Licencia

MIT — ver [`LICENSE`](LICENSE). Uso libre con atribución (conservar aviso de
copyright).
