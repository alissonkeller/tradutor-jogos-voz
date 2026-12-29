# Tradutor de Jogos por Voz

Tradutor para jogos no Windows com comando de voz offline (Vosk pt-BR), atalhos globais, executável sem janela de CMD e dois modos de tradução:

1. **Tradução sob demanda (Google Tradutor — Imagens)**: diga **"traduzir"** (ou aperte `Ctrl+Shift+T`). Captura a tela em arquivo temporário (apagado ao sair, a menos que você clique em **Salvar**) e exibe a imagem traduzida sobre o jogo.
2. **Tradução em tempo real (caixas flutuantes, zero prints)**: escolha um monitor ou janela de aplicativo. Roda **100% em RAM** com OCR nativo do Windows (`Windows.Media.Ocr`) e desenha caixas de diálogo flutuantes e *click-through* diretamente sobre o texto traduzido.

## Como rodar

### Opção 1 — Versão independente (sem precisar de Python)
Baixe **`Tradutor-v0.4.0-windows.zip`** na aba [Releases](https://github.com/alissonkeller/tradutor-jogos-voz/releases) do GitHub, extraia em qualquer pasta e abra **`Tradutor.exe`**.

Para gerar sua própria versão independente compacta:

```bat
.venv\Scripts\python.exe build_standalone.py
```

*(Gera `dist\Tradutor\` e `releases\Tradutor-vX.Y.Z-windows.zip` sem alterar o projeto principal.)*

### Opção 2 — A partir do código-fonte (com Python)
Dê duplo clique em **`Tradutor.exe`** (abre direto sem CMD e fica com ícone próprio na barra de tarefas e na bandeja do sistema).

Ou via linha de comando:

```bat
run.bat                 :: modo normal (HUD + voz + atalhos)
run.bat --no-voice      :: só atalhos
run.bat --no-hud        :: modo console (imprime eventos; Ctrl+C sai)
run.bat --once foto.png :: traduz um arquivo e sai
run.bat --debug         :: log detalhado
```

Para recompilar o ícone e o executável após alterações no launcher:

```bat
.venv\Scripts\python.exe build_exe.py
```

## Instalação do ambiente (do zero)

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe build_exe.py
```

- Na primeira execução, o modelo de voz offline (`vosk-model-small-pt-0.3`, ~32 MB) é baixado automaticamente para `models\`.
- O navegador usado pelo modo de tradução por imagem é o Microsoft Edge instalado no Windows (`channel="msedge"`).
- O OCR em tempo real usa os pacotes de idioma do Windows (`Windows.Media.Ocr`). Para japonês/inglês, certifique-se de ter os pacotes de reconhecimento correspondentes nas configurações do Windows.

## Comandos

| Voz | Atalho padrão | Ação |
|---|---|---|
| "traduzir" / "traduz" / "traduza" / "tradução" | `Ctrl+Shift+T` | captura temporária + tradução por imagem |
| "tempo real" | — | abre seletor de tela/app para caixas flutuantes |
| "parar tempo real" / "parar tradução" | — | encerra o modo tempo real |
| "salvar" | — | salva a última tradução em `captures/` |
| "esconder" / "esconde" | `Ctrl+Shift+H` | esconde/alterna o HUD |
| "mostrar" / "mostra" | `Ctrl+Shift+H` | mostra/alterna o HUD |
| "repetir" | `Ctrl+Shift+R` | reexibe a última tradução |
| "fechar tradutor" | — | encerra o app |

O reconhecimento usa uma gramática restrita a essas frases para evitar falsos positivos durante o jogo.

## Configuração (`config.json`)

Principais campos:

- `hotkey_translate`, `hotkey_toggle_hud`, `hotkey_repeat`, `hotkey_quit` — atalhos globais (`""` desativa).
- `voice_enabled`, `voice_keywords`, `voice_debounce_seconds`, `mic_device`.
- `capture_mode` (`"monitor"` ou `"foreground_window"`), `monitor_index`.
- `save_captures` (`false` por padrão = arquivos temporários apagados ao sair), `captures_dir`, `keep_captures`.
- `realtime_interval_seconds`, `realtime_diff_threshold`.
- `source_lang` (`"auto"`), `target_lang` (`"pt"`), `browser_channel` (`"msedge"`), `browser_headless`, `translate_timeout`.
- `hud_mode` (`"overlay"` ou `"panel"`), `hud_status_corner`, `hud_opacity`, `hud_auto_hide_seconds`, `hud_exclude_from_capture`.

## Dicas

- **Tela cheia exclusiva**: jogos em tela cheia exclusiva podem gerar captura preta. Prefira o modo **janela sem bordas (borderless)**.
- **Jogos como administrador**: se o jogo roda como administrador, execute o `Tradutor.exe` também como administrador para que os atalhos globais funcionem dentro dele.
- **Capturas privadas no HUD**: todas as janelas do HUD usam `WDA_EXCLUDEFROMCAPTURE` para não interferirem na própria captura/OCR.
