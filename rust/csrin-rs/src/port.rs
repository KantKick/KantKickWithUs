//! The Rust port of `csrin.py`: URL builders, page readers and decoding.
//!
//! The HTTP opener, cookie handling and the functions that fetch pages stay in Python. Python's
//! standard-library URL/codec/HTML helpers are supplied by the generated module through callbacks
//! so their exact behavior is preserved.

#![forbid(unsafe_code)]

use regex::Regex;
use serde_json::{Value, json};
use std::collections::{HashMap, HashSet};
use std::sync::OnceLock;

const BASE: &str = "https://cs.rin.ru/forum";
const LOGIN_PHRASES: [&str; 5] = [
    "you must be logged in",
    "you need to be logged in",
    "you are not authorised",
    "not authorised to read this forum",
    "information\n\n  you are not logged in",
];
const IGNORED_PATHS: [&str; 9] = [
    "/ucp.php",
    "/memberlist.php",
    "/posting.php",
    "/search.php",
    "/mcp.php",
    "/report.php",
    "/faq.php",
    "/viewonline.php",
    "/download/file.php?mode=view",
];

#[derive(Debug, Clone)]
pub struct UrlParts {
    pub scheme: String,
    pub netloc: String,
    pub path: String,
    pub query: String,
}

type DecodeFn = fn(&[u8], &str, bool) -> Result<Option<String>, String>;
type MapFn = fn(&str) -> String;
type BoolFn = fn(&str) -> bool;
type IntFn = fn(&str) -> Result<i64, String>;
type UrlEncodeFn = fn(&[(String, String)]) -> Result<String, String>;
type JoinFn = fn(&str, &str) -> String;
type UrlSplitFn = fn(&str) -> Result<UrlParts, String>;
type ParseQslFn = fn(&str, bool) -> Result<Vec<(String, String)>, String>;
type UrlUnsplitFn = fn(&str, &str, &str, &str) -> Result<String, String>;

static DECODE_HELPER: OnceLock<DecodeFn> = OnceLock::new();
static LOWER_HELPER: OnceLock<MapFn> = OnceLock::new();
static UNESCAPE_HELPER: OnceLock<MapFn> = OnceLock::new();
static COLLAPSE_HELPER: OnceLock<MapFn> = OnceLock::new();
static STR_JSON_HELPER: OnceLock<MapFn> = OnceLock::new();
static ISDIGIT_HELPER: OnceLock<BoolFn> = OnceLock::new();
static INT_HELPER: OnceLock<IntFn> = OnceLock::new();
static STRIP_NONDIGITS_HELPER: OnceLock<MapFn> = OnceLock::new();
static URLENCODE_HELPER: OnceLock<UrlEncodeFn> = OnceLock::new();
static URLJOIN_HELPER: OnceLock<JoinFn> = OnceLock::new();
static URLSPLIT_HELPER: OnceLock<UrlSplitFn> = OnceLock::new();
static PARSE_QSL_HELPER: OnceLock<ParseQslFn> = OnceLock::new();
static URLUNSPLIT_HELPER: OnceLock<UrlUnsplitFn> = OnceLock::new();

/// Install the Python standard-library helpers used by the URL, HTML and text helpers.
pub fn set_python_helpers(
    decode: DecodeFn,
    lower: MapFn,
    unescape: MapFn,
    collapse: MapFn,
    str_json: MapFn,
    isdigit: BoolFn,
    parse_int: IntFn,
    strip_nondigits: MapFn,
    urlencode: UrlEncodeFn,
    urljoin: JoinFn,
    urlsplit: UrlSplitFn,
    parse_qsl: ParseQslFn,
    urlunsplit: UrlUnsplitFn,
) {
    let _ = DECODE_HELPER.set(decode);
    let _ = LOWER_HELPER.set(lower);
    let _ = UNESCAPE_HELPER.set(unescape);
    let _ = COLLAPSE_HELPER.set(collapse);
    let _ = STR_JSON_HELPER.set(str_json);
    let _ = ISDIGIT_HELPER.set(isdigit);
    let _ = INT_HELPER.set(parse_int);
    let _ = STRIP_NONDIGITS_HELPER.set(strip_nondigits);
    let _ = URLENCODE_HELPER.set(urlencode);
    let _ = URLJOIN_HELPER.set(urljoin);
    let _ = URLSPLIT_HELPER.set(urlsplit);
    let _ = PARSE_QSL_HELPER.set(parse_qsl);
    let _ = URLUNSPLIT_HELPER.set(urlunsplit);
}

fn lower(text: &str) -> String {
    LOWER_HELPER
        .get()
        .map_or_else(|| text.to_lowercase(), |helper| helper(text))
}

fn is_py_space(ch: char) -> bool {
    ch.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&ch)
}

fn py_strip(text: &str) -> &str {
    text.trim_matches(is_py_space)
}

fn decode_once(raw: &[u8], encoding: &str, replace: bool) -> Result<Option<String>, String> {
    if let Some(helper) = DECODE_HELPER.get() {
        return helper(raw, encoding, replace);
    }
    if encoding.eq_ignore_ascii_case("utf-8") {
        return match String::from_utf8(raw.to_vec()) {
            Ok(text) => Ok(Some(text)),
            Err(_) if replace => Ok(Some(String::from_utf8_lossy(raw).into_owned())),
            Err(_) => Ok(None),
        };
    }
    Ok(None)
}

fn html_unescape(text: &str) -> String {
    UNESCAPE_HELPER
        .get()
        .map_or_else(|| text.to_string(), |helper| helper(text))
}

fn collapse_space(text: &str) -> String {
    COLLAPSE_HELPER.get().map_or_else(
        || text.split_whitespace().collect::<Vec<_>>().join(" "),
        |helper| helper(text),
    )
}

fn py_str_json(json_text: &str) -> String {
    STR_JSON_HELPER
        .get()
        .map_or_else(|| fallback_str_json(json_text), |helper| helper(json_text))
}

fn fallback_str_json(json_text: &str) -> String {
    let Ok(value) = serde_json::from_str::<Value>(json_text) else {
        return json_text.to_string();
    };
    match value {
        Value::Null => "None".to_string(),
        Value::Bool(flag) => {
            if flag {
                "True".to_string()
            } else {
                "False".to_string()
            }
        }
        Value::String(text) => text,
        Value::Number(number) => number.to_string(),
        other => other.to_string(),
    }
}

fn is_digit(text: &str) -> bool {
    ISDIGIT_HELPER.get().map_or_else(
        || !text.is_empty() && text.chars().all(|ch| ch.is_ascii_digit()),
        |helper| helper(text),
    )
}

fn parse_int(text: &str) -> Result<i64, String> {
    if let Some(helper) = INT_HELPER.get() {
        return helper(text);
    }
    text.parse::<i64>()
        .map_err(|_| format!("ValueError: invalid literal for int() with base 10: {text:?}"))
}

fn strip_nondigits(text: &str) -> String {
    STRIP_NONDIGITS_HELPER.get().map_or_else(
        || text.chars().filter(|ch| ch.is_ascii_digit()).collect(),
        |helper| helper(text),
    )
}

fn quote_plus_fallback(text: &str) -> String {
    let mut out = String::new();
    for byte in text.as_bytes() {
        let ch = *byte as char;
        if ch.is_ascii_alphanumeric() || matches!(ch, '_' | '.' | '-' | '~') {
            out.push(ch);
        } else if ch == ' ' {
            out.push('+');
        } else {
            out.push_str(&format!("%{byte:02X}"));
        }
    }
    out
}

fn unquote_plus_fallback(text: &str) -> String {
    let bytes = text.as_bytes();
    let mut raw = Vec::new();
    let mut index = 0;
    while index < bytes.len() {
        match bytes[index] {
            b'+' => {
                raw.push(b' ');
                index += 1;
            }
            b'%' if index + 2 < bytes.len() => {
                let hex = std::str::from_utf8(&bytes[index + 1..index + 3]).ok();
                if let Some(byte) = hex.and_then(|digits| u8::from_str_radix(digits, 16).ok()) {
                    raw.push(byte);
                    index += 3;
                } else {
                    raw.push(bytes[index]);
                    index += 1;
                }
            }
            byte => {
                raw.push(byte);
                index += 1;
            }
        }
    }
    String::from_utf8_lossy(&raw).into_owned()
}

fn url_encode(pairs: &[(String, String)]) -> Result<String, String> {
    if let Some(helper) = URLENCODE_HELPER.get() {
        return helper(pairs);
    }
    Ok(pairs
        .iter()
        .map(|(key, value)| {
            format!(
                "{}={}",
                quote_plus_fallback(key),
                quote_plus_fallback(value)
            )
        })
        .collect::<Vec<_>>()
        .join("&"))
}

fn url_join(base: &str, href: &str) -> String {
    if let Some(helper) = URLJOIN_HELPER.get() {
        return helper(base, href);
    }
    if href.contains("://") || base.is_empty() {
        return href.to_string();
    }
    if href.starts_with("//") {
        let scheme = base.split_once("://").map_or("https", |(before, _)| before);
        return format!("{scheme}:{href}");
    }
    if href.starts_with('/') {
        let origin = base.split_once("://").map_or(base, |(scheme, rest)| {
            let host = rest.split_once('/').map_or(rest, |(host, _)| host);
            &base[..scheme.len() + 3 + host.len()]
        });
        return format!("{origin}{href}");
    }
    let dir = base.rfind('/').map_or(base, |index| &base[..=index]);
    format!("{dir}{href}")
}

fn url_split(url: &str) -> Result<UrlParts, String> {
    if let Some(helper) = URLSPLIT_HELPER.get() {
        return helper(url);
    }
    let (without_fragment, _) = url.split_once('#').unwrap_or((url, ""));
    let (without_query, query) = without_fragment
        .split_once('?')
        .unwrap_or((without_fragment, ""));
    let (scheme, rest) = without_query
        .split_once("://")
        .map_or(("", without_query), |(scheme, rest)| (scheme, rest));
    let (netloc, path) = if scheme.is_empty() {
        ("", rest)
    } else {
        rest.split_once('/')
            .map_or((rest, ""), |(host, tail)| (host, tail))
    };
    let path = if scheme.is_empty() {
        path.to_string()
    } else if no_path_marker(without_query) {
        String::new()
    } else {
        format!("/{path}")
    };
    Ok(UrlParts {
        scheme: scheme.to_string(),
        netloc: netloc.to_string(),
        path,
        query: query.to_string(),
    })
}

fn no_path_marker(url: &str) -> bool {
    let after_scheme = url.split_once("://").map_or(url, |(_, rest)| rest);
    !after_scheme.contains('/')
}

fn parse_qsl(query: &str, keep_blank: bool) -> Result<Vec<(String, String)>, String> {
    if let Some(helper) = PARSE_QSL_HELPER.get() {
        return helper(query, keep_blank);
    }
    let mut out = Vec::new();
    for field in query.split('&') {
        if field.is_empty() {
            continue;
        }
        let (name, value) = field.split_once('=').unwrap_or((field, ""));
        if !keep_blank && value.is_empty() {
            continue;
        }
        out.push((unquote_plus_fallback(name), unquote_plus_fallback(value)));
    }
    Ok(out)
}

fn parse_qs(query: &str) -> Result<HashMap<String, Vec<String>>, String> {
    let pairs = parse_qsl(query, false)?;
    let mut out: HashMap<String, Vec<String>> = HashMap::new();
    for (key, value) in pairs {
        out.entry(key).or_default().push(value);
    }
    Ok(out)
}

fn url_unsplit(scheme: &str, netloc: &str, path: &str, query: &str) -> Result<String, String> {
    if let Some(helper) = URLUNSPLIT_HELPER.get() {
        return helper(scheme, netloc, path, query);
    }
    let mut out = String::new();
    if !scheme.is_empty() {
        out.push_str(scheme);
        out.push(':');
    }
    if !netloc.is_empty() || (!scheme.is_empty() && path.starts_with("//")) {
        out.push_str("//");
        out.push_str(netloc);
    }
    out.push_str(path);
    if !query.is_empty() {
        out.push('?');
        out.push_str(query);
    }
    Ok(out)
}

fn compile(pattern: &str) -> Result<Regex, String> {
    Regex::new(pattern).map_err(|error| format!("re.error: {error}"))
}

fn object_value(class: &str, attrs: Value) -> Value {
    json!({"$object": class, "attrs": attrs})
}

fn tuple_value(items: Vec<Value>) -> Value {
    json!({"$tuple": items})
}

fn absolute_with(href: &str, base: &str) -> Result<String, String> {
    let joined = url_join(base, py_strip(href));
    let parts = url_split(&joined)?;
    let kept: Vec<(String, String)> = parse_qsl(&parts.query, true)?
        .into_iter()
        .filter(|(key, _)| lower(key) != "sid")
        .collect();
    let encoded = url_encode(&kept)?;
    url_unsplit(&parts.scheme, &parts.netloc, &parts.path, &encoded)
}

fn default_base() -> String {
    format!("{BASE}/")
}

fn page_base(page_url: Option<String>) -> String {
    page_url.unwrap_or_default()
}

/// Port of `forum_url` (`csrin.py:162`).
pub fn forum_url(forum_id: String, page: i64) -> Result<String, String> {
    let mut query: Vec<(String, String)> = Vec::new();
    if !forum_id.is_empty() {
        query.push(("f".to_string(), forum_id));
    }
    if page != 0 {
        query.push(("start".to_string(), (i128::from(page) * 25).to_string()));
    }
    let tail = if query.is_empty() {
        String::new()
    } else {
        format!("?{}", url_encode(&query)?)
    };
    Ok(format!("{BASE}/viewforum.php{tail}"))
}

/// Port of `search_url` (`csrin.py:173`).
pub fn search_url(term: String, forum_id: String, page: i64) -> Result<String, String> {
    let mut query: Vec<(String, String)> = vec![
        ("keywords".to_string(), term),
        ("terms".to_string(), "all".to_string()),
        ("sf".to_string(), "titleonly".to_string()),
        ("sr".to_string(), "topics".to_string()),
        ("sk".to_string(), "t".to_string()),
        ("sd".to_string(), "d".to_string()),
        ("st".to_string(), "0".to_string()),
    ];
    if !forum_id.is_empty() {
        query.push(("fid[]".to_string(), forum_id));
    }
    if page != 0 {
        query.push(("start".to_string(), (i128::from(page) * 25).to_string()));
    }
    let encoded = url_encode(&query)?;
    Ok(format!("{BASE}/search.php?{encoded}"))
}

/// Port of `topic_url` (`csrin.py:196`).
pub fn topic_url(topic_id: serde_json::Value, start: i64) -> Result<String, String> {
    let json_text =
        serde_json::to_string(&topic_id).map_err(|error| format!("TypeError: {error}"))?;
    let topic_text = py_str_json(&json_text);
    let mut query: Vec<(String, String)> = vec![("t".to_string(), topic_text)];
    if start != 0 {
        query.push(("start".to_string(), start.to_string()));
    }
    let encoded = url_encode(&query)?;
    Ok(format!("{BASE}/viewtopic.php?{encoded}"))
}

/// Port of `absolute` (`csrin.py:204`).
pub fn absolute(href: String, page_url: Option<String>) -> Result<String, String> {
    let base = page_base(page_url);
    absolute_with(&href, &base)
}

/// Port of `topic_id_of` (`csrin.py:221`).
pub fn topic_id_of(url: String) -> Result<String, String> {
    let text = py_strip(&url);
    if is_digit(text) {
        return Ok(text.to_string());
    }
    let parts = url_split(text)?;
    let query = parse_qs(&parts.query)?;
    let found = query
        .get("t")
        .and_then(|values| values.first())
        .cloned()
        .unwrap_or_default();
    if is_digit(&found) {
        Ok(found)
    } else {
        Ok(String::new())
    }
}

fn text_of_html(html: &str) -> Result<String, String> {
    let tags = compile(r"<[^>]+>")?;
    let stripped = tags.replace_all(html, " ");
    let unescaped = html_unescape(&stripped);
    Ok(collapse_space(&unescaped))
}

/// Port of `text_of` (`csrin.py:245`).
pub fn text_of(html: String) -> Result<String, String> {
    text_of_html(&html)
}

fn anchors_inner(html: &str) -> Result<Vec<(String, String, String)>, String> {
    let anchor_re = compile(r"(?is)<a\b([^>]*)>(.*?)</a>")?;
    let href_re = compile(r#"(?i)href\s*=\s*"([^"]*)""#)?;
    let class_re = compile(r#"(?i)class\s*=\s*"([^"]*)""#)?;
    let mut out = Vec::new();
    for caps in anchor_re.captures_iter(html) {
        let (Some(attrs), Some(body)) = (caps.get(1), caps.get(2)) else {
            continue;
        };
        let attrs = attrs.as_str();
        let Some(href_match) = href_re.captures(attrs) else {
            continue;
        };
        let href = href_match
            .get(1)
            .map_or_else(String::new, |item| item.as_str().to_string());
        let klass = class_re
            .captures(attrs)
            .and_then(|item| item.get(1))
            .map_or_else(String::new, |item| lower(item.as_str()));
        let body_text = text_of_html(body.as_str())?;
        out.push((href, body_text, klass));
    }
    Ok(out)
}

/// Port of `anchors` (`csrin.py:251`).
pub fn anchors(html: String) -> Result<Vec<serde_json::Value>, String> {
    Ok(anchors_inner(&html)?
        .into_iter()
        .map(|(href, text, klass)| {
            tuple_value(vec![
                Value::String(href),
                Value::String(text),
                Value::String(klass),
            ])
        })
        .collect())
}

fn count_in_block(block: &str, which: &str) -> Result<i64, String> {
    let count_re = compile(r#"(?i)class="[^"]*(posts|views)[^"]*"[^>]*>\s*([\d.,]+)"#)?;
    for caps in count_re.captures_iter(block) {
        let (Some(kind), Some(value)) = (caps.get(1), caps.get(2)) else {
            continue;
        };
        if lower(kind.as_str()) == which {
            let digits = strip_nondigits(value.as_str());
            if digits.is_empty() {
                return Ok(0);
            }
            return parse_int(&digits);
        }
    }
    Ok(0)
}

fn forum_of(url: &str) -> Result<String, String> {
    let parts = url_split(url)?;
    let query = parse_qs(&parts.query)?;
    Ok(query
        .get("f")
        .and_then(|values| values.first())
        .cloned()
        .unwrap_or_default())
}

/// Port of `topic_rows` (`csrin.py:278`).
pub fn topic_rows(
    html: String,
    page_url: Option<String>,
) -> Result<Vec<serde_json::Value>, String> {
    let base = page_base(page_url);
    let row_re = compile(r#"(?is)<dl\b[^>]*class="[^"]*row-item[^"]*"[^>]*>(.*?)</dl>"#)?;
    let mut found: Vec<(String, Value)> = Vec::new();
    for caps in row_re.captures_iter(&html) {
        let Some(block) = caps.get(1).map(|item| item.as_str()) else {
            continue;
        };
        let block_anchors = anchors_inner(block)?;
        let Some((href, label, _)) = block_anchors
            .into_iter()
            .find(|(_, _, klass)| klass.contains("topictitle"))
        else {
            continue;
        };
        let url = absolute_with(&href, &base)?;
        let topic_id = topic_id_of(url.clone())?;
        if topic_id.is_empty() {
            continue;
        }
        let replies = count_in_block(block, "posts")?;
        let views = count_in_block(block, "views")?;
        let topic = object_value(
            "Topic",
            json!({
                "topic_id": topic_id,
                "title": py_strip(&label),
                "url": url,
                "replies": replies,
                "views": views,
                "forum_id": forum_of(&url)?,
            }),
        );
        if let Some(existing) = found.iter_mut().find(|(id, _)| id == &topic_id) {
            existing.1 = topic;
        } else {
            found.push((topic_id, topic));
        }
    }
    for (href, label, klass) in anchors_inner(&html)? {
        if !klass.contains("topictitle") {
            continue;
        }
        let url = absolute_with(&href, &base)?;
        let topic_id = topic_id_of(url.clone())?;
        if !topic_id.is_empty() && !found.iter().any(|(id, _)| id == &topic_id) {
            let topic = object_value(
                "Topic",
                json!({
                    "topic_id": topic_id,
                    "title": py_strip(&label),
                    "url": url,
                    "replies": 0,
                    "views": 0,
                    "forum_id": forum_of(&url)?,
                }),
            );
            found.push((topic_id, topic));
        }
    }
    Ok(found.into_iter().map(|(_, item)| item).collect())
}

/// Port of `thread_title` (`csrin.py:313`).
pub fn thread_title(html: String) -> Result<String, String> {
    let title_re = compile(r"(?is)<h2\b[^>]*>(.*?)</h2>")?;
    match title_re.captures(&html) {
        Some(caps) => match caps.get(1) {
            Some(inner) => text_of_html(inner.as_str()),
            None => Ok(String::new()),
        },
        None => Ok(String::new()),
    }
}

fn post_at(html: &str, byte_index: usize) -> Result<String, String> {
    let post_re = compile(r#"(?i)id="p(\d+)""#)?;
    let mut last = String::new();
    for caps in post_re.captures_iter(html) {
        let Some(whole) = caps.get(0) else {
            continue;
        };
        if whole.start() >= byte_index {
            break;
        }
        if let Some(digits) = caps.get(1) {
            last = digits.as_str().to_string();
        }
    }
    Ok(last)
}

/// Port of `downloads_of` (`csrin.py:332`).
pub fn downloads_of(
    html: String,
    page_url: Option<String>,
) -> Result<Vec<serde_json::Value>, String> {
    let base = page_base(page_url);
    let anchor_re = compile(r"(?is)<a\b([^>]*)>(.*?)</a>")?;
    let href_re = compile(r#"(?i)href\s*=\s*"([^"]*)""#)?;
    let mut out = Vec::new();
    let mut seen: HashSet<String> = HashSet::new();
    for caps in anchor_re.captures_iter(&html) {
        let (Some(attrs), Some(body)) = (caps.get(1), caps.get(2)) else {
            continue;
        };
        let Some(href_match) = href_re.captures(attrs.as_str()) else {
            continue;
        };
        let href = href_match
            .get(1)
            .map_or_else(String::new, |item| item.as_str().to_string());
        if !href.contains("download/file.php") {
            continue;
        }
        let url = absolute_with(&href, &base)?;
        let parts = url_split(&url)?;
        let query = parse_qs(&parts.query)?;
        let attachment_id = query
            .get("id")
            .and_then(|values| values.first())
            .cloned()
            .unwrap_or_default();
        if attachment_id.is_empty() || seen.contains(&attachment_id) {
            continue;
        }
        seen.insert(attachment_id.clone());
        let label = text_of_html(body.as_str())?;
        let name = if label.is_empty() {
            format!("attachment-{attachment_id}")
        } else {
            label
        };
        let start = caps.get(0).map_or(0, |item| item.start());
        let post_id = post_at(&html, start)?;
        out.push(object_value(
            "Download",
            json!({
                "url": url,
                "name": name,
                "attachment_id": attachment_id,
                "post_id": post_id,
            }),
        ));
    }
    Ok(out)
}

/// Port of `links_of` (`csrin.py:364`).
pub fn links_of(html: String, page_url: Option<String>) -> Result<Vec<serde_json::Value>, String> {
    let base = page_base(page_url);
    let own = lower(&url_split(&base)?.netloc);
    let anchor_re = compile(r"(?is)<a\b([^>]*)>(.*?)</a>")?;
    let href_re = compile(r#"(?i)href\s*=\s*"([^"]*)""#)?;
    let mut out = Vec::new();
    let mut seen: HashSet<String> = HashSet::new();
    for caps in anchor_re.captures_iter(&html) {
        let (Some(attrs), Some(body)) = (caps.get(1), caps.get(2)) else {
            continue;
        };
        let Some(href_match) = href_re.captures(attrs.as_str()) else {
            continue;
        };
        let href = py_strip(href_match.get(1).map_or("", |item| item.as_str())).to_string();
        let lowered_href = lower(&href);
        if !(lowered_href.starts_with("http://") || lowered_href.starts_with("https://")) {
            continue;
        }
        let url = absolute_with(&href, &base)?;
        let parts = url_split(&url)?;
        let host = lower(&parts.netloc);
        if host.is_empty() || host == own || host.ends_with(".rin.ru") {
            continue;
        }
        if IGNORED_PATHS.contains(&lower(&parts.path).as_str()) || seen.contains(&url) {
            continue;
        }
        seen.insert(url.clone());
        let label_text = text_of_html(body.as_str())?;
        let label = if label_text.is_empty() {
            host.clone()
        } else {
            label_text
        };
        let start = caps.get(0).map_or(0, |item| item.start());
        let post_id = post_at(&html, start)?;
        out.push(object_value(
            "Link",
            json!({
                "url": url,
                "label": label,
                "host": host,
                "post_id": post_id,
            }),
        ));
    }
    Ok(out)
}

/// Port of `page_count` (`csrin.py:396`).
pub fn page_count(html: String) -> Result<i64, String> {
    let mut best = 1_i64;
    for (href, _label, _klass) in anchors_inner(&html)? {
        if !href.contains("viewtopic.php") {
            continue;
        }
        let base = default_base();
        let url = absolute_with(&href, &base)?;
        let parts = url_split(&url)?;
        let query = parse_qs(&parts.query)?;
        if let Some(values) = query.get("start") {
            for value in values {
                if is_digit(value) {
                    let number = parse_int(value)?;
                    let candidate = number / 25 + 1;
                    if candidate > best {
                        best = candidate;
                    }
                }
            }
        }
    }
    Ok(best)
}

/// Port of `is_login_wall` (`csrin.py:410`).
pub fn is_login_wall(html: String, status: i64) -> Result<bool, String> {
    if status == 401 || status == 403 {
        return Ok(true);
    }
    let lowered = lower(&html);
    Ok(LOGIN_PHRASES.iter().any(|phrase| lowered.contains(phrase)))
}

fn safe_component_char(ch: char) -> bool {
    matches!(ch, '\\' | '/' | ':' | '*' | '?' | '"' | '<' | '>' | '|')
        || ('\u{0}'..='\u{1f}').contains(&ch)
}

/// Port of `safe_name` (`csrin.py:424`).
pub fn safe_name(name: String, fallback: String) -> Result<String, String> {
    let replaced = name.replace('\\', "/");
    let component = replaced
        .rsplit_once('/')
        .map_or(replaced.as_str(), |(_, tail)| tail);
    let cleaned: String = component
        .chars()
        .map(|ch| if safe_component_char(ch) { '_' } else { ch })
        .collect();
    let trimmed = cleaned.trim_matches(|ch| ch == ' ' || ch == '.');
    if trimmed.is_empty() {
        Ok(fallback)
    } else {
        Ok(trimmed.to_string())
    }
}

/// Port of `decode` (`csrin.py:472`).
pub fn decode(raw: Vec<u8>, charset: String) -> Result<String, String> {
    for encoding in [charset.as_str(), "utf-8", "cp1251"] {
        if encoding.is_empty() {
            continue;
        }
        match decode_once(&raw, encoding, false)? {
            Some(text) => return Ok(text),
            None => continue,
        }
    }
    match decode_once(&raw, "utf-8", true)? {
        Some(text) => Ok(text),
        None => Ok(String::new()),
    }
}
