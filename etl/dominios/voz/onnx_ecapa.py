"""Voice-ID con ONNX (ECAPA) sin torch: FBank numpy + onnxruntime.

Reemplaza la parte pesada del pipeline de voz cuando NO hace falta transcribir:
  audio -> decode estereo 16k -> tramos puros por canal -> FBank numpy
        -> ECAPA ONNX (mean_var_norm + TDNN + L2) -> centroide por canal
        -> coseno contra anura.Voz.

El modelo ONNX (`ecapa_emb.onnx`) se exporta con
`tools/exportar_ecapa_onnx.py` desde el mismo speechbrain ECAPA
(`spkrec-ecapa-voxceleb`, ModeloVersion `ecapa-voxceleb-v1`): reproducido
contra speechbrain con diferencia ~1e-7, asi los vectores sirven contra las
plantillas existentes sin re-enrolar.
"""
from __future__ import annotations

import math
import os
from pathlib import Path

import numpy as np

SR = 16000
MIN_SEG = 1.6
MAX_SEG = 11.0
IVR_SEG = 15.0
MODELO_ONNX = "ecapa_emb.onnx"

# Umbrales (mismos defaults que config/settings.py; se leen aca para no
# depender de las credenciales de Anura cuando solo se testea el modelo).
UMBRAL_RECHAZO = float(os.getenv("VOZ_UMBRAL_RECHAZO", "0.40") or 0.40)
UMBRAL_CANDIDATO = float(os.getenv("VOZ_UMBRAL_CANDIDATO", "0.60") or 0.60)
UMBRAL_ALTA = 0.45
UMBRAL_SISTEMA = 0.45
MARGEN_CANAL = 0.10
# Habla util minima por canal para atribuir (evita falsos ALTAS de 1 chunk corto)
MIN_SEG_CANAL = float(os.getenv("VOZ_MIN_SEG_CANAL", "5.0") or 5.0)


def ruta_modelo(path: str | os.PathLike | None = None) -> Path:
    """Ruta del ONNX: argumento, env VOZ_ONNX_MODEL o junto a este modulo."""
    if path:
        return Path(path)
    env = os.getenv("VOZ_ONNX_MODEL")
    if env:
        return Path(env)
    return Path(__file__).resolve().with_name(MODELO_ONNX)


class FbankNumpy:
    """FBank equivalente al Fbank(n_mels=80) de speechbrain, en numpy."""

    def __init__(self) -> None:
        self.n_fft = 400
        self.win_length = 400
        self.hop = 160
        self.n_mels = 80
        self.amin = 1e-10
        self.top_db = 80.0
        self.multiplier = 10.0
        self.db_multiplier = math.log10(1.0)
        self.n_stft = self.n_fft // 2 + 1
        n = self.win_length
        self.window = (0.54 - 0.46 * np.cos(2 * np.pi * np.arange(n) / n)).astype(np.float32)
        mel_min = 2595 * math.log10(1 + 0 / 700)
        mel_max = 2595 * math.log10(1 + 8000 / 700)
        mel = np.linspace(mel_min, mel_max, self.n_mels + 2)
        hz = 700 * (10 ** (mel / 2595) - 1)
        band = hz[1:] - hz[:-1]
        f_central = hz[1:-1]
        band = band[:-1]
        all_freqs = np.linspace(0, 8000, self.n_stft)
        fc = np.tile(f_central.reshape(-1, 1), (1, self.n_stft))
        bd = np.tile(band.reshape(-1, 1), (1, self.n_stft))
        slope = (np.tile(all_freqs, (self.n_mels, 1)) - fc) / bd
        mat = np.maximum(0.0, np.minimum(slope + 1.0, -slope + 1.0)).T
        self.fbank_matrix = mat.astype(np.float32)

    def __call__(self, wav: np.ndarray) -> np.ndarray:
        x = np.asarray(wav, dtype=np.float32).reshape(-1)
        pad = self.n_fft // 2
        xp = np.concatenate([np.zeros(pad, np.float32), x, np.zeros(pad, np.float32)])
        n = 1 + (len(xp) - self.n_fft) // self.hop
        idx = np.arange(self.n_fft)[None, :] + self.hop * np.arange(n)[:, None]
        frames = xp[idx] * self.window[None, :]
        spec = np.fft.rfft(frames, n=self.n_fft, axis=1)
        power = (spec.real ** 2 + spec.imag ** 2).astype(np.float32)
        fb = power @ self.fbank_matrix
        xd = self.multiplier * np.log10(np.maximum(fb, self.amin)) - self.multiplier * self.db_multiplier
        xd = np.maximum(xd, xd.max() - self.top_db)
        return xd.astype(np.float32)


def _par_a_canales(a: np.ndarray) -> np.ndarray:
    """Normaliza a (2, muestras) float32 (planar o packed; mono -> duplicado)."""
    a = np.asarray(a, dtype=np.float32)
    if a.ndim == 1:
        return np.stack([a, a])
    if a.shape[0] not in (1, 2) and a.shape[1] in (1, 2):
        a = a.T
    if a.shape[0] == 1:
        return np.repeat(a, 2, axis=0)
    return a[:2]


def decode_estereo(path: str | os.PathLike) -> tuple[np.ndarray, np.ndarray]:
    """Audio -> (L, R) float32 a 16 kHz (PyAV; resamplea si hace falta).

    Igual que modelos.decode_estereo pero en float32 (menos pico de memoria
    para llamadas largas) y sin scipy: usa el resampler de PyAV.
    """
    import av

    with av.open(str(path)) as cont:
        stream = cont.streams.audio[0]
        stream.thread_type = "AUTO"
        sr = int(stream.sample_rate or SR)
        resampler = None
        if sr != SR:
            resampler = av.AudioResampler(format="fltp", layout="stereo", rate=SR)
        partes: list[np.ndarray] = []
        for frame in cont.decode(stream):
            if resampler is None:
                partes.append(_par_a_canales(frame.to_ndarray()))
            else:
                for out in resampler.resample(frame):
                    partes.append(_par_a_canales(out.to_ndarray()))
        if resampler is not None:
            for out in resampler.resample(None):
                partes.append(_par_a_canales(out.to_ndarray()))
    if not partes:
        return np.zeros(0, np.float32), np.zeros(0, np.float32)
    raw = np.concatenate(partes, axis=1).astype(np.float32, copy=False)
    peak = float(np.abs(raw).max()) if raw.size else 0.0
    if peak > 0:
        raw = raw / peak
    return raw[0].astype(np.float32, copy=False), raw[1].astype(np.float32, copy=False)


def tramos_puros(L: np.ndarray, R: np.ndarray,
                 min_s: float = MIN_SEG, max_s: float = MAX_SEG) -> dict:
    """Tramos de habla pura por canal (un canal domina 2x al otro).

    Mismo criterio que modelos.canal_del_tecnico, devolviendo tramos
    embebibles (min_s..max_s segundos).
    """
    n = min(len(L), len(R))
    fl = SR
    nfr = n // fl
    if nfr == 0:
        return {"L": [], "R": []}
    eL = np.array([np.sqrt((L[k * fl:(k + 1) * fl] ** 2).mean()) for k in range(nfr)])
    eR = np.array([np.sqrt((R[k * fl:(k + 1) * fl] ** 2).mean()) for k in range(nfr)])
    eL = eL / (float(eL.max()) or 1.0)
    eR = eR / (float(eR.max()) or 1.0)
    out = {"L": [], "R": []}
    for lado, mask in (("L", (eL > 0.15) & (eL > 2 * eR)),
                       ("R", (eR > 0.15) & (eR > 2 * eL))):
        k = 0
        while k < nfr:
            if not mask[k]:
                k += 1
                continue
            j = k
            while j < nfr and mask[j]:
                j += 1
            p, fin = float(k), float(j)
            while p < fin:
                q = min(fin, p + max_s)
                if q - p >= min_s:
                    out[lado].append((p, q))
                p = q
            k = j
    return out


def cargar_sesion(path: str | os.PathLike | None = None, threads: int | None = None):
    """Sesion onnxruntime CPU (carga diferida del runtime)."""
    import onnxruntime as ort

    ruta = ruta_modelo(path)
    if not ruta.is_file():
        raise FileNotFoundError(
            f"falta el modelo ONNX {ruta} (exportar con tools/exportar_ecapa_onnx.py "
            "o setear VOZ_ONNX_MODEL)")
    so = ort.SessionOptions()
    n = int(threads if threads is not None else os.getenv("VOZ_ONNX_THREADS", "1"))
    so.intra_op_num_threads = max(1, n)
    so.inter_op_num_threads = 1
    return ort.InferenceSession(str(ruta), sess_options=so,
                                providers=["CPUExecutionProvider"])


def embeber_tramo(sess, fbank: FbankNumpy, seg: np.ndarray) -> np.ndarray | None:
    """Vector 192 L2-normalizado de un tramo (float32 16k)."""
    if seg.size < int(MIN_SEG * SR):
        return None
    seg = seg.astype(np.float32, copy=False)
    seg = seg / (float(np.abs(seg).max()) + 1e-9)
    fb = fbank(seg)
    emb = sess.run(None, {"feats": fb[None, :, :]})[0][0].astype(np.float32)
    norma = float(np.linalg.norm(emb))
    return emb / norma if norma else emb


def centroide_canal(sess, fbank: FbankNumpy, y: np.ndarray,
                    tramos: list[tuple[float, float]]) -> tuple[np.ndarray | None, int]:
    """Centroide L2-normalizado de los tramos de un canal y chunks usados."""
    vecs = []
    for ini, fin in tramos:
        seg = y[int(ini * SR):int(fin * SR)]
        v = embeber_tramo(sess, fbank, seg)
        if v is not None:
            vecs.append(v)
    if not vecs:
        return None, 0
    c = np.mean(vecs, axis=0)
    return (c / (np.linalg.norm(c) or 1.0)).astype(np.float32), len(vecs)


def centroides(sess, fbank: FbankNumpy, L: np.ndarray, R: np.ndarray) -> tuple[dict, dict]:
    """(centroides por canal, tramos) de una llamada."""
    tramos = tramos_puros(L, R)
    cen = {}
    for lado, y in (("L", L), ("R", R)):
        c, _n = centroide_canal(sess, fbank, y, tramos[lado])
        cen[lado] = c
    return cen, tramos


def match_plantillas(vec: np.ndarray, plantillas: list) -> tuple:
    """Mejor plantilla (distancia, voz_id, nombre, umbral) para un vector.

    plantillas: [(voz_id, nombre, vec_l2, umbral)] (acepta dict/tupla via
    desempaquetado posicional).
    """
    mejor = None
    for p in plantillas:
        voz_id, nombre, tpl, umbral = p[0], p[1], p[2], float(p[3])
        d = 1.0 - float(np.dot(vec, tpl))
        if mejor is None or d < mejor[0]:
            mejor = (d, int(voz_id), nombre, umbral)
    return mejor if mejor is not None else (9.0, None, None, 0.55)


def evaluar(cen: dict, plantillas: list,
            umbral_rechazo: float | None = None,
            umbral_candidato: float | None = None,
            margen: float = MARGEN_CANAL,
            sistema: list | None = None) -> dict:
    """Decide canal/tecnico desde los centroides L/R y las plantillas.

    Reglas (mismas del pipeline):
      - si `sistema` (buzon/operadora) matchea <= 0.45 -> RECHAZO (buzon=True);
      - mejor distancia por canal contra todas las plantillas;
      - si L y R difieren menos que `margen` -> no se decide (canal None);
      - se atribuye si d <= min(umbral de la persona, umbral_rechazo);
        nivel ALTA (<=0.45);
      - si no atribuye pero d <= umbral_candidato, queda como candidato
        (CandidatoTecnico/CandidatoDistancia), nivel BAJA.
    """
    rechazo = UMBRAL_RECHAZO if umbral_rechazo is None else umbral_rechazo
    candidato = UMBRAL_CANDIDATO if umbral_candidato is None else umbral_candidato
    res = {"voz_id": None, "nombre": None, "distancia": None, "canal": None,
           "nivel": "BAJA", "candidato": None, "candidato_distancia": None,
           "buzon": False, "sistema": None}
    por_canal = {}
    for lado in ("L", "R"):
        v = cen.get(lado)
        if v is not None:
            por_canal[lado] = match_plantillas(v, plantillas)

    ambiguo = ("L" in por_canal and "R" in por_canal and
               abs(por_canal["L"][0] - por_canal["R"][0]) < margen)

    # 1) Primero el tecnico: un match ALTA fuerte no lo pisa un buzon del otro canal
    if por_canal and not ambiguo:
        lado = min(por_canal, key=lambda k: por_canal[k][0])
        d, voz_id, nombre, umbral = por_canal[lado]
        if d <= min(float(umbral), rechazo, UMBRAL_ALTA):
            res.update({"voz_id": voz_id, "nombre": nombre, "canal": lado,
                        "distancia": round(float(d), 4), "nivel": "ALTA"})
            return res

    # 2) Sin match tecnico ALTA: revisar voces de sistema (buzon/operadora)
    if sistema:
        for lado in ("L", "R"):
            v = cen.get(lado)
            if v is None:
                continue
            for item in sistema:
                nom_s, vec_s = item[0], item[1]
                d_s = 1.0 - float(np.dot(v, vec_s))
                if d_s <= UMBRAL_SISTEMA:
                    res.update({"nivel": "RECHAZO", "canal": lado,
                                "buzon": True, "sistema": nom_s})
                    return res

    if not por_canal:
        res["nivel"] = "RECHAZO"
        return res

    if ambiguo:
        # vez mezclada / portadora unica: no se afirma tecnico ni canal
        d, _vid, nombre, _u = min(por_canal.values(), key=lambda x: x[0])
        res["distancia"] = round(float(d), 4)
        if d <= candidato and nombre:
            res["candidato"] = nombre
            res["candidato_distancia"] = round(float(d), 4)
        res["nivel"] = "BAJA"
        return res

    lado = min(por_canal, key=lambda k: por_canal[k][0])
    d, voz_id, nombre, umbral = por_canal[lado]
    res["distancia"] = round(float(d), 4)
    if d <= candidato and nombre:
        res.update({"canal": lado, "candidato": nombre,
                    "candidato_distancia": round(float(d), 4)})
    return res
