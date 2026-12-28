mod cli;
mod engine;
mod help_text;
mod units;
mod web;

use std::ffi::OsString;
use std::io::Write;
use std::process::ExitCode;

const LINE_END: &str = if cfg!(windows) { "\r\n" } else { "\n" };
const TUI_GONE: &str = "the terminal UI was removed; use `zaku web` for the browser UI";
const FALLBACK_LOG: &str = "RUST_ANYTHING_FALLBACK_LOG";
const COMMANDS: [&str; 35] = [
    "info",
    "search",
    "probe",
    "owned",
    "harvest",
    "licenses",
    "depots",
    "app",
    "verify",
    "batch",
    "describe",
    "luatools",
    "get",
    "getraw",
    "plan",
    "auto",
    "provider",
    "entitlement",
    "fixes",
    "auth",
    "fixapply",
    "onlinefix",
    "csrin",
    "download",
    "tools",
    "library",
    "config",
    "upload",
    "archive",
    "web",
    "tui",
    "scan",
    "fix",
    "crack",
    "autopatch",
];

fn out_text(text: &str) {
    let mut out = std::io::stdout().lock();
    let body = if cfg!(windows) {
        text.replace('\n', "\r\n")
    } else {
        text.to_string()
    };
    let _ = out.write_all(body.as_bytes());
    if !body.ends_with(LINE_END) {
        let _ = out.write_all(LINE_END.as_bytes());
    }
    let _ = out.flush();
}

/// Tells `rust-anything app replay` this build counts its fallbacks, even when it makes none.
fn report_fallbacks() {
    if let Some(path) = std::env::var_os(FALLBACK_LOG) {
        let _ = std::fs::OpenOptions::new()
            .create(true)
            .append(true)
            .open(path);
    }
}

fn root_error_line(text: &str) {
    let mut out = std::io::stderr().lock();
    let body = text.replace("\r\n", "\n").replace('\n', LINE_END);
    let _ = out.write_all(body.as_bytes());
    let _ = out.write_all(LINE_END.as_bytes());
    let _ = out.flush();
}

fn root_top_usage() -> &'static str {
    help_text::TOP
        .split("\n\n")
        .next()
        .unwrap_or(help_text::TOP)
        .trim_end()
}

fn py_repr_text(text: &str) -> String {
    let quote = if text.contains('\'') && !text.contains('"') {
        '"'
    } else {
        '\''
    };
    let mut out = String::new();
    out.push(quote);
    for ch in text.chars() {
        match ch {
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if c == quote => {
                out.push('\\');
                out.push(c);
            }
            c => out.push(c),
        }
    }
    out.push(quote);
    out
}

fn root_error(message: &str) -> ExitCode {
    root_error_line(&format!("{}\nzaku: error: {message}", root_top_usage()));
    ExitCode::from(2)
}

fn root_unrecognized(tokens: &[String]) -> ExitCode {
    root_error(&format!("unrecognized arguments: {}", tokens.join(" ")))
}

fn invalid_command(command: &str) -> ExitCode {
    root_error(&format!(
        "argument COMMAND: invalid choice: {} (choose from {})",
        py_repr_text(command),
        COMMANDS.join(", ")
    ))
}

/// `load_config` errors before any command runs: a missing, unreadable or invalid config file
/// stops the run. The file's defaults are read on the original route only; commands here use
/// their flags, the platform config home and the environment.
fn check_config(tokens: &[String]) -> Result<Vec<String>, ExitCode> {
    let mut rest: Vec<String> = Vec::new();
    let mut path: Option<String> = None;
    let mut index = 0;
    while index < tokens.len() {
        let token = &tokens[index];
        if token == "--config" {
            let Some(value) = tokens.get(index + 1) else {
                return Err(root_error("argument --config: expected one argument"));
            };
            path = Some(value.clone());
            index += 2;
            continue;
        }
        if let Some(value) = token.strip_prefix("--config=") {
            path = Some(value.to_string());
            index += 1;
            continue;
        }
        rest.push(token.clone());
        index += 1;
    }
    let Some(path) = path else {
        return Ok(rest);
    };
    match std::fs::read_to_string(&path) {
        Err(error) => {
            let errno = error.raw_os_error().unwrap_or(0);
            let message = match errno {
                2 => "No such file or directory".to_string(),
                13 => "Permission denied".to_string(),
                21 => "Is a directory".to_string(),
                _ => error.to_string(),
            };
            root_error_line(&format!(
                "cannot read config {path}: [Errno {errno}] {message}: {}",
                py_repr_text(&path)
            ));
            Err(ExitCode::from(1))
        }
        Ok(text) => match serde_json::from_str::<serde_json::Value>(&text) {
            Err(error) => {
                root_error_line(&format!("{path} is not valid JSON: {error}"));
                Err(ExitCode::from(1))
            }
            Ok(serde_json::Value::Object(_)) => Ok(rest),
            Ok(other) => {
                let kind = match other {
                    serde_json::Value::Array(_) => "list",
                    serde_json::Value::String(_) => "str",
                    serde_json::Value::Bool(_) => "bool",
                    serde_json::Value::Number(_) => {
                        if other.is_i64() || other.is_u64() {
                            "int"
                        } else {
                            "float"
                        }
                    }
                    _ => "NoneType",
                };
                root_error_line(&format!("{path} must hold a JSON object, not {kind}"));
                Err(ExitCode::from(1))
            }
        },
    }
}

/// Help, version and the bare invocation, answered directly.
fn early(args: &[String]) -> Option<ExitCode> {
    match args.first().map(String::as_str) {
        None => {
            out_text(help_text::TOP);
            Some(ExitCode::from(2))
        }
        Some("--help") | Some("-h") => {
            out_text(help_text::TOP);
            Some(ExitCode::SUCCESS)
        }
        Some("--version") => {
            out_text("zaku 0.1.0");
            Some(ExitCode::SUCCESS)
        }
        Some(command) if args.len() == 2 && (args[1] == "--help" || args[1] == "-h") => {
            let text = help_text::subcommand(command)?;
            out_text(text);
            Some(ExitCode::SUCCESS)
        }
        _ => None,
    }
}

/// Root-level failures the subcommand parsers never see: an unknown command, an unknown option,
/// or missing values for the options only the root accepts.
fn root_failure(args: &[String]) -> ExitCode {
    let mut index = 0;
    while index < args.len() {
        let token = &args[index];
        if token == "-h" || token == "--help" {
            out_text(help_text::TOP);
            return ExitCode::SUCCESS;
        }
        if token == "--version" {
            out_text("zaku 0.1.0");
            return ExitCode::SUCCESS;
        }
        if token.starts_with('-') && token != "-" {
            index += 1;
            continue;
        }
        return if COMMANDS.contains(&token.as_str()) {
            root_unrecognized(&args[index..].iter().skip(1).cloned().collect::<Vec<_>>())
        } else {
            invalid_command(token)
        };
    }
    root_unrecognized(args)
}

fn main() -> ExitCode {
    report_fallbacks();
    let argv: Vec<OsString> = std::env::args_os().collect();
    let mode_old = std::env::var_os("RUST_ANYTHING_MODE").is_some_and(|mode| mode == "old");
    // `zaku web` carries its own flags (--host, --port, --token, --out,
    // --max-running), which the front-door parser leaves to the command itself.
    if !mode_old && argv.get(1).is_some_and(|arg| arg == "web") {
        return web::main(&argv[2..]);
    }
    let raw: Vec<String> = argv
        .iter()
        .skip(1)
        .map(|arg| arg.to_string_lossy().into_owned())
        .collect();
    let args = match check_config(&raw) {
        Ok(args) => args,
        Err(code) => return code,
    };
    if !mode_old && let Some(code) = early(&args) {
        return code;
    }
    // The terminal UI is not ported: `tui` is a refusal stub that keeps the
    // recorded `--help` text (handled above) and exits 2 for every run.
    if !mode_old && args.first().is_some_and(|arg| arg == "tui") {
        let mut err = std::io::stderr().lock();
        let _ = err.write_all(TUI_GONE.as_bytes());
        let _ = err.write_all(LINE_END.as_bytes());
        let _ = err.flush();
        return ExitCode::from(2);
    }
    if !mode_old {
        let cli_args: Vec<OsString> = std::iter::once("zaku".to_string())
            .chain(args.iter().cloned())
            .map(OsString::from)
            .collect();
        match cli::command().try_get_matches_from(&cli_args) {
            Ok(matches) => {
                let (command, sub) = matches.subcommand().unwrap_or((cli::ROOT, &matches));
                if command == cli::ROOT {
                    return root_failure(&args);
                }
                if let Some(code) = units::dispatch(command, sub) {
                    return code;
                }
                return root_failure(&args);
            }
            Err(_) => return root_failure(&args),
        }
    }
    root_failure(&args)
}
