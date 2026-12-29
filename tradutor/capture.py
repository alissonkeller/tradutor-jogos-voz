"""Captura de tela com mss (dono: CORE)."""
from __future__ import annotations

import ctypes
import logging
import os
import shutil
import tempfile
from ctypes import wintypes
from datetime import datetime
from pathlib import Path
from typing import Optional

from tradutor.config import Config

log = logging.getLogger(__name__)

Bbox = tuple[int, int, int, int]  # left, top, width, height (px físicos)
TEMP_DIR_NAME = "tradutor_jogos"


class WindowUnavailableError(RuntimeError):
    """Lançada quando uma janela selecionada está minimizada ou foi fechada."""

    def __init__(self, message: str, *, closed: bool = False) -> None:
        super().__init__(message)
        self.closed = closed


def temp_captures_dir() -> Path:
    return Path(tempfile.gettempdir()) / TEMP_DIR_NAME


def set_dpi_awareness() -> None:
    """Torna o processo DPI-aware (per-monitor v2). Chamar no início, antes de importar Qt."""
    try:
        if ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetDPIAware()
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def window_bbox(hwnd: int) -> Optional[Bbox]:
    """Retângulo (px físicos) de uma janela específica, sem sombra invisível DWM."""
    user32 = ctypes.windll.user32
    h = wintypes.HWND(int(hwnd))
    if not h or not user32.IsWindow(h):
        return None
    if user32.IsIconic(h):
        return None
    rect = wintypes.RECT()
    ok = False
    try:
        DWMWA_EXTENDED_FRAME_BOUNDS = 9
        ok = ctypes.windll.dwmapi.DwmGetWindowAttribute(
            h, DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(rect), ctypes.sizeof(rect)
        ) == 0
    except Exception:
        ok = False
    if not ok and not user32.GetWindowRect(h, ctypes.byref(rect)):
        return None
    w, h_px = rect.right - rect.left, rect.bottom - rect.top
    if w < 50 or h_px < 50:
        return None
    return rect.left, rect.top, w, h_px


def foreground_window_bbox() -> Optional[Bbox]:
    """Retângulo (px físicos) da janela em foco."""
    hwnd = ctypes.windll.user32.GetForegroundWindow()
    if not hwnd:
        return None
    return window_bbox(int(hwnd))


def list_monitors() -> list[dict]:
    """Lista os monitores disponíveis no sistema."""
    import mss

    items: list[dict] = []
    with mss.mss() as sct:
        # Índice 1..N são os monitores individuais; 0 é o desktop virtual inteiro
        for i in range(1, len(sct.monitors)):
            m = sct.monitors[i]
            bbox = (m["left"], m["top"], m["width"], m["height"])
            primary = (i == 1)
            label = f"Monitor {i} — {m['width']}×{m['height']}" + (" (principal)" if primary else "")
            items.append({
                "kind": "monitor",
                "index": i,
                "label": label,
                "title": f"Monitor {i}",
                "bbox": bbox,
                "primary": primary,
            })
        if len(sct.monitors) > 2:
            m = sct.monitors[0]
            items.append({
                "kind": "monitor",
                "index": 0,
                "label": f"Todos os monitores — {m['width']}×{m['height']}",
                "title": "Todos os monitores",
                "bbox": (m["left"], m["top"], m["width"], m["height"]),
                "primary": False,
            })
    return items


def list_windows(exclude_pid: Optional[int] = None) -> list[dict]:
    """Lista janelas de aplicativos abertas e visíveis (para seleção de tempo real)."""
    if exclude_pid is None:
        exclude_pid = os.getpid()
    user32 = ctypes.windll.user32
    dwmapi = getattr(ctypes.windll, "dwmapi", None)
    GWL_EXSTYLE = -20
    WS_EX_TOOLWINDOW = 0x00000080
    DWMWA_CLOAKED = 14
    EnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    results: list[dict] = []
    skip_titles = {"Program Manager", "Windows Input Experience", "Microsoft Text Input Application"}

    def _cb(hwnd, _lp):
        try:
            if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
                return True
            pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if exclude_pid and int(pid.value) == int(exclude_pid):
                return True
            ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            if ex & WS_EX_TOOLWINDOW:
                return True
            if dwmapi is not None:
                cloaked = wintypes.DWORD(0)
                if dwmapi.DwmGetWindowAttribute(
                    wintypes.HWND(hwnd), DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked)
                ) == 0 and cloaked.value != 0:
                    return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value.strip()
            if not title or title in skip_titles:
                return True
            bbox = window_bbox(int(hwnd))
            if bbox is None or bbox[2] < 120 or bbox[3] < 80:
                return True
            results.append({
                "kind": "window",
                "hwnd": int(hwnd),
                "pid": int(pid.value),
                "title": title,
                "label": f"{title} — {bbox[2]}×{bbox[3]}",
                "bbox": bbox,
            })
        except Exception:
            pass
        return True

    user32.EnumWindows(EnumProc(_cb), 0)
    results.sort(key=lambda w: w["title"].lower())
    return results


def _clip_to_virtual_screen(sct, bbox: Bbox) -> Bbox:
    v = sct.monitors[0]
    l = max(bbox[0], v["left"])
    t = max(bbox[1], v["top"])
    r = min(bbox[0] + bbox[2], v["left"] + v["width"])
    b = min(bbox[1] + bbox[3], v["top"] + v["height"])
    return l, t, max(0, r - l), max(0, b - t)


def is_mostly_black(img, threshold: int = 12) -> bool:
    """True se o print é praticamente todo preto (típico de tela cheia exclusiva)."""
    small = img.convert("L").resize((64, 36))
    _lo, hi = small.getextrema()
    hist = small.histogram()
    dark = sum(hist[: threshold + 1])
    return hi <= threshold or dark / (64 * 36) > 0.995


def frame_difference(img_a, img_b) -> float:
    """Diferença média absoluta (0..255) entre dois frames em miniatura P&B (sem numpy)."""
    from PIL import ImageChops, ImageStat

    if img_a is None or img_b is None:
        return 255.0
    if img_a.size != img_b.size:
        return 255.0
    a = img_a.convert("L").resize((96, 54))
    b = img_b.convert("L").resize((96, 54))
    diff = ImageChops.difference(a, b)
    return float(ImageStat.Stat(diff).mean[0])


class ScreenCapturer:
    def __init__(self, config: Config) -> None:
        self.config = config
        self.save_dir = config.path("captures_dir")
        self.temp_dir = temp_captures_dir()

    @property
    def dir(self) -> Path:
        """Diretório ativo de captura: temporário por padrão, ou captures/ se save_captures=True."""
        return self.save_dir if getattr(self.config, "save_captures", False) else self.temp_dir

    def capture(self) -> tuple[Path, Bbox, bool]:
        """Tira o print conforme config. Retorna (path, bbox, quase_preto)."""
        path, bbox, black, _img = self.capture_target(None)
        return path, bbox, black

    def _resolve_bbox(self, sct, target: Optional[dict] = None) -> Bbox:
        bbox: Optional[Bbox] = None
        if target is not None and target.get("kind") == "region":
            parent_hwnd = target.get("parent_hwnd")
            rel = target.get("rel_bbox")
            if parent_hwnd and rel:
                hwnd = int(parent_hwnd)
                user32 = ctypes.windll.user32
                if not user32.IsWindow(wintypes.HWND(hwnd)):
                    raise WindowUnavailableError("A janela selecionada foi fechada.", closed=True)
                if user32.IsIconic(wintypes.HWND(hwnd)):
                    raise WindowUnavailableError("A janela selecionada está minimizada.", closed=False)
                wb = window_bbox(hwnd)
                if wb is None:
                    raise WindowUnavailableError("Não foi possível obter a área da janela.", closed=False)
                rx, ry, rw, rh = (int(v) for v in rel)
                abs_box = (wb[0] + rx, wb[1] + ry, rw, rh)
            else:
                bx, by, bw, bh = (int(v) for v in target["bbox"])
                abs_box = (bx, by, bw, bh)
            bbox = _clip_to_virtual_screen(sct, abs_box)
            if bbox[2] < 30 or bbox[3] < 20:
                raise WindowUnavailableError("A área selecionada está fora da área visível.", closed=False)
        elif target is not None and target.get("kind") == "window":
            hwnd = int(target["hwnd"])
            user32 = ctypes.windll.user32
            if not user32.IsWindow(wintypes.HWND(hwnd)):
                raise WindowUnavailableError("A janela selecionada foi fechada.", closed=True)
            if user32.IsIconic(wintypes.HWND(hwnd)):
                raise WindowUnavailableError("A janela selecionada está minimizada.", closed=False)
            wb = window_bbox(hwnd)
            if wb is None:
                raise WindowUnavailableError("Não foi possível obter a área da janela.", closed=False)
            bbox = _clip_to_virtual_screen(sct, wb)
            if bbox[2] < 50 or bbox[3] < 50:
                raise WindowUnavailableError("A janela selecionada está fora da área visível.", closed=False)
        elif target is not None and target.get("kind") == "monitor":
            idx = int(target.get("index", 1))
            if idx < 0 or idx >= len(sct.monitors):
                idx = 1 if len(sct.monitors) > 1 else 0
            m = sct.monitors[idx]
            bbox = (m["left"], m["top"], m["width"], m["height"])
        else:
            if self.config.capture_mode == "foreground_window":
                fb = foreground_window_bbox()
                if fb:
                    bbox = _clip_to_virtual_screen(sct, fb)
                    if bbox[2] < 50 or bbox[3] < 50:
                        bbox = None
                if bbox is None:
                    log.warning("Janela em foco inválida; capturando o monitor")
            if bbox is None:
                idx = self.config.monitor_index
                if idx < 0 or idx >= len(sct.monitors):
                    log.warning("monitor_index %s inválido (há %d); usando 1", idx, len(sct.monitors) - 1)
                    idx = 1 if len(sct.monitors) > 1 else 0
                m = sct.monitors[idx]
                bbox = (m["left"], m["top"], m["width"], m["height"])
        return bbox

    def grab_frame(self, target: Optional[dict] = None):
        """Captura um frame SOMENTE em memória RAM (nenhum arquivo salvo em disco).

        Retorna ``(pil_image, bbox, quase_preto)``.
        """
        import mss
        from PIL import Image

        with mss.mss() as sct:
            bbox = self._resolve_bbox(sct, target)
            shot = sct.grab({"left": bbox[0], "top": bbox[1], "width": bbox[2], "height": bbox[3]})
            img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
        return img, bbox, is_mostly_black(img)

    def capture_target(self, target: Optional[dict] = None):
        """Captura o alvo especificado (monitor ou janela) ou usa o padrão do config.

        Retorna ``(path, bbox, quase_preto, pil_image)``.
        """
        out_dir = self.dir
        out_dir.mkdir(parents=True, exist_ok=True)
        img, bbox, black = self.grab_frame(target)

        ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
        path = out_dir / f"capture_{ts}.png"
        img.save(path, "PNG", compress_level=1)
        where = "permanente" if getattr(self.config, "save_captures", False) else "temp"
        log.info("Print (%s): %s bbox=%s%s", where, path.name, bbox, " (quase preto!)" if black else "")
        self.cleanup()
        return path, bbox, black, img

    def save_capture_to_disk(self, source_path: Path, translated_path: Optional[Path] = None) -> Path:
        """Copia captura temporária (e versão traduzida) para a pasta permanente captures/."""
        self.save_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        src = Path(source_path)
        tr = Path(translated_path) if translated_path else None
        if tr is not None and tr.is_file() and tr.resolve() != src.resolve():
            dst_tr = self.save_dir / f"salvo_{ts}_pt{tr.suffix or '.png'}"
            shutil.copy2(tr, dst_tr)
            if src.is_file():
                dst_src = self.save_dir / f"salvo_{ts}{src.suffix or '.png'}"
                shutil.copy2(src, dst_src)
            log.info("Tradução salva em: %s", dst_tr)
            return dst_tr
        target = tr if (tr is not None and tr.is_file()) else src
        if not target.is_file():
            raise FileNotFoundError(f"Arquivo de captura não encontrado: {target}")
        dst = self.save_dir / f"salvo_{ts}{target.suffix or '.png'}"
        shutil.copy2(target, dst)
        log.info("Captura salva em: %s", dst)
        return dst

    def cleanup(self) -> None:
        """Mantém apenas as capturas mais recentes (no temp, mantém só as 4 últimas para uso imediato)."""
        if getattr(self.config, "save_captures", False):
            keep = max(1, int(self.config.keep_captures))
            target_dir = self.save_dir
        else:
            keep = 4
            target_dir = self.temp_dir
        try:
            if not target_dir.is_dir():
                return
            stems = sorted(target_dir.glob("capture_*.png"), key=lambda p: p.stat().st_mtime, reverse=True)
            # Separa arquivos base (sem _pt) para apagar o par junto
            base_files = [p for p in stems if not p.stem.endswith("_pt")]
            for old in base_files[keep:]:
                for candidate in (old, old.with_name(f"{old.stem}_pt{old.suffix}")):
                    try:
                        if candidate.exists():
                            candidate.unlink()
                    except OSError:
                        pass
        except Exception as e:
            log.debug("Falha limpando prints: %s", e)

    def cleanup_temp(self) -> None:
        """Remove todos os arquivos temporários ao encerrar o app."""
        try:
            if self.temp_dir.is_dir():
                for f in self.temp_dir.glob("capture_*.png"):
                    try:
                        f.unlink()
                    except OSError:
                        pass
                # Remove pasta temp apenas se estiver vazia
                if not any(self.temp_dir.iterdir()):
                    self.temp_dir.rmdir()
        except Exception as e:
            log.debug("Falha limpando pasta temp: %s", e)
