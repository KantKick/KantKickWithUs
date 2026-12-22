"""Create the fixtures and the real-path inputs for fixapply-rs.

Run before every `record`, `diff` and `gate`. It rebuilds the game folders
fresh (so `apply` writes the same `added`/`modified` answers each time) and
writes `fixapply_inputs.jsonl` with absolute paths on this machine.
"""

import json
import os
import shutil
import zipfile

ROOT = os.path.dirname(os.path.abspath(__file__))
FIX = os.path.join(ROOT, "fixtures")
INPUTS = os.path.join(ROOT, "fixapply_inputs.jsonl")

ZIP_FIX = os.path.join(FIX, "zip", "fix.zip")
ZIP_ONLYDIR = os.path.join(FIX, "zip", "onlydir.zip")
ZIP_BAD = os.path.join(FIX, "zip", "bad.zip")
ZIP_ESCAPE = os.path.join(FIX, "zip", "escape.zip")
GAME_APPLY = os.path.join(FIX, "game_apply")
GAME_APPLY2 = os.path.join(FIX, "game_apply2")
GAME_DRY = os.path.join(FIX, "game_dry")
GAME_CONFLICT = os.path.join(FIX, "game_conflict")
GAME_BUILD = os.path.join(FIX, "game_build")
GAME_BUILD_MISMATCH = os.path.join(FIX, "game_build_mismatch")
GAME_BUILD_GLOB = os.path.join(FIX, "game_build_glob")
BUILD_ARCHIVE = os.path.join(FIX, "build", "fixb.zip")
BUILD_BAD_ARCHIVE = os.path.join(FIX, "build_bad", "fixb.zip")
LUA_DIR = os.path.join(FIX, "lua")

FOLDER_MANIFEST = "2378265908064537538"
OTHER_MANIFEST = "1111111111111111111"


def lua_text(rows):
    lines = ["addappid(3768760)", "addappid(658620,0,\"" + "0" * 64 + "\")"]
    for depot, manifest in rows:
        lines.append(f'setManifestid({depot},"{manifest}")')
    return "\n".join(lines) + "\n"

# Fixed date/time in every entry keeps the zip bytes the same on every run.
STAMP = (2020, 1, 1, 0, 0, 0)


def fresh_dir(path):
    if os.path.isdir(path):
        shutil.rmtree(path)
    elif os.path.exists(path):
        os.remove(path)
    os.makedirs(path, exist_ok=True)
    return path


def write_zip(path, entries):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as handle:
        for name, data in entries:
            info = zipfile.ZipInfo(name, date_time=STAMP)
            info.compress_type = zipfile.ZIP_DEFLATED
            handle.writestr(info, data)


def main():
    os.makedirs(FIX, exist_ok=True)

    write_zip(
        ZIP_FIX,
        [
            ("steam_settings/", b""),
            ("steam_settings/steam_appid.txt", b"552520\n"),
            ("steam_api64.dll", b"MZ" + b"\0" * 32),
            ("readme.txt", b"fix readme\n"),
        ],
    )
    write_zip(ZIP_ONLYDIR, [("empty/", b"")])
    write_zip(ZIP_ESCAPE, [("../evil.txt", b"escape\n")])
    with open(ZIP_BAD, "wb") as handle:
        handle.write(b"not a zip at all")

    fresh_dir(GAME_APPLY)
    with open(os.path.join(GAME_APPLY, "steam_api64.dll"), "wb") as handle:
        handle.write(b"OLD" + b"\0" * 61)

    fresh_dir(GAME_APPLY2)
    with open(os.path.join(GAME_APPLY2, "old.txt"), "wb") as handle:
        handle.write(b"old\n")

    fresh_dir(GAME_DRY)
    with open(os.path.join(GAME_DRY, "game.exe"), "wb") as handle:
        handle.write(b"MZ" + b"\0" * 64)

    fresh_dir(GAME_CONFLICT)
    with open(os.path.join(GAME_CONFLICT, "steamclient64.dll"), "wb") as handle:
        handle.write(b"MZ" + b"\0" * 61)
    with open(os.path.join(GAME_CONFLICT, "steam_api64.dll"), "wb") as handle:
        handle.write(b"OLD" + b"\0" * 61)

    info_text = (
        "Zaku Build Info\n"
        "  App id        3768760\n"
        "    depot     manifest              built\n"
        f"      658620   {FOLDER_MANIFEST}  (unknown)\n"
    )

    def make_build(name, lua_name=None, rows=None):
        fresh_dir(name)
        with open(os.path.join(name, "Zakuinfo.txt"), "w", encoding="utf-8", newline="\n") as handle:
            handle.write(info_text)
        if lua_name:
            with open(os.path.join(name, lua_name), "w", encoding="utf-8", newline="\n") as handle:
                handle.write(lua_text(rows))

    make_build(GAME_BUILD)
    make_build(GAME_BUILD_MISMATCH, "3768760.lua", [(658620, OTHER_MANIFEST)])
    make_build(GAME_BUILD_GLOB, "zz-other.lua", [(658620, OTHER_MANIFEST)])
    fresh_dir(os.path.dirname(BUILD_ARCHIVE))
    shutil.copyfile(ZIP_FIX, BUILD_ARCHIVE)
    with open(os.path.join(os.path.dirname(BUILD_ARCHIVE), "3768760.lua"), "w", encoding="utf-8", newline="\n") as handle:
        handle.write(lua_text([(658620, FOLDER_MANIFEST)]))
    fresh_dir(os.path.dirname(BUILD_BAD_ARCHIVE))
    shutil.copyfile(ZIP_FIX, BUILD_BAD_ARCHIVE)
    with open(os.path.join(os.path.dirname(BUILD_BAD_ARCHIVE), "3768760.lua"), "w", encoding="utf-8", newline="\n") as handle:
        handle.write(lua_text([(658620, OTHER_MANIFEST)]))
    fresh_dir(LUA_DIR)
    with open(os.path.join(LUA_DIR, "mismatch.lua"), "w", encoding="utf-8", newline="\n") as handle:
        handle.write(lua_text([(658620, OTHER_MANIFEST)]))
    with open(os.path.join(LUA_DIR, "match.lua"), "w", encoding="utf-8", newline="\n") as handle:
        handle.write(lua_text([(658620, FOLDER_MANIFEST), (999999, "8888888888888888888")]))
    with open(os.path.join(LUA_DIR, "bad.lua"), "w", encoding="utf-8", newline="\n") as handle:
        handle.write("this is not lua at all (((\n")

    def options(archive, fix_id, title, dry_run, force=False):
        return {
            "$object": "Options",
            "attrs": {
                "archive": archive,
                "fix_id": fix_id,
                "title": title,
                "appid": 0,
                "dry_run": dry_run,
                "force_record": False,
                "force": force,
            },
        }

    lines = [
        # Plan paths first: they write nothing, so later cases see a clean folder.
        {"fn": "plan", "args": [GAME_APPLY, ZIP_FIX]},
        {"fn": "plan", "args": [GAME_APPLY2, ZIP_FIX]},
        {"fn": "plan", "args": [GAME_APPLY, ZIP_ONLYDIR]},
        {"fn": "plan", "args": [GAME_APPLY, ZIP_BAD]},
        {"fn": "plan", "args": [GAME_APPLY, ZIP_ESCAPE]},
        {"fn": "plan", "args": [GAME_DRY, ZIP_FIX]},
        {
            "fn": "apply",
            "args": [GAME_DRY, options(ZIP_FIX, "crakfiles:7848766", "Demo Fix", True)],
        },
        {
            "fn": "apply",
            "args": [
                GAME_CONFLICT,
                options(ZIP_FIX, "conflict-check", "Demo Fix", False),
            ],
        },
        {
            "fn": "apply",
            "args": [GAME_APPLY, options(ZIP_FIX, "crakfiles:7848766", "Demo Fix", False)],
        },
        {
            "fn": "apply",
            "args": [GAME_APPLY, options(ZIP_FIX, "crakfiles:7848766", "Demo Fix", True)],
        },
        {"fn": "apply_zip", "args": [GAME_APPLY2, ZIP_FIX, "online-fix:5e01e852"]},
        # build_mismatch: the archive's lua beside fixb.zip matches; the game
        # folder has none, so the match comes from the archive parent.
        {"fn": "build_mismatch", "args": [BUILD_ARCHIVE, GAME_BUILD, ""]},
        {"fn": "build_mismatch", "args": [BUILD_ARCHIVE, GAME_APPLY, ""]},
        {"fn": "build_mismatch", "args": [ZIP_FIX, GAME_BUILD, ""]},
        {"fn": "build_mismatch", "args": [ZIP_FIX, GAME_BUILD, os.path.join(LUA_DIR, "mismatch.lua")]},
        {"fn": "build_mismatch", "args": [ZIP_FIX, GAME_BUILD, os.path.join(LUA_DIR, "match.lua")]},
        {"fn": "build_mismatch", "args": [ZIP_FIX, GAME_BUILD, os.path.join(LUA_DIR, "bad.lua")]},
        {"fn": "build_mismatch", "args": [ZIP_FIX, GAME_BUILD, os.path.join(LUA_DIR, "absent.lua")]},
        {"fn": "build_mismatch", "args": [ZIP_FIX, GAME_BUILD_MISMATCH, ""]},
        {"fn": "build_mismatch", "args": [ZIP_FIX, GAME_BUILD_MISMATCH, os.path.join(LUA_DIR, "match.lua")]},
        {"fn": "build_mismatch", "args": [BUILD_BAD_ARCHIVE, GAME_BUILD, ""]},
        {"fn": "build_mismatch", "args": [ZIP_FIX, GAME_BUILD_GLOB, ""]},
    ]
    with open(INPUTS, "w", encoding="utf-8", newline="\n") as handle:
        for line in lines:
            handle.write(json.dumps(line) + "\n")
    print("fixtures and inputs written")


if __name__ == "__main__":
    main()
