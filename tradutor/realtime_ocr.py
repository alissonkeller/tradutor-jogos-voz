"""OCR em memória (Windows WinRT OCR) + tradução de texto em lote para tempo real.

Nenhuma imagem é gravada em disco: todo o fluxo roda 100% em RAM.
"""
from __future__ import annotations

import asyncio
import logging
import re
from collections import OrderedDict
from dataclasses import dataclass
from typing import Optional

import requests
from PIL import Image, ImageOps

log = logging.getLogger(__name__)

Bbox = tuple[int, int, int, int]  # left, top, width, height

_CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]")
_HAS_LETTER_RE = re.compile(r"[A-Za-zÀ-ÿ\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]")
_CJK_SPACE_RE = re.compile(r"(?<=[\u3000-\u9fff\uff00-\uffef])\s+(?=[\u3000-\u9fff\uff00-\uffef:：。！？、,.])")
_SHAPE_CHARS = set("一〇○●◯口ロ｜|─━ー―_=+[]()（）")
_SEP_TOKEN = "⟦TSEP⟧"


@dataclass
class OcrLine:
    text: str
    bbox: Bbox  # relativo ao frame
    lang: str = ""
    has_cjk: bool = False


@dataclass
class TextBlock:
    text_original: str
    text_translated: str
    bbox: Bbox  # absoluto na tela (px físicos)


def _clean_text(text: str, is_cjk: bool) -> str:
    t = " ".join(text.split()).strip()
    if is_cjk:
        t = _CJK_SPACE_RE.sub("", t)
    return t


def _iou(a: Bbox, b: Bbox) -> float:
    ax1, ay1, aw, ah = a
    bx1, by1, bw, bh = b
    ax2, ay2 = ax1 + aw, ay1 + ah
    bx2, by2 = bx1 + bw, by1 + bh
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    if ix2 <= ix1 or iy2 <= iy1:
        return 0.0
    inter = (ix2 - ix1) * (iy2 - iy1)
    union = aw * ah + bw * bh - inter
    return inter / union if union > 0 else 0.0


def _overlap_ratio_min(a: Bbox, b: Bbox) -> float:
    ax1, ay1, aw, ah = a
    bx1, by1, bw, bh = b
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax1 + aw, bx1 + bw), min(ay1 + ah, by1 + bh)
    if ix2 <= ix1 or iy2 <= iy1:
        return 0.0
    inter = (ix2 - ix1) * (iy2 - iy1)
    denom = max(1, min(aw * ah, bw * bh))
    return inter / denom


def _is_noise(text: str, bbox: Optional[Bbox] = None) -> bool:
    t = text.strip()
    if not t:
        return True
    if not _HAS_LETTER_RE.search(t):
        return True
    # Uma única letra latina isolada costuma ser ícone/botão (ex.: "Q", "E", "X")
    if len(t) == 1 and not _CJK_RE.search(t):
        return True
    # Símbolos geométricos que o OCR japonês confunde com bordas/círculos (ex.: '一〇')
    if all(ch in _SHAPE_CHARS or ch.isspace() for ch in t):
        return True
    if bbox is not None:
        bw, bh = bbox[2], bbox[3]
        # Caixa gigante para pouquíssimos caracteres (ex.: borda de diálogo detectada como caractere)
        if len(t) <= 3 and (bw * bh) / max(1, len(t)) > 18000:
            return True
    return False


def _score_line(line: OcrLine) -> float:
    # Favorece linhas japonesas vindas do reconhecedor 'ja' quando há CJK real,
    # e evita lixo tipo '0 Knight' no lugar de 'Old Knight'.
    cjk_count = len(_CJK_RE.findall(line.text))
    if line.lang.startswith("ja") and cjk_count >= 2:
        return 100.0 + cjk_count * 3.0 + len(line.text)
    if not line.lang.startswith("ja") and cjk_count == 0:
        alpha = sum(ch.isalpha() for ch in line.text)
        return 50.0 + alpha
    return float(len(line.text))


class WinRTOcrEngine:
    """Wrapper leve em RAM sobre Windows.Media.Ocr (zero arquivos em disco)."""

    def __init__(self) -> None:
        from winrt.windows.globalization import Language
        from winrt.windows.media.ocr import OcrEngine

        self._Language = Language
        self._OcrEngine = OcrEngine
        self._engines: dict[str, object] = {}
        self.available_langs = [l.language_tag for l in OcrEngine.available_recognizer_languages]
        log.info("WinRT OCR disponível: %s", self.available_langs)

    def _get_engine(self, lang_tag: str):
        if lang_tag not in self._engines:
            self._engines[lang_tag] = self._OcrEngine.try_create_from_language(self._Language(lang_tag))
        return self._engines[lang_tag]

    def _pick_langs(self, source_lang: str) -> list[str]:
        sl = (source_lang or "auto").lower()
        latin = next((l for l in self.available_langs if l.lower().startswith(("en", "pt", "es", "fr"))), None)
        cjk = next((l for l in self.available_langs if l.lower().startswith(("ja", "zh", "ko"))), None)
        if sl.startswith("ja") and cjk:
            return [cjk]
        if sl.startswith(("en", "pt", "es", "fr")) and latin:
            return [latin]
        out: list[str] = []
        if latin:
            out.append(latin)
        if cjk and cjk not in out:
            out.append(cjk)
        if not out and self.available_langs:
            out.append(self.available_langs[0])
        return out

    async def _run_single(self, img: Image.Image, lang_tag: str, offset_x: int = 0, offset_y: int = 0) -> list[OcrLine]:
        from winrt.windows.graphics.imaging import BitmapAlphaMode, BitmapPixelFormat, SoftwareBitmap
        from winrt.windows.storage.streams import DataWriter

        engine = self._get_engine(lang_tag)
        if engine is None:
            return []
        rgba = img.convert("RGBA")
        r, g, b, a = rgba.split()
        bgra = Image.merge("RGBA", (b, g, r, a)).tobytes()
        writer = DataWriter()
        writer.write_bytes(bgra)
        buf = writer.detach_buffer()
        sb = SoftwareBitmap.create_copy_from_buffer(
            buf, BitmapPixelFormat.BGRA8, img.width, img.height, BitmapAlphaMode.IGNORE
        )
        res = await engine.recognize_async(sb)
        is_ja = lang_tag.lower().startswith(("ja", "zh", "ko"))
        lines: list[OcrLine] = []
        for line in res.lines:
            words = list(line.words)
            if not words:
                continue
            xs = [w.bounding_rect.x for w in words]
            ys = [w.bounding_rect.y for w in words]
            x2s = [w.bounding_rect.x + w.bounding_rect.width for w in words]
            y2s = [w.bounding_rect.y + w.bounding_rect.height for w in words]
            raw = line.text
            has_cjk = bool(_CJK_RE.search(raw))
            txt = _clean_text(raw, is_cjk=(is_ja and has_cjk))
            bb = (
                int(min(xs)) + offset_x,
                int(min(ys)) + offset_y,
                max(1, int(max(x2s) - min(xs))),
                max(1, int(max(y2s) - min(ys))),
            )
            if _is_noise(txt, bb):
                continue
            lines.append(OcrLine(text=txt, bbox=bb, lang=lang_tag, has_cjk=has_cjk))
        return lines

    async def _recognize_async(self, img: Image.Image, source_lang: str) -> list[OcrLine]:
        langs = self._pick_langs(source_lang)
        candidates: list[OcrLine] = []
        for lt in langs:
            candidates.extend(await self._run_single(img, lt))
            # Em cenas com caixas claras (texto escuro) e escuras (texto claro), o OCR 'ja'
            # às vezes ignora uma delas em tela cheia. Faz uma passada em metades verticais
            # quando o frame for alto o bastante (rápida: ~15-25ms).
            if lt.lower().startswith(("ja", "zh", "ko")) and img.height >= 400:
                mid_x = img.width // 2
                mid_y = img.height // 2
                pad_x = min(140, img.width // 8)
                pad_y = min(80, img.height // 8)
                # Metades verticais + quadrantes com sobreposição para isolar caixas claras/escuras
                # e evitar que ícones/formas laterais atrapalhem o limiar global do OCR japonês.
                tiles = [
                    (0, 0, img.width, min(img.height, mid_y + pad_y)),
                    (0, max(0, mid_y - pad_y), img.width, img.height),
                ]
                if img.width >= 600:
                    tiles.extend([
                        (0, 0, min(img.width, mid_x + pad_x), min(img.height, mid_y + pad_y)),
                        (max(0, mid_x - pad_x), 0, img.width, min(img.height, mid_y + pad_y)),
                        (0, max(0, mid_y - pad_y), min(img.width, mid_x + pad_x), img.height),
                        (max(0, mid_x - pad_x), max(0, mid_y - pad_y), img.width, img.height),
                    ])
                for tx1, ty1, tx2, ty2 in tiles:
                    crop = img.crop((tx1, ty1, tx2, ty2))
                    candidates.extend(await self._run_single(crop, lt, tx1, ty1))
            # Se a tela tem muito fundo escuro com texto claro (ou vice-versa), uma passada
            # invertida opcional ajuda o OCR a pegar o outro contraste.
            if lt.lower().startswith(("en", "pt")) and img.width <= 1920 and img.height <= 1200:
                # Só roda invertido se a imagem for majoritariamente clara e pegou poucas linhas
                if len(candidates) < 2:
                    inv = ImageOps.invert(img.convert("RGB"))
                    candidates.extend(await self._run_single(inv, lt))

        # Deduplica linhas sobrepostas ficando com a melhor pontuação
        candidates.sort(key=_score_line, reverse=True)
        merged: list[OcrLine] = []
        for c in candidates:
            if any(_iou(c.bbox, m.bbox) > 0.35 or _overlap_ratio_min(c.bbox, m.bbox) > 0.65 for m in merged):
                continue
            merged.append(c)
        merged.sort(key=lambda l: (l.bbox[1], l.bbox[0]))
        return merged

    def recognize(self, img: Image.Image, source_lang: str = "auto") -> list[OcrLine]:
        """Executa OCR em RAM e devolve linhas deduplicadas com bbox relativo ao frame."""
        return asyncio.run(self._recognize_async(img, source_lang))


def group_ocr_lines(lines: list[OcrLine]) -> list[OcrLine]:
    """Agrupa linhas próximas da mesma caixa de diálogo para tradução coerente."""
    if not lines:
        return []
    ordered = sorted(lines, key=lambda l: (l.bbox[1], l.bbox[0]))
    groups: list[list[OcrLine]] = []

    for line in ordered:
        lx, ly, lw, lh = line.bbox
        placed = False
        for grp in reversed(groups):
            last = grp[-1]
            gx, gy, gw, gh = last.bbox
            v_gap = ly - (gy + gh)
            max_h = max(lh, gh)
            # Mesmo idioma/script básico + alinhamento horizontal + espaçamento vertical típico de parágrafo
            h_overlap = min(lx + lw, gx + gw) - max(lx, gx)
            left_close = abs(lx - gx) <= max(45, int(max_h * 2.2))
            if (
                line.has_cjk == last.has_cjk
                and -max_h * 0.4 <= v_gap <= max_h * 1.15
                and (h_overlap > 0 or left_close)
                and min(lh, gh) / max(1, max_h) >= 0.55
            ):
                grp.append(line)
                placed = True
                break
        if not placed:
            groups.append([line])

    out: list[OcrLine] = []
    for grp in groups:
        xs = [l.bbox[0] for l in grp]
        ys = [l.bbox[1] for l in grp]
        x2s = [l.bbox[0] + l.bbox[2] for l in grp]
        y2s = [l.bbox[1] + l.bbox[3] for l in grp]
        is_cjk = grp[0].has_cjk
        joiner = "" if is_cjk else " "
        text = joiner.join(l.text for l in grp)
        out.append(
            OcrLine(
                text=text,
                bbox=(min(xs), min(ys), max(x2s) - min(xs), max(y2s) - min(ys)),
                lang=grp[0].lang,
                has_cjk=is_cjk,
            )
        )
    return out


class TextBatchTranslator:
    """Traduz textos de OCR via endpoint leve do Google Translate com cache em RAM."""

    URL = "https://translate.googleapis.com/translate_a/single"

    def __init__(self, source_lang: str = "auto", target_lang: str = "pt", max_cache: int = 500) -> None:
        self.source_lang = source_lang or "auto"
        self.target_lang = target_lang or "pt"
        self.max_cache = max_cache
        self._cache: "OrderedDict[str, str]" = OrderedDict()
        self._session = requests.Session()
        self._session.headers.update({"User-Agent": "Mozilla/5.0"})

    def _get_cache(self, key: str) -> Optional[str]:
        val = self._cache.get(key)
        if val is not None:
            self._cache.move_to_end(key)
        return val

    def _put_cache(self, key: str, val: str) -> None:
        self._cache[key] = val
        self._cache.move_to_end(key)
        while len(self._cache) > self.max_cache:
            self._cache.popitem(last=False)

    def _fetch_translate(self, text: str) -> str:
        r = self._session.get(
            self.URL,
            params={
                "client": "gtx",
                "sl": self.source_lang,
                "tl": self.target_lang,
                "dt": "t",
                "q": text,
            },
            timeout=6,
        )
        r.raise_for_status()
        data = r.json()
        return "".join(seg[0] for seg in (data[0] or []) if seg and seg[0]).strip()

    def translate_lines(self, lines: list[OcrLine], origin: tuple[int, int] = (0, 0)) -> list[TextBlock]:
        """Traduz linhas agrupadas e converte bboxes para coordenadas absolutas da tela."""
        if not lines:
            return []
        ox, oy = origin
        missing_texts: list[str] = []
        seen_missing: set[str] = set()
        for line in lines:
            if self._get_cache(line.text) is None and line.text not in seen_missing:
                missing_texts.append(line.text)
                seen_missing.add(line.text)

        if missing_texts:
            if len(missing_texts) == 1:
                t = missing_texts[0]
                try:
                    self._put_cache(t, self._fetch_translate(t) or t)
                except Exception as e:
                    log.debug("Falha traduzindo texto: %s", e)
            else:
                # Lote único com separador raro para resposta super rápida
                joined = f"\n{_SEP_TOKEN}\n".join(missing_texts)
                parts: Optional[list[str]] = None
                try:
                    translated_all = self._fetch_translate(joined)
                    candidate = [p.strip() for p in translated_all.split(_SEP_TOKEN)]
                    if len(candidate) == len(missing_texts):
                        parts = candidate
                except Exception as e:
                    log.debug("Falha no lote de tradução (%s); tentando individual", e)
                if parts is not None:
                    for src, dst in zip(missing_texts, parts):
                        self._put_cache(src, dst or src)
                else:
                    for src in missing_texts:
                        try:
                            self._put_cache(src, self._fetch_translate(src) or src)
                        except Exception:
                            self._put_cache(src, src)

        blocks: list[TextBlock] = []
        for line in lines:
            tr = self._get_cache(line.text)
            if not tr:
                continue
            # Pula caixas onde a tradução ficou idêntica ao original (ex.: nomes próprios / já em PT)
            if tr.strip().lower() == line.text.strip().lower():
                continue
            bx, by, bw, bh = line.bbox
            blocks.append(TextBlock(text_original=line.text, text_translated=tr, bbox=(bx + ox, by + oy, bw, bh)))
        return blocks

    def close(self) -> None:
        try:
            self._session.close()
        except Exception:
            pass
