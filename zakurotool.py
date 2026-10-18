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
          emit=log.note) -> Result:
    """Ask `zakuro-tool` to patch `game_dir`. Returns rather than raises.

    **`--original-suffix` and `--interfaces-from` are both passed deliberately**,
    and neither is trusted. The first cannot collide with our own backup suffix;
    the second is right and currently ignored, because the template supplies a
    `steam_interfaces.txt` first and the interfaces step then skips itself.
    """
    root = Path(game_dir)
    launcher = find(tool)
    folder = launcher if launcher.is_dir() else launcher.parent

    argv = argv_for(folder, root)
    argv += ["--backend", "native", "--original-suffix", ORIGINAL_SUFFIX,
             "--json"]
    if gbe:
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


def adopt_originals(game_dir: Path | str, *, emit=log.note) -> list[str]:
    """`steam_api.dll.zakuro.orig` -> `steam_api.dll.zaku.bak`, journalled.

    **The point is that `--restore` keeps working afterwards.** The delegation
    keeps the game's own DLL under a name of its choosing; ours recognises one
    name. Adopting renames rather than copies so there is exactly one original
    on disk, and records each in the journal so `zaku fix <dir> --restore` and
    `zaku fix <dir>` both see a patch this tool made.
    """
    root = Path(game_dir)
    adopted: list[str] = []
    for stray in sorted(root.rglob("*" + ORIGINAL_SUFFIX)):
        if not stray.is_file():
            continue
        target = stray.with_name(stray.name[:-len(ORIGINAL_SUFFIX)]
                                 + goldberg.BACKUP_SUFFIX)
        try:
            safepath.move(stray, root, target)
        except Exception as exc:              # noqa: BLE001
            emit(f"  ! could not adopt {stray.name}: {exc}")
            continue
        rel = _relative(target, root)
        fixjournal_note(root, rel, f"{rel}{goldberg.BACKUP_SUFFIX}")
        adopted.append(rel)
    if adopted:
        emit(f"adopted {len(adopted)} original(s) into this tool's journal: "
             + ", ".join(adopted))
    return adopted


def fixjournal_note(root: Path, name: str, backup: str) -> None:
    """`fixjournal.note_replacement`, imported here to keep the import local."""
    import fixjournal                      # noqa: PLC0415
    fixjournal.note_replacement(root, name, backup)


def scrub_foreign_settings(game_dir: Path | str, *, emit=log.note) -> list[str]:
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
    """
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