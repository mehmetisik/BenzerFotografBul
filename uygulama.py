#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Benzer Fotoğraf ve Video Bulucu - Windows uygulaması
- Klasörü tarar; görsel benzerlik, ad, boyut, tarih vb. seçilen ölçütlere göre eşleşen dosyaları gruplar
- Seçilenleri anında Geri Dönüşüm Kutusu'na gönderir
- Dosyaları sağdaki klasörlere ya da Windows Gezgini'ne sürükleyip bırakarak taşır
"""

import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import traceback
from datetime import datetime

import benzer_fotograf_bul as core
import yuzler
import mekanlar
import araclar
import hakkinda

from PySide6.QtCore import (QEvent, QFile, QMimeData, QObject, QSettings, QSize, Qt, QThread,
                            QTimer, QUrl, Signal)
from PySide6.QtGui import (QColor, QDesktopServices, QDrag, QFont, QIcon, QImageReader,
                           QKeySequence, QPainter, QPixmap, QShortcut)
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog,
                               QFileDialog, QGraphicsPixmapItem, QGraphicsScene, QGraphicsView, QInputDialog, QLineEdit, QMenu, QFrame, QGridLayout, QGroupBox, QHBoxLayout, QLabel,
                               QListWidget, QListWidgetItem, QMainWindow, QMessageBox,
                               QPlainTextEdit, QProgressBar, QProgressDialog, QPushButton, QScrollArea,
                               QSizePolicy, QSlider, QSpinBox, QSplitter, QStackedWidget, QTabWidget, QTextBrowser,
                               QStyle, QVBoxLayout, QWidget)

try:  # video oynatıcı (PySide6 ile birlikte gelir)
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
    from PySide6.QtMultimediaWidgets import QVideoWidget
    MEDIA_OK = True
except Exception:
    MEDIA_OK = False

ROLE = Qt.ItemDataRole.UserRole
BASE_DIR = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))

def app_icon():
    for name in ("ikon.ico", "ikon.png"):
        p = os.path.join(BASE_DIR, name)
        if os.path.exists(p):
            return QIcon(p)
    return QIcon()
THUMB = 200          # varsayılan kart resmi boyutu (Ctrl + tekerlek / kaydırıcı ile değişir)
THUMB_MIN, THUMB_MAX = 110, 420
PAGE = 150          # bir seferde gösterilen kart sayısı (büyük gruplarda "Daha fazla göster")
BIG_GROUP = 100     # bu kadar büyük eşleşme grupları için uyarı

_BASE = {"visual": False, "md5": False, "name": False, "size": False, "res": False,
         "date": False, "date_src": "exif", "date_prec": "min", "logic": "or", "sens": 8}
PRESETS = [
    ("⭐ Önerilen — kopyaları bul (görsel benzerlik veya birebir aynı)",
     "Kopyaları kaçırmadan bulur: birebir aynı dosyalar ile küçültülmüş, sıkıştırılmış ya da "
     "farklı isimle kaydedilmiş kopyalar.",
     {**_BASE, "visual": True, "md5": True}),
    ("🎯 Sıkı — görsel benzer ve aynı çekim tarihi",
     "Önerilenle aynı, ama çekim tarihi de aynı dakikada olmalı. Birbirine benzeyen ama farklı "
     "zamanda çekilmiş fotoğrafları (ör. aynı manzara) ayrı tutar.\nNot: WhatsApp gibi "
     "uygulamalardan gelen kopyalarda çekim tarihi silinmiş olabilir; bunlar kaçabilir.",
     {**_BASE, "visual": True, "md5": True, "date": True}),
    ("🔒 En güvenli — sadece birebir aynı dosyalar",
     "Sadece içeriği bit bit aynı olan dosyalar. Hiç yanlış eşleşme olmaz, en hızlı taramadır.",
     {**_BASE, "md5": True}),
    ("🔎 Geniş — düzenlenmiş kopyalar da",
     "Görsel hassasiyeti yüksek: kırpılmış, filtre uygulanmış kopyaları da yakalar. Yanlış "
     "eşleşme artabilir; silmeden önce kontrol edin.",
     {**_BASE, "visual": True, "md5": True, "sens": 11}),
]
APP_NAME = "Benzer Fotoğraf ve Video Bulucu"
SESSION_FILE = ".benzer_bul_oturum.json"
_SESSION_KEYS = ("path", "kind", "w", "h", "dur", "size", "mtime", "exif_dt", "sharp", "bright",
                 "std", "cam", "exact", "side", "key", "alive", "ingroup", "tt", "mk")


# ----------------------------------------------------------------------------
# Yardımcılar
# ----------------------------------------------------------------------------

def _kv(k):
    """Qt tuş değerini sayıya çevir (PySide6 sürümleri arasındaki enum farklarına karşı)."""
    try:
        return int(k)
    except Exception:
        return getattr(k, "value", k)


def norm(p):
    return os.path.normcase(os.path.abspath(p))

def unique_dest(folder, name):
    base, ext = os.path.splitext(name)
    dest = os.path.join(folder, name)
    k = 1
    while os.path.exists(dest):
        dest = os.path.join(folder, f"{base}_{k}{ext}")
        k += 1
    return dest

def move_to_trash(path):
    """Geri Dönüşüm Kutusu'na gönderir. Başarılıysa True."""
    try:
        QFile.moveToTrash(path)
    except Exception:
        pass
    if not os.path.exists(path):
        return True
    try:
        from send2trash import send2trash  # yedek yöntem
        send2trash(path)
    except Exception:
        pass
    return not os.path.exists(path)

def show_in_explorer(path):
    if sys.platform.startswith("win"):
        subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
    else:
        QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(path)))

def open_file(path):
    QDesktopServices.openUrl(QUrl.fromLocalFile(path))

def pixmap_from_b64(b64):
    pm = QPixmap()
    if b64:
        pm.loadFromData(base64.b64decode(b64), "JPEG")
    return pm


# ----------------------------------------------------------------------------
# Arka planda tarama
# ----------------------------------------------------------------------------

class ScanWorker(QObject):
    log = Signal(str)
    progress = Signal(str, int, int, str)
    done = Signal(object, object, object)
    meta = Signal(object)
    failed = Signal(str)

    def __init__(self, root, threshold, videos, images, criteria):
        super().__init__()
        self.root, self.threshold, self.criteria = root, threshold, criteria
        self.videos, self.images = videos, images
        self.cancelled = False

    def run(self):
        try:
            workers = max(1, (os.cpu_count() or 2) - 1)
            log = lambda m: self.log.emit(str(m).strip())
            prog = lambda st, n, t, x="": self.progress.emit(st, n, t, x)
            cancel = lambda: self.cancelled
            if self.criteria.get("compare"):
                ccrit = {"visual": True, "md5": True, "logic": "or"}
                log("1. klasör taranıyor…")
                ia, _, ea = core.analyze(self.root, 8, workers, self.videos, log=log, progress=prog,
                                         cancel=cancel, images=True, criteria=ccrit, thumbs=False)
                log("2. klasör taranıyor…")
                ib, _, eb = core.analyze(self.criteria["root_b"], 8, workers, self.videos, log=log,
                                         progress=prog, cancel=cancel, images=True, criteria=ccrit,
                                         thumbs=False)
                log("Klasörler karşılaştırılıyor…")
                items, groups, titles, twin = araclar.compare_folders(ia, ib, 8)
                self.meta.emit({"titles": titles, "twin": twin})
                self.done.emit(items, groups, list(ea) + list(eb))
                return
            items, groups, errors = core.analyze(
                self.root, self.threshold, workers, self.videos,
                log=lambda m: self.log.emit(str(m).strip()),
                progress=lambda st, n, t, x="": self.progress.emit(st, n, t, x),
                cancel=lambda: self.cancelled, images=self.images, criteria=self.criteria,
                thumbs=not self.criteria.get("browse"))
            if self.criteria.get("faces"):
                groups, meta, ferr = yuzler.analyze_faces(
                    self.root, items, workers,
                    log=lambda m: self.log.emit(str(m).strip()),
                    progress=lambda st, n, t, x="": self.progress.emit(st, n, t, x),
                    cancel=lambda: self.cancelled)
                errors = list(errors) + ferr
                self.meta.emit(meta)
            elif self.criteria.get("places"):
                groups, meta, perr = mekanlar.analyze_places(
                    self.root, items, workers,
                    log=lambda m: self.log.emit(str(m).strip()),
                    progress=lambda st, n, t, x="": self.progress.emit(st, n, t, x),
                    cancel=lambda: self.cancelled)
                errors = list(errors) + perr
                self.meta.emit(meta)
            elif self.criteria.get("bad"):
                bg = araclar.bad_groups(items)
                groups = [g for _t, _d, g in bg]
                self.meta.emit({"titles": [t for t, _d, _g in bg], "descs": [d for _t, d, _g in bg]})
            self.done.emit(items, groups, errors)
        except (core.Cancelled, yuzler.Cancelled, mekanlar.Cancelled):
            self.failed.emit("Tarama durduruldu. İlerleme kaydedildi; tekrar taradığınızda "
                             "kaldığı yerden devam eder.")
        except Exception as e:
            self.failed.emit(f"Tarama sırasında hata: {e}")


class ZoomView(QGraphicsView):
    """Önizleme: tekerlekle yakınlaştır/uzaklaştır, sürükleyerek gez, çift tıkla sığdır."""
    menuRequested = Signal(object)
    viewChanged = Signal()

    def view_state(self):
        """(yakınlık / sığdırma oranı, merkez x oranı, merkez y oranı)"""
        pm = self.item.pixmap()
        if pm.isNull():
            return None
        c = self.mapToScene(self.viewport().rect().center())
        fs = self._fit_scale() or 1.0
        return (self.transform().m11() / fs, c.x() / max(1, pm.width()), c.y() / max(1, pm.height()))

    def set_view_state(self, st):
        pm = self.item.pixmap()
        if st is None or pm.isNull():
            return
        self._silent = True
        try:
            z, cx, cy = st
            if z <= 1.001:
                self.fit()
            else:
                self._fit = False
                self.resetTransform()
                s = self._fit_scale() * z
                self.scale(s, s)
                self.centerOn(cx * pm.width(), cy * pm.height())
        finally:
            self._silent = False

    def _emit_view(self, *_):
        if not getattr(self, "_silent", False):
            self.viewChanged.emit()

    def contextMenuEvent(self, e):
        self.menuRequested.emit(e.globalPos())

    def __init__(self):
        super().__init__()
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        self.item = QGraphicsPixmapItem()
        self.item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        self._scene.addItem(self.item)
        self.msg = self._scene.addText("")
        self.msg.setDefaultTextColor(QColor("#999"))
        self.setBackgroundBrush(QColor("#000"))
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setStyleSheet("border-radius:6px")
        self.setRenderHints(QPainter.RenderHint.SmoothPixmapTransform | QPainter.RenderHint.Antialiasing)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.setMinimumSize(300, 240)
        self.setToolTip("Tekerlek: yakınlaştır / uzaklaştır · Sürükle: gez · Çift tıkla: sığdır")
        self._fit = True
        self._silent = False
        self.horizontalScrollBar().valueChanged.connect(self._emit_view)
        self.verticalScrollBar().valueChanged.connect(self._emit_view)

    def set_pixmap(self, pm):
        self.msg.setPlainText("")
        self.item.setPixmap(pm)
        self._scene.setSceneRect(self.item.boundingRect())
        self.fit()

    def set_text(self, text):
        self.item.setPixmap(QPixmap())
        self.msg.setPlainText(text)
        self.resetTransform()
        self._scene.setSceneRect(self.msg.boundingRect())

    def clear(self):
        self.set_text("")

    def _fit_scale(self):
        pm = self.item.pixmap()
        if pm.isNull():
            return 1.0
        return min(self.viewport().width() / max(1, pm.width()),
                   self.viewport().height() / max(1, pm.height()))

    def fit(self):
        self._fit = True
        if self.item.pixmap().isNull():
            return
        s = self._fit_scale()
        if s <= 0:
            return
        self.resetTransform()
        self.scale(s, s)
        self.centerOn(self.item)
        self._emit_view()

    def wheelEvent(self, e):
        if self.item.pixmap().isNull():
            return
        f = 1.25 if e.angleDelta().y() > 0 else 0.8
        new = self.transform().m11() * f
        if new <= self._fit_scale() * 1.001:
            self.fit()
            return
        if new > 10:
            return
        self._fit = False
        self.scale(f, f)
        self._emit_view()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self._fit:
            self.fit()

    def mouseDoubleClickEvent(self, e):
        self.fit()


def load_full_pixmap(path, max_side=4000):
    r = QImageReader(path)
    r.setAutoTransform(True)
    sz = r.size()
    if sz.isValid() and max(sz.width(), sz.height()) > max_side:
        k = max_side / max(sz.width(), sz.height())
        r.setScaledSize(QSize(max(1, int(sz.width() * k)), max(1, int(sz.height() * k))))
    img = r.read()
    return QPixmap.fromImage(img) if not img.isNull() else QPixmap()


class AboutDialog(QDialog):
    """Hakkında penceresi (içerik hakkinda.py dosyasında)."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle(f"Hakkında — {hakkinda.PROGRAM}")
        self.resize(760, 680)
        v = QVBoxLayout(self)
        head = QHBoxLayout()
        icon = QLabel()
        pm = app_icon().pixmap(72, 72)
        if not pm.isNull():
            icon.setPixmap(pm)
        head.addWidget(icon)
        txt = QLabel(f"<div style='font-size:20px;font-weight:700'>{hakkinda.PROGRAM}</div>"
                     f"<div style='color:#666'>Sürüm {hakkinda.SURUM} · {hakkinda.TARIH}</div>"
                     f"<div style='margin-top:6px'>{hakkinda.GELISTIREN} için "
                     "<b>Claude</b> ile birlikte geliştirildi</div>")
        head.addWidget(txt, 1)
        v.addLayout(head)
        tabs = QTabWidget()
        for title, html in (("Program", hakkinda.html_program()),
                            ("Nasıl yapıldı", hakkinda.html_nasil()),
                            ("Emeği geçenler", hakkinda.html_emek()),
                            ("Sürüm geçmişi", hakkinda.html_gecmis())):
            tb = QTextBrowser()
            tb.setOpenExternalLinks(True)
            tb.setHtml(html)
            tabs.addTab(tb, title)
        v.addWidget(tabs, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        b = QPushButton("Kapat")
        b.clicked.connect(self.accept)
        row.addWidget(b)
        v.addLayout(row)


class CompareDialog(QDialog):
    """İki fotoğrafı yan yana, eşzamanlı yakınlaştırarak karşılaştırma."""

    def __init__(self, win, idx_a, idx_b, labels=("", "")):
        super().__init__(win)
        self.win = win
        self.idxs = [idx_a, idx_b]
        self.setWindowTitle("Yan yana karşılaştır")
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, True)
        self.resize(1400, 860)
        v = QVBoxLayout(self)
        tip = QLabel("Tekerlek ile yakınlaştırın, sürükleyerek gezin: iki fotoğraf birlikte hareket "
                     "eder. Çift tıklama ekrana sığdırır.")
        tip.setStyleSheet("color:#555")
        v.addWidget(tip)
        row = QHBoxLayout()
        v.addLayout(row, 1)
        self.views = []
        for k, i in enumerate(self.idxs):
            it = win.items[i]
            col = QVBoxLayout()
            title = QLabel(f"<b>{labels[k]}</b>  {os.path.basename(it['path'])}" if labels[k]
                           else f"<b>{os.path.basename(it['path'])}</b>")
            title.setToolTip(it["path"])
            col.addWidget(title)
            zv = ZoomView()
            zv.set_pixmap(load_full_pixmap(it["path"]) if it["kind"] == "image"
                          else pixmap_from_b64(it.get("thumb")))
            col.addWidget(zv, 1)
            dims = f'{it["w"]}×{it["h"]}' if it["w"] else "?"
            sharp = f' · netlik {it["sharp"]:.0f}' if it.get("sharp") is not None else ""
            date = datetime.fromtimestamp(it["mtime"]).strftime("%d.%m.%Y %H:%M")
            info = QLabel(f"{dims} · {core.human_size(it['size'])} · {date}{sharp}<br>"
                          f"<span style='color:#666'>{it['path']}</span>")
            info.setWordWrap(True)
            col.addWidget(info)
            b = QPushButton("🗑  Bunu sil")
            b.setStyleSheet("QPushButton{background:#dc2626;color:white;font-weight:600;"
                            "padding:6px;border-radius:5px}")
            b.clicked.connect(lambda _=False, i=i: self._delete(i))
            col.addWidget(b)
            row.addLayout(col, 1)
            self.views.append(zv)
        self.views[0].viewChanged.connect(lambda: self._sync(0))
        self.views[1].viewChanged.connect(lambda: self._sync(1))
        bottom = QHBoxLayout()
        self.chk_sync = QCheckBox("Birlikte yakınlaştır")
        self.chk_sync.setChecked(True)
        bottom.addWidget(self.chk_sync)
        bottom.addStretch(1)
        close = QPushButton("Kapat (Esc)")
        close.clicked.connect(self.accept)
        bottom.addWidget(close)
        v.addLayout(bottom)

    def _sync(self, src):
        if self.chk_sync.isChecked():
            self.views[1 - src].set_view_state(self.views[src].view_state())

    def _delete(self, i):
        self.win._trash([self.win.items[i]["path"]])
        self.accept()


class FullViewer(QWidget):
    """Tam ekran görüntüleyici: ← → gezin, Delete sil, Esc / Boşluk kapat."""

    def __init__(self, win, order, start):
        super().__init__(None, Qt.WindowType.Window)
        self.win = win
        self.order = list(order)
        self.pos = self.order.index(start) if start in self.order else 0
        self.setWindowTitle("Tam ekran")
        self.setStyleSheet("background:#000")
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        self.stack = QStackedWidget()
        self.view = ZoomView()
        self.view.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.stack.addWidget(self.view)
        self.player = None
        if MEDIA_OK:
            try:
                self.player = VideoPlayer()
                self.stack.addWidget(self.player)
            except Exception:
                self.player = None
        v.addWidget(self.stack, 1)
        self.info = QLabel("")
        self.info.setStyleSheet("color:#ddd;background:#111;padding:6px 12px;font-size:13px")
        v.addWidget(self.info)
        keys = ((Qt.Key.Key_Right, lambda: self.step(1)), (Qt.Key.Key_Down, lambda: self.step(1)),
                (Qt.Key.Key_Left, lambda: self.step(-1)), (Qt.Key.Key_Up, lambda: self.step(-1)),
                (Qt.Key.Key_Escape, self.close), (Qt.Key.Key_Space, self.close),
                (Qt.Key.Key_Delete, self.delete_current), (Qt.Key.Key_Home, lambda: self.go(0)),
                (Qt.Key.Key_End, lambda: self.go(len(self.order) - 1)))
        self._sc = []
        for k, fn in keys:
            sc = QShortcut(QKeySequence(k), self)
            sc.activated.connect(fn)
            self._sc.append(sc)
        self.show_current()

    def current(self):
        return self.order[self.pos] if self.order else None

    def show_current(self):
        i = self.current()
        if i is None:
            self.close()
            return
        it = self.win.items[i]
        if self.player is not None:
            self.player.stop()
        if it["kind"] == "video" and self.player is not None:
            self.stack.setCurrentIndex(1)
            self.player.play(it["path"])
        else:
            self.stack.setCurrentIndex(0)
            pm = load_full_pixmap(it["path"]) if it["kind"] == "image" else pixmap_from_b64(it.get("thumb"))
            self.view.set_pixmap(pm) if not pm.isNull() else self.view.set_text("önizleme yok")
        dims = f'{it["w"]}×{it["h"]}' if it["w"] else "?"
        self.info.setText(f"{self.pos + 1} / {len(self.order)}   ·   {os.path.basename(it['path'])}   ·   "
                          f"{dims} · {core.human_size(it['size'])}        "
                          "←  → gezin   ·   Delete sil   ·   tekerlek yakınlaştır   ·   Esc kapat")

    def go(self, p):
        if self.order:
            self.pos = max(0, min(len(self.order) - 1, p))
            self.show_current()

    def step(self, d):
        self.go(self.pos + d)

    def delete_current(self):
        i = self.current()
        if i is None:
            return
        if self.player is not None:
            self.player.stop()
        self.win._trash([self.win.items[i]["path"]])
        if not self.win.items[i].get("alive", True):
            del self.order[self.pos]
            if not self.order:
                self.close()
                return
            self.pos = min(self.pos, len(self.order) - 1)
        self.show_current()

    def closeEvent(self, e):
        if self.player is not None:
            self.player.stop()
        self.win._viewer = None
        super().closeEvent(e)


def fmt_ms(ms):
    sec = max(0, int(ms // 1000))
    return f"{sec // 3600}:{sec // 60 % 60:02d}:{sec % 60:02d}" if sec >= 3600 else f"{sec // 60}:{sec % 60:02d}"


class VideoPlayer(QWidget):
    menuRequested = Signal(object)

    """Önizleme alanındaki video oynatıcı."""

    def __init__(self):
        super().__init__()
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(4)
        self.video = QVideoWidget()
        self.video.setStyleSheet("background:#000")
        self.video.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.video.setMinimumSize(300, 200)
        self.video.installEventFilter(self)
        v.addWidget(self.video, 1)
        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.audio.setVolume(0.8)
        self.player.setAudioOutput(self.audio)
        self.player.setVideoOutput(self.video)

        row = QHBoxLayout()
        row.setSpacing(4)
        self.btn_play = QPushButton("⏸")
        self.btn_play.setFixedWidth(40)
        self.btn_play.setToolTip("Oynat / duraklat (Boşluk)")
        self.btn_play.clicked.connect(self.toggle)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, 0)
        self.slider.sliderMoved.connect(self.player.setPosition)
        self.lbl_time = QLabel("0:00 / 0:00")
        self.lbl_time.setMinimumWidth(90)
        self.btn_mute = QPushButton("🔊")
        self.btn_mute.setFixedWidth(36)
        self.btn_mute.setCheckable(True)
        self.btn_mute.setToolTip("Sesi kapat / aç")
        self.btn_mute.toggled.connect(self._mute)
        self.vol = QSlider(Qt.Orientation.Horizontal)
        self.vol.setRange(0, 100)
        self.vol.setValue(80)
        self.vol.setFixedWidth(70)
        self.vol.setToolTip("Ses düzeyi")
        self.vol.valueChanged.connect(lambda x: self.audio.setVolume(x / 100))
        self.btn_full = QPushButton("⛶")
        self.btn_full.setFixedWidth(36)
        self.btn_full.setToolTip("Tam ekran (çift tıklama; çıkmak için Esc)")
        self.btn_full.clicked.connect(self.toggle_full)
        for w in (self.btn_play, self.slider, self.lbl_time, self.btn_mute, self.vol, self.btn_full):
            row.addWidget(w, 1 if w is self.slider else 0)
        v.addLayout(row)

        self.player.durationChanged.connect(self._duration)
        self.player.positionChanged.connect(self._position)
        self.player.playbackStateChanged.connect(self._state)
        self.player.errorOccurred.connect(lambda *a: self.lbl_time.setText("Oynatılamadı"))

    def _ended(self):
        return (self.player.mediaStatus() == QMediaPlayer.MediaStatus.EndOfMedia or
                (self.player.duration() > 0 and
                 self.player.position() >= self.player.duration() - 200))

    def play(self, path):
        """Karta tıklanınca: aynı video bittiyse baştan, duraklatıldıysa kaldığı yerden oynatır."""
        if self.current_path() and norm(self.current_path()) == norm(path):
            if self._ended():
                self.player.setPosition(0)
            if self.player.playbackState() != QMediaPlayer.PlaybackState.PlayingState:
                self.player.play()
            return
        self.player.setSource(QUrl.fromLocalFile(path))
        self.player.play()

    def stop(self):
        """Oynatmayı durdurur ve dosyayı bırakır (silme/taşıma için gerekli)."""
        self.player.stop()
        self.player.setSource(QUrl())
        self.slider.setRange(0, 0)
        self.lbl_time.setText("0:00 / 0:00")

    def current_path(self):
        src = self.player.source()
        return "" if src.isEmpty() else src.toLocalFile()

    def toggle(self):
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
        else:
            if self._ended():
                self.player.setPosition(0)
            self.player.play()

    def toggle_full(self):
        self.video.setFullScreen(not self.video.isFullScreen())

    def _mute(self, on):
        self.audio.setMuted(on)
        self.btn_mute.setText("🔇" if on else "🔊")

    def _duration(self, d):
        self.slider.setRange(0, int(d))
        self._position(self.player.position())

    def _position(self, pos):
        if not self.slider.isSliderDown():
            self.slider.setValue(int(pos))
        self.lbl_time.setText(f"{fmt_ms(pos)} / {fmt_ms(self.player.duration())}")

    def _state(self, st):
        self.btn_play.setText("⏸" if st == QMediaPlayer.PlaybackState.PlayingState else "▶")

    def eventFilter(self, obj, ev):
        if obj is self.video:
            if ev.type() == QEvent.Type.ContextMenu:
                self.menuRequested.emit(ev.globalPos())
                return True
            if ev.type() == QEvent.Type.MouseButtonDblClick:
                self.toggle_full()
                return True
            if ev.type() == QEvent.Type.MouseButtonPress and not self.video.isFullScreen():
                self.toggle()
                return True
            if ev.type() == QEvent.Type.KeyPress:
                if ev.key() == Qt.Key.Key_Escape and self.video.isFullScreen():
                    self.video.setFullScreen(False)
                    return True
                if ev.key() == Qt.Key.Key_Space:
                    self.toggle()
                    return True
        return super().eventFilter(obj, ev)


class ThumbWorker(QObject):
    """Küçük resimleri arka planda, AYRI İŞLEMLERDE üretir. Böylece bozuk bir video
    çözücüyü çökertse bile uygulama kapanmaz."""
    ready = Signal(int, int, str)
    finished = Signal()
    poolBroken = Signal()

    def __init__(self, pool, jobs, gen):
        super().__init__()
        self.pool, self.jobs, self.gen = pool, jobs, gen
        self.stopped = False

    def run(self):
        from concurrent.futures import as_completed
        futs = {}
        try:
            futs = {self.pool.submit(core.make_thumb, p, k): i for i, p, k in self.jobs}
            for f in as_completed(futs):
                if self.stopped:
                    break
                try:
                    b = f.result()
                except Exception as e:
                    b = ""
                    if "BrokenProcessPool" in type(e).__name__:
                        self.poolBroken.emit()
                        break
                self.ready.emit(self.gen, futs[f], b or "")
        except Exception:
            self.poolBroken.emit()
        finally:
            for x in futs:
                x.cancel()
            self.finished.emit()


# ----------------------------------------------------------------------------
# Fotoğraf kartları (her birinin altında Sil düğmesi, dışarı sürüklenebilir)
# ----------------------------------------------------------------------------

_PILL_ON = ("QPushButton{background:#2563eb;color:white;border:2px solid white;border-radius:12px;"
            "font-weight:700;padding:2px 10px}")
_PILL_OFF = ("QPushButton{background:rgba(0,0,0,150);color:white;border:2px solid rgba(255,255,255,200);"
             "border-radius:12px;font-weight:600;padding:2px 10px}"
             "QPushButton:hover{background:rgba(37,99,235,200)}")


class PhotoCard(QFrame):
    clicked = Signal(int, bool)
    menuRequested = Signal(int, object)
    doubleClicked = Signal(int)
    deleteClicked = Signal(int)
    showClicked = Signal(int)
    dragStarted = Signal(int)

    def __init__(self, idx, pixmap, name, info, tooltip, size=THUMB):
        super().__init__()
        self.idx = idx
        self._src = pixmap
        self._name = name
        self._size = size
        self.selected = False
        self.current = False   # önizlemede gösterilen kart (seçimden bağımsız)
        self.keep = False
        self._press = None
        self.setObjectName("card")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        v = QVBoxLayout(self)
        v.setContentsMargins(8, 8, 8, 8)
        v.setSpacing(4)
        self.img = QLabel()
        self.img.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.img.setStyleSheet("background:#000;color:#999;border-radius:4px")
        if pixmap.isNull():
            self.img.setText("önizleme yok")
        v.addWidget(self.img)
        # resmin sağ üst köşesi: seçiliyken "✓ Seçildi", fare üzerindeyken "○ Seç"
        self.pill = QPushButton(self.img)
        self.pill.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pill.setToolTip("Seçmek / seçimi kaldırmak için tıklayın. Fotoğrafın kendisine tıklamak "
                             "sadece önizler, seçimi değiştirmez.")
        self.pill.clicked.connect(lambda: self.clicked.emit(self.idx, True))
        self.pill.hide()
        self._hover = False
        self.badge = QLabel("★ ÖNERİLEN · saklanacak")
        self.badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.badge.setStyleSheet("background:#16a34a;color:white;font-weight:600;"
                                 "border-radius:4px;padding:2px")
        self.badge.setVisible(False)
        v.addWidget(self.badge)
        self.lbl_name = QLabel()
        self.lbl_name.setStyleSheet("font-weight:600")
        v.addWidget(self.lbl_name)
        lbl_info = QLabel(info)
        lbl_info.setStyleSheet("color:#666")
        v.addWidget(lbl_info)
        row = QHBoxLayout()
        row.setSpacing(4)
        self.btn_del = QPushButton("🗑  Sil")
        self.btn_del.setMinimumHeight(30)
        self.btn_del.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_del.setToolTip("Geri Dönüşüm Kutusu'na gönder")
        self.btn_del.setStyleSheet("QPushButton{background:#dc2626;color:white;border:0;"
                                   "border-radius:5px;font-weight:600}"
                                   "QPushButton:hover{background:#b91c1c}")
        self.btn_del.clicked.connect(lambda: self.deleteClicked.emit(self.idx))
        btn_show = QPushButton("📂")
        btn_show.setFixedSize(36, 30)
        btn_show.setToolTip("Klasörde göster")
        btn_show.clicked.connect(lambda: self.showClicked.emit(self.idx))
        row.addWidget(self.btn_del, 1)
        row.addWidget(btn_show)
        v.addLayout(row)
        self.setToolTip(tooltip)
        self.set_size(size)
        self._restyle()

    def set_size(self, size):
        self._size = size
        self.setFixedWidth(size + 20)
        self.img.setFixedSize(size, size)
        if not self._src.isNull():
            self.img.setPixmap(self._src.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio,
                                                Qt.TransformationMode.SmoothTransformation))
        self.lbl_name.setText(self.lbl_name.fontMetrics().elidedText(
            self._name, Qt.TextElideMode.ElideMiddle, size))
        self._place_pill()

    def _place_pill(self):
        on = self.selected
        self.pill.setText("✓  Seçildi" if on else "○  Seç")
        self.pill.setStyleSheet(_PILL_ON if on else _PILL_OFF)
        self.pill.adjustSize()
        self.pill.move(self.img.width() - self.pill.width() - 6, 6)
        self.pill.setVisible(on or self._hover or self.current)
        self.pill.raise_()

    def enterEvent(self, e):
        self._hover = True
        self._place_pill()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover = False
        self._place_pill()
        super().leaveEvent(e)

    def set_pixmap(self, pm):
        if not pm.isNull():
            self._src = pm
            self.set_size(self._size)

    def set_keep(self, keep):
        self.keep = keep
        self.badge.setVisible(keep)
        self._restyle()

    def set_selected(self, sel):
        if sel == self.selected:
            return
        self.selected = sel
        self._restyle()
        self._place_pill()

    def set_current(self, cur):
        if cur == self.current:
            return
        self.current = cur
        self._restyle()
        self._place_pill()

    def _restyle(self):
        # turuncu kalın çerçeve: önizlenen kart; mavi zemin: seçili; yeşil: önerilen
        if self.current:
            border = "3px solid #f59e0b"
        else:
            border = "2px solid " + ("#2563eb" if self.selected else
                                     ("#16a34a" if self.keep else "#d1d5db"))
        bg = "#dbeafe" if self.selected else ("#f0fdf4" if self.keep else "#ffffff")
        self.setStyleSheet(f"QFrame#card{{border:{border};border-radius:8px;background:{bg}}}")

    def mousePressEvent(self, e):
        # tıklama sadece önizler (Ctrl+tık seçimi açar/kapatır); seçim ○ Seç düğmesiyle yapılır
        if e.button() == Qt.MouseButton.LeftButton:
            self._press = e.position().toPoint()
            ctrl = bool(e.modifiers() & Qt.KeyboardModifier.ControlModifier)
            self.clicked.emit(self.idx, ctrl)
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if (self._press is not None and (e.buttons() & Qt.MouseButton.LeftButton) and
                (e.position().toPoint() - self._press).manhattanLength()
                >= QApplication.startDragDistance()):
            self._press = None
            self.dragStarted.emit(self.idx)
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        self._press = None
        super().mouseReleaseEvent(e)

    def contextMenuEvent(self, e):
        self.menuRequested.emit(self.idx, e.globalPos())

    def mouseDoubleClickEvent(self, e):
        self.doubleClicked.emit(self.idx)


class CardGrid(QScrollArea):
    sizeChanged = Signal(int)
    selectionChanged = Signal(int, bool)       # (indeks, videoyu otomatik oynat)
    fullscreenRequested = Signal(int)
    countChanged = Signal(int)
    menuRequested = Signal(object, object)   # (seçili indeksler, ekran konumu)
    doubleClicked = Signal(int)
    deleteRequested = Signal(int)
    showRequested = Signal(int)
    dragFinished = Signal()

    def __init__(self, items_ref):
        super().__init__()
        self.items_ref = items_ref
        self.setWidgetResizable(True)
        self.inner = QWidget()
        self.lay = QGridLayout(self.inner)
        self.lay.setSpacing(10)
        self.lay.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.setWidget(self.inner)
        self.cards = {}
        self.order = []
        self._cols = 0
        self._cursor = None
        self.section_fn = None      # idx -> (anahtar, başlık): kartları tarih başlıklarıyla böl
        self.section_totals = {}    # başlıktaki dosya sayısı (grubun tamamı için)
        self._headers = []
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.card_size = THUMB
        self.before_drag = None
        self.more_btn = QPushButton(self.inner)
        self.more_btn.setMinimumHeight(42)
        self.more_btn.setStyleSheet("QPushButton{background:#e0e7ff;border:1px solid #6366f1;"
                                    "border-radius:6px;font-weight:600}")
        self.more_btn.hide()

    def clear(self):
        self._drop_headers()
        for c in self.cards.values():
            self.lay.removeWidget(c)
            c.deleteLater()
        self.cards, self.order = {}, []
        self._cursor = None
        self.set_more(None)
        self.countChanged.emit(0)

    def set_more(self, text):
        self.lay.removeWidget(self.more_btn)
        if text:
            self.more_btn.setText(text)
            self.more_btn.show()
        else:
            self.more_btn.hide()

    def add(self, card):
        card.clicked.connect(self._on_click)
        card.doubleClicked.connect(self.doubleClicked)
        card.deleteClicked.connect(self.deleteRequested)
        card.showClicked.connect(self.showRequested)
        card.dragStarted.connect(self._start_drag)
        card.menuRequested.connect(self._card_menu)
        self.cards[card.idx] = card
        self.order.append(card.idx)

    def _columns(self):
        return max(1, (self.viewport().width() - 12) // (self.card_size + 30))

    def _drop_headers(self):
        for h in self._headers:
            self.lay.removeWidget(h)
            h.deleteLater()
        self._headers = []

    def relayout(self):
        for c in self.cards.values():
            self.lay.removeWidget(c)
        self.lay.removeWidget(self.more_btn)
        self._drop_headers()
        self._cols = cols = self._columns()
        if self.section_fn is None:
            for n, idx in enumerate(self.order):
                self.lay.addWidget(self.cards[idx], n // cols, n % cols)
            row = (len(self.order) + cols - 1) // cols
        else:
            secs = [self.section_fn(i) for i in self.order]
            counts = {}
            for k, _t in secs:
                counts[k] = counts.get(k, 0) + 1
            row, col, last = 0, 0, object()
            for idx, (k, title) in zip(self.order, secs):
                if k != last:
                    if col:
                        row, col = row + 1, 0
                    h = QLabel(f"📅  {title}   <span style='color:#888;font-weight:400'>· "
                               f"{self.section_totals.get(k, counts[k])} dosya</span>")
                    h.setStyleSheet("font-size:14px;font-weight:600;padding:10px 2px 2px 2px;"
                                    "border-bottom:1px solid #d1d5db")
                    self.lay.addWidget(h, row, 0, 1, cols)
                    self._headers.append(h)
                    row, last = row + 1, k
                self.lay.addWidget(self.cards[idx], row, col)
                col += 1
                if col == cols:
                    row, col = row + 1, 0
            if col:
                row += 1
        if not self.more_btn.isHidden():
            self.lay.addWidget(self.more_btn, row, 0, 1, cols)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self._columns() != self._cols:
            self.relayout()

    def set_card_size(self, size):
        size = max(THUMB_MIN, min(THUMB_MAX, int(size)))
        if size == self.card_size:
            return
        self.card_size = size
        for c in self.cards.values():
            c.set_size(size)
        self.relayout()
        self.sizeChanged.emit(size)

    def wheelEvent(self, e):
        # Ctrl + tekerlek: küçük resimleri büyüt / küçült (düz tekerlek kaydırır)
        if e.modifiers() & Qt.KeyboardModifier.ControlModifier:
            step = 20 if e.angleDelta().y() > 0 else -20
            self.set_card_size(self.card_size + step)
            e.accept()
            return
        super().wheelEvent(e)

    def remove(self, idxs):
        # klavyeyle hızlı silme: silinen kartın yerine gelen kart önizlensin (seçilmez)
        follow = None
        if self._cursor in idxs and self._cursor in self.order:
            follow = self.order.index(self._cursor)
        for i in idxs:
            c = self.cards.pop(i, None)
            if c is not None:
                self.lay.removeWidget(c)
                c.deleteLater()
                self.order.remove(i)
        self.relayout()
        if follow is not None and self.order:
            nxt = self.order[min(follow, len(self.order) - 1)]
            self.set_current(nxt, autoplay=False)
            QTimer.singleShot(0, lambda: self.ensure_visible(nxt))
        self.countChanged.emit(len(self.selected()))

    def ensure_visible(self, idx):
        c = self.cards.get(idx)
        if c is not None:
            self.ensureWidgetVisible(c, 20, 20)

    def keyPressEvent(self, e):
        if not self.order:
            return super().keyPressEvent(e)
        k = _kv(e.key())
        K = Qt.Key
        cur = self._cursor if self._cursor in self.order else None
        pos = self.order.index(cur) if cur is not None else -1
        cols = max(1, self._cols)
        moves = {_kv(K.Key_Right): 1, _kv(K.Key_Left): -1, _kv(K.Key_Down): cols,
                 _kv(K.Key_Up): -cols}
        if k in moves:
            new = 0 if pos < 0 else max(0, min(len(self.order) - 1, pos + moves[k]))
        elif k == _kv(K.Key_Home):
            new = 0
        elif k == _kv(K.Key_End):
            new = len(self.order) - 1
        elif k == _kv(K.Key_Space):
            self.fullscreenRequested.emit(cur if cur is not None else self.order[0])
            return
        elif k in (_kv(K.Key_Return), _kv(K.Key_Enter)) and cur is not None:
            self.doubleClicked.emit(cur)
            return
        else:
            return super().keyPressEvent(e)
        idx = self.order[new]
        if e.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self.cards[idx].set_selected(True)  # Shift + ok: seçime ekle
            self.set_current(idx, autoplay=False)
            self.countChanged.emit(len(self.selected()))
        else:
            self.set_current(idx, autoplay=False)  # ok tuşları sadece önizlemeyi gezdirir
        self.ensure_visible(idx)

    def selected(self):
        return [i for i in self.order if self.cards[i].selected]

    def set_current(self, idx, autoplay=True):
        """Kartı önizlemeye alır (turuncu çerçeve); seçimi DEĞİŞTİRMEZ."""
        if self._cursor != idx:
            old = self.cards.get(self._cursor)
            if old is not None:
                old.set_current(False)
        self._cursor = idx
        c = self.cards.get(idx)
        if c is not None:
            c.set_current(True)
        self.selectionChanged.emit(idx, autoplay)

    def select_only(self, idx, autoplay=True):
        for i, c in self.cards.items():
            c.set_selected(i == idx)
        self.set_current(idx, autoplay)
        self.countChanged.emit(1)

    def set_keep(self, keep_idx):
        for i, c in self.cards.items():
            c.set_keep(keep_idx is not None and i == keep_idx)

    def _on_click(self, idx, toggle):
        """Karta tıklama: sadece önizle. toggle (○ Seç düğmesi ya da Ctrl+tık): seçimi aç/kapat.
        Başka karta tıklamak mevcut seçimleri kaldırmaz."""
        self.setFocus()
        if toggle:
            c = self.cards[idx]
            c.set_selected(not c.selected)
            self.set_current(idx, autoplay=False)
            self.countChanged.emit(len(self.selected()))
        else:
            self.set_current(idx)

    def _card_menu(self, idx, pos):
        # seçili karta sağ tık: menü seçililer için; seçili olmayana: sadece o kart için
        # (seçim değişmez)
        self.set_current(idx, autoplay=False)
        self.menuRequested.emit(self.selected() if self.cards[idx].selected else [idx], pos)

    def select_all(self):
        for c in self.cards.values():
            c.set_selected(True)
        self.countChanged.emit(len(self.cards))

    def clear_selection(self):
        for c in self.cards.values():
            c.set_selected(False)
        self.countChanged.emit(0)

    def invert_selection(self):
        for c in self.cards.values():
            c.set_selected(not c.selected)
        self.countChanged.emit(len(self.selected()))

    def _start_drag(self, idx):
        sel = self.selected()
        if idx not in sel:
            sel = [idx]  # seçili olmayan kart sürüklendi: sadece o taşınır, seçim değişmez
        if self.before_drag:
            self.before_drag([self.items_ref()[i]["path"] for i in sel])
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(self.items_ref()[i]["path"]) for i in sel])
        drag = QDrag(self)
        drag.setMimeData(mime)
        pm = self.cards[idx].img.pixmap()
        if pm is not None and not pm.isNull():
            pm = pm.scaled(96, 96, Qt.AspectRatioMode.KeepAspectRatio,
                           Qt.TransformationMode.SmoothTransformation)
            if len(sel) > 1:  # sağ üstte dosya sayısı
                canvas = QPixmap(pm.width() + 18, pm.height() + 18)
                canvas.fill(Qt.GlobalColor.transparent)
                p = QPainter(canvas)
                p.setRenderHint(QPainter.RenderHint.Antialiasing)
                p.drawPixmap(0, 18, pm)
                p.setBrush(QColor("#2563eb"))
                p.setPen(QColor("white"))
                d = 34
                p.drawEllipse(canvas.width() - d, 0, d - 1, d - 1)
                f = QFont()
                f.setBold(True)
                f.setPixelSize(14)
                p.setFont(f)
                p.drawText(canvas.width() - d, 0, d, d, Qt.AlignmentFlag.AlignCenter, str(len(sel)))
                p.end()
                pm = canvas
            drag.setPixmap(pm)
        drag.exec(Qt.DropAction.MoveAction | Qt.DropAction.CopyAction, Qt.DropAction.MoveAction)
        self.dragFinished.emit()


# ----------------------------------------------------------------------------
# Taşıma klasörleri paneli (üzerine bırakılan dosyaları taşır)
# ----------------------------------------------------------------------------

class FolderPanel(QListWidget):
    filesDropped = Signal(list, str)
    changed = Signal()

    def __init__(self):
        super().__init__()
        self.setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DropOnly)
        self.setIconSize(QSize(30, 30))
        self.setSpacing(3)
        self.setWordWrap(True)
        self.dir_icon = self.style().standardIcon(QStyle.StandardPixmap.SP_DirIcon)

    def add_folder(self, path):
        path = os.path.normpath(path)
        for i in range(self.count()):
            if norm(self.item(i).data(ROLE)) == norm(path):
                return
        it = QListWidgetItem(self.dir_icon, f"{os.path.basename(path) or path}\n{path}")
        it.setData(ROLE, path)
        it.setToolTip(path)
        self.addItem(it)
        self.changed.emit()

    def folders(self):
        return [self.item(i).data(ROLE) for i in range(self.count())]

    def _over(self, e):
        if not e.mimeData().hasUrls():
            e.ignore()
            return
        it = self.itemAt(e.position().toPoint())
        if it is not None:
            self.setCurrentItem(it)
            e.setDropAction(Qt.DropAction.MoveAction)
        else:
            self.clearSelection()
            e.setDropAction(Qt.DropAction.CopyAction)
        e.accept()

    def dragEnterEvent(self, e):
        self._over(e)

    def dragMoveEvent(self, e):
        self._over(e)

    def dropEvent(self, e):
        urls = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        it = self.itemAt(e.position().toPoint())
        if it is None:
            # boş alana klasör bırakıldıysa listeye ekle
            for d in (u for u in urls if os.path.isdir(u)):
                self.add_folder(d)
            e.setDropAction(Qt.DropAction.CopyAction)
            e.accept()
            return
        files = [u for u in urls if os.path.isfile(u)]
        if files:
            self.filesDropped.emit(files, it.data(ROLE))
        e.setDropAction(Qt.DropAction.MoveAction)
        e.accept()


# ----------------------------------------------------------------------------
# Ana pencere
# ----------------------------------------------------------------------------

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"{APP_NAME}  {hakkinda.SURUM}")
        self.resize(1400, 860)
        self.settings = QSettings("BenzerFotografBul", "Uygulama")
        self.items, self.groups, self.errors = [], [], []
        self.path_index = {}
        self.current_gid = None
        self.preview_idx = None
        self.last_root = ""
        self.crit_desc = ""
        self.browse = False
        self._pending_browse = False
        self.mode = "match"
        self._pending_mode = "match"
        self._pending_meta = None
        self.face_meta = []
        self.group_names = {}
        self._thumb_jobs = []
        self._dates = {}
        self.groupby_unit = None
        self._pending = []
        self.undo_stack = []
        self.reviewed = set()
        self.group_icons = {}
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(4000)
        self._save_timer.timeout.connect(self.save_session)
        self.twin = {}
        self.group_descs = {}
        self._stage_roots = set()
        self.root_b = ""
        self._viewer = None
        self._thumb_pool = None
        self.scan_gen = 0
        self.thread = None
        self.worker = None
        self._build_ui()
        self._load_settings()

    # ---------------- arayüz ----------------
    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)

        # --- 1. satır: klasör + başlat
        top = QHBoxLayout()
        self.btn_scan = QPushButton("📁  Klasör seç")
        self.btn_scan.setMinimumHeight(34)
        self.btn_scan.clicked.connect(self.choose_folder)
        self.lbl_folder = QLabel("<i>Henüz klasör seçilmedi</i>")
        self.lbl_folder.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.btn_start = QPushButton("▶  Taramayı başlat")
        self.btn_start.setMinimumHeight(34)
        self.btn_start.setStyleSheet("QPushButton{background:#2563eb;color:white;font-weight:600;"
                                     "padding:4px 18px;border-radius:5px}"
                                     "QPushButton:disabled{background:#9ca3af}")
        self.btn_start.clicked.connect(self.start_clicked)
        self.btn_stop = QPushButton("Durdur")
        self.btn_stop.setEnabled(False)
        self.btn_stop.clicked.connect(self.stop_scan)
        self.bar = QProgressBar()
        self.bar.setMinimumWidth(220)
        self.bar.setVisible(False)
        self.btn_folders = QPushButton("📁 Taşıma klasörlerini gizle")
        self.btn_folders.setCheckable(True)
        self.btn_folders.setToolTip("Gizleyince önizleme büyür")
        self.btn_folders.toggled.connect(self._toggle_folders)
        top.addWidget(self.btn_scan)
        top.addWidget(self.btn_start)
        top.addWidget(self.btn_stop)
        top.addWidget(self.bar)
        top.addWidget(self.lbl_folder, 1)
        self.btn_prev = QPushButton("◀ Önceki grup")
        self.btn_prev.setToolTip("Önceki grup (Page Up)")
        self.btn_prev.clicked.connect(lambda: self._step_group(-1))
        self.btn_next = QPushButton("Sonraki grup ▶")
        self.btn_next.setToolTip("Sonraki grup (Page Down)")
        self.btn_next.clicked.connect(lambda: self._step_group(1))
        self.btn_left = QPushButton("◀ Sol paneli gizle")
        self.btn_left.setCheckable(True)
        self.btn_left.setToolTip("Grup/klasör listesini gizleyerek çalışma alanını genişletir")
        self.btn_left.toggled.connect(self._toggle_left)
        self.btn_pending = QPushButton()
        self.btn_pending.setMinimumHeight(34)
        self.btn_pending.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_pending.setStyleSheet(
            "QPushButton{background:#dc2626;color:white;font-weight:700;padding:4px 14px;"
            "border-radius:5px;border:2px solid #991b1b}"
            "QPushButton:hover{background:#b91c1c}")
        self.btn_pending.setToolTip(
            "Sildiğiniz dosyalar şu an gizli bir klasörde bekliyor (Ctrl+Z ile geri alınabilir).\n"
            "Tıklayınca hepsi Geri Dönüşüm Kutusu'na gönderilir; sonrasında Ctrl+Z çalışmaz.\n"
            "Basmazsanız program kapanırken otomatik gönderilir.")
        self.btn_pending.clicked.connect(self.send_pending_to_trash)
        self.btn_pending.setVisible(False)
        top.addWidget(self.btn_pending)
        self.btn_undo = QPushButton("↶ Geri al")
        self.btn_undo.setToolTip("Son işlemi geri al (Ctrl+Z)")
        self.btn_undo.setEnabled(False)
        self.btn_undo.clicked.connect(self.undo)
        self.btn_tools = QPushButton("🧰 Araçlar ▾")
        self.btn_tools.setToolTip("Tarihe göre klasörlere ayırma, toplu yeniden adlandırma…")
        self.btn_tools.clicked.connect(self._tools_menu)
        self.btn_about = QPushButton("ℹ Hakkında")
        self.btn_about.setToolTip("Program hakkında: özellikler, nasıl yapıldı, sürüm geçmişi")
        self.btn_about.clicked.connect(lambda: AboutDialog(self).exec())
        for w in (self.btn_undo, self.btn_tools, self.btn_left, self.btn_folders, self.btn_about):
            top.addWidget(w)
        root.addLayout(top)

        # --- 2. satır: tarama seçenekleri
        box = QGroupBox()
        bv = QVBoxLayout(box)
        bv.setContentsMargins(8, 4, 8, 6)
        self.btn_opts = QPushButton()
        self.btn_opts.setCheckable(True)
        self.btn_opts.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_opts.setToolTip("Tıklayarak tarama seçeneklerini gizleyin / gösterin")
        self.btn_opts.setStyleSheet("QPushButton{border:0;text-align:left;font-weight:600;"
                                    "padding:2px}QPushButton:hover{color:#2563eb}")
        self.btn_opts.toggled.connect(self._toggle_opts)
        bv.addWidget(self.btn_opts)
        self.opts_body = QWidget()
        bv.addWidget(self.opts_body)
        g = QGridLayout(self.opts_body)
        g.setContentsMargins(0, 0, 0, 0)
        g.setHorizontalSpacing(14)
        self.chk_visual = QCheckBox("Görsel benzerlik")
        self.chk_visual.setToolTip("Görüntünün içeriğine bakar: farklı isimle kaydedilmiş, küçültülmüş, "
                                   "sıkıştırılmış ya da hafif düzenlenmiş kopyaları bulur.")
        self.spin = QSpinBox()
        self.spin.setRange(2, 16)
        self.spin.setValue(8)
        self.spin.setPrefix("hassasiyet ")
        self.spin.setToolTip("Düşük = sadece neredeyse aynılar, yüksek = daha gevşek eşleştirme")
        self.chk_md5 = QCheckBox("Birebir aynı içerik")
        self.chk_md5.setToolTip("Dosyanın içeriği bit bit aynı olmalı (adı ve tarihi farklı olabilir). "
                                "En güvenli seçenektir.")
        self.chk_name = QCheckBox("Aynı dosya adı")
        self.chk_name.setToolTip("Uzantı ve büyük/küçük harf önemsizdir; 'foto (1).jpg', "
                                 "'foto - Kopya.jpg' gibi kopya ekleri yok sayılır.")
        self.chk_size = QCheckBox("Aynı dosya boyutu")
        self.chk_size.setToolTip("Dosya boyutu byte byte aynı olmalı.")
        self.chk_res = QCheckBox("Aynı çözünürlük")
        self.chk_res.setToolTip("Ek koşul: eşleşen dosyaların genişlik × yükseklik (piksel) değerleri "
                                "de aynı olmalı.")
        self.chk_date = QCheckBox("Aynı tarih")
        self.chk_date.setToolTip("Ek koşul: eşleşen dosyaların çekim ya da kayıt tarihi de aynı olmalı.")
        self.cmb_date_src = QComboBox()
        self.cmb_date_src.addItem("çekim tarihi (yoksa dosya tarihi)", "exif")
        self.cmb_date_src.addItem("dosya tarihi", "file")
        self.cmb_date_src.setToolTip("Çekim tarihi: fotoğraf makinesinin/telefonun fotoğrafa yazdığı "
                                     "tarih (EXIF). Kopyalanınca değişmez.\nDosya tarihi: dosyanın "
                                     "son değiştirildiği tarih.")
        self.cmb_date_prec = QComboBox()
        self.cmb_date_prec.addItem("aynı saniye", "sec")
        self.cmb_date_prec.addItem("aynı dakika", "min")
        self.cmb_date_prec.addItem("aynı gün", "day")
        self.cmb_logic = QComboBox()
        self.cmb_logic.addItem("HEPSİ uysun", "and")
        self.cmb_logic.addItem("HERHANGİ BİRİ uysun", "or")
        self.cmb_logic.setToolTip("Birden fazla seçenek işaretliyse:\nHEPSİ: örn. aynı ad VE aynı "
                                  "boyut olanlar (daha sıkı)\nHERHANGİ BİRİ: aynı ad VEYA aynı boyut "
                                  "olanlar (daha geniş)")
        def pair(*ws):
            w = QWidget()
            h = QHBoxLayout(w)
            h.setContentsMargins(0, 0, 0, 0)
            for x in ws:
                h.addWidget(x)
            h.addStretch(1)
            return w

        self.cmb_action = QComboBox()
        self.cmb_action.addItem("🔍 Benzer / aynı FOTOĞRAFLARI bul", "match_photos")
        self.cmb_action.addItem("🔍 Benzer / aynı VİDEOLARI bul", "match_videos")
        self.cmb_action.addItem("🔍 Benzer / aynı fotoğraf VE videoları bul", "match_all")
        self.cmb_action.addItem("📷 Bütün fotoğrafları listele (eşleştirme yok)", "photos")
        self.cmb_action.addItem("🎬 Bütün videoları listele (eşleştirme yok)", "videos")
        self.cmb_action.addItem("👤 Kişilere göre grupla (yüz tanıma)", "faces")
        self.cmb_action.addItem("📍 Aynı mekanda çekilenleri grupla (farklı zamanlarda da olsa)", "places")
        self.cmb_action.addItem("🗑 Kötü fotoğrafları bul (bulanık, karanlık, ekran görüntüsü…)", "bad")
        self.cmb_action.addItem("📂 İki klasörü karşılaştır (biri diğerinde var mı?)", "compare")
        self.cmb_action.setItemData(6, "Aynı salon, aynı plaj, aynı otel odası… farklı günlerde ya da "
                                    "farklı açılardan çekilmiş olsa da aynı grupta toplanır.\nFotoğrafta "
                                    "GPS konumu varsa o da kullanılır; yoksa fotoğrafın görüntüsüne bakılır. "
                                    "Her şey bilgisayarınızda yapılır.\nİlk kullanımda mekan tanıma modeli "
                                    "(~85 MB) bir kez indirilir. İlk tarama yavaştır (saniyede ~3-5 "
                                    "fotoğraf);\nsonuçlar saklanır, sonraki taramalarda sadece yeni "
                                    "fotoğraflar incelenir.", Qt.ItemDataRole.ToolTipRole)
        self.cmb_action.setItemData(7, "Bulanık, çok karanlık, boş/tek renk, aşırı parlak fotoğrafları, "
                                    "ekran görüntülerini,\nWhatsApp'tan gelenleri ve çok küçük resimleri "
                                    "ayrı gruplarda toplar.", Qt.ItemDataRole.ToolTipRole)
        self.cmb_action.setItemData(8, "Örn. telefon yedeğindeki fotoğraflardan hangileri arşivde zaten "
                                    "var, hangileri yok?\nBirebir aynı ya da görsel olarak benzer "
                                    "dosyalar eşleştirilir.", Qt.ItemDataRole.ToolTipRole)
        self.cmb_action.setItemData(2, "Videolar fotoğraflardan çok daha yavaş taranır.",
                                    Qt.ItemDataRole.ToolTipRole)
        self.cmb_action.setItemData(5, "Fotoğraflardaki yüzleri bulur ve aynı kişiye ait fotoğrafları "
                                    "gruplar.\nAyrıca 'yüz olan' ve 'yüz olmayan' fotoğrafları ayırır. "
                                    "Her şey bilgisayarınızda yapılır.\nİlk kullanımda yüz tanıma "
                                    "modelleri (~40 MB) bir kez indirilir.", Qt.ItemDataRole.ToolTipRole)
        self.cmb_action.setToolTip("Ne yapılacağını seçin.\n🔍 Benzer/aynı … bul: aşağıdaki ölçütlere "
                                   "göre kopyaları gruplar.\n📷/🎬 … listele: eşleştirme yapmaz, "
                                   "tüm dosyaları klasör klasör gösterir.")
        f = self.cmb_action.font()
        f.setBold(True)
        self.cmb_action.setFont(f)
        g.addWidget(pair(QLabel("<b>İşlem:</b>"), self.cmb_action), 0, 0, 1, 3)
        self.cmb_preset = QComboBox()
        self.cmb_preset.addItem("✎ Özel ayar (aşağıdan seçin)")
        for title, tip, _ in PRESETS:
            self.cmb_preset.addItem(title)
            self.cmb_preset.setItemData(self.cmb_preset.count() - 1, tip,
                                        Qt.ItemDataRole.ToolTipRole)
        self.cmb_preset.setToolTip("Hazır ayarlardan birini seçince aşağıdaki seçenekler kendiliğinden "
                                   "işaretlenir.\nSonra istediğiniz gibi değiştirebilirsiniz.")
        self.cmb_preset.activated.connect(self._apply_preset)
        self.preset_w = pair(QLabel("<b>Hazır ayar:</b>"), self.cmb_preset)
        g.addWidget(self.preset_w, 0, 3, 1, 4)
        self.lbl_nomatch = QLabel("")
        self.lbl_nomatch.setStyleSheet("color:#2563eb;padding:4px 0")
        g.addWidget(self.lbl_nomatch, 1, 0, 1, 7)
        self.cmp_row = QWidget()
        ch = QHBoxLayout(self.cmp_row)
        ch.setContentsMargins(0, 0, 0, 0)
        ch.addWidget(QLabel("<b>1. klasör:</b> yukarıda seçili klasör    <b>2. klasör:</b>"))
        self.lbl_root_b = QLabel("<i>seçilmedi</i>")
        ch.addWidget(self.lbl_root_b, 1)
        b_rb = QPushButton("📁 2. klasörü seç…")
        b_rb.clicked.connect(self._choose_root_b)
        ch.addWidget(b_rb)
        self.chk_cmp_videos = QCheckBox("Videoları da karşılaştır (yavaş)")
        ch.addWidget(self.chk_cmp_videos)
        g.addWidget(self.cmp_row, 3, 0, 1, 7)
        self.root_b_sel = ""
        self.crit_box = QWidget()
        g2 = QGridLayout(self.crit_box)
        g2.setContentsMargins(0, 0, 0, 0)
        g2.setHorizontalSpacing(14)
        g.addWidget(self.crit_box, 2, 0, 1, 7)
        self.lbl_main = QLabel("<b>Ana ölçütler:</b>")
        self.lbl_main.setToolTip("Dosyaların eşleşme sebebi. En az birini seçin.")
        g2.addWidget(self.lbl_main, 0, 0)
        g2.addWidget(pair(self.chk_visual, self.spin), 0, 1)
        g2.addWidget(self.chk_md5, 0, 2)
        g2.addWidget(self.chk_name, 0, 3)
        g2.addWidget(self.chk_size, 0, 4)
        self.lbl_logic = QLabel("Birden fazla ana ölçüt seçiliyse:")
        g2.addWidget(pair(self.lbl_logic, self.cmb_logic), 0, 5)
        self.lbl_extra = QLabel("<b>Ek koşullar:</b>")
        self.lbl_extra.setToolTip("Ek koşullar tek başına eşleşme sebebi değildir; seçilirse ana "
                                  "ölçütlerle eşleşen dosyalarda HER ZAMAN aynı olmaları gerekir.\n"
                                  "(Örn. aynı telefonun binlerce fotoğrafı aynı çözünürlüktedir.)")
        g2.addWidget(self.lbl_extra, 1, 0)
        g2.addWidget(self.chk_res, 1, 1)
        g2.addWidget(pair(self.chk_date, self.cmb_date_src, self.cmb_date_prec), 1, 2, 1, 3)
        g2.setColumnStretch(6, 1)
        g.setColumnStretch(6, 1)
        root.addWidget(box)
        self.crit_checks = (self.chk_visual, self.chk_md5, self.chk_name, self.chk_size,
                            self.chk_res, self.chk_date)
        for c in self.crit_checks:
            c.toggled.connect(self._update_options)
        self.cmb_action.currentIndexChanged.connect(self._update_options)
        self._applying_preset = False
        for w in (self.chk_visual, self.chk_md5, self.chk_name, self.chk_size, self.chk_res,
                  self.chk_date):
            w.toggled.connect(self._sync_preset)
        for w in (self.cmb_logic, self.cmb_date_src, self.cmb_date_prec):
            w.currentIndexChanged.connect(self._sync_preset)
        self.spin.valueChanged.connect(self._sync_preset)

        self.lbl_status = QLabel("Başlamak için bir klasör seçin, seçenekleri ayarlayın ve "
                                 "\"Taramayı başlat\"a basın.")
        self.lbl_status.setStyleSheet("color:#374151;padding:2px 0")
        root.addWidget(self.lbl_status)

        split = QSplitter(Qt.Orientation.Horizontal)
        root.addWidget(split, 1)

        # sol: gruplar
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        self.lbl_groups = QLabel("<b>Benzer gruplar</b>")
        lv.addWidget(self.lbl_groups)
        self.groupby_row = QWidget()
        gr = QHBoxLayout(self.groupby_row)
        gr.setContentsMargins(0, 2, 0, 2)
        gr.addWidget(QLabel("Grupla:"))
        self.cmb_groupby = QComboBox()
        self.cmb_groupby.setToolTip("Dosyaları tarihe göre grupla: aynı gün, hafta, ay ya da yıl.\n"
                                    "Tarih olarak çekim tarihi kullanılır; yoksa dosya adındaki "
                                    "tarih, o da yoksa dosya tarihi.")
        gr.addWidget(self.cmb_groupby, 1)
        self.btn_order = QPushButton("⬇ Yeni")
        self.btn_order.setCheckable(True)
        self.btn_order.setToolTip("Sıralama: en yeni önce / en eski önce")
        self.btn_order.setFixedWidth(64)
        gr.addWidget(self.btn_order)
        lv.addWidget(self.groupby_row)
        self.groupby_row.hide()
        self.cmb_groupby.activated.connect(lambda _i: self._apply_grouping())
        self.btn_order.toggled.connect(self._order_toggled)
        self.group_list = QListWidget()
        self.group_list.setIconSize(QSize(56, 56))
        self.group_list.setSpacing(2)
        self.group_list.currentItemChanged.connect(self._group_changed)
        self.group_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.group_list.customContextMenuRequested.connect(self._group_menu)
        lv.addWidget(self.group_list, 1)
        self.btn_errors = QPushButton("Okunamayan dosyalar")
        self.btn_errors.setVisible(False)
        self.btn_errors.clicked.connect(self.show_errors)
        lv.addWidget(self.btn_errors)
        self.left_panel = left
        split.addWidget(left)

        # orta: fotoğraflar
        mid = QWidget()
        mv = QVBoxLayout(mid)
        mv.setContentsMargins(0, 0, 0, 0)
        trow = QHBoxLayout()
        self.lbl_group_title = QLabel("")
        self.lbl_group_title.setStyleSheet("font-size:15px;font-weight:600")
        self.lbl_group_title.setMinimumWidth(60)
        self.lbl_group_title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        trow.addWidget(self.lbl_group_title, 1)
        self.lbl_sel = QLabel("")
        self.lbl_sel.setStyleSheet("background:#2563eb;color:white;border-radius:10px;"
                                   "padding:3px 12px;font-weight:600")
        trow.addWidget(self.lbl_sel)
        self.btn_sel_del = QPushButton("🗑 Sil")
        self.btn_sel_del.setToolTip("Seçili dosyaları sil (önce sorar; Ctrl+Z ile geri alınabilir)")
        self.btn_sel_del.setStyleSheet("QPushButton{background:#dc2626;color:white;font-weight:600;"
                                       "padding:4px 10px;border-radius:5px}"
                                       "QPushButton:hover{background:#b91c1c}")
        self.btn_sel_del.clicked.connect(lambda: self.delete_selected(ask=True))
        self.btn_sel_move = QPushButton("➡ Taşı ▾")
        self.btn_sel_move.setToolTip("Seçili dosyaları başka bir klasöre taşı")
        self.btn_sel_move.clicked.connect(lambda: self._sel_target_menu("move"))
        self.btn_sel_copy = QPushButton("📑 Kopyala ▾")
        self.btn_sel_copy.setToolTip("Seçili dosyaları başka bir klasöre kopyala")
        self.btn_sel_copy.clicked.connect(lambda: self._sel_target_menu("copy"))
        self.btn_clear_sel = QPushButton("✕")
        self.btn_clear_sel.setFixedWidth(30)
        self.btn_clear_sel.setToolTip("Seçimi kaldır (Esc)")
        # mavi "✓ N dosya seçili" etiketinin yanındaki küçük düğme: seçim menüsünü açar
        self.btn_sel_menu = QPushButton("▾")
        self.btn_sel_menu.setFixedWidth(28)
        self.btn_sel_menu.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_sel_menu.setToolTip("Seçim: tümünü seç, tersine çevir, seçimi kaldır")
        self.btn_sel_menu.setStyleSheet("QPushButton{background:#2563eb;color:white;border:0;"
                                        "border-radius:10px;font-weight:700;padding:3px 0}"
                                        "QPushButton:hover{background:#1d4ed8}")
        self.btn_sel_menu.clicked.connect(self._sel_menu)
        self.sel_widgets = (self.lbl_sel, self.btn_sel_menu, self.btn_sel_del, self.btn_sel_move,
                            self.btn_sel_copy, self.btn_clear_sel)
        for w in self.sel_widgets[1:]:
            trow.addWidget(w)
        for w in self.sel_widgets:
            w.hide()
        trow.addSpacing(10)
        trow.addWidget(self.btn_prev)
        trow.addWidget(self.btn_next)
        trow.addSpacing(10)
        self.size_slider = QSlider(Qt.Orientation.Horizontal)
        self.size_slider.setRange(THUMB_MIN, THUMB_MAX)
        self.size_slider.setValue(THUMB)
        self.size_slider.setFixedWidth(120)
        self.size_slider.setToolTip("Küçük resim boyutu (fotoğrafların üzerinde Ctrl + tekerlek de olur)")
        trow.addWidget(self.size_slider)
        mv.addLayout(trow)
        self.grid = CardGrid(lambda: self.items)
        self.grid.doubleClicked.connect(lambda i: open_file(self.items[i]["path"]))
        self.grid.selectionChanged.connect(self._preview)
        self.grid.fullscreenRequested.connect(self.open_viewer)
        self.grid.deleteRequested.connect(lambda i: self._trash([self.items[i]["path"]]))
        self.grid.showRequested.connect(lambda i: show_in_explorer(self.items[i]["path"]))
        self.grid.dragFinished.connect(self._after_drag)
        self.grid.before_drag = self._release_files
        self.grid.more_btn.clicked.connect(self._load_more)
        self.grid.countChanged.connect(self._on_sel_count)
        self.grid.menuRequested.connect(self._file_menu)
        self.btn_clear_sel.clicked.connect(self.grid.clear_selection)
        self.size_slider.valueChanged.connect(self.grid.set_card_size)
        self.grid.sizeChanged.connect(self._on_card_size)
        mv.addWidget(self.grid, 1)

        split.addWidget(mid)

        # sağ: klasörler + önizleme
        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        self.folder_box = QWidget()
        fv = QVBoxLayout(self.folder_box)
        fv.setContentsMargins(0, 0, 0, 0)
        rv.addWidget(self.folder_box, 1)
        fv.addWidget(QLabel("<b>Taşıma klasörleri</b>"))
        tip = QLabel("Fotoğrafları bir klasörün üzerine sürükleyip bırakın, oraya taşınır. "
                     "Gezgin'den buraya klasör sürükleyerek de ekleyebilirsiniz.")
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#555")
        fv.addWidget(tip)
        self.folders = FolderPanel()
        self.folders.filesDropped.connect(self._on_folder_drop)
        self.folders.changed.connect(self._save_folders)
        self.folders.itemDoubleClicked.connect(lambda it: open_file(it.data(ROLE)))
        fv.addWidget(self.folders, 1)
        frow = QHBoxLayout()
        b_add = QPushButton("+ Klasör ekle")
        b_add.clicked.connect(self._add_folder_dialog)
        b_rem = QPushButton("Listeden çıkar")
        b_rem.clicked.connect(self._remove_folder)
        frow.addWidget(b_add)
        frow.addWidget(b_rem)
        fv.addLayout(frow)
        line = QFrame()
        line.setFrameShape(QFrame.Shape.HLine)
        fv.addWidget(line)
        rv.addWidget(QLabel("<b>Önizleme</b>"))
        self.preview = ZoomView()
        self.preview.menuRequested.connect(self._preview_menu)
        self.preview_stack = QStackedWidget()
        self.preview_stack.addWidget(self.preview)
        self.player = None
        if MEDIA_OK:
            try:
                self.player = VideoPlayer()
                self.player.menuRequested.connect(self._preview_menu)
                self.preview_stack.addWidget(self.player)
            except Exception:
                self.player = None
        rv.addWidget(self.preview_stack, 2)
        self.lbl_info = QLabel("")
        self.lbl_info.setWordWrap(True)
        self.lbl_info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        rv.addWidget(self.lbl_info)
        split.addWidget(right)
        split.setSizes([280, 800, 360])

        self._shortcuts = []
        for key, fn in ((Qt.Key.Key_Delete, self.delete_selected),
                        (Qt.Key.Key_Escape, self.grid.clear_selection),
                        (QKeySequence.StandardKey.SelectAll, self.select_all_in_group),
                        (QKeySequence.StandardKey.Copy, self._copy_selected),
                        (QKeySequence.StandardKey.Undo, self.undo),
                        (Qt.Key.Key_F2, self._rename_current),
                        (Qt.Key.Key_PageDown, lambda: self._step_group(1)),
                        (Qt.Key.Key_PageUp, lambda: self._step_group(-1))):
            sc = QShortcut(QKeySequence(key), self)
            sc.activated.connect(fn)
            self._shortcuts.append(sc)
        self._set_actions_enabled(False)

    def _set_actions_enabled(self, on):
        for b in (self.btn_prev, self.btn_next):
            b.setEnabled(on)

    # ---------------- ayarlar ----------------
    def _apply_preset(self, idx):
        if idx <= 0:
            return
        c = PRESETS[idx - 1][2]
        self._applying_preset = True
        try:
            if not self._is_match():
                self.cmb_action.setCurrentIndex(0)  # benzer fotoğrafları bul
            self.chk_visual.setChecked(c["visual"])
            self.chk_md5.setChecked(c["md5"])
            self.chk_name.setChecked(c["name"])
            self.chk_size.setChecked(c["size"])
            self.chk_res.setChecked(c["res"])
            self.chk_date.setChecked(c["date"])
            self.spin.setValue(c["sens"])
            for cmb, val in ((self.cmb_logic, c["logic"]), (self.cmb_date_src, c["date_src"]),
                             (self.cmb_date_prec, c["date_prec"])):
                i = cmb.findData(val)
                if i >= 0:
                    cmb.setCurrentIndex(i)
        finally:
            self._applying_preset = False
        self._update_options()
        self.lbl_status.setText(f"Hazır ayar: {PRESETS[idx - 1][0]} — {PRESETS[idx - 1][1]}")

    def _sync_preset(self, *_):
        """Seçenekler bir hazır ayarla birebir uyuyorsa onu, uymuyorsa 'Özel ayar'ı göster."""
        if self._applying_preset or not hasattr(self, "cmb_preset"):
            return
        cur = self._criteria()
        cur["sens"] = self.spin.value()
        found = 0
        for k, (_t, _tip, c) in enumerate(PRESETS, 1):
            same = all(bool(cur[x]) == bool(c[x]) for x in ("visual", "md5", "name", "size", "res", "date"))
            n_main = sum(bool(c[x]) for x in ("visual", "md5", "name", "size"))
            if same and n_main > 1:
                same = cur["logic"] == c["logic"]
            if same and c["visual"]:
                same = cur["sens"] == c["sens"]
            if same and c["date"]:
                same = cur["date_src"] == c["date_src"] and cur["date_prec"] == c["date_prec"]
            if same:
                found = k
                break
        self.cmb_preset.setCurrentIndex(found)

    def _criteria(self):
        return {"visual": self.chk_visual.isChecked(), "md5": self.chk_md5.isChecked(),
                "name": self.chk_name.isChecked(), "size": self.chk_size.isChecked(),
                "res": self.chk_res.isChecked(), "date": self.chk_date.isChecked(),
                "date_src": self.cmb_date_src.currentData(),
                "date_prec": self.cmb_date_prec.currentData(),
                "logic": self.cmb_logic.currentData(),
                "browse": not self._is_match(),
                "faces": self.cmb_action.currentData() == "faces",
                "bad": self.cmb_action.currentData() == "bad",
                "places": self.cmb_action.currentData() == "places",
                "stats": self.cmb_action.currentData() == "bad",
                "compare": self.cmb_action.currentData() == "compare",
                "root_b": self.root_b_sel}

    def _choose_root_b(self):
        d = QFileDialog.getExistingDirectory(self, "Karşılaştırılacak 2. klasörü seçin",
                                             self.root_b_sel or self.last_root or "")
        if d:
            self.root_b_sel = os.path.normpath(d)
            self.lbl_root_b.setText(f"<b>{self.root_b_sel}</b>")
            self.settings.setValue("root_b", self.root_b_sel)

    def _is_match(self):
        return str(self.cmb_action.currentData()).startswith("match")

    def _update_options(self):
        match = self._is_match()
        act = self.cmb_action.currentData()
        self.crit_box.setVisible(match)
        self.preset_w.setVisible(match)
        self.lbl_nomatch.setVisible(not match)
        self.lbl_nomatch.setText({
            "photos": "ℹ Bu modda eşleştirme YAPILMAZ: klasördeki bütün fotoğraflar klasör klasör "
                      "listelenir. Benzer fotoğrafları bulmak için \"🔍 Benzer / aynı FOTOĞRAFLARI "
                      "bul\"u seçin.",
            "videos": "ℹ Bu modda eşleştirme YAPILMAZ: klasördeki bütün videolar klasör klasör "
                      "listelenir. Benzer videoları bulmak için \"🔍 Benzer / aynı VİDEOLARI bul\"u "
                      "seçin.",
            "faces": "ℹ Fotoğraflardaki yüzler bulunur ve aynı kişinin fotoğrafları gruplanır. "
                     "Ayrıca yüz olan / olmayan fotoğraflar ayrılır.",
            "places": "ℹ Aynı yerde (ör. tatildeki aynı plaj, aynı otel odası) farklı zamanlarda çekilmiş "
                      "fotoğraflar gruplanır. Farklı günlerde tekrar gidilen yerler listenin başında. "
                      "İlk tarama yavaştır (saniyede ~3-5 fotoğraf); \"Durdur\"a basarsanız sonraki "
                      "taramada kaldığı yerden devam eder.",
            "bad": "ℹ Bulanık, çok karanlık, boş/tek renk, aşırı parlak fotoğraflar, ekran görüntüleri, "
                   "WhatsApp'tan gelenler ve çok küçük resimler ayrı gruplarda toplanır. "
                   "Silmeden önce mutlaka göz atın.",
            "compare": "ℹ Yukarıdaki klasör (1.) ile aşağıda seçeceğiniz klasör (2.) karşılaştırılır: "
                       "1.'deki hangi dosyalar 2.'de zaten var, hangileri yok?",
        }.get(act, ""))
        self.cmp_row.setVisible(act == "compare")
        for w in self.crit_checks + (self.lbl_main, self.lbl_extra):
            w.setEnabled(match)
        self.spin.setEnabled(match and self.chk_visual.isChecked())
        self.cmb_date_src.setEnabled(match and self.chk_date.isChecked())
        self.cmb_date_prec.setEnabled(match and self.chk_date.isChecked())
        n = sum(c.isChecked() for c in self.crit_checks) if match else 1
        n_main = sum(c.isChecked() for c in (self.chk_visual, self.chk_md5, self.chk_name,
                                             self.chk_size))
        self.cmb_logic.setEnabled(match and n_main > 1)
        self.lbl_logic.setEnabled(match and n_main > 1)
        busy = self.thread is not None
        if act == "compare" and not self.root_b_sel:
            n = 0
        self.btn_start.setEnabled(not busy and n > 0 and bool(self.last_root)
                                  and os.path.isdir(self.last_root))
        if n == 0:
            self.btn_start.setToolTip("En az bir eşleştirme seçeneği işaretleyin")
        elif not self.last_root:
            self.btn_start.setToolTip("Önce bir klasör seçin")
        else:
            self.btn_start.setToolTip("")

    def _set_folder(self, folder):
        self.last_root = folder
        self.settings.setValue("last_root", folder)
        self.lbl_folder.setText(f"<b>{folder}</b>" if folder else "<i>Henüz klasör seçilmedi</i>")
        self._update_options()
        if folder and os.path.isdir(folder):
            self._adopt_leftovers([folder])

    def _load_settings(self):
        self.spin.setValue(self.settings.value("sens", 8, type=int))
        act = self.settings.value("action2", "", type=str)
        if not act:  # önceki sürümün ayarlarından dönüştür
            old = self.settings.value("action", 0, type=int)
            mode = self.settings.value("mode", 1, type=int)
            act = {1: "photos", 2: "videos", 3: "faces"}.get(
                old, {0: "match_all", 1: "match_photos", 2: "match_videos"}.get(mode, "match_photos"))
        i = self.cmb_action.findData(act)
        self.cmb_action.setCurrentIndex(i if i >= 0 else 0)
        try:
            saved = self.settings.value("criteria", "", type=str)
            crit = json.loads(saved) if saved else None
        except Exception:
            crit = None
        if crit is None:  # ilk açılış: önerilen ayar
            crit = dict(PRESETS[0][2])
            self.spin.setValue(crit["sens"])
        crit = {**core.DEFAULT_CRITERIA, **crit}
        self.chk_visual.setChecked(bool(crit["visual"]))
        self.chk_md5.setChecked(bool(crit["md5"]))
        self.chk_name.setChecked(bool(crit["name"]))
        self.chk_size.setChecked(bool(crit["size"]))
        self.chk_res.setChecked(bool(crit["res"]))
        self.chk_date.setChecked(bool(crit["date"]))
        for cmb, val in ((self.cmb_date_src, crit["date_src"]), (self.cmb_date_prec, crit["date_prec"]),
                         (self.cmb_logic, crit["logic"])):
            i = cmb.findData(val)
            if i >= 0:
                cmb.setCurrentIndex(i)
        f = self.settings.value("folders", [])
        if isinstance(f, str):
            f = [f] if f else []
        for p in f or []:
            if os.path.isdir(p):
                self.folders.add_folder(p)
        rb = self.settings.value("root_b", "", type=str)
        if rb and os.path.isdir(rb):
            self.root_b_sel = rb
            self.lbl_root_b.setText(f"<b>{rb}</b>")
        root = self.settings.value("last_root", "", type=str)
        self._set_folder(root if root and os.path.isdir(root) else "")
        self.btn_folders.setChecked(self.settings.value("folders_hidden", False, type=bool))
        self.btn_left.setChecked(self.settings.value("left_hidden", False, type=bool))
        self.btn_opts.setChecked(self.settings.value("opts_hidden", False, type=bool))
        self._toggle_opts(self.btn_opts.isChecked())
        self._sync_preset()
        self.grid.set_card_size(self.settings.value("card_size", THUMB, type=int))
        if self.last_root:
            QTimer.singleShot(150, lambda: self.load_session(self.last_root))

    def _save_folders(self):
        self.settings.setValue("folders", self.folders.folders())

    def _add_folder_dialog(self):
        d = QFileDialog.getExistingDirectory(self, "Taşıma klasörü seçin")
        if d:
            self.folders.add_folder(d)

    def _remove_folder(self):
        for it in self.folders.selectedItems():
            self.folders.takeItem(self.folders.row(it))
        self._save_folders()

    # ---------------- tarama ----------------
    def choose_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Taranacak fotoğraf klasörünü seçin",
                                             self.last_root or "")
        if d:
            d = os.path.normpath(d)
            if self.thread is None and self.items and norm(d) != norm(self.last_root or ""):
                self.save_session()      # eski klasörün sonuçları saklansın
                self._clear_results()
                self.lbl_group_title.setText("")
            self._set_folder(d)
            if self.thread is None and not self.load_session(d):
                self.lbl_status.setText("Klasör seçildi. Seçenekleri ayarlayıp \"Taramayı başlat\"a basın.")

    def start_clicked(self):
        if self.last_root:
            self.start_scan(self.last_root)

    def start_scan(self, folder):
        if self.thread is not None:
            return
        crit = self._criteria()
        if not crit["browse"] and not any(crit[k] for k in ("visual", "md5", "name", "size", "res", "date")):
            QMessageBox.information(self, APP_NAME, "En az bir eşleştirme seçeneği işaretleyin.")
            return
        if not crit["browse"] and not any(crit[k] for k in ("visual", "md5", "name", "size")):
            r = QMessageBox.question(
                self, APP_NAME,
                "Sadece ek koşul (çözünürlük / tarih) seçtiniz. Bu durumda örneğin aynı "
                "çözünürlükteki TÜM dosyalar tek grupta toplanır ve çok büyük gruplar çıkabilir.\n\n"
                "Yine de devam edilsin mi?")
            if r != QMessageBox.StandardButton.Yes:
                return
        self._set_folder(folder)
        self.settings.setValue("criteria", json.dumps({k: v for k, v in crit.items()
                                                       if k in core.DEFAULT_CRITERIA
                                                       and k != "browse"}))
        self.settings.setValue("action2", self.cmb_action.currentData())
        self._pending_browse = crit["browse"]
        act = self.cmb_action.currentData()
        self._pending_mode = "match" if self._is_match() else act
        self._pending_meta = None
        self.crit_desc = core.describe_criteria(crit)
        self.settings.setValue("sens", self.spin.value())
        images, videos = {"match_photos": (True, False), "match_videos": (False, True),
                          "match_all": (True, True), "photos": (True, False),
                          "videos": (False, True), "faces": (True, False), "bad": (True, True),
                          "places": (True, False),
                          "compare": (True, self.chk_cmp_videos.isChecked())}[act]
        self.root_b = ""
        if act == "compare":
            if not self.root_b_sel or not os.path.isdir(self.root_b_sel):
                QMessageBox.information(self, APP_NAME, "Karşılaştırmak için 2. klasörü seçin.")
                self._update_options()
                return
            if norm(self.root_b_sel) == norm(folder):
                QMessageBox.information(self, APP_NAME, "1. ve 2. klasör aynı olamaz.")
                self._update_options()
                return
            self.root_b = self.root_b_sel
        # önceki oturumdan (ör. program çökmesi) kalan silinmişler: düğmede bekler, kapanışta gönderilir
        self._adopt_leftovers([folder, self.root_b])
        self.btn_scan.setEnabled(False)
        self.btn_start.setEnabled(False)
        self.btn_stop.setEnabled(True)
        self.bar.setVisible(True)
        self.bar.setRange(0, 0)
        self.lbl_status.setText(f"Taranıyor: {folder}")
        self._clear_results()
        self.thread = QThread()
        self.worker = ScanWorker(folder, self.spin.value(), videos, images, crit)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.log.connect(self.lbl_status.setText)
        self.worker.progress.connect(self._on_progress)
        self.worker.done.connect(self._on_done)
        self.worker.meta.connect(self._on_meta)
        self.worker.failed.connect(self._on_failed)
        self.thread.start()

    def _clear_results(self):
        """Yeni tarama başlarken önceki sonuçları tamamen kaldırır."""
        self.scan_gen += 1
        self._stop_thumbs()
        self._stop_video()
        self.grid.clear()
        self._pending = []
        self.group_list.blockSignals(True)
        self.group_list.clear()
        self.group_list.blockSignals(False)
        self.items, self.groups, self.errors = [], [], []
        self.path_index = {}
        self.group_names = {}
        self.group_descs = {}
        self.twin = {}
        self.reviewed = set()
        self.group_icons = {}
        self._dates = {}
        self.grid.section_fn = None
        self.groupby_row.hide()
        self.current_gid = None
        self._clear_preview()
        self.lbl_group_title.setText("Taranıyor…")
        self.lbl_groups.setText("<b>Gruplar</b>")
        self.btn_errors.setVisible(False)
        self._set_actions_enabled(False)

    def stop_scan(self):
        if self.worker:
            self.worker.cancelled = True
            self.btn_stop.setEnabled(False)
            self.lbl_status.setText("Durduruluyor… (çalışan dosyalar bitince durur)")

    def _finish_thread(self):
        if self.thread:
            self.thread.quit()
            self.thread.wait()
        self.thread = None
        self.worker = None
        self.btn_scan.setEnabled(True)
        self.btn_stop.setEnabled(False)
        self.bar.setVisible(False)
        self._update_options()

    def _on_progress(self, stage, n, total, extra):
        self.bar.setRange(0, max(1, total))
        self.bar.setValue(n)
        label = {"analiz": "Analiz", "yuz": "Yüz tarama", "mekan": "Mekan tanıma"}.get(
            stage, "Önizlemeler")
        self.lbl_status.setText(f"{label}: {n}/{total}  {extra}")

    def _on_failed(self, msg):
        self._finish_thread()
        self.lbl_group_title.setText("")
        # tarama durdurulunca/başarısız olunca ekran boş kalmasın: son kayıtlı sonuçları geri getir
        if self.last_root:
            self.load_session(self.last_root)
        self.lbl_status.setText(msg)
        QMessageBox.information(self, APP_NAME, msg)

    def _on_meta(self, meta):
        self._pending_meta = meta

    def _on_done(self, items, groups, errors):
        self._finish_thread()
        self.items, self.groups, self.errors = items, [list(g) for g in groups], errors
        self.browse = self._pending_browse
        self.mode = self._pending_mode
        self.group_names = {}
        self.group_descs = {}
        self.face_meta = []
        self.twin = {}
        if self.mode == "faces":
            self.face_meta = list(self._pending_meta or [])
            for gid, m in enumerate(self.face_meta):
                self.group_names[gid] = m["title"]
        elif self.mode in ("bad", "compare", "places"):
            meta = self._pending_meta or {}
            for gid, t in enumerate(meta.get("titles", [])):
                self.group_names[gid] = t
            for gid, d in enumerate(meta.get("descs", [])):
                self.group_descs[gid] = d
            self.twin = dict(meta.get("twin", {}))
        elif self.browse:
            self.groups, self.group_names = self._folder_groups()
        self.path_index = {}
        for i, it in enumerate(self.items):
            it["alive"] = True
            it["ingroup"] = False
            self.path_index[norm(it["path"])] = i
        for g in self.groups:
            for i in g:
                self.items[i]["ingroup"] = True
        self.btn_errors.setVisible(bool(errors))
        self.btn_errors.setText(f"Okunamayan dosyalar ({len(errors)})")
        self._setup_groupby()
        if self.mode in ("photos", "videos", "faces"):
            self._apply_grouping(refresh=False)
        self.current_gid = None
        self.refresh_view()
        self.save_session()
        if self.mode == "bad":
            n = len({i for g in self.groups for i in g})
            self.lbl_status.setText(f"{len(items)} dosya incelendi; {n} dosya {len(self.groups)} grupta "
                                    "toplandı. Silmeden önce göz atın.")
        elif self.mode == "places":
            n_pl = sum(1 for t in self.group_names.values() if t.startswith("📍"))
            n_multi = sum(1 for t in self.group_names.values() if "farklı gün" in t)
            self.lbl_status.setText(
                f"{len(items)} fotoğraf incelendi, {n_pl} mekan bulundu; {n_multi} tanesinde farklı "
                "günlerde çekilmiş fotoğraflar var (listenin başında). Fotoğraflar çekim sırasına göre.")
        elif self.mode == "compare":
            sizes = {self.group_names[g]: len(self.groups[g]) for g in range(len(self.groups))}
            both = next((v for k, v in sizes.items() if k.startswith("✅")), 0)
            only_a = next((v for k, v in sizes.items() if k.startswith("⚠")), 0)
            self.lbl_status.setText(f"Karşılaştırma bitti: 1. klasördeki {both} dosyanın 2. klasörde "
                                    f"aynısı/benzeri var, {only_a} dosya sadece 1. klasörde. "
                                    "Sağ tık → \"2. klasördeki eşiyle karşılaştır\".")
        elif self.mode == "faces":
            n_p = sum(1 for m in self.face_meta if m["type"] == "person")
            self.lbl_status.setText(
                f"{len(items)} fotoğraf tarandı, {n_p} kişi bulundu. Bir kişiye isim vermek ya da iki "
                "kişiyi birleştirmek için soldaki listede sağ tıklayın.")
        elif self.browse:
            self.lbl_status.setText(f"{len(items)} dosya listelendi ({len(self.groups)} grup). Bu modda "
                                    "eşleştirme yapılmaz. Soldaki \"Grupla\" ile klasöre ya da "
                                    "gün / hafta / ay / yıla göre görebilirsiniz.")
        elif not self.groups:
            self.lbl_status.setText(f"{len(items)} dosya tarandı. Benzer dosya bulunamadı. 🎉")
        elif max(len(g) for g in self.groups) >= BIG_GROUP:
            big = max(len(g) for g in self.groups)
            self.lbl_status.setText(
                f"⚠ {len(self.groups)} grup bulundu; en büyük grupta {big} dosya var. Bu kadar büyük "
                "bir grup genelde seçeneklerin çok gevşek olduğunu gösterir (ör. 'HERHANGİ BİRİ uysun' "
                "ya da yüksek görsel hassasiyet). Seçenekleri daraltıp tekrar taramanız önerilir.")
        else:
            self.lbl_status.setText(f"{len(items)} dosya tarandı, {len(self.groups)} benzer grup "
                                    "bulundu.")

    # ---------------- görünüm ----------------
    def alive(self, gid):
        return [i for i in self.groups[gid] if self.items[i]["alive"]]

    def active_gids(self):
        """Gösterilecek gruplar: 2+ dosyası olanlar ve o an açık olan grup (boşalmış olsa bile)."""
        need = 0 if self.browse else 1
        return [g for g in range(len(self.groups))
                if len(self.alive(g)) > need or g == self.current_gid]

    def best(self, gid):
        al = self.alive(gid)
        return core.best_index(self.items, al) if al else None

    def _thumb_pixmap(self, i):
        it = self.items[i]
        pm = pixmap_from_b64(it.get("thumb"))
        if pm.isNull():
            return pm
        if it["kind"] == "video":
            k = max(pm.width(), pm.height()) / 200
            p = QPainter(pm)
            f = QFont()
            f.setBold(True)
            f.setPixelSize(max(9, int(11 * k)))
            p.setFont(f)
            w, h = int(62 * k), int(20 * k)
            p.fillRect(int(4 * k), int(4 * k), w, h, QColor(0, 0, 0, 170))
            p.setPen(QColor("white"))
            p.drawText(int(4 * k), int(4 * k), w, h, Qt.AlignmentFlag.AlignCenter, "▶ VİDEO")
            p.end()
        return pm

    def _rebuild_group_list(self):
        """Sol listeyi yeniler; mevcut grubu (yoksa aynı sıradakini) seçili tutar."""
        active = self.active_gids()
        prev_row = self.group_list.currentRow()
        self.group_list.blockSignals(True)
        self.group_list.clear()
        waste_total, extra_total = 0, 0
        for gid in active:
            al = self.alive(gid)
            b = self.best(gid)
            if self.browse:
                li = QListWidgetItem(f"{self.group_names.get(gid, gid + 1)}\n{len(al)} dosya · "
                                     f"{core.human_size(sum(self.items[i]['size'] for i in al))}")
                if not al:
                    li.setForeground(QColor("#9ca3af"))
            elif len(al) <= 1:
                li = QListWidgetItem(f"Grup {gid + 1} · {len(al)} dosya\n✔ tamamlandı")
                li.setForeground(QColor("#16a34a"))
            else:
                waste = sum(self.items[i]["size"] for i in al if i != b)
                waste_total += waste
                extra_total += len(al) - 1
                exact = all(self.items[i].get("exact") for i in al)
                li = QListWidgetItem(f"Grup {gid + 1} · {len(al)} dosya\n"
                                     f"{core.human_size(waste)} fazlalık"
                                     + (" · birebir aynı" if exact else ""))
            li.setData(ROLE, gid)
            if gid in self.reviewed:
                li.setText("✔ " + li.text())
                li.setForeground(QColor("#6b7280"))
                li.setToolTip("Bu grubu incelediniz")
            ib = al[0] if (self.browse and al) else b
            fm = self.face_meta[gid] if self.mode == "faces" and gid < len(self.face_meta) else None
            if fm is not None and fm.get("icon"):
                li.setIcon(QIcon(pixmap_from_b64(fm["icon"])))
            elif ib is not None and self.items[ib].get("thumb"):
                li.setIcon(QIcon(pixmap_from_b64(self.items[ib].get("thumb"))))
            elif self.group_icons.get(gid):
                li.setIcon(QIcon(pixmap_from_b64(self.group_icons[gid])))
            self.group_list.addItem(li)
        if self.current_gid in active:
            row = active.index(self.current_gid)
        elif active:
            row = min(max(prev_row, 0), len(active) - 1)
        else:
            row = -1
        if row >= 0:
            self.group_list.setCurrentRow(row)
        self.group_list.blockSignals(False)
        if self.mode == "faces":
            n_p = sum(1 for g in active if self.face_meta[g]["type"] == "person")
            self.lbl_groups.setText(f"<b>Kişiler: {n_p}</b><br>sağ tık: isim ver / birleştir")
        elif self.browse:
            total = sum(len(self.alive(g)) for g in active)
            gb = self.cmb_groupby.currentData()
            head = {"bad": "Gruplar", "compare": "Karşılaştırma", "places": "Mekanlar"}.get(
                self.mode, "Kaynaklar" if gb == "source" else
                "Klasörler" if self.grid.section_fn is None and gb in (None, "folder")
                else "Dönemler")
            self.lbl_groups.setText(f"<b>{head}: {len(active)}</b><br>{total} dosya")
        else:
            left = sum(1 for g in active if len(self.alive(g)) > 1)
            self.lbl_groups.setText(f"<b>Benzer gruplar: {left}</b><br>"
                                    f"{extra_total} fazla kopya · {core.human_size(waste_total)}")
        return active, row

    def _show_empty(self):
        self.current_gid = None
        self.grid.clear()
        self.lbl_group_title.setText("Gösterilecek grup kalmadı. 🎉" if self.items else "")
        self._clear_preview()
        self._set_actions_enabled(False)

    # ---------------- sağ tık menüsü ----------------
    def _preview_menu(self, pos):
        if self.preview_idx is not None and self.items[self.preview_idx].get("alive"):
            self._file_menu([self.preview_idx], pos, preview=True)

    def _file_menu(self, idxs, pos, preview=False):
        idxs = [i for i in idxs if self.items[i].get("alive")]
        if not idxs:
            return
        paths = [self.items[i]["path"] for i in idxs]
        one = len(idxs) == 1
        it0 = self.items[idxs[0]]
        what = os.path.basename(it0["path"]) if one else f"{len(idxs)} dosya"
        menu = QMenu(self)
        head = menu.addAction(what)
        head.setEnabled(False)
        menu.addSeparator()

        a_open = menu.addAction("▶  Varsayılan programla aç") if one else None
        a_show = menu.addAction("📂  Klasörde göster")
        a_full = None if preview else menu.addAction("⛶  Tam ekran aç\tBoşluk")
        a_cmp, cmp_pair, cmp_labels = None, None, ("", "")
        imgs = [i for i in idxs if self.items[i]["kind"] == "image"]
        if len(idxs) == 2 and len(imgs) == 2:
            a_cmp, cmp_pair = menu.addAction("⚖  Yan yana karşılaştır"), (idxs[0], idxs[1])
        elif (one and self.mode == "compare" and idxs[0] in self.twin
              and self.items[self.twin[idxs[0]]].get("alive")):
            t = self.twin[idxs[0]]
            a_cmp = menu.addAction("⚖  Diğer klasördeki eşiyle karşılaştır")
            cmp_pair = (idxs[0], t)
            cmp_labels = ("1. klasör", "2. klasör") if self.items[idxs[0]].get("side") == "A" \
                else ("2. klasör", "1. klasör")
        elif (one and self.mode == "match" and not self.browse and self.current_gid is not None
              and it0["kind"] == "image"):
            b = self.best(self.current_gid)
            if b is not None and b != idxs[0]:
                a_cmp = menu.addAction("⚖  Önerilenle yan yana karşılaştır")
                cmp_pair, cmp_labels = (idxs[0], b), ("Seçilen", "★ Önerilen")
        menu.addSeparator()

        a_copy = menu.addAction("📋  Kopyala (Gezgin'de yapıştırmak için)\tCtrl+C")
        a_img = (menu.addAction("🖼  Resmi panoya kopyala (WhatsApp, Word vb. için)")
                 if one and it0["kind"] == "image" else None)
        a_path = menu.addAction("🔗  Dosya yolunu kopyala")

        targets = self.folders.folders()
        m_copy = menu.addMenu("📑  Şuraya kopyala")
        m_move = menu.addMenu("➡  Şuraya taşı")
        copy_acts, move_acts = {}, {}
        for m, store in ((m_copy, copy_acts), (m_move, move_acts)):
            for d in targets:
                store[m.addAction(self.folders.dir_icon, os.path.basename(d) or d)] = d
            if targets:
                m.addSeparator()
            store[m.addAction("Başka bir klasör seç…")] = None
        menu.addSeparator()

        rot = [i for i in imgs if araclar.can_rotate(self.items[i]["path"])]
        a_rr = menu.addAction("↻  Sağa döndür") if rot else None
        a_rl = menu.addAction("↺  Sola döndür") if rot else None
        a_ren = menu.addAction("✏  Yeniden adlandır…\tF2") if one else None
        a_bren = (menu.addAction("✏  Seçilenleri tarihe göre toplu adlandır…")
                  if not one else None)
        a_keep = None
        if (one and self.mode == "match" and not self.browse and self.current_gid is not None
                and len(self.alive(self.current_gid)) > 1):
            a_keep = menu.addAction("★  Sadece bunu tut, gruptaki diğerlerini sil")
        a_sel = None
        if not preview:
            a_sel = menu.addAction("☑  Bu gruptaki hepsini seç\tCtrl+A")
        menu.addSeparator()
        a_del = menu.addAction("🗑  Sil  (Ctrl+Z ile geri alınabilir)\tDelete")
        a_fit = None
        if preview and it0["kind"] == "image":
            menu.addSeparator()
            a_fit = menu.addAction("🔍  Önizlemeyi ekrana sığdır")

        act = menu.exec(pos)
        if act is None:
            return
        if act == a_open:
            open_file(paths[0])
        elif act == a_show:
            show_in_explorer(paths[0])
        elif act == a_copy:
            self._copy_to_clipboard(paths)
        elif act == a_img:
            self._copy_image(paths[0])
        elif act == a_path:
            QApplication.clipboard().setText("\n".join(paths))
            self.lbl_status.setText("Dosya yolu panoya kopyalandı.")
        elif act in copy_acts:
            d = copy_acts[act] or QFileDialog.getExistingDirectory(self, "Nereye kopyalansın?")
            if d:
                self.copy_files(paths, d)
        elif act in move_acts:
            d = move_acts[act] or QFileDialog.getExistingDirectory(self, "Nereye taşınsın?")
            if d:
                self.move_files(paths, d)
        elif act == a_ren:
            self._rename(idxs[0])
        elif act == a_keep:
            keep = idxs[0]
            self._trash([self.items[i]["path"] for i in self.alive(self.current_gid) if i != keep])
        elif act == a_sel:
            self.select_all_in_group()
        elif act == a_del:
            if preview:
                self._trash(paths)
            else:
                self.delete_selected()
        elif act == a_full:
            self.open_viewer(idxs[0])
        elif act == a_cmp:
            self.compare(cmp_pair[0], cmp_pair[1], cmp_labels)
        elif act in (a_rr, a_rl):
            self.rotate(rot, act == a_rr)
        elif act == a_bren:
            self.batch_rename(scope_idxs=idxs)
        elif act == a_fit:
            self.preview.fit()

    def _copy_to_clipboard(self, paths):
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(p) for p in paths])
        QApplication.clipboard().setMimeData(mime)
        self.lbl_status.setText(f"{len(paths)} dosya kopyalandı. Gezgin'de bir klasöre "
                                "Ctrl+V ile yapıştırabilirsiniz.")

    def _copy_selected(self):
        sel = self.grid.selected()
        if not sel and self.preview_idx is not None:
            sel = [self.preview_idx]
        sel = [i for i in sel if self.items[i].get("alive")]
        if sel:
            self._copy_to_clipboard([self.items[i]["path"] for i in sel])

    def _copy_image(self, path):
        r = QImageReader(path)
        r.setAutoTransform(True)
        img = r.read()
        if img.isNull():
            QMessageBox.warning(self, APP_NAME, "Bu resim panoya kopyalanamadı.")
            return
        QApplication.clipboard().setImage(img)
        self.lbl_status.setText("Resim panoya kopyalandı. İstediğiniz yere Ctrl+V ile yapıştırabilirsiniz.")

    def copy_files(self, paths, dest):
        if not os.path.isdir(dest):
            QMessageBox.warning(self, APP_NAME, f"Klasör bulunamadı:\n{dest}")
            return
        done, fail, steps = 0, [], []
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            for n, p in enumerate(paths, 1):
                try:
                    dst = unique_dest(dest, os.path.basename(p))
                    shutil.copy2(p, dst)
                    steps.append(("copy", dst))
                    done += 1
                except Exception as e:
                    fail.append(f"{p}: {e}")
                if n % 10 == 0:
                    self.lbl_status.setText(f"Kopyalanıyor… {n}/{len(paths)}")
                    QApplication.processEvents()
        finally:
            QApplication.restoreOverrideCursor()
        self._push_undo(f"{len(steps)} dosyayı kopyalama", steps)
        if fail:
            QMessageBox.warning(self, APP_NAME, "Kopyalanamayanlar:\n" + "\n".join(fail[:20]))
        self.lbl_status.setText(f"{done} dosya kopyalandı → {dest}")

    def _rename_current(self):
        sel = self.grid.selected()
        i = sel[0] if len(sel) == 1 else self.preview_idx
        if i is not None and self.items[i].get("alive"):
            self._rename(i)

    def _rename(self, i):
        it = self.items[i]
        old = it["path"]
        name, ok = QInputDialog.getText(self, "Yeniden adlandır", "Yeni dosya adı:",
                                        QLineEdit.EchoMode.Normal, os.path.basename(old))
        name = (name or "").strip()
        if not ok or not name or name == os.path.basename(old):
            return
        if any(ch in name for ch in '\\/:*?"<>|'):
            QMessageBox.warning(self, APP_NAME, 'Dosya adında şu karakterler olamaz:  \\ / : * ? " < > |')
            return
        if not os.path.splitext(name)[1]:
            name += os.path.splitext(old)[1]  # uzantı yazılmadıysa eskisini koru
        new = os.path.join(os.path.dirname(old), name)
        if os.path.exists(new):
            QMessageBox.warning(self, APP_NAME, f"Bu isimde bir dosya zaten var:\n{name}")
            return
        self._release_files([old])
        try:
            os.rename(old, new)
        except Exception as e:
            QMessageBox.warning(self, APP_NAME, f"Yeniden adlandırılamadı:\n{e}")
            return
        self._push_undo("yeniden adlandırma", [("relocate", old, new)])
        self._relocate_item(old, new)
        self.lbl_status.setText(f"Yeniden adlandırıldı: {name}")

    def _group_total(self):
        """Açık gruptaki dosya sayısı (gösterilenler + henüz yüklenmemişler)."""
        return len(self.grid.cards) + sum(1 for i in self._pending if self.items[i]["alive"])

    def _on_sel_count(self, n):
        for w in self.sel_widgets:
            w.setVisible(n > 0)
        if n:
            total = self._group_total()
            self.lbl_sel.setText(f"✓ Hepsi seçili ({n})" if n >= total else f"✓ {n} dosya seçili")

    def _sel_menu(self):
        """Küçük ▾ düğmesinin açtığı seçim menüsü."""
        n = len(self.grid.selected())
        total = self._group_total()
        m = QMenu(self)
        a_all = m.addAction(f"☑  Tümünü seç ({total})\tCtrl+A")
        a_all.setEnabled(n < total)
        a_inv = m.addAction("🔁  Seçimi tersine çevir")
        m.addSeparator()
        a_none = m.addAction("✕  Seçimi kaldır\tEsc")
        btn = self.btn_sel_menu
        act = m.exec(btn.mapToGlobal(btn.rect().bottomLeft()))
        if act == a_all:
            self.select_all_in_group()
        elif act == a_inv:
            self.invert_selection()
        elif act == a_none:
            self.grid.clear_selection()

    def _ensure_all_loaded(self, verb):
        """Büyük gruplarda henüz yüklenmemiş dosyalar varsa sorar.
        True: hepsi yüklendi / zaten yüklüydü, False: sadece görünenler, None: iptal."""
        self._pending = [i for i in self._pending if self.items[i]["alive"]]
        if not self._pending:
            return True
        shown = len(self.grid.cards)
        total = shown + len(self._pending)
        box = QMessageBox(self)
        box.setWindowTitle(APP_NAME)
        box.setIcon(QMessageBox.Icon.Question)
        box.setText(f"Bu grupta {total} dosya var, şu an {shown} tanesi gösteriliyor.\n\n"
                    f"Hepsinde mi {verb}?")
        b_all = box.addButton(f"Hepsini yükle ({total})", QMessageBox.ButtonRole.AcceptRole)
        b_shown = box.addButton(f"Sadece görünenler ({shown})", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("İptal", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(b_all)
        box.exec()
        clicked = box.clickedButton()
        if clicked == b_all:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                while self._pending:
                    self._load_more()
            finally:
                QApplication.restoreOverrideCursor()
            return True
        return False if clicked == b_shown else None

    def select_all_in_group(self):
        """Açık gruptaki bütün dosyaları seçer."""
        if self.current_gid is None or not self.grid.cards:
            return
        if self._ensure_all_loaded("seçilsin") is None:
            return
        self.grid.select_all()

    def invert_selection(self):
        """Seçili olanları bırakır, seçili olmayanları seçer."""
        if self.current_gid is None or not self.grid.cards:
            return
        if self._ensure_all_loaded("tersine çevrilsin") is None:
            return
        self.grid.invert_selection()

    def _sel_target_menu(self, mode):
        """Seçili dosyalar için hedef klasör menüsü (Taşı / Kopyala düğmeleri)."""
        sel = [i for i in self.grid.selected() if self.items[i].get("alive")]
        if not sel:
            return
        btn = self.btn_sel_move if mode == "move" else self.btn_sel_copy
        m = QMenu(self)
        verb = "taşı" if mode == "move" else "kopyala"
        head = m.addAction(f"{len(sel)} dosyayı şuraya {verb}:")
        head.setEnabled(False)
        m.addSeparator()
        acts = {}
        for d in self.folders.folders():
            acts[m.addAction(self.folders.dir_icon, os.path.basename(d) or d)] = d
        if acts:
            m.addSeparator()
        other = m.addAction("📁  Başka bir klasör seç…")
        act = m.exec(btn.mapToGlobal(btn.rect().bottomLeft()))
        if act is None or act == head:
            return
        dest = acts.get(act)
        if act == other:
            dest = QFileDialog.getExistingDirectory(
                self, f"{len(sel)} dosya nereye {'taşınsın' if mode == 'move' else 'kopyalansın'}?")
        if not dest:
            return
        paths = [self.items[i]["path"] for i in sel]
        if mode == "move":
            self.move_files(paths, dest)
        else:
            self.copy_files(paths, dest)

    def _on_card_size(self, size):
        if self.size_slider.value() != size:
            self.size_slider.blockSignals(True)
            self.size_slider.setValue(size)
            self.size_slider.blockSignals(False)
        self.settings.setValue("card_size", size)

    def _toggle_left(self, hidden):
        self.left_panel.setVisible(not hidden)
        self.btn_left.setText("▶ Sol paneli göster" if hidden else "◀ Sol paneli gizle")
        self.settings.setValue("left_hidden", hidden)

    def _toggle_opts(self, hidden):
        self.opts_body.setVisible(not hidden)
        self.btn_opts.setText(("▶" if hidden else "▼") + "  Tarama seçenekleri — dosyalar neye göre "
                              "eşleşsin?" + ("   (göstermek için tıklayın)" if hidden else ""))
        self.settings.setValue("opts_hidden", hidden)

    def _stop_video(self):
        if self.player is not None:
            self.player.stop()
        self.preview_stack.setCurrentIndex(0)

    def _release_files(self, paths):
        """Oynatılan video silinecek/taşınacaksa önce dosyayı bırak (Windows kilidi)."""
        if self.player is None:
            return
        cur = self.player.current_path()
        if cur and norm(cur) in {norm(p) for p in paths}:
            self._stop_video()
            QApplication.processEvents()

    def _toggle_folders(self, hidden):
        self.folder_box.setVisible(not hidden)
        self.btn_folders.setText("📁 Taşıma klasörlerini göster" if hidden
                                 else "📁 Taşıma klasörlerini gizle")
        self.settings.setValue("folders_hidden", hidden)

    def _clear_preview(self):
        self._stop_video()
        self.preview_idx = None
        self.preview.clear()
        self.lbl_info.setText("")

    def refresh_view(self):
        self.current_gid = None
        active, row = self._rebuild_group_list()
        if not active:
            self._show_empty()
            return
        self._set_actions_enabled(True)
        self._show_group(self.group_list.item(row).data(ROLE))

    def after_change(self, gone):
        """Silme/taşıma sonrası: kartları yerinde kaldır, grup bittiyse sonrakine geç."""
        old_gid = self.current_gid
        if old_gid is not None and not self.alive(old_gid):
            # gruptaki her şey silindi/taşındı: bu grubu bırak, sıradakine geç
            self.current_gid = None
        active, row = self._rebuild_group_list()
        if self.preview_idx in gone:
            self._clear_preview()
        if not active:
            self._show_empty()
            return
        gid = self.group_list.item(row).data(ROLE)
        if gid == old_gid:
            self._update_more()
            self.grid.remove(gone)
            self.grid.set_keep(None if self.browse else self.best(gid))
            self._update_title(gid)
            if self.preview_idx is None and self.best(gid) is not None:
                b = self.best(gid)
                if b in self.grid.cards:
                    self.grid.set_current(b, autoplay=False)
                else:
                    self._preview(b, autoplay=False)
        else:
            self._show_group(gid)

    # ---------------- kişiler (yüz modu) ----------------
    def _person_gids(self):
        return [g for g in range(len(self.groups))
                if g < len(self.face_meta) and self.face_meta[g]["type"] == "person"
                and self.alive(g)]

    def _group_menu(self, pos):
        if self.mode != "faces":
            return
        it = self.group_list.itemAt(pos)
        if it is None:
            return
        gid = it.data(ROLE)
        if self.face_meta[gid]["type"] != "person":
            return
        menu = QMenu(self)
        a_name = menu.addAction("✏  İsim ver…")
        a_merge = menu.addAction("🔗  Başka bir kişiyle birleştir…")
        act = menu.exec(self.group_list.mapToGlobal(pos))
        if act == a_name:
            self._rename_person(gid)
        elif act == a_merge:
            self._merge_person(gid)

    def _remember(self, name, *cents, old=None):
        people = yuzler.load_people(self.last_root)
        if old and old != name and old in people:
            people.setdefault(name, []).extend(people.pop(old))
        people.setdefault(name, []).extend(c for c in cents if c is not None)
        yuzler.save_people(self.last_root, people)

    def _rename_person(self, gid):
        m = self.face_meta[gid]
        name, ok = QInputDialog.getText(self, "İsim ver", "Bu kişinin adı:",
                                        QLineEdit.EchoMode.Normal, m["name"] or "")
        name = (name or "").strip()
        if not ok or not name:
            return
        # aynı isimde başka bir kişi varsa birleştir
        for g in self._person_gids():
            if g != gid and self.face_meta[g]["name"] == name:
                self._do_merge(gid, g, name)
                return
        self._remember(name, m["cent"], old=m["name"])
        m["name"] = m["title"] = name
        self.group_names[gid] = name
        self._rebuild_group_list()
        self._update_title(gid)
        self.lbl_status.setText(f"İsim kaydedildi: {name}. Sonraki taramalarda bu kişi otomatik tanınır.")
        self._dirty()

    def _merge_person(self, gid):
        others = [g for g in self._person_gids() if g != gid]
        if not others:
            return
        labels = [f"{self.group_names[g]}  ({len(self.alive(g))} fotoğraf)" for g in others]
        choice, ok = QInputDialog.getItem(
            self, "Kişileri birleştir",
            f"\"{self.group_names[gid]}\" hangi kişiyle aynı kişi?", labels, 0, False)
        if not ok:
            return
        target = others[labels.index(choice)]
        name = self.face_meta[target]["name"] or self.face_meta[gid]["name"]
        if not name:
            name, ok = QInputDialog.getText(self, "İsim ver",
                                            "Birleştirilen kişinin adı (sonraki taramalarda "
                                            "tanınması için):")
            name = (name or "").strip()
            if not ok or not name:
                return
        self._do_merge(gid, target, name)

    def _do_merge(self, src, dst, name):
        ms, md = self.face_meta[src], self.face_meta[dst]
        self._remember(name, ms["cent"], md["cent"], old=md["name"])
        if ms["name"] and ms["name"] != name:
            self._remember(name, old=ms["name"])
        merged = sorted(set(self.groups[dst]) | set(self.groups[src]),
                        key=lambda i: self.items[i]["path"].lower())
        self.groups[dst] = merged
        self.groups[src] = []
        for i in merged:
            self.items[i]["ingroup"] = True
        md["name"] = md["title"] = name
        if not md.get("icon"):
            md["icon"] = ms.get("icon", "")
        if ms["cent"] is not None and md["cent"] is not None:
            md["cent"] = yuzler.centroid([ms["cent"], md["cent"]])
        self.group_names[dst] = name
        self.current_gid = dst
        self._rebuild_group_list()
        self._show_group(dst)
        self.lbl_status.setText(f"Birleştirildi: {name} ({len(self.alive(dst))} fotoğraf).")
        self._dirty()

    def _group_changed(self, cur, _prev):
        if cur is not None:
            self._show_group(cur.data(ROLE))
            QTimer.singleShot(0, self._prune_groups)

    def _prune_groups(self):
        """Başka gruba geçildikten sonra tamamlanmış grupları listeden kaldır."""
        for r in range(self.group_list.count()):
            gid = self.group_list.item(r).data(ROLE)
            if gid != self.current_gid and len(self.alive(gid)) <= (0 if self.browse else 1):
                self._rebuild_group_list()
                return

    def _update_title(self, gid):
        al = self.alive(gid)
        if self.browse:
            desc = self.group_descs.get(gid) if hasattr(self, "group_descs") else None
            self.lbl_group_title.setText(f"{self.group_names.get(gid, '')} — {len(al)} dosya"
                                         + (f"   <span style='font-size:12px;font-weight:400;"
                                            f"color:#888'>{desc}</span>" if desc else ""))
            return
        if len(al) <= 1:
            self.lbl_group_title.setText(
                f"Grup {gid + 1} — {len(al)} dosya kaldı ✔  (Sonraki gruba geçmek için "
                "soldan seçin ya da \"Sonraki grup\" düğmesine basın)")
            return
        exact = all(self.items[i].get("exact") for i in al)
        self.lbl_group_title.setText(f"Grup {gid + 1} — {len(al)} dosya — "
                                     + ("birebir aynı dosyalar" if exact else f"eşleşme: {self.crit_desc}"))

    def _show_group(self, gid):
        self._stop_thumbs()
        prev = self.current_gid
        if prev is not None and prev != gid and prev not in self.reviewed:
            self.reviewed.add(prev)  # başka gruba geçildi: önceki grup incelendi
            self._mark_reviewed_item(prev)
            self._dirty()
        self.current_gid = gid
        al = self.alive(gid)
        b = self.best(gid)
        if b is None:
            self.grid.clear()
            self._clear_preview()
            self._update_title(gid)
            return
        if self.browse:
            order = list(al)
        else:
            order = [b] + sorted((i for i in al if i != b), key=lambda i: self.items[i]["path"])
        self.grid.clear()
        self.grid.section_totals = {}
        if self.grid.section_fn is not None:
            for i in order:
                k = self.grid.section_fn(i)[0]
                self.grid.section_totals[k] = self.grid.section_totals.get(k, 0) + 1
        self._pending = order[PAGE:]
        self._add_cards(order[:PAGE], b)
        self.grid.verticalScrollBar().setValue(0)
        self._update_title(gid)
        self._set_actions_enabled(True)
        if order:
            self.grid.set_current(order[0], autoplay=False)  # ilk kart önizlenir, seçilmez

    def _add_cards(self, idxs, keep_idx):
        for i in idxs:
            it = self.items[i]
            dims = f'{it["w"]}×{it["h"]}' if it["w"] else "?"
            if it["kind"] == "video":
                dims += f' · {it["dur"]:.0f} sn'
            date = datetime.fromtimestamp(it["mtime"]).strftime("%d.%m.%Y")
            card = PhotoCard(i, self._thumb_pixmap(i), os.path.basename(it["path"]),
                             f"{dims} · {core.human_size(it['size'])}\n{date}", it["path"],
                             self.grid.card_size)
            card.set_keep(not self.browse and i == keep_idx)
            self.grid.add(card)
        self._update_more()
        self.grid.relayout()
        self._load_thumbs([i for i in idxs if "thumb" not in self.items[i]])

    def _update_more(self):
        self._pending = [i for i in self._pending if self.items[i]["alive"]]
        if self._pending:
            self.grid.set_more(f"⬇  Daha fazla göster  ({len(self._pending)} dosya daha)")
        else:
            self.grid.set_more(None)

    def _load_more(self):
        self._pending = [i for i in self._pending if self.items[i]["alive"]]
        nxt, self._pending = self._pending[:PAGE], self._pending[PAGE:]
        keep = None if self.browse or self.current_gid is None else self.best(self.current_gid)
        self._add_cards(nxt, keep)

    def _load_thumbs(self, idxs):
        # bitmiş iş parçacıklarını bırak, çalışanlara dur de
        self._thumb_jobs = [j for j in self._thumb_jobs if not j[0].isFinished()]
        if not idxs:
            return
        if self._thumb_pool is None:
            from concurrent.futures import ProcessPoolExecutor
            self._thumb_pool = ProcessPoolExecutor(max_workers=3)
        th = QThread()
        wk = ThumbWorker(self._thumb_pool,
                         [(i, self.items[i]["path"], self.items[i]["kind"]) for i in idxs],
                         self.scan_gen)
        wk.moveToThread(th)
        th.started.connect(wk.run)
        wk.ready.connect(self._on_thumb)
        wk.poolBroken.connect(self._reset_thumb_pool)
        wk.finished.connect(th.quit)
        self._thumb_jobs.append((th, wk))
        th.start()

    def _reset_thumb_pool(self):
        pool, self._thumb_pool = self._thumb_pool, None
        if pool is not None:
            try:
                pool.shutdown(wait=False, cancel_futures=True)
            except Exception:
                pass

    def _stop_thumbs(self):
        for _th, wk in self._thumb_jobs:
            wk.stopped = True

    def _on_thumb(self, gen, i, b64):
        if gen != self.scan_gen or i >= len(self.items):
            return
        self.items[i]["thumb"] = b64
        card = self.grid.cards.get(i)
        if card is not None:
            card.set_pixmap(self._thumb_pixmap(i))

    def _preview(self, i, autoplay=True):
        if i is None or i < 0 or i >= len(self.items):
            return
        self.preview_idx = i
        it = self.items[i]
        dims = f'{it["w"]}×{it["h"]}' if it["w"] else "?"
        if it["kind"] == "video":
            dims += f' · {fmt_ms(it.get("dur", 0) * 1000)}'
        date = datetime.fromtimestamp(it["mtime"]).strftime("%d.%m.%Y %H:%M")
        src = araclar.source_of(it)
        if src == "tiktok":
            tt = ("<br><span style='color:#db2777'>🎵 TikTok'tan kaydedilmiş "
                  f"({'dosyanın içindeki TikTok künyesinden' if it['tt'] == 'içerik' else 'adından'}"
                  " anlaşıldı)</span>")
        elif src != "unknown":
            tt = f"<br><span style='color:#2563eb'>Kaynak: {araclar.SOURCE_TITLES[src]}</span>"
        else:
            tt = ""
        self.lbl_info.setText(f"<b>{os.path.basename(it['path'])}</b><br>{it['path']}<br>"
                              f"{dims} · {core.human_size(it['size'])} · {date}{tt}")
        if it["kind"] == "video" and self.player is not None and not autoplay:
            self.lbl_info.setText(self.lbl_info.text() + "<br><i>▶ Oynatmak için videonun kartına tıklayın</i>")
        if it["kind"] == "video" and self.player is not None and autoplay:
            self.preview_stack.setCurrentIndex(1)
            self.player.play(it["path"])
            return
        self._stop_video()
        pm = QPixmap()
        if it["kind"] == "image":
            r = QImageReader(it["path"])
            r.setAutoTransform(True)
            sz = r.size()
            if sz.isValid() and max(sz.width(), sz.height()) > 4000:
                s = 4000 / max(sz.width(), sz.height())
                r.setScaledSize(QSize(max(1, int(sz.width() * s)), max(1, int(sz.height() * s))))
            img = r.read()
            if not img.isNull():
                pm = QPixmap.fromImage(img)
        if pm.isNull():
            pm = pixmap_from_b64(it.get("thumb"))
        if not pm.isNull():
            self.preview.set_pixmap(pm)
        else:
            self.preview.set_text("önizleme yok")

    def _step_group(self, d):
        n = self.group_list.count()
        if n:
            self.group_list.setCurrentRow((self.group_list.currentRow() + d) % n)

    def show_errors(self):
        dlg = QDialog(self)
        dlg.setWindowTitle("Okunamayan dosyalar")
        dlg.resize(800, 500)
        v = QVBoxLayout(dlg)
        t = QPlainTextEdit("\n".join(f"{p}  —  {e}" for p, e in self.errors))
        t.setReadOnly(True)
        v.addWidget(t)
        dlg.exec()

    # ---------------- dosya işlemleri ----------------
    def mark_gone(self, paths):
        gone = set()
        for p in paths:
            i = self.path_index.get(norm(p))
            if i is not None and self.items[i]["alive"]:
                self.items[i]["alive"] = False
                gone.add(i)
        if gone:
            self.after_change(gone)
            self._dirty()

    def check_existence(self):
        gone = [it["path"] for it in self.items
                if it.get("alive") and it.get("ingroup") and not os.path.exists(it["path"])]
        if gone:
            self.mark_gone(gone)
            self.lbl_status.setText(f"{len(gone)} dosya taşındı / kaldırıldı.")

    def _after_drag(self):
        # Gezgin taşımayı arka planda bitirebilir; birkaç kez kontrol et
        self.check_existence()
        for ms in (800, 2500, 6000):
            QTimer.singleShot(ms, self.check_existence)

    def _trash(self, paths):
        """Siler: önce gizli çöp klasörüne (Ctrl+Z ile geri alınabilir); program kapanırken
        Geri Dönüşüm Kutusu'na gönderilir."""
        self._release_files(paths)
        ok, fail, steps = [], [], []
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            for n, p in enumerate(paths, 1):
                root = self._stage_root_for(p)
                staged = None
                if root:
                    try:
                        staged = araclar.stage_file(p, root)
                    except OSError:
                        staged = None
                if staged:
                    ok.append(p)
                    steps.append(("del", staged, p, root))
                    self._stage_roots.add(root)
                elif move_to_trash(p):
                    ok.append(p)  # (farklı disk) doğrudan Geri Dönüşüm Kutusu'na; geri alınamaz
                else:
                    fail.append(p)
                if n % 20 == 0:
                    self.lbl_status.setText(f"Siliniyor… {n}/{len(paths)}")
                    QApplication.processEvents()
        finally:
            QApplication.restoreOverrideCursor()
        self._push_undo(f"{len(steps)} dosyayı silme", steps)
        self.mark_gone(ok)
        msg = f"{len(ok)} dosya silindi." + ("  Geri almak için Ctrl+Z." if steps else "")
        if fail:
            msg += f" {len(fail)} dosya silinemedi."
            QMessageBox.warning(self, APP_NAME, msg + "\n\n" + "\n".join(fail[:20]))
        self.lbl_status.setText(msg)

    def delete_selected(self, ask=False):
        """Seçilileri siler. Birden fazla dosyada (ya da 'Sil' düğmesinde) önce sorar."""
        if self.current_gid is None:
            return
        sel = [i for i in self.grid.selected() if self.items[i].get("alive")]
        if not sel:
            # seçim yoksa: önizlenen (turuncu çerçeveli) dosya silinir
            cur = self.grid._cursor
            if cur in self.grid.cards and self.items[cur].get("alive"):
                sel = [cur]
            else:
                self.lbl_status.setText("Önce silinecek fotoğrafa tıklayın ya da ○ Seç ile seçin.")
                return
        all_group = (self.mode == "match" and not self.browse
                     and set(self.alive(self.current_gid)) <= set(sel))
        if ask or len(sel) > 1 or all_group:
            size = sum(self.items[i]["size"] for i in sel)
            txt = (f"Seçili {len(sel)} dosya silinecek ({core.human_size(size)})."
                   if len(sel) > 1 else f"\"{os.path.basename(self.items[sel[0]]['path'])}\" silinecek.")
            if all_group:
                txt += "\n\n⚠ Bu gruptaki dosyaların HEPSİ seçili; hiçbir kopya kalmayacak."
            txt += ("\n\nSilinenler program kapanırken Geri Dönüşüm Kutusu'na gönderilir; o zamana "
                    "kadar Ctrl+Z ile geri alabilirsiniz.\n\nSilinsin mi?")
            r = QMessageBox.question(self, APP_NAME, txt,
                                     QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                     QMessageBox.StandardButton.Yes)
            if r != QMessageBox.StandardButton.Yes:
                return
        self._trash([self.items[i]["path"] for i in sel])

    def keep_best_in_group(self):
        if self.current_gid is None:
            return
        b = self.best(self.current_gid)
        rest = [self.items[i]["path"] for i in self.alive(self.current_gid) if i != b]
        if rest:
            self._trash(rest)

    def bulk_delete(self):
        if self.browse:
            return
        paths, size = [], 0
        for gid in self.active_gids():
            if len(self.alive(gid)) < 2:
                continue
            b = self.best(gid)
            for i in self.alive(gid):
                if i != b:
                    paths.append(self.items[i]["path"])
                    size += self.items[i]["size"]
        if not paths:
            return
        r = QMessageBox.question(
            self, APP_NAME,
            f"Tüm gruplarda önerilen dosya saklanacak, kalan {len(paths)} dosya "
            f"({core.human_size(size)}) Geri Dönüşüm Kutusu'na gönderilecek.\n\n"
            "Görsel olarak benzer gruplarda (birebir aynı olmayanlarda) farklı fotoğraflar da "
            "olabilir. Önce grupları gözden geçirmeniz önerilir.\n\nDevam edilsin mi?")
        if r == QMessageBox.StandardButton.Yes:
            self._trash(paths)

    # ---------------- geri al ----------------
    def _roots(self):
        return [r for r in (self.last_root, self.root_b) if r]

    def _stage_root_for(self, path):
        p = norm(path)
        for r in self._roots():
            rr = norm(r).rstrip("\\/") + os.sep
            if p.startswith(rr):
                return r
        return None

    def _push_undo(self, desc, steps):
        if steps:
            self.undo_stack.append({"desc": desc, "steps": steps})
            del self.undo_stack[:-50]
        self._update_undo_btn()

    def _update_undo_btn(self):
        if self.undo_stack:
            self.btn_undo.setEnabled(True)
            self.btn_undo.setToolTip(f"Geri al: {self.undo_stack[-1]['desc']}  (Ctrl+Z)")
        else:
            self.btn_undo.setEnabled(False)
            self.btn_undo.setToolTip("Geri alınacak işlem yok")
        self._update_pending_btn()

    # ---------------- bekleyen silinenler ----------------
    def _pending_stats(self):
        """Çöp klasörlerinde bekleyen silinmiş dosyaların sayısı ve toplam boyutu."""
        n, size = 0, 0
        for r in self._stage_roots:
            d = araclar.stage_dir(r)
            try:
                with os.scandir(d) as it:
                    for e in it:
                        name = e.name
                        if (name in (araclar.STAGE_LOG, araclar.STAGE_LOG + ".tmp")
                                or "__yedek__" in name or not e.is_file()):
                            continue
                        n += 1
                        try:
                            size += e.stat().st_size
                        except OSError:
                            pass
            except OSError:
                continue
        return n, size

    def _update_pending_btn(self):
        n, size = self._pending_stats()
        if n:
            self.btn_pending.setText(f"🗑  {n} silinen dosya · {core.human_size(size)}  →  "
                                     "Geri Dönüşüm Kutusu'na gönder")
        self.btn_pending.setVisible(bool(n))

    def send_pending_to_trash(self):
        """Bekleyen tüm silinenleri şimdi Geri Dönüşüm Kutusu'na gönderir."""
        n, size = self._pending_stats()
        self._flush_trash()
        for e in self.undo_stack:
            e["steps"] = [st for st in e["steps"] if st[0] not in ("del", "rotate")]
        self.undo_stack = [e for e in self.undo_stack if e["steps"]]
        self._update_undo_btn()
        left, _ = self._pending_stats()
        msg = f"{n - left} dosya ({core.human_size(size)}) Geri Dönüşüm Kutusu'na gönderildi."
        if left:
            msg += f"  {left} dosya gönderilemedi."
        self.lbl_status.setText(msg)

    def _adopt_leftovers(self, roots):
        """Önceki oturumdan (program çökmesi, elektrik kesintisi…) kalan silinmişleri devral:
        düğmede gösterilsin, Ctrl+Z ile geri alınabilsin, kapanışta gönderilsin."""
        added = 0
        for r in roots:
            if not r or r in self._stage_roots or not araclar.staged_files(r):
                continue
            self._stage_roots.add(r)
            log = araclar._read_log(r)
            steps = []
            for f in araclar.staged_files(r):
                orig = log.get(os.path.basename(f))
                if orig and "__yedek__" not in os.path.basename(f):
                    steps.append(("del", f, orig, r))
            if steps:
                self.undo_stack.insert(0, {"desc": f"önceki oturumda silinen {len(steps)} dosya",
                                           "steps": steps})
                added += len(steps)
        self._update_undo_btn()
        return added

    # ---------------- tarihe göre gruplama ----------------
    _UNITS = [("folder", "📁 Klasöre göre"), ("none", "— Tarih başlığı yok"), ("day", "📅 Güne göre"),
              ("week", "📅 Haftaya göre"), ("month", "📅 Aya göre"), ("year", "📅 Yıla göre"),
              ("source", "📲 Kaynağa göre (TikTok, WhatsApp, Snapchat…)")]

    def _setup_groupby(self, unit=None):
        """Mod değişince 'Grupla' listesini hazırlar (listeleme ve kişiler modlarında görünür)."""
        show = self.mode in ("photos", "videos", "faces")
        self.groupby_row.setVisible(show)
        if not show:
            return
        key = "groupby_faces" if self.mode == "faces" else "groupby_list"
        first = "none" if self.mode == "faces" else "folder"
        self.cmb_groupby.blockSignals(True)
        self.cmb_groupby.clear()
        for k, t in self._UNITS:
            if k in ("folder", "none") and k != first:
                continue
            if k == "source" and self.mode == "faces":
                continue
            self.cmb_groupby.addItem(t, k)
        if unit is None:
            unit = self.settings.value(key, first, type=str)
        if unit == "tiktok":  # önceki sürümün "TikTok / diğerleri" seçeneği
            unit = "source"
        i = self.cmb_groupby.findData(unit)
        self.cmb_groupby.setCurrentIndex(i if i >= 0 else 0)
        self.cmb_groupby.blockSignals(False)
        self.btn_order.blockSignals(True)
        self.btn_order.setChecked(self.settings.value("order_old_first", False, type=bool))
        self.btn_order.setText("⬆ Eski" if self.btn_order.isChecked() else "⬇ Yeni")
        self.btn_order.blockSignals(False)

    def _order_toggled(self, old_first):
        self.btn_order.setText("⬆ Eski" if old_first else "⬇ Yeni")
        self.settings.setValue("order_old_first", old_first)
        self._apply_grouping()

    def _date(self, i):
        d = self._dates.get(i)
        if d is None:
            d = self._dates[i] = araclar.item_date(self.items[i])
        return d

    def _folder_groups(self):
        groups = core.browse_groups(self.items)
        names, parts = {}, {}
        for gid, g in enumerate(groups):
            d = os.path.dirname(self.items[g[0]]["path"])
            try:
                rel = os.path.relpath(d, self.last_root)
            except ValueError:
                rel = d
            parts.setdefault("(ana klasör)" if rel == "." else rel, []).append(gid)
        for rel, gids in parts.items():
            for k, gid in enumerate(gids, 1):
                names[gid] = rel if len(gids) == 1 else f"{rel}  ({k}/{len(gids)})"
        return groups, names

    _FINER = {"year": "month", "month": "day", "week": "day", "source": "month", "tiktok": "month"}

    def _apply_grouping(self, refresh=True):
        """'Grupla' seçimine göre listeyi yeniden düzenler (tarama gerekmez)."""
        if self.mode not in ("photos", "videos", "faces") or not self.items:
            return
        unit = self.cmb_groupby.currentData() or ("none" if self.mode == "faces" else "folder")
        self.settings.setValue("groupby_faces" if self.mode == "faces" else "groupby_list", unit)
        newest = not self.btn_order.isChecked()
        bydate = lambda i: self._date(i)
        if self.mode == "faces":
            # kişiler aynı kalır; her kişinin fotoğrafları tarihe göre sıralanıp başlıklarla bölünür
            for g in self.groups:
                if unit == "none":
                    g.sort(key=lambda i: self.items[i]["path"].lower())
                else:
                    g.sort(key=bydate, reverse=newest)
            self.grid.section_fn = (None if unit == "none" else
                                    (lambda i, u=unit: araclar.period(self._date(i), u)))
            if refresh and self.current_gid is not None:
                self._show_group(self.current_gid)
            self._dirty()
            return
        # listeleme modları: soldaki liste klasöre ya da tarih dönemine göre oluşur
        if unit == "folder":
            groups, names = self._folder_groups()
            self.grid.section_fn = None
        elif unit == "source":
            # nereden geldiğine göre: kamera, TikTok, WhatsApp, Snapchat… (araclar.source_of)
            by_src = {}
            for i, it in enumerate(self.items):
                by_src.setdefault(araclar.source_of(it), []).append(i)
            groups, names = [], {}
            for key, title in araclar.SOURCES:
                g = by_src.get(key)
                if g:
                    names[len(groups)] = title
                    groups.append(sorted(g, key=bydate, reverse=newest))
            self.grid.section_fn = lambda i: araclar.period(self._date(i), "month")
            summary = ", ".join(f"{araclar.SOURCE_TITLES[k].split(' ', 1)[1]} {len(by_src[k])}"
                                for k, _t in araclar.SOURCES if k in by_src)
            if not any("mk" in it for it in self.items):
                self.lbl_status.setText("Bu liste eski bir taramadan; şimdilik sadece dosya adlarına "
                                        "göre ayrıldı. TikTok vb. dosyaların içindeki izlere de bakılması "
                                        "için \"▶ Taramayı başlat\" ile yeniden tarayın (hızlı sürer).")
            else:
                self.lbl_status.setText(f"Kaynaklar: {summary}. Kaynak, dosyanın adından ve içindeki "
                                        "izlerden anlaşılır; anlaşılamayanlar \"Kaynağı belirsiz\"de.")
        else:
            buckets = {}
            for i, it in enumerate(self.items):
                k, title = araclar.period(self._date(i), unit)
                b = buckets.setdefault(k, [title, []])
                b[1].append(i)
            keys = sorted(buckets, reverse=newest)
            groups = [sorted(buckets[k][1], key=bydate, reverse=newest) for k in keys]
            names = {gid: buckets[k][0] for gid, k in enumerate(keys)}
            finer = self._FINER.get(unit)
            self.grid.section_fn = (None if finer is None else
                                    (lambda i, u=finer: araclar.period(self._date(i), u)))
        self.groups = groups
        self.group_names = names
        self.groupby_unit = unit
        self.reviewed = set()
        self.group_icons = {}
        for it in self.items:
            it["ingroup"] = True
        if refresh:
            self.current_gid = None
            self.refresh_view()
            self._dirty()

    def _relocate_item(self, old, new):
        """Bir dosyanın yolu değişti (adlandırma / klasöre ayırma): listedeki kaydı güncelle."""
        i = self.path_index.pop(norm(old), None)
        if i is None:
            return
        self._dirty()
        it = self.items[i]
        it["path"] = new
        self.path_index[norm(new)] = i
        card = self.grid.cards.get(i)
        if card is not None:
            card._name = os.path.basename(new)
            card.setToolTip(new)
            card.set_size(card._size)
        if self.preview_idx == i:
            self._preview(i, autoplay=False)

    def _mark_reviewed_item(self, gid):
        for r in range(self.group_list.count()):
            li = self.group_list.item(r)
            if li.data(ROLE) == gid:
                if not li.text().startswith("✔ "):
                    li.setText("✔ " + li.text())
                li.setForeground(QColor("#6b7280"))
                break

    def _dirty(self):
        if self.items:
            self._save_timer.start()

    # ---------------- oturum kaydı ----------------
    def save_session(self):
        """Tarama sonuçlarını ve incelenen grupları taranan klasöre kaydeder."""
        root = self.last_root
        if not root or not self.items or not os.path.isdir(root):
            return
        try:
            icons = dict(self.group_icons)
            for gid, g in enumerate(self.groups):
                if gid in icons or not g:
                    continue
                t = next((self.items[i].get("thumb") for i in g if self.items[i].get("thumb")), None)
                if t:
                    pm = pixmap_from_b64(t).scaled(64, 64, Qt.AspectRatioMode.KeepAspectRatio,
                                                   Qt.TransformationMode.SmoothTransformation)
                    from PySide6.QtCore import QBuffer, QByteArray
                    ba = QByteArray()
                    buf = QBuffer(ba)
                    buf.open(QBuffer.OpenModeFlag.WriteOnly)
                    pm.save(buf, "JPEG", 75)
                    icons[gid] = base64.b64encode(bytes(ba)).decode("ascii")
            self.group_icons = icons
            data = {
                "version": 1, "root": root, "root_b": self.root_b, "mode": self.mode,
                "browse": self.browse, "crit_desc": self.crit_desc,
                "groupby": self.cmb_groupby.currentData() if self.groupby_row.isVisibleTo(self) else None,
                "time": datetime.now().strftime("%d.%m.%Y %H:%M"),
                "items": [{k: it[k] for k in _SESSION_KEYS if k in it} for it in self.items],
                "groups": self.groups,
                "group_names": {str(k): v for k, v in self.group_names.items()},
                "group_descs": {str(k): v for k, v in self.group_descs.items()},
                "face_meta": [{**{k: v for k, v in m.items() if k != "cent"},
                               "cent": (None if m.get("cent") is None
                                        else [round(float(x), 4) for x in m["cent"]])}
                              for m in self.face_meta],
                "twin": {str(k): v for k, v in self.twin.items()},
                "reviewed": sorted(self.reviewed),
                "current_gid": self.current_gid,
                "icons": {str(k): v for k, v in icons.items()},
            }
            path = os.path.join(root, SESSION_FILE)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False)
            os.replace(tmp, path)
        except Exception:
            pass

    def load_session(self, root):
        """Bu klasörün kayıtlı tarama sonuçlarını geri yükler. Başarılıysa True."""
        try:
            with open(os.path.join(root, SESSION_FILE), encoding="utf-8") as fh:
                data = json.load(fh)
            if data.get("version") != 1 or norm(data.get("root", "")) != norm(root):
                return False
            items = data["items"]
            for it in items:
                if it.get("alive", True) and not os.path.exists(it["path"]):
                    it["alive"] = False  # program kapalıyken silinmiş/taşınmış
            self._clear_results()
            self.items = items
            self.groups = [list(g) for g in data["groups"]]
            self.mode = data.get("mode", "match")
            self.browse = bool(data.get("browse"))
            self.crit_desc = data.get("crit_desc", "")
            self.root_b = data.get("root_b", "") or ""
            self.group_names = {int(k): v for k, v in data.get("group_names", {}).items()}
            self.group_descs = {int(k): v for k, v in data.get("group_descs", {}).items()}
            self.face_meta = []
            for m in data.get("face_meta", []):
                m = dict(m)
                if m.get("cent") is not None:
                    import numpy as np
                    m["cent"] = np.asarray(m["cent"], np.float32)
                self.face_meta.append(m)
            self.twin = {int(k): v for k, v in data.get("twin", {}).items()}
            self.reviewed = set(data.get("reviewed", []))
            self._dates = {}
            gb = data.get("groupby")
            self._setup_groupby(gb)
            if gb and gb not in ("folder", "none"):
                finer = gb if self.mode == "faces" else self._FINER.get(gb)
                self.grid.section_fn = (None if finer is None else
                                        (lambda i, u=finer: araclar.period(self._date(i), u)))
            self.group_icons = {int(k): v for k, v in data.get("icons", {}).items()}
            self.path_index = {norm(it["path"]): i for i, it in enumerate(self.items)}
            for it in self.items:
                it.setdefault("alive", True)
            self.current_gid = None
            active = self.active_gids()
            cg = data.get("current_gid")
            if isinstance(cg, int) and 0 <= cg < len(self.groups) and cg not in active:
                # kaldığınız grup tamamlanmış (tek dosya kalmış): onu ✔ say, sıradaki gruptan devam et
                self.reviewed.add(cg)
                cg = next((g for g in active if g > cg), active[-1] if active else None)
            if cg in active:
                self.current_gid = cg
            active, row = self._rebuild_group_list()
            if active:
                self._set_actions_enabled(True)
                self._show_group(self.group_list.item(row).data(ROLE))
                QTimer.singleShot(0, lambda r=row: self.group_list.scrollToItem(
                    self.group_list.item(r), QListWidget.ScrollHint.PositionAtCenter)
                    if self.group_list.item(r) else None)
            else:
                self._show_empty()
            self._adopt_leftovers([root, self.root_b])
            msg = (f"Son tarama sonuçları geri yüklendi ({data.get('time', '')}). İncelediğiniz "
                   "gruplar ✔ ile işaretli. Yeniden taramak için \"▶ Taramayı başlat\".")
            n, size = self._pending_stats()
            if n:
                msg += (f"  Önceki oturumdan {n} silinen dosya ({core.human_size(size)}) bekliyor: "
                        "Ctrl+Z ile geri alabilir ya da kırmızı düğmeyle gönderebilirsiniz.")
            self.lbl_status.setText(msg)
            return True
        except Exception:
            return False

    def _revive(self, pairs):
        """Geri gelen dosyaları (orijinal yol, geri konduğu yol) listede tekrar göster."""
        revived = []
        for orig, dest in pairs:
            i = self.path_index.get(norm(orig))
            if i is None:
                continue
            if norm(dest) != norm(orig):
                self.path_index.pop(norm(orig), None)
                self.items[i]["path"] = dest
                self.path_index[norm(dest)] = i
            if not self.items[i].get("alive", True):
                self.items[i]["alive"] = True
                revived.append(i)
        if not revived:
            return 0
        gid = next((g for g in range(len(self.groups)) if revived[0] in self.groups[g]), None)
        if gid is not None:
            self.current_gid = gid
            self._rebuild_group_list()
            self._show_group(gid)
            self.grid.set_current(revived[0], autoplay=False)
            QTimer.singleShot(0, lambda: self.grid.ensure_visible(revived[0]))
        return len(revived)

    def undo(self):
        if not self.undo_stack:
            self.lbl_status.setText("Geri alınacak işlem yok.")
            return
        entry = self.undo_stack.pop()
        back, fails = [], 0
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            for st in reversed(entry["steps"]):
                kind = st[0]
                try:
                    if kind == "del":
                        _, staged, orig, root = st
                        back.append((orig, araclar.restore_file(staged, orig, root)))
                    elif kind == "move":
                        _, src, dst = st
                        self._release_files([dst])
                        real = araclar.unique_path(src)
                        os.makedirs(os.path.dirname(real), exist_ok=True)
                        shutil.move(dst, real)
                        back.append((src, real))
                    elif kind == "copy":
                        if not move_to_trash(st[1]):
                            fails += 1
                    elif kind == "relocate":
                        _, old, new = st
                        self._release_files([new])
                        real = araclar.unique_path(old)
                        os.makedirs(os.path.dirname(real), exist_ok=True)
                        shutil.move(new, real)
                        self._relocate_item(new, real)
                    elif kind == "rotate":
                        _, path, backup = st
                        self._release_files([path])
                        araclar.restore_backup(backup, path)
                        self._refresh_visual(path)
                except Exception:
                    fails += 1
        finally:
            QApplication.restoreOverrideCursor()
        rel_new = [st[2] for st in entry["steps"] if st[0] == "relocate"]
        if rel_new and self.last_root:
            araclar.remove_empty_dirs(rel_new, self.last_root)
        n = self._revive(back)
        self._dirty()
        self._update_undo_btn()
        msg = f"Geri alındı: {entry['desc']}."
        if back and not n:
            msg += " (Dosyalar yerine kondu; listede görmek için yeniden tarayın.)"
        if fails:
            msg += f"  {fails} işlem geri alınamadı."
        self.lbl_status.setText(msg)

    def _flush_trash(self, roots=None):
        """Çöp klasörlerindekileri Geri Dönüşüm Kutusu'na gönderir (kapanışta)."""
        roots = [r for r in (roots if roots is not None else self._stage_roots)
                 if r and araclar.staged_files(r)]
        total = sum(len(araclar.staged_files(r)) for r in roots)
        if not total:
            return
        dlg = QProgressDialog(self)
        dlg.setLabelText("Silinen dosyalar Geri Dönüşüm Kutusu'na gönderiliyor…")
        dlg.setCancelButton(None)
        dlg.setRange(0, total)
        dlg.setWindowTitle(APP_NAME)
        dlg.setMinimumDuration(300)
        dlg.setWindowModality(Qt.WindowModality.ApplicationModal)
        done = [0]

        def prog(n, t):
            done[0] += 1
            dlg.setValue(done[0])
            QApplication.processEvents()

        for r in roots:
            araclar.flush_stage(r, move_to_trash, prog)
        dlg.close()

    # ---------------- döndürme ----------------
    def rotate(self, idxs, clockwise):
        steps, fail = [], 0
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            for i in idxs:
                p = self.items[i]["path"]
                root = self._stage_root_for(p)
                bdir = (araclar.stage_dir(root) if root else
                        os.path.join(tempfile.gettempdir(), "BenzerFotografBul_yedek"))
                try:
                    b = araclar.rotate_image(p, clockwise, bdir)
                except Exception:
                    fail += 1
                    continue
                if root:
                    self._stage_roots.add(root)
                steps.append(("rotate", p, b))
                self._refresh_visual(p)
        finally:
            QApplication.restoreOverrideCursor()
        self._push_undo(f"{len(steps)} fotoğrafı döndürme", steps)
        self.lbl_status.setText(f"{len(steps)} fotoğraf döndürüldü." +
                                (f" {fail} fotoğraf döndürülemedi." if fail else "") +
                                "  Geri almak için Ctrl+Z.")

    def _refresh_visual(self, path):
        """Döndürme sonrası küçük resmi, boyutları ve önizlemeyi yenile."""
        i = self.path_index.get(norm(path))
        if i is None:
            return
        it = self.items[i]
        info = core.process_file(path, False)
        if "error" not in info:
            it["w"], it["h"] = info["w"], info["h"]
        it["thumb"] = core.make_thumb(path, it["kind"])
        card = self.grid.cards.get(i)
        if card is not None:
            card.set_pixmap(self._thumb_pixmap(i))
        if self.preview_idx == i:
            self._preview(i, autoplay=False)

    # ---------------- araçlar ----------------
    def _tools_menu(self):
        m = QMenu(self)
        a_org = m.addAction("📅  Tarihe göre klasörlere ayır…")
        a_ren = m.addAction("✏  Toplu yeniden adlandır (çekim tarihine göre)…")
        m.addSeparator()
        a_flush = m.addAction("🗑  Silinenleri şimdi Geri Dönüşüm Kutusu'na gönder")
        a_flush.setEnabled(any(araclar.staged_files(r) for r in self._stage_roots))
        a_flush.setToolTip("Normalde program kapanırken yapılır. Sonrasında silmeler Ctrl+Z ile geri "
                           "alınamaz.")
        act = m.exec(self.btn_tools.mapToGlobal(self.btn_tools.rect().bottomLeft()))
        if act == a_org:
            self.organize_by_date()
        elif act == a_ren:
            self.batch_rename()
        elif act == a_flush:
            self.send_pending_to_trash()

    def _known_dates(self):
        """Taramadan bilinen çekim tarihleri (dosyaları tekrar açmamak için)."""
        return {it["path"]: (it.get("exif_dt") or False) for it in self.items if "exif_dt" in it}

    def _run_plan(self, plan, mode, title):
        dlg = QProgressDialog(self)
        dlg.setLabelText(title)
        dlg.setCancelButton(None)
        dlg.setRange(0, len(plan))
        dlg.setWindowTitle(APP_NAME)
        dlg.setMinimumDuration(300)
        dlg.setWindowModality(Qt.WindowModality.ApplicationModal)

        def prog(n, t):
            if n % 10 == 0 or n == t:
                dlg.setValue(n)
                QApplication.processEvents()

        self._release_files([s_ for s_, _ in plan])
        done, fail = araclar.apply_plan(plan, mode, prog)
        dlg.close()
        return done, fail

    def _plan_dialog(self, title, intro):
        """Ortak önizlemeli plan penceresi iskeleti."""
        dlg = QDialog(self)
        dlg.setWindowTitle(title)
        dlg.resize(820, 600)
        v = QVBoxLayout(dlg)
        lbl = QLabel(intro)
        lbl.setWordWrap(True)
        v.addWidget(lbl)
        form = QGridLayout()
        v.addLayout(form)
        prev = QPlainTextEdit()
        prev.setReadOnly(True)
        prev.setPlaceholderText("Önizlemek için \"Önizle\"ye basın.")
        v.addWidget(prev, 1)
        row = QHBoxLayout()
        b_prev = QPushButton("🔍 Önizle")
        b_apply = QPushButton("✔ Uygula")
        b_apply.setEnabled(False)
        b_apply.setStyleSheet("QPushButton{background:#2563eb;color:white;font-weight:600;"
                              "padding:5px 16px;border-radius:5px}"
                              "QPushButton:disabled{background:#9ca3af}")
        b_close = QPushButton("Kapat")
        b_close.clicked.connect(dlg.reject)
        row.addWidget(b_prev)
        row.addStretch(1)
        row.addWidget(b_apply)
        row.addWidget(b_close)
        v.addLayout(row)
        return dlg, form, prev, b_prev, b_apply

    def organize_by_date(self):
        root = self.last_root
        if not root or not os.path.isdir(root):
            QMessageBox.information(self, APP_NAME, "Önce bir klasör seçin.")
            return
        dlg, form, prev, b_prev, b_apply = self._plan_dialog(
            "Tarihe göre klasörlere ayır",
            f"<b>{root}</b> klasöründeki (alt klasörler dahil) bütün fotoğraf ve videolar çekim "
            "tarihlerine göre klasörlere ayrılır. Çekim tarihi yoksa dosya adındaki tarih, o da yoksa "
            "dosya tarihi kullanılır. İşlem Ctrl+Z ile geri alınabilir.")
        dest = [root]
        lbl_dest = QLabel(f"<b>{root}</b>")
        b_dest = QPushButton("Değiştir…")
        cmb_s = QComboBox()
        cmb_s.addItem("Yıl \\ Ay   (2019 \\ 07 - Temmuz)", "ym")
        cmb_s.addItem("Yıl   (2019)", "y")
        cmb_s.addItem("Yıl \\ Hafta   (2019 \\ 28. hafta (08-14 Temmuz))", "yw")
        cmb_s.addItem("Yıl \\ Ay \\ Gün   (2019 \\ 07 - Temmuz \\ 14)", "ymd")
        cmb_op = QComboBox()
        cmb_op.addItem("Taşı", "move")
        cmb_op.addItem("Kopyala (asılları yerinde kalsın)", "copy")
        form.addWidget(QLabel("Hedef klasör:"), 0, 0)
        form.addWidget(lbl_dest, 0, 1)
        form.addWidget(b_dest, 0, 2)
        form.addWidget(QLabel("Klasör düzeni:"), 1, 0)
        form.addWidget(cmb_s, 1, 1, 1, 2)
        form.addWidget(QLabel("İşlem:"), 2, 0)
        form.addWidget(cmb_op, 2, 1, 1, 2)
        state = {"plan": []}

        def invalidate(*_):
            state["plan"] = []
            b_apply.setEnabled(False)

        def pick():
            d = QFileDialog.getExistingDirectory(dlg, "Hedef klasör", dest[0])
            if d:
                dest[0] = os.path.normpath(d)
                lbl_dest.setText(f"<b>{dest[0]}</b>")
                invalidate()

        def make():
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                files = core.scan(root)
                plan = araclar.plan_organize(files, dest[0], cmb_s.currentData(), self._known_dates())
            finally:
                QApplication.restoreOverrideCursor()
            state["plan"] = plan
            lines = [f"{len(plan)} dosya {'taşınacak' if cmb_op.currentData() == 'move' else 'kopyalanacak'}"
                     f" ({len(files) - len(plan)} dosya zaten doğru yerde).", ""]
            for s_, d_ in plan[:300]:
                lines.append(f"{os.path.relpath(s_, root)}   →   {os.path.relpath(d_, dest[0])}")
            if len(plan) > 300:
                lines.append(f"… ve {len(plan) - 300} dosya daha")
            prev.setPlainText("\n".join(lines))
            b_apply.setEnabled(bool(plan))

        def apply():
            plan, mode = state["plan"], cmb_op.currentData()
            done, fail = self._run_plan(plan, mode, "Dosyalar klasörlere ayrılıyor…")
            if mode == "move":
                for s_, d_ in done:
                    self._relocate_item(s_, d_)
                araclar.remove_empty_dirs([s_ for s_, _ in done], root)
                self._push_undo(f"{len(done)} dosyayı tarihe göre klasörlere ayırma",
                                [("relocate", s_, d_) for s_, d_ in done])
            else:
                self._push_undo(f"{len(done)} dosyayı tarihe göre kopyalama",
                                [("copy", d_) for _, d_ in done])
            if fail:
                QMessageBox.warning(dlg, APP_NAME, f"{len(fail)} dosyada hata:\n" +
                                    "\n".join(f"{a}: {b}" for a, b in fail[:15]))
            self.lbl_status.setText(f"{len(done)} dosya tarihe göre klasörlere ayrıldı. "
                                    "Geri almak için Ctrl+Z.")
            dlg.accept()

        b_dest.clicked.connect(pick)
        cmb_s.currentIndexChanged.connect(invalidate)
        cmb_op.currentIndexChanged.connect(invalidate)
        b_prev.clicked.connect(make)
        b_apply.clicked.connect(apply)
        dlg.exec()

    def batch_rename(self, scope_idxs=None):
        sel = [i for i in (scope_idxs or self.grid.selected()) if self.items[i].get("alive")]
        grp = self.alive(self.current_gid) if self.current_gid is not None else []
        allv = [i for i, it in enumerate(self.items) if it.get("alive") and it.get("ingroup")]
        scopes = [(f"Seçili dosyalar ({len(sel)})", sel), (f"Bu gruptaki dosyalar ({len(grp)})", grp),
                  (f"Listelenen tüm dosyalar ({len(allv)})", allv)]
        scopes = [(t, x) for t, x in scopes if x]
        if not scopes:
            QMessageBox.information(self, APP_NAME, "Önce bir tarama yapın ya da dosya seçin.")
            return
        dlg, form, prev, b_prev, b_apply = self._plan_dialog(
            "Toplu yeniden adlandır",
            "Dosyalar çekim tarihlerine göre okunaklı isimlerle yeniden adlandırılır, örn. "
            "<b>IMG_20190714_102205.jpg → 2019-07-14 10.22.05.jpg</b>. Dosyalar kendi klasörlerinde "
            "kalır. Aynı ana denk gelenlere (2), (3) eklenir. İşlem Ctrl+Z ile geri alınabilir.")
        cmb_scope = QComboBox()
        for t, x in scopes:
            cmb_scope.addItem(t, x)
        cmb_style = QComboBox()
        cmb_style.addItem("Tarih ve saat   (2019-07-14 10.22.05)", "datetime")
        cmb_style.addItem("Sadece tarih   (2019-07-14)", "date")
        txt = QLineEdit()
        txt.setPlaceholderText("isteğe bağlı, örn. Tatil  →  Tatil 2019-07-14 10.22.05.jpg")
        form.addWidget(QLabel("Hangi dosyalar:"), 0, 0)
        form.addWidget(cmb_scope, 0, 1)
        form.addWidget(QLabel("Biçim:"), 1, 0)
        form.addWidget(cmb_style, 1, 1)
        form.addWidget(QLabel("Başına eklenecek yazı:"), 2, 0)
        form.addWidget(txt, 2, 1)
        state = {"plan": []}

        def invalidate(*_):
            state["plan"] = []
            b_apply.setEnabled(False)

        def make():
            idxs = cmb_scope.currentData()
            files = [self.items[i]["path"] for i in idxs]
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                plan = araclar.plan_rename(files, txt.text(), self._known_dates(), cmb_style.currentData())
            finally:
                QApplication.restoreOverrideCursor()
            state["plan"] = plan
            lines = [f"{len(plan)} dosyanın adı değişecek ({len(files) - len(plan)} dosya zaten "
                     "bu adda).", ""]
            lines += [f"{os.path.basename(a)}   →   {os.path.basename(b)}" for a, b in plan[:300]]
            if len(plan) > 300:
                lines.append(f"… ve {len(plan) - 300} dosya daha")
            prev.setPlainText("\n".join(lines))
            b_apply.setEnabled(bool(plan))

        def apply():
            done, fail = self._run_plan(state["plan"], "move", "Dosyalar yeniden adlandırılıyor…")
            for a, b in done:
                self._relocate_item(a, b)
            self._push_undo(f"{len(done)} dosyayı toplu adlandırma",
                            [("relocate", a, b) for a, b in done])
            if fail:
                QMessageBox.warning(dlg, APP_NAME, f"{len(fail)} dosyada hata:\n" +
                                    "\n".join(f"{a}: {b}" for a, b in fail[:15]))
            self.lbl_status.setText(f"{len(done)} dosya yeniden adlandırıldı. Geri almak için Ctrl+Z.")
            dlg.accept()

        cmb_scope.currentIndexChanged.connect(invalidate)
        cmb_style.currentIndexChanged.connect(invalidate)
        txt.textChanged.connect(invalidate)
        b_prev.clicked.connect(make)
        b_apply.clicked.connect(apply)
        dlg.exec()

    # ---------------- karşılaştır / tam ekran ----------------
    def compare(self, a, b, labels=("", "")):
        self._stop_video()
        CompareDialog(self, a, b, labels).exec()

    def open_viewer(self, idx):
        order = [i for i in self.grid.order if self.items[i].get("alive")]
        if not order:
            return
        self._stop_video()
        self._viewer = FullViewer(self, order, idx)
        self._viewer.showFullScreen()
        self._viewer.activateWindow()

    def _on_folder_drop(self, paths, dest):
        """Taşıma klasörüne bırakılınca: taşınsın mı, kopyalansın mı?"""
        mode = getattr(self, "_drop_choice", None)
        if mode is None:
            box = QMessageBox(self)
            box.setWindowTitle(APP_NAME)
            box.setIcon(QMessageBox.Icon.Question)
            n = len(paths)
            what = f"Seçili {n} dosya" if n > 1 else f"\"{os.path.basename(paths[0])}\""
            box.setText(f"{what} \"{os.path.basename(dest) or dest}\" klasörüne bırakıldı.\n\n"
                        f"{'Hepsi taşınsın mı, kopyalansın mı?' if n > 1 else 'Taşınsın mı, kopyalansın mı?'}")
            b_move = box.addButton(f"➡  {n} dosyayı taşı" if n > 1 else "➡  Taşı",
                                   QMessageBox.ButtonRole.AcceptRole)
            b_copy = box.addButton(f"📑  {n} dosyayı kopyala" if n > 1 else "📑  Kopyala",
                                   QMessageBox.ButtonRole.AcceptRole)
            box.addButton("İptal", QMessageBox.ButtonRole.RejectRole)
            box.setDefaultButton(b_move)
            chk = QCheckBox("Program kapanana kadar tekrar sorma")
            box.setCheckBox(chk)
            box.exec()
            clicked = box.clickedButton()
            if clicked == b_move:
                mode = "move"
            elif clicked == b_copy:
                mode = "copy"
            else:
                return
            if chk.isChecked():
                self._drop_choice = mode
        if mode == "copy":
            self.copy_files(paths, dest)
        else:
            self.move_files(paths, dest)

    def move_files(self, paths, dest):
        if not os.path.isdir(dest):
            QMessageBox.warning(self, APP_NAME, f"Klasör bulunamadı:\n{dest}")
            return
        self._release_files(paths)
        moved, fail, steps = [], [], []
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            for p in paths:
                if not os.path.exists(p):
                    continue
                if norm(os.path.dirname(p)) == norm(dest):
                    continue
                try:
                    dst = unique_dest(dest, os.path.basename(p))
                    shutil.move(p, dst)
                    moved.append(p)
                    steps.append(("move", p, dst))
                except Exception as e:
                    fail.append(f"{p}: {e}")
        finally:
            QApplication.restoreOverrideCursor()
        self._push_undo(f"{len(steps)} dosyayı taşıma", steps)
        self.mark_gone(moved)
        msg = f"{len(moved)} dosya taşındı → {dest}"
        if fail:
            QMessageBox.warning(self, APP_NAME, "Taşınamayanlar:\n" + "\n".join(fail[:20]))
        self.lbl_status.setText(msg)

    def closeEvent(self, e):
        self._save_timer.stop()
        self.save_session()
        self._stop_video()
        if self._viewer is not None:
            self._viewer.close()
        self._flush_trash()
        self._stop_thumbs()
        self._reset_thumb_pool()
        for th, wk in list(self._thumb_jobs):
            wk.stopped = True
            th.quit()
            th.wait(3000)
        if self.worker:
            self.worker.cancelled = True
        if self.thread:
            self.lbl_status.setText("Kapatılıyor…")
            self.thread.quit()
            self.thread.wait(15000)
        e.accept()


def main():
    if sys.platform.startswith("win"):
        try:  # görev çubuğunda Python simgesi yerine uygulama simgesi görünsün
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("BenzerFotografBul.Uygulama")
        except Exception:
            pass
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setStyle("Fusion")
    app.setWindowIcon(app_icon())
    w = MainWindow()
    w.show()
    if len(sys.argv) > 1 and os.path.isdir(sys.argv[1]):
        w._set_folder(os.path.normpath(sys.argv[1]))  # tarama kullanıcı başlatınca
    return app.exec()


def _log_crash(msg=None):
    msg = msg or traceback.format_exc()
    try:
        base = os.path.dirname(os.path.abspath(sys.argv[0]))
        with open(os.path.join(base, "hata_kaydi.txt"), "a", encoding="utf-8") as fh:
            fh.write(f"\n--- {datetime.now()} ---\n{msg}")
    except Exception:
        pass
    try:
        QMessageBox.critical(None, APP_NAME, "Beklenmeyen bir hata oluştu. Ayrıntılar "
                             "hata_kaydi.txt dosyasına yazıldı.\n\n" + msg[-1500:])
    except Exception:
        pass


if __name__ == "__main__":
    import multiprocessing
    multiprocessing.freeze_support()
    try:  # uygulama beklenmedik şekilde kapanırsa nedenini hata_kaydi.txt'ye yaz
        import faulthandler
        _fh = open(os.path.join(os.path.dirname(os.path.abspath(sys.argv[0])), "hata_kaydi.txt"),
                   "a", encoding="utf-8")
        faulthandler.enable(file=_fh, all_threads=True)
    except Exception:
        pass
    sys.excepthook = lambda *a: _log_crash("".join(traceback.format_exception(*a)))
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception:
        _log_crash()
        sys.exit(1)
