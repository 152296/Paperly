# -*- mode: python ; coding: utf-8 -*-
# 唯一发布版：单文件 onefile（生成 dist\Paperly_v1.1.0_portable.exe）

import os

# 标准体积优化：剔除运行时用不到的 Qt 组件，不改功能与视觉。
# 界面是 QWidget + QPainter；QtWebEngine 需要 Qml/Quick 运行时，不能剔除。
# 壁纸格式不含 AVIF/TIFF；翻译只保留中文和英文。
_EXCLUDE_BINARIES = {
    "qt6pdf.dll",
    "qt6virtualkeyboard.dll",
    "qtiff.dll",
    "qsvg.dll",
    "qsvgicon.dll",
    "qtvirtualkeyboardplugin.dll",
}
_EXCLUDE_BINARY_PREFIXES = ("_avif.",)
_EXCLUDE_MODULES = [
    "PySide6.QtPdf",
    "PySide6.QtVirtualKeyboard",
    "PIL._avif",
]


def _keep_data(name):
    base = os.path.basename(name).lower()
    if base.endswith(".qm"):
        return "zh_cn" in base or "_en" in base
    return True


a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=[],
    datas=[('app_icon.ico', '.')],
    hiddenimports=['bs4', 'soupsieve'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=_EXCLUDE_MODULES,
    noarchive=False,
    optimize=0,
)
a.binaries = [
    item for item in a.binaries
    if os.path.basename(item[0]).lower() not in _EXCLUDE_BINARIES
    and not os.path.basename(item[0]).lower().startswith(_EXCLUDE_BINARY_PREFIXES)
]
a.datas = [item for item in a.datas if _keep_data(item[0])]

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='Paperly_v1.1.0_portable',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon='app_icon.ico',
)
