# Tradutor de Jogos por Voz — Arquitetura e Contratos

Fluxo: **comando de voz ("traduzir") ou atalho** → **print da tela** → **Google Tradutor (aba Imagens) via navegador automatizado (Playwright/Edge)** → **imagem traduzida exibida no HUD sobreposto ao jogo**.

Decisões do usuário: Python 3.12 · origem auto-detectada → Português (BR) · Google Tradutor (Imagens) · palavra-chave offline (Vosk pt-BR) + atalho de teclado reserva.

## Ambiente
- Python: `d:\IA\Tradutor\.venv\Scripts\python.exe` (venv já criado; dependências em `requirements.txt`).
- NÃO rode `pip install` de pacotes fora de `requirements.txt` sem avisar o coordenador; se precisar, adicione ao `requirements.txt` e instale no venv.
- SO: Windows 10/11. Shell: PowerShell 5.1.

## Estrutura e donos

```
main.py                         [CORE]   ponto de entrada
config.json                     [CORE]   gerado com defaults se não existir
tradutor/__init__.py            [coord]
tradutor/events.py              [coord]  EventBus + nomes de eventos (CONTRATO — não alterar sem avisar)
tradutor/config.py              [CORE]   dataclass Config + load/save
tradutor/voice.py               [CORE]   Vosk offline, gramática restrita a palavras-chave
tradutor/hotkey.py              [CORE]   atalhos globais (lib `keyboard`)
tradutor/capture.py             [CORE]   print com `mss` (monitor ou janela em foco)
tradutor/app.py                 [CORE]   orquestrador (TradutorApp)
tradutor/hud/__init__.py        [HUD]    exporta `Hud`
tradutor/hud/*.py               [HUD]    overlay PySide6
tradutor/translator/base.py     [coord]  interface Translator + TranslationResult (CONTRATO)
tradutor/translator/__init__.py [INTEG]  exporta `create_translator(config)`
tradutor/translator/*.py        [INTEG]  implementação Google Tradutor via Playwright
```

Cada agente só edita os próprios arquivos. Mudança de contrato → avise o coordenador.

## Contratos

### EventBus (`tradutor/events.py`)
- `bus.subscribe(event, callback)` / `bus.publish(event, **payload)`.
- Callbacks rodam **na thread de quem publicou**. O HUD deve repassar para a thread do Qt (Signal/QueuedConnection).
- Eventos (constantes em `events.py`):
  | Evento | Payload | Quem publica |
  |---|---|---|
  | `STATUS` | `state: str` (`idle`,`listening`,`capturing`,`translating`,`done`,`error`), `message: str` | CORE |
  | `VOICE_HEARD` | `text: str` | CORE |
  | `CAPTURE_DONE` | `path: Path`, `bbox: tuple[int,int,int,int]` (left, top, width, height em px físicos) | CORE |
  | `TRANSLATION_DONE` | `result: TranslationResult`, `bbox` | CORE |
  | `ERROR` | `message: str` | qualquer |
  | `COMMAND` | `name: str` (`translate`,`toggle_hud`,`hide`,`show`,`repeat`,`quit`) | CORE (voz/atalho) e HUD (botões/tray) |
- CORE escuta `COMMAND` e executa `translate`/`repeat`/`quit`. HUD escuta `COMMAND` para `toggle_hud`/`hide`/`show`/`quit`.

### Translator (`tradutor/translator/base.py`)
- `start()` — prepara o navegador (pode demorar; chamado uma vez pelo CORE em thread de fundo).
- `translate_image(path: Path) -> TranslationResult` — bloqueante; pode ser chamado de **qualquer** thread (a implementação cuida da afinidade de thread do Playwright, ex.: thread dedicada + fila).
- `close()`.
- `TranslationResult`: `source_image`, `translated_image | None`, `text_original | None`, `text_translated | None`, `provider`, `elapsed`.

### HUD (`tradutor/hud`)
- `Hud(bus, config)` — construído na thread principal; cria o `QApplication` se não existir.
- `hud.run() -> int` — executa o loop Qt (bloqueia). Ao fechar publica/obedece `COMMAND quit`.
- Janelas do HUD devem usar `SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE=0x11)` para não aparecer nos prints.

### main.py (CORE)
```python
config = load_config(); bus = EventBus()
hud = Hud(bus, config)          # thread principal
app = TradutorApp(bus, config)  # threads de voz/atalho/tradução
app.start(); code = hud.run(); app.stop(); sys.exit(code)
```
Flags: `--no-voice`, `--no-hud` (modo console, útil p/ testes), `--once <imagem>` (traduz arquivo e sai).

## Observações
- Jogos em **tela cheia exclusiva** podem gerar print preto: recomendar modo "janela sem bordas".
- Prints salvos em `captures/` (limpar os antigos; manter os N últimos, config).
- Navegador: Edge instalado (`channel="msedge"`), perfil persistente em `browser_profile/`.
