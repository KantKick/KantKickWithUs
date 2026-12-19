use std::env;
use std::path::PathBuf;

fn main() {
    let exe = env::current_exe().unwrap_or_else(|_| PathBuf::from("Steamless.CLI.exe"));
    let dir = exe
        .parent()
        .and_then(|p| p.file_name())
        .map(|n| n.to_string_lossy().to_string())
        .unwrap_or_default();
    if dir.contains("quiet") {
        std::process::exit(1);
    }
    if dir.contains("err") {
        eprintln!("boom");
        std::process::exit(1);
    }
    println!("Steamless.CLI fixture banner");
    std::process::exit(1);
}
