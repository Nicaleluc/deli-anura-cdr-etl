"""Identifica al tecnico de cada llamada grabada por voz (ONNX), sin transcribir.

Flujo por llamada:
  CDR grabada (API Anura) -> .ogg temporal -> decode estereo 16k
  -> tramos puros L/R -> centroide ECAPA ONNX por canal
  -> match contra anura.Voz (misma ModeloVersion) con banda de rechazo
  -> MERGE en anura.LlamadaVoz (idempotente por IdAnura).

No usa whisper ni guarda audio/transcripcion. Limita por `limite` y es
reanudable: las ya cargadas se saltean.
"""
from __future__ import annotations

import os
import tempfile
import time
from datetime import date, datetime, timedelta

import numpy as np
from sqlalchemy import text

from config.settings import (
    VOZ_MODELO_VERSION,
    VOZ_UMBRAL_CANDIDATO,
    VOZ_UMBRAL_RECHAZO,
)
from etl.conn.anura_client import AnuraClient
from etl.conn.db import get_engine
from etl.dominios.voz import audio as A
from etl.dominios.voz import onnx_ecapa as OX


def _vec(txt: str) -> np.ndarray:
    v = np.fromstring(str(txt).strip().strip("[]"), dtype=np.float32, sep=",")
    return v / (np.linalg.norm(v) or 1.0)


def cargar_plantillas(conn, modelo_version: str) -> list:
    rows = conn.execute(text(
        "SELECT Id, Nombre, VectorVoz, Umbral FROM anura.Voz "
        "WHERE EsActivo = :a AND EsTecnico = :et AND CantidadClips > 0 "
        "AND ModeloVersion = :v"), {"a": 1, "et": 1, "v": modelo_version}).fetchall()
    out = []
    for vid, nombre, txt, umbral in rows:
        out.append((int(vid), nombre, _vec(txt), float(umbral)))
    return out


def cargar_sistema(conn, modelo_version: str) -> list:
    """Voces de sistema (buzon/operadora): nunca se atribuyen como tecnico."""
    rows = conn.execute(text(
        "SELECT Nombre, VectorVoz FROM anura.Voz "
        "WHERE EsActivo = :a AND EsTecnico = 0 AND CantidadClips > 0 "
        "AND ModeloVersion = :v AND Nombre IN (:n1, :n2)"),
        {"a": 1, "v": modelo_version, "n1": "Operadora", "n2": "Buzon Claro"}).fetchall()
    return [(nombre, _vec(txt)) for nombre, txt in rows]


def _ya_procesado(conn, cdr_id: int) -> bool:
    return bool(conn.execute(text(
        "SELECT 1 FROM anura.LlamadaVoz WHERE IdAnura = :c"), {"c": int(cdr_id)}).scalar())


def resolver_llamada_id(conn, fecha: datetime, telefono: str,
                        direccion: str = "IN") -> int | None:
    ini, fin = fecha - timedelta(seconds=2), fecha + timedelta(seconds=2)
    return conn.execute(text(
        "SELECT TOP 1 Id FROM anura.Llamada "
        "WHERE FechaHora BETWEEN :a AND :b AND NumeroOrigen = :t AND Direccion = :d "
        "ORDER BY FechaHora"),
        {"a": ini, "b": fin, "t": telefono, "d": direccion}).scalar()


def _guardar(conn, fila: dict) -> None:
    conn.execute(text(
        "MERGE anura.LlamadaVoz AS t "
        "USING (SELECT CAST(:id_anura AS BIGINT) AS IdAnura) AS s "
        "ON t.IdAnura = s.IdAnura "
        "WHEN NOT MATCHED THEN INSERT (IdAnura, LlamadaId, FechaHora, NumeroOrigen, "
        "DuracionSegundos, CanalTecnico, VozId, Distancia, NivelConfianza, "
        "CandidatoTecnico, CandidatoDistancia, ModeloVersion) "
        "VALUES (:id_anura, :llamada_id, :fecha, :telefono, :duracion, :canal, "
        ":voz_id, :distancia, :nivel, :candidato, :candidato_distancia, :modelo);"),
        fila)


def _http_401(exc: Exception) -> bool:
    import requests

    return isinstance(exc, requests.HTTPError) and exc.response is not None \
        and exc.response.status_code == 401


def _con_token(client: AnuraClient, token_box: dict, fn):
    """Ejecuta fn(token); ante 401 renueva el token (y lo guarda) y reintenta UNA vez."""
    try:
        return fn(token_box["t"])
    except Exception as exc:  # noqa: BLE001
        if not _http_401(exc):
            raise
    token_box["t"] = client.get_access_token()
    return fn(token_box["t"])


def analizar_audio(path: str, sess, fbank: OX.FbankNumpy, plantillas: list,
                   sistema: list | None = None) -> dict | None:
    """Decodifica y evalua un .ogg; None si el audio es demasiado corto."""
    L, R = OX.decode_estereo(path)
    if len(L) < OX.SR * 3:
        return None
    cen, tramos = OX.centroides(sess, fbank, L, R)
    # un canal con muy poco habla util no se usa para atribuir (falsos ALTAS)
    for lado in ("L", "R"):
        seg = sum(b - a for a, b in tramos.get(lado, []))
        if seg < OX.MIN_SEG_CANAL:
            cen[lado] = None
    return OX.evaluar(cen, plantillas, umbral_rechazo=VOZ_UMBRAL_RECHAZO,
                      umbral_candidato=VOZ_UMBRAL_CANDIDATO, sistema=sistema)


def _procesar_conv(engine, client, token_box: dict, conv: dict, sess, fbank,
                   plantillas, sistema, aplicar: bool, tmpdir: str) -> dict:
    cdr = int(conv["cdrId"])
    with engine.connect() as conn:
        if _ya_procesado(conn, cdr):
            return {"estado": "existe", "cdrId": cdr}

    def _url(tk):
        return A.url_ogg(client, cdr, tk)

    url = _con_token(client, token_box, _url)
    if not url:
        return {"estado": "sin_url", "cdrId": cdr}
    destino = os.path.join(tmpdir, f"cdr{cdr}.ogg")
    try:
        def _bajar(_tk):
            return A.descargar_ogg(url, destino)

        _con_token(client, token_box, _bajar)
        res = analizar_audio(destino, sess, fbank, plantillas, sistema)
    finally:
        try:
            os.remove(destino)
        except OSError:
            pass
    if res is None:
        return {"estado": "audio_corto", "cdrId": cdr}

    with engine.connect() as conn:
        llamada_id = resolver_llamada_id(conn, conv["fecha"], conv.get("calling") or "",
                                         "IN" if conv.get("via", "IN") == "IN" else "OUT")
    fila = {
        "id_anura": cdr,
        "llamada_id": llamada_id,
        "fecha": conv["fecha"],
        "telefono": (conv.get("calling") or "")[:40] or None,
        "duracion": int(conv.get("duration") or 0),
        "canal": res["canal"],
        "voz_id": res["voz_id"],
        "distancia": res["distancia"],
        "nivel": res["nivel"],
        "candidato": res["candidato"],
        "candidato_distancia": res["candidato_distancia"],
        "modelo": VOZ_MODELO_VERSION,
    }
    if aplicar:
        with engine.begin() as conn:
            _guardar(conn, fila)
    return {"estado": "ok", "cdrId": cdr, **res, "aplicado": aplicar}


def _conv_por_cdr(client, token_box: dict, cdr_id: int) -> dict | None:
    def _get(tk):
        return client.gcapi("AdminService.getCdr", [cdr_id], tk)

    x = _con_token(client, token_box, _get)
    if not x or not x.get("wasRecorded"):
        return None
    ts = (x.get("dialTime") or {}).get("time")
    if not ts:
        return None
    return {
        "cdrId": cdr_id,
        "calling": str(x.get("calling") or "").strip(),
        "callingName": x.get("callingName"),
        "duration": int(x.get("duration") or 0),
        "fecha": A.fecha_art(ts),
        "via": x.get("direction") or "IN",
    }


def main(desde: date | None = None, hasta: date | None = None, limite: int = 25,
         aplicar: bool = False, cdr_ids: list[int] | None = None,
         modelo: str | None = None, progreso=None) -> dict:
    """Procesa llamadas grabadas y (con aplicar=True) escribe anura.LlamadaVoz."""
    t0 = time.time()
    engine = get_engine()
    with engine.connect() as conn:
        plantillas = cargar_plantillas(conn, VOZ_MODELO_VERSION)
        sistema = cargar_sistema(conn, VOZ_MODELO_VERSION)
    print(f"plantillas activas ({VOZ_MODELO_VERSION}): {len(plantillas)} "
          f"| voces de sistema: {len(sistema)}")
    if not plantillas:
        print("sin plantillas: nada que identificar")
        return {"ok": 0, "con_tecnico": 0, "sin_match": 0, "errores": []}

    sess = OX.cargar_sesion(modelo)
    fbank = OX.FbankNumpy()
    client = AnuraClient()
    token_box = {"t": client.get_access_token()}

    if cdr_ids:
        convs = []
        for cid in cdr_ids:
            c = _conv_por_cdr(client, token_box, int(cid))
            if c is None:
                print(f"  cdr{cid}: sin grabacion")
            else:
                convs.append(c)
    else:
        hoy = date.today()
        hasta = hasta or hoy
        desde = desde or (hasta - timedelta(days=2))

    ok = con_tecnico = sin_match = 0
    errores: list = []
    hechos = 0
    _p = progreso or (lambda *a, **k: None)

    def _una(conv: dict) -> None:
        nonlocal ok, con_tecnico, sin_match, hechos
        if limite and hechos >= limite:
            return
        _p("procesando", f"cdr{conv['cdrId']}")
        try:
            r = _procesar_conv(engine, client, token_box, conv, sess, fbank,
                               plantillas, sistema, aplicar, tmpdir)
        except Exception as exc:  # noqa: BLE001
            if _http_401(exc):
                token_box["t"] = client.get_access_token()
                try:
                    r = _procesar_conv(engine, client, token_box, conv, sess,
                                       fbank, plantillas, sistema, aplicar, tmpdir)
                except Exception as exc2:  # noqa: BLE001
                    errores.append((conv["cdrId"], f"reintento: {exc2}"[:160]))
                    return
            else:
                errores.append((conv["cdrId"], f"{type(exc).__name__}: {exc}"[:160]))
                return
        est = r["estado"]
        if est == "ok":
            hechos += 1
            ok += 1
            if r.get("voz_id"):
                con_tecnico += 1
            else:
                sin_match += 1
            print(f"  ok cdr{r['cdrId']} tec={r.get('nombre') or 'sin match'} "
                  f"d={r.get('distancia')} canal={r.get('canal') or '-'} "
                  f"nivel={r.get('nivel')}" + ("" if aplicar else " (dry-run)"))
        elif est in ("existe", "audio_corto", "sin_url"):
            pass
        _p("ok", f"cdr{conv['cdrId']}")

    with tempfile.TemporaryDirectory(prefix="anura-voz-") as tmpdir:
        if cdr_ids:
            for conv in convs:
                _una(conv)
        else:
            dias = []
            d = desde
            while d <= hasta:
                dias.append(d)
                d += timedelta(days=1)
            # mas reciente primero: lo nuevo entra ya; el backlog usa el resto del cupo
            for d in sorted(dias, reverse=True):
                if limite and hechos >= limite:
                    break
                dia_txt = d.strftime("%Y-%m-%d")

                def _listar(tk):
                    return A.conversaciones_grabadas(client, dia_txt, tk)

                try:
                    convs = _con_token(client, token_box, _listar)
                except Exception as exc:  # noqa: BLE001
                    errores.append((dia_txt, f"listar: {exc}"[:160]))
                    continue
                for conv in convs:
                    if limite and hechos >= limite:
                        break
                    _una(conv)

    print(f"\nllamadas: {ok} ok | con tecnico: {con_tecnico} | sin match: {sin_match} "
          f"| errores: {len(errores)} | {time.time()-t0:.1f}s"
          + ("" if aplicar else " (dry-run: no se escribio)"))
    for c, e in errores[:10]:
        print(f"  err {c}: {e}")
    return {"ok": ok, "con_tecnico": con_tecnico, "sin_match": sin_match,
            "errores": errores}


def reprocesar_pendientes(desde: date | None = None, hasta: date | None = None,
                          limite: int = 50, aplicar: bool = False,
                          modelo: str | None = None) -> dict:
    """Re-evalua filas de anura.LlamadaVoz con VozId NULL (p. ej. tras mejorar
    plantillas o agregar deteccion de buzon / minimo de habla).

    Re-descarga el audio por IdAnura y actualiza la fila si cambia el
    resultado. Sin `aplicar` es dry-run. No toca filas ya atribuidas.
    """
    t0 = time.time()
    engine = get_engine()
    hoy = date.today()
    hasta = hasta or hoy
    desde = desde or (hasta - timedelta(days=2))
    ini = datetime.combine(desde, datetime.min.time())
    fin = datetime.combine(hasta + timedelta(days=1), datetime.min.time())
    with engine.connect() as conn:
        plantillas = cargar_plantillas(conn, VOZ_MODELO_VERSION)
        sistema = cargar_sistema(conn, VOZ_MODELO_VERSION)
        q = ("SELECT Id, IdAnura, FechaHora, NumeroOrigen FROM anura.LlamadaVoz "
             "WHERE VozId IS NULL AND FechaHora >= :a AND FechaHora < :b "
             "ORDER BY FechaHora DESC")
        if limite:
            q = q.replace("SELECT", f"SELECT TOP {int(limite)}", 1)
        rows = conn.execute(text(q), {"a": ini, "b": fin}).fetchall()
    print(f"a reprocesar (VozId NULL, {desde}..{hasta}): {len(rows)} "
          f"| plantillas {len(plantillas)} | sistema {len(sistema)}")
    if not rows:
        return {"procesadas": 0, "con_tecnico": 0, "buzon": 0, "sin_match": 0,
                "errores": []}

    sess = OX.cargar_sesion(modelo)
    fbank = OX.FbankNumpy()
    client = AnuraClient()
    token_box = {"t": client.get_access_token()}
    con_tecnico = buzon = sin_match = 0
    errores = []
    with tempfile.TemporaryDirectory(prefix="anura-voz-rep-") as tmpdir:
        for rid, idanura, _fh, _num in rows:
            destino = os.path.join(tmpdir, f"cdr{idanura}.ogg")
            try:
                def _url(tk):
                    return A.url_ogg(client, int(idanura), tk)

                url = _con_token(client, token_box, _url)
                if not url:
                    errores.append((int(idanura), "sin_url"))
                    continue

                def _bajar(_tk):
                    return A.descargar_ogg(url, destino)

                _con_token(client, token_box, _bajar)
                res = analizar_audio(destino, sess, fbank, plantillas, sistema)
            except Exception as exc:  # noqa: BLE001
                errores.append((int(idanura), f"{type(exc).__name__}: {exc}"[:120]))
                continue
            finally:
                try:
                    os.remove(destino)
                except OSError:
                    pass
            if res is None:
                errores.append((int(idanura), "audio_corto"))
                continue
            if res.get("voz_id"):
                con_tecnico += 1
            elif res.get("buzon"):
                buzon += 1
            else:
                sin_match += 1
            etiqueta = ("BUZON " + (res.get("sistema") or "") if res.get("buzon")
                        else (res.get("nombre") or "sin match"))
            print(f"  id{rid} cdr{idanura} -> {etiqueta} d={res.get('distancia')} "
                  f"canal={res.get('canal')} nivel={res.get('nivel')}"
                  + ("" if aplicar else " (dry-run)"))
            if aplicar:
                with engine.begin() as conn:
                    conn.execute(text(
                        "UPDATE anura.LlamadaVoz SET CanalTecnico=:canal, VozId=:voz_id, "
                        "Distancia=:distancia, NivelConfianza=:nivel, "
                        "CandidatoTecnico=:cand, CandidatoDistancia=:candd, "
                        "ModeloVersion=:modelo, ProcesadoEn=SYSUTCDATETIME() WHERE Id=:id"),
                        {"canal": res.get("canal"), "voz_id": res.get("voz_id"),
                         "distancia": res.get("distancia"), "nivel": res.get("nivel"),
                         "cand": res.get("candidato"),
                         "candd": res.get("candidato_distancia"),
                         "modelo": VOZ_MODELO_VERSION, "id": int(rid)})
    print(f"\nreprocesadas: {len(rows)} | con tecnico: {con_tecnico} | buzon: {buzon} "
          f"| sin match: {sin_match} | errores: {len(errores)} | {time.time()-t0:.1f}s"
          + ("" if aplicar else " (dry-run: no se escribio)"))
    for c, e in errores[:10]:
        print(f"  err {c}: {e}")
    return {"procesadas": len(rows), "con_tecnico": con_tecnico, "buzon": buzon,
            "sin_match": sin_match, "errores": errores}
