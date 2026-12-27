"""Modo demo autônomo do HUD: python -m tradutor.hud --demo [--auto-exit] [--no-exclude-capture]."""
from __future__ import annotations

import argparse
import logging
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPen,
    QPixmap,
)

from tradutor import events as ev
from tradutor.translator.base import TranslationResult

from .hud import Hud

log = logging.getLogger("tradutor.hud.demo")


def _generate_sample_image(path: Path, width: int = 860, height: int = 290) -> Path:
    """Gera uma imagem de exemplo estilizada como caixa de diálogo de jogo já traduzida."""
    pm = QPixmap(width, height)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.TextAntialiasing)

    # Fundo escuro semitransparente com gradiente sutil
    bg = QLinearGradient(0, 0, 0, height)
    bg.setColorAt(0.0, QColor(14, 18, 32, 245))
    bg.setColorAt(1.0, QColor(8, 10, 20, 250))
    rect = QRectF(2, 2, width - 4, height - 4)
    p.setBrush(bg)
    p.setPen(QPen(QColor(0, 229, 255, 190), 2.5))
    p.drawRoundedRect(rect, 16, 16)

    # Borda interna decorativa
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(QColor(255, 255, 255, 32), 1))
    p.drawRoundedRect(rect.adjusted(10, 10, -10, -10), 10, 10)

    # Selo do personagem (avatar minimalista)
    avatar = QRectF(28, 34, 88, 88)
    p.setBrush(QColor(24, 34, 58))
    p.setPen(QPen(QColor(255, 196, 0, 200), 2))
    p.drawRoundedRect(avatar, 14, 14)
    p.setPen(QColor(255, 214, 80))
    f_av = QFont("Segoe UI")
    f_av.setPixelSize(42)
    f_av.setWeight(QFont.Bold)
    p.setFont(f_av)
    p.drawText(avatar, Qt.AlignCenter, "G")

    # Nome do NPC
    f_name = QFont("Segoe UI")
    f_name.setPixelSize(22)
    f_name.setWeight(QFont.Bold)
    p.setFont(f_name)
    p.setPen(QColor(255, 204, 64))
    p.drawText(QRectF(140, 32, width - 170, 32), Qt.AlignLeft | Qt.AlignVCenter, "GUARDIÃO DAS RUÍNAS")

    # Linha divisória
    p.setPen(QPen(QColor(255, 204, 64, 90), 1.2))
    p.drawLine(QPointF(140, 68), QPointF(width - 36, 68))

    # Texto traduzido
    f_body = QFont("Segoe UI")
    f_body.setPixelSize(26)
    f_body.setWeight(QFont.DemiBold)
    p.setFont(f_body)
    p.setPen(QColor(238, 243, 255))
    body_text = (
        "Você finalmente alcançou o portão antigo.\n"
        "Apenas quem carrega o selo de luz pode entrar\n"
        "na câmara esquecida sem despertar os guardas."
    )
    p.drawText(QRectF(140, 82, width - 175, 130), Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap, body_text)

    # Opções de diálogo
    f_opt = QFont("Segoe UI")
    f_opt.setPixelSize(18)
    p.setFont(f_opt)
    opt1 = QRectF(140, 224, 300, 40)
    opt2 = QRectF(460, 224, 300, 40)
    for opt, label, color in (
        (opt1, "[1] Mostrar o selo de luz", QColor(0, 255, 163)),
        (opt2, "[2] Retornar à vila", QColor(170, 182, 210)),
    ):
        fill = QColor(color)
        fill.setAlpha(28)
        p.setBrush(fill)
        p.setPen(QPen(QColor(color.red(), color.green(), color.blue(), 130), 1.2))
        p.drawRoundedRect(opt, 8, 8)
        p.setPen(color)
        p.drawText(opt, Qt.AlignCenter, label)

    # Marca discreta no canto
    f_tag = QFont("Segoe UI")
    f_tag.setPixelSize(12)
    p.setFont(f_tag)
    p.setPen(QColor(140, 155, 185, 200))
    p.drawText(QRectF(28, 134, 88, 22), Qt.AlignCenter, "EN → PT-BR")

    p.end()
    pm.save(str(path), "PNG")
    return path


def _primary_physical_bbox(width: int, height: int) -> tuple[int, int, int, int]:
    """Retorna um bbox centralizado em pixels físicos no monitor principal."""
    try:
        import mss

        cls = getattr(mss, "MSS", mss.mss)
        with cls() as sct:
            mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
            ml, mt, mw, mh = mon["left"], mon["top"], mon["width"], mon["height"]
    except Exception:
        ml, mt, mw, mh = 0, 0, 1920, 1080
    w = min(width, max(320, mw - 80))
    h = min(height, max(160, mh - 120))
    left = ml + (mw - w) // 2
    top = mt + (mh - h) // 2
    return (int(left), int(top), int(w), int(h))


def _run_demo_sequence(
    bus: ev.EventBus,
    sample_path: Path,
    bbox: tuple[int, int, int, int],
    auto_exit: bool,
) -> None:
    try:
        log.info("Demo: idle")
        bus.publish(ev.STATUS, state=ev.STATE_IDLE, message="Pronto — diga “traduzir”")
        time.sleep(0.7)

        log.info("Demo: listening + VOICE_HEARD")
        bus.publish(ev.STATUS, state=ev.STATE_LISTENING, message="Ouvindo…")
        bus.publish(ev.VOICE_HEARD, text="traduzir")
        time.sleep(0.9)

        log.info("Demo: capturing")
        bus.publish(ev.STATUS, state=ev.STATE_CAPTURING, message="Capturando tela…")
        time.sleep(0.8)

        log.info("Demo: translating")
        bus.publish(ev.STATUS, state=ev.STATE_TRANSLATING, message="Traduzindo…")
        time.sleep(1.0)

        result = TranslationResult(
            source_image=sample_path,
            translated_image=sample_path,
            text_original=(
                "You have finally reached the ancient gate. "
                "Only those who bear the seal of light may enter the forgotten chamber."
            ),
            text_translated=(
                "Você finalmente alcançou o portão antigo. "
                "Apenas quem carrega o selo de luz pode entrar na câmara esquecida."
            ),
            provider="demo",
            elapsed=1.0,
        )
        log.info("Demo: TRANSLATION_DONE bbox=%s", bbox)
        bus.publish(ev.TRANSLATION_DONE, result=result, bbox=bbox)
        bus.publish(ev.STATUS, state=ev.STATE_DONE, message="Tradução pronta (1.0s)")

        if auto_exit:
            time.sleep(3.5)
            log.info("Demo: auto-exit (CMD_QUIT)")
            bus.publish(ev.COMMAND, name=ev.CMD_QUIT)
    except Exception:
        log.exception("Erro na sequência do demo")
        bus.publish(ev.ERROR, message="Falha no demo do HUD")
        if auto_exit:
            time.sleep(1.0)
            bus.publish(ev.COMMAND, name=ev.CMD_QUIT)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tradutor.hud", description="Demo autônomo do HUD")
    parser.add_argument("--demo", action="store_true", help="Executa a sequência de demonstração do HUD")
    parser.add_argument("--auto-exit", action="store_true", help="Encerra automaticamente após exibir o resultado")
    parser.add_argument(
        "--no-exclude-capture",
        action="store_true",
        help="Desativa WDA_EXCLUDEFROMCAPTURE para permitir capturar o HUD em prints",
    )
    parser.add_argument("--mode", choices=("overlay", "panel"), default="overlay", help="Modo inicial do resultado")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")

    if not args.demo:
        parser.print_help()
        return 0

    config = SimpleNamespace(
        hud_exclude_from_capture=not args.no_exclude_capture,
        hud_status_corner="top-right",
        hud_mode=args.mode,
        hud_opacity=0.96,
        hud_auto_hide_seconds=0,
        hotkey_translate="ctrl+shift+t",
        hotkey_toggle_hud="ctrl+shift+h",
        captures_dir="captures",
    )
    bus = ev.EventBus()
    hud = Hud(bus, config)

    with tempfile.TemporaryDirectory(prefix="tradutor_hud_demo_") as tmp:
        sample_path = _generate_sample_image(Path(tmp) / "demo_translated.png")
        bbox = _primary_physical_bbox(860, 290)
        worker = threading.Thread(
            target=_run_demo_sequence,
            args=(bus, sample_path, bbox, args.auto_exit),
            name="hud-demo",
            daemon=True,
        )
        worker.start()
        return hud.run()


if __name__ == "__main__":
    sys.exit(main())
