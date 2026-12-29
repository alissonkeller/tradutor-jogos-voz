"""OCR em memória (Windows WinRT OCR multi-passada) + múltiplos tradutores online.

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
from PIL import Image, ImageFilter, ImageOps

log = logging.getLogger(__name__)

Bbox = tuple[int, int, int, int]  # left, top, width, height

_KANA_RE = re.compile(r"[\u3040-\u30ff]")
_HAN_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
_HANGUL_RE = re.compile(r"[\uac00-\ud7af]")
_CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]")
_ROMAN_JUNK_RE = re.compile(r"[\u2160-\u217f]")
_LATIN_RE = re.compile(r"[A-Za-zÀ-ÿ]")
_HAS_LETTER_RE = re.compile(r"[A-Za-zÀ-ÿ\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]")
_CJK_SPACE_RE = re.compile(r"(?<=[\u3000-\u9fff\uff00-\uffef])\s+(?=[\u3000-\u9fff\uff00-\uffef:：。！？、,.])")
_SHAPE_CHARS = set("一〇○●◯口ロ｜|─━ー―_=+[]()（）<>《》「」『』・·•")
_SUSPICIOUS_LATIN_CHARS = re.compile(r"[@~^|`¡¿§¤°¨´]|[\u00c0-\u00ff]{2,}")
_WEIRD_INSIDE_WORD_RE = re.compile(r"[A-Za-z][@~^`0-9|_][A-Za-z]")
_SEP_LINE = "===SEP9482==="

# Provedores disponíveis no modo tempo real (expostos no HUD)
TRANSLATION_PROVIDERS: list[tuple[str, str]] = [
    ("Google Tradutor (GTX)", "google"),
    ("Google Tradutor (Rápido / Alt)", "google_chrome"),
    ("MyMemory (Alternativo)", "mymemory"),
]

# Mapeamento de acentos espúrios comuns em leitura pt-BR de texto inglês 3D
_EN_ACCENT_FIX = str.maketrans({
    "Ñ": "N", "ñ": "n",
    "Ê": "E", "ê": "e",
    "Ë": "E", "ë": "e",
    "Ã": "A", "ã": "a",
    "Õ": "O", "õ": "o",
    "Ç": "C", "ç": "c",
    "Â": "A", "â": "a",
    "Î": "I", "î": "i",
    "Û": "U", "û": "u",
    "À": "A", "à": "a",
    "È": "E", "è": "e",
    "Ì": "I", "ì": "i",
    "Ò": "O", "ò": "o",
    "Ù": "U", "ù": "u",
})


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


def _looks_english_text(text: str) -> bool:
    """Heurística leve para saber se uma frase OCR provavelmente é inglês (para limpar acentos falsos)."""
    words = {w.lower() for w in re.findall(r"[A-Za-z']+", text)}
    en_markers = {
        "the", "and", "you", "your", "you're", "is", "are", "was", "were", "just", "doing",
        "his", "her", "their", "this", "that", "with", "from", "for", "not", "but", "have",
        "has", "had", "will", "would", "can", "could", "what", "when", "where", "who",
        "why", "how", "into", "out", "over", "under", "about", "there", "here", "princess",
        "lord", "king", "queen", "quest", "player", "room", "door", "key", "job",
    }
    return len(words & en_markers) >= 1


def _strip_spurious_en_accents(text: str, source_lang: str) -> str:
    """Remove acentos espúrios gerados pelo OCR pt-BR em legendas 3D inglesas (ex.: ELIANÑE -> ELIANNE)."""
    sl = (source_lang or "auto").lower()
    if sl.startswith("en"):
        return text.translate(_EN_ACCENT_FIX)
    if sl == "auto" and not _CJK_RE.search(text):
        # Em palavras TODAS em MAIÚSCULAS com acento isolado raro em PT (Ñ, Ë, Î, Û), normaliza
        if "Ñ" in text or "ñ" in text:
            text = text.replace("Ñ", "N").replace("ñ", "n")
        if _looks_english_text(text):
            text = text.translate(_EN_ACCENT_FIX)
    return text


def _is_speaker_header(line: OcrLine) -> bool:
    """True para cabeçalhos curtos de personagem (ex.: 'PRINCESS ELIANNE') para não juntar com a fala."""
    if line.has_cjk:
        return False
    t = line.text.strip()
    if not t or t[-1] in ".!?;:,":
        return False
    words = t.split()
    if len(words) > 4:
        return False
    letters = [ch for ch in t if ch.isalpha()]
    if len(letters) < 3:
        return False
    upper_ratio = sum(1 for ch in letters if ch.isupper()) / len(letters)
    return upper_ratio >= 0.85


def _iou(a: Bbox, b: Bbox) -> float:
    ax1, ay1, aw, ah = a
    bx1, by1, bw, bh = b
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax1 + aw, bx1 + bw), min(ay1 + ah, by1 + bh)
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
    if len(t) == 1 and not _CJK_RE.search(t):
        return True
    if all(ch in _SHAPE_CHARS or ch.isspace() for ch in t):
        return True
    letters = len(_HAS_LETTER_RE.findall(t))
    if letters / max(1, len(t.replace(" ", ""))) < 0.35:
        return True
    if bbox is not None:
        bw, bh = bbox[2], bbox[3]
        if len(t) <= 3 and (bw * bh) / max(1, len(t)) > 18000:
            return True
    return False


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
    return (cjk_count / len(nospace)) >= 0.55


def _latin_quality(text: str) -> float:
    """Pontua qualidade de leitura latina penalizando ruídos de OCR 3D (@, Ñ, ~, dígitos no meio de palavras)."""
    t = text.strip()
    if not t:
        return 0.0
    nospace = t.replace(" ", "")
    latin = len(_LATIN_RE.findall(nospace))
    cjk = len(_CJK_RE.findall(nospace))
    if cjk > 0:
        return 0.0
    ratio = latin / max(1, len(nospace))
    if ratio < 0.55:
        return 0.0
    words = [w for w in re.findall(r"[A-Za-zÀ-ÿ']+", t) if len(w) >= 2]
    # Penaliza símbolos estranhos típicos de textura 3D lida como letra
    penalty = 0.0
    penalty += 18.0 * len(_SUSPICIOUS_LATIN_CHARS.findall(t))
    penalty += 16.0 * len(_WEIRD_INSIDE_WORD_RE.findall(t))
    penalty += 14.0 * t.count("@")
    if "Ñ" in t or "ñ" in t:
        penalty += 14.0
    # Penaliza palavras muito quebradas (ex.: muitos tokens de 1 letra)
    tokens = t.split()
    single_toks = sum(1 for tk in tokens if len(tk) == 1 and tk.lower() not in ("a", "i", "e", "o"))
    penalty += 6.0 * single_toks
    # Bônus por palavras ASCII limpas
    clean_words = sum(1 for w in words if w.isascii())
    bonus = min(18.0, clean_words * 3.0)
    return 40.0 + ratio * 25.0 + min(25.0, latin * 0.9) + bonus - penalty


def _has_suspicious_chars(lines: list[OcrLine]) -> bool:
    for l in lines:
        if l.has_cjk:
            continue
        if _SUSPICIOUS_LATIN_CHARS.search(l.text) or _WEIRD_INSIDE_WORD_RE.search(l.text):
            return True
        if any(ch in l.text for ch in ("Ñ", "ñ", "Ê", "ê", "@", "~", "^")):
            return True
    return False


def _pick_better_line(a: OcrLine, b: OcrLine) -> OcrLine:
    a_is_ja_eng = a.lang.startswith("ja")
    b_is_ja_eng = b.lang.startswith("ja")
    a_real_cjk = _is_genuine_cjk(a.text)
    b_real_cjk = _is_genuine_cjk(b.text)

    if a_real_cjk and not b_real_cjk:
        if _latin_quality(b.text) < 75.0 or (a.has_kana or _HANGUL_RE.search(a.text)):
            return a
    if b_real_cjk and not a_real_cjk:
        if _latin_quality(a.text) < 75.0 or (b.has_kana or _HANGUL_RE.search(b.text)):
            return b
    if a_is_ja_eng and not a_real_cjk and not b_is_ja_eng:
        return b
    if b_is_ja_eng and not b_real_cjk and not a_is_ja_eng:
        return a
    if a_real_cjk and b_real_cjk:
        return a if len(_CJK_RE.findall(a.text)) >= len(_CJK_RE.findall(b.text)) else b
    if a_is_ja_eng != b_is_ja_eng:
        return b if a_is_ja_eng else a
    return a if _latin_quality(a.text) >= _latin_quality(b.text) else b


def _upscale_base(img: Image.Image) -> tuple[Image.Image, float]:
    rgb = img.convert("RGB")
    w, h = rgb.size
    scale = 1.0
    if w <= 850 and h <= 220:
        scale = 3.0 if h <= 130 else 2.0
    elif w <= 1600 and h <= 1000:
        scale = 2.0
    if scale > 1.0:
        rgb = rgb.resize((int(round(w * scale)), int(round(h * scale))), Image.LANCZOS)
    return rgb, scale


def _pass_invert_autocontrast(up_rgb: Image.Image, pad: int) -> Image.Image:
    """Pass A: excelente para fundos lisos (menus, wikis, caixas escuras/claras)."""
    img = up_rgb
    lum_data = img.convert("L").resize((64, 36))
    vals = list(lum_data.get_flattened_data() if hasattr(lum_data, "get_flattened_data") else lum_data.getdata())
    if sum(vals) / max(1, len(vals)) < 120:
        img = ImageOps.invert(img)
    img = ImageOps.autocontrast(img, cutoff=1)
    fill = img.getpixel((0, 0))
    return ImageOps.expand(img, border=pad, fill=fill)


def _pass_bright_isolation(up_rgb: Image.Image, pad: int, pct: float = 0.14) -> Image.Image:
    """Pass B: isola letras claras de legendas 3D apagando roupas/cenário escuro atrás."""
    sharp = up_rgb.filter(ImageFilter.UnsharpMask(radius=1.5, percent=150, threshold=2))
    gray = sharp.convert("L")
    hist = gray.histogram()
    total = sum(hist)
    acc = 0
    thr = 175
    for val in range(255, -1, -1):
        acc += hist[val]
        if acc >= total * pct:
            thr = max(122, min(228, val - 12))
            break
    bw = gray.point(lambda x: 0 if x >= thr else 255).convert("RGB")
    return ImageOps.expand(bw, border=pad, fill=(255, 255, 255))


def _pass_max_channel_isolation(up_rgb: Image.Image, pad: int, pct: float = 0.13) -> Image.Image:
    """Pass C: usa o canal RGB mais brilhante para destacar nomes coloridos (verde/amarelo/ciano)."""
    sharp = up_rgb.filter(ImageFilter.UnsharpMask(radius=1.4, percent=140, threshold=2))
    r, g, b = sharp.split()
    # Combinando canais por máximo via Pillow (sem numpy)
    from PIL import ImageChops

    max_rg = ImageChops.lighter(r, g)
    max_rgb = ImageChops.lighter(max_rg, b)
    hist = max_rgb.histogram()
    total = sum(hist)
    acc = 0
    thr = 185
    for val in range(255, -1, -1):
        acc += hist[val]
        if acc >= total * pct:
            thr = max(135, min(232, val - 10))
            break
    bw = max_rgb.point(lambda x: 0 if x >= thr else 255).convert("RGB")
    return ImageOps.expand(bw, border=pad, fill=(255, 255, 255))


class WinRTOcrEngine:
    """Wrapper leve em RAM sobre Windows.Media.Ocr com pré-processamento multi-passada."""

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
        source_lang: str = "auto",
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
            if not has_cjk:
                txt = _strip_spurious_en_accents(txt, source_lang)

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
        up_rgb, scale = _upscale_base(img)
        pad = 16 if scale > 1.0 else 8
        orig_sz = (img.width, img.height)
        pass_a = _pass_invert_autocontrast(up_rgb, pad)

        for lt in langs:
            is_cjk_engine = lt.lower().startswith(("ja", "zh", "ko"))
            if is_cjk_engine:
                ja_lines: list[OcrLine] = []
                ja_lines.extend(await self._run_single(pass_a, lt, 0, 0, scale, pad, orig_sz, source_lang))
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
                        ja_lines.extend(await self._run_single(crop, lt, tx1, ty1, 1.0, 0, crop.size, source_lang))
                if sl == "auto":
                    ja_lines = [l for l in ja_lines if _is_genuine_cjk(l.text)]
                candidates.extend(ja_lines)
            else:
                # Pass A: invert + autocontrast
                found_a = await self._run_single(pass_a, lt, 0, 0, scale, pad, orig_sz, source_lang)
                candidates.extend(found_a)

                # Pass B: isolamento de texto claro (ótimo em legendas 3D sobre roupas/cenários!)
                if img.height <= 420 or len(found_a) < 2 or _has_suspicious_chars(found_a):
                    pass_b = _pass_bright_isolation(up_rgb, pad, pct=0.14)
                    found_b = await self._run_single(pass_b, lt, 0, 0, scale, pad, orig_sz, source_lang)
                    candidates.extend(found_b)

                    # Pass C: canal máximo RGB para nomes coloridos (verde/amarelo/ciano) quando ainda há ruído
                    if _has_suspicious_chars(found_a) or _has_suspicious_chars(found_b) or (len(found_a) == 0 and len(found_b) == 0):
                        pass_c = _pass_max_channel_isolation(up_rgb, pad, pct=0.12)
                        candidates.extend(await self._run_single(pass_c, lt, 0, 0, scale, pad, orig_sz, source_lang))

                    # Se ainda não achou quase nada, tenta a polaridade inversa do Pass A
                    if len(found_a) == 0 and len(found_b) == 0:
                        inv = ImageOps.invert(pass_a.convert("RGB"))
                        candidates.extend(await self._run_single(inv, lt, 0, 0, scale, pad, orig_sz, source_lang))

        merged: list[OcrLine] = []
        for c in candidates:
            hit_idx = None
            for idx, m in enumerate(merged):
                if _iou(c.bbox, m.bbox) > 0.30 or _overlap_ratio_min(c.bbox, m.bbox) > 0.45:
                    hit_idx = idx
                    break
            if hit_idx is None:
                merged.append(c)
            else:
                merged[hit_idx] = _pick_better_line(merged[hit_idx], c)

        # Filtro final em modo auto: descarta qualquer fragmento CJK curto que sobreponha
        # uma linha latina limpa (ex.: '呷 d 亟い沁 j6b' sobre 'doing his job').
        if sl == "auto":
            clean_latin = [l for l in merged if not l.has_cjk and _latin_quality(l.text) >= 50.0]
            if clean_latin:
                filtered: list[OcrLine] = []
                for l in merged:
                    if l.has_cjk:
                        has_ascii_junk = bool(re.search(r"[A-Za-z0-9]", l.text))
                        overlaps_latin = any(_overlap_ratio_min(l.bbox, lat.bbox) > 0.30 for lat in clean_latin)
                        if overlaps_latin and (has_ascii_junk or len(_CJK_RE.findall(l.text)) <= 8):
                            continue
                    filtered.append(l)
                merged = filtered

        merged.sort(key=lambda l: (l.bbox[1], l.bbox[0]))
        return merged

    def recognize(self, img: Image.Image, source_lang: str = "auto") -> list[OcrLine]:
        """Executa OCR em RAM e devolve linhas deduplicadas com bbox relativo ao frame."""
        return asyncio.run(self._recognize_async(img, source_lang))


def group_ocr_lines(lines: list[OcrLine]) -> list[OcrLine]:
    """Agrupa linhas próximas da mesma caixa de diálogo sem fundir nome de personagem com a fala."""
    if not lines:
        return []
    ordered = sorted(lines, key=lambda l: (l.bbox[1], l.bbox[0]))
    groups: list[list[OcrLine]] = []

    for line in ordered:
        lx, ly, lw, lh = line.bbox
        placed = False
        cur_is_hdr = _is_speaker_header(line)
        for grp in reversed(groups):
            last = grp[-1]
            # Nunca funde um nome de personagem em CAIXA ALTA com a frase de diálogo logo abaixo
            if _is_speaker_header(last) != cur_is_hdr:
                continue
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
    """Traduz textos de OCR usando múltiplos provedores online gratuitos com cache em RAM."""

    GOOGLE_GTX_URL = "https://translate.googleapis.com/translate_a/single"
    GOOGLE_CHROME_URL = "https://clients5.google.com/translate_a/t"
    MYMEMORY_URL = "https://api.mymemory.translated.net/get"

    def __init__(
        self,
        source_lang: str = "auto",
        target_lang: str = "pt",
        provider: str = "google",
        max_cache: int = 500,
    ) -> None:
        self.source_lang = source_lang or "auto"
        self.target_lang = target_lang or "pt"
        self.provider = provider if provider in ("google", "google_chrome", "mymemory") else "google"
        self.max_cache = max_cache
        self._cache: "OrderedDict[tuple[str, str, str], str]" = OrderedDict()
        self._session = requests.Session()
        self._session.headers.update({"User-Agent": "Mozilla/5.0"})

    def set_languages(self, source_lang: str, target_lang: Optional[str] = None) -> None:
        self.source_lang = source_lang or "auto"
        if target_lang:
            self.target_lang = target_lang

    def set_provider(self, provider: str) -> None:
        if provider in ("google", "google_chrome", "mymemory"):
            self.provider = provider

    def _get_cache(self, provider: str, sl: str, text: str) -> Optional[str]:
        key = (provider, sl, text)
        val = self._cache.get(key)
        if val is not None:
            self._cache.move_to_end(key)
        return val

    def _put_cache(self, provider: str, sl: str, text: str, val: str) -> None:
        key = (provider, sl, text)
        self._cache[key] = val
        self._cache.move_to_end(key)
        while len(self._cache) > self.max_cache:
            self._cache.popitem(last=False)

    def _fetch_google_gtx(self, text: str, sl: str) -> tuple[str, str]:
        r = self._session.get(
            self.GOOGLE_GTX_URL,
            params={"client": "gtx", "sl": sl, "tl": self.target_lang, "dt": "t", "q": text},
            timeout=6,
        )
        r.raise_for_status()
        data = r.json()
        translated = "".join(seg[0] for seg in (data[0] or []) if seg and seg[0]).strip()
        detected = str(data[2] or sl) if len(data) > 2 else sl
        return translated, detected

    def _fetch_google_chrome(self, text: str, sl: str) -> tuple[str, str]:
        r = self._session.get(
            self.GOOGLE_CHROME_URL,
            params={"client": "dict-chrome-ex", "sl": sl, "tl": self.target_lang, "q": text},
            timeout=6,
        )
        r.raise_for_status()
        data = r.json()
        if isinstance(data, list) and data:
            first = data[0]
            if isinstance(first, list) and len(first) >= 2:
                return str(first[0]).strip(), str(first[1])
            return str(first).strip(), sl
        return str(data).strip(), sl

    def _fetch_mymemory(self, text: str, sl: str) -> tuple[str, str]:
        # MyMemory não aceita "auto"; usa idioma provável se não foi especificado
        src = sl if (sl and sl != "auto") else ("ja" if _CJK_RE.search(text) else "en")
        tl = "pt-BR" if self.target_lang.lower().startswith("pt") else self.target_lang
        r = self._session.get(
            self.MYMEMORY_URL,
            params={"q": text, "langpair": f"{src}|{tl}"},
            timeout=8,
        )
        r.raise_for_status()
        data = r.json()
        translated = str((data.get("responseData") or {}).get("translatedText") or "").strip()
        # MyMemory às vezes retorna aviso "QUERY LENGTH LIMIT..." em vez de tradução
        if "QUERY LENGTH LIMIT" in translated.upper() or "MYMEMORY WARNING" in translated.upper():
            raise RuntimeError("Limite do MyMemory atingido")
        return translated, src

    def _fetch_with_fallback(self, text: str, sl: str, provider: str) -> tuple[str, str]:
        order = [provider] + [p for p in ("google", "google_chrome", "mymemory") if p != provider]
        last_err: Optional[Exception] = None
        for p in order:
            try:
                if p == "google":
                    return self._fetch_google_gtx(text, sl)
                if p == "google_chrome":
                    return self._fetch_google_chrome(text, sl)
                if p == "mymemory":
                    return self._fetch_mymemory(text, sl)
            except Exception as e:
                last_err = e
                log.debug("Provedor '%s' falhou (%s); tentando próximo", p, e)
        if last_err:
            raise last_err
        return text, sl

    def _effective_sl_for_line(self, line: OcrLine) -> str:
        sl = (self.source_lang or "auto").lower()
        if sl != "auto":
            return self.source_lang
        if line.has_kana:
            return "ja"
        if _HANGUL_RE.search(line.text):
            return "ko"
        if line.has_cjk:
            return "ja" if line.lang.startswith("ja") else "auto"
        return "auto"

    def translate_lines(self, lines: list[OcrLine], origin: tuple[int, int] = (0, 0)) -> list[TextBlock]:
        if not lines:
            return []
        ox, oy = origin
        prov = self.provider

        by_lang: dict[str, list[OcrLine]] = {}
        for line in lines:
            eff_sl = self._effective_sl_for_line(line)
            by_lang.setdefault(eff_sl, []).append(line)

        for eff_sl, group_lines in by_lang.items():
            missing: list[str] = []
            seen: set[str] = set()
            for l in group_lines:
                if self._get_cache(prov, eff_sl, l.text) is None and l.text not in seen:
                    missing.append(l.text)
                    seen.add(l.text)
            if not missing:
                continue

            if len(missing) == 1 or prov == "mymemory":
                # MyMemory é mais confiável item a item
                for src in missing:
                    try:
                        dst, det = self._fetch_with_fallback(src, eff_sl, prov)
                        if eff_sl == "auto" and det.lower().startswith(self.target_lang.lower()[:2]):
                            self._put_cache(prov, eff_sl, src, src)
                        else:
                            self._put_cache(prov, eff_sl, src, dst or src)
                    except Exception as e:
                        log.debug("Falha traduzindo texto: %s", e)
            else:
                joined = f"\n{_SEP_LINE}\n".join(missing)
                parts: Optional[list[str]] = None
                detected_batch = eff_sl
                try:
                    tr_all, detected_batch = self._fetch_with_fallback(joined, eff_sl, prov)
                    cand = [p.strip() for p in re.split(r"={2,}\s*SEP9482\s*={2,}", tr_all)]
                    if len(cand) == len(missing):
                        parts = cand
                except Exception as e:
                    log.debug("Falha no lote (%s); traduzindo individualmente", e)

                if parts is not None:
                    same_lang = (eff_sl == "auto" and detected_batch.lower().startswith(self.target_lang.lower()[:2]))
                    for src, dst in zip(missing, parts):
                        self._put_cache(prov, eff_sl, src, src if same_lang else (dst or src))
                else:
                    hint_sl = detected_batch if (eff_sl == "auto" and detected_batch and detected_batch != "auto") else eff_sl
                    for src in missing:
                        try:
                            dst, det = self._fetch_with_fallback(src, hint_sl, prov)
                            if det.lower().startswith(self.target_lang.lower()[:2]):
                                self._put_cache(prov, eff_sl, src, src)
                            else:
                                self._put_cache(prov, eff_sl, src, dst or src)
                        except Exception:
                            self._put_cache(prov, eff_sl, src, src)

        blocks: list[TextBlock] = []
        for line in lines:
            eff_sl = self._effective_sl_for_line(line)
            tr = self._get_cache(prov, eff_sl, line.text)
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
