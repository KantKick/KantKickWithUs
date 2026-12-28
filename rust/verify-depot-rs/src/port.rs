//! The Rust port of `verify_depot.py`.
#![forbid(unsafe_code)]
use crate::support::{census_entry, local_fetch, lua_keys, lua_text_of, parse_manifest, path_name};
use serde_json::{Map, Value, json};
const FIXTURE_DEPOT: i64 = 658621;
const FIXTURE_MANIFEST: i64 = 2378265908064537538;
const MAX_LISTED: i64 = 15;
fn int_value(n: u128) -> Value {
    if let Ok(v) = u64::try_from(n) {
        json!(v)
    } else {
        json!({"$int": n.to_string()})
    }
}
fn make_result(
    depot: Value,
    manifest: Value,
    total: usize,
    present: usize,
    correct: usize,
    bytes: u128,
    why: &str,
    source: &str,
    wrong: &[Value],
    missing: &[Value],
) -> Value {
    let attrs = Map::from_iter([
        ("depot".to_string(), depot),
        ("manifest".to_string(), manifest),
        ("total".to_string(), json!(total)),
        ("present".to_string(), json!(present)),
        ("correct".to_string(), json!(correct)),
        ("bytes".to_string(), int_value(bytes)),
        ("why".to_string(), Value::String(why.to_string())),
        ("source".to_string(), Value::String(source.to_string())),
        ("wrong".to_string(), Value::Array(wrong.to_vec())),
        ("missing".to_string(), Value::Array(missing.to_vec())),
    ]);
    Value::Object(Map::from_iter([
        ("$object".to_string(), Value::String("Result".to_string())),
        ("attrs".to_string(), Value::Object(attrs)),
    ]))
}
fn tuple_pair(path: &str, size: u128) -> Value {
    json!({"$tuple": [path, int_value(size)]})
}
fn check_depot_impl(
    dest: &std::path::Path,
    depot: Value,
    manifest: Value,
    raw: &[u8],
    key_hex: &str,
    source: &str,
) -> Result<Value, String> {
    let (entries, why) = parse_manifest(raw, key_hex)?;
    if entries.is_empty() {
        let why = format!("manifest would not parse: {why}");
        return Ok(make_result(
            depot,
            manifest,
            0,
            0,
            0,
            0,
            &why,
            source,
            &[],
            &[],
        ));
    }
    let total = entries.len();
    let (mut present, mut correct, mut bytes) = (0usize, 0usize, 0u128);
    let (mut wrong, mut missing) = (Vec::new(), Vec::new());
    for (path, entry) in &entries {
        let state = census_entry(&dest.join(path), entry, true);
        match state {
            "ok" => {
                present += 1;
                correct += 1;
                bytes += entry.size;
            }
            "wrong" => {
                present += 1;
                bytes += entry.size;
                wrong.push(tuple_pair(path, entry.size));
            }
            _ => missing.push(tuple_pair(path, entry.size)),
        }
    }
    Ok(make_result(
        depot, manifest, total, present, correct, bytes, "", source, &wrong, &missing,
    ))
}
/// Port of `check_depot` (`verify_depot.py:69`).
pub fn check_depot(
    dest: std::path::PathBuf,
    depot: i64,
    manifest_id: i64,
    raw: Vec<u8>,
    key_hex: String,
    source: String,
) -> Result<Value, String> {
    check_depot_impl(
        &dest,
        json!(depot),
        json!(manifest_id),
        &raw,
        &key_hex,
        &source,
    )
}
fn format_int_with_commas(n: i128) -> String {
    let negative = n < 0;
    let digits = n.unsigned_abs().to_string();
    let mut out = String::new();
    let len = digits.chars().count();
    for (i, ch) in digits.chars().enumerate() {
        if i > 0 && (len - i).is_multiple_of(3) {
            out.push(',');
        }
        out.push(ch);
    }
    if negative { format!("-{out}") } else { out }
}
fn as_int(value: &Value) -> Option<i128> {
    match value {
        Value::Number(n) => n
            .as_i64()
            .map(i128::from)
            .or_else(|| n.as_u64().map(i128::from)),
        Value::Object(o) => o
            .get("$int")
            .and_then(Value::as_str)
            .and_then(|s| s.parse().ok()),
        _ => None,
    }
}
fn truthy(value: &Value) -> bool {
    match value {
        Value::Null => false,
        Value::Bool(b) => *b,
        Value::Number(n) => n.as_f64().is_some_and(|x| x != 0.0),
        Value::String(s) => !s.is_empty(),
        Value::Array(a) => !a.is_empty(),
        Value::Object(o) => {
            if let Some(text) = o.get("$int").and_then(Value::as_str) {
                text.parse::<i128>().map(|n| n != 0).unwrap_or(true)
            } else {
                !o.is_empty()
            }
        }
    }
}
fn my_fits_i128(n: &serde_json::Number) -> bool {
    n.as_i64().is_some() || n.as_u64().is_some()
}
fn py_str(value: &Value) -> String {
    match value {
        Value::String(s) => s.clone(),
        Value::Number(n) => n.to_string(),
        Value::Bool(b) => {
            if *b {
                "True".into()
            } else {
                "False".into()
            }
        }
        Value::Null => "None".into(),
        Value::Object(o) => {
            if let Some(text) = o.get("$int").and_then(Value::as_str) {
                text.to_string()
            } else {
                value.to_string()
            }
        }
        _ => value.to_string(),
    }
}
/// Port of `report` (`verify_depot.py:107`).
pub fn report(result: Value, stdout: &mut String) -> Result<(), String> {
    let attrs = match &result {
        Value::Object(o) => match (o.get("$object").and_then(Value::as_str), o.get("attrs")) {
            (Some("Result"), Some(Value::Object(a))) => a,
            _ => return Err("AttributeError: object has no attribute 'depot'".into()),
        },
        _ => return Err("AttributeError: object has no attribute 'depot'".into()),
    };
    let get = |name: &str| -> Result<&Value, String> {
        attrs
            .get(name)
            .ok_or_else(|| format!("AttributeError: 'Result' object has no attribute '{name}'"))
    };
    let mut head = format!(
        "depot {}  manifest {}",
        py_str(get("depot")?),
        py_str(get("manifest")?)
    );
    let source = get("source")?;
    if truthy(source) {
        head.push_str(&format!("  from {}", py_str(source)));
    }
    stdout.push('\n');
    stdout.push_str(&head);
    stdout.push('\n');
    let why = get("why")?;
    if truthy(why) {
        stdout.push_str(&format!("  {}\n", py_str(why)));
        return Ok(());
    }
    let total = as_int(get("total")?).ok_or("TypeError: unsupported operand")?;
    let present = as_int(get("present")?).ok_or("TypeError: unsupported operand")?;
    let correct = as_int(get("correct")?).ok_or("TypeError: unsupported operand")?;
    let bytes = as_int(get("bytes")?).ok_or("TypeError: unsupported operand")?;
    stdout.push_str(&format!("  files    : {total}\n"));
    stdout.push_str(&format!("  present  : {present}/{total}\n"));
    stdout.push_str(&format!("  verified : {correct}/{total}\n"));
    stdout.push_str(&format!("  bytes    : {}\n", format_int_with_commas(bytes)));
    let wrong = get("wrong")?;
    let missing = get("missing")?;
    for (label, rows) in [("wrong", wrong), ("missing", missing)] {
        let Some(items) = rows.as_array() else {
            continue;
        };
        if items.is_empty() {
            continue;
        }
        stdout.push_str(&format!("  {label}:\n"));
        for row in items.iter().take(MAX_LISTED as usize) {
            let pair: Vec<&Value> = match row {
                Value::Array(a) => a.iter().collect(),
                Value::Object(o) => match o.get("$tuple").and_then(Value::as_array) {
                    Some(a) => a.iter().collect(),
                    None if o.contains_key("$int") => {
                        return Err("TypeError: cannot unpack non-iterable int object".into());
                    }
                    None => return Err("ValueError: not enough values to unpack".into()),
                },
                Value::String(_) => return Err("ValueError: not enough values to unpack".into()),
                _ => return Err("TypeError: cannot unpack non-iterable".into()),
            };
            if pair.len() != 2 {
                return Err("ValueError: wrong number of values to unpack".into());
            }
            let name = py_str(pair[0]);
            let size = match pair[1] {
                Value::Bool(b) => i128::from(*b),
                Value::Number(n) => {
                    if my_fits_i128(n) {
                        as_int(pair[1]).unwrap_or(0)
                    } else {
                        return Err("ValueError: Cannot specify ',' with 'f'".into());
                    }
                }
                Value::Object(o) if o.contains_key("$int") => as_int(pair[1]).unwrap_or(0),
                Value::String(_) => return Err("ValueError: Cannot specify ',' with 's'".into()),
                _ => return Err("TypeError: unsupported format string".into()),
            };
            stdout.push_str(&format!(
                "    {:>14}  {}\n",
                format_int_with_commas(size),
                name
            ));
        }
        if items.len() > MAX_LISTED as usize {
            stdout.push_str(&format!(
                "    ... and {} more\n",
                items.len() - MAX_LISTED as usize
            ));
        }
    }
    let ok = truthy(get("total")?) && present == total && !truthy(wrong) && !truthy(missing);
    stdout.push_str("  ");
    stdout.push_str(if ok {
        "matches the manifest"
    } else {
        "DOES NOT MATCH"
    });
    stdout.push('\n');
    Ok(())
}
fn from_package_result(
    dest: &std::path::Path,
    spec: &str,
    appid: i64,
    stdout: &mut String,
) -> Result<Vec<Value>, String> {
    let source_display = crate::support::py_expanduser(spec).unwrap_or_else(|_| spec.to_string());
    let fail = |why: String| {
        Ok(vec![make_result(
            json!(0),
            json!(0),
            0,
            0,
            0,
            0,
            &why,
            "",
            &[],
            &[],
        )])
    };
    let Some(mut package) = local_fetch(&source_display, appid) else {
        return fail(format!("{source_display} is not a usable package"));
    };
    let result = (|| -> Result<Vec<Value>, String> {
        for note in &package.notes {
            stdout.push_str(&format!("note: {note}\n"));
        }
        let sidecars = package.depot_manifests();
        if sidecars.is_empty() {
            return fail(format!(
                "{source_display} ships no .manifest sidecar to check against"
            ));
        }
        let keys = lua_keys(&lua_text_of(&package.lua), package.appid);
        let mut results = Vec::new();
        for (depot, manifest_id) in &sidecars {
            let path = package.manifests.get(depot).cloned().unwrap_or_default();
            let name = path_name(&path);
            let raw = match std::fs::read(&path) {
                Ok(raw) => raw,
                Err(_) => {
                    let why = format!("could not read {name}: [Errno 13] Permission denied");
                    results.push(make_result(
                        json!(depot),
                        int_value(*manifest_id),
                        0,
                        0,
                        0,
                        0,
                        &why,
                        "",
                        &[],
                        &[],
                    ));
                    continue;
                }
            };
            let key_hex = keys.get(depot).cloned().unwrap_or_default();
            results.push(check_depot_impl(
                dest,
                json!(depot),
                int_value(*manifest_id),
                &raw,
                &key_hex,
                &name,
            )?);
        }
        Ok(results)
    })();
    package.release();
    result
}
/// Port of `from_package` (`verify_depot.py:129`).
pub fn from_package(
    dest: std::path::PathBuf,
    spec: String,
    appid: i64,
    stdout: &mut String,
) -> Result<Vec<Value>, String> {
    from_package_result(&dest, &spec, appid, stdout)
}
/// Port of `from_fixture` (`verify_depot.py:172`).
pub fn from_fixture(dest: std::path::PathBuf) -> Result<Vec<Value>, String> {
    let raw = match crate::support::fixture_bytes() {
        Ok(raw) => raw,
        Err(exc) => {
            let why = format!("could not read real_658621.manifest: {exc}");
            return Ok(vec![make_result(
                json!(FIXTURE_DEPOT),
                json!(FIXTURE_MANIFEST),
                0,
                0,
                0,
                0,
                &why,
                "",
                &[],
                &[],
            )]);
        }
    };
    Ok(vec![check_depot_impl(
        &dest,
        json!(FIXTURE_DEPOT),
        json!(FIXTURE_MANIFEST),
        &raw,
        "",
        "real_658621.manifest",
    )?])
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn checks() {
        assert_eq!(format_int_with_commas(1234567), "1,234,567");
        assert!(truthy(&json!({"$int": "5"})));
        let (entries, why) = parse_manifest(b"", "").unwrap();
        assert!(entries.is_empty());
        assert_eq!(why, "no manifest bytes");
    }
}
