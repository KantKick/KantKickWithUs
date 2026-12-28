#![allow(clippy::too_many_arguments)]
pub mod port;

pub mod support {
    use std::collections::BTreeMap;
    use std::io::Read;
    use std::path::{Path, PathBuf};
    use std::sync::OnceLock;

    #[cfg(feature = "python-module")]
    pub fn py_expanduser(spec: &str) -> Result<String, String> {
        use pyo3::prelude::*;
        Python::attach(|py| {
            let run = || -> PyResult<String> {
                let path = py
                    .import("pathlib")?
                    .getattr("Path")?
                    .call1((spec,))?
                    .call_method0("expanduser")?;
                path.str()?.extract::<String>()
            };
            run().map_err(|e| crate::pyerr_text(py, e))
        })
    }

    #[cfg(not(feature = "python-module"))]
    pub fn py_expanduser(spec: &str) -> Result<String, String> {
        let expanded = if let Some(rest) = spec.strip_prefix('~') {
            if rest.is_empty() || rest.starts_with('/') || rest.starts_with('\\') {
                let home = std::env::var("USERPROFILE")
                    .or_else(|_| std::env::var("HOME"))
                    .or_else(|_| {
                        let drive = std::env::var("HOMEDRIVE").unwrap_or_default();
                        let path = std::env::var("HOMEPATH").unwrap_or_default();
                        Ok(format!("{drive}{path}"))
                    })
                    .map_err(|e: std::env::VarError| e.to_string())?;
                if rest.is_empty() {
                    home
                } else {
                    let rest = rest.trim_start_matches(['/', '\\']);
                    format!("{}/{}", home.trim_end_matches(['/', '\\']), rest)
                }
            } else {
                spec.to_string()
            }
        } else {
            spec.to_string()
        };
        Ok(expanded)
    }

    #[cfg(feature = "python-module")]
    fn py_sha1_file(path: &Path) -> Option<Vec<u8>> {
        use pyo3::prelude::*;
        Python::attach(|py| -> PyResult<Vec<u8>> {
            let kwargs = pyo3::types::PyDict::new(py);
            kwargs.set_item("mode", "rb")?;
            let handle = py
                .import("builtins")?
                .getattr("open")?
                .call((path.to_string_lossy().to_string(),), Some(&kwargs))?;
            let digest = py.import("hashlib")?.getattr("sha1")?.call0()?;
            loop {
                let chunk = handle.call_method1("read", (1usize << 20,))?;
                let bytes = chunk.cast::<pyo3::types::PyBytes>()?;
                if bytes.as_bytes().is_empty() {
                    break;
                }
                digest.call_method1("update", (chunk,))?;
            }
            let _ = handle.call_method0("close");
            let raw = digest.call_method0("digest")?;
            Ok(raw.cast::<pyo3::types::PyBytes>()?.as_bytes().to_vec())
        })
        .ok()
    }

    #[cfg(not(feature = "python-module"))]
    #[allow(clippy::chunks_exact_to_as_chunks)]
    fn py_sha1_file(path: &Path) -> Option<Vec<u8>> {
        let data = std::fs::read(path).ok()?;
        let mut h: [u32; 5] = [0x67452301, 0xEFCDAB89, 0x98BADCFE, 0x10325476, 0xC3D2E1F0];
        let mut msg = data;
        let bits = (msg.len() as u64) * 8;
        msg.push(0x80);
        while msg.len() % 64 != 56 {
            msg.push(0);
        }
        msg.extend_from_slice(&bits.to_be_bytes());
        for block in msg.chunks_exact(64) {
            let mut w = [0u32; 80];
            for (i, chunk) in block.chunks_exact(4).enumerate() {
                w[i] = u32::from_be_bytes([chunk[0], chunk[1], chunk[2], chunk[3]]);
            }
            for i in 16..80 {
                w[i] = (w[i - 3] ^ w[i - 8] ^ w[i - 14] ^ w[i - 16]).rotate_left(1);
            }
            let (mut a, mut b, mut c, mut d, mut e) = (h[0], h[1], h[2], h[3], h[4]);
            for (i, wi) in w.iter().enumerate() {
                let (f, k) = match i {
                    0..=19 => ((b & c) | ((!b) & d), 0x5A827999),
                    20..=39 => (b ^ c ^ d, 0x6ED9EBA1),
                    40..=59 => ((b & c) | (b & d) | (c & d), 0x8F1BBCDC),
                    _ => (b ^ c ^ d, 0xCA62C1D6),
                };
                let temp = a
                    .rotate_left(5)
                    .wrapping_add(f)
                    .wrapping_add(e)
                    .wrapping_add(k)
                    .wrapping_add(*wi);
                e = d;
                d = c;
                c = b.rotate_left(30);
                b = a;
                a = temp;
            }
            h[0] = h[0].wrapping_add(a);
            h[1] = h[1].wrapping_add(b);
            h[2] = h[2].wrapping_add(c);
            h[3] = h[3].wrapping_add(d);
            h[4] = h[4].wrapping_add(e);
        }
        Some(h.iter().flat_map(|x| x.to_be_bytes()).collect())
    }

    #[cfg(feature = "python-module")]
    fn py_fixture_bytes() -> Result<Vec<u8>, String> {
        use pyo3::prelude::*;
        Python::attach(|py| {
            let run = || -> PyResult<Vec<u8>> {
                let module = py.import("verify_depot")?;
                let fixture = module.getattr("FIXTURE")?;
                let raw = fixture.call_method0("read_bytes")?;
                Ok(raw.cast::<pyo3::types::PyBytes>()?.as_bytes().to_vec())
            };
            run().map_err(|e| e.value(py).to_string())
        })
    }

    #[cfg(not(feature = "python-module"))]
    fn py_fixture_bytes() -> Result<Vec<u8>, String> {
        std::fs::read("real_658621.manifest").map_err(|e| {
            format!("[Errno 2] No such file or directory: 'real_658621.manifest': {e}")
        })
    }

    const PAYLOAD_MAGIC: u32 = 0x71F6_17D0;
    const METADATA_MAGIC: u32 = 0x1F48_12BE;
    const SIGNATURE_MAGIC: u32 = 0x1B81_B817;
    const END_MAGIC: u32 = 0x32C4_15AB;
    const MAX_BYTES: u64 = 64 << 20;
    pub fn is_py_space(c: char) -> bool {
        matches!(c, '\t' | '\n' | '\u{0b}' | '\u{0c}' | '\r' | ' ' | '\u{1c}'..='\u{1f}'
        | '\u{85}' | '\u{a0}' | '\u{1680}' | '\u{2000}'..='\u{200a}'
        | '\u{2028}' | '\u{2029}' | '\u{202f}' | '\u{205f}' | '\u{3000}')
    }
    pub fn key_from_hex(value: &str) -> Option<Vec<u8>> {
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
        if digits.len() != 64 || !digits.len().is_multiple_of(2) {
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
    pub fn decrypt_filename(blob: &[u8], key: &[u8]) -> Option<String> {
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
    enum FVal {
        Var(u128),
        Bytes(Vec<u8>),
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
    fn pb_fields(data: &[u8]) -> Vec<(u64, u8, FVal)> {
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
                    out.push((number, wire, FVal::Var(value as u128)));
                }
                1 => {
                    out.push((
                        number,
                        wire,
                        FVal::Bytes(data[at..(at + 8).min(total)].to_vec()),
                    ));
                    at += 8;
                }
                2 => {
                    let (length, next) = varint(data, at);
                    at = next;
                    if length < 0 || length as u128 > (total - at) as u128 {
                        break;
                    }
                    let end = at + length as usize;
                    out.push((number, wire, FVal::Bytes(data[at..end].to_vec())));
                    at = end;
                }
                5 => {
                    out.push((
                        number,
                        wire,
                        FVal::Bytes(data[at..(at + 4).min(total)].to_vec()),
                    ));
                    at += 4;
                }
                _ => break,
            }
        }
        out
    }
    fn sections(data: &[u8]) -> Vec<(u32, Vec<u8>)> {
        let mut out = Vec::new();
        let mut at = 0usize;
        let total = data.len();
        while at + 8 <= total {
            let magic = u32::from_le_bytes([data[at], data[at + 1], data[at + 2], data[at + 3]]);
            let length =
                u32::from_le_bytes([data[at + 4], data[at + 5], data[at + 6], data[at + 7]])
                    as usize;
            at += 8;
            if magic == END_MAGIC {
                break;
            }
            if length > total - at {
                break;
            }
            if matches!(magic, PAYLOAD_MAGIC | METADATA_MAGIC | SIGNATURE_MAGIC) {
                out.push((magic, data[at..at + length].to_vec()));
            }
            at += length;
        }
        out
    }
    fn unwrap_zip(raw: &[u8]) -> Option<Vec<u8>> {
        let mut archive = zip::ZipArchive::new(std::io::Cursor::new(raw)).ok()?;
        let mut names: Vec<String> = Vec::new();
        for name in archive.file_names() {
            let name = name.ok()?.into_owned();
            if !name.ends_with('/') {
                names.push(name);
            }
        }
        names.sort_by(|a, b| {
            let am = a.to_lowercase().ends_with(".manifest");
            let bm = b.to_lowercase().ends_with(".manifest");
            (!am).cmp(&!bm).then_with(|| a.cmp(b))
        });
        let mut file = archive.by_name(names.first()?).ok()?;
        let mut out = Vec::new();
        file.read_to_end(&mut out).ok()?;
        Some(out)
    }
    #[derive(Clone)]
    pub struct Info {
        pub depot_id: u128,
        pub manifest_id: u128,
        pub files_encrypted: bool,
    }
    fn read_varint10(data: &[u8], mut at: usize) -> (i128, usize) {
        let (mut value, mut shift) = (0i128, 0u32);
        for _ in 0..10 {
            if at >= data.len() {
                return (-1, at);
            }
            let byte = data[at];
            at += 1;
            value |= ((byte & 0x7f) as i128) << shift;
            if byte & 0x80 == 0 {
                return (value, at);
            }
            shift += 7;
        }
        (-1, at)
    }
    fn parse_metadata(meta: &[u8]) -> Option<Info> {
        let mut info = Info {
            depot_id: 0,
            manifest_id: 0,
            files_encrypted: false,
        };
        let mut at = 0usize;
        while at < meta.len() {
            let (tag, next) = read_varint10(meta, at);
            at = next;
            if tag < 0 {
                return None;
            }
            let (field, wire) = (tag >> 3, tag & 7);
            if wire == 0 {
                let (value, next) = read_varint10(meta, at);
                at = next;
                if value < 0 {
                    return None;
                }
                match field {
                    1 => info.depot_id = value as u128,
                    2 => info.manifest_id = value as u128,
                    4 => info.files_encrypted = value != 0,
                    _ => {}
                }
            } else {
                let skipped: i128 = match wire {
                    1 => at as i128 + 8,
                    5 => at as i128 + 4,
                    2 => {
                        let (length, next) = read_varint10(meta, at);
                        if length < 0 {
                            -1
                        } else {
                            next as i128 + length
                        }
                    }
                    _ => -1,
                };
                if skipped < 0 {
                    return None;
                }
                at = skipped as usize;
            }
        }
        Some(info)
    }
    fn metadata_of(data: &[u8]) -> Option<Info> {
        for (magic, payload) in sections(data) {
            if magic != METADATA_MAGIC {
                continue;
            }
            return parse_metadata(&payload);
        }
        None
    }
    fn read_from_bytes(raw: &[u8]) -> Option<Info> {
        if raw.len() < 8 {
            return None;
        }
        let owned;
        let data: &[u8] = if raw.starts_with(b"PK") {
            owned = unwrap_zip(raw)?;
            &owned
        } else {
            raw
        };
        metadata_of(data)
    }
    pub fn read_manifest_file(path: &Path) -> Option<Info> {
        let meta = std::fs::metadata(path).ok()?;
        if !meta.is_file() {
            return None;
        }
        let mut file = std::fs::File::open(path).ok()?;
        let mut raw = Vec::new();
        file.by_ref().take(MAX_BYTES).read_to_end(&mut raw).ok()?;
        if raw.len() < 8 {
            return None;
        }
        if raw.starts_with(b"PK") {
            raw = unwrap_zip(&raw)?;
            if raw.len() < 8 {
                return None;
            }
        }
        metadata_of(&raw)
    }
    #[derive(Clone)]
    pub struct Entry {
        pub size: u128,
        pub sha: Vec<u8>,
    }
    fn read_payload(
        payload: &[u8],
        key: Option<&[u8]>,
        encrypted: bool,
    ) -> Result<BTreeMap<String, Entry>, String> {
        let mut entries = BTreeMap::new();
        for (number, wire, value) in pb_fields(payload) {
            if number != 1 || wire != 2 {
                continue;
            }
            let FVal::Bytes(sub) = value else {
                continue;
            };
            let (mut name, mut size, mut flags, mut sha, mut link) =
                (String::new(), 0u128, 0u128, Vec::new(), String::new());
            let mut unreadable = false;
            for (num, w, val) in pb_fields(&sub) {
                match (num, w, val) {
                    (1, 2, FVal::Bytes(v)) if encrypted => {
                        match decrypt_filename(&v, key.unwrap_or(&[])) {
                            Some(plain) => name = plain,
                            None => {
                                unreadable = true;
                                break;
                            }
                        }
                    }
                    (1, 2, FVal::Bytes(v)) => name = String::from_utf8_lossy(&v).into_owned(),
                    (2, 0, FVal::Var(v)) => size = v,
                    (3, 0, FVal::Var(v)) => flags = v,
                    (5, 2, FVal::Bytes(v)) => sha = v,
                    (7, 2, FVal::Bytes(v)) => link = String::from_utf8_lossy(&v).into_owned(),
                    _ => {}
                }
            }
            if unreadable {
                continue;
            }
            let name = name.replace('\\', "/");
            let name = name.trim_start_matches('/');
            if name.is_empty() || name.ends_with('/') || flags & 0x800 != 0 {
                continue;
            }
            if !link.is_empty() {
                return Err("AttributeError: module 'log' has no attribute 'debug'".to_string());
            }
            entries.insert(name.to_string(), Entry { size, sha });
        }
        Ok(entries)
    }
    pub fn parse_manifest(
        raw: &[u8],
        key_hex: &str,
    ) -> Result<(BTreeMap<String, Entry>, String), String> {
        let key = key_from_hex(key_hex);
        if raw.is_empty() {
            return Ok((BTreeMap::new(), "no manifest bytes".into()));
        }
        let has = raw.starts_with(b"PK") || sections(raw).iter().any(|(m, _)| *m == PAYLOAD_MAGIC);
        if !has {
            return Ok((BTreeMap::new(), "these bytes are not a manifest".into()));
        }
        let owned;
        let data: &[u8] = if raw.starts_with(b"PK") {
            match unwrap_zip(raw) {
                Some(inner) if !inner.is_empty() => {
                    owned = inner;
                    &owned
                }
                _ => {
                    return Ok((
                        BTreeMap::new(),
                        "the zipped manifest could not be opened".into(),
                    ));
                }
            }
        } else {
            raw
        };
        let mut payload: Vec<u8> = Vec::new();
        for (magic, body) in sections(data) {
            if magic == PAYLOAD_MAGIC {
                payload = body;
                break;
            }
        }
        if payload.is_empty() {
            return Ok((BTreeMap::new(), "the manifest holds no file listing".into()));
        }
        if let Some(info) = read_from_bytes(data) {
            let entries = read_payload(&payload, key.as_deref(), info.files_encrypted)?;
            if !entries.is_empty() {
                return Ok((entries, "manifest".into()));
            }
            if info.files_encrypted {
                return Ok((BTreeMap::new(), "the manifest says filenames are encrypted and none of them decoded; the depot key may be wrong".into()));
            }
            return Ok((
                BTreeMap::new(),
                "no files listed; the manifest may be malformed".into(),
            ));
        }
        for encrypted in [false, true] {
            let entries = read_payload(&payload, key.as_deref(), encrypted)?;
            if !entries.is_empty() {
                return Ok((entries, "manifest".into()));
            }
        }
        Ok((
            BTreeMap::new(),
            "no files listed; the key may be wrong".into(),
        ))
    }
    fn sha_is_placeholder(sha: &[u8]) -> bool {
        sha.is_empty() || sha.iter().all(|&b| b == 0)
    }
    pub fn census_entry(target: &Path, entry: &Entry, verify: bool) -> &'static str {
        if entry.size == 0 {
            let placeholder = sha_is_placeholder(&entry.sha);
            if let Ok(meta) = std::fs::metadata(target) {
                if meta.is_dir() {
                    return "ok";
                }
                if meta.is_file() && meta.len() == 0 {
                    if !verify || placeholder {
                        return "ok";
                    }
                    return if verify_file(target, entry) {
                        "ok"
                    } else {
                        "wrong"
                    };
                }
                if placeholder && target.parent().is_some_and(|p| p.is_dir()) {
                    return "empty-absent";
                }
                return "missing";
            }
            if placeholder && target.parent().is_some_and(|p| p.is_dir()) {
                return "empty-absent";
            }
            return "missing";
        }
        match std::fs::metadata(target) {
            Ok(meta) => {
                if !meta.is_file() || meta.len() as u128 != entry.size {
                    return "missing";
                }
            }
            Err(_) => return "missing",
        }
        if !verify {
            return "ok";
        }
        if verify_file(target, entry) {
            "ok"
        } else {
            "wrong"
        }
    }
    fn verify_file(target: &Path, entry: &Entry) -> bool {
        match std::fs::metadata(target) {
            Ok(meta) if meta.is_file() && meta.len() as u128 == entry.size => {}
            _ => return false,
        }
        if entry.sha.is_empty() {
            return false;
        }
        match py_sha1_file(target) {
            Some(digest) => digest == entry.sha,
            None => false,
        }
    }
    pub fn from_manifest_name(name: &str) -> Option<(i64, i64)> {
        let base = name.replace('\\', "/");
        let base = base.rsplit('/').next().unwrap_or("");
        let trimmed = base.trim_end_matches(is_py_space);
        if trimmed.chars().count() < 9 {
            return None;
        }
        let suffix: String = trimmed
            .chars()
            .rev()
            .take(9)
            .collect::<Vec<_>>()
            .into_iter()
            .rev()
            .collect();
        if !suffix.eq_ignore_ascii_case(".manifest") {
            return None;
        }
        let stem: String = trimmed.chars().take(trimmed.chars().count() - 9).collect();
        let (prefix, manifest_s) = stem.rsplit_once('_')?;
        let digits = |s: &str| !s.is_empty() && s.chars().all(|c| c.is_ascii_digit());
        if !digits(manifest_s) {
            return None;
        }
        let depot_s: String = prefix
            .chars()
            .rev()
            .take_while(|c| c.is_ascii_digit())
            .collect::<Vec<_>>()
            .into_iter()
            .rev()
            .collect();
        if depot_s.is_empty() {
            return None;
        }
        Some((depot_s.parse().ok()?, manifest_s.parse().ok()?))
    }
    pub struct Package {
        pub lua: Option<PathBuf>,
        pub manifests: BTreeMap<i64, PathBuf>,
        pub notes: Vec<String>,
        pub workdir: Option<PathBuf>,
        pub appid: i64,
    }
    impl Package {
        fn new() -> Self {
            Package {
                lua: None,
                manifests: BTreeMap::new(),
                notes: Vec::new(),
                workdir: None,
                appid: 0,
            }
        }
        pub fn release(&mut self) {
            if let Some(dir) = self.workdir.take() {
                let _ = std::fs::remove_dir_all(&dir);
            }
        }
        pub fn depot_manifests(&mut self) -> BTreeMap<i64, u128> {
            let mut out = BTreeMap::new();
            for (&depot, path) in &self.manifests {
                let name = path
                    .file_name()
                    .map(|n| n.to_string_lossy().into_owned())
                    .unwrap_or_default();
                match read_manifest_file(path) {
                    None => self.notes.push(format!(
                        "{name} does not parse; it cannot be checked against its name"
                    )),
                    Some(info) => {
                        if info.depot_id != depot as i128 as u128 || info.manifest_id == 0 {
                            self.notes.push(format!(
                                "{name} claims depot {} manifest {}; not using it",
                                info.depot_id, info.manifest_id
                            ));
                        } else {
                            out.insert(depot, info.manifest_id);
                        }
                    }
                }
            }
            out
        }
    }
    pub fn path_name(path: &Path) -> String {
        path.file_name()
            .map(|n| n.to_string_lossy().into_owned())
            .unwrap_or_default()
    }
    fn glob_ext(root: &Path, ext: &str) -> Vec<PathBuf> {
        let mut out = Vec::new();
        if let Ok(entries) = std::fs::read_dir(root) {
            for entry in entries.flatten() {
                let name = entry.file_name().to_string_lossy().into_owned();
                if name.to_lowercase().ends_with(ext) {
                    out.push(entry.path());
                }
            }
        }
        out.sort_by_key(|p| p.to_string_lossy().to_lowercase());
        out
    }
    fn collect(root: &Path, prefer: Option<PathBuf>) -> Package {
        let mut package = Package::new();
        let found = glob_ext(root, ".lua");
        package.lua = prefer.or_else(|| found.first().cloned());
        for path in glob_ext(root, ".manifest") {
            let name = path_name(&path);
            let Some((depot, manifest_id)) = from_manifest_name(&name) else {
                package
                    .notes
                    .push(format!("{name} is not named <depot>_<manifest>.manifest"));
                continue;
            };
            package.manifests.insert(depot, path);
            package
                .notes
                .push(format!("sidecar {depot}_{manifest_id} ({manifest_id})"));
        }
        if let Some(lua) = &package.lua
            && let Some(stem) = lua.file_stem().and_then(|s| s.to_str())
            && !stem.is_empty()
            && stem.chars().all(|c| c.is_ascii_digit())
            && let Ok(v) = stem.parse::<i64>()
        {
            package.appid = v;
        }
        package
    }
    static TMP_COUNTER: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
    fn unpack_local_zip(source: &Path) -> Option<Package> {
        let mut archive = zip::ZipArchive::new(std::fs::File::open(source).ok()?).ok()?;
        let root = std::env::temp_dir().join(format!(
            "zaku-local-{}-{}",
            std::process::id(),
            TMP_COUNTER.fetch_add(1, std::sync::atomic::Ordering::Relaxed)
        ));
        let _ = std::fs::create_dir_all(&root);
        for i in 0..archive.len() {
            let mut member = match archive.by_index(i) {
                Ok(m) => m,
                Err(_) => {
                    let _ = std::fs::remove_dir_all(&root);
                    return None;
                }
            };
            let name = member.name().ok()?.into_owned().replace('\\', "/");
            if name.starts_with('/') || name.contains("/../") || name.split('/').any(|p| p == "..")
            {
                let _ = std::fs::remove_dir_all(&root);
                return None;
            }
            let target = root.join(&name);
            if name.ends_with('/') {
                let _ = std::fs::create_dir_all(&target);
                continue;
            }
            if let Some(parent) = target.parent() {
                let _ = std::fs::create_dir_all(parent);
            }
            let mut data = Vec::new();
            if member.read_to_end(&mut data).is_err() || std::fs::write(&target, &data).is_err() {
                let _ = std::fs::remove_dir_all(&root);
                return None;
            }
        }
        let mut package = collect(&root, None);
        package.workdir = Some(root);
        Some(package)
    }
    pub fn local_fetch(source_display: &str, appid: i64) -> Option<Package> {
        let display = py_expanduser(source_display).unwrap_or_else(|_| source_display.to_string());
        let source = PathBuf::from(&display);
        if !source.exists() {
            return None;
        }
        let is_zip =
            source.is_file() && zip::ZipArchive::new(std::fs::File::open(&source).ok()?).is_ok();
        let mut package = if is_zip {
            unpack_local_zip(&source)?
        } else if source.is_dir() {
            collect(&source, None)
        } else if source
            .extension()
            .and_then(|e| e.to_str())
            .is_some_and(|e| e.eq_ignore_ascii_case("lua"))
        {
            let parent = source
                .parent()
                .filter(|p| !p.as_os_str().is_empty())
                .unwrap_or(Path::new("."));
            collect(parent, Some(source.clone()))
        } else if from_manifest_name(&path_name(&source)).is_some() {
            let parent = source
                .parent()
                .filter(|p| !p.as_os_str().is_empty())
                .unwrap_or(Path::new("."));
            let mut pkg = collect(parent, None);
            let (depot, _) = from_manifest_name(&path_name(&source))?;
            pkg.manifests.insert(depot, source.clone());
            pkg
        } else {
            return None;
        };
        if package.appid == 0 {
            package.appid = appid;
        }
        Some(package)
    }
    fn strip_comments(text: &str) -> String {
        let mut out = String::new();
        let mut in_long = false;
        let mut quote = '\0';
        for line in text.split_inclusive('\n') {
            let mut current = line.to_string();
            if in_long {
                match current.find("]]") {
                    Some(end) => {
                        current = current[end + 2..].to_string();
                        in_long = false;
                    }
                    None => continue,
                }
            }
            let chars: Vec<char> = current.chars().collect();
            let mut at = 0usize;
            while at < chars.len() {
                let c = chars[at];
                if quote != '\0' {
                    out.push(c);
                    if c == '\\' && at + 1 < chars.len() {
                        out.push(chars[at + 1]);
                        at += 2;
                        continue;
                    }
                    if c == quote {
                        quote = '\0';
                    }
                    at += 1;
                    continue;
                }
                if c == '"' || c == '\'' {
                    quote = c;
                    out.push(c);
                    at += 1;
                    continue;
                }
                if c == '-' && at + 1 < chars.len() && chars[at + 1] == '-' {
                    if at + 3 < chars.len() && chars[at + 2] == '[' && chars[at + 3] == '[' {
                        in_long = true;
                        break;
                    }
                    break;
                }
                out.push(c);
                at += 1;
            }
        }
        out
    }
    enum Arg {
        S(String),
        I(i128),
        N,
    }
    fn split_args(raw: &str) -> Vec<Arg> {
        let mut out = Vec::new();
        let mut depth = 0i32;
        let mut current = String::new();
        let mut quote = '\0';
        for ch in raw.chars() {
            if quote != '\0' {
                current.push(ch);
                if ch == quote {
                    quote = '\0';
                }
                continue;
            }
            if ch == '"' || ch == '\'' {
                quote = ch;
                current.push(ch);
                continue;
            }
            if "([{".contains(ch) {
                depth += 1;
            } else if ")]}".contains(ch) {
                depth -= 1;
            }
            if ch == ',' && depth == 0 {
                out.push(arg_of(&current));
                current.clear();
                continue;
            }
            current.push(ch);
        }
        out.push(arg_of(&current));
        out
    }
    fn arg_of(token: &str) -> Arg {
        let text = token.trim_matches(is_py_space);
        if text.is_empty() || text == "nil" {
            return Arg::N;
        }
        let cs: Vec<char> = text.chars().collect();
        if cs.len() >= 2
            && (cs[0] == '"' || cs[0] == '\'')
            && cs[cs.len() - 1] == cs[0]
            && !cs[1..cs.len() - 1].contains(&cs[0])
        {
            return Arg::S(cs[1..cs.len() - 1].iter().collect());
        }
        let minus = text.chars().take_while(|&c| c == '-').count();
        let digits = &text[minus..];
        if minus <= 1
            && !digits.is_empty()
            && digits.chars().all(|c| c.is_ascii_digit())
            && let Ok(v) = text.parse::<i128>()
        {
            return Arg::I(v);
        }
        Arg::N
    }
    fn arg_is_number(arg: &Arg) -> bool {
        match arg {
            Arg::I(_) => true,
            Arg::S(s) => {
                let t = s.trim_matches(is_py_space);
                let t = t.strip_prefix('-').unwrap_or(t);
                !t.is_empty() && t.chars().all(|c| c.is_ascii_digit())
            }
            Arg::N => false,
        }
    }
    fn arg_as_int(arg: &Arg) -> i128 {
        match arg {
            Arg::I(i) => *i,
            Arg::S(s) => {
                let t = s.trim_matches(is_py_space);
                let stripped = t.strip_prefix('-').unwrap_or(t);
                if !stripped.is_empty() && stripped.chars().all(|c| c.is_ascii_digit()) {
                    t.parse().unwrap_or(0)
                } else {
                    0
                }
            }
            Arg::N => 0,
        }
    }
    pub fn lua_keys(text: &str, appid: i64) -> BTreeMap<i64, String> {
        let stripped = strip_comments(text);
        let chars: Vec<char> = stripped.chars().collect();
        let mut keys = BTreeMap::new();
        let mut plan_appid = appid as i128;
        let mut i = 0usize;
        while i < chars.len() {
            if chars[i].is_ascii_alphabetic() || chars[i] == '_' {
                let start = i;
                i += 1;
                while i < chars.len() && (chars[i].is_ascii_alphanumeric() || chars[i] == '_') {
                    i += 1;
                }
                let name: String = chars[start..i].iter().collect();
                let mut j = i;
                while j < chars.len() && chars[j].is_whitespace() {
                    j += 1;
                }
                if j < chars.len() && chars[j] == '(' {
                    j += 1;
                    let arg_start = j;
                    while j < chars.len() && chars[j] != '(' && chars[j] != ')' {
                        j += 1;
                    }
                    if j < chars.len() && chars[j] == ')' && name == "addappid" {
                        let args_raw: String = chars[arg_start..j].iter().collect();
                        let args = split_args(&args_raw);
                        let numbers: Vec<i128> = args
                            .iter()
                            .filter(|a| arg_is_number(a))
                            .map(arg_as_int)
                            .collect();
                        if numbers.is_empty() {
                            i = j + 1;
                            continue;
                        }
                        let depot = numbers[0];
                        if plan_appid == 0 {
                            plan_appid = depot;
                        }
                        if depot != plan_appid {
                            let hexarg = args.iter().find_map(|a| match a {
                                Arg::S(s) if s.chars().count() == 64 => Some(s.clone()),
                                _ => None,
                            });
                            if let (Some(hex), Ok(depot64)) = (hexarg, i64::try_from(depot)) {
                                keys.insert(depot64, hex);
                            }
                        }
                        i = j + 1;
                        continue;
                    }
                    if j < chars.len() && chars[j] == ')' {
                        i = j + 1;
                        continue;
                    }
                }
                continue;
            }
            i += 1;
        }
        keys
    }
    pub fn lua_text_of(lua: &Option<PathBuf>) -> String {
        let Some(path) = lua else {
            return String::new();
        };
        match std::fs::read(path) {
            Ok(bytes) => String::from_utf8_lossy(&bytes).into_owned(),
            Err(_) => String::new(),
        }
    }

    pub fn fixture_bytes() -> Result<Vec<u8>, String> {
        py_fixture_bytes()
    }
}
