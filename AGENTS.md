# Regras do Projeto — Tradutor de Jogos por Voz

## Versionamento obrigatório
- A fonte única de verdade da versão é `__version__` em `tradutor/__init__.py` (SemVer: `MAJOR.MINOR.PATCH`).
- **Toda mudança concluída neste projeto deve incrementar `__version__`** (`PATCH` para correções/ajustes pequenos, `MINOR` para novos recursos, `MAJOR` para mudanças grandes/incompatíveis) e registrar uma entrada curta no topo de `CHANGELOG.md`.

## Zona de testes
- Ao trabalhar em uma pasta de teste isolada (`d:\IA\Tradutor_Teste` via `git worktree`), **só envie ao GitHub quando o usuário pedir para lançar**.
- **Sempre que lançar no GitHub**, faça merge para `main`, remova primeiro as junções NTFS (`.venv`, `models`, `browser_profile`) sem apagar os alvos originais, remova o worktree `d:\IA\Tradutor_Teste` (`git worktree remove` + `git worktree prune`) e apague a branch de teste já integrada.

## Publicação automática no GitHub
- Repositório remoto: `https://github.com/alissonkeller/tradutor-jogos-voz` (branch `main`, público para atualizações sem login).
- **Toda atualização concluída e verificada neste projeto deve ser enviada ao GitHub automaticamente** (`git status`, `git add`, `git commit` com mensagem clara em português citando a versão e `git push origin main`).
- Nunca commitar arquivos ignorados ou locais (`.venv/`, `models/`, `browser_profile/`, `captures/`, `logs/`, `build/`, `dist/`, `releases/`, `*.part`, `*.log`, `*.tmp`, `/Tradutor.exe`, tokens/credenciais).
- **Manter apenas a versão mais atualizada no GitHub**: ao publicar uma nova Release (`vX.Y.Z`) com o pacote standalone (`Tradutor-vX.Y.Z-windows.zip`), **apague as Releases e tags anteriores** para não deixar versões antigas acumuladas.
- Se o ícone (`tradutor/hud/assets/tradutor.ico`) ou o launcher (`launcher/TradutorLauncher.cs`) forem alterados, rode `build_exe.py` localmente para manter `Tradutor.exe` sincronizado.
- Em qualquer push que exigir credencial do plugin GitHub, use o `gh` do plugin (`C:\Users\aliss\.gemini\config\plugins\github\skills\github\scripts\gh.cmd` via API Git/Contents quando necessário) ou peça orientação se falhar.
