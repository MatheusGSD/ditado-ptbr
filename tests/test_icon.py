"""Testes do glifo de microfone (wisprflow.icon).

Lógica pura de imagem (Pillow é dep núcleo) — sem modelo, áudio ou GUI.
"""

from PIL import Image

from wisprflow import icon


def test_mic_image_size_and_mode():
    img = icon.mic_image(64)
    assert img.size == (64, 64)
    assert img.mode == "RGBA"


def test_mic_image_transparente_fora_opaco_dentro():
    """Cantos transparentes (ladrilho arredondado), centro opaco."""
    img = icon.mic_image(64)
    lo, hi = img.getchannel("A").getextrema()
    assert lo == 0  # canto fora do ladrilho
    assert hi == 255  # ladrilho preenchido
    # o canto (0,0) está fora do retângulo arredondado → transparente
    assert img.getpixel((0, 0))[3] == 0


def test_tile_idle_difere_de_recording():
    idle = icon.mic_image(48, tile=icon.TILE_IDLE)
    rec = icon.mic_image(48, tile=icon.TILE_RECORDING)
    assert list(idle.getdata()) != list(rec.getdata())


def test_escalas_pequenas_nao_quebram():
    for n in (16, 24, 32):
        assert icon.mic_image(n).size == (n, n)


# --- orb do widget flutuante ---


def test_orb_image_size_mode_e_alfa():
    img = icon.orb_image(72, icon.ORB_COLORS["idle"])
    assert img.size == (72, 72)
    assert img.mode == "RGBA"
    assert img.getpixel((0, 0))[3] == 0  # canto transparente (é um chip circular)
    assert img.getpixel((36, 36))[3] == 255  # centro opaco


def test_orb_image_alfa_binario():
    """O -transparentcolor do Tk não tem semitransparência → alfa só 0/255."""
    img = icon.orb_image(72, icon.ORB_COLORS["listening"], glow=0.7)
    assert set(img.getchannel("A").getdata()) <= {0, 255}


def test_orb_image_estados_diferem():
    a = icon.orb_image(48, icon.ORB_COLORS["listening"])
    b = icon.orb_image(48, icon.ORB_COLORS["processing"])
    assert list(a.getdata()) != list(b.getdata())


def test_orb_image_glow_altera_pixels():
    off = icon.orb_image(72, icon.ORB_COLORS["idle"], glow=0.0)
    on = icon.orb_image(72, icon.ORB_COLORS["idle"], glow=1.0)
    assert list(off.getdata()) != list(on.getdata())


def test_orb_image_spin_gira_o_arco():
    a = icon.orb_image(72, icon.ORB_COLORS["processing"], spin=0.0)
    b = icon.orb_image(72, icon.ORB_COLORS["processing"], spin=180.0)
    assert list(a.getdata()) != list(b.getdata())  # arco em posições diferentes
    # e o modo spinner difere do anel cheio
    ring = icon.orb_image(72, icon.ORB_COLORS["processing"])
    assert list(a.getdata()) != list(ring.getdata())


def test_orb_image_tamanhos_pequenos():
    for n in (24, 48, 96):
        assert icon.orb_image(n, icon.ORB_COLORS["error"]).size == (n, n)


def test_write_ico_multi_resolucao(tmp_path):
    path = icon.write_ico(tmp_path / "wf.ico")
    assert path.exists() and path.stat().st_size > 0
    with Image.open(path) as im:
        assert im.format == "ICO"
        assert max(im.size) == 256  # carrega a maior por padrão
        # múltiplas resoluções embutidas
        assert (16, 16) in im.info["sizes"]
        assert (256, 256) in im.info["sizes"]
