//! KeyValues parsing and PICS app-info rendering.
//!
//! PICS app buffers are text KeyValues rooted at `"appinfo"`; package buffers
//! are binary KeyValues behind a 4-byte format prefix. Both are parsed here
//! into the same tree shape: numbers are kept as decimal strings, as
//! `vdf.loads`/`vdf.loads_binary` do. A binary app buffer is accepted too, in
//! case a CM hands one out.

use crate::PicsError;
use std::collections::BTreeMap;

/// One KeyValues value: a block of ordered entries or a scalar.
#[derive(Debug, Clone, PartialEq)]
pub enum VdfValue {
    Map(Vec<(String, VdfValue)>),
    Str(String),
    Bool(bool),
    Int(i64),
    Float(f64),
}

impl VdfValue {
    pub fn map() -> Self {
        VdfValue::Map(Vec::new())
    }

    pub fn as_map(&self) -> Option<&[(String, VdfValue)]> {
        match self {
            VdfValue::Map(entries) => Some(entries),
            _ => None,
        }
    }

    pub fn get(&self, key: &str) -> Option<&VdfValue> {
        self.as_map()?
            .iter()
            .find(|(name, _)| name == key)
            .map(|(_, value)| value)
    }

    pub fn as_str(&self) -> Option<&str> {
        match self {
            VdfValue::Str(text) => Some(text),
            _ => None,
        }
    }

    /// Insert or replace, keeping the first position of an existing key.
    pub fn insert(&mut self, key: impl Into<String>, value: VdfValue) {
        if let VdfValue::Map(entries) = self {
            let key = key.into();
            if let Some(slot) = entries.iter_mut().find(|(name, _)| *name == key) {
                slot.1 = value;
            } else {
                entries.push((key, value));
            }
        }
    }

    /// Python truthiness for the values PICS uses in `_missing_token`.
    pub fn is_truthy(&self) -> bool {
        match self {
            VdfValue::Map(entries) => !entries.is_empty(),
            VdfValue::Str(text) => !text.is_empty(),
            VdfValue::Bool(flag) => *flag,
            VdfValue::Int(number) => *number != 0,
            VdfValue::Float(number) => *number != 0.0,
        }
    }
}

// ---------------------------------------------------------------------------
// Text KeyValues
// ---------------------------------------------------------------------------

struct TextParser<'a> {
    text: &'a str,
    at: usize,
}

impl<'a> TextParser<'a> {
    fn skip(&mut self) {
        while self.at < self.text.len() {
            let rest = &self.text[self.at..];
            let ch = rest.chars().next().unwrap();
            if matches!(ch, ' ' | '\t' | '\r' | '\n') {
                self.at += ch.len_utf8();
                continue;
            }
            if rest.starts_with("//") {
                match rest.find('\n') {
                    Some(index) => self.at += index + 1,
                    None => self.at = self.text.len(),
                }
                continue;
            }
            break;
        }
    }

    fn peek(&mut self) -> Option<char> {
        self.skip();
        self.text[self.at..].chars().next()
    }

    fn token(&mut self) -> Result<String, String> {
        self.skip();
        if self.at >= self.text.len() {
            return Err("unexpected end of text".into());
        }
        let ch = self.text[self.at..].chars().next().unwrap();
        if ch == '"' {
            self.at += 1;
            let mut out = String::new();
            loop {
                if self.at >= self.text.len() {
                    return Err("a quoted key or value never closed".into());
                }
                let rest = &self.text[self.at..];
                let here = rest.chars().next().unwrap();
                if here == '\\' {
                    let after = &rest[1..];
                    if let Some(next) = after.chars().next() {
                        match next {
                            'n' => out.push('\n'),
                            't' => out.push('\t'),
                            '"' => out.push('"'),
                            '\\' => out.push('\\'),
                            other => out.push(other),
                        }
                        self.at += 1 + next.len_utf8();
                        continue;
                    }
                    out.push('\\');
                    self.at += 1;
                    continue;
                }
                if here == '"' {
                    self.at += 1;
                    return Ok(out);
                }
                out.push(here);
                self.at += here.len_utf8();
            }
        }
        let start = self.at;
        while self.at < self.text.len() {
            let here = self.text[self.at..].chars().next().unwrap();
            if here.is_whitespace() || here == '{' || here == '}' {
                break;
            }
            self.at += here.len_utf8();
        }
        if self.at == start {
            return Err(format!("unexpected {ch:?} at offset {}", self.at));
        }
        Ok(self.text[start..self.at].to_string())
    }

    fn at_brace(&mut self) -> bool {
        self.peek() == Some('{')
    }

    fn body(&mut self, top: bool) -> Result<VdfValue, String> {
        let mut out = VdfValue::map();
        loop {
            self.skip();
            if self.at >= self.text.len() {
                if top {
                    return Ok(out);
                }
                return Err("a block opened with { never closed".into());
            }
            if self.peek() == Some('}') {
                self.at += 1;
                return Ok(out);
            }
            let key = self.token()?;
            if self.at_brace() {
                self.at += 1;
                let child = self.body(false)?;
                out.insert(key, child);
            } else {
                let value = self.token()?;
                out.insert(key, VdfValue::Str(value));
            }
        }
    }
}

/// Parse text KeyValues into nested maps of strings.
pub fn loads_text(text: &str) -> Result<VdfValue, String> {
    let text = text.strip_prefix('\u{feff}').unwrap_or(text);
    let mut parser = TextParser { text, at: 0 };
    parser.body(true)
}

// ---------------------------------------------------------------------------
// Binary KeyValues
// ---------------------------------------------------------------------------

const BIN_NONE: u8 = 0;
const BIN_STRING: u8 = 1;
const BIN_INT32: u8 = 2;
const BIN_FLOAT32: u8 = 3;
const BIN_POINTER: u8 = 4;
const BIN_WIDESTRING: u8 = 5;
const BIN_COLOR: u8 = 6;
const BIN_UINT64: u8 = 7;
const BIN_END: u8 = 8;
const BIN_INT64: u8 = 10;
const BIN_ALTERNATE_END: u8 = 11;

fn bin_string(data: &[u8], at: &mut usize) -> Result<String, String> {
    let start = *at;
    let end = data[start..]
        .iter()
        .position(|byte| *byte == 0)
        .map(|offset| start + offset)
        .ok_or_else(|| "a binary KeyValues string never closed".to_string())?;
    let text = String::from_utf8_lossy(&data[start..end]).into_owned();
    *at = end + 1;
    Ok(text)
}

fn parse_binary_block(data: &[u8], mut at: usize, top: bool) -> Result<(VdfValue, usize), String> {
    let mut out = VdfValue::map();
    loop {
        if at >= data.len() {
            if top {
                return Ok((out, at));
            }
            return Err("a binary KeyValues block opened with 0x00 never closed".into());
        }
        let kind = data[at];
        at += 1;
        if kind == BIN_END || kind == BIN_ALTERNATE_END {
            return Ok((out, at));
        }
        let name = bin_string(data, &mut at)?;
        match kind {
            BIN_NONE => {
                let (child, next) = parse_binary_block(data, at, false)?;
                out.insert(name, child);
                at = next;
            }
            BIN_STRING => {
                let value = bin_string(data, &mut at)?;
                out.insert(name, VdfValue::Str(value));
            }
            BIN_WIDESTRING => {
                return Err(
                    "binary KeyValues type 5 (WideString) is not supported; nothing in Steam's own files uses it"
                        .into(),
                );
            }
            BIN_INT32 | BIN_FLOAT32 | BIN_POINTER | BIN_COLOR => {
                if at + 4 > data.len() {
                    return Err("a binary KeyValues number ran off the end of the file".into());
                }
                let chunk = [data[at], data[at + 1], data[at + 2], data[at + 3]];
                at += 4;
                let value = if kind == BIN_FLOAT32 {
                    let float = f32::from_le_bytes(chunk) as f64;
                    format!("{float:?}")
                } else {
                    i32::from_le_bytes(chunk).to_string()
                };
                out.insert(name, VdfValue::Str(value));
            }
            BIN_UINT64 | BIN_INT64 => {
                if at + 8 > data.len() {
                    return Err("a binary KeyValues number ran off the end of the file".into());
                }
                let mut chunk = [0u8; 8];
                chunk.copy_from_slice(&data[at..at + 8]);
                at += 8;
                let value = if kind == BIN_UINT64 {
                    u64::from_le_bytes(chunk).to_string()
                } else {
                    i64::from_le_bytes(chunk).to_string()
                };
                out.insert(name, VdfValue::Str(value));
            }
            other => {
                return Err(format!(
                    "binary KeyValues type {other} is not one this parser knows, and its length cannot be known, so the file cannot be walked past it; refusing rather than returning half a tree"
                ));
            }
        }
    }
}

/// Parse the binary KeyValues dialect into nested maps of strings.
pub fn loads_binary(data: &[u8]) -> Result<VdfValue, String> {
    if data.is_empty() {
        return Err("no binary KeyValues data".into());
    }
    if !data[..data.len().min(4096)].contains(&0) {
        return Err(
            "this has no null bytes in it, so it is the text KeyValues dialect rather than the binary one; use loads() for it"
                .into(),
        );
    }
    let (tree, _at) = parse_binary_block(data, 0, true)?;
    Ok(tree)
}

/// Parse a PICS app buffer (text KeyValues, or binary with/without the 4-byte
/// format prefix) and return the app's own block.
pub fn parse_app_buffer(data: &[u8], appid: u32) -> Result<VdfValue, String> {
    let looks_binary = data.iter().take(8).any(|byte| *byte == 0);
    let tree = if looks_binary {
        let mut slice = data;
        if slice.len() >= 4 && slice[..4] == [1, 0, 0, 0] {
            slice = &slice[4..];
        }
        match loads_binary(slice) {
            Ok(tree) => tree,
            Err(first) => {
                if slice.last() == Some(&0) {
                    loads_binary(&slice[..slice.len() - 1]).map_err(|_| first)?
                } else {
                    return Err(first);
                }
            }
        }
    } else {
        let mut text_bytes = data;
        while text_bytes.last() == Some(&0) {
            text_bytes = &text_bytes[..text_bytes.len() - 1];
        }
        let text = std::str::from_utf8(text_bytes)
            .map_err(|error| format!("app info buffer is not UTF-8: {error}"))?;
        loads_text(text)?
    };

    let root = tree.get("appinfo").cloned().unwrap_or(tree);
    if root.get("common").is_none() {
        let key = appid.to_string();
        if let Some(inner) = root.get(&key) {
            if inner.as_map().is_some() {
                return Ok(inner.clone());
            }
        }
        if let Some(entries) = root.as_map() {
            if entries.len() == 1 {
                let (only_key, value) = &entries[0];
                if only_key.chars().all(|ch| ch.is_ascii_digit()) && value.as_map().is_some() {
                    return Ok(value.clone());
                }
            }
        }
    }
    Ok(root)
}

/// Parse a PICS package buffer: a 4-byte format prefix (must be 1) then
/// binary KeyValues; returns the block under `packageid` or an empty map.
pub fn parse_package_buffer(data: &[u8], packageid: u32) -> Result<VdfValue, String> {
    if data.len() < 4 {
        return Err("package buffer is shorter than its 4-byte format prefix".into());
    }
    let format = u32::from_le_bytes([data[0], data[1], data[2], data[3]]);
    if format != 1 {
        return Err(format!("unknown package info format {format}"));
    }
    let tree = loads_binary(&data[4..])?;
    let key = packageid.to_string();
    Ok(tree.get(&key).cloned().unwrap_or_else(VdfValue::map))
}

// ---------------------------------------------------------------------------
// Rendering and the public-body refusal
// ---------------------------------------------------------------------------

fn escape(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    for ch in text.chars() {
        match ch {
            '\\' => out.push_str("\\\\"),
            '"' => out.push_str("\\\""),
            '\n' => out.push_str("\\n"),
            '\t' => out.push_str("\\t"),
            other => out.push(other),
        }
    }
    out
}

fn scalar(value: &VdfValue) -> String {
    match value {
        VdfValue::Bool(flag) => {
            if *flag {
                "1".to_string()
            } else {
                "0".to_string()
            }
        }
        VdfValue::Float(number) => format!("{}", *number as i64),
        VdfValue::Int(number) => number.to_string(),
        VdfValue::Str(text) => text.clone(),
        VdfValue::Map(_) => String::new(),
    }
}

fn render_entries(lines: &mut Vec<String>, entries: &[(String, VdfValue)], depth: usize) {
    let pad = "\t".repeat(depth);
    for (key, value) in entries {
        if let Some(inner) = value.as_map() {
            lines.push(format!("{pad}\"{}\"", escape(key)));
            lines.push(format!("{pad}{{"));
            render_entries(lines, inner, depth + 1);
            lines.push(format!("{pad}}}"));
        } else {
            lines.push(format!(
                "{pad}\"{}\"\t\t\"{}\"",
                escape(key),
                escape(&scalar(value))
            ));
        }
    }
}

fn render_body(lines: &mut Vec<String>, body: &VdfValue, depth: usize) {
    if let Some(entries) = body.as_map() {
        render_entries(lines, entries, depth);
    }
}

/// Render a PICS app-info body as the VDF text `parse_app_info_print` expects.
///
/// The header carries the app id and the common name (`AppID 480 "Spacewar"`)
/// so `loads_blocks`/`parse_app_info_print` can pick this app out of a dump.
pub fn render(body: &VdfValue, appid: i64) -> String {
    let name = body
        .get("common")
        .and_then(|common| common.get("name"))
        .map(|value| {
            if value.is_truthy() {
                scalar(value)
            } else {
                String::new()
            }
        })
        .unwrap_or_default();
    let header = if appid != 0 {
        format!("AppID {appid}")
    } else {
        "AppID".to_string()
    };
    let mut lines = vec![format!("{header} \"{}\"", escape(&name)), "{".to_string()];
    render_body(&mut lines, body, 1);
    lines.push("}".to_string());
    lines.join("\n") + "\n"
}

/// The answer `get_product_info` hands back: each app's body with its private
/// `_missing_token`, `_change_number`, `_sha`, `_size` keys.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct PicsAnswer {
    pub apps: BTreeMap<u32, VdfValue>,
}

fn no_app_info(appid: u32) -> PicsError {
    PicsError::Refused(format!(
        "PICS returned no app info for {appid}. If the app id is right, this is usually a title whose metadata is not public."
    ))
}

/// The app's own keys, or the refusal that says which refusal it is.
///
/// Mirrors `steamcmd_pics._public_body`: absent/empty info is one refusal, a
/// body with `_missing_token` is another (anonymous never gets a token), and
/// keys starting with `_` never reach the renderer.
pub fn public_body(answer: &PicsAnswer, appid: u32) -> Result<VdfValue, PicsError> {
    let Some(body) = answer.apps.get(&appid) else {
        return Err(no_app_info(appid));
    };
    let Some(entries) = body.as_map() else {
        return Err(no_app_info(appid));
    };
    if entries.is_empty() {
        return Err(no_app_info(appid));
    }
    if body
        .get("_missing_token")
        .map(VdfValue::is_truthy)
        .unwrap_or(false)
    {
        return Err(PicsError::Refused(format!(
            "PICS has app info for {appid} but it needs an access token, and an anonymous session never gets one. SteamCMD with a real account (ZC_STEAM_USER/ZC_STEAM_PASS) is the route for that app."
        )));
    }
    let mut public = VdfValue::map();
    for (key, value) in entries {
        if !key.starts_with('_') {
            public.insert(key.clone(), value.clone());
        }
    }
    Ok(public)
}
