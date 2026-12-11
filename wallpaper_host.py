"""朝暮 Paperly 独立动态壁纸宿主。

主程序退出后，宿主仍留在后台持有 WorkerW 中的视频窗口，因此动态壁纸不会
随着主窗口关闭而停止。宿主只通过本地 IPC 接受命令，不创建可见窗口。
"""

import json
import os
import sys

from PySide6.QtCore import QObject, QTimer
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication

from video_wallpaper import (
    NativeVideoWallpaper, WALLPAPER_HOST_NAME, log_video, warmup_workerw_async,
)


class WallpaperHostServer(QObject):
    def __init__(self):
        super().__init__()
        self.video = NativeVideoWallpaper()
        self.video.set_ignore_pids([os.getpid()])
        self.server = QLocalServer(self)
        self.server.newConnection.connect(self._on_new_connection)
        self._clients = []
        self._buffers = {}
        self.video.stateChanged.connect(self._broadcast_state)
        self.video.policyPausedChanged.connect(lambda _paused: self._broadcast_state())

    def start(self) -> bool:
        # 已有宿主时，新进程直接退出；主程序会连接已有实例
        if not self.server.listen(WALLPAPER_HOST_NAME):
            return False
        return True

    def _on_new_connection(self):
        while self.server.hasPendingConnections():
            sock = self.server.nextPendingConnection()
            if sock is None:
                continue
            self._clients.append(sock)
            self._buffers[sock] = b""
            sock.readyRead.connect(lambda s=sock: self._on_ready_read(s))
            sock.disconnected.connect(lambda s=sock: self._drop_client(s))
            self._send(sock, self._state_msg())

    def _drop_client(self, sock):
        if sock in self._clients:
            self._clients.remove(sock)
        self._buffers.pop(sock, None)
        sock.deleteLater()

    def _send(self, sock, payload: dict) -> bool:
        try:
            sock.write((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
            sock.flush()
            return True
        except Exception:
            return False

    def _broadcast_state(self):
        if not self._clients:
            return
        payload = self._state_msg()
        for sock in list(self._clients):
            self._send(sock, payload)

    def _state_msg(self) -> dict:
        return {"event": "state", **self.video.status()}

    def _on_ready_read(self, sock):
        buf = self._buffers.get(sock, b"") + bytes(sock.readAll())
        while b"\n" in buf:
            raw, buf = buf.split(b"\n", 1)
            if not raw.strip():
                continue
            try:
                msg = json.loads(raw.decode("utf-8"))
            except Exception:
                continue
            self._handle(sock, msg)
        self._buffers[sock] = buf

    def _reply(self, sock, cmd, ok=True, **extra):
        self._send(sock, {"event": "reply", "cmd": cmd, "ok": bool(ok),
                          **self.video.status(), **extra})

    def _handle(self, sock, msg: dict):
        cmd = msg.get("cmd")
        if cmd == "hello":
            try:
                pid = int(msg.get("pid") or 0)
                if pid:
                    ignore = {os.getpid(), pid}
                    self.video.set_ignore_pids(ignore)
            except Exception:
                pass
            self._reply(sock, cmd, True)
        elif cmd == "play":
            path = str(msg.get("path") or "")
            self.video.set_pause_on_fullscreen(bool(msg.get("pause_fullscreen", True)))
            ok = self.video.play(path)
            log_video(f"host play ok={ok} error={self.video.last_error()} path={path}")
            self._reply(sock, cmd, ok)
            self._broadcast_state()
        elif cmd == "pause":
            self.video.pause()
            self._reply(sock, cmd, True)
        elif cmd == "resume":
            self.video.resume()
            self._reply(sock, cmd, True)
        elif cmd == "stop":
            self.video.stop()
            self._reply(sock, cmd, True)
            self._broadcast_state()
        elif cmd == "set_fullscreen":
            self.video.set_pause_on_fullscreen(bool(msg.get("enabled", True)))
            self._reply(sock, cmd, True)
        elif cmd == "status":
            self._reply(sock, cmd, True)
        elif cmd == "shutdown":
            self._reply(sock, cmd, True)
            self.video.stop()
            QTimer.singleShot(80, QApplication.instance().quit)


def run_wallpaper_host() -> int:
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    log_video(f"host start pid={os.getpid()}")
    warmup_workerw_async()
    host = WallpaperHostServer()
    if not host.start():
        return 0
    return app.exec()
