//! Tudo que fica guardado no computador: preferências, histórico, dicionário, notas e reuniões.
use chrono::{DateTime, Duration, Local, NaiveDate};
use serde::{de::DeserializeOwned, Deserialize, Serialize};
use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

pub const AUDIO_KEEP_DAYS: i64 = 14;

pub fn data_dir() -> PathBuf {
    if let Some(d) = std::env::var_os("DITADO_DATA_DIR") {
        return PathBuf::from(d);
    }
    let base = std::env::var_os("LOCALAPPDATA").map(PathBuf::from).unwrap_or_else(|| PathBuf::from("."));
    base.join("Ditado")
}

/// Lê um JSON; se o arquivo estiver estragado, guarda uma cópia em vez de apagar os dados da pessoa.
pub fn read<T: DeserializeOwned + Default>(path: &Path) -> T {
    let Ok(bytes) = std::fs::read(path) else { return T::default() };
    match serde_json::from_slice(&bytes) {
        Ok(v) => v,
        Err(_) => {
            let _ = std::fs::rename(path, path.with_extension("json.estragado"));
            T::default()
        }
    }
}

pub fn write<T: Serialize>(path: &Path, v: &T) -> std::io::Result<()> {
    if let Some(p) = path.parent() {
        std::fs::create_dir_all(p)?;
    }
    let tmp = path.with_extension("tmp");
    std::fs::write(&tmp, serde_json::to_vec_pretty(v)?)?;
    std::fs::rename(&tmp, path)
}

pub fn new_id() -> String {
    use std::sync::atomic::{AtomicU32, Ordering};
    static N: AtomicU32 = AtomicU32::new(0);
    format!("{:x}-{:x}", Local::now().timestamp_millis(), N.fetch_add(1, Ordering::Relaxed))
}

// ---------------------------------------------------------------- preferências

#[derive(Clone, Copy, PartialEq, Eq, Debug, Serialize, Deserialize, PartialOrd, Ord, Hash)]
pub enum Action {
    Ptt,
    HandsFree,
    Command,
    PasteLast,
    CopyLast,
    Cancel,
    Scratchpad,
    Transform(u8),
}

impl Action {
    pub fn label(&self) -> (&'static str, &'static str) {
        match self {
            Action::Ptt => ("Segurar para falar", "Segure para dizer algo curto"),
            Action::HandsFree => ("Mãos livres", "Aperte uma vez para começar e outra para terminar"),
            Action::Command => ("Modo comando", "Selecione um texto e diga o que fazer com ele"),
            Action::PasteLast => ("Colar último ditado", "Cola de novo a última coisa que você ditou"),
            Action::CopyLast => ("Copiar último ditado", "Copia a última coisa que você ditou"),
            Action::Cancel => ("Cancelar", "Descarta o ditado em andamento"),
            Action::Scratchpad => ("Abrir rascunhos", "Abre a janela nos seus rascunhos"),
            Action::Transform(_) => ("Transformação", "Reescreve o texto selecionado"),
        }
    }
}

#[derive(Clone, Copy, PartialEq, Eq, Debug, Serialize, Deserialize)]
pub enum Cleanup {
    None,
    Light,
    Medium,
    High,
}

#[derive(Clone, Copy, PartialEq, Eq, Debug, Serialize, Deserialize)]
pub enum Style {
    Formal,
    Casual,
    Excited,
    VeryCasual,
}

#[derive(Clone, Copy, PartialEq, Eq, Debug, Serialize, Deserialize)]
pub enum AppKind {
    Work,
    Email,
    Personal,
    Other,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
#[serde(default)]
pub struct Styles {
    pub work: Style,
    pub email: Style,
    pub personal: Style,
    pub other: Style,
}
impl Default for Styles {
    fn default() -> Self {
        Styles { work: Style::Formal, email: Style::Formal, personal: Style::Formal, other: Style::Formal }
    }
}
impl Styles {
    pub fn get(&self, k: AppKind) -> Style {
        match k {
            AppKind::Work => self.work,
            AppKind::Email => self.email,
            AppKind::Personal => self.personal,
            AppKind::Other => self.other,
        }
    }
    pub fn set(&mut self, k: AppKind, s: Style) {
        match k {
            AppKind::Work => self.work = s,
            AppKind::Email => self.email = s,
            AppKind::Personal => self.personal = s,
            AppKind::Other => self.other = s,
        }
    }
}

#[derive(Clone, Debug, Default, Serialize, Deserialize, PartialEq)]
#[serde(default)]
pub struct ProviderCfg {
    pub url: String,
    pub model: String,
    /// Chave cifrada pelo Windows (DPAPI), em hexadecimal: só esta conta neste PC consegue abrir.
    pub key: String,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
#[serde(default)]
pub struct AsrCfg {
    /// "local" ou "server"
    pub engine: String,
    pub model: String,
    pub gpu: bool,
    pub server_url: String,
    pub server_model: String,
    pub server_key: String,
}
impl Default for AsrCfg {
    fn default() -> Self {
        AsrCfg {
            engine: "local".into(),
            model: "ptbr-q5".into(),
            gpu: true,
            server_url: "http://localhost:8000/v1".into(),
            server_model: "openai/whisper-large-v3-turbo".into(),
            server_key: String::new(),
        }
    }
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
#[serde(default)]
pub struct Transform {
    pub id: String,
    pub name: String,
    pub subtitle: String,
    pub prompt: String,
    pub rules: Vec<(String, bool)>,
    pub builtin: bool,
}
impl Default for Transform {
    fn default() -> Self {
        Transform {
            id: new_id(),
            name: String::new(),
            subtitle: "Sua instrução".into(),
            prompt: String::new(),
            rules: vec![],
            builtin: false,
        }
    }
}

pub fn default_transforms() -> Vec<Transform> {
    vec![
        Transform {
            id: "polir".into(),
            name: "Polir".into(),
            subtitle: "Mais clareza e concisão".into(),
            prompt: String::new(),
            rules: [
                "Deixar mais conciso",
                "Reescrever para ficar mais claro",
                "Reordenar para facilitar a leitura",
                "Dar estrutura para facilitar a leitura",
                "Manter o seu tom",
            ]
            .iter()
            .map(|s| (s.to_string(), true))
            .collect(),
            builtin: true,
        },
        Transform {
            id: "prompt".into(),
            name: "Engenheiro de prompt".into(),
            subtitle: "Monta bons prompts para IA".into(),
            prompt: "Transforme a fala solta e desorganizada em um prompt limpo e eficiente para uma IA. \
                     Use as linhas Papel, Tarefa, Pontos principais e Tom quando houver informação para elas. \
                     Não invente requisitos que a pessoa não disse."
                .into(),
            rules: vec![],
            builtin: true,
        },
    ]
}

/// Modelo de voz escolhido pela pessoa numa busca no Hugging Face.
#[derive(Clone, Debug, Default, Serialize, Deserialize, PartialEq)]
#[serde(default)]
pub struct CustomModel {
    pub repo: String,
    pub file: String,
    pub bytes: u64,
    pub sha256: String,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
#[serde(default)]
pub struct Settings {
    pub user_name: String,
    /// "light" | "dark" | "system"
    pub theme: String,
    pub zoom: f32,
    pub shortcuts: Vec<(Action, Vec<u16>)>,
    pub mic: String,
    pub languages: Vec<String>,
    pub asr: AsrCfg,
    /// Modelos de voz achados na busca, além dos sugeridos.
    pub custom_models: Vec<CustomModel>,
    pub llm_on: bool,
    pub provider: String,
    pub providers: BTreeMap<String, ProviderCfg>,
    pub cleanup: Cleanup,
    pub styles: Styles,
    pub transforms: Vec<Transform>,
    pub transforms_on: bool,
    pub auto_transform: Option<String>,
    pub command_mode: bool,
    pub press_enter: bool,
    pub show_bar: bool,
    pub bar_pos: Option<(f32, f32)>,
    pub sounds: bool,
    pub mute_audio: bool,
    pub autostart: bool,
    pub notifications: bool,
    /// "store" | "day" | "never"
    pub keep: String,
    pub hidden_cards: Vec<String>,
    pub sidebar_open: bool,
}

use crate::keys::vk;
pub fn default_shortcuts() -> Vec<(Action, Vec<u16>)> {
    vec![
        (Action::Ptt, vec![vk::CTRL, vk::WIN]),
        (Action::HandsFree, vec![vk::CTRL, vk::WIN, vk::SPACE]),
        (Action::Command, vec![vk::CTRL, vk::WIN, vk::ALT]),
        (Action::PasteLast, vec![vk::SHIFT, vk::ALT, b'Z' as u16]),
        (Action::CopyLast, vec![vk::SHIFT, vk::ALT, b'X' as u16]),
        (Action::Cancel, vec![vk::ESC]),
        (Action::Transform(0), vec![vk::WIN, vk::ALT, b'1' as u16]),
        (Action::Transform(1), vec![vk::WIN, vk::ALT, b'2' as u16]),
    ]
}

impl Default for Settings {
    fn default() -> Self {
        Settings {
            user_name: String::new(),
            theme: "light".into(),
            zoom: 1.0,
            shortcuts: default_shortcuts(),
            mic: String::new(),
            languages: vec!["pt".into()],
            asr: AsrCfg::default(),
            custom_models: vec![],
            llm_on: false,
            provider: "vllm".into(),
            providers: BTreeMap::new(),
            cleanup: Cleanup::Light,
            styles: Styles::default(),
            transforms: default_transforms(),
            transforms_on: true,
            auto_transform: None,
            command_mode: false,
            press_enter: false,
            show_bar: true,
            bar_pos: None,
            sounds: true,
            mute_audio: false,
            autostart: false,
            notifications: true,
            keep: "store".into(),
            hidden_cards: vec![],
            sidebar_open: true,
        }
    }
}

impl Settings {
    pub fn path() -> PathBuf {
        data_dir().join("preferencias.json")
    }
    pub fn load() -> Self {
        let s: Settings = read(&Self::path());
        for c in &s.custom_models {
            crate::engine::register(c);
        }
        s
    }
    pub fn save(&self) {
        let _ = write(&Self::path(), self);
    }
    pub fn shortcut(&self, a: Action) -> Option<&Vec<u16>> {
        self.shortcuts.iter().find(|(x, _)| *x == a).map(|(_, k)| k)
    }
    pub fn shortcut_text(&self, a: Action) -> String {
        self.shortcut(a).map(|k| crate::keys::combo_text(k)).unwrap_or_else(|| "sem atalho".into())
    }
}

// ---------------------------------------------------------------- histórico

#[derive(Clone, Copy, PartialEq, Eq, Debug, Serialize, Deserialize, Default)]
pub enum Status {
    #[default]
    Done,
    Cancelled,
    Failed,
    Empty,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(default)]
pub struct Entry {
    pub id: String,
    pub at: DateTime<Local>,
    /// O que o reconhecimento de voz ouviu.
    pub raw: String,
    /// O que foi colado.
    pub text: String,
    /// Mostra `raw` no lugar do texto da IA.
    pub undone: bool,
    pub app: String,
    pub words: u32,
    pub secs: f32,
    pub speech_secs: f32,
    pub status: Status,
    pub audio: bool,
    pub by: String,
    pub ai: String,
    pub fixes: u32,
    pub dict_fixes: u32,
    pub ms: u32,
    pub note: String,
}
impl Default for Entry {
    fn default() -> Self {
        Entry {
            id: new_id(),
            at: Local::now(),
            raw: String::new(),
            text: String::new(),
            undone: false,
            app: String::new(),
            words: 0,
            secs: 0.0,
            speech_secs: 0.0,
            status: Status::Done,
            audio: false,
            by: String::new(),
            ai: String::new(),
            fixes: 0,
            dict_fixes: 0,
            ms: 0,
            note: String::new(),
        }
    }
}
impl Entry {
    pub fn shown(&self) -> &str {
        if self.undone || self.text.is_empty() {
            &self.raw
        } else {
            &self.text
        }
    }
    pub fn audio_path(id: &str) -> PathBuf {
        data_dir().join("audio").join(format!("{id}.wav"))
    }
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
#[serde(default)]
pub struct Word {
    pub word: String,
    /// Grafia errada que vira `word`; vazio = só vocabulário.
    pub from: String,
    pub star: bool,
    pub at: DateTime<Local>,
}
impl Default for Word {
    fn default() -> Self {
        Word { word: String::new(), from: String::new(), star: false, at: Local::now() }
    }
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
#[serde(default)]
pub struct Snippet {
    pub trigger: String,
    pub text: String,
    pub at: DateTime<Local>,
}
impl Default for Snippet {
    fn default() -> Self {
        Snippet { trigger: String::new(), text: String::new(), at: Local::now() }
    }
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(default)]
pub struct Note {
    pub id: String,
    pub text: String,
    pub pinned: bool,
    pub at: DateTime<Local>,
    /// Versões anteriores: quando, por quê e o texto.
    pub versions: Vec<(DateTime<Local>, String, String)>,
}
impl Default for Note {
    fn default() -> Self {
        Note { id: new_id(), text: String::new(), pinned: false, at: Local::now(), versions: vec![] }
    }
}
impl Note {
    pub fn title(&self) -> String {
        let t = self.text.lines().map(str::trim).find(|l| !l.is_empty()).unwrap_or("Nota sem título");
        t.trim_start_matches(['#', '-', '*', ' ']).chars().take(60).collect()
    }
}

#[derive(Clone, Debug, Serialize, Deserialize, Default, PartialEq)]
#[serde(default)]
pub struct Line {
    pub ms: u64,
    pub me: bool,
    pub text: String,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(default)]
pub struct Meeting {
    pub id: String,
    pub title: String,
    pub at: DateTime<Local>,
    pub secs: u64,
    pub notes: String,
    pub lines: Vec<Line>,
    pub summary: String,
}
impl Default for Meeting {
    fn default() -> Self {
        Meeting {
            id: new_id(),
            title: String::new(),
            at: Local::now(),
            secs: 0,
            notes: String::new(),
            lines: vec![],
            summary: String::new(),
        }
    }
}

#[derive(Default)]
pub struct Library {
    pub history: Vec<Entry>,
    pub words: Vec<Word>,
    pub snippets: Vec<Snippet>,
    pub notes: Vec<Note>,
    pub meetings: Vec<Meeting>,
}

impl Library {
    pub fn load() -> Self {
        let d = data_dir();
        Library {
            history: read(&d.join("historico.json")),
            words: read(&d.join("dicionario.json")),
            snippets: read(&d.join("atalhos-de-texto.json")),
            notes: read(&d.join("rascunhos.json")),
            meetings: read(&d.join("reunioes.json")),
        }
    }
    pub fn save_history(&self) {
        let _ = write(&data_dir().join("historico.json"), &self.history);
    }
    pub fn save_words(&self) {
        let _ = write(&data_dir().join("dicionario.json"), &self.words);
    }
    pub fn save_snippets(&self) {
        let _ = write(&data_dir().join("atalhos-de-texto.json"), &self.snippets);
    }
    pub fn save_notes(&self) {
        let _ = write(&data_dir().join("rascunhos.json"), &self.notes);
    }
    pub fn save_meetings(&self) {
        let _ = write(&data_dir().join("reunioes.json"), &self.meetings);
    }

    /// Aplica a política de guarda: áudio some depois de 14 dias; "24 horas" apaga o texto também.
    pub fn expire(&mut self, keep: &str, now: DateTime<Local>) {
        let mut changed = false;
        if keep == "day" {
            let old: Vec<String> =
                self.history.iter().filter(|e| now - e.at > Duration::hours(24)).map(|e| e.id.clone()).collect();
            changed |= !old.is_empty();
            for id in &old {
                let _ = std::fs::remove_file(Entry::audio_path(id));
            }
            self.history.retain(|e| !old.contains(&e.id));
        }
        for e in self.history.iter_mut().filter(|e| e.audio && now - e.at > Duration::days(AUDIO_KEEP_DAYS)) {
            let _ = std::fs::remove_file(Entry::audio_path(&e.id));
            e.audio = false;
            changed = true;
        }
        if changed {
            self.save_history();
        }
    }
}

// ---------------------------------------------------------------- estatísticas

#[derive(Default, Clone, Debug, PartialEq)]
pub struct Stats {
    pub words: u64,
    pub wpm: u32,
    pub streak: u32,
    pub best_streak: u32,
    /// Programa, ditados e palavras.
    pub apps: Vec<(String, u32, u64)>,
    pub days: BTreeMap<NaiveDate, u64>,
    pub fixes: u64,
    pub dict_fixes: u64,
    pub dictations: u32,
}

/// Total, velocidade (média dos 100 ditados mais recentes, como no original) e dias seguidos.
pub fn stats(history: &[Entry], today: NaiveDate) -> Stats {
    let mut s = Stats::default();
    let mut by_app: BTreeMap<String, (u32, u64)> = BTreeMap::new();
    let mut recent: Vec<&Entry> = vec![];
    for e in history.iter().filter(|e| e.status == Status::Done && e.words > 0) {
        s.words += e.words as u64;
        s.dictations += 1;
        s.fixes += e.fixes as u64;
        s.dict_fixes += e.dict_fixes as u64;
        *s.days.entry(e.at.date_naive()).or_default() += e.words as u64;
        if !e.app.is_empty() {
            let a = by_app.entry(e.app.clone()).or_default();
            a.0 += 1;
            a.1 += e.words as u64;
        }
        recent.push(e);
    }
    recent.sort_by_key(|e| std::cmp::Reverse(e.at));
    let (mut secs, mut words) = (0.0, 0.0);
    for e in recent.iter().take(100) {
        secs += if e.speech_secs > 0.0 { e.speech_secs } else { e.secs };
        words += e.words as f32;
    }
    if secs > 0.0 {
        s.wpm = (words / (secs / 60.0)).round() as u32;
    }
    s.apps = by_app.into_iter().map(|(k, v)| (k, v.0, v.1)).collect();
    s.apps.sort_by_key(|a| std::cmp::Reverse(a.1));
    let (mut run, mut prev): (u32, Option<NaiveDate>) = (0, None);
    for d in s.days.keys() {
        run = if prev.is_some_and(|p| *d - p == Duration::days(1)) { run + 1 } else { 1 };
        s.best_streak = s.best_streak.max(run);
        prev = Some(*d);
    }
    // a sequência vale até o fim do dia seguinte ao último ditado
    s.streak = if prev.is_some_and(|p| today - p <= Duration::days(1)) { run } else { 0 };
    s
}

#[cfg(test)]
mod tests {
    use super::*;
    use chrono::TimeZone;

    fn at(d: u32, words: u32, secs: f32) -> Entry {
        Entry {
            at: Local.with_ymd_and_hms(2026, 12, d, 10, 0, 0).unwrap(),
            words,
            secs,
            app: "Bloco".into(),
            ..Default::default()
        }
    }

    #[test]
    fn streak_and_speed() {
        let h = vec![at(10, 100, 60.0), at(15, 30, 10.0), at(16, 30, 10.0), at(16, 30, 10.0)];
        let s = stats(&h, NaiveDate::from_ymd_opt(2026, 12, 17).unwrap());
        assert_eq!((s.words, s.streak, s.best_streak), (190, 2, 2));
        assert_eq!(s.wpm, 127);
        assert_eq!(stats(&h, NaiveDate::from_ymd_opt(2026, 12, 18).unwrap()).streak, 0);
    }

    #[test]
    fn old_settings_file_still_opens() {
        let s: Settings = serde_json::from_str(r#"{"theme":"dark"}"#).unwrap();
        assert_eq!(s.theme, "dark");
        assert_eq!(s.cleanup, Cleanup::Light);
        assert!(s.shortcut(Action::Ptt).is_some());
    }
}
