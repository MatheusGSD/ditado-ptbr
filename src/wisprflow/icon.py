"""Glifo de microfone — fonte única do ícone do app.

Desenha, em memória (PIL), um microfone branco sobre um ladrilho arredondado
colorido. O mesmo glifo serve a três lugares (ver `docs/ROADMAP.md`):

  - a **bandeja** do sistema (`app.ICON_IDLE` / `ICON_RECORDING`);
  - o **`.ico`/`.icns`** do executável (gerado no build, ver
    `packaging/WisprflowLocal.spec`);
  - o **atalho de launcher** (`launcher.py` grava um `.ico` por-usuário).

Renderiza em alta resolução e reduz (supersampling + LANCZOS) para bordas suaves
mesmo a 16 px. Pillow é dependência **núcleo** — nada pesado é importado aqui, então
este módulo pode ser usado tanto pela bandeja quanto no momento do build.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

# Paleta (RGBA). Ladrilho colorido + glifo branco = legível em fundo claro e escuro
# (taskbar/Explorer no Windows, dock no mac). O ladrilho azul evita o sumiço de um
# glifo escuro numa barra de tarefas escura.
TILE_IDLE = (56, 97, 191, 255)  # azul/índigo — app aguardando
TILE_RECORDING = (210, 60, 60, 255)  # vermelho — gravando
GLYPH = (255, 255, 255, 255)  # microfone branco

# Resoluções embutidas no .ico (Explorer/atalho/janela escolhem a melhor).
ICO_SIZES = (16, 24, 32, 48, 64, 128, 256)
_SUPERSAMPLE = 4  # desenha 4x maior e reduz → antisserrilhado limpo

# Cores do widget "orb" flutuante (design "a cor pertence só à voz" — ver
# docs/TEMPO_REAL.md §F3). RGB; o alfa é modulado por orb_image.
ORB_COLORS = {
    "idle": (128, 134, 148),  # cinza neutro — app pronto, sem sessão
    "ready": (52, 211, 153),  # verde — mãos-livres ligado, aguardando fala
    "listening": (34, 211, 238),  # ciano — gravando (pulsa pelo RMS da voz)
    "processing": (245, 158, 11),  # âmbar — transcrevendo/polindo
    "error": (239, 68, 68),  # vermelho — falha
}

_CHIP_BASE = (13, 14, 19)  # quase-preto do chip (canvas monocromático do design)
_CHIP_HAIRLINE = (255, 255, 255, 34)  # borda hairline ~13% branco


def mic_image(size: int = 256, tile: tuple = TILE_IDLE, glyph: tuple = GLYPH) -> Image.Image:
    """Microfone branco sobre ladrilho arredondado, RGBA, ``size``×``size``.

    Tudo é proporcional a ``size``, então o mesmo desenho fica nítido de 16 a 256 px.
    """
    s = size * _SUPERSAMPLE
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    # Ladrilho arredondado preenchendo o quadro com uma pequena margem.
    margin = round(s * 0.06)
    radius = round(s * 0.22)
    d.rounded_rectangle([margin, margin, s - margin, s - margin], radius=radius, fill=tile)

    cx = s / 2
    stroke = max(1, round(s * 0.05))

    # Cápsula do microfone (pílula vertical, nitidamente mais alta que larga ~1.5:1,
    # com corpo reto visível entre os topos arredondados — não uma bolinha).
    cap_radius = s * 0.125  # largura = 0.25·s
    cap_top = s * 0.15
    cap_bottom = s * 0.52  # altura = 0.37·s (h/l ≈ 1.5); também é o centro do arco
    d.rounded_rectangle(
        [cx - cap_radius, cap_top, cx + cap_radius, cap_bottom],
        radius=cap_radius,
        fill=glyph,
    )

    # Berço (arco em "U" mais largo que a cápsula, em volta da base dela).
    arc_half = s * 0.20
    arc_box = [cx - arc_half, cap_bottom - arc_half, cx + arc_half, cap_bottom + arc_half]
    d.arc(arc_box, start=0, end=180, fill=glyph, width=stroke)

    # Haste vertical, da ponta do arco até a base.
    stem_top = cap_bottom + arc_half
    stem_bottom = s * 0.85
    d.line([cx, stem_top, cx, stem_bottom], fill=glyph, width=stroke)

    # Base horizontal.
    base_half = s * 0.15
    d.line([cx - base_half, stem_bottom, cx + base_half, stem_bottom], fill=glyph, width=stroke)

    return img.resize((size, size), Image.LANCZOS)


def orb_image(
    size: int, color: tuple, *, glow: float = 0.0, spin: float | None = None
) -> Image.Image:
    """Orb do widget: chip de vidro quase-preto com anel + núcleo saturados dentro.

    Visual do design "a cor pertence só à voz": o canvas é monocromático (chip escuro
    com hairline) e SÓ o anel/núcleo carregam a cor do estado. ``glow`` (0..1) é a
    intensidade da voz/respiração — modula o brilho do anel, o bloom (GaussianBlur,
    bonito porque compõe contra o fundo escuro do chip, não contra a tela) e o raio do
    núcleo. ``spin`` (graus) troca o anel por um ARCO girante — o spinner do estado
    "processando".

    O alfa final é BINÁRIO (0 ou 255): o ``-transparentcolor`` do Tk não tem
    semi-transparência, então qualquer pixel de borda suavizado viraria franja suja —
    todo o antisserrilhado acontece DENTRO do chip, e a borda externa (escura) fica
    dura, imperceptível a 72 px.
    """
    s = size * _SUPERSAMPLE
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    cx = s / 2
    r, g, b = color[:3]
    glow = max(0.0, min(glow, 1.0))

    # Chip: disco quase-preto com um leve "vidro" (centro um tom acima) + hairline.
    chip_r = s * 0.47
    d.ellipse([cx - chip_r, cx - chip_r, cx + chip_r, cx + chip_r], fill=(*_CHIP_BASE, 255))
    inner_r = chip_r * 0.78
    lighter = tuple(min(255, c + 7) for c in _CHIP_BASE)
    d.ellipse([cx - inner_r, cx - inner_r, cx + inner_r, cx + inner_r], fill=(*lighter, 255))
    d.ellipse(
        [cx - chip_r, cx - chip_r, cx + chip_r, cx + chip_r],
        outline=_CHIP_HAIRLINE,
        width=max(1, s // 72),
    )

    # Camada da voz (anel/arco + núcleo), desenhada à parte para gerar o bloom.
    voice = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    vd = ImageDraw.Draw(voice)
    ring_r = chip_r * 0.60
    ring_w = max(2, round(s * 0.032))
    box = [cx - ring_r, cx - ring_r, cx + ring_r, cx + ring_r]
    alpha = int(110 + 145 * glow)
    if spin is None:
        vd.ellipse(box, outline=(r, g, b, alpha), width=ring_w)
    else:
        vd.ellipse(box, outline=(r, g, b, 55), width=ring_w)  # trilho apagado
        vd.arc(box, start=spin, end=spin + 110.0, fill=(r, g, b, 255), width=ring_w)
    core_r = chip_r * (0.14 + 0.16 * glow)
    vd.ellipse([cx - core_r, cx - core_r, cx + core_r, cx + core_r], fill=(r, g, b, 235))

    # Bloom: a própria camada borrada por baixo da nítida (halo suave no vidro).
    bloom = voice.filter(ImageFilter.GaussianBlur(radius=s * (0.015 + 0.03 * glow)))
    img.alpha_composite(bloom)
    img.alpha_composite(voice)

    img = img.resize((size, size), Image.LANCZOS)
    # Alfa binário: fora do chip = 100% transparente; dentro = 100% opaco.
    img.putalpha(img.getchannel("A").point(lambda a: 255 if a >= 128 else 0))
    return img


def write_ico(path, tile: tuple = TILE_IDLE, sizes: tuple = ICO_SIZES) -> Path:
    """Grava um `.ico` multi-resolução em ``path`` (cria a pasta se preciso)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    base = mic_image(max(sizes), tile=tile)
    base.save(path, format="ICO", sizes=[(n, n) for n in sizes])
    return path


def write_icns(path, tile: tuple = TILE_IDLE) -> Path:
    """Grava um `.icns` (macOS) em ``path``. Best-effort — não testado neste repo."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # ICNS exige lados em potência de 2; 1024 cobre telas Retina.
    mic_image(1024, tile=tile).save(path, format="ICNS")
    return path
