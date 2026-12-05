"""
矢量线性图标库
所有图标用 QPainter 在 24x24 网格上绘制，统一 1.7px 圆头描边。
不依赖任何外部图片文件，打包成 exe 后依然可用。
"""
import math

from PySide6.QtCore import Qt, QRectF, QPointF, QSize
from PySide6.QtGui import (
    QPixmap, QPainter, QPen, QColor, QPainterPath,
    QIcon, QLinearGradient, QBrush, QFont,
)

GRID = 24.0
_CACHE = {}


# ------------------------------------------------------------------
# 内部绘图工具
# ------------------------------------------------------------------

def _star_path(cx=12.0, cy=12.2, ro=8.3, ri=3.5):
    path = QPainterPath()
    for i in range(10):
        ang = -math.pi / 2 + i * math.pi / 5.0
        r = ro if i % 2 == 0 else ri
        x = cx + r * math.cos(ang)
        y = cy + r * math.sin(ang)
        if i == 0:
            path.moveTo(x, y)
        else:
            path.lineTo(x, y)
    path.closeSubpath()
    return path


def _poly(p, pts, close=False):
    path = QPainterPath()
    path.moveTo(*pts[0])
    for pt in pts[1:]:
        path.lineTo(*pt)
    if close:
        path.closeSubpath()
    p.drawPath(path)


def _rrect(p, x, y, w, h, r):
    path = QPainterPath()
    path.addRoundedRect(QRectF(x, y, w, h), r, r)
    p.drawPath(path)


def _draw(p, name, filled=False):
    """在 24x24 坐标系里绘制指定图标。p 的画笔/画刷已由调用方设置。"""
    color = p.pen().color()

    if name == "folder":
        path = QPainterPath()
        path.moveTo(3.2, 9.4)
        path.lineTo(3.2, 6.7)
        path.quadTo(3.2, 5.3, 4.7, 5.3)
        path.lineTo(9.1, 5.3)
        path.quadTo(10.0, 5.3, 10.5, 5.9)
        path.lineTo(11.7, 7.5)
        path.lineTo(19.3, 7.5)
        path.quadTo(20.8, 7.5, 20.8, 9.0)
        path.lineTo(20.8, 17.2)
        path.quadTo(20.8, 18.8, 19.3, 18.8)
        path.lineTo(4.7, 18.8)
        path.quadTo(3.2, 18.8, 3.2, 17.2)
        path.closeSubpath()
        p.drawPath(path)

    elif name == "grid":
        for (x, y) in ((3.6, 3.6), (13.2, 3.6), (3.6, 13.2), (13.2, 13.2)):
            _rrect(p, x, y, 7.2, 7.2, 2.0)

    elif name == "star":
        sp = _star_path()
        if filled:
            p.fillPath(sp, QBrush(color))
        else:
            p.drawPath(sp)

    elif name == "globe":
        p.drawEllipse(QPointF(12, 12), 8.3, 8.3)
        p.drawEllipse(QPointF(12, 12), 3.5, 8.3)
        p.drawLine(QPointF(3.9, 12), QPointF(20.1, 12))
        p.drawLine(QPointF(5.4, 8.1), QPointF(18.6, 8.1))
        p.drawLine(QPointF(5.4, 15.9), QPointF(18.6, 15.9))

    elif name == "tag":
        path = QPainterPath()
        path.moveTo(13.2, 3.9)
        path.lineTo(18.6, 3.9)
        path.quadTo(20.1, 3.9, 20.1, 5.4)
        path.lineTo(20.1, 10.8)
        path.lineTo(11.5, 19.4)
        path.quadTo(10.4, 20.5, 9.3, 19.4)
        path.lineTo(4.6, 14.7)
        path.quadTo(3.5, 13.6, 4.6, 12.5)
        path.closeSubpath()
        p.drawPath(path)
        p.save()
        p.setBrush(QBrush(color))
        p.drawEllipse(QPointF(16.5, 7.5), 1.15, 1.15)
        p.restore()

    elif name == "pencil":
        path = QPainterPath()
        path.moveTo(4.0, 20.0)
        path.lineTo(5.2, 15.6)
        path.lineTo(15.9, 4.9)
        path.quadTo(17.0, 3.8, 18.1, 4.9)
        path.lineTo(19.1, 5.9)
        path.quadTo(20.2, 7.0, 19.1, 8.1)
        path.lineTo(8.4, 18.8)
        path.closeSubpath()
        p.drawPath(path)
        _poly(p, [(14.6, 6.2), (17.8, 9.4)])

    elif name == "chevron-left":
        _poly(p, [(14.4, 5.6), (8.4, 12.0), (14.4, 18.4)])

    elif name == "chevron-right":
        _poly(p, [(9.6, 5.6), (15.6, 12.0), (9.6, 18.4)])

    elif name == "chevron-down":
        _poly(p, [(5.6, 9.6), (12.0, 15.6), (18.4, 9.6)])

    elif name == "play":
        path = QPainterPath()
        path.moveTo(8.6, 5.6)
        path.lineTo(18.6, 12.0)
        path.lineTo(8.6, 18.4)
        path.closeSubpath()
        p.fillPath(path, QBrush(color))

    elif name == "pause":
        for x in (8.2, 13.4):
            path = QPainterPath()
            path.addRoundedRect(QRectF(x, 5.6, 3.0, 12.8), 1.4, 1.4)
            p.fillPath(path, QBrush(color))

    elif name == "download":
        p.drawLine(QPointF(12, 4.2), QPointF(12, 14.8))
        _poly(p, [(7.4, 10.4), (12, 15.0), (16.6, 10.4)])
        _poly(p, [(4.8, 16.6), (4.8, 19.2), (19.2, 19.2), (19.2, 16.6)])

    elif name == "check":
        _poly(p, [(5.2, 12.3), (9.8, 17.0), (18.8, 7.2)])

    elif name == "plus":
        p.drawLine(QPointF(12, 5.4), QPointF(12, 18.6))
        p.drawLine(QPointF(5.4, 12), QPointF(18.6, 12))

    elif name == "minus":
        p.drawLine(QPointF(5.4, 12), QPointF(18.6, 12))

    elif name == "shuffle":
        p1 = QPainterPath()
        p1.moveTo(3.4, 7.0)
        p1.lineTo(6.2, 7.0)
        p1.cubicTo(8.4, 7.0, 9.4, 8.6, 10.6, 10.3)
        p1.cubicTo(11.8, 12.0, 13.0, 14.0, 15.4, 14.4)
        p1.lineTo(19.6, 14.4)
        p.drawPath(p1)
        p2 = QPainterPath()
        p2.moveTo(3.4, 16.6)
        p2.lineTo(6.2, 16.6)
        p2.cubicTo(8.4, 16.6, 9.4, 15.4, 10.6, 13.7)
        p2.cubicTo(11.8, 12.0, 13.0, 9.2, 15.4, 8.8)
        p2.lineTo(19.6, 8.8)
        p.drawPath(p2)
        _poly(p, [(17.4, 6.1), (20.4, 8.8), (17.4, 11.5)])
        _poly(p, [(17.4, 11.7), (20.4, 14.4), (17.4, 17.1)])

    elif name == "monitor":
        _rrect(p, 3.0, 4.8, 18.0, 11.6, 2.2)
        p.drawLine(QPointF(12, 16.4), QPointF(12, 19.4))
        p.drawLine(QPointF(8.4, 19.4), QPointF(15.6, 19.4))

    elif name == "image":
        _rrect(p, 3.2, 4.4, 17.6, 15.2, 2.6)
        p.drawEllipse(QPointF(8.7, 9.4), 1.55, 1.55)
        _poly(p, [(4.4, 17.6), (9.6, 12.4), (13.0, 15.8), (16.0, 13.2), (19.6, 16.8)])

    elif name == "film":
        _rrect(p, 3.0, 5.2, 18.0, 13.6, 2.4)
        p.drawLine(QPointF(8.4, 5.2), QPointF(8.4, 18.8))
        p.drawLine(QPointF(15.6, 5.2), QPointF(15.6, 18.8))
        p.drawLine(QPointF(3.0, 9.0), QPointF(8.4, 9.0))
        p.drawLine(QPointF(3.0, 15.0), QPointF(8.4, 15.0))
        p.drawLine(QPointF(15.6, 9.0), QPointF(21.0, 9.0))
        p.drawLine(QPointF(15.6, 15.0), QPointF(21.0, 15.0))

    elif name == "refresh":
        p.drawArc(QRectF(3.6, 3.6, 16.8, 16.8), 60 * 16, 250 * 16)
        _poly(p, [(17.2, 3.6), (20.4, 7.2), (16.2, 8.2)])

    elif name == "settings":
        # 三条滑杆 + 圆形滑块，小尺寸下也清晰
        for y, kx in ((6.7, 9.3), (12.0, 15.0), (17.3, 8.1)):
            p.drawLine(QPointF(3.6, y), QPointF(kx - 2.6, y))
            p.drawLine(QPointF(kx + 2.6, y), QPointF(20.4, y))
            p.drawEllipse(QPointF(kx, y), 2.5, 2.5)

    elif name == "trash":
        p.drawLine(QPointF(4.4, 7.0), QPointF(19.6, 7.0))
        _poly(p, [(9.4, 7.0), (9.4, 4.9), (14.6, 4.9), (14.6, 7.0)])
        _poly(p, [(6.2, 7.0), (7.0, 19.1), (17.0, 19.1), (17.8, 7.0)])
        p.drawLine(QPointF(10.3, 10.5), QPointF(10.6, 15.8))
        p.drawLine(QPointF(13.7, 10.5), QPointF(13.4, 15.8))

    elif name == "clock":
        p.drawEllipse(QPointF(12, 12), 8.2, 8.2)
        _poly(p, [(12.0, 7.2), (12.0, 12.2), (15.4, 14.0)])

    elif name == "x":
        p.drawLine(QPointF(6.2, 6.2), QPointF(17.8, 17.8))
        p.drawLine(QPointF(17.8, 6.2), QPointF(6.2, 17.8))

    elif name == "search":
        p.drawEllipse(QPointF(10.6, 10.6), 6.2, 6.2)
        p.drawLine(QPointF(15.2, 15.2), QPointF(20.2, 20.2))

    elif name == "layers":
        _poly(p, [(12, 3.4), (20.6, 8.0), (12, 12.6), (3.4, 8.0)], close=True)
        _poly(p, [(3.4, 12.4), (12, 17.0), (20.6, 12.4)])
        _poly(p, [(3.4, 16.4), (12, 21.0), (20.6, 16.4)])

    elif name == "info":
        p.drawEllipse(QPointF(12, 12), 8.2, 8.2)
        p.drawLine(QPointF(12, 10.9), QPointF(12, 16.7))
        p.save()
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(color))
        p.drawEllipse(QPointF(12, 7.8), 1.05, 1.05)
        p.restore()

    elif name == "dot":
        p.setBrush(QBrush(color))
        p.drawEllipse(QPointF(12, 12), 2.6, 2.6)

    elif name == "panel":
        # 侧栏开关：圆角矩形外框 + 左侧栏位。
        # filled（侧栏显示）时左栏实心；隐藏时左栏只留一条虚线感的短竖，暗示「可展开」
        _rrect(p, 3.2, 4.8, 17.6, 14.4, 3.4)
        if filled:
            p.save()
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(color))
            p.drawRoundedRect(QRectF(4.6, 6.2, 4.2, 11.6), 1.6, 1.6)
            p.restore()
        else:
            p.drawLine(QPointF(9.4, 8.6), QPointF(9.4, 15.4))

    elif name == "win-min":
        p.drawLine(QPointF(5.6, 12.4), QPointF(18.4, 12.4))

    elif name == "win-max":
        _rrect(p, 5.2, 5.2, 13.6, 13.6, 1.8)

    elif name == "win-restore":
        # 前窗 + 后窗错位叠放，表示「还原」
        p.drawLine(QPointF(8.6, 5.2), QPointF(17.4, 5.2))
        p.drawLine(QPointF(18.8, 5.6), QPointF(18.8, 15.0))
        _rrect(p, 5.2, 8.4, 13.6, 13.0, 1.8)

    elif name == "win-close":
        p.drawLine(QPointF(6.4, 6.4), QPointF(17.6, 17.6))
        p.drawLine(QPointF(17.6, 6.4), QPointF(6.4, 17.6))


# ------------------------------------------------------------------
# 渲染与缓存
# ------------------------------------------------------------------

def _render(name, size, color, stroke, filled, dpr):
    px = max(1, int(round(size * dpr)))
    pm = QPixmap(px, px)
    pm.fill(Qt.transparent)
    pm.setDevicePixelRatio(dpr)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.SmoothPixmapTransform, True)
    p.scale(size / GRID, size / GRID)

    pen = QPen(QColor(color), stroke)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)

    _draw(p, name, filled)
    p.end()
    return pm


def pixmap(name, size=20, color="#c9d2de", stroke=1.7, filled=False, dpr=1.0):
    key = (name, size, color, round(stroke, 2), filled, round(dpr, 2))
    pm = _CACHE.get(key)
    if pm is None:
        pm = _render(name, size, color, stroke, filled, dpr)
        _CACHE[key] = pm
    return pm


def icon(name, size=20, color="#c9d2de", stroke=1.7, filled=False):
    ic = QIcon()
    ic.addPixmap(pixmap(name, size, color, stroke, filled, 1.0))
    ic.addPixmap(pixmap(name, size, color, stroke, filled, 2.0))
    return ic


def logo_pixmap(size=28):
    """App 标识：紫蓝渐变圆角方块 + 白色图片图形"""
    dpr = 2.0
    pm = QPixmap(int(size * dpr), int(size * dpr))
    pm.fill(Qt.transparent)
    pm.setDevicePixelRatio(dpr)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)

    grad = QLinearGradient(0, 0, size, size)
    grad.setColorAt(0.0, QColor("#5b8cff"))
    grad.setColorAt(1.0, QColor("#8a5cff"))
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, size, size), size * 0.29, size * 0.29)
    p.fillPath(path, QBrush(grad))

    p.scale(size / GRID * 0.72, size / GRID * 0.72)
    p.translate(GRID * 0.19, GRID * 0.19)
    pen = QPen(QColor("#ffffff"), 1.9)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    _draw(p, "image", False)
    p.end()
    return pm


def text_pixmap(text, w, h, color="#5f6878", pixel=10, dpr=2.0):
    pm = QPixmap(int(w * dpr), int(h * dpr))
    pm.fill(Qt.transparent)
    pm.setDevicePixelRatio(dpr)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    f = QFont("Microsoft YaHei UI")
    f.setPixelSize(pixel)
    p.setFont(f)
    p.setPen(QColor(color))
    p.drawText(QRectF(0, 0, w, h), Qt.AlignCenter, text)
    p.end()
    return pm
