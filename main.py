"""Tradutor de jogos por voz — ponto de entrada (dono: CORE)."""
from __future__ import annotations

import argparse
import logging
import os
import sys
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

# Quando executado via pythonw.exe (sem console/CMD), sys.stdout/sys.stderr são None.
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")

# DPI awareness ANTES de qualquer import do Qt / captura, para bbox em px físicos.
from tradutor.capture import set_dpi_awareness

set_dpi_awareness()

from tradutor import __version__, events  # noqa: E402
from tradutor.config import load_config  # noqa: E402

log = logging.getLogger("tradutor")


def setup_logging(level: str, logs_dir: Path) -> None:
    logs_dir.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s", "%H:%M:%S")
    root = logging.getLogger()
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    for h in list(root.handlers):
        root.removeHandler(h)
    if sys.stdout is not None and not getattr(sys.stdout, "closed", False):
        ch = logging.StreamHandler(sys.stdout)
        ch.setFormatter(fmt)
        root.addHandler(ch)
    fh = RotatingFileHandler(logs_dir / "app.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(threadName)s %(name)s: %(message)s"))
    root.addHandler(fh)
    for noisy in ("urllib3", "asyncio", "PIL"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def attach_console_printer(bus: events.EventBus) -> None:
    def show(name):
        def cb(**payload):
            if name == events.TRANSLATION_DONE:
                r = payload["result"]
                print(f"[{name}] provider={r.provider} elapsed={r.elapsed:.1f}s bbox={payload.get('bbox')}\n"
                      f"    imagem traduzida: {r.translated_image}\n"
                      f"    original: {r.text_original!r}\n    traduzido: {r.text_translated!r}", flush=True)
            else:
                print(f"[{name}] " + " ".join(f"{k}={v}" for k, v in payload.items()), flush=True)
        return cb

    for ev in (events.STATUS, events.VOICE_HEARD, events.CAPTURE_DONE, events.TRANSLATION_DONE,
               events.ERROR, events.COMMAND):
        bus.subscribe(ev, show(ev))


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass
    p = argparse.ArgumentParser(description=f"Tradutor de jogos por voz v{__version__} (Google Tradutor Imagens)")
    p.add_argument("--version", action="version", version=f"Tradutor de Jogos v{__version__}")
    p.add_argument("--no-voice", action="store_true", help="desativa comando de voz (só atalhos)")
    p.add_argument("--no-hud", action="store_true", help="modo console: imprime eventos, Ctrl+C para sair")
    p.add_argument("--once", metavar="IMAGEM", help="traduz o arquivo de imagem, imprime o resultado e sai")
    p.add_argument("--debug", action="store_true", help="log detalhado")
    args = p.parse_args(argv)

    config = load_config()
    if args.debug:
        config.log_level = "DEBUG"
    setup_logging(config.log_level, config.path("logs_dir"))

    from tradutor.app import TradutorApp

    bus = events.EventBus()

    if args.once:
        img = Path(args.once)
        if not img.is_file():
            print(f"Arquivo não encontrado: {img}", file=sys.stderr)
            return 2
        attach_console_printer(bus)
        app = TradutorApp(bus, config, enable_voice=False, enable_hotkeys=False)
        try:
            r = app.translate_file(img)
            print(f"\nRESULTADO: translated_image={r.translated_image}\ntext_translated={r.text_translated!r}")
            return 0
        except Exception as e:
            log.exception("Falha: %s", e)
            return 1
        finally:
            app.stop()

    enable_voice = config.voice_enabled and not args.no_voice

    if args.no_hud:
        attach_console_printer(bus)
        app = TradutorApp(bus, config, enable_voice=enable_voice)
        app.start()
        print(f"Modo console. Atalho: {config.hotkey_translate}"
              + (" | diga \"traduzir\"" if enable_voice else "") + " | Ctrl+C para sair", flush=True)
        try:
            while not app.quit_event.wait(0.5):
                pass
        except KeyboardInterrupt:
            pass
        finally:
            app.stop()
        return 0

    from tradutor.hud import Hud

    hud = Hud(bus, config)
    app = TradutorApp(bus, config, enable_voice=enable_voice)
    app.start()
    try:
        code = hud.run()
    finally:
        app.stop()
    return int(code or 0)


if __name__ == "__main__":
    sys.exit(main())
