"""Gera a versão independente (standalone) mais compacta possível via PyInstaller.

Não altera o projeto de desenvolvimento (main.py / .venv / Tradutor.exe launcher).
Saída:
  - dist/Tradutor/Tradutor.exe   (pasta portátil pronta para rodar sem Python)
  - releases/Tradutor-vX.Y.Z-windows.zip  (pacote compactado para distribuição/GitHub Release)
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BUILD_DIR = ROOT / "build" / "standalone"
DIST_DIR = ROOT / "dist"
OUT_APP_DIR = DIST_DIR / "Tradutor"
RELEASES_DIR = ROOT / "releases"
ICON_PATH = ROOT / "tradutor" / "hud" / "assets" / "tradutor.ico"

# Módulos pesados não utilizados pelo aplicativo
EXCLUDES = [
    "numpy",
    "scipy",
    "pandas",
    "matplotlib",
    "cv2",
    "IPython",
    "jupyter",
    "tkinter",
    "unittest",
    "pydoc",
    "test",
    "tests",
    "doctest",
    "xmlrpc",
    "setuptools",
    "pkg_resources",
    "pip",
    "wheel",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineQuick",
    "PySide6.QtQuick",
    "PySide6.QtQuickWidgets",
    "PySide6.QtQuickControls2",
    "PySide6.QtQuick3D",
    "PySide6.QtQml",
    "PySide6.QtQmlModels",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DRender",
    "PySide6.Qt3DInput",
    "PySide6.Qt3DLogic",
    "PySide6.Qt3DAnimation",
    "PySide6.Qt3DExtras",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "PySide6.QtSql",
    "PySide6.QtNetwork",
    "PySide6.QtOpenGL",
    "PySide6.QtOpenGLWidgets",
    "PySide6.QtSvg",
    "PySide6.QtSvgWidgets",
    "PySide6.QtTest",
    "PySide6.QtDesigner",
    "PySide6.QtCharts",
    "PySide6.QtDataVisualization",
    "PySide6.QtGraphs",
    "PySide6.QtPositioning",
    "PySide6.QtLocation",
    "PySide6.QtSensors",
    "PySide6.QtBluetooth",
    "PySide6.QtNfc",
    "PySide6.QtSerialPort",
    "PySide6.QtSerialBus",
    "PySide6.QtRemoteObjects",
    "PySide6.QtScxml",
    "PySide6.QtStateMachine",
    "PySide6.QtTextToSpeech",
    "PySide6.QtUiTools",
    "PySide6.QtWebChannel",
    "PySide6.QtWebSockets",
    "PySide6.QtXml",
    "PySide6.QtConcurrent",
    "PySide6.QtDBus",
    "PySide6.QtHelp",
    "PySide6.QtPrintSupport",
    "PySide6.QtSpatialAudio",
    "PySide6.QtHttpServer",
]

# Coletas obrigatórias de dados/DLLs nativas
COLLECT_DATA = [
    "playwright",
    "vosk",
    "_sounddevice_data",
]
COLLECT_BINARIES = [
    "vosk",
    "_sounddevice_data",
]
HIDDEN_IMPORTS = [
    "tradutor.app",
    "tradutor.capture",
    "tradutor.config",
    "tradutor.events",
    "tradutor.hotkey",
    "tradutor.voice",
    "tradutor.realtime_ocr",
    "tradutor.updater",
    "tradutor.hud",
    "tradutor.hud.hud",
    "tradutor.hud.widgets",
    "tradutor.hud.winutil",
    "tradutor.translator",
    "tradutor.translator.base",
    "tradutor.translator.google_images",
    "winrt.windows.foundation",
    "winrt.windows.foundation.collections",
    "winrt.windows.globalization",
    "winrt.windows.graphics.imaging",
    "winrt.windows.media.ocr",
    "winrt.windows.storage.streams",
    "sounddevice",
    "keyboard",
    "mss",
    "mss.windows",
    "PIL.Image",
    "PIL.ImageChops",
    "PIL.ImageOps",
    "PIL.ImageStat",
]


def _get_version() -> str:
    sys.path.insert(0, str(ROOT))
    from tradutor import __version__

    return __version__


def _dir_size_mb(path: Path) -> float:
    total = sum(f.stat().st_size for f in path.rglob("*") if f.is_file())
    return total / (1024 * 1024)


def prune_bundle(app_dir: Path) -> None:
    """Remove arquivos supérfluos (traduções Qt não usadas, OpenGL por software, etc.)."""
    internal = app_dir / "_internal"
    if not internal.is_dir():
        return

    removed_bytes = 0

    def drop(p: Path) -> None:
        nonlocal removed_bytes
        if not p.exists():
            return
        if p.is_file():
            removed_bytes += p.stat().st_size
            p.unlink(missing_ok=True)
        elif p.is_dir():
            removed_bytes += sum(f.stat().st_size for f in p.rglob("*") if f.is_file())
            shutil.rmtree(p, ignore_errors=True)

    # Traduções Qt (mantém vazio ou só pt_BR se existir)
    for trans in internal.rglob("translations"):
        if "PySide6" in str(trans):
            drop(trans)

    # DLLs e plugins Qt desnecessários para QPainter/QWidget
    unused_globs = [
        "**/opengl32sw.dll",
        "**/Qt6OpenGL*.dll",
        "**/Qt6Qml*.dll",
        "**/Qt6Quick*.dll",
        "**/Qt6Pdf*.dll",
        "**/Qt6Svg*.dll",
        "**/Qt6Network*.dll",
        "**/Qt6VirtualKeyboard*.dll",
        "**/plugins/imageformats/qsvg*.dll",
        "**/plugins/imageformats/qtiff*.dll",
        "**/plugins/imageformats/qtga*.dll",
        "**/plugins/imageformats/qwbmp*.dll",
        "**/plugins/imageformats/qwebp*.dll",
        "**/plugins/imageformats/qgif*.dll",
        "**/plugins/iconengines",
        "**/plugins/generic",
        "**/plugins/networkinformation",
        "**/plugins/tls",
        "**/plugins/styles",
        "**/plugins/platforminputcontexts",
        "**/playwright/driver/package/.local-browsers",
        "**/playwright/**/*.map",
        "**/playwright/**/*.d.ts",
        "**/playwright/**/*.md",
    ]
    for pattern in unused_globs:
        for hit in internal.glob(pattern):
            # Mantém qmodernwindowsstyle apenas se precisar; Qt6Widgets já embute estilo Fusion/Windows básico
            drop(hit)

    print(f"Limpeza concluída: -{removed_bytes / (1024 * 1024):.1f} MB removidos")


def make_zip(app_dir: Path, version: str) -> Path:
    RELEASES_DIR.mkdir(parents=True, exist_ok=True)
    zip_path = RELEASES_DIR / f"Tradutor-v{version}-windows.zip"
    if zip_path.exists():
        zip_path.unlink()
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for f in sorted(app_dir.rglob("*")):
            if f.is_file():
                arcname = Path("Tradutor") / f.relative_to(app_dir)
                zf.write(f, arcname)
    return zip_path


def main() -> int:
    version = _get_version()
    print(f"=== Empacotando Tradutor de Jogos v{version} (standalone compacto) ===")

    # Limpa build anterior
    if BUILD_DIR.exists():
        shutil.rmtree(BUILD_DIR, ignore_errors=True)
    if OUT_APP_DIR.exists():
        shutil.rmtree(OUT_APP_DIR, ignore_errors=True)

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onedir",
        "--noconsole",
        "--name", "Tradutor",
        "--icon", str(ICON_PATH),
        "--distpath", str(DIST_DIR),
        "--workpath", str(BUILD_DIR),
        "--specpath", str(BUILD_DIR),
        "--add-data", f"{ICON_PATH};tradutor/hud/assets",
    ]
    for mod in COLLECT_DATA:
        cmd.extend(["--collect-data", mod])
    for mod in COLLECT_BINARIES:
        cmd.extend(["--collect-binaries", mod])
    for mod in HIDDEN_IMPORTS:
        cmd.extend(["--hidden-import", mod])
    for mod in EXCLUDES:
        cmd.extend(["--exclude-module", mod])
    cmd.append(str(ROOT / "main.py"))

    proc = subprocess.run(cmd, cwd=str(ROOT))
    if proc.returncode != 0:
        raise RuntimeError(f"PyInstaller falhou (exit {proc.returncode})")

    # Copia README e config.json padrão (opcional: o app também cria config.json sozinho)
    for extra in ("README.md", "CHANGELOG.md"):
        src = ROOT / extra
        if src.is_file():
            shutil.copy2(src, OUT_APP_DIR / extra)

    prune_bundle(OUT_APP_DIR)
    folder_mb = _dir_size_mb(OUT_APP_DIR)
    print(f"Pasta standalone: {OUT_APP_DIR} ({folder_mb:.1f} MB)")

    zip_path = make_zip(OUT_APP_DIR, version)
    zip_mb = zip_path.stat().st_size / (1024 * 1024)
    print(f"ZIP compacto: {zip_path} ({zip_mb:.1f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
