"""Reset the fixauth-rs fixtures and regenerate inputs.jsonl.

Run before `rust-anything record`, `diff` and `gate`. Every credential value in
the fixtures is a fake placeholder; none is a real credential.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORK = HERE / "work"
CRATE = HERE.parent


def P(name: str) -> str:
    return (WORK / name).as_posix()


def write(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(payload, bytes):
        path.write_bytes(payload)
    elif isinstance(payload, str):
        path.write_text(payload, encoding="utf-8")
    else:
        path.write_text(json.dumps(payload, indent=1), encoding="utf-8")


def reset() -> None:
    if WORK.exists():
        for root, dirs, files in os.walk(WORK):
            for name in files:
                target = Path(root) / name
                try:
                    os.chmod(target, stat.S_IWRITE | stat.S_IREAD)
                except OSError:
                    pass
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True)

    # Empty working directories for the store -> load -> describe -> logout flows.
    for name in [
        "sess_empty", "sess_main", "sess_padded", "sess_unicode",
        "key_empty", "key_main", "key_unicode",
        "hubcap_empty", "hubcap_main",
        "upload_empty", "upload_main",
        "csrin_empty", "csrin_main",
        "lua_token_empty", "lua_token_main", "lua_token_padded",
        "lua_empty", "lua_main", "lua_norefresh", "lua_noexpiry",
        "lua_pasted", "lua_pasted_only",
        "lua_refuse",
    ]:
        (WORK / name).mkdir(parents=True, exist_ok=True)

    # Session pre-made files.
    write(WORK / "sess_bad_json" / "ryuu-session", "{oops")
    write(WORK / "sess_not_dict" / "ryuu-session", [1, 2])
    write(WORK / "sess_wrong" / "ryuu-session", {
        "value": 123, "origin": 42, "stored": "100.5", "expires": None})
    write(WORK / "sess_bad_float" / "ryuu-session", {
        "value": "x", "stored": "abc"})
    write(WORK / "sess_list_stored" / "ryuu-session", {
        "value": "x", "stored": [1]})
    write(WORK / "sess_unicode" / "ryuu-session", {
        "value": "  ю-ток  ", "origin": "источник",
        "stored": 1700000000.0, "expires": 1750000000.0})
    (WORK / "sess_dir" / "ryuu-session").mkdir(parents=True, exist_ok=True)
    write(WORK / "sess_readonly" / "ryuu-session", (
        '{\n "value": "ro-tok",\n "origin": "disk",\n'
        ' "stored": 1700000000.0,\n "expires": 0.0\n}'))
    os.chmod(WORK / "sess_readonly" / "ryuu-session", stat.S_IREAD)

    # Ryuu key pre-made files.
    write(WORK / "key_bad_json" / "ryuu-key", "{")
    write(WORK / "key_wrong" / "ryuu-key", {"value": 99, "stored": "abc"})
    write(WORK / "key_stored_bad" / "ryuu-key", {"value": "k", "stored": "nope"})
    write(WORK / "key_nonint_stored" / "ryuu-key", {
        "value": "k", "stored": "1700000000"})
    write(WORK / "key_unicode" / "ryuu-key", {
        "value": "  ключ-ключ  ", "stored": 1700000000.0})
    (WORK / "key_dir" / "ryuu-key").mkdir(parents=True, exist_ok=True)
    write(WORK / "key_list" / "ryuu-key", "[]")

    # Hubcap key pre-made files.
    write(WORK / "hubcap_bad_json" / "hubcap-key", "not json")
    write(WORK / "hubcap_wrong" / "hubcap-key", {"value": 7, "stored": "1700000000"})
    (WORK / "hubcap_dir" / "hubcap-key").mkdir(parents=True, exist_ok=True)

    # Upload token pre-made files.
    write(WORK / "upload_bad_json" / "upload-token", "{oops")
    write(WORK / "upload_wrong" / "upload-token", {"value": ["x"]})
    (WORK / "upload_dir" / "upload-token").mkdir(parents=True, exist_ok=True)

    # cs.rin.ru cookie pre-made files.
    write(WORK / "csrin_bad_json" / "csrin-cookie", "{oops")
    write(WORK / "csrin_wrong" / "csrin-cookie", {"value": None})
    (WORK / "csrin_dir" / "csrin-cookie").mkdir(parents=True, exist_ok=True)

    # LuaTools pasted token pre-made files.
    write(WORK / "lua_token_bad_json" / "luatools-token.json", "{")
    write(WORK / "lua_token_not_dict" / "luatools-token.json", "[1]")
    write(WORK / "lua_token_wrong" / "luatools-token.json", {"token": 42})
    write(WORK / "lua_token_blank" / "luatools-token.json", {"token": "   "})
    write(WORK / "lua_token_unicode" / "luatools-token.json", {
        "token": "  токен  ", "stored": 1700000000.0})
    (WORK / "lua_token_dir" / "luatools-token.json").mkdir(
        parents=True, exist_ok=True)

    # LuaTools session pre-made files.
    write(WORK / "lua_bad_json" / "luatools-session.json", "{")
    write(WORK / "lua_not_dict" / "luatools-session.json", "[]")
    write(WORK / "lua_bad_expiry" / "luatools-session.json", {
        "access": "  acc  ", "refresh": None, "expires_at": "notnum",
        "email": 7, "display_name": False, "extra": {"x": 1}})
    write(WORK / "lua_old_shape" / "luatools-session.json", {"access": "old"})
    write(WORK / "lua_past" / "luatools-session.json", {
        "access": "acc", "refresh": "ref", "expires_at": 1600000000.0})
    write(WORK / "lua_falsy_access" / "luatools-session.json", {
        "access": 0, "refresh": "r", "expires_at": 1900000000.0})
    write(WORK / "lua_unicode" / "luatools-session.json", {
        "access": " acc-ю ", "refresh": " ref-ю ", "expires_at": 1800000000.0,
        "email": "юзер@example.test", "display_name": "Юзер"})
    (WORK / "lua_dir" / "luatools-session.json").mkdir(
        parents=True, exist_ok=True)
    write(WORK / "lua_unicode" / "luatools-token.json", {
        "token": " pasted-ю "})
    write(WORK / "lua_pasted_only" / "luatools-token.json", {
        "token": "pasted-only-token"})
    write(WORK / "lua_pasted" / "luatools-token.json", {
        "token": "pasted-token"})
    write(WORK / "lua_pasted" / "luatools-session.json", {
        "access": "acc-pasted", "refresh": "ref-pasted",
        "expires_at": 1800000000.0, "email": "pasted@example.test",
        "display_name": "Pasted User"})


def session_attrs(access="", refresh="", expires_at=0.0, email="",
                  display_name=""):
    return {"$object": "Session", "attrs": {
        "access": access, "refresh": refresh, "expires_at": expires_at,
        "email": email, "display_name": display_name, "extra": {}}}


def lines() -> list[dict]:
    out: list[dict] = []

    def add(fn, *args, **kwargs):
        entry = {"fn": fn, "args": list(args)}
        if kwargs:
            entry["kwargs"] = kwargs
        out.append(entry)

    # ---------------------------------------------------------- path helpers
    for fn in ["session_path", "ryuu_key_path", "hubcap_key_path",
               "upload_token_path", "csrin_cookie_path", "lua_session_path",
               "lua_token_path"]:
        for directory in ["", "~", "~/sub", "a/b/", "C:/x/y", "C:\\x\\y",
                          "/tmp/x", "a//b", "./a", "  ", "C:/", "c:/A/B/.",
                          {"$path": "C:/p/q"}, {"$path": ""}]:
            add(fn, directory)

    # ------------------------------------------------------------ session store
    add("store", "   ", origin="custom", directory=P("sess_main"), expires=1.0)
    add("store", "", directory=P("sess_main"))
    add("store", "fix-tok-1", origin="custom", directory=P("sess_main"),
        expires=123.5)
    add("load", P("sess_main"))
    add("describe", P("sess_main"))
    add("describe_text", P("sess_main"))
    add("load", P("sess_empty"))
    add("describe", P("sess_empty"))
    add("describe_text", P("sess_empty"))
    add("logout", P("sess_empty"))
    add("logout", P("sess_main"))
    add("logout", P("sess_main"))
    add("load", P("sess_main"))
    add("store", "  padded  ", directory=P("sess_padded"))
    add("load", P("sess_padded"))
    add("describe", P("sess_padded"))
    add("store", "ю-ток", origin="источник", directory=P("sess_unicode"),
        expires=-5.5)
    add("load", P("sess_unicode"))
    add("describe_text", P("sess_unicode"))
    add("store", "via-path-obj", directory={"$path": P("sess_padded")},
        expires=0.0)
    add("load", {"$path": P("sess_padded")})
    add("load", P("sess_bad_json"))
    add("describe", P("sess_bad_json"))
    add("load", P("sess_not_dict"))
    add("load", P("sess_wrong"))
    add("describe", P("sess_wrong"))
    add("load", P("sess_bad_float"))
    add("describe", P("sess_bad_float"))
    add("load", P("sess_list_stored"))
    add("load", P("sess_readonly"))
    add("describe", P("sess_readonly"))
    add("describe_text", P("sess_readonly"))
    add("load", P("sess_dir"))
    add("describe", P("sess_dir"))
    add("describe_text", P("sess_dir"))
    add("logout", P("sess_dir"))
    add("load", {"$path": P("sess_empty")})
    add("describe", {"$path": P("sess_unicode")})
    add("describe_text", {"$path": P("sess_unicode")})

    # ------------------------------------------------------------ ryuu key
    add("load_ryuu_key", P("key_empty"))
    add("load_ryuu_key", P("key_bad_json"))
    add("load_ryuu_key", P("key_wrong"))
    add("load_ryuu_key", P("key_list"))
    add("load_ryuu_key", P("key_stored_bad"))
    add("load_ryuu_key", P("key_unicode"))
    add("describe_ryuu_key_text", P("key_empty"))
    add("describe_ryuu_key_text", P("key_main"))
    add("describe_ryuu_key_text", P("key_unicode"))
    add("describe_ryuu_key_text", P("key_stored_bad"))
    add("describe_ryuu_key_text", P("key_nonint_stored"))
    add("describe_ryuu_key_text", P("key_bad_json"))
    add("describe_ryuu_key_text", P("key_wrong"))
    add("store_ryuu_key", "   ", directory=P("key_main"))
    add("store_ryuu_key", " rkey-1 ", directory=P("key_main"))
    add("load_ryuu_key", P("key_main"))
    add("describe_ryuu_key_text", P("key_main"))
    add("drop_ryuu_key", P("key_main"))
    add("drop_ryuu_key", P("key_main"))
    add("load_ryuu_key", P("key_main"))
    add("store_ryuu_key", "k2", directory=P("key_unicode"))
    add("load_ryuu_key", P("key_unicode"))
    add("store_ryuu_key", "k3", directory={"$path": P("key_main")})
    add("load_ryuu_key", P("key_dir"))
    add("drop_ryuu_key", P("key_dir"))
    add("store_ryuu_key", "k4", directory=P("key_main"))

    # ------------------------------------------------------------ hubcap key
    add("load_hubcap_key", P("hubcap_empty"))
    add("load_hubcap_key", P("hubcap_bad_json"))
    add("load_hubcap_key", P("hubcap_wrong"))
    add("store_hubcap_key", "  ", directory=P("hubcap_main"))
    add("store_hubcap_key", " hkey ", directory=P("hubcap_main"))
    add("load_hubcap_key", P("hubcap_main"))
    add("drop_hubcap_key", P("hubcap_main"))
    add("drop_hubcap_key", P("hubcap_main"))
    add("load_hubcap_key", P("hubcap_dir"))
    add("drop_hubcap_key", P("hubcap_dir"))
    add("store_hubcap_key", "h2", directory={"$path": P("hubcap_main")})

    # ------------------------------------------------------------ upload token
    add("store_upload_token", "   ", directory=P("upload_main"))
    add("load_upload_token", P("upload_empty"))
    add("load_upload_token", P("upload_bad_json"))
    add("load_upload_token", P("upload_wrong"))
    add("store_upload_token", " utok ", directory=P("upload_main"))
    add("load_upload_token", P("upload_main"))
    add("drop_upload_token", P("upload_main"))
    add("drop_upload_token", P("upload_main"))
    add("load_upload_token", P("upload_dir"))
    add("drop_upload_token", P("upload_dir"))

    # ------------------------------------------------------------ cs.rin.ru
    add("store_csrin", "   ", directory=P("csrin_main"))
    add("load_csrin", P("csrin_empty"))
    add("load_csrin", P("csrin_bad_json"))
    add("load_csrin", P("csrin_wrong"))
    add("store_csrin", " ck=1; x=2 ", directory=P("csrin_main"))
    add("load_csrin", P("csrin_main"))
    add("drop_csrin", P("csrin_main"))
    add("drop_csrin", P("csrin_main"))
    add("load_csrin", P("csrin_dir"))
    add("drop_csrin", P("csrin_dir"))

    # ------------------------------------------------------------ lua token
    add("load_lua_token", P("lua_token_empty"))
    add("describe_lua_token", P("lua_token_empty"))
    add("drop_lua_token", P("lua_token_empty"))
    add("store_lua_token", "   ", directory=P("lua_token_main"))
    add("store_lua_token", " lt-1 ", directory=P("lua_token_main"))
    add("load_lua_token", P("lua_token_main"))
    add("describe_lua_token", P("lua_token_main"))
    add("drop_lua_token", P("lua_token_main"))
    add("drop_lua_token", P("lua_token_main"))
    add("load_lua_token", P("lua_token_main"))
    add("load_lua_token", P("lua_token_bad_json"))
    add("describe_lua_token", P("lua_token_bad_json"))
    add("load_lua_token", P("lua_token_not_dict"))
    add("load_lua_token", P("lua_token_wrong"))
    add("load_lua_token", P("lua_token_blank"))
    add("describe_lua_token", P("lua_token_blank"))
    add("load_lua_token", P("lua_token_unicode"))
    add("store_lua_token", " pad ", directory=P("lua_token_padded"))
    add("load_lua_token", P("lua_token_padded"))
    add("load_lua_token", P("lua_token_dir"))
    add("describe_lua_token", P("lua_token_dir"))
    add("drop_lua_token", P("lua_token_dir"))
    add("store_lua_token", " lt-2 ", directory={"$path": P("lua_token_main")})

    # ------------------------------------------------------------ lua session
    add("load_lua", P("lua_empty"))
    add("describe_lua", P("lua_empty"))
    add("describe_lua_text", P("lua_empty"))
    add("describe_lua_text", P("lua_pasted_only"))
    add("load_lua", P("lua_bad_json"))
    add("load_lua", P("lua_not_dict"))
    add("load_lua", P("lua_bad_expiry"))
    add("describe_lua", P("lua_bad_expiry"))
    add("describe_lua_text", P("lua_bad_expiry"))
    add("load_lua", P("lua_old_shape"))
    add("describe_lua", P("lua_old_shape"))
    add("load_lua", P("lua_past"))
    add("describe_lua", P("lua_past"))
    add("describe_lua_text", P("lua_past"))
    add("load_lua", P("lua_falsy_access"))
    add("describe_lua", P("lua_falsy_access"))
    add("load_lua", P("lua_unicode"))
    add("describe_lua", P("lua_unicode"))
    add("describe_lua_text", P("lua_unicode"))
    add("load_lua", P("lua_dir"))
    add("describe_lua", P("lua_dir"))
    add("describe_lua_text", P("lua_dir"))
    add("drop_lua", P("lua_empty"))
    add("drop_lua", P("lua_dir"))
    add("describe_lua_text", P("lua_pasted"))
    add("load_lua", P("lua_pasted"))

    # ------------------------------------------------------------ store_lua
    # Only values that are plainly not an lta.Session: the input decoder builds
    # fixauth.Session for a `$object`/`attrs` marker, so a Session marker cannot
    # reach the original as a luatoolsauth.Session. The success path is covered
    # by pre-made session files (load_lua/describe_lua) and Rust unit tests.
    add("store_lua", {}, P("lua_refuse"))
    add("store_lua", [], P("lua_refuse"))
    add("store_lua", "x", P("lua_refuse"))
    add("store_lua", None, P("lua_refuse"))
    add("store_lua", True, P("lua_refuse"))
    add("store_lua", 5, P("lua_refuse"))
    add("store_lua", 1.5, P("lua_refuse"))
    add("store_lua", {"access": "x"}, P("lua_refuse"))
    add("drop_lua", P("lua_main"))
    add("drop_lua", P("lua_main"))
    return out


def main() -> None:
    reset()
    payload = "\n".join(json.dumps(line, ensure_ascii=False) for line in lines())
    (CRATE / "inputs.jsonl").write_text(payload + "\n", encoding="utf-8")
    print(f"fixtures reset under {WORK}; wrote {len(lines())} input lines")


if __name__ == "__main__":
    main()
