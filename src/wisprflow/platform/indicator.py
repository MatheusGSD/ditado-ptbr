"""Overlay visual "● ouvindo" exibido durante a gravação (estilo Wisprflow).

Janela Tkinter pequena, sem bordas, topmost e semitransparente, mostrada apenas
enquanto a tecla de gravação está pressionada.

Thread-safety: o Tk roda numa thread dedicada com seu próprio mainloop. As chamadas
públicas (`show`/`hide`/`stop`) apenas setam flags booleanas (leitura/escrita atômica
sob o GIL); a thread do Tk concilia o estado e anima o pulso num poll periódico —
assim SÓ a thread do Tk toca em widgets (Tkinter não é thread-safe).

Best-effort: se o Tk não inicializar (sem display, build sem tkinter, etc.), tudo vira
no-op e o app segue normalmente. No macOS, GUIs fora da main thread são instáveis, então
o overlay pode não renderizar — o ícone da bandeja continua sinalizando a gravação.
"""

from __future__ import annotations

import gc
import threading

_TEXT = "● ouvindo"
_W, _H = 150, 46
_BG = "#2a0a0a"  # vermelho bem escuro (fundo)
_FG = "#ff5a5a"  # vermelho claro (texto + ponto)
_POLL_MS = 60
_MARGIN_BOTTOM = 80


class RecordingIndicator:
    def __init__(self) -> None:
        self._visible = False  # estado desejado (setado por show/hide)
        self._stopping = False
        self._started = False
        self._thread: threading.Thread | None = None

    # --- API pública (thread-safe; chamável de qualquer thread) ---

    def start(self) -> None:
        """Inicia a thread do Tk (lazy). Idempotente."""
        if self._started:
            return
        self._started = True
        self._thread = threading.Thread(target=self._run, name="RecordingIndicator", daemon=True)
        self._thread.start()

    def show(self) -> None:
        self._visible = True

    def hide(self) -> None:
        self._visible = False

    def stop(self) -> None:
        self._stopping = True

    # --- thread do Tk ---

    def _run(self) -> None:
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
        root.configure(bg=_BG)
        for attr in (("-topmost", True), ("-alpha", 0.9)):
            try:
                root.wm_attributes(*attr)
            except Exception:
                pass

        tk.Label(root, text=_TEXT, fg=_FG, bg=_BG, font=("Segoe UI", 12, "bold")).pack(
            expand=True, fill="both"
        )

        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        x = (sw - _W) // 2
        y = sh - _H - _MARGIN_BOTTOM
        root.geometry(f"{_W}x{_H}+{x}+{y}")

        state = {"shown": False, "phase": 0.0, "rising": True}

        def poll():
            if self._stopping:
                try:
                    root.destroy()
                except Exception:
                    pass
                return

            if self._visible:
                if not state["shown"]:
                    root.deiconify()
                    try:
                        root.wm_attributes("-topmost", True)
                    except Exception:
                        pass
                    state["shown"] = True
                # pulso suave de alfa entre 0.6 e 0.95 (efeito "respirando")
                state["phase"] += 0.07 if state["rising"] else -0.07
                if state["phase"] >= 1.0:
                    state["phase"], state["rising"] = 1.0, False
                elif state["phase"] <= 0.0:
                    state["phase"], state["rising"] = 0.0, True
                try:
                    root.wm_attributes("-alpha", 0.6 + 0.35 * state["phase"])
                except Exception:
                    pass
            elif state["shown"]:
                root.withdraw()
                state["shown"] = False

            root.after(_POLL_MS, poll)

        root.after(_POLL_MS, poll)
        try:
            root.mainloop()
        except Exception:
            pass
        finally:
            # O interpretador Tcl PRECISA ser desalocado nesta thread (a que o criou).
            # Caso contrário ele sobrevive (p.ex. via tkinter._default_root) e é coletado
            # na main thread ao encerrar o processo, causando o abort
            # "Tcl_AsyncDelete: async handler deleted by the wrong thread".
            try:
                root.destroy()
            except Exception:
                pass
            try:
                if getattr(tk, "_default_root", None) is root:
                    tk._default_root = None
            except Exception:
                pass
            poll = root = None  # quebra refs locais (e a célula do closure)
            gc.collect()  # força a desalocação do tkapp aqui, nesta thread
