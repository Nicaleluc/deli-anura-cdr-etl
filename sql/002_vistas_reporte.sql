-- =============================================================================
-- 002_vistas_reporte.sql
-- Vistas del esquema `reporte` sobre las llamadas de Anura (llamadas,
-- conversaciones sin PII, llamadas perdidas y rachas). Idempotente.
-- Requiere 001_esquema_anura.sql.
-- =============================================================================

SET NOCOUNT ON;
GO

IF SCHEMA_ID('reporte') IS NULL
    EXEC('CREATE SCHEMA reporte');
GO

-- ===== reporte.PorcentajeContacto =====
GO
CREATE OR ALTER VIEW reporte.PorcentajeContacto AS
SELECT
    CAST(FechaHora AS DATE) AS Fecha,
    CAST(
        (
            SUM(
                CASE
                    WHEN Origen NOT LIKE 'Argentina%'
                    THEN 1
                    ELSE 0
                END
            ) * 100.0
        ) / COUNT(*)
    AS DECIMAL(10,2)) AS PorcentajeConContacto
FROM anura.Llamada
WHERE Direccion = 'IN'
  AND Estado = 'ANSWER'
  AND CuentaAtendio IS NOT NULL
  AND NumeroDestino IN (
        '200','201','202','203',
        '898','899','900','901','902','903',
        '904','905','906','907','908','909'
  )
GROUP BY CAST(FechaHora AS DATE);
GO

-- ===== reporte.ConversacionLlamada =====
GO
CREATE OR ALTER VIEW reporte.ConversacionLlamada AS
SELECT
    c.Id, c.IdAnura AS CdrId, c.FechaHora AS Fecha,
    CAST(c.FechaHora AS DATE) AS Dia,
    CONVERT(VARCHAR(10), CAST(c.FechaHora AS DATE), 120) AS DiaTxt,
    CAST(DATEADD(DAY, - (((DATEDIFF(DAY, '18991231', c.FechaHora) % 7) + 1 + 5) % 7),
        CAST(c.FechaHora AS DATE)) AS DATE) AS Semana,
    CONVERT(VARCHAR(10), CAST(DATEADD(DAY, - (((DATEDIFF(DAY, '18991231', c.FechaHora) % 7) + 1 + 5) % 7),
        CAST(c.FechaHora AS DATE)) AS DATE), 120) AS SemanaTxt,
    DATEPART(HOUR, c.FechaHora) AS Hora,
    FORMAT(c.FechaHora, 'HH:mm') AS HoraTxt,
    (DATEDIFF(DAY, '18991231', c.FechaHora) % 7) + 1 AS DiaSemana,
    CASE (DATEDIFF(DAY, '18991231', c.FechaHora) % 7) + 1
        WHEN 1 THEN 'Domingo' WHEN 2 THEN 'Lunes'   WHEN 3 THEN 'Martes'
        WHEN 4 THEN 'Miercoles' WHEN 5 THEN 'Jueves' WHEN 6 THEN 'Viernes'
        ELSE 'Sabado' END AS DiaSemanaTxt,
    CASE
        WHEN ((DATEDIFF(DAY, '18991231', c.FechaHora) % 7) + 1) = 7
             AND DATEPART(HOUR, c.FechaHora) >= 18 THEN 'Guardia'
        WHEN ((DATEDIFF(DAY, '18991231', c.FechaHora) % 7) + 1) = 1 THEN 'Guardia'
        WHEN ((DATEDIFF(DAY, '18991231', c.FechaHora) % 7) + 1) = 2
             AND DATEPART(HOUR, c.FechaHora) < 7 THEN 'Guardia'
        WHEN ((DATEDIFF(DAY, '18991231', c.FechaHora) % 7) + 1) BETWEEN 2 AND 7
             AND (DATEPART(HOUR, c.FechaHora) >= 21 OR DATEPART(HOUR, c.FechaHora) < 7) THEN 'Guardia'
        WHEN ((DATEDIFF(DAY, '18991231', c.FechaHora) % 7) + 1) BETWEEN 2 AND 7
             AND DATEPART(HOUR, c.FechaHora) >= 18 AND DATEPART(HOUR, c.FechaHora) < 21 THEN 'Vespertino'
        WHEN ((DATEDIFF(DAY, '18991231', c.FechaHora) % 7) + 1) = 7
             AND DATEPART(HOUR, c.FechaHora) >= 7 AND DATEPART(HOUR, c.FechaHora) < 18 THEN 'Sabado'
        WHEN ((DATEDIFF(DAY, '18991231', c.FechaHora) % 7) + 1) BETWEEN 2 AND 7
             AND DATEPART(HOUR, c.FechaHora) >= 7 AND DATEPART(HOUR, c.FechaHora) < 18 THEN 'Laboral'
        ELSE 'Otro'
    END AS Turno,
    l.NumeroOrigen AS Telefono,
    l.Origen AS Cliente,
    COALESCE(v.Nombre, 'desconocido') AS Tecnico,
    r.NivelConfianza AS Confianza,
    r.Distancia,
    c.DuracionSegundos AS DuracionSeg,
    c.EsBuzon AS EsBuzon,
    r.CantidadTurnos AS TurnosTec,
    r.DuracionSegundos AS SegTec,
    cli.CantidadTurnos AS TurnosCli,
    cli.DuracionSegundos AS SegCli,
    c.CalidadTranscripcion AS CalidadTransc,
    c.CanalTecnico, c.CandidatoTecnico, c.CandidatoDistancia AS CandidatoDist,
    l.CuentaAtendio AS Cuenta,
    l.TerminalAtendio AS Terminal,
    l.Direccion, l.Estado, l.UltimaAccion AS UltimaAccion,
    l.DuracionTotal AS DuracionLlamada,
    l.TiempoEspera AS Espera,
    CAST(NULL AS NVARCHAR(60)) AS Categoria, CAST(NULL AS NVARCHAR(60)) AS Subcategoria, CAST(NULL AS NVARCHAR(60)) AS Motivo
FROM anura.Conversacion c
LEFT JOIN anura.Llamada l ON l.Id = c.LlamadaId
LEFT JOIN anura.ConversacionVoz r ON r.ConversacionId = c.Id AND r.EsPrincipal = 1
LEFT JOIN anura.Voz v ON v.Id = r.VozId
 AND (v.EsTecnico = 1 OR v.Nombre = 'Sin identificar')
OUTER APPLY (
    SELECT SUM(CASE WHEN x.Rol = 'CLIENTE' THEN x.CantidadTurnos ELSE 0 END) AS CantidadTurnos,
           SUM(CASE WHEN x.Rol = 'CLIENTE' THEN x.DuracionSegundos ELSE 0 END) AS DuracionSegundos
    FROM anura.ConversacionVoz x
    WHERE x.ConversacionId = c.Id
) cli
;
GO

-- ===== reporte.LlamadaPerdida =====
GO
CREATE OR ALTER VIEW reporte.LlamadaPerdida AS
SELECT
    p.Id,
    p.FechaHora AS Fecha,
    CAST(p.FechaHora AS DATE)                            AS Dia,
    DATEPART(HOUR, p.FechaHora)                          AS Hora,
    FORMAT(p.FechaHora, 'HH:mm')                         AS HoraTxt,
    (DATEDIFF(DAY, '18991231', p.FechaHora) % 7) + 1     AS DiaSemana,
    CASE (DATEDIFF(DAY, '18991231', p.FechaHora) % 7) + 1
        WHEN 1 THEN 'Domingo' WHEN 2 THEN 'Lunes'   WHEN 3 THEN 'Martes'
        WHEN 4 THEN 'Miercoles' WHEN 5 THEN 'Jueves' WHEN 6 THEN 'Viernes'
        ELSE 'Sabado' END                              AS DiaSemanaTxt,
    CASE
        WHEN ((DATEDIFF(DAY, '18991231', p.FechaHora) % 7) + 1) = 7
             AND DATEPART(HOUR, p.FechaHora) >= 18 THEN 'Guardia'
        WHEN ((DATEDIFF(DAY, '18991231', p.FechaHora) % 7) + 1) = 1 THEN 'Guardia'
        WHEN ((DATEDIFF(DAY, '18991231', p.FechaHora) % 7) + 1) = 2
             AND DATEPART(HOUR, p.FechaHora) < 7 THEN 'Guardia'
        WHEN ((DATEDIFF(DAY, '18991231', p.FechaHora) % 7) + 1) BETWEEN 2 AND 7
             AND (DATEPART(HOUR, p.FechaHora) >= 21
                  OR DATEPART(HOUR, p.FechaHora) < 7) THEN 'Guardia'
        WHEN ((DATEDIFF(DAY, '18991231', p.FechaHora) % 7) + 1) BETWEEN 2 AND 7
             AND DATEPART(HOUR, p.FechaHora) >= 18
             AND DATEPART(HOUR, p.FechaHora) < 21 THEN 'Vespertino'
        WHEN ((DATEDIFF(DAY, '18991231', p.FechaHora) % 7) + 1) = 7
             AND DATEPART(HOUR, p.FechaHora) >= 7
             AND DATEPART(HOUR, p.FechaHora) < 18 THEN 'Sabado'
        WHEN ((DATEDIFF(DAY, '18991231', p.FechaHora) % 7) + 1) BETWEEN 2 AND 7
             AND DATEPART(HOUR, p.FechaHora) >= 7
             AND DATEPART(HOUR, p.FechaHora) < 18 THEN 'Laboral'
        ELSE 'Otro'
    END                                                AS Turno,
    RIGHT('00' + CAST(p.DuracionTotal / 3600 AS VARCHAR), 2)
    + ':' + RIGHT('00' + CAST((p.DuracionTotal % 3600) / 60 AS VARCHAR), 2)
    + ':' + RIGHT('00' + CAST(p.DuracionTotal % 60 AS VARCHAR), 2) AS Duracion,
    p.NumeroOrigen        AS Telefono,
    p.Origen              AS Cliente,
    p.NumeroDestinoLimpio AS NumeroDestino,
    CASE
        WHEN p.Destino = 'Mensaje Grabado'
          OR p.UltimaAccion IN ('VOICEMAIL', 'PLAYBACK')
            THEN 'PERDIDA - DEJO MENSAJE'
        WHEN p.UltimaAccion = 'MISSED_CALL'
            THEN 'PERDIDA - SIN MENSAJE'
        ELSE 'PERDIDA'
    END                 AS Resultado,
    CASE
        WHEN p.Destino = 'Mensaje Grabado'
          OR p.UltimaAccion IN ('VOICEMAIL', 'PLAYBACK')
            THEN 'SI'
        ELSE 'NO'
    END                 AS DejoMensaje,
    p.Estado              AS Estado,
    p.UltimaAccion        AS UltimaAccion,
    p.DuracionConversacion AS DuracionConversacion,
    CASE WHEN dev.FechaHora IS NULL THEN 'NO' ELSE 'SI' END AS Devuelta,
    dev.FechaHora       AS FechaDevuelta,
    CASE dev.Direccion
        WHEN 'IN' THEN 'ENTRANTE'
        WHEN 'OUT' THEN 'SALIENTE'
    END                 AS TipoDevuelta
FROM anura.Llamada p
OUTER APPLY (
    SELECT TOP 1 x.FechaHora, x.Direccion
    FROM anura.Llamada x
    WHERE x.Id <> p.Id
      AND x.FechaHora > DATEADD(second, 60, p.FechaHora)
      AND x.FechaHora <= DATEADD(hour, 5, p.FechaHora)
      AND ( (x.Direccion = 'IN' AND x.Estado = 'ANSWER'
             AND (x.UltimaAccion IN ('MULTIDIAL', 'DIAL')
                  OR x.CuentaAtendio IS NOT NULL)
             AND x.OrigenNormalizado = p.OrigenNormalizado
             AND p.OrigenNormalizado IS NOT NULL)
         OR (x.Direccion = 'OUT' AND x.Estado = 'ANSWER'
             AND x.DestinoNormalizado = p.OrigenNormalizado
             AND p.OrigenNormalizado IS NOT NULL) )
    ORDER BY x.FechaHora
) dev
WHERE p.Direccion = 'IN'
  AND (p.UltimaAccion = 'MISSED_CALL'
        OR p.Destino = 'Mensaje Grabado'
        OR p.UltimaAccion IN ('VOICEMAIL', 'PLAYBACK'));
GO

-- ===== reporte.PerdidaRacha =====
GO
CREATE OR ALTER VIEW reporte.PerdidaRacha AS
SELECT
    Clave                    AS RachaId,
    Telefono,
    Cliente,
    Dia,
    Hora,
    HoraTexto                AS HoraTxt,
    Turno,
    PrimeraFecha,
    UltimaFecha,
    Cantidad,
    Resultado,
    CASE WHEN EsMensaje = 1 THEN 'SI' ELSE 'NO' END AS DejoMensaje,
    CASE WHEN EsDevuelta = 1 THEN 'Si' ELSE 'No' END AS Devuelta,
    FechaDevuelta,
    TipoDevolucion           AS TipoDevuelve,
    TecnicoDevolucion        AS TecDevuelve,
    NivelConfianzaDevolucion AS ConfDevuelve,
    CuentaDevolucion         AS CuentaDevuelve,
    TerminalDevolucion       AS TerminalDevuelve,
    TecnicosTurno,
    CantidadTecnicosTurno    AS CantidadTecnicosTurno
FROM anura.RachaPerdida;
GO

-- ===== reporte.PerdidaRespuesta =====
GO
CREATE OR ALTER VIEW reporte.PerdidaRespuesta AS
SELECT
    r.Clave                  AS RachaId,
    r.Telefono,
    r.Cliente,
    r.Dia,
    r.Hora,
    r.HoraTexto              AS HoraTxt,
    r.Turno,
    r.PrimeraFecha,
    r.UltimaFecha,
    r.Cantidad,
    r.Resultado,
    CASE WHEN r.EsMensaje = 1 THEN 'SI' ELSE 'NO' END AS DejoMensaje,
    CASE WHEN r.EsDevuelta = 1 THEN 'Si' ELSE 'No' END AS Devuelta,
    r.FechaDevuelta,
    r.TipoDevolucion         AS TipoDevuelve,
    r.TecnicoDevolucion      AS TecDevuelve,
    r.NivelConfianzaDevolucion AS ConfDevuelve,
    s.TecnicoTurno
FROM anura.RachaPerdida r
CROSS APPLY (
    SELECT LTRIM(RTRIM(value)) AS TecnicoTurno
    FROM STRING_SPLIT(r.TecnicosTurno, ',')
    WHERE r.TecnicosTurno IS NOT NULL
      AND LTRIM(RTRIM(value)) <> ''
    UNION ALL
    SELECT 'sin tecnico identificado'
    WHERE r.TecnicosTurno IS NULL
) s;
GO
