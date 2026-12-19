//! Minimal protobuf wire codec and the Steam CM messages this crate needs.
//!
//! Field numbers and the 0x80000000 protobuf-EMsg bit match SteamKit2 and the
//! protobuf definitions Steam ships (`steammessages_base.proto`,
//! `steammessages_clientserver_login.proto`,
//! `steammessages_clientserver_appinfo.proto`). Only the fields on this path
//! are encoded/decoded; unknown fields are skipped.

/// An anonymous Public SteamID (`SteamID(type='AnonUser', universe='Public')`).
pub const ANON_STEAM_ID: u64 = 0x01A0_0000_0000_0000;

/// Bit set on an EMsg number when its packet carries a protobuf header.
pub const PROTO_MASK: u32 = 0x8000_0000;

pub const EMSG_MULTI: u32 = 1;
pub const EMSG_CLIENT_LOG_OFF: u32 = 706;
pub const EMSG_CLIENT_LOGON: u32 = 5514;
pub const EMSG_CLIENT_HELLO: u32 = 9805;
pub const EMSG_CLIENT_LOGON_RESPONSE: u32 = 751;
pub const EMSG_CLIENT_PICS_PRODUCT_INFO_REQUEST: u32 = 8903;
pub const EMSG_CLIENT_PICS_PRODUCT_INFO_RESPONSE: u32 = 8904;

/// A protobuf wire value, borrowed from the encoded message.
#[derive(Debug, Clone, PartialEq)]
pub enum Field<'a> {
    Varint(u64),
    Fixed64(u64),
    Bytes(&'a [u8]),
    Fixed32(u32),
}

fn read_varint(data: &[u8], at: &mut usize) -> Result<u64, String> {
    let mut value = 0u64;
    let mut shift = 0u32;
    for _ in 0..10 {
        let byte = *data
            .get(*at)
            .ok_or_else(|| "protobuf varint ran off the end".to_string())?;
        *at += 1;
        value |= u64::from(byte & 0x7f) << shift;
        if byte & 0x80 == 0 {
            return Ok(value);
        }
        shift += 7;
    }
    Err("protobuf varint is longer than 10 bytes".into())
}

fn take<const N: usize>(data: &[u8], at: &mut usize) -> Result<[u8; N], String> {
    let end = at
        .checked_add(N)
        .ok_or_else(|| "protobuf offset overflow".to_string())?;
    if end > data.len() {
        return Err("protobuf fixed-width value ran off the end".into());
    }
    let mut out = [0u8; N];
    out.copy_from_slice(&data[*at..end]);
    *at = end;
    Ok(out)
}

/// Decode one protobuf message into its `(field_number, value)` pairs.
pub fn parse_fields(data: &[u8]) -> Result<Vec<(u32, Field<'_>)>, String> {
    let mut at = 0usize;
    let mut out = Vec::new();
    while at < data.len() {
        let key = read_varint(data, &mut at)?;
        let number = (key >> 3) as u32;
        let wire = (key & 7) as u32;
        if number == 0 {
            return Err("protobuf field number 0 is not valid".into());
        }
        let value = match wire {
            0 => Field::Varint(read_varint(data, &mut at)?),
            1 => Field::Fixed64(u64::from_le_bytes(take::<8>(data, &mut at)?)),
            2 => {
                let length = read_varint(data, &mut at)?;
                let length = usize::try_from(length)
                    .map_err(|_| "protobuf length field is too large".to_string())?;
                let end = at
                    .checked_add(length)
                    .ok_or_else(|| "protobuf length field overflow".to_string())?;
                if end > data.len() {
                    return Err("protobuf length-delimited field ran off the end".into());
                }
                let bytes = &data[at..end];
                at = end;
                Field::Bytes(bytes)
            }
            5 => Field::Fixed32(u32::from_le_bytes(take::<4>(data, &mut at)?)),
            other => return Err(format!("unsupported protobuf wire type {other}")),
        };
        out.push((number, value));
    }
    Ok(out)
}

/// A protobuf message writer.
#[derive(Debug, Default)]
pub struct ProtoWriter {
    buf: Vec<u8>,
}

fn write_varint(buf: &mut Vec<u8>, mut value: u64) {
    loop {
        if value < 0x80 {
            buf.push(value as u8);
            return;
        }
        buf.push(((value as u8) & 0x7f) | 0x80);
        value >>= 7;
    }
}

impl ProtoWriter {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn into_bytes(self) -> Vec<u8> {
        self.buf
    }

    fn key(&mut self, field: u32, wire: u32) {
        write_varint(&mut self.buf, (u64::from(field) << 3) | u64::from(wire));
    }

    pub fn varint(&mut self, field: u32, value: u64) {
        self.key(field, 0);
        write_varint(&mut self.buf, value);
    }

    pub fn int32(&mut self, field: u32, value: i32) {
        self.varint(field, value as i64 as u64);
    }

    pub fn boolean(&mut self, field: u32, value: bool) {
        self.varint(field, u64::from(value));
    }

    pub fn fixed64(&mut self, field: u32, value: u64) {
        self.key(field, 1);
        self.buf.extend_from_slice(&value.to_le_bytes());
    }

    pub fn bytes(&mut self, field: u32, value: &[u8]) {
        self.key(field, 2);
        write_varint(&mut self.buf, value.len() as u64);
        self.buf.extend_from_slice(value);
    }

    pub fn string(&mut self, field: u32, value: &str) {
        self.bytes(field, value.as_bytes());
    }

    pub fn message(&mut self, field: u32, body: &[u8]) {
        self.bytes(field, body);
    }
}

fn expect_varint(field: Field<'_>, what: &str) -> Result<u64, String> {
    match field {
        Field::Varint(value) => Ok(value),
        other => Err(format!("{what} has wrong wire type: {other:?}")),
    }
}

fn expect_fixed64(field: Field<'_>, what: &str) -> Result<u64, String> {
    match field {
        Field::Fixed64(value) => Ok(value),
        other => Err(format!("{what} has wrong wire type: {other:?}")),
    }
}

fn expect_bytes<'a>(field: Field<'a>, what: &str) -> Result<&'a [u8], String> {
    match field {
        Field::Bytes(value) => Ok(value),
        other => Err(format!("{what} has wrong wire type: {other:?}")),
    }
}

fn string_from(bytes: &[u8]) -> String {
    String::from_utf8_lossy(bytes).into_owned()
}

/// `CMsgProtoBufHeader` (`steammessages_base.proto`), fields this path uses.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct ProtoHeader {
    pub steamid: Option<u64>,
    pub client_sessionid: Option<i32>,
    pub jobid_source: Option<u64>,
    pub jobid_target: Option<u64>,
    pub target_job_name: Option<String>,
    pub eresult: Option<i32>,
    pub error_message: Option<String>,
}

impl ProtoHeader {
    pub fn encode(&self) -> Vec<u8> {
        let mut writer = ProtoWriter::new();
        if let Some(steamid) = self.steamid {
            writer.fixed64(1, steamid);
        }
        if let Some(sessionid) = self.client_sessionid {
            writer.int32(2, sessionid);
        }
        if let Some(jobid) = self.jobid_source {
            writer.fixed64(10, jobid);
        }
        if let Some(jobid) = self.jobid_target {
            writer.fixed64(11, jobid);
        }
        if let Some(name) = &self.target_job_name {
            writer.string(12, name);
        }
        if let Some(eresult) = self.eresult {
            writer.int32(13, eresult);
        }
        if let Some(message) = &self.error_message {
            writer.string(14, message);
        }
        writer.into_bytes()
    }

    pub fn decode(data: &[u8]) -> Result<Self, String> {
        let mut header = Self::default();
        for (number, field) in parse_fields(data)? {
            match number {
                1 => header.steamid = Some(expect_fixed64(field, "header.steamid")?),
                2 => {
                    header.client_sessionid =
                        Some(expect_varint(field, "header.client_sessionid")? as i32)
                }
                10 => header.jobid_source = Some(expect_fixed64(field, "header.jobid_source")?),
                11 => header.jobid_target = Some(expect_fixed64(field, "header.jobid_target")?),
                12 => {
                    header.target_job_name =
                        Some(string_from(expect_bytes(field, "header.target_job_name")?))
                }
                13 => header.eresult = Some(expect_varint(field, "header.eresult")? as i32),
                14 => {
                    header.error_message =
                        Some(string_from(expect_bytes(field, "header.error_message")?))
                }
                _ => {}
            }
        }
        Ok(header)
    }
}

/// One protobuf-framed Steam message: EMsg (with proto bit), header, body.
#[derive(Debug, Clone, PartialEq)]
pub struct Packet {
    pub emsg: u32,
    pub header: ProtoHeader,
    pub body: Vec<u8>,
}

/// `MsgHdrProtoBuf` framing: `<u32 emsg|PROTO_MASK><u32 header_len><header><body>`.
pub fn encode_packet(emsg: u32, header: &ProtoHeader, body: &[u8]) -> Vec<u8> {
    let encoded_header = header.encode();
    let mut out = Vec::with_capacity(8 + encoded_header.len() + body.len());
    out.extend_from_slice(&(emsg | PROTO_MASK).to_le_bytes());
    out.extend_from_slice(&(encoded_header.len() as u32).to_le_bytes());
    out.extend_from_slice(&encoded_header);
    out.extend_from_slice(body);
    out
}

pub fn decode_packet(data: &[u8]) -> Result<Packet, String> {
    if data.len() < 8 {
        return Err("Steam packet is shorter than its 8-byte header".into());
    }
    let raw = u32::from_le_bytes([data[0], data[1], data[2], data[3]]);
    if raw & PROTO_MASK == 0 {
        // A non-protobuf struct message: hand it back opaque so callers can
        // ignore emsgs they do not know instead of failing the session.
        return Ok(Packet {
            emsg: raw,
            header: ProtoHeader::default(),
            body: data[4..].to_vec(),
        });
    }
    let header_len = u32::from_le_bytes([data[4], data[5], data[6], data[7]]) as usize;
    let body_at = 8usize
        .checked_add(header_len)
        .ok_or_else(|| "Steam packet header length overflow".to_string())?;
    if body_at > data.len() {
        return Err("Steam packet header length runs past the packet".into());
    }
    let header = ProtoHeader::decode(&data[8..body_at])?;
    Ok(Packet {
        emsg: raw & !PROTO_MASK,
        header,
        body: data[body_at..].to_vec(),
    })
}

/// `CMsgMulti` (`steammessages_base.proto`): one or more length-prefixed Steam
/// packets, gzip-compressed when `size_unzipped` is non-zero.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct MultiMessage {
    pub size_unzipped: u32,
    pub message_body: Vec<u8>,
}

impl MultiMessage {
    pub fn encode(&self) -> Vec<u8> {
        let mut writer = ProtoWriter::new();
        if self.size_unzipped != 0 {
            writer.varint(1, u64::from(self.size_unzipped));
        }
        if !self.message_body.is_empty() {
            writer.bytes(2, &self.message_body);
        }
        writer.into_bytes()
    }

    pub fn decode(data: &[u8]) -> Result<Self, String> {
        let mut message = Self::default();
        for (number, field) in parse_fields(data)? {
            match number {
                1 => {
                    message.size_unzipped =
                        expect_varint(field, "MultiMessage.size_unzipped")? as u32
                }
                2 => {
                    message.message_body =
                        expect_bytes(field, "MultiMessage.message_body")?.to_vec()
                }
                _ => {}
            }
        }
        Ok(message)
    }

    /// Unpack the inner Steam packets (each preceded by an i32 LE length).
    pub fn unpack(&self) -> Result<Vec<Packet>, String> {
        let raw: Vec<u8> = if self.size_unzipped > 0 {
            let mut decoder = flate2::read::GzDecoder::new(self.message_body.as_slice());
            let mut out = Vec::new();
            std::io::Read::read_to_end(&mut decoder, &mut out)
                .map_err(|error| format!("CMsgMulti payload did not gunzip: {error}"))?;
            if out.len() != self.size_unzipped as usize {
                return Err(format!(
                    "CMsgMulti size mismatch: header {}, payload {}",
                    self.size_unzipped,
                    out.len()
                ));
            }
            out
        } else {
            self.message_body.clone()
        };

        let mut packets = Vec::new();
        let mut at = 0usize;
        while at < raw.len() {
            if at + 4 > raw.len() {
                return Err("CMsgMulti inner length ran off the end".into());
            }
            let length = i32::from_le_bytes([raw[at], raw[at + 1], raw[at + 2], raw[at + 3]]);
            if length <= 0 {
                return Err(format!(
                    "CMsgMulti inner packet length {length} is not positive"
                ));
            }
            let length = length as usize;
            let start = at + 4;
            let end = start
                .checked_add(length)
                .ok_or_else(|| "CMsgMulti inner packet length overflow".to_string())?;
            if end > raw.len() {
                return Err("CMsgMulti inner packet ran off the end".into());
            }
            packets.push(decode_packet(&raw[start..end])?);
            at = end;
        }
        Ok(packets)
    }
}

/// `CMsgClientHello` (`steammessages_clientserver_login.proto`).
/// SteamKit2 sends this before logon on every fresh connection.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ClientHello {
    pub protocol_version: u32,
}

impl ClientHello {
    pub fn anonymous() -> Self {
        Self {
            protocol_version: ClientLogon::PROTOCOL_VERSION,
        }
    }

    pub fn encode(&self) -> Vec<u8> {
        let mut writer = ProtoWriter::new();
        if self.protocol_version != 0 {
            writer.varint(1, u64::from(self.protocol_version));
        }
        writer.into_bytes()
    }

    pub fn decode(data: &[u8]) -> Result<Self, String> {
        let mut message = Self {
            protocol_version: 0,
        };
        for (number, field) in parse_fields(data)? {
            if number == 1 {
                message.protocol_version =
                    expect_varint(field, "ClientHello.protocol_version")? as u32;
            }
        }
        Ok(message)
    }
}

/// `CMsgClientLogon` (`steammessages_clientserver_login.proto`).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ClientLogon {
    pub protocol_version: u32,
    pub client_package_version: u32,
}

impl ClientLogon {
    pub const PROTOCOL_VERSION: u32 = 65580;
    pub const CLIENT_PACKAGE_VERSION: u32 = 1_561_159_470;

    pub fn anonymous() -> Self {
        Self {
            protocol_version: Self::PROTOCOL_VERSION,
            client_package_version: Self::CLIENT_PACKAGE_VERSION,
        }
    }

    pub fn encode(&self) -> Vec<u8> {
        let mut writer = ProtoWriter::new();
        if self.protocol_version != 0 {
            writer.varint(1, u64::from(self.protocol_version));
        }
        if self.client_package_version != 0 {
            writer.varint(5, u64::from(self.client_package_version));
        }
        writer.into_bytes()
    }

    pub fn decode(data: &[u8]) -> Result<Self, String> {
        let mut message = Self {
            protocol_version: 0,
            client_package_version: 0,
        };
        for (number, field) in parse_fields(data)? {
            match number {
                1 => {
                    message.protocol_version =
                        expect_varint(field, "ClientLogon.protocol_version")? as u32
                }
                5 => {
                    message.client_package_version =
                        expect_varint(field, "ClientLogon.client_package_version")? as u32
                }
                _ => {}
            }
        }
        Ok(message)
    }
}

/// `CMsgClientLogonResponse`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ClientLogonResponse {
    pub eresult: i32,
    pub heartbeat_seconds: i32,
}

impl ClientLogonResponse {
    pub fn encode(&self) -> Vec<u8> {
        let mut writer = ProtoWriter::new();
        writer.int32(1, self.eresult);
        if self.heartbeat_seconds != 0 {
            writer.int32(3, self.heartbeat_seconds);
        }
        writer.into_bytes()
    }

    pub fn decode(data: &[u8]) -> Result<Self, String> {
        // The proto default for eresult is 2 (Fail), so an absent field is a
        // failure rather than success.
        let mut message = Self {
            eresult: 2,
            heartbeat_seconds: 0,
        };
        for (number, field) in parse_fields(data)? {
            match number {
                1 => message.eresult = expect_varint(field, "ClientLogonResponse.eresult")? as i32,
                3 => {
                    message.heartbeat_seconds =
                        expect_varint(field, "ClientLogonResponse.heartbeat_seconds")? as i32
                }
                _ => {}
            }
        }
        Ok(message)
    }
}

/// `CMsgClientPICSProductInfoRequest.AppInfo`.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct PicsAppRequest {
    pub appid: u32,
    pub access_token: u64,
}

impl PicsAppRequest {
    pub fn encode(&self) -> Vec<u8> {
        let mut writer = ProtoWriter::new();
        if self.appid != 0 {
            writer.varint(1, u64::from(self.appid));
        }
        if self.access_token != 0 {
            writer.varint(2, self.access_token);
        }
        writer.into_bytes()
    }

    pub fn decode(data: &[u8]) -> Result<Self, String> {
        let mut message = Self::default();
        for (number, field) in parse_fields(data)? {
            match number {
                1 => message.appid = expect_varint(field, "PicsAppRequest.appid")? as u32,
                2 => message.access_token = expect_varint(field, "PicsAppRequest.access_token")?,
                _ => {}
            }
        }
        Ok(message)
    }
}

/// `CMsgClientPICSProductInfoRequest.PackageInfo`.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct PicsPackageRequest {
    pub packageid: u32,
    pub access_token: u64,
}

impl PicsPackageRequest {
    pub fn encode(&self) -> Vec<u8> {
        let mut writer = ProtoWriter::new();
        if self.packageid != 0 {
            writer.varint(1, u64::from(self.packageid));
        }
        if self.access_token != 0 {
            writer.varint(2, self.access_token);
        }
        writer.into_bytes()
    }

    pub fn decode(data: &[u8]) -> Result<Self, String> {
        let mut message = Self::default();
        for (number, field) in parse_fields(data)? {
            match number {
                1 => {
                    message.packageid = expect_varint(field, "PicsPackageRequest.packageid")? as u32
                }
                2 => {
                    message.access_token = expect_varint(field, "PicsPackageRequest.access_token")?
                }
                _ => {}
            }
        }
        Ok(message)
    }
}

/// `CMsgClientPICSProductInfoRequest`.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct PicsProductInfoRequest {
    pub packages: Vec<PicsPackageRequest>,
    pub apps: Vec<PicsAppRequest>,
    pub meta_data_only: bool,
    pub num_prev_failed: u32,
    pub supports_package_tokens: u32,
    pub sequence_number: u32,
    pub single_response: bool,
}

impl PicsProductInfoRequest {
    /// A request for one app's public info, as an anonymous session asks it.
    pub fn for_app(appid: u32) -> Self {
        Self {
            packages: Vec::new(),
            apps: vec![PicsAppRequest {
                appid,
                access_token: 0,
            }],
            meta_data_only: false,
            num_prev_failed: 0,
            supports_package_tokens: 1,
            sequence_number: 0,
            single_response: false,
        }
    }

    pub fn encode(&self) -> Vec<u8> {
        let mut writer = ProtoWriter::new();
        for package in &self.packages {
            writer.message(1, &package.encode());
        }
        for app in &self.apps {
            writer.message(2, &app.encode());
        }
        if self.meta_data_only {
            writer.boolean(3, true);
        }
        if self.num_prev_failed != 0 {
            writer.varint(4, u64::from(self.num_prev_failed));
        }
        if self.supports_package_tokens != 0 {
            writer.varint(5, u64::from(self.supports_package_tokens));
        }
        if self.sequence_number != 0 {
            writer.varint(6, u64::from(self.sequence_number));
        }
        if self.single_response {
            writer.boolean(7, true);
        }
        writer.into_bytes()
    }

    pub fn decode(data: &[u8]) -> Result<Self, String> {
        let mut message = Self::default();
        for (number, field) in parse_fields(data)? {
            match number {
                1 => message
                    .packages
                    .push(PicsPackageRequest::decode(expect_bytes(
                        field,
                        "PicsProductInfoRequest.packages",
                    )?)?),
                2 => message.apps.push(PicsAppRequest::decode(expect_bytes(
                    field,
                    "PicsProductInfoRequest.apps",
                )?)?),
                3 => {
                    message.meta_data_only =
                        expect_varint(field, "PicsProductInfoRequest.meta_data_only")? != 0
                }
                4 => {
                    message.num_prev_failed =
                        expect_varint(field, "PicsProductInfoRequest.num_prev_failed")? as u32
                }
                5 => {
                    message.supports_package_tokens =
                        expect_varint(field, "PicsProductInfoRequest.supports_package_tokens")?
                            as u32
                }
                6 => {
                    message.sequence_number =
                        expect_varint(field, "PicsProductInfoRequest.sequence_number")? as u32
                }
                7 => {
                    message.single_response =
                        expect_varint(field, "PicsProductInfoRequest.single_response")? != 0
                }
                _ => {}
            }
        }
        Ok(message)
    }
}

/// `CMsgClientPICSProductInfoResponse.AppInfo`.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct PicsAppInfo {
    pub appid: u32,
    pub change_number: u32,
    pub missing_token: bool,
    pub sha: Vec<u8>,
    pub buffer: Vec<u8>,
    pub only_public: bool,
    pub size: u32,
}

impl PicsAppInfo {
    pub fn encode(&self) -> Vec<u8> {
        let mut writer = ProtoWriter::new();
        if self.appid != 0 {
            writer.varint(1, u64::from(self.appid));
        }
        if self.change_number != 0 {
            writer.varint(2, u64::from(self.change_number));
        }
        if self.missing_token {
            writer.boolean(3, true);
        }
        if !self.sha.is_empty() {
            writer.bytes(4, &self.sha);
        }
        if !self.buffer.is_empty() {
            writer.bytes(5, &self.buffer);
        }
        if self.only_public {
            writer.boolean(6, true);
        }
        if self.size != 0 {
            writer.varint(7, u64::from(self.size));
        }
        writer.into_bytes()
    }

    pub fn decode(data: &[u8]) -> Result<Self, String> {
        let mut message = Self::default();
        for (number, field) in parse_fields(data)? {
            match number {
                1 => message.appid = expect_varint(field, "PicsAppInfo.appid")? as u32,
                2 => {
                    message.change_number =
                        expect_varint(field, "PicsAppInfo.change_number")? as u32
                }
                3 => {
                    message.missing_token = expect_varint(field, "PicsAppInfo.missing_token")? != 0
                }
                4 => message.sha = expect_bytes(field, "PicsAppInfo.sha")?.to_vec(),
                5 => message.buffer = expect_bytes(field, "PicsAppInfo.buffer")?.to_vec(),
                6 => message.only_public = expect_varint(field, "PicsAppInfo.only_public")? != 0,
                7 => message.size = expect_varint(field, "PicsAppInfo.size")? as u32,
                _ => {}
            }
        }
        Ok(message)
    }
}

/// `CMsgClientPICSProductInfoResponse.PackageInfo`.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct PicsPackageInfo {
    pub packageid: u32,
    pub change_number: u32,
    pub missing_token: bool,
    pub sha: Vec<u8>,
    pub buffer: Vec<u8>,
    pub size: u32,
}

impl PicsPackageInfo {
    pub fn encode(&self) -> Vec<u8> {
        let mut writer = ProtoWriter::new();
        if self.packageid != 0 {
            writer.varint(1, u64::from(self.packageid));
        }
        if self.change_number != 0 {
            writer.varint(2, u64::from(self.change_number));
        }
        if self.missing_token {
            writer.boolean(3, true);
        }
        if !self.sha.is_empty() {
            writer.bytes(4, &self.sha);
        }
        if !self.buffer.is_empty() {
            writer.bytes(5, &self.buffer);
        }
        if self.size != 0 {
            writer.varint(6, u64::from(self.size));
        }
        writer.into_bytes()
    }

    pub fn decode(data: &[u8]) -> Result<Self, String> {
        let mut message = Self::default();
        for (number, field) in parse_fields(data)? {
            match number {
                1 => message.packageid = expect_varint(field, "PicsPackageInfo.packageid")? as u32,
                2 => {
                    message.change_number =
                        expect_varint(field, "PicsPackageInfo.change_number")? as u32
                }
                3 => {
                    message.missing_token =
                        expect_varint(field, "PicsPackageInfo.missing_token")? != 0
                }
                4 => message.sha = expect_bytes(field, "PicsPackageInfo.sha")?.to_vec(),
                5 => message.buffer = expect_bytes(field, "PicsPackageInfo.buffer")?.to_vec(),
                6 => message.size = expect_varint(field, "PicsPackageInfo.size")? as u32,
                _ => {}
            }
        }
        Ok(message)
    }
}

/// `CMsgClientPICSProductInfoResponse`.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct PicsProductInfoResponse {
    pub apps: Vec<PicsAppInfo>,
    pub unknown_appids: Vec<u32>,
    pub packages: Vec<PicsPackageInfo>,
    pub unknown_packageids: Vec<u32>,
    pub meta_data_only: bool,
    pub response_pending: bool,
    pub http_min_size: u32,
    pub http_host: String,
}

impl PicsProductInfoResponse {
    pub fn encode(&self) -> Vec<u8> {
        let mut writer = ProtoWriter::new();
        for app in &self.apps {
            writer.message(1, &app.encode());
        }
        for appid in &self.unknown_appids {
            writer.varint(2, u64::from(*appid));
        }
        for package in &self.packages {
            writer.message(3, &package.encode());
        }
        for packageid in &self.unknown_packageids {
            writer.varint(4, u64::from(*packageid));
        }
        if self.meta_data_only {
            writer.boolean(5, true);
        }
        if self.response_pending {
            writer.boolean(6, true);
        }
        if self.http_min_size != 0 {
            writer.varint(7, u64::from(self.http_min_size));
        }
        if !self.http_host.is_empty() {
            writer.string(8, &self.http_host);
        }
        writer.into_bytes()
    }

    pub fn decode(data: &[u8]) -> Result<Self, String> {
        let mut message = Self::default();
        for (number, field) in parse_fields(data)? {
            match number {
                1 => message.apps.push(PicsAppInfo::decode(expect_bytes(
                    field,
                    "PicsProductInfoResponse.apps",
                )?)?),
                2 => match field {
                    Field::Varint(appid) => message.unknown_appids.push(appid as u32),
                    Field::Bytes(packed) => {
                        let mut at = 0usize;
                        while at < packed.len() {
                            message
                                .unknown_appids
                                .push(read_varint(packed, &mut at)? as u32);
                        }
                    }
                    other => {
                        return Err(format!(
                            "PicsProductInfoResponse.unknown_appids has wrong wire type: {other:?}"
                        ));
                    }
                },
                3 => message.packages.push(PicsPackageInfo::decode(expect_bytes(
                    field,
                    "PicsProductInfoResponse.packages",
                )?)?),
                4 => match field {
                    Field::Varint(packageid) => message.unknown_packageids.push(packageid as u32),
                    Field::Bytes(packed) => {
                        let mut at = 0usize;
                        while at < packed.len() {
                            message
                                .unknown_packageids
                                .push(read_varint(packed, &mut at)? as u32);
                        }
                    }
                    other => {
                        return Err(format!(
                            "PicsProductInfoResponse.unknown_packageids has wrong wire type: {other:?}"
                        ));
                    }
                },
                5 => {
                    message.meta_data_only =
                        expect_varint(field, "PicsProductInfoResponse.meta_data_only")? != 0
                }
                6 => {
                    message.response_pending =
                        expect_varint(field, "PicsProductInfoResponse.response_pending")? != 0
                }
                7 => {
                    message.http_min_size =
                        expect_varint(field, "PicsProductInfoResponse.http_min_size")? as u32
                }
                8 => {
                    message.http_host =
                        string_from(expect_bytes(field, "PicsProductInfoResponse.http_host")?)
                }
                _ => {}
            }
        }
        Ok(message)
    }
}
