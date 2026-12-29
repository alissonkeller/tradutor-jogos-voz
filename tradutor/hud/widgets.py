"""Widgets do HUD: ícones desenhados via QPainter, pílula de status e overlay de resultado."""
from __future__ import annotations

import math
import sys
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QIcon,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QSizeGrip,
    QVBoxLayout,
    QWidget,
)

# --------------------------------------------------------------------------- tema
BG = QColor(12, 14, 22, 232)
BG_SOFT = QColor(22, 25, 38, 240)
FG = QColor(230, 236, 255)
FG_DIM = QColor(140, 150, 175)
BORDER = QColor(255, 255, 255, 28)

STATE_COLORS = {
    "idle": QColor(120, 132, 160),
    "listening": QColor(0, 229, 255),
    "capturing": QColor(179, 136, 255),
    "translating": QColor(255, 196, 0),
    "done": QColor(0, 255, 163),
    "error": QColor(255, 61, 113),
}
ACCENT = QColor(0, 229, 255)

STATE_LABELS = {
    "idle": "Pronto — diga \u201ctraduzir\u201d",
    "listening": "Ouvindo\u2026",
    "capturing": "Capturando tela\u2026",
    "translating": "Traduzindo\u2026",
    "done": "Tradução concluída",
    "error": "Erro",
}

HUD_FLAGS = Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool


def ui_font(size: float = 9.5, bold: bool = False) -> QFont:
    f = QFont("Segoe UI")
    f.setPointSizeF(size)
    if bold:
        f.setWeight(QFont.DemiBold)
    return f


# --------------------------------------------------------------------------- ícones
def draw_icon(p: QPainter, kind: str, rect: QRectF, color: QColor, phase: float = 0.0) -> None:
    """Desenha um ícone vetorial simples dentro de rect."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    s = min(rect.width(), rect.height())
    c = rect.center()
    pen = QPen(color, max(1.4, s * 0.11), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)

    if kind in ("mic", "listening", "idle"):
        w, h = s * 0.34, s * 0.5
        body = QRectF(c.x() - w / 2, rect.top() + s * 0.08, w, h)
        p.drawRoundedRect(body, w / 2, w / 2)
        arc = QRectF(c.x() - s * 0.3, rect.top() + s * 0.2, s * 0.6, s * 0.52)
        p.drawArc(arc, 200 * 16, 140 * 16)
        p.drawLine(QPointF(c.x(), arc.bottom()), QPointF(c.x(), rect.top() + s * 0.9))
        p.drawLine(QPointF(c.x() - s * 0.17, rect.top() + s * 0.9), QPointF(c.x() + s * 0.17, rect.top() + s * 0.9))
    elif kind in ("camera", "capturing"):
        r = QRectF(rect.left() + s * 0.1, rect.top() + s * 0.28, s * 0.8, s * 0.56)
        p.drawRoundedRect(r, s * 0.1, s * 0.1)
        p.drawLine(QPointF(c.x() - s * 0.14, r.top()), QPointF(c.x() - s * 0.08, rect.top() + s * 0.16))
        p.drawLine(QPointF(c.x() - s * 0.08, rect.top() + s * 0.16), QPointF(c.x() + s * 0.12, rect.top() + s * 0.16))
        p.drawLine(QPointF(c.x() + s * 0.12, rect.top() + s * 0.16), QPointF(c.x() + s * 0.18, r.top()))
        p.drawEllipse(QPointF(c.x(), r.center().y()), s * 0.16, s * 0.16)
    elif kind in ("spinner", "translating"):
        r = QRectF(c.x() - s * 0.38, c.y() - s * 0.38, s * 0.76, s * 0.76)
        faint = QColor(color)
        faint.setAlpha(55)
        p.setPen(QPen(faint, pen.widthF(), Qt.SolidLine, Qt.RoundCap))
        p.drawEllipse(r)
        p.setPen(pen)
        start = int(-phase * 360 * 16) % (360 * 16)
        span = int((90 + 60 * math.sin(phase * math.pi * 2)) * 16)
        p.drawArc(r, start, span)
    elif kind in ("check", "done"):
        path = QPainterPath(QPointF(rect.left() + s * 0.18, c.y() + s * 0.02))
        path.lineTo(QPointF(rect.left() + s * 0.42, c.y() + s * 0.26))
        path.lineTo(QPointF(rect.left() + s * 0.84, c.y() - s * 0.24))
        p.drawPath(path)
    elif kind in ("alert", "error"):
        p.drawEllipse(QPointF(c.x(), c.y()), s * 0.4, s * 0.4)
        p.drawLine(QPointF(c.x(), c.y() - s * 0.2), QPointF(c.x(), c.y() + s * 0.04))
        p.setBrush(color)
        p.setPen(Qt.NoPen)
        p.drawEllipse(QPointF(c.x(), c.y() + s * 0.2), s * 0.055, s * 0.055)
    elif kind == "close":
        d = s * 0.24
        p.drawLine(QPointF(c.x() - d, c.y() - d), QPointF(c.x() + d, c.y() + d))
        p.drawLine(QPointF(c.x() + d, c.y() - d), QPointF(c.x() - d, c.y() + d))
    elif kind == "panel":  # janela lateral
        r = QRectF(c.x() - s * 0.32, c.y() - s * 0.26, s * 0.64, s * 0.52)
        p.drawRoundedRect(r, s * 0.06, s * 0.06)
        p.drawLine(QPointF(c.x() + s * 0.06, r.top()), QPointF(c.x() + s * 0.06, r.bottom()))
    elif kind == "overlay":  # sobreposição total
        r = QRectF(c.x() - s * 0.32, c.y() - s * 0.26, s * 0.64, s * 0.52)
        p.drawRoundedRect(r, s * 0.06, s * 0.06)
        fill = QColor(color)
        fill.setAlpha(110)
        p.setBrush(fill)
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(r.adjusted(s * 0.1, s * 0.1, -s * 0.1, -s * 0.1), s * 0.03, s * 0.03)
    elif kind == "update":  # duas setas circulares de atualização
        r = QRectF(c.x() - s * 0.34, c.y() - s * 0.34, s * 0.68, s * 0.68)
        p.drawArc(r, 25 * 16, 130 * 16)
        p.drawArc(r, 205 * 16, 130 * 16)
        # Ponta direita superior
        p.drawLine(QPointF(c.x() + s * 0.31, c.y() - s * 0.14), QPointF(c.x() + s * 0.34, c.y() - s * 0.30))
        p.drawLine(QPointF(c.x() + s * 0.31, c.y() - s * 0.14), QPointF(c.x() + s * 0.16, c.y() - s * 0.17))
        # Ponta esquerda inferior
        p.drawLine(QPointF(c.x() - s * 0.31, c.y() + s * 0.14), QPointF(c.x() - s * 0.34, c.y() + s * 0.30))
        p.drawLine(QPointF(c.x() - s * 0.31, c.y() + s * 0.14), QPointF(c.x() - s * 0.16, c.y() + s * 0.17))
    elif kind == "save":  # disquete simples
        r = QRectF(rect.left() + s * 0.16, rect.top() + s * 0.16, s * 0.68, s * 0.68)
        p.drawRoundedRect(r, s * 0.08, s * 0.08)
        p.drawRect(QRectF(r.left() + s * 0.16, r.top(), s * 0.36, s * 0.24))
        p.drawRect(QRectF(r.left() + s * 0.14, r.bottom() - s * 0.26, s * 0.4, s * 0.26))
    elif kind == "app":  # ícone do app (bandeja): balão com "A→文" estilizado
        p.setPen(Qt.NoPen)
        bg = QColor(14, 16, 26)
        p.setBrush(bg)
        p.drawRoundedRect(rect.adjusted(s * 0.02, s * 0.02, -s * 0.02, -s * 0.02), s * 0.24, s * 0.24)
        p.setPen(QPen(color, max(1.5, s * 0.09), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(rect.adjusted(s * 0.1, s * 0.1, -s * 0.1, -s * 0.1), s * 0.18, s * 0.18)
        f = QFont("Segoe UI")
        f.setPixelSize(max(6, int(s * 0.46)))
        f.setWeight(QFont.Black)
        p.setFont(f)
        p.drawText(rect, Qt.AlignCenter, "T")
    p.restore()


def _resolve_icon_path() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        p = Path(sys._MEIPASS) / "tradutor" / "hud" / "assets" / "tradutor.ico"  # type: ignore[attr-defined]
        if p.is_file():
            return p
    return Path(__file__).resolve().parent / "assets" / "tradutor.ico"


APP_ICON_PATH = _resolve_icon_path()


def make_app_icon(color: QColor = ACCENT) -> QIcon:
    if APP_ICON_PATH.is_file():
        ico = QIcon(str(APP_ICON_PATH))
        if not ico.isNull():
            return ico
    icon = QIcon()
    for size in (16, 20, 24, 32, 48, 64, 128, 256):
        pm = QPixmap(size, size)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        draw_icon(p, "app", QRectF(0, 0, size, size), color)
        p.end()
        icon.addPixmap(pm)
    return icon


def save_app_icon_ico(out_path: Path = APP_ICON_PATH, color: QColor = ACCENT) -> Path:
    """Gera um arquivo .ico multi-resolução (16..256px) com o ícone do app."""
    from PIL import Image
    from PySide6.QtCore import QBuffer, QIODevice
    import io

    sizes = (16, 24, 32, 48, 64, 128, 256)
    frames: list[Image.Image] = []
    for size in sizes:
        pm = QPixmap(size, size)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        draw_icon(p, "app", QRectF(0, 0, size, size), color)
        p.end()
        buf = QBuffer()
        buf.open(QIODevice.WriteOnly)
        pm.save(buf, "PNG")
        frames.append(Image.open(io.BytesIO(bytes(buf.data()))).convert("RGBA"))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    frames[-1].save(out_path, format="ICO", sizes=[(s, s) for s in sizes], append_images=frames[:-1])
    return out_path


class IconButton(QAbstractButton):
    """Botão redondo pequeno com ícone vetorial e hover neon."""

    def __init__(self, kind: str, tooltip: str = "", parent: QWidget | None = None, accent: QColor = ACCENT):
        super().__init__(parent)
        self.kind = kind
        self.accent = accent
        self.setToolTip(tooltip)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(26, 26)
        self._hover = False

    def enterEvent(self, e):  # noqa: N802
        self._hover = True
        self.update()

    def leaveEvent(self, e):  # noqa: N802
        self._hover = False
        self.update()

    def paintEvent(self, e):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        if self._hover:
            bg = QColor(self.accent)
            bg.setAlpha(45)
            p.setBrush(bg)
            p.setPen(QPen(self.accent, 1))
        else:
            p.setBrush(QColor(255, 255, 255, 14))
            p.setPen(Qt.NoPen)
        p.drawEllipse(r)
        draw_icon(p, self.kind, r.adjusted(4, 4, -4, -4), self.accent if self._hover else FG)
        p.end()


class UpdateButton(QAbstractButton):
    """Botão pílula com ícone de atualização e texto ao lado."""

    def __init__(self, text: str = "Buscar Atualizações", tooltip: str = "", parent: QWidget | None = None,
                 accent: QColor = ACCENT):
        super().__init__(parent)
        self._label = text
        self.accent = accent
        self.setToolTip(tooltip)
        self.setCursor(Qt.PointingHandCursor)
        self._font = ui_font(8.5, bold=True)
        self._hover = False
        self.setFixedHeight(30)
        self._update_width()

    def setText(self, text: str) -> None:  # noqa: N802
        self._label = text
        self._update_width()
        self.update()

    def _update_width(self) -> None:
        fm = QFontMetrics(self._font)
        self.setFixedWidth(max(110, 12 + 16 + 6 + fm.horizontalAdvance(self._label) + 12))

    def enterEvent(self, e):  # noqa: N802
        self._hover = True
        self.update()

    def leaveEvent(self, e):  # noqa: N802
        self._hover = False
        self.update()

    def paintEvent(self, e):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        r = QRectF(self.rect()).adjusted(0.8, 0.8, -0.8, -0.8)
        enabled = self.isEnabled()
        if self._hover and enabled:
            bg = QColor(self.accent)
            bg.setAlpha(45)
            p.setBrush(bg)
            p.setPen(QPen(self.accent, 1.1))
        else:
            p.setBrush(QColor(255, 255, 255, 16))
            border = QColor(self.accent)
            border.setAlpha(95 if enabled else 45)
            p.setPen(QPen(border, 1.0))
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)

        color = self.accent if (self._hover and enabled) else (FG if enabled else FG_DIM)
        ico_rect = QRectF(r.left() + 9, r.center().y() - 8, 16, 16)
        draw_icon(p, "update", ico_rect, self.accent if enabled else FG_DIM)
        text_rect = QRectF(ico_rect.right() + 6, r.top(), r.right() - ico_rect.right() - 14, r.height())
        p.setFont(self._font)
        p.setPen(color)
        p.drawText(text_rect, Qt.AlignVCenter | Qt.AlignLeft, self._label)
        p.end()


# --------------------------------------------------------------------------- pílula de status
class StatusPill(QWidget):
    """Indicador compacto, click-through, sempre no topo, sem foco."""

    HEIGHT = 30

    def __init__(self, corner: str = "top-right", margin: int = 14):
        super().__init__(None, HUD_FLAGS | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setFocusPolicy(Qt.NoFocus)
        self.corner = corner
        self.margin = margin
        self.state = "idle"
        self.message = STATE_LABELS["idle"]
        self.voice_text = ""
        self._phase = 0.0
        self._glow = 0.0
        self._font = ui_font(9.5, bold=True)
        self._font_small = ui_font(8.5)

        self._anim = QTimer(self)
        self._anim.setInterval(33)
        self._anim.timeout.connect(self._tick)
        self._voice_timer = QTimer(self, singleShot=True)
        self._voice_timer.timeout.connect(self._clear_voice)
        self._revert_timer = QTimer(self, singleShot=True)
        self._revert_timer.timeout.connect(lambda: self.set_state("idle", ""))
        self._relayout()

    # API
    def set_state(self, state: str, message: str = "") -> None:
        self.state = state if state in STATE_COLORS else "idle"
        self.message = message or STATE_LABELS.get(self.state, state)
        self._revert_timer.stop()
        if self.state in ("done", "error"):
            self._revert_timer.start(6000 if self.state == "error" else 4000)
        self._glow = 1.0
        if self.state in ("translating", "capturing", "listening") or self._glow > 0:
            self._anim.start()
        self.setWindowOpacity(0.72 if self.state == "idle" else 1.0)
        self._relayout()

    def show_voice(self, text: str, seconds: float = 3.5) -> None:
        self.voice_text = text.strip()
        self._voice_timer.start(int(seconds * 1000))
        self._relayout()

    # internos
    def _clear_voice(self):
        self.voice_text = ""
        self._relayout()

    def _tick(self):
        self._phase = (self._phase + 0.022) % 1.0
        self._glow = max(0.0, self._glow - 0.03)
        if self.state not in ("translating", "capturing", "listening") and self._glow <= 0:
            self._anim.stop()
        self.update()

    def _texts(self) -> tuple[str, str]:
        voice = f"\u201c{self.voice_text}\u201d" if self.voice_text else ""
        return self.message, voice

    def _relayout(self):
        main, voice = self._texts()
        fm, fms = QFontMetrics(self._font), QFontMetrics(self._font_small)
        main = fm.elidedText(main, Qt.ElideRight, 320)
        voice = fms.elidedText(voice, Qt.ElideRight, 260)
        self._main_txt, self._voice_txt = main, voice
        w = 12 + 18 + 8 + fm.horizontalAdvance(main) + 18
        if voice:
            w += 10 + fms.horizontalAdvance(voice) + 4
        self.resize(w, self.HEIGHT)
        self._reposition()
        self.update()

    def _reposition(self):
        scr = QGuiApplication.primaryScreen()
        if scr is None:
            return
        g = scr.availableGeometry()
        m = self.margin
        x = g.right() - self.width() - m + 1 if "right" in self.corner else g.left() + m
        if "center" in self.corner:
            x = g.center().x() - self.width() // 2
        y = g.bottom() - self.height() - m + 1 if "bottom" in self.corner else g.top() + m
        self.move(x, y)

    def paintEvent(self, e):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        col = STATE_COLORS[self.state]
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        rad = r.height() / 2
        p.setBrush(BG)
        border = QColor(col)
        border.setAlpha(int(90 + 140 * self._glow) if self.state != "idle" else 60)
        p.setPen(QPen(border, 1.2))
        p.drawRoundedRect(r, rad, rad)
        # ícone
        icon_r = QRectF(r.left() + 10, r.center().y() - 9, 18, 18)
        kind = {"idle": "mic", "listening": "mic", "capturing": "camera", "translating": "spinner",
                "done": "check", "error": "alert"}[self.state]
        if self.state == "listening":  # pulso
            halo = QColor(col)
            halo.setAlpha(int(70 * (0.5 + 0.5 * math.sin(self._phase * math.pi * 4))))
            p.setPen(Qt.NoPen)
            p.setBrush(halo)
            p.drawEllipse(icon_r.center(), 11, 11)
        draw_icon(p, kind, icon_r, col, self._phase)
        # textos
        x = icon_r.right() + 8
        p.setFont(self._font)
        p.setPen(FG)
        fm = QFontMetrics(self._font)
        p.drawText(QRectF(x, r.top(), fm.horizontalAdvance(self._main_txt) + 2, r.height()),
                   Qt.AlignVCenter | Qt.AlignLeft, self._main_txt)
        if self._voice_txt:
            x += fm.horizontalAdvance(self._main_txt) + 10
            p.setFont(self._font_small)
            p.setPen(ACCENT if self.state != "error" else FG_DIM)
            p.drawText(QRectF(x, r.top(), r.right() - x, r.height()), Qt.AlignVCenter | Qt.AlignLeft, self._voice_txt)
        p.end()


# --------------------------------------------------------------------------- overlay de resultado
class _ImageView(QWidget):
    """Pinta um QPixmap escalado (preenchendo ou mantendo proporção)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.pixmap: Optional[QPixmap] = None
        self.keep_aspect = True
        self.radius = 8.0

    def set_pixmap(self, pm: Optional[QPixmap]):
        self.pixmap = pm
        self.update()

    def paintEvent(self, e):  # noqa: N802
        if not self.pixmap or self.pixmap.isNull():
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        area = QRectF(self.rect())
        if self.keep_aspect:
            sz = QSize(self.pixmap.width(), self.pixmap.height()).scaled(self.size(), Qt.KeepAspectRatio)
            target = QRectF(area.center().x() - sz.width() / 2, area.center().y() - sz.height() / 2,
                            sz.width(), sz.height())
        else:
            target = area
        clip = QPainterPath()
        clip.addRoundedRect(target, self.radius, self.radius)
        p.setClipPath(clip)
        p.drawPixmap(target, self.pixmap, QRectF(self.pixmap.rect()))
        p.setClipping(False)
        p.setPen(QPen(QColor(0, 229, 255, 120), 1.2))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(target.adjusted(0.5, 0.5, -0.5, -0.5), self.radius, self.radius)
        p.end()


class _Header(QWidget):
    """Barra de título/ferramentas (arrastável no modo painel)."""

    def __init__(self, owner: "ResultOverlay"):
        super().__init__(owner)
        self.owner = owner
        self.setAttribute(Qt.WA_StyledBackground, False)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 2, 4, 2)
        lay.setSpacing(6)
        self.dot = QLabel("\u25cf")
        self.dot.setStyleSheet("color: rgb(0,255,163); font-size: 9pt;")
        self.title = QLabel("Tradução")
        self.title.setFont(ui_font(9.5, bold=True))
        self.title.setStyleSheet("color: rgb(230,236,255);")
        self.meta = QLabel("")
        self.meta.setFont(ui_font(8.5))
        self.meta.setStyleSheet("color: rgb(140,150,175);")
        self.btn_save = IconButton("save", "Salvar imagem em captures/", accent=STATE_COLORS["done"])
        self.btn_mode = IconButton("panel", "Alternar sobreposição / painel")
        self.btn_close = IconButton("close", "Fechar (Esc)", accent=STATE_COLORS["error"])
        lay.addWidget(self.dot)
        lay.addWidget(self.title)
        lay.addWidget(self.meta)
        lay.addStretch(1)
        lay.addWidget(self.btn_save)
        lay.addWidget(self.btn_mode)
        lay.addWidget(self.btn_close)
        self._drag: Optional[QPoint] = None
        self.compact = False

    def paintEvent(self, e):  # noqa: N802
        if not self.compact:
            return  # no modo painel o fundo é pintado pela janela
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setBrush(BG)
        p.setPen(QPen(QColor(0, 229, 255, 110), 1))
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        p.end()

    def mousePressEvent(self, e):  # noqa: N802
        if e.button() == Qt.LeftButton:
            self._drag = e.globalPosition().toPoint() - self.owner.frameGeometry().topLeft()

    def mouseMoveEvent(self, e):  # noqa: N802
        if self._drag is not None and e.buttons() & Qt.LeftButton:
            self.owner.move(e.globalPosition().toPoint() - self._drag)
            if self.owner.mode == "panel":
                self.owner.user_moved = True

    def mouseReleaseEvent(self, e):  # noqa: N802
        self._drag = None

    def mouseDoubleClickEvent(self, e):  # noqa: N802
        self.owner.toggle_mode()


class ResultOverlay(QWidget):
    """Mostra o resultado: imagem traduzida sobre o bbox (overlay) ou janela lateral (panel)."""

    closed = Signal()
    mode_changed = Signal(str)
    save_requested = Signal()

    HEADER_H = 34
    PANEL_MIN = QSize(320, 180)

    def __init__(self, mode: str = "overlay", opacity: float = 0.95, auto_hide_seconds: float = 0.0,
                 pill_corner: str = "top-right"):
        super().__init__(None, HUD_FLAGS)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setWindowTitle("Tradutor — resultado")
        self.mode = mode if mode in ("overlay", "panel") else "overlay"
        self.opacity = max(0.2, min(1.0, float(opacity)))
        self.auto_hide_seconds = float(auto_hide_seconds or 0)
        self.pill_corner = pill_corner
        self.user_moved = False
        self._panel_geom: Optional[QRect] = None
        self._bbox_rect: Optional[QRect] = None
        self._screen = None
        self._pixmap: Optional[QPixmap] = None
        self._text_mode = False

        self.header = _Header(self)
        self.header.btn_save.clicked.connect(self.save_requested.emit)
        self.header.btn_close.clicked.connect(self.dismiss)
        self.header.btn_mode.clicked.connect(self.toggle_mode)
        self._click_through = False
        self._realtime = False

        self.image = _ImageView(self)

        self.text_box = QScrollArea(self)
        self.text_box.setWidgetResizable(True)
        self.text_box.setFrameShape(QFrame.NoFrame)
        self.text_box.setStyleSheet(
            "QScrollArea{background:transparent;} QScrollArea > QWidget > QWidget{background:transparent;}"
            "QScrollBar:vertical{background:transparent;width:8px;margin:2px;}"
            "QScrollBar::handle:vertical{background:rgba(0,229,255,90);border-radius:4px;min-height:24px;}"
            "QScrollBar::add-line,QScrollBar::sub-line{height:0;}"
        )
        inner = QWidget()
        v = QVBoxLayout(inner)
        v.setContentsMargins(6, 4, 6, 4)
        v.setSpacing(10)
        self.lbl_translated = QLabel()
        self.lbl_translated.setWordWrap(True)
        self.lbl_translated.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.lbl_translated.setFont(ui_font(13, bold=True))
        self.lbl_translated.setStyleSheet("color: rgb(235,240,255);")
        self.lbl_original = QLabel()
        self.lbl_original.setWordWrap(True)
        self.lbl_original.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.lbl_original.setFont(ui_font(9))
        self.lbl_original.setStyleSheet("color: rgb(140,150,175);")
        v.addWidget(self.lbl_translated)
        v.addWidget(self.lbl_original)
        v.addStretch(1)
        self.text_box.setWidget(inner)

        self.grip = QSizeGrip(self)
        self.grip.setFixedSize(16, 16)
        self.grip.setStyleSheet("background: transparent;")

        self._hide_timer = QTimer(self, singleShot=True)
        self._hide_timer.timeout.connect(self.dismiss)
        self._apply_mode_ui()

    # ------------------------------------------------------------------ API
    def set_realtime(self, enabled: bool) -> None:
        self._realtime = bool(enabled)
        self.set_click_through(enabled and self.mode == "overlay")
        if enabled:
            self._hide_timer.stop()
        self.header.setVisible(not (enabled and self.mode == "overlay"))

    def set_click_through(self, enabled: bool) -> None:
        from . import winutil

        self._click_through = bool(enabled)
        winutil.set_click_through(self, self._click_through)

    def show_result(self, result, screen, bbox_rect: QRect, realtime: bool = False) -> None:
        self._screen = screen
        self._bbox_rect = QRect(bbox_rect)
        self._pixmap = None
        img = getattr(result, "translated_image", None)
        if img:
            pm = QPixmap(str(Path(img)))
            if not pm.isNull():
                self._pixmap = pm
        self._text_mode = self._pixmap is None
        self.image.set_pixmap(self._pixmap)

        translated = getattr(result, "text_translated", None) or ""
        original = getattr(result, "text_original", None) or ""
        if self._text_mode and not translated:
            translated = "(sem texto traduzido)"
        self.lbl_translated.setText(translated)
        self.lbl_original.setText(original)
        self.lbl_original.setVisible(bool(original))

        provider = getattr(result, "provider", "") or "tradutor"
        elapsed = float(getattr(result, "elapsed", 0.0) or 0.0)
        tag = "Tempo real" if realtime else provider
        self.header.meta.setText(f"{tag} \u00b7 {elapsed:.1f}s")
        self._realtime = bool(realtime)
        self._apply_mode_ui()
        self._place()
        self.setWindowOpacity(self.opacity)
        self.show()
        self.raise_()
        # Reaplica click-through após show() no modo tempo real (overlay)
        self.set_click_through(self._realtime and self.mode == "overlay")
        if self._realtime:
            self._hide_timer.stop()
        else:
            self._restart_auto_hide()

    def has_result(self) -> bool:
        return self._bbox_rect is not None

    def set_mode(self, mode: str) -> None:
        if mode not in ("overlay", "panel") or mode == self.mode:
            return
        if self.mode == "panel" and self.isVisible():
            self._panel_geom = self.geometry()
        self.mode = mode
        self._apply_mode_ui()
        if self.has_result():
            self._place()
        self.mode_changed.emit(mode)

    def toggle_mode(self) -> None:
        self.set_mode("panel" if self.mode == "overlay" else "overlay")

    def dismiss(self) -> None:
        self._hide_timer.stop()
        if self.mode == "panel" and self.isVisible():
            self._panel_geom = self.geometry()
        self.hide()
        self.closed.emit()

    def reshow(self) -> None:
        if self.has_result():
            self._place()
            self.show()
            self.raise_()
            self._restart_auto_hide()

    # ------------------------------------------------------------------ layout
    @property
    def _floating(self) -> bool:
        """Overlay com imagem: cabeçalho compacto flutuando acima do bbox."""
        return self.mode == "overlay" and not self._text_mode

    def _apply_mode_ui(self):
        self.header.compact = self._floating
        self.header.setVisible(not (self._realtime and self.mode == "overlay"))
        self.header.btn_mode.kind = "panel" if self.mode == "overlay" else "overlay"
        self.header.btn_mode.update()
        self.image.setVisible(not self._text_mode)
        self.image.keep_aspect = not self._floating
        self.image.radius = 4.0 if self._floating else 8.0
        self.text_box.setVisible(self._text_mode)
        self.grip.setVisible(self.mode == "panel")
        self.header.setCursor(Qt.SizeAllCursor if self.mode == "panel" else Qt.ArrowCursor)
        if self.isVisible():
            self.set_click_through(self._realtime and self.mode == "overlay")
        self._layout_children()
        self.update()

    def _place(self):
        scr = self._screen or QGuiApplication.primaryScreen()
        avail = scr.availableGeometry()
        full = scr.geometry()
        b = self._bbox_rect or QRect(avail.center().x() - 300, avail.center().y() - 150, 600, 300)
        if self._floating:
            room_above = b.top() - full.top() >= self.HEADER_H + 2
            self._header_above = room_above
            if room_above:
                self.setGeometry(QRect(b.left(), b.top() - self.HEADER_H, b.width(), b.height() + self.HEADER_H))
            else:
                self.setGeometry(b)
        elif self.mode == "overlay":  # texto sobre o bbox
            w = max(self.PANEL_MIN.width(), min(b.width(), 720))
            h = max(self.PANEL_MIN.height(), min(b.height(), 420))
            x = b.center().x() - w // 2
            y = b.center().y() - h // 2
            r = QRect(x, y, w, h)
            self.setGeometry(self._clamp(r, avail))
        else:  # painel lateral
            if self._panel_geom is not None and self.user_moved:
                self.setGeometry(self._clamp(self._panel_geom, avail))
            else:
                w = max(self.PANEL_MIN.width(), int(avail.width() * 0.34))
                if self._pixmap is not None and not self._pixmap.isNull():
                    ratio = self._pixmap.height() / max(1, self._pixmap.width())
                    h = int((w - 20) * ratio) + self.HEADER_H + 20
                else:
                    h = int(avail.height() * 0.4)
                h = max(self.PANEL_MIN.height(), min(h, avail.height() - 40))
                r = QRect(avail.right() - w - 16 + 1, avail.top() + 60, w, h)
                self.setGeometry(self._clamp(r, avail))
        self._layout_children()

    @staticmethod
    def _clamp(r: QRect, avail: QRect) -> QRect:
        r = QRect(r)
        r.setWidth(min(r.width(), avail.width()))
        r.setHeight(min(r.height(), avail.height()))
        if r.right() > avail.right():
            r.moveRight(avail.right())
        if r.bottom() > avail.bottom():
            r.moveBottom(avail.bottom())
        if r.left() < avail.left():
            r.moveLeft(avail.left())
        if r.top() < avail.top():
            r.moveTop(avail.top())
        return r

    def _layout_children(self):
        w, h = self.width(), self.height()
        hh = self.HEADER_H
        if self._floating:
            if self.header.layout() is not None:
                self.header.layout().invalidate()
            self.header.adjustSize()
            hw = min(w, max(self.header.sizeHint().width(), 200))
            above = getattr(self, "_header_above", True)
            if above:
                hx, hy = w - hw, 3
            else:
                hy = 10
                hx = 12 if "center" in self.pill_corner else (w - hw) // 2
            self.header.setGeometry(hx, hy, hw, hh - 6)
            self.header.raise_()
            self.image.setGeometry(0, hh if above else 0, w, h - (hh if above else 0))
        else:
            self.header.setGeometry(0, 0, w, hh)
            body = QRect(10, hh + 2, w - 20, h - hh - 12)
            self.image.setGeometry(body)
            self.text_box.setGeometry(body.adjusted(4, 4, -4, -4))
        self.grip.move(w - self.grip.width() - 2, h - self.grip.height() - 2)
        self.grip.raise_()

    def resizeEvent(self, e):  # noqa: N802
        self._layout_children()
        super().resizeEvent(e)

    def paintEvent(self, e):  # noqa: N802
        if self._floating:
            return  # só a imagem e o cabeçalho flutuante
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setBrush(BG)
        p.setPen(QPen(BORDER, 1))
        p.drawRoundedRect(r, 12, 12)
        # acento neon no topo
        p.setPen(QPen(QColor(0, 229, 255, 160), 2, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(r.left() + 14, r.top() + 1.5), QPointF(r.left() + 70, r.top() + 1.5))
        p.setPen(QPen(BORDER, 1))
        p.drawLine(QPointF(r.left() + 10, self.HEADER_H - 0.5), QPointF(r.right() - 10, self.HEADER_H - 0.5))
        if self.mode == "panel":  # marcas do grip
            p.setPen(QPen(QColor(255, 255, 255, 70), 1.2))
            for i in range(3):
                d = 5 + i * 4
                p.drawLine(QPointF(r.right() - d, r.bottom() - 3), QPointF(r.right() - 3, r.bottom() - d))
        p.end()

    # ------------------------------------------------------------------ interação
    def _restart_auto_hide(self):
        self._hide_timer.stop()
        if self.auto_hide_seconds > 0 and not self.underMouse():
            self._hide_timer.start(int(self.auto_hide_seconds * 1000))

    def enterEvent(self, e):  # noqa: N802
        self._hide_timer.stop()  # não esconder enquanto o mouse está em cima
        super().enterEvent(e)

    def leaveEvent(self, e):  # noqa: N802
        if self.isVisible():
            self._restart_auto_hide()
        super().leaveEvent(e)

    def keyPressEvent(self, e):  # noqa: N802
        if e.key() == Qt.Key_Escape:
            self.dismiss()
        elif e.key() in (Qt.Key_Tab, Qt.Key_M):
            self.toggle_mode()
        else:
            super().keyPressEvent(e)

    def mousePressEvent(self, e):  # noqa: N802
        if e.button() == Qt.RightButton:
            self.dismiss()
        else:
            self.activateWindow()  # garante foco para Esc
            super().mousePressEvent(e)


# --------------------------------------------------------------------------- janela da taskbar
PANEL_QSS = """
QWidget#TaskbarWindow {
    background-color: rgb(14, 16, 26);
    color: rgb(230, 236, 255);
    font-family: 'Segoe UI';
}
QLabel#AppTitle {
    color: rgb(240, 244, 255);
    font-size: 13pt;
    font-weight: 700;
}
QLabel#AppSub {
    color: rgb(140, 150, 175);
    font-size: 8.5pt;
}
QFrame#StatusCard {
    background-color: rgb(22, 25, 38);
    border: 1px solid rgba(255, 255, 255, 28);
    border-radius: 10px;
}
QLabel#StatusText {
    color: rgb(230, 236, 255);
    font-size: 9.5pt;
    font-weight: 600;
    padding: 0px;
}
QLabel#VoiceText {
    color: rgb(0, 229, 255);
    font-size: 9pt;
    padding: 0px;
}
QPushButton {
    background-color: rgb(26, 30, 46);
    color: rgb(230, 236, 255);
    border: 1px solid rgba(255, 255, 255, 30);
    border-radius: 8px;
    padding: 9px 14px;
    font-size: 9.5pt;
    font-weight: 600;
    text-align: left;
}
QPushButton:hover {
    background-color: rgba(0, 229, 255, 32);
    border: 1px solid rgba(0, 229, 255, 140);
    color: white;
}
QPushButton:pressed {
    background-color: rgba(0, 229, 255, 58);
}
QPushButton#PrimaryBtn {
    background-color: rgba(0, 229, 255, 35);
    border: 1px solid rgba(0, 229, 255, 160);
    color: white;
}
QPushButton#PrimaryBtn:hover {
    background-color: rgba(0, 229, 255, 65);
}
QPushButton#QuitBtn {
    background-color: rgba(255, 61, 113, 22);
    border: 1px solid rgba(255, 61, 113, 100);
    color: rgb(255, 160, 185);
    text-align: center;
}
QPushButton#QuitBtn:hover {
    background-color: rgba(255, 61, 113, 55);
    color: white;
}
QLabel#FooterTip {
    color: rgb(120, 132, 160);
    font-size: 8pt;
}
"""


class TaskbarWindow(QWidget):
    """Janela normal que mantém o ícone do app visível na barra de tarefas (taskbar).

    Inicia minimizada para não atrapalhar o jogo. Ao clicar no ícone da taskbar,
    abre um painel compacto com status e ações rápidas.
    """

    translate_requested = Signal()
    repeat_requested = Signal()
    toggle_realtime_requested = Signal()
    save_requested = Signal()
    toggle_hud_requested = Signal()
    toggle_mode_requested = Signal()
    open_captures_requested = Signal()
    check_update_requested = Signal()
    source_lang_changed = Signal(str)
    provider_changed = Signal(str)
    quit_requested = Signal()

    def __init__(self, icon: QIcon, hotkey_translate: str = "", hotkey_toggle_hud: str = "",
                 version: str = "", source_lang: str = "auto", provider: str = "google"):
        super().__init__(None, Qt.Window | Qt.WindowTitleHint | Qt.WindowSystemMenuHint | Qt.WindowMinimizeButtonHint | Qt.WindowCloseButtonHint)
        self.setObjectName("TaskbarWindow")
        self.version = version
        self.setWindowTitle(f"Tradutor de Jogos v{version}" if version else "Tradutor de Jogos")
        self.setWindowIcon(icon)
        self.setStyleSheet(PANEL_QSS)
        self.setFixedSize(445, 640)
        self._allow_close = False
        self._rt_active = False

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 14)
        root.setSpacing(10)

        # Cabeçalho
        hdr = QHBoxLayout()
        hdr.setSpacing(10)
        ico_lbl = QLabel()
        ico_lbl.setPixmap(icon.pixmap(36, 36))
        ico_lbl.setFixedSize(36, 36)
        hdr.addWidget(ico_lbl)
        title_box = QVBoxLayout()
        title_box.setSpacing(1)
        t = QLabel("Tradutor de Jogos")
        t.setObjectName("AppTitle")
        sub_txt = f"v{version} \u00b7 Voz + Google Tradutor" if version else "Voz + Google Tradutor"
        sub = QLabel(sub_txt)
        sub.setObjectName("AppSub")
        title_box.addWidget(t)
        title_box.addWidget(sub)
        hdr.addLayout(title_box, 1)
        self.btn_update = UpdateButton("Buscar Atualizações", "Buscar atualizações no GitHub", accent=STATE_COLORS["done"])
        self.btn_update.clicked.connect(self.check_update_requested.emit)
        hdr.addWidget(self.btn_update, 0, Qt.AlignVCenter)
        root.addLayout(hdr)

        # Card de status
        card = QFrame()
        card.setObjectName("StatusCard")
        card.setMinimumHeight(64)
        cl = QVBoxLayout(card)
        cl.setContentsMargins(14, 11, 14, 11)
        cl.setSpacing(6)
        row = QHBoxLayout()
        row.setSpacing(8)
        self._dot = QLabel()
        self._dot.setFixedSize(10, 10)
        row.addWidget(self._dot, 0, Qt.AlignVCenter)
        self._status_lbl = QLabel(STATE_LABELS["idle"])
        self._status_lbl.setObjectName("StatusText")
        self._status_lbl.setWordWrap(True)
        row.addWidget(self._status_lbl, 1)
        cl.addLayout(row)
        self._voice_lbl = QLabel("")
        self._voice_lbl.setObjectName("VoiceText")
        self._voice_lbl.setWordWrap(True)
        self._voice_lbl.hide()
        cl.addWidget(self._voice_lbl)
        root.addWidget(card)

        # Seletor rápido de idioma de origem (ajuda muito em fontes estilizadas de jogos)
        lang_row = QHBoxLayout()
        lang_row.setSpacing(8)
        lang_lbl = QLabel("Idioma na tela:")
        lang_lbl.setStyleSheet("color: rgb(195, 205, 230); font-size: 9pt; font-weight: 600;")
        self.combo_lang = QComboBox()
        self.combo_lang.setStyleSheet(
            "QComboBox { background-color: rgb(24, 28, 44); color: rgb(230, 236, 255); "
            "border: 1px solid rgba(255, 255, 255, 38); border-radius: 7px; padding: 5px 10px; font-size: 9pt; }"
            "QComboBox QAbstractItemView { background-color: rgb(20, 23, 36); color: rgb(230, 236, 255); "
            "selection-background-color: rgba(0, 229, 255, 55); }"
        )
        lang_items = [
            ("Automático (EN / JA / etc.)", "auto"),
            ("Inglês", "en"),
            ("Japonês", "ja"),
            ("Espanhol", "es"),
            ("Coreano", "ko"),
            ("Chinês", "zh-CN"),
        ]
        cur_idx = 0
        for idx, (lbl, code) in enumerate(lang_items):
            self.combo_lang.addItem(lbl, code)
            if code.lower() == (source_lang or "auto").lower():
                cur_idx = idx
        self.combo_lang.setCurrentIndex(cur_idx)
        self.combo_lang.currentIndexChanged.connect(
            lambda _i: self.source_lang_changed.emit(str(self.combo_lang.currentData() or "auto"))
        )
        lang_row.addWidget(lang_lbl)
        lang_row.addWidget(self.combo_lang, 1)
        root.addLayout(lang_row)

        # Seletor rápido do motor de tradução online
        prov_row = QHBoxLayout()
        prov_row.setSpacing(8)
        prov_lbl = QLabel("Tradutor:")
        prov_lbl.setStyleSheet("color: rgb(195, 205, 230); font-size: 9pt; font-weight: 600;")
        self.combo_provider = QComboBox()
        self.combo_provider.setStyleSheet(self.combo_lang.styleSheet())
        prov_items = [
            ("Google Tradutor (GTX)", "google"),
            ("Google Tradutor (Rápido / Alt)", "google_chrome"),
            ("MyMemory (Alternativo)", "mymemory"),
        ]
        p_idx = 0
        for idx, (lbl, code) in enumerate(prov_items):
            self.combo_provider.addItem(lbl, code)
            if code.lower() == (provider or "google").lower():
                p_idx = idx
        self.combo_provider.setCurrentIndex(p_idx)
        self.combo_provider.currentIndexChanged.connect(
            lambda _i: self.provider_changed.emit(str(self.combo_provider.currentData() or "google"))
        )
        prov_row.addWidget(prov_lbl)
        prov_row.addWidget(self.combo_provider, 1)
        root.addLayout(prov_row)

        # Ações rápidas
        def btn(text: str, slot, obj_name: str = "") -> QPushButton:
            b = QPushButton(text)
            if obj_name:
                b.setObjectName(obj_name)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(slot)
            root.addWidget(b)
            return b

        tr_label = f"Traduzir agora    ({hotkey_translate})" if hotkey_translate else "Traduzir agora"
        tg_label = f"Mostrar/Esconder HUD    ({hotkey_toggle_hud})" if hotkey_toggle_hud else "Mostrar/Esconder HUD"
        btn(tr_label, self.translate_requested.emit, "PrimaryBtn")
        self._rt_btn = btn("Traduzir em tempo real (selecionar área)…", self.toggle_realtime_requested.emit)
        btn("Repetir última tradução", self.repeat_requested.emit)
        btn("Salvar última tradução em captures/", self.save_requested.emit)
        btn(tg_label, self.toggle_hud_requested.emit)
        btn("Alternar sobreposição / painel", self.toggle_mode_requested.emit)
        btn("Abrir pasta de capturas salvas", self.open_captures_requested.emit)

        root.addStretch(1)

        bottom = QHBoxLayout()
        bottom.setSpacing(8)
        min_btn = QPushButton("Minimizar")
        min_btn.setCursor(Qt.PointingHandCursor)
        min_btn.clicked.connect(self.showMinimized)
        bottom.addWidget(min_btn, 1)
        quit_btn = QPushButton("Sair")
        quit_btn.setObjectName("QuitBtn")
        quit_btn.setCursor(Qt.PointingHandCursor)
        quit_btn.clicked.connect(self.quit_requested.emit)
        bottom.addWidget(quit_btn, 1)
        root.addLayout(bottom)

        tip = QLabel("Dica: minimize para deixar só o ícone na barra de tarefas.")
        tip.setObjectName("FooterTip")
        tip.setAlignment(Qt.AlignCenter)
        root.addWidget(tip)

        self.set_state("idle", STATE_LABELS["idle"])

    def set_state(self, state: str, message: str = "") -> None:
        color = STATE_COLORS.get(state, STATE_COLORS["idle"])
        self._dot.setStyleSheet(
            f"background-color: {color.name()}; border-radius: 5px;"
        )
        self._status_lbl.setText(message or STATE_LABELS.get(state, state))

    def set_voice(self, text: str) -> None:
        if text:
            self._voice_lbl.setText(f"\u201c{text}\u201d")
            self._voice_lbl.show()
        else:
            self._voice_lbl.hide()

    def set_update_state(self, state: str, tooltip: str = "") -> None:
        """Atualiza aparência do botão de atualização: 'idle', 'checking', 'available'."""
        if state == "checking":
            self.btn_update.setEnabled(False)
            self.btn_update.accent = STATE_COLORS["translating"]
            self.btn_update.setText("Verificando…")
            self.btn_update.setToolTip(tooltip or "Verificando atualizações…")
        elif state == "available":
            self.btn_update.setEnabled(True)
            self.btn_update.accent = STATE_COLORS["done"]
            self.btn_update.setText("Nova versão!")
            self.btn_update.setToolTip(tooltip or "Nova atualização disponível!")
        else:
            self.btn_update.setEnabled(True)
            self.btn_update.accent = STATE_COLORS["done"]
            self.btn_update.setText("Buscar Atualizações")
            self.btn_update.setToolTip(tooltip or "Buscar atualizações no GitHub")
        self.btn_update.update()

    def set_realtime_state(self, active: bool, target_label: str = "") -> None:
        self._rt_active = bool(active)
        if active:
            short = target_label if len(target_label) <= 22 else target_label[:21] + "…"
            self._rt_btn.setText(f"Parar tempo real ({short})")
            self._rt_btn.setStyleSheet(
                "QPushButton { background-color: rgba(255, 196, 0, 40); border: 1px solid rgba(255, 196, 0, 170); color: white; }"
                "QPushButton:hover { background-color: rgba(255, 196, 0, 70); }"
            )
        else:
            self._rt_btn.setText("Traduzir em tempo real (selecionar área)…")
            self._rt_btn.setStyleSheet("")

    def restore_panel(self) -> None:
        self.setWindowState((self.windowState() & ~Qt.WindowMinimized) | Qt.WindowActive)
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def force_close(self) -> None:
        self._allow_close = True
        self.close()

    def closeEvent(self, e):  # noqa: N802
        if self._allow_close:
            super().closeEvent(e)
            return
        # Fechar pelo X ou menu "Fechar janela" da taskbar encerra o aplicativo.
        e.ignore()
        self.quit_requested.emit()


# --------------------------------------------------------------------------- seletor de tela/app (tempo real)
PICKER_QSS = PANEL_QSS + """
QDialog#RealtimePicker {
    background-color: rgb(14, 16, 26);
    color: rgb(230, 236, 255);
    font-family: 'Segoe UI';
}
QListWidget {
    background-color: rgb(20, 23, 36);
    color: rgb(230, 236, 255);
    border: 1px solid rgba(255, 255, 255, 32);
    border-radius: 8px;
    padding: 4px;
    font-size: 9.5pt;
    outline: none;
}
QListWidget::item {
    padding: 8px 10px;
    border-radius: 6px;
}
QListWidget::item:hover {
    background-color: rgba(0, 229, 255, 24);
}
QListWidget::item:selected {
    background-color: rgba(0, 229, 255, 55);
    color: white;
    border: 1px solid rgba(0, 229, 255, 140);
}
QComboBox {
    background-color: rgb(24, 28, 44);
    color: rgb(230, 236, 255);
    border: 1px solid rgba(255, 255, 255, 38);
    border-radius: 6px;
    padding: 5px 10px;
    font-size: 9.5pt;
}
QComboBox QAbstractItemView {
    background-color: rgb(20, 23, 36);
    color: rgb(230, 236, 255);
    selection-background-color: rgba(0, 229, 255, 55);
}
QCheckBox {
    color: rgb(220, 228, 250);
    font-size: 9.5pt;
    spacing: 8px;
}
QCheckBox::indicator {
    width: 17px;
    height: 17px;
    border-radius: 4px;
    border: 1px solid rgba(0, 229, 255, 130);
    background: rgb(22, 26, 40);
}
QCheckBox::indicator:checked {
    background: rgb(0, 200, 225);
    border: 1px solid rgb(0, 229, 255);
}
"""


class RealtimePickerDialog(QDialog):
    """Janela de seleção de monitor ou aplicativo para tradução em tempo real."""

    def __init__(
        self,
        icon: QIcon,
        default_interval: float = 3.0,
        default_layout: str = "cascade",
        default_select_region: bool = True,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.setObjectName("RealtimePicker")
        self.setWindowTitle("Tradução em Tempo Real — Selecionar Tela ou Aplicativo")
        self.setWindowIcon(icon)
        self.setWindowFlags(self.windowFlags() | Qt.WindowStaysOnTopHint)
        self.setStyleSheet(PICKER_QSS)
        self.resize(590, 580)
        self.selected_target: Optional[dict] = None
        self.selected_interval: float = float(default_interval or 3.0)
        self.selected_layout: str = default_layout if default_layout in ("cascade", "unified") else "cascade"
        self.select_region: bool = bool(default_select_region)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(10)

        title = QLabel("Selecione a tela ou aplicativo")
        title.setObjectName("AppTitle")
        sub = QLabel(
            "Exibe caixas de diálogo flutuantes direto sobre o texto (sem gerar prints nem encher a memória).\n"
            "Seus cliques passam direto para o jogo durante a tradução."
        )
        sub.setObjectName("AppSub")
        sub.setWordWrap(True)
        root.addWidget(title)
        root.addWidget(sub)

        self.list_widget = QListWidget()
        self.list_widget.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list_widget.setTextElideMode(Qt.ElideRight)
        self.list_widget.itemDoubleClicked.connect(lambda _it: self._accept_selection())
        self.list_widget.currentRowChanged.connect(lambda row: self.btn_start.setEnabled(row >= 0 and self._item_target(row) is not None))
        root.addWidget(self.list_widget, 1)

        opt_row = QHBoxLayout()
        opt_row.setSpacing(10)
        iv_lbl = QLabel("Intervalo:")
        iv_lbl.setStyleSheet("color: rgb(200, 210, 235); font-size: 9.5pt;")
        self.combo_interval = QComboBox()
        for sec in (2.0, 3.0, 5.0, 8.0, 12.0):
            self.combo_interval.addItem(f"A cada {int(sec)}s", sec)
        best_idx = min(range(self.combo_interval.count()),
                       key=lambda i: abs(float(self.combo_interval.itemData(i)) - self.selected_interval))
        self.combo_interval.setCurrentIndex(best_idx)

        btn_refresh = QPushButton("Atualizar lista")
        btn_refresh.setCursor(Qt.PointingHandCursor)
        btn_refresh.setStyleSheet("text-align: center; padding: 6px 12px;")
        btn_refresh.clicked.connect(self.refresh_targets)
        opt_row.addWidget(iv_lbl)
        opt_row.addWidget(self.combo_interval)
        opt_row.addStretch(1)
        opt_row.addWidget(btn_refresh)
        root.addLayout(opt_row)

        layout_row = QHBoxLayout()
        layout_row.setSpacing(10)
        ly_lbl = QLabel("Formato das caixas:")
        ly_lbl.setStyleSheet("color: rgb(200, 210, 235); font-size: 9.5pt;")
        self.combo_layout = QComboBox()
        self.combo_layout.addItem("Em cascata (sem sobreposição)", "cascade")
        self.combo_layout.addItem("Caixa grande única", "unified")
        self.combo_layout.setCurrentIndex(1 if self.selected_layout == "unified" else 0)
        layout_row.addWidget(ly_lbl)
        layout_row.addWidget(self.combo_layout, 1)
        root.addLayout(layout_row)

        self.chk_region = QCheckBox("Selecionar área específica da tela/app (recomendado)")
        self.chk_region.setChecked(self.select_region)
        self.chk_region.setCursor(Qt.PointingHandCursor)
        root.addWidget(self.chk_region)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        btn_cancel = QPushButton("Cancelar")
        btn_cancel.setCursor(Qt.PointingHandCursor)
        btn_cancel.setStyleSheet("text-align: center;")
        btn_cancel.clicked.connect(self.reject)
        self.btn_start = QPushButton("Próximo: selecionar área" if self.select_region else "Iniciar tempo real")
        self.chk_region.toggled.connect(
            lambda checked: self.btn_start.setText("Próximo: selecionar área" if checked else "Iniciar tempo real")
        )
        self.btn_start.setObjectName("PrimaryBtn")
        self.btn_start.setCursor(Qt.PointingHandCursor)
        self.btn_start.setStyleSheet(
            "QPushButton#PrimaryBtn { text-align: center; background-color: rgba(0, 229, 255, 45); border: 1px solid rgba(0, 229, 255, 180); color: white; }"
            "QPushButton#PrimaryBtn:disabled { background-color: rgb(30, 34, 48); border: 1px solid rgba(255,255,255,20); color: rgb(110,120,140); }"
        )
        self.btn_start.setEnabled(False)
        self.btn_start.clicked.connect(self._accept_selection)
        btn_row.addWidget(btn_cancel, 1)
        btn_row.addWidget(self.btn_start, 2)
        root.addLayout(btn_row)

        self.refresh_targets()

    def _item_target(self, row: int) -> Optional[dict]:
        it = self.list_widget.item(row)
        if it is None:
            return None
        data = it.data(Qt.UserRole)
        return data if isinstance(data, dict) else None

    def refresh_targets(self) -> None:
        from tradutor.capture import list_monitors, list_windows

        self.list_widget.clear()
        try:
            monitors = list_monitors()
        except Exception:
            monitors = []
        try:
            windows = list_windows()
        except Exception:
            windows = []

        if monitors:
            hdr = QListWidgetItem("── TELAS / MONITORES ──")
            hdr.setFlags(Qt.NoItemFlags)
            hdr.setForeground(QColor(0, 229, 255))
            self.list_widget.addItem(hdr)
            for m in monitors:
                it = QListWidgetItem(f"[TELA]   {m['label']}")
                it.setData(Qt.UserRole, m)
                self.list_widget.addItem(it)

        if windows:
            hdr = QListWidgetItem("── APLICATIVOS / JANELAS ABERTAS ──")
            hdr.setFlags(Qt.NoItemFlags)
            hdr.setForeground(QColor(0, 229, 255))
            self.list_widget.addItem(hdr)
            for w in windows:
                it = QListWidgetItem(f"[APP]    {w['label']}")
                it.setData(Qt.UserRole, w)
                self.list_widget.addItem(it)

        # Seleciona automaticamente o primeiro alvo válido
        for row in range(self.list_widget.count()):
            if self._item_target(row) is not None:
                self.list_widget.setCurrentRow(row)
                break

    def _accept_selection(self) -> None:
        t = self._item_target(self.list_widget.currentRow())
        if t is None:
            return
        self.selected_target = t
        self.selected_interval = float(self.combo_interval.currentData() or 3.0)
        self.selected_layout = str(self.combo_layout.currentData() or "cascade")
        self.select_region = bool(self.chk_region.isChecked())
        self.accept()


# --------------------------------------------------------------------------- seletor de área (arrastar mouse)
class RegionSelectorOverlay(QWidget):
    """Overlay translúcido para o usuário arrastar e selecionar a área de tradução."""

    region_selected = Signal(object)  # QRect lógico relativo ao alvo (ou None se cancelado)

    def __init__(self, target_rect: QRect, target_label: str = "", hint_rect: Optional[QRect] = None):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setCursor(Qt.CrossCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setWindowTitle("Tradutor — selecionar área")
        self.setGeometry(target_rect)
        self._target_label = target_label
        # Região local onde centralizar a pílula de instruções (útil com múltiplos monitores)
        self._hint_rect = QRect(hint_rect) if hint_rect is not None else QRect(0, 0, target_rect.width(), target_rect.height())
        self._origin: Optional[QPoint] = None
        self._current: Optional[QPoint] = None
        self._finished = False

    def _selection_rect(self) -> QRect:
        if self._origin is None or self._current is None:
            return QRect()
        return QRect(self._origin, self._current).normalized().intersected(self.rect())

    def paintEvent(self, e):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        sel = self._selection_rect()

        # Dim fora da seleção com recorte limpo dentro da área escolhida
        dim = QPainterPath()
        dim.addRect(QRectF(self.rect()))
        if not sel.isEmpty():
            hole = QPainterPath()
            hole.addRect(QRectF(sel))
            dim = dim.subtracted(hole)
        p.fillPath(dim, QColor(6, 8, 16, 128))

        # Borda sutil em volta do monitor/janela alvo
        p.setPen(QPen(QColor(0, 229, 255, 85), 2.0, Qt.DashLine))
        p.setBrush(Qt.NoBrush)
        p.drawRect(QRectF(self.rect()).adjusted(1, 1, -1, -1))

        # Retângulo selecionado
        if not sel.isEmpty():
            p.setPen(QPen(ACCENT, 2.2))
            p.setBrush(Qt.NoBrush)
            p.drawRect(QRectF(sel).adjusted(0.5, 0.5, -0.5, -0.5))
            # Cantos reforçados
            c_len = min(18, sel.width() // 3, sel.height() // 3)
            if c_len >= 6:
                p.setPen(QPen(QColor(0, 255, 190), 3.2))
                for (cx, cy, dx, dy) in (
                    (sel.left(), sel.top(), 1, 1),
                    (sel.right(), sel.top(), -1, 1),
                    (sel.left(), sel.bottom(), 1, -1),
                    (sel.right(), sel.bottom(), -1, -1),
                ):
                    p.drawLine(cx, cy, cx + c_len * dx, cy)
                    p.drawLine(cx, cy, cx, cy + c_len * dy)
            # Badge de dimensões
            dim_txt = f"{sel.width()} \u00d7 {sel.height()} px"
            f = ui_font(9.5, bold=True)
            fm = QFontMetrics(f)
            bw = fm.horizontalAdvance(dim_txt) + 18
            bh = 26
            bx = max(8, min(sel.left(), self.width() - bw - 8))
            by = sel.top() - bh - 8 if sel.top() >= bh + 12 else min(self.height() - bh - 8, sel.bottom() + 8)
            badge = QRectF(bx, by, bw, bh)
            p.setPen(QPen(ACCENT, 1.0))
            p.setBrush(QColor(12, 14, 24, 238))
            p.drawRoundedRect(badge, 6, 6)
            p.setFont(f)
            p.setPen(QColor(240, 245, 255))
            p.drawText(badge, Qt.AlignCenter, dim_txt)

        # Pílula de instruções no topo central do monitor principal
        prefix = f"{self._target_label}  \u2022  " if self._target_label else ""
        hint = f"{prefix}Arraste o mouse para selecionar a caixa de tradução  \u2022  Esc = cancelar"
        hf = ui_font(10.0, bold=True)
        hfm = QFontMetrics(hf)
        hr = self._hint_rect
        hw = min(hr.width() - 24, hfm.horizontalAdvance(hint) + 34)
        hh = 36
        hrect = QRectF(hr.x() + (hr.width() - hw) / 2, hr.y() + 18, hw, hh)
        p.setPen(QPen(ACCENT, 1.2))
        p.setBrush(QColor(12, 14, 24, 238))
        p.drawRoundedRect(hrect, hh / 2, hh / 2)
        p.setFont(hf)
        p.setPen(QColor(235, 242, 255))
        p.drawText(hrect, Qt.AlignCenter, hint)
        p.end()

    def _finish(self, rect: Optional[QRect]) -> None:
        if self._finished:
            return
        self._finished = True
        self.hide()
        self.region_selected.emit(rect)
        self.deleteLater()

    def mousePressEvent(self, e):  # noqa: N802
        if e.button() == Qt.RightButton:
            self._finish(None)
            return
        if e.button() == Qt.LeftButton:
            self._origin = e.position().toPoint()
            self._current = self._origin
            self.update()

    def mouseMoveEvent(self, e):  # noqa: N802
        if self._origin is not None:
            self._current = e.position().toPoint()
            self.update()

    def mouseReleaseEvent(self, e):  # noqa: N802
        if e.button() == Qt.LeftButton and self._origin is not None:
            self._current = e.position().toPoint()
            sel = self._selection_rect()
            if sel.width() >= 30 and sel.height() >= 20:
                self._finish(sel)
            else:
                # Clique curto sem arrastar limpa a seleção para tentar de novo
                self._origin = None
                self._current = None
                self.update()

    def keyPressEvent(self, e):  # noqa: N802
        if e.key() == Qt.Key_Escape:
            self._finish(None)
        elif e.key() in (Qt.Key_Return, Qt.Key_Enter):
            self._finish(self.rect())
        else:
            super().keyPressEvent(e)


# --------------------------------------------------------------------------- caixas flutuantes (tempo real)
class FloatingBlocksOverlay(QWidget):
    """Canvas transparente e click-through que desenha caixas de texto traduzido
    em cascata (sem sobreposição) ou em uma caixa grande única (sem imagens na memória)."""

    GAP = 7.0

    def __init__(self, opacity: float = 0.96, layout_mode: str = "exact"):
        super().__init__(None, HUD_FLAGS | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setFocusPolicy(Qt.NoFocus)
        self.setWindowTitle("Tradutor — caixas em tempo real")
        self.opacity = max(0.25, min(1.0, float(opacity)))
        self.layout_mode = layout_mode if layout_mode in ("exact", "cascade", "unified") else "exact"
        self._blocks: list[tuple[str, QRect]] = []  # (texto_traduzido, rect local ao overlay)

    def set_layout_mode(self, mode: str) -> None:
        self.layout_mode = mode if mode in ("exact", "cascade", "unified") else "exact"
        self.update()

    def set_blocks(self, blocks: list[tuple[str, QRect]], screen, screen_rect: QRect) -> None:
        """Recebe lista de (texto_traduzido, QRect lógico global) e o retângulo do alvo."""
        if not blocks or screen_rect.isEmpty():
            self.clear()
            return
        self.setGeometry(screen_rect)
        ox, oy = screen_rect.x(), screen_rect.y()
        local_blocks: list[tuple[str, QRect]] = []
        for text, r in blocks:
            if not text:
                continue
            local_blocks.append((text, QRect(r.x() - ox, r.y() - oy, max(20, r.width()), max(18, r.height()))))
        local_blocks.sort(key=lambda item: (item[1].y(), item[1].x()))
        self._blocks = local_blocks
        if not self._blocks:
            self.clear()
            return
        self.setWindowOpacity(self.opacity)
        if not self.isVisible():
            self.show()
        self.raise_()
        self.update()

    def clear(self) -> None:
        self._blocks = []
        self.hide()
        self.update()

    def _fit_single(self, text: str, box: QRect, font_scale: float = 1.0) -> tuple[QFont, QRectF]:
        """Calcula fonte legível e caixa ajustada para caber a tradução sem sair da tela."""
        pad_x, pad_y = 12, 7
        max_w = max(box.width() + 24, min(self.width() - 12, max(220, int(box.width() * 1.2))))
        max_h = max(box.height() + 18, min(self.height() - 12, int(box.height() * 1.85)))
        inner_w = max(40, max_w - pad_x * 2)

        if box.height() >= 90:
            start_pt = min(19.0, max(13.0, box.height() * 0.16))
        elif box.height() >= 55:
            start_pt = min(16.0, max(11.5, box.height() * 0.23))
        else:
            start_pt = max(9.5, min(15.0, box.height() * 0.5))
        start_pt = max(8.0, start_pt * font_scale)

        chosen_font = ui_font(max(8.0, 9.5 * font_scale), bold=True)
        chosen_br = QRect(0, 0, inner_w, 22)
        for pt_i in range(int(start_pt * 2), 15, -1):
            pt = pt_i / 2.0
            f = ui_font(pt, bold=True)
            fm = QFontMetrics(f)
            br = fm.boundingRect(QRect(0, 0, inner_w, 2000), Qt.TextWordWrap | Qt.AlignLeft, text)
            if br.height() + pad_y * 2 <= max_h:
                chosen_font = f
                chosen_br = br
                break
        else:
            fm = QFontMetrics(chosen_font)
            chosen_br = fm.boundingRect(QRect(0, 0, inner_w, 2000), Qt.TextWordWrap | Qt.AlignLeft, text)

        w = max(min(max_w, box.width() + 12), min(max_w, chosen_br.width() + pad_x * 2 + 6))
        h = max(24, min(self.height() - 8, chosen_br.height() + pad_y * 2 + 4))
        x = max(4, min(box.x() - 6, self.width() - w - 4))
        y = max(4, min(box.y() - 4, self.height() - h - 4))
        return chosen_font, QRectF(x, y, w, h)

    def _layout_cascade(self) -> list[tuple[str, QFont, QRectF]]:
        """Posiciona as caixas em cascata garantindo ZERO sobreposição entre elas."""
        gap = self.GAP
        avail_h = max(40.0, float(self.height() - 8))

        for scale in (1.0, 0.9, 0.8, 0.72):
            placed: list[tuple[str, QFont, QRectF]] = []
            overflow = False
            for text, box in self._blocks:
                font, rect = self._fit_single(text, box, font_scale=scale)
                # Empurra para baixo até não colidir com nenhuma caixa já posicionada
                moved = True
                iters = 0
                while moved and iters < 30:
                    moved = False
                    iters += 1
                    for _, _, other in placed:
                        # Checa sobreposição horizontal e vertical (com margem de segurança)
                        if rect.right() > other.left() - 2 and rect.left() < other.right() + 2:
                            if rect.bottom() > other.top() - gap and rect.top() < other.bottom() + gap:
                                rect.moveTop(other.bottom() + gap)
                                moved = True
                if rect.bottom() > self.height() - 4:
                    overflow = True
                placed.append((text, font, rect))

            if not overflow:
                return placed

            # Se a pilha passou do fundo, tenta deslocar todas para cima em bloco mantendo o espaçamento
            if placed:
                max_bottom = max(r.bottom() for _, _, r in placed)
                shift = max_bottom - (self.height() - 4)
                min_top = min(r.top() for _, _, r in placed)
                if shift <= min_top - 4:
                    return [(t, f, r.translated(0, -shift)) for t, f, r in placed]

            # Se ainda excede a altura disponível, reduz a fonte na próxima iteração (se houver)
            total_h = sum(r.height() for _, _, r in placed) + gap * max(0, len(placed) - 1)
            if total_h <= avail_h and placed:
                # Reempilha do topo em cascata estrita
                y_cur = 4.0
                out: list[tuple[str, QFont, QRectF]] = []
                for t, f, r in placed:
                    nr = QRectF(r.x(), y_cur, r.width(), r.height())
                    out.append((t, f, nr))
                    y_cur += nr.height() + gap
                return out

        # Último recurso: empilha tudo compacto do topo sem sobreposição
        y_cur = 4.0
        final: list[tuple[str, QFont, QRectF]] = []
        for t, f, r in placed:
            nr = QRectF(r.x(), y_cur, r.width(), r.height())
            final.append((t, f, nr))
            y_cur += nr.height() + 4.0
        return final

    def _layout_unified(self) -> list[tuple[str, QFont, QRectF]]:
        """Agrupa todas as traduções da região em uma única caixa grande organizada."""
        joined = "\n\n".join(text for text, _ in self._blocks)
        pad_x, pad_y = 18, 12
        max_w = max(180, self.width() - 16)
        max_h = max(60, self.height() - 16)
        inner_w = max(80, max_w - pad_x * 2)

        chosen_font = ui_font(10.0, bold=True)
        chosen_br = QRect(0, 0, inner_w, 30)
        for pt_i in range(30, 15, -1):  # 15pt .. 8pt
            f = ui_font(pt_i / 2.0, bold=True)
            fm = QFontMetrics(f)
            br = fm.boundingRect(QRect(0, 0, inner_w, 4000), Qt.TextWordWrap | Qt.AlignLeft, joined)
            if br.height() + pad_y * 2 <= max_h:
                chosen_font = f
                chosen_br = br
                break
        else:
            fm = QFontMetrics(chosen_font)
            chosen_br = fm.boundingRect(QRect(0, 0, inner_w, 4000), Qt.TextWordWrap | Qt.AlignLeft, joined)

        w = min(max_w, max(220, chosen_br.width() + pad_x * 2 + 8))
        h = min(max_h, max(44, chosen_br.height() + pad_y * 2 + 6))
        x = (self.width() - w) / 2.0
        y = max(6.0, min(self._blocks[0][1].y(), self.height() - h - 6.0))
        return [(joined, chosen_font, QRectF(x, y, w, h))]

    def _layout_exact(self) -> list[tuple[str, QFont, QRectF]]:
        """Mantém cada tradução na coordenada exata da escrita original,
        reduzindo a fonte o quanto precisar para preencher sem vazar."""
        placed: list[tuple[str, QFont, QRectF]] = []
        for text, box in self._blocks:
            bw = max(18, box.width())
            bh = max(14, box.height())
            pad_l = 8 if bw >= 50 else 3
            pad_r = 5 if bw >= 50 else 2
            pad_y = 2 if bh >= 24 else 1
            inner_w = max(10, bw - pad_l - pad_r)
            inner_h = max(10, bh - pad_y * 2)

            # Começa em tamanho confortável e vai reduzindo em passos de 0.5pt até caber exato
            if bh >= 90:
                start_pt = min(22.0, bh * 0.24)
            elif bh >= 45:
                start_pt = min(19.0, bh * 0.36)
            else:
                start_pt = min(16.0, max(9.0, bh * 0.68))

            chosen_font = ui_font(5.5, bold=True)
            for pt_i in range(max(12, int(start_pt * 2)), 10, -1):  # até 5.5pt
                f = ui_font(pt_i / 2.0, bold=True)
                fm = QFontMetrics(f)
                br = fm.boundingRect(QRect(0, 0, inner_w, 10000), Qt.TextWordWrap | Qt.AlignLeft, text)
                if br.height() <= inner_h + 1 and br.width() <= inner_w + 1:
                    chosen_font = f
                    break

            placed.append((text, chosen_font, QRectF(float(box.x()), float(box.y()), float(bw), float(bh))))
        return placed

    def _compute_layout(self) -> list[tuple[str, QFont, QRectF]]:
        if self.layout_mode == "exact":
            return self._layout_exact()
        if self.layout_mode == "unified":
            return self._layout_unified()
        return self._layout_cascade()

    def paintEvent(self, e):  # noqa: N802
        if not self._blocks:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)

        is_exact = (self.layout_mode == "exact")
        for text, font, rect in self._compute_layout():
            radius = 4.0 if (is_exact and rect.height() < 28) else 7.0
            p.setPen(Qt.NoPen)
            if not is_exact:
                p.setBrush(QColor(0, 0, 0, 145))
                p.drawRoundedRect(rect.translated(0, 2), radius, radius)

            p.setBrush(QColor(12, 14, 24, 248))
            p.setPen(QPen(QColor(0, 229, 255, 140), 1.0))
            p.drawRoundedRect(rect, radius, radius)

            if is_exact:
                accent_w = 2.0 if rect.width() >= 40 else 0.0
                if accent_w > 0:
                    p.setPen(Qt.NoPen)
                    p.setBrush(ACCENT)
                    p.drawRoundedRect(QRectF(rect.left() + 1.0, rect.top() + 2.0, accent_w, max(4.0, rect.height() - 4.0)), 1.0, 1.0)
                pad_l = 8 if rect.width() >= 50 else 2
                pad_r = 4 if rect.width() >= 50 else 2
                pad_y = 1 if rect.height() < 24 else 2
                text_rect = rect.adjusted(pad_l, pad_y, -pad_r, -pad_y)
            else:
                accent_rect = QRectF(rect.left() + 2.0, rect.top() + 6, 3.2, max(8.0, rect.height() - 12))
                p.setPen(Qt.NoPen)
                p.setBrush(ACCENT)
                p.drawRoundedRect(accent_rect, 1.6, 1.6)
                pad_l = 16 if self.layout_mode == "unified" else 13
                text_rect = rect.adjusted(pad_l, 6, -11, -6)

            p.setFont(font)
            p.setPen(QColor(244, 247, 255))
            p.drawText(text_rect, Qt.TextWordWrap | Qt.AlignLeft | Qt.AlignVCenter, text)
        p.end()
