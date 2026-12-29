"""Hud: integra EventBus ↔ Qt (pílula de status, overlay de resultado e bandeja)."""
from __future__ import annotations

import logging
import os
import sys
import threading
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QAction, QGuiApplication
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox, QSystemTrayIcon

from tradutor import __version__, events as ev

from . import winutil
from .widgets import (
    STATE_COLORS,
    FloatingBlocksOverlay,
    RealtimePickerDialog,
    RegionSelectorOverlay,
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
        self._updating = False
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
        self.floating_blocks = FloatingBlocksOverlay(
            opacity=float(cfg("hud_opacity", 0.96) or 0.96),
            layout_mode=str(cfg("realtime_layout", "exact") or "exact"),
        )
        self._region_selector: RegionSelectorOverlay | None = None
        self.taskbar_win = TaskbarWindow(
            self.icon,
            hotkey_translate=hk_tr,
            hotkey_toggle_hud=hk_tg,
            version=__version__,
            source_lang=str(cfg("source_lang", "auto") or "auto"),
            provider=str(cfg("translation_provider", "google") or "google"),
        )
        self.taskbar_win.translate_requested.connect(lambda: self.bus.publish(ev.COMMAND, name=ev.CMD_TRANSLATE))
        self.taskbar_win.toggle_realtime_requested.connect(self.toggle_realtime)
        self.taskbar_win.repeat_requested.connect(lambda: self.bus.publish(ev.COMMAND, name=ev.CMD_REPEAT))
        self.taskbar_win.save_requested.connect(lambda: self.bus.publish(ev.COMMAND, name=ev.CMD_SAVE_LAST))
        self.taskbar_win.toggle_hud_requested.connect(self.toggle_hud)
        self.taskbar_win.toggle_mode_requested.connect(self.overlay.toggle_mode)
        self.taskbar_win.open_captures_requested.connect(self._open_captures)
        self.taskbar_win.check_update_requested.connect(self.check_for_updates)
        self.taskbar_win.source_lang_changed.connect(self._on_source_lang_changed)
        self.taskbar_win.provider_changed.connect(self._on_provider_changed)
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
            elif name == "_update_check_done":
                self._handle_update_check_result(payload.get("info"))
            elif name == "_update_install_done":
                self._handle_update_install_result(
                    bool(payload.get("ok")),
                    str(payload.get("message", "")),
                    bool(payload.get("auto_restarting", False)),
                )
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
            self.tray.setToolTip(f"Tradutor v{__version__} — {self.pill.message}")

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
        if self._region_selector is not None:
            self._region_selector.raise_()
            self._region_selector.activateWindow()
            return

        interval = float(getattr(self.config, "realtime_interval_seconds", 3.0) or 3.0)
        layout_mode = str(getattr(self.config, "realtime_layout", "exact") or "exact")
        self.floating_blocks.set_layout_mode(layout_mode)

        # Cobre todos os monitores (desktop virtual) para o usuário arrastar direto a caixa
        screens = QGuiApplication.screens()
        primary = QGuiApplication.primaryScreen()
        from PySide6.QtCore import QRect

        virt_rect = QRect()
        for s in screens:
            virt_rect = virt_rect.united(s.geometry()) if not virt_rect.isEmpty() else QRect(s.geometry())
        prim_g = primary.geometry() if primary is not None else virt_rect
        hint_local = QRect(prim_g.x() - virt_rect.x(), prim_g.y() - virt_rect.y(), prim_g.width(), prim_g.height())

        # Minimiza o painel temporariamente para não cobrir a área a selecionar
        if self.taskbar_win.isVisible() and not self.taskbar_win.isMinimized():
            self.taskbar_win.showMinimized()

        selector = RegionSelectorOverlay(virt_rect, hint_rect=hint_local)
        winutil.exclude_from_capture(selector, self.exclude_capture)
        self._region_selector = selector

        def _on_selected(sel_local):
            self._region_selector = None
            if sel_local is None:
                self._on_status(ev.STATE_IDLE, "Seleção de área cancelada")
                return
            # Converte do retângulo lógico global para px físicos no monitor selecionado
            gx = virt_rect.x() + sel_local.x()
            gy = virt_rect.y() + sel_local.y()
            center = QRect(gx, gy, sel_local.width(), sel_local.height()).center()
            scr = QGuiApplication.screenAt(center) or primary
            dpr = float(scr.devicePixelRatio() or 1.0)
            sg = scr.geometry()
            # Busca origem física real do monitor via EnumDisplayMonitors quando disponível
            native = winutil._monitor_rects().get(scr.name())
            ox_phys = native[0] if native else sg.x()
            oy_phys = native[1] if native else sg.y()
            px = ox_phys + round((gx - sg.x()) * dpr)
            py = oy_phys + round((gy - sg.y()) * dpr)
            pw = max(30, round(sel_local.width() * dpr))
            ph = max(20, round(sel_local.height() * dpr))
            chosen_target = {
                "kind": "region",
                "bbox": (px, py, pw, ph),
                "title": f"Área {pw}\u00d7{ph}",
                "label": f"Área {pw}\u00d7{ph}",
            }
            self.bus.publish(ev.COMMAND, name=ev.CMD_START_REALTIME, target=chosen_target, interval=interval)

        selector.region_selected.connect(_on_selected)
        selector.show()
        selector.raise_()
        selector.activateWindow()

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

    def _on_source_lang_changed(self, lang: str) -> None:
        if self.config is not None:
            try:
                setattr(self.config, "source_lang", lang)
                from tradutor.config import save_config
                save_config(self.config)
            except Exception:
                pass
        labels = {"auto": "Automático", "en": "Inglês", "ja": "Japonês", "es": "Espanhol", "ko": "Coreano", "zh-CN": "Chinês"}
        self._on_status(ev.STATE_IDLE, f"Idioma definido: {labels.get(lang, lang)}")

    def _on_provider_changed(self, provider: str) -> None:
        if self.config is not None:
            try:
                setattr(self.config, "translation_provider", provider)
                from tradutor.config import save_config
                save_config(self.config)
            except Exception:
                pass
        labels = {"google": "Google Tradutor (GTX)", "google_chrome": "Google Tradutor (Rápido)", "mymemory": "MyMemory"}
        self._on_status(ev.STATE_IDLE, f"Tradutor: {labels.get(provider, provider)}")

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
        self._act_realtime = act("Traduzir em tempo real (selecionar área)…", self.toggle_realtime)
        act("Repetir última", lambda: self.bus.publish(ev.COMMAND, name=ev.CMD_REPEAT))
        act("Salvar última tradução", lambda: self.bus.publish(ev.COMMAND, name=ev.CMD_SAVE_LAST))
        act("Mostrar/Esconder HUD", self.toggle_hud, str(hk_tg or ""))
        act("Alternar sobreposição/painel", self.overlay.toggle_mode)
        menu.addSeparator()
        act("Abrir pasta de capturas salvas", self._open_captures)
        act(f"Buscar atualizações (v{__version__})", self.check_for_updates)
        menu.addSeparator()
        act("Sair", self._quit_from_ui)
        self._menu = menu
        menu.aboutToShow.connect(lambda: winutil.exclude_from_capture(menu, self.exclude_capture))
        self.tray.setContextMenu(menu)
        self.tray.setToolTip(f"Tradutor v{__version__} — pronto")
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

    # ------------------------------------------------------------------ atualizações GitHub
    def check_for_updates(self) -> None:
        if self._updating:
            return
        self._updating = True
        self.taskbar_win.set_update_state("checking", "Buscando atualizações no GitHub…")
        self._on_status(ev.STATE_TRANSLATING, "Buscando atualizações…")

        def _worker():
            from tradutor.updater import GITHUB_REPO, check_for_update

            repo = str(getattr(self.config, "github_repo", GITHUB_REPO) or GITHUB_REPO)
            info = check_for_update(current_version=__version__, repo=repo)
            self._bridge.event.emit("_update_check_done", {"info": info})

        threading.Thread(target=_worker, name="update-check", daemon=True).start()

    def _handle_update_check_result(self, info) -> None:
        self._updating = False
        if info is None or info.error:
            msg = info.error if info else "Não foi possível verificar atualizações."
            self.taskbar_win.set_update_state("idle", "Buscar atualizações no GitHub")
            self._on_error(msg)
            return

        if not info.has_update:
            msg = f"Você já está na versão mais recente (v{info.current_version})"
            self.taskbar_win.set_update_state("idle", msg)
            self._on_status(ev.STATE_DONE, msg)
            if self.tray is not None and QSystemTrayIcon.supportsMessages():
                self.tray.showMessage("Tradutor — atualizado", msg, QSystemTrayIcon.Information, 3500)
            return

        self.taskbar_win.set_update_state("available", f"Nova versão disponível: v{info.remote_version}")
        self.taskbar_win.restore_panel()
        self._on_status(ev.STATE_IDLE, f"Nova versão disponível: v{info.remote_version}")
        extra = f"\n\nNotas:\n{info.notes[:400]}" if info.notes else ""
        reply = QMessageBox.question(
            self.taskbar_win,
            "Atualização disponível",
            f"Há uma nova versão no GitHub!\n\n"
            f"Instalada: v{info.current_version}\n"
            f"Disponível: v{info.remote_version}{extra}\n\n"
            f"Deseja baixar e instalar agora?\n(Suas configurações em config.json serão preservadas.)",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.Yes,
        )
        if reply != QMessageBox.Yes:
            return

        self._updating = True
        self.taskbar_win.set_update_state("checking", f"Baixando v{info.remote_version}…")
        self._on_status(ev.STATE_TRANSLATING, f"Baixando v{info.remote_version}…")

        def _installer():
            from tradutor.config import PROJECT_ROOT
            from tradutor.updater import GITHUB_REPO, download_and_install_update

            repo = str(getattr(self.config, "github_repo", GITHUB_REPO) or GITHUB_REPO)
            ok, msg, auto_restarting = download_and_install_update(
                info,
                PROJECT_ROOT,
                repo=repo,
                progress_cb=lambda m: self._bridge.event.emit(ev.STATUS, {"state": ev.STATE_TRANSLATING, "message": m}),
            )
            self._bridge.event.emit("_update_install_done", {"ok": ok, "message": msg, "auto_restarting": auto_restarting})

        threading.Thread(target=_installer, name="update-install", daemon=True).start()

    def _handle_update_install_result(self, ok: bool, message: str, auto_restarting: bool = False) -> None:
        self._updating = False
        if not ok:
            self.taskbar_win.set_update_state("idle", "Buscar atualizações no GitHub")
            self._on_error(message)
            QMessageBox.warning(self.taskbar_win, "Atualização", message)
            return

        self.taskbar_win.set_update_state("idle", message)
        self._on_status(ev.STATE_DONE, message)
        if auto_restarting:
            # Modo standalone: fecha imediatamente para o script trocar os arquivos e reabrir!
            self._quit_from_ui()
            return
        reply = QMessageBox.question(
            self.taskbar_win,
            "Atualização concluída",
            f"{message}\n\nDeseja reiniciar o Tradutor agora para aplicar as mudanças?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.Yes,
        )
        if reply == QMessageBox.Yes:
            from tradutor.config import PROJECT_ROOT
            from tradutor.updater import restart_app

            restart_app(PROJECT_ROOT)
            self._quit_from_ui()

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
        if self._region_selector is not None:
            self._region_selector.hide()
            self._region_selector = None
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
