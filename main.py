"""
朝暮 Paperly - 主程序
轻量级 Windows 本地壁纸管理与自动轮换工具
"""
import sys
import os
import random
import math
import hashlib
import threading
import time
import queue
import json
import base64
import re
import faulthandler
import traceback
from urllib.parse import urljoin

# ============================================================
# 崩溃日志：打包版没有控制台，异常必须落盘才能定位闪退
# ============================================================
CRASH_LOG_PATH = ""
_CRASH_LOG = None


def _setup_crash_logging():
    """把未捕获异常和原生崩溃写入 %LOCALAPPDATA%\\Paperly\\logs\\crash.log"""
    global CRASH_LOG_PATH, _CRASH_LOG
    base = os.path.join(
        os.environ.get("LOCALAPPDATA", os.path.expanduser("~")),
        "Paperly", "logs",
    )
    try:
        os.makedirs(base, exist_ok=True)
        path = os.path.join(base, "crash.log")
        stream = open(path, "a", encoding="utf-8", buffering=1)
    except Exception:
        return
    CRASH_LOG_PATH = path
    _CRASH_LOG = stream
    try:
        faulthandler.enable(file=stream, all_threads=True)
    except Exception:
        pass

    def hook(exc_type, exc, tb):
        try:
            stream.write(time.strftime("[%Y-%m-%d %H:%M:%S] 未捕获异常\n"))
            traceback.print_exception(exc_type, exc, tb, file=stream)
            stream.flush()
        except Exception:
            pass

    sys.excepthook = hook


def _log_startup(message):
    """记录启动阶段信息，便于判断闪退发生在哪一步"""
    if _CRASH_LOG is None:
        return
    try:
        _CRASH_LOG.write(time.strftime("[%Y-%m-%d %H:%M:%S] ") + message + "\n")
        _CRASH_LOG.flush()
    except Exception:
        pass


_setup_crash_logging()

from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QListWidget, QListWidgetItem, QPushButton, QLabel,
    QListView, QSpinBox, QCheckBox, QFileDialog, QSystemTrayIcon,
    QMenu, QScrollArea, QMessageBox, QInputDialog, QToolTip,
    QToolButton, QLayout, QWidgetItem, QFrame, QSlider, QDialog,
    QComboBox, QAbstractButton, QAbstractSpinBox, QLineEdit, QColorDialog,
    QTableWidget, QTableWidgetItem, QHeaderView, QPlainTextEdit, QFormLayout,
    QSizePolicy, QGraphicsScene, QGraphicsPixmapItem, QGraphicsBlurEffect,
    QStackedWidget, QGraphicsDropShadowEffect, QGraphicsOpacityEffect,
)
from PySide6.QtCore import (
    Qt, QTimer, QSize, Signal, QThread, QRect, QRectF, QPoint, QEvent, QUrl,
    Property, QPropertyAnimation, QEasingCurve, QPointF, QObject,
    QBuffer, QIODevice,
)
from PySide6.QtNetwork import (
    QLocalServer, QLocalSocket, QNetworkAccessManager, QNetworkRequest,
)
from PySide6.QtGui import (
    QPixmap, QIcon, QAction, QKeySequence, QShortcut, QFont,
    QPainter, QColor, QImage, QImageReader, QPainterPath, QBrush,
    QLinearGradient, QPen, QCursor, QRadialGradient, QRegion,
)
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoSink

import ui_icons as ic
from wallpaper_engine import WallpaperEngine, VIDEO_EXTENSIONS, _desktop_bmp_cache  # 先导入以完成旧版迁移
import video_thumbs as vt
from video_wallpaper import VideoWallpaperEngine, warmup_workerw_async
from wallpaper_host import run_wallpaper_host
import thumbnail_service as ts

try:
    from web_source import (
        WEB_SOURCE_AVAILABLE, WEB_SOURCE_ERROR, WebSourceBrowser,
        WebSourceLoader, clear_web_storage, captured_cookie_for,
    )
except Exception as _web_exc:  # QtWebEngine 缺失时仍允许使用 API / HTML 源
    WEB_SOURCE_AVAILABLE = False
    WEB_SOURCE_ERROR = str(_web_exc) or _web_exc.__class__.__name__
    WebSourceBrowser = None
    WebSourceLoader = None

    def clear_web_storage():
        return None

    def captured_cookie_for(_url):
        return ""

APP_VERSION = "1.1.1"
INSTANCE_NAME = "Paperly.MainInstance.v1"

# ---- Win32 无边框窗口所需的常量与结构（模块级缓存，避免每条消息重复 import）----
try:
    import ctypes
    from ctypes import wintypes as _wt

    class _MSG(ctypes.Structure):
        _fields_ = [
            ("hwnd", ctypes.c_void_p),
            ("message", ctypes.c_uint),
            ("wParam", ctypes.c_size_t),
            ("lParam", ctypes.c_ssize_t),
            ("time", ctypes.c_ulong),
            ("pt", _wt.POINT),
        ]
except Exception:  # 非 Windows 环境
    ctypes = None
    _MSG = None

_WM_NCCALCSIZE = 0x0083
_WM_NCHITTEST = 0x0084
_HTCAPTION = 2
_RESIZE_BORDER = 6
# 左1 右2 上4 下8 的组合 -> 系统命中码
_HIT_EDGES = {
    1: 10, 2: 11, 4: 12, 8: 15,
    5: 13, 6: 14, 9: 16, 10: 17,
}


# ============================================================
# 设计令牌
# ============================================================
C_BG = "#0f1115"
LIGHT_UI = False   # 当前是否为昼间浅色主题（影响主题色文字的明暗取法）
C_SIDEBAR = "#12151a"
C_CARD = "#151920"
C_CARD_HOVER = "#1a1f28"
C_BORDER = "#1f242d"
C_BORDER_HI = "#33405c"
C_TEXT = "#e6eaf2"
C_TEXT2 = "#9aa4b4"
C_TEXT3 = "#5f6878"
C_ACCENT = "#4c8dff"
C_ACCENT_SOFT = "rgba(76,141,255,0.14)"
C_GOLD = "#f0b429"

# 主窗口四角圆弧半径（最大化时自动改回直角）
WIN_RADIUS = 12

# 统一壁纸卡片规格：本地列表与在线列表共用，新增壁纸也按此尺寸渲染
CARD_THUMB_W = 152
CARD_THUMB_H = 96
CARD_PAD = 8

# 当前主题色：默认品牌蓝；「主题色跟随壁纸」开启时从窗口壁纸提取
ACCENT = QColor(C_ACCENT)


def acc_hex():
    return ACCENT.name()


def acc_rgba(alpha):
    return f"rgba({ACCENT.red()},{ACCENT.green()},{ACCENT.blue()},{alpha})"


def acc_text():
    """主题色文字：夜间用提亮的主题色，昼间用压深的主题色，保证各自底色上的对比度"""
    return (ACCENT.darker(140) if LIGHT_UI else ACCENT.lighter(135)).name()


def extract_accent(pix: QPixmap) -> QColor:
    """从壁纸提取主题色：色相分 12 桶，取饱和度×亮度加权最重的桶，
    并把饱和度/亮度钳到适合深色界面的范围"""
    img = pix.toImage().scaled(48, 48, Qt.IgnoreAspectRatio, Qt.FastTransformation)
    bins = [[0.0, 0.0, 0.0, 0.0] for _ in range(12)]
    for y in range(img.height()):
        for x in range(img.width()):
            h, s, v, _a = QColor(img.pixel(x, y)).getHsvF()
            if s < 0.18 or v < 0.25:
                continue
            w = s * v
            b = bins[min(11, int(h * 12))]
            b[0] += h * w
            b[1] += s * w
            b[2] += v * w
            b[3] += w
    best = max(bins, key=lambda b: b[3])
    if best[3] <= 0:
        return QColor(C_ACCENT)
    return QColor.fromHsvF(
        best[0] / best[3],
        min(0.85, max(0.50, best[1] / best[3])),
        min(0.95, max(0.78, best[2] / best[3])),
    )


def _ui_asset(name, size=16, color="#8f9aab"):
    """把矢量图标落成 png，供 QSS（下拉箭头等）引用"""
    base = os.path.join(
        os.environ.get("LOCALAPPDATA", os.path.expanduser("~")),
        "Paperly", "ui",
    )
    try:
        os.makedirs(base, exist_ok=True)
        path = os.path.join(base, f"{name}_{size}_{color.lstrip('#')}.png")
        if not os.path.exists(path):
            ic.pixmap(name, size, color, 1.6, False, 2.0).save(path)
        return path.replace("\\", "/")
    except Exception:
        return ""

VIDEO_EXTS = {'.mp4', '.webm', '.mov', '.avi', '.mkv'}


def app_icon() -> QIcon:
    """应用专属图标：优先加载随包的 app_icon.ico，缺失时回退到矢量 logo"""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    path = os.path.join(base, "app_icon.ico")
    if os.path.exists(path):
        icon = QIcon(path)
        if not icon.isNull():
            return icon
    return QIcon(ic.logo_pixmap(64))


def load_window_image(path, max_w=960, max_h=720):
    """按窗口背景需要的尺寸解码，避免把 4K/8K 原图整张读进内存。"""
    reader = QImageReader(path)
    reader.setAutoTransform(True)
    size = reader.size()
    if size.isValid() and (size.width() > max_w or size.height() > max_h):
        reader.setScaledSize(size.scaled(max_w, max_h, Qt.KeepAspectRatio))
    return reader.read()


class BackgroundThread(QThread):
    """窗口背景后台解码线程；只应用最后一次请求的结果。"""

    loaded = Signal(str, QImage, int, int)  # path, image, generation, mtime
    failed = Signal(str, int, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._tasks = queue.Queue()
        self._lock = threading.Lock()
        self._latest = 0
        self._stop = False

    def request(self, path, generation, mtime):
        with self._lock:
            self._latest = generation
        self._tasks.put((path, generation, mtime))

    def stop(self):
        self._stop = True
        self._tasks.put(None)

    def run(self):
        while not self._stop:
            task = self._tasks.get()
            if task is None or self._stop:
                break
            path, generation, mtime = task
            with self._lock:
                if generation != self._latest:
                    continue
            try:
                image = load_window_image(path)
            except Exception:
                image = QImage()
            with self._lock:
                if self._stop or generation != self._latest:
                    continue
            if image.isNull():
                self.failed.emit(path, generation, mtime)
            else:
                self.loaded.emit(path, image, generation, mtime)


class WallpaperApplyThread(QThread):
    """桌面壁纸后台应用线程：BMP 转换和 Windows 刷新不占用界面线程。"""

    applied = Signal(int, bool, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._tasks = queue.Queue()
        self._stop = False

    def request(self, generation, kind, payload, label):
        self._tasks.put((generation, kind, payload, label))

    def stop(self):
        self._stop = True
        self._tasks.put(None)

    def run(self):
        while not self._stop:
            task = self._tasks.get()
            if task is None or self._stop:
                break
            generation, kind, payload, label = task
            try:
                if kind == "multi":
                    ok = WallpaperEngine.set_multi_wallpaper(payload)
                else:
                    ok = WallpaperEngine.set_wallpaper(payload)
            except Exception:
                ok = False
            if not self._stop:
                self.applied.emit(generation, bool(ok), label)


class DesktopPrepareThread(QThread):
    """低优先级准备线程：提前把当前窗口背景图转成桌面 BMP 缓存。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._tasks = queue.Queue()
        self._stop = False

    def prepare(self, path):
        if path and os.path.isfile(path):
            self._tasks.put(path)

    def stop(self):
        self._stop = True
        self._tasks.put(None)

    def run(self):
        while not self._stop:
            path = self._tasks.get()
            if path is None or self._stop:
                break
            try:
                _desktop_bmp_cache(path)
            except Exception:
                pass


class SingleInstanceGuard(QObject):
    """单实例：第二次启动只唤醒已有窗口，不再创建第二套主界面。"""

    activated = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._server = None

    def acquire(self) -> bool:
        probe = QLocalSocket()
        probe.connectToServer(INSTANCE_NAME)
        if probe.waitForConnected(180):
            try:
                probe.write(b"show\n")
                probe.flush()
                probe.waitForBytesWritten(180)
            except Exception:
                pass
            probe.abort()
            return False
        probe.abort()

        # 上一次异常退出可能留下失效的本地 socket，先清掉再监听
        QLocalServer.removeServer(INSTANCE_NAME)
        self._server = QLocalServer(self)
        self._server.newConnection.connect(self._on_connection)
        if not self._server.listen(INSTANCE_NAME):
            # 监听失败（安全软件拦截、管道异常等）不应让程序静默退出，
            # 降级为不启用单实例保护，至少保证主界面能打开
            _log_startup("单实例监听失败，本次启动跳过单实例保护")
            self._server = None
        return True

    def _on_connection(self):
        while self._server is not None and self._server.hasPendingConnections():
            sock = self._server.nextPendingConnection()
            if sock is None:
                continue
            try:
                sock.readAll()
                sock.write(b"ok\n")
                sock.flush()
            except Exception:
                pass
            sock.disconnectFromServer()
            sock.deleteLater()
            self.activated.emit()


# 360 壁纸分类（cid, 名称）
ONLINE_360_CATS = [
    ("9", "风景大片"),
    ("15", "小清新"),
    ("26", "动漫卡通"),
    ("14", "萌宠动物"),
    ("5", "游戏壁纸"),
    ("12", "汽车天下"),
    ("10", "炫酷时尚"),
]

# 在线壁纸来源注册表：名称、图标、每页数量、是否有分类
ONLINE_SOURCES = [
    {"key": "360", "title": "360 壁纸", "icon": "globe",
     "categories": True, "page_size": 20},
    {"key": "bing", "title": "必应每日壁纸", "icon": "image",
     "categories": False, "page_size": 32},
    {"key": "deepin", "title": "Deepin 精选", "icon": "image",
     "categories": False, "page_size": 26},
    {"key": "wallhaven", "title": "Wallhaven 热门", "icon": "globe",
     "categories": False, "page_size": 24},
    {"key": "pixabay", "title": "Pixabay 精选", "icon": "image",
     "categories": False, "page_size": 24},
]
ONLINE_SOURCE_MAP = {item["key"]: item for item in ONLINE_SOURCES}

# 自定义 API 源的起步模板：用户只改名称、Key 或关键词，不写代码
CUSTOM_SOURCE_TEMPLATES = [
    {
        "label": "空白 API 源",
        "config": {
            "name": "",
            "url": "",
            "count": 24,
            "list_path": "",
            "fields": {
                "id": "id", "title": "title", "author": "author",
                "thumb": "thumb", "full": "url", "resolution": "resolution",
            },
        },
    },
    {
        "label": "Lorem Picsum（无需 Key）",
        "config": {
            "name": "Picsum 随机",
            "url": "https://picsum.photos/v2/list?page={page}&limit={count}",
            "count": 24,
            "list_path": "",
            "fields": {
                "id": "id", "title": "author", "author": "author",
                "thumb": "https://picsum.photos/id/{id}/480/270",
                "full": "https://picsum.photos/id/{id}/1920/1080",
                "resolution": "1920x1080",
            },
            "referer": "https://picsum.photos/",
        },
    },
    {
        "label": "Pixabay 关键词（需 Key）",
        "config": {
            "name": "Pixabay 风景",
            "url": ("https://pixabay.com/api/?key={api_key}"
                    "&q=landscape&image_type=photo&orientation=horizontal"
                    "&per_page={count}&page={page}&safesearch=true"),
            "count": 24,
            "list_path": "hits",
            "fields": {
                "id": "id", "title": "tags", "author": "user",
                "thumb": "webformatURL", "full": "largeImageURL",
                "resolution": "{imageWidth}x{imageHeight}",
            },
            "referer": "https://pixabay.com/",
        },
    },
    {
        "label": "NASA APOD（需免费 Key）",
        "config": {
            "name": "NASA 太空",
            "url": "https://api.nasa.gov/planetary/apod?api_key={api_key}&count={count}",
            "count": 24,
            "list_path": "",
            "fields": {
                "id": "date", "title": "title", "author": "copyright",
                "thumb": "url", "full": "hdurl", "resolution": "",
            },
            "filter_field": "media_type",
            "filter_value": "image",
            "referer": "https://apod.nasa.gov/",
        },
    },
    {
        "label": "空白 HTML 网页源",
        "config": {
            "kind": "html",
            "name": "",
            "url": "",
            "count": 24,
            "selectors": {
                "item": "", "title": "", "author": "",
                "image": "img", "link": "", "full": "",
                "resolution": "", "image_attr": "",
            },
        },
    },
    {
        "label": "空白 JS / 登录网页源",
        "config": {
            "kind": "web",
            "name": "",
            "url": "",
            "count": 24,
            "selectors": {
                "item": "", "title": "", "author": "",
                "image": "img", "link": "", "full": "",
                "resolution": "", "image_attr": "",
            },
        },
    },
]


# ============================================================
# 通用绘图工具
# ============================================================
def _dpr():
    app = QApplication.instance()
    if app is not None and app.primaryScreen() is not None:
        return float(app.primaryScreen().devicePixelRatio())
    return 1.0


def _round_from_pixmap(pix: QPixmap, w, h, radius):
    """把任意图片裁切居中并绘制成圆角矩形"""
    dpr = _dpr()
    tw, th = int(w * dpr), int(h * dpr)
    pm = QPixmap(tw, th)
    pm.fill(Qt.transparent)
    pm.setDevicePixelRatio(dpr)

    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.SmoothPixmapTransform, True)
    clip = QPainterPath()
    clip.addRoundedRect(QRectF(0, 0, w, h), radius, radius)
    p.setClipPath(clip)

    iw, ih = pix.width(), pix.height()
    if iw > 0 and ih > 0:
        tr = w / h
        ir = iw / ih
        if ir > tr:
            cw = int(ih * tr)
            src = QRectF((iw - cw) / 2, 0, cw, ih)
        else:
            ch = int(iw / tr)
            src = QRectF(0, (ih - ch) / 2, iw, ch)
        p.drawPixmap(QRectF(0, 0, w, h), pix, src)
    p.end()
    return pm


def placeholder_pixmap(w, h, radius, icon_name, text, bg="#1b2029", fg="#5f6878"):
    dpr = _dpr()
    pm = QPixmap(int(w * dpr), int(h * dpr))
    pm.fill(Qt.transparent)
    pm.setDevicePixelRatio(dpr)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    clip = QPainterPath()
    clip.addRoundedRect(QRectF(0, 0, w, h), radius, radius)
    p.setClipPath(clip)
    p.fillRect(QRectF(0, 0, w, h), QColor(bg))

    ipm = ic.pixmap(icon_name, 26, fg, 1.5, False, dpr)
    p.drawPixmap(int((w - 26) / 2), int(h / 2 - 22), ipm)

    f = QFont("Microsoft YaHei UI")
    f.setPixelSize(10)
    p.setFont(f)
    p.setPen(QColor(fg))
    p.drawText(QRectF(0, h / 2 + 6, w, 16), Qt.AlignCenter, text)
    p.end()
    return pm


_PLACEHOLDER_CACHE = {}


def card_placeholder(w, h, radius):
    """列表卡片共用的占位图，避免 40 张卡片各自绘制一遍。"""
    key = (w, h, radius)
    pix = _PLACEHOLDER_CACHE.get(key)
    if pix is None:
        pix = placeholder_pixmap(w, h, radius, "image", "加载中", "#141a22", "#6f7b8d")
        _PLACEHOLDER_CACHE[key] = pix
    return pix


_THUMB_CACHE = {}
_THUMB_CACHE_MAX = 260


def video_thumb_pixmap(path, w, h, radius):
    """已生成过预览帧的视频：拿缓存图做圆角缩略图，并加播放角标"""
    f = vt.cache_file(path)
    if not f or not os.path.isfile(f):
        return None

    try:
        mtime = os.path.getmtime(path)
    except OSError:
        mtime = 0
    key = (path, int(mtime), w, h, radius, "vthumb")
    cached = _THUMB_CACHE.get(key)
    if cached is not None:
        return cached

    pix = QPixmap(f)
    if pix.isNull():
        return None
    pm = _round_from_pixmap(pix, w, h, radius)

    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    d = 22
    r = QRectF(w - d - 9, h - d - 9, d, d)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(8, 10, 14, 175))
    p.drawEllipse(r)
    ipm = ic.pixmap("play", 11, "#ffffff", 2.0, True, _dpr())
    p.drawPixmap(int(r.center().x() - 5), int(r.center().y() - 5), ipm)
    p.end()

    if len(_THUMB_CACHE) > _THUMB_CACHE_MAX:
        _THUMB_CACHE.clear()
    _THUMB_CACHE[key] = pm
    return pm


def thumb_pixmap(path, w, h, radius):
    """带缓存的缩略图（使用 QImageReader 按目标尺寸解码，避免全尺寸解码）"""
    ext = os.path.splitext(path)[1].lower()
    if ext in VIDEO_EXTS:
        pm = video_thumb_pixmap(path, w, h, radius)
        if pm is not None:
            return pm
        return placeholder_pixmap(w, h, radius, "film", "视频壁纸", "#1a2330", "#6f8cb3")

    try:
        mtime = os.path.getmtime(path)
    except OSError:
        mtime = 0
    key = (path, int(mtime), w, h, radius)
    cached = _THUMB_CACHE.get(key)
    if cached is not None:
        return cached

    # 异步缩略图服务写过的磁盘缓存，同步调用方（当前背景卡等）可直接复用
    disk_image = ts.load_cached_image(path, w, h, radius, 2.0)
    if disk_image is not None:
        pm = QPixmap.fromImage(disk_image)
        pm.setDevicePixelRatio(2.0)
        _THUMB_CACHE[key] = pm
        return pm

    pix = None
    try:
        reader = QImageReader(path)
        reader.setAutoTransform(True)
        sz = reader.size()
        if sz.isValid():
            reader.setScaledSize(sz.scaled(QSize(int(w * _dpr()), int(h * _dpr())),
                                           Qt.KeepAspectRatioByExpanding))
        img = reader.read()
        if not img.isNull():
            pix = QPixmap.fromImage(img)
    except Exception:
        pix = None

    if pix is None or pix.isNull():
        pix = QPixmap(path)

    if pix is None or pix.isNull():
        pm = placeholder_pixmap(w, h, radius, "image", "无法预览")
    else:
        pm = _round_from_pixmap(pix, w, h, radius)

    if len(_THUMB_CACHE) > _THUMB_CACHE_MAX:
        _THUMB_CACHE.clear()
    _THUMB_CACHE[key] = pm
    return pm


# ============================================================
# 流式布局（自适应列数）
# ============================================================
class FlowLayout(QLayout):
    def __init__(self, parent=None, margin=0, h_spacing=12, v_spacing=12,
                 align="center"):
        super().__init__(parent)
        self._items = []
        self._hint_cache = []
        self._h = h_spacing
        self._v = v_spacing
        self._align = align
        self.setContentsMargins(margin, margin, margin, margin)

    def addItem(self, item):
        self._items.append(item)
        self._hint_cache.clear()
        self.invalidate()

    def addWidget(self, widget):
        # 关键：交给 QLayout 处理父子关系，否则卡片会变成独立窗口
        self.addChildWidget(widget)
        widget.show()
        self.addItem(QWidgetItem(widget))

    def count(self):
        return len(self._items)

    def itemAt(self, index):
        if 0 <= index < len(self._items):
            return self._items[index]
        return None

    def takeAt(self, index):
        if 0 <= index < len(self._items):
            item = self._items.pop(index)
            self._hint_cache.clear()
            self.invalidate()
            return item
        return None

    def invalidate_hints(self):
        """item 尺寸被外部改动（如空状态随窗口改宽度）后调用，丢弃缓存的 sizeHint"""
        self._hint_cache.clear()
        self.invalidate()

    def expandingDirections(self):
        return Qt.Orientations(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._do_layout(QRect(0, 0, width, 0), True)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._do_layout(rect, False)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        m = self.contentsMargins()
        return size + QSize(m.left() + m.right(), m.top() + m.bottom())

    def _do_layout(self, rect, test_only):
        m = self.contentsMargins()
        eff = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        avail = max(0, eff.width())

        # 卡片尺寸固定，sizeHint() 结果可缓存；布局会被反复重算（滚动、缩放、切页），
        # 每次都对全部 item 问两遍 sizeHint 是主要开销。增删 item 时缓存会被清空。
        hints = self._hint_cache
        if len(hints) != len(self._items):
            hints.clear()
            for item in self._items:
                hints.append(item.sizeHint())

        # 先分行，再让每一行水平居中，避免宽窗口下右侧出现大片空档
        rows = []
        row, row_w = [], 0
        for idx, item in enumerate(self._items):
            w = item.widget()
            if w is not None and w.isHidden():
                continue
            hint = hints[idx]
            need = hint.width() if not row else row_w + self._h + hint.width()
            if row and need > avail:
                rows.append((row, row_w))
                row, row_w = [(idx, item)], hint.width()
            else:
                row.append((idx, item))
                row_w = need
        if row:
            rows.append((row, row_w))

        if not rows:
            return 0

        y = eff.y()
        for items_in_row, width in rows:
            offset = (avail - width) // 2 if self._align == "center" and width < avail else 0
            x = eff.x() + max(0, offset)
            line_h = 0
            for idx, item in items_in_row:
                hint = hints[idx]
                if not test_only:
                    item.setGeometry(QRect(QPoint(x, y), hint))
                x += hint.width() + self._h
                line_h = max(line_h, hint.height())
            y += line_h + self._v

        return y - self._v - rect.y() + m.bottom()


class FlowContainer(QWidget):
    """承载流式布局的容器：把 heightForWidth 通告给 QScrollArea"""

    def __init__(self, parent=None, h_spacing=10, v_spacing=14, align="center"):
        super().__init__(parent)
        self.setStyleSheet("FlowContainer { background: transparent; }")
        self.flow = FlowLayout(
            self, margin=0, h_spacing=h_spacing, v_spacing=v_spacing, align=align)
        sp = self.sizePolicy()
        sp.setHeightForWidth(True)
        self.setSizePolicy(sp)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self.flow.heightForWidth(width)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        need = self.flow.heightForWidth(self.width())
        if abs(self.minimumHeight() - need) > 1:
            self.setMinimumHeight(need)
        self.update()


def apply_chip_style(label, text, color=None, bg=None):
    """统一的小胶囊标签样式（用内联样式，避免与全局 QSS 打架）；默认跟随主题色"""
    if color is None:
        color = acc_text()
    if bg is None:
        bg = acc_rgba(0.16)
    if text:
        label.setStyleSheet(
            f"background: {bg}; color: {color}; border-radius: 4px;"
            " padding: 0 5px; font-size: 10px;"
        )
        label.setText(text)
    else:
        label.setStyleSheet("background: transparent; font-size: 10px;")
        label.setText("")


class TagChip(QPushButton):
    """侧栏标签：纯文字，颜色可配置"""

    def __init__(self, tag, count=0, selected=False, parent=None, color=None):
        super().__init__(f"#{tag}", parent)
        self.tag_name = tag
        self.tag_color = color or "#6f9bff"
        self.setObjectName("tagChip")
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(f"{tag} · {count} 张")
        self.setProperty("selected", bool(selected))
        self.setFixedHeight(20)
        self.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Fixed)
        self.set_color(self.tag_color)
        self.ensurePolished()
        self.adjustSize()

    def set_color(self, color):
        base = QColor(color)
        if not base.isValid():
            base = QColor("#6f9bff")
        self.tag_color = base.name()
        hover = base.lighter(118).name()
        selected = base.lighter(138).name()
        self.setStyleSheet(
            "QPushButton { background: transparent; border: none; "
            f"color: {self.tag_color}; font-size: 10px; font-weight: 400; "
            "padding: 0 1px; text-align: left; }"
            f"QPushButton:hover {{ color: {hover}; }}"
            f"QPushButton[selected=\"true\"] {{ color: {selected}; font-weight: 600; }}"
        )


def _blur_pixmap(pix, radius):
    """离屏用 QGraphicsBlurEffect 做高斯模糊，边缘留白后裁回原尺寸，避免四周发虚"""
    if radius <= 0 or pix is None or pix.isNull():
        return pix
    pad = int(radius * 2) + 8
    scene = QGraphicsScene()
    item = QGraphicsPixmapItem(pix)
    eff = QGraphicsBlurEffect()
    eff.setBlurRadius(radius)
    eff.setBlurHints(QGraphicsBlurEffect.QualityHint)
    item.setGraphicsEffect(eff)
    scene.addItem(item)
    img = QImage(pix.width() + 2 * pad, pix.height() + 2 * pad,
                 QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.translate(pad, pad)
    scene.render(p, QRectF(0, 0, pix.width(), pix.height()),
                 QRectF(0, 0, pix.width(), pix.height()))
    p.end()
    return QPixmap.fromImage(img.copy(pad, pad, pix.width(), pix.height()))


def _desaturate(pix, amount):
    """向灰度图混合 amount（0~1），降低背景的色彩干扰"""
    if amount <= 0 or pix is None or pix.isNull():
        return pix
    img = pix.toImage().convertToFormat(QImage.Format_ARGB32_Premultiplied)
    gray = img.convertToFormat(QImage.Format_Grayscale8) \
        .convertToFormat(QImage.Format_ARGB32_Premultiplied)
    p = QPainter(img)
    p.setOpacity(amount)
    p.drawImage(0, 0, gray)
    p.end()
    return QPixmap.fromImage(img)


class HoverOverlay(QWidget):
    """缩略图悬停时浮现的底部信息层：只画一层由透明到深色的渐变"""

    # 尺寸固定，渐变与裁剪路径缓存一份即可，不必每帧重建
    _paint_cache = {}

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_StyledBackground, False)
        self.setAutoFillBackground(False)

    def paintEvent(self, event):
        w, h = self.width(), self.height()
        key = (w, h)
        cached = self._paint_cache.get(key)
        if cached is None:
            clip = QPainterPath()
            clip.addRoundedRect(QRectF(0, 0, w, h), 12, 12)
            grad = QLinearGradient(0, 0, 0, h)
            grad.setColorAt(0.0, QColor(8, 10, 14, 0))
            grad.setColorAt(0.45, QColor(8, 10, 14, 150))
            grad.setColorAt(1.0, QColor(8, 10, 14, 236))
            cached = (clip, QBrush(grad))
            self._paint_cache[key] = cached
        clip, brush = cached

        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setClipPath(clip)
        p.fillRect(self.rect(), brush)
        p.end()


# ============================================================
# 本地缩略图卡片
# ============================================================
class ShowcaseCard(QWidget):
    """侧边栏「当前背景」展示卡：只展示图片，点击查看大图"""
    clicked = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.path = ""
        self._pix = None
        self.setCursor(Qt.PointingHandCursor)
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 12, 0, 0)
        v.setSpacing(0)
        self.img = QLabel(self)
        self.img.setFixedSize(208, 92)
        v.addWidget(self.img)
        # 侧栏高度紧张时允许卡片把图缩到 60px，而不是被裁切
        self.setMinimumHeight(12 + 60)
        self.hide()

    IMG_MAX_H, IMG_MIN_H, IMG_W = 92, 60, 208

    def _apply_pix(self):
        ih = self.IMG_MAX_H
        if self.isVisible():
            ih = max(self.IMG_MIN_H, min(self.IMG_MAX_H, self.height() - 12))
        if self.img.height() != ih:
            self.img.setFixedSize(self.IMG_W, ih)
        if self._pix is not None:
            self.img.setPixmap(_round_from_pixmap(self._pix, self.IMG_W, ih, 10))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._pix is not None and self.isVisible():
            want = max(self.IMG_MIN_H, min(self.IMG_MAX_H, self.height() - 12))
            if want != self.img.height():
                self._apply_pix()

    def set_content(self, path, pix):
        self.path = path or ""
        if not path or pix is None or pix.isNull():
            self._pix = None
            self.hide()
            return
        self._pix = pix
        self._apply_pix()
        self.show()
        # 卡片几何可能是在显示前算好的，显示后下一帧再按实际高度套用一次
        QTimer.singleShot(0, self._apply_pix)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.path:
            self.clicked.emit(self.path)
        super().mousePressEvent(event)


class ThumbnailWidget(QWidget):
    clicked = Signal(str)              # 单击：设为程序窗口背景
    apply_requested = Signal(str)      # 右键「设为桌面壁纸」
    open_large = Signal(str)           # 双击：全窗口查看大图
    rename_requested = Signal(str)     # 右键：重命名显示名
    rename_reset_requested = Signal(str)  # 右键：恢复自动命名
    bg_reset_requested = Signal()      # 右键「恢复默认窗口背景」
    fav_clicked = Signal(str)
    tag_add_requested = Signal(str)
    open_folder_requested = Signal(str)

    TW, TH = CARD_THUMB_W, CARD_THUMB_H
    PAD = CARD_PAD  # 图片四周留给投影与高亮环的空间

    # 所有卡片同尺寸，柔和投影只需预渲染一次并共享；避免每帧重画 6 层抗锯齿路径
    _shadow_cache = {}

    @classmethod
    def _shadow_pixmap(cls):
        dpr = _dpr()
        key = (cls.TW, cls.TH, cls.PAD, round(dpr, 2))
        pm = cls._shadow_cache.get(key)
        if pm is not None:
            return pm
        w, h = cls.TW + cls.PAD * 2, cls.TH + cls.PAD * 2
        pm = QPixmap(int(round(w * dpr)), int(round(h * dpr)))
        pm.fill(Qt.transparent)
        pm.setDevicePixelRatio(dpr)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing, True)
        body = QRectF(cls.PAD, cls.PAD, cls.TW, cls.TH)
        steps = 6
        for i in range(steps, 0, -1):
            r = body.adjusted(-i, -i + 3, i, i + 3)
            path = QPainterPath()
            path.addRoundedRect(r, 12 + i, 12 + i)
            p.fillPath(path, QColor(0, 0, 0, int(28 * (1 - i / (steps + 1.0)))))
        p.end()
        cls._shadow_cache[key] = pm
        return pm

    def __init__(self, image_path, is_fav=False, tags=None, thumb=None, parent=None):
        super().__init__(parent)
        self.CARD_W = self.TW + self.PAD * 2
        self.CARD_H = self.TH + self.PAD * 2
        self.image_path = image_path
        self.is_fav = is_fav
        self.tags = tags or []
        self._selected = False
        self._is_bg = False

        self.setObjectName("thumbCard")
        self.setFixedSize(self.CARD_W, self.CARD_H)
        self.setCursor(Qt.PointingHandCursor)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._show_context_menu)

        # 图片本体：卡片就是一张画，不带底板
        self.img_label = QLabel(self)
        self.img_label.setFixedSize(self.TW, self.TH)
        self.img_label.setAlignment(Qt.AlignCenter)
        if thumb is not None:
            self.img_label.setPixmap(thumb)
        elif os.path.splitext(image_path)[1].lower() in VIDEO_EXTS:
            self.img_label.setPixmap(thumb_pixmap(image_path, self.TW, self.TH, 12))
        else:
            # 本地静态图走异步缩略图服务，先显示共用占位图
            self.img_label.setPixmap(card_placeholder(self.TW, self.TH, 12))
        self.img_label.move(self.PAD, self.PAD)

        # 悬停浮现：右上角「设为桌面壁纸」+ 底部信息条（文件名 + 收藏）
        # 这两层只在鼠标真正移入时才需要；40 张卡片里同时只有一张会悬停，
        # 提前全建会让切页多花约 28ms。改为首次悬停时创建，外观与行为不变。
        self.apply_btn = None
        self.overlay = None
        self.name_label = None
        self.fav_btn = None
        self._display_text = os.path.basename(image_path)

        # 「当前窗口背景」角标
        self.bg_badge = QLabel("背景", self.img_label)
        self.bg_badge.setFixedHeight(18)
        self.bg_badge.move(8, 8)
        self.bg_badge.hide()
        self.refresh_accent()

    def _ensure_hover_layer(self):
        """首次悬停时创建悬停层；已创建则直接返回。"""
        if self.overlay is not None:
            return
        # 右上角「设为桌面壁纸」
        self.apply_btn = QToolButton(self.img_label)
        self.apply_btn.setObjectName("cardAction")
        self.apply_btn.setCursor(Qt.PointingHandCursor)
        self.apply_btn.setToolTip("设为桌面壁纸")
        self.apply_btn.setIcon(ic.icon("check", 13, "#ffffff", 2.2))
        self.apply_btn.setIconSize(QSize(13, 13))
        self.apply_btn.setFixedSize(28, 28)
        self.apply_btn.move(self.TW - 36, 8)
        self.apply_btn.clicked.connect(
            lambda: self.apply_requested.emit(self.image_path))

        # 底部信息条
        self.overlay = HoverOverlay(self.img_label)
        self.overlay.setFixedHeight(48)
        self.overlay.setFixedWidth(self.TW)
        ov = QVBoxLayout(self.overlay)
        ov.setContentsMargins(10, 8, 6, 4)
        ov.setSpacing(0)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        self.name_label = QLabel("")
        self.name_label.setObjectName("cardName")
        self.name_label.setFixedHeight(18)
        self.name_label.setStyleSheet(
            "color:#f2f5fa;font-size:11px;background:transparent;")
        row.addWidget(self.name_label, 1)
        self.fav_btn = QToolButton(self.overlay)
        self.fav_btn.setObjectName("favBtn")
        self.fav_btn.setFixedSize(18, 18)
        self.fav_btn.setCursor(Qt.PointingHandCursor)
        self.fav_btn.setToolTip("收藏")
        self.fav_btn.clicked.connect(
            lambda: self.fav_clicked.emit(self.image_path))
        self._update_fav_icon()
        row.addWidget(self.fav_btn)
        ov.addLayout(row)
        self.overlay.move(0, self.TH - 48)
        # 按钮刚建好，直接套用当前主题色样式（不重置 _accent_key，避免角标重复刷）
        self.apply_btn.setStyleSheet(
            "QToolButton{background:rgba(10,13,18,0.78);border:1px solid rgba(255,255,255,0.18);"
            "border-radius:14px;padding:0;}"
            f"QToolButton:hover{{background:{acc_hex()};border-color:{acc_hex()};}}"
        )
        # 把创建前记录的状态补上
        self.set_display_name(self._display_text)

    # ---- 状态 ----
    def set_display_name(self, text):
        """界面显示自定义名（不再用文件名作为悬停提示）"""
        text = text or os.path.basename(self.image_path)
        self._display_text = text
        if self.name_label is not None:
            self.name_label.setText(text if len(text) <= 10 else text[:9] + "…")

    def set_tags(self, tags):
        # 标签只在「标签页」和右键编辑中展示，卡片与悬停层不再显示
        self.tags = tags or []

    def set_selected(self, on):
        if self._selected == on:
            return
        self._selected = on
        self.update()

    def set_is_bg(self, on):
        """标记为当前窗口背景，显示角标"""
        if self._is_bg == on:
            return
        self._is_bg = on
        self.bg_badge.setVisible(on)

    def refresh_accent(self):
        """主题色变化时刷新内联样式：悬停按钮 / 背景角标 / 标签胶囊"""
        key = (acc_hex(), bool(LIGHT_UI))
        if getattr(self, "_accent_key", None) == key:
            return
        self._accent_key = key
        if self.apply_btn is not None:
            self.apply_btn.setStyleSheet(
                "QToolButton{background:rgba(10,13,18,0.78);border:1px solid rgba(255,255,255,0.18);"
                "border-radius:14px;padding:0;}"
                f"QToolButton:hover{{background:{acc_hex()};border-color:{acc_hex()};}}"
            )
        self.bg_badge.setStyleSheet(
            f"background:{acc_rgba(0.92)};color:#ffffff;border-radius:9px;"
            "padding:0 7px;font-size:10px;font-weight:600;"
        )
        self.bg_badge.adjustSize()
        self.set_tags(self.tags)

    def _update_fav_icon(self):
        if self.fav_btn is None:
            return
        if self.is_fav:
            self.fav_btn.setIcon(ic.icon("star", 15, C_GOLD, 1.6, filled=True))
        else:
            self.fav_btn.setIcon(ic.icon("star", 15, "#4d5665", 1.6, filled=False))

    def set_favorite(self, fav):
        self.is_fav = fav
        self._update_fav_icon()

    def set_thumb_pixmap(self, pix):
        if pix is not None and not pix.isNull():
            self.img_label.setPixmap(pix)

    def refresh_thumb(self):
        """视频预览帧生成后刷新缩略图"""
        self.img_label.setPixmap(thumb_pixmap(self.image_path, self.TW, self.TH, 12))

    # ---- 绘制 ----
    def paintEvent(self, event):
        """卡片 = 柔和投影 + 细描边 + 选中环；图片本体由 img_label 显示"""
        p = QPainter(self)
        body = QRectF(self.PAD, self.PAD, self.TW, self.TH)

        # 柔和投影：直接贴预渲染好的共享位图（等效于原先的 6 层扩散）
        p.drawPixmap(QPoint(0, 0), self._shadow_pixmap())

        p.setRenderHint(QPainter.Antialiasing, True)
        # 一圈极细的亮边，把图片从背景里勾出来
        ring = QPainterPath()
        ring.addRoundedRect(body.adjusted(-1, -1, 1, 1), 13, 13)
        p.setPen(QPen(QColor(255, 255, 255, 72 if self.underMouse() else 40), 1))
        p.setBrush(Qt.NoBrush)
        p.drawPath(ring)

        if self._selected:
            p.setPen(QPen(ACCENT, 2))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(body.adjusted(-3, -3, 3, 3), 14, 14)
        p.end()

    def enterEvent(self, event):
        self._ensure_hover_layer()
        self.apply_btn.show()
        self.apply_btn.raise_()
        self.overlay.show()
        self.overlay.raise_()
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        if self.overlay is not None:
            self.apply_btn.hide()
            self.overlay.hide()
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit(self.image_path)
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.open_large.emit(self.image_path)
        super().mouseDoubleClickEvent(event)

    def _show_context_menu(self, pos):
        self.set_selected(True)  # 右键只高亮选中，不改动窗口背景

        menu = QMenu(self)
        act_set = menu.addAction(ic.icon("image", 15, "#aab4c3"), "设为桌面壁纸")
        act_bg = menu.addAction(ic.icon("layers", 15, "#aab4c3"), "设为窗口背景")
        act_view = menu.addAction(ic.icon("monitor", 15, "#aab4c3"), "查看大图")
        act_tag = menu.addAction(ic.icon("tag", 15, "#aab4c3"), "查看 / 编辑标签…")
        act_rename = menu.addAction(ic.icon("pencil", 15, "#aab4c3"), "重命名显示名…")
        act_rename_reset = menu.addAction(ic.icon("refresh", 15, "#aab4c3"), "恢复自动命名")
        act_fav = menu.addAction(
            ic.icon("star", 15, C_GOLD, 1.6, filled=True),
            "取消收藏" if self.is_fav else "加入收藏",
        )
        menu.addSeparator()
        act_open = menu.addAction(ic.icon("folder", 15, "#aab4c3"), "打开所在文件夹")
        act_bg_reset = menu.addAction(ic.icon("refresh", 15, "#aab4c3"), "恢复默认窗口背景")

        action = menu.exec(self.mapToGlobal(pos))
        if action == act_set:
            self.apply_requested.emit(self.image_path)
        elif action == act_bg:
            self.clicked.emit(self.image_path)
        elif action == act_view:
            self.open_large.emit(self.image_path)
        elif action == act_tag:
            self.tag_add_requested.emit(self.image_path)
        elif action == act_rename:
            self.rename_requested.emit(self.image_path)
        elif action == act_rename_reset:
            self.rename_reset_requested.emit(self.image_path)
        elif action == act_fav:
            self.fav_clicked.emit(self.image_path)
        elif action == act_open:
            self.open_folder_requested.emit(self.image_path)
        elif action == act_bg_reset:
            self.bg_reset_requested.emit()


# ============================================================
# 在线壁纸卡片
# ============================================================
class OnlineThumbWidget(QWidget):
    download_clicked = Signal(str, dict)
    preview_requested = Signal(dict)
    local_open_requested = Signal(str)

    TW, TH = CARD_THUMB_W, CARD_THUMB_H
    PAD = CARD_PAD
    CARD_W, CARD_H = TW + PAD * 2, TH + PAD * 2

    def __init__(self, info, thumb=None, parent=None, loading=False):
        super().__init__(parent)
        self.CARD_W = self.TW + self.PAD * 2
        self.CARD_H = self.TH + self.PAD * 2
        self.info = info
        self.downloaded = False
        self.local_path = ""
        self.loading = loading

        self.setObjectName("thumbCard")
        self.setFixedSize(self.CARD_W, self.CARD_H)
        self.setCursor(Qt.PointingHandCursor)

        # 图片本体：与「全部壁纸」一致，卡片就是一张画，不带底板
        self.img_label = QLabel(self)
        self.img_label.setFixedSize(self.TW, self.TH)
        self.img_label.setAlignment(Qt.AlignCenter)
        self.img_label.setPixmap(placeholder_pixmap(
            self.TW, self.TH, 12, "image", "加载中…" if loading else "加载中", "#1b2029", "#4d5665"))
        self.img_label.move(self.PAD, self.PAD)

        # 悬停浮现：标题 + 分辨率/状态
        self.overlay = HoverOverlay(self.img_label)
        self.overlay.setFixedHeight(48)
        self.overlay.setFixedWidth(self.TW)
        ov = QVBoxLayout(self.overlay)
        ov.setContentsMargins(10, 5, 6, 4)
        ov.setSpacing(0)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)

        name = info.get("title") or info.get("author", "") or "在线壁纸"
        name = name.split(",")[0]
        self.name_label = QLabel(name if len(name) <= 18 else name[:16] + "…")
        self.name_label.setObjectName("cardName")
        self.name_label.setFixedHeight(18)
        self.name_label.setStyleSheet("color:#f2f5fa;font-size:11px;background:transparent;")
        row.addWidget(self.name_label, 1)

        ov.addLayout(row)

        self.state_label = QLabel()
        self.state_label.setObjectName("cardTag")
        self.state_label.setFixedHeight(16)
        ov.addWidget(self.state_label, 0, Qt.AlignLeft)

        res = (info.get("resolution") or "").replace("x", " × ").strip()
        self._resolution_text = res or "网络图片"
        self.set_state(self._resolution_text)
        self.overlay.move(0, self.TH - 48)
        self.overlay.hide()

        # 常驻下载入口：不用先悬停也能发现；下载中/完成后原地反馈
        self.dl_quick = QToolButton(self.img_label)
        self.dl_quick.setObjectName("quickDownload")
        self.dl_quick.setFixedSize(26, 26)
        self.dl_quick.move(self.TW - 33, 7)
        self.dl_quick.setCursor(Qt.PointingHandCursor)
        self.dl_quick.setToolTip("下载到本地壁纸文件夹")
        self.dl_quick.setIcon(ic.icon("download", 14, "#f2f5fa", 1.8))
        self.dl_quick.setIconSize(QSize(14, 14))
        self.dl_quick.clicked.connect(self._on_download)
        if loading or not info.get("full"):
            self.dl_quick.hide()
        else:
            self.dl_quick.raise_()

    def enterEvent(self, event):
        self.overlay.show()
        self.overlay.raise_()
        self.dl_quick.raise_()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.overlay.hide()
        super().leaveEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton and self.info.get("full"):
            self.preview_requested.emit(self.info)
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def contextMenuEvent(self, event):
        menu = QMenu(self)
        act_preview = menu.addAction("查看大图")
        act_preview.setEnabled(bool(self.info.get("full")))
        act_preview.triggered.connect(lambda: self.preview_requested.emit(self.info))
        menu.addSeparator()
        if self.downloaded:
            act_local = menu.addAction("预览本地文件")
            act_local.triggered.connect(
                lambda: self.local_open_requested.emit(self.local_path))
            act_dl = menu.addAction("已下载到本地")
            act_dl.setEnabled(False)
        else:
            act_dl = menu.addAction("下载到本地")
            act_dl.setEnabled(bool(self.info.get("full")))
            act_dl.triggered.connect(self._on_download)
        act_copy = menu.addAction("复制图片地址")
        act_copy.setEnabled(bool(self.info.get("full")))
        act_copy.triggered.connect(
            lambda: QApplication.clipboard().setText(self.info.get("full", "")))
        menu.exec(event.globalPos())

    def set_state(self, text, color=None, bg=None):
        if text:
            apply_chip_style(self.state_label, text, color or "#aeb8c7",
                             bg or "rgba(255,255,255,0.10)")
            self.state_label.show()
        else:
            self.state_label.hide()

    def _set_name_offset(self, lowered):
        """已下载时不显示状态文字，把标题下移填补空位。"""
        layout = self.overlay.layout()
        if layout is not None:
            layout.setContentsMargins(10, 22 if lowered else 5, 6, 4)
        self.overlay.update()

    def set_thumb_bytes(self, data):
        pix = QPixmap()
        if pix.loadFromData(data) and not pix.isNull():
            self.img_label.setPixmap(_round_from_pixmap(pix, self.TW, self.TH, 12))
        else:
            self.set_thumb_error()

    def set_thumb_error(self):
        self.img_label.setPixmap(placeholder_pixmap(
            self.TW, self.TH, 12, "image", "加载失败", "#1b2029", "#4d5665"))

    def _on_download(self):
        if self.downloaded:
            if self.local_path and os.path.isfile(self.local_path):
                self.local_open_requested.emit(self.local_path)
                return
            # 本地文件被删除或移动：恢复成可下载，不要让卡片一直卡在“已下载”。
            self.downloaded = False
            self.local_path = ""
            self.info.pop("local_path", None)
            self.dl_quick.setStyleSheet("")
            self.dl_quick.setIcon(ic.icon("download", 14, "#f2f5fa", 1.8))
            self.dl_quick.setToolTip("下载到本地壁纸文件夹")
            self.set_state(self._resolution_text)
            self._set_name_offset(False)
        if not self.info.get("full"):
            return
        self.dl_quick.setEnabled(False)
        self.dl_quick.setStyleSheet("")
        self.dl_quick.setIcon(ic.icon("clock", 14, "#8f9aab", 1.8))
        self.dl_quick.setToolTip("正在下载…")
        self.set_state("下载中…")
        self.download_clicked.emit(self.info["full"], self.info)

    def mark_downloaded(self, local_path=""):
        self.downloaded = True
        self.local_path = local_path or self.local_path
        if self.local_path:
            self.info["local_path"] = self.local_path
        self.dl_quick.setEnabled(True)
        self.dl_quick.setStyleSheet(
            "QToolButton#quickDownload { background:#238636; border:1px solid #3fb950; }"
            "QToolButton#quickDownload:hover { background:#2ea043; border-color:#56d364; }"
        )
        self.dl_quick.setIcon(ic.icon("check", 14, "#ffffff", 2.4))
        self.dl_quick.setToolTip("已下载 · 双击预览本地文件")
        # 绿色下载按钮已经表达完成态，不再在卡片上重复写「已下载」
        self.set_state("")
        self._set_name_offset(True)

    def mark_failed(self):
        self.dl_quick.setEnabled(True)
        self.dl_quick.setStyleSheet("")
        self.dl_quick.setIcon(ic.icon("download", 14, "#f2f5fa", 1.8))
        self.dl_quick.setToolTip("下载失败，点击重试")
        self._set_name_offset(False)
        self.set_state("下载失败，点击重试", "#e5766b", "rgba(229,118,107,0.14)")


# ============================================================
# 预览面板
# ============================================================
class PreviewPanel(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(206)
        self._pix = None
        self._title = ""
        self._sub = ""
        self._hint = "选择一张壁纸查看预览"
        self._sub = "单击预览大图 · 双击直接应用到桌面"
        self._is_video = False
        self.current_path = ""
        self._player = None
        self._sink = None
        self._audio = None
        self._frame = QImage()

    def _ensure_player(self):
        if self._player is not None:
            return
        self._player = QMediaPlayer(self)
        self._sink = QVideoSink(self)
        self._audio = QAudioOutput(self)
        self._audio.setVolume(0.0)
        self._player.setVideoSink(self._sink)
        self._player.setAudioOutput(self._audio)
        self._player.setLoops(QMediaPlayer.Infinite)
        self._sink.videoFrameChanged.connect(self._on_preview_frame)

    def _on_preview_frame(self, frame):
        if not frame.isValid():
            return
        img = frame.toImage()
        if img.isNull():
            return
        self._frame = img
        self.update()

    def _start_video(self, path):
        self._ensure_player()
        self._frame = QImage()
        self._player.setSource(QUrl.fromLocalFile(path))
        self._player.play()

    def _stop_video(self):
        self._frame = QImage()
        if self._player is not None:
            self._player.stop()
            self._player.setSource(QUrl())

    def show_image(self, path, title=None):
        self.current_path = path
        self._is_video = os.path.splitext(path)[1].lower() in VIDEO_EXTS
        self._title = title or os.path.basename(path)
        if self._is_video:
            self._pix = None
            self._start_video(path)
        else:
            self._stop_video()
            self._pix = QPixmap(path)
            if self._pix is not None and self._pix.isNull():
                self._pix = None

        parts = []
        try:
            sz = QImageReader(path).size()
            if sz.isValid():
                parts.append(f"{sz.width()} × {sz.height()}")
        except Exception:
            pass
        try:
            kb = os.path.getsize(path) / 1024.0
            parts.append(f"{kb / 1024:.1f} MB" if kb >= 1024 else f"{kb:.0f} KB")
        except OSError:
            pass
        if self._is_video:
            parts.append("动态壁纸 · 正在预览（静音）")
        self._sub = "   ·   ".join(parts)
        self.update()

    def clear_video(self):
        self._stop_video()
        self.current_path = ""

    def pause_video(self):
        """窗口隐藏/最小化时暂停解码，保留最后一帧做静态预览"""
        if self._is_video and self._player is not None:
            if self._player.playbackState() == QMediaPlayer.PlayingState:
                self._player.pause()

    def resume_video(self):
        if self._is_video and self._player is not None and self.current_path:
            self._player.play()

    def show_hint(self, text, sub=""):
        self._stop_video()
        self.current_path = ""
        self._pix = None
        self._title = ""
        self._sub = sub
        self._hint = text
        self._is_video = False
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)

        w, h = self.width(), self.height()
        outer = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        clip = QPainterPath()
        clip.addRoundedRect(outer, 14, 14)

        p.save()
        p.setClipPath(clip)
        p.fillRect(self.rect(), QColor("#111419"))

        content = self._pix is not None or (self._is_video and not self._frame.isNull())

        if content:
            if self._pix is not None:
                iw, ih = self._pix.width(), self._pix.height()
            else:
                iw, ih = self._frame.width(), self._frame.height()
            tr = w / float(h)
            ir = iw / float(ih) if ih else tr
            if ir > tr:
                cw = int(ih * tr)
                src = QRectF((iw - cw) / 2, 0, cw, ih)
            else:
                ch = int(iw / tr)
                src = QRectF(0, (ih - ch) / 2, iw, ch)
            if self._pix is not None:
                p.drawPixmap(QRectF(0, 0, w, h), self._pix, src)
            else:
                p.drawImage(QRectF(0, 0, w, h), self._frame, src)

            grad = QLinearGradient(0, h - 104, 0, h)
            grad.setColorAt(0.0, QColor(8, 10, 14, 0))
            grad.setColorAt(1.0, QColor(8, 10, 14, 240))
            p.fillRect(QRectF(0, h - 104, w, 104), QBrush(grad))

            f = QFont("Microsoft YaHei UI")
            f.setPixelSize(14)
            f.setBold(True)
            p.setFont(f)
            p.setPen(QColor("#f2f5fa"))
            p.drawText(QRectF(22, h - 50, w - 44, 24),
                       Qt.AlignLeft | Qt.AlignVCenter, self._title)

            if self._sub:
                f2 = QFont("Microsoft YaHei UI")
                f2.setPixelSize(11)
                p.setFont(f2)
                p.setPen(QColor(190, 202, 218, 200))
                p.drawText(QRectF(22, h - 27, w - 44, 18),
                           Qt.AlignLeft | Qt.AlignVCenter, self._sub)
        else:
            ipm = ic.pixmap("film" if self._is_video else "image",
                            36, "#39424f", 1.4, False, _dpr())
            p.drawPixmap(int((w - 36) / 2), int(h / 2 - 40), ipm)
            f = QFont("Microsoft YaHei UI")
            f.setPixelSize(12)
            p.setFont(f)
            p.setPen(QColor(C_TEXT3))
            p.drawText(QRectF(0, h / 2 + 2, w, 20), Qt.AlignCenter, self._hint)
            if self._sub:
                f2 = QFont("Microsoft YaHei UI")
                f2.setPixelSize(11)
                p.setFont(f2)
                p.setPen(QColor("#4a5364"))
                p.drawText(QRectF(0, h / 2 + 24, w, 18), Qt.AlignCenter, self._sub)
        p.restore()

        p.setPen(QPen(QColor(C_BORDER), 1))
        p.setBrush(Qt.NoBrush)
        p.drawPath(clip)
        p.end()


class WindowBackground(QWidget):
    """程序窗口背景层：壁纸按窗口裁切铺满 → 轻模糊 → 轻压暗。
    压暗主要交给半透明面板自身，背景保持鲜亮、一眼可辨认"""

    MARGIN = 48  # 模糊时四周多渲染的留白

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pix = None
        self._cache_key = None
        self._cache_pix = None
        self.dim = 22    # 暗化百分比
        self.blur = 18   # 模糊强度 0–100
        self.base_color = C_BG  # 无壁纸时的底色（昼间主题切为浅色）
        self.light = False      # 昼间主题：压暗层改为白色薄雾，保证深色文字可读
        self._overlay_cache = {}  # 压暗 / 暗角 / 上下渐变画刷缓存
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._recompute_now)

    def has_wallpaper(self):
        return self._pix is not None

    def set_wallpaper(self, pixmap):
        self._pix = pixmap
        self._cache_key = None
        self._cache_pix = None
        self.update()

    # ---- 背景 pixmap 计算（按尺寸缓存；拖动窗口时先用旧图顶着，停稳后再重算）----
    def _recompute(self, w, h):
        iw, ih = self._pix.width(), self._pix.height()
        tw, th = w + 2 * self.MARGIN, h + 2 * self.MARGIN
        tr = tw / float(th)
        ir = iw / float(ih) if ih else tr
        if ir > tr:
            cw = int(ih * tr)
            src = QRectF((iw - cw) / 2, 0, cw, ih)
        else:
            ch = int(iw / tr)
            src = QRectF(0, (ih - ch) / 2, iw, ch)
        out = self._pix.copy(src.toRect()).scaled(
            tw, th, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        if self.blur > 0:
            out = _blur_pixmap(out, self.blur * 0.4)
        out = out.copy(self.MARGIN, self.MARGIN, w, h)
        self._cache_key = (w, h, self.blur)
        self._cache_pix = out

    def _recompute_now(self):
        if self._pix is None:
            return
        self._recompute(self.width(), self.height())
        self.update()

    def _current(self):
        key = (self.width(), self.height(), self.blur)
        if key != self._cache_key:
            if self._cache_pix is None:
                self._recompute(self.width(), self.height())
            elif not self._timer.isActive():
                self._timer.start(160)
        return self._cache_pix

    def _overlay_brushes(self, w, h):
        """压暗 / 暗角 / 上下渐变只跟尺寸与主题有关，缓存起来避免每帧重建"""
        key = (w, h, self.dim, bool(self.light))
        cached = self._overlay_cache.get(key)
        if cached is not None:
            return cached

        k = self.dim / 100.0
        if self.light:
            wash = QColor(255, 255, 255, int(255 * (0.32 + 0.55 * k)))
            vg_c = QColor(255, 255, 255, 26)
            edge = QColor(255, 255, 255, 110)
            edge2 = QColor(255, 255, 255, 120)
            edge0 = QColor(255, 255, 255, 0)
            vg_end = QColor(255, 255, 255, 0)
        else:
            wash = QColor(0, 0, 0, int(255 * k))
            vg_c = QColor(0, 0, 0, 26)
            edge = QColor(8, 10, 14, 110)
            edge2 = QColor(8, 10, 14, 120)
            edge0 = QColor(8, 10, 14, 0)
            vg_end = QColor(0, 0, 0, 0)

        vg = QRadialGradient(QPointF(w / 2.0, h / 2.0), max(w, h) * 0.72)
        vg.setColorAt(0.0, vg_c)
        vg.setColorAt(1.0, vg_end)
        top = QLinearGradient(0, 0, 0, 130)
        top.setColorAt(0.0, edge)
        top.setColorAt(1.0, edge0)
        bottom = QLinearGradient(0, h - 110, 0, h)
        bottom.setColorAt(0.0, edge0)
        bottom.setColorAt(1.0, edge2)

        cached = (wash, QBrush(vg), QBrush(top), QBrush(bottom))
        # 窗口连续缩放时尺寸会不断变化，只保留最近几份，避免缓存无限增长
        if len(self._overlay_cache) > 6:
            self._overlay_cache.clear()
        self._overlay_cache[key] = cached
        return cached

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        w, h = self.width(), self.height()
        # 主窗口四角圆弧：整块背景按圆角裁切；最大化时用直角铺满
        r = 0 if self.window().isMaximized() else WIN_RADIUS
        if r > 0:
            path = QPainterPath()
            path.addRoundedRect(QRectF(self.rect()), r, r)
            p.setClipPath(path)
        p.fillRect(self.rect(), QColor(self.base_color))
        if self._pix is None:
            p.end()
            return
        p.drawPixmap(self.rect(), self._current())
        # 轻微整体压暗 / 提亮；可读性主要由面板自身的磨砂保证
        # 夜间：黑色压暗；昼间：白色薄雾。强度都由同一个「压暗」滑块驱动
        wash, vg_brush, top_brush, bottom_brush = self._overlay_brushes(w, h)
        p.fillRect(self.rect(), wash)
        # 很淡的中央暗角 / 提亮，仅增加一点层次
        p.fillRect(self.rect(), vg_brush)
        # 顶部 / 底部渐变压暗 / 提亮，让标题区和底栏更清晰
        p.fillRect(QRectF(0, 0, w, 130), top_brush)
        p.fillRect(QRectF(0, h - 110, w, 110), bottom_brush)
        p.end()


class BigPreview(PreviewPanel):
    """全窗口大图预览：单击缩略图后铺满整个窗口，Esc 或右上角 × 返回网格"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(0)
        self.setMaximumHeight(16777215)
        self.setFocusPolicy(Qt.StrongFocus)
        self._cache_key = None
        self._cache_pix = None

        self.close_btn = QToolButton(self)
        self.close_btn.setCursor(Qt.PointingHandCursor)
        self.close_btn.setIcon(ic.icon("x", 16, "#e6eaf2", 1.9))
        self.close_btn.setIconSize(QSize(16, 16))
        self.close_btn.setFixedSize(36, 36)
        self.close_btn.setToolTip("返回 (Esc)")
        self.close_btn.setStyleSheet(
            "QToolButton{background:rgba(8,10,14,0.55);border:none;border-radius:18px;padding:0;}"
            "QToolButton:hover{background:rgba(40,46,58,0.9);}"
        )
        self.close_btn.clicked.connect(self.close_preview)

        sc = QShortcut(QKeySequence("Escape"), self)
        sc.activated.connect(self.close_preview)
        self.hide()

    # ---- 打开 / 关闭 ----
    def show_image(self, path, title=None):
        super().show_image(path, title)
        if self._pix is None and not self._is_video:
            return  # 图片读不出来就不打开
        self._cache_key = None
        self._cache_pix = None
        host = self.parentWidget()
        if host is not None:
            self.setGeometry(host.rect())
        self.show()
        self.raise_()
        self.setFocus()

    def show_pixmap(self, pix, title=None, sub=""):
        """在线壁纸先用缩略图立即铺满，原图下载完成后再替换"""
        if pix is None or pix.isNull():
            return
        self._stop_video()
        self._pix = QPixmap(pix)
        self.current_path = ""
        self._is_video = False
        self._title = title or "在线壁纸"
        self._sub = sub
        self._hint = ""
        self._cache_key = None
        self._cache_pix = None
        host = self.parentWidget()
        if host is not None:
            self.setGeometry(host.rect())
        self.show()
        self.raise_()
        self.setFocus()

    def show_hint(self, text="", sub=""):
        """网格被清空或切换视图时关闭大图"""
        self.close_preview()

    def close_preview(self):
        if not self.isVisible():
            return
        self.hide()
        self._stop_video()
        self._is_video = False
        self.current_path = ""

    # ---- 绘制 ----
    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.close_btn.move(self.width() - 36 - 14, 14)

    def _scaled_pixmap(self, w, h):
        """按窗口尺寸缓存裁切缩放结果，避免大图每次重绘都重新缩放"""
        iw, ih = self._pix.width(), self._pix.height()
        key = (self.current_path, w, h)
        if self._cache_key != key or self._cache_pix is None:
            tr = w / float(h)
            ir = iw / float(ih) if ih else tr
            if ir > tr:
                cw = int(ih * tr)
                src = QRectF((iw - cw) / 2, 0, cw, ih)
            else:
                ch = int(iw / tr)
                src = QRectF(0, (ih - ch) / 2, iw, ch)
            self._cache_pix = self._pix.copy(src.toRect()).scaled(
                w, h, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
            self._cache_key = key
        return self._cache_pix

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        w, h = self.width(), self.height()
        p.fillRect(self.rect(), QColor("#0b0d11"))

        if self._pix is not None:
            p.drawPixmap(0, 0, self._scaled_pixmap(w, h))
        elif self._is_video and not self._frame.isNull():
            iw, ih = self._frame.width(), self._frame.height()
            tr = w / float(h)
            ir = iw / float(ih) if ih else tr
            if ir > tr:
                cw = int(ih * tr)
                src = QRectF((iw - cw) / 2, 0, cw, ih)
            else:
                ch = int(iw / tr)
                src = QRectF(0, (ih - ch) / 2, iw, ch)
            p.drawImage(QRectF(0, 0, w, h), self._frame, src)
        else:
            f = QFont("Microsoft YaHei UI")
            f.setPixelSize(13)
            p.setFont(f)
            p.setPen(QColor(C_TEXT3))
            p.drawText(self.rect(), Qt.AlignCenter,
                       "正在加载…" if self._is_video else "无法预览此文件")
            p.end()
            return

        # 底部常驻信息栏（不自动隐藏）
        grad = QLinearGradient(0, h - 92, 0, h)
        grad.setColorAt(0.0, QColor(8, 10, 14, 0))
        grad.setColorAt(1.0, QColor(8, 10, 14, 225))
        p.fillRect(QRectF(0, h - 92, w, 92), QBrush(grad))

        f = QFont("Microsoft YaHei UI")
        f.setPixelSize(15)
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor("#f2f5fa"))
        p.drawText(QRectF(28, h - 58, w - 56, 26),
                   Qt.AlignLeft | Qt.AlignVCenter, self._title)

        if self._sub:
            f2 = QFont("Microsoft YaHei UI")
            f2.setPixelSize(12)
            p.setFont(f2)
            p.setPen(QColor(190, 202, 218, 215))
            p.drawText(QRectF(28, h - 30, w - 56 - 120, 18),
                       Qt.AlignLeft | Qt.AlignVCenter, self._sub)

        f3 = QFont("Microsoft YaHei UI")
        f3.setPixelSize(11)
        p.setFont(f3)
        p.setPen(QColor(190, 202, 218, 180))
        p.drawText(QRectF(w - 136, h - 30, 108, 18),
                   Qt.AlignRight | Qt.AlignVCenter, "Esc 返回")
        p.end()


# ============================================================
# 空状态
# ============================================================
class EmptyState(QWidget):
    def __init__(self, title, sub, parent=None):
        super().__init__(parent)
        self.title = title
        self.sub = sub
        self.setFixedHeight(230)
        self.setFixedWidth(420)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        w, h = self.width(), self.height()
        ipm = ic.pixmap("image", 40, "#2f3743", 1.3, False, _dpr())
        p.drawPixmap(int((w - 40) / 2), int(h / 2 - 62), ipm)

        f = QFont("Microsoft YaHei UI")
        f.setPixelSize(13)
        p.setFont(f)
        p.setPen(QColor("#7d8798"))
        p.drawText(QRectF(0, h / 2 - 10, w, 22), Qt.AlignCenter, self.title)

        f2 = QFont("Microsoft YaHei UI")
        f2.setPixelSize(11)
        p.setFont(f2)
        p.setPen(QColor("#4d5665"))
        p.drawText(QRectF(0, h / 2 + 14, w, 20), Qt.AlignCenter, self.sub)
        p.end()


# ============================================================
# 后台线程
# ============================================================
class OnlineLoader(QThread):
    """拉取在线壁纸列表"""
    done = Signal(list)
    failed = Signal(str)

    PAGE_SIZE = 20

    def __init__(self, source="360:9", page=0, pixabay_key="", custom_source=None):
        super().__init__()
        self.source = source
        self.page = max(0, int(page))
        self.pixabay_key = (pixabay_key or "").strip()
        self.custom_source = custom_source

    def run(self):
        base = self.source.split(":", 1)[0]
        error = ""
        try:
            if base == "360":
                cid = self.source.split(":", 1)[1] or "9"
                result = WallpaperEngine.fetch_360_list(
                    cid=cid, start=self.page * self.PAGE_SIZE, count=self.PAGE_SIZE)
            elif base == "bing":
                # 官方接口 + 本地历史累积：首次约 15 张，逐日累积到 32 张
                result = WallpaperEngine.fetch_bing_list(count=32)
            elif base == "deepin":
                result = WallpaperEngine.fetch_deepin_list()
            elif base == "wallhaven":
                result = WallpaperEngine.fetch_wallhaven_list(count=24)
            elif base == "pixabay":
                result = WallpaperEngine.fetch_pixabay_list(
                    self.pixabay_key, count=24)
            elif self.custom_source:
                kind = str(self.custom_source.get("kind") or "api")
                if kind == "html":
                    result = WallpaperEngine.fetch_custom_html_list(
                        self.custom_source,
                        count=self.custom_source.get("count", 24),
                        page=self.page + 1)
                else:
                    result = WallpaperEngine.fetch_custom_api_list(
                        self.custom_source,
                        count=self.custom_source.get("count", 24),
                        page=self.page + 1)
            else:
                result = []
        except Exception as exc:
            result = []
            error = str(exc) or exc.__class__.__name__
        if result:
            self.done.emit(result)
        else:
            self.failed.emit(error)


class CustomSourceTestThread(QThread):
    """在设置窗口里测试自定义 API 源，不阻塞界面。"""
    done = Signal(list)
    failed = Signal(str)

    def __init__(self, source, count=6):
        super().__init__()
        self.source = dict(source or {})
        self.count = max(4, min(12, int(count or 6)))

    def run(self):
        try:
            if self.isInterruptionRequested():
                return
            kind = str(self.source.get("kind") or "api")
            if kind == "html":
                items = WallpaperEngine.fetch_custom_html_list(
                    self.source, count=self.count, page=1, use_cache=False)
            else:
                items = WallpaperEngine.fetch_custom_api_list(
                    self.source, count=self.count, page=1, use_cache=False)
            if not self.isInterruptionRequested():
                self.done.emit(items)
        except Exception as exc:
            if not self.isInterruptionRequested():
                self.failed.emit(str(exc) or exc.__class__.__name__)


class CustomSourceDetectThread(QThread):
    """抓取 HTML / 使用已渲染页面，自动猜一组选择器。"""
    done = Signal(object, str, str)
    failed = Signal(str)

    def __init__(self, source, html_text="", base_url="", page=1):
        super().__init__()
        self.source = dict(source or {})
        self.html_text = str(html_text or "")
        self.base_url = str(base_url or "")
        self.page = max(1, int(page or 1))

    def run(self):
        try:
            if self.isInterruptionRequested():
                return
            html_text = self.html_text
            base_url = self.base_url
            if not html_text:
                html_text, base_url = WallpaperEngine.fetch_custom_html_page(
                    self.source, self.page)
            result = WallpaperEngine.suggest_custom_selectors(
                self.source, html_text, base_url)
            if not self.isInterruptionRequested():
                self.done.emit(result, html_text, base_url)
        except Exception as exc:
            if not self.isInterruptionRequested():
                self.failed.emit(str(exc) or exc.__class__.__name__)


_CUSTOM_SOURCE_THREADS = set()


def _track_custom_source_thread(thread):
    """设置窗口关闭时线程可能仍在收尾，保留引用直到 finished。"""
    _CUSTOM_SOURCE_THREADS.add(thread)
    thread.finished.connect(
        lambda t=thread: _CUSTOM_SOURCE_THREADS.discard(t))


class OnlineThumbLoader(QThread):
    """并发下载在线缩略图（8 路），带磁盘缓存，不阻塞界面"""
    one = Signal(int, bytes)

    CACHE_DIR = os.path.join(
        os.environ.get("LOCALAPPDATA", os.path.expanduser("~")),
        "Paperly", "online_cache", "thumbs",
    )
    WORKERS = 8

    def __init__(self, tasks, referer="", cookie=""):
        super().__init__()
        self.tasks = tasks
        self.referer = str(referer or "")
        self.cookie = str(cookie or "")

    @staticmethod
    def _cache_path(url):
        key = hashlib.md5(url.encode("utf-8")).hexdigest()
        return os.path.join(OnlineThumbLoader.CACHE_DIR, key + ".img")

    def run(self):
        import urllib.request
        import concurrent.futures as cf
        os.makedirs(self.CACHE_DIR, exist_ok=True)

        def load(item):
            if len(item) >= 3:
                idx, url, task_cookie = item[0], item[1], item[2]
            else:
                idx, url = item
                task_cookie = self.cookie
            if self.isInterruptionRequested():
                return
            cp = self._cache_path(url)
            if os.path.isfile(cp):
                try:
                    data = open(cp, "rb").read()
                    if data:
                        self.one.emit(idx, data)
                        return
                except OSError:
                    pass
            data = b""
            headers = {
                "User-Agent": "Mozilla/5.0",
                "Accept": "image/avif,image/webp,image/*,*/*;q=0.8",
            }
            if self.referer:
                headers["Referer"] = self.referer
            elif "360" in url or "qhimg" in url or "qhimgs" in url:
                headers["Referer"] = "http://zhuti.360.cn/"
            if task_cookie:
                headers["Cookie"] = task_cookie
            for _ in range(2):
                try:
                    req = urllib.request.Request(url, headers=headers)
                    data = urllib.request.urlopen(req, timeout=20).read()
                    if data:
                        break
                except Exception:
                    data = b""
                if self.isInterruptionRequested():
                    return
            if data:
                try:
                    with open(cp, "wb") as f:
                        f.write(data)
                except OSError:
                    pass
            if not self.isInterruptionRequested():
                self.one.emit(idx, data)

        with cf.ThreadPoolExecutor(max_workers=self.WORKERS) as ex:
            list(ex.map(load, self.tasks))


class Downloader(QThread):
    done = Signal(str)
    failed = Signal(str)

    @staticmethod
    def _friendly_error(msg):
        raw = str(msg or "")
        low = raw.lower()
        if "10061" in raw or "refused" in low or "拒绝" in raw:
            return "连接被拒绝"
        if "timed out" in low or "timeout" in low or "超时" in raw:
            return "网络超时"
        if "403" in raw:
            return "服务器拒绝访问（403）"
        if "404" in raw:
            return "图片不存在（404）"
        if "文件太小" in raw:
            return "服务器返回内容过小"
        if "不是有效图片" in raw:
            return "服务器返回的不是图片"
        if "getaddrinfo" in low or "name or service" in low:
            return "域名解析失败"
        return raw[:80] or "网络异常"

    def __init__(self, url, save_dir, referer="", cookie=""):
        super().__init__()
        self.url = url
        self.save_dir = save_dir
        self.referer = str(referer or "")
        self.cookie = str(cookie or "")
        low = (url or "").lower()
        if not self.referer and ("360" in low or "qhimg" in low or "qhimgs" in low):
            self.referer = "http://zhuti.360.cn/"

    def run(self):
        save_path = None
        temp_path = None
        try:
            import urllib.request
            ext = ".jpg"
            clean = self.url.split("?")[0].lower()
            for e in (".png", ".webp", ".jpg", ".jpeg"):
                if clean.endswith(e):
                    ext = e
                    break
            name = "online_" + hashlib.md5(self.url.encode("utf-8")).hexdigest()[:10] + ext
            save_path = os.path.join(self.save_dir, name)
            if os.path.exists(save_path):
                if os.path.getsize(save_path) >= 8000 and QImageReader(save_path).size().isValid():
                    self.done.emit(save_path)
                    return
                try:
                    os.remove(save_path)
                except OSError:
                    pass

            # 360 图床偶尔会抖一下：短超时单次请求很容易直接判失败，这里重试并做原子写入
            last_error = "网络请求失败"
            for attempt in range(3):
                try:
                    req_url = self.url
                    if attempt == 1 and req_url.startswith("http://"):
                        req_url = "https://" + req_url[7:]
                    req = urllib.request.Request(req_url, headers={
                        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
                        "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
                    })
                    if self.referer:
                        req.add_header("Referer", self.referer)
                    if self.cookie:
                        req.add_header("Cookie", self.cookie)
                    with urllib.request.urlopen(req, timeout=30) as resp:
                        data = resp.read()
                    if len(data) < 8000:
                        raise ValueError("文件太小（%d 字节）" % len(data))

                    temp_path = save_path + ".part"
                    with open(temp_path, "wb") as f:
                        f.write(data)
                    if not QImageReader(temp_path).size().isValid():
                        raise ValueError("返回内容不是有效图片")
                    os.replace(temp_path, save_path)
                    temp_path = None
                    self.done.emit(save_path)
                    return
                except Exception as exc:
                    last_error = str(exc) or exc.__class__.__name__
                    if temp_path:
                        try:
                            os.remove(temp_path)
                        except OSError:
                            pass
                        temp_path = None
                    if attempt < 2:
                        time.sleep(0.7 + attempt * 0.6)
            self.failed.emit(self._friendly_error(last_error))
        except Exception as exc:
            if temp_path:
                try:
                    os.remove(temp_path)
                except OSError:
                    pass
            self.failed.emit(self._friendly_error(str(exc) or "下载失败"))


class PixelThemeToggle(QWidget):
    """新拟态昼 / 夜开关（1:1 复刻参考视频）。
    轨道：浅灰 / 近黑胶囊，昼间微凸、夜间内凹；滑块：凸起圆角方块，昼间奶白、夜间深灰。
    图标：像素太阳（昼）/ 像素月亮（夜）；切换时旧图标碎裂成粒子四散，新图标由粒子汇聚。
    光边：霓虹线贴在滑块外侧——昼间橙色贴上 / 右缘，夜间蓝紫色贴左 / 下缘，随滑块位置交叉过渡。
    对外接口沿用旧开关：index 0 = 昼（滑块在右），1 = 夜（滑块在左）。"""

    changed = Signal(int)

    TRACK_W, TRACK_H, MARGIN = 60, 30, 6
    GRID = 11                       # 像素图标网格
    PIXEL = 1.75                    # 每个像素格的边长（按旧版比例缩小）
    SLIDE_MS = 460                  # 滑块滑动时长
    PARTICLE_MS = 520               # 旧图标粒子寿命
    ARRIVE_MS = 360                 # 新图标像素汇聚时长

    # 像素太阳：中心 3×3 实心块 + 八向不规则短线
    SUN = {
        (5, 1), (3, 2), (9, 2), (7, 3),
        (4, 4), (5, 4), (6, 4),
        (1, 5), (4, 5), (5, 5), (6, 5), (10, 5),
        (4, 6), (5, 6), (6, 6),
        (3, 7), (2, 8), (8, 8), (5, 9),
    }
    # 像素月亮：新月（右侧被"挖掉"）+ 右上角三颗星光
    _MOON_SPARKS = {(8, 1), (9, 3), (7, 2)}

    C_TRACK_DAY = QColor(233, 231, 227)
    C_TRACK_NIGHT = QColor(13, 13, 16)
    C_KNOB_DAY = QColor(250, 248, 244)
    C_KNOB_NIGHT = QColor(46, 46, 52)
    C_ICON_DAY = QColor(62, 62, 66)
    C_ICON_NIGHT = QColor(246, 243, 255)
    C_RIM_DAY = QColor(255, 228, 120)
    C_RIM_DAY_GLOW = QColor(255, 156, 40)
    C_RIM_NIGHT = QColor(224, 218, 255)
    C_RIM_NIGHT_GLOW = QColor(128, 116, 255)

    def __init__(self, index=1, parent=None):
        super().__init__(parent)
        self._index = 1 if index else 0            # 0 昼 / 1 夜
        self._pos = 0.0 if self._index == 1 else 1.0   # 滑块位置：0 左(夜) → 1 右(昼)
        self._from = self._pos
        self._target = self._pos
        self._t0 = None
        self._particles = []                       # 旧图标碎裂粒子
        self._arrivals = []                        # 新图标汇聚像素
        self._frame = QTimer(self)
        self._frame.setTimerType(Qt.PreciseTimer)
        self._frame.setInterval(16)
        self._frame.timeout.connect(self._tick)
        self.setFixedSize(self.TRACK_W + 2 * self.MARGIN, self.TRACK_H + 2 * self.MARGIN)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("昼 / 夜 主题切换")

    # ---------- 像素月亮（按两个圆的差集生成新月）----------
    @classmethod
    def _build_moon(cls):
        g = cls.GRID
        cells = set()
        cx, cy, r = g * 0.40, g * 0.50, g * 0.34
        bx, by, br = g * 0.63, g * 0.46, g * 0.31
        for y in range(g):
            for x in range(g):
                d1 = ((x + 0.5 - cx) ** 2 + (y + 0.5 - cy) ** 2) ** 0.5
                d2 = ((x + 0.5 - bx) ** 2 + (y + 0.5 - by) ** 2) ** 0.5
                if d1 <= r and d2 > br:
                    cells.add((x, y))
        return cells | cls._MOON_SPARKS

    MOON = None  # 类定义后填充

    # ---------- 对外接口 ----------
    def current(self):
        return self._index

    def set_current(self, index, animated=True):
        index = 1 if index else 0
        self._index = index
        target = 0.0 if index == 1 else 1.0
        if not animated:
            self._frame.stop()
            self._pos = self._target = target
            self._particles.clear()
            self._arrivals.clear()
            self.update()
            return
        self._start_anim(target)

    # ---------- 动画 ----------
    def _start_anim(self, target):
        g = self.GRID
        s = self.PIXEL
        half = g * s / 2.0
        old_cells = self.SUN if self._pos > 0.5 else self.MOON
        new_cells = self.SUN if target > 0.5 else self.MOON
        # 旧图标：每个像素向外飞散
        self._particles = []
        for (cx, cy) in old_cells:
            px = (cx + 0.5) * s - half
            py = (cy + 0.5) * s - half
            d = max(1.0, (px * px + py * py) ** 0.5)
            k = random.uniform(0.035, 0.085)
            self._particles.append((px, py, px / d * k + random.uniform(-0.02, 0.02),
                                    py / d * k + random.uniform(-0.02, 0.02),
                                    random.uniform(0.6, 1.0)))
        # 新图标：每个像素从外侧随机位置汇聚到目标
        self._arrivals = []
        for (cx, cy) in new_cells:
            tx = (cx + 0.5) * s - half
            ty = (cy + 0.5) * s - half
            ang = random.uniform(0, 6.283)
            rad = random.uniform(9, 24)
            self._arrivals.append((tx, ty, tx + math.cos(ang) * rad,
                                   ty + math.sin(ang) * rad,
                                   random.uniform(0, 140)))
        self._from = self._pos
        self._target = target
        self._t0 = time.monotonic()
        self._frame.start()

    @staticmethod
    def _ease_in_out(t):
        # smootherstep：两端一阶、二阶导都连续，起步和收尾更顺，不改变原有外观
        t = max(0.0, min(1.0, t))
        return t * t * t * (t * (t * 6.0 - 15.0) + 10.0)

    @staticmethod
    def _ease_out(t):
        return 1 - pow(1 - t, 3)

    def _tick(self):
        t = (time.monotonic() - self._t0) * 1000.0
        raw = min(1.0, t / self.SLIDE_MS)
        self._pos = self._from + (self._target - self._from) * self._ease_in_out(raw)
        done = t > max(self.SLIDE_MS, self.PARTICLE_MS, self.ARRIVE_MS + 140) + 40
        if done:
            self._frame.stop()
            self._pos = self._target
            self._particles.clear()
            self._arrivals.clear()
        self.update()

    # ---------- 绘制辅助 ----------
    @staticmethod
    def _lerp_color(a, b, t):
        t = max(0.0, min(1.0, t))
        return QColor(int(a.red() + (b.red() - a.red()) * t),
                      int(a.green() + (b.green() - a.green()) * t),
                      int(a.blue() + (b.blue() - a.blue()) * t))

    @staticmethod
    def _soft_shadow(p, rect, radius, dy, spread, alpha, steps=5):
        """多层同心圆角矩形叠加模拟柔影"""
        for i in range(steps, 0, -1):
            k = i / steps
            r = rect.adjusted(-spread * k, -spread * k + dy, spread * k, spread * k + dy)
            c = QColor(0, 0, 0, int(alpha * 255 * (1 - k) * 0.75 + alpha * 255 * 0.12))
            p.setPen(Qt.NoPen)
            p.setBrush(c)
            p.drawRoundedRect(r, radius + spread * k, radius + spread * k)

    # ---------- 绘制 ----------
    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        M, W, H = self.MARGIN, self.TRACK_W, self.TRACK_H
        # 配色在动画开始时直接切到目标主题（与参考视频一致）；滑块位置与光边归属随位置过渡
        day = self._target if self._frame.isActive() else self._pos
        night = 1.0 - day
        pos = self._pos
        track = QRectF(M, M, W, H)
        rr = H / 2.0

        # 轨道：昼夜均为胶囊；昼间外阴影微凸，夜间内阴影内凹
        self._soft_shadow(p, track, rr, 4, 8, 0.10 * day + 0.42 * night)
        p.setPen(Qt.NoPen)
        p.setBrush(self._lerp_color(self.C_TRACK_NIGHT, self.C_TRACK_DAY, day))
        p.drawRoundedRect(track, rr, rr)
        if night > 0.01:
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(QColor(0, 0, 0, int(150 * night)), 2))
            p.drawRoundedRect(track.adjusted(1, 1, -1, -1), rr, rr)
            p.setPen(QPen(QColor(255, 255, 255, int(16 * night)), 1))
            p.drawRoundedRect(track.adjusted(1.5, 1.5, -1.5, -1.5), rr, rr)
        if day > 0.01:
            p.setPen(QPen(QColor(255, 255, 255, int(120 * day)), 1))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(track.adjusted(1, 1, -1, -1), rr, rr)

        # 滑块几何
        kw = W * 0.50
        kh = H - 6
        kx = M + 3 + pos * (W - 6 - kw)
        ky = M + 3
        kr = kw * 0.28
        knob = QRectF(kx, ky, kw, kh)
        rim = self._lerp_color(self.C_RIM_NIGHT, self.C_RIM_DAY, day)
        glow = self._lerp_color(self.C_RIM_NIGHT_GLOW, self.C_RIM_DAY_GLOW, day)
        path_a, path_b = self._rim_paths(knob, kr)

        # 霓虹光晕（先铺在滑块之下，再在滑块之上描亮线）；归属随滑块位置交叉过渡
        for path, w in ((path_a, pos), (path_b, 1.0 - pos)):
            if w <= 0.01:
                continue
            for width, a in ((12.0, 0.07), (7.0, 0.16), (4.5, 0.30)):
                pen = QPen(QColor(glow.red(), glow.green(), glow.blue(), int(255 * a * w)))
                pen.setWidthF(width)
                pen.setCapStyle(Qt.RoundCap)
                p.setBrush(Qt.NoBrush)
                p.setPen(pen)
                p.strokePath(path, pen)

        # 滑块阴影 + 夜间底部紫光
        self._soft_shadow(p, knob, kr, 3, 5, 0.16 * day + 0.45 * night)
        if night > 0.01:
            vg = QRadialGradient(QPointF(kx + kw * 0.45, ky + kh), kw * 0.75)
            vg.setColorAt(0.0, QColor(128, 116, 255, int(120 * night)))
            vg.setColorAt(1.0, QColor(128, 116, 255, 0))
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(vg))
            p.drawRoundedRect(knob.adjusted(-8, -4, 8, 10), kr + 6, kr + 6)

        # 滑块主体 + 朝光边一侧的暖 / 冷渐变
        p.setPen(Qt.NoPen)
        p.setBrush(self._lerp_color(self.C_KNOB_NIGHT, self.C_KNOB_DAY, day))
        p.drawRoundedRect(knob, kr, kr)
        if day > 0.01:
            g = QRadialGradient(QPointF(kx + kw * 0.95, ky + kh * 0.1), kw * 1.15)
            g.setColorAt(0.0, QColor(255, 178, 70, int(150 * day)))
            g.setColorAt(0.55, QColor(255, 190, 100, int(60 * day)))
            g.setColorAt(1.0, QColor(255, 190, 100, 0))
            p.setBrush(QBrush(g))
            p.drawRoundedRect(knob, kr, kr)
        if night > 0.01:
            g = QRadialGradient(QPointF(kx + kw * 0.05, ky + kh * 0.95), kw * 1.1)
            g.setColorAt(0.0, QColor(150, 135, 255, int(70 * night)))
            g.setColorAt(1.0, QColor(150, 135, 255, 0))
            p.setBrush(QBrush(g))
            p.drawRoundedRect(knob, kr, kr)
        # 左上高光
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(255, 255, 255, int(150 * day + 22 * night)), 1))
        p.drawRoundedRect(knob.adjusted(0.8, 0.8, -0.8, -0.8), kr, kr)

        # 像素图标 / 粒子
        self._paint_icon(p, kx + kw / 2.0, ky + kh / 2.0, day)

        # 霓虹亮线
        for path, w in ((path_a, pos), (path_b, 1.0 - pos)):
            if w <= 0.01:
                continue
            pen = QPen(QColor(rim.red(), rim.green(), rim.blue(), int(255 * min(1.0, w * 1.4))))
            pen.setWidthF(2.2)
            pen.setCapStyle(Qt.RoundCap)
            p.setBrush(Qt.NoBrush)
            p.setPen(pen)
            p.strokePath(path, pen)
        p.end()

    def _rim_paths(self, knob, kr):
        """霓虹光边：A 贴上 / 右缘（昼），B 贴左 / 下缘（夜），均比滑块外扩 3px。
        Qt 角度约定：90° 在顶部、0° 在右侧，负向扫角在屏幕上呈顺时针"""
        o = knob.adjusted(-3, -3, 3, 3)
        r = kr + 3
        a = QPainterPath()
        a.moveTo(o.left() + r * 0.6, o.top())
        a.lineTo(o.right() - r, o.top())
        a.arcTo(QRectF(o.right() - 2 * r, o.top(), 2 * r, 2 * r), 90, -90)
        a.lineTo(o.right(), o.top() + o.height() * 0.74)
        b = QPainterPath()
        b.moveTo(o.right() - r * 0.6, o.bottom())
        b.lineTo(o.left() + r, o.bottom())
        b.arcTo(QRectF(o.left(), o.bottom() - 2 * r, 2 * r, 2 * r), -90, -90)
        b.lineTo(o.left(), o.top() + o.height() * 0.26)
        return a, b

    def _paint_icon(self, p, cx, cy, day):
        s = self.PIXEL
        half = self.GRID * s / 2.0
        col = self._lerp_color(self.C_ICON_NIGHT, self.C_ICON_DAY, day)
        animating = self._frame.isActive()
        if animating and self._t0 is not None:
            t = (time.monotonic() - self._t0) * 1000.0
            # 旧图标碎裂粒子
            old_col = self._lerp_color(self.C_ICON_NIGHT, self.C_ICON_DAY, self._from)
            for (px, py, vx, vy, life) in self._particles:
                age = t / (self.PARTICLE_MS * life)
                if age >= 1.0:
                    continue
                x = px + vx * t
                y = py + vy * t
                a = int(255 * (1 - age) ** 1.5)
                size = s * (1 - 0.45 * age)
                c = QColor(old_col.red(), old_col.green(), old_col.blue(), a)
                p.setBrush(c)
                p.setPen(Qt.NoPen)
                p.drawRect(QRectF(cx + x - size / 2, cy + y - size / 2, size, size))
            # 新图标像素汇聚
            new_col = self._lerp_color(self.C_ICON_NIGHT, self.C_ICON_DAY, self._target)
            for (tx, ty, sx, sy, delay) in self._arrivals:
                k = (t - delay) / self.ARRIVE_MS
                if k <= 0:
                    continue
                k = min(1.0, k)
                e = self._ease_out(k)
                x = sx + (tx - sx) * e
                y = sy + (ty - sy) * e
                c = QColor(new_col.red(), new_col.green(), new_col.blue(), int(255 * min(1.0, k * 2)))
                p.setBrush(c)
                p.setPen(Qt.NoPen)
                p.drawRect(QRectF(cx + x - s / 2 + 0.2, cy + y - s / 2 + 0.2, s - 0.4, s - 0.4))
            return
        cells = self.SUN if day > 0.5 else self.MOON
        p.setBrush(col)
        p.setPen(Qt.NoPen)
        for (gx, gy) in cells:
            x = (gx + 0.5) * s - half
            y = (gy + 0.5) * s - half
            p.drawRect(QRectF(cx + x - s / 2 + 0.2, cy + y - s / 2 + 0.2, s - 0.4, s - 0.4))

    # ---------- 交互 ----------
    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            return super().mousePressEvent(event)
        # 不区分点击轨道左侧还是右侧：在控件范围内任意位置单击都切换昼夜
        idx = 1 - self._index
        self.set_current(idx)
        self.changed.emit(idx)
        event.accept()


PixelThemeToggle.MOON = PixelThemeToggle._build_moon()


class ElidedLabel(QLabel):
    """按可用宽度自动省略的标签：放不下时截断并加「…」，悬停可看全文。"""

    def __init__(self, text="", parent=None):
        super().__init__(parent)
        self._full = ""
        self.setText(text)

    def setText(self, text):
        self._full = text or ""
        self.setToolTip(self._full)
        self._apply()

    def _apply(self):
        avail = max(0, self.width() - 2)
        super().setText(
            self.fontMetrics().elidedText(self._full, Qt.ElideRight, avail)
            if avail > 8 else "")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._apply()


class SettingsButton(QAbstractButton):
    """侧栏底部设置按钮：磨砂玻璃胶囊 + 渐隐轨道三滑杆。

    比原来的 30×30 方块更宽（62×32），线条不再挤在一起；
    中间滑块用主题蓝实心并带柔光，悬停时三个滑块轻微滑动、整体透出主题色呼吸。
    """

    W, H = 62, 32

    def __init__(self, tip="设置  (Ctrl+,)", parent=None):
        super().__init__(parent)
        self.setFixedSize(self.W, self.H)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(tip)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName("设置")
        self._hover = 0.0
        self._press = 0.0
        self._hover_anim = QPropertyAnimation(self, b"hoverProgress", self)
        self._hover_anim.setDuration(180)
        self._hover_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._press_anim = QPropertyAnimation(self, b"pressProgress", self)
        self._press_anim.setDuration(110)
        self._press_anim.setEasingCurve(QEasingCurve.OutCubic)

    # ---------------- 动画属性 ----------------
    def _get_hover(self):
        return self._hover

    def _set_hover(self, value):
        self._hover = max(0.0, min(1.0, float(value)))
        self.update()

    hoverProgress = Property(float, _get_hover, _set_hover)

    def _get_press(self):
        return self._press

    def _set_press(self, value):
        self._press = max(0.0, min(1.0, float(value)))
        self.update()

    pressProgress = Property(float, _get_press, _set_press)

    def _animate(self, prop, target, duration):
        anim = self._hover_anim if prop == b"hoverProgress" else self._press_anim
        anim.stop()
        anim.setStartValue(self._hover if prop == b"hoverProgress" else self._press)
        anim.setEndValue(target)
        anim.setDuration(duration)
        anim.start()

    # ---------------- 交互 ----------------
    def enterEvent(self, event):
        self._animate(b"hoverProgress", 1.0, 180)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._animate(b"hoverProgress", 0.0, 220)
        self._animate(b"pressProgress", 0.0, 120)
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._animate(b"pressProgress", 1.0, 90)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._animate(b"pressProgress", 0.0, 140)
        super().mouseReleaseEvent(event)

    def focusInEvent(self, event):
        self.update()
        super().focusInEvent(event)

    def focusOutEvent(self, event):
        self.update()
        super().focusOutEvent(event)

    def sizeHint(self):
        return QSize(self.W, self.H)

    # ---------------- 绘制 ----------------
    @staticmethod
    def _rounded_path(rect, radius):
        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)
        return path

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        light = bool(LIGHT_UI)
        w, h = self.width(), self.height()
        hover = self._hover
        press = self._press

        rect = QRectF(1.0, 1.0, w - 2.0, h - 2.0)
        if press > 0.01:
            rect.translate(0, press * 0.8)
        radius = rect.height() / 2.0

        # 柔和外影：多层低透明度叠加，浅色主题用蓝灰避免发脏的灰边
        shadow_c = QColor(52, 70, 98) if light else QColor(0, 0, 0)
        for off, alpha in ((5.0, 5), (3.6, 7), (2.4, 9), (1.2, 11)):
            a = int(alpha * (0.62 if light else 1.0) * (1 + hover * 0.5))
            shadow_c.setAlpha(a)
            p.setPen(Qt.NoPen)
            p.setBrush(shadow_c)
            p.drawRoundedRect(rect.adjusted(-0.3, -0.3 + off, 0.3, 0.3 + off),
                              radius + off * 0.2, radius + off * 0.2)

        # 悬停时的主题色呼吸
        if hover > 0.005:
            glow = QColor(ACCENT)
            glow.setAlpha(int(52 * hover))
            grad = QRadialGradient(QPointF(w / 2, h / 2 + 1), max(w, h) * 0.62)
            grad.setColorAt(0.0, glow)
            grad.setColorAt(1.0, QColor(glow.red(), glow.green(), glow.blue(), 0))
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(grad))
            p.drawRoundedRect(rect, radius, radius)

        # 玻璃底色
        top = QColor("#ffffff") if light else QColor("#2c333e")
        bottom = QColor("#e9eef5") if light else QColor("#161a21")
        if press > 0.01:
            top = top.darker(105)
            bottom = bottom.darker(105)
        g = QLinearGradient(0, rect.top(), 0, rect.bottom())
        g.setColorAt(0.0, top)
        g.setColorAt(0.55, bottom.lighter(104) if not light else bottom)
        g.setColorAt(1.0, bottom)
        p.setBrush(QBrush(g))
        border = QColor(255, 255, 255, 200) if light else QColor(255, 255, 255, 26)
        p.setPen(QPen(border, 1.0))
        p.drawRoundedRect(rect, radius, radius)

        # 顶部内高光
        p.save()
        p.setClipPath(self._rounded_path(rect, radius))
        sheen = QLinearGradient(0, rect.top(), 0, rect.top() + rect.height() * 0.6)
        sheen.setColorAt(0.0, QColor(255, 255, 255, 70 if light else 30))
        sheen.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.setBrush(QBrush(sheen))
        p.setPen(Qt.NoPen)
        p.drawRect(rect)
        p.restore()

        # ---------------- 渐隐轨道三滑杆 ----------------
        lane_c = QColor("#8a97aa") if light else QColor("#7f8b9d")
        knob_c = QColor("#3d4b60") if light else QColor("#dbe3ee")
        fill_c = QColor("#ffffff") if light else QColor("#1b2029")
        accent = QColor(ACCENT)
        if not light:
            accent = accent.lighter(112)

        cx = w / 2.0
        cy = h / 2.0 + (0.4 if press > 0.01 else 0)
        half = 15.0
        # (dy, 滑块基础 x, 悬停漂移量)
        lanes = ((-6.4, -5.0, 1.5), (0.0, 4.6, -1.8), (6.4, -1.6, 1.2))
        for i, (dy, kx, drift) in enumerate(lanes):
            y = cy + dy
            x = cx + kx + drift * hover
            # 轨道两端渐隐：左段从淡到实，右段从实到淡
            for (x0, x1, fade_head) in ((cx - half, x - 3.6, True),
                                        (x + 3.6, cx + half, False)):
                if x1 - x0 < 0.8:
                    continue
                grad = QLinearGradient(x0, y, x1, y)
                strong = QColor(lane_c)
                strong.setAlpha(235)
                weak = QColor(lane_c)
                weak.setAlpha(90)
                grad.setColorAt(0.0, weak if fade_head else strong)
                grad.setColorAt(1.0, strong if fade_head else weak)
                p.setPen(QPen(QBrush(grad), 1.6, Qt.SolidLine, Qt.RoundCap))
                p.drawLine(QPointF(x0, y), QPointF(x1, y))

            if i == 1:
                halo = QColor(accent)
                halo.setAlpha(70)
                p.setPen(Qt.NoPen)
                p.setBrush(halo)
                p.drawEllipse(QPointF(x, y), 4.8, 4.8)
                p.setBrush(accent)
                p.drawEllipse(QPointF(x, y), 2.6, 2.6)
                p.setBrush(QColor(255, 255, 255, 90))
                p.drawEllipse(QPointF(x - 0.73, y - 0.83), 0.88, 0.88)
            else:
                p.setBrush(fill_c)
                p.setPen(QPen(knob_c, 1.35))
                p.drawEllipse(QPointF(x, y), 2.6, 2.6)

        if self.hasFocus():
            focus = QColor(ACCENT)
            focus.setAlpha(135)
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(focus, 1.3))
            p.drawRoundedRect(rect.adjusted(0.6, 0.6, -0.6, -0.6), radius, radius)
        p.end()


class MinuteSpin(QSpinBox):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setButtonSymbols(QAbstractSpinBox.NoButtons)

    def _fix_edit(self):
        le = self.lineEdit()
        if le is None:
            return
        r = self.contentsRect()
        target = QRect(r.left() + 4, r.top(), r.width() - 8, r.height())
        if le.geometry() != target:
            le.setGeometry(target)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fix_edit()

    def showEvent(self, event):
        super().showEvent(event)
        self._fix_edit()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.StyleChange:
            self._fix_edit()


# ============================================================
# 设置面板
# ============================================================
class ToggleSwitch(QAbstractButton):
    """iOS 风格开关：44×24，圆角胶囊 + 滑动圆点"""

    def __init__(self, checked: bool = False, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setFixedSize(44, 24)
        self.setCursor(Qt.PointingHandCursor)
        self._offset = 1.0 if checked else 0.0
        self._anim = QPropertyAnimation(self, b"offset", self)
        self._anim.setDuration(150)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self.setChecked(checked)
        self.toggled.connect(self._slide)

    def _get_offset(self):
        return self._offset

    def _set_offset(self, v):
        self._offset = float(v)
        self.update()

    offset = Property(float, _get_offset, _set_offset)

    def _slide(self, checked):
        self._anim.stop()
        self._anim.setStartValue(self._offset)
        self._anim.setEndValue(1.0 if checked else 0.0)
        self._anim.start()

    def sizeHint(self):
        return QSize(44, 24)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        on = self.isChecked()
        track = QRectF(1, 1, self.width() - 2, self.height() - 2)
        p.setPen(Qt.NoPen)
        p.setBrush(ACCENT if on else QColor("#2a3140"))
        p.drawRoundedRect(track, track.height() / 2, track.height() / 2)
        d = self.height() - 8
        x = 4 + self._offset * (self.width() - d - 8)
        p.setBrush(QColor("#ffffff") if on else QColor("#8b94a4"))
        p.drawEllipse(QRectF(x, 4, d, d))


class HelpBubble(QFrame):
    """设置页问号的说明气泡：圆角矩形、无箭头，跟随问号所在半区向内展开"""

    def __init__(self, text, light=False, parent=None):
        super().__init__(parent, Qt.ToolTip | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        self.setObjectName("helpBubble")
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        bg = "#ffffff" if light else "#1e222b"
        border = "#e2e7ee" if light else "#333b49"
        fg = "#1c2230" if light else "#e6eaf2"
        self._bg = QColor(bg)
        self._border = QColor(border)
        self.setStyleSheet(
            f"QLabel#helpBubbleText {{ color: {fg}; font-size: 12px;"
            f" background: transparent; border: none; }}"
        )
        v = QVBoxLayout(self)
        v.setContentsMargins(14, 11, 14, 11)
        v.setSpacing(0)
        label = QLabel(text)
        label.setObjectName("helpBubbleText")
        label.setWordWrap(True)
        label.setFixedWidth(280)
        label.setMinimumHeight(label.heightForWidth(280))
        v.addWidget(label)
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(22)
        shadow.setOffset(0, 6)
        shadow.setColor(QColor(8, 12, 20, 70 if light else 130))
        self.setGraphicsEffect(shadow)
        self.adjustSize()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setBrush(self._bg)
        p.setPen(QPen(self._border, 1))
        p.drawRoundedRect(rect, 10, 10)
        p.end()


class HelpBadge(QToolButton):
    """行内问号：悬停时在“靠近卡片中心”的一侧弹出说明气泡"""

    def __init__(self, text, light=False, parent=None):
        super().__init__(parent)
        self._text = text
        self._light = light
        self._bubble = None
        self.setObjectName("helpBadge")
        self.setText("?")
        self.setFixedSize(18, 18)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)

    def _ensure_bubble(self):
        if self._bubble is None:
            self._bubble = HelpBubble(self._text, self._light, self.window())
        return self._bubble

    def _anchor_center(self):
        card = self.parentWidget()
        while card is not None and card.objectName() != "settingsCard":
            card = card.parentWidget()
        if card is not None:
            return card.mapToGlobal(card.rect().center())
        win = self.window()
        return win.mapToGlobal(win.rect().center())

    def show_bubble(self):
        if not self.isVisible() or not self._text:
            return
        bubble = self._ensure_bubble()
        bubble.adjustSize()
        icon = QRect(self.mapToGlobal(QPoint(0, 0)), self.size())
        anchor = self._anchor_center()
        gap = 8
        # 问号在方块左半区 → 气泡放右侧；在右半区 → 放左侧
        if icon.center().x() <= anchor.x():
            x = icon.right() + gap
        else:
            x = icon.left() - bubble.width() - gap
        y = icon.top() - 2
        screen = self.screen() or QApplication.primaryScreen()
        if screen is not None:
            geo = screen.availableGeometry()
            x = max(geo.left() + 8, min(x, geo.right() - bubble.width() - 8))
            y = max(geo.top() + 8, min(y, geo.bottom() - bubble.height() - 8))
        bubble.move(x, y)
        bubble.show()
        bubble.raise_()

    def hide_bubble(self):
        if self._bubble is not None:
            self._bubble.hide()

    def enterEvent(self, event):
        self.show_bubble()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.hide_bubble()
        super().leaveEvent(event)

    def hideEvent(self, event):
        self.hide_bubble()
        super().hideEvent(event)


class SettingsDialog(QDialog):
    """右下角齿轮打开的统一设置面板"""

    def __init__(self, main):
        super().__init__(main)
        self.main = main
        self.engine = main.engine

        self.setObjectName("settingsDialog")
        self.setWindowTitle(f"设置 · 朝暮 Paperly  ·  v{APP_VERSION}")
        self.setModal(False)
        self.setWindowModality(Qt.NonModal)
        self.resize(780, 520)
        self.setMinimumSize(680, 480)
        screen = QApplication.primaryScreen()
        if screen is not None:
            geo = screen.availableGeometry()
            scale = max(1.0, float(screen.devicePixelRatio() or 1.0))
            self.resize(
                min(780, max(680, int(geo.width() / scale) - 60)),
                min(520, max(480, int(geo.height() / scale) - 80)),
            )
        self.setStyleSheet(main._style())

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # 左侧功能区导航
        side = QWidget()
        side.setObjectName("settingsSide")
        side.setFixedWidth(172)
        sv = QVBoxLayout(side)
        sv.setContentsMargins(12, 16, 12, 14)
        sv.setSpacing(4)
        nav_cap = QLabel("设置")
        nav_cap.setObjectName("settingsSideTitle")
        sv.addWidget(nav_cap)
        sv.addSpacing(6)

        self.stack = QStackedWidget()
        self.stack.currentChanged.connect(lambda _i: self._hide_help_bubbles())
        nav_items = [
            ("启动与托盘", "settings"),
            ("壁纸资源库", "folder"),
            ("轮换与播放", "refresh"),
            ("窗口与外观", "image"),
            ("下载与来源", "globe"),
            ("命名与整理", "tag"),
            ("存储与维护", "layers"),
            ("关于与授权", "info"),
        ]
        for idx, (label, icon_name) in enumerate(nav_items):
            btn = QPushButton(label)
            btn.setObjectName("settingsNav")
            btn.setCheckable(True)
            btn.setAutoExclusive(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setFixedHeight(38)
            btn.setIcon(self._settings_nav_icon(icon_name))
            btn.setIconSize(QSize(15, 15))
            btn.clicked.connect(
                lambda checked=False, i=idx: self.stack.setCurrentIndex(i))
            sv.addWidget(btn)
            if idx == 0:
                btn.setChecked(True)
        sv.addStretch(1)
        ver = QLabel(f"v{APP_VERSION}")
        ver.setObjectName("settingsSideFoot")
        sv.addWidget(ver)

        right = QWidget()
        right.setObjectName("settingsRight")
        rv = QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        rv.setSpacing(0)
        rv.addWidget(self.stack, 1)
        root.addWidget(side)
        root.addWidget(right, 1)

        # ---------- 常规 ----------
        self.sw_autostart = ToggleSwitch(WallpaperEngine.is_auto_start_enabled())
        self.sw_autostart.toggled.connect(self._on_autostart)
        self.sw_tray = ToggleSwitch(self.engine.minimize_to_tray)
        self.sw_tray.toggled.connect(lambda v: self._set('minimize_to_tray', v))

        self.stack.addWidget(self._page("启动与托盘", [
            self._section(None, [
                self._row("开机自动启动", None, self.sw_autostart),
                self._row("关闭窗口时最小化到托盘", None, self.sw_tray,
                          "点击窗口右上角关闭时只收起到托盘，程序与动态壁纸继续运行；"
                          "要彻底退出请用托盘菜单的「退出」。"),
            ]),
        ]))

        # ---------- 壁纸文件夹 ----------
        self.folder_list = QListWidget()
        self.folder_list.setObjectName("folderList")
        self.folder_list.setFixedHeight(176)
        self.folder_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.folder_list.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.folder_list.itemSelectionChanged.connect(self._update_folder_actions)

        self.btn_add_folder = QPushButton("添加文件夹…")
        self.btn_add_folder.setObjectName("setGhost")
        self.btn_add_folder.setCursor(Qt.PointingHandCursor)
        self.btn_add_folder.clicked.connect(self._add_folder)
        self.btn_del_folder = QPushButton("移除")
        self.btn_del_folder.setObjectName("setGhost")
        self.btn_del_folder.setCursor(Qt.PointingHandCursor)
        self.btn_del_folder.clicked.connect(self._remove_folder)

        folder_wrap = QWidget()
        fv = QVBoxLayout(folder_wrap)
        fv.setContentsMargins(16, 10, 16, 14)
        fv.setSpacing(8)

        fh = QHBoxLayout()
        fh.setSpacing(8)
        fh.addStretch(1)
        fh.addWidget(self._help_icon(
            "朝暮只读取这些文件夹，不会复制或移动原文件；子文件夹也会一起扫描。"
            "移除文件夹只是取消扫描，不会删除原文件。新增文件后点主界面刷新或按 F5 才会出现。"),
            0, Qt.AlignVCenter)
        fh.addWidget(self.btn_add_folder, 0, Qt.AlignVCenter)
        fh.addWidget(self.btn_del_folder, 0, Qt.AlignVCenter)
        fv.addLayout(fh)
        fv.addWidget(self.folder_list)

        self.lbl_folder_count = QLabel("")
        self.lbl_folder_count.setObjectName("rowDesc")
        fv.addWidget(self.lbl_folder_count)
        self.stack.addWidget(self._page("壁纸资源库", [
            self._section(None, [folder_wrap]),
        ]))
        self._refresh_folders()

        # ---------- 壁纸 ----------
        self.sw_rotate = ToggleSwitch(main.rotate_timer.isActive())
        self.sw_rotate.toggled.connect(self._on_rotate)
        self.sw_shuffle = ToggleSwitch(self.engine.shuffle)
        self.sw_shuffle.toggled.connect(self._on_shuffle)
        self.sw_autoplay = ToggleSwitch(self.engine.video_autoplay)
        self.sw_autoplay.toggled.connect(lambda v: self._set('video_autoplay', v))
        self.sw_pause_fs = ToggleSwitch(self.engine.pause_video_fullscreen)
        self.sw_pause_fs.toggled.connect(self._on_pause_fs)
        self.sw_restore = ToggleSwitch(self.engine.restore_video_on_start)
        self.sw_restore.toggled.connect(lambda v: self._set('restore_video_on_start', v))

        self.cmb_sort = QComboBox()
        self.cmb_sort.addItem("名称 A → Z", "name")
        self.cmb_sort.addItem("修改时间（新 → 旧）", "mtime")
        self.cmb_sort.setCurrentIndex(0 if self.engine.sort_mode != 'mtime' else 1)
        self.cmb_sort.currentIndexChanged.connect(self._on_sort)

        self.spin_interval = MinuteSpin()
        self.spin_interval.setObjectName("spin")
        self.spin_interval.setRange(1, 1440)
        self.spin_interval.setValue(self.engine.interval_minutes)
        self.spin_interval.setSuffix(" 分钟")
        self.spin_interval.setAlignment(Qt.AlignCenter)
        self.spin_interval.setFixedWidth(92)
        self.spin_interval.setToolTip("自动轮换的间隔时间，可直接输入")
        self.spin_interval.valueChanged.connect(self._on_interval_changed)
        interval_box = self._build_interval_stepper()

        self.stack.addWidget(self._page("轮换与播放", [
            self._section(None, [
                self._row("启动后自动开始轮换", None, self.sw_rotate),
                self._row("轮换间隔", None, interval_box),
                self._row("随机顺序轮换", None, self.sw_shuffle),
                self._row("应用动态壁纸后自动播放", None, self.sw_autoplay,
                          "关闭后，应用视频壁纸只显示首帧，可在预览中手动点播放。"),
                self._row("全屏应用时自动暂停", None, self.sw_pause_fs,
                          "检测到全屏游戏或视频时暂停动态壁纸，退出全屏后恢复，可省电和 GPU。"),
                self._row("启动时恢复上次动态壁纸", None, self.sw_restore),
                self._row("壁纸列表排序", None, self.cmb_sort),
            ]),
        ]))

        # ---------- 窗口背景 ----------
        self.sld_dim = QSlider(Qt.Horizontal)
        self.sld_dim.setRange(0, 90)
        self.sld_dim.setValue(self.engine.bg_dim)
        self.sld_dim.setFixedWidth(150)
        self.sld_dim.setCursor(Qt.PointingHandCursor)
        self.lbl_dim = self._value_label(f"{self.engine.bg_dim}%")
        self.lbl_dim.setFixedWidth(42)
        self.sld_dim.valueChanged.connect(self._on_bg_dim)
        dim_box = QWidget()
        dh = QHBoxLayout(dim_box)
        dh.setContentsMargins(0, 0, 0, 0)
        dh.setSpacing(10)
        dh.addWidget(self.sld_dim)
        dh.addWidget(self.lbl_dim)
        self.sld_blur = QSlider(Qt.Horizontal)
        self.sld_blur.setRange(0, 100)
        self.sld_blur.setValue(self.engine.bg_blur)
        self.sld_blur.setFixedWidth(150)
        self.sld_blur.setCursor(Qt.PointingHandCursor)
        self.lbl_blur = self._value_label(f"{self.engine.bg_blur}%")
        self.lbl_blur.setFixedWidth(42)
        self.sld_blur.valueChanged.connect(self._on_bg_blur)
        blur_box = QWidget()
        bh = QHBoxLayout(blur_box)
        bh.setContentsMargins(0, 0, 0, 0)
        bh.setSpacing(10)
        bh.addWidget(self.sld_blur)
        bh.addWidget(self.lbl_blur)
        self.sw_accent = ToggleSwitch(self.engine.accent_follow)
        self.sw_accent.toggled.connect(self._on_accent_follow)
        btn_bg_reset = QPushButton("恢复默认背景")
        btn_bg_reset.setObjectName("setGhost")
        btn_bg_reset.setCursor(Qt.PointingHandCursor)
        btn_bg_reset.clicked.connect(self._reset_bg)
        self.stack.addWidget(self._page("窗口与外观", [
            self._section(None, [
                self._row("背景模糊", None, blur_box),
                self._row("背景压暗 / 提亮", None, dim_box),
                self._row("主题色跟随壁纸", None, self.sw_accent),
                self._row("恢复默认背景", None, btn_bg_reset),
            ], info="单击任意图片壁纸即可铺满程序窗口作为背景，并自动记住；"
                    "双击可全窗口查看大图。视频壁纸暂不支持作为窗口背景。"),
        ]))

        # ---------- 下载 ----------
        self.lbl_dir = QLabel()
        self.lbl_dir.setObjectName("setPath")
        self.lbl_dir.setToolTip("")
        dir_wrap = QWidget()
        dv = QVBoxLayout(dir_wrap)
        dv.setContentsMargins(16, 10, 16, 14)
        dv.setSpacing(8)
        top = QHBoxLayout()
        top.setSpacing(8)
        t2 = QLabel("保存位置")
        t2.setObjectName("rowTitle")
        top.addWidget(t2, 1)
        top.addWidget(self._help_icon(
            "在线壁纸保存到这里；留空则使用第一个壁纸文件夹，新目录会自动加入壁纸库。"
            "下载完成后会自动打上「在线下载」标签，可在左侧「下载壁纸」集中查看。"),
            0, Qt.AlignVCenter)
        btn_pick = QPushButton("选择目录…")
        btn_pick.setObjectName("setGhost")
        btn_pick.setCursor(Qt.PointingHandCursor)
        btn_pick.clicked.connect(self._pick_dir)
        top.addWidget(btn_pick, 0, Qt.AlignVCenter)
        dv.addLayout(top)
        dv.addWidget(self.lbl_dir)
        btns = QHBoxLayout()
        btns.setSpacing(8)
        btn_open = QPushButton("打开目录")
        btn_open.setObjectName("setGhost")
        btn_open.setCursor(Qt.PointingHandCursor)
        btn_open.clicked.connect(self._open_dir)
        btn_reset = QPushButton("恢复默认")
        btn_reset.setObjectName("setGhost")
        btn_reset.setCursor(Qt.PointingHandCursor)
        btn_reset.clicked.connect(self._reset_dir)
        btns.addWidget(btn_open)
        btns.addWidget(btn_reset)
        btns.addStretch(1)
        dv.addLayout(btns)
        dir_card = self._section("下载目录", [dir_wrap])
        self._update_dir_label()

        # ---------- 在线来源 ----------
        self.edit_pixabay = QLineEdit(self.engine.pixabay_api_key)
        self.edit_pixabay.setObjectName("pixabayKey")
        self.edit_pixabay.setPlaceholderText("粘贴 Pixabay API Key")
        # 与命名 API Key 一致：密文显示，避免 Key 被人直接看到
        self.edit_pixabay.setEchoMode(QLineEdit.Password)
        self.edit_pixabay.setClearButtonEnabled(True)
        self.edit_pixabay.setFixedWidth(230)
        self.edit_pixabay.returnPressed.connect(self._save_pixabay_key)
        self.edit_pixabay.editingFinished.connect(self._save_pixabay_key)
        btn_save_key = QPushButton("保存")
        btn_save_key.setObjectName("setGhost")
        btn_save_key.setCursor(Qt.PointingHandCursor)
        btn_save_key.clicked.connect(self._save_pixabay_key)
        self.lbl_pixabay_state = QLabel("")
        self.lbl_pixabay_state.setObjectName("rowDesc")
        key_row = QWidget()
        kh = QHBoxLayout(key_row)
        kh.setContentsMargins(16, 12, 16, 12)
        kh.setSpacing(14)
        kv = QVBoxLayout()
        kv.setSpacing(2)
        key_title = QLabel("Pixabay API Key")
        key_title.setObjectName("rowTitle")
        kv.addWidget(key_title)
        kv.addWidget(self.lbl_pixabay_state)
        kh.addLayout(kv, 1)
        key_ctrl = QHBoxLayout()
        key_ctrl.setSpacing(8)
        key_ctrl.addWidget(self._help_icon(
            "Pixabay 官方接口需要免费 Key，只保存在本机配置；不填则 Pixabay 来源显示未配置。"
            "Wallhaven 不需要 Key。"), 0, Qt.AlignVCenter)
        key_ctrl.addWidget(self.edit_pixabay, 0, Qt.AlignVCenter)
        key_ctrl.addWidget(btn_save_key, 0, Qt.AlignVCenter)
        kh.addLayout(key_ctrl)
        self._update_pixabay_state()
        online_card = self._section("在线来源", [key_row])

        # ---------- 自定义 API 源 ----------
        self.custom_source_list = QListWidget()
        self.custom_source_list.setObjectName("customSourceList")
        self.custom_source_list.setFixedHeight(116)
        self.custom_source_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.custom_source_list.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.custom_source_list.itemSelectionChanged.connect(
            self._update_custom_source_buttons)
        self.custom_source_list.itemDoubleClicked.connect(
            lambda _item: self._edit_custom_source())

        self.btn_add_source = QPushButton("添加源…")
        self.btn_add_source.setObjectName("setPrimary")
        self.btn_add_source.setCursor(Qt.PointingHandCursor)
        self.btn_add_source.clicked.connect(self._add_custom_source)
        self.btn_edit_source = QPushButton("编辑…")
        self.btn_edit_source.setObjectName("setGhost")
        self.btn_edit_source.setCursor(Qt.PointingHandCursor)
        self.btn_edit_source.clicked.connect(self._edit_custom_source)
        self.btn_del_source = QPushButton("删除")
        self.btn_del_source.setObjectName("setGhost")
        self.btn_del_source.setCursor(Qt.PointingHandCursor)
        self.btn_del_source.clicked.connect(self._delete_custom_source)

        source_wrap = QWidget()
        sv = QVBoxLayout(source_wrap)
        sv.setContentsMargins(16, 10, 16, 14)
        sv.setSpacing(8)
        source_head = QHBoxLayout()
        source_head.setSpacing(8)
        source_hint = QLabel(
            "有 JSON 接口选 API；不用登录的网页选 HTML；要登录或图片要等 "
            "JavaScript 选登录网页。点「添加源…」按提示走，网页可自动识别选择器。")
        source_hint.setObjectName("rowDesc")
        source_hint.setWordWrap(True)
        source_head.addWidget(source_hint, 1)
        source_head.addWidget(self._help_icon(
            "添加时按编号步骤填：1 选来源类型，2 填列表地址，"
            "3 点「自动识别」或「测试连接」看预览，4 保存。"
            "登录网页可在弹窗里登录后读取当前页面，登录状态保存在本机。"),
            0, Qt.AlignVCenter)
        source_head.addWidget(self.btn_add_source, 0, Qt.AlignVCenter)
        sv.addLayout(source_head)
        sv.addWidget(self.custom_source_list)
        source_actions = QHBoxLayout()
        source_actions.setSpacing(8)
        source_actions.addWidget(self.btn_edit_source)
        source_actions.addWidget(self.btn_del_source)
        source_actions.addStretch(1)
        sv.addLayout(source_actions)
        custom_card = self._section("自定义壁纸源", [source_wrap])
        self.stack.addWidget(self._page(
            "下载与来源", [dir_card, custom_card, online_card]))
        self._refresh_custom_source_list()

        # ---------- 存储 ----------
        self.lbl_cache = QLabel("计算中…")
        self.lbl_cache.setObjectName("rowValue")
        cache_wrap = QWidget()
        cv = QHBoxLayout(cache_wrap)
        cv.setContentsMargins(16, 12, 16, 12)
        cv.setSpacing(12)
        cv2 = QVBoxLayout()
        cv2.setSpacing(2)
        ct = QLabel("缓存占用")
        ct.setObjectName("rowTitle")
        cv2.addWidget(ct)
        cv.addLayout(cv2, 1)
        cv.addWidget(self.lbl_cache, 0, Qt.AlignVCenter)
        cv.addWidget(self._help_icon(
            "缓存包含视频预览帧和在线壁纸缩略图；清理后需要时会自动重新生成。"),
            0, Qt.AlignVCenter)
        btn_clean = QPushButton("清理")
        btn_clean.setObjectName("setGhost")
        btn_clean.setCursor(Qt.PointingHandCursor)
        btn_clean.clicked.connect(self._clean_cache)
        cv.addWidget(btn_clean, 0, Qt.AlignVCenter)
        # ---------- 命名与整理 ----------
        self.sw_naming_auto = ToggleSwitch(self.engine.naming_auto)
        self.sw_naming_auto.toggled.connect(
            lambda v: self._set('naming_auto', v))

        self.combo_naming_style = QComboBox()
        self.combo_naming_style.setObjectName("setCombo")
        self.combo_naming_style.addItem("诗意", "poetic")
        self.combo_naming_style.addItem("极简", "minimal")
        self.combo_naming_style.addItem("纪实", "documentary")
        idx = self.combo_naming_style.findData(self.engine.naming_style)
        self.combo_naming_style.setCurrentIndex(max(0, idx))
        self.combo_naming_style.currentIndexChanged.connect(
            lambda _i: self._save_naming_settings())

        self.spin_naming_chars = QSpinBox()
        self.spin_naming_chars.setRange(4, 16)
        self.spin_naming_chars.setValue(self.engine.naming_max_chars)
        self.spin_naming_chars.setSuffix(" 字")
        self.spin_naming_chars.setFixedWidth(92)
        self.spin_naming_chars.valueChanged.connect(
            lambda _v: self._save_naming_settings())

        style_ctrl = QWidget()
        sh = QHBoxLayout(style_ctrl)
        sh.setContentsMargins(0, 0, 0, 0)
        sh.setSpacing(8)
        sh.addWidget(self.combo_naming_style)
        sh.addWidget(QLabel("最多"))
        sh.addWidget(self.spin_naming_chars)
        sh.addStretch(1)

        self.edit_naming_prefix = QLineEdit(self.engine.naming_prefix)
        self.edit_naming_prefix.setObjectName("namingInput")
        self.edit_naming_prefix.setPlaceholderText("可留空，例如「朝暮·」")
        self.edit_naming_prefix.setClearButtonEnabled(True)
        self.edit_naming_prefix.setFixedWidth(200)
        self.edit_naming_prefix.editingFinished.connect(self._save_naming_settings)
        prefix_ctrl = QWidget()
        ph = QHBoxLayout(prefix_ctrl)
        ph.setContentsMargins(0, 0, 0, 0)
        ph.addWidget(self.edit_naming_prefix)
        ph.addStretch(1)

        btn_batch = QPushButton("批量命名现有壁纸…")
        btn_batch.setObjectName("setPrimary")
        btn_batch.setCursor(Qt.PointingHandCursor)
        btn_batch.clicked.connect(self._open_batch_naming)
        batch_ctrl = QWidget()
        bh = QHBoxLayout(batch_ctrl)
        bh.setContentsMargins(0, 0, 0, 0)
        bh.addWidget(btn_batch)
        bh.addStretch(1)

        # ---------- 命名 API ----------
        self.combo_naming_provider = QComboBox()
        self.combo_naming_provider.setObjectName("setCombo")
        self.combo_naming_provider.addItem("智谱 GLM-4V-Flash", "zhipu")
        self.combo_naming_provider.addItem("OpenRouter", "openrouter")
        self.combo_naming_provider.addItem("Gemini（OpenAI 兼容）", "gemini")
        self.combo_naming_provider.addItem("自定义", "custom")
        provider_idx = self.combo_naming_provider.findData(
            self.engine.naming_provider)
        self.combo_naming_provider.setCurrentIndex(max(0, provider_idx))
        self.combo_naming_provider.currentIndexChanged.connect(
            self._on_naming_provider_changed)

        self.edit_naming_base = QLineEdit(self.engine.naming_api_base)
        self.edit_naming_base.setObjectName("namingInput")
        self.edit_naming_base.setPlaceholderText(
            "例如 https://open.bigmodel.cn/api/paas/v4")
        self.edit_naming_base.editingFinished.connect(self._save_naming_settings)

        self.edit_naming_model = QLineEdit(self.engine.naming_api_model)
        self.edit_naming_model.setObjectName("namingInput")
        self.edit_naming_model.setPlaceholderText("例如 glm-4v-flash")
        self.edit_naming_model.editingFinished.connect(self._save_naming_settings)

        self.edit_naming_key = QLineEdit(self.engine.naming_api_key)
        self.edit_naming_key.setObjectName("namingInput")
        self.edit_naming_key.setEchoMode(QLineEdit.Password)
        self.edit_naming_key.setPlaceholderText("粘贴 API Key，只保存在本机")
        self.edit_naming_key.setClearButtonEnabled(True)
        self.edit_naming_key.editingFinished.connect(self._save_naming_settings)

        self.lbl_naming_state = QLabel("")
        self.lbl_naming_state.setObjectName("setSub")

        btn_test = QPushButton("测试接口")
        btn_test.setObjectName("setGhost")
        btn_test.setCursor(Qt.PointingHandCursor)
        btn_test.clicked.connect(self._test_naming_api)
        btn_save_naming = QPushButton("保存")
        btn_save_naming.setObjectName("setGhost")
        btn_save_naming.setCursor(Qt.PointingHandCursor)
        btn_save_naming.clicked.connect(self._save_naming_settings)

        api_buttons = QWidget()
        ab = QHBoxLayout(api_buttons)
        ab.setContentsMargins(0, 0, 0, 0)
        ab.setSpacing(8)
        ab.addWidget(btn_test)
        ab.addWidget(btn_save_naming)
        ab.addWidget(self.lbl_naming_state, 1)

        self.stack.addWidget(self._page("命名与整理", [
            self._section("命名方式", [
                self._row("新入库自动命名",
                          "下载完成或扫描到新文件时，自动生成显示名；只改显示名，不动文件。",
                          self.sw_naming_auto),
                self._row("命名风格", "控制标题偏诗意、极简或纪实。", style_ctrl),
                self._row("命名前缀", "生成名称前统一加上的前缀，默认留空；不计入字数限制。",
                          prefix_ctrl),
                self._row("批量整理", "先预览、可编辑，确认后再应用；支持撤销一次。",
                          batch_ctrl),
            ], info="默认只写入朝暮的显示名。原文件、文件夹和在线来源标题都不会改变。"),
            self._section("视觉 API", [
                self._row("服务商", "免费额度以各平台控制台为准。", self.combo_naming_provider),
                self._row("接口地址", "OpenAI 兼容的 /chat/completions 地址。",
                          self.edit_naming_base),
                self._row("模型名", "例如 glm-4v-flash、gemini-2.0-flash。",
                          self.edit_naming_model),
                self._row("API Key", "只保存在本机配置，不会写入日志。",
                          self.edit_naming_key),
                self._row("连接", "保存后可用一张壁纸测试接口是否可用。",
                          api_buttons),
            ], info="只上传压缩到 768px 的缩略图；调用失败会自动回退到原标题或原文件名。"),
        ]))
        self._naming_test = None
        self._update_naming_state()

        self.stack.addWidget(self._page("存储与维护", [
            self._section(None, [cache_wrap]),
        ]))
        QTimer.singleShot(0, self._update_cache_label)

        # ---------- 关于 ----------
        cfg_wrap = QWidget()
        gv = QVBoxLayout(cfg_wrap)
        gv.setContentsMargins(16, 10, 16, 12)
        gv.setSpacing(6)
        gt = QLabel("配置文件")
        gt.setObjectName("rowTitle")
        gv.addWidget(gt)
        self.lbl_cfg = QLabel(self.engine.config_path)
        self.lbl_cfg.setObjectName("setPath")
        self.lbl_cfg.setToolTip(self.engine.config_path)
        gv.addWidget(self.lbl_cfg)
        gb = QHBoxLayout()
        gb.setSpacing(8)
        btn_cfg = QPushButton("打开配置目录")
        btn_cfg.setObjectName("setGhost")
        btn_cfg.setCursor(Qt.PointingHandCursor)
        btn_cfg.clicked.connect(self._open_cfg_dir)
        gb.addWidget(btn_cfg)
        gb.addStretch(1)
        gv.addLayout(gb)
        self.stack.addWidget(self._page("关于与授权", [
            self._section(None, [
                self._row("朝暮 Paperly", None, self._value_label(f"v{APP_VERSION}")),
                cfg_wrap,
                self._row("壁纸版权", None, None,
                          "在线壁纸来自 360、必应（官方接口 + 本地历史累积）、deepin/UOS、"
                          "Wallhaven 与 Pixabay，版权归原作者所有；Deepin 遵循 CC-BY-4.0，"
                          "Pixabay / Wallhaven 内容请遵循各自授权。"),
            ]),
        ]))

        # 底部
        foot_line = QFrame()
        foot_line.setObjectName("settingsFootDivider")
        foot_line.setFixedHeight(1)
        rv.addWidget(foot_line)
        foot = QWidget()
        fl = QHBoxLayout(foot)
        fl.setContentsMargins(22, 10, 20, 10)
        hint = QLabel("更改即时生效并自动保存")
        hint.setObjectName("setSub")
        fl.addWidget(hint, 1)
        btn_done = QPushButton("完成")
        btn_done.setObjectName("setPrimary")
        btn_done.setCursor(Qt.PointingHandCursor)
        btn_done.clicked.connect(self.accept)
        fl.addWidget(btn_done)
        rv.addWidget(foot)
        QTimer.singleShot(0, self.spin_interval._fix_edit)

    # ---------- 组件工厂 ----------
    def _page(self, title, cards):
        """右侧单页：标题 + 卡片，独立滚动"""
        page = QWidget()
        page.setObjectName("settingsPage")
        pv = QVBoxLayout(page)
        pv.setContentsMargins(22, 14, 22, 16)
        pv.setSpacing(11)
        cap = QLabel(title)
        cap.setObjectName("settingsPageTitle")
        pv.addWidget(cap)
        for card in cards:
            pv.addWidget(card)
        pv.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidget(page)
        scroll.verticalScrollBar().valueChanged.connect(
            lambda _v: self._hide_help_bubbles())
        return scroll

    def _settings_nav_icon(self, name):
        light = bool(getattr(self.main, "light", False))
        normal = "#5f6878" if light else "#aeb8c7"
        active = acc_text()
        icon = QIcon()
        for color, state in ((normal, QIcon.Off), (active, QIcon.On)):
            for dpr in (1.0, 2.0):
                icon.addPixmap(
                    ic.pixmap(name, 15, color, 1.7, False, dpr),
                    QIcon.Normal, state)
        return icon

    def _section(self, title, rows, info=None):
        card = QFrame()
        card.setObjectName("settingsCard")
        v = QVBoxLayout(card)
        v.setContentsMargins(0, 0, 0, 4)
        v.setSpacing(0)
        if title or info:
            head = QHBoxLayout()
            head.setContentsMargins(16, 12, 16, 6)
            head.setSpacing(6)
            if title:
                cap = QLabel(title)
                cap.setObjectName("setSection")
                head.addWidget(cap)
            if info:
                head.addWidget(self._help_icon(info), 0, Qt.AlignVCenter)
            head.addStretch(1)
            v.addLayout(head)
        for row in rows:
            v.addWidget(row)
        return card

    def _help_icon(self, text):
        """行内问号：悬停查看说明，替代常驻的灰色小字"""
        return HelpBadge(text, light=bool(getattr(self.main, "light", False)))

    def _hide_help_bubbles(self):
        for badge in self.findChildren(HelpBadge):
            badge.hide_bubble()

    def _with_help(self, control, info):
        if not info:
            return control
        box = QWidget()
        h = QHBoxLayout(box)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(8)
        h.addWidget(self._help_icon(info), 0, Qt.AlignVCenter)
        h.addWidget(control, 0, Qt.AlignVCenter)
        return box

    def _row(self, title, desc, control, info=None):
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(16, 11, 16, 11)
        h.setSpacing(14)
        v = QVBoxLayout()
        v.setSpacing(2)
        t = QLabel(title)
        t.setObjectName("rowTitle")
        v.addWidget(t)
        if desc:
            d = QLabel(desc)
            d.setObjectName("rowDesc")
            d.setWordWrap(True)
            v.addWidget(d)
        h.addLayout(v, 1)
        if control is not None:
            h.addWidget(self._with_help(control, info), 0, Qt.AlignVCenter)
        elif info:
            h.addWidget(self._help_icon(info), 0, Qt.AlignVCenter)
        return w

    def _value_label(self, text):
        lbl = QLabel(text)
        lbl.setObjectName("rowValue")
        return lbl

    def _build_interval_stepper(self):
        box = QWidget()
        box.setObjectName("stepper")
        box.setAttribute(Qt.WA_StyledBackground, True)
        box.setFixedSize(140, 32)

        h = QHBoxLayout(box)
        h.setContentsMargins(2, 2, 2, 2)
        h.setSpacing(0)

        minus = QToolButton()
        minus.setObjectName("stepBtn")
        minus.setIcon(ic.icon("minus", 13, "#8f9aab", 2.0))
        minus.setIconSize(QSize(13, 13))
        minus.setFixedSize(24, 28)
        minus.setCursor(Qt.PointingHandCursor)

        plus = QToolButton()
        plus.setObjectName("stepBtn")
        plus.setIcon(ic.icon("plus", 13, "#8f9aab", 2.0))
        plus.setIconSize(QSize(13, 13))
        plus.setFixedSize(24, 28)
        plus.setCursor(Qt.PointingHandCursor)

        minus.clicked.connect(lambda: self.spin_interval.setValue(self.spin_interval.value() - 1))
        plus.clicked.connect(lambda: self.spin_interval.setValue(self.spin_interval.value() + 1))

        h.addWidget(minus)
        h.addWidget(self.spin_interval)
        h.addWidget(plus)
        return box

    # ---------- 行为 ----------
    def _set(self, attr, value):
        setattr(self.engine, attr, value)
        self.engine.save_config()

    def _update_pixabay_state(self):
        if not hasattr(self, "lbl_pixabay_state"):
            return
        has_key = bool((self.engine.pixabay_api_key or "").strip())
        self.lbl_pixabay_state.setText(
            "已配置 · 本机保存" if has_key else "未配置 · Pixabay 来源不可用")

    def _save_pixabay_key(self):
        if not hasattr(self, "edit_pixabay"):
            return
        key = self.edit_pixabay.text().strip()
        if key == (self.engine.pixabay_api_key or "").strip():
            self._update_pixabay_state()
            return
        self.engine.pixabay_api_key = key
        self.engine.save_config()
        self._update_pixabay_state()
        if hasattr(self.main, "_refresh_source_list"):
            self.main._refresh_source_list()
        if (self.main.current_view == "online"
                and self.main.online_source.split(":", 1)[0] == "pixabay"):
            self.main._load_online_wallpapers()

    # ---------- 自定义源管理 ----------

    def _refresh_custom_source_list(self):
        if not hasattr(self, "custom_source_list"):
            return
        self.custom_source_list.blockSignals(True)
        self.custom_source_list.clear()
        sources = list(getattr(self.engine, "custom_sources", []) or [])
        if not sources:
            item = QListWidgetItem("还没有自定义源，点右上角「添加源…」")
            item.setFlags(Qt.NoItemFlags)
            self.custom_source_list.addItem(item)
        else:
            for source in sources:
                name = str(source.get("name") or "自定义源")
                count = source.get("count") or 24
                kind = str(source.get("kind") or "api")
                if kind == "html":
                    mode = "HTML 网页"
                elif kind == "web":
                    mode = "登录 / JS 网页"
                else:
                    mode = {"query": "URL 参数", "header": "请求头",
                            "none": "无需 Key"}.get(
                                source.get("key_mode"), "无需 Key")
                item = QListWidgetItem(f"{name}    ·    {count} 张/次    ·    {mode}")
                item.setData(Qt.UserRole, str(source.get("id") or ""))
                item.setToolTip(str(source.get("url") or ""))
                self.custom_source_list.addItem(item)
        if sources and self.custom_source_list.currentRow() < 0:
            self.custom_source_list.setCurrentRow(0)
        self.custom_source_list.blockSignals(False)
        self._update_custom_source_buttons()

    def _selected_custom_source_id(self):
        if not hasattr(self, "custom_source_list"):
            return ""
        item = self.custom_source_list.currentItem()
        if item is None:
            return ""
        return str(item.data(Qt.UserRole) or "")

    def _update_custom_source_buttons(self):
        if not hasattr(self, "btn_edit_source"):
            return
        selected = bool(self._selected_custom_source_id())
        self.btn_edit_source.setEnabled(selected)
        self.btn_del_source.setEnabled(selected)

    def _add_custom_source(self):
        dlg = CustomSourceDialog(self.main, None, self)
        if dlg.exec() == QDialog.Accepted:
            self._refresh_custom_source_list()
            self.main._reload_custom_sources()
            if dlg.saved_source_id:
                self.main._set_online_source(dlg.saved_source_id)

    def _edit_custom_source(self):
        source_id = self._selected_custom_source_id()
        if not source_id:
            return
        source = self.engine.get_custom_source(source_id)
        if not source:
            self._refresh_custom_source_list()
            return
        dlg = CustomSourceDialog(self.main, source, self)
        if dlg.exec() == QDialog.Accepted:
            self._refresh_custom_source_list()
            self.main._reload_custom_sources()

    def _delete_custom_source(self):
        source_id = self._selected_custom_source_id()
        if not source_id:
            return
        source = self.engine.get_custom_source(source_id)
        if not source:
            return
        answer = QMessageBox.question(
            self, "删除自定义源",
            f"确定删除「{source.get('name') or '这个来源'}」吗？\n"
            "已经下载到本地的壁纸不会被删除。",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer != QMessageBox.Yes:
            return
        self.engine.delete_custom_source(source_id)
        self._refresh_custom_source_list()
        self.main._reload_custom_sources()

    # ---------- 命名与整理 ----------

    NAMING_PRESETS = {
        "zhipu": ("https://open.bigmodel.cn/api/paas/v4", "glm-4v-flash"),
        "openrouter": ("https://openrouter.ai/api/v1",
                       "google/gemini-2.0-flash-exp:free"),
        "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai",
                   "gemini-2.0-flash"),
    }

    def _naming_cfg(self):
        return {
            "provider": self.engine.naming_provider,
            "base": (self.engine.naming_api_base or "").strip(),
            "key": (self.engine.naming_api_key or "").strip(),
            "model": (self.engine.naming_api_model or "").strip(),
            "style": self.engine.naming_style,
            "max_chars": self.engine.naming_max_chars,
            "prefix": (self.engine.naming_prefix or "").strip(),
        }

    def _update_naming_state(self, text="", ok=None):
        if not hasattr(self, "lbl_naming_state"):
            return
        if not text:
            has_key = bool((self.engine.naming_api_key or "").strip())
            text = ("已配置 · 可用「测试接口」验证"
                    if has_key else "未配置 API Key · 自动命名不可用")
            ok = has_key
        self.lbl_naming_state.setText(text)
        color = "#4cd7a5" if ok else "#8f9aab"
        if not ok and text.startswith("失败"):
            color = "#ff6b6b"
        self.lbl_naming_state.setStyleSheet(f"color:{color};")

    def _save_naming_settings(self):
        if not hasattr(self, "edit_naming_key"):
            return
        self.engine.naming_api_base = self.edit_naming_base.text().strip()
        self.engine.naming_api_model = self.edit_naming_model.text().strip()
        self.engine.naming_api_key = self.edit_naming_key.text().strip()
        self.engine.naming_style = self.combo_naming_style.currentData()
        self.engine.naming_max_chars = int(self.spin_naming_chars.value())
        self.engine.naming_prefix = self.edit_naming_prefix.text().strip()
        self.engine.save_config()
        self._update_naming_state()

    def _on_naming_provider_changed(self, _index=0):
        provider = self.combo_naming_provider.currentData()
        self.engine.naming_provider = provider
        preset = self.NAMING_PRESETS.get(provider)
        if preset:
            self.edit_naming_base.setText(preset[0])
            self.edit_naming_model.setText(preset[1])
        self._save_naming_settings()

    def _test_naming_api(self):
        self._save_naming_settings()
        cfg = self._naming_cfg()
        if not cfg["base"] or not cfg["key"] or not cfg["model"]:
            self._update_naming_state("失败：请先填写接口地址、模型名和 API Key",
                                      ok=False)
            return
        sample = ""
        for path in self.engine.all_images:
            if os.path.isfile(path):
                sample = path
                break
        if not sample:
            self._update_naming_state("失败：壁纸库为空，先扫描一个文件夹", ok=False)
            return
        if getattr(self, "_naming_test", None) is not None:
            try:
                if self._naming_test.isRunning():
                    return
            except RuntimeError:
                pass
        self._update_naming_state("正在测试接口…", ok=True)
        worker = NamingTestWorker(sample, cfg)
        worker.setParent(self)
        self._naming_test = worker
        worker.done.connect(
            lambda title: self._update_naming_state(
                f"接口可用 · 示例：{title}", ok=True))
        worker.failed.connect(
            lambda reason: self._update_naming_state(f"失败：{reason}", ok=False))
        worker.start()

    def _open_batch_naming(self):
        self._save_naming_settings()
        dlg = BatchNamingDialog(self.main)
        dlg.exec()
        self._update_naming_state()

    def hideEvent(self, event):
        self._hide_help_bubbles()
        super().hideEvent(event)
    def moveEvent(self, event):
        self._hide_help_bubbles()
        super().moveEvent(event)

    def accept(self):
        # 设置面板没有“取消”语义，关闭前把正在编辑的 Key 一并保存。
        self._save_pixabay_key()
        super().accept()

    def reject(self):
        # 点 X、再次点设置按钮或按 Esc 关闭时，同样保存正在编辑的 Key。
        self._save_pixabay_key()
        super().reject()

    def _on_bg_dim(self, v):
        self.lbl_dim.setText(f"{v}%")
        self.main._apply_bg_dim(v)

    def _on_bg_blur(self, v):
        self.lbl_blur.setText(f"{v}%")
        self.main._apply_bg_blur(v)

    def _on_accent_follow(self, checked):
        self.engine.accent_follow = bool(checked)
        self.engine.save_config()
        self.main._reload_window_bg()

    def _reset_bg(self):
        self.main._reset_window_bg()

    def _on_interval_changed(self, val):
        self.main._on_interval_changed(val)

    def _on_autostart(self, checked):
        WallpaperEngine.set_auto_start(checked)

    def _on_rotate(self, checked):
        timer = self.main.rotate_timer
        if checked and not timer.isActive():
            timer.start()
        elif not checked and timer.isActive():
            timer.stop()
        self.engine.auto_rotate = checked
        self.main._set_play_state(checked)
        self.engine.save_config()

    def _on_shuffle(self, checked):
        self.main._on_shuffle_toggled(checked)

    def _on_pause_fs(self, checked):
        self.engine.pause_video_fullscreen = checked
        self.engine.save_config()
        self.main.video_engine.set_pause_on_fullscreen(checked)

    def _on_sort(self, _index):
        self.engine.sort_mode = self.cmb_sort.currentData()
        self.engine.save_config()
        self.main._rescan()

    # ---------- 壁纸文件夹 ----------
    def _refresh_folders(self):
        self.folder_list.clear()
        for path in self.engine.wallpaper_folders:
            exists = os.path.isdir(path)
            count = 0
            if exists:
                root = os.path.normcase(os.path.abspath(path)) + os.sep
                count = sum(1 for p in self.engine.all_images
                            if os.path.normcase(os.path.abspath(p)).startswith(root))
            name = os.path.basename(path) or path
            suffix = f"{count} 个文件" if exists else "路径不存在"
            item = QListWidgetItem(ic.icon("folder", 14, "#8f9aab"),
                                   f"{name}    ·  {suffix}")
            item.setToolTip(path)
            item.setData(Qt.UserRole, path)
            self.folder_list.addItem(item)
        self.lbl_folder_count.setText(
            f"共 {len(self.engine.wallpaper_folders)} 个文件夹 · 当前扫描到 "
            f"{len(self.engine.all_images)} 个文件")
        self._update_folder_actions()

    def _update_folder_actions(self):
        self.btn_del_folder.setEnabled(self.folder_list.currentItem() is not None)

    def _add_folder(self):
        start = self.engine.download_folder()
        path = QFileDialog.getExistingDirectory(self, "添加壁纸文件夹", start)
        if not path:
            return
        if self.engine.add_folder(path):
            self.main._refresh_thumbnails()
            self.main._refresh_tag_list()
            self.main._update_nav_counts()
            self._refresh_folders()
        else:
            QMessageBox.warning(self, "提示", "文件夹已存在或无效")

    def _remove_folder(self):
        item = self.folder_list.currentItem()
        if item is None:
            return
        path = item.data(Qt.UserRole) or item.text()
        reply = QMessageBox.question(
            self, "移除壁纸文件夹",
            f"从朝暮中移除这个扫描文件夹？\n\n{path}\n\n"
            "只会取消扫描，不会删除文件夹或里面的文件。",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if reply != QMessageBox.Yes:
            return
        self.engine.remove_folder(path)
        self.main._refresh_thumbnails()
        self.main._refresh_tag_list()
        self.main._update_nav_counts()
        self._refresh_folders()

    def _update_dir_label(self):
        path = self.engine.download_folder()
        self.lbl_dir.setText(path)
        self.lbl_dir.setToolTip(path)

    def _pick_dir(self):
        start = self.engine.download_folder()
        path = QFileDialog.getExistingDirectory(self, "选择在线壁纸下载目录", start)
        if path:
            self.engine.download_dir = path
            self.engine.save_config()
            added = self.engine.ensure_in_library(path)
            self._update_dir_label()
            if added:
                # 新目录加入壁纸库，下载的图立刻能在「全部壁纸 / 下载壁纸」里看到
                self.main._refresh_folder_list()
                self.main._refresh_tag_list()
                self.main._update_nav_counts()
                if self.main.current_view != "online":
                    self.main._refresh_thumbnails()
                self.lbl_dir.setToolTip(f"{path}\n已自动加入壁纸库")

    def _open_dir(self):
        path = self.engine.download_folder()
        try:
            os.startfile(path)
        except Exception:
            pass

    def _reset_dir(self):
        self.engine.download_dir = ''
        self.engine.save_config()
        self._update_dir_label()

    @staticmethod
    def _dir_size(path):
        total = 0
        for root, _dirs, files in os.walk(path):
            for f in files:
                try:
                    total += os.path.getsize(os.path.join(root, f))
                except OSError:
                    pass
        return total

    def _update_cache_label(self):
        size = self._dir_size(vt.CACHE_DIR) + self._dir_size(WallpaperEngine.ONLINE_CACHE_DIR)
        self.lbl_cache.setText(f"{size / 1024 / 1024:.1f} MB" if size else "0 MB")

    def _clean_cache(self):
        import shutil
        freed = 0
        for d in (vt.CACHE_DIR, WallpaperEngine.ONLINE_CACHE_DIR):
            freed += self._dir_size(d)
            shutil.rmtree(d, ignore_errors=True)
        try:
            os.makedirs(vt.CACHE_DIR, exist_ok=True)
            os.makedirs(WallpaperEngine.ONLINE_CACHE_DIR, exist_ok=True)
        except Exception:
            pass
        _THUMB_CACHE.clear()
        self._update_cache_label()
        self.main._refresh_thumbnails()
        QMessageBox.information(self, "清理完成", f"已释放 {freed / 1024 / 1024:.1f} MB 缓存空间")

    def _open_cfg_dir(self):
        try:
            os.startfile(os.path.dirname(self.engine.config_path))
        except Exception:
            pass

    # ---------- 窗口行为 ----------
    def showEvent(self, event):
        super().showEvent(event)
        try:
            import ctypes
            hwnd = int(self.winId())
            flag = ctypes.c_int(1)
            for attr in (20, 19):
                ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    hwnd, attr, ctypes.byref(flag), ctypes.sizeof(flag))
        except Exception:
            pass


# ============================================================
# 主窗口
# ============================================================
class CustomSourceDialog(QDialog):
    """添加 / 编辑自定义壁纸源：API / HTML / 登录网页，不要求用户写代码。"""

    def __init__(self, main, source=None, parent=None):
        super().__init__(parent or main)
        self.main = main
        self.engine = main.engine
        self.source = dict(source or {})
        self.saved_source_id = ""
        self._test_thread = None
        self._detect_thread = None
        self._applying_template = False
        self._loading_fields = False
        self._closing = False
        self._web_html = ""
        self._web_url = ""
        self._web_snapshot_url = ""
        self._web_cookie = ""
        self._detected_html = ""
        self._detected_url = ""
        self._detected_input_url = ""

        self.setObjectName("customSourceDialog")
        self.setWindowTitle("添加壁纸源" if not source else "编辑壁纸源")
        self.setModal(True)
        self.resize(720, 760)
        self.setMinimumSize(620, 560)
        screen = QApplication.primaryScreen()
        if screen is not None:
            geo = screen.availableGeometry()
            self.resize(
                min(720, max(620, geo.width() - 60)),
                min(760, max(560, geo.height() - 60)),
            )
        self.setStyleSheet(main._style())

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 16)
        root.setSpacing(10)

        head = QHBoxLayout()
        head.setSpacing(8)
        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        title = QLabel("添加自定义壁纸源" if not source else "编辑自定义壁纸源")
        title.setObjectName("settingsPageTitle")
        title_box.addWidget(title)
        subtitle = QLabel(
            "支持 JSON API、普通 HTML 和需要登录 / JavaScript 的网页；不用写代码。")
        subtitle.setObjectName("rowDesc")
        title_box.addWidget(subtitle)
        head.addLayout(title_box, 1)
        self.combo_template = QComboBox()
        self.combo_template.setObjectName("setCombo")
        self.combo_template.addItem("从模板开始…", -1)
        for index, template in enumerate(CUSTOM_SOURCE_TEMPLATES):
            self.combo_template.addItem(template["label"], index)
        self.combo_template.currentIndexChanged.connect(self._on_template_changed)
        head.addWidget(self.combo_template, 0, Qt.AlignTop)
        root.addLayout(head)

        self.lbl_guide = QLabel("")
        self.lbl_guide.setObjectName("sourceGuide")
        self.lbl_guide.setWordWrap(True)
        root.addWidget(self.lbl_guide)

        scroll = QScrollArea()
        scroll.setObjectName("sourceFormScroll")
        self.form_scroll = scroll
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        form_host = QWidget()
        form_host.setObjectName("sourceFormHost")
        form = QFormLayout(form_host)
        self.form_layout = form
        form.setContentsMargins(0, 2, 4, 8)
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(8)
        form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)

        def line(placeholder="", password=False):
            edit = QLineEdit()
            edit.setObjectName("sourceInput")
            edit.setPlaceholderText(placeholder)
            if password:
                edit.setEchoMode(QLineEdit.Password)
                edit.setClearButtonEnabled(True)
            return edit

        def add_label(text):
            label = QLabel(text)
            label.setObjectName("setSection")
            form.addRow(label)

        def section_label(text):
            label = QLabel(text)
            label.setObjectName("setSection")
            return label

        add_label("基本信息")
        self.combo_kind = QComboBox()
        self.combo_kind.setObjectName("setCombo")
        self.combo_kind.addItem("API（JSON 接口）", "api")
        self.combo_kind.addItem("网页（普通 HTML）", "html")
        self.combo_kind.addItem("网页（需要登录 / JavaScript）", "web")
        self.combo_kind.currentIndexChanged.connect(self._on_kind_changed)
        form.addRow("来源类型", self.combo_kind)

        self.edit_name = line("例如：我的风景源")
        form.addRow("来源名称", self.edit_name)

        self.edit_url = line(
            "https://example.com/list 或 https://api.example.com/photos?page={page}")
        form.addRow("列表地址", self.edit_url)
        url_hint = QLabel(
            "可用占位符：{page}、{count}、{api_key}；API / HTML / 网页共用。")
        url_hint.setObjectName("rowDesc")
        form.addRow("", url_hint)

        api_row = QWidget()
        self.api_row = api_row
        api_layout = QHBoxLayout(api_row)
        api_layout.setContentsMargins(0, 0, 0, 0)
        api_layout.setSpacing(6)
        self.combo_key_mode = QComboBox()
        self.combo_key_mode.addItem("不额外添加 Key", "none")
        self.combo_key_mode.addItem("拼到 URL 参数", "query")
        self.combo_key_mode.addItem("放进请求头", "header")
        self.combo_key_mode.setToolTip(
            "地址里有 {api_key} 时，Key 会直接填进地址；"
            "需要额外的 key= 参数或 Authorization 头时再选后两项。")
        self.combo_key_mode.currentIndexChanged.connect(self._on_key_mode_changed)
        self.edit_key = line("粘贴 API Key，只保存在本机", password=True)
        self.edit_key.setMinimumWidth(220)
        api_layout.addWidget(self.combo_key_mode)
        api_layout.addWidget(self.edit_key, 1)
        form.addRow("API Key", api_row)

        self.edit_key_name = line("参数名 / Header 名")
        key_name_row = QWidget()
        self.key_name_row = key_name_row
        key_name_layout = QHBoxLayout(key_name_row)
        key_name_layout.setContentsMargins(0, 0, 0, 0)
        key_name_layout.setSpacing(6)
        self.edit_key_prefix = line("例如 Bearer （可留空）")
        key_name_layout.addWidget(self.edit_key_name, 1)
        key_name_layout.addWidget(self.edit_key_prefix, 1)
        form.addRow("Key 名称 / 前缀", key_name_row)

        self.edit_headers = QPlainTextEdit()
        self.edit_headers.setObjectName("sourceHeaders")
        self.edit_headers.setFixedHeight(58)
        self.edit_headers.setPlaceholderText(
            "可选，每行一个：Accept-Language: zh-CN")
        form.addRow("额外请求头", self.edit_headers)

        # ---------- API / 网页 两种不同的返回结构 ----------
        self.type_stack = QStackedWidget()
        self.type_stack.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)

        self.api_page = QWidget()
        api_form = QFormLayout(self.api_page)
        api_form.setContentsMargins(0, 2, 4, 8)
        api_form.setHorizontalSpacing(14)
        api_form.setVerticalSpacing(8)
        api_form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        api_form.addRow(section_label("返回结构（多数接口可留空）"))
        self.edit_list_path = line("例如 data.items；根数组留空")
        api_form.addRow("列表路径", self.edit_list_path)

        fields_host = QWidget()
        fields_h = QHBoxLayout(fields_host)
        fields_h.setContentsMargins(0, 0, 0, 0)
        fields_h.setSpacing(12)
        fields_left = QFormLayout()
        fields_left.setContentsMargins(0, 0, 0, 0)
        fields_left.setHorizontalSpacing(8)
        fields_left.setVerticalSpacing(6)
        fields_right = QFormLayout()
        fields_right.setContentsMargins(0, 0, 0, 0)
        fields_right.setHorizontalSpacing(8)
        fields_right.setVerticalSpacing(6)
        self.edit_field_id = line("id")
        self.edit_field_title = line("title")
        self.edit_field_author = line("author")
        self.edit_field_thumb = line("thumb / urls.small")
        self.edit_field_full = line("url / urls.full")
        self.edit_field_resolution = line("resolution / {width}x{height}")
        fields_left.addRow("ID", self.edit_field_id)
        fields_left.addRow("标题", self.edit_field_title)
        fields_left.addRow("缩略图", self.edit_field_thumb)
        fields_right.addRow("作者", self.edit_field_author)
        fields_right.addRow("原图", self.edit_field_full)
        fields_right.addRow("分辨率", self.edit_field_resolution)
        fields_h.addLayout(fields_left, 1)
        fields_h.addLayout(fields_right, 1)
        api_form.addRow("字段映射（一般不用改）", fields_host)

        filter_row = QWidget()
        filter_layout = QHBoxLayout(filter_row)
        filter_layout.setContentsMargins(0, 0, 0, 0)
        filter_layout.setSpacing(6)
        self.edit_filter_field = line("例如 media_type")
        self.edit_filter_value = line("例如 image")
        filter_layout.addWidget(self.edit_filter_field, 1)
        filter_layout.addWidget(QLabel("等于"))
        filter_layout.addWidget(self.edit_filter_value, 1)
        api_form.addRow("筛选条件（可选）", filter_row)

        self.web_page = QWidget()
        web_form = QFormLayout(self.web_page)
        web_form.setContentsMargins(0, 2, 4, 8)
        web_form.setHorizontalSpacing(14)
        web_form.setVerticalSpacing(8)
        web_form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        web_form.addRow(section_label("网页选择器（CSS）"))

        selectors_host = QWidget()
        selectors_h = QHBoxLayout(selectors_host)
        selectors_h.setContentsMargins(0, 0, 0, 0)
        selectors_h.setSpacing(12)
        sel_left = QFormLayout()
        sel_left.setContentsMargins(0, 0, 0, 0)
        sel_left.setHorizontalSpacing(8)
        sel_left.setVerticalSpacing(6)
        sel_right = QFormLayout()
        sel_right.setContentsMargins(0, 0, 0, 0)
        sel_right.setHorizontalSpacing(8)
        sel_right.setVerticalSpacing(6)
        self.edit_sel_item = line(".item, article, .thumb")
        self.edit_sel_title = line(".title（留空取整项文字）")
        self.edit_sel_thumb = line("img（留空自动找图片）")
        self.edit_sel_attr = line("src / data-src（留空自动）")
        self.edit_sel_author = line(".author（可选）")
        self.edit_sel_link = line("a（可选）")
        self.edit_sel_full = line("可选，留空用缩略图地址")
        self.edit_sel_resolution = line("可选，例如 .resolution")
        sel_left.addRow("列表项 *", self.edit_sel_item)
        sel_left.addRow("标题", self.edit_sel_title)
        sel_left.addRow("缩略图", self.edit_sel_thumb)
        sel_left.addRow("图片属性", self.edit_sel_attr)
        sel_right.addRow("作者", self.edit_sel_author)
        sel_right.addRow("详情链接", self.edit_sel_link)
        sel_right.addRow("原图", self.edit_sel_full)
        sel_right.addRow("分辨率", self.edit_sel_resolution)
        selectors_h.addLayout(sel_left, 1)
        selectors_h.addLayout(sel_right, 1)
        web_form.addRow("选择器", selectors_host)

        select_hint = QLabel(
            "自动识别 data-src / srcset / 背景图；支持相对地址。"
            "普通 HTML 不执行 JavaScript，需要登录或 JS 请选上面的网页类型。")
        select_hint.setObjectName("rowDesc")
        select_hint.setWordWrap(True)
        web_form.addRow("", select_hint)

        self.web_open_row = QWidget()
        web_open_layout = QHBoxLayout(self.web_open_row)
        web_open_layout.setContentsMargins(0, 0, 0, 0)
        web_open_layout.setSpacing(8)
        self.btn_web_open = QPushButton("打开网页 / 登录…")
        self.btn_web_open.setObjectName("setPrimary")
        self.btn_web_open.setCursor(Qt.PointingHandCursor)
        self.btn_web_open.clicked.connect(self._open_web_browser)
        self.btn_web_clear = QPushButton("清除登录")
        self.btn_web_clear.setObjectName("setGhost")
        self.btn_web_clear.setCursor(Qt.PointingHandCursor)
        self.btn_web_clear.clicked.connect(self._clear_web_login)
        self.lbl_web_state = QLabel("需要登录的站点：先打开网页登录，再读取当前页。")
        self.lbl_web_state.setObjectName("sourceStatus")
        self.lbl_web_state.setWordWrap(True)
        web_open_layout.addWidget(self.btn_web_open)
        web_open_layout.addWidget(self.btn_web_clear)
        web_open_layout.addWidget(self.lbl_web_state, 1)
        web_form.insertRow(0, "网页登录", self.web_open_row)

        self.type_stack.addWidget(self.api_page)
        self.type_stack.addWidget(self.web_page)
        form.addRow(self.type_stack)

        bottom_row = QWidget()
        bottom_layout = QHBoxLayout(bottom_row)
        bottom_layout.setContentsMargins(0, 0, 0, 0)
        bottom_layout.setSpacing(8)
        self.spin_count = QSpinBox()
        self.spin_count.setRange(4, 48)
        self.spin_count.setValue(24)
        self.spin_count.setSuffix(" 张/次")
        self.spin_count.setFixedWidth(104)
        self.edit_referer = line("图片防盗链时需要")
        bottom_layout.addWidget(self.spin_count)
        bottom_layout.addWidget(self.edit_referer, 1)
        form.addRow("每次数量 / Referer", bottom_row)

        scroll.setWidget(form_host)
        root.addWidget(scroll, 1)

        test_row = QHBoxLayout()
        test_row.setSpacing(8)
        self.btn_auto_detect = QPushButton("自动识别")
        self.btn_auto_detect.setObjectName("setPrimary")
        self.btn_auto_detect.setCursor(Qt.PointingHandCursor)
        self.btn_auto_detect.setToolTip(
            "从当前网页里找重复的图片卡片，自动填好 CSS 选择器")
        self.btn_auto_detect.clicked.connect(self._auto_detect)
        self.btn_test = QPushButton("测试连接")
        self.btn_test.setObjectName("setGhost")
        self.btn_test.setCursor(Qt.PointingHandCursor)
        self.btn_test.clicked.connect(self._test_source)
        self.lbl_test_status = QLabel("填写后点「测试连接」预览")
        self.lbl_test_status.setObjectName("sourceStatus")
        test_row.addWidget(self.btn_auto_detect)
        test_row.addWidget(self.btn_test)
        test_row.addWidget(self.lbl_test_status, 1)
        root.addLayout(test_row)

        self.preview_list = QListWidget()
        self.preview_list.setObjectName("sourcePreviewList")
        self.preview_list.setViewMode(QListView.IconMode)
        self.preview_list.setFlow(QListView.LeftToRight)
        self.preview_list.setWrapping(False)
        self.preview_list.setMovement(QListView.Static)
        self.preview_list.setIconSize(QSize(96, 54))
        self.preview_list.setGridSize(QSize(116, 92))
        self.preview_list.setFixedHeight(112)
        self.preview_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.preview_list.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._preview_thumb_loader = None
        self._preview_test_count = 0
        self._preview_nam = QNetworkAccessManager(self)
        self._preview_replies = []
        self._preview_loaded = 0
        self._preview_failed = 0
        self.preview_list.setVisible(False)
        root.addWidget(self.preview_list)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        btn_cancel = QPushButton("取消")
        btn_cancel.setObjectName("setGhost")
        btn_cancel.setCursor(Qt.PointingHandCursor)
        btn_cancel.clicked.connect(self.reject)
        btn_save = QPushButton("保存")
        btn_save.setObjectName("setPrimary")
        btn_save.setCursor(Qt.PointingHandCursor)
        btn_save.clicked.connect(self._save_source)
        self.btn_save = btn_save
        buttons.addWidget(btn_cancel)
        buttons.addWidget(btn_save)
        root.addLayout(buttons)

        self._load_source()
        self._on_key_mode_changed()
        self._on_kind_changed()
        self.edit_url.textChanged.connect(self._on_source_url_changed)

    def _load_source(self):
        source = self.source
        self._loading_fields = True
        try:
            kind = str(source.get("kind") or "api")
            kind_index = self.combo_kind.findData(kind)
            self.combo_kind.setCurrentIndex(max(0, kind_index))
            self.edit_name.setText(str(source.get("name") or ""))
            self.edit_url.setText(str(source.get("url") or ""))
            self.edit_key.setText(str(source.get("api_key") or ""))
            mode = str(source.get("key_mode") or "none")
            index = self.combo_key_mode.findData(mode)
            self.combo_key_mode.setCurrentIndex(max(0, index))
            self.edit_key_name.setText(str(source.get("key_name") or ""))
            self.edit_key_prefix.setText(str(source.get("key_prefix") or ""))
            headers = source.get("headers") or {}
            if isinstance(headers, dict):
                self.edit_headers.setPlainText(
                    "\n".join(f"{k}: {v}" for k, v in headers.items()))
            self.edit_list_path.setText(str(source.get("list_path") or ""))
            fields = source.get("fields") or {}
            self.edit_field_id.setText(str(fields.get("id") or "id"))
            self.edit_field_title.setText(str(fields.get("title") or "title"))
            self.edit_field_author.setText(str(fields.get("author") or "author"))
            self.edit_field_thumb.setText(str(fields.get("thumb") or "thumb"))
            self.edit_field_full.setText(str(fields.get("full") or "url"))
            self.edit_field_resolution.setText(
                str(fields.get("resolution") or "resolution"))
            self.edit_filter_field.setText(str(source.get("filter_field") or ""))
            self.edit_filter_value.setText(str(source.get("filter_value") or ""))
            selectors = source.get("selectors") or {}
            self.edit_sel_item.setText(str(selectors.get("item") or ""))
            self.edit_sel_title.setText(str(selectors.get("title") or ""))
            self.edit_sel_author.setText(str(selectors.get("author") or ""))
            self.edit_sel_thumb.setText(str(selectors.get("image") or "img"))
            self.edit_sel_link.setText(str(selectors.get("link") or ""))
            self.edit_sel_full.setText(str(selectors.get("full") or ""))
            self.edit_sel_resolution.setText(
                str(selectors.get("resolution") or ""))
            self.edit_sel_attr.setText(str(selectors.get("image_attr") or ""))
            try:
                self.spin_count.setValue(int(source.get("count") or 24))
            except (TypeError, ValueError):
                self.spin_count.setValue(24)
            self.edit_referer.setText(str(source.get("referer") or ""))
            # 长 URL / 模板默认显示末尾，用户看不到开头
            self._home_cursor()
            QTimer.singleShot(0, self._home_cursor)
        finally:
            self._loading_fields = False

    def _home_cursor(self):
        if getattr(self, "_closing", False):
            return
        for edit in (self.edit_url, self.edit_field_thumb,
                     self.edit_field_full, self.edit_sel_full,
                     self.edit_key):
            try:
                edit.setCursorPosition(0)
            except RuntimeError:
                pass

    def _on_kind_changed(self, _index=0):
        kind = str(self.combo_kind.currentData() or "api")
        self.type_stack.setCurrentIndex(0 if kind == "api" else 1)
        if hasattr(self, "form_scroll"):
            self.form_scroll.verticalScrollBar().setValue(0)
        is_web = kind == "web"
        self.btn_auto_detect.setVisible(kind != "api")
        self.btn_auto_detect.setText(
            "识别当前页面" if is_web else "自动识别")
        self.btn_test.setText("测试当前页面" if is_web else "测试连接")
        if kind == "html":
            self.lbl_guide.setText(
                "1. 粘贴网页列表地址 → 2. 点「自动识别」→ 3. 看预览 → 4. 保存。"
                "适合不用登录、源代码里能看到图片链接的网站。")
        elif is_web:
            self.lbl_guide.setText(
                "1. 点「打开网页 / 登录…」，在弹窗里登录 → "
                "2. 点弹窗右上角「读取当前页面」→ 3. 自动识别并预览 → 4. 保存。"
                "适合需要登录，或图片要等 JavaScript 的网站。")
        else:
            self.lbl_guide.setText(
                "1. 粘贴接口地址 → 2. 填原图字段 → 3. 测试连接 → 4. 保存。"
                "适合网站提供 JSON 接口；第一次用可从右上角「从模板开始…」选现成例子。")
        # 普通 HTML / 登录网页只有在真的用到 {api_key} 时才需要 Key 字段，
        # 默认收起，避免用户面对一屏不认识的参数。
        self._sync_key_rows()
        if WEB_SOURCE_AVAILABLE:
            self.btn_web_open.setEnabled(True)
            self.btn_web_clear.setEnabled(True)
            self.lbl_web_state.setText(
                "需要登录的站点：先打开网页登录，再读取当前页。"
                if is_web else "")
        else:
            self.btn_web_open.setEnabled(False)
            self.btn_web_clear.setEnabled(False)
            self.lbl_web_state.setText(
                f"当前环境缺少 QtWebEngine：{WEB_SOURCE_ERROR}")
        try:
            web_form = self.web_page.layout()
            if web_form is not None:
                web_form.setRowVisible(self.web_open_row, is_web)
        except Exception:
            self.web_open_row.setVisible(is_web)
        if not is_web:
            self._web_html = ""
            self._web_url = ""
            self._web_snapshot_url = ""
            self._web_cookie = ""
        if kind != "html":
            self._detected_html = ""
            self._detected_url = ""
            self._detected_input_url = ""
        if is_web:
            if self._web_html:
                self._set_test_status("已读取页面，点「识别当前页面」预览", ok=None)
            else:
                self._set_test_status("需要登录：打开网页并读取当前页面", ok=None)
        elif kind == "html":
            self._set_test_status("填好列表地址，点「自动识别」生成选择器", ok=None)
        else:
            self._set_test_status("填写后点「测试连接」预览", ok=None)

    def _sync_key_rows(self):
        """按类型和 Key 模式显示 Key 行，避免无 Key 时占一整块空白。"""
        if not hasattr(self, "form_layout"):
            return
        kind = str(self.combo_kind.currentData() or "api")
        url_text = self.edit_url.text()
        if hasattr(self, "edit_key"):
            self.edit_key.setPlaceholderText(
                "粘贴 API Key（会替换地址里的 {api_key}）"
                if "{api_key}" in url_text
                else "粘贴 API Key，只保存在本机")
        show_key = kind == "api" or "{api_key}" in url_text
        show_key_name = (
            show_key
            and str(self.combo_key_mode.currentData() or "none") != "none")
        for row, visible in ((getattr(self, "api_row", None), show_key),
                             (getattr(self, "key_name_row", None),
                              show_key_name)):
            if row is None:
                continue
            try:
                self.form_layout.setRowVisible(row, visible)
            except Exception:
                row.setVisible(visible)

    def _on_source_url_changed(self, _text):
        if self._loading_fields:
            return
        if str(self.combo_kind.currentData() or "api") != "web":
            if str(self.combo_kind.currentData() or "api") != "html":
                return
        self._web_html = ""
        self._web_url = ""
        self._web_snapshot_url = ""
        self._web_cookie = ""
        self._detected_html = ""
        self._detected_url = ""
        self._detected_input_url = ""
        if str(self.combo_kind.currentData() or "api") == "web":
            self.lbl_web_state.setText("地址已改变，请重新打开网页并读取。")
            self._set_test_status("地址已改变，请重新读取网页", ok=None)
        else:
            self._set_test_status("地址已改变，请点「自动识别」或「测试连接」", ok=None)
        self._sync_key_rows()


    def _open_web_browser(self):
        if not WEB_SOURCE_AVAILABLE or WebSourceBrowser is None:
            self._set_test_status(
                f"网页源不可用：{WEB_SOURCE_ERROR or '缺少 QtWebEngine'}",
                ok=False)
            return
        if not self.edit_url.text().strip():
            self._set_test_status("请先填写网页地址", ok=False)
            return
        try:
            source = self._build_source(validate=False)
        except Exception as exc:
            self._set_test_status(f"无法打开网页：{exc}", ok=False)
            return
        if not source.get("url"):
            self._set_test_status("请先填写网页地址", ok=False)
            return
        browser = WebSourceBrowser(self.main, source, self)
        if browser.exec() != QDialog.Accepted:
            return
        self._web_html = browser.rendered_html
        self._web_url = browser.rendered_url
        self._web_cookie = str(getattr(browser, "cookie_header", "") or "")
        # 登录/翻页后浏览器可能已经跳到目标页，保存的列表地址应跟随最终 URL，
        # 否则下次主窗口还会去渲染登录前那一页。
        if browser.rendered_url and self.edit_url.text().strip() != browser.rendered_url:
            self._loading_fields = True
            try:
                self.edit_url.setText(browser.rendered_url)
            finally:
                self._loading_fields = False
        self._web_snapshot_url = self.edit_url.text().strip()
        self.lbl_web_state.setText("已读取当前页面，可点「测试当前页面」预览。")
        if self.edit_sel_item.text().strip():
            self._test_source()
        else:
            self._auto_detect()

    def _clear_web_login(self):
        if not WEB_SOURCE_AVAILABLE:
            self._set_test_status("当前环境没有 QtWebEngine", ok=False)
            return
        answer = QMessageBox.question(
            self, "清除网页登录状态",
            "会清除所有网页源的 Cookie 和缓存，下次需要重新登录。\n"
            "已下载的壁纸不会受影响。",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer != QMessageBox.Yes:
            return
        clear_web_storage()
        self._web_html = ""
        self._web_url = ""
        self._web_snapshot_url = ""
        self._web_cookie = ""
        self.lbl_web_state.setText("登录状态已清除，请重新打开网页登录。")
        self._set_test_status("登录状态已清除", ok=True)

    def _on_template_changed(self, _index=0):
        if self._applying_template:
            return
        index = self.combo_template.currentData()
        if index is None or int(index) < 0:
            return
        template = CUSTOM_SOURCE_TEMPLATES[int(index)]["config"]
        self._applying_template = True
        try:
            kind = str(template.get("kind") or "api")
            self.combo_kind.setCurrentIndex(
                max(0, self.combo_kind.findData(kind)))
            self.edit_name.setText(str(template.get("name") or ""))
            self.edit_url.setText(str(template.get("url") or ""))
            self.edit_key.clear()
            mode = str(template.get("key_mode") or "none")
            if "{api_key}" in str(template.get("url") or ""):
                mode = "none"
            self.combo_key_mode.setCurrentIndex(
                max(0, self.combo_key_mode.findData(mode)))
            self.edit_key_name.setText(str(template.get("key_name") or ""))
            self.edit_key_prefix.setText(str(template.get("key_prefix") or ""))
            self.edit_headers.setPlainText("")
            self.edit_list_path.setText(str(template.get("list_path") or ""))
            fields = template.get("fields") or {}
            self.edit_field_id.setText(str(fields.get("id") or "id"))
            self.edit_field_title.setText(str(fields.get("title") or "title"))
            self.edit_field_author.setText(str(fields.get("author") or "author"))
            self.edit_field_thumb.setText(str(fields.get("thumb") or "thumb"))
            self.edit_field_full.setText(str(fields.get("full") or "url"))
            self.edit_field_resolution.setText(
                str(fields.get("resolution") or "resolution"))
            self.edit_filter_field.setText(
                str(template.get("filter_field") or ""))
            self.edit_filter_value.setText(
                str(template.get("filter_value") or ""))
            selectors = template.get("selectors") or {}
            self.edit_sel_item.setText(str(selectors.get("item") or ""))
            self.edit_sel_title.setText(str(selectors.get("title") or ""))
            self.edit_sel_author.setText(str(selectors.get("author") or ""))
            self.edit_sel_thumb.setText(str(selectors.get("image") or "img"))
            self.edit_sel_link.setText(str(selectors.get("link") or ""))
            self.edit_sel_full.setText(str(selectors.get("full") or ""))
            self.edit_sel_resolution.setText(
                str(selectors.get("resolution") or ""))
            self.edit_sel_attr.setText(
                str(selectors.get("image_attr") or ""))
            self.spin_count.setValue(int(template.get("count") or 24))
            self.edit_referer.setText(str(template.get("referer") or ""))
            self._home_cursor()
            QTimer.singleShot(0, self._home_cursor)
            self._web_html = ""
            self._web_url = ""
            self._web_snapshot_url = ""
        finally:
            self._applying_template = False
        self.combo_template.setCurrentIndex(0)
        self._on_key_mode_changed()
        self._on_kind_changed()

    def _on_key_mode_changed(self, _index=0):
        mode = str(self.combo_key_mode.currentData() or "none")
        enabled = mode in ("query", "header")
        self.edit_key_name.setEnabled(enabled)
        self.edit_key_prefix.setEnabled(enabled)
        if not enabled:
            self.edit_key_name.clear()
            self.edit_key_prefix.clear()
        elif mode == "query" and not self.edit_key_name.text().strip():
            self.edit_key_name.setText("key")
        elif mode == "header" and not self.edit_key_name.text().strip():
            self.edit_key_name.setText("Authorization")
        self._sync_key_rows()

    def _parse_headers(self):
        headers = {}
        text = self.edit_headers.toPlainText().strip()
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if ":" not in line:
                raise ValueError(f"请求头格式不对：{line[:30]}")
            key, value = line.split(":", 1)
            key = key.strip()
            value = value.strip()
            if key:
                headers[key] = value
        return headers

    def done(self, result):
        """关闭对话框前停掉预览图请求，避免回调写到已销毁的列表。"""
        self._closing = True
        for thread in (self._test_thread, self._detect_thread):
            try:
                if thread is not None and thread.isRunning():
                    thread.requestInterruption()
            except RuntimeError:
                pass
        self._stop_preview_thumbs()
        super().done(result)

    def _stop_preview_thumbs(self):
        for reply in list(self._preview_replies):
            try:
                reply.abort()
            except RuntimeError:
                pass
            reply.deleteLater()
        self._preview_replies.clear()

    def _preview_base_url(self):
        base = str(self._web_url or self.edit_url.text() or "").strip()
        if base and not base.lower().startswith(("http://", "https://")):
            base = "https://" + base
        return base

    def _on_preview_reply(self, idx, reply):
        if self._closing or reply not in self._preview_replies:
            return
        self._preview_replies.remove(reply)
        data = b""
        try:
            data = bytes(reply.readAll())
        except Exception:
            data = b""
        reply.deleteLater()
        if idx < self.preview_list.count() and data:
            pix = QPixmap()
            if pix.loadFromData(data):
                pix = pix.scaled(
                    QSize(96, 54), Qt.KeepAspectRatioByExpanding,
                    Qt.SmoothTransformation)
                self.preview_list.item(idx).setIcon(QIcon(pix))
                self._preview_loaded += 1
            else:
                self._preview_failed += 1
        else:
            self._preview_failed += 1
        self._update_preview_status()

    def _update_preview_status(self):
        if self._preview_replies:
            self._set_test_status(
                f"连接成功，返回 {self._preview_test_count} 张，正在加载预览图…",
                ok=True)
            return
        total = self._preview_test_count
        if self._preview_loaded:
            self._set_test_status(
                f"连接成功，已预览 {self._preview_loaded} 张；确认后点保存", ok=True)
        elif total:
            self._set_test_status(
                f"连接成功，返回 {total} 张；预览图未能加载，保存后可在主窗口查看",
                ok=True)
        else:
            self._set_test_status(
                "连接成功，但没有解析到图片；可点「自动识别」或检查选择器", ok=False)

    def _build_source(self, validate=True):
        kind = str(self.combo_kind.currentData() or "api")
        fields = {
            "id": self.edit_field_id.text().strip(),
            "title": self.edit_field_title.text().strip(),
            "author": self.edit_field_author.text().strip(),
            "thumb": self.edit_field_thumb.text().strip(),
            "full": self.edit_field_full.text().strip(),
            "resolution": self.edit_field_resolution.text().strip(),
        }
        if kind == "api" and validate and not fields["full"]:
            raise ValueError("请填写「原图」字段映射")
        selectors = {
            "item": self.edit_sel_item.text().strip(),
            "title": self.edit_sel_title.text().strip(),
            "author": self.edit_sel_author.text().strip(),
            "image": self.edit_sel_thumb.text().strip() or "img",
            "link": self.edit_sel_link.text().strip(),
            "full": self.edit_sel_full.text().strip(),
            "resolution": self.edit_sel_resolution.text().strip(),
            "image_attr": self.edit_sel_attr.text().strip(),
        }
        if kind != "api" and validate and not selectors["item"]:
            raise ValueError("请填写「列表项选择器」")
        mode = str(self.combo_key_mode.currentData() or "none")
        key_name = self.edit_key_name.text().strip()
        if mode != "none" and validate and not key_name:
            raise ValueError("请填写 Key 参数名或 Header 名")
        name = self.edit_name.text().strip()
        if not validate and not name:
            name = "临时网页源"
        url_text = self.edit_url.text().strip()
        if url_text and not re.match(r'^https?://', url_text, re.I):
            # 用户经常只粘贴 example.com/list；自动补协议，少一次报错。
            url_text = 'https://' + url_text
        source = {
            "id": str(self.source.get("id") or ""),
            "name": name,
            "icon": str(self.source.get("icon") or "globe"),
            "kind": kind,
            "url": url_text,
            "api_key": self.edit_key.text().strip(),
            "key_mode": mode,
            "key_name": key_name,
            "key_prefix": self.edit_key_prefix.text(),
            "headers": self._parse_headers(),
            "list_path": self.edit_list_path.text().strip() if kind == "api" else "",
            "fields": fields if kind == "api" else {
                "id": "id", "title": "title", "author": "author",
                "thumb": "thumb", "full": "url", "resolution": "resolution",
            },
            "selectors": selectors,
            "filter_field": (
                self.edit_filter_field.text().strip() if kind == "api" else ""),
            "filter_value": (
                self.edit_filter_value.text().strip() if kind == "api" else ""),
            "count": int(self.spin_count.value()),
            "referer": self.edit_referer.text().strip(),
        }
        return WallpaperEngine.normalize_custom_source(source)

    def _set_auto_busy(self, busy):
        if hasattr(self, "btn_auto_detect"):
            self.btn_auto_detect.setEnabled(not busy)
        self.btn_test.setEnabled(not busy)
        if hasattr(self, "btn_save"):
            self.btn_save.setEnabled(not busy)

    def _auto_detect(self):
        """用当前 HTML（或已登录页面）自动猜选择器，随后直接预览。"""
        if self._detect_thread is not None and self._detect_thread.isRunning():
            return
        kind = str(self.combo_kind.currentData() or "api")
        if kind == "api":
            return
        if not self.edit_url.text().strip():
            self._set_test_status("请先填写网页列表地址", ok=False)
            return
        try:
            source = self._build_source(validate=False)
        except Exception as exc:
            self._set_test_status(f"无法识别：{exc}", ok=False)
            return
        html_text = self._web_html if kind == "web" else ""
        base_url = self._web_url if kind == "web" else ""
        if kind == "web" and not html_text:
            self._set_test_status(
                "请先点「打开网页 / 登录…」并读取当前页面，再自动识别", ok=False)
            return
        self._set_auto_busy(True)
        self._set_test_status(
            "正在读取页面并识别卡片…" if not html_text else "正在识别当前页面…",
            ok=None)
        self._detect_thread = CustomSourceDetectThread(
            source, html_text=html_text, base_url=base_url, page=1)
        _track_custom_source_thread(self._detect_thread)
        self._detect_thread.done.connect(self._on_detect_done)
        self._detect_thread.failed.connect(self._on_detect_failed)
        self._detect_thread.finished.connect(
            lambda: self._set_auto_busy(False))
        self._detect_thread.start()

    def _on_detect_done(self, result, html_text, base_url):
        if self._closing:
            return
        selectors = dict(result.get("selectors") or {})
        self.edit_sel_item.setText(str(selectors.get("item") or ""))
        self.edit_sel_title.setText(str(selectors.get("title") or ""))
        self.edit_sel_thumb.setText(str(selectors.get("image") or "img"))
        self.edit_sel_author.setText(str(selectors.get("author") or ""))
        self.edit_sel_link.setText(str(selectors.get("link") or ""))
        self.edit_sel_full.setText(str(selectors.get("full") or ""))
        self.edit_sel_resolution.setText(
            str(selectors.get("resolution") or ""))
        self.edit_sel_attr.setText(str(selectors.get("image_attr") or ""))
        if (not self.edit_name.text().strip()
                and str(result.get("name") or "").strip()):
            self.edit_name.setText(str(result.get("name") or "").strip())
        if self.spin_count.value() == 24:
            try:
                self.spin_count.setValue(int(result.get("count") or 24))
            except (TypeError, ValueError):
                pass
        self._detected_html = str(html_text or "")
        self._detected_url = str(base_url or "")
        self._detected_input_url = self.edit_url.text().strip()
        matched = int(result.get("matches") or 0)
        try:
            source = self._build_source()
            items = WallpaperEngine.parse_custom_html(
                source, self._detected_html, self._detected_url, count=6)
            self._on_test_done(items)
            self._set_test_status(
                f"已识别 {matched or len(items)} 个卡片，预览成功；确认后点保存",
                ok=True)
        except Exception as exc:
            self._set_test_status(
                f"识别到 {matched} 个卡片，但预览失败：{exc}；可手动调整选择器",
                ok=False)

    def _on_detect_failed(self, error):
        if self._closing:
            return
        self.preview_list.clear()
        self.preview_list.setVisible(False)
        text = str(error or "未知错误")
        if "403" in text:
            text += "；可试「额外请求头」填 Referer: 网页地址，仍有 403 请改用登录网页源"
        self._set_test_status(
            f"自动识别失败：{text}；可手动填写「列表项」选择器再测试", ok=False)


    def _test_source(self):
        if self._test_thread is not None and self._test_thread.isRunning():
            return
        try:
            source = self._build_source()
        except Exception as exc:
            self._set_test_status(f"无法测试：{exc}", ok=False)
            return
        kind = str(source.get("kind") or "api")
        self._stop_preview_thumbs()
        self.preview_list.clear()
        self.preview_list.setVisible(False)
        if (kind == "html" and self._detected_html
                and self.edit_url.text().strip() == self._detected_input_url):
            try:
                items = WallpaperEngine.parse_custom_html(
                    source, self._detected_html, self._detected_url, count=6)
            except Exception as exc:
                self._set_test_status(
                    f"解析失败：{exc}；可点「自动识别」重新生成", ok=False)
                return
            self._on_test_done(items)
            return
        if kind == "web":
            if not self._web_html:
                self._set_test_status(
                    "请先点「打开网页 / 登录…」并读取当前页面", ok=False)
                return
            try:
                items = WallpaperEngine.parse_custom_html(
                    source, self._web_html, self._web_url, count=6)
            except Exception as exc:
                self._set_test_status(
                    f"解析失败：{exc}；可点「自动识别」重新生成", ok=False)
                return
            self._on_test_done(items)
            return
        self.btn_test.setEnabled(False)
        self._set_test_status("正在连接并读取前 6 张…", ok=None)
        self._test_thread = CustomSourceTestThread(source, count=6)
        _track_custom_source_thread(self._test_thread)
        self._test_thread.done.connect(self._on_test_done)
        self._test_thread.failed.connect(self._on_test_failed)
        self._test_thread.finished.connect(
            lambda: self.btn_test.setEnabled(True))
        self._test_thread.start()

    def _set_test_status(self, text, ok=None):
        self.lbl_test_status.setText(text)
        self.lbl_test_status.setToolTip(text)
        color = "#8f9aab"
        if ok is True:
            color = "#4cd7a5"
        elif ok is False:
            color = "#ff6b6b"
        self.lbl_test_status.setStyleSheet(f"color:{color};")

    def _on_test_done(self, items):
        if self._closing:
            return
        items = list(items or [])
        self._stop_preview_thumbs()
        self.preview_list.clear()
        self.preview_list.setVisible(bool(items))
        self._preview_test_count = len(items)
        self._preview_loaded = 0
        self._preview_failed = 0
        base = self._preview_base_url()
        kind = str(self.combo_kind.currentData() or "api")
        for idx, item in enumerate(items):
            if kind == "web" and not item.get("cookie"):
                # 登录态图片直接请求会 403；把浏览器里捕获到的 Cookie 带上
                target = (item.get("full") or item.get("thumb")
                          or self._web_url or base)
                cookie = (str(self._web_cookie or "").strip()
                          or captured_cookie_for(target)
                          or captured_cookie_for(self._web_url or base))
                if cookie:
                    item["cookie"] = cookie
            title = item.get("title") or "未命名"
            author = item.get("author") or ""
            resolution = item.get("resolution") or ""
            extra = " · ".join(x for x in (author, resolution) if x)
            row = QListWidgetItem(title)
            row.setToolTip(
                title + (f"\n{extra}" if extra else "") +
                f"\n{self.preview_list.count() + 1} / {len(items)}")
            self.preview_list.addItem(row)
            thumb = str(item.get("thumb") or item.get("full") or "").strip()
            if not thumb:
                continue
            if base:
                thumb = urljoin(base, thumb)
            request = QNetworkRequest(QUrl(thumb))
            request.setRawHeader(
                b"User-Agent",
                b"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36")
            request.setRawHeader(
                b"Accept", b"image/avif,image/webp,image/*,*/*;q=0.8")
            if item.get("referer"):
                request.setRawHeader(
                    b"Referer", str(item["referer"]).encode("utf-8", "ignore"))
            elif base:
                request.setRawHeader(
                    b"Referer", base.encode("utf-8", "ignore"))
            if item.get("cookie"):
                request.setRawHeader(
                    b"Cookie", str(item["cookie"]).encode("utf-8", "ignore"))
            reply = self._preview_nam.get(request)
            reply.finished.connect(
                lambda r=reply, i=idx: self._on_preview_reply(i, r))
            self._preview_replies.append(reply)

        if not items:
            self._set_test_status(
                "连接成功，但没有解析到图片；可点「自动识别」或检查选择器", ok=False)
        elif self._preview_replies:
            self._set_test_status(
                f"连接成功，返回 {len(items)} 张，正在加载预览图…", ok=True)
        else:
            self._set_test_status(
                f"连接成功，返回 {len(items)} 张（没有缩略图地址）", ok=True)

    def _on_test_failed(self, error):
        if self._closing:
            return
        self.preview_list.clear()
        self.preview_list.setVisible(False)
        text = str(error or "未知错误")
        kind = str(self.combo_kind.currentData() or "api")
        if kind != "api" and ("选择器" in text or "列表项" in text):
            text += "；可点「自动识别」重新生成"
        if "403" in text:
            text += "；可试「额外请求头」填 Referer: 网页地址，仍有 403 请改用登录网页源"
        self._set_test_status(f"连接失败：{text}", ok=False)

    def _save_source(self):
        try:
            source = self._build_source()
        except Exception as exc:
            self._set_test_status(f"保存失败：{exc}", ok=False)
            return
        try:
            self.engine.save_custom_source(source)
        except Exception as exc:
            self._set_test_status(f"保存失败：{exc}", ok=False)
            return
        self.saved_source_id = source["id"]
        self.accept()

    def closeEvent(self, event):
        if self._test_thread is not None and self._test_thread.isRunning():
            self._test_thread.requestInterruption()
        super().closeEvent(event)


class NavButton(QPushButton):
    """侧栏导航按钮：左侧图标/文字，右侧显示分类数量"""

    def __init__(self, text, icon_name, parent=None):
        super().__init__("   " + text, parent)
        self.setObjectName("navBtn")
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(34)
        self.setIcon(ic.icon(icon_name, 17, "#8f9aab", 1.7))
        self.setIconSize(QSize(17, 17))
        self._icon_name = icon_name
        self._count = QLabel("", self)
        self._count.setObjectName("navCount")
        self._count.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._count.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self._count.setFixedHeight(18)
        self._count.hide()

    def set_count(self, value):
        text = "" if value is None else str(value)
        self._count.setText(text)
        if text:
            self._count.show()
        else:
            self._count.hide()
        self._layout_count()

    def set_nav_active(self, active):
        self._count.setStyleSheet(
            "background:transparent;font-size:11px;color:%s;"
            % (C_ACCENT if active else "#5f6b7d")
        )

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._layout_count()

    def _layout_count(self):
        if not hasattr(self, "_count"):
            return
        width = max(14, self._count.sizeHint().width())
        self._count.setGeometry(
            self.width() - 12 - width,
            (self.height() - self._count.height()) // 2,
            width,
            self._count.height(),
        )


class OnlineSourceRow(QWidget):
    """侧栏中常驻展开的在线壁纸来源行，只负责来源切换。"""

    clicked = Signal(str)

    def __init__(self, source_type, title, icon_name, show_category=False, parent=None):
        super().__init__(parent)
        self.source_type = source_type
        self._icon_name = icon_name
        self.setObjectName("sourceRow")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setAttribute(Qt.WA_Hover, True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(34)
        self.setProperty("selected", False)

        h = QHBoxLayout(self)
        h.setContentsMargins(12, 0, 6, 0)
        h.setSpacing(8)

        self.icon_label = QLabel()
        self.icon_label.setFixedSize(17, 17)
        self.icon_label.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        h.addWidget(self.icon_label, 0, Qt.AlignVCenter)

        self.title_label = QLabel(title)
        self.title_label.setObjectName("sourceTitle")
        self.title_label.setToolTip(title)
        self.title_label.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        h.addWidget(self.title_label, 1, Qt.AlignVCenter)

        self.count_label = QLabel("")
        self.count_label.setObjectName("sourceCount")
        self.count_label.setAlignment(Qt.AlignCenter)
        self.count_label.setFixedHeight(18)
        self.count_label.setMinimumWidth(24)
        self.count_label.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.count_label.hide()
        h.addWidget(self.count_label, 0, Qt.AlignVCenter)
        self._count_text = ""

        self.set_selected(False)

    def set_count(self, text):
        self._count_text = text or ""
        self.count_label.setText(self._count_text)
        if self._count_text and self.underMouse():
            self.count_label.show()
        elif not self._count_text:
            self.count_label.hide()

    def enterEvent(self, event):
        if self._count_text:
            self.count_label.show()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.count_label.hide()
        super().leaveEvent(event)

    def set_selected(self, selected):
        selected = bool(selected)
        self.setProperty("selected", selected)
        color = ACCENT.name() if selected else "#8f9aab"
        self.icon_label.setPixmap(ic.icon(self._icon_name, 17, color, 1.7).pixmap(17, 17))
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit(self.source_type)
        super().mouseReleaseEvent(event)


class HoverToolButton(QToolButton):
    """带悬停信号的图标按钮，用于触发分类水滴面板"""

    hover_changed = Signal(bool)

    def enterEvent(self, event):
        self.hover_changed.emit(True)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.hover_changed.emit(False)
        super().leaveEvent(event)


class HoverSurface(QWidget):
    """透明悬停区域：用于顶栏浮动按钮，平时不可见但可接收鼠标"""

    hover_changed = Signal(bool)

    def enterEvent(self, event):
        self.hover_changed.emit(True)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.hover_changed.emit(False)
        super().leaveEvent(event)


class CategoryRail(QFrame):
    """顶栏分类横条：从刷新图标向左逐个展开，每个分类独立成胶囊"""

    picked = Signal(str)

    def __init__(self, categories, current_id, parent=None):
        super().__init__(parent)
        self.setObjectName("categoryRail")
        self._buttons = {}
        self._reveal = 1.0
        self._anim = None

        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(5)
        for cid, name in categories:
            btn = QPushButton(name)
            btn.setObjectName("categoryPill")
            btn.setFixedSize(76, 28)
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda checked=False, c=cid: self.picked.emit(c))
            h.addWidget(btn)
            self._buttons[str(cid)] = btn
        self.set_current(current_id)
        self.adjustSize()

    def set_current(self, cid):
        for key, btn in self._buttons.items():
            btn.setProperty("current", key == str(cid))
            btn.style().unpolish(btn)
            btn.style().polish(btn)
            btn.update()

    def _get_reveal(self):
        return self._reveal

    def _set_reveal(self, value):
        self._reveal = max(0.0, min(1.0, float(value)))
        w = max(1, int(self.width() * self._reveal))
        if self._reveal >= 0.999:
            self.clearMask()
        else:
            self.setMask(QRegion(self.width() - w, 0, w, self.height()))

    reveal = Property(float, _get_reveal, _set_reveal)

    def open_animated(self, final_rect):
        if self._anim is not None:
            self._anim.stop()
        was_visible = self.isVisible()
        self.setGeometry(final_rect)
        if not was_visible:
            self._set_reveal(0.0)
        self.show()
        self.raise_()
        anim = QPropertyAnimation(self, b"reveal", self)
        anim.setDuration(300)
        anim.setStartValue(self._reveal)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim = anim
        anim.start()

    def close_animated(self):
        if not self.isVisible():
            return
        if self._anim is not None:
            self._anim.stop()
        anim = QPropertyAnimation(self, b"reveal", self)
        anim.setDuration(160)
        anim.setStartValue(self._reveal)
        anim.setEndValue(0.0)
        anim.setEasingCurve(QEasingCurve.OutCubic)
        anim.finished.connect(self.hide)
        self._anim = anim
        anim.start()


# ============================================================
# 主窗口
# ============================================================
class VisionNamingError(Exception):
    pass


class VisionNamer:
    """调用 OpenAI 兼容的视觉接口，只返回一个简短中文显示名"""

    @staticmethod
    def _encode_image(path):
        ext = os.path.splitext(path)[1].lower()
        if ext in VIDEO_EXTENSIONS:
            pix = thumb_pixmap(path, 768, 432, 12)
            img = pix.toImage()
        else:
            reader = QImageReader(path)
            reader.setAutoTransform(True)
            img = reader.read()
        if img is None or img.isNull():
            raise VisionNamingError("无法读取图片")
        if max(img.width(), img.height()) > 768:
            img = img.scaled(768, 768, Qt.KeepAspectRatio,
                             Qt.SmoothTransformation)
        buf = QBuffer()
        buf.open(QIODevice.WriteOnly)
        img.save(buf, "JPEG", 82)
        data = bytes(buf.data())
        buf.close()
        if not data:
            raise VisionNamingError("图片压缩失败")
        return base64.b64encode(data).decode("ascii")

    @staticmethod
    def _prompt(cfg, hint=""):
        style = {
            "poetic": "偏诗意，有画面感，但不要堆砌生僻词",
            "minimal": "极简，只保留最核心的主体或氛围",
            "documentary": "偏纪实，写清楚地点、主体或场景",
        }.get(cfg.get("style"), "偏诗意")
        limit = int(cfg.get("max_chars") or 8)
        hint_text = f"\n可参考原标题：{hint}" if hint else ""
        return (
            "你是壁纸命名助手。请根据图片内容，用简体中文生成一个简洁、"
            "有辨识度的壁纸显示名。\n"
            f"风格：{style}。\n"
            f"要求：{limit} 个汉字以内；不要序号、引号、书名号、换行；"
            "不要出现“壁纸”“图片”“高清”等空泛词；不要解释。"
            f"{hint_text}\n"
            '只返回 JSON：{"title":"名称"}'
        )

    @staticmethod
    def _parse_title(text, limit, fallback=""):
        raw = (text or "").strip()
        if raw.startswith("```"):
            raw = re.sub(r"^```[a-zA-Z]*\s*", "", raw)
            raw = re.sub(r"\s*```$", "", raw)
        title = ""
        try:
            data = json.loads(raw)
            if isinstance(data, dict):
                title = str(data.get("title") or data.get("name") or "")
        except Exception:
            match = re.search(r'"title"\s*:\s*"([^"]+)"', raw)
            if match:
                title = match.group(1)
            else:
                title = raw.splitlines()[0] if raw else ""
        title = title.strip().strip('"\'“”‘’`')
        title = re.sub(r"^(标题|名称|壁纸名)\s*[:：]\s*", "", title)
        title = title.replace("壁纸", "").replace("图片", "").strip()
        title = re.sub(r"[\r\n\t]+", " ", title)
        title = re.sub(r"[，。！？、；：,.!?;:]+$", "", title).strip()
        if not title:
            title = (fallback or "").strip()
        return title[:max(1, int(limit))]

    @staticmethod
    def suggest(path, cfg, hint=""):
        base = (cfg.get("base") or "").strip().rstrip("/")
        key = (cfg.get("key") or "").strip()
        model = (cfg.get("model") or "").strip()
        if not base or not key or not model:
            raise VisionNamingError("未配置命名 API")
        url = base if base.endswith("/chat/completions") else base + "/chat/completions"
        b64 = VisionNamer._encode_image(path)
        provider = (cfg.get("provider") or "").lower()
        image_values = ["data:image/jpeg;base64," + b64]
        # 部分国内接口只接受裸 base64，失败后再降级尝试
        if provider == "zhipu":
            image_values.append(b64)
        prompt = VisionNamer._prompt(cfg, hint)
        import urllib.request
        import urllib.error

        last_error = "请求失败"
        for image_value in image_values:
            payload = {
                "model": model,
                "messages": [{
                    "role": "user",
                    "content": [
                        {"type": "image_url",
                         "image_url": {"url": image_value}},
                        {"type": "text", "text": prompt},
                    ],
                }],
                "max_tokens": 64,
                "temperature": 0.7,
            }
            for attempt in range(2):
                req = urllib.request.Request(
                    url,
                    data=json.dumps(payload).encode("utf-8"),
                    headers={
                        "Content-Type": "application/json",
                        "Authorization": f"Bearer {key}",
                    },
                    method="POST")
                try:
                    with urllib.request.urlopen(req, timeout=60) as resp:
                        data = json.loads(resp.read().decode("utf-8", "ignore"))
                    content = data["choices"][0]["message"]["content"]
                    if isinstance(content, list):
                        content = "".join(
                            str(p.get("text") or "") for p in content
                            if isinstance(p, dict))
                    title = VisionNamer._parse_title(
                        str(content), cfg.get("max_chars") or 8,
                        os.path.splitext(os.path.basename(path))[0])
                    if not title:
                        raise VisionNamingError("接口返回名称为空")
                    # 自定义前缀不计入 AI 名称的字数限制
                    prefix = (cfg.get("prefix") or "").strip()
                    return f"{prefix}{title}" if prefix else title
                except urllib.error.HTTPError as exc:
                    try:
                        body = exc.read().decode("utf-8", "ignore")
                    except Exception:
                        body = ""
                    if exc.code == 429 and attempt == 0:
                        time.sleep(2.0)
                        continue
                    if exc.code in (400, 422) and len(image_values) > 1:
                        last_error = "接口不接受当前图片格式"
                        break
                    if exc.code == 401:
                        last_error = "API Key 无效或未授权"
                    elif exc.code == 404:
                        last_error = "接口地址或模型名不正确"
                    elif exc.code == 429:
                        last_error = "请求太频繁，稍后再试"
                    else:
                        last_error = f"接口错误 {exc.code}"
                        detail = body.strip().replace("\n", " ")[:80]
                        if detail:
                            last_error += f"：{detail}"
                    raise VisionNamingError(last_error)
                except VisionNamingError:
                    raise
                except Exception as exc:
                    last_error = str(exc)[:100] or exc.__class__.__name__
                    raise VisionNamingError(last_error)
        raise VisionNamingError(last_error)


class NamingWorker(QThread):
    named = Signal(int, str)
    failed = Signal(int, str)
    progress = Signal(int, int)
    batch_done = Signal(int, int)

    def __init__(self, tasks, cfg):
        super().__init__()
        self.tasks = list(tasks)
        self.cfg = dict(cfg or {})

    def run(self):
        ok = fail = 0
        total = len(self.tasks)
        for pos, (row, path, hint) in enumerate(self.tasks):
            if self.isInterruptionRequested():
                break
            try:
                title = VisionNamer.suggest(path, self.cfg, hint)
            except Exception as exc:
                fail += 1
                self.failed.emit(row, str(exc)[:120])
            else:
                ok += 1
                self.named.emit(row, title)
            self.progress.emit(pos + 1, total)
            if pos + 1 < total and not self.isInterruptionRequested():
                time.sleep(0.15)
        self.batch_done.emit(ok, fail)


class NamingTestWorker(QThread):
    done = Signal(str)
    failed = Signal(str)

    def __init__(self, path, cfg):
        super().__init__()
        self.path = path
        self.cfg = dict(cfg or {})

    def run(self):
        try:
            self.done.emit(VisionNamer.suggest(self.path, self.cfg))
        except Exception as exc:
            self.failed.emit(str(exc)[:160])


class BatchNamingDialog(QDialog):
    """批量生成/编辑壁纸显示名，不改真实文件"""

    def __init__(self, main):
        super().__init__(main)
        self.main = main
        self.engine = main.engine
        self.paths = list(self.engine.all_images)
        self._worker = None
        self._undo = None
        self.setWindowTitle("批量命名壁纸")
        self.setModal(True)
        self.resize(820, 640)
        self.setMinimumSize(720, 520)
        self.setStyleSheet(main._style())

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 14)
        root.setSpacing(10)

        title = QLabel("批量命名壁纸")
        title.setObjectName("settingsPageTitle")
        root.addWidget(title)
        hint = QLabel("只修改朝暮里的显示名，不改文件名、不改在线来源标题。"
                      "生成后可在表格里手动修改，再应用。")
        hint.setObjectName("setSub")
        hint.setWordWrap(True)
        root.addWidget(hint)

        self.api_state = QLabel("")
        self.api_state.setObjectName("setSub")
        root.addWidget(self.api_state)

        self.table = QTableWidget(0, 5)
        self.table.setObjectName("namingTable")
        self.table.setHorizontalHeaderLabels(
            ["选择", "预览", "当前显示名", "新名称", "状态"])
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        self.table.setIconSize(QSize(68, 42))
        self.table.setSelectionMode(QTableWidget.NoSelection)
        self.table.setColumnWidth(0, 44)
        self.table.setColumnWidth(1, 82)
        self.table.setColumnWidth(2, 220)
        self.table.setColumnWidth(3, 260)
        self.table.setColumnWidth(4, 110)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Fixed)
        header.setSectionResizeMode(1, QHeaderView.Fixed)
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        header.setSectionResizeMode(3, QHeaderView.Stretch)
        header.setSectionResizeMode(4, QHeaderView.Fixed)
        root.addWidget(self.table, 1)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.btn_select_all = QPushButton("全选")
        self.btn_select_none = QPushButton("全不选")
        self.btn_generate = QPushButton("生成建议")
        self.btn_apply = QPushButton("应用选中")
        self.btn_undo = QPushButton("撤销上次")
        for btn in (self.btn_select_all, self.btn_select_none,
                    self.btn_generate, self.btn_undo):
            btn.setObjectName("setGhost")
            btn.setCursor(Qt.PointingHandCursor)
        self.btn_apply.setObjectName("setPrimary")
        self.btn_apply.setCursor(Qt.PointingHandCursor)
        row.addWidget(self.btn_select_all)
        row.addWidget(self.btn_select_none)
        row.addWidget(self.btn_generate)
        row.addWidget(self.btn_apply)
        row.addWidget(self.btn_undo)
        row.addStretch(1)
        btn_close = QPushButton("关闭")
        btn_close.setObjectName("setGhost")
        btn_close.setCursor(Qt.PointingHandCursor)
        btn_close.clicked.connect(self.close)
        row.addWidget(btn_close)
        root.addLayout(row)

        self.status = QLabel("")
        self.status.setObjectName("setSub")
        root.addWidget(self.status)

        self.btn_select_all.clicked.connect(lambda: self._set_all_checked(True))
        self.btn_select_none.clicked.connect(lambda: self._set_all_checked(False))
        self.btn_generate.clicked.connect(self._generate)
        self.btn_apply.clicked.connect(self._apply)
        self.btn_undo.clicked.connect(self._undo_last)

        self._populate()
        self._update_buttons()

    def _api_cfg(self):
        return {
            "provider": self.engine.naming_provider,
            "base": self.engine.naming_api_base,
            "key": self.engine.naming_api_key,
            "model": self.engine.naming_api_model,
            "style": self.engine.naming_style,
            "max_chars": self.engine.naming_max_chars,
            "prefix": (self.engine.naming_prefix or "").strip(),
        }

    def _populate(self):
        self.table.setRowCount(0)
        for row, path in enumerate(self.paths):
            self.table.insertRow(row)
            self.table.setRowHeight(row, 54)
            check = QTableWidgetItem()
            check.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
            locked = self.engine.is_name_locked(path)
            check.setCheckState(Qt.Unchecked if locked else Qt.Checked)
            check.setData(Qt.UserRole, path)
            self.table.setItem(row, 0, check)

            thumb = QTableWidgetItem()
            pix = thumb_pixmap(path, 68, 42, 8)
            if not pix.isNull():
                thumb.setIcon(QIcon(pix))
            thumb.setFlags(Qt.ItemIsEnabled)
            self.table.setItem(row, 1, thumb)

            current = self.engine.display_name(path)
            cur = QTableWidgetItem(current)
            cur.setFlags(Qt.ItemIsEnabled)
            cur.setToolTip(os.path.basename(path))
            self.table.setItem(row, 2, cur)

            new = QTableWidgetItem("")
            new.setFlags(Qt.ItemIsEnabled | Qt.ItemIsEditable)
            new.setData(Qt.UserRole, path)
            new.setToolTip("可直接修改；留空则不应用")
            self.table.setItem(row, 3, new)

            state = QTableWidgetItem("手动保留" if locked else "待生成")
            if locked:
                state.setToolTip("已手动确认过显示名，默认不参与生成")
            state.setFlags(Qt.ItemIsEnabled)
            self.table.setItem(row, 4, state)

        if not self.paths:
            self.status.setText("壁纸库为空，先扫描一个壁纸文件夹。")
        else:
            self.status.setText(f"共 {len(self.paths)} 张壁纸")
        has_key = bool((self.engine.naming_api_key or "").strip())
        if has_key:
            self.api_state.setText(
                f"命名接口：{self.engine.naming_api_model} · "
                f"输出 {self.engine.naming_max_chars} 字以内中文名")
        else:
            self.api_state.setText(
                "未配置命名 API：可先在设置里填写，或直接在“新名称”列手动输入。")

    def _update_buttons(self):
        running = self._worker is not None and self._worker.isRunning()
        has_rows = bool(self.paths)
        has_key = bool((self.engine.naming_api_key or "").strip())
        self.btn_generate.setEnabled(has_rows and has_key and not running)
        self.btn_apply.setEnabled(has_rows and not running)
        self.btn_undo.setEnabled(self._undo is not None and not running)
        self.btn_select_all.setEnabled(has_rows and not running)
        self.btn_select_none.setEnabled(has_rows and not running)

    def _set_all_checked(self, checked):
        state = Qt.Checked if checked else Qt.Unchecked
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item is None:
                continue
            if checked and self.engine.is_name_locked(
                    str(item.data(Qt.UserRole) or "")):
                continue  # 手动确认过的名称不参与批量生成
            item.setCheckState(state)

    def _checked_rows(self):
        rows = []
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item is not None and item.checkState() == Qt.Checked:
                rows.append(row)
        return rows

    def _generate(self):
        if self._worker is not None and self._worker.isRunning():
            return
        if not (self.engine.naming_api_key or "").strip():
            QMessageBox.information(
                self, "未配置 API",
                "请先在 设置 → 命名与整理 填写 API 地址、Key 和模型。")
            return
        rows = self._checked_rows()
        if not rows:
            self.status.setText("请先勾选要生成的壁纸。")
            return
        tasks = []
        for row in rows:
            item = self.table.item(row, 3)
            path = str(item.data(Qt.UserRole) or "") if item is not None else ""
            if not path:
                path = self.paths[row]
            hint = self.engine.display_name(path)
            if hint == os.path.basename(path):
                hint = ""
            tasks.append((row, path, hint))
            state = self.table.item(row, 4)
            if state is not None:
                state.setText("生成中…")
        self.status.setText(f"正在生成 {len(tasks)} 张…")
        self._worker = NamingWorker(tasks, self._api_cfg())
        self._worker.named.connect(self._on_named)
        self._worker.failed.connect(self._on_failed)
        self._worker.progress.connect(self._on_progress)
        self._worker.batch_done.connect(self._on_batch_done)
        self._worker.finished.connect(self._on_worker_finished)
        self._update_buttons()
        self._worker.start()

    def _on_named(self, row, title):
        item = self.table.item(row, 3)
        if item is not None:
            item.setText(title)
        state = self.table.item(row, 4)
        if state is not None:
            state.setText("已生成")

    def _on_failed(self, row, reason):
        state = self.table.item(row, 4)
        if state is not None:
            state.setText("失败")
            state.setToolTip(reason)
        self.status.setText(f"第 {row + 1} 张失败：{reason}")

    def _on_progress(self, done, total):
        self.status.setText(f"正在生成 {done}/{total}…")

    def _on_batch_done(self, ok, fail):
        self.status.setText(f"生成完成：成功 {ok}，失败 {fail}。可修改新名称后应用。")

    def _on_worker_finished(self):
        self._worker = None
        self._update_buttons()

    def _apply(self):
        rows = self._checked_rows()
        if not rows:
            self.status.setText("请先勾选要应用的壁纸。")
            return
        before = {}
        applied = 0
        for row in rows:
            new_item = self.table.item(row, 3)
            if new_item is None:
                continue
            name = new_item.text().strip()
            if not name:
                continue
            path = str(new_item.data(Qt.UserRole) or "") or self.paths[row]
            before[path] = (self.engine.display_names.get(path),
                            self.engine.is_name_locked(path))
            max_chars = max(4, int(self.engine.naming_max_chars or 8))
            # 自定义前缀不占用 AI 名称的字数额度
            max_chars += len((self.engine.naming_prefix or "").strip())
            # 批量应用属于用户确认，写入后锁定，后续自动命名不再覆盖
            self.engine.set_display_name(path, name[:max_chars],
                                         lock=True, save=False)
            applied += 1
        if not applied:
            self.status.setText("没有可应用的新名称。")
            return
        self.engine.save_config()
        self._undo = before
        self.status.setText(f"已应用 {applied} 张壁纸的显示名。")
        self.main._refresh_thumbnails()
        self._update_buttons()

    def _undo_last(self):
        if not self._undo:
            return
        for path, (old, locked) in self._undo.items():
            if old is None:
                self.engine.display_names.pop(path, None)
            else:
                self.engine.display_names[path] = old
            if locked:
                self.engine.naming_locked.add(path)
            else:
                self.engine.naming_locked.discard(path)
        self.engine.save_config()
        self._undo = None
        self.main._refresh_thumbnails()
        self.status.setText("已撤销上一次应用。")
        self._update_buttons()

    def closeEvent(self, event):
        if self._worker is not None and self._worker.isRunning():
            self._worker.requestInterruption()
            self._worker.wait(1200)
        super().closeEvent(event)


class TagManagerDialog(QDialog):
    """标签集中管理：改色、重命名、删除"""

    def __init__(self, main):
        super().__init__(main)
        self.main = main
        self.engine = main.engine
        self.setWindowTitle("标签管理")
        self.setModal(True)
        self.resize(390, 380)
        self.setMinimumSize(340, 320)
        self.setStyleSheet(main._style())

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 14)
        root.setSpacing(10)

        title = QLabel("标签管理")
        title.setObjectName("settingsPageTitle")
        root.addWidget(title)
        hint = QLabel("每个标签最多 6 个字符（不含 #）；颜色只影响「标签页」显示")
        hint.setObjectName("setSub")
        root.addWidget(hint)

        self.list = QListWidget()
        self.list.setObjectName("folderList")
        self.list.setMinimumHeight(220)
        self.list.itemSelectionChanged.connect(self._update_buttons)
        self.list.itemDoubleClicked.connect(lambda _i: self._rename())
        root.addWidget(self.list, 1)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.btn_color = QPushButton("换颜色…")
        self.btn_color.setObjectName("setGhost")
        self.btn_color.setCursor(Qt.PointingHandCursor)
        self.btn_color.clicked.connect(self._pick_color)
        self.btn_rename = QPushButton("重命名…")
        self.btn_rename.setObjectName("setGhost")
        self.btn_rename.setCursor(Qt.PointingHandCursor)
        self.btn_rename.clicked.connect(self._rename)
        self.btn_delete = QPushButton("删除")
        self.btn_delete.setObjectName("setGhost")
        self.btn_delete.setCursor(Qt.PointingHandCursor)
        self.btn_delete.clicked.connect(self._delete)
        row.addWidget(self.btn_color)
        row.addWidget(self.btn_rename)
        row.addWidget(self.btn_delete)
        row.addStretch(1)
        btn_done = QPushButton("完成")
        btn_done.setObjectName("setPrimary")
        btn_done.setCursor(Qt.PointingHandCursor)
        btn_done.clicked.connect(self.accept)
        row.addWidget(btn_done)
        root.addLayout(row)

        self.refresh()

    def _default_color(self):
        return "#2f6fed" if getattr(self.main, "light", False) else "#6f9bff"

    def _swatch_icon(self, color):
        pix = QPixmap(14, 14)
        pix.fill(Qt.transparent)
        p = QPainter(pix)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(color))
        p.drawRoundedRect(QRectF(0, 0, 14, 14), 4, 4)
        p.end()
        return QIcon(pix)

    def _selected_tag(self):
        item = self.list.currentItem()
        if item is None:
            return ""
        return str(item.data(Qt.UserRole) or "")

    def _update_buttons(self):
        on = bool(self._selected_tag())
        self.btn_color.setEnabled(on)
        self.btn_rename.setEnabled(on)
        self.btn_delete.setEnabled(on)

    def refresh(self, select_tag=""):
        keep = select_tag or self._selected_tag()
        self.list.clear()
        tags = self.engine.get_all_tags()
        if not tags:
            item = QListWidgetItem("暂无标签，右键壁纸添加")
            item.setFlags(Qt.NoItemFlags)
            self.list.addItem(item)
            self._update_buttons()
            return
        for tag in tags:
            count = len(self.engine.get_images_by_tag(tag))
            color = self.engine.get_tag_color(tag, self._default_color())
            item = QListWidgetItem(f"#{tag}      {count} 张")
            item.setData(Qt.UserRole, tag)
            item.setForeground(QColor(color))
            item.setIcon(self._swatch_icon(color))
            self.list.addItem(item)
            if tag == keep:
                self.list.setCurrentItem(item)
        if self.list.currentItem() is None:
            self.list.setCurrentRow(0)
        self._update_buttons()

    def _sync_main(self):
        self.main._refresh_tag_list()
        if self.main.current_view == "tag":
            self.main._refresh_thumbnails()

    def _pick_color(self):
        tag = self._selected_tag()
        if not tag:
            return
        current = QColor(self.engine.get_tag_color(tag, self._default_color()))
        color = QColorDialog.getColor(current, self, f"选择「{tag}」的颜色")
        if not color.isValid():
            return
        self.engine.set_tag_color(tag, color.name())
        self._sync_main()
        self.refresh(select_tag=tag)

    def _rename(self):
        tag = self._selected_tag()
        if not tag:
            return
        new, ok = QInputDialog.getText(
            self, "重命名标签", "新名称（最多 6 个字符，不含 #）", text=tag)
        if not ok:
            return
        new = new.strip().lstrip("#").strip()
        if len(new) > WallpaperEngine.TAG_MAX_LEN:
            QMessageBox.warning(
                self, "标签过长",
                f"每个标签最多 {WallpaperEngine.TAG_MAX_LEN} 个字符（不含 #）")
            return
        new = self.engine.clean_tag(new)
        if not new or new == tag:
            return
        was_current = (self.main.current_view == "tag"
                       and self.main.current_tag == tag)
        self.engine.rename_tag(tag, new)
        self.main._refresh_tag_list()
        if was_current:
            self.main._on_tag_chip_clicked(new)
        self.refresh(select_tag=new)

    def _delete(self):
        tag = self._selected_tag()
        if not tag:
            return
        if QMessageBox.question(
                self, "删除标签",
                f"从所有壁纸中删除「{tag}」？") != QMessageBox.Yes:
            return
        was_current = (self.main.current_view == "tag"
                       and self.main.current_tag == tag)
        self.engine.delete_tag(tag)
        if was_current:
            self.main._switch_view("all")
        else:
            self._sync_main()
        self.refresh()


class TitleBar(QWidget):
    """自绘标题栏：应用图标 + 标题 + 侧栏开关 + 最小化 / 最大化 / 关闭。
    拖动与缩放交给系统（nativeEvent 返回 HTCAPTION / 边缘命中码），
    这样贴边吸附、双击最大化等原生手感都保留。"""

    HEIGHT = 34

    def __init__(self, window):
        super().__init__(window)
        self.win = window
        self.setObjectName("titleBar")
        self.setFixedHeight(self.HEIGHT)
        self.setAttribute(Qt.WA_StyledBackground, True)

        h = QHBoxLayout(self)
        h.setContentsMargins(12, 0, 0, 0)
        h.setSpacing(9)

        self.logo = QLabel()
        self.logo.setObjectName("titleLogo")
        self.logo.setFixedSize(16, 16)
        self.logo.setScaledContents(True)
        self.logo.setPixmap(ic.logo_pixmap(16))
        h.addWidget(self.logo, 0, Qt.AlignVCenter)

        self.title = QLabel("朝暮 Paperly")
        self.title.setObjectName("titleText")
        h.addWidget(self.title, 0, Qt.AlignVCenter)

        # 侧栏开关紧跟标题右侧，与标题栏同一条视觉基线
        self.btn_sidebar = QToolButton()
        self.btn_sidebar.setObjectName("tbSide")
        self.btn_sidebar.setIconSize(QSize(15, 15))
        self.btn_sidebar.setFixedSize(26, 26)
        self.btn_sidebar.setCursor(Qt.PointingHandCursor)
        self.btn_sidebar.setFocusPolicy(Qt.NoFocus)
        self.btn_sidebar.clicked.connect(window._toggle_sidebar)
        h.addWidget(self.btn_sidebar, 0, Qt.AlignVCenter)

        h.addStretch(1)

        self.btn_min = self._win_btn("win-min", "最小化")
        self.btn_max = self._win_btn("win-max", "最大化")
        self.btn_close = self._win_btn("win-close", "关闭")
        self.btn_close.setObjectName("tbClose")
        self.btn_min.clicked.connect(window.showMinimized)
        self.btn_max.clicked.connect(window._toggle_maximize)
        self.btn_close.clicked.connect(window.close)
        for btn in (self.btn_min, self.btn_max, self.btn_close):
            h.addWidget(btn)

    def _win_btn(self, icon_name, tip):
        btn = QToolButton()
        btn.setObjectName("tbBtn")
        btn.setIconSize(QSize(14, 14))
        btn.setFixedSize(46, self.HEIGHT)
        btn.setCursor(Qt.ArrowCursor)
        btn.setFocusPolicy(Qt.NoFocus)
        btn.setToolTip(tip)
        btn.setProperty("baseIcon", icon_name)
        btn.setProperty("iconName", icon_name)
        return btn

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.win._toggle_maximize()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


class MainWindow(QMainWindow):
    """朝暮 Paperly 主窗口"""

    current_view = "all"
    current_tag = None
    online_source = "360:9"
    _online_page = 0
    display_mode = 0

    def __init__(self):
        super().__init__()
        self.engine = WallpaperEngine()
        self.engine.scan_images()
        self.video_engine = VideoWallpaperEngine()
        warmup_workerw_async()
        self.video_engine.set_pause_on_fullscreen(self.engine.pause_video_fullscreen)
        self.video_engine.stateChanged.connect(self._on_video_state_changed)
        self._vthumbs = vt.VideoThumbQueue(self)
        self._vthumbs.ready.connect(self._on_video_thumb_ready)
        self._thumb_service = ts.ThumbnailService(self, workers=4)
        self._thumb_service.ready.connect(self._on_thumb_service_ready)
        self._thumb_request_gen = -1
        self._thumb_cards = {}
        self._card_pool = {}
        self._bg_loader = BackgroundThread(self)
        self._bg_loader.loaded.connect(self._on_bg_loaded)
        self._bg_loader.failed.connect(self._on_bg_failed)
        self._bg_loader.start()
        self._bg_request_gen = 0
        self._bg_pending_path = ""
        self._bg_pending_mtime = 0
        self._bg_source_path = None
        self._bg_source_mtime = 0
        self._bg_source_pix = None
        self._bg_source_preview = False
        self._apply_thread = WallpaperApplyThread(self)
        self._apply_thread.applied.connect(self._on_wallpaper_applied)
        self._apply_thread.start()
        self._prepare_thread = DesktopPrepareThread(self)
        self._prepare_thread.start()
        self._apply_request_gen = 0
        self._prep_timer = QTimer(self)
        self._prep_timer.setSingleShot(True)
        self._prep_timer.timeout.connect(self._prepare_current_desktop)

        self._last_360_cid = "9"
        if self.online_source.startswith("360:"):
            self._last_360_cid = self.online_source.split(":", 1)[1] or "9"
        self._source_rows = {}
        self.source_list = None

        self.current_preview_path = None
        self._thumb_widgets = []
        self._online_cards = []
        self._selected_card = None
        self._online_loader = None
        self._thumb_loader = None
        self._downloader = None
        self._online_count = None

        self.setWindowTitle("朝暮 Paperly")
        self.setMinimumSize(980, 640)
        self.resize(1280, 820)
        self.setWindowIcon(app_icon())
        # 自绘标题栏：去掉系统边框，按钮才能放进标题栏里
        self.setWindowFlag(Qt.FramelessWindowHint, True)
        self.setAttribute(Qt.WA_StyledBackground, True)
        # 窗口背景透明，由 WindowBackground 按圆角裁切绘制，四角才会露出桌面
        self.setAttribute(Qt.WA_TranslucentBackground, True)

        self._build_ui()
        self.light = bool(getattr(self.engine, 'light_theme', False))
        self._sync_bg_layer_theme()
        self.setStyleSheet(self._style())
        self._reload_window_bg()
        self._apply_titlebar_theme()
        self._build_tray()
        self._build_timer()
        self._install_shortcuts()
        # 启动默认进入「全部壁纸」，在线来源仍常驻在壁纸源区，随时可切换
        self._switch_view("all")
        self._fit_to_screen()
        smoke_source = os.environ.get("PAPERLY_SMOKE_SOURCE", "").strip()
        if smoke_source:
            QTimer.singleShot(300, lambda: self._set_online_source(smoke_source))

        if self.engine.auto_rotate:
            self.rotate_timer.start()
            self._set_play_state(True)

        QTimer.singleShot(60, self._apply_dark_titlebar)
        QTimer.singleShot(1200, self._restore_last_video)
        QTimer.singleShot(1500, self._prefetch_online)
        QTimer.singleShot(1800, self._prewarm_local_thumbs)
        QTimer.singleShot(3200, self._prebuild_local_cards)
        QTimer.singleShot(2600, self._prepare_current_desktop)
        QTimer.singleShot(220, self.video_engine.refresh_status)

    def _restore_last_video(self):
        """启动时按设置恢复上次的动态壁纸"""
        if not self.engine.restore_video_on_start:
            return
        path = self.engine.last_video
        if not path or not os.path.isfile(path):
            return
        if self.video_engine.is_playing():
            # 宿主可能已经在主程序上次退出后继续播放
            self._on_video_state_changed(self.video_engine.status())
            return
        if self.video_engine.play_video(path):
            self._set_current_text("动态壁纸", self.engine.display_name(path))
            self._set_video_pause_action(False)

    def _on_video_state_changed(self, state):
        """同步宿主/本地播放器的真实状态到界面和托盘。"""
        if not state:
            return
        path = state.get("path") or self.video_engine.current_video or ""
        if not path:
            return
        name = self.engine.display_name(path)
        if not state.get("playing"):
            return
        if state.get("paused_by_policy") or state.get("paused"):
            self._set_current_text("动态壁纸 · 已暂停", name)
            self._set_video_pause_action(True)
        else:
            self._set_current_text("动态壁纸", name)
            self._set_video_pause_action(False)

    def _prefetch_online(self):
        """启动后悄悄预取一次在线列表，进「在线壁纸」就不用干等"""
        # 即使用户停在 360，也先把必应列表缓存暖起来，首次切到必应不必干等
        def warm_bing():
            try:
                WallpaperEngine.fetch_bing_list(count=32)
            except Exception:
                pass

        threading.Thread(target=warm_bing, daemon=True).start()

        def warm_extra():
            key = (self.engine.pixabay_api_key or '').strip()
            if key:
                try:
                    WallpaperEngine.fetch_pixabay_list(key, count=24)
                except Exception:
                    pass

        threading.Thread(target=warm_extra, daemon=True).start()

        if self.current_view == "online":
            return
        if not self.online_source.startswith("360:"):
            return
        cid = self.online_source.split(":", 1)[1]

        def work():
            try:
                WallpaperEngine.fetch_360_list(
                    cid=cid, start=0, count=OnlineLoader.PAGE_SIZE)
            except Exception:
                pass

        threading.Thread(target=work, daemon=True).start()

    # ---------- 构建界面 ----------

    def _build_ui(self):
        central = WindowBackground()
        central.setObjectName("root")
        self.bg_layer = central
        self.setCentralWidget(central)

        outer = QVBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.titlebar = TitleBar(self)
        outer.addWidget(self.titlebar)

        body = QWidget()
        body.setObjectName("bodyWrap")
        body.setAttribute(Qt.WA_StyledBackground, True)
        outer.addWidget(body, 1)

        root = QHBoxLayout(body)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.sidebar = self._build_sidebar()
        root.addWidget(self.sidebar)
        root.addWidget(self._build_content(), 1)

    def _section_label(self, text):
        lb = QLabel(text)
        lb.setObjectName("sectionLabel")
        f = QFont()
        f.setFamilies(["HarmonyOS Sans SC", "Microsoft YaHei UI"])
        f.setPixelSize(12)
        f.setWeight(QFont.Weight.DemiBold)
        f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 0.6)
        lb.setFont(f)
        lb.setContentsMargins(2, 0, 0, 0)
        return lb

    def _nav_btn(self, text, icon_name, key):
        btn = NavButton(text, icon_name)
        btn.clicked.connect(lambda: self._switch_view(key))
        return btn

    def _ghost_btn(self, icon_name, tip):
        btn = QToolButton()
        btn.setObjectName("ghostBtn")
        btn.setIcon(ic.icon(icon_name, 15, "#8f9aab", 1.8))
        btn.setIconSize(QSize(15, 15))
        btn.setFixedSize(26, 26)
        btn.setToolTip(tip)
        btn.setCursor(Qt.PointingHandCursor)
        return btn

    def _icon_btn(self, icon_name, tip, checkable=False):
        btn = QToolButton()
        btn.setObjectName("iconBtn")
        btn.setIcon(ic.icon(icon_name, 17, "#aab4c3", 1.8))
        btn.setIconSize(QSize(17, 17))
        btn.setFixedSize(36, 36)
        btn.setToolTip(tip)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setCheckable(checkable)
        return btn

    def _build_sidebar(self):
        side = QWidget()
        side.setObjectName("sideBar")
        side.setAttribute(Qt.WA_StyledBackground, True)
        side.setFixedWidth(236)

        v = QVBoxLayout(side)
        v.setContentsMargins(14, 12, 0, 14)
        v.setSpacing(0)

        # 顶部导航保持左右内边距
        nav_box = QWidget()
        nav_box.setObjectName("sideNavBox")
        nav = QVBoxLayout(nav_box)
        nav.setContentsMargins(0, 0, 14, 0)
        nav.setSpacing(0)

        nav.addWidget(self._section_label("壁纸库"))
        nav.addSpacing(4)

        self.view_all = self._nav_btn("全部壁纸", "grid", "all")
        self.view_static = self._nav_btn("静态壁纸", "image", "static")
        self.view_dynamic = self._nav_btn("动态壁纸", "film", "dynamic")
        self.view_downloads = self._nav_btn("下载壁纸", "download", "downloads")
        self.view_fav = self._nav_btn("收藏", "star", "fav")
        self.view_all.setChecked(True)
        for b in (self.view_all, self.view_static, self.view_dynamic,
                  self.view_downloads, self.view_fav):
            nav.addWidget(b)
            nav.addSpacing(2)

        nav.addSpacing(10)

        # 壁纸源只保留在线来源，下载壁纸已归入上方壁纸库
        nav.addWidget(self._section_label("壁纸源"))
        nav.addSpacing(4)
        v.addWidget(nav_box)

        # 在线来源直接作为壁纸源下的选项：360 壁纸、必应每日壁纸和翻页/刷新
        # 该区域单独占满侧栏右侧，让来源列表滚动条能贴边
        self._source_counts = {}
        self._source_plus = set()
        self._init_source_counts()
        self.online_tools = self._build_online_tools()
        v.addWidget(self.online_tools)

        # 标签、当前背景与底部工具栏恢复右侧内边距
        bottom_box = QWidget()
        bottom_box.setObjectName("sideBottomBox")
        bottom = QVBoxLayout(bottom_box)
        bottom.setContentsMargins(0, 0, 14, 0)
        bottom.setSpacing(0)

        bottom.addSpacing(10)

        # 标签页：标签区自带管理入口，所有标签操作集中在这里
        tag_head = QHBoxLayout()
        tag_head.setContentsMargins(0, 0, 0, 0)
        tag_head.setSpacing(4)
        tag_head.addWidget(self._section_label("标签页"), 1)
        self.btn_tag_manage = QToolButton()
        self.btn_tag_manage.setObjectName("tagManageBtn")
        self.btn_tag_manage.setCursor(Qt.PointingHandCursor)
        self.btn_tag_manage.setIcon(ic.icon("settings", 14, "#7f8b9d", 1.7))
        self.btn_tag_manage.setIconSize(QSize(14, 14))
        self.btn_tag_manage.setFixedSize(20, 20)
        self.btn_tag_manage.setToolTip("管理标签与颜色")
        self.btn_tag_manage.clicked.connect(self._open_tag_manager)
        tag_head.addWidget(self.btn_tag_manage)
        bottom.addLayout(tag_head)
        bottom.addSpacing(4)
        self.tag_scroll = QScrollArea()
        self.tag_scroll.setObjectName("tagScroll")
        self.tag_scroll.setFrameShape(QFrame.NoFrame)
        self.tag_scroll.setWidgetResizable(True)
        self.tag_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.tag_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.tag_scroll.setMinimumHeight(80)
        self.tag_scroll.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.tag_scroll.setToolTip("右键壁纸可以添加标签")
        self.tag_container = FlowContainer(
            h_spacing=6, v_spacing=6, align="left")
        self.tag_flow = self.tag_container.flow
        self.tag_scroll.setWidget(self.tag_container)
        bottom.addWidget(self.tag_scroll, 1)

        bottom.addSpacing(6)
        self.bg_showcase = ShowcaseCard()
        self.bg_showcase.clicked.connect(self._open_large)
        bottom.addWidget(self.bg_showcase)

        bottom.addSpacing(4)

        foot_line = QFrame()
        foot_line.setObjectName("sideDivider")
        foot_line.setFixedHeight(1)
        bottom.addWidget(foot_line)
        bottom.addSpacing(4)

        bottom_row = QHBoxLayout()
        bottom_row.setContentsMargins(0, 0, 0, 0)
        bottom_row.setSpacing(8)

        self.btn_settings = SettingsButton("设置  (Ctrl+,)")
        self.btn_settings.clicked.connect(
            lambda checked=False: self._open_settings(toggle=True))
        bottom_row.addWidget(self.btn_settings, 0, Qt.AlignVCenter)

        self.stats_label = ElidedLabel("")
        self.stats_label.setObjectName("statusLabel")
        bottom_row.addWidget(self.stats_label, 1)

        # 黑白页风格切换：新拟态昼 / 夜开关（像素太阳 / 月亮 + 粒子动画）
        self.theme_switch = PixelThemeToggle(0 if self.engine.light_theme else 1)
        self.theme_switch.setToolTip("昼 / 夜 主题切换")
        self.theme_switch.changed.connect(self._on_theme_switch)
        bottom_row.addWidget(self.theme_switch, 0, Qt.AlignVCenter)

        bottom.addLayout(bottom_row)
        v.addWidget(bottom_box, 1)

        self._refresh_tag_list()
        return side

    def _all_online_sources(self):
        """内置来源 + 用户自定义来源，统一成侧栏可用的描述。"""
        sources = [dict(item) for item in ONLINE_SOURCES]
        for source in getattr(self.engine, "custom_sources", []) or []:
            try:
                source_id = str(source.get("id") or "").strip()
                if not source_id:
                    continue
                sources.append({
                    "key": source_id,
                    "title": str(source.get("name") or "自定义源")[:18],
                    "icon": str(source.get("icon") or "globe"),
                    "categories": False,
                    "page_size": int(source.get("count") or 24),
                    "custom": True,
                })
            except Exception:
                continue
        return sources

    def _online_source_meta(self, key):
        base = str(key or "").split(":", 1)[0]
        for source in self._all_online_sources():
            if source.get("key") == base:
                return source
        return None

    def _rebuild_source_rows(self):
        """自定义源增删后重建侧栏来源行，不重启应用。"""
        layout = getattr(self, "source_layout", None)
        if layout is None:
            return
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._source_rows = {}
        for source in self._all_online_sources():
            source_type = source["key"]
            row = OnlineSourceRow(
                source_type, source["title"], source["icon"],
                source.get("categories", False))
            row.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            row.clicked.connect(self._on_source_row_clicked)
            layout.addWidget(row)
            self._source_rows[source_type] = row
        layout.addStretch(1)
        self._refresh_source_list()

    def _reload_custom_sources(self):
        """设置里添加/编辑/删除自定义源后，同步侧栏和当前在线页。"""
        valid = {str(s.get("id")) for s in
                 (getattr(self.engine, "custom_sources", []) or [])}
        base = self.online_source.split(":", 1)[0]
        was_custom = base.startswith("custom_")
        if was_custom and base not in valid:
            self.online_source = "360:9"
            base = "360"
            was_custom = False
        self._init_source_counts()
        self._rebuild_source_rows()
        if self.current_view == "online" and (was_custom or self.online_source.startswith("360:")):
            self._load_online_wallpapers(force=True)

    def _build_online_tools(self):
        """在线来源选项：与下载壁纸并列，常驻显示在壁纸源区域。"""
        wrap = QWidget()
        wrap.setObjectName("onlineToolsWrap")
        outer = QHBoxLayout(wrap)
        outer.setContentsMargins(0, 2, 0, 0)
        outer.setSpacing(0)

        panel = QWidget()
        panel.setObjectName("onlineTools")
        panel.setAttribute(Qt.WA_StyledBackground, True)

        v = QVBoxLayout(panel)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(6)

        # 来源列表常驻展开：不点下拉就能看到；最多同屏 3 条，超出用滚轮翻看
        self.source_list = QScrollArea()
        self.source_list.setObjectName("sourceList")
        self.source_list.setWidgetResizable(True)
        self.source_list.setFrameShape(QFrame.NoFrame)
        self.source_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.source_list.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.source_list.setFocusPolicy(Qt.NoFocus)
        self.source_list.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.source_box = QWidget()
        self.source_box.setObjectName("sourceListBox")
        self.source_box.setAttribute(Qt.WA_StyledBackground, True)
        self.source_layout = QVBoxLayout(self.source_box)
        self.source_layout.setContentsMargins(0, 0, 0, 0)
        self.source_layout.setSpacing(2)
        self.source_list.setWidget(self.source_box)
        self._rebuild_source_rows()
        v.addWidget(self.source_list)

        outer.addWidget(panel)
        return wrap

    def _build_content(self):
        wrap = QWidget()
        wrap.setObjectName("contentWrap")
        v = QVBoxLayout(wrap)
        # 顶栏不再占高度：壁纸网格直接从上方开始，操作按钮浮在最上层
        v.setContentsMargins(20, 14, 0, 14)
        v.setSpacing(0)

        # 预览：全窗口大图覆盖层（单击缩略图后铺满整个窗口）
        self.preview = BigPreview(self)

        # 缩略图区
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet("QScrollArea{background:transparent;border:none;}")
        self.scroll.verticalScrollBar().valueChanged.connect(self._on_online_scroll)

        self.thumb_container = FlowContainer()
        self.thumb_container.flow.setContentsMargins(0, 0, 10, 0)
        self.flow = self.thumb_container.flow
        self.scroll.setWidget(self.thumb_container)
        v.addWidget(self.scroll, 1)

        # 顶部操作层：平时透明，鼠标移入右上角才淡入
        self.top_actions = HoverSurface(wrap)
        self.top_actions.setFixedHeight(30)
        ta = QHBoxLayout(self.top_actions)
        ta.setContentsMargins(0, 0, 0, 0)
        ta.setSpacing(6)

        self.btn_refresh = HoverToolButton()
        self.btn_refresh.setObjectName("ghostBtn")
        self.btn_refresh.setIcon(ic.icon("refresh", 15, "#8f9aab", 1.8))
        self.btn_refresh.setIconSize(QSize(15, 15))
        self.btn_refresh.setFixedSize(30, 30)
        self.btn_refresh.setCursor(Qt.PointingHandCursor)
        self.btn_refresh.setToolTip("重新扫描 (F5)")
        self.btn_refresh.clicked.connect(self._on_refresh_clicked)
        ta.addWidget(self.btn_refresh)

        self.btn_display = None
        monitors = WallpaperEngine.get_monitors()
        if len(monitors) > 1:
            self.btn_display = self._ghost_btn("monitor", "多显示器设置")
            self.btn_display.setFixedSize(30, 30)
            self.btn_display.clicked.connect(self._show_display_menu)
            self._display_monitors = monitors
            ta.addWidget(self.btn_display)

        self.top_actions.hover_changed.connect(self._on_refresh_hover)
        self.top_actions.adjustSize()
        self._top_effect = QGraphicsOpacityEffect(self.top_actions)
        self._top_effect.setOpacity(0.0)
        self.top_actions.setGraphicsEffect(self._top_effect)
        self._top_fade = None

        # 侧栏开关已移入自绘标题栏，这里只负责按配置决定侧栏初始显隐
        if self.engine.sidebar_hidden:
            self.sidebar.hide()
        self._sync_sidebar_toggle()

        # 分类横条与顶部操作层同级，展开时压在壁纸内容之上
        self.category_rail = CategoryRail(
            ONLINE_360_CATS, self._last_360_cid, parent=wrap)
        self.category_rail.hide()
        self.category_rail.picked.connect(self._on_category_picked)

        self._cat_watch_timer = QTimer(self)
        self._cat_watch_timer.setInterval(100)
        self._cat_watch_timer.timeout.connect(self._watch_category_hover)
        self._cat_miss = 0

        self._online_loading = False
        self._online_exhausted = True
        self._online_seen = set()
        self._online_items = []
        self._online_more_hint = None
        self._online_thumb_loaders = set()
        # 新入库自动命名：记录已处理过的路径，避免重复调用接口
        self._auto_named = set()
        self._auto_naming_workers = set()

        self.top_actions.raise_()
        self.category_rail.raise_()
        QTimer.singleShot(0, self._position_top_actions)
        return wrap

    def _source_list_height(self):
        visible = min(max(len(self._source_rows), 1), 3)
        return visible * 34 + max(0, visible - 1) * 2 + 4

    def _init_source_counts(self):
        """来源悬停数字：已知固定批次的先给出，360 标成 20+"""
        self._source_counts["360"] = OnlineLoader.PAGE_SIZE
        self._source_plus.add("360")
        for key in ("deepin", "wallhaven", "pixabay"):
            if key == "pixabay" and not (self.engine.pixabay_api_key or "").strip():
                continue
            meta = ONLINE_SOURCE_MAP.get(key)
            if meta:
                self._source_counts[key] = meta.get("page_size", 0)
        bing_count = self._bing_cached_count()
        if bing_count:
            self._source_counts["bing"] = min(bing_count, 32)
        for source in getattr(self.engine, "custom_sources", []) or []:
            source_id = str(source.get("id") or "")
            if source_id:
                try:
                    self._source_counts[source_id] = int(
                        source.get("count") or 24)
                except (TypeError, ValueError):
                    self._source_counts[source_id] = 24

    @staticmethod
    def _bing_cached_count():
        try:
            path = WallpaperEngine._bing_history_path()
            items, _updated = WallpaperEngine._load_bing_history(path)
            return len(items or [])
        except Exception:
            return 0

    def _update_source_counts(self):
        for source, row in self._source_rows.items():
            count = self._source_counts.get(source, 0)
            if count <= 0:
                row.set_count("")
            elif source in self._source_plus:
                row.set_count(f"{count}+")
            else:
                row.set_count(str(count))

    def _on_source_row_clicked(self, source_type):
        if source_type == "360":
            key = f"360:{self._last_360_cid}"
        else:
            key = source_type
        self._set_online_source(key)

    # ---------- 刷新图标 + 分类横条 ----------
    def _pointer_over(self, widget):
        if widget is None:
            return False
        w = QApplication.widgetAt(QCursor.pos())
        while w is not None:
            if w is widget:
                return True
            w = w.parentWidget()
        return False

    def _can_show_categories(self):
        return (self.current_view == "online"
                and self.online_source.split(":", 1)[0] == "360")

    def _on_refresh_clicked(self):
        if self.current_view == "online":
            self._load_online_wallpapers(force=True)
        else:
            self._rescan()

    def _on_refresh_hover(self, hovered):
        if hovered:
            self._cat_miss = 0
            self._fade_top_actions(True)
            if self._can_show_categories():
                self._show_category_rail()
            self._cat_watch_timer.start()

    def _position_top_actions(self):
        if not hasattr(self, "top_actions"):
            return
        parent = self.top_actions.parentWidget()
        right = parent.width() - 20
        self.top_actions.adjustSize()
        w = self.top_actions.width()
        h = self.top_actions.height()
        x = max(0, right - w)
        self.top_actions.setGeometry(x, 14, w, h)
        self.top_actions.raise_()

    def _sidebar_shown(self):
        """以配置为准，避免构建阶段窗口尚未显示时 isVisible() 误判"""
        return not bool(getattr(self.engine, "sidebar_hidden", False))

    def _sync_sidebar_toggle(self):
        """侧栏开关图标：侧栏显示时左侧栏位实心，隐藏时只留描边"""
        btn = getattr(getattr(self, "titlebar", None), "btn_sidebar", None)
        if btn is None:
            return
        shown = self._sidebar_shown()
        color = "#4f5a6b" if getattr(self, "light", False) else "#b4bdcb"
        btn.setIcon(ic.icon("panel", 16, color, 1.6, filled=shown))
        btn.setToolTip("隐藏侧栏" if shown else "显示侧栏")

    def _toggle_sidebar(self):
        hidden = self._sidebar_shown()
        self.sidebar.setVisible(not hidden)
        self.engine.sidebar_hidden = hidden
        self.engine.save_config()
        self._sync_sidebar_toggle()
        self._position_top_actions()
        QTimer.singleShot(0, self._sync_flow_height)

    def _toggle_maximize(self):
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()
        # 状态切换是异步的，立即同步一次图标，避免出现「最大化后仍显示放大框」
        self._sync_titlebar_icons()

    def _fade_top_actions(self, show):
        if not hasattr(self, "_top_effect"):
            return
        target = 1.0 if show else 0.0
        if abs(self._top_effect.opacity() - target) < 0.01:
            return
        if self._top_fade is not None:
            self._top_fade.stop()
        anim = QPropertyAnimation(self._top_effect, b"opacity", self)
        anim.setDuration(140 if show else 180)
        anim.setStartValue(self._top_effect.opacity())
        anim.setEndValue(target)
        anim.setEasingCurve(QEasingCurve.OutCubic)
        self._top_fade = anim
        anim.start()

    def _category_rail_rect(self):
        self.category_rail.adjustSize()
        parent = self.category_rail.parentWidget()
        pos = self.top_actions.mapTo(parent, QPoint(0, 0))
        icon = QRect(pos, self.top_actions.size())
        w = self.category_rail.width()
        h = self.category_rail.height()
        x = max(0, icon.left() - w - 6)
        y = icon.center().y() - h // 2
        return QRect(x, y, w, h)

    def _show_category_rail(self):
        self._position_top_actions()
        if not self.category_rail.isVisible() or self.category_rail._reveal < 0.999:
            self.category_rail.set_current(self._last_360_cid)
            self.category_rail.open_animated(self._category_rail_rect())
        else:
            self.category_rail.set_current(self._last_360_cid)
        self._cat_miss = 0
        self._cat_watch_timer.start()

    def _watch_category_hover(self):
        if not hasattr(self, "top_actions") or not self.top_actions.isVisible():
            self._cat_watch_timer.stop()
            return
        if (self._pointer_over(self.top_actions)
                or self._pointer_over(self.category_rail)):
            self._cat_miss = 0
            return
        self._cat_miss += 1
        if self._cat_miss >= 3:
            self._hide_category_rail()
            self._fade_top_actions(False)
            self._cat_watch_timer.stop()

    def _on_category_picked(self, cid):
        self._hide_category_rail()
        self._set_online_source(f"360:{cid}")

    def _hide_category_rail(self):
        if not hasattr(self, "_cat_watch_timer"):
            return
        self._cat_miss = 0
        if self.category_rail.isVisible():
            self.category_rail.close_animated()

    def _sync_category_rail(self):
        if not hasattr(self, "category_rail"):
            return
        if not self._can_show_categories():
            self._hide_category_rail()

    def _refresh_source_list(self):
        if not getattr(self, "source_list", None):
            return
        key = self.online_source
        base = key.split(":", 1)[0]
        online_active = self.current_view == "online"
        for source_type, row in self._source_rows.items():
            selected = online_active and base == source_type
            row.set_selected(selected)
        self.source_list.setFixedHeight(self._source_list_height())
        self._update_source_counts()
        self._sync_category_rail()

    def _source_label(self):
        key = self.online_source
        base = key.split(":", 1)[0]
        if base == "360":
            cid = key.split(":", 1)[1] if ":" in key else "9"
            name = dict(ONLINE_360_CATS).get(cid, "精选")
            return f"360 壁纸 · {name}"
        meta = self._online_source_meta(base)
        return meta["title"] if meta else "在线壁纸"

    def _set_online_source(self, key):
        if not self._online_source_meta(key):
            key = "360:9"
        changed = key != self.online_source
        if key.startswith("360:"):
            self._last_360_cid = key.split(":", 1)[1] or "9"
        self.online_source = key
        self._online_page = 0
        self._refresh_source_list()
        # 来源本身就是在线壁纸入口：从任意本地分类点进来都直接切到在线页。
        if self.current_view != "online":
            self._switch_view("online")
        elif changed:
            self._load_online_wallpapers()

    def _open_settings(self, toggle=True):
        """设置窗口非模态；再次点击设置按钮可关闭"""
        dlg = getattr(self, "_settings_dialog", None)
        if dlg is not None:
            try:
                if dlg.isVisible():
                    if toggle:
                        dlg.close()
                    else:
                        dlg.raise_()
                        dlg.activateWindow()
                    return
            except RuntimeError:
                self._settings_dialog = None
                dlg = None

        dlg = SettingsDialog(self)
        dlg.setAttribute(Qt.WA_DeleteOnClose, True)
        dlg.finished.connect(self._on_settings_finished)
        self._settings_dialog = dlg
        geo = self.frameGeometry()
        x = geo.center().x() - dlg.width() // 2
        y = geo.center().y() - dlg.height() // 2
        screen = QApplication.primaryScreen()
        if screen is not None:
            area = screen.availableGeometry()
            x = max(area.left() + 16, min(x, area.right() - dlg.width() - 16))
            y = max(area.top() + 16, min(y, area.bottom() - dlg.height() - 16))
        dlg.move(x, y)
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def _on_settings_finished(self, _result):
        self._settings_dialog = None

    # ---------- 样式 ----------

    # ---------- 窗口背景 ----------
    def _on_theme_switch(self, index):
        """昼 / 夜主题切换：先应用整页配色，再让开关动画完整跑完，避免动画中段被样式刷新卡住。"""
        self.engine.light_theme = (index == 0)
        self.engine.save_config()
        self.light = (index == 0)
        self._apply_theme_now()

    def _sync_bg_layer_theme(self):
        """把当前昼 / 夜态同步到壁纸背景层（底色 + 压暗层配色）和主题色文字取法"""
        global LIGHT_UI
        LIGHT_UI = bool(self.light)
        layer = getattr(self, "bg_layer", None)
        if layer is None:
            return
        layer.light = bool(self.light)
        layer.base_color = "#f3f5f8" if self.light else C_BG
        layer.update()

    def _apply_theme_now(self):
        self._sync_bg_layer_theme()
        if hasattr(self, "btn_settings"):
            # SettingsButton 自绘，昼夜配色在 paintEvent 里按 LIGHT_UI 取
            self.btn_settings.update()
        self._reload_window_bg()
        self.setStyleSheet(self._style())
        self._apply_titlebar_theme()
        for card in self._thumb_widgets:
            if hasattr(card, "refresh_accent"):
                card.refresh_accent()
                card.update()

    def _apply_titlebar_theme(self):
        """自绘标题栏：按昼夜主题同步图标颜色与窗口圆角阴影"""
        self._sync_titlebar_icons()
        try:
            import ctypes
            hwnd = int(self.winId())
            value = ctypes.c_int(0 if self.light else 1)
            for attr in (20, 19):
                ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    hwnd, attr, ctypes.byref(value), ctypes.sizeof(value)
                )
        except Exception:
            pass

    def _sync_titlebar_icons(self):
        """标题栏图标颜色随昼夜主题走，最大化时换成「还原」图标"""
        tb = getattr(self, "titlebar", None)
        if tb is None:
            return
        color = "#4f5a6b" if getattr(self, "light", False) else "#aab4c3"
        hi = "#1c2230" if getattr(self, "light", False) else "#e6eaf2"
        for btn in (tb.btn_min, tb.btn_max, tb.btn_close):
            name = btn.property("baseIcon")
            if btn is tb.btn_max and self.isMaximized():
                name = "win-restore"
            btn.setProperty("iconName", name)
            btn.setIcon(ic.icon(name, 14, hi if btn is tb.btn_close else color, 1.6))
        self._sync_sidebar_toggle()

    # ---------- 无边框窗口：拖动 / 缩放 / 贴边交给系统 ----------
    def nativeEvent(self, eventType, message):
        if sys.platform != "win32" or eventType != b"windows_generic_MSG":
            return super().nativeEvent(eventType, message)
        try:
            msg = _MSG.from_address(int(message))
        except Exception:
            return super().nativeEvent(eventType, message)

        # WM_NCCALCSIZE：去掉系统标题栏高度，保留边框阴影
        if msg.message == _WM_NCCALCSIZE and msg.wParam:
            return True, 0

        # 只对命中测试做额外处理，其余消息直接放行，避免每条消息都进 Python 逻辑
        if msg.message != _WM_NCHITTEST:
            return super().nativeEvent(eventType, message)

        # lParam 是屏幕物理像素，Qt 内部用逻辑像素，必须先按 DPR 换算
        gx = ctypes.c_short(msg.lParam & 0xFFFF).value
        gy = ctypes.c_short((msg.lParam >> 16) & 0xFFFF).value
        dpr = self.devicePixelRatioF()
        if dpr and dpr != 1.0:
            gx = int(round(gx / dpr))
            gy = int(round(gy / dpr))
        local = self.mapFromGlobal(QPoint(gx, gy))
        w, h = self.width(), self.height()

        if not self.isMaximized():
            edge = 0
            if local.x() < _RESIZE_BORDER:
                edge |= 1
            elif local.x() > w - _RESIZE_BORDER:
                edge |= 2
            if local.y() < _RESIZE_BORDER:
                edge |= 4
            elif local.y() > h - _RESIZE_BORDER:
                edge |= 8
            code = _HIT_EDGES.get(edge)
            if code:
                return True, code

        # 标题栏空白处交给系统当标题栏拖动；按钮区域必须返回 HTCLIENT 才能点击
        tb = getattr(self, "titlebar", None)
        if tb is not None and 0 <= local.y() <= tb.height():
            child = self.childAt(local)
            while child is not None and child is not self:
                if isinstance(child, QAbstractButton):
                    return super().nativeEvent(eventType, message)
                child = child.parentWidget()
            return True, _HTCAPTION
        return super().nativeEvent(eventType, message)

    def _reload_window_bg(self):
        """按配置加载窗口背景壁纸；运行中走后台解码，先显示低清占位。
        昼夜两态共用同一条路径，壁纸 / 主题色 / 展示卡 / 角标行为一致，仅压暗层配色不同。"""
        global ACCENT
        path = self.engine.window_bg
        try:
            mtime = os.path.getmtime(path) if path and os.path.exists(path) else 0
        except OSError:
            mtime = 0
        if (path and path == self._bg_source_path and mtime == self._bg_source_mtime
                and self._bg_source_pix is not None and not self._bg_source_preview):
            # 同一张图重复点击时不做 4K 解码、模糊和全窗样式刷新
            return
        if not path or not os.path.exists(path) \
                or os.path.splitext(path)[1].lower() in VIDEO_EXTS:
            self._bg_request_gen += 1
            self._bg_pending_path = ""
            self._apply_window_bg("", None, 0, preview=False)
            return

        if not self.isVisible() or not self._bg_loader.isRunning():
            # 首屏还没有显示，直接同步加载，避免打开时先闪一下默认底色
            image = load_window_image(path)
            pix = QPixmap.fromImage(image) if not image.isNull() else None
            self._apply_window_bg(path, pix, mtime, preview=False)
            return

        self._bg_request_gen += 1
        generation = self._bg_request_gen
        self._bg_pending_path = path
        self._bg_pending_mtime = mtime
        preview = self._background_preview(path)
        if preview is not None:
            self._apply_window_bg(path, preview, mtime, preview=True)
        self._bg_loader.request(path, generation, mtime)

    def _background_preview(self, path):
        """用已经缓存的小缩略图做即时背景占位，避免等待大图解码。"""
        cached = self._thumb_service.cached(
            path, CARD_THUMB_W, CARD_THUMB_H, 12, 2.0)
        if cached is None:
            return None
        pix = QPixmap.fromImage(cached)
        return pix if not pix.isNull() else None

    def _apply_window_bg(self, path, pix, mtime, preview=False):
        """把背景图、主题色、侧栏展示和卡片角标一次性刷新。"""
        global ACCENT
        self._bg_source_path = path if pix is not None else None
        self._bg_source_mtime = mtime if pix is not None else 0
        self._bg_source_pix = pix
        self._bg_source_preview = bool(preview and pix is not None)
        ACCENT = extract_accent(pix) \
            if (pix is not None and self.engine.accent_follow) else QColor(C_ACCENT)
        self.bg_layer.dim = self.engine.bg_dim
        self.bg_layer.blur = self.engine.bg_blur
        self.bg_layer.set_wallpaper(pix)
        sc = getattr(self, "bg_showcase", None)
        if sc is not None:
            sc.set_content(path if pix is not None else "", pix)
        if preview:
            # 低清占位只换壁纸本身；等后台 960px 图回来再做样式和主题色，
            # 这样点缩略图时可以立刻看到背景变化。
            self._mark_bg_cards()
            return
        self.setStyleSheet(self._style())
        self._mark_bg_cards()
        if getattr(self, "source_list", None) is not None:
            self._refresh_source_list()
        for card in self._thumb_widgets:
            if isinstance(card, ThumbnailWidget):
                card.refresh_accent()
                card.update()

    def _on_bg_loaded(self, path, image, generation, mtime):
        if generation != self._bg_request_gen or path != self._bg_pending_path:
            return
        pix = QPixmap.fromImage(image)
        if pix.isNull():
            return
        self._bg_pending_path = ""
        self._apply_window_bg(path, pix, mtime, preview=False)

    def _on_bg_failed(self, path, generation, mtime):
        # 解码失败时保留上一张背景，不把界面清空；下一次点图会重新尝试
        if generation == self._bg_request_gen and path == self._bg_pending_path:
            self._bg_pending_path = ""

    def _mark_bg_cards(self):
        """给当前窗口背景对应的缩略图打角标"""
        cur = self.engine.window_bg
        for card in self._thumb_widgets:
            if isinstance(card, ThumbnailWidget):
                card.set_is_bg(bool(cur) and card.image_path == cur)

    def _apply_bg_blur(self, value):
        self.engine.bg_blur = int(value)
        self.engine.save_config()
        self.bg_layer.blur = int(value)
        self.bg_layer.update()

    def _set_window_bg(self, path):
        if os.path.splitext(path)[1].lower() in VIDEO_EXTS:
            QToolTip.showText(QCursor.pos(), "视频壁纸暂不支持作为窗口背景，请选择图片")
            return
        self.engine.window_bg = path
        self.engine.save_config()
        self._reload_window_bg()
        # 用户选完背景通常会接着点「设为壁纸」，空闲时把这张图预转成 BMP
        if getattr(self, "_prep_timer", None) is not None:
            self._prep_timer.start(700)

    def _prepare_current_desktop(self):
        path = self.engine.window_bg
        if path and os.path.isfile(path) \
                and os.path.splitext(path)[1].lower() not in VIDEO_EXTS:
            self._prepare_thread.prepare(path)

    def _reset_window_bg(self):
        self.engine.window_bg = ''
        self.engine.save_config()
        self._reload_window_bg()

    def _apply_bg_dim(self, value):
        self.engine.bg_dim = int(value)
        self.engine.save_config()
        self.bg_layer.dim = int(value)
        self.bg_layer.update()

    def _style(self):
        layer = getattr(self, "bg_layer", None)
        light = bool(getattr(self, "light", False))
        has_bg = layer is not None and layer.has_wallpaper()
        # 配色按（昼 / 夜 × 有无壁纸）查表：有壁纸时面板半透明磨砂让色彩透出来，
        # 无壁纸时实底；昼夜两态走同一套结构，只换色值
        if light:
            c_root = "transparent" if has_bg else "#f3f5f8"
            c_side = "rgba(255,255,255,0.74)" if has_bg else "#ffffff"
            c_panel = "rgba(255,255,255,0.68)" if has_bg else "#ffffff"
            c_card = "rgba(255,255,255,0.74)" if has_bg else "#ffffff"
            c_card_hover = "rgba(255,255,255,0.90)" if has_bg else "#f7f9fc"
            c_item_hover = "rgba(255,255,255,0.86)" if has_bg else "#f0f3f7"
            c_nav_hover = "rgba(255,255,255,0.60)" if has_bg else "#f0f3f7"
            c_side_border = "#e4e8ee"
        else:
            c_root = "transparent" if has_bg else C_BG
            c_side = "rgba(18,21,26,0.72)" if has_bg else C_SIDEBAR
            c_panel = "rgba(23,27,34,0.66)" if has_bg else "#171b22"
            c_card = "rgba(16,19,25,0.72)" if has_bg else "#14181e"
            c_card_hover = C_CARD_HOVER
            c_item_hover = "rgba(30,35,44,0.80)" if has_bg else "#191e26"
            c_nav_hover = "rgba(255,255,255,0.06)" if has_bg else "#1a1e26"
            c_side_border = "#1b2029"
        acc = acc_hex()
        acc_soft = acc_rgba(0.16)
        acc_txt = acc_text()
        acc_hi = ACCENT.lighter(115).name()
        acc_border = acc_rgba(0.55)
        sel_bg = acc_rgba(0.14)
        win_r = 0 if self.isMaximized() else WIN_RADIUS
        qss = f"""
QMainWindow {{ background: transparent; }}
QDialog {{ background: {C_BG}; color: {C_TEXT}; }}
QWidget#root {{ background: {c_root}; }}
QWidget#bodyWrap {{ background: transparent; }}
QWidget#contentWrap {{ background: transparent; }}
QScrollArea {{ background: transparent; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}

QWidget#titleBar {{
    background: #111419; border-bottom: 1px solid #1b2029;
    border-top-left-radius: {win_r}px; border-top-right-radius: {win_r}px;
}}
QLabel#titleText {{
    color: #dfe5ef; font-size: 12px; background: transparent;
}}
QToolButton#tbSide {{
    background: transparent; border: 1px solid transparent; border-radius: 7px;
}}
QToolButton#tbSide:hover {{ background: rgba(255,255,255,0.07); border-color: #232833; }}
QToolButton#tbSide:pressed {{ background: rgba(255,255,255,0.12); }}
QToolButton#tbBtn {{ background: transparent; border: none; border-radius: 0; }}
QToolButton#tbClose {{ background: transparent; border: none; border-radius: 0; }}
QToolButton#tbBtn:hover {{ background: rgba(255,255,255,0.07); }}
QToolButton#tbClose:hover {{ background: #e5484d; border-top-right-radius: {win_r}px; }}

QWidget#sideBar {{
    background: {c_side};
    border-right: 1px solid {c_side_border};
    border-bottom-left-radius: {win_r}px;
}}

QLabel {{ color: {C_TEXT}; background: transparent; }}
#sectionLabel {{ color: #7f8b9d; }}
#statusLabel {{ font-size: 11px; color: #6a7383; }}
#mutedLabel {{ font-size: 12px; color: {C_TEXT2}; }}
#cardName {{ font-size: 11px; color: #aeb8c7; }}
#navCount {{ font-size: 11px; color: #5f6b7d; background: transparent; }}
#cardTag {{
    font-size: 10px; color: {acc_txt};
    background: {acc_soft};
    border-radius: 4px; padding: 0 5px;
}}

QPushButton#navBtn {{
    text-align: left; padding: 0 46px 0 12px;
    border: 1px solid transparent; border-radius: 8px;
    color: {C_TEXT2}; font-size: 13px; background: transparent;
}}
QPushButton#navBtn:hover {{
    background: rgba(255,255,255,0.045); border-color: #232833;
    color: #dfe5ef;
}}
QPushButton#navBtn:checked {{
    background: {acc_soft}; border: 1px solid {acc_border};
    color: {acc_txt}; font-weight: 500;
}}

QToolButton#ghostBtn {{
    background: {c_panel}; border: 1px solid #232833; border-radius: 8px;
}}
QToolButton#ghostBtn:hover {{ background: #1e232c; border-color: {C_BORDER_HI}; }}
QToolButton#ghostBtn:pressed {{ background: #14181e; }}

QScrollArea#sourceList {{
    background: transparent; border: none;
}}
QScrollArea#sourceList > QWidget > QWidget {{
    background: transparent;
}}
QWidget#sourceListBox {{
    background: transparent;
}}
QWidget#sourceRow {{
    background: transparent; border: 1px solid transparent; border-radius: 8px;
}}
QWidget#sourceRow:hover {{
    background: rgba(255,255,255,0.045); border-color: #232833;
}}
QWidget#sourceRow[selected="true"] {{
    background: {acc_soft}; border: 1px solid {acc_border};
}}
QLabel#sourceTitle {{
    color: #c8d1de; font-size: 13px; background: transparent;
}}
QWidget#sourceRow[selected="true"] QLabel#sourceTitle {{
    color: #f2f5fa;
}}
QLabel#sourceCount {{
    background: rgba(255,255,255,0.08); color: #aeb8c7;
    border-radius: 9px; font-size: 10px; padding: 0 6px;
}}
QWidget#sourceRow[selected="true"] QLabel#sourceCount {{
    background: {acc_soft}; color: {acc_txt};
}}
QFrame#categoryRail {{
    background: transparent; border: none;
}}
QPushButton#categoryPill {{
    background: #171b22; color: #c8d1de; border: 1px solid #2a3240;
    border-radius: 14px; font-size: 11px; padding: 0 4px;
}}
QPushButton#categoryPill:hover {{
    background: #202731; border-color: #3f4b60; color: #ffffff;
}}
QPushButton#categoryPill[current="true"] {{
    background: {acc_soft}; border-color: {acc_border}; color: {acc_txt};
    font-weight: 600;
}}
QScrollArea#sourceList QScrollBar:vertical {{
    background: rgba(255,255,255,0.07); width: 5px; margin: 0;
    border-radius: 0;
}}
QScrollArea#sourceList QScrollBar::handle:vertical {{
    background: #465266; border-radius: 2px; min-height: 22px;
}}
QScrollArea#sourceList QScrollBar::handle:vertical:hover {{
    background: #5b6980;
}}
QScrollArea#sourceList QScrollBar::add-line:vertical,
QScrollArea#sourceList QScrollBar::sub-line:vertical {{
    height: 0;
}}
QScrollArea#sourceList QScrollBar::add-page:vertical,
QScrollArea#sourceList QScrollBar::sub-page:vertical {{
    background: transparent;
}}

QWidget#onlineTools {{
    background: transparent; border: none;
}}
QLabel#onlineMoreHint {{
    color: #9aa6b8; font-size: 11px; background: rgba(255,255,255,0.045);
    border: 1px solid #232a35; border-radius: 16px;
}}
QToolButton#quickDownload {{
    background: rgba(10,13,18,0.70); border: 1px solid rgba(255,255,255,0.18);
    border-radius: 13px;
}}
QToolButton#quickDownload:hover {{ background: {acc}; border-color: {acc}; }}
QToolButton#quickDownload:pressed {{ background: {acc_hi}; border-color: {acc_hi}; }}
QToolButton#quickDownload:disabled {{ background: rgba(10,13,18,0.50); }}

QToolButton#iconBtn {{
    background: #1a1e26; border: 1px solid #232833; border-radius: 10px;
}}
QToolButton#iconBtn:hover {{ background: #212734; border-color: {C_BORDER_HI}; }}
QToolButton#iconBtn:checked {{
    background: {acc_soft}; border-color: {acc_border};
}}

QPushButton#cardAction {{
    background: rgba(10,13,18,0.74); color: #ffffff;
    border: 1px solid rgba(255,255,255,0.16);
    border-radius: 8px; font-size: 11px; font-weight: 500;
}}
QPushButton#cardAction:hover {{ background: {acc}; border-color: {acc}; }}

QListWidget#folderList, QListWidget#tagList {{
    background: {c_card}; border: 1px solid #1d222b; border-radius: 10px;
    padding: 4px; outline: none;
}}
QListWidget#folderList::item {{
    padding: 7px 8px; color: #aeb8c7; border-radius: 7px; font-size: 12px;
}}
QListWidget#folderList::item:hover {{ background: {c_item_hover}; }}
QListWidget#folderList::item:selected {{ background: #1d2532; color: #e6eaf2; }}

QScrollArea#tagScroll {{
    background: transparent; border: none;
}}
QScrollArea#tagScroll > QWidget > QWidget {{
    background: transparent;
}}
QPushButton#tagChip {{
    background: transparent;
    color: #6f9bff;
    border: none;
    border-radius: 0;
    padding: 0 1px;
    font-size: 10px;
    font-weight: 400;
    text-align: left;
}}
QPushButton#tagChip:hover {{
    background: transparent;
    color: #a9c7ff;
    border: none;
}}
QPushButton#tagChip[selected="true"] {{
    background: transparent;
    color: #a9c7ff;
    border: none;
    font-weight: 600;
}}
QToolButton#tagManageBtn {{
    background: transparent; border: none; border-radius: 6px;
}}
QToolButton#tagManageBtn:hover {{
    background: rgba(255,255,255,0.07);
}}

QWidget#thumbCard {{
    background: {c_card}; border: 1px solid {C_BORDER}; border-radius: 12px;
}}
QWidget#thumbCard:hover {{ background: {c_card_hover}; border: 1px solid {C_BORDER_HI}; }}
QWidget#thumbCard[selected="true"] {{ background: {sel_bg}; border: 1px solid {acc}; }}

QWidget#stepper {{
    background: {c_panel}; border: 1px solid #232833; border-radius: 9px;
}}
QToolButton#stepBtn {{ background: transparent; border: none; border-radius: 6px; }}
QToolButton#stepBtn:hover {{ background: #232a35; }}

QSpinBox#spin {{
    background: transparent; border: none; color: #dfe5ef; font-size: 12px;
    padding: 0;
}}
QSpinBox#spin:focus {{ background: #1d232d; border-radius: 6px; }}

QToolButton#favBtn {{ background: transparent; border: none; border-radius: 6px; }}
QToolButton#favBtn:hover {{ background: #232a35; }}

QCheckBox {{ color: {C_TEXT2}; font-size: 12px; spacing: 8px; }}
QCheckBox::indicator {{
    width: 15px; height: 15px; border-radius: 4px;
    border: 1px solid #333b49; background: #151920;
}}
QCheckBox::indicator:hover {{ border-color: #46536b; }}
QCheckBox::indicator:checked {{ background: {acc}; border-color: {acc}; }}

QSlider::groove:horizontal {{ height: 4px; background: #2a3140; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {acc}; border-radius: 2px; }}
QSlider::handle:horizontal {{
    width: 14px; height: 14px; margin: -5px 0; border-radius: 7px; background: #e6eaf2;
}}
QSlider::handle:horizontal:hover {{ background: #ffffff; }}

QMenu {{
    background: #171b22; color: #d6dde8; border: 1px solid #232833;
    border-radius: 10px; padding: 6px;
}}
QMenu::item {{ padding: 7px 24px 7px 10px; border-radius: 7px; font-size: 12px; }}
QMenu::item:selected {{ background: #1d2532; }}
QMenu::separator {{ height: 1px; background: #232833; margin: 4px 8px; }}

QToolTip {{
    background: #1e222b; color: {C_TEXT}; border: 1px solid #2f3543;
    border-radius: 6px; padding: 6px 9px; font-size: 11px;
}}

QScrollBar:vertical {{ background: transparent; width: 8px; margin: 0; }}
QScrollBar::handle:vertical {{ background: #2a3140; border-radius: 4px; min-height: 40px; }}
QScrollBar::handle:vertical:hover {{ background: #3a4557; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
QScrollBar:horizontal {{ height: 0; }}

QMessageBox {{ background: {C_BG}; }}
QMessageBox QLabel {{ color: {C_TEXT}; font-size: 12px; }}
QMessageBox QPushButton, QDialog QPushButton {{
    background: #1d232d; color: #dfe5ef; border: 1px solid #2f3543;
    border-radius: 8px; padding: 6px 16px; font-size: 12px; min-width: 60px;
}}
QMessageBox QPushButton:hover, QDialog QPushButton:hover {{ background: #26303c; }}
QInputDialog {{ background: {C_BG}; }}
QInputDialog QLineEdit {{
    background: #171b22; color: {C_TEXT}; border: 1px solid #2f3543;
    border-radius: 8px; padding: 6px 10px;
}}

/* ---------- 设置面板 ---------- */
QFrame#settingsFootDivider {{ background: #1b2029; border: none; }}
QFrame#sideDivider {{ background: #1b2029; border: none; }}
QDialog#settingsDialog {{ background: {C_BG}; }}
QWidget#settingsSide {{ background: {c_side}; }}
QWidget#settingsRight, QWidget#settingsPage {{ background: transparent; }}
QLabel#settingsSideTitle {{ font-size: 11px; font-weight: 600; color: #6f7a8c; padding-left: 8px; }}
QLabel#settingsSideFoot {{ font-size: 10px; color: #4f5a6b; padding-left: 8px; }}
QLabel#settingsPageTitle {{ font-size: 17px; font-weight: 600; color: #e6eaf2; }}
QPushButton#settingsNav {{
    text-align: left; padding: 0 10px; border: none; border-radius: 8px;
    background: transparent; color: {C_TEXT2}; font-size: 12px;
}}
QPushButton#settingsNav:hover {{ background: {c_nav_hover}; color: #e6eaf2; }}
QPushButton#settingsNav:checked {{
    background: {acc_soft}; color: {acc_txt}; font-weight: 600;
}}
QLineEdit#pixabayKey {{
    background: #14181e; color: #dfe5ef; border: 1px solid #232833;
    border-radius: 7px; padding: 5px 9px; font-size: 11px;
}}
QLineEdit#pixabayKey:focus {{ border-color: {acc_border}; }}
QLineEdit#namingInput {{
    background: #14181e; color: #dfe5ef; border: 1px solid #232833;
    border-radius: 7px; padding: 5px 9px; font-size: 11px;
}}
QLineEdit#namingInput:focus {{ border-color: {acc_border}; }}
QDialog#customSourceDialog {{ background: {C_BG}; }}
QLineEdit#sourceInput {{
    background: #14181e; color: #dfe5ef; border: 1px solid #232833;
    border-radius: 7px; padding: 6px 9px; font-size: 11px;
}}
QLineEdit#sourceInput:focus {{ border-color: {acc_border}; }}
QLineEdit#sourceInput:disabled {{ color: #58616f; }}
QPlainTextEdit#sourceHeaders {{
    background: #14181e; color: #dfe5ef; border: 1px solid #232833;
    border-radius: 7px; padding: 5px 8px; font-size: 11px;
}}
QPlainTextEdit#sourceHeaders:focus {{ border-color: {acc_border}; }}
QScrollArea#sourceFormScroll, QWidget#sourceFormHost {{
    background: transparent; border: none;
}}
QListWidget#customSourceList, QListWidget#sourcePreviewList {{
    background: #14181e; border: 1px solid #232833; border-radius: 9px;
    padding: 4px; outline: none; color: #aeb8c7; font-size: 11px;
}}
QListWidget#customSourceList::item, QListWidget#sourcePreviewList::item {{
    padding: 6px 8px; border-radius: 6px;
}}
QListWidget#customSourceList::item:hover,
QListWidget#sourcePreviewList::item:hover {{ background: #1d2532; }}
QListWidget#customSourceList::item:selected {{
    background: {acc_soft}; color: #e6eaf2;
}}
QLabel#sourceStatus {{ font-size: 11px; color: #8f9aab; }}
QLabel#sourceGuide {{
    font-size: 11px; color: #9fb0c8; line-height: 1.55;
    background: rgba(86, 142, 255, 0.08);
    border: 1px solid rgba(86, 142, 255, 0.18);
    border-radius: 8px; padding: 8px 10px;
}}
QTableWidget#namingTable {{
    background: #14181e; border: 1px solid #232833; border-radius: 10px;
    gridline-color: transparent; color: #dfe5ef; font-size: 12px;
}}
QTableWidget#namingTable::item {{ padding: 4px 8px; border: none; }}
QTableWidget#namingTable::item:selected {{
    background: rgba(255,255,255,0.05); color: #ffffff;
}}
QTableWidget#namingTable QHeaderView::section {{
    background: #171b22; color: #8f9aab; border: none;
    border-bottom: 1px solid #232833; padding: 7px 8px; font-size: 11px;
}}
QTableWidget#namingTable QTableCornerButton::section {{
    background: #171b22; border: none;
}}
QLabel#setSub {{ font-size: 11px; color: #58616f; }}
QLabel#setSection {{ font-size: 11px; font-weight: 600; color: #6f7a8c; }}
QToolButton#helpBadge {{
    background: transparent; color: #9aa6b8; border: 1px solid #3c4657;
    border-radius: 9px; padding: 0; font-size: 12px; font-weight: 600;
}}
QToolButton#helpBadge:hover {{ color: #ffffff; border-color: #5b6a80; background: #232b37; }}
QLabel#rowTitle {{ font-size: 13px; color: #dfe5ef; }}
QLabel#rowDesc {{ font-size: 11px; color: #626c7c; }}
QLabel#rowValue {{ font-size: 12px; color: #8f9aab; }}
QLabel#setPath {{
    font-size: 11px; color: #9aa6b8; background: #14181e;
    border: 1px solid #1f2530; border-radius: 7px; padding: 6px 10px;
}}
QFrame#settingsCard {{
    background: #12161c; border: 1px solid #1c222b; border-radius: 13px;
}}
QPushButton#setGhost {{
    background: #171b22; color: #aeb8c7; border: 1px solid #232833;
    border-radius: 7px; padding: 4px 11px; font-size: 11px; min-width: 0;
}}
QPushButton#setGhost:hover {{ background: #1e232c; border-color: #33405c; color: #dfe5ef; }}
QPushButton#setPrimary {{
    background: {acc}; color: #ffffff; border: none; border-radius: 8px;
    padding: 7px 24px; font-size: 12px; font-weight: 500; min-width: 0;
}}
QPushButton#setPrimary:hover {{ background: {acc_hi}; }}
QComboBox {{
    background: #171b22; color: #dfe5ef; border: 1px solid #232833;
    border-radius: 7px; padding: 4px 22px 4px 10px; font-size: 12px; min-width: 120px;
}}
QComboBox:hover {{ border-color: #33405c; }}
QComboBox::drop-down {{ border: none; width: 22px; }}
QComboBox::down-arrow {{
    image: url({_ui_asset("chevron-down", 16, "#8f9aab")});
    width: 11px; height: 11px;
}}
QComboBox QAbstractItemView {{
    background: #171b22; color: #dfe5ef; border: 1px solid #232833;
    selection-background-color: #1d2532; outline: none; padding: 4px;
}}
"""
        if getattr(self, "light", False):
            qss += self._light_overrides(acc, acc_soft, acc_txt, acc_border, sel_bg, {
                "root": c_root, "side": c_side, "panel": c_panel, "card": c_card,
                "card_hover": c_card_hover, "item_hover": c_item_hover, "nav_hover": c_nav_hover,
            })
        return qss

    def _light_overrides(self, acc, acc_soft, acc_txt, acc_border, sel_bg, c):
        """昼间主题：覆盖夜间 QSS 中的硬编码深色值。
        c 为 _style() 查表得到的（昼 × 有无壁纸）配色，保证两态结构一致、只换色值"""
        c_root, c_side, c_panel, c_card = c["root"], c["side"], c["panel"], c["card"]
        c_card_hover, c_item_hover, c_nav_hover = c["card_hover"], c["item_hover"], c["nav_hover"]
        win_r = 0 if self.isMaximized() else WIN_RADIUS
        return f"""
QMainWindow {{ background: transparent; }}
QDialog {{ background: #f3f5f8; color: #1c2230; }}
QWidget#root {{ background: {c_root}; }}
QWidget#bodyWrap {{ background: transparent; }}
QWidget#contentWrap {{ background: transparent; }}
QWidget#titleBar {{
    background: #ffffff; border-bottom: 1px solid #e4e8ee;
    border-top-left-radius: {win_r}px; border-top-right-radius: {win_r}px;
}}
QLabel#titleText {{ color: #1c2230; }}
QToolButton#tbSide:hover {{ background: #f0f3f7; border-color: #e4e8ee; }}
QToolButton#tbSide:pressed {{ background: #e4e8ee; }}
QToolButton#tbBtn:hover {{ background: #f0f3f7; }}
QToolButton#tbClose:hover {{ background: #e5484d; border-top-right-radius: {win_r}px; }}
QWidget#sideBar {{
    background: {c_side}; border-right: 1px solid #e4e8ee;
    border-bottom-left-radius: {win_r}px;
}}
QLabel {{ color: #1c2230; background: transparent; }}
#sectionLabel {{ color: #66758a; }}
#statusLabel {{ color: #8b95a5; }}
#mutedLabel {{ color: #4f5a6b; }}
#cardName {{ color: #3a4454; }}
#navCount {{ color: #9aa4b4; }}
#cardTag {{ color: {acc_txt}; background: {acc_soft}; }}
QPushButton#navBtn {{ color: #4f5a6b; }}
QPushButton#navBtn:hover {{
    background: {c_item_hover}; border-color: #e4e8ee; color: #1c2230;
}}
QPushButton#navBtn:checked {{
    background: {acc_soft}; border: 1px solid {acc_border}; color: {acc_txt};
}}
QToolButton#ghostBtn {{ background: {c_card}; border-color: #dfe4eb; }}
QToolButton#ghostBtn:hover {{ background: {c_card_hover}; border-color: #c5cdd8; }}
QToolButton#ghostBtn:pressed {{ background: #e9edf3; }}
QWidget#onlineTools {{ background: transparent; border: none; }}
QLabel#onlineMoreHint {{
    background: #f7f9fc; border-color: #e4e8ee; color: #6b7686;
}}
QToolButton#iconBtn {{ background: {c_card}; border-color: #dfe4eb; }}
QToolButton#iconBtn:hover {{ background: {c_card_hover}; border-color: #c5cdd8; }}
QToolButton#iconBtn:checked {{ background: {acc_soft}; border-color: {acc_border}; }}
QWidget#thumbCard {{ background: {c_card}; border-color: #e4e8ee; }}
QWidget#thumbCard:hover {{ background: {c_card_hover}; border-color: #c5cdd8; }}
QWidget#thumbCard[selected="true"] {{ background: {sel_bg}; border-color: {acc}; }}
QListWidget#folderList, QListWidget#tagList {{ background: {c_panel}; border-color: #e4e8ee; }}
QListWidget#folderList::item {{ color: #4f5a6b; }}
QListWidget#folderList::item:hover {{ background: {c_item_hover}; }}
QListWidget#folderList::item:selected {{ background: {sel_bg}; color: #1c2230; }}
QScrollBar::handle:vertical {{ background: #cdd4de; }}
QScrollBar::handle:vertical:hover {{ background: #aeb7c4; }}
QMenu {{ background: #ffffff; color: #1c2230; border-color: #e4e8ee; }}
QMenu::item:selected {{ background: #eef2f7; }}
QMenu::separator {{ background: #e8ecf1; }}
QToolTip {{ background: #ffffff; color: #1c2230; border-color: #dfe4eb; }}
QMessageBox QPushButton, QDialog QPushButton {{
    background: #ffffff; color: #1c2230; border-color: #dfe4eb;
}}
QMessageBox QPushButton:hover, QDialog QPushButton:hover {{ background: #f3f6fa; }}
QInputDialog QLineEdit {{ background: #ffffff; color: #1c2230; border-color: #dfe4eb; }}
QDialog#settingsDialog {{ background: #f3f5f8; }}
QWidget#settingsSide {{ background: #ffffff; }}
QLabel#settingsSideTitle {{ color: #8b95a5; }}
QLabel#settingsSideFoot {{ color: #9aa4b4; }}
QLabel#settingsPageTitle {{ color: #1c2230; }}
QPushButton#settingsNav {{ color: #4f5a6b; }}
QPushButton#settingsNav:hover {{ background: #f0f3f7; color: #1c2230; }}
QPushButton#settingsNav:checked {{ background: {acc_soft}; color: {acc_txt}; }}
QFrame#settingsFootDivider, QFrame#sideDivider {{ background: #e4e8ee; }}
QLabel#setSub {{ color: #8b95a5; }}
QLabel#setSection {{ color: #6b7686; }}
QToolButton#helpBadge {{ color: #6b7686; border-color: #b3becb; }}
QToolButton#helpBadge:hover {{ color: #1c2230; border-color: #8b95a5; background: #eef2f7; }}
QPushButton#tagChip {{ color: #2f6fed; }}
QPushButton#tagChip:hover {{ color: #1f5bd8; }}
QPushButton#tagChip[selected="true"] {{ color: #1a4fce; font-weight: 600; }}
QToolButton#tagManageBtn {{ background: transparent; border: none; }}
QToolButton#tagManageBtn:hover {{ background: #eef2f7; }}
QWidget#sourceRow:hover {{ background: {c_item_hover}; border-color: #e4e8ee; }}
QLabel#sourceTitle {{ color: #4f5a6b; }}
QWidget#sourceRow[selected="true"] QLabel#sourceTitle {{ color: #1c2230; }}
QLabel#sourceCount {{
    background: #eef2f7; color: #5f6b7d;
}}
QWidget#sourceRow[selected="true"] QLabel#sourceCount {{
    background: {acc_soft}; color: {acc_txt};
}}
QFrame#categoryRail {{ background: transparent; border: none; }}
QPushButton#categoryPill {{
    background: #ffffff; border-color: #dfe4eb; color: #4f5a6b;
}}
QPushButton#categoryPill:hover {{
    background: #eef3f9; border-color: #c5cdd8; color: #1c2230;
}}
QPushButton#categoryPill[current="true"] {{
    background: {acc_soft}; border-color: {acc_border}; color: {acc_txt};
}}
QScrollArea#sourceList QScrollBar::handle:vertical {{ background: #c7d0dc; }}
QScrollArea#sourceList QScrollBar::handle:vertical:hover {{ background: #aeb8c6; }}
QLabel#rowTitle {{ color: #1c2230; }}
QLabel#rowDesc {{ color: #6b7686; }}
QLabel#rowValue {{ color: #4f5a6b; }}
QLabel#setPath {{ background: #ffffff; border-color: #dfe4eb; color: #4f5a6b; }}
QLineEdit#pixabayKey {{ background: #ffffff; color: #1c2230; border-color: #dfe4eb; }}
QLineEdit#namingInput {{ background: #ffffff; color: #1c2230; border-color: #dfe4eb; }}
QDialog#customSourceDialog {{ background: #f3f5f8; }}
QLineEdit#sourceInput {{ background: #ffffff; color: #1c2230; border-color: #dfe4eb; }}
QLineEdit#sourceInput:disabled {{ color: #9aa4b4; }}
QPlainTextEdit#sourceHeaders {{ background: #ffffff; color: #1c2230; border-color: #dfe4eb; }}
QListWidget#customSourceList, QListWidget#sourcePreviewList {{
    background: #ffffff; color: #4f5a6b; border-color: #e4e8ee;
}}
QListWidget#customSourceList::item:hover,
QListWidget#sourcePreviewList::item:hover {{ background: #f0f3f7; }}
QListWidget#customSourceList::item:selected {{ background: {acc_soft}; color: #1c2230; }}
QLabel#sourceStatus {{ color: #6b7686; }}
QLabel#sourceGuide {{
    color: #53627a; background: #edf4ff;
    border-color: #d4e3fb;
}}
QTableWidget#namingTable {{
    background: #ffffff; border: 1px solid #e4e8ee; border-radius: 10px;
    gridline-color: transparent; color: #1c2230; font-size: 12px;
}}
QTableWidget#namingTable::item {{ padding: 4px 8px; border: none; }}
QTableWidget#namingTable::item:selected {{ background: #f0f3f7; color: #1c2230; }}
QTableWidget#namingTable QHeaderView::section {{
    background: #f7f9fc; color: #6b7686; border: none;
    border-bottom: 1px solid #e4e8ee; padding: 7px 8px; font-size: 11px;
}}
QTableWidget#namingTable QTableCornerButton::section {{
    background: #f7f9fc; border: none;
}}
QFrame#settingsCard {{ background: #ffffff; border-color: #e4e8ee; }}
QPushButton#setGhost {{ background: #ffffff; color: #4f5a6b; border-color: #dfe4eb; }}
QPushButton#setGhost:hover {{ background: #f3f6fa; border-color: #c5cdd8; color: #1c2230; }}
QComboBox {{ background: #ffffff; color: #1c2230; border-color: #dfe4eb; }}
QComboBox:hover {{ border-color: #c5cdd8; }}
QComboBox QAbstractItemView {{ background: #ffffff; color: #1c2230; border-color: #dfe4eb; selection-background-color: #eef2f7; }}
QCheckBox {{ color: #4f5a6b; }}
QCheckBox::indicator {{ border-color: #c5cdd8; background: #ffffff; }}
QSlider::groove:horizontal {{ background: #dfe4eb; }}
QSlider::handle:horizontal {{ background: #1c2230; }}
QSpinBox#spin {{ color: #1c2230; }}
QSpinBox#spin:focus {{ background: #eef2f7; }}
QWidget#stepper {{ background: #ffffff; border-color: #dfe4eb; }}
QToolButton#stepBtn:hover {{ background: #eef2f7; }}
QToolButton#favBtn:hover {{ background: #eef2f7; }}
QLabel#heroName, QLabel#heroMeta {{ background: rgba(255,255,255,0.72); }}
QLabel#heroName {{ color: #1c2230; }}
QLabel#heroMeta {{ color: #4f5a6b; }}
"""

    # ---------- 深色标题栏 ----------
    def _apply_dark_titlebar(self):
        try:
            import ctypes
            hwnd = int(self.winId())
            value = ctypes.c_int(1)
            for attr in (20, 19):
                ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    hwnd, attr, ctypes.byref(value), ctypes.sizeof(value)
                )
        except Exception:
            pass

    def _fit_to_screen(self):
        """按可用屏幕区域自适应窗口尺寸，避免高 DPI 下超出屏幕"""
        screen = QApplication.primaryScreen()
        if screen is None:
            return
        geo = screen.availableGeometry()
        scale = max(1.0, float(screen.devicePixelRatio() or 1.0))
        avail_w = max(980, int(geo.width() / scale))
        avail_h = max(640, int(geo.height() / scale))
        width = min(1320, max(980, int(avail_w * 0.94)))
        height = min(860, max(640, int(avail_h * 0.94)))
        self.resize(width, height)
        fg = self.frameGeometry()
        center = geo.center()
        fg.moveCenter(
            QPoint(int(center.x() / scale), int(center.y() / scale))
        )
        self.move(fg.topLeft())

    # ---------- 快捷键 ----------
    def _install_shortcuts(self):
        for keys, slot in (
            ("Space", self._on_play_pause),
            ("Ctrl+Left", self._on_prev),
            ("Ctrl+Right", self._on_next),
            ("Ctrl+O", lambda: self._open_settings(toggle=False)),
            ("Ctrl+,", lambda: self._open_settings(toggle=False)),
            ("F5", self._rescan),
        ):
            sc = QShortcut(QKeySequence(keys), self)
            sc.activated.connect(slot)

    # ---------- 文件夹 ----------

    def _refresh_folder_list(self):
        """文件夹管理已移到设置面板；打开时同步刷新，未打开无需处理"""
        dlg = getattr(self, "_settings_dialog", None)
        if dlg is not None and dlg.isVisible():
            dlg._refresh_folders()


    # ---------- 视图切换 ----------

    def _switch_view(self, view):
        self.current_view = view
        self.current_tag = None
        self.view_all.setChecked(view == "all")
        self.view_static.setChecked(view == "static")
        self.view_dynamic.setChecked(view == "dynamic")
        self.view_fav.setChecked(view == "fav")
        self.view_downloads.setChecked(view == "downloads")
        self._refresh_tag_list()
        self._refresh_source_list()
        self._update_nav_icons()
        self.btn_refresh.setVisible(True)
        self.btn_refresh.setToolTip(
            "刷新在线壁纸" if view == "online" else "重新扫描 (F5)")
        if view != "online":
            self._preview_url = None

        if view == "online":
            self._load_online_wallpapers()
        else:
            self._refresh_thumbnails()

    def _update_nav_icons(self):
        active = self.current_view if self.current_view in (
            "all", "static", "dynamic", "fav", "downloads") else ""
        for key, btn in (("all", self.view_all), ("static", self.view_static),
                         ("dynamic", self.view_dynamic), ("fav", self.view_fav),
                         ("downloads", self.view_downloads)):
            color = C_ACCENT if key == active else "#8f9aab"
            btn.setIcon(ic.icon(btn._icon_name, 17, color, 1.7))
            btn.set_nav_active(key == active)

    def _video_count(self):
        """动态壁纸数量；按 all_images 的身份缓存，避免每次切页都全量解析扩展名"""
        files = self.engine.all_images
        cache = getattr(self, "_video_count_cache", None)
        if cache is not None and cache[0] is files and cache[1] == len(files):
            return cache[2]
        n = sum(1 for p in files
                if os.path.splitext(p)[1].lower() in VIDEO_EXTS)
        self._video_count_cache = (files, len(files), n)
        return n

    def _download_images(self):
        """已下载到本地的在线壁纸：标签 + online_ 文件名双保险"""
        tagged = set(self.engine.get_images_by_tag("在线下载"))
        result = []
        for path in self.engine.all_images:
            if path in tagged or os.path.basename(path).lower().startswith("online_"):
                result.append(path)
        return result

    @staticmethod
    def _online_download_name(url):
        """与 Downloader 完全一致的本地文件名；用于把在线卡片和已下载文件关联起来。"""
        if not url:
            return ""
        clean = url.split("?")[0].lower()
        ext = ".jpg"
        for e in (".png", ".webp", ".jpg", ".jpeg"):
            if clean.endswith(e):
                ext = e
                break
        return "online_" + hashlib.md5(url.encode("utf-8")).hexdigest()[:10] + ext

    @staticmethod
    def _valid_downloaded_file(path):
        try:
            return (os.path.isfile(path) and os.path.getsize(path) >= 8000
                    and QImageReader(path).size().isValid())
        except OSError:
            return False

    def _find_downloaded_online(self, info_or_url):
        """查找某个在线 URL 已下载到本地的文件；找不到返回空字符串。"""
        url = info_or_url.get("full", "") if isinstance(info_or_url, dict) else str(info_or_url or "")
        if not url:
            return ""
        urls = [url]
        if url.startswith("http://"):
            urls.append("https://" + url[7:])
        elif url.startswith("https://"):
            urls.append("http://" + url[8:])
        names = [self._online_download_name(u) for u in urls]
        names = [n for n in names if n]
        if not names:
            return ""
        download_dir = self.engine.download_folder()
        for name in names:
            exact = os.path.join(download_dir, name)
            if self._valid_downloaded_file(exact):
                return exact
        # 下载目录可能被换过，或文件被手动移到其他壁纸文件夹；按固定 hash 前缀搜全部壁纸。
        stems = [os.path.splitext(n)[0].lower() for n in names]
        for path in self.engine.all_images:
            base = os.path.basename(path).lower()
            if any(base == n.lower() or base.startswith(stem + ".")
                   for n, stem in zip(names, stems)):
                if self._valid_downloaded_file(path):
                    return path
        return ""

    def _update_nav_counts(self):
        """分类数量直接显示在左侧导航按钮右侧"""
        all_count = len(self.engine.all_images)
        video_count = self._video_count()
        static_count = all_count - video_count
        fav_count = len(self.engine.get_favorites())
        download_count = len(self._download_images())

        self.view_all.set_count(str(all_count))
        self.view_static.set_count(str(static_count))
        self.view_dynamic.set_count(str(video_count))
        self.view_fav.set_count(str(fav_count))
        self.view_downloads.set_count(str(download_count))

        self.view_all.setToolTip(f"全部壁纸 · {all_count} 张")
        self.view_static.setToolTip(f"静态壁纸 · {static_count} 张")
        self.view_dynamic.setToolTip(f"动态壁纸 · {video_count} 个（内置播放器，主程序退出后继续播放）")
        self.view_fav.setToolTip(f"收藏 · {fav_count} 张")
        self.view_downloads.setToolTip(f"下载壁纸 · {download_count} 张（在线壁纸下载后自动归类）")
        self._update_nav_icons()

    def _open_tag_manager(self):
        dlg = TagManagerDialog(self)
        dlg.exec()
        self._refresh_tag_list()

    def _refresh_tag_list(self):
        if not hasattr(self, "tag_flow"):
            return
        while self.tag_flow.count():
            item = self.tag_flow.takeAt(0)
            w = item.widget() if item is not None else None
            if w is not None:
                w.hide()
                w.deleteLater()

        tags = self.engine.get_all_tags()
        if not tags:
            hint = QLabel("暂无标签，右键壁纸可添加")
            hint.setObjectName("tagEmpty")
            hint.setStyleSheet(
                "color:#5d6673;font-size:11px;padding:4px 2px;background:transparent;")
            self.tag_flow.addWidget(hint)
        else:
            default_color = "#2f6fed" if getattr(self, "light", False) else "#6f9bff"
            for tag in tags:
                count = len(self.engine.get_images_by_tag(tag))
                selected = self.current_view == "tag" and self.current_tag == tag
                color = self.engine.get_tag_color(tag, default_color)
                chip = TagChip(tag, count, selected, self.tag_container, color)
                chip.clicked.connect(
                    lambda _checked=False, t=tag: self._on_tag_chip_clicked(t))
                self.tag_flow.addWidget(chip)
        self._fit_tag_scroll()

    def _fit_tag_scroll(self):
        if not hasattr(self, "tag_scroll"):
            return
        width = self.tag_scroll.viewport().width()
        if width <= 1:
            width = 220
        width = max(120, width - 2)
        need = max(28, self.tag_flow.heightForWidth(width) + 2)
        # 容器只声明内容高度；标签页本身由侧栏剩余空间撑开，内容多时内部滚动
        self.tag_container.setMinimumHeight(need)

    def _on_tag_chip_clicked(self, tag):
        self.current_view = "tag"
        self.current_tag = tag
        self.btn_refresh.setVisible(True)
        for btn in (self.view_all, self.view_static, self.view_dynamic,
                    self.view_fav, self.view_downloads):
            btn.setChecked(False)
        self._update_nav_icons()
        self._refresh_source_list()
        self._refresh_tag_list()
        self._refresh_thumbnails()

    def _rescan(self):
        before = set(self.engine.all_images)
        self.engine.scan_images()
        added = [p for p in self.engine.all_images if p not in before]
        self._refresh_folder_list()
        self._refresh_tag_list()
        self._refresh_thumbnails()
        if added:
            self._start_auto_naming(added)

    # ---------- 缩略图 ----------

    def _sync_flow_height(self):
        """让滚动区域的内容高度随流式布局实时更新（避免残留滚动条）"""
        w = max(1, self.thumb_container.width())
        self.thumb_container.setMinimumHeight(self.flow.heightForWidth(w))

    def _clear_flow(self):
        # 先停掉还在拉取网络缩略图的线程，避免它往已销毁的卡片里写数据
        if self._thumb_loader is not None and self._thumb_loader.isRunning():
            self._thumb_loader.requestInterruption()
        for loader in getattr(self, "_online_thumb_loaders", set()).copy():
            if loader.isRunning():
                loader.requestInterruption()
        self._online_thumb_loaders.clear()
        if getattr(self, "_thumb_service", None) is not None:
            self._thumb_service.cancel()
        self._thumb_cards = {}

        while self.flow.count():
            item = self.flow.takeAt(0)
            w = item.widget()
            if w is not None:
                # 本地卡片放回池里复用，避免每次切页重建 40 个控件；
                # 在线卡片和空状态仍然延迟销毁。
                w.hide()
                if isinstance(w, ThumbnailWidget):
                    self._card_pool[w.image_path] = w
                    while len(self._card_pool) > 80:
                        oldest = next(iter(self._card_pool))
                        self._card_pool.pop(oldest).deleteLater()
                else:
                    w.deleteLater()
        self._thumb_widgets = []
        self._online_cards = []
        self._selected_card = None
        self.current_preview_path = None
        if getattr(self, "preview", None) is not None:
            self.preview.show_hint("选择一张壁纸查看预览",
                                   "单击预览大图 · 双击直接应用到桌面")

    def _cached_card_thumb(self, path):
        """读取静态图已缓存的卡片缩略图；没有缓存时返回 None。"""
        if os.path.splitext(path)[1].lower() in VIDEO_EXTS:
            return None
        cached = self._thumb_service.cached(
            path, CARD_THUMB_W, CARD_THUMB_H, 12, 2.0)
        if cached is None:
            return None
        pix = QPixmap.fromImage(cached)
        if pix.isNull():
            return None
        pix.setDevicePixelRatio(2.0)
        return pix

    def _make_thumb_card(self, path, thumb=None):
        """创建一张本地壁纸卡片并接好信号；卡片先不放进布局。"""
        card = ThumbnailWidget(
            path, self.engine.is_favorite(path), self.engine.get_tags(path),
            thumb=thumb, parent=self.thumb_container)
        card.clicked.connect(self._on_thumb_clicked)
        card.apply_requested.connect(self._on_apply_requested)
        card.open_large.connect(self._open_large)
        card.bg_reset_requested.connect(self._reset_window_bg)
        card.fav_clicked.connect(self._on_fav_toggled)
        card.tag_add_requested.connect(self._on_add_tag_requested)
        card.open_folder_requested.connect(self._open_in_explorer)
        card.rename_requested.connect(self._on_rename_display)
        card.rename_reset_requested.connect(self._on_rename_reset)
        card.set_display_name(self.engine.display_name(path))
        card.hide()
        return card

    def _refresh_thumbnails(self):
        self._clear_flow()

        if self.current_view == "online":
            self._load_online_wallpapers()
            return

        if self.current_view == "fav":
            images = self.engine.get_favorites()
        elif self.current_view == "downloads":
            images = self._download_images()
        elif self.current_view == "static":
            images = [p for p in self.engine.all_images
                      if os.path.splitext(p)[1].lower() not in VIDEO_EXTS]
        elif self.current_view == "dynamic":
            images = [p for p in self.engine.all_images
                      if os.path.splitext(p)[1].lower() in VIDEO_EXTS]
        elif self.current_view == "tag" and self.current_tag:
            images = self.engine.get_images_by_tag(self.current_tag)
        else:
            images = self.engine.all_images

        self._update_nav_counts()
        self.stats_label.setText("")

        max_show = 40
        shown = list(images[:max_show])
        thumb_tasks = []
        self.thumb_container.setUpdatesEnabled(False)
        try:
            for path in shown:
                ext = os.path.splitext(path)[1].lower()
                thumb = self._cached_card_thumb(path)
                if ext not in VIDEO_EXTS and thumb is None:
                    thumb_tasks.append((path, CARD_THUMB_W, CARD_THUMB_H, 12, 2.0))
                card = self._card_pool.pop(path, None)
                if card is None:
                    card = self._make_thumb_card(path, thumb)
                else:
                    card.set_favorite(self.engine.is_favorite(path))
                    card.set_tags(self.engine.get_tags(path))
                    card.set_selected(False)
                    card.refresh_accent()
                    if thumb is not None:
                        card.set_thumb_pixmap(thumb)
                    card.set_display_name(self.engine.display_name(path))
                self.flow.addWidget(card)
                self._thumb_widgets.append(card)
                self._thumb_cards[path] = card
                if ext in VIDEO_EXTS:
                    self._vthumbs.request(path)
        finally:
            self.thumb_container.setUpdatesEnabled(True)
        self._thumb_request_gen = (
            self._thumb_service.request(thumb_tasks) if thumb_tasks else -1)
        self._mark_bg_cards()

        if not shown:
            hint = "这个分类还没有壁纸"
            sub = "把壁纸放进文件夹，或点右上角刷新"
            if self.current_view == "fav":
                hint = "还没有收藏的壁纸"
                sub = "点击缩略图右上角的星标即可收藏"
            elif self.current_view == "downloads":
                hint = "还没有下载过在线壁纸"
                sub = "点左侧「360 壁纸」「必应每日壁纸」或「Deepin 精选」下载，完成后会自动出现在这里"
            elif self.current_view == "dynamic":
                hint = "动态壁纸分类下还没有文件"
                sub = "支持 mp4 / webm / mov / avi / mkv，放进已添加的文件夹即可"
            elif self.current_view == "static":
                hint = "静态壁纸分类下还没有文件"
                sub = "把 jpg / png / webp / bmp 等图片放进已添加的文件夹"
            empty = EmptyState(hint, sub)
            empty.setFixedWidth(max(420, self.scroll.viewport().width() - 8))
            self.flow.addWidget(empty)

        self._sync_flow_height()
        self.thumb_container.update()
        self.scroll.viewport().update()

    def _current_custom_source(self):
        base = self.online_source.split(":", 1)[0]
        if base.startswith("custom_"):
            return self.engine.get_custom_source(base)
        return None

    def _source_referer(self):
        source = self._current_custom_source()
        if source:
            return str(source.get("referer") or "")
        low = self.online_source.lower()
        if low.startswith("360") or "qhimg" in low or "qhimgs" in low:
            return "http://zhuti.360.cn/"
        return ""

    def _online_cache_key(self):
        base = self.online_source.split(":", 1)[0]
        key = self.online_source.replace(":", "_")
        if base == "pixabay":
            api_key = (self.engine.pixabay_api_key or "").strip()
            key += "_" + hashlib.md5(api_key.encode("utf-8")).hexdigest()[:10]
        elif base.startswith("custom_"):
            source = self.engine.get_custom_source(base)
            if source:
                key += "_" + WallpaperEngine.custom_source_cache_token(source)
        return "v1_" + key

    def _append_online_cards(self, items):
        start_idx = len(self._online_cards)
        tasks = []
        for offset, info in enumerate(items):
            info = dict(info)
            info.setdefault("title", "在线壁纸")
            info.setdefault("author", "")
            info.setdefault("resolution", "")
            thumb = info.get("thumb") or info.get("full") or ""
            card = OnlineThumbWidget(info)
            card.download_clicked.connect(self._on_download_online)
            card.preview_requested.connect(self._preview_online)
            card.local_open_requested.connect(self._open_local_online)
            local_path = self._find_downloaded_online(info)
            if local_path:
                card.mark_downloaded(local_path)
            self.flow.addWidget(card)
            self._online_cards.append(card)
            self._online_items.append(info)
            tasks.append((
                start_idx + offset, thumb, str(info.get("cookie") or "")))
        return tasks

    def _start_online_thumb_loader(self, tasks):
        if not tasks:
            return
        cookie = next(
            (str(item.get("cookie") or "") for item in self._online_items
             if item.get("cookie")), "")
        loader = OnlineThumbLoader(
            tasks, referer=self._source_referer(), cookie=cookie)
        loader.one.connect(self._on_online_thumb)
        loader.finished.connect(
            lambda l=loader: self._online_thumb_loaders.discard(l))
        self._online_thumb_loaders.add(loader)
        self._thumb_loader = loader
        loader.start()

    def _save_online_cache(self):
        if not self._online_items:
            return
        base = self.online_source.split(":", 1)[0]
        if base == "pixabay" and not (self.engine.pixabay_api_key or "").strip():
            return
        WallpaperEngine.save_online_list_cache(
            self._online_cache_key(), self._online_page,
            self._online_exhausted,
            [{k: v for k, v in item.items() if k != "cookie"}
             for item in self._online_items])

    def _restore_online_cache(self, payload):
        base = self.online_source.split(":", 1)[0]
        is_360 = base == "360"
        unique = []
        seen = set()
        for info in payload.get("items") or []:
            if not isinstance(info, dict) or not info.get("full"):
                continue
            key = info.get("full") or info.get("thumb") or ""
            if key in seen:
                continue
            seen.add(key)
            unique.append(info)
        if not unique:
            return False

        self._online_loading = False
        self._online_page = int(payload.get("page") or 0)
        self._online_exhausted = (bool(payload.get("exhausted"))
                                  if is_360 else True)
        self._online_seen = seen
        self._online_items = []
        self._online_more_hint = None
        self._online_count = None
        self._clear_flow()
        self.scroll.verticalScrollBar().setValue(0)

        tasks = self._append_online_cards(unique)
        self._online_count = len(self._online_cards)
        if is_360:
            self._source_counts["360"] = self._online_count
            if self._online_exhausted:
                self._source_plus.discard("360")
            else:
                self._source_plus.add("360")
        else:
            self._source_counts[base] = len(unique)
            self._source_plus.discard(base)
        self._update_source_counts()

        self.preview.show_hint("在线壁纸", "双击卡片或点右上角下载，下载后可在本地分类里应用")
        self.stats_label.setText("")
        self._start_online_thumb_loader(tasks)
        self._sync_flow_height()
        self.thumb_container.update()
        return True

    def _load_online_wallpapers(self, force=False):
        """首次进入/切换来源：优先恢复本地缓存；手动刷新才重新请求"""
        self._preview_url = None
        base = self.online_source.split(":", 1)[0]
        is_360 = base == "360"
        custom = self._current_custom_source()
        is_web = bool(custom and str(custom.get("kind") or "api") == "web")
        if base == "pixabay" and not (self.engine.pixabay_api_key or "").strip():
            self._show_pixabay_key_required()
            return

        if not force and not is_web:
            cached = WallpaperEngine.load_online_list_cache(
                self._online_cache_key())
            if cached and self._restore_online_cache(cached):
                return

        self._online_loading = False
        self._online_page = 0
        self._online_seen = set()
        self._online_items = []
        self._online_exhausted = not is_360
        self._online_more_hint = None
        self._clear_flow()
        self.scroll.verticalScrollBar().setValue(0)
        self._online_count = None

        # 先摆一排骨架卡片，别让用户对着空白等
        for _ in range(8):
            card = OnlineThumbWidget(
                {"title": "正在加载…", "author": "", "resolution": "", "thumb": "", "full": ""},
                loading=True)
            self.flow.addWidget(card)

        self.preview.show_hint("正在获取在线壁纸", f"{self._source_label()} · 首次加载可能需要几秒")
        self.stats_label.setText(f"正在连接 {self._source_label()}…")

        if self._online_loader is not None and self._online_loader.isRunning():
            self._online_loader.requestInterruption()
        if self._thumb_loader is not None and self._thumb_loader.isRunning():
            self._thumb_loader.requestInterruption()

        self._online_loading = True
        if is_web:
            if not WEB_SOURCE_AVAILABLE or WebSourceLoader is None:
                self._online_loading = False
                self._clear_flow()
                self.scroll.verticalScrollBar().setValue(0)
                empty = EmptyState(
                    "网页源不可用",
                    "当前构建没有 QtWebEngine，请使用含网页源的完整版")
                empty.setFixedWidth(max(420, self.scroll.viewport().width() - 8))
                self.flow.addWidget(empty)
                self.stats_label.setText("当前构建缺少 QtWebEngine")
                self._sync_flow_height()
                return
            self._online_loader = WebSourceLoader(
                custom, page=1, force=force, parent=self)
        else:
            self._online_loader = OnlineLoader(
                source=self.online_source, page=0,
                pixabay_key=self.engine.pixabay_api_key,
                custom_source=custom)
        self._online_loader.done.connect(self._on_online_loaded)
        self._online_loader.failed.connect(self._on_online_failed)
        self._online_loader.start()

    def _load_more_online(self):
        """360 壁纸滚动到底后追加下一页"""
        if self.current_view != "online":
            return
        if self.online_source.split(":", 1)[0] != "360":
            return
        if self._online_loading or self._online_exhausted:
            return
        if self._online_page >= 40:
            self._online_exhausted = True
            return

        self._online_loading = True
        self._online_page += 1
        self._show_online_more_hint()
        if self._online_loader is not None and self._online_loader.isRunning():
            self._online_loader.requestInterruption()
        self._online_loader = OnlineLoader(
            source=self.online_source, page=self._online_page,
            pixabay_key=self.engine.pixabay_api_key,
            custom_source=self._current_custom_source())
        self._online_loader.done.connect(self._on_online_loaded)
        self._online_loader.failed.connect(self._on_online_failed)
        self._online_loader.start()

    def _on_online_scroll(self, value):
        if self.current_view != "online":
            return
        if self.online_source.split(":", 1)[0] != "360":
            return
        bar = self.scroll.verticalScrollBar()
        if bar.maximum() - value <= 320:
            self._load_more_online()

    def _maybe_fill_online(self):
        if self.current_view != "online":
            return
        if self.online_source.split(":", 1)[0] != "360":
            return
        if self._online_loading or self._online_exhausted:
            return
        if self.scroll.verticalScrollBar().maximum() <= 0:
            self._load_more_online()

    def _show_online_more_hint(self):
        if self._online_more_hint is not None:
            return
        hint = QLabel("正在加载更多壁纸…")
        hint.setObjectName("onlineMoreHint")
        hint.setAlignment(Qt.AlignCenter)
        hint.setFixedSize(260, 32)
        self.flow.addWidget(hint)
        self._online_more_hint = hint
        self._sync_flow_height()
        self.flow.activate()
        self.thumb_container.updateGeometry()

    def _remove_online_more_hint(self):
        hint = self._online_more_hint
        if hint is None:
            return
        for i in range(self.flow.count()):
            item = self.flow.itemAt(i)
            if item is not None and item.widget() is hint:
                self.flow.takeAt(i)
                break
        hint.deleteLater()
        self._online_more_hint = None

    def _on_online_loaded(self, items):
        if self.current_view != "online" or self.sender() is not self._online_loader:
            return
        self._online_loading = False
        base = self.online_source.split(":", 1)[0]
        is_360 = base == "360"
        is_initial = not self._online_cards
        if is_initial:
            self._clear_flow()
            self._online_items = []
            self.scroll.verticalScrollBar().setValue(0)
        else:
            self._remove_online_more_hint()

        # 续载时过滤掉接口重复返回的条目
        unique = []
        for info in items:
            key = info.get("full") or info.get("thumb") or info.get("title") or ""
            if key and key in self._online_seen:
                continue
            if key:
                self._online_seen.add(key)
            unique.append(info)

        if not unique:
            self._online_exhausted = True
            self._save_online_cache()
            if is_initial:
                empty = EmptyState("这个分类暂时没有壁纸", "换一个分类，或稍后点刷新重试")
                empty.setFixedWidth(max(420, self.scroll.viewport().width() - 8))
                self.flow.addWidget(empty)
                self._sync_flow_height()
            return

        tasks = self._append_online_cards(unique)

        self._online_count = len(self._online_cards)
        if is_360:
            if len(unique) < OnlineLoader.PAGE_SIZE or self._online_page >= 40:
                self._online_exhausted = True
            self._source_counts["360"] = self._online_count
            if self._online_exhausted:
                self._source_plus.discard("360")
            else:
                self._source_plus.add("360")
        else:
            self._source_counts[base] = len(unique)
            self._source_plus.discard(base)
        self._update_source_counts()

        if is_initial:
            self.preview.show_hint("在线壁纸", "双击卡片或点右上角下载，下载后可在本地分类里应用")
        self.stats_label.setText("")
        self._save_online_cache()
        self._start_online_thumb_loader(tasks)
        self._sync_flow_height()
        self.thumb_container.update()
        QTimer.singleShot(120, self._maybe_fill_online)

    def _open_local_online(self, path):
        """在线卡片已下载：直接打开本地文件，不再走网络。"""
        if not path or not os.path.isfile(path):
            return
        self.current_preview_path = path
        self.preview.show_image(path, self.engine.display_name(path))

    def _preview_online(self, info):
        """在线壁纸双击预览：已下载时直接看本地文件，否则先用缩略图再异步取原图。"""
        local_path = self._find_downloaded_online(info) or info.get("local_path", "")
        if local_path and os.path.isfile(local_path):
            self._preview_url = None
            self._open_local_online(local_path)
            return
        url = info.get("full") or ""
        if not url:
            return
        self._preview_url = url
        self._preview_title = info.get("title") or "在线壁纸"
        self.current_preview_path = ""

        card = next((c for c in self._online_cards
                     if c.info.get("full") == url), None)
        res = (info.get("resolution") or "").replace("x", " × ").strip()
        sub = f"{res} · 正在加载原图…" if res else "正在加载原图…"
        if card is not None:
            pix = card.img_label.pixmap()
            if pix is not None and not pix.isNull():
                self.preview.show_pixmap(pix, self._preview_title, sub)
            else:
                self.preview.show_hint("正在加载原图", self._preview_title)
        else:
            self.preview.show_hint("正在加载原图", self._preview_title)

        base = os.environ.get("LOCALAPPDATA", os.path.expanduser("~"))
        cache_dir = os.path.join(base, "Paperly", "online_cache", "preview")
        os.makedirs(cache_dir, exist_ok=True)
        if not hasattr(self, "_preview_loaders"):
            self._preview_loaders = set()
        dl = Downloader(
            url, cache_dir,
            referer=(info.get("referer") or self._source_referer()),
            cookie=info.get("cookie") or "")
        dl.done.connect(lambda p, u=url: self._on_online_preview_ready(u, p))
        dl.failed.connect(lambda reason, u=url: self._on_online_preview_failed(u, reason))
        dl.finished.connect(lambda d=dl: self._preview_loaders.discard(d))
        self._preview_loaders.add(dl)
        self._preview_dl = dl
        dl.start()

    def _on_online_preview_ready(self, url, path):
        if getattr(self, "_preview_url", None) != url or not self.preview.isVisible():
            return
        self.preview.show_image(path, getattr(self, "_preview_title", "在线壁纸"))

    def _on_online_preview_failed(self, url, reason=""):
        if getattr(self, "_preview_url", None) != url or not self.preview.isVisible():
            return
        self.stats_label.setText("原图加载失败，已显示缩略图预览")

    def _on_online_thumb(self, idx, data):
        if self.current_view != "online" or self.sender() not in self._online_thumb_loaders:
            return
        if idx >= len(self._online_cards):
            return
        card = self._online_cards[idx]
        if data:
            card.set_thumb_bytes(data)
        else:
            card.set_thumb_error()

    def _show_pixabay_key_required(self):
        """Pixabay 未配置 Key 时不发空请求，直接给出设置入口提示。"""
        self._online_loading = False
        self._online_exhausted = True
        self._remove_online_more_hint()
        if self._online_loader is not None and self._online_loader.isRunning():
            self._online_loader.requestInterruption()
        if self._thumb_loader is not None and self._thumb_loader.isRunning():
            self._thumb_loader.requestInterruption()
        self._clear_flow()
        self.scroll.verticalScrollBar().setValue(0)
        self._online_count = 0
        self.stats_label.setText("Pixabay 需要 API Key")
        empty = EmptyState(
            "Pixabay 需要 API Key",
            "打开设置（Ctrl+,）→ 在线来源，粘贴免费 Key 后回来刷新")
        empty.setFixedWidth(max(420, self.scroll.viewport().width() - 8))
        self.flow.addWidget(empty)
        self.preview.show_hint("Pixabay 精选", "在设置 → 在线来源中填写 API Key")
        self._sync_flow_height()
        self.thumb_container.update()

    def _on_online_failed(self, reason=""):
        if self.current_view != "online" or self.sender() is not self._online_loader:
            return
        self._online_loading = False
        self._remove_online_more_hint()
        detail = (reason or "").strip()
        if len(detail) > 46:
            detail = detail[:44] + "…"

        # 续载失败时保留已经加载的卡片，只提示重试
        if self._online_cards:
            self._online_page = max(0, self._online_page - 1)
            self.stats_label.setText("加载更多失败，点右上角刷新重试")
            self._sync_flow_height()
            return

        self._clear_flow()
        self.scroll.verticalScrollBar().setValue(0)
        self._online_count = 0
        sub = detail or "检查网络后点左侧刷新，或换一个壁纸源"
        empty = EmptyState("在线壁纸加载失败", sub)
        empty.setFixedWidth(max(420, self.scroll.viewport().width() - 8))
        self.flow.addWidget(empty)
        self.stats_label.setText(f"{self._source_label()} 请求失败，点刷新重试")
        self._sync_flow_height()
        self.thumb_container.update()

    def _on_download_online(self, url, info=None):
        info = info or {}
        local_path = self._find_downloaded_online(info or url)
        if local_path:
            info["local_path"] = local_path
            for card in self._online_cards:
                if card.info.get("full") == url:
                    card.mark_downloaded(local_path)
                    break
            self.stats_label.setText(f"已下载到本地：{self.engine.display_name(local_path)}")
            return

        save_dir = self.engine.download_folder()
        os.makedirs(save_dir, exist_ok=True)
        if not hasattr(self, "_pending_dl_meta"):
            self._pending_dl_meta = {}
        self._pending_dl_meta[url] = info or {}

        if not hasattr(self, "_downloaders"):
            self._downloaders = set()
        dl = Downloader(url, save_dir,
                        referer=(info.get("referer") or self._source_referer()),
                        cookie=info.get("cookie") or "")
        dl.done.connect(lambda p: self._on_download_done(p, url))
        dl.failed.connect(lambda reason: self._on_download_failed(url, reason))
        dl.finished.connect(lambda d=dl: self._downloaders.discard(d))
        self._downloaders.add(dl)
        self._downloader = dl
        dl.start()

    def _download_alias(self, info, path):
        """新下载壁纸的中文显示名：必应用官方中文标题，360 用分类·月日，其余走自动命名"""
        src = info.get('source')
        if src == 'bing':
            t = (info.get('title') or '').strip()
            if t and t != '必应每日':
                return t
            stamp = str(info.get('id') or '')[4:8]
            return f"必应·{stamp}" if stamp else '必应每日'
        if src == '360':
            cid = self.online_source.split(':', 1)[1] if self.online_source.startswith('360:') else ''
            cat = dict(ONLINE_360_CATS).get(cid, '360壁纸')
            stamp = self.engine._auto_key(path)[1]
            base = f"{cat}·{stamp}" if stamp else cat
            n = sum(1 for v in self.engine.display_names.values()
                    if v == base or v.startswith(base + '·'))
            return f"{base}·{n + 1:02d}" if n else base
        if src == 'deepin':
            t = (info.get('title') or '').strip()
            if t:
                return t.replace('Deepin 精选', 'Deepin精选')
            return 'Deepin精选'
        if src in ('wallhaven', 'pixabay'):
            t = (info.get('title') or '').strip()
            prefix = 'Wallhaven' if src == 'wallhaven' else 'Pixabay'
            return f"{prefix}·{t}" if t else prefix
        if src and str(src).startswith('custom_'):
            meta = self._online_source_meta(str(src))
            prefix = (meta or {}).get('title') or '自定义'
            t = (info.get('title') or '').strip()
            return f"{prefix}·{t}" if t else prefix
        return ''

    # ---------- 新入库自动命名 ----------

    def _naming_api_cfg(self):
        return {
            "provider": self.engine.naming_provider,
            "base": (self.engine.naming_api_base or "").strip(),
            "key": (self.engine.naming_api_key or "").strip(),
            "model": (self.engine.naming_api_model or "").strip(),
            "style": self.engine.naming_style,
            "max_chars": self.engine.naming_max_chars,
            "prefix": (self.engine.naming_prefix or "").strip(),
        }

    def _start_auto_naming(self, paths):
        """对新入库的壁纸调用视觉接口生成显示名；只改显示名，不动文件"""
        if not self.engine.naming_auto:
            return
        cfg = self._naming_api_cfg()
        if not cfg["base"] or not cfg["key"] or not cfg["model"]:
            return
        todo = []
        for path in paths or []:
            if not path or path in self._auto_named:
                continue
            if self.engine.is_name_locked(path):
                continue  # 手动确认过的名称不覆盖
            if not os.path.isfile(path):
                continue
            self._auto_named.add(path)
            todo.append(path)
        if not todo:
            return
        tasks = [(i, p, "") for i, p in enumerate(todo)]
        worker = NamingWorker(tasks, cfg)
        worker.paths = todo
        worker.named.connect(
            lambda row, title, w=worker: self._on_auto_named(w.paths[row], title))
        worker.failed.connect(
            lambda row, reason, w=worker: self._on_auto_named_failed(
                w.paths[row], reason))
        worker.batch_done.connect(
            lambda ok, fail, n=len(todo): self._on_auto_naming_done(ok, fail, n))
        worker.finished.connect(
            lambda w=worker: self._auto_naming_workers.discard(w))
        self._auto_naming_workers.add(worker)
        worker.start()
        self.stats_label.setText(f"正在自动命名 {len(todo)} 张新壁纸…")

    def _on_auto_named(self, path, title):
        if self.engine.is_name_locked(path):
            return
        self.engine.set_display_name(path, title, lock=False, save=False)
        for card in getattr(self, "_thumb_widgets", []):
            if getattr(card, "image_path", "") == path:
                try:
                    card.set_display_name(self.engine.display_name(path))
                except RuntimeError:
                    pass

    def _on_auto_named_failed(self, path, reason):
        # 失败时保留原有显示名，不影响入库
        pass

    def _on_auto_naming_done(self, ok, fail, total):
        self.engine.save_config()
        if fail:
            self.stats_label.setText(
                f"自动命名完成：成功 {ok}，失败 {fail}（保留原名称）")
        else:
            self.stats_label.setText(f"自动命名完成：{ok} 张已生成显示名")

    def _on_download_done(self, path, url):
        path = os.path.abspath(path)
        added_dir = self.engine.ensure_in_library(path)
        self.engine.scan_images()

        # 找到扫描后的真实路径（大小写 / 短路径可能不同），打上「在线下载」标签
        target = os.path.normcase(path)
        actual = next((p for p in self.engine.all_images
                       if os.path.normcase(os.path.abspath(p)) == target), None)
        if actual is not None:
            tags = list(self.engine.tags.get(actual, []))
            if "在线下载" not in tags:
                tags.append("在线下载")
                self.engine.tags[actual] = tags
                self.engine.save_config()
            info = getattr(self, "_pending_dl_meta", {}).pop(url, None) or {}
            alias = self._download_alias(info, actual)
            if alias:
                self.engine.display_names[actual] = alias
                self.engine.save_config()
            # 开启自动命名时，新下载的壁纸交给视觉接口生成显示名
            self._start_auto_naming([actual])

        if added_dir:
            self._refresh_folder_list()
        self._refresh_tag_list()
        self._update_nav_counts()
        if self.current_view != "online":
            self._refresh_thumbnails()

        for card in self._online_cards:
            if card.info["full"] == url:
                card.mark_downloaded(actual or path)
                break

        if actual is not None:
            prefix = "已保存，目录已加入壁纸库" if added_dir else "已保存到壁纸库"
        else:
            prefix = "已保存"
        self.stats_label.setText(f"{prefix}：{self.engine.display_name(path)}")

    def _on_download_failed(self, url, reason=""):
        for card in self._online_cards:
            if card.info["full"] == url:
                card.mark_failed()
                break
        reason = (reason or "网络异常").strip()
        if len(reason) > 36:
            reason = reason[:34] + "…"
        self.stats_label.setText(f"下载失败：{reason} · 点卡片右上角重试")

    # ---------- 交互 ----------

    def _select_card(self, card):
        if self._selected_card is card:
            return
        if self._selected_card is not None:
            try:
                self._selected_card.set_selected(False)
            except RuntimeError:
                pass
        self._selected_card = card
        if card is not None:
            card.set_selected(True)

    def _select_card_for(self, path):
        for card in self._thumb_widgets:
            if isinstance(card, ThumbnailWidget) and card.image_path == path:
                self._select_card(card)
                return

    def _on_thumb_clicked(self, path):
        """单击缩略图：设为程序窗口背景"""
        self.current_preview_path = path
        self._set_window_bg(path)
        self._select_card_for(path)

    def _open_large(self, path):
        """双击缩略图 / 右键「查看大图」：全窗口查看"""
        self.current_preview_path = path
        self._select_card_for(path)
        self.preview.show_image(path, self.engine.display_name(path))

    def _on_rename_display(self, path):
        """右键「重命名显示名…」：只改界面显示，不动实际文件"""
        cur = self.engine.display_names.get(path, "")
        text, ok = QInputDialog.getText(
            self, "重命名显示名",
            "起一个中文显示名（只改界面显示，不动实际文件）：", text=cur)
        if ok and text.strip():
            self.engine.set_display_name(path, text.strip(), lock=True)
            self._refresh_thumbnails()
            self._reload_window_bg()

    def _on_rename_reset(self, path):
        """右键「恢复自动命名」：删除手动别名，回到 类别·月日 规则"""
        if self.engine.display_names.get(path) is not None or \
                self.engine.is_name_locked(path):
            self.engine.clear_display_name(path)
            self._refresh_thumbnails()
            self._reload_window_bg()

    def _on_apply_requested(self, path):
        """右键菜单「设为桌面壁纸」：直接应用，不打开大图"""
        self._apply_wallpaper(path)

    def _on_fav_toggled(self, path):
        self.engine.toggle_favorite(path)
        fav = self.engine.is_favorite(path)
        for card in self._thumb_widgets:
            if isinstance(card, ThumbnailWidget) and card.image_path == path:
                card.set_favorite(fav)
                break
        if self.current_view == "fav":
            self._refresh_thumbnails()

    def _open_in_explorer(self, path):
        try:
            os.startfile(os.path.dirname(path))
        except Exception:
            pass

    def _on_add_tag_requested(self, path):
        current = self.engine.get_tags(path)
        text, ok = QInputDialog.getText(
            self, "编辑标签",
            f"用逗号分隔多个标签（每个最多 6 个字符，不含 #）\n{os.path.basename(path)}",
            text=", ".join(current),
        )
        if not ok:
            return
        cleaned = []
        too_long = []
        for raw in text.replace("，", ",").split(","):
            tag = raw.strip().lstrip("#").strip()
            if not tag:
                continue
            if len(tag) > WallpaperEngine.TAG_MAX_LEN:
                too_long.append(tag)
                continue
            cleaned.append(tag)
        if too_long:
            QMessageBox.warning(
                self, "标签过长",
                f"每个标签最多 {WallpaperEngine.TAG_MAX_LEN} 个字符（不含 #）：\n"
                + "、".join(too_long))
            return
        for t in current:
            self.engine.remove_tag(path, t)
        for t in cleaned:
            self.engine.add_tag(path, t)
        self._refresh_tag_list()
        self._refresh_thumbnails()

    # ---------- 应用壁纸 ----------

    def _apply_wallpaper(self, path):
        ext = os.path.splitext(path)[1].lower()
        self._apply_request_gen += 1

        if ext in VIDEO_EXTENSIONS:
            if self.video_engine.play_video(path):
                self.engine.last_video = path
                self.engine.save_config()
                if self.engine.video_autoplay:
                    self._set_current_text("动态壁纸", self.engine.display_name(path))
                    self._set_video_pause_action(False)
                else:
                    self.video_engine.pause()
                    self._set_current_text("动态壁纸 · 已暂停", self.engine.display_name(path))
                    self._set_video_pause_action(True)
            else:
                detail = self.video_engine.last_error()
                message = "内置播放器没能挂到桌面图层上。\n\n"
                if detail:
                    message += f"原因：{detail}\n\n"
                message += (
                    "常见原因：\n"
                    "· Wallpaper Engine / Lively 等其他动态壁纸软件占用了桌面层，请先退出\n"
                    "· 资源管理器刚重启或异常，可稍等几秒或重启资源管理器后重试\n"
                    "· 系统或安全软件限制了桌面子窗口\n\n"
                    "如果仍失败，请到 GitHub Issues 反馈 Windows 版本、上面的原因和错误现象。"
                )
                QMessageBox.warning(self, "视频壁纸启用失败", message)
            return

        if self.video_engine.is_playing():
            self.video_engine.stop()
        if self.engine.last_video:
            self.engine.last_video = ''
            self.engine.save_config()

        monitors = WallpaperEngine.get_monitors()
        if self.display_mode == 1 and len(monitors) > 1 and len(self.engine.all_images) >= len(monitors):
            chosen = random.sample(self.engine.all_images, len(monitors))
            label = " + ".join(self.engine.display_name(p) for p in chosen)
            gen = self._apply_request_gen
            self._set_current_text("正在应用", label)
            self._apply_thread.request(gen, "multi", chosen, label)
            return

        label = self.engine.display_name(path)
        gen = self._apply_request_gen
        self._set_current_text("正在应用", label)
        self._apply_thread.request(gen, "single", path, label)

    def _on_wallpaper_applied(self, generation, ok, label):
        if generation != self._apply_request_gen:
            return
        if ok:
            self._set_current_text("当前壁纸", label)
        else:
            self._set_current_text("应用失败", label)

    def _set_current_text(self, prefix, name):
        lbl = getattr(self, "lbl_current", None)
        if lbl is not None:
            short = name if len(name) <= 34 else name[:32] + "…"
            lbl.setText(
                f'<span style="color:#5f6878">{prefix}</span>&nbsp;&nbsp;'
                f'<span style="color:#c8d1de">{short}</span>'
            )
            lbl.setToolTip(name)
        self.tray.setToolTip(f"朝暮 Paperly · {name}")

    def _set_video_pause_action(self, paused):
        act = getattr(self, "act_pause_video", None)
        if act is None:
            return
        act.setText("继续动态壁纸" if paused else "暂停动态壁纸")
        act.setIcon(ic.icon("play" if paused else "pause", 15, "#aab4c3"))

    def _toggle_video_pause(self):
        if not self.video_engine.is_playing():
            return
        cur_video = self.video_engine.current_video or ""
        name = self.engine.display_name(cur_video) if cur_video else ""
        if self.video_engine.is_paused():
            self.video_engine.resume()
            self._set_video_pause_action(False)
            self._set_current_text("动态壁纸", name)
        else:
            self.video_engine.pause()
            self._set_video_pause_action(True)
            self._set_current_text("动态壁纸 · 已暂停", name)

    def _stop_video_wallpaper(self):
        """停止动态壁纸，桌面回落到静态壁纸"""
        if not self.video_engine.is_playing():
            return
        self.video_engine.stop()
        if self.engine.last_video:
            self.engine.last_video = ''
            self.engine.save_config()
        self._set_video_pause_action(False)
        self._set_current_text("已停止", "动态壁纸已关闭")

    # ---------- 多显示器 ----------

    def _show_display_menu(self):
        menu = QMenu(self)
        act_all = menu.addAction(ic.icon("monitor", 15, "#aab4c3"), "所有显示器使用同一张")
        act_each = menu.addAction(ic.icon("grid", 15, "#aab4c3"), "每个显示器随机不同壁纸")
        act_all.setCheckable(True)
        act_each.setCheckable(True)
        act_all.setChecked(self.display_mode == 0)
        act_each.setChecked(self.display_mode == 1)

        action = menu.exec(self.btn_display.mapToGlobal(QPoint(0, -menu.sizeHint().height() - 4)))
        if action == act_all:
            self.display_mode = 0
            self.btn_display.setToolTip("多显示器：统一壁纸")
        elif action == act_each:
            self.display_mode = 1
            self.btn_display.setToolTip("多显示器：每屏不同")

    # ---------- 轮换 ----------

    def _build_timer(self):
        self.rotate_timer = QTimer(self)
        self.rotate_timer.timeout.connect(self._on_next)
        self._apply_timer_interval()

    def _apply_timer_interval(self):
        self.rotate_timer.setInterval(max(1, self.engine.interval_minutes) * 60 * 1000)

    def _set_play_state(self, playing):
        toggle = getattr(self, "act_toggle", None)
        if toggle is not None:
            toggle.setText("暂停轮换" if playing else "开始轮换")
            toggle.setIcon(ic.icon("pause" if playing else "play", 15, "#aab4c3"))

    def _on_play_pause(self):
        if self.rotate_timer.isActive():
            self.rotate_timer.stop()
            self.engine.auto_rotate = False
            self._set_play_state(False)
        else:
            self.rotate_timer.start()
            self.engine.auto_rotate = True
            self._set_play_state(True)
        self.engine.save_config()

    def _on_next(self):
        path = self.engine.next_wallpaper(apply=False)
        if path:
            self._apply_wallpaper(path)

    def _on_prev(self):
        path = self.engine.prev_wallpaper(apply=False)
        if path:
            self._apply_wallpaper(path)

    def _on_interval_changed(self, val):
        self.engine.interval_minutes = val
        self._apply_timer_interval()
        self.engine.save_config()

    def _on_shuffle_toggled(self, checked):
        self.engine.shuffle = checked
        self.engine.save_config()

    # ---------- 托盘 ----------

    def _build_tray(self):
        self.tray = QSystemTrayIcon(self)
        self.tray.setIcon(app_icon())
        self.tray.setToolTip("朝暮 Paperly")

        menu = QMenu()
        act_prev = menu.addAction(ic.icon("chevron-left", 15, "#aab4c3"), "上一张")
        act_next = menu.addAction(ic.icon("chevron-right", 15, "#aab4c3"), "下一张")
        menu.addSeparator()
        self.act_toggle = menu.addAction(ic.icon("pause", 15, "#aab4c3"), "暂停轮换")
        self.act_pause_video = menu.addAction(ic.icon("pause", 15, "#aab4c3"), "暂停动态壁纸")
        self.act_stop_video = menu.addAction(ic.icon("x", 15, "#aab4c3"), "停止动态壁纸")
        menu.addSeparator()
        act_show = menu.addAction(ic.icon("image", 15, "#aab4c3"), "打开主界面")
        act_settings = menu.addAction(ic.icon("settings", 15, "#aab4c3"), "设置…")
        act_quit = menu.addAction(ic.icon("x", 15, "#aab4c3"), "退出（保留动态壁纸）")
        act_quit_stop = menu.addAction(ic.icon("x", 15, "#aab4c3"), "退出并停止动态壁纸")

        act_prev.triggered.connect(self._on_prev)
        act_next.triggered.connect(self._on_next)
        self.act_toggle.triggered.connect(self._on_play_pause)
        self.act_pause_video.triggered.connect(self._toggle_video_pause)
        self.act_stop_video.triggered.connect(self._stop_video_wallpaper)
        act_show.triggered.connect(self._show_window)
        act_settings.triggered.connect(self._open_settings_from_tray)
        act_quit.triggered.connect(lambda _checked=False: self._quit_app(False))
        act_quit_stop.triggered.connect(lambda _checked=False: self._quit_app(True))

        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.messageClicked.connect(self._show_window)
        self._tray_notice_shown = False
        self.tray.show()

    def _on_tray_activated(self, reason):
        # 单击和双击都唤回窗口：只认双击会让习惯单击的用户以为程序打不开
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self._show_window()

    def _show_window(self):
        # 最大化状态下收进托盘时保持最大化；只有最小化才需要还原
        if self.isMinimized():
            self.showNormal()
        else:
            self.show()
        self.raise_()
        self.activateWindow()

    def _open_settings_from_tray(self):
        self._show_window()
        self._open_settings(toggle=False)

    def _stop_threads(self, timeout=2500):
        """退出前收掉后台线程，避免进程在关闭时崩溃"""
        for name in ("_thumb_loader", "_online_loader", "_downloader"):
            t = getattr(self, name, None)
            if t is not None and t.isRunning():
                t.requestInterruption()
                t.wait(timeout)
        service = getattr(self, "_thumb_service", None)
        if service is not None:
            service.stop()
        bg = getattr(self, "_bg_loader", None)
        if bg is not None:
            bg.stop()
            bg.wait(timeout)
        apply_thread = getattr(self, "_apply_thread", None)
        if apply_thread is not None:
            apply_thread.stop()
            apply_thread.wait(timeout)
        prepare_thread = getattr(self, "_prepare_thread", None)
        if prepare_thread is not None:
            prepare_thread.stop()
            prepare_thread.wait(timeout)
        for worker in getattr(self, "_auto_naming_workers", set()).copy():
            if worker.isRunning():
                worker.requestInterruption()
                worker.wait(timeout)

    def _on_video_thumb_ready(self, path):
        """某个视频的预览帧生成好了，刷新对应卡片"""
        for card in self._thumb_widgets:
            if isinstance(card, ThumbnailWidget) and card.image_path == path:
                card.refresh_thumb()

    def _prewarm_local_thumbs(self):
        """在线页停留时先把本地静态壁纸缩略图暖到磁盘，首次切回更快。"""
        if self.current_view != "online":
            return
        items = []
        for path in self.engine.all_images[:80]:
            if os.path.splitext(path)[1].lower() in VIDEO_EXTS:
                continue
            items.append((path, CARD_THUMB_W, CARD_THUMB_H, 12, 2.0))
        if items:
            self._thumb_service.request(items)

    def _prebuild_local_cards(self):
        """在线页空闲时预建前 40 张本地卡片，首次切页只做布局。"""
        if self.current_view != "online":
            return
        paths = []
        for path in self.engine.all_images:
            if len(paths) >= 40:
                break
            if os.path.splitext(path)[1].lower() not in VIDEO_EXTS:
                paths.append(path)
        self._prebuild_queue = paths
        self._prebuild_active = True
        self._prebuild_batch()

    def _prebuild_batch(self):
        if not getattr(self, "_prebuild_active", False):
            return
        if self.current_view != "online":
            self._prebuild_active = False
            return
        for _ in range(6):
            if not self._prebuild_queue:
                self._prebuild_active = False
                return
            path = self._prebuild_queue.pop(0)
            if path in self._card_pool or path in self._thumb_cards:
                continue
            thumb = self._cached_card_thumb(path)
            if thumb is None:
                # 没有缩略图缓存时不要预建空卡片；首次切页会走正常加载并补图
                continue
            card = self._make_thumb_card(path, thumb)
            self._card_pool[path] = card
            if len(self._card_pool) > 80:
                oldest = next(iter(self._card_pool))
                self._card_pool.pop(oldest).deleteLater()
        QTimer.singleShot(20, self._prebuild_batch)

    def _on_thumb_service_ready(self, path, image, generation):
        if generation != self._thumb_request_gen:
            return
        card = self._thumb_cards.get(path)
        if card is None:
            return
        pix = QPixmap.fromImage(image)
        if pix.isNull():
            return
        pix.setDevicePixelRatio(2.0)
        card.set_thumb_pixmap(pix)

    def _quit_app(self, stop_wallpaper=False):
        self._stop_threads()
        self._vthumbs.stop()
        self.preview.clear_video()
        if stop_wallpaper:
            self.video_engine.shutdown_host()
        else:
            # 断开 IPC 即可；独立宿主会继续持有桌面视频窗口
            self.video_engine.detach()
        self.tray.hide()
        QApplication.quit()

    # ---------- 窗口事件 ----------

    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(0, self.preview.resume_video)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.WindowStateChange:
            self._sync_titlebar_icons()
            # 最大化时窗口四角改回直角，还原后恢复圆弧
            if hasattr(self, "light"):
                maxed = self.isMaximized()
                if maxed != getattr(self, "_round_maxed", False):
                    self._round_maxed = maxed
                    self.setStyleSheet(self._style())
                    self.bg_layer.update()
            if self.isMinimized():
                self.preview.pause_video()
            elif self.isVisible():
                self.preview.resume_video()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_tag_scroll()
        self._position_top_actions()
        if (hasattr(self, "category_rail")
                and self.category_rail.isVisible()):
            self.category_rail.setGeometry(self._category_rail_rect())
        pv = getattr(self, "preview", None)
        tb = getattr(self, "titlebar", None)
        if pv is not None:
            # 大图覆盖层铺满标题栏以下的区域，标题栏始终可见可操作
            top = tb.height() if tb is not None else 0
            pv.setGeometry(QRect(0, top, self.width(),
                                 max(0, self.height() - top)))
        if self.current_view != "online" and not self._thumb_widgets:
            # 空状态随窗口宽度自适应
            changed = False
            for i in range(self.flow.count()):
                w = self.flow.itemAt(i).widget()
                if isinstance(w, EmptyState):
                    need = max(420, self.scroll.viewport().width() - 8)
                    if w.width() != need:
                        w.setFixedWidth(need)
                        changed = True
            if changed:
                self.flow.invalidate_hints()
            return
        # 窗口宽度变化时不需要重建卡片，FlowLayout 会自动重新分行居中

    def closeEvent(self, event):
        # 托盘不可用时不能隐藏窗口，否则程序失去入口，只能杀进程
        if self.engine.minimize_to_tray and QSystemTrayIcon.isSystemTrayAvailable():
            event.ignore()
            self.preview.pause_video()
            self.hide()
            # 只在本次运行第一次收起时提示，避免每次关闭都弹通知
            if not getattr(self, "_tray_notice_shown", False):
                self._tray_notice_shown = True
                self.tray.showMessage(
                    "朝暮 Paperly", "已最小化到系统托盘，单击托盘图标可重新打开",
                    QSystemTrayIcon.Information, 2000,
                )
        else:
            event.accept()
            self._quit_app()


# ============================================================
# 入口
# ============================================================
def main():
    try:
        return _run_main()
    except Exception:
        if _CRASH_LOG is not None:
            try:
                _CRASH_LOG.write(time.strftime("[%Y-%m-%d %H:%M:%S] 启动失败\n"))
                traceback.print_exc(file=_CRASH_LOG)
                _CRASH_LOG.flush()
            except Exception:
                pass
        # 壁纸宿主由主程序自动拉起，崩溃时不要弹窗打扰用户
        if "--wallpaper-host" not in sys.argv[1:]:
            try:
                QMessageBox.critical(
                    None, "朝暮 Paperly 启动失败",
                    "程序遇到错误，无法继续启动。\n\n"
                    f"错误日志：{CRASH_LOG_PATH or '（日志目录不可写）'}")
            except Exception:
                pass
        return 1


def _run_main():
    if "--wallpaper-host" in sys.argv[1:]:
        return run_wallpaper_host()

    _log_startup(
        f"启动 v{APP_VERSION} frozen={bool(getattr(sys, 'frozen', False))} "
        f"exe={sys.executable}")

    # QtWebEngine 要求共享 OpenGL 上下文；必须在 QApplication 之前设置。
    QApplication.setAttribute(Qt.AA_ShareOpenGLContexts, True)
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setWindowIcon(app_icon())

    guard = SingleInstanceGuard()
    if not guard.acquire():
        # 已有实例时静默退出是设计行为，但必须留痕，否则会被误判成闪退
        _log_startup("已有实例在运行，本次启动退出并唤醒已有窗口")
        return 0

    font = QFont("Microsoft YaHei UI")
    font.setPixelSize(12)
    app.setFont(font)

    if not QSystemTrayIcon.isSystemTrayAvailable():
        QMessageBox.warning(None, "警告", "系统托盘不可用")

    win = MainWindow()
    app.aboutToQuit.connect(win._stop_threads)
    guard.activated.connect(win._show_window)
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()

