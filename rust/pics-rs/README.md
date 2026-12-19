# pics-rs

Native Rust backup for `steamcmd_pics.py`: anonymous PICS app info from a Steam CM, rendered as the VDF text `appinfo.parse_app_info_print` expects.

## What it does

- Resolves websocket CMs through `ISteamDirectory/GetCMListForConnect` (`type = websockets`), then connects to `wss://<endpoint>/cmsocket/`.
- Sends `ClientHello` (9805, `protocol_version` 65580), then `ClientLogon` (5514, anonymous SteamID, `protocol_version` 65580, `client_package_version` 1561159470), and waits for `ClientLogOnResponse` (751, `eresult = 1`).
- Unwraps `CMsgMulti` (EMsg 1) containers, gunzipping when `size_unzipped` is non-zero and splitting the i32-length-prefixed inner packets. Non-protobuf packets are handed back opaque and ignored.
- Takes the `steamid` and `client_sessionid` assigned in the logon response header and sends them on the PICS request and `ClientLogOff`, as SteamKit2 and ValvePython do.
- Sends `ClientPICSProductInfoRequest` (8903) as job 1 with one app, accumulates `ClientPICSProductInfoResponse` (8904) chunks until `response_pending` is false.
- Parses the app buffer (text KeyValues rooted at `"appinfo"`; binary KeyValues with or without a 4-byte format prefix is also accepted) and the binary package buffer (`vdf.loads_binary` rules: same type bytes, numeric values as decimal strings, unknown/WideString types refused).
- Filters `_` keys and refuses `_missing_token` and absent/empty app info with the same messages as `steamcmd_pics._public_body`.
- Renders `AppID <id> "<name>" { ... }` with Valve's four escapes and tab indentation, matching `steamcmd_pics.render`.
- 60-second default timeout for the whole exchange, `ClientLogOff` (706) plus a clean WebSocket close on every path after login, including refusals and timeouts.

The binary KeyValues reader is local instead of linking `vdf-rs`: that crate builds as a PyO3 extension module (`cdylib`, `extension-module`) and does not link into a native binary.

## Public API

- `fetch_text(appid) -> Result<String, PicsError>` (60s timeout)
- `fetch_text_with_timeout(appid, timeout)`
- `fetch_text_from(endpoint, appid, timeout)` (explicit websocket URL; loopback mock in tests)
- `fetch_text_blocking(appid)` / `fetch_text_blocking_with_timeout(appid, timeout)`
- `render`, `public_body`, `loads_text`, `loads_binary`, `parse_app_buffer`, `parse_package_buffer`
- `proto` module: `ProtoHeader`, `encode_packet`/`decode_packet`, `ClientLogon`, `ClientLogonResponse`, `PicsProductInfoRequest`, `PicsProductInfoResponse`

## Tests

`cargo test --manifest-path rust/pics-rs/Cargo.toml`

All tests are offline: the mock CM listens on `127.0.0.1:0` and speaks the websocket/protobuf protocol; no non-loopback network is used. Covered: render (including escaping and scalar forms), `_public_body` filtering and refusal messages, protobuf round-trips plus handcrafted wire bytes, binary/text KeyValues, chunked responses, missing-token and unknown-app refusals, login failure, request timeout with clean logout, malformed buffers, invalid app ids, and connect failure.

## Left out / notes

- Only the app-info path is implemented (no package requests, access tokens, HTTP appinfo fallback for `meta_data_only`, or change-list requests).
- `fetch_text` needs the standard Steam Directory API over TLS (`native-tls`); tests exercise the protocol against the mock. Manual check on 2026-12-17: live anonymous PICS for app 480 returned real `Spacewar` VDF text that `appinfo.parse_app_info_print` accepted.
- No heartbeat thread is sent while waiting for a PICS answer; the request path returns well inside the 60-second timeout.
