# Skyfall — Roadmap & Visão de Ecossistema

> **Status:** Ativo | **Prioridade:** Baixa | **Tipo:** Pessoal / Ecossistema Jarvis (`macbot` + `home-hub`)

## 1. O que é & Problema que resolve
Copiloto visual sob demanda, secretária pessoal e executor de ações seguras no Windows, integrado ao ecossistema **Ollama (VLM local)** + **Gemini API (BYOK)** + **[`macbot`](../macbot/README.md)** + **[`home-hub`](../home-hub/README.md)**.

Documentação técnica de uso e setup: [`README.md`](./README.md) e [`SERVER_SYNC.md`](./SERVER_SYNC.md).

---

## 2. Estado Atual vs. Próximos Marcos

### Já estruturado na base (`skyfall/` + `tests/`)
- [x] Captura sob demanda (`capture.py` com `mss` + Win32 DPI awareness e redimensionamento `1280px` local / `1920px` cloud).
- [x] Bloqueio de privacidade por janela/processo (`privacy.py`).
- [x] Roteador híbrido `auto | local | cloud` (`router.py`) com Ollama (`qwen3-vl:2b`, `keep_alive: 0`) e fallback/escalação para Gemini API.
- [x] Modo Secretária (`notes.py`) salvando prints + notas Markdown com frontmatter YAML.
- [x] Ações seguras Nível 1 (`copy_to_clipboard`, `open_url`, `open_path`) e Nível 2 opt-in com parada de emergência `Esc 2x` (`actions.py`).
- [x] Ponte WebSocket (`bridge.py`), áudio (`audio.py`), CLI (`cli.py`) e bandeja do Windows (`tray.py`, `Ctrl+Alt+S`).

### Próximas entregas (Integração Ponta a Ponta)
- [ ] Validar em ambiente real no servidor Ubuntu (`skyfall doctor`, `ask`, `note` e benchmark de swap `keep_alive: 0` com `qwen2.5:7b` na RTX 2060 6 GB).
- [ ] Conectar a *tool* de tela no [`macbot_server`](../macbot/macbot_server/tools.py) consumindo o `bridge.py` com **extração guiada pela pergunta** (*Query-Focused Extraction*) antes de devolver ao `qwen2.5:7b`.
- [ ] Sincronizar a pasta de notas/prints (`notes/`) com o servidor Ubuntu (Samba/Syncthing) para consumo pelo [`home-hub`](../home-hub/README.md).

---

## 3. Fora de Escopo (por enquanto)
- **Monitoramento contínuo de vídeo / gravação passiva:** captura estritamente sob demanda (privacidade + economia de recursos).
- **Automação visual pesada estilo Skydive (loop longo de cliques autônomos):** manter ações Nível 2 estritamente opt-in (`confirm` por padrão).

---

## 4. Arquitetura & Realidade de Hardware (RTX 2060 6 GB + Burst Cloud)
Especificação do servidor Ubuntu (`192.168.0.62`): **RTX 2060 Mobile (6 GB VRAM GDDR6)** · **16 GB RAM DDR4** · **i7-9750H (6c/12t)** · **Dual SSD NVMe** · **Ubuntu Server 24.04 LTS**.

1. **Contenção de VRAM (6 GB):** o `macbot_server` já ocupa ~4.7–5.5 GB com `qwen2.5:7b` (e mantém Whisper na CPU `int8`).
2. **Troca sequencial (`keep_alive: 0` / `OLLAMA_MAX_LOADED_MODELS=1`):** o roteador usa VLM compacto (`qwen3-vl:2b` / `qwen2.5vl:3b`) com descarregamento imediato para evitar disputa simultânea de VRAM.
   - **Pelo atalho do PC (`Ctrl+Alt+S`):** o próprio VLM responde e gera a nota `.md` direto (sem "troca dupla" voltando ao `qwen2.5:7b`).
   - **Pela *tool* do MacBot:** `bridge.py` faz extração guiada pela pergunta e devolve texto limpo para o `qwen2.5:7b` responder em voz no robô.
3. **Camada Híbrida (Gemini API BYOK):** ativada no modo `auto` ou `cloud` para análises espaciais finas (ex.: perspectiva de desenho, UIs densas) sem tocar na VRAM da 2060.
4. **Burst de GPU sob demanda (RunPod / Vast.ai):** crédito pré-pago (~US\$ 10) para alugar por hora uma **RTX 4090 (24 GB VRAM)** em sessões críticas que exijam VLM grande (27B–32B) sem enviar dados para APIs de terceiros.

---

## 5. Próximo Passo Concreto
Executar `python -m skyfall.cli doctor` e a suíte `pytest -v` no Windows, validar a conexão com o Ollama no servidor Ubuntu (`192.168.0.62:11434`) e medir o tempo real de swap entre `qwen2.5:7b` e o VLM compacto.

---

## 6. Notas & Referências
- **Privacidade:** manter `privacy.py` atualizado com janelas sensíveis e sinalização clara na bandeja quando o roteador escalar para Cloud (Gemini).
- **Documentação local:** [`README.md`](./README.md) · [`SERVER_SYNC.md`](./SERVER_SYNC.md).
