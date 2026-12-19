//! The Rust port of `probe_flag0.py`.
#![forbid(unsafe_code)]
use serde_json::json;
use std::sync::OnceLock;
fn is_py_space(c: char) -> bool {
    matches!(c, '\t' | '\n' | '\u{0b}' | '\u{0c}' | '\r' | ' ' | '\u{1c}'..='\u{1f}'
        | '\u{85}' | '\u{a0}' | '\u{1680}' | '\u{2000}'..='\u{200a}'
        | '\u{2028}' | '\u{2029}' | '\u{202f}' | '\u{205f}' | '\u{3000}')
}
fn key_from_hex(value: &str) -> Option<Vec<u8>> {
    let text = value.trim_matches(is_py_space);
    if text.chars().count() != 64 {
        return None;
    }
    let mut digits = String::with_capacity(64);
    for ch in text.chars() {
        if matches!(ch, ' ' | '\t' | '\n' | '\r' | '\u{0b}' | '\u{0c}') {
            continue;
        }
        if !ch.is_ascii_hexdigit() {
            return None;
        }
        digits.push(ch);
    }
    if !digits.len().is_multiple_of(2) || digits.len() != 64 {
        return None;
    }
    digits
        .as_bytes()
        .chunks(2)
        .map(|pair| {
            let hi = (pair[0] as char).to_digit(16)?;
            let lo = (pair[1] as char).to_digit(16)?;
            Some(((hi << 4) | lo) as u8)
        })
        .collect()
}
struct Tables {
    sbox: [u8; 256],
    inv_sbox: [u8; 256],
}
fn xtime(v: u8) -> u8 {
    if v & 0x80 != 0 {
        (v << 1) ^ 0x1b
    } else {
        v << 1
    }
}
fn gmul(mut a: u8, mut b: u8) -> u8 {
    let mut r = 0u8;
    while b != 0 {
        if b & 1 != 0 {
            r ^= a;
        }
        b >>= 1;
        a = xtime(a);
    }
    r
}
fn tables() -> &'static Tables {
    static TABLES: OnceLock<Tables> = OnceLock::new();
    TABLES.get_or_init(|| {
        let mut sbox = [0u8; 256];
        sbox[0] = 0x63;
        for i in 1..256u32 {
            for cand in 1..256u32 {
                if gmul(i as u8, cand as u8) == 1 {
                    let q = cand as u8;
                    let r = |n: u32| q.rotate_left(n);
                    sbox[i as usize] = q ^ r(1) ^ r(2) ^ r(3) ^ r(4) ^ 0x63;
                    break;
                }
            }
        }
        let mut inv_sbox = [0u8; 256];
        for (i, &v) in sbox.iter().enumerate() {
            inv_sbox[v as usize] = i as u8;
        }
        Tables { sbox, inv_sbox }
    })
}
fn expand_key(key: &[u8]) -> Vec<[u8; 16]> {
    const RCON: [u8; 14] = [
        0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1b, 0x36, 0x6c, 0xd8, 0xab, 0x4d,
    ];
    let sbox = &tables().sbox;
    let mut words: Vec<[u8; 4]> = key.as_chunks::<4>().0.to_vec();
    let sub = |x: [u8; 4]| {
        [
            sbox[x[0] as usize],
            sbox[x[1] as usize],
            sbox[x[2] as usize],
            sbox[x[3] as usize],
        ]
    };
    for i in 8..60 {
        let t = words[i - 1];
        let temp = if i % 8 == 0 {
            let s = sub([t[1], t[2], t[3], t[0]]);
            [s[0] ^ RCON[i / 8 - 1], s[1], s[2], s[3]]
        } else if i % 8 == 4 {
            sub(t)
        } else {
            t
        };
        let p = words[i - 8];
        words.push([
            p[0] ^ temp[0],
            p[1] ^ temp[1],
            p[2] ^ temp[2],
            p[3] ^ temp[3],
        ]);
    }
    (0..15)
        .map(|r| {
            let mut rk = [0u8; 16];
            for c in 0..4 {
                rk[c * 4..c * 4 + 4].copy_from_slice(&words[r * 4 + c]);
            }
            rk
        })
        .collect()
}
fn inv_mix_columns(s: &mut [u8; 16]) {
    for col in 0..4 {
        let a = [s[col * 4], s[col * 4 + 1], s[col * 4 + 2], s[col * 4 + 3]];
        s[col * 4] = gmul(a[0], 14) ^ gmul(a[1], 11) ^ gmul(a[2], 13) ^ gmul(a[3], 9);
        s[col * 4 + 1] = gmul(a[0], 9) ^ gmul(a[1], 14) ^ gmul(a[2], 11) ^ gmul(a[3], 13);
        s[col * 4 + 2] = gmul(a[0], 13) ^ gmul(a[1], 9) ^ gmul(a[2], 14) ^ gmul(a[3], 11);
        s[col * 4 + 3] = gmul(a[0], 11) ^ gmul(a[1], 13) ^ gmul(a[2], 9) ^ gmul(a[3], 14);
    }
}
fn aes256_decrypt(data: &[u8], key: &[u8], iv: &[u8]) -> Option<Vec<u8>> {
    if key.len() != 32 || (!iv.is_empty() && iv.len() != 16) || !data.len().is_multiple_of(16) {
        return None;
    }
    let keys = expand_key(key);
    let inv_sbox = &tables().inv_sbox;
    let mut out = Vec::with_capacity(data.len());
    let mut previous: Option<&[u8]> = if iv.is_empty() { None } else { Some(iv) };
    for block in data.as_chunks::<16>().0 {
        let mut state = [0u8; 16];
        for i in 0..16 {
            state[i] = block[i] ^ keys[14][i];
        }
        for rnd in (0..14).rev() {
            let mut s = [0u8; 16];
            for i in 0..16 {
                let src = 4 * ((i / 4 + 4 - i % 4) % 4) + i % 4;
                s[i] = inv_sbox[state[src] as usize] ^ keys[rnd][i];
            }
            if rnd != 0 {
                inv_mix_columns(&mut s);
            }
            state = s;
        }
        match previous {
            Some(prev) => {
                for i in 0..16 {
                    out.push(state[i] ^ prev[i]);
                }
                previous = Some(block);
            }
            None => out.extend_from_slice(&state),
        }
    }
    Some(out)
}
fn unpad(data: &[u8]) -> Option<&[u8]> {
    let pad = *data.last()? as usize;
    if !(1..=16).contains(&pad)
        || pad > data.len()
        || !data[data.len() - pad..].iter().all(|&b| b as usize == pad)
    {
        return None;
    }
    Some(&data[..data.len() - pad])
}
fn base64_decode(text: &str) -> Option<Vec<u8>> {
    const ALPHABET: &[u8] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut map = [255u8; 256];
    for (i, &ch) in ALPHABET.iter().enumerate() {
        map[ch as usize] = i as u8;
    }
    let mut digits: Vec<u8> = Vec::new();
    for &b in text.as_bytes() {
        if b == b'=' {
            break;
        }
        let v = map[b as usize];
        if v != 255 {
            digits.push(v);
        }
    }
    if digits.len() % 4 == 1 {
        return None;
    }
    let mut out = Vec::new();
    for c in digits.chunks(4) {
        if c.len() >= 2 {
            out.push((c[0] << 2) | (c[1] >> 4));
        }
        if c.len() >= 3 {
            out.push((c[1] << 4) | (c[2] >> 2));
        }
        if c.len() == 4 {
            out.push((c[2] << 6) | c[3]);
        }
    }
    Some(out)
}
fn decrypt_filename(blob: &[u8], key: &[u8]) -> Option<String> {
    if key.len() != 32 {
        return None;
    }
    let text: String = blob
        .iter()
        .filter(|&&b| b < 128)
        .map(|&b| b as char)
        .filter(|c| !is_py_space(*c))
        .collect();
    let raw = base64_decode(&text)?;
    if raw.len() < 32 {
        return None;
    }
    let iv = aes256_decrypt(&raw[..16], key, &[])?;
    let plain = aes256_decrypt(&raw[16..], key, &iv)?;
    let unpadded = unpad(&plain)?;
    let end = unpadded
        .iter()
        .position(|&b| b == 0)
        .unwrap_or(unpadded.len());
    std::str::from_utf8(&unpadded[..end])
        .ok()
        .map(str::to_string)
}
fn varint(data: &[u8], mut at: usize) -> (i128, usize) {
    let (mut result, mut shift) = (0i128, 0u32);
    while at < data.len() && shift < 70 {
        let byte = data[at];
        at += 1;
        result |= ((byte & 0x7f) as i128) << shift;
        if byte & 0x80 == 0 {
            return (result, at);
        }
        shift += 7;
    }
    (-1, at)
}
fn protobuf_fields(data: &[u8]) -> Vec<(u64, u8, Vec<u8>)> {
    let mut out = Vec::new();
    let total = data.len();
    let mut at = 0usize;
    while at < total {
        let (key, next) = varint(data, at);
        at = next;
        if key < 0 {
            break;
        }
        let (number, wire) = ((key as u128 >> 3) as u64, (key & 7) as u8);
        if number == 0 {
            break;
        }
        match wire {
            0 => {
                let (value, next) = varint(data, at);
                at = next;
                if value < 0 {
                    break;
                }
                out.push((number, wire, value.to_string().into_bytes()));
            }
            1 => {
                out.push((number, wire, data[at..(at + 8).min(total)].to_vec()));
                at += 8;
            }
            2 => {
                let (length, next) = varint(data, at);
                at = next;
                if length < 0
                    || length > i128::from(u32::MAX)
                    || at.saturating_add(length as usize) > total
                {
                    break;
                }
                let end = at + length as usize;
                out.push((number, wire, data[at..end].to_vec()));
                at = end;
            }
            5 => {
                out.push((number, wire, data[at..(at + 4).min(total)].to_vec()));
                at += 4;
            }
            _ => break,
        }
    }
    out
}
fn varint_value(bytes: &[u8]) -> u128 {
    std::str::from_utf8(bytes)
        .ok()
        .and_then(|s| s.parse().ok())
        .unwrap_or(0)
}
fn read_payload(payload: &[u8], key: Option<&[u8]>, encrypted: bool) -> Vec<String> {
    let mut entries: Vec<String> = Vec::new();
    for (number, wire, value) in protobuf_fields(payload) {
        if number != 1 || wire != 2 {
            continue;
        }
        let (mut name, mut flags, mut unreadable) = (String::new(), 0u128, false);
        for (num, w, val) in protobuf_fields(&value) {
            match (num, w) {
                (1, 2) if encrypted => match decrypt_filename(&val, key.unwrap_or(&[])) {
                    Some(plain) => name = plain,
                    None => {
                        unreadable = true;
                        break;
                    }
                },
                (1, 2) => name = String::from_utf8_lossy(&val).into_owned(),
                (3, 0) => flags = varint_value(&val),
                _ => {}
            }
        }
        let name = name.replace('\\', "/");
        let name = name.trim_start_matches('/');
        if unreadable || name.is_empty() || name.ends_with('/') || flags & 0x800 != 0 {
            continue;
        }
        if !entries.iter().any(|e| e == name) {
            entries.push(name.to_string());
        }
    }
    entries
}
fn is_printable(c: char) -> bool {
    c == ' '
        || (c.is_ascii() && (0x20..0x7f).contains(&(c as u32)))
        || (!c.is_ascii() && !c.is_control() && !is_py_space(c))
}
fn py_repr(text: &str) -> String {
    let quote = if text.contains('\'') && !text.contains('"') {
        '"'
    } else {
        '\''
    };
    let mut out = String::new();
    out.push(quote);
    for ch in text.chars() {
        match ch {
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if c == quote => {
                out.push('\\');
                out.push(c);
            }
            c if is_printable(c) => out.push(c),
            c if (c as u32) <= 0xff => out.push_str(&format!("\\x{:02x}", c as u32)),
            c if (c as u32) <= 0xffff => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => out.push_str(&format!("\\U{:08x}", c as u32)),
        }
    }
    out.push(quote);
    out
}
/// Port of `try_key` (`probe_flag0.py:36`).
pub fn try_key(
    payload: Vec<u8>,
    candidate: String,
    label: String,
    encrypted: bool,
) -> Result<serde_json::Value, String> {
    let Some(key) = key_from_hex(&candidate) else {
        return Ok(json!({"$tuple": [0, format!("{label}: not 64 hex characters")]}));
    };
    let mut entries = read_payload(&payload, Some(&key), encrypted);
    entries.sort();
    let first = entries.first().cloned().unwrap_or_default();
    let mut note = format!("{label}: {} path(s)", entries.len());
    if !first.is_empty() {
        note.push_str(&format!(", first {}", py_repr(&first)));
    }
    Ok(json!({"$tuple": [entries.len(), note]}))
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn checks() {
        assert!(key_from_hex("").is_none());
        assert!(key_from_hex(&"00".repeat(32)).is_some());
        assert!(key_from_hex(&"zz".repeat(32)).is_none());
        let key: Vec<u8> = (0u8..32).collect();
        let ct: Vec<u8> = vec![
            0x8e, 0xa2, 0xb7, 0xca, 0x51, 0x67, 0x45, 0xbf, 0xea, 0xfc, 0x49, 0x90, 0x4b, 0x49,
            0x60, 0x89,
        ];
        let pt: Vec<u8> = vec![
            0x00, 0x11, 0x22, 0x33, 0x44, 0x55, 0x66, 0x77, 0x88, 0x99, 0xaa, 0xbb, 0xcc, 0xdd,
            0xee, 0xff,
        ];
        assert_eq!(aes256_decrypt(&ct, &key, &[]).unwrap(), pt);
        let v = try_key(vec![], "00".repeat(32), "k".into(), false).unwrap();
        assert_eq!(v["$tuple"][0], 0);
        assert_eq!(v["$tuple"][1], "k: 0 path(s)");
    }
}
