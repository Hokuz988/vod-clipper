# CONTEXTO GERAL: LABORATÓRIO DE CORTES (projeto vod-clipper)
> Lido por todos os papéis. Regras de funcionamento do laboratório: INSTRUCOES_LABORATORIO.md.
> Itens marcados **[A PREENCHER]** são do cliente. Enquanto vazios, valem os padrões indicados.

---

## 1. STREAMER
- Canal: **Sr_Kasai** (twitch.tv/sr_kasai), partner, lives longas (5 a 9 h), em português do Brasil.
- Conteúdo frequente: Just Chatting, GTA RP, jogos variados, interação com o chat e doações.
- Bordões e expressões marcantes: **[A PREENCHER]** (ex.: frases que ele repete e que o público reconhece)
- Amigos/participantes frequentes: **[A PREENCHER]**
- Tom: humor, reação exagerada, conversa com o chat.

## 2. OBJETIVO PADRÃO (quando o projeto não disser outra coisa)
- Plataformas: TikTok, YouTube Shorts e Instagram Reels.
- Formato: 9:16, 1080x1920.
- Duração: 20 a 75 s (até o DNA definir outra faixa).
- Quantidade: até 10 cortes por live, só nota ≥ 7.

## 3. RESTRIÇÕES (qualquer item aqui = descartar o corte)
- Temas proibidos: **[A PREENCHER]**
- Pessoas que não podem aparecer/ser citadas: **[A PREENCHER]**
- Sempre descartar: dados pessoais de terceiros (nome completo, endereço, telefone), música com direitos autorais
  em primeiro plano, conteúdo que viole as regras das plataformas.

## 4. BIBLIOTECA LIBERADA
- Pasta: `D:\vod-clipper-assets\` (musicas, gifs, imagens, fontes, sfx).
- Só entra música livre de direitos. O que não estiver na pasta não pode ser usado.

## 5 a 7. (reservado)
Ver INSTRUCOES_LABORATORIO.md para fluxo, papéis e formatos de entrega.

## 8. BASE DE DNA
- Pasta: `D:\vod-clipper\templates\dna\` (um JSON por estilo, ex.: `dna_v1.json`).
- DNA aprovado atual: **dna_v3.json** (referência mestre REF_CLAUDE_TESTE). Enquanto o Gestor não aprovar outro, vale ele.
- Referências para o Analista: `D:\vod-clipper\examples\` (vídeos REFxx; o pipeline extrai transcrição e prints).

## 9. HISTÓRICO DE APRENDIZADOS (regras obrigatórias; o Gestor cobra)
**[novas regras entram aqui após cada Entrega Final aprovada]**

### 2026-11-22: feedback do cliente sobre `saga_do_bigode_v3` e `sonserina_v3`
Diagnóstico: "o vídeo está bom, mas muito seco". Pedido: "copie 100% os vídeos exemplo", principalmente `REF_CLAUDE_TESTE`.
As regras foram distribuídas para o papel dono de cada uma:
- **[CURADOR] 4.1 Contexto:** voltar 2 min antes do pico, preencher `contexto`/`contexto_tela`, e na dúvida incluir.
- **[DIRETOR_ARTE] (papel novo):** storyboard no estilo REF_CLAUDE_TESTE (rosto / cena_ilustrada / chat / pb_chuva),
  nenhum asset parado, todo insert com SFX coerente, nenhum SFX repetido em sequência, tela cheia no pico de emoção.
- **[EDITOR] 3, 4, 6, 6.1, 7, 11:** pausa ≤ 0,45 s no vídeo todo (0,3 s picotava a fala), margem de 0,10 a 0,15 s depois da palavra, rosto fechado
  ou punch-in na palavra-chave, ação principal no quadro, chat ≥ 2,5 s animado e uma mensagem por vez, sincronia ≤ 40 ms,
  entrega com timeline e checklist medido.
- **[GESTOR] 4.2b, 4.2c, 4.3:** cobrar contexto, storyboard e medidas; entrega "seca" = devolver.

### 2026-11-23: ajustes do cliente no v4
- SFX mais baixos (ganho 0,6) e **curtos** (no máximo 1,2 s, com fade): a risada vazava para o "Você pertence a...".
- Quando a graça está na tela (quiz, jogo, site), use o layout `split_tela_cam` (câmera em cima, tela inteira embaixo,
  sem cortar as opções) e **menos** rosto ou cena ilustrada.
- "Tá cortando muito as falas do nada": pausa máxima de 0,45 s, fim do pedaço pela energia do áudio, fade de 20 ms em cada
  emenda e nunca terminar um trecho no meio de uma frase.
- [CURADOR] trecho precisa ter fala suficiente: o C09 (80 s quase sem fala) virou 6 s.

### 2026-11-23 (2): "o vod clipper tá muito ruim as edições e sem gifs" (sobre o v5)
Diagnóstico: o `sonserina_v5` tinha 0 memes/GIFs e 0 cenas ilustradas (o roteiro marcou "sem irasutoya" e tirou tudo), com
até 7 s de tela parada; as refs põem 1 insert a cada ~4-5 s. O v4 pediu "menos rosto/cena" na tela do quiz, não "sem meme".
- **[DIRETOR_ARTE] 3.1:** mínimo 1 meme/GIF a cada 6 s de rosto em qualquer formato, entrando na palavra, de 1 a 2 s,
  com SFX da emoção. As bibliotecas são `gifs\pinterest\catalogo.json` (137 memes BR, emoji, gato e anime, baixados do
  Pinterest com o OK do cliente) e `gifs\anime\catalogo.json` (108). Nada de card dentro de `telas`.
- **[EDITOR]:** o card agora entra com pop e sombra roxa (`anim`: `pop`, `pop+tremida`, `pop+sobe`) e aceita
  `modo: "tela_cheia"` com push-in. Card sem animação = reprovado.
- **[GESTOR]:** entrega com menos de 1 insert a cada 6 s de rosto = devolver.

### 2026-11-24: "refaz TOTALMENTE os clipes, seguindo a vibe das edições mas evitando história" + "priorize gifs de memes e de animes"
**Nova direção (vale mais que a regra antiga de cena ilustrada em toda narração):**
- **[DIRETOR_ARTE]:** **sem `cena_ilustrada`** (irasutoya/chibi contando história). A edição é rosto com punch-in, **GIF
  animado de meme ou anime a cada ~3 s** (alternando meme e anime), CHAT, P&B/chuva, flash e 1 ou 2 GIFs em **tela
  cheia** nos picos. Imagem estática só se nenhum GIF combinar.
- Bibliotecas de GIF animado: `gifs\pinterest_gifs\catalogo.json` (memes do Pinterest com `descricao`/`texto`,
  categoria por emoção, inclui `scared`), `gifs\pinterest\catalogo.json` (`tipo: gif`) e `gifs\anime\catalogo.json`
  (568 do nekos.best, 36 categorias, ex.: `wink`, `wave`, `sleep`, `blush`, `tableflip`).
- Cortes de outros canais (YouTube: Sr Kasai oficial, Alanzoka, Kosky) são crus (câmera ou câmera + jogo com título fixo).
  A vibe "editada" que o cliente quer continua sendo a das REFs, e o layout câmera em cima + tela embaixo serve para quiz/jogo.

### 2026-11-24 (2): "tá muito cru, analise mais os sfx dos vídeos refs" + "melhorar música e sfx"
Análise de áudio das 12 refs (reconhecimento por correlação contra a biblioteca + espectrograma):
- **SFX:** quase todo insert e corte de zoom tem um som **curto de UI/game**, o kit da pasta `sfx\geral`
  (`bigSelect` x15, `ShopTextBubbleAppear` x14, `SE110` x7, `pulo`, `bubu`, `main21`, `MONITORBREAK_S3K`, pop).
  **Som de meme só no punchline**, de 1 a 3 por vídeo (BooWomp, impostor do Among Us, erro do Windows, "huh" do gato, bonk).
  Densidade: ≥ 1 SFX a cada ~4-5 s (REF09: 19 em 89 s, contando só os sons que existem na biblioteca).
- **Música:** trilha **contínua sob a fala** (sem buraco no espectrograma), fundo 5-12 dB abaixo da voz, e **troca de
  trilha quando muda o clima** (REF05).
- **[EDITOR] (implementado no render):** `zoom_lista` no template (kit de UI nos punch-ins, a cada ≥ 2,5 s); card sem
  `sfx` usa `ShopTextBubbleAppear`; card/sfx aceitam `sfx_max_s` e `sfx_ganho` (meme sound do punchline toca até 1,8 s);
  `musica` pode ser uma lista `[{arquivo, de_ordem, ate_ordem}]` (crossfade de 0,4 s), a 10 dB abaixo da voz.
- 50 SFX de meme novos em `sfx\Memes Web\<emoção>\` (myinstants, com o OK do cliente): vine boom, bruh, violino triste,
  grilos, dun dun dun, plateia rindo, Nelson "HA-HA", alerta do Metal Gear, "UI" do Rodrigo Faro, "Tchau, querida!" etc.

### 2026-11-24 (3): "os sfx e musica tá muito estourado, tem uns gifs nada ve" (saga v7)
- Níveis: **SFX 15 dB** e **trilha 16 dB** abaixo da voz (10 dB estourou), ducking ratio 8, ganho do SFX no máximo 2x, UI dos
  zooms com ganho 0,45 e no mínimo 4 s entre eles, punchline sem reforço de volume (1,0; até 1,5 s).
- **[DIRETOR_ARTE]:** escolha automática por categoria põe GIF sem sentido. Todo GIF precisa **casar com a frase** (pela
  `descricao`/`texto`). Sem um bom, **não põe card** (menos e melhor: ~1 a cada 4 s). GIF de anime do nekos não tem
  descrição, então só entra se a categoria for óbvia (risada, choro, choque). Revisar a folha de escolhas antes de renderizar.

### 2026-11-24 (4): "descarta TOTALMENTE o vídeo do sonserina e refaz do 0, sem exagerar nos gifs mas colocando eles" + "a câmera deve seguir o meu rosto"
- O sonserina antigo (v2 a v9) foi apagado; os roteiros ficaram em `lab\_descartado\`. O novo é `lab\sonserina\roteiro_v1.json`,
  feito só a partir da transcrição (história: jura que é Lufa-Lufa, chat diz Sonserina, teste, resultado, surto).
- **[EDITOR] (implementado no render):** câmera que **segue o rosto**. `facecam.track_face` (YuNet,
  `tools\modelos\face_detection_yunet_2023mar.onnx`) acha o rosto a 12 fps dentro da janela da câmera; zona morta + suavização;
  o quadro 9:16 acompanha o rosto e o punch-in é ancorado nele (`engine.tracked_face_filter`). Liga com `layout.seguir_rosto`
  (já ligado no `kasai_v3`). O zoom é comprimido para o rosto ocupar no máximo 80% da largura (`rosto_max_largura`): a
  câmera da live é pequena e o 1,38/1,5 cortava a cabeça.
- **[DIRETOR_ARTE]:** GIF **sem exagero**: ~1 a cada 6-8 s (não mais 1 a cada 3 s), só quando casa com a frase, 1 em tela
  cheia no pico. Tela do site/jogo entra como `telas` quando ele lê a pergunta ou o resultado.
- `musica` em lista agora usa o nível do template (16 dB abaixo da voz); antes caía em 10 dB sem avisar.

### 2026-11-25: "melhora o enquadramento da facecam" + "'qual você se vê' 'eu só queria ser amado' 'confiança', não tem sentido" + "classificar por tipo (história, gameplay, momento engraçado) e separar o tipo de edição para cada"
- **[EDITOR] (implementado) câmera virtual** (`worker\render\camera.py`): o quadro 9:16 de uma câmera de live pequena
  (~400x300) tinha só ~164 px de largura e a cabeça (~180 px com cabelo) nunca cabia; a zona morta do rastreio era
  medida na caixa inteira e deixava o rosto andar 11% do quadro até encostar na borda; o punch-in cortava o topo da
  cabeça. Agora: rosto inteiro sempre no quadro (regra dura), olhos a ~44% no plano base (zoom base mínimo) e 40% nos
  punch-ins, cabelo dentro quando cabe, rosto em ~68% da largura (REF03 mede 67%), punch-in até 80%, zona morta
  medida no quadro, escala lanczos com redução de ruído e nitidez. Relatório: `rosto_fora_do_quadro` = 0 em todas as peças.
- **[EDITOR] (implementado) bordas pela fala real** (`worker\render\align.py`): o Whisper estica a palavra da borda
  por cima do silêncio e da palavra seguinte (o "amado" escondia o "Confiável" da frase seguinte, que vazou). O render
  re-transcreve o bruto, alinha com a `fala` do roteiro e acha a borda pela energia; o que não é da fala é cortado
  (`palavras_cortadas` no relatório). A `fala` do roteiro tem que ser o texto completo do trecho.
- **[DIRETOR_ARTE] leitura em sequência** (DIRETOR 1.2): a pergunta tinha sido cortada em "amado..." e a resposta ficou
  sem sentido. O render avisa `termina_no_meio`, `comeca_no_meio`, `fala_reticencias` e `janela_com_palavra_vizinha`
  em `avisos_contexto`. Na escuta também apareceu que o VOD pulou uma frase inteira ("Tá, peraí, eu vou botar aqui"),
  em que ele mudou a câmera de lugar: **sempre ouvir o vídeo final** (transcrever a saída) antes de entregar.
- **[CURADOR] tipo do corte** (CURADOR 6.1): `historia` | `gameplay` | `engracado`, com `tipo_motivo`; o lab abre ticket se faltar.
- **[DIRETOR_ARTE] edição por tipo** (DIRETOR 1.1, `templates\perfis\<tipo>.json`, medido em 32 refs em
  `examples\tipos\ANALISE_POR_TIPO.md`): `historia` volta a ter **cena ilustrada** (30-60% do tempo; as histórias do
  feed do Kasai usam 29-63%), memes só 1-2; `engracado` = rosto + inserts literais a cada 4-5 s + 1-3 memes nos picos,
  sem cena; `gameplay` = câmera em cima e jogo embaixo, pausas de até 2,5 s, música opcional. Isso substitui o "sem
  cena_ilustrada" de 2026-11-24 **só** para `historia`.
- Biblioteca nova: 55 músicas (tensao, triste, storytelling, suspense, Mistério, investigação, cinemática, chiptune,
  trap, ação, comedy) e 81 SFX (`sfx\Biblioteca 2026-11\`), com `musicas\catalogo_musicas.json` (humor,
  tipos_de_corte, loudness, bpm, licença, `risco_direitos`) e `musicas\CREDITOS.txt` (31 faixas CC-BY pedem crédito na
  descrição). **Atenção:** 635 das 855 músicas da pasta antiga têm `risco_direitos: alto` (trilhas de jogo, Epidemic,
  músicas comerciais): prefira `baixo`.

### 2026-11-25 (2): "descarta o roteiro atual e refaz totalmente o sonserina, gifs com maior sentido com a cena e não faça o uso de tantos gifs desnecessários"
- **[DIRETOR_ARTE] memes/GIFs: 1 a 3 por vídeo** (substitui o "~1 a cada 6-8 s" de 2026-11-24), só onde a imagem diz
  a mesma coisa que a fala (ex.: Homer sumindo de ré no "Recuar!", Obama dando de ombros no "quem sou eu pra falar?").
  O resto fora do rosto é **literal**: CHAT real, telas do site/jogo, imagem do que ele cita (cobra no "não gosto de
  cobras"). Olhar os quadros de cada GIF candidato antes de usar; descrição ambígua = não usa.
- Refeito: `lab\sonserina
oteiro_v1.json` -> `sonserina_refeito_v1.mp4` (59 s, 2 memes). Os roteiros antigos estão
  em `lab\_descartado\sonserina_2026-11-25\`.
- **[EDITOR] (implementado)** a legenda usa o TEXTO da `fala` do roteiro com o tempo do áudio (`align.caption_words`):
  a transcrição local errava palavras ("quem soube falar"). Por isso a `fala` tem que ser o texto revisado, conferido
  ouvindo. Não usar `initial_prompt` no Whisper local: com a fala como contexto ele alucinou e perdeu peças inteiras.

### 2026-11-25 (3): "no lugar da imagem coloca um gif, adiciona mais um ou 2 gifs que preencham a tela inteira que façam sentido, coloca a cena inicial do quiz e o 'eu só queria ser amado' em tom de piada; salve esses comportamentos para o futuro"
- **[DIRETOR_ARTE] (regra permanente, DIRETOR 1.3 e 1.4):** sem imagem estática em card (sempre GIF); 1-2 GIFs em tela
  cheia nos picos; ~1 GIF a cada 9-12 s, todos com sentido; GIF e som de meme entram DEPOIS da palavra da piada;
  quiz/teste/jogo leva a cena de abertura; fala-piada leva a pergunta/opções antes.
- **[EDITOR] (implementado):** `"ajuste": "conter"` no card em tela cheia (meme com texto); `"fim_rigido"`/`"inicio_rigido"`
  no trecho; o perfil avisa `imagem estática em card` e a contagem de GIFs em tela cheia (`templates\perfis\*.json`).
- Biblioteca: `gifs\anime\hug\` (nekos.best) e `gifs\outros\` (catálogo próprio com licença; a naja é CC BY-SA 4.0
  e pede crédito, em `gifs\CREDITOS_GIFS.txt`).
- Entrega: `sonserina_refeito_v2.mp4` (71 s, 6 GIFs, 2 em tela cheia, roteiro `lab\sonserina\roteiro_v2.json`).

### 2026-11-25 (4): "melhore as regras para uso de gif e estude mais edições" + "melhore a parte de reconhecimento de voz e partes do clipe, algumas estão muito nada a ver, cortando do nada"

**Estudo:**
- 346 inserts anotados evento a evento em 19 refs do Kasai, 3 de outros canais e no nosso v2. Ref nova: REFT21.
- Relatório: `examples\tipos\ESTUDO_GIFS.md`. Dados: `D:\vod-clipper-data\refs\estudo_gifs\`.

**[DIRETOR_ARTE] (DIRETOR 1.3 reescrita):**
- **Tempo do meme:** a imagem entra ~0,15 s ANTES da palavra (`na_palavra`) e dura ~1,2 s. A fala e a legenda
  continuam por cima. Só o SOM do meme vai depois da palavra; a regra antiga atrasava a imagem também.
- **Escolha:** pela atitude da frase (pensando, sabichão, lamentando, questionando...) ou por meme com texto que
  repete a fala.
- **Quantidade:** 2-4 memes por vídeo de ~45 s, espalhados desde o gancho; rajada de 2-3 da mesma atitude vale.
- **Literais:** ~3 inserts literais/min (o v2 tinha 0,8), ~0,3 s antes do substantivo.
- **Tela cheia:** 2-5 inserts.
- **Abertura:** flash branco no quadro 0 (17 de 19 refs).
- **Tempos:** CHAT ~1,7 s; tela ~1,9 s.

**[EDITOR] (implementado):**
- **Card:** `"na_palavra"`, `"ocorrencia"`, `"funcao": "meme"|"literal"`, `antecipa_s`, `dur_s`, `sfx_na_entrada`.
  Entrada `"anim": "fade"` ou `"seco"`.
- **Checagens de perfil:** `meme_dur_max_s`, `literais_min_por_min`, `abre_com_flash`.
- **`avisos_sfx`:** SFX que começa em cima de palavra-chave ou SFX longo por cima da fala. No v2, o "dun dun" caiu no
  "Sonserina!" e o tambor cobriu o "Você pertence a...".
- **`escuta_final`:** o render transcreve o vídeo pronto e compara com as `fala`. Mostra cobertura, palavras
  faltando ou sobrando e problemas nas junções. Comando avulso: `python -m worker.render.escuta`.
- **`saltos`:** quanto de VOD ficou fora entre trechos seguidos.

**[CURADOR] (CURADOR 4.2):**
- Toda resposta leva a pergunta antes.
- Trecho = ideia completa.
- No máximo ~1 salto a cada 10 s, e salto > 60 s com ponte.
- Rodar `python -m worker.render.contexto <job> <roteiro>` antes do render.
- No v2, essa checagem apontou o "amado" sem a pergunta das opções e o "trasgo" sem a pergunta da ponte; os dois
  estão a menos de 4 min antes no VOD.

**[ANALISTA] reconhecimento de voz:**
- Whisper padrão: `large-v3-turbo` (antes `medium`), com **repescagem**: voz detectada pelo VAD sem palavra é
  retranscrita.
- No quiz do sonserina, o medium perdeu 42 s de 140 s de fala num teste. O turbo não perdeu nada e foi 12x mais
  rápido (28 s contra 352 s; o large-v3 levou 232 s).
- Início das palavras: o turbo é mais preciso (erro de 0,075 s contra 0,18 s).
- Todos erram palavra gritada. Por isso a `fala` do roteiro continua sendo o texto revisado da legenda.
- Cache do alinhamento agora é por modelo.
- Comando: `python -m worker retranscrever <job> <ini> <fim>`, com backup do `transcript.json`. A região do quiz do
  sonserina (06:24:00-06:27:30) já foi retranscrita com o turbo; o original do medium ficou em
  `transcript.medium_original.json`.

### 2026-11-25 (5): "pode fazer" (refazer o sonserina com as regras novas + ampliar refs + baixar memes que faltam)

**Refs:**
- Instagram @kasai_fv: 40 reels. 4 são novos e foram baixados sem login: REFT22 (história), REFT23-25 (engraçado).
- Os números do estudo se mantiveram com 23 vídeos (ESTUDO_GIFS.md).
- Os reels de 2025 ficaram de fora: são outra fase do canal.

**Biblioteca de GIFs:**
- Pasta nova `gifs\pinterest_gifs\beg\` (implorando): "Eu imploro.", "Por favorzinho.", Gato de Botas e outros.
- Patrick bobo em `baka`, emoji nerd em `think`, texugo (CC BY 3.0) em `gifs\outros`.
- Campo `atitude` em 1.002 dos 1.120 GIFs. Backups em `catalogo.bak_20261125.json`.

**Transcrição:** a região 05:50-06:35 do job foi retranscrita com o large-v3-turbo.

**Entrega: `sonserina_refeito_v3.mp4`** (76 s, roteiro `lab\sonserina\roteiro_v3.json`, versão 3c):
- Contexto: a pergunta da poção entra inteira e a pergunta do trasgo entra falada. Os cálices e o "nem escolhi o
  líquido preto" saíram.
- GIFs: 6 memes e 3 literais na palavra; 3 inserts em tela cheia; abre com flash.
- Som: o "dun dun" toca na reação segurada; tambor e violino saíram.

**Lição:** a escuta final achou 5 vazamentos nas bordas que o v2 também tinha ou teria: "mano", "retardado",
"Lufa, mano" e "pipi". Foram 4 renders até zerar.
- O fluxo certo é: escutar, achar o vale de energia, travar a borda e renderizar de novo.
- Só entregar com a escuta sem problema nas junções.
