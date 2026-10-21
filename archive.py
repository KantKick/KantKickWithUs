"""Pack a patched game folder so it can be shared.

`crackzip` packages the *patch* -- the journal and the few files the emulator
deploys -- which is the right thing to hand to somebody who already has the
game. This packs the **whole patched folder**, which is the right thing to hand
to somebody who does not, and it is several gigabytes rather than 1.3 MB. That
difference is the whole reason this is a separate command rather than a flag on
`crack`: one is shareable in a chat message and the other is not, and a tool
that pretended otherwise would produce a zip nobody can send.

**The archivers are external and optional.** 7-Zip and WinRAR are found where
they are installed, and the command says which one it used and which it could
not use. Nothing here is a dependency: with neither installed the command
refuses by name and points at the two programs, rather than failing halfway
through with a `FileNotFoundError` from `subprocess`.

The name it packs to is `<Game Name> [ZAKURO].<ext>`. The tag is that of the
tool that made it, and the source this took its shape from (`uc-archiver`,
under OneDrive/Documents/zakuro-tool) writes `[Zakuro]` -- kept byte-identical
rather than respelled, because a file already in the wild carrying that tag
should not become a different file because the capitalisation moved. It is a
default, not a rule: `--tag` overrides it, so one build can carry a different
label without editing this module.

**Extras travel in before the pack.** A pack can take up to a handful of extra
files or folders -- a readme, a patch, a save somebody wants along -- and copy
each into the game folder first, so what lands in the archive is the game *and*
them, as if they had always been there. That is the same staging the source's
`install_extra_files` and `stage_release_bits` do, and the copies are left in
the folder afterwards rather than removed: a second run is then a no-op, and the
folder is left holding the same thing the archive does.

`crack` on a folder with nothing patched refuses, and so does this: an archive
of an unpatched game is a copy of the game, tens of gigabytes of somebody
else's content, and saying so is more useful than packing it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import log

# The tag on the output name. See the module docstring for why it is capitalised
# this way. It is the *default*: `build(..., tag=...)` overrides it, and the CLI
# exposes that as `--tag`. Empty or blank falls back here rather than producing
# a name with a hole in it.
TAG = "[ZAKURO]"

# How many extras one pack may carry. Five is the source's limit and a real one
# rather than arbitrary: the copies land loose in the game folder, so a folder
# that could take an unlimited number of them is a folder somebody can turn into
# an unbounded copy target. Five is enough for a readme, a patch, a mod and a
# save, which is the whole use.
MAX_EXTRAS = 5

# 7-Zip's default is 5. WinRAR's is -m3. Both are named rather than inlined so
# the level is one thing to change and one thing to read.
SEVEN_LEVEL = 5
RAR_LEVEL = "-m3"

# Where each is looked for, in the order they are preferred. 7-Zip first: it is
# free, and its output is readable by WinRAR, so an archive made here opens
# everywhere one made with RAR does.
CANDIDATES: dict[str, tuple[str, ...]] = {
    "7z": (r"C:\Program Files\7-Zip\7z.exe",
           r"C:\Program Files (x86)\7-Zip\7z.exe"),
    "rar": (r"C:\Program Files\WinRAR\Rar.exe",
            r"C:\Program Files (x86)\WinRAR\Rar.exe"),
}

# Written by a download run and meaningless in an archive of a patched game --
# it is a working directory for a run that is over. Excluded because shipping
# it tells whoever unpacks the archive where the downloader was pointed.
EXCLUDE_DIRS = ("DepotDownloader",)

# Kept deliberately. `.zaku/` is the journal and the fix records: they say what
# was done to this folder and whether it is still there, which is the first
# thing anybody wants to know about a shared copy. A crack without its journal
# is a crack nobody can undo.
KEEP_DIRS = (".zaku",)


class ArchiverMissing(RuntimeError):
    """No archiver is installed, or the one named is not where it was said."""


class ExtrasError(RuntimeError):
    """An extra could not be staged: too many, or one is not there."""


@dataclass
class Archive:
    """What was packed, and by what."""

    archive: str = ""
    tool: str = ""
    files: int = 0
    bytes_in: int = 0
    # What the folder already contained that changed the answer -- a patched
    # marker, or nothing at all. Carried so the caller reports it rather than
    # deciding separately from the packer that already looked.
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"archive": self.archive, "tool": self.tool,
                "files": self.files, "bytes_in": self.bytes_in,
                "notes": list(self.notes)}


def available() -> list[dict[str, Any]]:
    """Every archiver, and whether it is installed. Never raises."""
    out: list[dict[str, Any]] = []
    for name, paths in CANDIDATES.items():
        found = next((p for p in paths if Path(p).is_file()), "")
        out.append({"tool": name, "path": found,
                    "extension": f".{name}", "installed": bool(found)})
    return out


def find_tool(want: str = "") -> tuple[str, Path]:
    """The archiver to use, or a refusal naming both programs.

    **A named archiver is a filter, not a hint.** Asking for `7z` when only
    WinRAR is installed used to fall through and quietly produce a `.rar` --
    the source this takes its shape from records that as a bug, and it is one:
    `--format 7z` producing a rar is a wrong answer with nothing to show it.
    So an unknown or unavailable name is refused by name.
    """
    want = (want or "").strip().lower()
    if want:
        if want not in CANDIDATES:
            raise ArchiverMissing(
                f"unknown format {want!r}; this packs with "
                + " or ".join(sorted(CANDIDATES)))
        found = next((p for p in CANDIDATES[want] if Path(p).is_file()), "")
        if not found:
            raise ArchiverMissing(
                f"{want} is not installed. Looked in: "
                + ", ".join(CANDIDATES[want]))
        return want, Path(found)
    for name, paths in CANDIDATES.items():
        found = next((p for p in paths if Path(p).is_file()), "")
        if found:
            return name, Path(found)
    raise ArchiverMissing(
        "no archiver is installed, so nothing can be packed. Install 7-Zip "
        f"(looked in {', '.join(CANDIDATES['7z'])}) or WinRAR "
        f"(looked in {', '.join(CANDIDATES['rar'])}), or pass --format.")


def output_name(game_dir: Path, tool: str, tag: str = "") -> Path:
    """`<Game Name> [ZAKURO].<ext>`, beside the folder rather than inside it.

    Beside, because inside it the archive would be packed into itself on the
    next run -- and because a folder you cannot navigate into without scrolling
    past 70 GB of yourself is not navigable.

    `tag` overrides the default and is used exactly as given, so an operator who
    wants no tag at all passes a space rather than an empty string -- an empty
    one would silently become the default and produce `... [ZAKURO]` for
    somebody who asked for something else.
    """
    return game_dir.parent / f"{game_dir.name} {tag or TAG}.{tool}"


def stage_extras(game_dir: Path | str, items, *, dry_run: bool = False) -> list[str]:
    """Copy up to `MAX_EXTRAS` files or folders into the game folder.

    Each item is copied to the *top* of `game_dir` under its own name, so a file
    `notes.txt` on the desktop lands as `<game>/notes.txt` and a folder `Mod`
    lands as `<game>/Mod`. A directory is copied whole, contents and all, which
    is what makes "point it at the mod folder" work without a second flag.

    The copies are deliberately left behind: the archive is of the folder as it
    stands, so removing them after packing would make the folder and the archive
    disagree. A second run over the same items finds them already there and does
    nothing, which is what makes this safe to repeat.

    Returns the names placed. Raises `ExtrasError` for a missing item, a
    too-large list, or one that would land on top of the game folder itself.
    """
    game = Path(game_dir).expanduser().resolve()
    wanted = [Path(str(entry).strip().strip('"')) for entry in (items or [])
              if str(entry).strip()]
    if len(wanted) > MAX_EXTRAS:
        raise ExtrasError(
            f"{len(wanted)} extras given; a pack carries at most {MAX_EXTRAS}. "
            f"Put the rest in a folder and add that.")

    placed: list[str] = []
    for source in wanted:
        source = source.expanduser()
        if not source.exists():
            raise ExtrasError(f"extra not found: {source}")
        dest = game / source.name
        # A source inside the game folder is already where it would go, and one
        # that *is* the game folder would try to copy the folder into itself.
        try:
            same = source.resolve() == game or dest.resolve() == source.resolve()
        except OSError:
            same = False
        if same:
            log.note(f"already in the game folder: {source.name}")
            placed.append(source.name)
            continue

        if dry_run:
            log.say(f"would add {source.name} to {game.name}")
            placed.append(source.name)
            continue

        try:
            if source.is_dir():
                # A folder that is already there is merged rather than refused:
                # a mod folder updated between runs should update the copy.
                _merge_tree(source, dest)
            else:
                import shutil
                if dest.is_file() and dest.read_bytes() == source.read_bytes():
                    log.note(f"already in place: {source.name}")
                else:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(source, dest)
        except OSError as exc:
            raise ExtrasError(f"could not add {source.name}: {exc}") from exc
        log.say(f"added {source.name}")
        placed.append(source.name)
    return placed


def _merge_tree(source: Path, dest: Path) -> None:
    """Copy `source` over `dest`, writing every file and keeping the rest.

    `shutil.copytree(..., dirs_exist_ok=True)` is exactly that contract: the
    destination folder is allowed to already have things in it, and files from
    the source replace same-named ones rather than the whole copy being refused.
    A named helper so the intent reads at the call.
    """
    import shutil
    shutil.copytree(source, dest, dirs_exist_ok=True)


def _is_patched(game_dir: Path) -> bool:
    """Whether this folder has been patched by this tool.

    The journal is the answer, not a guess from the contents. A folder with a
    `steam_api64.dll` in it is not evidence -- plenty of unpatched games ship
    one -- and a folder with gbe_fork's `steam_settings` is evidence only of a
    copy, which a Steamless unpack also leaves behind.
    """
    return (game_dir / ".zaku-fix.json").is_file()


def _walk(game_dir: Path) -> tuple[int, int]:
    """Files and bytes that would go in, after the exclusions."""
    files = 0
    size = 0
    for root, dirs, names in _walk_dirs(game_dir):
        for name in names:
            path = root / name
            try:
                size += path.stat().st_size
            except OSError:
                continue
            files += 1
    return files, size


def _walk_dirs(game_dir: Path):
    """Yield (root, dirs, files), pruning the excluded directories in place.

    Pruned in the `dirs` list rather than skipped afterwards, because skipping
    afterwards still *walks* them: a 70 GB folder with a `.DepotDownloader`
    inside it costs the same traversal either way, and this way at least never
    counts what is inside.
    """
    import os
    for root, dirs, names in os.walk(game_dir):
        dirs[:] = [d for d in dirs if d not in EXCLUDE_DIRS]
        yield Path(root), dirs, names


def build(game_dir: Path | str, out_path: Path | str = "", *,
          tool: str = "", dry_run: bool = False, tag: str = "",
          extras=None) -> Archive:
    """Pack `game_dir` into an archive and describe what happened.

    `tag` overrides the `[ZAKURO]` on the default output name. `extras` is a
    list of files or folders copied into the game folder before the pack, so
    they travel inside the archive; they are staged *before* the file count is
    taken, so what the run reports is what actually lands in the archive.
    """
    import subprocess

    game = Path(game_dir).expanduser().resolve()
    if not game.is_dir():
        raise FileNotFoundError(f"{game} is not a folder")

    notes: list[str] = []
    if not _is_patched(game):
        raise SystemExit(
            f"{game} has no patch in it -- no .zaku-fix.json, so nothing was "
            f"changed here and an archive would be a copy of the game rather "
            f"than a crack. Run `zaku fix {game}` first, or point this at a "
            f"folder that has been patched.")

    # Staged before anything else so a missing extra refuses the run before it
    # has spent an hour compressing, and so `_walk` counts them.
    added = stage_extras(game, extras, dry_run=dry_run)
    if added:
        notes.append(f"{len(added)} extra(s) carried in: {', '.join(added)}")

    name, exe = find_tool(tool)
    dest = Path(out_path).expanduser() if out_path else output_name(game, name, tag)
    files, size = _walk(game)
    if not files:
        raise SystemExit(f"{game} has no files in it")

    if dest.exists() and not dry_run:
        # Overwritten without asking would be the one destructive thing this
        # command does, and it would do it to a file named after a game, which
        # is exactly the kind of file somebody has spent an evening making.
        raise SystemExit(
            f"{dest} already exists. Move it or point --out somewhere else; "
            f"this will not overwrite an archive.")

    if dry_run:
        # `log.say`, not zakuro_cli's `step`. That one is a phase announcement
        # *and* a stop check, and reaching for it from here would make this
        # module depend on the CLI that imports it. There is no cancel to
        # honour in a library call; the command layer has one and uses it there.
        log.say(f"would pack {files} files ({size / (1 << 20):,.0f} MiB) "
                f"with {name} into {dest}")
        for note in notes:
            log.note(f"  {note}")
        return Archive(archive=str(dest), tool=name, files=files,
                       bytes_in=size, notes=notes)

    # `-y` overwrites within the archive rather than prompting: a fresh file
    # cannot prompt, and a prompt nobody sees is a hang.
    if name == "rar":
        argv = [str(exe), "a", "-r", "-y", RAR_LEVEL, str(dest), "." + "\\"]
    else:
        argv = [str(exe), "a", f"-mx={SEVEN_LEVEL}", "-y", str(dest), "."]
    log.say(f"packing {files} files ({size / (1 << 20):,.0f} MiB) with {name}")
    finished = subprocess.run(argv, cwd=str(game), capture_output=True,
                              text=True, timeout=3600)
    if finished.returncode:
        tail = (finished.stderr or finished.stdout or "").strip().splitlines()
        raise SystemExit(f"{name} exited {finished.returncode}: "
                         + (tail[-1] if tail else "no message"))
    made = dest.stat().st_size
    ratio = (size / made) if made else 0.0
    log.note(f"{dest.name} - {made / (1 << 20):,.1f} MiB, "
             + (f"from {ratio:.2f}:1" if ratio else ""))
    return Archive(archive=str(dest), tool=name, files=files,
                   bytes_in=size, notes=notes)