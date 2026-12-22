//! Glue for `zaku probe`: which app is this folder?

use std::ffi::OsString;
use std::process::ExitCode;

use clap::ArgMatches;
use serde_json::Value;

use super::common::{banner, note, out_text, py_json, rule, warn};

pub fn run(_command: &str, matches: &ArgMatches) -> ExitCode {
    let mut folder = String::new();
    let mut want_json = false;
    let mut quiet = false;

    let iter = matches.get_many::<OsString>("args").into_iter().flatten();
    for arg in iter {
        let text = arg.to_string_lossy();
        match text.as_ref() {
            "--json" => want_json = true,
            "--quiet" => quiet = true,
            "-h" | "--help" => return super::common::fallback(),
            other if other.starts_with('-') => return super::common::fallback(),
            other => {
                if !folder.is_empty() {
                    return super::common::fallback();
                }
                folder = other.to_string();
            }
        }
    }

    if folder.is_empty() {
        return super::common::fallback();
    }

    banner(quiet);
    rule(quiet, "probing");

    let found = match probe_rs::port::probe_folder(Value::String(folder.clone()), String::new()) {
        Ok(v) => v,
        Err(_) => return super::common::fallback(),
    };

    let attrs = found
        .get("attrs")
        .cloned()
        .unwrap_or(Value::Object(serde_json::Map::new()));
    let appid = attrs.get("appid").and_then(Value::as_i64).unwrap_or(0);
    let name = attrs
        .get("name")
        .and_then(Value::as_str)
        .unwrap_or("")
        .to_string();
    let sources: Vec<String> = attrs
        .get("sources")
        .and_then(Value::as_array)
        .map(|a| {
            a.iter()
                .filter_map(Value::as_str)
                .map(String::from)
                .collect()
        })
        .unwrap_or_default();
    let candidates_raw = attrs
        .get("candidates")
        .and_then(Value::as_array)
        .cloned()
        .unwrap_or_default();
    let mut candidates: Vec<(i64, String)> = Vec::new();
    for c in &candidates_raw {
        if let Some(arr) = c.get("$tuple").and_then(Value::as_array) {
            let a = arr.first().and_then(Value::as_i64).unwrap_or(0);
            let s = arr.get(1).and_then(Value::as_str).unwrap_or("").to_string();
            candidates.push((a, s));
        }
    }
    let distinct: std::collections::BTreeSet<i64> = candidates.iter().map(|(a, _)| *a).collect();
    let confident = sources.len() > 1 || sources.first().map(String::as_str) == Some("marker");
    let contested = distinct.len() > 1;

    if appid == 0 {
        warn(&format!(
            "no app id could be proved from {folder}. Steam's own record is the only reliable source here -- point at the folder Steam installed into, or pass the id yourself."
        ));
        if !candidates.is_empty() {
            for (a, s) in &candidates {
                note(quiet, &format!("  {a}  from {s}"));
            }
        }
        if want_json {
            let doc = build_doc(&attrs, &sources, &candidates_raw, confident, contested);
            let mut text = String::new();
            py_json(&doc, 2, 0, &mut text);
            out_text(&text);
        }
        return ExitCode::from(1);
    }

    note(
        quiet,
        &format!(
            "{appid}  {}",
            if name.is_empty() {
                "(no name found)".to_string()
            } else {
                name.clone()
            }
        ),
    );
    note(quiet, &format!("  from   {}", sources.join(", ")));
    if contested {
        let rest: Vec<String> = candidates
            .iter()
            .skip(1)
            .map(|(a, s)| format!("{a} ({s})"))
            .collect();
        warn(&format!("  other candidates: {}", rest.join(", ")));
    }
    if !confident {
        warn("  only one source; pass the id explicitly if this is wrong");
    }
    if want_json {
        let doc = build_doc(&attrs, &sources, &candidates_raw, confident, contested);
        let mut text = String::new();
        py_json(&doc, 2, 0, &mut text);
        out_text(&text);
    }
    ExitCode::SUCCESS
}

fn build_doc(
    attrs: &Value,
    sources: &[String],
    candidates_raw: &[Value],
    confident: bool,
    contested: bool,
) -> Value {
    let appid = attrs.get("appid").cloned().unwrap_or(Value::Null);
    let name = attrs
        .get("name")
        .cloned()
        .unwrap_or(Value::String(String::new()));
    let folder = attrs
        .get("folder")
        .cloned()
        .unwrap_or(Value::String(String::new()));
    let steamapps = attrs
        .get("steamapps")
        .cloned()
        .unwrap_or(Value::String(String::new()));
    let cand_list: Vec<Value> = candidates_raw
        .iter()
        .map(|c| {
            if let Some(arr) = c.get("$tuple").and_then(Value::as_array) {
                let a = arr.first().cloned().unwrap_or(Value::Null);
                let s = arr.get(1).cloned().unwrap_or(Value::String(String::new()));
                serde_json::json!({"appid": a, "source": s})
            } else {
                c.clone()
            }
        })
        .collect();
    serde_json::json!({
        "appid": appid,
        "name": name,
        "folder": folder,
        "sources": sources,
        "candidates": cand_list,
        "confident": confident,
        "contested": contested,
        "steamapps": steamapps
    })
}
