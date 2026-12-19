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


def journal(path, data):
    write(os.path.join(path, ".zaku-fix.json"), json.dumps(data, indent=2) + "\n")


def fresh(name):
    path = os.path.join(FIX, name)
    if os.path.isdir(path):
        shutil.rmtree(path)
    os.makedirs(path, exist_ok=True)
    return path


# basic: created files, appid in the game root
p = fresh("basic")
journal(p, {"version": 2, "tool": "zaku", "tool_version": 2,
            "created": ["Zakuinfo.txt", "steam_api64.dll"], "replaced": []})
write(os.path.join(p, "Zakuinfo.txt"), "Patched by zaku 1.0 on 2026-01-01.\n")
write(os.path.join(p, "steam_api64.dll"), b"MZ patched dll bytes \x00\x01")
write(os.path.join(p, "steam_appid.txt"), "12345\n")

# settings appid only
p = fresh("settings_appid")
journal(p, {"created": ["steam_settings/steam_appid.txt"], "replaced": []})
write(os.path.join(p, "steam_settings", "steam_appid.txt"), " 777 \n")
write(os.path.join(p, "steam_settings", "configs.app.ini"), "[app::general]\n")

# replaced with a paired backup, plus a created file
p = fresh("replaced")
journal(p, {"version": 2, "tool": "zaku",
            "created": ["newfile.txt", "steam_api64.dll"],
            "replaced": ["steam_api64.dll"],
            "backups": [{"name": "steam_api64.dll", "backup": "steam_api64.dll.zaku.bak"}]})
write(os.path.join(p, "steam_api64.dll"), b"new api dll")
write(os.path.join(p, "steam_api64.dll.zaku.bak"), b"old api dll")
write(os.path.join(p, "newfile.txt"), "new\n")

# replaced without a backups entry, backup present with the steamstub suffix
p = fresh("probed")
journal(p, {"created": ["game.exe"], "replaced": ["game.exe"]})
write(os.path.join(p, "game.exe"), b"patched exe")
write(os.path.join(p, "game.exe.steamstub.bak"), b"packed exe")
write(os.path.join(p, "game.exe.zaku.bak"), b"wrong suffix backup")

# replaced whose backup file does not exist
p = fresh("no_backup_file")
journal(p, {"created": ["game.exe"], "replaced": ["game.exe"]})
write(os.path.join(p, "game.exe"), b"patched exe")

# a directory entry covers the whole tree, and a named file overlaps it
p = fresh("dir_entry")
journal(p, {"created": ["steam_settings", "steam_settings/configs.app.ini",
                        "steam_settings/sub"], "replaced": []})
write(os.path.join(p, "steam_settings", "configs.app.ini"), "appid = 9\n")
write(os.path.join(p, "steam_settings", "controller", "glyphs", "a.png"), b"png1")
write(os.path.join(p, "steam_settings", "controller", "glyphs", "B.png"), b"png2")
write(os.path.join(p, "steam_settings", "sounds", "click.wav"), b"wav")
write(os.path.join(p, "steam_settings", "sub", "deep", "x.txt"), "deep\n")

# only backups in created: nothing to package
p = fresh("backups_only")
journal(p, {"created": ["x.steamstub.bak", "y.zaku.bak"], "replaced": []})
write(os.path.join(p, "x.steamstub.bak"), b"bak")
write(os.path.join(p, "y.zaku.bak"), b"bak")

# a created entry missing on disk
p = fresh("missing_file")
journal(p, {"created": ["present.dll", "missing.dll"], "replaced": []})
write(os.path.join(p, "present.dll"), b"dll")

# a created entry pointing outside the game directory
p = fresh("outside")
journal(p, {"created": ["../outside.txt", "ok.dll"], "replaced": []})
write(os.path.join(p, "ok.dll"), b"ok")

# a backup pointing outside the game directory
p = fresh("outside_backup")
journal(p, {"created": ["a.dll"], "replaced": ["a.dll"],
            "backups": [{"name": "a.dll", "backup": "../evil.bak"}]})
write(os.path.join(p, "a.dll"), b"patched")

# legacy journal location
p = fresh("legacy")
write(os.path.join(p, "steam_settings", ".zaku-journal.json"),
      json.dumps({"created": ["game.dll"], "replaced": []}) + "\n")
write(os.path.join(p, "game.dll"), b"legacy dll")

# corrupt journal, a non-dict journal and an empty journal
p = fresh("corrupt")
write(os.path.join(p, ".zaku-fix.json"), "{not json\n")
p = fresh("non_dict")
write(os.path.join(p, ".zaku-fix.json"), "[1, 2]\n")
p = fresh("empty_journal")
write(os.path.join(p, ".zaku-fix.json"), "{}\n")

# invalid appid in the game root, valid in steam_settings
p = fresh("bad_appid")
journal(p, {"created": ["a.dll"], "replaced": []})
write(os.path.join(p, "a.dll"), b"a")
write(os.path.join(p, "steam_appid.txt"), "notanumber")
write(os.path.join(p, "steam_settings", "steam_appid.txt"), "42")

# zero appid does not stop the settings fallback
p = fresh("zero_appid")
journal(p, {"created": ["a.dll"], "replaced": []})
write(os.path.join(p, "a.dll"), b"a")
write(os.path.join(p, "steam_appid.txt"), "0")
write(os.path.join(p, "steam_settings", "steam_appid.txt"), "314")

# unicode names and a name containing a backslash
p = fresh("unicode")
journal(p, {"created": ["\u0444\u0430\u0439\u043b.dll", "sub\\win.txt"], "replaced": []})
write(os.path.join(p, "\u0444\u0430\u0439\u043b.dll"), b"unicode")
write(os.path.join(p, "sub", "win.txt"), "win\n")

rows = []


def add(fn, args):
    rows.append({"fn": fn, "args": args})


for name in ("basic", "settings_appid", "replaced", "probed", "no_backup_file",
             "dir_entry", "backups_only", "missing_file", "outside",
             "outside_backup", "legacy", "corrupt", "non_dict", "empty_journal",
             "bad_appid", "zero_appid", "unicode"):
    path = os.path.join(FIX, name)
    add("collect", [{"$path": path}])
    add("collect", [path])
missing = os.path.join(FIX, "nope")
add("collect", [{"$path": missing}])
add("collect", ["not a directory"])
add("collect", [""])
add("collect", [None])
add("collect", [5])
add("collect", [[1]])
add("collect", [{}])


def entry(arcname, sha256, size, **extra):
    attrs = {"arcname": arcname, "source": {"$path": "C:\\game\\" + arcname},
             "sha256": sha256, "size": size}
    attrs.update(extra)
    return {"$object": "Entry", "attrs": attrs}


def crack(appid, entries, problems=""):
    return {"$object": "Crack", "attrs": {"appid": appid, "entries": entries,
                                          "problems": problems}}


add("manifest", [crack(0, [])])
add("manifest", [crack(620, [entry("a.dll", "aa", 12)])])
add("manifest", [crack(620, [
    entry("a.dll", "aa", 12, replaces="", original_sha256=""),
    entry("b.dll", "bb", 34, replaces="b.dll", original_sha256="orig"),
    entry("c.dll", "cc", 0, replaces="c.dll"),
    entry("d.dll", "dd", 5, original_sha256="onlyorig"),
])])
add("manifest", [crack(620, [entry("", "", 1)])])
add("manifest", [crack(0, [entry("\u0444\u0430\u0439\u043b.dll", "ff", 7,
                                  replaces="\u0444\u0430\u0439\u043b.dll",
                                  original_sha256="00")])])
add("manifest", [crack(1, [entry("a.dll", "aa", 2, replaces="a.dll", original_sha256="")])])
# missing optional attributes rely on the dataclass defaults
add("manifest", [{"$object": "Crack", "attrs": {"entries": [
    {"$object": "Entry", "attrs": {"arcname": "a.dll", "source": {"$path": "C:\\a.dll"},
                                    "sha256": "aa", "size": 1}}]}}])
# error paths
add("manifest", [crack(0, [{"$object": "Entry", "attrs": None}])])
add("manifest", [crack(0, [{"$object": "Entry", "attrs": {"arcname": "a"}}])])
add("manifest", [{"$object": "Crack", "attrs": {"appid": 0, "problems": []}}])
add("manifest", [{"$object": "Crack", "attrs": {"appid": 0, "entries": "nope"}}])
add("manifest", [5])
add("manifest", [None])
add("manifest", [{}])

out = os.path.join(ROOT, "crackzip_inputs.jsonl")
with open(out, "w", encoding="utf-8", newline="\n") as handle:
    for row in rows:
        handle.write(json.dumps(row, ensure_ascii=False) + "\n")
print("inputs:", len(rows))
