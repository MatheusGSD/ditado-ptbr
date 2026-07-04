"""Widget "orb" flutuante — indicador permanente + gatilho do modo mãos-livres.

Evolução do overlay "● ouvindo" (``indicator.py``, que segue como fallback quando
``settings.orb_enabled`` é False): um disco colorido sempre visível, arrastável, que
mostra o estado do ditado pela cor ("a cor pertence só à voz" — docs/TEMPO_REAL.md
§F3), pulsa pelo RMS real do microfone durante a fala e alterna o modo mãos-livres
com um clique. A prévia parcial ao vivo vira um balão de texto acima do orb.

Thread-safety: mesma disciplina do indicator — o Tk roda numa thread dedicada;
``set_state``/``set_text``/``set_level``/``stop`` apenas setam atributos (atômicos sob
o GIL) que o poll do Tk concilia. ``on_click``/``on_move`` executam NA THREAD DO TK —
o chamador deve só setar flags/spawnar trabalho, nunca bloquear.

Windows: o toplevel recebe ``WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW`` via ctypes para o
clique NÃO roubar o foco da janela onde o usuário digita (senão o Ctrl+V do paste
colaria no lugar errado) e não aparecer no Alt-Tab. Best-effort: se falhar, o orb
funciona e um aviso vai para o log. Sem Tk/display, tudo vira no-op (como o indicator).
"""

from __future__ import annotations

import gc
import math
import sys
import threading

_ORB_PX = 72  # lado do quadro do orb (o disco anima DENTRO dele — sem re-geometry)
_POLL_MS = 33  # ~30 fps: trocar a imagem do Canvas é barato; 60 ms lia "travado"
_MARGIN_BOTTOM = 80
_PHASES = 24  # fases pré-renderizadas por estado (12 quantizava visivelmente)
_CLICK_PX = 6  # deslocamento máximo (px) para contar como clique, não arraste
_BALLOON_BG = "#0a0b10"  # balão da prévia: quase-preto do design (canvas neutro)
_BALLOON_FG = "#f5f6fa"
_BALLOON_BORDER = "#2a2c34"  # hairline do balão

STATES = ("idle", "ready", "listening", "processing", "error")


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


class IndicatorAdapter:
    """Adapta o RecordingIndicator antigo à API do orb (fallback orb_enabled=False).

    O app fala um único duck-type (start/stop/set_state/set_text/set_level); aqui
    ``listening`` vira ``show()``, os demais estados ``hide()``, e ``set_level`` é no-op.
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

    def set_level(self, level: float) -> None:  # o overlay antigo não tem nível
        pass


# ---------------------------------------------------------------------------
# Win32: não roubar foco (best-effort)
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


# ---------------------------------------------------------------------------
# OrbWidget
# ---------------------------------------------------------------------------


class OrbWidget:
    def __init__(
        self,
        on_click=None,
        on_move=None,
        position: tuple[int, int] | None = None,
    ) -> None:
        self._on_click = on_click
        self._on_move = on_move
        self._position = position  # None = centro-inferior
        # Estado desejado (setado de qualquer thread; conciliado pelo poll do Tk).
        self._state = "idle"
        self._text = ""
        self._level = 0.0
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

    def set_text(self, text: str) -> None:
        """Prévia parcial ao vivo no balão (vazio/None esconde)."""
        self._text = text or ""

    def set_level(self, level: float) -> None:
        """Nível de voz 0..1 (RMS já normalizado) — anima o pulso em "listening"."""
        try:
            self._level = max(0.0, min(float(level), 1.0))
        except (TypeError, ValueError):
            pass

    # --- Thread do Tk ---

    def _run(self) -> None:  # pragma: no cover - GUI (padrão do indicator)
        try:
            import tkinter as tk

            from PIL import ImageTk

            from ..icon import ORB_COLORS, orb_image
        except Exception:
            return  # sem tkinter/PIL → no-op

        try:
            root = tk.Tk()
        except Exception:
            return  # sem display → no-op

        root.withdraw()
        root.overrideredirect(True)
        for attr in (("-topmost", True),):
            try:
                root.wm_attributes(*attr)
            except Exception:
                pass

        # Fundo: cor-chave transparente no Windows (o orb fica "solto" na tela);
        # onde não suportar, fundo escuro (fallback visual aceitável).
        transparent = "#010203"
        try:
            root.configure(bg=transparent)
            root.wm_attributes("-transparentcolor", transparent)
        except Exception:
            transparent = _BALLOON_BG
            root.configure(bg=transparent)

        # Pré-renderiza estado × fase — nada de redesenho por tick. "processing" gira
        # (fases = ângulos do arco); os demais respiram/pulsam (fases = intensidade).
        frames: dict[str, list] = {}
        for state in STATES:
            color = ORB_COLORS[state]
            imgs = []
            for i in range(_PHASES):
                t = i / (_PHASES - 1)  # 0..1
                if state == "processing":
                    img = orb_image(_ORB_PX, color, glow=0.5, spin=i / _PHASES * 360.0)
                else:
                    img = orb_image(_ORB_PX, color, glow=t)
                imgs.append(ImageTk.PhotoImage(img))
            frames[state] = imgs

        canvas = tk.Canvas(
            root, width=_ORB_PX, height=_ORB_PX, bg=transparent, highlightthickness=0
        )
        canvas.pack()
        item = canvas.create_image(_ORB_PX // 2, _ORB_PX // 2, image=frames["idle"][0])

        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        if self._position and self._position[0] is not None and self._position[1] is not None:
            x, y = clamp_position(self._position[0], self._position[1], _ORB_PX, _ORB_PX, sw, sh)
        else:
            x, y = (sw - _ORB_PX) // 2, sh - _ORB_PX - _MARGIN_BOTTOM
        root.geometry(f"{_ORB_PX}x{_ORB_PX}+{x}+{y}")

        # Balão da prévia parcial (toplevel próprio, acima do orb).
        balloon = tk.Toplevel(root)
        balloon.withdraw()
        balloon.overrideredirect(True)
        try:
            balloon.wm_attributes("-topmost", True)
            balloon.wm_attributes("-alpha", 0.92)
        except Exception:
            pass
        # Hairline: o toplevel é a "borda" (1 px) e o label preenche por dentro.
        balloon.configure(bg=_BALLOON_BORDER)
        balloon_label = tk.Label(
            balloon,
            text="",
            fg=_BALLOON_FG,
            bg=_BALLOON_BG,
            font=("Segoe UI", 10),
            wraplength=520,
            justify="left",
            padx=12,
            pady=7,
        )
        balloon_label.pack(padx=1, pady=1)

        def place_balloon() -> None:
            balloon.update_idletasks()
            bw = balloon.winfo_reqwidth()
            bh = balloon.winfo_reqheight()
            ox, oy = root.winfo_x(), root.winfo_y()
            bx = max(4, min(ox + _ORB_PX // 2 - bw // 2, sw - bw - 4))
            by = oy - bh - 8
            if by < 4:  # orb no topo → balão abaixo
                by = oy + _ORB_PX + 8
            balloon.geometry(f"+{bx}+{by}")

        # --- mouse: clique alterna o mãos-livres; arraste move o orb ---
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
                if state_tk["balloon_shown"]:
                    place_balloon()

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

        state_tk = {
            "t": 0.0,  # relógio da respiração (segundos, avança por tick)
            "spin": 0,  # quadro atual do spinner (processing)
            "disp": 0.0,  # envelope do nível (ataque rápido, decaimento suave)
            "idx": -1,  # último quadro exibido (troca só quando muda)
            "shown_state": "",
            "text": "",
            "balloon_shown": False,
            "noactivate": False,
        }

        def poll():
            if self._stopping:
                try:
                    balloon.destroy()
                    root.destroy()
                except Exception:
                    pass
                return

            if not state_tk["noactivate"]:
                root.deiconify()
                try:
                    _apply_noactivate(root)
                    _apply_noactivate(balloon)
                except Exception as exc:
                    print(
                        f"[orb] NOACTIVATE indisponível ({exc}); clique pode roubar foco",
                        flush=True,
                    )
                state_tk["noactivate"] = True

            # Animação por estado: "listening" segue o envelope do RMS (ataque
            # rápido, decaimento suave); "processing" gira o arco; idle/ready/error
            # respiram em senoide (easing contínuo — nada de vai-e-vem linear).
            st = self._state
            state_tk["t"] += _POLL_MS / 1000.0
            if st == "listening":
                level = self._level
                disp = state_tk["disp"]
                disp = disp + (level - disp) * 0.55 if level > disp else disp * 0.90
                state_tk["disp"] = disp
                # piso de 0.18: mesmo em silêncio o anel fica "vivo"
                phase = 0.18 + 0.82 * disp
                idx = int(phase * (_PHASES - 1))
            elif st == "processing":
                state_tk["spin"] = (state_tk["spin"] + 1) % _PHASES  # ~1,3 volta/s
                idx = state_tk["spin"]
            else:
                state_tk["disp"] = 0.0
                period = 3.6 if st in ("idle", "ready") else 1.6  # error pulsa mais
                breath = (math.sin(state_tk["t"] * 2 * math.pi / period) + 1) / 2
                ceiling = 0.4 if st in ("idle", "ready") else 0.85
                idx = int(breath * ceiling * (_PHASES - 1))
            idx = max(0, min(_PHASES - 1, idx))
            if idx != state_tk["idx"] or st != state_tk["shown_state"]:
                state_tk["idx"], state_tk["shown_state"] = idx, st
                canvas.itemconfig(item, image=frames[st][idx])

            # Balão da prévia (só quando há texto).
            text = self._text
            if text != state_tk["text"]:
                state_tk["text"] = text
                if text:
                    balloon_label.config(text=text)
                    place_balloon()
                    if not state_tk["balloon_shown"]:
                        balloon.deiconify()
                        state_tk["balloon_shown"] = True
                elif state_tk["balloon_shown"]:
                    balloon.withdraw()
                    state_tk["balloon_shown"] = False

            root.after(_POLL_MS, poll)

        root.after(_POLL_MS, poll)
        try:
            root.mainloop()
        except Exception:
            pass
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
            frames.clear()
            poll = root = balloon = balloon_label = canvas = None
            gc.collect()
