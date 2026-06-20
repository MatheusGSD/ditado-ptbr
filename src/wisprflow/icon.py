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

from PIL import Image, ImageDraw

# Paleta (RGBA). Ladrilho colorido + glifo branco = legível em fundo claro e escuro
# (taskbar/Explorer no Windows, dock no mac). O ladrilho azul evita o sumiço de um
# glifo escuro numa barra de tarefas escura.
TILE_IDLE = (56, 97, 191, 255)  # azul/índigo — app aguardando
TILE_RECORDING = (210, 60, 60, 255)  # vermelho — gravando
GLYPH = (255, 255, 255, 255)  # microfone branco

# Resoluções embutidas no .ico (Explorer/atalho/janela escolhem a melhor).
ICO_SIZES = (16, 24, 32, 48, 64, 128, 256)
_SUPERSAMPLE = 4  # desenha 4x maior e reduz → antisserrilhado limpo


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
