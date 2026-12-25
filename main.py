# -*- coding: utf-8 -*-
"""
WordSpell —— 考研英语拼写记忆助手
入口 + 主窗口 + 所有页面
"""
import os
import sys
import json
import random
import datetime
import shutil
import ctypes
import time
import math
import struct
import logging
import threading
import traceback

from PySide6.QtCore import (
    Qt, QTimer, QPropertyAnimation, QPoint, QUrl, Signal, QEasingCurve,
    QParallelAnimationGroup, Property, QEvent, QRectF, QPointF, QVariantAnimation,
    QSize, QRect, QObject
)
from PySide6.QtGui import (
    QPixmap, QFont, QIcon, QColor, QPainter, QPainterPath, QPen, QBrush,
    QLinearGradient, QRadialGradient, QFontMetrics, QRegion, QImage,
    QShortcut, QKeySequence, QPalette
)
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QStackedWidget, QLabel,
    QPushButton, QVBoxLayout, QHBoxLayout, QLineEdit, QProgressBar,
    QFrame, QGraphicsDropShadowEffect, QSlider, QCheckBox, QComboBox,
    QMessageBox, QFileDialog, QSizePolicy, QSpacerItem, QDialog,
    QListWidget, QListWidgetItem, QScrollArea, QGraphicsOpacityEffect,
    QGridLayout, QButtonGroup, QAbstractButton
)
from PySide6.QtMultimedia import QMediaPlayer, QAudioOutput, QMediaDevices

import core
from core import (
    WordBank, Settings, ProgressStore, audio_url, fetch_bing_wallpaper_url,
    download_to, play_correct, play_wrong, play_finish, run_async,
    play_tick, play_click, play_select, play_card,
    app_data_dir, DATA_DIR, fetch_word_image_url, fetch_word_image_urls,
    syllable_html, online_lookup, online_suggest, network_online, GRADUATE_STAGE,
    similar_words, find_word, short_def, fetch_audio_to
)

APP_NAME = "WordSpell"
WINDOW_W, WINDOW_H = 1400, 900
TITLEBAR_H = 40
UI_FONT_FAMILY = "Microsoft YaHei UI"

import ws_log
import ws_update
from version import APP_VERSION, BUILD_DATE

log = logging.getLogger("wordspell.ui")


def ui_font(px, weight=QFont.Normal, spacing=None):
    """统一界面字体：避免自绘文字落到和控件不同的字体族/字重。"""
    f = QFont(UI_FONT_FAMILY)
    f.setPixelSize(max(1, int(round(px))))
    f.setWeight(weight)
    f.setHintingPreference(QFont.PreferFullHinting)
    if spacing is not None:
        f.setLetterSpacing(QFont.AbsoluteSpacing, spacing)
    return f


def soft_wrap_text(text: str, run: int = 12) -> str:
    """给没有空格的长串（文件名、网址、路径）插入换行机会。
    优先在分隔符后断开（\\ / _ - . 等），只有一整段超过 run 个字母时才硬切，
    避免把单词/目录名拦腰截断。"""
    out = []
    n = 0
    for ch in text:
        out.append(ch)
        if ch in "\n\t\u3000" or "\u4e00" <= ch <= "\u9fff":
            n = 0
            continue
        if ch in " /\\_-.?&=:;,|@#%+~'\"()[]{}<>（）「」【】":
            out.append("\u200b")
            n = 0
            continue
        n += 1
        if n >= run:
            out.append("\u200b")
            n = 0
    return "".join(out)


def apply_round_window_region(widget, radius=16):
    """给不透明无边框窗口裁出真正的圆角区域。

    DWM 的圆角只处理非客户区，无边框窗口整个客户区都是可绘制区域，
    圆角外的黑底会直接露出来；这里用窗口 region 裁掉四角。
    """
    if sys.platform != "win32":
        return False
    try:
        import ctypes.wintypes as wt
        hwnd = int(widget.winId())
        rect = wt.RECT()
        ctypes.windll.user32.GetClientRect(hwnd, ctypes.byref(rect))
        w, h = int(rect.right), int(rect.bottom)
        if w <= 2 or h <= 2:
            return False
        dpr = max(1.0, float(widget.devicePixelRatioF()))
        r = max(2, int(round(radius * dpr)))
        gdi = ctypes.WinDLL("gdi32")
        user = ctypes.WinDLL("user32")
        create = gdi.CreateRoundRectRgn
        create.restype = ctypes.c_void_p
        create.argtypes = [ctypes.c_int] * 6
        set_rgn = user.SetWindowRgn
        set_rgn.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_bool]
        set_rgn.restype = ctypes.c_int
        delete = gdi.DeleteObject
        delete.argtypes = [ctypes.c_void_p]
        hrgn = create(0, 0, w + 1, h + 1, r, r)
        if not hrgn:
            return False
        if set_rgn(hwnd, hrgn, True):
            return True
        delete(hrgn)
    except Exception as _e:
        log.debug("忽略异常 L128 <%s>: %s", "delete(hrgn)", _e)
    return False


def sync_audio_device(audio_out):
    """每次发音前跟随系统当前的默认输出设备。

    QAudioOutput 在创建时绑定设备；Windows 里切换扬声器/耳机后，
    已创建的播放器仍会留在旧设备上，必须在下次播放前重新取默认设备。
    """
    try:
        dev = QMediaDevices.defaultAudioOutput()
        if dev is None or dev.isNull():
            return False
        if audio_out.device() != dev:
            audio_out.setDevice(dev)
            return True
    except Exception as _e:
        log.debug("忽略异常 L146 <%s>: %s", "return True", _e)
    return False


# ---------- 自定义壁纸库 ----------
WALLPAPER_EXTS = (".jpg", ".jpeg", ".png", ".bmp", ".webp")


def wallpaper_dir():
    d = os.path.join(app_data_dir(), "wallpapers")
    os.makedirs(d, exist_ok=True)
    return d


def list_wallpapers():
    d = wallpaper_dir()
    try:
        files = [f for f in os.listdir(d) if f.lower().endswith(WALLPAPER_EXTS)]
    except Exception:
        return []
    files.sort(key=lambda f: os.path.getmtime(os.path.join(d, f)), reverse=True)
    return files


def import_wallpaper(src_path: str) -> str:
    """把用户选的图片复制进壁纸库，返回文件名"""
    ext = os.path.splitext(src_path)[1].lower()
    if ext not in WALLPAPER_EXTS:
        ext = ".jpg"
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    name = f"wall_{stamp}{ext}"
    dst = os.path.join(wallpaper_dir(), name)
    i = 1
    while os.path.exists(dst):
        name = f"wall_{stamp}_{i}{ext}"
        dst = os.path.join(wallpaper_dir(), name)
        i += 1
    shutil.copyfile(src_path, dst)
    return name


def wallpaper_path(name: str) -> str:
    return os.path.join(wallpaper_dir(), name) if name else ""


def rounded_thumb(path: str, w: int, h: int, radius: int = 10) -> QPixmap:
    """居中裁切 + 圆角缩略图"""
    pm = QPixmap(path)
    if pm.isNull():
        return pm
    scale = max(w / max(1, pm.width()), h / max(1, pm.height()))
    pm = pm.scaled(int(pm.width() * scale), int(pm.height() * scale),
                   Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    x = max(0, (pm.width() - w) // 2)
    y = max(0, (pm.height() - h) // 2)
    out = QPixmap(w, h)
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.SmoothPixmapTransform, True)
    clip = QPainterPath()
    clip.addRoundedRect(QRectF(0, 0, w, h), radius, radius)
    p.setClipPath(clip)
    p.drawPixmap(QRectF(0, 0, w, h), pm, QRectF(x, y, w, h))
    p.end()
    return out


# ---------- 图符化备选配图 ----------
EMOJI_RULES = [
    ("放弃", "🗑️"), ("抛弃", "🗑️"), ("扔掉", "🗑️"), ("苹果", "🍎"),
    ("易碎", "🥀"), ("脆", "🥀"), ("勤奋", "💪"), ("努力", "💪"),
    ("获得", "🎁"), ("得到", "🎁"), ("购买", "🛒"), ("买", "🛒"),
    ("钱", "💰"), ("货币", "💰"), ("银行", "🏦"), ("投资", "📈"),
    ("增长", "📈"), ("减少", "📉"), ("下降", "📉"), ("会议", "🗣️"),
    ("讨论", "🗣️"), ("争论", "🗣️"), ("旅行", "✈️"), ("旅游", "🧳"),
    ("飞机", "✈️"), ("车", "🚗"), ("船", "🚢"), ("路", "🛣️"),
    ("家", "🏠"), ("房间", "🚪"), ("学校", "🏫"), ("学习", "📚"),
    ("书", "📚"), ("写", "✍️"), ("读", "📖"), ("说", "💬"),
    ("听", "👂"), ("看", "👀"), ("想", "🤔"), ("知道", "💡"),
    ("记忆", "🧠"), ("忘记", "🌫️"), ("梦", "🌙"), ("睡", "😴"),
    ("吃", "🍽️"), ("喝", "🥤"), ("水", "💧"), ("火", "🔥"),
    ("雨", "🌧️"), ("雪", "❄️"), ("风", "🌬️"), ("太阳", "☀️"),
    ("天空", "🌤️"), ("海", "🌊"), ("山", "⛰️"), ("树", "🌳"),
    ("花", "🌸"), ("动物", "🐾"), ("狗", "🐕"), ("猫", "🐈"),
    ("鸟", "🐦"), ("鱼", "🐟"), ("医生", "🩺"), ("医院", "🏥"),
    ("病", "🤒"), ("健康", "💚"), ("法律", "⚖️"), ("政府", "🏛️"),
    ("战争", "⚔️"), ("和平", "🕊️"), ("危险", "⚠️"), ("安全", "🛡️"),
    ("时间", "⏰"), ("快", "⚡"), ("慢", "🐌"), ("开始", "🚀",
    ), ("结束", "🏁"), ("工作", "💼"), ("职业", "💼"), ("音乐", "🎵"),
    ("艺术", "🎨"), ("颜色", "🎨"), ("光", "✨"), ("黑暗", "🌑"),
    ("爱", "❤️"), ("快乐", "😊"), ("悲伤", "😢"), ("愤怒", "😠"),
    ("害怕", "😨"), ("成功", "🏆"), ("失败", "📉"), ("帮助", "🤝"),
    ("合作", "🤝"), ("竞争", "🥇"), ("问题", "❓"), ("答案", "✅"),
    ("原因", "🔍"), ("结果", "🎯"), ("计划", "🗒️"), ("想法", "💭"),
    ("力量", "🦾"), ("小", "🐜"), ("大", "🦣"), ("新", "🆕"),
    ("旧", "🕰️"), ("干净", "🧼"), ("脏", "🧹"), ("热", "🌡️"),
    ("冷", "🥶"), ("甜", "🍬"), ("苦", "☕"), ("食物", "🍞"),
]


def meaning_emoji(text: str) -> str:
    for key, emo in EMOJI_RULES:
        if key in text:
            return emo
    return "📘"
def word_img_cache_path(word: str) -> str:
    d = os.path.join(app_data_dir(), "img_cache")
    os.makedirs(d, exist_ok=True)
    safe = word.strip().lower().replace("/", "_").replace(" ", "_")[:40]
    return os.path.join(d, safe + ".jpg")


WORD_IMG_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".bmp")


def local_word_img(word: str) -> str:
    """用户自己放进 wordimg 文件夹的同名图片，优先级最高"""
    d = os.path.join(app_data_dir(), "wordimg")
    if not os.path.isdir(d):
        return ""
    safe = word.strip().lower().replace("/", "_").replace(" ", "_")
    for ext in WORD_IMG_EXTS:
        p = os.path.join(d, safe + ext)
        if os.path.exists(p):
            return p
    return ""


_IMG_PENDING = {}    # word -> (dest, cb, deadline)
_IMG_POLLER = None


def _img_poll():
    now = datetime.datetime.now()
    for word in list(_IMG_PENDING.keys()):
        dest, cb, ttl = _IMG_PENDING[word]
        if os.path.exists(dest):
            _IMG_PENDING.pop(word, None)
            try:
                cb(dest)
            except Exception as e:
                print("word image callback error:", e)
        elif now >= ttl:
            _IMG_PENDING.pop(word, None)


def _ensure_img_poller():
    global _IMG_POLLER
    if _IMG_POLLER is None:
        _IMG_POLLER = QTimer()
        _IMG_POLLER.setInterval(400)
        _IMG_POLLER.timeout.connect(_img_poll)
        _IMG_POLLER.start()


def ensure_word_image(word: str, cb, force: bool = False, hint: str = "",
                      allow_online: bool = False):
    """本地 wordimg/<word>.jpg → 已有缓存 →（允许时）后台在线抓一张，成功后主线程回调"""
    local = local_word_img(word)
    if local:
        QTimer.singleShot(0, lambda: cb(local))
        return
    dest = word_img_cache_path(word)
    if os.path.exists(dest) and not force:
        try:
            if os.path.getsize(dest) > 2000:
                QTimer.singleShot(0, lambda: cb(dest))
                return
            os.remove(dest)
        except Exception as _e:
            log.debug("忽略异常 L317 <%s>: %s", "os.remove(dest)", _e)
    if not allow_online:
        return

    def work():
        urls = fetch_word_image_urls(word, hint)
        for u in urls:
            if not download_to(u, dest):
                continue
            if os.path.getsize(dest) < 2000:
                try:
                    os.remove(dest)
                except Exception as _e:
                    log.debug("忽略异常 L330 <%s>: %s", "os.remove(dest)", _e)
                continue
            return

    # 主线程轮询等待文件落地（工作线程不能直接碰界面）
    _ensure_img_poller()
    _IMG_PENDING[word] = (dest, cb, datetime.datetime.now() + datetime.timedelta(seconds=20))
    if network_online():
        run_async(work)


class WordImage(QWidget):
    """圆角、居中裁切的配图；没有图时画一块柔和的占位"""

    def __init__(self, w=680, h=300, radius=16, parent=None, caption=True):
        super().__init__(parent)
        self.setFixedSize(w, h)
        self._radius = radius
        self._pm = None
        self._word = ""
        self._def = ""
        self._dark = True
        self._caption = bool(caption)

    def set_dark(self, dark: bool):
        self._dark = dark
        self.update()

    def set_word(self, word: str, definition: str = ""):
        self._word = word
        self._def = definition or self._def
        self._pm = None
        self.update()

    def set_pixmap(self, pm):
        self._pm = pm
        self.update()

    def clear(self):
        self._pm = None
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        w, h = self.width(), self.height()
        path = QPainterPath()
        path.addRoundedRect(QRectF(0, 0, w, h), self._radius, self._radius)
        p.setClipPath(path)
        if self._pm is not None and not self._pm.isNull():
            pm = self._pm
            scale = max(w / max(1, pm.width()), h / max(1, pm.height()))
            sw, sh = int(pm.width() * scale) + 1, int(pm.height() * scale) + 1
            pm = pm.scaled(sw, sh, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
            p.drawPixmap(QRectF(0, 0, w, h), pm, QRectF((sw - w) / 2, (sh - h) / 2, w, h))
        else:
            g = QLinearGradient(0, 0, w, h)
            if self._dark:
                g.setColorAt(0, QColor(28, 30, 52, 150))
                g.setColorAt(1, QColor(12, 14, 28, 178))
                cap_c = QColor(255, 255, 255, 110)
                glow = QColor(255, 226, 170, 62)
            else:
                g.setColorAt(0, QColor(255, 255, 255, 132))
                g.setColorAt(1, QColor(226, 234, 248, 118))
                cap_c = QColor(60, 70, 100, 130)
                glow = QColor(255, 214, 150, 90)
            p.fillRect(QRectF(0, 0, w, h), g)
            # 柔光，让占位图不空
            rg = QRadialGradient(QPointF(w / 2, h / 2), max(w, h) * 0.34)
            rg.setColorAt(0.0, glow)
            rg.setColorAt(1.0, QColor(glow.red(), glow.green(), glow.blue(), 0))
            p.setBrush(QBrush(rg))
            p.setPen(Qt.NoPen)
            p.drawEllipse(QPointF(w / 2, h / 2), max(w, h) * 0.34,
                          max(w, h) * 0.34)
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(QColor(255, 255, 255, 46) if self._dark
                          else QColor(90, 110, 150, 46), 1))
            p.drawRoundedRect(QRectF(0.5, 0.5, w - 1, h - 1), self._radius, self._radius)

            emo = meaning_emoji(self._def) if self._def else "📘"
            f = p.font()
            f.setFamily("Segoe UI Emoji")
            f.setPixelSize(int(min(h * (0.58 if not self._caption else 0.46), 168)))
            p.setFont(f)
            p.drawText(QRectF(0, -h * 0.08, w, h), Qt.AlignCenter, emo)

            if not self._caption:
                p.end()
                return

            f2 = p.font()
            f2.setFamily("Microsoft YaHei")
            f2.setPixelSize(14)
            p.setFont(f2)
            p.setPen(cap_c)
            cap = (self._def.split("；")[0].split(";")[0].strip() if self._def else "")
            cap = cap.replace("vt.", "").replace("vi.", "").replace("n.", "") \
                       .replace("adj.", "").replace("adv.", "").strip()
            cap = cap[:14]
            if cap:
                p.drawText(QRectF(0, h * 0.72, w, 28), Qt.AlignHCenter | Qt.AlignTop, cap)
        p.end()


# 词库 key -> 数据文件
BANK_FILES = {
    "gaokao": "words_gaokao.json",
    "kaoyan": "words_kaoyan.json",
    "ielts": "words_ielts.json",
}
# 高考教材分册（按学习顺序）
GAOKAO_BOOKS = ["必修一", "必修二", "必修三", "选修一", "选修二",
                "选修三", "选修四", "课标基础"]


# ============================================================
# 主题样式（浅色 / 深色）
# ============================================================
LIGHT_OVERLAY = ("qlineargradient(x1:0, y1:0, x2:0, y2:1,"
                 " stop:0 rgba(255,255,255,96),"
                 " stop:0.45 rgba(248,251,255,72),"
                 " stop:1 rgba(203,220,244,54))")
DARK_OVERLAY = "rgba(8, 12, 22, 104)"


def pixmap_luminance(pm: QPixmap) -> float:
    """壁纸平均亮度（0-255），用来决定夜间遮罩要压多深"""
    try:
        img = pm.toImage().scaled(32, 32, Qt.IgnoreAspectRatio,
                                  Qt.SmoothTransformation).convertToFormat(
            QImage.Format_Grayscale8)
        n = img.width() * img.height()
        if n <= 0:
            return 128.0
        data = img.constBits()
        return float(sum(data[i] for i in range(n))) / n
    except Exception:
        return 128.0


# 壁纸每天换，所以底色不能按某一张图手工调，只能“量出来再补”
# 思路：把文字所在的那块区域单独取样，取一个偏亮的分位（默认 85%），
# 然后用一层白/黑把这块的最终亮度拉进安全区间——任何壁纸都成立。
_ZONE_CACHE = {}


def zone_luminance(pm: QPixmap, rx0: float, ry0: float, rx1: float, ry1: float,
                   q: float = 0.85) -> float:
    """取壁纸某块区域（比例坐标）的亮度分位值，代表那块最亮处有多亮"""
    if pm is None or pm.isNull():
        return 128.0
    key = (pm.cacheKey(), round(rx0, 3), round(ry0, 3), round(rx1, 3),
           round(ry1, 3), q)
    hit = _ZONE_CACHE.get(key)
    if hit is not None:
        return hit
    try:
        img = pm.toImage().scaled(160, 90, Qt.IgnoreAspectRatio,
                                  Qt.SmoothTransformation)
        x0, y0 = int(img.width() * rx0), int(img.height() * ry0)
        x1, y1 = int(img.width() * rx1), int(img.height() * ry1)
        sub = img.copy(x0, y0, max(1, x1 - x0), max(1, y1 - y0)).convertToFormat(
            QImage.Format_Grayscale8)
        w, h = sub.width(), sub.height()
        vals = []
        for y in range(0, h, max(1, h // 24)):
            for x in range(0, w, max(1, w // 32)):
                vals.append(sub.pixelColor(x, y).red())
        if not vals:
            return 128.0
        vals.sort()
        lum = float(vals[min(len(vals) - 1, int(len(vals) * q))])
    except Exception:
        return 128.0
    if len(_ZONE_CACHE) > 64:
        _ZONE_CACHE.clear()
    _ZONE_CACHE[key] = lum
    return lum


def guard_alpha(lum: float, dark: bool, floor_a: int = 0) -> int:
    """把「文字底下这块」的亮度拉到安全区间所需的遮罩不透明度（0-255）。
    白天往纸白拉（保证深色字够黑），夜里往墨蓝压（保证白字够亮）。"""
    if dark:
        target = 46.0
        if lum <= target:
            a = 0.0
        else:
            a = 1.0 - target / max(lum, 1.0)
        a = min(0.86, a)
    else:
        target = 224.0
        if lum >= target:
            a = 0.0
        else:
            a = (target - lum) / max(255.0 - lum, 1.0)
        a = min(0.62, a)
    return max(floor_a, int(round(a * 255)))


def paint_veil(p: QPainter, w: int, h: int, dark: bool, lum: float = 128.0):
    """统一的全页遮罩：白天薄白渐变，夜间薄黑；夜间遇到亮壁纸会自动压深"""
    rect = QRectF(0, 0, w, h)
    if dark:
        extra = max(0.0, min(1.0, (lum - 60.0) / 120.0)) * 66.0
        p.fillRect(rect, QColor(8, 12, 22, int(122 + extra)))
        # 四周很轻的暗角，让视线自然落到中间，同时不形成硬边框
        vg = QRadialGradient(QPointF(w * 0.5, h * 0.46), max(w, h) * 0.78)
        vg.setColorAt(0.0, QColor(0, 0, 0, 0))
        vg.setColorAt(0.68, QColor(0, 0, 0, 0))
        vg.setColorAt(1.0, QColor(0, 0, 0, 46))
        p.fillRect(rect, vg)
        # 底部轻微压暗，给按钮区一个落脚点
        bg = QLinearGradient(0, h * 0.72, 0, h)
        bg.setColorAt(0.0, QColor(3, 6, 14, 0))
        bg.setColorAt(1.0, QColor(3, 6, 14, 44))
        p.fillRect(rect, bg)
    else:
        # 白天几乎不铺白：照片的通透感优先，文字靠顶部雾带 + 玻璃片立住。
        # 以前这里三段 26/18/14 全屏叠白，等于把整张照片的对比度压低一档，
        # 白天看着就比夜里"糊"——现在只留 8/5/3 的呼吸感
        g = QLinearGradient(0, 0, 0, h)
        g.setColorAt(0.0, QColor(255, 255, 255, 10))
        g.setColorAt(0.45, QColor(250, 252, 255, 6))
        g.setColorAt(1.0, QColor(216, 230, 248, 4))
        p.fillRect(rect, g)
        # 反过来：白天遇到很暗的壁纸（夜景、深色插画）会自动补白，
        # 不给深色字留一块黑洞——和夜里遇亮壁纸自动压深是同一套逻辑
        lift = max(0.0, min(1.0, (96.0 - lum) / 96.0))
        if lift > 0:
            p.fillRect(rect, QColor(250, 252, 255, int(lift * 78)))
        # 四角极轻的冷色压边，避免整张照片显得平、飘
        vg = QRadialGradient(QPointF(w * 0.5, h * 0.46), max(w, h) * 0.82)
        vg.setColorAt(0.0, QColor(0, 0, 0, 0))
        vg.setColorAt(0.7, QColor(0, 0, 0, 0))
        vg.setColorAt(1.0, QColor(24, 36, 58, 26))
        p.fillRect(rect, vg)


def glyph_icon(kind: str, color: str, size: int = 18) -> QIcon:
    """自绘细线条图标，替代彩色 emoji，保证与文字同一气质。"""
    dpr = 2
    pm = QPixmap(size * dpr, size * dpr)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.scale(dpr, dpr)
    pen = QPen(QColor(color), 1.45)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    if kind == "bookmark":
        # 书签，表示“错词本”
        path = QPainterPath()
        path.moveTo(5.2, 3.2)
        path.lineTo(14.0, 3.2)
        path.lineTo(14.0, 16.2)
        path.lineTo(9.6, 12.6)
        path.lineTo(5.2, 16.2)
        path.closeSubpath()
        p.drawPath(path)
    elif kind == "layers":
        # 三层叠放，表示“全库”
        top = QPainterPath()
        top.moveTo(9, 2.8)
        top.lineTo(16, 6.5)
        top.lineTo(9, 10.2)
        top.lineTo(2, 6.5)
        top.closeSubpath()
        p.drawPath(top)
        p.drawLine(QPointF(2, 10.3), QPointF(9, 14.0))
        p.drawLine(QPointF(9, 14.0), QPointF(16, 10.3))
        p.drawLine(QPointF(2, 13.8), QPointF(9, 17.5))
        p.drawLine(QPointF(9, 17.5), QPointF(16, 13.8))
    elif kind == "books":
        # 三本并排的书，表示“全库”
        p.drawRoundedRect(QRectF(2.6, 4.4, 3.4, 11.8), 0.9, 0.9)
        p.drawRoundedRect(QRectF(7.3, 3.2, 3.4, 13.0), 0.9, 0.9)
        p.drawRoundedRect(QRectF(12.0, 4.4, 3.4, 11.8), 0.9, 0.9)
    elif kind == "swap":
        # 上下两个错开的箭头，表示“形近词”
        p.drawLine(QPointF(3.4, 6.0), QPointF(14.6, 6.0))
        p.drawLine(QPointF(12.0, 3.4), QPointF(14.6, 6.0))
        p.drawLine(QPointF(14.6, 6.0), QPointF(12.0, 8.6))
        p.drawLine(QPointF(3.4, 12.0), QPointF(14.6, 12.0))
        p.drawLine(QPointF(6.0, 9.4), QPointF(3.4, 12.0))
        p.drawLine(QPointF(3.4, 12.0), QPointF(6.0, 14.6))
    else:
        # 放大镜，表示“查词”
        p.drawEllipse(QPointF(7.9, 8.0), 4.4, 4.4)
        p.drawLine(QPointF(11.2, 11.4), QPointF(15.6, 15.6))
    p.end()
    return QIcon(pm)


def blur_pixmap(pm: QPixmap, factor: int = 3) -> QPixmap:
    """轻微柔化壁纸：细节保留、噪点抹平，白天看得清是什么图"""
    if pm.isNull():
        return pm
    img = pm.toImage()
    w, h = img.width(), img.height()
    if w < 8 or h < 8:
        return pm
    small = img.scaled(max(4, w // factor), max(4, h // factor),
                       Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    big = small.scaled(w, h, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    return QPixmap.fromImage(big)


def _log_paint_error(where: str):
    """画背景时出意外写一行日志，方便下次定位（不弹窗、不打扰）"""
    try:
        log.warning("绘制异常 @%s\n%s", where, traceback.format_exc())
    except Exception as _e:
        log.debug("忽略异常 L646: %s", _e)


def fit_pixmap(pm: QPixmap, w: int, h: int, dpr: float = 1.0) -> QPixmap:
    """把 4K 壁纸一次性重采样成"窗口物理像素"大小并缓存。
    以前每帧用 drawPixmap(rect, 4K) 现场缩放，走的是快速取样，
    白天浅色底上全是锯齿和雪花噪点，看着就是"糊"。"""
    if pm.isNull() or w < 8 or h < 8:
        return pm
    tw, th = max(8, int(round(w * dpr))), max(8, int(round(h * dpr)))
    out = pm.scaled(tw, th, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    out.setDevicePixelRatio(dpr)
    return out


def paint_page_backdrop(widget, p: QPainter, dark: bool, dim: int = 34):
    """给设置/查词/错词这类信息页画一层柔焦壁纸：
    保留壁纸的色温，但把细节压低，内容仍然是主角。"""
    src = getattr(widget, "_bg_src", None)
    # 任何异常都退到纯色底，页面不会黑掉
    p.fillRect(widget.rect(), QColor(10, 14, 24) if dark else QColor(247, 248, 252))
    if src is None or src.isNull():
        return
    if getattr(widget, "_bg_blur", None) is None:
        # 只做很轻的柔化：照片仍然看得出是什么，字靠自适应底光托住，
        # 不再用大半径模糊把整页糊成一团
        widget._bg_blur = blur_pixmap(src, 4 if dark else 2)
    p.setRenderHint(QPainter.SmoothPixmapTransform, True)
    key = (widget._bg_blur.cacheKey(), widget.width(), widget.height(),
           round(widget.devicePixelRatioF() or 1.0, 2))
    if getattr(widget, "_bg_fit_key", None) != key:
        widget._bg_fit = fit_pixmap(widget._bg_blur, widget.width(), widget.height(),
                                    widget.devicePixelRatioF() or 1.0)
        widget._bg_fit_key = key
    bgfit = getattr(widget, "_bg_fit", None) or widget._bg_blur
    p.drawPixmap(widget.rect(), bgfit)
    if not dark:
        # 和主页同一套：白天不给照片盖白，改成轻叠乘提一点反差
        p.save()
        p.setOpacity(0.12)
        p.setCompositionMode(QPainter.CompositionMode_Multiply)
        p.drawPixmap(widget.rect(), bgfit)
        p.restore()
    paint_veil(p, widget.width(), widget.height(), dark, widget._lum)
    # 白天不再往整页盖白：背景是磨砂质感的彩色，卡片自己够白就够了
    p.fillRect(widget.rect(), QColor(6, 9, 17, dim) if dark else QColor(255, 255, 255, max(0, dim // 3)))
    # 顶部一条柔和渐变，专门托住页面标题和说明文字。
    # 强度不是写死的：先量这张壁纸顶部有多亮，再补到能看清为止
    hh = widget.height() * 0.24
    tg = QLinearGradient(0, 0, 0, hh)
    if dark:
        tg.setColorAt(0.0, QColor(4, 7, 14, 124))
        tg.setColorAt(0.6, QColor(4, 7, 14, 60))
        tg.setColorAt(1.0, QColor(4, 7, 14, 0))
    else:
        top_lum = zone_luminance(src, 0.0, 0.0, 1.0, 0.18, 0.9)
        a0 = guard_alpha(top_lum, False, floor_a=136)
        # 标题、副标题、快捷键提示都在 0.17h 以上，这一段要保持强度，
        # 之后才快速淡出，避免整页泛白
        tg.setColorAt(0.0, QColor(255, 255, 255, a0))
        tg.setColorAt(0.68, QColor(255, 255, 255, int(a0 * 0.86)))
        tg.setColorAt(1.0, QColor(255, 255, 255, 0))
    p.fillRect(QRectF(0, 0, widget.width(), hh), tg)


def text_halo(widget, dark: bool, blur: int = None, alpha: int = None):
    """给浮在壁纸上的文字加一层柔和光晕，保证任何壁纸下都读得清"""
    eff = QGraphicsDropShadowEffect(widget)
    eff.setBlurRadius(blur if blur is not None else (18 if dark else 16))
    eff.setOffset(0, 0)
    a = alpha if alpha is not None else (170 if dark else 190)
    eff.setColor(QColor(0, 0, 0, a) if dark else QColor(255, 255, 255, a))
    widget.setGraphicsEffect(eff)
    return eff


class HintBubble(QLabel):
    """自绘的悬浮小提示。

    系统开着深色模式时，Qt 原生 QToolTip 会顶出一块黑底，
    而字色又跟着应用主题走，白天就成了黑底黑字 —— 干脆自己画一块。
    """

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setTextFormat(Qt.PlainText)
        f = QFont(self.font())
        f.setPointSizeF(9.8)
        f.setWeight(QFont.DemiBold)
        self.setFont(f)
        self.hide()

    def apply_theme(self, dark: bool):
        if dark:
            self.setStyleSheet(
                "background: rgba(28,32,48,248); color:#eef1f8;"
                "border:1px solid rgba(126,140,188,130); border-radius:9px;"
                "padding:6px 11px;")
        else:
            self.setStyleSheet(
                "background: rgba(255,255,255,250); color:#182031;"
                "border:1px solid rgba(152,166,198,160); border-radius:9px;"
                "padding:6px 11px;")

    def pop(self, text: str, anchor: QWidget):
        win = anchor.window()
        if self.parent() is not win:
            self.setParent(win)
        self.apply_theme(bool(getattr(win, "_dark", False)))
        self.setText(text)
        self.adjustSize()
        w, h = self.width(), self.height()
        try:
            top_left = anchor.mapTo(win, QPoint(0, 0))
        except Exception:
            top_left = QPoint(anchor.x(), anchor.y())
        x = top_left.x() + (anchor.width() - w) // 2
        y = top_left.y() + anchor.height() + 7
        if y + h > win.height() - 10:
            y = top_left.y() - h - 7
        x = max(10, min(x, win.width() - w - 10))
        y = max(10, y)
        self.move(x, y)
        self.show()
        self.raise_()


class _HintHub(QObject):
    """全局只用一个气泡，谁被指到就挪过去"""

    def __init__(self):
        super().__init__()
        self.bubble = None

    def attach(self, widget, text: str):
        widget.setProperty("hintText", text)
        widget.setToolTip("")          # 关掉系统 tooltip
        widget.installEventFilter(self)

    def _ensure(self, win):
        if self.bubble is None or self.bubble.parent() is not win:
            if self.bubble is not None:
                self.bubble.hide()
                self.bubble.deleteLater()
            self.bubble = HintBubble(win)
        return self.bubble

    def eventFilter(self, obj, ev):
        t = ev.type()
        if t == QEvent.Enter:
            text = obj.property("hintText")
            if text:
                self._ensure(obj.window()).pop(text, obj)
        elif t in (QEvent.Leave, QEvent.Hide, QEvent.MouseButtonPress,
                   QEvent.WindowDeactivate):
            if self.bubble is not None:
                self.bubble.hide()
        return False


_hint_hub = None


def hint(widget, text: str):
    """给控件挂一条自绘提示，替代会被系统主题染黑的 setToolTip"""
    global _hint_hub
    if _hint_hub is None:
        _hint_hub = _HintHub()
    _hint_hub.attach(widget, text)
    return widget


_audio_err_last = 0.0


def show_toast(widget, text: str, ms: int = 2600):
    """窗口底部浮一条轻提示，到点自动消失（不打断操作的小反馈）"""
    lb = None
    try:
        win = widget.window() if widget is not None else None
        if win is None:
            return None
        dark = bool(getattr(win, "_dark", False))
        bg = "rgba(30,32,52,235)" if dark else "rgba(38,44,62,228)"
        fg = "#f2f4fb" if dark else "#ffffff"
        bd = "rgba(255,255,255,38)" if dark else "rgba(255,255,255,30)"
        lb = QLabel(text, win)
        lb.setStyleSheet(
            f"background:{bg}; color:{fg}; border:1px solid {bd};"
            " border-radius:16px; padding:9px 20px; font-size:14px;"
            " font-weight:600;")
        lb.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        lb.adjustSize()
        x = max(12, (win.width() - lb.width()) // 2)
        y = max(12, win.height() - lb.height() - 100)
        lb.move(x, y)
        lb.show()
        lb.raise_()
        if ms and ms > 0:
            QTimer.singleShot(int(ms), lb.deleteLater)
    except Exception as _e:
        log.debug("show_toast 失败：%s", _e)
        return None
    return lb


def on_audio_error(widget, err, msg=""):
    """播放器报错：写日志 + 给用户一条节流提示（4 秒内不重复弹）"""
    global _audio_err_last
    try:
        log.warning("发音播放失败：err=%s msg=%s", err, msg)
    except Exception as _e:
        log.debug("忽略异常 on_audio_error log: %s", _e)
    now = time.time()
    if now - _audio_err_last < 4.0:
        return
    _audio_err_last = now
    show_toast(widget, "发音播放失败，请检查网络或音频设备")


# ============================================================
# 打卡图
# ============================================================
POSTER_W, POSTER_H = 1080, 1440
GOLD = QColor("#E3C08A")


def checkin_dir() -> str:
    """默认存到用户图片库下的「WordSpell 打卡」文件夹"""
    home = os.path.expanduser("~")
    pics = os.path.join(home, "Pictures")
    base = pics if os.path.isdir(pics) else app_data_dir()
    d = os.path.join(base, "WordSpell 打卡")
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        d = app_data_dir()
    return d


def _poster_font(px, weight=QFont.Normal, spacing=0.0, latin=False):
    f = QFont()
    if latin:
        f.setFamilies(["Bahnschrift", "Segoe UI", "Microsoft YaHei UI"])
    else:
        f.setFamilies([UI_FONT_FAMILY, "Segoe UI"])
    f.setPixelSize(int(px))
    f.setWeight(weight)
    if spacing:
        f.setLetterSpacing(QFont.AbsoluteSpacing, float(spacing))
    f.setHintingPreference(QFont.PreferFullHinting)
    return f


def _p_text(p: QPainter, x, y, text, font, color, width=None,
            align=Qt.AlignLeft | Qt.AlignTop, height=4000):
    """y 一律按文字顶边理解，内部再换算成基线"""
    p.setFont(font)
    p.setPen(QPen(QColor(color)))
    if width is None:
        p.drawText(QPointF(x, y + QFontMetrics(font).ascent()), text)
    else:
        p.drawText(QRectF(x, y, width, height), int(align), text)


def _p_text_sh(p: QPainter, x, y, text, font, color, width=None,
               align=Qt.AlignLeft | Qt.AlignTop, height=4000):
    """小字在花壁纸上容易糊，先垫一层 1px 暗影再画"""
    _p_text(p, x + 1, y + 1, text, font, QColor(0, 0, 0, 118), width, align, height)
    _p_text(p, x, y, text, font, color, width, align, height)


def _wrap_lines(text: str, font: QFont, max_w: float, max_lines: int = 3):
    """按像素宽度逐字折行，中文不需要分词"""
    fm = QFontMetrics(font)
    lines, cur = [], ""
    for ch in text:
        if ch == "\n":
            lines.append(cur)
            cur = ""
            continue
        if cur and fm.horizontalAdvance(cur + ch) > max_w:
            lines.append(cur)
            cur = ch
        else:
            cur += ch
    if cur:
        lines.append(cur)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        last = lines[-1]
        while last and fm.horizontalAdvance(last + "…") > max_w:
            last = last[:-1]
        lines[-1] = last + "…"
    return lines


def _draw_cover(p: QPainter, pm: QPixmap, target: QRectF):
    """等比裁切铺满，不变形"""
    sw, sh = pm.width(), pm.height()
    if sw <= 0 or sh <= 0:
        return
    k = max(target.width() / sw, target.height() / sh)
    w, h = sw * k, sh * k
    src = QRectF(0, 0, sw, sh)
    dst = QRectF(target.center().x() - w / 2, target.center().y() - h / 2, w, h)
    p.drawPixmap(dst, pm, src)


def render_checkin_poster(bg: QPixmap, info: dict) -> QPixmap:
    """生成 1080×1440 打卡海报：壁纸打底、金色细节、数据为主角"""
    W, H = POSTER_W, POSTER_H
    pm = QPixmap(W, H)
    pm.fill(QColor("#0b0f18"))
    p = QPainter(pm)
    p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing |
                     QPainter.SmoothPixmapTransform)
    full = QRectF(0, 0, W, H)

    if bg is not None and not bg.isNull():
        _draw_cover(p, bg, full)
        g = QLinearGradient(0, 0, 0, H)
        g.setColorAt(0.0, QColor(7, 10, 18, 160))
        g.setColorAt(0.40, QColor(7, 10, 18, 118))
        g.setColorAt(0.62, QColor(7, 10, 18, 156))
        g.setColorAt(0.82, QColor(7, 10, 18, 196))
        g.setColorAt(1.0, QColor(7, 10, 18, 228))
        p.fillRect(full, g)
        vig = QRadialGradient(W * 0.5, H * 0.34, W * 0.92)
        vig.setColorAt(0.0, QColor(0, 0, 0, 0))
        vig.setColorAt(1.0, QColor(0, 0, 0, 130))
        p.fillRect(full, vig)
    else:
        # 没拿到壁纸时别留一片死黑，做一层深蓝到墨黑的渐变
        base = QLinearGradient(0, 0, W * 0.4, H)
        base.setColorAt(0.0, QColor("#141d2e"))
        base.setColorAt(0.55, QColor("#0d1420"))
        base.setColorAt(1.0, QColor("#070a11"))
        p.fillRect(full, base)
        glow = QRadialGradient(W - 170, 300, 520)
        glow.setColorAt(0.0, QColor(227, 192, 138, 46))
        glow.setColorAt(1.0, QColor(227, 192, 138, 0))
        p.fillRect(full, glow)

    M = 92  # 左右留白
    span = W - M * 2

    # 顶部：品牌与日期
    _p_text_sh(p, M, 84, "W O R D S P E L L",
               _poster_font(24, QFont.DemiBold, 2.0, latin=True),
               QColor(255, 255, 255, 208))
    _p_text_sh(p, M, 84, info.get("date_line", ""),
               _poster_font(24, QFont.Normal, 0.6, latin=True),
               QColor(255, 255, 255, 198), span,
               Qt.AlignRight | Qt.AlignTop)

    # 细金线：全宽发丝 + 左侧一段实金
    p.setPen(QPen(QColor(255, 255, 255, 46), 1))
    p.drawLine(QPointF(M, 150), QPointF(W - M, 150))
    p.setPen(Qt.NoPen)
    p.setBrush(GOLD)
    p.drawRoundedRect(QRectF(M, 148.5, 76, 3), 1.5, 1.5)

    # 大标题
    _p_text(p, M, 190, "今日已打卡",
            _poster_font(42, QFont.DemiBold, 3.0),
            QColor(255, 255, 255, 218))

    # 今日词数：大数字 + 单位
    total_today = int(info.get("new", 0)) + int(info.get("review", 0))
    num_font = _poster_font(196, QFont.DemiBold, -2.0, latin=True)
    num_txt = f"{total_today}"
    num_y = 288
    _p_text(p, M - 6, num_y, num_txt, num_font, QColor(255, 255, 255, 246))
    fm = QFontMetrics(num_font)
    num_base = num_y + fm.ascent()
    nx = M - 6 + fm.horizontalAdvance(num_txt) + 26
    unit_font = _poster_font(40, QFont.Normal, 2.0)
    _p_text(p, nx, num_base - QFontMetrics(unit_font).ascent(), "词",
            unit_font, QColor(255, 255, 255, 186))

    # 新学 / 复习
    sub = f"新学 {int(info.get('new', 0))}  ·  复习 {int(info.get('review', 0))}"
    _p_text_sh(p, M, 490, sub, _poster_font(30, QFont.Normal, 0.8),
               QColor(255, 255, 255, 214))

    # 右上角：连续打卡圆环
    streak = int(info.get("streak", 0))
    cx, cy, r = W - M - 78, 300, 78
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(QColor(227, 192, 138, 104), 2))
    p.drawEllipse(QPointF(cx, cy), r, r)
    p.setPen(QPen(QColor(227, 192, 138, 44), 8))
    p.drawEllipse(QPointF(cx, cy), r - 12, r - 12)
    _p_text(p, cx - r, cy - 58, f"{streak}",
            _poster_font(62, QFont.DemiBold, 0, latin=True),
            GOLD, r * 2, Qt.AlignHCenter | Qt.AlignVCenter, height=96)
    _p_text(p, cx - r, cy + 36, "天", _poster_font(22, QFont.Normal, 1.0),
            QColor(227, 192, 138, 210), r * 2, Qt.AlignHCenter | Qt.AlignTop,
            height=40)
    _p_text(p, cx - r - 30, cy + r + 16, "连 续 打 卡",
            _poster_font(21, QFont.Normal, 3.0),
            QColor(227, 192, 138, 235), r * 2 + 60,
            Qt.AlignHCenter | Qt.AlignTop, height=36)

    # 两个指标
    correct, wrong = int(info.get("correct", 0)), int(info.get("wrong", 0))
    tried = correct + wrong
    rate = f"{round(correct / tried * 100)}%" if tried else "—"
    learned, bank_total = int(info.get("learned", 0)), int(info.get("total", 0))
    pairs = [("正确率", rate), ("累计学会", f"{learned:,} 词")]
    for i, (label, value) in enumerate(pairs):
        x = M + i * 340
        _p_text_sh(p, x, 584, label, _poster_font(22, QFont.Normal, 3.0),
                   QColor(255, 255, 255, 190))
        _p_text(p, x, 618, value, _poster_font(50, QFont.DemiBold, 0, latin=True),
                QColor(255, 255, 255, 236))

    p.setPen(QPen(QColor(255, 255, 255, 52), 1))
    p.drawLine(QPointF(M, 754), QPointF(W - M, 754))

    # 金句：按行数自适应的一块淡玻璃托底，长句短句都不会被花壁纸吃掉
    quote = (info.get("quote") or "").strip()
    body, source = quote, ""
    if "——" in quote:
        body, source = quote.split("——", 1)
        body, source = body.strip(), source.strip()
    if body:
        # 句子短就把字放大，句子长就收小，保证三种长度都撑得起来
        qpx, lines = 35, None
        for px, allow in ((48, 1), (43, 2), (35, 3)):
            f = _poster_font(px, QFont.Normal, 1.0)
            ls = _wrap_lines(body, f, span - 14, 3)
            if len(ls) <= allow:
                qpx, lines = px, ls
                break
        qf = _poster_font(qpx, QFont.Normal, 1.0)
        lh = int(qpx * 1.78)
        body_h = (len(lines) - 1) * lh + int(qpx * 1.1)
        panel_h = 34 + body_h + ((20 + 30) if source else 0) + 30
        panel_top = 796
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(8, 11, 18, 86))
        p.drawRoundedRect(QRectF(M - 26, panel_top, span + 52, panel_h), 24, 24)
        y = panel_top + 34
        for ln in lines:
            # 先压一层暗影，亮壁纸下也不糊
            _p_text(p, M + 1, y + 1, ln, qf, QColor(0, 0, 0, 96))
            _p_text(p, M, y, ln, qf, QColor(255, 255, 255, 222))
            y += lh
        if source:
            _p_text(p, M, y + 20, "—— " + source,
                    _poster_font(25, QFont.Normal, 0.6),
                    QColor(255, 255, 255, 152), span,
                    Qt.AlignRight | Qt.AlignTop)

    # 底部：总进度
    learned_txt = f"已掌握 {learned:,} / {bank_total:,}" if bank_total else f"已掌握 {learned:,} 词"
    _p_text_sh(p, M, 1156, learned_txt,
               _poster_font(24, QFont.Normal, 0.8, latin=True),
               QColor(255, 255, 255, 206))
    track = QRectF(M, 1200, span, 4)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(255, 255, 255, 56))
    p.drawRoundedRect(track, 2, 2)
    ratio = (learned / bank_total) if bank_total else 0.0
    ratio = max(0.0, min(1.0, ratio))
    if ratio > 0:
        p.setBrush(GOLD)
        p.drawRoundedRect(QRectF(M, 1200, max(4.0, span * ratio), 4), 2, 2)

    # 页脚
    p.setPen(QPen(QColor(255, 255, 255, 40), 1))
    p.drawLine(QPointF(M, 1300), QPointF(W - M, 1300))
    _p_text_sh(p, M, 1322, "WordSpell · 拼写记单词",
               _poster_font(23, QFont.Normal, 1.2),
               QColor(255, 255, 255, 186))
    _p_text_sh(p, M, 1322, "每天一点点，积累就是复利",
               _poster_font(23, QFont.Normal, 1.2),
               QColor(255, 255, 255, 168), span,
               Qt.AlignRight | Qt.AlignTop)

    p.end()
    return pm


class SlimProgress(QProgressBar):
    """顶部的细进度线：深色玻璃轨道 + 蓝紫渐变已填充段，不用系统默认槽。"""

    def __init__(self, parent=None, dark=True):
        super().__init__(parent)
        self._dark = bool(dark)
        self.setTextVisible(False)
        self.setFixedHeight(6)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setStyleSheet("background:transparent; border:none;")

    def set_dark(self, dark: bool):
        self._dark = bool(dark)
        self.update()

    def setValue(self, value):
        super().setValue(value)
        self.update()

    def setMaximum(self, value):
        super().setMaximum(value)
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        full = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        h = full.height()
        radius = h / 2

        if self._dark:
            track = QColor(6, 10, 20, 176)
            edge = QColor(255, 255, 255, 74)
            glow = QColor(116, 155, 255, 70)
            hi = QColor(255, 255, 255, 150)
        else:
            track = QColor(255, 255, 255, 224)
            edge = QColor(70, 92, 130, 58)
            glow = QColor(79, 124, 255, 52)
            hi = QColor(255, 255, 255, 170)

        p.setPen(Qt.NoPen)
        p.setBrush(track)
        p.drawRoundedRect(full, radius, radius)
        p.setPen(QPen(edge, 1))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(full, radius, radius)

        top = max(1, self.maximum())
        value = max(0, min(self.value(), top))
        if value <= 0:
            return

        width = max(h, full.width() * value / top)
        width = min(width, full.width())
        fill = QRectF(full.left(), full.top(), width, full.height())

        # 填充段外圈一层很淡的光，深色壁纸上也能看出来
        p.setPen(Qt.NoPen)
        p.setBrush(glow)
        p.drawRoundedRect(fill.adjusted(-2.0, -2.0, 2.0, 2.0),
                          radius + 2, radius + 2)

        grad = QLinearGradient(fill.left(), 0, fill.right(), 0)
        if self._dark:
            grad.setColorAt(0.0, QColor("#7898ff"))
            grad.setColorAt(1.0, QColor("#c7d6ff"))
        else:
            grad.setColorAt(0.0, QColor("#3f6cf0"))
            grad.setColorAt(1.0, QColor("#7ea6ff"))
        p.setBrush(QBrush(grad))
        p.drawRoundedRect(fill, radius, radius)

        # 线尾一颗很小的亮点，像界面里的呼吸点
        if width >= h:
            p.setBrush(hi)
            p.drawEllipse(QPointF(fill.right() - radius * 0.62,
                                  fill.center().y()),
                          radius * 0.32, radius * 0.32)


# ============================================================
# 页面底部那条音阶（发音跟着真实音频走，敲字是一记低频脉冲）
# ============================================================
_EQ_BANDS = (110, 180, 300, 480, 760, 1200, 1900, 3000)
_EQ_VOICE = (0.30, 0.55, 0.80, 1.00, 0.94, 0.62, 0.36, 0.18)
_EQ_KEY = (1.00, 0.88, 0.60, 0.36, 0.20, 0.10, 0.05, 0.02)


def _eq_voice_level(ms: float) -> float:
    """没有解码包络时的兜底：按音节节奏给一个像说话的起伏"""
    t = ms / 1000.0
    pulse = 0.5 + 0.5 * math.sin(t * 11.0 + math.sin(t * 3.1) * 1.4)
    swell = 0.55 + 0.45 * math.sin(t * 2.2)
    fade = 1.0
    if t < 0.06:
        fade = t / 0.06
    return max(0.0, min(1.0, pulse * swell * fade * 0.9))


def _goertzel(samples, start: int, win: int, freq: float, sr: int) -> float:
    """单频能量：用来把 8 个频段的响度抽出来"""
    w = 2.0 * math.pi * freq / sr
    c = 2.0 * math.cos(w)
    s1 = s2 = 0.0
    for i in range(start, start + win):
        s0 = samples[i] + c * s1 - s2
        s2, s1 = s1, s0
    power = s1 * s1 + s2 * s2 - c * s1 * s2
    return math.sqrt(max(0.0, power)) / win


def decode_audio_track(path: str, hop_ms: int = 30):
    """mp3 → 8 频段响度包络，每 hop_ms 一帧；解不出来返回 None"""
    try:
        from PySide6.QtMultimedia import QAudioDecoder, QAudioFormat
        from PySide6.QtCore import QEventLoop
        fmt = QAudioFormat()
        fmt.setSampleRate(22050)
        fmt.setChannelCount(1)
        fmt.setSampleFormat(QAudioFormat.Int16)
        dec = QAudioDecoder()
        dec.setAudioFormat(fmt)
        dec.setSource(QUrl.fromLocalFile(path))
        chunks = []
        loop = QEventLoop()
        dec.bufferReady.connect(lambda: chunks.append(bytes(dec.read().data())))
        dec.finished.connect(loop.quit)
        dec.error.connect(lambda *_: loop.quit())
        dec.start()
        QTimer.singleShot(9000, loop.quit)
        loop.exec()
        dec.stop()
    except Exception:
        return None
    raw = b"".join(chunks)
    if len(raw) < 4000:
        return None
    n = len(raw) // 2
    samples = struct.unpack("<%dh" % n, raw[:n * 2])
    sr = 22050
    win = max(256, int(sr * hop_ms / 1000.0))
    frames = []
    i = 0
    while i + win <= n:
        band = [_goertzel(samples, i, win, f, sr) for f in _EQ_BANDS]
        frames.append(band)
        i += win
    if not frames:
        return None
    # 每个频段各自归一，再乘这一帧的整体响度：安静的音节不至于全平，
    # 各频段的形状又能露出来（否则语音的低频滚降会把高中频压成一条线）
    n_bands = len(_EQ_BANDS)
    band_max = [max(1e-9, max(fr[j] for fr in frames)) for j in range(n_bands)]
    loud = [math.sqrt(sum(v * v for v in fr)) for fr in frames]
    loud_max = max(1e-9, max(loud))
    track = []
    for i, fr in enumerate(frames):
        rel = (loud[i] / loud_max) ** 0.55
        track.append([min(1.0, (fr[j] / band_max[j]) * rel) for j in range(n_bands)])
    return track


class EqualizerBar(QWidget):
    """页面最下面一条音阶：空闲时轻微呼吸，发音时按真实频谱起伏，
    敲字时是一记低频脉冲。只负责画，不接鼠标事件。"""

    def __init__(self, parent=None, height: int = 64):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setFixedHeight(int(height))
        self._dark = True
        self._level = [0.02] * 8
        self._track = None
        self._dur_ms = 0.0
        self._t0 = 0.0
        self._playing = False
        self._idle = 0.0
        self._pulse = 0.0
        self._last = time.monotonic()
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    # ---------- 外部接口 ----------
    def set_theme(self, dark: bool):
        self._dark = bool(dark)
        self.update()

    def pulse_key(self):
        """敲一个字母：低频这一下，跟着 tick 音效一起出"""
        self._pulse = 0.95
        # 不等逐帧缓动，先把这一帧抬到位，手感才跟得上手指
        for i in range(8):
            v = 0.95 * _EQ_KEY[i]
            if self._level[i] < v:
                self._level[i] = v
        self.update()

    def play_track(self, track=None, duration_ms: float = 0):
        self._track = track
        self._dur_ms = float(duration_ms) or (len(track) * 30.0 if track else 0.0)
        self._t0 = time.monotonic()
        self._playing = True

    def stop(self):
        self._playing = False
        self._track = None

    # ---------- 逐帧 ----------
    def _tick(self):
        now = time.monotonic()
        dt = min(0.08, max(0.008, now - self._last))
        self._last = now
        self._idle += dt
        tgt = [0.0] * 8
        if self._playing:
            el = (now - self._t0) * 1000.0
            if self._dur_ms and el > self._dur_ms + 320:
                self._playing = False
                self._track = None
            elif self._track:
                i = int(el / 30.0)
                i = max(0, min(len(self._track) - 1, i))
                tgt = [min(1.0, v * 1.65) for v in self._track[i]]
            else:
                v = _eq_voice_level(el)
                tgt = [v * p for p in _EQ_VOICE]
        if self._pulse > 0.012:
            tgt = [max(tgt[i], self._pulse * _EQ_KEY[i]) for i in range(8)]
            self._pulse *= math.exp(-dt / 0.095)
        else:
            self._pulse = 0.0
        for i in range(8):
            breath = 0.026 + 0.020 * (0.5 + 0.5 * math.sin(self._idle * 0.55 + i * 0.6))
            if tgt[i] < breath:
                tgt[i] = breath
            cur = self._level[i]
            k = 0.95 if tgt[i] > cur else 0.16
            self._level[i] = cur + (tgt[i] - cur) * k
        self.update()

    # ---------- 绘制 ----------
    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        w, h = self.width(), self.height()
        if w < 40:
            p.end()
            return
        pad_x = 22.0
        gap = 3.4
        avail = w - pad_x * 2
        n = max(48, min(220, int(avail / 9.0)))
        bw = max(2.4, (avail - gap * (n - 1)) / n)
        base_y = h - 7.0
        top_y = 4.0
        span = base_y - top_y
        if self._dark:
            c_lo = QColor(120, 150, 255, 168)
            c_hi = QColor(196, 212, 255, 240)
            cap_c = QColor(236, 243, 255, 250)
            line_c = QColor(255, 255, 255, 34)
            glow_c = QColor(120, 150, 255, 24)
        else:
            c_lo = QColor(30, 72, 198, 190)
            c_hi = QColor(72, 118, 244, 232)
            cap_c = QColor(120, 160, 255, 240)
            line_c = QColor(30, 55, 110, 38)
            glow_c = QColor(60, 100, 220, 20)
        # 基线：两端渐隐，不画成一根硬线
        line_grad = QLinearGradient(pad_x - 10, 0, w - pad_x + 10, 0)
        line_grad.setColorAt(0.0, QColor(line_c.red(), line_c.green(), line_c.blue(), 0))
        line_grad.setColorAt(0.12, line_c)
        line_grad.setColorAt(0.88, line_c)
        line_grad.setColorAt(1.0, QColor(line_c.red(), line_c.green(), line_c.blue(), 0))
        p.setPen(Qt.NoPen)
        p.fillRect(QRectF(pad_x - 10, base_y, w - pad_x * 2 + 20, 1.1), line_grad)
        for i in range(n):
            u = i / max(1, n - 1)
            xr = u * 7.0
            j = min(6, int(xr))
            f = xr - j
            v = self._level[j] * (1 - f) + self._level[j + 1] * f
            # 同一条频段上给每根柱子一点独立起伏，免得 8 段铺出来是一条条平台
            jitter = 0.86 + 0.30 * (0.5 + 0.5 * math.sin(self._idle * 2.1 + i * 0.92))
            v = min(1.0, v * jitter)
            shape = 0.76 + 0.30 * math.sin(math.pi * u)
            # 空闲时是一条缓慢流动的呼吸线，有声音才被推起来
            breath = (0.5 + 0.5 * math.sin(self._idle * 0.9 - u * 3.4)) * 4.6
            idle_mix = max(0.0, 1.0 - v * 5.0)
            hh = max(4.0, 4.0 + v * span * shape + breath * idle_mix)
            hh = min(hh, span)
            x = pad_x + i * (bw + gap)
            bar = QRectF(x, base_y - hh, bw, hh)
            r = min(1.4, bw / 2)
            p.setBrush(glow_c)
            p.drawRoundedRect(bar.adjusted(-1.2, -0.5, 1.2, 0.5), r, r)
            grad = QLinearGradient(0, base_y - hh, 0, base_y)
            grad.setColorAt(0.0, c_hi)
            grad.setColorAt(0.55, c_lo)
            grad.setColorAt(1.0, QColor(c_lo.red(), c_lo.green(), c_lo.blue(),
                                        int(c_lo.alpha() * 0.80)))
            p.setBrush(grad)
            p.drawRoundedRect(bar, r, r)
            # 顶部一小道亮头，像 LED 峰值
            if hh > 7:
                p.setBrush(cap_c)
                p.drawRoundedRect(QRectF(x, base_y - hh, bw, 1.7), r, r)
        p.end()


# ---------- 发音包络：下到本地 → 解码成频段轨迹 → 缓存 ----------
_AUDIO_ENV = {}            # key -> (local_path, track)
_AUDIO_ENV_JOBS = set()
_ENV_BRIDGE = None


class _EnvBridge(QObject):
    downloaded = Signal(str, str)


def _env_bridge() -> "_EnvBridge":
    global _ENV_BRIDGE
    if _ENV_BRIDGE is None:
        _ENV_BRIDGE = _EnvBridge()
        _ENV_BRIDGE.downloaded.connect(_on_env_downloaded)
    return _ENV_BRIDGE


def _on_env_downloaded(key: str, path: str):
    try:
        track = decode_audio_track(path)
    except Exception:
        track = None
    if track:
        _AUDIO_ENV[key] = (path, track)
    _AUDIO_ENV_JOBS.discard(key)


def audio_env_key(word: str, accent: str) -> str:
    return f"{word.lower()}_{accent or 'us'}"


def prepare_audio_env(word: str, accent: str):
    """后台把发音缓存到本地并解出频谱轨迹，供下一次播放用"""
    key = audio_env_key(word, accent)
    if key in _AUDIO_ENV or key in _AUDIO_ENV_JOBS:
        return
    _AUDIO_ENV_JOBS.add(key)

    def work():
        try:
            p = fetch_audio_to(word, accent)
        except Exception:
            p = ""
        if p:
            _env_bridge().downloaded.emit(key, p)
        else:
            _AUDIO_ENV_JOBS.discard(key)

    run_async(work)


def audio_source_and_track(word: str, accent: str):
    """有本地缓存就播本地（更稳、可离线），并带回频谱轨迹"""
    key = audio_env_key(word, accent)
    entry = _AUDIO_ENV.get(key)
    if entry:
        return entry[0], entry[1]
    local = fetch_audio_to(word, accent)
    return local or "", None


def light_stylesheet() -> str:
    return """
    #homePage, #sessionPage, #settingsPage, #wrongWordsPage, #lookupPage,
    #donePage, #browsePage, #sweepPage { background: transparent; }
    QWidget { background-color:#f7f8fc; color:#223; font-family:"Microsoft YaHei UI"; }
    QLabel { color:#223; background:transparent; }
    #homePage QLabel { background:transparent; }
    QCheckBox { color:#223; background:transparent; }
    QComboBox { background:white; color:#223; border:1px solid #ccd; padding:4px 8px; min-width:80px; }
    QComboBox::drop-down { border:none; width:20px; }
    QLineEdit { background:white; color:#223; border:2px solid #ccd; border-radius:10px; padding:0 12px; }
    QListWidget { background:white; color:#223; border:1px solid #dde; border-radius:10px; padding:6px; }
    QListWidget::item { padding:6px; border-bottom:1px solid #eef; }
    QPushButton { background:white; color:#445; border:1px solid #ccd; border-radius:18px; padding:6px 16px; }
    QPushButton:hover { background:#f0f2f5; }
    QPushButton:focus { border:2px solid #d6b37a; }
    QComboBox:focus, QListWidget:focus, QLineEdit:focus { border-color:#d6b37a; }
    QProgressBar { background:#e8eaf0; border:none; border-radius:6px; text-align:center; color:#667; }
    QProgressBar::chunk { background:#4f7cff; border-radius:6px; }
    QMenu { background:white; color:#223; border:1px solid #ccd; }
    QMenu::item:selected { background:#e8eeff; }
    QToolTip { background-color:#ffffff; color:#1b2130; border:1px solid #d5dcea;
               border-radius:8px; padding:6px 10px; font-size:13px; }
    """


def dark_stylesheet() -> str:
    return """
    #homePage, #sessionPage, #settingsPage, #wrongWordsPage, #lookupPage,
    #donePage, #browsePage, #sweepPage { background: transparent; }
    QWidget { background-color:#1a1a2e; color:#ffffff; font-family:"Microsoft YaHei UI"; }
    QLabel { color:#ffffff; background:transparent; }
    #homePage QLabel { background:transparent; }
    QCheckBox { color:#ffffff; background:transparent; }
    QComboBox { background:#2a2a3e; color:#fff; border:1px solid #444; padding:4px 8px; min-width:80px; }
    QComboBox::drop-down { border:none; width:20px; }
    QComboBox QAbstractItemView { background:#2a2a3e; color:#fff; selection-background-color:#4f7cff; }
    QLineEdit { background:#2a2a3e; color:#fff; border:2px solid #444; border-radius:10px; padding:0 12px; }
    QListWidget { background:#2a2a3e; color:#fff; border:1px solid #444; border-radius:10px; padding:6px; }
    QListWidget::item { padding:6px; border-bottom:1px solid #333344; }
    QListWidget::item:selected { background:#4f7cff; color:#fff; }
    QPushButton { background:#2a2a3e; color:#fff; border:1px solid #444; border-radius:18px; padding:6px 16px; }
    QPushButton:hover { background:#3a3a4e; }
    QPushButton:focus { border:2px solid #d6b37a; }
    QComboBox:focus, QListWidget:focus, QLineEdit:focus { border-color:#d6b37a; }
    QProgressBar { background:#2a2a3e; border:none; border-radius:6px; text-align:center; color:#aaa; }
    QProgressBar::chunk { background:#4f7cff; border-radius:6px; }
    QMenu { background:#2a2a3e; color:#fff; border:1px solid #444; }
    QMenu::item:selected { background:#4f7cff; }
    QToolTip { background-color:#1c2030; color:#eef1f8; border:1px solid #3a4160;
               border-radius:8px; padding:6px 10px; font-size:13px; }
    """


def is_system_dark() -> bool:
    """读 Windows 注册表判断系统是否深色模式"""
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")
        val, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
        winreg.CloseKey(key)
        return val == 0
    except Exception:
        return False


def apply_window_chrome(hwnd, dark: bool):
    """让 Windows 原生标题栏跟着应用主题走：
    白天是纸白条 + 深墨字，夜里是墨蓝条 + 白字，不再固定跟系统。"""
    if os.name != "nt" or not hwnd:
        return
    try:
        import ctypes
        from ctypes import wintypes
        dwm = ctypes.windll.dwmapi
        h = wintypes.HWND(int(hwnd))
        flag = ctypes.c_int(1 if dark else 0)
        # 20：Win10 1809+ 的深色标题栏；19 兼容更老的预览版
        for attr in (20, 19):
            if dwm.DwmSetWindowAttribute(h, attr, ctypes.byref(flag),
                                         ctypes.sizeof(flag)) == 0:
                break
        # Win11：显式给标题栏底色、文字色、描边色，让它和页面底色连成一片
        if dark:
            cap, txt, border = 0x00261715, 0x00FFFFFF, 0x003D2B26
        else:
            cap, txt, border = 0x00FCF6F3, 0x0030211B, 0x00F3EAE6
        for attr, rgb in ((35, cap), (36, txt), (34, border)):
            c = ctypes.c_int(rgb)
            dwm.DwmSetWindowAttribute(h, attr, ctypes.byref(c), ctypes.sizeof(c))
    except Exception as _e:
        log.debug("忽略异常 L1555 <%s>: %s", "dwm.DwmSetWindowAttribute(h, attr, ctypes.byref(c), ctypes.sizeof(c))", _e)


# ============================================================
# 无边框主窗口：Win32 消息 + 自绘标题栏
# ============================================================
_IS_WIN = (os.name == "nt")
_WM_NCCALCSIZE = 0x0083
_WM_NCHITTEST = 0x0084
_WM_GETMINMAXINFO = 0x0024
_WM_NCLBUTTONDOWN = 0x00A1
_HTCAPTION = 2
_HTCLIENT = 1

if _IS_WIN:
    from ctypes import wintypes as _wt

    class _NCCALCSIZE_PARAMS(ctypes.Structure):
        _fields_ = [("rgrc", _wt.RECT * 3), ("lppos", ctypes.c_void_p)]

    class _MINMAXINFO(ctypes.Structure):
        _fields_ = [("ptReserved", _wt.POINT), ("ptMaxSize", _wt.POINT),
                    ("ptMaxPosition", _wt.POINT), ("ptMinTrackSize", _wt.POINT),
                    ("ptMaxTrackSize", _wt.POINT)]

    class _MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", _wt.DWORD), ("rcMonitor", _wt.RECT),
                    ("rcWork", _wt.RECT), ("dwFlags", _wt.DWORD)]


def _init_user32():
    if not _IS_WIN:
        return None
    try:
        u = ctypes.windll.user32
        u.MonitorFromWindow.argtypes = [_wt.HWND, _wt.DWORD]
        u.MonitorFromWindow.restype = ctypes.c_void_p
        u.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        u.GetMonitorInfoW.restype = _wt.BOOL
        u.GetWindowRect.argtypes = [_wt.HWND, ctypes.c_void_p]
        u.GetWindowRect.restype = _wt.BOOL
        u.IsZoomed.argtypes = [_wt.HWND]
        u.IsZoomed.restype = _wt.BOOL
        u.ReleaseCapture.argtypes = []
        u.ReleaseCapture.restype = _wt.BOOL
        u.SendMessageW.argtypes = [_wt.HWND, _wt.UINT, _wt.WPARAM, _wt.LPARAM]
        u.SendMessageW.restype = _wt.LPARAM
        u.SetWindowPos.argtypes = [_wt.HWND, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, ctypes.c_int, ctypes.c_uint]
        u.SetWindowPos.restype = _wt.BOOL
        return u
    except Exception:
        return None


_USER32 = _init_user32()


def _win32_dpi(hwnd):
    """窗口当前 DPI（96 = 100%）；取不到时退回 96。"""
    try:
        dpi = int(_USER32.GetDpiForWindow(int(hwnd)))
        if dpi >= 48:
            return dpi
    except Exception:
        pass
    return 96


def _monitor_info(hwnd):
    if _USER32 is None:
        return None
    try:
        mon = _USER32.MonitorFromWindow(int(hwnd), 2)  # MONITOR_DEFAULTTONEAREST
        info = _MONITORINFO()
        info.cbSize = ctypes.sizeof(_MONITORINFO)
        if _USER32.GetMonitorInfoW(mon, ctypes.byref(info)):
            return info
    except Exception:
        pass
    return None


class TitleBar(QWidget):
    """无边框主窗口的自绘标题栏：左侧图标 + 应用名，右侧最小化 / 最大化 / 关闭。

    原生标题栏在 MainWindow.nativeEvent 的 WM_NCCALCSIZE 里去掉，这里只是浮在
    页面最上沿的透明条，壁纸能从下面直接透上来。拖动、贴边分屏、双击还原都交给
    系统原生拖动循环（WM_NCLBUTTONDOWN + HTCAPTION），三个按钮自己处理。
    """
    BTN_W = 46

    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self._dark = True
        self._hover = -1
        self._press = -1
        self._last_t = 0.0
        self._last_p = QPoint()
        self._toggle_t = 0.0
        self._icon_pm = None
        self._icon_key = None
        self.setMouseTracking(True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setAutoFillBackground(False)
        self.setFixedHeight(TITLEBAR_H)

    def set_dark(self, dark):
        dark = bool(dark)
        if dark != self._dark:
            self._dark = dark
            self.update()

    def _is_max(self):
        try:
            if _USER32 is not None:
                return bool(_USER32.IsZoomed(int(self.win.winId())))
        except Exception:
            pass
        return self.win.isMaximized()

    def _toggle_max(self):
        now = time.monotonic()
        if now - self._toggle_t < 0.25:
            return
        self._toggle_t = now
        if self._is_max():
            self.win.showNormal()
        else:
            self.win.showMaximized()
        self.update()

    def _btn_rect(self, i):
        return QRect(self.width() - self.BTN_W * (3 - i), 0, self.BTN_W, TITLEBAR_H)

    def _hit(self, pos):
        if pos.y() < 0 or pos.y() >= TITLEBAR_H:
            return -1
        for i in range(3):
            if self._btn_rect(i).contains(pos):
                return i
        return -1

    def _icon(self):
        try:
            dpr = round(float(self.devicePixelRatioF() or 1.0), 2)
            key = (dpr, 22)
            if self._icon_key == key:
                return self._icon_pm
            src = QPixmap(os.path.join(core.resource_dir(), "assets", "icon.png"))
            if src.isNull():
                self._icon_pm = None
            else:
                side = int(round(22 * dpr))
                pm = src.scaled(side, side, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                pm.setDevicePixelRatio(dpr)
                self._icon_pm = pm
            self._icon_key = key
        except Exception:
            self._icon_pm = None
        return self._icon_pm

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        w, h = self.width(), self.height()
        active = self.win.isActiveWindow()
        fg = QColor("#eef1f8") if self._dark else QColor("#0e1626")
        fg.setAlpha(238 if active else 150)
        glyph = QColor(fg)
        glyph.setAlpha(232 if active else 140)

        # 左侧：图标 + 应用名
        ic = self._icon()
        iz = 22
        ix, iy = 15, (h - iz) // 2
        if ic is not None and not ic.isNull():
            p.drawPixmap(QRectF(ix, iy, iz, iz), ic, QRectF(ic.rect()))
        else:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#4f7cff"))
            p.drawRoundedRect(QRectF(ix, iy, iz, iz), 5, 5)
            p.setPen(QColor("#ffffff"))
            p.setFont(ui_font(13, QFont.Bold))
            p.drawText(QRectF(ix, iy, iz, iz), Qt.AlignCenter, "W")
        p.setPen(fg)
        p.setFont(ui_font(14, QFont.DemiBold))
        p.drawText(QRectF(ix + iz + 8, 0, max(10, w - 190), h),
                   Qt.AlignVCenter | Qt.AlignLeft, APP_NAME)

        # 右侧：最小化 / 最大化(还原) / 关闭
        for i in range(3):
            r = self._btn_rect(i)
            hot = (self._hover == i or self._press == i)
            if hot:
                if i == 2:
                    bg = QColor("#c50f1f") if self._press == i else QColor("#e81123")
                else:
                    a = 34 if self._press == i else 24
                    bg = QColor(255, 255, 255, a) if self._dark else QColor(13, 25, 46, a)
                p.setPen(Qt.NoPen)
                p.setBrush(bg)
                p.drawRoundedRect(QRectF(r.x() + 2, 3, r.width() - 4, h - 6), 6, 6)
            pen = QPen(QColor("#ffffff") if (i == 2 and hot) else glyph)
            pen.setWidthF(1.15)
            pen.setCapStyle(Qt.RoundCap)
            pen.setJoinStyle(Qt.RoundJoin)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            cx = r.x() + r.width() / 2.0
            cy = h / 2.0
            if i == 0:
                p.drawLine(QPointF(cx - 5, cy), QPointF(cx + 5, cy))
            elif i == 1:
                if self._is_max():
                    # 双叠方框（还原）：后面那个只画上边和右边，不压住前面的框
                    p.drawRect(QRectF(cx - 5.5, cy - 2.5, 7.5, 7.5))
                    p.drawLine(QPointF(cx - 2.5, cy - 2.5), QPointF(cx - 2.5, cy - 5.5))
                    p.drawLine(QPointF(cx - 2.5, cy - 5.5), QPointF(cx + 5.5, cy - 5.5))
                    p.drawLine(QPointF(cx + 5.5, cy - 5.5), QPointF(cx + 5.5, cy + 2.5))
                    p.drawLine(QPointF(cx + 5.5, cy + 2.5), QPointF(cx + 2.5, cy + 2.5))
                else:
                    p.drawRect(QRectF(cx - 4.5, cy - 4.5, 9, 9))
            else:
                p.drawLine(QPointF(cx - 4.5, cy - 4.5), QPointF(cx + 4.5, cy + 4.5))
                p.drawLine(QPointF(cx - 4.5, cy + 4.5), QPointF(cx + 4.5, cy - 4.5))
        p.end()

    def mouseMoveEvent(self, e):
        h = self._hit(e.position().toPoint())
        if h != self._hover:
            self._hover = h
            self.update()
        e.accept()

    def leaveEvent(self, e):
        self._hover = -1
        self.update()
        super().leaveEvent(e)

    def mousePressEvent(self, e):
        pos = e.position().toPoint()
        if e.button() != Qt.LeftButton:
            super().mousePressEvent(e)
            return
        i = self._hit(pos)
        if i >= 0:
            self._press = i
            self._hover = i
            self.update()
            e.accept()
            return
        # 双击最大化/还原：第一次按下就进入系统拖动模态循环，Qt 收不到真正的
        # MouseButtonDblClick，所以这里自己比较两次按下的间隔和位置。
        now = time.monotonic()
        if now - self._last_t < 0.45 and (pos - self._last_p).manhattanLength() <= 6:
            self._last_t = 0.0
            self._toggle_max()
            e.accept()
            return
        self._last_t = now
        self._last_p = QPoint(pos)
        if _USER32 is not None:
            hwnd = int(self.win.winId())
            _USER32.ReleaseCapture()
            _USER32.SendMessageW(hwnd, _WM_NCLBUTTONDOWN, _HTCAPTION, 0)
        e.accept()

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.LeftButton and self._hit(e.position().toPoint()) < 0:
            self._last_t = 0.0
            self._toggle_max()
            e.accept()
            return
        super().mouseDoubleClickEvent(e)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton:
            pos = e.position().toPoint()
            i = self._press
            self._press = -1
            if i >= 0 and self._hit(pos) == i:
                self._hover = i
                self.update()
                if i == 0:
                    self.win.showMinimized()
                elif i == 1:
                    self._toggle_max()
                else:
                    self.win.close()
                e.accept()
                return
            self.update()
        super().mouseReleaseEvent(e)


# ============================================================
# 现代自定义对话框（替代原生 QMessageBox）
# ============================================================
class ModernDialog(QDialog):
    """圆角白色卡片式对话框，自适应大小，中文按钮"""
    def __init__(self, title: str, content_widget: QWidget = None,
                 buttons: list = None, parent=None, floor: bool = False):
        """
        buttons: [("按钮文字", role), ...]  role: "primary" | "normal" | "danger"
        floor: 贴主窗口底部显示，避免挡住拼写页中间的中文释义
        返回值：点了哪个按钮（index），关闭则返回 -1
        """
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self._floor = bool(floor)
        # 不使用逐像素透明窗口：Windows 上会让文字退回灰度抗锯齿，
        # 在高分屏看起来发虚；改为不透明窗口 + DWM 圆角。
        self.setAttribute(Qt.WA_TranslucentBackground, False)
        self.setAttribute(Qt.WA_OpaquePaintEvent, True)
        self._result = -1
        dark = bool(getattr(parent, "_dark", False))
        if dark:
            c = dict(card="#24243a", title="#ffffff", text="#dfe3f2",
                     close="#8f96ad", close_hover="#353550",
                     btn_bg="#2e2e48", btn_bd="#4a4a66", btn_fg="#e7eaf5",
                     btn_hover="#3c3c5c", sub_bd="#5a5a78",
                     del_bg="#e0575b", del_hover="#ff7875")
        else:
            c = dict(card="#ffffff", title="#222233", text="#55606f",
                     close="#6c7489", close_hover="#f0f2f5",
                     btn_bg="#ffffff", btn_bd="#ccd4e0", btn_fg="#556",
                     btn_hover="#f5f6f8", sub_bd="#e2e7ef",
                     del_bg="#ff4d4f", del_hover="#ff7875")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self._card_color = c['card']
        self.setStyleSheet(f"QDialog {{ background:{c['card']}; }}")
        # 纯文案的提示/确认走 QQ·微信 式卡片；带自定义内容的保持原版式
        self._msg_style = content_widget is None

        card = QFrame()
        card.setObjectName("card")
        outer.addWidget(card)

        if self._msg_style:
            # 参照 QQ / 微信的确认框：
            # 居中粗体标题 → 居中灰色说明 → 一条细分隔线 → 底部等宽分栏文字按钮
            if dark:
                q = dict(title="#f5f7fd", text="#9aa3bd", line="#37374f",
                         btn="#b0b9cf", btn_hover="#2e2e48", btn_press="#383854",
                         accent="#82a0ff", accent_hover="#2b3049", accent_press="#383f63",
                         danger="#ff8589", danger_hover="#3b2c2f", danger_press="#483437")
                edge = "#34344e"
            else:
                q = dict(title="#1b2130", text="#7a8496", line="#e9edf4",
                         btn="#4f586a", btn_hover="#f6f8fc", btn_press="#eaeef7",
                         accent="#3565ff", accent_hover="#f2f6ff", accent_press="#e2ebff",
                         danger="#e5484d", danger_hover="#fff5f5", danger_press="#ffe3e3")
                edge = "#e6eaf2"
            card.setStyleSheet(
                f"QFrame#card {{ background:{c['card']};"
                f" border:1px solid {edge}; border-radius:16px; }}"
                "QLabel { background:transparent;"
                " font-family:\"Microsoft YaHei UI\"; }")

            lay = QVBoxLayout(card)
            lay.setContentsMargins(0, 30, 0, 0)
            lay.setSpacing(0)

            body = QVBoxLayout()
            body.setContentsMargins(34, 0, 34, 0)
            body.setSpacing(0)

            title_lbl = QLabel(title)
            title_lbl.setAlignment(Qt.AlignCenter)
            title_lbl.setStyleSheet(
                f"font-size:20px; font-weight:700; color:{q['title']};"
                " letter-spacing:0.5px;")
            body.addWidget(title_lbl)
            body.addSpacing(12)

            msg = QLabel("")
            msg.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
            msg.setWordWrap(True)
            msg.setStyleSheet(f"font-size:15px; color:{q['text']};")
            self._msg = msg
            body.addWidget(msg)
            body.addSpacing(28)
            lay.addLayout(body)

            # 底栏横线通到卡片两侧（和 QQ / 微信一样），按钮等宽平分
            foot = QFrame()
            foot.setObjectName("foot")
            foot.setFixedHeight(56)
            foot.setStyleSheet(
                f"QFrame#foot {{ background:transparent; border:none;"
                f" border-top:1px solid {q['line']}; }}")
            frow = QHBoxLayout(foot)
            frow.setContentsMargins(0, 0, 0, 0)
            frow.setSpacing(0)
            lay.addWidget(foot)

            primary_btn = None
            first_btn = None
            for i, (text, role) in enumerate(buttons or []):
                b = QPushButton(text)
                b.setCursor(Qt.PointingHandCursor)
                b.setFocusPolicy(Qt.StrongFocus)
                b.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
                if role == "primary":
                    fg, hov, prs = q['accent'], q['accent_hover'], q['accent_press']
                    primary_btn = b
                elif role == "danger":
                    fg, hov, prs = q['danger'], q['danger_hover'], q['danger_press']
                    primary_btn = b
                else:
                    fg, hov, prs = q['btn'], q['btn_hover'], q['btn_press']
                b.setStyleSheet(
                    "QPushButton { border:none; background:transparent; padding:0;"
                    f" font-size:16px; font-weight:600; color:{fg}; }}"
                    f"QPushButton:hover {{ background:{hov}; }}"
                    f"QPushButton:focus {{ background:{hov}; }}"
                    f"QPushButton:pressed {{ background:{prs}; }}")
                b.clicked.connect(lambda _, idx=i: self._done(idx))
                if i > 0:
                    div = QFrame()
                    div.setFixedWidth(1)
                    div.setStyleSheet(f"background:{q['line']}; border:none;")
                    div.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Expanding)
                    frow.addWidget(div)
                frow.addWidget(b, 1)
                if first_btn is None:
                    first_btn = b
            default_btn = primary_btn or first_btn

            self.setFixedWidth(420)
            self.adjustSize()
        else:
            card.setStyleSheet(
                f"QFrame#card {{ background:{c['card']};"
                f" border:1px solid {c['sub_bd']}; border-radius:16px; }}"
                f"QLabel {{ color:{c['title']}; background:transparent;"
                " font-family:\"Microsoft YaHei UI\"; }")

            lay = QVBoxLayout(card)
            lay.setContentsMargins(28, 24, 28, 24)
            lay.setSpacing(16)

            # 标题栏
            head = QHBoxLayout()
            title_lbl = QLabel(title)
            title_lbl.setStyleSheet(
                f"font-size:19px; font-weight:700; color:{c['title']};")
            head.addWidget(title_lbl)
            head.addStretch()
            close_btn = QPushButton("×")
            close_btn.setFixedSize(30, 30)
            close_btn.setFocusPolicy(Qt.NoFocus)
            close_btn.setCursor(Qt.PointingHandCursor)
            close_btn.setStyleSheet(
                f"QPushButton {{ background:transparent; color:{c['close']}; border:none;"
                " padding:0; min-width:0; font-size:20px; border-radius:15px; }"
                f"QPushButton:hover {{ background:{c['close_hover']}; color:{c['title']}; }}")
            close_btn.clicked.connect(self.reject)
            head.addWidget(close_btn)
            lay.addLayout(head)

            # 内容
            if content_widget:
                lay.addWidget(content_widget)
            else:
                msg = QLabel("")
                msg.setWordWrap(True)
                msg.setStyleSheet(
                    "font-size:16px; font-weight:400;"
                    f" color:{'#dfe3f2' if dark else '#3a4556'};")
                self._msg = msg
                lay.addWidget(msg)

            # 按钮行
            default_btn = None
            if buttons:
                btn_row = QHBoxLayout()
                btn_row.addStretch()
                for i, (text, role) in enumerate(buttons):
                    b = QPushButton(text)
                    b.setFixedHeight(40)
                    b.setCursor(Qt.PointingHandCursor)
                    if role == "primary":
                        b.setStyleSheet(
                            "QPushButton { background:#4f7cff; color:white; border:none;"
                            " border-radius:20px; padding:0 24px; font-size:16px; font-weight:700; }"
                            "QPushButton:hover { background:#6b93ff; }"
                            "QPushButton:focus { border:2px solid #d6b37a; }")
                        default_btn = b
                    elif role == "danger":
                        b.setStyleSheet(
                            f"QPushButton {{ background:{c['del_bg']}; color:white; border:none;"
                            f" border-radius:20px; padding:0 24px; font-size:16px; font-weight:700; }}"
                            f"QPushButton:hover {{ background:{c['del_hover']}; }}"
                            "QPushButton:focus { border:2px solid #d6b37a; }")
                    else:
                        b.setStyleSheet(
                            f"QPushButton {{ background:{c['btn_bg']}; color:{c['btn_fg']};"
                            f" border:1px solid {c['btn_bd']}; border-radius:20px;"
                            f" padding:0 24px; font-size:16px; font-weight:400; }}"
                            f"QPushButton:hover {{ background:{c['btn_hover']}; }}"
                            "QPushButton:focus { border:2px solid #d6b37a; }")
                    b.clicked.connect(lambda _, idx=i: self._done(idx))
                    # 按钮宽度要留出 24px 内边距 + 焦点态 2px 描边，
                    # 否则聚焦时描边吃掉内容区，字的两头被裁（"中"字左边就是被这么切掉的）
                    b.ensurePolished()
                    b.setMinimumWidth(b.fontMetrics().horizontalAdvance(text) + 64)
                    btn_row.addWidget(b)
                    btn_row.addSpacing(10)
                    if default_btn is None and role != "primary":
                        default_btn = b
                lay.addLayout(btn_row)

            # 自适应大小
            self.adjustSize()
            self.setMinimumWidth(460)
            if parent:
                self.setFixedWidth(min(max(self.sizeHint().width(), 460), 600))

        if default_btn is not None:
            default_btn.setDefault(True)
            QTimer.singleShot(0, default_btn.setFocus)
        QTimer.singleShot(0, self._apply_native_rounding)

    def _apply_native_rounding(self):
        """先裁真正的窗口圆角，再让 DWM 补系统阴影。"""
        apply_round_window_region(self, 16)
        if sys.platform != "win32":
            return
        try:
            hwnd = int(self.winId())
            pref = ctypes.c_int(2)  # DWMWCP_ROUND
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, 33, ctypes.byref(pref), ctypes.sizeof(pref))
        except Exception as _e:
            log.debug("忽略异常 L1801 <%s>: %s", "hwnd, 33, ctypes.byref(pref), ctypes.sizeof(pref))", _e)

    def paintEvent(self, e):
        # WA_OpaquePaintEvent 下必须自己填底，否则无边框窗口四角会是黑的
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(self._card_color))
        p.end()

    def showEvent(self, e):
        super().showEvent(e)
        QTimer.singleShot(0, self._apply_native_rounding)
        QTimer.singleShot(0, self._place_dialog)

    def _place_dialog(self):
        # 只有显式要贴底的才贴底，其余一律在窗口里居中（略微偏上一点更像弹窗）
        host = self.parentWidget()
        if host is None:
            return
        host = host.window()
        origin = host.mapToGlobal(QPoint(0, 0))
        x = origin.x() + (host.width() - self.width()) // 2
        if self._floor:
            y = origin.y() + max(24, host.height() - self.height() - 36)
        else:
            y = origin.y() + max(24, int((host.height() - self.height()) * 0.42))
        self.move(x, y)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.isVisible():
            QTimer.singleShot(0, self._apply_native_rounding)

    def set_message(self, text: str):
        if not hasattr(self, "_msg"):
            return
        if self._msg_style:
            # 新卡片：宽 420–600，说明文字居中，按实际宽度量高度防裁字
            self._msg.setText(text)
            fm = self._msg.fontMetrics()
            need = max((fm.horizontalAdvance(s) for s in text.split("\n")), default=0)
            w = max(420, min(600, need + 96))
            self.setFixedWidth(w)
            self._msg.setText(soft_wrap_text(text))
            avail = max(240, w - 68)
            self._msg.setFixedWidth(avail)
            self._msg.setMinimumHeight(0)
            h = self._msg.heightForWidth(avail)
            if h > 0:
                self._msg.setMinimumHeight(h)
            lay = self.layout()
            if lay is not None:
                lay.activate()
            self.adjustSize()
            QTimer.singleShot(0, self._ensure_fit)
            return
        # 先按原样量需要多宽：一行放得下就放宽窗口，放不下才允许换行
        self._msg.setText(text)
        fm = self._msg.fontMetrics()
        need = max((fm.horizontalAdvance(s) for s in text.split("\n")), default=0)
        want = min(640, max(self.width(), need + 82))
        self.setFixedWidth(want)
        self._msg.setText(soft_wrap_text(text))
        # QLabel 的 sizeHint 不会自动按 wordWrap 重算，这里手动按实际宽度量高度，
        # 否则“退出学习”这类两行确认文案会被裁掉半行
        avail = max(240, self.width() - 56)
        self._msg.setFixedWidth(avail)
        self._msg.setMinimumHeight(0)
        h = self._msg.heightForWidth(avail)
        if h > 0:
            self._msg.setMinimumHeight(h)
        lay = self.layout()
        if lay is not None:
            lay.activate()
        self.adjustSize()
        self.setFixedHeight(max(self.sizeHint().height(), self.height() + 8))
        # show() 还会按一次布局，再补一帧，确保底部留白不会被挤掉
        QTimer.singleShot(0, self._ensure_fit)

    def _ensure_fit(self):
        lay = self.layout()
        if lay is None:
            return
        lay.activate()
        if getattr(self, "_msg_style", False):
            # 新卡片底栏贴底，不能像旧版那样额外加高（会在底栏下留一条空白）
            self.adjustSize()
        else:
            h = max(lay.sizeHint().height() + 12, self.height())
            if h > 0:
                self.setFixedHeight(h)
        QTimer.singleShot(0, self._apply_native_rounding)
        QTimer.singleShot(0, self._place_dialog)

    def _done(self, idx: int):
        self._result = idx
        self.accept()

    @classmethod
    def info(cls, msg: str, title: str = "提示", parent=None):
        d = cls(title, buttons=[("知道了", "primary")], parent=parent)
        d.set_message(msg)
        d.exec()
        return d._result

    @classmethod
    def confirm(cls, msg: str, title: str = "请确认", parent=None,
                ok_text: str = "确定", cancel_text: str = "取消",
                floor: bool = False):
        d = cls(title, buttons=[(cancel_text, "normal"), (ok_text, "primary")],
                parent=parent, floor=floor)
        d.set_message(msg)
        d.exec()
        return d._result == 1  # 点了 primary 返回 True

    @classmethod
    def confirm_danger(cls, msg: str, title: str = "请确认", parent=None,
                       ok_text: str = "删除", cancel_text: str = "取消",
                       floor: bool = False):
        """红色主按钮的确认框，用于卸载等不可恢复操作"""
        d = cls(title, buttons=[(cancel_text, "normal"), (ok_text, "danger")],
                parent=parent, floor=floor)
        d.set_message(msg)
        d.exec()
        return d._result == 1  # 点了 danger 返回 True


# ============================================================
# 自动更新进度卡片
# ============================================================
class UpdateProgressDialog(QDialog):
    """下载更新时的进度卡片：沿用 ModernDialog 的圆角卡片风格，跟随深浅主题，不可手动关闭。"""

    def __init__(self, version: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("正在更新")
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, False)
        self.setAttribute(Qt.WA_OpaquePaintEvent, True)
        self._allow_close = False

        dark = bool(getattr(parent, "_dark", False))
        if dark:
            c = dict(card="#24243a", title="#f5f7fd", text="#9aa3bd", sub="#7c86a0",
                     line="#37374f", edge="#34344e", accent="#82a0ff")
        else:
            c = dict(card="#ffffff", title="#1b2130", text="#7a8496", sub="#98a2b3",
                     line="#e9edf4", edge="#e6eaf2", accent="#3565ff")
        self._card_color = c["card"]
        self.setStyleSheet(f"QDialog {{ background:{c['card']}; }}")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        card = QFrame()
        card.setObjectName("upCard")
        card.setStyleSheet(
            f"QFrame#upCard {{ background:{c['card']};"
            f" border:1px solid {c['edge']}; border-radius:16px; }}"
            "QLabel { background:transparent; font-family:\"Microsoft YaHei UI\"; }")
        outer.addWidget(card)

        lay = QVBoxLayout(card)
        lay.setContentsMargins(30, 26, 30, 24)
        lay.setSpacing(0)

        head = QHBoxLayout()
        head.setSpacing(10)
        title = QLabel("正在更新")
        title.setStyleSheet(f"font-size:19px; font-weight:700; color:{c['title']};")
        head.addWidget(title)
        head.addStretch()
        self._ver_lbl = QLabel(f"v{version}")
        self._ver_lbl.setStyleSheet(
            f"font-size:12px; font-weight:600; color:{c['accent']};"
            f" background:{c['line']}; border-radius:9px; padding:2px 10px;")
        head.addWidget(self._ver_lbl)
        lay.addLayout(head)
        lay.addSpacing(14)

        row = QHBoxLayout()
        row.setSpacing(8)
        self._stage = QLabel(f"正在下载 v{version}")
        self._stage.setStyleSheet(f"font-size:14px; color:{c['text']};")
        row.addWidget(self._stage)
        row.addStretch()
        self._pct_lbl = QLabel("0%")
        self._pct_lbl.setStyleSheet(
            f"font-size:15px; font-weight:700; color:{c['accent']};")
        row.addWidget(self._pct_lbl)
        lay.addLayout(row)
        lay.addSpacing(10)

        self._bar = SlimProgress(card, dark=dark)
        self._bar.setFixedHeight(8)
        self._bar.setRange(0, 1000)
        self._bar.setValue(0)
        lay.addWidget(self._bar)
        lay.addSpacing(10)

        self._detail = QLabel("准备下载…")
        self._detail.setStyleSheet(f"font-size:12px; color:{c['sub']};")
        lay.addWidget(self._detail)
        lay.addSpacing(16)

        div = QFrame()
        div.setFixedHeight(1)
        div.setStyleSheet(f"background:{c['line']}; border:none;")
        lay.addWidget(div)
        lay.addSpacing(12)

        hint = QLabel("下载完成后会自动校验、安装并重启，无需其他操作")
        hint.setAlignment(Qt.AlignCenter)
        hint.setStyleSheet(f"font-size:13px; color:{c['text']};")
        lay.addWidget(hint)

        self.setFixedWidth(440)
        self.adjustSize()
        QTimer.singleShot(0, self._apply_native_rounding)

    def _apply_native_rounding(self):
        apply_round_window_region(self, 16)
        if sys.platform != "win32":
            return
        try:
            hwnd = int(self.winId())
            pref = ctypes.c_int(2)  # DWMWCP_ROUND
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, 33, ctypes.byref(pref), ctypes.sizeof(pref))
        except Exception as _e:
            log.debug("更新进度窗圆角设置失败：%s", _e)

    def paintEvent(self, e):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(self._card_color))
        p.end()

    def showEvent(self, e):
        super().showEvent(e)
        QTimer.singleShot(0, self._apply_native_rounding)
        QTimer.singleShot(0, self._place_dialog)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.isVisible():
            QTimer.singleShot(0, self._apply_native_rounding)

    def _place_dialog(self):
        host = self.parentWidget()
        if host is None:
            return
        host = host.window()
        origin = host.mapToGlobal(QPoint(0, 0))
        x = origin.x() + (host.width() - self.width()) // 2
        y = origin.y() + max(24, int((host.height() - self.height()) * 0.42))
        self.move(x, y)

    # 下载过程中不允许手动关闭（Esc / Alt+F4），由程序在完成或失败时关闭
    def reject(self):
        if self._allow_close:
            super().reject()

    def closeEvent(self, e):
        if self._allow_close:
            e.accept()
        else:
            e.ignore()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            e.accept()
            return
        super().keyPressEvent(e)

    def set_progress(self, done: int, total: int):
        try:
            done = max(0, int(done))
            total = max(0, int(total))
            if total > 0:
                pct = min(100, int(done * 100 / total))
                self._pct_lbl.setText(f"{pct}%")
                self._bar.setValue(min(1000, int(done * 1000 / total)))
                self._detail.setText(
                    f"{done / 1048576:.1f} / {total / 1048576:.1f} MB")
            else:
                self._pct_lbl.setText("")
                self._detail.setText(f"已下载 {done / 1048576:.1f} MB")
        except Exception as _e:
            log.debug("更新进度刷新失败：%s", _e)

    def set_finished(self):
        try:
            self._stage.setText("下载完成，正在安装并重启…")
            self._pct_lbl.setText("100%")
            self._bar.setValue(1000)
            self._detail.setText("已通过完整性校验")
        except Exception as _e:
            log.debug("更新完成状态刷新失败：%s", _e)

    def close_force(self):
        self._allow_close = True
        self.close()


# ============================================================
# 壁纸库对话框
# ============================================================
class WallpaperDialog(QDialog):
    """缩略图网格：点卡片选中，可导入 / 删除 / 使用"""

    def __init__(self, current: str = "", parent=None, dark: bool = False):
        super().__init__(parent)
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, False)
        self.setAttribute(Qt.WA_OpaquePaintEvent, True)
        self._current = current or ""
        self._selected = self._current
        self._chosen = ""
        self._dark = dark
        self._tiles = []
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)

        if dark:
            self._c = dict(
                card="#24243a", title="#ffffff", sub="#9aa0b8",
                tile_bg="#2e2e48", tile_bd="#3d3d5c", tile_hover="#5a5a80",
                tile_sel_bg="#33334d", focus="#8fb0ff",
                soft_bg="#2e2e48", soft_bd="#464663", soft_fg="#dfe3f2", soft_hover="#4a4a6e",
                del_fg="#ff8b8f", del_bd="#5b3a3d", del_hover="#3a2a2c",
                handle="#4a4a66", close_hover="#353550", close_fg="#b8bfd0", close_fg_hover="#ffffff")
        else:
            self._c = dict(
                card="#ffffff", title="#222233", sub="#889",
                tile_bg="#f5f7fb", tile_bd="#e4e8f2", tile_hover="#c7cee0",
                tile_sel_bg="#fdfaf4", focus="#4f7cff",
                soft_bg="#f4f6fb", soft_bd="#e2e6f0", soft_fg="#334455", soft_hover="#e9edf7",
                del_fg="#e0575b", del_bd="#f0d3d4", del_hover="#fdf3f3",
                handle="#c9cede", close_hover="#f0f2f5", close_fg="#6c7489", close_fg_hover="#334455")
        c = self._c

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self._card_color = c['card']
        self.setStyleSheet(f"QDialog {{ background:{c['card']}; }}")

        card = QFrame()
        card.setObjectName("wlCard")
        card.setStyleSheet(f"""
            QFrame#wlCard {{ background:{c['card']};
                border:1px solid {c['soft_bd']}; border-radius:16px; }}
            QLabel {{ color:{c['title']}; background:transparent;
                font-family:"Microsoft YaHei UI"; }}
        """)
        outer.addWidget(card)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(26, 22, 26, 22)
        lay.setSpacing(14)

        head = QHBoxLayout()
        self.back_btn = back_btn = QPushButton("← 返回")
        back_btn.setFixedSize(88, 32)
        back_btn.setCursor(Qt.PointingHandCursor)
        back_btn.setStyleSheet(
            f"QPushButton {{ background:{c['soft_bg']}; color:{c['soft_fg']};"
            f" border:1px solid {c['soft_bd']}; border-radius:16px;"
            " font-size:13px; padding:0 10px; }"
            f"QPushButton:hover {{ background:{c['soft_hover']}; border-color:{c['tile_hover']}; }}"
            f"QPushButton:focus {{ border:2px solid {c['focus']}; }}")
        back_btn.clicked.connect(self.reject)
        head.addWidget(back_btn)
        title = QLabel("壁纸库")
        title.setStyleSheet(f"font-size:18px; font-weight:700; color:{c['title']};")
        head.addSpacing(12)
        head.addWidget(title)
        head.addStretch()
        close_btn = QPushButton("×")
        close_btn.setFixedSize(30, 30)
        close_btn.setFocusPolicy(Qt.NoFocus)
        close_btn.setCursor(Qt.PointingHandCursor)
        close_btn.setStyleSheet(
            f"QPushButton {{ background:transparent; color:{c['close_fg']}; border:none;"
            f" padding:0; min-width:0; font-size:20px; border-radius:15px; }}"
            f"QPushButton:hover {{ background:{c['close_hover']}; color:{c['close_fg_hover']}; }}")
        close_btn.clicked.connect(self.reject)
        head.addWidget(close_btn)
        lay.addLayout(head)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setFocusPolicy(Qt.NoFocus)
        self.scroll.setFixedHeight(330)
        self.scroll.setStyleSheet(f"""
            QScrollArea {{ background:transparent; border:none; }}
            QScrollBar:vertical {{ background:transparent; width:8px; margin:2px 0; }}
            QScrollBar::handle:vertical {{ background:{c['handle']}; border-radius:4px; min-height:28px; }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height:0; }}
        """)
        self._grid_host = QWidget()
        self._grid_host.setStyleSheet("background:transparent;")
        self._grid = QGridLayout(self._grid_host)
        self._grid.setContentsMargins(0, 0, 8, 0)
        self._grid.setSpacing(12)
        self.scroll.setWidget(self._grid_host)
        lay.addWidget(self.scroll)

        self.empty_lbl = QLabel("还没有自定义壁纸，点下面的「导入图片」添加。")
        self.empty_lbl.setStyleSheet(f"font-size:13px; color:{c['sub']};")
        lay.addWidget(self.empty_lbl)

        row = QHBoxLayout()
        self.count_lbl = QLabel("")
        self.count_lbl.setStyleSheet(f"font-size:12px; color:{c['sub']};")
        row.addWidget(self.count_lbl)
        row.addStretch()
        imp = QPushButton("导入图片…")
        self.imp_btn = imp
        imp.setFixedHeight(38)
        imp.setCursor(Qt.PointingHandCursor)
        imp.setStyleSheet(
            f"QPushButton {{ background:{c['soft_bg']}; color:{c['soft_fg']};"
            f" border:1px solid {c['soft_bd']}; border-radius:19px; padding:0 18px; font-size:14px; }}"
            f"QPushButton:hover {{ background:{c['soft_hover']}; border-color:{c['tile_hover']}; }}"
            f"QPushButton:focus {{ border:2px solid {c['focus']}; }}")
        imp.clicked.connect(self._import)
        row.addWidget(imp)
        dele = QPushButton("删除")
        self.del_btn = dele
        dele.setFixedHeight(38)
        dele.setCursor(Qt.PointingHandCursor)
        dele.setStyleSheet(
            f"QPushButton {{ background:transparent; color:{c['del_fg']};"
            f" border:1px solid {c['del_bd']}; border-radius:19px; padding:0 18px; font-size:14px; }}"
            f"QPushButton:hover {{ background:{c['del_hover']}; }}"
            f"QPushButton:focus {{ border:2px solid {c['focus']}; }}")
        dele.clicked.connect(self._delete)
        row.addWidget(dele)
        use = QPushButton("使用这张")
        self.use_btn = use
        use.setFixedHeight(38)
        use.setCursor(Qt.PointingHandCursor)
        use.setStyleSheet(
            "QPushButton { background:#4f7cff; color:white; border:none;"
            " border-radius:19px; padding:0 22px; font-size:14px; font-weight:600; }"
            "QPushButton:hover { background:#6b93ff; }"
            "QPushButton:focus { border:2px solid #d6b37a; }")
        use.clicked.connect(self._use)
        use.setDefault(True)
        row.addWidget(use)
        lay.addLayout(row)

        self.scroll.viewport().setFocusPolicy(Qt.NoFocus)
        self.resize(720, 520)
        self._sc_use = QShortcut(QKeySequence("Ctrl+Return"), self)
        self._sc_use.setContext(Qt.WidgetWithChildrenShortcut)
        self._sc_use.activated.connect(self._use)
        self._sc_del = QShortcut(QKeySequence("Delete"), self)
        self._sc_del.setContext(Qt.WidgetWithChildrenShortcut)
        self._sc_del.activated.connect(self._delete)
        self._reload()

    # ---------- 内部 ----------
    def chosen_name(self) -> str:
        return self._chosen

    def paintEvent(self, e):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(self._card_color))
        p.end()

    def showEvent(self, e):
        super().showEvent(e)
        QTimer.singleShot(0, self._apply_native_rounding)
        target = getattr(self, "_focus_target", None)
        if target is not None:
            QTimer.singleShot(0, target.setFocus)

    def _apply_native_rounding(self):
        apply_round_window_region(self, 16)
        if sys.platform != "win32":
            return
        try:
            hwnd = int(self.winId())
            pref = ctypes.c_int(2)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, 33, ctypes.byref(pref), ctypes.sizeof(pref))
        except Exception as _e:
            log.debug("忽略异常 L2100 <%s>: %s", "hwnd, 33, ctypes.byref(pref), ctypes.sizeof(pref))", _e)

    def _reload(self):
        c = self._c
        while self._grid.count():
            item = self._grid.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        for b in self._group.buttons():
            self._group.removeButton(b)

        files = list_wallpapers()
        self._tiles = []
        self.empty_lbl.setVisible(not files)
        self.count_lbl.setText(
            f"{len(files)} 张  ·  方向键选图  ·  Delete 删除  ·  Ctrl+Enter 使用"
            if files else "")
        cols = 3
        for i, name in enumerate(files):
            tile = QWidget()
            tile.setStyleSheet("background:transparent;")
            tv = QVBoxLayout(tile)
            tv.setContentsMargins(0, 0, 0, 0)
            tv.setSpacing(6)
            btn = QPushButton()
            btn.setFixedSize(196, 112)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setCheckable(True)
            btn.setProperty("wl_name", name)
            btn.setIcon(QIcon(rounded_thumb(wallpaper_path(name), 192, 108)))
            btn.setIconSize(QSize(192, 108))
            btn.setStyleSheet(
                f"QPushButton {{ background:{c['tile_bg']}; border:1px solid {c['tile_bd']};"
                f" border-radius:11px; }}"
                f"QPushButton:hover {{ border-color:{c['tile_hover']}; }}"
                f"QPushButton:checked {{ border:2px solid #d6b37a; background:{c['tile_sel_bg']}; }}"
                f"QPushButton:focus {{ border:2px solid {c['focus']}; }}")
            if name == self._current:
                btn.setChecked(True)
                self._selected = name
            self._group.addButton(btn)
            btn.clicked.connect(lambda _c=False, n=name: self._pick(n))
            btn.installEventFilter(self)
            self._tiles.append(btn)
            tv.addWidget(btn, 0, Qt.AlignHCenter)
            lab = QLabel(name)
            lab.setAlignment(Qt.AlignHCenter)
            lab.setStyleSheet(f"font-size:11px; color:{c['sub']};")
            lab.setFixedWidth(196)
            tv.addWidget(lab, 0, Qt.AlignHCenter)
            self._grid.addWidget(tile, i // cols, i % cols, Qt.AlignTop | Qt.AlignHCenter)

        # 打开后直接落在当前壁纸（没有当前项就落第一张），全程不用摸鼠标
        target = None
        if self._tiles:
            for btn in self._tiles:
                if btn.property("wl_name") == self._current:
                    target = btn
                    break
            target = target or self._tiles[0]
        else:
            target = self.back_btn if hasattr(self, "back_btn") else None
        if target is not None:
            self._focus_target = target
            QTimer.singleShot(0, target.setFocus)

    def _pick(self, name: str):
        self._selected = name

    def eventFilter(self, obj, ev):
        """缩略图支持纯键盘：方向键移动并选中，Enter / Space 选中。"""
        if obj in getattr(self, "_tiles", []) and ev.type() == QEvent.KeyPress:
            k = ev.key()
            if k in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down):
                idx = self._tiles.index(obj)
                if k == Qt.Key_Left:
                    idx = max(0, idx - 1)
                elif k == Qt.Key_Right:
                    idx = min(len(self._tiles) - 1, idx + 1)
                elif k == Qt.Key_Up:
                    idx = max(0, idx - 3)
                else:
                    idx = min(len(self._tiles) - 1, idx + 3)
                nxt = self._tiles[idx]
                nxt.setFocus()
                nxt.setChecked(True)
                self._pick(nxt.property("wl_name"))
                self.scroll.ensureWidgetVisible(nxt, 20, 20)
                ev.accept()
                return True
        if obj in getattr(self, "_tiles", []) and ev.type() == QEvent.FocusIn:
            name = obj.property("wl_name")
            if name:
                obj.setChecked(True)
                self._pick(name)
                self.scroll.ensureWidgetVisible(obj, 20, 20)
        return super().eventFilter(obj, ev)

    def _import(self):
        files, _ = QFileDialog.getOpenFileNames(
            self, "选择壁纸", "",
            "图片 (*.jpg *.jpeg *.png *.bmp *.webp)")
        if not files:
            return
        errs = []
        for f in files:
            try:
                import_wallpaper(f)
            except Exception as e:
                errs.append(str(e))
        if errs:
            ModernDialog.info("有 %d 张导入失败：\n%s" % (len(errs), errs[0]), "导入壁纸", self)
        self._reload()

    def _delete(self):
        if not self._selected:
            ModernDialog.info("先在下面选中一张要删除的壁纸。", "删除壁纸", self)
            return
        if not ModernDialog.confirm(f"从壁纸库删除「{self._selected}」？", "删除壁纸", self):
            return
        try:
            os.remove(wallpaper_path(self._selected))
        except Exception as e:
            ModernDialog.info(f"删除失败：\n{e}", "删除壁纸", self)
            return
        if self._selected == self._current:
            self._current = ""
        self._selected = ""
        self._reload()

    def _use(self):
        if not self._selected:
            ModernDialog.info("先选中一张壁纸。", "壁纸库", self)
            return
        self._chosen = self._selected
        self.accept()


# ============================================================
# 主页统计卡：弧形展开
# ============================================================
class StatsFan(QWidget):
    """大弧带：圆心落在画布外（下方），三块玻璃卡片沿一条大弧排开，文字一律横排；
    选中的那张放大并向外浮起，其余缩小后退"""

    SPAN = 31.0

    def __init__(self, titles, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setMouseTracking(True)
        self._titles = list(titles)
        self._values = ["0"] * len(titles)
        self._dark = True
        self._s = 1.0
        self._active = 0
        self._sticky = 0
        self._t = [1.0] + [0.0] * (len(titles) - 1)
        self._hub_title = ""
        self._hub_value = ""
        self._hub_pct = None
        self._hint_on = True
        self._bg_full = None
        self._back = None
        self._anims = [None] * len(titles)
        self._base_w, self._base_h = 1240.0, 560.0
        self.setFixedSize(int(1240), int(560))
        self.sfx_on = False   # 由主页按"音效开关"同步

    # ---------- 外部接口 ----------
    def set_values(self, *vals):
        self._values = [str(v) for v in vals]
        self.update()

    def set_hub(self, title: str, value, pct=None):
        self._hub_title = title
        self._hub_value = str(value)
        self._hub_pct = int(pct) if pct is not None else None
        self.update()

    def set_hint(self, on: bool):
        self._hint_on = bool(on)
        self.update()

    def set_style(self, dark: bool, s: float):
        self._dark = bool(dark)
        self._s = s
        self.setFixedSize(int(1240 * s), int(560 * s))
        self.update()

    def rotate_step(self, step: int):
        """按屏幕上从左到右的顺序移动选中卡：左卡 → 中间 → 右卡"""
        n = len(self._titles)
        order = [1, 0, 2][:n] if n == 3 else list(range(n))
        pos = order.index(self._active) if self._active in order else 0
        idx = order[(pos + step) % n]
        self._sticky = idx
        self._go(idx)
        if getattr(self, "sfx_on", False):
            play_card(step)

    def set_backdrop(self, pm, full=None):
        """卡片背后那块壁纸（含遮罩）的截图；这里再重度模糊一次当磨砂玻璃用。
        同时给一张“不模糊”的同区域壁纸，用来铺满整个控件，避免透明控件留下残影。"""
        self._bg_full = full
        if pm is None or pm.isNull() or pm.width() < 8:
            self._back = None
            self.update()
            return
        small = pm.scaled(max(1, pm.width() // 16), max(1, pm.height() // 16),
                          Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        self._back = small.scaled(pm.size(), Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        self.update()

    # ---------- 几何 ----------
    def _arc_center(self):
        """弧心：落在画布外下方，所以整条弧看起来是平缓的大弧"""
        return (self.width() / 2, 1126 * self._s)

    def _item_angle(self, i):
        return [90.0, 118.7, 61.3][i % 3]

    def _item_center(self, i):
        import math
        s = self._s
        cx, cy = self._arc_center()
        a = math.radians(self._item_angle(i))
        R = 896 * s + 10 * self._t[i] * s
        return (cx + R * math.cos(a), cy - R * math.sin(a))

    def _item_size(self, i):
        s = self._s
        k = 1.0 + 0.14 * self._t[i]
        return (202 * s * k, 202 * s * k)

    def _item_rect(self, i):
        cx, cy = self._item_center(i)
        w, h = self._item_size(i)
        return QRectF(cx - w / 2, cy - h / 2, w, h)

    def _hit_index(self, pos):
        for i in range(len(self._titles)):
            if self._item_rect(i).adjusted(-8 * self._s, -8 * self._s, 8 * self._s, 8 * self._s).contains(pos):
                return i
        return None

    # ---------- 交互 ----------
    def mouseMoveEvent(self, e):
        idx = self._hit_index(e.position())
        if idx is not None and idx != self._active:
            self._go(idx)
        super().mouseMoveEvent(e)

    def mousePressEvent(self, e):
        idx = self._hit_index(e.position())
        if idx is not None:
            self._sticky = idx
            self._go(idx)
        super().mousePressEvent(e)

    def leaveEvent(self, e):
        if self._active != self._sticky:
            self._go(self._sticky)
        super().leaveEvent(e)

    def wheelEvent(self, e):
        self.rotate_step(-1 if e.angleDelta().y() > 0 else 1)
        e.accept()

    def _go(self, idx):
        self._active = idx
        for i in range(len(self._t)):
            self._animate(i, 1.0 if i == idx else 0.0)

    def _animate(self, i, target):
        if self._anims[i] is not None:
            self._anims[i].stop()
        a = QVariantAnimation(self)
        a.setDuration(240)
        a.setEasingCurve(QEasingCurve.OutCubic)
        a.setStartValue(float(self._t[i]))
        a.setEndValue(float(target))
        a.valueChanged.connect(lambda v, ii=i: self._on_tick(ii, v))
        self._anims[i] = a
        a.start()

    def _on_tick(self, i, v):
        self._t[i] = float(v)
        self.update()

    # ---------- 绘制 ----------
    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        # 整块铺一层同位置的壁纸，让控件每次都完整重绘，不留上一帧的圆盘残影
        if self._bg_full is not None:
            p.drawPixmap(0, 0, self._bg_full)
        order = sorted(range(len(self._titles)), key=lambda i: self._t[i])
        for i in order:
            self._draw_card(p, i)
        self._draw_hub(p)

    def _draw_track(self, p):
        """三组数字共享的一条极细弧线，只做“它们属于同一条轨道”的暗示"""
        s = self._s
        cx, cy = self._arc_center()
        R = 896 * s
        rect = QRectF(cx - R, cy - R, 2 * R, 2 * R)
        c = QColor(255, 255, 255, 22) if self._dark else QColor(60, 80, 120, 30)
        p.setPen(QPen(c, 1.0 * s))
        p.setBrush(Qt.NoBrush)
        p.drawArc(rect, int(40 * 16), int(100 * 16))

    def _draw_card(self, p, i):
        """一枚轻盈的数据环：极淡玻璃填充 + 细环，选中时换成香槟金"""
        s = self._s
        t = self._t[i]
        cx, cy = self._item_center(i)
        r = self._item_size(i)[0] / 2

        gold_hi = QColor(250, 236, 214)
        gold = QColor(214, 179, 122)
        gold_lo = QColor(170, 132, 74)

        if self._dark:
            label_c = QColor(255, 255, 255, int(176 + 44 * t))
            value_c = QColor(255, 255, 255, int(228 + 27 * t))
            ring_c = QColor(255, 255, 255, int(46 + 22 * t))
            sh_rgb = QColor(3, 7, 16)
        else:
            label_c = QColor(16, 24, 40, int(242 + 13 * t))
            value_c = QColor(12, 18, 32, int(240 + 15 * t))
            ring_c = QColor(70, 90, 125, int(52 + 40 * t))
            sh_rgb = QColor(30, 42, 66)

        # 极轻的落影（只有被选中的那枚才落影，避免三个圆压出重量感）
        p.setPen(Qt.NoPen)
        if t > 0.06:
            for grow, a in ((12, 5), (7, 7), (3, 9)):
                shc = QColor(sh_rgb)
                shc.setAlpha(int(a * t))
                p.setBrush(QBrush(shc))
                rr = r + grow * s
                p.drawEllipse(QPointF(cx, cy + (grow * 0.7 + 4) * s), rr, rr)

        clip = QPainterPath()
        clip.addEllipse(QPointF(cx, cy), r, r)

        p.save()
        p.setClipPath(clip)
        if self._back is not None and t > 0.06:
            p.drawPixmap(0, 0, self._back)
        # 玻璃染色：只在选中时叠一层，未选中就是纯壁纸
        g = QLinearGradient(cx, cy - r, cx, cy + r)
        if self._dark:
            g.setColorAt(0.0, QColor(255, 255, 255, int(26 * t)))
            g.setColorAt(1.0, QColor(255, 255, 255, int(8 * t)))
        else:
            # 未选中的两枚只留一层极薄的玻璃，避免在彩色照片上糊成白雾
            g.setColorAt(0.0, QColor(255, 255, 255, int(22 + 68 * t)))
            g.setColorAt(1.0, QColor(246, 249, 253, int(14 + 52 * t)))
        p.fillRect(QRectF(cx - r, cy - r, 2 * r, 2 * r), g)
        # 选中时圆内一层很淡的香槟金雾
        if t > 0.05:
            warm = QRadialGradient(QPointF(cx, cy), r)
            wc = QColor(gold)
            wc.setAlpha(int(46 * t))
            warm.setColorAt(0.0, wc)
            warm.setColorAt(0.7, QColor(gold_lo.red(), gold_lo.green(), gold_lo.blue(), int(18 * t)))
            warm.setColorAt(1.0, QColor(gold_lo.red(), gold_lo.green(), gold_lo.blue(), 0))
            p.setBrush(QBrush(warm))
            p.setPen(Qt.NoPen)
            p.drawEllipse(QPointF(cx, cy), r, r)
        # 左上一点点柔光，代替原来的镜面高光（只有选中那枚才有）
        if t > 0.06:
            sp = QRadialGradient(QPointF(cx - r * 0.3, cy - r * 0.34), r * 1.05)
            sp.setColorAt(0.0, QColor(255, 255, 255, 30 if self._dark else 40))
            sp.setColorAt(1.0, QColor(255, 255, 255, 0))
            p.setBrush(QBrush(sp))
            p.drawEllipse(QPointF(cx, cy), r, r)
        p.restore()

        # 选中：外圈香槟金柔光
        if t > 0.05:
            for grow, a in ((3, 30), (9, 16), (17, 8)):
                gl = QColor(gold)
                gl.setAlpha(int(a * t))
                p.setPen(QPen(gl, 1.4 * s))
                p.setBrush(Qt.NoBrush)
                rr = r + grow * s
                p.drawEllipse(QPointF(cx, cy), rr, rr)

        # 环：只有选中的那一枚才显形（香槟金渐变细环）
        if t > 0.35:
            rg = QLinearGradient(cx - r, cy - r, cx + r, cy + r)
            rg.setColorAt(0.0, gold_hi)
            rg.setColorAt(0.5, gold)
            rg.setColorAt(1.0, gold_lo)
            p.setPen(QPen(QBrush(rg), 2.0 * s))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(QPointF(cx, cy), r, r)
        elif not self._dark:
            # 白天未选中的两枚补一圈极细的边：白色提亮 + 一道极淡的墨线压住，亮背景上也看得见
            p.setPen(QPen(QColor(30, 42, 66, 26), 1.0 * s))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(QPointF(cx, cy), r + 0.6 * s, r + 0.6 * s)
            p.setPen(QPen(QColor(255, 255, 255, 170), 1.2 * s))
            p.drawEllipse(QPointF(cx, cy), r - 0.6 * s, r - 0.6 * s)

        # 白天先在数字与标签下面铺一层几乎看不出的柔白，把反差拉回来，又不形成色块
        if not self._dark:
            lp = QRadialGradient(QPointF(cx, cy + 30 * s), 104 * s)
            lp.setColorAt(0.0, QColor(255, 255, 255, 52))
            lp.setColorAt(0.5, QColor(255, 255, 255, 30))
            lp.setColorAt(1.0, QColor(255, 255, 255, 0))
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(lp))
            p.drawEllipse(QPointF(cx, cy + 30 * s), 104 * s, 74 * s)

        # 数字在上、标签在下（与全局界面同一字体，标签不再做夸张字距）
        f_val = ui_font((54 if t > 0.4 else 44) * s, QFont.DemiBold)
        p.setFont(f_val)
        p.setPen(QPen(value_c))
        p.drawText(QRectF(cx - r, cy - 38 * s, 2 * r, 64 * s),
                   Qt.AlignHCenter | Qt.AlignVCenter, self._values[i])

        f_label = ui_font((13.0 if t > 0.4 else 12.8) * s, QFont.Bold, 1.0 * s)
        p.setFont(f_label)
        lrect = QRectF(cx - r, cy + 30 * s, 2 * r, 22 * s)
        p.setPen(QPen(label_c))
        p.drawText(lrect, Qt.AlignHCenter | Qt.AlignVCenter, self._titles[i])

    def _draw_hub(self, p):
        """弧带下方一枚玻璃小药丸：今日待学 · 150 · 42%"""
        if not self._hub_value:
            return
        s = self._s
        title_c = QColor(255, 255, 255, 170) if self._dark else QColor(52, 64, 90, 200)
        val_c = QColor(255, 255, 255, 235) if self._dark else QColor(24, 30, 48, 225)
        pct_c = QColor(240, 219, 184, 220) if self._dark else QColor(126, 92, 40, 240)
        f1 = ui_font(13 * s, QFont.Normal)
        f2 = ui_font(19 * s, QFont.Bold)
        f3 = ui_font(13 * s, QFont.Bold)

        w1 = QFontMetrics(f1).horizontalAdvance(self._hub_title)
        w2 = QFontMetrics(f2).horizontalAdvance(self._hub_value)
        pct_txt = ("%d%%" % self._hub_pct) if self._hub_pct is not None else ""
        w3 = QFontMetrics(f3).horizontalAdvance(pct_txt)
        pad, gap, h = 22 * s, 10 * s, 40 * s
        total = w1 + gap + w2 + pad * 2 + ((gap + w3) if pct_txt else 0)
        rect = QRectF(self.width() / 2 - total / 2, 492 * s, total, h)

        if self._dark:
            p.setBrush(QColor(214, 179, 122, 26))
            p.setPen(QPen(QColor(214, 179, 122, 88), 1.0 * s))
        else:
            p.setBrush(QColor(255, 255, 255, 182))
            p.setPen(QPen(QColor(180, 146, 92, 72), 1.0 * s))
        p.drawRoundedRect(rect, h / 2, h / 2)

        p.setFont(f1)
        p.setPen(QPen(title_c))
        p.drawText(QRectF(rect.left() + pad, rect.top(), w1, h),
                   Qt.AlignLeft | Qt.AlignVCenter, self._hub_title)
        p.setFont(f2)
        p.setPen(QPen(val_c))
        p.drawText(QRectF(rect.left() + pad + w1 + gap, rect.top(), w2 + 4 * s, h),
                   Qt.AlignLeft | Qt.AlignVCenter, self._hub_value)
        if pct_txt:
            p.setFont(f3)
            p.setPen(QPen(pct_c))
            p.drawText(QRectF(rect.left() + pad + w1 + gap + w2 + gap,
                              rect.top(), w3 + 4 * s, h),
                       Qt.AlignLeft | Qt.AlignVCenter, pct_txt)

        # 键位提示
        # 键位提示（只在前几次显示，之后永久隐藏）
        if self._hint_on:
            f4 = ui_font(13 * s, QFont.Bold)
            p.setFont(f4)
            tip = "←  →  /  A  D   切换     ·     Enter   进入     ·     Tab   按钮"
            tw = QFontMetrics(f4).horizontalAdvance(tip)
            hr = QRectF(self.width() / 2 - tw / 2 - 15 * s, rect.bottom() + 2 * s,
                        tw + 30 * s, 25 * s)
            if not self._dark:
                # 白天给键位提示垫一枚薄白药丸，不然压在亮地面上看不见
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(255, 255, 255, 172))
                p.drawRoundedRect(hr, hr.height() / 2, hr.height() / 2)
            p.setPen(QPen(QColor(255, 255, 255, 225) if self._dark
                          else QColor(18, 28, 46, 215)))
            p.drawText(hr, Qt.AlignHCenter | Qt.AlignVCenter, tip)




# ============================================================
# 主页
# ============================================================
class QuoteLabel(QLabel):
    """金句本身当按钮：点一下联网换一句，不额外占一个控件。"""
    clicked = Signal()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(e)


def home_motto(done: int, total: int) -> str:
    """主页那句标语跟着今天的进度走：开始时像句期许，中间是节奏，收尾是交代"""
    if total <= 0:
        return "今天的词都清空了，去错词本转转"
    if done <= 0:
        return "今日宜读书"
    pct = done * 100.0 / total
    if pct >= 100:
        return "今天的量完成了，辛苦了"
    if pct >= 80:
        return "就快完成今天的任务了"
    if pct >= 60:
        return "过半了，稳住这一段"
    if pct >= 30:
        return "手感正在回来"
    return "开了个头，接着走"


class HomePage(QWidget):
    start_clicked = Signal()
    enter_clicked = Signal(int)   # 回车：参数是当前选中的统计项（0 新学 / 1 复习 / 2 已掌握）
    hint_dismissed = Signal()     # 键位提示已消失，之后不再显示
    wrong_clicked = Signal()
    settings_clicked = Signal()
    lookup_clicked = Signal()
    sweep_clicked = Signal()
    confuse_clicked = Signal()
    quote_clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("homePage")
        self._dark = True
        self._bg_src = None
        self._bg_blur = None
        self._lum = 128.0
        self._build()
        # 每次启动显示一段时间，给全键盘操作留出足够的提示窗口
        QTimer.singleShot(20000, self._dismiss_hint)

    def apply_theme(self, dark: bool):
        """白天/夜间：遮罩、壁纸处理与文字颜色整体切换"""
        self._dark = bool(dark)
        self._apply_bg()
        self._apply_scale(getattr(self, "_ui_scale", 1.0))
        self.update()

    # ---------- 背景（页面自己画，统计卡截同一套画法，保证无缝） ----------
    def paintEvent(self, e):
        p = QPainter(self)
        self._paint_bg(p)
        p.end()

    def _paint_bg(self, p: QPainter):
        rect = self.rect()
        src = self._bg_src
        # 底色兜底：任何情况下这一帧都不会是黑的
        p.fillRect(rect, QColor(10, 14, 24) if self._dark else QColor(246, 248, 252))
        try:
            if src is not None:
                # 壁纸先按"窗口物理像素"重采样一次再画，避免逐帧快速取样带来的
                # 锯齿/雪花噪点——那层噪点在浅色底上格外显眼，就是"白天更糊"
                key = (src.cacheKey(), self.width(), self.height(),
                       round(self.devicePixelRatioF() or 1.0, 2))
                if getattr(self, "_bg_fit_key", None) != key:
                    self._bg_fit = fit_pixmap(src, self.width(), self.height(),
                                              self.devicePixelRatioF() or 1.0)
                    self._bg_fit_key = key
                p.drawPixmap(rect, self._bg_fit or src)
                if not self._dark:
                    # 白天不做"洗白"，改成给照片一点点自身叠乘（multiply）：
                    # 暗部更实、亮部更透，观感上才撑得住和夜间同样的"清晰度"
                    p.save()
                    p.setOpacity(0.12)
                    p.setCompositionMode(QPainter.CompositionMode_Multiply)
                    p.drawPixmap(rect, self._bg_fit or src)
                    p.restore()
            paint_veil(p, self.width(), self.height(), self._dark, self._lum)
            if not self._dark and src is not None:
                # 白天只在顶部垫一条柔和白雾，托住时钟和金句，照片其余部分保持原色。
                # 白雾厚度按这张壁纸顶部的实测亮度算，换壁纸自动跟着变
                h = self.height()
                ta = guard_alpha(zone_luminance(src, 0.0, 0.0, 1.0, 0.22, 0.9),
                                 False, floor_a=124)
                tg = QLinearGradient(0, 0, 0, h * 0.22)
                tg.setColorAt(0.0, QColor(255, 255, 255, ta))
                tg.setColorAt(0.5, QColor(255, 255, 255, int(ta * 0.52)))
                tg.setColorAt(1.0, QColor(255, 255, 255, 0))
                p.fillRect(QRectF(0, 0, self.width(), h * 0.22), tg)
        except Exception:
            # 背景这一层出任何意外都退回纯色，绝不留一块黑屏
            _log_paint_error("home._paint_bg")
            try:
                p.restore()
            except Exception as _e:
                log.debug("忽略异常 L2706 <%s>: %s", "p.restore()", _e)
            p.fillRect(rect, QColor(10, 14, 24) if self._dark else QColor(246, 248, 252))

    def _apply_bg(self):
        """壁纸保持原图清晰，只用浅色遮罩保证文字可读。"""
        if self._bg_src is None:
            return
        self.update()
        QTimer.singleShot(0, self._refresh_backdrop)

    def _refresh_backdrop(self):
        """统计卡背后的那一块页面背景：用和页面完全同一套画法，边缘不会露框"""
        fan = getattr(self, "stats_fan", None)
        if fan is None or fan.width() < 20 or self.width() < 20:
            return
        try:
            pos = fan.mapTo(self, QPoint(0, 0))
            pm = QPixmap(fan.size())
            pm.fill(Qt.transparent)
            p = QPainter(pm)
            p.translate(-pos)
            self._paint_bg(p)
            p.end()
            fan.set_backdrop(pm, pm)
        except Exception as _e:
            log.debug("忽略异常 L2731 <%s>: %s", "fan.set_backdrop(pm, pm)", _e)

    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)

        # 顶部时钟行（齿轮单独放，不放在容器里，确保可点击）
        top = QHBoxLayout()
        top.setContentsMargins(80, 16, 30, 0)
        self.clock = QLabel("--:--")
        self.clock.setStyleSheet("color:white; font-size:28px; font-weight:600;")
        self.date_lbl = QLabel("")
        self.date_lbl.setStyleSheet("color:rgba(255,255,255,200); font-size:16px;")
        top.addWidget(self.clock)
        top.addSpacing(15)
        top.addWidget(self.date_lbl)
        top.addStretch()
        self.top_container = QWidget(self)
        self.top_container.setStyleSheet("background:transparent;")
        self.top_container.setLayout(top)

        # 齿轮按钮直接挂在 HomePage 顶层
        self.gear_btn = QPushButton("设置", self)
        self.gear_btn.setCursor(Qt.PointingHandCursor)
        self.gear_btn.setFixedSize(60, 34)
        self.gear_btn.setStyleSheet("""
            QPushButton {
                background-color: rgba(255,255,255,25);
                color: white; font-size: 14px;
                border: 1px solid rgba(255,255,255,60);
                border-radius: 17px;
            }
            QPushButton:hover { background-color: rgba(255,255,255,55); }
            QPushButton:focus { border:1px solid #d6b37a;
                background-color: rgba(255,255,255,45); }
        """)
        self.gear_btn.clicked.connect(self.settings_clicked.emit)
        self.gear_btn.raise_()

        # 中部内容
        mid = QVBoxLayout()
        mid.setContentsMargins(40, 28, 40, 24)
        mid.addStretch()

        self.greeting = QLabel("今日宜读书")
        self.greeting.setAlignment(Qt.AlignHCenter)
        self.greeting.setStyleSheet("color:white; font-size:22px; font-weight:600;")
        mid.addWidget(self.greeting)

        self.quote = QuoteLabel("")
        self._quote_raw = ""
        self.quote.setWordWrap(True)
        self.quote.setAlignment(Qt.AlignHCenter)
        self.quote.setCursor(Qt.PointingHandCursor)
        hint(self.quote, "点一下，换一句")
        self.quote.clicked.connect(self.quote_clicked.emit)
        self.quote.setStyleSheet("color:rgba(255,255,255,220); font-size:16px; line-height:160%;")
        mid.addWidget(self.quote)

        mid.addSpacing(20)

        # 三张统计卡：排成一条大圆弧（转盘），选中的转到正前方
        self.stats_fan = StatsFan(("今日新学", "待复习", "已掌握"), self)
        mid.addWidget(self.stats_fan, 0, Qt.AlignHCenter)

        mid.addSpacing(20)

        self.start_btn = QPushButton("开始今日学习")
        self.start_btn.setFixedSize(260, 56)
        self.start_btn.setCursor(Qt.PointingHandCursor)
        self.start_btn.setStyleSheet("""
            QPushButton {
                background-color: #4f7cff; color: white;
                font-size: 18px; font-weight: 600;
                border-radius: 28px; border: none;
            }
            QPushButton:hover { background-color: #6b93ff; }
        """)
        self.start_btn.clicked.connect(self.start_clicked.emit)
        mid.addWidget(self.start_btn, 0, Qt.AlignHCenter)
        mid.addSpacing(16)

        # 错词本 / 查词 入口（次要按钮，并排）
        btn_pair = QHBoxLayout()
        btn_pair.setSpacing(16)
        self.wrong_btn = QPushButton("错词本")
        self.wrong_btn.setFixedSize(180, 44)
        self.wrong_btn.setCursor(Qt.PointingHandCursor)
        self.wrong_btn.setStyleSheet("""
            QPushButton {
                background-color: rgba(255,255,255,25); color: white;
                font-size: 15px; font-weight: 500;
                border-radius: 22px; border: 1px solid rgba(255,255,255,80);
            }
            QPushButton:hover { background-color: rgba(255,255,255,50); }
        """)
        self.wrong_btn.clicked.connect(self.wrong_clicked.emit)

        self.sweep_btn = QPushButton("全库拼写")
        self.sweep_btn.setFixedSize(180, 44)
        self.sweep_btn.setCursor(Qt.PointingHandCursor)
        hint(self.sweep_btn, "整库一个接一个拼写，一周一遍，可断点续刷")
        self.sweep_btn.setStyleSheet("""
            QPushButton {
                background-color: rgba(255,255,255,20); color: white;
                font-size: 15px; font-weight: 500;
                border-radius: 22px; border: 1px solid rgba(255,255,255,80);
            }
            QPushButton:hover { background-color: rgba(255,255,255,50); }
        """)
        self.sweep_btn.clicked.connect(self.sweep_clicked.emit)

        self.lookup_btn = QPushButton("查词")
        self.lookup_btn.setFixedSize(180, 44)
        self.lookup_btn.setCursor(Qt.PointingHandCursor)
        self.lookup_btn.setStyleSheet("""
            QPushButton {
                background-color: rgba(255,255,255,20); color: white;
                font-size: 15px; font-weight: 500;
                border-radius: 22px; border: 1px solid rgba(255,255,255,80);
            }
            QPushButton:hover { background-color: rgba(255,255,255,50); }
        """)
        self.lookup_btn.clicked.connect(self.lookup_clicked.emit)

        # 形近词训练：单独一个入口，不从拼写流程里硬塞提示
        self.confuse_btn = QPushButton("形近词")
        self.confuse_btn.setFixedSize(180, 44)
        self.confuse_btn.setCursor(Qt.PointingHandCursor)
        hint(self.confuse_btn, "看释义，从长得像的几个拼写里挑对的那个")
        self.confuse_btn.setStyleSheet("""
            QPushButton {
                background-color: rgba(255,255,255,20); color: white;
                font-size: 15px; font-weight: 500;
                border-radius: 22px; border: 1px solid rgba(255,255,255,80);
            }
            QPushButton:hover { background-color: rgba(255,255,255,50); }
        """)
        self.confuse_btn.clicked.connect(self.confuse_clicked.emit)

        btn_pair.addStretch()
        btn_pair.addWidget(self.wrong_btn)
        btn_pair.addWidget(self.sweep_btn)
        btn_pair.addWidget(self.confuse_btn)
        btn_pair.addWidget(self.lookup_btn)
        btn_pair.addStretch()
        self._btn_pair = btn_pair
        mid.addLayout(btn_pair)
        mid.addStretch()

        self._mid = mid
        self._top = top
        self.mid_container = QWidget(self)
        self.mid_container.setStyleSheet("background:transparent;")
        self.mid_container.setLayout(mid)

        # 主页按钮可 Tab 聚焦，Enter / Space 直接触发；方向键仍交给页面转轮盘
        for b in (self.gear_btn, self.start_btn, self.wrong_btn, self.sweep_btn,
                  self.confuse_btn, self.lookup_btn):
            b.setFocusPolicy(Qt.StrongFocus)
        self.setFocusPolicy(Qt.StrongFocus)

        # 定时器刷新时钟
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(1000)
        self._tick()

        # 初始布局
        self._relayout()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._relayout()

    def _relayout(self):
        w, h = self.width(), self.height()
        # 按窗口尺寸自适应缩放字号与控件（大屏/全屏时内容不散开）
        s = min(w / 1400.0, h / 900.0)
        s = max(0.9, min(1.30, s))
        if abs(s - getattr(self, "_ui_scale", 0.0)) > 0.02:
            self._ui_scale = s
            self._apply_scale(s)
        s = getattr(self, "_ui_scale", 1.0)
        self.top_container.setGeometry(0, 0, w, int(70 * s) + TITLEBAR_H)
        # 内容区限宽并居中，避免全屏时元素被拉散到屏幕两端
        cw = min(w, int(1600 * s))
        self.mid_container.setGeometry((w - cw) // 2, 0, cw, h)
        # 设置按钮固定在左上角（时间视觉中心对齐），让开自绘标题栏
        self.gear_btn.move(int(20 * s), int(24 * s) + TITLEBAR_H)
        self.gear_btn.raise_()
        QTimer.singleShot(0, self._refresh_backdrop)

    def _apply_scale(self, s: float):
        f = lambda v: int(round(v * s))
        if self._dark:
            txt, sub, card_bg = "white", "rgba(255,255,255,200)", "rgba(255,255,255,30)"
            chip_bg, chip_bd = "rgba(255,255,255,25)", "rgba(255,255,255,80)"
            card_title = "rgba(255,255,255,180)"
            hover_bg = "rgba(255,255,255,50)"
            card_bd = "transparent"
        else:
            # 白天：墨色字 + 半透明白玻璃，照片颜色透得出来，才不会一片“曝光”
            txt, sub, card_bg = "#0e1626", "rgba(12,18,32,255)", "rgba(255,255,255,200)"
            chip_bg, chip_bd = "rgba(255,255,255,196)", "rgba(60,80,115,38)"
            card_title = "rgba(14,22,38,205)"
            hover_bg = "rgba(255,255,255,232)"
            card_bd = "rgba(60,80,115,30)"
        self.clock.setStyleSheet(
            f"color:{txt}; font-size:{f(28)}px; font-weight:600;")
        self.date_lbl.setStyleSheet(
            f"color:{sub}; font-size:{f(16)}px; font-weight:500;")
        self.quote.setStyleSheet(
            f"color:{sub}; font-size:{f(17.5)}px; font-weight:500; line-height:170%;")
        self._render_quote()
        self.greeting.setStyleSheet(
            f"color:{txt}; font-size:{f(25)}px; font-weight:600;")
        # 白天是墨色字压在照片上，给一层白晕才不会被树叶吃进去
        if self._dark:
            for wd in (self.clock, self.date_lbl, self.quote, self.greeting):
                text_halo(wd, True, blur=10, alpha=150)
        else:
            # 白天有顶部白雾带托底，细笔画的日期和金句不再套白晕，
            # 那圈白会把 16px 的字边磨灰
            for wd in (self.clock, self.greeting):
                text_halo(wd, False, blur=6, alpha=88)
            for wd in (self.date_lbl, self.quote):
                wd.setGraphicsEffect(None)
        self.stats_fan.set_style(self._dark, s)
        gh = f(34); gr = min(f(17), max(6, gh // 2 - 1))
        self.gear_btn.setFixedSize(f(60), gh)
        self.gear_btn.setStyleSheet(f"""
            QPushButton {{
                background-color: {chip_bg};
                color: {txt}; font-size: {f(14)}px;
                border: 1px solid {chip_bd};
                border-radius: {gr}px;
            }}
            QPushButton:hover {{ background-color: {hover_bg}; }}
            QPushButton:focus {{ border:2px solid #d6b37a; }}
        """)
        sh = f(56); sr = min(f(28), max(8, sh // 2 - 1))
        self.start_btn.setFixedSize(f(260), sh)
        self.start_btn.setStyleSheet(f"""
            QPushButton {{
                background-color: #4f7cff; color: white;
                font-size: {f(18)}px; font-weight: 600;
                border-radius: {sr}px; border: none;
            }}
            QPushButton:hover {{ background-color: #6b93ff; }}
            QPushButton:focus {{ border:2px solid #d6b37a; }}
        """)
        bh = f(44); br = min(f(22), max(6, bh // 2 - 1))
        for b in (self.wrong_btn, self.sweep_btn, self.confuse_btn, self.lookup_btn):
            b.setFixedSize(f(172), bh)
        self.wrong_btn.setStyleSheet(f"""
            QPushButton {{
                background-color: {chip_bg}; color: {txt};
                font-size: {f(15)}px; font-weight: 500;
                border-radius: {br}px; border: 1px solid {chip_bd};
            }}
            QPushButton:hover {{ background-color: {hover_bg}; }}
            QPushButton:focus {{ border:2px solid #d6b37a; }}
        """)
        self.lookup_btn.setStyleSheet(f"""
            QPushButton {{
                background-color: {chip_bg}; color: {txt};
                font-size: {f(15)}px; font-weight: 500;
                border-radius: {br}px; border: 1px solid {chip_bd};
            }}
            QPushButton:hover {{ background-color: {hover_bg}; }}
            QPushButton:focus {{ border:2px solid #d6b37a; }}
        """)
        self.sweep_btn.setStyleSheet(f"""
            QPushButton {{
                background-color: {chip_bg}; color: {txt};
                font-size: {f(15)}px; font-weight: 500;
                border-radius: {br}px; border: 1px solid {chip_bd};
            }}
            QPushButton:hover {{ background-color: {hover_bg}; }}
            QPushButton:focus {{ border:2px solid #d6b37a; }}
        """)
        self.confuse_btn.setStyleSheet(f"""
            QPushButton {{
                background-color: {chip_bg}; color: {txt};
                font-size: {f(15)}px; font-weight: 500;
                border-radius: {br}px; border: 1px solid {chip_bd};
            }}
            QPushButton:hover {{ background-color: {hover_bg}; }}
            QPushButton:focus {{ border:2px solid #d6b37a; }}
        """)
        self._btn_pair.setSpacing(f(16))
        self._refresh_entry_icons("#9fb7ff" if self._dark else "#4f7cff", f(18))
        self._mid.setContentsMargins(f(30), f(26), f(30), f(22))
        # 左让出齿轮按钮的位置，避免和时钟贴在一起
        self._top.setContentsMargins(f(96), f(16) + TITLEBAR_H, f(30), 0)
        QTimer.singleShot(0, self._refresh_backdrop)

    def _refresh_entry_icons(self, color: str, size: int):
        if getattr(self, "_entry_icon_key", None) == (color, size):
            return
        self._entry_icon_key = (color, size)
        for btn, kind in ((self.wrong_btn, "bookmark"),
                          (self.sweep_btn, "layers"),
                          (self.confuse_btn, "swap"),
                          (self.lookup_btn, "search")):
            btn.setIcon(glyph_icon(kind, color, 18))
            btn.setIconSize(QSize(size, size))

    def _make_card(self, title: str, value: str) -> QWidget:
        w = QFrame()
        w.setStyleSheet("""
            QFrame { background-color: rgba(255,255,255,30);
                     border-radius: 14px; }
        """)
        w.setFixedSize(200, 110)
        lay = QVBoxLayout(w)
        lay.setContentsMargins(20, 15, 20, 15)
        t = QLabel(title)
        t.setStyleSheet("color:rgba(255,255,255,180); font-size:14px;")
        v = QLabel(value)
        v.setStyleSheet("color:white; font-size:30px; font-weight:700;")
        lay.addWidget(t)
        lay.addWidget(v)
        w._title_lbl = t
        w._value_lbl = v
        return w

    def _tick(self):
        now = datetime.datetime.now()
        self.clock.setText(now.strftime("%H:%M"))
        self.date_lbl.setText(now.strftime("%Y 年 %m 月 %d 日 · %A"))

    def set_stats(self, new_count: int, review_count: int, known_count: int,
                  wrong_count: int = 0, plan_total: int = 0, pct=None):
        self.stats_fan.set_values(new_count, review_count, known_count)
        self.stats_fan.set_hub("今日待学", new_count + review_count, pct)
        if new_count == 0 and review_count == 0:
            self.start_btn.setText("今日任务已完成 ✓")
        else:
            self.start_btn.setText("开始今日学习")
        if wrong_count > 0:
            self.wrong_btn.setText(f"错词本（{wrong_count}）")
        else:
            self.wrong_btn.setText("错词本")

    def set_motto(self, text: str):
        """主页标语随进度更换（文案由 home_motto 统一决定）"""
        if text and text != self.greeting.text():
            self.greeting.setText(text)

    def set_quote(self, text: str):
        """金句单独成块：加引号、作者另起一行压小压淡，
        这样一眼就能分清“名句”和上面那句标语"""
        self._quote_raw = text or ""
        self._render_quote()

    def _render_quote(self):
        raw = getattr(self, "_quote_raw", "")
        if not raw:
            self.quote.setText("")
            return
        body, sep, src = raw.partition("——")
        body, src = body.strip(), src.strip()
        if not body:
            self.quote.setText(raw)
            return
        html = f"“{body}”"
        if sep and src:
            s = getattr(self, "_ui_scale", 1.0)
            author_c = "rgba(255,255,255,150)" if self._dark else "rgba(20,32,52,148)"
            html += (f'<br/><span style="color:{author_c};'
                     f' font-size:{max(12, int(round(14.5 * s)))}px;'
                     f' font-weight:400;">—— {src}</span>')
        self.quote.setTextFormat(Qt.RichText)
        self.quote.setText(html)

    def _dismiss_hint(self):
        """键位提示显示过一次就收掉，并记住不再显示"""
        if not self.stats_fan._hint_on:
            return
        self.stats_fan.set_hint(False)
        self.hint_dismissed.emit()

    def keyPressEvent(self, event):
        """回车进入当前选中的那一项，左右键 / A、D 切换选中项"""
        key = event.key()
        self._dismiss_hint()
        if key in (Qt.Key_Return, Qt.Key_Enter):
            # 焦点在按钮上时，交给按钮自己（空格/回车都触发按钮）
            if isinstance(QApplication.focusWidget(), QAbstractButton):
                super().keyPressEvent(event)
                return
            self.enter_clicked.emit(int(self.stats_fan._active))
            event.accept()
            return
        if key in (Qt.Key_Left, Qt.Key_A):
            self.stats_fan.rotate_step(-1)
            event.accept()
            return
        if key in (Qt.Key_Right, Qt.Key_D):
            self.stats_fan.rotate_step(1)
            event.accept()
            return
        super().keyPressEvent(event)

    def set_background(self, pixmap: QPixmap):
        if not pixmap.isNull():
            self._bg_src = pixmap
            self._bg_blur = None
            self._bg_fit = None
            self._bg_fit_key = None
            self._lum = pixmap_luminance(pixmap)
            self._apply_bg()


# ============================================================
# 浏览模块：配图 + 认识 / 不认识
# ============================================================
class BrowsePage(QWidget):
    back_home = Signal()

    def __init__(self, settings: Settings, progress: ProgressStore, bank: WordBank,
                 parent=None):
        super().__init__(parent)
        self.settings = settings
        self.progress = progress
        self.bank = bank
        self._dark = True
        self._bg_src = None
        self._bg_blur = None
        self._lum = 128.0
        self._q = []
        self._total = 0
        self.keep = []
        self._on_done = None
        self.pos = 0
        self.known_n = 0
        self.unknown_n = 0
        self._busy = False
        self._exiting = False
        self._ui_scale = 1.0
        self._gaps = []
        self.setFocusPolicy(Qt.StrongFocus)
        self._build()
        self._init_audio()

    # ---------- 背景 ----------
    def set_background(self, pm: QPixmap):
        if pm.isNull():
            return
        self._bg_src = pm
        self._bg_blur = None
        self._lum = pixmap_luminance(pm)
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        w, h = self.width(), self.height()
        if self._bg_src is not None:
            p.drawPixmap(self.rect(), self._bg_src)
        else:
            p.fillRect(self.rect(), QColor("#151726" if self._dark else "#f3f6fc"))
        paint_veil(p, w, h, self._dark, self._lum)
        if self._bg_src is not None:
            # 底部渐隐，让下方文字和按钮从壁纸里“浮”出来，而不是压在卡片上
            g = QLinearGradient(0, h * 0.42, 0, h)
            if self._dark:
                g.setColorAt(0.0, QColor(4, 6, 14, 0))
                g.setColorAt(0.55, QColor(4, 6, 14, 96))
                g.setColorAt(1.0, QColor(4, 6, 14, 176))
            else:
                g.setColorAt(0.0, QColor(255, 255, 255, 0))
                g.setColorAt(0.55, QColor(252, 253, 255, 92))
                g.setColorAt(1.0, QColor(250, 252, 255, 152))
            p.fillRect(QRectF(0, h * 0.42, w, h * 0.58), g)
            if not self._dark:
                # 白天：不在中间压整条白雾，只在词块后面垫一团柔和的光，
                # 让暗色的词、音标、释义有一块干净的落点，照片本身仍然通透。
                # 垫多厚由这一块的实测亮度决定，换成明天的壁纸也自动适配
                zlum = zone_luminance(self._bg_src, 0.10, 0.26, 0.90, 0.66, 0.88)
                ga = guard_alpha(zlum, False, floor_a=64)
                rg = QRadialGradient(w * 0.5, h * 0.40, h * 0.46)
                rg.setColorAt(0.0, QColor(255, 255, 255, ga))
                rg.setColorAt(0.45, QColor(255, 255, 255, int(ga * 0.62)))
                rg.setColorAt(1.0, QColor(255, 255, 255, 0))
                p.fillRect(self.rect(), rg)
            # 顶部柔和渐隐，替代整条深色玻璃底板
            g = QLinearGradient(0, 0, 0, 148)
            if self._dark:
                g.setColorAt(0.0, QColor(4, 6, 14, 172))
                g.setColorAt(0.55, QColor(4, 6, 14, 62))
                g.setColorAt(1.0, QColor(4, 6, 14, 0))
            else:
                tl = zone_luminance(self._bg_src, 0.0, 0.0, 1.0, 0.11, 0.9)
                ta = guard_alpha(tl, False, floor_a=120)
                g.setColorAt(0.0, QColor(250, 252, 255, ta))
                g.setColorAt(0.55, QColor(250, 252, 255, int(ta * 0.36)))
                g.setColorAt(1.0, QColor(250, 252, 255, 0))
            p.fillRect(QRectF(0, 0, w, 148), g)
        p.end()

    # ---------- UI ----------
    def _gap(self, layout, px: int):
        sp = QWidget()
        sp.setFixedHeight(px)
        sp.setStyleSheet("background:transparent;")
        layout.addWidget(sp)
        self._gaps.append((sp, px))

    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        header = QWidget()
        header.setFixedHeight(64 + TITLEBAR_H)
        header.setStyleSheet("background:transparent;")
        hl = QHBoxLayout(header)
        hl.setContentsMargins(24, 16 + TITLEBAR_H, 24, 0)
        self.header = header
        self._header_lay = hl
        self.back_btn = QPushButton("← 返回")
        self.back_btn.setFixedSize(96, 38)
        self.back_btn.setCursor(Qt.PointingHandCursor)
        self.back_btn.clicked.connect(self._exit)
        hl.addWidget(self.back_btn)

        self.title = QLabel("今日浏览")
        self.title.setStyleSheet("font-size:24px; font-weight:700;")
        hl.addSpacing(18)
        hl.addWidget(self.title)
        self.sub_lbl = QLabel("第一步 · 先整体过一遍")
        self.sub_lbl.setStyleSheet("font-size:13px;")
        hl.addSpacing(10)
        hl.addWidget(self.sub_lbl)
        hl.addStretch()
        self.count_lbl = QLabel("")
        self.count_lbl.setStyleSheet("font-size:14px;")
        hl.addWidget(self.count_lbl)
        hl.addSpacing(16)
        self.restart_btn = QPushButton("跳过浏览 →")
        self.restart_btn.setFixedHeight(34)
        self.restart_btn.setCursor(Qt.PointingHandCursor)
        self.restart_btn.clicked.connect(self._skip)
        hl.addWidget(self.restart_btn)
        root.addWidget(header)

        self.bar = SlimProgress(dark=True)
        bar_wrap = QWidget()
        bar_wrap.setStyleSheet("background:transparent;")
        bl = QHBoxLayout(bar_wrap)
        bl.setContentsMargins(24, 0, 24, 0)
        bl.addWidget(self.bar)
        root.addWidget(bar_wrap)

        self.content = QWidget(self)
        self.content.setStyleSheet("background:transparent;")
        self.content.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        body = QVBoxLayout(self.content)
        body.setContentsMargins(40, 10, 40, 26)
        body.setSpacing(0)
        self._body = body
        body.addStretch()

        self.unit_lbl = QLabel("")
        self.unit_lbl.setAlignment(Qt.AlignCenter)
        body.addWidget(self.unit_lbl)
        # 单元名当标题用：跟单词之间空开，自己就顶到上面去了
        self._gap(body, 30)

        self.word_lbl = QLabel("")
        self.word_lbl.setAlignment(Qt.AlignCenter)
        self.word_lbl.setTextFormat(Qt.RichText)
        body.addWidget(self.word_lbl)
        self._gap(body, 18)

        self.phon_lbl = QLabel("")
        self.phon_lbl.setAlignment(Qt.AlignCenter)

        self.speak_btn = QPushButton("🔊 发音")
        self.speak_btn.setFixedSize(104, 34)
        self.speak_btn.setCursor(Qt.PointingHandCursor)
        self.speak_btn.setFocusPolicy(Qt.NoFocus)
        hint(self.speak_btn, "听发音")
        self.speak_btn.clicked.connect(self._play_audio)

        phon_row = QHBoxLayout()
        phon_row.setSpacing(8)
        phon_row.addStretch()
        phon_row.addWidget(self.phon_lbl)
        phon_row.addWidget(self.speak_btn)
        phon_row.addStretch()
        self._phon_row = phon_row
        body.addLayout(phon_row)
        self._gap(body, 10)

        self.def_lbl = QLabel("")
        self.def_lbl.setAlignment(Qt.AlignCenter)
        self.def_lbl.setWordWrap(True)
        body.addWidget(self.def_lbl)
        self._gap(body, 6)

        self.pos_lbl = QLabel("")
        self.pos_lbl.setAlignment(Qt.AlignCenter)
        body.addWidget(self.pos_lbl)

        self.ex_lbl = QLabel("")
        self.ex_lbl.setAlignment(Qt.AlignCenter)
        self.ex_lbl.setWordWrap(True)
        body.addWidget(self.ex_lbl)

        self._gap(body, 34)

        self.known_btn = QPushButton("不认识")
        self.known_btn.setFixedSize(180, 50)
        self.known_btn.setCursor(Qt.PointingHandCursor)
        self.known_btn.clicked.connect(lambda: self._vote(False))

        self.have_btn = QPushButton("认识")
        self.have_btn.setFixedSize(180, 50)
        self.have_btn.setCursor(Qt.PointingHandCursor)
        self.have_btn.clicked.connect(lambda: self._vote(True))

        row = QHBoxLayout()
        row.setSpacing(18)
        row.addStretch()
        row.addWidget(self.known_btn)
        row.addWidget(self.have_btn)
        row.addStretch()
        self._decision_row = row
        for b in (self.back_btn, self.restart_btn, self.known_btn, self.have_btn):
            b.setFocusPolicy(Qt.NoFocus)
        body.addLayout(row)
        self._gap(body, 10)

        self.hint_chip = QFrame()
        self.hint_chip.setObjectName("hintChip")
        hcl = QHBoxLayout(self.hint_chip)
        hcl.setContentsMargins(14, 4, 14, 4)
        self._hint_lay = hcl
        self.hint_lbl = QLabel("←/A 不认识   ·   →/D/Enter 认识   ·   P 发音   ·   S 跳过   ·   Esc 退出")
        self.hint_lbl.setAlignment(Qt.AlignCenter)
        hcl.addWidget(self.hint_lbl)
        body.addWidget(self.hint_chip, 0, Qt.AlignHCenter)

        self.feedback = QLabel("")
        self.feedback.setAlignment(Qt.AlignCenter)
        self.feedback.setFixedHeight(34)
        body.addWidget(self.feedback, 0, Qt.AlignHCenter)
        body.addStretch()

        # 中间内容限宽并整体居中，窗口再大也不会把内容拉散
        self.content.setMaximumWidth(1120)
        center_row = QHBoxLayout()
        center_row.setContentsMargins(0, 0, 0, 0)
        center_row.addStretch(1)
        center_row.addWidget(self.content, 12)
        center_row.addStretch(1)
        root.addLayout(center_row, 1)
        self._halo_targets = [self.unit_lbl, self.word_lbl, self.phon_lbl,
                              self.def_lbl, self.ex_lbl, self.hint_lbl]
        # 页面最下面那条音阶
        self.eq = EqualizerBar(self)
        root.addWidget(self.eq)
        self.apply_theme(True)

    def _apply_text_halo(self):
        # 白天：只有压在照片上的大词/寄语留一圈紧贴的白边；
        # 释义、例句、提示行本身就坐在底部白雾上，再套白晕只会把字洗淡
        soft = {id(self.unit_lbl): (6, 92), id(self.phon_lbl): (6, 82),
                id(self.word_lbl): (10, 108)}
        for wd in getattr(self, "_halo_targets", []):
            if self._dark:
                text_halo(wd, True)
            else:
                cfg = soft.get(id(wd))
                if cfg:
                    text_halo(wd, False, blur=cfg[0], alpha=cfg[1])
                else:
                    wd.setGraphicsEffect(None)

    def apply_theme(self, dark: bool):
        self._dark = dark
        s = getattr(self, "_ui_scale", 1.0)
        f = lambda v: max(1, int(round(v * s)))
        # 胶囊圆角：取半高向下取整，避免取整后 2*r > 高度被 Qt 画成方角
        pill = lambda h: max(1, f(h) // 2)
        self.setStyleSheet(
            f"BrowsePage {{ background:{'#151726' if dark else '#f3f6fc'}; }}")
        main_c = "#ffffff" if dark else "#222233"
        sub_c = "#9aa0b8" if dark else "#39414f"
        self.header.setFixedHeight(f(64) + TITLEBAR_H)
        self._header_lay.setContentsMargins(f(24), f(16) + TITLEBAR_H, f(24), 0)
        self.title.setStyleSheet(
            f"font-size:{f(24)}px; font-weight:700; color:{main_c}; background:transparent;")
        self.sub_lbl.setStyleSheet(
            f"font-size:{f(13)}px; color:{sub_c}; background:transparent;")
        self.count_lbl.setStyleSheet(
            f"font-size:{f(14)}px; color:{sub_c}; background:transparent;")
        # 圆角要严格小于半高：窗口放大后 f() 的取整会让 17*2 > 34，Qt 就直接画成方角
        hbtn = f(34)
        rbtn = max(1.0, hbtn / 2.0 - 0.8)
        self.restart_btn.setFixedHeight(hbtn)
        # 描边按钮在窗口放大后 Qt 会把圆角画丢，改成半透明填充胶囊，任何尺寸都是圆的
        self.restart_btn.setStyleSheet(
            f"QPushButton {{ background:{'rgba(255,255,255,14)' if dark else 'rgba(255,255,255,178)'};"
            f" color:{sub_c}; border:1px solid "
            f"{'rgba(255,255,255,46)' if dark else 'rgba(70,90,130,26)'};"
            f" border-radius:{rbtn}px; padding:0 {f(14)}px; font-size:{f(13)}px; }}"
            f"QPushButton:hover {{ background:{'rgba(255,255,255,34)' if dark else '#ffffff'};"
            f" color:{main_c}; }}")
        self.back_btn.setFixedSize(f(96), f(38))
        self.back_btn.setStyleSheet(
            f"QPushButton {{ background:{'rgba(255,255,255,25)' if dark else 'rgba(255,255,255,235)'};"
            f" color:{'white' if dark else '#223'}; border:1px solid "
            f"{'rgba(255,255,255,80)' if dark else 'rgba(80,100,140,40)'};"
            f" border-radius:{pill(38)}px; font-size:{f(14)}px; }}"
            f"QPushButton:hover {{ background:{'rgba(255,255,255,45)' if dark else '#ffffff'}; }}")
        self.bar.set_dark(dark)
        # 白天压在照片上，音标/单元这类小字也用墨色，靠字号而不是灰色拉层次
        fine_c = sub_c if dark else main_c
        self.unit_lbl.setStyleSheet(
            f"font-size:{f(21)}px; font-weight:700; letter-spacing:1.5px;"
            f" color:{fine_c}; background:transparent;")
        self.word_lbl.setStyleSheet(
            f"font-size:{f(72)}px; font-weight:700; color:{main_c}; background:transparent;")
        self.phon_lbl.setStyleSheet(
            f"font-size:{f(18)}px; font-weight:500; color:{fine_c}; background:transparent;")
        self.speak_btn.setFixedSize(f(104), f(34))
        self.speak_btn.setStyleSheet(
            f"QPushButton {{ background:{'rgba(79,124,255,42)' if dark else 'rgba(255,255,255,225)'};"
            f" color:{'#ffffff' if dark else '#3f6cf0'}; border:1px solid "
            f"{'rgba(120,155,255,155)' if dark else 'rgba(63,108,240,55)'};"
            f" border-radius:{pill(34)}px; font-size:{f(14)}px; font-weight:600; padding:0; }}"
            f"QPushButton:hover {{ background:{'rgba(79,124,255,72)' if dark else '#ffffff'}; }}")
        self.pos_lbl.setStyleSheet(
            f"font-size:{f(15)}px; color:#4f7cff; font-weight:600; background:transparent;")
        self.def_lbl.setStyleSheet(
            f"font-size:{f(24)}px; color:{main_c}; background:transparent;")
        self.ex_lbl.setStyleSheet(
            f"font-size:{f(14)}px; color:{sub_c}; background:transparent;")
        self.hint_lbl.setStyleSheet(
            f"font-size:{f(13)}px; font-weight:600;"
            " color:rgba(16,24,40,235); background:transparent;"
            if not dark else
            f"font-size:{f(13)}px; font-weight:600;"
            " color:rgba(235,240,255,235); background:transparent;")
        self.hint_chip.setStyleSheet(
            "QFrame#hintChip { background:transparent; border:none; }")
        self._hint_lay.setContentsMargins(f(14), f(4), f(14), f(4))
        if dark:
            self.known_btn.setStyleSheet(
                "QPushButton { background:rgba(20,22,36,150); color:#ff9b9f;"
                f" border:1px solid rgba(255,150,155,160); border-radius:{pill(50)}px;"
                f" font-size:{f(16)}px; font-weight:600; }}"
                "QPushButton:hover { background:rgba(224,106,110,45); }")
        else:
            self.known_btn.setStyleSheet(
                "QPushButton { background:rgba(255,255,255,225); color:#cf4b53;"
                f" border:1px solid rgba(207,75,83,110); border-radius:{pill(50)}px;"
                f" font-size:{f(16)}px; font-weight:600; }}"
                "QPushButton:hover { background:#ffffff; }")
        self.known_btn.setFixedSize(f(180), f(50))
        self.have_btn.setFixedSize(f(180), f(50))
        self.have_btn.setStyleSheet(
            "QPushButton { background:#2ecc71; color:white; border:none;"
            f" border-radius:{pill(50)}px; font-size:{f(16)}px; font-weight:600; }}"
            "QPushButton:hover { background:#45d885; }")
        self.feedback.setFixedHeight(f(34))
        self._body.setContentsMargins(f(40), f(10), f(40), f(26))
        self._phon_row.setSpacing(f(8))
        self._decision_row.setSpacing(f(18))
        for sp, base in self._gaps:
            sp.setFixedHeight(f(base))
        self.content.setMaximumWidth(f(1120))
        self._apply_text_halo()
        if hasattr(self, "eq"):
            self.eq.set_theme(dark)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._relayout()

    def _relayout(self):
        w, h = self.width(), self.height()
        if w < 50 or h < 50:
            return
        s = max(0.9, min(1.28, min(w / 1400.0, h / 900.0)))
        if abs(s - self._ui_scale) > 0.015:
            self._ui_scale = s
            self.apply_theme(self._dark)

    # ---------- 数据 ----------
    def set_bank(self, bank: WordBank):
        self.bank = bank

    def start_items(self, items: list, on_done=None, mode: str = "today",
                    offset: int = 0, grand: int = 0, on_step=None,
                    title: str = "", subtitle: str = ""):
        """把一批词做成沉浸式浏览
        mode="today"：今日学习第一步；mode="sweep"：全库按周刷一遍
        on_done(remaining_items)；on_step(已看过的累计数) 用来存断点
        """
        self.mode = mode
        self._on_step = on_step
        self._offset = int(offset)
        self._on_done = on_done
        self._q = list(items)
        self._total = len(self._q)
        self._grand = int(grand) or (self._offset + self._total)
        self.keep = []
        self.known_n = 0
        self.unknown_n = 0
        self.pos = 0
        self._busy = False
        self._exiting = False
        self._ended_early = False
        self.title.setText(title or ("全库浏览" if mode == "sweep" else "今日浏览"))
        self.sub_lbl.setText(subtitle or (
            "全库慢慢过一遍，认识的就跳过" if mode == "sweep"
            else "第一步 · 先整体过一遍"))
        self.restart_btn.setText("结束浏览 →" if mode == "sweep" else "跳过浏览 →")
        if not self._q:
            self._finish()
            return
        self.bar.setMaximum(max(1, self._grand))
        self.bar.setValue(self._offset)
        self._show_current()
        self.setFocus()

    def _show_current(self):
        if not self._q:
            self._finish()
            return
        kind, w = self._q[0]
        self.current = w
        self._busy = False
        self.eq.stop()
        self.feedback.setText("")
        self.feedback.setStyleSheet("background:transparent; border:none;")
        self.known_btn.setEnabled(True)
        self.have_btn.setEnabled(True)
        done = self._offset + (self._total - len(self._q)) + 1
        self.count_lbl.setText(f"{done} / {self._grand}     "
                               f"认识 {self.known_n} · 不认识 {self.unknown_n}")
        self.bar.setMaximum(max(1, self._grand))
        self.bar.setValue(done - 1)
        unit = w.get("_unit") or self.bank.unit_title(w["word"]) or ""
        self.unit_lbl.setText(("单元 · " + unit) if unit else "")
        self.unit_lbl.setVisible(bool(unit))
        self.word_lbl.setText(syllable_html(w["word"]))
        if self.settings.get("show_phonetic"):
            self.phon_lbl.setText(("音标 /%s/" % w.get("phonetic")) if w.get("phonetic") else "")
            self.phon_lbl.setVisible(bool(w.get("phonetic")))
        else:
            self.phon_lbl.hide()
        self.def_lbl.setText(w.get("definition", ""))
        self.pos_lbl.setText(w.get("pos", ""))
        self.pos_lbl.hide()  # 释义里已经带词性，避免重复
        self.ex_lbl.setText(("“" + w.get("example", "") + "”") if w.get("example") else "")
        self.ex_lbl.setVisible(bool(w.get("example")))
        self._play_audio()

    # ---------- 发音 ----------
    def _init_audio(self):
        from PySide6.QtMultimedia import QMediaDevices
        self.player = QMediaPlayer(self)
        self.audio_out = QAudioOutput(self)
        self.audio_out.setDevice(QMediaDevices.defaultAudioOutput())
        self.player.setAudioOutput(self.audio_out)
        self.audio_out.setVolume(1.0)
        self.player.errorOccurred.connect(
            lambda err, msg: on_audio_error(self, err, msg))

    def _play_audio(self):
        cur = getattr(self, "current", None)
        if not cur:
            return
        try:
            if sync_audio_device(self.audio_out):
                self.player.setAudioOutput(self.audio_out)
            accent = self.settings.get("accent")
            src, track = audio_source_and_track(cur["word"], accent)
            self.player.stop()
            self.player.setSource(QUrl.fromLocalFile(src) if src
                                  else QUrl(audio_url(cur["word"], accent)))
            self.player.play()
            self.eq.play_track(track, (len(track) * 30.0) if track else 1500)
            prepare_audio_env(cur["word"], accent)
        except Exception as _e:
            log.debug("忽略异常 L3621 <%s>: %s", "prepare_audio_env(cur[\"word\"], accent)", _e)

    # ---------- 交互 ----------
    def keyPressEvent(self, e):
        k = e.key()
        if k == Qt.Key_Escape:
            self._exit()
        elif k == Qt.Key_P:
            self._play_audio()
        elif k == Qt.Key_S:
            self._skip()
        elif k in (Qt.Key_Left, Qt.Key_A):
            self._vote(False)
        elif k in (Qt.Key_Right, Qt.Key_D, Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self._vote(True)
        else:
            super().keyPressEvent(e)
            return
        e.accept()

    def mousePressEvent(self, e):
        """只让键盘和下面的两个按钮决定，点卡片本身不投票，避免误触"""
        super().mousePressEvent(e)

    def _flash_feedback(self, ok: bool):
        """点完认识/不认识后的即时回执：做成有底色的胶囊，
        比原来一行小字更抓眼，又不会挡住词本身"""
        if getattr(self, "mode", "today") == "sweep":
            txt = ("✓ 认识 · 跳过" if ok else "× 不认识 · 待会进入拼写")
        else:
            txt = "✓ 认识" if ok else "× 不认识"
        if self._dark:
            if ok:
                fg, bg, bd = "#8ff5b6", "rgba(16,20,28,232)", "rgba(126,240,174,165)"
            else:
                fg, bg, bd = "#ffb0b4", "rgba(16,20,28,232)", "rgba(255,158,166,165)"
        else:
            if ok:
                fg, bg, bd = "#0a6b3c", "rgba(255,255,255,244)", "rgba(16,140,76,190)"
            else:
                fg, bg, bd = "#a8282f", "rgba(255,255,255,244)", "rgba(190,54,62,180)"
        self.feedback.setText(txt)
        self.feedback.setStyleSheet(
            f"QLabel {{ font-size:15px; font-weight:700; color:{fg};"
            f" background:{bg}; border:1px solid {bd};"
            " border-radius:17px; padding:0 18px; }}")
        f = QFont(self.feedback.font())
        f.setPixelSize(15)
        f.setBold(True)
        w = QFontMetrics(f).horizontalAdvance(txt) + 46
        self.feedback.setFixedWidth(min(520, w))

    def _vote(self, known: bool):
        if self._busy or not self._q:
            return
        self._busy = True
        kind, w = self._q.pop(0)
        try:
            if getattr(self, "mode", "today") == "sweep":
                self.progress.record_sweep(w["word"], known)
            else:
                self.progress.record_browse(w["word"], known)
        except Exception as _e:
            log.debug("忽略异常 L3684 <%s>: %s", "self.progress.record_browse(w[\"word\"], known)", _e)
        if known:
            self.known_n += 1
            if self.settings.get("show_sound"):
                play_correct()
        else:
            self.unknown_n += 1
            if self.settings.get("show_sound"):
                play_wrong()
        # 今日浏览：认识与否都进拼写——浏览只为先记住词义，
        # 认不认识不等于会拼，"认识"不能拿来免掉拼写这一关
        if getattr(self, "mode", "today") == "sweep":
            if not known:
                self.keep.append((kind, w))
        else:
            self.keep.append((kind, w))
        self._flash_feedback(known)
        self.known_btn.setEnabled(False)
        self.have_btn.setEnabled(False)

        self.pos += 1
        if getattr(self, "_on_step", None):
            try:
                self._on_step(self._offset + self._total - len(self._q))
            except Exception as _e:
                log.debug("忽略异常 L3709 <%s>: %s", "self._on_step(self._offset + self._total - len(self._q))", _e)
        QTimer.singleShot(520, self._flip_next)

    def _flip_next(self):
        """翻到下一张卡：随手一声轻点"""
        if self.settings.get("show_sound"):
            play_click()
        self._show_current()

    def _skip(self):
        """跳过前面的浏览：今日模式把剩下的词丢去拼写；
        全库模式只结束本轮，剩下的留到下次接着刷"""
        if self._exiting:
            return
        if getattr(self, "_on_step", None):
            try:
                self._on_step(self._offset + self._total - len(self._q))
            except Exception as _e:
                log.debug("忽略异常 L3727 <%s>: %s", "self._on_step(self._offset + self._total - len(self._q))", _e)
        if getattr(self, "mode", "today") == "sweep":
            self._ended_early = True
        else:
            self.keep.extend(self._q)
            self._ended_early = False
        self._q = []
        self._finish()

    def _finish(self):
        try:
            self.player.stop()
        except Exception as _e:
            log.debug("忽略异常 L3740 <%s>: %s", "self.player.stop()", _e)
        self._q = []
        cb = self._on_done
        self._on_done = None
        self._on_step = None
        if cb:
            cb(list(self.keep))
        else:
            self.back_home.emit()

    def _exit(self):
        if self._exiting:
            return
        self._exiting = True
        try:
            self.player.stop()
        except Exception as _e:
            log.debug("忽略异常 L3757 <%s>: %s", "self.player.stop()", _e)
        # 返回 = 取消今天这次学习，回主页
        if getattr(self, "_on_step", None):
            try:
                self._on_step(self._offset + self._total - len(self._q))
            except Exception as _e:
                log.debug("忽略异常 L3763 <%s>: %s", "self._on_step(self._offset + self._total - len(self._q))", _e)
        self._ended_early = True
        self._q = []
        self._on_done = None
        self._on_step = None
        self.back_home.emit()


# ============================================================
# 全库拼写（每周一遍，一直敲下去）
# ============================================================
class SweepSpellPage(QWidget):
    finished = Signal(dict)   # 整轮刷完，emit 统计
    back_home = Signal()

    def __init__(self, settings: Settings, bank: WordBank,
                 progress: ProgressStore, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.bank = bank
        self.progress = progress
        self.setObjectName("sweepSpellPage")
        self.setFocusPolicy(Qt.StrongFocus)

        self._dark = True
        self._bg_src = None
        self._bg_blur = None
        self._lum = 128.0

        self.words = []
        self._offset = 0
        self._grand = 0
        self._idx = 0
        self._on_pos = None
        self.current = None
        self._wrong_this = False
        self._wrong_recorded = False
        self._judging = False
        self._flashing = False
        self._letter_timer = None
        self._hold_timer = None       # 拼错后先停一拍（红绿对照），再开始闪答案
        self._wrong_typed = ""        # 这次拼错时敲的内容，答案闪色时用
        self._done_mode = False
        self._emitted = False
        self._exiting = False
        self._ok_n = 0
        self._bad_n = 0

        self._build()
        self._init_audio()
        self.apply_theme(True)
        self._sc_speak = QShortcut(QKeySequence("Ctrl+P"), self)
        self._sc_speak.setContext(Qt.WidgetWithChildrenShortcut)
        self._sc_speak.activated.connect(self._play_audio)

    # ---------- 背景 ----------
    def set_background(self, pm: QPixmap):
        if pm.isNull():
            return
        self._bg_src = pm
        self._bg_blur = None
        self._lum = pixmap_luminance(pm)
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        w, h = self.width(), self.height()
        if self._bg_src is not None:
            p.drawPixmap(self.rect(), self._bg_src)
        else:
            p.fillRect(self.rect(), QColor("#151726" if self._dark else "#f3f6fc"))
        paint_veil(p, w, h, self._dark, self._lum)
        if self._bg_src is not None:
            g = QLinearGradient(0, h * 0.46, 0, h)
            if self._dark:
                g.setColorAt(0.0, QColor(4, 6, 14, 0))
                g.setColorAt(0.5, QColor(4, 6, 14, 86))
                g.setColorAt(1.0, QColor(4, 6, 14, 150))
            else:
                g.setColorAt(0.0, QColor(255, 255, 255, 0))
                g.setColorAt(0.5, QColor(252, 253, 255, 70))
                g.setColorAt(1.0, QColor(250, 252, 255, 126))
            p.fillRect(QRectF(0, h * 0.46, w, h * 0.54), g)
            if not self._dark:
                # 拼写区的落点光，厚度同样按这块壁纸的亮度自动算
                zlum = zone_luminance(self._bg_src, 0.10, 0.24, 0.90, 0.66, 0.88)
                ga = guard_alpha(zlum, False, floor_a=52)
                rg = QRadialGradient(w * 0.5, h * 0.42, h * 0.50)
                rg.setColorAt(0.0, QColor(255, 255, 255, ga))
                rg.setColorAt(0.45, QColor(255, 255, 255, int(ga * 0.62)))
                rg.setColorAt(1.0, QColor(255, 255, 255, 0))
                p.fillRect(self.rect(), rg)
            # 顶部柔和渐隐，不压一条深色框
            g2 = QLinearGradient(0, 0, 0, 148)
            if self._dark:
                g2.setColorAt(0.0, QColor(4, 6, 14, 172))
                g2.setColorAt(0.55, QColor(4, 6, 14, 62))
                g2.setColorAt(1.0, QColor(4, 6, 14, 0))
            else:
                tl = zone_luminance(self._bg_src, 0.0, 0.0, 1.0, 0.11, 0.9)
                ta = guard_alpha(tl, False, floor_a=120)
                g2.setColorAt(0.0, QColor(250, 252, 255, ta))
                g2.setColorAt(0.55, QColor(250, 252, 255, int(ta * 0.36)))
                g2.setColorAt(1.0, QColor(250, 252, 255, 0))
            p.fillRect(QRectF(0, 0, w, 148), g2)
        p.end()

    # ---------- UI ----------
    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        header = QWidget()
        header.setFixedHeight(64 + TITLEBAR_H)
        header.setStyleSheet("background:transparent;")
        hl = QHBoxLayout(header)
        hl.setContentsMargins(24, 16 + TITLEBAR_H, 24, 0)

        self.back_btn = QPushButton("← 退出")
        self.back_btn.setFixedSize(92, 36)
        self.back_btn.setCursor(Qt.PointingHandCursor)
        self.back_btn.setFocusPolicy(Qt.NoFocus)
        self.back_btn.clicked.connect(self._exit)
        hl.addWidget(self.back_btn)

        self.title = QLabel("全库拼写")
        hl.addSpacing(18)
        hl.addWidget(self.title)

        self.sub_lbl = QLabel("一周一遍 · 看中文，一个接一个敲")
        hl.addSpacing(10)
        hl.addWidget(self.sub_lbl)
        hl.addStretch()

        self.count_lbl = QLabel("")
        hl.addWidget(self.count_lbl)
        root.addWidget(header)

        self.bar = SlimProgress(dark=True)
        self.bar_wrap = QWidget()
        self.bar_wrap.setStyleSheet("background:transparent;")
        bl = QHBoxLayout(self.bar_wrap)
        bl.setContentsMargins(24, 0, 24, 0)
        bl.addWidget(self.bar)
        root.addWidget(self.bar_wrap)

        self.content = QStackedWidget()
        self.content.setStyleSheet("background:transparent;")
        root.addWidget(self.content, 1)

        # ===== page 0：一个词接一个词 =====
        self.spell_view = QWidget()
        self.spell_view.setStyleSheet("background:transparent;")
        sv = QVBoxLayout(self.spell_view)
        sv.setContentsMargins(40, 8, 40, 24)
        sv.setSpacing(0)
        sv.addStretch(3)

        self.kicker = QLabel("")
        self.kicker.setAlignment(Qt.AlignCenter)
        self.kicker.hide()
        sv.addSpacing(0)

        self.def_lbl = QLabel("")
        self.def_lbl.setAlignment(Qt.AlignCenter)
        self.def_lbl.setWordWrap(True)
        self.def_lbl.setFixedWidth(1000)
        sv.addWidget(self.def_lbl, 0, Qt.AlignHCenter)
        sv.addSpacing(30)

        self.len_lbl = QLabel("")
        self.len_lbl.setAlignment(Qt.AlignCenter)
        self.len_lbl.hide()
        sv.addSpacing(0)

        self.slots = QLabel("")
        self.slots.setAlignment(Qt.AlignCenter)
        self.slots.setTextFormat(Qt.RichText)
        sv.addWidget(self.slots)
        sv.addSpacing(20)

        self.speak_btn = QPushButton("🔊 听发音")
        self.speak_btn.setFixedSize(126, 38)
        self.speak_btn.setCursor(Qt.PointingHandCursor)
        self.speak_btn.setFocusPolicy(Qt.NoFocus)
        self.speak_btn.clicked.connect(self._play_audio)
        sv.addWidget(self.speak_btn, 0, Qt.AlignHCenter)
        sv.addSpacing(20)

        self.status = QLabel("")
        self.status.setAlignment(Qt.AlignCenter)
        self.status.setFixedHeight(28)
        sv.addWidget(self.status)
        sv.addSpacing(8)

        self.hint_chip = QFrame()
        self.hint_chip.setObjectName("sweepChip")
        hcl = QHBoxLayout(self.hint_chip)
        hcl.setContentsMargins(14, 4, 14, 4)
        self.hint_lbl = QLabel("Enter 提交   ·   Ctrl+P 发音   ·   Esc 退出，位置自动保存")
        self.hint_lbl.setAlignment(Qt.AlignCenter)
        hcl.addWidget(self.hint_lbl)
        sv.addWidget(self.hint_chip, 0, Qt.AlignHCenter)
        sv.addStretch(4)

        self.input = QLineEdit()
        from PySide6.QtGui import QRegularExpressionValidator
        from PySide6.QtCore import QRegularExpression
        self.input.setValidator(
            QRegularExpressionValidator(QRegularExpression("[a-zA-Z\\-']*"), self.input))
        self.input.setAlignment(Qt.AlignCenter)
        self.input.setFixedSize(1, 1)
        self.input.returnPressed.connect(self._check_spell)
        self.input.textChanged.connect(self._sync_slots)
        self.input.installEventFilter(self)
        self.input.cursorPositionChanged.connect(lambda *_: self._render_slots(
            self.input.text(), self._input_state))
        sv.addWidget(self.input, 0, Qt.AlignHCenter)

        self.content.addWidget(self.spell_view)  # 0

        # ===== page 1：整轮刷完 =====
        self.done_view = QWidget()
        self.done_view.setStyleSheet("background:transparent;")
        dv = QVBoxLayout(self.done_view)
        dv.setContentsMargins(40, 40, 40, 40)
        dv.setAlignment(Qt.AlignCenter)
        dv.addStretch()

        self.done_mark = QLabel("✓")
        self.done_mark.setAlignment(Qt.AlignCenter)
        dv.addWidget(self.done_mark)
        dv.addSpacing(14)

        self.done_title = QLabel("这一轮全库拼写完成了")
        self.done_title.setAlignment(Qt.AlignCenter)
        dv.addWidget(self.done_title)
        dv.addSpacing(10)

        self.done_stat = QLabel("")
        self.done_stat.setAlignment(Qt.AlignCenter)
        dv.addWidget(self.done_stat)
        dv.addSpacing(30)

        self.done_btn = QPushButton("回主页")
        self.done_btn.setFixedSize(170, 46)
        self.done_btn.setCursor(Qt.PointingHandCursor)
        self.done_btn.setFocusPolicy(Qt.NoFocus)
        self.done_btn.clicked.connect(self.back_home.emit)
        dv.addWidget(self.done_btn, 0, Qt.AlignHCenter)
        dv.addSpacing(14)

        self.done_hint = QLabel("Enter 回主页")
        self.done_hint.setAlignment(Qt.AlignCenter)
        dv.addWidget(self.done_hint)
        dv.addStretch()
        self.content.addWidget(self.done_view)  # 1

        self._halo_targets = [self.def_lbl, self.done_mark, self.done_title,
                              self.hint_lbl, self.slots]
        # 页面最下面一条音阶
        self.eq = EqualizerBar(self)
        root.addWidget(self.eq)

    # ---------- 数据 ----------
    def set_bank(self, bank: WordBank):
        self.bank = bank

    def start_sweep(self, words: list, start: int = 0, on_pos=None):
        """words 为整库顺序；start 为断点；on_pos(已完成数) 每次落盘"""
        self.words = list(words)
        self._grand = len(self.words)
        self._offset = max(0, min(int(start), self._grand))
        self._idx = 0
        self._on_pos = on_pos
        self._ok_n = 0
        self._bad_n = 0
        self._done_mode = False
        self._emitted = False
        self._exiting = False
        self._wrong_this = False
        self._wrong_recorded = False
        self._judging = False
        self._stop_flash()
        self.content.setCurrentIndex(0)
        self.bar.setMaximum(max(1, self._grand))
        self.bar.setValue(self._offset)
        if self._offset >= self._grand:
            self._finish()
            return
        self._show_current()

    def _show_current(self):
        if self._idx >= self._grand - self._offset:
            self._finish()
            return
        w = self.words[self._offset + self._idx]
        self.current = w
        self._wrong_this = False
        self._wrong_recorded = False
        self._judging = False
        self._input_state = "normal"
        self._stop_flash()
        self.status.setText("")
        self.status.setStyleSheet("background:transparent;")

        defi = w.get("definition", "") or ""
        n = len(defi)
        self._def_size = 46 if n <= 16 else (40 if n <= 30 else 34)
        self.def_lbl.setText(defi)
        self._style_def()

        unit = w.get("_unit") or self.bank.unit_title(w["word"]) or ""
        self.kicker.setText(("单元 · " + unit) if unit else "全库顺序")

        self.len_lbl.setText(f"{len(w['word'])} 个字母 · 看中文敲英文")
        self.slots.setStyleSheet("font-size:34px; font-weight:600; background:transparent;")
        self._render_slots("", "normal")

        self.input.clear()
        self.input.setMaxLength(len(w["word"]))
        self.input.setEnabled(True)
        self._make_input_invisible()
        self.input.setFocus()

        done = self._offset + self._idx + 1
        self.count_lbl.setText(f"{done} / {self._grand}")
        self.bar.setValue(done - 1)
        self._apply_theme_colors()

    def _make_input_invisible(self):
        self.input.setStyleSheet(
            "QLineEdit { background:transparent; border:none; color:transparent;"
            " padding:0; margin:0; }")
        from PySide6.QtGui import QPalette, QColor
        pal = self.input.palette()
        transparent = QColor(0, 0, 0, 0)
        pal.setColor(QPalette.Text, transparent)
        pal.setColor(QPalette.PlaceholderText, transparent)
        self.input.setPalette(pal)

    # ---------- 横线 ----------
    def _render_slots(self, typed: str, state: str = "normal"):
        if not self.current:
            return
        target = self.current["word"].lower()
        n = len(target)
        cursor = self.input.cursorPosition()
        if state == "ok":
            base = accent = "#2ecc71"
        elif state == "bad":
            base = accent = "#ff6b6b"
        elif self._dark:
            base, accent = "#ffffff", "#6b93ff"
        else:
            base, accent = "#1a1a2e", "#4f7cff"
        parts = []
        for i in range(n):
            ch = typed[i] if i < len(typed) else "▁"
            if state == "bad":
                # 逐字母判对错：位置对且字母相同 → 绿；敲错的字母 → 红；
                # 没敲到的位置（下划线）也标红，表示这里缺字母
                if i < len(typed):
                    c = "#2ecc71" if typed[i].lower() == target[i] else "#ff6b6b"
                else:
                    c = "#ff6b6b"
            else:
                c = accent if i == cursor else base
            parts.append(f'<span style="color:{c}; font-weight:700;">{ch}</span>')
        self.slots.setText("&nbsp;&nbsp;".join(parts))

    def eventFilter(self, obj, ev):
        """拼写输入框：按什么键都来一声键击（字母、退格、方向键都算）"""
        if obj is self.input and ev.type() == QEvent.KeyPress:
            if self.settings.get("show_sound") and ev.key() not in (
                    Qt.Key_Shift, Qt.Key_Control, Qt.Key_Alt, Qt.Key_Meta,
                    Qt.Key_CapsLock, Qt.Key_NumLock):
                play_tick()
                try:
                    self.eq.pulse_key()
                except Exception as _e:
                    log.debug("忽略异常 L4146 <%s>: %s", "self.eq.pulse_key()", _e)
        return super().eventFilter(obj, ev)

    def _sync_slots(self, text: str):
        if not self.current:
            return
        if self._flashing and text.strip():
            self._stop_flash()
            self._input_state = "normal"
            self._judging = False
            self._set_status("再敲一次", "mid")
        if self._flashing:
            return
        self._render_slots(text, self._input_state)
        if (self.settings.get("auto_submit") is not False and self.input.isEnabled()
                and len(text) == len(self.current["word"])):
            QTimer.singleShot(0, self._check_spell)

    def _set_status(self, text: str, kind: str = "mid"):
        if self._dark:
            c = {"ok": "#2ecc71", "bad": "#ff8d8d", "mid": "#f0b45c"}.get(kind, "#9aa0b8")
        else:
            c = {"ok": "#1f9d55", "bad": "#c0392b", "mid": "#a8681a"}.get(kind, "#2b3445")
        self.status.setText(text)
        self.status.setStyleSheet(
            f"color:{c}; font-size:16px; font-weight:600; background:transparent;")

    # ---------- 判定 ----------
    def _check_spell(self):
        # 判定锁超过 1.5 秒没解开，说明中途出岔子了，直接放行，别让整页死住
        if self._judging and time.time() - getattr(self, "_judge_ts", 0.0) > 1.5:
            self._judging = False
        if self._done_mode or not self.current or self._judging:
            return
        if not self.input.isEnabled():
            return
        typed = self.input.text().strip().lower()
        if not typed:
            if self._wrong_this:
                self._advance()      # 看过答案后空回车 = 跳过
            else:
                # 空提交 = 不会：直接把答案亮出来，不用先随便敲个字母
                self._on_wrong()
            return
        if typed == self.current["word"].strip().lower():
            self._on_correct()
        else:
            self._on_wrong()

    def _on_correct(self):
        self._judging = True
        self._judge_ts = time.time()
        if self.settings.get("show_sound"):
            play_correct()
        self._input_state = "ok"
        self._render_slots(self.input.text(), "ok")
        self.input.setEnabled(False)
        if not self._wrong_this:
            try:
                self.progress.record_sweep(self.current["word"], True)
            except Exception as _e:
                log.debug("忽略异常 L4207 <%s>: %s", "self.progress.record_sweep(self.current[\"word\"], True)", _e)
            self._ok_n += 1
            self._set_status("✓ 正确", "ok")
        else:
            self._set_status("✓ 这次对了，下一词", "ok")
        QTimer.singleShot(380, self._advance)

    def _on_wrong(self):
        self._judging = True
        self._judge_ts = time.time()
        if self.settings.get("show_sound"):
            play_wrong()
        typed = self.input.text().strip().lower()
        self._wrong_typed = typed
        self._stop_flash()
        self._input_state = "bad"
        self._render_slots(typed, "bad")   # 逐字母：对的位置绿、错的字母红
        self._set_status("✗ 不对，答案给你看一眼", "bad")
        if self.settings.get("show_animation"):
            self._shake()
        if not self._wrong_recorded:
            self._wrong_recorded = True
            if not self._wrong_this:
                self._bad_n += 1
            self._wrong_this = True
            try:
                self.progress.record_sweep(self.current["word"], False)
                self.progress.save()
            except Exception as _e:
                log.debug("忽略异常 L4236 <%s>: %s", "self.progress.save()", _e)
        self.input.setEnabled(True)
        # 清空输入但不发信号，保留红绿对照让用户看清楚错在哪；停一拍再逐字母闪答案
        self.input.blockSignals(True)
        self.input.clear()
        self.input.blockSignals(False)
        self.input.setFocus()
        if typed:
            self._flashing = True          # 停留期间敲字母会立刻停表、回到正常重敲
            self._shown = 0
            self._hold_timer = QTimer(self)
            self._hold_timer.setSingleShot(True)
            self._hold_timer.timeout.connect(self._flash_answer)
            self._hold_timer.start(650)
        else:
            self._flash_answer()

    def _flash_answer(self):
        word = self.current["word"]
        self._flashing = True
        self._shown = 0
        self._render_slots("", "normal")
        if self._letter_timer is not None:
            try:
                self._letter_timer.stop()
            except Exception as _e:
                log.debug("忽略异常 L4262 <%s>: %s", "self._letter_timer.stop()", _e)
        self._letter_timer = QTimer(self)
        self._letter_timer.timeout.connect(lambda: self._reveal(word))
        self._letter_timer.start(170)

    def _reveal(self, word: str):
        if not self._flashing:
            return
        self._shown += 1
        blank = "#ffffff" if self._dark else "#1a1a2e"
        target = word.lower()
        typed = (self._wrong_typed or "").lower()
        parts = []
        for i in range(len(word)):
            if i < self._shown:
                # 刚才敲对的位置保持绿色；敲错的位置用红色亮出正确字母
                if i < len(typed) and typed[i] == target[i]:
                    c = "#2ecc71"
                else:
                    c = "#ff6b6b"
                parts.append(f'<span style="color:{c}; font-weight:700;">{word[i]}</span>')
            else:
                parts.append(f'<span style="color:{blank}; font-weight:700;">▁</span>')
        self.slots.setText("&nbsp;&nbsp;".join(parts))
        if self._shown >= len(word):
            self._letter_timer.stop()
            self._flashing = False
            self._judging = False      # 看完答案后允许重敲或空回车跳过
            self._input_state = "normal"   # 重敲时按普通颜色显示
            self._set_status("照着再敲一次，或按 Enter 跳过", "mid")

    def _stop_flash(self):
        self._flashing = False
        for t in (self._letter_timer, getattr(self, "_hold_timer", None)):
            if t is not None:
                try:
                    t.stop()
                except Exception as _e:
                    log.debug("忽略异常 L4300 <%s>: %s", "t.stop()", _e)

    def _shake(self):
        try:
            self._shake_anim = QPropertyAnimation(self.spell_view, b"pos")
            start = self.spell_view.pos()
            a = self._shake_anim
            a.setDuration(260)
            a.setStartValue(start)
            a.setKeyValueAt(0.25, start + QPoint(-10, 0))
            a.setKeyValueAt(0.5, start + QPoint(10, 0))
            a.setKeyValueAt(0.75, start + QPoint(-5, 0))
            a.setEndValue(start)
            a.start()
        except Exception as _e:
            log.debug("忽略异常 L4315 <%s>: %s", "a.start()", _e)

    def _advance(self):
        self._stop_flash()
        self._judging = False
        self._idx += 1
        completed = self._offset + self._idx
        if self._on_pos:
            try:
                self._on_pos(completed)
            except Exception as _e:
                log.debug("忽略异常 L4326 <%s>: %s", "self._on_pos(completed)", _e)
        if completed >= self._grand:
            self._finish()
        else:
            self._show_current()

    def _finish(self):
        if self._emitted:
            return
        self._emitted = True
        self._done_mode = True
        self._save_pos()
        self.count_lbl.setText(f"{self._grand} / {self._grand}")
        self.bar.setValue(self._grand)
        self.done_stat.setText(
            f"{self._grand} 个词 · 本次刷了 {self._ok_n + self._bad_n} 个"
            f"（一次就对 {self._ok_n} · 不认识 {self._bad_n}）")
        self.content.setCurrentIndex(1)
        self.setFocus()
        self.finished.emit({"total": self._grand, "ok": self._ok_n,
                            "bad": self._bad_n})
        if self.settings.get("show_sound"):
            play_finish()

    def _save_pos(self):
        if self._on_pos:
            try:
                self._on_pos(self._offset + min(self._idx, self._grand - self._offset))
            except Exception as _e:
                log.debug("忽略异常 L4355 <%s>: %s", "self._on_pos(self._offset + min(self._idx, self._grand - self._offset))", _e)

    def _exit(self):
        if self._exiting:
            return
        self._exiting = True
        self._save_pos()
        self.back_home.emit()

    # ---------- 键盘 ----------
    def keyPressEvent(self, e):
        if self._done_mode:
            if e.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space, Qt.Key_Escape):
                self.back_home.emit()
                e.accept()
                return
        if e.key() == Qt.Key_Escape:
            self._exit()
            e.accept()
            return
        # 焦点被按钮抢走时，敲进来的字母也要能落进输入框
        txt = e.text()
        if (not self._done_mode and self.current and self.input.isEnabled()
                and txt and txt.isprintable()
                and not (e.modifiers() & (Qt.ControlModifier | Qt.AltModifier))):
            self.input.setFocus()
            self.input.insert(txt)
            e.accept()
            return
        super().keyPressEvent(e)

    def mousePressEvent(self, e):
        super().mousePressEvent(e)
        if not self._done_mode and self.input.isEnabled():
            self.input.setFocus()

    def resizeEvent(self, e):
        super().resizeEvent(e)

    # ---------- 音频 ----------
    def _init_audio(self):
        from PySide6.QtMultimedia import QMediaDevices
        self.player = QMediaPlayer(self)
        self.audio_out = QAudioOutput(self)
        self.audio_out.setDevice(QMediaDevices.defaultAudioOutput())
        self.player.setAudioOutput(self.audio_out)
        self.audio_out.setVolume(1.0)
        self.player.playbackStateChanged.connect(self._on_player_state)
        self.player.errorOccurred.connect(
            lambda err, msg: on_audio_error(self, err, msg))

    def _on_player_state(self, state):
        if state == QMediaPlayer.PlaybackState.StoppedState:
            self.speak_btn.setText("🔊 听发音")

    def _play_audio(self):
        if not self.current:
            return
        try:
            if sync_audio_device(self.audio_out):
                self.player.setAudioOutput(self.audio_out)
            accent = self.settings.get("accent")
            src, track = audio_source_and_track(self.current["word"], accent)
            self.player.stop()
            self.player.setSource(QUrl.fromLocalFile(src) if src
                                  else QUrl(audio_url(self.current["word"], accent)))
            self.player.play()
            self.eq.play_track(track, (len(track) * 30.0) if track else 1500)
            prepare_audio_env(self.current["word"], accent)
            self.speak_btn.setText("🔊 播放中…")
            QTimer.singleShot(2500, lambda: self.speak_btn.setText("🔊 听发音"))
        except Exception as _e:
            log.debug("忽略异常 L4425 <%s>: %s", "QTimer.singleShot(2500, lambda: self.speak_btn.setText(\"🔊 听发音\"))", _e)

    # ---------- 主题 ----------
    def _style_def(self):
        main_c = "#ffffff" if self._dark else "#222233"
        self.def_lbl.setStyleSheet(
            f"color:{main_c}; background:transparent;")
        f = QFont(self.def_lbl.font())
        f.setPixelSize(getattr(self, "_def_size", 46))
        f.setWeight(QFont.Bold)
        self.def_lbl.setFont(f)
        fm = QFontMetrics(f)
        text = self.def_lbl.text()
        maxw = 1000
        rect = fm.boundingRect(QRect(0, 0, maxw, 10000),
                              Qt.TextWordWrap | Qt.AlignHCenter, text)
        self.def_lbl.setFixedHeight(max(rect.height() + 10, f.pixelSize() + 8))

    def _apply_theme_colors(self):
        dark = self._dark
        main_c = "#ffffff" if dark else "#222233"
        sub_c = "#cfd3e2" if dark else "#2b3445"
        self.title.setStyleSheet(
            f"font-size:22px; font-weight:700; color:{main_c}; background:transparent;")
        self.sub_lbl.setStyleSheet(
            f"font-size:12px; color:{sub_c}; background:transparent;")
        self.count_lbl.setStyleSheet(
            f"font-size:14px; color:{sub_c}; background:transparent;")
        self.back_btn.setStyleSheet(
            f"QPushButton {{ background:{'rgba(255,255,255,25)' if dark else 'rgba(255,255,255,235)'};"
            f" color:{'white' if dark else '#223'}; border:1px solid "
            f"{'rgba(255,255,255,80)' if dark else 'rgba(80,100,140,40)'};"
            " border-radius:18px; font-size:13px; }"
            f"QPushButton:hover {{ background:{'rgba(255,255,255,48)' if dark else '#ffffff'}; }}")
        self.bar.set_dark(dark)
        self.kicker.setStyleSheet(
            f"font-size:14px; color:{sub_c}; background:transparent;")
        self._style_def()
        self.len_lbl.setStyleSheet(
            f"font-size:13px; color:{sub_c}; background:transparent;")
        self.slots.setStyleSheet("font-size:34px; font-weight:600; background:transparent;")
        self.speak_btn.setStyleSheet(
            f"QPushButton {{ background:{'rgba(255,255,255,26)' if dark else 'rgba(255,255,255,225)'};"
            f" color:{'white' if dark else '#3f6cf0'}; border:1px solid "
            f"{'rgba(255,255,255,70)' if dark else 'rgba(63,108,240,55)'};"
            " border-radius:19px; font-size:13px; }"
            f"QPushButton:hover {{ background:{'rgba(255,255,255,48)' if dark else '#ffffff'}; }}")
        self.hint_chip.setStyleSheet(
            "QFrame#sweepChip { background:transparent; border:none; }")
        self.hint_lbl.setStyleSheet(
            "font-size:13px; font-weight:600;"
            f" color:{'rgba(235,240,255,235)' if dark else 'rgba(16,24,40,235)'};"
            " background:transparent;")
        self.done_mark.setStyleSheet(
            "font-size:76px; font-weight:700; color:#2ecc71; background:transparent;")
        self.done_title.setStyleSheet(
            f"font-size:38px; font-weight:700; color:{main_c}; background:transparent;")
        self.done_stat.setStyleSheet(
            f"font-size:16px; color:{sub_c}; background:transparent;")
        self.done_hint.setStyleSheet(
            f"font-size:12px; color:{sub_c}; background:transparent;")
        self.done_btn.setStyleSheet(
            "QPushButton { background:#4f7cff; color:white; border:none;"
            " border-radius:23px; font-size:15px; font-weight:600; }"
            "QPushButton:hover { background:#6b93ff; }")
        for wd in self._halo_targets:
            if dark:
                text_halo(wd, True)
            else:
                # 白天白壁纸上加白色光晕会把相邻的小字一起洗淡，直接去掉
                wd.setGraphicsEffect(None)

    def apply_theme(self, dark: bool):
        self._dark = dark
        self._apply_theme_colors()
        if hasattr(self, "eq"):
            self.eq.set_theme(dark)
        self.update()


# ============================================================
# 形近词训练页（独立功能：看释义，从几个形近拼写里挑出对的）
# ============================================================
class ConfuseCard(QFrame):
    """一张选项卡：拼写在上，答完才露出它自己的释义"""

    clicked = Signal(int)

    def __init__(self, idx: int, parent=None):
        super().__init__(parent)
        self._idx = idx
        self._state = "normal"    # normal / right / wrong / dim
        self._hover = False
        self._dark = True
        self.setFixedSize(424, 98)
        self.setCursor(Qt.PointingHandCursor)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 11, 16, 11)
        lay.setSpacing(3)
        self.word_lbl = QLabel("")
        self.word_lbl.setAlignment(Qt.AlignCenter)
        self.def_lbl = QLabel("")
        self.def_lbl.setAlignment(Qt.AlignCenter)
        self.def_lbl.hide()
        # 单词占满上半格：答完露出释义时，它不会被挤成偏上一行
        lay.addWidget(self.word_lbl, 1)
        lay.addWidget(self.def_lbl)

        # 左上角小小一枚键位角标（a / s / d / f），不看提示也知道按哪个
        self.key_lbl = QLabel("", self)
        self.key_lbl.setAlignment(Qt.AlignCenter)
        self.key_lbl.setFixedSize(22, 22)
        self.key_lbl.setGeometry(17, 13, 22, 22)
        self.apply_theme(True)

    def set_key(self, letter: str):
        self.key_lbl.setText(letter)

    # ---------- 外观 ----------
    def apply_theme(self, dark: bool):
        self._dark = bool(dark)
        main_c = "#ffffff" if dark else "#1f2733"
        sub_c = "rgba(232,238,250,225)" if dark else "rgba(32,44,66,215)"
        self.word_lbl.setStyleSheet(
            f"font-size:23px; font-weight:600; color:{main_c}; background:transparent;")
        self.def_lbl.setStyleSheet(
            f"font-size:14px; color:{sub_c}; background:transparent;")
        if dark:
            self.key_lbl.setStyleSheet(
                "font-size:12px; font-weight:700; color:rgba(238,243,255,215);"
                " background:rgba(255,255,255,46); border-radius:11px;")
        else:
            self.key_lbl.setStyleSheet(
                "font-size:12px; font-weight:700; color:rgba(30,44,66,215);"
                " background:rgba(70,92,130,34); border-radius:11px;")
        self.update()

    def set_word(self, text: str):
        self.word_lbl.setText(text)

    def set_def(self, text: str):
        self.def_lbl.setText(text)
        self.def_lbl.setVisible(bool(text))

    def set_state(self, state: str):
        self._state = state
        self.update()

    def enterEvent(self, e):
        self._hover = True
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover = False
        self.update()
        super().leaveEvent(e)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit(self._idx)
        super().mouseReleaseEvent(e)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        dark = self._dark
        r = QRectF(self.rect()).adjusted(0.7, 0.7, -0.7, -0.7)
        if self._state == "right":
            if dark:
                fill, edge = QColor(46, 204, 113, 52), QColor("#2ecc71")
            else:
                # 白天壁纸再亮也要压得住字，对错的底色都做实一点
                fill, edge = QColor(226, 249, 236, 250), QColor("#22a866")
        elif self._state == "wrong":
            if dark:
                fill, edge = QColor(231, 76, 60, 48), QColor("#e74c3c")
            else:
                fill, edge = QColor(255, 231, 227, 250), QColor("#d9463a")
        elif self._state == "dim":
            if dark:
                fill, edge = QColor(255, 255, 255, 14), QColor(255, 255, 255, 58)
            else:
                fill, edge = QColor(246, 248, 252, 238), QColor(70, 92, 130, 74)
        else:
            if dark:
                fill, edge = QColor(255, 255, 255, 30), QColor(255, 255, 255, 88)
            else:
                fill, edge = QColor(255, 255, 255, 252), QColor(70, 92, 130, 128)
        if self._hover and self._state == "normal":
            fill = QColor(255, 255, 255, 50 if dark else 255)
            edge = QColor("#7fa4ff")
        p.setPen(QPen(edge, 1.5))
        p.setBrush(fill)
        p.drawRoundedRect(r, 16, 16)
        p.end()
        super().paintEvent(e)


class ConfusePage(QWidget):
    """形近词训练：给中文释义，四个拼写里挑对的那个；
    答完每个选项都亮出自己的释义，错的词顺手进错词本"""

    back_home = Signal()

    ROUND = 12
    # 四张卡对应四个字母：a 左上 / s 右上 / d 左下 / f 右下，左手不用离开主键区
    KEYS = ("a", "s", "d", "f")

    def __init__(self, settings: Settings, bank: WordBank,
                 progress: ProgressStore, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.bank = bank
        self.progress = progress
        self.setObjectName("confusePage")
        self.setFocusPolicy(Qt.StrongFocus)

        self._dark = True
        self._bg_src = None
        self._bg_blur = None
        self._lum = 128.0

        self.items = []
        self._idx = 0
        self._answered = False
        self._right = 0
        self._wrong = 0
        self._recent = set()

        self._build()
        self._init_audio()
        self.apply_theme(True)
        # 全程键盘：Ctrl+P 听发音，和拼写页一个手感
        self._sc_speak = QShortcut(QKeySequence("Ctrl+P"), self)
        self._sc_speak.setContext(Qt.WidgetWithChildrenShortcut)
        self._sc_speak.activated.connect(self._play_audio)

    # ---------- 背景 ----------
    def set_background(self, pm: QPixmap):
        if pm.isNull():
            return
        self._bg_src = pm
        self._bg_blur = None
        self._lum = pixmap_luminance(pm)
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        w, h = self.width(), self.height()
        if self._bg_src is not None:
            p.drawPixmap(self.rect(), self._bg_src)
        else:
            p.fillRect(self.rect(), QColor("#151726" if self._dark else "#f3f6fc"))
        paint_veil(p, w, h, self._dark, self._lum)
        if self._bg_src is not None:
            g = QLinearGradient(0, h * 0.46, 0, h)
            if self._dark:
                g.setColorAt(0.0, QColor(4, 6, 14, 0))
                g.setColorAt(0.5, QColor(4, 6, 14, 86))
                g.setColorAt(1.0, QColor(4, 6, 14, 150))
            else:
                g.setColorAt(0.0, QColor(255, 255, 255, 0))
                g.setColorAt(0.5, QColor(252, 253, 255, 70))
                g.setColorAt(1.0, QColor(250, 252, 255, 126))
            p.fillRect(QRectF(0, h * 0.46, w, h * 0.54), g)
            g2 = QLinearGradient(0, 0, 0, 148)
            if self._dark:
                g2.setColorAt(0.0, QColor(4, 6, 14, 172))
                g2.setColorAt(0.55, QColor(4, 6, 14, 62))
                g2.setColorAt(1.0, QColor(4, 6, 14, 0))
            else:
                tl = zone_luminance(self._bg_src, 0.0, 0.0, 1.0, 0.11, 0.9)
                ta = guard_alpha(tl, False, floor_a=120)
                g2.setColorAt(0.0, QColor(250, 252, 255, ta))
                g2.setColorAt(0.55, QColor(250, 252, 255, int(ta * 0.36)))
                g2.setColorAt(1.0, QColor(250, 252, 255, 0))
            p.fillRect(QRectF(0, 0, w, 148), g2)
        p.end()

    # ---------- UI ----------
    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        header = QWidget()
        header.setFixedHeight(64 + TITLEBAR_H)
        header.setStyleSheet("background:transparent;")
        hl = QHBoxLayout(header)
        hl.setContentsMargins(24, 16 + TITLEBAR_H, 24, 0)

        self.back_btn = QPushButton("← 退出")
        self.back_btn.setFixedSize(92, 36)
        self.back_btn.setCursor(Qt.PointingHandCursor)
        self.back_btn.setFocusPolicy(Qt.NoFocus)
        self.back_btn.clicked.connect(self._exit)
        hl.addWidget(self.back_btn)

        self.title = QLabel("形近词")
        hl.addSpacing(18)
        hl.addWidget(self.title)

        self.sub_lbl = QLabel("看释义 · 从长得像的几个拼写里挑对")
        hl.addSpacing(10)
        hl.addWidget(self.sub_lbl)
        hl.addStretch()

        self.count_lbl = QLabel("")
        hl.addWidget(self.count_lbl)
        root.addWidget(header)

        self.bar = SlimProgress(dark=True)
        bar_wrap = QWidget()
        bar_wrap.setStyleSheet("background:transparent;")
        bl = QHBoxLayout(bar_wrap)
        bl.setContentsMargins(24, 0, 24, 0)
        bl.addWidget(self.bar)
        root.addWidget(bar_wrap)

        self.content = QStackedWidget()
        self.content.setStyleSheet("background:transparent;")
        root.addWidget(self.content, 1)

        # ===== page 0：一道一道挑 =====
        self.quiz_view = QWidget()
        self.quiz_view.setStyleSheet("background:transparent;")
        qv = QVBoxLayout(self.quiz_view)
        qv.setContentsMargins(40, 12, 40, 30)
        qv.setSpacing(0)
        qv.addStretch(3)

        self.def_lbl = QLabel("")
        self.def_lbl.setAlignment(Qt.AlignCenter)
        self.def_lbl.setWordWrap(True)
        self.def_lbl.setFixedWidth(980)
        qv.addWidget(self.def_lbl, 0, Qt.AlignHCenter)
        qv.addSpacing(30)

        grid = QGridLayout()
        grid.setSpacing(14)
        self.cards = []
        for i in range(4):
            card = ConfuseCard(i)
            card.set_key(self.KEYS[i])
            card.clicked.connect(self._choose)
            self.cards.append(card)
            grid.addWidget(card, i // 2, i % 2)
        grid.setAlignment(Qt.AlignHCenter)
        qv.addLayout(grid)
        qv.addSpacing(22)

        self.status = QLabel("A S D F 选 · Enter 下一题 · Ctrl+P 发音")
        self.status.setAlignment(Qt.AlignCenter)
        self.status.setFixedHeight(30)
        qv.addWidget(self.status)
        qv.addStretch(2)

        btns = QHBoxLayout()
        btns.setSpacing(16)
        btns.addStretch()
        self.speak_btn = QPushButton("🔊 听发音")
        self.speak_btn.setFixedSize(122, 38)
        self.speak_btn.setCursor(Qt.PointingHandCursor)
        self.speak_btn.setFocusPolicy(Qt.NoFocus)
        self.speak_btn.setEnabled(False)
        self.speak_btn.clicked.connect(self._play_audio)
        btns.addWidget(self.speak_btn)

        self.next_btn = QPushButton("下一题 →")
        self.next_btn.setFixedSize(122, 38)
        self.next_btn.setCursor(Qt.PointingHandCursor)
        self.next_btn.setFocusPolicy(Qt.NoFocus)
        self.next_btn.setEnabled(False)
        self.next_btn.clicked.connect(self._next)
        btns.addWidget(self.next_btn)
        btns.addStretch()
        qv.addLayout(btns)

        self.content.addWidget(self.quiz_view)

        # ===== page 1：这一轮做完了 =====
        self.done_view = QWidget()
        self.done_view.setStyleSheet("background:transparent;")
        dv = QVBoxLayout(self.done_view)
        dv.setContentsMargins(40, 40, 40, 40)
        dv.setSpacing(0)
        dv.addStretch(2)
        self.done_mark = QLabel("✓")
        self.done_mark.setAlignment(Qt.AlignCenter)
        dv.addWidget(self.done_mark)
        dv.addSpacing(12)
        self.done_title = QLabel("这一轮做完了")
        self.done_title.setAlignment(Qt.AlignCenter)
        dv.addWidget(self.done_title)
        dv.addSpacing(10)
        self.done_stat = QLabel("")
        self.done_stat.setAlignment(Qt.AlignCenter)
        dv.addWidget(self.done_stat)
        dv.addSpacing(8)
        self.done_hint = QLabel("选错的词已经收进错词本，下次复习还会考它")
        self.done_hint.setAlignment(Qt.AlignCenter)
        dv.addWidget(self.done_hint)
        dv.addSpacing(26)

        row = QHBoxLayout()
        row.setSpacing(16)
        row.addStretch()
        self.again_btn = QPushButton("再来一轮")
        self.again_btn.setFixedSize(150, 46)
        self.again_btn.setCursor(Qt.PointingHandCursor)
        self.again_btn.clicked.connect(self.start_round)
        row.addWidget(self.again_btn)
        self.home_btn = QPushButton("回主页")
        self.home_btn.setFixedSize(150, 46)
        self.home_btn.setCursor(Qt.PointingHandCursor)
        self.home_btn.clicked.connect(self._exit)
        row.addWidget(self.home_btn)
        row.addStretch()
        dv.addLayout(row)
        dv.addStretch(3)
        self.content.addWidget(self.done_view)

    # ---------- 音频 ----------
    def _init_audio(self):
        self.player = QMediaPlayer(self)
        self.audio_out = QAudioOutput(self)
        self.audio_out.setDevice(QMediaDevices.defaultAudioOutput())
        self.player.setAudioOutput(self.audio_out)
        self.audio_out.setVolume(1.0)
        self.player.errorOccurred.connect(
            lambda err, msg: on_audio_error(self, err, msg))

    def _play_audio(self):
        item = self._current()
        if not item:
            return
        try:
            if sync_audio_device(self.audio_out):
                self.player.setAudioOutput(self.audio_out)
            accent = self.settings.get("accent")
            src, _track = audio_source_and_track(item["word"], accent)
            self.player.stop()
            self.player.setSource(QUrl.fromLocalFile(src) if src
                                  else QUrl(audio_url(item["word"], accent)))
            self.player.play()
            prepare_audio_env(item["word"], accent)
        except Exception as _e:
            log.debug("忽略异常 L4873 <%s>: %s", "prepare_audio_env(item[\"word\"], accent)", _e)

    # ---------- 一轮 ----------
    @staticmethod
    def _main_def(text: str, limit: int = 24) -> str:
        """题干只放第一个义项：一屏全是逗号时反而看不出要挑哪个词"""
        t = (text or "").strip()
        for sep in ("；", ";"):
            if sep in t:
                t = t.split(sep)[0]
        t = t.strip()
        if len(t) > limit:
            t = t[:limit]
            # 别留半截义项：能退回上一个逗号就退
            cut = max(t.rfind("，"), t.rfind(","), t.rfind("、"))
            if cut > limit // 3:
                t = t[:cut]
            t = t.rstrip("，,、") + "…"
        return t

    def start_round(self):
        self.items = core.confuse_items(self.bank, self.ROUND, exclude=self._recent)
        if not self.items:
            ModernDialog.info("当前词库里还没凑出形近词，先在别的页面学几个词吧。",
                              "形近词", self)
            return
        self._recent = {it["word"].lower() for it in self.items}
        self._idx = 0
        self._right = 0
        self._wrong = 0
        self.content.setCurrentIndex(0)
        self.bar.setMaximum(len(self.items))
        self.bar.setValue(0)
        self._load()
        self.setFocus()

    def _current(self):
        if 0 <= self._idx < len(self.items):
            return self.items[self._idx]
        return None

    def _load(self):
        item = self._current()
        if not item:
            return
        self._answered = False
        self.def_lbl.setText(self._main_def(item["definition"]))
        self._style_def()
        opts = item["options"]
        for i, card in enumerate(self.cards):
            if i < len(opts):
                card.set_word(opts[i]["word"])
                card.set_def("")
                card.set_state("normal")
                card.show()
            else:
                card.hide()
        self.status.setText("A S D F 选 · Enter 下一题 · Ctrl+P 发音")
        self._style_status("#cfd3e2" if self._dark else "#2b3445")
        self.count_lbl.setText(f"{self._idx + 1} / {len(self.items)}")
        self.next_btn.setEnabled(False)
        self.next_btn.setText("下一题 →" if self._idx + 1 < len(self.items) else "看结果 →")
        self.speak_btn.setEnabled(False)
        self.bar.setValue(self._idx)

    def _choose(self, i: int):
        item = self._current()
        if not item or self._answered:
            return
        opts = item["options"]
        if not (0 <= i < len(opts)):
            return
        self._answered = True
        pick = opts[i]
        ok = bool(pick["ok"])
        if ok:
            self._right += 1
            play_correct()
        else:
            self._wrong += 1
            play_wrong()
            try:
                self.progress.record_result(item["word"], False)
            except Exception as _e:
                log.debug("忽略异常 L4957 <%s>: %s", "self.progress.record_result(item[\"word\"], False)", _e)

        for j, card in enumerate(self.cards[:len(opts)]):
            opt = opts[j]
            card.set_def(short_def(opt, 26) or opt["definition"][:22])
            if opt["ok"]:
                card.set_state("right")
            elif j == i:
                card.set_state("wrong")
            else:
                card.set_state("dim")

        if ok:
            self.status.setText("✓ 挑对了 · Enter 继续")
            self._style_status("#2ecc71" if self._dark else "#1e8449")
        else:
            right_word = next(o["word"] for o in opts if o["ok"])
            self.status.setText(f'× 这次要的是 {right_word} · Enter 继续')
            self._style_status("#e74c3c" if self._dark else "#c0392b")

        self.next_btn.setEnabled(True)
        self.speak_btn.setEnabled(True)
        self.next_btn.setFocus()

    def _next(self):
        if not self._answered:
            return
        if self._idx + 1 >= len(self.items):
            self._finish()
            return
        self._idx += 1
        self._load()

    def _finish(self):
        self.bar.setValue(len(self.items))
        total = self._right + self._wrong
        self.done_stat.setText(f"答对 {self._right} / {total}")
        self.done_hint.setText("选错的词已经收进错词本，下次复习还会考它"
                               if self._wrong else "全对，这几组形近词可以过了")
        self.content.setCurrentIndex(1)
        play_finish()

    def _exit(self):
        self.back_home.emit()

    # ---------- 键盘 ----------
    def keyPressEvent(self, event):
        key = event.key()
        if self.content.currentIndex() == 0:            # a/s/d/f 四个主键区字母对应四张卡，左手不离键位
            if key in (Qt.Key_A, Qt.Key_S, Qt.Key_D, Qt.Key_F):
                idx = (Qt.Key_A, Qt.Key_S, Qt.Key_D, Qt.Key_F).index(key)
                self._choose(idx)
                event.accept()
                return
            if key in (Qt.Key_Return, Qt.Key_Enter):
                if self._answered:
                    self._next()
                    event.accept()
                    return
        elif self.content.currentIndex() == 1:
            # 收尾页也能一路键盘：Enter 再来一轮，Esc 由全局兜走
            if key in (Qt.Key_Return, Qt.Key_Enter):
                self.start_round()
                event.accept()
                return
        super().keyPressEvent(event)

    # ---------- 样式 ----------
    def _style_def(self):
        main_c = "#ffffff" if self._dark else "#222233"
        self.def_lbl.setStyleSheet(
            f"color:{main_c}; background:transparent;")
        f = QFont(self.def_lbl.font())
        f.setPixelSize(34)
        f.setWeight(QFont.Bold)
        self.def_lbl.setFont(f)
        fm = QFontMetrics(f)
        rect = fm.boundingRect(QRect(0, 0, 980, 10000),
                              Qt.TextWordWrap | Qt.AlignHCenter,
                              self.def_lbl.text())
        self.def_lbl.setFixedHeight(max(rect.height() + 8, f.pixelSize() + 6))

    def _style_status(self, color: str):
        self.status.setStyleSheet(
            f"font-size:15px; font-weight:600; color:{color}; background:transparent;")

    def _apply_theme_colors(self):
        dark = self._dark
        main_c = "#ffffff" if dark else "#222233"
        sub_c = "#cfd3e2" if dark else "#2b3445"
        self.title.setStyleSheet(
            f"font-size:22px; font-weight:700; color:{main_c}; background:transparent;")
        self.sub_lbl.setStyleSheet(
            f"font-size:12px; color:{sub_c}; background:transparent;")
        self.count_lbl.setStyleSheet(
            f"font-size:14px; color:{sub_c}; background:transparent;")
        self.back_btn.setStyleSheet(
            f"QPushButton {{ background:{'rgba(255,255,255,25)' if dark else 'rgba(255,255,255,235)'};"
            f" color:{'white' if dark else '#223'}; border:1px solid "
            f"{'rgba(255,255,255,80)' if dark else 'rgba(80,100,140,40)'};"
            " border-radius:18px; font-size:13px; }"
            f"QPushButton:hover {{ background:{'rgba(255,255,255,48)' if dark else '#ffffff'}; }}")
        self.bar.set_dark(dark)
        self._style_def()
        self.speak_btn.setStyleSheet(
            f"QPushButton {{ background:{'rgba(255,255,255,26)' if dark else 'rgba(255,255,255,225)'};"
            f" color:{'white' if dark else '#3f6cf0'}; border:1px solid "
            f"{'rgba(255,255,255,70)' if dark else 'rgba(63,108,240,55)'};"
            " border-radius:19px; font-size:13px; }"
            f"QPushButton:disabled {{ color:{'rgba(255,255,255,90)' if dark else 'rgba(40,52,80,80)'}; }}")
        self.next_btn.setStyleSheet(
            "QPushButton { background:#4f7cff; color:white; border:none;"
            " border-radius:19px; font-size:14px; font-weight:600; }"
            "QPushButton:hover { background:#6b93ff; }"
            "QPushButton:disabled { background:rgba(120,140,180,60); color:rgba(255,255,255,120); }")
        self.done_mark.setStyleSheet(
            "font-size:70px; font-weight:700; color:#2ecc71; background:transparent;")
        self.done_title.setStyleSheet(
            f"font-size:34px; font-weight:700; color:{main_c}; background:transparent;")
        self.done_stat.setStyleSheet(
            f"font-size:16px; color:{sub_c}; background:transparent;")
        self.done_hint.setStyleSheet(
            f"font-size:12px; color:{sub_c}; background:transparent;")
        self.again_btn.setStyleSheet(
            "QPushButton { background:#4f7cff; color:white; border:none;"
            " border-radius:23px; font-size:15px; font-weight:600; }"
            "QPushButton:hover { background:#6b93ff; }")
        self.home_btn.setStyleSheet(
            f"QPushButton {{ background:{'rgba(255,255,255,25)' if dark else 'rgba(255,255,255,235)'};"
            f" color:{'white' if dark else '#223'}; border:1px solid "
            f"{'rgba(255,255,255,80)' if dark else 'rgba(80,100,140,40)'};"
            " border-radius:23px; font-size:15px; }"
            f"QPushButton:hover {{ background:{'rgba(255,255,255,48)' if dark else '#ffffff'}; }}")
        for card in self.cards:
            card.apply_theme(dark)

    def apply_theme(self, dark: bool):
        self._dark = dark
        self._apply_theme_colors()
        self.update()


# ============================================================
# 学习/拼写 主流程页
# ============================================================
class SessionPage(QWidget):
    finished = Signal(dict)   # 学习完成，emit 统计
    back_home = Signal()      # 左上角返回：中断学习直接回主页
    _lookup_ready = Signal(object, object, object, object)  # 子线程查词完成回主线程

    def __init__(self, settings: Settings, bank: WordBank,
                 progress: ProgressStore, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.bank = bank
        self.progress = progress
        self.setObjectName("sessionPage")

        self.queue = []         # 待处理词列表 [word_dict, ...]
        self.index = 0          # 当前词 index
        self.current = None
        self.is_new = False     # 当前词是否新词（需先展示）
        self.showing = False   # 是否处于"展示新词"状态
        self.review_mode = False  # 是否处于回看已学词模式
        self.learning_pos = 0  # 当前学习进度位置（回看不能超过这个位置）
        self.retry_mode = False  # 是否处于错词重敲状态
        self.letter_timer = None
        self._hold_timer = None       # 拼错后先停一拍（红绿对照），再开始闪答案
        self.shown_letters = 0
        self._flashing = False  # 是否正在逐字母闪答案（闪答案期间不接管横线）
        self._judging = False   # 是否正在判定（防止 auto_submit 与手动回车重复触发）
        self._judge_ts = 0.0    # 判定开始时刻，用来兜底解除卡住的判定锁
        self._dark = True       # 当前是否深色主题（决定横线字母配色）
        self.needed_correct = 1  # 当前词还需对几次（错一次+1）
        self.seen_words = []     # 本次已学过的词（用于返回）

        # 统计（new/review 为实际完成数，而非计划数）
        self.tot_new = 0
        self.tot_review = 0
        self.tot_correct = 0
        self.tot_wrong = 0
        self._passed = set()       # 已最终通过的词，去重计数
        self._word_kind = {}       # 每个词本次的原始归属 new/review
        self._dot_c = "#8f96a3"    # 音节中点颜色（随主题切换）

        self.setFocusPolicy(Qt.StrongFocus)
        self._build()
        # 跨线程查词信号：子线程 emit，主线程槽更新 UI（自动队列连接）
        self._lookup_ready.connect(self._fill_lookup)
        self._init_audio()
        self._input_state = "normal"
        self._load_bg()
        self._sc_speak = QShortcut(QKeySequence("Ctrl+P"), self)
        self._sc_speak.setContext(Qt.WidgetWithChildrenShortcut)
        self._sc_speak.activated.connect(self._play_audio)
        self._sc_lookup = QShortcut(QKeySequence("Ctrl+F"), self)
        self._sc_lookup.setContext(Qt.WidgetWithChildrenShortcut)
        self._sc_lookup.activated.connect(self._search_word)

    def set_bank(self, bank):
        """切换词库时更新引用（不重建页面）"""
        self.bank = bank

    def _load_bg(self):
        """学习页背景：跟随壁纸设置，自定义优先，其次必应缓存"""
        self._bg_src = None
        self._bg_blur = None
        self._lum = 128.0
        self.bg = QLabel(self)
        self.bg.setScaledContents(True)
        self.bg.setStyleSheet("background:transparent;")
        path = ""
        src = self.settings.get("wallpaper_source") or "bing"
        if src == "custom":
            name = self.settings.get("wallpaper_file") or ""
            p = wallpaper_path(name)
            if name and os.path.exists(p):
                path = p
        if not path:
            path = os.path.join(app_data_dir(), "bg_cache.jpg")
        if os.path.exists(path):
            pm = QPixmap(path)
            if not pm.isNull():
                self._bg_src = pm
                self._lum = pixmap_luminance(pm)
        # 半透遮罩（按主题切换深浅）
        self.overlay = QLabel(self.bg)
        self.overlay.setStyleSheet("background-color: rgba(8, 12, 22, 104);")
        self._apply_bg_theme()
        self._relayout_bg()

    def set_background(self, pm: QPixmap):
        """主页同款壁纸，保证学习页和主页是同一张"""
        if pm.isNull():
            return
        self._bg_src = pm
        self._bg_blur = None
        self._lum = pixmap_luminance(pm)
        self._apply_bg_theme()

    def _apply_bg_theme(self):
        """夜间原图 + 深色遮罩；白天同样保留原图，只压一层浅色遮罩。"""
        if getattr(self, "_bg_src", None) is None:
            return
        if self._dark:
            self.bg.setPixmap(self._bg_src)
            extra = max(0.0, min(1.0, (self._lum - 60.0) / 120.0)) * 66.0
            base = int(116 + extra)
            # 中间稍透、上下略深：保留壁纸呼吸感，也让中间的字更聚焦
            self.overlay.setStyleSheet(
                "background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1,"
                f" stop:0 rgba(8,12,22,{min(235, base + 34)}),"
                f" stop:0.46 rgba(8,12,22,{max(78, base - 26)}),"
                f" stop:1 rgba(8,12,22,{min(235, base + 18)}));")
        else:
            self.bg.setPixmap(self._bg_src)
            self.overlay.setStyleSheet(f"background-color: {LIGHT_OVERLAY};")

    def _relayout_bg(self):
        if hasattr(self, "bg"):
            w, h = self.width(), self.height()
            self.bg.setGeometry(0, 0, w, h)
            self.overlay.setGeometry(0, 0, w, h)
            self.bg.lower()
            self.overlay.lower()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._relayout_bg()

    # ---------- UI ----------
    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16 + TITLEBAR_H, 20, 8)
        root.setSpacing(10)

        # 顶部：返回键（固定左上角）+ 进度
        top = QHBoxLayout()
        self.nav_back_btn = QPushButton("← 返回")
        self.nav_back_btn.setFixedSize(96, 38)
        self.nav_back_btn.setCursor(Qt.PointingHandCursor)
        self.nav_back_btn.clicked.connect(self._on_quit)
        self.progress_bar = SlimProgress(dark=True)
        self.counter = QLabel("0 / 0")
        self.counter.setStyleSheet("color:#556; font-size:14px; background:transparent;")
        top.addWidget(self.nav_back_btn)
        top.addStretch(1)
        top.addWidget(self.counter)
        root.addLayout(top)
        # 进度条单独放在返回键下方，别夹在返回键和计数之间像一根孤线
        root.addWidget(self.progress_bar)

        # 状态提示（错/对）
        self.status = QLabel("")
        self.status.setAlignment(Qt.AlignCenter)
        self.status.setFixedHeight(24)
        self.status.setStyleSheet("font-size:14px; font-weight:600; background:transparent;")
        root.addWidget(self.status)

        # 内容区 QStackedWidget
        self.content = QStackedWidget()
        self.content.setStyleSheet("background:transparent;")

        # ====== page 0: 新词展示 ======
        self.show_widget = QWidget()
        self.show_widget.setStyleSheet("background:transparent;")
        sv = QVBoxLayout(self.show_widget)
        sv.setContentsMargins(20, 20, 20, 20)
        sv.setSpacing(10)

        # 单词配图
        self.show_unit = QLabel("")
        self.show_unit.setAlignment(Qt.AlignCenter)
        self.show_unit.setStyleSheet("font-size:13px; color:#889; background:transparent;")

        self.show_img = QLabel("")
        self.show_img.setAlignment(Qt.AlignCenter)
        self.show_img.setFixedHeight(160)
        self.show_img.setScaledContents(False)
        self.show_img.setStyleSheet("background:transparent;")
        self.show_img.hide()

        self.show_word = QLabel("")
        self.show_word.setAlignment(Qt.AlignCenter)
        self.show_word.setStyleSheet("font-size:54px; font-weight:700; color:#223; background:transparent;")

        self.show_phon = QLabel("")
        self.show_phon.setAlignment(Qt.AlignCenter)
        self.show_phon.setStyleSheet("font-size:18px; color:#667; background:transparent;")

        self.show_pos = QLabel("")
        self.show_pos.setAlignment(Qt.AlignCenter)
        self.show_pos.setStyleSheet("font-size:16px; color:#4f7cff; font-weight:600; background:transparent;")
        self.show_pos.hide()  # 释义里已经带词性，不再重复

        self.show_def = QLabel("")
        self.show_def.setAlignment(Qt.AlignCenter)
        self.show_def.setWordWrap(True)
        self.show_def.setStyleSheet("font-size:22px; color:#223; background:transparent;")

        self.show_ex = QLabel("")
        self.show_ex.setAlignment(Qt.AlignCenter)
        self.show_ex.setWordWrap(True)
        self.show_ex.setStyleSheet("font-size:15px; color:#889; background:transparent;")

        self.speak_btn = QPushButton("🔊 发音")
        self.speak_btn.setCursor(Qt.PointingHandCursor)
        self.speak_btn.setFixedSize(120, 40)
        self.speak_btn.setStyleSheet(
            "QPushButton { background:#f0f4ff; color:#4f7cff;"
            " border:none; border-radius:20px; font-size:15px; }"
            "QPushButton:hover { background:#dde6ff; }"
            "QPushButton:focus { border:2px solid #d6b37a; }"
        )
        self.speak_btn.clicked.connect(self._play_audio)

        self.go_spell_btn = QPushButton("开始拼写 →")
        self.go_spell_btn.setCursor(Qt.PointingHandCursor)
        self.go_spell_btn.setFixedSize(160, 40)
        self.go_spell_btn.setStyleSheet(
            "QPushButton { background:#4f7cff; color:white;"
            " border:none; border-radius:20px; font-size:15px; font-weight:600; }"
            "QPushButton:hover { background:#6b93ff; }"
            "QPushButton:focus { border:2px solid #d6b37a; }"
        )
        self.go_spell_btn.clicked.connect(self._enter_spell)

        self.prev_btn = QPushButton("← 上一个")
        self.prev_btn.setCursor(Qt.PointingHandCursor)
        self.prev_btn.setFixedSize(100, 40)
        self.prev_btn.setStyleSheet(
            "QPushButton { background:rgba(255,255,255,25); color:white;"
            " border:1px solid rgba(255,255,255,80); border-radius:20px; font-size:14px; }"
            "QPushButton:hover { background:rgba(255,255,255,50); }"
            "QPushButton:focus { border:2px solid #d6b37a; }"
        )
        self.prev_btn.clicked.connect(self._go_prev)
        self.prev_btn.setFont(ui_font(14, QFont.Normal, 1.2))

        self.next_btn = QPushButton("下一个 →")
        self.next_btn.setCursor(Qt.PointingHandCursor)
        self.next_btn.setFixedSize(100, 40)
        self.next_btn.setStyleSheet(
            "QPushButton { background:rgba(255,255,255,25); color:white;"
            " border:1px solid rgba(255,255,255,80); border-radius:20px; font-size:14px; }"
            "QPushButton:hover { background:rgba(255,255,255,50); }"
            "QPushButton:focus { border:2px solid #d6b37a; }"
        )
        self.next_btn.clicked.connect(self._go_next)
        self.next_btn.setFont(ui_font(14, QFont.Normal, 1.2))

        # 没学会：仅回看时显示，把该词重新排到队尾再拼
        self.dontknow_btn = QPushButton("没学会")
        self.dontknow_btn.setCursor(Qt.PointingHandCursor)
        self.dontknow_btn.setFixedSize(100, 40)
        self.dontknow_btn.setStyleSheet(
            "QPushButton { background:rgba(255,190,90,45); color:#ffe9c2;"
            " border:1px solid rgba(255,190,90,120); border-radius:20px; font-size:14px; }"
            "QPushButton:hover { background:rgba(255,190,90,80); }"
            "QPushButton:focus { border:2px solid #d6b37a; }"
        )
        self.dontknow_btn.clicked.connect(self._dont_know)
        self.dontknow_btn.hide()

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        btn_row.addWidget(self.prev_btn)
        btn_row.addSpacing(15)
        btn_row.addWidget(self.speak_btn)
        btn_row.addSpacing(15)
        btn_row.addWidget(self.go_spell_btn)
        btn_row.addSpacing(15)
        btn_row.addWidget(self.dontknow_btn)
        btn_row.addSpacing(15)
        btn_row.addWidget(self.next_btn)
        btn_row.addStretch()

        sv.addStretch()
        sv.addWidget(self.show_img)
        sv.addWidget(self.show_unit)
        sv.addWidget(self.show_word)
        sv.addWidget(self.show_phon)
        sv.addWidget(self.show_pos)
        sv.addSpacing(6)
        sv.addWidget(self.show_def)
        sv.addWidget(self.show_ex)
        sv.addSpacing(20)
        sv.addLayout(btn_row)
        sv.addSpacing(10)
        self.show_hint = QLabel("Enter / Space 开始拼写   ·   P 发音   ·   Esc 退出")
        self.show_hint.setAlignment(Qt.AlignCenter)
        self.show_hint.setStyleSheet("font-size:12px; background:transparent;")
        sv.addWidget(self.show_hint)
        sv.addStretch()

        # ====== page 1: 拼写 ======
        self.spell_widget = QWidget()
        self.spell_widget.setStyleSheet("background:transparent;")
        sp = QVBoxLayout(self.spell_widget)
        sp.setContentsMargins(20, 20, 20, 20)
        sp.setSpacing(14)

        self.spell_hint = QLabel("看中文敲英文   ·   Ctrl+P 发音   ·   Ctrl+F 查词")
        self.spell_hint.setAlignment(Qt.AlignCenter)
        self.spell_hint.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        self.spell_hint.setStyleSheet(
            "color:#45505f; font-size:13px; background:transparent;"
            " border:none; padding:0;")

        self.spell_img = WordImage(430, 116, 12)
        self.spell_img.hide()
        self.spell_img.setMaximumHeight(0)

        self.spell_def = QLabel("")
        self.spell_def.setAlignment(Qt.AlignCenter)
        self.spell_def.setWordWrap(True)
        self.spell_def.setStyleSheet("font-size:32px; font-weight:700; color:#223; background:transparent;")

        self.spell_pos = QLabel("")
        self.spell_pos.setAlignment(Qt.AlignCenter)
        self.spell_pos.setStyleSheet("font-size:16px; color:#4f7cff; background:transparent;")
        self.spell_pos.hide()

        self.spell_slots = QLabel("")
        self.spell_slots.setAlignment(Qt.AlignCenter)
        self.spell_slots.setStyleSheet("font-size:28px; font-weight:600; background:transparent;")

        self.input = QLineEdit()
        # 只允许输入英文字母（大小写）
        from PySide6.QtGui import QRegularExpressionValidator
        from PySide6.QtCore import QRegularExpression
        self.input.setValidator(QRegularExpressionValidator(QRegularExpression("[a-zA-Z]*"), self.input))
        self.input.setAlignment(Qt.AlignCenter)
        self.input.setFixedSize(360, 10)
        self._set_input_state("normal")
        self.input.returnPressed.connect(self._check_spell)
        # 输入实时同步到上面的横线
        self.input.textChanged.connect(self._sync_slots_display)
        self.input.installEventFilter(self)
        # 左右键移动光标时，在横线上显示光标位置
        self.input.cursorPositionChanged.connect(self._on_cursor_move)

        self.spell_speak = QPushButton("🔊 听发音")
        self.spell_speak.setCursor(Qt.PointingHandCursor)
        self.spell_speak.setFocusPolicy(Qt.NoFocus)   # 点它别把键盘焦点从输入框抢走
        self.spell_speak.setFixedSize(120, 34)
        self.spell_speak.setStyleSheet(
            "QPushButton { background:#f0f4ff; color:#4f7cff;"
            " border:none; border-radius:17px; font-size:14px; }"
            "QPushButton:hover { background:#dde6ff; }"
            "QPushButton:focus { border:2px solid #d6b37a; }"
        )
        self.spell_speak.clicked.connect(self._play_audio)

        self.spell_search = QPushButton("查词")
        self.spell_search.setCursor(Qt.PointingHandCursor)
        self.spell_search.setFocusPolicy(Qt.NoFocus)
        self.spell_search.setFixedSize(120, 34)
        self.spell_search.setIcon(glyph_icon("search", "#4f7cff", 16))
        self.spell_search.setIconSize(QSize(15, 15))
        self.spell_search.setStyleSheet(
            "QPushButton { background:white; color:#4f7cff;"
            " border:1px solid #4f7cff; border-radius:17px; font-size:14px; }"
            "QPushButton:hover { background:#f0f4ff; }"
        )
        self.spell_search.clicked.connect(self._search_word)

        sp.addStretch()
        sp.addWidget(self.spell_hint, 0, Qt.AlignHCenter)
        sp.addWidget(self.spell_img, 0, Qt.AlignHCenter)
        sp.addWidget(self.spell_def)
        sp.addWidget(self.spell_pos)
        sp.addSpacing(10)
        sp.addWidget(self.spell_slots)
        sp.addSpacing(16)
        sp.addWidget(self.input, 0, Qt.AlignHCenter)
        sp.addSpacing(8)
        sp_row = QHBoxLayout()
        sp_row.addStretch()
        # 上一个词
        self.back_btn = QPushButton("← 上一个")
        self.back_btn.setCursor(Qt.PointingHandCursor)
        self.back_btn.setFocusPolicy(Qt.NoFocus)
        self.back_btn.setFixedSize(90, 34)
        self.back_btn.setStyleSheet(
            "QPushButton { background:rgba(255,255,255,25); color:white;"
            " border:1px solid rgba(255,255,255,80); border-radius:17px; font-size:13px; }"
            "QPushButton:hover { background:rgba(255,255,255,50); }"
        )
        self.back_btn.clicked.connect(self._go_prev)
        self.back_btn.setFont(ui_font(13, QFont.Normal, 1.2))
        sp_row.addWidget(self.back_btn)
        sp_row.addSpacing(10)
        # 拼写页发音按钮
        self.spell_speak_btn = QPushButton("🔊 发音")
        self.spell_speak_btn.setCursor(Qt.PointingHandCursor)
        self.spell_speak_btn.setFocusPolicy(Qt.NoFocus)
        self.spell_speak_btn.setFixedSize(100, 34)
        self.spell_speak_btn.setStyleSheet(
            "QPushButton { background:#f0f4ff; color:#4f7cff;"
            " border:none; border-radius:17px; font-size:13px; }"
            "QPushButton:hover { background:#dde6ff; }"
        )
        self.spell_speak_btn.clicked.connect(self._play_audio)
        self.spell_speak_btn.hide()  # 与右侧“听发音”重复，只保留一个
        sp_row.addWidget(self.spell_speak_btn)
        sp_row.addSpacing(10)
        sp_row.addWidget(self.spell_speak)
        sp_row.addSpacing(10)
        sp_row.addWidget(self.spell_search)
        sp_row.addStretch()
        sp.addLayout(sp_row)
        sp.addStretch()

        # 装进 QStackedWidget
        self.content.addWidget(self.show_widget)   # 0
        self.content.addWidget(self.spell_widget)  # 1
        self.content.setCurrentIndex(0)
        root.addWidget(self.content, 1)
        # 页面最下面一条音阶：发音跟着真实频谱，敲字是低频脉冲
        self.eq = EqualizerBar(self)
        root.addWidget(self.eq, 0)

        # 抖动动画
        self.shake_anim = QPropertyAnimation(self.content, b"pos")
        self.shake_anim.setDuration(300)
        self._style_back_btn()

        # 浮在壁纸上的文字加光晕，避免亮壁纸上读不清
        self._halo_targets = [self.show_unit, self.show_phon, self.show_word,
                              self.show_def, self.show_ex, self.spell_hint,
                              self.spell_def, self.spell_pos, self.spell_slots,
                              self.show_hint]
        self._apply_text_halo()

    def _apply_text_halo(self):
        dark = bool(getattr(self, "_dark", False))
        for wd in getattr(self, "_halo_targets", []):
            # 亮色下小号音标/单元标签不加白晕，避免细笔画被糊掉
            if not dark and wd in (self.show_unit, self.show_phon, self.spell_slots):
                wd.setGraphicsEffect(None)
                continue
            text_halo(wd, dark) if dark else text_halo(wd, False, blur=8, alpha=125)

    def _style_back_btn(self):
        """返回键跟着主题走（夜间半透白、白天白底深字）"""
        if getattr(self, "_dark", True):
            self.nav_back_btn.setStyleSheet(
                "QPushButton { background:rgba(255,255,255,25); color:white;"
                " border:1px solid rgba(255,255,255,80); border-radius:19px;"
                " font-size:14px; }"
                "QPushButton:hover { background:rgba(255,255,255,50); }"
                "QPushButton:focus { border:2px solid #d6b37a; }")
            self.back_btn.setStyleSheet(
                "QPushButton { background:rgba(255,255,255,25); color:white;"
                " border:1px solid rgba(255,255,255,80); border-radius:17px; font-size:13px; }"
                "QPushButton:hover { background:rgba(255,255,255,50); }"
                "QPushButton:focus { border:2px solid #d6b37a; }"
                "QPushButton:disabled { color:rgba(255,255,255,90);"
                " border:1px solid rgba(255,255,255,40); }")
            self.spell_search.setStyleSheet(
                "QPushButton { background:rgba(255,255,255,20); color:white;"
                " border:1px solid rgba(255,255,255,130); border-radius:17px; font-size:14px; }"
                "QPushButton:hover { background:rgba(255,255,255,45); }"
                "QPushButton:focus { border:2px solid #d6b37a; }")
        else:
            self.nav_back_btn.setStyleSheet(
                "QPushButton { background:rgba(255,255,255,235); color:#223;"
                " border:1px solid rgba(80,100,140,40); border-radius:19px;"
                " font-size:14px; }"
                "QPushButton:hover { background:#ffffff; }"
                "QPushButton:focus { border:2px solid #d6b37a; }")
            self.back_btn.setStyleSheet(
                "QPushButton { background:rgba(255,255,255,235); color:#33404f;"
                " border:1px solid rgba(80,100,140,55); border-radius:17px; font-size:13px; }"
                "QPushButton:hover { background:#ffffff; }"
                "QPushButton:focus { border:2px solid #d6b37a; }"
                "QPushButton:disabled { color:#9aa4b2;"
                " border:1px solid rgba(120,130,150,45); background:rgba(255,255,255,150); }")
            self.spell_search.setStyleSheet(
                "QPushButton { background:#ffffff; color:#3f6cf0;"
                " border:1px solid #3f6cf0; border-radius:17px; font-size:14px; }"
                "QPushButton:hover { background:#eef3ff; }"
                "QPushButton:focus { border:2px solid #d6b37a; }")
        # “上一个/下一个”里的“一”默认会贴住前一个字，加一点字距避免粘连
        self.back_btn.setFont(ui_font(13, QFont.Normal, 1.2))
        self.prev_btn.setFont(ui_font(14, QFont.Normal, 1.2))
        self.next_btn.setFont(ui_font(14, QFont.Normal, 1.2))

    def _make_input_invisible(self):
        """输入框视觉完全消失（无边框、无背景、文字/光标透明），但保留焦点和键盘输入"""
        self.input.setStyleSheet(
            "QLineEdit { background:transparent; border:none; color:transparent;"
            " padding:0; margin:0; }"
        )
        from PySide6.QtGui import QPalette, QColor
        pal = self.input.palette()
        transparent = QColor(0, 0, 0, 0)
        pal.setColor(QPalette.Text, transparent)
        pal.setColor(QPalette.PlaceholderText, transparent)
        self.input.setPalette(pal)

    def _set_input_state(self, state: str):
        self._input_state = state
        # 输入框视觉不可见
        self._make_input_invisible()
        # 状态反馈改到横线上：正确绿色、错误红色
        if state in ("ok", "bad") and self.current:
            self._render_spell_slots(self.input.text(), state)

    def apply_theme(self, dark: bool):
        """根据主题模式切换各控件颜色"""
        self._dark = dark
        self._apply_bg_theme()
        self._apply_text_halo()
        if hasattr(self, "eq"):
            self.eq.set_theme(dark)
        if hasattr(self, "nav_back_btn"):
            self._style_back_btn()
        if dark:
            main_c = "#ffffff"
            sub_c = "#c6c9d8"
            hint_c = "#b9bdd0"
            slot_c = "#9aa1b8"
            accent = "#6b93ff"
        else:
            main_c = "#223"
            sub_c = "#45505f"
            hint_c = "#5a6474"
            slot_c = "#9aa4b2"
            accent = "#3f6cf0"

        # 音节中点：夜间浅灰，白天深灰（避免在亮壁纸上看不见）
        self._dot_c = "#8f96a3" if dark else "#39445a"
        if self.current:
            self.show_word.setText(
                syllable_html(self.current["word"], self._dot_c))

        # 新词展示页
        self.show_unit.setStyleSheet(
            f"font-size:14px; font-weight:500; color:{hint_c if dark else '#3b4658'};"
            " background:transparent;")
        self.show_phon.setStyleSheet(
            f"font-size:{19 if dark else 21}px; font-weight:600;"
            f" color:{sub_c if dark else '#222c3c'}; background:transparent;")
        self.show_word.setStyleSheet(f"font-size:54px; font-weight:700; color:{main_c}; background:transparent;")
        self.show_pos.setStyleSheet(f"font-size:16px; color:{accent}; font-weight:600; background:transparent;")
        self.show_def.setStyleSheet(f"font-size:22px; color:{main_c}; background:transparent;")
        self.show_ex.setStyleSheet(f"font-size:15px; color:{hint_c}; background:transparent;")
        chip_color = "rgba(255,255,255,215)" if dark else "rgba(20,28,44,225)"
        self.show_hint.setStyleSheet(
            f"font-size:13px; font-weight:500; color:{chip_color}; background:transparent;")
        self.spell_hint.setStyleSheet(
            f"color:{chip_color}; font-size:13px; font-weight:500; background:transparent;"
            " border:none; padding:0;")
        self.spell_img.set_dark(dark)
        self.spell_def.setStyleSheet(f"font-size:32px; font-weight:700; color:{main_c}; background:transparent;")
        self.spell_pos.setStyleSheet(f"font-size:16px; color:{accent}; background:transparent;")
        self.counter.setStyleSheet(f"color:{sub_c}; font-size:14px; background:transparent;")
        self.progress_bar.set_dark(dark)
        self.status.setStyleSheet(f"color:{hint_c}; font-size:14px; background:transparent;")
        # 输入框视觉不可见，状态反馈体现在横线上
        self._make_input_invisible()
        # 基础样式只定字体，颜色由富文本内容控制
        self.spell_slots.setStyleSheet("font-size:28px; font-weight:600; background:transparent;")
        if self.current:
            self._render_spell_slots(self.input.text(), self._input_state)

    def _init_audio(self):
        from PySide6.QtMultimedia import QMediaDevices
        self.player = QMediaPlayer(self)
        self.audio_out = QAudioOutput(self)
        # 显式指定默认输出设备
        default_dev = QMediaDevices.defaultAudioOutput()
        self.audio_out.setDevice(default_dev)
        self.player.setAudioOutput(self.audio_out)
        self.audio_out.setVolume(1.0)  # 确保音量最大
        # 播放状态变化时恢复按钮
        self.player.playbackStateChanged.connect(self._on_player_state)
        # 错误信号
        self.player.errorOccurred.connect(self._on_player_error)

    def _on_player_error(self, error, error_string):
        """播放器错误：恢复按钮 + 记日志 + 轻提示"""
        self._restore_speak_btn()
        on_audio_error(self, error, error_string)

    def _on_player_state(self, state):
        """播放器状态变化：停止时恢复发音按钮"""
        if state == QMediaPlayer.PlaybackState.StoppedState:
            self._restore_speak_btn()

    def keyPressEvent(self, event):
        """展示页：Enter/Space 进拼写，P 发音，←/→ 回看；拼写页：Esc 退出、Ctrl+P 发音。"""
        k = event.key()
        if k == Qt.Key_Escape:
            self._on_quit()
            event.accept()
            return
        if (k == Qt.Key_P and
                (event.modifiers() & Qt.ControlModifier)):
            self._play_audio()
            event.accept()
            return
        if self.content.currentIndex() == 0:
            # 焦点在按钮上时，让按钮自己响应 Enter / Space
            if isinstance(QApplication.focusWidget(), QAbstractButton):
                super().keyPressEvent(event)
                return
            if k in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
                self._enter_spell()
                event.accept()
                return
            if k == Qt.Key_P:
                self._play_audio()
                event.accept()
                return
            if k in (Qt.Key_Left, Qt.Key_A) and self.prev_btn.isVisible():
                self._go_prev()
                event.accept()
                return
            if k in (Qt.Key_Right, Qt.Key_D) and self.next_btn.isVisible():
                self._go_next()
                event.accept()
                return
            if k == Qt.Key_X and self.dontknow_btn.isVisible():
                self._dontknow()
                event.accept()
                return
        if self.content.currentIndex() == 1:
            # 拼写页：点过"听发音/查词"后焦点会落到按钮上，
            # 这里兜底把敲进来的字母塞回隐藏输入框，别让整个页面像死了一样
            txt = event.text()
            if (self.input.isEnabled() and txt and txt.isprintable()
                    and not (event.modifiers() & (Qt.ControlModifier | Qt.AltModifier))):
                self.input.setFocus()
                self.input.insert(txt)
                event.accept()
                return
        super().keyPressEvent(event)

    def mousePressEvent(self, e):
        super().mousePressEvent(e)
        # 点页面任意空白处，把键盘焦点还给拼写输入框
        if self.current and self.content.currentIndex() == 1 and self.input.isEnabled():
            self.input.setFocus()

    # ---------- 对外 ----------
    def build_today_items(self):
        """今日队列：先新词（带学习页），后复习词；返回 [("new"/"review", word)]"""
        self.progress.reset_daily_if_new_day()
        daily_new = int(self.settings.get("daily_new") or 100)
        try:
            review_cap = int(self.settings.get("review_cap") or 0)
        except Exception:
            review_cap = 0

        plan_new, plan_review, due_total, done_new, done_review = \
            self.progress.plan_for_today(self.bank, daily_new, review_cap)

        due_words = (self.progress.due_review_words(self.bank, limit=plan_review)
                     if plan_review > 0 else [])
        new_words = self.progress.new_words_to_learn(self.bank, plan_new)

        items = []
        for w in new_words:
            items.append(("new", w))
        for w in due_words:
            items.append(("review", w))
        return items

    def start_session(self):
        """构造今日队列：复习优先占额度，新词只用剩余额度"""
        items = self.build_today_items()
        self.start_items(items)

    def start_items(self, items: list, skip_intro: bool = False):
        """用 [("new"/"review", word)] 直接开练（浏览过一遍后剩下的词）
        skip_intro=True：新词已在前面的浏览阶段看过，直接进拼写
        """
        self._skip_intro = bool(skip_intro)
        self.queue = list(items)
        for kind, w in self.queue:
            self._word_kind.setdefault(w["word"], kind)

        self.tot_new = 0
        self.tot_review = 0
        self.tot_correct = 0
        self.tot_wrong = 0
        self._passed = set()
        self.index = 0

        if not self.queue:
            self.finished.emit(self._summary())
            return

        self.progress_bar.setMaximum(len(self.queue))
        self.progress_bar.setValue(0)
        self._load_next()

    def start_words_session(self, words: list, kind: str = "review"):
        """用指定的词列表启动练习（用于错词重练等）"""
        self.queue = [(kind, w) for w in words]
        for w in words:
            self._word_kind.setdefault(w["word"], kind)
        self.tot_new = 0
        self.tot_review = 0
        self.tot_correct = 0
        self.tot_wrong = 0
        self._passed = set()
        self.index = 0
        if not self.queue:
            self.finished.emit(self._summary())
            return
        self.progress_bar.setMaximum(len(self.queue))
        self.progress_bar.setValue(0)
        self._load_next()

    def _search_word(self):
        """应用内弹窗查词：优先本地中文释义，本地没有再请求在线中文词典"""
        if not getattr(self, "current", None):
            return
        w = self.current["word"]

        # 白色卡片容器，覆盖全局主题背景，避免出现深色块
        content = QFrame()
        content.setObjectName("lookupCard")
        if self._dark:
            content.setStyleSheet(
                "QFrame#lookupCard { background:#2e2e48; border:1px solid #464663;"
                " border-radius:12px; }"
                "QFrame#lookupCard QLabel { background:transparent; }")
        else:
            content.setStyleSheet(
                "QFrame#lookupCard { background:#ffffff; border:1px solid #e6e8ef;"
                " border-radius:12px; }"
                "QFrame#lookupCard QLabel { background:transparent; }")
        cl = QVBoxLayout(content)
        cl.setContentsMargins(20, 18, 20, 18)
        cl.setSpacing(8)

        body = QLabel()
        body.setWordWrap(True)
        body.setTextFormat(Qt.RichText)
        cl.addWidget(body)

        dlg = ModernDialog(f"查词 · {w}", content,
                           buttons=[("关闭", "normal")], parent=self)
        dlg.show()

        # 1) 本地词库命中：立即显示中文，无需网络
        local = self.bank.by_word.get(w)
        if local:
            body.setText(self._local_lookup_html(local))
            self._fit_lookup(dlg)
            return

        # 2) 本地没有：后台请求在线中文词典
        body.setText(
            f'<span style="color:{"#b9bdd0" if self._dark else "#889"};'
            f' font-size:14px;">正在查询 {w} ...</span>')
        self._fit_lookup(dlg)

        def fetch():
            try:
                import urllib.request as _u
                req = _u.Request(
                    "https://dict.youdao.com/suggest?num=1&doctype=json&q="
                    + _u.quote(w),
                    headers={"User-Agent": "Mozilla/5.0"},
                )
                with _u.urlopen(req, timeout=8) as r:
                    return json.loads(r.read().decode("utf-8"))
            except Exception:
                return None

        def work():
            data = fetch()
            explain = ""
            try:
                explain = data["data"]["entries"][0]["explain"]
            except Exception:
                explain = ""
            # 跨线程信号回主线程更新 UI（子线程无事件循环，不能用 QTimer.singleShot）
            self._lookup_ready.emit(dlg, body, w, explain)

        run_async(work)

    def _local_lookup_html(self, item):
        if self._dark:
            phon_c, def_c, ex_c = "#b9bdd0", "#ffffff", "#c6c9d8"
        else:
            phon_c, def_c, ex_c = "#7a8290", "#1a1a2e", "#556"
        parts = []
        phon = item.get("phonetic", "")
        if phon:
            parts.append(
                f'<div style="color:{phon_c}; font-size:14px;">音标 {phon}</div>')
        pos = item.get("pos", "")
        if pos:
            parts.append(
                '<div style="color:#4f7cff; font-size:14px; font-weight:600;'
                f' margin-top:6px;">{pos}</div>')
        definition = item.get("definition", "")
        if definition:
            parts.append(
                f'<div style="color:{def_c}; font-size:20px; font-weight:700;'
                f' margin-top:2px;">{definition}</div>')
        ex = item.get("example", "")
        if ex:
            parts.append(
                f'<div style="color:{ex_c}; font-size:13px; margin-top:10px;">例：{ex}</div>')
        return "".join(parts)

    def _fill_lookup(self, dlg, body, w, explain):
        main_c = "#ffffff" if self._dark else "#1a1a2e"
        sub_c = "#b9bdd0" if self._dark else "#9aa0ad"
        if explain:
            body.setText(
                f'<div style="color:{main_c}; font-size:16px; font-weight:700;'
                f' line-height:160%;">{explain}</div>'
                f'<div style="color:{sub_c}; font-size:12px; margin-top:10px;">'
                f'在线中文释义 · 有道词典</div>')
        else:
            body.setText(
                f'<span style="color:#c0392b; font-size:14px;">未找到 {w} 的中文释义'
                f'（网络异常或该词无数据）</span>')
        self._fit_lookup(dlg)

    def _fit_lookup(self, dlg):
        dlg.adjustSize()
        dlg.setFixedWidth(480)

    def _summary(self):
        return {
            "new": self.tot_new,
            "review": self.tot_review,
            "correct": self.tot_correct,
            "wrong": self.tot_wrong,
        }

    def _load_next(self):
        if self.index >= len(self.queue):
            self._finish()
            return

        kind, word = self.queue[self.index]
        self.current = word
        self.is_new = (kind == "new")
        self.retry_mode = False
        self.review_mode = False  # 正常学习流程，不是回看
        self.index += 1
        self.learning_pos = self.index  # 学习进度更新
        self.counter.setText(f"{self.index} / {len(self.queue)}")
        self.progress_bar.setValue(self.index - 1)
        self.status.setText("")
        self.status.setStyleSheet("color:#889; font-size:14px; background:transparent;")

        if self.is_new and not getattr(self, "_skip_intro", False):
            self._show_new_word(word)
        else:
            self._show_spell(word)

    def exit_session(self):
        """退出学习（Esc / 全局返回都走这里，保证有确认且不丢已写进度）"""
        self._on_quit()

    # ---------- 新词展示 ----------
    def _show_new_word(self, w):
        self.showing = True
        self.content.setCurrentIndex(0)
        # 根据位置显示/隐藏翻词按钮
        n = len(self.queue)
        # 回看时："上一个"有之前的词就显示，"下一个"没到学习进度才显示
        self.prev_btn.setVisible(n > 1 and self.index > 1)
        self.next_btn.setVisible(self.review_mode and self.index < self.learning_pos)
        # 正常新词展示不是回看，不显示没学会
        self.dontknow_btn.hide()

        self.show_word.setText(syllable_html(w["word"], self._dot_c))
        unit = w.get("_unit") or self.bank.unit_title(w["word"]) or ""
        if unit:
            self.show_unit.setText(("单元 · " + unit) if "·" not in unit
                                   else "单元 · " + unit.replace("·", " · "))
            self.show_unit.show()
        else:
            self.show_unit.hide()
        if self.settings.get("show_phonetic"):
            self.show_phon.setText(w.get("phonetic", ""))
            self.show_phon.show()
        else:
            self.show_phon.hide()
        self.show_pos.setText(w.get("pos", ""))
        self.show_def.setText(w.get("definition", ""))
        if self.settings.get("show_example") and w.get("example"):
            self.show_ex.setText("“" + w.get("example", "") + "”")
            self.show_ex.show()
        else:
            self.show_ex.hide()

        # 清空旧图，异步加载单词配图
        self.show_img.clear()
        self._load_word_image(w["word"])

        self.show_hint.setText(
            "← → 翻看   ·   X 没学会   ·   Enter 开始拼写   ·   P 发音   ·   Esc 退出"
            if self.review_mode else
            "Enter / Space 开始拼写   ·   P 发音   ·   Esc 退出")
        self.setFocus()
        self._play_audio()

    def _load_word_image(self, word: str):
        """异步加载单词配图（本地 wordimg / 已有缓存），没有图就不占位"""
        self.show_img.clear()
        self.show_img.hide()

        def _apply(path: str, expected_word: str = word):
            if not self.current or self.current.get("word") != expected_word:
                return
            pm = QPixmap(path)
            if pm.isNull():
                return
            self.show_img.setPixmap(pm.scaledToHeight(160, Qt.SmoothTransformation))
            self.show_img.show()
            self._apply_spell_pixmap(pm, expected_word)

        ensure_word_image(word, _apply, hint=(self.current or {}).get("definition", ""))

    def _apply_spell_pixmap(self, pm: QPixmap, expected_word: str):
        # 拼写页不再展示玻璃配图卡，避免深色矩形压在壁纸上
        self.spell_img.hide()

    def _refresh_spell_image(self, word: str):
        self.spell_img.hide()

    def _enter_spell(self):
        self.showing = False
        self._show_spell(self.current)

    # ---------- 拼写 ----------
    def _render_spell_slots(self, typed: str, state: str = "normal"):
        """渲染横线：正常状态字母和下划线同色，光标位置用强调色标记；
        ok 整体绿色；bad 逐字母判对错——位置对且字母对 → 绿，错的字母 → 红"""
        target = self.current["word"].lower()
        n = len(target)
        cursor_pos = self.input.cursorPosition()
        if state == "ok":
            base_c = "#2ecc71"
            accent_c = base_c
        elif state == "bad":
            base_c = "#e74c3c"
            accent_c = base_c
        elif self._dark:
            base_c = "#ffffff"
            accent_c = "#6b93ff"
        else:
            base_c = "#1a1a2e"
            accent_c = "#4f7cff"
        parts = []
        for i in range(n):
            ch = typed[i] if i < len(typed) else "▁"
            if state == "bad":
                # 没敲到的位置（下划线）也标红，表示这里缺字母
                if i < len(typed):
                    color = "#2ecc71" if typed[i].lower() == target[i] else "#e74c3c"
                else:
                    color = "#e74c3c"
            else:
                color = accent_c if i == cursor_pos else base_c
            parts.append(f'<span style="color:{color}; font-weight:700;">{ch}</span>')
        self.spell_slots.setText("&nbsp;&nbsp;".join(parts))

    def _on_cursor_move(self, old, new):
        """按左右键移动光标时，重新渲染横线以显示光标位置"""
        if not self.current or self._flashing:
            return
        self._render_spell_slots(self.input.text(), self._input_state)

    def eventFilter(self, obj, ev):
        """拼写输入框：按什么键都来一声键击（字母、退格、方向键都算）"""
        if obj is self.input and ev.type() == QEvent.KeyPress:
            if self.settings.get("show_sound") and ev.key() not in (
                    Qt.Key_Shift, Qt.Key_Control, Qt.Key_Alt, Qt.Key_Meta,
                    Qt.Key_CapsLock, Qt.Key_NumLock):
                play_tick()
                try:
                    self.eq.pulse_key()
                except Exception as _e:
                    log.debug("忽略异常 L6084 <%s>: %s", "self.eq.pulse_key()", _e)
        return super().eventFilter(obj, ev)

    def _sync_slots_display(self, text: str):
        """把输入框内容实时显示到横线上：已输入字母 + 剩余下划线"""
        if not self.current:
            return
        # 用户一旦敲字母，立即停掉答案闪现，保证重新拼写一律白色
        if self._flashing and text.strip():
            self._stop_flash()
            self._input_state = "normal"
            self._judging = False  # 重敲开始，允许后续再次判定
            self.status.setText("再来一次")
            self.status.setStyleSheet("color:#f39c12; font-size:14px; background:transparent;")
        # 仍在闪现（空文本）时不覆盖，让答案提示继续
        if self._flashing:
            return
        self._render_spell_slots(text, self._input_state)
        # 打完最后一个字母自动提交（需开启且输入框可用）
        if (self.settings.get("auto_submit") and self.input.isEnabled()
                and len(text) == len(self.current["word"])):
            QTimer.singleShot(0, self._check_spell)

    def _show_spell(self, w):
        self.content.setCurrentIndex(1)
        self.needed_correct = 1  # 新词默认对1次即可
        self._judging = False  # 新词加载，判定标志复位
        # 先重置状态，避免 clear() 触发同步时残留上一个词的 ok/bad 颜色
        self._set_input_state("normal")
        self.spell_def.setText(w.get("definition", ""))
        self.spell_pos.setText(w.get("pos", ""))
        # 词长占位符：全下划线
        n = len(w["word"])
        self._render_spell_slots("", "normal")
        self.input.clear()
        self.input.setMaxLength(n)  # 限制输入字母数 = 正确答案长度
        self.input.setEnabled(True)
        self.input.setFocus()
        self._refresh_spell_image(w["word"])
        # 进入这个单词的拼写页就自动读一遍，和展示页保持一致
        self._play_audio()

    def _check_spell(self):
        if not self.current:
            return
        # 已判定（输入框被禁用）后忽略重复触发，避免重复加载跳过单词
        if not self.input.isEnabled():
            return
        # 同一答案正在判定时忽略（auto_submit 的 singleShot 与手动回车可能同时到达）
        # 但判定本来一瞬间就结束，超过 1.5 秒还挂着说明被卡住了，强制放行
        if self._judging and time.time() - self._judge_ts < 1.5:
            return
        # 答案正在逐字母闪：这时候回车等于"我看见了"，别重复记错
        if self._flashing:
            return
        typed = self.input.text().strip().lower()
        target = self.current["word"].lower()
        if not typed:
            # 空提交 = 不会：不敲字母直接回车，等于按"看一眼答案"
            self._judging = False
            self._input_state = "normal"
            self._render_spell_slots("", "normal")
            self._on_wrong("")
            return
        self._judging = True
        self._judge_ts = time.time()

        if typed == target:
            self._on_correct()
        else:
            self._on_wrong(typed)

    def _on_correct(self):
        self.tot_correct += 1
        if self.settings.get("show_sound"):
            play_correct()
        self._set_input_state("ok")
        self.input.setEnabled(False)

        # 记录
        if self.is_new and not self.progress.get_state(self.current["word"]):
            self.progress.add_new_word(self.current["word"])
        self.progress.record_result(self.current["word"], correct=True)
        self.progress.save()

        # 如果之前拼错过（needed_correct > 1），这次过掉但排到队尾
        if self.needed_correct > 1:
            self.status.setText("✓ 对了，这个词后面再出现一次")
            self.status.setStyleSheet("color:#f39c12; font-size:15px; font-weight:600; background:transparent;")
            # 排到队尾，再次出现时直接进拼写（review）
            self.queue.append(("review", self.current))
            QTimer.singleShot(600, self._load_next)
        else:
            self._count_passed()
            self.status.setText("✓ 正确")
            self.status.setStyleSheet("color:#2ecc71; font-size:16px; font-weight:700; background:transparent;")
            QTimer.singleShot(450, self._load_next)

    def _count_passed(self):
        """词最终通过时，按原始归属计数一次（去重，拼错重过不重复计）"""
        w = self.current["word"]
        if w in self._passed:
            return
        self._passed.add(w)
        kind = self._word_kind.get(w, "review")
        if kind == "new":
            self.tot_new += 1
        else:
            self.tot_review += 1
        # 记入当天累计额度：一天只发一份，退出重进不会重复发
        # 全库刷词（sweep）不占今天的复习额度
        if kind in ("new", "review"):
            try:
                self.progress.bump_today(kind)
            except Exception as _e:
                log.debug("忽略异常 L6199 <%s>: %s", "self.progress.bump_today(kind)", _e)

    def _retry_same_word(self):
        """同一个词再敲一次（错多了需要多对几次）"""
        self.input.clear()
        self.input.setEnabled(True)
        self._make_input_invisible()
        self._render_spell_slots("", "normal")
        self.input.setFocus()

    def _go_prev(self):
        """翻到上一个词，直接显示答案（不拼写）"""
        if not self.queue:
            return
        self.review_mode = True  # 回看模式
        self.index = (self.index - 1) % len(self.queue)
        kind, word = self.queue[self.index]
        self._show_word_preview(word)

    def _go_next(self):
        """翻到下一个已学词，不能超过当前学习进度"""
        if not self.queue:
            return
        if self.index >= self.learning_pos:
            return  # 已经到学习进度了，不能再往后
        self.review_mode = True
        self.index = self.index + 1
        kind, word = self.queue[self.index]
        self._show_word_preview(word)

    def _show_word_preview(self, w):
        """在新词展示页直接显示一个词的答案（不进拼写）"""
        self.current = w
        self.show_word.setText(syllable_html(w["word"], self._dot_c))
        unit = w.get("_unit") or self.bank.unit_title(w["word"]) or ""
        if unit:
            self.show_unit.setText(("单元 · " + unit) if "·" not in unit
                                   else "单元 · " + unit.replace("·", " · "))
            self.show_unit.show()
        else:
            self.show_unit.hide()
        self.show_phon.setText(w.get("phonetic", ""))
        self.show_pos.setText(w.get("pos", ""))
        self.show_def.setText(w.get("definition", ""))
        if w.get("example"):
            self.show_ex.setText("“" + w.get("example", "") + "”")
            self.show_ex.show()
        else:
            self.show_ex.hide()
        self.content.setCurrentIndex(0)
        self.status.setText("")
        # 根据位置显示/隐藏翻词按钮
        n = len(self.queue)
        # 回看时："上一个"有之前的词就显示，"下一个"没到学习进度才显示
        self.prev_btn.setVisible(n > 1 and self.index > 1)
        self.next_btn.setVisible(self.review_mode and self.index < self.learning_pos)
        # 回看时才显示没学会
        self.dontknow_btn.setVisible(self.review_mode)
        self.show_hint.setText(
            "← → 翻看   ·   X 没学会   ·   Enter 开始拼写   ·   P 发音   ·   Esc 退出")
        self.setFocus()
        self._play_audio()

    def _dont_know(self):
        """没学会：当前词重新排到队尾，稍后再拼一次"""
        if not self.current:
            return
        # 记录错
        self.progress.record_result(self.current["word"], correct=False)
        self.progress.save()
        # 重新排到队尾，再次出现直接进拼写
        self.queue.append(("review", self.current))
        # 从回看回到学习进度，继续学下一个未学词
        self.index = self.learning_pos
        self.review_mode = False
        QTimer.singleShot(200, self._load_next)

    def _on_wrong(self, typed: str = ""):
        self.tot_wrong += 1
        self.needed_correct += 1  # 错一次，需要多对一次
        self._judge_ts = time.time()
        self._last_typed = typed
        if self.settings.get("show_sound"):
            play_wrong()
        if typed:
            self.status.setText("✗ 错了，看一眼再敲")
        else:
            self.status.setText("✗ 不会就先看一眼，再敲一遍")
        self.status.setStyleSheet("color:#e74c3c; font-size:16px; font-weight:700; background:transparent;")

        if self.settings.get("show_animation"):
            self._shake()

        # 错时也记录（新词首次错）
        if self.is_new and not self.progress.get_state(self.current["word"]):
            self.progress.add_new_word(self.current["word"])
        self.progress.record_result(self.current["word"], correct=False)
        self.progress.save()

        # 先把状态复位为 normal（底色），但清空输入时屏蔽 textChanged：
        # 要先把“对绿错红”的对照留在横线上给用户看一眼
        self._stop_flash()
        self.input.setEnabled(True)
        self._set_input_state("normal")
        self.input.blockSignals(True)
        self.input.clear()
        self.input.blockSignals(False)
        self.input.setFocus()

        if typed:
            # 停一拍：按位置标色（位置对且字母对 → 绿，错的字母 → 红），之后再逐字母闪答案
            self._flashing = True
            self.shown_letters = 0
            self._render_spell_slots(typed, "bad")
            self._hold_timer = QTimer(self)
            self._hold_timer.setSingleShot(True)
            self._hold_timer.timeout.connect(self._flash_answer)
            self._hold_timer.start(650)
        else:
            # 空提交（不会）：没有对照可看，直接逐字母亮出答案
            self._flash_answer()

    def _stop_flash(self):
        """停止答案闪现（停定时器并清标志），保证后续输入不再被红色覆盖"""
        self._flashing = False
        for t in (self.letter_timer, getattr(self, "_hold_timer", None)):
            if t is not None:
                try:
                    t.stop()
                except Exception as _e:
                    log.debug("忽略异常 L6329 <%s>: %s", "t.stop()", _e)

    def _flash_answer(self):
        word = self.current["word"]
        self._flashing = True
        self.shown_letters = 0
        self._render_spell_slots("", "normal")

        self.letter_timer = QTimer(self)
        self.letter_timer.timeout.connect(lambda: self._reveal_letter(word))
        self.letter_timer.start(180)

    def _reveal_letter(self, word: str):
        # 守卫：用户已开始重敲（_flashing 已被清除），即使有排队的 timeout 也不再覆盖
        if not self._flashing:
            return
        self.shown_letters += 1
        # 刚才敲对的位置保持绿色，敲错的位置用红色亮出正确字母，未揭示的下划线保持正常色
        n = len(word)
        blank_c = "#ffffff" if self._dark else "#1a1a2e"
        target = word.lower()
        typed = (self._last_typed or "").lower()
        parts = []
        for i in range(n):
            if i < self.shown_letters:
                if i < len(typed) and typed[i] == target[i]:
                    c = "#2ecc71"
                else:
                    c = "#e74c3c"
                parts.append(f'<span style="color:{c}; font-weight:700;">{word[i]}</span>')
            else:
                parts.append(f'<span style="color:{blank_c}; font-weight:700;">_</span>')
        self.spell_slots.setText("&nbsp;&nbsp;".join(parts))

        if self.shown_letters >= n:
            self.letter_timer.stop()
            # 答案展示完就把锁放开：否则重敲、回车全被判定锁挡住，
            # 页面看起来就"卡死在红字上"，点什么都没反应
            self._flashing = False
            self._judging = False
            self.status.setText("照着再敲一遍")
            self.status.setStyleSheet("color:#f39c12; font-size:15px; font-weight:600; background:transparent;")
            self.input.setFocus()

    def _shake(self):
        if not self.settings.get("show_animation"):
            return
        try:
            start = self.content.pos()
            self.shake_anim.stop()
            self.shake_anim.setStartValue(start)
            self.shake_anim.setKeyValueAt(0.25, start + QPoint(-12, 0))
            self.shake_anim.setKeyValueAt(0.5, start + QPoint(12, 0))
            self.shake_anim.setKeyValueAt(0.75, start + QPoint(-6, 0))
            self.shake_anim.setEndValue(start)
            self.shake_anim.start()
        except Exception as _e:
            log.debug("忽略异常 L6386 <%s>: %s", "self.shake_anim.start()", _e)

    def _play_audio(self):
        if not self.current:
            return
        accent = self.settings.get("accent")
        # 播放声音（有本地缓存就播本地，同时把频谱轨迹喂给底部音阶）
        try:
            if sync_audio_device(self.audio_out):
                self.player.setAudioOutput(self.audio_out)
            src, track = audio_source_and_track(self.current["word"], accent)
            self.player.stop()
            self.player.setSource(QUrl.fromLocalFile(src) if src
                                  else QUrl(audio_url(self.current["word"], accent)))
            self.player.play()
            self.eq.play_track(track, (len(track) * 30.0) if track else 1500)
            prepare_audio_env(self.current["word"], accent)
        except Exception as _e:
            log.debug("忽略异常 L6404 <%s>: %s", "prepare_audio_env(self.current[\"word\"], accent)", _e)
        # 按钮动画
        try:
            self.speak_btn.setText("🔊 播放中...")
            self.speak_btn.setEnabled(False)
            self.spell_speak_btn.setText("🔊 播放中...")
            self.spell_speak_btn.setEnabled(False)
        except Exception as _e:
            log.debug("忽略异常 L6412 <%s>: %s", "self.spell_speak_btn.setEnabled(False)", _e)
        # 兜底：3秒后强制恢复
        QTimer.singleShot(3000, self._restore_speak_btn)

    def _restore_speak_btn(self):
        """恢复发音按钮状态（可重复调用）"""
        try:
            self.speak_btn.setText("🔊 发音")
            self.speak_btn.setEnabled(True)
            self.spell_speak_btn.setText("🔊 发音")
            self.spell_speak_btn.setEnabled(True)
        except Exception as _e:
            log.debug("忽略异常 L6424 <%s>: %s", "self.spell_speak_btn.setEnabled(True)", _e)

    def _finish(self):
        if self.settings.get("show_sound"):
            play_finish()
        self.finished.emit(self._summary())

    def _on_quit(self):
        if getattr(self, "_quit_open", False):
            return
        self._quit_open = True
        try:
            ok = ModernDialog.confirm(
                "确定要中断本次学习吗？\n已完成的进度会保留。",
                "退出学习", self, ok_text="中断学习", cancel_text="继续学习",
            )
        finally:
            self._quit_open = False
        if ok:
            self.back_home.emit()
        else:
            # 取消退出：把焦点还给当前页（拼写页回到隐藏输入框）
            if self.content.currentIndex() == 1:
                QTimer.singleShot(0, self.input.setFocus)
            else:
                QTimer.singleShot(0, self.setFocus)


# ============================================================
# 完成页
# ============================================================
class CheckMark(QWidget):
    """打卡完成标记：金色细环 + 手绘对勾，比字符 ✓ 干净"""

    def __init__(self, size=78, parent=None):
        super().__init__(parent)
        self._s = int(size)
        self.setFixedSize(self._s, self._s)
        self._color = QColor("#E3C08A")

    def set_color(self, c):
        self._color = QColor(c)
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        r = self._s / 2.0
        pen = QPen(self._color, max(2.0, self._s * 0.034))
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QPointF(r, r), r - pen.widthF() * 1.2, r - pen.widthF() * 1.2)
        # 对勾：两段折线，端点圆头
        pen2 = QPen(self._color, max(3.0, self._s * 0.062))
        pen2.setCapStyle(Qt.RoundCap)
        pen2.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen2)
        path = QPainterPath()
        path.moveTo(self._s * 0.31, self._s * 0.52)
        path.lineTo(self._s * 0.45, self._s * 0.66)
        path.lineTo(self._s * 0.71, self._s * 0.36)
        p.drawPath(path)
        p.end()


class DonePage(QWidget):
    go_home = Signal()
    save_card = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("donePage")
        self.setFocusPolicy(Qt.StrongFocus)
        self._dark = True
        self._bg_src = None
        self._bg_blur = None
        self._lum = 128.0

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addStretch()

        self.card = QFrame()
        self.card.setObjectName("doneCard")
        self.card.setFixedWidth(760)
        cl = QVBoxLayout(self.card)
        cl.setContentsMargins(40, 36, 40, 36)
        cl.setSpacing(16)
        cl.setAlignment(Qt.AlignHCenter)

        self.icon = CheckMark(82)
        self.icon.setStyleSheet("background:transparent;")

        self.title = QLabel("今日任务完成")
        self.title.setAlignment(Qt.AlignCenter)
        self.title.setStyleSheet("font-size:38px; font-weight:700; color:#223; background:transparent;")

        self.detail = QLabel("")
        self.detail.setAlignment(Qt.AlignCenter)
        self.detail.setStyleSheet("font-size:16px; color:#556; background:transparent;")

        # 收尾一句：不是空泛的"加油"，而是把今天这一趟交代清楚
        self.cheer = QLabel("")
        self.cheer.setAlignment(Qt.AlignCenter)
        self.cheer.setWordWrap(True)
        self.cheer.setStyleSheet("font-size:17px; color:#3c4658; background:transparent;")

        self.meta = QLabel("")
        self.meta.setAlignment(Qt.AlignCenter)
        self.meta.setStyleSheet("font-size:14px; color:#889; background:transparent;")

        # 打卡图：主按钮用香槟金，和界面里的金色焦点呼应
        save = QPushButton("保存打卡图")
        self.save_btn = save
        save.setFixedSize(200, 44)
        save.setCursor(Qt.PointingHandCursor)
        save.setFocusPolicy(Qt.StrongFocus)
        hint(save, "生成一张今日打卡海报，保存到图片文件夹")
        save.clicked.connect(self.save_card.emit)

        back = QPushButton("返回主页")
        self.back_btn = back
        back.setFixedSize(200, 44)
        back.setCursor(Qt.PointingHandCursor)
        back.setFocusPolicy(Qt.StrongFocus)
        back.clicked.connect(self.go_home.emit)

        cl.addWidget(self.icon, 0, Qt.AlignHCenter)
        cl.addWidget(self.title)
        cl.addWidget(self.cheer)
        cl.addWidget(self.detail)
        cl.addWidget(self.meta)
        cl.addSpacing(14)
        for b in (save, back):
            sh = QGraphicsDropShadowEffect(b)
            sh.setBlurRadius(20)
            sh.setOffset(0, 5)
            sh.setColor(QColor(0, 0, 0, 70))
            b.setGraphicsEffect(sh)
        row = QHBoxLayout()
        row.setSpacing(14)
        row.addStretch()
        row.addWidget(save)
        row.addWidget(back)
        row.addStretch()
        cl.addLayout(row)

        root.addWidget(self.card, 0, Qt.AlignHCenter)
        root.addStretch()

    # ---------- 背景 ----------
    def set_background(self, pm: QPixmap):
        if pm.isNull():
            return
        self._bg_src = pm
        self._bg_blur = None
        self._lum = pixmap_luminance(pm)
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        if self._bg_src is not None:
            p.drawPixmap(self.rect(), self._bg_src)
            paint_veil(p, self.width(), self.height(), self._dark, self._lum)
            # 中间一条几乎看不出来的雾带，只为了让文字压得住复杂壁纸
            w, h = self.width(), self.height()
            g = QLinearGradient(0, h * 0.18, 0, h * 0.92)
            if self._dark:
                c = QColor(4, 7, 12)
                mid = 108
            else:
                c = QColor(255, 255, 255)
                mid = 120
            g.setColorAt(0.0, QColor(c.red(), c.green(), c.blue(), 0))
            g.setColorAt(0.34, QColor(c.red(), c.green(), c.blue(), mid))
            g.setColorAt(0.66, QColor(c.red(), c.green(), c.blue(), mid))
            g.setColorAt(1.0, QColor(c.red(), c.green(), c.blue(), 0))
            p.fillRect(QRectF(0, h * 0.18, w, h * 0.74), g)
        p.end()

    def apply_theme(self, dark: bool):
        self._dark = bool(dark)
        # 不再用深色卡片，文字直接浮在壁纸上
        self.card.setStyleSheet("QFrame#doneCard { background:transparent; border:none; }")
        if dark:
            self.icon.set_color("#E3C08A")
            self.title.setStyleSheet("font-size:38px; font-weight:700; color:#ffffff; background:transparent;")
            self.cheer.setStyleSheet("font-size:17px; color:#ecd7ae; background:transparent;")
            self.detail.setStyleSheet("font-size:16px; color:#e2e6f2; background:transparent;")
            self.meta.setStyleSheet("font-size:14px; color:#cfd4e2; background:transparent;")
            self.save_btn.setStyleSheet(
                "QPushButton { background:#E3C08A; color:#241d12; border:none;"
                " border-radius:22px; font-size:16px; font-weight:600; }"
                "QPushButton:hover { background:#efd2a4; }"
                "QPushButton:focus { border:2px solid rgba(255,255,255,200); }")
            self.back_btn.setStyleSheet(
                "QPushButton { background:#1c2331; color:#ffffff;"
                " border:1px solid rgba(255,255,255,110); border-radius:22px;"
                " font-size:16px; font-weight:500; }"
                "QPushButton:hover { background:#252e3f; }"
                "QPushButton:focus { border:2px solid #E3C08A; }")
        else:
            self.icon.set_color("#B08A4E")
            self.title.setStyleSheet("font-size:38px; font-weight:700; color:#1e2634; background:transparent;")
            self.cheer.setStyleSheet("font-size:17px; color:#7a5a2a; background:transparent;")
            self.detail.setStyleSheet("font-size:16px; color:#2c3444; background:transparent;")
            self.meta.setStyleSheet("font-size:14px; color:#3c4658; background:transparent;")
            self.save_btn.setStyleSheet(
                "QPushButton { background:#B9803C; color:#ffffff; border:none;"
                " border-radius:22px; font-size:16px; font-weight:600; }"
                "QPushButton:hover { background:#c98f49; }"
                "QPushButton:focus { border:2px solid #1e2634; }")
            self.back_btn.setStyleSheet(
                "QPushButton { background:#ffffff; color:#1e2634;"
                " border:1px solid rgba(30,38,52,120); border-radius:22px;"
                " font-size:16px; font-weight:500; }"
                "QPushButton:hover { background:#f4f6fa; }"
                "QPushButton:focus { border:2px solid #B9803C; }")
        for wd in (self.title, self.cheer, self.detail, self.meta):
            text_halo(wd, dark)
        self.update()

    def keyPressEvent(self, e):
        # 焦点落在按钮上时按钮自己处理；页面本身按 Enter / Space 也直接回主页
        if e.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            if not isinstance(QApplication.focusWidget(), QAbstractButton):
                self.go_home.emit()
                e.accept()
                return
        super().keyPressEvent(e)

    def showEvent(self, e):
        super().showEvent(e)
        QTimer.singleShot(0, self.back_btn.setFocus)

    def set_stats(self, s: dict):
        self.detail.setText(
            f"新学 {s['new']} 个 · 复习 {s['review']} 个 · 对 {s['correct']} 次 · 错 {s['wrong']} 次"
        )
        cheer = s.get("cheer")
        if cheer:
            self.cheer.setText(cheer)
            self.cheer.show()
        else:
            self.cheer.hide()
        meta = s.get("meta")
        if meta:
            self.meta.setText(meta)
            self.meta.show()
        else:
            self.meta.hide()


# ============================================================
# 错词本
# ============================================================
class WrongWordsPage(QWidget):
    go_home = Signal()
    practice_clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("wrongWordsPage")
        self._dark = False
        self._bg_src = None
        self._bg_blur = None
        self._lum = 128.0
        self.back_btn = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(40, 30 + TITLEBAR_H, 40, 30)
        lay.setSpacing(15)

        head = QHBoxLayout()
        self.title_lbl = QLabel("错词本")
        self.title_lbl.setStyleSheet("font-size:24px; font-weight:700;")
        head.addWidget(self.title_lbl)
        head.addStretch()
        self.count_lbl = QLabel("")
        self.count_lbl.setStyleSheet("font-size:14px;")
        head.addWidget(self.count_lbl)
        lay.addLayout(head)

        # 列表
        self.list = QListWidget()
        self.list.setFont(self.font())
        lay.addWidget(self.list, 1)

        # 底部按钮
        btn_row = QHBoxLayout()
        back_btn = QPushButton("返回")
        self.back_btn = back_btn
        back_btn.setFixedSize(100, 38)
        back_btn.setCursor(Qt.PointingHandCursor)
        back_btn.setStyleSheet(
            "QPushButton { background:white; color:#667; border:1px solid #ccd;"
            " border-radius:19px; }"
            "QPushButton:focus { border:2px solid #d6b37a; }"
        )
        back_btn.clicked.connect(self.go_home.emit)
        self.practice_btn = QPushButton("🔁 重练错词")
        self.practice_btn.setFixedSize(160, 38)
        self.practice_btn.setCursor(Qt.PointingHandCursor)
        self.practice_btn.setStyleSheet(
            "QPushButton { background:#4f7cff; color:white; border:none;"
            " border-radius:19px; font-weight:600; }"
            "QPushButton:hover { background:#6b93ff; }"
            "QPushButton:focus { border:2px solid #d6b37a; }"
        )
        self.practice_btn.clicked.connect(self.practice_clicked.emit)
        btn_row.addWidget(back_btn)
        btn_row.addStretch()
        btn_row.addWidget(self.practice_btn)
        lay.addLayout(btn_row)

    # ---------- 背景 ----------
    def set_background(self, pm: QPixmap):
        if pm.isNull():
            return
        self._bg_src = pm
        self._bg_blur = None
        self._lum = pixmap_luminance(pm)
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        paint_page_backdrop(self, p, self._dark, 40)
        p.end()

    def apply_theme(self, dark: bool):
        """白天/夜间切换错词本的标题与按钮配色"""
        self._dark = bool(dark)
        if self.back_btn is None:
            return
        if dark:
            self.back_btn.setStyleSheet(
                "QPushButton { background:rgba(255,255,255,30); color:#ffffff;"
                " border:1px solid rgba(255,255,255,70); border-radius:19px; }"
                "QPushButton:hover { background:rgba(255,255,255,55); }")
            self.list.setStyleSheet(
                "QListWidget { background:rgba(10,14,24,172); color:#ffffff;"
                " border:1px solid rgba(255,255,255,30); border-radius:14px; padding:8px;"
                " font-size:14px; }"
                "QListWidget:focus { border:2px solid #d6b37a; }"
                "QListWidget::item { padding:10px; border-bottom:1px solid rgba(255,255,255,20); }"
                "QListWidget::item:selected { background:rgba(107,147,255,90); }")
        else:
            self.back_btn.setStyleSheet(
                "QPushButton { background:rgba(255,255,255,215); color:#4f596d;"
                " border:1px solid rgba(255,255,255,235); border-radius:19px; }"
                "QPushButton:hover { border:1px solid #4f7cff; }")
            self.list.setStyleSheet(
                "QListWidget { background:rgba(255,255,255,125); color:#223;"
                " border:1px solid rgba(255,255,255,160); border-radius:14px; padding:8px; }"
                "QListWidget:focus { border:2px solid #d6b37a; }"
                "QListWidget::item { padding:10px; border-bottom:1px solid rgba(80,100,140,18); }"
                "QListWidget::item:selected { background:rgba(79,124,255,36); }")
        self.update()

    def showEvent(self, e):
        super().showEvent(e)
        QTimer.singleShot(0, self.list.setFocus)

    def set_wrong_words(self, rows: list):
        """rows: [(word_dict, wrong_count, correct_count), ...]"""
        self.list.clear()
        self.count_lbl.setText(f"共 {len(rows)} 个错词")
        if not rows:
            QListWidgetItem("太棒了，还没有错词 🎉", self.list)
            self.practice_btn.setEnabled(False)
            return
        self.practice_btn.setEnabled(True)
        for w, wc, cc in rows:
            item = QListWidgetItem(
                f"  {w['word']:<18}  {w.get('phonetic',''):<16}  "
                f"{w.get('definition','')}   ❌{wc}  ✓{cc}"
            )
            self.list.addItem(item)


# ============================================================
# 常驻查词页（全量搜索 + 在线详细用法）
# ============================================================
class LookupPage(QWidget):
    back_clicked = Signal()
    _online_ready = Signal(str, object)   # token, 在线结果（None=失败）

    def __init__(self, settings, bank, parent=None):
        super().__init__(parent)
        self.setObjectName("lookupPage")
        self.settings = settings
        self.bank = bank
        self._dark = False
        self._all_words = []
        self._index = {}
        self._cur_word = ""
        self._local_item = None
        self._online_r = None
        self._init_audio()
        self._online_ready.connect(self._fill_online)
        self._build_index()
        self._init_colors()
        self._build_ui()
        self._apply_style()

    # ---------- 全量索引（不受分册过滤） ----------
    def set_bank(self, bank):
        self.bank = bank
        self._build_index()

    def _build_index(self):
        data = getattr(self.bank, "all_data", None)
        if data is None:
            data = self.bank.all_words()
        self._index = {w["word"].lower(): w for w in data}
        self._all_words = sorted(self._index.keys())

    # ---------- 配色 ----------
    def _init_colors(self):
        if self._dark:
            self._c = dict(
                bg="transparent", card="rgba(14,18,30,148)", border="rgba(255,255,255,30)",
                text="#ffffff", sub="#c3c8da", field="rgba(255,255,255,14)",
                field_border="rgba(255,255,255,42)", accent="#6b93ff",
                tag_bg="rgba(107,147,255,40)", en="#dfe6ff", zh="#c6cce0")
        else:
            self._c = dict(
                bg="transparent", card="rgba(255,255,255,247)", border="rgba(70,88,120,26)",
                text="#1b2130", sub="#39414f", field="rgba(255,255,255,246)",
                field_border="rgba(95,115,150,46)", accent="#4f7cff",
                tag_bg="rgba(79,124,255,26)", en="#2b3556", zh="#505870")

    def apply_theme(self, dark):
        self._dark = dark
        self._init_colors()
        if hasattr(self, "search"):
            self._apply_style()
            if self._cur_word:
                self._render_body()

    # ---------- 背景 ----------
    def set_background(self, pm: QPixmap):
        if pm.isNull():
            return
        self._bg_src = pm
        self._bg_blur = None
        self._lum = pixmap_luminance(pm)
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        paint_page_backdrop(self, p, self._dark, 38)
        p.end()

    # ---------- UI ----------
    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)

        # 顶部固定条：返回键钉在页面左上角，不随内容滚动
        header = QWidget()
        header.setFixedHeight(58 + TITLEBAR_H)
        header.setStyleSheet("background:transparent;")
        hlay = QHBoxLayout(header)
        hlay.setContentsMargins(20, 14 + TITLEBAR_H, 20, 0)
        self.back_btn = QPushButton("← 返回")
        self.back_btn.setFixedSize(96, 38)
        self.back_btn.setCursor(Qt.PointingHandCursor)
        self.back_btn.clicked.connect(self.back_clicked.emit)
        hlay.addWidget(self.back_btn)
        hlay.addStretch()
        root.addWidget(header)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll = scroll

        wrap = QWidget()
        col = QVBoxLayout(wrap)
        col.setContentsMargins(60, 16, 60, 40)
        col.setSpacing(16)

        self.title = QLabel("查词")
        self.title.setObjectName("title")
        self.subtitle = QLabel("搜索整个词库；联网时查看详细用法、例句与词组")
        self.subtitle.setObjectName("subtitle")
        col.addWidget(self.title)
        col.addWidget(self.subtitle)

        self.search = QLineEdit()
        self.search.setPlaceholderText("输入英文单词，回车查询；↑↓ 选择建议")
        self.search.setMinimumHeight(48)
        self.search.textChanged.connect(self._on_text)
        self.search.returnPressed.connect(self._on_enter)
        self.search.installEventFilter(self)
        col.addWidget(self.search)

        self.suggest = QListWidget()
        self.suggest.setMaximumHeight(190)
        self.suggest.itemClicked.connect(self._on_item_click)
        self.suggest.hide()
        col.addWidget(self.suggest)

        self.result_card = QFrame()
        self.result_card.setObjectName("lookupResult")
        rc = QVBoxLayout(self.result_card)
        rc.setContentsMargins(28, 24, 28, 26)
        rc.setSpacing(10)

        toprow = QHBoxLayout()
        self.word_lbl = QLabel("")
        self.speak_btn = QPushButton("🔊 发音")
        self.speak_btn.setCursor(Qt.PointingHandCursor)
        self.speak_btn.clicked.connect(self._speak)
        toprow.addWidget(self.word_lbl)
        toprow.addStretch()
        toprow.addWidget(self.speak_btn)
        rc.addLayout(toprow)

        self.phon_lbl = QLabel("")
        rc.addWidget(self.phon_lbl)
        self.status_lbl = QLabel("")
        rc.addWidget(self.status_lbl)
        self.body_lbl = QLabel("")
        self.body_lbl.setWordWrap(True)
        self.body_lbl.setTextFormat(Qt.RichText)
        rc.addWidget(self.body_lbl)
        self.result_card.hide()
        col.addWidget(self.result_card)
        col.addStretch()

        scroll.setWidget(wrap)
        root.addWidget(scroll)

    # ---------- 搜索建议 ----------
    def eventFilter(self, obj, e):
        if obj is self.search and e.type() == QEvent.KeyPress:
            if e.key() == Qt.Key_Down:
                self._move_sel(1); return True
            if e.key() == Qt.Key_Up:
                self._move_sel(-1); return True
        return super().eventFilter(obj, e)

    def _on_text(self, text):
        q = text.strip().lower()
        if not q:
            self.suggest.hide(); return
        matches = self._match(q, 8)
        self.suggest.clear()
        for m in matches:
            self.suggest.addItem(QListWidgetItem(m))
        if matches:
            self.suggest.setCurrentRow(0)
            self.suggest.show()
        else:
            self.suggest.hide()

    def _match(self, q, limit):
        prefix, contain = [], []
        for w in self._all_words:
            if w.startswith(q):
                prefix.append(w)
                if len(prefix) >= limit:
                    return prefix
            elif q in w:
                contain.append(w)
        return (prefix + contain)[:limit]

    def _move_sel(self, delta):
        if not self.suggest.isVisible() or self.suggest.count() == 0:
            return
        row = (self.suggest.currentRow() + delta) % self.suggest.count()
        self.suggest.setCurrentRow(row)

    def _on_item_click(self, item):
        self._do_query(item.text())

    def _on_enter(self):
        if self.suggest.isVisible() and self.suggest.currentItem() is not None:
            self._do_query(self.suggest.currentItem().text())
            return
        q = self.search.text().strip().lower()
        if q:
            self._do_query(q)

    # ---------- 查询 ----------
    def _do_query(self, key):
        key = key.strip().lower()
        if not key:
            return
        self.suggest.hide()
        if self.search.text().lower() != key:
            self.search.setText(key)
        self._cur_word = key
        self._local_item = self._index.get(key)
        self._online_r = None
        self.result_card.show()
        self.word_lbl.setText(syllable_html(key))
        if self._local_item:
            phon = self._local_item.get("phonetic", "")
            self.phon_lbl.setText(("音标 /%s/" % phon) if phon else "")
        else:
            self.phon_lbl.setText("")
        self._render_body()

        if network_online():
            self.status_lbl.setText("在线查询中…")
            token = key

            def work():
                r = online_lookup(token)
                if r is None:
                    s = online_suggest(token)
                    r = {"_suggest": s} if s else None
                self._online_ready.emit(token, r)

            run_async(work)
        else:
            self.status_lbl.setText("离线 · 仅本地词库")

    def _fill_online(self, token, r):
        if token != self._cur_word:
            return
        self._online_r = r
        if r is None:
            self.status_lbl.setText("在线查询失败 · 仅显示本地结果")
        elif "_suggest" in r:
            self.status_lbl.setText("在线 · 有道词典（基础释义）")
        else:
            self.status_lbl.setText("在线 · 有道词典（详细用法）")
        self._render_body()

    # ---------- 渲染 ----------
    def _render_body(self):
        html = self._local_block(self._local_item)
        if self._online_r is not None:
            html += self._online_block(self._online_r)
        self.body_lbl.setText(html)

    def _sec_title(self, text):
        return ('<div style="font-size:15px; font-weight:700; color:%s;'
                'margin-bottom:6px;">%s</div>' % (self._c["accent"], text))

    def _local_block(self, item):
        c = self._c
        parts = [self._sec_title("本地词库")]
        if not item:
            parts.append('<span style="color:%s;">本地词库未收录该词，'
                         '联网后可查看在线结果</span>' % c["sub"])
            return "".join(parts)
        if item.get("pos"):
            parts.append('<div style="color:%s; font-weight:600;">%s</div>'
                         % (c["accent"], item["pos"]))
        if item.get("definition"):
            parts.append('<div style="font-size:18px; color:%s; line-height:160%%;">'
                         '%s</div>' % (c["text"], item["definition"]))
        if item.get("example"):
            parts.append('<div style="color:%s; font-size:13px; margin-top:8px;">'
                         '例：%s</div>' % (c["sub"], item["example"]))
        return "".join(parts)

    def _online_block(self, r):
        c = self._c
        parts = ['<div style="margin-top:20px;">%s</div>'
                 % self._sec_title("在线详细")]

        if r.get("_suggest"):
            parts.append('<div style="font-size:16px; color:%s; line-height:160%%;">'
                         '%s</div>' % (c["text"], r["_suggest"]))
            return "".join(parts)

        if r.get("exam_types"):
            tags = "".join(
                '<span style="background:%s; color:%s; border-radius:8px;'
                'padding:2px 9px; font-size:12px; margin-right:6px;">%s</span>'
                % (c["tag_bg"], c["accent"], t)
                for t in r["exam_types"][:6])
            parts.append('<div style="margin:4px 0 8px;">%s</div>' % tags)

        for d in r.get("defs", []):
            for it in d["items"]:
                parts.append('<div style="color:%s; font-size:16px; line-height:160%%;">'
                             '%s</div>' % (c["text"], it))

        if r.get("forms"):
            fs = "；".join('%s %s' % (f["name"], f["value"])
                           for f in r["forms"])
            parts.append('<div style="color:%s; font-size:13px; margin-top:8px;">%s</div>'
                         % (c["sub"], fs))

        if r.get("examples"):
            parts.append('<div style="margin-top:12px; color:%s; font-weight:600;">例句</div>'
                         % c["text"])
            for e in r["examples"]:
                parts.append(
                    '<div style="color:%s; margin-top:6px;">%s</div>'
                    '<div style="color:%s;">%s</div>'
                    % (c["en"], e["en"], c["zh"], e["zh"]))

        if r.get("synonyms"):
            parts.append('<div style="margin-top:12px; color:%s; font-weight:600;">同义词</div>'
                         % c["text"])
            for s in r["synonyms"]:
                words = "、".join(s["words"])
                parts.append(
                    '<div style="color:%s; margin-top:4px;">%s '
                    '<span style="color:%s;">%s</span></div>'
                    % (c["en"], words, c["sub"], s.get("tran", "")))

        if r.get("phrases"):
            parts.append('<div style="margin-top:12px; color:%s; font-weight:600;">常用词组</div>'
                         % c["text"])
            for p in r["phrases"]:
                parts.append(
                    '<div style="color:%s; margin-top:4px;">%s</div>'
                    '<div style="color:%s;">%s</div>'
                    % (c["en"], p["phrase"], c["sub"], p["meaning"]))
        return "".join(parts)

    # ---------- 发音 ----------
    def _init_audio(self):
        self.player = QMediaPlayer(self)
        self.audio_out = QAudioOutput(self)
        self.player.setAudioOutput(self.audio_out)
        self.audio_out.setVolume(1.0)
        self.player.errorOccurred.connect(
            lambda err, msg: on_audio_error(self, err, msg))

    def _speak(self):
        if not self._cur_word:
            return
        try:
            if sync_audio_device(self.audio_out):
                self.player.setAudioOutput(self.audio_out)
            self.player.setSource(QUrl(audio_url(
                self._cur_word, self.settings.get("accent"))))
            self.player.play()
        except Exception as _e:
            log.debug("忽略异常 L7163 <%s>: %s", "self.player.play()", _e)
        self.speak_btn.setText("🔊 播放中…")
        self.speak_btn.setEnabled(False)
        QTimer.singleShot(1200, self._restore_speak)

    def _restore_speak(self):
        self.speak_btn.setText("🔊 发音")
        self.speak_btn.setEnabled(True)

    # ---------- 显示 ----------
    def showEvent(self, e):
        super().showEvent(e)
        self._build_index()
        self._scroll.verticalScrollBar().setValue(0)
        QTimer.singleShot(0, self.search.setFocus)

    # ---------- 样式 ----------
    def _apply_style(self):
        c = self._c
        self.setStyleSheet("""
            #lookupPage, QScrollArea, QScrollArea > QWidget > QWidget {
                background: transparent;
            }
            QLabel { background: transparent; }
            #title { color:%s; font-size:30px; font-weight:700; }
            #subtitle { color:%s; font-size:15px; font-weight:600; }
            QLineEdit {
                background:%s; color:%s; border:2px solid %s;
                border-radius:12px; padding:0 16px; font-size:16px;
            }
            QLineEdit:focus { border:2px solid %s; }
            QListWidget {
                background:%s; color:%s; border:1px solid %s;
                border-radius:10px; padding:4px;
            }
            QListWidget::item { padding:7px 10px; border-radius:6px; }
            QListWidget::item:selected { background:%s; color:#ffffff; }
            #lookupResult {
                background:%s; border:1px solid %s; border-radius:16px;
            }
            #word_lbl_id { color:%s; font-size:38px; font-weight:700; }
            #lookupResult QLabel { color:%s; }
            QPushButton {
                background:%s; color:%s; border:1px solid %s;
                border-radius:18px; padding:8px 18px;
            }
            QPushButton:hover { border:1px solid %s; }
            QPushButton:focus { border:2px solid #d6b37a; }
            QScrollBar:vertical { background:transparent; width:10px; margin:2px; }
            QScrollBar::handle:vertical { background:%s; border-radius:5px; min-height:30px; }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height:0; }
        """ % (c["text"], c["sub"], c["field"], c["text"],
               c["field_border"], c["accent"], c["field"], c["text"],
               c["field_border"], c["accent"], c["card"], c["border"],
               c["text"], c["text"], c["field"], c["text"],
               c["field_border"], c["accent"], c["sub"]))
        self._scroll.viewport().setAutoFillBackground(False)
        self.word_lbl.setObjectName("word_lbl_id")


# ============================================================
# 现代滑动开关（替代原生复选框）
# ============================================================
class ToggleSwitch(QWidget):
    toggled = Signal(bool)

    def __init__(self, text: str, dark: bool, parent=None):
        super().__init__(parent)
        self._on = False
        self._dark = dark
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(12)

        self.track = QFrame()
        self.track.setFixedSize(48, 26)
        # 视觉元素不拦截鼠标，点击统一穿透到 ToggleSwitch
        self.track.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.knob = QFrame(self.track)
        self.knob.setFixedSize(20, 20)
        self.knob.move(3, 3)
        self.knob.setStyleSheet("QFrame { background:#ffffff; border-radius:10px; }")
        self.knob.setAttribute(Qt.WA_TransparentForMouseEvents)

        self.label = QLabel(text)
        self.label.setStyleSheet("font-size:15px; background:transparent;")
        row.addWidget(self.track)
        row.addWidget(self.label)
        row.addStretch()
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self._anim = None
        # 轨道颜色（用于平滑颜色过渡）
        self._on_color = QColor("#4f7cff")
        self._off_color = QColor("#3a3a52" if dark else "#d3d7e0")
        self._track_color = QColor(self._off_color)
        self._apply_visual(animate=False)

    def _get_track_color(self):
        return self._track_color

    def _set_track_color(self, c):
        self._track_color = QColor(c)
        self._refresh_track_style()

    def _refresh_track_style(self):
        hexc = QColor(self._track_color).name()
        # 焦点环画在轨道自身边框上：子控件后绘制，父控件画的环会被盖住
        border = "#d6b37a" if self.hasFocus() else hexc
        self.track.setStyleSheet(
            f"QFrame {{ background:{hexc}; border:2px solid {border};"
            " border-radius:13px; }")

    trackColor = Property(QColor, _get_track_color, _set_track_color)

    def isChecked(self):
        return self._on

    def setChecked(self, value: bool):
        if bool(value) == self._on:
            return
        self._on = bool(value)
        self._apply_visual(animate=self.isVisible())
        self.toggled.emit(self._on)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.setFocus(Qt.MouseFocusReason)
            self.setChecked(not self._on)
        super().mousePressEvent(e)

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter):
            self.setChecked(not self._on)
            e.accept()
            return
        if e.key() in (Qt.Key_Left, Qt.Key_Right):
            self.setChecked(e.key() == Qt.Key_Right)
            e.accept()
            return
        super().keyPressEvent(e)

    def focusInEvent(self, e):
        super().focusInEvent(e)
        self._refresh_track_style()

    def focusOutEvent(self, e):
        super().focusOutEvent(e)
        self._refresh_track_style()

    def paintEvent(self, e):
        super().paintEvent(e)

    def _apply_visual(self, animate: bool = True):
        target_x = 25 if self._on else 3
        target_color = self._on_color if self._on else self._off_color
        if not animate:
            self._set_track_color(target_color)
            self.knob.move(target_x, 3)
            return
        group = QParallelAnimationGroup(self)
        # 圆钮：弹性过冲，果冻感
        a_knob = QPropertyAnimation(self.knob, b"pos", self)
        a_knob.setDuration(300)
        a_knob.setStartValue(self.knob.pos())
        a_knob.setEndValue(QPoint(target_x, 3))
        a_knob.setEasingCurve(QEasingCurve.OutBack)
        # 轨道颜色：平滑过渡
        a_color = QPropertyAnimation(self, b"trackColor", self)
        a_color.setDuration(260)
        a_color.setStartValue(QColor(self._track_color))
        a_color.setEndValue(QColor(target_color))
        a_color.setEasingCurve(QEasingCurve.InOutQuad)
        group.addAnimation(a_knob)
        group.addAnimation(a_color)
        self._anim = group
        group.start()


# ============================================================
# 设置页
# ============================================================
class SettingsPage(QWidget):
    saved = Signal()
    back_clicked = Signal()
    theme_changed = Signal(str)
    wallpaper_changed = Signal(str)
    check_update_requested = Signal()
    uninstall_requested = Signal()
    bank_changed = Signal()

    def __init__(self, settings: Settings, progress: ProgressStore = None, parent=None):
        super().__init__(parent)
        self.setObjectName("settingsPage")
        self.settings = settings
        self.progress = progress
        self._bg_src = None
        self._bg_blur = None
        self._lum = 128.0

        mode = settings.get("theme") or "system"
        self._dark = is_system_dark() if mode == "system" else (mode == "dark")
        self._init_colors()

        self._wrappers = []      # 参与入场动画的元素
        self._anims = []         # 持有动画引用，防止被回收
        self._entered = False
        self._card_shadows = []  # (card, shadow)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # 顶部固定条：返回键钉在页面左上角，不随内容滚动
        topbar = QWidget()
        topbar.setFixedHeight(58 + TITLEBAR_H)
        topbar.setStyleSheet("background:transparent;")
        tlay = QHBoxLayout(topbar)
        tlay.setContentsMargins(20, 14 + TITLEBAR_H, 20, 0)
        self.back_btn = QPushButton("← 返回")
        self.back_btn.setFixedSize(96, 38)
        self.back_btn.setCursor(Qt.PointingHandCursor)
        self.back_btn.setStyleSheet(f"""
            QPushButton {{ background:{self._c['card']}; color:{self._c['text']};
                border:1px solid {self._c['card_border']}; border-radius:19px; font-size:14px; }}
            QPushButton:hover {{ border:1px solid {self._c['outline']};
                color:{self._c['outline']}; }}
            QPushButton:focus {{ border:2px solid #d6b37a; }}
        """)
        self.back_btn.installEventFilter(self)
        self.back_btn.clicked.connect(self.back_clicked.emit)
        tlay.addWidget(self.back_btn)
        tlay.addStretch()
        root.addWidget(topbar)

        # 可滚动容器
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll = scroll
        scroll.setStyleSheet(f"""
            QScrollArea, QScrollArea > QWidget > QWidget {{ background:transparent; border:none; }}
            QScrollBar:vertical {{ background:transparent; width:10px; margin:4px 0; }}
            QScrollBar::handle:vertical {{ background:{self._c['scroll_handle']};
                border-radius:5px; min-height:30px; }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height:0; }}
            QScrollBar::add-page, QScrollBar::sub-page {{ background:transparent; }}
        """)
        scroll.setFocusPolicy(Qt.NoFocus)
        scroll.viewport().setFocusPolicy(Qt.NoFocus)
        scroll.viewport().setAutoFillBackground(False)
        container = QWidget()
        container.setStyleSheet("background:transparent;")
        cl = QVBoxLayout(container)
        cl.setContentsMargins(40, 26, 40, 30)
        cl.setSpacing(18)

        center = QHBoxLayout()
        center.addStretch()
        column = QWidget()
        column.setMaximumWidth(940)
        column.setMinimumWidth(560)
        column.setStyleSheet("background:transparent;")
        cv = QVBoxLayout(column)
        cv.setContentsMargins(0, 0, 0, 0)
        cv.setSpacing(18)
        center.addWidget(column, 1)
        center.addStretch()
        cl.addLayout(center)
        scroll.setWidget(container)
        root.addWidget(scroll)

        self._build_controls()
        self._build_layout(cv)
        # 主题模式改动即时生效（不用等保存）
        self.theme.currentIndexChanged.connect(self._on_theme_changed)
        self._save_sc = QShortcut(QKeySequence("Ctrl+S"), self)
        self._save_sc.setContext(Qt.WidgetWithChildrenShortcut)
        self._save_sc.activated.connect(self._save)

    def _on_theme_changed(self, _idx):
        mode = self.theme.currentData()
        if mode == (self.settings.get("theme") or "system"):
            return
        self.settings.set("theme", mode)
        self.theme_changed.emit(mode)

    # ---------- 背景 ----------
    def set_background(self, pm: QPixmap):
        if pm.isNull():
            return
        self._bg_src = pm
        self._bg_blur = None
        self._lum = pixmap_luminance(pm)
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        paint_page_backdrop(self, p, self._dark, 42)
        p.end()

    # ---------- 配色 ----------
    def _init_colors(self):
        if self._dark:
            self._c = dict(
                card="rgba(14,18,30,148)", card_border="rgba(255,255,255,30)",
                text="#ffffff", sub="#c3c8da",
                combo_bg="rgba(255,255,255,14)", combo_border="rgba(255,255,255,42)",
                shadow=(0, 0, 0, 80),
                outline="#6b93ff", scroll_handle="rgba(255,255,255,70)")
        else:
            self._c = dict(
                card="rgba(255,255,255,247)", card_border="rgba(70,88,120,26)",
                text="#1b2130", sub="#39414f",
                combo_bg="rgba(255,255,255,248)", combo_border="rgba(95,115,150,46)",
                shadow=(40, 55, 110, 26),
                outline="#4f7cff", scroll_handle="rgba(90,105,135,80)")

    # ---------- 实例化所有控件 ----------
    def _build_controls(self):
        s = self.settings
        self.bank_combo = QComboBox()
        self.bank_combo.addItem("高考（人教版）", "gaokao")
        self.bank_combo.addItem("考研", "kaoyan")
        self.bank_combo.addItem("雅思", "ielts")
        bk = s.get("bank") or "kaoyan"
        self.bank_combo.setCurrentIndex(
            {"gaokao": 0, "kaoyan": 1, "ielts": 2}.get(bk, 1))
        self.bank_combo.currentIndexChanged.connect(self._update_bank_ui)

        self.book_combo = QComboBox()
        self.book_combo.addItem("全部", "all")
        for b in GAOKAO_BOOKS:
            self.book_combo.addItem(b, b)
        bi = self.book_combo.findData(s.get("book_filter") or "all")
        self.book_combo.setCurrentIndex(bi if bi >= 0 else 0)

        self.daily = QComboBox()
        for n in [10, 20, 30, 50, 80, 100]:
            self.daily.addItem(str(n), n)
        self.daily.setCurrentText(str(s.get("daily_new")))

        self.review_cap = QComboBox()
        for n in [60, 90, 120, 150, 200]:
            self.review_cap.addItem(str(n), n)
        self.review_cap.addItem("不限", 0)
        try:
            rc = int(s.get("review_cap") or 120)
        except Exception:
            rc = 120
        idx = self.review_cap.findData(rc)
        self.review_cap.setCurrentIndex(idx if idx >= 0 else 2)

        self.accent = QComboBox()
        self.accent.addItem("美音", "us")
        self.accent.addItem("英音", "uk")
        self.accent.setCurrentIndex(0 if s.get("accent") == "us" else 1)

        self.theme = QComboBox()
        self.theme.addItem("跟随系统", "system")
        self.theme.addItem("浅色（白天）", "light")
        self.theme.addItem("深色（黑夜）", "dark")
        t = s.get("theme") or "system"
        self.theme.setCurrentIndex({"system": 0, "light": 1, "dark": 2}.get(t, 0))

        self.wall_combo = QComboBox()
        self.wall_combo.addItem("必应每日壁纸", "bing")
        self.wall_combo.addItem("自定义壁纸", "custom")
        ws = s.get("wallpaper_source") or "bing"
        self.wall_combo.setCurrentIndex(1 if ws == "custom" else 0)

        self.wall_mgr = self._outline_btn("管理壁纸库…")
        self.wall_mgr.clicked.connect(self._open_wallpapers)
        self.wall_combo.currentIndexChanged.connect(self._on_wall_combo_changed)

        for c in (self.bank_combo, self.book_combo, self.daily,
                  self.review_cap, self.accent, self.theme, self.wall_combo):
            self._style_combo(c)

        self.cb_example = self._make_toggle("新词页显示例句", "show_example")
        self.cb_phon = self._make_toggle("新词页显示音标", "show_phonetic")
        self.cb_anim = self._make_toggle("拼写错误时抖动动画", "show_animation")
        self.cb_sound = self._make_toggle("音效（键击 / 点击 / 提示音）", "show_sound")
        self.cb_auto = self._make_toggle("打完最后一个字母自动提交（不用按回车）",
                                         "auto_submit")
        self.cb_browse = self._make_toggle("今日学习先整体过一遍", "browse_first")
        if s.get("browse_first") is None:
            self.cb_browse.setChecked(True)
        self.cb_update = self._make_toggle("自动检查更新（启动后后台检查，有新版本再询问）",
                                           "auto_update")

    # ---------- 布局 ----------
    def _build_layout(self, cv):
        # 顶部标题区
        header = QWidget()
        header.setStyleSheet("background:transparent;")
        hl = QVBoxLayout(header)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.setSpacing(8)
        big = QLabel("设置")
        big.setStyleSheet(
            f"font-size:32px; font-weight:800; color:{self._c['text']}; background:transparent;")
        sub = QLabel("个性化你的学习与拼写体验")
        sub.setStyleSheet(
            f"font-size:15px; font-weight:600; color:"
            f"{'#c7cce0' if self._dark else '#2b3245'}; background:transparent;")
        hl.addWidget(big)
        hl.addWidget(sub)
        kbd = QLabel("Tab 切换控件 · 空格开关 · 改动自动保存 · Esc 返回")
        hint_color = "#dde3f5" if self._dark else "#1f2739"
        kbd.setStyleSheet(
            f"font-size:13px; font-weight:700; color:{hint_color};"
            " background:transparent;")
        hl.addWidget(kbd)
        self._wrappers.append(header)
        cv.addWidget(header)

        # 卡片 1：词库
        b1 = self._make_card("词库选择")
        h, _ = self._field("词库", self.bank_combo)
        b1.addLayout(h)
        hb, self.book_label = self._field("教材分册", self.book_combo)
        b1.addLayout(hb)
        cv.addWidget(self._wrappers[-1])

        # 卡片 2：学习偏好
        b2 = self._make_card("学习偏好")
        for label, w in [("每日新词", self.daily), ("每日复习上限", self.review_cap),
                         ("发音", self.accent), ("主题模式", self.theme)]:
            h, _ = self._field(label, w)
            b2.addLayout(h)
        cv.addWidget(self._wrappers[-1])

        # 卡片 3：显示与交互
        b3 = self._make_card("显示与交互")
        for t in (self.cb_example, self.cb_phon, self.cb_anim,
                  self.cb_sound, self.cb_auto, self.cb_browse, self.cb_update):
            b3.addWidget(t)
        cv.addWidget(self._wrappers[-1])

        # 卡片 3.5：壁纸
        bw = self._make_card("壁纸")
        hw, _ = self._field("壁纸来源", self.wall_combo)
        bw.addLayout(hw)
        wr = QHBoxLayout()
        wr.addSpacing(108)
        wr.addWidget(self.wall_mgr)
        wr.addStretch()
        bw.addLayout(wr)
        cv.addWidget(self._wrappers[-1])

        # 卡片 4：数据管理
        b4 = self._make_card("数据管理")
        exp = self._outline_btn("导出进度（备份）")
        imp = self._outline_btn("导入进度（恢复）")
        exp.clicked.connect(self._export_progress)
        imp.clicked.connect(self._import_progress)
        br = QHBoxLayout()
        br.addWidget(exp)
        br.addSpacing(12)
        br.addWidget(imp)
        br.addStretch()
        b4.addLayout(br)

        # 第二行：检查更新 / 打开日志目录 / 版本号
        self.update_btn = self._outline_btn("检查更新")
        self.update_btn.clicked.connect(self.check_update_requested.emit)
        self.log_btn = self._outline_btn("打开日志目录")
        self.log_btn.clicked.connect(self._open_log_dir)
        self.version_label = QLabel(f"v{APP_VERSION} · {BUILD_DATE}")
        self.version_label.setStyleSheet(
            f"font-size:12px; color:{self._c['sub']}; background:transparent;")
        br2 = QHBoxLayout()
        br2.addWidget(self.update_btn)
        br2.addSpacing(12)
        br2.addWidget(self.log_btn)
        br2.addStretch()
        br2.addWidget(self.version_label)
        b4.addLayout(br2)

        # 第三行：卸载
        self.uninstall_btn = QPushButton("卸载 WordSpell")
        self.uninstall_btn.setFixedHeight(42)
        self.uninstall_btn.setCursor(Qt.PointingHandCursor)
        self.uninstall_btn.setStyleSheet("""
            QPushButton { background:transparent; color:#e5484d;
                border:1px solid #e5484d; border-radius:10px;
                font-size:14px; font-weight:600; padding:0 18px; }
            QPushButton:hover { background:#e5484d; color:#fff; }
            QPushButton:pressed { background:#c8353a; color:#fff; }
            QPushButton:focus { border:2px solid #d6b37a; }
        """)
        self.uninstall_btn.installEventFilter(self)
        self.uninstall_btn.clicked.connect(self.uninstall_requested.emit)
        urow = QHBoxLayout()
        urow.addWidget(self.uninstall_btn)
        urow.addStretch()
        b4.addLayout(urow)

        self.save_hint = QLabel("✓ 设置改动会自动保存，无需手动确认")
        self.save_hint.setStyleSheet(
            f"font-size:13px; color:{self._c['sub']}; background:transparent;")
        shrow = QHBoxLayout()
        shrow.addWidget(self.save_hint)
        shrow.addStretch()
        b4.addLayout(shrow)
        cv.addWidget(self._wrappers[-1])

        # 自动保存：改动即时落盘并生效，不再需要点“保存设置”
        self.bank_combo.currentIndexChanged.connect(self._on_bank_changed)
        self.book_combo.currentIndexChanged.connect(self._on_bank_changed)
        self.daily.currentIndexChanged.connect(self._auto_save)
        self.review_cap.currentIndexChanged.connect(self._auto_save)
        self.accent.currentIndexChanged.connect(self._auto_save)
        for tog in (self.cb_example, self.cb_phon, self.cb_anim,
                    self.cb_sound, self.cb_auto, self.cb_browse, self.cb_update):
            tog.toggled.connect(self._auto_save)

        self._update_bank_ui()

    # ---------- 复用控件构造 ----------
    def _make_card(self, title):
        wrapper = QWidget()
        wrapper.setStyleSheet("background:transparent;")
        wl = QVBoxLayout(wrapper)
        wl.setContentsMargins(0, 0, 0, 0)
        card = QFrame()
        card.setObjectName("settingsCard")
        card.setStyleSheet(
            f"QFrame#settingsCard {{ background:{self._c['card']};"
            f" border:1px solid {self._c['card_border']}; border-radius:16px; }}")
        sh = QGraphicsDropShadowEffect()
        sh.setBlurRadius(28)
        sh.setOffset(0, 8)
        r, g, b, a = self._c["shadow"]
        sh.setColor(QColor(r, g, b, a))
        card.setGraphicsEffect(sh)
        self._card_shadows.append((card, sh))

        body = QVBoxLayout(card)
        body.setContentsMargins(26, 22, 26, 24)
        body.setSpacing(16)

        th = QHBoxLayout()
        th.setSpacing(10)
        bar = QFrame()
        bar.setFixedSize(4, 18)
        bar.setStyleSheet(
            f"background:{self._c['outline']}; border-radius:2px;")
        tl = QLabel(title)
        tl.setStyleSheet(
            f"font-size:16px; font-weight:700; color:{self._c['text']}; background:transparent;")
        th.addWidget(bar)
        th.addWidget(tl)
        th.addStretch()
        body.addLayout(th)

        wl.addWidget(card)
        self._wrappers.append(wrapper)
        return body

    # ---------- 滚轮：下拉框不跟着变，交给页面滚动 ----------
    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.Wheel and isinstance(obj, QComboBox):
            sb = self._scroll.verticalScrollBar()
            QApplication.sendEvent(sb, ev)
            return True
        if ev.type() == QEvent.FocusIn and isinstance(obj, QWidget):
            # 键盘 Tab 到可视区外的控件时，自动滚过去
            QTimer.singleShot(0, lambda w=obj: self._scroll.ensureWidgetVisible(w, 24, 24))
        return super().eventFilter(obj, ev)

    def _style_combo(self, c):
        c.installEventFilter(self)
        c.setFixedHeight(40)
        c.setCursor(Qt.PointingHandCursor)
        c.setStyleSheet(f"""
            QComboBox {{ background:{self._c['combo_bg']}; color:{self._c['text']};
                border:1px solid {self._c['combo_border']}; border-radius:10px;
                padding:0 12px; font-size:14px; min-width:170px; }}
            QComboBox:hover {{ border:1px solid {self._c['outline']}; }}
            QComboBox:focus {{ border:2px solid #d6b37a; }}
            QComboBox::drop-down {{ border:none; width:28px; }}
            QComboBox QAbstractItemView {{ background:{self._c['combo_bg']};
                color:{self._c['text']}; selection-background-color:{self._c['outline']};
                selection-color:#fff; border:1px solid {self._c['combo_border']};
                border-radius:8px; padding:6px; outline:none; }}
        """)

    def _field(self, label, widget):
        h = QHBoxLayout()
        h.setSpacing(12)
        lab = QLabel(label)
        lab.setFixedWidth(96)
        lab.setStyleSheet(
            f"font-size:15px; color:{self._c['text']}; background:transparent;")
        h.addWidget(lab)
        h.addWidget(widget, 1)
        return h, lab

    def _make_toggle(self, text, key):
        t = ToggleSwitch(text, self._dark)
        t.label.setStyleSheet(
            f"font-size:15px; color:{self._c['text']}; background:transparent;")
        t.setChecked(bool(self.settings.get(key)))
        t.installEventFilter(self)
        return t

    def _outline_btn(self, text):
        b = QPushButton(text)
        b.setFixedHeight(42)
        b.setCursor(Qt.PointingHandCursor)
        b.setStyleSheet(f"""
            QPushButton {{ background:transparent; color:{self._c['outline']};
                border:1px solid {self._c['outline']}; border-radius:10px;
                font-size:14px; font-weight:600; padding:0 18px; }}
            QPushButton:hover {{ background:{self._c['outline']}; color:#fff; }}
            QPushButton:pressed {{ background:#3f66e0; }}
            QPushButton:focus {{ border:2px solid #d6b37a; }}
        """)
        b.installEventFilter(self)
        return b

    # ---------- 入场动画 ----------
    def showEvent(self, e):
        super().showEvent(e)
        self._scroll.verticalScrollBar().setValue(0)
        if not self._entered:
            self._entered = True
            QTimer.singleShot(40, self._play_entrance)

    def _play_entrance(self):
        # 只用透明度渐入：在 QScrollArea 里移动布局控件会让卡片互相压住
        for i, w in enumerate(self._wrappers):
            eff = QGraphicsOpacityEffect(w)
            eff.setOpacity(0.0)
            w.setGraphicsEffect(eff)

            a_o = QPropertyAnimation(eff, b"opacity", w)
            a_o.setStartValue(0.0)
            a_o.setEndValue(1.0)
            a_o.setDuration(560)
            a_o.setEasingCurve(QEasingCurve.OutQuint)

            group = QParallelAnimationGroup(w)
            group.addAnimation(a_o)

            def _finish(w=w):
                # 收尾：移除透明效果以回归正常渲染，再强制重绘
                w.setGraphicsEffect(None)
                w.update()

            group.finished.connect(_finish)
            delay = 70 * i
            QTimer.singleShot(delay, group.start)
            self._anims.append(group)
        # 兜底：万一动画被最小化/切窗口打断，卡片会卡在全透明看不见。
        # 2 秒后统一收掉透明效果，保证设置页一定有内容
        QTimer.singleShot(2200, self._force_entrance_done)

    def _force_entrance_done(self):
        for w in self._wrappers:
            try:
                if w.graphicsEffect() is not None:
                    w.setGraphicsEffect(None)
                w.update()
            except Exception as _e:
                log.debug("忽略异常 L7786 <%s>: %s", "w.update()", _e)
        self.update()

    def _update_bank_ui(self, *args):
        is_gk = self.bank_combo.currentData() == "gaokao"
        self.book_label.setEnabled(is_gk)
        self.book_combo.setEnabled(is_gk)

    def _on_wall_combo_changed(self, _idx):
        """选中壁纸来源立即生效，不用等“保存设置”"""
        src = self.wall_combo.currentData() or "bing"
        if src == "custom":
            name = self.settings.get("wallpaper_file") or ""
            if not name or not os.path.exists(wallpaper_path(name)):
                QTimer.singleShot(0, self._open_wallpapers)
                return
        self.settings.set("wallpaper_source", src)
        self.wallpaper_changed.emit(self.settings.get("wallpaper_file") or "")

    def _open_wallpapers(self):
        cur = self.settings.get("wallpaper_file") or ""
        if cur and not os.path.exists(wallpaper_path(cur)):
            cur = ""
        dlg = WallpaperDialog(cur, self, dark=self._dark)
        if dlg.exec() == QDialog.Accepted and dlg.chosen_name():
            name = dlg.chosen_name()
            self.settings.set("wallpaper_file", name)
            self.settings.set("wallpaper_source", "custom")
            already = self.wall_combo.currentData() == "custom"
            self.wall_combo.setCurrentIndex(self.wall_combo.findData("custom"))
            if already:
                # 索引没变化时不会触发 currentIndexChanged，手动通知一次
                self.wallpaper_changed.emit(name)

    def _persist(self):
        """把当前所有控件值写进 settings（settings.set 会立即原子落盘）"""
        bank_key = self.bank_combo.currentData()
        self.settings.set("bank", bank_key)
        if bank_key == "gaokao":
            self.settings.set("book_filter", self.book_combo.currentData())
        else:
            self.settings.set("book_filter", "all")
        self.settings.set("daily_new", int(self.daily.currentData()))
        self.settings.set("review_cap", int(self.review_cap.currentData()))
        self.settings.set("accent", self.accent.currentData())
        self.settings.set("theme", self.theme.currentData())
        self.settings.set("show_example", self.cb_example.isChecked())
        self.settings.set("show_phonetic", self.cb_phon.isChecked())
        self.settings.set("show_animation", self.cb_anim.isChecked())
        self.settings.set("show_sound", self.cb_sound.isChecked())
        self.settings.set("auto_submit", self.cb_auto.isChecked())
        self.settings.set("browse_first", self.cb_browse.isChecked())
        self.settings.set("auto_update", self.cb_update.isChecked())

    def _flash_autosaved(self):
        now = time.time()
        if now - getattr(self, "_autosave_at", 0.0) < 0.9:
            return
        self._autosave_at = now
        show_toast(self, "已保存", 1100)

    def _auto_save(self, *args):
        """单个选项改动后即时保存（不跳回主页、不重载词库）"""
        self._persist()
        self._flash_autosaved()

    def _on_bank_changed(self, *args):
        """切换词库 / 教材分册：保存并通知主窗口重载词库"""
        self._persist()
        self._flash_autosaved()
        self.bank_changed.emit()

    def _save(self):
        self._persist()
        self._flash_autosaved()
        self.saved.emit()

    def _open_log_dir(self):
        d = ws_log.logs_dir()
        try:
            if os.name != "nt":
                raise RuntimeError("仅支持 Windows 资源管理器打开")
            os.startfile(d)
        except Exception as _e:
            log.warning("打开日志目录失败：%s", _e)
            ModernDialog.info(f"无法打开日志目录：\n{d}\n\n{_e}", "打开失败", self)

    def _export_progress(self):
        if not self.progress:
            return
        path, _ = QFileDialog.getSaveFileName(self, "导出进度", "wordspell_backup.json", "JSON (*.json)")
        if path:
            self.progress.export_json(path)
            ModernDialog.info(f"进度已保存到：\n{path}", "已导出", self)

    def _import_progress(self):
        if not self.progress:
            return
        path, _ = QFileDialog.getOpenFileName(self, "导入进度", "", "JSON (*.json)")
        if path:
            ok = self.progress.import_json(path)
            if ok:
                ModernDialog.info("进度已恢复。", "已导入", self)
                self.saved.emit()
            else:
                ModernDialog.info("文件格式不正确。", "导入失败", self)


# ============================================================
# 主窗口
# ============================================================
class _UpdateBridge(QObject):
    """后台线程 → 主线程的信号桥"""
    checked = Signal(object)
    downloaded = Signal(object)
    progress = Signal(object)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME + " · 拼写记单词")
        self.resize(WINDOW_W, WINDOW_H)
        self.setMinimumSize(WINDOW_W, WINDOW_H)

        # 窗口图标
        icon_path = os.path.join(core.resource_dir(), "assets", "icon.png")
        if os.path.exists(icon_path):
            self.setWindowIcon(QIcon(icon_path))

        # 初始化数据
        data_dir = app_data_dir()
        quotes_path = os.path.join(DATA_DIR, "quotes.json")

        self.settings = Settings(os.path.join(data_dir, "settings.json"))
        self.progress = ProgressStore(os.path.join(data_dir, "progress.json"))
        self.progress.reset_daily_if_new_day()
        # 存档损坏自动恢复时，启动后告知用户
        self._load_notes = []
        for _label, _st in (("设置", self.settings.load_status),
                            ("学习进度", self.progress.load_status)):
            if _st == "restored":
                self._load_notes.append(f"{_label}：存档损坏，已从备份自动恢复。")
            elif _st == "corrupt":
                self._load_notes.append(
                    f"{_label}：存档与备份均已损坏，已重置（原文件改名保留在数据目录）。")
        if self._load_notes:
            log.warning("启动恢复提示：%s", " / ".join(self._load_notes))
            QTimer.singleShot(500, self._show_recovery_notice)

        bank_key = self.settings.get("bank") or "kaoyan"
        if bank_key not in BANK_FILES:
            bank_key = "kaoyan"
        book_filter = self.settings.get("book_filter") or "all"
        self.bank = WordBank(
            os.path.join(DATA_DIR, BANK_FILES[bank_key]),
            book_filter if bank_key == "gaokao" else None)

        # 页面栈
        self.stack = QStackedWidget()
        self.setCentralWidget(self.stack)

        # 自绘标题栏（原生标题栏在 nativeEvent 里去掉了，见 WM_NCCALCSIZE）
        self.tb = TitleBar(self)
        self.tb.raise_()
        self._first_show_done = False

        self.home = HomePage()
        self.session = SessionPage(self.settings, self.bank, self.progress)
        self.done = DonePage()
        self.settings_page = SettingsPage(self.settings, self.progress)
        self.wrong_page = WrongWordsPage()
        self.lookup_page = LookupPage(self.settings, self.bank)
        self.browse_page = BrowsePage(self.settings, self.progress, self.bank)
        self.sweep_page = SweepSpellPage(self.settings, self.bank, self.progress)
        self.confuse_page = ConfusePage(self.settings, self.bank, self.progress)

        self.stack.addWidget(self.home)      # 0
        self.stack.addWidget(self.session)   # 1
        self.stack.addWidget(self.done)      # 2
        self.stack.addWidget(self.settings_page)  # 3
        self.stack.addWidget(self.wrong_page)    # 4
        self.stack.addWidget(self.lookup_page)   # 5
        self.stack.addWidget(self.browse_page)   # 6
        self.stack.addWidget(self.sweep_page)    # 7
        self.stack.addWidget(self.confuse_page)  # 8

        # 信号
        self.home.start_clicked.connect(self._start_session)
        self.home.sweep_clicked.connect(self._start_sweep)
        self.home.enter_clicked.connect(self._on_home_enter)
        self.home.wrong_clicked.connect(self._show_wrong_page)
        self.home.settings_clicked.connect(self._show_settings_page)
        self.home.lookup_clicked.connect(self._show_lookup)
        self.home.confuse_clicked.connect(self._start_confuse)
        self.home.wrong_btn.clicked.connect(self._show_wrong_page)  # 双保险
        self.home.quote_clicked.connect(self._next_quote)
        self.session.finished.connect(self._on_session_done)
        self.session.back_home.connect(self._go_home)
        self.done.go_home.connect(self._go_home)
        self.done.save_card.connect(self._save_checkin_card)
        self.settings_page.saved.connect(self._on_settings_saved)
        self.settings_page.bank_changed.connect(self._reload_bank)
        self.settings_page.back_clicked.connect(self._go_home)
        self.settings_page.theme_changed.connect(self._on_theme_changed)
        self.settings_page.wallpaper_changed.connect(self._on_wallpaper_changed)
        self.wrong_page.go_home.connect(self._go_home)
        self.wrong_page.practice_clicked.connect(self._start_wrong_practice)
        self.lookup_page.back_clicked.connect(self._go_home)

        # 全局：点任何按钮 / 开关都来一声轻点（统一的手感，不用逐个按钮去挂）
        QApplication.instance().installEventFilter(self)

        # 每次启动都显示键位提示；淡出后本次会话不再出现，下次启动重新出现
        self.home.stats_fan.set_hint(True)
        self.home.hint_dismissed.connect(self._on_hint_dismissed)

        # 今日学习第一步：浏览页
        self.browse_page.back_home.connect(self._go_home)
        self.sweep_page.back_home.connect(self._go_home)
        self.confuse_page.back_home.connect(self._go_home)
        self.sweep_page.finished.connect(self._on_sweep_spell_done)

        # 去掉原生菜单栏（左上角齿轮替代）
        self.menuBar().hide()

        # 加载名句：本地精选为主，后台再悄悄补几句古诗文
        self._quotes = self._load_quotes(quotes_path)
        self._last_quote = ""
        self._quote_bag = []
        self._quote_extra = []
        self._quote_fetching = False
        self._quote_result = None
        QTimer.singleShot(5000, self._prefetch_quotes)
        # 开屏金句从洗好的牌堆里抽：每次启动换一句，不再固定某一条
        self._set_quote(self._next_quote_text())

        # 异步下载 Bing 壁纸
        self._apply_wallpaper()

        # 应用主题
        self.apply_theme()

        # 刷新主页数字
        self._refresh_home()

        # 全局快捷键：ESC 返回上一页
        self.sc_esc = QShortcut(QKeySequence("Escape"), self)
        self.sc_esc.activated.connect(self._global_esc)

        # 启动后把键盘焦点落在主页，方向键/回车立即可用
        QTimer.singleShot(0, self.home.setFocus)

        # 自动更新：后台静默检查（可在设置里关闭）
        self._update_bridge = _UpdateBridge(self)
        self._update_bridge.checked.connect(self._on_update_checked)
        self._update_bridge.downloaded.connect(self._on_update_downloaded)
        self._update_bridge.progress.connect(self._on_update_progress)
        self._update_checking = False
        self._update_downloading = False
        self._update_dialog = None
        self._update_silent = True
        self.settings_page.check_update_requested.connect(self._manual_check_update)
        self.settings_page.uninstall_requested.connect(self._on_uninstall_requested)
        if bool(self.settings.get("auto_update")):
            QTimer.singleShot(6000, self._auto_check_update)

    # ---------- 更新 / 恢复提示 ----------
    def _show_recovery_notice(self):
        try:
            ModernDialog.info("\n".join(self._load_notes), "存档已恢复", self)
        except Exception:
            log.exception("显示恢复提示失败")

    def _auto_check_update(self):
        self._check_update(silent=True)

    def _manual_check_update(self):
        self._check_update(silent=False)

    def _on_uninstall_requested(self):
        try:
            local = os.environ.get("LOCALAPPDATA") or ""
            install = os.path.join(local, "Programs", "WordSpell") if local else "（未知）"
            data = ws_update.app_data_dir()
        except Exception:
            install = "（未知）"
            data = "（未知）"
        msg = ("确定要卸载 WordSpell 吗？\n\n"
               "将删除以下内容（不可恢复）：\n"
               f"· 程序目录：{install}\n"
               f"· 学习数据与设置：{data}\n"
               "· 桌面快捷方式\n\n"
               "如需保留学习进度，请先取消，并在「数据管理」中导出备份。")
        if not ModernDialog.confirm_danger(msg, "卸载 WordSpell", self,
                                           ok_text="卸载", cancel_text="取消"):
            return
        try:
            ws_update.uninstall()
        except Exception as e:
            log.exception("启动卸载失败")
            ModernDialog.info(f"无法开始卸载：\n{e}", "卸载失败", self)
            return
        log.info("已开始卸载：清理程序、数据与快捷方式后自动退出")
        QTimer.singleShot(300, QApplication.instance().quit)

    def _check_update(self, silent=False):
        if self._update_checking:
            if not silent:
                show_toast(self, "正在检查更新，请稍候…", 1600)
            return
        self._update_checking = True
        self._update_silent = silent
        if not silent:
            show_toast(self, "正在检查更新…", 1600)
        log.info("开始检查更新（%s）", "后台" if silent else "手动")
        bridge = self._update_bridge

        def work():
            try:
                info = ws_update.check_for_update()
                bridge.checked.emit({"ok": True, "info": info})
            except Exception as e:
                bridge.checked.emit({"ok": False, "error": str(e)})

        threading.Thread(target=work, daemon=True, name="update-check").start()

    def _on_update_checked(self, res):
        self._update_checking = False
        silent = self._update_silent
        if not res.get("ok"):
            err = res.get("error") or "未知错误"
            log.warning("检查更新失败：%s", err)
            if not silent:
                ModernDialog.info(f"检查更新失败：\n{err}", "检查更新", self)
            return
        info = res.get("info") or {}
        if not info.get("has_update"):
            log.info("检查更新：已是最新版本 v%s", APP_VERSION)
            if not silent:
                ModernDialog.info(f"当前已是最新版本 v{APP_VERSION}。", "检查更新", self)
            return
        notes = (info.get("notes") or "").strip()
        if len(notes) > 500:
            notes = notes[:500] + "…"
        msg = f"发现新版本 v{info.get('version')}（当前 v{APP_VERSION}）"
        if notes:
            msg += f"\n\n{notes}"
        msg += "\n\n是否下载并安装？"
        log.info("发现新版本 v%s", info.get("version"))
        if ModernDialog.confirm(msg, "发现新版本", self,
                                ok_text="立即更新", cancel_text="稍后"):
            self._download_update(info)

    def _close_update_dialog(self):
        d = getattr(self, "_update_dialog", None)
        self._update_dialog = None
        if d is not None:
            try:
                d.close_force()
                d.deleteLater()
            except Exception as _e:
                log.debug("关闭更新进度窗失败：%s", _e)

    def _download_update(self, info):
        if self._update_downloading:
            return
        self._update_downloading = True
        ver = info.get("version")
        try:
            self._update_dialog = UpdateProgressDialog(ver, self)
            self._update_dialog.show()
            self._update_dialog.raise_()
        except Exception:
            self._update_dialog = None
            log.exception("创建更新进度窗失败")
        bridge = self._update_bridge
        last = [0.0]

        def on_prog(done, total):
            now = time.time()
            if now - last[0] < 0.2:
                return
            last[0] = now
            bridge.progress.emit({"done": done, "total": total, "version": ver})

        def work():
            try:
                path = ws_update.download_update(info, progress_cb=on_prog)
                bridge.downloaded.emit({"ok": True, "info": info, "path": path})
            except Exception as e:
                bridge.downloaded.emit({"ok": False, "error": str(e)})

        threading.Thread(target=work, daemon=True, name="update-download").start()

    def _on_update_progress(self, res):
        if not getattr(self, "_update_downloading", False):
            return
        d = getattr(self, "_update_dialog", None)
        if d is not None:
            d.set_progress(int(res.get("done") or 0), int(res.get("total") or 0))

    def _on_update_downloaded(self, res):
        self._update_downloading = False
        if not res.get("ok"):
            self._close_update_dialog()
            err = res.get("error") or "未知错误"
            log.warning("下载更新失败：%s", err)
            ModernDialog.info(f"下载更新失败：\n{err}", "更新失败", self)
            return
        info = res.get("info") or {}
        path = res.get("path") or ""
        # 傻瓜式更新：下载并通过校验后直接替换、自动重启，不再弹第二次确认
        ver = info.get("version")
        d = getattr(self, "_update_dialog", None)
        if d is not None:
            d.set_finished()
        try:
            QApplication.processEvents()
        except Exception as _e:
            log.debug("刷新更新进度窗失败：%s", _e)
        try:
            ws_update.apply_update(path)
        except Exception as e:
            self._close_update_dialog()
            log.exception("启动更新替换失败")
            ModernDialog.info(f"无法开始更新：\n{e}", "更新失败", self)
            return
        log.info("更新包已就绪，自动替换并重启（v%s）", ver)
        QTimer.singleShot(300, QApplication.instance().quit)

    def keyPressEvent(self, e):
        # 非对话框页面的按钮默认不响应 Enter，这里统一补上
        if e.key() in (Qt.Key_Return, Qt.Key_Enter):
            fw = QApplication.focusWidget()
            if isinstance(fw, QAbstractButton) and fw.isEnabled():
                fw.click()
                e.accept()
                return
        super().keyPressEvent(e)

    def _global_esc(self):
        """ESC 万能返回：当前页面不是主页就返回主页/上一页"""
        w = self.stack.currentWidget()
        if w == self.session:
            self.session.exit_session()
        elif w == self.settings_page:
            self.stack.setCurrentWidget(self.home)
            self.home.setFocus()
        elif w == self.wrong_page:
            self.stack.setCurrentWidget(self.home)
            self.home.setFocus()
        elif w == self.lookup_page:
            self.stack.setCurrentWidget(self.home)
            self.home.setFocus()
        elif w == self.browse_page:
            self.browse_page._exit()
        elif w == self.sweep_page:
            self.sweep_page._exit()
        elif w == self.confuse_page:
            self.confuse_page._exit()
        elif w == self.done:
            self.stack.setCurrentWidget(self.home)
            self.home.setFocus()

    def _browse_first(self) -> bool:
        v = self.settings.get("browse_first")
        return True if v is None else bool(v)

    def _on_browse_phase_done(self, items):
        """浏览阶段结束：这一批词全部进入拼写（认识的也要拼）"""
        if not items:
            ModernDialog.info("今天没有需要学的词。", "今日学习", self)
            self._go_home()
            return
        self.stack.setCurrentWidget(self.session)
        self.session.start_items(items, skip_intro=True)

    # ---------- 全局点击音效 ----------
    def eventFilter(self, obj, ev):
        """点按钮、拨开关、按回车触发按钮，都来一声轻点"""
        t = ev.type()
        on = bool(self.settings.get("show_sound"))
        if t == QEvent.MouseButtonPress:
            if on and isinstance(obj, StatsFan):
                play_card(1)    # 点主页转盘上的卡片：一声轻亮的弹片
            elif on and isinstance(obj, (QAbstractButton, ToggleSwitch)):
                play_click()
        elif t == QEvent.KeyPress:
            if on and ev.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
                if isinstance(QApplication.focusWidget(),
                              (QAbstractButton, ToggleSwitch)):
                    play_click()
        return super().eventFilter(obj, ev)

    # ---------- 全库拼写（每周一遍，只拼不浏览） ----------
    def _sweep_words(self):
        """当前词库全部词，按单元顺序：同一主题的词会连着出现"""
        words = []
        for _title, ws in self.bank.units():
            words.extend(ws)
        return words

    def _start_sweep(self):
        words = self._sweep_words()
        total = len(words)
        if total == 0:
            ModernDialog.info("当前词库还没有词。", "全库拼写", self)
            return

        today = datetime.date.today()

        def recent(ds):
            try:
                return (today - datetime.date.fromisoformat(ds)).days < 7
            except Exception:
                return False

        snap = self.progress.sweep_snapshot()
        if not snap["start"] or not recent(snap["start"]):
            snap = self.progress.sweep_new_cycle()
        elif snap["done"] and recent(snap["done"]):
            if not ModernDialog.confirm(
                    "本周的全库拼写已经刷完一遍了，要再刷一遍吗？",
                    "全库拼写", self, ok_text="再刷一遍", cancel_text="算了"):
                return
            snap = self.progress.sweep_new_cycle()

        pos = min(max(0, int(snap["pos"])), total)
        if pos >= total:
            snap = self.progress.sweep_new_cycle()
            pos = 0

        self.stack.setCurrentWidget(self.sweep_page)
        self.sweep_page.start_sweep(words, start=pos, on_pos=self._sweep_step)
        self.sweep_page.input.setFocus()

    def _sweep_step(self, seen):
        # 每拼完一个词就存断点（一次写盘几毫秒，换取随时退出都不丢位置）
        try:
            self.progress.sweep_set_pos(seen)
        except Exception as _e:
            log.debug("忽略异常 L8117 <%s>: %s", "self.progress.sweep_set_pos(seen)", _e)

    def _on_sweep_spell_done(self, stats):
        total = len(self._sweep_words())
        if int(stats.get("total", 0)) >= total:
            try:
                self.progress.sweep_mark_done(total)
            except Exception as _e:
                log.debug("忽略异常 L8125 <%s>: %s", "self.progress.sweep_mark_done(total)", _e)
        self._refresh_home()

    def _refresh_home(self):
        st = self.progress.stats(self.bank)
        wrong_words = self.progress.wrong_words(self.bank)
        # 按“每日新词 / 每日复习上限”算出今天实际会发多少（与 start_session 一致）
        daily_new = int(self.settings.get("daily_new") or 100)
        try:
            review_cap = int(self.settings.get("review_cap") or 0)
        except Exception:
            review_cap = 0
        plan_new, plan_review, due_total, done_new, done_review = \
            self.progress.plan_for_today(self.bank, daily_new, review_cap)
        done = max(0, done_new) + max(0, done_review)
        remain = max(0, plan_new) + max(0, plan_review)
        total_today = done + remain
        pct = int(round(done * 100.0 / total_today)) if total_today > 0 else 100
        self.home.set_stats(
            new_count=plan_new,
            review_count=plan_review,
            known_count=st["known"],
            wrong_count=len(wrong_words),
            pct=max(0, min(100, pct)),
        )
        # 标语跟着今天的进度走：80% 开始催，100% 收尾
        self.home.set_motto(home_motto(done, total_today))
        # 转盘卡片切换/点击的音效跟随音效开关
        self.home.stats_fan.sfx_on = bool(self.settings.get("show_sound"))
        snap = self.progress.sweep_snapshot()
        hint(self.home.sweep_btn,
             f"全库 {self.bank.total()} 词 · 本周已拼 {min(snap['pos'], self.bank.total())} 个"
             "（可断点续刷）")

    def apply_theme(self, mode=None):
        """根据设置应用全局主题"""
        mode = mode or self.settings.get("theme") or "system"
        if mode == "light":
            s = light_stylesheet()
            dark = False
        elif mode == "dark":
            s = dark_stylesheet()
            dark = True
        else:  # system
            dark = is_system_dark()
            s = dark_stylesheet() if dark else light_stylesheet()
        QApplication.instance().setStyleSheet(s)
        # 调色板也整套跟着主题走。
        # 只改 ToolTip 是不够的：系统是深色时 Qt 的默认调色板是墨色，
        # 窗口/控件上任何没被壁纸盖住的地方都会露黑（切窗口回来尤其明显），
        # 白天模式却整屏发黑，根源就在这里。
        pal = QPalette()
        if dark:
            pal.setColor(QPalette.Window, QColor("#0d111b"))
            pal.setColor(QPalette.WindowText, QColor("#eef1f8"))
            pal.setColor(QPalette.Base, QColor("#141a26"))
            pal.setColor(QPalette.AlternateBase, QColor("#101724"))
            pal.setColor(QPalette.Text, QColor("#eef1f8"))
            pal.setColor(QPalette.Button, QColor("#161d2b"))
            pal.setColor(QPalette.ButtonText, QColor("#eef1f8"))
            pal.setColor(QPalette.ToolTipBase, QColor("#1c2030"))
            pal.setColor(QPalette.ToolTipText, QColor("#eef1f8"))
            pal.setColor(QPalette.Highlight, QColor("#6b93ff"))
            pal.setColor(QPalette.HighlightedText, QColor("#ffffff"))
            pal.setColor(QPalette.PlaceholderText, QColor("#8b93a8"))
        else:
            pal.setColor(QPalette.Window, QColor("#f6f8fc"))
            pal.setColor(QPalette.WindowText, QColor("#1b2130"))
            pal.setColor(QPalette.Base, QColor("#ffffff"))
            pal.setColor(QPalette.AlternateBase, QColor("#f4f6fb"))
            pal.setColor(QPalette.Text, QColor("#1b2130"))
            pal.setColor(QPalette.Button, QColor("#ffffff"))
            pal.setColor(QPalette.ButtonText, QColor("#44506a"))
            pal.setColor(QPalette.ToolTipBase, QColor("#fdfdff"))
            pal.setColor(QPalette.ToolTipText, QColor("#131a26"))
            pal.setColor(QPalette.Highlight, QColor("#4f7cff"))
            pal.setColor(QPalette.HighlightedText, QColor("#ffffff"))
            pal.setColor(QPalette.PlaceholderText, QColor("#8d96a8"))
        pal.setColor(QPalette.Mid, QColor("#d7dce8") if not dark else QColor("#2a3244"))
        pal.setColor(QPalette.Midlight, QColor("#e8ecf5") if not dark else QColor("#232b3b"))
        pal.setColor(QPalette.Dark, QColor("#c3cad8") if not dark else QColor("#131a26"))
        pal.setColor(QPalette.Light, QColor("#ffffff") if not dark else QColor("#2b3448"))
        pal.setColor(QPalette.Disabled, QPalette.Text,
                     QColor("#aab2c2") if not dark else QColor("#6f7789"))
        pal.setColor(QPalette.Disabled, QPalette.WindowText,
                     QColor("#aab2c2") if not dark else QColor("#6f7789"))
        pal.setColor(QPalette.Disabled, QPalette.ButtonText,
                     QColor("#aab2c2") if not dark else QColor("#6f7789"))
        QApplication.instance().setPalette(pal)
        self.home.apply_theme(dark)
        self.session.apply_theme(dark)
        self.lookup_page.apply_theme(dark)
        self.wrong_page.apply_theme(dark)
        self.done.apply_theme(dark)
        self.browse_page.apply_theme(dark)
        self.sweep_page.apply_theme(dark)
        self.confuse_page.apply_theme(dark)
        self._dark = dark
        # 页面栈兜一层同色底：任何时候都不会露出黑（壁纸层正常时被完全盖住）
        try:
            self.stack.setStyleSheet("background:%s;" % ("#0d111b" if dark else "#f6f8fc"))
            self.stack.setAutoFillBackground(True)
        except Exception as _e:
            log.debug("忽略异常 L8228 <%s>: %s", "self.stack.setAutoFillBackground(True)", _e)
        # 自绘标题栏跟着换色（浅色墨字、深色白字）
        self.tb.set_dark(dark)
        self.tb.update()
        # 改完主题后补两帧重绘：Win11 有概率把客户区刷成黑，等它一下再画
        for ms in (80, 260):
            QTimer.singleShot(ms, self.update)

    def _fix_initial_size(self):
        """原生标题栏隐藏后 Qt 仍按“带边框窗口”换算尺寸，
        首次显示后按逻辑 1400×900 精确校正一次并居中，避免实际比设计大一圈。"""
        if _USER32 is None:
            return
        if self.isMaximized() or self.isFullScreen():
            return
        try:
            hwnd = int(self.winId())
            scale = _win32_dpi(hwnd) / 96.0
            w = int(round(WINDOW_W * scale))
            h = int(round(WINDOW_H * scale))
            mon = _monitor_info(hwnd)
            if mon is not None:
                wk = mon.rcWork
                ww = wk.right - wk.left
                wh = wk.bottom - wk.top
                x = wk.left + max(0, (ww - w) // 2)
                y = wk.top + max(0, (wh - h) // 2)
                _USER32.SetWindowPos(hwnd, None, x, y, w, h, 0x0004 | 0x0010)
            self.tb.setGeometry(0, 0, int(round(w / scale)), TITLEBAR_H)
            self.tb.raise_()
        except Exception as _e:
            log.debug("首次窗口尺寸校正失败：%s", _e)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        try:
            self.tb.setGeometry(0, 0, self.width(), TITLEBAR_H)
            self.tb.raise_()
        except Exception:
            pass

    def nativeEvent(self, eventType, message):
        """去掉原生标题栏，同时把拖动 / 缩放 / 最大化的窗口消息接管回来。

        不设 FramelessWindowHint，保留系统的 WS_OVERLAPPEDWINDOW：
        这样系统阴影、Win11 圆角、任务栏最小化动画、贴边分屏都还在，
        只是客户区铺满整个窗口，原生标题栏不再画出来。
        """
        if _USER32 is not None and eventType == b"windows_generic_MSG":
            try:
                msg = _wt.MSG.from_address(int(message))
                hwnd = int(msg.hWnd)
                if msg.message == _WM_NCCALCSIZE:
                    if msg.wParam:
                        params = ctypes.cast(msg.lParam, ctypes.POINTER(_NCCALCSIZE_PARAMS)).contents
                        mon = _monitor_info(hwnd)
                        if mon is not None:
                            wk = mon.rcWork
                            rr = params.rgrc[0]
                            # 最大化时系统给的外框比工作区大一圈（不可见的缩放边框），
                            # 客户区直接铺满工作区；还原/拖动中给的是普通外框，原样保留。
                            # 不能看 isMaximized()：从最大化往下拖的还原过程中它可能还没变。
                            if (rr.left <= wk.left and rr.top <= wk.top
                                    and rr.right >= wk.right and rr.bottom >= wk.bottom):
                                params.rgrc[0] = wk
                    return True, 0
                if msg.message == _WM_NCHITTEST:
                    if self.isFullScreen() or _USER32.IsZoomed(hwnd):
                        return True, _HTCLIENT
                    x = ctypes.c_short(msg.lParam & 0xFFFF).value
                    y = ctypes.c_short((msg.lParam >> 16) & 0xFFFF).value
                    rc = _wt.RECT()
                    _USER32.GetWindowRect(hwnd, ctypes.byref(rc))
                    px, py = x - rc.left, y - rc.top
                    ww, hh = rc.right - rc.left, rc.bottom - rc.top
                    b = max(6, int(round(8 * _win32_dpi(hwnd) / 96.0)))
                    left = px < b
                    right = px >= ww - b
                    top = py < b
                    bottom = py >= hh - b
                    if left and top:
                        return True, 13   # HTTOPLEFT
                    if right and top:
                        return True, 14   # HTTOPRIGHT
                    if left and bottom:
                        return True, 16   # HTBOTTOMLEFT
                    if right and bottom:
                        return True, 17   # HTBOTTOMRIGHT
                    if left:
                        return True, 10   # HTLEFT
                    if right:
                        return True, 11   # HTRIGHT
                    if top:
                        return True, 12   # HTTOP
                    if bottom:
                        return True, 15   # HTBOTTOM
                    return True, _HTCLIENT
                if msg.message == _WM_GETMINMAXINFO:
                    mi = ctypes.cast(msg.lParam, ctypes.POINTER(_MINMAXINFO)).contents
                    mon = _monitor_info(hwnd)
                    if mon is not None:
                        wk, mn = mon.rcWork, mon.rcMonitor
                        mi.ptMaxPosition.x = wk.left - mn.left
                        mi.ptMaxPosition.y = wk.top - mn.top
                        mi.ptMaxSize.x = wk.right - wk.left
                        mi.ptMaxSize.y = wk.bottom - wk.top
                    mi.ptMaxTrackSize.x = 20000
                    mi.ptMaxTrackSize.y = 20000
                    scale = _win32_dpi(hwnd) / 96.0
                    mi.ptMinTrackSize.x = max(1, int(round(self.minimumWidth() * scale)))
                    mi.ptMinTrackSize.y = max(1, int(round(self.minimumHeight() * scale)))
                    return True, 0
            except Exception as _e:
                log.debug("nativeEvent 处理失败：%s", _e)
        return super().nativeEvent(eventType, message)

    def showEvent(self, e):
        super().showEvent(e)
        if not self._first_show_done:
            self._first_show_done = True
            # 必须等 show() 里的 Qt 自身布局/尺寸下发跑完，再校正，否则会被 Qt 覆盖回去
            QTimer.singleShot(0, self._fix_initial_size)
            QTimer.singleShot(90, self._fix_initial_size)
        self.tb.setGeometry(0, 0, self.width(), TITLEBAR_H)
        self.tb.raise_()
        self.tb.update()
        # 从最小化/被遮挡里回来时，强制整窗重画一次，避免留下黑块
        QTimer.singleShot(0, self._repaint_all)

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() in (QEvent.ActivationChange, QEvent.WindowStateChange):
            try:
                self.tb.update()
            except Exception:
                pass
            if self.isVisible():
                QTimer.singleShot(0, self._repaint_all)

    def _repaint_all(self):
        """切窗口回来时补一次完整重绘：壁纸层一旦没被重画，
        无边框的客户区就会露出窗口底的黑，看起来整页是黑的。"""
        try:
            for pg in (self.home, self.session, self.browse_page, self.done,
                       self.sweep_page, self.confuse_page, self.settings_page,
                       self.wrong_page, self.lookup_page):
                if pg is not None and pg.isVisible():
                    pg.update()
            self.update()
            # 还原动画期间窗口还没真正回到前台，补两次延后的重绘兜住
            QTimer.singleShot(120, self.update)
            QTimer.singleShot(360, self.update)
        except Exception as _e:
            log.debug("忽略异常 L8266 <%s>: %s", "QTimer.singleShot(360, self.update)", _e)

    def _is_dark(self) -> bool:
        mode = self.settings.get("theme") or "system"
        if mode == "light":
            return False
        if mode == "dark":
            return True
        return is_system_dark()

    def _on_theme_changed(self, mode):
        """设置页切换主题：立即换肤，并重建设置页本身"""
        self.apply_theme(mode)
        QTimer.singleShot(0, self._rebuild_settings_page)

    def _rebuild_settings_page(self):
        """设置页配色是自绘的，换主题时整页重建一次"""
        old = self.settings_page
        if old is None:
            return
        scroll_pos = old._scroll.verticalScrollBar().value()
        page = SettingsPage(self.settings, self.progress)
        page.saved.connect(self._on_settings_saved)
        page.bank_changed.connect(self._reload_bank)
        page.back_clicked.connect(self._go_home)
        page.theme_changed.connect(self._on_theme_changed)
        page.wallpaper_changed.connect(self._on_wallpaper_changed)
        page.check_update_requested.connect(self._manual_check_update)
        page.uninstall_requested.connect(self._on_uninstall_requested)
        idx = self.stack.indexOf(old)
        self.stack.insertWidget(idx, page)
        self.settings_page = page
        self.stack.removeWidget(old)
        old.deleteLater()
        if getattr(self, "_wall_pm", None) is not None:
            page.set_background(self._wall_pm)
        self.stack.setCurrentWidget(page)
        page._scroll.verticalScrollBar().setValue(scroll_pos)
        QTimer.singleShot(0, page.theme.setFocus)

    def _distribute_wallpaper(self, pm):
        """把同一张壁纸铺到所有页面，避免某个页面突然变成纯色底"""
        if pm is None or pm.isNull():
            return
        self._wall_pm = pm
        for page in (self.home, self.session, self.browse_page, self.done,
                     self.sweep_page, self.confuse_page, self.settings_page,
                     self.wrong_page, self.lookup_page):
            setter = getattr(page, "set_background", None)
            if setter:
                setter(pm)

    def _apply_wallpaper(self):
        """按设置应用壁纸：自定义优先，否则回落必应每日"""
        # 每次切换壁纸都递增版本号，作废此前排队的必应刷新，避免它把自定义壁纸盖回去
        self._wall_token = getattr(self, "_wall_token", 0) + 1
        src = self.settings.get("wallpaper_source") or "bing"
        self._wall_fail_reason = ""
        if src == "custom":
            name = self.settings.get("wallpaper_file") or ""
            path = wallpaper_path(name)
            if name and os.path.exists(path):
                pm = QPixmap(path)
                if not pm.isNull():
                    self._distribute_wallpaper(pm)
                    return
                log.warning("自定义壁纸无法解码：%s", path)
                self._wall_fail_reason = "自定义壁纸文件损坏，已切回必应每日壁纸"
            else:
                log.warning("自定义壁纸不存在：%s", path)
                self._wall_fail_reason = "自定义壁纸文件已丢失，已切回必应每日壁纸"
            # 自定义文件失效时标记回必应，避免下次启动继续空着
            self.settings.set("wallpaper_source", "bing")
        self._load_wallpaper()

    def _on_wallpaper_changed(self, _name=""):
        self._apply_wallpaper()
        if getattr(self, "_wall_fail_reason", ""):
            show_toast(self, self._wall_fail_reason, 3200)
        self.home.setFocus()

    def _load_wallpaper(self):
        cache = os.path.join(app_data_dir(), "bg_cache.jpg")
        self._wall_token = getattr(self, "_wall_token", 0) + 1
        token = self._wall_token

        def worker():
            try:
                url = fetch_bing_wallpaper_url()
                if url:
                    if not download_to(url, cache):
                        log.warning("必应壁纸下载失败：%s", url)
                else:
                    log.debug("未取到必应壁纸地址")
            except Exception as _e:
                log.warning("必应壁纸刷新异常：%s", _e)

        def apply():
            # 用户已经切到自定义，或这次刷新已过期，就不再覆盖当前壁纸
            if token != getattr(self, "_wall_token", token):
                return
            if (self.settings.get("wallpaper_source") or "bing") == "custom":
                return
            if os.path.exists(cache):
                pm = QPixmap(cache)
                if not pm.isNull():
                    self._distribute_wallpaper(pm)
                else:
                    log.warning("壁纸缓存无法解码：%s", cache)
            else:
                log.debug("壁纸缓存不存在，稍后重试：%s", cache)

        # 先应用缓存，再后台刷新
        apply()
        run_async(worker)
        QTimer.singleShot(1500, apply)

    def _start_session(self):
        """今日学习：先整体浏览一遍（认识/不认识），再拼写不会的"""
        if self._browse_first():
            items = self.session.build_today_items()
            if items:
                self.browse_page.set_bank(self.bank)
                self.browse_page.apply_theme(self._is_dark())
                self.stack.setCurrentWidget(self.browse_page)
                self.browse_page.start_items(items, self._on_browse_phase_done)
                return
        self.stack.setCurrentWidget(self.session)
        self.session.start_session()

    # ---------- 主页统计项的三种入口 ----------
    def _on_hint_dismissed(self):
        """只影响本次会话；下次启动仍会重新显示键位提示"""
        return

    def _on_home_enter(self, idx: int):
        """回车按当前选中的统计项分流：新学 / 只复习 / 巩固已掌握"""
        if idx == 1:
            self._start_review_only()
        elif idx == 2:
            self._start_known_practice()
        else:
            self._start_session()

    def _start_review_only(self):
        self.progress.reset_daily_if_new_day()
        try:
            cap = int(self.settings.get("review_cap") or 0)
        except Exception:
            cap = 0
        words = self.progress.due_review_words(self.bank, limit=cap)
        if not words:
            ModernDialog.info("今天没有到期的复习词，可以先学点新词。", "复习", self)
            return
        self.stack.setCurrentWidget(self.session)
        self.session.start_words_session(words, kind="review")

    def _start_known_practice(self):
        known = []
        for w in self.bank.all_words():
            st = self.progress.data["words"].get(w["word"]) or {}
            if st.get("stage", 0) >= GRADUATE_STAGE:
                known.append(w)
        if not known:
            ModernDialog.info("还没有已经掌握的单词，先把新词学起来。", "已掌握", self)
            return
        random.shuffle(known)
        self.stack.setCurrentWidget(self.session)
        self.session.start_words_session(known[:30], kind="review")

    def _on_session_done(self, s: dict):
        # 完成今日任务即打卡一次（一天只记一次），顺手把连续天数带上完成页
        try:
            streak = self.progress.checkin_today()
        except Exception:
            streak = self.progress.streak_days()
        st = self.progress.stats(self.bank)
        s = dict(s)
        s["streak"] = streak
        s["learned"] = st["learned"]
        s["total"] = st["total"]
        s["meta"] = (f"连续打卡 {streak} 天 · 累计学会 {st['learned']:,} 词"
                     if streak else f"累计学会 {st['learned']:,} 词")
        # 收尾语：今天错得多就说"明天先收拾它们"，一个没错就说状态正顺
        wrong_n = int(s.get("wrong") or 0)
        total_n = int(s.get("new") or 0) + int(s.get("review") or 0)
        if wrong_n <= 0:
            s["cheer"] = f"辛苦了 · {total_n} 个词一个没错，状态正顺"
        elif wrong_n >= max(1, total_n // 2):
            s["cheer"] = f"辛苦了 · 今天错的 {wrong_n} 个已经收进错词本，明天先收拾它们"
        else:
            s["cheer"] = f"辛苦了 · 错的 {wrong_n} 个已经收进错词本，回头再敲一遍就稳了"
        self._last_session_stats = s
        self.done.set_stats(s)
        self.stack.setCurrentWidget(self.done)
        self._refresh_home()
        QTimer.singleShot(0, self.done.back_btn.setFocus)

    # ---------- 打卡图 ----------
    def _checkin_info(self) -> dict:
        s = dict(getattr(self, "_last_session_stats", {}) or {})
        st = self.progress.stats(self.bank)
        today = datetime.date.today()
        week = "一二三四五六日"[today.weekday()]
        s.setdefault("new", int(self.progress.data.get("today_new_done", 0) or 0))
        s.setdefault("review", int(self.progress.data.get("today_review_done", 0) or 0))
        s.setdefault("correct", 0)
        s.setdefault("wrong", 0)
        s["learned"] = st["learned"]
        s["total"] = st["total"]
        s["streak"] = self.progress.streak_days()
        s["date_line"] = f"{today.year}.{today.month:02d}.{today.day:02d}  星期{week}"
        quote = (self._last_quote or "").replace("<br/>", " ").strip()
        if not quote and self._quotes:
            quote = self._quotes[0]
        s["quote"] = quote
        return s

    def _save_checkin_card(self):
        info = self._checkin_info()
        bg = getattr(self, "_wall_pm", None)
        if bg is None or bg.isNull():
            bg = getattr(self.done, "_bg_src", None)
        if bg is None or bg.isNull():
            # 壁纸还没分发下来时，直接从缓存读，保证打卡图一定带壁纸
            cache = os.path.join(app_data_dir(), "bg_cache.jpg")
            bg = QPixmap(cache) if os.path.exists(cache) else None
        poster = render_checkin_poster(bg, info)

        # 先让用户看一眼再决定存哪儿，和安卓背单词软件的打卡分享一致
        box = QFrame()
        box.setStyleSheet("background:transparent;")
        bl = QVBoxLayout(box)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(10)
        pic = QLabel()
        pic.setAlignment(Qt.AlignCenter)
        pic.setPixmap(poster.scaled(360, 480, Qt.KeepAspectRatio,
                                    Qt.SmoothTransformation))
        bl.addWidget(pic)
        tip = QLabel("保存后可在「图片 › WordSpell 打卡」里找到")
        tip.setAlignment(Qt.AlignCenter)
        tip.setStyleSheet(
            "font-size:13px; color:" + ("#9aa0b8" if self._is_dark() else "#8892a4") + ";")
        bl.addWidget(tip)

        dlg = ModernDialog("今日打卡", box, [("保存到图片", "primary"),
                                          ("另存为…", "normal")], self)
        choice = dlg.exec()
        if choice == 0:
            self._write_checkin(poster)
        elif choice == 1:
            path, _ = QFileDialog.getSaveFileName(
                self, "另存打卡图",
                os.path.join(checkin_dir(), self._checkin_filename()),
                "PNG 图片 (*.png)")
            if path:
                if not path.lower().endswith(".png"):
                    path += ".png"
                if poster.save(path, "PNG"):
                    ModernDialog.info(f"已保存到：\n{path}", "打卡图", self)
                else:
                    ModernDialog.info("保存失败，换一个位置再试试。", "打卡图", self)

    def _checkin_filename(self) -> str:
        return datetime.datetime.now().strftime("WordSpell打卡_%Y-%m-%d_%H%M.png")

    def _write_checkin(self, poster: QPixmap):
        d = checkin_dir()
        path = os.path.join(d, self._checkin_filename())
        ok = poster.save(path, "PNG")
        if not ok:
            ModernDialog.info("保存失败，磁盘可能已满。", "打卡图", self)
            return
        dlg = ModernDialog(
            "打卡图已保存",
            self._make_msg(f"已存到：\n{path}"), [("打开文件夹", "primary"),
                                              ("好", "normal")], self)
        if dlg.exec() == 0:
            try:
                os.startfile(d)
            except Exception as _e:
                log.debug("忽略异常 L8527 <%s>: %s", "os.startfile(d)", _e)

    def _make_msg(self, text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setWordWrap(True)
        lbl.setStyleSheet("font-size:14px; color:#8a93a6;")
        return lbl

    def _reload_bank(self):
        """按当前设置重载词库（切换词库 / 教材分册时调用，不跳转页面）"""
        key = self.settings.get("bank") or "kaoyan"
        if key not in BANK_FILES:
            key = "kaoyan"
        bf = ((self.settings.get("book_filter") or "all")
              if key == "gaokao" else None)
        target_path = os.path.join(DATA_DIR, BANK_FILES[key])
        if self.bank.path != target_path or \
           (self.bank.book_filter or "all") != (bf or "all"):
            self.bank = WordBank(target_path, bf)
            self.session.set_bank(self.bank)
            self.lookup_page.set_bank(self.bank)
        self.browse_page.set_bank(self.bank)
        self.sweep_page.set_bank(self.bank)

    def _on_settings_saved(self):
        self._reload_bank()
        self.apply_theme()
        self._apply_wallpaper()
        self._go_home()

    def _load_quotes(self, path: str) -> list:
        """本地精选优先；文件坏了也要保证首页有一句能看的话。"""
        fallback = [
            "以中有足乐者，不知口体之奉不若人也。——宋濂《送东阳马生序》",
            "故不积跬步，无以至千里；不积小流，无以成江海。——荀子《劝学》",
            "少年易老学难成，一寸光阴不可轻。——朱熹《偶成》",
        ]
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            quotes = [q.strip() for q in data
                      if isinstance(q, str) and q.strip()]
            return quotes or fallback
        except Exception:
            return fallback

    def _set_quote(self, text: str):
        if not text:
            return
        self._last_quote = text
        if text != (self.settings.get("last_quote") or ""):
            try:
                self.settings.set("last_quote", text)   # 记住这次看到哪句，下次启动不再开屏重样
            except Exception as _e:
                log.debug("忽略异常 L8577 <%s>: %s", "self.settings.set(\"last_quote\", text)   # 记住这次看到哪句，下次启动不再开屏重样", _e)
        self.home.set_quote(text)
        hint(self.home.quote, "点一下，换一句")

    def _next_quote_text(self) -> str:
        """抽下一句金句：把本地金句洗成一副牌，一张张抽完才重洗。
        一轮之内不重复，也不会连着两次撞上同一句，比纯随机耐看得多。"""
        self._drain_quote_extra()
        if not self._quotes:
            return ""
        last = self._last_quote or (self.settings.get("last_quote") or "")
        if not self._quote_bag:
            bag = [q for q in self._quotes if q != last]
            random.shuffle(bag)
            self._quote_bag = bag
        while self._quote_bag:
            q = self._quote_bag.pop()
            if q != last:
                return q
        return random.choice(self._quotes)

    def _next_local_quote(self):
        q = self._next_quote_text()
        if q:
            self._set_quote(q)

    def _next_quote(self):
        """点金句：立刻换成下一句本地精选（全部带作者出处），不转圈、不跳变。
        联网取来的古诗文只在后台往池子里补，不直接顶到首页。"""
        self._next_local_quote()

    def _prefetch_quotes(self):
        """后台悄悄补几句古诗文进池子：下次点金句才有新东西可看。
        只收带作者与出处的，失败就安静结束。"""
        if not self._quotes:
            return
        exclude = list(self._quotes)

        def worker():
            text = core.fetch_quote_online(exclude=exclude)
            if text:
                self._quote_extra.append(text)

        run_async(worker)

    def _drain_quote_extra(self):
        extra, self._quote_extra = self._quote_extra, []
        for q in extra:
            if q and q not in self._quotes and len(self._quotes) < 140:
                self._quotes.append(q)
                # 新补进来的也随机插进牌堆，别等下一轮重洗才轮得到
                bag = getattr(self, "_quote_bag", None)
                if bag is not None:
                    bag.insert(random.randrange(len(bag) + 1), q)

    def _go_home(self):
        self._refresh_home()
        self.stack.setCurrentWidget(self.home)
        self.home.setFocus()
        # 确认弹窗关闭后焦点可能被系统清空，下一帧再落一次
        QTimer.singleShot(0, self.home.setFocus)

    def _show_settings_page(self):
        self.stack.setCurrentWidget(self.settings_page)
        QTimer.singleShot(0, self.settings_page.back_btn.setFocus)

    def _show_lookup(self):
        self.lookup_page.set_bank(self.bank)
        self.stack.setCurrentWidget(self.lookup_page)
        QTimer.singleShot(0, self.lookup_page.search.setFocus)

    def _start_confuse(self):
        """形近词训练：单独开一轮，不动今日学习进度"""
        self.stack.setCurrentWidget(self.confuse_page)
        self.confuse_page.start_round()
        QTimer.singleShot(0, self.confuse_page.setFocus)

    def _show_wrong_page(self):
        try:
            rows = []
            for w in self.progress.wrong_words(self.bank):
                st = self.progress.get_state(w["word"]) or {}
                rows.append((w, st.get("wrong", 0), st.get("correct", 0)))
            self.wrong_page.set_wrong_words(rows)
            self.stack.setCurrentWidget(self.wrong_page)
            QTimer.singleShot(0, self.wrong_page.list.setFocus)
        except Exception as e:
            ModernDialog.info(f"打开错词本出错：\n{e}", "错词本", self)

    def _start_wrong_practice(self):
        words = self.progress.wrong_words(self.bank)
        if not words:
            return
        self.stack.setCurrentWidget(self.session)
        self.session.start_words_session(words, kind="review")


# ============================================================
def _on_crash_dialog(exc_type, exc, tb, path):
    """崩溃后弹 QQ 风提示：打开日志目录 / 复制错误信息 / 关闭（只写日志，不强行续命）"""
    try:
        app = QApplication.instance()
        if app is None or threading.current_thread() is not threading.main_thread():
            return
        text = "".join(traceback.format_exception(exc_type, exc, tb))

        def _show():
            try:
                dlg = ModernDialog("出了点问题", buttons=[
                    ("打开日志目录", "normal"), ("复制错误信息", "normal"),
                    ("关闭", "primary")])
                dlg.set_message(
                    f"程序遇到一个未处理的错误，已记录到：\n{path}\n\n"
                    f"{exc_type.__name__}: {exc}")
                dlg.exec()
                res = getattr(dlg, "_result", -1)
                if res == 0:
                    try:
                        os.startfile(ws_log.logs_dir())
                    except Exception as e2:
                        log.warning("打开日志目录失败：%s", e2)
                elif res == 1:
                    try:
                        QApplication.clipboard().setText(text)
                    except Exception as e2:
                        log.debug("复制错误信息失败：%s", e2)
            except Exception:
                log.exception("显示崩溃提示失败")

        QTimer.singleShot(0, _show)
    except Exception:
        pass


def main():
    ws_log.setup_logging(console=not getattr(sys, "frozen", False))
    ws_log.install_qt_message_handler()
    app = QApplication(sys.argv)
    ws_log.install_excepthooks(on_crash=_on_crash_dialog)
    try:
        ws_update.cleanup_old_version()
    except Exception:
        log.exception("清理旧版本残留失败")
    # 明确指定中文字体族，避免控件文字与自绘文字落到不同字体
    base = QFont(UI_FONT_FAMILY)
    base.setPointSizeF(9.0)
    base.setHintingPreference(QFont.PreferFullHinting)
    app.setFont(base)
    # 用 Windows 原生浅色风格（不要 Fusion 深色）
    win = MainWindow()
    win.show()
    rc = app.exec()
    log.info("WordSpell 正常退出 rc=%s", rc)
    sys.exit(rc)


if __name__ == "__main__":
    main()











