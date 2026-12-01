"""Cena ilustrada (DNA v3, plano `cena_ilustrada`, referência mestre REF_CLAUDE_TESTE).

Uma cena é um vídeo 1080x1920 sem áudio: fundo irasutoya em tela cheia (levemente desfocado, push-in lento)
+ elementos (chibi do Kasai, personagens irasutoya, props, GIFs) que entram animados em tempos relativos à cena.
Nenhum elemento fica parado (regra do cliente 2026-11-22): todo elemento tem pop/slide/tremida/balanço.

Spec de uma cena:
{"fundo": "irasutoya/fundos/bg_school_room.jpg", "push_in": 0.06, "desfoque": 3,
 "elementos": [{"asset": "imagens/kasai/2ORA.png", "pos": "esquerda", "w": 0.62, "t": 0.0, "ate": null,
                "anim": "pop+tremida", "silhueta": false, "espelhar": false}]}
pos: esquerda | direita | centro | costas_esq | costas_dir | topo | topo_esq | topo_dir | tela_cheia
anim (combináveis com +): pop | slide_esq | slide_dir | sobe | tremida | bob | nenhuma
"""
from __future__ import annotations

import subprocess
from pathlib import Path

W, H = 1080, 1920

# (centro x em fração da largura, base y em fração da altura | None = centro y, largura padrão)
POS = {
    "esquerda": (0.30, 0.93, 0.56), "direita": (0.72, 0.93, 0.56), "centro": (0.50, 0.93, 0.66),
    "costas_esq": (0.16, 1.10, 0.62), "costas_dir": (0.84, 1.10, 0.62),
    "topo": (0.50, None, 0.42), "topo_esq": (0.27, None, 0.30), "topo_dir": (0.75, None, 0.30),
    "tela_cheia": (0.50, None, 1.00),
}
TOPO_Y = {"topo": 0.30, "topo_esq": 0.30, "topo_dir": 0.30, "tela_cheia": 0.50}


def _pop_scale(t0: float) -> str:
    """Escala do pop com overshoot: 0,55 -> 1,10 em 0,12 s -> 1,0 em 0,20 s."""
    u = f"(t-{t0:.3f})"
    return (f"if(lt({u},0),0.55,if(lt({u},0.12),0.55+0.55*{u}/0.12,"
            f"if(lt({u},0.20),1.10-0.10*({u}-0.12)/0.08,1)))")


def scene_filter(spec: dict, dur: float, assets: Path, first_input: int) -> tuple[list[str], list[str], str]:
    """Devolve (inputs ffmpeg, partes do filtro, rótulo de saída). Os inputs começam em first_input."""
    inputs: list[str] = []
    fc: list[str] = []
    n = first_input
    bg = assets / spec["fundo"]
    push = float(spec.get("push_in", 0.06))
    blur = int(spec.get("desfoque", 3))
    inputs += ["-loop", "1", "-framerate", "30", "-t", f"{dur:.3f}", "-i", str(bg)]
    # cobre 1080x1920 (fundos são paisagem: corta as laterais) e aproxima devagar
    fc.append(f"[{n}:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
              f"{'boxblur=%d:1,' % blur if blur else ''}"
              f"scale=w='trunc({W}*(1+{push:.3f}*t/{max(dur, 0.1):.3f})/2)*2':h=-2:eval=frame,"
              f"crop={W}:{H},setsar=1,format=yuv420p[bg{n}]")
    last = f"bg{n}"
    n += 1
    for k, el in enumerate(spec.get("elementos", [])):
        path = assets / el["asset"]
        pos = el.get("pos", "centro")
        cx, base, wdef = POS.get(pos, POS["centro"])
        wpx = int(W * float(el.get("w", wdef))) // 2 * 2
        t0 = float(el.get("t", 0.0))
        t1 = float(el["ate"]) if el.get("ate") is not None else dur + 1
        anim = str(el.get("anim", "pop")).split("+")
        if path.suffix.lower() == ".gif":
            inputs += ["-ignore_loop", "0", "-t", f"{dur:.3f}", "-i", str(path)]
            pre = f"[{n}:v]fps=30,setpts=PTS-STARTPTS+{t0:.3f}/TB,"
        else:
            inputs += ["-loop", "1", "-framerate", "30", "-t", f"{dur:.3f}", "-i", str(path)]
            pre = f"[{n}:v]"
        chain = pre + "format=rgba"
        if el.get("espelhar"):
            chain += ",hflip"
        if el.get("silhueta"):  # contraplano: pessoa de costas vira sombra escura
            chain += ",colorchannelmixer=rr=0.08:gg=0:bb=0:gr=0:rg=0:br=0:rb=0:bg=0:gb=0.08:bb=0.1"
        if "pop" in anim:
            chain += f",scale=w='trunc({wpx}*{_pop_scale(t0)}/2)*2':h=-2:eval=frame"
        else:
            chain += f",scale={wpx}:-2"
        fc.append(chain + f"[el{k}]")
        # posição (expressões do overlay: w/h = tamanho do elemento no frame)
        x = f"{cx * W:.1f}-w/2"
        y = f"{base * H:.1f}-h" if base is not None else f"{TOPO_Y.get(pos, 0.3) * H:.1f}-h/2"
        u = f"(t-{t0:.3f})"
        if "slide_esq" in anim:
            x += f"-1100*max(0,1-{u}/0.22)"
        if "slide_dir" in anim:
            x += f"+1100*max(0,1-{u}/0.22)"
        if "sobe" in anim:
            y += f"+900*max(0,1-{u}/0.25)"
        if "tremida" in anim:
            x += f"+11*sin({u}*73)"
            y += f"+5*sin({u}*59)"
        if "bob" in anim:
            y += f"+9*sin({u}*5.5)"
        fc.append(f"[{last}][el{k}]overlay=x='{x}':y='{y}':eof_action=pass:"
                  f"enable='between(t,{t0:.3f},{t1:.3f})'[sc{k}]")
        last = f"sc{k}"
        n += 1
    return inputs, fc, last


def render_scene(spec: dict, dur: float, out: Path, assets: Path, ffmpeg: str = "ffmpeg") -> Path:
    inputs, fc, last = scene_filter(spec, dur, assets, 0)
    fc.append(f"[{last}]format=yuv420p[vout]")
    graph = out.with_suffix(".filtro.txt")
    graph.write_text(";".join(fc), encoding="utf-8")
    cp = subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", *inputs, "-/filter_complex", str(graph),
                         "-map", "[vout]", "-t", f"{dur:.3f}", "-r", "30", "-c:v", "libx264", "-preset", "veryfast",
                         "-crf", "17", "-pix_fmt", "yuv420p", str(out)],
                        capture_output=True, text=True, encoding="utf-8", errors="replace")
    if cp.returncode != 0:
        raise RuntimeError("cena falhou:\n" + "\n".join(cp.stderr.strip().splitlines()[-10:]))
    return out
