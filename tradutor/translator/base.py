"""Interface de tradutores (CONTRATO)."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Optional


@dataclass
class TranslationResult:
    source_image: Path
    translated_image: Optional[Path] = None   # imagem com o texto já traduzido (mesmas proporções do print)
    text_original: Optional[str] = None
    text_translated: Optional[str] = None
    provider: str = ""
    elapsed: float = 0.0                      # segundos


class Translator(ABC):
    @abstractmethod
    def start(self) -> None:
        """Prepara recursos (navegador). Chamado uma vez, em thread de fundo."""

    @abstractmethod
    def translate_image(self, path: Path) -> TranslationResult:
        """Bloqueante. Pode ser chamado de qualquer thread."""

    @abstractmethod
    def close(self) -> None:
        """Libera recursos."""
