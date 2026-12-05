"""朝暮 Paperly 缩略图服务。

目标：把本地图片的缩放/圆角解码从界面线程移到工作线程，并把结果持久化。
第一版界面仍保留固定卡片尺寸；只有缓存未命中时才异步补图，不再阻塞切页。
"""

from __future__ import annotations

import hashlib
import os
import queue
import threading
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from typing import Iterable, Optional, Tuple

from PySide6.QtCore import QObject, QSize, Qt, QThread, QRectF, Signal
from PySide6.QtGui import QImage, QImageReader, QPainter, QPainterPath


def _cache_dir() -> str:
    base = os.environ.get("LOCALAPPDATA", os.path.expanduser("~"))
    return os.path.join(base, "Paperly", "thumbs_v1")


def _cache_key(path: str, w: int, h: int, radius: int, dpr: float) -> str:
    try:
        mtime = int(os.path.getmtime(path) * 1_000_000_000)
    except OSError:
        mtime = 0
    raw = f"{os.path.normcase(os.path.abspath(path))}|{mtime}|{w}x{h}|{radius}|{dpr:.3f}"
    return hashlib.sha1(raw.encode("utf-8", "ignore")).hexdigest()


def cache_path(path: str, w: int, h: int, radius: int = 12, dpr: float = 2.0) -> str:
    return os.path.join(_cache_dir(), _cache_key(path, w, h, radius, dpr) + ".png")


def load_cached_image(path: str, w: int, h: int, radius: int = 12,
                      dpr: float = 2.0) -> Optional[QImage]:
    """只读缓存，不解码原图；缓存不存在时返回 None。"""
    target = cache_path(path, w, h, radius, dpr)
    if not os.path.isfile(target):
        return None
    try:
        image = QImage(target)
        if not image.isNull():
            return image
    except Exception:
        pass
    return None


def _render(path: str, w: int, h: int, radius: int, dpr: float) -> QImage:
    """缩放并裁成圆角图；返回物理像素图，由界面设置 devicePixelRatio。"""
    tw, th = max(1, int(round(w * dpr))), max(1, int(round(h * dpr)))
    reader = QImageReader(path)
    reader.setAutoTransform(True)
    size = reader.size()
    if size.isValid():
        reader.setScaledSize(size.scaled(QSize(tw, th),
                                         Qt.KeepAspectRatioByExpanding))
    image = reader.read()
    if image.isNull():
        # 某些格式的 size() 不可靠，退回普通读取后再缩放
        image = QImage(path)
        if image.isNull():
            raise ValueError("无法读取图片")
        image = image.scaled(tw, th, Qt.KeepAspectRatioByExpanding,
                             Qt.SmoothTransformation)

    out = QImage(tw, th, QImage.Format_ARGB32_Premultiplied)
    out.fill(Qt.transparent)
    painter = QPainter(out)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
    clip = QPainterPath()
    clip.addRoundedRect(0, 0, tw, th, radius * dpr, radius * dpr)
    painter.setClipPath(clip)

    iw, ih = image.width(), image.height()
    if iw > 0 and ih > 0:
        target_ratio = tw / float(th)
        src_ratio = iw / float(ih)
        if src_ratio > target_ratio:
            cw = int(ih * target_ratio)
            src = QRectF((iw - cw) / 2.0, 0, cw, ih)
        else:
            ch = int(iw / target_ratio)
            src = QRectF(0, (ih - ch) / 2.0, iw, ch)
        painter.drawImage(QRectF(0, 0, tw, th), image, src)
    painter.end()
    return out


class _ThumbThread(QThread):
    ready = Signal(str, QImage, int, str)
    failed = Signal(str, int)

    def __init__(self, tasks: "queue.Queue", state: "_ThumbState", workers: int = 4):
        super().__init__()
        self._tasks = tasks
        self._state = state
        self._workers = max(1, int(workers))
        self._stop = False

    def stop(self):
        self._stop = True
        self.requestInterruption()
        try:
            self._tasks.put_nowait(None)
        except Exception:
            pass

    def _one(self, generation: int, item: Tuple[str, int, int, int, float]):
        path, w, h, radius, dpr = item
        if self._stop or generation != self._state.generation:
            return
        target = cache_path(path, w, h, radius, dpr)
        cached = load_cached_image(path, w, h, radius, dpr)
        if cached is not None:
            self.ready.emit(path, cached, generation, target)
            return
        try:
            image = _render(path, w, h, radius, dpr)
        except Exception:
            self.failed.emit(path, generation)
            return
        try:
            os.makedirs(os.path.dirname(target), exist_ok=True)
            tmp = target + ".tmp"
            if image.save(tmp, "PNG"):
                os.replace(tmp, target)
        except Exception:
            pass
        if not self._stop and generation == self._state.generation:
            self.ready.emit(path, image, generation, target)

    def run(self):
        while not self._stop:
            try:
                task = self._tasks.get(timeout=0.25)
            except queue.Empty:
                continue
            if task is None:
                break
            generation, items = task
            if generation != self._state.generation:
                continue
            with ThreadPoolExecutor(max_workers=self._workers) as pool:
                list(pool.map(lambda item: self._one(generation, item), items))


class _ThumbState:
    def __init__(self):
        self.generation = 0


class ThumbnailService(QObject):
    """主线程门面：缓存命中可直接同步取，未命中交给后台线程。"""

    ready = Signal(str, QImage, int)
    failed = Signal(str, int)

    def __init__(self, parent=None, workers: int = 4):
        super().__init__(parent)
        self._state = _ThumbState()
        self._tasks: "queue.Queue" = queue.Queue()
        self._memory: "OrderedDict[str, QImage]" = OrderedDict()
        self._memory_limit = 320
        self._thread = _ThumbThread(self._tasks, self._state, workers)
        self._thread.ready.connect(self._on_ready)
        self._thread.failed.connect(self._on_failed)
        self._thread.start()
        self._lock = threading.Lock()

    def _remember(self, key: str, image: QImage):
        self._memory[key] = image
        self._memory.move_to_end(key)
        while len(self._memory) > self._memory_limit:
            self._memory.popitem(last=False)

    def _on_ready(self, path: str, image: QImage, generation: int, key: str):
        self._remember(key, image)
        if generation == self._state.generation:
            self.ready.emit(path, image, generation)

    def _on_failed(self, path: str, generation: int):
        if generation == self._state.generation:
            self.failed.emit(path, generation)

    def cached(self, path: str, w: int, h: int, radius: int = 12,
               dpr: float = 2.0) -> Optional[QImage]:
        key = cache_path(path, w, h, radius, dpr)
        image = self._memory.get(key)
        if image is not None:
            self._memory.move_to_end(key)
            return image
        image = load_cached_image(path, w, h, radius, dpr)
        if image is not None:
            self._remember(key, image)
        return image

    def request(self, items: Iterable[Tuple[str, int, int, int, float]]) -> int:
        """提交一批任务，返回 generation；新请求会让旧请求尽快失效。"""
        with self._lock:
            self._state.generation += 1
            generation = self._state.generation
        tasks = list(dict.fromkeys(items))
        if tasks:
            self._tasks.put((generation, tasks))
        return generation

    def cancel(self):
        with self._lock:
            self._state.generation += 1

    def stop(self):
        self._thread.stop()
        self._thread.wait(2500)
