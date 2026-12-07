"""
朝暮 Paperly - 壁纸引擎：负责图片扫描、壁纸设置、轮换逻辑
"""
import os
import sys
import ctypes
import random
import json
import time
import shutil
import hashlib
import base64
import re
import uuid
import threading
import urllib.request
import urllib.parse
import urllib.error
import socket
from pathlib import Path
from typing import List, Optional, Tuple

# Windows DPAPI：自定义源 API Key 落盘前用当前用户凭据加密，不引入额外依赖
_DPAPI_AVAILABLE = hasattr(ctypes, 'windll')


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ('cbData', ctypes.c_ulong),
        ('pbData', ctypes.POINTER(ctypes.c_char)),
    ]


def _dpapi_protect(text: str) -> str:
    if not text or not _DPAPI_AVAILABLE:
        return ''
    try:
        raw = text.encode('utf-8')
        buffer = ctypes.create_string_buffer(raw)
        data_in = _DATA_BLOB(
            len(raw), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
        data_out = _DATA_BLOB()
        ok = ctypes.windll.crypt32.CryptProtectData(
            ctypes.byref(data_in), ctypes.c_wchar_p('Paperly custom source'),
            None, None, None, 0x1, ctypes.byref(data_out))
        if not ok:
            return ''
        try:
            blob = ctypes.string_at(data_out.pbData, data_out.cbData)
        finally:
            ctypes.windll.kernel32.LocalFree(data_out.pbData)
        return base64.b64encode(blob).decode('ascii')
    except Exception:
        return ''


def _dpapi_unprotect(token: str) -> str:
    if not token or not _DPAPI_AVAILABLE:
        return ''
    try:
        raw = base64.b64decode(token.encode('ascii'))
        buffer = ctypes.create_string_buffer(raw)
        data_in = _DATA_BLOB(
            len(raw), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
        data_out = _DATA_BLOB()
        ok = ctypes.windll.crypt32.CryptUnprotectData(
            ctypes.byref(data_in), None, None, None, None, 0x1,
            ctypes.byref(data_out))
        if not ok:
            return ''
        try:
            blob = ctypes.string_at(data_out.pbData, data_out.cbData)
        finally:
            ctypes.windll.kernel32.LocalFree(data_out.pbData)
        return blob.decode('utf-8', 'ignore')
    except Exception:
        return ''

# 品牌标识
APP_DIR_NAME = 'Paperly'            # 配置 / 缓存目录名
LEGACY_DIR_NAME = 'WallpaperManager'  # 旧版目录名，首次启动时自动迁移
RUN_KEY_NAME = 'Paperly'            # 开机自启注册表值名


def migrate_legacy():
    """把旧版（WallpaperManager）的配置、缓存和开机自启迁移到新名字下，只执行一次"""
    appdata = os.environ.get('APPDATA', os.path.expanduser('~'))
    localappdata = os.environ.get('LOCALAPPDATA', os.path.expanduser('~'))

    # 1. 配置文件
    new_cfg_dir = os.path.join(appdata, APP_DIR_NAME)
    old_cfg_dir = os.path.join(appdata, LEGACY_DIR_NAME)
    new_cfg = os.path.join(new_cfg_dir, 'config.json')
    old_cfg = os.path.join(old_cfg_dir, 'config.json')
    if os.path.exists(old_cfg) and not os.path.exists(new_cfg):
        # 迁移失败（权限 / 磁盘问题）不应拖垮整个程序的启动
        try:
            os.makedirs(new_cfg_dir, exist_ok=True)
            shutil.copy2(old_cfg, new_cfg)
        except Exception:
            pass

    # 2. 本地缓存（在线壁纸缩略图、视频预览帧、UI 资源）
    for sub in ('online_cache', 'video_thumbs', 'ui'):
        old_dir = os.path.join(localappdata, LEGACY_DIR_NAME, sub)
        new_dir = os.path.join(localappdata, APP_DIR_NAME, sub)
        if os.path.isdir(old_dir) and not os.path.exists(new_dir):
            try:
                os.makedirs(os.path.dirname(new_dir), exist_ok=True)
                shutil.move(old_dir, new_dir)
            except Exception:
                pass

    # 3. 开机自启注册表项
    try:
        import winreg
        run_key = r"Software\Microsoft\Windows\CurrentVersion\Run"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, run_key, 0, winreg.KEY_READ) as key:
            try:
                old_cmd, _ = winreg.QueryValueEx(key, LEGACY_DIR_NAME)
            except FileNotFoundError:
                old_cmd = None
        if old_cmd:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, run_key, 0,
                                winreg.KEY_READ | winreg.KEY_SET_VALUE) as key:
                try:
                    winreg.QueryValueEx(key, RUN_KEY_NAME)
                    has_new = True
                except FileNotFoundError:
                    has_new = False
                if not has_new:
                    new_cmd = old_cmd.replace('壁纸管理.exe', 'Paperly.exe')
                    winreg.SetValueEx(key, RUN_KEY_NAME, 0, winreg.REG_SZ, new_cmd)
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, run_key, 0, winreg.KEY_SET_VALUE) as key:
                    winreg.DeleteValue(key, LEGACY_DIR_NAME)
            except FileNotFoundError:
                pass
    except Exception:
        pass


migrate_legacy()

# Windows API 常量
SPI_SETDESKWALLPAPER = 20
SPIF_UPDATEINIFILE = 0x01
SPIF_SENDCHANGE = 0x02

SUPPORTED_EXTENSIONS = {'.jpg', '.jpeg', '.png', '.bmp', '.webp', '.gif'}
VIDEO_EXTENSIONS = {'.mp4', '.webm', '.mov', '.avi', '.mkv'}
ALL_EXTENSIONS = SUPPORTED_EXTENSIONS | VIDEO_EXTENSIONS


def _desktop_target_size() -> Tuple[int, int]:
    """返回当前虚拟桌面的像素尺寸，用于避免把 4K/8K 原图整张写成 BMP。"""
    try:
        user32 = ctypes.windll.user32
        w = int(user32.GetSystemMetrics(78)) or int(user32.GetSystemMetrics(0))
        h = int(user32.GetSystemMetrics(79)) or int(user32.GetSystemMetrics(1))
        if w > 0 and h > 0:
            return w, h
    except Exception:
        pass
    return 1920, 1080


def _desktop_bmp_cache(image_path: str) -> str:
    """把图片按桌面尺寸转成 BMP，按源文件 mtime 缓存，重复应用同一张图直接复用。"""
    target_w, target_h = _desktop_target_size()
    try:
        mtime = int(os.path.getmtime(image_path))
    except OSError:
        mtime = 0
    cache_dir = os.path.join(
        os.environ.get('LOCALAPPDATA', os.path.expanduser('~')),
        APP_DIR_NAME, 'desktop_cache')
    os.makedirs(cache_dir, exist_ok=True)
    key = hashlib.sha1(
        f'{os.path.abspath(image_path)}|{mtime}|{target_w}x{target_h}'.encode('utf-8')
    ).hexdigest()[:20]
    bmp_path = os.path.join(cache_dir, key + '.bmp')
    if os.path.isfile(bmp_path) and os.path.getsize(bmp_path) > 0:
        return bmp_path

    from PIL import Image
    with Image.open(image_path) as img:
        # JPEG 可以在解码阶段直接降采样，避免先展开整张 8K 图
        try:
            img.draft('RGB', (target_w, target_h))
        except Exception:
            pass
        if img.mode != 'RGB':
            img = img.convert('RGB')
        if img.width > target_w or img.height > target_h:
            img.thumbnail((target_w, target_h), Image.Resampling.LANCZOS)
        # 准备线程和应用线程可能同时转同一张图，临时文件名带上线程号，
        # 最终 os.replace 是原子的，谁先完成都不会留下半个 BMP。
        tmp_path = f"{bmp_path}.{os.getpid()}.{threading.get_ident()}.tmp"
        img.save(tmp_path, 'BMP')
    os.replace(tmp_path, bmp_path)

    # 只保留最近 8 个桌面缓存，避免长期占用磁盘
    try:
        files = sorted(
            (os.path.join(cache_dir, n) for n in os.listdir(cache_dir) if n.endswith('.bmp')),
            key=os.path.getmtime, reverse=True)
        for old in files[8:]:
            os.remove(old)
    except Exception:
        pass
    return bmp_path


class WallpaperEngine:
    """朝暮 Paperly 核心引擎"""

    def __init__(self, config_path: str = None):
        self.wallpaper_folders: List[str] = []
        self.all_images: List[str] = []
        self.current_index: int = -1
        self.shuffle: bool = False
        self.interval_minutes: int = 30
        self.auto_rotate: bool = False
        self.favorites: set = set()
        self.tags: dict = {}  # {image_path: [tag1, tag2, ...]}
        self.tag_colors: dict = {}  # {tag: '#rrggbb'}
        self.display_names: dict = {}  # {image_path: 中文显示名}，只改界面显示不改文件
        # 显示名 AI 命名（只改 display_names，不动文件）
        self.naming_auto: bool = False
        self.naming_provider: str = 'zhipu'
        self.naming_api_base: str = 'https://open.bigmodel.cn/api/paas/v4'
        self.naming_api_key: str = ''
        self.naming_api_model: str = 'glm-4v-flash'
        self.naming_language: str = 'zh'
        self.naming_style: str = 'poetic'
        self.naming_max_chars: int = 8
        self.naming_prefix: str = ''
        # 手动确认过的显示名：AI 自动命名与批量生成都不会覆盖
        self.naming_locked: set = set()
        self.sidebar_hidden: bool = False

        # 偏好设置
        self.download_dir: str = ''          # 空 = 用第一个壁纸文件夹
        self.pixabay_api_key: str = os.environ.get('PIXABAY_API_KEY', '').strip()
        # 用户自定义 API 壁纸源；Key 只在内存中保持明文，落盘时用 DPAPI 加密
        self.custom_sources: list = []
        self.video_autoplay: bool = True     # 应用动态壁纸后自动播放
        self.pause_video_fullscreen: bool = True
        self.restore_video_on_start: bool = False
        self.minimize_to_tray: bool = True
        self.sort_mode: str = 'name'         # name | mtime
        self.last_video: str = ''
        self.window_bg: str = ''             # 程序窗口背景壁纸（空 = 默认纯色）
        self.bg_dim: int = 22                # 窗口背景暗化百分比，越大越暗
        self.bg_blur: int = 18               # 窗口背景模糊强度 0–100
        self.accent_follow: bool = True      # 界面主题色跟随窗口壁纸主色
        self.light_theme: bool = False       # 昼 / 夜主题：False 夜间深色，True 昼间浅色
        self.bg_style_ver: int = 2           # 背景观感版本（v2 = 鲜亮沉浸）

        # 配置文件路径
        if config_path is None:
            appdata = os.environ.get('APPDATA', os.path.expanduser('~'))
            config_dir = os.path.join(appdata, APP_DIR_NAME)
            os.makedirs(config_dir, exist_ok=True)
            config_path = os.path.join(config_dir, 'config.json')
        self.config_path = config_path

        self.load_config()

    # ---------- 配置持久化 ----------

    def load_config(self):
        """从JSON文件加载配置"""
        if os.path.exists(self.config_path):
            try:
                with open(self.config_path, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                self.wallpaper_folders = data.get('folders', [])
                self.shuffle = data.get('shuffle', False)
                self.interval_minutes = data.get('interval', 30)
                self.auto_rotate = data.get('auto_rotate', False)
                self.favorites = set(data.get('favorites', []))
                self.tags = data.get('tags', {})
                raw_colors = data.get('tag_colors', {})
                self.tag_colors = raw_colors if isinstance(raw_colors, dict) else {}
                self.display_names = data.get('display_names', {}) or {}
                self.naming_auto = bool(data.get('naming_auto', False))
                self.naming_provider = data.get('naming_provider', 'zhipu')
                self.naming_api_base = data.get(
                    'naming_api_base', 'https://open.bigmodel.cn/api/paas/v4')
                self.naming_api_key = str(data.get('naming_api_key') or '').strip()
                self.naming_api_model = data.get('naming_api_model', 'glm-4v-flash')
                self.naming_language = data.get('naming_language', 'zh')
                self.naming_style = data.get('naming_style', 'poetic')
                try:
                    self.naming_max_chars = max(4, min(16, int(
                        data.get('naming_max_chars', 8))))
                except (TypeError, ValueError):
                    self.naming_max_chars = 8
                raw_locked = data.get('naming_locked', [])
                self.naming_locked = set(raw_locked) if isinstance(
                    raw_locked, list) else set()
                self.naming_prefix = str(data.get('naming_prefix') or '')
                self.sidebar_hidden = bool(data.get('sidebar_hidden', False))
                self.download_dir = data.get('download_dir', '')
                raw_pixabay_key = data.get('pixabay_api_key')
                if isinstance(raw_pixabay_key, str):
                    self.pixabay_api_key = raw_pixabay_key.strip()
                raw_custom_sources = data.get('custom_sources')
                self.custom_sources = []
                if isinstance(raw_custom_sources, list):
                    for raw_source in raw_custom_sources:
                        if not isinstance(raw_source, dict):
                            continue
                        item = dict(raw_source)
                        item['api_key'] = self._unprotect_secret(
                            str(item.get('api_key') or ''))
                        try:
                            self.custom_sources.append(
                                self.normalize_custom_source(item))
                        except Exception:
                            continue
                self.video_autoplay = data.get('video_autoplay', True)
                self.pause_video_fullscreen = data.get('pause_video_fullscreen', True)
                self.restore_video_on_start = data.get('restore_video_on_start', False)
                self.minimize_to_tray = data.get('minimize_to_tray', True)
                self.sort_mode = data.get('sort_mode', 'name')
                self.window_bg = data.get('window_bg', '')
                try:
                    ver = int(data.get('bg_style_ver', 1))
                except (TypeError, ValueError):
                    ver = 1
                if ver < 2:
                    # v1 默认过度模糊+压暗，背景没有存在感；升级时重调
                    self.bg_dim = 22
                    self.bg_blur = 18
                else:
                    try:
                        self.bg_dim = max(0, min(90, int(data.get('bg_dim', 22))))
                    except (TypeError, ValueError):
                        self.bg_dim = 22
                    try:
                        self.bg_blur = max(0, min(100, int(data.get('bg_blur', 18))))
                    except (TypeError, ValueError):
                        self.bg_blur = 18
                self.bg_style_ver = 2
                self.accent_follow = bool(data.get('accent_follow', True))
                self.light_theme = bool(data.get('light_theme', False))
                self.last_video = data.get('last_video', '')
            except Exception:
                pass

    def save_config(self):
        """保存配置到JSON文件"""
        saved_custom_sources = []
        for source in self.custom_sources:
            row = dict(source)
            row['api_key'] = self._protect_secret(
                str(row.get('api_key') or ''))
            saved_custom_sources.append(row)
        data = {
            'folders': self.wallpaper_folders,
            'shuffle': self.shuffle,
            'interval': self.interval_minutes,
            'auto_rotate': self.auto_rotate,
            'favorites': list(self.favorites),
            'tags': self.tags,
            'tag_colors': self.tag_colors,
            'display_names': self.display_names,
            'naming_auto': self.naming_auto,
            'naming_provider': self.naming_provider,
            'naming_api_base': self.naming_api_base,
            'naming_api_key': self.naming_api_key,
            'naming_api_model': self.naming_api_model,
            'naming_language': self.naming_language,
            'naming_style': self.naming_style,
            'naming_max_chars': self.naming_max_chars,
            'naming_locked': list(self.naming_locked),
            'naming_prefix': self.naming_prefix,
            'sidebar_hidden': self.sidebar_hidden,
            'download_dir': self.download_dir,
            'pixabay_api_key': self.pixabay_api_key,
            'custom_sources': saved_custom_sources,
            'video_autoplay': self.video_autoplay,
            'pause_video_fullscreen': self.pause_video_fullscreen,
            'restore_video_on_start': self.restore_video_on_start,
            'minimize_to_tray': self.minimize_to_tray,
            'sort_mode': self.sort_mode,
            'last_video': self.last_video,
            'window_bg': self.window_bg,
            'bg_dim': self.bg_dim,
            'bg_blur': self.bg_blur,
            'bg_style_ver': 2,
            'accent_follow': self.accent_follow,
            'light_theme': self.light_theme,
        }
        try:
            with open(self.config_path, 'w', encoding='utf-8') as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    # ---------- 自定义 API 源 ----------

    @staticmethod
    def _protect_secret(text: str) -> str:
        """用当前 Windows 用户的 DPAPI 加密 API Key；失败时保持明文兼容。"""
        text = str(text or '')
        if not text:
            return ''
        if text.startswith('dpapi:'):
            return text
        token = _dpapi_protect(text)
        return 'dpapi:' + token if token else text

    @staticmethod
    def _unprotect_secret(text: str) -> str:
        text = str(text or '')
        if not text.startswith('dpapi:'):
            return text
        return _dpapi_unprotect(text[6:])

    @staticmethod
    def normalize_custom_source(raw: dict) -> dict:
        """把 UI / 配置文件里的自定义源整理成固定结构。"""
        raw = dict(raw or {})
        url = str(raw.get('url') or '').strip()
        if not url:
            raise ValueError('缺少列表地址')
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme not in ('http', 'https'):
            raise ValueError('列表地址只支持 http / https')
        name = str(raw.get('name') or '').strip()[:40]
        if not name:
            raise ValueError('缺少来源名称')
        source_id = str(raw.get('id') or '').strip()
        if not re.match(r'^custom_[a-z0-9]+$', source_id):
            source_id = 'custom_' + uuid.uuid4().hex[:10]

        kind = str(raw.get('kind') or 'api').lower()
        if kind not in ('api', 'html', 'web'):
            kind = 'api'
        raw_selectors = raw.get('selectors')
        if not isinstance(raw_selectors, dict):
            raw_selectors = {}
        selectors = {}
        for key in ('item', 'title', 'author', 'image', 'link', 'full',
                    'resolution', 'image_attr'):
            selectors[key] = str(raw_selectors.get(key) or '').strip()[:300]

        raw_fields = raw.get('fields')
        if not isinstance(raw_fields, dict):
            raw_fields = {}
        fields = {}
        for key, default in (
                ('id', 'id'), ('title', 'title'), ('author', 'author'),
                ('thumb', 'thumb'), ('full', 'url'), ('resolution', 'resolution')):
            value = raw_fields.get(key, default)
            fields[key] = str(value or '').strip()

        raw_headers = raw.get('headers')
        headers = {}
        if isinstance(raw_headers, dict):
            for key, value in list(raw_headers.items())[:40]:
                key = str(key or '').strip()
                value = str(value or '').strip()
                if key and value:
                    headers[key] = value

        key_mode = str(raw.get('key_mode') or 'none').lower()
        if key_mode not in ('none', 'query', 'header'):
            key_mode = 'none'
        key_name = str(raw.get('key_name') or '').strip()
        if key_mode != 'none' and not key_name:
            key_mode = 'none'

        def _int(value, default, low, high):
            try:
                return max(low, min(high, int(value)))
            except (TypeError, ValueError):
                return default

        return {
            'id': source_id,
            'name': name,
            'kind': kind,
            'icon': str(raw.get('icon') or 'globe'),
            'url': url,
            'method': 'GET',
            'headers': headers,
            'api_key': str(raw.get('api_key') or '').strip(),
            'key_mode': key_mode,
            'key_name': key_name,
            'key_prefix': str(raw.get('key_prefix') or ''),
            'list_path': str(raw.get('list_path') or '').strip(),
            'fields': fields,
            'selectors': selectors,
            'filter_field': str(raw.get('filter_field') or '').strip(),
            'filter_value': str(raw.get('filter_value') or '').strip(),
            'count': _int(raw.get('count'), 24, 4, 48),
            'referer': str(raw.get('referer') or '').strip(),
            'cache_ttl': _int(raw.get('cache_ttl'), 6 * 3600, 300, 7 * 24 * 3600),
        }

    def get_custom_source(self, source_id: str):
        for source in self.custom_sources:
            if source.get('id') == source_id:
                return source
        return None

    def save_custom_source(self, source: dict) -> dict:
        normalized = self.normalize_custom_source(source)
        for index, existing in enumerate(self.custom_sources):
            if existing.get('id') == normalized['id']:
                self.custom_sources[index] = normalized
                break
        else:
            self.custom_sources.append(normalized)
        self.save_config()
        return normalized

    def delete_custom_source(self, source_id: str) -> bool:
        before = len(self.custom_sources)
        self.custom_sources = [
            source for source in self.custom_sources
            if source.get('id') != source_id]
        if len(self.custom_sources) == before:
            return False
        self.save_config()
        return True

    @staticmethod
    def custom_source_cache_token(source: dict) -> str:
        """配置变化（URL、字段、Key）后必须换缓存 key。"""
        safe = {k: v for k, v in dict(source or {}).items()
                if k not in ('api_key', 'name', 'id', 'icon')}
        safe['key_hash'] = hashlib.md5(
            str((source or {}).get('api_key') or '').encode('utf-8')
        ).hexdigest()[:10]
        return hashlib.md5(
            json.dumps(safe, sort_keys=True, ensure_ascii=False,
                       default=str).encode('utf-8')
        ).hexdigest()[:12]

    # ---------- 显示命名 ----------
    def display_name(self, path):
        """界面显示名：手动别名 > 自动中文命名（类别·月日）"""
        alias = self.display_names.get(path)
        if alias:
            return alias
        return self.auto_name(path)

    def is_name_locked(self, path):
        """该壁纸的显示名是否被手动确认过（AI 命名不会覆盖）"""
        return path in self.naming_locked

    def set_display_name(self, path, name, lock=False, save=True):
        """写入显示名；lock=True 表示用户手动确认，AI 不再覆盖"""
        name = (name or '').strip()
        if not name:
            return False
        self.display_names[path] = name
        if lock:
            self.naming_locked.add(path)
        if save:
            self.save_config()
        return True

    def clear_display_name(self, path, save=True):
        """删除显示名，回到自动规则"""
        self.display_names.pop(path, None)
        self.naming_locked.discard(path)
        if save:
            self.save_config()

    def _auto_key(self, path):
        ext = os.path.splitext(path)[1].lower()
        folder = os.path.basename(os.path.dirname(path))
        cat = {'高清壁纸': '壁纸', '动态壁纸': '动态', '高清头像': '头像',
               '在线下载': '在线'}.get(folder, '')
        if not cat:
            cat = '动态' if ext in VIDEO_EXTENSIONS else '壁纸'
        try:
            stamp = time.strftime('%m%d', time.localtime(os.path.getmtime(path)))
        except OSError:
            stamp = ''
        return cat, stamp

    def _name_index(self):
        """一次性算出「自动显示名」所需的全部信息。

        auto_name 原本对每张图都重新遍历前缀并逐个取 mtime，复杂度 O(n²)
        且伴随大量磁盘 IO；这里改成一次线性扫描并缓存，结果与逐个计算完全一致。
        缓存以 all_images 的身份与长度做键，scan_images 重建列表后自动失效。
        """
        files = getattr(self, 'all_images', [])
        cache = getattr(self, '_auto_name_cache', None)
        # 持有列表本身做身份比较（不用 id()，避免旧列表释放后地址被复用导致误命中）
        if (cache is not None and cache[0] is files
                and cache[1] == len(files)):
            return cache[2], cache[3]

        keys = {}
        seen = {}
        names = {}
        for path in files:
            k = self._auto_key(path)
            keys[path] = k
            n = seen.get(k, 0)
            seen[k] = n + 1
            base = f"{k[0]}·{k[1]}" if k[1] else k[0]
            names[path] = f"{base}·{n + 1:02d}" if n else base
        self._auto_name_cache = (files, len(files), names, keys)
        return names, keys

    def auto_name(self, path):
        names, _keys = self._name_index()
        name = names.get(path)
        if name is not None:
            return name
        # 不在当前列表里的路径（刚下载、尚未扫描等）退回单张计算
        cat, stamp = self._auto_key(path)
        return f"{cat}·{stamp}" if stamp else cat

    # ---------- 图片扫描 ----------

    def scan_images(self):
        """扫描所有配置的文件夹，收集图片路径"""
        images = []
        seen = set()
        # 列表即将重建，自动显示名索引随之失效
        self._auto_name_cache = None
        for folder in self.wallpaper_folders:
            if not os.path.isdir(folder):
                continue
            for root, _dirs, files in os.walk(folder):
                for fname in files:
                    ext = os.path.splitext(fname)[1].lower()
                    if ext in ALL_EXTENSIONS:
                        full = os.path.join(root, fname)
                        if full not in seen:
                            seen.add(full)
                            images.append(full)
        self.all_images = sorted(images)
        if self.sort_mode == 'mtime':
            def _mtime(p):
                try:
                    return os.path.getmtime(p)
                except OSError:
                    return 0
            self.all_images.sort(key=_mtime, reverse=True)

        # 在线壁纸下载文件统一补「在线下载」标签，方便筛选管理
        tagged = False
        for path in self.all_images:
            if os.path.basename(path).lower().startswith('online_'):
                tags = list(self.tags.get(path, []))
                if '在线下载' not in tags:
                    tags.append('在线下载')
                    self.tags[path] = tags
                    tagged = True
        if tagged:
            self.save_config()
        return self.all_images

    def download_folder(self) -> str:
        """在线壁纸下载目录：优先用户设置，其次第一个壁纸文件夹"""
        if self.download_dir and os.path.isdir(self.download_dir):
            return self.download_dir
        if self.wallpaper_folders and os.path.isdir(self.wallpaper_folders[0]):
            return self.wallpaper_folders[0]
        path = os.path.join(os.path.expanduser('~'), 'Pictures', 'Paperly')
        os.makedirs(path, exist_ok=True)
        return path

    def add_folder(self, folder: str) -> bool:
        """添加壁纸文件夹"""
        folder = os.path.normpath(folder)
        if os.path.isdir(folder) and folder not in self.wallpaper_folders:
            self.wallpaper_folders.append(folder)
            self.save_config()
            self.scan_images()
            return True
        return False

    def is_in_library(self, path: str) -> bool:
        """判断文件/目录是否已包含在任一壁纸文件夹内"""
        target = os.path.normcase(os.path.abspath(path))
        for folder in self.wallpaper_folders:
            root = os.path.normcase(os.path.abspath(folder))
            if target == root or target.startswith(root + os.sep):
                return True
        return False

    def ensure_in_library(self, path: str) -> Optional[str]:
        """把文件所在目录加入壁纸库；返回新增的目录，已在库中则返回 None"""
        if self.is_in_library(path):
            return None
        folder = path if os.path.isdir(path) else os.path.dirname(os.path.abspath(path))
        if folder and os.path.isdir(folder) and self.add_folder(folder):
            return folder
        return None

    def remove_folder(self, folder: str):
        """移除壁纸文件夹"""
        folder = os.path.normpath(folder)
        if folder in self.wallpaper_folders:
            self.wallpaper_folders.remove(folder)
            self.save_config()
            self.scan_images()

    # ---------- 壁纸设置 ----------

    @staticmethod
    def set_wallpaper(image_path: str) -> bool:
        """调用Windows API设置桌面壁纸（视频文件由界面层交给动态壁纸引擎处理）"""
        if not os.path.isfile(image_path):
            return False
        if os.path.splitext(image_path)[1].lower() in VIDEO_EXTENSIONS:
            return False

        # 先设置壁纸样式（填充模式），确保壁纸正确显示
        try:
            import winreg
            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Control Panel\Desktop",
                0, winreg.KEY_SET_VALUE
            )
            # WallpaperStyle: 10=填充(Fill), 6=适应(Fit), 2=拉伸(Stretch), 0=居中(Center)
            winreg.SetValueEx(key, "WallpaperStyle", 0, winreg.REG_SZ, "10")
            winreg.SetValueEx(key, "TileWallpaper", 0, winreg.REG_SZ, "0")
            winreg.CloseKey(key)
        except Exception:
            pass

        # 先按桌面分辨率压缩并转成 BMP，兼容性最好；同一张图第二次应用走缓存
        try:
            bmp_path = _desktop_bmp_cache(image_path)
            result = ctypes.windll.user32.SystemParametersInfoW(
                SPI_SETDESKWALLPAPER, 0, bmp_path,
                SPIF_UPDATEINIFILE | SPIF_SENDCHANGE
            )
            return bool(result)
        except Exception:
            # 降级：直接尝试原始路径
            try:
                result = ctypes.windll.user32.SystemParametersInfoW(
                    SPI_SETDESKWALLPAPER, 0, image_path,
                    SPIF_UPDATEINIFILE | SPIF_SENDCHANGE
                )
                return bool(result)
            except Exception:
                return False

    # ---------- 轮换控制 ----------

    def next_wallpaper(self, apply: bool = True) -> Optional[str]:
        """切换到下一张壁纸"""
        if not self.all_images:
            return None

        if self.shuffle:
            # 随机模式：避免连续重复
            if len(self.all_images) > 1:
                choices = [i for i in range(len(self.all_images)) if i != self.current_index]
                self.current_index = random.choice(choices)
            else:
                self.current_index = 0
        else:
            # 顺序模式
            self.current_index = (self.current_index + 1) % len(self.all_images)

        path = self.all_images[self.current_index]
        if apply:
            self.set_wallpaper(path)
        return path

    def prev_wallpaper(self, apply: bool = True) -> Optional[str]:
        """切换到上一张壁纸"""
        if not self.all_images:
            return None

        if self.shuffle:
            if len(self.all_images) > 1:
                choices = [i for i in range(len(self.all_images)) if i != self.current_index]
                self.current_index = random.choice(choices)
            else:
                self.current_index = 0
        else:
            self.current_index = (self.current_index - 1) % len(self.all_images)

        path = self.all_images[self.current_index]
        if apply:
            self.set_wallpaper(path)
        return path

    def set_by_index(self, index: int) -> Optional[str]:
        """直接设置指定索引的壁纸"""
        if 0 <= index < len(self.all_images):
            self.current_index = index
            path = self.all_images[index]
            self.set_wallpaper(path)
            return path
        return None

    # ---------- 收藏 ----------

    def toggle_favorite(self, image_path: str) -> bool:
        """切换收藏状态，返回是否已收藏"""
        if image_path in self.favorites:
            self.favorites.remove(image_path)
        else:
            self.favorites.add(image_path)
        self.save_config()
        return image_path in self.favorites

    def is_favorite(self, image_path: str) -> bool:
        return image_path in self.favorites

    def get_favorites(self) -> List[str]:
        return [img for img in self.all_images if img in self.favorites]

    # ---------- 开机自启 ----------

    @staticmethod
    def is_auto_start_enabled() -> bool:
        """检查是否已设置开机自启"""
        try:
            import winreg
            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Run",
                0, winreg.KEY_READ
            )
            winreg.QueryValueEx(key, RUN_KEY_NAME)
            winreg.CloseKey(key)
            return True
        except FileNotFoundError:
            return False
        except Exception:
            return False

    @staticmethod
    def set_auto_start(enabled: bool):
        """设置/取消开机自启"""
        try:
            import winreg
            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Run",
                0, winreg.KEY_SET_VALUE
            )
            if enabled:
                exe_path = sys.executable
                # 如果是打包后的exe，直接用exe路径；如果是python脚本，用pythonw
                if exe_path.endswith('python.exe') or exe_path.endswith('pythonw.exe'):
                    script = os.path.abspath(sys.argv[0])
                    cmd = f'"{exe_path}" "{script}"'
                else:
                    cmd = f'"{exe_path}"'
                winreg.SetValueEx(key, RUN_KEY_NAME, 0, winreg.REG_SZ, cmd)
            else:
                try:
                    winreg.DeleteValue(key, RUN_KEY_NAME)
                except FileNotFoundError:
                    pass
            winreg.CloseKey(key)
        except Exception:
            pass

    # ---------- 多显示器 ----------

    @staticmethod
    def get_monitors() -> List[dict]:
        """获取所有显示器信息：[{index, name, width, height, x, y}]"""
        monitors = []
        try:
            import win32api
        except ImportError:
            # 降级：返回主显示器
            user32 = ctypes.windll.user32
            w = user32.GetSystemMetrics(0)
            h = user32.GetSystemMetrics(1)
            return [{'index': 0, 'name': '主显示器', 'width': w, 'height': h, 'x': 0, 'y': 0}]

        i = 0
        while True:
            try:
                monitor = win32api.EnumDisplayMonitors(None, None)[i]
                info = win32api.GetMonitorInfo(monitor[0])
                # info: {'Monitor': (x1,y1,x2,y2), 'Work': (x1,y1,x2,y2), 'Flags': n, 'Device': r'DISPLAY1'}
                mx1, my1, mx2, my2 = info['Monitor']
                monitors.append({
                    'index': i,
                    'name': info['Device'],
                    'width': mx2 - mx1,
                    'height': my2 - my1,
                    'x': mx1,
                    'y': my1,
                })
                i += 1
            except IndexError:
                break
        return monitors

    @staticmethod
    def set_multi_wallpaper(image_paths: List[str]) -> bool:
        """
        为多个显示器分别设置不同壁纸（拼接宽图方案）
        image_paths: 按显示器顺序的壁纸路径列表
        """
        monitors = WallpaperEngine.get_monitors()
        if len(image_paths) == 1 or len(monitors) == 1:
            # 单显示器或只传了一张，直接设置
            return WallpaperEngine.set_wallpaper(image_paths[0])

        try:
            from PIL import Image

            # 按显示器的 x 坐标排序（从左到右）
            sorted_mons = sorted(monitors, key=lambda m: m['x'])
            # 拼接宽图的总尺寸
            total_width = sum(m['width'] for m in sorted_mons)
            max_height = max(m['height'] for m in sorted_mons)

            # 创建画布
            canvas = Image.new('RGB', (total_width, max_height))

            x_offset = 0
            for mon, img_path in zip(sorted_mons, image_paths):
                with Image.open(img_path) as img:
                    # 居中裁剪到显示器比例
                    target_ratio = mon['width'] / mon['height']
                    src_ratio = img.width / img.height
                    if src_ratio > target_ratio:
                        new_h = mon['height']
                        new_w = int(new_h * src_ratio)
                    else:
                        new_w = mon['width']
                        new_h = int(new_w / src_ratio)
                    img = img.resize((new_w, new_h), Image.LANCZOS)
                    # 居中裁剪
                    left = (new_w - mon['width']) // 2
                    top = (new_h - mon['height']) // 2
                    img = img.crop((left, top, left + mon['width'], top + mon['height']))
                    canvas.paste(img, (x_offset, 0))
                x_offset += mon['width']

            # 保存为BMP并设置
            bmp_path = os.path.join(os.environ.get('TEMP', '.'), '_wm_multi.bmp')
            canvas.save(bmp_path, 'BMP')

            # 设置壁纸为"跨区"模式
            result = ctypes.windll.user32.SystemParametersInfoW(
                SPI_SETDESKWALLPAPER, 0, bmp_path,
                SPIF_UPDATEINIFILE | SPIF_SENDCHANGE
            )
            return bool(result)
        except Exception:
            return False

    # ---------- 在线壁纸下载 ----------

    DOWNLOAD_DIR = 'online'  # 相对第一个壁纸文件夹，或使用下载目录

    ONLINE_CACHE_DIR = os.path.join(
        os.environ.get('LOCALAPPDATA', os.path.expanduser('~')),
        'Paperly', 'online_cache',
    )
    _360_API = 'http://cdn.apc.360.cn/index.php'

    # ---------- 在线壁纸：360 壁纸 ----------

    @staticmethod
    def _cache_path(key: str) -> str:
        try:
            os.makedirs(WallpaperEngine.ONLINE_CACHE_DIR, exist_ok=True)
        except Exception:
            pass
        return os.path.join(WallpaperEngine.ONLINE_CACHE_DIR, key + '.json')

    @staticmethod
    def _read_cache(path: str, ttl: float):
        try:
            if os.path.isfile(path) and time.time() - os.path.getmtime(path) < ttl:
                with open(path, 'r', encoding='utf-8') as f:
                    return json.load(f)
        except Exception:
            pass
        return None

    @staticmethod
    def _write_cache(path: str, data):
        try:
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(data, f, ensure_ascii=False)
        except Exception:
            pass

    # ---------- 在线来源：已加载列表持久缓存 ----------

    ONLINE_LIST_CACHE_DIR = os.path.join(ONLINE_CACHE_DIR, 'lists')
    ONLINE_LIST_CACHE_MAX = 800

    @staticmethod
    def online_list_cache_path(key: str) -> str:
        try:
            os.makedirs(WallpaperEngine.ONLINE_LIST_CACHE_DIR, exist_ok=True)
        except Exception:
            pass
        safe = ''.join(c if c.isalnum() or c in '-_' else '_'
                       for c in (key or 'default'))
        return os.path.join(WallpaperEngine.ONLINE_LIST_CACHE_DIR,
                            safe + '.json')

    @staticmethod
    def load_online_list_cache(key: str):
        path = WallpaperEngine.online_list_cache_path(key)
        try:
            with open(path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            if not isinstance(data, dict):
                return None
            items = data.get('items') or []
            if not isinstance(items, list) or not items:
                return None
            return {
                'saved_at': float(data.get('saved_at') or 0),
                'page': max(0, int(data.get('page') or 0)),
                'exhausted': bool(data.get('exhausted')),
                'items': [x for x in items if isinstance(x, dict) and x.get('full')],
            }
        except Exception:
            return None

    @staticmethod
    def save_online_list_cache(key: str, page: int, exhausted: bool,
                               items: list):
        path = WallpaperEngine.online_list_cache_path(key)
        payload = {
            'saved_at': time.time(),
            'page': max(0, int(page)),
            'exhausted': bool(exhausted),
            'items': list(items or [])[:WallpaperEngine.ONLINE_LIST_CACHE_MAX],
        }
        try:
            tmp = path + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump(payload, f, ensure_ascii=False)
            os.replace(tmp, path)
        except Exception:
            try:
                if os.path.exists(path + '.tmp'):
                    os.remove(path + '.tmp')
            except OSError:
                pass

    @staticmethod
    def _resize_360(url: str, w: int, h: int) -> str:
        """360 图床支持在路径里指定尺寸：bdr/__85 → bdm/WxH_85"""
        if not url:
            return url
        if '/bdr/__85/' in url:
            return url.replace('/bdr/__85/', f'/bdm/{w}_{h}_85/')
        if '/bdm/' in url:
            import re
            return re.sub(r'/bdm/\d+_\d+_\d+/', f'/bdm/{w}_{h}_85/', url)
        return url

    @staticmethod
    def _parse_360_tag(tag: str) -> List[str]:
        """把 "_全部_ _category_海洋天堂_ _category_晚霞_" 拆成 ['海洋天堂', '晚霞']"""
        out = []
        for seg in (tag or '').split('_'):
            seg = seg.strip()
            if not seg or seg in ('全部', 'category'):
                continue
            if seg not in out:
                out.append(seg)
        return out

    @staticmethod
    def fetch_360_list(cid: str = '9', start: int = 0, count: int = 20,
                       ttl: float = 6 * 3600) -> list:
        """360 壁纸分类列表（带本地缓存，接口本身偶尔要几秒）"""
        key = f'360_{cid}_{start}_{count}'
        cache_path = WallpaperEngine._cache_path(key)
        cached = WallpaperEngine._read_cache(cache_path, ttl)
        if cached:
            return cached

        url = (f'{WallpaperEngine._360_API}?c=WallPaper&a=getAppsByCategory'
               f'&cid={cid}&start={start}&count={count}&from=360chrome')
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = json.loads(resp.read().decode('utf-8', 'ignore'))
        except Exception:
            return cached or []

        result = []
        for item in data.get('data', []):
            full = item.get('url') or item.get('img_1600_900') or ''
            if not full.startswith('http'):
                continue
            res = item.get('resolution', '') or ''
            tags = WallpaperEngine._parse_360_tag(item.get('tag', ''))
            title = tags[0] if tags else (res or '360 壁纸')
            result.append({
                'id': str(item.get('id', '')),
                'title': title,
                'author': '  '.join(tags[:3]) or '360 壁纸',
                'resolution': res,
                'thumb': WallpaperEngine._resize_360(full, 480, 270),
                'full': full,
                'source': '360',
            })

        try:
            with open(cache_path, 'w', encoding='utf-8') as f:
                json.dump(result, f, ensure_ascii=False)
        except Exception:
            pass
        return result

    # ---------- 在线壁纸：用户自定义 API 源 ----------

    @staticmethod
    def _json_path_value(obj, path: str):
        """读取 data.items / urls.small / 0.id 这类简单路径。"""
        if path is None:
            return None
        path = str(path).strip()
        if not path:
            return obj
        current = obj
        for part in path.replace('[', '.').replace(']', '.').split('.'):
            part = part.strip()
            if not part:
                continue
            if isinstance(current, dict):
                current = current.get(part)
            elif isinstance(current, (list, tuple)):
                try:
                    current = current[int(part)]
                except (ValueError, IndexError):
                    return None
            else:
                return None
            if current is None:
                return None
        return current

    @staticmethod
    def _source_string(value) -> str:
        if value is None:
            return ''
        if isinstance(value, (list, tuple)):
            return ', '.join(
                WallpaperEngine._source_string(v) for v in value if v is not None)
        if isinstance(value, dict):
            return ''
        return str(value).strip()

    @staticmethod
    def _render_source_template(template: str, values: dict) -> str:
        """替换 URL / 图片地址里的 {page}、{count}、{id} 等占位符。"""
        text = str(template or '')
        def replace(match):
            key = match.group(1).strip()
            return WallpaperEngine._source_string(values.get(key, ''))
        return re.sub(r'\{([^{}]+)\}', replace, text)

    @staticmethod
    def _custom_field(item: dict, expr: str) -> str:
        """字段映射：支持路径（urls.full）和拼接模板（.../{id}/1920/1080）。"""
        expr = str(expr or '').strip()
        if not expr:
            return ''
        if '{' in expr:
            return WallpaperEngine._render_source_template(expr, item)
        return WallpaperEngine._source_string(
            WallpaperEngine._json_path_value(item, expr))

    @staticmethod
    def _custom_request_headers(source: dict) -> dict:
        headers = {
            'User-Agent': 'Paperly/1.0',
            'Accept': 'application/json, text/plain, */*',
        }
        raw_headers = source.get('headers') or {}
        if isinstance(raw_headers, dict):
            for key, value in raw_headers.items():
                key = str(key or '').strip()
                value = str(value or '').strip()
                if key and value:
                    headers[key] = value
        return headers

    @staticmethod
    def _custom_source_url(source: dict, page: int, count: int) -> tuple:
        """生成请求 URL 并返回 (url, headers)，Key 支持 query/header 两种放法。"""
        api_key = str(source.get('api_key') or '').strip()
        url = WallpaperEngine._render_source_template(
            source.get('url') or '',
            {'page': page, 'count': count, 'api_key': api_key})
        headers = WallpaperEngine._custom_request_headers(source)
        key_mode = str(source.get('key_mode') or 'none')
        key_name = str(source.get('key_name') or '').strip()
        key_value = str(source.get('key_prefix') or '') + api_key
        if key_mode == 'query' and key_name and api_key:
            parts = urllib.parse.urlsplit(url)
            query = [(k, v) for k, v in urllib.parse.parse_qsl(
                parts.query, keep_blank_values=True) if k != key_name]
            query.append((key_name, key_value))
            url = urllib.parse.urlunsplit((
                parts.scheme, parts.netloc, parts.path,
                urllib.parse.urlencode(query), parts.fragment))
        elif key_mode == 'header' and key_name and api_key:
            headers[key_name] = key_value

        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme not in ('http', 'https'):
            raise ValueError('自定义源地址只支持 http / https')
        return url, headers

    @staticmethod
    def _fetch_custom_api_uncached(source: dict, count: int, page: int) -> list:
        url, headers = WallpaperEngine._custom_source_url(source, page, count)
        req = urllib.request.Request(url, headers=headers, method='GET')
        max_bytes = 8 * 1024 * 1024
        try:
            with urllib.request.urlopen(req, timeout=25) as resp:
                raw = resp.read(max_bytes + 1)
        except urllib.error.HTTPError as exc:
            if exc.code == 401:
                raise ValueError('接口返回 HTTP 401：API Key 无效或缺失') from exc
            if exc.code == 403:
                raise ValueError(
                    '接口返回 HTTP 403：Key 无权限，或需要 Referer / 请求头') from exc
            if exc.code == 429:
                raise ValueError('接口返回 HTTP 429：请求太频繁，请稍后再试') from exc
            raise ValueError(f'接口返回 HTTP {exc.code}') from exc
        except (TimeoutError, socket.timeout) as exc:
            raise ValueError('接口请求超时（25 秒）') from exc
        except urllib.error.URLError as exc:
            reason = getattr(exc, 'reason', exc)
            raise ValueError(f'无法连接接口：{reason}') from exc
        if len(raw) > max_bytes:
            raise ValueError('接口返回内容超过 8MB')
        try:
            payload = json.loads(raw.decode('utf-8', 'ignore'))
        except Exception as exc:
            raise ValueError('接口没有返回有效 JSON') from exc

        list_path = str(source.get('list_path') or '').strip()
        node = (WallpaperEngine._json_path_value(payload, list_path)
                if list_path else payload)
        if isinstance(node, dict):
            node = [node]
        if not isinstance(node, list):
            raise ValueError('列表路径没有指向 JSON 数组')

        fields = source.get('fields') or {}
        source_name = str(source.get('name') or '自定义源')
        filter_field = str(source.get('filter_field') or '').strip()
        filter_value = str(source.get('filter_value') or '').strip()
        referer = str(source.get('referer') or '').strip()
        result = []
        seen = set()
        for item in node:
            if not isinstance(item, dict):
                continue
            if filter_field and filter_value:
                actual = WallpaperEngine._source_string(
                    WallpaperEngine._json_path_value(item, filter_field))
                if actual.lower() != filter_value.lower():
                    continue

            full = WallpaperEngine._custom_field(item, fields.get('full', ''))
            if not full:
                for fallback in ('url', 'image', 'full', 'hdurl', 'download_url'):
                    full = WallpaperEngine._custom_field(item, fallback)
                    if full:
                        break
            if not full.startswith(('http://', 'https://')):
                continue

            thumb = WallpaperEngine._custom_field(item, fields.get('thumb', ''))
            if not thumb.startswith(('http://', 'https://')):
                thumb = full

            title = WallpaperEngine._custom_field(item, fields.get('title', ''))
            if not title:
                title = source_name
            author = WallpaperEngine._custom_field(item, fields.get('author', ''))
            if not author:
                author = source_name
            resolution = WallpaperEngine._custom_field(
                item, fields.get('resolution', ''))
            if not resolution:
                width = (WallpaperEngine._custom_field(item, 'width')
                         or WallpaperEngine._custom_field(item, 'imageWidth'))
                height = (WallpaperEngine._custom_field(item, 'height')
                          or WallpaperEngine._custom_field(item, 'imageHeight'))
                if width and height:
                    resolution = f'{width}x{height}'

            uid = WallpaperEngine._custom_field(item, fields.get('id', ''))
            if not uid:
                uid = hashlib.md5(full.encode('utf-8')).hexdigest()[:12]
            if uid in seen:
                continue
            seen.add(uid)
            result.append({
                'id': uid,
                'title': title,
                'author': author,
                'resolution': resolution,
                'thumb': thumb,
                'full': full,
                'source': str(source.get('id') or 'custom'),
                'referer': referer,
            })
            if len(result) >= count:
                break
        if not result:
            raise ValueError('接口返回 0 张可用图片，请检查字段映射或筛选条件')
        return result

    # ---------- 在线壁纸：普通 HTML / 网页选择器 ----------

    @staticmethod
    def custom_source_cache_path(source: dict, page: int, count: int) -> str:
        source = WallpaperEngine.normalize_custom_source(source)
        token = WallpaperEngine.custom_source_cache_token(source)
        return WallpaperEngine._cache_path(
            f"custom_{source['id']}_{token}_{int(page)}_{int(count)}")

    @staticmethod
    def read_custom_source_cache(source: dict, page: int, count: int,
                                 ttl: float = None, stale: bool = False):
        source = WallpaperEngine.normalize_custom_source(source)
        if ttl is None:
            ttl = float(source.get('cache_ttl') or 6 * 3600)
        if stale:
            ttl = 30 * 24 * 3600
        return WallpaperEngine._read_cache(
            WallpaperEngine.custom_source_cache_path(source, page, count),
            float(ttl))

    @staticmethod
    def write_custom_source_cache(source: dict, page: int, count: int,
                                  items: list):
        if not items:
            return
        WallpaperEngine._write_cache(
            WallpaperEngine.custom_source_cache_path(source, page, count),
            items)

    @staticmethod
    def _html_decode(raw: bytes, content_type: str = '') -> str:
        charset = ''
        match = re.search(r'charset\s*=\s*["\']?([\w-]+)', content_type or '',
                          re.I)
        if match:
            charset = match.group(1)
        if not charset:
            match = re.search(br'<meta[^>]+charset\s*=\s*["\']?([\w-]+)',
                              raw[:8192], re.I)
            if match:
                charset = match.group(1).decode('ascii', 'ignore')
        for encoding in (charset, 'utf-8', 'gb18030'):
            if not encoding:
                continue
            try:
                return raw.decode(encoding)
            except (LookupError, UnicodeDecodeError):
                continue
        return raw.decode('utf-8', 'ignore')

    @staticmethod
    def _html_srcset_best(value: str) -> str:
        """从 srcset 里挑尺寸最大的候选，而不是永远取第一张。"""
        best_url = ''
        best_score = -1.0
        for part in str(value or '').split(','):
            bits = part.strip().split()
            if not bits:
                continue
            url = bits[0].strip()
            if not url:
                continue
            score = 1.0
            for descriptor in bits[1:]:
                try:
                    if descriptor.lower().endswith('w'):
                        score = float(descriptor[:-1])
                    elif descriptor.lower().endswith('x'):
                        score = float(descriptor[:-1]) * 1000
                except ValueError:
                    pass
            if score >= best_score:
                best_score = score
                best_url = url
        return best_url

    @staticmethod
    def _html_tag_image(tag, image_attr: str = '') -> str:
        """从一个 Tag 里取图片地址：兼顾 src / data-src / srcset / 背景图。"""
        if tag is None:
            return ''
        attrs = []
        if image_attr:
            attrs.append(image_attr)
        # 懒加载页面常把占位图放在 src，真实地址放在 data-src，
        # 所以必须先看 data-*，否则会抓到 blank.gif。
        attrs.extend([
            'data-src', 'data-original', 'data-lazy-src',
            'data-full', 'data-image', 'data-url',
            'src', 'href',
        ])
        for attr in dict.fromkeys(attrs):
            value = tag.get(attr)
            if not value:
                continue
            if attr in ('srcset', 'data-srcset'):
                value = WallpaperEngine._html_srcset_best(value)
            if value:
                return str(value).strip()
        for attr in ('srcset', 'data-srcset'):
            value = tag.get(attr)
            if value:
                url = WallpaperEngine._html_srcset_best(value)
                if url:
                    return url
        style = str(tag.get('style') or '')
        match = re.search(r'url\(\s*["\']?([^"\')]+)["\']?\s*\)', style, re.I)
        if match:
            return match.group(1).strip()
        return ''

    @staticmethod
    def _html_item_image(item, image_selector: str = '',
                         image_attr: str = '') -> str:
        node = None
        if image_selector:
            try:
                node = item.select_one(image_selector)
            except Exception as exc:
                raise ValueError(f'图片选择器语法错误：{exc}') from exc
        if node is None:
            if getattr(item, 'name', '') == 'img':
                node = item
            else:
                node = item.find('img')
        value = WallpaperEngine._html_tag_image(node, image_attr)
        if value:
            return value
        # <picture><source srcset=...> 以及背景图容器
        for source in item.find_all(['source', 'picture']):
            value = WallpaperEngine._html_tag_image(source, image_attr)
            if value:
                return value
        if getattr(item, 'name', '') == 'a':
            return WallpaperEngine._html_tag_image(item, image_attr)
        return ''

    @staticmethod
    def _html_item_text(node) -> str:
        if node is None:
            return ''
        for attr in ('title', 'alt', 'aria-label'):
            value = node.get(attr)
            if value:
                value = re.sub(r'\s+', ' ', str(value)).strip()
                if value:
                    return value
        text = re.sub(r'\s+', ' ', node.get_text(' ', strip=True)).strip()
        return text[:120]

    @staticmethod
    def _html_item_resolution(item, image_node, selector: str = '') -> str:
        node = None
        if selector:
            try:
                node = item.select_one(selector)
            except Exception as exc:
                raise ValueError(f'分辨率选择器语法错误：{exc}') from exc
        text = WallpaperEngine._html_item_text(node) if node is not None else ''
        match = re.search(r'(\d{3,5})\s*[x×]\s*(\d{3,5})', text)
        if match:
            return f'{match.group(1)}x{match.group(2)}'
        if image_node is not None:
            width = image_node.get('width') or item.get('data-width')
            height = image_node.get('height') or item.get('data-height')
            try:
                if int(width) >= 100 and int(height) >= 100:
                    return f'{int(width)}x{int(height)}'
            except (TypeError, ValueError):
                pass
        return ''

    @staticmethod
    def suggest_custom_selectors(source: dict, html_text: str,
                                base_url: str = '') -> dict:
        """从页面结构里猜一组 CSS 选择器，减少用户手写 CSS。

        思路：图片所在的父级通常就是重复卡片；只保留能匹配到 2–60 个、
        每个匹配项都含图片、且平均图片数接近 1 的候选，避免把整个网格
        当成一张卡片。识别失败时退回「每张图片就是一项」，仍然可用。
        """
        from bs4 import BeautifulSoup
        from soupsieve import escape as css_escape

        source = WallpaperEngine.normalize_custom_source(source)
        soup = BeautifulSoup(html_text or '', 'html.parser')

        def _image_value(tag):
            for attr in ('data-src', 'data-original', 'data-lazy-src',
                         'data-full', 'data-image', 'data-url', 'src', 'href'):
                value = tag.get(attr)
                if value:
                    return str(value).strip()
            for attr in ('srcset', 'data-srcset'):
                value = tag.get(attr)
                if value:
                    return str(value).strip()
            return ''

        def _selector_for(node):
            if node is None or node.name in ('html', 'body', '[document]'):
                return ''
            node_id = str(node.get('id') or '').strip()
            if (node_id and len(node_id) <= 50
                    and not re.search(r'\d{4,}', node_id)):
                return '#' + css_escape(node_id)
            classes = [str(c) for c in (node.get('class') or []) if c]
            stable = []
            for cls in classes:
                low = cls.lower()
                if len(cls) > 60 or re.search(r'\d{4,}', cls):
                    continue
                if low in ('row', 'container', 'active', 'loaded', 'show',
                           'hidden', 'clearfix'):
                    continue
                if re.match(
                        r'^(col|row|g-|m[trblxy]?-|p[trblxy]?-|w-|h-|text-|'
                        r'd-|flex-|justify-|align-|order-|border-|rounded-|'
                        r'shadow-|bg-)', low):
                    continue
                if low.startswith(('is-', 'has-', 'js-', 'css-', 'svelte-',
                                   'ng-')):
                    continue
                stable.append(cls)
            stable.sort(key=lambda c: 0 if re.search(
                r'(card|item|tile|thumb|wallpaper|post|photo|entry|grid|'
                r'list|media|figure)', c, re.I) else 1)
            if stable:
                return node.name + ''.join(
                    '.' + css_escape(c) for c in stable[:2])
            return node.name

        def _select(selector):
            try:
                return soup.select(selector)
            except Exception:
                return []

        images = [img for img in soup.find_all('img') if _image_value(img)]
        if not images:
            raise ValueError(
                '页面里没有找到图片，可能是 JavaScript 动态加载；'
                '请选择「网页（需要登录 / JavaScript）」再读取当前页面')

        candidates = []
        for img in images:
            node = img
            for depth in range(1, 6):
                node = node.parent
                if node is None or node.name in ('html', 'body', '[document]'):
                    break
                selector = _selector_for(node)
                if not selector:
                    continue
                matches = _select(selector)
                if not (2 <= len(matches) <= 60):
                    continue
                with_image = [
                    m for m in matches
                    if m.name == 'img' or m.find('img') is not None]
                if len(with_image) < max(2, int(len(matches) * 0.7)):
                    continue
                total_images = sum(
                    1 for m in with_image
                    for _ in (m.find_all('img') if m.name != 'img' else [m]))
                average = total_images / max(1, len(with_image))
                # 父级/网格会把很多图片包在一起，平均图片数会很高。
                if average > 2.4:
                    continue
                score = len(with_image) * 8.0
                score -= abs(len(with_image) - 12) * 0.4
                score += (6 - depth) * 1.5
                if re.search(
                        r'(card|item|tile|thumb|wallpaper|post|photo|entry|'
                        r'grid|list|media|figure)', selector, re.I):
                    score += 8
                if (node.name in ('div', 'li', 'a', 'section', 'article')
                        and not node.get('class') and not node.get('id')):
                    score -= 12
                candidates.append((score, selector, node))

        if candidates:
            candidates.sort(key=lambda item: item[0], reverse=True)
            item_selector = candidates[0][1]
            matched = _select(item_selector)
        else:
            item_selector = 'img'
            matched = images[:48]

        title_selector = ''
        first = matched[0] if matched else None
        if first is not None:
            for pattern in ('h1', 'h2', 'h3', 'h4', 'figcaption', '.title',
                            '.caption', '[class*="title"]',
                            '[class*="caption"]', '[class*="name"]', 'a[title]'):
                try:
                    nodes = first.select(pattern)
                except Exception:
                    continue
                for node in nodes:
                    text = WallpaperEngine._html_item_text(node)
                    if 2 <= len(text) <= 80:
                        title_selector = _selector_for(node) or pattern
                        break
                if title_selector:
                    break

        page_title = ''
        try:
            page_title = re.sub(r'\s+', ' ', soup.title.get_text(' ', strip=True))
        except Exception:
            page_title = ''
        if not page_title:
            try:
                page_title = (urllib.parse.urlsplit(base_url or source.get('url') or '')
                              .hostname or '')
            except Exception:
                page_title = ''
        suggested_name = page_title.strip()[:40] or '自定义网页源'
        count = max(4, min(24, len(matched) or 24))
        return {
            'selectors': {
                'item': item_selector,
                'title': title_selector,
                'author': '',
                'image': 'img',
                'link': 'a' if first is not None and first.find('a') else '',
                'full': '',
                'resolution': '',
                'image_attr': '',
            },
            'name': suggested_name,
            'count': count,
            'matches': len(matched),
            'page_title': page_title.strip()[:120],
        }

    @staticmethod
    def parse_custom_html(source: dict, html_text: str, base_url: str,
                         count: int = None) -> list:
        """用 CSS 选择器从静态 HTML 或 WebEngine 渲染后的 HTML 里取图。"""
        from bs4 import BeautifulSoup

        source = WallpaperEngine.normalize_custom_source(source)
        count = max(4, min(48, int(count or source.get('count') or 24)))
        selectors = source.get('selectors') or {}
        item_selector = str(selectors.get('item') or '').strip()
        if not item_selector:
            raise ValueError('请填写「列表项选择器」')
        try:
            soup = BeautifulSoup(html_text or '', 'html.parser')
            nodes = soup.select(item_selector)
        except Exception as exc:
            raise ValueError(f'列表项选择器语法错误：{exc}') from exc
        if not nodes:
            raise ValueError('没有匹配到列表项，请检查列表项选择器')

        title_selector = str(selectors.get('title') or '').strip()
        author_selector = str(selectors.get('author') or '').strip()
        image_selector = str(selectors.get('image') or '').strip()
        link_selector = str(selectors.get('link') or '').strip()
        full_selector = str(selectors.get('full') or '').strip()
        resolution_selector = str(selectors.get('resolution') or '').strip()
        image_attr = str(selectors.get('image_attr') or '').strip()
        referer = str(source.get('referer') or '').strip()
        source_name = str(source.get('name') or '自定义网页源')
        result = []
        seen = set()

        def _abs(url):
            url = str(url or '').strip()
            if not url:
                return ''
            if url.startswith('//'):
                return 'https:' + url
            if url.startswith(('http://', 'https://')):
                return url
            if url.startswith(('data:', 'javascript:', '#')):
                return ''
            return urllib.parse.urljoin(base_url or '', url)

        for item in nodes:
            if not isinstance(getattr(item, 'name', ''), str):
                continue
            try:
                image_value = WallpaperEngine._html_item_image(
                    item, image_selector, image_attr)
            except ValueError:
                raise
            image_url = _abs(image_value)

            full_url = image_url
            if full_selector:
                try:
                    full_node = item.select_one(full_selector)
                except Exception as exc:
                    raise ValueError(f'原图选择器语法错误：{exc}') from exc
                if full_node is not None:
                    full_url = _abs(WallpaperEngine._html_tag_image(
                        full_node, image_attr)) or full_url
            if not full_url and link_selector:
                try:
                    link_node = item.select_one(link_selector)
                except Exception as exc:
                    raise ValueError(f'详情链接选择器语法错误：{exc}') from exc
                if link_node is not None:
                    href = _abs(link_node.get('href') or '')
                    if re.search(r'\.(?:jpe?g|png|webp|gif|bmp|avif)(?:\?|$)',
                                 href, re.I):
                        full_url = href
            if not full_url.startswith(('http://', 'https://')):
                continue

            title_node = item
            if title_selector:
                try:
                    title_node = item.select_one(title_selector)
                except Exception as exc:
                    raise ValueError(f'标题选择器语法错误：{exc}') from exc
            title = WallpaperEngine._html_item_text(title_node) or source_name
            author_node = None
            if author_selector:
                try:
                    author_node = item.select_one(author_selector)
                except Exception as exc:
                    raise ValueError(f'作者选择器语法错误：{exc}') from exc
            author = WallpaperEngine._html_item_text(author_node) or source_name
            resolution = WallpaperEngine._html_item_resolution(
                item, item.find('img'), resolution_selector)
            thumb = image_url or full_url
            uid = (item.get('data-id') or item.get('id')
                   or hashlib.md5(full_url.encode('utf-8')).hexdigest()[:12])
            uid = str(uid)[:80]
            if uid in seen:
                continue
            seen.add(uid)
            result.append({
                'id': uid,
                'title': title,
                'author': author,
                'resolution': resolution,
                'thumb': thumb,
                'full': full_url,
                'source': str(source.get('id') or 'custom'),
                'referer': referer,
            })
            if len(result) >= count:
                break
        if not result:
            raise ValueError('页面里没有解析到图片，请检查图片选择器和原图选择器')
        return result

    @staticmethod
    def _fetch_custom_html_document(source: dict, page: int = 1):
        """抓取 HTML 原文，返回 (text, final_url)；供解析和自动识别共用。"""
        count = int(source.get('count') or 24)
        url, headers = WallpaperEngine._custom_source_url(source, page, count)
        headers.setdefault('User-Agent', 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)')
        headers.setdefault('Accept', 'text/html,application/xhtml+xml')
        req = urllib.request.Request(url, headers=headers, method='GET')
        max_bytes = 12 * 1024 * 1024
        try:
            with urllib.request.urlopen(req, timeout=25) as resp:
                raw = resp.read(max_bytes + 1)
                content_type = resp.headers.get('Content-Type', '')
                final_url = resp.geturl() or url
        except urllib.error.HTTPError as exc:
            if exc.code == 401:
                raise ValueError('网页返回 HTTP 401：需要登录或 Key 无效') from exc
            if exc.code == 403:
                raise ValueError('网页返回 HTTP 403：可能需要 Referer / 请求头') from exc
            if exc.code == 429:
                raise ValueError('网页返回 HTTP 429：请求太频繁') from exc
            raise ValueError(f'网页返回 HTTP {exc.code}') from exc
        except (TimeoutError, socket.timeout) as exc:
            raise ValueError('网页请求超时（25 秒）') from exc
        except urllib.error.URLError as exc:
            reason = getattr(exc, 'reason', exc)
            raise ValueError(f'无法连接网页：{reason}') from exc
        if len(raw) > max_bytes:
            raise ValueError('网页内容超过 12MB')
        return WallpaperEngine._html_decode(raw, content_type), final_url

    @staticmethod
    def fetch_custom_html_page(source: dict, page: int = 1):
        """供设置窗口自动识别使用：抓页面但不解析。"""
        source = WallpaperEngine.normalize_custom_source(source)
        return WallpaperEngine._fetch_custom_html_document(
            source, max(1, int(page)))

    @staticmethod
    def _fetch_custom_html_uncached(source: dict, count: int, page: int) -> list:
        text, final_url = WallpaperEngine._fetch_custom_html_document(source, page)
        return WallpaperEngine.parse_custom_html(
            source, text, final_url, count=count)

    @staticmethod
    def fetch_custom_html_list(source: dict, count: int = None, page: int = 1,
                               ttl: float = None, use_cache: bool = True) -> list:
        """普通 HTML 网页源：抓页面 + CSS 选择器解析，带缓存兜底。"""
        source = WallpaperEngine.normalize_custom_source(source)
        count = max(4, min(48, int(count or source.get('count') or 24)))
        page = max(1, int(page))
        ttl = float(source.get('cache_ttl') if ttl is None else ttl)
        cached = None
        stale = None
        if use_cache:
            cached = WallpaperEngine.read_custom_source_cache(
                source, page, count, ttl=ttl)
            if cached:
                return cached
            stale = WallpaperEngine.read_custom_source_cache(
                source, page, count, stale=True)
        try:
            result = WallpaperEngine._fetch_custom_html_uncached(
                source, count, page)
        except Exception:
            if stale:
                return stale
            raise
        if result and use_cache:
            WallpaperEngine.write_custom_source_cache(source, page, count, result)
        return result

    @staticmethod
    def fetch_custom_web_list(source: dict, html_text: str, base_url: str,
                              count: int = None, page: int = 1,
                              use_cache: bool = False,
                              cookie: str = '') -> list:
        """WebEngine 已渲染的 HTML：先读缓存，否则解析并写缓存。"""
        source = WallpaperEngine.normalize_custom_source(source)
        count = max(4, min(48, int(count or source.get('count') or 24)))
        if use_cache:
            cached = WallpaperEngine.read_custom_source_cache(
                source, page, count)
            if cached:
                return cached
        result = WallpaperEngine.parse_custom_html(
            source, html_text, base_url, count=count)
        cookie = str(cookie or '').strip()
        if cookie:
            for item in result:
                item['cookie'] = cookie
        if result and use_cache:
            WallpaperEngine.write_custom_source_cache(source, page, count, result)
        return result

    @staticmethod
    def fetch_custom_api_list(source: dict, count: int = None, page: int = 1,
                              ttl: float = None, use_cache: bool = True) -> list:
        """通用 REST/JSON 自定义 API 源，带磁盘缓存和旧缓存兜底。"""
        source = WallpaperEngine.normalize_custom_source(source)
        count = max(4, min(48, int(count or source.get('count') or 24)))
        page = max(1, int(page))
        ttl = float(source.get('cache_ttl') if ttl is None else ttl)
        token = WallpaperEngine.custom_source_cache_token(source)
        cache_path = WallpaperEngine._cache_path(
            f"custom_{source['id']}_{token}_{page}_{count}")
        cached = None
        stale = None
        if use_cache:
            cached = WallpaperEngine._read_cache(cache_path, ttl)
            if cached:
                return cached
            stale = WallpaperEngine._read_cache(cache_path, 30 * 24 * 3600)
        try:
            result = WallpaperEngine._fetch_custom_api_uncached(
                source, count, page)
        except Exception:
            if stale:
                return stale
            raise
        if result and use_cache:
            WallpaperEngine._write_cache(cache_path, result)
        return result

    # ---------- 在线壁纸：必应每日 ----------

    _BING_HISTORY_LOCK = threading.Lock()
    _BING_HISTORY_DIR = os.path.join(
        os.environ.get('LOCALAPPDATA', os.path.expanduser('~')),
        'Paperly', 'online_history',
    )
    _BING_HISTORY_MAX = 120

    @staticmethod
    def _bing_history_path(mkt: str = 'zh-CN') -> str:
        try:
            os.makedirs(WallpaperEngine._BING_HISTORY_DIR, exist_ok=True)
        except Exception:
            pass
        safe = ''.join(c if c.isalnum() or c in '-_' else '_'
                       for c in (mkt or 'zh-CN'))
        return os.path.join(WallpaperEngine._BING_HISTORY_DIR,
                            f'bing_{safe}.json')

    @staticmethod
    def _load_bing_history(path: str):
        try:
            with open(path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            if isinstance(data, list):
                items, updated = data, 0
            elif isinstance(data, dict):
                items = data.get('items') or []
                updated = float(data.get('updated_at') or 0)
            else:
                return [], 0
            if not isinstance(items, list):
                return [], 0
            clean = []
            seen = set()
            for item in items:
                if not isinstance(item, dict) or not item.get('full'):
                    continue
                uid = str(item.get('id') or item.get('full') or '')
                if not uid or uid in seen:
                    continue
                seen.add(uid)
                clean.append(item)
            return clean, updated
        except Exception:
            return [], 0

    @staticmethod
    def _save_bing_history(path: str, items: list, updated: float):
        try:
            tmp = path + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump({'updated_at': float(updated), 'items': items},
                          f, ensure_ascii=False)
            os.replace(tmp, path)
        except Exception:
            try:
                if os.path.exists(path + '.tmp'):
                    os.remove(path + '.tmp')
            except OSError:
                pass

    @staticmethod
    def _merge_bing_history(history: list, fresh: list) -> list:
        merged = {}
        # 旧历史先放，新的官方结果后放；同一日期用最新字段覆盖。
        for item in list(history or []) + list(fresh or []):
            if not isinstance(item, dict) or not item.get('full'):
                continue
            uid = str(item.get('id') or item.get('full') or '')
            if not uid:
                continue
            row = dict(item)
            row['id'] = uid
            merged[uid] = row
        items = sorted(merged.values(),
                       key=lambda x: str(x.get('id') or ''),
                       reverse=True)
        return items[:WallpaperEngine._BING_HISTORY_MAX]

    @staticmethod
    def fetch_bing_list(count: int = 32, mkt: str = 'zh-CN',
                        start: int = 0, ttl: float = 6 * 3600) -> list:
        """必应每日壁纸：官方接口 + 本地历史累积。

        Bing 官方 HPImageArchive 单次最多给 8 张，idx=0/8 合并约 15 张
        唯一图。每次刷新把新日期并入本地历史，历史会逐日增长；达到目标
        32 张之前，界面显示实际张数并标记「累积中」。不依赖 iTab 等第三方
        聚合接口。
        """
        count = max(1, min(48, int(count)))
        start = max(0, int(start))
        path = WallpaperEngine._bing_history_path(mkt)

        with WallpaperEngine._BING_HISTORY_LOCK:
            history, updated = WallpaperEngine._load_bing_history(path)
            # 6 小时内且已有历史：不再重复请求官方接口；首次和历史不足时
            # 由下一次刷新/次日启动继续累积。
            if history and time.time() - updated < ttl:
                return history[start:start + count]

            fresh = WallpaperEngine._fetch_bing_official(16, mkt, 0)
            if fresh:
                merged = WallpaperEngine._merge_bing_history(history, fresh)
                WallpaperEngine._save_bing_history(path, merged, time.time())
                return merged[start:start + count]

            # 官方接口失败时直接用历史兜底，不把已有内容弄丢。
            return history[start:start + count] if history else []

    @staticmethod
    def _fetch_bing_official(count: int, mkt: str = 'zh-CN',
                             start: int = 0) -> list:
        """Bing 官方接口：单次最多 8 张，idx 0/8 合并约 15 张唯一图。"""
        import concurrent.futures as cf

        def fetch_batch(idx, timeout=8):
            # 本机实测 bing.com 稳定在 0.3s 左右；www.bing.com 偶尔会
            # 卡十几秒，因此首屏只走 bing.com，失败就直接用本地历史兜底。
            url = (f'https://bing.com/HPImageArchive.aspx?format=js'
                   f'&idx={idx}&n=8&mkt={mkt}')
            try:
                req = urllib.request.Request(
                    url, headers={'User-Agent': 'Mozilla/5.0'})
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    data = json.loads(resp.read().decode('utf-8', 'ignore'))
                return data.get('images', [])
            except Exception:
                return []

        # idx=16 开始基本只重复 idx=8 的日期；只取两个批次，既覆盖
        # 尽可能多的日期，也避免把首屏加载拖长。
        indices = [start, start + 8] if count > 8 else [start]
        batches = {}
        with cf.ThreadPoolExecutor(max_workers=max(1, len(indices))) as ex:
            futures = {ex.submit(fetch_batch, idx): idx for idx in indices}
            for fut, idx in futures.items():
                try:
                    batches[idx] = fut.result()
                except Exception:
                    batches[idx] = []

        # 只要有一个批次成功、另一个偶发超时，就单独重试失败批次；
        # 两批都失败通常意味着断网，不再等待，直接用历史兜底。
        if any(batches.get(i) for i in indices):
            for idx in indices:
                if not batches.get(idx):
                    batches[idx] = fetch_batch(idx, timeout=5)

        result = []
        seen = set()
        for idx in indices:
            for item in batches.get(idx, []):
                raw = item.get('url', '')
                if not raw:
                    continue
                base = raw.split('&')[0]
                if not base:
                    continue
                full = 'https://www.bing.com' + base
                uid = item.get('enddate', '') or full
                if uid in seen:
                    continue
                seen.add(uid)
                thumb = 'https://www.bing.com' + base.replace(
                    '_1920x1080', '_400x240')
                copyright_ = (item.get('copyright', '') or '')
                short = (copyright_.split('(')[0].split('（')[0]
                         .split('©')[0].strip())
                result.append({
                    'id': uid,
                    'title': (short[:16] + '…') if len(short) > 18 else (short or '必应每日'),
                    'author': copyright_ or 'Bing',
                    'resolution': '1920x1080',
                    'thumb': thumb,
                    'full': full,
                    'source': 'bing',
                })
                if len(result) >= count:
                    break
            if len(result) >= count:
                break
        return result

    # ---------- 在线壁纸：Deepin / UOS 精选 ----------

    _DEEPIN_CDN = 'https://files.itab.link/wallpaper/deepin'
    _OSS_THUMB = ('?x-oss-process=image/resize,limit_0,m_fill,w_320,h_180'
                  '/quality,q_80/format,webp')

    @staticmethod
    def fetch_deepin_list(ttl: float = 12 * 3600) -> list:
        """deepin / UOS 精选 26 张；列表用 CDN 压缩缩略图，原图点开再取。"""
        cache_path = WallpaperEngine._cache_path('deepin_26')
        cached = WallpaperEngine._read_cache(cache_path, ttl)
        if cached:
            return cached

        result = []
        for i in range(26):
            full = f'{WallpaperEngine._DEEPIN_CDN}/{i}.jpg'
            result.append({
                'id': f'deepin-{i:02d}',
                'title': f'Deepin 精选 {i + 1:02d}',
                'author': 'deepin / UOS',
                'resolution': '2560x1440',
                'thumb': full + WallpaperEngine._OSS_THUMB,
                'full': full,
                'source': 'deepin',
            })

        try:
            with open(cache_path, 'w', encoding='utf-8') as f:
                json.dump(result, f, ensure_ascii=False)
        except Exception:
            pass
        return result

    # ---------- 在线壁纸：Wallhaven / Pixabay ----------

    _WALLHAVEN_API = 'https://wallhaven.cc/api/v1/search'
    _PIXABAY_API = 'https://pixabay.com/api/'

    @staticmethod
    def fetch_wallhaven_list(count: int = 24, page: int = 1,
                             ttl: float = 6 * 3600) -> list:
        """Wallhaven 热门 4K（SFW）。

        只取 toplist 的 16:9、2560×1440 以上图片，一页 24 张；匿名访问
        强制 purity=100，不混入 sketchy / NSFW。Wallhaven 的 API 有
        45 次/分钟限制，这里只在进来源或刷新时请求一次，并缓存 6 小时。
        """
        count = max(1, min(24, int(count)))
        page = max(1, int(page))
        cache_path = WallpaperEngine._cache_path(
            f'wallhaven_{page}_{count}')
        cached = WallpaperEngine._read_cache(cache_path, ttl)
        if cached:
            return cached
        stale = WallpaperEngine._read_cache(cache_path, 30 * 24 * 3600)

        params = {
            'sorting': 'toplist',
            'topRange': '1M',
            'purity': '100',       # 只允许 SFW
            'categories': '111',   # 风景 / 动漫 / 人物，仍受 purity 限制
            'atleast': '2560x1440',
            'ratios': '16x9',
            'page': str(page),
        }
        url = WallpaperEngine._WALLHAVEN_API + '?' + urllib.parse.urlencode(params)
        try:
            req = urllib.request.Request(
                url, headers={
                    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)',
                    'Accept': 'application/json',
                })
            with urllib.request.urlopen(req, timeout=18) as resp:
                data = json.loads(resp.read().decode('utf-8', 'ignore'))
        except Exception:
            return stale or []

        result = []
        for item in data.get('data', []) or []:
            full = item.get('path') or ''
            if not full.startswith('http'):
                continue
            thumbs = item.get('thumbs') or {}
            thumb = thumbs.get('small') or thumbs.get('original') or full
            tags = item.get('tags') or []
            title = 'Wallhaven 4K'
            if tags:
                first = tags[0]
                title = (first.get('name') if isinstance(first, dict)
                         else str(first)) or title
            title = (title[:18] + '…') if len(title) > 20 else title
            result.append({
                'id': str(item.get('id') or ''),
                'title': title,
                'author': 'Wallhaven',
                'resolution': item.get('resolution') or '4K',
                'thumb': thumb,
                'full': full,
                'source': 'wallhaven',
            })
            if len(result) >= count:
                break

        if result:
            WallpaperEngine._write_cache(cache_path, result)
        return result or stale or []

    @staticmethod
    def fetch_pixabay_list(api_key: str, count: int = 24, page: int = 1,
                           ttl: float = 24 * 3600) -> list:
        """Pixabay 编辑精选（需免费 API Key）。

        Pixabay 默认 Key 返回 largeImageURL（最长边 1280）；如果账号被
        批准 full API access，会优先使用 fullHDURL / imageURL。接口要求
        结果缓存 24 小时，这里按 Key 哈希分开缓存，不把 Key 写进缓存名。
        """
        key = (api_key or '').strip()
        if not key:
            return []
        count = max(1, min(24, int(count)))
        page = max(1, int(page))
        key_hash = hashlib.md5(key.encode('utf-8')).hexdigest()[:10]
        cache_path = WallpaperEngine._cache_path(
            f'pixabay_{key_hash}_{page}_{count}')
        cached = WallpaperEngine._read_cache(cache_path, ttl)
        if cached:
            return cached
        stale = WallpaperEngine._read_cache(cache_path, 30 * 24 * 3600)

        params = {
            'key': key,
            'image_type': 'photo',
            'orientation': 'horizontal',
            'category': 'backgrounds',
            'min_width': '1920',
            'min_height': '1080',
            'safesearch': 'true',
            'order': 'popular',
            'page': str(page),
            'per_page': str(count),
        }

        hits = []
        # 编辑精选数量较少时回退到普通热门，避免首屏空着。
        for editors_choice in ('true', 'false'):
            query = dict(params)
            query['editors_choice'] = editors_choice
            url = WallpaperEngine._PIXABAY_API + '?' + urllib.parse.urlencode(query)
            try:
                req = urllib.request.Request(
                    url, headers={
                        'User-Agent': 'Paperly/1.0',
                        'Accept': 'application/json',
                    })
                with urllib.request.urlopen(req, timeout=18) as resp:
                    data = json.loads(resp.read().decode('utf-8', 'ignore'))
                hits = data.get('hits') or []
            except Exception:
                hits = []
            if hits:
                break

        result = []
        for item in hits:
            thumb = (item.get('webformatURL')
                     or item.get('previewURL') or '')
            hd = item.get('fullHDURL') or item.get('imageURL') or ''
            full = hd or item.get('largeImageURL') or thumb
            if not thumb or not full:
                continue
            tags = (item.get('tags') or '').split(',')
            title = next((t.strip() for t in tags if t.strip()), 'Pixabay 精选')
            title = (title[:18] + '…') if len(title) > 20 else title
            width = item.get('imageWidth')
            height = item.get('imageHeight')
            resolution = (f'{width}x{height}' if hd and width and height
                          else '1280 预览')
            result.append({
                'id': str(item.get('id') or ''),
                'title': title,
                'author': item.get('user') or 'Pixabay',
                'resolution': resolution,
                'thumb': thumb,
                'full': full,
                'source': 'pixabay',
            })
            if len(result) >= count:
                break

        if result:
            WallpaperEngine._write_cache(cache_path, result)
        return result or stale or []

    # ---------- 在线壁纸：下载 ----------

    def download_online(self, image_url: str, filename: str = None) -> Optional[str]:
        """下载在线壁纸到第一个壁纸文件夹（或默认下载目录）"""
        if self.wallpaper_folders:
            save_dir = self.wallpaper_folders[0]
        else:
            # 默认下载目录
            save_dir = os.path.join(os.path.expanduser('~'), 'Pictures', 'Paperly')
            os.makedirs(save_dir, exist_ok=True)
            self.add_folder(save_dir)

        if filename is None:
            # 从URL提取id
            try:
                img_id = image_url.split('/id/')[1].split('/')[0]
                filename = f'unsplash_{img_id}.jpg'
            except IndexError:
                filename = f'wallpaper_{random.randint(10000,99999)}.jpg'

        save_path = os.path.join(save_dir, filename)
        if os.path.exists(save_path):
            return save_path  # 已下载过

        try:
            req = urllib.request.Request(image_url, headers={'User-Agent': 'Paperly/1.0'})
            with urllib.request.urlopen(req, timeout=30) as resp:
                with open(save_path, 'wb') as f:
                    f.write(resp.read())
            # 重新扫描图片
            self.scan_images()
            return save_path
        except Exception:
            return None

    # ---------- 标签管理 ----------

    TAG_MAX_LEN = 6

    @staticmethod
    def clean_tag(tag: str) -> str:
        """去掉 # 前缀与首尾空白，标签最多 6 个字符"""
        text = str(tag or '').strip()
        if text.startswith('#'):
            text = text.lstrip('#').strip()
        return text[:WallpaperEngine.TAG_MAX_LEN]

    def add_tag(self, image_path: str, tag: str):
        """给图片添加标签"""
        tag = self.clean_tag(tag)
        if not tag:
            return
        if image_path not in self.tags:
            self.tags[image_path] = []
        if tag not in self.tags[image_path]:
            self.tags[image_path].append(tag)
            self.save_config()

    def remove_tag(self, image_path: str, tag: str):
        """移除图片的某个标签"""
        if image_path in self.tags and tag in self.tags[image_path]:
            self.tags[image_path].remove(tag)
            if not self.tags[image_path]:
                del self.tags[image_path]
            self.save_config()

    def get_tags(self, image_path: str) -> list:
        """获取图片的所有标签"""
        return self.tags.get(image_path, [])

    def get_tag_color(self, tag: str, default: str = '#6f9bff') -> str:
        color = self.tag_colors.get(tag)
        return color if isinstance(color, str) and color else default

    def set_tag_color(self, tag: str, color: str):
        """设置标签显示颜色，传空字符串则恢复默认"""
        tag = self.clean_tag(tag)
        if not tag:
            return
        color = str(color or '').strip()
        if not color:
            self.tag_colors.pop(tag, None)
        elif (len(color) == 7 and color.startswith('#')
              and all(c in '0123456789abcdefABCDEF' for c in color[1:])):
            self.tag_colors[tag] = color.lower()
        else:
            return
        self.save_config()

    def get_all_tags(self) -> list:
        """获取所有标签（去重，按使用频率排序）"""
        tag_count = {}
        for tags in self.tags.values():
            for t in tags:
                tag_count[t] = tag_count.get(t, 0) + 1
        # 按使用次数降序排列
        return sorted(tag_count.keys(), key=lambda t: -tag_count[t])

    def get_images_by_tag(self, tag: str) -> list:
        """获取带指定标签的所有图片"""
        # all_images 是列表，原先用 `in` 做线性查找；先转成集合再判定成员
        known = set(self.all_images)
        result = []
        for img, tags in self.tags.items():
            if tag in tags and img in known:
                result.append(img)
        return result

    def rename_tag(self, old_tag: str, new_tag: str):
        """重命名标签"""
        new_tag = self.clean_tag(new_tag)
        if not new_tag or old_tag == new_tag:
            return
        for img in self.tags:
            if old_tag in self.tags[img]:
                self.tags[img].remove(old_tag)
                if new_tag not in self.tags[img]:
                    self.tags[img].append(new_tag)
        color = self.tag_colors.pop(old_tag, None)
        if color and new_tag not in self.tag_colors:
            self.tag_colors[new_tag] = color
        self.save_config()

    def delete_tag(self, tag: str):
        """删除标签（从所有图片中移除）"""
        for img in list(self.tags.keys()):
            if tag in self.tags[img]:
                self.tags[img].remove(tag)
                if not self.tags[img]:
                    del self.tags[img]
        self.tag_colors.pop(tag, None)
        self.save_config()
