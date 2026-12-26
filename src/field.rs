//! Olha o campo de texto em foco pela acessibilidade do Windows: dá para escrever nele? o que há em volta do cursor?
//! O texto lido serve só para acertar espaços e maiúsculas na hora de colar; nada é guardado nem enviado.
use std::sync::mpsc::{channel, Sender};
use std::sync::OnceLock;
use std::time::Duration;
use windows::core::Interface;
use windows::Win32::System::Com::{CoCreateInstance, CoInitializeEx, CLSCTX_ALL, COINIT_MULTITHREADED};
use windows::Win32::UI::Accessibility::*;

/// Prazo para o programa em foco responder (o mesmo do original).
const LIMIT: Duration = Duration::from_millis(1000);
/// Programas em que a resposta "não há campo de texto" é confiável.
/// Os navegadores ficam de fora: sem o endereço da página não dá para ter certeza.
const SURE: &[&str] = &["slack", "githubdesktop", "discord", "spotify", "notepad", "cursor", "windsurf", "devin"];
const READ_ONLY: u32 = 0x40;

#[derive(Clone, Copy, PartialEq, Debug, Default)]
pub enum Status {
    Inside,
    Outside,
    #[default]
    Unknown,
}

#[derive(Clone, Default, Debug)]
pub struct Field {
    pub status: Status,
    /// O cursor voltou para o campo onde o ditado começou.
    pub refocused: bool,
    pub before: String,
    pub after: String,
    pub selected: String,
}

enum Ask {
    Save(String),
    Look(String, Sender<Field>),
}

fn desk() -> &'static Sender<Ask> {
    static TX: OnceLock<Sender<Ask>> = OnceLock::new();
    TX.get_or_init(|| {
        let (tx, rx) = channel::<Ask>();
        let _ = std::thread::Builder::new().name("campo".into()).spawn(move || {
            // SAFETY: COM iniciado nesta thread, a única que usa estes objetos.
            unsafe {
                let _ = CoInitializeEx(None, COINIT_MULTITHREADED);
                let ui: Option<IUIAutomation> = CoCreateInstance(&CUIAutomation8, None, CLSCTX_ALL).ok();
                if let Some(u) = ui.as_ref().and_then(|u| u.cast::<IUIAutomation2>().ok()) {
                    let _ = u.SetTransactionTimeout(LIMIT.as_millis() as u32);
                }
                let mut saved: Option<IUIAutomationElement> = None;
                while let Ok(a) = rx.recv() {
                    let mut el = ui.as_ref().and_then(|u| u.GetFocusedElement().ok());
                    match a {
                        Ask::Save(exe) => saved = el.filter(|e| status(Some(e), &exe) == Status::Inside),
                        Ask::Look(exe, back) => {
                            let mut f = Field { status: status(el.as_ref(), &exe), ..Default::default() };
                            let start = saved.take();
                            if f.status == Status::Outside {
                                if let Some(s) = start.filter(|s| s.SetFocus().is_ok()) {
                                    f.refocused = true;
                                    f.status = Status::Inside;
                                    el = Some(s);
                                }
                            }
                            if let Some(e) = &el {
                                let _ = around(e, &mut f);
                            }
                            let _ = back.send(f);
                        }
                    }
                }
            }
        });
        tx
    })
}

/// No começo do ditado: lembra em que campo a pessoa estava.
pub fn save(exe: &str) {
    let _ = desk().send(Ask::Save(exe.into()));
}

/// Na hora de colar: volta ao campo do começo se a pessoa saiu dele e lê o que há em volta do cursor.
pub fn look(exe: &str) -> Field {
    let (tx, rx) = channel();
    let _ = desk().send(Ask::Look(exe.into(), tx));
    rx.recv_timeout(LIMIT).unwrap_or_default()
}

unsafe fn status(el: Option<&IUIAutomationElement>, exe: &str) -> Status {
    let Some(e) = el else { return Status::Outside };
    let kind = e.CurrentControlType().unwrap_or_default();
    let edit = kind == UIA_EditControlTypeId || kind == UIA_HyperlinkControlTypeId;
    let value: Option<IUIAutomationValuePattern> = e.GetCurrentPatternAs(UIA_ValuePatternId).ok();
    let locked = value.as_ref().is_none_or(|v| v.CurrentIsReadOnly().map_or(true, |b| b.as_bool()));
    let text = e.GetCurrentPatternAs::<IUIAutomationTextPattern>(UIA_TextPatternId).is_ok();
    let legacy: Option<IUIAutomationLegacyIAccessiblePattern> = e.GetCurrentPatternAs(UIA_LegacyIAccessiblePatternId).ok();
    let old_locked = legacy.is_some_and(|l| l.CurrentState().is_ok_and(|s| s & READ_ONLY != 0));
    let yes = |r: windows::core::Result<windows::core::BOOL>| r.is_ok_and(|b| b.as_bool());
    if (value.is_some() || text || edit)
        && !locked
        && !old_locked
        && yes(e.CurrentIsEnabled())
        && !yes(e.CurrentIsOffscreen())
        && yes(e.CurrentIsKeyboardFocusable())
    {
        return Status::Inside;
    }
    if SURE.contains(&exe.trim_end_matches(".exe")) {
        Status::Outside
    } else {
        Status::Unknown
    }
}

unsafe fn around(e: &IUIAutomationElement, f: &mut Field) -> windows::core::Result<()> {
    if e.CurrentIsPassword()?.as_bool() || !e.CurrentIsEnabled()?.as_bool() {
        return Ok(());
    }
    let t: IUIAutomationTextPattern = e.GetCurrentPatternAs(UIA_TextPatternId)?;
    let sel = t.GetSelection()?.GetElement(0)?;
    let before = sel.Clone()?;
    before.MoveEndpointByRange(TextPatternRangeEndpoint_End, &sel, TextPatternRangeEndpoint_Start)?;
    before.MoveEndpointByUnit(TextPatternRangeEndpoint_Start, TextUnit_Character, -300)?;
    let after = sel.Clone()?;
    after.MoveEndpointByRange(TextPatternRangeEndpoint_Start, &sel, TextPatternRangeEndpoint_End)?;
    after.MoveEndpointByUnit(TextPatternRangeEndpoint_End, TextUnit_Character, 100)?;
    let (before, after) = (before.GetText(-1)?.to_string(), after.GetText(-1)?.to_string());
    // alguns campos vazios devolvem o próprio rótulo ("Escreva uma mensagem") como se fosse conteúdo
    let name = e.CurrentName().map(|n| n.to_string()).unwrap_or_default();
    if !name.trim().is_empty() && format!("{before}{after}").trim() == name.trim() {
        return Ok(());
    }
    f.selected = sel.GetText(2000)?.to_string();
    f.before = before;
    f.after = after;
    Ok(())
}
