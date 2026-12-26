//! Nomes das teclas e textos dos atalhos.
pub mod vk {
    pub const CTRL: u16 = 0x11;
    pub const SHIFT: u16 = 0x10;
    pub const ALT: u16 = 0x12;
    pub const WIN: u16 = 0x5B;
    pub const SPACE: u16 = 0x20;
    pub const ESC: u16 = 0x1B;
    pub const MIDDLE: u16 = 0x04;
    pub const X1: u16 = 0x05;
    pub const X2: u16 = 0x06;
}

/// Junta as versões esquerda/direita dos modificadores.
pub fn normalize(k: u16) -> u16 {
    match k {
        0xA0 | 0xA1 => vk::SHIFT,
        0xA2 | 0xA3 => vk::CTRL,
        0xA4 | 0xA5 => vk::ALT,
        0x5C => vk::WIN,
        k => k,
    }
}

pub fn is_modifier(k: u16) -> bool {
    matches!(k, vk::CTRL | vk::SHIFT | vk::ALT | vk::WIN)
}

pub fn is_mouse(k: u16) -> bool {
    matches!(k, vk::MIDDLE | vk::X1 | vk::X2)
}

pub fn name(k: u16) -> String {
    match k {
        vk::CTRL => "Ctrl".into(),
        vk::SHIFT => "Shift".into(),
        vk::ALT => "Alt".into(),
        vk::WIN => "Win".into(),
        vk::SPACE => "Espaço".into(),
        vk::ESC => "Esc".into(),
        vk::MIDDLE => "Botão do meio".into(),
        vk::X1 => "Mouse 4".into(),
        vk::X2 => "Mouse 5".into(),
        0x08 => "Backspace".into(),
        0x09 => "Tab".into(),
        0x0D => "Enter".into(),
        0x14 => "Caps Lock".into(),
        0x13 => "Pause".into(),
        0x21 => "Page Up".into(),
        0x22 => "Page Down".into(),
        0x23 => "End".into(),
        0x24 => "Home".into(),
        0x25 => "Esquerda".into(),
        0x26 => "Cima".into(),
        0x27 => "Direita".into(),
        0x28 => "Baixo".into(),
        0x2D => "Insert".into(),
        0x2E => "Delete".into(),
        0x30..=0x39 | 0x41..=0x5A => (k as u8 as char).to_string(),
        0x60..=0x69 => format!("Num {}", k - 0x60),
        0x70..=0x87 => format!("F{}", k - 0x6F),
        _ => format!("Tecla {k}"),
    }
}

fn order(k: &u16) -> u8 {
    match *k {
        vk::CTRL => 0,
        vk::WIN => 1,
        vk::SHIFT => 2,
        vk::ALT => 3,
        _ => 4,
    }
}

pub fn sorted(keys: &[u16]) -> Vec<u16> {
    let mut k = keys.to_vec();
    k.sort_by_key(|x| (order(x), *x));
    k.dedup();
    k
}

pub fn combo_text(keys: &[u16]) -> String {
    sorted(keys).iter().map(|k| name(*k)).collect::<Vec<_>>().join(" + ")
}

/// As mesmas regras do original: até 3 teclas, com modificador ou botão do mouse.
pub fn check(keys: &[u16], cancel: bool) -> Result<(), &'static str> {
    let k = sorted(keys);
    if k.is_empty() {
        return Err("Aperte alguma tecla");
    }
    if k.len() > 3 {
        return Err("O atalho pode ter no máximo 3 teclas");
    }
    let f_key = |k: &u16| (0x70..=0x87).contains(k);
    if !cancel && !k.iter().any(|x| is_modifier(*x) || is_mouse(*x) || f_key(x) || *x == 0x14) {
        return Err("O atalho precisa ter Ctrl, Shift, Alt, Win ou um botão do mouse");
    }
    if k.len() == 1 && is_modifier(k[0]) {
        return Err("Uma tecla dessas sozinha atrapalharia o resto do computador");
    }
    if k.len() == 2 && k[0] == vk::CTRL && k[1] < 0x80 && b"ACVXZSYFP".contains(&(k[1] as u8)) {
        return Err("Esse atalho já é usado por quase todos os programas");
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn names_and_rules() {
        assert_eq!(combo_text(&[vk::SPACE, vk::WIN, vk::CTRL]), "Ctrl + Win + Espaço");
        assert!(check(&[vk::CTRL, b'C' as u16], false).is_err());
        assert!(check(&[b'K' as u16], false).is_err());
        assert!(check(&[vk::X1], false).is_ok());
        assert!(check(&[vk::CTRL, vk::WIN], false).is_ok());
    }
}
