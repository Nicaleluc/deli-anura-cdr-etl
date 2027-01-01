-- =============================================================================
-- 001_esquema_anura.sql
-- Esquema `anura`: tablas del ETL de CDRs y de voz, mas fn_TelNorm.
-- Estado verificado contra Azure SQL el 2026-12-21. Idempotente.
-- Orden: este script primero (la funcion va antes de la tabla: la usan las
-- columnas calculadas de anura.Llamada).
-- =============================================================================

IF SCHEMA_ID('anura') IS NULL
    EXEC('CREATE SCHEMA anura');
GO

-- ------------------------------------------------------------- fn_TelNorm ---
IF OBJECT_ID(N'anura.fn_TelNorm', N'FN') IS NULL
    EXEC(N'
CREATE FUNCTION anura.fn_TelNorm(@d NVARCHAR(MAX))
RETURNS NVARCHAR(11)
WITH SCHEMABINDING
AS
BEGIN
    DECLARE @s NVARCHAR(MAX) = @d;
    IF @s IS NULL OR @s = '''' RETURN NULL;
    IF LEN(@s) > 11 AND LEFT(@s, 2) = ''54'' SET @s = SUBSTRING(@s, 3, 60);
    IF LEN(@s) > 10 AND LEFT(@s, 1) = ''9'' SET @s = SUBSTRING(@s, 2, 60);
    IF LEN(@s) > 10 AND LEFT(@s, 1) = ''0'' SET @s = SUBSTRING(@s, 2, 60);
    IF LEN(@s) > 10 AND (
           (SUBSTRING(@s, 3, 2) = ''15'' AND LEN(@s) - 4 BETWEEN 6 AND 8)
        OR (SUBSTRING(@s, 4, 2) = ''15'' AND LEN(@s) - 5 BETWEEN 6 AND 8)
        OR (SUBSTRING(@s, 5, 2) = ''15'' AND LEN(@s) - 6 BETWEEN 6 AND 8))
    BEGIN
        IF SUBSTRING(@s, 3, 2) = ''15'' AND LEN(@s) - 4 BETWEEN 6 AND 8
            SET @s = SUBSTRING(@s, 1, 2) + SUBSTRING(@s, 5, 60);
        ELSE IF SUBSTRING(@s, 4, 2) = ''15'' AND LEN(@s) - 5 BETWEEN 6 AND 8
            SET @s = SUBSTRING(@s, 1, 3) + SUBSTRING(@s, 6, 60);
        ELSE IF SUBSTRING(@s, 5, 2) = ''15'' AND LEN(@s) - 6 BETWEEN 6 AND 8
            SET @s = SUBSTRING(@s, 1, 4) + SUBSTRING(@s, 7, 60);
    END
    IF LEN(@s) IN (10, 11) RETURN CAST(@s AS NVARCHAR(11));
    RETURN NULL;
END');
GO

-- ---------------------------------------------------------------- Llamada ----
IF OBJECT_ID('anura.Llamada', 'U') IS NULL
    CREATE TABLE anura.Llamada
    (
        Id                   INT           IDENTITY(1,1) NOT NULL,
        FechaHora            DATETIME2(3)  NOT NULL,
        Direccion            VARCHAR(3)    NULL,   -- IN / OUT
        NumeroOrigen         VARCHAR(40)   NULL,
        Origen               VARCHAR(120)  NULL,
        NumeroDestino        VARCHAR(40)   NULL,
        Destino              VARCHAR(120)  NULL,
        Estado               VARCHAR(12)   NULL,   -- ANSWER / NOANSWER / ...
        UltimaAccion         VARCHAR(20)   NULL,
        DuracionTotal        INT           NULL,
        DuracionConversacion INT           NULL,
        TiempoEspera         INT           NULL,
        Departamento         VARCHAR(40)   NULL,
        CuentaAtendio        VARCHAR(80)   NULL,
        TerminalAtendio      VARCHAR(80)   NULL,
        NumeroDestinoLimpio  VARCHAR(40)   NULL,
        ImportadoEn          DATETIME2(3)  NOT NULL CONSTRAINT DF_anura_Llamada_ImportadoEn DEFAULT (SYSUTCDATETIME()),
        OrigenNormalizado    AS (anura.fn_TelNorm(NumeroOrigen))        PERSISTED,
        DestinoNormalizado   AS (anura.fn_TelNorm(NumeroDestinoLimpio)) PERSISTED,
        CONSTRAINT PK_anura_Llamada PRIMARY KEY (Id),
        CONSTRAINT CK_anura_Llamada_Direccion CHECK (Direccion IS NULL OR Direccion IN ('IN', 'OUT'))
    );
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_anura_Llamada_FechaHora'
               AND object_id = OBJECT_ID('anura.Llamada'))
    CREATE INDEX IX_anura_Llamada_FechaHora ON anura.Llamada (FechaHora);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_anura_Llamada_DireccionEstado'
               AND object_id = OBJECT_ID('anura.Llamada'))
    CREATE INDEX IX_anura_Llamada_DireccionEstado
        ON anura.Llamada (Direccion, Estado)
        INCLUDE (FechaHora, Origen, NumeroDestino, CuentaAtendio, UltimaAccion);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_anura_Llamada_OrigenNormalizado'
               AND object_id = OBJECT_ID('anura.Llamada'))
    CREATE INDEX IX_anura_Llamada_OrigenNormalizado
        ON anura.Llamada (OrigenNormalizado, FechaHora)
        INCLUDE (Direccion, Estado);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_anura_Llamada_DestinoNormalizado'
               AND object_id = OBJECT_ID('anura.Llamada'))
    CREATE INDEX IX_anura_Llamada_DestinoNormalizado
        ON anura.Llamada (DestinoNormalizado, FechaHora)
        INCLUDE (Direccion, Estado);
GO

-- ---------------------------------------------------------- LlamadaCrudo ----
IF OBJECT_ID('anura.LlamadaCrudo', 'U') IS NULL
    CREATE TABLE anura.LlamadaCrudo
    (
        LlamadaId  INT            NOT NULL,
        Contenido  NVARCHAR(MAX)  NULL,
        ImportadoEn DATETIME2(3)  NOT NULL CONSTRAINT DF_anura_LlamadaCrudo_ImportadoEn DEFAULT (SYSUTCDATETIME()),
        CONSTRAINT PK_anura_LlamadaCrudo PRIMARY KEY (LlamadaId),
        CONSTRAINT FK_anura_LlamadaCrudo_Llamada FOREIGN KEY (LlamadaId) REFERENCES anura.Llamada (Id)
    );
GO

-- ------------------------------------------------------------ Conversacion ---
IF OBJECT_ID('anura.Conversacion', 'U') IS NULL
    CREATE TABLE anura.Conversacion
    (
        Id                   INT            IDENTITY(1,1) NOT NULL,
        IdAnura              BIGINT         NOT NULL,   -- CdrId de Anura
        LlamadaId            INT            NULL,
        FechaHora            DATETIME2(3)   NOT NULL,
        DuracionSegundos     INT            NULL,
        RutaAudio            NVARCHAR(500)  NULL,
        Transcripcion        NVARCHAR(MAX)  NULL,
        VectorTecnico        VECTOR(192)    NULL,
        ModeloTranscripcion  VARCHAR(80)    NOT NULL,
        ModeloVersion        VARCHAR(80)    NOT NULL,
        ProcesadoEn          DATETIME2(3)   NOT NULL CONSTRAINT DF_anura_Conversacion_ProcesadoEn DEFAULT (SYSUTCDATETIME()),
        CalidadTranscripcion VARCHAR(20)    NULL,
        ProporcionBasura     DECIMAL(4,3)   NULL,
        EsBuzon              BIT            NOT NULL CONSTRAINT DF_anura_Conversacion_EsBuzon DEFAULT (0),
        CanalTecnico         VARCHAR(2)     NULL,
        CandidatoTecnico     VARCHAR(240)   NULL,
        CandidatoDistancia   DECIMAL(6,4)   NULL,
        CONSTRAINT PK_anura_Conversacion PRIMARY KEY (Id),
        CONSTRAINT UQ_anura_Conversacion_IdAnura UNIQUE (IdAnura),
        CONSTRAINT FK_anura_Conversacion_Llamada FOREIGN KEY (LlamadaId) REFERENCES anura.Llamada (Id)
    );
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_anura_Conversacion_FechaHora'
               AND object_id = OBJECT_ID('anura.Conversacion'))
    CREATE INDEX IX_anura_Conversacion_FechaHora ON anura.Conversacion (FechaHora);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_anura_Conversacion_Llamada'
               AND object_id = OBJECT_ID('anura.Conversacion'))
    CREATE INDEX IX_anura_Conversacion_Llamada ON anura.Conversacion (LlamadaId);
GO

-- ------------------------------------------------------ ConversacionTurno ---
IF OBJECT_ID('anura.ConversacionTurno', 'U') IS NULL
    CREATE TABLE anura.ConversacionTurno
    (
        Id              BIGINT        IDENTITY(1,1) NOT NULL,
        ConversacionId  INT           NOT NULL,
        Numero          INT           NOT NULL,
        InicioSegundos  DECIMAL(10,3) NOT NULL,
        FinSegundos     DECIMAL(10,3) NOT NULL,
        VozId           INT           NULL,
        EtiquetaLocal   VARCHAR(10)   NOT NULL,
        Rol             VARCHAR(10)   NOT NULL,
        Texto           NVARCHAR(MAX) NOT NULL,
        CONSTRAINT PK_anura_ConversacionTurno PRIMARY KEY (Id),
        CONSTRAINT FK_anura_ConversacionTurno_Conversacion FOREIGN KEY (ConversacionId) REFERENCES anura.Conversacion (Id)
    );
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_anura_ConversacionTurno_Conversacion'
               AND object_id = OBJECT_ID('anura.ConversacionTurno'))
    CREATE INDEX IX_anura_ConversacionTurno_Conversacion
        ON anura.ConversacionTurno (ConversacionId, Numero);
GO

-- -------------------------------------------------------------------- Voz ---
IF OBJECT_ID('anura.Voz', 'U') IS NULL
    CREATE TABLE anura.Voz
    (
        Id            INT           IDENTITY(1,1) NOT NULL,
        Nombre        NVARCHAR(240) NOT NULL,
        EsTecnico     BIT           NOT NULL CONSTRAINT DF_anura_Voz_EsTecnico DEFAULT (0),
        VectorVoz     VECTOR(192)   NOT NULL,
        ModeloVersion VARCHAR(80)   NOT NULL,
        Umbral        DECIMAL(6,4)  NOT NULL,
        CantidadClips INT           NOT NULL CONSTRAINT DF_anura_Voz_CantidadClips DEFAULT (0),
        ActualizadoEn DATETIME2(3)  NOT NULL CONSTRAINT DF_anura_Voz_ActualizadoEn DEFAULT (SYSUTCDATETIME()),
        EsActivo      BIT           NOT NULL CONSTRAINT DF_anura_Voz_EsActivo DEFAULT (1),
        ContactoId    INT           NULL,
        CantidadUsos  INT           NOT NULL CONSTRAINT DF_anura_Voz_CantidadUsos DEFAULT (0),
        PrimeraVez    DATETIME2(3)  NULL,
        UltimaVez     DATETIME2(3)  NULL,
        Estado        VARCHAR(40)   NOT NULL CONSTRAINT DF_anura_Voz_Estado DEFAULT ('confirmado'),
        CONSTRAINT PK_anura_Voz PRIMARY KEY (Id),
        CONSTRAINT FK_anura_Voz_Contacto FOREIGN KEY (ContactoId) REFERENCES contacto.Contacto (Id)
    );
GO

-- Igual que el original: "Sin identificar" se repite (una por cluster sin nombre).
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'UQ_anura_Voz_Nombre'
               AND object_id = OBJECT_ID('anura.Voz'))
    CREATE UNIQUE INDEX UQ_anura_Voz_Nombre
        ON anura.Voz (Nombre, ModeloVersion)
        WHERE Nombre <> N'Sin identificar';
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_anura_Voz_Contacto'
               AND object_id = OBJECT_ID('anura.Voz'))
    CREATE INDEX IX_anura_Voz_Contacto ON anura.Voz (ContactoId);
GO

-- -------------------------------------------------------- ConversacionVoz ---
IF OBJECT_ID('anura.ConversacionVoz', 'U') IS NULL
    CREATE TABLE anura.ConversacionVoz
    (
        Id              INT           IDENTITY(1,1) NOT NULL,
        ConversacionId  INT           NOT NULL,
        EtiquetaLocal   VARCHAR(10)   NOT NULL,
        VozId           INT           NULL,
        Rol             VARCHAR(10)   NOT NULL,
        EsPrincipal     BIT           NOT NULL CONSTRAINT DF_anura_ConversacionVoz_EsPrincipal DEFAULT (0),
        NivelConfianza  VARCHAR(10)   NOT NULL,   -- ALTA / MEDIA / BAJA / RECHAZO / EXCEL
        Distancia       DECIMAL(6,4)  NULL,
        CantidadTurnos  INT           NOT NULL CONSTRAINT DF_anura_ConversacionVoz_CantidadTurnos DEFAULT (0),
        DuracionSegundos DECIMAL(10,3) NOT NULL CONSTRAINT DF_anura_ConversacionVoz_DuracionSegundos DEFAULT (0),
        CONSTRAINT PK_anura_ConversacionVoz PRIMARY KEY (Id),
        CONSTRAINT FK_anura_ConversacionVoz_Conversacion FOREIGN KEY (ConversacionId) REFERENCES anura.Conversacion (Id),
        CONSTRAINT FK_anura_ConversacionVoz_Voz FOREIGN KEY (VozId) REFERENCES anura.Voz (Id)
    );
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_anura_ConversacionVoz_Conversacion'
               AND object_id = OBJECT_ID('anura.ConversacionVoz'))
    CREATE INDEX IX_anura_ConversacionVoz_Conversacion
        ON anura.ConversacionVoz (ConversacionId);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_anura_ConversacionVoz_Voz'
               AND object_id = OBJECT_ID('anura.ConversacionVoz'))
    CREATE INDEX IX_anura_ConversacionVoz_Voz ON anura.ConversacionVoz (VozId);
GO

-- ---------------------------------------------------------- RachaPerdida ---
IF OBJECT_ID('anura.RachaPerdida', 'U') IS NULL
    CREATE TABLE anura.RachaPerdida
    (
        Id                     INT           IDENTITY(1,1) NOT NULL,
        Clave                  VARCHAR(40)   NOT NULL,   -- telefono|yyyyMMddHHmmss
        Telefono               VARCHAR(40)   NOT NULL,
        Cliente                NVARCHAR(240) NULL,
        Dia                    DATE          NOT NULL,
        Hora                   INT           NOT NULL,
        HoraTexto              VARCHAR(10)   NOT NULL,
        Turno                  VARCHAR(20)   NOT NULL,
        PrimeraFecha           DATETIME2(3)  NOT NULL,
        UltimaFecha            DATETIME2(3)  NOT NULL,
        Cantidad               INT           NOT NULL,
        Resultado              VARCHAR(40)   NOT NULL,
        EsMensaje              BIT           NOT NULL CONSTRAINT DF_anura_RachaPerdida_EsMensaje DEFAULT (0),
        EsDevuelta             BIT           NOT NULL CONSTRAINT DF_anura_RachaPerdida_EsDevuelta DEFAULT (0),
        FechaDevuelta          DATETIME2(3)  NULL,
        TipoDevolucion         VARCHAR(20)   NULL,   -- Entrante / Saliente
        TecnicoDevolucion      NVARCHAR(240) NULL,
        NivelConfianzaDevolucion VARCHAR(20) NULL,
        CuentaDevolucion       NVARCHAR(240) NULL,
        TerminalDevolucion     NVARCHAR(240) NULL,
        TecnicosTurno          NVARCHAR(400) NULL,
        CantidadTecnicosTurno  INT           NOT NULL,
        ActualizadoEn          DATETIME2(3)  NOT NULL,
        CONSTRAINT PK_anura_RachaPerdida PRIMARY KEY (Id),
        CONSTRAINT UQ_anura_RachaPerdida_Clave UNIQUE (Clave)
    );
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_anura_RachaPerdida_Dia'
               AND object_id = OBJECT_ID('anura.RachaPerdida'))
    CREATE INDEX IX_anura_RachaPerdida_Dia ON anura.RachaPerdida (Dia);
GO
