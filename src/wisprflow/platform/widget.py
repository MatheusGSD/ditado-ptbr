"""Indicador flutuante — orb clássico ou partículas; permanente e gatilho do mãos-livres.

Evolução do overlay "● ouvindo" (``indicator.py``, que segue como fallback quando
``settings.orb_enabled`` é False): um indicador sempre visível, arrastável, que mostra o
estado do ditado, reage à voz e alterna o modo mãos-livres com um clique. A prévia
parcial ao vivo vira um balão de texto acima dele. A aparência (``particles.Appearance``)
escolhe entre o orb clássico e os estilos de partículas, e muda ao vivo
(:meth:`OrbWidget.set_appearance`).

Desenho: no Windows o toplevel vira uma janela em camadas com alfa por pixel
(``UpdateLayeredWindow``): borda suave e brilho sobre qualquer fundo, e o clique atravessa
o que é transparente — a alça em volta da âncora tem alfa 1/255 para receber clique e
arraste. A thread do Tk fica ciente de DPI (px físicos → pontos nítidos em 125–200 %); a
posição continua gravada em px lógicos, como nas versões anteriores. Fora do Windows (ou se
a janela em camadas falhar) vale o caminho antigo: Canvas com cor-chave (ou fundo escuro)
e só o orb clássico.

Thread-safety: mesma disciplina do indicator — o Tk roda numa thread dedicada; os
``set_*``/``stop`` apenas setam atributos (atômicos sob o GIL) que o poll do Tk concilia.
``on_click``/``on_move`` executam NA THREAD DO TK — o chamador deve só setar
flags/spawnar trabalho, nunca bloquear.

Windows: ``WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW`` para o clique NÃO roubar o foco da janela
onde o usuário digita (senão o Ctrl+V colaria no lugar errado) e não aparecer no Alt-Tab.
Best-effort: se falhar, o indicador funciona e um aviso vai para o log. Sem Tk/display,
tudo vira no-op (como o indicator).
"""

from __future__ import annotations

import gc
import math
import sys
import threading
import time
from collections import deque

from .. import particles

_ORB_PX = 72  # lado do quadro do orb, em px lógicos (o disco anima DENTRO dele)
_POLL_MS = 33  # ~30 fps enquanto algo se mexe
_REST_POLL_MS = 100  # parado: só confere o estado, sem redesenhar
_MARGIN_BOTTOM = 80
_PHASES = 24  # fases por estado do orb (12 quantizava visivelmente)
_CLICK_PX = 6  # deslocamento máximo (px lógicos) para contar como clique, não arraste
_BALLOON_BG = "#0a0b10"  # balão da prévia: quase-preto do design (canvas neutro)
_BALLOON_FG = "#f5f6fa"
_BALLOON_BORDER = "#2a2c34"  # hairline do balão
_BALLOON_GAP = 40  # px lógicos entre a âncora e o balão

STATES = particles.STATES
STAGES = particles.STAGES


# ---------------------------------------------------------------------------
# Helpers puros (testáveis sem Tk)
# ---------------------------------------------------------------------------


def resolve_state(
    *,
    recording: bool = False,
    handsfree: bool = False,
    speech_active: bool = False,
    busy: bool = False,
    error: bool = False,
) -> str:
    """Estado do orb a partir do estado do app (erro > ouvindo > processando > pronto)."""
    if error:
        return "error"
    if recording or speech_active:
        return "listening"
    if busy:
        return "processing"
    if handsfree:
        return "ready"
    return "idle"


def clamp_position(x: int, y: int, w: int, h: int, sw: int, sh: int) -> tuple[int, int]:
    """Prende (x, y) de uma janela w×h dentro da tela sw×sh (monitor removido etc.)."""
    x = max(0, min(int(x), sw - w))
    y = max(0, min(int(y), sh - h))
    return x, y


def is_click(dx: float, dy: float, threshold: int = _CLICK_PX) -> bool:
    """Deslocamento pequeno = clique; maior = arraste (não dispara o toggle)."""
    return abs(dx) <= threshold and abs(dy) <= threshold


def anchor_from_position(x: int, y: int) -> tuple[float, float]:
    """Âncora (centro, px lógicos) a partir da posição gravada (canto do quadro do orb)."""
    return x + _ORB_PX / 2, y + _ORB_PX / 2


def position_from_anchor(ax: float, ay: float) -> tuple[int, int]:
    """O inverso de :func:`anchor_from_position` — o que vai para orb_x/orb_y."""
    return round(ax - _ORB_PX / 2), round(ay - _ORB_PX / 2)


class IndicatorAdapter:
    """Adapta o RecordingIndicator antigo à API do orb (fallback orb_enabled=False).

    O app fala um único duck-type (start/stop/set_state/set_text/set_level/set_stage/
    set_appearance); aqui ``listening`` vira ``show()``, os demais estados ``hide()``, e
    nível, etapa e aparência são no-op.
    """

    def __init__(self, indicator) -> None:
        self._indicator = indicator

    def start(self) -> None:
        self._indicator.start()

    def stop(self) -> None:
        self._indicator.stop()

    def set_state(self, state: str) -> None:
        if state == "listening":
            self._indicator.show()
        else:
            self._indicator.hide()

    def set_text(self, text: str) -> None:
        self._indicator.set_text(text)

    def set_level(self, level: float, bands=None) -> None:  # o overlay antigo não tem nível
        pass

    def set_stage(self, stage: str) -> None:
        pass

    def set_appearance(self, appearance) -> None:
        pass


# ---------------------------------------------------------------------------
# Win32 (best-effort)
# ---------------------------------------------------------------------------


def _apply_noactivate(root) -> None:
    """Aplica WS_EX_NOACTIVATE|WS_EX_TOOLWINDOW ao toplevel do Tk (só Windows).

    Com ``overrideredirect``, ``winfo_id()`` é o frame interno; o toplevel real é o
    pai. NOACTIVATE bloqueia só a ATIVAÇÃO — os eventos de mouse continuam chegando.
    Levanta em falha; o chamador loga e segue (o orb funciona, mas o clique pode
    roubar o foco — escape: orb_enabled=False).
    """
    if not sys.platform.startswith("win"):
        return
    import ctypes

    user32 = ctypes.windll.user32
    hwnd = user32.GetParent(root.winfo_id()) or root.winfo_id()
    GWL_EXSTYLE = -20
    WS_EX_NOACTIVATE = 0x08000000
    WS_EX_TOOLWINDOW = 0x00000080
    get_long = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
    set_long = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)
    style = get_long(hwnd, GWL_EXSTYLE)
    set_long(hwnd, GWL_EXSTYLE, style | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW)


def _enable_thread_dpi_awareness() -> bool:
    """Janelas desta thread passam a ver px físicos (Windows 10 1607+). Best-effort."""
    try:
        import ctypes

        fn = ctypes.windll.user32.SetThreadDpiAwarenessContext
        fn.restype = ctypes.c_void_p
        fn.argtypes = [ctypes.c_void_p]
        return bool(fn(ctypes.c_void_p(-4)))  # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
    except Exception:
        return False


def _dpi_scale(hwnd: int | None = None) -> float:
    """Escala do monitor da janela (``hwnd``) ou do sistema; 1.0 se não der para saber."""
    try:
        import ctypes

        user32 = ctypes.windll.user32
        dpi = user32.GetDpiForWindow(hwnd) if hwnd else user32.GetDpiForSystem()
        return dpi / 96 if dpi else 1.0
    except Exception:
        return 1.0


class _Layered:
    """A janela em camadas: recebe quadros BGRA pré-multiplicados e os põe na tela."""

    def __init__(self, hwnd: int) -> None:
        import ctypes
        from ctypes import wintypes as wt

        self._ct = ctypes
        u32 = ctypes.WinDLL("user32", use_last_error=True)
        g32 = ctypes.WinDLL("gdi32", use_last_error=True)

        class POINT(ctypes.Structure):
            _fields_ = [("x", wt.LONG), ("y", wt.LONG)]

        class SIZE(ctypes.Structure):
            _fields_ = [("cx", wt.LONG), ("cy", wt.LONG)]

        class BLEND(ctypes.Structure):
            _fields_ = [
                ("op", ctypes.c_ubyte),
                ("flags", ctypes.c_ubyte),
                ("alpha", ctypes.c_ubyte),
                ("fmt", ctypes.c_ubyte),
            ]

        class BIH(ctypes.Structure):
            _fields_ = [
                ("biSize", wt.DWORD),
                ("biWidth", wt.LONG),
                ("biHeight", wt.LONG),
                ("biPlanes", wt.WORD),
                ("biBitCount", wt.WORD),
                ("biCompression", wt.DWORD),
                ("biSizeImage", wt.DWORD),
                ("biXPelsPerMeter", wt.LONG),
                ("biYPelsPerMeter", wt.LONG),
                ("biClrUsed", wt.DWORD),
                ("biClrImportant", wt.DWORD),
            ]

        class BMI(ctypes.Structure):
            _fields_ = [("bmiHeader", BIH), ("bmiColors", wt.DWORD * 3)]

        u32.GetDC.restype, u32.GetDC.argtypes = wt.HDC, [wt.HWND]
        u32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
        g32.CreateCompatibleDC.restype, g32.CreateCompatibleDC.argtypes = wt.HDC, [wt.HDC]
        g32.DeleteDC.argtypes = [wt.HDC]
        g32.CreateDIBSection.restype = wt.HBITMAP
        g32.CreateDIBSection.argtypes = [
            wt.HDC,
            ctypes.POINTER(BMI),
            wt.UINT,
            ctypes.POINTER(ctypes.c_void_p),
            wt.HANDLE,
            wt.DWORD,
        ]
        g32.SelectObject.restype = wt.HGDIOBJ
        g32.SelectObject.argtypes = [wt.HDC, wt.HGDIOBJ]
        g32.DeleteObject.argtypes = [wt.HGDIOBJ]
        u32.UpdateLayeredWindow.restype = wt.BOOL
        u32.UpdateLayeredWindow.argtypes = [
            wt.HWND,
            wt.HDC,
            ctypes.POINTER(POINT),
            ctypes.POINTER(SIZE),
            wt.HDC,
            ctypes.POINTER(POINT),
            wt.DWORD,
            ctypes.POINTER(BLEND),
            wt.DWORD,
        ]
        u32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
        u32.GetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int]
        u32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
        u32.SetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_ssize_t]

        GWL_EXSTYLE = -20
        WS_EX_LAYERED, WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE = 0x80000, 0x80, 0x08000000
        style = u32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
        u32.SetWindowLongPtrW(
            hwnd, GWL_EXSTYLE, style | WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
        )
        self._u32, self._g32, self.hwnd = u32, g32, hwnd
        self._POINT, self._SIZE, self._BIH, self._BMI = POINT, SIZE, BIH, BMI
        self._blend = BLEND(0, 0, 255, 1)  # AC_SRC_OVER, alfa por pixel
        self._screen = u32.GetDC(None)
        self._mem = g32.CreateCompatibleDC(self._screen)
        self._hbmp = None
        self._bits = ctypes.c_void_p()
        self.size = (0, 0)
        self._warned = False

    def _alloc(self, w: int, h: int) -> None:
        ct = self._ct
        if self._hbmp:
            self._g32.DeleteObject(self._hbmp)
        bmi = self._BMI()
        bmi.bmiHeader.biSize = ct.sizeof(self._BIH)
        bmi.bmiHeader.biWidth, bmi.bmiHeader.biHeight = w, -h  # de cima para baixo
        bmi.bmiHeader.biPlanes, bmi.bmiHeader.biBitCount = 1, 32
        self._bits = ct.c_void_p()
        self._hbmp = self._g32.CreateDIBSection(
            self._screen, ct.byref(bmi), 0, ct.byref(self._bits), None, 0
        )
        self._g32.SelectObject(self._mem, self._hbmp)
        self.size = (w, h)

    def show(self, buf, x: int, y: int) -> None:
        """``buf``: (h, w, 4) uint8 BGRA pré-multiplicado, contíguo."""
        ct = self._ct
        h, w = buf.shape[:2]
        if (w, h) != self.size:
            self._alloc(w, h)
        ct.memmove(self._bits, buf.ctypes.data, buf.nbytes)
        ok = self._u32.UpdateLayeredWindow(
            self.hwnd,
            self._screen,
            ct.byref(self._POINT(int(x), int(y))),
            ct.byref(self._SIZE(w, h)),
            self._mem,
            ct.byref(self._POINT(0, 0)),
            0,
            ct.byref(self._blend),
            2,  # ULW_ALPHA
        )
        if not ok and not self._warned:
            self._warned = True
            print(f"[orb] UpdateLayeredWindow falhou (erro {ct.get_last_error()})", flush=True)

    def close(self) -> None:
        try:
            if self._hbmp:
                self._g32.DeleteObject(self._hbmp)
            self._g32.DeleteDC(self._mem)
            self._u32.ReleaseDC(None, self._screen)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Aparências: o que vai no quadro a cada tick
# ---------------------------------------------------------------------------


class _OrbMotion:
    """A animação do orb clássico: estado + nível → índice do quadro (0.._PHASES-1).

    "listening" segue o envelope do RMS (ataque rápido, decaimento suave); "processing"
    gira o arco; idle/ready/error respiram em senoide.
    """

    def __init__(self) -> None:
        self._t = 0.0
        self._spin = 0
        self._disp = 0.0

    def index(self, state: str, level: float, dt: float) -> int:
        self._t += dt
        if state == "listening":
            disp = self._disp
            self._disp = disp + (level - disp) * 0.55 if level > disp else disp * 0.90
            idx = int((0.18 + 0.82 * self._disp) * (_PHASES - 1))  # piso: o anel fica "vivo"
        elif state == "processing":
            self._spin = (self._spin + 1) % _PHASES  # ~1,3 volta/s
            idx = self._spin
        else:
            self._disp = 0.0
            period = 3.6 if state in ("idle", "ready") else 1.6  # error pulsa mais
            breath = (math.sin(self._t * 2 * math.pi / period) + 1) / 2
            ceiling = 0.4 if state in ("idle", "ready") else 0.85
            idx = int(breath * ceiling * (_PHASES - 1))
        return max(0, min(_PHASES - 1, idx))


def _orb_frame(size: int, state: str, idx: int):
    """Quadro ``idx`` do orb clássico (PIL RGBA)."""
    from ..icon import ORB_COLORS, orb_image

    color = ORB_COLORS[state]
    if state == "processing":
        return orb_image(size, color, glow=0.5, spin=idx / _PHASES * 360.0)
    return orb_image(size, color, glow=idx / (_PHASES - 1))


class _OrbLook:
    """O orb clássico na janela em camadas (quadros BGRA, renderizados sob demanda)."""

    def __init__(self, scale: float) -> None:
        self.size = max(16, round(_ORB_PX * scale))
        self.reach = _ORB_PX / 2  # px lógicos da âncora até a borda
        self._motion = _OrbMotion()
        self._cache: dict = {}
        self._shown = None

    def step(self, dt: float, state: str, level: float, bands, hover: bool, stages):
        key = (state, self._motion.index(state, level, dt))
        if key == self._shown:
            return None
        self._shown = key
        if key not in self._cache:
            import numpy as np

            img = _orb_frame(self.size, *key)
            self._cache[key] = np.ascontiguousarray(
                np.asarray(img.convert("RGBa"))[..., (2, 1, 0, 3)]
            )
        return self._cache[key]

    @property
    def animating(self) -> bool:
        return True  # o orb respira o tempo todo (comportamento de sempre)

    def configure(self, appearance) -> None:
        pass


class _ParticleLook:
    """Os estilos de partículas: :class:`particles.Swarm` + :class:`particles.Raster`."""

    def __init__(self, appearance, scale: float) -> None:
        self.swarm = particles.Swarm(appearance)
        self.raster = particles.Raster(round(2 * particles.REACH * scale), scale)
        self.size = self.raster.size
        self.reach = particles.REACH
        self._settled = False

    def step(self, dt: float, state: str, level: float, bands, hover: bool, stages):
        s = self.swarm
        s.set_state(state)
        for stage in stages:
            s.set_stage(stage)
        s.feed(level, bands)
        s.set_hover(hover)
        s.update(dt)
        if s.animating:
            self._settled = False
        elif self._settled:
            return None  # parado: o último quadro continua na tela
        else:
            self._settled = True
        return self.raster.draw(s.frame())

    @property
    def animating(self) -> bool:
        return self.swarm.animating

    def configure(self, appearance) -> None:
        self.swarm.configure(appearance)
        self._settled = False


# ---------------------------------------------------------------------------
# OrbWidget
# ---------------------------------------------------------------------------


class OrbWidget:
    def __init__(
        self,
        on_click=None,
        on_move=None,
        position: tuple[int, int] | None = None,
        appearance: particles.Appearance | None = None,
    ) -> None:
        self._on_click = on_click
        self._on_move = on_move
        self._position = position  # None = centro-inferior
        # Estado desejado (setado de qualquer thread; conciliado pelo poll do Tk).
        self._state = "idle"
        self._text = ""
        self._level = 0.0
        self._bands = None
        self._stages: deque[str] = deque(maxlen=8)
        self._appearance = appearance or particles.Appearance()
        self._stopping = False
        self._started = False
        self._thread: threading.Thread | None = None

    # --- API pública (thread-safe) ---

    def start(self) -> None:
        """Sobe a thread do Tk (lazy). Idempotente."""
        if self._started:
            return
        self._started = True
        self._thread = threading.Thread(target=self._run, name="OrbWidget", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stopping = True

    def set_state(self, state: str) -> None:
        """Muda a cor/animação do orb. Estados fora de :data:`STATES` são ignorados."""
        if state in STATES:
            self._state = state
            if state != "listening":
                self._level = 0.0
                self._bands = None

    def set_text(self, text: str) -> None:
        """Prévia parcial ao vivo no balão (vazio/None esconde)."""
        self._text = text or ""

    def set_level(self, level: float, bands=None) -> None:
        """Nível de voz 0..1 (RMS já normalizado) e, se houver, as 7 faixas da voz."""
        try:
            self._level = max(0.0, min(float(level), 1.0))
        except (TypeError, ValueError):
            return
        self._bands = bands

    def set_stage(self, stage: str) -> None:
        """Etapa do ditado em processamento ("polishing", "pasted"); outras são ignoradas."""
        if stage in STAGES:
            self._stages.append(stage)

    def set_appearance(self, appearance: particles.Appearance) -> None:
        """Troca estilo/cor/ajustes ao vivo (vale no próximo tick)."""
        if isinstance(appearance, particles.Appearance):
            self._appearance = appearance

    # --- Thread do Tk ---

    def _run(self) -> None:  # pragma: no cover - GUI (padrão do indicator)
        layered = sys.platform.startswith("win")
        if layered:
            _enable_thread_dpi_awareness()  # sem ela funciona, só que borrado em 125–200 %
        try:
            import tkinter as tk
        except Exception:
            return  # sem tkinter → no-op
        try:
            root = tk.Tk()
        except Exception:
            return  # sem display → no-op
        root.withdraw()
        root.overrideredirect(True)
        try:
            root.wm_attributes("-topmost", True)
        except Exception:
            pass
        try:
            if layered:
                try:
                    self._run_layered(tk, root)
                    return
                except _LayeredUnavailable as exc:
                    print(f"[orb] janela em camadas indisponível ({exc}); usando o orb", flush=True)
            self._run_canvas(tk, root)
        finally:
            # Mesmo teardown do indicator: o interpretador Tcl PRECISA morrer nesta
            # thread, senão é coletado na main thread ao sair ("Tcl_AsyncDelete:
            # async handler deleted by the wrong thread").
            try:
                root.destroy()
            except Exception:
                pass
            try:
                if getattr(tk, "_default_root", None) is root:
                    tk._default_root = None
            except Exception:
                pass
            root = None
            gc.collect()

    def _take_stages(self) -> list[str]:
        out = []
        while self._stages:
            try:
                out.append(self._stages.popleft())
            except IndexError:
                break
        return out

    # --- Caminho Windows: janela em camadas, orb clássico ou partículas ---

    def _run_layered(self, tk, root) -> None:  # pragma: no cover - GUI
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        root.geometry(f"16x16+{-4000}+{-4000}")
        root.deiconify()
        root.update_idletasks()
        try:
            hwnd = int(root.wm_frame(), 16)
            surface = _Layered(hwnd)
        except Exception as exc:
            root.withdraw()
            raise _LayeredUnavailable(exc) from exc
        scale = _dpi_scale(hwnd)
        pos_scale = _dpi_scale()  # posição gravada: px lógicos do monitor principal
        if self._position and None not in self._position:
            lx, ly = anchor_from_position(*self._position)
            ax, ay = lx * pos_scale, ly * pos_scale
        else:
            ax, ay = sw / 2, sh - (_ORB_PX / 2 + _MARGIN_BOTTOM) * pos_scale
        margin = 16 * scale
        ax, ay = min(max(ax, margin), sw - margin), min(max(ay, margin), sh - margin)

        st = {"ax": ax, "ay": ay, "scale": scale, "dirty": True, "last": time.perf_counter()}
        appearance = self._appearance
        look = self._make_look(appearance, scale)
        balloon = _Balloon(tk, root, scale)

        def place(size: int) -> tuple[int, int]:
            return round(st["ax"] - size / 2), round(st["ay"] - size / 2)

        def present(buf) -> None:
            x, y = place(buf.shape[1])
            if surface.size != (buf.shape[1], buf.shape[0]):
                root.geometry(f"{buf.shape[1]}x{buf.shape[0]}+{x}+{y}")
            surface.show(buf, x, y)
            st["frame"] = buf

        # --- mouse: clique alterna o mãos-livres; arraste move a âncora ---
        drag = {}

        def on_press(ev):
            drag.update(x0=ev.x_root, y0=ev.y_root, ax=st["ax"], ay=st["ay"], moved=False)

        def on_motion(ev):
            if not drag:
                return
            dx, dy = ev.x_root - drag["x0"], ev.y_root - drag["y0"]
            if not is_click(dx / st["scale"], dy / st["scale"]):
                drag["moved"] = True
            if drag["moved"]:
                st["ax"] = min(max(drag["ax"] + dx, margin), sw - margin)
                st["ay"] = min(max(drag["ay"] + dy, margin), sh - margin)
                st["dirty"] = True

        def on_release(ev):
            moved = drag.get("moved")
            drag.clear()
            if moved:
                if self._on_move:
                    try:
                        lx, ly = st["ax"] / pos_scale, st["ay"] / pos_scale
                        self._on_move(*position_from_anchor(lx, ly))
                    except Exception:
                        pass
                rescale()
            elif self._on_click:
                try:
                    self._on_click()
                except Exception:
                    pass

        root.bind("<ButtonPress-1>", on_press)
        root.bind("<B1-Motion>", on_motion)
        root.bind("<ButtonRelease-1>", on_release)

        def rescale() -> None:
            """Arrastou para um monitor com outra escala: redesenha nítido nele."""
            nonlocal look
            new = _dpi_scale(hwnd)
            if abs(new - st["scale"]) > 0.01:
                st["scale"] = new
                look = self._make_look(self._appearance, new)
                balloon.rescale(new)
                st["dirty"] = True

        try:
            balloon.window.update_idletasks()
            _apply_noactivate(balloon.window)
        except Exception as exc:
            print(f"[orb] NOACTIVATE indisponível ({exc}); clique pode roubar foco", flush=True)

        def poll():
            nonlocal look, appearance
            if self._stopping:
                surface.close()
                balloon.destroy()
                return
            now = time.perf_counter()
            dt, st["last"] = now - st["last"], now
            if self._appearance is not appearance:
                old, appearance = appearance, self._appearance
                if old.particles != appearance.particles:
                    look = self._make_look(appearance, st["scale"])
                else:
                    look.configure(appearance)
                st["dirty"] = True
            px, py = root.winfo_pointerxy()
            hover = math.hypot(px - st["ax"], py - st["ay"]) <= particles.HIT_RADIUS * st["scale"]
            state = self._state
            buf = look.step(dt, state, self._level, self._bands, hover, self._take_stages())
            if buf is not None:
                present(buf)
            elif st["dirty"] and "frame" in st:
                present(st["frame"])
            st["dirty"] = False
            gap = _BALLOON_GAP * st["scale"]
            balloon.update(self._text, st["ax"], st["ay"] - gap, st["ay"] + gap, sw)
            root.after(_POLL_MS if look.animating or drag else _REST_POLL_MS, poll)

        root.after(_POLL_MS, poll)
        try:
            root.mainloop()
        except Exception:
            pass
        finally:
            surface.close()

    @staticmethod
    def _make_look(appearance, scale: float):
        if appearance.particles:
            return _ParticleLook(appearance, scale)
        return _OrbLook(scale)

    # --- Caminho antigo: Canvas com cor-chave, só o orb clássico ---

    def _run_canvas(self, tk, root) -> None:  # pragma: no cover - GUI
        try:
            from PIL import ImageTk
        except Exception:
            return  # sem PIL → no-op

        # Fundo: cor-chave transparente no Windows (o orb fica "solto" na tela);
        # onde não suportar, fundo escuro (fallback visual aceitável).
        transparent = "#010203"
        try:
            root.configure(bg=transparent)
            root.wm_attributes("-transparentcolor", transparent)
        except Exception:
            transparent = _BALLOON_BG
            root.configure(bg=transparent)

        frames: dict = {}  # (estado, fase) → PhotoImage, sob demanda

        def frame(key):
            if key not in frames:
                frames[key] = ImageTk.PhotoImage(_orb_frame(_ORB_PX, *key))
            return frames[key]

        canvas = tk.Canvas(
            root, width=_ORB_PX, height=_ORB_PX, bg=transparent, highlightthickness=0
        )
        canvas.pack()
        item = canvas.create_image(_ORB_PX // 2, _ORB_PX // 2, image=frame(("idle", 0)))

        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        if self._position and None not in self._position:
            x, y = clamp_position(*self._position, _ORB_PX, _ORB_PX, sw, sh)
        else:
            x, y = (sw - _ORB_PX) // 2, sh - _ORB_PX - _MARGIN_BOTTOM
        root.geometry(f"{_ORB_PX}x{_ORB_PX}+{x}+{y}")
        balloon = _Balloon(tk, root, 1.0)
        motion = _OrbMotion()

        drag = {"x0": 0, "y0": 0, "wx": 0, "wy": 0, "moved": False}

        def on_press(ev):
            drag.update(x0=ev.x_root, y0=ev.y_root, wx=root.winfo_x(), wy=root.winfo_y())
            drag["moved"] = False

        def on_motion(ev):
            dx, dy = ev.x_root - drag["x0"], ev.y_root - drag["y0"]
            if not is_click(dx, dy):
                drag["moved"] = True
            if drag["moved"]:
                nx, ny = clamp_position(drag["wx"] + dx, drag["wy"] + dy, _ORB_PX, _ORB_PX, sw, sh)
                root.geometry(f"+{nx}+{ny}")

        def on_release(ev):
            if drag["moved"]:
                if self._on_move:
                    try:
                        self._on_move(root.winfo_x(), root.winfo_y())
                    except Exception:
                        pass
            elif self._on_click:
                try:
                    self._on_click()
                except Exception:
                    pass

        canvas.bind("<ButtonPress-1>", on_press)
        canvas.bind("<B1-Motion>", on_motion)
        canvas.bind("<ButtonRelease-1>", on_release)

        shown = {"key": None, "noactivate": False}

        def poll():
            if self._stopping:
                balloon.destroy()
                return
            if not shown["noactivate"]:
                root.deiconify()
                try:
                    _apply_noactivate(root)
                    _apply_noactivate(balloon.window)
                except Exception as exc:
                    print(
                        f"[orb] NOACTIVATE indisponível ({exc}); clique pode roubar foco",
                        flush=True,
                    )
                shown["noactivate"] = True
            self._take_stages()  # o orb clássico não mostra etapas
            st = self._state
            key = (st, motion.index(st, self._level, _POLL_MS / 1000.0))
            if key != shown["key"]:
                shown["key"] = key
                canvas.itemconfig(item, image=frame(key))
            ox, oy = root.winfo_x(), root.winfo_y()
            balloon.update(self._text, ox + _ORB_PX / 2, oy - 8, oy + _ORB_PX + 8, sw)
            root.after(_POLL_MS, poll)

        root.after(_POLL_MS, poll)
        try:
            root.mainloop()
        except Exception:
            pass
        finally:
            frames.clear()


class _LayeredUnavailable(RuntimeError):
    """A janela em camadas não subiu; o widget cai no caminho antigo (Canvas)."""


class _Balloon:
    """Balão da prévia parcial: toplevel próprio, centrado acima da âncora."""

    def __init__(self, tk, root, scale: float) -> None:
        self.window = tk.Toplevel(root)
        self.window.withdraw()
        self.window.overrideredirect(True)
        try:
            self.window.wm_attributes("-topmost", True)
            self.window.wm_attributes("-alpha", 0.92)
        except Exception:
            pass
        # Hairline: o toplevel é a "borda" (1 px) e o label preenche por dentro.
        self.window.configure(bg=_BALLOON_BORDER)
        self._label = tk.Label(
            self.window,
            text="",
            fg=_BALLOON_FG,
            bg=_BALLOON_BG,
            font=("Segoe UI", 10),
            justify="left",
        )
        self._label.pack(padx=1, pady=1)
        self._text = ""
        self._shown = False
        self.rescale(scale)

    def rescale(self, scale: float) -> None:
        self._label.configure(
            wraplength=round(520 * scale), padx=round(12 * scale), pady=round(7 * scale)
        )

    def update(self, text: str, cx: float, above: float, below: float, sw: int) -> None:
        """Mostra ``text`` centrado em ``cx``, com a base em ``above``; vazio esconde.

        Sem espaço acima (âncora no topo da tela), o balão vai para baixo, com o topo em
        ``below``.
        """
        if text != self._text:
            self._text = text
            if text:
                self._label.config(text=text)
            elif self._shown:
                self.window.withdraw()
                self._shown = False
        if not self._text:
            return
        self.window.update_idletasks()
        bw, bh = self.window.winfo_reqwidth(), self.window.winfo_reqheight()
        bx = max(4, min(round(cx - bw / 2), sw - bw - 4))
        by = round(above - bh)
        if by < 4:
            by = round(below)
        self.window.geometry(f"+{bx}+{by}")
        if not self._shown:
            self.window.deiconify()
            self._shown = True

    def destroy(self) -> None:
        try:
            self.window.destroy()
        except Exception:
            pass
