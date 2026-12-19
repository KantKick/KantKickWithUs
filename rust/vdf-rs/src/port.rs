//! The Rust port of `vdf.py`.
//!
//! Replace each `unimplemented!` with the port of the source function. Return `Err` where
//! the source throws or raises: the caller gets an error there too. After changing a
//! signature, run `rust-anything refresh` to regenerate the bindings. `rust-anything diff` checks
//! behavior against what the source recorded.

#![forbid(unsafe_code)]

use serde_json::{Map, Value};

fn vdf_error(message: impl Into<String>) -> String {
    format!("vdf.VdfError: {}", message.into())
}

fn value_error(message: impl Into<String>) -> String {
    format!("ValueError: {}", message.into())
}

fn overflow_error(message: impl Into<String>) -> String {
    format!("OverflowError: {}", message.into())
}

/// Python's `str.isdigit()`: decimal digits plus the characters that carry Unicode's
/// `digit` property without being decimal (superscripts, circled digits, ...).
fn is_digit(c: char) -> bool {
    decimal_value(c).is_some() || in_ranges(c, DIGIT_EXTRA_RANGES)
}

/// The value Python's `int()` gives a character, for the decimal (`Nd`) blocks only.
/// Every block is ten digits in order, and some blocks repeat the ten for a second
/// style, so the value is the offset within the block modulo ten.
fn decimal_value(c: char) -> Option<u32> {
    let point = c as u32;
    let (lo, _) = ND_RANGES
        .iter()
        .copied()
        .find(|&(lo, hi)| point >= lo && point <= hi)?;
    Some((point - lo) % 10)
}

fn in_ranges(c: char, ranges: &[(u32, u32)]) -> bool {
    let point = c as u32;
    ranges.iter().any(|&(lo, hi)| point >= lo && point <= hi)
}

/// Python's `str.strip()`: whitespace, which is not the same set as Rust's.
fn py_strip(text: &str) -> &str {
    text.trim_matches(|c: char| in_ranges(c, SPACE_RANGES))
}

/// Python's `repr()` of a string, for the messages that quote one.
fn py_repr_str(text: &str) -> String {
    let quote = if text.contains('\'') && !text.contains('"') {
        '"'
    } else {
        '\''
    };
    let mut out = String::with_capacity(text.len() + 2);
    out.push(quote);
    for c in text.chars() {
        match c {
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if c == quote => {
                out.push('\\');
                out.push(c);
            }
            c if (c as u32) < 0x20 || c as u32 == 0x7f => {
                out.push_str(&format!("\\x{:02x}", c as u32));
            }
            c => out.push(c),
        }
    }
    out.push(quote);
    out
}

/// Python's `repr()` of a float, which is the shortest text that reads back as the same
/// double, laid out the way `float_repr` does: fixed for exponents -4..=15, scientific
/// outside it, with a signed, at least two-digit exponent.
fn py_repr_f64(x: f64) -> String {
    if x.is_nan() {
        return "nan".to_string();
    }
    if x.is_infinite() {
        return if x > 0.0 { "inf" } else { "-inf" }.to_string();
    }
    if x == 0.0 {
        return if x.is_sign_negative() { "-0.0" } else { "0.0" }.to_string();
    }
    let text = format!("{:?}", x);
    let (sign, text) = match text.strip_prefix('-') {
        Some(rest) => ("-", rest),
        None => ("", text.as_str()),
    };
    let (mantissa, power) = match text.split_once(['e', 'E']) {
        Some((mantissa, power)) => (mantissa, power.parse::<i32>().unwrap_or(0)),
        None => (text, 0),
    };
    let (before, after) = match mantissa.split_once('.') {
        Some((before, after)) => (before, after),
        None => (mantissa, ""),
    };
    let mut digits: String = format!("{before}{after}");
    let mut point = before.len() as i32;
    while digits.starts_with('0') {
        digits.remove(0);
        point -= 1;
    }
    while digits.ends_with('0') {
        digits.pop();
    }
    if digits.is_empty() {
        return format!("{sign}0.0");
    }
    let exponent = point - 1 + power;
    let mut out = String::new();
    out.push_str(sign);
    if (-4..16).contains(&exponent) {
        if exponent >= 0 {
            let whole = exponent as usize + 1;
            if digits.len() <= whole {
                out.push_str(&digits);
                out.push_str(&"0".repeat(whole - digits.len()));
            } else {
                out.push_str(&digits[..whole]);
                out.push('.');
                out.push_str(&digits[whole..]);
            }
            if !out.contains('.') {
                out.push_str(".0");
            }
        } else {
            out.push_str("0.");
            out.push_str(&"0".repeat((-exponent - 1) as usize));
            out.push_str(&digits);
        }
    } else {
        out.push(digits.as_bytes()[0] as char);
        if digits.len() > 1 {
            out.push('.');
            out.push_str(&digits[1..]);
        }
        out.push('e');
        out.push(if exponent < 0 { '-' } else { '+' });
        out.push_str(&format!("{:02}", exponent.abs()));
    }
    out
}

struct Reader {
    text: Vec<char>,
    at: usize,
}

impl Reader {
    fn new(text: &str) -> Self {
        let text = text.trim_start_matches('\u{feff}');
        Self {
            text: text.chars().collect(),
            at: 0,
        }
    }

    fn eof(&self) -> bool {
        self.at >= self.text.len()
    }

    fn skip(&mut self) {
        while self.at < self.text.len() {
            let c = self.text[self.at];
            if matches!(c, ' ' | '\t' | '\r' | '\n') {
                self.at += 1;
                continue;
            }
            if c == '/' && self.text.get(self.at + 1) == Some(&'/') {
                match self.text[self.at..].iter().position(|&c| c == '\n') {
                    Some(offset) => self.at += offset + 1,
                    None => self.at = self.text.len(),
                }
                continue;
            }
            break;
        }
    }

    fn peek(&mut self) -> char {
        self.skip();
        if self.eof() { '\0' } else { self.text[self.at] }
    }

    fn at_brace(&mut self) -> bool {
        self.peek() == '{'
    }

    fn token(&mut self) -> Result<String, String> {
        self.skip();
        if self.eof() {
            return Err(vdf_error("unexpected end of text"));
        }
        let c = self.text[self.at];
        if c == '"' {
            self.at += 1;
            let mut out = String::new();
            loop {
                if self.eof() {
                    return Err(vdf_error("a quoted key or value never closed"));
                }
                let here = self.text[self.at];
                if here == '\\' && self.at + 1 < self.text.len() {
                    let next = self.text[self.at + 1];
                    out.push(match next {
                        'n' => '\n',
                        't' => '\t',
                        '"' => '"',
                        '\\' => '\\',
                        other => other,
                    });
                    self.at += 2;
                    continue;
                }
                if here == '"' {
                    self.at += 1;
                    return Ok(out);
                }
                out.push(here);
                self.at += 1;
            }
        }
        let start = self.at;
        while self.at < self.text.len()
            && !matches!(self.text[self.at], ' ' | '\t' | '\r' | '\n' | '{' | '}')
        {
            self.at += 1;
        }
        if self.at == start {
            return Err(vdf_error(format!(
                "unexpected {} at offset {}",
                py_repr_char(c),
                start
            )));
        }
        Ok(self.text[start..self.at].iter().collect())
    }
}

fn py_repr_char(c: char) -> String {
    let mut out = String::new();
    out.push('\'');
    match c {
        '\\' => out.push_str("\\\\"),
        '\n' => out.push_str("\\n"),
        '\r' => out.push_str("\\r"),
        '\t' => out.push_str("\\t"),
        '\'' => out.push_str("\\'"),
        c if (c as u32) < 0x20 || c as u32 == 0x7f => {
            out.push_str(&format!("\\x{:02x}", c as u32));
        }
        c => out.push(c),
    }
    out.push('\'');
    out
}

fn parse_body(reader: &mut Reader, top: bool) -> Result<Map<String, Value>, String> {
    let mut out = Map::new();
    loop {
        reader.skip();
        if reader.eof() {
            if top {
                return Ok(out);
            }
            return Err(vdf_error("a block opened with { never closed"));
        }
        if reader.peek() == '}' {
            reader.at += 1;
            return Ok(out);
        }
        let key = reader.token()?;
        if reader.at_brace() {
            reader.at += 1;
            let body = parse_body(reader, false)?;
            out.insert(key, Value::Object(body));
        } else {
            out.insert(key, Value::String(reader.token()?));
        }
    }
}

/// Port of `loads` (`vdf.py:172`).
pub fn loads(text: String) -> Result<Value, String> {
    Ok(Value::Object(parse_body(&mut Reader::new(&text), true)?))
}

/// Port of `loads_blocks` (`vdf.py:183`).
pub fn loads_blocks(text: String) -> Result<Value, String> {
    let mut reader = Reader::new(&text);
    let mut blocks = Map::new();
    loop {
        reader.skip();
        if reader.eof() {
            return Ok(Value::Object(blocks));
        }
        let mut parts = Vec::new();
        loop {
            parts.push(reader.token()?);
            if reader.at_brace() {
                break;
            }
        }
        reader.at += 1;
        let name = parts.join(" ");
        if blocks.contains_key(&name) {
            parse_body(&mut reader, false)?;
        } else {
            blocks.insert(name, Value::Object(parse_body(&mut reader, false)?));
        }
    }
}

/// Port of `as_int` (`vdf.py:237`).
///
/// `default` defaults to `0` in the source.
pub fn as_int(value: Value, default: i64) -> Result<i64, String> {
    match value {
        Value::Bool(b) => Ok(i64::from(b)),
        Value::Number(number) => {
            if let Some(i) = number.as_i64() {
                return Ok(i);
            }
            if let Some(f) = number.as_f64() {
                return float_to_int(f);
            }
            Ok(default)
        }
        Value::String(text) => string_to_int(&text, default),
        Value::Object(ref object) => {
            if let Some(Value::String(special)) = object.get("$num") {
                return match special.as_str() {
                    "NaN" => Err(value_error("cannot convert float NaN to integer")),
                    "Infinity" | "-Infinity" => {
                        Err(overflow_error("cannot convert float infinity to integer"))
                    }
                    "-0" => Ok(0),
                    _ => Ok(default),
                };
            }
            if let Some(Value::String(huge)) = object.get("$int") {
                return huge
                    .parse::<i64>()
                    .map_err(|_| overflow_error("integer too large for the port"));
            }
            if let Some(Value::String(text)) = object.get("$float") {
                return match text.parse::<f64>() {
                    Ok(f) => float_to_int(f),
                    Err(_) => Ok(default),
                };
            }
            Ok(default)
        }
        Value::Null | Value::Array(_) => Ok(default),
    }
}

fn float_to_int(value: f64) -> Result<i64, String> {
    if value.is_nan() {
        return Err(value_error("cannot convert float NaN to integer"));
    }
    if value.is_infinite() {
        return Err(overflow_error("cannot convert float infinity to integer"));
    }
    Ok(value.trunc() as i64)
}

fn string_to_int(value: &str, default: i64) -> Result<i64, String> {
    let text = py_strip(value);
    let without_minus = text.trim_start_matches('-');
    if without_minus.is_empty() || !without_minus.chars().all(is_digit) {
        return Ok(default);
    }
    if text.starts_with("--") || without_minus.chars().any(|c| decimal_value(c).is_none()) {
        return Err(value_error(format!(
            "invalid literal for int() with base 10: {}",
            py_repr_str(text)
        )));
    }
    let mut ascii = String::with_capacity(without_minus.len() + 1);
    if text.starts_with('-') {
        ascii.push('-');
    }
    for c in without_minus.chars() {
        ascii.push(char::from_digit(decimal_value(c).unwrap_or(0), 10).unwrap_or('0'));
    }
    ascii
        .parse::<i64>()
        .map_err(|_| overflow_error("integer too large for the port"))
}

/// Port of `as_dict` (`vdf.py:256`).
pub fn as_dict(tree: Value) -> Result<Value, String> {
    let Value::Object(ref object) = tree else {
        return Ok(Value::Object(Map::new()));
    };
    let keys: Vec<&String> = object.keys().collect();
    let non_dict = match keys.as_slice() {
        [only] => {
            if only.as_str() == "$dict" {
                false
            } else if only.as_str() == "$object" {
                !matches!(object.get("$object"), Some(Value::Object(_)))
            } else {
                MARKER_KEYS.contains(&only.as_str())
            }
        }
        [first, second] => {
            (first.as_str() == "$object" && second.as_str() == "attrs")
                || (first.as_str() == "$repr" && second.as_str() == "text")
        }
        _ => false,
    };
    if non_dict {
        Ok(Value::Object(Map::new()))
    } else {
        Ok(tree)
    }
}

/// The keys `from_py` writes for a value that is not a string-keyed dict.
const MARKER_KEYS: &[&str] = &[
    "$bytes",
    "$codepoints",
    "$complex",
    "$cycle",
    "$date",
    "$datetime",
    "$decimal",
    "$float",
    "$fraction",
    "$int",
    "$num",
    "$numpy",
    "$path",
    "$range",
    "$repr",
    "$set",
    "$time",
    "$timedelta",
    "$tuple",
    "$undefined",
    "$utf16",
    "$uuid",
];

const ND_RANGES: &[(u32, u32)] = &[
    (0x30, 0x39),
    (0x660, 0x669),
    (0x6F0, 0x6F9),
    (0x7C0, 0x7C9),
    (0x966, 0x96F),
    (0x9E6, 0x9EF),
    (0xA66, 0xA6F),
    (0xAE6, 0xAEF),
    (0xB66, 0xB6F),
    (0xBE6, 0xBEF),
    (0xC66, 0xC6F),
    (0xCE6, 0xCEF),
    (0xD66, 0xD6F),
    (0xDE6, 0xDEF),
    (0xE50, 0xE59),
    (0xED0, 0xED9),
    (0xF20, 0xF29),
    (0x1040, 0x1049),
    (0x1090, 0x1099),
    (0x17E0, 0x17E9),
    (0x1810, 0x1819),
    (0x1946, 0x194F),
    (0x19D0, 0x19D9),
    (0x1A80, 0x1A89),
    (0x1A90, 0x1A99),
    (0x1B50, 0x1B59),
    (0x1BB0, 0x1BB9),
    (0x1C40, 0x1C49),
    (0x1C50, 0x1C59),
    (0xA620, 0xA629),
    (0xA8D0, 0xA8D9),
    (0xA900, 0xA909),
    (0xA9D0, 0xA9D9),
    (0xA9F0, 0xA9F9),
    (0xAA50, 0xAA59),
    (0xABF0, 0xABF9),
    (0xFF10, 0xFF19),
    (0x104A0, 0x104A9),
    (0x10D30, 0x10D39),
    (0x10D40, 0x10D49),
    (0x11066, 0x1106F),
    (0x110F0, 0x110F9),
    (0x11136, 0x1113F),
    (0x111D0, 0x111D9),
    (0x112F0, 0x112F9),
    (0x11450, 0x11459),
    (0x114D0, 0x114D9),
    (0x11650, 0x11659),
    (0x116C0, 0x116C9),
    (0x116D0, 0x116E3),
    (0x11730, 0x11739),
    (0x118E0, 0x118E9),
    (0x11950, 0x11959),
    (0x11BF0, 0x11BF9),
    (0x11C50, 0x11C59),
    (0x11D50, 0x11D59),
    (0x11DA0, 0x11DA9),
    (0x11F50, 0x11F59),
    (0x16130, 0x16139),
    (0x16A60, 0x16A69),
    (0x16AC0, 0x16AC9),
    (0x16B50, 0x16B59),
    (0x16D70, 0x16D79),
    (0x1CCF0, 0x1CCF9),
    (0x1D7CE, 0x1D7FF),
    (0x1E140, 0x1E149),
    (0x1E2F0, 0x1E2F9),
    (0x1E4F0, 0x1E4F9),
    (0x1E5F1, 0x1E5FA),
    (0x1E950, 0x1E959),
    (0x1FBF0, 0x1FBF9),
];

const DIGIT_EXTRA_RANGES: &[(u32, u32)] = &[
    (0xB2, 0xB3),
    (0xB9, 0xB9),
    (0x1369, 0x1371),
    (0x19DA, 0x19DA),
    (0x2070, 0x2070),
    (0x2074, 0x2079),
    (0x2080, 0x2089),
    (0x2460, 0x2468),
    (0x2474, 0x247C),
    (0x2488, 0x2490),
    (0x24EA, 0x24EA),
    (0x24F5, 0x24FD),
    (0x24FF, 0x24FF),
    (0x2776, 0x277E),
    (0x2780, 0x2788),
    (0x278A, 0x2792),
    (0x10A40, 0x10A43),
    (0x10E60, 0x10E68),
    (0x11052, 0x1105A),
    (0x1F100, 0x1F10A),
];

const SPACE_RANGES: &[(u32, u32)] = &[
    (0x9, 0xD),
    (0x1C, 0x20),
    (0x85, 0x85),
    (0xA0, 0xA0),
    (0x1680, 0x1680),
    (0x2000, 0x200A),
    (0x2028, 0x2029),
    (0x202F, 0x202F),
    (0x205F, 0x205F),
    (0x3000, 0x3000),
];

/// Port of `loads_binary` (`vdf.py:261`).
pub fn loads_binary(data: Vec<u8>) -> Result<Value, String> {
    if data.is_empty() {
        return Err(vdf_error("no binary KeyValues data"));
    }
    let head = &data[..data.len().min(4096)];
    if !head.contains(&0) {
        return Err(vdf_error(
            "this has no null bytes in it, so it is the text KeyValues dialect \
             rather than the binary one; use loads() for it",
        ));
    }
    Ok(Value::Object(parse_binary(&data, 0, true)?.0))
}

fn binary_string(data: &[u8], at: usize) -> Result<(String, usize), String> {
    let end = data[at..]
        .iter()
        .position(|&b| b == 0)
        .map(|offset| at + offset)
        .ok_or_else(|| vdf_error("a binary KeyValues string never closed"))?;
    Ok((
        String::from_utf8_lossy(&data[at..end]).into_owned(),
        end + 1,
    ))
}

fn parse_binary(
    data: &[u8],
    mut at: usize,
    top: bool,
) -> Result<(Map<String, Value>, usize), String> {
    let mut out = Map::new();
    loop {
        if at >= data.len() {
            if top {
                return Ok((out, at));
            }
            return Err(vdf_error(
                "a binary KeyValues block opened with 0x00 never closed",
            ));
        }
        let kind = data[at];
        at += 1;
        if kind == 8 || kind == 11 {
            return Ok((out, at));
        }
        let (name, next) = binary_string(data, at)?;
        at = next;
        match kind {
            0 => {
                let (block, next) = parse_binary(data, at, false)?;
                at = next;
                out.insert(name, Value::Object(block));
            }
            1 => {
                let (value, next) = binary_string(data, at)?;
                at = next;
                out.insert(name, Value::String(value));
            }
            5 => {
                return Err(vdf_error(
                    "binary KeyValues type 5 (WideString) is not supported; nothing \
                     in Steam's own files uses it",
                ));
            }
            2 | 3 | 4 | 6 | 7 | 10 => {
                let width = if kind == 7 || kind == 10 { 8 } else { 4 };
                let chunk = data.get(at..at + width).ok_or_else(|| {
                    vdf_error("a binary KeyValues number ran off the end of the file")
                })?;
                at += width;
                let value = if kind == 3 {
                    let bits = [chunk[0], chunk[1], chunk[2], chunk[3]];
                    py_repr_f64(f64::from(f32::from_le_bytes(bits)))
                } else if width == 8 {
                    let raw = [
                        chunk[0], chunk[1], chunk[2], chunk[3], chunk[4], chunk[5], chunk[6],
                        chunk[7],
                    ];
                    if kind == 7 {
                        u64::from_le_bytes(raw).to_string()
                    } else {
                        i64::from_le_bytes(raw).to_string()
                    }
                } else {
                    i32::from_le_bytes([chunk[0], chunk[1], chunk[2], chunk[3]]).to_string()
                };
                out.insert(name, Value::String(value));
            }
            other => {
                return Err(vdf_error(format!(
                    "binary KeyValues type {other} is not one this parser knows, and \
                     its length cannot be known, so the file cannot be walked past \
                     it; refusing rather than returning half a tree"
                )));
            }
        }
    }
}
