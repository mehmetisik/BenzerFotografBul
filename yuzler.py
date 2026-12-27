# -*- coding: utf-8 -*-
"""
Yüz bulma ve kişilere göre gruplama (tamamen bilgisayarda çalışır, hiçbir şey gönderilmez).

Modeller (OpenCV Zoo): YuNet (yüz bulma) + SFace (yüz parmak izi).
İlk kullanımda bir kez indirilir ve %LOCALAPPDATA%\\BenzerFotografBul\\modeller altına kaydedilir.
"""

import base64
import io
import json
import os
import urllib.request

import numpy as np
from PIL import Image, ImageOps

try:
    import cv2  # type: ignore
except Exception:  # pragma: no cover
    cv2 = None

try:
    import pillow_heif  # type: ignore
    pillow_heif.register_heif_opener()
except Exception:
    pass

Image.MAX_IMAGE_PIXELS = None

# ---------------------------------------------------------------------------
# Modeller
# ---------------------------------------------------------------------------

_GH = "https://github.com/opencv/opencv_zoo/raw/main/models/"
_HF = "https://huggingface.co/opencv/opencv_zoo/resolve/main/models/"
MODELS = {
    # OpenCV 5.x için dinamik boyutlu yeni model, 4.x için eski model; ikisi de küçük (~230 KB)
    "det_new": ("face_detection_yunet_2026may.onnx",
                [_GH + "face_detection_yunet/face_detection_yunet_2026may.onnx",
                 _HF + "face_detection_yunet/face_detection_yunet_2026may.onnx"], 50_000),
    "det_old": ("face_detection_yunet_2023mar.onnx",
                [_GH + "face_detection_yunet/face_detection_yunet_2023mar.onnx",
                 _HF + "face_detection_yunet/face_detection_yunet_2023mar.onnx",
                 "https://huggingface.co/opencv/face_detection_yunet/resolve/main/"
                 "face_detection_yunet_2023mar.onnx"], 50_000),
    "rec": ("face_recognition_sface_2021dec.onnx",
            [_GH + "face_recognition_sface/face_recognition_sface_2021dec.onnx",
             _HF + "face_recognition_sface/face_recognition_sface_2021dec.onnx",
             "https://huggingface.co/opencv/face_recognition_sface/resolve/main/"
             "face_recognition_sface_2021dec.onnx"], 10_000_000),
}

DETECT_MAX = 1280      # yüz bulma bu boyuta küçültülmüş resimde yapılır
MIN_FACE = 36          # bundan küçük (piksel) yüzler yok sayılır
SCORE_MIN = 0.85       # yüz olma güveni
FACE_THUMB = 120       # kişi simgesi boyutu

# Gruplama eşikleri (SFace kosinüs benzerliği; aynı kişi için OpenCV önerisi ~0.363)
CLUSTER_SIM = 0.42     # bir yüzün bir kişiye eklenmesi için
MERGE_SIM = 0.52       # iki kişi grubunun birleştirilmesi için
NAME_SIM = 0.47        # kaydedilmiş isimli kişiyle eşleşme için


def model_dir():
    base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), ".local", "share")
    d = os.path.join(base, "BenzerFotografBul", "modeller")
    os.makedirs(d, exist_ok=True)
    return d


def _download(name, urls, min_size, log):
    dest = os.path.join(model_dir(), name)
    if os.path.exists(dest) and os.path.getsize(dest) >= min_size:
        return dest
    last = None
    for url in urls:
        tmp = dest + ".indiriliyor"
        try:
            log(f"  Model indiriliyor: {name} …")
            req = urllib.request.Request(url, headers={"User-Agent": "BenzerFotografBul"})
            with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as fh:
                while True:
                    b = r.read(1 << 16)
                    if not b:
                        break
                    fh.write(b)
            if os.path.getsize(tmp) < min_size:
                raise IOError("dosya eksik indi")
            os.replace(tmp, dest)
            return dest
        except Exception as e:  # sıradaki adresi dene
            last = e
            try:
                os.remove(tmp)
            except OSError:
                pass
    raise RuntimeError(f"{name} indirilemedi ({last}). İnternet bağlantınızı kontrol edin "
                       f"ya da dosyayı elle şu klasöre koyun:\n{model_dir()}")


def _try_detector(path):
    det = cv2.FaceDetectorYN.create(path, "", (320, 320), SCORE_MIN, 0.3, 5000)
    for size in ((640, 480), (300, 500)):  # farklı boyutlarda çalıştığını doğrula
        det.setInputSize(size)
        det.detect(np.zeros((size[1], size[0], 3), np.uint8))
    return det


def prepare_models(log=print):
    """Modelleri indirir ve bu OpenCV ile çalışan yüz bulma modelini seçer.
    (det_path, rec_path) döner."""
    if cv2 is None or not hasattr(cv2, "FaceDetectorYN"):
        raise RuntimeError("Yüz tanıma için opencv-python gerekli (pip install --upgrade opencv-python).")
    rec = _download(*MODELS["rec"], log)
    errors = []
    try:
        major = int(cv2.__version__.split(".")[0])
    except ValueError:
        major = 5
    order = ("det_new", "det_old") if major >= 5 else ("det_old", "det_new")
    for key in order:
        try:
            p = _download(*MODELS[key], log)
            _try_detector(p)
            cv2.FaceRecognizerSF.create(rec, "")
            return p, rec
        except Exception as e:
            errors.append(f"{MODELS[key][0]}: {e}")
    raise RuntimeError("Yüz bulma modeli bu OpenCV sürümüyle çalışmadı:\n" + "\n".join(errors))


# ---------------------------------------------------------------------------
# Tek fotoğrafta yüz bulma (işçi işlemlerde çalışır)
# ---------------------------------------------------------------------------

_DET = None
_REC = None


def init_worker(det_path, rec_path):
    global _DET, _REC
    try:
        cv2.setNumThreads(1)
    except Exception:
        pass
    _DET = cv2.FaceDetectorYN.create(det_path, "", (320, 320), SCORE_MIN, 0.3, 5000)
    _REC = cv2.FaceRecognizerSF.create(rec_path, "")


def _load_bgr(path):
    with Image.open(path) as im:
        im.draft("RGB", (DETECT_MAX * 2, DETECT_MAX * 2))
        im = ImageOps.exif_transpose(im).convert("RGB")
        im.thumbnail((DETECT_MAX, DETECT_MAX))
        return np.ascontiguousarray(np.asarray(im)[:, :, ::-1])


def _crop_b64(img, x, y, w, h):
    H, W = img.shape[:2]
    m = 0.35
    cx, cy, s = x + w / 2, y + h / 2, max(w, h) * (1 + 2 * m)
    x0, y0 = int(max(0, cx - s / 2)), int(max(0, cy - s / 2))
    x1, y1 = int(min(W, cx + s / 2)), int(min(H, cy + s / 2))
    crop = img[y0:y1, x0:x1, ::-1]
    if crop.size == 0:
        return ""
    pim = Image.fromarray(np.ascontiguousarray(crop))
    pim.thumbnail((FACE_THUMB, FACE_THUMB))
    buf = io.BytesIO()
    pim.save(buf, "JPEG", quality=80)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def faces_in_file(path):
    """{'faces': [{'e': [128 sayı], 's': güven, 'a': yüz alanı oranı, 't': küçük resim}]}"""
    try:
        img = _load_bgr(path)
        H, W = img.shape[:2]
        _DET.setInputSize((W, H))
        _, found = _DET.detect(img)
        out = []
        if found is not None:
            for f in found:
                x, y, w, h = (float(v) for v in f[:4])
                score = float(f[-1])
                if score < SCORE_MIN or min(w, h) < MIN_FACE:
                    continue
                aligned = _REC.alignCrop(img, f)
                emb = _REC.feature(aligned).flatten().astype(np.float32)
                n = float(np.linalg.norm(emb)) or 1.0
                out.append({"e": [round(float(v), 4) for v in emb / n], "s": round(score, 3),
                            "a": round(w * h / (W * H), 5), "t": _crop_b64(img, x, y, w, h)})
        return {"faces": out}
    except Exception as e:
        return {"error": f"{type(e).__name__}: {e}"[:200]}


# ---------------------------------------------------------------------------
# Kişilere göre gruplama
# ---------------------------------------------------------------------------

def cluster_faces(faces, cluster_sim=CLUSTER_SIM, merge_sim=MERGE_SIM):
    """faces: [(item_idx, emb(np.array 128, normalize), kalite)] -> [[face_no, ...], ...]
    Önce en net yüzler kişi merkezleri olur; her yüz en benzer merkeze katılır,
    sonra birbirine çok benzeyen kişi grupları birleştirilir."""
    if not faces:
        return []
    order = sorted(range(len(faces)), key=lambda k: -faces[k][2])
    E = np.stack([faces[k][1] for k in range(len(faces))]).astype(np.float32)
    sums = []        # her kişinin yüz toplamı (merkez = normalize(toplam))
    cents = np.zeros((0, E.shape[1]), np.float32)
    members = []
    for k in order:
        e = E[k]
        if len(members):
            sims = cents @ e
            j = int(np.argmax(sims))
            if sims[j] >= cluster_sim:
                members[j].append(k)
                sums[j] = sums[j] + e
                cents[j] = sums[j] / (np.linalg.norm(sums[j]) or 1.0)
                continue
        members.append([k])
        sums.append(e.copy())
        cents = np.vstack([cents, e[None, :]])
    # birleştirme turu
    changed = True
    while changed and len(members) > 1:
        changed = False
        S = cents @ cents.T
        np.fill_diagonal(S, -1)
        i, j = np.unravel_index(int(np.argmax(S)), S.shape)
        if S[i, j] >= merge_sim:
            i, j = min(i, j), max(i, j)
            members[i] += members[j]
            sums[i] = sums[i] + sums[j]
            cents[i] = sums[i] / (np.linalg.norm(sums[i]) or 1.0)
            del members[j], sums[j]
            cents = np.delete(cents, j, axis=0)
            changed = True
    return members


def centroid(embs):
    c = np.sum(np.stack(embs), axis=0)
    return c / (np.linalg.norm(c) or 1.0)


# ---------------------------------------------------------------------------
# İsimli kişiler (taranan klasörde saklanır)
# ---------------------------------------------------------------------------

PEOPLE_FILE = ".benzer_bul_kisiler.json"


def load_people(root):
    try:
        with open(os.path.join(root, PEOPLE_FILE), encoding="utf-8") as fh:
            data = json.load(fh)
        return {k: [np.asarray(c, np.float32) for c in v] for k, v in data.items()}
    except Exception:
        return {}


def save_people(root, people):
    try:
        data = {k: [[round(float(x), 4) for x in c] for c in v[-20:]] for k, v in people.items() if v}
        tmp = os.path.join(root, PEOPLE_FILE + ".tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        os.replace(tmp, os.path.join(root, PEOPLE_FILE))
    except OSError:
        pass


def match_name(cent, people, sim=NAME_SIM):
    best, best_s = None, sim
    for name, cs in people.items():
        for c in cs:
            s = float(np.dot(cent, c))
            if s >= best_s:
                best, best_s = name, s
    return best


# ---------------------------------------------------------------------------
# Tarama + gruplama (uygulama bunu çağırır)
# ---------------------------------------------------------------------------

FACE_CACHE = ".benzer_bul_yuzler.json"


class Cancelled(Exception):
    pass


def analyze_faces(root, items, workers, log=print, progress=lambda *a: None,
                  cancel=lambda: False):
    """items: tarama sonucu fotoğraflar (her birinde 'path' ve 'key').
    (groups, meta) döner. meta[gid] = {'title', 'icon', 'type', 'cent', 'name'}"""
    from concurrent.futures import ProcessPoolExecutor, as_completed
    import time

    log("  Yüz tanıma modelleri hazırlanıyor…")
    det_path, rec_path = prepare_models(log)

    cache_path = os.path.join(root, FACE_CACHE)
    try:
        with open(cache_path, encoding="utf-8") as fh:
            cache = json.load(fh)
    except Exception:
        cache = {}

    todo = [i for i, it in enumerate(items) if it["kind"] == "image" and it["key"] not in cache]
    log(f"  {len(items) - len(todo)} fotoğraf daha önce yüz taramasından geçmiş, "
        f"{len(todo)} fotoğraf taranacak…")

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
        t0 = time.time()
        with ProcessPoolExecutor(max_workers=workers, initializer=init_worker,
                                 initargs=(det_path, rec_path)) as ex:
            futs = {ex.submit(faces_in_file, items[i]["path"]): i for i in todo}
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
                    errors.append((items[i]["path"], "yüz: " + r["error"]))
                else:
                    cache[items[i]["key"]] = r
                if n % 200 == 0:
                    save()
                if n % 5 == 0 or n == len(todo):
                    el = time.time() - t0
                    progress("yuz", n, len(todo),
                             f"yüzler aranıyor · hız {n / el:.1f} foto/sn · kalan ≈ "
                             f"{el / n * (len(todo) - n) / 60:.0f} dk")
        save()

    # --- yüzleri topla
    faces = []      # (item_idx, emb, kalite)
    thumbs = []     # yüz küçük resmi
    with_face, without = set(), []
    for i, it in enumerate(items):
        if it["kind"] != "image":
            continue
        r = cache.get(it["key"])
        if r is None:
            continue
        fl = r.get("faces") or []
        if not fl:
            without.append(i)
            continue
        with_face.add(i)
        for fc in fl:
            e = np.asarray(fc["e"], np.float32)
            faces.append((i, e, fc.get("s", 0.9) * (1 + 20 * min(fc.get("a", 0), 0.05))))
            thumbs.append(fc.get("t", ""))
    log(f"  {len(faces)} yüz bulundu, kişilere ayrılıyor…")
    clusters = cluster_faces(faces)

    # --- isimli kişilerle eşleştir, aynı isimleri birleştir
    people = load_people(root)
    persons = {}    # anahtar -> {'faces': [...], 'name': ..}
    anon = 0
    for mem in clusters:
        cent = centroid([faces[k][1] for k in mem])
        name = match_name(cent, people)
        key = ("isim", name) if name else ("anon", anon)
        if not name:
            anon += 1
        p = persons.setdefault(key, {"faces": [], "name": name})
        p["faces"].extend(mem)

    groups, meta = [], []
    singles = []
    plist = []
    for p in persons.values():
        idxs = sorted({faces[k][0] for k in p["faces"]}, key=lambda i: items[i]["path"].lower())
        if len(idxs) < 2 and not p["name"]:
            singles.extend(idxs)
            continue
        best = max(p["faces"], key=lambda k: faces[k][2])
        plist.append((p, idxs, best))
    plist.sort(key=lambda t: (t[0]["name"] is None, -len(t[1])))
    n_anon = 0
    for p, idxs, best in plist:
        if p["name"]:
            title = p["name"]
        else:
            n_anon += 1
            title = f"Kişi {n_anon}"
        groups.append(idxs)
        meta.append({"type": "person", "title": title, "name": p["name"], "icon": thumbs[best],
                     "cent": centroid([faces[k][1] for k in p["faces"]])})
    if singles:
        groups.append(sorted(set(singles), key=lambda i: items[i]["path"].lower()))
        meta.append({"type": "others", "title": "🙂 Tek fotoğrafta görünen yüzler", "name": None,
                     "icon": "", "cent": None})
    if with_face:
        groups.append(sorted(with_face, key=lambda i: items[i]["path"].lower()))
        meta.append({"type": "allfaces", "title": "🖼 Yüz olan tüm fotoğraflar", "name": None,
                     "icon": "", "cent": None})
    if without:
        groups.append(sorted(without, key=lambda i: items[i]["path"].lower()))
        meta.append({"type": "nofaces", "title": "🏞 Yüz olmayan fotoğraflar", "name": None,
                     "icon": "", "cent": None})
    log(f"  {len(plist)} kişi, {len(with_face)} yüzlü ve {len(without)} yüzsüz fotoğraf.")
    return groups, meta, errors
