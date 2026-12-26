//! Desenho da barra flutuante e do símbolo do app, sem depender da janela principal.
use fontdue::{Font, FontSettings};
use std::sync::OnceLock;
use tiny_skia::{Color, FillRule, Paint, Path, PathBuilder, Pixmap, PremultipliedColorU8, Rect, Stroke, Transform};

pub type Rgba = [u8; 4];
pub const INK: Rgba = [0x1a, 0x1a, 0x1a, 255];
pub const WHITE: Rgba = [255, 255, 255, 255];

fn font(i: usize) -> &'static Font {
    static F: OnceLock<[Font; 3]> = OnceLock::new();
    &F.get_or_init(|| {
        let f = |b: &[u8]| Font::from_bytes(b, FontSettings { scale: 32.0, ..Default::default() }).expect("fonte embutida");
        [
            f(include_bytes!("../assets/figtree-400.ttf")),
            f(include_bytes!("../assets/figtree-600.ttf")),
            f(include_bytes!("../assets/icons.ttf")),
        ]
    })[i]
}
pub const REGULAR: usize = 0;
pub const BOLD: usize = 1;
pub const ICON: usize = 2;

/// Uma tela em que todas as medidas são em pontos lógicos.
pub struct Canvas {
    pub map: Pixmap,
    pub k: f32,
}

fn round_path(x: f32, y: f32, w: f32, h: f32, r: f32) -> Option<Path> {
    let r = r.min(w / 2.0).min(h / 2.0).max(0.0);
    if r < 0.01 {
        return Some(PathBuilder::from_rect(Rect::from_xywh(x, y, w, h)?));
    }
    let c = r * 0.552_284_8;
    let mut p = PathBuilder::new();
    p.move_to(x + r, y);
    p.line_to(x + w - r, y);
    p.cubic_to(x + w - r + c, y, x + w, y + r - c, x + w, y + r);
    p.line_to(x + w, y + h - r);
    p.cubic_to(x + w, y + h - r + c, x + w - r + c, y + h, x + w - r, y + h);
    p.line_to(x + r, y + h);
    p.cubic_to(x + r - c, y + h, x, y + h - r + c, x, y + h - r);
    p.line_to(x, y + r);
    p.cubic_to(x, y + r - c, x + r - c, y, x + r, y);
    p.close();
    p.finish()
}

impl Canvas {
    pub fn new(w: f32, h: f32, k: f32) -> Canvas {
        Canvas { map: Pixmap::new((w * k).ceil().max(1.0) as u32, (h * k).ceil().max(1.0) as u32).expect("tela"), k }
    }
    pub fn clear(&mut self) {
        self.map.fill(Color::TRANSPARENT);
    }
    pub fn fill(&mut self, x: f32, y: f32, w: f32, h: f32, r: f32, c: Rgba) {
        let mut p = Paint { anti_alias: true, ..Default::default() };
        p.set_color_rgba8(c[0], c[1], c[2], c[3]);
        if let Some(path) = round_path(x, y, w, h, r) {
            self.map.fill_path(&path, &p, FillRule::Winding, Transform::from_scale(self.k, self.k), None);
        }
    }
    pub fn stroke(&mut self, x: f32, y: f32, w: f32, h: f32, r: f32, t: f32, c: Rgba) {
        let mut p = Paint { anti_alias: true, ..Default::default() };
        p.set_color_rgba8(c[0], c[1], c[2], c[3]);
        let i = t / 2.0;
        if let Some(path) = round_path(x + i, y + i, w - t, h - t, r - i) {
            let s = Stroke { width: t, ..Default::default() };
            self.map.stroke_path(&path, &p, &s, Transform::from_scale(self.k, self.k), None);
        }
    }

    pub fn measure(&self, f: usize, px: f32, s: &str) -> f32 {
        s.chars().map(|c| font(f).metrics(c, px * self.k).advance_width).sum::<f32>() / self.k
    }

    /// `y` é a linha de base.
    pub fn text(&mut self, f: usize, px: f32, x: f32, y: f32, s: &str, c: Rgba) {
        let (mut pen, base) = (x * self.k, (y * self.k).round());
        for ch in s.chars() {
            let (m, cov) = font(f).rasterize(ch, px * self.k);
            let (gx, gy) = ((pen + m.xmin as f32).round() as i32, base as i32 - m.ymin - m.height as i32);
            self.blit(gx, gy, m.width, &cov, c);
            pen += m.advance_width;
        }
    }

    pub fn icon(&mut self, px: f32, cx: f32, cy: f32, s: &str, c: Rgba) {
        let Some(ch) = s.chars().next() else { return };
        let (m, cov) = font(ICON).rasterize(ch, px * self.k);
        let (gx, gy) = (cx * self.k - m.width as f32 / 2.0, cy * self.k - m.height as f32 / 2.0);
        self.blit(gx.round() as i32, gy.round() as i32, m.width, &cov, c);
    }

    fn blit(&mut self, gx: i32, gy: i32, w: usize, cov: &[u8], c: Rgba) {
        let (mw, mh) = (self.map.width() as i32, self.map.height() as i32);
        let px = self.map.pixels_mut();
        for (i, a) in cov.iter().enumerate() {
            let (x, y) = (gx + (i % w.max(1)) as i32, gy + (i / w.max(1)) as i32);
            if *a == 0 || x < 0 || y < 0 || x >= mw || y >= mh {
                continue;
            }
            let a = *a as u32 * c[3] as u32 / 255;
            let d = &mut px[(y * mw + x) as usize];
            let mix = |s: u8, d: u8| ((s as u32 * a + d as u32 * (255 - a) + 127) / 255) as u8;
            let na = (a + d.alpha() as u32 * (255 - a) / 255).min(255) as u8;
            let (r, g, b) = (mix(c[0], d.red()).min(na), mix(c[1], d.green()).min(na), mix(c[2], d.blue()).min(na));
            if let Some(p) = PremultipliedColorU8::from_rgba(r, g, b, na) {
                *d = p;
            }
        }
    }

    pub fn wrap(&self, f: usize, px: f32, s: &str, max: f32) -> Vec<String> {
        let mut out: Vec<String> = vec![];
        let mut line = String::new();
        for w in s.split_whitespace() {
            let t = if line.is_empty() { w.to_string() } else { format!("{line} {w}") };
            if self.measure(f, px, &t) > max && !line.is_empty() {
                out.push(std::mem::replace(&mut line, w.to_string()));
            } else {
                line = t;
            }
        }
        if !line.is_empty() {
            out.push(line);
        }
        out
    }
}

/// Símbolo próprio do Ditado: um cursor de texto entre ondas de voz.
pub fn logo(size: u32) -> Pixmap {
    let mut c = Canvas::new(1.0, 1.0, size as f32);
    c.fill(0.03, 0.03, 0.94, 0.94, 0.25, [0x03, 0x4f, 0x46, 255]);
    let cream = [0xff, 0xff, 0xeb, 255];
    for (x, h) in [(0.22, 0.16), (0.345, 0.34), (0.655, 0.34), (0.78, 0.16)] {
        c.fill(x - 0.035, 0.5 - h / 2.0, 0.07, h, 0.035, cream);
    }
    let o = [0xff, 0xa9, 0x46, 255];
    c.fill(0.465, 0.22, 0.07, 0.56, 0.02, o);
    c.fill(0.41, 0.20, 0.18, 0.055, 0.02, o);
    c.fill(0.41, 0.745, 0.18, 0.055, 0.02, o);
    c.map
}

/// Cores não multiplicadas, como bandeja e ícones esperam.
pub fn straight(m: &Pixmap) -> Vec<u8> {
    m.pixels()
        .iter()
        .flat_map(|p| {
            let c = p.demultiply();
            [c.red(), c.green(), c.blue(), c.alpha()]
        })
        .collect()
}

/// Arquivo .ico com o símbolo em vários tamanhos.
pub fn ico() -> Vec<u8> {
    let sizes = [16u32, 24, 32, 48, 64, 128, 256];
    let imgs: Vec<Vec<u8>> = sizes.iter().map(|s| logo(*s).encode_png().expect("png")).collect();
    let mut out = vec![0, 0, 1, 0, sizes.len() as u8, 0];
    let mut off = 6 + 16 * sizes.len() as u32;
    for (s, i) in sizes.iter().zip(&imgs) {
        let b = if *s == 256 { 0 } else { *s as u8 };
        out.extend_from_slice(&[b, b, 0, 0, 1, 0, 32, 0]);
        out.extend_from_slice(&(i.len() as u32).to_le_bytes());
        out.extend_from_slice(&off.to_le_bytes());
        off += i.len() as u32;
    }
    for i in imgs {
        out.extend(i);
    }
    out
}
