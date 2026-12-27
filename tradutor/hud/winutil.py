"""Utilitários Win32 do HUD (ctypes, com fallback silencioso fora do Windows)."""
from __future__ import annotations

import logging
import sys

log = logging.getLogger(__name__)

WDA_NONE = 0x00
WDA_EXCLUDEFROMCAPTURE = 0x11

_IS_WIN = sys.platform == "win32"


def set_app_user_model_id(app_id: str = "IA.Tradutor.JogoVoz") -> bool:
    """Define o AppUserModelID no Windows para exibir o ícone próprio na taskbar."""
    if not _IS_WIN:
        return False
    try:
        import ctypes

        res = ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(str(app_id))
        return res == 0
    except Exception:  # pragma: no cover
        log.debug("SetCurrentProcessExplicitAppUserModelID falhou", exc_info=True)
        return False


def exclude_from_capture(widget, enabled: bool = True) -> bool:
    """Aplica SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE) na janela do widget.

    Retorna True se aplicado. Falha silenciosa (Windows < 10 2004, outro SO etc.).
    """
    if not _IS_WIN or not enabled:
        return False
    try:
        import ctypes
        from ctypes import wintypes

        hwnd = int(widget.winId())  # força a criação do HWND nativo
        user32 = ctypes.windll.user32
        user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
        user32.SetWindowDisplayAffinity.restype = wintypes.BOOL
        ok = bool(user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE))
        if not ok:
            log.debug("SetWindowDisplayAffinity falhou (err=%s)", ctypes.GetLastError())
        return ok
    except Exception:  # pragma: no cover - fallback silencioso
        log.debug("exclude_from_capture indisponível", exc_info=True)
        return False


def set_click_through(widget, enabled: bool) -> bool:
    """Alterna WS_EX_TRANSPARENT no Windows para cliques passarem direto para o jogo."""
    if not _IS_WIN:
        return False
    try:
        import ctypes

        GWL_EXSTYLE = -20
        WS_EX_LAYERED = 0x00080000
        WS_EX_TRANSPARENT = 0x00000020
        hwnd = int(widget.winId())
        user32 = ctypes.windll.user32
        ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        if enabled:
            ex |= WS_EX_LAYERED | WS_EX_TRANSPARENT
        else:
            ex &= ~WS_EX_TRANSPARENT
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex)
        return True
    except Exception:  # pragma: no cover
        log.debug("set_click_through indisponível", exc_info=True)
        return False


def _monitor_rects() -> dict[str, tuple[int, int, int, int]]:
    """{nome_do_dispositivo: (left, top, right, bottom)} em px físicos (processo DPI-aware)."""
    rects: dict[str, tuple[int, int, int, int]] = {}
    if not _IS_WIN:
        return rects
    try:
        import ctypes
        from ctypes import wintypes

        class MONITORINFOEXW(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD),
                ("szDevice", wintypes.WCHAR * 32),
            ]

        user32 = ctypes.windll.user32
        MonitorEnumProc = ctypes.WINFUNCTYPE(
            wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM
        )

        def _cb(hmon, _hdc, _rect, _lp):
            info = MONITORINFOEXW()
            info.cbSize = ctypes.sizeof(MONITORINFOEXW)
            if user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
                r = info.rcMonitor
                rects[info.szDevice] = (r.left, r.top, r.right, r.bottom)
            return True

        user32.EnumDisplayMonitors(None, None, MonitorEnumProc(_cb), 0)
    except Exception:  # pragma: no cover
        log.debug("EnumDisplayMonitors falhou", exc_info=True)
    return rects


def physical_to_logical(bbox: tuple[int, int, int, int]):
    """Converte bbox (left, top, width, height) em px físicos para (QScreen, QRect lógico).

    Usa o monitor que contém o centro do bbox. No Qt6/Windows, a origem de cada tela em
    coordenadas lógicas é a origem nativa e o tamanho é dividido pelo devicePixelRatio.
    """
    from PySide6.QtCore import QRect
    from PySide6.QtGui import QGuiApplication

    left, top, width, height = (int(v) for v in bbox)
    cx, cy = left + width // 2, top + height // 2
    screens = QGuiApplication.screens()
    native = _monitor_rects()

    chosen = None
    origin_phys = None
    # 1) correspondência exata pelo nome do dispositivo (\\.\DISPLAYn)
    for scr in screens:
        r = native.get(scr.name())
        if r and r[0] <= cx < r[2] and r[1] <= cy < r[3]:
            chosen, origin_phys = scr, (r[0], r[1])
            break
    # 2) heurística: origem nativa = origem lógica; tamanho nativo = lógico * dpr
    if chosen is None:
        for scr in screens:
            g, dpr = scr.geometry(), scr.devicePixelRatio()
            if g.x() <= cx < g.x() + g.width() * dpr and g.y() <= cy < g.y() + g.height() * dpr:
                chosen, origin_phys = scr, (g.x(), g.y())
                break
    if chosen is None:
        chosen = QGuiApplication.primaryScreen()
        g = chosen.geometry()
        origin_phys = (g.x(), g.y())

    dpr = chosen.devicePixelRatio() or 1.0
    g = chosen.geometry()
    lx = g.x() + round((left - origin_phys[0]) / dpr)
    ly = g.y() + round((top - origin_phys[1]) / dpr)
    rect = QRect(lx, ly, max(1, round(width / dpr)), max(1, round(height / dpr)))
    return chosen, rect
