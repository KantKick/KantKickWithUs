"""Package a patch as a zip, so a crack can be shared without the game.

`zaku fix` patches a directory. That directory is usually 3.65 GB of depot
contents, and nobody wants to hand that to anyone. What is worth sharing is the
**patch**: the files this tool wrote, in their patched state, for one title and
one architecture.

So this is the inverse of `fixjournal`, and it is derived from the same record:

| journal says | zip contains |
|---|---|
| `created` | that file, as patched |
| `replaced` | that file, as patched -- and a manifest line naming the original it displaces |
| anything else | nothing |

**Nothing is inferred from the filesystem.** The same rule as the undo, for the
same reason: depot `1481081` ships its own `steam_appid.txt`, and a packager that
decided "a crack writes `steam_appid.txt`, so include it" would ship the game's
own file as part of the crack. The journal is the only statement about what is
ours, and a file it does not mention cannot get into the zip.

**The zip is not a patch you can apply blind, and says so.** It carries a
`zaku-crack.json` manifest: the app id, the architectures present, every path with
its SHA-256, and -- for each replaced file -- the SHA-256 of the original as it
was before we touched it. Unzipping over the wrong build produces a game that does
not start, and the manifest is what turns that from a mystery into a comparison.
Hashing rather than shipping the originals because the originals are the game.

**What this cannot do** is decide the architecture, or whether a title needs the
swap or the proxy: both are facts about an executable, so both come from
`zaku fix` having looked at a real install. `build` refuses a directory with no
journal rather than guessing a shape, which is the same refusal the undo makes.
"""

from __future__ import annotations

import hashlib
import json
import os
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import fixjournal
import goldberg
import log
import safepath

MANIFEST_NAME = "zaku-crack.json"
FORMAT = 1


@dataclass
class Entry:
    """One file in the zip, and where it came from."""

    arcname: str
    source: Path
    sha256: str
    size: int
    replaces: str = ""        # the journal path this one displaces, if any
    original_sha256: str = ""  # the displaced file, before we touched it


@dataclass
class Crack:
    """What a zip would contain. Cheap to build; nothing is read until asked."""

    appid: int = 0
    entries: list[Entry] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return bool(self.entries) and not self.problems

    def describe(self) -> str:
        if self.problems:
            return "; ".join(self.problems)
        total = sum(e.size for e in self.entries)
        replaced = [e for e in self.entries if e.replaces]
        return (f"{len(self.entries)} file(s), {total:,} bytes"
                + (f", replacing {len(replaced)} file(s) the game shipped"
                   if replaced else ""))


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _steam_settings_appid(root: Path) -> int:
    """The app id we wrote under `steam_settings/`, or 0.

    The same two-place rule the loader uses, for the same reason: the proxy path
    writes it there because the game ships none, and a reader that looks only at
    the game root reports appid 0 for exactly the titles that were given one.
    """
    try:
        raw = (root / "steam_settings" / "steam_appid.txt").read_text(
            encoding="utf-8", errors="replace").strip()
        return int(raw)
    except (OSError, ValueError):
        return 0


def collect(game_dir: Path | str) -> Crack:
    """What a zip for `game_dir` would hold, or why it could not be built.

    Reads every file, so it also *proves* the patch is applied: a journal entry
    with nothing behind it means the directory has been half-restored, and a zip
    built from it would unpack into a broken game with a manifest claiming it is
    fine. That is a refusal rather than a warning.
    """
    root = Path(game_dir)
    crack = Crack()

    if not root.is_dir():
        crack.problems.append(f"{root} is not a directory")
        return crack

    journal = fixjournal.read(root)
    if not journal:
        crack.problems.append(
            f"no journal in {root}, so this tool has written nothing here and "
            f"there is no patch of ours to package. Run `zaku fix` first.")
        return crack

    # The app id is not recorded in the journal -- it is a property of the
    # emulator's configuration and of the depot, and the journal only says what
    # was written. So it is read the way the loader reads it, in the same two
    # places: the game's own file first, then ours. The first version of this
    # read only the root and reported `appid: unknown` for every game patched by
    # the proxy path, which writes it under `steam_settings/`.
    crack.appid = goldberg.appid_of(root) or _steam_settings_appid(root)
    originals = {name: backup for name, backup in fixjournal.replacements(root)}

    # `created` is not the same list as "part of the patch". The SteamStub unpack
    # creates `<exe>.steamstub.bak` and records it, because it *is* a file this
    # tool wrote and the undo has to delete it -- but it is the game's own packed
    # executable, 1.3 MB for BGI, and shipping it inside a "crack-only" zip
    # defeats the entire point of the command. So backups are excluded by suffix,
    # from `fixjournal`'s own list, rather than by a name pattern guessed here.
    #
    # **A directory entry means the whole tree is ours, and it is walked here.**
    # The journal records what `safepath.tree` created as the directory, not as
    # every file in it: seeding gbe_fork's `controller/glyphs/`, `fonts/` and
    # `sounds/` is one journal entry covering 34 files. Treating it as an empty
    # directory produced a zip that was byte-perfect on every file it *had* and
    # silently missing the overlay sounds and the controller glyphs -- the worst
    # shape a packaging bug can take, because it looks complete.
    wanted: list[tuple[str, str]] = []
    for name in journal.get("created") or ():
        if any(name.endswith(suffix)
               for suffix in fixjournal.KNOWN_BACKUP_SUFFIXES):
            continue
        try:
            source = safepath.require(root, name.replace("/", os.sep),
                                      what=f"the packaged {name}")
        except safepath.Outside as exc:
            crack.problems.append(str(exc))
            continue
        if source.is_dir():
            for child in sorted(source.rglob("*")):
                if child.is_file():
                    wanted.append((child.relative_to(root).as_posix(), ""))
            continue
        wanted.append((name, ""))
    for name, backup in sorted(originals.items()):
        if backup:
            wanted.append((name, backup))

    seen: set[str] = set()
    for name, backup in wanted:
        arcname = name.replace("\\", "/")
        if arcname in seen:
            # A file can be reachable twice: `steam_settings/configs.app.ini` is
            # named in the journal *and* inside the `steam_settings` directory
            # entry that seeding created. Both are true statements about the same
            # file, and writing it twice makes a zip whose extraction order
            # decides the content -- plus a `UserWarning` from the writer that
            # nobody reading the output would notice.
            continue
        seen.add(arcname)
        try:
            source = safepath.require(root, name.replace("/", os.sep),
                                      what=f"the packaged {name}")
        except safepath.Outside as exc:
            crack.problems.append(str(exc))
            continue
        if not source.is_file():
            crack.problems.append(
                f"{name} is in the journal but not on disk, so the patch here is "
                f"incomplete and a zip built from it would unpack into a broken "
                f"game. Run `zaku fix --restore` and then patch again.")
            continue
        entry = Entry(arcname=arcname, source=source,
                      sha256="", size=source.stat().st_size,
                      replaces=name if backup else "")
        try:
            entry.sha256 = _sha256(source)
            if backup:
                original = safepath.require(root, backup.replace("/", os.sep),
                                            what=f"the backup of {name}")
                if original.is_file():
                    entry.original_sha256 = _sha256(original)
        except (safepath.Outside, OSError) as exc:
            crack.problems.append(f"{name}: {exc}")
            continue
        crack.entries.append(entry)

    if not crack.entries and not crack.problems:
        crack.problems.append(
            f"the journal in {root} lists no file this can package")
    return crack


def manifest(crack: Crack) -> dict:
    """The document that goes in the zip, and says what it is for."""
    return {
        "format": FORMAT,
        "tool": "zaku",
        "appid": crack.appid,
        "note": ("Unzip over the game directory. Every path is relative to it. "
                 "The sha256 of each file is the patched one; original_sha256, "
                 "where present, is what it displaced, so a mismatch means the "
                 "wrong build. Restore is `zaku fix --restore`, which needs the "
                 "journal this zip does not carry -- keep the game's own copy."),
        "files": [
            {
                "path": e.arcname,
                "sha256": e.sha256,
                "bytes": e.size,
                **({"replaces": e.replaces} if e.replaces else {}),
                **({"original_sha256": e.original_sha256}
                   if e.original_sha256 else {}),
            }
            for e in crack.entries
        ],
    }


def build(game_dir: Path | str, out_path: Path | str, *,
          emit=log.note) -> tuple[bool, str]:
    """Write the zip. Returns `(ok, message)`; writes nothing on a refusal.

    The zip is built to a temporary name beside the destination and moved into
    place, because a half-written `crack-658620-x86.zip` that looks finished is
    the failure mode this shape exists to avoid. `safepath` does not guard the
    destination -- it is not inside the game directory -- so the guard here is
    that the destination is not inside *it*, which would otherwise write the
    operator's own zip over a patched game.
    """
    root = Path(game_dir)
    crack = collect(root)
    if not crack.ok:
        return False, crack.describe()

    out = Path(out_path)
    try:
        if out.resolve().is_relative_to(root.resolve()):
            return False, (f"refusing to write {out} inside the game directory it "
                           f"packages: the zip would overwrite the game it "
                           f"describes. Name a path outside {root}.")
    except (OSError, ValueError):
        pass
    out.parent.mkdir(parents=True, exist_ok=True)
    scratch = out.with_name(out.name + ".part")

    try:
        with zipfile.ZipFile(scratch, "w", zipfile.ZIP_DEFLATED) as archive:
            for entry in crack.entries:
                archive.write(entry.source, entry.arcname)
            archive.writestr(MANIFEST_NAME,
                             json.dumps(manifest(crack), indent=2,
                                        sort_keys=True) + "\n")
        scratch.replace(out)
    except OSError as exc:
        scratch.unlink(missing_ok=True)
        return False, f"could not write {out}: {exc}"

    emit(f"packaged {crack.describe()} into {out} ({out.stat().st_size:,} bytes)")
    return True, (f"wrote {out} -- {crack.describe()}, plus {MANIFEST_NAME}")
