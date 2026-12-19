use flate2::Compression;
use flate2::write::GzEncoder;
use futures_util::{SinkExt, StreamExt};
use pics_rs::proto::{
    ANON_STEAM_ID, ClientHello, ClientLogon, ClientLogonResponse, EMSG_CLIENT_HELLO,
    EMSG_CLIENT_LOG_OFF, EMSG_CLIENT_LOGON, EMSG_CLIENT_LOGON_RESPONSE,
    EMSG_CLIENT_PICS_PRODUCT_INFO_REQUEST, EMSG_CLIENT_PICS_PRODUCT_INFO_RESPONSE, EMSG_MULTI,
    MultiMessage, PicsAppInfo, PicsAppRequest, PicsPackageInfo, PicsPackageRequest,
    PicsProductInfoRequest, PicsProductInfoResponse, ProtoHeader, decode_packet, encode_packet,
};
use pics_rs::vdf::{
    PicsAnswer, VdfValue, loads_binary, loads_text, parse_app_buffer, parse_package_buffer,
    public_body, render,
};
use pics_rs::{DEFAULT_TIMEOUT, PicsError, fetch_text_from, fetch_text_with_timeout};
use std::io::Write;
use std::sync::{Arc, Mutex};
use std::time::Duration;
use tokio::net::TcpListener;
use tokio::sync::oneshot;
use tokio_tungstenite::accept_async;
use tokio_tungstenite::tungstenite::Message;

// ---------------------------------------------------------------------------
// Fixtures
// ---------------------------------------------------------------------------

const APP_480_BUFFER: &[u8] = include_bytes!("../fixtures/app_480_buffer.vdf");
const APP_480_EXPECTED: &str = include_str!("../fixtures/app_480_expected.vdf");
const ESCAPE_EXPECTED: &str = include_str!("../fixtures/escape_expected.vdf");

fn text_app_buffer_with_nul() -> Vec<u8> {
    let mut buffer = APP_480_BUFFER.to_vec();
    buffer.push(0);
    buffer
}

fn push_bin_string(out: &mut Vec<u8>, text: &str) {
    out.extend_from_slice(text.as_bytes());
    out.push(0);
}

/// Binary KeyValues: `appinfo { common { name, buildid, gid, signed, ratio } }`.
fn binary_app_buffer() -> Vec<u8> {
    let mut out = Vec::new();
    out.push(0);
    push_bin_string(&mut out, "appinfo");
    out.push(0);
    push_bin_string(&mut out, "common");
    out.push(1);
    push_bin_string(&mut out, "name");
    push_bin_string(&mut out, "Spacewar");
    out.push(2);
    push_bin_string(&mut out, "buildid");
    out.extend_from_slice(&12345u32.to_le_bytes());
    out.push(7);
    push_bin_string(&mut out, "gid");
    out.extend_from_slice(&0x1122_3344_5566_7788u64.to_le_bytes());
    out.push(10);
    push_bin_string(&mut out, "signed");
    out.extend_from_slice(&(-5i64).to_le_bytes());
    out.push(3);
    push_bin_string(&mut out, "ratio");
    out.extend_from_slice(&1.5f32.to_le_bytes());
    out.push(8);
    out.push(8);
    out
}

fn body_480_from_text_buffer() -> VdfValue {
    let buffer = text_app_buffer_with_nul();
    parse_app_buffer(&buffer, 480).unwrap()
}

fn full_app_answer_480() -> PicsAnswer {
    let mut answer = PicsAnswer::default();
    let mut body = body_480_from_text_buffer();
    body.insert("_missing_token", VdfValue::Bool(false));
    body.insert("_change_number", VdfValue::Str("999".into()));
    body.insert("_sha", VdfValue::Str("aa".into()));
    body.insert("_size", VdfValue::Str("1234".into()));
    answer.apps.insert(480, body);
    answer
}

fn app_info_480() -> PicsAppInfo {
    let buffer = text_app_buffer_with_nul();
    PicsAppInfo {
        appid: 480,
        change_number: 999,
        missing_token: false,
        sha: vec![0xaa],
        size: buffer.len() as u32,
        buffer,
        only_public: false,
    }
}

// ---------------------------------------------------------------------------
// Rendering and public-body rules
// ---------------------------------------------------------------------------

#[test]
fn render_matches_steamcmd_pics_output_for_app_480() {
    let buffer = text_app_buffer_with_nul();
    let parsed = parse_app_buffer(&buffer, 480).unwrap();
    let mut answer = PicsAnswer::default();
    let mut body = parsed;
    body.insert("_missing_token", VdfValue::Bool(false));
    body.insert("_change_number", VdfValue::Str("999".into()));
    body.insert("_sha", VdfValue::Str("aa".into()));
    body.insert("_size", VdfValue::Str("1234".into()));
    answer.apps.insert(480, body);

    let public = public_body(&answer, 480).unwrap();
    assert!(public.get("_missing_token").is_none());
    assert!(public.get("_sha").is_none());
    assert_eq!(render(&public, 480), APP_480_EXPECTED);
}

#[test]
fn render_escapes_quotes_backslash_newline_and_tab() {
    let mut common = VdfValue::map();
    common.insert(
        "name",
        VdfValue::Str("Quote \" and back\\slash\nnew\tline".into()),
    );
    common.insert("type", VdfValue::Str("Game".into()));
    let mut body = VdfValue::map();
    body.insert("common", common);
    let mut config = VdfValue::map();
    config.insert("installdir", VdfValue::Str("escape".into()));
    body.insert("config", config);

    assert_eq!(render(&body, 7), ESCAPE_EXPECTED);
}

#[test]
fn render_scalars_use_valve_text_forms() {
    let mut body = VdfValue::map();
    body.insert("flag", VdfValue::Bool(true));
    body.insert("off", VdfValue::Bool(false));
    body.insert("ratio", VdfValue::Float(1.9));
    body.insert("count", VdfValue::Int(-3));
    body.insert("name", VdfValue::Str("x".into()));
    let expected = "AppID \"\"\n{\n\t\"flag\"\t\t\"1\"\n\t\"off\"\t\t\"0\"\n\t\"ratio\"\t\t\"1\"\n\t\"count\"\t\t\"-3\"\n\t\"name\"\t\t\"x\"\n}\n";
    assert_eq!(render(&body, 0), expected);
}

#[test]
fn public_body_removes_every_private_key_and_keeps_order() {
    let answer = full_app_answer_480();
    let public = public_body(&answer, 480).unwrap();
    let keys: Vec<&str> = public
        .as_map()
        .unwrap()
        .iter()
        .map(|(key, _)| key.as_str())
        .collect();
    assert_eq!(keys, vec!["appid", "common", "config", "depots"]);
    assert_eq!(
        public
            .get("common")
            .and_then(|common| common.get("name"))
            .and_then(VdfValue::as_str),
        Some("Spacewar")
    );
}

#[test]
fn public_body_refuses_missing_token_app() {
    let mut answer = PicsAnswer::default();
    let mut body = VdfValue::map();
    body.insert("common", VdfValue::map());
    body.insert("_missing_token", VdfValue::Bool(true));
    body.insert("_change_number", VdfValue::Str("1".into()));
    answer.apps.insert(480, body);
    let error = public_body(&answer, 480).unwrap_err();
    assert_eq!(
        error,
        PicsError::Refused(
            "PICS has app info for 480 but it needs an access token, and an anonymous session never gets one. SteamCMD with a real account (ZC_STEAM_USER/ZC_STEAM_PASS) is the route for that app."
                .into()
        )
    );
}

#[test]
fn public_body_refuses_absent_and_empty_app_info() {
    let empty = PicsAnswer::default();
    let expected = "PICS returned no app info for 480. If the app id is right, this is usually a title whose metadata is not public.";
    assert_eq!(
        public_body(&empty, 480).unwrap_err(),
        PicsError::Refused(expected.into())
    );

    let mut answer = PicsAnswer::default();
    answer.apps.insert(480, VdfValue::map());
    assert_eq!(
        public_body(&answer, 480).unwrap_err(),
        PicsError::Refused(expected.into())
    );

    let mut answer = PicsAnswer::default();
    answer.apps.insert(480, VdfValue::Str("not a block".into()));
    assert_eq!(
        public_body(&answer, 480).unwrap_err(),
        PicsError::Refused(expected.into())
    );
}

// ---------------------------------------------------------------------------
// KeyValues parsers
// ---------------------------------------------------------------------------

#[test]
fn text_keyvalues_parser_handles_comments_escapes_and_blocks() {
    let text = "\u{feff}// leading comment\n\"root\"\n{\n\t// inner comment\n\t\"name\"\t\t\"Dota \\\"2\\\" \\\\ path\\nnext\\tcol\"\n\t\"nested\"\n\t{\n\t\t\"bare\" value\n\t}\n}\n";
    let tree = loads_text(text).unwrap();
    let root = tree.get("root").unwrap();
    assert_eq!(
        root.get("name").and_then(VdfValue::as_str),
        Some("Dota \"2\" \\ path\nnext\tcol")
    );
    assert_eq!(
        root.get("nested")
            .and_then(|nested| nested.get("bare"))
            .and_then(VdfValue::as_str),
        Some("value")
    );
}

#[test]
fn text_parser_refuses_unclosed_block() {
    let error = loads_text("\"appinfo\" { \"common\" { \"name\" \"x\" ").unwrap_err();
    assert!(error.contains("never closed"), "{error}");
}

#[test]
fn binary_keyvalues_parser_reads_all_supported_types() {
    let data = binary_app_buffer();
    let tree = loads_binary(&data).unwrap();
    let common = tree.get("appinfo").unwrap().get("common").unwrap();
    assert_eq!(
        common.get("name").and_then(VdfValue::as_str),
        Some("Spacewar")
    );
    assert_eq!(
        common.get("buildid").and_then(VdfValue::as_str),
        Some("12345")
    );
    let gid = 0x1122_3344_5566_7788u64.to_string();
    assert_eq!(
        common.get("gid").and_then(VdfValue::as_str),
        Some(gid.as_str())
    );
    assert_eq!(common.get("signed").and_then(VdfValue::as_str), Some("-5"));
    assert_eq!(common.get("ratio").and_then(VdfValue::as_str), Some("1.5"));
}

#[test]
fn binary_app_buffer_parses_with_and_without_format_prefix() {
    let data = binary_app_buffer();
    for candidate in [data.clone(), [1u32.to_le_bytes().to_vec(), data].concat()] {
        let body = parse_app_buffer(&candidate, 480).unwrap();
        assert_eq!(
            body.get("common")
                .and_then(|common| common.get("name"))
                .and_then(VdfValue::as_str),
            Some("Spacewar")
        );
    }
}

#[test]
fn binary_app_buffer_unwraps_an_appid_level_block() {
    let mut data = Vec::new();
    data.push(0);
    push_bin_string(&mut data, "appinfo");
    data.push(0);
    push_bin_string(&mut data, "480");
    data.push(1);
    push_bin_string(&mut data, "name");
    push_bin_string(&mut data, "Wrapped");
    data.push(8);
    data.push(8);
    let body = parse_app_buffer(&data, 480).unwrap();
    assert_eq!(body.get("name").and_then(VdfValue::as_str), Some("Wrapped"));
}

#[test]
fn package_buffer_uses_binary_keyvalues_after_format_prefix() {
    let mut data = 1u32.to_le_bytes().to_vec();
    data.push(0);
    push_bin_string(&mut data, "1");
    data.push(1);
    push_bin_string(&mut data, "name");
    push_bin_string(&mut data, "Spacewar Package");
    data.push(0);
    push_bin_string(&mut data, "appids");
    data.push(1);
    push_bin_string(&mut data, "0");
    push_bin_string(&mut data, "480");
    data.push(8);
    data.push(8);
    // top level ends at EOF

    let package = parse_package_buffer(&data, 1).unwrap();
    assert_eq!(
        package.get("name").and_then(VdfValue::as_str),
        Some("Spacewar Package")
    );
    assert_eq!(
        package
            .get("appids")
            .and_then(|apps| apps.get("0"))
            .and_then(VdfValue::as_str),
        Some("480")
    );
    assert_eq!(parse_package_buffer(&data, 99).unwrap(), VdfValue::map());
    assert!(parse_package_buffer(&[1, 0, 0, 0], 1).is_err());
    assert!(parse_package_buffer(&[2, 0, 0, 0], 1).is_err());
}

#[test]
fn binary_keyvalues_refuses_unknown_and_wide_types() {
    let mut unknown = vec![0];
    push_bin_string(&mut unknown, "block");
    unknown.push(99);
    push_bin_string(&mut unknown, "field");
    let error = loads_binary(&unknown).unwrap_err();
    assert!(error.contains("binary KeyValues type 99"), "{error}");

    let mut wide = vec![0];
    push_bin_string(&mut wide, "block");
    wide.push(5);
    push_bin_string(&mut wide, "field");
    let error = loads_binary(&wide).unwrap_err();
    assert!(error.contains("WideString"), "{error}");

    assert!(loads_binary(b"").is_err());
    assert!(loads_binary(b"\"text\" { }").is_err());
}

// ---------------------------------------------------------------------------
// Protobuf encoding/decoding
// ---------------------------------------------------------------------------

#[test]
fn proto_header_roundtrip() {
    let header = ProtoHeader {
        steamid: Some(ANON_STEAM_ID),
        client_sessionid: Some(42),
        jobid_source: Some(1001),
        jobid_target: Some(2001),
        target_job_name: Some("Player.GetProductInfo".into()),
        eresult: Some(1),
        error_message: Some("none".into()),
    };
    assert_eq!(ProtoHeader::decode(&header.encode()).unwrap(), header);
}

#[test]
fn packet_framing_sets_proto_bit_and_roundtrips() {
    let logon = ClientLogon::anonymous();
    let packet = encode_packet(
        EMSG_CLIENT_LOGON,
        &ProtoHeader {
            steamid: Some(ANON_STEAM_ID),
            ..ProtoHeader::default()
        },
        &logon.encode(),
    );
    assert_eq!(&packet[0..4], &[0x8a, 0x15, 0x00, 0x80]);
    assert_eq!(u32::from_le_bytes(packet[4..8].try_into().unwrap()), 9);
    assert_eq!(
        &packet[8..17],
        &[0x09, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0xa0, 0x01]
    );
    let decoded = decode_packet(&packet).unwrap();
    assert_eq!(decoded.emsg, EMSG_CLIENT_LOGON);
    assert_eq!(decoded.header.steamid, Some(ANON_STEAM_ID));
    assert_eq!(ClientLogon::decode(&decoded.body).unwrap(), logon);
    assert_eq!(ANON_STEAM_ID, 117_093_590_311_632_896);

    assert!(decode_packet(&packet[..4]).is_err());
    let mut truncated = packet.clone();
    truncated.truncate(10);
    assert!(decode_packet(&truncated).is_err());
}

#[test]
fn logon_messages_roundtrip_and_default_failure() {
    let logon = ClientLogon::anonymous();
    assert_eq!(ClientLogon::decode(&logon.encode()).unwrap(), logon);
    assert_eq!(ClientLogon::PROTOCOL_VERSION, 65580);

    let response = ClientLogonResponse {
        eresult: 5,
        heartbeat_seconds: 30,
    };
    assert_eq!(
        ClientLogonResponse::decode(&response.encode()).unwrap(),
        response
    );
    assert_eq!(
        ClientLogonResponse::decode(&[0x08, 0x01]).unwrap(),
        ClientLogonResponse {
            eresult: 1,
            heartbeat_seconds: 0,
        }
    );
    assert_eq!(ClientLogonResponse::decode(&[]).unwrap().eresult, 2);
}

#[test]
fn pics_request_wire_bytes_and_roundtrip() {
    let minimal = PicsProductInfoRequest::for_app(480);
    let encoded = minimal.encode();
    assert_eq!(&encoded[..5], &[0x12, 0x03, 0x08, 0xe0, 0x03]);
    assert_eq!(&encoded[5..], &[0x28, 0x01]);
    assert_eq!(PicsProductInfoRequest::decode(&encoded).unwrap(), minimal);

    let request = PicsProductInfoRequest {
        packages: vec![PicsPackageRequest {
            packageid: 1,
            access_token: 99,
        }],
        apps: vec![
            PicsAppRequest {
                appid: 480,
                access_token: 0,
            },
            PicsAppRequest {
                appid: 570,
                access_token: 7,
            },
        ],
        meta_data_only: true,
        num_prev_failed: 2,
        supports_package_tokens: 1,
        sequence_number: 42,
        single_response: true,
    };
    assert_eq!(
        PicsProductInfoRequest::decode(&request.encode()).unwrap(),
        request
    );
}

#[test]
fn pics_response_decodes_handcrafted_wire_bytes() {
    let mut app = Vec::new();
    app.extend_from_slice(&[0x08, 0xe0, 0x03]);
    app.extend_from_slice(&[0x10, 0xe7, 0x07]);
    app.extend_from_slice(&[0x18, 0x01]);
    app.extend_from_slice(&[0x22, 0x01, 0xaa]);
    app.extend_from_slice(&[0x2a, 0x02, b'h', b'i']);
    app.extend_from_slice(&[0x30, 0x01]);
    app.extend_from_slice(&[0x38, 0x7b]);
    assert_eq!(app.len(), 19);

    let mut body = Vec::new();
    body.push(0x0a);
    body.push(app.len() as u8);
    body.extend_from_slice(&app);
    body.extend_from_slice(&[0x10, 0x21]);
    body.extend_from_slice(&[0x30, 0x01]);

    let decoded = PicsProductInfoResponse::decode(&body).unwrap();
    assert_eq!(decoded.apps.len(), 1);
    let info = &decoded.apps[0];
    assert_eq!(info.appid, 480);
    assert_eq!(info.change_number, 999);
    assert!(info.missing_token);
    assert_eq!(info.sha, vec![0xaa]);
    assert_eq!(info.buffer, b"hi");
    assert!(info.only_public);
    assert_eq!(info.size, 123);
    assert_eq!(decoded.unknown_appids, vec![33]);
    assert!(decoded.response_pending);
    assert!(!decoded.meta_data_only);
}

#[test]
fn pics_response_roundtrip() {
    let response = PicsProductInfoResponse {
        apps: vec![PicsAppInfo {
            appid: 480,
            change_number: 999,
            missing_token: true,
            sha: vec![0xaa, 0xbb],
            buffer: b"hello".to_vec(),
            only_public: true,
            size: 5,
        }],
        unknown_appids: vec![1, 2],
        packages: vec![PicsPackageInfo {
            packageid: 3,
            change_number: 4,
            missing_token: true,
            sha: vec![0x01],
            buffer: vec![1, 2],
            size: 2,
        }],
        unknown_packageids: vec![9],
        meta_data_only: true,
        response_pending: true,
        http_min_size: 1024,
        http_host: "cdn.example".into(),
    };
    assert_eq!(
        PicsProductInfoResponse::decode(&response.encode()).unwrap(),
        response
    );
}

fn wrap_in_multi(inner_packet: Vec<u8>) -> Vec<u8> {
    let mut raw = Vec::with_capacity(4 + inner_packet.len());
    raw.extend_from_slice(&(inner_packet.len() as i32).to_le_bytes());
    raw.extend_from_slice(&inner_packet);
    let mut encoder = GzEncoder::new(Vec::new(), Compression::default());
    encoder.write_all(&raw).unwrap();
    let compressed = encoder.finish().unwrap();
    let multi = MultiMessage {
        size_unzipped: raw.len() as u32,
        message_body: compressed,
    };
    encode_packet(EMSG_MULTI, &ProtoHeader::default(), &multi.encode())
}

#[test]
fn multi_message_roundtrips_and_unpacks_gzip_and_raw_payloads() {
    let first = encode_packet(
        EMSG_CLIENT_LOGON_RESPONSE,
        &ProtoHeader::default(),
        &ClientLogonResponse {
            eresult: 1,
            heartbeat_seconds: 0,
        }
        .encode(),
    );
    let second = encode_packet(
        EMSG_CLIENT_PICS_PRODUCT_INFO_RESPONSE,
        &ProtoHeader {
            jobid_target: Some(1),
            ..ProtoHeader::default()
        },
        &PicsProductInfoResponse {
            unknown_appids: vec![480],
            ..PicsProductInfoResponse::default()
        }
        .encode(),
    );
    for size_unzipped_is_set in [true, false] {
        let mut raw = Vec::new();
        for inner in [&first, &second] {
            raw.extend_from_slice(&(inner.len() as i32).to_le_bytes());
            raw.extend_from_slice(inner);
        }
        let multi = if size_unzipped_is_set {
            let mut encoder = GzEncoder::new(Vec::new(), Compression::default());
            encoder.write_all(&raw).unwrap();
            MultiMessage {
                size_unzipped: raw.len() as u32,
                message_body: encoder.finish().unwrap(),
            }
        } else {
            MultiMessage {
                size_unzipped: 0,
                message_body: raw,
            }
        };
        assert_eq!(MultiMessage::decode(&multi.encode()).unwrap(), multi);
        let unpacked = multi.unpack().unwrap();
        assert_eq!(unpacked.len(), 2);
        assert_eq!(unpacked[0].emsg, EMSG_CLIENT_LOGON_RESPONSE);
        assert_eq!(unpacked[1].emsg, EMSG_CLIENT_PICS_PRODUCT_INFO_RESPONSE);
        assert_eq!(unpacked[1].header.jobid_target, Some(1));
    }
}

// ---------------------------------------------------------------------------
// Loopback mock CM
// ---------------------------------------------------------------------------

#[derive(Clone, Default)]
struct Behavior {
    /// 0 means OK (1); any other value is sent as eresult.
    logon_eresult: i32,
    responses: Vec<PicsProductInfoResponse>,
}

struct Mock {
    endpoint: String,
    request_appids: Arc<Mutex<Vec<u32>>>,
    logoff_rx: Option<oneshot::Receiver<()>>,
    join: tokio::task::JoinHandle<()>,
}

async fn start_mock(behavior: Behavior) -> Mock {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = listener.local_addr().unwrap();
    let endpoint = format!("ws://127.0.0.1:{}/cmsocket/", address.port());
    let (logoff_tx, logoff_rx) = oneshot::channel();
    let request_appids = Arc::new(Mutex::new(Vec::new()));
    let recorded = Arc::clone(&request_appids);

    let join = tokio::spawn(async move {
        let Ok((stream, _peer)) = listener.accept().await else {
            return;
        };
        let Ok(mut ws) = accept_async(stream).await else {
            return;
        };
        let mut logoff_tx = Some(logoff_tx);
        loop {
            match ws.next().await {
                Some(Ok(Message::Binary(bytes))) => {
                    let packet = decode_packet(bytes.as_ref()).expect("client packet is protobuf");
                    match packet.emsg {
                        EMSG_CLIENT_HELLO => {
                            let hello = ClientHello::decode(&packet.body).unwrap();
                            assert_eq!(hello, ClientHello::anonymous());
                        }
                        EMSG_CLIENT_LOGON => {
                            let logon = ClientLogon::decode(&packet.body).unwrap();
                            assert_eq!(logon, ClientLogon::anonymous());
                            assert_eq!(packet.header.steamid, Some(ANON_STEAM_ID));
                            let eresult = if behavior.logon_eresult == 0 {
                                1
                            } else {
                                behavior.logon_eresult
                            };
                            let response = ClientLogonResponse {
                                eresult,
                                heartbeat_seconds: 0,
                            }
                            .encode();
                            let reply = encode_packet(
                                EMSG_CLIENT_LOGON_RESPONSE,
                                &ProtoHeader {
                                    steamid: Some(ANON_STEAM_ID),
                                    client_sessionid: Some(-1234),
                                    jobid_target: packet.header.jobid_source,
                                    ..ProtoHeader::default()
                                },
                                &response,
                            );
                            let _ = ws.send(Message::binary(wrap_in_multi(reply))).await;
                        }
                        EMSG_CLIENT_PICS_PRODUCT_INFO_REQUEST => {
                            let request = PicsProductInfoRequest::decode(&packet.body).unwrap();
                            assert_eq!(packet.header.steamid, Some(ANON_STEAM_ID));
                            assert_eq!(packet.header.client_sessionid, Some(-1234));
                            let source_job = packet.header.jobid_source.unwrap_or(0);
                            assert_eq!(source_job, 1);
                            recorded
                                .lock()
                                .unwrap()
                                .extend(request.apps.iter().map(|app| app.appid));
                            for response in &behavior.responses {
                                let reply = encode_packet(
                                    EMSG_CLIENT_PICS_PRODUCT_INFO_RESPONSE,
                                    &ProtoHeader {
                                        jobid_target: Some(source_job),
                                        ..ProtoHeader::default()
                                    },
                                    &response.encode(),
                                );
                                let _ = ws.send(Message::binary(wrap_in_multi(reply))).await;
                            }
                        }
                        EMSG_CLIENT_LOG_OFF => {
                            assert_eq!(packet.header.steamid, Some(ANON_STEAM_ID));
                            assert_eq!(packet.header.client_sessionid, Some(-1234));
                            if let Some(tx) = logoff_tx.take() {
                                let _ = tx.send(());
                            }
                        }
                        other => panic!("unexpected emsg {other} from client"),
                    }
                }
                Some(Ok(Message::Close(_))) => {
                    let _ = ws.close(None).await;
                    break;
                }
                Some(Ok(Message::Ping(payload))) => {
                    let _ = ws.send(Message::Pong(payload)).await;
                }
                Some(Ok(_)) => {}
                Some(Err(_)) | None => break,
            }
        }
    });

    Mock {
        endpoint,
        request_appids,
        logoff_rx: Some(logoff_rx),
        join,
    }
}

async fn expect_clean_logout(mut mock: Mock) {
    tokio::time::timeout(Duration::from_secs(2), mock.logoff_rx.take().unwrap())
        .await
        .expect("ClientLogOff was not sent")
        .expect("mock logoff channel dropped");
    tokio::time::timeout(Duration::from_secs(2), mock.join)
        .await
        .expect("mock server did not finish")
        .expect("mock server task failed");
}

#[tokio::test]
async fn mock_cm_full_fetch_renders_vdf_and_logs_off_cleanly() {
    let mock = start_mock(Behavior {
        logon_eresult: 0,
        responses: vec![PicsProductInfoResponse {
            apps: vec![app_info_480()],
            response_pending: false,
            ..PicsProductInfoResponse::default()
        }],
    })
    .await;

    let text = fetch_text_from(&mock.endpoint, 480, Duration::from_secs(5))
        .await
        .unwrap();
    assert_eq!(text, APP_480_EXPECTED);
    assert_eq!(*mock.request_appids.lock().unwrap(), vec![480]);
    expect_clean_logout(mock).await;
}

#[tokio::test]
async fn mock_cm_accumulates_pending_response_chunks() {
    let mock = start_mock(Behavior {
        logon_eresult: 0,
        responses: vec![
            PicsProductInfoResponse {
                response_pending: true,
                ..PicsProductInfoResponse::default()
            },
            PicsProductInfoResponse {
                apps: vec![app_info_480()],
                response_pending: false,
                ..PicsProductInfoResponse::default()
            },
        ],
    })
    .await;

    let text = fetch_text_from(&mock.endpoint, 480, Duration::from_secs(5))
        .await
        .unwrap();
    assert_eq!(text, APP_480_EXPECTED);
    expect_clean_logout(mock).await;
}

#[tokio::test]
async fn mock_cm_refuses_app_that_needs_an_access_token() {
    let mock = start_mock(Behavior {
        logon_eresult: 0,
        responses: vec![PicsProductInfoResponse {
            apps: vec![PicsAppInfo {
                appid: 480,
                change_number: 1,
                missing_token: true,
                ..PicsAppInfo::default()
            }],
            response_pending: false,
            ..PicsProductInfoResponse::default()
        }],
    })
    .await;

    let error = fetch_text_from(&mock.endpoint, 480, Duration::from_secs(5))
        .await
        .unwrap_err();
    let PicsError::Refused(message) = error else {
        panic!("expected a refusal, got {error:?}");
    };
    assert!(message.contains("needs an access token"), "{message}");
    assert!(
        message.contains("anonymous session never gets one"),
        "{message}"
    );
    expect_clean_logout(mock).await;
}

#[tokio::test]
async fn mock_cm_refuses_unknown_app_info() {
    let mock = start_mock(Behavior {
        logon_eresult: 0,
        responses: vec![PicsProductInfoResponse {
            unknown_appids: vec![480],
            response_pending: false,
            ..PicsProductInfoResponse::default()
        }],
    })
    .await;

    let error = fetch_text_from(&mock.endpoint, 480, Duration::from_secs(5))
        .await
        .unwrap_err();
    let PicsError::Refused(message) = error else {
        panic!("expected a refusal, got {error:?}");
    };
    assert_eq!(
        message,
        "PICS returned no app info for 480. If the app id is right, this is usually a title whose metadata is not public."
    );
    expect_clean_logout(mock).await;
}

#[tokio::test]
async fn mock_cm_login_failure_is_refused_before_a_request() {
    let mut mock = start_mock(Behavior {
        logon_eresult: 5,
        responses: vec![],
    })
    .await;

    let error = fetch_text_from(&mock.endpoint, 480, Duration::from_secs(5))
        .await
        .unwrap_err();
    let PicsError::Refused(message) = error else {
        panic!("expected a refusal, got {error:?}");
    };
    assert!(
        message.starts_with("anonymous PICS login failed:"),
        "{message}"
    );
    assert!(message.contains("eresult 5"), "{message}");
    assert!(mock.request_appids.lock().unwrap().is_empty());
    mock.logoff_rx.take();
    tokio::time::timeout(Duration::from_secs(2), mock.join)
        .await
        .expect("mock server did not finish")
        .expect("mock server task failed");
}

#[tokio::test]
async fn mock_cm_timeout_refuses_and_still_logs_off() {
    let mock = start_mock(Behavior {
        logon_eresult: 0,
        responses: vec![],
    })
    .await;

    let started = std::time::Instant::now();
    let error = fetch_text_from(&mock.endpoint, 480, Duration::from_millis(150))
        .await
        .unwrap_err();
    let elapsed = started.elapsed();
    let PicsError::Refused(message) = error else {
        panic!("expected a refusal, got {error:?}");
    };
    assert!(message.contains("PICS request for 480 failed"), "{message}");
    assert!(message.contains("timed out"), "{message}");
    assert!(elapsed < Duration::from_secs(3), "timeout took {elapsed:?}");
    expect_clean_logout(mock).await;
}

#[tokio::test]
async fn mock_cm_malformed_app_buffer_is_refused() {
    let mock = start_mock(Behavior {
        logon_eresult: 0,
        responses: vec![PicsProductInfoResponse {
            apps: vec![PicsAppInfo {
                appid: 480,
                change_number: 1,
                missing_token: false,
                sha: vec![],
                buffer: b"\"appinfo\"\n{\n\t\"common\"\n\t{\n\t\t\"name\"\t\t\"unclosed\"\n"
                    .to_vec(),
                only_public: false,
                size: 64,
            }],
            response_pending: false,
            ..PicsProductInfoResponse::default()
        }],
    })
    .await;

    let error = fetch_text_from(&mock.endpoint, 480, Duration::from_secs(5))
        .await
        .unwrap_err();
    let PicsError::Refused(message) = error else {
        panic!("expected a refusal, got {error:?}");
    };
    assert!(
        message.starts_with("PICS request for 480 failed:"),
        "{message}"
    );
    assert!(message.contains("never closed"), "{message}");
    expect_clean_logout(mock).await;
}

#[tokio::test]
async fn invalid_app_id_is_refused_without_connecting() {
    assert_eq!(
        fetch_text_from("ws://127.0.0.1:1/cmsocket/", 0, Duration::from_secs(1))
            .await
            .unwrap_err(),
        PicsError::InvalidAppId(0)
    );
    assert_eq!(
        fetch_text_from("ws://127.0.0.1:1/cmsocket/", -5, Duration::from_secs(1))
            .await
            .unwrap_err(),
        PicsError::InvalidAppId(-5)
    );
    assert_eq!(
        fetch_text_with_timeout(-1, Duration::from_secs(1))
            .await
            .unwrap_err(),
        PicsError::InvalidAppId(-1)
    );
}

#[tokio::test]
async fn connect_failure_is_refused() {
    let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    let port = listener.local_addr().unwrap().port();
    drop(listener);
    let endpoint = format!("ws://127.0.0.1:{port}/cmsocket/");
    let error = fetch_text_from(&endpoint, 480, Duration::from_secs(2))
        .await
        .unwrap_err();
    let PicsError::Refused(message) = error else {
        panic!("expected a refusal, got {error:?}");
    };
    assert!(
        message.starts_with("anonymous PICS login failed:"),
        "{message}"
    );
}

#[test]
fn default_timeout_is_sixty_seconds() {
    assert_eq!(DEFAULT_TIMEOUT, Duration::from_secs(60));
}
