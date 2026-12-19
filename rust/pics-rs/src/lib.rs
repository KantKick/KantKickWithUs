//! Native anonymous PICS client for Steam app info.
//!
//! `steamcmd_pics.py` gets app info over PICS through the optional ValvePython
//! `steam` package and renders it as the VDF text `appinfo.parse_app_info_print`
//! expects. This crate is the native Rust backup for that route: it opens an
//! anonymous WebSocket to a Steam CM, sends `CMsgClientHello` then logs on with
//! `CMsgClientLogon`, asks with
//! `CMsgClientPICSProductInfoRequest`, parses the `CMsgClientPICSProductInfoResponse`
//! buffers, filters the private `_` keys, refuses an app that needs an access
//! token, and renders the same `AppID <id> "<name>" { ... }` text.
//!
//! The binary KeyValues reader is local rather than linked from `vdf-rs`: that
//! crate builds as a PyO3 extension module (`cdylib` plus `extension-module`,
//! which does not link into a native binary). It keeps the same type bytes,
//! strict unknown-type refusal and string-valued result as `vdf.loads_binary`.

pub mod client;
pub mod proto;
pub mod vdf;

pub use client::{
    DEFAULT_TIMEOUT, fetch_text, fetch_text_blocking, fetch_text_blocking_with_timeout,
    fetch_text_from, fetch_text_with_timeout,
};
pub use proto::ANON_STEAM_ID;
pub use vdf::{PicsAnswer, VdfValue, loads_binary, loads_text, public_body, render};

use std::fmt;

/// Failure of a PICS fetch or of turning its answer into app info text.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum PicsError {
    /// The id is not a positive app id.
    InvalidAppId(i64),
    /// PICS refused, or the anonymous session failed before an answer arrived.
    Refused(String),
}

impl fmt::Display for PicsError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            PicsError::InvalidAppId(appid) => write!(f, "{appid} is not an app id"),
            PicsError::Refused(message) => f.write_str(message),
        }
    }
}

impl std::error::Error for PicsError {}
