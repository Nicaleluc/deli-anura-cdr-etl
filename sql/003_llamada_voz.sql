-- =============================================================================
-- 003_llamada_voz.sql
-- Identificacion de tecnico por voz (ONNX/ECAPA, sin transcripcion).
-- Una fila por llamada grabada (IdAnura = CDR de Anura). Idempotente.
-- =============================================================================

IF OBJECT_ID('anura.LlamadaVoz', 'U') IS NULL
    CREATE TABLE anura.LlamadaVoz
    (
        Id                 INT           IDENTITY(1,1) NOT NULL,
        IdAnura            BIGINT        NOT NULL,   -- CdrId de Anura
        LlamadaId          INT           NULL,       -- best-effort a anura.Llamada
        FechaHora          DATETIME2(3)  NOT NULL,
        NumeroOrigen       VARCHAR(40)   NULL,
        DuracionSegundos   INT           NULL,
        CanalTecnico       VARCHAR(2)    NULL,       -- L / R (pierna Anura)
        VozId              INT           NULL,       -- tecnico identificado
        Distancia          DECIMAL(6,4)  NULL,       -- 1 - coseno (ALTA <= 0,45; rechazo > 0,40)
        NivelConfianza     VARCHAR(10)   NOT NULL,   -- ALTA / MEDIA / BAJA / RECHAZO / EXCEL
        CandidatoTecnico   NVARCHAR(240) NULL,       -- mas cercano dentro de la banda de candidato
        CandidatoDistancia DECIMAL(6,4)  NULL,
        ModeloVersion      VARCHAR(80)   NOT NULL,
        ProcesadoEn        DATETIME2(3)  NOT NULL CONSTRAINT DF_anura_LlamadaVoz_ProcesadoEn DEFAULT (SYSUTCDATETIME()),
        CONSTRAINT PK_anura_LlamadaVoz PRIMARY KEY (Id),
        CONSTRAINT UQ_anura_LlamadaVoz_IdAnura UNIQUE (IdAnura),
        CONSTRAINT FK_anura_LlamadaVoz_Llamada FOREIGN KEY (LlamadaId) REFERENCES anura.Llamada (Id),
        CONSTRAINT FK_anura_LlamadaVoz_Voz FOREIGN KEY (VozId) REFERENCES anura.Voz (Id),
        CONSTRAINT CK_anura_LlamadaVoz_CanalTecnico
            CHECK (CanalTecnico IS NULL OR CanalTecnico IN ('L', 'R')),
        CONSTRAINT CK_anura_LlamadaVoz_NivelConfianza
            CHECK (NivelConfianza IN ('ALTA', 'MEDIA', 'BAJA', 'RECHAZO', 'EXCEL'))
    );
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_anura_LlamadaVoz_FechaHora'
               AND object_id = OBJECT_ID('anura.LlamadaVoz'))
    CREATE INDEX IX_anura_LlamadaVoz_FechaHora ON anura.LlamadaVoz (FechaHora);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_anura_LlamadaVoz_LlamadaId'
               AND object_id = OBJECT_ID('anura.LlamadaVoz'))
    CREATE INDEX IX_anura_LlamadaVoz_LlamadaId ON anura.LlamadaVoz (LlamadaId);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_anura_LlamadaVoz_VozId'
               AND object_id = OBJECT_ID('anura.LlamadaVoz'))
    CREATE INDEX IX_anura_LlamadaVoz_VozId ON anura.LlamadaVoz (VozId);
GO
