"""ECAPA ONNX sin STFT: FBank en numpy (idéntico a speechbrain) + embedding ONNX.

Valida:
  1) fbank numpy vs speechbrain Fbank (max abs diff)
  2) embedding ONNX vs speechbrain encode_batch (distancia / maxdiff)
  3) distancia contra plantillas de anura.Voz por canal sobre audio real

Uso:
  py onnx_ecapa_v2.py export <salida.onnx>
  py onnx_ecapa_v2.py test <modelo.onnx> <audio.ogg>
"""
import math
import os
import sys
import time

import numpy as np

from etl.dominios.voz import modelos as M


# ---------------------------------------------------------------- FBank numpy
class FbankNumpy:
    def __init__(self, spk):
        cf = spk.mods.compute_features
        stft = cf.compute_STFT
        fb = cf.compute_fbanks
        self.sr = 16000
        self.n_fft = stft.n_fft
        self.win_length = stft.win_length
        self.hop = stft.hop_length
        self.window = stft.window.detach().cpu().numpy().astype(np.float32)
        self.n_mels = fb.n_mels
        self.amin = float(fb.amin)
        self.top_db = float(fb.top_db)
        self.multiplier = float(fb.multiplier)
        self.db_multiplier = float(fb.db_multiplier)
        self.n_stft = fb.n_stft
        self.f_central = fb.f_central.detach().cpu().numpy().astype(np.float64)
        self.band = fb.band.detach().cpu().numpy().astype(np.float64)
        all_freqs = np.linspace(0, fb.sample_rate // 2, self.n_stft).astype(np.float64)
        self.all_freqs_mat = np.tile(all_freqs, (self.n_mels, 1))
        fc = np.tile(self.f_central.reshape(-1, 1), (1, self.n_stft))
        bd = np.tile(self.band.reshape(-1, 1), (1, self.n_stft))
        slope = (self.all_freqs_mat - fc) / bd
        left = slope + 1.0
        right = -slope + 1.0
        mat = np.maximum(0.0, np.minimum(left, right)).T  # [n_stft, n_mels]
        self.fbank_matrix = mat.astype(np.float32)

    def __call__(self, wav):
        x = np.asarray(wav, dtype=np.float32).reshape(-1)
        pad = self.n_fft // 2
        xp = np.concatenate([np.zeros(pad, np.float32), x, np.zeros(pad, np.float32)])
        n = 1 + (len(xp) - self.n_fft) // self.hop
        # ventanas via stride
        idx = np.arange(self.n_fft)[None, :] + self.hop * np.arange(n)[:, None]
        frames = xp[idx] * self.window[None, :]  # [n, 400]
        spec = np.fft.rfft(frames, n=self.n_fft, axis=1)  # [n, 201] complex
        power = (spec.real ** 2 + spec.imag ** 2).astype(np.float32)
        fb = power @ self.fbank_matrix  # [n, 80]
        x_db = self.multiplier * np.log10(np.maximum(fb, self.amin)) - self.multiplier * self.db_multiplier
        top = x_db.max() - self.top_db
        x_db = np.maximum(x_db, top)
        return x_db.astype(np.float32)  # [T, 80]


def load_spk():
    return M.get_speaker()


# ---------------------------------------------------------------- export
def exportar(spk, salida):
    import torch

    class ExportEmb(torch.nn.Module):
        def __init__(self, spk):
            super().__init__()
            self.spk = spk

        def forward(self, feats):
            # feats: [B, T, 80] (FBank sin normalizar)
            B = feats.shape[0]
            lens = torch.ones(B, dtype=torch.float32, device=feats.device)
            # mean_var_norm: sentence, std_norm=False => resta la media por secuencia
            f = feats - feats.mean(dim=1, keepdim=True)
            emb = self.spk.mods.embedding_model(f, lens)  # [B, 1, 192]
            emb = emb.squeeze(1)
            return torch.nn.functional.normalize(emb, dim=1)

    mod = ExportEmb(spk).eval()
    dummy = torch.randn(1, 300, 80, dtype=torch.float32)
    with torch.no_grad():
        ref = mod(dummy)
    print("ref shape", tuple(ref.shape))
    torch.onnx.export(
        mod, dummy, salida,
        input_names=["feats"], output_names=["emb"],
        dynamic_axes={"feats": {0: "batch", 1: "time"}, "emb": {0: "batch"}},
        opset_version=17,
        do_constant_folding=True,
        dynamo=False,
    )
    print("exportado:", salida, "bytes:", os.path.getsize(salida))
    return mod


# ---------------------------------------------------------------- helpers
def _tramos_puros(L, R, min_s=1.6, max_s=11.0):
    n = min(len(L), len(R))
    fl = M.SR
    nfr = n // fl
    if nfr == 0:
        return {"L": [], "R": []}
    eL = np.array([np.sqrt((L[k * fl:(k + 1) * fl] ** 2).mean()) for k in range(nfr)])
    eR = np.array([np.sqrt((R[k * fl:(k + 1) * fl] ** 2).mean()) for k in range(nfr)])
    eL = eL / (float(eL.max()) or 1.0)
    eR = eR / (float(eR.max()) or 1.0)
    out = {"L": [], "R": []}
    for lado, mask in (("L", (eL > 0.15) & (eL > 2 * eR)), ("R", (eR > 0.15) & (eR > 2 * eL))):
        k = 0
        while k < nfr:
            if not mask[k]:
                k += 1
                continue
            j = k
            while j < nfr and mask[j]:
                j += 1
            p = float(k)
            fin = float(j)
            while p < fin:
                q = min(fin, p + max_s)
                if q - p >= min_s:
                    out[lado].append((p, q))
                p = q
            k = j
    return out


def _centroide_onnx(sess, fbank, y, tramos):
    import torch
    vecs = []
    for ini, fin in tramos:
        seg = y[int(ini * M.SR):int(fin * M.SR)]
        if seg.size < M.MIN_SEG * M.SR:
            continue
        seg = (seg / (np.abs(seg).max() + 1e-9)).astype(np.float32)
        fb = fbank(seg)  # [T, 80]
        emb = sess.run(None, {"feats": fb[None, :, :]})[0][0].astype(np.float32)
        vecs.append(emb / (np.linalg.norm(emb) or 1.0))
    if not vecs:
        return None, 0
    c = np.mean(vecs, axis=0)
    return (c / (np.linalg.norm(c) or 1.0)).astype(np.float32), len(vecs)


def _centroide_sb(spk, y, tramos):
    vecs = []
    for ini, fin in tramos:
        seg = y[int(ini * M.SR):int(fin * M.SR)]
        if seg.size < M.MIN_SEG * M.SR:
            continue
        seg = seg / (np.abs(seg).max() + 1e-9)
        v = M.embeber(spk, seg.astype(np.float32), [(0.0, len(seg) / M.SR, "")])[0]
        if v is None:
            continue
        vecs.append(v)
    if not vecs:
        return None, 0
    c = np.mean(vecs, axis=0)
    return (c / (np.linalg.norm(c) or 1.0)).astype(np.float32), len(vecs)


def run_test(spk, salida, audio):
    import onnxruntime as ort
    import torch
    from sqlalchemy import text
    from config.settings import VOZ_MODELO_VERSION
    from etl.conn.db import get_engine

    mod = None  # usamos spk directo
    fbank = FbankNumpy(spk)

    # 1) FBank numpy vs speechbrain Fbank
    rng = np.random.RandomState(0)
    wav = (rng.randn(16000 * 3) * 0.1).astype(np.float32)
    wav = wav / (np.abs(wav).max() + 1e-9)
    with torch.no_grad():
        fb_sb = spk.mods.compute_features(torch.from_numpy(wav).unsqueeze(0)).numpy()[0]
    fb_np = fbank(wav)
    print("fbank shapes sb/np:", fb_sb.shape, fb_np.shape,
          "maxdiff:", float(np.abs(fb_sb - fb_np).max()),
          "meandiff:", float(np.abs(fb_sb - fb_np).mean()))

    # 2) embedding ONNX vs speechbrain (sobre un chunk random de 8s)
    so = ort.SessionOptions()
    so.intra_op_num_threads = 2
    sess = ort.InferenceSession(salida, sess_options=so, providers=["CPUExecutionProvider"])
    seg = (rng.randn(16000 * 8) * 0.1).astype(np.float32)
    seg = seg / (np.abs(seg).max() + 1e-9)
    with torch.no_grad():
        e_sb = spk.encode_batch(torch.from_numpy(seg).unsqueeze(0)).squeeze().numpy()
    e_sb = e_sb / (np.linalg.norm(e_sb) or 1.0)
    e_ox = sess.run(None, {"feats": fbank(seg)[None, :, :]})[0][0]
    e_ox = e_ox / (np.linalg.norm(e_ox) or 1.0)
    print("emb sb vs onnx: dist=%.8f maxdiff=%.2e" % (1 - float(np.dot(e_sb, e_ox)),
                                                      float(np.abs(e_sb - e_ox).max())))
    # speechbrain mean_var_norm module vs resta manual
    with torch.no_grad():
        feats = spk.mods.compute_features(torch.from_numpy(seg).unsqueeze(0))
        lens = torch.ones(1)
        f_sb = spk.mods.mean_var_norm(feats, lens).numpy()[0]
    f_man = fbank(seg) - fbank(seg).mean(axis=0, keepdims=True)
    print("mean_var_norm sb vs manual maxdiff:", float(np.abs(f_sb - f_man).max()))

    # 3) audio real: centroides por canal y distancias
    L, R = M.decode_estereo(audio)
    tramos = _tramos_puros(L, R)
    engine = get_engine()
    with engine.connect() as c:
        filas = c.execute(text(
            "SELECT Id, Nombre, VectorVoz, Umbral, CantidadClips FROM anura.Voz "
            "WHERE EsActivo=1 AND EsTecnico=1 AND CantidadClips>0 AND ModeloVersion=:v"),
            {"v": VOZ_MODELO_VERSION}).fetchall()
    plantillas = []
    for vid, nombre, txt, umbral, clips in filas:
        v = M.parse_vector(txt)
        v = v / (np.linalg.norm(v) or 1.0)
        plantillas.append((int(vid), nombre, v.astype(np.float32), float(umbral), int(clips)))

    for lado, y in (("L", L), ("R", R)):
        t0 = time.time()
        c_sb, n1 = _centroide_sb(spk, y, tramos[lado])
        t_sb = time.time() - t0
        t0 = time.time()
        c_ox, n2 = _centroide_onnx(sess, fbank, y, tramos[lado])
        t_ox = time.time() - t0
        print(f"\ncanal {lado}: chunks sb={n1} onnx={n2} | t_sb={t_sb:.1f}s t_onnx={t_ox:.1f}s")
        if c_sb is not None and c_ox is not None:
            print("  centroide sb-vs-onnx dist=%.6f" % (1 - float(np.dot(c_sb, c_ox))))
            ds_sb = sorted((1 - float(np.dot(c_sb, p[2])), p[1]) for p in plantillas)
            ds_ox = sorted((1 - float(np.dot(c_ox, p[2])), p[1]) for p in plantillas)
            for i in range(3):
                print("   sb %.3f %-22s | onnx %.3f %s" % (ds_sb[i][0], ds_sb[i][1], ds_ox[i][0], ds_ox[i][1]))


def main():
    if len(sys.argv) < 3:
        print(__doc__)
        return
    spk = load_spk()
    if sys.argv[1] == "export":
        exportar(spk, sys.argv[2])
    elif sys.argv[1] == "test":
        run_test(spk, sys.argv[2], sys.argv[3])


if __name__ == "__main__":
    main()
