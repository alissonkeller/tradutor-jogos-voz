"""Pacote de tradutores de imagem (dono: INTEG)."""
from __future__ import annotations

from typing import Any

from .base import TranslationResult, Translator
from .google_images import CaptchaDetectedError, GoogleImageTranslator, TranslatorError


def create_translator(config: Any = None) -> Translator:
    """Fábrica padrão de tradutor a partir de ``Config`` (ou ``None`` para defaults)."""
    return GoogleImageTranslator(config)


__all__ = [
    "CaptchaDetectedError",
    "GoogleImageTranslator",
    "TranslationResult",
    "Translator",
    "TranslatorError",
    "create_translator",
]
