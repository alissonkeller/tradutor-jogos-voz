"""Gera uma imagem de teste estilo caixa de diálogo de jogo (inglês + japonês)."""
from __future__ import annotations

import os
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FONTS_DIR = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"


def _font(names: list[str], size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for n in names:
        p = FONTS_DIR / n
        if p.exists():
            try:
                return ImageFont.truetype(str(p), size)
            except OSError:
                pass
    return ImageFont.load_default()


def make_test_image(path: Path, size: tuple[int, int] = (1280, 720)) -> Path:
    w, h = size
    img = Image.new("RGB", size, (40, 70, 110))
    d = ImageDraw.Draw(img)
    # "cenário": gradiente simples + chão
    for y in range(h):
        c = int(60 + 80 * y / h)
        d.line([(0, y), (w, y)], fill=(30, c, 60 + c // 2))
    d.rectangle([0, int(h * 0.62), w, h], fill=(50, 90, 40))
    d.ellipse([w - 220, 40, w - 100, 160], fill=(250, 230, 120))

    en = _font(["arialbd.ttf", "arial.ttf"], 34)
    jp = _font(["YuGothM.ttc", "msgothic.ttc", "meiryo.ttc"], 34)
    title = _font(["arialbd.ttf", "arial.ttf"], 30)

    # Caixa de diálogo 1 (inglês)
    box = [60, int(h * 0.66), w - 60, h - 30]
    d.rounded_rectangle(box, radius=18, fill=(10, 10, 30), outline=(230, 230, 255), width=4)
    d.text((box[0] + 30, box[1] + 18), "Old Knight", font=title, fill=(255, 210, 90))
    d.text((box[0] + 30, box[1] + 62), "The castle gate is locked. Find the silver key", font=en, fill=(255, 255, 255))
    d.text((box[0] + 30, box[1] + 106), "in the forest before the sun goes down!", font=en, fill=(255, 255, 255))

    # Caixa 2 (japonês) no topo
    box2 = [60, 40, int(w * 0.62), 190]
    d.rounded_rectangle(box2, radius=18, fill=(250, 250, 240), outline=(60, 40, 20), width=4)
    d.text((box2[0] + 25, box2[1] + 22), "村人：", font=jp, fill=(120, 30, 30))
    d.text((box2[0] + 25, box2[1] + 70), "宝箱を開けるには鍵が必要です。", font=jp, fill=(20, 20, 20))
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path)
    return path


if __name__ == "__main__":
    import sys

    out = Path(sys.argv[1] if len(sys.argv) > 1 else "captures/test_dialog.png")
    print(make_test_image(out))
