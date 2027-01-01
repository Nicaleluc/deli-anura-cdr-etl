"""
Importación de CDRs de Anura -> `anura.Llamada` (+ `anura.LlamadaCrudo`).

Descarga el CSV desde la última `FechaHora`, normaliza los encabezados y mapea
solo las columnas que el esquema necesita. **No crea columnas al vuelo**: si el
CSV trae una nueva, se avisa y se ignora (queda en el crudo). Deduplica por
`FechaHora` (milisegundo) y guarda el JSON original en `LlamadaCrudo`.
"""

import json
import re
import unicodedata
from datetime import datetime, timedelta
from io import StringIO

import pandas as pd
from sqlalchemy import text

from etl.conn.anura_client import AnuraClient
from etl.conn.db import get_engine
from etl.dominios.tickets.stats import ImportStats

# Encabezado normalizado del CSV -> columna del esquema `anura`.
MAPA = {
    "Fecha": "FechaHora",
    "Direccion": "Direccion",
    "Nro_Origen": "NumeroOrigen",
    "Origen": "Origen",
    "Nro_Destino": "NumeroDestino",
    "Destino": "Destino",
    "Estado": "Estado",
    "Ultima_accion": "UltimaAccion",
    "Duracion_total": "DuracionTotal",
    "Duracion_conversacion": "DuracionConversacion",
    "Tiempo_espera": "TiempoEspera",
    "Departamento": "Departamento",
    "Cuenta_contesto": "CuentaAtendio",
    "Terminal_contesto": "TerminalAtendio",
    "Nro_Destino_Limpio": "NumeroDestinoLimpio",
}

ENTEROS = ("DuracionTotal", "DuracionConversacion", "TiempoEspera")


def _normalizar_columnas(df: pd.DataFrame) -> pd.DataFrame:
    """Encabezados a ASCII/PascalCase sin acentos (mismo criterio de siempre)."""
    def normalize(col_name):
        col = str(col_name).strip()
        col = unicodedata.normalize("NFKD", col)
        col = col.encode("ascii", "ignore").decode("utf-8")
        replacements = {
            " ": "_", "-": "_", "/": "_", "(": "", ")": "", ".": "", ":": "",
            "%": "Pct", "#": "Num", ",": "", ";": "", "'": "", '"': "",
            "[": "", "]": "",
        }
        for old, new in replacements.items():
            col = col.replace(old, new)
        return re.sub(r"[^A-Za-z0-9_]", "_", col)[:120]

    df = df.copy()
    df.columns = [normalize(c) for c in df.columns]
    return df


def main(stats=None):
    if stats is None:
        stats = ImportStats()

    engine = get_engine()

    query_fecha = """
    SELECT MAX(FechaHora) AS UltimaFecha
    FROM anura.Llamada
    """
    df_fecha = pd.read_sql(query_fecha, engine)
    ultima_fecha = df_fecha.iloc[0]["UltimaFecha"]

    end_date = datetime.now()

    if pd.notna(ultima_fecha):
        start_date = ultima_fecha + timedelta(milliseconds=1)
    else:
        start_date = datetime(2026, 1, 1)

    start_date_text = start_date.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
    end_date_text = end_date.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]

    anura = AnuraClient()
    access_token = anura.get_access_token()
    gcapi_token = anura.get_gcapi_token(access_token)
    csv_text = anura.download_cdrs_csv(start_date_text, end_date_text, gcapi_token)

    df = pd.read_csv(
        StringIO(csv_text),
        delimiter=",",
        encoding="utf-8",
        dtype=str,
        low_memory=False,
    )
    df = df.where(pd.notnull(df), None)
    df = _normalizar_columnas(df)

    if "Fecha" not in df.columns:
        raise Exception("NO EXISTE COLUMNA Fecha")

    # El crudo guarda la fila tal como vino del CSV (encabezados normalizados).
    crudo = df.apply(lambda row: json.dumps(row.to_dict(), default=str, ensure_ascii=False), axis=1)

    # FechaHora + filtros de idempotencia.
    fecha_hora = pd.to_datetime(df["Fecha"], errors="coerce")
    df = df.assign(FechaHora=fecha_hora)
    df = df[df["FechaHora"].notnull()]
    df = df.drop_duplicates(subset=["FechaHora"])
    if pd.notna(ultima_fecha):
        df = df[df["FechaHora"] > ultima_fecha]
    crudo = crudo.loc[df.index]

    columnas = [c for c in MAPA if c in df.columns]
    faltantes = [c for c in MAPA if c not in df.columns]
    if faltantes:
        print(f"  [aviso] el CSV no trae: {', '.join(faltantes)}")

    nuevos = df[columnas].rename(columns=MAPA)
    nuevos["FechaHora"] = pd.to_datetime(nuevos["FechaHora"], errors="coerce")
    for col in ENTEROS:
        if col in nuevos.columns:
            nuevos[col] = pd.to_numeric(nuevos[col], errors="coerce").astype("Int64")

    if nuevos.empty:
        print("  sin llamadas nuevas")
        stats.print_pipeline()
        return

    with engine.begin() as conn:
        nuevos.to_sql(
            name="Llamada",
            con=conn,
            schema="anura",
            if_exists="append",
            index=False,
            chunksize=1000,
        )

        # Ids recién insertados: se cruzan por FechaHora (única por ms) usando
        # la misma representación de texto que la tabla (3 decimales).
        ids = pd.read_sql(
            text("SELECT Id, FechaHora FROM anura.Llamada "
                 "WHERE FechaHora >= :d"),
            conn,
            params={"d": nuevos["FechaHora"].min()},
        )
        ids["Clave"] = pd.to_datetime(ids["FechaHora"]).dt.strftime(
            "%Y-%m-%d %H:%M:%S.%f").str[:23]
        crudo_df = pd.DataFrame({
            "Clave": nuevos["FechaHora"].dt.strftime("%Y-%m-%d %H:%M:%S.%f").str[:23],
            "Contenido": crudo.loc[nuevos.index].values,
        })
        crudo_df = crudo_df.merge(ids[["Id", "Clave"]], on="Clave", how="inner")
        crudo_df = crudo_df.rename(columns={"Id": "LlamadaId"})[["LlamadaId", "Contenido"]]

        if not crudo_df.empty:
            crudo_df.to_sql(
                name="LlamadaCrudo",
                con=conn,
                schema="anura",
                if_exists="append",
                index=False,
                chunksize=200,
            )

    stats.llamadas_added += len(nuevos)
    stats.print_pipeline()
