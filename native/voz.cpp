// Ponte C mínima entre o app (Rust) e o whisper.cpp. Uma interface pequena e estável:
// o app nunca depende do layout das structs do whisper.cpp.
#include "whisper.h"
#include "ggml-backend.h"
#include <cstring>
#include <mutex>
#include <string>
#include <atomic>

#define API extern "C" __declspec(dllexport)

struct Voz {
    whisper_context *ctx = nullptr;
    std::mutex lock;
    std::atomic<bool> abort{false};
    std::string text;
    std::string lang;
};

static void quiet(ggml_log_level, const char *, void *) {}

API int voz_abi() { return 1; }

// Nome da placa de vídeo que será usada; vazio = sem GPU.
API int voz_gpu_name(char *out, int cap) {
    for (size_t i = 0; i < ggml_backend_dev_count(); i++) {
        auto *d = ggml_backend_dev_get(i);
        auto t = ggml_backend_dev_type(d);
        if (t == GGML_BACKEND_DEVICE_TYPE_GPU || t == GGML_BACKEND_DEVICE_TYPE_IGPU) {
            const char *n = ggml_backend_dev_description(d);
            strncpy(out, n, cap - 1);
            out[cap - 1] = 0;
            return (int)strlen(out);
        }
    }
    if (cap > 0) out[0] = 0;
    return 0;
}

API Voz *voz_load(const char *path, int use_gpu) {
    whisper_log_set(quiet, nullptr);
    auto p = whisper_context_default_params();
    p.use_gpu = use_gpu != 0;
    p.flash_attn = true;
    auto *ctx = whisper_init_from_file_with_params(path, p);
    if (!ctx) return nullptr;
    auto *v = new Voz();
    v->ctx = ctx;
    return v;
}

API void voz_free(Voz *v) {
    if (!v) return;
    whisper_free(v->ctx);
    delete v;
}

API void voz_cancel(Voz *v) { if (v) v->abort = true; }

// Transcreve PCM mono 16 kHz. Devolve o tamanho do texto (UTF-8) ou negativo em erro.
// O texto fica disponível em voz_text até a próxima chamada.
// beam: 1 = guloso; timestamps: 1 = "ms_inicio\tms_fim\ttexto\n" por trecho.
API int voz_run(Voz *v, const float *pcm, int n, const char *lang, const char *prompt,
                int threads, int beam, int timestamps, int audio_ctx) {
    if (!v) return -1;
    std::lock_guard<std::mutex> g(v->lock);
    v->abort = false;
    auto p = whisper_full_default_params(beam > 1 ? WHISPER_SAMPLING_BEAM_SEARCH
                                                  : WHISPER_SAMPLING_GREEDY);
    p.n_threads = threads > 0 ? threads : 4;
    p.beam_search.beam_size = beam > 1 ? beam : 1;
    p.greedy.best_of = 1;
    p.translate = false;
    p.no_context = true;
    p.no_timestamps = !timestamps && n < 16000 * 29;
    p.single_segment = false;
    p.print_progress = p.print_realtime = p.print_special = p.print_timestamps = false;
    p.suppress_blank = true;
    p.suppress_nst = true;
    p.audio_ctx = audio_ctx;
    p.language = (lang && *lang) ? lang : "auto";
    p.initial_prompt = (prompt && *prompt) ? prompt : nullptr;
    p.abort_callback = [](void *u) { return ((Voz *)u)->abort.load(); };
    p.abort_callback_user_data = v;
    p.encoder_begin_callback = [](whisper_context *, whisper_state *, void *u) {
        return !((Voz *)u)->abort.load();
    };
    p.encoder_begin_callback_user_data = v;
    v->text.clear();
    int r = whisper_full(v->ctx, p, pcm, n);
    if (v->abort) return -2;
    if (r != 0) return -3;
    int segs = whisper_full_n_segments(v->ctx);
    for (int i = 0; i < segs; i++) {
        if (timestamps) {
            v->text += std::to_string(whisper_full_get_segment_t0(v->ctx, i) * 10) + "\t" +
                       std::to_string(whisper_full_get_segment_t1(v->ctx, i) * 10) + "\t";
        }
        v->text += whisper_full_get_segment_text(v->ctx, i);
        if (timestamps) v->text += "\n";
    }
    int id = whisper_full_lang_id(v->ctx);
    v->lang = id >= 0 ? whisper_lang_str(id) : "";
    return (int)v->text.size();
}

API const char *voz_text(Voz *v) { return v ? v->text.c_str() : ""; }
API const char *voz_lang(Voz *v) { return v ? v->lang.c_str() : ""; }

// Detector de voz (Silero). Uma probabilidade a cada 512 amostras, com memória entre chamadas.
API whisper_vad_context *voz_vad_load(const char *path) {
    whisper_log_set(quiet, nullptr);
    auto p = whisper_vad_default_context_params();
    p.n_threads = 1;
    p.use_gpu = false;
    return whisper_vad_init_from_file_with_params(path, p);
}
API void voz_vad_free(whisper_vad_context *c) { if (c) whisper_vad_free(c); }
API void voz_vad_reset(whisper_vad_context *c) { whisper_vad_reset_state(c); }
API float voz_vad_prob(whisper_vad_context *c, const float *pcm, int n) {
    if (!whisper_vad_detect_speech_no_reset(c, pcm, n)) return -1.0f;
    int k = whisper_vad_n_probs(c);
    return k > 0 ? whisper_vad_probs(c)[k - 1] : -1.0f;
}
