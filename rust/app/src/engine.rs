//! The `FetchHost` adapter: connects `fetch-rs` orchestration to the ports in
//! the other crates. `getraw` runs through `run_depot` today; the package,
//! planner and key steps are wired as the provider, planner and keys ports land.

use std::collections::{BTreeMap, HashSet};
use std::path::Path;
use std::time::Instant;

use fetch_rs::port::{
    Census, DepotReport, DepotRequest, FetchHost, KeyView, Options, Outcome, PackageInfo, PlanView,
};
use serde_json::{Value, json};

/// The `Depot` shape `depotdownloader.download_depot` reads off its argument.
fn depot_value(depot_id: i64, manifest_id: i64, role: &str) -> Value {
    json!({
        "$object": "Depot",
        "attrs": {
            "depot_id": depot_id,
            "manifest_id": manifest_id,
            "name": role,
            "oslist": "",
            "branch": "",
            "index": 0,
            "language": "",
            "content_below_threshold": false,
        }
    })
}

/// `depotdownloader.STUCK_TIMEOUT` seconds, formatted as Python `:g` does.
const STUCK_TIMEOUT: &str = "120";

/// Port of `_tail_reason` (`fetch.py:1672`).
fn tail_reason(tail: &str) -> String {
    for line in tail.lines().rev() {
        let stripped = line.trim();
        if !stripped.is_empty() {
            return stripped.chars().take(200).collect();
        }
    }
    "the downloader exited non-zero with no message".to_string()
}

/// The manifest's own date out of `manifest_dates`' `$dict` pairs.
fn built_date(lines: &[String], manifest_id: i64) -> String {
    let Ok(value) = depotdownloader_rs::port::manifest_dates(lines.to_vec()) else {
        return String::new();
    };
    let Some(items) = value.get("$dict").and_then(Value::as_array) else {
        return String::new();
    };
    let wanted = manifest_id.to_string();
    for pair in items {
        let Some(item) = pair.as_array() else {
            continue;
        };
        if item.len() == 2
            && let Some(text) = item[1].as_str()
        {
            let key_matches = match &item[0] {
                Value::Number(n) => n.to_string() == wanted,
                Value::String(s) => s == &wanted,
                _ => false,
            };
            if key_matches {
                return text.to_string();
            }
        }
    }
    String::new()
}

fn value_text(path: &Path) -> Value {
    Value::String(path.to_string_lossy().into_owned())
}

fn int_of(value: &Value) -> i64 {
    match value {
        Value::Number(n) => n.as_i64().unwrap_or(0),
        Value::String(s) => s.parse::<i64>().unwrap_or(0),
        _ => 0,
    }
}

pub struct Host {
    /// Depots whose last attempt stalled; the next attempt forces `-validate`.
    stuck: HashSet<i64>,
}

impl Default for Host {
    fn default() -> Self {
        Self::new()
    }
}

impl Host {
    pub fn new() -> Self {
        Self {
            stuck: HashSet::new(),
        }
    }
}

impl FetchHost for Host {
    fn fetch_package(&mut self, _appid: i64, _options: &Options) -> Result<PackageInfo, String> {
        Err("package staging is not wired into this build yet".to_string())
    }

    fn app_info(&mut self, _appid: i64) -> Result<Option<Value>, String> {
        Err("app info is not wired into this build yet".to_string())
    }

    fn build_plan(
        &mut self,
        _package: &PackageInfo,
        _options: &Options,
        _app_info: Option<&Value>,
    ) -> Result<PlanView, String> {
        Err("the planner is not wired into this build yet".to_string())
    }

    fn ensure_entitlement(
        &mut self,
        _package: &PackageInfo,
        _options: &Options,
    ) -> Result<String, String> {
        Err("entitlement is not wired into this build yet".to_string())
    }

    fn resolve_keys(
        &mut self,
        _package: &PackageInfo,
        _plan: &PlanView,
        _options: &Options,
    ) -> Result<KeyView, String> {
        Ok(KeyView::default())
    }

    fn attach_flag_key(&mut self, _keys: &mut KeyView, _options: &Options, _plan: &PlanView) {}

    /// Port of `_attempt_depot` (`fetch.py:1399`) and `_run_depot` retries sit
    /// in `fetch-rs`; this does one depot through DepotDownloaderMod, then
    /// counts what landed against the manifest.
    fn run_depot(&mut self, req: &DepotRequest) -> DepotReport {
        let started = Instant::now();
        let opts = &req.options;
        let mut report = DepotReport {
            depot: req.depot_id,
            manifest: req.manifest_id,
            role: req.role.clone(),
            ..DepotReport::default()
        };

        let exe = if opts.depotdownloader.trim().is_empty() {
            None
        } else {
            match depotdownloader_rs::port::locate_any(&opts.depotdownloader) {
                Ok(parts) => Some(parts),
                Err(message) => {
                    report.why = message;
                    report.fatal = true;
                    report.seconds = started.elapsed().as_secs_f64();
                    return report;
                }
            }
        };

        let force_validate = self.stuck.contains(&req.depot_id);
        let log_to = req
            .out_root
            .join(".zaku")
            .join("logs")
            .join(format!("dd-{}.log", req.depot_id));
        let dl_opts = depotdownloader_rs::port::DownloadOptions {
            branch: String::new(),
            exe,
            max_threads: opts.thread_limit(),
            validate: opts.validate || force_validate,
            filelist: String::new(),
            language: String::new(),
            log_to: log_to.to_string_lossy().into_owned(),
            estimate: 0,
            manifest_files: None,
            keys_file: req.keys_file.clone(),
            app_token: String::new(),
            extra: opts.extra.clone(),
        };

        let result = depotdownloader_rs::port::download_depot(
            req.appid,
            depot_value(req.depot_id, req.manifest_id, &req.role),
            req.target.clone(),
            dl_opts,
            Some(req.manifest_file.clone()),
            None,
            None,
        );

        let result = match result {
            Ok(result) => result,
            Err(message) => {
                if message.starts_with("DepotDownloaderMissing")
                    || message.contains("DepotDownloader not found")
                {
                    report.why = message;
                    report.fatal = true;
                } else {
                    report.why = message;
                    report.raised = true;
                }
                report.seconds = started.elapsed().as_secs_f64();
                return report;
            }
        };

        report.ok = result.ok;
        report.cancelled = result.cancelled;
        report.stuck = result.stuck;
        report.code = result.code;
        report.refused = result.refused.clone();
        report.seconds = (result.seconds * 10.0).round() / 10.0;
        report.transferred = result.transferred;
        report.built = built_date(&result.all_lines, req.manifest_id);

        if result.ok {
            match cdn_rs::port::tally(
                req.depot_id,
                req.manifest_id,
                req.key_hex.clone(),
                value_text(&req.target),
                value_text(&req.out_root),
                true,
            ) {
                Ok(counted) => {
                    let files = int_of(&counted["files"]);
                    let verified = int_of(&counted["verified"]);
                    let missing = counted["missing"].as_array().map_or(0, Vec::len);
                    let wrong = counted["wrong"].as_array().map_or(0, Vec::len);
                    report.files = if verified > 0 { verified } else { files };
                    report.bytes = int_of(&counted["bytes"]);
                    if missing > 0 || wrong > 0 {
                        report.ok = false;
                        report.fatal = true;
                        report.why = format!(
                            "{missing} file(s) absent and {wrong} present but not matching the manifest, after the downloader reported success"
                        );
                    }
                }
                Err(error) => {
                    report.ok = false;
                    report.fatal = true;
                    report.why = error;
                }
            }
        } else if result.stuck {
            report.why = format!(
                "produced nothing for {STUCK_TIMEOUT}s (no output and no new bytes), so it was stopped"
            );
        } else if !result.refused.is_empty() {
            report.why = result.refused.clone();
        } else {
            report.why = tail_reason(&result.tail);
        }

        if report.stuck {
            self.stuck.insert(req.depot_id);
        } else {
            self.stuck.remove(&req.depot_id);
        }
        report
    }

    fn tally(
        &mut self,
        depot_id: i64,
        manifest_id: i64,
        key_hex: &str,
        target: &Path,
        out: &Path,
    ) -> Census {
        match cdn_rs::port::tally(
            depot_id,
            manifest_id,
            key_hex.to_string(),
            value_text(target),
            value_text(out),
            true,
        ) {
            Ok(counted) => Census {
                expected: int_of(&counted["expected"]),
                files: int_of(&counted["files"]),
                bytes: int_of(&counted["bytes"]),
                missing: counted["missing"]
                    .as_array()
                    .map(|items| {
                        items
                            .iter()
                            .map(|item| item.as_str().unwrap_or("").to_string())
                            .collect()
                    })
                    .unwrap_or_default(),
            },
            Err(_) => Census::default(),
        }
    }

    fn checkpoint_completed(
        &mut self,
        out: &Path,
        appid: i64,
        depot_id: i64,
        manifest_id: i64,
    ) -> Option<String> {
        checkpoint_rs::port::completed(value_text(out), appid, depot_id, manifest_id)
            .ok()
            .flatten()
            .map(|entry| {
                entry
                    .get("built")
                    .and_then(Value::as_str)
                    .unwrap_or("")
                    .to_string()
            })
    }

    fn checkpoint_mark(
        &mut self,
        out: &Path,
        appid: i64,
        depot_id: i64,
        manifest_id: i64,
        dest: &Path,
        files: i64,
        bytes: i64,
        built: &str,
    ) {
        let _ = checkpoint_rs::port::mark(
            value_text(out),
            appid,
            depot_id,
            manifest_id,
            value_text(dest),
            files,
            bytes,
            built.to_string(),
        );
    }

    fn write_record(
        &mut self,
        _appid: i64,
        _outcome: &Outcome,
        _plan: &PlanView,
        _keys: &KeyView,
        _options: &Options,
        _fetched: &BTreeMap<i64, DepotReport>,
    ) {
        eprintln!(
            "  !! the build record was not written: the fetch core does not write records yet"
        );
    }

    fn write_library_entry(
        &mut self,
        _plan: &PlanView,
        _target: &Path,
        _options: &Options,
    ) -> Result<String, String> {
        Err("the Steam library entry is not wired into this build yet".to_string())
    }

    fn probe_depotdownloader(&mut self) -> Vec<String> {
        Vec::new()
    }
}
