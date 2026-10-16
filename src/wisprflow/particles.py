"""Indicador de partículas: aparência, física e rasterização (puro, numpy).

O indicador flutuante (``platform/widget.py``) pode ser o orb clássico ou um enxame de
pontos presos a um ponto de ancoragem: ao começar uma captura os pontos surgem perto do
ícone e se juntam nele; a voz os empurra para fora; no processamento giram e mudam de
cor por etapa (transcrevendo → polindo → colado); no fim se dispersam. Em repouso sobra
uma semente de 5 pontos, que é a alça de clique e arraste.

Este módulo não conhece Tk nem Win32: a física trabalha em px lógicos relativos à âncora
e o rasterizador devolve um quadro BGRA pré-multiplicado que a plataforma só exibe.
Protótipo e veredito: branch ``prototipo/indicador-particulas`` (issue #16).
"""

from __future__ import annotations

from dataclasses import dataclass

# ---------------------------------------------------------------------------
# Aparência (preferências do usuário; os padrões moram aqui, o settings referencia)
# ---------------------------------------------------------------------------

STYLES = ("gravidade", "orbitas", "membrana", "orb")  # "orb" = o orb clássico
STYLE_LABELS = {
    "gravidade": "Gravidade",
    "orbitas": "Órbitas",
    "membrana": "Membrana",
    "orb": "Orb clássico",
}
TONES = ("neutra", "discreta", "viva")
TONE_LABELS = {"neutra": "Neutra", "discreta": "Discreta", "viva": "Viva"}

DEFAULT_STYLE = "gravidade"
DEFAULT_TONE = "neutra"
DOT_SIZE_RANGE = (0.4, 1.5)  # multiplicador do tamanho dos pontos
DEFAULT_DOT_SIZE = 0.6
DOT_COUNT_RANGE = (24, 200)
DEFAULT_DOT_COUNT = 120
VOICE_RANGE = (0.0, 2.0)  # reação à voz (0 = os pontos não reagem)
DEFAULT_VOICE = 1.0
GRAVITY_RANGE = (0.4, 2.0)  # força que puxa os pontos para a âncora
DEFAULT_GRAVITY = 1.0


@dataclass(frozen=True)
class Appearance:
    """Como o indicador se apresenta: estilo, cor e ajustes do movimento."""

    style: str = DEFAULT_STYLE
    tone: str = DEFAULT_TONE
    dot_size: float = DEFAULT_DOT_SIZE
    dot_count: int = DEFAULT_DOT_COUNT
    voice: float = DEFAULT_VOICE
    gravity: float = DEFAULT_GRAVITY

    @classmethod
    def from_settings(cls, cfg: dict) -> Appearance:
        """A aparência gravada nas preferências (``settings.load_settings()`` já validou)."""
        return cls(
            style=cfg.get("indicator_style", DEFAULT_STYLE),
            tone=cfg.get("indicator_tone", DEFAULT_TONE),
            dot_size=float(cfg.get("indicator_dot_size", DEFAULT_DOT_SIZE)),
            dot_count=int(cfg.get("indicator_dot_count", DEFAULT_DOT_COUNT)),
            voice=float(cfg.get("indicator_voice", DEFAULT_VOICE)),
            gravity=float(cfg.get("indicator_gravity", DEFAULT_GRAVITY)),
        )

    @property
    def particles(self) -> bool:
        """``False`` para o orb clássico."""
        return self.style != "orb"
