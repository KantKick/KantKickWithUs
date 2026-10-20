"""The credit a patched folder carries, so a crack cannot be passed off as
somebody else's.

**Renaming a DLL is not an option, and that is structural rather than a matter
of taste.** `steam_api.dll`, `steamclient.dll`, `winmm.dll`, `version.dll` and
`coldloader.dll` are each named by a PE import table -- the game's, or our own
proxy's -- and `steam_settings/` is a literal inside the prebuilt
`steam_api.dll`. Renaming any of them means the loader never finds the file.
Embedding a marker in the binaries is out of reach too: `vendor/gbe_fork` is
prebuilt, with no source.

So the credit goes in a file beside the patch. `Zakuinfo.txt` is used rather than
a new name because `fetch` already established it at the game root as the file a
person opens (`buildinfo.INFO_NAME`), and a second plain-text name for the same
job would be a second convention.

**Only written when absent.** `fetch` writes a real build record under the same
name: depot and manifest ids, which are the identity of a downloaded folder.
Overwriting one to say "patched by zaku" would destroy that. And a credit file
that already exists -- written by an earlier patch -- is left alone so a second
run changes nothing on disk.

**Journalled, because it is ours.** `goldberg.restore` undoes exactly what the
journal mentions, so a credit file that is not in `created` would survive
`--restore` and become litter in a folder that is otherwise back to what the
depot shipped. It is recorded only when this module wrote it; a fetch-written
record is never journalled, or `--restore` would delete the build identity.

**The text avoids the build record's own grammar on purpose.** `buildinfo.read`
falls back to parsing `Zakuinfo.txt` when `.zaku/build.json` is missing, and its
depot-row matcher accepts any line with two bare integers. A credit line with a
version and a date is safe; a table would not be. `buildinfo._from_text` then
finds no app id and no depots, and returns `None` -- the honest answer for a
folder whose build is unknown, rather than a record claiming it has none.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import buildinfo
import fixjournal
import safepath


def credit_text(version: str = "") -> str:
    """The credit file's bytes, as prose rather than a record.

    No line here can be read as a depot row by `buildinfo._from_text`: none
    starts with an integer, and there is no `-- fetched by zakuro-cli` header.
    """
    stamp = f" {version}" if version else ""
    today = datetime.now(timezone.utc).date().isoformat()
    return (
        f"Patched by zaku{stamp} on {today}.\n"
        "\n"
        "zaku wrote the crack in this folder. Everything it added or replaced is\n"
        "listed in .zaku-fix.json beside this file, and this command removes it\n"
        "again:\n"
        "\n"
        '    zaku fix "<this folder>" --restore\n'
    )


def write(game_dir: Path | str) -> Path | None:
    """Write the credit if the folder has none, and journal it as ours.

    Returns the path written, or `None` when a `Zakuinfo.txt` was already there.
    `None` is the answer for a fetched folder as well as a folder patched twice,
    and both must be left alone -- the first because it is a build record, the
    second because a patch that writes nothing on its second run is what makes
    `fix` safe to run twice.

    Raises `OSError` / `safepath.Outside` like any other write; the caller
    reports it and keeps the patch, because a missing credit file is not a
    reason to call a working patch failed.
    """
    root = Path(game_dir)
    target = buildinfo.path_for(root)
    if target.exists():
        return None
    safepath.write_text(root, target, credit_text(fixjournal.tool_version()))
    fixjournal.record(root, created=[buildinfo.INFO_NAME])
    return target
