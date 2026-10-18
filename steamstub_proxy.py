"""Remove SteamStub by proxy instead of unpacking -- the second DRM method.

**The two methods are not two qualities of the same thing.** Steamless
rewrites the executable on disk: it reads the packed image, decrypts the real
one, and writes a different file in its place. That works, and this module is
not an argument against it -- but it means the game's binary is no longer the
file the depot shipped, and undoing it means restoring a backup.

The proxy leaves the executable **byte-identical**. RUNE ships a small DLL that
the SteamStub loader already imports for its own purposes; dropping the patcher
in under that name means the stub finds it at load, patches the entry point in
memory, and the file on disk is never opened for writing. Nothing to back up,
because nothing was replaced, and `--restore` is a delete.

**Why this is in this tool rather than delegated.** Two reasons, and the second
is the one that matters. The payload is the same vendored, hash-pinned RUNE
component the rest of the tool uses, so it is refused rather than repaired if it
has drifted -- the delegated path would have quietly re-downloaded the missing
bytes. And `winmm.dll` is a *well-known slot*: a game may already ship one, and
silently overwriting a file the game depends on is not a DRM choice, it is a
broken install. That check lives here, where it can be a refusal, rather than
three lines into a deploy nobody reads.

`winmm.dll` is chosen because it is what the SteamStub loader itself imports
and what RUNE deploys, not because it is private to this tool.
"""

from __future__ import annotations

import time
from pathlib import Path

import log
import safepath

HERE = Path(__file__).resolve().parent
# The folder name in the vendored payload, and in RUNE's own tree.
STUB_PROFILE = "Steam stub patcher"
# **The name the DLL is deployed under, which is not its own.** It is copied to
# `winmm.dll` because that is the import the stub already resolves; keeping the
# vendored filename would deploy a DLL nothing loads.
DEPLOY_NAME = "winmm.dll"
# Which vendored file serves which bitness. RUNE's own names.
STUB_FILES = {True: "steamstub_x64.dll", False: "steamstub_x32.dll"}


class Result:
    """The same shape `steamless_unpack.Result` has, so `fix` can hold either.

    `declined` keeps the same meaning: "`ok` is false and this is still not a
    failure". For this module a decline is "the proxy is already there", which
    is what re-running `fix` on an already-proxied game looks like.
    """

    def __init__(self, ok: bool, message: str, *, changed: list[str] | None = None,
                 declined: bool = False):
        self.ok = ok
        self.message = message
        self.changed = changed or []
        self.declined = declined

    def __bool__(self) -> bool:
        return bool(self.ok)


def bitness(exe: Path) -> bool | None:
    """Is this executable 64-bit? `None` when it cannot be read.

    Read here rather than taken from a detection report, because the choice is
    about *this* file and the report's answer may be about a different one.
    """
    try:
        with exe.open("rb") as handle:
            head = handle.read(0x40)
            if head[:2] != b"MZ":
                return None
            handle.seek(int.from_bytes(head[0x3C:0x40], "little"))
            head = handle.read(6)
    except (OSError, ValueError):
        return None
    if len(head) < 6 or head[:4] != b"PE\0\0":
        return None
    # **The machine field is two bytes at offset 4, not one.** Reading one byte
    # compares 0x64 against 0x8664 and every 64-bit executable comes out x86 --
    # which would deploy the 32-bit patcher beside a 64-bit game and report
    # success, because nothing about that combination fails loudly.
    machine = int.from_bytes(head[4:6], "little")
    return machine in (0x8664, 0xAA64)


def _refuse_existing(exe_dir: Path) -> str:
    """Why this deployment must not happen.

    Only reached once the caller has established the slot is taken by something
    that is not ours. **A `winmm.dll` that is not ours is a refusal, not a
    backup.** The game's own is usually a real part of the game -- an audio or
    input library -- and replacing it to remove a DRM would trade a working game
    for an unreadable one. Steamless is the method to reach for when the slot is
    taken, and the message says so rather than making the operator work out why.
    """
    return (f"a {DEPLOY_NAME} is already in {exe_dir} and this tool did not put "
            f"it there, so it was not replaced. SteamStub removal by proxy needs "
            f"that slot; use the steamless method for this game, which does not")


def _source(exe_dir: Path, is64: bool | None) -> Path:
    """Where the vendored patcher is, or a path that is not there."""
    import rune as rune_mod                      # noqa: PLC0415 - local import

    return rune_mod.payload(STUB_PROFILE,
                            STUB_FILES[bool(is64)] if is64 is not None
                            else STUB_FILES[True])


def _is_ours(dest: Path) -> bool:
    """Is this `winmm.dll` one of ours?

    Compared by content against the vendored bytes rather than by a marker
    file, so an unmarked deployment is still recognised -- which matters because
    the journal is the other record and it can be absent.
    """
    import rune as rune_mod                      # noqa: PLC0415 - local import

    for name in STUB_FILES.values():
        pinned = rune_mod.payload(STUB_PROFILE, name)
        try:
            if pinned.is_file() and dest.read_bytes() == pinned.read_bytes():
                return True
        except OSError:
            continue
    return False


def deploy(exe: Path | str, *, game_dir: Path | str = "",
           emit=log.note) -> Result:
    """Put the proxy beside `exe`. Returns rather than raises.

    **The payload is verified before anything is written, and a refusal is the
    answer.** The delegated RUNE path would have repaired a missing payload
    folder from the network here; this one declines to deploy at all, because a
    DRM method that silently becomes a different binary is worse than no method.
    """
    import rune as rune_mod                      # noqa: PLC0415 - local import

    started = time.time()
    path = Path(exe)
    if not path.is_file():
        return Result(False, f"{path} is not a file")

    ok, why = rune_mod.complete(STUB_PROFILE)
    if not ok:
        return Result(False, "the vendored SteamStub patcher is not usable and "
                             f"nothing was fetched: {why}")

    is64 = bitness(path)
    if is64 is None:
        return Result(False, f"{path.name} could not be read as a PE, so its "
                             f"bitness is unknown and the wrong patcher would be "
                             f"deployed")

    source = _source(path.parent, is64)
    if not source.is_file():
        return Result(False, f"the vendored patcher {source.name} is not on disk")

    dest = path.parent / DEPLOY_NAME
    if dest.is_file():
        if _is_ours(dest):
            return Result(False, f"{path.name}: {DEPLOY_NAME} is already the "
                                 f"SteamStub proxy", declined=True)
        return Result(False, _refuse_existing(path.parent), declined=True)

    try:
        safepath.copy(source, path.parent, dest)
    except safepath.Outside as exc:
        return Result(False, f"the {DEPLOY_NAME} would land outside the game: {exc}")
    except OSError as exc:
        return Result(False, f"could not write {dest}: {exc}")

    # Journalled as *created*, not as a replacement: there was no file here, so
    # `--restore` is a delete and there is nothing to put back.
    try:
        import fixjournal                      # noqa: PLC0415 - local import
        fixjournal.record(path.parent, created=[DEPLOY_NAME])
    except Exception as exc:                    # noqa: BLE001
        emit(f"  ! deployed, but could not journal it: {exc}")

    emit(f"{path.name}: {source.name} -> {DEPLOY_NAME} "
         f"({'64' if is64 else '32'}-bit executable), {time.time() - started:.1f}s")
    return Result(True, f"patched SteamStub by proxy ({DEPLOY_NAME}), executable "
                        f"left byte-identical", changed=[DEPLOY_NAME])