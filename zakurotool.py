"""Run `zakuro-tool` as the thing that puts the emulator in the folder.

**A deployment backend, not a replacement for this module's judgement.** The
shape of the thing is:

    zakuro-tool patch        -- it swaps the DLLs and writes steam_settings/
    adopt_originals          -- its backups become ours, so --restore still works
    scrub_foreign_settings   -- it copies the template wholesale; we take it back
    goldberg.apply           -- our settings, per directory, and the interface list
    goldberg.verify          -- and then we ask whether any of it worked

Every one of those five lines is here because the alternative is a patch that
reports success and does not work. Measured on app 410890, on a tree downloaded
by this tool and patched by `zakuro-tool` with our own vendored gbe_fork:

| | `zakuro-tool` alone | after the repair pass |
|---|---|---|
| game after launch | **exits after ~5 s, `0xC0000005`** | alive 60 s |
| `Steamworks initialized. AppId: 410890` | never appears | yes |
| `achievements.json` | 69,372 bytes of The Dishwasher's | not written |
| interface list in use | the template's 20 | the game's own 23 |
| `steam_settings/` beside `Plugins/steam_api.dll` | absent | present |

**The three faults, in its own words rather than ours.** It reported
`copied 66 emulator template file(s) into steam_settings/`, which is correct and
is the problem: the template is not a neutral starting point. It ships
`achievements.json` holding 69 KB of another game's achievements in a shape
gbe_fork cannot read, `steam_appid.txt` = `1337`, and a `depots.txt` listing
Steam's own shared depots. `_copy_settings_template` is on every non-generator
path in its `patch.py` (`:533` for `copy`, `:544` for everything else), so
`--settings-mode minimal` does not avoid it and `--settings-mode generator`
needs a `generate_emu_config` that is not on this machine.

It also reported `skipped: interfaces: steam_interfaces.txt already present` --
having just copied that same file in from the template, so the step that should
have read the game's own 23 entries never ran and the template's 20 stood in.
That is why `--interfaces-from` is passed here anyway: it is right, it costs
nothing, and a version that honours it should not need the repair pass.

**And it puts `steam_settings/` at the game root only.** `CSteamworks.dll` in
`HigurashiEp02_Data/Plugins/` imports `steam_api.dll` from its *own* directory
first, so that copy is the one the game loads -- and it had no app id and no
interface list. That is this repository's `3645d9c`, and it is why the repair
pass runs `goldberg.apply` rather than trusting the delegation.

**What it is used for, then: the swap.** The copying of DLLs, the backups, the
marker and the exit code. Everything about what goes *beside* those DLLs is
ours, because that is the part with a judgement in it.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import goldberg
import log
import safepath

# **Not `.zaku.bak`.** That is `goldberg.BACKUP_SUFFIX`, and a file by that name
# is how `goldberg`, `fixjournal` and `verify` decide a backup is *ours*. If the
# delegation used it, the repair pass would adopt gbe_fork as the game's
# original and then scan the emulator instead of Valve's DLL -- which is the
# 212-entries bug `d4e77d2` fixed. Distinct, so adoption is unambiguous.
ORIGINAL_SUFFIX = ".zakuro.orig"
# RUNE's own backup suffix, from its `const.GameEXE` setting. It writes this
# whatever `--original-suffix` says -- the flag is honoured by the native
# backend's `patch.py` and ignored by RUNE's own profile path -- so adoption
# has to recognise it or the game's original is left unjournalled and
# `--restore` has nothing to put back.
RUNE_SUFFIX = ".rne"
ORIGINAL_SUFFIXES = (ORIGINAL_SUFFIX, RUNE_SUFFIX)
BACKEND_NATIVE = "native"
BACKEND_RUNE = "rune"

# `[Settings]\nAppId=SteamID\nUserName=RUNE\nLanguage=english` is what the RUNE
# path writes into `steam_emu.ini`; a `native` patch must not leave one behind,
# or gbe_fork and RUNE both configure the same process.
FOREIGN_FILES = ("steam_emu.ini",)

# Copied by `zaku`'s own `_seed_settings` allowlist, or written from the app id.
# Everything else that came from the template is another game's content.
OURS = set(goldberg.GENERIC_CONFIG_FILES) | {
    "configs.app.ini",          # written by us, from the app id
    "steam_appid.txt",          # written by us, from the app id
    "steam_interfaces.txt",     # written by us, from the game's own DLL
}


class Missing(Exception):
    """`zakuro-tool` is not installed, or not where the caller said."""

    def __init__(self, message: str, searched: list[str]):
        super().__init__(message)
        self.searched = searched

    def explain(self) -> str:
        lines = [str(self), "looked in:"]
        lines += [f"  {where}" for where in self.searched]
        return "\n".join(lines)


def find(explicit: str = "") -> Path:
    """The tool's folder or its launcher, or `Missing` naming every place tried.

    **A list, not one path, and the list is ordered by how the caller controls
    it.** This repository has a standing entry about hardcoded search lists: the
    `depotkeys` and `entitlement` lists named two `Program Files` paths, so
    "we look in the usual places" had never once found the install that was
    right there at `C:\\Steam`, and two files said Steam was not installed for a
    week. So: an explicit argument, then `ZAKURO_TOOL`, then the config, then a
    short list of *real* locations, then `PATH`.
    """
    searched: list[str] = []

    def usable(candidate: Path | None) -> Path | None:
        if candidate is None:
            return None
        if candidate.is_file() and candidate.suffix.lower() in (".cmd", ".bat", ".exe"):
            return candidate
        if candidate.is_dir() and launcher_in(candidate):
            return candidate
        return None

    for source in (explicit, os.environ.get("ZAKURO_TOOL", "")):
        if not source:
            continue
        searched.append(f"--zakuro-dir / ZAKURO_TOOL = {source}")
        found = usable(Path(source).expanduser())
        if found:
            return found

    for candidate in _candidates():
        searched.append(str(candidate))
        found = usable(candidate)
        if found:
            return found

    on_path = shutil.which("zakuro-tool") or shutil.which("zakuro-tool.cmd")
    searched.append(f"PATH: zakuro-tool -> {on_path or 'nothing'}")
    if on_path:
        return Path(on_path)

    raise Missing("zakuro-tool was not found, so it cannot be asked to patch "
                  "anything", searched)


def launcher_in(folder: Path) -> Path | None:
    """The `.cmd` or `.exe` inside `folder`, or `None`."""
    for name in ("zakuro-tool.cmd", "zakuro-tool.exe", "run.cmd",
                 "python -m autopatcher"):
        item = folder / name
        if item.is_file():
            return item
    return None


def _candidates() -> list[Path]:
    """Real places, derived rather than remembered.

    **No config read here on purpose.** `config.json` is turned into argparse
    defaults by `zakuro_cli.load_config`, so `--zakuro-dir` arrives already
    populated from it; a second reader would be a second answer to the same
    question, and the two would disagree the day the precedence changed.
    """
    out: list[Path] = []
    home = Path.home()
    for base in (home / "Documents", home / "OneDrive" / "Documents",
                 home / "OneDrive" / "Bureau"):
        out.append(base / "zakuro-tool")
    # And beside this repository, because a checkout next to the thing that
    # drives it is the common arrangement and costs one `exists()` to check.
    out.append(Path(__file__).resolve().parent / "zakuro-tool")
    return out


class Result:
    """What the delegation reported, and what it left behind."""

    def __init__(self, *, ok: bool = False, code: int = 0, message: str = "",
                 report: dict | None = None, adopted: list[str] | None = None,
                 scrubbed: list[str] | None = None, output: str = ""):
        self.ok = ok
        self.code = code
        self.message = message
        self.report = report or {}
        self.adopted = list(adopted or [])
        self.scrubbed = list(scrubbed or [])
        self.output = output

    def to_dict(self) -> dict:
        return {"ok": self.ok, "code": self.code, "message": self.message,
                "adopted": list(self.adopted), "scrubbed": list(self.scrubbed)}


def interpreter(folder: Path) -> list[str] | None:
    """How to run `-m autopatcher`, or `None` if nothing suitable is here.

    **Run the module directly rather than the `.cmd`.** Windows cannot
    `CreateProcess` a batch file -- `subprocess.run([... "zakuro-tool.cmd"])` is
    `PermissionError: [WinError 5] Access is denied` -- and the ways around it
    (`shell=True`, `cmd /c`) all hand a quoted command line to a shell that will
    re-split it, on a path built from a folder name that may contain spaces and
    `&`. `zakuro-tool` is standard-library only, so the launcher's own fallback
    chain works verbatim: its venv if there is one, then `py -3`, then
    `python`. **Not that repository's `.venv-uc`** -- that one belongs to the
    *other* tool in the same checkout (`uc-archiver`), and running one tool
    under another tool's virtual environment is a dependency nobody wrote down.
    It happens to work, because the module is standard-library only, which is
    exactly why it should not be reached for first.
    """
    for candidate in (folder / ".venv" / "Scripts" / "python.exe",):
        if candidate.is_file():
            return [str(candidate)]
    launcher = shutil.which("py")
    if launcher:
        return [launcher, "-3"]
    launcher = shutil.which("python") or shutil.which("python3")
    return [launcher] if launcher else None


def argv_for(folder: Path, root: Path) -> list[str]:
    """The exact command line, so a caller can log it and a check can compare it."""
    run = interpreter(folder)
    if run:
        return run + ["-m", "autopatcher", "patch", str(root)]
    launcher = launcher_in(folder)
    if launcher is not None:
        # Last resort, and it needs the shell because Windows cannot exec a `.cmd`
        # directly. `subprocess` quotes the arguments for us on this list form.
        return [os.environ.get("COMSPEC", "cmd.exe"), "/c", str(launcher),
                "patch", str(root)]
    raise Missing("there is no way to run autopatcher from this folder", [str(folder)])


def patch(game_dir: Path | str, *, tool: str = "", gbe: str = "", appid: int = 0,
          backend: str = BACKEND_NATIVE, rune_profile: str = "",
          rune_drm: str = "", rune_mode: str = "", emit=log.note) -> Result:
    """Ask `zakuro-tool` to patch `game_dir`. Returns rather than raises.

    **`--original-suffix` and `--interfaces-from` are both passed deliberately**,
    and neither is trusted. The first cannot collide with our own backup suffix;
    the second is right and currently ignored, because the template supplies a
    `steam_interfaces.txt` first and the interfaces step then skips itself.

    **The RUNE backend is refused before anything is run, not repaired after.**
    `zakuro-tool`'s RUNE code re-downloads any payload folder it finds missing or
    empty, so handing it a truncated payload would quietly fetch the missing
    bytes from upstream -- which is the whole thing this module's payload exists
    to prevent. `rune.ready()` runs first and a drifted payload is a refusal,
    never a download.
    """
    root = Path(game_dir)
    launcher = find(tool)
    folder = launcher if launcher.is_dir() else launcher.parent

    argv = argv_for(folder, root)
    if backend == BACKEND_RUNE:
        argv += rune_backend_args(rune_profile, rune_drm, rune_mode,
                                  emit=emit)
    else:
        argv += ["--backend", BACKEND_NATIVE, "--original-suffix",
                 ORIGINAL_SUFFIX, "--json"]
    if gbe and backend != BACKEND_RUNE:
        argv += ["--emu-dir", str(gbe)]
    if appid:
        argv += ["--appid", str(appid)]
    # Pointed at the game's own DLL, read before anything is replaced. Stage it
    # outside the tree so the delegation cannot overwrite its own source.
    source = None
    for candidate in goldberg.api_dlls(root):
        source = candidate
        break
    if source is not None:
        staged = _stage_original(root, source)
        if staged:
            argv += ["--interfaces-from", str(staged)]

    emit(f"delegating the deploy to zakuro-tool: {folder}")
    emit("  " + " ".join(argv))
    try:
        done = subprocess.run(argv, cwd=str(folder), capture_output=True,
                              text=True, timeout=1800, check=False)
    except FileNotFoundError as exc:
        return Result(ok=False, code=127, message=f"could not run it: {exc}")
    except subprocess.TimeoutExpired:
        return Result(ok=False, code=124,
                      message="zakuro-tool did not finish within 1800 s")

    report = _json_from(done.stdout)
    said = (done.stdout or "").strip().splitlines()
    if not done.returncode:
        emit(f"  zakuro-tool: {(said[-1] if said else 'ok').strip()}")
    else:
        tail = " / ".join(line.strip() for line in said[-3:]) or (done.stderr or "").strip()[-300:]
        emit(f"  zakuro-tool exited {done.returncode}: {tail}")
    return Result(ok=not done.returncode, code=done.returncode,
                  message=(said[-1].strip() if said else ""), report=report,
                  output=(done.stdout or "") + (done.stderr or ""))


def rune_backend_args(profile: str = "", drm: str = "", mode: str = "",
                      *, emit=log.note) -> list[str]:
    """The `--backend rune` argument list, or raise `Missing` if it must not run.

    Split out of `patch()` so a check can compare the exact arguments without a
    subprocess, and so the refusal happens in one place that `patch()` cannot
    forget to call -- the failure mode being a payload that has drifted and a
    delegation that quietly repairs it from the network.
    """
    import rune as rune_mod                  # noqa: PLC0415 - only for this path

    chosen_profile = profile or rune_mod.PROFILE_DEFAULT
    chosen_drm = drm or "steamless"
    ok, why = rune_mod.ready(chosen_profile, chosen_drm)
    if not ok:
        # `Missing` carries the list of places it looked, because every other
        # raise of it is "zakuro-tool is not installed" and that sentence is the
        # whole message. Here the search is over profiles and payload folders
        # rather than over directories, so it names those -- and constructing it
        # with one argument would raise `TypeError` from inside the refusal and
        # turn a readable message into a traceback.
        raise Missing("the vendored RUNE payload is not ready to deploy, and "
                      "nothing will be fetched to make it so: " + why,
                      [str(rune_mod.vendor_root())])
    emit(f"RUNE payload: {why}")
    argv = ["--backend", BACKEND_RUNE,
            "--rune-dir", str(rune_mod.vendor_root()),
            "--rune-profile", chosen_profile,
            "--rune-drm", chosen_drm,
            "--original-suffix", ORIGINAL_SUFFIX, "--json"]
    if mode:
        argv += ["--rune-mode", mode]
    return argv


def _stage_original(root: Path, source: Path) -> Path | None:
    """Valve's DLL, copied somewhere outside the tree being patched."""
    try:
        target = root.parent / (root.name + ".zakuro-interface-source.dll")
        safepath.copy(source, root.parent, target)
        return target
    except Exception:                        # noqa: BLE001
        return None


def _json_from(text: str) -> dict:
    """The last JSON object on stdout, or `{}`.

    The banner and the progress lines mean it is not the whole output, so this
    finds the object rather than parsing the stream -- and a report that cannot
    be read is not a failure, because `verify` is what decides.
    """
    depth = 0
    start = -1
    for index, char in enumerate(text or ""):
        if char == "{":
            if depth == 0:
                start = index
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0 and start >= 0:
                try:
                    parsed = json.loads(text[start:index + 1])
                except ValueError:
                    start = -1
                    continue
                if isinstance(parsed, dict) and (
                        "state" in parsed or "performed" in parsed
                        or "errors" in parsed or "changed" in parsed):
                    return parsed
                start = -1
    return {}


def verify_rune(game_dir: Path | str, *, profile: str = "",
                emit=log.note) -> list[str]:
    """Is a RUNE patch whole? Problems, or `[]`.

    **A different question from `goldberg.verify`, because it is a different
    emulator.** That function asks whether gbe_fork's deployment landed: a
    `steam_settings/` beside each DLL, an interface list, a matching backup.
    None of those are RUNE's files -- RUNE configures with `steam_emu.ini` and
    the profile's own DLLs -- so asking it about a RUNE patch reports the patch
    as broken while the patch is the thing that is right.

    What is checked instead is the shape each profile is supposed to leave, so a
    profile that deployed nothing, or the wrong profile, or RUNE's settings
    deleted by something, is visible rather than discovered on launch:

    - **`steam_emu.ini` is present at the root.** It is RUNE's configuration and
      the file the scrub would otherwise have taken away.
    - **the profile's own marker file is deployed.** `winmm.dll` for
      Steakclient, `rune.dll`/`rune64.dll` for Steamclient, `steam_api*.dll`
      for the regular one. Same rule as `scrub_foreign_settings`: only look for
      what this profile actually installs.
    - **the game's own original survives**, under our adopted backup name, or
      `--restore` has nothing to restore.
    """
    import rune as rune_mod                  # noqa: PLC0415 - only for this path

    root = Path(game_dir)
    chosen = profile or rune_mod.PROFILE_DEFAULT
    problems: list[str] = []

    if not (root / "steam_emu.ini").is_file():
        problems.append("no steam_emu.ini at the game root: RUNE configures "
                        "itself with that file and the patch cannot run without it")

    markers = {
        "regular": ("steam_api.dll", "steam_api64.dll"),
        "steakclient": ("winmm.dll",),
        "steamclient": ("rune.dll", "rune64.dll"),
    }[chosen]
    if not any((root / name).is_file() for name in markers):
        # `steamclient` deploys per-bitness, so look at any depth before saying
        # no: RUNE puts them beside the executable, which is not always the root.
        found = any(p.is_file() for name in markers
                    for p in root.rglob(name))
        if not found:
            problems.append(
                f"the {chosen} profile deployed none of "
                + ", ".join(markers)
                + "; nothing of RUNE's is present at any depth")

    if not any(p.is_file() for p in root.rglob("*" + goldberg.BACKUP_SUFFIX)):
        problems.append(f"no {goldberg.BACKUP_SUFFIX} anywhere: the game's own "
                        f"DLL was not kept, so `zaku fix --restore` has nothing "
                        f"to put back")

    for trouble in problems:
        emit(f"  ! {trouble}")
    return problems


def note_rune_config_created(game_dir: Path | str, *,
                             emit=log.note) -> list[str]:
    """Journal each `steam_emu.ini` RUNE created, so `--restore` removes it.

    **Without this, restoring a RUNE patch leaves a folder that cannot be
    patched again.** `steam_emu.ini` is RUNE's configuration and it is not
    adopted -- there is no game original to adopt -- so nothing recorded that we
    had put it there. `zaku fix` then sees it on the next run, reports "another
    patcher has been here", and refuses without `--force`: the operator restores
    a game, patches it again, and is told to force a patch against a patch that
    is no longer there.

    The signal is a `steam_emu.ini` with no `steam_emu.ini.rne` beside it. RUNE
    backs its own config up on every pass after the first, so on a clean game --
    where it created the file -- there is nothing to have backed up, and that is
    the case this records. Where the `.rne` exists, the game may have shipped
    the file and it is left alone for the operator to restore themselves.

    Journalled as *created* rather than as a replacement: there was no file here,
    so undoing it is a delete and there is nothing to put back.
    """
    root = Path(game_dir)
    created: list[str] = []
    for item in sorted(root.rglob("steam_emu.ini")):
        if not item.is_file():
            continue
        if item.with_name("steam_emu.ini" + RUNE_SUFFIX).exists():
            continue
        # **The relative path, not the bare file name.** `fixjournal` keys on
        # paths relative to the game root, so recording "steam_emu.ini" twice
        # would restore the one at the root and leave the copy under
        # `HigurashiEp03_Data/Plugins/` behind -- which is the copy the game
        # actually loads.
        created.append(_relative(item, root))
    if created:
        fixjournal_note_created(root, created)
        emit(f"journalled {len(created)} RUNE config file(s) as created, so "
             f"--restore removes them: " + ", ".join(created))
    return created


def fixjournal_note_created(root: Path, names: list[str]) -> None:
    """`fixjournal.record(created=...)`, imported here to keep the import local."""
    import fixjournal                      # noqa: PLC0415

    fixjournal.record(root, created=names)


def adopt_originals(game_dir: Path | str, *,
                    suffixes: "tuple[str, ...]" = ORIGINAL_SUFFIXES,
                    emit=log.note) -> list[str]:
    """`steam_api.dll.zakuro.orig` -> `steam_api.dll.zaku.bak`, journalled.

    **The point is that `--restore` keeps working afterwards.** The delegation
    keeps the game's own DLL under a name of its choosing; ours recognises one
    name. Adopting renames rather than copies so there is exactly one original
    on disk, and records each in the journal so `zaku fix <dir> --restore` and
    `zaku fix <dir>` both see a patch this tool made.

    **Both suffixes, because RUNE does not use the one we ask for.** Passing
    `--original-suffix .zakuro.orig` is enough for the native backend, which
    honours it in `patch.py`. RUNE's profile path writes `steam_api.rne`
    regardless -- its own `GameEXE` setting -- so on the RUNE backend the
    original was arriving under a name this function did not look for, and the
    result was a patch with no backup: it ran, and `--restore` could not undo it.

    **But not `steam_emu.ini`, which RUNE created.** RUNE keeps a `.rne` of its
    own configuration beside it on every pass, and that is RUNE remembering
    itself -- not the game's file and not something this tool replaced. Adopting
    it puts a config file in a journal whose entries mean "an emulator DLL was
    swapped here", and every reader of that journal then treats the patch as
    incomplete because a `steam_emu.ini` has no `steam_settings/` beside it.
    Only originals of files the game actually shipped are adopted.
    """
    root = Path(game_dir)
    adopted: list[str] = []
    skipped: list[str] = []
    for suffix in sorted(set(suffixes), key=len, reverse=True):
        for stray in sorted(root.rglob("*" + suffix)):
            if not stray.is_file():
                continue
            stem = stray.name[:-len(suffix)]
            if stem.lower() in _NOT_GAME_FILES:
                skipped.append(_relative(stray, root))
                continue
            # **RUNE replaces the extension, it does not append to the name.**
            # `steam_api.dll` is kept as `steam_api.rne`, so trimming the suffix
            # yields `steam_api` and the adopted backup came out named
            # `steam_api.zaku.bak` -- the right bytes under a name that is not
            # the game's. `zaku fix --restore` would then have put a file called
            # `steam_api` back and left the emulator's DLL in place.
            if suffix == RUNE_SUFFIX and not stem.lower().endswith(".dll"):
                stem += ".dll"
            target = stray.with_name(stem + goldberg.BACKUP_SUFFIX)
            try:
                safepath.move(stray, root, target)
            except Exception as exc:              # noqa: BLE001
                emit(f"  ! could not adopt {stray.name}: {exc}")
                continue
            rel = _relative(target, root)
            # **The journal's two arguments are different files, and passing the
            # backup as both is what stopped `--restore` from working.** `name`
            # is what the patch replaced and `backup` is where the original was
            # kept; this recorded `steam_api.dll.zaku.bak` as both, and appended
            # the suffix a second time to the backup, so the entry pointed at
            # `steam_api.dll.zaku.bak.zaku.bak` -- a file that does not exist.
            # Restore then reported "restored 0 path(s), 2 problem(s)" on every
            # delegated patch while the suite stayed green, because the checks
            # counted journal entries and never asked whether one could be used.
            replaced = rel[:-len(goldberg.BACKUP_SUFFIX)]
            fixjournal_note(root, replaced, rel)
            adopted.append(rel)
    if adopted:
        emit(f"adopted {len(adopted)} original(s) into this tool's journal: "
             + ", ".join(adopted))
    if skipped:
        emit(f"  left {len(skipped)} RUNE config backup(s) where RUNE put them: "
             + ", ".join(skipped) + " (its own settings, not the game's)")
    return adopted


# Files a delegated tool may leave a backup of that are **its own output**, not
# something the game shipped. Adoption is about the game's originals; a backup of
# the emulator's configuration is the emulator's business.
_NOT_GAME_FILES = frozenset(name.lower() for name in FOREIGN_FILES)


def fixjournal_note(root: Path, name: str, backup: str) -> None:
    """`fixjournal.note_replacement`, imported here to keep the import local."""
    import fixjournal                      # noqa: PLC0415
    fixjournal.note_replacement(root, name, backup)


def scrub_foreign_settings(game_dir: Path | str, *,
                           backend: str = BACKEND_NATIVE,
                           emit=log.note) -> list[str]:
    """Remove what the template brought and this tool would never have written.

    **Identified by provenance, not by a blocklist.** A file is template-sourced
    if a file of that name exists in the vendored `steam_settings/`, it is not on
    our allowlist, and we did not write it. That catches
    `achievements.json` -- 69 KB of The Dishwasher's, in a shape gbe_fork cannot
    read -- along with `items.json`, `branches.json`, `gc.json` and the rest,
    and it does not need this list to be updated when the template gains a file.

    Two guards make it safe to run on a folder that already has a patch in it:
    the game's own `steam_appid.txt` and `configs.app.ini` are in `OURS`, and
    anything not traceable to the template is left alone, because a person may
    have edited it.

    **Under the RUNE backend this is not run at all, and that is the point.**
    RUNE configures itself with `steam_emu.ini` beside the executable and never
    writes a `steam_settings/` folder; so the `FOREIGN_FILES` pass would delete
    the configuration the patch it just made depends on, and the provenance pass
    would have nothing legitimate to act on. Deleting RUNE's own settings is the
    one thing this function must never do to a RUNE patch, so it does nothing
    instead of trying to be clever about which files to spare.

    **An empty backend means the native one.** `Options.backend` is `""` until
    somebody passes `--backend rune`, and a test of the scrub found the
    difference the hard way: written as `backend != BACKEND_NATIVE`, the empty
    default took the RUNE branch and silently stopped scrubbing, so 69 KB of
    another game's `achievements.json` reached the disk in a green run. The
    check is "did anyone ask for RUNE", not "is this exactly `native`".
    """
    if backend and backend != BACKEND_NATIVE:
        emit("  RUNE backend: leaving steam_emu.ini and the game folder as the "
             "patch made them -- this scrub removes gbe_fork's template, which "
             "RUNE does not use")
        return []
    root = Path(game_dir)
    template = Path(__file__).resolve().parent / "vendor" / "gbe_fork" / "steam_settings"
    if not template.is_dir():
        return []
    template_names = {p.name for p in template.rglob("*") if p.is_file()}
    ours_dirs = set(goldberg.GENERIC_ASSET_DIRS)

    removed: list[str] = []
    created: list[str] = []

    # **The game root as well as `steam_settings/`.** A `steam_emu.ini` beside
    # the executable is RUNE configuring the process, and gbe_fork loading beside
    # it is the "two emulators in one process" outcome both tools forbid -- so
    # the one thing this function may do is remove it rather than leave the
    # folder in a state where whichever loaded second silently loses.
    for root_relative in FOREIGN_FILES:
        item = root / root_relative
        if not item.is_file():
            continue
        try:
            safepath.remove(root, item)
            created.append(_relative(item, root))
            removed.append(root_relative)
        except Exception as exc:              # noqa: BLE001
            emit(f"  ! could not remove {item}: {exc}")

    for settings in sorted(root.rglob("steam_settings")):
        if not settings.is_dir():
            continue
        for item in sorted(settings.rglob("*"), reverse=True):
            name = item.name
            if name in OURS or name in FOREIGN_FILES:
                continue
            rel_to_settings = item.relative_to(settings).as_posix()
            top = rel_to_settings.split("/", 1)[0]
            if top in ours_dirs:
                continue
            # Only what the template would have provided, and only a plain file
            # or a whole template-shaped directory.
            if not (name in template_names
                    or (rel_to_settings.count("/") == 0
                        and (settings / name).is_dir()
                        and (template / name).is_dir())):
                continue
            try:
                if item.is_dir():
                    shutil.rmtree(item)
                else:
                    safepath.remove(settings, item)
                created.append(_relative(item, root))
                removed.append(f"{settings.name}/{rel_to_settings}")
            except Exception as exc:          # noqa: BLE001
                emit(f"  ! could not remove {item}: {exc}")
    if removed:
        import fixjournal                  # noqa: PLC0415
        fixjournal.record(root, created=created)
        emit(f"removed {len(removed)} file(s) the emulator template brought and "
             f"this tool does not deploy: {', '.join(sorted(removed)[:6])}"
             + (f" and {len(removed) - 6} more" if len(removed) > 6 else ""))
    return sorted(removed)


def _relative(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return str(path)