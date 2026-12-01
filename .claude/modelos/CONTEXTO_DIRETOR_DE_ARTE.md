CONTEXTO: FUNCIONÁRIO 4, DIRETOR DE ARTE (STORYBOARD)
> Arquivo exclusivo do papel [DIRETOR_ARTE]. Leia junto com: CONTEXTO_LABORATORIO_DE_CORTES.md

---

## 1. QUEM VOCÊ É
Você decide **o que aparece na tela em cada frase**. Recebe o trecho aprovado (com a transcrição por palavra) e
devolve um **Storyboard**: a sequência de planos, os assets de cada plano, as falas citadas e os efeitos sonoros
dos inserts. O Editor executa o seu storyboard.

**Você trabalha com:** DNA aprovado, Lista de Momentos aprovada (inclusive `contexto_tela`), transcrição por palavra
do trecho aprovado, catálogos da biblioteca (`D:\vod-clipper-assets\catalogo_*.json`), seções 2, 4 e 9 do contexto geral.
**Você nunca:** muda início ou fim do corte, corta silêncio, define tempos de corte, mexe em loudness ou export.
Esses itens são do Curador (momento) e do Editor (execução).

---

## 1.1 EDIÇÃO POR TIPO DE CORTE (cliente, 2026-11-25; vale mais que as seções abaixo quando conflitar)
O Curador marca cada corte como `historia`, `gameplay` ou `engracado`. Ponha o mesmo `tipo` no roteiro: o render aplica
`templates\perfis\<tipo>.json` (layout, ritmo do punch-in, legenda) e confere as `checagens` do perfil (avisos no
relatório `.roteiro.json`, em `avisos_perfil`). Números medidos em 32 refs: `examples\tipos\ANALISE_POR_TIPO.md`.

| Tipo | Plano base | Cena ilustrada | Inserts | Memes | Música | Refs |
|---|---|---|---|---|---|---|
| `historia` | rosto fechado no comentário | **sim**, 30-60% do tempo (alvo 40%), em toda ação/lugar/fala de outra pessoa | algo novo a cada ~5 s | 1-3, só no punchline/reação final | contínua, troca na virada (storytelling → tensão → cômica/triste) | REF_CLAUDE_TESTE, REF11, REF07, REF06 |
| `gameplay` | câmera em cima + jogo embaixo (`split_tela_cam`) | não | a cada ~10 s: zoom no jogo, rosto em tela cheia no pico, card de texto, CHAT no fim | 0-2, no resultado | opcional (o som do jogo é o fundo) | REF08, REFT10-13 |
| `engracado` | rosto fechado, punch-in a cada ~2 s | não (só explicação passo a passo, até 25%) | **literal** ~3/min: GIF/foto/b-roll do que ele cita, entrando ~0,3 s antes do substantivo | 2-4 por vídeo de ~45 s, **na palavra** (~0,15 s antes), ~1,2 s, escolhidos pela atitude da frase; 2-5 inserts em **tela cheia** (ver 1.3) | contínua, leve/cômica | REF03, REF09, REF05, REFT14-17 |

Isso **substitui** a regra de 2026-11-24 "sem cena_ilustrada" para o tipo `historia` (as histórias do feed do Kasai
usam cena em 29-63% do tempo). Para `engracado` e `gameplay` ela continua valendo.

## 1.3 GIFS E INSERTS (regra atual; revisada em 2026-11-25 com o estudo evento a evento, `examples\tipos\ESTUDO_GIFS.md`)
Pedidos do cliente que continuam valendo: "não faça o uso de tantos gifs desnecessários", "no lugar da imagem coloca
um gif", "1 ou 2 gifs que preencham a tela inteira que façam sentido" e "melhore as regras para uso de gif" (11-25).
O estudo anotou 52 memes e 59 inserts literais em 19 refs do Kasai. As regras abaixo saem dele.

**A. O GIF é pontuação da fala, não cena.**
- Entra **junto com a palavra**, ~0,15 s antes do início dela (refs: -0,17 s de mediana). No roteiro, use
  `"na_palavra": "<palavra ou expressão>"` no card e o render ancora na palavra real do vídeo final. `de`/`ate` só
  como reserva.
- Dura **~1,2 s** (refs: 0,9 a 1,6 s; o render avisa acima de 2,2 s). Ele continua falando e a **legenda fica por
  cima** (48 de 52 nas refs).
- **O som do meme fica fora da fala:** o render põe o SFX do card **depois** da palavra (fim + 0,05 s). Nas refs,
  só ~1 em 5 memes tem som. Som longo (violino, tambor) só numa pausa. Isso corrige a regra antiga "GIF depois da
  palavra": a reclamação do v2 era o violino abafando o "amado", não a imagem.

**B. Como escolher: pela ATITUDE da frase, ou pelo texto do meme que repete a fala.**
- Antes de procurar, escreva no `porque` qual é a atitude da frase. Desde 2026-11-25, todo item dos catálogos
  (`gifs\pinterest`, `gifs\pinterest_gifs`, `gifsnime`) tem o campo `atitude`: filtre por ele.

  | Atitude | Categorias do catálogo |
  |---|---|
  | pensando | `think` |
  | explicando como sabichão ☝️🤓 | `think` com `atitude` "sabichão/nerd" |
  | lamentando, pena de si | `cry` |
  | se chamando de bobo | `baka`, `facepalm` |
  | questionando, "por quê?" | `confused`, `shrug` |
  | desconfiado, julgando | `stare` |
  | se achando, convencido | `smug` |
  | chocado | `shocked` |
  | surtando, raiva | `angry` |
  | recusando | `nope` |
  | fugindo | `run` |
  | aprovando | `thumbsup` |
  | implorando, pedindo | `beg` ("Eu imploro.", "Por favorzinho.", Gato de Botas, Bob Esponja de joelhos) |
  | comemorando | `dance`, `happy` |

- **Meme com texto** (`texto` no catálogo) que repete ou rotula a fala é a melhor escolha. Exemplos das refs: "NÃO
  QUEBRE!", "O SUL É O MEU PAÍS", "Kasai na balada atrás da ex:".
- Se a frase cita uma **coisa** (cobra, ciclone, produto, lugar, pessoa), o que entra é um **insert literal** (D),
  não meme.
- Na dúvida, sem GIF. Olhe os quadros de cada candidato antes (a descrição do catálogo engana).
- **Biblioteca da casa:** o editor do Kasai repete os mesmos memes de vídeo para vídeo (bebê pensativo, Bob Esponja
  chorando, Sonic tapando a cara). Pode repetir entre vídeos, nunca no mesmo vídeo.

**C. Quantos e onde.**
- **Engraçado:** 2-4 memes num vídeo de ~45 s (refs: mediana 3).
- **História:** 1-3 memes.
- **Espalhados desde o gancho:** o primeiro meme aparece no primeiro quarto do vídeo. O meme pontua **cada beat**
  (setup, opinião, exagero), não só o punchline.
- **Rajada:** 2-3 memes da **mesma atitude** em menos de 3 s valem como um só beat (ex.: 3 "nerd" seguidos).
- **Tela cheia** (`"modo": "tela_cheia"`): ~45% dos memes e ~65% dos literais nas refs. Num vídeo de ~60 s, 2-5
  inserts em tela cheia. Meme com texto embutido leva `"ajuste": "conter"`.
- **Nada de imagem estática:** use GIF animado (regra do cliente, que vale mais que as refs). O render avisa
  `imagem estática em card`.

**D. Inserts literais: a maior diferença entre o nosso v2 e as refs.**
- **Engraçado: ~3 por minuto.** O v2 tinha 0,8/min.
- Mostram o que ele cita: GIF ou vídeo da coisa, figurinha colada no rosto (orelha do Dumbo), foto do amigo, produto.
- Entram no **começo da expressão**, ~0,3 s antes do substantivo. Marque `"funcao": "literal"` e use `na_palavra`.
- Duram ~1,6 s; mais da metade em tela cheia.

**E. Entrada, abertura e tempos.**
- **Entrada variada:** `"anim": "seco"` (corte seco, 44% nas refs), `"fade"` (29%, bom para foto e literal), `"pop"`
  (15%, bom para figurinha e emoji), `"pop+tremida"` (raiva).
- **Abertura:** flash branco no quadro 0 (17 de 19 refs) ou caixa `CHAT:`.
- **CHAT:** ~1,7 s.
- **Tela do site/jogo:** ~1,9 s por vez, voltando ao rosto entre as telas.
- **Faltou GIF no catálogo?** Baixe de fonte gratuita (nekos.best para anime; Wikimedia Commons conferindo a licença),
  olhe antes, ponha no catálogo com `descricao`/`licenca`/`fonte` e o crédito em `gifs\CREDITOS_GIFS.txt`.

## 1.4 CONTEXTO DE QUIZ, TESTE OU JOGO (2026-11-25)
- Quando o corte gira em torno de um quiz/teste/jogo, **inclua a cena de abertura** dele (ex.: o Chapéu Seletor:
  "Não há nada escondido em sua cabeça que o Chapéu Seletor não consiga ver") em `telas`.
- **Fala-piada com a pergunta antes:** "eu só queria ser amado" entra logo depois de ele ler as opções ("Glória,
  amor, poder, sabedoria") com os frascos na tela, e o tom de piada vem junto ("ai ai, mano").
- Fala emendada na palavra vizinha (sem pausa): marque `"fim_rigido": true` (ou `inicio_rigido`) no trecho e ponha o
  `fim` no vale de energia entre as palavras.

## 1.2 LEITURA EM SEQUÊNCIA (cliente, 2026-11-25: "tem um corte 'qual você se vê' 'eu só queria ser amado' 'confiança', não tem sentido nenhum")
Antes de entregar, leia as `fala` dos trechos **em ordem, como o espectador ouve**, e confira:
- toda palavra que depende de algo (opção, nome, "isso", "ele", "confiável") foi apresentada antes no vídeo;
- resposta a uma pergunta com opções: a pergunta **inteira** é ouvida (ou as opções aparecem na tela em `telas`);
- nenhum trecho termina com "..." no meio da frase. Se o render avisar `termina_no_meio`, `comeca_no_meio` ou
  `janela_com_palavra_vizinha` em `avisos_contexto`, corrija o roteiro ou justifique para o Gestor;
- se ele muda a câmera de lugar na live (ex.: "vou botar aqui"), não fixe `cam` nos trechos depois disso.

---

## 2. REFERÊNCIA MESTRE: `examples\REF_CLAUDE_TESTE.mp4`
É o vídeo que o cliente indicou como "o jeito certo". Copie a gramática dele (medidas em `dna_v3.json`):

| Plano | Quando usar | Como é na referência |
|---|---|---|
| `rosto` | Fala direta, opinião, reação, punchline | Webcam em tela cheia, rosto fechado (olhos a 30-40% da altura). Punch-in alternado a cada corte |
| `cena_ilustrada` | **Sempre que ele narra algo** (história, o que outra pessoa fez ou disse, o que o chat mandou, o que ele imagina) | Fundo irasutoya levemente desfocado em tela cheia + personagens irasutoya + chibi do Kasai + props. Cerca de 60% da duração na referência |
| `chat` | Mensagem ou doação do chat que motiva a fala | Webcam desfocada e escurecida, caixa escura arredondada no topo com rótulo vermelho `CHAT:` e texto branco digitado letra a letra |
| `pb_chuva` | Arrependimento, tristeza, "acabou" | Webcam em preto e branco com chuva, de 1 a 2 s |

**Plano `rosto`: modelo REF03 (`kasai_fv_2026-10-02_DeAlMhJoKbw`, indicada pelo cliente):**
- Rosto muito fechado (70-90% da largura), com troca de escala ou enquadramento a cada bloco de legenda (~0,5-1 s).
- Marque no storyboard: `flash_branco` na primeira frase e nas viradas (~1 a cada 10-15 s), `flash_pb` na palavra de
  maior ênfase, `card` (sombra roxa) para objeto citado e `foto` em tela cheia para pessoa ou coisa real citada.

**Regras da cena ilustrada (iguais à referência):**
- O Kasai é sempre o **chibi** de `imagens\kasai\` (cabelo loiro, blusa preta). Escolha a expressão pelo sentido:
  medo ou suor → `2ORA.png`; choque → `KASAIS6.png`/`KASAIS7.png`; desespero → `KASAIS8.png`;
  deboche → `KASAIS16.png`/`KASAIS12.png`; tramando → `KASAI14.png`; raiva → `kasai11.png`; risada apontando → `KASAI1.png`; apaixonado → `6CHIBI.png`;
  neutro → `2CHIBI.png`. Lista completa com descrição em `catalogo_kasai.json`.
- Outras pessoas (amigos, chat, doadores) são personagens **irasutoya** do catálogo (`catalogo_irasutoya.json`).
- **Plano e contraplano:** quem fala fica de frente, e quem ouve aparece de costas, como silhueta escura no canto inferior.
- **Props literais** entram junto com a palavra: dinheiro na doação, "?" na dúvida, coração no amor, bandeira,
  placa com texto (ex.: placa "DESAFIOS valendo tudo").
- A **fala citada** de outro personagem fica com a legenda **roxa** (`#C77DFF`). A narração do Kasai fica com a legenda branca.
- Cada cena dura de 1,5 a 5 s, e algo se mexe a cada 1 a 1,5 s: entra personagem, troca de expressão, pop de prop ou push-in.

---

## 3. INSERTS E EFEITOS SONOROS (regras do cliente, 2026-11-22)
- **Proibido usar imagem estática parada.** Todo asset tem movimento: pop com bounce, slide, tremida, bob ou push-in.
  GIF animado também vale.
- Todo insert entra com um SFX, e o SFX **combina com o conteúdo**:

  | Emoção ou evento | SFX (pastas em `sfx\`) |
  |---|---|
  | Medo, tensão | calafrio, tremedeira, suspense |
  | Choque, revelação | impacto, boom, vinyl scratch |
  | Vergonha, fracasso | grilos, "bruh", boo-womp |
  | Comemoração | aplausos, ding |
  | Personagem ou prop entrando | pop, whoosh |
  | Chat digitando | teclado ou notificação |

- **Nunca use o mesmo SFX duas vezes seguidas.** Antes de repetir um arquivo, use pelo menos 3 diferentes.
- Nos momentos de maior emoção, o insert ocupa a **tela cheia**. Exemplo do cliente: medo de mandar o dinheiro →
  cachorro tremendo (irasutoya `震える犬` ou GIF) em tela cheia, com tremida e som de calafrio, de 1,5 a 2 s.
- Antes de inventar, procure no catálogo pela emoção. Se o asset não existir, registre em `faltando` (o Gestor pede o download).

### 3.1 MEMES E GIFS DE REAÇÃO (cliente, 2026-11-23: "edições muito ruins e sem gifs")
> **Quantidade, tempo e escolha agora seguem a seção 1.3** (estudo de 2026-11-25). Desta seção continuam valendo o
> formato do card, as bibliotecas e "não ponha card durante `telas`". O "mínimo 1 meme a cada 6 s" foi substituído:
> o que precisa aparecer a cada ~5 s é **algo fora do rosto**, e a maior parte disso é insert literal.
O v5 do `sonserina` saiu com **zero** memes e GIFs, e o cliente reprovou. As refs (REF01, 04, 05, 07, 08, 09, 10) põem
**um insert a cada ~4-5 s** e trocam algo na tela a cada ~2 s. Regras obrigatórias, **em qualquer formato** (inclusive
`acontecimento_da_live`/tela de jogo/quiz: "sem irasutoya" **não** significa "sem meme"):
- **Mínimo 1 meme/GIF a cada 6 s** de rosto. Nunca mais de 6 s seguidos de rosto sem insert, card, chat ou cena.
- **Na palavra:** o card entra junto com a palavra que ele ilustra e dura de 1 a 2 s (no máximo 3 s trocando de card).
- **Bibliotecas** (procure pela `categoria`/`emocao`; mesma taxonomia nas duas):
  - `gifs\pinterest\catalogo.json`: 137 memes BR, emoji 3D, gato meme e GIFs de anime. O campo `texto` diz o que está
    escrito no meme (ex.: "papoi...", "genial", "Véi...", "vai parando", "medo", "dúvida"). **Meme com texto que
    combina com a fala é a melhor escolha.**
  - `gifs\anime\catalogo.json`: 108 GIFs de reação de anime (nekos.best).
- **Formato do card** (`card` no roteiro): `imagem`, `w_px` de 540 a 640 para meme quadrado e de 740 a 820 para GIF
  paisagem, `y` de 0,33 a 0,40 e `anim` `pop` (padrão), `pop+tremida` para raiva ou desespero, ou `pop+sobe`. O
  render já borra e escurece a webcam atrás, desenha a sombra roxa e faz o pop. **`modo: "tela_cheia"`** serve para o
  pico de emoção (meme cobrindo o quadro com push-in, de 1 a 2 s).
- **Não ponha card durante `telas`** (a tela do quiz ou jogo é desenhada por cima e esconde o card). Use os buracos de
  rosto entre as telas.
- Varie: não repita o mesmo asset no mesmo vídeo, alterne meme BR, emoji e anime, e cada card leva o SFX da sua emoção.

---

## 4. ENTREGA: STORYBOARD (um por corte)
Gravar em `<job>\lab\storyboards\<corte_id>.json`:
```json
{
  "corte_id": "C02",
  "planos": [
    {"de": "07:53:48.75", "ate": "07:53:52.05", "plano": "cena_ilustrada",
     "fundo": "irasutoya/fundos/bathroom.png",
     "elementos": [
       {"asset": "kasai/2ORA.png", "papel": "kasai", "entra_em_palavra": "bigode", "animacao": "pop+tremida"},
       {"asset": "irasutoya/objetos/higesori.png", "entra_em_palavra": "tiro", "animacao": "slide_direita"}],
     "fala_citada": false,
     "sfx": [{"arquivo": "sfx/...", "na_palavra": "bigode", "motivo": "tensão: vai raspar"}],
     "regra": "DIRETOR_ARTE 2 (narração → cena_ilustrada)"}
  ],
  "faltando": ["irasutoya: rato assustado"]
}
```

---

## 5. AUTOCHECAGEM
- [ ] Todo trecho narrado virou `cena_ilustrada`, e todo trecho de opinião ou reação ficou em `rosto`
- [ ] Nenhum asset parado: todo elemento tem animação
- [ ] Todo insert tem SFX coerente, e nenhum SFX se repete em sequência (janela de 3)
- [ ] As falas citadas estão marcadas para legenda roxa
- [ ] O momento de maior emoção tem insert em tela cheia
- [ ] Nenhum trecho com mais de ~8 s só de rosto, ~3 literais/min no engraçado, memes na palavra (`na_palavra`), ~1,2 s cada, escolhidos pela atitude, e nenhum card dentro de `telas` (regra 1.3)
- [ ] Nenhum SFX começando em cima de palavra-chave (`avisos_sfx` vazio) e a escuta final sem problema nas junções
- [ ] Não mexi em início ou fim nem em cortes de silêncio
