"""Verificador e instalador de atualizações via GitHub."""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

import requests

from tradutor import __version__

log = logging.getLogger(__name__)

GITHUB_REPO = "alissonkeller/tradutor-jogos-voz"
GITHUB_BRANCH = "main"
PLUGIN_GH_CMD = Path.home() / ".gemini" / "config" / "plugins" / "github" / "skills" / "github" / "scripts" / "gh.cmd"

# Pastas e arquivos locais preservados durante a atualização
PRESERVE_TOP_LEVEL = {
    ".git",
    ".venv",
    "models",
    "browser_profile",
    "captures",
    "logs",
    "config.json",
}

_VERSION_RE = re.compile(r'__version__\s*=\s*["\']([^"\']+)["\']')


@dataclass
class UpdateInfo:
    current_version: str
    remote_version: Optional[str] = None
    has_update: bool = False
    ref: str = GITHUB_BRANCH
    source: str = "main"
    notes: str = ""
    auth_method: str = "public"  # "gh" | "token" | "public"
    error: Optional[str] = None


def parse_version(version: str) -> tuple[int, ...]:
    """Converte 'v0.2.1' em (0, 2, 1) para comparação."""
    clean = (version or "").strip().lstrip("vV")
    parts = [int(p) for p in re.findall(r"\d+", clean)]
    return tuple(parts) if parts else (0,)


def extract_version_from_code(text: str) -> Optional[str]:
    m = _VERSION_RE.search(text or "")
    return m.group(1).strip() if m else None


def find_gh_cli() -> Optional[str]:
    if PLUGIN_GH_CMD.is_file():
        return str(PLUGIN_GH_CMD)
    return shutil.which("gh")


def _file_sha256(path: Path) -> str:
    if not path.is_file():
        return ""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _gh_api_json(gh: str, endpoint: str) -> Optional[dict]:
    kwargs = {"capture_output": True, "timeout": 15}
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.run([gh, "api", endpoint], **kwargs)
    if proc.returncode != 0:
        return None
    out = proc.stdout.decode("utf-8", "replace").strip()
    return json.loads(out) if out else None


def _gh_api_download(gh: str, endpoint: str, dest: Path) -> bool:
    kwargs = {"capture_output": True, "timeout": 90}
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.run([gh, "api", endpoint], **kwargs)
    if proc.returncode != 0 or not proc.stdout:
        return False
    dest.write_bytes(proc.stdout)
    return True


def _find_git_cli() -> Optional[str]:
    found = shutil.which("git")
    if found:
        return found
    for candidate in (
        Path(r"C:\Program Files\Git\cmd\git.exe"),
        Path.home() / "AppData" / "Local" / "Programs" / "Git" / "cmd" / "git.exe",
    ):
        if candidate.is_file():
            return str(candidate)
    return None


def _get_git_credential_token() -> Optional[str]:
    """Obtém a credencial salva no Windows Git Credential Manager (somente em RAM, sem logar)."""
    git = _find_git_cli()
    if not git:
        return None
    env = os.environ.copy()
    env["GCM_INTERACTIVE"] = "never"
    env["GIT_TERMINAL_PROMPT"] = "0"
    kwargs: dict = {
        "input": "protocol=https\nhost=github.com\n\n",
        "capture_output": True,
        "text": True,
        "timeout": 8,
        "env": env,
    }
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run([git, "credential", "fill"], **kwargs)
        if proc.returncode != 0:
            return None
        for line in proc.stdout.splitlines():
            if line.startswith("password="):
                tok = line.split("=", 1)[1].strip()
                return tok or None
    except Exception as e:
        log.debug("Falha lendo Git Credential Manager: %s", e)
    return None


def _http_headers(token: Optional[str] = None) -> dict[str, str]:
    h = {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"TradutorJogosVoz/{__version__}",
    }
    if token:
        h["Authorization"] = f"Bearer {token}"
    return h


def _check_via_gh(gh: str, repo: str, branch: str, current_version: str) -> Optional[UpdateInfo]:
    try:
        content = _gh_api_json(gh, f"repos/{repo}/contents/tradutor/__init__.py?ref={branch}")
        remote_ver = None
        ref = branch
        source = "main"
        notes = ""
        if content and content.get("content"):
            raw = base64.b64decode(content["content"]).decode("utf-8", "replace")
            remote_ver = extract_version_from_code(raw)

        rel = _gh_api_json(gh, f"repos/{repo}/releases/latest")
        if rel and rel.get("tag_name"):
            tag_ver = str(rel["tag_name"]).lstrip("vV").strip()
            if not remote_ver or parse_version(tag_ver) > parse_version(remote_ver):
                remote_ver = tag_ver
                ref = str(rel["tag_name"])
                source = "release"
                notes = (rel.get("body") or "").strip()

        if not remote_ver:
            return None
        return UpdateInfo(
            current_version=current_version,
            remote_version=remote_ver,
            has_update=(parse_version(remote_ver) > parse_version(current_version)),
            ref=ref,
            source=source,
            notes=notes,
            auth_method="gh",
        )
    except Exception as e:
        log.debug("Falha checando atualização via gh: %s", e)
        return None


def _check_via_http(
    repo: str,
    branch: str,
    current_version: str,
    token: Optional[str],
    auth_method: Optional[str] = None,
) -> UpdateInfo:
    method = auth_method or ("token" if token else "public")
    headers = _http_headers(token)
    remote_ver = None
    ref = branch
    source = "main"
    notes = ""

    try:
        r = requests.get(
            f"https://api.github.com/repos/{repo}/contents/tradutor/__init__.py",
            params={"ref": branch},
            headers=headers,
            timeout=10,
        )
        if r.status_code in (401, 403, 404):
            return UpdateInfo(
                current_version=current_version,
                auth_method=method,
                error=(
                    "Não foi possível acessar o repositório privado no GitHub. "
                    "Verifique o login do GitHub (plugin/gh) ou defina GITHUB_TOKEN."
                ),
            )
        r.raise_for_status()
        data = r.json()
        if data.get("content"):
            raw = base64.b64decode(data["content"]).decode("utf-8", "replace")
            remote_ver = extract_version_from_code(raw)

        rel_r = requests.get(
            f"https://api.github.com/repos/{repo}/releases/latest",
            headers=headers,
            timeout=8,
        )
        if rel_r.status_code == 200:
            rel = rel_r.json()
            if rel.get("tag_name"):
                tag_ver = str(rel["tag_name"]).lstrip("vV").strip()
                if not remote_ver or parse_version(tag_ver) > parse_version(remote_ver):
                    remote_ver = tag_ver
                    ref = str(rel["tag_name"])
                    source = "release"
                    notes = (rel.get("body") or "").strip()

        if not remote_ver:
            return UpdateInfo(
                current_version=current_version,
                auth_method=method,
                error="Versão remota não encontrada em tradutor/__init__.py.",
            )
        return UpdateInfo(
            current_version=current_version,
            remote_version=remote_ver,
            has_update=(parse_version(remote_ver) > parse_version(current_version)),
            ref=ref,
            source=source,
            notes=notes,
            auth_method=method,
        )
    except requests.RequestException as e:
        return UpdateInfo(
            current_version=current_version,
            auth_method=method,
            error=f"Erro de conexão com o GitHub: {e}",
        )


def check_for_update(
    current_version: str = __version__,
    repo: str = GITHUB_REPO,
    branch: str = GITHUB_BRANCH,
) -> UpdateInfo:
    """Compara a versão instalada com a versão publicada no GitHub."""
    # 1) Token explícito de ambiente (se configurado)
    env_token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if env_token:
        info = _check_via_http(repo, branch, current_version, env_token, auth_method="token")
        if info.error is None:
            return info

    # 2) Windows Git Credential Manager (funciona fora do Antigravity no Tradutor.exe!)
    gcm_token = _get_git_credential_token()
    if gcm_token:
        info = _check_via_http(repo, branch, current_version, gcm_token, auth_method="gcm")
        if info.error is None:
            return info

    # 3) gh CLI (funciona com repositório privado quando autenticado)
    gh = find_gh_cli()
    if gh:
        info = _check_via_gh(gh, repo, branch, current_version)
        if info is not None:
            return info

    # 4) HTTPS público (funciona caso o repo seja público)
    return _check_via_http(repo, branch, current_version, None, auth_method="public")


def download_and_install_update(
    info: UpdateInfo,
    project_root: Path,
    repo: str = GITHUB_REPO,
    progress_cb: Optional[Callable[[str], None]] = None,
) -> tuple[bool, str]:
    """Baixa o zipball do GitHub e instala preservando arquivos/configs locais."""
    if getattr(sys, "frozen", False):
        import webbrowser

        url = f"https://github.com/{repo}/releases/latest"
        try:
            webbrowser.open(url)
        except Exception:
            pass
        return (
            False,
            f"Versão independente (standalone): abri a página de releases do GitHub para você baixar a v{info.remote_version} ({url}).",
        )

    def report(msg: str) -> None:
        log.info("Updater: %s", msg)
        if progress_cb:
            progress_cb(msg)

    tmp_root = Path(tempfile.gettempdir()) / "tradutor_update"
    try:
        if tmp_root.exists():
            shutil.rmtree(tmp_root, ignore_errors=True)
        tmp_root.mkdir(parents=True, exist_ok=True)
        zip_path = tmp_root / "update.zip"
        extract_dir = tmp_root / "extracted"

        report(f"Baixando v{info.remote_version} do GitHub…")
        endpoint = f"repos/{repo}/zipball/{info.ref}"
        downloaded = False
        if info.auth_method == "gh":
            gh = find_gh_cli()
            if gh:
                downloaded = _gh_api_download(gh, endpoint, zip_path)
        if not downloaded:
            if info.auth_method == "gcm":
                token = _get_git_credential_token()
            else:
                token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
            r = requests.get(
                f"https://api.github.com/{endpoint}",
                headers=_http_headers(token),
                stream=True,
                timeout=90,
            )
            r.raise_for_status()
            with open(zip_path, "wb") as f:
                for chunk in r.iter_content(chunk_size=65536):
                    if chunk:
                        f.write(chunk)

        report("Extraindo arquivos…")
        with zipfile.ZipFile(zip_path, "r") as zf:
            zf.extractall(extract_dir)

        roots = [p for p in extract_dir.iterdir() if p.is_dir()]
        if not roots:
            return False, "Pacote de atualização inválido (pasta raiz ausente)."
        src_root = roots[0]
        if not (src_root / "tradutor" / "__init__.py").is_file():
            return False, "Pacote de atualização incompleto (tradutor/__init__.py ausente)."

        old_req_hash = _file_sha256(project_root / "requirements.txt")
        report("Instalando nova versão…")

        skipped: list[str] = []
        for item in src_root.iterdir():
            if item.name in PRESERVE_TOP_LEVEL:
                continue
            dst = project_root / item.name
            if item.is_dir():
                for root_s, dirs, files in os.walk(item):
                    rel = Path(root_s).relative_to(src_root)
                    dirs[:] = [d for d in dirs if d != "__pycache__"]
                    target_dir = project_root / rel
                    target_dir.mkdir(parents=True, exist_ok=True)
                    for fname in files:
                        if fname.endswith((".pyc", ".pyo")):
                            continue
                        s_file = Path(root_s) / fname
                        d_file = target_dir / fname
                        try:
                            shutil.copy2(s_file, d_file)
                        except OSError as e:
                            skipped.append(f"{rel / fname} ({e})")
            else:
                try:
                    shutil.copy2(item, dst)
                except OSError as e:
                    skipped.append(f"{item.name} ({e})")

        new_req_hash = _file_sha256(project_root / "requirements.txt")
        if new_req_hash and new_req_hash != old_req_hash:
            report("Atualizando dependências Python…")
            venv_py = project_root / ".venv" / "Scripts" / "python.exe"
            py_exe = str(venv_py) if venv_py.is_file() else sys.executable
            kwargs = {"capture_output": True, "text": True, "timeout": 180}
            if sys.platform == "win32":
                kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            proc = subprocess.run([py_exe, "-m", "pip", "install", "-q", "-r", str(project_root / "requirements.txt")], **kwargs)
            if proc.returncode != 0:
                log.warning("pip install falhou na atualização: %s", proc.stderr)

        if skipped:
            log.warning("Arquivos ignorados (em uso): %s", ", ".join(skipped))
        return True, f"Atualizado para v{info.remote_version} com sucesso!"
    except Exception as e:
        log.exception("Falha ao baixar/instalar atualização")
        return False, f"Falha ao atualizar: {e}"
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)


def restart_app(project_root: Path) -> None:
    """Reinicia o aplicativo após a atualização."""
    if getattr(sys, "frozen", False):
        subprocess.Popen([sys.executable], cwd=str(project_root), close_fds=True)
        return
    exe = project_root / "Tradutor.exe"
    if exe.is_file():
        subprocess.Popen([str(exe)], cwd=str(project_root), close_fds=True)
        return
    pythonw = project_root / ".venv" / "Scripts" / "pythonw.exe"
    py = str(pythonw) if pythonw.is_file() else sys.executable
    subprocess.Popen([py, str(project_root / "main.py")], cwd=str(project_root), close_fds=True)
