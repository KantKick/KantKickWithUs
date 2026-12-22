//! Glue for `zaku depots`: fetch specific depot manifests with DepotDownloader.
//!
//! The missing-lua refusal answers natively; the app-info and download paths
//! fall back to the original for now.

use std::ffi::OsString;
use std::path::Path;
use std::process::ExitCode;

use clap::ArgMatches;

use super::common::{banner, error, expand_user, fallback, norm_path, note};

#[allow(dead_code)]
fn wired() {
    let _ = depotdownloader_rs::port::build_plan;
    let _ = depotdownloader_rs::port::download;
}

pub fn run(_command: &str, matches: &ArgMatches) -> ExitCode {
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
