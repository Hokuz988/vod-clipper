# vod-clipper

Envie o link de um VOD da Twitch (ou deixe o sistema detectar VODs novos de canais cadastrados) e ele baixa,
analisa o VOD inteiro, sugere os melhores trechos, corta, edita no estilo de um vídeo de exemplo e avisa no Discord.

Tudo open-source e gratuito. Sem API paga (o julgamento usa o `claude` CLI da sua assinatura, nunca a API da Anthropic).

| Componente | Onde roda | O que faz |
|---|---|---|
| `worker/` | sempre no PC (GPU) | download, transcrição, sinais, candidatos, corte, render |
| `server/` | PC agora, VPS depois | API + MCP + SQLite, só texto, nunca vídeo *(Fase 4)* |

## Status das fases
- [x] **Fase 1** - worker local via CLI: ingestão, transcrição, `candidates.json`
- [x] **Fase 2** - julgamento (`headless`/`manual`) + corte
- [ ] Fase 3 - template, renderer, legendas
- [x] **Fase 4** - `server/` (API, SQLite, MCP, Discord, canais) + polling
- [ ] Fase 5 - migração para VPS ([MIGRAR_PARA_VPS.md](MIGRAR_PARA_VPS.md))

## Setup local (Windows)

Requisitos: Python 3.11, ffmpeg no PATH, GPU NVIDIA opcional (sem GPU roda em CPU, mais lento).

```powershell
winget install Python.Python.3.11
winget install Gyan.FFmpeg
cd D:\vod-clipper
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
copy .env.example .env      # ajuste DATA_DIR etc.
```

Baixe o **TwitchDownloaderCLI** (Windows x64) de https://github.com/lay295/TwitchDownloader/releases
e extraia em `tools\TwitchDownloaderCLI\`.

Verifique:
```powershell
.\.venv\Scripts\python.exe -m worker doctor
```

## Uso (Fase 1)

```powershell
# cria o job (ou retoma, se já existir - o mesmo link nunca duplica trabalho)
.\.venv\Scripts\python.exe -m worker run https://www.twitch.tv/videos/1234567890
# também aceita um arquivo local (sem chat)
.\.venv\Scripts\python.exe -m worker run D:\videos\live.mp4

.\.venv\Scripts\python.exe -m worker status                 # todos os jobs
.\.venv\Scripts\python.exe -m worker resume twitch-1234567890 # continua de onde parou
.\.venv\Scripts\python.exe -m worker resume twitch-1234567890 --redo candidates  # refaz a partir de uma etapa
```

### Download leve (padrão)
O VOD **não** é baixado inteiro. Para analisar, o worker baixa só a versão `ANALYSIS_FORMAT` (160p, ~1 GB para
9 h, com o áudio completo). Depois do julgamento, o ffmpeg busca **direto da Twitch** em `YTDLP_FORMAT`
(1080p60) só os trechos aprovados (~10 s de 1080p em ~5 s). Arquivo local: usa o próprio arquivo.

Saída em `DATA_DIR\jobs\<job_id>\`: `state.json`, `worker.log`, `chat_messages.json`, `transcript.json`,
`signals.json` e **`candidates.json`** (20-40 trechos com janela, transcrição, resumo do chat e scores).
Os arquivos pesados (VOD, proxy 480p, áudio 16 kHz) ficam em `DATA_DIR\vods\<job_id>\`.

### Julgamento e corte (Fase 2)
- `JUDGE_MODE=headless` (padrão): o worker chama `claude -p` (sua assinatura do Claude Code, **sem API**) com
  o texto dos candidatos, exige JSON (nota 1-10, título, motivo, start/end, hashtags), valida e tenta de novo
  com o erro (`JUDGE_RETRIES`). Se falhar, cai para `manual`.
- `manual`: o job fica `AGUARDANDO_JULGAMENTO` com `judge_prompt.md` e `COMO_JULGAR.md` na pasta do job.
  Abra o Claude Code nessa pasta, peça para julgar e gravar `judgement.json`, e rode `resume <job_id>`.
- `chat`: via conector MCP no claude.ai (só depois da migração para a VPS).
- Os tempos devolvidos são ajustados para o início/fim de frases e validados contra a janela do candidato.
- Corte: clipes com nota >= `JUDGE_MIN_SCORE`, no máximo `CLIPS_MAX`, re-encode libx264 (`CUT_CRF`), em
  `DATA_DIR\outputs\<job_id>\NN_titulo.mp4` + `metadata.json`.

### Etapas e retomada
`ingest → chat → transcribe → signals → candidates → judge → cut`. Cada etapa concluída fica marcada em `state.json`;
se o PC desligar, o próximo `run`/`resume` pula as prontas. O download retoma do ponto onde parou e a
transcrição é salva em blocos de `WHISPER_CHUNK_S` segundos (só o bloco em andamento é refeito).

### Como os candidatos são escolhidos
Por segundo do VOD: volume de mensagens no chat, mensagens de hype (KEKW, LUL, POG, kkkk...), pedidos de
"clip", loudness do áudio acima da média local e cortes de cena. Cada sinal vira um z-score robusto contra a
mediana local (a live muda de ritmo), o chat é deslocado `CHAT_DELAY_S` para trás (ele reage depois), e os
sinais são somados com os pesos `W_*` do `.env`. Os picos respeitam `CANDIDATE_MIN_GAP_S`, as janelas são
ajustadas para começar e terminar em frases completas e trechos sobrepostos/repetidos são descartados.

### Desempenho medido (GTX 1050 Ti 4 GB, Whisper `medium` int8)
- Transcrição ~6x tempo real na GPU (3 h de VOD ≈ 30 min).
- NVENC **não** funciona com o ffmpeg 9.x nesta GPU (exige driver 610+, e Pascal parou na série 580);
  o worker cai sozinho para `libx264` na CPU. O proxy 480p/10fps é leve, então o impacto é pequeno.

## Modo automático (Fase 4): server + worker

Dois processos separados no PC, falando por HTTP (`SERVER_URL`):
- `python -m server`: API REST + MCP em `/mcp` + SQLite (`SERVER_DB`). Só texto, nunca vídeo.
  Monitora os canais (API Helix a cada `CHANNEL_POLL_MIN` min), avisa no Discord e mostra o heartbeat do worker.
- `python -m worker daemon`: conecta **para fora** no server (sem porta aberta), pega o próximo job
  (o VOD mais antigo primeiro), executa e reporta. Se o server cair, tenta de novo com backoff.
  Se o PC desligar no meio, o job volta para a fila e retoma da última etapa concluída.

```powershell
python -m server gen-tokens            # gera CLIENT_TOKEN/WORKER_TOKEN (cole no .env)
.\scripts\install_autostart.ps1        # inicia server e worker no logon (Agendador de Tarefas)
.\scripts\start_now.ps1                # inicia agora | .\scripts\stop_all.ps1 para parar
```
Logs em `DATA_DIR\logs\`.

Comandos (usam o `CLIENT_TOKEN`):
```powershell
python -m worker submit https://www.twitch.tv/videos/123   # põe na fila (idempotente)
python -m worker jobs                                       # jobs + worker online/offline
python -m worker canal add meu_canal --top 10 --autorizado "canal próprio"
python -m worker canal list | pause <login> | resume <login> | remove <login> | poll
python -m worker cancel <job_id> ; python -m worker requeue <job_id> --redo judge
```

Detecção de VODs novos: precisa de `TWITCH_CLIENT_ID`/`TWITCH_CLIENT_SECRET` (app grátis em
https://dev.twitch.tv/console). Filtros: só `archive`, duração >= `MIN_VOD_MINUTES`, no máximo
`MAX_JOBS_PER_DAY` por canal, ignora a live que ainda está no ar e VODs já expirados, dedup por ID.
Discord (`DISCORD_WEBHOOK_URL`): clipes prontos, precisa de julgamento, VOD a menos de `EXPIRY_WARN_DAYS`
dias de expirar, disco cheio. Limpeza: a versão de análise é apagada `CLEANUP_DAYS` dias após o job.

**Monitore apenas canais seus ou com autorização explícita do streamer** (o `canal add` exige `--autorizado`).

## Avisos importantes
- **VODs expiram** (7 dias para a maioria dos canais, 60 para parceiros/Turbo/Prime). Baixe cedo.
- **DMCA:** música de fundo e alguns jogos geram strike em clipes. Revise antes de publicar.
- Respeite os **Termos de Serviço da Twitch** e a **permissão do streamer**. Use só em canais **seus ou
  que autorizaram explicitamente**; o monitoramento automático (Fase 4) deve ser configurado apenas para
  esses canais.
- Segredos só no `.env` (que nunca vai para o git). O projeto nunca pede nem guarda senhas.

## Testes
```powershell
.\.venv\Scripts\python.exe -m pytest -q
```
