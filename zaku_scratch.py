"""One temporary directory per run, removed when the run ends.

Every `mkdtemp` in this repository wrote into the process temp dir and stayed
there. The check suites call one per fixture, so a single `python zaku_check.py`
left 587 directories holding 219 MB behind it -- measured on 2026-10-13, by
running it once. Across the suite's life that is 58,998 `zaku-fixture-*`
directories and about 8 GB, and it is why `%TEMP%` held 402,878 top-level
entries. The distinction was never hard to see and was still missed for weeks:
the sites that use `with tempfile.TemporaryDirectory(...)` cleaned up, and the
count of those directories never exceeded 42, while the `mkdtemp` sites ran to
six figures.

So the fix is deliberately not twenty edits. `scratch()` redirects the whole
process at one directory for the duration of a run, which covers every existing
`mkdtemp` and every one written later without anyone remembering to.

    with scratch():
        results = run()

**The environment variables are load-bearing, not belt and braces.**
`_redability.py` measures each mutation in a subprocess -- 125 of them -- and a
child process does not inherit `tempfile.tempdir`, which is a Python global. Set
only that and every child leaks exactly as before. `TMPDIR`, `TEMP` and `TMP` are
what `tempfile.gettempdir()` actually reads, on Windows as on Linux, so setting
all three is what makes one scratch directory cover the children too. They cost
nothing when wrong: the children are `subprocess.run`, which waits.

The cost is that an external binary launched during a wrapped run also inherits
the redirection. That is the direction you want -- `DepotDownloaderMod`, steamcmd
and 7z all write scratch of their own -- and a binary that still holds a handle
when the run ends cannot stop the cleanup, because `rmtree` is
`ignore_errors=True` and a leftover in `%TEMP%` is the failure this module
exists to remove.

Not for production paths. `zakuro_cli.py` and `provider.py` stage real work into
`mkdtemp`, and `Package.manifests` holds paths *into* that directory, so a
directory removed when the function returns is a directory the download has not
read yet. Only a runner whose whole lifetime is the run belongs inside this.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import tempfile
from pathlib import Path

__all__ = ["scratch", "leftovers", "RESIDUE_PREFIXES"]

# Everything a run can leave in a temp dir, as `grep -rn 'mkdtemp(prefix=' *.py`
# reports it, plus this module's own root.
#
# **`prep-check-` is the entry that matters, and it is here because of a miss.**
# The sweep that found the fixture leak listed `zaku*` and `zakuro*` and counted
# zero leftovers, while ten `prep-check-*` directories sat beside them holding
# 47 synthetic PEs each. Every prefix the suites use is in this tuple, and
# `zaku_check` fails if a new one is written without being added, so the next
# sweep is told what to look for rather than asked to guess a glob.
RESIDUE_PREFIXES: tuple[str, ...] = (
    "zaku-scratch-",
    # The sweep's own copies. Registered so that a sweep killed before its
    # `finally` -- the case the copies exist to make harmless -- is still
    # something the residue pass can name and delete.
    "zaku-sweep-",
    "zaku-fixture-",
    "zaku-fix-",
    "zaku-fixes-",
    "zaku-missing-",
    "zaku-lib-",
    "zaku-lib2-",
    "zaku-cfg-",
    "zaku-cwd-",
    "zaku-empty-",
    "zaku-init-",
    "zaku-steamcmd-check-",
    "zaku-sc-",
    "zaku-verify-",
    "zaku-guard-",
    "zaku-fixjobs-",
    "zaku-fixpanel-",
    "zaku-webauth-",
    "zaku-credit-",
    "zaku-credit-fetch-",
    "zaku-credit-excluded-",
    "zaku-watchdog-",
    "zaku-checkpoint-",
    "zaku-tui-queue-",
    "zaku-upload-",
    "zaku-tui-stream-",
    "zaku-tui-loop-",
    "zaku-tui-lib-",
    "zaku-textual-",
    "zaku-ryuu-",
    "zaku-hubcap-",
    "zaku-local-",
    "zakuro-selftest-",
    "zakuro-luatools-",
    "zakuro-keys-",
    "prep-check-",
)

# The temp dir this process started with. `scratch()` overwrites
# `tempfile.gettempdir()` for the duration of a run, and a residue sweep that
# asked for it mid-run would be searching the run's own shadow, where fixtures
# are supposed to be. Captured at import so a sweep means the real one.
_TEMP_AT_IMPORT = Path(tempfile.gettempdir())

# Scratch roots currently open, so a sweep does not report the run it is in.
_LIVE: list[Path] = []


def leftovers(where: Path | str | None = None) -> list[Path]:
    """Entries in a temp dir that match `RESIDUE_PREFIXES` and belong to no live run.

    A function rather than a shell glob because the glob was the leak: `zaku*`
    and `zakuro*` covered 24 of the 27 prefixes the suites create, and the three
    it missed were the three that had actually leaked. Nothing here is deleted --
    it reports, and `__main__` exits non-zero, so a sweep is a check that can
    fail rather than an `ls` whose output someone has to interpret.
    """
    base = Path(where) if where is not None else _TEMP_AT_IMPORT
    if not base.is_dir():
        return []
    live = {str(root) for root in _LIVE}
    found: list[Path] = []
    try:
        entries = list(base.iterdir())
    except OSError:
        # An unreadable temp dir is not evidence of a clean one, but there is
        # nothing to name either, and raising here would break the runners that
        # import this module rather than only the sweep.
        return []
    for entry in entries:
        if str(entry) in live:
            continue
        if entry.name.startswith(RESIDUE_PREFIXES):
            found.append(entry)
    return sorted(found)

# The names `tempfile.gettempdir()` consults, in the order it consults them.
_ENV = ("TMPDIR", "TEMP", "TMP")


def _unlock(root: Path) -> None:
    """Clear the read-only attribute, so Windows will let the tree be removed.

    `acf.write` leaves every `.acf` it writes at `0o444`, and Windows implements
    that as the read-only *attribute* rather than as permission bits. `rmtree`
    cannot unlink a read-only file -- it raises `PermissionError`, `ignore_errors`
    swallows the failure, and the directory outlives the run that was supposed to
    have deleted it. This was not theoretical: with the attribute left alone, one
    `python zaku_check.py` still leaked exactly one scratch directory, holding
    `appmanifest_658620.acf`, and it was the only one left.
    """
    import stat

    for path in root.rglob("*"):
        try:
            if path.is_file() and not path.stat().st_mode & stat.S_IWRITE:
                path.chmod(stat.S_IWRITE | stat.S_IREAD)
        except OSError:
            # Nothing useful to do about a path we cannot even stat, and the
            # point of this function is to get as far as possible, not to raise.
            pass


@contextlib.contextmanager
def scratch(prefix: str = "zaku-scratch-"):
    """Point `tempfile` at a fresh directory, and remove it on the way out.

    Restores `tempfile.tempdir` and the three environment variables whether the
    body succeeded, raised or exited, so a failed run leaves the process the way
    it found it rather than writing its wreckage somewhere else.
    """
    # `mkdtemp` before the redirection is installed, or the scratch directory
    # would be created inside itself.
    root = Path(tempfile.mkdtemp(prefix=prefix))

    saved_cache = tempfile.tempdir
    saved_env = {name: os.environ.get(name) for name in _ENV}
    tempfile.tempdir = str(root)
    for name in _ENV:
        os.environ[name] = str(root)
    _LIVE.append(root)
    try:
        yield root
    finally:
        if root in _LIVE:
            _LIVE.remove(root)
        tempfile.tempdir = saved_cache
        for name, value in saved_env.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        _unlock(root)
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    # The sweep, now that it has a list instead of a glob:
    #     python zaku_scratch.py
    stray = leftovers()
    for path in stray:
        print(path)
    print(f"{len(stray)} leftovers in {_TEMP_AT_IMPORT}")
    raise SystemExit(1 if stray else 0)