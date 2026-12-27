"""CLI de teste: ``python -m tradutor.translator <imagem> [--show]``."""
from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

from .google_images import GoogleImageTranslator


def _load_default_config():
    try:
        from tradutor.config import load_config

        return load_config()
    except Exception:
        return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m tradutor.translator",
        description="Traduz uma imagem usando o Google Tradutor (aba Imagens).",
    )
    parser.add_argument("image", type=Path, help="Caminho da imagem a traduzir")
    parser.add_argument(
        "--show",
        action="store_true",
        help="Abre a imagem traduzida no visualizador padrão após concluir",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--headless",
        action="store_true",
        help="Força modo headless (navegador invisível)",
    )
    mode.add_argument(
        "--headed",
        action="store_true",
        help="Força modo com janela visível (útil para depuração)",
    )
    parser.add_argument("--sl", default=None, help="Idioma de origem (ex.: auto, en, ja)")
    parser.add_argument("--tl", default=None, help="Idioma de destino (ex.: pt)")
    parser.add_argument("--timeout", type=float, default=None, help="Timeout em segundos")
    parser.add_argument("-v", "--verbose", action="store_true", help="Log detalhado (DEBUG)")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    cfg = _load_default_config()
    headless: bool | None = None
    offscreen = True
    if args.headless:
        headless = True
    elif args.headed:
        headless = False
        offscreen = False

    translator = GoogleImageTranslator(
        cfg,
        source_lang=args.sl,
        target_lang=args.tl,
        browser_headless=headless,
        translate_timeout=args.timeout,
        offscreen_when_headed=offscreen,
    )

    try:
        translator.start()
        result = translator.translate_image(args.image)
    finally:
        translator.close()

    print(f"Provedor:  {result.provider}")
    print(f"Origem:    {result.source_image}")
    print(f"Traduzida: {result.translated_image}")
    print(f"Tempo:     {result.elapsed:.2f}s")
    if result.text_original:
        print("\n--- Texto original ---")
        print(result.text_original)
    if result.text_translated:
        print("\n--- Texto traduzido ---")
        print(result.text_translated)

    if args.show and result.translated_image and result.translated_image.exists():
        if sys.platform == "win32":
            os.startfile(str(result.translated_image))  # type: ignore[attr-defined]
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
