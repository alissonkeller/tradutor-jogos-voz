# Regras do Projeto — Tradutor de Jogos por Voz

## Versionamento obrigatório
- A fonte única de verdade da versão é `__version__` em `tradutor/__init__.py` (SemVer: `MAJOR.MINOR.PATCH`).
- **Toda mudança concluída neste projeto deve incrementar `__version__`** (`PATCH` para correções/ajustes pequenos, `MINOR` para novos recursos, `MAJOR` para mudanças grandes/incompatíveis) e registrar uma entrada curta no topo de `CHANGELOG.md`.

## Publicação automática no GitHub
- Repositório remoto: `https://github.com/alissonkeller/tradutor-jogos-voz` (branch `main`, privado).
- **Toda atualização concluída e verificada neste projeto deve ser enviada ao GitHub automaticamente** (`git status`, `git add`, `git commit` com mensagem clara em português citando a versão e `git push origin main`).
- Nunca commitar arquivos ignorados ou locais (`.venv/`, `models/`, `browser_profile/`, `captures/`, `logs/`, `*.part`, `*.log`, `*.tmp`, tokens/credenciais).
- Se o ícone (`tradutor/hud/assets/tradutor.ico`) ou o launcher (`launcher/TradutorLauncher.cs`) forem alterados, rode `build_exe.py` antes de commitar para manter `Tradutor.exe` sincronizado.
- Em qualquer push que exigir credencial do plugin GitHub, use o `gh` do plugin (`C:\Users\aliss\.gemini\config\plugins\github\skills\github\scripts\gh.cmd` via API Git/Contents quando necessário) ou peça orientação se falhar.
