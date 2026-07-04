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
_W_WIDE, _H_WIDE = 560, 64  # layout largo quando há prévia ao vivo (parcial)
_BG = "#2a0a0a"  # vermelho bem escuro (fundo)
_FG = "#ff5a5a"  # vermelho claro (texto + ponto)
_FG_PARTIAL = "#f0d7d7"  # quase-branco quente para o texto parcial
_POLL_MS = 60
_MARGIN_BOTTOM = 80


class RecordingIndicator:
    def __init__(self) -> None:
        self._visible = False  # estado desejado (setado por show/hide)
        self._stopping = False
        self._started = False
        self._text = ""  # prévia ao vivo (parcial); mesma disciplina das flags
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
        self._text = ""  # parcial velho nunca pisca na próxima gravação

    def set_text(self, text: str) -> None:
        """Atualiza a prévia ao vivo exibida sob o "● ouvindo" (parcial, display-only)."""
        self._text = text or ""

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
        # Prévia ao vivo (parcial): label extra, criado escondido; só entra no layout
        # quando chega o primeiro parcial (a janela alarga junto — ver _apply_geometry).
        partial_label = tk.Label(root, text="", fg=_FG_PARTIAL, bg=_BG, font=("Segoe UI", 10))

        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()

        def _apply_geometry(wide: bool) -> None:
            w, h = (_W_WIDE, _H_WIDE) if wide else (_W, _H)
            root.geometry(f"{w}x{h}+{(sw - w) // 2}+{sh - h - _MARGIN_BOTTOM}")

        _apply_geometry(False)

        state = {"shown": False, "phase": 0.0, "rising": True, "text": ""}

        def poll():
            if self._stopping:
                try:
                    root.destroy()
                except Exception:
                    pass
                return

            # Concilia a prévia ao vivo (parcial). Geometria só muda na transição
            # vazio↔não-vazio (nada de re-geometry a cada tick de 60 ms).
            text = self._text
            if text != state["text"]:
                was_empty, is_empty = not state["text"], not text
                state["text"] = text
                partial_label.config(text=text)
                if was_empty != is_empty:
                    if is_empty:
                        partial_label.pack_forget()
                    else:
                        partial_label.pack(side="bottom", fill="x", pady=(0, 6))
                    _apply_geometry(wide=not is_empty)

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
            poll = root = partial_label = _apply_geometry = None  # quebra refs locais/closure
            gc.collect()  # força a desalocação do tkapp aqui, nesta thread
