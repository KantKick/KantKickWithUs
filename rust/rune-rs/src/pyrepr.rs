use serde_json::Value;

pub(crate) fn display_value(value: &Value) -> String {
    match value {
        Value::String(text) => text.clone(),
        Value::Null => "None".to_string(),
        Value::Bool(flag) => if *flag { "True" } else { "False" }.to_string(),
        Value::Number(number) => number.to_string(),
        other => other.to_string(),
    }
}

#[rustfmt::skip]
pub(crate) fn comma(value: u64) -> String {
    let text = value.to_string();
    let mut out = String::new();
    for (index, ch) in text.chars().enumerate() {
        if index > 0 && (text.len() - index).is_multiple_of(3) {
            out.push(',');
        }
        out.push(ch);
    }
    out
}

#[rustfmt::skip]
pub(crate) fn py_repr_str(text: &str) -> String {
    let quote = if text.contains('\'') && !text.contains('"') { '"' } else { '\'' };
    let mut out = String::with_capacity(text.len() + 2);
    out.push(quote);
    for ch in text.chars() {
        match ch {
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            ch if ch == quote => { out.push('\\'); out.push(ch); }
            ch if py_printable(ch) => out.push(ch),
            ch => {
                let code = ch as u32;
                let escape = if code <= 0xff { format!("\\x{code:02x}") } else if code <= 0xffff { format!("\\u{code:04x}") } else { format!("\\U{code:08x}") };
                out.push_str(&escape);
            }
        }
    }
    out.push(quote);
    out
}

#[rustfmt::skip]
fn py_printable(ch: char) -> bool {
    let code = ch as u32;
    if (0x20..=0x7e).contains(&code) { return true; }
    if code < 0x20 || (0x7f..=0x9f).contains(&code) { return false; }
    !matches!(code,
        0x00a0 | 0x00ad | 0x0600..=0x0605 | 0x061c | 0x06dd | 0x070f | 0x0890..=0x0891
        | 0x08e2 | 0x1680 | 0x180e | 0x2000..=0x200f | 0x202a..=0x202f | 0x205f
        | 0x2060..=0x2064 | 0x2066..=0x206f | 0x3000 | 0xfeff | 0xfff9..=0xfffb
        | 0xe000..=0xf8ff | 0xf0000..=0xffffd | 0x100000..=0x10fffd)
}
