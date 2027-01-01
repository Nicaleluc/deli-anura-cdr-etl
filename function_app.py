"""
Azure Function con los timers de deli-anura-cdr-etl.

- importar_anura_timer: cada hora (NCRONTAB "0 0 * * * *"); equivale a
  python -m cli.importar_anura
- anura_voz_cada_30min: cada 30 min (NCRONTAB "0 */30 * * * *"); equivale a
  python -m cli.identificar_llamadas --aplicar --limite 25
  Necesita el modelo ecapa_emb.onnx (ver README).

Deploy: subir todo el repo como root de la Function App (Linux, Python v2).
Env vars se configuran en Configuration > Application settings (no usa .env en Azure).
  CLIENT_ID, CLIENT_PASSWORD, SQL_SERVER, SQL_DATABASE, SQL_USERNAME, SQL_PASSWORD

Toma un lock de SQL Server (sp_getapplock): si la corrida anterior sigue viva, se
omite. No desplegar junto con otra Function App que ya importe estos CDRs.
"""

import logging

import azure.functions as func

app = func.FunctionApp()


def _con_lock(recurso: str, fn) -> None:
    """Ejecuta fn solo si se obtiene el lock de aplicación; si no, omite."""
    from etl.conn.db import get_connection

    cn = get_connection()
    cn.autocommit = True
    cur = cn.cursor()
    try:
        cur.execute(
            "SET NOCOUNT ON; DECLARE @r INT; "
            "EXEC @r = sp_getapplock @Resource = ?, @LockMode = 'Exclusive', "
            "@LockOwner = 'Session', @LockTimeout = 0; SELECT @r;",
            recurso,
        )
        rc = cur.fetchone()[0]
        if rc is None or rc < 0:
            logging.warning("Lock %s ocupado; se omite esta corrida.", recurso)
            return
        fn()
    finally:
        try:
            cur.execute(
                "SET NOCOUNT ON; EXEC sp_releaseapplock @Resource = ?, "
                "@LockOwner = 'Session';",
                recurso,
            )
        except Exception:
            pass
        cn.close()


@app.timer_trigger(
    schedule="0 0 * * * *",
    arg_name="mytimer",
    run_on_startup=False,
    use_monitor=True,
)
def importar_anura_timer(mytimer: func.TimerRequest) -> None:
    if mytimer.past_due:
        logging.warning("Timer is past due, running late.")

    logging.info("importar_anura_timer: inicio ETL Anura -> anura.Llamada")

    # Import diferido para que el host de Functions cargue rapido
    # y los errores de config salgan en el log de la invocacion.
    from etl.dominios.anura.importar import main

    _con_lock("anura.importar", main)

    logging.info("importar_anura_timer: fin OK")


@app.timer_trigger(
    schedule="0 */30 * * * *",
    arg_name="timer",
    run_on_startup=False,
    use_monitor=True,
)
def anura_voz_cada_30min(timer: func.TimerRequest) -> None:
    """Identifica al tecnico por voz (ONNX ECAPA, sin transcripcion).

    Cada 30 min procesa hasta 25 llamadas grabadas nuevas (ventana ultimos
    2 dias) y escribe `anura.LlamadaVoz` (idempotente por IdAnura).
    """
    if timer.past_due:
        logging.warning("anura_voz_cada_30min atrasado; corre igual.")

    from etl.dominios.voz.identificar import main

    _con_lock("anura.voz", lambda: main(aplicar=True, limite=25))
