#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
随船海洋大气腐蚀多方法实时监测系统 (SeaCorr)

Shipborne Environmental & Atmospheric Corrosion Monitor

本程序用于随船海洋大气腐蚀在线监测，支持电阻探针（CST4816）、
电化学/老化监测（CST1808）及电流法传感器的数据采集与曲线显示。

运行方式：
  python main.py           连接串口进行实际采集
  python main.py --demo    无硬件演示（内置模拟数据）
"""

import os
import sys
import site
import time
import threading
import struct
import serial
import serial.tools.list_ports
import csv
import json
import argparse
import traceback
from collections import deque
from datetime import datetime
import numpy as np
import math

try:
    import ctypes
    from ctypes import wintypes
except ImportError:
    ctypes = None
    wintypes = None

# 基本配置
APP_NAME = "随船海洋大气腐蚀多方法实时监测系统"
APP_NAME_EN = "Shipborne Marine Atmospheric Corrosion Monitoring System"
APP_SUBTITLE = "(SeaCorr)"
MAX_TRAIL_POINTS = 5000
MAX_CHART_RECORDS = 2000
DEMO_MODE = "--demo" in sys.argv


def get_app_dir():
    """程序所在目录：打包后为 exe 目录，源码运行为 main.py 所在目录。"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def get_config_path():
    """配置文件固定写在程序目录，避免随“当前工作目录”变化而读写到别处。"""
    return os.path.join(get_app_dir(), "config.json")


def get_data_dir():
    """获取数据日志目录（运行时生成的 CSV 文件）"""
    return os.path.join(get_app_dir(), "data", "logs")


def get_map_dir():
    """获取地图资源目录（Natural Earth 离线矢量底图）
    查找顺序：exe 同级 resources/maps/ → 打包内置 _MEIPASS/resources/maps → 源码目录 resources/maps
    """
    candidates = []
    if getattr(sys, "frozen", False):
        candidates.append(os.path.join(os.path.dirname(os.path.abspath(sys.executable)), "resources", "maps"))
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(os.path.join(meipass, "resources", "maps"))
    candidates.append(os.path.join(get_app_dir(), "resources", "maps"))

    def _has_basemap(d):
        if not d or not os.path.isdir(d):
            return False
        for stem in (
            "ne_10m_coastline", "ne_10m_land",
            "ne_50m_coastline", "ne_50m_land",
        ):
            if os.path.isfile(os.path.join(d, stem + ".shp")):
                return True
        return False

    for d in candidates:
        if _has_basemap(d):
            return d
    return candidates[0] if candidates else os.path.join(get_app_dir(), "resources", "maps")


def local_basemap_available():
    """是否存在可用的本地海岸线或陆地 Shapefile。"""
    d = get_map_dir()
    return (
        os.path.isfile(os.path.join(d, "ne_10m_coastline.shp"))
        or os.path.isfile(os.path.join(d, "ne_10m_land.shp"))
        or os.path.isfile(os.path.join(d, "ne_50m_coastline.shp"))
        or os.path.isfile(os.path.join(d, "ne_50m_land.shp"))
    )

# 主题色（蓝色系）
THEME = {
    "bg": "#E8F0FA",
    "bg_end": "#D6E4F5",
    "surface": "#FFFFFF",
    "surface_alt": "#F0F5FC",
    "primary": "#1D4ED8",
    "primary_dark": "#1E3A8A",
    "primary_mid": "#2563EB",
    "primary_light": "#60A5FA",
    "accent": "#3B82F6",
    "text": "#0F172A",
    "text_muted": "#64748B",
    "border": "#BFDBFE",
    "success": "#2563EB",
    "danger": "#DC2626",
    "warning": "#D97706",
    "header_from": "#1E3A8A",
    "header_to": "#2563EB",
    "header_edge": "#1E40AF",
    "on_primary": "#DBEAFE",
}

# 界面图标与字号（默认 14 像素，可在系统设置中切换）
ICON_SM = 16
ICON_MD = 20
ICON_LG = 24
ICON_XL = 48
ICON_TB = 16
DEFAULT_UI_FONT_PX = 12
ALLOWED_UI_FONT_PX = (10, 12, 14, 16, 18)
FORM_CTRL_HEIGHT = 30  # 表单控件统一高度
CARD_RADIUS = 3  # 卡片圆角
# 提示框样式挂到应用程序对象，避免首次弹出时边距异常
APP_TOOLTIP_STYLE = """
QToolTip {
    background-color: #DBEAFE;
    color: #1E3A8A;
    border: none;
    border-radius: 3px;
    padding: 2px 6px;
    margin: 0px;
    font-size: 12px;
    font-weight: 400;
    font-family: "Segoe UI", "Microsoft YaHei", sans-serif;
}
"""

def compute_font_metrics(base_px):
    """按界面基础字号推算各级文字大小（像素）。"""
    base = int(base_px)
    return {
        "body": base,
        "title": base + 2,
        "brand": max(26, base + 12),
        "sub": max(12, base - 1),
        "small": max(11, base - 2),
        "chip": base + 1,
        "tab": base + 1,
    }


# 材料参数（电流法）
MATERIALS = {
    "铁 (Fe)": {"M": 55.845, "n": 2, "rho": 7.874},
    "铜 (Cu)": {"M": 63.546, "n": 2, "rho": 8.96},
    "铝 (Al)": {"M": 26.982, "n": 3, "rho": 2.70},
    "锌 (Zn)": {"M": 65.38, "n": 2, "rho": 7.14},
    "镍 (Ni)": {"M": 58.693, "n": 2, "rho": 8.908},
    "钛 (Ti)": {"M": 47.867, "n": 4, "rho": 4.506},
    "镁 (Mg)": {"M": 24.305, "n": 2, "rho": 1.738},
    "碳钢 (C.S)": {"M": 55.845, "n": 2, "rho": 7.85},
    "不锈钢 304": {"M": 55.845, "n": 2, "rho": 7.93},
    "铅 (Pb)": {"M": 207.2, "n": 2, "rho": 11.34},
    "锡 (Sn)": {"M": 118.71, "n": 2, "rho": 7.31},
    "银 (Ag)": {"M": 107.868, "n": 1, "rho": 10.49},
    "自定义合金": {"M": None, "n": None, "rho": None, "custom": True},
}
DEFAULT_MATERIAL = "铁 (Fe)"

ELEMENTS = {
    "Fe": {"M": 55.845, "n": 2, "rho": 7.874},
    "Cu": {"M": 63.546, "n": 2, "rho": 8.96},
    "Al": {"M": 26.982, "n": 3, "rho": 2.70},
    "Zn": {"M": 65.38, "n": 2, "rho": 7.14},
    "Ni": {"M": 58.693, "n": 2, "rho": 8.908},
    "Ti": {"M": 47.867, "n": 4, "rho": 4.506},
    "Mg": {"M": 24.305, "n": 2, "rho": 1.738},
    "Pb": {"M": 207.2, "n": 2, "rho": 11.34},
    "Sn": {"M": 118.71, "n": 2, "rho": 7.31},
    "Ag": {"M": 107.868, "n": 1, "rho": 10.49},
    "Cr": {"M": 51.996, "n": 3, "rho": 7.19},
    "Mn": {"M": 54.938, "n": 2, "rho": 7.21},
    "Si": {"M": 28.085, "n": 4, "rho": 2.33},
    "Mo": {"M": 95.95, "n": 6, "rho": 10.28},
    "V": {"M": 50.942, "n": 5, "rho": 6.0},
    "W": {"M": 183.84, "n": 6, "rho": 19.25},
    "Co": {"M": 58.933, "n": 2, "rho": 8.9},
    "C": {"M": 12.011, "n": 4, "rho": 2.26},
}

FARADAY = 96485.33212
AREA = 1.0

def parse_hex_addr(text, default=0x02):
    """将设备地址字符串解析为整数，兼容十进制与十六进制写法。"""
    s = (text or "").strip()
    if not s:
        return default
    try:
        if s.lower().startswith("0x"):
            addr = int(s, 16)
        else:
            addr = int(s, 16)
        if 0 <= addr <= 255:
            return addr
    except ValueError:
        pass
    return default

def calculate_corrosion_rate(current, M, n, rho, area=AREA):
    if abs(current) < 1e-15 or M is None or n is None or rho is None:
        return 0.0
    rate_cm_s = (M * current) / (n * FARADAY * area * rho)
    rate_mm_year = rate_cm_s * 31536000 * 10
    return rate_mm_year

def calculate_alloy_params(components):
    if not components:
        return None, None, None
    total_mass = sum(w for _, w in components)
    if total_mass <= 0:
        return None, None, None
    M_avg = n_avg = rho_avg = 0.0
    for sym, w in components:
        if sym in ELEMENTS:
            elem = ELEMENTS[sym]
            M_avg += elem["M"] * w / total_mass
            n_avg += elem["n"] * w / total_mass
            rho_avg += elem["rho"] * w / total_mass
    return M_avg, n_avg, rho_avg


ENABLE_COORD_CONVERT = True
x_pi = 3.14159265358979324 * 3000.0 / 180.0
pi = 3.1415926535897932384626
a = 6378245.0
ee = 0.00669342162296594323

def _transform_lat(lat, lon):
    ret = -100.0 + 2.0 * lon + 3.0 * lat + 0.2 * lat * lat + 0.1 * lon * lat + 0.2 * math.sqrt(abs(lon))
    ret += (20.0 * math.sin(6.0 * lon * pi) + 20.0 * math.sin(2.0 * lon * pi)) * 2.0 / 3.0
    ret += (20.0 * math.sin(lat * pi) + 40.0 * math.sin(lat / 3.0 * pi)) * 2.0 / 3.0
    ret += (160.0 * math.sin(lat / 12.0 * pi) + 320.0 * math.sin(lat * pi / 30.0)) * 2.0 / 3.0
    return ret

def _transform_lon(lat, lon):
    ret = 300.0 + lon + 2.0 * lat + 0.1 * lon * lon + 0.1 * lon * lat + 0.1 * math.sqrt(abs(lon))
    ret += (20.0 * math.sin(6.0 * lon * pi) + 20.0 * math.sin(2.0 * lon * pi)) * 2.0 / 3.0
    ret += (20.0 * math.sin(lon * pi) + 40.0 * math.sin(lon / 3.0 * pi)) * 2.0 / 3.0
    ret += (150.0 * math.sin(lon / 12.0 * pi) + 300.0 * math.sin(lon / 30.0 * pi)) * 2.0 / 3.0
    return ret

def wgs84_to_gcj02(lat, lon):
    if abs(lat) < 0.000001 or abs(lon) < 0.000001:
        return lat, lon
    d_lat = _transform_lat(lat - 35.0, lon - 105.0)
    d_lon = _transform_lon(lat - 35.0, lon - 105.0)
    rad_lat = lat / 180.0 * pi
    magic = math.sin(rad_lat)
    magic = 1 - ee * magic * magic
    sqrt_magic = math.sqrt(magic)
    d_lat = (d_lat * 180.0) / ((a * (1 - ee)) / (magic * sqrt_magic) * pi)
    d_lon = (d_lon * 180.0) / (a / sqrt_magic * math.cos(rad_lat) * pi)
    gcj_lat = lat + d_lat
    gcj_lon = lon + d_lon
    return gcj_lat, gcj_lon

def to_map_coords(lat, lon):
    """存档为 WGS84；轨迹图显示坐标。
    有本地 Natural Earth 底图时保持 WGS84，与岸线对齐；否则可选 GCJ-02。"""
    if local_basemap_available():
        return lat, lon
    if ENABLE_COORD_CONVERT:
        return wgs84_to_gcj02(lat, lon)
    return lat, lon


def _shapefile_stem_candidates():
    """优先 10m，其次 50m。"""
    return (
        ("ne_10m_land", "ne_10m_coastline"),
        ("ne_50m_land", "ne_50m_coastline"),
    )


def map_pack_shapefile_stems():
    """打包/部署需包含的 Shapefile 主文件名（不含扩展名）。"""
    stems = []
    for land_stem, coast_stem in _shapefile_stem_candidates():
        # 仅返回“将实际优先使用”的一组 land/coast；打包脚本会按文件是否存在拷贝
        stems.extend([land_stem, coast_stem])
        break
    # 水深：仅 10m 物理包中的分层（与已下载数据一致）
    stems.extend(stem for stem, _color in _NE_BATHY_LAYERS)
    return stems


def _simplify_ring(points, stride):
    """抽稀环/线点列，并尽量闭合多边形。"""
    if not points:
        return []
    stride = max(1, int(stride))
    if stride == 1 or len(points) <= 4:
        ring = list(points)
    else:
        ring = list(points[::stride])
        # 保证末点接近首点（多边形）
        if len(points) >= 2 and ring and ring[-1] != points[-1]:
            ring.append(points[-1])
    return ring


def _load_polygon_patches_from_shp(shp_stem_path, point_stride):
    """读取一个 polygon shapefile，返回 matplotlib Polygon 列表。"""
    import shapefile
    from matplotlib.patches import Polygon as MplPolygon

    if not os.path.isfile(shp_stem_path + ".shp"):
        return []
    reader = shapefile.Reader(shp_stem_path)
    patches = []
    for shape in reader.shapes():
        pts = shape.points
        if not pts:
            continue
        part_idx = list(shape.parts) + [len(pts)]
        for i in range(len(part_idx) - 1):
            ring = _simplify_ring(pts[part_idx[i]:part_idx[i + 1]], point_stride)
            if len(ring) < 3:
                continue
            xy = [(p[0], p[1]) for p in ring]
            if xy[0] != xy[-1]:
                xy.append(xy[0])
            patches.append(MplPolygon(xy, closed=True))
    return patches


def load_ne_basemap_artists(ax, map_dir=None, point_stride=3, bathy_stride=None):
    """从 map/ 读取 Natural Earth 水深 + 陆地 + 海岸线，添加到 axes。
    返回 (ok, message)。失败时不改图。"""
    try:
        import shapefile
        from matplotlib.collections import PatchCollection, LineCollection
    except ImportError as e:
        return False, tr("log.map_missing_pyshp", err=e)

    map_dir = map_dir or get_map_dir()
    if bathy_stride is None:
        bathy_stride = MAP_BATHY_POINT_STRIDE
    land_path = coast_path = None
    for land_stem, coast_stem in _shapefile_stem_candidates():
        lp = os.path.join(map_dir, land_stem)
        cp = os.path.join(map_dir, coast_stem)
        if os.path.isfile(lp + ".shp") or os.path.isfile(cp + ".shp"):
            land_path = lp if os.path.isfile(lp + ".shp") else None
            coast_path = cp if os.path.isfile(cp + ".shp") else None
            break
    if not land_path and not coast_path:
        return False, tr("log.map_basemap_missing", dir=map_dir)

    try:
        ax.set_facecolor("#DEEBF7")  # 最浅海水底色
        used = []
        bathy_loaded = 0

        # 1) 水深：由深到浅（zorder 递增但均低于陆地）
        for idx, (stem, color) in enumerate(_NE_BATHY_LAYERS):
            stem_path = os.path.join(map_dir, stem)
            if not os.path.isfile(stem_path + ".shp"):
                continue
            patches = _load_polygon_patches_from_shp(stem_path, bathy_stride)
            if not patches:
                continue
            pc = PatchCollection(
                patches, facecolor=color, edgecolor="none",
                linewidths=0, zorder=0.1 + idx * 0.01, antialiased=True,
                alpha=0.95,
            )
            ax.add_collection(pc)
            bathy_loaded += 1
            used.append(stem + ".shp")

        # 2) 陆地（盖住水深）
        if land_path:
            patches = _load_polygon_patches_from_shp(land_path, point_stride)
            if patches:
                pc = PatchCollection(
                    patches, facecolor="#E2E8F0", edgecolor="none",
                    linewidths=0, zorder=0.5, antialiased=True,
                )
                ax.add_collection(pc)
                used.append(os.path.basename(land_path) + ".shp")

        # 3) 海岸线
        if coast_path:
            reader = shapefile.Reader(coast_path)
            segments = []
            coast_stride = max(1, point_stride - 1)
            for shape in reader.shapes():
                pts = shape.points
                if not pts:
                    continue
                part_idx = list(shape.parts) + [len(pts)]
                for i in range(len(part_idx) - 1):
                    ring = _simplify_ring(pts[part_idx[i]:part_idx[i + 1]], coast_stride)
                    if len(ring) < 2:
                        continue
                    segments.append([(p[0], p[1]) for p in ring])
            if segments:
                lc = LineCollection(
                    segments, colors="#64748B", linewidths=0.6,
                    zorder=0.6, antialiased=True,
                )
                ax.add_collection(lc)
                used.append(os.path.basename(coast_path) + ".shp")

        msg = tr("log.map_basemap_loaded")
        if bathy_loaded:
            msg += tr("log.map_basemap_bathy", n=bathy_loaded)
        msg += tr("log.map_basemap_detail", files=", ".join(used[:4]))
        if len(used) > 4:
            msg += tr("log.map_basemap_more", n=len(used))
        return True, msg
    except Exception as e:
        return False, tr("log.map_basemap_fail", err=e)


# 界面插件路径
def set_qt_plugin_path():
    try:
        for dir in site.getsitepackages():
            candidates = [
                os.path.join(dir, 'PyQt5', 'Qt5', 'plugins'),
                os.path.join(dir, 'PyQt5', 'plugins'),
                os.path.join(dir, 'PyQt5', 'Qt', 'plugins'),
            ]
            for p in candidates:
                if os.path.isdir(p):
                    os.environ['QT_QPA_PLATFORM_PLUGIN_PATH'] = p
                    print(f"[debug] QT_QPA_PLATFORM_PLUGIN_PATH = {p}")
                    return True
        import PyQt5
        base = os.path.dirname(PyQt5.__file__)
        candidates = [
            os.path.join(base, 'Qt5', 'plugins'),
            os.path.join(base, 'plugins'),
        ]
        for p in candidates:
            if os.path.isdir(p):
                os.environ['QT_QPA_PLATFORM_PLUGIN_PATH'] = p
                print(f"[debug] QT_QPA_PLATFORM_PLUGIN_PATH = {p}")
                return True
    except Exception:
        pass
    return False
set_qt_plugin_path()

# 界面库
import i18n as _i18n
from i18n import tr
_i18n.load_resources()
from PyQt5.QtWidgets import *
from PyQt5.QtCore import *
from PyQt5.QtGui import QFont, QIntValidator, QDoubleValidator, QRegExpValidator, QColor, QPalette, QPainter, QLinearGradient, QBrush, QIcon

def make_hex_addr_validator(parent=None):
    """设备地址输入框校验：允许 1～2 位十六进制字符。"""
    return QRegExpValidator(QRegExp(r"[0-9A-Fa-f]{1,2}"), parent)

import qtawesome as qta

def app_icon(name, color=None, scale_factor=1.0):
    """按名称加载界面图标。"""
    color = color or THEME["primary"]
    return qta.icon(name, color=color, scale_factor=scale_factor)

def app_pixmap(name, size=ICON_MD, color=None):
    """生成指定边长的图标位图。"""
    return app_icon(name, color=color).pixmap(size, size)


def build_app_window_icon():
    """生成程序窗口与任务栏使用的云朵图标，并缓存为 ico 文件。"""
    icon = QIcon()
    color = "#60A5FA"
    sizes = (16, 20, 24, 32, 40, 48, 64, 128, 256)
    largest = None
    for sz in sizes:
        pix = app_pixmap("mdi.weather-partly-cloudy", sz, color=color)
        icon.addPixmap(pix)
        largest = pix
    try:
        base = os.path.dirname(os.path.abspath(__file__))
        ico_path = os.path.join(base, "_app_icon.ico")
        if largest is not None:
            # 写入 ico 文件供系统任务栏使用
            largest.save(ico_path, "ICO")
            if os.path.isfile(ico_path):
                icon.addFile(ico_path)
    except Exception:
        pass
    return icon


def ensure_windows_app_id(app_id="nimte.corrosion.monitor"):
    """在 Windows 下登记应用标识，使任务栏显示本程序图标。"""
    if sys.platform != "win32" or ctypes is None:
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
    except Exception:
        pass


def hex_to_colorref(hex_color):
    """将井号颜色串转为 Windows 颜色整型。"""
    h = str(hex_color).lstrip("#")
    if len(h) != 6:
        return 0
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return int(r | (g << 8) | (b << 16))


def apply_windows_titlebar_theme(widget, caption_hex=None, text_hex="#FFFFFF", border_hex=None):
    """尽量把系统标题栏颜色调成与界面顶栏一致（视系统版本而定）。"""
    if sys.platform != "win32" or ctypes is None or widget is None:
        return False
    try:
        hwnd = int(widget.winId())
    except Exception:
        return False
    if not hwnd:
        return False

    caption = hex_to_colorref(caption_hex or THEME.get("header_from", "#1E3A8A"))
    text = hex_to_colorref(text_hex)
    border = hex_to_colorref(border_hex or THEME.get("header_edge", "#1E40AF"))
    dwm = ctypes.windll.dwmapi
    ok = False

    # 较新系统：边框色、标题栏背景色、标题文字色
    for attr, value in ((35, caption), (36, text), (34, border)):
        try:
            color = ctypes.c_int(value)
            if dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(color), ctypes.sizeof(color)) == 0:
                ok = True
        except Exception:
            pass

    # 旧系统：尝试启用深色标题栏
    for attr in (20, 19):
        try:
            enabled = ctypes.c_int(1)
            if dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(enabled), ctypes.sizeof(enabled)) == 0:
                ok = True
                break
        except Exception:
            pass
    return ok

_COMBO_ARROW_PATH = None
_TAB_CLOSE_PATH = None

def combo_arrow_url():
    """生成下拉框箭头图标文件路径，供样式表引用。"""
    global _COMBO_ARROW_PATH
    if _COMBO_ARROW_PATH and os.path.isfile(_COMBO_ARROW_PATH):
        return _COMBO_ARROW_PATH.replace("\\", "/")
    try:
        base = os.path.dirname(os.path.abspath(__file__))
        path = os.path.join(base, "_ui_combo_arrow.png")
        pix = app_pixmap("mdi.chevron-down", 14, color="#64748B")
        pix.save(path, "PNG")
        _COMBO_ARROW_PATH = path
        return path.replace("\\", "/")
    except Exception:
        return ""

def tab_close_url():
    """生成标签页关闭按钮图标文件路径。"""
    global _TAB_CLOSE_PATH
    if _TAB_CLOSE_PATH and os.path.isfile(_TAB_CLOSE_PATH):
        return _TAB_CLOSE_PATH.replace("\\", "/")
    try:
        base = os.path.dirname(os.path.abspath(__file__))
        path = os.path.join(base, "_ui_tab_close.png")
        pix = app_pixmap("mdi.close", 12, color="#94A3B8")
        pix.save(path, "PNG")
        _TAB_CLOSE_PATH = path
        return path.replace("\\", "/")
    except Exception:
        return ""

import matplotlib
matplotlib.use('Qt5Agg')
from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.backends.backend_qt5agg import NavigationToolbar2QT as NavigationToolbar
from matplotlib.figure import Figure
import matplotlib.pyplot as plt

plt.rcParams['font.sans-serif'] = ['Microsoft YaHei', 'SimHei', 'DejaVu Sans', 'Arial Unicode MS']
plt.rcParams['axes.unicode_minus'] = False
# 曲线图文字约 12 像素；绘图库字号为磅，需按分辨率换算
# 分辨率与点数按工控机性能折中，减轻卡顿
CHART_FIG_DPI = 80
# Base chart font pixel size: ui_font_px - 2 (resolved at runtime)
CHART_FONT_PX = DEFAULT_UI_FONT_PX - 2
CHART_FONT_SIZE = round(CHART_FONT_PX * 72.0 / CHART_FIG_DPI, 2)
CHART_CARD_TITLE_PX = DEFAULT_UI_FONT_PX - 2
CHART_MAX_PTS = 400          # 折线保留点数上限
MAP_DISPLAY_TRAIL_MAX = 360  # 地图上绘制的轨迹点上限
MAP_FIT_PAD_RATIO = 0.15     # 轨迹自动框选四周留白比例
MAP_FIT_MIN_SPAN_DEG = 0.02  # 轨迹过短时的最小经纬跨度（度）
MAP_BASEMAP_POINT_STRIDE = 3 # Natural Earth 陆地/岸线点抽稀步长
MAP_BATHY_POINT_STRIDE = 4   # 水深多边形抽稀（点数多，略加大以保工控机流畅）
MAP_ZOOM_FACTOR = 0.8        # 地图按钮/滚轮缩放倍率（<1 为放大）
# Natural Earth 水深分层：由深到浅绘制（单位 m，图层名为等深区）
_NE_BATHY_LAYERS = (
    ("ne_10m_bathymetry_A_10000", "#023858"),  # ~10000 m
    ("ne_10m_bathymetry_B_9000", "#045a8d"),
    ("ne_10m_bathymetry_C_8000", "#0570b0"),
    ("ne_10m_bathymetry_D_7000", "#3690c0"),
    ("ne_10m_bathymetry_E_6000", "#4eb3d3"),
    ("ne_10m_bathymetry_F_5000", "#7bccc4"),
    ("ne_10m_bathymetry_G_4000", "#a8ddb5"),
    ("ne_10m_bathymetry_H_3000", "#ccebc5"),
    ("ne_10m_bathymetry_I_2000", "#9ecae1"),
    ("ne_10m_bathymetry_J_1000", "#6baed6"),
    ("ne_10m_bathymetry_K_200", "#4292c6"),   # ~200 m
    ("ne_10m_bathymetry_L_0", "#deebf7"),     # ~0 m / 陆架浅水
)
CHART_UI_INTERVAL_MS = 250   # 折线刷新合并间隔（毫秒）
MAP_UI_INTERVAL_MS = 600     # 地图刷新合并间隔（毫秒）
ENV_CHART_INTERVAL_S = 3.0   # env chart refresh interval (s)
RESIZE_DEBOUNCE_MS = 140     # 窗口缩放防抖间隔（毫秒）
DEMO_LOOP_SLEEP_S = 1.20     # 演示采集周期间隔（秒）
LIVE_LOOP_SLEEP_S = 0.12     # 实采周期尾部间隔（秒）
BACKGROUND_SAMPLE_EVERY = 3  # 非当前选中设备每隔 N 个周期采样一次
SERIAL_BYTE_TIMEOUT_S = 0.08 # 串口单次 read 超时
SERIAL_IO_DEADLINE_S = 0.45  # 一帧应答总等待上限
SERIAL_TURNAROUND_S = 0.002  # RS485 收发切换极短间隔
CHART_AREA_MIN_HEIGHT = 640  # 右侧图表区内容最小高度
CHART_AUTOSCALE_EVERY = 24   # 折线自动缩放间隔（点数）
LEFT_PANEL_COLLAPSED_W = 36  # 左侧收起后仅保留箭头条宽度
LEFT_PANEL_DEFAULT_W = 400   # 左侧展开默认宽度
# 折线颜色表
CHART_LINE_COLORS = (
    "#60A5FA", "#34D399", "#FBBF24", "#F472B6",
    "#A78BFA", "#2DD4BF", "#FB923C", "#94A3B8",
    "#38BDF8", "#4ADE80",
)
for _k, _v in (
    ('font.size', CHART_FONT_SIZE),
    ('axes.titlesize', CHART_FONT_SIZE),
    ('axes.labelsize', CHART_FONT_SIZE),
    ('xtick.labelsize', CHART_FONT_SIZE),
    ('ytick.labelsize', CHART_FONT_SIZE),
    ('legend.fontsize', CHART_FONT_SIZE),
):
    plt.rcParams[_k] = _v


def _chart_font_pt(ui_px=None):
    """Return chart font size in points: ui_font_px - 2, clamped to 7pt minimum."""
    px = int(ui_px if ui_px is not None else DEFAULT_UI_FONT_PX) - 2
    px = max(7, px)
    return round(px * 72.0 / CHART_FIG_DPI, 2)


def apply_axes_chart_font(ax, size=CHART_FONT_SIZE):
    """统一坐标轴标题、刻度与图例字号。"""
    if ax is None:
        return
    ax.title.set_fontsize(size)
    ax.title.set_color("#475569")
    ax.xaxis.label.set_fontsize(size)
    ax.yaxis.label.set_fontsize(size)
    ax.xaxis.label.set_color("#64748B")
    ax.yaxis.label.set_color("#64748B")
    ax.tick_params(axis='both', labelsize=size, colors="#64748B")
    for spine in ax.spines.values():
        spine.set_color("#94A3B8")
    legend = ax.get_legend()
    if legend is not None:
        for txt in legend.get_texts():
            txt.set_fontsize(size)
        legend.get_title().set_fontsize(size)


def chart_line_color(index):
    return CHART_LINE_COLORS[index % len(CHART_LINE_COLORS)]

# 绘图工具栏按钮与图标名称对应关系
_TOOLBAR_ICON_MAP = {
    "home": "mdi.home",
    "back": "mdi.arrow-left",
    "forward": "mdi.arrow-right",
    "move": "mdi.cursor-move",
    "zoom_to_rect": "mdi.magnify-plus-outline",
    "subplots": "mdi.view-grid-outline",
    "qt4_editor_options": "mdi.tune-variant",
    "filesave": "mdi.content-save-outline",
    "savefig": "mdi.content-save-outline",
}
_TOOLBAR_ICON_COLOR = "#3B82F6"
_TOOLBAR_TIP_KEYS = (
    "home", "back", "forward", "pan", "zoom", "subplot",
    "configure", "edit axis", "customize", "save",
    "maximize", "restore", "zoom_in", "zoom_out", "reset_map",
)


def _tool_tip(key):
    return tr(f"toolbar.{key}")


_TOOLBAR_TIP_MAP = {k: None for k in _TOOLBAR_TIP_KEYS}

class IconifyNavToolbar(NavigationToolbar):
    """自定义绘图工具栏图标样式。"""

    def __init__(self, canvas, parent=None):
        super().__init__(canvas, parent)
        self.setObjectName("chartToolbar")
        self.setIconSize(QSize(ICON_TB, ICON_TB))
        self.setMovable(False)
        self.setFloatable(False)
        self.setToolButtonStyle(Qt.ToolButtonIconOnly)
        self.setStyleSheet(f"""
            QToolBar#chartToolbar {{
                background: transparent;
                border: none;
                spacing: 0px;
                padding: 0px;
                margin: 0px;
            }}
            QToolBar#chartToolbar QToolButton {{
                background: transparent;
                border: none;
                border-radius: 3px;
                padding: 0px;
                margin: 0px;
                width: 22px;
                height: 22px;
            }}
            QToolBar#chartToolbar QToolButton:hover {{
                background: #DBEAFE;
            }}
            QToolBar#chartToolbar QToolButton:checked {{
                background: #BFDBFE;
            }}
            QToolBar#chartToolbar::separator {{
                width: 2px;
                background: transparent;
            }}
            QToolBar#chartToolbar QToolButton#qt_toolbar_ext_button {{
                background: #EFF6FF;
                border: 1px solid #93C5FD;
                border-radius: 3px;
                width: 18px;
                height: 22px;
                padding: 0px;
                margin: 0px 1px;
            }}
            QToolBar#chartToolbar QToolButton#qt_toolbar_ext_button:hover {{
                background: #DBEAFE;
            }}
        """)
        self._restyle_icons()
        # 布局完成后再处理扩展按钮
        QTimer.singleShot(0, self._polish_extension_button)

    def _icon(self, name):
        # 动作名可能带或不带扩展名
        key = name.replace(".png", "").replace(".svg", "")
        mdi = _TOOLBAR_ICON_MAP.get(key)
        if mdi:
            return app_icon(mdi, color=_TOOLBAR_ICON_COLOR)
        return super()._icon(name)

    def _restyle_icons(self):
        for action in self.actions():
            if action.isSeparator():
                # 隐藏分隔符，减少工具栏占宽
                action.setVisible(False)
                continue
            tip = (action.toolTip() or "").lower()
            text = (action.text() or "").lower()
            blob = f"{tip} {text}"
            icon_name = None
            tip_text = None
            if "home" in blob or "reset" in blob or "复位" in blob or "原始" in blob:
                icon_name, tip_text = "mdi.home", _tool_tip("home")
            elif "back" in blob or "previous" in blob or "后退" in blob or "前一" in blob:
                icon_name, tip_text = "mdi.arrow-left", _tool_tip("back")
            elif "forward" in blob or "next" in blob or "前进" in blob or "后一" in blob:
                icon_name, tip_text = "mdi.arrow-right", _tool_tip("forward")
            elif "pan" in blob or "平移" in blob or ("move" in blob and "customize" not in blob):
                icon_name, tip_text = "mdi.cursor-move", _tool_tip("pan")
            elif "zoom" in blob or "box zoom" in blob or "缩放" in blob:
                icon_name, tip_text = "mdi.magnify-plus-outline", _tool_tip("zoom")
            elif "subplot" in blob or "margin" in blob or "子图" in blob or "configure subplot" in blob:
                icon_name, tip_text = "mdi.view-grid-outline", _tool_tip("subplot")
            elif "edit axis" in blob or "axes" in blob or "customize" in blob or "编辑" in blob or "参数" in blob:
                icon_name, tip_text = "mdi.tune-variant", _tool_tip("customize")
            elif "save" in blob or "figure" in blob or "保存" in blob:
                icon_name, tip_text = "mdi.content-save-outline", _tool_tip("save")
            if icon_name:
                action.setIcon(app_icon(icon_name, color=_TOOLBAR_ICON_COLOR))
            if tip_text:
                action.setToolTip(tip_text)
                action.setStatusTip(tip_text)
            action.setIconText("")
            btn = self.widgetForAction(action)
            if isinstance(btn, QToolButton):
                btn.setAutoRaise(True)
                btn.setFixedSize(22, 22)
                btn.setIconSize(QSize(ICON_TB, ICON_TB))
                if tip_text:
                    btn.setToolTip(tip_text)
                btn.setToolTipDuration(2200)
        # 隐藏坐标文字，避免工具栏过宽出现折叠
        if hasattr(self, "locLabel"):
            self.locLabel.hide()
            self.locLabel.setMaximumWidth(0)

    def insert_action_before_save(self, action):
        """在「保存」按钮前插入自定义动作（如最大化）。"""
        save_action = None
        for act in self.actions():
            if act.isSeparator():
                continue
            tip = (act.toolTip() or "").lower()
            text = (act.text() or "").lower()
            blob = f"{tip} {text}"
            if "save" in blob or "figure" in blob or "保存" in blob:
                save_action = act
                break
        if save_action is not None:
            self.insertAction(save_action, action)
        else:
            self.addAction(action)
        btn = self.widgetForAction(action)
        if isinstance(btn, QToolButton):
            btn.setAutoRaise(True)
            btn.setFixedSize(22, 22)
            btn.setIconSize(QSize(ICON_TB, ICON_TB))
            tip = action.toolTip() or ""
            if tip:
                btn.setToolTip(tip)
                btn.setToolTipDuration(2200)
        return action

    def hide_box_zoom(self):
        """隐藏 Matplotlib 自带的「框选缩放」按钮并退出该模式。"""
        for action in list(self.actions()):
            if action.isSeparator():
                continue
            tip = (action.toolTip() or "").lower()
            text = (action.text() or "").lower()
            blob = f"{tip} {text}"
            # 仅匹配框选缩放，避免误伤「放大地图/缩小地图」
            is_box_zoom = (
                "框选" in blob
                or "box zoom" in blob
                or "box" in blob
                or "zoom to rectangle" in blob
                or "zoom to rect" in blob
                or "zoom_to_rect" in blob
                or (("zoom" in blob or "缩放" in blob) and "in" not in tip and "out" not in tip
                    and "放大" not in tip and "缩小" not in tip
                    and "地图" not in tip and "map" not in tip
                    and "pan" not in blob and "平移" not in blob)
            )
            if not is_box_zoom:
                continue
            try:
                if action.isChecked():
                    action.setChecked(False)
                    # 触发一次以退出 zoom 模式（若仍处于该模式）
                    if getattr(self, "mode", "") == "zoom rect":
                        action.trigger()
                        if action.isChecked():
                            action.setChecked(False)
            except Exception:
                pass
            action.setVisible(False)
        try:
            if getattr(self, "mode", "") == "zoom rect":
                self.mode = ""
                self.set_message("")
        except Exception:
            pass

    def _polish_extension_button(self):
        """确保收起时的下拉扩展按钮完整可见、不被圆角裁切。"""
        ext = self.findChild(QToolButton, "qt_toolbar_ext_button")
        if ext is None:
            for btn in self.findChildren(QToolButton):
                if btn.defaultAction() is None and btn.menu() is None and btn.autoRaise():
                    # 扩展按钮可能没有默认动作
                    name = btn.objectName()
                    if name in ("", "qt_toolbar_ext_button"):
                        # 排除已绑定工具动作的按钮
                        if any(self.widgetForAction(a) is btn for a in self.actions()):
                            continue
                        ext = btn
                        break
        if ext is None:
            return
        ext.setObjectName("qt_toolbar_ext_button")
        ext.setIcon(app_icon("mdi.chevron-down", color=_TOOLBAR_ICON_COLOR))
        ext.setIconSize(QSize(14, 14))
        ext.setFixedSize(18, 22)
        ext.setToolTip(tr("toolbar.more"))
        ext.setToolTipDuration(2200)
        ext.setAutoRaise(True)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # 拖动窗口时合并处理扩展按钮刷新
        if not hasattr(self, "_polish_timer"):
            self._polish_timer = QTimer(self)
            self._polish_timer.setSingleShot(True)
            self._polish_timer.timeout.connect(self._polish_extension_button)
        self._polish_timer.start(180)

try:
    import cartopy.crs as ccrs
    import cartopy.feature as cfeature
    HAS_CARTOPY = True
    print("[info] Cartopy loaded")
except ImportError:
    HAS_CARTOPY = False
    print("[info] Cartopy not available")



def crc16(data: bytes) -> int:
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if crc & 0x0001:
                crc = (crc >> 1) ^ 0xA001
            else:
                crc >>= 1
    return crc


class GPSData:
    def __init__(self):
        self.year = self.month = self.day = self.hour = self.minute = self.second = 0
        self.lon_dir = self.lat_dir = ''
        self.longitude = self.latitude = self.altitude = self.speed = self.course = 0.0
        self.gps_fix = self.gps_visible = self.bd_fix = self.bd_visible = 0
        self.valid = False
        self.timestamp = ""

    def parse_from_registers(self, registers):
        self.year, self.month, self.day, self.hour, self.minute, self.second = registers[:6]
        self.timestamp = f"{self.year:04d}-{self.month:02d}-{self.day:02d} {self.hour:02d}:{self.minute:02d}:{self.second:02d}"
        self.lon_dir = 'E' if registers[6] == 0x45 else ('W' if registers[6] == 0x57 else '?')
        lon_bytes = struct.pack('>HH', registers[7], registers[8])
        self.longitude = struct.unpack('>f', lon_bytes)[0]
        self.lat_dir = 'N' if registers[9] == 0x4E else ('S' if registers[9] == 0x53 else '?')
        lat_bytes = struct.pack('>HH', registers[10], registers[11])
        self.latitude = struct.unpack('>f', lat_bytes)[0]
        alt_bytes = struct.pack('>HH', registers[12], registers[13])
        self.altitude = struct.unpack('>f', alt_bytes)[0]
        speed_bytes = struct.pack('>HH', registers[14], registers[15])
        self.speed = struct.unpack('>f', speed_bytes)[0]
        course_bytes = struct.pack('>HH', registers[16], registers[17])
        self.course = struct.unpack('>f', course_bytes)[0]
        self.gps_fix, self.gps_visible, self.bd_fix, self.bd_visible = registers[18:22]
        self.valid = abs(self.latitude) > 0.0001 and abs(self.longitude) > 0.0001


class MapCanvas(FigureCanvas):
    def __init__(self, parent=None):
        self.fig = Figure(figsize=(5.5, 4.0), dpi=CHART_FIG_DPI)
        super().__init__(self.fig)
        self.setParent(parent)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.updateGeometry()
        self._paused = False
        self._dirty = False
        self._auto_fit = True
        self._has_local_basemap = False
        self._basemap_msg = ""
        self._draw_timer = QTimer(self)
        self._draw_timer.setSingleShot(True)
        self._draw_timer.timeout.connect(self._flush_draw)

        # 有本地 NE 数据时优先用普通坐标系叠 Shapefile，避免依赖 Cartopy 联网缓存
        use_local = local_basemap_available()
        if HAS_CARTOPY and not use_local:
            self.proj = ccrs.PlateCarree()
            self.ax = self.fig.add_subplot(111, projection=self.proj)
            self.ax.set_global()
            self.ax.add_feature(cfeature.LAND, facecolor='#E2E8F0')
            self.ax.add_feature(cfeature.OCEAN, facecolor='#BFDBFE')
            self.ax.add_feature(cfeature.COASTLINE, linewidth=0.8, edgecolor='#64748B')
            self.ax.add_feature(cfeature.BORDERS, linestyle=':', linewidth=0.5, edgecolor='#94A3B8')
            gl = self.ax.gridlines(draw_labels=True, dms=True, x_inline=False, y_inline=False,
                                   linewidth=0.5, color='gray', alpha=0.5)
            gl.top_labels = False
            gl.right_labels = False
            gl.xlabel_style = {'size': 9.0}
            gl.ylabel_style = {'size': 9.0}
            _tf = dict(transform=self.proj)
            title_suffix = tr("log.basemap_offline")
        else:
            self.proj = None
            self.ax = self.fig.add_subplot(111)
            self.ax.set_xlim(-180, 180)
            self.ax.set_ylim(-90, 90)
            self.ax.set_xlabel(tr('map.xlabel'))
            self.ax.set_ylabel(tr('map.ylabel'))
            self.ax.grid(True, linestyle='--', alpha=0.45)
            self.ax.set_facecolor('#EFF6FF')
            # adjustable='box'：尊重 set_xlim/ylim，避免与自动框选冲突刷屏告警
            self.ax.set_aspect('equal', adjustable='box', anchor='C')
            _tf = {}
            title_suffix = tr("log.basemap_offline")
            if use_local:
                ok, msg = load_ne_basemap_artists(
                    self.ax, get_map_dir(),
                    point_stride=MAP_BASEMAP_POINT_STRIDE,
                    bathy_stride=MAP_BATHY_POINT_STRIDE,
                )
                self._has_local_basemap = bool(ok)
                self._basemap_msg = msg
                if ok:
                    title_suffix = tr("map.title_basemap_bathy") if ("水深" in msg or "bathy" in msg) else tr("map.title_basemap")
                    # 底图已含陆海，不再画赤道经线装饰
                else:
                    self.ax.axhline(0, color='#93C5FD', linewidth=0.5, linestyle='--')
                    self.ax.axvline(0, color='#93C5FD', linewidth=0.5, linestyle='--')
                    pass  # basemap msg already in self._basemap_msg
            else:
                self.ax.axhline(0, color='#93C5FD', linewidth=0.5, linestyle='--')
                self.ax.axvline(0, color='#93C5FD', linewidth=0.5, linestyle='--')

        self.fig.patch.set_facecolor('#FFFFFF')
        self.fig.subplots_adjust(left=0.13, right=0.98, top=0.92, bottom=0.10)
        self.trail_line, = self.ax.plot(
            [], [], color='#3B82F6', linewidth=2.0, alpha=0.85, label=tr('map.trail_label'), zorder=3, **_tf
        )
        self.start_scatter = self.ax.scatter(
            [], [], c='#16A34A', s=90, zorder=5, marker='o',
            edgecolors='white', linewidths=1.2, label=tr('map.start_label'), **_tf
        )
        self.scatter = self.ax.scatter(
            [], [], c='#F59E0B', s=120, zorder=6, marker='o',
            edgecolors='white', linewidths=1.2, label=tr('map.pos_label'), **_tf
        )
        self.annotation = self.ax.annotate(
            "", xy=(0, 0), xytext=(8, 8), textcoords='offset points',
            fontsize=9.0, color='#0F172A',
            bbox=dict(boxstyle="round,pad=0.35", facecolor="white",
                      edgecolor='#CBD5E1', alpha=0.92),
            **_tf
        )
        self._title_suffix = title_suffix
        self.ax.set_title(tr("map.title_offline").replace("离线", title_suffix) if title_suffix != "离线" else tr("map.title_offline"))
        self.ax.legend(loc='lower right', fontsize=9.0, framealpha=0.9)
        apply_axes_chart_font(self.ax)
        # 本地底图后需自动缩放到数据范围，否则 collection 可能看不见
        if self._has_local_basemap:
            try:
                self.ax.autoscale_view()
                self.ax.set_xlim(-180, 180)
                self.ax.set_ylim(-90, 90)
            except Exception:
                pass
        self.draw()
        self.trail_points = []
        self._pan_active = False
        self._pan_last_xy = None
        self._enable_map_navigation()
        if self._has_local_basemap:
            pass  # basemap status available via self._basemap_msg

    def _enable_map_navigation(self):
        """拖拽平移、滚轮缩放；用户操作后关闭自动框选。"""
        self.setCursor(Qt.OpenHandCursor)
        self.mpl_connect("button_press_event", self._on_map_button_press)
        self.mpl_connect("button_release_event", self._on_map_button_release)
        self.mpl_connect("motion_notify_event", self._on_map_motion)
        self.mpl_connect("scroll_event", self._on_map_scroll)

    def _on_map_button_press(self, event):
        if event.inaxes != self.ax or event.button != 1:
            return
        self._pan_active = True
        self._pan_last_xy = (event.x, event.y)
        self._auto_fit = False
        self.setCursor(Qt.ClosedHandCursor)

    def _on_map_button_release(self, event):
        if event.button != 1:
            return
        self._pan_active = False
        self._pan_last_xy = None
        self.setCursor(Qt.OpenHandCursor)

    def _on_map_motion(self, event):
        if not self._pan_active or self._pan_last_xy is None:
            return
        if event.x is None or event.y is None:
            return
        dx_pix = event.x - self._pan_last_xy[0]
        dy_pix = event.y - self._pan_last_xy[1]
        self._pan_last_xy = (event.x, event.y)
        try:
            bbox = self.ax.get_window_extent()
            if bbox.width <= 1 or bbox.height <= 1:
                return
            xlim = self.ax.get_xlim()
            ylim = self.ax.get_ylim()
            dx = -dx_pix * (xlim[1] - xlim[0]) / float(bbox.width)
            dy = -dy_pix * (ylim[1] - ylim[0]) / float(bbox.height)
            self.ax.set_xlim(xlim[0] + dx, xlim[1] + dx)
            self.ax.set_ylim(ylim[0] + dy, ylim[1] + dy)
            self._schedule_draw()
        except Exception:
            pass

    def _on_map_scroll(self, event):
        if event.inaxes != self.ax:
            return
        # 滚轮向上放大，向下缩小
        if event.step > 0:
            self.zoom_at(MAP_ZOOM_FACTOR, event.xdata, event.ydata)
        elif event.step < 0:
            self.zoom_at(1.0 / MAP_ZOOM_FACTOR, event.xdata, event.ydata)

    def zoom_at(self, scale, x=None, y=None):
        """相对当前视野缩放；scale<1 放大，>1 缩小。可指定锚点（滚轮位置）。"""
        try:
            self._auto_fit = False
            xlim = self.ax.get_xlim()
            ylim = self.ax.get_ylim()
            old_w = xlim[1] - xlim[0]
            old_h = ylim[1] - ylim[0]
            if old_w <= 0 or old_h <= 0:
                return
            if x is None:
                x = 0.5 * (xlim[0] + xlim[1])
            if y is None:
                y = 0.5 * (ylim[0] + ylim[1])
            scale = float(scale)
            if scale <= 0:
                return
            new_w = old_w * scale
            new_h = old_h * scale
            # 限制过小/过大，避免数值异常
            new_w = min(max(new_w, MAP_FIT_MIN_SPAN_DEG * 0.5), 720.0)
            new_h = min(max(new_h, MAP_FIT_MIN_SPAN_DEG * 0.5), 360.0)
            # 保持锚点在视野中的相对位置，滚轮缩放更自然
            fx = (x - xlim[0]) / old_w
            fy = (y - ylim[0]) / old_h
            fx = min(max(fx, 0.0), 1.0)
            fy = min(max(fy, 0.0), 1.0)
            west = x - fx * new_w
            east = west + new_w
            south = y - fy * new_h
            north = south + new_h
            self.ax.set_xlim(west, east)
            self.ax.set_ylim(south, north)
            self._schedule_draw()
        except Exception:
            pass

    def zoom_in(self):
        self.zoom_at(MAP_ZOOM_FACTOR)

    def zoom_out(self):
        self.zoom_at(1.0 / MAP_ZOOM_FACTOR)

    def minimumSizeHint(self):
        return QSize(80, 90)

    def sizeHint(self):
        return QSize(260, 200)

    def set_paused(self, paused):
        self._paused = bool(paused)
        if not self._paused and self._dirty:
            self._schedule_draw()

    def _schedule_draw(self):
        self._dirty = True
        if self._paused:
            return
        if not self._draw_timer.isActive():
            self._draw_timer.start(MAP_UI_INTERVAL_MS)

    def _flush_draw(self):
        if not self._dirty or self._paused:
            return
        self._dirty = False
        self.draw_idle()

    def _set_world_view(self):
        if HAS_CARTOPY and self.proj is not None and not self._has_local_basemap:
            self.ax.set_global()
        else:
            self.ax.set_xlim(-180, 180)
            self.ax.set_ylim(-90, 90)

    def _fit_to_lons_lats(self, lons, lats):
        """按轨迹范围自动框选，短航迹保证最小跨度。"""
        if getattr(self, '_demo_route_active', False):
            return   # demo mode: view is locked to North Pacific, don't auto-zoom
        if not lons or not lats:
            self._set_world_view()
            return
        lon_min, lon_max = float(min(lons)), float(max(lons))
        lat_min, lat_max = float(min(lats)), float(max(lats))
        lon_span = max(lon_max - lon_min, MAP_FIT_MIN_SPAN_DEG)
        lat_span = max(lat_max - lat_min, MAP_FIT_MIN_SPAN_DEG)
        lon_pad = lon_span * MAP_FIT_PAD_RATIO
        lat_pad = lat_span * MAP_FIT_PAD_RATIO
        lon_c = 0.5 * (lon_min + lon_max)
        lat_c = 0.5 * (lat_min + lat_max)
        half_lon = 0.5 * lon_span + lon_pad
        half_lat = 0.5 * lat_span + lat_pad
        west, east = lon_c - half_lon, lon_c + half_lon
        south, north = lat_c - half_lat, lat_c + half_lat
        west = max(-180.0, west)
        east = min(180.0, east)
        south = max(-90.0, south)
        north = min(90.0, north)
        if HAS_CARTOPY and self.proj is not None and not self._has_local_basemap:
            try:
                self.ax.set_extent([west, east, south, north], crs=self.proj)
            except Exception:
                self.ax.set_xlim(west, east)
                self.ax.set_ylim(south, north)
        else:
            self.ax.set_xlim(west, east)
            self.ax.set_ylim(south, north)

    def reset_view(self):
        """恢复到未手动缩放/平移前的初始视野：有轨迹则框选航迹，否则全球范围。"""
        self._auto_fit = True
        self._pan_active = False
        self._pan_last_xy = None
        try:
            self.setCursor(Qt.OpenHandCursor)
        except Exception:
            pass
        if self.trail_points:
            lats = [p[0] for p in self.trail_points]
            lons = [p[1] for p in self.trail_points]
            self._fit_to_lons_lats(lons, lats)
        else:
            self._set_world_view()
        self._schedule_draw()

    @staticmethod
    def _decimate_trail(trail_points, limit=MAP_DISPLAY_TRAIL_MAX):
        if not trail_points or len(trail_points) <= limit:
            return list(trail_points) if trail_points else []
        step = max(1, len(trail_points) // limit)
        display = list(trail_points[::step])
        if display[-1] != trail_points[-1]:
            display.append(trail_points[-1])
        # 保证起点始终参与绘制与框选
        if display[0] != trail_points[0]:
            display.insert(0, trail_points[0])
        return display

    def update_trail(self, trail_points, fit=None):
        """更新轨迹折线；默认自动框选（历史+实时连成的航线）。"""
        self.trail_points = list(trail_points) if trail_points else []
        display = self._decimate_trail(self.trail_points)
        do_fit = self._auto_fit if fit is None else bool(fit)
        suffix = getattr(self, "_title_suffix", tr("log.basemap_offline"))
        if display:
            lats = [p[0] for p in display]
            lons_raw = [p[1] for p in display]
            # Unwrap to remove antimeridian jumps in the trail
            lons = [lons_raw[0]]
            for _lr in lons_raw[1:]:
                _d = _lr - lons[-1]
                if _d < -180: _lr += 360
                elif _d > 180: _lr -= 360
                lons.append(_lr)
            self.trail_line.set_data(lons, lats)
            self.start_scatter.set_offsets(np.c_[[lons[0]], [lats[0]]])
            self.scatter.set_offsets(np.c_[[lons[-1]], [lats[-1]]])
            last = self.trail_points[-1]
            n = len(self.trail_points)
            self.annotation.set_text(tr("map.annotation", ts=last[2], lon=last[1], lat=last[0], n=n))
            self.annotation.xy = (last[1], last[0])
            self.ax.set_title(tr('map.title_points', suffix=suffix, n=n))
            if do_fit:
                self._fit_to_lons_lats(lons, lats)
        else:
            self.trail_line.set_data([], [])
            self.start_scatter.set_offsets(np.empty((0, 2)))
            self.scatter.set_offsets(np.empty((0, 2)))
            self.annotation.set_text("")
            self.annotation.xy = (0, 0)
            self.ax.set_title(tr('map.title_offline'))
            if do_fit:
                self._set_world_view()
        self._schedule_draw()

    def show_route_preview(self, waypoints):
        """Draw the planned great-circle route as a dashed line and zoom
        the map to show the full Japan → Bering Sea corridor.
        waypoints: list of (lat, lon) tuples.
        """
        if not waypoints or len(waypoints) < 2:
            return
        # Build dense great-circle polyline with longitude unwrapping so the
        # track crosses the antimeridian as a continuous line (no -180/+180 jump).
        route_lons_raw, route_lats = [], []
        for si in range(len(waypoints) - 1):
            la0, lo0 = waypoints[si]
            la1, lo1 = waypoints[si + 1]
            steps = 80
            phi0, lam0 = math.radians(la0), math.radians(lo0)
            phi1, lam1 = math.radians(la1), math.radians(lo1)
            x0 = math.cos(phi0)*math.cos(lam0); y0 = math.cos(phi0)*math.sin(lam0); z0 = math.sin(phi0)
            x1 = math.cos(phi1)*math.cos(lam1); y1 = math.cos(phi1)*math.sin(lam1); z1 = math.sin(phi1)
            dot = max(-1.0, min(1.0, x0*x1 + y0*y1 + z0*z1))
            omega = math.acos(dot)
            for k in range(steps + (1 if si == len(waypoints)-2 else 0)):
                frac = k / steps
                if omega < 1e-9:
                    xi, yi, zi = x0, y0, z0
                else:
                    s0 = math.sin((1-frac)*omega)/math.sin(omega)
                    s1 = math.sin(frac*omega)/math.sin(omega)
                    xi = s0*x0 + s1*x1; yi = s0*y0 + s1*y1; zi = s0*z0 + s1*z1
                lat_i = math.degrees(math.asin(max(-1.0, min(1.0, zi))))
                lon_i = math.degrees(math.atan2(yi, xi))
                route_lats.append(lat_i)
                route_lons_raw.append(lon_i)
        # Unwrap: remove ±360 jumps so the polyline is monotone east-going
        route_lons = [route_lons_raw[0]]
        for lon_r in route_lons_raw[1:]:
            diff = lon_r - route_lons[-1]
            if diff < -180: lon_r += 360
            elif diff > 180: lon_r -= 360
            route_lons.append(lon_r)
        # Remove old preview line if any
        if hasattr(self, '_route_preview_line') and self._route_preview_line is not None:
            try:
                self._route_preview_line.remove()
            except Exception:
                pass
        if hasattr(self, '_route_wp_scatter') and self._route_wp_scatter is not None:
            try:
                self._route_wp_scatter.remove()
            except Exception:
                pass
        _tf = dict(transform=self.proj) if (self.proj is not None) else {}
        self._route_preview_line, = self.ax.plot(
            route_lons, route_lats,
            color='#94A3B8', linewidth=1.2, linestyle='--',
            alpha=0.6, zorder=2, label='_nolegend_', **_tf
        )
        # Unwrap waypoint longitudes to match route_lons space
        wp_lons_raw = [w[1] for w in waypoints]
        wp_lons = [wp_lons_raw[0]]
        for _wl in wp_lons_raw[1:]:
            _d = _wl - wp_lons[-1]
            if _d < -180: _wl += 360
            elif _d > 180: _wl -= 360
            wp_lons.append(_wl)
        wp_lats = [w[0] for w in waypoints]
        self._route_wp_scatter = self.ax.scatter(
            wp_lons, wp_lats, c='#64748B', s=40, zorder=4,
            marker='D', edgecolors='white', linewidths=0.8, **_tf
        )
        # Fixed view: East China Sea (118°E) → Bering Sea (192°E = 168°W).
        # Unwrapped longitude space keeps the antimeridian-crossing track continuous.
        self._demo_route_active = True
        self._auto_fit = False          # prevent trail auto-zoom from overriding
        if HAS_CARTOPY and self.proj is not None and not self._has_local_basemap:
            try:
                self.ax.set_extent([115, 198, 23, 65], crs=self.proj)
            except Exception:
                self.ax.set_xlim(115, 198); self.ax.set_ylim(23, 65)
        else:
            self.ax.set_xlim(115, 198)
            self.ax.set_ylim(23, 65)
        self._schedule_draw()

    def resizeEvent(self, event):
        # 尺寸变化交给画布默认逻辑处理
        super().resizeEvent(event)


class LineChartCanvas(FigureCanvas):
    def __init__(self, parent=None, title="Chart", ylabel="Value", max_pts=None):
        self.fig = Figure(figsize=(5.0, 2.2), dpi=CHART_FIG_DPI)
        super().__init__(self.fig)
        self.setParent(parent)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.chart_title = title
        self.chart_ylabel = ylabel
        self.ax = self.fig.add_subplot(111)
        self.fig.subplots_adjust(left=0.14, right=0.98, top=0.86, bottom=0.20)
        self._setup_axes()
        self.lines = []
        self.x_data = []
        self.y_data = []
        self.channel_names = []
        self.max_pts = int(max_pts if max_pts is not None else CHART_MAX_PTS)
        self.start_time = time.time()
        self._paused = False
        self._dirty = False
        self._append_count = 0
        self._autoscale_every = CHART_AUTOSCALE_EVERY
        self._draw_timer = QTimer(self)
        self._draw_timer.setSingleShot(True)
        self._draw_timer.timeout.connect(self._flush_draw)
        self.draw()

    def minimumSizeHint(self):
        return QSize(80, 90)

    def sizeHint(self):
        return QSize(240, 160)

    def set_paused(self, paused):
        self._paused = bool(paused)
        if not self._paused and self._dirty:
            self._schedule_draw(immediate=False)

    def _setup_axes(self):
        self.ax.set_xlabel(tr('chart.xlabel_time'))
        self.ax.set_ylabel(self.chart_ylabel)
        self.ax.grid(True, linestyle='--', alpha=0.45)
        self.ax.set_title(self.chart_title)
        apply_axes_chart_font(self.ax)

    def set_channel_names(self, names):
        self.channel_names = list(names)
        if self.lines and self.channel_names:
            self.ax.legend(self.lines, self.channel_names[:len(self.lines)],
                           loc='upper right', fontsize=9.0)
            apply_axes_chart_font(self.ax)
            self._schedule_draw()

    def _trim(self):
        if len(self.x_data) <= self.max_pts:
            return
        self.x_data = self.x_data[-self.max_pts:]
        for i in range(len(self.y_data)):
            self.y_data[i] = self.y_data[i][-self.max_pts:]

    def _ensure_lines(self, n):
        """按通道数量准备折线对象，避免整图反复清空重画。"""
        if len(self.lines) == n and len(self.y_data) == n:
            return
        for line in self.lines:
            try:
                line.remove()
            except Exception:
                pass
        self.lines = []
        if len(self.y_data) != n:
            self.y_data = [[] for _ in range(n)]
            self.x_data = []
        for i in range(n):
            line, = self.ax.plot([], [], color=chart_line_color(i),
                                 linewidth=1.25, alpha=0.92)
            self.lines.append(line)
        if self.channel_names:
            self.ax.legend(self.lines, self.channel_names[:len(self.lines)],
                           loc='upper right', fontsize=9.0)
            apply_axes_chart_font(self.ax)

    def _sync_line_data(self, do_autoscale=False):
        for i, line in enumerate(self.lines):
            if i < len(self.y_data):
                line.set_data(self.x_data, self.y_data[i])
        if do_autoscale and self.x_data:
            self.ax.relim()
            self.ax.autoscale_view()

    def append_data_point(self, values):
        if not values:
            return
        n = len(values)
        if len(self.y_data) != n:
            self._ensure_lines(n)
        elif len(self.lines) != n:
            self._ensure_lines(n)
        cur_time = time.time() - self.start_time
        self.x_data.append(cur_time)
        for i, val in enumerate(values):
            self.y_data[i].append(val)
        self._trim()
        self._append_count += 1
        do_as = (self._append_count % self._autoscale_every) == 0
        self._sync_line_data(do_autoscale=do_as)
        self._schedule_draw()

    def set_full_data(self, x_data, y_data, channel_names):
        self.x_data = list(x_data)
        self.y_data = [list(y) for y in y_data]
        self.channel_names = list(channel_names)
        self._trim()
        self._ensure_lines(len(self.y_data))
        self._sync_line_data(do_autoscale=True)
        self._schedule_draw(immediate=True)

    def _schedule_draw(self, immediate=False):
        self._dirty = True
        if self._paused:
            return
        if immediate:
            self._draw_timer.stop()
            self._flush_draw()
            return
        if not self._draw_timer.isActive():
            self._draw_timer.start(CHART_UI_INTERVAL_MS)

    def _flush_draw(self):
        if not self._dirty or self._paused:
            return
        self._dirty = False
        self.draw_idle()

    def clear_chart(self):
        self.x_data.clear()
        self.y_data = []
        for line in self.lines:
            try:
                line.remove()
            except Exception:
                pass
        self.lines = []
        self.ax.clear()
        self._setup_axes()
        self._dirty = False
        self.draw_idle()

    def resizeEvent(self, event):
        # 拖动过程中不做额外尺寸强制设置
        super().resizeEvent(event)


class AlloyCompositionDialog(QDialog):
    def __init__(self, parent=None, initial_components=None):
        super().__init__(parent)
        self.setWindowTitle(tr("alloy.title"))
        self.setModal(True)
        self.resize(400, 300)
        self.result = (None, None, None)
        self.initial_components = initial_components or []

        layout = QVBoxLayout(self)
        info = QLabel(tr("alloy.info"))
        info.setWordWrap(True)
        layout.addWidget(info)

        self.table_widget = QTableWidget()
        self.table_widget.setColumnCount(3)
        self.table_widget.setHorizontalHeaderLabels([tr("alloy.col_element"), tr("alloy.col_weight"), tr("alloy.col_action")])
        self.table_widget.horizontalHeader().setStretchLastSection(True)
        self.table_widget.setRowCount(1)
        self._add_row(0)
        layout.addWidget(self.table_widget)

        btn_layout = QHBoxLayout()
        add_btn = QPushButton(tr("alloy.btn_add"))
        add_btn.clicked.connect(self.add_row)
        btn_layout.addWidget(add_btn)
        btn_layout.addStretch()
        calc_btn = QPushButton(tr("alloy.btn_calc"))
        calc_btn.clicked.connect(self.calculate)
        btn_layout.addWidget(calc_btn)
        cancel_btn = QPushButton(tr("alloy.btn_cancel"))
        cancel_btn.clicked.connect(self.reject)
        btn_layout.addWidget(cancel_btn)
        layout.addLayout(btn_layout)

        self.result_label = QLabel(tr("alloy.result_empty"))
        layout.addWidget(self.result_label)

        if self.initial_components:
            self._load_components(self.initial_components)

    def _load_components(self, components):
        self.table_widget.setRowCount(0)
        for sym, wt in components:
            row = self.table_widget.rowCount()
            self.table_widget.insertRow(row)
            self._add_row(row)
            combo = self.table_widget.cellWidget(row, 0)
            combo.setCurrentText(sym)
            edit = self.table_widget.cellWidget(row, 1)
            edit.setText(f"{wt:.2f}")
        if self.table_widget.rowCount() == 0:
            self.table_widget.insertRow(0)
            self._add_row(0)

    def _add_row(self, row):
        combo = QComboBox()
        combo.addItems(sorted(ELEMENTS.keys()))
        self.table_widget.setCellWidget(row, 0, combo)
        edit = QLineEdit()
        edit.setValidator(QDoubleValidator(0.0, 100.0, 2))
        edit.setText("0.0")
        self.table_widget.setCellWidget(row, 1, edit)
        if row > 0:
            del_btn = QPushButton(tr("alloy.btn_remove"))
            del_btn.clicked.connect(self._on_remove_row_clicked)
            self.table_widget.setCellWidget(row, 2, del_btn)
        else:
            self.table_widget.setCellWidget(row, 2, QLabel(""))

    def _on_remove_row_clicked(self):
        btn = self.sender()
        if btn is None:
            return
        for r in range(self.table_widget.rowCount()):
            if self.table_widget.cellWidget(r, 2) is btn:
                self.remove_row(r)
                return

    def add_row(self):
        row = self.table_widget.rowCount()
        self.table_widget.insertRow(row)
        self._add_row(row)

    def remove_row(self, row):
        if self.table_widget.rowCount() > 1 and 0 <= row < self.table_widget.rowCount():
            self.table_widget.removeRow(row)

    def calculate(self):
        rows = self.table_widget.rowCount()
        components = []
        for i in range(rows):
            combo = self.table_widget.cellWidget(i, 0)
            edit = self.table_widget.cellWidget(i, 1)
            element = combo.currentText()
            try:
                weight = float(edit.text())
            except (ValueError, TypeError):
                weight = 0.0
            if weight > 0:
                components.append((element, weight))
        if not components:
            QMessageBox.warning(self, tr("dlg.warning"), tr("alloy.warn_no_input"))
            return
        M, n, rho = calculate_alloy_params(components)
        if M is None:
            QMessageBox.warning(self, tr("dlg.error"), tr("alloy.err_calc_fail"))
            return
        self.result = (M, n, rho)
        self.result_label.setText(f"M = {M:.3f} g/mol   n = {n:.3f}   rho = {rho:.3f} g/cm³")
        self.accept()

    def get_result(self):
        return self.result

    def get_components(self):
        comps = []
        for row in range(self.table_widget.rowCount()):
            combo = self.table_widget.cellWidget(row, 0)
            edit = self.table_widget.cellWidget(row, 1)
            if combo and edit:
                try:
                    wt = float(edit.text())
                except (ValueError, TypeError):
                    wt = 0.0
                if wt > 0:
                    comps.append((combo.currentText(), wt))
        return comps


class CustomChannelParamsDialog(QDialog):
    """编辑电流通道自定义参数（摩尔质量、电子数、密度）。"""

    def __init__(self, parent=None, M=None, n=None, rho=None, components=None):
        super().__init__(parent)
        self.setWindowTitle(tr("custom.title"))
        self.setModal(True)
        self.resize(360, 200)
        self.components = list(components or [])
        self.result = (None, None, None)

        layout = QVBoxLayout(self)
        tip = QLabel(tr("custom.tip"))
        tip.setWordWrap(True)
        tip.setObjectName("mutedLabel")
        layout.addWidget(tip)

        form = QFormLayout()
        form.setSpacing(8)
        self.m_edit = QLineEdit("" if M is None else f"{M:.3f}")
        self.m_edit.setValidator(QDoubleValidator(0.0, 1000.0, 3))
        self.n_edit = QLineEdit("" if n is None else f"{n:.3f}")
        self.n_edit.setValidator(QDoubleValidator(0.0, 10.0, 2))
        self.rho_edit = QLineEdit("" if rho is None else f"{rho:.3f}")
        self.rho_edit.setValidator(QDoubleValidator(0.0, 30.0, 3))
        for ed in (self.m_edit, self.n_edit, self.rho_edit):
            ed.setFixedHeight(FORM_CTRL_HEIGHT)
        form.addRow(tr("custom.row_M"), self.m_edit)
        form.addRow(tr("custom.row_n"), self.n_edit)
        form.addRow(tr("custom.row_rho"), self.rho_edit)
        layout.addLayout(form)

        btn_row = QHBoxLayout()
        alloy_btn = QPushButton(tr("custom.btn_alloy"))
        alloy_btn.clicked.connect(self._open_alloy)
        btn_row.addWidget(alloy_btn)
        btn_row.addStretch()
        ok_btn = QPushButton(tr("custom.btn_ok"))
        ok_btn.clicked.connect(self._accept)
        cancel_btn = QPushButton(tr("custom.btn_cancel"))
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(ok_btn)
        btn_row.addWidget(cancel_btn)
        layout.addLayout(btn_row)

    def _open_alloy(self):
        dialog = AlloyCompositionDialog(self, initial_components=self.components)
        if dialog.exec_() == QDialog.Accepted:
            M, n, rho = dialog.get_result()
            if M is not None:
                self.components = dialog.get_components()
                self.m_edit.setText(f"{M:.3f}")
                self.n_edit.setText(f"{n:.3f}")
                self.rho_edit.setText(f"{rho:.3f}")

    def _accept(self):
        try:
            M = float(self.m_edit.text())
            n = float(self.n_edit.text())
            rho = float(self.rho_edit.text())
        except (ValueError, TypeError):
            QMessageBox.warning(self, tr("dlg.info"), tr("custom.warn_invalid"))
            return
        self.result = (M, n, rho)
        self.accept()

    def get_result(self):
        return self.result

    def get_components(self):
        return self.components


class CST4816Data:
    def __init__(self):
        self.er = {}  # 各探针腐蚀量测值
        self.temperature = 0.0
        self.humidity = 0.0
        self.salt_rate = 0.0
        self.uv = 0.0
        self.valid = False

    def parse_er_rate(self, er_idx, val):
        if er_idx not in self.er:
            self.er[er_idx] = {}
        self.er[er_idx]['rate'] = val

    def parse_er_loss(self, er_idx, val):
        if er_idx not in self.er:
            self.er[er_idx] = {}
        self.er[er_idx]['loss'] = val

    def parse_er_remain(self, er_idx, val):
        if er_idx not in self.er:
            self.er[er_idx] = {}
        self.er[er_idx]['remain'] = val

    def parse_er_ratio(self, er_idx, val):
        if er_idx not in self.er:
            self.er[er_idx] = {}
        self.er[er_idx]['ratio'] = val

    def parse_er_refres(self, er_idx, val):
        if er_idx not in self.er:
            self.er[er_idx] = {}
        self.er[er_idx]['ref_res'] = val


class CST1808Data:
    def __init__(self):
        self.ch = {}  # 各通道测量值字典
        self.valid = False

    def parse_ocp(self, ch_idx, val):
        if ch_idx not in self.ch:
            self.ch[ch_idx] = {}
        self.ch[ch_idx]['ocp'] = val

    def parse_rate(self, ch_idx, val):
        if ch_idx not in self.ch:
            self.ch[ch_idx] = {}
        self.ch[ch_idx]['rate'] = val

    def parse_cd(self, ch_idx, val):
        if ch_idx not in self.ch:
            self.ch[ch_idx] = {}
        self.ch[ch_idx]['cd'] = val

    def parse_hf(self, ch_idx, val):
        if ch_idx not in self.ch:
            self.ch[ch_idx] = {}
        self.ch[ch_idx]['hf_imp'] = val
        self._calc_aging(ch_idx)

    def parse_lf(self, ch_idx, val):
        if ch_idx not in self.ch:
            self.ch[ch_idx] = {}
        self.ch[ch_idx]['lf_imp'] = val

    def _calc_aging(self, ch_idx):
        imp = self.ch[ch_idx].get('hf_imp', 0.0)
        if imp <= 0:
            self.ch[ch_idx]['aging'] = 0.0
            return
        init_z = 10000000.0
        zb = 10000.0
        try:
            dRate = (math.log10(init_z) - math.log10(imp)) / (math.log10(init_z) - math.log10(zb))
            if math.isnan(dRate):
                dRate = 0.0
            if dRate < 0:
                dRate = 0.0
            if dRate > 1.0:
                dRate = 1.0
            self.ch[ch_idx]['aging'] = dRate * 100.0  # 换算为百分数
        except (ValueError, ZeroDivisionError, OverflowError):
            self.ch[ch_idx]['aging'] = 0.0


class GPSMainWindow(QMainWindow):
    gps_data_signal = pyqtSignal(dict)
    sensor_data_signal = pyqtSignal(int, list)
    trail_update_signal = pyqtSignal(list)
    cst4816_signal = pyqtSignal(int, dict)   # 设备索引, 数据字典
    cst1808_signal = pyqtSignal(int, dict)   # 设备索引, 数据字典
    save_again_signal = pyqtSignal()         # 后台写盘结束后请求再存

    def __init__(self):
        super().__init__()
        self.trail_points = deque(maxlen=MAX_TRAIL_POINTS)
        self.gps_data = None
        self.lock = threading.Lock()
        self.sensors = []          # 电流传感器列表
        self.current_sensor_index = 0
        self._initializing = True

        # 电阻探针设备列表
        self.cst4816_devices = []   # 电阻探针设备配置与数据
        self.cst4816_current_index = 0

        # 电化学监测设备列表
        self.cst1808_devices = []   # 电化学设备配置与数据
        self.cst1808_current_index = 0

        self.global_records = []
        self.global_saved_count = 0
        self._save_busy = False
        self._save_pending = False
        self._save_thread = None
        self.demo_mode = DEMO_MODE
        self.ui_font_px = DEFAULT_UI_FONT_PX
        self.font_metrics = compute_font_metrics(self.ui_font_px)

        self.data_dir = get_data_dir()
        os.makedirs(self.data_dir, exist_ok=True)

        self.serial_port = None
        self.running = False
        self.read_thread = None
        self._read_cycle = 0
        self._device_snapshot = {
            "cst4816": [], "cst1808": [], "sensors": [],
            "sel_4816": 0, "sel_1808": 0, "sel_sensor": 0,
        }
        self._snapshot_lock = threading.Lock()

        self.save_timer = QTimer()
        self.save_timer.timeout.connect(self.save_all_data)
        self.save_timer.stop()
        self.default_save_interval = 10
        self._last_trail_emit_ts = 0.0
        self._last_gps_ui_emit_ts = 0.0
        self._last_env_chart_ts = 0.0
        self._charts_paused = False
        self._snapshot_timer = QTimer(self)
        self._snapshot_timer.setInterval(1500)
        self._snapshot_timer.timeout.connect(self.refresh_device_snapshot)

        self.setWindowTitle(APP_NAME_EN)
        # 窗口图标与应用程序图标保持一致
        app_inst = QApplication.instance()
        if app_inst is not None and not app_inst.windowIcon().isNull():
            self.setWindowIcon(app_inst.windowIcon())
        else:
            self.setWindowIcon(build_app_window_icon())
        # 启动最大化时不再预设窗口矩形
        self.setMinimumSize(1100, 520)

        self.init_ui()

        # 默认添加一个设备（如果配置加载失败或配置为空）
        loaded = self.load_config()
        if not loaded or (not self.cst4816_devices and not self.cst1808_devices and not self.sensors):
            self._initializing = True
            if not self.cst4816_devices:
                self.add_cst4816_device("10")
            if not self.cst1808_devices:
                self.add_cst1808_device("20")
            if not self.sensors:
                self.add_sensor_tab("02")
            self._initializing = False
        self._initializing = False

        # 信号连接
        self.gps_data_signal.connect(self.update_gps_ui)
        self.sensor_data_signal.connect(self.update_sensor_ui)
        self.trail_update_signal.connect(self.update_trail_ui)
        self.cst4816_signal.connect(self.update_cst4816_ui)
        self.cst1808_signal.connect(self.update_cst1808_ui)
        self.save_again_signal.connect(self.save_all_data)

        self.load_from_files(silent_if_missing=True)
        if hasattr(self, "map_canvas") and getattr(self.map_canvas, "_basemap_msg", ""):
            self.log_message(self.map_canvas._basemap_msg)
        self.refresh_device_snapshot()
        self._snapshot_timer.start()
        if self.demo_mode:
            self._ensure_demo_devices()
            self.log_message(tr("log.demo_started"))
            QTimer.singleShot(500, self._auto_start_demo)
        print("[info] Init done")
        self._charts_layout_ready = False

    def refresh_device_snapshot(self):
        """在主线程刷新设备地址与选中项快照，供读线程安全使用。"""
        try:
            snap = {
                "cst4816": [parse_hex_addr(d['addr_edit'].text(), 0x10) for d in self.cst4816_devices],
                "cst1808": [parse_hex_addr(d['addr_edit'].text(), 0x20) for d in self.cst1808_devices],
                "sensors": [parse_hex_addr(s['addr_edit'].text(), 0x02) for s in self.sensors],
                "sel_4816": int(self.cst4816_current_index),
                "sel_1808": int(self.cst1808_current_index),
                "sel_sensor": int(self.current_sensor_index),
            }
            with self._snapshot_lock:
                self._device_snapshot = snap
        except Exception:
            pass

    def _get_device_snapshot(self):
        with self._snapshot_lock:
            return dict(self._device_snapshot)

    def _equalize_chart_layout(self):
        """打开/最大化后让各图表均分宽高。"""
        for sp in (getattr(self, "chart_row1", None), getattr(self, "chart_row2", None)):
            if sp is None:
                continue
            w = sp.width()
            n = sp.count()
            if w <= 0 or n <= 0:
                continue
            each = max(40, w // n)
            sp.setSizes([each] * n)
        vsp = getattr(self, "chart_v_splitter", None)
        if vsp is not None and vsp.height() > 0:
            half = max(60, vsp.height() // 2)
            vsp.setSizes([half, half])

    def _refresh_chart_fonts(self):
        """Re-apply chart axis font size and translatable labels after font/language change."""
        cft = _chart_font_pt(getattr(self, 'ui_font_px', DEFAULT_UI_FONT_PX))
        # Map canvas -> (xlabel_key, ylabel_key, title_key)
        _chart_labels = {
            'chart_current':          (tr('chart.xlabel_time'), tr('chart.ylabel_current'),  tr('chart.current_title')),
            'chart_cst4816':          (tr('chart.xlabel_time'), 'μm/a',                      tr('chart.cst4816_title')),
            'chart_cst1808_combined': (tr('chart.xlabel_time'), tr('chart.ylabel_rate_aging'), tr('chart.cst1808_title')),
            'chart_temp':             (tr('chart.xlabel_time'), tr('chart.ylabel_temp'),     tr('chart.temp_title')),
            'chart_hum':              (tr('chart.xlabel_time'), tr('chart.ylabel_hum'),      tr('chart.hum_title')),
            'chart_salt':             (tr('chart.xlabel_time'), tr('chart.ylabel_salt'),     tr('chart.salt_title')),
            'chart_uv':               (tr('chart.xlabel_time'), tr('chart.ylabel_uv'),       tr('chart.uv_title')),
        }
        for attr, (xlabel, ylabel, title) in _chart_labels.items():
            canvas = getattr(self, attr, None)
            if canvas is None:
                continue
            ax = getattr(canvas, 'ax', None)
            if ax is not None:
                try:
                    ax.set_xlabel(xlabel)
                    ax.set_ylabel(ylabel)
                    ax.set_title(title)
                    canvas.chart_title = title
                    canvas.chart_ylabel = ylabel
                except Exception:
                    pass
                apply_axes_chart_font(ax, size=cft)
                lgd = ax.get_legend()
                if lgd is not None:
                    for txt in lgd.get_texts():
                        txt.set_fontsize(9.0)
        # Map canvas: update axis labels
        mc = getattr(self, 'map_canvas', None)
        if mc is not None:
            ax = getattr(mc, 'ax', None)
            if ax is not None:
                try:
                    ax.set_xlabel(tr('map.xlabel'))
                    ax.set_ylabel(tr('map.ylabel'))
                except Exception:
                    pass
                apply_axes_chart_font(ax, size=cft)
                lgd = ax.get_legend()
                if lgd is not None:
                    for txt in lgd.get_texts():
                        txt.set_fontsize(9.0)
        for canvas in self._iter_plot_canvases():
            fig = getattr(canvas, 'fig', None)
            if fig is not None:
                try:
                    canvas.draw_idle()
                except Exception:
                    pass

    def showEvent(self, event):
        super().showEvent(event)
        # 布局稳定后再均分图表区域
        QTimer.singleShot(180, self._equalize_chart_layout)
        QTimer.singleShot(80, self._apply_native_chrome)

    def log_message(self, msg):
        ts = datetime.now().strftime("%H:%M:%S")
        formatted = f"[{ts}] {msg}"
        try:
            if hasattr(self, 'log_text') and self.log_text is not None:
                QMetaObject.invokeMethod(self.log_text, "append", Qt.QueuedConnection, Q_ARG(str, formatted))
            print(formatted)
        except RuntimeError:
            print(formatted)


    def _sync_config_from_ui(self):
        """把界面上的地址、通道名、材料等同步到内存，供保存使用。"""
        for i, dev in enumerate(self.cst4816_devices):
            names = [edit.text().strip() or f"ER{j+1}" for j, edit in enumerate(dev['name_edits'])]
            dev['channel_names'] = names
            addr = (dev['addr_edit'].text() or "10").strip().upper()
            try:
                self.cst4816_tab.setTabText(i, f"CST4816-{addr}")
            except Exception:
                pass
        for i, dev in enumerate(self.cst1808_devices):
            names = [edit.text().strip() or f"CH{j+1}" for j, edit in enumerate(dev['name_edits'])]
            dev['channel_names'] = names
            addr = (dev['addr_edit'].text() or "20").strip().upper()
            try:
                self.cst1808_tab.setTabText(i, f"CST1808-{addr}")
            except Exception:
                pass
        for sensor in self.sensors:
            names = [edit.text().strip() or tr("sensor.default_ch_name", n=j+1) for j, edit in enumerate(sensor['name_edits'])]
            sensor['channel_names'] = names
            materials = []
            for j, combo in enumerate(sensor['material_combos']):
                mat = combo.currentText() or DEFAULT_MATERIAL
                materials.append(mat)
                sensor['channel_materials'][j] = mat
            sensor['channel_materials'] = materials

    def save_config(self):
        self._sync_config_from_ui()
        config = {
            "ui_font_px": self.ui_font_px,
            "language": _i18n.language(),
            "cst4816_devices": [],
            "cst1808_devices": [],
            "sensors": []
        }
        for dev in self.cst4816_devices:
            config["cst4816_devices"].append({
                "addr": (dev['addr_edit'].text() or "10").strip(),
                "channel_names": list(dev['channel_names'])
            })
        for dev in self.cst1808_devices:
            config["cst1808_devices"].append({
                "addr": (dev['addr_edit'].text() or "20").strip(),
                "channel_names": list(dev['channel_names'])
            })
        for sensor in self.sensors:
            config["sensors"].append({
                "address": (sensor['addr_edit'].text() or "02").strip(),
                "channel_names": list(sensor['channel_names']),
                "channel_materials": list(sensor['channel_materials']),
                "channel_params": sensor['channel_params'],
                "alloy_components": sensor['alloy_components']
            })
        cfg_path = get_config_path()
        try:
            os.makedirs(os.path.dirname(cfg_path), exist_ok=True)
            with open(cfg_path, 'w', encoding='utf-8') as f:
                json.dump(config, f, indent=2, ensure_ascii=False)
            self.log_message(tr("log.config_saved", path=cfg_path))
        except Exception as e:
            self.log_message(tr("log.config_save_fail", err=e))

    def load_config(self):
        cfg_path = get_config_path()
        if not os.path.exists(cfg_path):
            self.log_message(tr("log.config_missing", path=cfg_path))
            return False
        try:
            with open(cfg_path, 'r', encoding='utf-8') as f:
                config = json.load(f)
            lang = str(config.get("language", "en_US"))
            if lang in ("zh_CN", "en_US"):
                _i18n.set_language(lang)
            font_px = int(config.get("ui_font_px", DEFAULT_UI_FONT_PX))
            if font_px in ALLOWED_UI_FONT_PX:
                self._set_ui_font_size(font_px, persist=False, silent=True)
            # 载入电阻探针配置
            for dev_cfg in config.get("cst4816_devices", []):
                self.add_cst4816_device(dev_cfg.get("addr", "10"), dev_cfg.get("channel_names", [f"ER{i+1}" for i in range(10)]))
            # 载入电化学监测配置
            for dev_cfg in config.get("cst1808_devices", []):
                self.add_cst1808_device(dev_cfg.get("addr", "20"), dev_cfg.get("channel_names", [f"CH{i+1}" for i in range(4)]))
            # 加载电流传感器
            sensors_cfg = config.get("sensors", [])
            for cfg in sensors_cfg:
                addr = cfg.get("address", "02")
                names = cfg.get("channel_names", [tr("sensor.default_ch_name", n=i+1) for i in range(8)])
                materials = cfg.get("channel_materials", [DEFAULT_MATERIAL] * 8)
                params = cfg.get("channel_params", [MATERIALS[DEFAULT_MATERIAL].copy() for _ in range(8)])
                alloy = cfg.get("alloy_components", [[] for _ in range(8)])
                self.add_sensor_tab(addr, names, materials, params, alloy)
            # 设置当前索引
            if self.cst4816_devices:
                self.cst4816_current_index = 0
                self.cst4816_tab.setCurrentIndex(0)
            if self.cst1808_devices:
                self.cst1808_current_index = 0
                self.cst1808_tab.setCurrentIndex(0)
            if self.sensors:
                self.current_sensor_index = 0
                self.sensor_tab.setCurrentIndex(0)
            self.log_message(tr("log.config_loaded", path=cfg_path))
            # Rebuild static widget texts with the loaded language, then
            # refresh chart labels and font sizes.
            self._rebuild_ui_texts()
            QTimer.singleShot(0, self._refresh_chart_fonts)
            return True
        except Exception as e:
            self.log_message(tr("log.config_load_fail", err=e))
            return False


    def init_ui(self):
        central_widget = QWidget()
        central_widget.setObjectName("centralRoot")
        self.setCentralWidget(central_widget)
        root = QVBoxLayout(central_widget)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        root.addWidget(self._build_header())

        self.main_stack = QStackedWidget()
        self.main_stack.setObjectName("mainStack")
        self.main_stack.addWidget(self._build_monitor_page())
        self.main_stack.addWidget(self._build_log_page())
        self.main_stack.addWidget(self._build_settings_page())
        root.addWidget(self.main_stack, 1)

        self.nav_tabs.blockSignals(True)
        self.nav_tabs.setCurrentIndex(0)
        self.nav_tabs.blockSignals(False)
        self._build_status_bar()
        self._apply_theme()
        QTimer.singleShot(100, self._apply_native_chrome)

    def _build_status_bar(self):
        """底部状态栏：模式 / 连接 / 定位 / 时钟。"""
        sb = QStatusBar()
        sb.setObjectName("appStatusBar")
        sb.setSizeGripEnabled(True)
        self.setStatusBar(sb)

        self.sb_mode = QLabel(tr("sb.demo_mode") if self.demo_mode else tr("sb.serial_mode"))
        self.sb_mode.setObjectName("sbItem")
        self.sb_conn = QLabel(tr("status.disconnected"))
        self.sb_conn.setObjectName("sbItem")
        self.sb_fix = QLabel(tr("sb.fix_none"))
        self.sb_fix.setObjectName("sbItem")
        self.sb_page = QLabel(tr("nav.monitor"))
        self.sb_page.setObjectName("sbItem")
        self.sb_clock = QLabel("--:--:--")
        self.sb_clock.setObjectName("sbClock")
        self.sb_org = QLabel(tr("app.org"))
        self.sb_org.setObjectName("sbOrg")

        for w in (self.sb_mode, self.sb_conn, self.sb_fix, self.sb_page):
            sb.addWidget(w)
        # 状态栏右侧固定区：时间在左、单位名称在右
        sb.addPermanentWidget(self.sb_org)
        sb.addPermanentWidget(self.sb_clock)

        self._status_clock_timer = QTimer(self)
        self._status_clock_timer.timeout.connect(self._tick_status_clock)
        self._status_clock_timer.start(1000)
        self._tick_status_clock()
        self._refresh_status_bar()

    def _tick_status_clock(self):
        if hasattr(self, "sb_clock"):
            self.sb_clock.setText(datetime.now().strftime("%Y-%m-%d %H:%M:%S"))

    def _refresh_status_bar(self):
        if not hasattr(self, "sb_conn"):
            return
        if getattr(self, "running", False):
            self.sb_conn.setText(tr("status.demo_connected") if self.demo_mode else tr("status.connected"))
            self.sb_conn.setProperty("state", "on")
        else:
            self.sb_conn.setText(tr("status.disconnected"))
            self.sb_conn.setProperty("state", "off")
        self._refresh_btn_style(self.sb_conn)
        if hasattr(self, "sb_mode"):
            self.sb_mode.setText(tr("sb.demo_mode") if self.demo_mode else tr("sb.serial_mode"))
        pages = (tr("nav.monitor"), tr("nav.log"), tr("nav.settings"))
        idx = self.nav_tabs.currentIndex() if hasattr(self, "nav_tabs") else 0
        if hasattr(self, "sb_page") and 0 <= idx < len(pages):
            self.sb_page.setText(pages[idx])

    def _apply_native_chrome(self):
        """同步系统标题栏配色。"""
        apply_windows_titlebar_theme(
            self,
            caption_hex=THEME["header_from"],
            text_hex="#FFFFFF",
            border_hex=THEME["header_edge"],
        )

    def _build_monitor_page(self):
        page = QWidget()
        body_layout = QHBoxLayout(page)
        # 左边距收紧；上下边距左右共用，保证左右卡片顶边对齐
        body_layout.setContentsMargins(6, 8, 8, 8)
        body_layout.setSpacing(8)

        left_wrap = QWidget()
        left_wrap.setObjectName("leftSideWrap")
        left_wrap.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
        left_wrap_lay = QHBoxLayout(left_wrap)
        left_wrap_lay.setContentsMargins(0, 0, 0, 0)
        left_wrap_lay.setSpacing(0)
        self.left_wrap = left_wrap
        self._left_panel_collapsed = False
        self._left_expanded_sizes = None

        left_panel = QScrollArea()
        left_panel.setObjectName("sideScroll")
        left_panel.setWidgetResizable(True)
        left_panel.setFrameShape(QFrame.NoFrame)
        left_panel.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        left_panel.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        left_panel.setMinimumWidth(360)
        # 左侧面板宽度可由分隔条调节
        left_panel.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
        self.left_panel = left_panel
        left_content = QWidget()
        left_content.setObjectName("sidePanel")
        left_content.setMinimumWidth(340)
        left_layout = QVBoxLayout(left_content)
        left_layout.setSpacing(10)
        # 顶边距为 0，与右侧图表卡片顶边对齐；左边距尽量贴边
        left_layout.setContentsMargins(0, 0, 6, 6)

        self.side_collapse_btn = QToolButton()
        self.side_collapse_btn.setObjectName("sideCollapseBtn")
        self.side_collapse_btn.setCursor(Qt.PointingHandCursor)
        self.side_collapse_btn.setFocusPolicy(Qt.NoFocus)
        self.side_collapse_btn.setToolTip(tr("btn.collapse_tip"))
        self.side_collapse_btn.setIcon(app_icon("mdi.chevron-left", color=THEME["primary"]))
        self.side_collapse_btn.setIconSize(QSize(18, 18))
        self.side_collapse_btn.setFixedSize(24, 24)
        self.side_collapse_btn.clicked.connect(lambda: self._set_left_panel_collapsed(True))

        control_group = self._make_group(
            tr("conn.title"), "mdi.serial-port", header_extra=self.side_collapse_btn
        )
        control_layout = QFormLayout()
        control_layout.setSpacing(8)
        control_layout.setContentsMargins(10, 8, 10, 10)
        control_layout.setLabelAlignment(Qt.AlignRight)
        self.port_combo = QComboBox()
        self.refresh_ports()
        control_layout.addRow(tr("conn.port"), self.port_combo)
        self.baud_combo = QComboBox()
        self.baud_combo.addItems(['2400', '4800', '9600', '19200', '38400', '57600', '115200'])
        self.baud_combo.setCurrentText('115200')
        control_layout.addRow(tr("conn.baud"), self.baud_combo)
        self.parity_combo = QComboBox()
        self.parity_combo.addItems([tr('conn.parity_none'), tr('conn.parity_odd'), tr('conn.parity_even')])
        control_layout.addRow(tr("conn.parity"), self.parity_combo)
        for _cb in (self.port_combo, self.baud_combo, self.parity_combo):
            _cb.setFixedHeight(FORM_CTRL_HEIGHT)
        self.connect_btn = self._make_serial_btn(
            tr("conn.btn_connect"), "mdi.lan-connect", "serialConnectBtn", self.connect_device, icon_color="white"
        )
        self.disconnect_btn = self._make_serial_btn(
            tr("conn.btn_disconnect"), "mdi.lan-disconnect", "serialDisconnectBtn", self.disconnect_device, icon_color="white"
        )
        self.conn_sim_btn = self._make_serial_btn(
            tr("conn.btn_simulate"), "mdi.play-outline", "serialConnectBtn",
            self._on_sim_start_clicked, icon_color="white"
        )
        self.conn_sim_stop_btn = self._make_serial_btn(
            tr("conn.btn_stop_sim"), "mdi.stop-circle-outline", "serialDisconnectBtn",
            self._on_sim_stop_clicked, icon_color="white"
        )
        self.refresh_btn = self._make_serial_btn(
            tr("conn.btn_refresh"), "mdi.refresh", "serialRefreshBtn", self.refresh_ports, icon_color=THEME["primary"]
        )
        # Default state: idle, not connected, not simulating
        # connect=visible+enabled, simulate=visible+enabled, refresh=visible
        # disconnect=hidden, stop_sim=hidden
        self.disconnect_btn.setVisible(False)
        self.conn_sim_stop_btn.setVisible(False)
        btn_layout = QHBoxLayout()
        btn_layout.setSpacing(6)
        btn_layout.addWidget(self.connect_btn, 1)
        btn_layout.addWidget(self.disconnect_btn, 1)
        btn_layout.addWidget(self.conn_sim_btn, 1)
        btn_layout.addWidget(self.conn_sim_stop_btn, 1)
        btn_layout.addWidget(self.refresh_btn, 1)
        control_layout.addRow(btn_layout)
        control_group.content.setLayout(control_layout)
        left_layout.addWidget(control_group)

        # 设备状态与当前位置合用一张卡片
        info_card = QFrame()
        info_card.setObjectName("sectionCard")
        info_card.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        info_outer = QVBoxLayout(info_card)
        info_outer.setContentsMargins(0, 0, 0, 0)
        info_outer.setSpacing(0)

        info_head = QFrame()
        info_head.setObjectName("sectionHead")
        info_head.setFixedHeight(30)
        info_head_lay = QHBoxLayout(info_head)
        info_head_lay.setContentsMargins(0, 0, 0, 0)
        info_head_lay.setSpacing(0)

        self.info_tab_bar = QFrame()
        self.info_tab_bar.setObjectName("infoSegBar")
        self.info_tab_bar.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        info_seg_lay = QHBoxLayout(self.info_tab_bar)
        info_seg_lay.setContentsMargins(0, 0, 0, 0)
        info_seg_lay.setSpacing(0)
        self.info_tab_group = QButtonGroup(self)
        self.info_tab_group.setExclusive(True)
        self._info_seg_btns = []
        self._info_seg_icons = []
        self._info_seg_icon_lbls = []
        info_seg_items = [
            ("mdi.access-point-network", tr("info.device_status")),
            ("mdi.map-marker-radius", tr("info.location")),
        ]
        for i, (ico, text) in enumerate(info_seg_items):
            btn = QPushButton()
            btn.setObjectName("infoSegBtn")
            btn.setCheckable(True)
            btn.setAutoExclusive(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
            btn.setMinimumHeight(0)
            btn.setMinimumWidth(0)
            btn.setFocusPolicy(Qt.NoFocus)
            inner = QHBoxLayout(btn)
            inner.setContentsMargins(6, 0, 6, 0)
            inner.setSpacing(4)
            inner.addStretch(1)
            icon_lbl = QLabel()
            icon_lbl.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            icon_lbl.setPixmap(app_pixmap(ico, 13, color=THEME["primary"] if i == 0 else THEME["text_muted"]))
            icon_lbl.setFixedSize(13, 13)
            text_lbl = QLabel(text)
            text_lbl.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            text_lbl.setAlignment(Qt.AlignVCenter | Qt.AlignLeft)
            inner.addWidget(icon_lbl, 0, Qt.AlignVCenter)
            inner.addWidget(text_lbl, 0, Qt.AlignVCenter)
            inner.addStretch(1)
            self.info_tab_group.addButton(btn, i)
            info_seg_lay.addWidget(btn, 1)
            self._info_seg_btns.append(btn)
            self._info_seg_icons.append(ico)
            self._info_seg_icon_lbls.append(icon_lbl)
        self._info_seg_btns[0].setChecked(True)
        info_head_lay.addWidget(self.info_tab_bar, 1)
        info_outer.addWidget(info_head)

        self.info_stack = QStackedWidget()
        self.info_stack.setObjectName("infoStack")

        # 设备状态页
        status_page = QWidget()
        status_page.setObjectName("infoStatusPage")
        status_layout = QGridLayout(status_page)
        status_layout.setContentsMargins(6, 6, 6, 6)
        status_layout.setHorizontalSpacing(5)
        status_layout.setVerticalSpacing(5)
        self.status_labels = {}
        status_items = [
            (tr("chip.conn"), "status_conn", tr("status.disconnected")),
            (tr("chip.fix"), "status_fix", tr("status.fix_invalid")),
            (tr("chip.gps_fix"), "status_gps", "0"),
            (tr("chip.gps_visible"), "status_gpsv", "0"),
            (tr("chip.bd_fix"), "status_bd", "0"),
            (tr("chip.bd_visible"), "status_bdv", "0"),
        ]
        for i, (text, key, default) in enumerate(status_items):
            chip = self._make_stat_chip(text, default, key)
            status_layout.addWidget(chip, i // 2, i % 2)
        self.info_stack.addWidget(status_page)

        # 当前位置页
        loc_page = QWidget()
        loc_page.setObjectName("infoLocationPage")
        loc_body = QFrame(loc_page)
        loc_body.setObjectName("locationBody")
        loc_body.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        loc_page_lay = QVBoxLayout(loc_page)
        loc_page_lay.setContentsMargins(0, 0, 0, 0)
        loc_page_lay.setSpacing(0)
        loc_page_lay.addWidget(loc_body)
        loc_outer = QHBoxLayout(loc_body)
        loc_outer.setContentsMargins(14, 10, 8, 8)
        loc_outer.setSpacing(6)

        form_wrap = QWidget()
        form_wrap.setObjectName("locationForm")
        form_wrap.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        data_layout = QVBoxLayout(form_wrap)
        data_layout.setContentsMargins(0, 2, 0, 2)
        data_layout.setSpacing(0)
        self.data_labels = {}
        data_items = [
            (tr("loc.time"), "data_time", tr("loc.placeholder")),
            (tr("loc.lon"), "data_lon", tr("loc.placeholder")),
            (tr("loc.lat"), "data_lat", tr("loc.placeholder")),
            (tr("loc.alt"), "data_alt", tr("loc.placeholder")),
            (tr("loc.speed"), "data_speed", tr("loc.placeholder")),
            (tr("loc.course"), "data_course", tr("loc.placeholder")),
        ]
        data_layout.addStretch(1)
        for i, (text, key, default) in enumerate(data_items):
            row = QWidget()
            row.setObjectName("locationRow")
            row_lay = QHBoxLayout(row)
            row_lay.setContentsMargins(4, 5, 4, 5)
            row_lay.setSpacing(10)
            key_lbl = QLabel(text)
            key_lbl.setObjectName("locationKey")
            key_lbl.setFixedWidth(52)
            val = QLabel(default)
            val.setObjectName("dataValue")
            val.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            val.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
            row_lay.addWidget(key_lbl, 0, Qt.AlignVCenter)
            row_lay.addWidget(val, 1, Qt.AlignVCenter)
            data_layout.addWidget(row)
            if i < len(data_items) - 1:
                data_layout.addStretch(1)
            self.data_labels[key] = val
        data_layout.addStretch(1)
        loc_outer.addWidget(form_wrap, 1)

        decor = QLabel()
        decor.setObjectName("locationDecor")
        decor.setPixmap(app_pixmap("mdi.map-outline", 108, color="#93C5FD"))
        decor.setAlignment(Qt.AlignRight | Qt.AlignBottom)
        decor.setFixedSize(118, 118)
        decor.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        decor_fx = QGraphicsOpacityEffect(decor)
        decor_fx.setOpacity(0.22)
        decor.setGraphicsEffect(decor_fx)
        loc_outer.addWidget(decor, 0, Qt.AlignRight | Qt.AlignBottom)

        self.info_stack.addWidget(loc_page)
        self.info_tab_group.idClicked.connect(self._on_info_seg_clicked)
        info_outer.addWidget(self.info_stack)
        left_layout.addWidget(info_card)

        # 设备切换区
        device_card = QFrame()
        device_card.setObjectName("sectionCard")
        device_outer = QVBoxLayout(device_card)
        device_outer.setContentsMargins(0, 0, 0, 0)
        device_outer.setSpacing(0)

        device_head = QFrame()
        device_head.setObjectName("sectionHead")
        device_head.setFixedHeight(30)
        device_head_lay = QHBoxLayout(device_head)
        device_head_lay.setContentsMargins(0, 0, 0, 0)
        device_head_lay.setSpacing(0)

        # 设备类型切换按钮
        self.device_tab_bar = QFrame()
        self.device_tab_bar.setObjectName("deviceSegBar")
        self.device_tab_bar.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        seg_lay = QHBoxLayout(self.device_tab_bar)
        seg_lay.setContentsMargins(0, 0, 0, 0)
        seg_lay.setSpacing(0)
        self.device_tab_group = QButtonGroup(self)
        self.device_tab_group.setExclusive(True)
        self._device_seg_btns = []
        self._device_seg_icons = []
        self._device_seg_icon_lbls = []
        seg_items = [
            ("mdi.chart-timeline-variant", tr("dev.cst4816_tab")),
            ("mdi.flash", tr("dev.cst1808_tab")),
            ("mdi.current-ac", tr("dev.current_tab")),
        ]
        for i, (ico, text) in enumerate(seg_items):
            btn = QPushButton()
            btn.setObjectName("deviceSegBtn")
            btn.setCheckable(True)
            btn.setAutoExclusive(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
            btn.setMinimumHeight(0)
            btn.setMinimumWidth(0)
            btn.setFocusPolicy(Qt.NoFocus)
            inner = QHBoxLayout(btn)
            inner.setContentsMargins(6, 0, 6, 0)
            inner.setSpacing(4)
            inner.addStretch(1)
            icon_lbl = QLabel()
            icon_lbl.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            icon_lbl.setPixmap(app_pixmap(ico, 13, color=THEME["primary"] if i == 0 else THEME["text_muted"]))
            icon_lbl.setFixedSize(13, 13)
            text_lbl = QLabel(text)
            text_lbl.setObjectName("deviceSegBtnText")
            text_lbl.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            text_lbl.setAlignment(Qt.AlignVCenter | Qt.AlignLeft)
            inner.addWidget(icon_lbl, 0, Qt.AlignVCenter)
            inner.addWidget(text_lbl, 0, Qt.AlignVCenter)
            inner.addStretch(1)
            self.device_tab_group.addButton(btn, i)
            seg_lay.addWidget(btn, 1)
            self._device_seg_btns.append(btn)
            self._device_seg_icons.append(ico)
            self._device_seg_icon_lbls.append(icon_lbl)
        self._device_seg_btns[0].setChecked(True)
        # 保留按索引切换的写法
        self.device_tab_bar.setCurrentIndex = self._set_device_tab_index
        device_head_lay.addWidget(self.device_tab_bar, 1)
        device_outer.addWidget(device_head)

        self.device_stack = QStackedWidget()
        self.device_stack.setObjectName("deviceStack")

        cst4816_page = QWidget()
        cst4816_layout = QVBoxLayout(cst4816_page)
        cst4816_layout.setContentsMargins(8, 6, 8, 6)
        cst4816_layout.setSpacing(4)
        cst4816_top = QHBoxLayout()
        tip4816 = QLabel(tr("dev.cst4816_tip"))
        tip4816.setObjectName("mutedLabel")
        cst4816_top.addWidget(tip4816)
        cst4816_top.addStretch()
        cst4816_top.addWidget(self._make_add_btn(lambda: self.add_cst4816_device("10"), label=tr("btn.add")))
        cst4816_layout.addLayout(cst4816_top)
        self.cst4816_tab = QTabWidget()
        self.cst4816_tab.setObjectName("deviceSubTabs")
        self.cst4816_tab.setDocumentMode(True)
        self.cst4816_tab.setTabsClosable(True)
        self.cst4816_tab.setMovable(True)
        self.cst4816_tab.tabCloseRequested.connect(self.close_cst4816_tab)
        self.cst4816_tab.currentChanged.connect(self.on_cst4816_tab_changed)
        cst4816_layout.addWidget(self.cst4816_tab)
        self.device_stack.addWidget(cst4816_page)

        cst1808_page = QWidget()
        cst1808_layout = QVBoxLayout(cst1808_page)
        cst1808_layout.setContentsMargins(8, 6, 8, 6)
        cst1808_layout.setSpacing(4)
        cst1808_top = QHBoxLayout()
        tip1808 = QLabel(tr("dev.cst1808_tip"))
        tip1808.setObjectName("mutedLabel")
        cst1808_top.addWidget(tip1808)
        cst1808_top.addStretch()
        cst1808_top.addWidget(self._make_add_btn(lambda: self.add_cst1808_device("20"), label=tr("btn.add")))
        cst1808_layout.addLayout(cst1808_top)
        self.cst1808_tab = QTabWidget()
        self.cst1808_tab.setObjectName("deviceSubTabs")
        self.cst1808_tab.setDocumentMode(True)
        self.cst1808_tab.setTabsClosable(True)
        self.cst1808_tab.setMovable(True)
        self.cst1808_tab.tabCloseRequested.connect(self.close_cst1808_tab)
        self.cst1808_tab.currentChanged.connect(self.on_cst1808_tab_changed)
        cst1808_layout.addWidget(self.cst1808_tab)
        self.device_stack.addWidget(cst1808_page)

        sensor_page = QWidget()
        sensor_layout = QVBoxLayout(sensor_page)
        sensor_layout.setContentsMargins(8, 6, 8, 6)
        sensor_layout.setSpacing(4)
        top_bar = QHBoxLayout()
        tip_sensor = QLabel(tr("dev.sensor_tip"))
        tip_sensor.setObjectName("mutedLabel")
        top_bar.addWidget(tip_sensor)
        top_bar.addStretch()
        top_bar.addWidget(self._make_add_btn(self.on_add_sensor_clicked, label=tr("btn.add")))
        sensor_layout.addLayout(top_bar)
        self.sensor_tab = QTabWidget()
        self.sensor_tab.setObjectName("deviceSubTabs")
        self.sensor_tab.setDocumentMode(True)
        self.sensor_tab.setTabsClosable(True)
        self.sensor_tab.setMovable(True)
        self.sensor_tab.tabCloseRequested.connect(self.close_sensor_tab)
        self.sensor_tab.currentChanged.connect(self.on_tab_changed)
        sensor_layout.addWidget(self.sensor_tab)
        self.device_stack.addWidget(sensor_page)

        self.device_tab_group.idClicked.connect(self._on_device_seg_clicked)
        device_outer.addWidget(self.device_stack, 1)
        left_layout.addWidget(device_card, 1)
        left_panel.setWidget(left_content)

        # 收起后仅保留向右展开箭头条
        collapse_rail = QFrame()
        collapse_rail.setObjectName("sideCollapseRail")
        collapse_rail.setFixedWidth(LEFT_PANEL_COLLAPSED_W)
        collapse_rail.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Expanding)
        collapse_rail.hide()
        rail_lay = QVBoxLayout(collapse_rail)
        rail_lay.setContentsMargins(2, 8, 2, 8)
        rail_lay.setSpacing(0)
        self.side_expand_btn = QToolButton()
        self.side_expand_btn.setObjectName("sideExpandBtn")
        self.side_expand_btn.setCursor(Qt.PointingHandCursor)
        self.side_expand_btn.setFocusPolicy(Qt.NoFocus)
        self.side_expand_btn.setToolTip(tr("btn.expand_tip"))
        self.side_expand_btn.setIcon(app_icon("mdi.chevron-right", color=THEME["primary"]))
        self.side_expand_btn.setIconSize(QSize(20, 20))
        self.side_expand_btn.setFixedSize(28, 28)
        self.side_expand_btn.clicked.connect(lambda: self._set_left_panel_collapsed(False))
        rail_lay.addWidget(self.side_expand_btn, 0, Qt.AlignHCenter | Qt.AlignTop)
        rail_lay.addStretch(1)
        self.side_collapse_rail = collapse_rail

        left_wrap_lay.addWidget(left_panel, 1)
        left_wrap_lay.addWidget(collapse_rail, 0)

        right_panel = QWidget()
        right_panel.setObjectName("chartArea")
        right_panel.setMinimumHeight(CHART_AREA_MIN_HEIGHT)
        right_panel.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.MinimumExpanding)
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(0)

        self.map_canvas = MapCanvas()
        self.toolbar_map = IconifyNavToolbar(self.map_canvas, self)
        self.chart_current = LineChartCanvas(self, title=tr("chart.current_title"), ylabel=tr("chart.ylabel_current"))
        self.toolbar_current = IconifyNavToolbar(self.chart_current, self)
        self.chart_cst4816 = LineChartCanvas(self, title=tr("chart.cst4816_title"), ylabel="μm/a")
        self.toolbar_cst4816 = IconifyNavToolbar(self.chart_cst4816, self)
        self.chart_cst1808_combined = LineChartCanvas(self, title=tr("chart.cst1808_title"), ylabel=tr("chart.ylabel_rate_aging"))
        self.toolbar_cst1808 = IconifyNavToolbar(self.chart_cst1808_combined, self)
        self.chart_temp = LineChartCanvas(self, title=tr("chart.temp_title"), ylabel=tr("chart.ylabel_temp"))
        self.toolbar_temp = IconifyNavToolbar(self.chart_temp, self)
        self.chart_hum = LineChartCanvas(self, title=tr("chart.hum_title"), ylabel=tr("chart.ylabel_hum"))
        self.toolbar_hum = IconifyNavToolbar(self.chart_hum, self)
        self.chart_salt = LineChartCanvas(self, title=tr("chart.salt_title"), ylabel=tr("chart.ylabel_salt"))
        self.toolbar_salt = IconifyNavToolbar(self.chart_salt, self)
        self.chart_uv = LineChartCanvas(self, title=tr("chart.uv_title"), ylabel=tr("chart.ylabel_uv"))
        self.toolbar_uv = IconifyNavToolbar(self.chart_uv, self)

        self.chart_temp.set_channel_names([tr("ch.temperature")])
        self.chart_hum.set_channel_names([tr("ch.humidity")])
        self.chart_salt.set_channel_names([tr("ch.salt")])
        self.chart_uv.set_channel_names([tr("ch.uv")])

        self._chart_cards = []
        self._maximized_chart_card = None
        self._chart_layout_backup = None

        row1 = QSplitter(Qt.Horizontal)
        row1.setObjectName("chartSplitter")
        row1.setChildrenCollapsible(True)
        row1.setMinimumHeight(200)
        row1.addWidget(self._make_chart_widget(self.map_canvas, self.toolbar_map, tr("chart.map_title"), "mdi.earth"))
        row1.addWidget(self._make_chart_widget(self.chart_current, self.toolbar_current, tr("chart.current_title").split(" (")[0], "mdi.sine-wave"))
        row1.addWidget(self._make_chart_widget(self.chart_cst4816, self.toolbar_cst4816, "CST4816 ER", "mdi.chart-line"))
        row1.addWidget(self._make_chart_widget(self.chart_cst1808_combined, self.toolbar_cst1808, "CST1808", "mdi.chart-bell-curve-cumulative"))
        for i in range(4):
            row1.setStretchFactor(i, 1)
        self.chart_row1 = row1

        row2 = QSplitter(Qt.Horizontal)
        row2.setObjectName("chartSplitter")
        row2.setChildrenCollapsible(True)
        row2.setMinimumHeight(200)
        row2.addWidget(self._make_chart_widget(self.chart_temp, self.toolbar_temp, tr("chart.temp_title"), "mdi.thermometer"))
        row2.addWidget(self._make_chart_widget(self.chart_hum, self.toolbar_hum, tr("chart.hum_title"), "mdi.water-percent"))
        row2.addWidget(self._make_chart_widget(self.chart_salt, self.toolbar_salt, tr("chart.salt_title"), "mdi.waves"))
        row2.addWidget(self._make_chart_widget(self.chart_uv, self.toolbar_uv, tr("chart.uv_title"), "mdi.white-balance-sunny"))
        for i in range(4):
            row2.setStretchFactor(i, 1)
        self.chart_row2 = row2

        total_splitter = QSplitter(Qt.Vertical)
        total_splitter.setObjectName("chartVSplitter")
        total_splitter.setChildrenCollapsible(True)
        total_splitter.setMinimumHeight(CHART_AREA_MIN_HEIGHT - 8)
        total_splitter.addWidget(row1)
        total_splitter.addWidget(row2)
        total_splitter.setStretchFactor(0, 1)
        total_splitter.setStretchFactor(1, 1)
        self.chart_v_splitter = total_splitter
        right_layout.addWidget(total_splitter)

        # 右侧图表放入滚动区，窗口变矮时可滚动查看
        right_scroll = QScrollArea()
        right_scroll.setObjectName("chartScroll")
        right_scroll.setWidgetResizable(True)
        right_scroll.setFrameShape(QFrame.NoFrame)
        right_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        right_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        right_scroll.setMinimumHeight(0)
        right_scroll.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        right_scroll.setWidget(right_panel)
        self.chart_scroll = right_scroll

        main_splitter = QSplitter(Qt.Horizontal)
        main_splitter.setObjectName("mainSplitter")
        main_splitter.setChildrenCollapsible(False)
        main_splitter.setHandleWidth(8)
        main_splitter.addWidget(left_wrap)
        main_splitter.addWidget(right_scroll)
        # 左右分栏初始比例
        main_splitter.setStretchFactor(0, 0)
        main_splitter.setStretchFactor(1, 1)
        main_splitter.setSizes([LEFT_PANEL_DEFAULT_W, 1280])
        self.main_splitter = main_splitter
        body_layout.addWidget(main_splitter)
        return page

    def _build_log_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        head = QHBoxLayout()
        title = QLabel(tr("log.title"))
        title.setObjectName("pageTitle")
        head.addWidget(title)
        head.addStretch()
        clear_log_btn = self._make_btn(tr("log.btn_clear"), "mdi.delete-outline", "ghostBtn",
                                       lambda: self.log_text.clear())
        head.addWidget(clear_log_btn)
        layout.addLayout(head)

        card = QFrame()
        card.setObjectName("pageCard")
        card_lay = QVBoxLayout(card)
        card_lay.setContentsMargins(12, 12, 12, 12)
        self.log_text = QTextEdit()
        self.log_text.setObjectName("logView")
        self.log_text.setReadOnly(True)
        self.log_text.setLineWrapMode(QTextEdit.NoWrap)
        card_lay.addWidget(self.log_text)
        layout.addWidget(card, 1)
        return page

    def _build_settings_page(self):
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(16, 16, 16, 16)
        outer.setSpacing(12)

        title = QLabel(tr("settings.title"))
        title.setObjectName("pageTitle")
        outer.addWidget(title)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setObjectName("sideScroll")
        scroll.setFrameShape(QFrame.NoFrame)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setSpacing(14)
        layout.setContentsMargins(4, 4, 4, 4)

        font_group = self._make_group(tr("settings.font_group"), "mdi.format-size")
        font_lay = QVBoxLayout()
        font_lay.setContentsMargins(10, 8, 10, 10)
        tip = QLabel(tr("settings.font_tip"))
        tip.setObjectName("mutedLabel")
        tip.setWordWrap(True)
        font_lay.addWidget(tip)
        row = QHBoxLayout()
        row.setSpacing(10)
        self.font_size_group = QButtonGroup(self)
        for px in ALLOWED_UI_FONT_PX:
            btn = QRadioButton(tr("settings.font_btn", px=px))
            btn.setObjectName("fontRadio")
            self.font_size_group.addButton(btn, px)
            if px == self.ui_font_px:
                btn.setChecked(True)
            row.addWidget(btn)
        row.addStretch()
        try:
            self.font_size_group.idClicked.connect(self._on_font_size_changed)
        except AttributeError:
            self.font_size_group.buttonClicked.connect(
                lambda b: self._on_font_size_changed(self.font_size_group.id(b))
            )
        font_lay.addLayout(row)
        font_group.content.setLayout(font_lay)
        layout.addWidget(font_group)

        save_group = self._make_group(tr("settings.save_group"), "mdi.content-save-outline")
        save_layout = QHBoxLayout()
        save_layout.setContentsMargins(10, 8, 10, 10)
        save_layout.setSpacing(8)
        save_layout.addWidget(QLabel(tr("settings.save_interval_label")))
        self.save_interval_edit = QLineEdit(str(self.default_save_interval))
        self.save_interval_edit.setValidator(QIntValidator(1, 3600))
        self.save_interval_edit.setMaximumWidth(80)
        self.save_status_label = QLabel(tr("settings.save_status_idle"))
        self.save_status_label.setObjectName("mutedLabel")
        self.apply_interval_btn = self._make_btn(tr("settings.save_btn_apply"), "mdi.check", "ghostBtn", self.apply_save_interval)
        save_layout.addWidget(self.save_interval_edit)
        save_layout.addWidget(self.apply_interval_btn)
        save_layout.addWidget(self.save_status_label)
        save_layout.addStretch()
        save_group.content.setLayout(save_layout)
        layout.addWidget(save_group)

        action_group = self._make_group(tr("settings.action_group"), "mdi.toolbox-outline")
        action_grid = QGridLayout()
        action_grid.setContentsMargins(10, 8, 10, 10)
        action_grid.setSpacing(8)
        self.export_btn = self._tool_btn(tr("settings.btn_export"), "mdi.file-export-outline", self.export_all_csv)
        self.clear_btn = self._tool_btn(tr("settings.btn_clear_trail"), "mdi.broom", self.clear_trail)
        self.reset_view_btn = self._tool_btn(tr("settings.btn_reset_view"), "mdi.arrow-expand-all", self.reset_map_view)
        self.reload_btn = self._tool_btn(tr("settings.btn_reload"), "mdi.history", self.load_from_files)
        self.save_cfg_btn = self._tool_btn(tr("settings.btn_save_cfg"), "mdi.cog-outline", self.save_config)
        buttons = [
            self.export_btn, self.clear_btn, self.reset_view_btn,
            self.reload_btn, self.save_cfg_btn
        ]
        for i, b in enumerate(buttons):
            action_grid.addWidget(b, i // 3, i % 3)
        action_group.content.setLayout(action_grid)
        layout.addWidget(action_group)

        runmode_group = self._make_group(tr("settings.runmode_group"), "mdi.play-circle-outline")
        runmode_lay = QVBoxLayout()
        runmode_lay.setContentsMargins(10, 8, 10, 10)
        runmode_lay.setSpacing(8)
        runmode_tip = QLabel(tr("settings.runmode_tip"))
        runmode_tip.setObjectName("mutedLabel")
        runmode_tip.setWordWrap(True)
        runmode_lay.addWidget(runmode_tip)
        runmode_row = QHBoxLayout()
        runmode_row.setSpacing(10)
        self.runmode_btn_group = QButtonGroup(self)
        self._runmode_sim_btn = QRadioButton(tr("settings.runmode_sim"))
        self._runmode_sim_btn.setObjectName("fontRadio")
        self._runmode_live_btn = QRadioButton(tr("settings.runmode_live"))
        self._runmode_live_btn.setObjectName("fontRadio")
        self.runmode_btn_group.addButton(self._runmode_sim_btn, 0)
        self.runmode_btn_group.addButton(self._runmode_live_btn, 1)
        if getattr(self, "demo_mode", False):
            self._runmode_sim_btn.setChecked(True)
        else:
            self._runmode_live_btn.setChecked(True)
        runmode_row.addWidget(self._runmode_sim_btn)
        runmode_row.addWidget(self._runmode_live_btn)
        runmode_row.addStretch()
        try:
            self.runmode_btn_group.idClicked.connect(self._on_runmode_changed)
        except AttributeError:
            self.runmode_btn_group.buttonClicked.connect(
                lambda b: self._on_runmode_changed(self.runmode_btn_group.id(b))
            )
        runmode_lay.addLayout(runmode_row)
        sim_ctrl_row = QHBoxLayout()
        sim_ctrl_row.setSpacing(8)
        self.sim_start_btn = self._make_btn(
            tr("settings.btn_start_sim"), "mdi.play-outline", "serialConnectBtn",
            self._on_sim_start_clicked, icon_color="white"
        )
        self.sim_stop_btn = self._make_btn(
            tr("settings.btn_stop_sim"), "mdi.stop-circle-outline", "serialDisconnectBtn",
            self._on_sim_stop_clicked, icon_color="white"
        )
        self.sim_status_lbl = QLabel(tr("settings.sim_idle"))
        self.sim_status_lbl.setObjectName("mutedLabel")
        self.sim_stop_btn.setEnabled(False)
        sim_ctrl_row.addWidget(self.sim_start_btn)
        sim_ctrl_row.addWidget(self.sim_stop_btn)
        sim_ctrl_row.addWidget(self.sim_status_lbl)
        sim_ctrl_row.addStretch()
        runmode_lay.addLayout(sim_ctrl_row)
        runmode_group.content.setLayout(runmode_lay)
        layout.addWidget(runmode_group)

        lang_group = self._make_group(tr("settings.lang_group"), "mdi.translate")
        lang_lay = QVBoxLayout()
        lang_lay.setContentsMargins(10, 8, 10, 10)
        lang_lay.setSpacing(8)
        lang_tip = QLabel(tr("settings.lang_tip"))
        lang_tip.setObjectName("mutedLabel")
        lang_tip.setWordWrap(True)
        lang_lay.addWidget(lang_tip)
        lang_row = QHBoxLayout()
        lang_row.setSpacing(10)
        self.lang_btn_group = QButtonGroup(self)
        self._lang_zh_btn = QRadioButton(tr("settings.lang_zh"))
        self._lang_zh_btn.setObjectName("fontRadio")
        self._lang_en_btn = QRadioButton(tr("settings.lang_en"))
        self._lang_en_btn.setObjectName("fontRadio")
        self.lang_btn_group.addButton(self._lang_zh_btn, 0)
        self.lang_btn_group.addButton(self._lang_en_btn, 1)
        if _i18n.language() == "zh_CN":
            self._lang_zh_btn.setChecked(True)
        else:
            self._lang_en_btn.setChecked(True)
        lang_row.addWidget(self._lang_zh_btn)
        lang_row.addWidget(self._lang_en_btn)
        lang_row.addStretch()
        try:
            self.lang_btn_group.idClicked.connect(self._on_language_btn_clicked)
        except AttributeError:
            self.lang_btn_group.buttonClicked.connect(
                lambda b: self._on_language_btn_clicked(self.lang_btn_group.id(b))
            )
        lang_lay.addLayout(lang_row)
        lang_group.content.setLayout(lang_lay)
        layout.addWidget(lang_group)

        about = self._make_group(tr("settings.about_group"), "mdi.information-outline")
        about_lay = QVBoxLayout()
        about_lay.setContentsMargins(10, 8, 10, 10)
        about_name = QLabel(tr("app.name"))
        about_name.setObjectName("pageTitle")
        about_en = QLabel(tr("app.name_en"))
        about_en.setObjectName("mutedLabel")
        mode = QLabel(tr("settings.about_mode_demo") if self.demo_mode else tr("settings.about_mode_serial"))
        mode.setObjectName("mutedLabel")
        about_lay.addWidget(about_name)
        about_lay.addWidget(about_en)
        about_lay.addWidget(mode)
        about.content.setLayout(about_lay)
        layout.addWidget(about)

        layout.addStretch()
        scroll.setWidget(content)
        outer.addWidget(scroll, 1)
        return page

    def _on_language_btn_clicked(self, btn_id):
        code = "zh_CN" if btn_id == 0 else "en_US"
        _i18n.set_language(code)
        self.save_config()
        self._rebuild_ui_texts()

    def _rebuild_ui_texts(self):
        """Refresh all translatable texts in the live UI after a language switch."""
        # Update brand title based on current language
        if hasattr(self, "_brand_lbl"):
            if _i18n.language() == "zh_CN":
                # Chinese: Show Chinese name + subtitle
                self._brand_lbl.setText(f"{APP_NAME} {APP_SUBTITLE}")
            else:
                # English: Show English name only (no Chinese)
                self._brand_lbl.setText(APP_NAME_EN)
        
        if hasattr(self, "sb_mode"):
            self.sb_mode.setText(tr("sb.demo_mode") if self.demo_mode else tr("sb.serial_mode"))
        if hasattr(self, "sb_conn"):
            self._refresh_status_bar()
        if hasattr(self, "nav_tabs"):
            for idx, key in enumerate(("nav.monitor", "nav.log", "nav.settings")):
                self.nav_tabs.setTabText(idx, tr(key))
        if hasattr(self, "header_status"):
            st = self.header_status.property("state") or "off"
            if st == "on":
                self.header_status.setText(
                    tr("status.demo_monitoring") if self.demo_mode else tr("status.monitoring")
                )
            else:
                self.header_status.setText(tr("status.standby"))
        if hasattr(self, "main_stack"):
            self.main_stack.setCurrentIndex(self.nav_tabs.currentIndex())
        # Refresh addr_lbl widgets stored in device dicts
        for dev in getattr(self, 'cst4816_devices', []):
            lbl = dev.get('addr_lbl')
            if lbl is not None:
                lbl.setText(tr('dev.addr_label'))
        for dev in getattr(self, 'cst1808_devices', []):
            lbl = dev.get('addr_lbl')
            if lbl is not None:
                lbl.setText(tr('dev.addr_label'))
        for s in getattr(self, 'sensors', []):
            lbl = s.get('addr_lbl')
            if lbl is not None:
                lbl.setText(tr('dev.addr_label'))
        if hasattr(self, 'sim_start_btn'):
            self.sim_start_btn.setText(tr('settings.btn_start_sim'))
            self.sim_stop_btn.setText(tr('settings.btn_stop_sim'))
            running_sim = getattr(self, 'running', False) and getattr(self, 'demo_mode', False)
            self.sim_status_lbl.setText(
                tr('settings.sim_running') if running_sim else tr('settings.sim_idle')
            )
        if hasattr(self, '_runmode_sim_btn'):
            self._runmode_sim_btn.setText(tr('settings.runmode_sim'))
            self._runmode_live_btn.setText(tr('settings.runmode_live'))
        if hasattr(self, 'conn_sim_btn'):
            self.conn_sim_btn.setText(tr('conn.btn_simulate'))
            self.conn_sim_stop_btn.setText(tr('conn.btn_stop_sim'))
        # Brand labels are fixed English (APP_NAME_EN) — do not update on language switch.
        # Only the demo badge chip is translatable.
        if hasattr(self, '_demo_badge') and self._demo_badge is not None:
            self._demo_badge.setText(tr('status.demo_badge'))

    def _on_runmode_changed(self, btn_id):
        if getattr(self, "running", False):
            QMessageBox.warning(self, tr("dlg.warning"), tr("dlg.stop_before_switch"))
            if getattr(self, "demo_mode", False):
                self._runmode_sim_btn.setChecked(True)
            else:
                self._runmode_live_btn.setChecked(True)
            return
        sim = (btn_id == 0)
        self.demo_mode = sim
        if hasattr(self, "sim_start_btn"):
            self.sim_start_btn.setEnabled(sim)
        if hasattr(self, "conn_sim_btn"):
            # Re-evaluate full button state using the shared helper
            self._set_connect_btn_connected(getattr(self, 'running', False))
        if hasattr(self, "port_combo"):
            self.port_combo.setEnabled(True)
            self.baud_combo.setEnabled(True)
            self.parity_combo.setEnabled(True)
            if hasattr(self, "refresh_btn"):
                self.refresh_btn.setEnabled(True)
        self._refresh_status_bar()
        self.log_message(tr("log.sim_mode_on") if sim else tr("log.sim_mode_off"))

    def _on_sim_start_clicked(self):
        if getattr(self, "running", False):
            return
        if not getattr(self, "demo_mode", False):
            self._runmode_sim_btn.setChecked(True)
            self.demo_mode = True
        self._ensure_demo_devices()
        self.refresh_device_snapshot()
        self._seed_demo_history()
        self._set_connect_btn_connected(True)
        self.status_labels["status_conn"].setText(tr("status.demo_connected"))
        self.status_labels["status_conn"].setStyleSheet(f"color: {THEME['success']}; font-weight: 700;")
        self.running = True
        self.read_thread = threading.Thread(target=self.read_loop, daemon=True)
        self.read_thread.start()
        self.start_auto_save()
        if hasattr(self, "sim_start_btn"):
            self.sim_start_btn.setEnabled(False)
            self.sim_stop_btn.setEnabled(True)
            self.sim_status_lbl.setText(tr("settings.sim_running"))
        self.log_message(tr("log.sim_started_from_settings"))

    def _on_sim_stop_clicked(self):
        if not getattr(self, "running", False):
            return
        self.disconnect_device()
        if hasattr(self, "sim_start_btn"):
            self.sim_start_btn.setEnabled(True)
            self.sim_stop_btn.setEnabled(False)
            self.sim_status_lbl.setText(tr("settings.sim_idle"))
        self.log_message(tr("log.sim_stopped_from_settings"))

    def _on_font_size_changed(self, px):
        self._set_ui_font_size(px, persist=True, silent=False)

    def _set_ui_font_size(self, px, persist=True, silent=False):
        px = int(px)
        if px not in ALLOWED_UI_FONT_PX:
            px = DEFAULT_UI_FONT_PX
        self.ui_font_px = px
        self.font_metrics = compute_font_metrics(px)
        app = QApplication.instance()
        if app is not None:
            app_font = QFont("Segoe UI")
            app_font.setPixelSize(px)
            app.setFont(app_font)
        if hasattr(self, 'font_size_group'):
            btn = self.font_size_group.button(px)
            if btn and not btn.isChecked():
                btn.setChecked(True)
        self._apply_theme()
        if persist:
            self.save_config()
        if not silent:
            self.log_message(tr("log.font_changed", px=px))

    def _build_header(self):
        header = QFrame()
        header.setObjectName("appHeader")
        header.setMinimumHeight(76)
        header.setFixedHeight(76)
        layout = QHBoxLayout(header)
        layout.setContentsMargins(18, 10, 16, 10)
        layout.setSpacing(12)

        logo_wrap = QFrame()
        logo_wrap.setObjectName("logoBadge")
        logo_wrap.setFixedSize(48, 48)
        logo_lay = QHBoxLayout(logo_wrap)
        logo_lay.setContentsMargins(0, 0, 0, 0)
        logo_lay.setAlignment(Qt.AlignCenter)
        logo = QLabel()
        logo.setPixmap(app_pixmap('mdi.weather-partly-cloudy', ICON_LG + 4, color='#E0F2FE'))
        logo_lay.addWidget(logo)
        layout.addWidget(logo_wrap)

        titles = QVBoxLayout()
        titles.setSpacing(0)
        titles.setContentsMargins(0, 0, 0, 0)

        # 标题与状态标记
        title_row = QHBoxLayout()
        title_row.setSpacing(8)
        title_row.setContentsMargins(0, 0, 0, 0)
        self._brand_lbl = QLabel(APP_NAME_EN if _i18n.language() == "en_US" else f"{APP_NAME} {APP_SUBTITLE}")
        self._brand_lbl.setObjectName("brandTitle")
        self._brand_lbl.setWordWrap(False)
        self._brand_lbl.setAlignment(Qt.AlignVCenter | Qt.AlignLeft)
        
        # 英文标题过长时减小字号，以适应窄窗体
        if _i18n.language() == "en_US":
            brand_font = QFont()
            brand_font.setPixelSize(16)  # 英文模式：16px (相比中文的26px更小)
            brand_font.setWeight(QFont.Normal)
            self._brand_lbl.setFont(brand_font)
        
        title_row.addWidget(self._brand_lbl, 0, Qt.AlignVCenter)

        self.header_status = QLabel(tr("status.standby"))
        self.header_status.setObjectName("statusChip")
        self.header_status.setProperty("state", "off")
        self.header_status.setAlignment(Qt.AlignCenter)
        title_row.addWidget(self.header_status, 0, Qt.AlignVCenter)

        self._demo_badge = None
        if self.demo_mode:
            self._demo_badge = QLabel(tr("status.demo_badge"))
            self._demo_badge.setObjectName("demoChip")
            self._demo_badge.setAlignment(Qt.AlignCenter)
            title_row.addWidget(self._demo_badge, 0, Qt.AlignVCenter)

        title_row.addStretch()
        titles.addLayout(title_row)

        self._brand_sub = QLabel(APP_NAME_EN)
        self._brand_sub.setObjectName("brandSub")
        self._brand_sub.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self._brand_sub.setContentsMargins(0, 0, 0, 0)
        self._brand_sub.setVisible(True)
        titles.addWidget(self._brand_sub)
        layout.addLayout(titles, 1)

        # 右侧导航：包一层圆角容器更美观
        nav_wrap = QFrame()
        nav_wrap.setObjectName("navWrap")
        nav_lay = QHBoxLayout(nav_wrap)
        nav_lay.setContentsMargins(4, 4, 4, 4)
        nav_lay.setSpacing(0)
        self.nav_tabs = QTabBar()
        self.nav_tabs.setObjectName("headerTabs")
        self.nav_tabs.setDrawBase(False)
        self.nav_tabs.setExpanding(False)
        self.nav_tabs.setUsesScrollButtons(False)
        self.nav_tabs.setIconSize(QSize(ICON_SM, ICON_SM))
        self.nav_tabs.addTab(app_icon('mdi.monitor-dashboard', color='#BFDBFE'), tr("nav.monitor"))
        self.nav_tabs.addTab(app_icon('mdi.console', color='#BFDBFE'), tr("nav.log"))
        self.nav_tabs.addTab(app_icon('mdi.cog-outline', color='#BFDBFE'), tr("nav.settings"))
        self.nav_tabs.currentChanged.connect(self._on_nav_tab_changed)
        nav_lay.addWidget(self.nav_tabs)
        layout.addWidget(nav_wrap, 0, Qt.AlignRight | Qt.AlignVCenter)

        return header

    def _on_nav_tab_changed(self, index):
        if hasattr(self, 'main_stack'):
            self.main_stack.setCurrentIndex(index)
        # 离开监测页时暂停曲线刷新
        self._set_charts_paused(index != 0)
        self._refresh_status_bar()

    def _iter_plot_canvases(self):
        for name in (
            "map_canvas", "chart_current", "chart_cst4816", "chart_cst1808_combined",
            "chart_temp", "chart_hum", "chart_salt", "chart_uv",
        ):
            c = getattr(self, name, None)
            if c is not None:
                yield c

    def _set_charts_paused(self, paused):
        was_paused = getattr(self, "_charts_paused", False)
        self._charts_paused = bool(paused)
        for c in self._iter_plot_canvases():
            if hasattr(c, "set_paused"):
                c.set_paused(self._charts_paused)
        # 回到监测页时用缓存补齐曲线
        if was_paused and not self._charts_paused:
            QTimer.singleShot(0, self._refresh_charts_after_resume)

    def _refresh_charts_after_resume(self):
        try:
            if self.cst4816_devices:
                self.update_cst4816_chart()
            if self.cst1808_devices:
                self.update_cst1808_chart()
            if self.sensors:
                self._update_chart_safe(self.current_sensor_index)
            if self.trail_points and hasattr(self, "map_canvas"):
                self.map_canvas.update_trail(list(self.trail_points))
        except Exception:
            pass

    def _make_group(self, title, icon_name, header_extra=None):
        """生成带标题栏的分区卡片。header_extra 可挂在标题栏最右侧。"""
        card = QFrame()
        card.setObjectName("sectionCard")
        outer = QVBoxLayout(card)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        head = QFrame()
        head.setObjectName("sectionHead")
        head.setFixedHeight(30)
        head_lay = QHBoxLayout(head)
        head_lay.setContentsMargins(10, 2, 6 if header_extra is not None else 10, 2)
        head_lay.setSpacing(4)
        icon_lbl = QLabel()
        icon_lbl.setPixmap(app_pixmap(icon_name, 14, color=THEME["primary"]))
        title_lbl = QLabel(title)
        title_lbl.setObjectName("sectionTitle")
        head_lay.addWidget(icon_lbl, 0, Qt.AlignVCenter)
        head_lay.addWidget(title_lbl, 0, Qt.AlignVCenter)
        head_lay.addStretch()
        if header_extra is not None:
            head_lay.addWidget(header_extra, 0, Qt.AlignVCenter)
        outer.addWidget(head)

        content = QWidget()
        content.setObjectName("sectionBody")
        outer.addWidget(content)
        card.content = content
        return card

    def _set_left_panel_collapsed(self, collapsed):
        """收起/展开左侧面板，收起后仅保留向右箭头条，右侧图表区更宽。"""
        collapsed = bool(collapsed)
        if not hasattr(self, "main_splitter") or not hasattr(self, "left_panel"):
            return
        if collapsed == getattr(self, "_left_panel_collapsed", False):
            return
        self._left_panel_collapsed = collapsed
        sizes = self.main_splitter.sizes()
        total = max(1, sum(sizes))
        if collapsed:
            self._left_expanded_sizes = list(sizes) if sizes and sizes[0] > LEFT_PANEL_COLLAPSED_W + 40 else None
            self.left_panel.setMinimumWidth(0)
            self.left_panel.hide()
            if hasattr(self, "side_collapse_rail"):
                self.side_collapse_rail.show()
            self.left_wrap.setMinimumWidth(LEFT_PANEL_COLLAPSED_W)
            self.left_wrap.setMaximumWidth(LEFT_PANEL_COLLAPSED_W)
            right_w = max(200, total - LEFT_PANEL_COLLAPSED_W)
            self.main_splitter.setSizes([LEFT_PANEL_COLLAPSED_W, right_w])
        else:
            self.left_wrap.setMaximumWidth(16777215)
            self.left_wrap.setMinimumWidth(0)
            if hasattr(self, "side_collapse_rail"):
                self.side_collapse_rail.hide()
            self.left_panel.setMinimumWidth(360)
            self.left_panel.show()
            restore = getattr(self, "_left_expanded_sizes", None)
            if restore and len(restore) >= 2 and restore[0] > LEFT_PANEL_COLLAPSED_W + 40:
                left_w = restore[0]
            else:
                left_w = LEFT_PANEL_DEFAULT_W
            right_w = max(200, total - left_w)
            self.main_splitter.setSizes([left_w, right_w])
        QTimer.singleShot(80, self._equalize_chart_layout)

    def _make_stat_chip(self, title, value, key):
        chip = QFrame()
        chip.setObjectName("statChip")
        lay = QVBoxLayout(chip)
        lay.setContentsMargins(6, 4, 6, 4)
        lay.setSpacing(0)
        t = QLabel(title)
        t.setObjectName("chipTitle")
        v = QLabel(value)
        v.setObjectName("chipValue")
        lay.addWidget(t)
        lay.addWidget(v)
        self.status_labels[key] = v
        return chip

    def _on_info_seg_clicked(self, index):
        self._refresh_info_seg_icons(int(index))
        self.info_stack.setCurrentIndex(int(index))

    def _refresh_info_seg_icons(self, active_index):
        icons = getattr(self, "_info_seg_icons", None) or []
        lbls = getattr(self, "_info_seg_icon_lbls", None) or []
        for i, lbl in enumerate(lbls):
            if i >= len(icons):
                break
            color = THEME["primary"] if i == int(active_index) else THEME["text_muted"]
            lbl.setPixmap(app_pixmap(icons[i], 13, color=color))

    def _set_device_tab_index(self, index):
        """切换设备类型页面。"""
        idx = int(index)
        btn = self.device_tab_group.button(idx)
        if btn is not None:
            btn.setChecked(True)
        self._refresh_device_seg_icons(idx)
        if hasattr(self, "device_stack"):
            self.device_stack.setCurrentIndex(idx)

    def _on_device_seg_clicked(self, index):
        self._refresh_device_seg_icons(int(index))
        self.device_stack.setCurrentIndex(int(index))

    def _refresh_device_seg_icons(self, active_index):
        icons = getattr(self, "_device_seg_icons", None) or []
        lbls = getattr(self, "_device_seg_icon_lbls", None) or []
        for i, lbl in enumerate(lbls):
            if i >= len(icons):
                break
            color = THEME["primary"] if i == int(active_index) else THEME["text_muted"]
            lbl.setPixmap(app_pixmap(icons[i], 13, color=color))

    def _make_serial_btn(self, text, icon_name, object_name, slot, icon_color=None):
        """创建串口区操作按钮。"""
        btn = QPushButton(text)
        btn.setObjectName(object_name)
        color = icon_color or (THEME["primary"] if object_name in ("ghostBtn", "toolBtn") else "white")
        btn.setIcon(app_icon(icon_name, color=color))
        btn.setIconSize(QSize(12, 12))
        btn.setCursor(Qt.PointingHandCursor)
        btn.setFixedHeight(26)
        btn.setMinimumWidth(0)
        btn.setFocusPolicy(Qt.NoFocus)
        if slot:
            btn.clicked.connect(slot)
        return btn

    def _make_btn(self, text, icon_name, object_name, slot, icon_color=None):
        """创建统一风格的按钮。"""
        btn = QPushButton(f" {text}")
        btn.setObjectName(object_name)
        color = icon_color or (THEME["primary"] if object_name in ("ghostBtn", "toolBtn") else "white")
        btn.setIcon(app_icon(icon_name, color=color))
        btn.setIconSize(QSize(ICON_SM, ICON_SM))
        btn.setCursor(Qt.PointingHandCursor)
        btn.setFixedHeight(FORM_CTRL_HEIGHT)
        btn.setMinimumWidth(68)
        if slot:
            btn.clicked.connect(slot)
        return btn

    def _make_add_btn(self, slot, label=None):
        return self._make_chip_btn(label or tr("btn.add"), "mdi.plus", slot)

    def _make_chip_btn(self, text, icon_name, slot):
        """创建紧凑操作按钮。"""
        btn = QPushButton(f" {text}")
        btn.setObjectName("addChipBtn")
        btn.setIcon(app_icon(icon_name, color="white"))
        btn.setIconSize(QSize(12, 12))
        btn.setCursor(Qt.PointingHandCursor)
        btn.setFixedHeight(22)
        btn.setMinimumWidth(56)
        if slot:
            btn.clicked.connect(slot)
        return btn

    def _sensor_font(self):
        px = int(getattr(self, "ui_font_px", DEFAULT_UI_FONT_PX) or DEFAULT_UI_FONT_PX)
        f = QFont("Segoe UI")
        f.setPixelSize(px)
        f.setBold(False)
        f.setWeight(QFont.Normal)
        return f

    def _tool_btn(self, text, icon_name, slot):
        return self._make_btn(text, icon_name, "toolBtn", slot)

    def _refresh_btn_style(self, btn):
        btn.style().unpolish(btn)
        btn.style().polish(btn)
        btn.update()

    def _set_connect_btn_connected(self, connected):
        """Update button states for the three connection states."""
        is_sim = getattr(self, "demo_mode", False)
        simulating = connected and is_sim
        live_connected = connected and not is_sim

        if simulating:
            # State C: simulation running
            self.connect_btn.setVisible(False)
            self.disconnect_btn.setVisible(False)
            self.conn_sim_btn.setVisible(True)
            self.conn_sim_btn.setEnabled(False)
            self.conn_sim_stop_btn.setVisible(True)
            self.conn_sim_stop_btn.setEnabled(True)
        elif live_connected:
            # State B: live serial connected
            self.connect_btn.setVisible(True)
            self.connect_btn.setEnabled(False)
            self.disconnect_btn.setVisible(True)
            self.disconnect_btn.setEnabled(True)
            self.conn_sim_btn.setVisible(False)
            self.conn_sim_stop_btn.setVisible(False)
        else:
            # State A: idle
            self.connect_btn.setVisible(True)
            self.connect_btn.setEnabled(True)
            self.disconnect_btn.setVisible(False)
            self.conn_sim_btn.setVisible(True)
            self.conn_sim_btn.setEnabled(True)
            self.conn_sim_stop_btn.setVisible(False)
        if connected:
            if hasattr(self, "header_status"):
                self.header_status.setText(tr("status.demo_monitoring") if is_sim else tr("status.monitoring"))
                self.header_status.setProperty("state", "on")
                self._refresh_btn_style(self.header_status)
        else:
            if hasattr(self, "header_status"):
                self.header_status.setText(tr("status.standby"))
                self.header_status.setProperty("state", "off")
                self._refresh_btn_style(self.header_status)
        self._refresh_btn_style(self.connect_btn)
        self._refresh_btn_style(self.disconnect_btn)
        self._refresh_status_bar()
        if hasattr(self, "sim_start_btn"):
            if connected:
                self.sim_start_btn.setEnabled(False)
                self.sim_stop_btn.setEnabled(is_sim)
                if is_sim:
                    self.sim_status_lbl.setText(tr("settings.sim_running"))
            else:
                self.sim_start_btn.setEnabled(is_sim)
                self.sim_stop_btn.setEnabled(False)
                self.sim_status_lbl.setText(tr("settings.sim_idle"))
        # Disable port/baud/parity combos while simulating
        if hasattr(self, "port_combo"):
            port_enabled = not (connected and is_sim)
            self.port_combo.setEnabled(port_enabled)
            self.baud_combo.setEnabled(port_enabled)
            self.parity_combo.setEnabled(port_enabled)
            if hasattr(self, "refresh_btn"):
                self.refresh_btn.setEnabled(port_enabled)

    def _apply_theme(self):
        t = THEME
        f = getattr(self, "font_metrics", None) or compute_font_metrics(DEFAULT_UI_FONT_PX)
        body, title, brand = f["body"], f["title"], f["brand"]
        sub, small, chip, tab = f["sub"], f["small"], f["chip"], f["tab"]
        _cft = _chart_font_pt(getattr(self, 'ui_font_px', DEFAULT_UI_FONT_PX))
        _card_title_px = max(10, int(getattr(self, 'ui_font_px', DEFAULT_UI_FONT_PX)) - 2)
        arrow = combo_arrow_url()
        arrow_css = f'image: url("{arrow}");' if arrow else "width: 0; height: 0;"
        close_url = tab_close_url()
        close_css = f'image: url("{close_url}");' if close_url else ""
        self.setStyleSheet(f"""
            * {{
                font-family: "Segoe UI", "Microsoft YaHei", sans-serif;
                font-size: {body}px;
            }}
            QWidget#centralRoot {{
                background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                    stop:0 {t['bg']}, stop:1 {t['bg_end']});
                font-size: {body}px;
                color: {t['text']};
            }}
            QWidget#mainStack {{
                background: transparent;
            }}
            QFrame#appHeader {{
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                    stop:0 {t['header_from']}, stop:0.55 {t['header_to']}, stop:1 #3B82F6);
                border-bottom: 2px solid {t['header_edge']};
            }}
            QStatusBar#appStatusBar {{
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                    stop:0 {t['header_from']}, stop:0.6 {t['header_to']}, stop:1 #2563EB);
                color: #DBEAFE;
                border: none;
                border-top: 1px solid {t['header_edge']};
                min-height: 26px;
                max-height: 28px;
                padding: 0px 8px;
                font-size: {max(11, small)}px;
            }}
            QStatusBar#appStatusBar QLabel {{
                color: #DBEAFE;
                background: transparent;
                padding: 0px 8px;
                border: none;
            }}
            QStatusBar#appStatusBar QLabel#sbItem {{
                color: #BFDBFE;
                border-right: 1px solid rgba(191, 219, 254, 0.28);
                margin-right: 2px;
            }}
            QStatusBar#appStatusBar QLabel#sbItem[state="on"] {{
                color: #A7F3D0;
                font-weight: 600;
            }}
            QStatusBar#appStatusBar QLabel#sbItem[state="off"] {{
                color: #FCA5A5;
            }}
            QStatusBar#appStatusBar QLabel#sbClock {{
                color: rgba(219, 234, 254, 0.88);
                font-weight: 400;
                border: none;
                padding-right: 4px;
            }}
            QStatusBar#appStatusBar QLabel#sbOrg {{
                color: rgba(219, 234, 254, 0.88);
                font-weight: 400;
                border: none;
                border-left: 1px solid rgba(191, 219, 254, 0.28);
                padding-left: 10px;
                padding-right: 6px;
            }}
            QStatusBar#appStatusBar::item {{
                border: none;
            }}
            QSizeGrip {{
                background: transparent;
                width: 14px;
                height: 14px;
            }}
            QFrame#logoBadge {{
                background: rgba(255,255,255,0.14);
                border: 1px solid rgba(191,219,254,0.45);
                border-radius: 12px;
            }}
            QLabel#brandTitle {{
                color: #FFFFFF;
                font-size: {20 if _i18n.language() == "en_US" else max(26, brand + 2)}px;
                font-weight: 700;
                letter-spacing: 0.5px;
                padding: 0;
                margin: 0;
            }}
            QLabel#brandSub {{
                color: rgba(191, 219, 254, 0.62);
                font-size: {max(11, sub - 1)}px;
                font-weight: 400;
                padding: 0;
                margin: -2px 0 0 0;
            }}
            QLabel#statusChip {{
                color: #E2E8F0;
                background: rgba(255,255,255,0.12);
                border: 1px solid rgba(191,219,254,0.25);
                border-radius: 7px;
                font-size: 10px;
                font-weight: 400;
                padding: 0px 6px;
                min-height: 14px;
                max-height: 16px;
            }}
            QLabel#statusChip[state="on"] {{
                color: #ECFDF5;
                background: rgba(16,185,129,0.30);
                border-color: rgba(110,231,183,0.45);
                font-weight: 400;
            }}
            QLabel#demoChip {{
                color: {t['primary_dark']};
                background: #DBEAFE;
                border: 1px solid #93C5FD;
                border-radius: 7px;
                font-size: 10px;
                font-weight: 400;
                padding: 0px 6px;
                min-height: 14px;
                max-height: 16px;
            }}
            QFrame#navWrap {{
                background: rgba(15, 23, 42, 0.22);
                border: 1px solid rgba(191,219,254,0.28);
                border-radius: 10px;
                padding: 0;
            }}
            QTabBar#headerTabs {{
                background: transparent;
                qproperty-drawBase: 0;
            }}
            QTabBar#headerTabs::tab {{
                background: transparent;
                color: #BFDBFE;
                border: none;
                border-radius: 7px;
                padding: 5px 10px;
                margin: 0 1px;
                font-size: {max(11, tab - 2)}px;
                font-weight: 500;
                min-height: 16px;
            }}
            QTabBar#headerTabs::tab:hover {{
                background: rgba(255,255,255,0.12);
                color: #FFFFFF;
            }}
            QTabBar#headerTabs::tab:selected {{
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 #FFFFFF, stop:1 #DBEAFE);
                color: {t['primary_dark']};
                font-weight: 600;
            }}
            QLabel#pageTitle {{
                color: {t['text']};
                font-size: {title + 4}px;
                font-weight: 700;
            }}
            QFrame#pageCard {{
                background: {t['surface']};
                border: 1px solid {t['border']};
                border-radius: {CARD_RADIUS}px;
            }}
            QWidget#sectionBody {{
                background: {t['surface']};
            }}
            QFrame#sectionCard {{
                background: {t['surface']};
                border: 1px solid {t['border']};
                border-radius: {CARD_RADIUS}px;
            }}
            QFrame#sectionHead {{
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                    stop:0 #DBEAFE, stop:0.55 #EFF6FF, stop:1 #F8FAFC);
                border: none;
                border-bottom: 1px solid {t['border']};
                border-top-left-radius: {CARD_RADIUS}px;
                border-top-right-radius: {CARD_RADIUS}px;
            }}
            QToolButton#sideCollapseBtn, QToolButton#sideExpandBtn {{
                border: none;
                background: transparent;
                padding: 0;
                margin: 0;
                border-radius: 3px;
            }}
            QToolButton#sideCollapseBtn:hover, QToolButton#sideExpandBtn:hover {{
                background: rgba(37, 99, 235, 0.14);
            }}
            QToolButton#sideCollapseBtn:pressed, QToolButton#sideExpandBtn:pressed {{
                background: rgba(37, 99, 235, 0.22);
            }}
            QFrame#sideCollapseRail {{
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 #DBEAFE, stop:1 #EFF6FF);
                border: 1px solid {t['border']};
                border-radius: {CARD_RADIUS}px;
            }}
            QLabel#sectionTitle {{
                color: {t['primary_dark']};
                font-size: {body}px;
                font-weight: 600;
                padding: 0;
                margin: 0;
                background: transparent;
            }}
            QFrame#locationBody {{
                background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                    stop:0 #F8FBFF, stop:0.45 #E0EFFF, stop:1 #BFDBFE);
                border: none;
                border-bottom-left-radius: {CARD_RADIUS}px;
                border-bottom-right-radius: {CARD_RADIUS}px;
            }}
            QWidget#locationForm {{
                background: transparent;
            }}
            QWidget#locationRow {{
                background: rgba(255, 255, 255, 0.42);
                border: 1px solid rgba(147, 197, 253, 0.45);
                border-radius: {CARD_RADIUS}px;
            }}
            QLabel#locationKey {{
                color: {t['text_muted']};
                font-size: {max(11, small)}px;
                font-weight: 500;
                background: transparent;
                border: none;
            }}
            QWidget#locationForm QLabel#dataValue {{
                color: {t['primary']};
                font-weight: 700;
                font-size: {body}px;
                background: transparent;
                border: none;
                letter-spacing: 0.2px;
                min-width: 0px;
            }}
            QLabel#locationDecor {{
                background: transparent;
                border: none;
            }}
            QWidget#infoStack {{
                background: {t['surface']};
                border: none;
            }}
            QWidget#infoStatusPage {{
                background: {t['surface']};
            }}
            QWidget#infoLocationPage {{
                background: transparent;
            }}
            QRadioButton#fontRadio {{
                font-size: {body}px;
                spacing: 8px;
                padding: 6px 4px;
            }}
            QScrollArea#sideScroll {{
                background: transparent;
                border: none;
            }}
            QScrollArea#sideScroll > QWidget > QWidget {{
                background: transparent;
            }}
            QScrollArea#chartScroll {{
                background: transparent;
                border: none;
            }}
            QScrollArea#chartScroll > QWidget > QWidget {{
                background: transparent;
            }}
            QWidget#sidePanel {{
                background: transparent;
            }}
            QFrame#statChip {{
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 #FFFFFF, stop:1 #F0F7FF);
                border: 1px solid #BFDBFE;
                border-radius: {CARD_RADIUS}px;
            }}
            QLabel#chipTitle {{
                color: {t['text_muted']};
                font-size: {small}px;
                font-weight: 400;
            }}
            QLabel#chipValue {{
                color: {t['text']};
                font-size: {body}px;
                font-weight: 600;
            }}
            QLabel#dataValue {{
                color: {t['primary']};
                font-weight: 600;
                font-size: {max(12, body - 1)}px;
            }}
            QLabel#mutedLabel {{
                color: {t['text_muted']};
                font-size: {small}px;
                font-weight: 400;
            }}
            QPushButton#primaryBtn, QPushButton#dangerBtn, QPushButton#accentBtn,
            QPushButton#ghostBtn, QPushButton#toolBtn {{
                border-radius: {CARD_RADIUS}px;
                padding: 0px 10px;
                font-size: {max(12, body - 1)}px;
                font-weight: 500;
                min-height: {FORM_CTRL_HEIGHT}px;
                max-height: {FORM_CTRL_HEIGHT}px;
            }}
            QPushButton#serialConnectBtn, QPushButton#serialDisconnectBtn, QPushButton#serialRefreshBtn {{
                border-radius: {CARD_RADIUS}px;
                padding: 0px 4px;
                font-size: 12px;
                font-weight: 500;
                min-height: 26px;
                max-height: 26px;
            }}
            QPushButton#serialConnectBtn {{
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 #3B82F6, stop:1 #1D4ED8);
                color: white;
                border: 1px solid {t['primary_dark']};
            }}
            QPushButton#serialConnectBtn:hover {{
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 #60A5FA, stop:1 #2563EB);
            }}
            QPushButton#serialConnectBtn:disabled {{
                background: #93C5FD;
                color: #EFF6FF;
                border: 1px solid #93C5FD;
            }}
            QPushButton#serialDisconnectBtn {{
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 #F87171, stop:1 #DC2626);
                color: white;
                border: 1px solid #B91C1C;
            }}
            QPushButton#serialDisconnectBtn:hover {{
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 #FCA5A5, stop:1 #EF4444);
            }}
            QPushButton#serialDisconnectBtn:disabled {{
                background: #FECACA;
                color: #FEF2F2;
                border: 1px solid #FECACA;
            }}
            QPushButton#serialRefreshBtn {{
                background: #F8FBFF;
                color: {t['primary']};
                border: 1px solid #93C5FD;
            }}
            QPushButton#serialRefreshBtn:hover {{
                background: #DBEAFE;
                border-color: {t['primary_light']};
                color: {t['primary_dark']};
            }}
            QPushButton#primaryBtn {{
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 #3B82F6, stop:1 #1D4ED8);
                color: white;
                border: 1px solid {t['primary_dark']};
            }}
            QPushButton#primaryBtn:hover {{
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 #60A5FA, stop:1 #2563EB);
            }}
            QPushButton#primaryBtn:pressed {{
                background: {t['primary_dark']};
            }}
            QPushButton#dangerBtn {{
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 #F87171, stop:1 #DC2626);
                color: white;
                border: 1px solid #B91C1C;
            }}
            QPushButton#dangerBtn:hover {{
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 #FCA5A5, stop:1 #EF4444);
            }}
            QPushButton#accentBtn {{
                background: {t['accent']};
                color: white;
                border: 1px solid {t['primary']};
            }}
            QPushButton#accentBtn:hover {{
                background: {t['primary']};
            }}
            QPushButton#ghostBtn, QPushButton#toolBtn {{
                background: #F8FBFF;
                color: {t['primary']};
                border: 1px solid #93C5FD;
            }}
            QPushButton#ghostBtn:hover, QPushButton#toolBtn:hover {{
                background: #DBEAFE;
                border-color: {t['primary_light']};
                color: {t['primary_dark']};
            }}
            QPushButton#addChipBtn {{
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 #3B82F6, stop:1 #2563EB);
                color: white;
                border: 1px solid {t['primary']};
                border-radius: {CARD_RADIUS}px;
                padding: 0px 8px;
                font-size: 12px;
                font-weight: 500;
                min-height: 22px;
                max-height: 22px;
            }}
            QPushButton#addChipBtn:hover {{
                background: {t['primary']};
            }}
            QPushButton#paramChipBtn {{
                background: #EFF6FF;
                color: {t['primary']};
                border: 1px solid #93C5FD;
                border-radius: {CARD_RADIUS}px;
                padding: 0px 4px 0px 2px;
                font-size: 12px;
                font-weight: 400;
                min-height: 22px;
                max-height: 22px;
                min-width: 50px;
                max-width: 56px;
            }}
            QPushButton#paramChipBtn:hover {{
                background: #DBEAFE;
                border-color: {t['primary_light']};
            }}
            QComboBox, QLineEdit {{
                background: {t['surface']};
                border: 1px solid {t['border']};
                border-radius: 5px;
                padding: 0px 6px;
                color: {t['text']};
                font-size: {max(12, body - 1)}px;
                min-height: {FORM_CTRL_HEIGHT - 2}px;
                max-height: {FORM_CTRL_HEIGHT}px;
            }}
            QComboBox {{
                padding-right: 20px;
            }}
            QComboBox:hover, QLineEdit:focus {{
                border-color: {t['primary_light']};
            }}
            QComboBox::drop-down {{
                subcontrol-origin: padding;
                subcontrol-position: center right;
                width: 18px;
                border: none;
                background: transparent;
            }}
            QComboBox::down-arrow {{
                {arrow_css}
                width: 11px;
                height: 11px;
            }}
            QComboBox QAbstractItemView {{
                background: {t['surface']};
                border: 1px solid {t['border']};
                selection-background-color: #DBEAFE;
                selection-color: {t['primary_dark']};
                outline: 0;
                padding: 2px;
            }}
            QLineEdit {{
                padding: 0px 6px;
            }}
            QWidget#deviceStack {{
                background: {t['surface']};
                border: none;
            }}
            QFrame#deviceSegBar, QFrame#infoSegBar {{
                background: transparent;
                border: none;
            }}
            QPushButton#deviceSegBtn, QPushButton#infoSegBtn {{
                background: transparent;
                color: {t['text_muted']};
                border: none;
                border-bottom: 2px solid transparent;
                border-radius: 0px;
                padding: 0px;
                margin: 0px;
                font-size: {body}px;
                font-weight: 500;
                min-height: 0px;
            }}
            QPushButton#deviceSegBtn QLabel, QPushButton#infoSegBtn QLabel {{
                background: transparent;
                border: none;
                color: {t['text_muted']};
                font-size: {body}px;
                font-weight: 500;
            }}
            QPushButton#deviceSegBtn:hover, QPushButton#infoSegBtn:hover {{
                background: rgba(255, 255, 255, 0.55);
            }}
            QPushButton#deviceSegBtn:hover QLabel, QPushButton#infoSegBtn:hover QLabel {{
                color: {t['primary']};
            }}
            QPushButton#deviceSegBtn:checked, QPushButton#infoSegBtn:checked {{
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 rgba(255, 255, 255, 0.95), stop:1 rgba(219, 234, 254, 0.92));
                border: none;
                border-bottom: 2px solid {t['primary']};
            }}
            QPushButton#deviceSegBtn:checked QLabel, QPushButton#infoSegBtn:checked QLabel {{
                color: {t['primary']};
                font-weight: 700;
            }}
            QPushButton#deviceSegBtn:checked:hover, QPushButton#infoSegBtn:checked:hover {{
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 rgba(255, 255, 255, 0.95), stop:1 rgba(219, 234, 254, 0.92));
            }}
            QTabWidget#deviceSubTabs {{
                background: transparent;
            }}
            QTabWidget#deviceSubTabs::pane {{
                border: 1px solid #BFDBFE;
                border-radius: {CARD_RADIUS}px;
                background: #F8FAFC;
                top: -1px;
            }}
            QTabWidget#deviceSubTabs > QTabBar {{
                background: transparent;
                qproperty-drawBase: 0;
            }}
            QTabWidget#deviceSubTabs > QTabBar::tab {{
                background: #EEF4FB;
                color: {t['text_muted']};
                padding: 2px 2px 2px 8px;
                margin: 0 2px 0 0;
                border: 1px solid #BFDBFE;
                border-bottom: none;
                border-top-left-radius: {CARD_RADIUS}px;
                border-top-right-radius: {CARD_RADIUS}px;
                font-size: 12px;
                font-weight: 500;
                min-height: 18px;
                max-height: 22px;
            }}
            QTabWidget#deviceSubTabs > QTabBar::tab:hover:!selected {{
                color: {t['primary_mid']};
                background: #E0EFFF;
            }}
            QTabWidget#deviceSubTabs > QTabBar::tab:selected {{
                color: {t['primary']};
                font-weight: 600;
                background: #F8FAFC;
                border-color: #93C5FD;
            }}
            QTabWidget#deviceSubTabs QTabBar::close-button {{
                {close_css}
                subcontrol-position: right;
                width: 12px;
                height: 12px;
                margin: 0px;
                padding: 0px;
                background: transparent;
                border-radius: 0px;
            }}
            QTabWidget#deviceSubTabs QTabBar::close-button:hover {{
                background: #FECACA;
            }}
            QTableWidget#sensorChannelTable {{
                background: {t['surface']};
                border: 1px solid {t['border']};
                border-radius: {CARD_RADIUS}px;
                gridline-color: #DBEAFE;
                font-size: 12px;
                font-weight: 400;
                selection-background-color: #DBEAFE;
                selection-color: {t['text']};
            }}
            QTableWidget#sensorChannelTable QHeaderView::section {{
                background: #EFF6FF;
                color: {t['text']};
                border: none;
                border-right: 1px solid #BFDBFE;
                border-bottom: 1px solid #BFDBFE;
                padding: 4px 6px;
                font-size: 12px;
                font-weight: 400;
            }}
            QTableWidget#sensorChannelTable::item {{
                font-size: 12px;
                font-weight: 400;
                padding: 2px;
            }}
            QTabBar::tab {{
                padding: 6px 10px;
                color: {t['text_muted']};
                font-size: {body}px;
                border-radius: 0px;
            }}
            QTabBar::tab:selected {{
                color: {t['primary']};
                font-weight: 600;
            }}
            QTextEdit#logView {{
                background: #0F172A;
                color: #BFDBFE;
                border: 1px solid #1E3A8A;
                border-radius: {CARD_RADIUS}px;
                padding: 10px;
                font-size: 12px;
                font-family: Consolas, "Cascadia Mono", "Courier New", monospace;
            }}
            QFrame#chartCard {{
                background: {t['surface']};
                border: 1px solid {t['border']};
                border-radius: {CARD_RADIUS}px;
            }}
            QFrame#chartHead {{
                background: {t['surface_alt']};
                border: none;
                border-bottom: 1px solid {t['border']};
                border-top-left-radius: {CARD_RADIUS}px;
                border-top-right-radius: {CARD_RADIUS}px;
            }}
            QLabel#chartTitle {{
                color: #334155;
                font-size: {_card_title_px}px;
                font-weight: 500;
                padding: 0;
                letter-spacing: 0.2px;
            }}
            QSplitter::handle {{
                background: #BFDBFE;
            }}
            QSplitter::handle:horizontal {{
                width: 8px;
                margin: 2px 1px;
                border-radius: 4px;
            }}
            QSplitter::handle:horizontal:hover {{
                background: #60A5FA;
            }}
            QSplitter#mainSplitter::handle {{
                background: #93C5FD;
            }}
            QSplitter#mainSplitter::handle:hover {{
                background: #3B82F6;
            }}
            QScrollBar:vertical {{
                background: rgba(191, 219, 254, 0.28);
                width: 7px;
                margin: 4px 2px 4px 0px;
                border: none;
                border-radius: 4px;
            }}
            QScrollBar::handle:vertical {{
                background: #93C5FD;
                border: none;
                border-radius: 4px;
                min-height: 36px;
            }}
            QScrollBar::handle:vertical:hover {{
                background: #60A5FA;
            }}
            QScrollBar::handle:vertical:pressed {{
                background: #3B82F6;
            }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
                height: 0px;
                width: 0px;
                background: none;
                border: none;
            }}
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
                background: transparent;
            }}
            QScrollBar:horizontal {{
                background: rgba(191, 219, 254, 0.28);
                height: 7px;
                margin: 0px 4px 2px 4px;
                border: none;
                border-radius: 4px;
            }}
            QScrollBar::handle:horizontal {{
                background: #93C5FD;
                border: none;
                border-radius: 4px;
                min-width: 36px;
            }}
            QScrollBar::handle:horizontal:hover {{
                background: #60A5FA;
            }}
            QScrollBar::handle:horizontal:pressed {{
                background: #3B82F6;
            }}
            QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
                width: 0px;
                height: 0px;
                background: none;
                border: none;
            }}
            QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
                background: transparent;
            }}
            QFormLayout QLabel, QLabel {{
                font-size: {body}px;
            }}
        """)
        # 同步日志区字号
        if hasattr(self, "log_text") and self.log_text is not None:
            self.log_text.setStyleSheet(
                "background:#0F172A;color:#BFDBFE;border:1px solid #1E3A8A;"
                "border-radius:8px;padding:10px;font-size:12px;"
                "font-family:Consolas,'Cascadia Mono','Courier New',monospace;"
            )
        for _rck, _rcv in (
            ('font.size', _cft), ('axes.titlesize', _cft), ('axes.labelsize', _cft),
            ('xtick.labelsize', _cft), ('ytick.labelsize', _cft), ('legend.fontsize', _cft),
        ):
            import matplotlib.pyplot as _plt
            _plt.rcParams[_rck] = _rcv
        self._apply_native_chrome()
        QTimer.singleShot(0, lambda: self._refresh_chart_fonts() if hasattr(self, '_refresh_chart_fonts') else None)
        # 统一压低输入/下拉控件高度（不受字体度量额外撑高）
        for w in self.findChildren(QComboBox):
            w.setFixedHeight(FORM_CTRL_HEIGHT)
        for w in self.findChildren(QLineEdit):
            w.setFixedHeight(FORM_CTRL_HEIGHT)
        # Re-apply sensor font to device-panel widgets that used setFont() at build time
        # so they track ui_font_px changes rather than staying at their construction-time size.
        _sf = self._sensor_font()
        for _dev in getattr(self, 'cst4816_devices', []) + getattr(self, 'cst1808_devices', []):
            for _w in [_dev.get('addr_lbl'), _dev.get('addr_edit')]:
                if _w is not None:
                    _w.setFont(_sf)
            for _e in _dev.get('name_edits', []):
                _e.setFont(_sf)
            # grid header labels are direct children of the tab widget
            _tab = _dev.get('tab')
            if _tab is not None:
                for _lbl in _tab.findChildren(QLabel):
                    _lbl.setFont(_sf)
        for _s in getattr(self, 'sensors', []):
            for _w in [_s.get('addr_lbl'), _s.get('addr_edit')]:
                if _w is not None:
                    _w.setFont(_sf)
            for _e in _s.get('name_edits', []):
                _e.setFont(_sf)
            for _vl in _s.get('value_labels', []):
                _vl.setFont(_sf)
            for _rl in _s.get('rate_labels', []):
                _rl.setFont(_sf)
            for _mc in _s.get('material_combos', []):
                _mc.setFont(_sf)
            _tab = _s.get('tab')
            if _tab is not None:
                for _lbl in _tab.findChildren(QLabel):
                    _lbl.setFont(_sf)

    def _make_chart_widget(self, canvas, toolbar, title, icon_name=None):
        card = QFrame()
        card.setObjectName("chartCard")
        card.setMinimumHeight(140)
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        head = QFrame()
        head.setObjectName("chartHead")
        head.setFixedHeight(30)
        head_lay = QHBoxLayout(head)
        # 右侧多留边距，避免扩展下拉箭头被圆角裁切
        head_lay.setContentsMargins(10, 2, 12, 2)
        head_lay.setSpacing(4)

        title_lbl = QLabel(title)
        title_lbl.setObjectName("chartTitle")
        head_lay.addWidget(title_lbl)
        head_lay.addStretch(1)

        # 轨迹地图：去掉框选缩放；增加放大/缩小/恢复初始视图，再放最大化
        if isinstance(canvas, MapCanvas):
            toolbar.hide_box_zoom()

            zoom_in_action = QAction(self)
            zoom_in_action.setIcon(app_icon("mdi.magnify-plus-outline", color=_TOOLBAR_ICON_COLOR))
            zoom_in_action.setToolTip(_tool_tip("zoom_in"))
            zoom_in_action.setStatusTip(_tool_tip("zoom_in"))
            zoom_in_action.triggered.connect(canvas.zoom_in)
            toolbar.insert_action_before_save(zoom_in_action)

            zoom_out_action = QAction(self)
            zoom_out_action.setIcon(app_icon("mdi.magnify-minus-outline", color=_TOOLBAR_ICON_COLOR))
            zoom_out_action.setToolTip(_tool_tip("zoom_out"))
            zoom_out_action.setStatusTip(_tool_tip("zoom_out"))
            zoom_out_action.triggered.connect(canvas.zoom_out)
            toolbar.insert_action_before_save(zoom_out_action)

            reset_action = QAction(self)
            reset_action.setIcon(app_icon("mdi.fit-to-page-outline", color=_TOOLBAR_ICON_COLOR))
            reset_action.setToolTip(_tool_tip("reset_map"))
            reset_action.setStatusTip(_tool_tip("reset_map"))
            reset_action.triggered.connect(canvas.reset_view)
            toolbar.insert_action_before_save(reset_action)

        # 保存按钮前增加最大化 / 还原
        max_action = QAction(self)
        max_action.setIcon(app_icon("mdi.arrow-expand", color=_TOOLBAR_ICON_COLOR))
        max_action.setToolTip(_tool_tip("maximize"))
        max_action.setStatusTip(_tool_tip("maximize"))
        max_action.triggered.connect(lambda _checked=False, c=card: self._toggle_chart_card_maximize(c))
        toolbar.insert_action_before_save(max_action)
        card._maximize_action = max_action
        card._chart_title = title

        # 地图工具栏插入自定义按钮后，再确保框选缩放已隐藏（避免扩展菜单里仍可见）
        if isinstance(canvas, MapCanvas):
            QTimer.singleShot(0, toolbar.hide_box_zoom)

        toolbar.setIconSize(QSize(ICON_TB, ICON_TB))
        toolbar.setFixedHeight(24)
        toolbar.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Fixed)
        head_lay.addWidget(toolbar, 0, Qt.AlignVCenter)

        layout.addWidget(head)
        canvas_wrap = QWidget()
        canvas_wrap.setMinimumHeight(90)
        canvas_wrap.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        canvas_lay = QVBoxLayout(canvas_wrap)
        canvas_lay.setContentsMargins(6, 4, 6, 6)
        canvas_lay.setSpacing(0)
        canvas.setMinimumHeight(80)
        canvas.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        canvas_lay.addWidget(canvas)
        layout.addWidget(canvas_wrap, 1)

        if not hasattr(self, "_chart_cards") or self._chart_cards is None:
            self._chart_cards = []
        self._chart_cards.append(card)
        return card

    def _sync_chart_maximize_icons(self):
        """按当前最大化状态刷新各图工具栏图标与提示。"""
        current = getattr(self, "_maximized_chart_card", None)
        for card in getattr(self, "_chart_cards", []) or []:
            action = getattr(card, "_maximize_action", None)
            if action is None:
                continue
            if current is card:
                action.setIcon(app_icon("mdi.arrow-collapse", color=_TOOLBAR_ICON_COLOR))
                tip = _tool_tip("restore")
            else:
                action.setIcon(app_icon("mdi.arrow-expand", color=_TOOLBAR_ICON_COLOR))
                tip = _tool_tip("maximize")
            action.setToolTip(tip)
            action.setStatusTip(tip)
            btn = None
            # 动作可能挂在对应 toolbar 上
            for tb_name in (
                "toolbar_map", "toolbar_current", "toolbar_cst4816", "toolbar_cst1808",
                "toolbar_temp", "toolbar_hum", "toolbar_salt", "toolbar_uv",
            ):
                tb = getattr(self, tb_name, None)
                if tb is None:
                    continue
                w = tb.widgetForAction(action)
                if isinstance(w, QToolButton):
                    btn = w
                    break
            if btn is not None:
                btn.setToolTip(tip)

    def _toggle_chart_card_maximize(self, card):
        """点击最大化：右侧仅显示该图；再次点击还原八分屏。"""
        if getattr(self, "_maximized_chart_card", None) is card:
            self._restore_chart_layout()
        else:
            self._maximize_chart_card(card)

    def _maximize_chart_card(self, card):
        row1 = getattr(self, "chart_row1", None)
        row2 = getattr(self, "chart_row2", None)
        vsp = getattr(self, "chart_v_splitter", None)
        if row1 is None or row2 is None or vsp is None:
            return
        # 从其它图切换最大化时先清隐藏状态
        if getattr(self, "_maximized_chart_card", None) is None:
            self._chart_layout_backup = {
                "row1": list(row1.sizes()),
                "row2": list(row2.sizes()),
                "v": list(vsp.sizes()),
            }
        self._maximized_chart_card = card

        in_row1 = any(row1.widget(i) is card for i in range(row1.count()))
        in_row2 = any(row2.widget(i) is card for i in range(row2.count()))
        for i in range(row1.count()):
            w = row1.widget(i)
            if w is not None:
                w.setVisible(w is card)
        for i in range(row2.count()):
            w = row2.widget(i)
            if w is not None:
                w.setVisible(w is card)
        if in_row1:
            row1.show()
            row2.hide()
            total = max(100, sum(vsp.sizes()) or 800)
            vsp.setSizes([total, 0])
        elif in_row2:
            row2.show()
            row1.hide()
            total = max(100, sum(vsp.sizes()) or 800)
            vsp.setSizes([0, total])
        self._sync_chart_maximize_icons()
        QTimer.singleShot(60, lambda: card.updateGeometry())

    def _restore_chart_layout(self):
        row1 = getattr(self, "chart_row1", None)
        row2 = getattr(self, "chart_row2", None)
        vsp = getattr(self, "chart_v_splitter", None)
        if row1 is None or row2 is None or vsp is None:
            return
        self._maximized_chart_card = None
        for i in range(row1.count()):
            w = row1.widget(i)
            if w is not None:
                w.show()
        for i in range(row2.count()):
            w = row2.widget(i)
            if w is not None:
                w.show()
        row1.show()
        row2.show()
        backup = getattr(self, "_chart_layout_backup", None)
        if backup:
            try:
                if backup.get("row1"):
                    row1.setSizes(backup["row1"])
                if backup.get("row2"):
                    row2.setSizes(backup["row2"])
                if backup.get("v"):
                    vsp.setSizes(backup["v"])
            except Exception:
                pass
        self._chart_layout_backup = None
        self._sync_chart_maximize_icons()
        QTimer.singleShot(80, self._equalize_chart_layout)


    def add_cst4816_device(self, addr="10", names=None):
        self.cst4816_tab.blockSignals(True)
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.setSpacing(6)
        layout.setAlignment(Qt.AlignTop)

        sf = self._sensor_font()
        addr_layout = QHBoxLayout()
        addr_layout.setSpacing(6)
        addr_lbl = QLabel(tr("dev.addr_label"))
        addr_lbl.setFont(sf)
        addr_layout.addWidget(addr_lbl)
        addr_edit = QLineEdit(addr)
        addr_edit.setMaximumWidth(60)
        addr_edit.setFixedHeight(FORM_CTRL_HEIGHT)
        addr_edit.setFont(sf)
        addr_edit.setValidator(make_hex_addr_validator(addr_edit))
        addr_layout.addWidget(addr_edit)
        addr_layout.addStretch()
        layout.addLayout(addr_layout)

        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(4)
        grid.setAlignment(Qt.AlignTop)
        for _h_lbl in (
            (tr("dev.channel_col"), 0, 0), (tr("dev.name_col"), 0, 1),
            (tr("dev.channel_col"), 0, 2), (tr("dev.name_col"), 0, 3),
        ):
            _w = QLabel(_h_lbl[0]); _w.setFont(sf)
            grid.addWidget(_w, _h_lbl[1], _h_lbl[2])
        name_edits = []
        default_names = names or [f"ER{i+1}" for i in range(10)]
        for i in range(10):
            col_group = 0 if i < 5 else 1
            row = (i % 5) + 1
            base_col = col_group * 2
            lbl = QLabel(f"ER{i+1}:")
            lbl.setFont(sf)
            lbl.setAlignment(Qt.AlignVCenter | Qt.AlignLeft)
            name_edit = QLineEdit(default_names[i] if i < len(default_names) else f"ER{i+1}")
            name_edit.setFixedHeight(FORM_CTRL_HEIGHT)
            name_edit.setFont(sf)
            name_edit.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            grid.addWidget(lbl, row, base_col, Qt.AlignVCenter)
            grid.addWidget(name_edit, row, base_col + 1, Qt.AlignVCenter)
            name_edits.append(name_edit)
        # 通道名称编辑框顺序与探针序号一致
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        layout.addLayout(grid, 0)

        apply_btn = self._make_chip_btn(tr("dev.apply_names"), "mdi.check-circle-outline",
                                        lambda: self.apply_cst4816_names(tab))
        layout.addWidget(apply_btn, 0, Qt.AlignLeft)
        layout.addStretch(1)

        device_info = {
            'tab': tab,
            'addr_lbl': addr_lbl,
            'addr_edit': addr_edit,
            'name_edits': name_edits,
            'channel_names': [edit.text() for edit in name_edits],
            'data_records': deque(maxlen=MAX_CHART_RECORDS),
            'data': CST4816Data()
        }
        self.cst4816_devices.append(device_info)
        idx = self.cst4816_tab.addTab(tab, f"CST4816-{addr}")
        self.cst4816_tab.setCurrentIndex(idx)
        self.cst4816_tab.blockSignals(False)
        self.log_message(tr("log.cst4816_added", addr=addr))
        # 更新折线图
        self.update_cst4816_chart()
        self.refresh_device_snapshot()

    def close_cst4816_tab(self, index):
        if self.cst4816_tab.count() <= 1:
            QMessageBox.warning(self, tr("dlg.warning"), tr("dlg.keep_one_cst4816"))
            return
        removed = self.cst4816_devices.pop(index)
        self.cst4816_tab.removeTab(index)
        if self.cst4816_current_index >= len(self.cst4816_devices):
            self.cst4816_current_index = max(0, len(self.cst4816_devices) - 1)
        self.update_cst4816_chart()
        self.log_message(tr("log.cst4816_removed", addr=removed['addr_edit'].text()))
        self.refresh_device_snapshot()

    def on_cst4816_tab_changed(self, index):
        if index < 0 or index >= len(self.cst4816_devices):
            return
        self.cst4816_current_index = index
        self.refresh_device_snapshot()
        self.update_cst4816_chart()
        # 切换设备时清空环境参数图，避免混入其他设备数据
        self.chart_temp.clear_chart()
        self.chart_hum.clear_chart()
        self.chart_salt.clear_chart()
        self.chart_uv.clear_chart()

    def apply_cst4816_names(self, tab):
        for dev in self.cst4816_devices:
            if dev['tab'] == tab:
                names = [edit.text().strip() or f"ER{i+1}" for i, edit in enumerate(dev['name_edits'])]
                dev['channel_names'] = names
                if self.cst4816_devices.index(dev) == self.cst4816_current_index:
                    self.update_cst4816_chart()
                self.log_message(tr("log.cst4816_names_updated"))
                self.refresh_device_snapshot()
                break

    def update_cst4816_chart(self):
        """按当前选中的电阻探针设备刷新折线图。"""
        if not self.cst4816_devices:
            self.chart_cst4816.clear_chart()
            return
        idx = min(self.cst4816_current_index, len(self.cst4816_devices) - 1)
        self.cst4816_current_index = idx
        dev = self.cst4816_devices[idx]
        data = dev['data_records']
        names = [f"{dev['addr_edit'].text()}_{n}" for n in dev['channel_names']]
        self.chart_cst4816.set_channel_names(names)
        if not data:
            self.chart_cst4816.clear_chart()
            self.chart_cst4816.set_channel_names(names)
            return
        # 仅取最近一段记录用于显示
        data = list(data)
        x_data = list(range(len(data)))
        y_data = [[] for _ in range(10)]
        for row in data:
            for i in range(10):
                y_data[i].append(row[i] if i < len(row) else 0.0)
        self.chart_cst4816.set_full_data(x_data, y_data, names)


    def add_cst1808_device(self, addr="20", names=None):
        self.cst1808_tab.blockSignals(True)
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)
        layout.setAlignment(Qt.AlignTop)

        sf = self._sensor_font()
        addr_layout = QHBoxLayout()
        addr_layout.setSpacing(6)
        addr_lbl = QLabel(tr("dev.addr_label"))
        addr_lbl.setFont(sf)
        addr_layout.addWidget(addr_lbl)
        addr_edit = QLineEdit(addr)
        addr_edit.setMaximumWidth(60)
        addr_edit.setFixedHeight(FORM_CTRL_HEIGHT)
        addr_edit.setFont(sf)
        addr_edit.setValidator(make_hex_addr_validator(addr_edit))
        addr_layout.addWidget(addr_edit)
        addr_layout.addStretch()
        layout.addLayout(addr_layout)

        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(4)
        grid.setAlignment(Qt.AlignTop)
        for _h_lbl in (
            (tr("dev.channel_col"), 0, 0), (tr("dev.name_col"), 0, 1),
            (tr("dev.channel_col"), 0, 2), (tr("dev.name_col"), 0, 3),
        ):
            _w = QLabel(_h_lbl[0]); _w.setFont(sf)
            grid.addWidget(_w, _h_lbl[1], _h_lbl[2])
        name_edits = []
        default_names = names or [f"CH{i+1}" for i in range(4)]
        for i in range(4):
            col_group = i % 2
            row = i // 2 + 1
            base_col = col_group * 2
            lbl = QLabel(f"CH{i+1}:")
            lbl.setFont(sf)
            lbl.setAlignment(Qt.AlignVCenter | Qt.AlignLeft)
            name_edit = QLineEdit(default_names[i] if i < len(default_names) else f"CH{i+1}")
            name_edit.setFixedHeight(FORM_CTRL_HEIGHT)
            name_edit.setFont(sf)
            name_edit.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            grid.addWidget(lbl, row, base_col, Qt.AlignVCenter)
            grid.addWidget(name_edit, row, base_col + 1, Qt.AlignVCenter)
            name_edits.append(name_edit)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        layout.addLayout(grid, 0)

        apply_btn = self._make_chip_btn(tr("dev.apply_names"), "mdi.check-circle-outline",
                                        lambda: self.apply_cst1808_names(tab))
        layout.addWidget(apply_btn, 0, Qt.AlignLeft)
        layout.addStretch(1)

        device_info = {
            'tab': tab,
            'addr_lbl': addr_lbl,
            'addr_edit': addr_edit,
            'name_edits': name_edits,
            'channel_names': [edit.text() for edit in name_edits],
            'data_records': deque(maxlen=MAX_CHART_RECORDS),
            'data': CST1808Data()
        }
        self.cst1808_devices.append(device_info)
        idx = self.cst1808_tab.addTab(tab, f"CST1808-{addr}")
        self.cst1808_tab.setCurrentIndex(idx)
        self.cst1808_tab.blockSignals(False)
        self.log_message(tr("log.cst1808_added", addr=addr))
        self.update_cst1808_chart()
        self.refresh_device_snapshot()

    def close_cst1808_tab(self, index):
        if self.cst1808_tab.count() <= 1:
            QMessageBox.warning(self, tr("dlg.warning"), tr("dlg.keep_one_cst1808"))
            return
        removed = self.cst1808_devices.pop(index)
        self.cst1808_tab.removeTab(index)
        if self.cst1808_current_index >= len(self.cst1808_devices):
            self.cst1808_current_index = max(0, len(self.cst1808_devices) - 1)
        self.update_cst1808_chart()
        self.log_message(tr("log.cst1808_removed", addr=removed['addr_edit'].text()))
        self.refresh_device_snapshot()

    def on_cst1808_tab_changed(self, index):
        if index < 0 or index >= len(self.cst1808_devices):
            return
        self.cst1808_current_index = index
        self.refresh_device_snapshot()
        self.update_cst1808_chart()

    def apply_cst1808_names(self, tab):
        for dev in self.cst1808_devices:
            if dev['tab'] == tab:
                names = [edit.text().strip() or f"CH{i+1}" for i, edit in enumerate(dev['name_edits'])]
                dev['channel_names'] = names
                if self.cst1808_devices.index(dev) == self.cst1808_current_index:
                    self.update_cst1808_chart()
                self.log_message(tr("log.cst1808_names_updated"))
                self.refresh_device_snapshot()
                break

    def update_cst1808_chart(self):
        """按当前选中的电化学设备刷新折线图（速率与老化率）。"""
        if not self.cst1808_devices:
            self.chart_cst1808_combined.clear_chart()
            return
        idx = min(self.cst1808_current_index, len(self.cst1808_devices) - 1)
        self.cst1808_current_index = idx
        dev = self.cst1808_devices[idx]
        data = dev['data_records']
        names = []
        for n in dev['channel_names']:
            names.append(f"{dev['addr_edit'].text()}_{n}" + tr("ch.rate_suffix"))
            names.append(f"{dev['addr_edit'].text()}_{n}" + tr("ch.aging_suffix"))
        if not data:
            self.chart_cst1808_combined.clear_chart()
            self.chart_cst1808_combined.set_channel_names(names)
            return
        data = list(data)
        x_data = list(range(len(data)))
        y_data = [[] for _ in range(8)]
        for row in data:
            for i in range(8):
                y_data[i].append(row[i] if i < len(row) else 0.0)
        self.chart_cst1808_combined.set_full_data(x_data, y_data, names)


    def on_add_sensor_clicked(self):
        if self._initializing:
            return
        self.add_sensor_tab("02")

    def add_sensor_tab(self, address="02", names=None, materials_list=None, params_list=None, alloy_comp_list=None):
        self.sensor_tab.blockSignals(True)

        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(6)
        layout.setAlignment(Qt.AlignTop)
        sensor_font = self._sensor_font()

        addr_layout = QHBoxLayout()
        addr_lbl = QLabel(tr("dev.addr_label"))
        addr_lbl.setFont(sensor_font)
        addr_layout.addWidget(addr_lbl)
        addr_edit = QLineEdit(address)
        addr_edit.setMaximumWidth(60)
        addr_edit.setFixedHeight(FORM_CTRL_HEIGHT)
        addr_edit.setFont(sensor_font)
        addr_edit.setValidator(make_hex_addr_validator(addr_edit))
        addr_layout.addWidget(addr_edit)
        addr_layout.addStretch()
        layout.addLayout(addr_layout)

        table = QTableWidget(8, 6)
        table.setObjectName("sensorChannelTable")
        table.setFont(sensor_font)
        table.setHorizontalHeaderLabels([tr("sensor.col_ch"), tr("sensor.col_name"), tr("sensor.col_material"), tr("sensor.col_current"), tr("sensor.col_rate"), tr("sensor.col_custom")])
        table.verticalHeader().setVisible(False)
        table.setSelectionBehavior(QAbstractItemView.SelectItems)
        table.setSelectionMode(QAbstractItemView.NoSelection)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setFocusPolicy(Qt.NoFocus)
        table.setAlternatingRowColors(True)
        table.setShowGrid(True)
        header = table.horizontalHeader()
        header.setFont(sensor_font)
        header.setDefaultAlignment(Qt.AlignCenter)
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.Fixed)
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        header.setSectionResizeMode(3, QHeaderView.Fixed)
        header.setSectionResizeMode(4, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(5, QHeaderView.Fixed)
        table.setColumnWidth(1, 88)   # 名称列略收窄
        table.setColumnWidth(3, 82)   # 电流列略收窄
        table.setColumnWidth(5, 61)   # 自定义列略放宽
        table.setColumnHidden(4, True)  # 腐蚀速率列暂时隐藏
        table.verticalHeader().setDefaultSectionSize(FORM_CTRL_HEIGHT + 4)

        name_edits = []
        value_labels = []
        rate_labels = []
        material_combos = []
        custom_widgets = []
        default_names = names or [tr("sensor.default_ch_name", n=i+1) for i in range(8)]

        for i in range(8):
            ch_lbl = QLabel(f"Ch{i + 1}")
            ch_lbl.setFont(sensor_font)
            ch_lbl.setAlignment(Qt.AlignCenter)

            name_edit = QLineEdit(default_names[i] if i < len(default_names) else tr("sensor.default_ch_name", n=i+1))
            name_edit.setFont(sensor_font)
            name_edit.setFixedHeight(FORM_CTRL_HEIGHT)

            val_lbl = QLabel(tr("sensor.val_current", val=0.0))
            val_lbl.setFont(sensor_font)
            val_lbl.setStyleSheet(f"color: {THEME['primary']}; font-size: {self.ui_font_px}px; font-weight: 400;")
            val_lbl.setAlignment(Qt.AlignCenter)

            rate_lbl = QLabel(tr("sensor.val_rate", val=0.0))
            rate_lbl.setFont(sensor_font)
            rate_lbl.setStyleSheet(f"color: {THEME['danger']}; font-size: {self.ui_font_px}px; font-weight: 400;")
            rate_lbl.setAlignment(Qt.AlignCenter)
            rate_lbl.hide()

            material_combo = QComboBox()
            material_combo.setFont(sensor_font)
            material_combo.addItems(list(MATERIALS.keys()))
            material_combo.setCurrentText(DEFAULT_MATERIAL)
            material_combo.setFixedHeight(FORM_CTRL_HEIGHT)

            # 三个输入框隐藏，仅保留浅色「参数」按钮
            custom_container = QWidget()
            custom_layout = QHBoxLayout(custom_container)
            custom_layout.setContentsMargins(0, 0, 0, 0)
            custom_layout.setSpacing(0)
            m_edit = QLineEdit()
            n_edit = QLineEdit()
            rho_edit = QLineEdit()
            for ed in (m_edit, n_edit, rho_edit):
                ed.hide()
            calc_btn = QPushButton(tr("sensor.param_btn"))
            calc_btn.setObjectName("paramChipBtn")
            calc_btn.setIcon(app_icon("mdi.flask-outline", color=THEME["primary"]))
            calc_btn.setIconSize(QSize(11, 11))
            calc_btn.setFixedHeight(22)
            calc_btn.setFixedWidth(54)
            calc_btn.setCursor(Qt.PointingHandCursor)
            calc_btn.setToolTip(tr("sensor.param_tip"))
            calc_btn.setEnabled(True)
            calc_btn.setFocusPolicy(Qt.StrongFocus)
            custom_layout.addWidget(calc_btn, 0, Qt.AlignCenter)

            name_edits.append(name_edit)
            value_labels.append(val_lbl)
            rate_labels.append(rate_lbl)
            material_combos.append(material_combo)
            custom_widgets.append((custom_container, m_edit, n_edit, rho_edit, calc_btn))

            table.setCellWidget(i, 0, ch_lbl)
            table.setCellWidget(i, 1, name_edit)
            table.setCellWidget(i, 2, material_combo)
            table.setCellWidget(i, 3, val_lbl)
            table.setCellWidget(i, 4, rate_lbl)
            table.setCellWidget(i, 5, custom_container)

        layout.addWidget(table, 1)

        apply_btn = self._make_chip_btn(tr("dev.apply_names"), "mdi.check-circle-outline",
                                        lambda: self.apply_channel_names_for_tab(tab))
        layout.addWidget(apply_btn, 0, Qt.AlignLeft)

        sensor_info = {
            'tab': tab,
            'addr_lbl': addr_lbl,
            'addr_edit': addr_edit,
            'name_edits': name_edits,
            'material_combos': material_combos,
            'value_labels': value_labels,
            'rate_labels': rate_labels,
            'custom_widgets': custom_widgets,
            'data_records': deque(maxlen=MAX_CHART_RECORDS),
            'latest_values': None,
            'channel_names': [edit.text() for edit in name_edits],
            'saved_count': 0,
            'channel_materials': [DEFAULT_MATERIAL] * 8,
            'channel_params': [MATERIALS[DEFAULT_MATERIAL].copy() for _ in range(8)],
            'alloy_components': [[] for _ in range(8)],
        }
        self.sensors.append(sensor_info)

        for ch_idx, (_, _, _, _, calc_btn) in enumerate(custom_widgets):
            calc_btn.clicked.connect(
                lambda _checked=False, s_info=sensor_info, idx=ch_idx: self.show_custom_params_dialog(s_info, idx)
            )

        for ch_idx, combo in enumerate(material_combos):
            combo.currentTextChanged.connect(
                lambda text, idx=ch_idx, s_info=sensor_info: self.on_channel_material_changed(s_info, idx, text)
            )

        if materials_list:
            for ch_idx, mat_name in enumerate(materials_list):
                if ch_idx < 8:
                    combo = material_combos[ch_idx]
                    combo.blockSignals(True)
                    combo.setCurrentText(mat_name)
                    combo.blockSignals(False)
                    sensor_info['channel_materials'][ch_idx] = mat_name
                    if mat_name == "自定义合金":
                        container, m_edit, n_edit, rho_edit, calc_btn = custom_widgets[ch_idx]
                        calc_btn.setEnabled(True)
                        if params_list and ch_idx < len(params_list):
                            params = params_list[ch_idx]
                            sensor_info['channel_params'][ch_idx] = params
                            if params.get('M') is not None:
                                m_edit.setText(f"{params['M']:.3f}")
                            if params.get('n') is not None:
                                n_edit.setText(f"{params['n']:.3f}")
                            if params.get('rho') is not None:
                                rho_edit.setText(f"{params['rho']:.3f}")
                        if alloy_comp_list and ch_idx < len(alloy_comp_list):
                            sensor_info['alloy_components'][ch_idx] = alloy_comp_list[ch_idx]
                    else:
                        sensor_info['channel_params'][ch_idx] = MATERIALS[mat_name].copy()
                        container, m_edit, n_edit, rho_edit, calc_btn = custom_widgets[ch_idx]
                        calc_btn.setEnabled(True)

        idx = self.sensor_tab.addTab(tab, tr("sensor.tab_label", n=len(self.sensors)))
        self.sensor_tab.blockSignals(False)

        if len(self.sensors) > 1:
            QTimer.singleShot(50, lambda: self._safe_set_current(idx))
        else:
            self.sensor_tab.blockSignals(True)
            self.sensor_tab.setCurrentIndex(0)
            self.sensor_tab.blockSignals(False)
            self.current_sensor_index = 0
            self._update_chart_safe(0)

        self.log_message(tr("log.sensor_added", addr=address))
        self.refresh_device_snapshot()

    def show_custom_params_dialog(self, sensor_info, ch_idx):
        """打开自定义参数对话框；若当前不是自定义合金则自动切换。"""
        combo = sensor_info['material_combos'][ch_idx]
        if combo.currentText() != "自定义合金":
            combo.blockSignals(True)
            combo.setCurrentText("自定义合金")
            combo.blockSignals(False)
            sensor_info['channel_materials'][ch_idx] = "自定义合金"
            params = sensor_info.get('channel_params', [None] * 8)[ch_idx]
            if not params or not params.get('custom'):
                sensor_info['channel_params'][ch_idx] = {
                    "M": None, "n": None, "rho": None, "custom": True
                }

        params = sensor_info['channel_params'][ch_idx] or {}
        dialog = CustomChannelParamsDialog(
            self,
            M=params.get('M'),
            n=params.get('n'),
            rho=params.get('rho'),
            components=sensor_info['alloy_components'][ch_idx],
        )
        if dialog.exec_() == QDialog.Accepted:
            M, n, rho = dialog.get_result()
            if M is None:
                return
            sensor_info['alloy_components'][ch_idx] = dialog.get_components()
            sensor_info['channel_params'][ch_idx] = {"M": M, "n": n, "rho": rho, "custom": True}
            container, m_edit, n_edit, rho_edit, calc_btn = sensor_info['custom_widgets'][ch_idx]
            m_edit.setText(f"{M:.3f}")
            n_edit.setText(f"{n:.3f}")
            rho_edit.setText(f"{rho:.3f}")
            if sensor_info['data_records']:
                last_row = sensor_info['data_records'][-1]
                current = last_row[ch_idx] if ch_idx < len(last_row) else 0.0
                rate = calculate_corrosion_rate(current, M, n, rho)
                sensor_info['rate_labels'][ch_idx].setText(tr("sensor.val_rate", val=rate))
            self.log_message(tr("log.custom_params_updated", n=ch_idx+1, M=M, ne=n, rho=rho))

    def show_alloy_dialog(self, sensor_info, ch_idx):
        # 兼容旧调用：转发到参数对话框
        self.show_custom_params_dialog(sensor_info, ch_idx)

    def on_channel_material_changed(self, sensor_info, ch_idx, material_name):
        sensor_info['channel_materials'][ch_idx] = material_name
        container, m_edit, n_edit, rho_edit, calc_btn = sensor_info['custom_widgets'][ch_idx]
        calc_btn.setEnabled(True)
        if material_name == "自定义合金":
            try:
                M = float(m_edit.text()) if m_edit.text() else None
                n = float(n_edit.text()) if n_edit.text() else None
                rho = float(rho_edit.text()) if rho_edit.text() else None
            except (ValueError, TypeError):
                M = n = rho = None
            sensor_info['channel_params'][ch_idx] = {"M": M, "n": n, "rho": rho, "custom": True}
        else:
            params = MATERIALS[material_name].copy()
            if 'custom' in params:
                params.pop('custom')
            sensor_info['channel_params'][ch_idx] = params

        if sensor_info['data_records']:
            last_row = sensor_info['data_records'][-1]
            current = last_row[ch_idx] if ch_idx < len(last_row) else 0.0
            params = sensor_info['channel_params'][ch_idx]
            if params.get('M') is not None and params.get('n') is not None and params.get('rho') is not None:
                rate = calculate_corrosion_rate(current, params['M'], params['n'], params['rho'])
            else:
                rate = 0.0
            sensor_info['rate_labels'][ch_idx].setText(tr("sensor.val_rate", val=rate))

    def _safe_set_current(self, idx):
        if idx >= len(self.sensors):
            return
        self.sensor_tab.blockSignals(True)
        self.sensor_tab.setCurrentIndex(idx)
        self.sensor_tab.blockSignals(False)
        self.current_sensor_index = idx
        self._update_chart_safe(idx)

    def _update_chart_safe(self, idx):
        if idx >= len(self.sensors):
            return
        sensor = self.sensors[idx]
        data = sensor['data_records']
        if not data:
            self.chart_current.clear_chart()
            self.log_message(tr("log.switched_to_sensor_empty", n=idx+1))
            return
        x_data = list(range(len(data)))
        y_data = [[] for _ in range(8)]
        for row in data:
            for i in range(8):
                y_data[i].append(row[i] * 1e6)
        self.chart_current.set_full_data(x_data, y_data, sensor['channel_names'])
        self.log_message(tr("log.switched_to_sensor", n=idx+1, pts=len(data)))

    def close_sensor_tab(self, index):
        if self.sensor_tab.count() <= 1:
            QMessageBox.warning(self, tr("dlg.warning"), tr("dlg.keep_one_sensor"))
            return
        self.sensor_tab.blockSignals(True)
        removed = self.sensors.pop(index)
        self.sensor_tab.removeTab(index)
        if self.current_sensor_index >= len(self.sensors):
            self.current_sensor_index = len(self.sensors) - 1
        self.sensor_tab.blockSignals(False)
        self.sensor_tab.setCurrentIndex(self.current_sensor_index)
        self._update_chart_safe(self.current_sensor_index)
        self.log_message(tr("log.sensor_removed", addr=removed['addr_edit'].text()))
        self.refresh_device_snapshot()

    def on_tab_changed(self, index):
        if self._initializing or index < 0 or index >= len(self.sensors):
            return
        if self.sensor_tab.signalsBlocked():
            return
        self.current_sensor_index = index
        self.refresh_device_snapshot()
        self._update_chart_safe(index)

    def apply_channel_names_for_tab(self, tab):
        for idx, s in enumerate(self.sensors):
            if s['tab'] == tab:
                names = [edit.text().strip() or tr("sensor.default_ch_name", n=i+1) for i, edit in enumerate(s['name_edits'])]
                s['channel_names'] = names
                if idx == self.current_sensor_index:
                    self.chart_current.set_channel_names(names)
                self.log_message(tr("log.sensor_names_updated", n=idx+1))
                self.refresh_device_snapshot()
                break


    @pyqtSlot(int, list)
    def update_sensor_ui(self, idx, values):
        if idx >= len(self.sensors):
            return
        sensor = self.sensors[idx]
        for i, val in enumerate(values):
            if i < len(sensor['value_labels']):
                sensor['value_labels'][i].setText(tr("sensor.val_current", val=val*1e6))
                params = sensor['channel_params'][i]
                if params.get('M') is not None and params.get('n') is not None and params.get('rho') is not None:
                    rate = calculate_corrosion_rate(val, params['M'], params['n'], params['rho'])
                else:
                    rate = 0.0
                sensor['rate_labels'][i].setText(tr("sensor.val_rate", val=rate))
        sensor['data_records'].append(values)
        if idx == self.current_sensor_index and not getattr(self, "_charts_paused", False):
            if not self.chart_current.channel_names:
                self.chart_current.set_channel_names(sensor['channel_names'])
            self.chart_current.append_data_point([v*1e6 for v in values])

    @pyqtSlot(dict)
    def update_gps_ui(self, data):
        self.data_labels['data_time'].setText(data['timestamp'])
        lon, lat = data['lon'], data['lat']
        self.data_labels['data_lon'].setText(tr('loc.lon_east', val=lon) if lon >= 0 else tr('loc.lon_west', val=-lon))
        self.data_labels['data_lat'].setText(tr('loc.lat_north', val=lat) if lat >= 0 else tr('loc.lat_south', val=-lat))
        self.data_labels['data_alt'].setText(tr('loc.alt_m', val=data['alt']))
        self.data_labels['data_speed'].setText(tr('loc.speed_kn', val=data['speed']))
        self.data_labels['data_course'].setText(tr('loc.course_deg', val=data['course']))
        self.status_labels['status_fix'].setText(data['fix_status'])
        # 定位状态变化时才更新文字颜色
        prev = getattr(self, "_last_fix_status", None)
        if data['fix_status'] != prev:
            self._last_fix_status = data['fix_status']
            color = THEME['success'] if data['fix_status'] == "有效" else THEME['danger']
            self.status_labels['status_fix'].setStyleSheet(f"color: {color}; font-weight: 700;")
        self.status_labels['status_gps'].setText(str(data['gps_fix']))
        self.status_labels['status_gpsv'].setText(str(data['gps_visible']))
        self.status_labels['status_bd'].setText(str(data['bd_fix']))
        self.status_labels['status_bdv'].setText(str(data['bd_visible']))
        if hasattr(self, "sb_fix"):
            self.sb_fix.setText(tr("sb.fix", status=data['fix_status']))
            self.sb_fix.setProperty("state", "on" if data['fix_status'] in (tr("status.fix_valid"), "Valid", "有效") else "off")
            if data['fix_status'] != prev:
                self._refresh_btn_style(self.sb_fix)

    @pyqtSlot(list)
    def update_trail_ui(self, trail_points):
        if getattr(self, "_charts_paused", False):
            return
        self.map_canvas.update_trail(trail_points)

    @pyqtSlot(int, dict)
    def update_cst4816_ui(self, dev_idx, data_dict):
        """接收电阻探针数据；当前设备则刷新相关曲线。"""
        if dev_idx < 0 or dev_idx >= len(self.cst4816_devices):
            return
        dev = self.cst4816_devices[dev_idx]
        # 保存最新数据对象，供汇总与导出
        data_obj = CST4816Data()
        data_obj.er = data_dict.get('er', {})
        data_obj.temperature = data_dict.get('temperature', 0.0)
        data_obj.humidity = data_dict.get('humidity', 0.0)
        data_obj.salt_rate = data_dict.get('salt_rate', 0.0)
        data_obj.uv = data_dict.get('uv', 0.0)
        data_obj.valid = bool(data_dict.get('valid', True))
        dev['data'] = data_obj

        rates = []
        for i in range(1, 11):
            if i in data_obj.er:
                rates.append(data_obj.er[i].get('rate', 0.0))
            else:
                rates.append(0.0)
        dev['data_records'].append(rates)

        if dev_idx == self.cst4816_current_index and not getattr(self, "_charts_paused", False):
            self.chart_cst4816.append_data_point(rates)
            if not self.chart_cst4816.channel_names:
                names = [f"{dev['addr_edit'].text()}_{n}" for n in dev['channel_names']]
                self.chart_cst4816.set_channel_names(names)
            now_ts = time.time()
            if now_ts - self._last_env_chart_ts >= ENV_CHART_INTERVAL_S:
                self._last_env_chart_ts = now_ts
                self.chart_temp.append_data_point([data_obj.temperature])
                self.chart_hum.append_data_point([data_obj.humidity])
                self.chart_salt.append_data_point([data_obj.salt_rate])
                self.chart_uv.append_data_point([data_obj.uv])

    @pyqtSlot(int, dict)
    def update_cst1808_ui(self, dev_idx, data_dict):
        if dev_idx < 0 or dev_idx >= len(self.cst1808_devices):
            return
        dev = self.cst1808_devices[dev_idx]
        data_obj = CST1808Data()
        data_obj.ch = data_dict.get('ch', {})
        data_obj.valid = bool(data_dict.get('valid', True))
        # 缺少老化率时按阻抗补算
        for ch_idx, ch in data_obj.ch.items():
            if 'aging' not in ch and 'hf_imp' in ch:
                data_obj._calc_aging(ch_idx)
        dev['data'] = data_obj

        combined = []
        for i in range(1, 5):
            if i in data_obj.ch:
                ch = data_obj.ch[i]
                combined.append(ch.get('rate', 0.0))
                combined.append(ch.get('aging', 0.0))
            else:
                combined.append(0.0)
                combined.append(0.0)
        dev['data_records'].append(combined)

        if dev_idx == self.cst1808_current_index and not getattr(self, "_charts_paused", False):
            self.chart_cst1808_combined.append_data_point(combined)
            if not self.chart_cst1808_combined.channel_names:
                names = []
                for n in dev['channel_names']:
                    names.append(f"{dev['addr_edit'].text()}_{n}" + tr("ch.rate_suffix"))
                    names.append(f"{dev['addr_edit'].text()}_{n}" + tr("ch.aging_suffix"))
                self.chart_cst1808_combined.set_channel_names(names)


    def read_loop(self):
        self._read_cycle = 0
        while self.running and (self.demo_mode or (self.serial_port and self.serial_port.is_open)):
            try:
                self._read_cycle += 1
                cycle = self._read_cycle
                snap = self._get_device_snapshot()

                # 定位
                gps = self.read_gps()
                gps_valid = gps is not None and gps.valid
                if gps_valid:
                    self.gps_data = gps
                    lat, lon = to_map_coords(gps.latitude, gps.longitude)
                    self.trail_points.append((lat, lon, gps.timestamp, gps.altitude))
                    gps_data = {
                        'timestamp': gps.timestamp,
                        'lat': lat, 'lon': lon,
                        'alt': gps.altitude,
                        'speed': gps.speed,
                        'course': gps.course,
                        'fix_status': tr("status.fix_valid"),
                        'gps_fix': gps.gps_fix,
                        'gps_visible': gps.gps_visible,
                        'bd_fix': gps.bd_fix,
                        'bd_visible': gps.bd_visible
                    }
                    now_ts = time.time()
                    if now_ts - self._last_gps_ui_emit_ts >= 0.35:
                        self.gps_data_signal.emit(gps_data)
                        self._last_gps_ui_emit_ts = now_ts
                    if now_ts - self._last_trail_emit_ts >= (MAP_UI_INTERVAL_MS / 1000.0):
                        # 传完整轨迹，由地图画布抽稀绘制并自动框选
                        self.trail_update_signal.emit(list(self.trail_points))
                        self._last_trail_emit_ts = now_ts
                else:
                    invalid_data = {
                        'timestamp': datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        'lat': 0.0, 'lon': 0.0, 'alt': 0.0,
                        'speed': 0.0, 'course': 0.0,
                        'fix_status': tr("status.fix_invalid"),
                        'gps_fix': 0, 'gps_visible': 0,
                        'bd_fix': 0, 'bd_visible': 0
                    }
                    now_ts = time.time()
                    if now_ts - self._last_gps_ui_emit_ts >= 0.5:
                        self.gps_data_signal.emit(invalid_data)
                        self._last_gps_ui_emit_ts = now_ts

                if not self.running:
                    break

                # 电阻探针：当前选中设备每周期读取，其余按 BACKGROUND_SAMPLE_EVERY 降频
                addrs = snap.get("cst4816", [])
                sel = snap.get("sel_4816", 0)
                for idx, addr in enumerate(addrs):
                    if not self.running:
                        break
                    if idx != sel and (cycle % BACKGROUND_SAMPLE_EVERY) != 0:
                        continue
                    data = self.read_cst4816_device(addr)
                    if data and idx < len(self.cst4816_devices):
                        self.cst4816_devices[idx]['data'] = data
                        self.cst4816_signal.emit(idx, {
                            'er': data.er,
                            'temperature': data.temperature,
                            'humidity': data.humidity,
                            'salt_rate': data.salt_rate,
                            'uv': data.uv,
                            'valid': data.valid,
                        })

                if not self.running:
                    break

                addrs = snap.get("cst1808", [])
                sel = snap.get("sel_1808", 0)
                for idx, addr in enumerate(addrs):
                    if not self.running:
                        break
                    if idx != sel and (cycle % BACKGROUND_SAMPLE_EVERY) != 0:
                        continue
                    data = self.read_cst1808_device(addr)
                    if data and idx < len(self.cst1808_devices):
                        self.cst1808_devices[idx]['data'] = data
                        self.cst1808_signal.emit(idx, {
                            'ch': data.ch,
                            'valid': data.valid,
                        })

                if not self.running:
                    break

                addrs = snap.get("sensors", [])
                sel = snap.get("sel_sensor", 0)
                for idx, addr in enumerate(addrs):
                    if not self.running:
                        break
                    if idx != sel and (cycle % BACKGROUND_SAMPLE_EVERY) != 0:
                        continue
                    sensor_vals = self.read_current_sensor(addr)
                    if sensor_vals is not None and idx < len(self.sensors):
                        self.sensors[idx]['latest_values'] = sensor_vals
                        self.sensor_data_signal.emit(idx, sensor_vals)

                # 汇总本周期记录
                self.build_global_record(gps_valid)
                time.sleep(LIVE_LOOP_SLEEP_S if not self.demo_mode else DEMO_LOOP_SLEEP_S)
            except Exception as e:
                if self.running:
                    self.log_message(tr("log.read_loop_error", err=e))
                    self.log_message(traceback.format_exc().splitlines()[-1])
                time.sleep(0.5)
        self.log_message(tr("log.read_loop_exit"))

    # Voyage start epoch: vessel starts at 85% of the demo route
    # 85% of 45 648 s ≈ 38 801 s elapsed at startup.
    _DEMO_T0 = time.time() - 38_801.0

    # Route waypoints (lat, lon) for Japan → Bering Sea great-circle track.
    # Vessel travels WP0 → WP1 → WP2 at a constant speed; positions are
    # interpolated along the great-circle arc between consecutive waypoints
    # so the rendered track looks like a natural ocean route.
    _ROUTE_WPS = [
        (29.5,   122.0),   # WP0: East China Sea, SE of Shanghai
        (30.5,   130.5),   # WP1: south of Kyushu (Tokara Strait)
        (33.5,   136.5),   # WP2: south of Kii Peninsula (Kuroshio)
        (35.6,   141.0),   # WP3: off Boso Peninsula, Pacific entry
        (42.1,   152.0),   # WP4: NW Pacific, NE of Japan
        (56.0,  -168.8),   # WP5: Bering Sea entrance
    ]
    # Great-circle distances (km) between consecutive waypoints
    _ROUTE_SEG_KM = [826, 657, 474, 1194, 3189]
    _ROUTE_TOTAL_KM = 6340.0
    _ROUTE_SPEED_KMH = 500.0                   # demo speed (visually fast)
    _ROUTE_DURATION_S = (_ROUTE_TOTAL_KM / _ROUTE_SPEED_KMH) * 3600.0  # ~45 648 s

    @staticmethod
    def _slerp(lat0, lon0, lat1, lon1, frac):
        """Great-circle interpolation between two (lat, lon) points."""
        phi0, lam0 = math.radians(lat0), math.radians(lon0)
        phi1, lam1 = math.radians(lat1), math.radians(lon1)
        x0 = math.cos(phi0) * math.cos(lam0)
        y0 = math.cos(phi0) * math.sin(lam0)
        z0 = math.sin(phi0)
        x1 = math.cos(phi1) * math.cos(lam1)
        y1 = math.cos(phi1) * math.sin(lam1)
        z1 = math.sin(phi1)
        dot = max(-1.0, min(1.0, x0 * x1 + y0 * y1 + z0 * z1))
        omega = math.acos(dot)
        if omega < 1e-9:
            return lat0, lon0
        s0 = math.sin((1.0 - frac) * omega) / math.sin(omega)
        s1 = math.sin(frac * omega) / math.sin(omega)
        xi = s0 * x0 + s1 * x1
        yi = s0 * y0 + s1 * y1
        zi = s0 * z0 + s1 * z1
        lat_i = math.degrees(math.asin(max(-1.0, min(1.0, zi))))
        lon_i = math.degrees(math.atan2(yi, xi))
        return lat_i, lon_i

    def _demo_gps(self, t=None):
        """Return a simulated GPS fix along the Japan → Bering Sea route.

        Position is interpolated on the great-circle arc so the track on
        the map forms a smooth, geographically realistic curved line.
        After the vessel reaches the final waypoint it holds position there.
        """
        gps = GPSData()
        t_abs = time.time() if t is None else float(t)

        from datetime import datetime as _dts
        sim_dt = _dts.fromtimestamp(t_abs)
        gps.year, gps.month, gps.day = sim_dt.year, sim_dt.month, sim_dt.day
        gps.hour, gps.minute, gps.second = sim_dt.hour, sim_dt.minute, sim_dt.second
        gps.timestamp = sim_dt.strftime("%Y-%m-%d %H:%M:%S")

        # Elapsed seconds since voyage start, clamped to route duration
        elapsed = max(0.0, t_abs - self._DEMO_T0)
        elapsed = min(elapsed, self._ROUTE_DURATION_S)

        # Distance covered so far (km)
        km_done = (elapsed / self._ROUTE_DURATION_S) * self._ROUTE_TOTAL_KM

        # Identify which segment the vessel is on
        cum = 0.0
        lat, lon = self._ROUTE_WPS[-1]
        for seg_idx, seg_km in enumerate(self._ROUTE_SEG_KM):
            if km_done <= cum + seg_km:
                seg_frac = (km_done - cum) / seg_km
                wp_a = self._ROUTE_WPS[seg_idx]
                wp_b = self._ROUTE_WPS[seg_idx + 1]
                lat, lon = self._slerp(wp_a[0], wp_a[1], wp_b[0], wp_b[1], seg_frac)
                break
            cum += seg_km

        # Add micro-perturbation: realistic navigation jitter (< 0.01°)
        jitter_lat = 0.004 * math.sin(elapsed / 137.0) + 0.002 * math.sin(elapsed / 53.0)
        jitter_lon = 0.005 * math.cos(elapsed / 109.0) + 0.002 * math.cos(elapsed / 41.0)
        gps.latitude  = lat + jitter_lat
        raw_lon = lon + jitter_lon
        # Unwrap to [WP0_lon, WP0_lon+360) so longitude is monotone eastward
        wp0_lon = self._ROUTE_WPS[0][1]   # 122.0 (East China Sea)
        while raw_lon < wp0_lon - 5:   raw_lon += 360
        while raw_lon > wp0_lon + 365: raw_lon -= 360
        gps.longitude = raw_lon

        SPD_MS = self._ROUTE_SPEED_KMH / 3.6
        gps.altitude = 8.0 + 1.5 * math.sin(elapsed / 120.0) + 0.3 * math.sin(elapsed / 35.0)
        gps.speed    = SPD_MS + 0.4 * math.sin(elapsed / 90.0) + 0.1 * math.sin(elapsed / 23.0)

        # Instantaneous course: bearing from previous position
        eps = 60.0
        lat_prev, lon_prev = self._slerp(
            self._ROUTE_WPS[0][0], self._ROUTE_WPS[0][1],
            self._ROUTE_WPS[-1][0], self._ROUTE_WPS[-1][1],
            max(0.0, elapsed - eps) / self._ROUTE_DURATION_S
        )
        d_lat = gps.latitude  - lat_prev
        d_lon = gps.longitude - lon_prev
        gps.course = (math.degrees(math.atan2(d_lon, d_lat)) + 360.0) % 360.0

        gps.gps_fix, gps.gps_visible = 8, 12
        gps.bd_fix,  gps.bd_visible  = 6, 10
        gps.lon_dir = "W" if gps.longitude < 0 else "E"
        gps.lat_dir = "N"
        gps.valid = True
        return gps

    def _demo_cst4816(self, t=None):
        data = CST4816Data()
        t = time.time() if t is None else float(t)
        # Each probe has a base corrosion rate staggered across 15–45 μm/a
        # with two overlapping sine waves for a natural-looking fluctuation.
        _base_rates = [15, 18, 21, 24, 27, 30, 33, 36, 39, 42]
        for i in range(1, 11):
            base = _base_rates[i - 1]
            rate = (base
                    + 2.5 * math.sin(t / 7.0 + i * 0.9)
                    + 1.0 * math.sin(t / 2.3 + i * 1.7))
            data.parse_er_rate(i, max(10.0, rate))
            data.parse_er_loss(i, 2.0 + i * 0.3 + 0.1 * math.sin(t / 30.0 + i))
            data.parse_er_remain(i, max(50.0, 95.0 - i * 0.8 - 0.05 * t % 20))
            data.parse_er_ratio(i, 1.0 + 0.005 * i)
            data.parse_er_refres(i, 48.0 + i * 0.4)
        # Temperature: near-flat ~20.45 °C, tiny thermal noise only
        data.temperature = (20.45
                            + 0.03 * math.sin(t / 180.0)
                            + 0.01 * math.sin(t / 11.0 + 0.7))
        # Relative humidity: near-flat ~86 %RH
        data.humidity = (86.0
                         + 0.8 * math.sin(t / 150.0 + 0.5)
                         + 0.2 * math.sin(t / 17.0  + 1.3))
        # Salt deposition rate: near-flat ~75 mg/m²·d
        data.salt_rate = (75.0
                          + 1.5 * math.sin(t / 120.0 + 1.2)
                          + 0.5 * math.sin(t / 23.0  + 0.4))
        # UV irradiance: near-flat ~15 W/m²
        data.uv = (15.0
                   + 0.8 * math.sin(t / 100.0 + 0.8)
                   + 0.2 * math.sin(t / 14.0  + 2.1))
        data.valid = True
        return data

    def _demo_cst1808(self, t=None):
        data = CST1808Data()
        t = time.time() if t is None else float(t)
        # Channel base parameters staggered to look like four different
        # coating specimens at slightly different degradation stages.
        _ocp_base  = [-0.48, -0.52, -0.56, -0.61]   # V vs SCE
        _rate_base = [0.018, 0.028, 0.040, 0.055]    # mm/a
        _cd_base   = [0.6,   1.0,   1.6,   2.2]      # μA/cm²
        _hf_base   = [3.2e5, 2.0e5, 1.1e5, 5.5e4]   # Ω (HF impedance)
        _lf_base   = [1.6e6, 1.0e6, 6.0e5, 3.0e5]   # Ω (LF impedance)
        for ch in range(1, 5):
            ci = ch - 1
            ocp  = (_ocp_base[ci]
                    + 0.030 * math.sin(t / 9.0  + ci * 1.1)
                    + 0.010 * math.sin(t / 2.5  + ci * 0.7))
            rate = (_rate_base[ci]
                    + 0.008 * math.sin(t / 11.0 + ci * 1.3)
                    + 0.003 * math.sin(t / 3.0  + ci * 0.9))
            cd   = (_cd_base[ci]
                    + 0.20  * math.sin(t / 8.0  + ci * 1.5)
                    + 0.08  * math.sin(t / 2.1  + ci * 0.4))
            hf   = (_hf_base[ci]
                    + _hf_base[ci] * 0.12 * math.sin(t / 13.0 + ci * 1.2)
                    + _hf_base[ci] * 0.05 * math.sin(t / 3.5  + ci * 0.6))
            lf   = (_lf_base[ci]
                    + _lf_base[ci] * 0.10 * math.sin(t / 17.0 + ci * 1.4)
                    + _lf_base[ci] * 0.04 * math.sin(t / 4.0  + ci * 0.8))
            data.parse_ocp(ch, ocp)
            data.parse_rate(ch, max(0.005, rate))
            data.parse_cd(ch, max(0.1, cd))
            data.parse_hf(ch, max(1e4, hf))
            data.parse_lf(ch, max(1e5, lf))
            data._calc_aging(ch)
        data.valid = True
        return data

    def _demo_current_sensor(self, t=None):
        t = time.time() if t is None else float(t)
        # 8 channels: base currents 1.0–5.5 μA, staggered with two-tone ripple
        _bases = [1.0, 1.5, 2.2, 2.8, 3.5, 4.0, 4.7, 5.3]  # μA
        return [
            1e-6 * max(0.1, _bases[i]
                       + 0.40 * math.sin(t / 5.5 + i * 1.1)
                       + 0.15 * math.sin(t / 1.8 + i * 0.7))
            for i in range(8)
        ]

    def _ensure_demo_devices(self):
        """演示模式下确保各类设备至少存在一台。"""
        self._initializing = True
        try:
            if not self.cst4816_devices:
                self.add_cst4816_device("10")
            if not self.cst1808_devices:
                self.add_cst1808_device("20")
            if not self.sensors:
                self.add_sensor_tab("02")
        finally:
            self._initializing = False

    def _auto_start_demo(self):
        if self.demo_mode and not self.running:
            self.connect_device()

    def _seed_demo_history(self, points=60, dt=3.0):
        """预填一段模拟历史数据，便于打开后立即看到曲线。
        若启动时已从本地文件恢复轨迹，则保留文件轨迹并与后续采集衔接。"""
        now = time.time()
        x_data = [k * dt for k in range(points)]

        # Always regenerate the full voyage history when demo starts.
        # Previous trail data (from a real run or prior demo) is discarded so
        # the blue line always follows the demo route skirting south of Japan.
        TRAIL_PTS = 400
        elapsed_total = now - self._DEMO_T0   # seconds already sailed
        trail_dt = max(1.0, elapsed_total / TRAIL_PTS)
        trail = []
        from datetime import datetime as _dt
        for k in range(TRAIL_PTS):
            t_k = self._DEMO_T0 + k * trail_dt
            gps = self._demo_gps(t_k)
            lat_k, lon_k = to_map_coords(gps.latitude, gps.longitude)
            ts_k = _dt.fromtimestamp(t_k).strftime('%Y-%m-%d %H:%M:%S')
            trail.append((lat_k, lon_k, ts_k, gps.altitude))
        self.trail_points = deque(trail[-MAX_TRAIL_POINTS:], maxlen=MAX_TRAIL_POINTS)
        if hasattr(self, "map_canvas"):
            self.map_canvas.update_trail(list(self.trail_points))
            self.map_canvas.show_route_preview(self._ROUTE_WPS)

        last_gps = self._demo_gps(now)
        lat, lon = to_map_coords(last_gps.latitude, last_gps.longitude)
        self.gps_data = last_gps
        self.update_gps_ui({
            'timestamp': last_gps.timestamp,
            'lat': lat, 'lon': lon,
            'alt': last_gps.altitude,
            'speed': last_gps.speed,
            'course': last_gps.course,
            'fix_status': "有效",
            'gps_fix': last_gps.gps_fix,
            'gps_visible': last_gps.gps_visible,
            'bd_fix': last_gps.bd_fix,
            'bd_visible': last_gps.bd_visible,
        })

        # 电阻探针及环境量
        if self.cst4816_devices:
            idx = min(self.cst4816_current_index, len(self.cst4816_devices) - 1)
            dev = self.cst4816_devices[idx]
            er_series = [[] for _ in range(10)]
            temp_s, hum_s, salt_s, uv_s = [], [], [], []
            records = []
            for k in range(points):
                t = now - (points - 1 - k) * dt
                data = self._demo_cst4816(t)
                rates = []
                for i in range(1, 11):
                    rate = data.er[i].get('rate', 0.0)
                    er_series[i - 1].append(rate)
                    rates.append(rate)
                records.append(rates)
                temp_s.append(data.temperature)
                hum_s.append(data.humidity)
                salt_s.append(data.salt_rate)
                uv_s.append(data.uv)
            dev['data_records'] = deque(records[-MAX_CHART_RECORDS:], maxlen=MAX_CHART_RECORDS)
            names = [f"{dev['addr_edit'].text()}_{n}" for n in dev['channel_names']]
            self.chart_cst4816.start_time = now - (points - 1) * dt
            self.chart_cst4816.set_full_data(x_data, er_series, names)
            self.chart_temp.start_time = now - (points - 1) * dt
            self.chart_hum.start_time = now - (points - 1) * dt
            self.chart_salt.start_time = now - (points - 1) * dt
            self.chart_uv.start_time = now - (points - 1) * dt
            self.chart_temp.set_full_data(x_data, [temp_s], [tr("ch.temperature")])
            self.chart_hum.set_full_data(x_data, [hum_s], [tr("ch.humidity")])
            self.chart_salt.set_full_data(x_data, [salt_s], [tr("ch.salt")])
            self.chart_uv.set_full_data(x_data, [uv_s], [tr("ch.uv")])

        # 电化学曲线
        if self.cst1808_devices:
            idx = min(self.cst1808_current_index, len(self.cst1808_devices) - 1)
            dev = self.cst1808_devices[idx]
            series = [[] for _ in range(8)]
            records = []
            for k in range(points):
                t = now - (points - 1 - k) * dt
                data = self._demo_cst1808(t)
                combined = []
                for i in range(1, 5):
                    ch = data.ch.get(i, {})
                    combined.append(ch.get('rate', 0.0))
                    combined.append(ch.get('aging', 0.0))
                records.append(combined)
                for j, v in enumerate(combined):
                    series[j].append(v)
            dev['data_records'] = deque(records[-MAX_CHART_RECORDS:], maxlen=MAX_CHART_RECORDS)
            names = []
            for n in dev['channel_names']:
                names.append(f"{dev['addr_edit'].text()}_{n}" + tr("ch.rate_suffix"))
                names.append(f"{dev['addr_edit'].text()}_{n}" + tr("ch.aging_suffix"))
            self.chart_cst1808_combined.start_time = now - (points - 1) * dt
            self.chart_cst1808_combined.set_full_data(x_data, series, names)

        # 电流通道曲线
        if self.sensors:
            idx = min(self.current_sensor_index, len(self.sensors) - 1)
            sensor = self.sensors[idx]
            series = [[] for _ in range(8)]
            records = []
            last_vals = None
            for k in range(points):
                t = now - (points - 1 - k) * dt
                vals = self._demo_current_sensor(t)
                last_vals = vals
                records.append(vals)
                for i, v in enumerate(vals):
                    series[i].append(v * 1e6)
            sensor['data_records'] = deque(records[-MAX_CHART_RECORDS:], maxlen=MAX_CHART_RECORDS)
            sensor['latest_values'] = last_vals
            self.chart_current.start_time = now - (points - 1) * dt
            self.chart_current.set_full_data(x_data, series, sensor['channel_names'])
            if last_vals is not None:
                for i, val in enumerate(last_vals):
                    if i < len(sensor['value_labels']):
                        sensor['value_labels'][i].setText(f"{val * 1e6:.6f} μA")
                        params = sensor['channel_params'][i]
                        if params.get('M') is not None and params.get('n') is not None and params.get('rho') is not None:
                            rate = calculate_corrosion_rate(val, params['M'], params['n'], params['rho'])
                        else:
                            rate = 0.0
                        sensor['rate_labels'][i].setText(tr("sensor.val_rate", val=rate))

    def read_gps(self):
        if self.demo_mode:
            return self._demo_gps()
        try:
            with self.lock:
                if not self.serial_port or not self.serial_port.is_open:
                    return None
                self._flush_serial_input()
                cmd = struct.pack('>BBHH', 0x02, 0x03, 0x0012, 0x16)
                crc = crc16(cmd)
                cmd += struct.pack('<H', crc)
                self.serial_port.write(cmd)
                if SERIAL_TURNAROUND_S > 0:
                    time.sleep(SERIAL_TURNAROUND_S)
                expected = 1 + 1 + 1 + 44 + 2
                resp = self._serial_read_exact(expected)
                if len(resp) != expected:
                    return None
                if struct.unpack('<H', resp[-2:])[0] != crc16(resp[:-2]):
                    return None
                data = resp[3:3 + 44]
                regs = [struct.unpack('>H', data[i:i + 2])[0] for i in range(0, 44, 2)]
                gps = GPSData()
                gps.parse_from_registers(regs)
                return gps
        except Exception:
            return None

    def _flush_serial_input(self):
        if not self.serial_port:
            return
        try:
            self.serial_port.reset_input_buffer()
        except Exception:
            try:
                self.serial_port.flushInput()
            except Exception:
                pass

    def _serial_read_exact(self, nbytes, deadline_s=None):
        """按超时读取指定字节数，避免固定 sleep 空等。调用方须已持有 self.lock。"""
        if not self.serial_port:
            return b""
        if deadline_s is None:
            deadline_s = SERIAL_IO_DEADLINE_S
        buf = bytearray()
        deadline = time.time() + deadline_s
        while len(buf) < nbytes and time.time() < deadline:
            need = nbytes - len(buf)
            try:
                chunk = self.serial_port.read(need)
            except Exception:
                break
            if chunk:
                buf.extend(chunk)
            elif not buf:
                time.sleep(0.001)
            else:
                time.sleep(0.0005)
        return bytes(buf)

    def read_floats(self, addr, reg, count):
        if self.demo_mode:
            return None  # 演示模式由模拟函数单独提供数据
        try:
            with self.lock:
                if not self.serial_port or not self.serial_port.is_open:
                    return None
                self._flush_serial_input()
                cmd = struct.pack('>BBHH', addr, 0x03, reg, count * 2)
                crc = crc16(cmd)
                cmd += struct.pack('<H', crc)
                self.serial_port.write(cmd)
                if SERIAL_TURNAROUND_S > 0:
                    time.sleep(SERIAL_TURNAROUND_S)
                expected = 1 + 1 + 1 + count * 4 + 2
                # 批量越大，总等待略放宽
                deadline = min(1.2, SERIAL_IO_DEADLINE_S + count * 0.004)
                resp = self._serial_read_exact(expected, deadline_s=deadline)
                if len(resp) != expected:
                    return None
                if struct.unpack('<H', resp[-2:])[0] != crc16(resp[:-2]):
                    return None
                data = resp[3:3 + count * 4]
                floats = []
                for i in range(count):
                    val = struct.unpack('>f', data[i * 4:(i + 1) * 4])[0]
                    if math.isnan(val) or math.isinf(val):
                        val = struct.unpack('<f', data[i * 4:(i + 1) * 4])[0]
                    floats.append(val)
                return floats
        except Exception:
            return None

    def read_cst4816_device(self, addr):
        """读取一台电阻探针设备数据；失败返回空。"""
        if self.demo_mode:
            return self._demo_cst4816()
        try:
            all_vals = []
            batch_size = 20
            total_count = 58
            for start in range(0, total_count, batch_size):
                count = min(batch_size, total_count - start)
                reg = 0x4600 + start * 2
                vals = self.read_floats(addr, reg, count)
                if vals and len(vals) == count:
                    all_vals.extend(vals)
                else:
                    return None
            if len(all_vals) != total_count:
                return None
            data = CST4816Data()
            for er_idx in range(1, 11):
                base = (er_idx - 1) * 5
                data.parse_er_rate(er_idx, all_vals[base])
                data.parse_er_loss(er_idx, all_vals[base + 1])
                data.parse_er_remain(er_idx, all_vals[base + 2])
                data.parse_er_ratio(er_idx, all_vals[base + 3])
                data.parse_er_refres(er_idx, all_vals[base + 4])
            data.temperature = all_vals[53]
            data.humidity = all_vals[54]
            data.salt_rate = all_vals[51]
            data.uv = all_vals[56]
            data.valid = True
            return data
        except Exception:
            return None

    def read_cst1808_device(self, addr):
        """读取一台电化学监测设备数据；失败返回空。"""
        if self.demo_mode:
            return self._demo_cst1808()
        try:
            data = CST1808Data()
            for ch in range(1, 5):
                reg = 0x2F00 + (ch - 1) * 0x0A
                vals = self.read_floats(addr, reg, 5)
                if not vals or len(vals) != 5:
                    return None
                data.parse_ocp(ch, vals[0])
                data.parse_rate(ch, vals[1])
                data.parse_cd(ch, vals[2])
                data.parse_hf(ch, vals[3])
                data.parse_lf(ch, vals[4])
            data.valid = True
            return data
        except Exception:
            return None

    def read_current_sensor(self, addr):
        if self.demo_mode:
            return self._demo_current_sensor()
        try:
            with self.lock:
                if not self.serial_port or not self.serial_port.is_open:
                    return None
                self._flush_serial_input()
                cmd = struct.pack('>BBHH', addr, 0x03, 0x0001, 0x0010)
                crc = crc16(cmd)
                cmd += struct.pack('<H', crc)
                self.serial_port.write(cmd)
                if SERIAL_TURNAROUND_S > 0:
                    time.sleep(SERIAL_TURNAROUND_S)
                expected = 1 + 1 + 1 + 32 + 2
                resp = self._serial_read_exact(expected)
                if len(resp) != expected:
                    return None
                if struct.unpack('<H', resp[-2:])[0] != crc16(resp[:-2]):
                    return None
                data = resp[3:3 + 32]
                big_ok = True
                big = []
                for i in range(8):
                    try:
                        val = struct.unpack('>f', data[i * 4:(i + 1) * 4])[0]
                        if math.isnan(val) or math.isinf(val):
                            big_ok = False
                            break
                        big.append(val)
                    except Exception:
                        big_ok = False
                        break
                little_ok = True
                little = []
                for i in range(8):
                    try:
                        val = struct.unpack('<f', data[i * 4:(i + 1) * 4])[0]
                        if math.isnan(val) or math.isinf(val):
                            little_ok = False
                            break
                        little.append(val)
                    except Exception:
                        little_ok = False
                        break
                if big_ok and not little_ok:
                    return big
                if little_ok and not big_ok:
                    return little
                if big_ok and little_ok:
                    return little if max(abs(v) for v in little) < max(abs(v) for v in big) * 0.5 else big
                return None
        except Exception:
            return None

    def build_global_record(self, gps_valid):
        with self.lock:
            timestamp = self.gps_data.timestamp if gps_valid and self.gps_data else datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            lat = self.gps_data.latitude if gps_valid and self.gps_data else 0.0
            lon = self.gps_data.longitude if gps_valid and self.gps_data else 0.0
            alt = self.gps_data.altitude if gps_valid and self.gps_data else 0.0
            speed = self.gps_data.speed if gps_valid and self.gps_data else 0.0
            course = self.gps_data.course if gps_valid and self.gps_data else 0.0

            current_vals = []
            for sensor in self.sensors:
                last = sensor.get('latest_values')
                if last is None:
                    if sensor['data_records']:
                        last = sensor['data_records'][-1]
                    else:
                        last = [0.0] * 8
                for ch_idx in range(8):
                    current = last[ch_idx] if ch_idx < len(last) else 0.0
                    params = sensor['channel_params'][ch_idx]
                    if params.get('M') is not None and params.get('n') is not None and params.get('rho') is not None:
                        rate = calculate_corrosion_rate(current, params['M'], params['n'], params['rho'])
                    else:
                        rate = 0.0
                    current_vals.append(current)
                    current_vals.append(rate)

            cst4816_vals = []
            for dev in self.cst4816_devices:
                if dev['data'].valid:
                    data = dev['data']
                    for i in range(1, 11):
                        ch = data.er.get(i, {})
                        cst4816_vals.extend([
                            ch.get('rate', 0.0),
                            ch.get('loss', 0.0),
                            ch.get('remain', 0.0),
                            ch.get('ratio', 0.0),
                            ch.get('ref_res', 0.0)
                        ])
                    cst4816_vals.extend([
                        data.temperature,
                        data.humidity,
                        data.salt_rate,
                        data.uv
                    ])
                else:
                    cst4816_vals.extend([0.0] * 54)

            cst1808_vals = []
            for dev in self.cst1808_devices:
                if dev['data'].valid:
                    data = dev['data']
                    for i in range(1, 5):
                        ch = data.ch.get(i, {})
                        cst1808_vals.extend([
                            ch.get('ocp', 0.0),
                            ch.get('rate', 0.0),
                            ch.get('cd', 0.0),
                            ch.get('hf_imp', 0.0),
                            ch.get('lf_imp', 0.0),
                            ch.get('aging', 0.0)
                        ])
                else:
                    cst1808_vals.extend([0.0] * 24)

            record = (timestamp, lat, lon, alt, speed, course) + tuple(current_vals) + tuple(cst4816_vals) + tuple(cst1808_vals)
            self.global_records.append(record)
            if len(self.global_records) > 100000:
                # 防止内存无限增长：保留未保存部分 + 最近缓冲
                keep_from = max(0, self.global_saved_count - 1000)
                self.global_records = self.global_records[keep_from:]
                self.global_saved_count = max(0, self.global_saved_count - keep_from)


    def save_all_data(self):
        """主线程触发：拷贝待写记录后交后台线程落盘，避免卡界面。"""
        with self.lock:
            if self._save_busy:
                self._save_pending = True
                return
            if not self.global_records:
                return
            if self.global_saved_count >= len(self.global_records):
                return
            new_records = list(self.global_records[self.global_saved_count:])
            saved_to = len(self.global_records)
            # 表头依赖当前设备布局，须在主线程侧快照
            header = self._build_csv_header()
            data_dir = self.data_dir
            self._save_busy = True
            self._save_pending = False

        self._save_thread = threading.Thread(
            target=self._save_all_data_worker,
            args=(new_records, saved_to, header, data_dir),
            daemon=True,
        )
        self._save_thread.start()

    def _build_csv_header(self):
        header = [tr('csv.time'), tr('csv.lat'), tr('csv.lon'), tr('csv.alt'), tr('csv.speed'), tr('csv.course')]
        for idx, sensor in enumerate(self.sensors):
            sensor_name = tr("csv.sensor_prefix", n=idx+1)
            for ch_idx, ch_name in enumerate(sensor['channel_names']):
                header.append(tr("csv.ch_current", sensor=sensor_name, ch=ch_name))
                header.append(tr("csv.ch_rate", sensor=sensor_name, ch=ch_name))
        for idx, dev in enumerate(self.cst4816_devices):
            prefix = f"CST4816_{dev['addr_edit'].text()}"
            for i in range(1, 11):
                header.extend([
                    tr("csv.er_rate", prefix=prefix, i=i),
                    tr("csv.er_loss", prefix=prefix, i=i),
                    tr("csv.er_remain", prefix=prefix, i=i),
                    tr("csv.er_ratio", prefix=prefix, i=i),
                    tr("csv.er_refres", prefix=prefix, i=i),
                ])
            header.extend([
                tr("csv.temperature", prefix=prefix),
                tr("csv.humidity", prefix=prefix),
                tr("csv.salt", prefix=prefix),
                tr("csv.uv", prefix=prefix),
            ])
        for idx, dev in enumerate(self.cst1808_devices):
            prefix = f"CST1808_{dev['addr_edit'].text()}"
            for i in range(1, 5):
                header.extend([
                    tr("csv.ocp", prefix=prefix, i=i),
                    tr("csv.corr_rate", prefix=prefix, i=i),
                    tr("csv.cd", prefix=prefix, i=i),
                    tr("csv.hf", prefix=prefix, i=i),
                    tr("csv.lf", prefix=prefix, i=i),
                    tr("csv.aging", prefix=prefix, i=i),
                ])
        return header

    def _save_all_data_worker(self, new_records, saved_to, header, data_dir):
        date_str = datetime.now().strftime("%Y-%m-%d")
        filename = os.path.join(data_dir, f"trail_{date_str}.csv")
        file_exists = os.path.isfile(filename)
        wrote = 0
        try:
            with open(filename, 'a', newline='', encoding='utf-8-sig') as f:
                writer = csv.writer(f)
                if not file_exists:
                    writer.writerow(header)
                for rec in new_records:
                    if len(rec) != len(header):
                        self.log_message(tr("log.data_col_mismatch", got=len(rec), expected=len(header)))
                        continue
                    writer.writerow(rec)
                    wrote += 1
            with self.lock:
                self.global_saved_count = saved_to
            if wrote:
                self.log_message(tr("log.data_saved", n=wrote, path=filename))
        except Exception as e:
            self.log_message(tr("log.data_save_fail", err=e))
        finally:
            rerun = False
            with self.lock:
                self._save_busy = False
                if self._save_pending:
                    self._save_pending = False
                    rerun = True
            if rerun:
                self.save_again_signal.emit()


    def connect_device(self):
        self.connect_btn.setEnabled(False)
        if self.demo_mode:
            self._ensure_demo_devices()
            self.refresh_device_snapshot()
            self._seed_demo_history()
            self._set_connect_btn_connected(True)
            self.status_labels["status_conn"].setText(tr("status.demo_connected"))
            self.status_labels["status_conn"].setStyleSheet(f"color: {THEME['success']}; font-weight: 700;")
            self.running = True
            self.read_thread = threading.Thread(target=self.read_loop, daemon=True)
            self.read_thread.start()
            self.start_auto_save()
            self.log_message(tr("log.demo_started"))
            return

        port = self.port_combo.currentText()
        if not port or port in (tr("conn.no_port"), "无可用串口"):
            self.connect_btn.setEnabled(True)
            self.disconnect_btn.setEnabled(False)
            QMessageBox.warning(self, tr("dlg.warning"), tr("dlg.no_port"))
            return
        baud = int(self.baud_combo.currentText())
        parity_text = self.parity_combo.currentText()
        parity = serial.PARITY_NONE if parity_text in ('无校验', 'None') else (serial.PARITY_ODD if parity_text in ('奇校验', 'Odd') else serial.PARITY_EVEN)
        try:
            self.serial_port = serial.Serial(
                port, baudrate=baud, bytesize=8, parity=parity, stopbits=1,
                timeout=SERIAL_BYTE_TIMEOUT_S, write_timeout=1.0,
            )
            self._flush_serial_input()
            try:
                self.serial_port.reset_output_buffer()
            except Exception:
                try:
                    self.serial_port.flushOutput()
                except Exception:
                    pass
            self.refresh_device_snapshot()
            self._set_connect_btn_connected(True)
            self.status_labels["status_conn"].setText(tr("status.connected"))
            self.status_labels["status_conn"].setStyleSheet(f"color: {THEME['success']}; font-weight: 700;")
            self.running = True
            self.read_thread = threading.Thread(target=self.read_loop, daemon=True)
            self.read_thread.start()
            self.start_auto_save()
            self.log_message(tr("log.serial_connected", port=port))
        except Exception as e:
            self.log_message(f"Serial connect failed: {e}")
            QMessageBox.critical(self, tr("dlg.error"), tr("dlg.port_open_error", err=str(e)))
            self.serial_port = None
            self.connect_btn.setEnabled(True)
            self.disconnect_btn.setEnabled(False)

    def disconnect_device(self):
        self.running = False
        # 先等读线程退出，再关串口，避免竞态
        if self.read_thread and self.read_thread.is_alive():
            self.read_thread.join(timeout=3)
        self.read_thread = None
        if self.serial_port:
            try:
                self.serial_port.close()
            except Exception:
                pass
            self.serial_port = None
        self._set_connect_btn_connected(False)
        self.stop_auto_save()
        self.log_message(tr("log.serial_disconnected") if not self.demo_mode else tr("log.demo_disconnected"))

        for _k in ('data_time','data_lon','data_lat','data_alt','data_speed','data_course'):
            self.data_labels[_k].setText(tr('loc.placeholder'))

        self.status_labels['status_conn'].setText(tr("status.disconnected"))
        self.status_labels['status_conn'].setStyleSheet(f"color: {THEME['danger']}; font-weight: 700;")
        self.status_labels['status_fix'].setText(tr("status.fix_invalid"))
        self.status_labels['status_fix'].setStyleSheet(f"color: {THEME['danger']}; font-weight: 700;")
        self.status_labels['status_gps'].setText("0")
        self.status_labels['status_gpsv'].setText("0")
        self.status_labels['status_bd'].setText("0")
        self.status_labels['status_bdv'].setText("0")
        if hasattr(self, "sb_fix"):
            self.sb_fix.setText(tr("sb.fix_none"))
            self.sb_fix.setProperty("state", "off")
            self._refresh_btn_style(self.sb_fix)

    def start_auto_save(self):
        try:
            interval = int(self.save_interval_edit.text())
            if interval < 1:
                interval = 1
        except (ValueError, TypeError):
            interval = self.default_save_interval
        self.save_timer.setInterval(interval * 1000)
        self.save_timer.start()
        self.save_status_label.setText(tr("settings.save_status_running", n=interval))
        self.save_status_label.setStyleSheet(f"color: {THEME['success']};")
        self.log_message(tr("log.auto_save_started", n=interval))

    def stop_auto_save(self):
        self.save_timer.stop()
        self.save_status_label.setText(tr("settings.save_status_stopped"))
        self.save_status_label.setStyleSheet(f"color: {THEME['text_muted']};")
        self.log_message(tr("log.auto_save_stopped"))

    def apply_save_interval(self):
        try:
            interval = int(self.save_interval_edit.text())
            if interval < 1:
                interval = 1
            self.save_timer.setInterval(interval * 1000)
            self.save_status_label.setText(tr("settings.save_interval_set", n=interval))
            self.log_message(tr("log.save_interval_changed", n=interval))
        except ValueError:
            QMessageBox.warning(self, tr("dlg.error"), tr("dlg.invalid_interval"))

    def clear_trail(self):
        self.trail_points.clear()
        self.map_canvas.update_trail([])
        with self.lock:
            self.global_records.clear()
            self.global_saved_count = 0
        for sensor in self.sensors:
            sensor['data_records'].clear()
            sensor['latest_values'] = None
            sensor['saved_count'] = 0
            for lbl in sensor['value_labels']:
                lbl.setText(tr("sensor.val_current", val=0.0))
            for lbl in sensor['rate_labels']:
                lbl.setText(tr("sensor.val_rate", val=0.0))
        for dev in self.cst4816_devices:
            dev['data_records'].clear()
            dev['data'] = CST4816Data()
        for dev in self.cst1808_devices:
            dev['data_records'].clear()
            dev['data'] = CST1808Data()
        self.chart_current.clear_chart()
        self.chart_cst4816.clear_chart()
        self.chart_cst1808_combined.clear_chart()
        self.chart_temp.clear_chart()
        self.chart_hum.clear_chart()
        self.chart_salt.clear_chart()
        self.chart_uv.clear_chart()
        QMessageBox.information(self, tr("dlg.info"), tr("dlg.clear_ok"))
        self.log_message(tr("log.trail_cleared"))

    def reset_map_view(self):
        self.map_canvas._auto_fit = True
        self.map_canvas.reset_view()
        self.log_message(tr("log.map_reset"))

    def refresh_ports(self):
        self.port_combo.clear()
        if self.demo_mode:
            self.port_combo.addItem(tr("conn.demo_port"))
            return
        ports = serial.tools.list_ports.comports()
        for port in ports:
            self.port_combo.addItem(port.device)
        if self.port_combo.count() == 0:
            self.port_combo.addItem(tr("conn.no_port"))

    def toggle_connection(self):
        """按当前状态执行连接或断开。"""
        if self.running:
            self.disconnect_device()
        else:
            self.connect_device()

    def load_from_files(self, silent_if_missing=False):
        """启动或手动恢复：读取当日本地 CSV 中的 GPS，转为地图坐标后绘入轨迹。
        之后采集线程继续 append，与历史点衔接为完整航迹（无需联网）。"""
        date_str = datetime.now().strftime("%Y-%m-%d")
        filename = os.path.join(self.data_dir, f"trail_{date_str}.csv")
        if not os.path.isfile(filename):
            if not silent_if_missing:
                self.log_message(tr("log.trail_file_missing", name=os.path.basename(filename)))
            return
        try:
            restored = []
            with open(filename, 'r', encoding='utf-8-sig') as f:
                reader = csv.reader(f)
                header = next(reader, None)
                if not header or len(header) < 3:
                    self.log_message(tr("log.trail_bad_header"))
                    return
                for row in reader:
                    if len(row) < 3:
                        continue
                    try:
                        lat = float(row[1])
                        lon = float(row[2])
                        alt = float(row[3]) if len(row) > 3 and row[3] else 0.0
                        if abs(lat) > 0.0001 and abs(lon) > 0.0001:
                            # CSV 存 WGS84；显示层与实时采集统一为地图坐标
                            mlat, mlon = to_map_coords(lat, lon)
                            restored.append((mlat, mlon, row[0], alt))
                    except (ValueError, TypeError):
                        continue
            if restored:
                self.trail_points = deque(restored[-MAX_TRAIL_POINTS:], maxlen=MAX_TRAIL_POINTS)
                self.map_canvas.update_trail(list(self.trail_points))
                self.log_message(tr("log.trail_restored", n=len(self.trail_points)))
            else:
                self.log_message(tr("log.trail_no_valid"))
        except Exception as e:
            self.log_message(tr("log.trail_restore_fail", err=e))

    def export_all_csv(self):
        self.save_all_data()
        QMessageBox.information(self, tr("dlg.info"), tr("dlg.export_ok"))

    def closeEvent(self, event):
        self.running = False
        try:
            self.save_config()
            self.save_all_data()
        except Exception as e:
            print(f"[error] Auto-save on close failed: {e}")
        if self.read_thread and self.read_thread.is_alive():
            self.read_thread.join(timeout=2)
        # 等待后台写盘结束，避免退出时丢末尾数据
        if self._save_thread and self._save_thread.is_alive():
            self._save_thread.join(timeout=5)
            # 若关闭瞬间又积压了待写记录，再同步落一次
            try:
                if not self._save_busy:
                    self.save_all_data()
                    if self._save_thread and self._save_thread.is_alive():
                        self._save_thread.join(timeout=5)
            except Exception:
                pass
        if self.serial_port:
            try:
                self.serial_port.close()
            except Exception:
                pass
            self.serial_port = None
        self.save_timer.stop()
        if hasattr(self, "_snapshot_timer"):
            self._snapshot_timer.stop()
        try:
            self.gps_data_signal.disconnect()
            self.sensor_data_signal.disconnect()
            self.trail_update_signal.disconnect()
            self.cst4816_signal.disconnect()
            self.cst1808_signal.disconnect()
        except (TypeError, RuntimeError):
            pass
        event.accept()

if __name__ == '__main__':
    _i18n.load_resources()
    _i18n.set_language("en_US")
    parser = argparse.ArgumentParser(description=APP_NAME)
    parser.add_argument("--demo", action="store_true", help="Demo mode (no hardware, uses simulated data)")
    args, qt_args = parser.parse_known_args()

    # 工作目录固定到程序目录，保证配置与数据目录路径稳定
    try:
        os.chdir(get_app_dir())
    except Exception:
        pass

    # 登记应用标识（须在创建界面应用对象之前）
    ensure_windows_app_id()

    # 启用高分屏缩放
    # 下列属性须在创建应用对象前设置
    if hasattr(Qt, "AA_EnableHighDpiScaling"):
        QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    if hasattr(Qt, "AA_UseHighDpiPixmaps"):
        QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)

    app = QApplication([sys.argv[0]] + qt_args)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(tr("app.org"))
    _app_icon = build_app_window_icon()
    app.setWindowIcon(_app_icon)
    _app_font = QFont("Segoe UI")
    _app_font.setPixelSize(DEFAULT_UI_FONT_PX)
    app.setFont(_app_font)
    tip_pal = app.palette()
    tip_pal.setColor(QPalette.ToolTipBase, QColor("#DBEAFE"))
    tip_pal.setColor(QPalette.ToolTipText, QColor("#1E3A8A"))
    app.setPalette(tip_pal)
    app.setStyleSheet(APP_TOOLTIP_STYLE)
    # 预热提示框，避免首次显示样式跳动
    def _warmup_tooltip():
        QToolTip.showText(QPoint(-20000, -20000), " ")
        QToolTip.hideText()
    QTimer.singleShot(0, _warmup_tooltip)
    qta.set_defaults(color=THEME["primary"])
    window = GPSMainWindow()
    window.setWindowIcon(_app_icon)
    # 启动时最大化窗口
    window.setWindowState(window.windowState() | Qt.WindowMaximized)
    window.showMaximized()
    QTimer.singleShot(0, window.showMaximized)
    QTimer.singleShot(220, window._equalize_chart_layout)
    sys.exit(app.exec_())