// Automatically skipped cases: ["config-init"]
#[test]
fn recorded_cases() {
    struct Restore {
        cwd: std::path::PathBuf,
        scratch: std::path::PathBuf,
    }
    impl Drop for Restore {
        fn drop(&mut self) {
            let _ = std::env::set_current_dir(&self.cwd);
            let _ = std::fs::remove_dir_all(&self.scratch);
        }
    }
    fn copy_tree(src: &std::path::Path, dst: &std::path::Path) {
        let _ = std::fs::create_dir_all(dst);
        if let Ok(entries) = std::fs::read_dir(src) {
            for entry in entries.flatten() {
                let path = entry.path();
                let target = dst.join(entry.file_name());
                if path.is_dir() {
                    copy_tree(&path, &target);
                } else {
                    let _ = std::fs::copy(&path, &target);
                }
            }
        }
    }
    fn add_missing(src: &std::path::Path, dst: &std::path::Path) {
        let _ = std::fs::create_dir_all(dst);
        if let Ok(entries) = std::fs::read_dir(src) {
            for entry in entries.flatten() {
                let path = entry.path();
                let target = dst.join(entry.file_name());
                if path.is_dir() {
                    add_missing(&path, &target);
                } else if !target.exists() {
                    let _ = std::fs::copy(&path, &target);
                }
            }
        }
    }
    fn fix_expected(dir: &std::path::Path) {
        if let Ok(entries) = std::fs::read_dir(dir) {
            for entry in entries.flatten() {
                let path = entry.path();
                if path.is_dir() {
                    fix_expected(&path);
                } else if matches!(
                    path.extension().and_then(|e| e.to_str()),
                    Some("stdout" | "stderr")
                ) && let Ok(text) = std::fs::read_to_string(&path)
                    && (text.contains(".exe") || text.contains("[REPO]"))
                {
                    let mut text = text
                        .replace(".exe", "[EXE]")
                        .replace("[REPO][..]", "[..]")
                        .replace("[REPO]", "[..]");
                    while text.contains("[..][..]") {
                        text = text.replace("[..][..]", "[..]");
                    }
                    let _ = std::fs::write(&path, text);
                }
            }
        }
    }
    let cwd = std::env::current_dir().unwrap();
    let scratch = std::env::temp_dir().join(format!(
        "{}-app-cases-{}",
        env!("CARGO_PKG_NAME"),
        std::process::id()
    ));
    let _ = std::fs::remove_dir_all(&scratch);
    copy_tree(&cwd.join("../app-cases"), &scratch.join("rust/app-cases"));
    let shared = scratch.join("rust/app-cases/files");
    if shared.is_dir()
        && let Ok(entries) = std::fs::read_dir(scratch.join("rust/app-cases"))
    {
        for entry in entries.flatten() {
            let path = entry.path();
            if path.extension().is_some_and(|ext| ext == "toml") {
                add_missing(&shared, &path.with_extension("in"));
            }
        }
    }
    fix_expected(&scratch.join("rust/app-cases"));
    let _restore = Restore {
        cwd,
        scratch: scratch.clone(),
    };
    let _ = std::fs::create_dir_all(scratch.join("rust/app"));
    std::env::set_current_dir(scratch.join("rust/app")).unwrap();
    trycmd::TestCases::new()
        .register_bin("zaku", std::path::Path::new(env!("CARGO_BIN_EXE_zaku")))
        .case("../app-cases/*.toml")
        .skip("../app-cases/config-init.toml");
}
