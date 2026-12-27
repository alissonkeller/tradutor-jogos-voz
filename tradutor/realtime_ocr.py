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

_KANA_RE = re.compile(r"[\u3040-\u30ff]")
_HAN_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
_HANGUL_RE = re.compile(r"[\uac00-\ud7af]")
_CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]")
_ROMAN_JUNK_RE = re.compile(r"[\u2160-\u217f]")  # Ⅰ Ⅱ ⅲ ⅵ etc. alucinados pelo OCR japonês em inglês
_LATIN_RE = re.compile(r"[A-Za-zÀ-ÿ]")
_HAS_LETTER_RE = re.compile(r"[A-Za-zÀ-ÿ\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]")
_CJK_SPACE_RE = re.compile(r"(?<=[\u3000-\u9fff\uff00-\uffef])\s+(?=[\u3000-\u9fff\uff00-\uffef:：。！？、,.])")
_SHAPE_CHARS = set("一〇○●◯口ロ｜|─━ー―_=+[]()（）<>《》「」『』・·•")
_SEP_LINE = "===SEP9482==="


@dataclass
class OcrLine:
    text: str
    bbox: Bbox  # relativo ao frame
    lang: str = ""
    has_cjk: bool = False
    has_kana: bool = False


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
    # Muito ruído de pontuação (ex.: "- . , /")
    letters = len(_HAS_LETTER_RE.findall(t))
    if letters / max(1, len(t.replace(" ", ""))) < 0.35:
        return True
    if bbox is not None:
        bw, bh = bbox[2], bbox[3]
        if len(t) <= 3 and (bw * bh) / max(1, len(t)) > 18000:
            return True
    return False


def _latin_quality(text: str) -> float:
    """Pontua se o texto latino parece palavra/frase legível (não ruído)."""
    t = text.strip()
    if not t:
        return 0.0
    nospace = t.replace(" ", "")
    latin = len(_LATIN_RE.findall(nospace))
    cjk = len(_CJK_RE.findall(nospace))
    if cjk > 0:
        return 0.0
    ratio = latin / max(1, len(nospace))
    if ratio < 0.6:
        return 0.0
    # Palavras curtas de 2+ letras com vogal aumentam confiança
    words = [w for w in re.findall(r"[A-Za-zÀ-ÿ]+", t) if len(w) >= 2]
    bonus = min(15.0, len(words) * 3.0)
    return 40.0 + ratio * 25.0 + min(25.0, latin * 1.1) + bonus


def _is_genuine_cjk(text: str) -> bool:
    """True somente se a linha for REALMENTE japonês/chinês/coreano (não inglês lido errado por 'ja')."""
    if _ROMAN_JUNK_RE.search(text):
        return False
    nospace = re.sub(r"[\s0-9:：。！？、,.\-_'\"/()\[\]{}]", "", text)
    if not nospace:
        return False
    cjk_count = len(_CJK_RE.findall(nospace))
    if cjk_count == 0:
        return False
    ratio = cjk_count / len(nospace)
    # Texto japonês/chinês/coreano real tem maioria de caracteres CJK na linha.
    # Inglês lido por 'ja' tem tipo 10-20% de kanji/kana espalhados no meio de letras ASCII.
    return ratio >= 0.55


def _pick_better_line(a: OcrLine, b: OcrLine) -> OcrLine:
    """Escolhe entre duas leituras OCR da MESMA região evitando alucinação CJK sobre texto latino."""
    a_is_ja_eng = a.lang.startswith("ja")
    b_is_ja_eng = b.lang.startswith("ja")
    a_real_cjk = _is_genuine_cjk(a.text)
    b_real_cjk = _is_genuine_cjk(b.text)

    # 1) Se apenas uma das leituras é genuinamente CJK (>=55% CJK, sem ⅲ/Ⅱ nem inglês picotado), ela vence
    if a_real_cjk and not b_real_cjk:
        if _latin_quality(b.text) < 75.0 or (a.has_kana or _HANGUL_RE.search(a.text)):
            return a
    if b_real_cjk and not a_real_cjk:
        if _latin_quality(a.text) < 75.0 or (b.has_kana or _HANGUL_RE.search(b.text)):
            return b

    # 2) Se uma leitura veio do motor 'ja' mas NÃO é CJK genuíno (ex.: inglês lido errado com 'に'/'ⅲ'/'封'),
    #    SEMPRE prefere a leitura do motor latino!
    if a_is_ja_eng and not a_real_cjk and not b_is_ja_eng:
        return b
    if b_is_ja_eng and not b_real_cjk and not a_is_ja_eng:
        return a

    # 3) Mesmo tipo de reconhecedor: compara qualidade (preferindo o motor latino para texto sem CJK)
    if a_real_cjk and b_real_cjk:
        return a if len(_CJK_RE.findall(a.text)) >= len(_CJK_RE.findall(b.text)) else b
    if a_is_ja_eng != b_is_ja_eng:
        return b if a_is_ja_eng else a
    return a if _latin_quality(a.text) >= _latin_quality(b.text) else b


def _preprocess_for_ocr(img: Image.Image) -> tuple[Image.Image, float, int]:
    """Upscale LANCZOS + auto-inversão (fundo escuro → claro) + autocontrast para máxima precisão no Windows OCR."""
    rgb = img.convert("RGB")
    w, h = rgb.size
    scale = 1.0
    if w <= 700 and h <= 160:
        scale = 3.0
    elif w <= 1600 and h <= 1000:
        scale = 2.0
    if scale > 1.0:
        rgb = rgb.resize((int(round(w * scale)), int(round(h * scale))), Image.LANCZOS)

    # Verifica luminância média: se fundo for escuro (< 115), inverte para texto preto em fundo branco!
    mean_lum = sum(rgb.convert("L").resize((64, 36)).getdata()) / (64 * 36)
    if mean_lum < 115:
        rgb = ImageOps.invert(rgb)
    rgb = ImageOps.autocontrast(rgb, cutoff=1)

    pad = 16 if scale > 1.0 else 8
    fill = rgb.getpixel((0, 0))
    rgb = ImageOps.expand(rgb, border=pad, fill=fill)
    return rgb, scale, pad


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
        if sl.startswith(("ja", "zh", "ko")) and cjk:
            return [cjk]
        if sl.startswith(("en", "pt", "es", "fr", "de", "it")) and latin:
            return [latin]
        out: list[str] = []
        if latin:
            out.append(latin)
        if cjk and cjk not in out:
            out.append(cjk)
        if not out and self.available_langs:
            out.append(self.available_langs[0])
        return out

    async def _run_single(
        self,
        img: Image.Image,
        lang_tag: str,
        offset_x: int = 0,
        offset_y: int = 0,
        scale: float = 1.0,
        pad: int = 0,
        orig_size: Optional[tuple[int, int]] = None,
    ) -> list[OcrLine]:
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
        is_cjk_engine = lang_tag.lower().startswith(("ja", "zh", "ko"))
        lines: list[OcrLine] = []
        max_w, max_h = orig_size if orig_size else (img.width, img.height)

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
            has_kana = bool(_KANA_RE.search(raw))
            txt = _clean_text(raw, is_cjk=(is_cjk_engine and has_cjk))

            x1 = max(0, int(round((min(xs) - pad) / scale))) + offset_x
            y1 = max(0, int(round((min(ys) - pad) / scale))) + offset_y
            x2 = min(max_w + offset_x, int(round((max(x2s) - pad) / scale)) + offset_x)
            y2 = min(max_h + offset_y, int(round((max(y2s) - pad) / scale)) + offset_y)
            bb = (x1, y1, max(1, x2 - x1), max(1, y2 - y1))
            if _is_noise(txt, bb):
                continue
            lines.append(OcrLine(text=txt, bbox=bb, lang=lang_tag, has_cjk=has_cjk, has_kana=has_kana))
        return lines

    async def _recognize_async(self, img: Image.Image, source_lang: str) -> list[OcrLine]:
        sl = (source_lang or "auto").lower()
        langs = self._pick_langs(source_lang)
        candidates: list[OcrLine] = []
        prep_img, scale, pad = _preprocess_for_ocr(img)
        orig_sz = (img.width, img.height)

        for lt in langs:
            is_cjk_engine = lt.lower().startswith(("ja", "zh", "ko"))
            if is_cjk_engine:
                ja_lines: list[OcrLine] = []
                # Roda sobre a imagem pré-processada
                ja_lines.extend(await self._run_single(prep_img, lt, 0, 0, scale=scale, pad=pad, orig_size=orig_sz))
                # Se for uma cena grande com múltiplas caixas de contraste diferente (ex.: caixa clara + escura),
                # roda metades/quadrantes na imagem original apenas para capturar texto japonês genuíno.
                if img.width >= 600 and img.height >= 400 and sl in ("auto", "ja", "zh", "ko"):
                    mid_x = img.width // 2
                    mid_y = img.height // 2
                    pad_x = min(140, img.width // 8)
                    pad_y = min(80, img.height // 8)
                    for tx1, ty1, tx2, ty2 in (
                        (0, 0, min(img.width, mid_x + pad_x), min(img.height, mid_y + pad_y)),
                        (max(0, mid_x - pad_x), 0, img.width, min(img.height, mid_y + pad_y)),
                        (0, max(0, mid_y - pad_y), min(img.width, mid_x + pad_x), img.height),
                        (max(0, mid_x - pad_x), max(0, mid_y - pad_y), img.width, img.height),
                    ):
                        crop = img.crop((tx1, ty1, tx2, ty2))
                        ja_lines.extend(await self._run_single(crop, lt, tx1, ty1, 1.0, 0, crop.size))
                # Em modo auto, SÓ aceita linhas do motor 'ja' que sejam CJK genuíno (>=55% CJK, sem ⅲ/Ⅱ)!
                if sl == "auto":
                    ja_lines = [l for l in ja_lines if _is_genuine_cjk(l.text)]
                candidates.extend(ja_lines)
            else:
                found = await self._run_single(prep_img, lt, 0, 0, scale=scale, pad=pad, orig_size=orig_sz)
                candidates.extend(found)
                # Se o frame pré-processado (invertido ou normal) achou pouco texto, tenta a polaridade oposta
                if len(found) < 2:
                    inv = ImageOps.invert(prep_img.convert("RGB"))
                    candidates.extend(await self._run_single(inv, lt, 0, 0, scale=scale, pad=pad, orig_size=orig_sz))

        # Deduplica resolvendo conflitos entre reconhecedor latino e japonês
        merged: list[OcrLine] = []
        for c in candidates:
            hit_idx = None
            for idx, m in enumerate(merged):
                if _iou(c.bbox, m.bbox) > 0.35 or _overlap_ratio_min(c.bbox, m.bbox) > 0.65:
                    hit_idx = idx
                    break
            if hit_idx is None:
                merged.append(c)
            else:
                merged[hit_idx] = _pick_better_line(merged[hit_idx], c)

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
                has_kana=any(l.has_kana for l in grp),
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
        self._cache: "OrderedDict[tuple[str, str], str]" = OrderedDict()
        self._session = requests.Session()
        self._session.headers.update({"User-Agent": "Mozilla/5.0"})

    def set_languages(self, source_lang: str, target_lang: Optional[str] = None) -> None:
        sl = source_lang or "auto"
        tl = target_lang or self.target_lang
        if sl != self.source_lang or tl != self.target_lang:
            self.source_lang = sl
            self.target_lang = tl

    def _get_cache(self, sl: str, text: str) -> Optional[str]:
        key = (sl, text)
        val = self._cache.get(key)
        if val is not None:
            self._cache.move_to_end(key)
        return val

    def _put_cache(self, sl: str, text: str, val: str) -> None:
        key = (sl, text)
        self._cache[key] = val
        self._cache.move_to_end(key)
        while len(self._cache) > self.max_cache:
            self._cache.popitem(last=False)

    def _fetch_translate(self, text: str, sl: str) -> tuple[str, str]:
        r = self._session.get(
            self.URL,
            params={
                "client": "gtx",
                "sl": sl,
                "tl": self.target_lang,
                "dt": "t",
                "q": text,
            },
            timeout=6,
        )
        r.raise_for_status()
        data = r.json()
        translated = "".join(seg[0] for seg in (data[0] or []) if seg and seg[0]).strip()
        detected = str(data[2] or sl) if len(data) > 2 else sl
        return translated, detected

    def _effective_sl_for_line(self, line: OcrLine, batch_hint: Optional[str]) -> str:
        sl = (self.source_lang or "auto").lower()
        if sl != "auto":
            return self.source_lang
        if line.has_kana:
            return "ja"
        if _HANGUL_RE.search(line.text):
            return "ko"
        if line.has_cjk:
            return "ja" if line.lang.startswith("ja") else "auto"
        return batch_hint or "auto"

    def translate_lines(self, lines: list[OcrLine], origin: tuple[int, int] = (0, 0)) -> list[TextBlock]:
        """Traduz linhas agrupadas mantendo detecção de idioma consistente na região."""
        if not lines:
            return []
        ox, oy = origin

        # Agrupa por idioma efetivo (não mistura japonês e inglês no mesmo lote!)
        by_lang: dict[str, list[OcrLine]] = {}
        for line in lines:
            eff_sl = self._effective_sl_for_line(line, None)
            by_lang.setdefault(eff_sl, []).append(line)

        for eff_sl, group_lines in by_lang.items():
            missing: list[str] = []
            seen: set[str] = set()
            for l in group_lines:
                if self._get_cache(eff_sl, l.text) is None and l.text not in seen:
                    missing.append(l.text)
                    seen.add(l.text)
            if not missing:
                continue

            if len(missing) == 1:
                src = missing[0]
                try:
                    dst, det = self._fetch_translate(src, eff_sl)
                    # Se o texto já estiver no idioma destino (pt), guarda ele mesmo para não exibir caixa redundante
                    if eff_sl == "auto" and det.lower().startswith(self.target_lang.lower()[:2]):
                        self._put_cache(eff_sl, src, src)
                    else:
                        self._put_cache(eff_sl, src, dst or src)
                except Exception as e:
                    log.debug("Falha traduzindo texto: %s", e)
            else:
                joined = f"\n{_SEP_LINE}\n".join(missing)
                parts: Optional[list[str]] = None
                detected_batch = eff_sl
                try:
                    tr_all, detected_batch = self._fetch_translate(joined, eff_sl)
                    cand = [p.strip() for p in re.split(r"={2,}\s*SEP9482\s*={2,}", tr_all)]
                    if len(cand) == len(missing):
                        parts = cand
                except Exception as e:
                    log.debug("Falha no lote (%s); traduzindo individualmente", e)

                if parts is not None:
                    same_lang = (eff_sl == "auto" and detected_batch.lower().startswith(self.target_lang.lower()[:2]))
                    for src, dst in zip(missing, parts):
                        self._put_cache(eff_sl, src, src if same_lang else (dst or src))
                else:
                    # Fallback usando o idioma detectado no lote como dica consistente
                    hint_sl = detected_batch if (eff_sl == "auto" and detected_batch and detected_batch != "auto") else eff_sl
                    for src in missing:
                        try:
                            dst, det = self._fetch_translate(src, hint_sl)
                            if det.lower().startswith(self.target_lang.lower()[:2]):
                                self._put_cache(eff_sl, src, src)
                            else:
                                self._put_cache(eff_sl, src, dst or src)
                        except Exception:
                            self._put_cache(eff_sl, src, src)

        blocks: list[TextBlock] = []
        for line in lines:
            eff_sl = self._effective_sl_for_line(line, None)
            tr = self._get_cache(eff_sl, line.text)
            if not tr:
                continue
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
