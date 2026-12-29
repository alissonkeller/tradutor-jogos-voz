"""Configuração do app (dono: CORE).

Lida de/para ``config.json`` na raiz do projeto. Se o arquivo não existir é criado
com os defaults; chaves desconhecidas são ignoradas; chaves ausentes recebem default.

Campos (outros agentes podem ler):

Atalhos (sintaxe da lib ``keyboard``):
  hotkey_translate      "ctrl+shift+t"  tira print e traduz
  hotkey_toggle_hud     "ctrl+shift+h"  mostra/esconde HUD
  hotkey_repeat         "ctrl+shift+r"  reexibe a última tradução ("" desativa)
  hotkey_quit           ""              encerra o app ("" desativa)

Voz (Vosk offline):
  voice_enabled         True
  voice_keywords        {frase: comando}; comandos = nomes CMD_* de events.py
  voice_debounce_seconds 1.5            ignora comandos repetidos nesse intervalo
  vosk_model_name       "vosk-model-small-pt-0.3"
  vosk_model_url        URL do zip do modelo (baixado para models/ na 1ª execução)
  models_dir            "models"
  mic_device            None (padrão do sistema) | índice/nome do dispositivo sounddevice

Captura:
  capture_mode          "monitor" | "foreground_window"
  monitor_index         1  (índice do mss: 1 = monitor principal, 0 = todos juntos)
  captures_dir          "captures"
  keep_captures         20  (quantos PNGs manter)

Tradução (usados pelo INTEG):
  source_lang           "auto"
  target_lang           "pt"
  browser_channel       "msedge"
  browser_headless      True
  browser_profile_dir   "browser_profile"
  translate_timeout     45  (segundos)

HUD:
  hud_auto_hide_seconds 0     (0 = não esconde sozinho)
  hud_opacity           0.95

Geral:
  log_level             "INFO"
  logs_dir              "logs"

Caminhos relativos são relativos à raiz do projeto; use ``config.path(campo)``
para obter um ``Path`` absoluto.
"""
from __future__ import annotations

import json
import logging
import sys
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any, Optional, Union

log = logging.getLogger(__name__)

if getattr(sys, "frozen", False):
    PROJECT_ROOT = Path(sys.executable).resolve().parent
else:
    PROJECT_ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = PROJECT_ROOT / "config.json"


def _default_keywords() -> dict[str, str]:
    # Evitamos palavras curtas/comuns como "sair" ou "ok" que geram falsos positivos
    # durante o jogo. Para encerrar exige-se a frase "fechar tradutor".
    return {
        "traduzir": "translate",
        "traduz": "translate",
        "tradução": "translate",
        "traduza": "translate",
        "esconder": "hide",
        "esconde": "hide",
        "mostrar": "show",
        "mostra": "show",
        "repetir": "repeat",
        "tempo real": "toggle_realtime",
        "parar tempo real": "stop_realtime",
        "parar tradução": "stop_realtime",
        "salvar": "save_last",
        "fechar tradutor": "quit",
    }


@dataclass
class Config:
    # Atalhos
    hotkey_translate: str = "ctrl+shift+t"
    hotkey_toggle_hud: str = "ctrl+shift+h"
    hotkey_repeat: str = "ctrl+shift+r"
    hotkey_quit: str = ""

    # Voz
    voice_enabled: bool = True
    voice_keywords: dict[str, str] = field(default_factory=_default_keywords)
    voice_debounce_seconds: float = 1.5
    vosk_model_name: str = "vosk-model-small-pt-0.3"
    vosk_model_url: str = "https://alphacephei.com/vosk/models/vosk-model-small-pt-0.3.zip"
    models_dir: str = "models"
    mic_device: Optional[Union[int, str]] = None

    # Captura
    capture_mode: str = "monitor"  # "monitor" | "foreground_window"
    monitor_index: int = 1
    captures_dir: str = "captures"
    save_captures: bool = False  # False = arquivos temporários apagados ao sair
    keep_captures: int = 20

    # Tempo real
    realtime_interval_seconds: float = 3.0
    realtime_diff_threshold: float = 3.0  # diferença média mínima (0..255) para retraduzir
    realtime_layout: str = "exact"        # "exact" (coordenada exata + fonte reduzida) | "cascade" | "unified"
    realtime_select_region: bool = True   # abre seleção direta da área ao iniciar tempo real

    # Tradução
    translation_provider: str = "google"  # "google" | "google_chrome" | "mymemory"
    source_lang: str = "auto"
    target_lang: str = "pt"
    browser_channel: str = "msedge"
    browser_headless: bool = True
    browser_profile_dir: str = "browser_profile"
    translate_timeout: float = 45

    # HUD
    hud_auto_hide_seconds: float = 0
    hud_opacity: float = 0.95
    hud_mode: str = "overlay"  # "overlay" | "panel"
    hud_status_corner: str = "top-right"
    hud_exclude_from_capture: bool = True

    # Geral
    log_level: str = "INFO"
    logs_dir: str = "logs"

    def path(self, name: str) -> Path:
        """Retorna o campo ``name`` como Path absoluto (relativo à raiz do projeto)."""
        p = Path(getattr(self, name))
        return p if p.is_absolute() else PROJECT_ROOT / p


def load_config(path: Path = CONFIG_PATH) -> Config:
    defaults = Config()
    data: dict[str, Any] = {}
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("config.json deve conter um objeto JSON")
        except Exception as e:
            log.error("config.json inválido (%s); usando defaults", e)
            return defaults
    known = {f.name for f in fields(Config)}
    unknown = set(data) - known
    if unknown:
        log.warning("Chaves desconhecidas em config.json ignoradas: %s", ", ".join(sorted(unknown)))
    cfg = Config(**{k: v for k, v in data.items() if k in known})
    # Grava de volta para criar o arquivo / incluir chaves novas.
    if not path.exists() or (known - set(data)):
        try:
            save_config(cfg, path)
        except Exception as e:
            log.warning("Não foi possível salvar config.json: %s", e)
    return cfg


def save_config(cfg: Config, path: Path = CONFIG_PATH) -> None:
    path.write_text(json.dumps(asdict(cfg), indent=2, ensure_ascii=False), encoding="utf-8")
