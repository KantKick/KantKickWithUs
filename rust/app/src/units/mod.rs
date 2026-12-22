//! Native CLI units. `rust-anything app wire` adds the crate, dependency and
//! kill switch for each unit; this module keeps every wired unit routed.

use std::process::ExitCode;

use clap::ArgMatches;

mod appinfo;
mod archive;
mod auth;
mod autopatch;
mod batch;
mod common;
mod config;
mod crackzip;
mod csrin;
mod depotdownloader;
mod dlm;
mod entitlement;
mod fetch;
mod fix;
mod fixapply;
mod fixrecord;
mod library;
mod luatools;
mod onlinefix;
mod plan;
mod probe;
mod provider;
mod scan;
mod steamapi;
mod steamcmd;
mod upload;
mod verify_depot;

/// `RUST_ANYTHING_UNIT_<NAME>=original` sends that unit back to the original.
fn sent_to_original(unit: &str) -> bool {
    std::env::var(format!("RUST_ANYTHING_UNIT_{unit}")).is_ok_and(|v| v == "original")
}

pub fn dispatch(command: &str, matches: &ArgMatches) -> Option<ExitCode> {
    match command {
        "describe" | "luatools" if !sent_to_original("LUATOOLS") => {
            Some(luatools::run(command, matches))
        }
        "upload" if !sent_to_original("UPLOAD") => Some(upload::run(command, matches)),
        "fixes" if !sent_to_original("FIXRECORD") => Some(fixrecord::run(command, matches)),
        "scan" if !sent_to_original("PREP") => Some(scan::run(command, matches)),
        "config" if !sent_to_original("CONFIG") => Some(config::run(command, matches)),
        "csrin" if !sent_to_original("CSRIN") => Some(csrin::run(command, matches)),
        "onlinefix" if !sent_to_original("ONLINEFIX") => Some(onlinefix::run(command, matches)),
        "download" if !sent_to_original("DLM") => Some(dlm::run(command, matches)),
        "depots" | "tools" if !sent_to_original("DEPOTDOWNLOADER") => {
            Some(depotdownloader::run(command, matches))
        }
        "provider" if !sent_to_original("PROVIDER") => Some(provider::run(command, matches)),
        "fix" if !sent_to_original("FIX") => Some(fix::run(command, matches)),
        "crack" if !sent_to_original("CRACKZIP") => Some(crackzip::run(command, matches)),
        "autopatch" if !sent_to_original("AUTOPATCH") => Some(autopatch::run(command, matches)),
        "info" if !sent_to_original("APPINFO") => Some(appinfo::run(command, matches)),
        "search" if !sent_to_original("STEAMAPI") => Some(steamapi::run(command, matches)),
        "plan" if !sent_to_original("PLAN") => Some(plan::run(command, matches)),
        "get" | "getraw" | "auto" if !sent_to_original("FETCH") => {
            Some(fetch::run(command, matches))
        }
        "verify" if !sent_to_original("VERIFY_DEPOT") => Some(verify_depot::run(command, matches)),
        "probe" | "harvest" | "owned" if !sent_to_original("PROBE") => {
            Some(probe::run(command, matches))
        }
        "batch" if !sent_to_original("BATCH") => Some(batch::run(command, matches)),
        "app" | "licenses" if !sent_to_original("STEAMCMD") => {
            Some(steamcmd::run(command, matches))
        }
        "library" if !sent_to_original("LIBRARY") => Some(library::run(command, matches)),
        "auth" if !sent_to_original("FIXAUTH") => Some(auth::run(command, matches)),
        "archive" if !sent_to_original("ARCHIVE") => Some(archive::run(command, matches)),
        "entitlement" if !sent_to_original("ENTITLEMENT") => {
            Some(entitlement::run(command, matches))
        }
        "fixapply" if !sent_to_original("FIXAPPLY") => Some(fixapply::run(command, matches)),
        _ => None,
    }
}
