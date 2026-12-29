"""Orquestrador do app (dono: CORE)."""
from __future__ import annotations

import logging
import queue
import threading
import time
from pathlib import Path
from typing import Optional

from tradutor import events
from tradutor.capture import ScreenCapturer, WindowUnavailableError, frame_difference
from tradutor.config import Config
from tradutor.translator.base import TranslationResult, Translator

log = logging.getLogger(__name__)


class DummyTranslator(Translator):
    """Fallback usado quando tradutor.translator.create_translator não está disponível."""

    def start(self) -> None:
        pass

    def translate_image(self, path: Path) -> TranslationResult:
        t0 = time.monotonic()
        return TranslationResult(
            source_image=Path(path),
            translated_image=Path(path),
            text_translated="(tradutor indisponível)",
            provider="dummy",
            elapsed=time.monotonic() - t0,
        )

    def close(self) -> None:
        pass


def make_translator(config: Config) -> Translator:
    try:
        from tradutor.translator import create_translator  # type: ignore[attr-defined]
    except Exception as e:
        log.warning("Tradutor real indisponível (%s); usando DummyTranslator", e)
        return DummyTranslator()
    return create_translator(config)


class TradutorApp:
    def __init__(self, bus: events.EventBus, config: Config, *, enable_voice: Optional[bool] = None,
                 enable_hotkeys: bool = True) -> None:
        self.bus = bus
        self.config = config
        self.enable_voice = config.voice_enabled if enable_voice is None else enable_voice
        self.enable_hotkeys = enable_hotkeys
        self.capturer = ScreenCapturer(config)
        self.translator: Optional[Translator] = None
        self.voice = None
        self.hotkeys = None
        self.quit_event = threading.Event()
        self._jobs: "queue.Queue[Optional[str]]" = queue.Queue()
        self._busy = threading.Event()
        self._worker: Optional[threading.Thread] = None
        self._translator_started = threading.Event()  # start() terminou (com sucesso ou não)
        self._translator_lock = threading.Lock()
        self._translator_closed = False
        self._last: Optional[tuple[TranslationResult, tuple]] = None
        self._rt_stop = threading.Event()
        self._rt_thread: Optional[threading.Thread] = None
        self._rt_lock = threading.Lock()
        self._rt_target: Optional[dict] = None
        self._rt_interval: float = float(getattr(config, "realtime_interval_seconds", 3.0) or 3.0)
        self._stopped = False

    # ------------------------------------------------------------------ ciclo de vida
    def start(self) -> None:
        self.bus.subscribe(events.COMMAND, self._on_command)
        self._worker = threading.Thread(target=self._worker_loop, name="translate-worker", daemon=True)
        self._worker.start()
        threading.Thread(target=self._start_translator, name="translator-start", daemon=True).start()

        if self.enable_hotkeys:
            try:
                from tradutor.hotkey import HotkeyManager

                self.hotkeys = HotkeyManager(self.bus, self.config)
                self.hotkeys.start()
            except Exception as e:
                log.exception("Falha nos atalhos")
                self.bus.publish(events.ERROR, message=f"Atalhos indisponíveis: {e}")
        if self.enable_voice:
            from tradutor.voice import VoiceListener

            self.voice = VoiceListener(self.bus, self.config)
            self.voice.start()

    def stop(self) -> None:
        if self._stopped:
            return
        self._stopped = True
        self.stop_realtime(silent=True)
        self.bus.unsubscribe(events.COMMAND, self._on_command)
        if self.hotkeys:
            self.hotkeys.stop()
        if self.voice:
            self.voice.stop()
        self._jobs.put(None)
        if self._worker:
            self._worker.join(timeout=5)
        self._close_translator()
        if not getattr(self.config, "save_captures", False):
            self.capturer.cleanup_temp()
        log.info("App encerrado")

    def _close_translator(self) -> None:
        with self._translator_lock:
            if self._translator_closed or self.translator is None:
                return
            self._translator_closed = True
            tr = self.translator
        try:
            tr.close()
        except Exception:
            log.exception("Erro ao fechar tradutor")

    def _start_translator(self) -> None:
        self.bus.publish(events.STATUS, state=events.STATE_IDLE, message="Preparando navegador do tradutor...")
        try:
            tr = make_translator(self.config)
            with self._translator_lock:
                self.translator = tr
            if self._stopped:
                self._close_translator()
                return
            tr.start()
            if self._stopped:
                self._close_translator()
                return
            log.info("Tradutor pronto (%s)", type(tr).__name__)
            self.bus.publish(
                events.STATUS, state=events.STATE_IDLE,
                message=f"Pronto. Diga \"traduzir\" ou use {self.config.hotkey_translate}",
            )
        except Exception as e:
            log.exception("Falha ao iniciar o tradutor")
            self.bus.publish(events.ERROR, message=f"Falha ao preparar o tradutor: {e}")
            self.bus.publish(events.STATUS, state=events.STATE_ERROR, message=f"Tradutor com falha: {e}")
        finally:
            self._translator_started.set()

    # ------------------------------------------------------------------ comandos
    def _on_command(self, name: str, **payload: object) -> None:
        if name == events.CMD_TRANSLATE:
            self.request_translate()
        elif name == events.CMD_REPEAT:
            self.repeat()
        elif name == events.CMD_START_REALTIME:
            target = payload.get("target")
            interval = payload.get("interval")
            if isinstance(target, dict):
                self.start_realtime(target, float(interval) if interval is not None else None)
        elif name == events.CMD_STOP_REALTIME:
            self.stop_realtime()
        elif name == events.CMD_SAVE_LAST:
            self.save_last()
        elif name == events.CMD_QUIT:
            log.info("Comando quit recebido")
            self.stop_realtime(silent=True)
            self.quit_event.set()

    def save_last(self) -> Optional[Path]:
        if not self._last:
            self.bus.publish(events.STATUS, state=events.STATE_IDLE, message="Nenhuma imagem para salvar")
            return None
        result, _bbox = self._last
        try:
            saved = self.capturer.save_capture_to_disk(result.source_image, result.translated_image)
            self.bus.publish(events.SAVED_IMAGE, path=saved)
            self.bus.publish(events.STATUS, state=events.STATE_DONE, message=f"Salvo: {saved.name}")
            return saved
        except Exception as e:
            log.exception("Erro ao salvar captura")
            self.bus.publish(events.ERROR, message=f"Erro ao salvar imagem: {e}")
            return None

    # ------------------------------------------------------------------ tempo real
    @property
    def realtime_active(self) -> bool:
        with self._rt_lock:
            return self._rt_thread is not None and self._rt_thread.is_alive()

    def start_realtime(self, target: dict, interval: Optional[float] = None) -> None:
        self.stop_realtime(silent=True)
        iv = max(1.0, float(interval if interval is not None else getattr(self.config, "realtime_interval_seconds", 3.0) or 3.0))
        with self._rt_lock:
            self._rt_target = dict(target)
            self._rt_interval = iv
            self._rt_stop.clear()
            t = threading.Thread(target=self._realtime_loop, args=(dict(target), iv), name="realtime-worker", daemon=True)
            self._rt_thread = t
            t.start()
        label = str(target.get("title") or target.get("label") or "tela")
        log.info("Tempo real iniciado: %s (intervalo %.1fs)", label, iv)
        self.bus.publish(events.REALTIME_STATE, active=True, target_label=label, interval=iv)
        self.bus.publish(events.STATUS, state=events.STATE_CAPTURING, message=f"Tempo real: {label}")

    def stop_realtime(self, *, silent: bool = False) -> None:
        with self._rt_lock:
            t = self._rt_thread
            was_active = t is not None and t.is_alive()
            self._rt_stop.set()
            self._rt_thread = None
            self._rt_target = None
        if t is not None and threading.current_thread() is not t:
            t.join(timeout=3)
        if was_active or not silent:
            self.bus.publish(events.REALTIME_STATE, active=False, target_label="", interval=self._rt_interval)
        if was_active and not silent:
            log.info("Tempo real parado")
            self.bus.publish(events.STATUS, state=events.STATE_IDLE, message="Tempo real parado")

    def _realtime_loop(self, target: dict, interval: float) -> None:
        from tradutor.realtime_ocr import TextBatchTranslator, WinRTOcrEngine, group_ocr_lines

        label = str(target.get("title") or target.get("label") or "tela")
        threshold = float(getattr(self.config, "realtime_diff_threshold", 3.0) or 3.0)
        last_frame = None
        first = True
        warned_black = False

        try:
            ocr = WinRTOcrEngine()
        except Exception as e:
            log.exception("Falha ao iniciar OCR local (WinRT)")
            self.bus.publish(events.ERROR, message=f"OCR em tempo real indisponível: {e}")
            self.stop_realtime()
            return

        txt_tr = TextBatchTranslator(
            source_lang=getattr(self.config, "source_lang", "auto"),
            target_lang=getattr(self.config, "target_lang", "pt"),
            provider=getattr(self.config, "translation_provider", "google"),
        )
        last_bbox = (0, 0, 0, 0)
        last_blocks = []

        try:
            while not self._rt_stop.is_set() and not self._stopped:
                t_start = time.monotonic()
                try:
                    # Captura SOMENTE em RAM (zero arquivos PNG criados ou acumulados)
                    img, bbox, black = self.capturer.grab_frame(target)
                    if black:
                        if not warned_black:
                            warned_black = True
                            self.bus.publish(
                                events.ERROR,
                                message="Captura preta no modo tempo real. Se for um jogo em tela cheia exclusiva, use 'janela sem bordas'.",
                            )
                        self._rt_stop.wait(interval)
                        continue
                    warned_black = False

                    cur_sl = getattr(self.config, "source_lang", "auto")
                    cur_tl = getattr(self.config, "target_lang", "pt")
                    cur_prov = getattr(self.config, "translation_provider", "google")
                    txt_tr.set_languages(cur_sl, cur_tl)
                    txt_tr.set_provider(cur_prov)
                    moved = (bbox != last_bbox)
                    if (
                        not first
                        and last_frame is not None
                        and not moved
                        and getattr(self, "_last_rt_sl", None) == cur_sl
                        and getattr(self, "_last_rt_prov", None) == cur_prov
                    ):
                        diff = frame_difference(last_frame, img)
                        if diff < threshold:
                            self.bus.publish(
                                events.STATUS,
                                state=events.STATE_IDLE,
                                message=f"Tempo real: {label} (sem mudanças)",
                            )
                            self._rt_stop.wait(max(0.4, interval - (time.monotonic() - t_start)))
                            continue

                    self.bus.publish(
                        events.STATUS,
                        state=events.STATE_TRANSLATING,
                        message=f"Tempo real: lendo {label}…",
                    )
                    lines = ocr.recognize(img, cur_sl)
                    groups = group_ocr_lines(lines)
                    blocks = txt_tr.translate_lines(groups, origin=(bbox[0], bbox[1]))
                    elapsed = time.monotonic() - t_start
                    last_frame = img
                    last_bbox = bbox
                    last_blocks = blocks
                    self._last_rt_sl = cur_sl
                    self._last_rt_prov = cur_prov
                    first = False

                    if not self._rt_stop.is_set():
                        self.bus.publish(
                            events.REALTIME_BLOCKS,
                            blocks=blocks,
                            screen_bbox=bbox,
                            elapsed=elapsed,
                        )
                        n = len(blocks)
                        self.bus.publish(
                            events.STATUS,
                            state=events.STATE_DONE,
                            message=f"Tempo real: {n} caixa{'s' if n != 1 else ''} ({elapsed:.1f}s)",
                        )
                except WindowUnavailableError as e:
                    # Limpa caixas flutuantes enquanto a janela estiver minimizada ou fechada
                    if last_blocks:
                        last_blocks = []
                        self.bus.publish(events.REALTIME_BLOCKS, blocks=[], screen_bbox=(0, 0, 0, 0), elapsed=0.0)
                    if e.closed:
                        log.info("Janela do tempo real foi fechada: %s", label)
                        self.bus.publish(events.ERROR, message=f"Janela '{label}' foi fechada. Tempo real encerrado.")
                        with self._rt_lock:
                            self._rt_thread = None
                            self._rt_target = None
                        self.bus.publish(events.REALTIME_STATE, active=False, target_label="", interval=interval)
                        self.bus.publish(events.STATUS, state=events.STATE_IDLE, message="Tempo real encerrado")
                        return
                    self.bus.publish(events.STATUS, state=events.STATE_IDLE, message=f"Tempo real: aguardando janela '{label}'…")
                    self._rt_stop.wait(1.0)
                    continue
                except Exception as e:
                    if self._rt_stop.is_set():
                        break
                    log.exception("Erro no modo tempo real")
                    self.bus.publish(events.ERROR, message=f"Tempo real: {e}")
                    self.bus.publish(events.STATUS, state=events.STATE_ERROR, message=f"Tempo real: {e}")
                    self._rt_stop.wait(max(2.0, interval))
                    continue

                elapsed = time.monotonic() - t_start
                self._rt_stop.wait(max(0.25, interval - elapsed))
        finally:
            txt_tr.close()
            self.bus.publish(events.REALTIME_BLOCKS, blocks=[], screen_bbox=(0, 0, 0, 0), elapsed=0.0)

    def request_translate(self) -> bool:
        if self._busy.is_set() or not self._jobs.empty():
            log.info("Já traduzindo; pedido ignorado")
            self.bus.publish(events.STATUS, state=events.STATE_TRANSLATING, message="Já estou traduzindo, aguarde...")
            return False
        self._busy.set()
        self._jobs.put("translate")
        return True

    def repeat(self) -> None:
        if not self._last:
            self.bus.publish(events.STATUS, state=events.STATE_IDLE, message="Nenhuma tradução anterior")
            return
        result, bbox = self._last
        self.bus.publish(events.TRANSLATION_DONE, result=result, bbox=bbox)
        self.bus.publish(events.STATUS, state=events.STATE_DONE, message="Última tradução reexibida")

    # ------------------------------------------------------------------ worker
    def _worker_loop(self) -> None:
        while True:
            job = self._jobs.get()
            if job is None:
                return
            try:
                self._do_translate()
            except Exception as e:
                log.exception("Erro na tradução")
                self.bus.publish(events.ERROR, message=f"Erro na tradução: {e}")
                self.bus.publish(events.STATUS, state=events.STATE_ERROR, message=str(e))
            finally:
                self._busy.clear()

    def _do_translate(self, image: Optional[Path] = None) -> TranslationResult:
        if image is None:
            self.bus.publish(events.STATUS, state=events.STATE_CAPTURING, message="Capturando tela...")
            path, bbox, black = self.capturer.capture()
            if black:
                self.bus.publish(
                    events.ERROR,
                    message="O print saiu preto. O jogo pode estar em tela cheia exclusiva: "
                            "use o modo 'janela sem bordas' (borderless).",
                )
        else:
            path = Path(image).resolve()
            from PIL import Image

            with Image.open(path) as im:
                bbox = (0, 0, im.width, im.height)
        self.bus.publish(events.CAPTURE_DONE, path=path, bbox=bbox)

        self.bus.publish(events.STATUS, state=events.STATE_TRANSLATING, message="Traduzindo...")
        if not self._translator_started.wait(timeout=max(60.0, float(self.config.translate_timeout) * 2)):
            raise RuntimeError("Tradutor ainda não ficou pronto")
        if self.translator is None:
            raise RuntimeError("Tradutor indisponível")
        result = self.translator.translate_image(path)
        self._last = (result, bbox)
        self.bus.publish(events.TRANSLATION_DONE, result=result, bbox=bbox, realtime=False)
        self.bus.publish(
            events.STATUS, state=events.STATE_DONE,
            message=f"Tradução pronta ({result.elapsed:.1f}s)",
        )
        return result

    def translate_file(self, image: Path) -> TranslationResult:
        """Usado por --once: prepara o tradutor e traduz um arquivo de forma síncrona,
        sem voz/atalhos (não é preciso chamar start())."""
        if not self._translator_started.is_set():
            self._start_translator()
        return self._do_translate(image)
