#![allow(clippy::too_many_arguments)]
pub mod port;

pub mod support {
    use serde_json::{Map, Value, json};

    pub fn is_py_space(c: char) -> bool {
        matches!(c, '\t' | '\n' | '\u{0b}' | '\u{0c}' | '\r' | ' ' | '\u{1c}'..='\u{1f}'
        | '\u{85}' | '\u{a0}' | '\u{1680}' | '\u{2000}'..='\u{200a}'
        | '\u{2028}' | '\u{2029}' | '\u{202f}' | '\u{205f}' | '\u{3000}')
    }

    #[cfg(windows)]
    fn normalize_path(spec: &str) -> String {
        let rooted = spec.starts_with('/') || spec.starts_with('\\');
        let mut parts: Vec<&str> = Vec::new();
        for seg in spec.split(['/', '\\']) {
            if seg.is_empty() {
                continue;
            }
            if seg == "." {
                continue;
            }
            parts.push(seg);
        }
        if rooted {
            if parts.is_empty() {
                "\\".to_string()
            } else {
                format!("\\{}", parts.join("\\"))
            }
        } else if parts.is_empty() {
            ".".to_string()
        } else {
            parts.join("\\")
        }
    }

    #[cfg(not(windows))]
    fn normalize_path(spec: &str) -> String {
        if spec.is_empty() {
            ".".to_string()
        } else {
            spec.to_string()
        }
    }

    #[allow(clippy::collapsible_if)]
    pub fn py_expanduser(spec: &str) -> Result<String, String> {
        let expanded = if let Some(rest) = spec.strip_prefix('~') {
            if rest.is_empty() || rest.starts_with('/') || rest.starts_with('\\') {
                let home = std::env::var("USERPROFILE")
                    .or_else(|_| std::env::var("HOME"))
                    .or_else(|_| {
                        let drive = std::env::var("HOMEDRIVE").unwrap_or_default();
                        let path = std::env::var("HOMEPATH").unwrap_or_default();
                        Ok(format!("{drive}{path}"))
                    })
                    .map_err(|e: std::env::VarError| e.to_string())?;
                if rest.is_empty() {
                    home
                } else {
                    let rest = rest.trim_start_matches(['/', '\\']);
                    format!("{}/{}", home.trim_end_matches(['/', '\\']), rest)
                }
            } else {
                spec.to_string()
            }
        } else {
            spec.to_string()
        };
        Ok(normalize_path(&expanded))
    }

    pub fn py_path_str(spec: &str) -> Result<String, String> {
        Ok(normalize_path(spec))
    }

    pub fn py_path_join(base: &str, parts: &[&str]) -> Result<String, String> {
        let mut s = base.to_string();
        for part in parts {
            // A bare drive (`C:` or `::`) joins its next part without a separator.
            let drive_only = s == "::"
                || (s.len() == 2
                    && s.as_bytes()[0].is_ascii_alphabetic()
                    && s.as_bytes()[1] == b':');
            if !s.is_empty() && !drive_only && !s.ends_with('/') && !s.ends_with('\\') {
                s.push('/');
            }
            s.push_str(part);
        }
        Ok(normalize_path(&s))
    }

    pub fn py_path_name(spec: &str) -> String {
        let n = normalize_path(spec);
        std::path::Path::new(&n)
            .file_name()
            .map(|s| s.to_string_lossy().into_owned())
            .unwrap_or_default()
    }

    pub fn py_path_stem(spec: &str) -> String {
        let n = normalize_path(spec);
        std::path::Path::new(&n)
            .file_stem()
            .map(|s| s.to_string_lossy().into_owned())
            .unwrap_or_default()
    }

    pub fn py_path_parent(spec: &str) -> String {
        let n = normalize_path(spec);
        if n == "\\" || n == "." {
            return n;
        }
        std::path::Path::new(&n)
            .parent()
            .map(|p| {
                let s = p.to_string_lossy().into_owned();
                if s.is_empty() { ".".to_string() } else { s }
            })
            .unwrap_or_else(|| ".".to_string())
    }

    pub fn py_path_parents(spec: &str, count: usize) -> Vec<String> {
        let n = normalize_path(spec);
        if n == "\\" || n == "." {
            return Vec::new();
        }
        let parts: Vec<&str> = n.split('\\').collect();
        let mut out = Vec::new();
        for i in (1..parts.len()).rev() {
            out.push(parts[..i].join("\\"));
        }
        out.push(".".to_string());
        out.truncate(count);
        out
    }

    pub fn py_read_text(path: &str, replace: bool) -> Result<String, String> {
        let bytes = std::fs::read(path).map_err(|e| e.to_string())?;
        if replace {
            Ok(String::from_utf8_lossy(&bytes).into_owned())
        } else {
            match String::from_utf8(bytes.clone()) {
                Ok(s) => Ok(s),
                Err(_) => {
                    let mut out = String::new();
                    let mut i = 0usize;
                    while i < bytes.len() {
                        match std::str::from_utf8(&bytes[i..]) {
                            Ok(s) => {
                                out.push_str(s);
                                break;
                            }
                            Err(e) => {
                                let valid = e.valid_up_to();
                                if valid > 0 {
                                    out.push_str(
                                        std::str::from_utf8(&bytes[i..i + valid]).unwrap_or(""),
                                    );
                                    i += valid;
                                }
                                i += 1;
                            }
                        }
                    }
                    Ok(out)
                }
            }
        }
    }

    // ------------------------------------------------------------------ KeyValues
    #[derive(Clone)]
    enum Vdf {
        S(String),
        D(IdxMap),
    }
    #[derive(Clone, Default)]
    struct IdxMap {
        entries: Vec<(String, Vdf)>,
    }
    impl IdxMap {
        fn get(&self, key: &str) -> Option<&Vdf> {
            self.entries.iter().find(|(k, _)| k == key).map(|(_, v)| v)
        }
        fn set(&mut self, key: String, value: Vdf) {
            if let Some((_, slot)) = self.entries.iter_mut().find(|(k, _)| *k == key) {
                *slot = value;
            } else {
                self.entries.push((key, value));
            }
        }
        fn is_empty(&self) -> bool {
            self.entries.is_empty()
        }
    }

    struct Reader {
        chars: Vec<char>,
        at: usize,
    }
    impl Reader {
        fn new(text: &str) -> Self {
            let stripped = text.trim_start_matches('\u{feff}');
            Reader {
                chars: stripped.chars().collect(),
                at: 0,
            }
        }
        fn eof(&self) -> bool {
            self.at >= self.chars.len()
        }
        fn skip(&mut self) {
            while self.at < self.chars.len() {
                let c = self.chars[self.at];
                if matches!(c, ' ' | '\t' | '\r' | '\n') {
                    self.at += 1;
                    continue;
                }
                if c == '/' && self.at + 1 < self.chars.len() && self.chars[self.at + 1] == '/' {
                    while self.at < self.chars.len() && self.chars[self.at] != '\n' {
                        self.at += 1;
                    }
                    if self.at < self.chars.len() {
                        self.at += 1;
                    }
                    continue;
                }
                break;
            }
        }
        fn peek(&mut self) -> char {
            self.skip();
            if self.eof() {
                '\0'
            } else {
                self.chars[self.at]
            }
        }
        fn token(&mut self) -> Result<String, String> {
            self.skip();
            if self.eof() {
                return Err("VdfError: unexpected end of text".into());
            }
            let c = self.chars[self.at];
            if c == '"' {
                self.at += 1;
                let mut out = String::new();
                loop {
                    if self.eof() {
                        return Err("VdfError: a quoted key or value never closed".into());
                    }
                    let here = self.chars[self.at];
                    if here == '\\' && self.at + 1 < self.chars.len() {
                        let nxt = self.chars[self.at + 1];
                        out.push(match nxt {
                            'n' => '\n',
                            't' => '\t',
                            '"' => '"',
                            '\\' => '\\',
                            other => other,
                        });
                        self.at += 2;
                        continue;
                    }
                    if here == '"' {
                        self.at += 1;
                        return Ok(out);
                    }
                    out.push(here);
                    self.at += 1;
                }
            }
            let start = self.at;
            while self.at < self.chars.len()
                && !matches!(self.chars[self.at], ' ' | '\t' | '\r' | '\n' | '{' | '}')
            {
                self.at += 1;
            }
            if self.at == start {
                return Err(format!("VdfError: unexpected {c:?} at offset {}", self.at));
            }
            Ok(self.chars[start..self.at].iter().collect())
        }
        fn at_brace(&mut self) -> bool {
            self.peek() == '{'
        }
    }

    fn parse_body(reader: &mut Reader, top: bool) -> Result<IdxMap, String> {
        let mut out = IdxMap::default();
        loop {
            reader.skip();
            if reader.eof() {
                if top {
                    return Ok(out);
                }
                return Err("VdfError: a block opened with { never closed".into());
            }
            if reader.peek() == '}' {
                reader.at += 1;
                return Ok(out);
            }
            let key = reader.token()?;
            if reader.at_brace() {
                reader.at += 1;
                let child = parse_body(reader, false)?;
                out.set(key, Vdf::D(child));
            } else {
                let value = reader.token()?;
                out.set(key, Vdf::S(value));
            }
        }
    }

    fn vdf_loads(text: &str) -> Result<IdxMap, String> {
        parse_body(&mut Reader::new(text), true)
    }

    fn as_int(text: &str) -> i64 {
        let trimmed = text.trim_matches(is_py_space);
        let body = trimmed.trim_start_matches('-');
        if !body.is_empty() && body.chars().all(|c| c.is_ascii_digit()) {
            trimmed.parse::<i64>().unwrap_or(0)
        } else {
            0
        }
    }

    fn node_as_int(node: Option<&Vdf>) -> i64 {
        match node {
            Some(Vdf::S(s)) => as_int(s),
            _ => 0,
        }
    }

    fn node_text(node: Option<&Vdf>) -> String {
        match node {
            Some(Vdf::S(s)) => s.clone(),
            _ => String::new(),
        }
    }

    fn looks_like_app_state(map: &IdxMap) -> bool {
        const KEYS: [&str; 10] = [
            "appid",
            "installdir",
            "name",
            "StateFlags",
            "InstalledDepots",
            "buildid",
            "SizeOnDisk",
            "Universe",
            "LastUpdated",
            "LastPlayed",
        ];
        KEYS.iter().any(|k| map.get(k).is_some())
    }

    #[derive(Clone)]
    pub struct DepotEntry {
        pub depot_id: i64,
        pub manifest_id: i64,
        pub size: i64,
        pub dlcappid: i64,
    }
    #[derive(Clone)]
    pub struct InstalledApp {
        pub appid: i64,
        pub name: String,
        pub installdir: String,
        pub state_flags: i64,
        pub buildid: i64,
        pub size_on_disk: i64,
        pub last_updated: i64,
        pub last_played: i64,
        pub depots: Vec<(i64, i64)>,
        pub depot_details: Vec<(i64, DepotEntry)>,
        pub shared_depots: Vec<(i64, i64)>,
        pub source: String,
        pub body_read: bool,
    }
    impl InstalledApp {
        fn unread(source: String) -> Self {
            InstalledApp {
                appid: 0,
                name: String::new(),
                installdir: String::new(),
                state_flags: 0,
                buildid: 0,
                size_on_disk: 0,
                last_updated: 0,
                last_played: 0,
                depots: Vec::new(),
                depot_details: Vec::new(),
                shared_depots: Vec::new(),
                source,
                body_read: false,
            }
        }
        pub fn to_value(&self) -> Value {
            let int = |n: i64| json!(n);
            let mut attrs = Map::new();
            attrs.insert("appid".into(), int(self.appid));
            attrs.insert("name".into(), Value::String(self.name.clone()));
            attrs.insert("installdir".into(), Value::String(self.installdir.clone()));
            attrs.insert("state_flags".into(), int(self.state_flags));
            attrs.insert("buildid".into(), int(self.buildid));
            attrs.insert("size_on_disk".into(), int(self.size_on_disk));
            attrs.insert("last_updated".into(), int(self.last_updated));
            attrs.insert("last_played".into(), int(self.last_played));
            attrs.insert("depots".into(), pairs_value(&self.depots));
            let details: Vec<Value> = self
                .depot_details
                .iter()
                .map(|(d, e)| {
                    let mut ea = Map::new();
                    ea.insert("depot_id".into(), int(e.depot_id));
                    ea.insert("manifest_id".into(), int(e.manifest_id));
                    ea.insert("size".into(), int(e.size));
                    ea.insert("dlcappid".into(), int(e.dlcappid));
                    let entry = Value::Object(Map::from_iter([
                        ("$object".into(), Value::String("DepotEntry".into())),
                        ("attrs".into(), Value::Object(ea)),
                    ]));
                    json!([int(*d), entry])
                })
                .collect();
            attrs.insert("depot_details".into(), json!({"$dict": details}));
            attrs.insert("shared_depots".into(), pairs_value(&self.shared_depots));
            attrs.insert("source".into(), Value::String(self.source.clone()));
            attrs.insert("body_read".into(), Value::Bool(self.body_read));
            Value::Object(Map::from_iter([
                ("$object".into(), Value::String("InstalledApp".into())),
                ("attrs".into(), Value::Object(attrs)),
            ]))
        }
    }

    fn pairs_value(pairs: &[(i64, i64)]) -> Value {
        let rows: Vec<Value> = pairs.iter().map(|(k, v)| json!([k, v])).collect();
        json!({"$dict": rows})
    }

    fn parse_appmanifest(text: &str, source: &str) -> InstalledApp {
        let tree = match vdf_loads(text) {
            Ok(tree) => tree,
            Err(_) => return InstalledApp::unread(source.to_string()),
        };
        let mut state = match tree.get("AppState") {
            Some(Vdf::D(map)) => map.clone(),
            _ => IdxMap::default(),
        };
        if state.is_empty() {
            if looks_like_app_state(&tree) {
                state = tree;
            } else {
                return InstalledApp::unread(source.to_string());
            }
        }
        let mut details: Vec<(i64, DepotEntry)> = Vec::new();
        if let Some(Vdf::D(depots)) = state.get("InstalledDepots") {
            for (key, value) in &depots.entries {
                let depot_id = as_int(key);
                if depot_id <= 0 {
                    continue;
                }
                if let Vdf::D(entry) = value {
                    let manifest = node_as_int(entry.get("manifest"));
                    if manifest <= 0 {
                        continue;
                    }
                    details.push((
                        depot_id,
                        DepotEntry {
                            depot_id,
                            manifest_id: manifest,
                            size: node_as_int(entry.get("size")),
                            dlcappid: node_as_int(entry.get("dlcappid")),
                        },
                    ));
                } else {
                    let manifest = node_as_int(Some(value));
                    if manifest > 0 {
                        details.push((
                            depot_id,
                            DepotEntry {
                                depot_id,
                                manifest_id: manifest,
                                size: 0,
                                dlcappid: 0,
                            },
                        ));
                    }
                }
            }
        }
        let mut shared: Vec<(i64, i64)> = Vec::new();
        if let Some(Vdf::D(deps)) = state.get("SharedDepots") {
            for (key, value) in &deps.entries {
                let depot_id = as_int(key);
                let owner = node_as_int(Some(value));
                if depot_id > 0 && owner > 0 {
                    shared.push((depot_id, owner));
                }
            }
        }
        let depots = details.iter().map(|(d, e)| (*d, e.manifest_id)).collect();
        InstalledApp {
            appid: node_as_int(state.get("appid")),
            name: node_text(state.get("name")),
            installdir: node_text(state.get("installdir")),
            state_flags: node_as_int(state.get("StateFlags")),
            buildid: node_as_int(state.get("buildid")),
            size_on_disk: node_as_int(state.get("SizeOnDisk")),
            last_updated: node_as_int(state.get("LastUpdated")),
            last_played: node_as_int(state.get("LastPlayed")),
            depots,
            depot_details: details,
            shared_depots: shared,
            source: source.to_string(),
            body_read: true,
        }
    }

    fn glob_paths(base: &str, pattern: &str) -> Vec<String> {
        let (prefix, suffix) = match pattern.split_once('*') {
            Some(pair) => pair,
            None => (pattern, ""),
        };
        let prefix = prefix.to_lowercase();
        let suffix = suffix.to_lowercase();
        let mut out = Vec::new();
        if let Ok(entries) = std::fs::read_dir(base) {
            for entry in entries.flatten() {
                let name = entry.file_name().to_string_lossy().into_owned();
                let lower = name.to_lowercase();
                if lower.starts_with(&prefix)
                    && lower.ends_with(&suffix)
                    && lower.len() >= prefix.len() + suffix.len()
                    && let Ok(full) = py_path_join(base, &[&name])
                {
                    out.push(full);
                }
            }
        }
        out.sort_by_key(|p| p.to_lowercase());
        out
    }

    pub fn appmanifest_paths(steamapps: &str) -> Vec<String> {
        glob_paths(steamapps, "appmanifest_*.acf")
    }

    pub fn exe_paths(root: &str) -> Vec<String> {
        glob_paths(root, "*.exe")
    }

    pub fn manifest_paths(cache: &str) -> Vec<String> {
        glob_paths(cache, "*.manifest")
    }

    pub fn read_app_manifest(path: &str) -> Option<InstalledApp> {
        let text = py_read_text(path, false).ok()?;
        let mut app = parse_appmanifest(&text, path);
        let stem = py_path_stem(path);
        if !app.body_read {
            let tail: String = stem.chars().skip("appmanifest_".len()).collect();
            if !tail.is_empty()
                && tail.chars().all(|c| c.is_ascii_digit())
                && let Ok(value) = tail.parse::<i64>()
            {
                app.appid = value;
            }
            app.source = format!("{} (name and depots unreadable)", app.source);
        } else if app.appid == 0 && stem.starts_with("appmanifest_") {
            let tail: String = stem.chars().skip("appmanifest_".len()).collect();
            if !tail.is_empty()
                && tail.chars().all(|c| c.is_ascii_digit())
                && let Ok(value) = tail.parse::<i64>()
            {
                app.appid = value;
            }
        }
        Some(app)
    }

    pub fn read_installed_values(steamapps: &str) -> Vec<Value> {
        let mut out = Vec::new();
        for path in appmanifest_paths(steamapps) {
            if let Some(app) = read_app_manifest(&path)
                && app.appid != 0
            {
                out.push(app.to_value());
            }
        }
        out
    }

    pub fn manifest_for_folder_app(steamapps: &str, folder: &str) -> Option<InstalledApp> {
        let wanted = folder.trim_matches(is_py_space).to_lowercase();
        let mut manifests = Vec::new();
        for path in appmanifest_paths(steamapps) {
            if let Some(app) = read_app_manifest(&path)
                && app.appid != 0
            {
                manifests.push(app);
            }
        }
        for app in &manifests {
            if app.installdir.trim_matches(is_py_space).to_lowercase() == wanted {
                return Some(app.clone());
            }
        }
        if manifests.len() == 1 {
            let mut only = manifests.remove(0);
            only.source = format!("{} (only manifest in this library)", only.source);
            return Some(only);
        }
        None
    }

    // --------------------------------------------------------------------- luatools
    fn strip_comments(text: &str) -> String {
        let mut out = String::new();
        let mut in_long = false;
        let mut quote = '\0';
        for line in text.split_inclusive('\n') {
            let mut current = line.to_string();
            if in_long {
                match current.find("]]") {
                    Some(end) => {
                        current = current[end + 2..].to_string();
                        in_long = false;
                    }
                    None => continue,
                }
            }
            let chars: Vec<char> = current.chars().collect();
            let mut at = 0usize;
            while at < chars.len() {
                let c = chars[at];
                if quote != '\0' {
                    out.push(c);
                    if c == '\\' && at + 1 < chars.len() {
                        out.push(chars[at + 1]);
                        at += 2;
                        continue;
                    }
                    if c == quote {
                        quote = '\0';
                    }
                    at += 1;
                    continue;
                }
                if c == '"' || c == '\'' {
                    quote = c;
                    out.push(c);
                    at += 1;
                    continue;
                }
                if c == '-' && at + 1 < chars.len() && chars[at + 1] == '-' {
                    if at + 3 < chars.len() && chars[at + 2] == '[' && chars[at + 3] == '[' {
                        in_long = true;
                        break;
                    }
                    break;
                }
                out.push(c);
                at += 1;
            }
        }
        out
    }

    #[derive(Clone)]
    enum Arg {
        S(String),
        I(i128),
        N,
    }
    fn split_args(raw: &str) -> Vec<Arg> {
        let mut out = Vec::new();
        let mut depth = 0i32;
        let mut current = String::new();
        let mut quote = '\0';
        for ch in raw.chars() {
            if quote != '\0' {
                current.push(ch);
                if ch == quote {
                    quote = '\0';
                }
                continue;
            }
            if ch == '"' || ch == '\'' {
                quote = ch;
                current.push(ch);
                continue;
            }
            if "([{".contains(ch) {
                depth += 1;
            } else if ")]}".contains(ch) {
                depth -= 1;
            }
            if ch == ',' && depth == 0 {
                out.push(arg_of(&current));
                current.clear();
                continue;
            }
            current.push(ch);
        }
        out.push(arg_of(&current));
        out
    }
    fn arg_of(token: &str) -> Arg {
        let text = token.trim_matches(is_py_space);
        if text.is_empty() || text == "nil" {
            return Arg::N;
        }
        let cs: Vec<char> = text.chars().collect();
        if cs.len() >= 2
            && (cs[0] == '"' || cs[0] == '\'')
            && cs[cs.len() - 1] == cs[0]
            && !cs[1..cs.len() - 1].contains(&cs[0])
        {
            return Arg::S(cs[1..cs.len() - 1].iter().collect());
        }
        let minus = text.chars().take_while(|&c| c == '-').count();
        let digits = &text[minus..];
        if minus <= 1
            && !digits.is_empty()
            && digits.chars().all(|c| c.is_ascii_digit())
            && let Ok(v) = text.parse::<i128>()
        {
            return Arg::I(v);
        }
        Arg::N
    }
    fn arg_is_number(arg: &Arg) -> bool {
        match arg {
            Arg::I(_) => true,
            Arg::S(s) => {
                let t = s.trim_matches(is_py_space);
                let t = t.strip_prefix('-').unwrap_or(t);
                !t.is_empty() && t.chars().all(|c| c.is_ascii_digit())
            }
            Arg::N => false,
        }
    }
    fn arg_as_int(arg: &Arg) -> i128 {
        match arg {
            Arg::I(i) => *i,
            Arg::S(s) => {
                let t = s.trim_matches(is_py_space);
                let stripped = t.strip_prefix('-').unwrap_or(t);
                if !stripped.is_empty() && stripped.chars().all(|c| c.is_ascii_digit()) {
                    t.parse().unwrap_or(0)
                } else {
                    0
                }
            }
            Arg::N => 0,
        }
    }

    pub struct LuaPlan {
        pub appid: i64,
        pub depots: Vec<(i64, i64)>,
    }

    fn parse_lua_subset(text: &str, initial_appid: i64) -> LuaPlan {
        let stripped = strip_comments(text);
        let chars: Vec<char> = stripped.chars().collect();
        let mut plan_appid = initial_appid as i128;
        let mut depots: Vec<(i64, i64)> = Vec::new();
        let mut i = 0usize;
        while i < chars.len() {
            if chars[i].is_ascii_alphabetic() || chars[i] == '_' {
                let start = i;
                i += 1;
                while i < chars.len() && (chars[i].is_ascii_alphanumeric() || chars[i] == '_') {
                    i += 1;
                }
                let name: String = chars[start..i].iter().collect();
                let mut j = i;
                while j < chars.len() && chars[j].is_whitespace() {
                    j += 1;
                }
                if j < chars.len() && chars[j] == '(' {
                    j += 1;
                    let arg_start = j;
                    while j < chars.len() && chars[j] != '(' && chars[j] != ')' {
                        j += 1;
                    }
                    if j < chars.len() && chars[j] == ')' {
                        let args_raw: String = chars[arg_start..j].iter().collect();
                        let args = split_args(&args_raw);
                        if name == "addappid" {
                            let numbers: Vec<i128> = args
                                .iter()
                                .filter(|a| arg_is_number(a))
                                .map(arg_as_int)
                                .collect();
                            if !numbers.is_empty() && plan_appid == 0 {
                                plan_appid = numbers[0];
                            }
                        } else if name == "setManifestid" {
                            let depot = args.first().map(arg_as_int).unwrap_or(0);
                            let manifest = args.get(1).map(arg_as_int).unwrap_or(0);
                            if depot > 0
                                && manifest > 0
                                && let (Ok(d), Ok(m)) =
                                    (i64::try_from(depot), i64::try_from(manifest))
                            {
                                if let Some((_, slot)) = depots.iter_mut().find(|(k, _)| *k == d) {
                                    *slot = m;
                                } else {
                                    depots.push((d, m));
                                }
                            }
                        }
                        i = j + 1;
                        continue;
                    }
                    if j < chars.len() && chars[j] == ')' {
                        i = j + 1;
                        continue;
                    }
                }
                continue;
            }
            i += 1;
        }
        LuaPlan {
            appid: plan_appid as i64,
            depots,
        }
    }

    pub fn read_lua_plan(path: &str) -> Result<LuaPlan, String> {
        let display = py_expanduser(path).unwrap_or_else(|_| path.to_string());
        let text =
            py_read_text(&display, true).map_err(|exc| format!("cannot read {display}: {exc}"))?;
        let stem = py_path_stem(&display);
        let initial = if !stem.is_empty() && stem.chars().all(|c| c.is_ascii_digit()) {
            stem.parse::<i64>().unwrap_or(0)
        } else {
            0
        };
        Ok(parse_lua_subset(&text, initial))
    }
}
