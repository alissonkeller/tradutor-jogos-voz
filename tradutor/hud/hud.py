"""Hud: integra EventBus ↔ Qt (pílula de status, overlay de resultado e bandeja)."""
from __future__ import annotations

import logging
import os
import sys
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QAction, QGuiApplication
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from tradutor import events as ev

from . import winutil
from .widgets import (
    STATE_COLORS,
    FloatingBlocksOverlay,
    RealtimePickerDialog,
    ResultOverlay,
    StatusPill,
    TaskbarWindow,
    make_app_icon,
)

log = logging.getLogger(__name__)

MENU_QSS = """
QMenu { background: rgb(16,18,28); color: rgb(230,236,255); border: 1px solid rgba(0,229,255,90);
        border-radius: 8px; padding: 6px; font-family: 'Segoe UI'; font-size: 9.5pt; }
QMenu::item { padding: 6px 22px 6px 14px; border-radius: 5px; }
QMenu::item:selected { background: rgba(0,229,255,45); color: white; }
QMenu::item:disabled { color: rgb(110,118,140); }
QMenu::separator { height: 1px; background: rgba(255,255,255,30); margin: 5px 8px; }
"""


class _Bridge(QObject):
    """Recebe eventos de qualquer thread e reemite na thread do Qt (QueuedConnection)."""

    event = Signal(str, object)


class Hud(QObject):
    def __init__(self, bus: ev.EventBus, config: Any = None):
        winutil.set_app_user_model_id("IA.Tradutor.JogoVoz")
        self.qapp = QApplication.instance() or QApplication(sys.argv[:1])
        super().__init__()
        self.qapp.setQuitOnLastWindowClosed(False)
        self.qapp.setApplicationName("Tradutor de Jogos")
        self.bus = bus
        self.config = config
        self._visible = True
        self._quitting = False
        self._rt_active = False
        self._picker: RealtimePickerDialog | None = None

        cfg = lambda name, default: getattr(config, name, default) if config is not None else default  # noqa: E731
        self.exclude_capture = bool(cfg("hud_exclude_from_capture", True))
        self.icon = make_app_icon()
        self.qapp.setWindowIcon(self.icon)

        corner = str(cfg("hud_status_corner", "top-right"))
        hk_tr = str(cfg("hotkey_translate", "") or "")
        hk_tg = str(cfg("hotkey_toggle_hud", "") or "")
        self.pill = StatusPill(corner=corner)
        self.overlay = ResultOverlay(
            mode=str(cfg("hud_mode", "overlay")),
            opacity=float(cfg("hud_opacity", 0.95) or 0.95),
            auto_hide_seconds=float(cfg("hud_auto_hide_seconds", 0) or 0),
            pill_corner=corner,
        )
        self.floating_blocks = FloatingBlocksOverlay(opacity=float(cfg("hud_opacity", 0.95) or 0.95))
        self.taskbar_win = TaskbarWindow(self.icon, hotkey_translate=hk_tr, hotkey_toggle_hud=hk_tg)
        self.taskbar_win.translate_requested.connect(lambda: self.bus.publish(ev.COMMAND, name=ev.CMD_TRANSLATE))
        self.taskbar_win.toggle_realtime_requested.connect(self.toggle_realtime)
        self.taskbar_win.repeat_requested.connect(lambda: self.bus.publish(ev.COMMAND, name=ev.CMD_REPEAT))
        self.taskbar_win.save_requested.connect(lambda: self.bus.publish(ev.COMMAND, name=ev.CMD_SAVE_LAST))
        self.taskbar_win.toggle_hud_requested.connect(self.toggle_hud)
        self.taskbar_win.toggle_mode_requested.connect(self.overlay.toggle_mode)
        self.taskbar_win.open_captures_requested.connect(self._open_captures)
        self.taskbar_win.quit_requested.connect(self._quit_from_ui)
        self.overlay.mode_changed.connect(self._on_mode_changed)
        self.overlay.save_requested.connect(lambda: self.bus.publish(ev.COMMAND, name=ev.CMD_SAVE_LAST))
        for w in (self.pill, self.overlay, self.floating_blocks, self.taskbar_win):
            if winutil.exclude_from_capture(w, self.exclude_capture):
                log.debug("WDA_EXCLUDEFROMCAPTURE aplicado em %s", type(w).__name__)

        self._setup_tray(cfg)

        self._bridge = _Bridge()
        self._bridge.event.connect(self._dispatch, Qt.QueuedConnection)
        self._subscriptions: list[tuple[str, Any]] = []
        for name in (
            ev.STATUS,
            ev.VOICE_HEARD,
            ev.TRANSLATION_DONE,
            ev.ERROR,
            ev.COMMAND,
            ev.REALTIME_STATE,
            ev.REALTIME_BLOCKS,
            ev.SAVED_IMAGE,
        ):
            fwd = self._make_forwarder(name)
            bus.subscribe(name, fwd)
            self._subscriptions.append((name, fwd))

        self.pill.set_state(ev.STATE_IDLE)
        self.pill.show()
        self.taskbar_win.showMinimized()

    # ------------------------------------------------------------------ bus → Qt
    def _make_forwarder(self, name: str):
        def _fwd(**payload):
            self._bridge.event.emit(name, payload)

        return _fwd

    @Slot(str, object)
    def _dispatch(self, name: str, payload: dict) -> None:
        try:
            if name == ev.STATUS:
                self._on_status(payload.get("state", ev.STATE_IDLE), payload.get("message", "") or "")
            elif name == ev.VOICE_HEARD:
                text = payload.get("text", "") or ""
                if text:
                    self.pill.show_voice(text)
                    self.taskbar_win.set_voice(text)
            elif name == ev.TRANSLATION_DONE:
                self._on_translation(
                    payload.get("result"),
                    payload.get("bbox"),
                    bool(payload.get("realtime", False)),
                )
            elif name == ev.REALTIME_STATE:
                self._on_realtime_state(
                    bool(payload.get("active", False)),
                    str(payload.get("target_label", "") or ""),
                )
            elif name == ev.REALTIME_BLOCKS:
                self._on_realtime_blocks(
                    payload.get("blocks") or [],
                    payload.get("screen_bbox"),
                )
            elif name == ev.SAVED_IMAGE:
                saved = payload.get("path")
                if saved and self.tray is not None and QSystemTrayIcon.supportsMessages():
                    self.tray.showMessage("Tradutor — imagem salva", f"Salva em:\n{saved}", QSystemTrayIcon.Information, 4000)
            elif name == ev.ERROR:
                self._on_error(payload.get("message", "Erro desconhecido") or "Erro desconhecido")
            elif name == ev.COMMAND:
                self._on_command(payload.get("name", ""))
        except Exception:
            log.exception("HUD: erro ao tratar evento %s", name)

    def _on_status(self, state: str, message: str) -> None:
        self.pill.set_state(state, message)
        self.taskbar_win.set_state(state, self.pill.message)
        if state == ev.STATE_CAPTURING and self.overlay.isVisible():
            # evita que o resultado anterior apareça no novo print (caso a exclusão falhe)
            self.overlay.dismiss()
        if self.tray is not None:
            self.tray.setToolTip(f"Tradutor — {self.pill.message}")

    def _on_translation(self, result, bbox, realtime: bool = False) -> None:
        if result is None:
            return
        if bbox is None:
            scr = QGuiApplication.primaryScreen()
            rect = scr.availableGeometry().adjusted(80, 80, -80, -80)
        else:
            scr, rect = winutil.physical_to_logical(tuple(bbox))
        self.overlay.show_result(result, scr, rect, realtime=realtime)
        self._visible = True
        self.pill.show()

    def _on_realtime_state(self, active: bool, target_label: str) -> None:
        self._rt_active = active
        self.taskbar_win.set_realtime_state(active, target_label)
        if hasattr(self, "_act_realtime") and self._act_realtime is not None:
            if active:
                short = target_label if len(target_label) <= 20 else target_label[:19] + "…"
                self._act_realtime.setText(f"Parar tempo real ({short})")
            else:
                self._act_realtime.setText("Traduzir em tempo real…")
        if not active:
            self.overlay.set_realtime(False)
            self.floating_blocks.clear()

    def _on_realtime_blocks(self, blocks, screen_bbox) -> None:
        if not blocks or not screen_bbox:
            self.floating_blocks.clear()
            return
        scr, scr_rect = winutil.physical_to_logical(tuple(screen_bbox))
        logical_blocks = []
        for b in blocks:
            text = getattr(b, "text_translated", "") or ""
            bb = getattr(b, "bbox", None)
            if not text or not bb:
                continue
            _bs, br = winutil.physical_to_logical(tuple(bb))
            logical_blocks.append((text, br))
        self.floating_blocks.set_blocks(logical_blocks, scr, scr_rect)

    def toggle_realtime(self) -> None:
        if self._rt_active:
            self.bus.publish(ev.COMMAND, name=ev.CMD_STOP_REALTIME)
            return
        if self._picker is not None and self._picker.isVisible():
            self._picker.raise_()
            self._picker.activateWindow()
            return
        default_iv = float(getattr(self.config, "realtime_interval_seconds", 3.0) or 3.0)
        dlg = RealtimePickerDialog(self.icon, default_interval=default_iv)
        winutil.exclude_from_capture(dlg, self.exclude_capture)
        self._picker = dlg
        try:
            if dlg.exec() == RealtimePickerDialog.Accepted and dlg.selected_target is not None:
                self.bus.publish(
                    ev.COMMAND,
                    name=ev.CMD_START_REALTIME,
                    target=dlg.selected_target,
                    interval=dlg.selected_interval,
                )
        finally:
            self._picker = None

    def _on_error(self, message: str) -> None:
        self.pill.set_state(ev.STATE_ERROR, message)
        self.taskbar_win.set_state(ev.STATE_ERROR, message)
        if self.tray is not None and QSystemTrayIcon.supportsMessages():
            self.tray.showMessage("Tradutor — erro", message, QSystemTrayIcon.Warning, 5000)

    def _on_command(self, name: str) -> None:
        if name == ev.CMD_QUIT:
            self._quit_qt()
        elif name == ev.CMD_HIDE:
            self.overlay.dismiss()
            self.floating_blocks.clear()
        elif name == ev.CMD_SHOW:
            self._set_visible(True)
        elif name == ev.CMD_TOGGLE_HUD:
            self.toggle_hud()
        elif name == ev.CMD_TOGGLE_REALTIME:
            self.toggle_realtime()

    # ------------------------------------------------------------------ visibilidade
    def toggle_hud(self) -> None:
        if self.overlay.has_result():
            if self.overlay.isVisible():
                self.overlay.dismiss()
            else:
                self._set_visible(True)
        else:
            self._set_visible(not self.pill.isVisible())

    def _set_visible(self, visible: bool) -> None:
        self._visible = visible
        if visible:
            self.pill.show()
            self.overlay.reshow()
        else:
            self.pill.hide()
            self.overlay.dismiss()

    def _on_mode_changed(self, mode: str) -> None:
        if self.config is not None:
            try:
                setattr(self.config, "hud_mode", mode)
            except Exception:
                pass

    # ------------------------------------------------------------------ bandeja
    def _setup_tray(self, cfg) -> None:
        self.tray = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            log.warning("Bandeja do sistema indisponível")
            return
        hk_tr = cfg("hotkey_translate", "")
        hk_tg = cfg("hotkey_toggle_hud", "")
        self.tray = QSystemTrayIcon(self.icon, self)
        menu = QMenu()
        menu.setStyleSheet(MENU_QSS)
        menu.setAttribute(Qt.WA_TranslucentBackground)
        menu.setWindowFlags(menu.windowFlags() | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)

        def act(text: str, slot, shortcut: str = "") -> QAction:
            a = QAction(f"{text}\t{shortcut}" if shortcut else text, menu)
            a.triggered.connect(slot)
            menu.addAction(a)
            return a

        act("Abrir painel de controle", self.taskbar_win.restore_panel)
        act("Traduzir agora", lambda: self.bus.publish(ev.COMMAND, name=ev.CMD_TRANSLATE), str(hk_tr or ""))
        self._act_realtime = act("Traduzir em tempo real…", self.toggle_realtime)
        act("Repetir última", lambda: self.bus.publish(ev.COMMAND, name=ev.CMD_REPEAT))
        act("Salvar última tradução", lambda: self.bus.publish(ev.COMMAND, name=ev.CMD_SAVE_LAST))
        act("Mostrar/Esconder HUD", self.toggle_hud, str(hk_tg or ""))
        act("Alternar sobreposição/painel", self.overlay.toggle_mode)
        menu.addSeparator()
        act("Abrir pasta de capturas salvas", self._open_captures)
        menu.addSeparator()
        act("Sair", self._quit_from_ui)
        self._menu = menu
        menu.aboutToShow.connect(lambda: winutil.exclude_from_capture(menu, self.exclude_capture))
        self.tray.setContextMenu(menu)
        self.tray.setToolTip("Tradutor — pronto")
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()

    def _on_tray_activated(self, reason) -> None:
        if reason == QSystemTrayIcon.DoubleClick:
            self.bus.publish(ev.COMMAND, name=ev.CMD_TRANSLATE)
        elif reason == QSystemTrayIcon.Trigger:
            self.toggle_hud()

    def _captures_dir(self) -> Path:
        if self.config is not None and callable(getattr(self.config, "path", None)):
            for attr in ("captures_dir", "capture_dir", "captures_path"):
                if getattr(self.config, attr, None):
                    return Path(self.config.path(attr))
        for attr in ("captures_dir", "capture_dir", "captures_path"):
            val = getattr(self.config, attr, None) if self.config is not None else None
            if val:
                return Path(val)
        return Path.cwd() / "captures"

    def _open_captures(self) -> None:
        path = self._captures_dir()
        try:
            path.mkdir(parents=True, exist_ok=True)
            if sys.platform == "win32":
                os.startfile(str(path))  # type: ignore[attr-defined]
            else:
                from PySide6.QtCore import QUrl
                from PySide6.QtGui import QDesktopServices

                QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        except Exception as exc:
            self._on_error(f"Não foi possível abrir {path}: {exc}")

    # ------------------------------------------------------------------ encerramento
    def _quit_from_ui(self) -> None:
        self.bus.publish(ev.COMMAND, name=ev.CMD_QUIT)  # CORE encerra; nosso handler fecha o Qt
        self._quit_qt()

    def _unsubscribe(self) -> None:
        for name, cb in self._subscriptions:
            try:
                self.bus.unsubscribe(name, cb)
            except Exception:
                pass
        self._subscriptions.clear()

    def _quit_qt(self) -> None:
        if self._quitting:
            return
        self._quitting = True
        self._unsubscribe()
        if self.tray is not None:
            self.tray.hide()
        self.taskbar_win.force_close()
        self.floating_blocks.clear()
        self.overlay.hide()
        self.pill.hide()
        QTimer.singleShot(0, self.qapp.quit)

    def run(self) -> int:
        try:
            code = self.qapp.exec()
        finally:
            self._unsubscribe()
            if self.tray is not None:
                self.tray.hide()
        return int(code)


__all__ = ["Hud", "STATE_COLORS"]
