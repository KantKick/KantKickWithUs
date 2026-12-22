//! The Rust web front end for `zaku web`, replacing `zaku_webapp.py`.
//!
//! Axum on loopback, the static page embedded with `include_bytes!`, and the
//! same token, JSON shapes and headers the recorded HTTP cases expect.

pub mod data;
pub mod http;
pub mod jobs;
pub mod state;

use std::ffi::OsString;
use std::process::ExitCode;
use std::sync::Arc;

use axum::Router;

use data::DEFAULT_PORT;
use state::{Server, env_trimmed};

const HELP: &str = "usage: zaku web [-h] [--json] [--quiet] [--max-running MAX_RUNNING]
                [--host HOST] [--port PORT] [--token TOKEN] [--out OUT]

options:
  -h, --help            show this help message and exit
  --json                machine-readable result on stdout; everything else
                        stays on stderr
  --quiet               less output
  --max-running MAX_RUNNING
                        how many downloads at once (default: 2)
  --host HOST           address to bind (default: loopback only, which is the
                        only safe default for something that patches games)
  --port PORT           port to bind; 0 takes any free one (default: 8074)
  --token TOKEN         require this token on every request; $ZAKU_TOKEN
                        otherwise. Worth setting for anything but loopback
  --out OUT             where downloads started from this page should go.
                        Inherited rather than declared, and that is the whole
                        fix: `build_parser` applies a config file's defaults
                        to every parser it *builds*, and a subparser created
                        straight with `sub.add_parser` is not one of them --
                        only the top-level parser and every parent from
                        `shared()` are. A flag declared on the subparser alone
                        would therefore never see the config, so the server
                        would hand every job `~/zakuro-depots` while the
                        command line wrote to `C:/Games`, and nothing would
                        say so. `--max-running` rides in on the `out` parent,
                        and that is the cap the page's RHYTHM dial reads.
";

struct Options {
    host: String,
    port: u16,
    token: String,
    out: Option<String>,
    max_running: u32,
}

fn parse_args(args: &[OsString]) -> Result<Result<Options, ()>, String> {
    let mut host = "127.0.0.1".to_string();
    let mut port = DEFAULT_PORT;
    let mut token = env_trimmed("ZAKU_TOKEN");
    let mut out: Option<String> = None;
    let mut max_running = 0u32;
    let mut i = 0usize;
    while i < args.len() {
        let raw = args[i].to_string_lossy().into_owned();
        if raw == "--help" || raw == "-h" {
            return Ok(Err(()));
        }
        let (name, inline) = match raw.split_once('=') {
            Some((n, v)) => (n.to_string(), Some(v.to_string())),
            None => (raw.clone(), None),
        };
        let take_value = |i: &mut usize| -> Result<String, String> {
            if let Some(v) = inline.clone() {
                return Ok(v);
            }
            *i += 1;
            if *i >= args.len() {
                return Err(format!("argument {name}: expected one argument"));
            }
            Ok(args[*i].to_string_lossy().into_owned())
        };
        match name.as_str() {
            "--host" => host = take_value(&mut i)?,
            "--port" => {
                let v = take_value(&mut i)?;
                port = v
                    .parse::<u16>()
                    .map_err(|_| format!("argument --port: invalid int value: '{v}'"))?;
            }
            "--token" => token = take_value(&mut i)?,
            "--out" => out = Some(take_value(&mut i)?),
            "--max-running" => {
                let v = take_value(&mut i)?;
                max_running = v
                    .parse::<u32>()
                    .map_err(|_| format!("argument --max-running: invalid int value: '{v}'"))?;
            }
            "--json" | "--quiet" => {}
            other => return Err(format!("unrecognized arguments: {other}")),
        }
        i += 1;
    }
    Ok(Ok(Options {
        host,
        port,
        token,
        out,
        max_running,
    }))
}

/// Entry point for `zaku web ...`; argv holds everything after `web`.
pub fn main(args: &[OsString]) -> ExitCode {
    let options = match parse_args(args) {
        Ok(Ok(options)) => options,
        Ok(Err(())) => {
            use std::io::Write;
            let mut out = std::io::stdout().lock();
            if cfg!(windows) {
                let _ = out.write_all(HELP.replace('\n', "\r\n").as_bytes());
            } else {
                let _ = out.write_all(HELP.as_bytes());
            }
            let _ = out.flush();
            return ExitCode::SUCCESS;
        }
        Err(msg) => {
            eprintln!("zaku: error: {msg}");
            return ExitCode::from(2);
        }
    };
    let runtime = match tokio::runtime::Builder::new_multi_thread()
        .enable_all()
        .build()
    {
        Ok(rt) => rt,
        Err(err) => {
            eprintln!("zaku: could not start the server: {err}");
            return ExitCode::FAILURE;
        }
    };
    match runtime.block_on(serve(options)) {
        Ok(()) => ExitCode::SUCCESS,
        Err(err) => {
            eprintln!("zaku: could not start the server: {err}");
            ExitCode::FAILURE
        }
    }
}

async fn serve(options: Options) -> std::io::Result<()> {
    let max_running = if options.max_running == 0 {
        Server::default_max_running()
    } else {
        options.max_running
    };
    let server = Arc::new(Server::new(
        options.token.clone(),
        options.out.clone(),
        max_running,
    ));
    let addr = format!("{}:{}", options.host, options.port);
    let listener = tokio::net::TcpListener::bind(&addr).await?;
    let port = listener
        .local_addr()
        .map(|a| a.port())
        .unwrap_or(options.port);
    let app = Router::new()
        .fallback(http::handle)
        .with_state(server.clone());
    println!("zaku on http://{}:{}/", options.host, port);
    println!("  depots land in {}", server.root);
    if options.token.is_empty() {
        println!("  no token set, so anything that can reach this address can patch games");
    }
    if !matches!(options.host.as_str(), "127.0.0.1" | "localhost" | "::1") {
        println!(
            "  bound to {}, which is every interface -- set a token if this is not a machine only you can reach",
            options.host
        );
    }
    axum::serve(listener, app).await
}
