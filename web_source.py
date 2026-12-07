"""网页类自定义壁纸源：QtWebEngine 登录/渲染窗口与后台抓取器。"""
import os
import time
from urllib.parse import urlsplit

from PySide6.QtCore import QObject, QTimer, QUrl, Signal, Qt
from PySide6.QtWidgets import (
    QApplication, QDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QToolButton, QVBoxLayout, QWidget,
)

from wallpaper_engine import WallpaperEngine

WEB_SOURCE_AVAILABLE = False
WEB_SOURCE_ERROR = ""
QWebEngineView = None
QWebEnginePage = None
QWebEngineProfile = None
QWebEngineSettings = None
QWebEngineUrlRequestInterceptor = None
try:
    from PySide6.QtWebEngineCore import (
        QWebEnginePage, QWebEngineProfile, QWebEngineSettings,
        QWebEngineUrlRequestInterceptor,
    )
    from PySide6.QtWebEngineWidgets import QWebEngineView
    WEB_SOURCE_AVAILABLE = True
except Exception as exc:  # pragma: no cover - depends on packaged Qt
    WEB_SOURCE_ERROR = str(exc) or exc.__class__.__name__

_PROFILE = None
_INTERCEPTOR = None
_CAPTURED_COOKIES = {}
_ACTIVE_HEADERS = {}


def _header_text(value):
    if isinstance(value, str):
        return value
    try:
        raw = bytes(value)
        if raw:
            return raw.decode("utf-8", "replace")
    except Exception:
        pass
    return str(value or "")


if WEB_SOURCE_AVAILABLE:
    class _CookieCaptureInterceptor(QWebEngineUrlRequestInterceptor):
        """从真实页面请求里捕获 Cookie，用于登录态图片的后台下载。"""

        def interceptRequest(self, info):
            try:
                url = info.requestUrl()
                host = (url.host() or "").lower()
                headers = info.httpHeaders() or {}
                cookie = ""
                for key, value in headers.items():
                    if _header_text(key).lower() == "cookie":
                        cookie = _header_text(value)
                        break
                if host and cookie:
                    if len(_CAPTURED_COOKIES) > 300:
                        _CAPTURED_COOKIES.clear()
                    _CAPTURED_COOKIES[host] = cookie
                extra = _ACTIVE_HEADERS.get(host)
                if extra:
                    for key, value in extra.items():
                        key = str(key or "")
                        value = str(value or "")
                        if not key or not value or key.lower() == "cookie":
                            continue
                        try:
                            info.setHttpHeader(
                                key.encode("latin-1"), value.encode("utf-8"))
                        except Exception:
                            pass
            except Exception:
                pass


def _captured_cookie_for(url):
    try:
        host = (urlsplit(str(url or "")).hostname or "").lower()
    except Exception:
        return ""
    if not host:
        return ""
    if host in _CAPTURED_COOKIES:
        return _CAPTURED_COOKIES[host]
    for key, value in _CAPTURED_COOKIES.items():
        if host.endswith("." + key):
            return value
    return ""


def captured_cookie_for(url):
    """供设置窗口预览登录态图片时读取当前会话 Cookie。"""
    return _captured_cookie_for(url)


def _set_active_headers(source, url):
    _ACTIVE_HEADERS.clear()
    try:
        host = (urlsplit(str(url or "")).hostname or "").lower()
    except Exception:
        host = ""
    if not host:
        return
    headers = dict(source.get("headers") or {})
    referer = str(source.get("referer") or "").strip()
    if referer and not any(k.lower() == "referer" for k in headers):
        headers["Referer"] = referer
    if headers:
        _ACTIVE_HEADERS[host] = headers


def _clear_active_headers():
    _ACTIVE_HEADERS.clear()


def web_profile():
    """所有网页源共用一个持久化 Profile，登录一次即可长期复用。"""
    global _PROFILE
    if not WEB_SOURCE_AVAILABLE:
        raise RuntimeError(f"当前环境没有 QtWebEngine：{WEB_SOURCE_ERROR}")
    if _PROFILE is not None:
        return _PROFILE
    app = QApplication.instance()
    base = os.path.join(
        os.environ.get("LOCALAPPDATA", os.path.expanduser("~")),
        "Paperly", "web_profile")
    os.makedirs(base, exist_ok=True)
    profile = QWebEngineProfile("paperly_web", app)
    profile.setPersistentStoragePath(os.path.join(base, "storage"))
    profile.setCachePath(os.path.join(base, "cache"))
    profile.setPersistentCookiesPolicy(
        QWebEngineProfile.PersistentCookiesPolicy.AllowPersistentCookies)
    profile.setHttpUserAgent(
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/130.0.0.0 Safari/537.36")
    settings = profile.settings()
    for attr_name in ("JavascriptEnabled", "LocalStorageEnabled",
                      "AutoLoadImages", "WebGLEnabled"):
        try:
            settings.setAttribute(
                getattr(QWebEngineSettings.WebAttribute, attr_name), True)
        except Exception:
            pass
    global _INTERCEPTOR
    try:
        if _INTERCEPTOR is None:
            _INTERCEPTOR = _CookieCaptureInterceptor(profile)
            profile.setUrlRequestInterceptor(_INTERCEPTOR)
    except Exception:
        _INTERCEPTOR = None
    _PROFILE = profile
    return profile


def clear_web_storage():
    """清除网页源的 Cookie / 缓存，让用户重新登录。"""
    if not WEB_SOURCE_AVAILABLE:
        return
    profile = web_profile()
    try:
        profile.cookieStore().deleteAllCookies()
    except Exception:
        pass
    try:
        profile.clearHttpCache()
    except Exception:
        pass
    _CAPTURED_COOKIES.clear()


def _source_page_url(source, page=1):
    count = int(source.get("count") or 24)
    url, _headers = WallpaperEngine._custom_source_url(source, page, count)
    return url


def _cookie_text(value):
    if isinstance(value, str):
        return value
    try:
        raw = bytes(value)
        if raw:
            return raw.decode("utf-8", "replace")
    except Exception:
        pass
    return str(value or "")


def _cookie_header_for(cookies, url):
    """把 Qt 的 Cookie 列表筛成当前 URL 可用的 Cookie 请求头。"""
    try:
        parsed = urlsplit(str(url or ""))
        host = (parsed.hostname or "").lower()
        path = parsed.path or "/"
        secure = parsed.scheme == "https"
    except Exception:
        return ""
    if not host:
        return ""
    now = time.time()
    values = []
    for cookie in cookies or []:
        try:
            domain = _cookie_text(cookie.domain()).lstrip(".").lower()
            if domain and host != domain and not host.endswith("." + domain):
                continue
            cookie_path = _cookie_text(cookie.path()) or "/"
            if not path.startswith(cookie_path):
                continue
            if cookie.isSecure() and not secure:
                continue
            expires = cookie.expirationDate()
            if expires.isValid() and expires.toSecsSinceEpoch() < now:
                continue
            name = _cookie_text(cookie.name())
            if name:
                pair = f"{name}={_cookie_text(cookie.value())}"
                if pair not in values:
                    values.append(pair)
        except Exception:
            continue
    return "; ".join(values)


class WebSourceBrowser(QDialog):
    """让用户在真实浏览器里登录/翻页，然后读取当前渲染后的 HTML。"""

    def __init__(self, main, source, parent=None):
        super().__init__(parent or main)
        if not WEB_SOURCE_AVAILABLE:
            raise RuntimeError(f"QtWebEngine 不可用：{WEB_SOURCE_ERROR}")
        self.main = main
        self.source = dict(source or {})
        self.rendered_html = ""
        self.rendered_url = ""
        self.cookie_header = ""

        self.setObjectName("webSourceBrowser")
        self.setWindowTitle("打开网页并登录 · 壁纸源")
        self.setModal(True)
        screen = QApplication.primaryScreen()
        width, height = 1080, 760
        if screen is not None:
            geo = screen.availableGeometry()
            width = min(width, max(760, geo.width() - 80))
            height = min(height, max(560, geo.height() - 80))
        self.resize(width, height)
        self.setStyleSheet(main._style())

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(8)

        head = QHBoxLayout()
        title = QLabel("网页登录 / 抓取")
        title.setObjectName("settingsPageTitle")
        head.addWidget(title)
        hint = QLabel("登录或翻到目标页后，点右上角「读取当前页面」。")
        hint.setObjectName("rowDesc")
        head.addWidget(hint, 1)
        root.addLayout(head)

        toolbar = QWidget()
        bar = QHBoxLayout(toolbar)
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(6)
        self.btn_back = QToolButton()
        self.btn_back.setText("←")
        self.btn_back.setToolTip("后退")
        self.btn_back.clicked.connect(lambda: self.view.back())
        self.btn_forward = QToolButton()
        self.btn_forward.setText("→")
        self.btn_forward.setToolTip("前进")
        self.btn_forward.clicked.connect(lambda: self.view.forward())
        self.btn_reload = QToolButton()
        self.btn_reload.setText("↻")
        self.btn_reload.setToolTip("刷新")
        self.btn_reload.clicked.connect(lambda: self.view.reload())
        bar.addWidget(self.btn_back)
        bar.addWidget(self.btn_forward)
        bar.addWidget(self.btn_reload)
        self.edit_url = QLineEdit()
        self.edit_url.setObjectName("sourceInput")
        self.edit_url.returnPressed.connect(self._go)
        bar.addWidget(self.edit_url, 1)
        btn_go = QPushButton("打开")
        btn_go.setObjectName("setGhost")
        btn_go.clicked.connect(self._go)
        bar.addWidget(btn_go)
        btn_read = QPushButton("读取当前页面")
        btn_read.setObjectName("setPrimary")
        btn_read.clicked.connect(self._read_page)
        bar.addWidget(btn_read)
        root.addWidget(toolbar)

        page = QWebEnginePage(web_profile(), self)
        self.view = QWebEngineView(self)
        self.view.setPage(page)
        self.page = page
        self.page.loadFinished.connect(self._on_load_finished)
        self.page.urlChanged.connect(self._on_url_changed)
        root.addWidget(self.view, 1)

        footer = QHBoxLayout()
        self.lbl_status = QLabel("正在打开页面…")
        self.lbl_status.setObjectName("sourceStatus")
        footer.addWidget(self.lbl_status, 1)
        btn_cancel = QPushButton("取消")
        btn_cancel.setObjectName("setGhost")
        btn_cancel.clicked.connect(self.reject)
        footer.addWidget(btn_cancel)
        root.addLayout(footer)

        try:
            url = _source_page_url(self.source, 1)
            _set_active_headers(self.source, url)
            self.edit_url.setText(url)
            self.view.setUrl(QUrl(url))
        except Exception as exc:
            self.lbl_status.setText(f"无法打开：{exc}")

    def _go(self):
        url = self.edit_url.text().strip()
        if not url:
            return
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
        self.view.setUrl(QUrl(url))

    def _on_url_changed(self, url):
        if not self.edit_url.hasFocus():
            self.edit_url.setText(url.toString())

    def _on_load_finished(self, ok):
        self.lbl_status.setText(
            "页面已加载，可登录或翻页后读取。" if ok
            else "页面加载失败，可检查地址后重试。")

    def _read_page(self):
        self.lbl_status.setText("正在读取当前页面…")
        # 先取 document.cookie，登录态缩略图预览需要它；
        # 读取失败也继续取 DOM，不影响主流程。
        try:
            self.page.runJavaScript("document.cookie", self._on_cookie)
        except Exception:
            self.page.toHtml(self._on_html)

    def _on_cookie(self, result):
        self.cookie_header = str(result or "").strip()
        self.page.toHtml(self._on_html)

    def _on_html(self, html):
        html = str(html or "")
        if not html:
            self.lbl_status.setText("当前页面没有可读取内容。")
            return
        self.rendered_html = html
        self.rendered_url = self.page.url().toString()
        _clear_active_headers()
        self.accept()

    def closeEvent(self, event):
        _clear_active_headers()
        try:
            self.view.stop()
        except Exception:
            pass
        super().closeEvent(event)


class WebSourceLoader(QObject):
    """主窗口用的网页源后台加载器：加载 URL → 等 JS → toHtml → 解析。"""
    done = Signal(list)
    failed = Signal(str)

    def __init__(self, source, page=1, force=False, parent=None):
        super().__init__(parent)
        self.source = WallpaperEngine.normalize_custom_source(source)
        self.page_no = max(1, int(page))
        self.force = bool(force)
        self._active = False
        self._page = None
        self._cookies = []
        self._cookie_store = None
        self._js_cookie = ""
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._on_timeout)
        self._cookie_timer = QTimer(self)
        self._cookie_timer.setSingleShot(True)
        self._cookie_timer.timeout.connect(self._read_html_after_cookies)

    def start(self):
        if not WEB_SOURCE_AVAILABLE:
            self.failed.emit(f"QtWebEngine 不可用：{WEB_SOURCE_ERROR}")
            return
        self._active = True
        self._cookies = []
        self._js_cookie = ""
        try:
            self._cookie_store = web_profile().cookieStore()
            self._cookie_store.cookieAdded.connect(self._on_cookie_added)
        except Exception:
            self._cookie_store = None
        try:
            self._page = QWebEnginePage(web_profile(), self)
            self._page.loadFinished.connect(self._on_load_finished)
            url = _source_page_url(self.source, self.page_no)
            _set_active_headers(self.source, url)
            self._page.setUrl(QUrl(url))
            self._timer.start(45000)
        except Exception as exc:
            self._fail(str(exc) or exc.__class__.__name__)

    def isRunning(self):
        return self._active

    def requestInterruption(self):
        self.cancel()

    def cancel(self):
        self._active = False
        self._timer.stop()
        self._cookie_timer.stop()
        self._disconnect_cookie_store()
        _clear_active_headers()
        if self._page is not None:
            try:
                self._page.deleteLater()
            except Exception:
                pass
            self._page = None

    def _disconnect_cookie_store(self):
        if self._cookie_store is not None:
            try:
                self._cookie_store.cookieAdded.disconnect(self._on_cookie_added)
            except Exception:
                pass
            self._cookie_store = None

    def _on_cookie_added(self, cookie):
        if not self._active:
            return
        if len(self._cookies) < 400:
            self._cookies.append(cookie)

    def _on_load_finished(self, ok):
        if not self._active:
            return
        if not ok:
            self._fail("网页加载失败，可能是登录已过期或网络不可用")
            return
        # 给页面的 XHR / 懒加载一点时间，再读取最终 DOM。
        QTimer.singleShot(1400, self._read_html)

    def _read_html(self):
        if not self._active or self._page is None:
            return
        if self._cookie_store is None:
            self._read_js_cookie()
            return
        # Cookie 读取是异步的：保留页面加载期间收集到的 Cookie，再取 DOM。
        try:
            self._cookie_store.loadAllCookies()
        except Exception:
            self._read_js_cookie()
            return
        self._cookie_timer.start(500)

    def _read_js_cookie(self):
        if not self._active or self._page is None:
            return
        try:
            self._page.runJavaScript("document.cookie", self._on_js_cookie)
        except Exception:
            self._page.toHtml(self._on_html)

    def _on_js_cookie(self, result):
        if not self._active or self._page is None:
            return
        self._js_cookie = str(result or "").strip()
        self._page.toHtml(self._on_html)

    def _read_html_after_cookies(self):
        if not self._active or self._page is None:
            return
        # 某些 Qt 版本不会为已持久化的 Cookie 发 cookieAdded，
        # 再用 document.cookie 兜底（HttpOnly 仍然只能靠页面渲染）。
        self._read_js_cookie()

    def _on_html(self, html):
        if not self._active:
            return
        try:
            base_url = self._page.url().toString() if self._page else ""
            cookie_header = (
                _cookie_header_for(self._cookies, base_url)
                or self._js_cookie
                or _captured_cookie_for(base_url))
            items = WallpaperEngine.fetch_custom_web_list(
                self.source, str(html or ""), base_url,
                count=int(self.source.get("count") or 24),
                page=self.page_no, use_cache=False,
                cookie=cookie_header)
            for item in items:
                target = (item.get("full") or item.get("thumb") or base_url)
                item_cookie = (
                    _cookie_header_for(self._cookies, target)
                    or _captured_cookie_for(target)
                    or cookie_header)
                if item_cookie:
                    item["cookie"] = item_cookie
            cache_items = [
                {key: value for key, value in item.items() if key != "cookie"}
                for item in items
            ]
            WallpaperEngine.write_custom_source_cache(
                self.source, self.page_no,
                int(self.source.get("count") or 24), cache_items)
            self._emit_done(items)
        except Exception as exc:
            stale = WallpaperEngine.read_custom_source_cache(
                self.source, self.page_no,
                int(self.source.get("count") or 24), stale=True)
            if stale:
                self._emit_done(stale)
            else:
                self._fail(str(exc) or exc.__class__.__name__)

    def _emit_done(self, items):
        if not self._active:
            return
        self._active = False
        self._timer.stop()
        self._cookie_timer.stop()
        self._disconnect_cookie_store()
        _clear_active_headers()
        self.done.emit(list(items or []))

    def _fail(self, message):
        if not self._active:
            return
        self._active = False
        self._timer.stop()
        self._cookie_timer.stop()
        self._disconnect_cookie_store()
        _clear_active_headers()
        if str(self.source.get("kind") or "") == "web":
            stale = WallpaperEngine.read_custom_source_cache(
                self.source, self.page_no,
                int(self.source.get("count") or 24), stale=True)
            if stale:
                self.done.emit(list(stale))
                return
        self.failed.emit(str(message or "网页源加载失败"))

    def _on_timeout(self):
        self._fail("网页加载超时（45 秒），请检查登录状态或网络")
