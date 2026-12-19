//! The Rust port of `zakurotool.py`.
//!
//! Replace each `unimplemented!` with the port of the source function. Return `Err` where
//! the source throws or raises: the caller gets an error there too. After changing a
//! signature, run `rust-anything refresh` to regenerate the bindings. `rust-anything diff` checks
//! behavior against what the source recorded.

#![forbid(unsafe_code)]

use std::fs;
use std::path::PathBuf;

/// Port of `launcher_in` (`zakurotool.py:151`).
///
/// The `.cmd` or `.exe` inside `folder`, or `None`. The fourth name is literally
/// `python -m autopatcher`, checked as a file name the same way the source does.
pub fn launcher_in(folder: PathBuf) -> Result<Option<PathBuf>, String> {
    for name in [
        "zakuro-tool.cmd",
        "zakuro-tool.exe",
        "run.cmd",
        "python -m autopatcher",
    ] {
        let item = folder.join(name);
        if item.is_file() {
            return Ok(Some(PathBuf::from(py_path(&item.to_string_lossy()))));
        }
    }
    Ok(None)
}

/// Port of `interpreter` (`zakurotool.py:199`).
///
/// A folder's own `.venv` first, then `py -3` on `PATH`, then `python` or
/// `python3` on `PATH`. `None` when none of them is there.
pub fn interpreter(folder: PathBuf) -> Result<Option<Vec<String>>, String> {
    let candidate = folder.join(".venv").join("Scripts").join("python.exe");
    if candidate.is_file() {
        return Ok(Some(vec![py_path(&candidate.to_string_lossy())]));
    }
    if let Some(launcher) = which("py") {
        return Ok(Some(vec![launcher, "-3".to_string()]));
    }
    if let Some(launcher) = which("python").or_else(|| which("python3")) {
        return Ok(Some(vec![launcher]));
    }
    Ok(None)
}

// ---------------------------------------------------------------------------
// `pathlib.Path` and `shutil.which` behaviour the two functions above lean on.
// ---------------------------------------------------------------------------

/// `str(Path(text))`: forward slashes become backslashes on Windows and `.`
/// segments collapse, as `pathlib` does.
pub fn py_path(text: &str) -> String {
    #[cfg(windows)]
    {
        win_path(text)
    }
    #[cfg(not(windows))]
    {
        posix_path(text)
    }
}

#[cfg(windows)]
#[rustfmt::skip]
fn win_path(text: &str) -> String {
    let text = text.replace('/', "\\");
    if text.is_empty() { return ".".into(); }
    let mut rest = text.as_str();
    let mut anchor = String::new();
    let mut rooted = false;
    if rest.starts_with("\\\\?\\") || rest.starts_with("\\\\.\\") { anchor = rest[..4].into(); rest = &rest[4..]; }
    else if let Some(after) = rest.strip_prefix("\\\\") {
        let mut parts = after.splitn(3, '\\');
        let server = parts.next().unwrap_or("");
        let share = parts.next().unwrap_or("");
        if !server.is_empty() && !share.is_empty() { anchor = format!("\\\\{server}\\{share}"); rest = parts.next().unwrap_or(""); rooted = true; }
        else { anchor = "\\\\".into(); rest = after; rooted = true; }
    }
    if anchor.is_empty() {
        let bytes = rest.as_bytes();
        if bytes.len() >= 2 && bytes[1] == b':' && bytes[0].is_ascii_alphabetic() { anchor = rest[..2].into(); rest = &rest[2..]; rooted = rest.starts_with('\\'); }
        else if rest.starts_with('\\') { rooted = true; }
    }
    let mut parts: Vec<&str> = Vec::new();
    for part in rest.split('\\') { match part { "" | "." => {} ".." => parts.push(".."), other => parts.push(other) } }
    let unc = anchor.starts_with("\\\\") && !anchor.starts_with("\\\\?\\") && !anchor.starts_with("\\\\.\\");
    let mut out = anchor;
    if rooted && !unc { out.push('\\'); }
    if unc && !parts.is_empty() { out.push('\\'); }
    out.push_str(&parts.join("\\"));
    if out.is_empty() { ".".into() } else { out }
}

#[cfg(not(windows))]
#[rustfmt::skip]
fn posix_path(text: &str) -> String {
    if text.is_empty() { return ".".into(); }
    let rooted = text.starts_with('/');
    let double = text.starts_with("//") && !text.starts_with("///");
    let mut parts: Vec<&str> = Vec::new();
    for part in text.split('/') { match part { "" | "." => {} ".." => parts.push(".."), other => parts.push(other) } }
    let mut out = String::new();
    if double { out.push('/'); }
    if rooted { out.push('/'); }
    out.push_str(&parts.join("/"));
    if out.is_empty() { "/".into() } else { out }
}

/// `shutil.which(name)`, which searches `PATH` for an executable of that name.
/// On Windows it tries `PATHEXT` suffixes, keeping the spelling of the suffix
/// it matched, which is why `py` comes back as `...\py.EXE`.
pub fn which(cmd: &str) -> Option<String> {
    let (dirname, base) = split_dirname(cmd);
    let mut path: Vec<String> = if !dirname.is_empty() {
        vec![dirname]
    } else {
        let raw = std::env::var("PATH").unwrap_or_default();
        if raw.is_empty() {
            return None;
        }
        raw.split(path_sep()).map(|s| s.to_string()).collect()
    };
    if path.is_empty() {
        return None;
    }

    let files: Vec<String> = if cfg!(windows) {
        let pathext_source = std::env::var("PATHEXT")
            .ok()
            .filter(|v| !v.is_empty())
            .unwrap_or_else(|| ".COM;.EXE;.BAT;.CMD".to_string());
        let pathext: Vec<String> = pathext_source
            .split(path_sep())
            .filter(|ext| !ext.is_empty())
            .map(|ext| ext.trim_end_matches('.').to_string())
            .collect();
        let mut files: Vec<String> = pathext.iter().map(|ext| format!("{base}{ext}")).collect();
        let upper = base.to_uppercase();
        if pathext
            .iter()
            .any(|ext| upper.ends_with(&ext.to_uppercase()))
        {
            files.insert(0, base.clone());
        }
        // `NeedCurrentDirectoryForExePath`: a bare name or one whose extension
        // is not in PATHEXT also looks in the current directory first.
        let needs_curdir = !pathext.iter().any(|ext| {
            format!(".{base}")
                .to_uppercase()
                .ends_with(&ext.to_uppercase())
                && base.to_uppercase().ends_with(&ext.to_uppercase())
        });
        if needs_curdir && !base.to_uppercase().ends_with(".EXE") {
            path.insert(0, ".".to_string());
        }
        files
    } else {
        vec![base.clone()]
    };

    let mut seen: Vec<String> = Vec::new();
    for dir in &path {
        let norm = if cfg!(windows) {
            dir.to_lowercase()
        } else {
            dir.clone()
        };
        if seen.contains(&norm) {
            continue;
        }
        seen.push(norm);
        for thefile in &files {
            let name = join_os(dir, thefile);
            if access_ok(&name) {
                return Some(name);
            }
        }
    }
    None
}

fn path_sep() -> char {
    if cfg!(windows) { ';' } else { ':' }
}

fn split_dirname(cmd: &str) -> (String, String) {
    let cut = if cfg!(windows) {
        cmd.rfind(['/', '\\'])
    } else {
        cmd.rfind('/')
    };
    match cut {
        Some(pos) => {
            let mut dir = cmd[..=pos].to_string();
            let base = cmd[pos + 1..].to_string();
            // os.path.split drops a trailing separator from the head except at root.
            if dir.len() > 1 && (dir.ends_with("\\\\") || dir.ends_with("//")) {
                // keep UNC/root prefixes intact; only trailing runs collapse
                let trimmed = dir.trim_end_matches(['/', '\\']);
                if trimmed.is_empty() {
                    dir = "/".to_string();
                } else if dir.starts_with("\\\\") && trimmed.len() <= 1 {
                    dir = "\\\\".to_string();
                } else {
                    dir = trimmed.to_string();
                }
            }
            (dir, base)
        }
        None => (String::new(), cmd.to_string()),
    }
}

fn join_os(dir: &str, file: &str) -> String {
    if cfg!(windows) {
        if file.starts_with(['\\', '/']) || (file.len() >= 2 && file.as_bytes()[1] == b':') {
            return file.to_string();
        }
        if dir.ends_with(['\\', '/']) {
            format!("{dir}{file}")
        } else if dir.is_empty() {
            file.to_string()
        } else {
            format!("{dir}\\{file}")
        }
    } else if file.starts_with('/') {
        file.to_string()
    } else if dir.ends_with('/') {
        format!("{dir}{file}")
    } else if dir.is_empty() {
        file.to_string()
    } else {
        format!("{dir}/{file}")
    }
}

/// `shutil._access_check`: exists, executable where that means something, and
/// not a directory.
fn access_ok(name: &str) -> bool {
    let Ok(meta) = fs::metadata(name) else {
        return false;
    };
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        meta.is_file() && meta.permissions().mode() & 0o111 != 0
    }
    #[cfg(not(unix))]
    {
        meta.is_file()
    }
}
