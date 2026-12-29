"""Verificador e instalador de atualizações via GitHub (sem login quando público).

- Modo código-fonte (dev): baixa o zipball de `main` e atualiza os arquivos preservando
  `.venv/`, `config.json`, `models/`, `browser_profile/`, `captures/` e `logs/`.
- Modo independente (standalone / PyInstaller): baixa o asset `Tradutor-vX.Y.Z-windows.zip`
  da última Release, prepara um script de troca automática em `%TEMP%`, fecha o app,
  substitui os arquivos preservando dados do usuário e reabre o novo `Tradutor.exe`.
"""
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
    source: str = "main"  # "release" | "main"
    asset_url: Optional[str] = None
    asset_name: Optional[str] = None
    notes: str = ""
    auth_method: str = "public"  # "public" | "token" | "gcm" | "gh"
    error: Optional[str] = None


def parse_version(version: str) -> tuple[int, ...]:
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


def _file_sha256(path: Path) -> str:
    if not path.is_file():
        return ""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _pick_windows_zip_asset(rel: dict) -> tuple[Optional[str], Optional[str]]:
    assets = rel.get("assets") or []
    for a in assets:
        name = str(a.get("name") or "")
        if name.lower().endswith(".zip") and "windows" in name.lower():
            return str(a.get("browser_download_url") or ""), name
    for a in assets:
        name = str(a.get("name") or "")
        if name.lower().endswith(".zip"):
            return str(a.get("browser_download_url") or ""), name
    return None, None


def _check_via_http(
    repo: str,
    branch: str,
    current_version: str,
    token: Optional[str],
    auth_method: str,
) -> UpdateInfo:
    headers = _http_headers(token)
    remote_ver = None
    ref = branch
    source = "main"
    notes = ""
    asset_url = None
    asset_name = None

    try:
        # 1) Sempre consulta a última Release primeiro (traz o .zip standalone!)
        rel_r = requests.get(
            f"https://api.github.com/repos/{repo}/releases/latest",
            headers=headers,
            timeout=10,
        )
        if rel_r.status_code == 200:
            rel = rel_r.json()
            if rel.get("tag_name"):
                remote_ver = str(rel["tag_name"]).lstrip("vV").strip()
                ref = str(rel["tag_name"])
                source = "release"
                notes = (rel.get("body") or "").strip()
                asset_url, asset_name = _pick_windows_zip_asset(rel)
        elif rel_r.status_code in (401, 403):
            return UpdateInfo(
                current_version=current_version,
                auth_method=auth_method,
                error="Não foi possível acessar as atualizações no GitHub (acesso negado).",
            )

        # 2) Em modo código-fonte (não frozen), também verifica tradutor/__init__.py em main
        if not getattr(sys, "frozen", False):
            r = requests.get(
                f"https://api.github.com/repos/{repo}/contents/tradutor/__init__.py",
                params={"ref": branch},
                headers=headers,
                timeout=10,
            )
            if r.status_code == 200:
                data = r.json()
                if data.get("content"):
                    raw = base64.b64decode(data["content"]).decode("utf-8", "replace")
                    main_ver = extract_version_from_code(raw)
                    if main_ver and (not remote_ver or parse_version(main_ver) > parse_version(remote_ver)):
                        remote_ver = main_ver
                        ref = branch
                        source = "main"
                        asset_url = None
                        asset_name = None
            elif r.status_code in (401, 403, 404) and not remote_ver:
                return UpdateInfo(
                    current_version=current_version,
                    auth_method=auth_method,
                    error="Não foi possível acessar o repositório no GitHub.",
                )

        if not remote_ver:
            return UpdateInfo(
                current_version=current_version,
                auth_method=auth_method,
                error="Nenhuma versão encontrada no GitHub.",
            )
        return UpdateInfo(
            current_version=current_version,
            remote_version=remote_ver,
            has_update=(parse_version(remote_ver) > parse_version(current_version)),
            ref=ref,
            source=source,
            asset_url=asset_url,
            asset_name=asset_name,
            notes=notes,
            auth_method=auth_method,
        )
    except requests.RequestException as e:
        return UpdateInfo(
            current_version=current_version,
            auth_method=auth_method,
            error=f"Erro de conexão com o GitHub: {e}",
        )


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
    kwargs = {"capture_output": True, "timeout": 120}
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.run([gh, "api", endpoint], **kwargs)
    if proc.returncode != 0 or not proc.stdout:
        return False
    dest.write_bytes(proc.stdout)
    return True


def _check_via_gh(gh: str, repo: str, branch: str, current_version: str) -> Optional[UpdateInfo]:
    try:
        remote_ver = None
        ref = branch
        source = "main"
        notes = ""
        asset_url = None
        asset_name = None

        rel = _gh_api_json(gh, f"repos/{repo}/releases/latest")
        if rel and rel.get("tag_name"):
            remote_ver = str(rel["tag_name"]).lstrip("vV").strip()
            ref = str(rel["tag_name"])
            source = "release"
            notes = (rel.get("body") or "").strip()
            asset_url, asset_name = _pick_windows_zip_asset(rel)

        if not getattr(sys, "frozen", False):
            content = _gh_api_json(gh, f"repos/{repo}/contents/tradutor/__init__.py?ref={branch}")
            if content and content.get("content"):
                raw = base64.b64decode(content["content"]).decode("utf-8", "replace")
                main_ver = extract_version_from_code(raw)
                if main_ver and (not remote_ver or parse_version(main_ver) > parse_version(remote_ver)):
                    remote_ver = main_ver
                    ref = branch
                    source = "main"
                    asset_url = None
                    asset_name = None

        if not remote_ver:
            return None
        return UpdateInfo(
            current_version=current_version,
            remote_version=remote_ver,
            has_update=(parse_version(remote_ver) > parse_version(current_version)),
            ref=ref,
            source=source,
            asset_url=asset_url,
            asset_name=asset_name,
            notes=notes,
            auth_method="gh",
        )
    except Exception as e:
        log.debug("Falha checando atualização via gh: %s", e)
        return None


def check_for_update(
    current_version: str = __version__,
    repo: str = GITHUB_REPO,
    branch: str = GITHUB_BRANCH,
) -> UpdateInfo:
    """Compara a versão instalada com o GitHub. Tenta acesso público direto primeiro (ZERO login!)."""
    # 1) Acesso público direto — não exige NENHUM login, token ou Git instalado!
    pub = _check_via_http(repo, branch, current_version, None, auth_method="public")
    if pub.error is None:
        return pub

    # 2) Fallbacks opcionais (caso o repositório seja privado ou rate-limitado)
    env_token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if env_token:
        info = _check_via_http(repo, branch, current_version, env_token, auth_method="token")
        if info.error is None:
            return info

    gcm_token = _get_git_credential_token()
    if gcm_token:
        info = _check_via_http(repo, branch, current_version, gcm_token, auth_method="gcm")
        if info.error is None:
            return info

    gh = find_gh_cli()
    if gh:
        info = _check_via_gh(gh, repo, branch, current_version)
        if info is not None:
            return info

    return pub


def _stream_download(url: str, dest: Path, headers: dict[str, str], progress_cb=None, label: str = "Baixando") -> None:
    with requests.get(url, headers=headers, stream=True, timeout=180, allow_redirects=True) as r:
        r.raise_for_status()
        total = int(r.headers.get("content-length") or 0)
        done = 0
        last_pct = -5
        with open(dest, "wb") as f:
            for chunk in r.iter_content(chunk_size=131072):
                if not chunk:
                    continue
                f.write(chunk)
                done += len(chunk)
                if progress_cb and total > 0:
                    pct = int(done * 100 / total)
                    if pct >= last_pct + 5 or pct == 100:
                        last_pct = pct
                        progress_cb(f"{label} ({pct}%)…")


def _spawn_standalone_swap(src_root: Path, target_dir: Path, tmp_root: Path) -> None:
    """Cria script desacoplado que espera o exe fechar, copia os novos arquivos e reabre."""
    pid = os.getpid()
    ps_script = tmp_root / "apply_update.ps1"
    exe_path = target_dir / "Tradutor.exe"
    script_body = f"""
$ErrorActionPreference = 'SilentlyContinue'
$oldPid = {pid}
for ($i = 0; $i -lt 40; $i++) {{
    if (-not (Get-Process -Id $oldPid -ErrorAction SilentlyContinue)) {{ break }}
    Start-Sleep -Milliseconds 250
}}
Start-Sleep -Milliseconds 400
$src = '{str(src_root).replace("'", "''")}'
$dst = '{str(target_dir).replace("'", "''")}'
$preserve = @('.git', '.venv', 'models', 'browser_profile', 'captures', 'logs', 'config.json')
Get-ChildItem -LiteralPath $src -Force | ForEach-Object {{
    if ($preserve -contains $_.Name) {{ return }}
    $target = Join-Path $dst $_.Name
    if ($_.PSIsContainer) {{
        Copy-Item -LiteralPath $_.FullName -Destination $dst -Recurse -Force
    }} else {{
        Copy-Item -LiteralPath $_.FullName -Destination $target -Force
    }}
}}
$exe = '{str(exe_path).replace("'", "''")}'
if (Test-Path -LiteralPath $exe) {{
    Start-Process -FilePath $exe -WorkingDirectory $dst
}}
Start-Sleep -Seconds 1
Remove-Item -LiteralPath '{str(tmp_root).replace("'", "''")}' -Recurse -Force
"""
    ps_script.write_text(script_body, encoding="utf-8")
    flags = 0
    if sys.platform == "win32":
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
    subprocess.Popen(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps_script)],
        close_fds=True,
        creationflags=flags,
    )


def download_and_install_update(
    info: UpdateInfo,
    project_root: Path,
    repo: str = GITHUB_REPO,
    progress_cb: Optional[Callable[[str], None]] = None,
) -> tuple[bool, str, bool]:
    """Baixa e instala a atualização.

    Retorna ``(ok, mensagem, auto_restarting)``.
    Se ``auto_restarting=True``, o chamador deve encerrar o app imediatamente para
    o script concluir a troca de arquivos e reabrir o novo executável.
    """
    def report(msg: str) -> None:
        log.info("Updater: %s", msg)
        if progress_cb:
            progress_cb(msg)

    tmp_root = Path(tempfile.gettempdir()) / "tradutor_update"
    is_frozen = getattr(sys, "frozen", False)
    keep_tmp = False
    try:
        if tmp_root.exists():
            shutil.rmtree(tmp_root, ignore_errors=True)
        tmp_root.mkdir(parents=True, exist_ok=True)
        zip_path = tmp_root / "update.zip"
        extract_dir = tmp_root / "extracted"

        token = None
        if info.auth_method == "gcm":
            token = _get_git_credential_token()
        elif info.auth_method == "token":
            token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")

        if is_frozen:
            if not info.asset_url:
                return False, f"A Release v{info.remote_version} não possui arquivo .zip para Windows.", False
            report(f"Baixando v{info.remote_version}…")
            headers = {"User-Agent": f"TradutorJogosVoz/{__version__}"}
            if token:
                headers["Authorization"] = f"Bearer {token}"
            _stream_download(info.asset_url, zip_path, headers, progress_cb=report, label=f"Baixando v{info.remote_version}")

            report("Extraindo atualização…")
            with zipfile.ZipFile(zip_path, "r") as zf:
                zf.extractall(extract_dir)

            # Suporta zip com pasta raiz Tradutor/ ou arquivos soltos
            src_root = extract_dir / "Tradutor"
            if not (src_root / "Tradutor.exe").is_file():
                candidates = [p for p in extract_dir.iterdir() if p.is_dir() and (p / "Tradutor.exe").is_file()]
                if candidates:
                    src_root = candidates[0]
                elif (extract_dir / "Tradutor.exe").is_file():
                    src_root = extract_dir
                else:
                    return False, "Pacote de atualização inválido (Tradutor.exe ausente).", False

            report("Aplicando atualização e reiniciando…")
            _spawn_standalone_swap(src_root, project_root, tmp_root)
            keep_tmp = True  # o script de troca apaga tmp_root ao terminar
            return True, f"Atualização para v{info.remote_version} pronta! Reiniciando…", True

        # --- Modo código-fonte (dev) ---
        report(f"Baixando v{info.remote_version} do GitHub…")
        endpoint = f"repos/{repo}/zipball/{info.ref}"
        downloaded = False
        if info.auth_method == "gh":
            gh = find_gh_cli()
            if gh:
                downloaded = _gh_api_download(gh, endpoint, zip_path)
        if not downloaded:
            _stream_download(
                f"https://api.github.com/{endpoint}",
                zip_path,
                _http_headers(token),
                progress_cb=report,
                label=f"Baixando v{info.remote_version}",
            )

        report("Extraindo arquivos…")
        with zipfile.ZipFile(zip_path, "r") as zf:
            zf.extractall(extract_dir)

        roots = [p for p in extract_dir.iterdir() if p.is_dir()]
        if not roots:
            return False, "Pacote de atualização inválido (pasta raiz ausente).", False
        src_root = roots[0]
        if not (src_root / "tradutor" / "__init__.py").is_file():
            return False, "Pacote de atualização incompleto (tradutor/__init__.py ausente).", False

        old_req_hash = _file_sha256(project_root / "requirements.txt")
        report("Instalando nova versão…")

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
                        try:
                            shutil.copy2(Path(root_s) / fname, target_dir / fname)
                        except OSError as e:
                            log.warning("Arquivo em uso ignorado: %s (%s)", rel / fname, e)
            else:
                try:
                    shutil.copy2(item, dst)
                except OSError as e:
                    log.warning("Arquivo em uso ignorado: %s (%s)", item.name, e)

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

        return True, f"Atualizado para v{info.remote_version} com sucesso!", False
    except Exception as e:
        log.exception("Falha ao baixar/instalar atualização")
        return False, f"Falha ao atualizar: {e}", False
    finally:
        if not keep_tmp:
            shutil.rmtree(tmp_root, ignore_errors=True)


def restart_app(project_root: Path) -> None:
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
