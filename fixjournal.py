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

import json
from pathlib import Path

import safepath

JOURNAL_NAME = ".zaku-fix.json"

# Where the journal used to live. Read as a fallback so a game directory fixed
# by an older build still restores rather than reporting nothing to undo and
# leaving the crack in place.
_LEGACY = Path("steam_settings") / ".zaku-journal.json"

# The suffixes the two operations use, longest-first so a name ending in one is
# not matched against a prefix of the other.
KNOWN_BACKUP_SUFFIXES = (".steamstub.bak", ".zaku.bak")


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
    """
    out = path_for(game_dir)
    safepath.write_text(game_dir, out,
                        json.dumps(data, indent=2, sort_keys=True) + "\n")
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