//! Glue for `zaku depots`: fetch specific depot manifests with DepotDownloader.
//!
//! The missing-lua refusal answers natively; the app-info and download paths
//! fall back to the original for now.

use std::ffi::OsString;
use std::path::Path;
use std::process::ExitCode;

use clap::ArgMatches;

use super::common::{
    banner, error, expand_user, fallback, norm_path, note, out_text, py_json, warn,
};
use serde_json::Value;

#[allow(dead_code)]
fn wired() {
    let _ = depotdownloader_rs::port::build_plan;
    let _ = depotdownloader_rs::port::download;
}

fn run_tools(matches: &ArgMatches) -> ExitCode {
    let mut want_json = false;
    let mut quiet = false;
    let mut action = "status".to_string();
    let mut iter = matches
        .get_many::<OsString>("args")
        .into_iter()
        .flatten()
        .peekable();
    while let Some(arg) = iter.next() {
        let text = arg.to_string_lossy().to_string();
        let mut take = |flag: &str| -> Option<String> {
            if let Some(rest) = text.strip_prefix(&format!("{flag}=")) {
                return Some(rest.to_string());
            }
            iter.next().map(|v| v.to_string_lossy().to_string())
        };
        match text.as_str() {
            "--json" => want_json = true,
            "--quiet" => quiet = true,
            "--force" | "--no-steamcmd" | "--no-depotdownloader" => {}
            "--max-running" => {
                if take("--max-running").is_none() {
                    return fallback();
                }
            }
            other if other.starts_with("--max-running=") => {}
            "-h" | "--help" => return fallback(),
            other if other.starts_with('-') => return fallback(),
            other => {
                if !matches!(other, "status" | "install" | "manifest") {
                    return fallback();
                }
                action = other.to_string();
            }
        }
    }
    if action != "status" {
        return fallback();
    }
    banner(quiet);
    note(quiet, "checking");
    let st = depotdownloader_rs::port::status("", false);
    let platform = format!(
        "{} {} ({})",
        std::env::consts::OS,
        std::env::consts::ARCH,
        std::env::consts::ARCH
    );
    note(quiet, &format!("platform   {platform}"));
    note(quiet, "python     (native rust port)");
    let steamcmd = if st.steamcmd.is_empty() {
        "missing".to_string()
    } else if st.steamcmd_ready {
        format!("ready  ({})", st.steamcmd)
    } else {
        format!("present  ({})", st.steamcmd)
    };
    note(quiet, &format!("steamcmd   {steamcmd}"));
    let depotdl = if st.depotdownloader.is_empty() {
        "missing".to_string()
    } else {
        st.depotdownloader.clone()
    };
    note(quiet, &format!("depotdl    {depotdl}"));
    let dotnet = if st.dotnet.is_empty() {
        "missing".to_string()
    } else {
        st.dotnet.clone()
    };
    note(quiet, &format!("dotnet     {dotnet}"));
    for problem in &st.problems {
        warn(problem);
    }
    if want_json {
        let doc = st.to_dict();
        let mut text = String::new();
        py_json(
            &Value::Object(doc.as_object().cloned().unwrap_or_default()),
            2,
            0,
            &mut text,
        );
        out_text(&text);
    }
    if st.problems.is_empty() {
        ExitCode::SUCCESS
    } else {
        ExitCode::from(1)
    }
}

pub fn run(command: &str, matches: &ArgMatches) -> ExitCode {
    if command == "tools" {
        return run_tools(matches);
    }
    let mut quiet = false;
    let mut source: Option<String> = None;
    let mut iter = matches
        .get_many::<OsString>("args")
        .into_iter()
        .flatten()
        .peekable();
    while let Some(arg) = iter.next() {
        let text = arg.to_string_lossy().to_string();
        let mut take = |flag: &str| -> Option<String> {
            if let Some(rest) = text.strip_prefix(&format!("{flag}=")) {
                return Some(rest.to_string());
            }
            iter.next().map(|v| v.to_string_lossy().to_string())
        };
        match text.as_str() {
            "--quiet" => quiet = true,
            "--source" => match take("--source") {
                Some(value) => source = Some(value),
                None => return fallback(),
            },
            other if other.starts_with("--source=") => {
                source = Some(other["--source=".len()..].to_string());
            }
            _ => {}
        }
    }
    let Some(raw) = source else {
        return fallback();
    };
    let expanded = expand_user(&raw);
    let display = norm_path(&expanded);
    banner(quiet);
    note(quiet, "reading the lua");
    if !Path::new(&expanded).is_file() {
        error(&format!("no such file: {display}"));
        return ExitCode::from(1);
    }
    fallback()
}
