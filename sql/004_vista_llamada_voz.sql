-- =============================================================================
-- 004_vista_llamada_voz.sql
-- Vista reporte.LlamadaVoz: llamadas con el tecnico identificado por voz
-- (ONNX ECAPA, sin transcripcion). Una fila por fila de anura.LlamadaVoz.
-- Determinista: el filtro "hoy" lo pone el consumidor.
-- Ordenada por FechaHora DESC, Id DESC (ORDER BY con OFFSET 0 ROWS porque
-- SQL Server no admite ORDER BY en una vista sin TOP/OFFSET).
-- Requiere 001_esquema_anura.sql y 003_llamada_voz.sql. Idempotente.
-- =============================================================================

SET NOCOUNT ON;
GO

IF SCHEMA_ID('reporte') IS NULL
    EXEC('CREATE SCHEMA reporte');
GO

CREATE OR ALTER VIEW reporte.LlamadaVoz AS
SELECT
    lv.Id,
    lv.IdAnura,
    lv.LlamadaId,
    lv.FechaHora,
    CAST(lv.FechaHora AS DATE)          AS Dia,
    DATEPART(HOUR, lv.FechaHora)        AS Hora,
    lv.NumeroOrigen,
    lv.DuracionSegundos,
    lv.CanalTecnico,
    lv.VozId,
    COALESCE(v.Nombre, 'desconocido')   AS Tecnico,
    CAST(CASE WHEN lv.VozId IS NULL THEN 0 ELSE 1 END AS BIT) AS EsIdentificado,
    lv.Distancia,
    lv.NivelConfianza,
    lv.CandidatoTecnico,
    lv.CandidatoDistancia,
    lv.ModeloVersion,
    lv.ProcesadoEn,
    l.Direccion,
    l.Origen                            AS Cliente,
    l.CuentaAtendio,
    l.TerminalAtendio
FROM anura.LlamadaVoz lv
LEFT JOIN anura.Voz v      ON v.Id = lv.VozId
LEFT JOIN anura.Llamada l  ON l.Id = lv.LlamadaId
ORDER BY lv.FechaHora DESC, lv.Id DESC
OFFSET 0 ROWS;
GO
