# Histórico de Versões — Tradutor de Jogos por Voz

## v0.2.1 — 2026-12-26
- **Correção no atualizador em repositório privado**: agora lê automaticamente a credencial do Windows **Git Credential Manager** (`git credential fill`, modo não-interativo, somente em RAM) quando o `Tradutor.exe` roda fora do shell do Antigravity (onde `GH_TOKEN` não existe).
- **HUD**: adicionado o texto **"Buscar Atualizações"** ao lado do ícone de atualização no cabeçalho do painel de controle (`TaskbarWindow`).

## v0.2.0 — 2026-12-26
- **Atualizador automático via GitHub** (`tradutor/updater.py`): botão/ícone de buscar atualizações no painel da taskbar e no menu da bandeja, comparando a versão instalada com a do GitHub (`alissonkeller/tradutor-jogos-voz`).
- Baixa e instala a nova versão preservando `config.json`, `.venv/`, `models/`, `browser_profile/`, `captures/` e `logs/`, atualiza `requirements.txt` se houver mudanças e oferece reinicialização automática.
- **Versionamento visível no aplicativo**: exibição da versão (`v0.2.0`) no painel de controle, no tooltip/menu da bandeja e em `main.py --version`.
- Regra de incremento automático de versão a cada mudança registrada em `AGENTS.md`.

## v0.1.0 — 2026-12-26
- Versão inicial completa:
  - Comando de voz offline (Vosk pt-BR) + atalhos globais.
  - Tradução sob demanda via Google Tradutor (aba Imagens) com arquivos temporários e opção de salvar em `captures/`.
  - Tradução em tempo real **100% em RAM** (zero prints) com OCR nativo do Windows (`Windows.Media.Ocr`) e caixas de diálogo flutuantes *click-through*.
  - HUD escuro estilo gamer com `WDA_EXCLUDEFROMCAPTURE`, ícone na bandeja, ícone próprio na barra de tarefas (`TaskbarWindow`) e executável sem CMD (`Tradutor.exe`).
