# Regras do Projeto — Tradutor de Jogos por Voz

## Publicação automática no GitHub
- Repositório remoto: `https://github.com/alissonkeller/tradutor-jogos-voz` (branch `main`, privado).
- **Toda atualização concluída e verificada neste projeto deve ser enviada ao GitHub automaticamente** (`git status`, `git add`, `git commit` com mensagem clara em português e `git push origin main`).
- Nunca commitar arquivos ignorados ou locais (`.venv/`, `models/`, `browser_profile/`, `captures/`, `logs/`, `*.part`, `*.log`, `*.tmp`, tokens/credenciais).
- Se o ícone (`tradutor/hud/assets/tradutor.ico`) ou o launcher (`launcher/TradutorLauncher.cs`) forem alterados, rode `build_exe.py` antes de commitar para manter `Tradutor.exe` sincronizado.
- Em qualquer push que exigir credencial do plugin GitHub, use o `gh` do plugin (`C:\Users\aliss\.gemini\config\plugins\github\skills\github\scripts\gh.cmd`) ou peça orientação se falhar.
