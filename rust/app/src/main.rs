mod cli;
mod help_text;
mod original;
mod units;
mod web;

use std::ffi::OsString;
use std::process::ExitCode;

const LINE_END: &str = if cfg!(windows) { "\r\n" } else { "\n" };
const TUI_GONE: &str = "the terminal UI was removed; use `zaku web` for the browser UI";

fn out_text(text: &str) {
    use std::io::Write;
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

/// Help, version and the bare invocation, answered without the original.
///
/// Anything else -- including extra flags or unknown commands -- returns
/// `None` so the normal parser and fallback handle it.
fn early(argv: &[OsString]) -> Option<ExitCode> {
    let args: Vec<String> = argv
        .iter()
        .map(|arg| arg.to_string_lossy().into_owned())
        .collect();
    match args.as_slice() {
        [] => {
            out_text(help_text::TOP);
            Some(ExitCode::from(2))
        }
        [flag] if flag == "--help" || flag == "-h" => {
            out_text(help_text::TOP);
            Some(ExitCode::SUCCESS)
        }
        [flag] if flag == "--version" => {
            out_text("zaku 0.1.0");
            Some(ExitCode::SUCCESS)
        }
        [command, flag] if flag == "--help" || flag == "-h" => {
            let text = help_text::subcommand(command)?;
            out_text(text);
            Some(ExitCode::SUCCESS)
        }
        _ => None,
    }
}

fn main() -> ExitCode {
    original::report_fallbacks();
    let argv: Vec<OsString> = std::env::args_os().collect();
    let mode_old = std::env::var_os("RUST_ANYTHING_MODE").is_some_and(|mode| mode == "old");
    // `zaku web` carries its own flags (--host, --port, --token, --out,
    // --max-running), which the front-door parser leaves to the command itself.
    if !mode_old && argv.get(1).is_some_and(|arg| arg == "web") {
        return web::main(&argv[2..]);
    }
    if !mode_old
        && let Some(code) = early(&argv[1..])
    {
        return code;
    }
    // The terminal UI is not ported: `tui` is a refusal stub that keeps the
    // recorded `--help` text (handled above) and exits 2 for every run.
    if !mode_old && argv.get(1).is_some_and(|arg| arg == "tui") {
        use std::io::Write;
        let mut err = std::io::stderr().lock();
        let _ = err.write_all(TUI_GONE.as_bytes());
        let _ = err.write_all(LINE_END.as_bytes());
        let _ = err.flush();
        return ExitCode::from(2);
    }
    if !mode_old
        && let Ok(matches) = cli::command().try_get_matches_from(&argv)
    {
        let (command, sub) = matches.subcommand().unwrap_or((cli::ROOT, &matches));
        if let Some(code) = units::dispatch(command, sub) {
            return code;
        }
    }
    original::run(&argv[1..])
}
