"""
视频缩略图提取

做法：用 Qt Multimedia 播放视频，取播放到约 0.8 秒时的一帧，缩放到 640px 宽后
存成 JPEG 缓存（按 文件路径 + 修改时间 做 key）。之后每次启动直接读缓存，
不再重复解码。

队列串行执行，一次只开一个播放器，避免同时解码多个 1080p 视频把 CPU 打满。
"""

import hashlib
import os
from typing import List, Optional

from PySide6.QtCore import QObject, QTimer, QUrl, Qt, Signal
from PySide6.QtGui import QImage
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoSink

CACHE_DIR = os.path.join(
    os.environ.get("LOCALAPPDATA", os.path.expanduser("~")),
    "Paperly", "video_thumbs",
)


def cache_file(path: str) -> Optional[str]:
    """返回该视频对应的缓存图路径（不管文件是否存在）"""
    if not path or not os.path.isfile(path):
        return None
    try:
        mtime = int(os.path.getmtime(path))
    except OSError:
        return None
    key = hashlib.md5(f"{path.lower()}|{mtime}".encode("utf-8")).hexdigest()
    return os.path.join(CACHE_DIR, key + ".jpg")


def has_cache(path: str) -> bool:
    f = cache_file(path)
    return bool(f and os.path.isfile(f) and os.path.getsize(f) > 0)


class _Job:
    def __init__(self, path: str):
        self.path = path
        self.player: Optional[QMediaPlayer] = None
        self.sink: Optional[QVideoSink] = None
        self.audio: Optional[QAudioOutput] = None
        self.armed = False


class VideoThumbQueue(QObject):
    """串行地把视频的首个代表性画面截出来"""

    ready = Signal(str)     # 参数：视频路径（缓存已写好）
    failed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._queue: List[str] = []
        self._pending = set()
        self._job: Optional[_Job] = None
        self._timeout = QTimer(self)
        self._timeout.setSingleShot(True)
        self._timeout.timeout.connect(self._on_timeout)

    def request(self, path: str):
        if not path or path in self._pending:
            return
        self._pending.add(path)
        if has_cache(path):
            self.ready.emit(path)
            return
        self._queue.append(path)
        if self._job is None:
            self._start_next()

    def stop(self):
        self._queue.clear()
        self._cleanup()

    # ---------- 内部 ----------

    def _start_next(self):
        if not self._queue:
            self._job = None
            return
        path = self._queue.pop(0)
        job = _Job(path)
        job.player = QMediaPlayer(self)
        job.sink = QVideoSink(self)
        job.audio = QAudioOutput(self)
        job.audio.setVolume(0.0)
        job.player.setVideoSink(job.sink)
        job.player.setAudioOutput(job.audio)
        job.sink.videoFrameChanged.connect(self._on_frame)
        job.player.positionChanged.connect(self._on_position)
        job.player.setSource(QUrl.fromLocalFile(path))
        job.player.play()
        self._job = job
        self._timeout.start(9000)

    def _on_position(self, pos):
        job = self._job
        if job is not None and pos >= 600:
            job.armed = True

    def _on_frame(self, frame):
        job = self._job
        if job is None or not job.armed or not frame.isValid():
            return
        img = frame.toImage()
        if img.isNull() or img.width() < 8:
            return
        self._save(job, img)

    def _save(self, job: _Job, img: QImage):
        target = cache_file(job.path)
        ok = False
        if target:
            try:
                os.makedirs(CACHE_DIR, exist_ok=True)
                scaled = img.scaled(640, 640, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                ok = scaled.save(target, "JPG", 88)
            except Exception:
                ok = False
        path = job.path
        self._cleanup()
        if ok:
            self.ready.emit(path)
        else:
            self.failed.emit(path)
        self._start_next()

    def _on_timeout(self):
        job = self._job
        if job is None:
            return
        path = job.path
        self._cleanup()
        self.failed.emit(path)
        self._start_next()

    def _cleanup(self):
        self._timeout.stop()
        job = self._job
        self._job = None
        if job is None:
            return
        try:
            job.player.stop()
        except Exception:
            pass
        for obj in (job.player, job.sink, job.audio):
            if obj is not None:
                obj.deleteLater()
