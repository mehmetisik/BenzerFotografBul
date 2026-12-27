# -*- coding: utf-8 -*-
"""
Aynı mekanda çekilmiş fotoğrafları gruplama (tamamen bilgisayarda çalışır, hiçbir şey gönderilmez).

İpuçları:
  1. Fotoğraftaki GPS konumu (varsa): birbirine yakın çekilenler aynı mekan.
  2. Görsel sahne benzerliği: DINOv2-small modeli her fotoğrafı bir "sahne özeti"ne çevirir;
     aynı salon, aynı plaj, aynı otel odası farklı açılardan/zamanlarda çekilse de benzer çıkar.
  3. Konumu olmayan fotoğraf, aynı cihazla birkaç dakika içinde çekilmiş konumlu bir fotoğrafın
     konumunu ödünç alır.
GPS'ler birbirinden uzaksa görsel benzerlik tek başına birleştiremez (iki farklı plaj karışmasın).

Model ilk kullanımda bir kez indirilir (~85 MB): %LOCALAPPDATA%\\BenzerFotografBul\\modeller
"""

import base64
import json
import math
import os
import time
from datetime import datetime

import numpy as np
from PIL import Image, ImageOps

import yuzler  # model klasörü ve indirme yardımcısı ortak

try:
    import cv2  # type: ignore
except Exception:  # pragma: no cover
    cv2 = None

Image.MAX_IMAGE_PIXELS = None

MODEL = ("dinov2_small.onnx",
         ["https://huggingface.co/Xenova/dinov2-small/resolve/main/onnx/model.onnx",
          "https://huggingface.co/onnx-community/dinov2-small/resolve/main/onnx/model.onnx"],
         80_000_000)
SIZE = 224                      # model girişi (14'ün katı; başka boyutta OpenCV yanlış hesaplıyor)
_MEAN = np.array([0.485, 0.456, 0.406], np.float32)
_STD = np.array([0.229, 0.224, 0.225], np.float32)

PLACE_CACHE = ".benzer_bul_mekanlar.json"
CACHE_VER = 1

# Gruplama ayarları
# Görsel eşikler: 7 farklı yer adlı klasörden 723 fotoğrafla ölçüldü (0.65 / 0.75'te gruplananların
# ~%5'i başka bir gezinin klasöründen; daha düşük eşikler hızla karışıyor).
VIS_SIM = 0.65           # fotoğrafın bir mekana katılması için (merkezine benzerlik)
MERGE_SIM = 0.75         # iki mekanın birleşmesi için
GPS_NEAR_M = 120         # bu kadar yakın çekilenler aynı mekan
GPS_FAR_M = 1500         # bu kadar uzak çekilenler görsel benzese de birleşmez
BORROW_S = 15 * 60       # konumsuz fotoğraf, aynı cihazla bu süre içindeki konumluya bağlanır


class Cancelled(Exception):
    pass


def prepare_model(log=print):
    if cv2 is None or not hasattr(cv2, "dnn"):
        raise RuntimeError("Mekan tanıma için opencv-python gerekli (pip install --upgrade opencv-python).")
    path = yuzler._download(*MODEL, log)
    net = cv2.dnn.readNetFromONNX(path)
    net.setInput(np.zeros((1, 3, SIZE, SIZE), np.float32))
    out = net.forward()
    if out.shape[-1] != 384:
        raise RuntimeError(f"Mekan modeli beklenmeyen çıktı verdi: {out.shape}")
    return path


# ---------------------------------------------------------------------------
# Tek fotoğraf (işçi işlemlerde çalışır)
# ---------------------------------------------------------------------------

_NET = None


def init_worker(model_path, threads=2):
    global _NET
    try:
        cv2.setNumThreads(threads)
    except Exception:
        pass
    _NET = cv2.dnn.readNetFromONNX(model_path)


def _ratio(v):
    try:
        return float(v[0]) / float(v[1]) if isinstance(v, tuple) else float(v)
    except (TypeError, ValueError, ZeroDivisionError):
        return float("nan")


def _gps(exif):
    try:
        g = exif.get_ifd(0x8825)
    except Exception:
        return None
    if not g or 2 not in g or 4 not in g:
        return None
    try:
        lat = sum(_ratio(x) / d for x, d in zip(g[2], (1, 60, 3600)))
        lon = sum(_ratio(x) / d for x, d in zip(g[4], (1, 60, 3600)))
    except Exception:
        return None
    if str(g.get(1, "N")).upper().startswith("S"):
        lat = -lat
    if str(g.get(3, "E")).upper().startswith("W"):
        lon = -lon
    if not (math.isfinite(lat) and math.isfinite(lon)) or (abs(lat) < 1e-6 and abs(lon) < 1e-6):
        return None
    if abs(lat) > 90 or abs(lon) > 180:
        return None
    return [round(lat, 6), round(lon, 6)]


def _camera(exif):
    mk = str(exif.get(271) or "").strip("\x00 ")
    md = str(exif.get(272) or "").strip("\x00 ")
    if md.lower().startswith(mk.lower()):
        mk = ""
    return (f"{mk} {md}".strip())[:60]


def place_info(path):
    """{'e': sahne özeti (base64 float16), 'g': [enlem, boylam] | None, 'c': cihaz}"""
    try:
        with Image.open(path) as im:
            ex = im.getexif()
            gps, cam = _gps(ex), _camera(ex)
            im.draft("RGB", (SIZE * 2, SIZE * 2))
            im = ImageOps.exif_transpose(im).convert("RGB")
            im = im.resize((SIZE, SIZE), Image.Resampling.BICUBIC)
        x = (np.asarray(im, np.float32) / 255.0 - _MEAN) / _STD
        _NET.setInput(np.ascontiguousarray(x.transpose(2, 0, 1)[None]))
        tok = _NET.forward()[0]                       # (257, 384)
        e = (tok[0] / (np.linalg.norm(tok[0]) or 1.0)).astype(np.float16)  # genel sahne özeti
        return {"e": base64.b64encode(e.tobytes()).decode("ascii"), "g": gps, "c": cam}
    except Exception as ex_:
        return {"error": f"{type(ex_).__name__}: {ex_}"[:200]}


def decode_emb(b64):
    e = np.frombuffer(base64.b64decode(b64), np.float16).astype(np.float32)
    return e / (np.linalg.norm(e) or 1.0)


# ---------------------------------------------------------------------------
# Gruplama
# ---------------------------------------------------------------------------

def _meters(a, b):
    """İki nokta dizisi arasındaki yaklaşık mesafe (metre). a: (n,2), b: (m,2)"""
    la1, lo1 = np.radians(a[:, 0])[:, None], np.radians(a[:, 1])[:, None]
    la2, lo2 = np.radians(b[:, 0])[None, :], np.radians(b[:, 1])[None, :]
    x = (lo2 - lo1) * np.cos((la1 + la2) / 2)
    return 6_371_000 * np.sqrt(x * x + (la2 - la1) ** 2)


class _DSU:
    def __init__(self, n):
        self.p = list(range(n))

    def find(self, a):
        while self.p[a] != a:
            self.p[a] = self.p[self.p[a]]
            a = self.p[a]
        return a

    def union(self, a, b):
        a, b = self.find(a), self.find(b)
        if a != b:
            self.p[max(a, b)] = min(a, b)


def borrow_gps(gps, times, cams):
    """Konumu olmayan fotoğrafa, aynı cihazla BORROW_S içinde çekilmiş konumlu fotoğrafın
    konumunu verir. (yeni gps listesi, ödünç alınanların kümesi) döner."""
    out = list(gps)
    borrowed = set()
    by_cam = {}
    for k in range(len(gps)):
        if gps[k] is not None and times[k] and cams[k]:
            by_cam.setdefault(cams[k], []).append((times[k], k))
    for v in by_cam.values():
        v.sort()
    import bisect
    for k in range(len(gps)):
        if gps[k] is not None or not times[k] or not cams[k] or cams[k] not in by_cam:
            continue
        v = by_cam[cams[k]]
        j = bisect.bisect_left(v, (times[k], -1))
        best = None
        for jj in (j - 1, j):
            if 0 <= jj < len(v):
                dt = abs(v[jj][0] - times[k])
                if dt <= BORROW_S and (best is None or dt < best[0]):
                    best = (dt, v[jj][1])
        if best:
            out[k] = gps[best[1]]
            borrowed.add(k)
    return out, borrowed


def cluster_places(E, gps, vis_sim=VIS_SIM, merge_sim=MERGE_SIM, cancel=lambda: False):
    """E: (n, d) normalize sahne özetleri; gps: [[lat, lon] | None]. -> [[sıra no, ...], ...]
    Her fotoğraf en benzer mekanın MERKEZİNE (tek tek fotoğraflara değil) benziyorsa ona katılır;
    böylece "A, B'ye; B, C'ye benziyor" zincirlemesiyle dev gruplar oluşmaz. Sonra merkezleri çok
    benzeyen mekanlar birleştirilir. GPS'i yakın olanlar baştan aynı mekandır; GPS'i uzak olanlar
    hiç birleşmez."""
    n = len(E)
    if n == 0:
        return []
    E = np.ascontiguousarray(E, np.float32)
    G = np.array([g if g is not None else (np.nan, np.nan) for g in gps], np.float64)
    has = ~np.isnan(G[:, 0])

    # --- 1) GPS: yakın çekilenler aynı mekan (tohum gruplar)
    dsu = _DSU(n)
    gi = np.nonzero(has)[0]
    for s in range(0, len(gi), 1024):
        if cancel():
            raise Cancelled()
        blk = gi[s:s + 1024]
        D = _meters(G[blk], G[gi])
        r, c = np.nonzero(D <= GPS_NEAR_M)
        for a, b in zip(blk[r], gi[c]):
            if a < b:
                dsu.union(int(a), int(b))

    members, sums, cgps = [], [], []
    cents = np.zeros((n, E.shape[1]), np.float32)     # en fazla n mekan: önceden ayrılır
    seeds = {}
    for a in gi:
        seeds.setdefault(dsu.find(int(a)), []).append(int(a))
    for mem in seeds.values():
        s_ = E[mem].sum(0)
        cents[len(members)] = s_ / (np.linalg.norm(s_) or 1.0)
        members.append(list(mem))
        sums.append(s_)
        cgps.append(G[mem[0]])

    def far(g1, g2):
        if g1 is None or g2 is None or np.isnan(g1[0]) or np.isnan(g2[0]):
            return False
        return _meters(np.asarray([g1]), np.asarray([g2]))[0, 0] > GPS_FAR_M

    # --- 2) konumsuz fotoğraflar en benzer mekan merkezine katılır
    for n_, a in enumerate(np.nonzero(~has)[0]):
        if n_ % 2000 == 0 and cancel():
            raise Cancelled()
        e = E[a]
        m = len(members)
        if m:
            sims = cents[:m] @ e
            j = int(np.argmax(sims))
            if sims[j] >= vis_sim:
                members[j].append(int(a))
                sums[j] = sums[j] + e
                cents[j] = sums[j] / (np.linalg.norm(sums[j]) or 1.0)
                continue
        cents[m] = e
        members.append([int(a)])
        sums.append(e.copy())
        cgps.append(None)

    # --- 3) merkezleri çok benzeyen mekanları birleştir (karşılıklı en iyi eşler, turlar halinde)
    alive = list(range(len(members)))
    while len(alive) > 1:
        if cancel():
            raise Cancelled()
        C = cents[alive]
        best = np.empty(len(alive), np.int64)
        bsim = np.empty(len(alive), np.float32)
        for s in range(0, len(alive), 1024):
            S = C[s:s + 1024] @ C.T
            for r in range(S.shape[0]):
                S[r, s + r] = -1
            best[s:s + 1024] = np.argmax(S, axis=1)
            bsim[s:s + 1024] = S[np.arange(S.shape[0]), best[s:s + 1024]]
        merged = set()
        for p in np.argsort(-bsim):
            q = int(best[p])
            if bsim[p] < merge_sim:
                break
            if p in merged or q in merged or int(best[q]) != p:
                continue
            i, j = alive[p], alive[q]
            if far(cgps[i], cgps[j]):
                continue
            members[i] += members[j]
            sums[i] = sums[i] + sums[j]
            cents[i] = sums[i] / (np.linalg.norm(sums[i]) or 1.0)
            if cgps[i] is None:
                cgps[i] = cgps[j]
            members[j] = None
            merged.update((p, q))
        if not merged:
            break
        alive = [k for k in alive if members[k] is not None]
    return [members[k] for k in alive]


# ---------------------------------------------------------------------------
# Tarama + gruplama (uygulama bunu çağırır)
# ---------------------------------------------------------------------------

def _fmt_day(t):
    return datetime.fromtimestamp(t).strftime("%d.%m.%Y")


def analyze_places(root, items, workers, log=print, progress=lambda *a: None,
                   cancel=lambda: False, sens=8):
    """items: tarama sonucu dosyalar. (groups, meta, errors) döner.
    meta = {'titles': [...], 'descs': [...]}"""
    from concurrent.futures import ProcessPoolExecutor, as_completed

    log("  Mekan tanıma modeli hazırlanıyor…")
    model_path = prepare_model(log)

    cache_path = os.path.join(root, PLACE_CACHE)
    try:
        with open(cache_path, encoding="utf-8") as fh:
            cache = json.load(fh)
        if cache.get("_v") != CACHE_VER:
            cache = {}
    except Exception:
        cache = {}
    cache["_v"] = CACHE_VER

    imgs = [i for i, it in enumerate(items) if it["kind"] == "image"]
    todo = [i for i in imgs if items[i]["key"] not in cache]
    log(f"  {len(imgs) - len(todo)} fotoğraf daha önce incelenmiş, {len(todo)} fotoğraf incelenecek…")

    def save():
        try:
            tmp = cache_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(cache, fh)
            os.replace(tmp, cache_path)
        except OSError:
            pass

    errors = []
    if todo:
        cpu = os.cpu_count() or 2
        procs = max(1, min(workers, cpu // 2 or 1))
        threads = max(1, cpu // procs)
        t0 = time.time()
        with ProcessPoolExecutor(max_workers=procs, initializer=init_worker,
                                 initargs=(model_path, threads)) as ex:
            futs = {ex.submit(place_info, items[i]["path"]): i for i in todo}
            for n, f in enumerate(as_completed(futs), 1):
                if cancel():
                    for x in futs:
                        x.cancel()
                    save()
                    raise Cancelled()
                i = futs[f]
                try:
                    r = f.result()
                except Exception as e:
                    r = {"error": str(e)}
                if "error" in r:
                    errors.append((items[i]["path"], "mekan: " + r["error"]))
                else:
                    cache[items[i]["key"]] = r
                if n % 300 == 0:
                    save()
                if n % 5 == 0 or n == len(todo):
                    el = time.time() - t0
                    progress("mekan", n, len(todo),
                             f"mekanlar inceleniyor · hız {n / el:.1f} foto/sn · kalan ≈ "
                             f"{el / n * (len(todo) - n) / 60:.0f} dk")
        save()

    # --- topla
    idx = [i for i in imgs if items[i]["key"] in cache]
    if not idx:
        return [], {"titles": [], "descs": []}, errors
    log(f"  {len(idx)} fotoğraf mekanlara ayrılıyor…")
    E = np.stack([decode_emb(cache[items[i]["key"]]["e"]) for i in idx])
    gps0 = [cache[items[i]["key"]].get("g") for i in idx]
    cams = [cache[items[i]["key"]].get("c") or "" for i in idx]
    times = [items[i].get("exif_dt") for i in idx]
    gps, borrowed = borrow_gps(gps0, times, cams)
    # hassasiyet (varsayılan 8): yüksek = daha gevşek eşleşme, daha çok ama daha karışık grup
    vis = min(0.85, max(0.50, VIS_SIM - (sens - 8) * 0.01))
    comps = cluster_places(E, gps, vis_sim=vis, merge_sim=vis + (MERGE_SIM - VIS_SIM),
                           cancel=cancel)

    places = []
    singles = []
    for c in comps:
        if len(c) < 2:
            singles.extend(c)
            continue
        ts = sorted(t for t in (times[k] for k in c) if t)
        days = len({_fmt_day(t) for t in ts})
        places.append((c, ts, days))
    # önce farklı günlerde tekrar tekrar gidilen yerler, sonra kalabalık olanlar
    places.sort(key=lambda p: (-min(p[2], 30), -len(p[0])))

    def by_time(ks):
        return sorted((idx[k] for k in ks),
                      key=lambda i: (items[i].get("exif_dt") or items[i].get("mtime") or 0,
                                     items[i]["path"].lower()))

    groups, titles, descs = [], [], []
    for n, (c, ts, days) in enumerate(places, 1):
        groups.append(by_time(c))
        with_gps = sum(1 for k in c if gps0[k] is not None)
        if ts:
            span = _fmt_day(ts[0]) if days == 1 else f"{_fmt_day(ts[0])} – {_fmt_day(ts[-1])}"
            title = f"📍 Mekan {n} · {days} farklı gün" if days > 1 else f"📍 Mekan {n} · tek gün"
        else:
            span, title = "tarih bilinmiyor", f"📍 Mekan {n}"
        titles.append(title)
        descs.append(f"{len(c)} fotoğraf · {span}"
                     + (f" · {with_gps} tanesinde GPS konumu var" if with_gps else
                        " · konum yok, görsel benzerlikle bulundu"))
    if singles:
        groups.append(by_time(singles))
        titles.append("Eşi bulunamayanlar")
        descs.append(f"{len(singles)} fotoğraf · başka bir fotoğrafla aynı mekanda görünmüyor")
    log(f"  {len(places)} mekan bulundu ({len(borrowed)} fotoğrafın konumu aynı cihazla "
        "yakın zamanda çekilmiş fotoğraftan alındı).")
    return groups, {"titles": titles, "descs": descs}, errors
