"""What `zaku fix` changed in a game directory, so it can be undone exactly.

`zaku fix` does two independent things to a game -- unpack a SteamStub, answer the
Steamworks API -- and both mutate the directory. Undo has to know what was
touched, and it has to be right about one thing in particular: **a file the game
shipped is not a file the crack wrote.**

That is not hypothetical. Depot `1481081` ships its own `steam_appid.txt`, and
the original tool this was ported from deletes it during a restore on the
reasoning that "a crack writes `steam_appid.txt`". It does here -- but it also
*arrived* here, and undoing it would leave the game one file short of the state
the manifest describes. So nothing is inferred from the filesystem. Every entry
is either something we created (delete it) or something we replaced (put the
backup back), and a file we never mentioned cannot be touched by an undo.

**The journal lives at `<game>/.zaku-fix.json`.** It was previously inside
`steam_settings/`, which cannot work for the general case: unpacking a SteamStub
happens before any `steam_settings/` exists, and a title needing only an unpack
may never have one. A journal that cannot be written on the first of the two
operations is a journal for one of them.

Writes are merged rather than replaced, so `goldberg` and `steamless_unpack` can
each record their own work without reading, understanding and rewriting the
other's.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import unicodedata
from pathlib import Path

import safepath

JOURNAL_NAME = ".zaku-fix.json"

TOOL_NAME = "zaku"


def tool_version() -> str:
    """The CLI's version, imported late because the CLI imports everything here.

    `fetch` already reads it this way (`fetch.py:1101`), and for the same reason:
    `zakuro_cli` is the entry point and imports this module, so a top-level import
    would be a cycle. Callers that write the tool's name into a game folder need
    the version beside it, and this is the one place it is defined.
    """
    try:
        from zakuro_cli import VERSION
        return VERSION
    except Exception:                                  # noqa: BLE001
        return ""


# Bumped when the journal's *shape* changes, so a newer build reading an older
# journal says so rather than silently missing fields. 1 = created/replaced/
# backups. 2 = per-file sha256 (`hashes`), which makes a record verifiable.
JOURNAL_VERSION = 2

# The states a journal can be in, and the vocabulary for them.
#
# Taken from `zakuro-tool`'s `detect.py:127` because the alternative was to
# invent a second vocabulary for the same four facts, and a reader holding both
# tools would then have to learn two. `foreign` is the one that earned this: it is
# what their `_marker_state` calls a marker written by anybody else, which is
# exactly what a `zaku` journal is when their tool reads it.
STATE_ABSENT = "absent"
STATE_VERIFIED = "verified"
STATE_MODIFIED = "modified"
STATE_FOREIGN = "foreign"

# Where the journal used to live. Read as a fallback so a game directory fixed
# by an older build still restores rather than reporting nothing to undo and
# leaving the crack in place.
_LEGACY = Path("steam_settings") / ".zaku-journal.json"

# The suffixes the two operations use, longest-first so a name ending in one is
# not matched against a prefix of the other.
KNOWN_BACKUP_SUFFIXES = (".steamstub.bak", ".zaku.bak")


def hash_file(path: Path | str) -> str:
    """`sha256:<hex>` for a file, read in blocks so a 200 MB DLL is not a read.

    The prefix is not decoration: a bare hex string is indistinguishable from a
    future `sha512:` or a length, and a record that cannot say how it was computed
    is not verifiable by a later reader.
    """
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return f"sha256:{digest.hexdigest()}"


def _seal(game_dir: Path | str, data: dict) -> dict:
    """Fill in `hashes` for every file this journal describes, in place.

    Sealed from the journal rather than at each write site, because there are five
    places that write a file we own -- `_place`, `_seed_settings` for the config
    and each asset directory, the backup copies -- and a hash recorded at each of
    them is five chances to forget one. The journal already says what we did; the
    hash belongs beside it.

    **Three lists, not one.** A file we created, a file we *replaced*, and the
    backup we moved aside are all files we now own, and they are in three
    different lists. Hashing only `created` -- which is what the first version did,
    and it was wrong in the way that matters -- skipped the `steam_api.dll` we had
    just deployed, because a swap records the *original* under `created` as a
    backup and the new file under `replaced`. So the one file in a patched game
    most worth proving is the one file a tamper check would never look at.

    A path that is not there is left out rather than hashed as missing: its
    absence is the `modified` state's business, and recording a hash for a file
    that does not exist would make `verified` reachable on a gutted directory.
    """
    root = Path(game_dir)
    wanted: list[str] = list(data.get("created") or ())
    wanted += [name for name in (data.get("replaced") or ())
               if isinstance(name, str) and name not in wanted]
    wanted += [entry["backup"] for entry in (data.get("backups") or [])
               if isinstance(entry, dict) and isinstance(entry.get("backup"), str)
               and entry["backup"] not in wanted]

    hashes: dict[str, str] = dict(data.get("hashes") or {})
    for rel in wanted:
        if not isinstance(rel, str) or rel in hashes:
            continue
        try:
            target = safepath.require(root, rel.replace("/", os.sep),
                                      what=f"a journal hash for {rel}")
        except safepath.Outside:
            # A journal is a file on disk and a file on disk is data, not an
            # instruction. An entry pointing out of the game is not hashed, and
            # nothing is read.
            continue
        try:
            hashes[rel] = hash_file(target)
        except OSError:
            continue
    data["hashes"] = dict(sorted(hashes.items()))
    return data


def state(game_dir: Path | str) -> tuple[str, str]:
    """`(state, note)` for a game directory's journal.

    `verified` is the claim that every file we created is still byte-for-byte what
    we put there. That is a stronger and more useful statement than "a journal
    exists", and it is the one that catches the failure this journal was extended
    to catch: a deployed DLL swapped for a different build, or an emulator config
    edited by hand, either of which leaves a game that starts and is not the game
    the patch describes.

    An older journal with no `hashes` is `verified`, not `modified`. It says so in
    the note, because the honest answer to "can you prove this?" from a record that
    records only paths is *no*, and reporting that as a modification would send
    someone hunting for tampering that did not happen.
    """
    data = read(game_dir)
    if not data:
        return STATE_ABSENT, ""
    writer = data.get("tool")
    if writer not in (None, TOOL_NAME):
        return STATE_FOREIGN, f"journal written by {writer}"
    version = data.get("tool_version", 1)
    root = Path(game_dir)
    # Before anything else: does this record describe *this* directory? A
    # `created` entry pointing out of the game is either corrupt or hostile, and
    # either way it is not a record of this game -- so nothing here can be
    # verified and calling it `verified` would be a clean bill of health for a
    # journal about somewhere else. `_seal` already refused to hash it.
    for rel in data.get("created") or ():
        if not isinstance(rel, str):
            continue
        try:
            safepath.require(root, rel.replace("/", os.sep),
                             what=f"a journal entry {rel}")
        except safepath.Outside:
            return STATE_MODIFIED, (f"the journal names a path outside the game: "
                                    f"{rel}")
    recorded = data.get("hashes") or {}
    if not recorded:
        return (STATE_VERIFIED,
                f"written by this tool (v{version}, no hashes recorded)")
    for rel, expected in sorted(recorded.items()):
        try:
            target = safepath.require(root, rel.replace("/", os.sep),
                                      what=f"the journal hash for {rel}")
        except safepath.Outside:
            return STATE_MODIFIED, f"{rel} is recorded as pointing out of the game"
        if not target.exists():
            return STATE_MODIFIED, f"a file it patched is gone: {rel}"
        try:
            actual = hash_file(target)
        except OSError as exc:
            return STATE_MODIFIED, f"{rel} could not be read: {exc}"
        if actual != expected:
            return STATE_MODIFIED, f"{rel} changed since it was patched"
    return (STATE_VERIFIED,
            f"v{version}, all {len(recorded)} hashed file(s) match")


def path_for(game_dir: Path | str) -> Path:
    """The journal path for a game directory."""
    return Path(game_dir) / JOURNAL_NAME


def read(game_dir: Path | str) -> dict:
    """The journal for a game, or an empty one. Never raises.

    A corrupt journal is treated as no journal. That is the safe direction: the
    alternative is refusing to act because a file this tool wrote is malformed,
    which strands the game in a patched state with no documented way back.
    """
    for candidate in (path_for(game_dir), Path(game_dir) / _LEGACY):
        try:
            data = json.loads(candidate.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict):
            return data
    return {}


def write(game_dir: Path | str, data: dict) -> Path:
    """Write the journal, merged over whatever is already there.

    Checked against `game_dir` like every other write, which is cheap here and
    load-bearing in principle: the journal is the file that decides what an undo
    deletes, so a journal written outside the game directory would be a set of
    instructions about somewhere else.

    **Stamps who wrote it, here rather than at the call sites.** `goldberg` and
    `steamless_unpack` both journal through `record`, and either could be the
    first to run; a stamp that only one of them adds is a stamp missing from half
    the journals this tool has ever written. It is what lets another tool tell a
    `zaku` journal from its own -- `zakuro-tool` calls that case `foreign`
    (`detect.py:135`) and currently only sees our file as a filename it was
    never told to look for.
    """
    out = path_for(game_dir)
    payload = _seal(game_dir, dict(data))
    payload.setdefault("tool", TOOL_NAME)
    payload.setdefault("tool_version", JOURNAL_VERSION)
    safepath.write_text(game_dir, out,
                        json.dumps(payload, indent=2, sort_keys=True) + "\n")
    return out


def record(game_dir: Path | str, *, created: list[str] | None = None,
           replaced: list[str] | None = None, **extra) -> dict:
    """Merge this operation's changes into the journal and return the whole.

    `created` and `replaced` are unioned with what is there already, so calling
    this twice with the same arguments -- a second `zaku fix` run -- leaves the
    journal unchanged rather than appending duplicates.

    `replaced` takes bare names; pair each with `note_replacement` so the undo
    knows *which* backup to restore. The two operations use different suffixes
    (`goldberg` writes `.zaku.bak`, the SteamStub unpacker writes
    `.steamstub.bak`) and a single journal-wide suffix can only describe one of
    them.
    """
    data = read(game_dir)
    for field, values in (("created", created), ("replaced", replaced)):
        if values:
            existing = set(data.get(field) or ())
            data[field] = sorted(existing | set(values))
    for key, value in extra.items():
        if value is not None:
            data[key] = value
    write(game_dir, data)
    return data


def note_replacement(game_dir: Path | str, name: str, backup: str) -> dict:
    """Record that `name` was replaced, and that `backup` is its original.

    `backup` is the *name* of the backup file, not a suffix, because the suffix
    is per-operation. The entry is written alongside the plain name in
    `replaced` so a journal is still readable by something that only looks at
    that list.
    """
    data = read(game_dir)
    replaced = set(data.get("replaced") or ())
    replaced.add(name)
    data["replaced"] = sorted(replaced)
    pairs = {entry["name"]: entry["backup"]
             for entry in (data.get("backups") or [])
             if isinstance(entry, dict) and "name" in entry}
    pairs[name] = backup
    data["backups"] = [{"name": k, "backup": pairs[k]} for k in sorted(pairs)]
    write(game_dir, data)
    return data


def replacements(game_dir: Path | str) -> list[tuple[str, str | None]]:
    """`(name, backup_name)` for everything the journal says was replaced.

    A name with no recorded backup -- an older journal, written before backups
    were paired -- resolves to whichever known suffix is actually present on
    disk. Probing beats a default here: the two operations use different
    suffixes, so a default is a coin flip, and a coin flip on a restore means
    either "backup missing" or the wrong file restored.
    """
    data = read(game_dir)
    paired = {entry["name"]: entry["backup"]
              for entry in (data.get("backups") or [])
              if isinstance(entry, dict) and entry.get("name")}
    out: list[tuple[str, str | None]] = []
    for name in sorted(data.get("replaced") or ()):
        if name in paired:
            out.append((name, paired[name]))
            continue
        found = next((suffix for suffix in KNOWN_BACKUP_SUFFIXES
                      if (Path(game_dir) / (name + suffix)).is_file()), None)
        out.append((name, name + found if found else None))
    return out


def forget(game_dir: Path | str) -> bool:
    """Remove the journal. Returns whether there was one to remove."""
    removed = False
    for candidate in (path_for(game_dir), Path(game_dir) / _LEGACY):
        try:
            if safepath.remove(game_dir, candidate):
                removed = True
        except safepath.Outside:
            # The legacy path is built from `game_dir`, so this cannot fire. If it
            # ever does, the journal stays rather than being removed somewhere
            # unexpected -- and a stale journal is recoverable, a wrong deletion
            # is not.
            continue
    return removed


def join_and(items: list[str]) -> str:
    """`a`, `a and b`, `a, b and c` -- for a list of things that were found.

    Named for what it reads like rather than what it is, so the refusal reads as
    a sentence instead of a comma-separated dump.
    """
    unique = sorted(set(items))
    if len(unique) <= 1:
        return "".join(unique)
    return ", ".join(unique[:-1]) + " and " + unique[-1]


# ---------------------------------------------------------------------------
# Another patcher's work in this directory
# ---------------------------------------------------------------------------
#
# `zaku fix` and `zakuro-tool` both answer the Steamworks API by dropping DLLs
# beside an executable, and **two emulators in one process is the one outcome
# both tools' documentation forbids** -- whichever loaded second loses, silently,
# and the game is left half-cracked with a journal that describes half of it.
#
# Neither can see the other's work today, and not because either is careless:
#
#   - `zakuro-tool` looks for its own receipt in three known places
#     (`markers.find`) and calls anything else `foreign`. Ours is
#     `.zaku-fix.json`, a name it was never told about, so it is never found.
#   - We looked for no one.
#
# So the pair silently double-patches. These constants are `zakuro-tool`'s,
# replicated rather than imported, because importing them would be exactly the
# coupling this tool does not have -- and because a detection that fails to load
# is a detection that fails open.
#
# The one thing replication cannot buy is *location*: its default receipt lives
# in a `markers/` folder inside its own install tree, so finding it means
# knowing where it is installed. `ZAKURO_MARKER_DIR` (which it reads too) or an
# explicit `tool_dir` resolves that; without one, the in-tree fingerprints below
# are all we have, and `foreign_findings` says so rather than implying a clean
# tree.

_ZAKURO_UNSAFE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_ZAKURO_STORE_SEP = "-"
_ZAKURO_STORE_HASH_LEN = 8
_ZAKURO_STORE_DIRNAME = "markers"

# `markers.inside_path` / `markers.beside_path` / `const.MARKER_FILENAME`.
ZAKURO_INSIDE_MARKER = ".gse_autopatch.json"
ZAKURO_BESIDE_SUFFIX = ".autopatch-marker.json"

# Not a receipt -- fingerprints in the game tree itself. `steam_emu.ini` is
# gbe_fork/RUNE's per-app config name and this tool never writes it; `.rne` is
# `zakuro-tool`'s backup suffix, against our `.zaku.bak`. Either one present in
# a directory is another patcher's signature, whether or not its receipt is
# reachable.
ZAKURO_FINGERPRINT_NAME = "steam_emu.ini"
ZAKURO_BACKUP_SUFFIX = ".rne"


def _zakuro_slug(name: str) -> str:
    """`markers._slug`, verbatim: a folder name made safe to use as a file name."""
    cleaned = _ZAKURO_UNSAFE.sub("_", name).strip(". ")
    return unicodedata.normalize("NFC", cleaned) or "game"


def _zakuro_store_digest(root: Path) -> str:
    """`markers._path_digest`: 8 hex of sha256 over the resolved, folded path.

    Case-folded, so a path reached two ways on Windows is one receipt; and
    resolved, so `..` and a junction do not produce a second one. A game moved
    or renamed lands on a different name and its old receipt is left behind --
    their comment on this is that the game is still detected as patched, it just
    loses the tamper check until it is patched again.
    """
    key = str(root.resolve()).casefold().encode("utf-8", "surrogatepass")
    return hashlib.sha256(key).hexdigest()[:_ZAKURO_STORE_HASH_LEN]


def zakuro_store_path(game_dir: Path | str,
                     tool_dir: Path | str | None = None) -> Path | None:
    """Where `zakuro-tool` would keep *this* game's receipt, or None if unknowable.

    None is a real answer, not an error: its default store is a folder inside its
    own install tree, and "where is that" is not something that can be inferred
    from the game directory.
    """
    root = Path(game_dir)
    override = os.environ.get("ZAKURO_MARKER_DIR")
    if override:
        base = Path(override).expanduser()
    elif tool_dir:
        base = Path(tool_dir).expanduser() / _ZAKURO_STORE_DIRNAME
    else:
        return None
    return (base / f"{_zakuro_slug(root.name)}{_ZAKURO_STORE_SEP}"
                  f"{_zakuro_store_digest(root)}.json")


def foreign_findings(game_dir: Path | str,
                     tool_dir: Path | str | None = None) -> list[tuple[str, str]]:
    """`(kind, path)` for every sign another patcher has been here.

    Kinds, in the order a person would want to read them:

    - `receipt` -- a marker file. Unambiguous.
    - `config` -- `steam_emu.ini`, another patcher's emulator config.
    - `backup` -- a `.rne` file, another patcher's backup of something it replaced.

    Walks the tree once. Deliberately *not* inferred from the emulated DLLs: a
    `winmm.dll` beside an executable is exactly what this tool does too, so
    treating one as evidence of anybody would refuse to patch a clean game.
    """
    root = Path(game_dir)
    out: list[tuple[str, str]] = []

    inside = root / ZAKURO_INSIDE_MARKER
    if inside.is_file():
        out.append(("receipt", str(inside)))
    beside = root.parent / f"{root.name}{ZAKURO_BESIDE_SUFFIX}"
    if beside.is_file():
        out.append(("receipt", str(beside)))
    store = zakuro_store_path(root, tool_dir)
    if store is not None and store.is_file():
        out.append(("receipt", str(store)))

    try:
        for path in root.rglob("*"):
            if not path.is_file():
                continue
            name = path.name
            if name == ZAKURO_FINGERPRINT_NAME:
                out.append(("config", str(path)))
            elif name.endswith(ZAKURO_BACKUP_SUFFIX):
                out.append(("backup", str(path)))
    except OSError:
        # A tree we cannot walk is not a clean tree, but it is also not a reason
        # to crash a patch run. The caller decides on what was found.
        pass
    return out