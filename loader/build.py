"""Build the coldloader for both architectures into `vendor/loader/`.

    python loader/build.py            # both arches
    python loader/build.py --arch x64 # one of them
    python loader/build.py --check    # build nothing; report what is vendored

MSVC only, and that is stated rather than worked around. The alternative -- a
mingw cross-compiler, or shipping a prebuilt binary nobody can rebuild -- would
mean the loader's source and the loader that runs are not the same artifact by
anybody's reckoning, which is the failure this repository cares about most.

Found through `vswhere` when it is on PATH, else the newest
`VC\\Auxiliary\\Build\\vcvarsall.bat` under `Program Files*`. Builds go through
`vcvarsall.bat` rather than by calling `cl.exe` directly, because the compiler is
useless without the include and library paths that script sets, and because
those paths differ per SDK version.

**`/MT`, statically linked CRT.** The DLL runs inside somebody's game, on
whatever machine that game is on, and a missing `vcruntime140.dll` is a game that
will not start for a reason that has nothing to do with the crack. `zaku_check`
reads the built DLL's import table and asserts it is kernel32 only, so this is
verified rather than intended.

Writes `vendor/loader/{x86,x64}/coldloader.dll` and nothing else. The name is
fixed by the vendored proxy, which hardcodes `coldloader.dll` and joins it
against its own directory; see the comment at the top of `coldloader.c`.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
VENDOR = REPO / "vendor" / "loader"
SOURCE = HERE / "coldloader.c"
TARGET_NAME = "coldloader.dll"

# `/GS-` is deliberately NOT used. Buffer security checks cost nothing here and
# the file is injected into a process we do not control the memory of.
FLAGS = [
    "/nologo",
    "/c",                     # compile only; linking is done per-arch below
    "/W4",                    # warnings are errors in practice, see /WX
    "/WX",
    "/O2",
    "/MT",                    # static CRT: nothing to be missing on the PC
    "/GS",                    # buffer security checks stay on
    "/DUNICODE",
    "/D_UNICODE",
    "/DWIN32_LEAN_AND_MEAN",
]

LINK_FLAGS = [
    "/nologo",
    "/DLL",
    # No /MT or /GS here: both are compiler flags, and passing either to
    # link.exe is a fatal error. `/MT` on cl.exe leaves a directive in the object
    # that pulls the static CRT in at link time, which is the whole of what "no
    # vcruntime on the game PC" means.
    "/INCREMENTAL:NO",
    # Deterministic output. Without it the PE header carries the link time, so two
    # builds of the same source differ byte-for-byte and "rebuild it and compare"
    # can only ever be a comparison of behaviour. With it, a rebuild that differs
    # from the vendored copy means the source or the toolchain changed -- which is
    # the only reason anybody would run this.
    "/Brepro",
]


def vcvarsall() -> Path:
    """The newest `vcvarsall.bat` on this machine, or exit saying why not."""
    found: list[Path] = []
    vswhere = shutil.which("vswhere")
    if vswhere:
        try:
            done = subprocess.run(
                [vswhere, "-latest", "-products", "*", "-requires",
                 "Microsoft.VisualStudio.Component.VC.Tools.x86.x64",
                 "-find", r"VC\Auxiliary\Build\vcvarsall.bat"],
                capture_output=True, text=True, timeout=60)
            for line in done.stdout.splitlines():
                candidate = Path(line.strip())
                if candidate.is_file():
                    found.append(candidate)
        except (OSError, subprocess.SubprocessError):
            pass
    if not found:
        for base in (r"C:\Program Files\Microsoft Visual Studio",
                     r"C:\Program Files (x86)\Microsoft Visual Studio"):
            root = Path(base)
            if root.is_dir():
                found.extend(root.glob("**/VC/Auxiliary/Build/vcvarsall.bat"))
    if not found:
        raise SystemExit(
            "no MSVC toolchain found: install the Visual Studio Build Tools "
            "with the C++ workload. The loader is built from source here on "
            "purpose -- a vendored binary nobody can rebuild is not the same "
            "artifact as the source beside it.")

    def version(path: Path) -> tuple[int, ...]:
        # .../18/BuildTools/VC/Auxiliary/Build/vcvarsall.bat -> prefer the
        # newest major, then the newest build number. Sorting by path text
        # would put 18 before 9.
        return tuple(int(n) for n in re.findall(r"\d+", str(path)))

    return max(found, key=version)


def build(arch: str) -> Path:
    """Compile and link one architecture; return the DLL that was produced."""
    if arch not in ("x86", "x64"):
        raise SystemExit(f"arch must be x86 or x64, not {arch!r}")
    target = VENDOR / arch
    target.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="zaku-loader-") as work:
        obj = Path(work) / "coldloader.obj"
        lib = Path(work) / "coldloader.lib"
        out = Path(work) / TARGET_NAME

        # The batch goes in a file rather than on a `cmd /c` command line.
        # Python's list-to-command-line quoting escapes the inner quotes as
        # `\"`, which cmd.exe does not unescape, so vcvarsall's path arrives with
        # literal backslashes and the whole toolchain step fails on a quoting bug
        # that has nothing to do with the compiler.
        script = (
            "@echo off\r\n"
            f'call "{vcvarsall()}" {arch} >nul\r\n'
            "if errorlevel 1 exit /b 1\r\n"
            f'cl.exe {" ".join(FLAGS)} /Fo"{obj}" "{SOURCE}"\r\n'
            "if errorlevel 1 exit /b 1\r\n"
            f'link.exe {" ".join(LINK_FLAGS)} "{obj}" /OUT:"{out}" '
            f'/IMPLIB:"{lib}"\r\n'
        )
        batch = Path(work) / f"build-{arch}.cmd"
        batch.write_text(script, encoding="utf-8")
        # cwd=work as well as /Fo: cl.exe without /Fo writes the object into the
        # *current* directory, which is the repository, and a stray coldloader.obj
        # beside zakuro_cli.py is not a build artefact anybody wants to find.
        done = subprocess.run(["cmd.exe", "/c", str(batch)], cwd=work,
                              capture_output=True, text=True, timeout=600)
        if done.returncode != 0 or not out.is_file():
            raise SystemExit(
                f"{arch} build failed (exit {done.returncode})\n"
                f"{done.stdout}\n{done.stderr}")

        shutil.copyfile(out, target / TARGET_NAME)
    return target / TARGET_NAME


def report() -> int:
    """What is vendored, and does it import anything it should not."""
    # `python loader/build.py` puts loader/ on sys.path, not the repository root,
    # and this file's own PE reader is one directory up. Add it rather than
    # parsing the output with a second implementation.
    if str(REPO) not in sys.path:
        sys.path.insert(0, str(REPO))
    import prep  # noqa: PLC0415 - deliberately after the sys.path fix above

    problems = []
    for arch, want_64 in (("x86", False), ("x64", True)):
        dll = VENDOR / arch / TARGET_NAME
        if not dll.is_file():
            problems.append(f"{arch}/{TARGET_NAME} is not vendored")
            continue
        try:
            pe = prep.PeFile.load(dll)
        except prep.PeError as exc:
            problems.append(f"{arch}/{TARGET_NAME} unreadable: {exc}")
            continue
        if pe.is_64 != want_64:
            problems.append(f"{arch}/{TARGET_NAME} is "
                            f"{'64' if pe.is_64 else '32'}-bit")
        # kernel32 only. The loader deliberately touches no other library, so a
        # DLL it pulls in that is not kernel32 is a dependency the file's own
        # header says it does not have -- and a statically linked CRT is what
        # keeps vcruntime140.dll out of that table in the first place.
        extra = [d for d in pe.imports() if d != "kernel32.dll"]
        if extra:
            problems.append(f"{arch}/{TARGET_NAME} imports {', '.join(extra)}")
        print(f"{arch}/{TARGET_NAME}: {dll.stat().st_size:,} bytes, "
              f"{'64' if pe.is_64 else '32'}-bit, imports "
              f"{', '.join(pe.imports())}")
    for problem in problems:
        print(f"!! {problem}")
    return 1 if problems else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--arch", choices=("x86", "x64"), default="",
                        help="build one architecture (default: both)")
    parser.add_argument("--check", action="store_true",
                        help="do not build; report what is vendored")
    args = parser.parse_args(argv)

    if args.check:
        return report()
    arches = [args.arch] if args.arch else ["x86", "x64"]
    for arch in arches:
        built = build(arch)
        print(f"built {arch}: {built} ({built.stat().st_size:,} bytes)")
    return report()


if __name__ == "__main__":
    raise SystemExit(main())
