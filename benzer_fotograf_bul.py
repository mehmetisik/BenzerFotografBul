#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Benzer / Aynı Fotoğraf ve Video Bulucu
======================================
Bir klasörü (alt klasörleriyle birlikte) tarar, fotoğrafları ve videoları
GÖRSEL İÇERİĞİNE göre karşılaştırır (dosya adı/tarih önemli değil) ve
birbirine benzeyenleri gruplar. Sonuçları tarayıcıda açılan bir HTML
raporunda gösterir; orada silinecekleri işaretleyip bir liste indirirsiniz,
sonra bu liste ile dosyalar güvenli bir klasöre TAŞINIR (doğrudan silinmez).

Kurulum (bir kez):
    pip install pillow numpy
    pip install opencv-python      # videolar için (önerilir)
    pip install pillow-heif        # iPhone HEIC fotoğrafları için (isteğe bağlı)

Kullanım:
    python benzer_fotograf_bul.py                      -> klasör yolunu sorar
    python benzer_fotograf_bul.py "D:\\Fotograflar"     -> tarar, rapor açar
    python benzer_fotograf_bul.py "D:\\Fotograflar" --hassasiyet 6
    python benzer_fotograf_bul.py tasi silinecekler.txt -> işaretlileri taşır

Hassasiyet (0-20, varsayılan 8): küçük değer = sadece neredeyse birebir
aynılar; büyük değer = daha gevşek (biraz kırpılmış, filtrelenmiş, farklı
çözünürlükte kaydedilmiş kopyaları da yakalar, ama yanlış eşleşme artar).
"""

import argparse
import base64
import hashlib
import html
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
import webbrowser
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

try:
    import numpy as np
    from PIL import Image, ImageOps
except ImportError:
    print("Gerekli kütüphaneler eksik. Şunu çalıştırın:\n    pip install pillow numpy")
    input("Çıkmak için Enter'a basın...")
    sys.exit(1)

Image.MAX_IMAGE_PIXELS = None

try:
    import pillow_heif  # type: ignore
    pillow_heif.register_heif_opener()
    HEIC_OK = True
except Exception:
    HEIC_OK = False

try:
    import cv2  # type: ignore
    CV2_OK = True
except Exception:
    CV2_OK = False

FFMPEG = shutil.which("ffmpeg")

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".bmp", ".gif", ".tif", ".tiff", ".webp",
             ".heic", ".heif"}
VIDEO_EXT = {".mp4", ".mov", ".avi", ".mkv", ".m4v", ".3gp", ".wmv", ".mts",
             ".m2ts", ".webm", ".mpg", ".mpeg", ".flv"}
VIDEO_FRAMES = (0.10, 0.30, 0.50, 0.70, 0.90)  # videonun hangi noktalarından kare alınacak
THUMB_PX = 360  # önizleme küçük resimlerinin boyutu (uygulamada büyütülebilsin)
CACHE_NAME = ".benzer_bul_onbellek.json"
CACHE_VER = "v2"
REPORT_NAME = "benzer_dosyalar_raporu.html"
MOVE_DIR_NAME = "_SILINECEKLER"

# ----------------------------------------------------------------------------
# Görsel parmak izi (perceptual hash)
# ----------------------------------------------------------------------------

def _dct_matrix(n):
    k = np.arange(n)[:, None]
    i = np.arange(n)[None, :]
    m = np.cos(np.pi * (2 * i + 1) * k / (2 * n))
    m[0, :] *= 1 / np.sqrt(2)
    return m * np.sqrt(2 / n)

_DCT32 = _dct_matrix(32)

def _bits_to_int(bits):
    v = 0
    for b in bits.flatten():
        v = (v << 1) | int(b)
    return v

def hashes_from_pil(img):
    """pHash (DCT tabanlı) + dHash (gradyan tabanlı), her biri 64 bit."""
    g = img.convert("L")
    a32 = np.asarray(g.resize((32, 32), Image.LANCZOS), dtype=np.float64)
    dct = _DCT32 @ a32 @ _DCT32.T
    low = dct[:8, :8]
    med = np.median(low.flatten()[1:])
    ph = _bits_to_int(low > med)
    a9 = np.asarray(g.resize((9, 8), Image.LANCZOS), dtype=np.int16)
    dh = _bits_to_int(a9[:, 1:] > a9[:, :-1])
    return ph, dh

def _thumb_b64(img, size=220):
    im = img.convert("RGB")
    im.thumbnail((size, size))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=70)
    return base64.b64encode(buf.getvalue()).decode("ascii")

# ----------------------------------------------------------------------------
# Dosya işleme (ayrı işlemlerde paralel çalışır)
# ----------------------------------------------------------------------------

def _open_cv2(path):
    # Not: donanım (GPU) hızlandırma bilinçli olarak kapalı; çok sayıda işlemde aynı anda
    # açıldığında bazı ekran kartı sürücülerinde çökmeye yol açabiliyor.
    return cv2.VideoCapture(str(path))

def _video_frames_cv2(path, points=VIDEO_FRAMES):
    cap = _open_cv2(path)
    if not cap.isOpened():
        return [], 0, 0, 0
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    fps = cap.get(cv2.CAP_PROP_FPS) or 0
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
    dur = n / fps if fps > 0 and n > 0 else 0
    frames = []
    for p in points:
        if n > 0:
            cap.set(cv2.CAP_PROP_POS_FRAMES, int(n * p))
        ok, fr = cap.read()
        if ok and fr is not None:
            frames.append(Image.fromarray(cv2.cvtColor(fr, cv2.COLOR_BGR2RGB)))
    cap.release()
    return frames, dur, w, h

def _video_frames_ffmpeg(path, points=VIDEO_FRAMES):
    probe = shutil.which("ffprobe")
    dur, w, h = 0.0, 0, 0
    if probe:
        try:
            out = subprocess.run(
                [probe, "-v", "error", "-select_streams", "v:0",
                 "-show_entries", "stream=width,height:format=duration",
                 "-of", "json", str(path)],
                capture_output=True, timeout=60).stdout
            info = json.loads(out or b"{}")
            dur = float(info.get("format", {}).get("duration", 0) or 0)
            st = (info.get("streams") or [{}])[0]
            w, h = int(st.get("width", 0) or 0), int(st.get("height", 0) or 0)
        except Exception:
            pass
    frames = []
    for p in points:
        try:
            r = subprocess.run(
                [FFMPEG, "-v", "error", "-ss", f"{dur * p:.2f}", "-i", str(path),
                 "-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "-"],
                capture_output=True, timeout=120)
            if r.stdout:
                frames.append(Image.open(io.BytesIO(r.stdout)).convert("RGB"))
        except Exception:
            pass
    return frames, dur, w, h

def _exif_datetime(im):
    """Fotoğraf makinesinin kaydettiği çekim tarihi (epoch saniye) ya da None."""
    try:
        ex = im.getexif()
        val = None
        try:
            val = ex.get_ifd(0x8769).get(36867)  # DateTimeOriginal
        except Exception:
            pass
        val = val or ex.get(306)  # DateTime
        if val:
            val = str(val).strip("\x00 ").replace("-", ":")
            return datetime.strptime(val[:19], "%Y:%m:%d %H:%M:%S").timestamp()
    except Exception:
        pass
    return None

def image_stats(im):
    """Netlik (Laplace varyansı), parlaklık ortalaması ve kontrast (std); 512 piksele küçültülmüş
    gri resimde ölçülür, böylece farklı çözünürlüklerdeki kopyalar karşılaştırılabilir."""
    g = im.convert("L")
    g.thumbnail((512, 512))
    a = np.asarray(g, dtype=np.float32)
    if a.shape[0] < 3 or a.shape[1] < 3:
        return {"sharp": 0.0, "bright": float(a.mean()) if a.size else 0.0, "std": 0.0}
    lap = (4 * a[1:-1, 1:-1] - a[:-2, 1:-1] - a[2:, 1:-1] - a[1:-1, :-2] - a[1:-1, 2:])
    return {"sharp": round(float(lap.var()), 1), "bright": round(float(a.mean()), 1),
            "std": round(float(a.std()), 1)}

# TikTok'tan kaydedilen dosyaların izleri:
# - içerik: TikTok videolarının künyesinde "vid:v0…" kimliği ya da "TikTok" içerik imzası bulunur
# - ad: indirme sitelerinin (ssstik, snaptik…) adları ya da 19 haneli TikTok video numarası
#   ("lv_7…" ile başlayanlar CapCut şablon videolarıdır, TikTok sayılmaz)
_TT_BYTES = ("vid:v", "tiktok", "douyin")
_RE_TT_NAME = re.compile(r"tik[\s_-]?tok|douyin|snaptik|ssstik|musicaldown|tikmate", re.I)
_RE_TT_ID = re.compile(r"(?<!\d)7\d{18}(?!\d)")

# Dosyanın içinde aranan, kaynağını ele veren izler (künye / EXIF / XMP içinde geçer).
# Çok kısa izler (rastgele veride de geçebilecek olanlar) bilinçli olarak yok.
CONTENT_MARKS = ("vid:v", "tiktok", "douyin", "fbmd", "instagram", "whatsapp", "snapchat",
                 "telegram", "pinterest", "capcut", "aigc_info", "picsart", "snapseed", "canva",
                 "inshot", "vsco", "com.android.capture")
_MARK_BYTES = tuple(m.encode() for m in CONTENT_MARKS)


def content_marks(path, kind="video"):
    """Dosyanın içinde geçen kaynak izleri (liste). Videonun başından ve sonundan 1 MB,
    fotoğrafın başından 256 KB okunur (künye bu kısımlardadır)."""
    try:
        n = 1 << 20 if kind == "video" else 1 << 18
        with open(path, "rb") as f:
            blob = f.read(n)
            if kind == "video":
                f.seek(0, 2)
                size = f.tell()
                if size > n:
                    f.seek(max(n, size - n))
                    blob += f.read()
    except OSError:
        return []
    low = blob.lower()
    return [m for m, b in zip(CONTENT_MARKS, _MARK_BYTES) if b in low]


def tiktok_mark(path, kind="video", marks=None):
    """TikTok'tan geldiyse nedenini ('içerik' / 'ad'), gelmediyse '' döner."""
    if marks is None:
        marks = content_marks(path, kind)
    if any(m in marks for m in _TT_BYTES):
        return "içerik"
    name = os.path.basename(path)
    if _RE_TT_NAME.search(path) or (_RE_TT_ID.search(name) and not name.lower().startswith("lv_")):
        return "ad"
    return ""


def process_file(path_str, do_hash=True, do_stats=False):
    """Dosya bilgilerini (çözünürlük, süre, çekim tarihi), istenirse görsel parmak izini ve
    netlik/parlaklık ölçümlerini çıkarır. Hata olursa {'error': ...} döner."""
    path = Path(path_str)
    ext = path.suffix.lower()
    try:
        if ext in IMAGE_EXT:
            with Image.open(path) as im:
                w, h = im.size
                orient = im.getexif().get(0x0112, 1)
                if orient in (5, 6, 7, 8):
                    w, h = h, w
                ex = im.getexif()
                r = {"kind": "image", "w": w, "h": h, "dur": 0, "exif_dt": _exif_datetime(im),
                     "cam": bool(ex.get(271) or ex.get(272)),  # fotoğraf makinesi/telefon bilgisi
                     "mk": content_marks(path_str, "image")}
                r["tt"] = tiktok_mark(path_str, "image", r["mk"])
                if do_hash or do_stats:
                    im.draft(None, (512, 512))  # JPEG'i küçültülmüş çözer: çok daha hızlı
                    im = ImageOps.exif_transpose(im)
                    if do_hash:
                        ph, dh = hashes_from_pil(im)
                        r["ph"], r["dh"] = [ph], [dh]
                    if do_stats:
                        r.update(image_stats(im))
            return r
        if ext in VIDEO_EXT:
            points = VIDEO_FRAMES if do_hash else ()
            if CV2_OK:
                frames, dur, w, h = _video_frames_cv2(path, points)
            elif FFMPEG:
                frames, dur, w, h = _video_frames_ffmpeg(path, points)
            elif do_hash:
                return {"error": "video okuyucu yok (pip install opencv-python)"}
            else:
                frames, dur, w, h = [], 0, 0, 0
            r = {"kind": "video", "w": w, "h": h, "dur": round(dur or 0, 2), "exif_dt": None,
                 "mk": content_marks(path_str, "video")}
            r["tt"] = tiktok_mark(path_str, "video", r["mk"])
            if do_hash:
                if not frames:
                    return {"error": "videodan kare okunamadı"}
                hs = [hashes_from_pil(f) for f in frames]
                r["ph"], r["dh"] = [x[0] for x in hs], [x[1] for x in hs]
            return r
    except Exception as e:
        return {"error": f"{type(e).__name__}: {e}"[:200]}
    return {"error": "desteklenmeyen dosya"}

def make_thumb(path_str, kind):
    path = Path(path_str)
    try:
        if kind == "image":
            with Image.open(path) as im:
                im.draft(None, (640, 640))
                im = ImageOps.exif_transpose(im)
                return _thumb_b64(im, THUMB_PX)
        frames = None
        if CV2_OK:
            frames = _video_frames_cv2(path, (0.5,))[0]
        elif FFMPEG:
            frames = _video_frames_ffmpeg(path, (0.5,))[0]
        if frames:
            return _thumb_b64(frames[0], THUMB_PX)
    except Exception:
        pass
    return ""

# ----------------------------------------------------------------------------
# Tarama, önbellek, karşılaştırma
# ----------------------------------------------------------------------------

def scan(root, videos=True, images=True):
    files = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d != MOVE_DIR_NAME and not d.startswith(".")]
        for fn in filenames:
            ext = os.path.splitext(fn)[1].lower()
            if (images and ext in IMAGE_EXT) or (videos and ext in VIDEO_EXT):
                files.append(os.path.join(dirpath, fn))
    return files

def file_md5(path, chunk=1 << 20):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(chunk), b""):
            h.update(b)
    return h.hexdigest()

def popcount64(x):
    if hasattr(np, "bitwise_count"):
        return np.bitwise_count(x)
    b = x.view(np.uint8).reshape(*x.shape, 8)
    return np.unpackbits(b, axis=-1).sum(axis=-1)

class UnionFind:
    def __init__(self, n):
        self.p = list(range(n))
    def find(self, a):
        while self.p[a] != a:
            self.p[a] = self.p[self.p[a]]
            a = self.p[a]
        return a
    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[rb] = ra

# Eşleştirme ölçütleri
DEFAULT_CRITERIA = {"visual": True, "name": False, "size": False, "date": False,
                    "date_src": "exif", "date_prec": "min", "md5": False, "res": False,
                    "logic": "and", "browse": False}

CRITERIA_LABELS = {"visual": "görsel benzerlik", "name": "aynı ad", "size": "aynı boyut",
                   "date": "aynı tarih", "md5": "birebir aynı içerik", "res": "aynı çözünürlük"}

_NAME_SUFFIXES = [
    r"\s*\(\d+\)$",                              # foto (1)
    r"\s*-\s*(kopya|copy|kopie|copia)(\s*\(\d+\))?$",  # foto - Kopya, foto - Copy (2)
    r"\s+(kopya|copy)(\s*\d+)?$",                # foto copy 2
    r"\s*-\s*\d+$",                              # foto-1 (bazı programlar)
]

def normalize_name(path):
    """'IMG_001 (1).JPG', 'IMG_001 - Kopya.jpeg' -> 'img_001'"""
    import re
    stem = os.path.splitext(os.path.basename(path))[0].lower().strip()
    changed = True
    while changed:
        changed = False
        for pat in _NAME_SUFFIXES:
            new = re.sub(pat, "", stem)
            if new != stem and new:
                stem, changed = new, True
    return stem

# Ana ölçütler kendi başına eşleşme sebebidir; ek koşullar (çözünürlük, tarih) tek başına
# çok geniştir (aynı telefonun binlerce fotoğrafı aynı çözünürlüktedir), bu yüzden
# ana ölçütlerle birlikte HER ZAMAN uyması gereken bir daraltma olarak uygulanır.
MAIN_CRITERIA = ("visual", "md5", "name", "size")
EXTRA_CRITERIA = ("date", "res")

def describe_criteria(c):
    if c.get("browse"):
        return "eşleştirme yok (tüm dosyalar)"
    main = [CRITERIA_LABELS[k] for k in MAIN_CRITERIA if c.get(k)]
    extra = [CRITERIA_LABELS[k] for k in EXTRA_CRITERIA if c.get(k)]
    txt = (" + " if c.get("logic", "and") == "and" else " veya ").join(main)
    if extra:
        txt = (f"({txt}) + " if len(main) > 1 and c.get("logic") == "or" else
               (txt + " + " if txt else "")) + " + ".join(extra)
    return txt

def _date_key(it, c):
    ts = it["mtime"]
    if c.get("date_src") == "exif" and it.get("exif_dt"):
        ts = it["exif_dt"]
    prec = c.get("date_prec", "min")
    if prec == "sec":
        return int(ts)
    if prec == "min":
        return int(ts // 60)
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d")

def _md5_key(items, i, md5cache, size_count):
    it = items[i]
    if size_count[it["size"]] < 2:
        return ("tek", i)  # boyutu eşsiz: kimseyle birebir aynı olamaz
    if i not in md5cache:
        try:
            md5cache[i] = file_md5(it["path"])
        except OSError:
            md5cache[i] = ("hata", i)
    return md5cache[i]

def _visual_pairs(items, idxs, threshold):
    """idxs içinde görsel olarak benzer (i, j) çiftlerini üretir."""
    dthr = threshold + 4
    img = [i for i in idxs if items[i]["kind"] == "image" and items[i].get("ph")]
    if len(img) > 1:
        ph = np.array([items[i]["ph"][0] for i in img], dtype=np.uint64)
        dh = np.array([items[i]["dh"][0] for i in img], dtype=np.uint64)
        for a in range(len(img) - 1):
            dp = popcount64(ph[a + 1:] ^ ph[a])
            dd = popcount64(dh[a + 1:] ^ dh[a])
            for h in np.nonzero((dp <= threshold) & (dd <= dthr))[0]:
                yield img[a], img[a + 1 + int(h)]
    vid = [i for i in idxs if items[i]["kind"] == "video"
           and len(items[i].get("ph") or []) == len(VIDEO_FRAMES)]
    if len(vid) > 1:
        vp = np.array([items[i]["ph"] for i in vid], dtype=np.uint64)
        durs = np.array([items[i]["dur"] for i in vid], dtype=np.float64)
        for a in range(len(vid) - 1):
            d = popcount64(vp[a + 1:] ^ vp[a]).mean(axis=1)
            dur_ok = np.abs(durs[a + 1:] - durs[a]) <= np.maximum(2.0, 0.05 * durs[a])
            for h in np.nonzero((d <= threshold) & dur_ok)[0]:
                yield vid[a], vid[a + 1 + int(h)]

def browse_groups(items, chunk=200):
    """Eşleştirme yapmadan: dosyaları klasör klasör gruplar (büyük klasörler parçalara bölünür)."""
    by_dir = {}
    for i in sorted(range(len(items)), key=lambda i: items[i]["path"].lower()):
        by_dir.setdefault(os.path.dirname(items[i]["path"]), []).append(i)
    groups = []
    for d in sorted(by_dir, key=str.lower):
        idxs = by_dir[d]
        for k in range(0, len(idxs), chunk):
            groups.append(idxs[k:k + chunk])
    return groups

def find_groups(items, threshold, criteria=None):
    """Seçili ölçütlere göre eşleşen dosyaları gruplar -> [[indeks, ...], ...]
    logic='and': seçili ölçütlerin HEPSİ uymalı; 'or': herhangi biri yeterli.
    Fotoğraflar ile videolar hiçbir zaman eşleştirilmez."""
    c = {**DEFAULT_CRITERIA, **(criteria or {})}
    n = len(items)
    uf = UnionFind(n)
    md5cache = {}
    size_count = {}
    for it in items:
        size_count[it["size"]] = size_count.get(it["size"], 0) + 1

    main_fns, extra_fns = [], []
    if c["md5"]:
        main_fns.append(lambda i: _md5_key(items, i, md5cache, size_count))
    if c["name"]:
        main_fns.append(lambda i: normalize_name(items[i]["path"]))
    if c["size"]:
        main_fns.append(lambda i: items[i]["size"])
    if c["date"]:
        extra_fns.append(lambda i: _date_key(items[i], c))
    if c["res"]:
        extra_fns.append(lambda i: (items[i]["w"], items[i]["h"]) if items[i]["w"] else ("?", i))

    def buckets(fns, idxs):
        b = {}
        for i in idxs:
            b.setdefault((items[i]["kind"],) + tuple(f(i) for f in fns), []).append(i)
        return [v for v in b.values() if len(v) > 1]

    # 1) ek koşullar (tür + tarih + çözünürlük) her zaman aynı olmalı -> ön bölmeler
    parts = buckets(extra_fns, range(n))
    has_main = bool(main_fns) or c["visual"]
    for part in parts:
        if not has_main:
            # sadece ek koşul seçilmiş: bölme aynen grup olur
            for j in part[1:]:
                uf.union(part[0], j)
            continue
        if c["logic"] == "or":
            for f in main_fns:
                for bk in buckets([f], part):
                    for j in bk[1:]:
                        uf.union(bk[0], j)
            if c["visual"]:
                for a_, b_ in _visual_pairs(items, part, threshold):
                    uf.union(a_, b_)
        else:
            cand = buckets(main_fns, part) if main_fns else [part]
            for bk in cand:
                if c["visual"]:
                    for a_, b_ in _visual_pairs(items, bk, threshold):
                        uf.union(a_, b_)
                else:
                    for j in bk[1:]:
                        uf.union(bk[0], j)

    groups = {}
    for i in range(n):
        groups.setdefault(uf.find(i), []).append(i)
    groups = [g for g in groups.values() if len(g) > 1]

    # "birebir aynı" etiketi: gruptaki tüm dosyaların içeriği aynı mı?
    for g in groups:
        exact = len({items[i]["size"] for i in g}) == 1 and \
            len({_md5_key(items, i, md5cache, size_count) for i in g}) == 1
        for i in g:
            items[i]["exact"] = exact
    return groups

def best_index(items, group):
    """Saklanması önerilen dosya.
    Önce en yüksek çözünürlüğe yakın olanlar (WhatsApp gibi küçültülmüş kopyalar elenir),
    bunların arasından EN NET olan; eşitlikte en büyük dosya, sonra en eski."""
    maxpix = max(items[i]["w"] * items[i]["h"] for i in group)
    cands = [i for i in group if items[i]["w"] * items[i]["h"] >= 0.9 * maxpix] or list(group)
    return max(cands, key=lambda i: (items[i].get("sharp") or 0, items[i]["size"],
                                     -items[i]["mtime"]))

# ----------------------------------------------------------------------------
# HTML rapor
# ----------------------------------------------------------------------------

def human_size(b):
    for u in ("B", "KB", "MB", "GB"):
        if b < 1024:
            return f"{b:.0f} {u}" if u == "B" else f"{b:.1f} {u}"
        b /= 1024
    return f"{b:.1f} TB"

def build_report(root, items, groups, errors, out_path):
    root = Path(root)
    total_dupes = sum(len(g) - 1 for g in groups)
    saved = 0
    blocks = []
    for gi, g in enumerate(groups, 1):
        keep = best_index(items, g)
        g = [keep] + [i for i in g if i != keep]
        exact = all(items[i].get("exact") for i in g)
        cards = []
        for i in g:
            it = items[i]
            p = Path(it["path"])
            try:
                rel = str(p.relative_to(root))
            except ValueError:
                rel = str(p)
            if i != keep:
                saved += it["size"]
            dims = f'{it["w"]}×{it["h"]}' if it["w"] else "?"
            if it["kind"] == "video":
                dims += f' · {it["dur"]:.0f} sn'
            date = datetime.fromtimestamp(it["mtime"]).strftime("%d.%m.%Y %H:%M")
            thumb = (f'<img src="data:image/jpeg;base64,{it["thumb"]}" loading="lazy">'
                     if it.get("thumb") else '<div class="noimg">önizleme yok</div>')
            badge = '<span class="vid">VİDEO</span>' if it["kind"] == "video" else ""
            cards.append(f'''
<label class="card {'keep' if i == keep else ''}">
  <a href="{html.escape(p.as_uri())}" target="_blank" title="Dosyayı aç">{thumb}{badge}</a>
  <div class="meta">
    <div class="name" title="{html.escape(rel)}">{html.escape(rel)}</div>
    <div>{dims} · {human_size(it["size"])}</div>
    <div>{date}</div>
  </div>
  <div class="chk"><input type="checkbox" data-path="{html.escape(str(p))}"
     data-size="{it["size"]}" {'' if i == keep else 'checked'}> sil</div>
  {'<div class="tag">ÖNERİLEN: SAKLA</div>' if i == keep else ''}
</label>''')
        blocks.append(f'''
<section class="group">
  <h3>Grup {gi} · {len(g)} dosya {'<span class="exact">birebir aynı</span>' if exact else '<span class="sim">görsel olarak benzer</span>'}</h3>
  <div class="cards">{"".join(cards)}</div>
</section>''')

    err_html = ""
    if errors:
        rows = "".join(f"<li>{html.escape(p)} — {html.escape(e)}</li>" for p, e in errors[:500])
        err_html = f'<details><summary>Okunamayan {len(errors)} dosya</summary><ul>{rows}</ul></details>'

    page = f'''<!DOCTYPE html>
<html lang="tr"><head><meta charset="utf-8">
<title>Benzer Dosyalar Raporu</title>
<style>
 body{{font-family:Segoe UI,Arial,sans-serif;margin:0;background:#f4f4f6;color:#222}}
 header{{position:sticky;top:0;background:#1f2937;color:#fff;padding:12px 20px;z-index:5;
        display:flex;flex-wrap:wrap;gap:12px;align-items:center}}
 header b{{font-size:18px}} header .stat{{opacity:.85}}
 button{{background:#2563eb;color:#fff;border:0;border-radius:6px;padding:8px 14px;cursor:pointer;font-size:14px}}
 button.sec{{background:#4b5563}}
 main{{padding:16px 20px}}
 .group{{background:#fff;border-radius:10px;padding:10px 14px;margin-bottom:14px;box-shadow:0 1px 3px #0001}}
 .group h3{{margin:4px 0 10px;font-size:15px}}
 .exact{{background:#dcfce7;color:#166534;padding:2px 8px;border-radius:10px;font-size:12px;margin-left:6px}}
 .sim{{background:#fef3c7;color:#92400e;padding:2px 8px;border-radius:10px;font-size:12px;margin-left:6px}}
 .cards{{display:flex;flex-wrap:wrap;gap:12px}}
 .card{{width:230px;border:2px solid #e5e7eb;border-radius:8px;padding:6px;position:relative;cursor:pointer;background:#fafafa}}
 .card.keep{{border-color:#16a34a}}
 .card.marked{{border-color:#dc2626;background:#fef2f2}}
 .card a{{display:block;position:relative}}
 .card img{{width:100%;height:170px;object-fit:contain;background:#eee;border-radius:4px}}
 .noimg{{height:170px;display:flex;align-items:center;justify-content:center;background:#eee;color:#888}}
 .vid{{position:absolute;top:6px;left:6px;background:#000a;color:#fff;font-size:11px;padding:2px 6px;border-radius:4px}}
 .meta{{font-size:12px;color:#444;margin-top:4px;line-height:1.5}}
 .name{{font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}}
 .chk{{font-size:13px;margin-top:4px;color:#b91c1c;font-weight:600}}
 .tag{{position:absolute;top:10px;right:10px;background:#16a34a;color:#fff;font-size:10px;padding:2px 6px;border-radius:4px}}
 details{{background:#fff;padding:10px;border-radius:8px}}
 .help{{background:#eff6ff;border:1px solid #bfdbfe;padding:10px 14px;border-radius:8px;margin-bottom:14px;font-size:14px;line-height:1.6}}
 code{{background:#e5e7eb;padding:1px 5px;border-radius:4px}}
</style></head><body>
<header>
  <b>Benzer Dosyalar</b>
  <span class="stat">{len(items)} dosya tarandı · {len(groups)} grup · {total_dupes} fazla kopya · önerilene göre kazanç ≈ {human_size(saved)}</span>
  <span class="stat" id="selinfo"></span>
  <span style="flex:1"></span>
  <button class="sec" onclick="setAll(false)">Tüm işaretleri kaldır</button>
  <button class="sec" onclick="suggest()">Önerilene dön</button>
  <button onclick="download()">Silinecekler listesini indir</button>
</header>
<main>
<div class="help">
 Her grupta <b>yeşil çerçeveli</b> dosya saklanması önerilendir (en yüksek çözünürlük / en büyük dosya).
 Diğerleri <b>"sil"</b> olarak işaretli gelir; kartın üzerine tıklayarak işareti değiştirebilir, resme tıklayarak
 dosyayı açabilirsiniz. Bitirince <b>"Silinecekler listesini indir"</b> deyin, sonra programı tekrar açıp
 <b>"Silinecekler listesini uygula"</b> düğmesiyle indirdiğiniz <code>silinecekler.txt</code> dosyasını seçin
 (ya da dosyayı programın simgesinin üzerine sürükleyip bırakın).<br>
 Dosyalar silinmez, taranan klasördeki <code>{MOVE_DIR_NAME}</code> klasörüne taşınır; kontrol ettikten sonra o klasörü siz silersiniz.
</div>
{"".join(blocks) if blocks else "<p>Benzer dosya bulunamadı. 🎉</p>"}
{err_html}
</main>
<script>
const ROOT = {json.dumps(str(root))};
const boxes = [...document.querySelectorAll('input[type=checkbox]')];
const initial = boxes.map(b => b.checked);
function refresh(){{
  let n=0,s=0;
  boxes.forEach(b=>{{ b.closest('.card').classList.toggle('marked', b.checked);
    if(b.checked){{n++; s+= +b.dataset.size;}} }});
  const gb = s/1024/1024;
  document.getElementById('selinfo').textContent =
    `· seçili: ${{n}} dosya (${{gb>=1024?(gb/1024).toFixed(2)+' GB':gb.toFixed(1)+' MB'}})`;
}}
function setAll(v){{ boxes.forEach(b=>b.checked=v); refresh(); }}
function suggest(){{ boxes.forEach((b,i)=>b.checked=initial[i]); refresh(); }}
boxes.forEach(b=>b.addEventListener('change',refresh));
document.querySelectorAll('.card a').forEach(a=>a.addEventListener('click',e=>e.stopPropagation()));
function download(){{
  const sel = boxes.filter(b=>b.checked).map(b=>b.dataset.path);
  if(!sel.length){{ alert('Hiç dosya seçili değil.'); return; }}
  const txt = '# ROOT\\t'+ROOT+'\\n' + sel.join('\\n') + '\\n';
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([txt],{{type:'text/plain;charset=utf-8'}}));
  a.download = 'silinecekler.txt'; a.click();
}}
refresh();
</script>
</body></html>'''
    Path(out_path).write_text(page, encoding="utf-8")

# ----------------------------------------------------------------------------
# Ana akış
# ----------------------------------------------------------------------------

def save_cache(cache_path, cache):
    tmp = cache_path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(cache, fh)
        os.replace(tmp, cache_path)
    except OSError:
        pass

def _console_progress(stage, n, total, extra=""):
    print(f"   {n}/{total}  {extra}      ", end="\r" if n < total else "\n")

class Cancelled(Exception):
    pass

def analyze(root, threshold, workers, videos=True, log=print, progress=_console_progress,
            cancel=lambda: False, images=True, criteria=None, thumbs=True):
    """Taramanın tamamı. (items, groups, errors) döner; arayüz ve konsol ortak kullanır."""
    root = os.path.abspath(root)
    if not os.path.isdir(root):
        raise FileNotFoundError(f"Klasör bulunamadı: {root}")
    log(f"\nKlasör taranıyor: {root}")
    if videos and not CV2_OK and not FFMPEG:
        log("  ! Uyarı: opencv-python yok, videolar atlanacak  (pip install opencv-python)")
    if images and not HEIC_OK:
        log("  ! Bilgi: HEIC (iPhone) fotoğrafları için: pip install pillow-heif")
    paths = scan(root, videos, images)
    nvid = sum(1 for p in paths if os.path.splitext(p)[1].lower() in VIDEO_EXT)
    log(f"  {len(paths) - nvid} fotoğraf, {nvid} video bulundu."
          + ("" if videos else " (videolar atlandı)") + ("" if images else " (fotoğraflar atlandı)"))
    if not paths:
        return [], [], []
    crit = {**DEFAULT_CRITERIA, **(criteria or {})}
    need_hash = bool(crit["visual"]) and not crit["browse"]
    # netlik/parlaklık: eşleştirmede "en net"i önermek ve kötü fotoğrafları bulmak için
    need_stats = (not crit["browse"]) or bool(crit.get("stats"))
    log(f"  Eşleştirme: {describe_criteria(crit)}")

    cache_path = os.path.join(root, CACHE_NAME)
    cache = {}
    if os.path.exists(cache_path):
        try:
            cache = json.load(open(cache_path, encoding="utf-8"))
        except Exception:
            cache = {}

    items, errors, todo = [], [], []
    stats = {}
    for p in paths:
        try:
            st = os.stat(p)
        except OSError as e:
            errors.append((p, str(e)))
            continue
        stats[p] = st
        key = f"{CACHE_VER}|{p}|{st.st_size}|{int(st.st_mtime)}"
        c = cache.get(key)
        is_img = os.path.splitext(p)[1].lower() in IMAGE_EXT
        if (c and "error" not in c and "exif_dt" in c and "mk" in c and ("ph" in c or not need_hash)
                and ("sharp" in c or not need_stats or not is_img) and ("cam" in c or not is_img)):
            items.append({**c, "path": p, "size": st.st_size, "mtime": st.st_mtime, "key": key})
        else:
            # önbellekte olanlar tekrar hesaplanmaz, sadece eksik bilgiler okunur
            todo.append((p, key, need_hash and not (c and "ph" in c),
                         need_stats and is_img and not (c and "sharp" in c)))

    # önce fotoğraflar (hızlı), sonra videolar (yavaş)
    todo.sort(key=lambda t: (t[2], os.path.splitext(t[0])[1].lower() in VIDEO_EXT))
    log(f"  {len(items)} dosya daha önce taranmış (önbellek), {len(todo)} dosya analiz edilecek...")
    log("  İpucu: pencereyi kapatırsanız ilerleme kaydedilir, tekrar açınca kaldığı yerden devam eder.")
    t0 = time.time()
    if todo:
        with ProcessPoolExecutor(max_workers=workers) as ex:
            futs = {ex.submit(process_file, p, h, sd): (p, k) for p, k, h, sd in todo}
            for n, fut in enumerate(as_completed(futs), 1):
                if cancel():
                    for f in futs:
                        f.cancel()
                    save_cache(cache_path, cache)
                    raise Cancelled()
                p, key = futs[fut]
                try:
                    r = fut.result()
                except Exception as e:
                    r = {"error": str(e)}
                if "error" in r:
                    errors.append((p, r["error"]))
                else:
                    old = cache.get(key) or {}
                    if "error" not in old:
                        if "ph" in old and "ph" not in r:
                            r["ph"], r["dh"] = old["ph"], old["dh"]
                        for k2 in ("sharp", "bright", "std"):
                            if k2 in old and k2 not in r:
                                r[k2] = old[k2]
                    cache[key] = r
                    st = stats[p]
                    items.append({**r, "path": p, "size": st.st_size, "mtime": st.st_mtime, "key": key})
                if n % 300 == 0:
                    save_cache(cache_path, cache)
                if n % 10 == 0 or n == len(todo):
                    el = time.time() - t0
                    eta = el / n * (len(todo) - n)
                    kind = "video" if os.path.splitext(p)[1].lower() in VIDEO_EXT else "fotoğraf"
                    progress("analiz", n, len(todo), f"şu an: {kind}lar  ·  hız {n/el:.1f} dosya/sn"
                             f"  ·  kalan ≈ {eta/60:.0f} dk")
        # artık var olmayan dosyaların kayıtlarını temizle (taranmayan türlere dokunma)
        current = {it["path"]: it["key"] for it in items}
        def keep(k):
            try:
                kp = k.split("|", 1)[1].rsplit("|", 2)[0]
            except IndexError:
                return False
            return current[kp] == k if kp in current else os.path.exists(kp)
        cache = {k: v for k, v in cache.items() if keep(k)}
        save_cache(cache_path, cache)

    log("  Eşleşmeler hesaplanıyor...")
    for it in items:
        it["exact"] = False
    if crit["browse"]:
        groups = browse_groups(items)
    else:
        groups = find_groups(items, threshold, crit)
        groups.sort(key=lambda g: -sum(items[i]["size"] for i in g))

    # çok büyük gruplarda sadece ilk kısmın önizlemesi hazırlanır (gerisi gösterilirken yüklenir)
    need = [i for g in groups for i in g[:150]] if thumbs else []
    log(f"  {len(groups)} grup bulundu, önizlemeler hazırlanıyor ({len(need)} dosya)...")
    if need:
        with ProcessPoolExecutor(max_workers=workers) as ex:
            futs = {ex.submit(make_thumb, items[i]["path"], items[i]["kind"]): i for i in need}
            for n, fut in enumerate(as_completed(futs), 1):
                try:
                    items[futs[fut]]["thumb"] = fut.result()
                except Exception:
                    items[futs[fut]]["thumb"] = ""
                if n % 10 == 0 or n == len(need):
                    progress("onizleme", n, len(need), "önizlemeler")

    return items, groups, errors

def run_scan(root, threshold, workers, open_browser=True, videos=True):
    try:
        items, groups, errors = analyze(root, threshold, workers, videos)
    except FileNotFoundError as e:
        print(e)
        return 1
    if not items:
        return 0
    root = os.path.abspath(root)
    out = os.path.join(root, REPORT_NAME)
    build_report(root, items, groups, errors, out)
    print(f"\nRapor hazır: {out}")
    if open_browser:
        webbrowser.open(Path(out).as_uri())
    return 0

def run_move(list_file, confirm=None):
    lines = Path(list_file).read_text(encoding="utf-8").splitlines()
    root = None
    files = []
    for ln in lines:
        if ln.startswith("# ROOT\t"):
            root = ln.split("\t", 1)[1]
        elif ln.strip() and not ln.startswith("#"):
            files.append(ln.strip())
    if not root or not files:
        print("Liste boş ya da geçersiz.")
        return 1
    dest_root = os.path.join(root, MOVE_DIR_NAME)
    print(f"{len(files)} dosya şuraya taşınacak:\n  {dest_root}")
    if confirm is not None:
        ok = confirm(f"{len(files)} dosya şu klasöre taşınacak (silinmeyecek):\n\n{dest_root}\n\nDevam edilsin mi?")
    else:
        ok = input("Devam edilsin mi? (e/h): ").strip().lower() in ("e", "evet", "y", "yes")
    if not ok:
        print("İptal edildi.")
        return 0
    moved, fail = 0, 0
    log = []
    for f in files:
        try:
            rel = os.path.relpath(f, root)
            if rel.startswith(".."):
                rel = os.path.basename(f)
            dest = os.path.join(dest_root, rel)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            base, ext = os.path.splitext(dest)
            k = 1
            while os.path.exists(dest):
                dest = f"{base}_{k}{ext}"
                k += 1
            shutil.move(f, dest)
            log.append(f"{f}\t->\t{dest}")
            moved += 1
        except Exception as e:
            print(f"  ! Taşınamadı: {f} ({e})")
            fail += 1
    if log:
        with open(os.path.join(dest_root, "tasima_kaydi.txt"), "a", encoding="utf-8") as fh:
            fh.write("\n".join(log) + "\n")
    print(f"\nBitti: {moved} dosya taşındı, {fail} hata.")
    print(f"Kontrol ettikten sonra '{dest_root}' klasörünü silebilirsiniz.")
    print("Geri almak isterseniz eski konumlar 'tasima_kaydi.txt' içinde.")
    return 0

def pause(msg="\nBu pencereyi kapatmak için Enter'a basın..."):
    try:
        input(msg)
    except EOFError:
        pass

def launcher():
    """Çift tıklayınca açılan küçük pencere."""
    import tkinter as tk
    from tkinter import filedialog, messagebox

    choice = {}
    win = tk.Tk()
    win.title("Benzer Fotoğraf ve Video Bulucu")
    win.resizable(False, False)
    pad = {"padx": 16, "pady": 6}
    tk.Label(win, text="Benzer Fotoğraf ve Video Bulucu", font=("Segoe UI", 14, "bold")).pack(**pad)
    tk.Label(win, justify="left", font=("Segoe UI", 10), text=(
        "1) 'Klasörü tara' ile fotoğraf klasörünüzü seçin.\n"
        "2) Açılan raporda silinecekleri işaretleyip listeyi indirin.\n"
        "3) 'Silinecekler listesini uygula' ile o listeyi seçin.\n"
        "    Dosyalar silinmez, _SILINECEKLER klasörüne taşınır.")).pack(**pad)
    fr = tk.Frame(win); fr.pack(**pad)
    tk.Label(fr, text="Hassasiyet:", font=("Segoe UI", 10)).pack(side="left")
    sens = tk.Scale(fr, from_=2, to=16, orient="horizontal", length=220)
    sens.set(8); sens.pack(side="left")
    tk.Label(win, text="(düşük = sadece neredeyse aynılar, yüksek = daha gevşek)",
             font=("Segoe UI", 8), fg="#666").pack()

    vid = tk.BooleanVar(value=True)
    tk.Checkbutton(win, text="Videoları da tara (videolar fotoğraflardan çok daha yavaştır)",
                   variable=vid, font=("Segoe UI", 9)).pack(padx=16, pady=(8, 0))

    def pick(action):
        choice["action"] = action
        choice["sens"] = sens.get()
        choice["videos"] = vid.get()
        win.destroy()

    tk.Button(win, text="📁  Klasörü tara", font=("Segoe UI", 11), width=32,
              command=lambda: pick("scan")).pack(padx=16, pady=(12, 4))
    tk.Button(win, text="🗑  Silinecekler listesini uygula", font=("Segoe UI", 11), width=32,
              command=lambda: pick("move")).pack(padx=16, pady=(4, 16))
    win.mainloop()

    action = choice.get("action")
    if not action:
        return 0
    hidden = tk.Tk(); hidden.withdraw(); hidden.attributes("-topmost", True)
    if action == "scan":
        folder = filedialog.askdirectory(parent=hidden, title="Taranacak fotoğraf klasörünü seçin")
        hidden.destroy()
        if not folder:
            return 0
        rc = run_scan(folder, choice["sens"], max(1, (os.cpu_count() or 2) - 1), True,
                      choice["videos"])
        print("\nRapor tarayıcıda açıldı. Silinecekleri işaretleyip listeyi indirin,")
        print("sonra programı tekrar açıp 'Silinecekler listesini uygula' deyin.")
        pause()
        return rc
    lst = filedialog.askopenfilename(parent=hidden, title="İndirdiğiniz silinecekler.txt dosyasını seçin",
                                     filetypes=[("Liste", "*.txt"), ("Tümü", "*.*")])
    if not lst:
        hidden.destroy()
        return 0
    rc = run_move(lst, confirm=lambda msg: messagebox.askyesno("Onay", msg, parent=hidden))
    messagebox.showinfo("Bitti", "İşlem tamamlandı. Ayrıntılar siyah pencerede.", parent=hidden)
    hidden.destroy()
    pause()
    return rc

def main():
    args = sys.argv[1:]
    if not args:
        try:
            return launcher()
        except Exception as e:  # tkinter yoksa konsol moduna düş
            print(f"(Pencere açılamadı: {e}) Konsol modunda devam ediliyor.")
            folder = input("Taranacak klasörün yolunu yapıştırın: ").strip().strip('"')
            rc = run_scan(folder, 8, max(1, (os.cpu_count() or 2) - 1), True)
            pause()
            return rc
    if args[0] == "tasi":
        if len(args) < 2:
            print("Kullanım: python benzer_fotograf_bul.py tasi silinecekler.txt")
            return 1
        return run_move(args[1])
    if len(args) == 1 and args[0].lower().endswith(".txt") and os.path.isfile(args[0]):
        rc = run_move(args[0])  # .txt dosyası programın üzerine sürüklendi
        pause()
        return rc

    ap = argparse.ArgumentParser(description="Görsel olarak benzer fotoğraf/videoları bulur.")
    ap.add_argument("klasor", help="Taranacak ana klasör")
    ap.add_argument("--hassasiyet", type=int, default=8,
                    help="0-20 arası. Küçük = sadece neredeyse aynılar (varsayılan 8)")
    ap.add_argument("--islemci", type=int, default=max(1, (os.cpu_count() or 2) - 1),
                    help="Aynı anda kullanılacak işlemci çekirdeği sayısı")
    ap.add_argument("--tarayici-acma", action="store_true", help="Raporu otomatik açma")
    ap.add_argument("--video-yok", action="store_true", help="Videoları tarama")
    a = ap.parse_args(args)
    return run_scan(a.klasor, a.hassasiyet, a.islemci, not a.tarayici_acma, not a.video_yok)

if __name__ == "__main__":
    import multiprocessing
    multiprocessing.freeze_support()  # .exe olarak paketlendiğinde gerekli
    sys.exit(main())
