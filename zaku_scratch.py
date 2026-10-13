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

__all__ = ["scratch"]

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
    try:
        yield root
    finally:
        tempfile.tempdir = saved_cache
        for name, value in saved_env.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        _unlock(root)
        shutil.rmtree(root, ignore_errors=True)