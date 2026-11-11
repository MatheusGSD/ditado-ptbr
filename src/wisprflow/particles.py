"""Indicador de partículas: aparência, física e rasterização (puro, numpy).

O indicador flutuante (``platform/widget.py``) pode ser o orb clássico ou um enxame de
pontos presos a um ponto de ancoragem: ao começar uma captura os pontos surgem perto do
ícone e se juntam nele; a voz os empurra para fora; no processamento giram e mudam de
cor por etapa (transcrevendo → polindo → colado); no fim se dispersam. Em repouso sobra
uma semente de 5 pontos, que é a alça de clique e arraste.

Este módulo não conhece Tk nem Win32: a física trabalha em px lógicos relativos à âncora
(:class:`Swarm`) e o rasterizador (:class:`Raster`) devolve um quadro BGRA
pré-multiplicado — o formato que a janela em camadas do Windows exibe sem conversão.
Protótipo e veredito: branch ``prototipo/indicador-particulas`` (issue #16).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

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


# ---------------------------------------------------------------------------
# Constantes do movimento e da cor
# ---------------------------------------------------------------------------

TAU = 2 * math.pi
STATES = ("idle", "ready", "listening", "processing", "error")  # os mesmos do orb
STAGES = ("transcribing", "polishing", "pasted")  # etapas dentro de "processing"
N_BANDS = 7

# Geometria, em px lógicos ao redor da âncora.
SPAWN_RADIUS = (110.0, 170.0)  # os pontos surgem nesta coroa ("perto do ícone")
REACH = 196.0  # meia-largura da área desenhada: cobre a chegada e a dispersão
HIT_RADIUS = 22.0  # alça invisível (alfa 1/255) que recebe clique e arraste
PASTED_HOLD_S = 0.6  # "colado" segura o quadro verde antes de dispersar

# Cores por estado/etapa (RGB). O indicador flutua sobre qualquer fundo: os pontos usam
# tons claros e o rasterizador põe um halo escuro em volta, legível no claro e no escuro.
PALETTE = {
    "idle": (148, 163, 184),
    "ready": (52, 211, 153),
    "listening": (34, 211, 238),
    "transcribing": (167, 139, 250),
    "polishing": (251, 191, 36),
    "pasted": (74, 222, 128),
    "error": (248, 113, 113),
    "neutral": (238, 241, 246),
}
# Quanto cada tom puxa a cor para o neutro — (calmo, processando, erro) — e o brilho.
# O erro guarda mais cor para continuar reconhecível.
TONE_MIX = {
    "neutra": (0.92, 0.7, 0.4, 0.0),
    "discreta": (0.6, 0.4, 0.2, 0.5),
    "viva": (0.0, 0.0, 0.0, 1.0),
}

_GOLDEN = 2.399963  # ângulo áureo: distribui os pontos num disco sem padrão visível
_FADE = {"gravidade": 0.6, "orbitas": 0.7, "membrana": 0.9}


def _ease(dt: float, tau: float) -> float:
    return 1.0 - math.exp(-dt / tau)


def pseudo_bands(level: float, t: float) -> np.ndarray:
    """Faixas inventadas a partir só do volume (quando o áudio não traz faixas)."""
    i = np.arange(N_BANDS)
    wobble = 0.6 + 0.4 * np.sin(TAU * (1.1 + 0.23 * i) * t + i * 1.7)
    return level * wobble * (1 - 0.35 * np.abs(i - 3) / 3)


@dataclass
class Frame:
    """O que desenhar: pontos (px lógicos relativos à âncora) e o anel de hover."""

    x: np.ndarray
    y: np.ndarray
    r: np.ndarray  # raio, px lógicos
    rgb: np.ndarray  # (n, 3), 0..255
    a: np.ndarray  # opacidade 0..1
    glow: float  # brilho colorido em volta (0 = nenhum)
    ring: float  # opacidade do anel de hover (0 = sem anel)
    ring_rgb: tuple = PALETTE["idle"]


# ---------------------------------------------------------------------------
# Física
# ---------------------------------------------------------------------------


class Swarm:
    """Enxame preso à âncora (0, 0). Unidades: px lógicos e segundos.

    O widget só informa o estado (``set_state``/``set_stage``), a voz (``feed``) e o
    hover, e chama ``update`` a cada quadro; as transições (juntar, dispersar, segurar o
    "colado") são decididas aqui.
    """

    def __init__(self, appearance: Appearance | None = None, seed: int | None = None) -> None:
        self._rng = np.random.default_rng(seed)
        self.t = 0.0
        self.state = "idle"
        self._requested = "idle"
        self._stage = "transcribing"
        self._polished = False  # esta rodada passou pelo polimento (rampa de 3 cores)
        self._hold_until = -1.0
        self.w = {s: (1.0 if s == "idle" else 0.0) for s in STATES}
        self._stage_pos = 0.0  # 0 transcrevendo, 1 polindo, 2 colado (suavizado)
        self._level_in, self._bands_in = 0.0, None
        self.level = 0.0
        self.bands = np.zeros(N_BANDS)
        self.rot = 0.0
        self.seed_vis = 1.0
        self.hover = 0.0
        self._hovering = False
        self._waves: list[tuple[float, float]] = []  # membrana: (início, amplitude)
        self._last_wave = -1.0
        self.appearance = Appearance()
        self._style = DEFAULT_STYLE
        self.n = 0
        self._alloc(0)
        self.configure(appearance or Appearance())

    # --- entradas ---

    def configure(self, appearance: Appearance) -> None:
        """Aplica estilo/quantidade/tamanho; pontos já na tela continuam onde estão."""
        style = appearance.style if appearance.particles else DEFAULT_STYLE
        resized = appearance.dot_count != self.n
        self.appearance = appearance
        if resized:
            self._resize(appearance.dot_count)
        if resized or style != self._style:
            self._style = style
            self._layout(style)

    def set_state(self, state: str) -> None:
        if state in STATES:
            self._requested = state

    def set_stage(self, stage: str) -> None:
        if stage not in STAGES:
            return
        self._stage = stage
        if stage == "polishing":
            self._polished = True
        if stage == "pasted":
            self._hold_until = self.t + PASTED_HOLD_S

    def feed(self, level: float, bands=None) -> None:
        """Último nível de voz (0..1) e, se houver, as 7 faixas (0..1)."""
        self._level_in = level
        self._bands_in = None if bands is None else np.asarray(bands, dtype=float)

    def set_hover(self, hovering: bool) -> None:
        self._hovering = bool(hovering)

    # --- leitura ---

    @property
    def active(self) -> int:
        """Pontos na tela (chegando, juntos ou saindo)."""
        return int(np.count_nonzero(self.mode))

    @property
    def animating(self) -> bool:
        """``False`` quando parado em repouso: o quadro não muda e não precisa redesenhar."""
        if self.state != "idle" or self._requested != "idle" or self.active:
            return True
        settled = self.w["idle"] > 0.999 and self.seed_vis > 0.999
        return not (settled and self.hover in (0.0, 1.0))

    # --- passo ---

    def update(self, dt: float) -> None:
        dt = min(max(dt, 1e-4), 0.05)
        self.t += dt
        self._apply_state()
        self._smooth(dt)
        self._step(dt)

    def _apply_state(self) -> None:
        want = self._requested
        if want in ("idle", "ready") and self.t < self._hold_until:
            want = "processing"  # o verde do "colado" aparece antes da dispersão
        if want == self.state:
            return
        old, self.state = self.state, want
        if old == "idle":
            self._gather()
        if want == "idle":
            self._release()
        if old == "processing":  # a próxima rodada começa transcrevendo
            self._stage, self._polished = "transcribing", False
        if want == "processing":
            self._stage_pos = float(STAGES.index(self._stage))

    def _smooth(self, dt: float) -> None:
        k = _ease(dt, 0.14)
        for s in STATES:
            self.w[s] += ((1.0 if s == self.state else 0.0) - self.w[s]) * k
        if self.state == "processing":  # fora dele a cor da etapa fica parada enquanto some
            target = STAGES.index(self._stage)
            self._stage_pos += (target - self._stage_pos) * _ease(dt, 0.25)
        level = self._level_in if self.state in ("listening", "ready") else 0.0
        bands = self._bands_in if self._bands_in is not None else pseudo_bands(level, self.t)
        if self.state not in ("listening", "ready"):
            bands = np.zeros(N_BANDS)
        att, dec = _ease(dt, 0.03), _ease(dt, 0.18)
        self.level += (level - self.level) * (att if level > self.level else dec)
        up = bands > self.bands
        self.bands += (bands - self.bands) * np.where(up, att, dec)
        self.seed_vis += ((1.0 if self.state == "idle" else 0.0) - self.seed_vis) * _ease(dt, 0.2)
        self.hover += ((1.0 if self._hovering else 0.0) - self.hover) * _ease(dt, 0.1)
        if abs(self.hover - round(self.hover)) < 1e-3:
            self.hover = float(round(self.hover))
        e, pr, rd = self.w["listening"], self.w["processing"], self.w["ready"]
        self.rot += dt * (0.25 * rd + 3.2 * pr + 0.5 * e * self.level)

    # --- vida dos pontos ---

    def _alloc(self, n: int) -> None:
        z = lambda: np.zeros(n)  # noqa: E731
        self.x, self.y, self.vx, self.vy, self.alpha = z(), z(), z(), z(), z()
        self.born, self.out_t, self.delay = z(), z(), z()
        self.hx, self.hy, self.r0, self.th, self.om, self.jr = z(), z(), z(), z(), z(), z()
        self.wave = z()
        self.mode = np.zeros(n, dtype=np.int8)  # 0 fora, 1 vindo/junto, 2 saindo
        self.band = np.zeros(n, dtype=np.int64)
        self.shell = np.zeros(n, dtype=np.int64)
        self.phase = self._rng.random(n) * 1000
        self.size = 1.1 + self._rng.random(n) * 1.1

    def _resize(self, n: int) -> None:
        old = {
            k: getattr(self, k)
            for k in (
                "x",
                "y",
                "vx",
                "vy",
                "alpha",
                "born",
                "out_t",
                "delay",
                "mode",
                "phase",
                "size",
            )
        }
        keep = min(n, self.n)
        self._alloc(n)
        for k, arr in old.items():
            getattr(self, k)[:keep] = arr[:keep]
        self.n = n
        if self.state != "idle" and n > keep:
            self._spawn(np.arange(keep, n))

    def _layout(self, style: str) -> None:
        n = self.n
        i = np.arange(n)
        if style == "orbitas":
            n0, n1 = round(n * 0.2), round(n * 0.33)
            shell = np.where(i < n0, 0, np.where(i < n0 + n1, 1, 2))
            first = np.array([0, n0, n0 + n1])[shell]
            count = np.array([max(n0, 1), max(n1, 1), max(n - n0 - n1, 1)])[shell]
            self.shell = shell
            self.th = (i - first) / count * TAU + (self._rng.random(n) - 0.5) * 0.25
            self.om = np.array([2.3, -1.5, 0.95])[shell] * (0.9 + self._rng.random(n) * 0.2)
            self.jr = self._rng.random(n) * 2 - 1
        elif style == "membrana":
            pts = _lattice(n, 27.0)
            self.hx, self.hy = pts[:, 0].copy(), pts[:, 1].copy()
            self.r0 = np.hypot(self.hx, self.hy)
            ang = np.arctan2(self.hy, self.hx)
            self.band = np.rint((1 - np.abs(((ang + math.pi) / TAU) * 2 - 1)) * 6).astype(np.int64)
        else:  # gravidade
            c = 22.0 / math.sqrt(max(n, 1))
            r = c * np.sqrt(i + 0.5)
            self.hx, self.hy = r * np.cos(i * _GOLDEN), r * np.sin(i * _GOLDEN)
            self.band = self._rng.integers(0, N_BANDS, n)

    def _spin(self, idx: np.ndarray) -> np.ndarray:
        k = len(idx)
        sign = np.where(self._rng.random(k) < 0.5, -1.0, 1.0)
        if self._style == "orbitas":
            return np.sign(self.om[idx]) * (380 + self._rng.random(k) * 220)
        if self._style == "membrana":
            return sign * (60 + self._rng.random(k) * 90)
        return sign * (80 + self._rng.random(k) * 160)

    def _spawn(self, idx: np.ndarray) -> None:
        k = len(idx)
        if not k:
            return
        ang = self._rng.random(k) * TAU
        rad = SPAWN_RADIUS[0] + self._rng.random(k) * (SPAWN_RADIUS[1] - SPAWN_RADIUS[0])
        x, y = rad * np.cos(ang), rad * np.sin(ang)
        ux, uy = -x / rad, -y / rad  # para dentro
        tang = self._spin(idx)
        self.x[idx], self.y[idx] = x, y
        self.vx[idx] = ux * 160 - uy * tang
        self.vy[idx] = uy * 160 + ux * tang
        self.born[idx] = self.t + self._rng.random(k) * 0.28
        self.alpha[idx] = 0.0
        self.mode[idx] = 1

    def _gather(self) -> None:
        leaving = self.mode == 2
        self.mode[leaving] = 1  # quem estava saindo volta de onde está
        self.born[leaving] = self.t
        self._spawn(np.flatnonzero(self.mode == 0))

    def _release(self) -> None:
        coming = (self.mode == 1) & (self.born > self.t)
        self.mode[coming] = 0
        idx = np.flatnonzero(self.mode == 1)
        if not len(idx):
            return
        self.mode[idx] = 2
        self.out_t[idx] = self.t
        k = len(idx)
        x, y = self.x[idx], self.y[idx]
        r = np.maximum(np.hypot(x, y), 1e-6)
        if self._style == "orbitas":
            s = np.where(self.om[idx] >= 0, 1.0, -1.0)
            sp = 220 + self._rng.random(k) * 200
            self.vx[idx] = (-y / r) * s * sp + (x / r) * 80
            self.vy[idx] = (x / r) * s * sp + (y / r) * 80
        elif self._style == "membrana":
            self.delay[idx] = self.r0[idx] / 27 * 0.3  # evapora de fora para dentro
            self.vx[idx] = (self._rng.random(k) - 0.5) * 50
            self.vy[idx] = -(40 + self._rng.random(k) * 50)
        else:
            ang = np.where(r > 0.5, np.arctan2(y, x), self._rng.random(k) * TAU)
            sp = 180 + self._rng.random(k) * 240
            self.vx[idx] = np.cos(ang) * sp + (self._rng.random(k) - 0.5) * 60
            self.vy[idx] = np.sin(ang) * sp + (self._rng.random(k) - 0.5) * 60

    # --- forças ---

    def _seek(self, tx, ty, ks: float, kv: float):
        dx, dy = tx - self.x, ty - self.y
        d = np.maximum(np.hypot(dx, dy), 1e-6)
        sp = np.minimum(2600.0, d * ks)
        return (dx / d * sp - self.vx) * kv, (dy / d * sp - self.vy) * kv

    def _forces(self, dt: float):
        ap = self.appearance
        e, pr, rd = self.w["listening"], self.w["processing"], self.w["ready"]
        g, voice, t = ap.gravity, ap.voice, self.t
        if self._style == "orbitas":
            spans = (slice(4, 7), slice(2, 4), slice(0, 2))
            ex_shell = np.array([self.bands[s].mean() for s in spans]) * e * voice
            ex = ex_shell[self.shell]
            self.th += self.om * (1 + 1.4 * pr + 0.6 * ex) * dt
            r0 = np.array([9.0, 17.0, 26.0])[self.shell] * (1 - 0.18 * rd)
            wob = np.sin(self.th * 3 + t * 6) * ex * 5 + self.jr * e * self.level * voice * 4
            rad = r0 * (1 + 0.75 * ex) + wob
            tx, ty = rad * np.cos(self.th), rad * np.sin(self.th)
            if pr > 0.01:  # processando: as órbitas se inclinam como um átomo
                ty = ty * (1 - 0.65 * pr)
                tilt = self.shell * (TAU / 6) + t * 0.5 * pr
                c, s = np.cos(tilt), np.sin(tilt)
                tx, ty = tx * c - ty * s, tx * s + ty * c
            return self._seek(tx, ty, 9 * g, 10 * g)
        if self._style == "membrana":
            amp = e * self.level * voice
            if amp > 0.08 and t - self._last_wave > 0.11:
                self._waves.append((t, amp))
                self._last_wave = t
            if pr > 0.3 and t - self._last_wave > 0.45:
                self._waves.append((t, 0.35 * pr))
                self._last_wave = t
            if rd > 0.5 and t - self._last_wave > 1.8:
                self._waves.append((t, 0.18))
                self._last_wave = t
            self._waves = [w for w in self._waves if t - w[0] < 1.6][-24:]
            d = np.zeros(self.n)
            for t0, a in self._waves:
                age = t - t0
                front = self.r0 - age * 62
                d += a * np.exp(-(front * front) / 40.5) * math.exp(-age / 0.9)
            d *= 8 * (0.55 + 0.9 * self.bands[self.band] * e * voice + 0.5 * (1 - e))
            self.wave = d
            sc = 1 - 0.18 * rd
            c, s = math.cos(self.rot), math.sin(self.rot)
            bx = (self.hx * c - self.hy * s) * sc
            by = (self.hx * s + self.hy * c) * sc
            r = np.maximum(np.hypot(bx, by), 1.0)
            return self._seek(bx + bx / r * d, by + by / r * d, 10 * g, 11 * g)
        # gravidade: a voz empurra para fora; a gravidade puxa de volta
        lv = self.bands[self.band] * voice
        level = self.level * voice
        scale = (
            1 + e * (0.5 * level + 1.2 * lv) + rd * 0.07 * np.sin(t * 1.6 + self.phase) - pr * 0.3
        )
        c, s = math.cos(self.rot), math.sin(self.rot)
        hx = (self.hx * c - self.hy * s) * scale
        hy = (self.hx * s + self.hy * c) * scale
        ax, ay = self._seek(hx, hy, 6 * g, 8 * g)
        r = np.maximum(np.hypot(self.x, self.y), 1.0)
        ux, uy = self.x / r, self.y / r
        noise = 0.5 + 0.5 * np.sin(t * 3 * 1.7 + self.phase * 13.1) * np.sin(
            t * 3 * 2.9 + self.phase * 7.3
        )
        kick = e * lv * 900 * (0.35 + 0.65 * noise)
        swirl = e * level * 650 * np.sin(t * 1.3 + self.phase * 7)
        return ax + ux * kick - uy * swirl, ay + uy * kick + ux * swirl

    def _repel(self, live: np.ndarray, dt: float) -> None:
        """Gás: os pontos se afastam de perto, mais quando a voz está forte."""
        idx = np.flatnonzero(live)
        if len(idx) < 2:
            return
        strength = (0.25 + 3 * self.w["listening"] * self.level * self.appearance.voice) * 700
        radius = 7.0
        x, y = self.x[idx], self.y[idx]
        dx = x[:, None] - x[None, :]
        dy = y[:, None] - y[None, :]
        d = np.hypot(dx, dy)
        near = (d < radius) & (d > 0.1)
        f = np.where(near, strength * (1 - d / radius) / np.maximum(d, 0.1), 0.0)
        self.vx[idx] += (dx * f).sum(axis=1) * dt
        self.vy[idx] += (dy * f).sum(axis=1) * dt

    def _step(self, dt: float) -> None:
        if not self.n:
            return
        live = (self.mode == 1) & (self.born <= self.t)
        if live.any():
            ax, ay = self._forces(dt)
            er = self.w["error"]
            if er > 0.01:
                ax = ax + (self._rng.random(self.n) - 0.5) * 2600 * er
                ay = ay + (self._rng.random(self.n) - 0.5) * 2600 * er
            self.vx[live] += ax[live] * dt
            self.vy[live] += ay[live] * dt
            sp = np.hypot(self.vx, self.vy)
            fast = live & (sp > 3200)
            self.vx[fast] *= 3200 / sp[fast]
            self.vy[fast] *= 3200 / sp[fast]
            self.x[live] += self.vx[live] * dt
            self.y[live] += self.vy[live] * dt
            self.alpha[live] = np.minimum(1.0, self.alpha[live] + dt / 0.3)
            if self._style == "gravidade":
                self._repel(live, dt)
        out = self.mode == 2
        if out.any():
            if self._style == "membrana":
                moving = out & (self.t - self.out_t >= self.delay)
                self.vy[moving] -= 30 * dt
                self.vx[moving] += np.sin(self.t * 4 + self.phase[moving]) * 20 * dt
            else:
                moving = out
                drag = math.exp(-(0.8 if self._style == "orbitas" else 1.6) * dt)
                self.vx[out] *= drag
                self.vy[out] *= drag
            self.x[moving] += self.vx[moving] * dt
            self.y[moving] += self.vy[moving] * dt
            self.alpha[moving] -= dt / _FADE[self._style]
            gone = out & (self.alpha <= 0)
            self.alpha[gone] = 0.0
            self.mode[gone] = 0

    # --- quadro ---

    def frame(self) -> Frame:
        """Pontos visíveis (partículas + semente) com cor, tamanho e opacidade."""
        ap = self.appearance
        calm, proc, err, glow = TONE_MIX.get(ap.tone, TONE_MIX[DEFAULT_TONE])
        neutral = np.array(PALETTE["neutral"], dtype=float)
        vis = (self.mode != 0) & (self.born <= self.t) & (self.alpha > 0.01)
        idx = np.flatnonzero(vis)
        x, y = self.x[idx], self.y[idx]
        ang = np.arctan2(y, x)
        w = self.w
        base = sum(
            w[s] * np.array(PALETTE[s], dtype=float)
            for s in ("idle", "ready", "listening", "error")
        )
        rgb = np.tile(base, (len(idx), 1))
        if w["processing"] > 1e-3:
            wave = np.sin(ang - self.t * 4.2)
            s = np.clip(self._stage_pos + 0.38 * wave, 0, 2)[:, None]
            tr, po, pa = (np.array(PALETTE[k], dtype=float) for k in STAGES)
            if self._polished:  # violeta → âmbar → verde, fluindo em volta da âncora
                ramp = np.where(s < 1, tr + (po - tr) * s, po + (pa - po) * (s - 1))
            else:
                ramp = tr + (pa - tr) * (s / 2)
            rgb += w["processing"] * ramp
        pull = (
            calm * (w["idle"] + w["ready"] + w["listening"])
            + proc * w["processing"]
            + err * w["error"]
        )
        rgb = rgb * (1 - pull) + neutral * pull
        shimmer = 1 - w["processing"] * 0.45 * (0.5 - 0.5 * np.sin(ang - self.t * 4.2))
        a = self.alpha[idx] * shimmer
        r = self._radii(idx) * ap.dot_size

        if self.seed_vis > 0.01:  # semente: 5 pontos parados, a alça visível em repouso
            k = np.arange(5)
            rad = 5 + 2.5 * self.hover
            sx, sy = (
                rad * np.cos(k / 5 * TAU - math.pi / 2),
                rad * np.sin(k / 5 * TAU - math.pi / 2),
            )
            idle = np.array(PALETTE["idle"], dtype=float)
            seed_rgb = idle * (1 - calm) + neutral * calm
            x, y = np.concatenate([x, sx]), np.concatenate([y, sy])
            rgb = np.vstack([rgb, np.tile(seed_rgb, (5, 1))])
            a = np.concatenate([a, np.full(5, (0.75 + 0.25 * self.hover) * self.seed_vis)])
            r = np.concatenate([r, np.full(5, (1.6 + 0.4 * self.hover) * max(0.75, ap.dot_size))])
        return Frame(x=x, y=y, r=r, rgb=rgb, a=a, glow=glow, ring=0.3 * self.hover)

    def _radii(self, idx: np.ndarray) -> np.ndarray:
        e, voice = self.w["listening"], self.appearance.voice
        if self._style == "membrana":
            return 1.45 * (1 + 0.08 * np.minimum(self.wave[idx], 6))
        if self._style == "orbitas":
            return self.size[idx] * (1 + 0.5 * e * self.level * voice)
        return self.size[idx] * (1 + 0.7 * e * self.bands[self.band[idx]] * voice)


def _lattice(n: int, radius: float) -> np.ndarray:
    """``n`` pontos de uma malha hexagonal dentro de um disco, do centro para fora."""
    step = math.sqrt(math.pi * radius * radius / (max(n, 1) * 0.866))
    pts = np.zeros((0, 2))
    for _ in range(12):
        rows = math.ceil(radius / (step * 0.866)) + 1
        r = np.arange(-rows, rows + 1)
        y = r * step * 0.866
        x = np.arange(-radius - step, radius + step + 1e-9, step)
        gx = x[None, :] + np.where(r % 2 == 1, step / 2, 0.0)[:, None]
        gy = np.broadcast_to(y[:, None], gx.shape)
        cand = np.stack([gx.ravel(), gy.ravel()], axis=1)
        pts = cand[np.hypot(cand[:, 0], cand[:, 1]) <= radius + step * 0.5]
        if len(pts) >= n:
            break
        step *= 0.94
    order = np.argsort(np.hypot(pts[:, 0], pts[:, 1]), kind="stable")
    pts = pts[order][:n]
    if len(pts) < n:  # não acontece na prática; completa no centro
        pts = np.vstack([pts, np.zeros((n - len(pts), 2))])
    return pts


# ---------------------------------------------------------------------------
# Rasterização
# ---------------------------------------------------------------------------

_HALO_PX = 1.2  # px lógicos de halo escuro em volta de cada ponto
_HALO_ALPHA = 0.38


class Raster:
    """Desenha um :class:`Frame` num quadro BGRA pré-multiplicado de ``size`` px.

    A âncora fica no centro. Só a região tocada (pontos + alça) é limpa e redesenhada a
    cada quadro; o resto do buffer continua zerado (transparente e clicável através).
    A alça invisível em volta da âncora tem alfa 1/255: recebe clique e arraste sem
    aparecer.
    """

    def __init__(self, size: int, scale: float) -> None:
        self.size, self.scale = int(size), float(scale)
        self.buf = np.zeros((self.size, self.size, 4), dtype=np.uint8)
        self._dirty: tuple[int, int, int, int] | None = None
        self._sprites: dict = {}
        c = self.size / 2
        hr = HIT_RADIUS * self.scale
        x0, x1 = max(0, int(c - hr - 1)), min(self.size, int(c + hr + 2))
        yy, xx = np.mgrid[x0:x1, x0:x1]
        disc = np.hypot(xx + 0.5 - c, yy + 0.5 - c) <= hr
        self._hit = (x0, x1, disc.astype(np.uint8))

    def draw(self, frame: Frame) -> np.ndarray:
        s, c = self.scale, self.size / 2
        px, py = c + frame.x * s, c + frame.y * s
        rad = np.maximum(frame.r * s, 0.35)
        reach = rad * (3.6 if frame.glow > 0 else 1.0) + _HALO_PX * s + 2
        hx0, hx1, _ = self._hit
        box = [hx0, hx0, hx1, hx1]
        if len(px):
            box = [
                min(box[0], int(np.floor((px - reach).min()))),
                min(box[1], int(np.floor((py - reach).min()))),
                max(box[2], int(np.ceil((px + reach).max())) + 1),
                max(box[3], int(np.ceil((py + reach).max())) + 1),
            ]
        if frame.ring > 0.01:
            rr = int(HIT_RADIUS * s + 3)
            box = [
                min(box[0], int(c) - rr),
                min(box[1], int(c) - rr),
                max(box[2], int(c) + rr + 1),
                max(box[3], int(c) + rr + 1),
            ]
        x0, y0 = max(0, box[0]), max(0, box[1])
        x1, y1 = min(self.size, box[2]), min(self.size, box[3])
        if self._dirty:
            dx0, dy0, dx1, dy1 = self._dirty
            self.buf[dy0:dy1, dx0:dx1] = 0
        work = np.zeros((y1 - y0, x1 - x0, 4), dtype=np.float32)  # RGBA pré-multiplicado 0..1
        if frame.ring > 0.01:
            mask = self._ring(HIT_RADIUS * s)
            self._blit(work, x0, y0, c, c, mask, np.array(frame.ring_rgb) / 255, frame.ring)
        order = np.argsort(frame.a, kind="stable")  # os mais apagados por baixo
        halo = _HALO_PX * s
        for i in order:  # 1) halo escuro: lê sobre fundo claro
            self._blit(
                work,
                x0,
                y0,
                px[i],
                py[i],
                self._disc(rad[i] + halo),
                _BLACK,
                frame.a[i] * _HALO_ALPHA,
            )
        if frame.glow > 0:  # 2) brilho colorido (tons Discreta/Viva)
            for i in order:
                self._blit(
                    work,
                    x0,
                    y0,
                    px[i],
                    py[i],
                    self._glow(rad[i]),
                    frame.rgb[i] / 255,
                    frame.a[i] * 0.16 * frame.glow,
                )
        for i in order:  # 3) o ponto
            self._blit(
                work, x0, y0, px[i], py[i], self._disc(rad[i]), frame.rgb[i] / 255, frame.a[i]
            )
        out = np.clip(work[..., (2, 1, 0, 3)] * 255 + 0.5, 0, 255).astype(np.uint8)
        self.buf[y0:y1, x0:x1] = out
        hx0, hx1, hit = self._hit
        region = self.buf[hx0:hx1, hx0:hx1, 3]
        np.maximum(region, hit, out=region)
        self._dirty = (x0, y0, x1, y1)
        return self.buf

    # --- sprites (máscaras de cobertura 0..1, com deslocamento subpixel de 1/4) ---

    @staticmethod
    def _blit(work, ox, oy, cx, cy, sprite, rgb, alpha) -> None:
        if alpha <= 0.002:
            return
        mask, m = sprite
        ix, iy = int(math.floor(cx)), int(math.floor(cy))
        qx, qy = int((cx - ix) * 4), int((cy - iy) * 4)
        mask = mask[qy][qx]
        h, w = mask.shape
        top, left = iy - m - oy, ix - m - ox
        y0, x0 = max(0, top), max(0, left)
        y1, x1 = min(work.shape[0], top + h), min(work.shape[1], left + w)
        if y1 <= y0 or x1 <= x0:
            return
        a = mask[y0 - top : y1 - top, x0 - left : x1 - left] * alpha
        dst = work[y0:y1, x0:x1]
        keep = 1 - a
        dst[..., 0] = rgb[0] * a + dst[..., 0] * keep
        dst[..., 1] = rgb[1] * a + dst[..., 1] * keep
        dst[..., 2] = rgb[2] * a + dst[..., 2] * keep
        dst[..., 3] = a + dst[..., 3] * keep

    def _sprite(self, kind: str, radius: float, fn):
        key = (kind, round(radius * 4))
        hit = self._sprites.get(key)
        if hit is None:
            r = key[1] / 4
            m = int(math.ceil(r * (3.6 if kind == "glow" else 1.0))) + 2
            grid = np.arange(2 * m + 1) + 0.5
            masks = []
            for qy in range(4):
                row = []
                for qx in range(4):
                    dx = grid[None, :] - (m + qx / 4)
                    dy = grid[:, None] - (m + qy / 4)
                    row.append(fn(np.hypot(dx, dy), r).astype(np.float32))
                masks.append(row)
            hit = self._sprites[key] = (masks, m)
        return hit

    def _disc(self, radius: float):
        return self._sprite("disc", radius, lambda d, r: np.clip(r + 0.5 - d, 0, 1))

    def _glow(self, radius: float):
        return self._sprite("glow", radius, lambda d, r: np.exp(-(d * d) / (2 * (r * 1.6) ** 2)))

    def _ring(self, radius: float):
        return self._sprite("ring", radius, lambda d, r: np.clip(1 - np.abs(d - r) / 0.75, 0, 1))


_BLACK = np.zeros(3)
