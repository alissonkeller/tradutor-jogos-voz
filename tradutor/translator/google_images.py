"""Tradutor via Google Tradutor (aba Imagens) usando Playwright/Edge.

Executa o Playwright Sync API em uma thread dedicada com fila de requisições,
permitindo que ``translate_image(path)`` seja chamado de qualquer thread com
segurança.

Modo headless:
    Testado com Microsoft Edge (``channel="msedge"``) em ``headless=True`` com
    locale ``pt-BR``: o Google Tradutor (aba Imagens) funciona normalmente e
    traduz em ~1-2 segundos. Caso o modo headless falhe ao iniciar ou seja
    bloqueado (exceto CAPTCHA), há fallback automático para janela fora da tela
    (``--window-position=-32000,-32000``).
"""
from __future__ import annotations

import base64
import io
import logging
import os
import queue
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional
from urllib.parse import parse_qs, urlparse

from PIL import Image, ImageOps
from playwright.sync_api import (
    BrowserContext,
    Error as PlaywrightError,
    Page,
    Playwright,
    sync_playwright,
)

from .base import TranslationResult, Translator

log = logging.getLogger(__name__)

# Limites conservadores para upload rápido e estável no Google Tradutor Imagens
MAX_UPLOAD_BYTES = 8 * 1024 * 1024  # 8 MB
MAX_UPLOAD_DIM = 2560  # px no maior lado

_CONSENT_BUTTON_NAMES = (
    "Aceitar tudo",
    "Accept all",
    "Rejeitar tudo",
    "Reject all",
    "Concordo",
    "I agree",
)

_CLEAR_IMAGE_SELECTORS = (
    'button[aria-label*="Remover imagem" i]',
    'button[aria-label*="Limpar imagem" i]',
    'button[aria-label*="Remove image" i]',
    'button[aria-label*="Clear image" i]',
    'button[aria-label*="Delete image" i]',
    'button[aria-label*="Excluir imagem" i]',
)

_DOWNLOAD_BUTTON_SELECTORS = (
    'button[aria-label*="Baixar tradução" i]',
    'button[aria-label*="Download translation" i]',
    'button:has-text("Baixar tradução")',
    'button:has-text("Download translation")',
)

_IMAGE_TAB_SELECTORS = (
    'button[aria-label*="Tradução de imagens" i]',
    'button[aria-label*="Image translation" i]',
    'button:has-text("Imagens")',
    'button:has-text("Images")',
)

_FILE_INPUT_SELECTORS = (
    'input[type="file"][accept*="image"]',
    'input[type="file"]',
)

_NO_TEXT_MARKERS = (
    "falha ao detectar o texto",
    "não foi possível detectar",
    "nenhum texto encontrado",
    "nenhum texto detectado",
    "sem texto detectado",
    "failed to detect text",
    "couldn't detect text",
    "could not detect text",
    "can't detect text",
    "no text found",
    "no text detected",
)

_CAPTCHA_MARKERS = (
    "unusual traffic",
    "tráfego incomum",
    "não sou um robô",
    "i'm not a robot",
    "verify you are human",
    "confirme que você é humano",
    "recaptcha",
)

_STOP = object()


class TranslatorError(RuntimeError):
    """Erro geral de tradução de imagem."""


class CaptchaDetectedError(TranslatorError):
    """Levantado quando o Google exibe CAPTCHA ou verificação anti-robô."""


@dataclass
class _TranslateRequest:
    source_path: Path
    done: threading.Event = field(default_factory=threading.Event)
    result: Optional[TranslationResult] = None
    error: Optional[BaseException] = None


def _cfg_get(config: Any, name: str, default: Any) -> Any:
    if config is None:
        return default
    if isinstance(config, dict):
        return config.get(name, default)
    return getattr(config, name, default)


def _cfg_path(config: Any, name: str, default: str) -> Path:
    if config is not None and hasattr(config, "path") and callable(config.path):
        try:
            return Path(config.path(name))
        except Exception:
            pass
    raw = _cfg_get(config, name, default)
    p = Path(raw)
    return p if p.is_absolute() else p.resolve()


def _output_path_for(source: Path) -> Path:
    candidate = source.with_name(f"{source.stem}_pt.png")
    if candidate.resolve() == source.resolve():
        return source.with_name(f"{source.stem}_pt_traduzido.png")
    return candidate


def _prepare_upload_image(source: Path) -> tuple[Path, tuple[int, int], Optional[Path]]:
    """Garante que a imagem caiba nos limites de tamanho/dimensão do Google.

    Retorna ``(upload_path, (orig_w, orig_h), temp_path_to_delete_or_None)``.
    """
    with Image.open(source) as im:
        im = ImageOps.exif_transpose(im)
        orig_w, orig_h = im.size
        file_size = source.stat().st_size
        needs_resize = max(orig_w, orig_h) > MAX_UPLOAD_DIM
        needs_compress = file_size > MAX_UPLOAD_BYTES
        supported_ext = source.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp")

        if not needs_resize and not needs_compress and supported_ext:
            return source, (orig_w, orig_h), None

        work = im.copy()
        if needs_resize:
            work.thumbnail((MAX_UPLOAD_DIM, MAX_UPLOAD_DIM), Image.Resampling.LANCZOS)
            log.info(
                "Redimensionando imagem para envio: %dx%d -> %dx%d",
                orig_w,
                orig_h,
                work.width,
                work.height,
            )

        # Tenta PNG primeiro se não for grande demais; senão JPEG qualidade alta.
        fd, tmp_name = tempfile.mkstemp(prefix="tradutor_upload_", suffix=".png")
        os.close(fd)
        tmp_path = Path(tmp_name)
        work.save(tmp_path, format="PNG", optimize=True)

        if tmp_path.stat().st_size > MAX_UPLOAD_BYTES:
            tmp_jpg = tmp_path.with_suffix(".jpg")
            rgb = work.convert("RGB")
            for quality in (92, 85, 78, 70):
                rgb.save(tmp_jpg, format="JPEG", quality=quality, optimize=True)
                if tmp_jpg.stat().st_size <= MAX_UPLOAD_BYTES:
                    break
            tmp_path.unlink(missing_ok=True)
            tmp_path = tmp_jpg
            log.info(
                "Imagem comprimida para JPEG (%d bytes) antes do envio",
                tmp_path.stat().st_size,
            )

        return tmp_path, (orig_w, orig_h), tmp_path


def _save_translated_bytes(
    raw_bytes: bytes,
    orig_size: tuple[int, int],
    output_path: Path,
) -> Path:
    """Salva os bytes da imagem traduzida em PNG com as dimensões originais."""
    with Image.open(io.BytesIO(raw_bytes)) as im:
        if im.size != orig_size:
            log.info(
                "Reescalando imagem traduzida: %dx%d -> %dx%d",
                im.width,
                im.height,
                orig_size[0],
                orig_size[1],
            )
            im = im.resize(orig_size, Image.Resampling.LANCZOS)
        # Mantém RGB ou RGBA de forma limpa
        if im.mode not in ("RGB", "RGBA"):
            im = im.convert("RGBA" if "transparency" in im.info else "RGB")
        output_path.parent.mkdir(parents=True, exist_ok=True)
        im.save(output_path, format="PNG")
    return output_path


class GoogleImageTranslator(Translator):
    """Tradutor de imagens usando o Google Tradutor (aba Imagens) via Playwright."""

    provider_name = "google_images"

    def __init__(
        self,
        config: Any = None,
        *,
        source_lang: Optional[str] = None,
        target_lang: Optional[str] = None,
        browser_channel: Optional[str] = None,
        browser_headless: Optional[bool] = None,
        browser_profile_dir: Optional[str | Path] = None,
        translate_timeout: Optional[float] = None,
        offscreen_when_headed: bool = True,
    ) -> None:
        self.source_lang = str(
            source_lang if source_lang is not None else _cfg_get(config, "source_lang", "auto")
        )
        self.target_lang = str(
            target_lang if target_lang is not None else _cfg_get(config, "target_lang", "pt")
        )
        self.browser_channel = str(
            browser_channel
            if browser_channel is not None
            else _cfg_get(config, "browser_channel", "msedge")
        )
        self.browser_headless = bool(
            browser_headless
            if browser_headless is not None
            else _cfg_get(config, "browser_headless", True)
        )
        if browser_profile_dir is not None:
            p = Path(browser_profile_dir)
            self.browser_profile_dir = p if p.is_absolute() else p.resolve()
        else:
            self.browser_profile_dir = _cfg_path(
                config, "browser_profile_dir", "browser_profile"
            )
        self.translate_timeout = float(
            translate_timeout
            if translate_timeout is not None
            else _cfg_get(config, "translate_timeout", 45)
        )
        self._offscreen_when_headed = offscreen_when_headed
        self._using_headless = self.browser_headless
        # A SPA do Google Tradutor falha com "Falha ao detectar o texto" quando
        # reutiliza a página após clicar em "Remover imagem". Mantemos a página
        # aquecida para a 1ª tradução e marcamos como "suja" após cada envio.
        self._page_dirty = False

        self._queue: queue.Queue[Any] = queue.Queue()
        self._thread: Optional[threading.Thread] = None
        self._started = threading.Event()
        self._start_error: Optional[BaseException] = None
        self._state_lock = threading.Lock()
        self._closed = False

    # ------------------------------------------------------------------ #
    # API pública (segura para qualquer thread)
    # ------------------------------------------------------------------ #
    @property
    def target_url(self) -> str:
        return (
            f"https://translate.google.com/"
            f"?sl={self.source_lang}&tl={self.target_lang}&op=images"
        )

    def start(self) -> None:
        with self._state_lock:
            if self._closed:
                raise TranslatorError("O tradutor já foi encerrado.")
            if self._thread is not None and self._thread.is_alive():
                return
            self._started.clear()
            self._start_error = None
            self._thread = threading.Thread(
                target=self._worker_main,
                name="GoogleImageTranslator",
                daemon=True,
            )
            self._thread.start()

        wait_timeout = max(self.translate_timeout, 60.0)
        if not self._started.wait(timeout=wait_timeout):
            raise TranslatorError(
                f"Tempo esgotado ao inicializar o navegador ({wait_timeout:.0f}s)."
            )
        if self._start_error is not None:
            raise self._start_error

    def translate_image(self, path: Path) -> TranslationResult:
        src = Path(path).resolve()
        if not src.exists():
            raise FileNotFoundError(f"Imagem não encontrada: {src}")

        self.start()
        req = _TranslateRequest(source_path=src)
        self._queue.put(req)

        # Espera pelo worker; o timeout real por tradução é aplicado na thread do worker
        # (incluindo eventual tentativa de retry).
        req.done.wait()
        if req.error is not None:
            raise req.error
        assert req.result is not None
        return req.result

    def close(self) -> None:
        with self._state_lock:
            if self._closed:
                return
            self._closed = True
            thread = self._thread
        if thread is not None and thread.is_alive():
            self._queue.put(_STOP)
            thread.join(timeout=15.0)
            if thread.is_alive():
                log.warning("Thread do tradutor ainda estava encerrando após 15s.")

    def __enter__(self) -> "GoogleImageTranslator":
        self.start()
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()

    # ------------------------------------------------------------------ #
    # Thread dedicada (Playwright Sync API)
    # ------------------------------------------------------------------ #
    def _worker_main(self) -> None:
        pw: Optional[Playwright] = None
        ctx: Optional[BrowserContext] = None
        page: Optional[Page] = None
        try:
            pw = sync_playwright().start()
            ctx, page = self._init_browser_with_fallback(pw)
            self._started.set()
        except BaseException as exc:
            self._start_error = exc
            self._started.set()
            self._cleanup(pw, ctx)
            return

        try:
            while True:
                item = self._queue.get()
                if item is _STOP:
                    break
                assert isinstance(item, _TranslateRequest)
                try:
                    item.result = self._translate_with_retry(pw, ctx, page, item.source_path)
                except BaseException as exc:
                    item.error = exc
                finally:
                    item.done.set()
        finally:
            self._cleanup(pw, ctx)

    def _cleanup(
        self,
        pw: Optional[Playwright],
        ctx: Optional[BrowserContext],
    ) -> None:
        if ctx is not None:
            try:
                ctx.close()
            except Exception as exc:
                log.debug("Erro ao fechar contexto do navegador: %s", exc)
        if pw is not None:
            try:
                pw.stop()
            except Exception as exc:
                log.debug("Erro ao parar Playwright: %s", exc)

    def _launch_context(
        self,
        pw: Playwright,
        *,
        headless: bool,
    ) -> tuple[BrowserContext, Page]:
        self.browser_profile_dir.mkdir(parents=True, exist_ok=True)
        args = [
            "--disable-blink-features=AutomationControlled",
            "--no-first-run",
            "--no-default-browser-check",
        ]
        if not headless and self._offscreen_when_headed:
            args.append("--window-position=-32000,-32000")

        channel: Optional[str] = self.browser_channel or None
        try:
            ctx = pw.chromium.launch_persistent_context(
                user_data_dir=str(self.browser_profile_dir),
                channel=channel,
                headless=headless,
                locale="pt-BR",
                viewport={"width": 1280, "height": 900},
                args=args,
            )
        except PlaywrightError as exc:
            if channel:
                log.warning(
                    "Falha ao abrir canal '%s' (%s); tentando Chromium padrão do Playwright.",
                    channel,
                    exc,
                )
                ctx = pw.chromium.launch_persistent_context(
                    user_data_dir=str(self.browser_profile_dir),
                    headless=headless,
                    locale="pt-BR",
                    viewport={"width": 1280, "height": 900},
                    args=args,
                )
            else:
                raise

        ctx.set_default_timeout(min(self.translate_timeout, 30.0) * 1000)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        self._using_headless = headless
        return ctx, page

    def _init_browser_with_fallback(self, pw: Playwright) -> tuple[BrowserContext, Page]:
        ctx: Optional[BrowserContext] = None
        try:
            ctx, page = self._launch_context(pw, headless=self.browser_headless)
            self._open_images_page(page, force_reload=True)
            return ctx, page
        except CaptchaDetectedError:
            raise
        except Exception as exc:
            if not self.browser_headless:
                if ctx is not None:
                    try:
                        ctx.close()
                    except Exception:
                        pass
                raise
            log.warning(
                "Modo headless falhou (%s). Tentando fallback com janela fora da tela.",
                exc,
            )
            if ctx is not None:
                try:
                    ctx.close()
                except Exception:
                    pass
            ctx, page = self._launch_context(pw, headless=False)
            self._open_images_page(page, force_reload=True)
            return ctx, page

    # ------------------------------------------------------------------ #
    # Navegação, consentimento, CAPTCHA
    # ------------------------------------------------------------------ #
    def _check_captcha(self, page: Page) -> None:
        url_low = (page.url or "").lower()
        if "/sorry/" in url_low or "google.com/sorry" in url_low:
            raise CaptchaDetectedError(
                "CAPTCHA ou verificação anti-robô do Google detectada (página /sorry/). "
                "A operação foi interrompida."
            )
        try:
            has_captcha = page.evaluate(
                """(markers) => {
                    const url = location.href.toLowerCase();
                    if (url.includes('/sorry/')) return true;
                    const iframes = Array.from(document.querySelectorAll('iframe'));
                    if (iframes.some(f => /recaptcha|hcaptcha|captcha/i.test(f.src || ''))) {
                        return true;
                    }
                    const text = (document.body ? document.body.innerText : '').toLowerCase();
                    return markers.some(m => text.includes(m));
                }""",
                list(_CAPTCHA_MARKERS),
            )
        except PlaywrightError:
            return
        if has_captcha:
            raise CaptchaDetectedError(
                "CAPTCHA ou verificação anti-robô do Google detectada. "
                "A operação foi interrompida sem tentativa de contorno."
            )

    def _accept_cookies_if_present(self, page: Page) -> None:
        try:
            is_consent = "consent.google" in (page.url or "").lower()
            if not is_consent:
                # Verifica se há diálogo de consentimento visível
                is_consent = bool(
                    page.evaluate(
                        """() => {
                            const txt = (document.body ? document.body.innerText : '').toLowerCase();
                            return txt.includes('antes de continuar') || txt.includes('before you continue');
                        }"""
                    )
                )
            if not is_consent:
                return
            for name in _CONSENT_BUTTON_NAMES:
                btn = page.get_by_role("button", name=name)
                if btn.count() > 0 and btn.first.is_visible():
                    log.info("Fechando tela de consentimento de cookies: '%s'", name)
                    btn.first.click(timeout=5000)
                    page.wait_for_load_state("domcontentloaded", timeout=15000)
                    page.wait_for_timeout(1000)
                    return
        except PlaywrightError as exc:
            log.debug("Ignorando erro ao checar consentimento: %s", exc)

    def _url_matches_langs(self, url: str) -> bool:
        try:
            parsed = urlparse(url)
            if "translate.google" not in (parsed.netloc or "").lower():
                return False
            qs = parse_qs(parsed.query)
            sl = (qs.get("sl") or [None])[0]
            tl = (qs.get("tl") or [None])[0]
            return sl == self.source_lang and tl == self.target_lang
        except Exception:
            return False

    def _find_file_input(self, page: Page):
        for sel in _FILE_INPUT_SELECTORS:
            loc = page.locator(sel)
            if loc.count() > 0:
                return loc.first
        return None

    def _open_images_page(self, page: Page, *, force_reload: bool = False) -> None:
        if force_reload or not self._url_matches_langs(page.url):
            log.info("Abrindo %s", self.target_url)
            page.goto(
                self.target_url,
                wait_until="domcontentloaded",
                timeout=max(self.translate_timeout, 30.0) * 1000,
            )
            page.wait_for_timeout(800)

        self._check_captcha(page)
        self._accept_cookies_if_present(page)
        self._check_captcha(page)

        # Se houver uma imagem carregada da tradução anterior, o Google pode remover
        # temporariamente o <input type="file"> do DOM até clicarmos em "Remover imagem".
        self._clear_previous_image(page)

        # Garante que estamos na aba Imagens (URL pode mudar para op=translate após carregar)
        file_input = self._find_file_input(page)
        if file_input is None:
            for sel in _IMAGE_TAB_SELECTORS:
                loc = page.locator(sel)
                if loc.count() > 0 and loc.first.is_visible():
                    log.debug("Clicando na aba de imagens (%s)", sel)
                    loc.first.click(timeout=5000)
                    break

        page.locator(_FILE_INPUT_SELECTORS[0]).first.wait_for(
            state="attached",
            timeout=20000,
        )
        self._page_dirty = False

    def _clear_previous_image(self, page: Page) -> None:
        # Fecha qualquer diálogo/snackbar residual ("Ok") antes de clicar em remover
        try:
            ok_btn = page.get_by_role("button", name="Ok")
            if ok_btn.count() > 0 and ok_btn.first.is_visible():
                ok_btn.first.click(timeout=1500)
                page.wait_for_timeout(150)
        except PlaywrightError:
            pass
        for sel in _CLEAR_IMAGE_SELECTORS:
            loc = page.locator(sel)
            if loc.count() > 0 and loc.first.is_visible():
                try:
                    log.debug("Limpando imagem anterior (%s)", sel)
                    loc.first.click(timeout=3000)
                    page.wait_for_timeout(200)
                    break
                except PlaywrightError as exc:
                    log.debug("Falha ao clicar em %s: %s", sel, exc)

    def _current_blob_srcs(self, page: Page) -> set[str]:
        try:
            srcs = page.evaluate(
                """() => Array.from(document.querySelectorAll('img'))
                    .map(im => im.src || '')
                    .filter(s => s.startsWith('blob:'))"""
            )
            return set(srcs)
        except PlaywrightError:
            return set()

    # ------------------------------------------------------------------ #
    # Tradução e extração
    # ------------------------------------------------------------------ #
    def _translate_with_retry(
        self,
        pw: Playwright,
        ctx: BrowserContext,
        page: Page,
        source_path: Path,
    ) -> TranslationResult:
        last_exc: Optional[BaseException] = None
        for attempt in range(2):
            try:
                return self._do_translate(
                    page,
                    source_path,
                    force_reload=(attempt > 0),
                )
            except CaptchaDetectedError:
                raise
            except Exception as exc:
                last_exc = exc
                if attempt == 0:
                    log.warning(
                        "Falha na tradução (tentativa 1/2): %s. Recarregando e tentando novamente.",
                        exc,
                    )
                    try:
                        page.wait_for_timeout(800)
                    except PlaywrightError:
                        pass
                else:
                    log.error("Falha na tradução (tentativa 2/2): %s", exc)
        assert last_exc is not None
        if isinstance(last_exc, TranslatorError):
            raise last_exc
        raise TranslatorError(f"Não foi possível traduzir a imagem: {last_exc}") from last_exc

    def _do_translate(
        self,
        page: Page,
        source_path: Path,
        *,
        force_reload: bool = False,
    ) -> TranslationResult:
        t0 = time.monotonic()
        upload_path, orig_size, tmp_path = _prepare_upload_image(source_path)
        try:
            need_reload = force_reload or self._page_dirty
            self._open_images_page(page, force_reload=need_reload)
            prev_blobs = self._current_blob_srcs(page)

            file_input = self._find_file_input(page)
            if file_input is None:
                raise TranslatorError(
                    "Campo de envio de imagem não encontrado no Google Tradutor."
                )

            log.info("Enviando imagem: %s", source_path.name)
            self._page_dirty = True
            file_input.set_input_files(str(upload_path))

            state = self._wait_for_result(page, prev_blobs, t0)

            if state["status"] == "no_text":
                msg = state.get("message") or "Nenhum texto encontrado na imagem."
                log.info("Nenhum texto detectado em %s: %s", source_path.name, msg)
                # Fecha aviso/snackbar se estiver aberto
                try:
                    ok_btn = page.get_by_role("button", name="Ok")
                    if ok_btn.count() > 0 and ok_btn.first.is_visible():
                        ok_btn.first.click(timeout=1500)
                except PlaywrightError:
                    pass
                elapsed = time.monotonic() - t0
                return TranslationResult(
                    source_image=source_path,
                    translated_image=source_path,
                    text_original=None,
                    text_translated=f"Nenhum texto encontrado na imagem ({msg}).",
                    provider=self.provider_name,
                    elapsed=elapsed,
                )

            blob_url: str = state["blob_url"]
            text_original: Optional[str] = state.get("text_original") or None
            text_translated: Optional[str] = state.get("text_translated") or None

            raw_bytes = self._download_translated_bytes(page, blob_url)
            out_path = _output_path_for(source_path)
            _save_translated_bytes(raw_bytes, orig_size, out_path)

            elapsed = time.monotonic() - t0
            log.info(
                "Tradução concluída em %.2fs -> %s",
                elapsed,
                out_path.name,
            )
            return TranslationResult(
                source_image=source_path,
                translated_image=out_path,
                text_original=text_original,
                text_translated=text_translated,
                provider=self.provider_name,
                elapsed=elapsed,
            )
        finally:
            if tmp_path is not None:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass

    def _wait_for_result(
        self,
        page: Page,
        prev_blobs: set[str],
        t0: float,
    ) -> dict[str, Any]:
        deadline = t0 + self.translate_timeout
        prev_list = list(prev_blobs)
        no_text_markers = list(_NO_TEXT_MARKERS)

        while time.monotonic() < deadline:
            self._check_captcha(page)

            snap = page.evaluate(
                """({ prevBlobs, noTextMarkers }) => {
                    const alertEls = Array.from(
                        document.querySelectorAll('[role="alert"], [role="status"], [aria-live], [role="dialog"]')
                    );
                    const alertText = alertEls
                        .map(el => (el.innerText || '').trim())
                        .filter(Boolean)
                        .join(' \\n ')
                        .toLowerCase();
                    for (const m of noTextMarkers) {
                        if (alertText.includes(m)) {
                            return { status: 'no_text', message: m };
                        }
                    }

                    const btns = Array.from(document.querySelectorAll('button')).filter(b => b.offsetParent !== null);
                    const downloadReady = btns.some(b => {
                        if (b.disabled) return false;
                        const label = ((b.getAttribute('aria-label') || '') + ' ' + (b.innerText || '')).toLowerCase();
                        return label.includes('baixar tradução') || label.includes('download translation');
                    });

                    const blobImgs = Array.from(document.querySelectorAll('img')).filter(im => {
                        const s = im.src || '';
                        return s.startsWith('blob:') && !prevBlobs.includes(s);
                    }).map(im => {
                        const rect = im.getBoundingClientRect();
                        return {
                            src: im.src,
                            natW: im.naturalWidth,
                            natH: im.naturalHeight,
                            complete: im.complete,
                            visible: rect.width > 50 && rect.height > 50,
                            alt: (im.alt || '').trim(),
                        };
                    });

                    const visibleImgs = blobImgs.filter(i => i.visible && i.complete && i.natW > 0);
                    const hiddenImgs = blobImgs.filter(i => !i.visible);

                    if (downloadReady && visibleImgs.length > 0) {
                        const chosen = visibleImgs[visibleImgs.length - 1];
                        const origCandidate = hiddenImgs.find(i => i.src !== chosen.src && i.alt);
                        return {
                            status: 'ready',
                            blob_url: chosen.src,
                            natW: chosen.natW,
                            natH: chosen.natH,
                            text_translated: chosen.alt || null,
                            text_original: origCandidate ? origCandidate.alt : null,
                            count: blobImgs.length,
                        };
                    }

                    return { status: 'pending', count: blobImgs.length, downloadReady };
                }""",
                {"prevBlobs": prev_list, "noTextMarkers": no_text_markers},
            )

            status = snap.get("status")
            if status in ("no_text", "ready"):
                return snap

            page.wait_for_timeout(200)

        raise TranslatorError(
            f"Tempo esgotado ({self.translate_timeout:.0f}s) aguardando a tradução da imagem no Google Tradutor."
        )

    def _download_translated_bytes(self, page: Page, blob_url: str) -> bytes:
        # 1) Preferencial: baixar o blob diretamente via fetch() -> base64 (resolução original).
        try:
            data_url: str = page.evaluate(
                """async (url) => {
                    const resp = await fetch(url);
                    if (!resp.ok) throw new Error('HTTP ' + resp.status);
                    const blob = await resp.blob();
                    return await new Promise((resolve, reject) => {
                        const reader = new FileReader();
                        reader.onloadend = () => resolve(reader.result);
                        reader.onerror = () => reject(new Error('FileReader falhou'));
                        reader.readAsDataURL(blob);
                    });
                }""",
                blob_url,
            )
            if isinstance(data_url, str) and "," in data_url:
                _, b64 = data_url.split(",", 1)
                raw = base64.b64decode(b64)
                if raw:
                    return raw
        except Exception as exc:
            log.warning("Falha ao baixar blob diretamente (%s); tentando botão Baixar.", exc)

        # 2) Fallback: clicar no botão "Baixar tradução" e capturar o arquivo baixado.
        for sel in _DOWNLOAD_BUTTON_SELECTORS:
            loc = page.locator(sel)
            if loc.count() > 0 and loc.first.is_visible() and loc.first.is_enabled():
                try:
                    with page.expect_download(timeout=10000) as dl_info:
                        loc.first.click()
                    dl = dl_info.value
                    dl_path = dl.path()
                    if dl_path:
                        return Path(dl_path).read_bytes()
                except Exception as exc:
                    log.warning("Fallback via botão de download falhou (%s).", exc)
                    break

        # 3) Último fallback: screenshot do elemento <img> traduzido.
        log.warning("Usando fallback de screenshot do elemento <img> traduzido.")
        img_loc = page.locator(f'img[src="{blob_url}"]').first
        return img_loc.screenshot(type="png")
