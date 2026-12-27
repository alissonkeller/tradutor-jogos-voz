"""Reconhecimento de voz offline (Vosk) restrito às palavras-chave (dono: CORE)."""
from __future__ import annotations

import json
import logging
import queue
import re
import threading
import time
import urllib.request
import zipfile
from pathlib import Path
from typing import Optional

from tradutor import events
from tradutor.config import Config

log = logging.getLogger(__name__)


def _is_valid_model_dir(d: Path) -> bool:
    """Reconhece tanto o layout novo (am/, conf/) quanto o antigo (final.mdl na raiz)."""
    return d.is_dir() and ((d / "am").exists() or (d / "conf").exists() or (d / "final.mdl").exists())


def ensure_model(config: Config) -> Path:
    """Garante que o modelo Vosk exista em models/; baixa e extrai se necessário."""
    models_dir = config.path("models_dir")
    model_dir = models_dir / config.vosk_model_name
    if _is_valid_model_dir(model_dir):
        return model_dir
    models_dir.mkdir(parents=True, exist_ok=True)
    zip_path = models_dir / (config.vosk_model_name + ".zip.part")
    log.info("Baixando modelo de voz %s de %s ...", config.vosk_model_name, config.vosk_model_url)
    with urllib.request.urlopen(config.vosk_model_url, timeout=60) as resp, open(zip_path, "wb") as f:
        total = int(resp.headers.get("Content-Length") or 0)
        done = 0
        last_pct = -10
        while True:
            chunk = resp.read(256 * 1024)
            if not chunk:
                break
            f.write(chunk)
            done += len(chunk)
            if total:
                pct = done * 100 // total
                if pct >= last_pct + 10:
                    last_pct = pct
                    log.info("  modelo de voz: %d%% (%.1f/%.1f MB)", pct, done / 1e6, total / 1e6)
    log.info("Extraindo modelo de voz...")
    try:
        with zipfile.ZipFile(zip_path) as z:
            z.extractall(models_dir)
    except zipfile.BadZipFile as e:
        zip_path.unlink(missing_ok=True)
        raise RuntimeError(f"Arquivo do modelo de voz corrompido ({e}); execute novamente para baixar.") from e
    zip_path.unlink(missing_ok=True)
    if not _is_valid_model_dir(model_dir):
        # zip com nome de pasta diferente: procura uma pasta válida de modelo
        for d in models_dir.iterdir():
            if _is_valid_model_dir(d):
                d.rename(model_dir)
                break
    if not _is_valid_model_dir(model_dir):
        raise RuntimeError(f"Modelo extraído não encontrado em {model_dir}")
    log.info("Modelo de voz pronto em %s", model_dir)
    return model_dir


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


class VoiceListener:
    """Escuta o microfone em thread própria e publica VOICE_HEARD / COMMAND."""

    SAMPLE_RATE = 16000

    def __init__(self, bus: events.EventBus, config: Config) -> None:
        self.bus = bus
        self.config = config
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._last_cmd_time: dict[str, float] = {}
        # frases mais longas primeiro, para "fechar tradutor" vencer "tradutor"
        self._keywords = sorted(
            ((nk, v) for k, v in config.voice_keywords.items() if (nk := _normalize(k))),
            key=lambda kv: -len(kv[0]),
        )
        self.ready = threading.Event()  # setado quando o microfone começa a ouvir

    # ------------------------------------------------------------------ API
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="voice", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3)

    # ------------------------------------------------------------ internals
    def build_recognizer(self):
        import vosk

        vosk.SetLogLevel(-1)
        model_dir = ensure_model(self.config)
        log.info("Carregando modelo de voz...")
        model = vosk.Model(str(model_dir))
        phrases = [k for k, _ in self._keywords]
        # Remove palavras fora do vocabulário do modelo (Vosk as descartaria com aviso)
        valid = []
        for p in phrases:
            if all(model.vosk_model_find_word(w) >= 0 for w in p.split()):
                valid.append(p)
            else:
                log.warning("Palavra-chave '%s' não existe no vocabulário do modelo; ignorada", p)
        if not valid:
            raise RuntimeError("Nenhuma palavra-chave válida para o modelo de voz")
        grammar = json.dumps(valid + ["[unk]"], ensure_ascii=False)
        rec = vosk.KaldiRecognizer(model, self.SAMPLE_RATE, grammar)
        rec.SetWords(False)
        log.info("Reconhecedor pronto. Palavras-chave: %s", ", ".join(valid))
        return rec

    def match_command(self, text: str) -> Optional[str]:
        text = f" {_normalize(text)} "
        for phrase, cmd in self._keywords:
            if f" {phrase} " in text:
                return cmd
        return None

    def _handle_text(self, text: str) -> None:
        text = _normalize(text)
        if not text or text == "[unk]":
            return
        cleaned = " ".join(w for w in text.split() if w != "[unk]")
        if not cleaned:
            return
        log.debug("Voz: %r", text)
        self.bus.publish(events.VOICE_HEARD, text=cleaned)
        cmd = self.match_command(cleaned)
        if not cmd:
            return
        now = time.monotonic()
        last = self._last_cmd_time.get(cmd)
        if last is not None and now - last < self.config.voice_debounce_seconds:
            log.debug("Comando de voz '%s' ignorado (debounce)", cmd)
            return
        self._last_cmd_time[cmd] = now
        log.info("Comando de voz: '%s' -> %s", cleaned, cmd)
        self.bus.publish(events.COMMAND, name=cmd)

    def _run(self) -> None:
        try:
            rec = self.build_recognizer()
        except Exception as e:
            log.exception("Falha ao preparar reconhecimento de voz")
            self.bus.publish(events.ERROR, message=f"Voz desativada: {e}. Use o atalho {self.config.hotkey_translate}.")
            return

        try:
            import sounddevice as sd
        except Exception as e:
            self.bus.publish(events.ERROR, message=f"Voz desativada (sounddevice): {e}")
            return

        audio_q: "queue.Queue[bytes]" = queue.Queue(maxsize=200)

        def callback(indata, frames, time_info, status):  # noqa: ARG001
            try:
                audio_q.put_nowait(bytes(indata))
            except queue.Full:
                pass

        while not self._stop.is_set():
            try:
                with sd.RawInputStream(
                    samplerate=self.SAMPLE_RATE,
                    blocksize=4000,
                    dtype="int16",
                    channels=1,
                    device=self.config.mic_device,
                    callback=callback,
                ):
                    log.info("Ouvindo o microfone (diga \"traduzir\")")
                    self.ready.set()
                    self.bus.publish(events.STATUS, state=events.STATE_LISTENING, message="Ouvindo comandos de voz")
                    while not self._stop.is_set():
                        try:
                            data = audio_q.get(timeout=0.3)
                        except queue.Empty:
                            continue
                        if rec.AcceptWaveform(data):
                            res = json.loads(rec.Result())
                            self._handle_text(res.get("text", ""))
                        # parciais não disparam comandos (evita duplicatas)
                return
            except Exception as e:
                log.error("Microfone indisponível: %s", e)
                self.bus.publish(
                    events.ERROR,
                    message=f"Microfone indisponível ({e}). Use o atalho {self.config.hotkey_translate}. Nova tentativa em 10 s.",
                )
                # tenta novamente mais tarde (ex.: headset conectado depois)
                if self._stop.wait(10):
                    return
