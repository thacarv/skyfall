# Sincronização e Integração com o Servidor Ubuntu (`home-hub` + `macbot_server`)

Este guia mostra como conectar o **Skyfall** no Windows ao servidor Ubuntu na rede local (`192.168.0.62`) para:
1. Usar o **Ollama (`qwen3-vl:2b`)** sem estourar os **6 GB de VRAM** da RTX 2060.
2. Salvar notas e prints direto na estrutura do `home-hub`:
   - Notas do copiloto: `~/data/home-hub/notes/screen-copilot`
   - Notas manuais: `~/data/home-hub/notes/manual`
   - Screenshots: `~/data/home-hub/assets/screenshots`
3. (Opcional) Conectar a ponte WebSocket com o `macbot_server`.

---

## 1. Configurar o Ollama no servidor Ubuntu (`192.168.0.62`)

1. Baixe o modelo multimodal compacto:
   ```bash
   ollama pull qwen3-vl:2b
   ```
2. Garanta no serviço do Ollama (`sudo systemctl edit ollama`) que ele aceite conexões da LAN e mantenha apenas 1 modelo carregado por vez na VRAM (para não disputar espaço com o `qwen2.5:7b` do `macbot_server`):
   ```ini
   [Service]
   Environment="OLLAMA_HOST=0.0.0.0:11434"
   Environment="OLLAMA_MAX_LOADED_MODELS=1"
   ```
   Depois recarregue:
   ```bash
   sudo systemctl daemon-reload
   sudo systemctl restart ollama
   ```
   *(O Skyfall já envia `"keep_alive": 0` por padrão em `SKYFALL_OLLAMA_KEEP_ALIVE=0` para liberar a VRAM logo após analisar o screenshot).*

---

## 2. Sincronizar as pastas do `home-hub` (Windows ↔ Ubuntu)

Escolha **uma** das duas opções abaixo. Em ambas, o Skyfall calcula automaticamente os links relativos dentro das notas (ex.: `../../assets/screenshots/<arquivo>.jpg`), funcionando de forma idêntica no Windows e no Ubuntu.

### Opção A — Compartilhamento Samba / SMB (grava direto no servidor em tempo real)

No servidor Ubuntu:
1. Instale o Samba (se ainda não tiver):
   ```bash
   sudo apt update && sudo apt install -y samba
   ```
2. Adicione o compartilhamento ao final de `/etc/samba/smb.conf` (trocando `<usuario>` pelo seu usuário Linux):
   ```ini
   [home-hub]
   path = /home/<usuario>/data/home-hub
   browseable = yes
   read only = no
   valid users = <usuario>
   create mask = 0644
   directory mask = 0755
   ```
3. Crie a senha Samba para o seu usuário e reinicie o serviço:
   ```bash
   sudo smbpasswd -a <usuario>
   sudo systemctl restart smbd
   ```
4. No Windows, abra `\\192.168.0.62\home-hub` no Explorador de Arquivos (marque "Lembrar minhas credenciais") e configure seu `.env` no Skyfall:
   ```ini
   SKYFALL_NOTES_DIR=\\192.168.0.62\home-hub\notes\screen-copilot
   SKYFALL_ASSETS_DIR=\\192.168.0.62\home-hub\assets\screenshots
   SKYFALL_ALLOWED_OPEN_PATHS=\\192.168.0.62\home-hub\notes\screen-copilot
   ```

### Opção B — Syncthing (funciona até offline e sincroniza automático)

1. Instale o **Syncthing** no Ubuntu Server e no PC Windows.
2. Compartilhe a pasta `~/data/home-hub` do Ubuntu com o Windows (por exemplo em `C:\Users\Hudson\home-hub`).
3. Configure o `.env` do Skyfall apontando para a pasta local sincronizada:
   ```ini
   SKYFALL_NOTES_DIR=C:\Users\Hudson\home-hub\notes\screen-copilot
   SKYFALL_ASSETS_DIR=C:\Users\Hudson\home-hub\assets\screenshots
   SKYFALL_ALLOWED_OPEN_PATHS=C:\Users\Hudson\home-hub\notes\screen-copilot
   ```

---

## 3. Validar a conexão pelo Windows

Copie `.env.example` para `.env`, salve os caminhos acima e rode:

```powershell
.\.venv\Scripts\skyfall.exe doctor
```

O `doctor` verifica:
- Permissão de escrita em `SKYFALL_NOTES_DIR` e `SKYFALL_ASSETS_DIR`;
- Acesso ao Ollama em `http://192.168.0.62:11434` e presença do modelo `qwen3-vl:2b`;
- Status da `SKYFALL_GEMINI_API_KEY`.

Para testar uma nota completa (captura + VLM + gravação no `home-hub`):

```powershell
.\.venv\Scripts\skyfall.exe note "Anota o que está na minha tela"
```

---

## 4. Ponte bidirecional com o `macbot_server` (opcional)

Quando quiser que o **MacBot** peça screenshots do seu PC sob demanda na LAN:

1. No `.env` do Windows, configure:
   ```ini
   SKYFALL_SERVER_WS_URL=ws://192.168.0.62:8765/ws/screen
   SKYFALL_SERVER_TOKEN=seu-token-secreto-da-lan
   ```
2. O cliente conecta enviando o header `Authorization: Bearer <token>` e a mensagem inicial:
   ```json
   { "type": "hello", "client": "skyfall-windows", "token": "..." }
   ```
3. Para solicitar um screenshot e extração focada na pergunta:
   ```json
   {
     "type": "request_screenshot",
     "request_id": "req-123",
     "target": "screen",
     "question": "Qual erro está aparecendo no terminal?",
     "extract": true
   }
   ```
   O Skyfall verifica a *blocklist* de privacidade no Windows, captura a tela e responde com `screenshot_result` (contendo `analysis` ou `image_base64`).
4. Inicie a ponte headless ou pela bandeja:
   ```powershell
   .\.venv\Scripts\skyfall.exe bridge-listen
   # ou com a bandeja completa (já sobe a ponte em paralelo se SKYFALL_SERVER_WS_URL estiver definido):
   .\.venv\Scripts\skyfall.exe tray
   ```
