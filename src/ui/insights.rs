//! Números: velocidade, dias seguidos, correções e programas mais usados.
use super::kit::*;
use super::{scaffold, Window};
use crate::icons;
use chrono::{Datelike, Duration, Local};
use eframe::egui::*;

/// Velocidade média de quem digita (para comparar).
const TYPING_WPM: u32 = 40;

impl Window {
    pub fn insights(&mut self, ui: &mut Ui) {
        let p = pal(ui);
        let s = self.stats.clone();
        scaffold(ui, "Seus *números*", "Calculados aqui mesmo, a partir do seu histórico.", |ui| {
            if s.dictations == 0 {
                card(ui, 8, |ui| empty(ui, icons::CHART_COLUMN, "Ainda não há o que contar", "Dite alguma coisa e volte aqui."));
                return;
            }
            let w = (ui.available_width() - 28.0) / 3.0;
            ui.horizontal_top(|ui| {
                ui.spacing_mut().item_spacing.x = 14.0;
                // velocidade, com um arco de 0 a 200
                let r = tile(ui, w, 214.0, "Palavras por minuto");
                let c = pos2(r.center().x, r.top() + 136.0);
                let v = (s.wpm as f32 / 200.0).min(1.0);
                arc(ui, c, 74.0, 1.0, p.sec);
                arc(ui, c, 74.0, v, ORANGE);
                ui.painter().text(pos2(c.x, c.y - 20.0), Align2::CENTER_CENTER, s.wpm.to_string(), serif(46.0), p.fg);
                let x = s.wpm as f32 / TYPING_WPM as f32;
                let t = if x >= 1.2 { format!("{:.1}× a velocidade de digitar", x).replace('.', ",") } else { "Média dos últimos 100 ditados".into() };
                ui.painter().text(pos2(c.x, r.bottom() - 28.0), Align2::CENTER_CENTER, t, reg(13.0), p.mute);

                let r = tile(ui, w, 214.0, "Palavras ditadas");
                ui.painter().text(pos2(r.left() + 20.0, r.top() + 88.0), Align2::LEFT_CENTER, num(s.words), serif(52.0), p.fg);
                let saved = (s.words as f32 / TYPING_WPM as f32 - s.words as f32 / s.wpm.max(1) as f32).max(0.0);
                let t = if saved >= 60.0 { format!("Perto de {:.0} h a menos digitando", saved / 60.0) } else { format!("Perto de {saved:.0} min a menos digitando") };
                ui.painter().text(pos2(r.left() + 20.0, r.top() + 134.0), Align2::LEFT_CENTER, t, reg(13.5), p.soft);
                ui.painter().text(pos2(r.left() + 20.0, r.top() + 158.0), Align2::LEFT_CENTER, format!("em {} ditados", num(s.dictations as u64)), reg(13.5), p.mute);

                let r = tile(ui, w, 214.0, "Trabalho poupado");
                for (i, (n, t)) in [(s.fixes, "palavras revisadas"), (s.dict_fixes, "trocas do dicionário")].into_iter().enumerate() {
                    let y = r.top() + 84.0 + i as f32 * 56.0;
                    let a = ui.painter().text(pos2(r.left() + 20.0, y), Align2::LEFT_CENTER, num(n), serif(36.0), p.fg);
                    ui.painter().text(pos2(a.right() + 9.0, y + 4.0), Align2::LEFT_CENTER, t, reg(14.0), p.soft);
                }
            });
            ui.add_space(6.0);

            // calendário das últimas semanas
            let full = ui.available_width();
            let weeks = ((full - 80.0) / 17.0).floor().min(52.0) as i64;
            let r = tile(ui, full, 218.0, "Dias seguidos");
            ui.painter().text(
                pos2(r.right() - 20.0, r.top() + 27.0),
                Align2::RIGHT_CENTER,
                format!("{} agora  ·  recorde de {}", s.streak, s.best_streak),
                reg(13.5),
                p.mute,
            );
            let today = Local::now().date_naive();
            let first = today - Duration::days(today.weekday().num_days_from_sunday() as i64 + 7 * (weeks - 1));
            let top = s.days.values().copied().max().unwrap_or(1) as f32;
            let (x0, y0) = (r.left() + 58.0, r.top() + 66.0);
            for (i, d) in [(1, "seg"), (3, "qua"), (5, "sex")] {
                ui.painter().text(pos2(r.left() + 20.0, y0 + i as f32 * 17.0 + 6.5), Align2::LEFT_CENTER, d, reg(12.0), p.mute);
            }
            const M: [&str; 12] = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"];
            let mut hover = None;
            for wk in 0..weeks {
                for wd in 0..7 {
                    let d = first + Duration::days(wk * 7 + wd);
                    if d > today {
                        continue;
                    }
                    let b = Rect::from_min_size(pos2(x0 + wk as f32 * 17.0, y0 + wd as f32 * 17.0), vec2(13.0, 13.0));
                    let n = s.days.get(&d).copied().unwrap_or(0);
                    let c = if n == 0 { p.sec } else { p.sec.lerp_to_gamma(p.teal, 0.35 + 0.65 * (n as f32 / top).sqrt()) };
                    ui.painter().rect_filled(b, 3.0, c);
                    if d.day() == 1 && wk > 0 {
                        ui.painter().text(pos2(b.left(), y0 - 12.0), Align2::LEFT_CENTER, M[d.month0() as usize], reg(12.0), p.mute);
                    }
                    if ui.rect_contains_pointer(b.expand(2.0)) {
                        hover = Some((d, n));
                    }
                }
            }
            if let Some((d, n)) = hover {
                ui.painter().text(pos2(x0, r.bottom() - 16.0), Align2::LEFT_CENTER, format!("{}: {} palavras", long_date(d), num(n)), reg(12.5), p.mute);
            }
            ui.add_space(6.0);

            if !s.apps.is_empty() {
                let n = s.apps.len().min(6);
                let r = tile(ui, full, 62.0 + n as f32 * 38.0, "Onde você mais dita");
                let max = s.apps[0].1.max(1) as f32;
                for (i, (name, k, words)) in s.apps.iter().take(n).enumerate() {
                    let y = r.top() + 72.0 + i as f32 * 38.0;
                    let c = ui.painter().with_clip_rect(Rect::from_min_max(pos2(r.left(), y - 14.0), pos2(r.left() + 210.0, y + 14.0)));
                    c.text(pos2(r.left() + 20.0, y), Align2::LEFT_CENTER, name, med(14.0), p.fg);
                    let bw = full - 450.0;
                    let b = Rect::from_min_size(pos2(r.left() + 220.0, y - 7.0), vec2((bw * *k as f32 / max).max(8.0), 14.0));
                    ui.painter().rect_filled(b, 7.0, [ORANGE, p.pill_fg, p.teal, p.red, p.mute, p.sec][i]);
                    ui.painter().text(pos2(r.right() - 20.0, y), Align2::RIGHT_CENTER, format!("{k} ditados · {} palavras", num(*words)), reg(13.0), p.mute);
                }
            }
        });
    }
}

fn tile(ui: &mut Ui, w: f32, h: f32, head: &str) -> Rect {
    let p = pal(ui);
    let (r, _) = ui.allocate_exact_size(vec2(w, h), Sense::hover());
    ui.painter().rect(r, 16.0, p.side, Stroke::new(1.0, p.line), StrokeKind::Inside);
    ui.painter().text(pos2(r.left() + 20.0, r.top() + 27.0), Align2::LEFT_CENTER, head, med(14.5), p.fg);
    r
}

fn arc(ui: &Ui, c: Pos2, r: f32, v: f32, color: Color32) {
    let n = 48;
    let pts: Vec<Pos2> = (0..=n)
        .map(|i| {
            let a = std::f32::consts::PI * (1.0 + v * i as f32 / n as f32);
            c + vec2(a.cos(), a.sin()) * r
        })
        .collect();
    ui.painter().add(Shape::line(pts, Stroke::new(11.0, color)));
}
