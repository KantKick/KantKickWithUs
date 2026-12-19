import hashlib
import json
import os
import re
import shutil
import unicodedata
from pathlib import Path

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
    elif os.path.exists(path):
        os.remove(path)
    os.makedirs(path, exist_ok=True)
    return path


def sha(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def put_journal(game, data, legacy=False):
    name = os.path.join("steam_settings", ".zaku-journal.json") if legacy else ".zaku-fix.json"
    write(os.path.join(game, name), json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def slug(name):
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(". ")
    return unicodedata.normalize("NFC", cleaned) or "game"


def digest(root):
    key = str(Path(root).resolve()).casefold().encode("utf-8", "surrogatepass")
    return hashlib.sha256(key).hexdigest()[:8]


def store_receipt(tool_dir, root):
    base = os.path.join(tool_dir, "markers")
    os.makedirs(base, exist_ok=True)
    path = os.path.join(base, f"{slug(os.path.basename(root))}-{digest(root)}.json")
    write(path, "{}\n")
    return path


if os.path.isdir(FIX):
    shutil.rmtree(FIX)
os.makedirs(FIX, exist_ok=True)

# absent
fresh("absent")

# verified with matching hashes
p = fresh("verified")
write(os.path.join(p, "a.dll"), b"alpha bytes")
write(os.path.join(p, "sub", "b.txt"), b"beta bytes\n")
put_journal(p, {
    "tool": "zaku", "tool_version": 2,
    "created": ["a.dll", "sub/b.txt"],
    "hashes": {"a.dll": sha(b"alpha bytes"), "sub/b.txt": sha(b"beta bytes\n")},
})

# verified with no hashes (older journal)
p = fresh("nohash")
write(os.path.join(p, "x.dll"), b"x")
put_journal(p, {"tool": "zaku", "created": ["x.dll"]})

# verified with string version and null tool
p = fresh("strver")
write(os.path.join(p, "a.dll"), b"alpha bytes")
put_journal(p, {"tool": None, "tool_version": "2",
                "hashes": {"a.dll": sha(b"alpha bytes")}})

# modified: changed file
p = fresh("changed")
write(os.path.join(p, "a.dll"), b"different")
put_journal(p, {"tool": "zaku", "tool_version": 2,
                "hashes": {"a.dll": sha(b"alpha bytes")}})

# modified: missing file
p = fresh("gone")
put_journal(p, {"tool": "zaku", "tool_version": 2,
                "hashes": {"missing.dll": sha(b"missing")}})

# modified: created entry outside
p = fresh("outside_created")
put_journal(p, {"tool": "zaku", "created": ["../outside.txt"]})

# modified: hash entry outside
p = fresh("outside_hash")
put_journal(p, {"tool": "zaku", "hashes": {"../outside.txt": "sha256:abc"}})

# foreign
p = fresh("foreign")
put_journal(p, {"tool": "other", "tool_version": 2})

# foreign with non-string writer
p = fresh("foreign_num")
put_journal(p, {"tool": 5})

# legacy journal only
p = fresh("legacy")
write(os.path.join(p, "old.dll"), b"old")
put_journal(p, {"tool": "zaku", "created": ["old.dll"],
                "hashes": {"old.dll": sha(b"old")}}, legacy=True)

# corrupt current, valid legacy fallback
p = fresh("corrupt")
write(os.path.join(p, ".zaku-fix.json"), "{not json")
put_journal(p, {"tool": "zaku", "created": []}, legacy=True)

# non-dict current, valid legacy fallback
p = fresh("listjson")
write(os.path.join(p, ".zaku-fix.json"), "[1, 2, 3]")
put_journal(p, {"tool": "zaku", "created": []}, legacy=True)

# current is a directory
p = fresh("dirjournal")
os.makedirs(os.path.join(p, ".zaku-fix.json"), exist_ok=True)

# replacements fixture
p = fresh("replace")
write(os.path.join(p, "a.dll.steamstub.bak"), b"a")
write(os.path.join(p, "b.dll.zaku.bak"), b"b")
put_journal(p, {
    "tool": "zaku", "replaced": ["c.dll", "a.dll", "b.dll"],
    "backups": [{"name": "a.dll", "backup": "a.dll.zaku.bak"},
                {"name": "b.dll", "backup": "b.dll.zaku.bak"}],
})

# replacements with missing backup key
p = fresh("replace_bad")
put_journal(p, {"tool": "zaku", "replaced": ["x.dll"],
                "backups": [{"name": "x.dll"}]})

# replacements with non-string replaced
p = fresh("replace_odd")
put_journal(p, {"tool": "zaku", "replaced": "ab"})

# note_replacement fixtures
p = fresh("nr_basic")
put_journal(p, {"tool": "zaku", "replaced": ["old.dll"],
                "backups": [{"name": "old.dll", "backup": "old.dll.zaku.bak"}]})
p = fresh("nr_new")
p = fresh("nr_dup")
put_journal(p, {"tool": "zaku", "replaced": ["a.dll", "b.dll"],
                "backups": [{"name": "a.dll", "backup": "a.dll.zaku.bak"},
                            {"name": "a.dll", "backup": "a.dll.steamstub.bak"}]})
p = fresh("nr_missing_backup")
put_journal(p, {"tool": "zaku", "backups": [{"name": "x.dll"}]})
p = fresh("nr_bad_replaced")
put_journal(p, {"tool": "zaku", "replaced": "ab"})

# forget fixtures
p = fresh("fg_basic")
put_journal(p, {"tool": "zaku", "created": []})
p = fresh("fg_missing")
p = fresh("fg_legacy_missing")

# foreign_findings fixtures
p = fresh("ff_clean")
p = fresh("ff_all")
write(os.path.join(p, ".gse_autopatch.json"), "{}\n")
write(os.path.join(p, "steam_emu.ini"), "x")
write(os.path.join(p, "other.rne"), "x")
write(os.path.join(p, "sub", "steam_emu.ini"), "x")
write(os.path.join(p, "sub", "deep", "y.rne"), "x")
write(os.path.join(FIX, "ff_all.autopatch-marker.json"), "{}\n")
p = fresh("ff_unicode ß")
write(os.path.join(p, "steam_emu.ini"), "x")
p = fresh(".hidden")
write(os.path.join(p, "a.rne"), "x")
p = fresh("ff_file")
write(os.path.join(FIX, "ff_file_target"), "not a dir")

tool_dir = fresh("toolstore")
store_receipt(tool_dir, os.path.join(FIX, "ff_all"))
store_receipt(tool_dir, os.path.join(FIX, "ff_unicode ß"))
store_receipt(tool_dir, os.path.join(FIX, ".hidden"))

# write fixtures
p = fresh("w_basic")
write(os.path.join(p, "a.dll"), b"alpha bytes")
write(os.path.join(p, "b.dll"), b"beta")
fresh("w_unicode")
fresh("w_float")
fresh("w_bigint")
fresh("w_new")
p = fresh("w_error")
write(os.path.join(p, "file.txt"), "x")
fresh("w_markers")

rows = []


def add(fn, args):
    rows.append({"fn": fn, "args": args})


def jpath(name):
    return {"$path": os.path.join(FIX, name)}


# tool_version
add("tool_version", [])

# hash_file
add("hash_file", [jpath("verified/a.dll")])
add("hash_file", [os.path.join(FIX, "verified", "a.dll")])
add("hash_file", [jpath("verified/sub/b.txt")])
add("hash_file", [jpath("verified/missing.dll")])
add("hash_file", [jpath("verified")])
add("hash_file", [jpath("absent")])
add("hash_file", [None])
add("hash_file", [5])

# path_for
for name in ["verified", "absent", "legacy"]:
    add("path_for", [jpath(name)])
    add("path_for", [os.path.join(FIX, name)])
add("path_for", ["C:/game/Title"])
add("path_for", ["relative/game"])
add("path_for", [None])
add("path_for", [5])

# read
for name in ["absent", "verified", "nohash", "strver", "changed", "gone",
             "outside_created", "outside_hash", "foreign", "foreign_num",
             "legacy", "corrupt", "listjson", "dirjournal", "replace",
             "replace_bad", "replace_odd", "nr_basic", "nr_dup",
             "nr_missing_backup", "fg_basic", "ff_all", "w_basic"]:
    add("read", [jpath(name)])
    add("read", [os.path.join(FIX, name)])
add("read", ["C:/nonexistent-game-dir"])
add("read", [None])
add("read", [5])

# state
for name in ["absent", "verified", "nohash", "strver", "changed", "gone",
             "outside_created", "outside_hash", "foreign", "foreign_num",
             "legacy", "corrupt", "listjson", "dirjournal", "replace",
             "replace_bad", "replace_odd", "nr_basic", "fg_basic",
             "ff_all", "w_basic"]:
    add("state", [jpath(name)])
    add("state", [os.path.join(FIX, name)])
add("state", ["C:/nonexistent-game-dir"])
add("state", [None])
add("state", [5])

# replacements
for name in ["absent", "verified", "replace", "replace_bad", "replace_odd",
             "legacy", "corrupt", "dirjournal", "foreign"]:
    add("replacements", [jpath(name)])
    add("replacements", [os.path.join(FIX, name)])
add("replacements", ["C:/nonexistent-game-dir"])
add("replacements", [None])
add("replacements", [5])

# join_and
for items in [[], ["a"], ["a", "a"], ["b", "a", "a"], ["c", "a", "b"],
              ["z", "y", "x", "w"], ["é", "a", "é"], ["", "a", ""],
              ["one", "two"]]:
    add("join_and", [items])

# foreign_findings
for name in ["ff_clean", "ff_all", "ff_unicode ß", ".hidden", "absent",
             "ff_file_target"]:
    add("foreign_findings", [jpath(name)])
    add("foreign_findings", [os.path.join(FIX, name)])
add("foreign_findings", [jpath("ff_all"), jpath("toolstore")])
add("foreign_findings", [jpath("ff_all"), os.path.join(FIX, "toolstore")])
add("foreign_findings", [jpath("ff_unicode ß"), jpath("toolstore")])
add("foreign_findings", [jpath(".hidden"), jpath("toolstore")])
add("foreign_findings", [jpath("ff_clean"), jpath("toolstore")])
add("foreign_findings", [jpath("ff_all"), jpath("missing-tool-dir")])
add("foreign_findings", [jpath("ff_all"), ""])
add("foreign_findings", [jpath("ff_all"), None])
add("foreign_findings", ["C:/nonexistent-game-dir"])
add("foreign_findings", [None])
add("foreign_findings", [5])

# note_replacement (idempotent when run again on the same fixture)
add("note_replacement", [jpath("nr_basic"), "new.dll", "new.dll.zaku.bak"])
add("note_replacement", [os.path.join(FIX, "nr_basic"), "new.dll", "new.dll.zaku.bak"])
add("note_replacement", [jpath("nr_new"), "first.dll", "first.dll.zaku.bak"])
add("note_replacement", [jpath("nr_dup"), "a.dll", "a.dll.zaku.bak"])
add("note_replacement", [jpath("nr_dup"), "c.dll", "c.dll.zaku.bak"])
add("note_replacement", [jpath("nr_missing_backup"), "x.dll", "x.dll.zaku.bak"])
add("note_replacement", [jpath("nr_bad_replaced"), "a.dll", "a.dll.zaku.bak"])
add("note_replacement", [jpath("absent"), "only.dll", "only.dll.zaku.bak"])
add("note_replacement", [None, "a", "b"])
add("note_replacement", [5, "a", "b"])

# forget: True cases first, then a write recreates the journal so a repeated diff matches
add("forget", [jpath("fg_basic")])
add("forget", [os.path.join(FIX, "fg_basic")])
add("forget", [jpath("fg_missing")])
add("forget", [jpath("fg_legacy_missing")])
add("forget", [jpath("absent")])
add("forget", [jpath("ff_file_target")])
add("forget", [None])
add("forget", [5])

# write (idempotent)
add("write", [jpath("w_basic"), {
    "created": ["a.dll", "b.dll"], "replaced": ["b.dll"],
    "backups": [{"name": "b.dll", "backup": "b.dll.zaku.bak"}],
    "hashes": {"a.dll": "sha256:old"},
}])
add("write", [os.path.join(FIX, "w_basic"), {"created": ["a.dll"]}])
add("write", [jpath("w_unicode"), {
    "title": "Ünïcode 😀 \u2028 \x7f \x00\x1f \b\f\n\r\t \"quote\" \\slash/",
    "nested": {"z": [1, 2.5, True, False, None], "a": {"k": "v"}},
    "created": ["файл.txt"],
}])
add("write", [jpath("w_float"), {"f": 1.5, "g": 1e20, "h": 1e-5, "i": 0.1,
                                 "j": -0.0, "k": 1e15}])
add("write", [jpath("w_bigint"), {"big": {"$int": "123456789012345678901234567890"}}])
add("write", [jpath("w_new"), {"created": []}])
add("write", [jpath("w_markers"), {"t": {"$tuple": ["a", 1]},
                                   "n": {"$num": "NaN"},
                                   "inf": {"$num": "Infinity"},
                                   "ninf": {"$num": "-Infinity"},
                                   "neg0": {"$num": "-0"},
                                   "u": {"$utf16": [0xD800, 0x61]},
                                   "c": {"$codepoints": [0x1F600, 0xE9]}}])
add("write", [jpath("w_markers"), {"s": {"$set": [1, 2]}}])
add("write", [jpath("w_markers"), {"p": {"$path": "C:/x"}}])
add("write", [jpath("w_markers"), {"b": {"$bytes": "AA=="}}])
add("write", [jpath("w_markers"), {"created": 5}])
add("write", [jpath("w_markers"), {"created": ["../outside.txt"]}])
add("write", [jpath("w_markers"), {"backups": [{"backup": "a.dll"}]}])
add("write", [jpath("w_markers"), {"backups": [{"name": "a.dll"}]}])
add("write", [jpath("w_markers"), {"hashes": {"a.dll": "sha256:x"}}])
add("write", [jpath("w_error/file.txt"), {"created": []}])
add("write", [jpath("fg_basic"), {"created": []}])
add("write", [None, {"created": []}])
add("write", [5, {"created": []}])
add("write", [jpath("w_markers"), None])
add("write", [jpath("w_markers"), 5])
add("write", [jpath("w_markers"), []])

out = os.path.join(ROOT, "fixjournal_inputs.jsonl")
with open(out, "w", encoding="utf-8", newline="\n") as handle:
    for row in rows:
        handle.write(json.dumps(row, ensure_ascii=False) + "\n")
print("inputs:", len(rows))
