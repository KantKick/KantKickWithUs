//! The Rust port of `jobs.py` (thread-local job binding).
//!
//! `bind`, `current` and `bind_progress` are the only module-level plain functions in
//! `jobs.py`; the `Job`/`JobManager` classes, streams, `report`, `checkpoint` and
//! `bind_progress`'s Python `parallel.Progress` wrapper stay in the original.

#![forbid(unsafe_code)]

use std::cell::RefCell;

thread_local! {
    /// `jobs.py`'s `_local.job`: the calling thread's bound job, unset until `bind` sets it.
    static CURRENT: RefCell<Option<serde_json::Value>> = const { RefCell::new(None) };
}

/// Port of `bind` (`jobs.py:705`).
pub fn bind(job: serde_json::Value) -> Result<serde_json::Value, String> {
    CURRENT.with(|slot| {
        let previous = slot.borrow_mut().replace(job);
        Ok(previous.unwrap_or(serde_json::Value::Null))
    })
}

/// Port of `current` (`jobs.py:715`).
pub fn current() -> Result<Option<serde_json::Value>, String> {
    CURRENT.with(|slot| Ok(slot.borrow().clone()))
}

// The two progress ladders and their lookup functions (`jobs.py:104-223`).
const LADDER_DOWNLOAD: &[(&str, f64)] = &[
    ("building the plan", 0.03),
    ("scanning", 0.05),
    ("fetching the package", 0.06),
    ("resolving depot keys", 0.10),
    ("asking Steam for depot keys", 0.12),
    ("would download", 0.14),
    ("downloading * depot(s)", 0.18),
    ("depot * (*)", 0.88),
    ("verifying", 0.90),
    ("app_update", 0.94),
    ("* depot(s) on *", 0.96),
    ("done", 1.0),
];
const LADDER_FIX: &[(&str, f64)] = &[
    ("fixing", 0.02),
    ("checking for another patcher", 0.04),
    ("detecting what needs fixing", 0.12),
    ("checking the engines", 0.20),
    ("unpacking *", 0.30),
    ("removing SteamStub by proxy", 0.34),
    ("re-detecting", 0.62),
    ("applying gbe_fork", 0.72),
    ("deploying the proxy", 0.90),
    ("restoring", 0.92),
    ("* for appid *", 0.94),
    ("dry run: no zip was written", 0.96),
];
const HANDOFF: &str = "patching";
const FALLBACK_AT: f64 = 0.04;

fn glob_match(pattern: &str, text: &str) -> bool {
    let p: Vec<char> = pattern.chars().collect();
    let t: Vec<char> = text.chars().collect();
    let (mut pi, mut ti) = (0usize, 0usize);
    let (mut star, mut mark) = (usize::MAX, 0usize);
    while ti < t.len() {
        if pi < p.len() && (p[pi] == '?' || p[pi] == t[ti]) {
            pi += 1;
            ti += 1;
        } else if pi < p.len() && p[pi] == '*' {
            star = pi;
            pi += 1;
            mark = ti;
        } else if star != usize::MAX {
            pi = star + 1;
            mark += 1;
            ti = mark;
        } else {
            return false;
        }
    }
    while pi < p.len() && p[pi] == '*' {
        pi += 1;
    }
    pi == p.len()
}

fn match_phase(phase: &str) -> Option<&'static str> {
    for (name, _) in LADDER_DOWNLOAD.iter().chain(LADDER_FIX.iter()) {
        if *name == phase {
            return Some(name);
        }
    }
    let mut patterns: Vec<&'static str> = LADDER_DOWNLOAD
        .iter()
        .chain(LADDER_FIX.iter())
        .map(|(name, _)| *name)
        .filter(|name| name.contains('*'))
        .collect();
    patterns.sort_by_key(|name| (name.matches('*').count(), std::cmp::Reverse(name.len())));
    patterns
        .into_iter()
        .find(|pattern| glob_match(pattern, phase))
}

fn rung(table: &[(&str, f64)], pattern: &str) -> Option<(usize, f64)> {
    table
        .iter()
        .position(|(name, _)| *name == pattern)
        .map(|index| (index, table[index].1))
}

/// Port of `_phase_at` (`jobs.py:202`).
pub fn phase_at(phase: &str) -> f64 {
    let Some(pattern) = match_phase(phase) else {
        return FALLBACK_AT;
    };
    rung(LADDER_DOWNLOAD, pattern)
        .or_else(|| rung(LADDER_FIX, pattern))
        .map(|(_, at)| at)
        .unwrap_or(FALLBACK_AT)
}

/// Port of `_phase_span` (`jobs.py:208`).
pub fn phase_span(phase: &str) -> f64 {
    let Some(pattern) = match_phase(phase) else {
        return 0.0;
    };
    for table in [LADDER_DOWNLOAD, LADDER_FIX] {
        if let Some((index, at)) = rung(table, pattern) {
            let next = table.get(index + 1).map(|(_, v)| *v).unwrap_or(1.0);
            return (next - at).max(0.0);
        }
    }
    0.0
}

/// Port of `_ladder_of` (`jobs.py:214`).
pub fn ladder_of(phase: &str) -> Option<&'static str> {
    if phase == HANDOFF {
        return Some("fix");
    }
    let pattern = match_phase(phase)?;
    if rung(LADDER_DOWNLOAD, pattern).is_some() {
        Some("download")
    } else if rung(LADDER_FIX, pattern).is_some() {
        Some("fix")
    } else {
        None
    }
}
