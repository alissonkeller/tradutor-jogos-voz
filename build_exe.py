"""Gera tradutor.ico (multi-resolução) e compila Tradutor.exe sem janela de CMD."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ICO_PATH = ROOT / "tradutor" / "hud" / "assets" / "tradutor.ico"
CS_PATH = ROOT / "launcher" / "TradutorLauncher.cs"
EXE_PATH = ROOT / "Tradutor.exe"
CSC_CANDIDATES = [
    Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"),
    Path(r"C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe"),
]


def generate_icon() -> Path:
    from PySide6.QtWidgets import QApplication
    from tradutor.hud.widgets import save_app_icon_ico

    _app = QApplication.instance() or QApplication(sys.argv[:1])
    path = save_app_icon_ico(ICO_PATH)
    print(f"Ícone gerado: {path} ({path.stat().st_size} bytes)")
    return path


def compile_exe(ico_path: Path) -> Path:
    csc = next((p for p in CSC_CANDIDATES if p.is_file()), None)
    if csc is None:
        raise RuntimeError("Compilador csc.exe do .NET Framework não encontrado.")
    cmd = [
        str(csc),
        "/nologo",
        "/target:winexe",
        "/optimize+",
        f"/out:{EXE_PATH}",
        f"/win32icon:{ico_path}",
        "/r:System.Windows.Forms.dll",
        str(CS_PATH),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"Falha ao compilar:\n{proc.stdout}\n{proc.stderr}")
    print(f"Executável gerado: {EXE_PATH} ({EXE_PATH.stat().st_size} bytes)")
    return EXE_PATH


def main() -> int:
    ico = generate_icon()
    compile_exe(ico)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
