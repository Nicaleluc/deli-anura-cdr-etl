# sql/

DDL del esquema `anura` y de las vistas `reporte.*`. Idempotente
(`IF OBJECT_ID ... IS NULL`, `CREATE OR ALTER`). Estado verificado contra Azure SQL
el 2026-12-30. Orden de ejecución:

1. `001_esquema_anura.sql`: `anura.fn_TelNorm` y las tablas `Llamada`,
   `LlamadaCrudo`, `Conversacion`, `ConversacionTurno`, `Voz`, `ConversacionVoz`
   y `RachaPerdida`.
2. `002_vistas_reporte.sql`: `reporte.PorcentajeContacto`,
   `reporte.ConversacionLlamada`, `reporte.LlamadaPerdida`,
   `reporte.PerdidaRacha` y `reporte.PerdidaRespuesta`.
3. `003_llamada_voz.sql`: `anura.LlamadaVoz` (tecnico identificado por voz
   ONNX/ECAPA sin transcripcion; una fila por llamada/`IdAnura`).
4. `004_vista_llamada_voz.sql`: `reporte.LlamadaVoz` (la vista de consumo de
   `anura.LlamadaVoz` + nombre del tecnico + datos de la llamada; el filtro de
   fecha lo pone el consumidor; ordenada por `FechaHora DESC, Id DESC` con
   `OFFSET 0 ROWS`).

Requisito: `anura.Voz` referencia a `contacto.Contacto`, que tiene que existir antes.

`anura.LlamadaContacto`, `anura.LlamadaEmpresa` y las vistas `reporte.Ticket*` no
las usa este ETL y se crean fuera de este repo.
