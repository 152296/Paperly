"""
视频动态壁纸引擎

原生实现：QtMultimedia 解码 + QVideoSink 逐帧自绘，把窗口挂到
Explorer 的 WorkerW 图层，从而显示在桌面图标之下、静态壁纸之上。
Windows 桌面本质是窗口树（Progman / SHELLDLL_DefView / WorkerW），
向 Progman 发送 0x052C 让其派生 WorkerW，再把播放窗口 SetParent 进去。

播放器可以运行在独立宿主进程中，主界面通过本地 IPC 控制；这样关闭主界面
不会停止壁纸，主界面的刷新也不会阻塞视频解码。
"""

import ctypes
import ctypes.wintypes as wt
import json
import os
import subprocess
import sys
import time
from typing import Optional

from PySide6.QtCore import QObject, QRectF, QTimer, QUrl, Qt, Signal
from PySide6.QtGui import QImage, QPainter
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoSink
from PySide6.QtNetwork import QLocalSocket
from PySide6.QtWidgets import QWidget

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32

user32.FindWindowW.argtypes = [wt.LPCWSTR, wt.LPCWSTR]
user32.FindWindowW.restype = wt.HWND
user32.FindWindowExW.argtypes = [wt.HWND, wt.HWND, wt.LPCWSTR, wt.LPCWSTR]
user32.FindWindowExW.restype = wt.HWND
user32.SendMessageTimeoutW.argtypes = [
    wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM, wt.UINT, wt.UINT, ctypes.POINTER(wt.DWORD)
]
user32.SendMessageTimeoutW.restype = wt.LPARAM
user32.SetParent.argtypes = [wt.HWND, wt.HWND]
user32.SetParent.restype = wt.HWND
user32.GetParent.argtypes = [wt.HWND]
user32.GetParent.restype = wt.HWND
user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.GetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int]
user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.SetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_ssize_t]
user32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, ctypes.c_int, wt.UINT]
user32.SetWindowPos.restype = wt.BOOL
user32.IsWindow.argtypes = [wt.HWND]
user32.IsWindow.restype = wt.BOOL
user32.GetForegroundWindow.restype = wt.HWND
user32.MonitorFromWindow.argtypes = [wt.HWND, wt.DWORD]
user32.MonitorFromWindow.restype = wt.HANDLE
user32.GetMonitorInfoW.argtypes = [wt.HANDLE, ctypes.c_void_p]
user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.GetClassNameW.restype = ctypes.c_int
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
user32.GetWindowThreadProcessId.restype = wt.DWORD
user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
user32.ShowWindow.restype = wt.BOOL
user32.IsWindowVisible.argtypes = [wt.HWND]
user32.IsWindowVisible.restype = wt.BOOL
user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.GetWindowRect.restype = wt.BOOL
user32.GetClientRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.GetClientRect.restype = wt.BOOL
user32.GetWindow.argtypes = [wt.HWND, wt.UINT]
user32.GetWindow.restype = wt.HWND
user32.RedrawWindow.argtypes = [wt.HWND, ctypes.c_void_p, wt.HWND, wt.UINT]
user32.RedrawWindow.restype = wt.BOOL
user32.GetDC.argtypes = [wt.HWND]
user32.GetDC.restype = wt.HDC
user32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
user32.ReleaseDC.restype = ctypes.c_int
user32.SetLayeredWindowAttributes.argtypes = [wt.HWND, wt.DWORD, wt.BYTE, wt.DWORD]
user32.SetLayeredWindowAttributes.restype = wt.BOOL
gdi32.StretchDIBits.argtypes = [
    wt.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    ctypes.c_void_p, ctypes.c_void_p, wt.UINT, wt.DWORD,
]
gdi32.StretchDIBits.restype = ctypes.c_int
gdi32.GdiFlush.restype = wt.BOOL

GWL_STYLE, GWL_EXSTYLE = -16, -20
WS_CHILD, WS_POPUP = 0x40000000, 0x80000000
WS_EX_NOACTIVATE = 0x08000000
SWP_NOZORDER, SWP_NOACTIVATE, SWP_SHOWWINDOW = 0x0004, 0x0010, 0x0040
MONITOR_DEFAULTTONEAREST = 0x00000002
SW_HIDE, SW_SHOWNORMAL, SW_SHOW = 0, 1, 5
HWND_BOTTOM = 1
LWA_ALPHA = 0x2
BI_RGB = 0
DIB_RGB_COLORS = 0
SRCCOPY = 0x00CC0020
GW_HWNDNEXT, GW_HWNDPREV = 2, 3
RDW_INVALIDATE, RDW_ERASE, RDW_FRAME = 0x0001, 0x0004, 0x0400
RDW_ALLCHILDREN, RDW_UPDATENOW = 0x0080, 0x0100

WALLPAPER_HOST_NAME = "PaperlyWallpaperHost.v1"
WIN_BUILD = sys.getwindowsversion().build
# 诊断/兼容用：强制指定挂载层（不设置则自动）
# child / progman / progman_top / defview / top
LAYER_OVERRIDE = os.environ.get("PAPERLY_WP_LAYER", "").strip().lower()


def log_video(message: str):
    """把动态壁纸关键步骤写入 %LOCALAPPDATA%\\Paperly\\logs\\video.log，便于远程排查。"""
    try:
        base = os.path.join(
            os.environ.get("LOCALAPPDATA", os.path.expanduser("~")),
            "Paperly", "logs",
        )
        os.makedirs(base, exist_ok=True)
        with open(os.path.join(base, "video.log"), "a", encoding="utf-8") as f:
            f.write(time.strftime("[%Y-%m-%d %H:%M:%S] ") + message + "\n")
    except Exception:
        pass

# 桌面 Shell 自己的全屏窗口不能当成“全屏应用”，否则点击桌面会暂停壁纸
SHELL_WINDOW_CLASSES = {
    "Progman",
    "WorkerW",
    "SHELLDLL_DefView",
    "SysListView32",
    "Shell_TrayWnd",
    "Shell_SecondaryTrayWnd",
}


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT),
                ("rcWork", wt.RECT), ("dwFlags", wt.DWORD)]


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG),
        ("biPlanes", wt.WORD), ("biBitCount", wt.WORD),
        ("biCompression", wt.DWORD), ("biSizeImage", wt.DWORD),
        ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG),
        ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD),
    ]


class _BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", _BITMAPINFOHEADER), ("bmiColors", wt.DWORD * 3)]


def _virtual_screen():
    """整个虚拟桌面（多显示器合并）的物理像素范围"""
    x = user32.GetSystemMetrics(76)   # SM_XVIRTUALSCREEN
    y = user32.GetSystemMetrics(77)   # SM_YVIRTUALSCREEN
    w = user32.GetSystemMetrics(78)   # SM_CXVIRTUALSCREEN
    h = user32.GetSystemMetrics(79)   # SM_CYVIRTUALSCREEN
    if w <= 0 or h <= 0:
        w, h = 1920, 1080
    return x, y, w, h


def _progman_workerw(progman: int, timeout_ms: int = 800) -> int:
    """Win11 24H2+：WorkerW 变为 Progman 的子窗口。

    图标层 SHELLDLL_DefView 仍留在 Progman 下；返回不承载图标层的那个
    子 WorkerW 作为壁纸图层。24H2 上这个 WorkerW 是异步创建的，
    需要短暂轮询等待。
    """
    deadline = time.monotonic() + timeout_ms / 1000.0
    while True:
        worker = user32.FindWindowExW(progman, None, "WorkerW", None)
        while worker:
            if not user32.FindWindowExW(worker, None, "SHELLDLL_DefView", None):
                return int(worker)
            worker = user32.FindWindowExW(progman, worker, "WorkerW", None)
        if time.monotonic() >= deadline:
            return 0
        time.sleep(0.05)


def _probe_workerw(progman: int) -> int:
    """探测当前已经存在的壁纸 WorkerW，不发送 0x052C。

    24H2+ 优先找 Progman 的子 WorkerW；旧系统走经典的顶层同级 WorkerW。
    """
    if WIN_BUILD >= 26100 and progman:
        worker = _progman_workerw(progman, timeout_ms=0)
        if worker:
            return worker

    found = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def _enum(hwnd, _lparam):
        if user32.FindWindowExW(hwnd, None, "SHELLDLL_DefView", None):
            worker = user32.FindWindowExW(None, hwnd, "WorkerW", None)
            if worker:
                found.append(int(worker))
        return True

    user32.EnumWindows(_enum, 0)
    if found:
        return found[0]
    if progman and WIN_BUILD < 26100:
        return _progman_workerw(progman, timeout_ms=0)
    return 0


def find_workerw() -> int:
    """返回位于桌面图标层之后的那一个 WorkerW 窗口句柄。

    重要：0x052C 只在 WorkerW 缺失时发送。对已经存在的 raised WorkerW
    重复发送会让 Explorer 重建整个桌面层级，并连带销毁已经挂进去的
    视频窗口——表现就是“挂载成功但桌面没有画面”。
    """
    progman = user32.FindWindowW("Progman", None)
    worker = _probe_workerw(progman)
    if worker:
        log_video(f"find_workerw build={WIN_BUILD} progman={progman} existing={worker}")
        return worker
    if not progman:
        log_video(f"find_workerw build={WIN_BUILD} progman=0 未找到")
        return 0

    res = wt.DWORD()
    # 仅在缺失时让 Explorer 派生出 WorkerW（未文档化消息）
    user32.SendMessageTimeoutW(progman, 0x052C, 0, 0, 0, 1000, ctypes.byref(res))
    user32.SendMessageTimeoutW(progman, 0x052C, 0xD, 1, 0, 1000, ctypes.byref(res))
    # WorkerW 由 Explorer 异步创建，重试 10 × 100ms
    for _ in range(10):
        worker = _probe_workerw(progman)
        if worker:
            log_video(f"find_workerw build={WIN_BUILD} progman={progman} created={worker}")
            return worker
        time.sleep(0.1)
    log_video(f"find_workerw build={WIN_BUILD} progman={progman} worker=0 未找到")
    return 0


def _refresh_desktop_icons(worker: int):
    """Win11 24H2+ 挂载后让图标层重绘一次。

    新版桌面切换会暂时盖上一层桌面快照，不重绘的话视频区域会显示成
    旧桌面/空洞；隐藏再显示 SHELLDLL_DefView 即可恢复。
    """
    if worker and not user32.IsWindow(worker):
        return
    progman = user32.FindWindowW("Progman", None)
    defview = 0
    if progman:
        defview = user32.FindWindowExW(progman, None, "SHELLDLL_DefView", None)
    if not defview and worker:
        defview = user32.FindWindowExW(worker, None, "SHELLDLL_DefView", None)
    if defview:
        log_video(f"refresh icons defview={defview} worker={worker}")
        listview = user32.FindWindowExW(defview, None, "SysListView32", None)
        if listview:
            user32.ShowWindow(listview, SW_HIDE)
        user32.ShowWindow(defview, SW_HIDE)
        time.sleep(0)
        user32.ShowWindow(defview, SW_SHOWNORMAL)
        if listview:
            user32.ShowWindow(listview, SW_SHOWNORMAL)
        # 强制整个图标层（含图标列表）重绘，清掉桌面切换留下的快照
        user32.RedrawWindow(
            defview, None, None,
            RDW_INVALIDATE | RDW_ERASE | RDW_FRAME
            | RDW_ALLCHILDREN | RDW_UPDATENOW)
        try:
            ctypes.windll.dwmapi.DwmFlush()
        except Exception:
            pass
    else:
        log_video(f"refresh icons: defview=0 worker={worker}")


def _log_window(tag: str, hwnd: int):
    """把窗口的关键状态写入日志，用于远程判断桌面层结构。"""
    rect = wt.RECT()
    client = wt.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    user32.GetClientRect(hwnd, ctypes.byref(client))
    style = int(user32.GetWindowLongPtrW(hwnd, GWL_STYLE))
    exstyle = int(user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE))
    prev = user32.GetWindow(hwnd, GW_HWNDPREV)
    nxt = user32.GetWindow(hwnd, GW_HWNDNEXT)
    log_video(
        f"{tag} class={_window_class(hwnd)} hwnd={hwnd} "
        f"visible={bool(user32.IsWindowVisible(hwnd))} "
        f"style=0x{style & 0xFFFFFFFF:08x} exstyle=0x{exstyle & 0xFFFFFFFF:08x} "
        f"parent={user32.GetParent(hwnd)} "
        f"z_prev={_window_class(prev)}/{prev} z_next={_window_class(nxt)}/{nxt} "
        f"rect=({rect.left},{rect.top},{rect.right - rect.left},{rect.bottom - rect.top}) "
        f"client={client.right - client.left}x{client.bottom - client.top}"
    )


def _dump_desktop_tree(worker: int, video: int):
    """24H2+ 诊断：记录 Progman 子窗口与视频窗口的实际状态。"""
    if not user32.IsWindow(worker) or not user32.IsWindow(video):
        log_video(f"diag skipped worker={worker} video={video}")
        return
    progman = user32.FindWindowW("Progman", None)
    log_video(f"diag progman={progman} worker={worker} video={video}")
    if progman:
        _log_window("diag progman", progman)
        child = user32.FindWindowExW(progman, None, None, None)
        while child:
            _log_window("diag progman_child", child)
            child = user32.FindWindowExW(progman, child, None, None)

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def _enum_top(hwnd, _lparam):
        if _window_class(hwnd) in ("WorkerW", "Progman"):
            _log_window("diag top", hwnd)
        return True

    user32.EnumWindows(_enum_top, 0)
    _log_window("diag worker", worker)
    _log_window("diag video", video)


def _find_defview(progman: int) -> int:
    """查找 SHELLDLL_DefView：24H2+ 在 Progman 下，旧系统在顶层 WorkerW 下。"""
    if progman:
        view = user32.FindWindowExW(progman, None, "SHELLDLL_DefView", None)
        if view:
            return int(view)
    hosts = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def _enum(hwnd, _lparam):
        if user32.FindWindowExW(hwnd, None, "SHELLDLL_DefView", None):
            hosts.append(hwnd)
        return True

    user32.EnumWindows(_enum, 0)
    if hosts:
        view = user32.FindWindowExW(hosts[0], None, "SHELLDLL_DefView", None)
        return int(view) if view else 0
    return 0


def _find_top_workerw() -> int:
    """返回经典方式下图标层后面的那个顶层 WorkerW。"""
    found = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def _enum(hwnd, _lparam):
        if user32.FindWindowExW(hwnd, None, "SHELLDLL_DefView", None):
            worker = user32.FindWindowExW(None, hwnd, "WorkerW", None)
            if worker:
                found.append(int(worker))
        return True

    user32.EnumWindows(_enum, 0)
    return found[0] if found else 0


def warmup_workerw():
    """后台预热桌面 WorkerW。

    Win11 24H2 下 WorkerW 可能不会随 0x052C 立即创建，而是在稍后异步出现；
    启动时提前触发，等用户真正应用视频壁纸时通常已经就绪。
    已有 WorkerW 时绝不重发 0x052C，避免 Explorer 重建桌面层级。
    """
    if WIN_BUILD < 26100:
        return
    progman = user32.FindWindowW("Progman", None)
    if not progman:
        return
    if _probe_workerw(progman):
        return
    res = wt.DWORD()
    user32.SendMessageTimeoutW(progman, 0x052C, 0, 0, 0, 1000, ctypes.byref(res))
    user32.SendMessageTimeoutW(progman, 0x052C, 0xD, 1, 0, 1000, ctypes.byref(res))
    for _ in range(10):
        time.sleep(0.1)
        if _probe_workerw(progman):
            return


def warmup_workerw_async():
    import threading
    threading.Thread(target=warmup_workerw, daemon=True).start()


def _window_class(hwnd: int) -> str:
    """读取窗口类名，失败时返回空字符串"""
    if not hwnd:
        return ""
    buf = ctypes.create_unicode_buffer(256)
    if not user32.GetClassNameW(hwnd, buf, len(buf)):
        return ""
    return buf.value


def _window_pid(hwnd: int) -> int:
    pid = wt.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


def _is_fullscreen_foreground(ignore_pids=()) -> bool:
    """前台窗口是否是真正的全屏应用。

    必须排除 Explorer 的桌面窗口：点击桌面空白处后，Progman / WorkerW 会成为
    前台窗口，而它们的矩形本来就覆盖整个显示器。不排除的话，动态壁纸会在每次
    点击桌面后误以为自己被全屏游戏遮挡，从而主动暂停。
    """
    fg = user32.GetForegroundWindow()
    if not fg:
        return False
    if not user32.IsWindowVisible(fg):
        return False

    # 桌面、任务栏等 Shell 窗口不是全屏应用
    if _window_class(fg) in SHELL_WINDOW_CLASSES:
        return False

    # 朝暮主程序和壁纸宿主自己的窗口也不应触发暂停
    ignored = {int(p) for p in ignore_pids if p}
    if _window_pid(fg) in ignored or _window_pid(fg) == os.getpid():
        return False

    rect = wt.RECT()
    if not user32.GetWindowRect(fg, ctypes.byref(rect)):
        return False
    hmon = user32.MonitorFromWindow(fg, MONITOR_DEFAULTTONEAREST)
    if not hmon:
        return False
    mi = _MONITORINFO()
    mi.cbSize = ctypes.sizeof(_MONITORINFO)
    if not user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
        return False
    mon = mi.rcMonitor
    width = rect.right - rect.left
    height = rect.bottom - rect.top
    return (rect.left <= mon.left and rect.top <= mon.top
            and rect.right >= mon.right and rect.bottom >= mon.bottom
            and width >= (mon.right - mon.left) and height >= (mon.bottom - mon.top))


class _WallpaperWindow(QWidget):
    """负责解码并在屏幕上绘制视频的窗口"""

    def __init__(self):
        # 不指定 Qt.Tool：Tool 窗口使用 CS_SAVEBITS 窗口类，被跨进程
        # SetParent 为子窗口后，部分系统（Win11 24H2/25H2）不会重绘，
        # 表现为“挂载成功但画面不可见”。普通无边框窗口没有这个限制。
        super().__init__(None, Qt.FramelessWindowHint
                         | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_OpaquePaintEvent, True)
        # 分层窗口：Win11 25H2 的桌面是 DirectComposition 合成，
        # 普通 GDI 子窗口不会被显示，分层窗口才能被 DWM 合成。
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self._image = QImage()
        self._last_frame_ts = 0.0

        self.sink = QVideoSink(self)
        self.sink.videoFrameChanged.connect(self._on_frame)

        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.audio.setVolume(0.0)          # 桌面壁纸默认静音
        self.player.setAudioOutput(self.audio)
        self.player.setVideoSink(self.sink)
        self.player.setLoops(QMediaPlayer.Infinite)   # 循环播放

    def load(self, path: str):
        self.player.setSource(QUrl.fromLocalFile(path))

    def _on_frame(self, frame):
        if frame.isValid():
            img = frame.toImage()
            if not img.isNull():
                if img.format() not in (QImage.Format_RGB32,
                                        QImage.Format_ARGB32):
                    img = img.convertToFormat(QImage.Format_RGB32)
                self._image = img
                self._last_frame_ts = time.monotonic()
                # 25H2 的桌面是 DirectComposition 合成，Qt 的 backing store
                # 不会再被合成；每帧直接把像素写进分层窗口 DC。
                self._gdi_blit()

    def frame_age(self) -> float:
        """距上一帧的秒数；0 表示还没有收到过任何帧。"""
        if not self._last_frame_ts:
            return 0.0
        return time.monotonic() - self._last_frame_ts

    def _gdi_blit(self):
        """用 GDI 把当前帧直接画到分层窗口 DC，绕开 Qt 合成管线。"""
        img = self._image
        if img is None or img.isNull():
            return
        if not self.isVisible():
            return
        hwnd = int(self.winId())
        # 必须用真实客户区的物理像素尺寸：Qt 的 width()/height() 是逻辑像素，
        # 在 125%/150% 缩放下会比实际窗口小，导致画面只铺左上角一块。
        client = wt.RECT()
        user32.GetClientRect(hwnd, ctypes.byref(client))
        w = client.right - client.left
        h = client.bottom - client.top
        if w <= 1 or h <= 1:
            return
        iw, ih = img.width(), img.height()
        if iw <= 0 or ih <= 0:
            return
        scale = max(w / float(iw), h / float(ih))
        tw, th = max(1, int(iw * scale)), max(1, int(ih * scale))
        dx, dy = (w - tw) // 2, (h - th) // 2
        bmi = _BITMAPINFO()
        hdr = bmi.bmiHeader
        hdr.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        hdr.biWidth = iw
        hdr.biHeight = -ih          # top-down
        hdr.biPlanes = 1
        hdr.biBitCount = 32
        hdr.biCompression = BI_RGB
        try:
            ptr = ctypes.addressof(ctypes.c_char.from_buffer(img.bits()))
        except Exception:
            return
        dc = user32.GetDC(hwnd)
        if not dc:
            return
        try:
            gdi32.StretchDIBits(
                dc, dx, dy, tw, th, 0, 0, iw, ih,
                ctypes.c_void_p(ptr), ctypes.byref(bmi),
                DIB_RGB_COLORS, SRCCOPY)
            gdi32.GdiFlush()
        finally:
            user32.ReleaseDC(hwnd, dc)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.fillRect(self.rect(), Qt.black)
        img = self._image
        if img.isNull():
            return
        iw, ih = img.width(), img.height()
        if iw <= 0 or ih <= 0:
            return
        # 等比裁剪铺满（cover），避免黑边
        w, h = self.width(), self.height()
        scale = max(w / iw, h / ih)
        tw, th = iw * scale, ih * scale
        p.drawImage(QRectF((w - tw) / 2, (h - th) / 2, tw, th), img,
                    QRectF(0, 0, iw, ih))


class NativeVideoWallpaper(QObject):
    """把窗口挂进 WorkerW 的原生视频壁纸实现"""

    policyPausedChanged = Signal(bool)
    stateChanged = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._win: Optional[_WallpaperWindow] = None
        self._path: Optional[str] = None
        self._worker = 0
        self._paused_by_policy = False
        self._ignore_pids = set()
        self._last_error = ""
        self.pause_on_fullscreen = True
        self._timer = QTimer(self)
        self._timer.setInterval(2000)
        self._timer.timeout.connect(self._tick)

    # ---------- 对外接口 ----------

    def is_playing(self) -> bool:
        return self._win is not None

    def is_paused(self) -> bool:
        if self._win is None:
            return False
        return self._win.player.playbackState() == QMediaPlayer.PausedState

    def last_error(self) -> str:
        return self._last_error

    def set_ignore_pids(self, pids):
        """忽略这些进程的前台窗口，避免朝暮自己触发全屏暂停"""
        self._ignore_pids = {int(p) for p in pids if p}

    def status(self) -> dict:
        win = self._win
        pos = 0
        dur = 0
        if win is not None:
            try:
                pos = int(win.player.position())
                dur = int(win.player.duration())
            except Exception:
                pass
        return {
            "playing": self.is_playing(),
            "paused": self.is_paused(),
            "paused_by_policy": bool(self._paused_by_policy),
            "path": self._path or "",
            "position": pos,
            "duration": dur,
            "error": self._last_error,
        }

    def play(self, path: str) -> bool:
        if not path or not os.path.isfile(path):
            self._last_error = "视频文件不存在或不可读"
            return False
        self.stop()

        worker = find_workerw()
        if LAYER_OVERRIDE in ("progman", "progman_top"):
            worker = int(user32.FindWindowW("Progman", None))
        elif LAYER_OVERRIDE == "defview":
            worker = _find_defview(int(user32.FindWindowW("Progman", None))) or worker
        elif LAYER_OVERRIDE == "top":
            worker = _find_top_workerw() or worker
        if not worker:
            self._last_error = "未找到桌面壁纸图层 WorkerW"
            return False
        log_video(f"play strategy={LAYER_OVERRIDE or 'auto'} path={path} "
                  f"worker={worker}")

        win = _WallpaperWindow()
        self._last_error = ""
        win.player.errorOccurred.connect(self._on_player_error)
        win.load(path)
        # 先在屏幕外创建原生窗口，避免挂载前闪一下
        win.move(-20000, -20000)
        win.resize(320, 180)
        win.show()
        if not self._attach(win, worker):
            win.player.stop()
            win.hide()
            win.deleteLater()
            self._last_error = "挂载到桌面图层失败"
            log_video(f"attach failed worker={worker}")
            return False

        self._win = win
        self._path = path
        self._worker = worker
        self._paused_by_policy = False
        win.player.play()
        win._last_frame_ts = time.monotonic()   # 从播放开始计，首帧超时也回滚
        self._timer.start()
        self.stateChanged.emit()
        log_video(f"play ok worker={worker}")
        if int(user32.GetWindowLongPtrW(worker, GWL_STYLE)) & WS_CHILD:
            hwnd = int(win.winId())
            _dump_desktop_tree(worker, hwnd)
            # 首帧绘制后再重绘图标层，避免桌面快照盖住视频
            QTimer.singleShot(500, lambda w=worker: _refresh_desktop_icons(w))
            QTimer.singleShot(1500, lambda w=worker: _refresh_desktop_icons(w))
            QTimer.singleShot(1800, lambda w=worker, h=hwnd: _dump_desktop_tree(w, h))
        return True

    def stop(self):
        self._timer.stop()
        win = self._win
        had_video = win is not None or self._path is not None
        self._win = None
        self._path = None
        self._worker = 0
        self._paused_by_policy = False
        self._last_error = ""
        if win is None:
            if had_video:
                self.stateChanged.emit()
            return
        try:
            win.player.stop()
            win.player.setSource(QUrl())
            user32.SetParent(int(win.winId()), None)
        except Exception:
            pass
        win.hide()
        win.deleteLater()
        if had_video:
            self.stateChanged.emit()

    def pause(self):
        if self._win is not None:
            self._win.player.pause()
            self.stateChanged.emit()

    def resume(self):
        if self._win is not None and not self._paused_by_policy:
            self._win.player.play()
            self.stateChanged.emit()

    def set_pause_on_fullscreen(self, enabled: bool):
        self.pause_on_fullscreen = bool(enabled)
        if not self.pause_on_fullscreen and self._win is not None and self._paused_by_policy:
            self._paused_by_policy = False
            self._win.player.play()
            self.policyPausedChanged.emit(False)
            self.stateChanged.emit()

    def _on_player_error(self, _error, error_string):
        self._last_error = str(error_string or "播放器错误")
        self.stateChanged.emit()

    # ---------- 内部实现 ----------

    def _attach(self, win: _WallpaperWindow, worker: int) -> bool:
        hwnd = int(win.winId())
        style = user32.GetWindowLongPtrW(hwnd, GWL_STYLE)
        style = (style & ~WS_POPUP) | WS_CHILD
        user32.SetWindowLongPtrW(hwnd, GWL_STYLE, style)
        ex = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE) | WS_EX_NOACTIVATE
        user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, ex)

        if user32.SetParent(hwnd, worker) is None and user32.GetParent(hwnd) != worker:
            return False

        embedded = bool(int(user32.GetWindowLongPtrW(worker, GWL_STYLE)) & WS_CHILD)
        if embedded and not user32.IsWindowVisible(worker):
            # 24H2 的 WorkerW 可能处于隐藏状态，子窗口会跟着不可见
            user32.ShowWindow(worker, SW_SHOW)
            log_video(f"worker hidden -> show {worker}")

        client = wt.RECT()
        user32.GetClientRect(worker, ctypes.byref(client))
        cw, ch = client.right - client.left, client.bottom - client.top
        if cw > 0 and ch > 0:
            x, y, w, h = 0, 0, cw, ch
        else:
            x, y, w, h = _virtual_screen()
        win.resize(320, 180)          # Qt 侧尺寸不重要，下面用物理像素定位
        insert_after = 0 if LAYER_OVERRIDE == "progman_top" else HWND_BOTTOM
        user32.SetWindowPos(hwnd, insert_after, x, y, w, h,
                            SWP_NOACTIVATE | SWP_SHOWWINDOW)
        user32.ShowWindow(hwnd, SW_SHOW)
        # 分层窗口用整体 alpha=255 合成，GDI 每帧写入即可刷新
        alpha_ok = user32.SetLayeredWindowAttributes(hwnd, 0, 255, LWA_ALPHA)
        log_video(f"layered hwnd={hwnd} alpha_ok={bool(alpha_ok)} "
                  f"err={ctypes.GetLastError()}")
        if embedded:
            _refresh_desktop_icons(worker)
        return True

    def _reattach(self) -> bool:
        """Explorer 重启或图层丢失后重建播放窗口"""
        path = self._path
        if not path:
            return False
        self.stop()
        return self.play(path)

    def _tick(self):
        win = self._win
        if win is None:
            return
        hwnd = int(win.winId())
        worker = self._worker
        need_rebuild = (not user32.IsWindow(worker)) or (not user32.IsWindow(hwnd))
        if not need_rebuild and user32.GetParent(hwnd) != worker:
            need_rebuild = True
        if need_rebuild:
            self._reattach()
            return

        # 媒体层异常停止时尝试恢复，避免窗口还在但画面永久停住
        try:
            if (win.player.playbackState() == QMediaPlayer.StoppedState
                    and not self._paused_by_policy and self._path):
                win.player.play()
        except Exception:
            pass

        # 播放器在跑却长时间没有新帧：回滚，避免桌面留下一张冻结的画面
        try:
            if (not self._paused_by_policy
                    and win.player.playbackState() == QMediaPlayer.PlayingState
                    and win.frame_age() > 5.0):
                self._last_error = "播放器没有输出视频帧"
                log_video("no frames for 5s, rollback")
                self.stop()
                return
        except Exception:
            pass

        obstructed = (_is_fullscreen_foreground(self._ignore_pids)
                      if self.pause_on_fullscreen else False)
        if obstructed and not self._paused_by_policy:
            self._paused_by_policy = True
            win.player.pause()
            self.policyPausedChanged.emit(True)
            self.stateChanged.emit()
        elif not obstructed and self._paused_by_policy:
            self._paused_by_policy = False
            win.player.play()
            self.policyPausedChanged.emit(False)
            self.stateChanged.emit()


class WallpaperHostClient(QObject):
    """与独立壁纸宿主进程通信的轻量 IPC 客户端。"""

    stateChanged = Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._socket = QLocalSocket(self)
        self._buffer = b""
        self._state = {}
        self._waiting_cmd = None
        self._waiting_reply = None
        self._spawn_attempted = False
        self._socket.readyRead.connect(self._on_ready_read)
        self._socket.disconnected.connect(self._on_disconnected)

    @property
    def connected(self) -> bool:
        return self._socket.state() == QLocalSocket.ConnectedState

    def _on_disconnected(self):
        self._buffer = b""
        self._waiting_cmd = None
        self._waiting_reply = None
        self._state = {}
        self.stateChanged.emit({})

    def _on_ready_read(self):
        data = bytes(self._socket.readAll())
        if data:
            self._buffer += data
        self._pump()

    def _pump(self):
        while b"\n" in self._buffer:
            raw, self._buffer = self._buffer.split(b"\n", 1)
            if not raw.strip():
                continue
            try:
                msg = json.loads(raw.decode("utf-8"))
            except Exception:
                continue
            kind = msg.get("event")
            if kind == "reply":
                if self._waiting_cmd and msg.get("cmd") == self._waiting_cmd:
                    self._waiting_reply = msg
                continue
            if kind == "state":
                self._state = msg
                self.stateChanged.emit(msg)

    def _write(self, payload: dict) -> bool:
        if not self.connected:
            return False
        data = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        try:
            self._socket.write(data)
            self._socket.flush()
            self._socket.waitForBytesWritten(500)
            return True
        except Exception:
            return False

    def connect_host(self, timeout_ms=300) -> bool:
        if self.connected:
            return True
        try:
            self._socket.abort()
            self._socket.connectToServer(WALLPAPER_HOST_NAME)
            if not self._socket.waitForConnected(timeout_ms):
                return False
            self._write({"cmd": "hello", "pid": os.getpid()})
            return True
        except Exception:
            return False

    def _spawn_host(self):
        if self._spawn_attempted:
            return
        self._spawn_attempted = True
        try:
            if getattr(sys, "frozen", False):
                program = sys.executable
                args = ["--wallpaper-host"]
                cwd = os.path.dirname(os.path.abspath(sys.executable))
            else:
                root = os.path.dirname(os.path.abspath(__file__))
                program = sys.executable
                args = [os.path.join(root, "main.py"), "--wallpaper-host"]
                cwd = root
            flags = 0
            if os.name == "nt":
                flags = 0x08000000 | 0x00000008 | 0x00000200  # NO_WINDOW | DETACHED | NEW_GROUP
            subprocess.Popen(
                [program] + args,
                cwd=cwd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=flags,
                close_fds=True,
            )
        except Exception:
            pass

    def ensure_host(self, timeout_ms=4000) -> bool:
        if self.connect_host(250):
            return True
        self._spawn_host()
        deadline = time.monotonic() + timeout_ms / 1000.0
        while time.monotonic() < deadline:
            time.sleep(0.08)
            if self.connect_host(120):
                return True
        return False

    def request(self, cmd: str, timeout_ms=1600, **kwargs) -> dict:
        if not self.connect_host(300):
            return {}
        self._waiting_cmd = cmd
        self._waiting_reply = None
        if not self._write({"cmd": cmd, **kwargs}):
            self._waiting_cmd = None
            return {}
        deadline = time.monotonic() + timeout_ms / 1000.0
        while time.monotonic() < deadline:
            if self._waiting_reply is not None:
                result = self._waiting_reply
                self._waiting_cmd = None
                self._waiting_reply = None
                return result
            self._socket.waitForReadyRead(100)
            # waitForReadyRead 在某些 Qt 版本中不一定触发 readyRead，主动收一次
            self._on_ready_read()
            if self._waiting_reply is not None:
                result = self._waiting_reply
                self._waiting_cmd = None
                self._waiting_reply = None
                return result
        self._waiting_cmd = None
        return {}

    def detach(self):
        """只断开 IPC，不向宿主发送停止命令。"""
        try:
            if self.connected:
                self._socket.disconnectFromServer()
                self._socket.waitForDisconnected(300)
        except Exception:
            pass
        self._buffer = b""
        self._waiting_cmd = None
        self._waiting_reply = None


class VideoWallpaperEngine(QObject):
    """动态壁纸入口：优先使用独立宿主进程，宿主不可用时退回进程内实现。"""

    stateChanged = Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.pause_fullscreen = True
        self.current_video: Optional[str] = None
        self._host_mode = False
        self._host_state = {}
        self._client = WallpaperHostClient(self)
        self._client.stateChanged.connect(self._on_host_state)
        self._local = NativeVideoWallpaper(self)
        self._local.stateChanged.connect(self._publish_local_state)
        self._local.policyPausedChanged.connect(lambda _paused: self._publish_local_state())

    def _on_host_state(self, state: dict):
        self._host_state = state or {}
        if self._host_state.get("path"):
            self.current_video = self._host_state["path"]
        if self._host_state.get("playing"):
            self._host_mode = True
        elif not self._host_state:
            self._host_mode = False
        self.stateChanged.emit(self._host_state)

    def _publish_local_state(self):
        if not self._host_mode:
            self.stateChanged.emit(self._local.status())

    def refresh_status(self):
        """只连接已存在的宿主，不主动启动新进程。"""
        if self._client.connect_host(250):
            reply = self._client.request("status", timeout_ms=500)
            if reply:
                self._on_host_state(reply)

    def play_video(self, video_path: str) -> bool:
        if not os.path.isfile(video_path):
            log_video(f"engine play: 文件不存在 {video_path}")
            return False
        log_video(f"engine play start {video_path}")
        host_ok = self._client.ensure_host()
        log_video(f"engine ensure_host={host_ok}")
        if host_ok:
            reply = self._client.request(
                "play", path=video_path, pause_fullscreen=self.pause_fullscreen,
                timeout_ms=3000)
            log_video(f"engine host reply ok={reply.get('ok')} "
                      f"error={reply.get('error')}")
            if reply.get("ok"):
                self._host_mode = True
                self.current_video = video_path
                self._on_host_state(reply)
                return True
        # 宿主启动失败时保持原有进程内实现作为兜底
        local_ok = self._local.play(video_path)
        log_video(f"engine local play={local_ok} error={self._local.last_error()}")
        if local_ok:
            self._host_mode = False
            self.current_video = video_path
            self._publish_local_state()
            return True
        return False

    def stop(self):
        if self._client.connected:
            self._client.request("stop")
            self._host_mode = False
            self.current_video = None
            self._host_state = {}
            self.stateChanged.emit({})
            self._local.stop()
            return
        self._local.stop()
        self.current_video = None
        self._publish_local_state()

    def pause(self):
        if self._host_mode:
            self._client.request("pause")
        else:
            self._local.pause()

    def resume(self):
        if self._host_mode:
            self._client.request("resume")
        else:
            self._local.resume()

    def set_pause_on_fullscreen(self, enabled: bool):
        self.pause_fullscreen = bool(enabled)
        self._local.set_pause_on_fullscreen(self.pause_fullscreen)
        if self._client.connected:
            self._client.request("set_fullscreen", enabled=self.pause_fullscreen)

    def is_playing(self) -> bool:
        if self._host_mode:
            return bool(self._host_state.get("playing"))
        return self._local.is_playing()

    def is_paused(self) -> bool:
        if self._host_mode:
            return bool(self._host_state.get("paused"))
        return self._local.is_paused()

    def last_error(self) -> str:
        if self._host_mode:
            return str(self._host_state.get("error") or "")
        return self._local.last_error()

    def status(self) -> dict:
        if self._host_mode:
            return dict(self._host_state)
        return self._local.status()

    def detach(self):
        """退出主程序时调用：保留宿主和动态壁纸。"""
        self._client.detach()

    def shutdown_host(self):
        """明确停止壁纸并结束宿主进程。"""
        if self._client.connected:
            self._client.request("shutdown", timeout_ms=800)
            self._client.detach()
        self._local.stop()
        self._host_mode = False
        self._host_state = {}
        self.current_video = None

