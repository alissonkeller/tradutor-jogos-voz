"""EventBus simples e thread-safe (CONTRATO compartilhado entre CORE, HUD e INTEG)."""
from __future__ import annotations

import logging
import threading
from collections import defaultdict
from typing import Any, Callable

log = logging.getLogger(__name__)

# Nomes de eventos
STATUS = "status"                      # state: str, message: str
VOICE_HEARD = "voice_heard"            # text: str
CAPTURE_DONE = "capture_done"          # path: Path, bbox: tuple[int, int, int, int]
TRANSLATION_DONE = "translation_done"  # result: TranslationResult, bbox, realtime: bool
ERROR = "error"                        # message: str
COMMAND = "command"                    # name: str
REALTIME_STATE = "realtime_state"      # active: bool, target_label: str, interval: float
REALTIME_BLOCKS = "realtime_blocks"    # blocks: list[TextBlock], screen_bbox, elapsed: float
SAVED_IMAGE = "saved_image"            # path: Path

# Estados válidos para STATUS
STATE_IDLE = "idle"
STATE_LISTENING = "listening"
STATE_CAPTURING = "capturing"
STATE_TRANSLATING = "translating"
STATE_DONE = "done"
STATE_ERROR = "error"

# Comandos válidos para COMMAND
CMD_TRANSLATE = "translate"
CMD_TOGGLE_HUD = "toggle_hud"
CMD_HIDE = "hide"
CMD_SHOW = "show"
CMD_REPEAT = "repeat"
CMD_QUIT = "quit"
CMD_START_REALTIME = "start_realtime"
CMD_STOP_REALTIME = "stop_realtime"
CMD_TOGGLE_REALTIME = "toggle_realtime"
CMD_SAVE_LAST = "save_last"


class EventBus:
    def __init__(self) -> None:
        self._subs: dict[str, list[Callable[..., Any]]] = defaultdict(list)
        self._lock = threading.Lock()

    def subscribe(self, event: str, callback: Callable[..., Any]) -> None:
        with self._lock:
            self._subs[event].append(callback)

    def unsubscribe(self, event: str, callback: Callable[..., Any]) -> None:
        with self._lock:
            if callback in self._subs[event]:
                self._subs[event].remove(callback)

    def publish(self, event: str, **payload: Any) -> None:
        with self._lock:
            callbacks = list(self._subs[event])
        for cb in callbacks:
            try:
                cb(**payload)
            except Exception:  # um assinante com erro não derruba os demais
                log.exception("Erro no assinante de %s", event)
