# Skyfall — Copiloto Visual, Secretária & Ações Seguras (Windows + LAN)

Copiloto visual sob demanda para Windows integrado ao ecossistema **Ollama (VLM local)** + **Gemini API (BYOK)** + **`macbot_server` / `home-hub`**.

## Recursos incluídos

- **Captura sob demanda (`skyfall/capture.py`):** captura 1 screenshot da tela ou janela em foco (`mss` + DPI awareness via Win32) com redimensionamento automático (ex.: `1280px` para Ollama local em GPU de 6 GB VRAM e até `1920px` para Gemini).
- **Privacidade (`skyfall/privacy.py`):** bloqueia captura automaticamente se o título ou processo da janela ativa estiver na *blocklist* (gerenciadores de senha, abas privadas, bancos).
- **Roteador Multimodal Híbrido (`skyfall/router.py`):**
  - `auto`: prioriza o **Ollama VLM local** (`qwen3-vl:2b` com `keep_alive: 0` para não disputar VRAM com o `qwen2.5:7b` na RTX 2060 6 GB) e escala automaticamente para o **Gemini API** quando há falha, pedido de análise fina (ex.: perspectiva/desenho) ou sinalização do modelo local.
  - `local`: força apenas Ollama local.
  - `cloud`: força Gemini API.
- **Modo Secretária (`skyfall/notes.py`):** salva o screenshot em `notes/assets/` e cria nota Markdown com frontmatter YAML (`created_at`, `source`, `provider`, `model`, `active_window`, `process_name`, `tags`, `screenshot`) pronta para `home-hub` ou Obsidian.
- **Ações Seguras no PC (`skyfall/actions.py`):**
  - **Nível 1 (Ferramentas seguras):** `copy_to_clipboard`, `open_url` (somente `http`/`https`), `open_path` (somente diretórios liberados em `SKYFALL_ALLOWED_OPEN_PATHS`).
  - **Nível 2 (Controle de UI via Win32 `SendInput`, opt-in):** `click`, `scroll`, `type_text`, `hotkey` com `SKYFALL_ALLOW_UI_ACTIONS=true` e modos `off | confirm | live` + parada de emergência (**`Esc` 2x** em até 1 segundo).
- **Ponte LAN (`skyfall/bridge.py`):** cliente WebSocket com token (`SKYFALL_SERVER_TOKEN`) para responder pedidos de screenshot / extração focada vindos do `macbot_server`.
- **Bandeja do Windows (`skyfall/tray.py`):** ícone na bandeja + atalho rápido (`Ctrl+Alt+S` para prompt/voz) + atalho direto de voz (`Ctrl+Alt+V`: 1º toque captura a tela e começa a gravar áudio; 2º toque envia áudio + screenshot).
- **Voz + Screenshot (`skyfall/audio.py`):** grava WAV 16 kHz mono e funciona de dois jeitos — via Faster-Whisper do servidor (`SKYFALL_STT_URL`, alimentando o Ollama local ou Gemini) **ou** enviando áudio + imagem direto para o Gemini multimodal (sem precisar de STT separado).

## Instalação rápida

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
copy .env.example .env
```

Edite o `.env` com o IP do seu servidor Ollama (`http://192.168.0.62:11434`), sua `SKYFALL_GEMINI_API_KEY` (opcional) e as pastas `SKYFALL_NOTES_DIR` / `SKYFALL_ASSETS_DIR`.

> **Guia completo do servidor:** veja [SERVER_SYNC.md](SERVER_SYNC.md) para configurar Samba/Syncthing com o `home-hub` (`~/data/home-hub/...`), Ollama na RTX 2060 6 GB e a ponte WebSocket com o `macbot_server`.

## Comandos principais

```powershell
# Checar ambiente, Ollama, janela em foco e pasta de notas
.\.venv\Scripts\python.exe -m skyfall.cli doctor

# Analisar a tela atual
.\.venv\Scripts\python.exe -m skyfall.cli ask "O que é esse erro?"

# Capturar e salvar nota Markdown + print na pasta da secretária
.\.venv\Scripts\python.exe -m skyfall.cli note "Anota esse código e cria tarefas"

# Capturar tela + gravar áudio (Enter para parar ou --seconds 5) e responder/anotar/agir
.\.venv\Scripts\python.exe -m skyfall.cli voice
.\.venv\Scripts\python.exe -m skyfall.cli voice --seconds 5 --save-note

# Iniciar na bandeja do Windows (Ctrl+Alt+S prompt | Ctrl+Alt+V voz+tela)
.\.venv\Scripts\python.exe -m skyfall.cli tray

# Rodar apenas o cliente WebSocket para o macbot_server
.\.venv\Scripts\python.exe -m skyfall.cli bridge-listen
```

## Testes

```powershell
.\.venv\Scripts\pytest.exe -v
```
