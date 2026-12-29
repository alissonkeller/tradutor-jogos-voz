# Histórico de Versões — Tradutor de Jogos por Voz

## v0.5.0 — 2026-12-28
- **OCR muito mais preciso em legendas 3D e fontes estilizadas** (`tradutor/realtime_ocr.py`):
  - Novo modo **multi-passada** com `UnsharpMask` + **isolamento de texto brilhante** (remove texturas 3D de roupas, armaduras e sombras atrás da legenda) + consenso por qualidade de leitura (evita erros como `@llerun` e `ELIANÑE`).
  - Limpeza conservadora de ruídos de fonte em inglês (`Ñ`→`N`, `Ê`→`E` quando a linha é claramente inglesa e o motor `pt-BR` confunde textura de fundo com acento).
  - Nomes de personagens em **CAIXA ALTA** (ex.: `PRINCESS ELIANNE`) não são mais fundidos com a frase de diálogo logo abaixo.
- **Múltiplos provedores de tradução online** selecionáveis direto no painel (`"Tradutor:"` e `config.json` → `translation_provider`):
  - **Google Tradutor (GTX)** — padrão.
  - **Google Tradutor (Rápido / Alt)** — endpoint `clients5.google.com`.
  - **MyMemory** — provedor alternativo independente do Google (funciona sem chave em EN/JA/ES/KO/ZH → PT-BR).
  - Fallback automático se o provedor escolhido falhar momentaneamente.
- **"Buscar Atualizações" sem login no GitHub + auto-instalação no `.exe` standalone**:
  - Repositório público (sem nenhum segredo/token): qualquer computador checa, baixa e instala atualizações com **1 clique**, sem login nem conta no GitHub.
  - No modo standalone (`Tradutor.exe` empacotado), baixa `Tradutor-vX.Y.Z-windows.zip` da Release, troca os arquivos em segundo plano preservando `config.json`/`models`/`browser_profile`/`captures`/`logs` e **reabre o app automaticamente**.

## v0.4.1 — 2026-12-28
- **GitHub organizado e sem confusão**:
  - Removido o iniciador leve `Tradutor.exe` (que dependia de `.venv`) do código-fonte no GitHub para evitar erro ao baixar via `Code → Download ZIP`.
  - Mantida **apenas a Release mais atualizada** (`v0.4.1`), com a versão anterior (`v0.4.0`) removida.
  - `README.md` atualizado com aviso claro no topo apontando direto para o download de `Tradutor-v0.4.1-windows.zip` na aba Releases.
  - Mensagem de erro do `TradutorLauncher.cs` melhorada para orientar claramente quando o `.venv` não existe.
  - Regra salva em `AGENTS.md` para sempre manter apenas a última Release/tag no GitHub.

## v0.4.0 — 2026-12-28
- **Versão independente (standalone) compacta sem precisar de Python** (`build_standalone.py`):
  - Gera `dist\Tradutor\Tradutor.exe` + pacote compactado `releases\Tradutor-v0.4.0-windows.zip` publicado como asset da Release `v0.4.0` no GitHub (sem pesar o repositório git).
  - Removida a dependência de `numpy` em `capture.py` (substituída por `PIL.ImageChops`/`ImageStat`), economizando ~51 MB no pacote independente.
  - Excluídos módulos Qt não usados (`WebEngine`, `Quick`, `Qml`, `3D`, `Multimedia`, `Pdf`, etc.), reduzindo drasticamente o tamanho final.
  - Compatibilidade com execução empacotada (`sys.frozen` / `sys._MEIPASS`) em `config.py`, `hud/widgets.py` e `updater.py` (o atualizador no modo standalone abre a página de releases do GitHub).
- Projeto principal (`d:\IA\Tradutor`, `.venv`, `Tradutor.exe` leve) permanece 100% intacto.

## v0.3.0 — 2026-12-26
- **Seleção direta da área no tempo real** (`RegionSelectorOverlay`): removida a etapa intermediária de escolher monitor/aplicativo; ao ativar a tradução simultânea, abre direto um seletor translúcido cobrindo todos os monitores (com pílula de instruções centralizada no monitor principal).
- **Tradução na coordenada exata (`realtime_layout = "exact"`, novo padrão)**: cada caixa traduzida permanece exatamente no `(x, y, largura, altura)` da escrita original, reduzindo a fonte automaticamente (até `5.5 pt`) para caber sem vazar nem sobrepor outras falas. (Os modos `"cascade"` e `"unified"` também continuam disponíveis em `config.json`.)
- **OCR simultâneo corrigido e muito mais preciso** (`tradutor/realtime_ocr.py`):
  - Pré-processamento automático **escuro → claro** (upscale `2×` LANCZOS até `1600×1000` / `3×` em faixas pequenas + `invert` + `autocontrast` em fundos escuros).
  - Filtro estrito anti-alucinação CJK (`_is_genuine_cjk`), eliminando definitivamente a mistura de caracteres japoneses/romanos (`に`, `え`, `ⅲ`, `Ⅱ`, `封`, `炉`) sobre textos em inglês ou português.
  - Tradução separada por idioma com separador seguro (`===SEP9482===`) e filtro para não retraduzir textos que já estão em português.
- **Seletor rápido `"Idioma na tela:"` no painel** (`TaskbarWindow`): escolha entre `Automático`, `Inglês`, `Japonês`, `Espanhol`, `Coreano` ou `Chinês` com 1 clique, aplicado imediatamente no tempo real.
- Suporte a captura por região relativa à janela (`kind="region"` com `parent_hwnd` + `rel_bbox`) em `capture.py`.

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
