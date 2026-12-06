#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ModObjects Studio — 闪电战（Blitzkrieg）modobjects.xml 编辑器

面向 Mission Kursk 等 MOD 的 modobjects 数据库：
  · 从 *.pak（ZIP）里直接读取 / 回写 modobjects.xml，保留原注释
  · 资源管理器式的多选（Ctrl / Shift / 框选 / 隔行选择）
  · 表头排序、即时筛选、内联编辑、批量修改、撤销重做
  · 校验：空字段、重名、路径精确 / 近似 / 缺失

单文件源码，只依赖 PySide6。打包命令见 README。
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import traceback
import zipfile
import zlib
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from string import Template
from typing import Callable, Iterable, Optional

APP_NAME = "ModObjects Studio"
APP_ID = "ModObjectsStudio"
VERSION = "2.0.62"
DEFAULT_DIR = r"F:\闪电战 MK+IF+CW（1940～1990）\Run\mods\Mission Kursk\Data"

# 界面字体比例（1.0 = 原始字号；可在“查看 → 字体大小”里调整）
UI_SCALE = 1.0


def default_font_scale() -> float:
    """Win7 的系统字号偏小，默认给更大的 130%；Win10/11 维持 115%。"""
    if sys.platform == "win32":
        try:
            v = sys.getwindowsversion()
            if v.major == 6 and v.minor == 1:
                return 1.3
        except Exception:
            pass
    return 1.15


def px(n) -> int:
    """按当前界面比例换算像素尺寸；正数至少保留 1px，避免 50% 下边框消失。"""
    v = float(n)
    return max(1 if v > 0 else 0, int(round(v * UI_SCALE)))

FIELDS = ("name", "type", "game_type", "path")
FIELD_LABELS = {"name": "名称", "type": "类型", "game_type": "游戏类型", "path": "路径"}

# 路径校验可自动补全的扩展名（闪电战资源常见类型）
PATH_SUFFIXES = (".mod", ".xml", ".dds", ".san", ".tga", ".wav", ".spr", ".bmp")


# =====================================================================
#  主题
# =====================================================================
THEMES: dict[str, dict[str, str]] = {
    # 亮色：Windows 11 资源管理器
    "light": {
        "bg": "#f3f3f3",
        "surface": "#ffffff",
        "surface2": "#f9f9f9",
        "surface3": "#efefef",
        "pane": "#f9f9f9",
        "border": "#e5e5e5",
        "border_hi": "#d6d6d6",
        "text": "#1b1b1b",
        "dim": "#3f3f3f",
        "muted": "#767676",
        "accent": "#0067c0",
        "accent_hi": "#1975c5",
        "accent_down": "#005ba8",
        "accent_text": "#ffffff",
        "sel": "#e5f1fb",
        "sel_border": "#b6dcf8",
        "sel_idle": "#efefef",
        "sel_bar": "#0067c0",
        "hover": "#f5f5f5",
        "zebra": "#ffffff",
        "ok": "#0f7b3f",
        "warn": "#9d5d00",
        "danger": "#c42b1c",
        "info": "#0067c0",
        "scroll": "#00000000",
        "scroll_handle": "#cdcdcd",
        "shadow": "#00000022",
        "menu_bg": "#ffffff",
        "header": "#ffffff",
        "header_text": "#5f5f5f",
        "toast": "#ffffff",
        "nav_sel": "#eaeaea",
        "nav_hover": "#ededed",
        "cmd_hover": "#eaeaea",
        "pill_a": "#eaf0fb",
        "logo_a": "#2f7bf0",
        "logo_b": "#6a5cf0",
    },
    # 深色：Windows 11 深色主题
    "dark": {
        "bg": "#202020",
        "surface": "#272727",
        "surface2": "#2b2b2b",
        "surface3": "#323232",
        "pane": "#272727",
        "border": "#3a3a3a",
        "border_hi": "#4a4a4a",
        "text": "#f0f0f0",
        "dim": "#c9c9c9",
        "muted": "#9a9a9a",
        "accent": "#4cc2ff",
        "accent_hi": "#6ccfff",
        "accent_down": "#38a8e0",
        "accent_text": "#08222f",
        "sel": "#2d4356",
        "sel_border": "#3f5d75",
        "sel_idle": "#3a3a3a",
        "sel_bar": "#4cc2ff",
        "hover": "#2f2f2f",
        "zebra": "#282828",
        "ok": "#4ade80",
        "warn": "#f0b64b",
        "danger": "#ff7b72",
        "info": "#4cc2ff",
        "scroll": "#00000000",
        "scroll_handle": "#4a4a4a",
        "shadow": "#00000066",
        "menu_bg": "#2b2b2b",
        "header": "#272727",
        "header_text": "#bdbdbd",
        "toast": "#2b2b2b",
        "nav_sel": "#333333",
        "nav_hover": "#2e2e2e",
        "cmd_hover": "#333333",
        "pill_a": "#2f4356",
        "logo_a": "#2f7bf0",
        "logo_b": "#6a5cf0",
    },
}

# 类型 / 游戏类型的徽标配色
TYPE_COLORS = {
    "sprite": "#5b8cff",
    "mesh": "#a78bfa",
    "unknown": "#8b93a3",
}
GT_COLORS = {
    "unit": "#5b8cff",
    "squad": "#35c2d6",
    "building": "#f0b64b",
    "object": "#3ddc97",
    "terraobj": "#2fbf9a",
    "sound": "#f472b6",
    "bridge": "#fb923c",
    "fence": "#a3e635",
}
PALETTE = ["#5b8cff", "#a78bfa", "#f0b64b", "#3ddc97", "#f472b6",
           "#35c2d6", "#fb923c", "#a3e635", "#c084fc", "#60a5fa"]


def tag_color(kind: str, value: str) -> str:
    if kind == "type":
        return TYPE_COLORS.get(value, PALETTE[sum(map(ord, value)) % len(PALETTE)] if value else "#8b93a3")
    return GT_COLORS.get(value, PALETTE[sum(map(ord, value)) % len(PALETTE)] if value else "#8b93a3")


# =====================================================================
#  图标（内嵌 SVG，运行时着色 / 渲染，不依赖外部文件）
# =====================================================================
ICON_PATHS = {
    "folder": '<path d="M3 7.5A2.5 2.5 0 0 1 5.5 5h3.2l1.8 2h8A2.5 2.5 0 0 1 21 9.5v8A2.5 2.5 0 0 1 18.5 20h-13A2.5 2.5 0 0 1 3 17.5z"/>',
    "folder-open": '<path d="M3 8V6.5A2.5 2.5 0 0 1 5.5 4h3.2l1.8 2h7A2.5 2.5 0 0 1 20 8.5V9"/><path d="M3.2 9.5h18l-2.1 8.2A2 2 0 0 1 17.2 19H5a2 2 0 0 1-2-2.3z"/>',
    "refresh": '<path d="M20 12a8 8 0 1 1-2.6-5.9"/><path d="M20 4v5h-5"/>',
    "search": '<circle cx="11" cy="11" r="6.5"/><path d="M16 16l4.2 4.2"/>',
    "sun": '<circle cx="12" cy="12" r="4"/><path d="M12 2.8v2.2M12 19v2.2M4.2 4.2l1.6 1.6M18.2 18.2l1.6 1.6M2.8 12h2.2M19 12h2.2M4.2 19.8l1.6-1.6M18.2 5.8l1.6-1.6"/>',
    "moon": '<path d="M20 14.5A8.2 8.2 0 0 1 9.5 4a8.5 8.5 0 1 0 10.5 10.5z"/>',
    "undo": '<path d="M9 6L4 11l5 5"/><path d="M4 11h9a6 6 0 0 1 0 12h-2"/>',
    "redo": '<path d="M15 6l5 5-5 5"/><path d="M20 11h-9a6 6 0 0 0 0 12h2"/>',
    "save": '<path d="M5 4h11l3 3v13H5z"/><path d="M8 4v6h8V4"/><path d="M8 20v-6h8v6"/>',
    "trash": '<path d="M4 7h16"/><path d="M9 7V4.8h6V7"/><path d="M6.5 7l.9 12.2A1.8 1.8 0 0 0 9.2 21h5.6a1.8 1.8 0 0 0 1.8-1.8L17.5 7"/><path d="M10 11v6M14 11v6"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "copy": '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2"/>',
    "wand": '<path d="M4 20l9.5-9.5"/><path d="M13 5.5l.8 2.2 2.2.8-2.2.8-.8 2.2-.8-2.2-2.2-.8 2.2-.8z"/><path d="M19 3.5l.5 1.4 1.4.5-1.4.5-.5 1.4-.5-1.4-1.4-.5 1.4-.5z"/>',
    "check": '<path d="M4.5 12.5l5 5 10-11"/>',
    "check-circle": '<circle cx="12" cy="12" r="8.5"/><path d="M8 12.2l2.7 2.7L16.2 9"/>',
    "alert": '<path d="M12 3.8L21 20H3z"/><path d="M12 9v4.6M12 17v.1"/>',
    "x-circle": '<circle cx="12" cy="12" r="8.5"/><path d="M9 9l6 6M15 9l-6 6"/>',
    "x": '<path d="M6 6l12 12M18 6L6 18"/>',
    "archive": '<rect x="3" y="4" width="18" height="5" rx="1.5"/><path d="M4.6 9v9.4A1.6 1.6 0 0 0 6.2 20h11.6a1.6 1.6 0 0 0 1.6-1.6V9"/><path d="M10 13h4"/>',
    "external": '<path d="M14 4h6v6"/><path d="M20 4l-8.5 8.5"/><path d="M18 14v4.5A1.5 1.5 0 0 1 16.5 20h-11A1.5 1.5 0 0 1 4 18.5v-11A1.5 1.5 0 0 1 5.5 6H10"/>',
    "chevron-down": '<path d="M6 9.5l6 6 6-6"/>',
    "chevron-left": '<path d="M14.5 6l-6 6 6 6"/>',
    "chevron-up": '<path d="M6 14.5l6-6 6 6"/>',
    "chevron-right": '<path d="M9.5 6l6 6-6 6"/>',
    "rows": '<rect x="3.5" y="5" width="17" height="4" rx="1"/><rect x="3.5" y="15" width="17" height="4" rx="1"/><path d="M7.5 12h9"/>',
    "list-check": '<path d="M4 6.5l1.5 1.5L8 5.5"/><path d="M4 16.5L5.5 18 8 15.5"/><path d="M11 7h9M11 17h9"/>',
    "select-all": '<rect x="3.5" y="3.5" width="17" height="17" rx="3"/><path d="M8 12l2.8 2.8L16.5 8.5"/>',
    "download": '<path d="M12 4v10"/><path d="M8 10.5l4 4 4-4"/><path d="M4.5 18.5h15"/>',
    "upload": '<path d="M12 20V10"/><path d="M8 13.5l4-4 4 4"/><path d="M4.5 5.5h15"/>',
    "info": '<circle cx="12" cy="12" r="8.5"/><path d="M12 11v5.5M12 7.6v.1"/>',
    "filter": '<path d="M3.5 5.5h17l-6.6 7.8v5.4l-3.8 2v-7.4z"/>',
    "edit": '<path d="M4 20h4l10.5-10.5a2.1 2.1 0 0 0-3-3L5 17z"/><path d="M13.5 6.5l3 3"/>',
    "layers": '<path d="M12 3.5l8.5 4.6L12 12.7 3.5 8.1z"/><path d="M3.5 12.4L12 17l8.5-4.6"/><path d="M3.5 16.6L12 21.2l8.5-4.6"/>',
    "more": '<circle cx="5.5" cy="12" r="1.4"/><circle cx="12" cy="12" r="1.4"/><circle cx="18.5" cy="12" r="1.4"/>',
    "file": '<path d="M6 3.5h7l5 5v12H6z"/><path d="M13 3.5v5h5"/>',
    "pin": '<path d="M12 21s6.5-6.2 6.5-10.5a6.5 6.5 0 1 0-13 0C5.5 14.8 12 21 12 21z"/><circle cx="12" cy="10.5" r="2.3"/>',
    "sort": '<path d="M7 4.5v15M7 4.5L3.8 8M7 4.5L10.2 8"/><path d="M13 7h7M13 12h5M13 17h3"/>',
    "grid": '<rect x="3.5" y="3.5" width="7" height="7" rx="1.4"/><rect x="13.5" y="3.5" width="7" height="7" rx="1.4"/><rect x="3.5" y="13.5" width="7" height="7" rx="1.4"/><rect x="13.5" y="13.5" width="7" height="7" rx="1.4"/>',
    "arrow-left": '<path d="M19 12H5"/><path d="M11 6l-6 6 6 6"/>',
    "arrow-right": '<path d="M5 12h14"/><path d="M13 6l6 6-6 6"/>',
    "arrow-up": '<path d="M12 19V5"/><path d="M6 11l6-6 6 6"/>',
    "image": '<rect x="3.5" y="4.5" width="17" height="15" rx="2"/><path d="M4.8 17.2l4.4-4.4 3.2 3.2 2.6-2.6 4.2 4.2"/>',
    "cube": '<path d="M12 3.2l8 4.4v8.8L12 20.8 4 16.4V7.6z"/><path d="M4 7.6l8 4.4 8-4.4"/><path d="M12 12v8.8"/>',
    "panel-right": '<rect x="3.5" y="4.5" width="17" height="15" rx="2"/><path d="M15 4.5v15"/>',
    "panel-left": '<rect x="3.5" y="4.5" width="17" height="15" rx="2"/><path d="M9 4.5v15"/>',
    "settings": '<circle cx="12" cy="12" r="3.2"/><path d="M12 2.8v2.4M12 18.8v2.4M2.8 12h2.4M18.8 12h2.4M5.5 5.5l1.7 1.7M16.8 16.8l1.7 1.7M18.5 5.5l-1.7 1.7M7.2 16.8l-1.7 1.7"/>',
    "tag": '<path d="M4 4h7.4l8.6 8.6-7.4 7.4L4 11.4z"/><circle cx="8.2" cy="8.2" r="1.3"/>',
    "eye": '<path d="M2.5 12s3.5-6.2 9.5-6.2S21.5 12 21.5 12s-3.5 6.2-9.5 6.2S2.5 12 2.5 12z"/><circle cx="12" cy="12" r="2.8"/>',
    "eye-off": '<path d="M3 3l18 18"/><path d="M10.6 6.1A10.8 10.8 0 0 1 12 6c6 0 9.5 6 9.5 6a17 17 0 0 1-3.2 3.9"/><path d="M6.6 7.1C4 8.8 2.5 12 2.5 12s3.5 6.2 9.5 6.2c1.5 0 2.9-.4 4-.9"/><path d="M9.9 9.9a3 3 0 0 0 4.2 4.2"/>',
}


def _hi(color: str) -> str:
    return color


def _asset_dir() -> str:
    d = os.path.join(tempfile.gettempdir(), "ModObjectsStudio", "assets")
    os.makedirs(d, exist_ok=True)
    return d


_ASSET_CACHE: dict[tuple, str] = {}


def svg_icon_path(name: str, color: str, size: int = 18) -> str:
    """把内嵌 SVG 渲染成带抗锯齿的 PNG，供 QSS（下拉箭头等）引用。"""
    key = (name, color, size)
    if key in _ASSET_CACHE and os.path.exists(_ASSET_CACHE[key]):
        return _ASSET_CACHE[key]
    from PySide6.QtCore import QByteArray, Qt
    from PySide6.QtGui import QPainter, QPixmap
    from PySide6.QtSvg import QSvgRenderer

    body = ICON_PATHS[name].replace("currentColor", color)
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" '
           'fill="none" stroke="%s" stroke-width="1.8" stroke-linecap="round" '
           'stroke-linejoin="round">%s</svg>' % (color, body))
    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    pm = QPixmap(size * 2, size * 2)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    renderer.render(p)
    p.end()
    path = os.path.join(_asset_dir(), "%s_%s_%d.png" % (name, color.lstrip("#"), size))
    pm.save(path, "PNG")
    _ASSET_CACHE[key] = path
    return path


def make_icon(name: str, color: str, size: int = 18):
    """构造 QIcon（2x 渲染，高分屏清晰）。"""
    from PySide6.QtCore import QByteArray, Qt
    from PySide6.QtGui import QIcon, QPainter, QPixmap
    from PySide6.QtSvg import QSvgRenderer

    body = ICON_PATHS[name].replace("currentColor", color)
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" '
           'fill="none" stroke="%s" stroke-width="1.8" stroke-linecap="round" '
           'stroke-linejoin="round">%s</svg>' % (color, body))
    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    pm = QPixmap(size * 2, size * 2)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    renderer.render(p)
    p.end()
    pm.setDevicePixelRatio(2.0)
    return QIcon(pm)


def app_logo(size: int = 30):
    """应用 Logo：圆角渐变方块 + 列表符号。"""
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import (QColor, QLinearGradient, QPainter, QPainterPath,
                               QPen, QPixmap)
    t = THEMES["dark"]
    pm = QPixmap(size * 3, size * 3)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    r = QRectF(1, 1, size * 3 - 2, size * 3 - 2)
    path = QPainterPath()
    path.addRoundedRect(r, size * 0.85, size * 0.85)
    grad = QLinearGradient(r.topLeft(), r.bottomRight())
    grad.setColorAt(0, QColor(t["logo_a"]))
    grad.setColorAt(1, QColor(t["logo_b"]))
    p.fillPath(path, grad)
    pen = QPen(QColor(255, 255, 255, 235))
    pen.setWidthF(size * 0.22)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    # 三行“列表”
    x0, x1 = size * 0.95, size * 1.72
    ys = [size * 0.98, size * 1.5, size * 2.02]
    for i, y in enumerate(ys):
        p.drawLine(int(x0), int(y), int(x1), int(y))
        p.setBrush(QColor(255, 255, 255, 235))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QRectF(size * 2.0, y - size * 0.10, size * 0.20, size * 0.20))
        p.setPen(pen)
    p.end()
    pm.setDevicePixelRatio(3.0)
    return pm


# =====================================================================
#  QSS
# =====================================================================
QSS_TEMPLATE = Template("""
* { outline: none; }
QWidget { color: $text; font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif; font-size: 13px; }
QMainWindow, QDialog, QWidget#Root { background: $bg; }
QWidget#AddressBar, QWidget#CommandBar { background: $bg; }
QWidget#TableHost { background: $surface; }
QFrame#NavPane { background: $pane; border-right: 1px solid $border; }
QFrame#DetailsPane { background: $pane; border-left: 1px solid $border; }
QFrame#IssueBar { background: $surface2; border-top: 1px solid $border; }
QWidget#NavBody { background: transparent; }
QWidget#NavItem { background: transparent; border-radius: 5px; }
QWidget#NavItem:hover { background: $nav_hover; }
QWidget#NavItem[selected="true"] { background: $nav_sel; }
QFrame#CrumbBar { background: transparent; border: none; }

QLabel { background: transparent; }
QLabel#AppTitle { font-size: 16px; font-weight: 600; }
QLabel#SectionTitle { color: $dim; font-size: 12px; font-weight: 600; }
QLabel#FieldLabel { color: $muted; font-size: 11px; }
QLabel#Hint, QLabel#ChipText { color: $muted; font-size: 11px; }
QLabel#Mono { font-family: "Cascadia Mono", "Consolas", monospace; font-size: 12px; color: $dim; }
QLabel#BigCount { font-size: 28px; font-weight: 600; }
QLabel#StartTitle { font-size: 26px; font-weight: 600; }
QLabel#StartSub { color: $muted; font-size: 13px; }
QListWidget#RecentList { background: transparent; border: 1px solid $border; border-radius: 6px; }
QListWidget#RecentList::item { padding: 4px 8px; color: $text; }
QLabel#NavTitle { color: $muted; font-size: 11px; font-weight: 600; padding-left: 0px; }
QLabel#NavCount { color: $muted; font-size: 11px; }

QFrame#Divider { background: $border; max-height: 1px; min-height: 1px; border: none; }
QFrame#VSep { background: $border; max-width: 1px; min-width: 1px; border: none; }
QFrame#InfoBox { background: $surface; border: 1px solid $border; border-radius: 6px; }

QLineEdit, QComboBox, QSpinBox {
    background: $surface; border: 1px solid $border; border-radius: 4px;
    padding: 5px 9px; selection-background-color: $accent; selection-color: #ffffff;
}
QLineEdit:hover, QComboBox:hover, QSpinBox:hover { border-color: $border_hi; }
QLineEdit:focus, QComboBox:focus, QSpinBox:focus { border-color: $accent; }
QLineEdit:disabled, QComboBox:disabled { color: $muted; background: $surface2; }
QLineEdit[mono="true"] { font-family: "Cascadia Mono", "Consolas", monospace; font-size: 12px; }
QLineEdit#Search { background: $surface; border: 1px solid $border; border-radius: 5px; padding: 7px 10px; }
QLineEdit#Search:focus { border-color: $accent; }

QComboBox::drop-down { border: none; width: 22px; }
QComboBox::down-arrow { image: url("$chevron"); width: 11px; height: 11px; }
QComboBox QAbstractItemView {
    background: $menu_bg; border: 1px solid $border; border-radius: 6px;
    selection-background-color: $nav_sel; selection-color: $text; padding: 4px; outline: none;
}
QComboBox QAbstractItemView::item { min-height: 26px; padding: 2px 8px; }

QPushButton {
    background: $surface; border: 1px solid $border_hi; border-radius: 4px;
    padding: 5px 13px; color: $text;
}
QPushButton:hover { background: $surface2; border-color: $border_hi; }
QPushButton:pressed { background: $surface3; }
QPushButton:disabled { color: $muted; border-color: $border; background: $surface2; }
QPushButton#Primary { background: $accent; border: 1px solid $accent; color: $accent_text; font-weight: 600; }
QPushButton#Primary:hover { background: $accent_hi; border-color: $accent_hi; }
QPushButton#Primary:pressed { background: $accent_down; }
QPushButton#Primary:disabled { background: $surface3; border-color: $border; color: $muted; }
QPushButton#Subtle { background: transparent; border-color: transparent; }
QPushButton#Subtle:hover { background: $cmd_hover; }
QPushButton#Danger { background: transparent; border-color: $border; color: $danger; }
QPushButton#Danger:hover { background: $surface2; border-color: $danger; }

QToolButton { background: transparent; border: 1px solid transparent; border-radius: 4px; padding: 4px; color: $text; }
QToolButton:hover { background: $cmd_hover; }
QToolButton:pressed { background: $surface3; }
QToolButton:disabled { color: $muted; }
QToolButton#Cmd {
    padding: 5px 8px; border-radius: 5px; font-size: 13px; color: $text;
}
QToolButton#Cmd:hover { background: $cmd_hover; }
QToolButton#Cmd:pressed { background: $surface3; }
QToolButton#Cmd:checked { background: $nav_sel; }
QToolButton#Cmd::menu-indicator {
    image: url("$chevron"); width: 9px; height: 9px;
    subcontrol-origin: padding; subcontrol-position: center right; right: 3px;
}
QToolButton#CmdMenu { padding: 5px 20px 5px 8px; }
QToolButton#CmdMenu::menu-indicator {
    image: url("$chevron"); width: 9px; height: 9px;
    subcontrol-origin: padding; subcontrol-position: center right; right: 6px;
}
QToolButton#IconBtn { padding: 6px; border-radius: 5px; }
QToolButton#Crumb { padding: 3px 6px; border-radius: 4px; color: $text; font-size: 13px; }
QToolButton#Crumb:hover { background: $cmd_hover; }
QToolButton#NavHeader {
    text-align: left; padding: 5px 8px; border-radius: 5px;
    color: $dim; font-size: 12px; font-weight: 600;
}
QToolButton#NavHeader:hover { background: $nav_hover; }
QToolButton#NavSort {
    text-align: right; padding: 2px 2px 2px 4px; border: none;
    background: transparent; color: $muted; font-size: 11px; font-weight: 500;
}
QToolButton#NavSort:hover { background: $nav_hover; border-radius: 4px; color: $text; }
QToolButton#NavSort::menu-indicator {
    image: url("$chevron"); width: 9px; height: 9px;
    subcontrol-position: right center; subcontrol-origin: padding; right: 1px;
}
QToolButton#NavArrow { border: none; background: transparent; padding: 0; }
QToolButton#NavArrow:hover { background: $nav_hover; border-radius: 3px; }
QToolButton#NavEye { border: none; background: transparent; padding: 0; }
QToolButton#NavEye:hover { background: $nav_hover; border-radius: 3px; }

QTableView { background: $surface; border: none; gridline-color: transparent; }
QTableView::item { border: none; }
QTreeWidget { background: $surface; alternate-background-color: $surface2; border: none; }
QTreeWidget::item { padding: 4px 2px; border: none; }
QTreeWidget::item:selected { background: $nav_sel; color: $text; }
QHeaderView { background: $header; }
QHeaderView::section { background: $header; border: none; padding: 0; }
QTableCornerButton::section { background: $header; border: none; }

QTabWidget::pane { border: none; background: $bg; }
QTabBar::tab {
    background: $surface; color: $dim; border: 1px solid $border;
    border-bottom: none; border-top-left-radius: 5px; border-top-right-radius: 5px;
    padding: 6px 12px; margin-right: 2px; min-width: 90px;
}
QTabBar::tab:hover { background: $surface2; color: $text; }
QTabBar::tab:selected { background: $bg; color: $text; border-color: $border_hi; }
QTabBar::close-button { margin: 2px; }

QScrollBar:vertical { background: transparent; width: 11px; margin: 2px; }
QScrollBar::handle:vertical { background: $scroll_handle; border-radius: 3px; min-height: 30px; }
QScrollBar::handle:vertical:hover { background: $border_hi; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QScrollBar:horizontal { background: transparent; height: 11px; margin: 2px; }
QScrollBar::handle:horizontal { background: $scroll_handle; border-radius: 3px; min-width: 30px; }
QScrollBar::handle:horizontal:hover { background: $border_hi; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal { background: transparent; }

QSplitter::handle { background: transparent; }
QSplitter::handle:horizontal { width: 1px; }
QSplitter::handle:hover { background: $accent; }

QMenu { background: $menu_bg; border: 1px solid $border; border-radius: 6px; padding: 4px; }
QMenu::item { padding: 6px 28px 6px 12px; border-radius: 4px; color: $text; }
QMenu::item:selected { background: $nav_sel; }
QMenu::item:disabled { color: $muted; }
QMenu::separator { height: 1px; background: $border; margin: 4px 8px; }
QMenu::icon { padding-left: 8px; }
QMenu::indicator { width: 14px; height: 14px; }
QMenu::indicator:checked { image: url("$check_text"); }

QToolTip {
    background: $toast; color: $text; border: 1px solid $border;
    padding: 4px 8px; font-size: 12px;
}

QStatusBar { background: $bg; border-top: 1px solid $border; }
QStatusBar::item { border: none; }
QStatusBar QLabel { color: $muted; font-size: 12px; }

QListWidget { background: transparent; border: none; outline: none; }
QListWidget::item { padding: 5px 6px; border-radius: 4px; color: $dim; font-size: 12px; }
QListWidget::item:hover { background: $nav_hover; }
QListWidget::item:selected { background: $nav_sel; color: $text; }

QCheckBox { spacing: 8px; color: $text; }
QCheckBox::indicator { width: 16px; height: 16px; border-radius: 3px; border: 1px solid $border_hi; background: $surface; }
QCheckBox::indicator:hover { border-color: $accent; }
QCheckBox::indicator:checked { background: $accent; border-color: $accent; image: url("$check"); }

QRadioButton { spacing: 8px; }
QRadioButton::indicator { width: 15px; height: 15px; border-radius: 8px; border: 1px solid $border_hi; background: $surface; }
QRadioButton::indicator:checked { border: 5px solid $accent; background: $surface; }

QProgressBar { background: $surface3; border: none; border-radius: 3px; height: 6px; color: transparent; }
QProgressBar::chunk { background: $accent; border-radius: 3px; }

QLabel#OverlayTitle { font-size: 14px; font-weight: 600; }
QLabel#OverlaySub { color: $muted; font-size: 12px; }
QFrame#OverlayCard { background: $surface; border: 1px solid $border; border-radius: 8px; }

QScrollArea { background: transparent; border: none; }
QScrollArea > QWidget > QWidget { background: transparent; }
""")


def build_qss(theme: dict[str, str]) -> str:
    tokens = dict(theme)
    tokens["chevron"] = svg_icon_path("chevron-down", theme["dim"], 12).replace("\\", "/")
    tokens["check"] = svg_icon_path("check", "#ffffff", 12).replace("\\", "/")
    tokens["check_text"] = svg_icon_path("check", theme["text"], 12).replace("\\", "/")
    qss = QSS_TEMPLATE.safe_substitute(tokens)
    if UI_SCALE != 1.0:
        qss = re.sub(
            r"(?<![\w.])(\d+(?:\.\d+)?)px",
            lambda m: "%dpx" % max(1, int(round(float(m.group(1)) * UI_SCALE))),
            qss,
        )
    return qss


# =====================================================================
#  设置
# =====================================================================
from PySide6.QtCore import QEvent, QObject


class _SettingsUpdateGuard(QObject):
    """拦掉 QSettings 自己排的 UpdateRequest 自动 sync。

    QSettings.setValue() 会投递 UpdateRequest，事件循环随后做一次隐式 sync；
    在这台 Windows 上单次 sync 可阻塞约 10 秒。这里改为只在关闭窗口、
    切换字体等明确需要落盘的地方调用 Settings.sync()。
    """

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.UpdateRequest:
            return True
        return super().eventFilter(obj, event)


class Settings:
    def __init__(self):
        from PySide6.QtCore import QSettings
        # 先修复历史版本可能写出的超大 INI（导航备注的 Unicode key 在
        # QSettings 的 INI 编码里反复膨胀），否则关闭窗口时 sync 会卡死。
        self._ini_path = self._probe_ini_path()
        self._repair_oversized_ini()
        self.q = QSettings(QSettings.Format.IniFormat, QSettings.Scope.UserScope,
                           "ModObjects", "ModObjectsStudio")
        self._guard = _SettingsUpdateGuard(self.q)
        self.q.installEventFilter(self._guard)

    @staticmethod
    def _probe_ini_path() -> str:
        from PySide6.QtCore import QSettings
        probe = QSettings(QSettings.Format.IniFormat, QSettings.Scope.UserScope,
                          "ModObjects", "ModObjectsStudio")
        path = probe.fileName()
        del probe
        return path

    def _repair_oversized_ini(self):
        """把历史版本写出的巨型 nav_notes/nav_colors 从 INI 里剥掉。

        只动这三个键和异常长的行，其余设置原样保留；原文件先改名备份。
        """
        path = self._ini_path
        try:
            if not path or os.path.getsize(path) < 4 * 1024 * 1024:
                return
            with open(path, "rb") as f:
                text = f.read().decode("utf-8", "replace")
        except OSError:
            return
        drop_prefixes = ("nav_notes=", "nav_note_colors=", "nav_colors=")
        kept = []
        for line in text.splitlines():
            if line.startswith(drop_prefixes):
                continue
            if len(line) > 500_000:
                continue
            kept.append(line)
        if not any(line.strip() for line in kept):
            kept = ["[General]"]
        new_text = "\n".join(kept).rstrip() + "\n"
        backup = path + ".bak-huge-" + time.strftime("%Y%m%d-%H%M%S")
        try:
            os.replace(path, backup)
            with open(path, "w", encoding="utf-8", newline="\n") as f:
                f.write(new_text)
        except OSError:
            # 修复失败时宁可不在退出时 sync，也不能让界面卡死。
            return

    def get(self, key, default=None):
        v = self.q.value(key, default)
        return v if v is not None else default

    def set(self, key, value):
        self.q.setValue(key, value)
        # QSettings.sync() 在部分 Windows 配置上会阻塞数秒；这里只写缓存，
        # 由关闭窗口、切换字体等需要立即落盘的调用方显式 sync()。

    def sync(self):
        # 极端情况下 INI 仍然很大时不要阻塞 UI；下次启动会再次尝试修复。
        try:
            if self._ini_path and os.path.getsize(self._ini_path) > 8 * 1024 * 1024:
                return
        except OSError:
            pass
        self.q.sync()

    def remove(self, key):
        self.q.remove(key)
        self.sync()


def encode_settings_json(value) -> str:
    """把 dict JSON 压成 ASCII base64，绕开 QSettings INI 的 Unicode 编码问题。"""
    raw = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_settings_json(value):
    """读取 base64 JSON；兼容旧版本的明文 JSON。"""
    if not value:
        return {}
    if isinstance(value, dict):
        return value
    token = str(value).strip()
    if token.startswith("{"):
        try:
            return json.loads(token)
        except (TypeError, ValueError):
            return {}
    try:
        padded = token + "=" * ((4 - len(token) % 4) % 4)
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
        data = json.loads(raw.decode("utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


# =====================================================================
#  数据层
# =====================================================================
class DocumentError(Exception):
    pass


DASH_RE = re.compile(r"^([ \t]*)-(?=[ \t]|$)", re.M)


def strip_leading_dash(text: str) -> tuple[str, int]:
    """清掉行首误写的 '-'（diff 残留），但不碰 '-->'。

    只在 '-' 后面是空白或行尾时替换，所以不会破坏注释结束符。
    """
    clean, n = DASH_RE.subn(r"\1", text)
    return clean, n


def decode_xml_bytes_ex(data: bytes) -> tuple[str, str]:
    """返回 (文本, 编码)。编码用于写回时保持一致。"""
    if data.startswith(b"\xef\xbb\xbf"):
        return data.decode("utf-8-sig"), "utf-8-sig"
    for enc in ("utf-8", "cp1252", "gbk"):
        try:
            return data.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "replace"), "utf-8"


def decode_xml_bytes(data: bytes) -> str:
    return decode_xml_bytes_ex(data)[0]


def indent_xml(elem, space: str = "\t", level: int = 0):
    """ET.indent 的 3.8 兼容实现（与 3.9+ 的输出保持一致）。"""
    fn = getattr(ET, "indent", None)
    if fn is not None:
        fn(elem, space=space, level=level)
        return

    if not len(elem):
        return
    pads = ["\n" + space * level]

    def children(node, lv):
        child_level = lv + 1
        try:
            child_pad = pads[child_level]
        except IndexError:
            child_pad = pads[lv] + space
            pads.append(child_pad)
        if not node.text or not node.text.strip():
            node.text = child_pad
        for child in node:
            if len(child):
                children(child, child_level)
            if not child.tail or not child.tail.strip():
                child.tail = child_pad
        if not child.tail.strip():
            child.tail = pads[lv]

    children(elem, level)


def field_text(el, tag: str) -> str:
    child = el.find(tag)
    if child is None or child.text is None:
        return ""
    return child.text.strip()


class Item:
    __slots__ = ("el", "name", "type", "game_type", "path", "state", "detail", "hint", "pak")

    def __init__(self, el):
        self.el = el
        self.name = field_text(el, "name")
        self.type = field_text(el, "type")
        self.game_type = field_text(el, "game_type")
        self.path = field_text(el, "path")
        self.state = "empty"      # exact / approx / missing / empty / unknown
        self.detail = ""          # 命中的条目
        self.hint = ""            # 附加说明
        self.pak = None           # 所属 pak 路径

    def get(self, key: str) -> str:
        return getattr(self, key)

    def values(self):
        return {k: getattr(self, k) for k in FIELDS}


class PakInfo:
    __slots__ = ("name", "path", "size", "mtime", "entries", "readable", "error",
                 "top_dirs", "root_files", "entry_order", "role")

    def __init__(self, path, size, mtime, role="mod"):
        self.name = os.path.basename(path)
        self.path = path
        self.size = size
        self.mtime = mtime
        self.entries = 0
        self.readable = False
        self.error = ""
        self.top_dirs = {}
        self.root_files = 0
        # ZIP 中央目录中条目第一次出现的顺序；用于“按 pak 内原始顺序”记录排序。
        self.entry_order = {}
        # mod = 当前打开的 mod Data；base = Run\data 基础平台。
        self.role = role


_COUNTRY_PREFIXES = ("german_", "de_", "ger_", "fra_", "french_", "pol_", "rus_", "sov_",
                     "usa_", "us_", "uk_", "eng_", "brit_", "ita_", "jap_", "hun_", "rom_")


def _name_variants(name: str) -> list[str]:
    """资源名常见的前缀差异：German_pzb39 / fra_dewoitine_… / de_sturmpioniere_…"""
    out = [name]
    parts = name.split("_")
    if len(parts) > 1 and len(parts[0]) <= 3:
        out.append("_".join(parts[1:]))
    for pre in _COUNTRY_PREFIXES:
        if name.startswith(pre) and len(name) > len(pre) + 2:
            out.append(name[len(pre):])
    seen = set()
    return [x for x in out if not (x in seen or seen.add(x))]


def detect_base_data_folder(folder: str) -> Optional[str]:
    """从 ``Run/mods/<Mod>/Data`` 推断同一游戏根目录下的 ``Run/data``。

    只做相邻目录推断，不递归搜索：避免把其它游戏或备份目录误当成基础平台。
    """
    try:
        current = os.path.abspath(folder)
        if os.path.basename(current).casefold() != "data":
            return None
        mod_dir = os.path.dirname(current)
        mods_dir = os.path.dirname(mod_dir)
        if os.path.basename(mods_dir).casefold() != "mods":
            return None
        run_dir = os.path.dirname(mods_dir)
        for name in ("data", "Data"):
            candidate = os.path.join(run_dir, name)
            if (os.path.isdir(candidate)
                    and os.path.normcase(candidate) != os.path.normcase(current)):
                return candidate
    except (OSError, ValueError):
        return None
    return None


def _has_pak_files(folder: str) -> bool:
    try:
        return any(fn.lower().endswith(".pak")
                   and os.path.isfile(os.path.join(folder, fn))
                   for fn in os.listdir(folder))
    except OSError:
        return False


def is_base_data_folder(folder: str) -> bool:
    """``Run/data`` 基础平台目录；只认 Run 下的 data，避免误判普通 Data。"""
    try:
        current = os.path.abspath(folder)
        if os.path.basename(current).casefold() != "data":
            return False
        run_dir = os.path.dirname(current)
        if os.path.basename(run_dir).casefold() != "run":
            return False
        return _has_pak_files(current)
    except (OSError, ValueError):
        return False


def normalize_open_folder(folder: str) -> tuple[str, bool]:
    """把用户在“选择目录”里点的路径规范成可索引的 Data 目录。

    返回 ``(data_folder, base_mode)``：
      · ``...\\Run`` → ``...\\Run\\data``，base_mode=True
      · ``...\\Run\\data`` → 原路径，base_mode=True
      · mod 的 ``...\\Run\\mods\\<Mod>\\Data`` → 原路径，base_mode=False
    """
    try:
        current = os.path.abspath(folder)
        if (os.path.basename(current).casefold() == "run"
                and os.path.isdir(os.path.join(current, "data"))):
            data = os.path.join(current, "data")
            if is_base_data_folder(data):
                return data, True
        if is_base_data_folder(current):
            return current, True
    except (OSError, ValueError):
        pass
    return folder, False


def detect_platform_root(folder: str) -> Optional[str]:
    """从 ``Run`` / ``Run\\data`` / ``Run\\mods\\<Mod>\\Data`` 找到 Run 根目录。"""
    try:
        current = os.path.abspath(folder)
        base = os.path.basename(current).casefold()
        if base == "run" and os.path.isdir(os.path.join(current, "data")):
            return current
        if base == "data":
            parent = os.path.dirname(current)
            if os.path.basename(parent).casefold() == "run":
                return parent
            mods_dir = os.path.dirname(parent)
            if os.path.basename(mods_dir).casefold() == "mods":
                run_dir = os.path.dirname(mods_dir)
                if os.path.basename(run_dir).casefold() == "run":
                    return run_dir
    except (OSError, ValueError):
        pass
    return None


@dataclass(frozen=True)
class RegistryRef:
    """一个可打开的注册表：基础平台 objects.xml 或 mod 的 modobjects.xml。"""
    role: str            # base / mod
    title: str
    data_folder: str
    pak_path: str
    member: str
    size: int = 0

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.role, os.path.normcase(os.path.abspath(self.pak_path)),
                self.member.lower())


def folder_has_registry(folder: str, registry_name: str) -> bool:
    """快速扫描目录内 pak 是否含指定注册表，不构建完整索引。"""
    target = registry_name.lower()
    try:
        for fn in os.listdir(folder):
            if not fn.lower().endswith(".pak"):
                continue
            path = os.path.join(folder, fn)
            try:
                with zipfile.ZipFile(path) as zf:
                    if any(not info.is_dir() and info.filename.lower().endswith(target)
                           for info in zf.infolist()):
                        return True
            except (OSError, zipfile.BadZipFile):
                continue
    except OSError:
        return False
    return False


def discover_mod_data_folders(run_root: str) -> list[str]:
    """列出 Run\\mods\\*\\Data 中确实含 modobjects.xml 的 Data 目录。"""
    result: list[str] = []
    mods_dir = os.path.join(os.path.abspath(run_root), "mods")
    try:
        names = sorted(os.listdir(mods_dir), key=str.casefold)
    except OSError:
        return result
    for name in names:
        mod_dir = os.path.join(mods_dir, name)
        if not os.path.isdir(mod_dir):
            continue
        for data_name in ("Data", "data"):
            data = os.path.join(mod_dir, data_name)
            if (os.path.isdir(data) and _has_pak_files(data)
                    and folder_has_registry(data, "modobjects.xml")):
                result.append(data)
                break
    return result



class PakIndex:
    """*.pak 的条目索引（只读，不解压）。

    可同时索引当前 mod 的 Data 和基础平台 Run/data：mod 包优先，
    基础平台只用于补全路径/资源；``modobjects.xml`` 候选只取 mod 包。
    """

    def __init__(self, folder: str, base_folder: Optional[str] = None,
                 base_mode: bool = False):
        self.folder = folder
        self.base_mode = bool(base_mode or is_base_data_folder(folder))
        self.base_folder = (base_folder
                            if base_folder and os.path.isdir(base_folder)
                            and os.path.normcase(os.path.abspath(base_folder))
                            != os.path.normcase(os.path.abspath(folder))
                            else None)
        self.paks: list[PakInfo] = []
        self.names: set[str] = set()
        self.dirs: set[str] = set()
        self.owner: dict[str, str] = {}
        self.dir_owner: dict[str, str] = {}
        self.dir_sample: dict[str, str] = {}
        self.tail2: dict[str, list[str]] = defaultdict(list)
        self.by_base: dict[str, list[str]] = defaultdict(list)
        self.dir_tail2: dict[str, list[str]] = defaultdict(list)
        self.dir_by_base: dict[str, list[str]] = defaultdict(list)
        self.dir_alias: dict[str, list[str]] = defaultdict(list)
        self.registries: list[RegistryRef] = []
        self.total_entries = 0
        self.warnings: list[str] = []

    @property
    def modobjects(self) -> list[tuple[str, str, int]]:
        """兼容旧代码：返回 (pak, member, size) 的注册表候选。"""
        return [(r.pak_path, r.member, r.size) for r in self.registries]

    # -- 构建 ---------------------------------------------------------
    def load(self, progress: Optional[Callable[[float, str], None]] = None,
             cancelled: Optional[Callable[[], bool]] = None) -> None:
        files: list[tuple[str, str]] = []
        try:
            for fn in sorted(os.listdir(self.folder)):
                if fn.lower().endswith(".pak"):
                    p = os.path.join(self.folder, fn)
                    if os.path.isfile(p):
                        files.append(("base" if self.base_mode else "mod", p))
        except OSError as exc:
            raise DocumentError("无法读取目录：%s" % exc) from exc

        if self.base_folder:
            try:
                for fn in sorted(os.listdir(self.base_folder)):
                    if fn.lower().endswith(".pak"):
                        p = os.path.join(self.base_folder, fn)
                        if os.path.isfile(p) and all(
                                os.path.normcase(p) != os.path.normcase(x[1])
                                for x in files):
                            files.append(("base", p))
            except OSError as exc:
                self.warnings.append("无法读取基础平台目录 %s：%s"
                                     % (self.base_folder, exc))

        if not files:
            raise DocumentError("该目录下没有 .pak 文件")

        for i, (role, path) in enumerate(files):
            if cancelled and cancelled():
                raise DocumentError("已取消")
            st = os.stat(path)
            info = PakInfo(path, st.st_size, st.st_mtime, role=role)
            self.paks.append(info)
            if progress:
                progress(i / max(1, len(files)), "正在索引 %s" % info.name)
            try:
                with zipfile.ZipFile(path) as z:
                    infos = z.infolist()
                    info.readable = True
                    info.entries = len(infos)
                    top_dirs = {}
                    root_files = 0
                    entry_order = {}
                    entry_seq = 0

                    def note_entry(low_name):
                        nonlocal entry_seq
                        if low_name not in entry_order:
                            entry_order[low_name] = entry_seq
                            entry_seq += 1

                    for zi in infos:
                        raw = zi.filename.replace("\\", "/")
                        is_dir = raw.endswith("/")
                        low = raw.rstrip("/").lower()
                        if not low:
                            continue
                        parts = low.split("/")
                        # 目录和文件都记录“第一次出现”的位置；目录排序时
                        # 取的是其直接子项首次出现的先后，和压缩包窗口一致。
                        for j in range(1, len(parts)):
                            note_entry("/".join(parts[:j]))
                        note_entry(low)
                        raw_parts = raw.rstrip("/").split("/")
                        if not is_dir:
                            if len(raw_parts) > 1:
                                top_dirs[raw_parts[0]] = top_dirs.get(raw_parts[0], 0) + 1
                            else:
                                root_files += 1
                        self.names.add(low)
                        self.owner.setdefault(low, path)
                        for j in range(1, len(parts)):
                            d = "/".join(parts[:j])
                            if d not in self.dirs:
                                self.dirs.add(d)
                                self.dir_sample[d] = low
                                dparts = d.split("/")
                                self.dir_by_base[dparts[-1]].append(d)
                                for alias in _name_variants(dparts[-1]):
                                    if len(alias) >= 4:
                                        self.dir_alias[alias].append(d)
                                if len(dparts) >= 2:
                                    self.dir_tail2["/".join(dparts[-2:])].append(d)
                            self.dir_owner.setdefault(d, path)
                        if not is_dir:
                            # 当前打开 mod Data 时只收 mod 的 modobjects.xml；
                            # 直接打开 Run/data 时，基础平台注册表是根目录 objects.xml。
                            if role == "mod" and not self.base_mode and low.endswith("modobjects.xml"):
                                self.registries.append(RegistryRef(
                                    "mod", os.path.basename(path), self.folder,
                                    path, raw, zi.file_size))
                            elif role == "base" and self.base_mode and low == "objects.xml":
                                self.registries.append(RegistryRef(
                                    "base", "基础平台", self.folder,
                                    path, raw, zi.file_size))
                        # 近似检索索引（按去扩展名的词干，path 通常不带扩展名）
                        if not is_dir:
                            stem = parts[-1].rsplit(".", 1)[0]
                            if len(stem) >= 4:
                                self.by_base[stem].append(low)
                            if len(parts) >= 2:
                                self.tail2["/".join([parts[-2], stem])].append(low)
                    info.top_dirs = top_dirs
                    info.root_files = root_files
                    info.entry_order = entry_order
            except (zipfile.BadZipFile, OSError, NotImplementedError) as exc:
                info.readable = False
                info.error = str(exc)
                self.warnings.append("%s 无法作为 ZIP 读取：%s" % (info.name, exc))
            self.total_entries += info.entries
        if progress:
            progress(1.0, "索引完成")

    # -- 查询 ---------------------------------------------------------
    def check(self, path: str) -> tuple[str, str, str]:
        """返回 (state, 命中条目, 备注)。state: exact / approx / missing / empty"""
        raw = (path or "").strip()
        if not raw:
            return "empty", "", ""
        low = raw.replace("\\", "/").strip("/").lower()
        if not low:
            return "empty", "", ""
        if low in self.dirs:
            return "exact", low + "/", "目录"
        if low in self.names:
            return "exact", low, "文件"
        for suf in PATH_SUFFIXES:
            cand = low + suf
            if cand in self.names:
                return "exact", cand, "自动补全 %s" % suf
        parts = low.split("/")
        base = parts[-1].rsplit(".", 1)[0] if "." in parts[-1] else parts[-1]
        if len(parts) >= 2:
            tail = "/".join([parts[-2], base])
            cands = self.tail2.get(tail)
            if cands:
                best = sorted(cands, key=len)[0]
                return "approx", best, "路径不同，末两级相同"
        if len(base) >= 5 and not base.isdigit():
            cands = self.by_base.get(base)
            if cands:
                best = sorted(cands, key=len)[0]
                return "approx", best, "仅同名"
        # path 通常指向目录，再按目录名 / 末两级目录匹配
        if len(parts) >= 2:
            cands = self.dir_tail2.get("/".join(parts[-2:]))
            if cands:
                best = sorted(cands, key=len)[0]
                return "approx", best + "/", "目录不同，末两级相同"
        if len(base) >= 4 and not base.isdigit():
            cands = self.dir_by_base.get(base)
            if cands:
                best = sorted(cands, key=len)[0]
                return "approx", best + "/", "仅目录同名"
            for alias in _name_variants(base):
                cands = self.dir_alias.get(alias)
                if cands:
                    best = sorted(cands, key=len)[0]
                    return "approx", best + "/", "目录名近似（前缀差异）"
        return "missing", "", "当前数据源（mod + 基础平台）中没有找到"

    def find_pak(self, path: str) -> Optional[str]:
        raw = (path or "").strip()
        if not raw:
            return None
        low = raw.replace("\\", "/").strip("/").lower()
        if low in self.owner:
            return self.owner[low]
        for suf in PATH_SUFFIXES:
            if low + suf in self.owner:
                return self.owner[low + suf]
        tail = low.split("/")[-1]
        tail = tail.rsplit(".", 1)[0] if "." in tail else tail
        cands = self.by_base.get(tail)
        if cands:
            return self.owner.get(cands[0])
        parts = low.split("/")
        for i in range(len(parts) - 1, 0, -1):
            d = "/".join(parts[:i])
            if d in self.dir_owner:
                return self.dir_owner[d]
        if len(parts) >= 2:
            cands = self.dir_tail2.get("/".join(parts[-2:]))
            if cands:
                return self.dir_owner.get(cands[0])
        cands = self.dir_by_base.get(parts[-1])
        if cands:
            return self.dir_owner.get(cands[0])
        for alias in _name_variants(parts[-1]):
            cands = self.dir_alias.get(alias)
            if cands:
                return self.dir_owner.get(cands[0])
        return None

    def sample_dir(self, d: str) -> str:
        return self.dir_sample.get(d, "")

    def archive_rank(self, pak_path: str, entry: str) -> Optional[int]:
        """返回条目在指定 pak 的 ZIP 目录中第一次出现的位置。

        只接受 PakIndex.check() 已经命中的 detail；找不到时返回 None，
        让调用方退回 XML 原始顺序，避免把路径猜测成错误目录。
        """
        if not pak_path or not entry:
            return None
        target = os.path.normcase(os.path.abspath(pak_path))
        info = None
        for candidate in self.paks:
            if os.path.normcase(os.path.abspath(candidate.path)) == target:
                info = candidate
                break
        if info is None or not info.entry_order:
            return None
        low = (entry or "").replace("\\", "/").strip("/").lower()
        if not low:
            return None
        rank = info.entry_order.get(low)
        if rank is not None:
            return rank
        for suffix in PATH_SUFFIXES:
            rank = info.entry_order.get(low + suffix)
            if rank is not None:
                return rank
        return None

    def read_member(self, pak_path: str, member: str) -> bytes:
        with zipfile.ZipFile(pak_path) as z:
            try:
                return z.read(member)
            except KeyError:
                low = member.lower()
                for n in z.namelist():
                    if n.replace("\\", "/").lower() == low:
                        return z.read(n)
                raise

    def dirs_for_completion(self, limit: int = 4000) -> list[str]:
        return sorted(self.dirs)[:limit]


class Document:
    """一份 modobjects.xml 的内存文档（保留注释、支持撤销）。"""

    def __init__(self, text: str, label: str, pak_path: Optional[str] = None,
                 member: Optional[str] = None, encoding: str = "utf-8"):
        self.raw_text = text.replace("\r\n", "\n").replace("\r", "\n")
        self.label = label
        self.pak_path = pak_path
        self.member = member
        self.encoding = encoding
        self.prolog = ""
        self.epilog = ""
        self.clean_text, self.dash_count = strip_leading_dash(self.raw_text)
        self.root = None
        self.items: list[Item] = []
        self.dupe_names: Counter = Counter()
        self.undo_stack: list[tuple[str, str]] = []
        self.redo_stack: list[tuple[str, str]] = []
        # 与撤销栈平行的操作序号，用于和“纯视图排序”的历史统一排序。
        self.undo_seq: list[int] = []
        self.redo_seq: list[int] = []
        self.on_new_action: Optional[Callable] = None
        self.dirty = False
        self.clean_depth = 0
        self.max_undo = 80
        self.raw_error = ""
        self._parse()
        self._capture_framing()
        self._collect()
        # “按 pak 内原始顺序”的回退快照：记录没有命中 ZIP 条目时使用。
        # 保持到本次文档生命周期内；撤销会重建 Item 对象，原对象身份失效时
        # 按字段签名回退匹配。
        self._original_rank = {id(it): i for i, it in enumerate(self.items)}
        self._original_sig_ranks = {}
        for i, it in enumerate(self.items):
            sig = self._item_signature(it)
            self._original_sig_ranks.setdefault(sig, []).append(i)

    @staticmethod
    def _item_signature(item: Item):
        return (item.name, item.type, item.game_type, item.path, item.detail)

    def original_rank(self, item: Item, fallback: int = 0) -> int:
        """返回记录在 pak/XML 原始文件中的顺序；找不到时返回 fallback。"""
        rank = self._original_rank.get(id(item))
        if rank is not None:
            return rank
        sig = self._item_signature(item)
        positions = self._original_sig_ranks.get(sig)
        if positions:
            try:
                current = self.items.index(item)
            except ValueError:
                current = -1
            if current >= 0:
                occurrence = sum(1 for other in self.items[:current]
                                 if self._item_signature(other) == sig)
                if occurrence < len(positions):
                    return positions[occurrence]
        return fallback

    def _capture_framing(self):
        """保留根元素前后的注释 / 声明 / 空行，写回时不丢。"""
        text = self.clean_text
        tag = self.root.tag if self.root is not None else ""
        if not tag:
            return
        start = text.find("<" + tag)
        if start < 0:
            start = 0
        close = "</" + tag + ">"
        end = text.rfind(close)
        end = len(text) if end < 0 else end + len(close)
        self.prolog = text[:start]
        self.epilog = text[end:]

    # -- 解析 ---------------------------------------------------------
    def _parse(self):
        parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
        try:
            self.root = ET.fromstring(self.clean_text, parser=parser)
        except ET.ParseError as exc:
            line, col = getattr(exc, "position", (0, 0))
            lines = self.clean_text.splitlines()
            snippet = lines[line - 1].strip()[:160] if 0 < line <= len(lines) else ""
            raise DocumentError("XML 第 %d 行第 %d 列：%s\n%s" % (line, col, exc, snippet)) from exc

    def _collect(self):
        self.items = [Item(el) for el in self.root.iter("item")]
        self.dupe_names = Counter(it.name for it in self.items if it.name)

    def recheck(self, index: Optional[PakIndex], items: Optional[Iterable[Item]] = None):
        target = list(items) if items is not None else self.items
        if index is None:
            for it in target:
                it.state = "empty" if not it.path.strip() else "unknown"
                it.detail, it.hint = "", "未索引 pak"
            return
        for it in target:
            it.state, it.detail, it.hint = index.check(it.path)

    # -- 序列化 -------------------------------------------------------
    def serialize(self) -> str:
        indent_xml(self.root, space="\t")
        body = ET.tostring(self.root, encoding="unicode")
        body = re.sub(r"<([A-Za-z_][\w.:-]*)\s+/>", r"<\1/>", body)
        return body

    def to_bytes(self) -> bytes:
        body = self.serialize()
        text = self.prolog + body + self.epilog
        text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n")
        enc = self.encoding or "utf-8"
        return text.encode(enc, errors="xmlcharrefreplace")

    # -- 撤销 ---------------------------------------------------------
    def _push_undo(self, label: str):
        self.undo_stack.append((label, self.serialize()))
        self.undo_seq.append(time.monotonic_ns())
        if len(self.undo_stack) > self.max_undo:
            self.undo_stack.pop(0)
            self.undo_seq.pop(0)
            self.clean_depth = -1
        elif 0 <= self.clean_depth > len(self.undo_stack):
            self.clean_depth = -1
        self.redo_stack.clear()
        self.redo_seq.clear()
        if self.on_new_action is not None:
            try:
                self.on_new_action()
            except Exception:
                pass

    @property
    def undo_label(self) -> str:
        return self.undo_stack[-1][0] if self.undo_stack else ""

    @property
    def redo_label(self) -> str:
        return self.redo_stack[-1][0] if self.redo_stack else ""

    def _restore(self, body: str):
        self.clean_text = body
        parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
        self.root = ET.fromstring(body, parser=parser)
        self._collect()
        self.dirty = len(self.undo_stack) != self.clean_depth

    def undo(self) -> bool:
        if not self.undo_stack:
            return False
        label, body = self.undo_stack.pop()
        seq = self.undo_seq.pop() if self.undo_seq else 0
        self.redo_stack.append((label, self.serialize()))
        self.redo_seq.append(seq)
        self._restore(body)
        return True

    def redo(self) -> bool:
        if not self.redo_stack:
            return False
        label, body = self.redo_stack.pop()
        seq = self.redo_seq.pop() if self.redo_seq else 0
        self.undo_stack.append((label, self.serialize()))
        self.undo_seq.append(seq)
        self._restore(body)
        return True

    def clear_redo(self):
        self.redo_stack.clear()
        self.redo_seq.clear()

    # -- 编辑 ---------------------------------------------------------
    def index_of(self, item: Item) -> int:
        try:
            return self.items.index(item)
        except ValueError:
            return -1

    def set_field(self, item: Item, key: str, value: str, push: bool = True) -> bool:
        value = (value or "").strip()
        if getattr(item, key) == value:
            return False
        if push:
            self._push_undo("修改 %s" % FIELD_LABELS[key])
        self._write_field(item, key, value)
        self.dirty = True
        return True

    def _write_field(self, item: Item, key: str, value: str):
        child = item.el.find(key)
        if child is None:
            child = ET.SubElement(item.el, key)
            self._reorder_fields(item.el)
        child.text = value
        setattr(item, key, value)
        if key == "name":
            self.dupe_names = Counter(i.name for i in self.items if i.name)

    def _reorder_fields(self, el):
        order = {tag: i for i, tag in enumerate(FIELDS)}
        kids = list(el)
        kids.sort(key=lambda c: order.get(c.tag, 99))
        el[:] = kids

    def batch_set(self, items: list[Item], changes: dict[str, str], label: str) -> int:
        """changes: field -> value（value 已展开，或原样写入）。"""
        if not items or not changes:
            return 0
        self._push_undo(label)
        n = 0
        for it in items:
            changed = False
            for key, val in changes.items():
                if getattr(it, key) != val:
                    self._write_field(it, key, val)
                    changed = True
            n += 1 if changed else 0
        if n:
            self.dirty = True
        return n

    def add_item(self, after: Optional[Item] = None) -> Item:
        self._push_undo("新增记录")
        el = ET.Element("item")
        for tag in FIELDS:
            ET.SubElement(el, tag).text = ""
        parent = None
        if after is not None:
            parent = self._parent_of(after.el)
        if parent is None:
            parent = self.root.find(".//Objects") or self.root
        if after is not None and self._parent_of(after.el) is parent:
            pos = list(parent).index(after.el) + 1
            parent.insert(pos, el)
        else:
            parent.append(el)
        item = Item(el)
        if after is not None and after in self.items:
            self.items.insert(self.items.index(after) + 1, item)
        else:
            self.items.append(item)
        self.dupe_names = Counter(i.name for i in self.items if i.name)
        self.dirty = True
        return item

    def duplicate(self, items: list[Item]) -> list[Item]:
        import copy
        if not items:
            return []
        self._push_undo("复制 %d 条" % len(items))
        out = []
        for it in sorted(items, key=self.index_of):
            parent = self._parent_of(it.el)
            if parent is None:
                continue
            clone = copy.deepcopy(it.el)
            parent.insert(list(parent).index(it.el) + 1, clone)
            new = Item(clone)
            out.append(new)
        if out:
            self._collect()
            self.dirty = True
        return out

    def delete(self, items: list[Item]) -> int:
        if not items:
            return 0
        self._push_undo("删除 %d 条" % len(items))
        removed = 0
        for it in items:
            parent = self._parent_of(it.el)
            if parent is None:
                continue
            try:
                parent.remove(it.el)
                removed += 1
            except ValueError:
                pass
        if removed:
            self._collect()
            self.dirty = True
        return removed

    def _parent_of(self, el):
        for parent in self.root.iter():
            for child in parent:
                if child is el:
                    return parent
        return None

    def move_items(self, items: list[Item], target_row: int) -> bool:
        """把若干条移动到文档中的 target_row（按 item 列表的下标，插入前）。"""
        if not items:
            return False
        moving = [it for it in self.items if it in items]
        if not moving:
            return False
        rest = [it for it in self.items if it not in items]
        target_row = max(0, min(target_row, len(self.items)))
        # 计算去掉移动项后的插入点
        before = sum(1 for it in self.items[:target_row] if it not in items)
        if [self.items.index(it) for it in moving] == list(range(before, before + len(moving))):
            return False   # 位置没变
        self._push_undo("移动 %d 条" % len(moving))
        order = rest[:before] + moving + rest[before:]
        self._apply_order(order)
        self.dirty = True
        return True

    def _apply_order(self, order: list[Item]):
        # 只占用原来的 item 槽位，注释等其它节点位置不动
        parents = {}
        for it in self.items:
            parent = self._parent_of(it.el)
            if parent is not None:
                parents.setdefault(id(parent), (parent, []))[1].append(it.el)
        for parent, slots in parents.values():
            kids = list(parent)
            idxs = [i for i, k in enumerate(kids) if k in slots]
            new_els = [it.el for it in order if it.el in slots]
            # 该父节点下的顺序按全局顺序过滤
            new_els = [el for el in new_els]
            for pos, el in zip(idxs, new_els):
                kids[pos] = el
            parent[:] = kids
        self.items = order
        self.dupe_names = Counter(i.name for i in order if i.name)

    def reorder_like(self, order: list[Item], action: str = "按当前排序重写顺序") -> bool:
        if len(order) != len(self.items):
            return False
        if order == self.items:
            return False
        self._push_undo(action)
        self._apply_order(order)
        self.dirty = True
        return True

# =====================================================================
#  校验
# =====================================================================
@dataclass
class Issue:
    level: str          # error / warn / info
    title: str
    detail: str
    items: list[Item] = field(default_factory=list)


def collect_issues(doc: Document) -> list[Issue]:
    issues: list[Issue] = []
    items = doc.items
    if doc.dash_count:
        issues.append(Issue("info", "已清理行首 '-' 标记 %d 处" % doc.dash_count,
                            "导入时自动去掉，不影响保存结果。"))
    empties = [it for it in items if not it.name or not it.type or not it.game_type or not it.path]
    if empties:
        issues.append(Issue("warn", "空字段 %d 条" % len(empties),
                            "name / type / game_type / path 有缺失。", empties))
    dup = [(n, c) for n, c in doc.dupe_names.items() if c > 1]
    if dup:
        dup_items = [it for it in items if it.name in dict(dup)]
        sample = "、".join("%s×%d" % (n, c) for n, c in sorted(dup, key=lambda x: -x[1])[:4])
        issues.append(Issue("warn", "重复名称 %d 组" % len(dup), sample, dup_items))
    missing = [it for it in items if it.state == "missing"]
    if missing:
        issues.append(Issue("error", "路径未找到 %d 条" % len(missing),
                            "pak 里找不到对应资源，游戏加载时可能报错。", missing))
    approx = [it for it in items if it.state == "approx"]
    if approx:
        issues.append(Issue("warn", "路径近似 %d 条" % len(approx),
                            "仅末两级或同名匹配，建议确认是否需要修正。", approx))
    empty_path = [it for it in items if it.state == "empty"]
    if empty_path:
        issues.append(Issue("warn", "路径为空 %d 条" % len(empty_path), "path 字段为空。", empty_path))
    issues.append(Issue("info", "共 %d 条记录" % len(items), "校验完成。"))
    return issues


# =====================================================================
#  pak 写回
# =====================================================================
class PakWriteError(Exception):
    pass


def _copy_n(src, dst, n: int, chunk: int = 1 << 20):
    while n > 0:
        buf = src.read(min(chunk, n))
        if not buf:
            raise PakWriteError("压缩数据意外结束")
        dst.write(buf)
        n -= len(buf)


def _dos_datetime(dt):
    y, mo, d, h, mi, s = dt
    if y < 1980:
        y, mo, d, h, mi, s = 1980, 1, 1, 0, 0, 0
    return ((h << 11) | (mi << 5) | (s // 2), ((y - 1980) << 9) | (mo << 5) | d)


def rewrite_pak(src: str, dst: str, member: str, new_bytes: bytes,
                progress: Optional[Callable[[float, str], None]] = None,
                cancelled: Optional[Callable[[], bool]] = None) -> None:
    """把 pak 里的 member 替换成 new_bytes，其余条目按原始压缩数据拷贝。

    直接搬运压缩流，400MB 的 pak 通常 2~4 秒完成；遇到 ZIP64 / data descriptor
    等特殊情况自动退回 zipfile 重压缩路径。
    """
    target = member.replace("\\", "/").lower()
    with zipfile.ZipFile(src, "r") as zin:
        infos = zin.infolist()
        need_slow = (len(infos) > 65000
                     or any(i.file_size >= 0xFFFFFFFF or i.header_offset >= 0xFFFFFFFF for i in infos)
                     or any(i.flag_bits & 0x08 for i in infos))
        if need_slow:
            return _rewrite_pak_slow(zin, dst, target, new_bytes, progress, cancelled)

        comp = zlib.compressobj(6, zlib.DEFLATED, -15)
        payload = comp.compress(new_bytes) + comp.flush()
        crc = zlib.crc32(new_bytes) & 0xFFFFFFFF

        src_fp = zin.fp
        total = sum(i.compress_size + 30 + len(i.filename) for i in infos) + len(payload)
        done = 0
        replaced = False
        central = []
        cd_start = 0
        with open(dst, "wb") as out:
            for info in infos:
                if cancelled and cancelled():
                    raise PakWriteError("已取消")
                src_fp.seek(info.header_offset)
                lh = src_fp.read(30)
                if len(lh) != 30:
                    raise PakWriteError("pak 结构损坏：本地头不完整")
                (sig, ver, flags, method, mtime, mdate, c_crc,
                 c_size, u_size, n_len, x_len) = struct.unpack("<IHHHHHIIIHH", lh)
                if sig != 0x04034B50:
                    raise PakWriteError("pak 结构损坏：本地头签名错误")
                name_bytes = src_fp.read(n_len)
                src_fp.seek(x_len, 1)
                data_off = info.header_offset + 30 + n_len + x_len
                is_target = (not replaced and info.filename.replace("\\", "/").lower() == target)
                if is_target:
                    name_bytes = info.filename.encode("utf-8")
                    n_len = len(name_bytes)
                    flags_new = 0 if name_bytes.isascii() else 0x800
                    hdr = struct.pack("<IHHHHHIIIHH", 0x04034B50, 20, flags_new, 8,
                                      mtime, mdate, crc, len(payload), len(new_bytes), n_len, 0)
                    out.write(hdr)
                    out.write(name_bytes)
                    out.write(payload)
                    cent = struct.pack("<IHHHHHHIIIHHHHHII", 0x02014B50,
                                       (info.create_system << 8) | 20, 20, flags_new, 8,
                                       mtime, mdate, crc, len(payload), len(new_bytes),
                                       n_len, 0, 0, 0, info.internal_attr,
                                       info.external_attr, out.tell() - (30 + n_len + len(payload)))
                    central.append(cent + name_bytes)
                    done += 30 + n_len + len(payload)
                    replaced = True
                    continue

                out.write(lh)
                out.write(name_bytes)
                if x_len:
                    src_fp.seek(data_off - x_len)
                    out.write(src_fp.read(x_len))
                src_fp.seek(data_off)
                _copy_n(src_fp, out, info.compress_size)
                local_off = out.tell() - (30 + n_len + x_len + info.compress_size)
                cent = struct.pack("<IHHHHHHIIIHHHHHII", 0x02014B50,
                                   (info.create_system << 8) | 20, 20, flags, method,
                                   mtime, mdate, c_crc, c_size, u_size,
                                   n_len, x_len, 0, 0, info.internal_attr,
                                   info.external_attr, local_off)
                extra = b""
                if x_len:
                    src_fp.seek(data_off - x_len)
                    extra = src_fp.read(x_len)
                central.append(cent + name_bytes + extra)
                done += 30 + n_len + x_len + info.compress_size
                if progress and len(central) % 200 == 0:
                    progress(min(0.99, done / max(1, total)), "正在写回 %s" % os.path.basename(dst))

            cd_start = out.tell()
            for c in central:
                out.write(c)
            cd_size = out.tell() - cd_start
            count = len(central)
            if cd_start >= 0xFFFFFFFF or cd_size >= 0xFFFFFFFF or count >= 0xFFFF:
                raise PakWriteError("超出 ZIP 32 位限制")
            out.write(struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, count, count,
                                  cd_size, cd_start, 0))
        if not replaced:
            raise PakWriteError("pak 中没有找到 %s" % member)
        if progress:
            progress(1.0, "校验写入结果…")
        with zipfile.ZipFile(dst) as z:
            got = z.read(member)
            if got != new_bytes:
                raise PakWriteError("写回后校验失败（内容不一致）")


def rewrite_pak_entries(src: str, dst: str, transform: Callable[[str], Optional[str]],
                       progress: Optional[Callable[[float, str], None]] = None,
                       cancelled: Optional[Callable[[], bool]] = None) -> tuple[int, int]:
    """按 transform 批量改名/删除 pak 条目，不重压缩。

    transform(old_name) 返回新名称；返回 None 表示删除。直接搬运原压缩流，
    只重写本地头与中央目录，因此 1GB 级 pak 的“重命名文件夹”从重压缩的
    数十秒/数分钟降到顺序拷贝的几秒。遇到 ZIP64、data descriptor、加密
    条目时自动退回 zipfile 重压缩路径。
    返回 (removed, renamed)。
    """
    with zipfile.ZipFile(src, "r") as zin:
        infos = zin.infolist()
        need_slow = (len(infos) > 65000
                     or any(i.file_size >= 0xFFFFFFFF
                            or i.compress_size >= 0xFFFFFFFF
                            or i.header_offset >= 0xFFFFFFFF
                            or i.flag_bits & 0x08
                            or i.flag_bits & 0x01
                            for i in infos)
                     or sum(30 + len(i.filename) + i.compress_size for i in infos) >= 0xFFFFFFFF)
        if need_slow:
            return _rewrite_pak_entries_slow(zin, dst, transform, progress, cancelled)

        src_fp = zin.fp
        total = max(1, sum(30 + len(i.filename) + i.compress_size for i in infos))
        done = 0
        removed = renamed = 0
        central = []
        with open(dst, "wb") as out:
            for i, info in enumerate(infos):
                if cancelled and cancelled():
                    raise PakWriteError("已取消")
                old_name = info.filename.replace("\\", "/")
                new_name = transform(old_name)
                if new_name is None:
                    removed += 1
                    if i == 0 or (i + 1) % 200 == 0:
                        progress and progress(min(0.99, (i + 1) / total), "正在整理 %s" % old_name)
                    continue
                new_name = str(new_name).replace("\\", "/")
                if not new_name:
                    raise PakWriteError("重命名结果为空")
                if new_name != old_name:
                    renamed += 1

                src_fp.seek(info.header_offset)
                lh = src_fp.read(30)
                if len(lh) != 30:
                    raise PakWriteError("pak 结构损坏：本地头不完整")
                (sig, ver, flags, method, mtime, mdate, crc,
                 c_size, u_size, n_len, x_len) = struct.unpack("<IHHHHHIIIHH", lh)
                if sig != 0x04034B50:
                    raise PakWriteError("pak 结构损坏：本地头签名错误")
                src_fp.seek(info.header_offset + 30)
                src_fp.read(n_len)
                extra = src_fp.read(x_len)
                data_off = info.header_offset + 30 + n_len + x_len

                name_bytes = new_name.encode("utf-8")
                flags = (flags & ~0x800) | (0x0000 if name_bytes.isascii() else 0x800)
                local_off = out.tell()
                lh_out = struct.pack("<IHHHHHIIIHH", 0x04034B50, ver, flags, method,
                                     mtime, mdate, crc, c_size, u_size,
                                     len(name_bytes), len(extra))
                out.write(lh_out)
                out.write(name_bytes)
                if extra:
                    out.write(extra)
                src_fp.seek(data_off)
                _copy_n(src_fp, out, c_size)
                if progress and (i == 0 or (i + 1) % 200 == 0 or i + 1 == len(infos)):
                    done += 30 + len(name_bytes) + len(extra) + c_size
                    progress(min(0.99, done / total), "正在写入 %s" % new_name)

                create_ver = info.create_version or 20
                comment = info.comment or b""
                cent = struct.pack("<IHHHHHHIIIHHHHHII",
                                   0x02014B50,
                                   (info.create_system << 8) | create_ver,
                                   info.extract_version or 20, flags, method,
                                   mtime, mdate, crc, c_size, u_size,
                                   len(name_bytes), len(extra), len(comment), 0,
                                   info.internal_attr, info.external_attr, local_off)
                central.append(cent + name_bytes + extra + comment)

            cd_start = out.tell()
            for c in central:
                out.write(c)
            cd_size = out.tell() - cd_start
            count = len(central)
            if cd_start >= 0xFFFFFFFF or cd_size >= 0xFFFFFFFF or count >= 0xFFFF:
                raise PakWriteError("超出 ZIP 32 位限制")
            out.write(struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, count, count,
                                  cd_size, cd_start, len(zin.comment or b"")))
            if zin.comment:
                out.write(zin.comment)
    if progress:
        progress(1.0, "校验重命名结果…")
    with zipfile.ZipFile(dst) as z:
        if len(z.infolist()) != len(central):
            raise PakWriteError("重命名后条目数量不一致")
    return removed, renamed


def _rewrite_pak_entries_slow(zin, dst, transform, progress, cancelled):
    """ZIP64 / data descriptor / 加密条目的兼容路径，仍保留原压缩方式。"""
    infos = zin.infolist()
    removed = renamed = 0
    total = max(1, len(infos))
    with zipfile.ZipFile(dst, "w", allowZip64=True) as zout:
        zout.comment = zin.comment
        for i, info in enumerate(infos):
            if cancelled and cancelled():
                raise PakWriteError("已取消")
            old_name = info.filename.replace("\\", "/")
            new_name = transform(old_name)
            if new_name is None:
                removed += 1
                if progress:
                    progress((i + 1) / total, "正在整理 %s" % old_name)
                continue
            new_name = str(new_name).replace("\\", "/")
            zi = zipfile.ZipInfo(new_name, info.date_time)
            for attr in ("compress_type", "comment", "extra", "create_system",
                         "create_version", "extract_version", "flag_bits",
                         "internal_attr", "external_attr", "volume"):
                try:
                    setattr(zi, attr, getattr(info, attr))
                except Exception:
                    pass
            if new_name != old_name:
                renamed += 1
            if info.is_dir():
                zout.writestr(zi, b"")
            else:
                with zin.open(info) as s, zout.open(zi, "w") as d:
                    shutil.copyfileobj(s, d, 1 << 20)
            if progress:
                progress(min(0.99, (i + 1) / total), "正在重压缩（兼容模式）")
    return removed, renamed


def _rewrite_pak_slow(zin, dst, target, new_bytes, progress, cancelled):
    infos = zin.infolist()
    replaced = False
    with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as zout:
        for i, info in enumerate(infos):
            if cancelled and cancelled():
                raise PakWriteError("已取消")
            zi = zipfile.ZipInfo(info.filename, info.date_time)
            zi.external_attr = info.external_attr
            zi.internal_attr = info.internal_attr
            zi.create_system = info.create_system
            zi.compress_type = info.compress_type
            if info.filename.replace("\\", "/").lower() == target:
                zi.compress_type = zipfile.ZIP_DEFLATED
                zout.writestr(zi, new_bytes)
                replaced = True
            elif info.is_dir():
                zout.writestr(zi, b"")
            else:
                with zin.open(info) as s, zout.open(zi, "w") as d:
                    shutil.copyfileobj(s, d, 1 << 20)
            if progress:
                progress(min(0.99, (i + 1) / max(1, len(infos))), "正在重压缩（兼容模式）")
    if not replaced:
        raise PakWriteError("pak 中没有找到目标条目")


def _case_name_bytes(name: str):
    """返回 (ZIP 名称字节, 是否需要 UTF-8 标志)。"""
    try:
        return name.encode("ascii"), False
    except UnicodeEncodeError:
        return name.encode("utf-8"), True


def _case_entry_score(info: zipfile.ZipInfo, new_name: str):
    """同一不区分大小写路径冲突时，优先保留已经是规范路径、文件更大、更新的条目。"""
    return (1 if info.filename == new_name else 0, info.file_size, info.date_time)


def scan_pak_case_conflicts(pak_path: str) -> dict:
    """扫描 pak 中只差大小写的目录/文件，并生成合并计划。

    报告中的 ``rename`` 以 ``infolist()`` 下标为键，``skip`` 是要丢弃的重复条目下标。
    ``canonical`` 对每个目录统一选择：优先与父目录已选大小写一致，其次保留条目最多、
    字节数最大的变体。文件冲突则优先保留规范路径、文件更大/更新的条目。
    """
    with zipfile.ZipFile(pak_path, "r") as z:
        infos = z.infolist()

    dirs: dict[str, dict[str, dict]] = {}
    files: dict[str, dict[str, zipfile.ZipInfo]] = {}
    for info in infos:
        raw = (info.filename or "").replace("\\", "/")
        name = raw.strip("/")
        if not name:
            continue
        parts = [x for x in name.split("/") if x]
        is_dir = raw.endswith("/")
        upto = len(parts) if is_dir else len(parts) - 1
        for i in range(1, upto + 1):
            low = "/".join(parts[:i]).lower()
            exact = "/".join(parts[:i])
            st = dirs.setdefault(low, {}).setdefault(exact, {"count": 0, "bytes": 0})
            st["count"] += 1
            st["bytes"] += info.file_size
        if not is_dir:
            files.setdefault(name.lower(), {})[name] = info

    # 目录：父目录先处理，子目录才能跟随父目录的规范大小写。
    canonical: dict[str, str] = {}
    dir_groups: list[dict] = []
    for low in sorted(dirs, key=lambda k: (k.count("/"), len(k))):
        variants = dirs[low]
        if len(variants) == 1:
            canonical[low] = next(iter(variants))
            continue
        parent = low.rsplit("/", 1)[0] if "/" in low else ""
        parent_name = canonical.get(parent, "")
        pool = []
        if parent_name:
            for exact, st in variants.items():
                parent_exact = exact.rsplit("/", 1)[0] if "/" in exact else ""
                if parent_exact == parent_name:
                    pool.append((exact, st))
        if not pool:
            pool = list(variants.items())
        chosen = max(pool, key=lambda kv: (kv[1]["count"], kv[1]["bytes"],
                                           kv[0].lower() == kv[0]))
        canonical[low] = chosen[0]
        dir_groups.append({
            "key": low,
            "variants": [{"name": k, "count": v["count"], "bytes": v["bytes"]}
                         for k, v in sorted(variants.items(),
                                            key=lambda kv: (-kv[1]["count"], kv[0].lower()))],
            "canonical": chosen[0],
        })

    canonical_files: dict[str, str] = {}
    file_groups: list[dict] = []
    for low, variants in sorted(files.items()):
        if len(variants) == 1:
            canonical_files[low] = next(iter(variants))
            continue
        parent = low.rsplit("/", 1)[0] if "/" in low else ""
        parent_name = canonical.get(parent, "")
        pool = []
        if parent_name:
            for exact, info in variants.items():
                parent_exact = exact.rsplit("/", 1)[0] if "/" in exact else ""
                if parent_exact == parent_name:
                    pool.append((exact, info))
        if not pool:
            pool = list(variants.items())
        chosen = max(pool, key=lambda kv: (kv[1].file_size, kv[1].date_time))
        canonical_files[low] = chosen[0]
        file_groups.append({
            "key": low,
            "variants": [{"name": k, "size": v.file_size, "mtime": v.date_time}
                         for k, v in sorted(variants.items(),
                                            key=lambda kv: (-kv[1].file_size, kv[0].lower()))],
            "canonical": chosen[0],
        })

    rename: dict[int, str] = {}
    skip: set[int] = set()
    output: dict[str, int] = {}
    for idx, info in enumerate(infos):
        raw = (info.filename or "").replace("\\", "/")
        name = raw.strip("/")
        if not name:
            continue
        parts = [x for x in name.split("/") if x]
        is_dir = raw.endswith("/")
        dirparts = parts if is_dir else parts[:-1]
        newparts = []
        for i in range(1, len(dirparts) + 1):
            low = "/".join(dirparts[:i]).lower()
            chosen = canonical.get(low, dirparts[i - 1])
            newparts.append(chosen.rsplit("/", 1)[-1])
        if not is_dir:
            chosen = canonical_files.get(name.lower(), parts[-1])
            newparts.append(chosen.rsplit("/", 1)[-1])
        new_name = "/".join(newparts) + ("/" if is_dir else "")
        if new_name != info.filename:
            rename[idx] = new_name
        key = new_name.lower()
        if key in output:
            old_idx = output[key]
            if _case_entry_score(info, new_name) > _case_entry_score(infos[old_idx], new_name):
                skip.add(old_idx)
                output[key] = idx
            else:
                skip.add(idx)
        else:
            output[key] = idx

    skipped = [infos[i].filename for i in sorted(skip)]
    return {
        "pak": os.path.abspath(pak_path),
        "entries": len(infos),
        "dir_groups": dir_groups,
        "file_groups": file_groups,
        "canonical": canonical,
        "canonical_files": canonical_files,
        "rename": rename,
        "skip": skip,
        "renamed": len(rename),
        "skipped": skipped,
        "will_change": bool(rename or skip),
    }


def _rewrite_pak_case_merge_slow(zin, dst, report, progress, cancelled):
    infos = zin.infolist()
    rename = report["rename"]
    skip = report["skip"]
    with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as zout:
        for idx, info in enumerate(infos):
            if cancelled and cancelled():
                raise PakWriteError("已取消")
            if idx in skip:
                continue
            new_name = rename.get(idx, info.filename)
            zi = zipfile.ZipInfo(new_name, info.date_time)
            zi.external_attr = info.external_attr
            zi.internal_attr = info.internal_attr
            zi.create_system = info.create_system
            zi.compress_type = info.compress_type
            if info.is_dir():
                zout.writestr(zi, b"")
            else:
                with zin.open(info) as s, zout.open(zi, "w") as d:
                    shutil.copyfileobj(s, d, 1 << 20)
            if progress and idx % 100 == 0:
                progress(min(0.99, idx / max(1, len(infos))),
                         "正在规范化大小写（兼容模式）")


def rewrite_pak_case_merge(src: str, dst: str, report: dict,
                           progress: Optional[Callable[[float, str], None]] = None,
                           cancelled: Optional[Callable[[], bool]] = None) -> None:
    """按 ``scan_pak_case_conflicts`` 的合并计划生成新的 pak。"""
    if not report.get("will_change"):
        raise PakWriteError("没有需要合并的大小写冲突")
    with zipfile.ZipFile(src, "r") as zin:
        infos = zin.infolist()
        need_slow = (len(infos) > 65000
                     or any(i.file_size >= 0xFFFFFFFF or i.header_offset >= 0xFFFFFFFF for i in infos)
                     or any(i.flag_bits & 0x08 for i in infos))
        if need_slow:
            _rewrite_pak_case_merge_slow(zin, dst, report, progress, cancelled)
        else:
            _rewrite_pak_case_merge_fast(zin, dst, report, infos, progress, cancelled)

    expected = set()
    for idx, info in enumerate(infos):
        if idx in report["skip"]:
            continue
        expected.add(report["rename"].get(idx, info.filename).lower())
    with zipfile.ZipFile(dst, "r") as z:
        got = z.namelist()
    if len(got) != len(expected) or {n.lower() for n in got} != expected:
        raise PakWriteError("写回后条目校验失败")


def _rewrite_pak_case_merge_fast(zin, dst, report, infos, progress, cancelled):
    rename = report["rename"]
    skip = report["skip"]
    src_fp = zin.fp
    central = []
    total = len(infos)
    with open(dst, "wb") as out:
        for idx, info in enumerate(infos):
            if cancelled and cancelled():
                raise PakWriteError("已取消")
            if idx in skip:
                continue
            new_name = rename.get(idx, info.filename)
            src_fp.seek(info.header_offset)
            lh = src_fp.read(30)
            if len(lh) != 30:
                raise PakWriteError("pak 结构损坏：本地头不完整")
            (sig, ver, flags, method, mtime, mdate, crc, csize, usize,
             nlen, xlen) = struct.unpack("<IHHHHHIIIHH", lh)
            if sig != 0x04034B50:
                raise PakWriteError("pak 结构损坏：本地头签名错误")
            src_fp.read(nlen)
            src_fp.seek(xlen, 1)
            data_off = info.header_offset + 30 + nlen + xlen
            name_bytes, utf8 = _case_name_bytes(new_name)
            flags_new = (flags | 0x800) if utf8 else (flags & ~0x800)
            out.write(struct.pack("<IHHHHHIIIHH", 0x04034B50, ver, flags_new, method,
                                  mtime, mdate, crc, csize, usize, len(name_bytes), xlen))
            out.write(name_bytes)
            extra = b""
            if xlen:
                src_fp.seek(data_off - xlen)
                extra = src_fp.read(xlen)
                out.write(extra)
            src_fp.seek(data_off)
            _copy_n(src_fp, out, csize)
            local_off = out.tell() - (30 + len(name_bytes) + xlen + csize)
            cent = struct.pack("<IHHHHHHIIIHHHHHII", 0x02014B50,
                               (info.create_system << 8) | 20, 20, flags_new, method,
                               mtime, mdate, crc, csize, usize,
                               len(name_bytes), xlen, 0, 0, info.internal_attr,
                               info.external_attr, local_off)
            central.append(cent + name_bytes + extra)
            if progress and idx % 100 == 0:
                progress(min(0.99, idx / max(1, total)), "正在规范化大小写")
        cd_start = out.tell()
        for c in central:
            out.write(c)
        cd_size = out.tell() - cd_start
        count = len(central)
        if cd_start >= 0xFFFFFFFF or cd_size >= 0xFFFFFFFF or count >= 0xFFFF:
            raise PakWriteError("超出 ZIP 32 位限制")
        out.write(struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, count, count,
                              cd_size, cd_start, 0))


def find_archiver() -> Optional[str]:
    candidates = [
        r"C:\Program Files\7-Zip\7zFM.exe",
        r"C:\Program Files (x86)\7-Zip\7zFM.exe",
        r"C:\Program Files\WinRAR\WinRAR.exe",
        r"C:\Program Files (x86)\WinRAR\WinRAR.exe",
        r"C:\Program Files\Bandizip\Bandizip.exe",
        r"C:\Program Files (x86)\Bandizip\Bandizip.exe",
    ]
    for p in candidates:
        if os.path.isfile(p):
            return p
    return None


def human_size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return ("%.0f %s" % (n, unit)) if unit == "B" else ("%.1f %s" % (n, unit))
        n /= 1024.0
    return "%.1f GB" % n


# =====================================================================
#  界面层
# =====================================================================
import html
import re
import time

from PySide6.QtCore import (QAbstractTableModel, QEvent, QItemSelection,
                            QItemSelectionModel, QModelIndex, QMimeData, QPoint,
                            QRect, QRectF, QSize, Qt, QThread, QTimer, QUrl, Signal)
from PySide6.QtGui import (QAction, QColor, QCursor, QDrag, QDesktopServices, QFont, QFontMetrics, QIcon,
                           QKeySequence, QPainter, QPainterPath, QPalette, QPen,
                           QPixmap)
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox,
                               QColorDialog, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFrame,
                               QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QInputDialog, QLayout, QListWidget, QListWidgetItem,
                               QMainWindow, QMenu, QMessageBox, QProgressBar,
                               QProgressDialog, QPushButton, QRadioButton, QRubberBand,
                               QScrollArea, QSizePolicy, QSpinBox, QSplitter,
                               QStackedWidget, QStatusBar, QStyle,
                               QStyledItemDelegate, QStyleOptionViewItem,
                               QTableView, QTabBar, QTabWidget, QTextBrowser, QToolButton,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

_ICON_CACHE: dict[tuple, QIcon] = {}


def icon(name: str, color: str, size: int = 18) -> QIcon:
    size = px(size)
    key = (name, color, size)
    if key not in _ICON_CACHE:
        _ICON_CACHE[key] = make_icon(name, color, size)
    return _ICON_CACHE[key]


TYPE_ICONS = {"sprite": "image", "mesh": "cube", "unknown": "file"}


def type_icon_name(kind: str) -> str:
    return TYPE_ICONS.get(kind, "file")


# ---------------------------------------------------------------------
#  表格模型
# ---------------------------------------------------------------------
@dataclass
class FolderEntry:
    """主列表里的文件夹分组行（只显示叶子目录名）。"""
    pak: str
    path: str
    label: str
    count: int
    expanded: bool
    key: tuple[str, str]
    context: str = ""
    note: str = ""
    note_color: str = ""
    tint: str = ""

    @property
    def display_label(self) -> str:
        return "%s（%s）" % (self.label, self.note) if self.note else self.label


class ItemModel(QAbstractTableModel):
    COLS = [
        ("no", "#", 52),
        ("name", "名称", 300),
        ("type", "类型", 102),
        ("game_type", "游戏类型", 120),
        ("path", "路径", 480),
        ("state", "状态", 90),
        ("folder", "文件夹", 240),
    ]
    STATE_LABEL = {"exact": "存在", "approx": "近似", "missing": "未找到",
                   "empty": "空", "unknown": "未校验"}

    def __init__(self, theme: dict, parent=None):
        super().__init__(parent)
        self.theme = theme
        self.doc: Optional[Document] = None
        self.rows: list[Item] = []
        self.display_rows: list[object] = []
        self.group_folders = True
        self.folder_parent_levels = 0
        self.collapsed_folders: set[tuple[str, str]] = set()
        self.folder_rank: dict[tuple[str, str], int] = {}
        self._item_to_row: dict[int, int] = {}
        self._item_numbers: dict[int, int] = {}
        self.on_edit: Optional[Callable[[Item, str, str], bool]] = None
        self.color_for: Optional[Callable[[Item], Optional[QColor]]] = None
        self.folder_meta_for: Optional[Callable[[str, str], tuple[str, str, str]]] = None
        self.dupe_names: Counter = Counter()

    # -- Qt 接口 ------------------------------------------------------
    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.display_rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.COLS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation != Qt.Orientation.Horizontal:
            return None
        if role == Qt.ItemDataRole.DisplayRole:
            return self.COLS[section][1]
        return None

    def data(self, index: QModelIndex, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        entry = self.display_rows[index.row()]
        col = index.column()
        key = self.COLS[col][0]
        if isinstance(entry, FolderEntry):
            if role == Qt.ItemDataRole.DisplayRole:
                return entry.display_label if col == 0 else ""
            if role == Qt.ItemDataRole.UserRole:
                return entry
            if role == Qt.ItemDataRole.ToolTipRole:
                path = entry.pak + "\\" + entry.path.replace("/", "\\") if entry.pak else \
                    entry.path.replace("/", "\\")
                tip = "%s\n%d 条记录" % (path.strip("\\") or "（根目录）", entry.count)
                if entry.note:
                    tip += "\n自定义标签：%s" % entry.note
                return tip
            if role == Qt.ItemDataRole.TextAlignmentRole:
                return int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            return None
        item = entry
        if role == Qt.ItemDataRole.DisplayRole:
            if col == 0:
                return str(self._item_numbers.get(id(item), ""))
            if col == 5:
                return self.STATE_LABEL.get(item.state, item.state)
            if key == "folder":
                return item_folder_label(item)
            return getattr(item, key)
        if role == Qt.ItemDataRole.EditRole:
            return getattr(item, key) if 1 <= col <= 4 else None
        if role == Qt.ItemDataRole.UserRole:
            return item
        if role == Qt.ItemDataRole.ToolTipRole:
            if col == 5:
                return self._state_tooltip(item)
            if col == 4:
                return item.path or "（空）"
            if key == "folder":
                return item_folder_path(item).replace("/", "\\") or ROOT_DIR_LABEL
            if col == 1 and item.name in self.dupe_names and self.dupe_names[item.name] > 1:
                return "名称重复 %d 次" % self.dupe_names[item.name]
            if col in (2, 3):
                return getattr(item, key) or "（空）"
        if role == Qt.ItemDataRole.TextAlignmentRole:
            if col == 0:
                return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            return int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        if role == Qt.ItemDataRole.BackgroundRole and self.color_for is not None:
            return self.color_for(item)
        return None

    def _state_tooltip(self, item: Item) -> str:
        mark = self.STATE_LABEL.get(item.state, item.state)
        lines = ["%s：%s" % (mark, item.hint or "")]
        if item.detail:
            lines.append(item.detail)
        return "\n".join(x for x in lines if x.strip())

    def flags(self, index):
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        f = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
        if isinstance(self.display_rows[index.row()], Item) and 1 <= index.column() <= 4:
            f |= Qt.ItemFlag.ItemIsEditable
        return f

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole):
        if role != Qt.ItemDataRole.EditRole or not index.isValid():
            return False
        if not (1 <= index.column() <= 4):
            return False
        entry = self.display_rows[index.row()]
        if not isinstance(entry, Item):
            return False
        key = self.COLS[index.column()][0]
        if self.on_edit is None:
            return False
        return bool(self.on_edit(entry, key, str(value)))

    # -- 视图数据 -----------------------------------------------------
    def set_rows(self, doc: Optional[Document], rows: list[Item]):
        self.beginResetModel()
        self.doc = doc
        self.rows = list(rows)
        self.dupe_names = doc.dupe_names if doc else Counter()
        self._rebuild_display()
        self.endResetModel()

    def _rebuild_display(self):
        self.display_rows = []
        self._item_to_row = {}
        self._item_numbers = {}
        if not self.group_folders:
            for n, item in enumerate(self.rows, 1):
                self._item_to_row[id(item)] = len(self.display_rows)
                self._item_numbers[id(item)] = n
                self.display_rows.append(item)
            return

        groups: dict[tuple[str, str], dict] = {}
        for item in self.rows:
            folder = item_folder_path(item).replace("\\", "/").strip("/")
            pak = item.pak or ""
            key = (pak.casefold(), folder.casefold())
            group = groups.setdefault(key, {"pak": pak, "path": folder, "items": []})
            group["items"].append(item)
        ordered = sorted(groups.values(),
                         key=lambda g: (self.folder_rank.get(
                             (g["pak"].casefold(), g["path"].casefold()), 10 ** 9),
                             natural_sort_key(g["path"]), g["pak"].casefold()))
        label_counts = Counter()
        for group in ordered:
            path = group["path"]
            label = path.rsplit("/", 1)[-1] if path else ROOT_DIR_LABEL
            label_counts[label.casefold()] += 1
        number = 1
        for group in ordered:
            path = group["path"]
            label = path.rsplit("/", 1)[-1] if path else ROOT_DIR_LABEL
            duplicate = label_counts[label.casefold()] > 1
            levels = max(0, int(self.folder_parent_levels or 0))
            # 0 层时仍给同名叶子补一层父级，避免两个同名文件夹完全无法区分。
            context = folder_parent_context(path, group["pak"], levels or (1 if duplicate else 0))
            key = (group["pak"].casefold(), path.casefold())
            note, note_color, tint = ("", "", "")
            if self.folder_meta_for is not None:
                note, note_color, tint = self.folder_meta_for(group["pak"], path)
            entry = FolderEntry(group["pak"], path, label, len(group["items"]),
                                key not in self.collapsed_folders, key, context,
                                note=note, note_color=note_color, tint=tint)
            self.display_rows.append(entry)
            if not entry.expanded:
                continue
            for item in group["items"]:
                self._item_to_row[id(item)] = len(self.display_rows)
                self._item_numbers[id(item)] = number
                number += 1
                self.display_rows.append(item)

    def toggle_folder(self, row: int) -> bool:
        if not (0 <= row < len(self.display_rows)):
            return False
        entry = self.display_rows[row]
        if not isinstance(entry, FolderEntry):
            return False
        if entry.key in self.collapsed_folders:
            self.collapsed_folders.remove(entry.key)
        else:
            self.collapsed_folders.add(entry.key)
        self.beginResetModel()
        self._rebuild_display()
        self.endResetModel()
        return True

    def folder_entries(self) -> list[FolderEntry]:
        return [e for e in self.display_rows if isinstance(e, FolderEntry)]

    def refresh_folder_meta(self):
        """标签/颜色设置变化后，只刷新文件夹分组行的附加信息。"""
        if self.folder_meta_for is None:
            return
        changed = False
        for entry in self.folder_entries():
            note, note_color, tint = self.folder_meta_for(entry.pak, entry.path)
            if (entry.note, entry.note_color, entry.tint) != (note, note_color, tint):
                entry.note = note
                entry.note_color = note_color
                entry.tint = tint
                changed = True
        if changed and self.display_rows:
            self.dataChanged.emit(self.index(0, 0),
                                  self.index(len(self.display_rows) - 1,
                                             len(self.COLS) - 1))

    def set_folders_expanded(self, keys, expanded: bool) -> bool:
        keys = set(keys)
        if not keys:
            return False
        changed = False
        for key in keys:
            if expanded:
                if key in self.collapsed_folders:
                    self.collapsed_folders.discard(key)
                    changed = True
            elif key not in self.collapsed_folders:
                self.collapsed_folders.add(key)
                changed = True
        if not changed:
            return False
        self.beginResetModel()
        self._rebuild_display()
        self.endResetModel()
        return True

    def set_all_folders_expanded(self, expanded: bool) -> bool:
        keys = {e.key for e in self.folder_entries()}
        return self.set_folders_expanded(keys, expanded)

    def sort_folders(self, keys, mode: str) -> bool:
        """只重排选中的文件夹分组，其它分组位置不动。"""
        selected = set(keys)
        entries = self.folder_entries()
        chosen = [e for e in entries if e.key in selected]
        if len(chosen) < 2:
            return False
        if mode == "name_desc":
            chosen.sort(key=lambda e: (natural_sort_key(e.label),
                                       natural_sort_key(e.path)), reverse=True)
        elif mode == "count_desc":
            chosen.sort(key=lambda e: (-e.count, natural_sort_key(e.label),
                                       natural_sort_key(e.path)))
        elif mode == "count_asc":
            chosen.sort(key=lambda e: (e.count, natural_sort_key(e.label),
                                       natural_sort_key(e.path)))
        elif mode == "path":
            chosen.sort(key=lambda e: (natural_sort_key(e.path), e.pak.casefold()))
        else:
            chosen.sort(key=lambda e: (natural_sort_key(e.label),
                                       natural_sort_key(e.path)))
        positions = [i for i, e in enumerate(entries) if e.key in selected]
        for pos, entry in zip(positions, chosen):
            entries[pos] = entry
        self.folder_rank = {e.key: i for i, e in enumerate(entries)}
        self.beginResetModel()
        self._rebuild_display()
        self.endResetModel()
        return True

    def select_keys(self, keys) -> list[int]:
        keys = set(keys)
        return [r for r, e in enumerate(self.display_rows)
                if isinstance(e, FolderEntry) and e.key in keys]

    def folder_at(self, row: int) -> Optional[FolderEntry]:
        if 0 <= row < len(self.display_rows):
            entry = self.display_rows[row]
            return entry if isinstance(entry, FolderEntry) else None
        return None

    def folder_key_at_row(self, row: int) -> Optional[tuple[str, str]]:
        if not (0 <= row < len(self.display_rows)):
            return None
        entry = self.display_rows[row]
        if isinstance(entry, FolderEntry):
            return entry.key
        if isinstance(entry, Item):
            return item_folder_key(entry)
        return None

    def can_move_rows_to(self, rows: list[int], target: int) -> bool:
        """文件夹树视图下，只允许在同一个文件夹分组内拖动记录。"""
        if not self.group_folders:
            return True
        moving = [self.display_rows[r] for r in rows
                  if 0 <= r < len(self.display_rows)
                  and isinstance(self.display_rows[r], Item)]
        if not moving:
            return False
        keys = {item_folder_key(it) for it in moving}
        if len(keys) != 1:
            return False
        moving_key = next(iter(keys))
        target = max(0, int(target))
        if target < len(self.display_rows):
            entry = self.display_rows[target]
            if isinstance(entry, FolderEntry):
                # 落在文件夹标题之前，实际插入位置在上一个分组的末尾。
                # 不能把标题本身的 key 当成本组，否则拖到自己文件夹标题上
                # 会被误判为“组内”，蓝线出现在分组边界、甚至跨组。
                if target <= 0:
                    return False
                prev = self.display_rows[target - 1]
                if not isinstance(prev, Item):
                    return False
                return item_folder_key(prev) == moving_key
            return item_folder_key(entry) == moving_key
        if not self.display_rows:
            return False
        last_key = self.folder_key_at_row(len(self.display_rows) - 1)
        return last_key == moving_key

    def item_rows(self) -> list[int]:
        return [r for r, entry in enumerate(self.display_rows) if isinstance(entry, Item)]

    def refresh_row(self, item: Item):
        row = self._item_to_row.get(id(item))
        if row is None:
            return
        self.dataChanged.emit(self.index(row, 0), self.index(row, len(self.COLS) - 1))

    def refresh_all(self):
        if not self.display_rows:
            return
        self.dataChanged.emit(self.index(0, 0),
                              self.index(len(self.display_rows) - 1, len(self.COLS) - 1))

    def item_at(self, row: int) -> Optional[Item]:
        if 0 <= row < len(self.display_rows):
            entry = self.display_rows[row]
            return entry if isinstance(entry, Item) else None
        return None

    def row_of(self, item: Item) -> int:
        return self._item_to_row.get(id(item), -1)


# ---------------------------------------------------------------------
#  委托（Explorer 式整行选中、纯文本列、名称图标）
# ---------------------------------------------------------------------
class ItemDelegate(QStyledItemDelegate):
    STATE_STYLE = {
        "exact": ("存在", "ok"),
        "approx": ("近似", "warn"),
        "missing": ("未找到", "danger"),
        "empty": ("空", "muted"),
        "unknown": ("未校验", "muted"),
    }

    def __init__(self, theme: dict, view, parent=None):
        super().__init__(parent)
        self.theme = theme
        self.view = view
        self.f_ui = QFont("Microsoft YaHei UI")
        self.f_ui.setPixelSize(px(13))
        self.f_name = QFont(self.f_ui)
        self.f_small = QFont(self.f_ui)
        self.f_small.setPixelSize(px(12))
        self.f_mono = QFont("Cascadia Mono")
        self.f_mono.setPixelSize(px(12))
        self.f_mono.setStyleHint(QFont.StyleHint.Monospace)

    def sizeHint(self, option, index):
        return QSize(80, px(32))

    def paint(self, painter: QPainter, opt: QStyleOptionViewItem, index: QModelIndex):
        entry = index.data(Qt.ItemDataRole.UserRole)
        if entry is None:
            return
        if isinstance(entry, FolderEntry):
            self._paint_folder(painter, opt, index, entry)
            return
        item: Item = entry
        t = self.theme
        r = opt.rect
        row, col = index.row(), index.column()
        last = self.view.model().columnCount() - 1
        selected = bool(opt.state & QStyle.StateFlag.State_Selected)
        hovered = (row == self.view.hover_row)
        if selected:
            bg = QColor(t["sel"] if self.view.hasFocus() else t["sel_idle"])
        elif hovered:
            bg = QColor(t["hover"])
        else:
            bg = QColor(t["surface"])
            custom = index.data(Qt.ItemDataRole.BackgroundRole)
            if custom is not None:
                tinted = QColor(custom)
                if tinted.isValid():
                    bg = tinted
        painter.fillRect(r, bg)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pad = px(10)
        if col == 0:
            painter.setFont(self.f_small)
            painter.setPen(QColor(t["muted"]))
            text_rect = r.adjusted(0, 0, -pad, 0)
            if self.view.reorder_enabled:
                self._paint_order_arrows(painter, r)
                text_rect = text_rect.adjusted(px(22), 0, 0, 0)
            painter.drawText(text_rect,
                             int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                             str(index.data(Qt.ItemDataRole.DisplayRole) or ""))
        elif col == 1:
            icon_name = type_icon_name(item.type)
            color = TYPE_COLORS.get(item.type, t["muted"])
            icon_size = px(16)
            gap = px(8)
            pm = icon(icon_name, color, 16).pixmap(icon_size, icon_size)
            painter.drawPixmap(r.left() + pad, r.center().y() - icon_size // 2, pm)
            dupe = item.name and self.view.model().dupe_names.get(item.name, 0) > 1
            painter.setFont(self.f_name)
            painter.setPen(QColor(t["warn"] if dupe else t["text"]))
            fm = QFontMetrics(self.f_name)
            text_left = pad + icon_size + gap
            text = fm.elidedText(item.name or "—", Qt.TextElideMode.ElideRight,
                                 max(0, r.width() - pad * 2 - icon_size - gap))
            painter.drawText(r.adjusted(text_left, 0, -pad, 0),
                             int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), text)
            if dupe:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(t["warn"]))
                painter.drawEllipse(QRectF(r.right() - pad - px(4), r.center().y() - px(2),
                                           px(4), px(4)))
        elif col in (2, 3):
            value = item.type if col == 2 else item.game_type
            self._text(painter, r, value or "—", self.f_ui,
                       QColor(t["text"] if value else t["muted"]))
        elif col == 4:
            self._text(painter, r, item.path or "—", self.f_mono, QColor(t["muted"]))
        elif col == 5:
            label, token = self.STATE_STYLE.get(item.state, ("?", "muted"))
            color = QColor(t[token])
            cy = r.center().y()
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            painter.drawEllipse(QRectF(r.left() + pad, cy - px(3), px(6), px(6)))
            painter.setFont(self.f_small)
            painter.setPen(color)
            painter.drawText(r.adjusted(pad + px(14), 0, -pad, 0),
                             int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                             label)
        elif col == 6:
            icon_size = px(16)
            gap = px(7)
            pm = icon("folder", t["muted"], 16).pixmap(icon_size, icon_size)
            painter.drawPixmap(r.left() + pad, r.center().y() - icon_size // 2, pm)
            text = item_folder_label(item)
            painter.setFont(self.f_ui)
            painter.setPen(QColor(t["text"] if item_folder_path(item) else t["muted"]))
            fm = QFontMetrics(self.f_ui)
            available = max(0, r.width() - pad * 2 - icon_size - gap)
            text = fm.elidedText(text, Qt.TextElideMode.ElideLeft, available)
            painter.drawText(r.adjusted(pad + icon_size + gap, 0, -pad, 0),
                             int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), text)
        painter.restore()

    def _paint_folder(self, painter: QPainter, opt: QStyleOptionViewItem,
                      index: QModelIndex, entry: FolderEntry):
        """文件夹分组行：可折叠三角 + 文件夹图标 + 叶子目录名。"""
        t = self.theme
        r = opt.rect
        selected = bool(opt.state & QStyle.StateFlag.State_Selected)
        hovered = (index.row() == self.view.hover_row)
        if selected:
            bg = QColor(t["sel"] if self.view.hasFocus() else t["sel_idle"])
        elif hovered:
            bg = QColor(t["hover"])
        else:
            bg = QColor(t["surface2"])
            tinted = self._blend_folder_tint(entry.tint)
            if tinted is not None:
                bg = tinted
        painter.fillRect(r, bg)
        if selected:
            painter.fillRect(QRect(r.left(), r.top(), px(3), r.height()), QColor(t["accent"]))
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pad = px(10)
        arrow_x = r.left() + pad
        cy = r.center().y()
        path = QPainterPath()
        if entry.expanded:
            path.moveTo(arrow_x, cy - px(3))
            path.lineTo(arrow_x + px(8), cy - px(3))
            path.lineTo(arrow_x + px(4), cy + px(3))
        else:
            path.moveTo(arrow_x + px(1), cy - px(4))
            path.lineTo(arrow_x + px(7), cy)
            path.lineTo(arrow_x + px(1), cy + px(4))
        path.closeSubpath()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(t["muted"]))
        painter.drawPath(path)
        icon_size = px(16)
        icon_x = arrow_x + px(16)
        pm = icon("folder-open" if entry.expanded else "folder", t["accent"], 16).pixmap(
            icon_size, icon_size)
        painter.drawPixmap(icon_x, cy - icon_size // 2, pm)
        painter.setFont(self.f_name)
        painter.setPen(QColor(t["text"]))
        text_left = icon_x + icon_size + px(8)
        fm = QFontMetrics(self.f_name)
        fm_small = QFontMetrics(self.f_small)
        ctx_text = ("· " + entry.context) if entry.context else ""
        ctx_w = fm_small.horizontalAdvance(ctx_text) + px(8) if ctx_text else 0
        label_max = max(0, r.width() - text_left - pad - ctx_w)
        note_text = ("（%s）" % entry.note) if entry.note else ""
        note_w = fm_small.horizontalAdvance(note_text) if note_text else 0
        label_avail = max(0, label_max - note_w)
        text = fm.elidedText(entry.label, Qt.TextElideMode.ElideRight, label_avail)
        painter.drawText(r.adjusted(text_left, 0, -pad, 0),
                         int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), text)
        text_w = fm.horizontalAdvance(text)
        if note_text:
            note_avail = max(0, label_max - text_w)
            note_text = fm_small.elidedText(note_text, Qt.TextElideMode.ElideRight, note_avail)
            painter.setFont(self.f_small)
            note_color = QColor(entry.note_color) if entry.note_color else QColor(t["muted"])
            if not note_color.isValid():
                note_color = QColor(t["muted"])
            painter.setPen(note_color)
            painter.drawText(r.adjusted(text_left + text_w, 0, -pad, 0),
                             int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                             note_text)
            note_w = fm_small.horizontalAdvance(note_text)
        if ctx_text:
            ctx_x = text_left + text_w + note_w + px(8)
            painter.setFont(self.f_small)
            painter.setPen(QColor(t["muted"]))
            painter.drawText(r.adjusted(ctx_x, 0, -pad, 0),
                             int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), ctx_text)
        painter.restore()

    def _blend_folder_tint(self, color: str) -> Optional[QColor]:
        """把文件夹标记色混成适合分组行表面的浅底色。"""
        base = QColor(color)
        if not base.isValid():
            return None
        surface = QColor(self.theme.get("surface2", self.theme.get("surface", "#FFFFFF")))
        alpha = 0.42
        return QColor(
            int(round(surface.red() * (1 - alpha) + base.red() * alpha)),
            int(round(surface.green() * (1 - alpha) + base.green() * alpha)),
            int(round(surface.blue() * (1 - alpha) + base.blue() * alpha)),
        )

    def _text(self, painter, r: QRect, text: str, font: QFont, color: QColor):
        painter.setFont(font)
        painter.setPen(color)
        fm = QFontMetrics(font)
        pad = px(10)
        elided = fm.elidedText(text, Qt.TextElideMode.ElideRight, max(0, r.width() - pad * 2))
        painter.drawText(r.adjusted(pad, 0, -pad, 0),
                         int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), elided)

    def _paint_order_arrows(self, painter: QPainter, r: QRect):
        """文档顺序模式：在序号前画上下移动箭头。"""
        color = QColor(self.theme["accent"])
        painter.save()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        cx = r.left() + px(11)
        cy = r.center().y()
        w = px(4)
        h = px(3)
        up = QPainterPath()
        up.moveTo(cx - w, cy - px(2))
        up.lineTo(cx + w, cy - px(2))
        up.lineTo(cx, cy - px(2) - h)
        up.closeSubpath()
        down = QPainterPath()
        down.moveTo(cx - w, cy + px(2))
        down.lineTo(cx + w, cy + px(2))
        down.lineTo(cx, cy + px(2) + h)
        down.closeSubpath()
        painter.drawPath(up)
        painter.drawPath(down)
        painter.restore()

    # -- 编辑器 -------------------------------------------------------
    def createEditor(self, parent, option, index):
        col = index.column()
        if col in (2, 3):
            cb = QComboBox(parent)
            cb.setEditable(True)
            cb.setFrame(False)
            values = self.view.type_values if col == 2 else self.view.gt_values
            cb.addItems([v for v in values if v])
            cb.setMaxVisibleItems(14)
            return cb
        ed = QLineEdit(parent)
        ed.setFrame(False)
        if col == 4 and self.view.path_completer is not None:
            ed.setCompleter(self.view.path_completer)
        return ed

    def setEditorData(self, editor, index):
        value = index.data(Qt.ItemDataRole.EditRole) or ""
        if isinstance(editor, QComboBox):
            editor.setCurrentText(value)
            editor.lineEdit().selectAll()
        else:
            editor.setText(value)
            editor.selectAll()

    def setModelData(self, editor, model, index):
        value = editor.currentText() if isinstance(editor, QComboBox) else editor.text()
        model.setData(index, value.strip(), Qt.ItemDataRole.EditRole)


# ---------------------------------------------------------------------
#  表头（Explorer 风格：白底、灰字、竖分隔、文字后排序箭头）
# ---------------------------------------------------------------------
class TableHeader(QHeaderView):
    def __init__(self, theme: dict, parent=None):
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.theme = theme
        self.sort_col = -1
        self.sort_desc = False
        self.setSectionsClickable(True)
        self.setHighlightSections(False)
        self.setFixedHeight(px(34))
        self.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.setSortIndicatorShown(False)
        self.setMinimumSectionSize(44)

    def paintSection(self, painter: QPainter, rect: QRect, logicalIndex: int):
        t = self.theme
        painter.save()
        painter.fillRect(rect, QColor(t["header"]))
        painter.setPen(QColor(t["border"]))
        painter.drawLine(rect.bottomLeft(), rect.bottomRight())
        painter.setPen(QColor(t["border"]))
        painter.drawLine(rect.right(), rect.top() + px(8), rect.right(), rect.bottom() - px(8))
        text = ""
        if self.model() is not None:
            text = self.model().headerData(logicalIndex, Qt.Orientation.Horizontal,
                                           Qt.ItemDataRole.DisplayRole) or ""
        font = QFont("Microsoft YaHei UI")
        font.setPixelSize(px(12))
        painter.setFont(font)
        active = logicalIndex == self.sort_col
        painter.setPen(QColor(t["accent"] if active else t["header_text"]))
        pad = px(10)
        painter.drawText(rect.adjusted(pad, 0, -pad, 0),
                         int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), text)
        if active:
            fm = QFontMetrics(font)
            cx = rect.left() + pad + fm.horizontalAdvance(text) + px(7)
            cy = rect.center().y()
            path = QPainterPath()
            if self.sort_desc:
                path.moveTo(cx - px(4), cy - px(2))
                path.lineTo(cx + px(4), cy - px(2))
                path.lineTo(cx, cy + px(3))
            else:
                path.moveTo(cx - px(4), cy + px(2))
                path.lineTo(cx + px(4), cy + px(2))
                path.lineTo(cx, cy - px(3))
            path.closeSubpath()
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(t["accent"]))
            painter.drawPath(path)
        painter.restore()


# ---------------------------------------------------------------------
#  表格
# ---------------------------------------------------------------------
MIME_ROWS = "application/x-modobjects-rows"


class ItemTable(QTableView):
    rowsDropped = Signal(list, int)
    rowMoveRequested = Signal(int, int)
    folderToggleRequested = Signal(int)
    contextRequested = Signal(QPoint)
    deletePressed = Signal()
    insertPressed = Signal()
    renamePressed = Signal()

    def __init__(self, theme: dict, parent=None):
        super().__init__(parent)
        self.theme = theme
        self.hover_row = -1
        self.reorder_enabled = False
        self.type_values: list[str] = []
        self.gt_values: list[str] = []
        self.path_completer = None
        self._rb_origin: Optional[QPoint] = None
        self._rb: Optional[QRubberBand] = None
        self._rb_pending = False
        self._rb_press = QPoint()
        self._mouse_down = False
        self._press_pos: Optional[QPoint] = None
        self._press_row = -1
        self._press_candidate_rows: list[int] = []
        self._manual_drag = False
        self._drag_rows: list[int] = []
        self._drag_from_col = -1
        self._drop_row = -1

        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked
                             | QAbstractItemView.EditTrigger.EditKeyPressed)
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.setMouseTracking(True)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.setDropIndicatorShown(False)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setCornerButtonEnabled(False)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAlternatingRowColors(False)
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(px(32))
        self.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.horizontalHeader().setStretchLastSection(False)
        self.horizontalHeader().setMinimumSectionSize(44)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self.contextRequested)

    # -- 悬停 / 框选 ---------------------------------------------------
    def _hide_rubber(self):
        if self._rb is not None:
            self._rb.hide()
            self._rb.deleteLater()
            self._rb = None
        self._rb_origin = None
        self._rb_pending = False

    def mouseMoveEvent(self, event):
        pos = event.position().toPoint()
        idx = self.indexAt(pos)
        row = idx.row() if idx.isValid() else -1
        if row != self.hover_row:
            self.hover_row = row
            self.viewport().update()
        if self._manual_drag:
            drop = self._drop_row_at(pos)
            allowed = self._drop_allowed(self._drag_rows, drop, pos)
            if not allowed:
                drop = -1
            if drop != self._drop_row:
                self._drop_row = drop
                self.viewport().update()
            self.viewport().setCursor(
                Qt.CursorShape.ClosedHandCursor if allowed
                else Qt.CursorShape.ForbiddenCursor)
            return
        if self._rb is not None and self._rb_origin is not None:
            rect = QRect(self._rb_origin, pos).normalized()
            self._rb.setGeometry(rect)
            self._select_in_rect(rect)
            return
        if (self._rb_pending and self._mouse_down
                and (pos - self._rb_press).manhattanLength() >= QApplication.startDragDistance()):            # 从任意一行开始拖动，也能像资源管理器一样拉出选框
            self._rb_pending = False
            self._rb_origin = self._rb_press
            if self._rb is None:
                self._rb = QRubberBand(QRubberBand.Shape.Rectangle, self.viewport())
                self._rb.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            self._rb.setGeometry(QRect(self._rb_press, QSize(1, 1)))
            self._rb.show()
            self._select_in_rect(QRect(self._rb_press, pos).normalized())
            return
        # 文档顺序下由表格自己处理排序拖动，不再交给
        # QAbstractItemView/QDrag；否则 Qt 会按拖动路径把中间行一起选中。
        if self.reorder_enabled and self._mouse_down and self._press_pos is not None:
            if (pos - self._press_pos).manhattanLength() >= QApplication.startDragDistance():
                rows = sorted(idx.row() for idx in self.selectionModel().selectedRows())
                if (len(self._press_candidate_rows) > 1
                        and self._press_row in self._press_candidate_rows):
                    rows = list(self._press_candidate_rows)
                if self._press_row >= 0 and self._press_row not in rows:
                    rows.append(self._press_row)
                self._drag_rows = sorted(set(rows))
                self._manual_drag = True
                self._press_pos = None
                self._drop_row = self._drop_row_at(pos)
                self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
                self.viewport().update()
            return
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        if self.hover_row != -1:
            self.hover_row = -1
            self.viewport().update()
        if not (QApplication.mouseButtons() & Qt.MouseButton.LeftButton):
            self._mouse_down = False
            self._rb_pending = False
            self._press_pos = None
            if self._manual_drag:
                self._manual_drag = False
                self._drag_rows = []
                self._drop_row = -1
                self.viewport().unsetCursor()
                self.viewport().update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._mouse_down = True
            pos = event.position().toPoint()
            idx = self.indexAt(pos)
            self._hide_rubber()
            self._press_pos = None
            self._press_row = -1
            self._press_candidate_rows = []
            self._manual_drag = False
            self._drag_rows = []
            self._drag_from_col = idx.column()
            if not idx.isValid():
                self._drag_from_col = -1
                self._rb_origin = pos
                self._rb = QRubberBand(QRubberBand.Shape.Rectangle, self.viewport())
                self._rb.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
                self._rb.setGeometry(QRect(pos, QSize(1, 1)))
                self._rb.show()
                self.selectionModel().clearSelection()
                return
            pre_rows = sorted(i.row() for i in self.selectionModel().selectedRows())
            self._press_row = idx.row()
            self._press_candidate_rows = (
                list(pre_rows) if len(pre_rows) > 1 and idx.row() in pre_rows
                else [idx.row()])
            folder = getattr(self.model(), "folder_at", lambda _r: None)(idx.row())
            if folder is not None:
                # 点左侧折叠三角切换；点其他位置仍可选中分组行。
                if pos.x() <= px(42):
                    sm = self.selectionModel()
                    if sm.isSelected(idx):
                        # 多选文件夹时保留整组选择，折叠/展开可以批量执行。
                        sm.setCurrentIndex(idx, QItemSelectionModel.SelectionFlag.NoUpdate)
                    else:
                        sm.setCurrentIndex(
                            idx, QItemSelectionModel.SelectionFlag.ClearAndSelect
                            | QItemSelectionModel.SelectionFlag.Rows)
                    self._mouse_down = False
                    self.folderToggleRequested.emit(idx.row())
                    return
                self._press_pos = None
                super().mousePressEvent(event)
                return
            if self.reorder_enabled and idx.column() == 0:
                direction = self._order_arrow_at(idx, pos)
                if direction:
                    self.selectionModel().setCurrentIndex(
                        idx, QItemSelectionModel.SelectionFlag.ClearAndSelect
                        | QItemSelectionModel.SelectionFlag.Rows)
                    self._mouse_down = False
                    self.rowMoveRequested.emit(idx.row(), direction)
                    return
            # 文档顺序：普通拖动 = 排序；Ctrl+拖动或空白处拖动 = 框选
            if (not self.reorder_enabled
                    or (event.modifiers() & Qt.KeyboardModifier.ControlModifier)):
                self._rb_pending = True
                self._rb_press = pos
            else:
                # 延迟到真正移动超过阈值时再启动 QDrag，避免吞掉单击/双击。
                self._press_pos = pos
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        idx = self.indexAt(event.position().toPoint())
        if idx.isValid():
            folder = getattr(self.model(), "folder_at", lambda _r: None)(idx.row())
            if folder is not None:
                self.folderToggleRequested.emit(idx.row())
                event.accept()
                return
        super().mouseDoubleClickEvent(event)

    def mouseReleaseEvent(self, event):
        if self._manual_drag:
            rows = list(self._drag_rows)
            target = self._drop_row_at(event.position().toPoint())
            self._manual_drag = False
            self._drag_rows = []
            self._drop_row = -1
            self._mouse_down = False
            self._press_pos = None
            self._press_row = -1
            self._press_candidate_rows = []
            self.viewport().unsetCursor()
            self.viewport().update()
            if rows:
                self.rowsDropped.emit(rows, target)
            return
        self._mouse_down = False
        self._press_pos = None
        self._press_row = -1
        self._press_candidate_rows = []
        was_drag = self._rb is not None
        self._hide_rubber()
        if was_drag:
            return
        super().mouseReleaseEvent(event)

    def _select_in_rect(self, rect: QRect):
        model = self.model()
        if model is None or model.rowCount() == 0:
            return
        top = self.rowAt(max(0, rect.top()))
        bottom = self.rowAt(min(self.viewport().height() - 1, rect.bottom()))
        if top < 0:
            top = 0
        if bottom < 0:
            bottom = model.rowCount() - 1
        sel = QItemSelection()
        sel.select(model.index(top, 0), model.index(bottom, model.columnCount() - 1))
        self.selectionModel().select(sel, QItemSelectionModel.SelectionFlag.ClearAndSelect
                                     | QItemSelectionModel.SelectionFlag.Rows)

    # -- 拖拽排序 -----------------------------------------------------
    def startDrag(self, supported_actions):
        if not self.reorder_enabled:
            return
        rows = sorted(idx.row() for idx in self.selectionModel().selectedRows())
        if not rows:
            return
        mime = QMimeData()
        mime.setData(MIME_ROWS, json.dumps(rows).encode("utf-8"))
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.exec(Qt.DropAction.MoveAction)

    def dragEnterEvent(self, event):
        if self.reorder_enabled and event.mimeData().hasFormat(MIME_ROWS):
            event.setDropAction(Qt.DropAction.MoveAction)
            event.accept()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if not self.reorder_enabled or not event.mimeData().hasFormat(MIME_ROWS):
            event.ignore()
            return
        rows = json.loads(bytes(event.mimeData().data(MIME_ROWS)).decode("utf-8"))
        pos = event.position().toPoint()
        row = self._drop_row_at(pos)
        if not self._drop_allowed(rows, row, pos):
            if self._drop_row != -1:
                self._drop_row = -1
                self.viewport().update()
            event.setDropAction(Qt.DropAction.IgnoreAction)
            event.ignore()
            return
        if row != self._drop_row:
            self._drop_row = row
            self.viewport().update()
        event.setDropAction(Qt.DropAction.MoveAction)
        event.accept()

    def dragLeaveEvent(self, event):
        self._drop_row = -1
        self.viewport().update()
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        if not self.reorder_enabled or not event.mimeData().hasFormat(MIME_ROWS):
            event.ignore()
            return
        rows = json.loads(bytes(event.mimeData().data(MIME_ROWS)).decode("utf-8"))
        pos = event.position().toPoint()
        row = self._drop_row_at(pos)
        self._drop_row = -1
        self.viewport().update()
        if not self._drop_allowed(rows, row, pos):
            event.ignore()
            return
        self.rowsDropped.emit(rows, row)
        event.accept()

    def _drop_allowed(self, rows: list[int], target: int, pos: Optional[QPoint] = None) -> bool:
        model = self.model()
        checker = getattr(model, "can_move_rows_to", None) if model is not None else None
        allowed = bool(checker(rows, target)) if checker is not None else True
        if not allowed:
            return False
        # 指针直接停在某个文件夹标题上时，不画落点线：标题属于分组本身，
        # 不是可插入的记录位置。要追加到本组末尾，应停在最后一条记录的下半部。
        if pos is not None and model is not None and hasattr(model, "folder_at"):
            idx = self.indexAt(pos)
            if idx.isValid() and model.folder_at(idx.row()) is not None:
                return False
        return True

    def _drop_row_at(self, pos: QPoint) -> int:
        idx = self.indexAt(pos)
        if not idx.isValid():
            return self.model().rowCount()
        rect = self.visualRect(idx)
        return idx.row() + (1 if pos.y() > rect.center().y() else 0)

    def _order_arrow_at(self, idx: QModelIndex, pos: QPoint) -> int:
        """序号列左侧箭头命中：上半上移 -1，下半下移 +1。"""
        rect = self.visualRect(idx)
        left = rect.left() + px(2)
        if not (left <= pos.x() <= left + px(21)):
            return 0
        return -1 if pos.y() < rect.center().y() else 1

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._drop_row >= 0 and self.reorder_enabled:
            model = self.model()
            if model.rowCount() == 0:
                return
            row = min(self._drop_row, model.rowCount() - 1)
            y = self.rowViewportPosition(row)
            if self._drop_row >= model.rowCount():
                y += self.rowHeight(row)
            painter = QPainter(self.viewport())
            painter.setPen(QPen(QColor(self.theme["accent"]), 2))
            painter.drawLine(0, y, self.viewport().width(), y)
            painter.end()

    # -- 键盘 ---------------------------------------------------------
    def keyPressEvent(self, event):
        if self.state() == QAbstractItemView.State.EditingState:
            return super().keyPressEvent(event)
        key = event.key()
        if key == Qt.Key.Key_Delete:
            self.deletePressed.emit()
            return
        if key == Qt.Key.Key_Insert:
            self.insertPressed.emit()
            return
        if key == Qt.Key.Key_F2:
            self.renamePressed.emit()
            return
        super().keyPressEvent(event)


# ---------------------------------------------------------------------
#  加载遮罩
# ---------------------------------------------------------------------
class LoadingOverlay(QWidget):
    def __init__(self, theme: dict, parent):
        super().__init__(parent)
        self.theme = theme
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card = QFrame(self)
        card.setObjectName("OverlayCard")
        card.setFixedWidth(px(420))
        cl = QVBoxLayout(card)
        cl.setContentsMargins(24, 20, 24, 20)
        cl.setSpacing(9)
        self.title = QLabel("正在读取 pak…", card)
        self.title.setObjectName("OverlayTitle")
        self.sub = QLabel("", card)
        self.sub.setObjectName("OverlaySub")
        self.bar = QProgressBar(card)
        self.bar.setRange(0, 0)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(px(6))
        cl.addWidget(self.title)
        cl.addWidget(self.sub)
        cl.addWidget(self.bar)
        lay.addWidget(card)
        self.hide()

    def paintEvent(self, event):
        c = QColor(self.theme["bg"])
        c.setAlpha(228)
        QPainter(self).fillRect(self.rect(), c)

    def show_message(self, title: str, sub: str = ""):
        self.title.setText(title)
        self.sub.setText(sub)
        self.setGeometry(self.parentWidget().rect())
        self.raise_()
        self.show()


# ---------------------------------------------------------------------
#  地址栏面包屑
# ---------------------------------------------------------------------
class BreadcrumbBar(QFrame):
    pathActivated = Signal(str)
    browseRequested = Signal()

    def __init__(self, theme: dict, parent=None):
        super().__init__(parent)
        self.theme = theme
        self._path = ""
        self._building = False
        self.setObjectName("CrumbBar")
        self.setMinimumWidth(160)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(2, 0, 2, 0)
        lay.setSpacing(0)
        self.btn_home = QToolButton(self)
        self.btn_home.setObjectName("IconBtn")
        self.btn_home.setIcon(icon("folder", theme["accent"], 18))
        self.btn_home.setToolTip("选择 mod 的 Data 目录（自动包含 Run\\data 基础平台）")
        self.btn_home.clicked.connect(lambda: self.browseRequested.emit())
        lay.addWidget(self.btn_home)
        self.seg_host = QWidget(self)
        self.seg_layout = QHBoxLayout(self.seg_host)
        self.seg_layout.setContentsMargins(0, 0, 0, 0)
        self.seg_layout.setSpacing(0)
        lay.addWidget(self.seg_host, 1)

    def set_path(self, path: str):
        self._path = path or ""
        self._rebuild()

    def _segments(self):
        path = self._path.strip()
        if not path:
            return []
        drive, rest = os.path.splitdrive(path)
        parts = [p for p in rest.replace("/", "\\").split("\\") if p]
        out = []
        cur = drive + "\\" if drive else ""
        if drive:
            out.append((drive, drive + "\\"))
        for p in parts:
            cur = (cur + p) if cur.endswith("\\") else (cur + "\\" + p)
            out.append((p, cur))
        return out

    def _clear(self):
        while self.seg_layout.count():
            item = self.seg_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

    def _rebuild(self):
        if self._building:
            return
        self._building = True
        try:
            self._clear()
            segs = self._segments()
            if not segs:
                lab = QLabel("未选择 Data 目录", self.seg_host)
                lab.setStyleSheet("color:%s;font-size:%dpx;padding-left:%dpx"
                                  % (self.theme["muted"], px(12), px(6)))
                self.seg_layout.addWidget(lab)
                self.seg_layout.addStretch(1)
                return
            fm = QFontMetrics(self.font())
            widths = [fm.horizontalAdvance(t) + 18 for t, _p in segs]
            avail = max(180, self.seg_host.width() - 24)
            start = 0
            total = sum(widths) + 18 * (len(segs) - 1)
            while total > avail and start < len(segs) - 1:
                total -= widths[start] + 18
                start += 1
            if start:
                more = QToolButton(self.seg_host)
                more.setObjectName("Crumb")
                more.setText("…")
                more.setToolTip(self._path)
                menu = QMenu(more)
                for t, p in segs[:start]:
                    a = menu.addAction(t)
                    a.triggered.connect(lambda _c=False, path=p: self.pathActivated.emit(path))
                more.setMenu(menu)
                more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
                more.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
                self.seg_layout.addWidget(more)
                sep = QLabel("›", self.seg_host)
                sep.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
                sep.setStyleSheet("color:%s;padding:0 2px" % self.theme["muted"])
                self.seg_layout.addWidget(sep)
            for i in range(start, len(segs)):
                text, path = segs[i]
                btn = QToolButton(self.seg_host)
                btn.setObjectName("Crumb")
                btn.setText(text)
                btn.setToolTip(path)
                btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
                btn.setCursor(Qt.CursorShape.PointingHandCursor)
                btn.clicked.connect(lambda _c=False, p=path: self.pathActivated.emit(p))
                self.seg_layout.addWidget(btn)
                if i < len(segs) - 1:
                    sep = QLabel("›", self.seg_host)
                    sep.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
                    sep.setStyleSheet("color:%s;padding:0 2px" % self.theme["muted"])
                    self.seg_layout.addWidget(sep)
            self.seg_layout.addStretch(1)
        finally:
            self._building = False

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self._building:
            QTimer.singleShot(0, self._rebuild)


# ---------------------------------------------------------------------
#  左侧导航（数据源 / 类型 / 游戏类型 / 状态）
# ---------------------------------------------------------------------
class NavEntry:
    def __init__(self, value: str, label: str, count: int, icon_name: str, color: str,
                 tip: str = "", children: Optional[list["NavEntry"]] = None,
                 tint: str = "", sort_label: str = "", base_label: str = "",
                 note: str = "", note_color: str = "", visible: bool = True,
                 sort_index: int = 0):
        self.value = value
        self.label = label
        self.base_label = base_label or label
        self.note = note
        self.note_color = note_color
        self.sort_label = sort_label or label
        self.count = count
        self.icon_name = icon_name
        self.color = color
        self.tip = tip
        self.children = children or []
        self.tint = tint
        self.visible = bool(visible)
        # pak 内目录第一次出现的顺序，供“pak 内原始顺序”排序使用。
        self.sort_index = sort_index


ROOT_DIR_LABEL = "（根目录）"
NAV_DIR_SORT_MODES = (
    ("count_desc", "按记录数（多 → 少）"),
    ("count_asc", "按记录数（少 → 多）"),
    ("name_asc", "按名称（0→N，A→Z）"),
    ("name_desc", "按名称（Z→A，N→0）"),
    ("archive", "按 pak 内原始顺序"),
)
NAV_DIR_SORT_LABELS = dict(NAV_DIR_SORT_MODES)

# 主列表排序方案与数据源目录排序分开：archive 在主列表里表示 XML 文档顺序，
# pak 才是按 pak 内原始条目顺序。默认使用 pak，保证源大纲、压缩包和主列表一致。
MAIN_SORT_MODES = (
    ("pak", "按 pak 内原始顺序"),
    ("archive", "文档顺序（XML 原始顺序）"),
    ("name_asc", "按名称（0→N，A→Z）"),
    ("name_desc", "按名称（Z→A，N→0）"),
    ("count_desc", "按记录数（多 → 少）"),
    ("count_asc", "按记录数（少 → 多）"),
)
MAIN_SORT_LABELS = dict(MAIN_SORT_MODES)
# 2.0.56 起对象默认按 XML 文档顺序显示；文件夹顺序仍独立保存。
DEFAULT_MAIN_SORT_SCHEME = "archive"


def natural_sort_key(text):
    """数字段按数值 0→N，其余字母按 A→Z（忽略大小写）。"""
    value = str(text or "").casefold()
    return tuple((0, int(part)) if part.isdigit() else (1, part)
                 for part in re.split(r"(\d+)", value))


def item_folder_path(item) -> str:
    """记录所在文件夹（相对 pak，统一用 /）；根目录返回空串。"""
    raw = (getattr(item, "path", "") or "").replace("\\", "/").strip("/")
    if raw:
        parts = [p for p in raw.split("/") if p]
        return "/".join(parts[:-1])
    detail = (getattr(item, "detail", "") or "").replace("\\", "/").strip("/")
    if detail:
        parts = [p for p in detail.split("/") if p]
        return "/".join(parts[:-1])
    return ""


def item_folder_key(item) -> tuple[str, str]:
    return ((getattr(item, "pak", "") or "").casefold(),
            item_folder_path(item).casefold())


def item_folder_label(item) -> str:
    """文件夹列只显示叶子目录名，父级路径放在 tooltip 里。"""
    folder = item_folder_path(item)
    return folder.replace("/", "\\").rsplit("\\", 1)[-1] if folder else ROOT_DIR_LABEL


def folder_parent_context(path: str, pak: str, levels: int) -> str:
    """返回文件夹标题后要显示的父级段，最近的父级在前。"""
    parts = [p for p in (path or "").split("/") if p]
    parents = parts[:-1]
    if levels <= 0:
        return ""
    chosen = parents[-levels:] if parents else []
    if not chosen and pak:
        chosen = [os.path.basename(pak.replace("\\", "/"))]
    return " · ".join(reversed(chosen))

# 数据源节点的行背景标记色（实际显示时按主题混成浅底色）
NAV_COLORS = (
    ("黄色", "#FFD966"),
    ("绿色", "#A9D18E"),
    ("蓝色", "#9DC3E6"),
    ("紫色", "#C5A3E0"),
    ("粉色", "#F4A6C0"),
    ("橙色", "#F4B183"),
    ("红色", "#E88C8C"),
    ("青色", "#8FD9C8"),
)

# 备注文字用更深的颜色，保证在浅色主题下也能看清。
NOTE_COLORS = (
    ("琥珀", "#B45309"),
    ("绿色", "#047857"),
    ("蓝色", "#1D4ED8"),
    ("紫色", "#6D28D9"),
    ("粉色", "#BE185D"),
    ("橙色", "#C2410C"),
    ("红色", "#B91C1C"),
    ("青色", "#0E7490"),
)


class NavItem(QWidget):
    clicked = Signal(str, str)
    soloRequested = Signal(str, str)
    doubleClicked = Signal(str, str)
    contextRequested = Signal(str, str)
    expandedChanged = Signal(str, bool)
    visibilityToggled = Signal(str, str, bool)

    def __init__(self, kind: str, entry: NavEntry, theme: dict, parent=None,
                 depth: int = 0, expandable: bool = False, expanded: bool = False):
        super().__init__(parent)
        self.kind = kind
        self.value = entry.value
        self.label = entry.label
        self.theme = theme
        self.expanded = bool(expanded)
        self.expand_btn: Optional[QToolButton] = None
        self.setObjectName("NavItem")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setProperty("selected", "false")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(px(30))
        lay = QHBoxLayout(self)
        lay.setContentsMargins(px(9 + depth * 12), 0, px(9), 0)
        lay.setSpacing(px(6))
        if expandable:
            self.expand_btn = QToolButton(self)
            self.expand_btn.setObjectName("NavArrow")
            self.expand_btn.setAutoRaise(True)
            self.expand_btn.setFixedSize(px(14), px(22))
            self.expand_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self.expand_btn.setToolTip("展开 / 收起内容")
            self.expand_btn.clicked.connect(self._toggle_expand)
            lay.addWidget(self.expand_btn)
        elif kind in ("pak", "pakdir"):
            spacer = QWidget(self)
            spacer.setFixedWidth(px(14))
            lay.addWidget(spacer)
        self.icon_label = QLabel(self)
        self.icon_label.setPixmap(icon(entry.icon_name, theme.get(entry.color, entry.color), 16).pixmap(px(16), px(16)))
        self.icon_label.setFixedWidth(px(16))
        lay.addWidget(self.icon_label)
        self.text = QLabel(self)
        self._full_label = entry.base_label or entry.label
        self._note = entry.note
        self._note_color = entry.note_color or theme["muted"]
        self._elide_mode = (Qt.TextElideMode.ElideRight if entry.icon_name in ("folder", "folder-open")
                            else Qt.TextElideMode.ElideMiddle)
        self.text.setTextFormat(Qt.TextFormat.RichText if self._note else Qt.TextFormat.PlainText)
        self.text.setText(self._rich_text(self._full_label) if self._note else self._full_label)
        self.text.setToolTip(entry.tip or entry.label)
        self.text.setStyleSheet("font-size:%dpx;color:%s" % (px(12), theme["text"]))
        self.text.setMinimumWidth(0)
        self.text.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        lay.addWidget(self.text, 1)
        self.note_label = None
        QTimer.singleShot(0, self._fit_label)
        if entry.tint:
            self.tag_dot = QLabel(self)
            self.tag_dot.setFixedSize(px(9), px(9))
            self.tag_dot.setStyleSheet(
                "background:%s;border-radius:%dpx;" % (entry.tint, px(4)))
            self.tag_dot.setToolTip("已添加颜色标记")
            lay.addWidget(self.tag_dot)
        self.eye_btn = QToolButton(self)
        self.eye_btn.setObjectName("NavEye")
        self.eye_btn.setAutoRaise(True)
        self.eye_btn.setFixedSize(px(20), px(22))
        self.eye_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.eye_btn.clicked.connect(self._toggle_visible)
        self.eye_btn.setToolTip("点击显示/隐藏 · Alt+点击只看此项")
        self.visible = True
        self.set_visible(entry.visible)
        lay.addWidget(self.eye_btn)
        self.count = QLabel(str(entry.count) if entry.count else "", self)
        self.count.setObjectName("NavCount")
        self.count.setToolTip(entry.tip or str(entry.count))
        self.count.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
        lay.addWidget(self.count)
        for child in (self.icon_label, self.text, self.note_label, self.count,
                      self.expand_btn, self.eye_btn):
            if child is not None:
                child.installEventFilter(self)
        self._update_expand_icon()

    def _update_expand_icon(self):
        if self.expand_btn is not None:
            self.expand_btn.setIcon(icon("chevron-down" if self.expanded else "chevron-right",
                                         self.theme["muted"], 12))

    def _toggle_visible(self):
        self.set_visible(not self.visible)
        self.visibilityToggled.emit(self.kind, self.value, self.visible)

    def set_visible(self, on: bool):
        self.visible = bool(on)
        if not hasattr(self, "eye_btn"):
            return
        color = self.theme["dim"] if self.visible else self.theme["muted"]
        self.eye_btn.setIcon(icon("eye" if self.visible else "eye-off", color, 14))
        self.eye_btn.setToolTip("显示这些记录（点击隐藏）" if self.visible
                                else "已隐藏这些记录（点击显示）")

    def _rich_text(self, base: str) -> str:
        return ('<span style="color:%s">%s</span>'
                '<span style="color:%s">（%s）</span>'
                % (self.theme["text"], html.escape(base),
                   self._note_color, html.escape(self._note)))

    def _fit_label(self):
        if not hasattr(self, "text"):
            return
        avail = self.text.width()
        if avail <= px(20):
            return
        fm = self.text.fontMetrics()
        if self._note:
            note_text = "（%s）" % self._note
            note_width = fm.width(note_text)
            base = fm.elidedText(self._full_label, self._elide_mode,
                                 max(px(20), avail - note_width))
            text = self._rich_text(base)
        else:
            text = fm.elidedText(self._full_label, self._elide_mode, max(px(20), avail))
        if self.text.text() != text:
            self.text.setText(text)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        QTimer.singleShot(0, self._fit_label)

    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(0, self._fit_label)

    def _toggle_expand(self):
        self.set_expanded(not self.expanded)

    def set_expanded(self, on: bool):
        self.expanded = bool(on)
        self._update_expand_icon()
        self.expandedChanged.emit(self.value, self.expanded)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            if event.modifiers() & Qt.KeyboardModifier.AltModifier:
                self.soloRequested.emit(self.kind, self.value)
            else:
                self.clicked.emit(self.kind, self.value)
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.doubleClicked.emit(self.kind, self.value)
        super().mouseDoubleClickEvent(event)

    def contextMenuEvent(self, event):
        if self.kind in ("pak", "pakdir") and self.value:
            self.contextRequested.emit(self.kind, self.value)
            event.accept()
            return
        super().contextMenuEvent(event)

    def eventFilter(self, obj, event):
        if (event.type() == QEvent.Type.MouseButtonPress
                and event.button() == Qt.MouseButton.LeftButton
                and event.modifiers() & Qt.KeyboardModifier.AltModifier
                and obj in (self.eye_btn, self.text, self.icon_label,
                            self.note_label, self.count)):
            self.soloRequested.emit(self.kind, self.value)
            event.accept()
            return True
        if (event.type() == QEvent.Type.ContextMenu
                and self.kind in ("pak", "pakdir") and self.value):
            self.contextRequested.emit(self.kind, self.value)
            event.accept()
            return True
        return super().eventFilter(obj, event)

    def set_selected(self, on: bool):
        self.setProperty("selected", "true" if on else "false")
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()


class NavGroup(QWidget):
    """可展开的文件夹节点：标题行 + 包内子文件夹（支持递归子集，惰性创建）。"""

    expandedChanged = Signal(str, bool)
    itemActivated = Signal(str, str)
    soloRequested = Signal(str, str)
    itemDoubleActivated = Signal(str, str)
    contextRequested = Signal(str, str)
    visibilityToggled = Signal(str, str, bool)

    def __init__(self, kind: str, entry: NavEntry, theme: dict, parent=None,
                 expanded: bool = False, depth: int = 0,
                 expanded_set: Optional[set[str]] = None):
        super().__init__(parent)
        self.value = entry.value
        self.depth = depth
        self.theme = theme
        self._kind = "pakdir" if kind == "pak" else kind
        self._entries = entry.children
        self._expanded_set = expanded_set or set()
        self._built = False
        self._subgroups: list["NavGroup"] = []
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.header = NavItem(kind, entry, theme, self, depth=depth,
                              expandable=bool(entry.children), expanded=expanded)
        lay.addWidget(self.header)
        self.body = QWidget(self)
        self._body_layout = QVBoxLayout(self.body)
        self._body_layout.setContentsMargins(0, 0, 0, 2)
        self._body_layout.setSpacing(0)
        self.children: list[NavItem] = []
        lay.addWidget(self.body)
        self.header.expandedChanged.connect(self._on_expand)
        self.header.visibilityToggled.connect(self.visibilityToggled)
        self.header.soloRequested.connect(self.soloRequested)
        if expanded:
            self._ensure_body()
        self.body.setVisible(bool(entry.children) and expanded)

    def _ensure_body(self):
        if self._built:
            return
        self._built = True
        for child in self._entries:
            if child.children:
                group = NavGroup(self._kind, child, self.theme, self.body,
                                 expanded=child.value in self._expanded_set,
                                 depth=self.depth + 1, expanded_set=self._expanded_set)
                group.expandedChanged.connect(self._on_child_expanded)
                group.itemActivated.connect(self._on_child_activated)
                group.itemDoubleActivated.connect(self._on_child_double)
                group.contextRequested.connect(self._on_child_context)
                group.visibilityToggled.connect(self.visibilityToggled)
                group.soloRequested.connect(self.soloRequested)
                group.header.clicked.connect(self._on_child_activated)
                group.header.doubleClicked.connect(self._on_child_double)
                group.header.contextRequested.connect(self._on_child_context)
                self.children.append(group.header)
                self.children.extend(group.children)
                self._subgroups.append(group)
                self._body_layout.addWidget(group)
            else:
                item = NavItem(self._kind, child, self.theme, self.body,
                               depth=self.depth + 1)
                item.clicked.connect(self._on_child_activated)
                item.doubleClicked.connect(self._on_child_double)
                item.contextRequested.connect(self._on_child_context)
                item.visibilityToggled.connect(self.visibilityToggled)
                item.soloRequested.connect(self.soloRequested)
                self.children.append(item)
                self._body_layout.addWidget(item)

    def iter_items(self):
        """当前已创建的标题/子项，包含之后才展开的下级子集。"""
        seen = set()

        def walk(group: "NavGroup"):
            if id(group.header) not in seen:
                seen.add(id(group.header))
                yield group.header
            for item in group.children:
                if id(item) not in seen:
                    seen.add(id(item))
                    yield item
            for sub in group._subgroups:
                for item in walk(sub):
                    yield item

        for item in walk(self):
            yield item

    def _on_child_activated(self, kind: str, value: str):
        self.itemActivated.emit(kind, value)

    def _on_child_double(self, kind: str, value: str):
        self.itemDoubleActivated.emit(kind, value)

    def _on_child_context(self, kind: str, value: str):
        self.contextRequested.emit(kind, value)

    def _on_child_expanded(self, value: str, on: bool):
        self.expandedChanged.emit(value, on)

    def _on_expand(self, _value: str, on: bool):
        if on:
            self._ensure_body()
        self.body.setVisible(on)
        self.expandedChanged.emit(self.value, on)


class NavSection(QWidget):
    visibilityToggled = Signal(str, str, bool)
    soloRequested = Signal(str, str)
    sortRequested = Signal(str)

    def __init__(self, title: str, kind: str, entries: list[NavEntry], theme: dict, parent=None,
                 expanded_paks: Optional[set[str]] = None,
                 sort_mode: str = "archive"):
        super().__init__(parent)
        self.kind = kind
        self.items: list[NavItem] = []
        self.groups: list[NavGroup] = []
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 2)
        lay.setSpacing(1)
        head = QWidget(self)
        hl = QHBoxLayout(head)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.setSpacing(2)
        self.header = QToolButton(head)
        self.header.setObjectName("NavHeader")
        self.header.setText(title)
        self.header.setIcon(icon("chevron-down", theme["muted"], 12))
        self.header.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.header.setCheckable(True)
        self.header.setChecked(True)
        self.header.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.header.clicked.connect(self._toggle)
        hl.addWidget(self.header, 1)
        self.sort_btn: Optional[QToolButton] = None
        if kind == "pak":
            self.sort_btn = QToolButton(head)
            self.sort_btn.setObjectName("NavSort")
            self.sort_btn.setText("排序")
            self.sort_btn.setIcon(icon("sort", theme["muted"], 12))
            self.sort_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            self.sort_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
            self.sort_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self.sort_btn.setFixedHeight(px(22))
            self.sort_btn.setToolTip("文件夹同级排序：%s" % NAV_DIR_SORT_LABELS.get(
                sort_mode, NAV_DIR_SORT_LABELS["archive"]))
            menu = QMenu(self.sort_btn)
            self._sort_actions: dict[str, QAction] = {}
            for key, label in NAV_DIR_SORT_MODES:
                act = menu.addAction(label)
                act.setCheckable(True)
                act.setChecked(key == sort_mode)
                act.triggered.connect(
                    lambda checked=False, k=key: self._on_sort_action(k))
                self._sort_actions[key] = act
            self.sort_btn.setMenu(menu)
            hl.addWidget(self.sort_btn)
        lay.addWidget(head)
        self.body = QWidget(self)
        bl = QVBoxLayout(self.body)
        bl.setContentsMargins(6, 1, 6, 4)
        bl.setSpacing(1)
        expanded_paks = expanded_paks or set()
        for entry in entries:
            if entry.children:
                group = NavGroup(kind, entry, theme, self.body,
                                 expanded=entry.value in expanded_paks,
                                 expanded_set=expanded_paks)
                self.groups.append(group)
                self.items.append(group.header)
                self.items.extend(group.children)
                group.visibilityToggled.connect(self.visibilityToggled)
                group.soloRequested.connect(self.soloRequested)
                bl.addWidget(group)
            else:
                item = NavItem(kind, entry, theme, self.body)
                self.items.append(item)
                item.visibilityToggled.connect(self.visibilityToggled)
                item.soloRequested.connect(self.soloRequested)
                bl.addWidget(item)
        lay.addWidget(self.body)

    def _on_sort_action(self, key: str):
        if self.sort_btn is not None:
            for k, act in self._sort_actions.items():
                act.setChecked(k == key)
            self.sort_btn.setToolTip("文件夹同级排序：%s" % NAV_DIR_SORT_LABELS.get(
                key, NAV_DIR_SORT_LABELS["archive"]))
        self.sortRequested.emit(key)

    def _toggle(self):
        self.body.setVisible(self.header.isChecked())
        self.header.setIcon(icon("chevron-down" if self.header.isChecked() else "chevron-right",
                                 self.header.palette().color(QPalette.ColorRole.WindowText).name(), 12))


class NavPane(QFrame):
    filterChanged = Signal(str, str)
    soloRequested = Signal(str, str)
    closeRequested = Signal()
    pakOpenRequested = Signal(str, str)
    pakDirRequested = Signal(str, str)
    contextRequested = Signal(str, str)
    visibilityChanged = Signal(str, str, bool)
    dirSortChanged = Signal(str)

    def __init__(self, theme: dict, parent=None):
        super().__init__(parent)
        self.theme = theme
        self.setObjectName("NavPane")
        self.setMinimumWidth(px(290))
        self.setMaximumWidth(px(380))
        self.expanded_paks: set[str] = set()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        head = QWidget(self)
        hl = QHBoxLayout(head)
        hl.setContentsMargins(8, 10, 8, 8)
        hl.setSpacing(4)
        self.btn_close = QToolButton(head)
        self.btn_close.setObjectName("IconBtn")
        self.btn_close.setIcon(icon("chevron-left", theme["muted"], 15))
        self.btn_close.setToolTip("收起导航窗格")
        self.btn_close.clicked.connect(self.closeRequested)
        hl.addWidget(self.btn_close)
        title = QLabel("导航", head)
        title.setObjectName("NavTitle")
        hl.addWidget(title)
        hl.addStretch(1)
        outer.addWidget(head)
        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.container = QWidget(self.scroll)
        self.container.setObjectName("NavBody")
        self.vbox = QVBoxLayout(self.container)
        self.vbox.setContentsMargins(6, 2, 6, 12)
        self.vbox.setSpacing(8)
        self.vbox.setSizeConstraint(QLayout.SizeConstraint.SetMinAndMaxSize)
        self.scroll.setWidget(self.container)
        outer.addWidget(self.scroll, 1)
        self.sections: list[NavSection] = []
        self.selected: dict[str, str] = {}

    def set_sections(self, sections: list[tuple[str, str, list[NavEntry]]], selected: dict[str, str],
                     sort_mode: str = "archive"):
        for s in self.sections:
            s.hide()
            s.setParent(None)
            s.deleteLater()
        self.sections = []
        while self.vbox.count():
            item = self.vbox.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        self.selected = dict(selected)
        for kind, title, entries in sections:
            sec = NavSection(title, kind, entries, self.theme, self.container,
                             expanded_paks=self.expanded_paks, sort_mode=sort_mode)
            sec.visibilityToggled.connect(self.visibilityChanged)
            sec.soloRequested.connect(self.soloRequested)
            sec.sortRequested.connect(self.dirSortChanged)
            for item in sec.items:
                item.clicked.connect(self._on_item)
                item.doubleClicked.connect(self._on_item_double)
                item.contextRequested.connect(self._on_context)
            for group in sec.groups:
                group.expandedChanged.connect(self._on_pak_expanded)
                group.itemActivated.connect(self._on_item)
                group.itemDoubleActivated.connect(self._on_item_double)
                group.contextRequested.connect(self._on_context)
            self.sections.append(sec)
            self.vbox.addWidget(sec)
        self._refresh_selected_styles()
        self.vbox.addStretch(1)

    def _section_items(self, sec: NavSection):
        seen = set()
        for item in sec.items:
            if id(item) not in seen:
                seen.add(id(item))
                yield item
        for group in sec.groups:
            for item in group.iter_items():
                if id(item) not in seen:
                    seen.add(id(item))
                    yield item

    def find_pakdir_item(self, value: str) -> Optional[NavItem]:
        target = (value or "").casefold()
        if not target:
            return None
        for sec in self.sections:
            if sec.kind != "pak":
                continue
            for item in self._section_items(sec):
                if item.kind == "pakdir" and item.value.casefold() == target:
                    return item
        return None

    def select_pakdir(self, value: str) -> Optional[NavItem]:
        """选中一个包内文件夹节点；调用方需先展开其父级并重建导航。"""
        item = self.find_pakdir_item(value)
        if item is None:
            return None
        if "\n" in item.value:
            self.selected["pak"] = item.value.split("\n", 1)[0]
        self.selected["pakdir"] = item.value
        # 数据源 section 可能被用户折叠；定位时自动展开该 section。
        for sec in self.sections:
            if sec.kind == "pak" and not sec.header.isChecked():
                sec.header.setChecked(True)
                sec.body.setVisible(True)
        self._refresh_selected_styles()
        self.scroll.ensureWidgetVisible(item, px(8), px(8))
        QTimer.singleShot(
            0, lambda i=item: self.scroll.ensureWidgetVisible(i, px(8), px(8)))
        return item

    def _refresh_selected_styles(self):
        for sec in self.sections:
            for item in self._section_items(sec):
                if item.kind == "pakdir":
                    on = item.value == self.selected.get("pakdir", "")
                else:
                    on = item.value == self.selected.get(item.kind, "")
                item.set_selected(on)

    def _on_pak_expanded(self, path: str, on: bool):
        if on:
            self.expanded_paks.add(path)
        else:
            self.expanded_paks.discard(path)

    def _on_item(self, kind: str, value: str):
        """普通单击只选中，不改变显示；Alt+单击由 soloRequested 处理。"""
        if kind == "pakdir":
            path, _dirname = value.split("\n", 1)
            self.selected["pak"] = path
            self.selected["pakdir"] = value
            self._refresh_selected_styles()
            return
        self.selected[kind] = value
        if kind == "pak":
            self.selected["pakdir"] = ""
        self._refresh_selected_styles()

    def _on_item_double(self, kind: str, value: str):
        if kind == "pak" and value:
            self.pakOpenRequested.emit(value, "")
        elif kind == "pakdir":
            path, dirname = value.split("\n", 1)
            self.pakOpenRequested.emit(path, dirname.rstrip("/") + "/")

    def _on_context(self, kind: str, value: str):
        if kind in ("pak", "pakdir") and value:
            self.contextRequested.emit(kind, value)

    def set_count(self, kind: str, value: str, count: int):
        for sec in self.sections:
            if sec.kind != kind:
                continue
            for item in self._section_items(sec):
                if item.value == value:
                    item.count.setText(str(count) if count else "")
                    return


# ---------------------------------------------------------------------
#  右侧详细信息
# ---------------------------------------------------------------------
class Inspector(QFrame):
    applyRequested = Signal(object, str, str)
    copyPathRequested = Signal()
    openPakRequested = Signal()
    openPakExternalRequested = Signal()
    batchRequested = Signal()
    parityRequested = Signal()
    deleteRequested = Signal()
    duplicateRequested = Signal()
    invertRequested = Signal()
    closeRequested = Signal()

    def __init__(self, theme: dict, parent=None):
        super().__init__(parent)
        self.theme = theme
        self.setObjectName("DetailsPane")
        self.setMinimumWidth(px(260))
        self.setMaximumWidth(px(460))
        self._loading = False
        self.current_item: Optional[Item] = None

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        head = QWidget(self)
        hl = QHBoxLayout(head)
        hl.setContentsMargins(14, 10, 8, 8)
        title = QLabel("详细信息", head)
        title.setObjectName("SectionTitle")
        hl.addWidget(title)
        hl.addStretch(1)
        self.btn_close = QToolButton(head)
        self.btn_close.setObjectName("IconBtn")
        self.btn_close.setIcon(icon("x", theme["muted"], 14))
        self.btn_close.setToolTip("隐藏详细信息")
        self.btn_close.clicked.connect(self.closeRequested)
        hl.addWidget(self.btn_close)
        root.addWidget(head)

        self.stack = QStackedWidget(self)
        root.addWidget(self.stack, 1)
        self.page_empty = self._build_empty()
        self.page_single = self._build_single()
        self.page_multi = self._build_multi()
        self.stack.addWidget(self.page_empty)
        self.stack.addWidget(self.page_single)
        self.stack.addWidget(self.page_multi)

    def _build_empty(self) -> QWidget:
        w = QWidget(self)
        lay = QVBoxLayout(w)
        lay.setContentsMargins(20, 40, 20, 20)
        lay.setSpacing(8)
        ico = QLabel(w)
        ico.setPixmap(icon("file", self.theme["muted"], 32).pixmap(px(32), px(32)))
        ico.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title = QLabel("未选择项目", w)
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        f = title.font()
        f.setPixelSize(px(13))
        title.setFont(f)
        hint = QLabel("在列表中选择一条记录\nCtrl / Shift 可多选", w)
        hint.setObjectName("Hint")
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addStretch(1)
        lay.addWidget(ico)
        lay.addWidget(title)
        lay.addWidget(hint)
        lay.addStretch(2)
        return w

    def _build_single(self) -> QWidget:
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget(scroll)
        lay = QVBoxLayout(body)
        lay.setContentsMargins(14, 2, 14, 14)
        lay.setSpacing(5)

        head = QHBoxLayout()
        head.setSpacing(10)
        self.head_icon = QLabel(body)
        self.head_icon.setFixedSize(40, 40)
        head.addWidget(self.head_icon, 0, Qt.AlignmentFlag.AlignTop)
        tv = QVBoxLayout()
        tv.setSpacing(1)
        self.head_name = QLabel("", body)
        self.head_name.setWordWrap(True)
        f = self.head_name.font()
        f.setPixelSize(px(14))
        f.setWeight(QFont.Weight.DemiBold)
        self.head_name.setFont(f)
        self.head_type = QLabel("", body)
        self.head_type.setObjectName("Hint")
        tv.addWidget(self.head_name)
        tv.addWidget(self.head_type)
        head.addLayout(tv, 1)
        lay.addLayout(head)
        lay.addSpacing(8)

        self.edits: dict[str, QWidget] = {}
        for key in ("name", "type", "game_type", "path"):
            lab = QLabel(FIELD_LABELS[key], body)
            lab.setObjectName("FieldLabel")
            lay.addWidget(lab)
            if key in ("type", "game_type"):
                ed = QComboBox(body)
                ed.setEditable(True)
                ed.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
                ed.setMinimumHeight(px(30))
                ed.lineEdit().editingFinished.connect(lambda k=key: self._commit(k))
                ed.activated.connect(lambda _i, k=key: self._commit(k))
            else:
                ed = QLineEdit(body)
                ed.setMinimumHeight(px(30))
                if key == "path":
                    ed.setProperty("mono", "true")
                ed.editingFinished.connect(lambda k=key: self._commit(k))
            lay.addWidget(ed)
            self.edits[key] = ed

        lay.addSpacing(8)
        self.info_box = QFrame(body)
        self.info_box.setObjectName("InfoBox")
        sl = QVBoxLayout(self.info_box)
        sl.setContentsMargins(10, 8, 10, 8)
        sl.setSpacing(3)
        top = QHBoxLayout()
        top.setSpacing(6)
        self.state_dot = QLabel("●", self.info_box)
        self.state_text = QLabel("", self.info_box)
        self.state_text.setStyleSheet("font-size:%dpx;font-weight:600" % px(12))
        top.addWidget(self.state_dot)
        top.addWidget(self.state_text)
        top.addStretch(1)
        sl.addLayout(top)
        self.state_detail = QLabel("", self.info_box)
        self.state_detail.setObjectName("Mono")
        self.state_detail.setWordWrap(True)
        self.state_detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.state_hint = QLabel("", self.info_box)
        self.state_hint.setObjectName("Hint")
        self.state_hint.setWordWrap(True)
        sl.addWidget(self.state_detail)
        sl.addWidget(self.state_hint)
        lay.addWidget(self.info_box)

        lay.addSpacing(8)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.btn_copy = QPushButton("复制路径", body)
        self.btn_copy.clicked.connect(self.copyPathRequested)
        self.btn_pak = QPushButton("定位 pak", body)
        self.btn_pak.setToolTip("在软件内置压缩包窗口中精确定位")
        self.btn_pak.clicked.connect(self.openPakRequested)
        self.btn_edit_pak = QToolButton(body)
        self.btn_edit_pak.setObjectName("IconBtn")
        self.btn_edit_pak.setIcon(icon("external", self.theme["dim"], 15))
        self.btn_edit_pak.setToolTip("用外部压缩软件打开")
        self.btn_edit_pak.clicked.connect(self.openPakExternalRequested)
        row.addWidget(self.btn_copy)
        row.addWidget(self.btn_pak)
        row.addWidget(self.btn_edit_pak)
        lay.addLayout(row)
        lay.addStretch(1)
        scroll.setWidget(body)
        return scroll

    def _build_multi(self) -> QWidget:
        w = QWidget(self)
        lay = QVBoxLayout(w)
        lay.setContentsMargins(16, 6, 16, 16)
        lay.setSpacing(7)
        self.multi_count = QLabel("0", w)
        self.multi_count.setObjectName("BigCount")
        self.multi_unit = QLabel("个项目已选", w)
        self.multi_unit.setObjectName("Hint")
        self.multi_dist = QLabel("", w)
        self.multi_dist.setObjectName("Hint")
        self.multi_dist.setWordWrap(True)
        lay.addWidget(self.multi_count)
        lay.addWidget(self.multi_unit)
        lay.addWidget(self.multi_dist)
        lay.addSpacing(4)
        b1 = QPushButton("批量修改…", w)
        b1.setObjectName("Primary")
        b1.setMinimumHeight(px(32))
        b1.clicked.connect(self.batchRequested)
        b2 = QPushButton("隔行 / 步长选择…", w)
        b2.clicked.connect(self.parityRequested)
        b3 = QPushButton("复制所选", w)
        b3.clicked.connect(self.duplicateRequested)
        b4 = QPushButton("反选", w)
        b4.clicked.connect(self.invertRequested)
        b5 = QPushButton("删除所选", w)
        b5.setObjectName("Danger")
        b5.clicked.connect(self.deleteRequested)
        for b in (b1, b2, b3, b4, b5):
            lay.addWidget(b)
        lay.addStretch(1)
        tip = QLabel("Ctrl+单击 增减选择，Shift+单击 连续选择，Ctrl+A 全选。", w)
        tip.setObjectName("Hint")
        tip.setWordWrap(True)
        lay.addWidget(tip)
        return w

    def show_items(self, items: list[Item], model: ItemModel, total: int, index_text: str):
        self._loading = True
        try:
            n = len(items)
            if n == 0:
                self.current_item = None
                self.stack.setCurrentWidget(self.page_empty)
            elif n == 1:
                self._fill_single(items[0], model)
                self.stack.setCurrentWidget(self.page_single)
            else:
                self.current_item = None
                self.multi_count.setText(str(n))
                self.multi_unit.setText("个项目已选 / 共 %d 个" % total)
                types = Counter(it.type or "（空）" for it in items)
                gts = Counter(it.game_type or "（空）" for it in items)
                self.multi_dist.setText(
                    "类型：" + " · ".join("%s %d" % (k, v) for k, v in types.most_common(4))
                    + "\n游戏类型：" + " · ".join("%s %d" % (k, v) for k, v in gts.most_common(4)))
                self.stack.setCurrentWidget(self.page_multi)
        finally:
            self._loading = False

    def _fill_single(self, item: Item, model: ItemModel):
        self.current_item = item
        doc = model.doc
        values = {"name": item.name, "type": item.type,
                  "game_type": item.game_type, "path": item.path}
        for key, ed in self.edits.items():
            if isinstance(ed, QComboBox):
                block = ed.blockSignals(True)
                ed.clear()
                opts = sorted({it.get(key) for it in doc.items if it.get(key)}) if doc else []
                ed.addItems(opts)
                ed.setCurrentText(values[key])
                ed.blockSignals(block)
            else:
                ed.setText(values[key])
        icon_name = type_icon_name(item.type)
        color = TYPE_COLORS.get(item.type, self.theme["muted"])
        self.head_icon.setPixmap(icon(icon_name, color, 36).pixmap(px(36), px(36)))
        self.head_name.setText(item.name or "(未命名)")
        self.head_type.setText("%s · %s" % (item.type or "未知类型", item.game_type or "未分类"))
        label, token = ItemDelegate.STATE_STYLE.get(item.state, ("?", "muted"))
        self.state_dot.setStyleSheet("color:%s;font-size:%dpx" % (self.theme[token], px(13)))
        self.state_text.setText(label)
        self.state_detail.setText(item.detail or "—")
        self.state_hint.setText({
            "exact": "路径在 pak 中已找到。",
            "approx": "仅按末两级或同名匹配，建议核对。",
            "missing": "本目录的 pak 中没有此资源，可能在其它 mod 或基础游戏包中。",
            "empty": "path 为空。",
            "unknown": "当前没有索引 pak。",
        }.get(item.state, ""))
        self.btn_pak.setEnabled(bool(item.detail and (item.pak or (doc and doc.pak_path))))
        self.btn_edit_pak.setEnabled(bool(item.pak or (doc and doc.pak_path)))

    def update_live_path(self, item: Item):
        if self.current_item is item and self.stack.currentWidget() is self.page_single:
            label, token = ItemDelegate.STATE_STYLE.get(item.state, ("?", "muted"))
            self.state_dot.setStyleSheet("color:%s;font-size:%dpx" % (self.theme[token], px(13)))
            self.state_text.setText(label)
            self.state_detail.setText(item.detail or "—")
            self.state_hint.setText(item.hint or "")

    def _commit(self, key: str):
        if self._loading or self.current_item is None:
            return
        ed = self.edits[key]
        value = ed.currentText().strip() if isinstance(ed, QComboBox) else ed.text().strip()
        if value == self.current_item.get(key):
            return
        self.applyRequested.emit(self.current_item, key, value)


# ---------------------------------------------------------------------
#  校验条
# ---------------------------------------------------------------------
class IssueTitleLabel(QLabel):
    doubleClicked = Signal()

    def mouseDoubleClickEvent(self, event):
        self.doubleClicked.emit()
        super().mouseDoubleClickEvent(event)


class IssueRow(QWidget):
    """校验条中的一条问题：右侧眼睛按钮可单独独显本类异常。"""
    soloClicked = Signal(object)
    jumpClicked = Signal(object)

    def __init__(self, issue: Issue, theme: dict, parent=None):
        super().__init__(parent)
        self.issue = issue
        lay = QHBoxLayout(self)
        lay.setContentsMargins(2, 0, 4, 0)
        lay.setSpacing(6)
        icon_name = {"error": "x-circle", "warn": "alert", "info": "info"}.get(
            issue.level, "info")
        tok = {"error": theme["danger"], "warn": theme["warn"],
               "info": theme["info"]}.get(issue.level, theme["muted"])
        ic = QLabel(self)
        ic.setPixmap(icon(icon_name, tok, 14).pixmap(px(14), px(14)))
        lay.addWidget(ic)
        self.title = IssueTitleLabel(issue.title, self)
        self.title.setStyleSheet("font-size:%dpx;color:%s" % (px(12), theme["text"]))
        self.title.setToolTip(issue.detail or issue.title)
        lay.addWidget(self.title, 1)
        self.eye = QToolButton(self)
        self.eye.setText("独显")
        self.eye.setCheckable(True)
        self.eye.setToolTip("只看这一项异常")
        self.eye.setFixedHeight(px(20))
        self.eye.setStyleSheet(
            "QToolButton{font-size:%dpx;color:%s;padding:1px 5px;"
            "border:1px solid %s;border-radius:3px;background:transparent;}"
            "QToolButton:hover{background:%s;}"
            "QToolButton:checked{background:%s;color:%s;border-color:%s;}"
            % (px(11), theme["muted"], theme["border"], theme["surface3"],
               theme["accent"], "#ffffff", theme["accent"]))
        self.eye.clicked.connect(
            lambda _checked=False, issue=issue: self.soloClicked.emit(issue))
        lay.addWidget(self.eye)
        self.title.doubleClicked.connect(
            lambda issue=issue: self.jumpClicked.emit(issue))

    def set_solo(self, active: bool):
        self.eye.blockSignals(True)
        self.eye.setChecked(bool(active))
        self.eye.blockSignals(False)
        self.eye.setToolTip("再次点击恢复全部记录" if active else "只看这一项异常")


class IssuePanel(QFrame):
    selectItems = Signal(list)
    soloToggled = Signal(bool)
    issueSoloRequested = Signal(object)

    def __init__(self, theme: dict, parent=None):
        super().__init__(parent)
        self.theme = theme
        self.setObjectName("IssueBar")
        self.issues: list[Issue] = []
        self._issue_rows: list[IssueRow] = []
        self._active_issue: Optional[Issue] = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        head = QWidget(self)
        hl = QHBoxLayout(head)
        hl.setContentsMargins(12, 4, 8, 4)
        hl.setSpacing(7)
        self.icon = QLabel(head)
        hl.addWidget(self.icon)
        self.summary = QLabel("校验", head)
        self.summary.setStyleSheet("font-size:%dpx;color:%s" % (px(12), theme["dim"]))
        hl.addWidget(self.summary)
        hl.addStretch(1)
        self.solo = QToolButton(head)
        self.solo.setObjectName("IconBtn")
        self.solo.setText("只看异常")
        self.solo.setIcon(icon("eye", theme["muted"], 13))
        self.solo.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.solo.setCheckable(True)
        self.solo.setToolTip("只显示当前全部异常项目：未找到、近似、空字段、重复名称等")
        self.solo.setEnabled(False)
        self.solo.setStyleSheet(
            "QToolButton{font-size:%dpx;color:%s;padding:4px 8px;border-radius:4px;}"
            "QToolButton:hover{background:%s;}"
            "QToolButton:checked{background:%s;color:#ffffff;}"
            % (px(12), theme["dim"], theme["surface3"], theme["accent"]))
        self.solo.toggled.connect(self._solo_visual)
        self.solo.toggled.connect(self.soloToggled)
        hl.addWidget(self.solo)
        self.toggle = QToolButton(head)
        self.toggle.setObjectName("IconBtn")
        self.toggle.setIcon(icon("chevron-down", theme["muted"], 13))
        self.toggle.clicked.connect(self.toggle_body)
        hl.addWidget(self.toggle)
        lay.addWidget(head)
        self.list = QListWidget(self)
        self.list.setIconSize(QSize(px(15), px(15)))
        self.list.itemDoubleClicked.connect(self._jump)
        self.list.setMaximumHeight(158)
        lay.addWidget(self.list)
        self.body_visible = True
        self.hide()

    def _solo_visual(self, checked: bool):
        """启用“只看异常”时用蓝底白字，避免和普通图标按钮混淆。"""
        self.solo.setIcon(icon("eye", "#ffffff" if checked else self.theme["muted"], 13))

    def set_solo_checked(self, checked: bool):
        """程序化同步总按钮状态，同时刷新图标颜色。"""
        self.solo.blockSignals(True)
        self.solo.setChecked(bool(checked))
        self.solo.blockSignals(False)
        self._solo_visual(bool(checked))

    def set_issues(self, issues: list[Issue]):
        self.issues = issues
        self.list.clear()
        self._issue_rows = []
        errors = sum(1 for i in issues if i.level == "error")
        warns = sum(1 for i in issues if i.level == "warn")
        if errors or warns:
            self.summary.setText("校验：%d 个错误 · %d 个警告" % (errors, warns))
        else:
            self.summary.setText("校验：未发现问题")
        color = self.theme["danger"] if errors else (self.theme["warn"] if warns else self.theme["ok"])
        self.icon.setPixmap(icon("alert" if (errors or warns) else "check-circle", color, 15).pixmap(px(15), px(15)))
        self.solo.setEnabled(any(i.level in ("error", "warn") and i.items
                                 for i in issues))
        for issue in issues:
            if issue.level == "info" and issue.title.startswith("共 "):
                continue
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, issue)
            item.setSizeHint(QSize(0, px(28)))
            if issue.detail:
                item.setToolTip(issue.detail)
            self.list.addItem(item)
            row = IssueRow(issue, self.theme, self.list)
            self.list.setItemWidget(item, row)
            row.soloClicked.connect(self.issueSoloRequested)
            row.jumpClicked.connect(
                lambda _issue=issue: self.selectItems.emit(_issue.items)
                if _issue.items else None)
            self._issue_rows.append(row)
        if self._active_issue is not None:
            self._active_issue = next(
                (i for i in issues if i.title == self._active_issue.title), None)
        self.set_active_issue(self._active_issue)
        self.body_visible = True
        self.list.show()
        self.toggle.setIcon(icon("chevron-down", self.theme["muted"], 13))

    def toggle_body(self):
        self.body_visible = not self.body_visible
        self.list.setVisible(self.body_visible)
        self.toggle.setIcon(icon("chevron-right" if not self.body_visible else "chevron-down",
                                 self.theme["muted"], 13))

    def _jump(self, item: QListWidgetItem):
        issue: Issue = item.data(Qt.ItemDataRole.UserRole)
        if issue and issue.items:
            self.selectItems.emit(issue.items)

    def set_active_issue(self, issue: Optional[Issue]):
        """同步每一行眼睛按钮的选中状态。"""
        self._active_issue = issue
        for row in self._issue_rows:
            row.set_solo(bool(issue is not None and row.issue.title == issue.title))


class FolderCheckDialog(QDialog):
    """只针对所选文件夹的校验结果，突出未找到的路径。"""

    selectItems = Signal(list)

    def __init__(self, parent, theme: dict, folder_labels: list[str],
                 total_records: int, issues: list[Issue]):
        super().__init__(parent)
        self.theme = theme
        self.issues = issues
        self.setWindowTitle("校验所选文件夹")
        self.setMinimumSize(px(780), px(520))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(10)

        title = QLabel("文件夹：%s" % "、".join(folder_labels), self)
        title.setWordWrap(True)
        title.setStyleSheet("font-size:%dpx;font-weight:600" % px(14))
        lay.addWidget(title)

        missing = sum(len(i.items) for i in issues if i.title.startswith("未找到"))
        approx = sum(len(i.items) for i in issues if i.title.startswith("路径近似"))
        empty_path = sum(len(i.items) for i in issues if i.title.startswith("路径为空"))
        unknown = sum(len(i.items) for i in issues if i.title.startswith("未校验"))
        dup_groups = sum(1 for i in issues if i.title.startswith("重复名称"))
        parts = ["未找到 %d 条" % missing, "近似 %d 条" % approx]
        if empty_path:
            parts.append("空路径 %d 条" % empty_path)
        if unknown:
            parts.append("未校验 %d 条" % unknown)
        if dup_groups:
            parts.append("重复名称 %d 组" % dup_groups)
        summary = QLabel("已校验 %d 条记录：%s" % (total_records, " · ".join(parts)), self)
        summary.setWordWrap(True)
        summary.setStyleSheet("color:%s;font-size:%dpx" % (theme["dim"], px(12)))
        lay.addWidget(summary)

        if missing:
            missing_hint = QLabel(
                "“未找到”表示当前 Data 目录（以及自动识别的 Run\\data 基础平台）"
                "的 pak 中没有对应资源：资源可能来自其它 mod，也可能是 path 写错。", self)
            missing_hint.setWordWrap(True)
            missing_hint.setStyleSheet("color:%s;font-size:%dpx" % (theme["warn"], px(12)))
            lay.addWidget(missing_hint)

        hint = QLabel("双击一条记录可在主列表中定位；关闭此窗口不会修改文档。", self)
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        lay.addWidget(hint)

        self.tree = QTreeWidget(self)
        self.tree.setColumnCount(3)
        self.tree.setHeaderLabels(["问题 / 记录", "名称", "路径"])
        self.tree.setRootIsDecorated(True)
        self.tree.setUniformRowHeights(True)
        self.tree.setColumnWidth(0, px(260))
        self.tree.setColumnWidth(1, px(160))
        self.tree.header().setStretchLastSection(True)
        self.tree.itemDoubleClicked.connect(self._jump)
        for issue in issues:
            top = QTreeWidgetItem([issue.title, "", ""])
            top.setData(0, Qt.ItemDataRole.UserRole, issue.items)
            top.setToolTip(0, issue.detail or issue.title)
            icon_name = {"error": "x-circle", "warn": "alert", "info": "info"}.get(
                issue.level, "info")
            color = {"error": theme["danger"], "warn": theme["warn"],
                     "info": theme["info"]}.get(issue.level, theme["muted"])
            top.setIcon(0, icon(icon_name, color, 14))
            for it in issue.items:
                state_label = {"missing": "未找到", "approx": "近似",
                               "empty": "空路径", "unknown": "未校验"}.get(it.state)
                if state_label is None:
                    state_label = ("重复名称" if issue.title.startswith("重复名称")
                                   else "字段为空" if issue.title.startswith("字段为空")
                                   else "问题")
                child = QTreeWidgetItem([
                    state_label,
                    it.name or "（空）",
                    it.path or "（空路径）",
                ])
                child.setData(0, Qt.ItemDataRole.UserRole, [it])
                tip = it.hint or issue.detail or ""
                child.setToolTip(0, tip)
                child.setToolTip(2, tip)
                top.addChild(child)
            self.tree.addTopLevelItem(top)
            top.setExpanded(True)
        lay.addWidget(self.tree, 1)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        btns.button(QDialogButtonBox.StandardButton.Close).setText("关闭")
        select_all = btns.addButton("在主列表选中问题记录",
                                    QDialogButtonBox.ButtonRole.ActionRole)
        select_all.clicked.connect(self._select_all)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)

    def _jump(self, item: QTreeWidgetItem, _column: int):
        items = item.data(0, Qt.ItemDataRole.UserRole)
        if items:
            self.selectItems.emit(items)
            self.accept()

    def _select_all(self):
        seen = set()
        items = []
        for issue in self.issues:
            for it in issue.items:
                if id(it) not in seen:
                    seen.add(id(it))
                    items.append(it)
        if items:
            self.selectItems.emit(items)
            self.accept()


# ---------------------------------------------------------------------
#  对话框
# ---------------------------------------------------------------------
class BatchSetDialog(QDialog):
    def __init__(self, parent, items: list[Item], type_values: list[str], gt_values: list[str]):
        super().__init__(parent)
        self.setWindowTitle("批量修改字段")
        self.setMinimumWidth(520)
        self.items = items
        self.checks: dict[str, QCheckBox] = {}
        self.editors: dict[str, QWidget] = {}
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(10)
        head = QLabel("将修改选中的 <b>%d</b> 个项目。只有勾选的字段会被写入。" % len(items), self)
        head.setWordWrap(True)
        lay.addWidget(head)

        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(9)
        for row, key in enumerate(FIELDS):
            chk = QCheckBox(FIELD_LABELS[key], self)
            self.checks[key] = chk
            grid.addWidget(chk, row, 0)
            if key in ("type", "game_type"):
                ed = QComboBox(self)
                ed.setEditable(True)
                ed.addItems(sorted({v for v in (type_values if key == "type" else gt_values) if v}))
                ed.setCurrentText("")
            else:
                ed = QLineEdit(self)
                ed.setPlaceholderText("支持 {n} 序号、{old} 原值")
                ed.setProperty("mono", "true")
            self.editors[key] = ed
            ed.setEnabled(False)
            chk.toggled.connect(lambda on, e=ed: e.setEnabled(on))
            grid.addWidget(ed, row, 1)
        grid.setColumnStretch(1, 1)
        lay.addLayout(grid)

        hint = QLabel("示例：名称填 <code>DE_{old}</code> 给每条加前缀；<code>{n}</code> 会替换为序号。", self)
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        lay.addWidget(hint)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self)
        btns.button(QDialogButtonBox.StandardButton.Ok).setText("应用到 %d 个" % len(items))
        btns.button(QDialogButtonBox.StandardButton.Ok).setObjectName("Primary")
        btns.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)

    def changes(self) -> dict[str, str]:
        out = {}
        for key, chk in self.checks.items():
            if not chk.isChecked():
                continue
            ed = self.editors[key]
            out[key] = ed.currentText().strip() if isinstance(ed, QComboBox) else ed.text().strip()
        return out


class FindReplaceDialog(QDialog):
    def __init__(self, parent, selected_count: int, visible_count: int, total_count: int):
        super().__init__(parent)
        self.setWindowTitle("查找与替换")
        self.setMinimumWidth(540)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(10)
        form = QGridLayout()
        form.setHorizontalSpacing(10)
        form.setVerticalSpacing(9)
        self.target = QComboBox(self)
        self.target.addItems(["名称", "路径", "名称 + 路径"])
        self.find = QLineEdit(self)
        self.find.setPlaceholderText("查找内容")
        self.replace = QLineEdit(self)
        self.replace.setPlaceholderText("替换为（留空表示删除）")
        form.addWidget(QLabel("范围字段", self), 0, 0)
        form.addWidget(self.target, 0, 1)
        form.addWidget(QLabel("查找", self), 1, 0)
        form.addWidget(self.find, 1, 1)
        form.addWidget(QLabel("替换为", self), 2, 0)
        form.addWidget(self.replace, 2, 1)
        lay.addLayout(form)

        opts = QHBoxLayout()
        self.regex = QCheckBox("正则表达式", self)
        self.case = QCheckBox("区分大小写", self)
        opts.addWidget(self.regex)
        opts.addWidget(self.case)
        opts.addStretch(1)
        lay.addLayout(opts)

        scope_row = QHBoxLayout()
        scope_row.addWidget(QLabel("作用范围", self))
        self.scope = QComboBox(self)
        self.scope.addItem("选中的 %d 个" % selected_count, "selected")
        self.scope.addItem("当前列表 %d 个" % visible_count, "visible")
        self.scope.addItem("全部 %d 个" % total_count, "all")
        scope_row.addWidget(self.scope, 1)
        lay.addLayout(scope_row)

        self.preview = QLabel("输入查找内容后显示匹配数", self)
        self.preview.setObjectName("Hint")
        lay.addWidget(self.preview)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self)
        btns.button(QDialogButtonBox.StandardButton.Ok).setText("替换")
        btns.button(QDialogButtonBox.StandardButton.Ok).setObjectName("Primary")
        btns.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)

        self.find.textChanged.connect(self._update_preview)
        self.target.currentIndexChanged.connect(self._update_preview)
        self.regex.toggled.connect(self._update_preview)
        self.case.toggled.connect(self._update_preview)
        self._pool: list[Item] = []

    def setup(self, pool: list[Item]):
        self._pool = pool
        self._update_preview()

    def _regex(self):
        flags = 0 if self.case.isChecked() else re.IGNORECASE
        pattern = self.find.text()
        if not pattern:
            return None
        try:
            return re.compile(pattern if self.regex.isChecked() else re.escape(pattern), flags)
        except re.error:
            return None

    def _fields(self):
        idx = self.target.currentIndex()
        return ("name",) if idx == 0 else (("path",) if idx == 1 else ("name", "path"))

    def _update_preview(self):
        rx = self._regex()
        if rx is None:
            self.preview.setText("输入查找内容后显示匹配数")
            return
        n = 0
        for it in self._pool:
            if any(rx.search(it.get(f) or "") for f in self._fields()):
                n += 1
        self.preview.setText("将在 %d 个项目中匹配" % n)

    def params(self) -> dict:
        return {"pattern": self.find.text(), "replacement": self.replace.text(),
                "regex": self.regex.isChecked(), "case": self.case.isChecked(),
                "fields": self._fields(), "scope": self.scope.currentData()}


class ParityDialog(QDialog):
    def __init__(self, parent, total: int, selected: int):
        super().__init__(parent)
        self.setWindowTitle("隔行 / 步长选择")
        self.setMinimumWidth(430)
        self.total = total
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(12)
        lay.addWidget(QLabel("当前列表共 <b>%d</b> 个项目，已选 %d 个。" % (total, selected), self))
        row1 = QHBoxLayout()
        row1.addWidget(QLabel("每隔", self))
        self.step = QSpinBox(self)
        self.step.setRange(2, 99)
        self.step.setValue(2)
        row1.addWidget(self.step)
        row1.addWidget(QLabel("行取 1 行", self))
        row1.addStretch(1)
        lay.addLayout(row1)
        row2 = QHBoxLayout()
        row2.addWidget(QLabel("从第", self))
        self.offset = QSpinBox(self)
        self.offset.setRange(0, 98)
        self.offset.setValue(0)
        row2.addWidget(self.offset)
        row2.addWidget(QLabel("行开始（0 = 第一行）", self))
        row2.addStretch(1)
        lay.addLayout(row2)
        mode = QHBoxLayout()
        self.replace_mode = QRadioButton("替换当前选择", self)
        self.replace_mode.setChecked(True)
        self.append_mode = QRadioButton("追加到当前选择", self)
        mode.addWidget(self.replace_mode)
        mode.addWidget(self.append_mode)
        mode.addStretch(1)
        lay.addLayout(mode)
        self.preview = QLabel("", self)
        self.preview.setObjectName("Hint")
        lay.addWidget(self.preview)
        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self)
        btns.button(QDialogButtonBox.StandardButton.Ok).setText("选择")
        btns.button(QDialogButtonBox.StandardButton.Ok).setObjectName("Primary")
        btns.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)
        self.step.valueChanged.connect(self._preview)
        self.offset.valueChanged.connect(self._preview)
        self._preview()

    def _preview(self):
        step, off = self.step.value(), self.offset.value()
        rows = [i for i in range(self.total) if i >= off and (i - off) % step == 0]
        self.preview.setText("将选中 %d 个（第 %s 行…）" % (
            len(rows), "、".join(str(r + 1) for r in rows[:6]) + ("…" if len(rows) > 6 else "")))
        self.offset.setMaximum(max(0, self.total - 1))

    def params(self) -> dict:
        return {"step": self.step.value(), "offset": self.offset.value(),
                "append": self.append_mode.isChecked()}


class CandidateDialog(QDialog):
    def __init__(self, parent, candidates: list[tuple[str, str, int]]):
        super().__init__(parent)
        self.setWindowTitle("选择要打开的注册表")
        self.setMinimumWidth(620)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(10)
        lay.addWidget(QLabel("多个 pak 中都含有注册表，请选择一份：", self))
        self.list = QListWidget(self)
        self.list.setMinimumHeight(px(240))
        for pak, member, size in candidates:
            item = QListWidgetItem("%s\n%s  ·  %s" % (os.path.basename(pak), member, human_size(size)))
            item.setData(Qt.ItemDataRole.UserRole, (pak, member))
            self.list.addItem(item)
        self.list.setCurrentRow(0)
        self.list.itemDoubleClicked.connect(lambda _i: self.accept())
        lay.addWidget(self.list)
        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self)
        btns.button(QDialogButtonBox.StandardButton.Ok).setText("打开")
        btns.button(QDialogButtonBox.StandardButton.Ok).setObjectName("Primary")
        btns.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)

    def selected(self):
        item = self.list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None


class ShortcutsDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("快捷键")
        self.resize(560, 560)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 14)
        browser = QTextBrowser(self)
        rows = [
            ("选择", [
                ("单击 / Ctrl+单击 / Shift+单击", "单选 / 增减 / 连续选择"),
                ("直接拖动行", "在当前排序上调整二次顺序"),
                ("Ctrl+拖动 / 空白处拖动", "框选多行"),
                ("Ctrl+A", "全选当前列表"),
                ("Ctrl+Shift+I", "反选"),
                ("Esc", "清除选择"),
                ("Ctrl+Alt+O / Ctrl+Alt+E", "选奇数行 / 偶数行"),
            ]),
            ("编辑", [
                ("F2 / 双击单元格", "编辑字段"),
                ("Delete", "删除所选"),
                ("Insert", "新增记录"),
                ("Ctrl+D", "复制所选"),
                ("Ctrl+Z / Ctrl+Y", "撤销 / 重做"),
                ("Ctrl+H", "查找替换"),
                ("Ctrl+Shift+E", "批量修改字段"),
            ]),
            ("视图与文件", [
                ("Ctrl+F", "搜索"),
                ("Ctrl+R / F5", "重新加载 / 校验"),
                ("Ctrl+O", "选择 Data 目录"),
                ("Ctrl+S / Ctrl+Shift+S", "保存 XML / 另存为"),
                ("Ctrl+Shift+W", "写回 pak"),
                ("拖拽 .pak / .xml 到窗口", "直接打开"),
            ]),
        ]
        html = ["<style>body{font-family:'Microsoft YaHei UI';font-size:13px;color:#333}"
                "h3{font-size:13px;margin:16px 0 6px}table{border-collapse:collapse;width:100%}"
                "td{padding:5px 8px;border-bottom:1px solid #e8e8e8}td.k{font-family:Consolas;white-space:nowrap;color:#444}</style>"]
        for title, items in rows:
            html.append("<h3>%s</h3><table>" % title)
            for k, v in items:
                html.append("<tr><td class='k'>%s</td><td>%s</td></tr>" % (k, v))
            html.append("</table>")
        browser.setHtml("".join(html))
        lay.addWidget(browser)
        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        btns.button(QDialogButtonBox.StandardButton.Close).setText("关闭")
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)


class PakTreeWidget(QTreeWidget):
    """压缩包文件树：支持从资源管理器拖入、拖出后交给系统复制。"""

    droppedPaths = Signal(list, str)

    def __init__(self, owner, parent=None):
        super().__init__(parent)
        self.owner = owner
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.setDefaultDropAction(Qt.DropAction.CopyAction)
        self.setDropIndicatorShown(True)
        self._drop_line_y = -1
        self._drop_into_item = None

    @staticmethod
    def _local_paths(mime):
        if mime is None:
            return []
        return [u.toLocalFile() for u in mime.urls() if u.isLocalFile()]

    def _last_visible_item(self):
        """返回当前展开状态下最后一个可见条目。"""
        if not self.topLevelItemCount():
            return None

        def descend(item):
            while item.childCount() and item.isExpanded():
                item = item.child(item.childCount() - 1)
            return item

        return descend(self.topLevelItem(self.topLevelItemCount() - 1))

    def _drop_target(self, pos):
        """返回 (目标目录, 目标行, 是否进入文件夹, 横线 y)。

        文件夹行只有中间区域表示“放进该文件夹”；行顶部/底部和文件行表示
        “放到当前目录的该位置”，这样蓝色横线显示在两行之间时就不会误进文件夹。
        """
        item = self.itemAt(pos)
        if item is None:
            return self.owner.current_dir if self.owner else "", None, False, None
        name = str(item.data(0, _PAK_NAME_ROLE) or "").rstrip("/")
        rect = self.visualItemRect(item)
        if not name or rect.height() <= 0:
            return self.owner.current_dir if self.owner else "", item, False, rect.bottom() + 1
        frac = (pos.y() - rect.top()) / float(max(1, rect.height()))
        if bool(item.data(0, _PAK_IS_DIR_ROLE)) and 0.28 <= frac <= 0.72:
            return name, item, True, None
        boundary = rect.top() if frac < 0.5 else rect.bottom() + 1
        return (self.owner.current_dir if self.owner else ""), item, False, boundary

    def drop_dir_at(self, pos) -> str:
        return self._drop_target(pos)[0]

    def _update_drop_line(self, pos):
        """拖拽导入时显示落点：行间画横线，文件夹中央高亮表示进入。"""
        dest, item, into, boundary = self._drop_target(pos)
        del dest
        self._drop_into_item = item if into else None
        if into:
            self._drop_line_y = -1
        elif boundary is None:
            self._drop_line_y = -1
        else:
            last = self._last_visible_item()
            if item is None and last is not None:
                boundary = self.visualItemRect(last).bottom() + 1
            self._drop_line_y = max(0, min(boundary, self.viewport().height() - 1))
        self.viewport().update()

    def _clear_drop_line(self):
        self._drop_line_y = -1
        self._drop_into_item = None
        self.viewport().update()

    def paintEvent(self, event):
        super().paintEvent(event)
        color = "#2f7cf6"
        try:
            color = self.owner.theme.get("accent", color)
        except Exception:
            pass
        painter = QPainter(self.viewport())
        if self._drop_into_item is not None:
            rect = self.visualItemRect(self._drop_into_item).adjusted(1, 1, -1, -1)
            fill = QColor(color)
            fill.setAlpha(40)
            painter.fillRect(rect, fill)
            painter.setPen(QPen(QColor(color), max(2, px(2))))
            painter.drawRect(rect)
            painter.end()
            return
        if self._drop_line_y < 0:
            painter.end()
            return
        painter.setPen(QPen(QColor(color), max(2, px(2))))
        painter.drawLine(0, self._drop_line_y, self.viewport().width(),
                         self._drop_line_y)
        painter.end()

    def startDrag(self, supported_actions):
        if self.owner is not None:
            self.owner.drag_out_selected()

    def dragEnterEvent(self, event):
        mime = event.mimeData()
        if mime.hasFormat(_PAK_DRAG_MIME) or not self._local_paths(mime):
            self._clear_drop_line()
            event.ignore()
            return
        self._update_drop_line(event.position().toPoint())
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()

    def dragMoveEvent(self, event):
        mime = event.mimeData()
        if mime.hasFormat(_PAK_DRAG_MIME) or not self._local_paths(mime):
            self._clear_drop_line()
            event.ignore()
            return
        self._update_drop_line(event.position().toPoint())
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()

    def dragLeaveEvent(self, event):
        self._clear_drop_line()
        event.accept()

    def dropEvent(self, event):
        mime = event.mimeData()
        if mime.hasFormat(_PAK_DRAG_MIME):
            self._clear_drop_line()
            event.ignore()
            return
        paths = self._local_paths(mime)
        if not paths:
            self._clear_drop_line()
            event.ignore()
            return
        dest = self.owner.drop_dir_at(event.position().toPoint()) if self.owner else ""
        self._clear_drop_line()
        self.droppedPaths.emit(paths, dest)
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()


def _find_unit_xml(folder: str):
    """在导入文件夹里找单位定义 XML，读取 <KeyName>/<StatsType>。

    跳过 .bak、modobjects.xml 和解析失败的 XML；优先使用文件夹根目录的 XML。
    返回注册候选 dict，找不到可用 XML 时返回 None。
    """
    folder = os.path.abspath(folder)
    if not os.path.isdir(folder):
        return None
    xml_files = []
    for cur, dirs, files in os.walk(folder):
        dirs[:] = sorted((d for d in dirs if not d.startswith(".")), key=str.casefold)
        depth = 0 if os.path.normcase(cur) == os.path.normcase(folder) else \
            os.path.relpath(cur, folder).count(os.sep) + 1
        for name in sorted(files, key=str.casefold):
            low = name.lower()
            if not low.endswith(".xml") or low == "modobjects.xml":
                continue
            xml_files.append((depth, os.path.join(cur, name)))
    xml_files.sort(key=lambda item: (item[0], item[1].casefold()))
    has_mod = False
    for _cur, _dirs, files in os.walk(folder):
        if any(f.lower().endswith(".mod") for f in files):
            has_mod = True
            break
    for _depth, xml_path in xml_files:
        try:
            root = ET.parse(xml_path).getroot()
        except Exception:  # noqa: BLE001 - 损坏/非单位 XML 直接跳过
            continue
        key_name = ""
        stats_type = ""
        for el in root.iter():
            tag = str(el.tag).rsplit("}", 1)[-1].lower()
            text = (el.text or "").strip()
            if tag == "keyname" and text and not key_name:
                key_name = text
            elif tag == "statstype" and text and not stats_type:
                stats_type = text
        if not key_name:
            continue
        low_stats = stats_type.casefold()
        if any(x in low_stats for x in ("mech", "tank", "armor", "armour",
                                        "artillery", "spg", "vehicle", "car")):
            kind = "mesh"
        elif any(x in low_stats for x in ("inf", "human", "soldier", "man")):
            kind = "sprite"
        else:
            kind = "mesh" if has_mod else "sprite"
        return {
            "name": key_name,
            "type": kind,
            "game_type": "unit",
            "path": "",  # 由 import_paths 按目标 pak 目录补齐
            "xml": xml_path,
            "source": folder,
        }
    return None


def _collect_auto_register_entries(paths, dest_dir: str):
    """收集本次导入中可自动注册的单位（每个导入文件夹最多一个）。

    只有导入的是文件夹、且文件夹内存在有效单位 XML 时才返回候选。
    """
    out = []
    for raw in paths or []:
        try:
            src = os.path.abspath(str(raw))
        except Exception:
            continue
        if not os.path.isdir(src):
            continue
        candidate = _find_unit_xml(src)
        if not candidate:
            continue
        try:
            arc = _join_archive_path(dest_dir, os.path.basename(os.path.normpath(src)))
        except ValueError:
            continue
        if not arc:
            continue
        candidate["path"] = arc.replace("/", "\\")
        out.append(candidate)
    return out


class PakBrowserWindow(QMainWindow):
    """独立的 pak / zip 内容浏览窗口。"""

    archiveModified = Signal(str)
    autoRegisterRequested = Signal(list)

    pathChanged = Signal(str)
    closeRequested = Signal()

    def __init__(self, path: str, theme: dict, parent=None, embedded: bool = False,
                 sort_mode: str = "archive",
                 record_counts: Optional[dict[str, int]] = None):
        super().__init__(parent)
        self.embedded = bool(embedded)
        self.path = os.path.abspath(path)
        self.theme = theme
        self.dir_sort_mode = (sort_mode if sort_mode in NAV_DIR_SORT_LABELS
                              else "archive")
        self.record_counts = dict(record_counts or {})
        self._children: dict[str, dict[str, Optional[zipfile.ZipInfo]]] = {"": {}}
        self._dir_sizes: dict[str, tuple[int, int]] = {"": (0, 0)}
        self._dir_dates: dict[str, tuple[int, ...]] = {}
        self._dir_counts: dict[str, int] = {"": 0}
        self._entry_order: dict[str, int] = {}
        self._order_seq = 0
        self.current_dir = ""
        self._file_count = 0
        self._extract_worker = None
        self._extract_progress = None
        self._copy_worker = None
        self._copy_progress = None
        self._copy_prefixes: list[str] = []
        self._edit_worker = None
        self._edit_progress = None
        self._edit_active = False
        self._edit_action = ""
        self._import_worker = None
        self._import_progress = None
        self._import_target = ""
        self._import_active = False
        self._pending_registrations = []
        self._preparing_drag = False
        self.setAcceptDrops(True)
        if not self.embedded:
            self.setWindowTitle("%s — 压缩包" % os.path.basename(self.path))
            self.setWindowIcon(QIcon(app_logo(px(32))))
            self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
            self.resize(px(1100), px(740))
            self.setMinimumSize(px(760), px(500))

        root = QWidget(self)
        rl = QVBoxLayout(root)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(0)

        head = QWidget(root)
        head.setObjectName("CommandBar")
        head.setFixedHeight(px(44))
        hl = QHBoxLayout(head)
        hl.setContentsMargins(10, 3, 10, 3)
        hl.setSpacing(7)
        logo = QLabel(head)
        logo.setPixmap(icon("archive", self.theme["accent"], 20).pixmap(px(20), px(20)))
        hl.addWidget(logo)
        title = QLabel(os.path.basename(self.path), head)
        f = title.font()
        f.setPixelSize(px(14))
        f.setWeight(QFont.Weight.DemiBold)
        title.setFont(f)
        title.setToolTip(self.path)
        title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        hl.addWidget(title, 1)
        self.meta = QLabel("", head)
        self.meta.setObjectName("Hint")
        hl.addWidget(self.meta)
        self.btn_close = QToolButton(head)
        self.btn_close.setObjectName("IconBtn")
        self.btn_close.setIcon(icon("x", self.theme["muted"], 14))
        self.btn_close.setToolTip("关闭压缩包窗口")
        if self.embedded:
            self.btn_close.hide()
            self.btn_close.clicked.connect(self.closeRequested.emit)
        else:
            self.btn_close.clicked.connect(self.close)
        hl.addWidget(self.btn_close)
        rl.addWidget(head)
        self.head = head
        if self.embedded:
            head.hide()

        actions = QWidget(root)
        actions.setObjectName("CommandBar")
        actions.setFixedHeight(px(42))
        al = QHBoxLayout(actions)
        al.setContentsMargins(10, 2, 10, 3)
        al.setSpacing(6)
        self.btn_up = QToolButton(actions)
        self.btn_up.setObjectName("IconBtn")
        self.btn_up.setIcon(icon("arrow-up", self.theme["muted"], 16))
        self.btn_up.setToolTip("上一级")
        self.btn_up.clicked.connect(self._go_up)
        al.addWidget(self.btn_up)
        self.search = QLineEdit(actions)
        self.search.setObjectName("Search")
        self.search.setPlaceholderText("搜索当前文件夹")
        self.search.setMinimumWidth(px(180))
        self.search.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.search.textChanged.connect(self._filter_tree)
        al.addWidget(self.search, 1)
        self.btn_copy_files = QToolButton(actions)
        self.btn_copy_files.setObjectName("IconBtn")
        self.btn_copy_files.setIcon(icon("copy", self.theme["muted"], 16))
        self.btn_copy_files.setToolTip("复制所选到剪贴板（Ctrl+C）")
        self.btn_copy_files.clicked.connect(self.copy_selected)
        al.addWidget(self.btn_copy_files)
        self.btn_import = QToolButton(actions)
        self.btn_import.setObjectName("Cmd")
        self.btn_import.setText("导入")
        self.btn_import.setIcon(icon("plus", self.theme["dim"], 16))
        self.btn_import.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.btn_import.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        import_menu = QMenu(self.btn_import)
        import_menu.addAction("导入文件…", self.import_files)
        import_menu.addAction("导入文件夹…", self.import_folder)
        self.btn_import.setMenu(import_menu)
        self.btn_import.setToolTip("导入文件或文件夹；也可以直接从资源管理器拖入")
        al.addWidget(self.btn_import)
        self.chk_auto_register = QCheckBox("自动注册", actions)
        self.chk_auto_register.setToolTip(
            "导入文件夹时，如果文件夹内包含单位 XML，"
            "自动把 <KeyName> 注册到当前打开的 modobjects.xml；重名时会提示")
        al.addWidget(self.chk_auto_register)
        self.btn_open = QPushButton("打开文件", actions)
        self.btn_open.setToolTip("解压到临时目录并用默认程序打开")
        self.btn_open.clicked.connect(self._open_selected)
        al.addWidget(self.btn_open)
        self.btn_extract_sel = QPushButton("解压所选…", actions)
        self.btn_extract_sel.clicked.connect(lambda: self._extract(False))
        al.addWidget(self.btn_extract_sel)
        self.btn_extract_all = QPushButton("解压全部…", actions)
        self.btn_extract_all.clicked.connect(lambda: self._extract(True))
        al.addWidget(self.btn_extract_all)
        rl.addWidget(actions)

        path_bar = QWidget(root)
        pl = QHBoxLayout(path_bar)
        pl.setContentsMargins(14, 5, 14, 5)
        pl.setSpacing(6)
        self.path_label = QLabel(self.path, path_bar)
        self.path_label.setObjectName("Hint")
        self.path_label.setToolTip(self.path)
        self.path_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.path_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        pl.addWidget(self.path_label, 1)
        self.count_label = QLabel("", path_bar)
        self.count_label.setObjectName("Hint")
        pl.addWidget(self.count_label)
        rl.addWidget(path_bar)

        self.tree = PakTreeWidget(self, root)
        self.tree.setHeaderLabels(["名称", "大小", "压缩后", "修改时间"])
        self.tree.setRootIsDecorated(False)
        self.tree.setIndentation(0)
        self.tree.setItemsExpandable(False)
        self.tree.setExpandsOnDoubleClick(False)
        self.tree.setUniformRowHeights(True)
        self.tree.setAlternatingRowColors(True)
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.tree.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tree.setSortingEnabled(False)
        self.tree.setAnimated(False)
        self.tree.setToolTip("从资源管理器拖入文件或文件夹；把选中项拖到资源管理器即可解压复制")
        self.tree.droppedPaths.connect(self.import_paths)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.tree.header().setStretchLastSection(False)
        self.tree.setColumnWidth(1, px(128))
        self.tree.setColumnWidth(2, px(128))
        self.tree.setColumnWidth(3, px(220))
        self.tree.itemDoubleClicked.connect(self._on_item_double)
        self.tree.itemSelectionChanged.connect(self._update_buttons)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._tree_menu)
        act_copy = QAction("复制", self.tree)
        act_copy.setShortcut(QKeySequence("Ctrl+C"))
        act_copy.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        act_copy.triggered.connect(self.copy_selected)
        self.tree.addAction(act_copy)
        act_rename = QAction("重命名", self.tree)
        act_rename.setShortcut(QKeySequence("F2"))
        act_rename.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        act_rename.triggered.connect(self.rename_selected)
        self.tree.addAction(act_rename)
        act_delete = QAction("删除", self.tree)
        act_delete.setShortcut(QKeySequence("Delete"))
        act_delete.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        act_delete.triggered.connect(self.delete_selected)
        self.tree.addAction(act_delete)
        rl.addWidget(self.tree, 1)

        self.status = QStatusBar(self)
        self.status.showMessage("就绪 · 可拖入文件/文件夹，也可把选中项拖到资源管理器")
        self.setStatusBar(self.status)
        self.setCentralWidget(root)

        self._load_archive()
        self._update_buttons()

    # -- 读取 / 当前文件夹 --------------------------------------------
    def _load_archive(self, keep_dir: bool = False):
        old_dir = self.current_dir if keep_dir else ""
        try:
            with zipfile.ZipFile(self.path) as z:
                infos = z.infolist()
        except Exception as exc:
            QMessageBox.critical(self, "无法打开压缩包",
                                 "无法读取：\n%s\n\n%s" % (self.path, exc))
            self._file_count = 0
            self.meta.setText("读取失败")
            self.count_label.setText("0 个文件")
            self.status.showMessage("读取失败")
            self._show_dir("")
            return
        self._build_index(infos)
        files = [i for i in infos if not i.is_dir()]
        total = sum(max(0, i.file_size) for i in files)
        self.meta.setText("%d 个文件 · %s" % (len(files), human_size(total)))
        self.count_label.setText("%d 个文件" % len(files))
        self._show_dir(old_dir if old_dir in self._children else "")

    def reload_archive(self, keep_dir: bool = True):
        """压缩包被其他标签页或本页修改后，重新读取目录。"""
        if self.is_busy():
            return
        self._load_archive(keep_dir=keep_dir)

    def set_dir_sort_mode(self, mode: str):
        """同步主窗口“文件夹排序”设置，仅重排当前可见层。"""
        if mode not in NAV_DIR_SORT_LABELS or mode == self.dir_sort_mode:
            return
        self.dir_sort_mode = mode
        search = self.search.text()
        self._show_dir(self.current_dir)
        if search:
            self._filter_tree(search)

    def _build_index(self, infos):
        """建立“目录 -> 子项”索引，浏览时只显示当前一层。"""
        self._children = {"": {}}
        self._dir_sizes = {"": (0, 0)}
        self._dir_dates = {}
        self._dir_counts = {"": 0}
        self._entry_order = {"": 0}
        self._order_seq = 1
        self._file_count = 0

        def note_order(full):
            if full not in self._entry_order:
                self._entry_order[full] = self._order_seq
                self._order_seq += 1

        def ensure_dir(path):
            path = (path or "").strip("/")
            if not path or path in self._children:
                return
            parent, name = path.rpartition("/")[0], path.rpartition("/")[2]
            ensure_dir(parent)
            self._children.setdefault(parent, {})[name] = None
            self._children.setdefault(path, {})
            self._dir_sizes.setdefault(path, (0, 0))
            note_order(path)

        for zi in infos:
            raw = zi.filename.replace("\\", "/")
            if raw.endswith("/"):
                ensure_dir(raw.rstrip("/"))
                continue
            parts = [p for p in raw.split("/") if p and p not in (".", "..")]
            if not parts:
                continue
            parent = "/".join(parts[:-1])
            ensure_dir(parent)
            full = "/".join(parts)
            self._children.setdefault(parent, {})[parts[-1]] = zi
            note_order(full)
            self._file_count += 1

            accum = ""
            dt = self._zip_datetime(zi)
            for part in parts[:-1]:
                accum = part if not accum else accum + "/" + part
                size, comp = self._dir_sizes.get(accum, (0, 0))
                self._dir_sizes[accum] = (size + max(0, zi.file_size),
                                          comp + max(0, zi.compress_size))
                self._dir_counts[accum] = self._dir_counts.get(accum, 0) + 1
                if dt and (accum not in self._dir_dates or dt > self._dir_dates[accum]):
                    self._dir_dates[accum] = dt

    def _sort_children(self, path, children):
        """按主窗口“文件夹排序”设置排列当前 ZIP 层；目录始终排在文件前。"""
        mode = self.dir_sort_mode
        dirs = [(name, info) for name, info in children.items() if info is None]
        files = [(name, info) for name, info in children.items() if info is not None]

        def full_name(name):
            return name if not path else path + "/" + name

        def name_key(kv):
            return (natural_sort_key(kv[0]), kv[0])

        def archive_key(kv):
            return (self._entry_order.get(full_name(kv[0]), 10 ** 9),
                    natural_sort_key(kv[0]), kv[0])

        def dir_weight(name):
            full = full_name(name)
            if full.casefold() in self.record_counts:
                return self.record_counts[full.casefold()]
            return self._dir_counts.get(full, 0)

        if mode == "name_desc":
            dirs.sort(key=name_key, reverse=True)
            files.sort(key=name_key, reverse=True)
        elif mode == "archive":
            dirs.sort(key=archive_key)
            files.sort(key=archive_key)
        elif mode in ("count_desc", "count_asc"):
            if mode == "count_desc":
                dirs.sort(key=lambda kv: (-dir_weight(kv[0]),
                                          natural_sort_key(kv[0])))
            else:
                dirs.sort(key=lambda kv: (dir_weight(kv[0]),
                                          natural_sort_key(kv[0])))
            files.sort(key=name_key)
        else:
            dirs.sort(key=name_key)
            files.sort(key=name_key)
        return dirs + files

    def _show_dir(self, path):
        path = (path or "").strip("/")
        if path not in self._children:
            path = ""
        self.current_dir = path
        self.tree.clear()
        children = self._children.get(path, {})
        for name, info in self._sort_children(path, children):
            full = name if not path else path + "/" + name
            is_dir = info is None
            if is_dir:
                size, comp = self._dir_sizes.get(full, (0, 0))
                dt = self._dir_dates.get(full)
            else:
                size, comp = max(0, info.file_size), max(0, info.compress_size)
                dt = self._zip_datetime(info)
            item = QTreeWidgetItem(self.tree, [
                name,
                human_size(size),
                human_size(comp),
                self._format_zip_time(dt) if dt else "",
            ])
            item.setIcon(0, icon("folder" if is_dir else self._entry_icon(name),
                                 self.theme["accent"] if is_dir else self.theme["dim"], 16))
            item.setData(0, _PAK_NAME_ROLE, full + "/" if is_dir else full)
            item.setData(0, _PAK_IS_DIR_ROLE, is_dir)
            item.setData(0, _PAK_SIZE_ROLE, size)
            item.setData(0, _PAK_COMP_ROLE, comp)
            item.setToolTip(0, full)

        self.btn_up.setEnabled(bool(path))
        display = os.path.basename(self.path)
        if path:
            display += os.sep + path.replace("/", os.sep)
        full = self.path if not path else os.path.join(self.path, *path.split("/"))
        self.path_label.setText(display)
        self.path_label.setToolTip(full)
        self._update_buttons()
        self.tree.scrollToTop()
        self.pathChanged.emit(self.path)

    def _enter_dir(self, path):
        path = (path or "").replace("\\", "/").strip("/")
        if path not in self._children:
            return
        if self.search.text():
            self.search.blockSignals(True)
            self.search.clear()
            self.search.blockSignals(False)
        self._show_dir(path)
        self.status.showMessage("当前文件夹：%s" % (path or "压缩包根目录"))

    def _go_up(self):
        if not self.current_dir:
            return
        self._enter_dir(self.current_dir.rpartition("/")[0])

    def _match_child_name(self, parent: str, name: str):
        target = (name or "").casefold()
        for child in self._children.get(parent, {}):
            if child.casefold() == target:
                return child
        return None

    def locate_member(self, member: str) -> bool:
        """定位到 pak 内部条目：进入父文件夹并选中目标。"""
        raw = (member or "").replace("\\", "/").strip()
        if not raw:
            return False
        target = raw.rstrip("/")
        if not target:
            self._enter_dir("")
            return True
        want_dir = raw.endswith("/")

        # pak 内可能同时存在仅大小写不同的目录；不能只按第一层逐级猜，
        # 先在整个索引里找完整路径的大小写无关匹配。
        matches = []
        for parent, children in self._children.items():
            for name in children:
                full = name if not parent else parent + "/" + name
                if full.casefold() == target.casefold():
                    matches.append((full in self._children, parent, name, full))
        if not matches:
            self.status.showMessage("压缩包中未找到：%s" % raw)
            return False
        matches.sort(key=lambda m: (m[0] != want_dir, len(m[3])))
        is_dir, parent, _name, full = matches[0]
        self._enter_dir(parent)
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            role = str(item.data(0, _PAK_NAME_ROLE) or "").rstrip("/")
            if role.casefold() == full.casefold():
                self.tree.clearSelection()
                self.tree.setCurrentItem(item)
                item.setSelected(True)
                self.tree.setFocus()
                self.tree.scrollToItem(item, QAbstractItemView.ScrollHint.PositionAtCenter)
                self.status.showMessage("已定位：%s" % (full + "/" if is_dir else full))
                return True
        return False

    def is_busy(self) -> bool:
        return ((self._extract_worker is not None and self._extract_worker.isRunning())
                or (self._copy_worker is not None and self._copy_worker.isRunning())
                or (self._edit_worker is not None and self._edit_worker.isRunning())
                or (self._import_worker is not None and self._import_worker.isRunning()))

    def can_close(self) -> bool:
        if self.is_busy():
            QMessageBox.information(self, "正在处理", "请等待当前解压/复制/导入/修改任务完成后再关闭。")
            return False
        return True

    @staticmethod
    def _zip_datetime(zi):
        try:
            dt = tuple(int(x) for x in zi.date_time[:5])
        except Exception:
            return ()
        if dt[0] >= 1980 and 1 <= dt[1] <= 12 and 1 <= dt[2] <= 31:
            return dt
        return ()

    @staticmethod
    def _format_zip_time(dt):
        if not dt:
            return ""
        return "%04d-%02d-%02d %02d:%02d" % tuple(dt)

    @staticmethod
    def _zip_time(zi):
        return PakBrowserWindow._format_zip_time(PakBrowserWindow._zip_datetime(zi))

    @staticmethod
    def _entry_icon(name):
        ext = os.path.splitext(name.lower())[1]
        if ext in (".png", ".jpg", ".jpeg", ".bmp", ".gif", ".tga", ".dds"):
            return "image"
        if ext in (".wav", ".ogg", ".mp3", ".wma"):
            return "file"
        if ext in (".xml", ".txt", ".ini", ".json", ".lua"):
            return "file"
        if ext in (".mesh", ".msh"):
            return "cube"
        return "file"

    # -- 搜索 / 选择 --------------------------------------------------
    def _filter_tree(self, text):
        query = (text or "").strip().lower()

        def walk(item):
            name = (item.text(0) or "").lower()
            full = str(item.data(0, _PAK_NAME_ROLE) or "").lower()
            own = not query or query in name or query in full
            child = False
            for i in range(item.childCount()):
                if walk(item.child(i)):
                    child = True
            show = own or child
            item.setHidden(not show)
            if query and show and item.data(0, _PAK_IS_DIR_ROLE):
                item.setExpanded(True)
            return show

        for i in range(self.tree.topLevelItemCount()):
            walk(self.tree.topLevelItem(i))

    def _update_buttons(self):
        items = self.tree.selectedItems()
        has_sel = bool(items)
        is_file = any(not bool(it.data(0, _PAK_IS_DIR_ROLE)) for it in items)
        self.btn_extract_sel.setEnabled(has_sel)
        self.btn_open.setEnabled(is_file)
        self.btn_copy_files.setEnabled(has_sel)

    def _selected_members(self):
        out = []
        for item in self.tree.selectedItems():
            name = str(item.data(0, _PAK_NAME_ROLE) or "").rstrip("/")
            if name:
                out.append((name, bool(item.data(0, _PAK_IS_DIR_ROLE))))
        return out

    def _selected_prefixes(self):
        return [name for name, _is_dir in self._selected_members()]

    # -- 导入 / 拖入 ---------------------------------------------------
    def drop_dir_at(self, pos) -> str:
        """拖放目标：文件夹中央进入该文件夹；行间落点留在当前目录。"""
        return self.tree.drop_dir_at(pos)

    def import_files(self):
        start = os.path.dirname(self.path)
        paths, _ = QFileDialog.getOpenFileNames(
            self, "导入文件到压缩包", start, "所有文件 (*.*)")
        if paths:
            self.import_paths(paths, self._import_context_dir())

    def import_folder(self):
        start = os.path.dirname(self.path)
        folder = QFileDialog.getExistingDirectory(self, "导入文件夹到压缩包", start)
        if folder:
            self.import_paths([folder], self._import_context_dir())

    def _import_context_dir(self):
        items = self.tree.selectedItems()
        if len(items) == 1 and items[0].data(0, _PAK_IS_DIR_ROLE):
            return str(items[0].data(0, _PAK_NAME_ROLE) or "").rstrip("/")
        return self.current_dir

    def import_paths(self, paths, dest_dir: str = ""):
        """把资源管理器中的文件/文件夹写入当前 pak。"""
        if self.is_busy():
            self.status.showMessage("请等待当前任务完成后再导入")
            return
        dest = (dest_dir or "").replace("\\", "/").strip("/")
        auto_regs = []
        if getattr(self, "chk_auto_register", None) is not None \
                and self.chk_auto_register.isChecked():
            auto_regs = _collect_auto_register_entries(paths, dest)
        self._pending_registrations = auto_regs
        entries, errors = _collect_import_entries(paths, dest, exclude=self.path)
        if errors:
            QMessageBox.warning(self, "部分项目未导入",
                                "\n".join(errors[:10]) +
                                ("\n…" if len(errors) > 10 else ""))
        if not entries:
            self._pending_registrations = []
            self.status.showMessage("没有可导入的文件")
            return

        try:
            existing, old_dirs = self._archive_entries_and_dirs()
        except Exception as exc:  # noqa: BLE001
            self._pending_registrations = []
            QMessageBox.warning(self, "无法读取压缩包", str(exc))
            return

        conflict_arcs = []
        conflicts = {}
        for entry in entries:
            hit, prefix = _pak_import_conflict(
                entry[1], entry[2], existing, old_dirs)
            if hit or prefix:
                conflict_arcs.append(entry[1])
                conflicts[entry[1]] = (hit, prefix)
        if conflict_arcs:
            box = QMessageBox(self)
            box.setWindowTitle("导入：条目已存在")
            box.setText("压缩包中已有 %d 个同名或路径冲突的条目。" % len(conflict_arcs))
            preview = "\n".join("· " + x for x in sorted(conflict_arcs)[:8])
            if len(conflict_arcs) > 8:
                preview += "\n… 另有 %d 个" % (len(conflict_arcs) - 8)
            box.setInformativeText(
                "覆盖后会用新文件替换旧条目；选择“跳过”只导入不冲突的文件。\n\n" + preview)
            box.setStandardButtons(QMessageBox.StandardButton.Yes
                                   | QMessageBox.StandardButton.No
                                   | QMessageBox.StandardButton.Cancel)
            box.button(QMessageBox.StandardButton.Yes).setText("覆盖")
            box.button(QMessageBox.StandardButton.No).setText("跳过")
            box.button(QMessageBox.StandardButton.Cancel).setText("取消")
            ret = box.exec()
            if ret == QMessageBox.StandardButton.Cancel:
                self._pending_registrations = []
                return
            if ret != QMessageBox.StandardButton.Yes:
                entries = [e for e in entries if not conflicts.get(e[1])]
                if not entries:
                    self._pending_registrations = []
                    self.status.showMessage("已取消导入")
                    return

        remove_names = set()
        remove_prefixes = set()
        if conflict_arcs:
            for arc in conflict_arcs:
                hit, prefix = conflicts.get(arc, (set(), None))
                remove_names.update(hit)
                if prefix:
                    remove_prefixes.add(prefix)
            # “跳过”时只保留不冲突条目，不应删除旧条目。
            if ret != QMessageBox.StandardButton.Yes:
                remove_names.clear()
                remove_prefixes.clear()

        self._start_import(entries, remove_names, remove_prefixes, dest)

    def _archive_entries_and_dirs(self):
        existing = {}
        with zipfile.ZipFile(self.path) as z:
            for zi in z.infolist():
                name = (zi.filename or "").replace("\\", "/").rstrip("/")
                if not name:
                    continue
                is_dir = bool(zi.is_dir())
                if name in existing:
                    existing[name] = bool(existing[name] and is_dir)
                else:
                    existing[name] = is_dir
        old_dirs = set()
        for name, is_dir in existing.items():
            parts = name.split("/")
            for i in range(1, len(parts)):
                old_dirs.add("/".join(parts[:i]))
            if is_dir:
                old_dirs.add(name)
        return existing, old_dirs

    def _start_import(self, entries, remove_names, remove_prefixes, dest):
        self._import_target = dest
        self._import_active = True
        self._import_rebuild = True
        self._import_progress = QProgressDialog(
            "正在准备导入…", "取消", 0, 100, self)
        self._import_progress.setWindowTitle("导入到压缩包")
        self._import_progress.setWindowModality(Qt.WindowModality.WindowModal)
        self._import_progress.setMinimumDuration(0)
        worker = PakImportWorker(
            self.path, entries, remove_names, remove_prefixes, self)
        self._import_rebuild = worker.rebuild
        self._import_worker = worker
        worker.progress.connect(self._on_import_progress)
        worker.done.connect(self._on_import_done)
        worker.failed.connect(self._on_import_failed)
        worker.cancelled.connect(self._on_import_cancelled)
        worker.finished.connect(worker.deleteLater)
        self._import_progress.canceled.connect(worker.cancel)
        worker.start()

    def _on_import_progress(self, done, total, name):
        dlg = self._import_progress
        if not self._import_active or dlg is None:
            return
        if total > 0:
            dlg.setMaximum(total)
        dlg.setValue(done)
        rebuild = bool(getattr(self._import_worker, "rebuild", self._import_rebuild))
        if name in ("复制原压缩包", "备份原压缩包"):
            dlg.setLabelText(name)
        else:
            stage = "正在重建压缩包" if rebuild else "正在追加新文件"
            dlg.setLabelText(
                "%s %d / %d\n%s" % (stage, done, total, name))

    def _on_import_done(self, added, removed, backup):
        self._import_active = False
        was_rebuild = bool(getattr(self, "_import_rebuild", True))
        if self._import_progress is not None:
            self._import_progress.close()
            self._import_progress = None
        self._import_worker = None
        target = self._import_target
        self._import_target = ""
        pending_regs = self._pending_registrations
        self._pending_registrations = []
        self._load_archive(keep_dir=True)
        if target in self._children:
            self._enter_dir(target)
        self.archiveModified.emit(self.path)
        if pending_regs:
            self.autoRegisterRequested.emit(pending_regs)
        if was_rebuild:
            msg = "已导入 %d 项（重建压缩包）" % added
        else:
            msg = "已追加 %d 项" % added
        if removed:
            msg += "，替换 %d 项" % removed
        if backup:
            msg += " · 原包备份：%s" % os.path.basename(backup)
        self.status.showMessage(msg)

    def _on_import_failed(self, message):
        self._import_active = False
        if self._import_progress is not None:
            self._import_progress.close()
            self._import_progress = None
        self._import_worker = None
        self._pending_registrations = []
        QMessageBox.warning(self, "导入失败", message)

    def _on_import_cancelled(self):
        self._import_active = False
        if self._import_progress is not None:
            self._import_progress.close()
            self._import_progress = None
        self._import_worker = None
        self._pending_registrations = []
        self.status.showMessage("已取消导入，压缩包未修改")

    # -- 拖出到资源管理器 ---------------------------------------------
    def drag_out_selected(self):
        """把选中条目解压到临时目录，再交给系统拖放复制。"""
        if self.is_busy() or self._preparing_drag:
            return
        members = self._selected_members()
        if not members:
            return
        self._preparing_drag = True
        temp_dir = tempfile.mkdtemp(prefix="ModObjects_drag_")
        try:
            def progress(done, total, name):
                if total and (done == 1 or done == total or done % max(1, total // 20) == 0):
                    self.status.showMessage(
                        "正在准备拖出 %d / %d…" % (done, total))
                    QApplication.processEvents()
                return True

            _extract_for_drag(self.path, temp_dir, members, progress)
            urls = []
            for name, _is_dir in members:
                try:
                    p = _safe_extract_path(temp_dir, name)
                except ValueError:
                    continue
                if os.path.isdir(p) and not os.listdir(p):
                    os.makedirs(p, exist_ok=True)
                if os.path.exists(p):
                    urls.append(QUrl.fromLocalFile(p))
            if not urls:
                self.status.showMessage("没有可拖出的文件")
                return
            mime = QMimeData()
            mime.setUrls(urls)
            mime.setData(_PAK_DRAG_MIME, b"1")
            drag = QDrag(self.tree)
            drag.setMimeData(mime)
            item = self.tree.currentItem()
            if item is not None:
                drag.setPixmap(item.icon(0).pixmap(px(36), px(36)))
            self.status.showMessage("拖出 %d 项到资源管理器…" % len(urls))
            action = drag.exec(Qt.DropAction.CopyAction)
            self.status.showMessage(
                "已拖出 %d 项" % len(urls) if action == Qt.DropAction.CopyAction
                else "已取消拖出（临时文件仍保留）")
        except Exception as exc:  # noqa: BLE001
            shutil.rmtree(temp_dir, ignore_errors=True)
            QMessageBox.warning(self, "无法拖出文件", str(exc))
        finally:
            self._preparing_drag = False

    def _tree_menu(self, pos):
        item = self.tree.itemAt(pos)
        if item is not None and not item.isSelected():
            self.tree.clearSelection()
            self.tree.setCurrentItem(item)
            item.setSelected(True)
        menu = QMenu(self)
        items = self.tree.selectedItems()
        menu.addAction("导入文件…", self.import_files)
        menu.addAction("导入文件夹…", self.import_folder)
        if items:
            menu.addSeparator()
            if any(it.data(0, _PAK_IS_DIR_ROLE) for it in items):
                menu.addAction("打开文件夹", self._open_selected_dir)
                menu.addAction("在新标签页打开文件夹", self.open_folder_in_new_tab)
            if any(not it.data(0, _PAK_IS_DIR_ROLE) for it in items):
                menu.addAction("打开文件", self._open_selected)
            menu.addSeparator()
            menu.addAction("复制", self.copy_selected)
            menu.addAction("复制路径", self._copy_selected_paths)
            menu.addAction("复制到…", self.copy_to_folder)
            menu.addAction("解压所选…", lambda: self._extract(False))
            menu.addSeparator()
            act_rename = menu.addAction("重命名…", self.rename_selected)
            act_rename.setEnabled(len(items) == 1)
            menu.addAction("删除", self.delete_selected)
            menu.addSeparator()
            menu.addAction("属性", self._show_selected_properties)
        menu.exec(self.tree.viewport().mapToGlobal(pos))

    def _open_selected_dir(self):
        item = self.tree.currentItem()
        if item is not None and item.data(0, _PAK_IS_DIR_ROLE):
            self._enter_dir(str(item.data(0, _PAK_NAME_ROLE) or ""))

    def open_folder_in_new_tab(self):
        item = self.tree.currentItem()
        if item is None or not item.data(0, _PAK_IS_DIR_ROLE):
            return
        folder = str(item.data(0, _PAK_NAME_ROLE) or "").rstrip("/")
        parent = self.parent()
        if hasattr(parent, "open_tab_at"):
            parent.open_tab_at(self.path, dir_path=folder)

    def _copy_selected_paths(self):
        items = self.tree.selectedItems()
        if not items:
            return
        lines = []
        for item in items:
            name = str(item.data(0, _PAK_NAME_ROLE) or "").rstrip("/")
            if name:
                lines.append(os.path.join(self.path, *name.split("/")))
        QApplication.clipboard().setText("\n".join(lines))
        self.status.showMessage("已复制 %d 条路径" % len(lines))

    def _show_selected_properties(self):
        item = self.tree.currentItem()
        if item is None:
            return
        name = str(item.data(0, _PAK_NAME_ROLE) or "").rstrip("/")
        is_dir = bool(item.data(0, _PAK_IS_DIR_ROLE))
        size = int(item.data(0, _PAK_SIZE_ROLE) or 0)
        comp = int(item.data(0, _PAK_COMP_ROLE) or 0)
        text = ("位置：%s\n类型：%s\n大小：%s\n压缩后：%s" %
                (os.path.join(self.path, *name.split("/")),
                 "文件夹" if is_dir else "文件", human_size(size), human_size(comp)))
        QMessageBox.information(self, "属性", text)

    def rename_selected(self):
        if self.is_busy():
            self.status.showMessage("请等待当前任务完成后再重命名")
            return
        items = self.tree.selectedItems()
        if len(items) != 1:
            self.status.showMessage("请选择一个文件或文件夹再重命名")
            return
        name = str(items[0].data(0, _PAK_NAME_ROLE) or "").rstrip("/")
        if not name:
            return
        old_base = name.rsplit("/", 1)[-1]
        text, ok = QInputDialog.getText(
            self, "重命名", "新名称：", text=old_base)
        if not ok:
            return
        new_base = text.strip()
        if not new_base or new_base in (".", ".."):
            QMessageBox.warning(self, "名称无效", "名称不能为空，也不能是 . 或 ..")
            return
        if "/" in new_base or "\\" in new_base:
            QMessageBox.warning(self, "名称无效", "名称不能包含路径分隔符。")
            return
        if new_base == old_base:
            return
        parent = name.rpartition("/")[0]
        new_name = (parent + "/" if parent else "") + new_base
        old_low = name.casefold()
        new_low = new_name.casefold()
        if new_low != old_low:
            try:
                existing, _dirs = self._archive_entries_and_dirs()
            except Exception as exc:  # noqa: BLE001
                QMessageBox.warning(self, "无法读取压缩包", str(exc))
                return
            low_keys = {key.casefold() for key in existing}
            conflict = new_low in low_keys
            conflict = conflict or any(k.startswith(new_low + "/") for k in low_keys)
            if conflict:
                QMessageBox.warning(
                    self, "名称已存在",
                    "压缩包中已经存在“%s”，请换一个名称。" % new_name)
                return
        self._start_edit(rename_from=name, rename_to=new_name, action="重命名")

    def delete_selected(self):
        if self.is_busy():
            self.status.showMessage("请等待当前任务完成后再删除")
            return
        items = self._selected_members()
        if not items:
            self.status.showMessage("请先选择文件或文件夹")
            return
        names = [name for name, _is_dir in items]
        preview = "\n".join("· " + n for n in names[:8])
        if len(names) > 8:
            preview += "\n… 另有 %d 项" % (len(names) - 8)
        box = QMessageBox(self)
        box.setWindowTitle("从压缩包删除")
        box.setText("确定从压缩包删除 %d 项？" % len(names))
        box.setInformativeText(
            "将重建压缩包并自动备份；此操作不会自动删除或修改 "
            "modobjects.xml 中的注册项。\n\n" + preview)
        box.setStandardButtons(QMessageBox.StandardButton.Yes
                               | QMessageBox.StandardButton.Cancel)
        box.button(QMessageBox.StandardButton.Yes).setText("删除")
        box.button(QMessageBox.StandardButton.Cancel).setText("取消")
        if box.exec() != QMessageBox.StandardButton.Yes:
            return
        self._start_edit(
            remove_names=set(names), remove_prefixes=set(names), action="删除")

    def _start_edit(self, remove_names=None, remove_prefixes=None,
                    rename_from="", rename_to="", action="修改"):
        if self.is_busy():
            self.status.showMessage("请等待当前任务完成后再修改压缩包")
            return
        self._edit_action = action
        self._edit_active = True
        self._edit_progress = QProgressDialog(
            "正在%s…" % action, "取消", 0, 100, self)
        self._edit_progress.setWindowTitle("%s压缩包内容" % action)
        self._edit_progress.setWindowModality(Qt.WindowModality.WindowModal)
        self._edit_progress.setMinimumDuration(0)
        worker = PakEditWorker(
            self.path, remove_names, remove_prefixes, rename_from, rename_to, self)
        self._edit_worker = worker
        worker.progress.connect(self._on_edit_progress)
        worker.done.connect(self._on_edit_done)
        worker.failed.connect(self._on_edit_failed)
        worker.cancelled.connect(self._on_edit_cancelled)
        worker.finished.connect(worker.deleteLater)
        self._edit_progress.canceled.connect(worker.cancel)
        worker.start()

    def _on_edit_progress(self, done, total, name):
        dlg = self._edit_progress
        if not self._edit_active or dlg is None:
            return
        if total > 0:
            dlg.setMaximum(total)
        dlg.setValue(done)
        if name == "备份原压缩包":
            dlg.setLabelText(name)
        else:
            dlg.setLabelText("正在%s %d / %d\n%s" %
                             (self._edit_action, done, total, name))

    def _on_edit_done(self, removed, renamed, backup):
        self._edit_active = False
        if self._edit_progress is not None:
            self._edit_progress.close()
            self._edit_progress = None
        self._edit_worker = None
        self._load_archive(keep_dir=True)
        self.archiveModified.emit(self.path)
        parts = []
        if removed:
            parts.append("已删除 %d 项" % removed)
        if renamed:
            parts.append("已重命名 %d 项" % renamed)
        msg = "，".join(parts) or "压缩包内容已修改"
        if backup:
            msg += " · 原包备份：%s" % os.path.basename(backup)
        self.status.showMessage(msg)

    def _on_edit_failed(self, message):
        self._edit_active = False
        if self._edit_progress is not None:
            self._edit_progress.close()
            self._edit_progress = None
        self._edit_worker = None
        QMessageBox.warning(self, "修改压缩包失败", message)

    def _on_edit_cancelled(self):
        self._edit_active = False
        if self._edit_progress is not None:
            self._edit_progress.close()
            self._edit_progress = None
        self._edit_worker = None
        self.status.showMessage("已取消修改，压缩包未修改")

    def copy_selected(self):
        if self.is_busy():
            return
        prefixes = self._selected_prefixes()
        if not prefixes:
            self.status.showMessage("请先选择文件或文件夹")
            return
        target = tempfile.mkdtemp(prefix="ModObjects_copy_")
        self._start_copy(prefixes, target, True)

    def copy_to_folder(self):
        if self.is_busy():
            return
        prefixes = self._selected_prefixes()
        if not prefixes:
            self.status.showMessage("请先选择文件或文件夹")
            return
        start = os.path.dirname(self.path)
        target = QFileDialog.getExistingDirectory(self, "复制所选到", start)
        if target:
            self._start_copy(prefixes, target, False)

    def _start_copy(self, prefixes, target, to_clipboard):
        self._copy_prefixes = list(prefixes)
        self._copy_clipboard = bool(to_clipboard)
        self._copy_progress = QProgressDialog(
            "正在复制…" if to_clipboard else "正在复制到…", "取消", 0, 100, self)
        self._copy_progress.setWindowTitle("复制压缩包内容")
        self._copy_progress.setWindowModality(Qt.WindowModality.WindowModal)
        self._copy_progress.setMinimumDuration(0)
        worker = PakExtractWorker(self.path, target, prefixes, self)
        self._copy_worker = worker
        worker.progress.connect(self._on_copy_progress)
        worker.done.connect(self._on_copy_done)
        worker.failed.connect(self._on_copy_failed)
        worker.finished.connect(worker.deleteLater)
        self._copy_progress.canceled.connect(worker.cancel)
        worker.start()

    def _on_copy_progress(self, done, total, name):
        if self._copy_progress is None:
            return
        if total > 0:
            self._copy_progress.setMaximum(total)
        self._copy_progress.setValue(done)
        self._copy_progress.setLabelText("正在复制 %d / %d\n%s" % (done, total, name))

    def _on_copy_done(self, count, target):
        if self._copy_progress is not None:
            self._copy_progress.close()
            self._copy_progress = None
        self._copy_worker = None
        prefixes = list(self._copy_prefixes)
        self._copy_prefixes = []
        if getattr(self, "_copy_clipboard", False):
            urls = []
            for prefix in prefixes:
                try:
                    path = _safe_extract_path(target, prefix)
                except Exception:
                    continue
                if os.path.exists(path):
                    urls.append(QUrl.fromLocalFile(path))
            if urls:
                mime = QMimeData()
                mime.setUrls(urls)
                QApplication.clipboard().setMimeData(mime)
                self.status.showMessage("已复制 %d 项，可粘贴到资源管理器" % len(urls))
            else:
                self.status.showMessage("没有可复制的文件")
        else:
            self.status.showMessage("已复制 %d 个文件到 %s" % (count, target))

    def _on_copy_failed(self, message):
        if self._copy_progress is not None:
            self._copy_progress.close()
            self._copy_progress = None
        self._copy_worker = None
        self._copy_prefixes = []
        QMessageBox.warning(self, "复制失败", message)

    def _on_item_double(self, item, _column):
        if item.data(0, _PAK_IS_DIR_ROLE):
            self._enter_dir(str(item.data(0, _PAK_NAME_ROLE) or ""))
            return
        name = item.data(0, _PAK_NAME_ROLE)
        if name:
            self._open_member(str(name))

    def _open_selected(self):
        item = self.tree.currentItem()
        if item is None or item.data(0, _PAK_IS_DIR_ROLE):
            self.status.showMessage("请选择一个文件")
            return
        name = item.data(0, _PAK_NAME_ROLE)
        if name:
            self._open_member(str(name))

    # -- 打开单个文件 / 解压 -----------------------------------------
    def _open_member(self, name):
        try:
            temp_dir = tempfile.mkdtemp(prefix="ModObjects_pak_")
            target = _safe_extract_path(temp_dir, name)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with zipfile.ZipFile(self.path) as z:
                with z.open(name) as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst, 1024 * 1024)
            ok = QDesktopServices.openUrl(QUrl.fromLocalFile(target))
            self.status.showMessage("已打开：%s" % os.path.basename(name) if ok else
                                    "已解压到临时目录，但无法调用默认程序：%s" % target)
        except Exception as exc:
            QMessageBox.warning(self, "无法打开文件", "%s\n\n%s" % (name, exc))

    def _extract(self, all_files: bool):
        if self._extract_worker is not None and self._extract_worker.isRunning():
            return
        prefixes = None if all_files else self._selected_prefixes()
        if not all_files and not prefixes:
            self.status.showMessage("请先选择文件或目录")
            return
        start = os.path.dirname(self.path)
        target = QFileDialog.getExistingDirectory(
            self, "解压全部文件" if all_files else "解压所选文件", start)
        if not target:
            return
        self._extract_progress = QProgressDialog("正在解压…", "取消", 0, 100, self)
        self._extract_progress.setWindowTitle("解压压缩包")
        self._extract_progress.setWindowModality(Qt.WindowModality.WindowModal)
        self._extract_progress.setMinimumDuration(0)
        worker = PakExtractWorker(self.path, target, prefixes, self)
        self._extract_worker = worker
        worker.progress.connect(self._on_extract_progress)
        worker.done.connect(self._on_extract_done)
        worker.failed.connect(self._on_extract_failed)
        worker.finished.connect(worker.deleteLater)
        self._extract_progress.canceled.connect(worker.cancel)
        worker.start()

    def _on_extract_progress(self, done, total, name):
        if self._extract_progress is None:
            return
        if total > 0:
            self._extract_progress.setMaximum(total)
        self._extract_progress.setValue(done)
        self._extract_progress.setLabelText("正在解压 %d / %d\n%s" % (done, total, name))

    def _on_extract_done(self, count, target):
        if self._extract_progress is not None:
            self._extract_progress.close()
            self._extract_progress = None
        self._extract_worker = None
        self.status.showMessage("已解压 %d 个文件到 %s" % (count, target))

    def _on_extract_failed(self, message):
        if self._extract_progress is not None:
            self._extract_progress.close()
            self._extract_progress = None
        self._extract_worker = None
        QMessageBox.warning(self, "解压失败", message)

    def dragEnterEvent(self, event):
        mime = event.mimeData()
        if mime.hasFormat(_PAK_DRAG_MIME) or not PakTreeWidget._local_paths(mime):
            event.ignore()
            return
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()

    def dragMoveEvent(self, event):
        mime = event.mimeData()
        if mime.hasFormat(_PAK_DRAG_MIME) or not PakTreeWidget._local_paths(mime):
            event.ignore()
            return
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()

    def dropEvent(self, event):
        mime = event.mimeData()
        paths = PakTreeWidget._local_paths(mime)
        if mime.hasFormat(_PAK_DRAG_MIME) or not paths:
            event.ignore()
            return
        self.import_paths(paths, self.current_dir)
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()

    def closeEvent(self, event):
        if self.is_busy():
            QMessageBox.information(self, "正在处理", "请等待当前解压/复制任务完成后再关闭。")
            event.ignore()
            return
        super().closeEvent(event)


class PakTabsWindow(QMainWindow):
    """压缩包标签页容器：一个窗口内可同时打开多个 pak / 目录。"""

    archiveModified = Signal(str)
    autoRegisterRequested = Signal(list)

    def __init__(self, path: str, theme: dict, parent=None,
                 sort_mode: str = "archive", dir_records=None):
        super().__init__(parent)
        self.theme = theme
        self.dir_sort_mode = (sort_mode if sort_mode in NAV_DIR_SORT_LABELS
                              else "archive")
        self.dir_records = dir_records if dir_records is not None else {}
        self.setWindowTitle("压缩包 — ModObjects Studio")
        self.setWindowIcon(QIcon(app_logo(px(32))))
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.resize(px(1100), px(740))
        self.setMinimumSize(px(760), px(500))

        root = QWidget(self)
        lay = QVBoxLayout(root)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        self.tabs = QTabWidget(root)
        self.tabs.setDocumentMode(True)
        self.tabs.setMovable(True)
        self.tabs.setTabsClosable(True)
        self.tabs.setUsesScrollButtons(True)
        self.tabs.tabBar().setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tabs.tabBar().customContextMenuRequested.connect(self._tab_menu)
        self.tabs.tabCloseRequested.connect(self.close_tab)
        self.tabs.currentChanged.connect(self._update_title)
        lay.addWidget(self.tabs)

        self.btn_new = QToolButton(self.tabs)
        self.btn_new.setObjectName("IconBtn")
        self.btn_new.setIcon(icon("plus", theme["muted"], 16))
        self.btn_new.setToolTip("新建压缩包标签页")
        self.btn_new.clicked.connect(self.new_tab)
        self.tabs.setCornerWidget(self.btn_new, Qt.Corner.TopRightCorner)

        self.setCentralWidget(root)
        self._install_shortcuts()
        self.add_tab(path)

    def _install_shortcuts(self):
        for label, key, slot in (
                ("新建标签页", "Ctrl+T", self.new_tab),
                ("关闭标签页", "Ctrl+W", self.close_current_tab),
                ("复制标签页", "Ctrl+Shift+D", self.duplicate_current_tab)):
            act = QAction(label, self)
            act.setShortcut(QKeySequence(key))
            act.triggered.connect(slot)
            self.addAction(act)

    def panes(self) -> list[PakBrowserWindow]:
        return [self.tabs.widget(i) for i in range(self.tabs.count())
                if isinstance(self.tabs.widget(i), PakBrowserWindow)]

    def current_pane(self) -> Optional[PakBrowserWindow]:
        widget = self.tabs.currentWidget()
        return widget if isinstance(widget, PakBrowserWindow) else None

    def set_dir_sort_mode(self, mode: str):
        """把主窗口的文件夹排序模式同步到所有已打开的标签页。"""
        if mode not in NAV_DIR_SORT_LABELS:
            return
        self.dir_sort_mode = mode
        for pane in self.panes():
            pane.set_dir_sort_mode(mode)

    def add_tab(self, path: str, member: str = "", dir_path: str = "",
                activate: bool = True) -> PakBrowserWindow:
        path = os.path.abspath((path or "").strip().strip('"'))
        pane = PakBrowserWindow(path, self.theme, self, embedded=True,
                                sort_mode=self.dir_sort_mode,
                                record_counts=self.dir_records.get(path, {}))
        idx = self.tabs.addTab(pane, os.path.basename(path))
        self.tabs.setTabToolTip(idx, path)
        pane.pathChanged.connect(lambda _p, pane=pane: self._refresh_titles())
        pane.closeRequested.connect(lambda pane=pane: self._close_pane(pane))
        pane.archiveModified.connect(
            lambda path, pane=pane: self._on_pane_modified(pane, path))
        pane.autoRegisterRequested.connect(self.autoRegisterRequested.emit)
        if dir_path:
            pane._enter_dir(dir_path)
        if member:
            pane.locate_member(member)
        if activate:
            self.tabs.setCurrentIndex(idx)
        self._refresh_titles()
        return pane

    def open_path(self, path: str, member: str = "", force_new: bool = False) -> PakBrowserWindow:
        path = os.path.abspath((path or "").strip().strip('"'))
        if not force_new:
            for idx, pane in enumerate(self.panes()):
                if os.path.normcase(pane.path) == os.path.normcase(path):
                    self.tabs.setCurrentIndex(idx)
                    if member:
                        pane.locate_member(member)
                    return pane
        return self.add_tab(path, member=member, activate=True)

    def open_tab_at(self, path: str, dir_path: str = "") -> PakBrowserWindow:
        return self.add_tab(path, dir_path=dir_path, activate=True)

    def duplicate_current_tab(self):
        pane = self.current_pane()
        if pane is None:
            return
        current = pane.tree.currentItem()
        member = str(current.data(0, _PAK_NAME_ROLE) or "") if current is not None else ""
        new = self.add_tab(pane.path, dir_path=pane.current_dir, activate=True)
        if member:
            new.locate_member(member)

    def new_tab(self):
        pane = self.current_pane()
        start = os.path.dirname(pane.path) if pane is not None else ""
        path, _ = QFileDialog.getOpenFileName(
            self, "新建压缩包标签页", start, "压缩包 (*.pak *.zip);;所有文件 (*.*)")
        if path:
            self.open_path(path, force_new=True)

    def close_tab(self, index: int):
        pane = self.tabs.widget(index)
        if not isinstance(pane, PakBrowserWindow):
            return
        if not pane.can_close():
            return
        self.tabs.removeTab(index)
        pane.deleteLater()
        if self.tabs.count() == 0:
            self.close()

    def close_current_tab(self):
        self.close_tab(self.tabs.currentIndex())

    def _close_pane(self, pane):
        idx = self.tabs.indexOf(pane)
        if idx >= 0:
            self.close_tab(idx)

    def close_other_tabs(self):
        current = self.tabs.currentIndex()
        for idx in reversed(range(self.tabs.count())):
            if idx != current:
                self.close_tab(idx)

    def close_tabs_right(self):
        current = self.tabs.currentIndex()
        for idx in reversed(range(current + 1, self.tabs.count())):
            self.close_tab(idx)

    def _tab_menu(self, pos):
        bar = self.tabs.tabBar()
        idx = bar.tabAt(pos)
        if idx >= 0:
            self.tabs.setCurrentIndex(idx)
        menu = QMenu(self)
        menu.addAction("新建标签页…", self.new_tab)
        menu.addAction("复制标签页", self.duplicate_current_tab)
        menu.addSeparator()
        menu.addAction("关闭标签页", self.close_current_tab)
        menu.addAction("关闭其他标签页", self.close_other_tabs)
        menu.addAction("关闭右侧标签页", self.close_tabs_right)
        menu.exec(bar.mapToGlobal(pos))

    def _on_pane_modified(self, source, path):
        """一个标签页改了 pak，通知其他同包标签页和主窗口刷新。"""
        for pane in self.panes():
            if pane is source:
                continue
            try:
                same = os.path.normcase(pane.path) == os.path.normcase(path)
            except Exception:
                same = False
            if same:
                pane.reload_archive(keep_dir=True)
        self.archiveModified.emit(path)

    def _refresh_titles(self):
        base_counts = {}
        for idx, pane in enumerate(self.panes()):
            base = os.path.basename(pane.path)
            base_counts[base] = base_counts.get(base, 0) + 1
        seen = {}
        for idx, pane in enumerate(self.panes()):
            base = os.path.basename(pane.path)
            seen[base] = seen.get(base, 0) + 1
            label = base if base_counts[base] == 1 else "%s (%d)" % (base, seen[base])
            self.tabs.setTabText(idx, label)
            self.tabs.setTabToolTip(idx, pane.path)
        self._update_title()

    def _update_title(self, _index=-1):
        pane = self.current_pane()
        if pane is None:
            self.setWindowTitle("压缩包 — ModObjects Studio")
        else:
            self.setWindowTitle("%s — 压缩包 — ModObjects Studio" % os.path.basename(pane.path))

    def closeEvent(self, event):
        for pane in self.panes():
            if not pane.can_close():
                event.ignore()
                return
        super().closeEvent(event)


def _prefix_matcher(prefixes):
    """返回 selected(name) 函数；按父目录集合匹配，避免选中大量项时 O(N×M) 扫描。"""
    wanted = set()
    for prefix in prefixes or ():
        value = str(prefix or "").replace("\\", "/").rstrip("/")
        if value:
            wanted.add(value)
    if not wanted:
        return lambda _name: False

    def selected(name: str) -> bool:
        value = (name or "").replace("\\", "/").rstrip("/")
        if value in wanted:
            return True
        parent = value.rpartition("/")[0]
        while parent:
            if parent in wanted:
                return True
            parent = parent.rpartition("/")[0]
        return False

    return selected


class PakExtractWorker(QThread):
    progress = Signal(int, int, str)
    done = Signal(int, str)
    failed = Signal(str)

    def __init__(self, path: str, target: str, prefixes: Optional[list[str]], parent=None):
        super().__init__(parent)
        self.path = path
        self.target = target
        self.prefixes = [p.replace("\\", "/").rstrip("/") for p in prefixes] if prefixes else None
        self._match = _prefix_matcher(self.prefixes) if self.prefixes is not None else None
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def _selected(self, name: str) -> bool:
        if self._match is None:
            return True
        return self._match(name)

    def run(self):
        try:
            with zipfile.ZipFile(self.path) as z:
                infos = [zi for zi in z.infolist()
                         if not zi.is_dir() and self._selected(zi.filename)]
                total = len(infos)
                emit_every = max(1, total // 200)
                created_dirs = set()
                for i, zi in enumerate(infos):
                    if self._cancel:
                        self.done.emit(i, self.target)
                        return
                    if i == 0 or i + 1 == total or i % emit_every == 0:
                        self.progress.emit(i, total, zi.filename)
                    dest = _safe_extract_path(self.target, zi.filename)
                    parent = os.path.dirname(dest)
                    if parent not in created_dirs:
                        os.makedirs(parent, exist_ok=True)
                        created_dirs.add(parent)
                    with z.open(zi) as src, open(dest, "wb") as dst:
                        shutil.copyfileobj(src, dst, 1024 * 1024)
                if total:
                    self.progress.emit(total, total, infos[-1].filename)
                self.done.emit(total, self.target)
        except Exception as exc:
            self.failed.emit(str(exc))


_PAK_NAME_ROLE = int(Qt.ItemDataRole.UserRole)
_PAK_IS_DIR_ROLE = _PAK_NAME_ROLE + 1
_PAK_SIZE_ROLE = _PAK_NAME_ROLE + 2
_PAK_COMP_ROLE = _PAK_NAME_ROLE + 3


def _safe_extract_path(root: str, member: str) -> str:
    member = (member or "").replace("\\", "/")
    raw = [p for p in member.split("/") if p]
    if not raw or any(p == ".." for p in raw):
        raise ValueError("非法的压缩包路径：%s" % member)
    root_abs = os.path.abspath(root)
    target = os.path.abspath(os.path.join(root_abs, *[p for p in raw if p != "."]))
    if os.path.normcase(os.path.commonpath([root_abs, target])) != os.path.normcase(root_abs):
        raise ValueError("非法的压缩包路径：%s" % member)
    return target


_PAK_DRAG_MIME = "application/x-modobjects-pak-export"


def _join_archive_path(*parts) -> str:
    """把压缩包路径片段规范成 / 分隔的相对路径，拒绝 ..。"""
    out = []
    for part in parts:
        for seg in str(part or "").replace("\\", "/").split("/"):
            if not seg or seg == ".":
                continue
            if seg == "..":
                raise ValueError("非法的压缩包路径：%s" % part)
            out.append(seg)
    return "/".join(out)


def _collect_import_entries(paths, dest_dir: str, exclude: str = ""):
    """收集拖入的文件/文件夹，返回 (src, arcname, is_dir) 列表和错误列表。"""
    entries = []
    errors = []
    seen = set()
    try:
        dest = _join_archive_path(dest_dir)
    except ValueError as exc:
        return [], [str(exc)]

    def add(src, arc, is_dir):
        if arc in seen:
            errors.append("重复路径已跳过：%s" % arc)
            return
        seen.add(arc)
        entries.append((src, arc, bool(is_dir)))

    for raw in paths or []:
        try:
            src = os.path.abspath(str(raw))
        except Exception:
            errors.append("无法识别路径：%s" % raw)
            continue
        if not os.path.exists(src):
            errors.append("不存在：%s" % src)
            continue
        if exclude and os.path.normcase(src) == os.path.normcase(exclude):
            errors.append("不能把压缩包自身导入自身：%s" % os.path.basename(src))
            continue
        base = os.path.basename(os.path.normpath(src))
        if not base:
            errors.append("无法确定名称：%s" % src)
            continue
        try:
            root_arc = _join_archive_path(dest, base)
        except ValueError as exc:
            errors.append(str(exc))
            continue
        if not root_arc:
            continue

        if os.path.isdir(src):
            found = False
            for cur, dirs, files in os.walk(src):
                dirs.sort(key=str.casefold)
                rel = os.path.relpath(cur, src)
                for name in sorted(files, key=str.casefold):
                    local = os.path.join(cur, name)
                    if exclude and os.path.normcase(local) == os.path.normcase(exclude):
                        continue
                    if not os.path.isfile(local):
                        continue
                    rel_name = name if rel in ("", ".") else \
                        rel.replace(os.sep, "/") + "/" + name
                    try:
                        arc = _join_archive_path(root_arc, rel_name)
                    except ValueError as exc:
                        errors.append(str(exc))
                        continue
                    add(local, arc, False)
                    found = True
            if not found:
                # 空文件夹也保留一个目录条目，便于在压缩包里看到它。
                add(None, root_arc, True)
        elif os.path.isfile(src):
            add(src, root_arc, False)
        else:
            errors.append("不是普通文件或文件夹：%s" % src)
    return entries, errors


def _pak_import_conflict(arc: str, is_dir: bool, existing: dict, old_dirs: set):
    """返回 (需要覆盖的旧条目名, 需要整棵覆盖的旧目录前缀)。"""
    hit = set()
    prefix = None
    if arc in existing:
        if (not is_dir) or (not existing[arc]):
            hit.add(arc)
    if not is_dir and (arc in old_dirs or (arc in existing and existing[arc])):
        # 新文件要占用一个已有目录（或已有目录下的路径），整棵替换。
        prefix = arc
        if arc in existing:
            hit.add(arc)
    parent = arc.rpartition("/")[0]
    while parent:
        if parent in existing and not existing[parent]:
            hit.add(parent)
            break
        parent = parent.rpartition("/")[0]
    return hit, prefix


def _extract_for_drag(path: str, target: str, members, progress=None) -> int:
    """把选中的文件/目录解压到临时目录，供 QDrag 交付给资源管理器。"""
    prefixes = [str(name).replace("\\", "/").rstrip("/") for name, _d in members]
    prefixes = [p for p in prefixes if p]
    match = _prefix_matcher(prefixes)

    with zipfile.ZipFile(path) as z:
        infos = [zi for zi in z.infolist() if not zi.is_dir() and match(zi.filename)]
        total = len(infos)
        # 记录有文件的父目录，供空文件夹判断。
        parents = set()
        for zi in infos:
            parent = zi.filename.replace("\\", "/").rstrip("/").rpartition("/")[0]
            while parent:
                parents.add(parent)
                parent = parent.rpartition("/")[0]
        # 空文件夹：在临时目录中显式建出来，否则资源管理器没有可拖的 URL。
        for name, is_dir in members:
            if is_dir:
                clean = str(name).replace("\\", "/").rstrip("/")
                if clean and clean not in parents:
                    os.makedirs(_safe_extract_path(target, clean), exist_ok=True)
        done = 0
        created_dirs = set()
        for i, zi in enumerate(infos):
            if progress is not None and not progress(i, total, zi.filename):
                break
            dest = _safe_extract_path(target, zi.filename)
            parent = os.path.dirname(dest)
            if parent not in created_dirs:
                os.makedirs(parent, exist_ok=True)
                created_dirs.add(parent)
            with z.open(zi) as src, open(dest, "wb") as dst:
                shutil.copyfileobj(src, dst, 1024 * 1024)
            done += 1
        if progress is not None and total:
            progress(done, total, "")
        return done


def _zip_time_tuple(ts) -> tuple:
    try:
        dt = tuple(int(x) for x in time.localtime(ts)[:6])
    except Exception:
        dt = (1980, 1, 1, 0, 0, 0)
    if dt[0] < 1980:
        return (1980, 1, 1, 0, 0, 0)
    if dt[0] > 2107:
        return (2107, 12, 31, 23, 59, 58)
    return dt


def _unique_backup_path(path: str) -> str:
    base = path + ".bak-" + time.strftime("%Y%m%d-%H%M%S")
    if not os.path.exists(base):
        return base
    n = 2
    while os.path.exists("%s-%d" % (base, n)):
        n += 1
    return "%s-%d" % (base, n)


class _ImportCancelled(Exception):
    pass


class PakEditWorker(QThread):
    """删除或重命名 pak 内条目：保留原顺序、压缩方式和包注释，自动备份。"""

    progress = Signal(int, int, str)
    done = Signal(int, int, str)  # removed, renamed, backup
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self, path: str, remove_names=(), remove_prefixes=(),
                 rename_from: str = "", rename_to: str = "", parent=None):
        super().__init__(parent)
        self.path = path
        self.remove_names = set(remove_names or ())
        self.remove_prefixes = set(remove_prefixes or ())
        self.rename_from = (rename_from or "").replace("\\", "/").rstrip("/")
        self.rename_to = (rename_to or "").replace("\\", "/").rstrip("/")
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def _should_remove(self, name: str) -> bool:
        name = (name or "").replace("\\", "/").rstrip("/")
        if name in self.remove_names:
            return True
        return any(name == p or name.startswith(p + "/") for p in self.remove_prefixes)

    def _new_name(self, name: str) -> str:
        raw = (name or "").replace("\\", "/")
        was_dir = raw.endswith("/")
        base = raw.rstrip("/")
        if not self.rename_from:
            return raw
        if base == self.rename_from:
            base = self.rename_to
        elif base.startswith(self.rename_from + "/"):
            base = self.rename_to + base[len(self.rename_from):]
        else:
            return raw
        return base + ("/" if was_dir else "")

    @staticmethod
    def _copy_zipinfo(zi, name: str):
        info = zipfile.ZipInfo(name, zi.date_time)
        for attr in ("compress_type", "comment", "extra", "create_system",
                     "create_version", "extract_version", "flag_bits",
                     "internal_attr", "external_attr", "volume"):
            try:
                setattr(info, attr, getattr(zi, attr))
            except Exception:
                pass
        return info

    def run(self):
        tmp = self.path + ".modobjects-edit.tmp"
        try:
            with zipfile.ZipFile(self.path, "r") as zin:
                total = len(zin.infolist())

            def transform(old_name: str):
                if self._should_remove(old_name):
                    return None
                return self._new_name(old_name)

            def progress(frac: float, text: str):
                self.progress.emit(min(total, max(0, int(frac * total))), total, text)

            removed, renamed = rewrite_pak_entries(
                self.path, tmp, transform, progress, lambda: self._cancel)
            if self._cancel:
                raise _ImportCancelled()
            backup = _unique_backup_path(self.path)
            self.progress.emit(total, total, "备份原压缩包")
            shutil.copy2(self.path, backup)
            os.replace(tmp, self.path)
            self.done.emit(removed, renamed, backup)
        except _ImportCancelled:
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass
            self.cancelled.emit()
        except Exception as exc:  # noqa: BLE001
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass
            if self._cancel:
                self.cancelled.emit()
            else:
                self.failed.emit(str(exc))


class PakImportWorker(QThread):
    """把新文件写入 pak：无冲突时只追加，覆盖冲突时才重建整个包。"""

    progress = Signal(int, int, str)
    done = Signal(int, int, str)  # added, removed, backup
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self, path: str, entries, remove_names, remove_prefixes, parent=None):
        super().__init__(parent)
        self.path = path
        self.entries = list(entries)
        self.remove_names = set(remove_names or ())
        self.remove_prefixes = set(remove_prefixes or ())
        self._cancel = False
        self.rebuild = bool(self.remove_names or self.remove_prefixes) \
            or self._has_conflict()

    def _has_conflict(self) -> bool:
        """没有显式覆盖集合时，检查新条目是否会撞上旧包内容。"""
        try:
            with zipfile.ZipFile(self.path, "r") as z:
                existing = {}
                old_dirs = set()
                for zi in z.infolist():
                    name = zi.filename.replace("\\", "/").rstrip("/")
                    if not name:
                        continue
                    is_dir = bool(zi.is_dir())
                    existing[name] = is_dir
                    parts = name.split("/")
                    for i in range(1, len(parts)):
                        old_dirs.add("/".join(parts[:i]))
                    if is_dir:
                        old_dirs.add(name)
                for _src, arc, is_dir in self.entries:
                    arc = (arc or "").replace("\\", "/").rstrip("/")
                    if not arc:
                        return True
                    is_dir = bool(is_dir)
                    hit, prefix = _pak_import_conflict(
                        arc, is_dir, existing, old_dirs)
                    if hit or prefix:
                        # 调用方没有显式提供覆盖集合时，按冲突内容自动覆盖，
                        # 避免重建后留下同名旧条目。
                        self.remove_names.update(hit)
                        if prefix:
                            self.remove_prefixes.add(prefix)
                        return True
                    # 同一批新条目之间也不能重名。
                    existing[arc] = is_dir
                    parts = arc.split("/")
                    for i in range(1, len(parts)):
                        old_dirs.add("/".join(parts[:i]))
                    if is_dir:
                        old_dirs.add(arc)
            return False
        except Exception:
            return True

    def cancel(self):
        self._cancel = True

    def _should_remove(self, name: str) -> bool:
        name = (name or "").replace("\\", "/").rstrip("/")
        if name in self.remove_names:
            return True
        return any(name == p or name.startswith(p + "/") for p in self.remove_prefixes)

    def _write_new(self, zout, src, arc, is_dir):
        if is_dir:
            info = zipfile.ZipInfo(arc.rstrip("/") + "/")
            info.date_time = _zip_time_tuple(time.time())
            info.compress_type = zipfile.ZIP_STORED
            info.external_attr = (0o40775 << 16) | 0x10
            zout.writestr(info, b"")
            return
        if not src or not os.path.isfile(src):
            raise OSError("源文件不存在：%s" % src)
        info = zipfile.ZipInfo(arc)
        info.date_time = _zip_time_tuple(os.path.getmtime(src))
        info.compress_type = zipfile.ZIP_DEFLATED
        info.external_attr = 0o600 << 16
        with open(src, "rb") as fsrc, zout.open(info, "w") as fdst:
            shutil.copyfileobj(fsrc, fdst, 1024 * 1024)

    def _build_append(self, tmp):
        """只追加新条目：旧条目的压缩数据原样保留，速度接近复制文件。"""
        total = len(self.entries)
        self.progress.emit(0, max(1, total), "复制原压缩包")
        shutil.copy2(self.path, tmp)
        if self._cancel:
            raise _ImportCancelled()
        with zipfile.ZipFile(tmp, "a", allowZip64=True) as zout:
            for i, (src, arc, is_dir) in enumerate(self.entries):
                if self._cancel:
                    raise _ImportCancelled()
                self._write_new(zout, src, arc, is_dir)
                self.progress.emit(i + 1, max(1, total), arc)
        return 0, total

    def _build_rebuild(self, tmp):
        """覆盖冲突时重写整个包，保留旧顺序、压缩方式和注释。"""
        with zipfile.ZipFile(self.path, "r") as zin:
            infos = zin.infolist()
            total = len(infos) + len(self.entries)
            with zipfile.ZipFile(tmp, "w", allowZip64=True) as zout:
                zout.comment = zin.comment
                done = 0
                removed = 0
                for zi in infos:
                    if self._cancel:
                        raise _ImportCancelled()
                    if self._should_remove(zi.filename):
                        removed += 1
                        done += 1
                        if removed % 20 == 0:
                            self.progress.emit(done, total, zi.filename)
                        continue
                    if zi.is_dir():
                        zout.writestr(zi, b"")
                    else:
                        with zin.open(zi) as src, zout.open(zi, "w") as dst:
                            shutil.copyfileobj(src, dst, 1024 * 1024)
                    done += 1
                    if done == 1 or done == total or done % 20 == 0:
                        self.progress.emit(done, total, zi.filename)
                for src, arc, is_dir in self.entries:
                    if self._cancel:
                        raise _ImportCancelled()
                    self._write_new(zout, src, arc, is_dir)
                    done += 1
                    if done == total or done % 20 == 0:
                        self.progress.emit(done, total, arc)
        return removed, total

    def run(self):
        tmp = self.path + ".modobjects-import.tmp"
        try:
            if self._cancel:
                raise _ImportCancelled()
            if self.rebuild:
                removed, total = self._build_rebuild(tmp)
            else:
                removed, total = self._build_append(tmp)
            if self._cancel:
                raise _ImportCancelled()

            backup = _unique_backup_path(self.path)
            self.progress.emit(total, max(1, total), "备份原压缩包")
            shutil.copy2(self.path, backup)
            os.replace(tmp, self.path)
            self.done.emit(len(self.entries), removed, backup)
        except _ImportCancelled:
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass
            self.cancelled.emit()
        except Exception as exc:  # noqa: BLE001
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass
            self.failed.emit(str(exc))


class SettingsDialog(QDialog):
    def __init__(self, remember: bool, no_backup: bool = True,
                 folder_parent_levels: int = 0, parent=None):
        super().__init__(parent)
        self.setWindowTitle("设置")
        self.setFixedWidth(px(560))
        self.result_action = "ok"
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 16)
        lay.setSpacing(10)

        title = QLabel("界面记忆", self)
        f = title.font()
        f.setPixelSize(px(15))
        f.setWeight(QFont.Weight.DemiBold)
        title.setFont(f)
        lay.addWidget(title)

        self.chk_remember = QCheckBox("记住窗口大小、位置、面板宽度、列宽和字体缩放", self)
        self.chk_remember.setChecked(bool(remember))
        lay.addWidget(self.chk_remember)

        hint = QLabel("勾选后，关闭程序时保存当前布局，下次启动自动恢复；"
                      "不勾选则下次启动使用默认窗口和字体。", self)
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        lay.addSpacing(4)

        line = QFrame(self)
        line.setObjectName("Divider")
        line.setFixedHeight(1)
        lay.addWidget(line)
        lay.addSpacing(2)

        title_tree = QLabel("文件夹树", self)
        f_tree = title_tree.font()
        f_tree.setPixelSize(px(15))
        f_tree.setWeight(QFont.Weight.DemiBold)
        title_tree.setFont(f_tree)
        lay.addWidget(title_tree)

        row_tree = QHBoxLayout()
        row_tree.setSpacing(8)
        lbl_levels = QLabel("文件夹标题显示父级层数：", self)
        self.spin_parent_levels = QSpinBox(self)
        self.spin_parent_levels.setRange(0, 5)
        self.spin_parent_levels.setValue(max(0, min(5, int(folder_parent_levels or 0))))
        self.spin_parent_levels.setSuffix(" 层")
        self.spin_parent_levels.setFixedWidth(px(96))
        row_tree.addWidget(lbl_levels)
        row_tree.addWidget(self.spin_parent_levels)
        row_tree.addStretch(1)
        lay.addLayout(row_tree)
        hint_tree = QLabel("0 = 只显示末级文件夹名；1 = 再显示直接父级；2 = 再显示祖父级，依此类推。"
                           "不同父目录下有同名叶子时，即使设为 0 也会补一层父级以便区分。",
                           self)
        hint_tree.setObjectName("Hint")
        hint_tree.setWordWrap(True)
        lay.addWidget(hint_tree)
        lay.addSpacing(4)

        line = QFrame(self)
        line.setObjectName("Divider")
        line.setFixedHeight(1)
        lay.addWidget(line)
        lay.addSpacing(2)

        title2 = QLabel("备份", self)
        f2 = title2.font()
        f2.setPixelSize(px(15))
        f2.setWeight(QFont.Weight.DemiBold)
        title2.setFont(f2)
        lay.addWidget(title2)

        self.chk_no_backup = QCheckBox("写回 pak / 保存 XML 时不生成 .bak 备份", self)
        self.chk_no_backup.setChecked(bool(no_backup))
        lay.addWidget(self.chk_no_backup)
        hint2 = QLabel("勾选后保存更快、不会在 Data 目录留下 .bak 文件；"
                       "但写坏后无法从备份恢复。删除、重命名、导入压缩包等破坏性操作仍会备份。",
                       self)
        hint2.setObjectName("Hint")
        hint2.setWordWrap(True)
        lay.addWidget(hint2)
        lay.addSpacing(4)

        line2 = QFrame(self)
        line2.setObjectName("Divider")
        line2.setFixedHeight(1)
        lay.addWidget(line2)
        lay.addSpacing(2)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.btn_reset = QPushButton("恢复默认设置", self)
        self.btn_reset.setObjectName("Danger")
        self.btn_reset.clicked.connect(self._reset)
        row.addWidget(self.btn_reset)
        row.addStretch(1)
        lay.addLayout(row)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                | QDialogButtonBox.StandardButton.Cancel, self)
        btns.button(QDialogButtonBox.StandardButton.Ok).setText("确定")
        btns.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)

    def remember(self) -> bool:
        return self.chk_remember.isChecked()

    def no_backup(self) -> bool:
        return self.chk_no_backup.isChecked()

    def folder_parent_levels(self) -> int:
        return int(self.spin_parent_levels.value())

    def _reset(self):
        box = QMessageBox(self)
        box.setWindowTitle("恢复默认设置")
        box.setText("确定恢复默认界面设置？")
        box.setInformativeText(
            "窗口位置、面板宽度、列宽、字体缩放、主题和窗格显示状态会清除，"
            "文件夹树父级层数恢复为 0；界面记忆会关闭；备份设置恢复默认（不生成 .bak）。"
            "最近打开的目录会保留。程序将重新启动。")
        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        box.button(QMessageBox.StandardButton.Yes).setText("恢复默认")
        box.button(QMessageBox.StandardButton.No).setText("取消")
        if box.exec() == QMessageBox.StandardButton.Yes:
            self.result_action = "reset"
            self.accept()


class AboutDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("关于")
        self.setFixedWidth(px(440))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(26, 22, 26, 16)
        lay.setSpacing(8)
        logo = QLabel(self)
        logo.setPixmap(app_logo(px(38)))
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        name = QLabel(APP_NAME, self)
        f = name.font()
        f.setPixelSize(px(17))
        f.setWeight(QFont.Weight.DemiBold)
        name.setFont(f)
        name.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ver = QLabel("版本 %s" % VERSION, self)
        ver.setObjectName("Hint")
        ver.setAlignment(Qt.AlignmentFlag.AlignCenter)
        text = QLabel("闪电战（Blitzkrieg）modobjects.xml 查看 / 编辑工具。\n"
                      "pak 直读直写、多选与隔行选择、批量编辑、路径校验。", self)
        text.setWordWrap(True)
        text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(logo)
        lay.addWidget(name)
        lay.addWidget(ver)
        lay.addSpacing(4)
        lay.addWidget(text)
        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        btns.button(QDialogButtonBox.StandardButton.Close).setText("关闭")
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)


# =====================================================================
#  起始页
# =====================================================================
class StartPage(QWidget):
    pickDir = Signal()
    openXml = Signal()
    recentChosen = Signal(str)

    def __init__(self, theme: dict, parent=None):
        super().__init__(parent)
        self.theme = theme
        outer = QVBoxLayout(self)
        outer.setContentsMargins(40, 24, 40, 24)
        outer.addStretch(2)
        card = QWidget(self)
        card.setMaximumWidth(640)
        cl = QVBoxLayout(card)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(10)

        logo = QLabel(card)
        logo.setPixmap(app_logo(px(64)))
        logo.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        cl.addWidget(logo)
        title = QLabel(APP_NAME, card)
        title.setObjectName("StartTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        cl.addWidget(title)
        sub = QLabel("选择 mod 的 Data 目录；会自动带上 Run\\data 基础平台", card)
        sub.setObjectName("StartSub")
        sub.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        cl.addWidget(sub)
        cl.addSpacing(10)

        row = QHBoxLayout()
        row.setSpacing(8)
        row.addStretch(1)
        self.btn_dir = QPushButton("选择 Data 目录…", card)
        self.btn_dir.setObjectName("Primary")
        self.btn_dir.setMinimumHeight(px(36))
        self.btn_dir.setMinimumWidth(px(170))
        self.btn_dir.setIcon(icon("folder-open", theme["accent_text"], 16))
        self.btn_dir.clicked.connect(self.pickDir)
        row.addWidget(self.btn_dir)
        self.btn_xml = QPushButton("打开 XML 文件…", card)
        self.btn_xml.setMinimumHeight(px(36))
        self.btn_xml.setMinimumWidth(px(150))
        self.btn_xml.setIcon(icon("file", theme["dim"], 15))
        self.btn_xml.clicked.connect(self.openXml)
        row.addWidget(self.btn_xml)
        row.addStretch(1)
        cl.addLayout(row)
        cl.addSpacing(14)

        self.lbl_recent = QLabel("最近打开", card)
        self.lbl_recent.setObjectName("FieldLabel")
        cl.addWidget(self.lbl_recent)
        self.recent = QListWidget(card)
        self.recent.setObjectName("RecentList")
        self.recent.setWordWrap(True)
        self.recent.setIconSize(QSize(px(18), px(18)))
        self.recent.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.recent.itemClicked.connect(self._on_recent)
        cl.addWidget(self.recent)
        self.recent.hide()
        self.lbl_recent.hide()

        hint = QLabel("直接读取 pak 内的 modobjects.xml · 保留注释 · 写回自动备份", card)
        hint.setObjectName("Hint")
        hint.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        cl.addWidget(hint)

        outer.addWidget(card, 0, Qt.AlignmentFlag.AlignHCenter)
        outer.addStretch(3)

    def set_recent(self, paths: list[str]):
        self.recent.clear()
        for p in paths[:5]:
            name = os.path.basename(p.rstrip("\\/")) or p
            connected = " · " + os.path.dirname(p.rstrip("\\/"))
            item = QListWidgetItem(icon("folder", self.theme["accent"], 18),
                                   name + "\n" + p)
            item.setData(Qt.ItemDataRole.UserRole, p)
            item.setToolTip(connected.strip(" ·"))
            item.setSizeHint(QSize(0, 46))
            self.recent.addItem(item)
        self.recent.setVisible(bool(paths))
        self.lbl_recent.setVisible(bool(paths))
        if paths:
            self.recent.setFixedHeight(min(5, len(paths)) * px(46) + px(8))

    def _on_recent(self, item: QListWidgetItem):
        path = item.data(Qt.ItemDataRole.UserRole)
        if path:
            self.recentChosen.emit(path)


# =====================================================================
#  主窗口
# =====================================================================
class LoadWorker(QThread):
    progress = Signal(float, str)
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, folder: str, parent=None, base_folder: Optional[str] = None,
                 base_mode: bool = False):
        super().__init__(parent)
        self.folder = folder
        self.base_folder = base_folder
        self.base_mode = bool(base_mode)
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def run(self):
        try:
            idx = PakIndex(self.folder, self.base_folder, self.base_mode)
            idx.load(lambda f, s: self.progress.emit(f, s), lambda: self._cancelled)
            self.done.emit(idx)
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(str(exc))


class WritePakWorker(QThread):
    progress = Signal(float, str)
    done = Signal(str)
    failed = Signal(str)

    def __init__(self, src: str, member: str, data: bytes, parent=None,
                 make_backup: bool = True):
        super().__init__(parent)
        self.src = src
        self.member = member
        self.data = data
        self.make_backup = bool(make_backup)
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def run(self):
        tmp = self.src + ".mos-tmp"
        try:
            rewrite_pak(self.src, tmp, self.member, self.data,
                        lambda f, s: self.progress.emit(f, s), lambda: self._cancelled)
            if self._cancelled:
                raise PakWriteError("已取消")
            bak = ""
            if self.make_backup:
                bak = self.src + ".bak-" + time.strftime("%Y%m%d-%H%M%S")
                self.progress.emit(1.0, "备份原 pak…")
                shutil.copy2(self.src, bak)
            else:
                self.progress.emit(1.0, "跳过备份，直接替换原 pak…")
            os.replace(tmp, self.src)
            self.done.emit(bak)
        except Exception as exc:  # noqa: BLE001
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass
            self.failed.emit(str(exc))


class WritePakDialog(QDialog):
    def __init__(self, parent, src: str, member: str, data: bytes,
                 make_backup: bool = True):
        super().__init__(parent)
        self.setWindowTitle("写回 pak")
        self.setFixedWidth(px(520))
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.backup = ""
        self.saved = False
        self.error = ""
        self.src = src
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 20, 22, 16)
        lay.setSpacing(12)
        title = QLabel("正在把 modobjects.xml 写回 pak", self)
        f = title.font()
        f.setPixelSize(px(14))
        f.setWeight(QFont.Weight.DemiBold)
        title.setFont(f)
        sub = QLabel(os.path.basename(src), self)
        sub.setObjectName("Mono")
        self.bar = QProgressBar(self)
        self.bar.setRange(0, 1000)
        self.bar.setValue(0)
        self.bar.setFixedHeight(px(8))
        self.msg = QLabel("准备中…", self)
        self.msg.setObjectName("Hint")
        self.btn = QPushButton("取消", self)
        self.btn.clicked.connect(self._cancel)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self.btn)
        lay.addWidget(title)
        lay.addWidget(sub)
        lay.addWidget(self.bar)
        lay.addWidget(self.msg)
        lay.addLayout(row)

        self.worker = WritePakWorker(src, member, data, self, make_backup=make_backup)
        self.worker.progress.connect(self._on_progress)
        self.worker.done.connect(self._on_done)
        self.worker.failed.connect(self._on_failed)
        QTimer.singleShot(60, self.worker.start)

    def _on_progress(self, frac: float, text: str):
        self.bar.setValue(int(max(0.0, min(1.0, frac)) * 1000))
        self.msg.setText(text)

    def _on_done(self, bak: str):
        self.backup = bak
        self.saved = True
        self.accept()

    def _on_failed(self, msg: str):
        self.error = msg
        self.reject()

    def _cancel(self):
        self.worker.cancel()
        self.btn.setEnabled(False)
        self.msg.setText("正在取消…")

    def closeEvent(self, event):
        if self.worker.isRunning():
            self.worker.cancel()
            self.worker.wait(5000)
        super().closeEvent(event)


class CaseMergeWorker(QThread):
    progress = Signal(float, str)
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, src: str, report: dict, parent=None):
        super().__init__(parent)
        self.src = src
        self.report = report
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def run(self):
        tmp = self.src + ".mos-tmp"
        try:
            rewrite_pak_case_merge(
                self.src, tmp, self.report,
                lambda f, s: self.progress.emit(f, s),
                lambda: self._cancelled)
            if self._cancelled:
                raise PakWriteError("已取消")
            bak = self.src + ".bak-" + time.strftime("%Y%m%d-%H%M%S")
            seq = 2
            while os.path.exists(bak):
                bak = self.src + ".bak-" + time.strftime("%Y%m%d-%H%M%S") + "-%d" % seq
                seq += 1
            self.progress.emit(1.0, "备份原 pak…")
            shutil.copy2(self.src, bak)
            os.replace(tmp, self.src)
            self.done.emit({"backup": bak, "report": self.report})
        except Exception as exc:  # noqa: BLE001
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass
            self.failed.emit(str(exc))


class CaseMergeProgressDialog(QDialog):
    def __init__(self, parent, pak_path: str, report: dict):
        super().__init__(parent)
        self.setWindowTitle("合并大小写目录")
        self.setFixedWidth(px(540))
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.backup = ""
        self.error = ""
        self.report = report
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 20, 22, 16)
        lay.setSpacing(12)
        title = QLabel("正在规范化 pak 内路径大小写", self)
        f = title.font()
        f.setPixelSize(px(14))
        f.setWeight(QFont.Weight.DemiBold)
        title.setFont(f)
        sub = QLabel(os.path.basename(pak_path), self)
        sub.setObjectName("Mono")
        self.bar = QProgressBar(self)
        self.bar.setRange(0, 1000)
        self.bar.setValue(0)
        self.bar.setFixedHeight(px(8))
        self.msg = QLabel("准备中…", self)
        self.msg.setObjectName("Hint")
        self.btn = QPushButton("取消", self)
        self.btn.clicked.connect(self._cancel)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self.btn)
        lay.addWidget(title)
        lay.addWidget(sub)
        lay.addWidget(self.bar)
        lay.addWidget(self.msg)
        lay.addLayout(row)

        self.worker = CaseMergeWorker(pak_path, report, self)
        self.worker.progress.connect(self._on_progress)
        self.worker.done.connect(self._on_done)
        self.worker.failed.connect(self._on_failed)
        QTimer.singleShot(60, self.worker.start)

    def _on_progress(self, frac: float, text: str):
        self.bar.setValue(int(max(0.0, min(1.0, frac)) * 1000))
        self.msg.setText(text)

    def _on_done(self, result):
        self.backup = result.get("backup", "") if isinstance(result, dict) else ""
        self.accept()

    def _on_failed(self, msg: str):
        self.error = msg
        self.reject()

    def _cancel(self):
        self.worker.cancel()
        self.btn.setEnabled(False)
        self.msg.setText("正在取消…")

    def closeEvent(self, event):
        if self.worker.isRunning():
            self.worker.cancel()
            self.worker.wait(5000)
        super().closeEvent(event)


class CaseConflictDialog(QDialog):
    """显示 pak 内只差大小写的目录/文件，并允许合并写回。"""

    def __init__(self, parent, pak_path: str, report: dict):
        super().__init__(parent)
        self.pak_path = pak_path
        self.report = report
        self.backup = ""
        self.setWindowTitle("大小写冲突 — %s" % os.path.basename(pak_path))
        self.setMinimumSize(px(780), px(560))
        self.setWindowModality(Qt.WindowModality.WindowModal)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 20, 22, 16)
        lay.setSpacing(10)
        title = QLabel("数据源中只差大小写的路径", self)
        f = title.font()
        f.setPixelSize(px(15))
        f.setWeight(QFont.Weight.DemiBold)
        title.setFont(f)
        lay.addWidget(title)

        dgroups = report.get("dir_groups", [])
        fgroups = report.get("file_groups", [])
        changed = int(report.get("renamed", 0))
        skipped = report.get("skipped", [])
        summary = ("发现 %d 组大小写重复目录，%d 组同名文件；将改写 %d 个条目。"
                   % (len(dgroups), len(fgroups), changed))
        if skipped:
            summary += "有 %d 个同名条目会保留一个，其余跳过。" % len(skipped)
        sub = QLabel(summary, self)
        sub.setObjectName("Hint")
        sub.setWordWrap(True)
        lay.addWidget(sub)

        self.tree = QTreeWidget(self)
        self.tree.setObjectName("CaseConflictTree")
        self.tree.setColumnCount(4)
        self.tree.setHeaderLabels(["类型", "不区分大小写路径", "现有变体", "规范大小写"])
        self.tree.setRootIsDecorated(False)
        self.tree.setAlternatingRowColors(True)
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.tree.header().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.tree.header().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        for g in dgroups:
            variants = " / ".join("%s（%d 项）" % (v["name"], v["count"])
                                  for v in g.get("variants", []))
            item = QTreeWidgetItem(["目录", g.get("key", ""), variants, g.get("canonical", "")])
            item.setToolTip(2, variants)
            self.tree.addTopLevelItem(item)
        for g in fgroups:
            variants = " / ".join("%s（%s）" % (v["name"], _case_size_text(v.get("size", 0)))
                                  for v in g.get("variants", []))
            item = QTreeWidgetItem(["文件", g.get("key", ""), variants, g.get("canonical", "")])
            item.setToolTip(2, variants)
            self.tree.addTopLevelItem(item)
        lay.addWidget(self.tree, 1)

        note = QLabel("合并会按“父目录优先、条目更多优先”的规则统一大小写；"
                      "写回前自动生成 .bak 备份，不改 XML 内容。", self)
        note.setObjectName("Hint")
        note.setWordWrap(True)
        lay.addWidget(note)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        btns.button(QDialogButtonBox.StandardButton.Close).setText("关闭")
        self.btn_merge = QPushButton("合并并写回 pak", self)
        self.btn_merge.setObjectName("Primary")
        self.btn_merge.setEnabled(bool(report.get("will_change")))
        self.btn_merge.clicked.connect(self._merge)
        btns.addButton(self.btn_merge, QDialogButtonBox.ButtonRole.AcceptRole)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)

    def _merge(self):
        if not self.report.get("will_change"):
            QMessageBox.information(self, "没有可合并项", "当前 pak 中没有需要处理的大小写冲突。")
            return
        dgroups = len(self.report.get("dir_groups", []))
        fgroups = len(self.report.get("file_groups", []))
        msg = ("将统一 %d 组目录、%d 组文件的大小写，并改写 pak。\n\n"
               "写回前会自动备份原 pak；是否继续？" % (dgroups, fgroups))
        if QMessageBox.question(
                self, "合并并写回 pak", msg,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        dlg = CaseMergeProgressDialog(self, self.pak_path, self.report)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.backup = dlg.backup
            self.accept()
        elif dlg.error:
            QMessageBox.critical(self, "合并失败", dlg.error)


def _case_size_text(n: int) -> str:
    n = int(n or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return ("%d %s" % (n, unit)) if unit == "B" else ("%.1f %s" % (n, unit))
        n /= 1024.0
    return str(n)


class RegistrySession:
    """主窗口中同时打开的一个注册表（objects.xml / modobjects.xml）。"""

    def __init__(self, doc: Document, index: Optional[PakIndex],
                 xml_path: str, base_dir: Optional[str], base_mode: bool,
                 title: str):
        self.doc = doc
        self.index = index
        self.xml_path = xml_path
        self.base_dir = base_dir
        self.base_mode = bool(base_mode)
        self.title = title
        self.state: Optional[dict] = None

    def key(self) -> tuple:
        if self.doc.pak_path and self.doc.member:
            return ("pak", os.path.normcase(os.path.abspath(self.doc.pak_path)),
                    self.doc.member.lower())
        if self.xml_path:
            return ("xml", os.path.normcase(os.path.abspath(self.xml_path)))
        return ("doc", id(self.doc))


class MainWindow(QMainWindow):
    loaded = Signal()

    def __init__(self, settings: Settings, initial_dir: Optional[str] = None):
        super().__init__()
        self.settings = settings
        raw_remember = settings.get("remember_layout", False)
        self.remember_layout = str(raw_remember).strip().lower() in ("true", "1", "yes", "on")
        raw_no_backup = settings.get("no_backup", "true")
        self.no_backup = str(raw_no_backup).strip().lower() in ("true", "1", "yes", "on")
        try:
            self.folder_parent_levels = max(
                0, min(5, int(settings.get("folder_parent_levels", 0))))
        except (TypeError, ValueError):
            self.folder_parent_levels = 0
        self.hide_folder_column = False
        self.theme_name = (settings.get("theme", "light") if self.remember_layout else "light")
        if self.theme_name not in THEMES:
            self.theme_name = "light"
        self.theme: dict[str, str] = dict(THEMES[self.theme_name])

        global UI_SCALE
        default_scale = default_font_scale()
        if self.remember_layout:
            font_raw = settings.get("font_scale", default_scale)
        else:
            font_raw = settings.get("font_scale_once", None)
            if font_raw not in (None, ""):
                settings.remove("font_scale_once")
        try:
            UI_SCALE = float(font_raw if font_raw not in (None, "") else default_scale)
        except (TypeError, ValueError):
            UI_SCALE = default_scale
        UI_SCALE = min(2.0, max(0.5, UI_SCALE))

        self.index: Optional[PakIndex] = None
        self._base_data_dir: Optional[str] = None
        self._base_mode = False
        self._sessions: list[RegistrySession] = []
        self._active_session: Optional[RegistrySession] = None
        self._tab_switching = False
        self._pending_new_tab = False
        self._pending_base_mode = False
        self._pending_autoload_run: Optional[str] = None
        self._run_queue: list[str] = []
        self._run_queue_active = False
        self._run_queue_total = 0
        self.doc: Optional[Document] = None
        self.current_xml_path = ""
        self.save_direct = str(settings.get("save_direct_to_source", "false")
                               ).strip().lower() in ("true", "1", "yes", "on")
        self.sort_col = -1
        self.sort_desc = False
        self.sort_scheme = DEFAULT_MAIN_SORT_SCHEME
        # 二次排序：排序方案生成基础顺序，拖动只改写这份显示顺序；
        # 再次点击当前排序方案会丢弃它并重新计算。
        self.manual_order_ids: Optional[list[int]] = None
        self.manual_order_dirty = False
        # 纯视图排序（文件夹/对象/拖动/排序方案）的撤销历史；不改 XML。
        self.view_undo_stack: list[dict] = []
        self.view_redo_stack: list[dict] = []
        raw_dir_sort = str(settings.get("nav_dir_sort", "archive"))
        self.dir_sort_mode = (raw_dir_sort if raw_dir_sort in NAV_DIR_SORT_LABELS
                              else "archive")
        self.f_pak = ""
        self.f_dir = ""
        self.f_type = ""
        self.f_gt = ""
        self.f_state = ""
        self.hidden_paks: set[str] = set()
        self.hidden_dirs: set[str] = set()
        self.hidden_types: set[str] = set()
        self.hidden_gts: set[str] = set()
        self.hidden_states: set[str] = set()
        self.hide_dupes = False
        self.dupes_only = False
        self.issue_only = False
        self.issue_ids: set[int] = set()
        self.issue_scope: Optional[str] = None
        self.focus_dir: Optional[tuple[str, str]] = None
        self._type_sig = None
        self.compact = False
        self._nav_width = px(300)
        self.nav_colors = self._load_nav_colors()
        self.nav_notes = self._load_nav_notes()
        self.nav_note_colors = self._load_nav_note_colors()
        self._folder_nav_key_cache = None
        self._pak_colors: dict[str, str] = {}
        self._dir_colors: dict[str, list[tuple[str, int, str]]] = {}
        self._rebuild_color_rules()
        self._suppress_save = False
        self._load_worker: Optional[LoadWorker] = None
        self._load_token = 0
        self._history: list[str] = []
        self._hist_pos = -1
        self._icon_registry: list[tuple[object, str, str]] = []
        self._pak_windows: list[PakTabsWindow] = []
        self._nav_dir_records: dict[str, dict[str, int]] = {}
        self._archive_refresh_worker: Optional[LoadWorker] = None
        self._archive_refresh_token = 0
        self._archive_refresh_paths: set[str] = set()
        self._archive_refresh_timer = QTimer(self)
        self._archive_refresh_timer.setSingleShot(True)
        self._archive_refresh_timer.setInterval(120)
        self._archive_refresh_timer.timeout.connect(self._refresh_archive_index)
        self._validate_timer = QTimer(self)
        self._validate_timer.setSingleShot(True)
        self._validate_timer.setInterval(350)
        self._validate_timer.timeout.connect(lambda: self.validate(quiet=True))
        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(150)
        self._filter_timer.timeout.connect(lambda: self.refresh_view(keep_selection=True))

        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(QIcon(app_logo(px(48))))
        self.resize(1620, 980)
        self.setMinimumSize(1120, 680)
        self.setAcceptDrops(True)

        self._build_ui()
        self._build_actions()
        self._build_commands()
        self._apply_theme(self.theme_name, first=True)
        self._restore_state()
        self._populate_recent()
        self._show_start()
        self.loaded.connect(self._on_run_queue_loaded)

        if initial_dir and os.path.isdir(initial_dir):
            QTimer.singleShot(120, lambda: self.open_directory(initial_dir))

    # -----------------------------------------------------------------
    #  构建界面
    # -----------------------------------------------------------------
    def _build_ui(self):
        root = QWidget(self)
        root.setObjectName("Root")
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # -- 地址栏 ---------------------------------------------------
        addr = QFrame(root)
        addr.setObjectName("AddressBar")
        addr.setFixedHeight(px(50))
        h = QHBoxLayout(addr)
        h.setContentsMargins(8, 8, 12, 6)
        h.setSpacing(2)
        self.btn_back = QToolButton(addr)
        self.btn_back.setObjectName("IconBtn")
        self.btn_back.setIcon(icon("arrow-left", self.theme["dim"], 18))
        self.btn_back.setToolTip("后退")
        self.btn_back.clicked.connect(self.go_back)
        h.addWidget(self.btn_back)
        self.btn_fwd = QToolButton(addr)
        self.btn_fwd.setObjectName("IconBtn")
        self.btn_fwd.setIcon(icon("arrow-right", self.theme["dim"], 18))
        self.btn_fwd.setToolTip("前进")
        self.btn_fwd.clicked.connect(self.go_forward)
        h.addWidget(self.btn_fwd)
        self.btn_up = QToolButton(addr)
        self.btn_up.setObjectName("IconBtn")
        self.btn_up.setIcon(icon("arrow-up", self.theme["dim"], 18))
        self.btn_up.setToolTip("上一级目录")
        self.btn_up.clicked.connect(self.go_up)
        h.addWidget(self.btn_up)
        self.btn_refresh = QToolButton(addr)
        self.btn_refresh.setObjectName("IconBtn")
        self.btn_refresh.setIcon(icon("refresh", self.theme["dim"], 18))
        self.btn_refresh.setToolTip("刷新 (Ctrl+R)")
        self.btn_refresh.clicked.connect(self.refresh_dir)
        h.addWidget(self.btn_refresh)
        h.addSpacing(6)
        self.crumb = BreadcrumbBar(self.theme, addr)
        self.crumb.browseRequested.connect(self.pick_directory)
        self.crumb.pathActivated.connect(lambda p: self.open_directory(p, record=False))
        h.addWidget(self.crumb, 1)
        h.addSpacing(8)
        self.search = QLineEdit(addr)
        self.search.setObjectName("Search")
        self.search.setPlaceholderText("搜索名称或路径")
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(px(200))
        self.search.setMaximumWidth(340)
        self.search.textChanged.connect(lambda _t: self._filter_timer.start())
        self._search_act = self.search.addAction(
            icon("search", self.theme["muted"], 15), QLineEdit.ActionPosition.LeadingPosition)
        h.addWidget(self.search)
        outer.addWidget(addr)

        # -- 命令栏 ---------------------------------------------------
        self.cmd_bar = QFrame(root)
        self.cmd_bar.setObjectName("CommandBar")
        self.cmd_bar.setFixedHeight(px(46))
        self.cmd_layout = QHBoxLayout(self.cmd_bar)
        self.cmd_layout.setContentsMargins(8, 4, 10, 4)
        self.cmd_layout.setSpacing(1)
        outer.addWidget(self.cmd_bar)

        # -- 注册表标签条 -------------------------------------------------
        self.registry_strip = QWidget(root)
        self.registry_strip.setObjectName("RegistryStrip")
        rs = QHBoxLayout(self.registry_strip)
        rs.setContentsMargins(8, 0, 8, 0)
        rs.setSpacing(2)
        self.registry_tabs = QTabBar(self.registry_strip)
        self.registry_tabs.setObjectName("RegistryTabs")
        self.registry_tabs.setExpanding(False)
        self.registry_tabs.setMovable(True)
        self.registry_tabs.setTabsClosable(True)
        self.registry_tabs.setUsesScrollButtons(True)
        self.registry_tabs.setDrawBase(False)
        self.registry_tabs.setFixedHeight(px(32))
        self.registry_tabs.currentChanged.connect(self._on_registry_tab_changed)
        self.registry_tabs.tabCloseRequested.connect(self.close_registry_tab)
        self.registry_tabs.tabMoved.connect(self._on_registry_tab_moved)
        rs.addWidget(self.registry_tabs, 1)
        self.btn_new_registry = QToolButton(self.registry_strip)
        self.btn_new_registry.setObjectName("IconBtn")
        self.btn_new_registry.setText("+")
        self.btn_new_registry.setToolTip("打开另一个注册表")
        self.btn_new_registry.setFixedSize(px(26), px(24))
        self.btn_new_registry.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(self.btn_new_registry)
        menu.addAction("打开 Data / Run 目录…", self.pick_directory)
        menu.addAction("打开 XML 文件…", self.pick_xml)
        menu.addAction("打开同游戏基础平台", self.open_base_platform)
        self.btn_new_registry.setMenu(menu)
        rs.addWidget(self.btn_new_registry)
        self.registry_strip.hide()
        outer.addWidget(self.registry_strip)

        # -- 主体 -----------------------------------------------------
        body = QWidget(root)
        bl = QHBoxLayout(body)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(0)
        self.splitter = QSplitter(Qt.Orientation.Horizontal, body)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(3)
        bl.addWidget(self.splitter)

        self.nav = NavPane(self.theme, self.splitter)
        self.nav.filterChanged.connect(self.on_nav_filter)
        self.nav.soloRequested.connect(self.on_nav_solo)
        self.nav.visibilityChanged.connect(self.on_nav_visibility)
        self.nav.pakDirRequested.connect(self.on_nav_pak_dir)
        self.nav.dirSortChanged.connect(self.on_nav_dir_sort)
        self.nav.pakOpenRequested.connect(self.open_pak_window)
        self.nav.contextRequested.connect(self.on_nav_color_context)
        self.nav.closeRequested.connect(lambda: self.act_show_nav.setChecked(False))
        self.splitter.addWidget(self.nav)

        host = QFrame(self.splitter)
        host.setObjectName("TableHost")
        hv = QVBoxLayout(host)
        hv.setContentsMargins(0, 0, 0, 0)
        hv.setSpacing(0)
        self.table_container = host
        self.center_stack = QStackedWidget(host)
        self.start_page = StartPage(self.theme, self.center_stack)
        self.start_page.pickDir.connect(self.pick_directory)
        self.start_page.openXml.connect(self.pick_xml)
        self.start_page.recentChosen.connect(self.open_directory)

        self.table_page = QWidget(self.center_stack)
        tv = QVBoxLayout(self.table_page)
        tv.setContentsMargins(0, 0, 0, 0)
        tv.setSpacing(0)
        self.table = ItemTable(self.theme, self.table_page)
        self.model = ItemModel(self.theme, self)
        # 文件夹分组固定开启，不再提供“文件夹树 / 隐藏文件夹列”切换。
        self.model.group_folders = True
        self.model.folder_parent_levels = self.folder_parent_levels
        self.model.on_edit = self.apply_field
        self.model.color_for = self.row_color
        self.model.folder_meta_for = self._folder_meta
        self.table.setModel(self.model)
        self.header = TableHeader(self.theme, self.table)
        self.table.setHorizontalHeader(self.header)
        self.header.setModel(self.model)
        self.header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.header.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.header.moveSection(6, 1)
        self.delegate = ItemDelegate(self.theme, self.table, self)
        self.table.setItemDelegate(self.delegate)
        self.table.setColumnHidden(6, self.model.group_folders or self.hide_folder_column)
        self.table.selectionModel().selectionChanged.connect(self.on_selection_changed)
        self.table.rowsDropped.connect(self.on_rows_dropped)
        self.table.rowMoveRequested.connect(self.move_row_by)
        self.table.folderToggleRequested.connect(self.toggle_folder_row)
        self.model.modelReset.connect(self._apply_folder_spans)
        self.table.deletePressed.connect(self.delete_items)
        self.table.insertPressed.connect(self.add_item)
        self.table.renamePressed.connect(self.rename_current)
        self.table.contextRequested.connect(self.show_context_menu)
        tv.addWidget(self.table, 1)
        self.issues = IssuePanel(self.theme, self.table_page)
        self.issues.selectItems.connect(self.select_items_list)
        self.issues.soloToggled.connect(self.show_only_issues)
        self.issues.issueSoloRequested.connect(self.show_only_issue)
        tv.addWidget(self.issues, 0)

        self.center_stack.addWidget(self.start_page)
        self.center_stack.addWidget(self.table_page)
        hv.addWidget(self.center_stack, 1)
        self.splitter.addWidget(host)

        self.inspector = Inspector(self.theme, self.splitter)
        self.inspector.applyRequested.connect(self.apply_field)
        self.inspector.copyPathRequested.connect(self.copy_path)
        self.inspector.openPakRequested.connect(self.locate_in_pak)
        self.inspector.openPakExternalRequested.connect(self.open_in_archiver)
        self.inspector.batchRequested.connect(self.batch_edit)
        self.inspector.parityRequested.connect(self.select_step)
        self.inspector.deleteRequested.connect(self.delete_items)
        self.inspector.duplicateRequested.connect(self.duplicate_items)
        self.inspector.invertRequested.connect(self.invert_selection)
        self.inspector.closeRequested.connect(lambda: self.act_show_details.setChecked(False))
        self.splitter.addWidget(self.inspector)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setStretchFactor(2, 0)
        self.splitter.setSizes([px(232), 980, 336])

        self.overlay = LoadingOverlay(self.theme, self.table_container)
        outer.addWidget(body, 1)

        # -- 状态栏 ---------------------------------------------------
        self.status = QStatusBar(self)
        self.status.setSizeGripEnabled(True)
        self.setStatusBar(self.status)
        self.lbl_count = QLabel("0 个项目", self)
        self.status.addWidget(self.lbl_count, 0)
        self.lbl_msg = QLabel("", self)
        self.lbl_msg.setStyleSheet("padding-left:22px")
        self.status.addWidget(self.lbl_msg, 1)
        self.lbl_stats = QLabel("", self)
        self.status.addPermanentWidget(self.lbl_stats, 0)

        self.search.setFocus()

    # -----------------------------------------------------------------
    #  动作
    # -----------------------------------------------------------------
    def _make_action(self, text: str, slot, icon_name: Optional[str] = None,
                     shortcut: Optional[str] = None, color: str = "dim",
                     table_scope: bool = False, checkable: bool = False) -> QAction:
        act = QAction(text, self)
        if icon_name:
            act.setIcon(icon(icon_name, self.theme[color]))
            self._icon_registry.append((act, icon_name, color))
        if shortcut:
            act.setShortcut(QKeySequence(shortcut))
            if table_scope:
                act.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
                self.table.addAction(act)
            else:
                act.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
        act.setCheckable(checkable)
        if slot is not None:
            act.triggered.connect(slot)
        return act

    def _build_actions(self):
        self.act_open = self._make_action("打开 Data 目录…", self.pick_directory, "folder-open", "Ctrl+O")
        self.act_open_xml = self._make_action("打开 XML 文件…", self.pick_xml, "file")
        self.act_open_archive = self._make_action("打开压缩包…", self.pick_archive, "archive")
        self.act_reload = self._make_action("重新扫描 pak", self.refresh_dir, "refresh", "Ctrl+R")
        self.act_save = self._make_action("保存", self.save_current, "save", "Ctrl+S")
        self.act_save_as = self._make_action("另存为…", lambda: self.save_xml(True), "download", "Ctrl+Shift+S")
        self.act_write_pak = self._make_action("写回 pak…", self.write_back_pak, "upload", "Ctrl+Shift+W")
        self.act_exit = self._make_action("退出", self.close)

        self.act_undo = self._make_action("撤销", self.undo, "undo", "Ctrl+Z")
        self.act_redo = self._make_action("重做", self.redo, "redo", "Ctrl+Y")
        # QAction 必须挂到窗口的 actions 上才会注册 WindowShortcut；
        # 仅创建 action + setShortcut 时，Ctrl+Z 不会触发。
        self.addAction(self.act_undo)
        self.addAction(self.act_redo)
        self.act_sort_all_pak = self._make_action(
            "所有对象按 pak 排序", self.sort_all_by_pak, "archive")
        self.act_sort_all_pak.setToolTip(
            "把当前文档的全部记录按 pak 内原始顺序重排，并清除手动二次顺序（可撤销）")
        self.act_add = self._make_action("新增记录", self.add_item, "plus", "Ins", table_scope=True)
        self.act_dup = self._make_action("复制所选", self.duplicate_items, "copy", "Ctrl+D")
        self.act_del = self._make_action("删除", self.delete_items, "trash", "Del", "danger", table_scope=True)
        self.act_batch = self._make_action("批量修改…", self.batch_edit, "wand", "Ctrl+Shift+E")
        self.act_find = self._make_action("查找与替换…", self.find_replace, "search", "Ctrl+H")
        self.act_copy = self._make_action("复制所选为文本", self.copy_rows, "copy", "Ctrl+C")

        self.act_all = self._make_action("全选", self.select_all, "select-all", "Ctrl+A")
        self.act_invert = self._make_action("反选", self.invert_selection, "layers", "Ctrl+Shift+I")
        self.act_odd = self._make_action("选奇数行", lambda: self.select_parity(True), "rows", "Ctrl+Alt+O")
        self.act_even = self._make_action("选偶数行", lambda: self.select_parity(False), "rows", "Ctrl+Alt+E")
        self.act_step = self._make_action("隔行 / 步长选择…", self.select_step, "grid", "Ctrl+Alt+S")
        self.act_clear = self._make_action("清除选择", self.clear_selection, "x", "Esc", table_scope=True)

        self.act_theme = self._make_action("深色主题", None, "moon", checkable=True)
        self.act_settings = self._make_action("设置…", self.open_settings, "settings")
        self.act_reset_settings = self._make_action("恢复默认设置…", self.confirm_reset_settings, "refresh")
        self.act_compact = self._make_action("紧凑行距", None, "rows", checkable=True)
        self.act_fit = self._make_action("列宽自适应", self.fit_columns)
        self.act_reset_cols = self._make_action("重置列宽", self.reset_columns)
        self.act_show_nav = self._make_action("导航窗格", None, "panel-left", checkable=True)
        self.act_show_details = self._make_action("详细信息", None, "panel-right", checkable=True)
        self.act_show_issues = self._make_action("校验结果", None, "check-circle", checkable=True)
        self.act_focus_search = self._make_action("搜索", lambda: self.search.setFocus(), "search", "Ctrl+F")

        self.font_actions: list[QAction] = []
        for label, value in (("50%", 0.5), ("75%", 0.75),
                             ("标准（100%）", 1.0), ("较大（115%）", 1.15),
                             ("大（130%）", 1.3), ("特大（150%）", 1.5),
                             ("超大（175%）", 1.75), ("巨大（200%）", 2.0)):
            act = QAction(label, self)
            act.setCheckable(True)
            act.setData(value)
            act.triggered.connect(lambda _checked=False, v=value: self.set_font_scale(v))
            self.font_actions.append(act)

        self.act_validate = self._make_action("校验", lambda: self.validate(quiet=False), "check-circle", "F5")
        self.act_apply_sort = self._make_action("按当前排序重写文档顺序", self.apply_sort_order, "sort")
        self.act_open_archiver = self._make_action("用压缩软件打开所在 pak", self.open_in_archiver, "archive")
        self.act_copy_path = self._make_action("复制 path", self.copy_path, "copy")
        self.act_shortcuts = self._make_action("快捷键", lambda: ShortcutsDialog(self).exec(), "info", "F1")
        self.act_about = self._make_action("关于", lambda: AboutDialog(self).exec(), "info")

        self.sort_scheme_actions: dict[str, QAction] = {}
        for key, label in MAIN_SORT_MODES:
            act = QAction(label, self)
            act.triggered.connect(lambda _checked=False, k=key: self.set_sort_scheme(k))
            act.setCheckable(True)
            self.sort_scheme_actions[key] = act
        self.act_sort_doc = self.sort_scheme_actions["archive"]
        self.sort_actions: list[QAction] = []
        for i, (_key, label, _w) in enumerate(ItemModel.COLS):
            a = QAction(label, self)
            a.triggered.connect(lambda _c=False, col=i: self.set_sort(col))
            self.sort_actions.append(a)

        self.menu_new = QMenu(self)
        self.menu_new.addAction(self.act_add)
        self.menu_new.addAction(self.act_dup)

        self.menu_select = QMenu(self)
        for a in (self.act_all, self.act_invert):
            self.menu_select.addAction(a)
        self.menu_select.addSeparator()
        for a in (self.act_odd, self.act_even, self.act_step):
            self.menu_select.addAction(a)
        self.menu_select.addSeparator()
        self.menu_select.addAction(self.act_clear)

        self.menu_sort = QMenu(self)
        self.menu_sort.aboutToShow.connect(self._update_sort_menu)
        head_scheme = self.menu_sort.addAction("排序方案")
        head_scheme.setEnabled(False)
        for key, _label in MAIN_SORT_MODES:
            self.menu_sort.addAction(self.sort_scheme_actions[key])
        self.menu_sort.addSeparator()
        head_columns = self.menu_sort.addAction("按列排序")
        head_columns.setEnabled(False)
        for a in self.sort_actions:
            self.menu_sort.addAction(a)
        self.menu_sort.addSeparator()
        self.menu_sort.addAction(self.act_sort_all_pak)

        self.menu_view = QMenu(self)
        self.menu_view.addAction(self.act_settings)
        self.menu_view.addAction(self.act_reset_settings)
        self.menu_view.addSeparator()
        self.menu_view.addAction(self.act_sort_all_pak)
        self.menu_view.addSeparator()
        self.menu_view.addAction(self.act_compact)
        self.menu_view.addAction(self.act_theme)
        self.menu_font = QMenu("字体大小", self)
        for act in self.font_actions:
            self.menu_font.addAction(act)
        self.menu_view.addMenu(self.menu_font)
        self.menu_view.addSeparator()
        self.menu_view.addAction(self.act_fit)
        self.menu_view.addAction(self.act_reset_cols)
        self.menu_view.addSeparator()
        self.menu_view.addAction(self.act_show_nav)
        self.menu_view.addAction(self.act_show_details)
        self.menu_view.addAction(self.act_show_issues)
        self.menu_view.addSeparator()
        self.menu_view.addAction(self.act_focus_search)

        self.menu_more = QMenu(self)
        self.menu_more.addAction(self.act_open)
        self.menu_more.addAction(self.act_open_xml)
        self.menu_more.addAction(self.act_open_archive)
        self.menu_more.addAction(self.act_reload)
        self.menu_more.addSeparator()
        self.menu_more.addAction(self.act_save)
        self.menu_more.addAction(self.act_save_as)
        self.menu_more.addAction(self.act_write_pak)
        self.menu_more.addSeparator()
        self.menu_more.addAction(self.act_validate)
        self.menu_more.addSeparator()
        self.menu_more.addAction(self.act_open_archiver)
        self.menu_more.addAction(self.act_copy_path)
        self.menu_more.addSeparator()
        self.menu_more.addAction(self.act_shortcuts)
        self.menu_more.addAction(self.act_about)
        self.menu_more.addSeparator()
        self.menu_more.addAction(self.act_exit)

        self._icon_registry.append((self.act_open, "folder-open", "dim"))
        self.act_show_details.setChecked(True)
        self.act_show_nav.setChecked(True)
        self.act_show_issues.setChecked(True)
        self.act_theme.toggled.connect(self.toggle_theme)
        self.act_compact.toggled.connect(self.toggle_compact)
        self.act_show_nav.toggled.connect(self.toggle_nav)
        self.act_show_details.toggled.connect(self.toggle_details)
        self.act_show_issues.toggled.connect(self.toggle_issues)
        self.header.sectionClicked.connect(self.on_header_clicked)
        self.header.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.header.customContextMenuRequested.connect(self._header_menu)

    def _cmd(self, text: str, icon_name: str, slot=None, menu: Optional[QMenu] = None,
             tooltip: Optional[str] = None, instant: bool = False) -> QToolButton:
        btn = QToolButton(self.cmd_bar)
        btn.setObjectName("CmdMenu" if menu is not None else "Cmd")
        btn.setText(text)
        btn.setIcon(icon(icon_name, self.theme["dim"], 16))
        btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        btn.setMinimumHeight(px(30))
        if menu is not None:
            btn.setMenu(menu)
            mode = (QToolButton.ToolButtonPopupMode.InstantPopup if instant
                    else QToolButton.ToolButtonPopupMode.MenuButtonPopup)
            btn.setPopupMode(mode)
        if slot is not None:
            btn.clicked.connect(slot)
        if tooltip:
            btn.setToolTip(tooltip)
        self._icon_registry.append((btn, icon_name, "dim"))
        return btn

    def _build_commands(self):
        lay = self.cmd_layout
        self.btn_nav = QToolButton(self.cmd_bar)
        self.btn_nav.setObjectName("Cmd")
        self.btn_nav.setText("导航")
        self.btn_nav.setIcon(icon("panel-left", self.theme["dim"], 16))
        self.btn_nav.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.btn_nav.setMinimumHeight(px(30))
        self.btn_nav.setCheckable(True)
        self.btn_nav.setChecked(self.act_show_nav.isChecked())
        self.btn_nav.setToolTip("显示 / 隐藏左侧导航窗格")
        self.btn_nav.toggled.connect(self.act_show_nav.setChecked)
        self.act_show_nav.toggled.connect(self.btn_nav.setChecked)
        self._icon_registry.append((self.btn_nav, "panel-left", "dim"))
        lay.addWidget(self.btn_nav)
        lay.addWidget(self._vsep())
        self.btn_new = self._cmd("新建", "plus", None, self.menu_new, "新增记录（Insert）", instant=True)
        lay.addWidget(self.btn_new)
        self.btn_batch = self._cmd("批量修改", "wand", self.batch_edit, None, "批量修改字段 (Ctrl+Shift+E)")
        lay.addWidget(self.btn_batch)
        self.btn_find = self._cmd("查找", "search", self.find_replace, None, "查找与替换 (Ctrl+H)")
        lay.addWidget(self.btn_find)
        self.btn_del = self._cmd("删除", "trash", self.delete_items, None, "删除所选 (Delete)")
        lay.addWidget(self.btn_del)
        lay.addWidget(self._vsep())
        self.btn_select = self._cmd("选择", "select-all", None, self.menu_select, "全选 / 反选 / 隔行选择", instant=True)
        lay.addWidget(self.btn_select)
        self.btn_view = self._cmd("查看", "grid", None, self.menu_view, "视图选项", instant=True)
        lay.addWidget(self.btn_view)
        lay.addWidget(self._vsep())
        self.btn_more = self._cmd("更多", "more", None, self.menu_more, "更多操作", instant=True)
        lay.addWidget(self.btn_more)
        lay.addStretch(1)
        self.btn_undo = QToolButton(self.cmd_bar)
        self.btn_undo.setObjectName("IconBtn")
        self.btn_undo.setIcon(icon("undo", self.theme["dim"], 17))
        self.btn_undo.setToolTip("撤销 (Ctrl+Z)")
        self.btn_undo.clicked.connect(self.undo)
        lay.addWidget(self.btn_undo)
        self.btn_redo = QToolButton(self.cmd_bar)
        self.btn_redo.setObjectName("IconBtn")
        self.btn_redo.setIcon(icon("redo", self.theme["dim"], 17))
        self.btn_redo.setToolTip("重做 (Ctrl+Y)")
        self.btn_redo.clicked.connect(self.redo)
        lay.addWidget(self.btn_redo)
        lay.addSpacing(6)
        self.btn_save = QPushButton("保存", self.cmd_bar)
        self.btn_save.setObjectName("Primary")
        self.btn_save.setMinimumHeight(px(30))
        self.btn_save.setIcon(icon("save", self.theme["accent_text"], 15))
        self.btn_save.clicked.connect(self.save_current)
        lay.addWidget(self.btn_save)
        self.chk_save_original = QCheckBox("写回原 XML", self.cmd_bar)
        self.chk_save_original.setMinimumHeight(px(30))
        self.chk_save_original.setToolTip(
            "勾选后点“保存”直接写回原 XML：从 pak 打开时写回 pak 内的原条目，"
            "从外部 XML 打开时覆盖原文件；都会先生成备份。不勾选则另存为单独的 XML。")
        self.chk_save_original.setChecked(self.save_direct)
        self.chk_save_original.toggled.connect(self.set_save_direct)
        lay.addWidget(self.chk_save_original)
        self._update_save_tip()
        self.btn_details = QToolButton(self.cmd_bar)
        self.btn_details.setObjectName("Cmd")
        self.btn_details.setDefaultAction(self.act_show_details)
        self.btn_details.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.btn_details.setMinimumHeight(px(30))
        lay.addWidget(self.btn_details)

    def _vsep(self) -> QFrame:
        sep = QFrame(self.cmd_bar)
        sep.setObjectName("VSep")
        sep.setFixedSize(1, 20)
        return sep

    # -----------------------------------------------------------------
    #  导航数据
    # -----------------------------------------------------------------
    def _pak_dir_index(self, p: PakInfo):
        """包内完整目录表：小写相对路径 -> 直属文件数 / 显示路径。"""
        cache = getattr(self, "_pak_dir_cache", None)
        if cache is None:
            cache = {}
            self._pak_dir_cache = cache
        key = (getattr(p, "path", ""), getattr(p, "mtime", 0), getattr(p, "size", 0))
        if key in cache:
            return cache[key]
        files: dict[str, int] = {}
        names: dict[str, str] = {}
        order: dict[str, int] = {}
        order_seq = 0

        def put(low: str, display: str):
            nonlocal order_seq
            old = names.get(low)
            if old is None or (display[:1].isupper() and not old[:1].isupper()):
                names[low] = display
            files.setdefault(low, 0)
            if low not in order:
                order[low] = order_seq
                order_seq += 1

        root_files = 0
        try:
            with zipfile.ZipFile(p.path) as z:
                for raw_name in z.namelist():
                    raw = (raw_name or "").replace("\\", "/").strip("/")
                    is_dir = (raw_name or "").replace("\\", "/").endswith("/")
                    if not raw:
                        continue
                    parts = [x for x in raw.split("/") if x]
                    if not parts:
                        continue
                    upto = len(parts) + 1 if is_dir else len(parts)
                    for i in range(1, upto):
                        low = "/".join(parts[:i]).lower()
                        put(low, "/".join(parts[:i]))
                        if not is_dir:
                            files[low] = files.get(low, 0) + 1
                    if not is_dir and len(parts) == 1:
                        root_files += 1
        except (zipfile.BadZipFile, OSError, NotImplementedError):
            pass

        if not files:
            for name, count in getattr(p, "top_dirs", {}).items():
                low = name.lower()
                put(low, name)
                files[low] = files.get(low, 0) + int(count)
            root_files = max(root_files, getattr(p, "root_files", 0))
        cache[key] = (files, names, root_files, order)
        return cache[key]

    def _nav_dir_key(self, value: str) -> str:
        pak, _, folder = value.partition("\n")
        if folder == ROOT_DIR_LABEL:
            folder = ""
        return pak + "\n" + folder.replace("\\", "/").strip("/").lower()

    def _item_dir_key(self, it: Item) -> str:
        raw_detail = (it.detail or "").replace("\\", "/")
        raw_path = (it.path or "").replace("\\", "/").strip("/")
        if raw_detail.strip("/") and raw_detail.endswith(("/", "\\")):
            folder = raw_detail.strip("/")
        else:
            parts = [x for x in raw_path.split("/") if x]
            folder = "/".join(parts[:-1])
        return (it.pak or "") + "\n" + folder.lower()

    def _dir_hidden(self, it: Item) -> bool:
        key = self._item_dir_key(it)
        pak, _, folder = key.partition("\n")
        if pak in self.hidden_paks:
            return True
        for hidden in self.hidden_dirs:
            hp, _, hd = hidden.partition("\n")
            if hp != pak:
                continue
            if folder == hd or (hd and folder.startswith(hd + "/")):
                return True
        return False

    def _pak_visible(self, pak: str) -> bool:
        if pak in self.hidden_paks:
            return False
        if self.focus_dir is not None and self.focus_dir[0] != pak:
            return False
        return True

    def _nav_dir_visible(self, pak: str, value: str) -> bool:
        if pak in self.hidden_paks:
            return False
        key = self._nav_dir_key(value)
        if key in self.hidden_dirs:
            return False
        if self.focus_dir is not None:
            focus_pak, focus_folder = self.focus_dir
            if pak != focus_pak:
                return False
            folder = key.partition("\n")[2]
            if focus_folder:
                return (folder == focus_folder or folder.startswith(focus_folder + "/")
                        or focus_folder.startswith(folder + "/"))
            return not folder
        return True

    def _all_type_values(self) -> set[str]:
        return {it.type or "（空）" for it in (self.doc.items if self.doc else [])}

    def _all_gt_values(self) -> set[str]:
        return {it.game_type or "（空）" for it in (self.doc.items if self.doc else [])}

    def _all_state_values(self) -> set[str]:
        return {it.state for it in (self.doc.items if self.doc else [])}

    def _selected_value(self, focus: str, hidden: set[str], extra: bool = False) -> str:
        return focus if focus else ("__none__" if (hidden or extra) else "")

    def _sorted_nav_entries(self, entries):
        """按当前数据源排序模式排列同级导航项。"""
        mode = getattr(self, "dir_sort_mode", "count_desc")
        out = list(entries)
        if mode == "name_asc":
            out.sort(key=lambda e: (natural_sort_key(e.sort_label), e.value))
        elif mode == "name_desc":
            out.sort(key=lambda e: (natural_sort_key(e.sort_label), e.value), reverse=True)
        elif mode == "count_asc":
            out.sort(key=lambda e: (e.count, natural_sort_key(e.sort_label), e.value))
        elif mode == "archive":
            out.sort(key=lambda e: (getattr(e, "sort_index", 0),
                                    natural_sort_key(e.sort_label), e.value))
        else:  # count_desc：保持默认行为
            out.sort(key=lambda e: (-e.count, natural_sort_key(e.sort_label), e.value))
        return out

    def _pak_children(self, p: PakInfo, doc: Document) -> list[NavEntry]:
        """pak 内文件夹树；只显示 ZIP 中真实存在的文件夹。

        XML 记录可能带有近似/缺失路径（例如 data2 的 squads 记录），
        这些路径不应在数据源树里生成本不存在的文件夹节点；记录仍可在
        “状态”筛选和主表中查看。
        """
        rec_counts = Counter()
        root_records = 0

        files, names, root_files, dir_order = self._pak_dir_index(p)
        real_dirs = set(files) | set(names)

        for it in doc.items:
            if it.pak != p.path:
                continue
            detail_raw = (it.detail or "").replace("\\", "/")
            detail = detail_raw.strip("/")
            if detail and detail_raw.endswith("/"):
                folder = detail
            else:
                raw = (it.path or "").replace("\\", "/").strip("/")
                parts = [x for x in raw.split("/") if x]
                folder = "/".join(parts[:-1])
            if not folder:
                root_records += 1
                continue
            low = folder.lower()
            if low not in real_dirs:
                continue
            rec_counts[low] += 1

        dir_names = dict(names)

        # 补全父目录：即使某个中间目录没有直接文件，也要能展开。
        for low in list(set(files) | set(dir_names)):
            parts = low.split("/")
            for i in range(1, len(parts)):
                parent = "/".join(parts[:i])
                files.setdefault(parent, 0)
                if parent not in dir_names:
                    dir_names[parent] = "/".join(parts[:i])

        nodes: dict[str, dict] = {}
        for low in set(files) | set(dir_names):
            display = dir_names.get(low) or low
            nodes[low] = {
                "key": low,
                "display": display,
                "label": display.rsplit("/", 1)[-1],
                "files": files.get(low, 0),
                "records": rec_counts.get(low, 0),
                "order": dir_order.get(low, 0),
                "children": [],
            }
        roots = []
        for low, node in nodes.items():
            parent = low.rsplit("/", 1)[0] if "/" in low else ""
            if parent and parent in nodes:
                nodes[parent]["children"].append(node)
            elif not parent:
                roots.append(node)

        def aggregate(node: dict):
            total_files = node["files"]
            total_records = node["records"]
            for child in node["children"]:
                f, r = aggregate(child)
                total_files += f
                total_records += r
            node["total_files"] = total_files
            node["total_records"] = total_records
            return total_files, total_records

        def make_entry(node: dict) -> NavEntry:
            child_entries = self._sorted_nav_entries(
                [make_entry(c) for c in node["children"]])
            display = node["display"]
            value = p.path + "\n" + display
            note = self._nav_node_note("pakdir", value)
            label = self._nav_node_label("pakdir", value, node["label"])
            tip = "%s%s\n%d 个文件 · %d 条记录\n单击筛选，双击打开压缩包" % (
                display, ("（备注：%s）" % note) if note else "",
                node["total_files"], node["total_records"])
            return NavEntry(
                value, label, node["total_records"],
                "folder", "dim", tip,
                children=child_entries,
                tint=self._nav_node_tint("pakdir", value),
                sort_label=node["label"],
                base_label=node["label"], note=note,
                note_color=self._nav_note_color("pakdir", value),
                visible=self._nav_dir_visible(p.path, value),
                sort_index=node["order"])

        for node in roots:
            aggregate(node)
        children = self._sorted_nav_entries([make_entry(node) for node in roots])
        if root_files:
            value = p.path + "\n" + ROOT_DIR_LABEL
            note = self._nav_node_note("pakdir", value)
            label = self._nav_node_label("pakdir", value, ROOT_DIR_LABEL)
            children.append(NavEntry(
                value, label, root_records, "file", "muted",
                "%s%s\n%d 个文件 · %d 条记录\n单击筛选，双击打开压缩包"
                % (ROOT_DIR_LABEL, ("（备注：%s）" % note) if note else "",
                   root_files, root_records),
                tint=self._nav_node_tint("pakdir", value),
                sort_label=ROOT_DIR_LABEL,
                base_label=ROOT_DIR_LABEL, note=note,
                note_color=self._nav_note_color("pakdir", value),
                visible=self._nav_dir_visible(p.path, value),
                sort_index=len(dir_order) + 1))
        children = self._sorted_nav_entries(children)
        self._nav_dir_records[p.path] = {
            e.value.partition("\n")[2].casefold(): e.count
            for e in self._iter_nav_entries(children)
        }
        return children

    def _type_signature(self):
        if not self.doc:
            return ()
        return (
            tuple(sorted(Counter(it.type or "（空）" for it in self.doc.items).items())),
            tuple(sorted(Counter(it.game_type or "（空）" for it in self.doc.items).items())),
        )

    def _sync_type_sections(self):
        """类型/游戏类型分布变化时刷新左侧分类和编辑下拉值。

        自定义类型（例如 XML 里的 1、2、3）也必须作为独立分类出现。
        """
        if not self.doc or not hasattr(self, "table"):
            return
        sig = self._type_signature()
        if sig == self._type_sig:
            return
        self._type_sig = sig
        self.table.type_values = sorted({it.type for it in self.doc.items if it.type})
        self.table.gt_values = sorted({it.game_type for it in self.doc.items if it.game_type})
        self._populate_nav()

    def _populate_nav(self):
        if not self.doc:
            self.nav.set_sections([], {})
            return
        doc = self.doc
        sections: list[tuple[str, str, list[NavEntry]]] = []
        self._nav_dir_values: dict[str, list[str]] = {}
        if self.index is not None:
            counts = Counter(it.pak for it in doc.items)
            entries = [NavEntry("", "全部", len(doc.items), "layers", "muted",
                                visible=(not self.hidden_paks and not self.hidden_dirs
                                         and self.focus_dir is None))]
            for p in self.index.paks:
                note = self._nav_node_note("pak", p.path)
                display_name = p.name + ("（基础）" if getattr(p, "role", "mod") == "base" else "")
                label = self._nav_node_label("pak", p.path, display_name)
                children = self._pak_children(p, doc)
                self._nav_dir_values[p.path] = [
                    e.value for e in self._iter_nav_entries(children)]
                tip = "%s%s\n单击只看此 pak；眼睛图标控制显示/隐藏；双击打开压缩包" % (
                    p.path, ("（备注：%s）" % note) if note else "")
                if getattr(p, "role", "mod") == "base":
                    tip = "基础平台 pak\n" + tip
                entries.append(NavEntry(
                    p.path, label, counts.get(p.path, 0), "archive", "dim",
                    tip,
                    children=children,
                    tint=self._nav_node_tint("pak", p.path),
                    sort_label=p.name,
                    base_label=display_name, note=note,
                    note_color=self._nav_note_color("pak", p.path),
                    visible=self._pak_visible(p.path)))
            # “全部”和 pak 列表保持索引/文件名顺序；排序菜单只作用于 pak 内文件夹。
            sections.append(("pak", "数据源", entries))
        types = Counter(it.type or "（空）" for it in doc.items)
        self.hidden_types &= set(types)
        entries = [NavEntry("", "全部", len(doc.items), "layers", "muted",
                            visible=not self.hidden_types)]
        for value, count in sorted(types.items(), key=lambda kv: (-kv[1], kv[0])):
            entries.append(NavEntry(value, value, count, type_icon_name(value),
                                    TYPE_COLORS.get(value, "muted"),
                                    visible=value not in self.hidden_types))
        sections.append(("type", "类型", entries))
        gts = Counter(it.game_type or "（空）" for it in doc.items)
        self.hidden_gts &= set(gts)
        entries = [NavEntry("", "全部", len(doc.items), "layers", "muted",
                            visible=not self.hidden_gts)]
        for value, count in sorted(gts.items(), key=lambda kv: (-kv[1], kv[0])):
            entries.append(NavEntry(value, value, count, "tag", "dim",
                                    visible=value not in self.hidden_gts))
        sections.append(("gt", "游戏类型", entries))
        selected_dir = (self.f_pak + "\n" + self.f_dir) if (self.f_pak and self.f_dir) else ""
        self.nav.set_sections(sections, {
            "pak": self.f_pak or ("__none__" if (self.hidden_paks or self.hidden_dirs) else ""),
            "pakdir": selected_dir,
            "type": self._selected_value(self.f_type, self.hidden_types),
            "gt": self._selected_value(self.f_gt, self.hidden_gts)},
            sort_mode=self.dir_sort_mode)

    def _iter_nav_entries(self, entries):
        for entry in entries:
            yield entry
            yield from self._iter_nav_entries(entry.children)

    def _refresh_nav_visibility(self):
        scroll = self.nav.scroll.verticalScrollBar().value()
        self._populate_nav()
        self.nav.scroll.verticalScrollBar().setValue(scroll)
        self.refresh_view(keep_selection=False)

    def on_nav_dir_sort(self, mode: str):
        """数据源“排序”下拉：切换同级 pak / 文件夹排序。"""
        if mode not in NAV_DIR_SORT_LABELS or mode == self.dir_sort_mode:
            return
        self.dir_sort_mode = mode
        self.settings.set("nav_dir_sort", mode)
        for win in list(self._pak_windows):
            try:
                win.set_dir_sort_mode(mode)
            except RuntimeError:
                pass
        # 让菜单先关闭，再重建导航，避免在 QMenu 的 trigger 回调里销毁自身。
        QTimer.singleShot(0, self._apply_nav_dir_sort)

    def _apply_nav_dir_sort(self):
        if not self.doc:
            return
        scroll = self.nav.scroll.verticalScrollBar().value()
        self._populate_nav()
        self.nav.scroll.verticalScrollBar().setValue(scroll)

    def _clear_nav_focus(self):
        self.f_pak = self.f_dir = self.f_type = self.f_gt = self.f_state = ""
        self.focus_dir = None
        self.dupes_only = False

    def on_nav_visibility(self, kind: str, value: str, visible: bool):
        """眼睛图标：同组可同时显示多个分类。"""
        had_focus = self.focus_dir is not None
        self._clear_nav_focus()
        if had_focus:
            # 退出“只看文件夹”时，数据源/文件夹的临时隔离集合一并解除；
            # 类型/游戏类型/状态的眼睛选择仍然保留。
            self.hidden_paks.clear()
            self.hidden_dirs.clear()
        if kind == "pak":
            if not value:
                if visible:
                    self.hidden_paks.clear()
                    self.hidden_dirs.clear()
                else:
                    self.hidden_paks = {p.path for p in (self.index.paks if self.index else [])}
                    self.hidden_dirs.clear()
            elif visible:
                self.hidden_paks.discard(value)
                self.hidden_dirs = {k for k in self.hidden_dirs
                                    if k.partition("\n")[0] != value}
            else:
                self.hidden_paks.add(value)
        elif kind == "pakdir":
            key = self._nav_dir_key(value)
            if visible:
                self.hidden_dirs.discard(key)
            else:
                self.hidden_dirs.add(key)
        elif kind == "type":
            values = self._all_type_values()
            if not value:
                if visible:
                    self.hidden_types.clear()
                else:
                    self.hidden_types = set(values)
            elif visible:
                self.hidden_types.discard(value)
            else:
                self.hidden_types.add(value)
        elif kind == "gt":
            values = self._all_gt_values()
            if not value:
                if visible:
                    self.hidden_gts.clear()
                else:
                    self.hidden_gts = set(values)
            elif visible:
                self.hidden_gts.discard(value)
            else:
                self.hidden_gts.add(value)
        elif kind == "state":
            values = self._all_state_values()
            if value == "dupe":
                self.hide_dupes = not visible
            elif not value:
                if visible:
                    self.hidden_states.clear()
                    self.hide_dupes = False
                else:
                    self.hidden_states = set(values)
                    self.hide_dupes = True
            elif visible:
                self.hidden_states.discard(value)
            else:
                self.hidden_states.add(value)
        self._refresh_nav_visibility()
        self._set_status("显示 %d / %d 条记录" % (len(self.model.rows),
                                                  len(self.doc.items) if self.doc else 0))

    def on_nav_solo(self, kind: str, value: str):
        """Alt+单击导航项：只看这一项（Photoshop 式独显）。"""
        if self.doc is None:
            return
        if kind == "pakdir":
            path, dirname = value.split("\n", 1)
            self.on_nav_pak_dir(path, dirname)
        else:
            self.on_nav_filter(kind, value)

    def on_nav_filter(self, kind: str, value: str):
        self._clear_nav_focus()
        if kind == "pak":
            self.f_pak = value
            self.hidden_dirs.clear()
            if value:
                paths = {p.path for p in (self.index.paks if self.index else [])}
                self.hidden_paks = paths - {value}
            else:
                self.hidden_paks.clear()
        elif kind == "type":
            self.f_type = value
            values = self._all_type_values()
            self.hidden_types = (values - {value}) if value else set()
        elif kind == "gt":
            self.f_gt = value
            values = self._all_gt_values()
            self.hidden_gts = (values - {value}) if value else set()
        elif kind == "state":
            self.f_state = value
            values = self._all_state_values()
            if value == "dupe":
                self.hidden_states.clear()
                self.hide_dupes = False
                self.dupes_only = True
            elif value:
                self.hidden_states = values - {value}
                self.hide_dupes = False
                self.dupes_only = False
            else:
                self.hidden_states.clear()
                self.hide_dupes = False
                self.dupes_only = False
        self._refresh_nav_visibility()
        if kind == "state" and value == "dupe":
            groups = sum(1 for c in self.doc.dupe_names.values() if c > 1) if self.doc else 0
            self._set_status("已只看：重复名称 %d 条 · %d 组" % (len(self.model.rows), groups))
        elif value:
            self._set_status("已只看：%s = %s" % ({"pak": "pak", "type": "类型", "gt": "游戏类型",
                                                  "state": "状态"}[kind], value))
        else:
            self._set_status("已显示全部%s" % {"pak": "数据源", "type": "类型", "gt": "游戏类型",
                                               "state": "状态"}[kind])

    def on_nav_pak_dir(self, path: str, dirname: str):
        self._clear_nav_focus()
        self.hidden_paks = ({p.path for p in (self.index.paks if self.index else [])} - {path})
        self.hidden_dirs.clear()
        folder = "" if dirname == ROOT_DIR_LABEL else dirname.replace("\\", "/").strip("/").lower()
        self.focus_dir = (path, folder)
        self.f_pak = path
        self.f_dir = dirname
        self._refresh_nav_visibility()
        self._set_status("已只看：%s / %s · %d 条记录"
                         % (os.path.basename(path), dirname, len(self.model.rows)))

    # -----------------------------------------------------------------
    #  数据源节点着色 / 备注
    # -----------------------------------------------------------------
    def _load_nav_notes(self) -> dict[str, str]:
        raw = self.settings.get("nav_notes_b64", "")
        if raw:
            data = decode_settings_json(raw)
        else:
            raw = self.settings.get("nav_notes", "")
            if not raw:
                return {}
            data = decode_settings_json(raw)
        if not isinstance(data, dict):
            return {}
        out = {}
        for key, value in data.items():
            if not isinstance(key, str) or not isinstance(value, str):
                continue
            if not (key.startswith("pak:") or key.startswith("dir:")):
                continue
            # 旧版本曾因 QSettings 的 Unicode 编码问题写出超长 key，
            # 这里直接丢弃，避免再次把巨型数据写回 INI。
            if len(key) > 1024:
                continue
            note = " ".join(value.split()).strip()
            if note:
                out[key] = note[:80]
            if len(out) >= 2000:
                break
        return out

    def _save_nav_notes(self):
        clean = {}
        for key, value in self.nav_notes.items():
            if isinstance(key, str) and isinstance(value, str) \
                    and key.startswith(("pak:", "dir:")) and len(key) <= 1024:
                note = " ".join(value.split()).strip()
                if note:
                    clean[key] = note[:80]
            if len(clean) >= 2000:
                break
        self.nav_notes = clean
        self.settings.set("nav_notes_b64", encode_settings_json(clean))
        # 清掉旧格式，防止旧版本的巨型值继续存在。
        self.settings.set("nav_notes", "")
        self._folder_nav_key_cache = None

    def _schedule_nav_refresh(self):
        """延迟重建导航树，避免在右键菜单仍打开时销毁它的锚点。"""
        if getattr(self, "_nav_refresh_pending", False):
            return
        self._nav_refresh_pending = True
        QTimer.singleShot(0, self._refresh_nav_if_idle)

    def _close_nav_popup(self):
        """选项已确定时先收起右键菜单，避免刷新树时菜单再次弹出。"""
        for _ in range(3):
            popup = QApplication.activePopupWidget()
            if not isinstance(popup, QMenu):
                break
            popup.close()

    def _refresh_nav_if_idle(self):
        if QApplication.activePopupWidget() is not None:
            QTimer.singleShot(100, self._refresh_nav_if_idle)
            return
        self._nav_refresh_pending = False
        self._populate_nav()

    def _load_nav_note_colors(self) -> dict[str, str]:
        raw = self.settings.get("nav_note_colors_b64", "")
        if raw:
            data = decode_settings_json(raw)
        else:
            raw = self.settings.get("nav_note_colors", "")
            if not raw:
                return {}
            data = decode_settings_json(raw)
        if not isinstance(data, dict):
            return {}
        out = {}
        for key, value in data.items():
            if not isinstance(key, str) or not isinstance(value, str):
                continue
            if not (key.startswith("pak:") or key.startswith("dir:")):
                continue
            if len(key) > 1024:
                continue
            color = QColor(value)
            if color.isValid():
                out[key] = color.name()
            if len(out) >= 2000:
                break
        return out

    def _save_nav_note_colors(self):
        clean = {}
        for key, value in self.nav_note_colors.items():
            if isinstance(key, str) and isinstance(value, str) \
                    and key.startswith(("pak:", "dir:")) and len(key) <= 1024:
                color = QColor(value)
                if color.isValid():
                    clean[key] = color.name()
            if len(clean) >= 2000:
                break
        self.nav_note_colors = clean
        self.settings.set("nav_note_colors_b64", encode_settings_json(clean))
        self.settings.set("nav_note_colors", "")
        self._folder_nav_key_cache = None

    def _nav_note_color(self, kind: str, value: str) -> str:
        return self.nav_note_colors.get(self._nav_note_key(kind, value), "")

    def _pick_nav_note_color(self, kind: str, value: str):
        if not self._nav_node_note(kind, value):
            return
        self._close_nav_popup()
        initial = QColor(self._nav_note_color(kind, value) or "#B45309")
        color = QColorDialog.getColor(initial, self, "选择备注文字颜色")
        if color.isValid():
            self._set_nav_note_color(kind, value, color.name())

    def _set_nav_note_color(self, kind: str, value: str, color: str):
        if not self._nav_node_note(kind, value):
            return
        self._close_nav_popup()
        before = self._view_state()
        self.nav_note_colors[self._nav_note_key(kind, value)] = QColor(color).name()
        self._save_nav_note_colors()
        self._refresh_folder_meta()
        self._schedule_nav_refresh()
        self._set_status("已设置备注文字颜色：%s" % color)
        self._push_view_action("设置标签文字颜色", before)

    def _clear_nav_note_color(self, kind: str, value: str):
        self._close_nav_popup()
        key = self._nav_note_key(kind, value)
        if key not in self.nav_note_colors:
            return
        before = self._view_state()
        self.nav_note_colors.pop(key, None)
        self._save_nav_note_colors()
        self._refresh_folder_meta()
        self._schedule_nav_refresh()
        self._set_status("已恢复备注文字的默认颜色")
        self._push_view_action("清除标签文字颜色", before)

    def _nav_note_key(self, kind: str, value: str) -> str:
        return ("pak:" if kind == "pak" else "dir:") + value

    def _nav_node_note(self, kind: str, value: str) -> str:
        return self.nav_notes.get(self._nav_note_key(kind, value), "")

    def _nav_node_label(self, kind: str, value: str, base: str) -> str:
        note = self._nav_node_note(kind, value)
        return "%s（%s）" % (base, note) if note else base

    def _folder_nav_value_for(self, pak: str, path: str) -> str:
        """把主列表文件夹映射到数据源“包内文件夹”的同一个 key。"""
        pak = pak or ""
        folder = (path or "").replace("\\", "/").strip("/")
        if not folder:
            folder = ROOT_DIR_LABEL
        target = (pak.casefold(), folder.casefold())
        cache = getattr(self, "_folder_nav_key_cache", None)
        if cache is None:
            cache = {}
            for mapping in (self.nav_notes, self.nav_note_colors, self.nav_colors):
                for key in mapping:
                    if not key.startswith("dir:"):
                        continue
                    raw = key[4:]
                    if "\n" not in raw:
                        continue
                    raw_pak, raw_folder = raw.split("\n", 1)
                    raw_folder = raw_folder.replace("\\", "/").strip("/") or ROOT_DIR_LABEL
                    cache[(raw_pak.casefold(), raw_folder.casefold())] = raw
            self._folder_nav_key_cache = cache
        return cache.get(target, "%s\n%s" % (pak, folder))

    def _folder_nav_value(self, entry: FolderEntry) -> str:
        return self._folder_nav_value_for(entry.pak, entry.path)

    def _folder_meta(self, pak: str, path: str) -> tuple[str, str, str]:
        """主列表文件夹标题使用的标签、标签文字颜色和底色。"""
        value = self._folder_nav_value_for(pak, path)
        key = self._nav_note_key("pakdir", value)
        return (self.nav_notes.get(key, ""),
                self.nav_note_colors.get(key, ""),
                self.nav_colors.get(self._nav_color_key("pakdir", value), ""))

    def _refresh_folder_meta(self):
        model = getattr(self, "model", None)
        if model is not None and hasattr(model, "refresh_folder_meta"):
            model.refresh_folder_meta()

    def edit_folder_label(self, entry: FolderEntry):
        if entry is None:
            return
        self._close_nav_popup()
        value = self._folder_nav_value(entry)
        current = self._nav_node_note("pakdir", value)
        text, ok = QInputDialog.getText(
            self, "自定义文件夹标签",
            "输入标签（显示为“原名（标签）”，留空则清除）：",
            text=current)
        if not ok:
            return
        before = self._view_state()
        note = " ".join(text.split()).strip()
        key = self._nav_note_key("pakdir", value)
        if note:
            self.nav_notes[key] = note[:80]
            self._set_status("已设置文件夹标签：%s（%s）"
                             % (entry.label, note[:80]))
        else:
            self.nav_notes.pop(key, None)
            self.nav_note_colors.pop(key, None)
            self._save_nav_note_colors()
            self._set_status("已清除文件夹标签")
        self._save_nav_notes()
        self._refresh_folder_meta()
        self._schedule_nav_refresh()
        self._push_view_action("设置文件夹标签", before)

    def clear_folder_label(self, entry: FolderEntry):
        if entry is None:
            return
        self._close_nav_popup()
        value = self._folder_nav_value(entry)
        key = self._nav_note_key("pakdir", value)
        if key not in self.nav_notes:
            return
        before = self._view_state()
        self.nav_notes.pop(key, None)
        self.nav_note_colors.pop(key, None)
        self._save_nav_notes()
        self._save_nav_note_colors()
        self._refresh_folder_meta()
        self._schedule_nav_refresh()
        self._set_status("已清除文件夹标签")
        self._push_view_action("清除文件夹标签", before)

    def _nav_base_label(self, kind: str, value: str) -> str:
        if kind == "pak":
            return os.path.basename(value)
        if "\n" in value:
            return value.split("\n", 1)[1].rsplit("/", 1)[-1]
        return value

    def edit_nav_note(self, kind: str, value: str):
        if self.doc is None or kind not in ("pak", "pakdir") or not value:
            return
        self._close_nav_popup()
        current = self._nav_node_note(kind, value)
        text, ok = QInputDialog.getText(
            self, "文件夹备注",
            "输入备注（显示为“名称（备注）”，留空则清除）：",
            text=current)
        if not ok:
            return
        before = self._view_state()
        note = " ".join(text.split()).strip()
        key = self._nav_note_key(kind, value)
        if note:
            self.nav_notes[key] = note[:80]
            self._set_status("已添加备注：%s（%s）" % (self._nav_base_label(kind, value), note[:80]))
        else:
            self.nav_notes.pop(key, None)
            self.nav_note_colors.pop(key, None)
            self._save_nav_note_colors()
            self._set_status("已清除备注")
        self._save_nav_notes()
        self._refresh_folder_meta()
        self._schedule_nav_refresh()
        self._push_view_action("设置备注", before)

    def clear_nav_note(self, kind: str, value: str):
        self._close_nav_popup()
        key = self._nav_note_key(kind, value)
        if key in self.nav_notes:
            before = self._view_state()
            self.nav_notes.pop(key, None)
            self.nav_note_colors.pop(key, None)
            self._save_nav_notes()
            self._save_nav_note_colors()
            self._refresh_folder_meta()
            self._schedule_nav_refresh()
            self._set_status("已清除备注")
            self._push_view_action("清除备注", before)

    def _load_nav_colors(self) -> dict[str, str]:
        raw = self.settings.get("nav_colors_b64", "")
        if raw:
            data = decode_settings_json(raw)
        else:
            raw = self.settings.get("nav_colors", "")
            if not raw:
                return {}
            data = decode_settings_json(raw)
        if not isinstance(data, dict):
            return {}
        out = {}
        for key, value in data.items():
            if not isinstance(key, str) or not isinstance(value, str):
                continue
            if not (key.startswith("pak:") or key.startswith("dir:")):
                continue
            if len(key) > 1024:
                continue
            if QColor(value).isValid():
                out[key] = QColor(value).name()
            if len(out) >= 2000:
                break
        return out

    def _save_nav_colors(self):
        clean = {}
        for key, value in self.nav_colors.items():
            if isinstance(key, str) and isinstance(value, str) \
                    and key.startswith(("pak:", "dir:")) and len(key) <= 1024:
                color = QColor(value)
                if color.isValid():
                    clean[key] = color.name()
            if len(clean) >= 2000:
                break
        self.nav_colors = clean
        self.settings.set("nav_colors_b64", encode_settings_json(clean))
        self.settings.set("nav_colors", "")
        self._folder_nav_key_cache = None

    def _nav_color_key(self, kind: str, value: str) -> str:
        return ("pak:" if kind == "pak" else "dir:") + value

    def _nav_node_tint(self, kind: str, value: str) -> str:
        return self.nav_colors.get(self._nav_color_key(kind, value), "")

    def _rebuild_color_rules(self):
        self._pak_colors = {}
        self._dir_colors = {}
        for key, color in self.nav_colors.items():
            if key.startswith("pak:"):
                path = key[4:]
                if path:
                    self._pak_colors[path] = color
            elif key.startswith("dir:"):
                raw = key[4:]
                if "\n" not in raw:
                    continue
                path, folder = raw.split("\n", 1)
                folder = folder.replace("\\", "/").strip("/")
                is_root = folder == ROOT_DIR_LABEL
                low = "" if is_root else folder.lower()
                depth = 0 if is_root else low.count("/") + 1
                self._dir_colors.setdefault(path, []).append((low, depth, color, is_root))
        for rules in self._dir_colors.values():
            rules.sort(key=lambda r: (-r[1], -len(r[0])))

    def _blend_nav_color(self, color: str) -> Optional[QColor]:
        base = QColor(color)
        if not base.isValid():
            return None
        surface = QColor(self.theme.get("surface", "#FFFFFF"))
        alpha = 0.42 if self.theme_name == "light" else 0.45
        return QColor(
            int(round(surface.red() * (1 - alpha) + base.red() * alpha)),
            int(round(surface.green() * (1 - alpha) + base.green() * alpha)),
            int(round(surface.blue() * (1 - alpha) + base.blue() * alpha)),
        )

    def row_color(self, item: Item) -> Optional[QColor]:
        if not self.nav_colors:
            return None
        pak = item.pak or ""
        rel = (item.detail or item.path or "").replace("\\", "/").strip("/").lower()
        for low, _depth, color, is_root in self._dir_colors.get(pak, ()):
            if is_root:
                if rel and "/" not in rel:
                    return self._blend_nav_color(color)
            elif rel == low or rel.startswith(low + "/"):
                return self._blend_nav_color(color)
        color = self._pak_colors.get(pak)
        return self._blend_nav_color(color) if color else None

    def _color_icon(self, color: str) -> QIcon:
        pm = QPixmap(px(14), px(14))
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(QPen(QColor(self.theme["border"]), 1))
        p.setBrush(QColor(color))
        p.drawRoundedRect(1, 1, px(12), px(12), 3, 3)
        p.end()
        return QIcon(pm)

    def _build_nav_context_menu(self, kind: str, value: str) -> Optional[QMenu]:
        if kind not in ("pak", "pakdir") or not value:
            return None
        if kind == "pak":
            label = os.path.basename(value)
        else:
            label = value.split("\n", 1)[1] if "\n" in value else value
        key = self._nav_color_key(kind, value)
        current = self.nav_colors.get(key, "")
        menu = QMenu(self)
        head = menu.addAction("数据源：%s" % label)
        head.setEnabled(False)
        act_jump = menu.addAction(icon("arrow-right", self.theme.get("accent", "#3B82F6"), 16),
                                   "跳转到主窗口")
        act_jump.setToolTip("滚动到主列表中对应的同名文件夹并选中")
        act_jump.triggered.connect(lambda: self.jump_to_main_folder(kind, value))
        menu.addSeparator()
        note = self._nav_node_note(kind, value)
        act_note = menu.addAction("编辑备注…" if note else "添加备注…")
        act_note.setToolTip("例如给 Tanks 添加备注“坦克”，节点显示为 Tanks（坦克）")
        act_note.triggered.connect(lambda: self.edit_nav_note(kind, value))
        if note:
            act_clear_note = menu.addAction("清除备注")
            act_clear_note.triggered.connect(lambda: self.clear_nav_note(kind, value))
            nc = self._nav_note_color(kind, value)
            sub_note_color = menu.addMenu("备注文字颜色")
            for name, color in NOTE_COLORS:
                act = sub_note_color.addAction(self._color_icon(color), name)
                if nc.lower() == color.lower():
                    act.setCheckable(True)
                    act.setChecked(True)
                act.triggered.connect(
                    lambda _checked=False, c=color: self._set_nav_note_color(kind, value, c))
            sub_note_color.addSeparator()
            custom_note = sub_note_color.addAction("自定义颜色…")
            custom_note.triggered.connect(lambda: self._pick_nav_note_color(kind, value))
            reset_note = sub_note_color.addAction("恢复默认颜色")
            reset_note.setEnabled(bool(nc))
            reset_note.triggered.connect(lambda: self._clear_nav_note_color(kind, value))
        menu.addSeparator()
        sub = menu.addMenu("添加颜色")
        for name, color in NAV_COLORS:
            act = sub.addAction(self._color_icon(color), name)
            if current.lower() == color.lower():
                act.setCheckable(True)
                act.setChecked(True)
            act.triggered.connect(
                lambda _checked=False, c=color: self._set_nav_color(kind, value, c))
        sub.addSeparator()
        custom = sub.addAction("自定义颜色…")
        custom.triggered.connect(lambda: self._pick_nav_color(kind, value))
        menu.addSeparator()
        clear = menu.addAction("清除颜色")
        clear.setEnabled(bool(current))
        clear.triggered.connect(lambda: self._clear_nav_color(kind, value))
        if kind == "pak":
            menu.addSeparator()
            act_case = menu.addAction("合并大小写重复目录…")
            act_case.setToolTip("扫描此 pak 中只差大小写的目录/文件，统一后写回；自动备份")
            act_case.triggered.connect(lambda: self.check_case_conflicts(value))
        return menu

    def jump_to_main_folder(self, kind: str, value: str, allow_clear: bool = True):
        """在左侧导航右键“跳转到主窗口”：选中并滚动到同名文件夹分组。"""
        if self.doc is None or self.model.rowCount() == 0:
            self._set_status("主窗口没有可定位的记录")
            return
        pak_path, _sep, dir_name = (value or "").partition("\n")
        if not pak_path:
            return
        target_dir = None
        if kind == "pakdir":
            target_dir = ("" if dir_name == ROOT_DIR_LABEL
                          else dir_name.replace("\\", "/").strip("/").casefold())
        pak_base = os.path.basename(pak_path).casefold()

        def pak_matches(entry_pak: str) -> bool:
            entry_pak = (entry_pak or "").casefold()
            return entry_pak == pak_path.casefold() or os.path.basename(entry_pak) == pak_base

        row = -1
        for r in range(self.model.rowCount()):
            entry = self.model.folder_at(r)
            if entry is None or not pak_matches(entry.pak):
                continue
            if target_dir is not None and entry.path.casefold() != target_dir:
                continue
            row = r
            break
        if row >= 0:
            shown = dir_name if kind == "pakdir" else os.path.basename(pak_path)
            self._jump_select_row(row, "已定位到主窗口：%s" % (shown or ROOT_DIR_LABEL))
            return

        # 主列表只给“有直接记录的叶子文件夹”建分组行；左侧导航里的
        # 父目录（如 units/Technics/Allies/Tanks）本身没有记录行时，
        # 跳到它下面第一个可见的子文件夹分组，而不是报“未找到”。
        if target_dir:
            prefix = target_dir.rstrip("/") + "/"
            for r in range(self.model.rowCount()):
                entry = self.model.folder_at(r)
                if entry is None or not pak_matches(entry.pak):
                    continue
                if entry.path.casefold().startswith(prefix):
                    self._jump_select_row(
                        r, "已定位到主窗口：%s → %s"
                        % (dir_name or ROOT_DIR_LABEL, entry.display_label))
                    return

        # 关闭“文件夹树”时没有分组行，退回到该文件夹的第一条记录。
        fallback = None
        for item in self.model.rows:
            if not pak_matches(item.pak):
                continue
            folder = item_folder_path(item).casefold()
            if target_dir is None:
                fallback = item
                break
            if folder == target_dir or (
                    target_dir and folder.startswith(target_dir.rstrip("/") + "/")):
                fallback = item
                break
        if fallback is not None:
            row = self.model.row_of(fallback)
            if row >= 0:
                self._jump_select_row(
                    row, "已定位到主窗口：%s" % (
                        dir_name if kind == "pakdir" else os.path.basename(pak_path)))
                return

        # 目标被搜索/眼睛筛选隐藏时，清除筛选后再定位；只清一次，避免递归。
        if allow_clear and self._has_filter() and self._target_in_doc(
                target_dir, pak_matches):
            self._clear_jump_filters(clear_issue=True)
            self._populate_nav()
            self.jump_to_main_folder(kind, value, allow_clear=False)
            return
        self._set_status("主窗口未找到同名文件夹（可能被筛选隐藏）")

    def _target_in_doc(self, target_dir, pak_matches) -> bool:
        """目标文件夹在完整文档中是否存在（忽略当前筛选）。"""
        if self.doc is None:
            return False
        for it in self.doc.items:
            if not pak_matches(it.pak):
                continue
            if target_dir is None:
                return True
            folder = item_folder_path(it).casefold()
            if folder == target_dir or (
                    target_dir and folder.startswith(target_dir.rstrip("/") + "/")):
                return True
        return False

    def _clear_jump_filters(self, clear_issue: bool = False):
        """跳转兜底：清除会隐藏目标文件夹的搜索和筛选。"""
        self.search.blockSignals(True)
        self.search.clear()
        self.search.blockSignals(False)
        self._filter_timer.stop()
        self._clear_nav_focus()
        self.hidden_paks.clear()
        self.hidden_dirs.clear()
        self.hidden_types.clear()
        self.hidden_gts.clear()
        self.hidden_states.clear()
        self.hide_dupes = False
        self.dupes_only = False
        if clear_issue and self.issue_only:
            self.issue_only = False
            self.issue_ids = set()
            self.issue_scope = None
            if hasattr(self, "issues"):
                self.issues.set_solo_checked(False)
                self.issues.set_active_issue(None)
        self.refresh_view(keep_selection=False)

    def _jump_select_row(self, row: int, status: str):
        """菜单关闭后再选中/滚动，避免弹出菜单抢走焦点导致跳转看起来没反应。"""
        def apply():
            entry = self.model.folder_at(row)
            if isinstance(entry, FolderEntry) and not entry.expanded:
                if self.model.toggle_folder(row):
                    self._apply_folder_spans()
                    rows = self.model.select_keys({entry.key})
                    if rows:
                        row2 = rows[0]
                    else:
                        row2 = row
                else:
                    row2 = row
            else:
                row2 = row
            self._select_rows([row2], scroll=True)
            self.table.setFocus()
            self.raise_()
            self.activateWindow()
            self._set_status(status)

        self._set_status(status)
        QTimer.singleShot(0, apply)

    def _nav_values_for_pak(self, pak_path: str) -> list[str]:
        wanted = (pak_path or "").casefold()
        for path, values in self._nav_dir_values.items():
            if path.casefold() == wanted:
                return values
        return []

    def locate_nav_folder(self, pak_path: str, folder_path: str) -> bool:
        """在主列表中定位记录/文件夹，并展开、选中左侧数据源大纲节点。"""
        if self.doc is None or self.index is None:
            self._set_status("没有可定位的数据源大纲")
            return False
        pak_path = pak_path or (self.doc.pak_path if self.doc else "") or ""
        if not pak_path:
            self._set_status("这条记录没有关联的 pak，无法定位数据源大纲")
            return False
        wanted = self._folder_nav_value_for(pak_path, folder_path)
        actual = next(
            (v for v in self._nav_values_for_pak(pak_path)
             if v.casefold() == wanted.casefold()),
            None)
        folder_label = (folder_path or "").replace("\\", "/").strip("/") or ROOT_DIR_LABEL
        if actual is None:
            self._set_status("数据源大纲中没有对应文件夹：%s" % folder_label)
            return False

        pak, _sep, dir_name = actual.partition("\n")
        if not self.act_show_nav.isChecked():
            self.act_show_nav.setChecked(True)
        # 展开父级链；目标节点本身保持原有展开状态，避免无谓地铺开大量子目录。
        self.nav.expanded_paks.add(pak)
        if dir_name and dir_name != ROOT_DIR_LABEL:
            parts = [p for p in dir_name.split("/") if p]
            for i in range(1, len(parts)):
                self.nav.expanded_paks.add(pak + "\n" + "/".join(parts[:i]))
        self._populate_nav()
        item = self.nav.select_pakdir(actual)
        if item is None:
            self._set_status("数据源大纲节点未生成：%s" % (dir_name or ROOT_DIR_LABEL))
            return False
        self._set_status("已定位到数据源大纲：%s" % (dir_name or ROOT_DIR_LABEL))
        return True

    def locate_folder_in_nav(self, entry):
        if entry is None:
            return
        self.locate_nav_folder(entry.pak, entry.path)

    def locate_selected_in_nav(self):
        items = self.selected_items()
        if not items:
            self._set_status("没有选中记录")
            return
        folders = {item_folder_key(it) for it in items}
        if len(folders) != 1:
            self._set_status("所选记录来自多个文件夹，无法定位到单个数据源大纲节点")
            return
        it = items[0]
        pak = (it.pak or (self.doc.pak_path if (self.doc and self.doc.pak_path) else ""))
        self.locate_nav_folder(pak, item_folder_path(it))

    def on_nav_color_context(self, kind: str, value: str):
        menu = self._build_nav_context_menu(kind, value)
        if menu is not None:
            menu.exec_(QCursor.pos())

    def check_case_conflicts(self, pak_path: str):
        if not pak_path or not os.path.isfile(pak_path):
            QMessageBox.warning(self, "找不到 pak", pak_path or "（空路径）")
            return
        if self.doc and self.doc.dirty:
            if not self._confirm_discard():
                return
        self._set_status("正在扫描大小写冲突…")
        try:
            report = scan_pak_case_conflicts(pak_path)
        except Exception as exc:  # noqa: BLE001
            self._set_status("大小写扫描失败")
            QMessageBox.critical(self, "扫描失败", str(exc))
            return
        if not report.get("dir_groups") and not report.get("file_groups"):
            self._set_status("未发现大小写冲突")
            QMessageBox.information(
                self, "大小写冲突",
                "此 pak 中没有发现只差大小写的目录或文件。")
            return
        dlg = CaseConflictDialog(self, pak_path, report)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            if dlg.backup:
                self._set_status("已合并大小写冲突 · 备份：%s" % os.path.basename(dlg.backup))
            self.refresh_dir()

    def _pick_nav_color(self, kind: str, value: str):
        self._close_nav_popup()
        key = self._nav_color_key(kind, value)
        initial = QColor(self.nav_colors.get(key, "#FFD966"))
        color = QColorDialog.getColor(initial, self, "选择颜色")
        if color.isValid():
            self._set_nav_color(kind, value, color.name())

    def _set_nav_color(self, kind: str, value: str, color: str):
        self._close_nav_popup()
        before = self._view_state()
        self.nav_colors[self._nav_color_key(kind, value)] = QColor(color).name()
        self._save_nav_colors()
        self._rebuild_color_rules()
        self.model.refresh_all()
        self._refresh_folder_meta()
        self._schedule_nav_refresh()
        self._set_status("已添加颜色：%s" % color)
        self._push_view_action("设置颜色标记", before)

    def _clear_nav_color(self, kind: str, value: str):
        self._close_nav_popup()
        key = self._nav_color_key(kind, value)
        if key not in self.nav_colors:
            return
        before = self._view_state()
        self.nav_colors.pop(key, None)
        self._save_nav_colors()
        self._rebuild_color_rules()
        self.model.refresh_all()
        self._refresh_folder_meta()
        self._schedule_nav_refresh()
        self._set_status("已清除颜色标记")
        self._push_view_action("清除颜色标记", before)

    # -----------------------------------------------------------------
    #  主题
    # -----------------------------------------------------------------
    def _apply_theme(self, name: str, first: bool = False):
        self.theme_name = name if name in THEMES else "light"
        self.theme.clear()
        self.theme.update(THEMES[self.theme_name])
        app = QApplication.instance()
        if app:
            apply_palette(app, self.theme)
            app.setStyleSheet(build_qss(self.theme))
        for widget, icon_name, color in self._icon_registry:
            widget.setIcon(icon(icon_name, self.theme[color]))
        if hasattr(self, "btn_save"):
            self.btn_save.setIcon(icon("save", self.theme["accent_text"], 15))
        if hasattr(self, "search"):
            self._search_act.setIcon(icon("search", self.theme["muted"], 15))
        if hasattr(self, "registry_tabs"):
            self.registry_tabs.setStyleSheet(
                "QTabBar::tab:selected { color: %s; border-bottom: 2px solid %s; }"
                % (self.theme["accent"], self.theme["accent"]))
        if hasattr(self, "crumb"):
            self.crumb.theme = self.theme
            self.crumb.btn_home.setIcon(icon("folder", self.theme["accent"], 18))
            self.crumb.set_path(self.crumb._path)
        if hasattr(self, "table"):
            self.table.viewport().update()
            self.header.viewport().update()
        self.act_theme.blockSignals(True)
        self.act_theme.setChecked(self.theme_name == "dark")
        self.act_theme.setText("浅色主题" if self.theme_name == "dark" else "深色主题")
        self.act_theme.blockSignals(False)
        if hasattr(self, "inspector") and self.inspector.current_item:
            self.inspector.update_live_path(self.inspector.current_item)
        self._populate_nav()
        self._populate_nav_icons()
        if hasattr(self, "start_page"):
            self.start_page.btn_dir.setIcon(icon("folder-open", self.theme["accent_text"], 16))
            self.start_page.btn_xml.setIcon(icon("file", self.theme["dim"], 15))
            self._populate_recent()
        if self.remember_layout:
            self.settings.set("theme", self.theme_name)
        if first:
            self.search.setFocus()

    def _populate_nav_icons(self):
        """主题切换后刷新导航图标配色。"""
        self.nav.btn_close.setIcon(icon("chevron-left", self.theme["muted"], 15))
        for sec in getattr(self.nav, "sections", []):
            for item in sec.items:
                if item.kind == "type":
                    name = type_icon_name(item.value)
                    color = TYPE_COLORS.get(item.value, "muted")
                elif item.kind == "gt":
                    name, color = "tag", "dim"
                elif item.kind == "pak":
                    name, color = "archive", "dim"
                elif item.kind == "pakdir":
                    if item.label == ROOT_DIR_LABEL:
                        name, color = "file", "muted"
                    else:
                        name, color = "folder", "dim"
                else:
                    name = {"exact": "check-circle", "approx": "alert", "missing": "x-circle",
                            "empty": "file", "unknown": "info"}.get(item.value, "layers")
                    color = {"exact": "ok", "approx": "warn", "missing": "danger"}.get(item.value, "muted")
                item.icon_label.setPixmap(icon(name, self.theme.get(color, color), 16).pixmap(px(16), px(16)))

    def toggle_theme(self, _checked=False):
        self._apply_theme("light" if self.theme_name == "dark" else "dark")

    def toggle_compact(self, _checked=False):
        self.compact = bool(self.act_compact.isChecked())
        self.table.verticalHeader().setDefaultSectionSize(px(28 if self.compact else 32))

    def toggle_nav(self, checked=False):
        visible = bool(checked)
        if not visible:
            sizes = self.splitter.sizes()
            if len(sizes) >= 3 and sizes[0] > 0:
                self._nav_width = sizes[0]
            self.nav.setVisible(False)
            return
        self.nav.setVisible(True)
        sizes = self.splitter.sizes()
        if len(sizes) >= 3:
            width = max(self.nav.minimumWidth(), min(self._nav_width, self.nav.maximumWidth()))
            if sizes[0] < width:
                sizes[0] = width
                self.splitter.setSizes(sizes)

    def toggle_details(self, checked=False):
        self.inspector.setVisible(bool(checked))

    def toggle_issues(self, checked=False):
        if checked and self.issues.issues:
            self.issues.show()
        elif not checked:
            self.issues.hide()

    # -----------------------------------------------------------------
    #  窗口状态
    # -----------------------------------------------------------------
    def _restore_state(self):
        if self.remember_layout:
            geo = self.settings.get("geometry")
            if geo:
                try:
                    self.restoreGeometry(geo)
                except Exception:
                    pass
            sizes = self.settings.get("splitter")
            if sizes:
                try:
                    vals = [int(x) for x in str(sizes).split(",")]
                    if len(vals) == 3:
                        self.splitter.setSizes(vals)
                except Exception:
                    pass
            actual = self.splitter.sizes()
            if len(actual) >= 3 and actual[0] > 0:
                self._nav_width = actual[0]
            widths = self.settings.get("columns3")
            applied = False
            if widths:
                try:
                    vals = [int(x) for x in str(widths).split(",")]
                    if len(vals) in (6, 7) and sum(vals) > 700 and all(v >= 40 for v in vals):
                        for i, w in enumerate(vals[:6]):
                            if i != 4:
                                self.table.setColumnWidth(i, w)
                        self.table.setColumnWidth(6, vals[6] if len(vals) == 7 else 240)
                        applied = True
                except Exception:
                    applied = False
            if not applied:
                for i, w in enumerate([52, 300, 102, 120, 480, 90, 240]):
                    self.table.setColumnWidth(i, w)
            self.act_show_details.blockSignals(True)
            self.act_show_details.setChecked(bool(self.settings.get("show_details", "true") in (True, "true", 1)))
            self.act_show_details.blockSignals(False)
            self.inspector.setVisible(self.act_show_details.isChecked())
            self.act_show_nav.blockSignals(True)
            self.act_show_nav.setChecked(bool(self.settings.get("show_nav", "true") in (True, "true", 1)))
            self.act_show_nav.blockSignals(False)
            self.nav.setVisible(self.act_show_nav.isChecked())
            self.act_compact.blockSignals(True)
            self.act_compact.setChecked(bool(self.settings.get("compact", "false") in (True, "true", 1)))
            self.act_compact.blockSignals(False)
            self.toggle_compact()
        else:
            for i, w in enumerate([52, 300, 102, 120, 480, 90, 240]):
                self.table.setColumnWidth(i, w)
            self.act_show_details.setChecked(True)
            self.inspector.setVisible(True)
            self.act_show_nav.setChecked(True)
            self.nav.setVisible(True)
            self.act_compact.setChecked(False)
            self.toggle_compact()
        self.crumb.set_path("")
        self._sync_font_actions()

    def _sync_font_actions(self):
        for act in getattr(self, "font_actions", []):
            act.setChecked(abs(float(act.data()) - UI_SCALE) < 0.001)

    def _clear_layout_settings(self):
        for key in ("geometry", "splitter", "columns3", "show_details", "show_nav",
                    "show_issues", "compact", "theme", "font_scale", "font_scale_once",
                    "folder_parent_levels", "hide_folder_column"):
            self.settings.remove(key)

    def open_settings(self):
        dlg = SettingsDialog(self.remember_layout, self.no_backup,
                             self.folder_parent_levels, self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        if dlg.result_action == "reset":
            self.reset_settings()
            return
        remember = dlg.remember()
        no_backup = dlg.no_backup()
        parent_levels = dlg.folder_parent_levels()
        changed = False
        if remember != self.remember_layout:
            self.remember_layout = remember
            self.settings.set("remember_layout", remember)
            changed = True
            if remember:
                self.settings.remove("font_scale_once")
                self.settings.set("font_scale", UI_SCALE)
                self._save_state()
                self._set_status("已开启界面记忆，下次启动恢复当前布局")
            else:
                self._clear_layout_settings()
                self.settings.set("remember_layout", False)
                self._set_status("已关闭界面记忆，下次启动使用默认布局")
        if no_backup != self.no_backup:
            self.no_backup = no_backup
            self.settings.set("no_backup", no_backup)
            changed = True
            self._set_status("写回 pak / 保存 XML：%s .bak 备份"
                             % ("不生成" if no_backup else "生成"))
        if parent_levels != self.folder_parent_levels:
            self.folder_parent_levels = parent_levels
            self.model.folder_parent_levels = parent_levels
            self.settings.set("folder_parent_levels", parent_levels)
            self.refresh_view(keep_selection=False)
            changed = True
            self._set_status("文件夹树父级层数：%d" % parent_levels)
        if changed:
            self.settings.sync()

    def reset_settings(self):
        self._clear_layout_settings()
        self.settings.remove("no_backup")
        self.settings.remove("nav_dir_sort")
        self.remember_layout = False
        self.no_backup = True
        self.folder_parent_levels = 0
        self.model.folder_parent_levels = 0
        self.hide_folder_column = False
        self.model.group_folders = True
        self.table.setColumnHidden(6, True)
        self.dir_sort_mode = "archive"
        self.settings.set("remember_layout", False)
        self.settings.sync()
        self._suppress_save = True
        self._set_status("已恢复默认设置，正在重启…")
        QTimer.singleShot(250, lambda: self._restart_app(False))

    def confirm_reset_settings(self):
        res = QMessageBox.question(
            self, "恢复默认设置",
            "确定恢复默认界面设置？\n\n"
            "窗口位置、面板宽度、列宽、字体缩放、主题和窗格显示状态会清除，"
            "界面记忆会关闭；最近打开的目录会保留。程序将重新启动。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if res == QMessageBox.StandardButton.Yes:
            self.reset_settings()

    def set_font_scale(self, value: float):
        value = min(2.0, max(0.5, float(value)))
        if abs(value - UI_SCALE) < 0.001:
            self._sync_font_actions()
            return
        if self.doc and self.doc.dirty:
            if not self._confirm_discard():
                self._sync_font_actions()
                return
        if self.remember_layout:
            self.settings.set("font_scale", value)
        else:
            self.settings.set("font_scale_once", value)
        self.settings.sync()
        self._set_status("正在应用字体大小并重启…")
        QTimer.singleShot(250, self._restart_app)

    def _restart_app(self, save_state: bool = True):
        from PySide6.QtCore import QProcess
        if getattr(sys, "frozen", False):
            program, args = sys.executable, list(sys.argv[1:])
        else:
            program = sys.executable
            args = [os.path.abspath(sys.argv[0])] + list(sys.argv[1:])
        if self.crumb._path and "--dir" not in args:
            args += ["--dir", self.crumb._path]
        if save_state:
            self._save_state()
        ok = QProcess.startDetached(program, args)
        if not ok:
            QMessageBox.warning(self, "重启失败", "请手动关闭程序后重新打开，设置会生效。")
            return
        QApplication.quit()

    def _record_dir(self, folder: str):
        folder = (folder or "").strip()
        if not folder or not os.path.isdir(folder):
            return
        key = os.path.normcase(os.path.normpath(folder))
        self.settings.set("last_dir", folder)
        rec = self.settings.get("recent", []) or []
        if isinstance(rec, str):
            rec = [rec]
        recent = [x for x in rec
                  if isinstance(x, str) and os.path.normcase(os.path.normpath(x)) != key]
        recent.insert(0, folder)
        self.settings.set("recent", recent[:8])
        self._populate_recent()

    def _populate_recent(self):
        rec = self.settings.get("recent", []) or []
        if isinstance(rec, str):
            rec = [rec]
        out: list[str] = []
        seen: set[str] = set()
        for p in rec:
            if not isinstance(p, str):
                continue
            p = p.strip().strip('"')
            if not p or not os.path.isdir(p):
                continue
            key = os.path.normcase(os.path.normpath(p))
            if key in seen:
                continue
            try:
                has_pak = any(n.lower().endswith(".pak") for n in os.listdir(p))
            except OSError:
                has_pak = False
            if not has_pak:
                continue
            seen.add(key)
            out.append(p)
        if out != rec:
            self.settings.set("recent", out)
        self.start_page.set_recent(out)

    def _show_start(self):
        if not hasattr(self, "start_page"):
            return
        self.center_stack.setCurrentWidget(self.start_page)
        self.issues.hide()
        self.lbl_count.setText("未打开文档")
        self.lbl_msg.setText("请选择 Run 或 Data 目录（Ctrl+O；Run 自动识别基础平台与 mod 注册表）")
        self.lbl_stats.setText("")
        if hasattr(self, "inspector"):
            self.inspector.show_items([], self.model, 0, "")
        self._update_title()
        self._update_actions()

    def _save_state(self):
        self.settings.set("remember_layout", self.remember_layout)
        if self.remember_layout and not getattr(self, "_suppress_save", False):
            self.settings.set("geometry", self.saveGeometry())
            self.settings.set("splitter", ",".join(str(x) for x in self.splitter.sizes()))
            self.settings.set("columns3", ",".join(str(self.table.columnWidth(i)) for i in range(self.model.columnCount())))
            self.settings.set("theme", self.theme_name)
            self.settings.set("show_details", self.act_show_details.isChecked())
            self.settings.set("show_nav", self.act_show_nav.isChecked())
            self.settings.set("show_issues", self.act_show_issues.isChecked())
            self.settings.set("compact", self.act_compact.isChecked())
        self.settings.set("last_dir", self.crumb._path or str(self.settings.get("last_dir", DEFAULT_DIR)))
        self.settings.sync()

    # -----------------------------------------------------------------
    #  加载
    # -----------------------------------------------------------------
    def pick_directory(self):
        from PySide6.QtWidgets import QFileDialog
        start = self.crumb._path or str(self.settings.get("last_dir", DEFAULT_DIR))
        d = QFileDialog.getExistingDirectory(self, "选择 Run 或包含 *.pak 的 Data 目录", start)
        if d:
            self.open_directory(d)

    def pick_xml(self):
        from PySide6.QtWidgets import QFileDialog
        start = self.crumb._path or str(self.settings.get("last_dir", DEFAULT_DIR))
        path, _ = QFileDialog.getOpenFileName(self, "打开 modobjects.xml", start,
                                              "XML 文件 (*.xml);;所有文件 (*.*)")
        if path:
            self.open_xml_file(path)

    def open_base_platform(self):
        """从当前 mod/Data 或 Run/data 找到同级 Run\\data，并作为新标签打开。"""
        current = self.crumb._path or (self.index.folder if self.index else "")
        root = detect_platform_root(current) if current else None
        if not root:
            self.pick_directory()
            return
        self.open_directory(os.path.join(root, "data"), record=True)

    def pick_archive(self):
        start = self.crumb._path or str(self.settings.get("last_dir", DEFAULT_DIR))
        path, _ = QFileDialog.getOpenFileName(
            self, "打开压缩包", start, "压缩包 (*.pak *.zip);;所有文件 (*.*)")
        if path:
            self.open_pak_window(path)

    def open_pak_window(self, path: str, member: str = ""):
        path = os.path.abspath((path or "").strip().strip('"'))
        if not os.path.isfile(path):
            QMessageBox.warning(self, "文件不存在", path)
            return
        for win in list(self._pak_windows):
            try:
                if win.isVisible():
                    win.open_path(path, member=member)
                    win.raise_()
                    win.activateWindow()
                    return
            except RuntimeError:
                pass
        win = PakTabsWindow(path, self.theme, self,
                            sort_mode=self.dir_sort_mode,
                            dir_records=self._nav_dir_records)
        win.archiveModified.connect(self.on_archive_modified)
        win.autoRegisterRequested.connect(self.on_auto_register_requested)
        if member:
            win.open_path(path, member=member)
        self._pak_windows.append(win)
        win.destroyed.connect(lambda _obj=None, w=win: self._forget_pak_window(w))
        win.show()
        win.raise_()
        win.activateWindow()

    def _forget_pak_window(self, win):
        try:
            self._pak_windows.remove(win)
        except ValueError:
            pass

    def on_auto_register_requested(self, candidates):
        """压缩包窗口导入完成后，把单位注册到当前打开的 modobjects.xml。"""
        if not candidates:
            return
        if self.doc is None:
            QMessageBox.information(
                self, "无法自动注册",
                "当前没有打开 modobjects.xml。\n\n"
                "请先打开包含注册表的 XML，再回压缩包窗口导入带 XML 的单位文件夹。")
            return
        clean = []
        for candidate in candidates:
            if not isinstance(candidate, dict):
                continue
            name = str(candidate.get("name") or "").strip()
            path = str(candidate.get("path") or "").strip()
            if not name or not path:
                continue
            clean.append({
                "name": name,
                "type": str(candidate.get("type") or "mesh").strip() or "mesh",
                "game_type": str(candidate.get("game_type") or "unit").strip() or "unit",
                "path": path,
            })
        if not clean:
            return

        existing = {}
        for item in self.doc.items:
            if item.name:
                existing.setdefault(item.name.casefold(), []).append(item)
        duplicate = [c for c in clean if c["name"].casefold() in existing]
        overwrite = False
        if duplicate:
            box = QMessageBox(self)
            box.setWindowTitle("自动注册：单位重名")
            box.setText("检测到 %d 个已存在的单位名称。" % len(duplicate))
            preview = "\n".join("· " + c["name"] for c in duplicate[:8])
            if len(duplicate) > 8:
                preview += "\n… 另有 %d 个" % (len(duplicate) - 8)
            box.setInformativeText(
                "“覆盖已有”会用新路径/类型更新同名注册项；"
                "“跳过重复”只注册名称不重复的单位。\n\n" + preview)
            box.setStandardButtons(QMessageBox.StandardButton.Yes
                                   | QMessageBox.StandardButton.No
                                   | QMessageBox.StandardButton.Cancel)
            box.button(QMessageBox.StandardButton.Yes).setText("覆盖已有")
            box.button(QMessageBox.StandardButton.No).setText("跳过重复")
            box.button(QMessageBox.StandardButton.Cancel).setText("取消自动注册")
            ret = box.exec()
            if ret == QMessageBox.StandardButton.Cancel:
                self._set_status("已取消自动注册，导入文件未受影响")
                return
            overwrite = ret == QMessageBox.StandardButton.Yes

        added = updated = skipped = 0
        for candidate in clean:
            name = candidate["name"]
            matches = existing.get(name.casefold(), [])
            if matches:
                if not overwrite:
                    skipped += 1
                    continue
                item = matches[0]
                changes = {
                    "type": candidate["type"],
                    "game_type": candidate["game_type"],
                    "path": candidate["path"],
                }
                if any(getattr(item, key) != val for key, val in changes.items()):
                    self.doc.batch_set([item], changes, "自动注册更新 %s" % name)
                    updated += 1
                continue
            item = self.doc.add_item()
            for key in ("name", "type", "game_type", "path"):
                self.doc.set_field(item, key, candidate[key], push=False)
            existing.setdefault(name.casefold(), []).append(item)
            added += 1

        if not added and not updated:
            if skipped:
                self._set_status("自动注册：已跳过 %d 个重复单位" % skipped)
            return
        self.doc.recheck(self.index)
        self.refresh_view(keep_selection=True)
        self._mark_dirty()
        self.validate(quiet=True)
        parts = []
        if added:
            parts.append("新增 %d 条" % added)
        if updated:
            parts.append("更新 %d 条" % updated)
        if skipped:
            parts.append("跳过 %d 条重复" % skipped)
        self._set_status("自动注册完成：%s；保存后写入 XML" % "，".join(parts))

    def open_directory(self, folder: str, pick_pak: Optional[str] = None, record: bool = True,
                       new_tab: Optional[bool] = None, from_run_queue: bool = False):
        folder = (folder or "").strip().strip('"')
        if not folder or not os.path.isdir(folder):
            QMessageBox.warning(self, "目录不存在", folder)
            return
        raw_folder = os.path.abspath(folder)
        run_root = None
        if (os.path.basename(raw_folder).casefold() == "run"
                and is_base_data_folder(os.path.join(raw_folder, "data"))):
            run_root = raw_folder
        if not from_run_queue:
            self._run_queue.clear()
            self._run_queue_active = False
            self._run_queue_total = 0
            self._pending_autoload_run = run_root
        folder, base_mode = normalize_open_folder(folder)
        if new_tab is None:
            # 用户主动选目录/最近目录 => 新标签页；前进后退、面包屑导航 => 当前页替换。
            new_tab = bool(self.doc) and bool(record)
        new_tab = bool(new_tab and self.doc)
        if not new_tab and self.doc and self.doc.dirty:
            if not self._confirm_discard():
                return
        if record:
            if not new_tab and (self._hist_pos < 0 or self._history[self._hist_pos] != folder):
                self._history = self._history[:self._hist_pos + 1] + [folder]
                self._hist_pos = len(self._history) - 1
        self._update_nav_buttons()
        self._pending_new_tab = new_tab
        self._pending_base_mode = base_mode
        if not new_tab:
            self.crumb.set_path(folder)
            self._base_data_dir = None if base_mode else detect_base_data_folder(folder)
            self._base_mode = base_mode
        if self._archive_refresh_worker is not None and self._archive_refresh_worker.isRunning():
            self._archive_refresh_worker.cancel()
            self._archive_refresh_worker.wait(1500)
        self._archive_refresh_token += 1
        self._archive_refresh_timer.stop()
        self._archive_refresh_paths.clear()
        if self._load_worker and self._load_worker.isRunning():
            self._load_worker.cancel()
            self._load_worker.wait(1500)
        self._load_token += 1
        token = self._load_token
        self.overlay.show_message("正在读取 pak…", folder)
        base_folder = None if base_mode else detect_base_data_folder(folder)
        self._load_worker = LoadWorker(folder, self, base_folder, base_mode)
        self._load_worker.progress.connect(
            lambda f, s: self.overlay.show_message("正在读取 pak…", s))
        self._load_worker.done.connect(lambda idx, t=token: self._on_index_ready(idx, pick_pak, t))
        self._load_worker.failed.connect(lambda msg, t=token: self._on_load_failed(msg, t))
        self._load_worker.start()
        self._set_status("正在索引 pak…")

    def _update_nav_buttons(self):
        self.btn_back.setEnabled(self._hist_pos > 0)
        self.btn_fwd.setEnabled(self._hist_pos < len(self._history) - 1)
        self.btn_up.setEnabled(bool(self.crumb._path))

    def go_back(self):
        if self._hist_pos > 0:
            self._hist_pos -= 1
            self.open_directory(self._history[self._hist_pos], record=False)

    def go_forward(self):
        if self._hist_pos < len(self._history) - 1:
            self._hist_pos += 1
            self.open_directory(self._history[self._hist_pos], record=False)

    def go_up(self):
        cur = self.crumb._path
        if not cur:
            return
        parent = os.path.dirname(cur.rstrip("\\/"))
        if parent and parent != cur and os.path.isdir(parent):
            self.open_directory(parent, record=False)
        else:
            self._set_status("已经是顶层目录")

    def refresh_dir(self):
        if self.crumb._path:
            self.open_directory(self.crumb._path, record=False)

    def on_archive_modified(self, path: str):
        """内置压缩包导入/目录变化后，刷新左侧数据源树。"""
        if self.doc is None or self.index is None:
            return
        folder = self.crumb._path
        if not folder:
            return
        try:
            path_dir = os.path.normcase(os.path.dirname(path))
            allowed = {os.path.normcase(folder)}
            if self._base_data_dir:
                allowed.add(os.path.normcase(self._base_data_dir))
            if path_dir not in allowed:
                return
        except Exception:
            return
        if not any(os.path.normcase(p.path) == os.path.normcase(path)
                   for p in self.index.paks):
            return
        self._archive_refresh_paths.add(path)
        self._archive_refresh_timer.start()

    def _refresh_archive_index(self):
        if not self._archive_refresh_paths or self.doc is None:
            return
        if self._load_worker is not None and self._load_worker.isRunning():
            self._archive_refresh_timer.start(200)
            return
        if self._archive_refresh_worker is not None \
                and self._archive_refresh_worker.isRunning():
            self._archive_refresh_timer.start(120)
            return
        folder = self.crumb._path
        if not folder:
            self._archive_refresh_paths.clear()
            return
        self._archive_refresh_paths.clear()
        self._archive_refresh_token += 1
        token = self._archive_refresh_token
        worker = LoadWorker(folder, self, self._base_data_dir)
        self._archive_refresh_worker = worker
        worker.progress.connect(lambda _f, _s: None)
        worker.done.connect(lambda idx, t=token: self._on_archive_refreshed(idx, t))
        worker.failed.connect(lambda msg, t=token: self._on_archive_refresh_failed(msg, t))
        worker.finished.connect(worker.deleteLater)
        worker.start()
        self._set_status("目录已变化，正在刷新数据源…")

    def _on_archive_refreshed(self, idx: PakIndex, token: int):
        if token != self._archive_refresh_token or self.doc is None:
            return
        self._archive_refresh_worker = None
        self.index = idx
        for it in self.doc.items:
            it.pak = idx.find_pak(it.path)
        self.doc.recheck(idx)
        self._pak_dir_cache = {}
        self._populate_nav()
        self.refresh_view(keep_selection=True)
        self.validate(quiet=True)
        base_count = sum(1 for p in idx.paks if getattr(p, "role", "mod") == "base")
        suffix = "（含基础平台 %d 个）" % base_count if base_count else ""
        self._set_status("数据源已刷新 · %d 个 pak%s · %s 个条目"
                         % (len(idx.paks), suffix, "{:,}".format(idx.total_entries)))

    def _on_archive_refresh_failed(self, message: str, token: int):
        if token != self._archive_refresh_token:
            return
        self._archive_refresh_worker = None
        self._set_status("数据源刷新失败：%s" % message)

    def _on_load_failed(self, msg: str, token: int):
        if token != self._load_token:
            return
        self.overlay.hide()
        self._set_status("加载失败")
        QMessageBox.critical(self, "加载失败", msg)
        self._run_queue_step_done()

    def _index_status_text(self, idx: PakIndex) -> str:
        base_count = sum(1 for p in idx.paks if getattr(p, "role", "mod") == "base")
        if getattr(idx, "base_mode", False):
            return ("基础平台 · 已索引 %d 个 pak · %s 个条目"
                    % (len(idx.paks), "{:,}".format(idx.total_entries)))
        suffix = "（含基础平台 %d 个）" % base_count if base_count else ""
        return ("已索引 %d 个 pak%s · %s 个条目"
                % (len(idx.paks), suffix, "{:,}".format(idx.total_entries)))

    def _on_index_ready(self, idx: PakIndex, pick_pak: Optional[str], token: int):
        if token != self._load_token:
            return
        self.overlay.hide()
        new_tab = bool(self._pending_new_tab)
        if not new_tab:
            self.index = idx
            self._base_mode = bool(getattr(idx, "base_mode", False))
        self._set_status(self._index_status_text(idx))
        if idx.warnings:
            self.lbl_stats.setText("；".join(idx.warnings[:2]))
        candidates = list(idx.modobjects)
        if pick_pak:
            candidates = [c for c in candidates
                          if os.path.normcase(c[0]) == os.path.normcase(pick_pak)] or candidates
        if not candidates:
            self._pending_new_tab = False
            self._set_status("没有找到注册表")
            QMessageBox.information(self, "没有找到注册表",
                                    "目录中扫描到 %d 个 pak，但没有找到可编辑的注册表。\n\n"
                                    "基础平台应为 data.pak 根目录的 objects.xml；"
                                    "mod 应为 modobjects.xml。\n"
                                    "也可以手动打开一个 XML 文件，或检查目录。" % len(idx.paks))
            self._run_queue_step_done()
            return
        if len(candidates) > 1:
            dlg = CandidateDialog(self, candidates)
            if dlg.exec() != QDialog.DialogCode.Accepted:
                self._pending_new_tab = False
                self._run_queue_step_done()
                return
            chosen = dlg.selected()
            if not chosen:
                self._pending_new_tab = False
                self._run_queue_step_done()
                return
            pak, member = chosen
        else:
            pak, member = candidates[0][0], candidates[0][1]
        self._load_from_pak(pak, member, idx, new_tab)
        self._maybe_queue_run_registries(idx)

    def _load_from_pak(self, pak_path: str, member: str,
                       idx: Optional[PakIndex] = None, new_tab: bool = False):
        index = idx or self.index
        if index is None:
            return
        try:
            data = index.read_member(pak_path, member)
            text, enc = decode_xml_bytes_ex(data)
            doc = Document(text, os.path.basename(pak_path) + " :: " + member, pak_path, member,
                           encoding=enc)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "读取注册表失败", str(exc))
            return
        title = self._registry_title(doc, index)
        self._pending_new_tab = False
        self._open_document(doc, index, "", index.base_folder,
                            bool(getattr(index, "base_mode", False)), title,
                            new_tab=new_tab)

    # -----------------------------------------------------------------
    #  多注册表标签页
    # -----------------------------------------------------------------
    def _maybe_queue_run_registries(self, idx: PakIndex):
        """从 Run 根目录打开时：基础平台 objects.xml + 所有 mod 注册表一起开。"""
        root = self._pending_autoload_run
        self._pending_autoload_run = None
        if not root or not getattr(idx, "base_mode", False):
            return
        folders = []
        for folder in discover_mod_data_folders(root):
            if not self._folder_is_open(folder):
                folders.append(folder)
        self._run_queue = folders
        self._run_queue_total = len(folders)
        self._run_queue_active = False
        if folders:
            QTimer.singleShot(0, self._open_next_run_registry)

    def _folder_is_open(self, folder: str) -> bool:
        target = os.path.normcase(os.path.abspath(folder))
        for s in self._sessions:
            if s.index is not None and os.path.normcase(os.path.abspath(s.index.folder)) == target:
                return True
        return False

    def _open_next_run_registry(self):
        if self._run_queue_active:
            return
        if not self._run_queue:
            self._finish_run_queue()
            return
        folder = self._run_queue.pop(0)
        if self._folder_is_open(folder):
            QTimer.singleShot(0, self._open_next_run_registry)
            return
        self._run_queue_active = True
        self.open_directory(folder, record=True, from_run_queue=True)

    def _finish_run_queue(self):
        if self._run_queue_total:
            self._set_status("已从 Run 打开基础平台和 %d 个 mod 注册表"
                             % self._run_queue_total)
            self._run_queue_total = 0

    def _on_run_queue_loaded(self):
        if not self._run_queue_active:
            return
        self._run_queue_active = False
        if self._run_queue:
            QTimer.singleShot(0, self._open_next_run_registry)
        else:
            QTimer.singleShot(0, self._finish_run_queue)

    def _run_queue_step_done(self):
        if not self._run_queue_active:
            return
        self._run_queue_active = False
        QTimer.singleShot(0, self._open_next_run_registry)

    def _registry_title(self, doc: Document, index: Optional[PakIndex]) -> str:
        if doc.pak_path is None:
            return os.path.basename(doc.label)
        if index is not None and getattr(index, "base_mode", False):
            return "基础平台 · objects.xml"
        mod_name = ""
        if index is not None:
            parent = os.path.dirname(index.folder.rstrip("\\/"))
            if os.path.basename(parent).casefold() == "mods":
                mod_name = os.path.basename(index.folder)
            elif os.path.basename(os.path.dirname(parent)).casefold() == "mods":
                mod_name = os.path.basename(parent)
        if not mod_name:
            mod_name = os.path.basename(os.path.dirname(index.folder.rstrip("\\/"))) if index else os.path.basename(os.path.dirname(doc.pak_path))
        member = os.path.basename((doc.member or "").strip().replace("\\", "/")) or os.path.basename(doc.pak_path)
        return "%s · %s" % (mod_name, member)

    def _session_key(self, doc: Document, xml_path: str) -> tuple:
        if doc.pak_path and doc.member:
            return ("pak", os.path.normcase(os.path.abspath(doc.pak_path)),
                    doc.member.lower())
        if xml_path:
            return ("xml", os.path.normcase(os.path.abspath(xml_path)))
        return ("doc", id(doc))

    def _add_session(self, doc: Document, index: Optional[PakIndex], xml_path: str,
                     base_dir: Optional[str], base_mode: bool, title: str) -> RegistrySession:
        s = RegistrySession(doc, index, xml_path, base_dir, base_mode, title)
        self._sessions.append(s)
        self.registry_tabs.blockSignals(True)
        try:
            tab_index = self.registry_tabs.addTab(title)
        finally:
            self.registry_tabs.blockSignals(False)
        self.registry_tabs.setTabToolTip(tab_index, self._session_tooltip(s))
        self.registry_strip.show()
        self._activate_session(s, emit_loaded=True)
        return s

    def _session_tooltip(self, s: RegistrySession) -> str:
        lines = [s.doc.label]
        if s.doc.pak_path:
            lines.append(s.doc.pak_path)
        elif s.xml_path:
            lines.append(s.xml_path)
        if s.index is not None:
            lines.append(s.index.folder)
        return "\n".join(lines)

    def _open_document(self, doc: Document, index: Optional[PakIndex], xml_path: str,
                       base_dir: Optional[str], base_mode: bool, title: str,
                       new_tab: bool = False):
        key = self._session_key(doc, xml_path)
        for s in self._sessions:
            if s.key() == key:
                self._activate_session(s)
                self._set_status("该注册表已经打开：%s" % s.doc.label)
                self._run_queue_step_done()
                return
        if new_tab or self.doc is None or self._active_session is None:
            self._add_session(doc, index, xml_path, base_dir, base_mode, title)
            return
        # 当前标签页替换（前进/后退、目录导航、当前 pak 切换）
        s = self._active_session
        s.doc = doc
        s.index = index
        s.xml_path = xml_path
        s.base_dir = base_dir
        s.base_mode = bool(base_mode)
        s.title = title
        s.state = None
        pos = self._sessions.index(s)
        self.registry_tabs.setTabText(pos, title)
        self.registry_tabs.setTabToolTip(pos, self._session_tooltip(s))
        self.current_xml_path = xml_path
        self._base_data_dir = base_dir
        self._base_mode = bool(base_mode)
        self.index = index
        self._set_document(doc, index)

    def _activate_session(self, s: RegistrySession, emit_loaded: bool = False):
        if self._tab_switching or s is self._active_session:
            return
        self._tab_switching = True
        try:
            if self._active_session is not None:
                self._capture_active_session()
            self._active_session = s
            try:
                pos = self._sessions.index(s)
            except ValueError:
                return
            if self.registry_tabs.currentIndex() != pos:
                self.registry_tabs.setCurrentIndex(pos)
            self._restore_session(s, emit_loaded=emit_loaded)
        finally:
            self._tab_switching = False
        self._update_title()
        self._update_actions()

    def _on_registry_tab_changed(self, index: int):
        if self._tab_switching:
            return
        if index < 0 or index >= len(self._sessions):
            return
        s = self._sessions[index]
        if s is not self._active_session:
            self._activate_session(s)

    def _on_registry_tab_moved(self, from_index: int, to_index: int):
        if from_index == to_index:
            return
        if 0 <= from_index < len(self._sessions) and 0 <= to_index < len(self._sessions):
            s = self._sessions.pop(from_index)
            self._sessions.insert(to_index, s)

    def _capture_active_session(self):
        s = self._active_session
        if s is None or self.doc is None:
            return
        s.doc = self.doc
        s.index = self.index
        s.xml_path = self.current_xml_path
        s.base_dir = self._base_data_dir
        s.base_mode = bool(self._base_mode)
        s.state = {
            "view": self._view_state(),
            "f_pak": self.f_pak,
            "f_dir": self.f_dir,
            "f_type": self.f_type,
            "f_gt": self.f_gt,
            "f_state": self.f_state,
            "hidden_paks": set(self.hidden_paks),
            "hidden_dirs": set(self.hidden_dirs),
            "hidden_types": set(self.hidden_types),
            "hidden_gts": set(self.hidden_gts),
            "hidden_states": set(self.hidden_states),
            "hide_dupes": bool(self.hide_dupes),
            "dupes_only": bool(self.dupes_only),
            "issue_only": bool(self.issue_only),
            "issue_ids": set(self.issue_ids),
            "issue_scope": self.issue_scope,
            "search": self.search.text(),
            "focus_dir": self.focus_dir,
            "view_undo": list(self.view_undo_stack),
            "view_redo": list(self.view_redo_stack),
            "history": list(self._history),
            "hist_pos": self._hist_pos,
            "crumb": self.crumb._path,
            "nav_scroll": self.nav.scroll.verticalScrollBar().value(),
            "table_scroll": self.table.verticalScrollBar().value(),
        }

    def _restore_session(self, s: RegistrySession, emit_loaded: bool = False):
        self.doc = s.doc
        self.index = s.index
        self.current_xml_path = s.xml_path
        self._base_data_dir = s.base_dir
        self._base_mode = bool(s.base_mode)
        st = s.state or {}
        crumb = st.get("crumb") or (s.index.folder if s.index else "")
        if crumb:
            self.crumb.set_path(crumb)
        self._set_document(s.doc, s.index, emit_loaded=emit_loaded)
        self.table.verticalScrollBar().setValue(0)
        if not st:
            self.search.clear()
            if crumb:
                self._history = [crumb]
                self._hist_pos = 0
            self.refresh_view(keep_selection=False)
            self._update_nav_buttons()
            return
        self.f_pak = st.get("f_pak", "")
        self.f_dir = st.get("f_dir", "")
        self.f_type = st.get("f_type", "")
        self.f_gt = st.get("f_gt", "")
        self.f_state = st.get("f_state", "")
        self.hidden_paks = set(st.get("hidden_paks") or ())
        self.hidden_dirs = set(st.get("hidden_dirs") or ())
        self.hidden_types = set(st.get("hidden_types") or ())
        self.hidden_gts = set(st.get("hidden_gts") or ())
        self.hidden_states = set(st.get("hidden_states") or ())
        self.hide_dupes = bool(st.get("hide_dupes"))
        self.dupes_only = bool(st.get("dupes_only"))
        self.issue_only = bool(st.get("issue_only"))
        self.issue_ids = set(st.get("issue_ids") or ())
        self.issue_scope = st.get("issue_scope")
        self.focus_dir = st.get("focus_dir")
        self.search.setText(st.get("search", ""))
        self.view_undo_stack = list(st.get("view_undo") or [])
        self.view_redo_stack = list(st.get("view_redo") or [])
        self._history = list(st.get("history") or [])
        self._hist_pos = int(st.get("hist_pos", -1))
        if hasattr(self, "issues"):
            self.issues.set_solo_checked(self.issue_only)
            self.issues.set_active_issue(self.issue_scope)
        view_state = dict(st["view"])
        # 标签/颜色是全局设置，切标签时不能被旧快照回滚；文件夹顺序各标签独立保留。
        view_state["nav_notes"] = dict(self.nav_notes)
        view_state["nav_note_colors"] = dict(self.nav_note_colors)
        view_state["nav_colors"] = dict(self.nav_colors)
        self._restore_view_state(view_state)
        self.crumb.set_path(crumb)
        self.nav.scroll.verticalScrollBar().setValue(int(st.get("nav_scroll", 0)))
        self.table.verticalScrollBar().setValue(int(st.get("table_scroll", 0)))
        self._update_nav_buttons()
        self._update_title()
        if self.index is not None:
            self._set_status(self._index_status_text(self.index))

    def close_registry_tab(self, index: int):
        if index < 0 or index >= len(self._sessions) or self._tab_switching:
            return
        s = self._sessions[index]
        if s is not self._active_session:
            self._activate_session(s)
        if s.doc.dirty:
            if not self._confirm_discard():
                return
        self._tab_switching = True
        try:
            self.registry_tabs.removeTab(index)
            self._sessions.remove(s)
            if self._active_session is s:
                self._active_session = None
            if self._sessions:
                nxt = min(index, len(self._sessions) - 1)
                self.registry_tabs.setCurrentIndex(nxt)
                target = self._sessions[nxt]
                self._tab_switching = False
                self._activate_session(target)
            else:
                self.doc = None
                self.index = None
                self.current_xml_path = ""
                self._base_data_dir = None
                self._base_mode = False
                self.registry_strip.hide()
                self.center_stack.setCurrentWidget(self.start_page)
                self._update_title()
                self._update_actions()
        finally:
            self._tab_switching = False

    def _clear_sessions(self):
        self._sessions.clear()
        self._active_session = None
        self.registry_tabs.blockSignals(True)
        while self.registry_tabs.count():
            self.registry_tabs.removeTab(0)
        self.registry_tabs.blockSignals(False)
        self.registry_strip.hide()


    def open_xml_file(self, path: str):
        self._run_queue.clear()
        self._run_queue_active = False
        self._run_queue_total = 0
        self._pending_autoload_run = None
        try:
            with open(path, "rb") as f:
                text, enc = decode_xml_bytes_ex(f.read())
            doc = Document(text, os.path.basename(path), None, None, encoding=enc)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "打开失败", str(exc))
            return
        folder = os.path.dirname(path)
        base_mode = is_base_data_folder(folder)
        base_dir = None if base_mode else detect_base_data_folder(folder)
        self._pending_new_tab = bool(self.doc)
        self._pending_base_mode = base_mode
        if self.doc is None:
            self.current_xml_path = path
            self.crumb.set_path(folder)
            self._base_data_dir = base_dir
            self._base_mode = base_mode
        if any(f.lower().endswith(".pak") for f in os.listdir(folder)):
            self.overlay.show_message("正在读取 pak…", folder)
            self._load_token += 1
            token = self._load_token
            self._load_worker = LoadWorker(folder, self, base_dir, base_mode)
            self._load_worker.progress.connect(
                lambda f, s: self.overlay.show_message("正在读取 pak…", s))
            self._load_worker.done.connect(lambda idx, t=token: self._finish_open_xml(doc, idx, t, path))
            self._load_worker.failed.connect(lambda msg, t=token: self._finish_open_xml(doc, None, t, path))
            self._load_worker.start()
        else:
            self._finish_open_xml(doc, None, self._load_token, path)

    def _finish_open_xml(self, doc: Document, idx: Optional[PakIndex], token: int,
                         path: str = ""):
        if token != self._load_token:
            return
        self.overlay.hide()
        if idx is not None:
            self.index = idx if not self._pending_new_tab else self.index
        base_dir = None
        base_mode = False
        if idx is not None:
            base_dir = idx.base_folder
            base_mode = bool(getattr(idx, "base_mode", False))
        elif path:
            folder = os.path.dirname(path)
            base_mode = is_base_data_folder(folder)
            base_dir = None if base_mode else detect_base_data_folder(folder)
        else:
            base_dir = self._base_data_dir
            base_mode = bool(self._base_mode)
        new_tab = bool(self._pending_new_tab)
        self._pending_new_tab = False
        self._open_document(doc, idx, path, base_dir, base_mode,
                            os.path.basename(path) if path else doc.label,
                            new_tab=new_tab)

    def _view_doc_key(self, path: str = "") -> str:
        """用于记住“保存过当前顺序”的文档标识。"""
        if path:
            return "xml:" + os.path.normcase(os.path.abspath(path))
        if self.current_xml_path:
            return self._view_doc_key(self.current_xml_path)
        if self.doc and self.doc.pak_path and self.doc.member:
            pak = os.path.normcase(os.path.abspath(self.doc.pak_path))
            return "pak:%s::%s" % (pak, self.doc.member)
        if self.doc:
            return "label:%s" % self.doc.label
        return ""

    def _archive_view_keys(self) -> list[str]:
        raw = self.settings.get("archive_view_docs", "[]")
        try:
            values = json.loads(raw) if isinstance(raw, str) else raw
        except (TypeError, ValueError):
            values = []
        if not isinstance(values, list):
            return []
        return [str(v) for v in values if v]

    def _archive_view_enabled(self) -> bool:
        key = self._view_doc_key()
        return bool(key and key in self._archive_view_keys())

    def _remember_archive_view(self, enabled: bool, path: str = ""):
        key = self._view_doc_key(path)
        if not key:
            return
        keys = [k for k in self._archive_view_keys() if k != key]
        if enabled:
            keys.append(key)
        self.settings.set("archive_view_docs",
                          json.dumps(keys[-50:], ensure_ascii=False))

    def _set_document(self, doc: Document, index: Optional[PakIndex],
                      emit_loaded: bool = True):
        self.doc = doc
        doc.on_new_action = self._on_doc_new_action
        self.view_undo_stack.clear()
        self.view_redo_stack.clear()
        self.center_stack.setCurrentWidget(self.table_page)
        doc.recheck(index)
        if index is not None:
            for it in doc.items:
                it.pak = index.find_pak(it.path)
        self.f_pak = self.f_dir = self.f_type = self.f_gt = self.f_state = ""
        self.hidden_paks.clear()
        self.hidden_dirs.clear()
        self.hidden_types.clear()
        self.hidden_gts.clear()
        self.hidden_states.clear()
        self.hide_dupes = False
        self.dupes_only = False
        self.issue_only = False
        self.issue_ids.clear()
        self.issue_scope = None
        if hasattr(self, "issues"):
            self.issues.set_solo_checked(False)
            self.issues.set_active_issue(None)
        self.focus_dir = None
        self.sort_col, self.sort_desc = -1, False
        # 2.0.56 起默认显示 XML 文档顺序；文件夹顺序仍由 folder_rank 独立维护。
        self.sort_scheme = DEFAULT_MAIN_SORT_SCHEME
        self.manual_order_ids = None
        self.manual_order_dirty = False
        self.model.folder_rank = {}
        self.header.sort_col = -1
        self.header.viewport().update()
        self.model.set_rows(doc, [])
        self.model.dupe_names = doc.dupe_names
        self.table.type_values = sorted({it.type for it in doc.items if it.type})
        self.table.gt_values = sorted({it.game_type for it in doc.items if it.game_type})
        self._setup_completer()
        self._populate_nav()
        self._type_sig = self._type_signature()
        self.refresh_view(keep_selection=False)
        self.validate(quiet=True)
        self._update_title()
        self._update_actions()
        self._update_nav_buttons()
        self._record_dir(self.crumb._path)
        if emit_loaded:
            self.loaded.emit()

    def _setup_completer(self):
        from PySide6.QtWidgets import QCompleter
        paths = self.index.dirs_for_completion() if self.index else []
        comp = QCompleter([p.replace("/", "\\") for p in paths], self)
        comp.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        comp.setFilterMode(Qt.MatchFlag.MatchContains)
        comp.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        comp.setMaxVisibleItems(12)
        self.table.path_completer = comp
        for ed in (self.inspector.edits.get("path"),):
            if isinstance(ed, QLineEdit):
                ed.setCompleter(comp)

    # -----------------------------------------------------------------
    #  筛选 / 排序 / 刷新
    # -----------------------------------------------------------------
    def _has_filter(self) -> bool:
        return bool(self.issue_only or self.search.text().strip() or self.hidden_paks
                    or self.hidden_dirs or self.hidden_types or self.hidden_gts
                    or self.hidden_states or self.hide_dupes or self.dupes_only
                    or self.focus_dir)

    def _match(self, it: Item) -> bool:
        if self.issue_only and id(it) not in self.issue_ids:
            return False
        pak, _, folder = self._item_dir_key(it).partition("\n")
        if self.focus_dir is not None:
            focus_pak, focus_folder = self.focus_dir
            if pak != focus_pak:
                return False
            if focus_folder:
                if not (folder == focus_folder or folder.startswith(focus_folder + "/")):
                    return False
            elif folder:
                return False
        if pak in self.hidden_paks:
            return False
        if self._dir_hidden(it):
            return False
        if (it.type or "（空）") in self.hidden_types:
            return False
        if (it.game_type or "（空）") in self.hidden_gts:
            return False
        if it.state in self.hidden_states:
            return False
        if self.hide_dupes and it.name and self.doc.dupe_names.get(it.name, 0) > 1:
            return False
        if self.dupes_only and not (it.name and self.doc.dupe_names.get(it.name, 0) > 1):
            return False
        query = self.search.text().strip()
        if query:
            hay = (it.name + " " + it.path).lower()
            if query.lower().startswith("re:"):
                try:
                    if not re.search(query[3:].strip(), it.name + " " + it.path, re.IGNORECASE):
                        return False
                except re.error:
                    pass
            else:
                for token in query.lower().split():
                    if token not in hay:
                        return False
        return True

    def _base_sorted_items(self) -> list[Item]:
        """当前排序方案下的完整文档基础顺序。"""
        items = list(self.doc.items)
        if self.sort_col >= 0:
            return self._sort_rows(items)
        if self.sort_scheme == "pak":
            return self._sort_rows_by_pak(items)
        if self.sort_scheme == "archive":
            return items
        return self._sort_rows_by_scheme(items)

    def _ensure_manual_order(self, base_items: list[Item]):
        """维护二次排序列表；新增记录按基础顺序补入，删除记录自动剔除。"""
        current_ids = {id(it) for it in base_items}
        if self.manual_order_ids is None or not self.manual_order_dirty:
            self.manual_order_ids = [id(it) for it in base_items]
            self.manual_order_dirty = False
            return
        kept = [x for x in self.manual_order_ids if x in current_ids]
        kept_set = set(kept)
        # 有二次顺序时，新增记录放到基础顺序里前一条已存在记录之后，
        # 避免新增/导入的记录无缘无故跑到列表末尾。
        for idx, item in enumerate(base_items):
            item_id = id(item)
            if item_id in kept_set:
                continue
            insert_at = 0
            for prev in range(idx - 1, -1, -1):
                prev_id = id(base_items[prev])
                if prev_id in kept_set:
                    insert_at = kept.index(prev_id) + 1
                    break
            kept.insert(insert_at, item_id)
            kept_set.add(item_id)
        self.manual_order_ids = kept

    def _ensure_folder_rank(self, all_items: list[Item]):
        """文件夹顺序独立保存；刷新/记录排序不会把文件夹拉回 XML 顺序。"""
        ordered = self._sort_rows_by_pak(list(all_items))
        base_keys: list[tuple[str, str]] = []
        seen = set()
        for it in ordered:
            key = item_folder_key(it)
            if key not in seen:
                seen.add(key)
                base_keys.append(key)
        ranks = dict(self.model.folder_rank or {})
        if not ranks:
            ranks = {key: i for i, key in enumerate(base_keys)}
        else:
            next_rank = max(ranks.values(), default=-1) + 1
            for key in base_keys:
                if key not in ranks:
                    ranks[key] = next_rank
                    next_rank += 1
        self.model.folder_rank = ranks

    def refresh_view(self, keep_selection: bool = True):
        if self.doc is None:
            self.model.set_rows(None, [])
            self.table.reorder_enabled = False
            self._update_counts()
            return
        selected = self.selected_items() if keep_selection else []
        all_items = list(self.doc.items)
        base_items = self._base_sorted_items()
        self._ensure_manual_order(base_items)
        order = {item_id: i for i, item_id in enumerate(self.manual_order_ids or [])}
        base_pos = {id(it): i for i, it in enumerate(base_items)}
        rows = [it for it in all_items if self._match(it)]
        rows.sort(key=lambda it: order.get(
            id(it), len(order) + base_pos.get(id(it), 0)))
        # 文件夹顺序与记录顺序互不影响：文件夹位置只在“排序文件夹”时改变。
        self._ensure_folder_rank(all_items)
        self.model.set_rows(self.doc, rows)
        self._apply_folder_spans()
        # 任何排序模式下都允许拖动；拖动结果保存在 manual_order_ids，
        # 当前排序方案保持不变，只有再次点击该方案时才重置。
        self.table.reorder_enabled = True
        if self.table.reorder_enabled and self.table.columnWidth(0) < px(60):
            self.table.setColumnWidth(0, px(60))
        folder_tip = ("只能在同一文件夹内拖动记录；" if self.model.group_folders else "")
        if self._has_filter():
            tip = ("筛选结果：" + folder_tip
                   + "拖动行调整这些对象的二次顺序；再点当前排序方案可重置；Ctrl+拖动或空白处拖动为框选")
        elif self.sort_scheme == "archive" and self.sort_col < 0:
            tip = ("文档顺序：" + folder_tip
                   + "拖动行调整二次顺序；再点“文档顺序”可重置；Ctrl+拖动或空白处拖动为框选")
        else:
            tip = (folder_tip
                   + "拖动行调整二次顺序；再点当前排序方案可重置；Ctrl+拖动或空白处拖动为框选")
        self.table.setToolTip(tip)
        if selected:
            self.select_items_list([it for it in selected if it in rows], scroll=False)
        self._update_counts()
        self._update_actions()
        if hasattr(self, "sort_scheme_actions"):
            self._update_sort_menu()

    def _apply_folder_spans(self):
        """文件夹树：折叠行横跨整行，叶子目录名单独成行（父级路径不显示）。"""
        self.table.clearSpans()
        if not self.model.group_folders:
            return
        for row in range(self.model.rowCount()):
            if self.model.folder_at(row) is not None:
                self.table.setSpan(row, 0, 1, self.model.columnCount())

    def selected_folders(self) -> list[FolderEntry]:
        sm = self.table.selectionModel()
        if sm is None:
            return []
        rows = sorted({idx.row() for idx in sm.selectedRows()})
        return [e for e in (self.model.folder_at(r) for r in rows) if e is not None]

    def select_folders(self, keys):
        rows = self.model.select_keys(keys)
        if rows:
            self._select_rows(rows, scroll=False)

    def toggle_folder_row(self, row: int):
        entry = self.model.folder_at(row)
        if entry is None:
            return
        selected = self.selected_folders()
        keys = {e.key for e in selected}
        if len(keys) > 1 and entry.key in keys:
            target = not entry.expanded
        else:
            keys = {entry.key}
            target = not entry.expanded
        if self.model.set_folders_expanded(keys, target):
            self._apply_folder_spans()
            self.select_folders(keys)
            self._update_counts()

    def collapse_all_folders(self):
        if self.model.set_all_folders_expanded(False):
            self._apply_folder_spans()
            self._set_status("已折叠全部文件夹")
            self._update_counts()

    def expand_all_folders(self):
        if self.model.set_all_folders_expanded(True):
            self._apply_folder_spans()
            self._set_status("已展开全部文件夹")
            self._update_counts()

    def _scroll_snapshot(self) -> tuple[int, int]:
        return (self.table.verticalScrollBar().value(),
                self.table.horizontalScrollBar().value())

    def _folder_scroll_anchor(self, keys):
        """记录第一个可见的所选文件夹在视口中的纵向位置。

        排序会改变文件夹在文档中的行号；只恢复滚动条数值会让它跑到屏幕外。
        用行在视口中的 y 坐标做锚点，排序后把它放回原来的屏幕位置。
        """
        try:
            selected_keys = {e.key for e in self.selected_folders()}
            target_keys = set(keys)
            if not (selected_keys & target_keys):
                return None
            rows = self.model.select_keys(keys)
        except Exception:
            return None
        view_h = self.table.viewport().height()
        for row in rows:
            rect = self.table.visualRect(self.model.index(row, 0))
            if rect.bottom() >= 0 and rect.top() < view_h:
                return (tuple(keys), rect.top())
        return None

    def _restore_scroll(self, snapshot: tuple[int, int], anchor=None):
        """排序/刷新后保持原来的滚动位置，避免列表突然跳到顶部。"""
        def apply():
            vbar = self.table.verticalScrollBar()
            hbar = self.table.horizontalScrollBar()
            vbar.setValue(min(snapshot[0], vbar.maximum()))
            hbar.setValue(min(snapshot[1], hbar.maximum()))
            if anchor is not None:
                keys, old_top = anchor
                try:
                    rows = self.model.select_keys(keys)
                except Exception:
                    rows = []
                if rows:
                    new_top = self.table.visualRect(
                        self.model.index(rows[0], 0)).top()
                    if new_top != old_top:
                        vbar.setValue(vbar.value() + (new_top - old_top))
        apply()
        QTimer.singleShot(0, apply)

    def _item_view_sig(self, it: Item):
        return (it.name or "", it.type or "", it.game_type or "",
                it.path or "", it.detail or "")

    def _manual_order_signatures(self):
        if self.manual_order_ids is None:
            return None
        by_id = {id(it): it for it in self.doc.items} if self.doc else {}
        out = []
        for item_id in self.manual_order_ids:
            it = by_id.get(item_id)
            out.append(self._item_view_sig(it) if it is not None else None)
        return out

    def _manual_ids_from_signatures(self, sigs):
        if sigs is None:
            return None
        by_sig: dict[tuple, list[Item]] = {}
        for it in (self.doc.items if self.doc else []):
            by_sig.setdefault(self._item_view_sig(it), []).append(it)
        ordered: list[Item] = []
        seen: set[int] = set()
        for sig in sigs:
            if sig is None:
                continue
            bucket = by_sig.get(sig)
            if not bucket:
                continue
            it = bucket.pop(0)
            if id(it) not in seen:
                ordered.append(it)
                seen.add(id(it))
        for it in (self.doc.items if self.doc else []):
            if id(it) not in seen:
                ordered.append(it)
                seen.add(id(it))
        return [id(it) for it in ordered]

    def _view_state(self) -> dict:
        """记录视图排序与标签/颜色状态；不包含 XML，也不产生文档撤销。"""
        return {
            "rows": tuple(id(it) for it in self.model.rows),
            "manual_order_ids": (list(self.manual_order_ids)
                                 if self.manual_order_ids is not None else None),
            "manual_order_sigs": self._manual_order_signatures(),
            "manual_order_dirty": bool(self.manual_order_dirty),
            "folder_rank": dict(self.model.folder_rank),
            "sort_scheme": self.sort_scheme,
            "sort_col": self.sort_col,
            "sort_desc": self.sort_desc,
            "nav_notes": dict(self.nav_notes),
            "nav_note_colors": dict(self.nav_note_colors),
            "nav_colors": dict(self.nav_colors),
            "scroll": self.table.verticalScrollBar().value(),
        }

    def _view_signature(self):
        """用于判断一次排序是否真的改变了视图（滚动位置不算）。"""
        return self._view_signature_from(self._view_state())

    def _push_view_action(self, label: str, before: dict):
        after = self._view_state()
        if self._view_signature_from(before) == self._view_signature_from(after):
            return
        self.view_undo_stack.append({
            "label": label,
            "state": before,
            "seq": time.monotonic_ns(),
        })
        if len(self.view_undo_stack) > 40:
            self.view_undo_stack.pop(0)
        self.view_redo_stack.clear()
        if self.doc is not None:
            self.doc.clear_redo()
        self._update_actions()

    def _view_signature_from(self, state: dict):
        """从快照算签名；rows 记录的是对象 id，不依赖当前模型。"""
        return (tuple(state.get("rows") or ()),
                tuple(sorted(state.get("folder_rank", {}).items())),
                state.get("sort_scheme"), state.get("sort_col"),
                state.get("sort_desc"),
                tuple(sorted((state.get("nav_notes") or {}).items())),
                tuple(sorted((state.get("nav_note_colors") or {}).items())),
                tuple(sorted((state.get("nav_colors") or {}).items())))

    def _on_doc_new_action(self):
        """文档产生新的编辑分支时，视图重做分支失效。"""
        self.view_redo_stack.clear()

    def _restore_view_state(self, state: dict):
        raw_ids = state.get("manual_order_ids")
        by_id = {id(it) for it in (self.doc.items if self.doc else [])}
        sigs = state.get("manual_order_sigs")
        if raw_ids is not None and all(i in by_id for i in raw_ids):
            self.manual_order_ids = list(raw_ids)
        elif sigs is not None:
            self.manual_order_ids = self._manual_ids_from_signatures(sigs)
        else:
            self.manual_order_ids = (list(raw_ids) if raw_ids is not None else None)
        self.manual_order_dirty = bool(state.get("manual_order_dirty"))
        self.model.folder_rank = dict(state.get("folder_rank") or {})
        self.nav_notes = dict(state.get("nav_notes") or {})
        self.nav_note_colors = dict(state.get("nav_note_colors") or {})
        self.nav_colors = dict(state.get("nav_colors") or {})
        self._save_nav_notes()
        self._save_nav_note_colors()
        self._save_nav_colors()
        self._rebuild_color_rules()
        self.sort_scheme = state.get("sort_scheme", "pak")
        self.sort_col = int(state.get("sort_col", -1))
        self.sort_desc = bool(state.get("sort_desc", False))
        self.header.sort_col = self.sort_col
        self.header.sort_desc = self.sort_desc
        self.header.viewport().update()
        self.refresh_view(keep_selection=False)
        bar = self.table.verticalScrollBar()
        bar.setValue(min(int(state.get("scroll", 0)), bar.maximum()))
        self._update_actions()
        self._update_sort_menu()
        self._refresh_folder_meta()
        self._schedule_nav_refresh()

    def _undo_view(self):
        if not self.view_undo_stack:
            self._set_status("没有可撤销的操作")
            return
        entry = self.view_undo_stack.pop()
        current = self._view_state()
        self._restore_view_state(entry["state"])
        self.view_redo_stack.append({
            "label": entry["label"],
            "state": current,
            "seq": entry["seq"],
        })
        self._update_actions()
        self._set_status("已撤销：%s" % entry["label"])

    def _redo_view(self):
        if not self.view_redo_stack:
            self._set_status("没有可重做的操作")
            return
        entry = self.view_redo_stack.pop()
        current = self._view_state()
        self._restore_view_state(entry["state"])
        self.view_undo_stack.append({
            "label": entry["label"],
            "state": current,
            "seq": entry["seq"],
        })
        self._update_actions()
        self._set_status("已重做：%s" % entry["label"])

    def sort_selected_folders(self, keys, mode: str):
        before = self._view_state()
        scroll = self._scroll_snapshot()
        anchor = self._folder_scroll_anchor(keys)
        if self.model.sort_folders(keys, mode):
            self._apply_folder_spans()
            self.select_folders(keys)
            self._restore_scroll(scroll, anchor)
            self._push_view_action("排序文件夹", before)
            self._set_status("已排序 %d 个文件夹" % len(set(keys)))
        else:
            self._set_status("所选文件夹顺序没有变化")

    def _sort_records_for_mode(self, records: list[Item], mode: str) -> list[Item]:
        """按文件夹内记录排序；archive 表示 pak 内原始顺序，不是 XML 顺序。"""
        rows = list(records)
        if mode == "archive":
            return self._sort_rows_by_pak(rows)
        if mode == "name_desc":
            rows.sort(key=lambda it: natural_sort_key(it.name or ""), reverse=True)
        elif mode == "type":
            rows.sort(key=lambda it: natural_sort_key(it.type or ""))
        elif mode == "game_type":
            rows.sort(key=lambda it: natural_sort_key(it.game_type or ""))
        elif mode == "path":
            rows.sort(key=lambda it: natural_sort_key(it.path or ""))
        elif mode == "state":
            rank = {"exact": 0, "unknown": 1, "approx": 2, "empty": 3, "missing": 4}
            rows.sort(key=lambda it: rank.get(it.state, 9))
        else:
            rows.sort(key=lambda it: natural_sort_key(it.name or ""))
        return rows

    def _reorder_records_in_folders(self, keys, mode: str) -> int:
        """只改文件夹内记录顺序，不碰文件夹顺序，也不改写 XML 文档顺序。"""
        if self.doc is None:
            return 0
        self._ensure_manual_order(self._base_sorted_items())
        full = list(self.manual_order_ids or [])
        by_id = {id(it): it for it in self.doc.items}
        changed = 0
        for key in set(keys):
            positions = [i for i, item_id in enumerate(full)
                         if item_id in by_id
                         and item_folder_key(by_id[item_id]) == key]
            if len(positions) < 2:
                continue
            records = [by_id[full[i]] for i in positions]
            ordered = self._sort_records_for_mode(records, mode)
            if [id(it) for it in ordered] == [id(it) for it in records]:
                continue
            for pos, it in zip(positions, ordered):
                full[pos] = id(it)
            changed += 1
        if not changed:
            return 0
        self.manual_order_ids = full
        self.manual_order_dirty = True
        return changed

    def sort_selected_folder_records(self, keys, mode: str):
        if self.doc is None or not keys:
            return
        keys = set(keys)
        before = self._view_state()
        scroll = self._scroll_snapshot()
        anchor = self._folder_scroll_anchor(keys)
        changed = self._reorder_records_in_folders(keys, mode)
        if not changed:
            self._set_status("所选文件夹内对象顺序没有变化")
            return
        # 记录排序永远保持当前视图和文件夹位置，不切换到 pak/文档 XML 顺序。
        self.refresh_view(keep_selection=False)
        self.select_folders(keys)
        self._restore_scroll(scroll, anchor)
        self._push_view_action("排序文件夹内记录", before)
        self._set_status("已调整 %d 个文件夹内的对象顺序（文件夹位置不变）"
                         % changed)

    def toggle_folder_tree(self, checked=False):
        enabled = bool(checked)
        self.model.group_folders = enabled
        self.model.collapsed_folders.clear()
        self.table.setColumnHidden(6, enabled or self.hide_folder_column)
        if hasattr(self, "act_folder_tree"):
            self.act_folder_tree.setChecked(enabled)
        self.refresh_view(keep_selection=False)
        self.settings.set("folder_tree", enabled)

    def toggle_folder_column(self, checked=False):
        """隐藏主列表的“文件夹”列；文件夹树开启时该列本来就隐藏。"""
        self.hide_folder_column = bool(checked)
        if not self.model.group_folders:
            self.table.setColumnHidden(6, self.hide_folder_column)
        if hasattr(self, "act_hide_folder_column"):
            self.act_hide_folder_column.setChecked(self.hide_folder_column)
        self.settings.set("hide_folder_column", self.hide_folder_column)
        self._set_status("文件夹列已隐藏" if self.hide_folder_column else "文件夹列已显示")

    def _sort_rows(self, rows: list[Item]) -> list[Item]:
        col = self.sort_col
        key_name = ItemModel.COLS[col][0]
        if key_name == "no":
            order = {id(it): i for i, it in enumerate(self.doc.items)}
            return sorted(rows, key=lambda it: order.get(id(it), 0), reverse=self.sort_desc)
        if key_name == "state":
            rank = {"exact": 0, "unknown": 1, "approx": 2, "empty": 3, "missing": 4}
            return sorted(rows, key=lambda it: rank.get(it.state, 9), reverse=self.sort_desc)
        if key_name == "folder":
            return sorted(rows, key=lambda it: natural_sort_key(
                (it.pak or "").casefold() + "\\" + item_folder_path(it)),
                reverse=self.sort_desc)
        return sorted(rows, key=lambda it: natural_sort_key(getattr(it, key_name) or ""),
                      reverse=self.sort_desc)

    def _sort_rows_by_pak(self, rows: list[Item]) -> list[Item]:
        """按 pak 内 zip 条目顺序排列主列表，未命中的记录回退 XML 顺序。"""
        if not rows:
            return []
        original = {id(it): i for i, it in enumerate(self.doc.items if self.doc else [])}
        pak_order = {p.path.casefold(): i for i, p in enumerate(self.index.paks)} \
            if self.index is not None else {}

        def key(it: Item):
            xml = original.get(id(it), 0)
            pak = (it.pak or "").casefold()
            rank = None
            if self.index is not None:
                try:
                    rank = self.index.archive_rank(it.pak, it.detail)
                except Exception:
                    rank = None
            if rank is None:
                return (1, pak_order.get(pak, 10 ** 9), xml, pak)
            return (0, pak_order.get(pak, 10 ** 9), rank, xml)

        return sorted(rows, key=key)

    def _folder_rank_from_rows(self, rows: list[Item]) -> dict[tuple[str, str], int]:
        rank: dict[tuple[str, str], int] = {}
        for it in rows:
            key = item_folder_key(it)
            if key not in rank:
                rank[key] = len(rank)
        return rank

    def _sort_rows_by_scheme(self, rows: list[Item]) -> list[Item]:
        """按数据源排序方案排列主列表，文件夹记录数用于 count 模式。"""
        mode = self.sort_scheme
        if mode == "archive":
            return list(rows)
        if mode == "pak":
            return self._sort_rows_by_pak(rows)
        if mode in ("name_asc", "name_desc"):
            return sorted(rows, key=lambda it: natural_sort_key(it.name or ""),
                          reverse=(mode == "name_desc"))
        counts = Counter(self._item_dir_key(it) for it in self.doc.items)

        def key(it: Item):
            count = counts.get(self._item_dir_key(it), 0)
            return (count if mode == "count_asc" else -count,
                    natural_sort_key(it.name or ""))

        return sorted(rows, key=key)

    def sort_all_by_pak(self):
        """把当前文档所有记录按 pak 内原始顺序重排，并清除手动二次顺序。"""
        if self.doc is None:
            self._set_status("当前没有打开文档")
            return
        before = self._view_state()
        had_secondary = bool(self.manual_order_dirty)
        scroll = self._scroll_snapshot()
        # 只重置对象的排序/二次顺序，文件夹顺序保持不动，也不改写 XML。
        self.manual_order_ids = None
        self.manual_order_dirty = False
        self.sort_scheme = "pak"
        self.sort_col, self.sort_desc = -1, False
        self.header.sort_col = -1
        self.header.sort_desc = False
        self.header.viewport().update()
        self.refresh_view(keep_selection=True)
        self._restore_scroll(scroll)
        self._push_view_action("所有对象按 pak 排序", before)
        self._update_actions()
        self._update_sort_menu()
        suffix = "（已清除二次顺序）" if had_secondary else ""
        self._set_status("所有对象已按 pak 内原始顺序显示（文件夹位置不变）%s"
                         % suffix)

    def set_sort_scheme(self, mode: str):
        if mode not in MAIN_SORT_LABELS:
            return
        before = self._view_state()
        # 再次点击同一排序方案也重新计算，丢弃二次拖动顺序。
        had_secondary = bool(self.manual_order_dirty)
        self.manual_order_ids = None
        self.manual_order_dirty = False
        self.sort_scheme = mode
        self.sort_col, self.sort_desc = -1, False
        self.header.sort_col = -1
        self.header.sort_desc = False
        self.header.viewport().update()
        self.refresh_view()
        self._push_view_action("切换排序方案", before)
        self._update_actions()
        self._update_sort_menu()
        prefix = "已重置二次顺序 · " if had_secondary else ""
        if mode == "pak":
            self._set_status(prefix + "排序：按 pak 内原始顺序")
        elif mode == "archive":
            self._set_status(prefix + "排序：文档顺序（XML 原始顺序）")
        else:
            self._set_status(prefix + "排序方案 · %s" % MAIN_SORT_LABELS[mode])

    def set_sort(self, col: int, desc: bool = False):
        if col < 0:
            self.set_sort_scheme(DEFAULT_MAIN_SORT_SCHEME)
            return
        before = self._view_state()
        self.sort_scheme = ""
        self.manual_order_ids = None
        self.manual_order_dirty = False
        self.sort_col, self.sort_desc = (col, desc) if col >= 0 else (-1, False)
        self.header.sort_col = self.sort_col
        self.header.sort_desc = self.sort_desc
        self.header.viewport().update()
        self.refresh_view()
        self._push_view_action("按列排序", before)
        self._update_actions()
        self._set_status("排序：%s %s" % (ItemModel.COLS[col][1], "降序" if desc else "升序"))

    def on_header_clicked(self, col: int):
        if col < 0:
            return
        if self.sort_col != col:
            self.set_sort(col, False)
        elif not self.sort_desc:
            self.set_sort(col, True)
        else:
            self.set_sort(-1)

    def _update_sort_menu(self):
        for key, act in self.sort_scheme_actions.items():
            act.setChecked(self.sort_col < 0 and self.sort_scheme == key)
        for i, a in enumerate(self.sort_actions):
            a.setCheckable(True)
            a.setChecked(i == self.sort_col)
            base = ItemModel.COLS[i][1]
            if i == self.sort_col:
                a.setText(base + (" ▼" if self.sort_desc else " ▲"))
            else:
                a.setText(base)

    def _update_title(self):
        base = "%s %s" % (APP_NAME, VERSION)
        if self.doc:
            base = "%s — %s %s" % (self.doc.label, APP_NAME, VERSION)
        if self.doc and self.doc.dirty:
            base += " *"
        self.setWindowTitle(base)

    def _mark_dirty(self):
        if self.doc:
            self.doc.dupe_names = Counter(i.name for i in self.doc.items if i.name)
            self.model.dupe_names = self.doc.dupe_names
            self.doc.dirty = len(self.doc.undo_stack) != self.doc.clean_depth
            self.model.refresh_all()
            if hasattr(self, "nav"):
                self.nav.set_count("state", "dupe",
                                   sum(c for c in self.doc.dupe_names.values() if c > 1))
        self._sync_type_sections()
        self._update_title()
        self._update_actions()

    # -----------------------------------------------------------------
    #  计数 / 状态
    # -----------------------------------------------------------------
    def _update_counts(self):
        total = len(self.doc.items) if self.doc else 0
        shown = len(self.model.rows)
        sel = len(self.selected_items())
        text = "%s 个项目    选中 %d 个项目" % ("{:,}".format(total), sel)
        folders = len(self.selected_folders()) if getattr(self.model, "group_folders", False) else 0
        if folders:
            text += "    选中 %d 个文件夹" % folders
        if shown != total:
            text += "    显示 %s 个" % "{:,}".format(shown)
        self.lbl_count.setText(text)
        if not self.doc:
            self.lbl_stats.setText("")
            return
        counts = Counter(it.state for it in self.doc.items)
        self.lbl_stats.setText("精确 %d · 近似 %d · 未找到 %d" % (
            counts.get("exact", 0) + counts.get("unknown", 0),
            counts.get("approx", 0), counts.get("missing", 0)))

    def _set_status(self, text: str):
        self.lbl_msg.setText(text)

    def _update_actions(self):
        has_doc = self.doc is not None
        if not hasattr(self, "btn_undo"):
            return
        sel = len(self.selected_items()) if has_doc else 0
        doc_actions = (self.act_save, self.act_save_as, self.act_write_pak,
                       self.act_add, self.act_dup, self.act_del, self.act_batch,
                       self.act_find, self.act_copy, self.act_copy_path,
                       self.act_validate, self.act_apply_sort, self.act_fit,
                       self.act_reset_cols, self.act_all, self.act_invert,
                       self.act_odd, self.act_even, self.act_step, self.act_clear,
                       self.act_focus_search)
        for act in doc_actions:
            act.setEnabled(has_doc)
        for act in self.sort_actions:
            act.setEnabled(has_doc)
        for act in self.sort_scheme_actions.values():
            act.setEnabled(has_doc)
        self.search.setEnabled(has_doc)
        self.search.setPlaceholderText("搜索名称或路径" if has_doc else "请先选择 Data 目录")

        states = ((self.act_undo, bool(self.doc and (self.doc.undo_stack
                                                      or self.view_undo_stack))),
                  (self.act_redo, bool(self.doc and (self.doc.redo_stack
                                                      or self.view_redo_stack))),
                  (self.act_write_pak, bool(self.doc and self.doc.pak_path)),
                  (self.act_del, sel > 0), (self.act_dup, sel > 0),
                  (self.act_batch, sel > 0), (self.act_copy, sel > 0),
                  (self.act_copy_path, sel > 0),
                  (self.act_apply_sort,
                   (self.manual_order_dirty or self.sort_col >= 0 or self.sort_scheme in
                    ("pak", "count_desc", "count_asc", "name_asc", "name_desc"))
                   and not self._has_filter()))
        for act, on in states:
            act.setEnabled(on)
        for btn, on in ((self.btn_undo, bool(self.doc and (self.doc.undo_stack
                                                           or self.view_undo_stack))),
                        (self.btn_redo, bool(self.doc and (self.doc.redo_stack
                                                           or self.view_redo_stack))),
                        (self.btn_new, has_doc), (self.btn_batch, sel > 0),
                        (self.btn_find, has_doc), (self.btn_del, sel > 0),
                        (self.btn_select, has_doc),
                        (self.btn_save, has_doc)):
            btn.setEnabled(on)

    # -----------------------------------------------------------------
    #  选择
    # -----------------------------------------------------------------
    def selected_items(self) -> list[Item]:
        sm = self.table.selectionModel()
        if sm is None:
            return []
        rows = sorted({idx.row() for idx in sm.selectedRows()})
        return [it for it in (self.model.item_at(r) for r in rows) if it is not None]

    def _select_rows(self, rows: list[int], mode=QItemSelectionModel.SelectionFlag.ClearAndSelect,
                     scroll: bool = False):
        rows = sorted(set(r for r in rows if 0 <= r < self.model.rowCount()))
        if not rows:
            if mode & QItemSelectionModel.SelectionFlag.ClearAndSelect:
                self.table.clearSelection()
            return
        sel = QItemSelection()
        start = prev = rows[0]
        for r in rows[1:]:
            if r == prev + 1:
                prev = r
                continue
            sel.select(self.model.index(start, 0), self.model.index(prev, self.model.columnCount() - 1))
            start = prev = r
        sel.select(self.model.index(start, 0), self.model.index(prev, self.model.columnCount() - 1))
        self.table.selectionModel().select(sel, mode | QItemSelectionModel.SelectionFlag.Rows)
        if scroll:
            self.table.scrollTo(self.model.index(rows[0], 0),
                                QAbstractItemView.ScrollHint.PositionAtCenter)

    def select_items_list(self, items: list[Item], scroll: bool = True):
        rows = [self.model.row_of(it) for it in items]
        self._select_rows([r for r in rows if r >= 0], scroll=scroll)

    def select_all(self):
        rows = self.model.item_rows()
        if rows:
            self._select_rows(rows)

    def clear_selection(self):
        self.table.clearSelection()

    def invert_selection(self):
        rows = self.model.item_rows()
        if not rows:
            return
        current = {idx.row() for idx in self.table.selectionModel().selectedRows()}
        self._select_rows([r for r in rows if r not in current])

    def select_parity(self, odd: bool):
        rows_all = self.model.item_rows()
        if not rows_all:
            return
        rows = [r for n, r in enumerate(rows_all) if (n % 2 == 0) == odd]
        self._select_rows(rows)
        self._set_status("已选择%s行 %d 个项目" % ("奇" if odd else "偶", len(rows)))

    def select_step(self):
        rows_all = self.model.item_rows()
        total = len(rows_all)
        if not total:
            return
        dlg = ParityDialog(self, total, len(self.selected_items()))
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        p = dlg.params()
        rows = [rows_all[i] for i in range(total)
                if i >= p["offset"] and (i - p["offset"]) % p["step"] == 0]
        mode = (QItemSelectionModel.SelectionFlag.Select if p["append"]
                else QItemSelectionModel.SelectionFlag.ClearAndSelect)
        self._select_rows(rows, mode=mode, scroll=True)
        self._set_status("每隔 %d 行选 1 行：%d 个项目" % (p["step"], len(rows)))

    def on_selection_changed(self, selected, deselected):
        items = self.selected_items()
        total = len(self.doc.items) if self.doc else 0
        self.inspector.show_items(items, self.model, total, "")
        self._update_counts()
        self._update_actions()

    # -----------------------------------------------------------------
    #  编辑
    # -----------------------------------------------------------------
    def apply_field(self, item: Item, key: str, value: str):
        if self.doc is None:
            return False
        changed = self.doc.set_field(item, key, value)
        if not changed:
            return False
        if self.index:
            item.state, item.detail, item.hint = self.index.check(item.path)
            item.pak = self.index.find_pak(item.path)
        self.model.refresh_row(item)
        self.inspector.update_live_path(item)
        self._mark_dirty()
        self._schedule_validate()
        return True

    def add_item(self):
        if self.doc is None:
            return
        current = self.selected_items()
        new = self.doc.add_item(current[0] if current else None)
        if self.index:
            new.state, new.detail, new.hint = self.index.check(new.path)
            new.pak = self.index.find_pak(new.path)
        self.refresh_view(keep_selection=False)
        row = self.model.row_of(new)
        if row >= 0:
            self._select_rows([row], scroll=True)
            self.table.setCurrentIndex(self.model.index(row, 1))
            QTimer.singleShot(30, lambda: self.table.edit(self.model.index(row, 1)))
        self._mark_dirty()
        self._set_status("已新增记录")
        self._schedule_validate()

    def rename_current(self):
        rows = [idx.row() for idx in self.table.selectionModel().selectedRows()]
        if not rows:
            return
        row = min(rows)
        self.table.setCurrentIndex(self.model.index(row, 1))
        self.table.edit(self.model.index(row, 1))

    def duplicate_items(self):
        items = self.selected_items()
        if self.doc is None or not items:
            return
        new = self.doc.duplicate(items)
        for it in new:
            if self.index:
                it.state, it.detail, it.hint = self.index.check(it.path)
                it.pak = self.index.find_pak(it.path)
        self.refresh_view(keep_selection=False)
        self.select_items_list(new)
        self._mark_dirty()
        self._set_status("已复制 %d 个" % len(new))
        self._schedule_validate()

    def delete_items(self):
        if self.table.state() == QAbstractItemView.State.EditingState:
            return
        items = self.selected_items()
        if self.doc is None or not items:
            return
        names = "、".join((it.name or "(空)") for it in items[:5])
        if len(items) > 5:
            names += " 等"
        if QMessageBox.question(
                self, "删除记录",
                "确定删除选中的 %d 条记录吗？\n\n%s\n\n可以用 Ctrl+Z 撤销。" % (len(items), names),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        n = self.doc.delete(items)
        self.refresh_view(keep_selection=False)
        self._mark_dirty()
        self._set_status("已删除 %d 条" % n)
        self._schedule_validate()

    def batch_edit(self):
        items = self.selected_items()
        if self.doc is None or not items:
            return
        dlg = BatchSetDialog(self, items, self.table.type_values, self.table.gt_values)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        changes = dlg.changes()
        if not changes:
            self._set_status("没有勾选任何字段")
            return
        self.doc._push_undo("批量修改 %d 条" % len(items))
        n = 0
        for i, it in enumerate(items, 1):
            for key, tpl in changes.items():
                value = (tpl.replace("{n}", str(i))
                         .replace("{old}", it.get(key))
                         .replace("{name}", it.name))
                if self.doc.set_field(it, key, value, push=False):
                    n += 1
        self.doc.dirty = True
        if self.index:
            for it in items:
                it.state, it.detail, it.hint = self.index.check(it.path)
                it.pak = self.index.find_pak(it.path)
        self.model.refresh_all()
        self.inspector.show_items(items, self.model, len(self.doc.items), "")
        self._mark_dirty()
        self._set_status("已修改 %d 个字段" % n)
        self._schedule_validate()

    def find_replace(self):
        if self.doc is None:
            return
        selected = self.selected_items()
        visible = self.model.rows
        pool = selected or visible
        dlg = FindReplaceDialog(self, len(selected), len(visible), len(self.doc.items))
        dlg.setup(pool)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        p = dlg.params()
        if not p["pattern"]:
            return
        scope = p["scope"]
        scope_items = selected if scope == "selected" else (list(visible) if scope == "visible"
                                                           else list(self.doc.items))
        if not scope_items:
            self._set_status("作用范围内没有记录")
            return
        flags = 0 if p["case"] else re.IGNORECASE
        try:
            rx = re.compile(p["pattern"] if p["regex"] else re.escape(p["pattern"]), flags)
        except re.error as exc:
            QMessageBox.warning(self, "正则错误", str(exc))
            return
        repl = p["replacement"]
        self.doc._push_undo("替换 %d 条" % len(scope_items))
        hit_items = 0
        hit_fields = 0
        for it in scope_items:
            hit = False
            for field in p["fields"]:
                old = it.get(field) or ""
                new = rx.sub(lambda _m: repl, old)
                if new != old:
                    child = it.el.find(field)
                    if child is None:
                        child = ET.SubElement(it.el, field)
                    child.text = new
                    setattr(it, field, new)
                    hit = True
                    hit_fields += 1
            if hit:
                hit_items += 1
        if hit_items:
            self.doc.dirty = True
            self.doc.dupe_names = Counter(i.name for i in self.doc.items if i.name)
            self.model.dupe_names = self.doc.dupe_names
            self.model.refresh_all()
            self._mark_dirty()
            self._schedule_validate()
        self._set_status("已替换 %d 条 / %d 个字段" % (hit_items, hit_fields))

    def undo(self):
        if self.doc is None:
            return
        doc_seq = (self.doc.undo_seq[-1] if (self.doc.undo_stack and self.doc.undo_seq)
                   else -1)
        view_seq = (self.view_undo_stack[-1]["seq"]
                    if self.view_undo_stack else -1)
        if view_seq > doc_seq:
            self._undo_view()
            return
        if not self.doc.undo_stack:
            self._set_status("没有可撤销的操作")
            return
        label = self.doc.undo_label
        rows = [self.doc.index_of(it) for it in self.selected_items()]
        if self.doc.undo():
            self._after_undo_redo(rows)
            self._set_status("已撤销：%s" % label)
        else:
            self._set_status("撤销失败")

    def redo(self):
        if self.doc is None:
            return
        doc_seq = (self.doc.redo_seq[-1] if (self.doc.redo_stack and self.doc.redo_seq)
                   else -1)
        view_seq = (self.view_redo_stack[-1]["seq"]
                    if self.view_redo_stack else -1)
        # 重做按“被撤销的相反顺序”恢复：先恢复序号更早的动作。
        if view_seq >= 0 and (doc_seq < 0 or view_seq < doc_seq):
            self._redo_view()
            return
        if not self.doc.redo_stack:
            self._set_status("没有可重做的操作")
            return
        label = self.doc.redo_label
        rows = [self.doc.index_of(it) for it in self.selected_items()]
        if self.doc.redo():
            self._after_undo_redo(rows)
            self._set_status("已重做：%s" % label)
        else:
            self._set_status("重做失败")

    def _after_undo_redo(self, rows: list[int]):
        targets = [self.doc.items[r] for r in rows if 0 <= r < len(self.doc.items)]
        self.manual_order_ids = None
        self.manual_order_dirty = False
        # 撤销会重建 Item，先重新校验 pak 路径与状态，再按 pak 排序刷新。
        self.validate(quiet=True)
        self.refresh_view(keep_selection=False)
        self.select_items_list(targets)
        self._mark_dirty()
        self._update_actions()

    def apply_sort_order(self):
        if self.doc is None or self._has_filter():
            return
        if (self.sort_col < 0 and self.sort_scheme == "archive"
                and not self.manual_order_dirty):
            return
        order = list(self.model.rows)
        scroll = self._scroll_snapshot()
        if self.doc.reorder_like(order):
            self.sort_col, self.sort_desc = -1, False
            self.sort_scheme = "archive"
            self.manual_order_ids = None
            self.manual_order_dirty = False
            self.header.sort_col = -1
            self.header.viewport().update()
            self.refresh_view()
            self._restore_scroll(scroll)
            self._mark_dirty()
            self._set_status("已按当前排序重写文档顺序")

    def _visible_target_to_doc(self, target: int, moving: list[Item]) -> int:
        """把筛选列表里的插入行号换算成文档 items 的插入下标。

        插入点紧贴目标位置的可见对象：目标行之前就插在它之前，拖到列表末尾
        就插在最后一个可见对象之后。被拖动的对象本身不作为锚点，避免落在
        自己身上时算错；筛选隐藏的对象位置保持不动。
        """
        if self.doc is None:
            return 0
        display = self.model.display_rows
        if not display:
            return 0
        moving_ids = {id(it) for it in moving}
        target = max(0, int(target))
        if target < len(display):
            for entry in display[target:]:
                if not isinstance(entry, Item) or id(entry) in moving_ids:
                    continue
                try:
                    return self.doc.items.index(entry)
                except ValueError:
                    continue
            return len(self.doc.items)
        for entry in reversed(display):
            if not isinstance(entry, Item) or id(entry) in moving_ids:
                continue
            try:
                return self.doc.items.index(entry) + 1
            except ValueError:
                continue
        return len(self.doc.items)

    def _folder_drag_error(self, rows: list[int], target: int) -> str:
        """文件夹树模式下禁止把记录拖到别的文件夹分组。"""
        if not getattr(self.model, "group_folders", False):
            return ""
        items = [self.model.item_at(r) for r in rows]
        items = [it for it in items if it is not None]
        if not items:
            return ""
        keys = {item_folder_key(it) for it in items}
        if len(keys) > 1:
            return "只能在同一文件夹内拖动排序：所选对象来自多个文件夹"
        if not self.model.can_move_rows_to(rows, target):
            return "不能跨文件夹拖动：对象必须留在原文件夹内"
        return ""

    def on_rows_dropped(self, rows: list[int], target: int):
        if self.doc is None:
            return
        items = [self.model.item_at(r) for r in rows]
        items = [it for it in items if it is not None]
        if not items:
            return
        folder_error = self._folder_drag_error(rows, target)
        if folder_error:
            self._set_status(folder_error)
            return
        before = self._view_state()
        moving_ids = {id(it) for it in items}
        display = self.model.display_rows
        visible_items = [e for e in display if isinstance(e, Item)]
        moving = [it for it in visible_items if id(it) in moving_ids]
        if not moving:
            return
        if self.manual_order_ids is None:
            self._ensure_manual_order(self._base_sorted_items())
        scroll_value = self.table.verticalScrollBar().value()
        # 目标行之前/之后第一个非拖动记录，作为二次顺序的插入锚点。
        anchor = None
        for entry in display[max(0, int(target)):]:
            if isinstance(entry, Item) and id(entry) not in moving_ids:
                anchor = entry
                break
        full = [item_id for item_id in (self.manual_order_ids or [])
                if item_id not in moving_ids]
        anchor_id = id(anchor) if anchor is not None else None
        if anchor_id in full:
            pos = full.index(anchor_id)
        elif anchor is None:
            # 拖到列表末尾：插在最后一个非拖动可见记录之后，
            # 而不是越过筛选隐藏的记录跑到整个文档最后。
            last_id = None
            for entry in reversed(display):
                if isinstance(entry, Item) and id(entry) not in moving_ids:
                    last_id = id(entry)
                    break
            pos = full.index(last_id) + 1 if last_id in full else len(full)
        else:
            pos = len(full)
        full[pos:pos] = [id(it) for it in moving]
        if full == self.manual_order_ids:
            self._set_status("显示顺序没有变化")
            return
        self.manual_order_ids = full
        self.manual_order_dirty = True
        self.refresh_view(keep_selection=False)
        self.select_items_list(moving, scroll=False)
        # 拖动只改变行顺序，不应把整个列表自动滚到选中项。
        bar = self.table.verticalScrollBar()
        bar.setValue(min(scroll_value, bar.maximum()))
        if self._has_filter():
            self._set_status("已调整筛选结果中 %d 个对象的二次顺序" % len(moving))
        else:
            self._set_status("已调整 %d 个对象的二次顺序；点当前排序方案可重置" % len(moving))
        self._push_view_action("拖动对象排序", before)

    def move_row_by(self, row: int, direction: int):
        if self.doc is None or not self.table.reorder_enabled:
            return
        visible = self.model.display_rows
        if not (0 <= row < len(visible)) or not isinstance(visible[row], Item):
            return
        if direction < 0 and row <= 0:
            self._set_status("已经在当前列表最前面")
            return
        if direction > 0 and row >= len(visible) - 1:
            self._set_status("已经在当前列表最后面")
            return
        target = row - 1 if direction < 0 else row + 2
        self.on_rows_dropped([row], target)

    # -----------------------------------------------------------------
    #  校验
    # -----------------------------------------------------------------
    def _schedule_validate(self):
        self._validate_timer.start()

    def _current_issue_ids(self) -> set[int]:
        ids: set[int] = set()
        for issue in self.issues.issues:
            if issue.level in ("error", "warn"):
                ids.update(id(it) for it in issue.items)
        return ids

    def show_only_issues(self, enabled: bool):
        """校验条“只看异常”：显示全部未找到、近似、空字段、重复名称等记录。"""
        if self.doc is None:
            return
        if not enabled:
            self.issue_only = False
            self.issue_ids = set()
            self.issue_scope = None
            self.issues.set_active_issue(None)
            prev = getattr(self, "_issue_prev_collapsed", None)
            if prev is not None:
                self.model.collapsed_folders = set(prev)
                self._issue_prev_collapsed = None
            self.refresh_view(keep_selection=False)
            self._set_status("已显示全部记录")
            return
        ids = self._current_issue_ids()
        if not ids:
            self.issue_only = False
            self.issue_ids = set()
            self.issue_scope = None
            self.issues.set_active_issue(None)
            if self.issues.solo.isChecked():
                self.issues.set_solo_checked(False)
            self.refresh_view(keep_selection=False)
            self._set_status("没有可显示的异常项目")
            return
        was_issue_view = self.issue_only
        self.issue_only = True
        self.issue_ids = ids
        self.issue_scope = None
        self.issues.set_active_issue(None)
        # “全部异常”展开所有文件夹；关闭时恢复之前的折叠状态。
        if not was_issue_view:
            self._issue_prev_collapsed = set(self.model.collapsed_folders)
        self.model.collapsed_folders.clear()
        # “全部异常”是独立视图，清掉搜索/眼睛筛选，避免只看到其中一部分。
        self._clear_jump_filters()
        self.refresh_view(keep_selection=False)
        self.table.scrollToTop()
        self._set_status("只看异常：%d 个项目" % len(ids))

    def show_only_issue(self, issue: Optional[Issue]):
        """点击校验条某一行右侧眼睛：只显示这一类异常。"""
        if self.doc is None or issue is None:
            return
        if self.issue_only and self.issue_scope == issue.title:
            self.show_only_issues(False)
            self.issues.set_solo_checked(False)
            return
        ids = {id(it) for it in issue.items}
        if not ids:
            self._set_status("这一类异常没有可显示的记录")
            return
        was_issue_view = self.issue_only
        self.issue_only = True
        self.issue_ids = ids
        self.issue_scope = issue.title
        if not was_issue_view:
            self._issue_prev_collapsed = set(self.model.collapsed_folders)
        if self.issues.solo.isChecked():
            self.issues.set_solo_checked(False)
        self.model.collapsed_folders.clear()
        self._clear_jump_filters()
        self.issues.set_active_issue(issue)
        self.refresh_view(keep_selection=False)
        self.table.scrollToTop()
        self._set_status("只看异常：%s（%d 个项目）" % (issue.title, len(ids)))

    def validate(self, quiet: bool = False):
        if self.doc is None:
            return
        self.doc.recheck(self.index)
        if self.index:
            for it in self.doc.items:
                it.pak = self.index.find_pak(it.path)
        issues = collect_issues(self.doc)
        self.issues.set_issues(issues)
        if self.issue_only:
            if self.issue_scope:
                issue = next((i for i in issues if i.title == self.issue_scope
                              and i.level in ("error", "warn")), None)
                ids = {id(it) for it in issue.items} if issue else set()
            else:
                issue = None
                ids = self._current_issue_ids()
            if ids:
                self.issue_ids = ids
                if issue is not None:
                    self.issues.set_active_issue(issue)
                self.refresh_view(keep_selection=False)
            else:
                self.issue_only = False
                self.issue_ids = set()
                self.issue_scope = None
                self.issues.set_active_issue(None)
                self.issues.set_solo_checked(False)
                self.refresh_view(keep_selection=False)
        if self.act_show_issues.isChecked():
            self.issues.setVisible(bool(self.issues.issues))
        self._update_counts()
        if not quiet:
            errors = sum(1 for i in issues if i.level == "error")
            warns = sum(1 for i in issues if i.level == "warn")
            self._set_status("校验完成：%d 个错误，%d 个警告" % (errors, warns))
        self.model.refresh_all()

    def _folder_issues(self, records: list[Item]) -> list[Issue]:
        """只针对所选文件夹内的记录生成校验问题。"""
        missing = [it for it in records if it.state == "missing"]
        approx = [it for it in records if it.state == "approx"]
        empty_path = [it for it in records if it.state == "empty"]
        unknown = [it for it in records if it.state == "unknown"]
        blank = [it for it in records
                 if not (it.name and it.type and it.game_type and it.path)]
        dupe = Counter((item_folder_key(it), it.name)
                       for it in records if it.name)
        dupe_groups = [key for key, count in dupe.items() if count > 1]
        dupe_set = set(dupe_groups)
        dupe_items = [it for it in records
                      if it.name and (item_folder_key(it), it.name) in dupe_set]

        issues = []
        if missing:
            details = "\n".join(
                "%s：%s" % (it.name or "（空）", it.path or "（空路径）")
                for it in missing[:12])
            issues.append(Issue(
                "error", "未找到 %d 条" % len(missing),
                "这些 path 在当前 Data 的 pak 中没有找到，可能属于基础游戏或其他 mod。\n" + details,
                missing))
        if approx:
            details = "\n".join(
                "%s：%s（%s）" % (it.name or "（空）", it.path or "（空路径）", it.hint)
                for it in approx[:12])
            issues.append(Issue(
                "warn", "路径近似 %d 条" % len(approx),
                "路径没有精确命中，只按末两级或同名匹配到其它目录，建议核对。\n" + details,
                approx))
        if empty_path:
            issues.append(Issue(
                "warn", "路径为空 %d 条" % len(empty_path),
                "这些记录没有填写 path，游戏无法定位资源。", empty_path))
        if unknown:
            issues.append(Issue(
                "warn", "未校验 %d 条" % len(unknown),
                "当前没有可用的 pak 索引，无法确认这些路径是否存在。", unknown))
        if dupe_groups:
            issues.append(Issue(
                "warn", "重复名称 %d 组" % len(dupe_groups),
                "所选文件夹内有名称出现多次；如果它们指向不同资源，打包或加载时可能混淆。",
                dupe_items))
        if blank:
            issues.append(Issue(
                "warn", "字段为空 %d 条" % len(blank),
                "name / type / game_type / path 有缺失。", blank))
        return issues

    def check_selected_folders(self, keys):
        """右键校验选中的文件夹，列出未找到等问题。"""
        if self.doc is None or not keys:
            return
        key_set = set(keys)
        folders = [f for f in self.selected_folders() if f.key in key_set]
        self.doc.recheck(self.index)
        if self.index:
            for it in self.doc.items:
                it.pak = self.index.find_pak(it.path)
        records = [it for it in self.doc.items
                   if item_folder_key(it) in key_set]
        self.model.refresh_all()
        self._update_counts()
        if not records:
            QMessageBox.information(self, "校验所选文件夹",
                                    "所选文件夹内没有记录。")
            return
        labels = []
        for folder in folders:
            label = folder.label or folder.path or ROOT_DIR_LABEL
            if label not in labels:
                labels.append(label)
        if not labels:
            labels = ["所选文件夹"]
        issues = self._folder_issues(records)
        if not issues:
            QMessageBox.information(
                self, "校验所选文件夹",
                "已校验 %d 条记录：未发现缺失、近似、空路径或重复名称。"
                % len(records))
            self._set_status("校验所选文件夹：%d 条记录，未发现问题" % len(records))
            return
        dlg = FolderCheckDialog(self, self.theme, labels, len(records), issues)
        dlg.selectItems.connect(self.select_items_list)
        dlg.exec()
        missing = sum(len(i.items) for i in issues if i.title.startswith("未找到"))
        self._set_status("校验所选文件夹：%d 条记录，未找到 %d 条"
                         % (len(records), missing))

    # -----------------------------------------------------------------
    #  保存 / 写回
    # -----------------------------------------------------------------
    def set_save_direct(self, checked: bool):
        self.save_direct = bool(checked)
        self.settings.set("save_direct_to_source", self.save_direct)
        self._update_save_tip()
        self._set_status("保存模式：直接写回原 XML" if self.save_direct
                         else "保存模式：另存为 XML 文件")

    def _update_save_tip(self):
        if getattr(self, "chk_save_original", None) is not None \
                and self.chk_save_original.isChecked():
            tip = "保存时直接写回原 XML/pak（自动备份，不弹出另存为）"
        else:
            tip = "保存为单独的 XML 文件；从 pak 打开时会弹出另存为"
        if hasattr(self, "btn_save"):
            self.btn_save.setToolTip(tip)
        if hasattr(self, "act_save"):
            self.act_save.setToolTip(tip)

    def _commit_view_order_for_save(self) -> bool:
        """保存前把当前二次显示顺序写进文档；没有拖动过则不动顺序。"""
        if self.doc is None or not self.manual_order_dirty:
            return False
        by_id = {id(it): it for it in self.doc.items}
        ordered: list[Item] = []
        seen: set[int] = set()
        for item_id in (self.manual_order_ids or []):
            item = by_id.get(item_id)
            if item is None or id(item) in seen:
                continue
            ordered.append(item)
            seen.add(id(item))
        ordered.extend(it for it in self.doc.items if id(it) not in seen)
        if len(ordered) != len(self.doc.items) or ordered == self.doc.items:
            return False
        return self.doc.reorder_like(ordered, "按当前显示顺序保存")

    def save_current(self):
        if self.doc is None:
            return
        if getattr(self, "chk_save_original", None) is not None \
                and self.chk_save_original.isChecked():
            self.save_to_original()
        else:
            self.save_xml(False)

    def save_to_original(self):
        """保存到原始来源：pak 内原 XML，或打开的外部 XML 文件。"""
        if self.doc is None:
            return
        if self.doc.pak_path and self.doc.member:
            self.write_back_pak()
            return
        if self.current_xml_path and os.path.isfile(self.current_xml_path):
            self.save_xml(False)
            return
        QMessageBox.information(
            self, "无法写回原 XML",
            "当前文档不是从 pak 或外部 XML 文件打开的，无法直接写回。\n\n"
            "请取消“写回原 XML”，再使用“另存为…”指定保存位置。")

    def _default_save_path(self) -> str:
        folder = self.crumb._path or DEFAULT_DIR
        if self.doc and self.doc.pak_path:
            folder = os.path.dirname(folder.rstrip("\\/"))
        name = ("objects_edited.xml"
                if self.doc is not None and self.doc.member
                and self.doc.member.lower() == "objects.xml"
                else "modobjects_edited.xml")
        return os.path.join(folder, name)

    def save_xml(self, save_as: bool = False):
        if self.doc is None:
            return
        from PySide6.QtWidgets import QFileDialog
        path = ""
        if not save_as and self.current_xml_path and os.path.isfile(self.current_xml_path):
            path = self.current_xml_path
        if not path:
            default = self._default_save_path()
            path, _ = QFileDialog.getSaveFileName(self, "保存 modobjects.xml", default,
                                                  "XML 文件 (*.xml);;所有文件 (*.*)")
            if not path:
                return
        if not path.lower().endswith(".xml"):
            path += ".xml"
        committed = self._commit_view_order_for_save()
        try:
            if os.path.exists(path) and not self.no_backup:
                bak = path + ".bak"
                if not os.path.exists(bak):
                    shutil.copy2(path, bak)
            with open(path, "wb") as f:
                f.write(self.doc.to_bytes())
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "保存失败", str(exc))
            return
        self.doc.dirty = False
        self.doc.clean_depth = len(self.doc.undo_stack)
        if self.doc.pak_path is None:
            self.current_xml_path = path
        archive_view = (committed or self.manual_order_dirty
                        or (self.sort_scheme == "archive" and self.sort_col < 0))
        self._remember_archive_view(archive_view, path)
        self.settings.set("last_xml", path)
        self._update_title()
        self._update_actions()
        suffix = "（已按当前显示顺序）" if committed else ""
        self._set_status("已保存：%s%s" % (path, suffix))

    def write_back_pak(self):
        if self.doc is None or not self.doc.pak_path or not self.doc.member:
            return
        pak = self.doc.pak_path
        if not os.path.isfile(pak):
            QMessageBox.warning(self, "找不到 pak", pak)
            return
        size = os.path.getsize(pak)
        data = self.doc.to_bytes()
        backup_note = ("不生成 .bak 备份，直接替换原 pak（可在“设置”里重新开启备份）。"
                       if self.no_backup else
                       "先备份原 pak（.bak-时间戳），再替换。")
        msg = ("将把当前编辑结果写回：\n\n%s\n条目：%s\n原 pak：%s\n新 XML：%s\n\n"
               "程序会先写临时文件并校验，%s\n"
               "请先关闭游戏和压缩软件。\n\n继续吗？" % (
                   os.path.basename(pak), self.doc.member, human_size(size), human_size(len(data)),
                   backup_note))
        if QMessageBox.question(self, "写回 pak", msg,
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        committed = self._commit_view_order_for_save()
        data = self.doc.to_bytes()
        dlg = WritePakDialog(self, pak, self.doc.member, data,
                             make_backup=not self.no_backup)
        result = dlg.exec()
        if result == QDialog.DialogCode.Accepted and dlg.saved:
            self.doc.dirty = False
            self.doc.clean_depth = len(self.doc.undo_stack)
            archive_view = (committed or self.manual_order_dirty
                            or (self.sort_scheme == "archive" and self.sort_col < 0))
            self._remember_archive_view(archive_view)
            self._update_title()
            suffix = "（已按当前显示顺序）" if committed else ""
            self._set_status("已写回 %s%s" % (os.path.basename(pak), suffix))
            extra = ("\n\n备份：%s" % dlg.backup) if dlg.backup else "\n\n未生成 .bak 备份（设置中已关闭备份）"
            QMessageBox.information(self, "写回完成",
                                    "已写回 %s。%s" % (os.path.basename(pak), extra))
        elif dlg.error:
            QMessageBox.critical(self, "写回失败", dlg.error)

    # -----------------------------------------------------------------
    #  指令
    # -----------------------------------------------------------------
    def copy_rows(self):
        items = self.selected_items()
        if not items:
            return
        lines = ["\t".join(["name", "type", "game_type", "path"])]
        lines += ["\t".join([it.name, it.type, it.game_type, it.path]) for it in items]
        QApplication.clipboard().setText("\n".join(lines))
        self._set_status("已复制 %d 条为 TSV" % len(items))

    def copy_path(self):
        items = self.selected_items()
        if not items:
            return
        QApplication.clipboard().setText("\n".join(it.path for it in items))
        self._set_status("已复制 path（%d 条）" % len(items))

    def open_in_archiver(self):
        items = self.selected_items()
        if not items or self.index is None:
            return
        pak = (items[0].pak or
               (self.doc.pak_path if (self.doc and self.doc.pak_path) else None) or
               self.index.find_pak(items[0].path))
        if not pak or not os.path.isfile(pak):
            QMessageBox.information(self, "找不到 pak", "无法定位这条 path 所在的 pak。")
            return
        exe = find_archiver()
        try:
            if exe:
                subprocess.Popen([exe, pak])
            else:
                os.startfile(pak)  # type: ignore[attr-defined]
            self._set_status("已打开 %s" % os.path.basename(pak))
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "打开失败", str(exc))

    def locate_in_pak(self):
        """用内置压缩包窗口定位当前条目实际命中的文件/目录。"""
        items = self.selected_items()
        it = self.inspector.current_item
        if it is None and items:
            it = items[0]
        if it is None or self.index is None:
            return
        pak = it.pak or (self.doc.pak_path if (self.doc and self.doc.pak_path) else None)
        if not pak:
            pak = self.index.find_pak(it.path)
        if not pak or not os.path.isfile(pak):
            QMessageBox.information(self, "找不到 pak", "无法定位这条 path 所在的 pak。")
            return
        member = (it.detail or "").strip()
        if not member:
            QMessageBox.information(
                self, "无法精确定位",
                "这条记录没有在 pak 中命中文件或目录。\n\n"
                "可以先用“用外部压缩软件打开”查看 pak。")
            return
        self.open_pak_window(pak, member=member)
        self._set_status("已在压缩包中定位：%s" % member)

    def fit_columns(self):
        for i in (1, 2, 3, 5, 6):
            self.table.resizeColumnToContents(i)
            self.table.setColumnWidth(i, min(420, max(60, self.table.columnWidth(i) + 26)))

    def reset_columns(self):
        for i, w in enumerate([52, 300, 102, 120, 480, 90, 240]):
            self.table.setColumnWidth(i, w)
        self.header.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)

    # -----------------------------------------------------------------
    #  右键菜单
    # -----------------------------------------------------------------
    def show_context_menu(self, pos):
        menu = self.build_context_menu(pos)
        menu.exec(self.table.viewport().mapToGlobal(pos))

    def build_context_menu(self, pos) -> QMenu:
        idx = self.table.indexAt(pos)
        if idx.isValid() and not self.table.selectionModel().isSelected(idx):
            # 右键点在未选中的行上时，先把它设为唯一选择；
            # 否则菜单里的“所选文件夹/记录”仍会作用在旧选择上。
            self.table.clearSelection()
            self.table.selectRow(idx.row())
            self.table.setCurrentIndex(idx)
        menu = QMenu(self)
        folders = self.selected_folders()
        if folders:
            keys = {e.key for e in folders}
            menu.addAction("折叠所选", lambda: self._set_folders_from_menu(keys, False))
            menu.addAction("展开所选", lambda: self._set_folders_from_menu(keys, True))
            menu.addSeparator()
            if len(folders) == 1:
                entry = folders[0]
                menu.addAction(
                    "定位到数据源大纲",
                    lambda _checked=False, e=entry: self.locate_folder_in_nav(e))
                menu.addSeparator()
                nav_value = self._folder_nav_value(entry)
                note = self._nav_node_note("pakdir", nav_value)
                menu.addAction("编辑自定义标签…" if note else "自定义标签…",
                               lambda _checked=False, e=entry: self.edit_folder_label(e))
                if note:
                    menu.addAction("清除标签",
                                   lambda _checked=False, e=entry: self.clear_folder_label(e))
                    sub_note_color = menu.addMenu("标签文字颜色")
                    current_note_color = self._nav_note_color("pakdir", nav_value)
                    for name, color in NOTE_COLORS:
                        act = sub_note_color.addAction(self._color_icon(color), name)
                        if current_note_color.lower() == color.lower():
                            act.setCheckable(True)
                            act.setChecked(True)
                        act.triggered.connect(
                            lambda _checked=False, c=color, v=nav_value:
                            self._set_nav_note_color("pakdir", v, c))
                    sub_note_color.addSeparator()
                    custom_note = sub_note_color.addAction("自定义颜色…")
                    custom_note.triggered.connect(
                        lambda _checked=False, v=nav_value:
                        self._pick_nav_note_color("pakdir", v))
                    reset_note = sub_note_color.addAction("恢复默认颜色")
                    reset_note.setEnabled(bool(current_note_color))
                    reset_note.triggered.connect(
                        lambda _checked=False, v=nav_value:
                        self._clear_nav_note_color("pakdir", v))
                current_color = self.nav_colors.get(
                    self._nav_color_key("pakdir", nav_value), "")
                sub_color = menu.addMenu("添加颜色")
                for name, color in NAV_COLORS:
                    act = sub_color.addAction(self._color_icon(color), name)
                    if current_color.lower() == color.lower():
                        act.setCheckable(True)
                        act.setChecked(True)
                    act.triggered.connect(
                        lambda _checked=False, c=color, v=nav_value:
                        self._set_nav_color("pakdir", v, c))
                sub_color.addSeparator()
                custom_color = sub_color.addAction("自定义颜色…")
                custom_color.triggered.connect(
                    lambda _checked=False, v=nav_value:
                    self._pick_nav_color("pakdir", v))
                clear_color = menu.addAction("清除颜色")
                clear_color.setEnabled(bool(current_color))
                clear_color.triggered.connect(
                    lambda _checked=False, v=nav_value:
                    self._clear_nav_color("pakdir", v))
                menu.addSeparator()
            sort_folders = QMenu("排序文件夹", menu)
            for label, mode in (
                    ("按名称（0→N，A→Z）", "name_asc"),
                    ("按名称（Z→A，N→0）", "name_desc"),
                    ("按记录数（多→少）", "count_desc"),
                    ("按记录数（少→多）", "count_asc"),
                    ("按路径（A→Z）", "path")):
                act = sort_folders.addAction(label)
                act.triggered.connect(
                    lambda _checked=False, m=mode: self.sort_selected_folders(keys, m))
            menu.addMenu(sort_folders)
            sort_records = QMenu("排序文件夹内记录", menu)
            for label, mode in (
                    ("按名称（0→N，A→Z）", "name_asc"),
                    ("按名称（Z→A，N→0）", "name_desc"),
                    ("按类型", "type"),
                    ("按游戏类型", "game_type"),
                    ("按路径", "path"),
                    ("按状态", "state"),
                    ("按 pak 内原始顺序", "archive")):
                act = sort_records.addAction(label)
                act.triggered.connect(
                    lambda _checked=False, m=mode: self.sort_selected_folder_records(keys, m))
            menu.addMenu(sort_records)
            menu.addAction("校验所选文件夹",
                           lambda: self.check_selected_folders(keys))
            menu.addSeparator()
        items = self.selected_items()
        if items:
            menu.addAction(self.act_batch)
            menu.addAction(self.act_dup)
            menu.addAction(self.act_del)
            menu.addSeparator()
            same_type = menu.addAction("选中同类型（%s）" % (items[0].type or "空"))
            same_type.triggered.connect(lambda: self._select_same("type", items[0].type))
            same_gt = menu.addAction("选中同游戏类型（%s）" % (items[0].game_type or "空"))
            same_gt.triggered.connect(lambda: self._select_same("game_type", items[0].game_type))
            menu.addSeparator()
            menu.addAction(self.act_copy_path)
            menu.addAction(self.act_copy)
            menu.addSeparator()
            act_nav = menu.addAction("定位到数据源大纲", self.locate_selected_in_nav)
            act_nav.setEnabled(len({item_folder_key(it) for it in items}) == 1)
            if not act_nav.isEnabled():
                act_nav.setToolTip("所选记录来自多个文件夹，无法定位到单个大纲节点")
            menu.addSeparator()
            menu.addAction(self.act_open_archiver)
            menu.addSeparator()
        if self.model.group_folders:
            menu.addAction("全部折叠", self.collapse_all_folders)
            menu.addAction("全部展开", self.expand_all_folders)
            menu.addSeparator()
        menu.addAction(self.act_add)
        return menu

    def _set_folders_from_menu(self, keys, expanded: bool):
        if self.model.set_folders_expanded(keys, expanded):
            self._apply_folder_spans()
            self.select_folders(keys)
            self._update_counts()

    def _select_same(self, key: str, value: str):
        items = [it for it in self.model.rows if it.get(key) == value]
        self.select_items_list(items)
        self._set_status("已选中 %s = %s 的 %d 个" % (FIELD_LABELS[key], value or "空", len(items)))

    def _header_menu(self, pos):
        menu = QMenu(self)
        menu.addAction(self.act_fit)
        menu.addAction(self.act_reset_cols)
        menu.addSeparator()
        col = self.header.logicalIndexAt(pos)
        act = menu.addAction("按此列排序 / 取消")
        act.triggered.connect(lambda: self.on_header_clicked(col))
        menu.exec(self.header.mapToGlobal(pos))

    # -----------------------------------------------------------------
    #  拖放
    # -----------------------------------------------------------------
    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        urls = event.mimeData().urls()
        if not urls:
            return
        path = urls[0].toLocalFile()
        if os.path.isdir(path):
            self.open_directory(path)
        elif path.lower().endswith(".pak"):
            self.open_directory(os.path.dirname(path), pick_pak=path)
        elif path.lower().endswith(".xml"):
            self.open_xml_file(path)
        event.acceptProposedAction()

    # -----------------------------------------------------------------
    #  关闭
    # -----------------------------------------------------------------
    def _confirm_discard(self) -> bool:
        if not (self.doc and self.doc.dirty):
            return True
        res = QMessageBox.question(
            self, "有未保存的修改",
            "当前注册表（%s）有修改尚未保存。\n\n是否先保存？" % self.doc.label,
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Save)
        if res == QMessageBox.StandardButton.Save:
            self.save_current()
            return not (self.doc and self.doc.dirty)
        return res == QMessageBox.StandardButton.Discard

    def closeEvent(self, event):
        # 多标签下逐个检查未保存的注册表，不能只检查当前标签。
        for s in list(self._sessions):
            if not s.doc.dirty:
                continue
            if s is not self._active_session:
                self._activate_session(s)
            if not self._confirm_discard():
                event.ignore()
                return
        # 先关掉所有内置 ZIP 窗口；否则主窗口关闭后它们仍存活，
        # 应用不会退出，任务管理器里就像“卡住”一样。
        for win in list(self._pak_windows):
            try:
                if not win.isVisible():
                    continue
                if not win.close():
                    event.ignore()
                    return
            except RuntimeError:
                pass
        self._pak_windows.clear()
        if self._load_worker and self._load_worker.isRunning():
            self._load_worker.cancel()
        self._save_state()
        super().closeEvent(event)


# =====================================================================
#  配色
# =====================================================================
def apply_palette(app: QApplication, t: dict[str, str]):
    pal = QPalette()
    pal.setColor(QPalette.ColorRole.Window, QColor(t["bg"]))
    pal.setColor(QPalette.ColorRole.WindowText, QColor(t["text"]))
    pal.setColor(QPalette.ColorRole.Base, QColor(t["surface"]))
    pal.setColor(QPalette.ColorRole.AlternateBase, QColor(t["zebra"]))
    pal.setColor(QPalette.ColorRole.Text, QColor(t["text"]))
    pal.setColor(QPalette.ColorRole.Button, QColor(t["surface2"]))
    pal.setColor(QPalette.ColorRole.ButtonText, QColor(t["text"]))
    pal.setColor(QPalette.ColorRole.BrightText, QColor("#ffffff"))
    pal.setColor(QPalette.ColorRole.Highlight, QColor(t["accent"]))
    pal.setColor(QPalette.ColorRole.HighlightedText, QColor(t["accent_text"]))
    pal.setColor(QPalette.ColorRole.ToolTipBase, QColor(t["toast"]))
    pal.setColor(QPalette.ColorRole.ToolTipText, QColor(t["text"]))
    pal.setColor(QPalette.ColorRole.PlaceholderText, QColor(t["muted"]))
    pal.setColor(QPalette.ColorRole.Link, QColor(t["accent"]))
    pal.setColor(QPalette.ColorRole.Mid, QColor(t["border"]))
    pal.setColor(QPalette.ColorRole.Dark, QColor(t["border"]))
    pal.setColor(QPalette.ColorRole.Light, QColor(t["surface3"]))
    app.setPalette(pal)


# =====================================================================
#  自检 / 截图
# =====================================================================
def selftest(folder: str, out_path: Optional[str]) -> int:
    t0 = time.time()
    try:
        folder, base_mode = normalize_open_folder(folder)
        base_folder = None if base_mode else detect_base_data_folder(folder)
        idx = PakIndex(folder, base_folder, base_mode)
        idx.load()
        cands = idx.modobjects
        doc = None
        if cands:
            pak, member, _size = cands[0]
            text, enc = decode_xml_bytes_ex(idx.read_member(pak, member))
            doc = Document(text, os.path.basename(pak) + " :: " + member, pak, member, encoding=enc)
            doc.recheck(idx)
        report = {
            "folder": folder,
            "base_folder": idx.base_folder,
            "base_mode": bool(idx.base_mode),
            "registries": [{"role": r.role, "pak": os.path.basename(r.pak_path),
                            "member": r.member, "size": r.size}
                           for r in idx.registries],
            "paks": [{"name": p.name, "role": getattr(p, "role", "mod"),
                      "size": p.size, "entries": p.entries, "ok": p.readable}
                     for p in idx.paks],
            "indexed_entries": idx.total_entries,
            "names": len(idx.names),
            "dirs": len(idx.dirs),
            "modobjects": [{"pak": os.path.basename(p), "member": m, "size": s} for p, m, s in cands],
            "doc": None,
            "seconds": round(time.time() - t0, 2),
        }
        if doc:
            counts = Counter(it.state for it in doc.items)
            report["doc"] = {
                "label": doc.label,
                "items": len(doc.items),
                "comments": sum(1 for n in doc.root.iter() if n.tag is ET.Comment),
                "dash_cleaned": doc.dash_count,
                "states": dict(counts),
                "types": dict(Counter(it.type for it in doc.items)),
                "game_types": dict(Counter(it.game_type for it in doc.items)),
                "dupe_names": sum(1 for k, v in doc.dupe_names.items() if v > 1),
                "xml_bytes": len(doc.to_bytes()),
                "issues": [{"level": i.level, "title": i.title} for i in collect_issues(doc)],
            }
        text = json.dumps(report, ensure_ascii=False, indent=2)
        if out_path:
            with open(out_path, "w", encoding="utf-8") as f:
                f.write(text)
        print(text)
        return 0
    except Exception as exc:  # noqa: BLE001
        detail = "SELFTEST FAILED: %s\n%s" % (exc, traceback.format_exc())
        print(detail)
        if out_path:
            try:
                with open(out_path + ".err", "w", encoding="utf-8") as f:
                    f.write(detail)
            except OSError:
                pass
        return 1


def main(argv=None) -> int:
    argv = list(sys.argv if argv is None else argv)
    parser = argparse.ArgumentParser(description=APP_NAME)
    parser.add_argument("path", nargs="?", help="要打开的 Data 目录或 XML 文件")
    parser.add_argument("--dir", dest="dir", help="启动时打开的 Data 目录")
    parser.add_argument("--selftest", metavar="DIR", help="命令行自检，不启动界面")
    parser.add_argument("--out", help="自检结果写入的文件")
    parser.add_argument("--shot", help="离屏渲染截图并退出")
    parser.add_argument("--theme", choices=["dark", "light"], help="截图主题")
    parser.add_argument("--select", choices=["all", "odd", "even", "first", "none"], default="none",
                        help="截图时的选择方式")
    parser.add_argument("--query", help="截图时的搜索词")
    parser.add_argument("--width", type=int, default=1620)
    parser.add_argument("--height", type=int, default=980)
    parser.add_argument("--offscreen", action="store_true", help="用 offscreen 平台渲染（无字体，仅供布局检查）")
    args, _unknown = parser.parse_known_args(argv[1:])

    if args.selftest:
        return selftest(args.selftest, args.out)

    if args.offscreen:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"

    app = QApplication(sys.argv[:1])
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)
    app.setOrganizationName("ModObjects")
    app.setStyle("Fusion")
    settings = Settings()
    initial = args.dir or (args.path if args.path and os.path.isdir(args.path) else None)
    if args.theme:
        settings.set("theme", args.theme)
    win = MainWindow(settings, initial_dir=initial)
    if args.shot:
        win.resize(args.width, args.height)

        def after_load():
            if (getattr(win, "_run_queue", None)
                    or getattr(win, "_run_queue_active", False)
                    or getattr(win, "_run_queue_total", 0)):
                QTimer.singleShot(300, after_load)
                return
            if args.query:
                win.search.setText(args.query)
            if args.select == "all":
                win.select_all()
            elif args.select == "odd":
                win.select_parity(True)
            elif args.select == "even":
                win.select_parity(False)
            elif args.select == "first" and win.model.rowCount():
                win._select_rows([0], scroll=True)

            def grab():
                win.grab().save(args.shot, "PNG")
                app.quit()

            QTimer.singleShot(600, grab)

        win.loaded.connect(lambda: QTimer.singleShot(350, after_load))
        QTimer.singleShot(15000, lambda: (win.grab().save(args.shot, "PNG"), app.quit()))
    win.show()
    if args.path and args.path.lower().endswith(".xml"):
        QTimer.singleShot(150, lambda: win.open_xml_file(args.path))
    if args.shot and not initial and not (args.path and args.path.lower().endswith(".xml")):
        QTimer.singleShot(900, lambda: (win.grab().save(args.shot, "PNG"), app.quit()))
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())

