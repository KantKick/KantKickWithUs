import hashlib
import json
import os
import shutil

ROOT = os.path.dirname(os.path.abspath(__file__))
FIX = os.path.join(ROOT, "fixtures")


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if isinstance(data, str):
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(data)
    else:
        with open(path, "wb") as handle:
            handle.write(data)


def fresh(name):
    path = os.path.join(FIX, name)
    if os.path.isdir(path):
        shutil.rmtree(path)
    os.makedirs(path, exist_ok=True)
    return path


def sha(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def put_record(game, fix_id, record):
    write(os.path.join(game, ".zaku-fixes", fix_id + ".json"),
          json.dumps(record, indent=2, ensure_ascii=False) + "\n")


def rec(appid=0, fix_id="", title="", applied_at="", source="", files=None,
        manifests=None):
    return {"version": 2, "appid": appid, "fix_id": fix_id, "title": title,
            "applied_at": applied_at, "source": source,
            "manifests": manifests or [], "files": files or []}


def entry(rel, action="added", hash_after=""):
    return {"relative_path": rel, "action": action, "hash_after": hash_after}


# basic applied: two files, one matching hash, manifests recorded
p = fresh("basic")
data_a = b"alpha bytes"
data_b = b"beta bytes\n"
write(os.path.join(p, "a.dll"), data_a)
write(os.path.join(p, "sub", "b.txt"), data_b)
put_record(p, "fix-one", rec(
    100, "fix-one", "My Game", "2026-01-01T00:00:00+00:00", "src.zip",
    [entry("a.dll", "added", sha(data_a)),
     entry("sub\\b.txt", "modified", sha(data_b))], [20, 10, 20]))

# drifted: file changed after the fix
p = fresh("drifted")
orig = b"original"
write(os.path.join(p, "game.exe"), b"updated by steam")
put_record(p, "fix-drift", rec(
    200, "fix-drift", "Drift Game", "2026-02-01T00:00:00+00:00", "x.zip",
    [entry("game.exe", "modified", sha(orig))], [5]))

# gone: record exists, no files remain
p = fresh("gone")
put_record(p, "fix-gone", rec(
    300, "fix-gone", "", "2026-03-01T00:00:00+00:00", "",
    [entry("gone.dll", "added", sha(b"gone")), entry("also/missing.bin")], []))

# partly gone: one present matching, one missing, one drifted
p = fresh("partly")
write(os.path.join(p, "keep.txt"), b"keep")
write(os.path.join(p, "changed.txt"), b"new content")
put_record(p, "fix-partly", rec(
    400, "fix-partly", "Partly", "2026-04-01T00:00:00+00:00", "p.zip",
    [entry("keep.txt", "added", sha(b"keep")),
     entry("missing.txt", "added", sha(b"missing")),
     entry("changed.txt", "modified", sha(b"old content"))], [7, 7, 3]))

# v1 record without manifests; bare hex hash with whitespace and uppercase
p = fresh("legacy")
write(os.path.join(p, "old.dll"), b"old")
bare = hashlib.sha256(b"old").hexdigest().upper()
put_record(p, "legacy", {"version": 1, "appid": "123", "fix_id": "legacy",
                         "title": "Legacy", "applied_at": "2025-01-01",
                         "source": "s", "files": [
                             {"relative_path": "old.dll", "action": "added",
                              "hash_after": "  " + bare + " "},
                             {"relative_path": "none.dll", "action": "added",
                              "hash_after": ""}]})

# record with coercible and odd fields
p = fresh("coerce")
write(os.path.join(p, "f.bin"), b"f")
put_record(p, "coerce", {
    "version": 2, "appid": " 77 ", "fix_id": 12345, "title": False,
    "applied_at": None, "source": ["a", 1], "manifests": ["3", "x", 0, 3, 2.9, True],
    "files": [{"relative_path": "f.bin", "action": None, "hash_after": 12.5},
              "not a dict", None, {"relative_path": 5, "action": ["x"]}]})

# unrecorded manifest (v2 with empty manifests) and empty file list
p = fresh("empty")
put_record(p, "fix-empty", rec(500, "fix-empty", "Empty Game", "2026-05-05",
                               "e.zip", [], []))

# invalid and odd files in .zaku-fixes
p = fresh("invalid")
write(os.path.join(p, ".zaku-fixes", "broken.json"), "{not json")
write(os.path.join(p, ".zaku-fixes", "list.json"), "[1, 2, 3]")
write(os.path.join(p, ".zaku-fixes", "nofix.json"),
      json.dumps({"appid": 1, "title": "no id"}) + "\n")
write(os.path.join(p, ".zaku-fixes", "zero.json"),
      json.dumps({"fix_id": 0, "appid": 2}) + "\n")
write(os.path.join(p, ".zaku-fixes", "bad bytes.json"), b"\xff\xfe\x00bad")
write(os.path.join(p, ".zaku-fixes", "upper.JSON"),
      json.dumps(rec(9, "upper", "Upper", "2024-01-01", "u", [], [])) + "\n")
write(os.path.join(p, ".zaku-fixes", "notjson.txt"),
      json.dumps(rec(1, "txt", "Txt", "2024-01-01", "", [], [])) + "\n")

# several records sorted by applied_at, with ties
p = fresh("many")
put_record(p, "a-fix", rec(1, "a-fix", "A", "2026-01-02", "s", [], []))
put_record(p, "b-fix", rec(2, "b-fix", "B", "2026-06-01", "s", [], []))
put_record(p, "c-fix", rec(3, "c-fix", "C", "2026-01-02", "s", [], []))
put_record(p, "d-fix", rec(4, "d-fix", "D", "", "s", [], []))

# unicode and punctuation fix ids
p = fresh("unicode")
write(os.path.join(p, "файл ты.bin"), b"unicode file")
uid = "online-fix:5e01/é"
safe = "online-fix_5e01__"  # what safe_key should produce: é kept (NFC)
safe_actual = "online-fix_5e01_é"
put_record(p, safe_actual, rec(
    "\u0661\u0662", uid, "Ünïcode", "2026-07-07", "ü.zip",
    [entry("файл ты.bin", "added", sha(b"unicode file"))], [9, 9]))

# record naming a path outside the game directory
p = fresh("outside_record")
write(os.path.join(p, "inside.dll"), b"inside")
put_record(p, "escape", rec(1, "escape", "Escape", "2026-01-01", "s",
                            [entry("../outside.txt", "added", sha(b"x")),
                             entry("inside.dll", "added", sha(b"inside"))], []))
write(os.path.join(p, "..", "outside.txt"), b"outside")

# .zaku-fixes is a file, so the record directory cannot be listed
p = fresh("blocked")
write(os.path.join(p, ".zaku-fixes"), "not a directory")

# write targets (fresh writable folders)
fresh("write_basic")
fresh("write_unicode")
fresh("write_error")
write(os.path.join(FIX, "write_error", "file.txt"), b"x")

rows = []


def add(fn, args):
    rows.append({"fn": fn, "args": args})


for fix_id in ["", "   ", "a/b", "online-fix:5e01e852-1234", "a761a38f-38c1-4f0e",
               "..__..", "...", "fix.bak", "café", "cafe\u0301", "日本語",
               "😀 emoji", "line\nbreak", "tab\there", "a" * 80,
               " x ", "\u00a0nbsp\u00a0", "A-Z_09.x", "e\u0301\u0323",
               "a\\b", "a:b", "a*b?"]:
    add("safe_key", [fix_id])

for path in ["basic", "missing-dir", ".", "", "unicode", "blocked"]:
    add("dir_for", [{"$path": os.path.join(FIX, path)}])
    add("dir_for", [os.path.join(FIX, path)])
add("dir_for", ["C:/game/Title"])
add("dir_for", ["C:/game/Title/"])
add("dir_for", ["relative/game"])
add("dir_for", ["C:/game/../other"])
add("dir_for", [{"$path": os.path.join(FIX, "basic")}])
add("dir_for", [None])
add("dir_for", [5])
add("dir_for", [{}])
add("dir_for", [[]])

for fix_id in ["fix-one", "online-fix:5e01/é", "", "a/b", "cafe\u0301"]:
    add("path_for", [{"$path": os.path.join(FIX, "basic")}, fix_id])
    add("path_for", [os.path.join(FIX, "basic"), fix_id])
add("path_for", ["C:/game/Title", "fix/x"])
add("path_for", [None, "x"])

for name in ["basic", "drifted", "gone", "partly", "legacy", "coerce", "empty",
             "invalid", "many", "unicode", "outside_record", "blocked",
             "missing-dir", "."]:
    path = os.path.join(FIX, name)
    add("list_all", [{"$path": path}])
    add("list_all", [path])
    add("applied", [{"$path": path}])
    add("applied", [path])
add("list_all", ["C:/nonexistent-game-dir"])
add("list_all", [None])
add("list_all", [5])
add("applied", ["C:/nonexistent-game-dir"])
add("applied", [{}])

reads = [
    ("basic", "fix-one"), ("drifted", "fix-drift"), ("gone", "fix-gone"),
    ("partly", "fix-partly"), ("legacy", "legacy"), ("coerce", "coerce"),
    ("empty", "fix-empty"), ("invalid", "broken"), ("invalid", "list"),
    ("invalid", "nofix"), ("invalid", "zero"), ("invalid", "bad bytes"),
    ("invalid", "upper"), ("invalid", "UPPER"), ("invalid", "notjson"),
    ("many", "a-fix"), ("unicode", "online-fix:5e01/é"),
    ("outside_record", "escape"), ("blocked", "x"), ("basic", "unknown"),
    ("basic", ""), ("missing-dir", "x"),
]
for name, fix_id in reads:
    path = os.path.join(FIX, name)
    add("read", [{"$path": path}, fix_id])
    add("read", [path, fix_id])
add("read", ["C:/nonexistent-game-dir", "x"])
add("read", [None, "x"])


def entry_marker(rel="", action="", hash_after="", **extra):
    attrs = {"relative_path": rel, "action": action, "hash_after": hash_after}
    attrs.update(extra)
    return {"$object": "Entry", "attrs": attrs}


def record_marker(appid=0, fix_id="", title="", applied_at="", source="",
                  files=None, manifests=None, omit=()):
    attrs = {"appid": appid, "fix_id": fix_id, "title": title,
             "applied_at": applied_at, "source": source,
             "files": files or [], "manifests": manifests or []}
    for key in omit:
        attrs.pop(key, None)
    return {"$object": "Record", "attrs": attrs}


def applied_marker(record, state="", present=0, drifted=0, missing=0):
    return {"$object": "Applied", "attrs": {
        "record": record, "state": state, "present": present,
        "drifted": drifted, "missing": missing}}


basic = os.path.join(FIX, "basic")
partly = os.path.join(FIX, "partly")
for name in ["basic", "partly", "drifted", "gone", "empty", "missing-dir"]:
    path = os.path.join(FIX, name)
    for fix_id in ["fix-one", "fix-partly", "unknown"]:
        add("read", [{"$path": path}, fix_id])

add("state", [{"$path": basic}, record_marker(
    100, "fix-one", "My Game", "t", "s",
    [entry_marker("a.dll", "added", sha(b"alpha bytes")),
     entry_marker("sub\\b.txt", "modified", sha(b"beta bytes\n"))], [20, 10])])
add("state", [{"$path": partly}, record_marker(
    400, "fix-partly", "Partly", "t", "p",
    [entry_marker("keep.txt", "added", sha(b"keep")),
     entry_marker("missing.txt", "added", sha(b"missing")),
     entry_marker("changed.txt", "modified", sha(b"old content"))], [7])])
add("state", [basic, record_marker(fix_id="empty-files")])
add("state", [basic, record_marker(
    fix_id="all-gone", files=[entry_marker("nope.dll", "added", "abc")])])
add("state", [basic, record_marker(
    fix_id="outside", files=[entry_marker("../outside.txt", "added", sha(b"x"))])])
add("state", [basic, record_marker(
    fix_id="abs", files=[entry_marker(os.path.join(FIX, "basic", "a.dll"),
                                      "added", sha(b"alpha bytes"))])])
add("state", [basic, record_marker(
    fix_id="bare", files=[entry_marker(
        "a.dll", "added",
        hashlib.sha256(b"alpha bytes").hexdigest().upper())])])
add("state", [basic, record_marker(
    fix_id="empty-hash", files=[entry_marker("a.dll", "added", "")])])
add("state", [basic, record_marker(
    fix_id="spaces", files=[entry_marker("a.dll", "added", "  sha256:" +
                                         hashlib.sha256(b"alpha bytes").hexdigest() + " ")])])
add("state", [{"$path": FIX}, record_marker(
    fix_id="dir-entry", files=[entry_marker("basic", "added", "")])])
add("state", [{"$path": basic}, record_marker(
    omit=("appid", "title", "applied_at", "source", "manifests", "files"))])
add("state", [{"$path": basic}, record_marker(
    fix_id="weird-hash", files=[entry_marker("a.dll", "added", 5)])])
# malformed record inputs
add("state", [basic, {}])
add("state", [basic, {"$object": "Record", "attrs": None}])
add("state", [basic, {"$object": "Record", "attrs": {"fix_id": "x"}}])
add("state", [basic, None])
add("state", [basic, 5])
add("state", [basic, []])
add("state", [None, record_marker(fix_id="x")])
add("state", [5, record_marker(fix_id="x")])

# describe_one across states, labels, manifests and counts
records = [
    record_marker(1, "abcdef1234567890", "Title Here", "2026-01-01", "s", [], []),
    record_marker(2, "abcdef1234567890", "", "2026-01-01", "s", [], [5, 2, 5]),
    record_marker(3, "short", "Name", "t", "s", [entry_marker("a"), entry_marker("b")], [9]),
    record_marker(4, "", "", "t", "s", [], []),
    record_marker(5, "onlysix", "", "t", "s", [], [1]),
    record_marker(6, "x", "T", "t", "s",
                  [entry_marker("a", "added", "h"), entry_marker("b")], [100]),
]
states = [("applied", 2, 0, 0), ("drifted", 2, 1, 0), ("gone", 0, 0, 2),
          ("partly-gone", 1, 1, 1), ("", 0, 0, 0), ("other", 3, 2, 1)]
for idx, record in enumerate(records):
    state_name, present, drifted, missing = states[idx % len(states)]
    add("describe_one", [applied_marker(record, state_name, present, drifted, missing)])
add("describe_one", [applied_marker(records[2], "applied", 2, 0, 0)])
add("describe_one", [applied_marker(
    record_marker(1, "f", "T", "t", "s", [], [1, 2, 3]), "gone", 0, 0, 1)])
# malformed / minimal applied inputs
add("describe_one", [{"$object": "Applied", "attrs": {
    "record": {"$object": "Record", "attrs": {}}}}])
add("describe_one", [applied_marker({"$object": "Record", "attrs": None}, "applied")])
add("describe_one", [{}])
add("describe_one", [{"$object": "Applied", "attrs": None}])
add("describe_one", [None])
add("describe_one", [5])
add("describe_one", [{"$object": "Applied", "attrs": {"record": records[0]}}])

# write
wrecords = [
    record_marker(10, "write-one", "Write Game", "2026-01-01T00:00:00+00:00",
                  "w.zip", [entry_marker("a.dll", "added", "aa"),
                            entry_marker("sub\\b.txt", "modified", "bb")], [3, 1, 3]),
    record_marker(0, "", "", "", "", [], []),
    record_marker(77, "unicode/café", "Ünïcode", "t", "s",
                  [entry_marker("файл.txt", "added", "hash")], []),
    record_marker("x", "appid-str", "T", "t", "s",
                  [entry_marker()], [5]),
]
for record in wrecords:
    add("write", [{"$path": os.path.join(FIX, "write_basic")}, record])
add("write", [os.path.join(FIX, "write_unicode"), wrecords[2]])
add("write", [os.path.join(FIX, "write_unicode"), wrecords[1]])
# record opened missing fields (Record defaults)
add("write", [{"$path": os.path.join(FIX, "write_basic")},
              record_marker(omit=("appid", "title", "applied_at", "source", "manifests", "files"))])
add("write", [os.path.join(FIX, "write_error"), wrecords[0]])
add("write", [os.path.join(FIX, "..", "write_outside"), wrecords[0]])
add("write", [None, wrecords[0]])
add("write", [os.path.join(FIX, "write_basic"), None])
add("write", [os.path.join(FIX, "write_basic"), {}])
add("write", [os.path.join(FIX, "write_basic"), {"$object": "Record", "attrs": None}])

out = os.path.join(ROOT, "fixrecord_inputs.jsonl")
with open(out, "w", encoding="utf-8", newline="\n") as handle:
    for row in rows:
        handle.write(json.dumps(row, ensure_ascii=False) + "\n")
print("inputs:", len(rows))
