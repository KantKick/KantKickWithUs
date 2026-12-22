//! Glue for `zaku autopatch`: the small patcher.
//!
//! Local argument refusals (no game directory, RUNE flags without the delegating
//! patcher, unknown backend, one-zip rule) answer natively; the patching itself
//! still falls back to the original.

use std::ffi::OsString;
use std::process::ExitCode;

use clap::ArgMatches;

use super::common::{banner, error, fallback, warn};

const VALUE_FLAGS: [&str; 11] = [
    "--appid",
    "--patcher",
    "--zakuro-dir",
    "--backend",
    "--rune-profile",
    "--rune-drm",
    "--rune-mode",
    "--max-running",
    "--to-zip",
    "--gbe-dir",
    "--engine-dir",
];

const BOOL_FLAGS: [&str; 6] = [
    "--force-interfaces",
    "--restore",
    "--force",
    "--dry-run",
    "--quiet",
    "--json",
];

#[allow(dead_code)]
fn wired() {
    let _ = autopatch_rs::port::many;
    let _ = autopatch_rs::port::summarise;
}

pub fn run(_command: &str, matches: &ArgMatches) -> ExitCode {
    let mut quiet = false;
    let mut games = 0usize;
    let mut patcher = "zaku".to_string();
    let mut backend = String::new();
    let mut rune_profile = String::new();
    let mut rune_drm = String::new();
    let mut rune_mode = String::new();
    let mut to_zip = String::new();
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
            "--patcher" => match take("--patcher") {
                Some(value) if !value.is_empty() => patcher = value,
                Some(_) => {}
                None => return fallback(),
            },
            "--backend" => match take("--backend") {
                Some(value) => backend = value,
                None => return fallback(),
            },
            "--rune-profile" => match take("--rune-profile") {
                Some(value) => rune_profile = value,
                None => return fallback(),
            },
            "--rune-drm" => match take("--rune-drm") {
                Some(value) => rune_drm = value,
                None => return fallback(),
            },
            "--rune-mode" => match take("--rune-mode") {
                Some(value) => rune_mode = value,
                None => return fallback(),
            },
            "--to-zip" => match take("--to-zip") {
                Some(value) => to_zip = value,
                None => return fallback(),
            },
            other if other.starts_with("--patcher=") => {
                let value = other["--patcher=".len()..].to_string();
                if !value.is_empty() {
                    patcher = value;
                }
            }
            other if other.starts_with("--backend=") => {
                backend = other["--backend=".len()..].to_string();
            }
            other if other.starts_with("--rune-profile=") => {
                rune_profile = other["--rune-profile=".len()..].to_string();
            }
            other if other.starts_with("--rune-drm=") => {
                rune_drm = other["--rune-drm=".len()..].to_string();
            }
            other if other.starts_with("--rune-mode=") => {
                rune_mode = other["--rune-mode=".len()..].to_string();
            }
            other if other.starts_with("--to-zip=") => {
                to_zip = other["--to-zip=".len()..].to_string();
            }
            other if BOOL_FLAGS.contains(&other) => {}
            other if VALUE_FLAGS.contains(&other) => {
                if take(other).is_none() {
                    return fallback();
                }
            }
            other
                if VALUE_FLAGS
                    .iter()
                    .any(|flag| other.starts_with(&format!("{flag}="))) => {}
            "-h" | "--help" => return fallback(),
            other if other.starts_with('-') => return fallback(),
            _ => games += 1,
        }
    }

    banner(quiet);
    if games == 0 {
        error(
            "no game directory given: pass one as an argument, or --list FILE, or --all-under DIR",
        );
        return ExitCode::from(1);
    }

    let mut used: Vec<&str> = Vec::new();
    if !backend.is_empty() {
        used.push("--backend");
    }
    if !rune_profile.is_empty() {
        used.push("--rune-profile");
    }
    if !rune_drm.is_empty() {
        used.push("--rune-drm");
    }
    if !rune_mode.is_empty() {
        used.push("--rune-mode");
    }
    if !used.is_empty() && patcher != "zakuro-tool" {
        warn(&format!(
            "{} only applies to --patcher zakuro-tool; the default patcher is gbe_fork and has no RUNE equivalent. Nothing was written. Use: --patcher zakuro-tool --backend rune",
            used.join(", ")
        ));
        return ExitCode::from(2);
    }
    if !backend.is_empty() && backend != "rune" {
        warn(&format!("unknown backend '{backend}'"));
        return ExitCode::from(2);
    }
    if !to_zip.trim().is_empty() && games > 1 {
        warn(&format!(
            "--to-zip names one file, so it takes one game directory; {games} were given. Run it once per game."
        ));
        return ExitCode::from(2);
    }
    fallback()
}
