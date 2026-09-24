"""Polimento por LLM EMBARCADO: roda um modelo da Hugging Face no próprio processo
(como o Whisper), via transformers + torch. Sem servidor, sem chave, 100% offline.

Carrega o modelo sob demanda e mantém UM ativo em cache (troca de modelo substitui o
anterior, liberando RAM). Reusa ``config.get_device()``/``get_dtype()`` (XPU → CUDA →
MPS → CPU) e o mesmo ``SYSTEM_PROMPT`` do ``polish`` (treino casa com inferência). Como
todo o polish, qualquer falha devolve o texto CRU — nunca trava o ditado.

Roda em precisão cheia (sem GGUF): mais RAM que um servidor GGUF Q4, porém ZERO
dependência nova (``torch``/``transformers`` já são core e já vão no ``.exe``) e nenhum
processo externo. Imports pesados são lazy — importar este módulo segue barato.
"""

from __future__ import annotations

import os
import threading
import time

os.environ.setdefault("HF_HUB_OFFLINE", "1")  # usa o cache; evita rate-limit (429)

from . import config
from .polish import build_messages, check_output, clean_output

DEFAULT_EMBEDDED_MODEL = "Qwen/Qwen2.5-1.5B-Instruct"
DEFAULT_MAX_NEW_TOKENS = 512
DEFAULT_EMBEDDED_TIMEOUT_S = 30.0  # teto de parede p/ o generate() (espelha o servidor local)

# Modelos pequenos (instruct, bom PT-BR, licença limpa) sugeridos na UI; baixados da
# HF como o Whisper. Ver a pesquisa de modelos locais nas notas do projeto.
SUGGESTED_EMBEDDED_MODELS = [
    "Qwen/Qwen2.5-1.5B-Instruct",
    "Qwen/Qwen2.5-0.5B-Instruct",
    "Polygl0t/Tucano2-qwen-1.5B-Instruct",
    "google/gemma-3-1b-it",
]

_lock = threading.Lock()
_state: dict = {}  # {"id", "tokenizer", "model", "device"} — só UM modelo ativo


def _load(model_id: str):
    """Carrega (e cacheia) tokenizer + modelo do HF no melhor device. Lança em falha.

    Espelha ``wisprflow.model.load_model``: tenta o cache local (``HF_HUB_OFFLINE=1``)
    e, se faltar, baixa o modelo. Trocar de ``model_id`` substitui o anterior.
    """
    if _state.get("id") == model_id:
        return _state["tokenizer"], _state["model"], _state["device"]
    with _lock:
        if _state.get("id") == model_id:  # checa de novo dentro do lock
            return _state["tokenizer"], _state["model"], _state["device"]

        import torch  # noqa: F401  (garante torch antes do transformers)
        from transformers import AutoModelForCausalLM, AutoTokenizer

        device = config.get_device()
        dtype = config.get_dtype(device)

        def _from_pretrained():
            tok = AutoTokenizer.from_pretrained(model_id)
            mdl = AutoModelForCausalLM.from_pretrained(model_id, dtype=dtype)
            return tok, mdl

        try:
            tokenizer, model = _from_pretrained()
        except Exception:
            os.environ["HF_HUB_OFFLINE"] = "0"
            print(f"[polish-embedded] baixando modelo {model_id}...", flush=True)
            tokenizer, model = _from_pretrained()

        model.eval()
        model = model.to(device)
        _state.clear()  # libera o modelo anterior ao trocar
        _state.update(id=model_id, tokenizer=tokenizer, model=model, device=device)
        return tokenizer, model, device


def polish(
    text: str,
    *,
    model: str = DEFAULT_EMBEDDED_MODEL,
    max_new_tokens: int = DEFAULT_MAX_NEW_TOKENS,
    timeout_s: float = DEFAULT_EMBEDDED_TIMEOUT_S,
    terms: list[str] | None = None,
) -> str:
    """Devolve ``text`` limpo por um LLM embarcado da HF; em qualquer falha, o cru."""
    return polish_with_reason(
        text, model=model, max_new_tokens=max_new_tokens, timeout_s=timeout_s, terms=terms
    )[0]


def polish_with_reason(
    text: str,
    *,
    model: str = DEFAULT_EMBEDDED_MODEL,
    max_new_tokens: int = DEFAULT_MAX_NEW_TOKENS,
    timeout_s: float = DEFAULT_EMBEDDED_TIMEOUT_S,
    terms: list[str] | None = None,
) -> tuple[str, str | None]:
    """``(texto, motivo)``: o polido e ``None``, ou o cru e o motivo do fallback.

    O ``generate()`` roda na ÚNICA thread do worker; num device lento (CPU/Arc) ele
    poderia travar o paste. Por isso é limitado em DUAS frentes: um teto de tokens ~ ao
    tamanho do texto cru (polish não expande) e um ``timeout_s`` de parede — se estourar,
    devolve o cru em vez de colar um polish truncado. O CARREGAMENTO do modelo (1ª vez,
    ou ao trocar de modelo) não tem teto: pode segurar esse ditado por bem mais tempo.
    """
    text = (text or "").strip()
    if not text:
        return text, None
    try:
        import torch
        from transformers import StoppingCriteria, StoppingCriteriaList

        tokenizer, mdl, device = _load(model)
        messages = build_messages(text, terms)  # system (+vocabulário) + few-shot + texto cru
        # return_dict=True → BatchEncoding com input_ids + attention_mask. Robusto entre
        # versões (transformers 5.x não devolve mais um Tensor cru de apply_chat_template).
        # enable_thinking=False desliga o "raciocínio" de modelos Qwen3-like; ignorado pelos sem.
        templ = {"add_generation_prompt": True, "return_tensors": "pt", "return_dict": True}
        try:
            inputs = tokenizer.apply_chat_template(messages, enable_thinking=False, **templ)
        except TypeError:
            inputs = tokenizer.apply_chat_template(messages, **templ)
        inputs = inputs.to(device)

        # Teto de tokens ~ tamanho do texto cru + margem: o polish não expande, então não
        # deixa o modelo divagar 512 tokens num ditado curto (a maior economia de tempo).
        n_text = len(tokenizer(text, add_special_tokens=False).input_ids)
        cap = max(16, min(max_new_tokens, n_text + 64))

        class _Deadline(StoppingCriteria):  # para o generate() ao estourar o tempo de parede
            def __init__(self, seconds: float) -> None:
                self.until = time.monotonic() + seconds
                self.hit = False

            def __call__(self, *_a, **_k) -> bool:
                self.hit = self.hit or time.monotonic() > self.until
                return self.hit

        deadline = _Deadline(timeout_s)
        with torch.no_grad():
            generated = mdl.generate(
                **inputs,
                max_new_tokens=cap,
                do_sample=False,  # greedy: determinístico, menos alucinação na limpeza
                repetition_penalty=1.1,  # freia loops/verbosidade comuns em modelos pequenos
                pad_token_id=(tokenizer.pad_token_id or tokenizer.eos_token_id),
                stopping_criteria=StoppingCriteriaList([deadline]),
            )
        if deadline.hit:  # lento demais → não cola um polish truncado, usa o cru
            print(
                f"[polish-embedded] passou de {timeout_s:.0f}s; usando transcrição crua", flush=True
            )
            return text, "tempo esgotado"
        new_tokens = generated[0][inputs["input_ids"].shape[-1] :]
        result = clean_output(tokenizer.decode(new_tokens, skip_special_tokens=True).strip())
        reason = check_output(text, result)  # mesmas guardas do provedor HTTP
        if reason:
            print(f"[polish-embedded] {reason}; usando transcrição crua", flush=True)
            return text, reason
        return result, None
    except Exception as exc:  # cache miss/OOM/template/qualquer coisa → degrada p/ cru
        print(f"[polish-embedded] falhou ({exc}); usando transcrição crua", flush=True)
        return text, f"erro: {type(exc).__name__}"
