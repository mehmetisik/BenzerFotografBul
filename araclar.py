# -*- coding: utf-8 -*-
"""
Dosya araçları (arayüzden bağımsız, test edilebilir):
- Geri alınabilir silme (önce gizli bir "çöp" klasörüne, program kapanırken Geri Dönüşüm Kutusu'na)
- Tarihe göre klasörlere ayırma, toplu yeniden adlandırma
- Kayıpsıza yakın döndürme (yedekli, geri alınabilir)
- Kötü fotoğrafları sınıflandırma
- İki klasörü karşılaştırma
"""

import json
import os
import re
import shutil
import uuid
from datetime import datetime, timedelta

from PIL import Image, ImageOps

import benzer_fotograf_bul as core

# ---------------------------------------------------------------------------
# Geri alınabilir silme: "çöp" klasörü
# ---------------------------------------------------------------------------

STAGE_DIR = ".benzer_bul_cop"      # nokta ile başladığı için taramalarda atlanır
STAGE_LOG = "kayit.json"


def stage_dir(root):
    return os.path.join(root, STAGE_DIR)


def _read_log(root):
    try:
        with open(os.path.join(stage_dir(root), STAGE_LOG), encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return {}


def _write_log(root, log):
    d = stage_dir(root)
    os.makedirs(d, exist_ok=True)
    tmp = os.path.join(d, STAGE_LOG + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(log, fh, ensure_ascii=False)
    os.replace(tmp, os.path.join(d, STAGE_LOG))


def stage_file(path, root):
    """Dosyayı çöp klasörüne taşır (anında, aynı diskte). Çöp klasöründeki yolu döner.
    Aynı diskte değilse OSError fırlatır (o zaman doğrudan Geri Dönüşüm Kutusu kullanılır)."""
    d = stage_dir(root)
    os.makedirs(d, exist_ok=True)
    if os.name == "nt":
        try:  # klasörü Gezgin'de gizle
            import ctypes
            ctypes.windll.kernel32.SetFileAttributesW(d, 0x02)
        except Exception:
            pass
    staged = os.path.join(d, f"{uuid.uuid4().hex[:12]}__{os.path.basename(path)}")
    os.rename(path, staged)  # farklı diskte hata verir (bilinçli)
    log = _read_log(root)
    log[os.path.basename(staged)] = path
    try:
        _write_log(root, log)
    except OSError:
        pass  # dosya zaten taşındı; kayıt yazılamasa da geri alma bilgisi arayüzde tutulur
    return staged


def unique_path(path):
    if not os.path.exists(path):
        return path
    base, ext = os.path.splitext(path)
    k = 2
    while os.path.exists(f"{base} ({k}){ext}"):
        k += 1
    return f"{base} ({k}){ext}"


def restore_file(staged, original, root):
    """Çöp klasöründeki dosyayı eski yerine geri koyar. Geri konduğu yolu döner."""
    os.makedirs(os.path.dirname(original), exist_ok=True)
    dest = unique_path(original)
    os.rename(staged, dest)
    log = _read_log(root)
    log.pop(os.path.basename(staged), None)
    try:
        _write_log(root, log)
    except OSError:
        pass
    return dest


def staged_files(root):
    d = stage_dir(root)
    if not os.path.isdir(d):
        return []
    return [os.path.join(d, f) for f in os.listdir(d) if f not in (STAGE_LOG, STAGE_LOG + ".tmp")]


def flush_stage(root, trash_fn, progress=lambda n, t: None):
    """Çöp klasöründeki her şeyi Geri Dönüşüm Kutusu'na gönderir (trash_fn ile)."""
    files = staged_files(root)
    log = _read_log(root)
    failed = 0
    for n, f in enumerate(files, 1):
        if "__yedek__" in os.path.basename(f):  # döndürme yedeği: asıl dosya zaten yerinde
            try:
                os.remove(f)
            except OSError:
                failed += 1
            progress(n, len(files))
            continue
        # Geri Dönüşüm Kutusu'nda orijinal adıyla görünsün diye önce adını düzelt
        orig = log.get(os.path.basename(f))
        target = f
        if orig:
            nice = unique_path(os.path.join(os.path.dirname(f), os.path.basename(orig)))
            try:
                os.rename(f, nice)
                target = nice
            except OSError:
                pass
        if not trash_fn(target):
            failed += 1
        progress(n, len(files))
    if not staged_files(root):
        shutil.rmtree(stage_dir(root), ignore_errors=True)
    return failed


# ---------------------------------------------------------------------------
# Tarih bulma
# ---------------------------------------------------------------------------

AYLAR = ["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül",
         "Ekim", "Kasım", "Aralık"]

_RE_DT = re.compile(r"(?<!\d)((?:19|20)\d{2})[-_.]?(0[1-9]|1[0-2])[-_.]?(0[1-9]|[12]\d|3[01])"
                    r"(?:[ _T.-]?([01]\d|2[0-3])[-_.:]?([0-5]\d)[-_.:]?([0-5]\d))?(?!\d)")


def date_from_name(name):
    m = _RE_DT.search(os.path.basename(name))
    if not m:
        return None
    y, mo, d, hh, mm, ss = m.groups()
    try:
        return datetime(int(y), int(mo), int(d), int(hh or 0), int(mm or 0), int(ss or 0))
    except ValueError:
        return None


def date_of(path, exif_ts=None):
    """(tarih, kaynak) — önce çekim tarihi (EXIF), sonra dosya adındaki tarih, sonra dosya tarihi."""
    if exif_ts:
        return datetime.fromtimestamp(exif_ts), "çekim"
    if exif_ts is None and os.path.splitext(path)[1].lower() in core.IMAGE_EXT:
        try:
            with Image.open(path) as im:
                ts = core._exif_datetime(im)
            if ts:
                return datetime.fromtimestamp(ts), "çekim"
        except Exception:
            pass
    d = date_from_name(path)
    if d:
        return d, "ad"
    return datetime.fromtimestamp(os.path.getmtime(path)), "dosya"


# ---------------------------------------------------------------------------
# Tarihe göre klasörlere ayırma / toplu yeniden adlandırma (önce plan, sonra uygula)
# ---------------------------------------------------------------------------

GUNLER = ["Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar"]


def _week_range(dt, sep="–"):
    s = (dt - timedelta(days=dt.weekday())).date()
    e = s + timedelta(days=6)
    if s.month == e.month:
        return f"{s.day:02d}{sep}{e.day:02d} {AYLAR[e.month - 1]}"
    return f"{s.day:02d} {AYLAR[s.month - 1]} {sep} {e.day:02d} {AYLAR[e.month - 1]}"


def item_date(it):
    """Listedeki bir dosyanın tarihi (dosyayı açmadan): çekim tarihi, yoksa addaki tarih,
    yoksa dosya tarihi."""
    if it.get("exif_dt"):
        return datetime.fromtimestamp(it["exif_dt"])
    return date_from_name(it["path"]) or datetime.fromtimestamp(it["mtime"])


def period(dt, unit):
    """(sıralama anahtarı, okunur başlık) — unit: day / week / month / year"""
    if unit == "day":
        return ((dt.year, dt.month, dt.day),
                f"{dt.day} {AYLAR[dt.month - 1]} {dt.year}, {GUNLER[dt.weekday()]}")
    if unit == "week":
        iy, iw, _ = dt.isocalendar()
        return ((iy, iw), f"{iy} · {iw}. hafta  ({_week_range(dt)})")
    if unit == "month":
        return ((dt.year, dt.month), f"{AYLAR[dt.month - 1]} {dt.year}")
    return ((dt.year,), f"{dt.year}")


def folder_for(dt, scheme):
    if scheme == "y":
        return f"{dt.year}"
    if scheme == "yw":
        iy, iw, _ = dt.isocalendar()
        return os.path.join(f"{iy}", f"{iw:02d}. hafta ({_week_range(dt, '-')})")
    if scheme == "ymd":
        return os.path.join(f"{dt.year}", f"{dt.month:02d} - {AYLAR[dt.month - 1]}",
                            f"{dt.day:02d}")
    return os.path.join(f"{dt.year}", f"{dt.month:02d} - {AYLAR[dt.month - 1]}")


def plan_organize(files, dest_root, scheme="ym", dates=None):
    """files: yollar; dates: {yol: exif_ts} (isteğe bağlı, hız için).
    [(kaynak, hedef), ...] döner; zaten doğru yerde olanlar atlanır."""
    plan, taken = [], set()
    for p in files:
        dt, _src = date_of(p, (dates or {}).get(p, None) if dates is not None else None)
        d = os.path.join(dest_root, folder_for(dt, scheme))
        if os.path.normcase(os.path.dirname(os.path.abspath(p))) == os.path.normcase(os.path.abspath(d)):
            continue
        dst = os.path.join(d, os.path.basename(p))
        base, ext = os.path.splitext(dst)
        k = 2
        while dst.lower() in taken or os.path.exists(dst):
            dst = f"{base} ({k}){ext}"
            k += 1
        taken.add(dst.lower())
        plan.append((p, dst))
    return plan


def plan_rename(files, prefix="", dates=None, style="datetime"):
    """Dosyaları çekim tarihine göre yeniden adlandırma planı: '2019-07-14 10.22.05.jpg'."""
    plan, taken = [], set()
    for p in files:
        dt, _src = date_of(p, (dates or {}).get(p) if dates is not None else None)
        stem = dt.strftime("%Y-%m-%d %H.%M.%S" if style == "datetime" else "%Y-%m-%d")
        if prefix:
            stem = f"{prefix.strip()} {stem}"
        ext = os.path.splitext(p)[1]
        folder = os.path.dirname(p)
        dst = os.path.join(folder, stem + ext)
        k = 2
        while dst.lower() in taken or (os.path.exists(dst) and
                                       os.path.normcase(dst) != os.path.normcase(p)):
            dst = os.path.join(folder, f"{stem} ({k}){ext}")
            k += 1
        taken.add(dst.lower())
        if os.path.normcase(dst) != os.path.normcase(p):
            plan.append((p, dst))
    return plan


def apply_plan(plan, mode="move", progress=lambda n, t: None):
    """Planı uygular. Başarılı [(kaynak, hedef)] ve hatalı [(kaynak, mesaj)] listeleri döner."""
    done, fail = [], []
    for n, (src, dst) in enumerate(plan, 1):
        try:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            if os.path.exists(dst):
                dst = unique_path(dst)
            if mode == "copy":
                shutil.copy2(src, dst)
            else:
                shutil.move(src, dst)
            done.append((src, dst))
        except Exception as e:
            fail.append((src, str(e)))
        progress(n, len(plan))
    return done, fail


def undo_moves(done):
    """apply_plan(move) işlemini geri alır (tersten)."""
    back = []
    for src, dst in reversed(done):
        try:
            if os.path.exists(dst):
                os.makedirs(os.path.dirname(src), exist_ok=True)
                real = unique_path(src)
                shutil.move(dst, real)
                back.append((dst, real))
        except Exception:
            pass
    return back


def remove_empty_dirs(paths, stop_at):
    """Taşıma sonrası boş kalan klasörleri (stop_at'e kadar) kaldırır."""
    stop = os.path.normcase(os.path.abspath(stop_at))
    for d in sorted({os.path.dirname(p) for p in paths}, key=len, reverse=True):
        cur = os.path.abspath(d)
        while os.path.normcase(cur).startswith(stop) and os.path.normcase(cur) != stop:
            try:
                os.rmdir(cur)  # sadece boşsa siler
            except OSError:
                break
            cur = os.path.dirname(cur)


# ---------------------------------------------------------------------------
# Döndürme (yedekli; JPEG kalitesi korunur)
# ---------------------------------------------------------------------------

ROTATABLE = {".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tif", ".tiff"}


def can_rotate(path):
    return os.path.splitext(path)[1].lower() in ROTATABLE


def rotate_image(path, clockwise, backup_dir):
    """Fotoğrafı 90° döndürür. Önce asıl dosyanın yedeğini backup_dir'e alır (geri almak için).
    Yedeğin yolunu döner."""
    os.makedirs(backup_dir, exist_ok=True)
    backup = os.path.join(backup_dir, f"{uuid.uuid4().hex[:12]}__yedek__{os.path.basename(path)}")
    shutil.copy2(path, backup)
    st = os.stat(path)
    with Image.open(path) as im:
        fmt = im.format
        if fmt == "MPO":  # bazı telefonların JPEG'leri MPO olarak açılır; JPEG olarak kaydet
            fmt = "JPEG"
        exif = im.getexif()
        icc = im.info.get("icc_profile")
        kw = {}
        if fmt == "JPEG":
            try:
                from PIL import JpegImagePlugin
                kw["qtables"] = im.quantization
                kw["subsampling"] = JpegImagePlugin.get_sampling(im)
            except Exception:
                kw["quality"] = 95
        im2 = ImageOps.exif_transpose(im)
        im2 = im2.transpose(Image.Transpose.ROTATE_270 if clockwise else Image.Transpose.ROTATE_90)
        if exif:
            exif[0x0112] = 1  # yön bilgisini sıfırla (resim artık gerçekten döndürüldü)
            kw["exif"] = exif.tobytes()
        if icc:
            kw["icc_profile"] = icc
        if fmt == "WEBP":
            kw.setdefault("quality", 95)
        tmp = path + ".donduruluyor"
        im2.save(tmp, format=fmt, **kw)
    os.replace(tmp, path)
    os.utime(path, (st.st_atime, st.st_mtime))  # tarih sıralaması bozulmasın
    return backup


def restore_backup(backup, path):
    shutil.copy2(backup, path)
    try:
        os.remove(backup)
    except OSError:
        pass


# ---------------------------------------------------------------------------
# Kötü fotoğraflar
# ---------------------------------------------------------------------------

BLUR_MAX = 25.0      # netlik bunun altındaysa bulanık (512 piksellik ölçekte)
DARK_MAX = 40.0      # ortalama parlaklık (0-255)
BRIGHT_MIN = 235.0
BLANK_STD = 10.0     # neredeyse tek renk
TINY_PIX = 300_000   # 0,3 megapikselden küçük

_SHOT_WORDS = ("screenshot", "screen_shot", "screen shot", "ekran görüntüsü", "ekran goruntusu",
               "ekran_goruntusu", "scrnshot", "screencap", "ekranresmi", "ekran resmi")
_RE_WA = re.compile(r"-WA\d{3,}", re.I)


def is_screenshot(it):
    low = it["path"].lower()
    if any(w in low for w in _SHOT_WORDS):
        return True
    return low.endswith(".png") and not it.get("cam")


def is_whatsapp(it):
    return "whatsapp" in it["path"].lower() or bool(_RE_WA.search(os.path.basename(it["path"])))


# ---------------------------------------------------------------------------
# Kaynağa göre ayırma (TikTok, WhatsApp, Snapchat, kamera…)
# ---------------------------------------------------------------------------

# (anahtar, başlık) — listede bu sırayla görünür; boş olanlar gösterilmez
SOURCES = [
    ("camera", "📷 Kamera"),
    ("tiktok", "🎵 TikTok"),
    ("whatsapp", "💬 WhatsApp"),
    ("snapchat", "👻 Snapchat"),
    ("instagram", "📸 Instagram"),
    ("facebook", "📘 Facebook"),
    ("fbig", "📘 Facebook / Instagram"),
    ("messenger", "💭 Messenger"),
    ("telegram", "✈ Telegram"),
    ("pinterest", "📌 Pinterest"),
    ("youtube", "▶ YouTube"),
    ("twitter", "🐦 X (Twitter)"),
    ("othermsg", "💬 Diğer mesajlaşma (Viber, Signal…)"),
    ("capcut", "✂ CapCut"),
    ("edit", "🎨 Düzenleme uygulamaları (PicsArt, Snapseed…)"),
    ("shot", "📱 Ekran görüntüleri"),
    ("rec", "🎥 Ekran kayıtları"),
    ("unknown", "❓ Kaynağı belirsiz"),
]
SOURCE_TITLES = dict(SOURCES)

_RE_TELEGRAM = re.compile(r"^(photo|video|file)_\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}")
_RE_INSTA = re.compile(r"instagram|snapinsta|igram|insta[_ ]?save|instadown")
_RE_REC = re.compile(r"screen[_ -]?record|ekran kayd|screenrecord|xrecorder|az recorder")
_RE_EDIT_NAME = re.compile(r"phonto|photogrid|picsart|snapseed|canva|inshot|vsco|polish|remini|"
                           r"faceapp|lightroom|photoroom|meitu|b612|snow_")
_RE_CAM_VID = re.compile(r"^(vid_|video_)?\d{8}_\d{6}")
_EDIT_MARKS = ("picsart", "snapseed", "canva", "inshot", "vsco")


def source_of(it):
    """Dosyanın büyük olasılıkla nereden geldiği (SOURCES anahtarı).
    Önce TikTok künyesi, sonra uygulamaların dosya adı / klasör kalıpları, sonra kamera bilgisi,
    en son dosya içindeki diğer izler. Hiçbiri yoksa 'unknown' (tahmin yürütülmez)."""
    path = it["path"].lower()
    name = os.path.basename(path)
    mk = set(it.get("mk") or ())
    if it.get("tt"):
        return "tiktok"
    if "whatsapp" in path or _RE_WA.search(name) or "whatsapp" in mk:
        return "whatsapp"
    if name.startswith("snapchat-") or "snapchat" in path or "snapchat" in mk:
        return "snapchat"
    if name.startswith(("fb_img_", "fb_vid_")) or "facebook" in path:
        return "facebook"
    if name.startswith("received_") or "messenger" in path:
        return "messenger"
    if _RE_INSTA.search(path) or "instagram" in mk:
        return "instagram"
    if "telegram" in path or _RE_TELEGRAM.match(name) or "telegram" in mk:
        return "telegram"
    if "pinterest" in path or "pinterest" in mk:
        return "pinterest"
    if "youtube" in path:
        return "youtube"
    if "twitter" in path or "twimg" in path:
        return "twitter"
    if "viber" in path or name.startswith("signal-"):
        return "othermsg"
    if name.startswith("lv_") or "capcut" in path or "capcut" in mk or "aigc_info" in mk:
        return "capcut"
    if _RE_REC.search(path):
        return "rec"
    if any(w in path for w in _SHOT_WORDS) or name.startswith("quickmemo"):
        return "shot"
    if _RE_EDIT_NAME.search(name):
        return "edit"
    if it["kind"] == "image" and it.get("cam"):
        return "camera"
    if it["kind"] == "video" and (_RE_CAM_VID.match(name) or "com.android.capture" in mk):
        return "camera"
    if "fbmd" in mk:
        return "fbig"
    if any(m in mk for m in _EDIT_MARKS):
        return "edit"
    return "unknown"


def bad_groups(items):
    """[(başlık, açıklama, [indeksler])] — boş gruplar atlanır. Bir fotoğraf birden fazla
    grupta olabilir. Her grup en kötüden iyiye sıralıdır."""
    img = [i for i, it in enumerate(items) if it["kind"] == "image"]
    g_shot = [i for i in img if is_screenshot(items[i])]
    shots = set(g_shot)
    photos = [i for i in img if i not in shots]  # ekran görüntüleri kalite gruplarına girmez
    g_blank = [i for i in photos if items[i].get("std", 99) < BLANK_STD]
    blank = set(g_blank)
    g_blur = [i for i in photos if i not in blank and items[i].get("sharp", 999) < BLUR_MAX]
    g_dark = [i for i in photos if items[i].get("bright", 128) < DARK_MAX]
    g_over = [i for i in photos if items[i].get("bright", 128) > BRIGHT_MIN]
    g_wa = [i for i in range(len(items)) if is_whatsapp(items[i])]
    g_tt = [i for i in range(len(items)) if items[i].get("tt")]
    g_tiny = [i for i in photos if 0 < items[i]["w"] * items[i]["h"] < TINY_PIX]
    out = [
        ("🌫 Bulanık", "Netliği çok düşük fotoğraflar (en bulanık en başta).",
         sorted(g_blur, key=lambda i: items[i].get("sharp", 0))),
        ("🌑 Çok karanlık", "Neredeyse siyah ya da çok karanlık fotoğraflar.",
         sorted(g_dark, key=lambda i: items[i].get("bright", 0))),
        ("⬜ Boş / tek renk", "Cepteyken ya da yanlışlıkla çekilmiş olabilecek, neredeyse tek "
         "renkli fotoğraflar.", sorted(g_blank, key=lambda i: items[i].get("std", 0))),
        ("☀ Aşırı parlak", "Neredeyse bembeyaz fotoğraflar.",
         sorted(g_over, key=lambda i: -items[i].get("bright", 0))),
        ("📱 Ekran görüntüleri", "Telefon/bilgisayar ekran görüntüleri.",
         sorted(g_shot, key=lambda i: items[i]["path"].lower())),
        ("💬 WhatsApp'tan gelenler", "WhatsApp ile alınmış/gönderilmiş fotoğraf ve videolar.",
         sorted(g_wa, key=lambda i: items[i]["path"].lower())),
        ("🎵 TikTok'tan gelenler", "TikTok'tan kaydedilmiş video ve fotoğraflar (üzerlerinde "
         "genelde TikTok amblemi vardır).",
         sorted(g_tt, key=lambda i: items[i]["path"].lower())),
        ("🔍 Çok küçük resimler", "0,3 megapikselden küçük resimler (çıkartma, küçük resim vb.).",
         sorted(g_tiny, key=lambda i: items[i]["w"] * items[i]["h"])),
    ]
    return [(t, d, g) for t, d, g in out if g]


# ---------------------------------------------------------------------------
# İki klasörü karşılaştırma
# ---------------------------------------------------------------------------

def compare_folders(items_a, items_b, threshold=8):
    """items_a + items_b birleştirilir; birebir aynı VEYA görsel olarak benzer eşleşmeler aranır.
    (birleşik_items, gruplar, başlıklar, eş_haritası) döner.
    Gruplar: 1. klasörde olup 2.'de de olanlar / sadece 1.'de / sadece 2.'de."""
    items = []
    for it in items_a:
        items.append({**it, "side": "A"})
    for it in items_b:
        items.append({**it, "side": "B"})
    for it in items:
        it["exact"] = False
    groups = core.find_groups(items, threshold, {"visual": True, "md5": True, "logic": "or"})
    twin = {}
    for g in groups:
        a = [i for i in g if items[i]["side"] == "A"]
        b = [i for i in g if items[i]["side"] == "B"]
        if a and b:
            best_b = core.best_index(items, b)
            best_a = core.best_index(items, a)
            for i in a:
                twin[i] = best_b
            for i in b:
                twin[i] = best_a
    na = len(items_a)
    key = lambda i: items[i]["path"].lower()
    in_both = sorted((i for i in range(na) if i in twin), key=key)
    only_a = sorted((i for i in range(na) if i not in twin), key=key)
    only_b = sorted((i for i in range(na, len(items)) if i not in twin), key=key)
    out_groups, titles = [], []
    for title, g in (("✅ 2. klasörde de olanlar (aynısı ya da benzeri var)", in_both),
                     ("⚠ Sadece 1. klasörde olanlar (2.'de yok!)", only_a),
                     ("ℹ Sadece 2. klasörde olanlar", only_b)):
        if g:
            out_groups.append(g)
            titles.append(title)
    return items, out_groups, titles, twin
