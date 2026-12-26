//! Regras de texto que funcionam sem IA: comandos de voz, atalhos de texto, dicionário e limpeza leve.
use crate::store::{Snippet, Style, Word};

/// Fala sem pontuação nas bordas, com espaços simples e em minúsculas.
pub fn normalize(s: &str) -> String {
    s.trim_matches(|c: char| !c.is_alphanumeric()).split_whitespace().collect::<Vec<_>>().join(" ").to_lowercase()
}

#[derive(Debug, PartialEq, Clone)]
pub enum Spoken {
    Undo,
    Text(String),
}

/// A fala inteira é um comando?
pub fn full_command(s: &str) -> Option<Spoken> {
    match normalize(s).as_str() {
        "apaga isso" | "apagar isso" | "apague isso" | "apaga" | "apagar" | "apague" | "desfazer" | "desfaz"
        | "desfaça" => Some(Spoken::Undo),
        "parágrafo" | "paragrafo" | "novo parágrafo" | "novo paragrafo" => Some(Spoken::Text("\n\n".into())),
        "nova linha" => Some(Spoken::Text("\n".into())),
        _ => None,
    }
}

pub fn find_snippet<'a>(s: &str, list: &'a [Snippet]) -> Option<&'a Snippet> {
    let n = normalize(s);
    if n.is_empty() {
        return None;
    }
    list.iter().find(|x| normalize(&x.trigger) == n)
}

#[derive(Debug, Clone, PartialEq)]
struct Tok<'a> {
    text: &'a str,
    word: bool,
}

fn tokens(s: &str) -> Vec<Tok<'_>> {
    let mut out = vec![];
    let mut start = 0;
    let mut kind: Option<bool> = None;
    for (i, c) in s.char_indices() {
        let w = c.is_alphanumeric();
        if let Some(k) = kind.filter(|k| *k != w) {
            out.push(Tok { text: &s[start..i], word: k });
            start = i;
        }
        kind = Some(w);
    }
    if let Some(k) = kind {
        out.push(Tok { text: &s[start..], word: k });
    }
    out
}

/// Troca `from` por `to` em palavras inteiras, sem diferenciar maiúsculas.
fn replace_phrase(s: &str, from: &str, to: &str) -> (String, u32) {
    let pat: Vec<(String, bool)> =
        tokens(from.trim()).iter().map(|t| (t.text.trim().to_lowercase(), t.word)).collect();
    if pat.is_empty() || to.is_empty() {
        return (s.to_string(), 0);
    }
    let toks = tokens(s);
    let (mut out, mut n, mut i) = (String::new(), 0, 0);
    while i < toks.len() {
        let hit = i + pat.len() <= toks.len()
            && pat.iter().zip(&toks[i..]).all(|((p, w), t)| *w == t.word && *p == t.text.trim().to_lowercase());
        if hit {
            let old: String = toks[i..i + pat.len()].iter().map(|t| t.text).collect();
            if old != to {
                n += 1;
            }
            out.push_str(to);
            i += pat.len();
        } else {
            out.push_str(toks[i].text);
            i += 1;
        }
    }
    (out, n)
}

/// Dicionário: correções (errado → certo) e a grafia exata das palavras cadastradas.
pub fn apply_dictionary(s: &str, words: &[Word]) -> (String, u32) {
    let mut list: Vec<(&str, &str)> = words
        .iter()
        .map(|w| (if w.from.trim().is_empty() { w.word.trim() } else { w.from.trim() }, w.word.trim()))
        .collect();
    list.sort_by_key(|(f, _)| std::cmp::Reverse(f.chars().count()));
    let (mut out, mut n) = (s.to_string(), 0);
    for (f, t) in list {
        let (o, k) = replace_phrase(&out, f, t);
        out = o;
        n += k;
    }
    (out, n)
}

/// "novo parágrafo" e "nova linha" no meio da fala viram quebras de linha.
pub fn inline_breaks(s: &str) -> String {
    let toks = tokens(s);
    let mut out = String::new();
    let mut i = 0;
    while i < toks.len() {
        let pair = |a: &str, b: &[&str]| {
            toks[i].word
                && toks[i].text.to_lowercase() == a
                && toks.get(i + 1).is_some_and(|t| t.text.trim().is_empty())
                && toks.get(i + 2).is_some_and(|t| b.contains(&t.text.to_lowercase().as_str()))
        };
        let brk = if pair("novo", &["parágrafo", "paragrafo"]) {
            Some("\n\n")
        } else if pair("nova", &["linha"]) {
            Some("\n")
        } else {
            None
        };
        if let Some(b) = brk {
            // a vírgula antes do comando é só a pausa da fala
            let keep = out.trim_end_matches(|c: char| c.is_whitespace() || c == ',').len();
            out.truncate(keep);
            out.push_str(b);
            i += 3;
            if let Some(t) = toks.get(i).filter(|t| !t.word) {
                out.push_str(t.text.trim_start_matches(|c: char| c.is_whitespace() || ",.;:!?…".contains(c)));
                i += 1;
            }
        } else {
            out.push_str(toks[i].text);
            i += 1;
        }
    }
    out
}

pub fn count_breaks(s: &str) -> usize {
    inline_breaks(s).matches('\n').count()
}

pub fn word_count(s: &str) -> u32 {
    s.split_whitespace().filter(|w| w.chars().any(char::is_alphanumeric)).count() as u32
}

const FILLERS: &[&str] =
    &["hum", "hmm", "hm", "ãã", "ã", "ãh", "ahn", "hã", "éé", "ééé", "uh", "uhm", "umm", "ééh", "humm"];

/// Limpeza leve sem IA: tira hesitações e palavras gaguejadas, arruma espaços e a maiúscula inicial.
pub fn light_cleanup(s: &str) -> (String, u32) {
    let mut n = 0;
    let mut kept: Vec<String> = vec![];
    for w in s.split_whitespace() {
        let bare = normalize(w);
        if FILLERS.contains(&bare.as_str()) {
            n += 1;
            // "vamos hum." → "vamos.": o ponto final da hesitação passa para a palavra anterior
            if let (Some(c), Some(last)) = (w.chars().last().filter(|c| ".!?".contains(*c)), kept.last_mut()) {
                if last.ends_with(',') {
                    last.pop();
                }
                if last.ends_with(char::is_alphanumeric) {
                    last.push(c);
                }
            }
            continue;
        }
        // "o o relatório": repetição colada de palavra curta é gagueira; "muito muito" é ênfase
        let stutter = kept.last().is_some_and(|p| {
            normalize(p) == bare
                && (1..=3).contains(&bare.chars().count())
                && bare.chars().all(char::is_alphabetic)
                && p.ends_with(char::is_alphanumeric)
                && !matches!(bare.as_str(), "não" | "sim" | "bem" | "já" | "vai" | "há" | "tá" | "oi")
        });
        if stutter {
            n += 1;
            kept.pop();
        }
        kept.push(w.to_string());
    }
    let mut t = kept.join(" ");
    for (a, b) in [(" ,", ","), (" .", "."), (",,", ","), (",.", ".")] {
        t = t.replace(a, b);
    }
    (capitalize(&t), n)
}

pub fn capitalize(s: &str) -> String {
    let mut c = s.chars();
    match c.next() {
        Some(f) => f.to_uppercase().collect::<String>() + c.as_str(),
        None => String::new(),
    }
}

/// O acabamento do estilo que dá para fazer com segurança sem IA.
pub fn apply_style(s: &str, style: Style) -> String {
    let t = s.trim_end();
    let dot = t.ends_with('.') && !t.ends_with("..");
    let bare = if dot { &t[..t.len() - 1] } else { t };
    match style {
        Style::Formal => s.to_string(),
        // texto longo mantém o ponto: mais de 10 frases já não é uma mensagem rápida
        Style::Casual if t.split(['.', '!', '?']).filter(|p| !p.trim().is_empty()).count() > 10 => s.to_string(),
        Style::Casual => bare.to_string(),
        Style::VeryCasual => bare.to_lowercase(),
        Style::Excited => format!("{bare}{}", if dot { "!" } else { "" }),
    }
}

/// "aperte enter" no fim da fala: devolve o texto sem o comando.
pub fn take_press_enter(s: &str) -> Option<String> {
    let t = s.trim_end_matches(|c: char| c.is_whitespace() || ".!,".contains(c));
    let low = t.to_lowercase();
    if low.len() != t.len() {
        return None;
    }
    for c in ["aperte enter", "aperta enter", "apertar enter", "pressione enter", "press enter"] {
        if let Some(rest) = low.strip_suffix(c) {
            return Some(t[..rest.len()].trim_end().trim_end_matches(',').to_string());
        }
    }
    None
}

#[derive(Clone, Copy, PartialEq, Debug)]
pub enum Diff {
    Same,
    Added,
    Removed,
}

/// Diferença por palavras entre o que foi dito e o que foi colado.
pub fn diff(a: &str, b: &str) -> Vec<(Diff, String)> {
    let x: Vec<&str> = a.split_whitespace().collect();
    let y: Vec<&str> = b.split_whitespace().collect();
    if x.len() * y.len() > 4_000_000 {
        return vec![(Diff::Removed, a.into()), (Diff::Added, b.into())];
    }
    let w = y.len() + 1;
    let mut t = vec![0u32; (x.len() + 1) * w];
    for i in (0..x.len()).rev() {
        for j in (0..y.len()).rev() {
            t[i * w + j] =
                if x[i] == y[j] { t[(i + 1) * w + j + 1] + 1 } else { t[(i + 1) * w + j].max(t[i * w + j + 1]) };
        }
    }
    let mut out: Vec<(Diff, String)> = vec![];
    let mut push = |d: Diff, s: &str| match out.last_mut() {
        Some((k, v)) if *k == d => {
            v.push(' ');
            v.push_str(s);
        }
        _ => out.push((d, s.to_string())),
    };
    let (mut i, mut j) = (0, 0);
    while i < x.len() || j < y.len() {
        if i < x.len() && j < y.len() && x[i] == y[j] {
            push(Diff::Same, x[i]);
            i += 1;
            j += 1;
        } else if j >= y.len() || (i < x.len() && t[(i + 1) * w + j] >= t[i * w + j + 1]) {
            push(Diff::Removed, x[i]);
            i += 1;
        } else {
            push(Diff::Added, y[j]);
            j += 1;
        }
    }
    out
}

pub fn changed_words(a: &str, b: &str) -> u32 {
    let d = diff(a, b);
    let n = |k| d.iter().filter(|(x, _)| *x == k).map(|(_, s)| word_count(s)).sum::<u32>();
    n(Diff::Removed).max(n(Diff::Added))
}

/// Palavras erradas (trocadas, a mais ou faltando) em relação ao texto de referência, e quantas ele tem.
/// Ignora maiúsculas e pontuação; acentos contam.
pub fn word_errors(reference: &str, heard: &str) -> (usize, usize) {
    let words = |s: &str| -> Vec<String> {
        s.split_whitespace()
            .map(|w| w.trim_matches(|c: char| !c.is_alphanumeric()).to_lowercase())
            .filter(|w| !w.is_empty())
            .collect()
    };
    let (a, b) = (words(reference), words(heard));
    let mut row: Vec<usize> = (0..=b.len()).collect();
    for (i, x) in a.iter().enumerate() {
        let mut prev = row[0];
        row[0] = i + 1;
        for (j, y) in b.iter().enumerate() {
            let cur = row[j + 1];
            row[j + 1] = if x == y { prev } else { 1 + prev.min(cur).min(row[j]) };
            prev = cur;
        }
    }
    (row[b.len()], a.len())
}

// ---------------------------------------------------------------- encaixar o ditado no texto que já existe

const LINKS: &str = "—`,-/:;()[]{} ";
const OPERATORS: &str = "\\/|-&*+=~";
const CLOSERS: &str = "!%),.:;>?]}";

/// Palavras que só começam com maiúscula por estarem no início da frase. Qualquer outra pode ser um nome: fica como está.
const COMMON: &[&str] = &[
    "a", "o", "as", "os", "um", "uma", "uns", "umas", "e", "ou", "mas", "porém", "então", "aí", "que", "se", "como", "quando", "onde", "porque", "pois",
    "por", "para", "pra", "pro", "de", "do", "da", "dos", "das", "em", "no", "na", "nos", "nas", "com", "sem", "sobre", "até", "entre", "desde", "ao", "à",
    "eu", "você", "vocês", "ele", "ela", "eles", "elas", "nós", "gente", "me", "te", "meu", "minha", "seu", "sua", "nosso", "nossa", "isso", "isto", "este",
    "esta", "esse", "essa", "aquele", "aquela", "aquilo", "não", "sim", "já", "ainda", "também", "só", "mais", "menos", "muito", "muita", "bem", "agora",
    "hoje", "ontem", "amanhã", "depois", "antes", "aqui", "ali", "lá", "é", "está", "foi", "era", "tem", "tinha", "vai", "vou", "vamos", "pode", "preciso",
    "quero", "acho", "todo", "toda", "todos", "todas", "cada", "qual", "quem", "the", "an", "and", "or", "but", "so", "if", "when", "where", "because",
    "to", "of", "in", "on", "at", "with", "without", "for", "from", "you", "he", "she", "it", "we", "they", "my", "your", "this", "that", "is", "are", "was",
];

fn emoji(c: char) -> bool {
    matches!(c as u32, 0x1F000..=0x1FAFF | 0x2600..=0x27BF | 0xFE0F | 0x200D | 0x20E3 | 0xFFFC)
}
fn closing_quote(v: &[char], i: usize) -> bool {
    "\"'”’".contains(v[i]) && i > 0 && !v[i - 1].is_whitespace() && !"([{<—–-/:".contains(v[i - 1])
}
/// O texto antes do cursor está no meio de uma frase?
fn mid_sentence(before: &str) -> bool {
    let v: Vec<char> = before.trim_end_matches([' ', '\u{a0}']).chars().collect();
    for i in (0..v.len()).rev() {
        let c = v[i];
        if "‼⁉❗❕❓❔".contains(c) {
            return false;
        }
        if c.is_alphanumeric() {
            return true;
        }
        if !emoji(c) && !LINKS.contains(c) && !closing_quote(&v, i) {
            return false;
        }
    }
    false
}
/// O texto depois do cursor continua a mesma frase?
fn goes_on(after: &str) -> bool {
    for c in after.trim_start_matches([' ', '\u{a0}']).chars() {
        if c.is_lowercase() || "!%,.:;>?".contains(c) {
            return true;
        }
        if !LINKS.contains(c) {
            return false;
        }
    }
    false
}
fn needs_space(before: &str) -> bool {
    let v: Vec<char> = before.chars().collect();
    let Some(&last) = v.last() else { return false };
    if last.is_alphanumeric() {
        return true;
    }
    let mut n = v.len();
    while n > 0 && (emoji(v[n - 1]) || closing_quote(&v, n - 1)) {
        n -= 1;
    }
    n < v.len() || CLOSERS.contains(last) || (OPERATORS.contains(last) && (v.len() == 1 || v[v.len() - 2] == ' '))
}
fn lower_first(s: &str, names: &[crate::store::Word]) -> String {
    let w: String = s.chars().take_while(|c| c.is_alphanumeric() || *c == '-').collect();
    let low = w.to_lowercase();
    if w == low || !COMMON.contains(&low.as_str()) || names.iter().any(|n| n.word == w) {
        return s.into();
    }
    format!("{low}{}", &s[w.len()..])
}

/// Espaços, maiúscula inicial e ponto final conforme o que há em volta do cursor.
pub fn fit(s: &str, before: &str, after: &str, selected: &str, names: &[crate::store::Word]) -> String {
    let mut t = s.trim_matches(' ').to_string();
    if t.is_empty() {
        return t;
    }
    let stop = ['!', '.', '?'];
    if !selected.trim().is_empty() {
        let r = selected.trim();
        if r.starts_with(|c: char| c.is_lowercase()) {
            t = lower_first(&t, names);
        }
        if !r.ends_with(|c| CLOSERS.contains(c)) {
            t.truncate(t.trim_end_matches(stop).len());
        }
        let (a, b) = (selected.starts_with(' '), selected.ends_with(' '));
        return format!("{}{t}{}", if a { " " } else { "" }, if b { " " } else { "" });
    }
    let before = before.rsplit(['\n', '\r']).next().unwrap_or("");
    let after = after.split(['\n', '\r']).next().unwrap_or("");
    if mid_sentence(before) {
        t = lower_first(&t, names);
    }
    if goes_on(after) {
        t.truncate(t.trim_end_matches(stop).len());
    }
    if needs_space(before) && !t.starts_with('\n') {
        t.insert(0, ' ');
    }
    let mut a = after.chars();
    let (x, y) = (a.next(), a.next());
    if !t.ends_with('\n') && x.is_none_or(|c| c.is_alphanumeric() || (OPERATORS.contains(c) && y == Some(' '))) {
        t.push(' ');
    }
    t
}

#[cfg(test)]
mod tests {
    use super::*;

    fn w(word: &str, from: &str) -> Word {
        Word { word: word.into(), from: from.into(), ..Default::default() }
    }

    #[test]
    fn commands() {
        assert_eq!(full_command(" Apaga isso."), Some(Spoken::Undo));
        assert_eq!(full_command("Parágrafo."), Some(Spoken::Text("\n\n".into())));
        assert_eq!(full_command("por favor apaga isso"), None);
        assert_eq!(inline_breaks("Acabou hoje. Novo parágrafo. Amanhã tem mais"), "Acabou hoje.\n\nAmanhã tem mais");
        assert_eq!(inline_breaks("Primeira linha, nova linha, segunda"), "Primeira linha\nsegunda");
        assert_eq!(inline_breaks("uma nova linhagem"), "uma nova linhagem");
    }

    #[test]
    fn dictionary() {
        let d = [w("Wispr", "uísper"), w("GitHub", ""), w("São José", "")];
        assert_eq!(apply_dictionary("abri o github e o Uísper.", &d), ("abri o GitHub e o Wispr.".into(), 2));
        assert_eq!(apply_dictionary("em são josé, githubs", &d), ("em São José, githubs".into(), 1));
    }

    #[test]
    fn cleanup_keeps_meaning() {
        assert_eq!(light_cleanup("hum o o relatório ãã ficou pronto").0, "O relatório ficou pronto");
        assert_eq!(light_cleanup("Não, não é muito muito caro.").0, "Não, não é muito muito caro.");
        assert_eq!(light_cleanup("É isso.").0, "É isso.");
        assert_eq!(light_cleanup("Vamos, hum.").0, "Vamos.");
    }

    #[test]
    fn styles_and_enter() {
        assert_eq!(apply_style("Oi, tudo bem. Até já.", Style::Casual), "Oi, tudo bem. Até já");
        assert_eq!(apply_style("Oi, Ana.", Style::VeryCasual), "oi, ana");
        assert_eq!(apply_style("Legal.", Style::Excited), "Legal!");
        assert_eq!(take_press_enter("Pode mandar, aperte enter."), Some("Pode mandar".into()));
        assert_eq!(take_press_enter("o enter"), None);
    }

    #[test]
    fn diff_words() {
        assert_eq!(changed_words("é então vamos lá", "Então vamos lá"), 2);
        assert!(diff("a b", "a b").iter().all(|d| d.0 == Diff::Same));
    }

    #[test]
    fn fits_the_text_around_the_cursor() {
        let f = |s, b, a, sel| fit(s, b, a, sel, &[]);
        assert_eq!(f("Oi, tudo bem?", "", "", ""), "Oi, tudo bem? ");
        assert_eq!(f("Até amanhã.", "Combinado.", "", ""), " Até amanhã. ");
        assert_eq!(f("Até amanhã.", "Combinado. ", "", ""), "Até amanhã. ");
        // no meio da frase: minúscula e sem ponto
        assert_eq!(f("Para a reunião.", "Vou levar ", " de amanhã", ""), "para a reunião");
        // um nome continua com maiúscula
        assert_eq!(f("Marina chegou.", "Ontem a", "", ""), " Marina chegou. ");
        assert_eq!(f("Depois.", "primeira linha\n", "", ""), "Depois. ");
        assert_eq!(f("Agora.", "", "", "depois "), "agora ");
        assert_eq!(f("Veja.", "(", ")", ""), "Veja.");
        assert_eq!(f("linha\n", "", "", ""), "linha\n");
    }

    #[test]
    fn counts_word_errors() {
        assert_eq!(word_errors("Bom dia, pessoal.", "bom dia pessoal"), (0, 3));
        assert_eq!(word_errors("Bom dia, pessoal.", "Bom dia pessoal, tudo bem?"), (2, 3));
        assert_eq!(word_errors("falem com a Juliana", "falem com Juliana"), (1, 4));
        assert_eq!(word_errors("vendas e sugestões", "vendas é sugestões"), (1, 3));
    }
}
