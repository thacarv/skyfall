# Skyfall — Roadmap & Visão de Ecossistema

> **Status:** Ativo | **Prioridade:** Baixa | **Tipo:** Pessoal / Ecossistema Jarvis (`macbot` + `home-hub`)

## 1. O que é & Problema que resolve
Copiloto visual sob demanda, secretária pessoal e executor de ações seguras no Windows, integrado ao ecossistema **Ollama (VLM local)** + **Gemini API (BYOK)** + **[`macbot`](../macbot/README.md)** + **[`home-hub`](../home-hub/README.md)**.

Documentação técnica de uso e setup: [`README.md`](./README.md) e [`SERVER_SYNC.md`](./SERVER_SYNC.md).

---

## 2. Estado Atual vs. Próximos Marcos

### Já estruturado na base (`skyfall/` + `desktop/` + `tests/`)
- [x] Captura sob demanda (`capture.py` com `mss` + Win32 DPI awareness e redimensionamento configurável local/cloud, modo `screen` ou `window`).
- [x] Bloqueio de privacidade por janela/processo (`privacy.py`).
- [x] Roteador híbrido `auto | local | cloud` (`router.py`) com Ollama (`qwen2.5vl:3b` / `qwen3-vl:4b`, `think` configurável, streaming + Markdown com `<skyfall_meta>`) e fallback/escalação para Gemini API.
- [x] Modo Secretária (`notes.py`) salvando prints + notas curadas Markdown (`Z:\notes\screen-copilot` + `Z:\assets\screenshots`) e histórico automático separado (`Z:\notes\screen-history`) com *append* em *follow-ups* e limpeza automática (`hist_*.jpg` + `kind: history` após 30 dias).
- [x] Ações seguras Nível 1 (`copy_to_clipboard`, `open_url`, `open_path`) e Nível 2 opt-in com parada de emergência `Esc 2x` (`actions.py`).
- [x] Ponte WebSocket (`bridge.py`), áudio + Faster-Whisper (`audio.py`), CLI (`cli.py`), bandeja + `skyfall-desktop.exe` sem console (`tray.py`, `Ctrl+Alt+V` / `Ctrl+Alt+S`).
- [x] **Skyfall Desktop HUD em Flutter (`desktop/`):** bolinha flutuante transparente reativa ao microfone, balãozinho com streaming e *follow-up* no mesmo print (com preservação de KV-cache), aprovação de ações, leitor Markdown embutido com zoom de screenshot, ida automática para 2º plano ao trocar de janela e fechamento com botão direito na bolinha.

### Próximas entregas (Cérebro Central `thiagoserver` & Modo Sessão)
- [ ] **Arquitetura Hub-and-Spoke ("Um Cérebro, Vários Corpos") no `thiagoserver`:**
  - Clientes finos (`skyfall` no PC com `has_screen: true`, `output: "markdown"` e `robot` no MacBot com `output: "audio"`) conectados via WebSocket/HTTP com token forte (substituindo `change-me-in-lan`).
  - **KV-Cache preservado:** `system_prompt` 100% constante no topo (regras + schema das tools); `[Origem]`, `[Memórias FTS5]` e `[Histórico]` injetados no turno `user` (nunca dentro do `system_prompt`).
  - **Separação Server Tools vs. Client Actions:** o servidor executa tools de arquivo/memória; ações do PC (`copy_to_clipboard`, `open_url`, `open_path`) e do robô (TTS/expressões) voltam como *Client Actions*.
- [ ] **Persistência Unificada em SQLite (WAL + FTS5 na CPU):**
  - Tabelas `messages`, `memories`, `actions` (`pending | executed | rejected | error`) e `traces` (raciocínios e latência mantidos fora do contexto do LLM).
  - **Isolamento por `source`:** contexto imediato (últimas 8–10 trocas) filtrado por origem (`robot` vs `skyfall`) para o robô não herdar stacktraces do PC; cruzamento entre dispositivos via busca **FTS5** sob demanda.
- [ ] **Conjunto de Tools Atômicas + Sandbox Estrito:**
  - Expor `list_dir`, `read_file` (teto ~50 KB), `create_folder`, `create_file`, `append_file`, `update_file` (com backup `.bak`) e `move_to_trash` (`_lixeira/`, sem `delete_file`), protegidas por `safe_path()` em usuário Linux sem `sudo`/Docker e restrição de extensões.
  - **Proteção contra Prompt Injection visual:** quando `has_screen: true`, exigir confirmação prévia (`confirm`) em **toda operação de escrita** (ou isolar escrita automática em subpasta de rascunhos sem acesso a `.json`/`.yaml` de configuração).
- [ ] **Benchmark de VRAM (`qwen3-vl:4b-instruct` vs `qwen2.5:7b`):** testar `ollama pull qwen3-vl:4b-instruct` com `speaches-cuda` (~388 MB) e `num_ctx` controlado (`4096–6144`) via `nvidia-smi`, validando qualidade de *function calling* e PT-BR no robô antes de aposentar o `7b`.
- [ ] Conectar a interface web do [`home-hub`](../home-hub/README.md) (`SKYFALL_HOME_HUB_URL`) às notas curadas e à linha do tempo de `screen-history`.
- [ ] **Modo Sessão ao Vivo ("Ver em Tempo Real e Opinar" — opt-in):** copiloto observador explícito (sem assumir mouse/teclado), com indicador visual permanente no Orb enquanto a sessão estiver ativa e pausa automática em janelas da `SKYFALL_PRIVACY_BLOCKLIST`:
  - **Opção A — Observador Local por Diff de Tela (RTX 2060 6 GB):** loop leve na CPU a cada ~3–5s comparando *diff* de pixels da janela ativa (`window`); só aciona o VLM local quando houver mudança relevante na tela ou fala do usuário, opinando de forma discreta no balão.
  - **Opção B — Gemini Multimodal Live API (Cloud BYOK):** sessão contínua via WebSocket com stream de frames (~1 FPS) + áudio contínuo para feedback quase em tempo real (< 1–2s) em tarefas densas, desenhos ou debugging ao vivo.

### 2.4 Expressividade da Bolinha & Emotes no HUD
- [ ] **Expressões faciais dinâmicas na `SkyfallOrb`:** manter a carinha exclusivamente na bolinha, variando de acordo com estado e emoção (ouvindo, pensando, falando, orgulhoso/feliz, comemorando quando o usuário aprovar/gostar de algo, curioso, alerta e piscadas naturais em `idle`) via `_OrbPainter` a 60 fps.
- [ ] **Emotes na resposta:** permitir que a IA envie um emote pontual ao responder (ex.: `✨`, `🎉`, `👀`, `🤔`) via campo leve opcional em `<skyfall_meta>` (`mood`/`emote`), exibido de forma sutil perto da bolinha com *fade-out* rápido e *click-through*.

---

## 3. Fora de Escopo (por enquanto)
- **Gravação passiva / monitoramento oculto em segundo plano:** o modo sob demanda e o futuro *Modo Sessão ao Vivo* são estritamente **opt-in** (ligados e desligados explicitamente pelo usuário, com a bolinha visível indicando que está observando).
- **Automação visual pesada estilo Skydive (loop autônomo longo de cliques):** manter o foco em **copiloto observador + secretária**, deixando ações Nível 2 estritamente opt-in (`confirm` por padrão).

---

## 4. Arquitetura & Realidade de Hardware (RTX 2060 6 GB + Burst Cloud)
Especificação do servidor Ubuntu (`192.168.0.62`): **RTX 2060 Mobile (6 GB VRAM GDDR6)** · **16 GB RAM DDR4** · **i7-9750H (6c/12t)** · **Dual SSD NVMe** · **Ubuntu Server 24.04 LTS**.

1. **Orçamento real de VRAM (6 GB):** `speaches-cuda` (~388 MB) deixa ~5,5 GB livres. Um modelo 4B Q4 (~3,3 GB) + contexto KV-cache com imagem (~1,5–2 GB) cabe com segurança se `num_ctx` ficar controlado (`4096–6144`) — estourar 6 GB causa offload lento para RAM/CPU.
2. **Estratégia de modelo:** testar `qwen3-vl:4b-instruct` unificado (sem custo de `think` nem swap entre robô e Skyfall) contra o `qwen2.5:7b` atual; se `qwen2.5:7b` continuar necessário no robô, manter troca sequencial (`OLLAMA_MAX_LOADED_MODELS=1` / `keep_alive`).
3. **Camada Híbrida (Gemini API BYOK — `gemini-4-hydrogen`):** ativada no modo `auto` ou `cloud` para análises espaciais finas (ex.: perspectiva de desenho) e debates densos de arquitetura/engenharia para a **Évita** (persona da IA do Projeto Skyfall) sem tocar na VRAM da 2060.
4. **Burst de GPU sob demanda (RunPod / Vast.ai — futuro / em espera):** crédito pré-pago (~US\$ 10) para sessões fechadas contínuas (1–3h) em **RTX 4090 (24 GB VRAM)** quando houver sigilo estrito sem APIs externas; não recomendado para picos de 1 minuto devido ao *cold start*.

---

## 5. Próximo Passo Concreto
1. Baixar e validar `qwen3-vl:4b-instruct` no `thiagoserver` (`ollama pull qwen3-vl:4b-instruct`), medindo VRAM (`nvidia-smi`), qualidade em PT-BR e *function calling* frente ao `qwen2.5:7b`.
2. Iniciar a especificação do schema SQLite (`WAL + FTS5`) e contrato WebSocket unificado no servidor central antes de integrar `macbot` e `skyfall` ao mesmo orquestrador.

---

## 6. Notas & Referências
- **Privacidade:** manter `privacy.py` atualizado com janelas sensíveis e sinalização clara na bandeja quando o roteador escalar para Cloud (Gemini).
- **Documentação local:** [`README.md`](./README.md) · [`SERVER_SYNC.md`](./SERVER_SYNC.md).
