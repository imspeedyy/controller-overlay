"""Transparent, borderless, always-on-top DualSense controller overlay.

Setup:  pip install PySide6 pygame-ce
Run:    python overlay.py          drag = left mouse, resize = scroll wheel, menu = right-click
        python overlay.py --lock   click-through (use once it's placed; quit with Ctrl+C in the terminal)
Rocket League must be in Borderless (or Windowed) mode for overlays to show on top.
"""
import os, sys, json
from PIL import Image, ImageChops, ImageOps
from pathlib import Path
os.environ["SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS"] = "1"  # keep reading the pad while the game has focus
os.environ["SDL_VIDEODRIVER"] = "dummy"                   # pygame is only used for input, no window
import pygame
from pygame._sdl2 import controller as sdl
from PySide6.QtCore import Qt, QTimer, QPointF, QRectF, QSize
from PySide6.QtGui import QPainter, QColor, QPen, QPixmap, QImage, QFontDatabase
from PySide6.QtWidgets import (QApplication, QWidget, QVBoxLayout, QHBoxLayout,
                               QLabel, QPushButton, QSlider, QDialog, QFrame,
                               QGridLayout, QColorDialog, QScrollArea, QSizePolicy,
                               QCheckBox)

# ---- look: change these ----
HI = "#ff3b4a"
GLOW = 170           # contact shadow strength (0-255)
STICK_TRAVEL = 10    # how far the sticks move, in photo pixels
START_SCALE = 1.0    # 1.0 = photo size (476 px wide); scroll wheel resizes
SYMBOL = {"triangle": "#3df0b0", "circle": "#ff5d6c", "cross": "#5b9bff", "square": "#ff6ee0"}

W, H = 476, 395
ASSET_DIR = Path(__file__).resolve().parent / "assets"
PS5_ASSET_DIR = ASSET_DIR / "controllers" / "ps5"


def rgba(color, alpha):
    shade = QColor(color)
    shade.setAlpha(max(0, min(255, int(alpha))))
    return shade


# our name -> SDL controller button (DualSense: cross=A, circle=B, square=X, triangle=Y)
BTN = {"cross": "A", "circle": "B", "square": "X", "triangle": "Y", "create": "BACK", "options": "START",
       "ps": "GUIDE", "l3": "LEFTSTICK", "r3": "RIGHTSTICK", "l1": "LEFTSHOULDER", "r1": "RIGHTSHOULDER",
       "up": "DPAD_UP", "down": "DPAD_DOWN", "left": "DPAD_LEFT", "right": "DPAD_RIGHT", "pad": "TOUCHPAD"}
def rgba(c, a=None):
    c = QColor(c); c.setAlpha(GLOW if a is None else a); return c


def tinted(sprite, color, opacity=255):
    image = QPixmap(sprite)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    painter.drawPixmap(0, 0, sprite)
    painter.setCompositionMode(QPainter.CompositionMode_SourceIn)
    shade = QColor(color)
    shade.setAlpha(opacity)
    painter.fillRect(image.rect(), shade)
    painter.end()
    return image


def rgb_color(value):
    if (not isinstance(value, (tuple, list)) or len(value) != 3
            or any(type(channel) is not int or not 0 <= channel <= 255 for channel in value)):
        raise ValueError("RGB colors must contain three integer channels from 0 to 255.")
    return tuple(value)


def css_rgb(color):
    return "rgb(%d, %d, %d)" % color


def qcolor_rgb(color):
    shade = QColor(color)
    if not shade.isValid():
        raise ValueError("Invalid UI color.")
    return shade.getRgb()[:3]


def image_from_pixmap(sprite):
    source = sprite.toImage().convertToFormat(QImage.Format_RGBA8888)
    return Image.frombytes(
        "RGBA", (source.width(), source.height()), bytes(source.constBits()), "raw", "RGBA",
        source.bytesPerLine(), 1)


def rgb_recolor(source, color):
    color = rgb_color(color)
    luminance = ImageOps.grayscale(source)
    channels = tuple(
        luminance.point(lambda value, channel=channel: round(channel * (0.4 + 0.6 * value / 255)))
        for channel in color
    )
    recolored = Image.merge("RGB", channels)
    recolored.putalpha(source.getchannel("A"))
    return recolored


def recolored_asset(sprite, color, alpha_mask=None):
    source_image = image_from_pixmap(sprite)
    recolored = rgb_recolor(source_image, color)
    if alpha_mask is not None:
        mask = image_from_pixmap(alpha_mask).getchannel("A")
        if mask.size != source_image.size:
            raise ValueError("Controller part and color mask dimensions do not match.")
        recolored = Image.composite(recolored, source_image, mask)
    width, height = recolored.size
    image = QImage(recolored.tobytes(), width, height, width * 4, QImage.Format_RGBA8888)
    return QPixmap.fromImage(image.copy())


def recolored_body(base, masks, colors):
    source = image_from_pixmap(base)
    result = source.copy()
    if not masks:
        return QPixmap(base)
    for channel in ("primary", "secondary"):
        mask = image_from_pixmap(masks[channel]).getchannel("A")
        if mask.size != source.size:
            raise ValueError("Controller shell and color mask dimensions do not match.")
        mask = ImageChops.multiply(mask, source.getchannel("A"))
        if mask.getbbox() is None:
            raise ValueError("Controller color mask does not cover any shell pixels.")
        colorized = rgb_recolor(source, colors[channel])
        result = Image.composite(colorized, result, mask)
    for region in ("lower_left", "lower_right", "stick_surround_l", "stick_surround_r"):
        if region not in masks.get("parts", {}):
            continue
        mask = image_from_pixmap(masks["parts"][region]).getchannel("A")
        if mask.size != source.size:
            raise ValueError("Controller shell and lower-part mask dimensions do not match.")
        mask = ImageChops.multiply(mask, source.getchannel("A"))
        colorized = rgb_recolor(source, colors["primary"])
        result = Image.composite(colorized, result, mask)
    result.putalpha(source.getchannel("A"))
    image = QImage(result.tobytes(), result.width, result.height,
                   result.width * 4, QImage.Format_RGBA8888)
    return QPixmap.fromImage(image.copy())


def masked_asset(sprite, alpha_mask):
    source = image_from_pixmap(sprite)
    mask = image_from_pixmap(alpha_mask).getchannel("A")
    if source.size != mask.size:
        raise ValueError("Controller part and active mask dimensions do not match.")
    source.putalpha(ImageChops.multiply(source.getchannel("A"), mask))
    image = QImage(source.tobytes(), source.width, source.height,
                   source.width * 4, QImage.Format_RGBA8888)
    return QPixmap.fromImage(image.copy())


def ensure_ui_font():
    if any(family.casefold() == "segoe ui" for family in QFontDatabase.families()):
        return
    font_path = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / "segoeui.ttf"
    if not font_path.is_file():
        print("Segoe UI font file is unavailable; using the platform's default font.")
        return
    if QFontDatabase.addApplicationFont(str(font_path)) < 0:
        print("Could not register Segoe UI; using the platform's default font.")


def skin(model, name, label, size, face, dpad, sticks, triggers, bumpers, touchpad, small, system,
         custom=False):
    if model == "ps5":
        directory = (PS5_ASSET_DIR / "original" if name == "original"
                     else PS5_ASSET_DIR / "skins" / name)
    else:
        directory = ASSET_DIR / "controllers" / model / name
    return {
        "model": model,
        "name": name,
        "label": label,
        "custom": custom,
        "directory": directory,
        "file": directory / "shell.png",
        "size": size,
        "face": face,
        "dpad": dpad,
        "sticks": sticks,
        "triggers": triggers,
        "bumpers": bumpers,
        "touchpad": touchpad,
        "small": small,
        "system": system,
    }


SKINS = {
    "ps5-original": skin("ps5", "original", "Original PS5", (476, 395),
        {"triangle": (390, 132), "square": (354, 167), "circle": (426, 168), "cross": (390, 203)},
        {"up": (76, 129, 26, 28), "down": (77, 177, 26, 28),
         "left": (52, 154, 28, 26), "right": (104, 154, 28, 26)},
        {"l": (165, 234), "r": (316, 234)}, {"l": (58, 19, 63, 59), "r": (359, 19, 63, 59)},
        {"l": (60, 78, 62, 16), "r": (360, 78, 62, 16)}, (148, 96, 184, 90),
        {"create": (120, 98, 14, 30), "options": (346, 98, 14, 30)}, (240, 233)),
    "ps5-violet": skin("ps5", "ps5-violet", "Violet", (492, 342),
        {"triangle": (398, 45), "square": (358, 81), "circle": (434, 82), "cross": (398, 118)},
        {"up": (86, 59, 24, 26), "down": (86, 111, 24, 26), "left": (62, 85, 26, 24), "right": (111, 85, 26, 24)},
        {"l": (164, 155), "r": (320, 155)}, {"l": (62, 0, 57, 48), "r": (373, 0, 57, 48)},
        {"l": (125, 45, 28, 28), "r": (350, 45, 28, 28)}, (142, 17, 211, 91),
        {"create": (124, 56, 12, 19), "options": (357, 56, 12, 19)}, (240, 178)),
    "ps5-pink": skin("ps5", "ps5-pink", "Pink", (478, 375),
        {"triangle": (383, 114), "square": (346, 151), "circle": (419, 151), "cross": (383, 185)},
        {"up": (85, 120, 23, 27), "down": (85, 170, 23, 27), "left": (59, 145, 27, 24), "right": (111, 145, 27, 24)},
        {"l": (153, 211), "r": (312, 211)}, {"l": (50, 0, 55, 84), "r": (373, 0, 55, 84)},
        {"l": (120, 86, 22, 23), "r": (350, 86, 22, 23)}, (138, 59, 199, 105),
        {"create": (121, 88, 14, 22), "options": (348, 88, 14, 22)}, (239, 216)),
    "ps5-custom": skin("ps5", "ps5-custom", "Custom nameplate", (481, 375),
        {"triangle": (388, 78), "square": (352, 116), "circle": (423, 116), "cross": (388, 151)},
        {"up": (87, 107, 22, 28), "down": (87, 158, 22, 28), "left": (60, 133, 27, 24), "right": (113, 133, 27, 24)},
        {"l": (158, 201), "r": (314, 201)}, {"l": (54, 0, 55, 64), "r": (372, 0, 55, 64)},
        {"l": (124, 55, 20, 24), "r": (353, 55, 20, 24)}, (143, 54, 195, 106),
        {"create": (125, 58, 13, 23), "options": (352, 58, 13, 23)}, (240, 207), custom=True),
    "ps4-red-white": skin("ps4", "ps4-red-white", "Red / white", (409, 302),
        {"triangle": (299, 95), "square": (272, 123), "circle": (333, 123), "cross": (300, 151)},
        {"up": (87, 110, 17, 22), "down": (87, 151, 17, 22), "left": (66, 130, 22, 17), "right": (108, 130, 22, 17)},
        {"l": (140, 175), "r": (270, 175)}, {"l": (56, 11, 60, 52), "r": (294, 11, 60, 52)},
        {"l": (112, 65, 20, 20), "r": (294, 65, 20, 20)}, (138, 56, 133, 80),
        {"create": (112, 71, 13, 20), "options": (296, 71, 13, 20)}, (204, 179)),
    "ps4-black": skin("ps4", "ps4-black", "Custom nameplate", (478, 355),
        {"triangle": (388, 95), "square": (352, 138), "circle": (423, 138), "cross": (388, 181)},
        {"up": (86, 117, 24, 27), "down": (86, 168, 24, 27), "left": (58, 143, 27, 24), "right": (112, 143, 27, 24)},
        {"l": (157, 211), "r": (315, 211)}, {"l": (52, 0, 58, 53), "r": (368, 0, 58, 53)},
        {"l": (125, 54, 20, 21), "r": (350, 54, 20, 21)}, (155, 64, 164, 99),
        {"create": (127, 58, 13, 21), "options": (347, 58, 13, 21)}, (239, 211), custom=True),
    "xbox-black": skin("xbox", "xbox-black", "Black", (493, 412),
        {"triangle": (371, 153), "square": (338, 191), "circle": (405, 192), "cross": (371, 228)},
        {"up": (181, 240, 29, 30), "down": (181, 285, 29, 30), "left": (158, 263, 29, 29), "right": (203, 263, 29, 29)},
        {"l": (119, 184), "r": (307, 263)}, {"l": (91, 0, 66, 75), "r": (336, 0, 66, 75)},
        {"l": (128, 78, 50, 16), "r": (315, 78, 50, 16)}, (212, 85, 69, 92),
        {"create": (208, 183, 20, 18), "options": (268, 183, 20, 18)}, (246, 128)),
    "xbox-red-white": skin("xbox", "xbox-red-white", "Red / white", (402, 343),
        {"triangle": (304, 121), "square": (276, 150), "circle": (331, 151), "cross": (304, 179)},
        {"up": (156, 207, 19, 24), "down": (156, 247, 19, 24), "left": (135, 227, 24, 18), "right": (177, 227, 24, 18)},
        {"l": (100, 154), "r": (255, 219)}, {"l": (64, 8, 63, 66), "r": (278, 8, 63, 66)},
        {"l": (103, 76, 50, 16), "r": (249, 76, 50, 16)}, (179, 91, 47, 61),
        {"create": (149, 124, 17, 17), "options": (235, 124, 17, 17)}, (202, 112)),
    "xbox-koi": skin("xbox", "xbox-koi", "Koi pattern", (481, 406),
        {"triangle": (366, 135), "square": (331, 164), "circle": (399, 164), "cross": (365, 195)},
        {"up": (174, 221, 28, 29), "down": (174, 267, 28, 29), "left": (150, 244, 29, 24), "right": (196, 244, 29, 24)},
        {"l": (111, 164), "r": (303, 245)}, {"l": (55, 0, 71, 77), "r": (354, 0, 71, 77)},
        {"l": (125, 76, 50, 16), "r": (305, 76, 50, 16)}, (187, 69, 111, 109),
        {"create": (197, 175, 20, 18), "options": (265, 175, 20, 18)}, (240, 111), custom=True),
}

MODEL_NAMES = {"ps5": "PS5", "ps4": "PS4", "xbox": "XBOX"}
MODEL_BASE_SKINS = {"ps5": "ps5-original", "ps4": "ps4-red-white", "xbox": "xbox-red-white"}
MODEL_CUSTOM_SKINS = {
    model: [name for name, info in SKINS.items() if info["model"] == model and info["custom"]]
    for model in MODEL_NAMES
}
COLOR_PALETTE = ((128, 128, 128), (112, 71, 212), (216, 42, 168), (213, 41, 60),
                 (53, 216, 255), (242, 242, 242), (21, 22, 26), (180, 20, 36))
MODEL_LAYER_DIR = {
    model: ASSET_DIR / "controllers" / model / "layers"
    for model in MODEL_NAMES
}


def load_skin(name):
    info = SKINS[name]
    if info["model"] == "ps5":
        root = PS5_ASSET_DIR if info["name"] == "original" else info["directory"]
        path = root / "base" / "body.png"
    else:
        path = (info["directory"] / "layers" / "base.png" if info["custom"]
                else MODEL_LAYER_DIR[info["model"]] / "base.png")
    pixmap = QPixmap(str(path))
    if pixmap.isNull():
        raise RuntimeError("Could not load controller base artwork: " + str(path))
    return pixmap


def load_skin_parts(name):
    info = SKINS[name]
    is_ps5 = info["model"] == "ps5"
    if is_ps5:
        root = PS5_ASSET_DIR if info["name"] == "original" else info["directory"]
        parts_root = root / "parts"
        sticks_root = root / "sticks"
        overlays_root = root / "pressed"
    else:
        root = (info["directory"] if info["custom"] else MODEL_LAYER_DIR[info["model"]])
        parts_root = root / "parts"
        sticks_root = parts_root
        overlays_root = root / "overlays"

    def pixmap(path):
        image = QPixmap(str(path))
        if image.isNull():
            raise RuntimeError("Could not load controller input asset: " + str(path))
        return image

    parts = {
        "face": {key: pixmap(parts_root / "face" / f"{key}.png") for key in SKINS[name]["face"]},
        "dpad": {key: pixmap(parts_root / "dpad" / f"{key}.png") for key in SKINS[name]["dpad"]},
        "dpad_backing": (pixmap(parts_root / "dpad" / "backing.png") if is_ps5 else None),
        "dpad_backing_origin": (0, 0) if is_ps5 else None,
        "sticks": {key: pixmap(sticks_root / "caps" / f"{key}.png" if is_ps5
                               else sticks_root / "sticks" / f"{key}.png")
                   for key in SKINS[name]["sticks"]},
        "wells": {key: pixmap(sticks_root / "wells" / f"{key}.png" if is_ps5
                              else sticks_root / "wells" / f"{key}.png")
                  for key in SKINS[name]["sticks"]},
        "triggers": {key: pixmap(parts_root / "triggers" / f"{key}.png") for key in SKINS[name]["triggers"]},
        "bumpers": {key: pixmap(parts_root / "bumpers" / f"{key}.png" if is_ps5
                                else parts_root / "buttons" / f"{key}.png")
                    for key in SKINS[name]["bumpers"]},
        "small": {key: pixmap(parts_root / "small" / f"{key}.png" if is_ps5
                              else parts_root / "buttons" / f"{key}.png")
                  for key in SKINS[name]["small"]},
        "touchpad": pixmap(parts_root / "touchpad" / "pad.png" if is_ps5
                           else parts_root / "touchpad.png"),
        "system": pixmap(parts_root / "system" / "ps.png" if is_ps5
                         else parts_root / "system.png"),
    }
    parts["overlays"] = {
        "face": {key: pixmap(overlays_root / "face" / f"{key}.png") for key in SKINS[name]["face"]},
        "dpad": {key: pixmap(overlays_root / "dpad" / f"{key}.png") for key in SKINS[name]["dpad"]},
        "sticks": {key: pixmap(overlays_root / "sticks" / f"{key}.png") for key in ("l3", "r3")},
        "triggers": {key: pixmap(overlays_root / "triggers" / f"{key}.png") for key in ("l", "r")},
        "bumpers": {key: pixmap(overlays_root / "bumpers" / f"{key}.png") for key in ("l", "r")},
        "small": {key: pixmap(overlays_root / "small" / f"{key}.png") for key in SKINS[name]["small"]},
        "touchpad": pixmap(overlays_root / "touchpad" / "pad.png" if is_ps5
                           else overlays_root / "touchpad.png"),
        "system": pixmap(overlays_root / "system" / "ps.png" if is_ps5
                         else overlays_root / "system.png"),
    }
    return parts


def load_skin_masks(name):
    info = SKINS[name]
    if info["custom"] or (info["model"] == "ps5" and info["name"] != "original"):
        return {}
    root = (PS5_ASSET_DIR / "masks" if info["model"] == "ps5"
            else MODEL_LAYER_DIR[info["model"]] / "masks")
    body_root = root / "body" if info["model"] == "ps5" else root
    masks = {}
    for channel in ("primary", "secondary"):
        image = QPixmap(str(body_root / f"{channel}.png"))
        if image.isNull():
            raise RuntimeError("Could not load controller color mask: " + str(body_root / f"{channel}.png"))
        masks[channel] = image
    if info["model"] == "ps5":
        masks["parts"] = {}
        for key in ("l1", "r1", "lower_left", "lower_right", "ps", "touchpad",
                    "stick_surround_l", "stick_surround_r"):
            path = root / "parts" / f"{key}.png"
            image = QPixmap(str(path))
            if image.isNull():
                raise RuntimeError("Could not load controller part color mask: " + str(path))
            masks["parts"][key] = image
    return masks


class SettingsMenu(QDialog):
    def __init__(self, owner):
        super().__init__(owner)
        ensure_ui_font()
        self.owner = owner
        self.setWindowTitle("Controller Overlay")
        self.setWindowFlags(Qt.Dialog | Qt.WindowStaysOnTopHint)
        self.setMinimumSize(760, 480)
        self.resize(1040, 650)
        self.setStyleSheet("""
            QDialog { background: #090b12; color: #eff0f6; }
            QLabel { color: #eff0f6; font: 9pt 'Segoe UI'; }
            QLabel#brand { color: #FFFFFF; font: 700 12pt 'Segoe UI'; }
            QLabel#section { color: #AEB4C0; font: 700 8pt 'Segoe UI'; }
            QLabel#muted { color: #B8BEC9; }
            QFrame#sidebar QLabel { color: #E5E7EB; }
            QFrame#sidebar QLabel#section { color: #AEB4C0; }
            QFrame#sidebar QLabel#muted { color: #B8BEC9; }
            QLabel#previewTitle { color: #ffffff; font: 700 11pt 'Segoe UI'; letter-spacing: 1px; }
            QLabel#status { color: #c8c9d2; background: #171923; border: 1px solid #272936; border-radius: 12px; padding: 6px 12px; }
            QFrame#sidebar { background: #111116; border-right: 1px solid #2A2A32; }
            QFrame#card { background: #19191F; border: 1px solid #2A2A32; border-radius: 10px; }
            QFrame#preview { background: #0b0d14; }
            QPushButton { color: #E5E7EB; background: #202027; border: 1px solid #383841; border-radius: 8px; padding: 7px 8px; font: 9pt 'Segoe UI'; }
            QCheckBox { color: #E5E7EB; spacing: 7px; }
            QCheckBox::indicator { width: 15px; height: 15px; }
            QCheckBox::indicator:unchecked { background: #202027; border: 1px solid #555560; border-radius: 3px; }
            QCheckBox::indicator:checked { background: #AB54D3; border: 1px solid #AB54D3; border-radius: 3px; }
            QPushButton:hover { background: #292832; border-color: #8A5AA8; }
            QPushButton:checked { background: #342640; border: 1px solid #B66BDF; color: #FFFFFF; }
            QPushButton#model { min-width: 0; min-height: 42px; padding-left: 3px; padding-right: 3px; font-weight: 700; }
            QPushButton#skin { min-width: 0; min-height: 32px; text-align: left; background: transparent; border: 1px solid transparent; }
            QPushButton#skin:hover { background: #202027; border-color: #383841; }
            QPushButton#skin:checked { background: #342640; border-color: #B66BDF; color: #FFFFFF; }
            QPushButton#primary { background: #ab54d3; border-color: #ab54d3; color: #ffffff; font-weight: 700; padding: 9px 20px; }
            QPushButton#primary:hover { background: #9842c0; }
            QSlider::groove:horizontal { height: 4px; background: #383841; border-radius: 2px; }
            QSlider::handle:horizontal { width: 13px; height: 13px; margin: -5px 0; border-radius: 7px; background: #B66BDF; }
            QPushButton#color { min-width: 24px; max-width: 24px; min-height: 24px; max-height: 24px; padding: 0; border-radius: 12px; }
        """)

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.sidebar = QFrame()
        self.sidebar.setObjectName("sidebar")
        self.sidebar.setFixedWidth(280)
        sidebar_frame_layout = QVBoxLayout(self.sidebar)
        sidebar_frame_layout.setContentsMargins(0, 0, 0, 0)
        sidebar_frame_layout.setSpacing(0)
        sidebar_scroll = QScrollArea(self.sidebar)
        sidebar_scroll.setWidgetResizable(True)
        sidebar_scroll.setFrameShape(QFrame.NoFrame)
        sidebar_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        sidebar_scroll.setStyleSheet("""
            QScrollArea { background: transparent; }
            QScrollBar:vertical { width: 7px; background: #111116; margin: 0; }
            QScrollBar::handle:vertical { min-height: 24px; background: #383841; border-radius: 3px; }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; background: transparent; }
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: #111116; }
        """)
        sidebar_content = QWidget()
        sidebar_content.setStyleSheet("background: transparent;")
        sidebar_content.setMinimumWidth(0)
        sidebar_content.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        sidebar_layout = QVBoxLayout(sidebar_content)
        sidebar_layout.setContentsMargins(14, 15, 14, 14)
        sidebar_layout.setSpacing(8)
        sidebar_layout.addWidget(self._label("CONTROLLER LAB", "brand"))
        subtitle = self._label("Choose a look and tune your overlay.", "muted")
        subtitle.setWordWrap(True)
        sidebar_layout.addWidget(subtitle)
        sidebar_layout.addSpacing(3)

        model_card = self._card()
        model_layout = QVBoxLayout(model_card)
        model_layout.setContentsMargins(10, 9, 10, 10)
        model_layout.setSpacing(7)
        model_layout.addWidget(self._label("CONTROLLER TYPE", "section"))
        model_row = QHBoxLayout()
        model_row.setSpacing(4)
        self.model_buttons = {}
        for model, label in MODEL_NAMES.items():
            button = QPushButton(label)
            button.setObjectName("model")
            button.setCheckable(True)
            button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            button.clicked.connect(lambda checked=False, m=model: self._select_model(m))
            self.model_buttons[model] = button
            model_row.addWidget(button)
        model_layout.addLayout(model_row)
        sidebar_layout.addWidget(model_card)

        color_card = self._card()
        color_layout = QVBoxLayout(color_card)
        color_layout.setContentsMargins(10, 9, 10, 10)
        color_layout.setSpacing(5)
        color_layout.addWidget(self._label("PRIMARY COLOR", "section"))
        self.shell_color_buttons = {"primary": {}, "secondary": {}}
        self.shell_color_pickers = {}
        self.original_colors_checkbox = QCheckBox("Original controller colors")
        self.original_colors_checkbox.setChecked(owner.use_original_colors)
        self.original_colors_checkbox.toggled.connect(self._set_original_colors)
        color_layout.addWidget(self.original_colors_checkbox)
        self._add_shell_color_row(color_layout, "primary", owner.primary_color)
        color_layout.addWidget(self._label("SECONDARY COLOR", "section"))
        self._add_shell_color_row(color_layout, "secondary", owner.secondary_color)
        sidebar_layout.addWidget(color_card)

        skin_card = self._card()
        skin_layout = QVBoxLayout(skin_card)
        skin_layout.setContentsMargins(10, 9, 10, 10)
        skin_layout.setSpacing(5)
        skin_layout.addWidget(self._label("CONTROLLER DESIGN", "section"))
        self.skin_grid = QGridLayout()
        self.skin_grid.setContentsMargins(0, 0, 0, 0)
        self.skin_grid.setHorizontalSpacing(5)
        self.skin_grid.setVerticalSpacing(5)
        self.skin_grid.setColumnStretch(0, 1)
        self.skin_grid.setColumnStretch(1, 1)
        skin_layout.addLayout(self.skin_grid)
        sidebar_layout.addWidget(skin_card)
        self.skin_buttons = {}

        sidebar_layout.addWidget(self._label("BUTTON FEEDBACK", "section"))
        color_row = QHBoxLayout()
        color_row.setSpacing(5)
        self.color_buttons = {}
        for color in ("#ff3b4a", "#5b9bff", "#3df0b0", "#ff6ee0", "#9b68d3", "#ffcc66"):
            button = QPushButton()
            button.setObjectName("color")
            button.setFixedSize(24, 24)
            button.clicked.connect(lambda checked=False, value=color: self._choose_highlight(value))
            self.color_buttons[color] = button
            color_row.addWidget(button)
        color_row.addStretch()
        sidebar_layout.addLayout(color_row)
        self._refresh_highlights()
        self._refresh_shell_colors()
        sidebar_layout.addWidget(self._slider("Contact shadow", owner.highlight_strength, 30, 255,
                                              self._set_highlight_strength, suffix=""))

        sidebar_layout.addWidget(self._label("CONTROLLER SHELL", "section"))
        sidebar_layout.addWidget(self._slider("Overlay opacity", int(owner.opacity * 100), 30, 100,
                                              lambda value: owner.set_opacity(value / 100)))
        sidebar_layout.addWidget(self._slider("Controller size", int(owner.k * 100), 50, 200,
                                              lambda value: owner.set_scale(value / 100)))
        sidebar_layout.addStretch()

        reset = QPushButton("Reset position")
        reset.clicked.connect(lambda: (owner.move(40, 40), owner.save_settings()))
        sidebar_layout.addWidget(reset)
        sidebar_scroll.setWidget(sidebar_content)
        sidebar_frame_layout.addWidget(sidebar_scroll)
        root.addWidget(self.sidebar)

        main = QFrame()
        main.setObjectName("preview")
        main_layout = QVBoxLayout(main)
        main_layout.setContentsMargins(24, 18, 24, 16)
        main_layout.setSpacing(12)
        heading = QHBoxLayout()
        heading.addWidget(self._label("LIVE PREVIEW", "previewTitle"))
        heading.addStretch()
        self.status = self._label("Waiting for controller", "status")
        heading.addWidget(self.status)
        main_layout.addLayout(heading)

        self.preview = QLabel()
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setMinimumSize(400, 320)
        self.preview.setStyleSheet("background: #090b12; border: 1px solid #181b25; border-radius: 10px;")
        main_layout.addWidget(self.preview, 1)

        bottom = QHBoxLayout()
        bottom.addWidget(self._label("Right-click to reopen the menu.", "muted"))
        bottom.addStretch()
        quit_button = QPushButton("Quit")
        quit_button.clicked.connect(QApplication.quit)
        done_button = QPushButton("Done")
        done_button.setObjectName("primary")
        done_button.clicked.connect(self.hide)
        bottom.addWidget(quit_button)
        bottom.addWidget(done_button)
        main_layout.addLayout(bottom)
        root.addWidget(main, 1)

        self._refresh_skins()
        self._refresh_preview()
        self.status_timer = QTimer(self)
        self.status_timer.timeout.connect(self._refresh_status)
        self.status_timer.start(500)

    def _label(self, text, name=None):
        label = QLabel(text)
        if name:
            label.setObjectName(name)
        return label

    def _card(self):
        card = QFrame()
        card.setObjectName("card")
        return card

    def _choose_highlight(self, color):
        self.owner.set_highlight(color)
        self._refresh_highlights()

    def _refresh_highlights(self):
        for color, button in self.color_buttons.items():
            border = "#8A5AA8" if color.lower() == self.owner.highlight.lower() else "#454550"
            button.setStyleSheet(
                "QPushButton { background: %s; border: 2px solid %s; border-radius: 12px; padding: 0; }"
                "QPushButton:hover { border-color: #B66BDF; }" % (color, border))
            button.setToolTip(color)

    def _add_shell_color_row(self, layout, channel, current):
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(5)
        for index, color in enumerate(COLOR_PALETTE):
            button = QPushButton()
            button.setObjectName("color")
            button.setFixedSize(24, 24)
            button.clicked.connect(
                lambda checked=False, c=channel, value=color: self._choose_shell_color(c, value))
            self.shell_color_buttons[channel][color] = button
            grid.addWidget(button, index // 4, index % 4, Qt.AlignLeft)
        custom = QPushButton("...")
        custom.setFixedSize(24, 24)
        custom.setToolTip("Choose any color")
        self.shell_color_pickers[channel] = custom
        custom.clicked.connect(lambda checked=False, c=channel: self._choose_custom_color(c))
        grid.addWidget(custom, 2, 0, Qt.AlignLeft)
        layout.addLayout(grid)
        self._refresh_shell_colors()

    def _refresh_shell_colors(self):
        colors = {"primary": self.owner.primary_color, "secondary": self.owner.secondary_color}
        for channel, buttons in self.shell_color_buttons.items():
            for color, button in buttons.items():
                selected = color == colors[channel] and not self.owner.use_original_colors
                border = "#B66BDF" if selected else "#454550"
                fill = css_rgb(color)
                button.setStyleSheet(
                    "QPushButton { background: %s; border: 2px solid %s; border-radius: 10px; padding: 0; }"
                    "QPushButton:hover { border-color: #B66BDF; }" % (fill, border))
                button.setToolTip(str(color))
        self.original_colors_checkbox.blockSignals(True)
        self.original_colors_checkbox.setChecked(self.owner.use_original_colors)
        self.original_colors_checkbox.blockSignals(False)
        enabled = not SKINS[self.owner.skin]["custom"]
        self.original_colors_checkbox.setEnabled(enabled)
        for buttons in self.shell_color_buttons.values():
            for button in buttons.values():
                button.setEnabled(enabled)
        for button in self.shell_color_pickers.values():
            button.setEnabled(enabled)

    def _choose_shell_color(self, channel, color):
        self.owner.set_shell_color(channel, color)
        self._refresh_shell_colors()
        self._refresh_preview()

    def _set_original_colors(self, enabled):
        self.owner.set_original_colors(enabled)
        self._refresh_shell_colors()
        self._refresh_preview()

    def _choose_custom_color(self, channel):
        current = self.owner.primary_color if channel == "primary" else self.owner.secondary_color
        color = QColorDialog.getColor(QColor(*current), self, "Choose " + channel + " color")
        if color.isValid():
            self._choose_shell_color(channel, color.getRgb()[:3])

    def _select_model(self, model):
        self.owner.set_skin(MODEL_BASE_SKINS[model])
        self._refresh_skins()
        self._refresh_preview()

    def _refresh_skins(self):
        while self.skin_grid.count():
            item = self.skin_grid.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self.skin_buttons = {}
        current = SKINS[self.owner.skin]["model"]
        for model, button in self.model_buttons.items():
            button.setChecked(model == current)
        standard = QPushButton("Standard colors")
        standard.setObjectName("skin")
        standard.setCheckable(True)
        standard.setChecked(not SKINS[self.owner.skin]["custom"])
        standard.clicked.connect(lambda checked=False, m=current: self._choose_skin(MODEL_BASE_SKINS[m]))
        self.skin_grid.addWidget(standard, 0, 0, 1, 2)
        self.skin_buttons["standard"] = standard
        for index, name in enumerate(MODEL_CUSTOM_SKINS[current]):
            info = SKINS[name]
            button = QPushButton(info["label"])
            button.setObjectName("skin")
            button.setCheckable(True)
            button.setChecked(name == self.owner.skin)
            button.clicked.connect(lambda checked=False, key=name: self._choose_skin(key))
            button.setToolTip(info["label"])
            self.skin_grid.addWidget(button, 1 + index, 0, 1, 2)
            self.skin_buttons[name] = button
        self._refresh_shell_colors()

    def _choose_skin(self, name):
        self.owner.set_skin(name)
        self._refresh_skins()
        self._refresh_preview()

    def _refresh_preview(self):
        if not hasattr(self, "preview") or self.preview.width() < 2:
            return
        contents = self.preview.contentsRect().size()
        target = QSize(max(1, contents.width() - 48), max(1, contents.height() - 48))
        self.preview.setPixmap(self.owner.base_preview().scaled(
            target,
            Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def _refresh_status(self):
        if self.owner.pad is not None and self.owner.pad.attached():
            self.status.setText("Controller connected")
            self.status.setStyleSheet("color: #a4e7bd; background: #151d1a; border: 1px solid #264336; border-radius: 12px; padding: 6px 12px;")
        else:
            self.status.setText("Waiting for controller")
            self.status.setStyleSheet("color: #c8c9d2; background: #171923; border: 1px solid #272936; border-radius: 12px; padding: 6px 12px;")

    def _set_highlight_strength(self, value):
        self.owner.set_highlight_strength(value)

    def _slider(self, name, value, minimum, maximum, callback, suffix="%"):
        box = QWidget()
        box_layout = QVBoxLayout(box)
        box_layout.setContentsMargins(0, 0, 0, 0)
        box_layout.setSpacing(4)
        row = QHBoxLayout()
        label = QLabel(name)
        value_label = QLabel(str(value) + suffix)
        value_label.setStyleSheet("color: #D0B3E8;")
        row.addWidget(label); row.addStretch(); row.addWidget(value_label)
        slider = QSlider(Qt.Horizontal)
        slider.setRange(minimum, maximum)
        slider.setValue(value)
        slider.valueChanged.connect(lambda v: (value_label.setText(str(v) + suffix), callback(v)))
        box_layout.addLayout(row)
        box_layout.addWidget(slider)
        return box

    def resizeEvent(self, event):
        super().resizeEvent(event)
        QTimer.singleShot(0, self._refresh_preview)


class Overlay(QWidget):
    def __init__(self, lock):
        super().__init__()
        self.settings_path = os.path.join(os.getenv("LOCALAPPDATA", os.path.expanduser("~")), "ControllerOverlay", "settings.json")
        self.settings = self.load_settings()
        self.k = self._setting_float("scale", START_SCALE, 0.5, 2.0)
        self.opacity = self._setting_float("opacity", 1.0, 0.3, 1.0)
        self.highlight = self.settings.get("highlight", "#ff3b4a")
        if not isinstance(self.highlight, str) or not QColor(self.highlight).isValid():
            print("Ignoring invalid saved highlight color.")
            self.highlight = "#ff3b4a"
        self.highlight_strength = self._setting_int("highlight_strength", 170, 30, 255)
        global GLOW
        GLOW = self.highlight_strength
        self.skin = self.settings.get("skin", MODEL_BASE_SKINS["ps5"])
        if not isinstance(self.skin, str) or self.skin not in SKINS:
            self.skin = MODEL_BASE_SKINS["ps5"]
        elif not SKINS[self.skin]["custom"]:
            self.skin = MODEL_BASE_SKINS[SKINS[self.skin]["model"]]
        self.primary_color = self._setting_color("primary_color", (128, 128, 128))
        self.secondary_color = self._setting_color("secondary_color", (128, 128, 128))
        use_original_colors = self.settings.get("use_original_colors", True)
        if not isinstance(use_original_colors, bool):
            print("Ignoring invalid saved setting: use_original_colors")
            use_original_colors = True
        self.use_original_colors = use_original_colors
        if lock:
            self.settings["lock"] = True
        self.locked = bool(self.settings.get("lock", False))

        flags = Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
        if self.locked:
            flags |= Qt.WindowTransparentForInput
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowOpacity(self.opacity)
        self.resize(int(W * self.k), int(H * self.k))
        pos = self.settings.get("position")
        if isinstance(pos, list) and len(pos) == 2 and all(isinstance(value, (int, float)) for value in pos):
            self.move(int(pos[0]), int(pos[1]))
        else:
            self.move(40, 40)
        self.drag = None
        self.pad, self.tick, self.s = None, 0, {}
        self.motion = {}
        global HI
        HI = self.highlight
        self.base = load_skin(self.skin)
        self.parts = load_skin_parts(self.skin)
        self.masks = load_skin_masks(self.skin)
        self.colored_base = self._make_colored_base()
        self.colored_parts = self._make_colored_parts()
        self.active_overlays = self._make_active_overlays()
        self.trigger_tints = self._make_trigger_tints()
        pygame.display.init(); pygame.joystick.init(); sdl.init()
        t = QTimer(self); t.timeout.connect(self.poll); t.start(8)

    def _setting_float(self, name, default, minimum, maximum):
        try:
            value = float(self.settings.get(name, default))
        except (TypeError, ValueError):
            print("Ignoring invalid saved setting: " + name)
            return default
        if not minimum <= value <= maximum:
            print("Clamping saved setting to supported range: " + name)
        return max(minimum, min(maximum, value))

    def _setting_int(self, name, default, minimum, maximum):
        try:
            value = int(self.settings.get(name, default))
        except (TypeError, ValueError):
            print("Ignoring invalid saved setting: " + name)
            return default
        if not minimum <= value <= maximum:
            print("Clamping saved setting to supported range: " + name)
        return max(minimum, min(maximum, value))

    def _setting_color(self, name, default):
        value = self.settings.get(name, default)
        if isinstance(value, str):
            legacy = QColor(value)
            if legacy.isValid():
                return legacy.getRgb()[:3]
            print("Ignoring invalid saved setting: " + name)
            return default
        try:
            return rgb_color(value)
        except ValueError:
            print("Ignoring invalid saved setting: " + name)
            return default

    def _make_colored_base(self):
        if self.use_original_colors:
            return QPixmap(self.base)
        return recolored_body(
            self.base, self.masks,
            {"primary": self.primary_color, "secondary": self.secondary_color})

    def _make_colored_parts(self):
        if (self.use_original_colors or SKINS[self.skin]["custom"]
                or (SKINS[self.skin]["model"] == "ps5"
                    and SKINS[self.skin]["name"] != "original")):
            return self.parts
        colored = dict(self.parts)
        colored["sticks"] = {
            side: recolored_asset(image, self.secondary_color)
            for side, image in self.parts["sticks"].items()
        }
        colored["triggers"] = {
            side: recolored_asset(image, self.primary_color)
            for side, image in self.parts["triggers"].items()
        }
        if SKINS[self.skin]["model"] == "ps5":
            part_masks = self.masks["parts"]
            colored["wells"] = {
                side: recolored_asset(image, self.secondary_color)
                for side, image in self.parts["wells"].items()
            }
            colored["bumpers"] = {
                side: recolored_asset(
                    image, self.primary_color, part_masks["l1" if side == "l" else "r1"])
                for side, image in self.parts["bumpers"].items()
            }
            colored["touchpad"] = recolored_asset(
                self.parts["touchpad"], self.secondary_color, part_masks["touchpad"])
            colored["system"] = recolored_asset(
                self.parts["system"], self.secondary_color, part_masks["ps"])
        return colored

    def _make_trigger_tints(self):
        highlight = qcolor_rgb(self.highlight)
        return {
            side: recolored_asset(
                masked_asset(self.colored_parts["triggers"][side],
                             self.parts["overlays"]["triggers"][side]),
                highlight,
            )
            for side in ("l", "r")
        }

    def _draw_static_components(self, painter, parts=None):
        info = SKINS[self.skin]
        parts = self.parts if parts is None else parts
        dpad_backing = parts.get("dpad_backing")
        if dpad_backing is not None:
            x, y = parts["dpad_backing_origin"]
            painter.drawPixmap(x, y, dpad_backing)
        for side, (x, y) in info["sticks"].items():
            well = parts["wells"][side]
            painter.drawPixmap(x - well.width() // 2, y - well.height() // 2, well)
        for key, (x, y) in info["face"].items():
            sprite = parts["face"][key]
            painter.drawPixmap(x - sprite.width() // 2, y - sprite.height() // 2, sprite)
        for key, (x, y, _, _) in info["dpad"].items():
            painter.drawPixmap(x - 3, y - 3, parts["dpad"][key])
        for side, (x, y, _, _) in info["bumpers"].items():
            painter.drawPixmap(x, y, parts["bumpers"][side])
        for key, (x, y, _, _) in info["small"].items():
            painter.drawPixmap(x, y, parts["small"][key])
        x, y, _, _ = info["touchpad"]
        painter.drawPixmap(x, y, parts["touchpad"])
        system_x, system_y = info["system"]
        system = parts["system"]
        painter.drawPixmap(system_x - system.width() // 2,
                           system_y - system.height() // 2, system)

    def _make_active_overlays(self):
        source = self.parts["overlays"]
        return {
            "face": {key: tinted(image, SYMBOL[key], 120)
                     for key, image in source["face"].items()},
            "dpad": {key: tinted(image, self.highlight, 125)
                     for key, image in source["dpad"].items()},
            "bumpers": {key: tinted(image, self.highlight, 125)
                        for key, image in source["bumpers"].items()},
            "small": {key: tinted(image, self.highlight, 125)
                      for key, image in source["small"].items()},
            "touchpad": tinted(source["touchpad"], "#6a7dff", 110),
            "system": tinted(source["system"], "#6a7dff", 120),
            "sticks": {side: tinted(source["sticks"][side + "3"], self.highlight, 120)
                       for side in ("l", "r")},
        }

    def base_preview(self):
        image = QPixmap(self.colored_base)
        painter = QPainter(image)
        self._draw_static_components(painter, self.colored_parts)
        for side, (x, y, _, _) in SKINS[self.skin]["triggers"].items():
            painter.drawPixmap(x, y, self.colored_parts["triggers"][side])
        for side, (x, y) in SKINS[self.skin]["sticks"].items():
            cap = self.colored_parts["sticks"][side]
            radius = min(27, cap.width() / 2, cap.height() / 2)
            source = QRectF(cap.width() / 2 - radius, cap.height() / 2 - radius,
                            radius * 2, radius * 2)
            destination = QRectF(x - radius, y - radius, radius * 2, radius * 2)
            painter.drawPixmap(destination, cap, source)
        painter.end()
        return image

    # ---------- input ----------
    def poll(self):
        pygame.event.pump()
        self.tick += 1
        if self.pad is not None and not self.pad.attached():
            self.pad = None
        if self.pad is None and self.tick % 30 == 0:
            for i in range(sdl.get_count()):
                if sdl.is_controller(i):
                    self.pad = sdl.Controller(i)
                    break
        s = {k: False for k in BTN}
        s.update(lx=0.0, ly=0.0, rx=0.0, ry=0.0, l2=0.0, r2=0.0)
        if self.pad:
            for k, name in BTN.items():
                c = getattr(pygame, "CONTROLLER_BUTTON_" + name, None)
                s[k] = c is not None and bool(self.pad.get_button(c))
            ax = lambda n: self.pad.get_axis(getattr(pygame, "CONTROLLER_AXIS_" + n)) / 32767
            dz = lambda v: 0.0 if abs(v) < 0.08 else max(-1.0, min(1.0, v))
            s.update(lx=dz(ax("LEFTX")), ly=dz(ax("LEFTY")), rx=dz(ax("RIGHTX")), ry=dz(ax("RIGHTY")),
                     l2=max(0.0, min(1.0, ax("TRIGGERLEFT"))), r2=max(0.0, min(1.0, ax("TRIGGERRIGHT"))))
        changed = s != self.s
        self.s = s
        self.motion = {key: float(value) for key, value in s.items()}
        if changed:
            self.update()

    # ---------- window ----------
    def load_settings(self):
        try:
            with open(self.settings_path, "r", encoding="utf-8") as file:
                data = json.load(file)
        except FileNotFoundError:
            return {}
        except json.JSONDecodeError as error:
            print("Ignoring malformed controller overlay settings: " + str(error))
            return {}
        if not isinstance(data, dict):
            print("Ignoring controller overlay settings: expected a JSON object.")
            return {}
        return data

    def save_settings(self):
        os.makedirs(os.path.dirname(self.settings_path), exist_ok=True)
        data = dict(self.settings)
        data.update(scale=self.k, opacity=self.opacity, highlight=self.highlight,
                    highlight_strength=self.highlight_strength,
                    primary_color=list(self.primary_color), secondary_color=list(self.secondary_color),
                    use_original_colors=self.use_original_colors,
                    skin=self.skin, lock=self.locked,
                    position=[self.pos().x(), self.pos().y()])
        with open(self.settings_path, "w", encoding="utf-8") as file:
            json.dump(data, file, indent=2)

    def set_skin(self, skin):
        if skin not in SKINS:
            raise ValueError("Unsupported controller artwork: " + skin)
        self.skin = skin
        self.base = load_skin(skin)
        self.parts = load_skin_parts(skin)
        self.masks = load_skin_masks(skin)
        self.colored_base = self._make_colored_base()
        self.colored_parts = self._make_colored_parts()
        self.active_overlays = self._make_active_overlays()
        self.trigger_tints = self._make_trigger_tints()
        self.save_settings(); self.update()

    def set_shell_color(self, channel, color):
        if channel not in ("primary", "secondary") or not isinstance(color, tuple):
            raise ValueError("Invalid controller shell color setting.")
        color = rgb_color(color)
        if channel == "primary":
            self.primary_color = color
        else:
            self.secondary_color = color
        self.use_original_colors = False
        self.colored_base = self._make_colored_base()
        self.colored_parts = self._make_colored_parts()
        self.trigger_tints = self._make_trigger_tints()
        self.save_settings()
        self.update()

    def set_original_colors(self, enabled):
        self.use_original_colors = bool(enabled)
        self.colored_base = self._make_colored_base()
        self.colored_parts = self._make_colored_parts()
        self.trigger_tints = self._make_trigger_tints()
        self.save_settings()
        self.update()

    def set_highlight_strength(self, value):
        global GLOW
        self.highlight_strength = max(30, min(255, int(value)))
        GLOW = self.highlight_strength
        self.save_settings()
        self.update()

    def set_scale(self, scale):
        scale = max(0.5, min(2.0, scale))
        center = self.geometry().center()
        self.k = scale
        self.resize(int(W * self.k), int(H * self.k))
        self.move(center.x() - self.width() // 2, center.y() - self.height() // 2)
        self.save_settings(); self.update()

    def set_locked(self, locked):
        self.locked = locked
        self.settings["lock"] = locked
        flags = Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
        if locked:
            flags |= Qt.WindowTransparentForInput
        self.setWindowFlags(flags)
        self.save_settings(); self.show()

    def open_menu(self, point):
        if hasattr(self, "settings_menu") and self.settings_menu.isVisible():
            self.settings_menu.raise_()
            self.settings_menu.activateWindow()
            return
        self.settings_menu = SettingsMenu(self)
        screen = QApplication.screenAt(point) or QApplication.primaryScreen()
        if screen is not None:
            bounds = screen.availableGeometry()
            if self.settings_menu.width() > bounds.width() or self.settings_menu.height() > bounds.height():
                self.settings_menu.resize(min(self.settings_menu.width(), bounds.width()),
                                          min(self.settings_menu.height(), bounds.height()))
            x = max(bounds.left(), min(point.x(), bounds.right() - self.settings_menu.width() - 2))
            y = max(bounds.top(), min(point.y(), bounds.bottom() - self.settings_menu.height() - 2))
            point = type(point)(x, y)
        self.settings_menu.move(point)
        self.settings_menu.show()
        self.settings_menu.raise_()
        self.settings_menu.activateWindow()

    def set_opacity(self, opacity):
        self.opacity = opacity; self.setWindowOpacity(opacity); self.save_settings()

    def set_highlight(self, color):
        global HI
        HI = color; self.highlight = color
        self.active_overlays = self._make_active_overlays()
        self.trigger_tints = self._make_trigger_tints()
        self.save_settings(); self.update()

    def mousePressEvent(self, e):
        if e.button() == Qt.RightButton:
            self.open_menu(e.globalPosition().toPoint())
        elif e.button() == Qt.LeftButton:
            self.drag = e.globalPosition().toPoint() - self.pos()
        else:
            e.ignore()

    def mouseMoveEvent(self, e):
        if self.drag is not None:
            self.move(e.globalPosition().toPoint() - self.drag)

    def mouseReleaseEvent(self, e):
        if self.drag is not None:
            self.save_settings()
        self.drag = None

    def wheelEvent(self, e):
        self.set_scale(self.k + (0.05 if e.angleDelta().y() > 0 else -0.05))

    # ---------- drawing ----------
    def paintEvent(self, _):
        s = self.s or ({k: False for k in BTN} | dict(lx=0, ly=0, rx=0, ry=0, l2=0, r2=0))
        motion = self.motion or {key: float(value) for key, value in s.items()}
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        p.scale(self.k, self.k)
        info = SKINS[self.skin]
        source_width, source_height = info["size"]
        art_scale = min(W / source_width, H / source_height)
        art_width, art_height = source_width * art_scale, source_height * art_scale
        art_x, art_y = (W - art_width) / 2, (H - art_height) / 2
        p.translate(art_x, art_y)
        p.scale(art_scale, art_scale)
        p.drawPixmap(0, 0, self.colored_base)
        self._draw_static_components(p, self.colored_parts)
        p.setPen(Qt.NoPen)
        parts = self.colored_parts

        # Render the individually colorable, shaded trigger parts over the body.
        for side, (x, y, _, _) in info["triggers"].items():
            p.drawPixmap(x, y, parts["triggers"][side])

        # Fill the trigger artwork from the bottom, matching the original overlay.
        for side in ("l", "r"):
            x, y, width, height = info["triggers"][side]
            value = max(0.0, min(1.0, motion["l2" if side == "l" else "r2"]))
            if value > 0.02:
                p.save()
                p.setOpacity(0.68)
                p.setClipRect(QRectF(x, y + height * (1 - value), width, height * value + 1))
                p.drawPixmap(x, y, self.trigger_tints[side])
                p.restore()

        # Pressed controls use dedicated, tightly-cropped overlay assets.
        for side in ("l", "r"):
            x, y, width, height = info["bumpers"][side]
            if motion["l1" if side == "l" else "r1"]:
                p.drawPixmap(x, y, self.active_overlays["bumpers"][side])

        # Touchpad, menu buttons, and system control each have their own layer.
        if motion["pad"] and info["model"] != "xbox":
            x, y, _, _ = info["touchpad"]
            p.drawPixmap(x, y, self.active_overlays["touchpad"])
        for key, (x, y, width, height) in info["small"].items():
            if motion[key]:
                p.drawPixmap(x, y, self.active_overlays["small"][key])
        if motion["ps"]:
            x, y = info["system"]
            overlay = self.active_overlays["system"]
            p.drawPixmap(QPointF(x - overlay.width() / 2, y - overlay.height() / 2), overlay)

        # Highlight each D-pad direction and face button independently.
        for key, (x, y, width, height) in info["dpad"].items():
            if motion[key]:
                overlay = self.active_overlays["dpad"][key]
                p.drawPixmap(QPointF(x + width / 2 - overlay.width() / 2,
                                     y + height / 2 - overlay.height() / 2), overlay)
        for key, (x, y) in info["face"].items():
            if motion[key]:
                overlay = self.active_overlays["face"][key]
                p.drawPixmap(QPointF(x - overlay.width() / 2, y - overlay.height() / 2), overlay)

        # Move the stick caps over the fixed wells, as the original did.
        for side, axis_x, axis_y, pressed in (("l", motion["lx"], motion["ly"], motion["l3"]),
                                               ("r", motion["rx"], motion["ry"], motion["r3"])):
            x, y = info["sticks"][side]
            cap = parts["sticks"][side]
            cap_radius = min(27, cap.width() / 2, cap.height() / 2)
            px, py = x + axis_x * STICK_TRAVEL, y + axis_y * STICK_TRAVEL
            source = QRectF(cap.width() / 2 - cap_radius, cap.height() / 2 - cap_radius,
                            cap_radius * 2, cap_radius * 2)
            destination = QRectF(px - cap_radius, py - cap_radius,
                                 cap_radius * 2, cap_radius * 2)
            p.drawPixmap(destination, cap, source)
            if pressed:
                overlay = self.active_overlays["sticks"][side]
                p.drawPixmap(destination, overlay, source)
        p.end()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    w = Overlay("--lock" in sys.argv)
    w.show()
    sys.exit(app.exec())
