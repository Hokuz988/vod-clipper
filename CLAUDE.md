# CLAUDE.md - vod-clipper

Pipeline que transforma VODs da Twitch em clipes editados. Dois componentes no mesmo repo:

- `worker/` - pesado, roda **sempre no PC do usuário** (Windows 10, GTX 1050 Ti 4 GB, 16 GB RAM).
  Conecta *para fora* no server (polling, Fase 4). Nunca abre porta.
- `server/` - leve, só texto (FastAPI + MCP remoto + SQLite em um arquivo). Roda no PC agora e numa VPS depois.
  **Nunca** lê o disco do worker nem armazena/serve vídeo.

## Regras do projeto
- Só software open-source e gratuito. **Não usar a API da Anthropic** nem chaves pagas. O julgamento usa
  `claude -p` (CLI) no worker, ou o modo `manual`/`chat`.
- Nada fixo no código: caminhos, tokens, `SERVER_URL`, modelo do Whisper → `.env` (ver `.env.example`).
- Segredos só no `.env`; nunca commitar; nunca pedir senha.
- Dados pesados em `DATA_DIR` (padrão `D:\vod-clipper-data`, fora do repo). C: tem pouco espaço.
- Toda etapa deve ser **retomável** (marca em `state.json`, gravação atômica com `write_json_atomic`) e
  **idempotente** (job_id derivado do ID do VOD).
- Trabalhar em fases, testar de verdade e pedir confirmação ao usuário antes de avançar.

## Layout
```
worker/__main__.py      CLI: run | resume | status | doctor
worker/pipeline.py      ordem das etapas, tratamento de erros, retomada
worker/state.py         JobState (state.json), parse_source -> job_id
worker/config.py        Settings a partir do .env
worker/stages/          ingest, chat, transcribe, signals, candidates, judge, cut
tests/                  pytest (dados sintéticos, sem rede)
tools/                  binários externos (fora do git): TwitchDownloaderCLI
```

## Comandos
```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m worker doctor
.\.venv\Scripts\python.exe -m worker run <url|arquivo>
```

## Skills `/fluxo-de-edicao` e `/video-edit` (sempre ativas neste lab)
- Os 5 papéis (`.claude/agents/*.md`) pré-carregam as duas skills pelo campo `skills:`: o conteúdo entra no
  contexto do agente quando ele começa, sem precisar chamar. Papel novo: copiar esse campo.
- As duas ficam só neste projeto. **Não instalar cópia global com o mesmo nome**: skill pessoal
  (`~/.claude/skills/`) ganha da do projeto e esconderia a versão adaptada.
- `CLAUDE.md` e `.claude/modelos/` ganham de qualquer regra das duas skills.

### `/fluxo-de-edicao`
- Fica em `.claude/skills/fluxo-de-edicao`. Base: github.com/LeiteZ/fluxo-de-edicao, commit `703561d`
  (2026-11-04). O fluxo de 8 etapas foi mapeado nos papéis do lab: a montagem está feita e não roda a entrevista.
- Única mudança: o bloco "Neste projeto" no `SKILL.md` (decisões, mapa etapa → papel, princípios no lab) e uma
  frase no fim do `description`. Os `guias/` são o ofício de cada etapa, lidos pelo papel quando precisa.
- Não tem `.git`: atualizar = baixar de novo e reaplicar o bloco e a frase.

### `/video-edit`
- Fica em `.claude/skills/video-edit` (só neste projeto; não existe cópia global). Base:
  github.com/tenfoldmarc/video-edit-skill, adaptada ao lab: Whisper, idioma e pasta de modelos vêm do `.env`
  (`scripts/labenv.py`, que só lê `DATA_DIR`, `MODELS_DIR`, `WHISPER_MODEL` e `WHISPER_LANGUAGE`).
- Usar para finalizar clipe vertical de rosto falando (palavra atrás da cabeça, punch-in, zona segura do Reels,
  QA quadro a quadro). Cortar VOD, escolher momentos e os perfis historia/gameplay/engracado seguem o pipeline e
  `.claude/modelos/`, que ganham de qualquer regra da skill.
- Venv próprio em `.claude/skills/video-edit/.venv` (fora do git); refazer com
  `python .claude/skills/video-edit/scripts/setup.py`. Não tem `.git`: atualizar = baixar de novo e reaplicar
  as mudanças (`labenv.py`, `ingest.py`, `transcribe_cut.py`, `SKILL.md`, `references/gotchas.md`). No `SKILL.md`,
  o parágrafo "Preloaded into a lab role" diz que só o EDITOR roda a skill; os outros papéis usam as regras como
  checagem e nenhum papel roda o Step 0 sozinho.

## Acesso remoto e GitHub
- `abrir-lab-remoto.cmd` (duplo clique) roda `claude remote-control --name "Laboratorio de Cortes"` nesta pasta.
  As sessões abertas pelo claude.ai/code ou pelo app Claude rodam neste PC, com D:, GPU e venv. O PC precisa
  ficar ligado e a janela aberta.
- O Remote Control recusa endereço que não seja o da Anthropic, e o `settings.json` global aponta o Claude Code
  para o proxy local do caveman (127.0.0.1:8787). Por isso o `.cmd` passa
  `--settings %USERPROFILE%\.claude\remote-control-lab.json`, que devolve `ANTHROPIC_BASE_URL` para
  `https://api.anthropic.com` só nas sessões remotas. Pelo mesmo motivo, `/rc` não funciona numa sessão comum.
- Pela primeira vez neste PC: rodar `claude` uma vez nesta pasta e aceitar a confiança na pasta.
- O código está no GitHub num repositório **privado** (`origin`). Vídeos, `DATA_DIR`, `.env`, venvs e o banco
  `server/data/` ficam fora do repositório (`.gitignore`). Não use sessão na nuvem (`claude --cloud`) para editar:
  lá não existem os dados, os modelos nem a GPU.

## Notas técnicas
- faster-whisper em CUDA precisa de `setup_cuda_dlls()` (DLLs dos pacotes pip `nvidia-*`). A GPU Pascal só
  suporta `int8`/`float32` (sem float16 eficiente).
- NVENC indisponível com ffmpeg 9.x nesta GPU; o encode cai para `libx264`.
- Status do job: `PENDENTE`, `EXECUTANDO`, `ERRO_TEMPORARIO` (tenta de novo), `FALHOU` (permanente, ex.: VOD
  expirado), `AGUARDANDO_JULGAMENTO`, `PRONTO`.
- Twitch: só a versão 160p é baixada para análise; o corte lê o HLS em 1080p direto da Twitch
  (`ffmpeg -ss <t> -i <m3u8>`).
- Julgamento manual: ler `judge_prompt.md` do job, responder no formato pedido e gravar `judgement.json` na
  pasta do job; depois `python -m worker resume <job_id>`.
