use std::env;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::exit;

fn fixtures_dir() -> PathBuf {
    let exe = env::current_exe().expect("current_exe");
    exe.parent()
        .and_then(Path::parent)
        .expect("fixtures dir")
        .to_path_buf()
}

fn arg_after_space(args: &[String], prefix: &str) -> Option<String> {
    let lower = prefix.to_ascii_lowercase();
    for (i, arg) in args.iter().enumerate() {
        if arg.to_ascii_lowercase().starts_with(&lower) {
            let rest = &arg[prefix.len()..];
            if !rest.is_empty() {
                return Some(rest.trim_matches('"').to_string());
            }
            if let Some(next) = args.get(i + 1) {
                return Some(next.trim_matches('"').to_string());
            }
        }
    }
    None
}

fn arch_from_cwd() -> String {
    let cwd = env::current_dir().unwrap_or_default();
    if let Ok(entries) = fs::read_dir(&cwd) {
        for entry in entries.flatten() {
            let name = entry.file_name().to_string_lossy().to_ascii_lowercase();
            if name.starts_with("build-") && name.ends_with(".cmd") {
                if name.contains("x64") {
                    return "x64".to_string();
                }
                if name.contains("x86") {
                    return "x86".to_string();
                }
            }
        }
    }
    "x86".to_string()
}

fn main() {
    let exe = env::current_exe().expect("current_exe");
    let stem = exe
        .file_stem()
        .map(|s| s.to_string_lossy().to_ascii_lowercase())
        .unwrap_or_default();
    let args: Vec<String> = env::args().skip(1).collect();

    if stem == "vswhere" {
        let bat = fixtures_dir().join("vcvarsall.bat");
        println!("{}", bat.display());
        exit(0);
    }

    if stem == "cl" {
        let arch = arch_from_cwd();
        if arch == "x64" {
            eprintln!("fake-cl: refusing {arch}");
            exit(3);
        }
        if let Some(obj) = arg_after_space(&args, "/fo") {
            if let Some(parent) = Path::new(&obj).parent() {
                let _ = fs::create_dir_all(parent);
            }
            fs::write(&obj, b"FAKE-OBJ\r\n").expect("write obj");
        }
        exit(0);
    }

    if stem == "link" {
        let arch = arch_from_cwd();
        if let Some(out) = arg_after_space(&args, "/out:") {
            if let Some(parent) = Path::new(&out).parent() {
                let _ = fs::create_dir_all(parent);
            }
            let source = fixtures_dir()
                .join("dlls")
                .join(format!("coldloader-{arch}.dll"));
            fs::copy(&source, &out).expect("copy fixture dll");
        }
        if let Some(lib) = arg_after_space(&args, "/implib:") {
            if let Some(parent) = Path::new(&lib).parent() {
                let _ = fs::create_dir_all(parent);
            }
            let _ = fs::write(&lib, b"FAKE-LIB\r\n");
        }
        exit(0);
    }

    eprintln!("unknown stub name: {stem}");
    exit(2);
}
