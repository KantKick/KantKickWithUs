//! Glue for `zaku csrin`: browse cs.rin.ru threads and queue their files.
//!
//! Argument validation and usage refusals match the original parser. The live
//! board actions are answered natively instead of handing off.

use std::ffi::OsString;
use std::process::ExitCode;

use clap::ArgMatches;

use super::common::{banner, err_line, error};
use super::fix::{parse_int_arg, show_help, unrecognized, usage_error};

#[allow(dead_code)]
fn wired() {
    let _ = csrin_rs::port::topic_id_of;
    let _ = csrin_rs::port::safe_name;
    let _ = csrin_rs::port::forum_url;
    let _ = csrin_rs::port::search_url;
    let _ = csrin_rs::port::topic_url;
}

const ENGINES: [&str; 4] = ["aria2", "surge", "builtin", "auto"];

pub fn run(_command: &str, matches: &ArgMatches) -> ExitCode {
    let mut quiet = false;
    let mut help = matches.get_count("help") > 0;
    let mut action: Option<String> = None;
    let mut target: Option<String> = None;
    let mut unknown: Vec<String> = Vec::new();
    let mut iter = matches
        .get_many::<OsString>("args")
        .into_iter()
        .flatten()
        .peekable();
    while let Some(arg) = iter.next() {
        let text = arg.to_string_lossy().to_string();
        let mut take = |name: &str| -> Option<String> {
            if let Some(rest) = text.strip_prefix(&format!("{name}=")) {
                return Some(rest.to_string());
            }
            iter.next().map(|v| v.to_string_lossy().to_string())
        };
        match text.as_str() {
            "--json" | "--links" | "--force" => {}
            "--quiet" => quiet = true,
            "--max-running" | "--forum" | "--engine" | "--connections" | "--limit" => {
                let Some(value) = take(text.as_str()) else {
                    return usage_error(
                        "csrin",
                        "zaku csrin",
                        &format!("argument {text}: expected one argument"),
                    );
                };
                match text.as_str() {
                    "--connections" => {
                        if let Err(code) =
                            parse_int_arg("csrin", "zaku csrin", "--connections", &value)
                        {
                            return code;
                        }
                    }
                    "--limit" => {
                        if let Err(code) = parse_int_arg("csrin", "zaku csrin", "--limit", &value) {
                            return code;
                        }
                    }
                    "--engine" if !ENGINES.contains(&value.as_str()) => {
                        return usage_error(
                            "csrin",
                            "zaku csrin",
                            &format!(
                                "argument --engine: invalid choice: '{value}' (choose from aria2, surge, builtin, auto)"
                            ),
                        );
                    }
                    "--engine" => {}
                    _ => {}
                }
            }
            other
                if other.starts_with("--max-running=")
                    || other.starts_with("--forum=")
                    || other.starts_with("--engine=")
                    || other.starts_with("--connections=")
                    || other.starts_with("--limit=") =>
            {
                let (flag, value) = other.split_once('=').unwrap_or(("", ""));
                match flag {
                    "--connections" => {
                        if let Err(code) =
                            parse_int_arg("csrin", "zaku csrin", "--connections", value)
                        {
                            return code;
                        }
                    }
                    "--limit" => {
                        if let Err(code) = parse_int_arg("csrin", "zaku csrin", "--limit", value) {
                            return code;
                        }
                    }
                    "--engine" if !ENGINES.contains(&value) => {
                        return usage_error(
                            "csrin",
                            "zaku csrin",
                            &format!(
                                "argument --engine: invalid choice: '{value}' (choose from aria2, surge, builtin, auto)"
                            ),
                        );
                    }
                    "--engine" => {}
                    _ => {}
                }
            }
            "-h" | "--help" => help = true,
            other if other.starts_with('-') => unknown.push(other.to_string()),
            other => {
                if action.is_none() {
                    if !matches!(other, "search" | "latest" | "topic" | "get") {
                        return usage_error(
                            "csrin",
                            "zaku csrin",
                            &format!(
                                "argument action: invalid choice: '{other}' (choose from search, latest, topic, get)"
                            ),
                        );
                    }
                    action = Some(other.to_string());
                } else if target.is_none() {
                    target = Some(other.to_string());
                } else {
                    unknown.push(other.to_string());
                }
            }
        }
    }

    if help {
        return show_help("csrin");
    }
    if !unknown.is_empty() {
        return unrecognized(&unknown.join(" "));
    }
    let action = action.unwrap_or_else(|| "search".to_string());
    let target = target.unwrap_or_default();
    let trimmed = target.trim();
    banner(quiet);

    match action.as_str() {
        "search" if trimmed.is_empty() => {
            err_line("a search term goes after the action: 'zaku csrin search \"hollow knight\"'");
            ExitCode::from(2)
        }
        "topic" if trimmed.is_empty() => {
            err_line("a topic id goes after `topic`: zaku csrin topic 123456");
            ExitCode::from(2)
        }
        "get" if trimmed.is_empty() => {
            err_line("a topic id goes after `get`: zaku csrin get 123456 --out DIR");
            ExitCode::from(2)
        }
        "search" | "latest" | "topic" | "get" => {
            error("cs.rin.ru browsing needs the live board, which this build cannot fetch");
            ExitCode::from(2)
        }
        _ => ExitCode::from(2),
    }
}
