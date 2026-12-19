"""Reset the archive-rs fixtures and write inputs.jsonl.

Run before record, diff and gate:
    python rust/archive-rs/fixtures/make_fixtures.py
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

HERE = Path(__file__).resolve().parent
CRATE = HERE.parent
FIX = HERE


def write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def base_game(dest: Path) -> None:
    write(dest / ".zaku-fix.json", b'{"patched": true}\n')
    write(dest / "game.exe", b"GAME-EXE-12\n")
    write(dest / "notes.txt", b"note file\n")
    write(dest / "data" / "a.bin", bytes(range(8)))
    write(dest / "data" / "sub" / "b.bin", b"\x00\x01\x02")
    write(dest / ".zaku" / "journal.json", b'{"ok": true}\n')
    write(dest / "DepotDownloader" / "excluded.tmp", b"must not count")
    write(dest / ".DepotDownloader" / "included.tmp", b"counted")


def reset() -> None:
    for name in (
        "game",
        "game_inplace",
        "game_merge",
        "game_bad",
        "game_extra",
        "unpatched",
        "plainfile",
        "extras",
        "extras_same",
        "extras_two",
        "stage_game",
        "stage_merge",
        "stage_bad",
        "stage_created",
        "stage_newdir",
    ):
        target = FIX / name
        if target.is_dir():
            shutil.rmtree(target)
        elif target.exists():
            target.unlink()
    for p in FIX.iterdir():
        if p.is_file() and p.suffix.lower() in (".7z", ".rar"):
            p.unlink()
    for leftover in ("Game [ZAKURO].7z", "Game [ZAKURO].rar", "out.7z"):
        p = FIX / leftover
        if p.exists():
            p.unlink()
    base_game(FIX / "game")
    base_game(FIX / "game_inplace")
    write(FIX / "game_inplace" / "notes.txt", b"extra note\n")
    base_game(FIX / "game_merge")
    write(FIX / "game_merge" / "Mod" / "mod.txt", b"old mod\n")
    write(FIX / "game_merge" / "Mod" / "keep.txt", b"keep me\n")
    base_game(FIX / "game_bad")
    (FIX / "game_bad" / "notes.txt").unlink()
    (FIX / "game_bad" / "notes.txt").mkdir(parents=True, exist_ok=True)
    write(FIX / "game_bad" / "notes.txt" / "inside.txt", b"dir")
    base_game(FIX / "game_extra")
    for name in ("stage_game",):
        base_game(FIX / name)
    base_game(FIX / "stage_merge")
    write(FIX / "stage_merge" / "Mod" / "mod.txt", b"old mod\n")
    write(FIX / "stage_merge" / "Mod" / "keep.txt", b"keep me\n")
    base_game(FIX / "stage_bad")
    (FIX / "stage_bad" / "notes.txt").unlink()
    (FIX / "stage_bad" / "notes.txt").mkdir(parents=True, exist_ok=True)
    write(FIX / "stage_bad" / "notes.txt" / "inside.txt", b"dir")
    write(FIX / "unpatched" / "readme.txt", b"not patched\n")
    write(FIX / "plainfile", b"x")
    write(FIX / "extras" / "notes.txt", b"extra note\n")
    write(FIX / "extras" / "Mod" / "mod.txt", b"mod v1\n")
    write(FIX / "extras" / "Mod" / "sub" / "extra.bin", b"\x01\x02")
    write(FIX / "extras_same" / "notes.txt", b"extra note\n")
    write(FIX / "extras_two" / "other.txt", b"other\n")
    for name in (
        "game [ZAKURO].7z",
        "game [ZAKURO].rar",
        "game TAG.7z",
        "game  .7z",
        "game [X].7z",
        "out.7z",
        "out.rar",
        "out2.7z",
    ):
        write(FIX / name, b"placeholder archive\n")


def path(p: Path) -> dict:
    return {"$path": str(p)}


def se(game_dir, items, dry_run=True):
    return {"fn": "stage_extras", "args": [game_dir, items], "kwargs": {"dry_run": dry_run}}


def main() -> int:
    reset()
    game = FIX / "game"
    stage = FIX / "stage_game"
    extras = FIX / "extras"
    notes = extras / "notes.txt"
    mod = extras / "Mod"
    seven = r"C:\Program Files\7-Zip\7z.exe"
    rar = r"C:\Program Files\WinRAR\Rar.exe"

    lines = [
        # available
        {"fn": "available", "args": []},
        {"fn": "available", "args": [1]},
        # find_tool
        {"fn": "find_tool", "args": []},
        {"fn": "find_tool", "args": [""]},
        {"fn": "find_tool", "args": ["7z"]},
        {"fn": "find_tool", "args": ["7Z"]},
        {"fn": "find_tool", "args": ["rar"]},
        {"fn": "find_tool", "args": [" rar "]},
        {"fn": "find_tool", "args": ["7z "]},
        {"fn": "find_tool", "args": ["zip"]},
        {"fn": "find_tool", "args": ["tar"]},
        {"fn": "find_tool", "args": ["7z", "extra"]},
        # output_name
        {"fn": "output_name", "args": [path(FIX / "Game Name"), "7z"]},
        {"fn": "output_name", "args": [path(FIX / "Game Name"), "rar", ""]},
        {"fn": "output_name", "args": [path(FIX / "Game Name"), "7z", "TAG"]},
        {"fn": "output_name", "args": [path(FIX / "Game Name"), "7z", " "]},
        {"fn": "output_name", "args": [path(FIX / "Game Name"), "7z", "[x]"]},
        {"fn": "output_name", "args": [path("relative"), "7z"]},
        {"fn": "output_name", "args": [path("a/b"), "rar", "T"]},
        {"fn": "output_name", "args": [path("foo/"), "7z"]},
        {"fn": "output_name", "args": [path("C:/"), "7z"]},
        {"fn": "output_name", "args": [path("C:/x/y"), "rar", "t"]},
        {"fn": "output_name", "args": [path(game), ""]},
        {"fn": "output_name", "args": []},
        # stage_extras: dry-run and errors
        se(path(game), []),
        se(path(game), None),
        se(path(game), ""),
        se(path(game), [], False),
        se(str(game), []),
        se(str(game), [str(notes)]),
        se(path(game), [str(notes), str(mod)]),
        se(path(game), ["  " + str(notes) + "  "]),
        se(path(game), ['"' + str(notes) + '"']),
        se(path(game), [str(game)]),
        se(path(game), [str(game / "notes.txt")]),
        se(path(game), [path(notes)]),
        se(path(game), [str(notes), "", " ", str(mod)]),
        se(path(game), [str(FIX / "missing-extra")]),
        se(path(game), [str(notes)] * 6),
        se(path(game), ["a", "b", "c", "d", "e", "f"]),
        se(path(game), [str(notes)] * 5),
        se(path(game), [str(FIX / "missing-extra"), str(FIX / "missing-two")]),
        se(path(game), [123]),
        se(path(game), [None]),
        se(path(game), [True]),
        se(path(game), 5),
        se(path(game), {"a": 1}),
        se(path(game), ["a", "b"]),
        se(None, []),
        se(1, []),
        {"fn": "stage_extras", "args": [path(game)]},
        se(path(game), [str(notes)], True),
        # stage_extras: real copies on dedicated fixtures
        se(path(stage), [str(notes)], False),
        se(path(stage), [str(notes)], False),
        se(path(stage), [str(mod)], False),
        se(path(stage), [str(mod)], False),
        se(path(stage), [str(notes), str(mod)], False),
        se(path(FIX / "game_inplace"), [str(notes)], False),
        se(path(FIX / "game_merge"), [str(mod)], False),
        se(path(FIX / "game_bad"), [str(notes)], False),
        se(str(FIX / "stage_created"), [str(notes)], False),
        se(str(FIX / "stage_newdir"), [str(notes)]),
        se("~", []),
        # build: failures before any archiver runs
        {"fn": "build", "args": [path(FIX / "missing-game")], "kwargs": {"dry_run": True}},
        {"fn": "build", "args": [path(FIX / "plainfile")], "kwargs": {"dry_run": True}},
        {"fn": "build", "args": [str(FIX / "plainfile")], "kwargs": {"dry_run": True}},
        {"fn": "build", "args": [path(game)], "kwargs": {"dry_run": True, "tool": "zip"}},
        {"fn": "build", "args": [path(game)], "kwargs": {"dry_run": True, "extras": [str(FIX / "missing-extra")]}},
        {"fn": "build", "args": [path(game)], "kwargs": {"dry_run": True, "extras": [str(notes)] * 6}},
        {"fn": "build", "args": [path(game)], "kwargs": {"dry_run": False, "tool": "bogus"}},
        {"fn": "build", "args": [path(game)], "kwargs": {"dry_run": False, "extras": [str(FIX / "missing-extra")]}},
        {"fn": "build", "args": [path(FIX / "missing-game")], "kwargs": {"dry_run": False}},
        # build: dry runs
        {"fn": "build", "args": [path(game)], "kwargs": {"dry_run": True}},
        {"fn": "build", "args": [str(game)], "kwargs": {"dry_run": True}},
        {"fn": "build", "args": [path(game)], "kwargs": {"dry_run": True, "tool": "rar"}},
        {"fn": "build", "args": [path(game)], "kwargs": {"dry_run": True, "tool": " 7Z "}},
        {"fn": "build", "args": [path(game)], "kwargs": {"dry_run": True, "tool": "7z", "tag": "TAG"}},
        {"fn": "build", "args": [path(game)], "kwargs": {"dry_run": True, "tool": "7z", "tag": " "}},
        {"fn": "build", "args": [path(game)], "kwargs": {"dry_run": True, "tag": "[X]"}},
        {"fn": "build", "args": [path(game), path(FIX / "out.7z")], "kwargs": {"dry_run": True}},
        {"fn": "build", "args": [path(game), str(FIX / "out.rar")], "kwargs": {"dry_run": True, "tool": "rar"}},
        {"fn": "build", "args": [path(game), ""], "kwargs": {"dry_run": True}},
        {"fn": "build", "args": [path(game)], "kwargs": {"dry_run": True, "extras": []}},
        {"fn": "build", "args": [path(game)], "kwargs": {"dry_run": True, "extras": [str(notes)]}},
        {"fn": "build", "args": [path(game)], "kwargs": {"dry_run": True, "extras": [str(notes), str(mod)]}},
        {"fn": "build", "args": [path(game)], "kwargs": {"dry_run": True, "extras": [str(game)]}},
        {"fn": "build", "args": [path(game)], "kwargs": {"dry_run": True, "extras": [path(notes)]}},
        {"fn": "build", "args": [path(FIX / "game_extra"), str(FIX / "out2.7z")], "kwargs": {"dry_run": True, "extras": [str(notes), str(mod)]}},
        {"fn": "build", "args": [path(game)], "kwargs": {"dry_run": True, "extras": [str(notes)] * 5}},
        {"fn": "build", "args": [path(game)], "kwargs": {"dry_run": True, "extras": [str(FIX / "missing-extra")]}},
        {"fn": "build", "args": [], "kwargs": {"dry_run": True}},
        {"fn": "build", "args": [None], "kwargs": {"dry_run": True}},
        {"fn": "build", "args": [1], "kwargs": {"dry_run": True}},
        {"fn": "build", "args": [path(game)], "kwargs": {"dry_run": True, "extras": "x"}},
        {"fn": "build", "args": [path(game)], "kwargs": {"dry_run": True, "extras": 5}},
    ]

    (CRATE / "inputs.jsonl").write_text(
        "\n".join(json.dumps(line, ensure_ascii=False) for line in lines) + "\n",
        encoding="utf-8",
    )
    print("archive-rs fixtures ready;", len(lines), "inputs;", seven, rar)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
