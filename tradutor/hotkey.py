"""Atalhos de teclado globais (dono: CORE)."""
from __future__ import annotations

import ctypes
import logging

from tradutor import events
from tradutor.config import Config

log = logging.getLogger(__name__)


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


class HotkeyManager:
    def __init__(self, bus: events.EventBus, config: Config) -> None:
        self.bus = bus
        self.config = config
        self._handles: list = []

    def start(self) -> None:
        import keyboard

        mapping = {
            self.config.hotkey_translate: events.CMD_TRANSLATE,
            self.config.hotkey_toggle_hud: events.CMD_TOGGLE_HUD,
            self.config.hotkey_repeat: events.CMD_REPEAT,
            self.config.hotkey_quit: events.CMD_QUIT,
        }
        for combo, cmd in mapping.items():
            if not combo:
                continue
            try:
                h = keyboard.add_hotkey(combo, self._fire, args=(cmd,), suppress=False, trigger_on_release=False)
                self._handles.append(h)
                log.info("Atalho %s -> %s", combo, cmd)
            except Exception as e:
                log.error("Atalho inválido '%s': %s", combo, e)
                self.bus.publish(events.ERROR, message=f"Atalho inválido '{combo}': {e}")
        if not is_admin():
            log.info(
                "Obs.: se o jogo roda como administrador, o Windows bloqueia atalhos globais "
                "vindos de apps comuns; nesse caso execute o tradutor como administrador."
            )

    def _fire(self, cmd: str) -> None:
        log.debug("Atalho -> %s", cmd)
        self.bus.publish(events.COMMAND, name=cmd)

    def stop(self) -> None:
        try:
            import keyboard

            for h in self._handles:
                try:
                    keyboard.remove_hotkey(h)
                except Exception:
                    pass
        except Exception:
            pass
        self._handles.clear()
