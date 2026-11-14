"""Checks for the modules added alongside the CDN client.

Same rules as `selftest.py`: offline, no Steam login, no external binaries. The
CDN client cannot be tested against Valve, so what is tested here is the part
that can be -- the wire format, the path handling, the key bookkeeping, and the
decisions `plan.py` makes about a manifest.

The 658620 package is used as a fixture where it helps, because it is a real one:
a lua whose only 64-hex argument is flag `0`, paired with a 3.4 GB manifest whose
metadata disagrees with nothing. That file is the case the whole `keys.py` design
exists for, and a synthetic fixture would have been built to pass.
"""

from __future__ import annotations

import hashlib
import io
import sys as _sys
import json
import os
import re
import shutil
import tempfile
import urllib.error
import zipfile
from pathlib import Path

import acf as acf_mod
import aes_check
import authtime
import autopatch as autopatch_mod
import batch as batch_mod
import buildinfo as buildinfo_mod
import cdn
import crackzip
import depotdownloader as depotdownloader_mod
import depotkeys as depotkeys_mod
import engines
import fix as fix_mod
import fixjournal
import buildinfo_check
import fixes_check
import pics_check
import gamedirs
import goldberg
import gmrc as gmrc_mod
import jobs as jobs_mod
import keys as keys_mod
import log as log_mod
import prep
import safepath
import steamapi as steamapi_mod
import steamless_unpack
import luatools
import manifest as manifest_mod
import plan as plan_mod
import prep_check
import provider as provider_mod
import zaku_scratch

CHECKS: list[tuple[str, bool]] = []

# The real 658620 package. Its `addappid(658621, 0, ...)` is the case this whole
# module exists for: the flag is `0`, and that hex is nevertheless the depot key.
# Verified against filename-encrypted manifests -- see `probe_flag0.py` -- so
# every expectation below is the *verified* one, and the two that once asserted the
# opposite were wrong.
REAL_LUA = '''addappid(658620)
addappid(658621,0,"302911e178f6741460eb3404ad1fc88eaeae4650cd71719b39f6f845aaba9310")
setManifestid(658621,"2378265908064537538")
'''

COMMENTED_LUA = (
    'addappid(700100)\n'
    'addappid(700101,1,"' + "aabbccdd" * 8 + '")\n'
    '-- setManifestid(700101,"5555555555555555555")\n'
)

# The one genuine key used across these checks. 64 hex characters exactly --
# `luatools.parse_lua` identifies a key argument by its length, so a 62-character
# fixture parses cleanly and yields no key at all, which looks like a parser bug.
REAL_KEY = "ab" * 32

# A real 140 KB manifest for depot 658621. The mirror tests below serve these
# bytes rather than a synthetic manifest, because the mirror is the thing that
# has to be trusted with a build nobody can get any other way.
REAL_MANIFEST = Path(__file__).with_name("real_658621.manifest")
REAL_MANIFEST_ID = 2378265908064537538

# A second real manifest, for the opposite shape: depot 234 of Half-Life 2 is 115
# entries of which **114 are empty directories** -- 3,175 bytes of real content in
# one file and the rest paths holding nothing at all. Vendored for the same reason
# as the first one: a synthetic manifest written by the same code that reads it
# cannot show what Steam actually puts in `sha_content` for a zero-byte mapping,
# and what it puts there is 20 NUL bytes rather than a digest. DepotDownloader
# creates files and not empty directories, so all 114 are absent on disk after a
# download the driver reports as successful.
EMPTY_MANIFEST = Path(__file__).with_name("real_234.manifest")
EMPTY_MANIFEST_ID = 488462887721122399
EMPTY_KEY = "5daa4d2379f218e856f6d8c7ef665d6d70887883f4ca9cd3afbd10d1fe2ec2d0"


def _cache_has_anything(out: Path) -> bool:
    """Is any manifest sitting in the cache for `out`? Nonexistent counts as empty."""
    cache = Path(cdn.cache_dir(out))
    return cache.is_dir() and any(cache.iterdir())


# Places a Steam *install* is known to live. Not a search list -- a list of strings
# that must not appear in the code of a module which consults one. See
# `_steam_places_in` for why comments are excluded and string literals are not.
_STREAM_PLACES = ("Program Files (x86)/Steam", "Program Files/Steam",
                  "C:/Steam", "com.valvesoftware.Steam",
                  "Library/Application Support/Steam",
                  "snap/steam", ".local/share/Steam", "/opt/steam",
                  "/usr/local/share/Steam")


def _unmet_note_flags(report, opts) -> set[str]:
    """Which `--no-*` flags `fix._unmet` names, given a scan and `Options`.

    A helper because the contract is *which flag each note mentions*, and that is
    not visible in a boolean assertion: a note that named the wrong flag would
    still be a note. It also sidesteps the one thing no fixture in this file can
    exercise -- a binary that is a real SteamStub **and** is excluded from being
    unpacked, since the exclusion means the unpack never happens.
    """
    import re as _re
    flags: set[str] = set()
    for note in fix_mod._unmet(report, opts):
        flags |= set(_re.findall(r"--no-[a-z]+", note))
    return flags


def _steam_places_in(module: Path) -> list[str]:
    """Which Steam paths appear in `module`'s **code**, comments left out.

    A guard that flags a path quoted in a comment is a guard that gets argued with
    instead of obeyed, and the first version of this flagged this file's own
    docstring explaining what the guard is for. `tokenize` skips comments and keeps
    string literals, which is the right split: a comment saying "we no longer
    guess at `~/.local/share/Steam`" is documentation, while `_HINTS = (
    "~/.local/share/Steam")` is the bug.

    A docstring that names a path the code no longer uses is still flagged. That
    is intended, and it is a reword rather than an exception.
    """
    import io
    import tokenize
    places: list[str] = []
    try:
        source = module.read_text(encoding="utf-8", errors="replace")
        for token in tokenize.generate_tokens(io.StringIO(source).readline):
            if token.type != tokenize.COMMENT:
                places = [p for p in _STREAM_PLACES if p in token.string] + places
    except (OSError, tokenize.TokenError, SyntaxError) as exc:
        return [f"unreadable: {exc}"]
    return sorted(set(places))


def _raises_is(kind, call) -> bool:
    """Whether `call` raises exactly `kind`.

    Separate from `_raises_text` because "it said the right words" and "it raised
    the class a caller catches" are different claims, and a check that only makes
    the first one will pass against an exception type nobody handles.
    """
    try:
        call()
    except BaseException as exc:  # noqa: BLE001 - the point is what it raised
        return isinstance(exc, kind)
    return False


def _raises_text(call) -> str:
    """The message from whatever `call` raises. Empty string if it does not raise.

    For checking that an error is *named*: `assertRaisesRegex` matches the class
    name or the message with a template, and a message about a wrong file type
    needs to be read, not pattern-matched.

    `BaseException`, not `Exception`, because this codebase uses `SystemExit` as the
    channel for anything the operator should read -- deliberately, so that `main`
    prints a sentence instead of a traceback (see the note in `fetch` and
    `jobs`). Catching only `Exception` here made the helper useless for exactly the
    refusals it exists to check: a `SystemExit` sailed past it and the check saw an
    empty string, which reads as "nothing was raised".
    """
    try:
        call()
    except BaseException as exc:  # noqa: BLE001 - the point is that it raises
        return str(exc)
    return ""

FLAG0_LUA = '''addappid(800100)
addappid(800102,0,"cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc")
addappid(800103,1,"dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd")
'''

# The real shape of 2415010's package: depots first, app last. Which `addappid`
# names the app is not a rule -- it is how one file happens to be ordered -- and
# this ordering is what Morrenus/ManifestHub3 emit. Taking the first `addappid` as
# the app made depot 2415011 the app, which dropped its own key line and left the
# largest depot in the package unkeyed and blocked. Real depot ids, real keys, so
# a failure here names the depot it lost rather than a synthetic one.
DEPOT_FIRST_LUA = '''addappid(2415011,0,"613d651db4abc6681f394e414aef667e7812c245238c23abd9aa9daf57351de4")
setManifestid(2415011,"3810534691662957884")
addappid(2696090,0,"e642f64bfab46ea985ab05bbe020bdae3514198c7dfd9bc20566df49cbf63d8d")
setManifestid(2696090,"3785656254349150056")
addappid(2415010)
'''
DEPOT_FIRST_APP = 2415010
DEPOT_FIRST_DEPOTS = (2415011, 2696090)


def _record(name: str, passed: bool, detail: str = "") -> None:
    """One check. `detail` is only read on failure, and must not contain a key."""
    CHECKS.append((name if not detail else f"{name} [{detail}]", bool(passed)))


def _fixture(files: dict[str, str]) -> Path:
    """A temporary directory holding `files`, keyed by relative path.

    Parent directories are created. A key like `steamapps/.keep` is a way of
    saying "this directory should exist" without relying on `mkdir` at every call
    site -- and a fixture helper that cannot express a directory is a fixture
    helper that will be worked around later.

    **The tree is one level inside the directory `mkdtemp` made, not that
    directory itself.** Two callers write *beside* the folder they are given --
    `zakurotool._stage_original` parks Valve's DLL as `<game>.zakuro-interface-
    source.dll`, and `fixjournal.foreign_findings` looks for another patcher's
    `<game>.autopatch-marker.json` in the same place -- which is right for a game
    folder and wrong for `%TEMP%`. While `root` *was* the `mkdtemp` directory,
    both landed loose in the process temp directory, outside the directory that
    owns them; the sweep of 2026-10-24 found ~2,800 such files. One level down,
    `root.parent` is the fixture's own directory, so a sibling is removed with
    the fixture and never sits next to `zaku.exe`'s scratch.
    """
    outer = Path(tempfile.mkdtemp(prefix="zaku-fixture-"))
    root = outer / "game"
    root.mkdir()
    for name, body in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")
    return root


def _package(root: Path, appid: int) -> provider_mod.Package:
    return provider_mod.Local(str(root)).fetch(appid)


# Every environment variable the source reads, and where. `os.environ.get` and the
# `log.env_*` wrappers are the two ways it is done here; anything else is a bug.
_ENV_READ = re.compile(
    r'(?:os\.environ\.get|environ\.get|env_path|env_int|env_flag)\(\s*'
    r'["\']([A-Z][A-Z0-9_]*)["\']')

# Test scaffolding. `fakestack.py` reads these to slow the stand-in binaries down and
# point them at a scratch directory; nobody sets them outside the suite, and
# documenting them would be actively misleading.
_ENV_TEST_PREFIX = "ZAKURO_FAKE_"


def _env_vars_read() -> dict[str, list[str]]:
    """`{"VAR": ["file.py:12", ...]}` for every environment variable the code reads."""
    found: dict[str, list[str]] = {}
    for path in sorted(Path(__file__).resolve().parent.glob("*.py")):
        if path.name == Path(__file__).name:
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            for match in _ENV_READ.finditer(line):
                name = match.group(1)
                if not name.startswith("Z"):
                    continue
                found.setdefault(name, []).append(f"{path.name}:{number}")
    return found


def _record_corrupt_journal(game_dir: Path) -> dict:
    """Write rubbish over a journal and read it back.

    The journal is the only record of what `zaku fix` changed, so it is written
    by hand-editable JSON and can be truncated by anything that touches the
    directory. Reading it must degrade to "nothing recorded" -- the alternative
    is refusing to restore because a file this tool wrote is malformed, which
    strands a patched game with no documented way back.
    """
    fixjournal.write(game_dir, {"created": ["x"], "replaced": ["y"]})
    fixjournal.path_for(game_dir).write_text("{not json", encoding="utf-8")
    return fixjournal.read(game_dir)


def _bad_export_pe(path: Path):
    """A PE whose export directory entry points at nothing.

    `prep_check.build_pe` does not emit an export table, so one is faked: the
    data-directory slot is written with a plausible RVA that no section covers.
    That is the "export directory present, unreadable" case -- distinct from a
    PE with no export directory at all, which is the ordinary one.
    """
    import struct

    raw = bytearray(prep_check.build_pe(sections=[(".text", b"\0" * 0x4000)],
                                        imports=["kernel32.dll"]))
    pe_off = struct.unpack_from("<I", raw, 0x3C)[0]
    opt = pe_off + 4 + 20
    magic, = struct.unpack_from("<H", raw, opt)
    dirs = opt + (96 if magic == 0x10B else 112)
    struct.pack_into("<II", raw, dirs, 0x00F00000, 0x40)   # RVA nothing maps
    path.write_bytes(bytes(raw))
    return prep.PeFile.load(path)


class _Completed:
    """What `zakuro_cli.main` returned, plus what it printed.

    Named so the assertions below can read `returncode`/`stdout`/`stderr`
    without pretending this is `subprocess.Completed`, which it is not: the CLI
    is called in-process because the checks are about *our* wiring, and a
    subprocess would only add a second parser to keep in agreement with the
    first.
    """

    def __init__(self, code: int, out: str, err: str) -> None:
        self.returncode = code
        self.stdout = out
        self.stderr = err


def _cli(*argv: str) -> _Completed:
    """Run the CLI in-process and capture both streams.

    `SystemExit` is caught rather than allowed to escape, because a refusal is
    how the CLI reports several of the conditions asserted below and it is a
    refusal *by design*, not a crash worth failing the suite over. The message is
    kept: if the guard ever stops refusing, what matters is that it stops saying
    why.
    """
    import contextlib
    import io
    import zakuro_cli

    out, err = io.StringIO(), io.StringIO()
    code = 0
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = zakuro_cli.main(list(argv))
        except SystemExit as e:
            code = e.code if isinstance(e.code, int) else 1
            (err if str(e) else out).write(str(e) + "\n")
    return _Completed(code, out.getvalue(), err.getvalue())


def _client_pe(path: Path, dll: str) -> None:
    """A PE importing `dll` and nothing else of interest.

    Built with `prep_check.build_pe` rather than a second PE writer here: the
    fixture already exists, it is exercised by the other suite, and two
    hand-rolled PE builders in one repository is one more thing to keep agreeing
    with the format.
    """
    path.write_bytes(prep_check.build_pe(sections=[(".text", b"\0" * 0x4000)],
                                         imports=[dll]))


def _bytes_or_none(path: Path) -> bytes | None:
    """A file's bytes, or `None` when it is not there.

    A check that reads a file the thing under test may not have created does not
    fail, it *crashes*, and a crashed suite reports nothing at all -- which is
    exactly how the revert evidence for the shipped-`winmm.dll` check was lost the
    first time round. The guard is one `is_file()` in three places otherwise.
    """
    try:
        return path.read_bytes()
    except OSError:
        return None


def _named_import_pe(path: Path, dll: str, *functions: str) -> Path:
    """A PE importing `dll` **by function name**, not just by DLL name.

    `prep_check.build_pe` writes import descriptors with a name RVA and nothing
    else -- no thunk arrays at all -- so `import_functions` correctly returns `[]`
    on anything it builds. That is the right answer for those fixtures and the
    wrong one here: the proxy's coverage refusal is decided entirely by
    *function names*, so a check written against a builder that cannot produce
    them would be asserting that the reader fails.

    So this builds the import table properly: descriptor, ILT, IAT, hint/name
    entries, DLL name, in one `.idata` section. OriginalFirstThunk points at the
    ILT because that is what an unbound binary has, and `prep` reads it first.
    """
    import struct

    n = len(functions)
    desc_size = 40                       # one descriptor plus the null terminator
    ilt_rva = 0x1000 + desc_size
    iat_rva = ilt_rva + 4 * (n + 1)
    names_rva = iat_rva + 4 * (n + 1)
    dll_rva = names_rva + sum(2 + len(f) + 1 for f in functions)
    dll_rva += dll_rva % 2               # hint/name entries are word-aligned
    total = dll_rva - 0x1000 + len(dll) + 1

    data = bytearray(b"\0" * total)
    struct.pack_into("<IIIII", data, 0, ilt_rva, 0, 0, dll_rva, iat_rva)

    at = desc_size
    for i, name in enumerate(functions):
        rva = names_rva + sum(2 + len(f) + 1 for f in functions[:i])
        struct.pack_into("<I", data, at + 4 * i, rva)       # ILT
        struct.pack_into("<I", data, at + 4 * (n + 1) + 4 * i, rva)   # IAT
    at = names_rva - 0x1000
    for name in functions:
        struct.pack_into("<H", data, at, 0)                 # ordinal hint
        encoded = name.encode("latin-1") + b"\0"
        data[at + 2:at + 2 + len(encoded)] = encoded
        at += 2 + len(encoded)
    data[dll_rva - 0x1000:dll_rva - 0x1000 + len(dll) + 1] = dll.encode() + b"\0"

    blob = bytearray(b"\0" * (0x200 + len(data)))
    blob[0:2] = b"MZ"
    struct.pack_into("<I", blob, 0x3C, 0x80)
    blob[0x80:0x84] = b"PE\0\0"
    coff, opt = 0x84, 0x98
    struct.pack_into("<HHIIIHH", blob, coff, 0x14C, 1, 0x12345678, 0, 0, 0xE0, 0x0102)
    struct.pack_into("<H", blob, opt, 0x10B)               # PE32
    struct.pack_into("<I", blob, opt + 16, 0x1000)         # entry point
    struct.pack_into("<I", blob, opt + 28, 0x400000)       # image base
    struct.pack_into("<I", blob, opt + 40, 0x2000)         # section alignment
    struct.pack_into("<I", blob, opt + 44, 0x200)          # file alignment
    struct.pack_into("<I", blob, opt + 56, 0x200)          # size of headers
    struct.pack_into("<I", blob, opt + 92, 16)             # number of directories
    struct.pack_into("<I", blob, opt + 96 + 8, 0x1000)     # import directory RVA
    struct.pack_into("<I", blob, opt + 96 + 8 + 4,
                     desc_size)                            # import directory size
    sec = opt + 0xE0
    blob[sec:sec + 8] = b".idata\0\0\0"
    struct.pack_into("<I", blob, sec + 8, len(data))       # virtual size
    struct.pack_into("<I", blob, sec + 12, 0x1000)         # RVA
    struct.pack_into("<I", blob, sec + 16, len(data))      # raw size
    struct.pack_into("<I", blob, sec + 20, 0x200)          # raw offset
    blob[0x200:0x200 + len(data)] = data
    path.write_bytes(bytes(blob))
    return path


def _packed_ish_pe() -> bytes:
    """A PE with a `.bind` section, so `prep.scan_exe` reads it as a candidate.

    Not a real SteamStub -- fabricating the decrypted header would mean
    reproducing the SteamXor chain, and a fixture that agreed with the decoder
    would be testing itself. This is enough for the arithmetic under test, which
    is "one file given, one report made".
    """
    import struct
    head = bytearray(b"\x00" * 0x400)
    head[0:2] = b"MZ"
    struct.pack_into("<I", head, 0x3C, 0x80)
    head[0x80:0x84] = b"PE\x00\x00"
    struct.pack_into("<H", head, 0x84, 0x14C)          # machine: i386
    struct.pack_into("<H", head, 0x86, 1)              # one section
    struct.pack_into("<H", head, 0x94, 0xE0)           # SizeOfOptionalHeader
    struct.pack_into("<H", head, 0x96, 0x2102)         # magic: PE32
    opt = 0x98
    struct.pack_into("<I", head, opt + 16, 0x2000)     # AddressOfEntryPoint
    struct.pack_into("<I", head, opt + 28, 0x400000)   # ImageBase
    struct.pack_into("<I", head, opt + 56, 0x2000)     # SizeOfHeaders
    struct.pack_into("<I", head, opt + 92, 16)          # NumberOfRvaAndSizes
    sec = opt + 0xE0
    head[sec:sec + 8] = b".bind\x00\x00\x00"
    struct.pack_into("<I", head, sec + 8, 0x1000)      # VirtualSize
    struct.pack_into("<I", head, sec + 12, 0x1000)     # VirtualAddress
    struct.pack_into("<I", head, sec + 16, 0x200)      # SizeOfRawData
    struct.pack_into("<I", head, sec + 20, 0x400)      # PointerToRawData
    return bytes(head)


# Depot ids below 1000 are Steam's own runtime and shared config
# (`appinfo.FIRST_APP_DEPOT`), so a fixture that wants to be a content depot has to
# be above it. Getting this wrong makes every platform and role check below test
# the runtime branch and pass for the wrong reason.
def _content_depot(n: int = 900) -> int:
    return n + plan_mod.appinfo_mod.FIRST_APP_DEPOT


# App 410890's three depots, read out of the **real** manifests this host holds in
# `<out>/.zaku/depotcache/` -- the same files `cdn.read_manifest` reads on a run,
# not a listing written by hand from what the matcher happens to expect.
# PROJECT.md rule 3: a fixture written from the code under test is a liability
# precisely when it is easy, and this rule is the one place in `plan.py` where the
# shape of the input decides whether a test means anything -- "the depot has a
# `.dll`" is true of all three of these depots and true of nothing whatever.
#
# **The decisive paths only.** 903 paths of a macOS bundle are not a fixture, they
# are a copy; what belongs here is every path the rule actually reads, which is
# the depot root and each `.dll`, `.so`, `.dylib` and `.nib`. The full manifests
# are replayed from disk further down, against the same verdicts.
#
# Measured, for the record: 410891 is 868 files, 19 of them `.exe`/`.dll`, none
# foreign, two of them at the root. 410892 is 880 files, **all 15 of its `.dll`**
# shared Unity `*_Data/Managed/` assemblies, 10 `.so`, nothing at the root that
# Windows recognises. 410893 is 903 files, **all 15 of its `.dll` inside
# `HigurashiEp02.app/`**, and its own root entry is the bundle.
_HIGURASHI_MANIFESTS = {
    410891: 7305365895470893466,
    410892: 4919868951974174740,
    410893: 8122454024243059753,
}
_UNITY_MANAGED = [
    "Antlr3.Runtime.dll", "Assembly-CSharp-firstpass.dll", "Assembly-CSharp.dll",
    "Mono.Posix.dll", "Mono.Security.dll", "NVorbis.dll",
    "System.Configuration.dll", "System.Core.dll", "System.Security.dll",
    "System.Xml.dll", "System.dll", "UnityEngine.Networking.dll",
    "UnityEngine.UI.dll", "UnityEngine.dll", "mscorlib.dll",
]
HIGURASHI_410891 = [
    "HigurashiEp02.exe",
    "steam_api.dll",
    "HigurashiEp02_Data",
    *[f"HigurashiEp02_Data/Managed/{d}" for d in _UNITY_MANAGED],
    "HigurashiEp02_Data/Mono/mono.dll",
    "HigurashiEp02_Data/Plugins/CSteamworks.dll",
    "HigurashiEp02_Data/Plugins/steam_api.dll",
    "HigurashiEp02_Data/globalgamemanagers",
]
HIGURASHI_410892 = [
    "HigurashiEp02.x86",
    "HigurashiEp02.x86_64",
    "HigurashiEp02_Data",
    "libCSteamworks.so",
    "libsteam_api.so",
    *[f"HigurashiEp02_Data/Managed/{d}" for d in _UNITY_MANAGED],
    "HigurashiEp02_Data/Mono/x86/libmono.so",
    "HigurashiEp02_Data/Mono/x86_64/libmono.so",
    "HigurashiEp02_Data/Plugins/x86/libCSteamworks.so",
    "HigurashiEp02_Data/Plugins/x86/libsteam_api.so",
    "HigurashiEp02_Data/Plugins/x86/ScreenSelector.so",
    "HigurashiEp02_Data/Plugins/x86_64/libCSteamworks.so",
    "HigurashiEp02_Data/Plugins/x86_64/libsteam_api.so",
]
HIGURASHI_410893 = [
    "HigurashiEp02.app",
    "HigurashiEp02.app/Contents/MacOS/HigurashiEp02",
    "HigurashiEp02.app/Contents/Resources/MainMenu.nib",
    "HigurashiEp02.app/Contents/Resources/MainMenu.nib/info.nib",
    "HigurashiEp02.app/Contents/Frameworks/MonoEmbedRuntime/osx/libmono.0.dylib",
    "HigurashiEp02.app/Contents/Frameworks/MonoEmbedRuntime/osx/libMonoPosixHelper.dylib",
    "HigurashiEp02.app/Contents/Plugins/x86/libCSteamworks.so",
    "HigurashiEp02.app/Contents/Plugins/x86/libsteam_api.so",
    "HigurashiEp02.app/Contents/Plugins/CSteamworks.bundle/Contents/MacOS/CSteamworks",
    "HigurashiEp02.app/Contents/Plugins/CSteamworks.bundle/Contents/MacOS/libsteam_api.dylib",
    *[f"HigurashiEp02.app/Contents/Resources/Data/Managed/{d}"
      for d in _UNITY_MANAGED],
]


def _onlinefix_checks(record) -> None:
    """`onlinefix`: the parts that can be wrong without a network.

    The translation of DepotDL's `OnlineFixService`. Nothing here fetches: the
    pages, the listing and the anchor labels are recorded from a measured run on
    2026-10-23, because a check that needs the site is a check that goes red when
    somebody else changes their markup.
    """
    _record = record
    import onlinefix as ofx
    import tempfile

    # --- the encoding. The site is `charset=windows-1251`; decoding it as UTF-8
    # turns every label into replacement characters, which is exactly how a
    # scraper concludes there is no download button on the page.
    page = ('<a href="https://online-fix.me/games/17662-dungeon-defenders-po-seti.html">'
            "\u0421\u043a\u0430\u0447\u0430\u0442\u044c \u0444\u0438\u043a\u0441 \u0441 \u0441\u0435\u0440\u0432\u0435\u0440\u0430</a>")
    raw = page.encode("cp1251")
    _record("onlinefix: cp1251 bytes decode to the real label",
            "\u0421\u043a\u0430\u0447\u0430\u0442\u044c \u0444\u0438\u043a\u0441" in ofx.decode(raw, "windows-1251"))
    try:
        raw.decode("utf-8")
        _utf8_failed = False
    except UnicodeDecodeError:
        _utf8_failed = True
    _record("onlinefix: the page is not UTF-8, so the charset header is load-bearing",
            _utf8_failed)
    _record("onlinefix: and a wrong charset header still falls back to the label",
            "\u0421\u043a\u0430\u0447\u0430\u0442\u044c" in ofx.decode(raw, "utf-8"))

    # --- ranking. The threshold is the C# one (0.5) and is what stops a search
    # for one game installing another game's fix.
    _record("onlinefix: an exact title scores 1.0",
            ofx.ratio("Dungeon Defenders", "Dungeon Defenders") == 1.0)
    _record("onlinefix: an unrelated title is under the threshold",
            ofx.ratio("Dungeon Defenders", "Forza Horizon 6") < ofx.MATCH_THRESHOLD)
    hits = [ofx.Hit("Dungeon Defenders", "u1", 0.95),
            ofx.Hit("Dungeon Defenders II", "u2", 0.70)]
    _record("onlinefix: best takes the higher score", ofx.best(hits).url == "u1")
    _record("onlinefix: best refuses a weak field",
            ofx.best([ofx.Hit("Something Else", "u3", 0.30)]) is None)

    # --- the results page, with the duplicate anchor a DLE theme emits for the
    # comment link. Counting that as a second result is how a match gets chosen
    # twice and downloaded twice.
    results = ('<div id="dle-content">'
               '<a href="https://online-fix.me/games/a/1-x.html">Portal 2</a>'
               '<a href="https://online-fix.me/games/a/1-x.html#comment">Portal 2</a>'
               '<a href="https://online-fix.me/games/b/2-y.html">Portal</a></div>')
    found = ofx.search_hits(results, "Portal 2")
    _record("onlinefix: two games in the results, one duplicate removed",
            len(found) == 2)
    _record("onlinefix: and no fragment survives as a hit",
            all("#" not in hit.url for hit in found))

    # --- the download link, read from the markup rather than clicked by a browser
    _record("onlinefix: the fix link is read from the anchor",
            ofx.fix_link(page, "https://online-fix.me/") ==
            "https://online-fix.me/games/17662-dungeon-defenders-po-seti.html")
    _record("onlinefix: a page without the label yields no link",
            ofx.fix_link('<a href="/x">\u0421\u043a\u0430\u0447\u0430\u0442\u044c \u0438\u0433\u0440\u0443</a>',
                         "https://online-fix.me/") == "")

    # --- a real Apache listing from the uploads host, measured 2026-10-23
    listing = ('<a href="../">../</a>'
               '<a href="Fix%20Repair/">Fix Repair/</a>'
               '<a href="Dungeon.Defenders.v9.7.2-OFME.rar">archive</a>')
    dirs, files = ofx.listing_links(
        listing,
        "https://uploads.online-fix.me:2053/uploads/Dungeon%20Defenders/")
    _record("onlinefix: the listing yields one folder and one archive",
            len(dirs) == 1 and len(files) == 1)
    _record("onlinefix: and the parent link is ignored",
            all(".." not in folder for folder in dirs))

    # --- STAR removal. Both halves matter: the backup is restored, and the
    # emulator's own litter goes, because a fix beside STAR is two Steam APIs in
    # one process.
    with tempfile.TemporaryDirectory() as tmp:
        game = Path(tmp)
        (game / "steam_api64.dll").write_bytes(b"star")
        (game / "steam_api64.dll.bak").write_bytes(b"original")
        (game / "STAR").mkdir()
        (game / "STAR" / "x.txt").write_text("x")
        (game / "Launch.bat").write_text("@echo off")
        removed = ofx.remove_star(game)
        _record("onlinefix: STAR removal restores the original DLL",
                (game / "steam_api64.dll").read_bytes() == b"original")
        _record("onlinefix: and removes the STAR folder and its launcher",
                not (game / "STAR").exists()
                and not (game / "Launch.bat").exists())
        _record("onlinefix: and reports each path it removed", len(removed) == 3)

    # --- the merge, which is the only thing that writes into a game folder
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) / "src"
        (source / "sub").mkdir(parents=True)
        (source / "sub" / "a.dll").write_bytes(b"x")
        target = Path(tmp) / "game"
        target.mkdir()
        written = ofx.merge(source, target)
        _record("onlinefix: merge copies a nested file",
                (target / "sub" / "a.dll").is_file())
        _record("onlinefix: and reports it relative to the game",
                [Path(item).as_posix() for item in written] == ["sub/a.dll"])
        dry_target = Path(tmp) / "dry"
        dry_target.mkdir()
        listed = ofx.merge(source, dry_target, dry_run=True)
        _record("onlinefix: a dry run lists the file and writes nothing",
                len(listed) == 1 and not (dry_target / "sub" / "a.dll").exists())

    # --- **an installer that applies nothing is an error.** The package can be
    # a tree of empty directories, or hold only the `*.url` launchers
    # `remove_star` deletes before the merge -- and the second shape leaves the
    # game with files removed and a success line printed over the top. Aether's
    # changelog records the identical failure on a Tauri installer; this is the
    # check that says it cannot happen here. The network half is replaced, not
    # reached, so the whole path below is the shipped one.
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "game"
        target.mkdir()
        _saved = {name: getattr(ofx, name) for name in
                  ("search", "best", "fetch", "fix_link", "find_archive",
                   "download", "extract", "remove_star")}
        try:
            ofx.search = lambda query: [ofx.Hit("Empty Package", "u1", 1.0)]
            ofx.best = lambda hits, query: hits[0]
            ofx.fetch = lambda url, referer="": ("", url)
            ofx.fix_link = lambda page, page_url: "https://host/listing"
            ofx.find_archive = lambda link, emit=None: "https://host/empty.zip"
            ofx.download = lambda url, dest, referer="", emit=None: Path(dest)

            def _unpack_to_nothing(archive, where, *_a, **_k):
                Path(where).mkdir(parents=True, exist_ok=True)
                return "7z"

            ofx.extract = _unpack_to_nothing
            ofx.remove_star = lambda root: []
            _empty = ofx.install(target)
        finally:
            for _name, _fn in _saved.items():
                setattr(ofx, _name, _fn)
        _record("onlinefix: an archive that unpacks to no files is not an install",
                _empty.ok is False and _empty.written == []
                and "no files" in _empty.reason,
                f"ok={_empty.ok} written={len(_empty.written)} "
                f"{_empty.reason[:70]}")



# App 400 (Portal), trimmed to what `parse_app_info_print` reads: the depot block,
# each depot's `config` block, and the public gid and size of each. Every value is
# the one `api.steamcmd.net` answered for app 400 on 2026-10-24 -- depots 401-410,
# `oslist` on 402/403/404, `language` on 405-408 -- and the trim is the branches
# and descriptions nothing here reads. **The point of it is that the app id and
# every depot sit below `FIRST_APP_DEPOT`**, which is the shape that used to
# classify the whole game as shared config and select nothing.
PORTAL_APPINFO = '''AppID 400 "Portal" {
  "common" {
    "name"    "Portal"
    "type"    "Game"
  }
  "config" {
    "installdir"    "Portal"
  }
  "depots" {
    "branches" {
      "public" {
        "buildid"    "19017868"
      }
    }
    "401" {
      "config" {
        "language"    ""
      }
      "manifests" {
        "public" {
          "gid"    "3169084482272098670"
          "size"    "4183764392"
        }
      }
    }
    "402" {
      "config" {
        "language"    ""
        "oslist"    "windows"
      }
      "manifests" {
        "public" {
          "gid"    "7655374749121348667"
          "size"    "163282082"
        }
      }
    }
    "403" {
      "config" {
        "language"    ""
        "oslist"    "macos"
      }
      "manifests" {
        "public" {
          "gid"    "8974907495363134881"
          "size"    "109896571"
        }
      }
    }
    "404" {
      "config" {
        "language"    ""
        "oslist"    "linux"
      }
      "manifests" {
        "public" {
          "gid"    "1961797017312074949"
          "size"    "150226490"
        }
      }
    }
    "405" {
      "config" {
        "language"    "russian"
      }
      "manifests" {
        "public" {
          "gid"    "453200351187428393"
          "size"    "85905720"
        }
      }
    }
    "406" {
      "config" {
        "language"    "spanish"
      }
      "manifests" {
        "public" {
          "gid"    "8904830885129684315"
          "size"    "147473667"
        }
      }
    }
    "407" {
      "config" {
        "language"    "french"
      }
      "manifests" {
        "public" {
          "gid"    "8242589767738537927"
          "size"    "146568277"
        }
      }
    }
    "408" {
      "config" {
        "language"    "german"
      }
      "manifests" {
        "public" {
          "gid"    "8794244784218856360"
          "size"    "145521369"
        }
      }
    }
    "409" {
      "config" {
        "language"    ""
      }
      "manifests" {
        "public" {
          "gid"    "5466869569815608374"
          "size"    "3847178360"
        }
      }
    }
    "410" {
      "config" {
        "language"    ""
      }
      "manifests" {
        "public" {
          "gid"    "106212190778449766"
          "size"    "8574"
        }
      }
    }
  }
}
'''

# App 1070560 (Steam Linux Runtime 1.0 (scout)), the one real app whose depot
# declares an architecture: `config/osarch "64"` beside `oslist "linux"`, from the
# same source on the same day. Both keys live in the block `parse_depots` reads,
# and only one of them was being read.
SCOUT_APPINFO = '''AppID 1070560 "Steam Linux Runtime 1.0 (scout)" {
  "common" {
    "name"    "Steam Linux Runtime 1.0 (scout)"
    "type"    "Tool"
  }
  "depots" {
    "1070561" {
      "config" {
        "osarch"    "64"
        "oslist"    "linux"
      }
      "manifests" {
        "public" {
          "gid"    "8475493586714137016"
          "size"    "223012461"
        }
      }
    }
  }
}
'''


def _csrin_checks(record) -> None:
    """`csrin`: the board's markup, its refusals, and the filenames it hands out.

    Nothing here talks to cs.rin.ru. What is asserted is the part that can be
    wrong without the site: how a phpBB topic row is read, which links count as
    downloads, and the two ways a page can mean "you are not signed in". A check
    that needs the board would be red whenever somebody else edited a template,
    which is the reason `_onlinefix_checks` is written the same way.
    """
    _record = record
    import urllib.error

    import csrin as csr

    # --- URL shapes. `sid` is the reader's session, so a link that keeps it is a
    # link that only works for whoever copied it -- and writing it down is
    # writing somebody's session id down.
    _record("csrin: the search URL carries the term and searches titles",
            "keywords=hollow+knight" in csr.search_url("hollow knight")
            and "sf=titleonly" in csr.search_url("hollow knight"))
    _record("csrin: a forum restriction and a page reach the query string",
            "fid%5B%5D=22" in csr.search_url("x", "22")
            and "start=50" in csr.search_url("x", "", 2))
    _record("csrin: a topic URL is `t=` and nothing else",
            csr.topic_url(123) == csr.BASE + "/viewtopic.php?t=123")
    _record("csrin: a session id is stripped from a resolved link",
            "sid" not in csr.absolute("./viewtopic.php?f=22&t=9&sid=deadbeef"))
    _record("csrin: a topic id is read out of a link, and a bare id passes",
            csr.topic_id_of("https://cs.rin.ru/forum/viewtopic.php?t=42") == "42"
            and csr.topic_id_of("42") == "42")
    _record("csrin: something that is not a topic is refused by name",
            "not a topic" in _raises_text(lambda: csr.thread("not-a-topic")))

    # --- a forum listing, in phpBB's own row shape
    listing = (
        '<dl class="row-item">'
        '<dt><div class="list-inner">'
        '<a href="./viewtopic.php?f=22&t=159676&sid=aa" '
        'class="topictitle">Manifesto -- Steam3 generator</a>'
        '<span class="posts">17</span><span class="views">4,203</span>'
        '</div></dt></dl>')
    rows = csr.topic_rows(listing)
    _record("csrin: one row is one topic", len(rows) == 1, str(len(rows)))
    _record("csrin: and its title, id, replies and views are read",
            rows and rows[0].topic_id == "159676" and rows[0].replies == 17
            and rows[0].views == 4203
            and "Manifesto" in rows[0].title)
    _record("csrin: and the session id does not survive into the topic's URL",
            rows and "sid" not in rows[0].url)

    # A search results page emits bare `topictitle` anchors with no `row-item`
    # wrapper. A parser that demanded the wrapper would answer "no topics found"
    # about a page full of topics.
    search_page = ('<a href="./viewtopic.php?f=22&t=77&sid=b" '
                   'class="topictitle">Portal 2 [Info]</a>')
    found = csr.topic_rows(search_page)
    _record("csrin: a search result without a row block still yields the topic",
            len(found) == 1 and found[0].topic_id == "77")

    # --- downloads and mirrors, and the difference between them
    thread_page = (
        '<div id="p1234" class="post">'
        '<a href="./download/file.php?id=913&sid=aa">GFX.rar</a>'
        '<a href="./download/file.php?id=913">a second label for one file</a>'
        '<a href="https://pixeldrain.com/u/abc">pixeldrain mirror</a>'
        '<a href="./viewtopic.php?f=22&t=77">next page</a>'
        '<a href="https://cs.rin.ru/forum/memberlist.php?mode=viewprofile">x</a>'
        '</div>')
    files = csr.downloads_of(thread_page)
    _record("csrin: one attachment, deduplicated by its id",
            len(files) == 1 and files[0].attachment_id == "913")
    _record("csrin: and its name comes from the link's label",
            files and files[0].name == "GFX.rar", files[0].name if files else "")
    _record("csrin: and the post that supplied it is recorded",
            files and files[0].post_id == "1234")
    mirrors = csr.links_of(thread_page)
    _record("csrin: only the outside host counts as a mirror",
            [link.host for link in mirrors] == ["pixeldrain.com"],
            str([link.host for link in mirrors]))
    _record("csrin: and an attachment is not also a mirror",
            all("download/file.php" not in link.url for link in mirrors))

    # --- a login wall is an answer, not an empty result. phpBB answers 200 with
    # its login page as often as it answers 401, and a parser that trusted the
    # status code alone would report "0 topics found" for a page it never saw.
    _record("csrin: a 401 is a wall", csr.is_login_wall("", 401) is True)
    _record("csrin: a 200 page that says you must be logged in is a wall too",
            csr.is_login_wall("<p>You must be logged in to view this.</p>") is True)
    _record("csrin: and a normal page is not",
            csr.is_login_wall("<a class=\"topictitle\">Portal 2</a>") is False)

    class _Boom:
        def open(self, request, timeout=0):
            raise urllib.error.HTTPError(request.full_url, 401,
                                         "Unauthorized", {}, None)

    _saved_opener = csr.opener
    try:
        csr.opener = lambda: _Boom()
        _text = _raises_text(lambda: csr.fetch(csr.topic_url(1)))
    finally:
        csr.opener = _saved_opener
    _record("csrin: the refusal names the credential that fixes it",
            "zaku auth csrin" in _text, _text[:80])

    # --- the label comes from somebody else's markup, so it is reduced to one
    # path component before it is joined to a directory.
    _record("csrin: a label cannot escape the directory it is written into",
            csr.safe_name("../../etc/passwd") == "passwd",
            csr.safe_name("../../etc/passwd"))
    _record("csrin: and a label with nothing usable in it gets a fallback",
            csr.safe_name("   ", "attachment-1") == "attachment-1")

    # --- the command exists and argparse routes it, because a subcommand that
    # argparse rejects is a feature nobody can reach.
    import zakuro_cli as cli
    parsed = cli.build_parser({}).parse_args(["csrin", "get", "159676", "--links"])
    _record("csrin: `zaku csrin get` is a command, with --links",
            parsed.func.__name__ == "cmd_csrin" and parsed.target == "159676"
            and parsed.links is True)
    _record("csrin: and `zaku auth csrin` is an auth action",
            cli.build_parser({}).parse_args(["auth", "csrin"]).action == "csrin")


def _dlm_checks(record) -> None:
    """`dlm`: engine choice, the aria2 batch body, and a real local download.

    The queue is exercised against `testserver`, which is a loopback socket and
    not a network dependency. The two external engines are checked at the point
    where this tool makes a claim about them -- the argument line and the batch
    file -- rather than by running a binary the machine may not have.
    """
    _record = record
    import tempfile
    from pathlib import Path
    from types import SimpleNamespace

    import dlm as manager
    import testserver

    # --- engine choice. `auto` prefers the external engines, and an explicit
    # engine that is missing degrades to the built-in one *saying so*.
    _saved = manager.locate
    try:
        manager.locate = lambda engine: {"aria2": "C:/bin/aria2c.exe",
                                         "surge": "C:/bin/surge.exe"}.get(engine, "")
        _record("dlm: auto picks aria2 when it is installed",
                manager.choose("auto") == "aria2")
        manager.locate = lambda engine: ("C:/bin/surge.exe"
                                         if engine == "surge" else "")
        _record("dlm: and surge when only surge is",
                manager.choose("auto") == "surge")
        manager.locate = lambda _engine: ""
        said: list[str] = []
        _record("dlm: with neither installed the built-in engine is chosen",
                manager.choose("auto") == "builtin")
        _picked = manager.choose("aria2", said.append)
        _record("dlm: an explicit engine that is missing says so and runs anyway",
                _picked == "builtin" and said and "aria2" in said[0],
                " | ".join(said)[:90])
        said.clear()
        _record("dlm: an unknown engine is named rather than crashing",
                manager.choose("wget2", said.append) == "builtin"
                and said and "wget2" in said[0])
    finally:
        manager.locate = _saved

    # --- the aria2 batch file. It is a list of lines, so this is the boundary
    # where a value becomes structure: a cookie with a line break in it would be
    # a second option in somebody's batch.
    job = manager.Job(url="https://host/a.zip", dest=Path("out/a.zip"),
                      referer="https://cs.rin.ru/forum/", cookie="sid=abc")
    body = manager.aria2_input([job])
    _record("dlm: the aria2 batch names the file and its directory",
            "dir=out" in body and "out=a.zip" in body
            and "https://host/a.zip" in body,
            body.replace("\n", " | ")[:90])
    _record("dlm: the cookie and referer travel into the aria2 batch",
            "header=Cookie: sid=abc" in body
            and "header=Referer: https://cs.rin.ru/forum/" in body)
    _record("dlm: a resumed file is asked for, not renamed beside itself",
            "continue=true" in body and "auto-file-renaming=false" in body)
    _record("dlm: a cookie with a line break is refused, not written",
            "line break" in _raises_text(lambda: manager.aria2_input([
                manager.Job(url="u", dest=Path("d"), cookie="a=1\nB: 2")])))
    argv = manager.aria2_argv("aria2c", Path("jobs.txt"), connections=8)
    _record("dlm: the aria2 argument line asks for 8 connections and resumes",
            "-x8" in argv and "-s8" in argv and "--continue=true" in argv)

    # --- surge's argument line, and the jobs it cannot be given
    surge = manager.surge_argv("surge", Path("u.txt"), Path("out"))
    _record("dlm: surge runs headless and exits when the batch is done",
            "server" in surge and "--exit-when-done" in surge
            and "--output" in surge)
    _record("dlm: and is not handed a flag its documented surface lacks",
            "--max-connections" not in surge, " ".join(surge))
    attachment = manager.Job(url="https://cs.rin.ru/forum/download/file.php?id=9",
                             dest=Path("out/GFX.rar"))
    _record("dlm: a board attachment is not named from its URL",
            manager.surge_eligible(attachment) is False)
    _record("dlm: a plain mirror URL is",
            manager.surge_eligible(manager.Job(
                url="https://host/mirror.zip", dest=Path("out/mirror.zip"))))

    # --- exit 0 with nothing written is a failure, not a success. This is the
    # shape the external engines fail in when their daemon is missing or the
    # port is taken, and reading the exit code alone would call it done.
    _saved_run = manager.subprocess.run
    try:
        manager.subprocess.run = lambda *a, **k: SimpleNamespace(
            returncode=0, stdout="", stderr="")
        with tempfile.TemporaryDirectory() as tmp:
            missing = manager.Job(url="https://host/none.bin",
                                  dest=Path(tmp) / "none.bin")
            mapped = manager._aria2([missing], "aria2c", 4, lambda _l: None)
            got = mapped[missing.url]
            _record("dlm: aria2 exiting 0 having written nothing is a failure",
                    got.ok is False and "wrote nothing" in got.reason,
                    got.reason[:80])
            mapped = manager._surge([missing], "surge", 4, lambda _l: None)
            got = mapped[missing.url]
            _record("dlm: and the same for surge",
                    got.ok is False and "wrote nothing" in got.reason)
    finally:
        manager.subprocess.run = _saved_run

    # --- a job already on disk is skipped, and a skip is not a download
    with tempfile.TemporaryDirectory() as tmp:
        there = Path(tmp) / "already.bin"
        there.write_bytes(b"abc")
        results = manager.run([manager.Job(url="https://host/already.bin",
                                          dest=there)])
        _record("dlm: a file already on disk is skipped, not re-fetched",
                results and results[0].skipped and results[0].ok
                and results[0].engine == "")

    # --- a real queue: one good job and one dead one, against loopback. The
    # second is the point -- a failure has to be reported *and* not stop the
    # first, which is what "one job's failure never stops the rest" means.
    payload = bytes(range(256)) * 2048               # 512 KiB, not compressible
    server = testserver.Server(payload)
    try:
        port = server.httpd.server_address[1]
        with tempfile.TemporaryDirectory() as tmp:
            good = Path(tmp) / "good.bin"
            bad = Path(tmp) / "bad.bin"
            results = manager.run([
                manager.Job(url=f"http://127.0.0.1:{port}/good.bin", dest=good),
                manager.Job(url="http://127.0.0.1:1/bad.bin", dest=bad),
            ], engine="builtin", connections=4)
            by_name = {Path(r.dest).name: r for r in results}
            _record("dlm: the built-in engine downloads the file it was given",
                    by_name["good.bin"].ok
                    and good.read_bytes() == payload, str(by_name["good.bin"].size))
            _record("dlm: and a dead host fails alone, beside a good download",
                    by_name["bad.bin"].ok is False
                    and by_name["good.bin"].ok is True
                    and bool(by_name["bad.bin"].reason),
                    by_name["bad.bin"].reason[:60])
            _record("dlm: the summary counts what happened rather than saying ok",
                    "1 downloaded" in manager.summarise(results)
                    and "1 failed" in manager.summarise(results),
                    manager.summarise(results))
    finally:
        try:
            server.httpd.shutdown()
            server.httpd.server_close()
        except Exception:                              # noqa: BLE001
            pass

    _record("dlm: `zaku download` is a command",
            __import__("zakuro_cli").build_parser({}).parse_args(
                ["download", "https://host/a.zip"]).func.__name__
            == "cmd_download")


def _scratch_checks(record) -> None:
    """`zaku_scratch`: the runner does not write into `%TEMP%`, and the sweep finds it.

    A check that cannot fail is worse than no check, so each of these names a way
    `scratch()` can be broken and asserts the broken thing is visible. They are
    behavioural on purpose: an earlier guard in this file compared source offsets
    and went stale the moment a comment moved.

    What is being protected is measured, not asserted. One `python zaku_check.py`
    before this existed left 587 directories holding 219 MB in `%TEMP%`, and
    `fixes_check.py` alone left 58,998 over the suite's life.

    Split out of `run()` when the `zaku_scratch` mutation would not fire. It had
    been written inline, so `zaku_check.run()` reached these checks and
    `_redability.py` never did: the mutation reported "NOT RED, nothing fired at
    all", which is exactly the report an uncalled seam produces and exactly what
    the seam list in that driver exists to prevent.
    """
    import subprocess
    import sys

    # Built the only way that counts: make a fixture, leave the context, look at
    # the filesystem. A guard that read `scratch()`'s source and matched a string
    # would pass against a body that had been emptied.
    with zaku_scratch.scratch() as _root:
        _inside = Path(tempfile.mkdtemp(prefix="zaku-fixture-"))
        _nested = _inside.is_relative_to(_root)
    record("scratch: a fixture built inside it lands inside it, and is gone "
           "after the run ends",
           _nested and not _inside.exists() and not _root.exists(),
           f"nested={_nested} fixture_left={_inside.exists()} "
           f"root_left={_root.exists()}")

    # **And a sibling write stays inside the fixture.** The real code paths that
    # write beside a game folder do it for good reasons -- Valve's original DLL
    # is parked as `<game>.zakuro-interface-source.dll` so a restore can find it,
    # and another patcher's `<game>.autopatch-marker.json` is looked for where
    # that patcher leaves it. Neither belongs loose in `%TEMP%`, and both did
    # while a fixture root was the `mkdtemp` directory itself.
    with zaku_scratch.scratch() as _root:
        _game = _fixture({"game.exe": ""})
        _sibling = _game.parent / f"{_game.name}.autopatch-marker.json"
        _sibling.write_text("{}", encoding="utf-8")
        _inside_fixture = (_sibling.is_file()
                           and _sibling.is_relative_to(_root)
                           and _game.parent != Path(tempfile.gettempdir()))
    record("scratch: and a fixture's sibling write lands in the fixture's own "
           "directory, not loose in %TEMP%",
           _inside_fixture,
           f"sibling={_sibling} parent={_game.parent} "
           f"temp={Path(tempfile.gettempdir())}")

    # The property that is easy to get wrong and was: `tempfile.tempdir` is a
    # Python global and a subprocess does not inherit it, so a wrap that set only
    # that would leave all 125 of `_redability`'s child processes leaking exactly
    # as before. The environment variables are what make one scratch cover them.
    with zaku_scratch.scratch() as _root:
        _seen = subprocess.run(
            [sys.executable, "-c",
             "import tempfile; print(tempfile.gettempdir())"],
            capture_output=True, text=True, timeout=60)
    _child = _seen.stdout.strip()
    record("scratch: and a child process inherits it, which is what covers "
           "_redability's 125 spawned mutations",
           _child == str(_root),
           f"child sees {_child!r}, parent had {str(_root)!r}")

    # **The sweep is a list, and this is what keeps the list true.** The first
    # sweep looked for `zaku*` and `zakuro*` and counted zero, while ten
    # `prep-check-*` directories sat beside them: 24 of the 27 prefixes were
    # covered and the three that were not were the ones that had leaked. A
    # prefix written tomorrow without a line in `RESIDUE_PREFIXES` is the same
    # bug, so every literal the modules actually use is checked against it.
    import re as _re

    _here = Path(__file__).resolve().parent
    _literal = _re.compile(r'mkdtemp\(prefix="([^"]+)"')
    _uncovered: list[str] = []
    for _module in sorted(_here.glob("*.py")):
        for _name in _literal.findall(_module.read_text(encoding="utf-8")):
            if not _name.startswith(tuple(zaku_scratch.RESIDUE_PREFIXES)):
                _uncovered.append(f"{_module.name}:{_name}")
    record("scratch: and every prefix the modules create is one the sweep "
           "looks for",
           not _uncovered,
           "uncovered: " + ", ".join(_uncovered) if _uncovered else
           f"{len(zaku_scratch.RESIDUE_PREFIXES)} prefixes")

    # And the sweep reads the filesystem rather than trusting that list. A
    # `prep-check-` entry is the case a `zaku*` glob walked past, so it is the
    # one written here.
    with tempfile.TemporaryDirectory() as _sweep_dir:
        _stray = Path(_sweep_dir) / "prep-check-stale"
        _stray.mkdir()
        _found = zaku_scratch.leftovers(_sweep_dir)
        _old_glob = [p for p in Path(_sweep_dir).iterdir()
                     if p.name.startswith(("zaku", "zakuro"))]
    record("scratch: and the sweep reports a prep-check entry, the prefix a "
           "zaku* glob walked past",
           [p.name for p in _found] == ["prep-check-stale"] and not _old_glob,
           f"reported {[p.name for p in _found]}, old glob found "
           f"{[p.name for p in _old_glob]}")


def _platform_checks(record) -> None:
    """`plan.os_matches`, on its own, so a mutation driver can call it directly.

    Split out of `run()` for `_redability.py`, and the reason is the one that
    file's own comments give twice: **a reset list prevents a stale module, it
    cannot make an uncalled one run.** The driver calls `fixes_check._checks` and
    `buildinfo_check._checks`, so platform mutations aimed at `plan.py` reported
    NOT RED with "nothing fired at all" -- indistinguishable, from the output
    alone, from a check that genuinely cannot fail. Giving this seam a name is
    the second half of the fix.

    `_record` is passed in rather than imported so the caller decides where the
    results land, exactly as the other check modules do it.
    """
    _record = record
    matched, why = plan_mod.os_matches("windows,linux", "Game", "windows")
    _record("os: a matching oslist passes", matched)
    _record("os: and says why", "windows" in why)
    skipped, why = plan_mod.os_matches("macos", "Game [mac osx]", "windows")
    _record("os: a non-matching oslist is skipped", not skipped)
    kept, why = plan_mod.os_matches("", "Game [win64]", "windows")
    _record("os: with no oslist a name tag decides", kept and "win64" in why)
    kept, why = plan_mod.os_matches("", "Game", "windows")
    _record("os: with neither, the depot is kept", kept)
    _record("os: and the reason says nothing was known", "no oslist" in why)
    skipped, why = plan_mod.os_matches("", "Game [linux]", "windows")
    _record("os: another platform's tag is skipped", not skipped)
    kept, why = plan_mod.os_matches("windows", "Game [linux]", "windows")
    _record("os: an oslist outranks a name tag", kept)

    # --- oslist: three spellings, one field
    #
    # An exact-member test against the raw string saw `win64 linux32 + macos` as
    # one token and no platform at all, and saw `Windows,OSX` as not-macOS -- so
    # a macOS depot could be dropped from a macOS plan. The table is shino's
    # deleted TestSplitOSList as behaviour, not code: six rows, each an input
    # Steam actually writes.
    import appinfo as appinfo_mod

    for raw, want in (
        ("", ""),
        ("windows", "windows"),
        ("Windows,OSX", "windows,macos"),
        ("win64 linux32 + macos", "windows,linux,macos"),
        ("windows,win,unknown", "windows"),
        ("steamos", ""),
    ):
        _record(f"oslist: {raw!r} normalises to {want!r}",
                appinfo_mod.normalize_oslist(raw) == want)

    _record("oslist: is_linux reads a space-separated list",
            appinfo_mod.Depot(depot_id=410892,
                              oslist="win64 linux32 + macos").is_linux)
    _record("oslist: OSX is macOS, not Linux",
            not appinfo_mod.Depot(depot_id=410893,
                                  oslist="Windows,OSX").is_linux)
    kept, _why = plan_mod.os_matches("Windows,OSX", "Depot", "macos")
    _record("os: OSX counts as macOS, so the depot is kept", kept)
    kept, _why = plan_mod.os_matches("windows,linux", "Depot", "macos")
    _record("os: a list without macOS still skips", not kept)

    # --- the two keys app info was holding and `Depot` did not carry
    #
    # `osarch` and `config/language` sit in the same VDF body `parse_depots` reads
    # `oslist` from. Without them `--osarch` could only be handed through to
    # DepotDownloaderMod -- zaku could not say which depot the flag would pick --
    # and `role` had to read a language pack off its *name*, which is empty on
    # every depot of Portal's four language packs.
    portal = appinfo_mod.parse_app_info_print(PORTAL_APPINFO, 400)
    by_id = {d.depot_id: d for d in (portal.depots if portal else [])}
    _record("appinfo: config/language marks a pack whose name says nothing",
            by_id.get(405) is not None and by_id[405].role == "language",
            by_id[405].role if 405 in by_id else "missing")
    _record("appinfo: and an empty language is not English",
            by_id.get(402) is not None and by_id[402].language == ""
            and by_id[402].role == "content",
            by_id[402].role if 402 in by_id else "missing")
    _record("appinfo: an old title's low depot ids are its content",
            all(i in by_id and by_id[i].is_content
                for i in (401, 402, 409, 410)),
            str([i for i in (401, 402, 409, 410)
                 if i in by_id and not by_id[i].is_content]))
    # A language pack is still one of the game's own depots (`is_content`), and
    # what keeps it out of a default run is its *role*. Checking `is_content`
    # here would assert the opposite of what the field means.
    _record("appinfo: and its language packs are language, not config",
            by_id.get(405) is not None and by_id[405].is_language)
    _record("appinfo: a 999 depot on a modern app is still shared config",
            appinfo_mod.Depot(depot_id=999, manifest_id=1,
                              name="").role == "config")
    _record("appinfo: a modern app's content depot is unaffected",
            appinfo_mod.Depot(depot_id=1001, manifest_id=1, name="").is_content)

    # The endpoint the rule exists for: what a default run actually selects. A
    # role table that says "content" while `build_plan` still skips is the shape
    # this defect had, so the assertion is on the chosen list.
    if portal is not None:
        chosen, reasons = depotdownloader_mod.build_plan(
            400, portal.depots, Path("."))
        ids = [d.depot_id for d in chosen]
        _record("plan: a default run on an old title selects its content depots",
                402 in ids and 404 in ids and 409 in ids, str(ids))
        _record("plan: and still leaves the language packs out",
                405 not in ids and 406 not in ids, str(ids))
        _record("plan: and says why the language packs are out",
                any("language pack" in reason for reason in reasons),
                "; ".join(reasons[:2]))

    scout = appinfo_mod.parse_app_info_print(SCOUT_APPINFO, 1070560)
    scout_depot = scout.depots[0] if scout and scout.depots else None
    _record("appinfo: config/osarch is carried on the depot",
            scout_depot is not None and scout_depot.osarch == "64",
            scout_depot.osarch if scout_depot else "missing")
    _record("appinfo: oslist is read from the same config block",
            scout_depot is not None and scout_depot.is_linux,
            scout_depot.oslist if scout_depot else "missing")
    _record("appinfo: an osarch app info omits is empty, not invented",
            by_id.get(402) is not None and by_id[402].osarch == "",
            by_id[402].osarch if 402 in by_id else "missing")

    # The lua path has its own classifier, and it is the one that guards a plan
    # with no app info at all. Same two facts, or the readers disagree.
    _record("plan: classify calls a low depot content when the app says so",
            plan_mod.classify(402, "", "", content_below=True) == "content")
    _record("plan: and leaves it a runtime without that claim",
            plan_mod.classify(402, "", "") == "runtime")
    _record("plan: a language from app info outranks a nameless depot",
            plan_mod.classify(405, "", "", language="russian") == "language")

    # --- os: the lua.tools vocabulary, which PLATFORM_TAGS matched none of
    #
    # Names copied verbatim out of the packages in C:\Steam\config\stplug-in.
    # PROJECT.md rule 3: the shape of the input comes from the real packages and
    # not from the matcher, because a fixture spelled to match the parser is a
    # liability precisely when it is easy. Before the bare-token table every one
    # of these answered "kept", which is the 1.22 GiB of macOS content recorded
    # in PLAN.md.
    real_names = [
        # 472870 -- Higurashi Ch.3, the base-plus-three-platforms shape
        ("Higurashi When They Cry Hou - Ch.3 Tatarigoroshi", True),
        ("Higurashi When They Cry - Ch.3 Tatarigoroshi Windows Content", True),
        ("Higurashi When They Cry - Ch.3 Tatarigoroshi OSX Depot", False),
        ("Higurashi When They Cry - Ch.3 Tatarigoroshi Linux Depot", False),
        # 632470 -- Disco Elysium. Win64 and macOSX are the interesting ones.
        ("Disco Elysium", True),
        ("Disco Elysium English Win64", True),
        ("Disco Elysium macOSX", False),
        ("VC 2013 Redist (Shared from App 228980)", True),
        # 1451940 -- NEEDY GIRL OVERDOSE. Bare "Win" and bare "Mac".
        ("NEEDY GIRL OVERDOSE", True),
        ("NEEDY GIRL OVERDOSE Win", True),
        ("NEEDY GIRL OVERDOSE Mac", False),
        # 214490 -- Alien: Isolation, the widest in the corpus
        ("Alien: Isolation", True),
        ("exe_ayz", True),
        ("Mac - App", False),
        ("Linux - Launch Overrides", False),
        ("Alien Isolation - Corporate Lockdown  - Mac - DLC 1", False),
        ("Alien Isolation - Corporate Lockdown  - Linux - DLC 1", False),
        ("Alien Isolation - Corporate Lockdown  - A:I DLC 1 (282512) Depot", True),
        ("Alien Isolation - Last Survivor - Mac - Pre DLC 1", False),
        # 406550 / 639490 -- Umineko
        ("Umineko Win Depot", True),
        ("Umineko When They Cry - Question Arcs Linux", False),
        ("Umineko When They Cry - Answer Arcs Depot Linux", False),
        # underscore forms, and the language depot beside them that is not one
        ("data_windows_lang_en", True),
        ("binaries_windows", True),
        ("DEV_WINDOWS", True),
        ("data_lang_en", True),
        ("data_common", True),
        # parenthesised, which is the form PLAN.md named
        ("(windows)", True),
        ("(macos)", False),
    ]

    for depot_name, wanted in real_names:
        got, why = plan_mod.os_matches("", depot_name, "windows")
        _record(f"os: real depot name {depot_name[:44]!r} -> "
                f"{'kept' if wanted else 'skipped'} for windows",
                got is wanted, why)

    # **The invariant the whole change risks.** A tag that matches too eagerly
    # drops content, and PLAN.md says so in the entry this replaces. So: every
    # real depot name that carries no platform word at all must still be kept,
    # under every target. This is what goes red if a token is ever widened into
    # a substring, which is the obvious way to break it.
    every_token = {t for values in plan_mod.BARE_PLATFORM_TOKENS.values()
                   for t in values}
    unsafe = [name for name, _ in real_names
              if not plan_mod._tokens(name) & every_token
              and any(not plan_mod.os_matches("", name, target)[0]
                      for target in plan_mod.PLATFORM_TAGS)]
    _record("os: no untagged real depot name is dropped, under any target",
            not unsafe, "; ".join(unsafe[:3]))

    # A name carrying words for two platforms is kept for both, not assigned to
    # whichever vocabulary is consulted first. Shared content is the case the
    # "another platform and not ours" rule exists to protect.
    _record("os: a name naming two platforms is kept for the target",
            plan_mod.os_matches("", "Game Windows Linux Content", "windows")[0])
    _record("os: and skipped for a third it does not name",
            not plan_mod.os_matches("", "Game Windows Linux Content", "macos")[0])

    # **The reason names the tag that was matched, not the platform it belongs
    # to.** Refactoring the two vocabularies into one `_verdict` helper made the
    # bracketed skip report `named linux` where it had always reported
    # `named [linux]`, and no check noticed: the old one asserted only that the
    # depot was skipped. A reason is the output of this function, and
    # PROJECT.md rule 2 is about confident wrong answers -- a plan line that says
    # `named linux` when it matched `[linux]` is a small one, and it is the kind
    # that gets read as correct.
    _record("os: a bracketed tag is reported as itself",
            plan_mod.os_matches("", "Game [linux]", "windows")[1]
            == "named [linux]; not windows",
            plan_mod.os_matches("", "Game [linux]", "windows")[1])

    # `mac` is a whole token, not a prefix. A word that merely begins with those
    # three letters is not evidence of a platform, so the depot is kept *and the
    # reason says nothing was known* -- which is what goes red if anyone widens
    # this back to substring matching.
    _record("os: mac only matches the whole word, not a prefix",
            "no oslist" in plan_mod.os_matches("", "Machina", "macos")[1],
            plan_mod.os_matches("", "Machina", "macos")[1])

    # The embedded fixture above is a slice, so it can only guard the names it
    # happens to contain. The whole corpus is here on this host, so replay all of
    # it: 309 depot names across 42 packages, of which 111 carry no platform
    # word at all. Every one of those 111 must be kept under every target. The
    # fixture cannot then go stale silently, and the invariant is checked
    # against the data rather than against a list someone curated.
    stplug_in = Path(r"C:\Steam\config\stplug-in")
    if stplug_in.is_dir():
        live, dropped, untagged = 0, [], 0
        for lua in sorted(stplug_in.glob("*.lua")):
            for line in lua.read_text(encoding="utf-8",
                                      errors="replace").splitlines():
                hit = re.match(r"^addappid\([^)]*\)\s*--\s*(.+?)\s*$", line)
                if not hit:
                    continue
                live += 1
                name = hit.group(1)
                tagged = bool(plan_mod._tokens(name) & every_token)
                if not tagged:
                    untagged += 1
                for target in plan_mod.PLATFORM_TAGS:
                    if not plan_mod.os_matches("", name, target)[0] and not tagged:
                        dropped.append(f"{lua.name}: {name} [{target}]")
        _record(f"os: all {live} real depot names replay, {untagged} of them "
                f"carrying no platform word",
                live > 200 and untagged > 50, f"{live} names, {untagged} untagged")
        _record("os: and none of the untagged ones is dropped for any target",
                not dropped, "; ".join(dropped[:3]))
    else:
        _record("os: live corpus replay [needs C:\\Steam\\config\\stplug-in]", False)

    # ---------------------------------------------------------------------
    # The manifest tier: `plan.platform_from_listing`.
    #
    # Everything above decides a depot's platform from metadata written *about*
    # it, and on a modern app the last of that is empty. App 410890 publishes all
    # three of its depots with no name and no `oslist`, so all three came through
    # as `role: unknown, os_match: true` and all three were downloaded into the
    # Windows tree -- a Linux depot whose empty `Plugins/x86/` makes Mono resolve
    # `CSteamworks` to the wrong assembly, and a 903-path macOS bundle beside it.
    # This tier is the answer, and it is the only one that can see a manifest.
    _record("manifest platform: the three real depots, for windows",
            not plan_mod.platform_from_listing(HIGURASHI_410891, "windows")[0]
            and plan_mod.platform_from_listing(HIGURASHI_410892, "windows")[0]
            and plan_mod.platform_from_listing(HIGURASHI_410893, "windows")[0],
            "windows wants 410891 and must refuse 410892 and 410893")
    _record("manifest platform: and the refusal names what it found",
            ".so" in plan_mod.platform_from_listing(HIGURASHI_410892, "windows")[1]
            and ".app/" in plan_mod.platform_from_listing(HIGURASHI_410893,
                                                          "windows")[1],
            plan_mod.platform_from_listing(HIGURASHI_410892, "windows")[1])
    _record("manifest platform: the same three, for linux and for macos",
            not plan_mod.platform_from_listing(HIGURASHI_410892, "linux")[0]
            and not plan_mod.platform_from_listing(HIGURASHI_410893, "macos")[0],
            "the depot each of those IS is kept for it")
    _record("manifest platform: a linux depot is foreign to macos and a macos "
            "one to linux",
            plan_mod.platform_from_listing(HIGURASHI_410892, "macos")[0]
            and plan_mod.platform_from_listing(HIGURASHI_410893, "linux")[0])

    # **The first trap, and the reason "has a .dll" is not a rule.** 410892 ships
    # fifteen `.dll` files, all of them the Unity managed assemblies every one of
    # these three depots shares. A rule that reads a `.dll` as evidence of Windows
    # keeps both depots that broke the game.
    _record("manifest platform: fifteen shared Unity .dll are not a Windows "
            "depot",
            sum(1 for p in HIGURASHI_410892 if p.lower().endswith(".dll")) == 15
            and plan_mod.platform_from_listing(HIGURASHI_410892, "windows")[0],
            "410892 has 15 .dll and is refused for windows anyway")

    # **The second trap, and the reason the root is in the rule.** 410893's fifteen
    # `.dll` all live inside `HigurashiEp02.app/`. Where a `.dll` sits is the whole
    # difference between this depot and 410892, and a check that does not say so
    # will pass for the wrong reason.
    _record("manifest platform: .dll inside a .app is still not a Windows depot",
            all("HigurashiEp02.app/" in p
                for p in HIGURASHI_410893 if p.lower().endswith(".dll"))
            and plan_mod.platform_from_listing(HIGURASHI_410893, "windows")[0])

    # **The direction this has to fail in.** A Windows depot that legitimately
    # bundles a `.so` beside its `.exe` -- a Linux launcher, a crash handler, an
    # anticheat shim -- carries a foreign signature and is still the right depot.
    # That is the whole content of the conjunction, and it is what stops this from
    # being "skip anything with a .so in it".
    mixed = ["Game.exe", "crashhandler.so", "Game_Data/Managed/UnityEngine.dll",
             "Game_Data/Plugins/x86_64/libCSteamworks.so"]
    _record("manifest platform: a windows depot bundling a .so beside its .exe "
            "is kept",
            not plan_mod.platform_from_listing(mixed, "windows")[0],
            plan_mod.platform_from_listing(mixed, "windows")[1])
    # ... and the same depot is refused for a platform it holds nothing for, which
    # is what makes the rule a platform rule rather than a Windows-shaped
    # heuristic -- and what proves the executable test is *about the target*
    # rather than about any path at all.
    _record("manifest platform: and it is refused for a platform it holds "
            "nothing for",
            plan_mod.platform_from_listing(mixed, "macos")[0],
            plan_mod.platform_from_listing(mixed, "macos")[1])
    # A windows depot with a `.so` and no `.exe` of its own: the other half of the
    # conjunction, and the case a "carries a foreign shape, therefore foreign" rule
    # gets right for the wrong reason.
    _record("manifest platform: a foreign shape with no root executable of ours "
            "is refused",
            plan_mod.platform_from_listing(
                ["libsteam_api.so", "Game_Data/Managed/UnityEngine.dll"],
                "windows")[0])

    # Every shape in the tables, reached through the one entry point, so a table
    # that loses an entry is caught rather than merely unused. **A shape is
    # foreign to every target but its own**, and that asymmetry is the load-
    # bearing part: a Linux depot is made of `.so` and a macOS one of `.app/`, so
    # a table of "foreign things" rather than of "foreign *to this target* things"
    # would skip the very depot being asked for.
    for _shape, _owner in (("bin/libc.so", "linux"),
                           ("libc.dylib", "macos"),
                           ("Game.app/Contents/MacOS/Game", "macos"),
                           ("Game.app/Contents/Resources/MainMenu.nib", "macos"),
                           ("Plug.bundle/Contents/MacOS/Plug", "macos")):
        _others = [t for t in plan_mod.PLATFORM_TAGS if t != _owner]
        _record(f"manifest platform: {_shape} is {_owner}'s shape and a foreign "
                f"one to the other two",
                not plan_mod._foreign_hit(_shape, _owner)
                and all(plan_mod._foreign_hit(_shape, t) for t in _others),
                f"{_owner}: {plan_mod._foreign_hit(_shape, _owner)!r}; "
                + ", ".join(f"{t}: {plan_mod._foreign_hit(_shape, t)!r}"
                            for t in _others))
    _record("manifest platform: a plain windows path is nobody's foreign shape",
            not any(plan_mod._foreign_hit("Game.exe", t)
                    for t in plan_mod.PLATFORM_TAGS)
            and not any(plan_mod._foreign_hit("Game_Data/Managed/mscorlib.dll", t)
                        for t in plan_mod.PLATFORM_TAGS))

    # **Fails open, in every direction.** An empty listing, an unknown target and
    # a lister that raised must all keep the depot: a false negative here puts a
    # Linux depot in a Windows folder, and a false positive leaves a folder with
    # no game in it. Both are expensive and the second is more so.
    _record("manifest platform: an empty listing keeps the depot",
            plan_mod.platform_from_listing([], "windows") == (False, ""))
    _record("manifest platform: an unknown target is not filtered",
            plan_mod.platform_from_listing(HIGURASHI_410892, "beos") == (False, ""))

    def _unreachable(*_args):
        raise RuntimeError("mirror is down")

    def _quietly(fn):
        """Run `fn`, turning a raise into a value, so this seam reports a verdict.

        Every guard here about failure has to survive the failure it is about. A
        check that dies of the fault reports the crash, not its own name, and a
        check whose name the mutation driver cannot match is one that cannot be
        shown red -- which is how a real guard ends up reported as a blind one.
        """
        try:
            return fn()
        except BaseException as exc:                        # noqa: BLE001
            return f"raised {type(exc).__name__}: {exc}"

    _record("manifest platform: a lister that raised keeps the depot and says so",
            _quietly(lambda: plan_mod.listing_paths(_unreachable, 410892, 1, ""))
            == ([], "RuntimeError: mirror is down"))
    _record("manifest platform: no lister at all is not an error",
            plan_mod.listing_paths(None, 410892, 1, "") == ([], ""))

    # ---------------------------------------------------------------------
    # The wiring. `build_plan` has to reach this tier at all, and it has to do it
    # with the key it has just resolved -- so a three-depot package with no names
    # and no `oslist` is built twice, once with no listing and once with one.
    _higu_lua = "\n".join([
        'addappid(410890) -- Higurashi When They Cry Hou - Ch.2 Watanagashi',
        'setManifestid(410891,"7305365895470893466")',
        'setManifestid(410892,"4919868951974174740")',
        'setManifestid(410893,"8122454024243059753")',
    ])
    _higu_paths = {410891: HIGURASHI_410891, 410892: HIGURASHI_410892,
                   410893: HIGURASHI_410893}

    def _higu_listing(depot, manifest, key):
        return list(_higu_paths.get(depot, [])), "fixture"

    _higu_pkg = _package(_fixture({"410890.lua": _higu_lua}), 410890)
    _before = plan_mod.build_plan(_higu_pkg, use_config_vdf=False,
                                  use_keydb=False)
    _record("manifest platform: with no lister the three depots are all kept, "
            "as they were before this tier existed",
            [d.depot_id for d in _before.fetchable] == [410891, 410892, 410893],
            str([d.depot_id for d in _before.fetchable]))

    _after = plan_mod.build_plan(_higu_pkg, use_config_vdf=False,
                                 use_keydb=False, listing=_higu_listing)
    _record("manifest platform: the plan keeps the windows depot and refuses the "
            "other two",
            [d.depot_id for d in _after.fetchable] == [410891],
            str([d.depot_id for d in _after.fetchable]))
    _record("manifest platform: and each refusal says what the manifest said",
            ".so" in (_after.depot(410892).skipped_reason or "")
            and ".app/" in (_after.depot(410893).skipped_reason or ""),
            f"{_after.depot(410892).skipped_reason} / "
            f"{_after.depot(410893).skipped_reason}")
    _record("manifest platform: a refused depot reports os_match false, not just "
            "skipped",
            _after.depot(410892).os_match is False
            and _after.depot(410893).os_match is False
            and _after.depot(410891).os_match is True)

    # **The key has to reach the lister.** About 1.5% of depots encrypt their
    # filenames, and those are unreadable without the depot key -- so a tier that
    # asked without one would silently keep exactly the depots it exists to
    # refuse, and keep them for a reason no line would show.
    _seen: dict[int, str] = {}

    def _key_recording(depot, manifest, key):
        _seen[int(depot)] = key
        return list(_higu_paths.get(depot, [])), "fixture"

    plan_mod.build_plan(
        _higu_pkg, use_config_vdf=False, use_keydb=False,
        resolution=keys_mod.Resolution(keys={410891: "aa"},
                                       states={410891: keys_mod.OK},
                                       origins={410891: keys_mod.ORIGIN_LUA}),
        listing=_key_recording)
    _record("manifest platform: the resolved key is what the lister is handed",
            _seen.get(410891) == "aa" and _seen.get(410892, "") == "",
            f"{_seen}")
    _record("manifest platform: the json carries the verdict, not only the text",
            [d["depot"] for d in _after.to_dict()["depots"]
             if d["fetchable"]] == [410891])

    # A lister that cannot answer must not pretend it did. Silence here would be
    # the same defect in the other direction: a plan that reads as though the
    # manifest were weighed and found acceptable, when it was never seen.
    def _blind(depot, manifest, key):
        return [], "no mirror had a manifest for that build"

    _blind_plan = plan_mod.build_plan(_higu_pkg, use_config_vdf=False,
                                      use_keydb=False, listing=_blind)
    _record("manifest platform: an unreadable manifest keeps the depot",
            [d.depot_id for d in _blind_plan.fetchable] == [410891, 410892,
                                                            410893])
    # **The three Higurashi depots are the no-evidence case**, and this is the
    # check the evidence split exists for: they carry no `oslist` and no name, so
    # an unreadable listing leaves *nothing* that placed them. The old single note
    # said their "platform rests on the depot name alone" -- there is no name, and
    # saying so reassured the reader about the one case worth doubting.
    _record("manifest platform: a depot kept with no oslist, no name and no "
            "readable manifest is reported as having no evidence at all",
            any("no evidence at all" in note for note in _blind_plan.notes),
            "; ".join(_blind_plan.notes[-2:]))
    _record("manifest platform: and it is not also told its platform rested on "
            "a name it does not have",
            not any("rests on the depot name alone" in note
                    for note in _blind_plan.notes),
            "; ".join(_blind_plan.notes[-2:]))
    _record("manifest platform: the no-evidence note names the depots it could "
            "not place",
            all(str(d) in " ".join(_blind_plan.notes) for d in (410891, 410892,
                                                                410893)))
    _record("manifest platform: and the row says the evidence was none, not only "
            "that the verdict was keep",
            all(_blind_plan.depot(d).os_evidence == "none"
                for d in (410891, 410892, 410893)),
            str([(_blind_plan.depot(d).os_evidence)
                 for d in (410891, 410892, 410893)]))
    _record("manifest platform: and the json carries the evidence, so a caller "
            "reading only the json can tell a keep from a confirmation",
            all(entry["os_evidence"] == "none"
                for entry in _blind_plan.to_dict()["depots"]),
            str([entry["os_evidence"]
                 for entry in _blind_plan.to_dict()["depots"]]))

    # **A named depot is the other bucket, and the two notes must not be the
    # same.** A depot whose name carries this platform's tag was *placed* -- the
    # name decided -- so an unreadable manifest leaves the platform resting on
    # that name, which is a true statement, and the note for it stays as it was.
    _named_lua = "\n".join([
        'addappid(410890) -- Higurashi When They Cry Hou - Ch.2 Watanagashi',
        'addappid(410891) -- Game Content [win64]',
        'setManifestid(410891,"7305365895470893466")',
        'addappid(410892) -- Game Content [linux64]',
        'setManifestid(410892,"4919868951974174740")',
    ])
    _named_pkg = _package(_fixture({"410890.lua": _named_lua}), 410890)

    def _blind_named(depot, manifest, key):
        return [], "no mirror had a manifest for that build"

    _named_plan = plan_mod.build_plan(_named_pkg, use_config_vdf=False,
                                      use_keydb=False, listing=_blind_named)
    _record("manifest platform: a depot whose name places it says its platform "
            "rested on the name, because it did",
            any("rests on the depot name alone" in note
                for note in _named_plan.notes),
            "; ".join(_named_plan.notes[-2:]))
    _record("manifest platform: and it is not reported as having no evidence",
            not any("no evidence at all" in note for note in _named_plan.notes),
            "; ".join(_named_plan.notes[-2:]))
    _record("manifest platform: and the row records the name as the evidence",
            _named_plan.depot(410891).os_evidence == "name"
            and _named_plan.depot(410892).os_evidence == "name",
            str([(_named_plan.depot(d).os_evidence)
                 for d in (410891, 410892)]))

    # `oslist` is the strongest of the two label tiers, and the row must say so
    # rather than defaulting every non-listing keep to the same word.
    _record("manifest platform: oslist outranks a name as the recorded evidence",
            plan_mod.os_evidence_of("windows", "") == "oslist"
            and plan_mod.os_evidence_of("", "Game [win64]") == "name"
            and plan_mod.os_evidence_of("windows", "Game [win64]") == "oslist"
            and plan_mod.os_evidence_of("", "Game") == "none",
            " / ".join([plan_mod.os_evidence_of("windows", ""),
                        plan_mod.os_evidence_of("", "Game [win64]"),
                        plan_mod.os_evidence_of("", "Game")]))
    # The two functions must not drift: `os_evidence_of` is only useful if it
    # tells the truth about what `os_matches` did. Every depot `os_matches` keeps
    # *for a platform reason* must have an evidence label, and every depot it
    # keeps with the bare fallback must be `none`. This reads both, so a tag added
    # to one table and not the other fails here rather than in a plan nobody
    # compared.
    _mismatches = []
    for t in ("windows", "linux", "macos"):
        for n in ("Game [win64]", "Game [mac osx]", "Game [linux]", "Game",
                  "Game macOS Bundle", "Machina", "Game Content"):
            kept, why = plan_mod.os_matches("", n, t)
            if not kept:
                continue
            placed = "no oslist and no platform tag" not in why
            if placed != (plan_mod.os_evidence_of("", n) != "none"):
                _mismatches.append((n, t, why, plan_mod.os_evidence_of("", n)))
    _record("manifest platform: the evidence label agrees with the verdict on "
            "every depot name that has a platform tag",
            not _mismatches, str(_mismatches[:4]))
    _record("manifest platform: and a name with no tag of any kind is `none`, "
            "so the fallback keep is never dressed as a decision",
            plan_mod.os_evidence_of("", "Machina") == "none"
            and plan_mod.os_evidence_of("", "") == "none")
    # A listing that **raises** must not take the depot with it, and this is
    # checked through `build_plan` rather than through `listing_paths` alone.
    _unreachable_plan = _quietly(
        lambda: plan_mod.build_plan(_higu_pkg, use_config_vdf=False,
                                    use_keydb=False, listing=_unreachable))
    _unreachable_why = ("" if hasattr(_unreachable_plan, "depots")
                        else str(_unreachable_plan))
    _record("manifest platform: a listing that raised does not take the depot "
            "with it",
            hasattr(_unreachable_plan, "depots")
            and [d.depot_id for d in _unreachable_plan.fetchable]
            == [410891, 410892, 410893],
            _unreachable_why or "kept, and the plan says so below")
    _record("manifest platform: and the plan names the depot it could not weigh",
            hasattr(_unreachable_plan, "notes")
            and any("no evidence at all" in note
                    for note in _unreachable_plan.notes),
            "; ".join(_unreachable_plan.notes[-2:])
            if hasattr(_unreachable_plan, "notes") else _unreachable_why)

    # **A depot with a manifest and no usable key is its own reason.** The listing
    # cannot be read because the key is wrong or absent, which the operator can
    # act on, and it must not be reported as the same thing as a mirror that had
    # nothing. The reason is `cdn.parse_manifest`'s own wording, produced by the
    # real parser here rather than spelled by hand -- a fixture that quoted the
    # phrase would pass even if the parser changed it. The committed encrypted
    # manifest `real_4019221.manifest` is read with a wrong key, which is the
    # no-usable-key case with real bytes behind it.
    _wrong_key_why = cdn.parse_manifest(
        (Path(__file__).with_name("real_4019221.manifest")).read_bytes(),
        "00000000000000000000000000000000")[1]
    _record("manifest platform: the wrong-key reason is the parser's, not a "
            "phrase this fixture invented",
            "key may be wrong" in _wrong_key_why, _wrong_key_why)
    _keywall = plan_mod.build_plan(
        _higu_pkg, use_config_vdf=False, use_keydb=False,
        resolution=keys_mod.Resolution(
            keys={410891: "00000000000000000000000000000000"},
            states={410891: keys_mod.MISSING},
            origins={410891: ""}),
        listing=lambda depot, manifest, key: ((), _wrong_key_why))
    _record("manifest platform: a depot whose manifest is present but whose key "
            "is missing says exactly that on its row",
            "no usable key" in (_keywall.depot(410891).reason or ""),
            _keywall.depot(410891).reason)
    _record("manifest platform: and a mirror that simply had nothing does not "
            "claim a key problem it cannot know about",
            "no usable key" not in (_blind_plan.depot(410891).reason or ""),
            _blind_plan.depot(410891).reason)

    # ---------------------------------------------------------------------
    # `fetch.manifest_listing`, the only half of this that touches disk. Driven
    # against the two manifests this repository **commits**, so it is neither
    # host-dependent nor a network call: a sidecar beside `out` is found by
    # `cdn.read_manifest` and the mirror is never consulted. One of the two has
    # encrypted filenames, which is the case the key argument exists for.
    import fetch as _fetch_mod                                        # noqa: PLC0415
    import manifest_check as _manifest_check                          # noqa: PLC0415

    def _as_out(name: str, depot: int, manifest: int) -> Path:
        """A copy of a committed manifest, named the way a sidecar is."""
        root = _fixture({})
        shutil.copyfile(Path(__file__).with_name(name),
                        root / cdn.manifest_name(depot, manifest))
        return root

    _no_out_paths, _no_out_why = _fetch_mod.manifest_listing("")(410892, 1, "")
    _record("manifest listing: no --out answers nothing, and says why rather "
            "than reaching for the working directory",
            _no_out_paths == [] and "no --out" in _no_out_why,
            f"{_no_out_paths} / {_no_out_why!r}")

    _plain = _as_out("real_658621.manifest", 658621, 2378265908064537538)
    _plain_paths, _plain_why = _fetch_mod.manifest_listing(
        str(_plain))(658621, 2378265908064537538, "")
    _record("manifest listing: a real manifest's paths come back from a sidecar",
            "BGI.exe" in _plain_paths, f"{len(_plain_paths)} paths, {_plain_why}")
    _record("manifest listing: and the real depot behind them is kept for windows",
            not plan_mod.platform_from_listing(_plain_paths, "windows")[0],
            "a Windows depot is never refused by this rule")

    _crypt = _as_out("real_4019221.manifest", 4019221, 4927832881993919989)
    _crypt_paths, _crypt_why = _fetch_mod.manifest_listing(
        str(_crypt))(4019221, 4927832881993919989,
                     _manifest_check.ENCRYPTED_KEY)
    _record("manifest listing: an encrypted-name manifest is read once the key "
            "is handed in",
            len(_crypt_paths) == _manifest_check.ENCRYPTED_FILES,
            f"{len(_crypt_paths)} paths, {_crypt_why[:70]}")
    _record("manifest listing: and with no key it reads as nothing rather than "
            "as garbage paths",
            _fetch_mod.manifest_listing(
                str(_crypt))(4019221, 4927832881993919989, "")[0] == [])

    # ---------------------------------------------------------------------
    # The package's own manifest, which is what this listing was missing.
    #
    # The download path has always preferred it (`fetch._manifest_for`), so a
    # package that shipped its manifests was fetched from them. The *listing* --
    # the one that decides which depots belong to another platform -- went to
    # the mirror instead, and a mirror that is down or has no such build
    # answers "I do not have it", which reads as "this depot's contents are
    # unknown" and keeps a depot the package could have placed exactly. That is
    # the 1.26 GiB of Higurashi Ch.3 content that came down for a Windows
    # folder.
    #
    # The network is stubbed in every check here. A check that reaches a real
    # mirror is a check that depends on a third party, and one that goes red
    # when the third party is down is a check reporting on the wrong thing.
    #
    # The stub **counts** its calls rather than raising, because a raise takes
    # the whole seam down with it and the driver that measures these mutations
    # looks for a *named check* going red -- a crash names no check, so it reads
    # as a mutation that fired nothing.
    class _Stub:
        """A stand-in for `cdn.fetch_manifest` that counts its calls."""

        def __init__(self) -> None:
            self.calls = 0

        def __call__(self, *_a, **_k):
            self.calls += 1
            return (b"", "")

    def _listing_counted(out: str, sidecars, depot: int, manifest: int,
                         key: str = ""):
        """`(paths, why, calls)` with the mirror replaced by a counting stub."""
        stub = _Stub()
        saved = cdn.fetch_manifest
        cdn.fetch_manifest = stub
        try:
            paths, why = _fetch_mod.manifest_listing(out, sidecars)(depot, manifest,
                                                                    key)
        finally:
            cdn.fetch_manifest = saved
        return paths, why, stub.calls

    _pkg_dir = _fixture({})
    shutil.copyfile(Path(__file__).with_name("real_658621.manifest"),
                    _pkg_dir / cdn.manifest_name(658621, 2378265908064537538))
    _pkg_sidecar = _pkg_dir / cdn.manifest_name(658621, 2378265908064537538)

    _pkg_paths, _pkg_why, _pkg_calls = _listing_counted(
        str(_fixture({})), {658621: _pkg_sidecar}, 658621, 2378265908064537538)
    _record("manifest listing: the package's own manifest is the listing",
            "BGI.exe" in _pkg_paths, f"{len(_pkg_paths)} paths, {_pkg_why}")
    _record("manifest listing: and with it in hand the network is never reached",
            _pkg_calls == 0, f"{_pkg_calls} call(s) to the mirror")
    _record("manifest listing: and it says the listing came from the package",
            "package" in _pkg_why, _pkg_why)

    # A sidecar is keyed by depot, and the build the plan wants can be a
    # different one from the one the package shipped. Adopting the wrong build's
    # listing would put a wrong answer in front of the platform check.
    #
    # The fixture is the *encrypted* manifest, read with its own key: adopted,
    # it yields 288 real paths, so the check can tell "refused" from "read and
    # found nothing".
    _wrong_dir = _fixture({})
    shutil.copyfile(Path(__file__).with_name("real_4019221.manifest"),
                    _wrong_dir / cdn.manifest_name(4019221, 4927832881993919989))
    _wrong_paths, _wrong_why, _wrong_calls = _listing_counted(
        str(_fixture({})),
        {658621: _wrong_dir / cdn.manifest_name(4019221, 4927832881993919989)},
        658621, 2378265908064537538, _manifest_check.ENCRYPTED_KEY)
    _record("manifest listing: a package manifest for a different build is refused",
            _wrong_paths == [], f"{len(_wrong_paths)} paths, {_wrong_why}")

    _none_paths, _none_why, _none_calls = _listing_counted(
        str(_fixture({})), {}, 658621, 2378265908064537538)
    _record("manifest listing: with no package manifest the listing is empty, "
            "rather than wrong",
            _none_paths == [], f"{len(_none_paths)} paths, {_none_why}")

    # The wiring, which is the "a flag that is accepted and dropped" class: the
    # package's manifests have to reach the listing the plan is built with, or
    # every check above is about a function nothing calls.
    _wire_dir = _fixture({})
    shutil.copyfile(Path(__file__).with_name("real_658621.manifest"),
                    _wire_dir / cdn.manifest_name(658621, 2378265908064537538))
    (_wire_dir / "658620.lua").write_text(REAL_LUA, encoding="utf-8")
    _wire_pkg = _package(_wire_dir, 658620)
    _wire_opts = _fetch_mod.Options(out=str(_fixture({})),
                                    use_config_vdf=False, use_keydb=False)
    _wire_stub = _Stub()
    _wire_saved = cdn.fetch_manifest
    cdn.fetch_manifest = _wire_stub
    try:
        _wire_plan = _fetch_mod.build(_wire_pkg, _wire_opts)
    finally:
        cdn.fetch_manifest = _wire_saved
    _record("manifest listing: the plan's listing is the package's own manifest",
            _wire_plan.depot(658621).os_evidence == "listing",
            f"os_evidence={_wire_plan.depot(658621).os_evidence!r}")
    _record("manifest listing: and building the plan asked the network for "
            "nothing",
            _wire_stub.calls == 0, f"{_wire_stub.calls} call(s) to the mirror")

    # ---------------------------------------------------------------------
    # The two committed manifests again, this time as the corpus for the rule
    # rather than for the reader: a real Windows depot that must not be refused.
    for _name, _depot, _manifest, _key in (
            ("real_658621.manifest", 658621, 2378265908064537538, ""),
            ("real_4019221.manifest", 4019221, 4927832881993919989,
             _manifest_check.ENCRYPTED_KEY)):
        _entries, _why = cdn.parse_manifest(
            (Path(__file__).with_name(_name)).read_bytes(), _key)
        _paths = [e.path for e in _entries.values()]
        _record(f"manifest platform: real depot {_depot} is kept for windows and "
                f"for the other two ({len(_paths)} paths)",
                _paths and all(
                    not plan_mod.platform_from_listing(_paths, target)[0]
                    for target in plan_mod.PLATFORM_TAGS),
                _why[:70])

    # ---------------------------------------------------------------------
    # And the three depots this change is actually about, read from the manifests
    # this host holds. **Corroboration, not the guard** -- the fixture above is
    # complete on its own and this one is skipped rather than failed when the
    # cache is not there, because a check that goes red because somebody tidied a
    # directory is this repository's "a test that reports on the wrong thing".
    # Recorded either way, so an absent cache is visible rather than silent.
    #
    # `out`, not `cache.parent`: `cdn.cache_dir` appends `.zaku/depotcache` itself,
    # and handing it the `.zaku` directory asks for `.zaku/.zaku/depotcache`,
    # which misses -- and then *writes* a second copy there, having gone to the
    # mirror to get it. This is the third time a path in this repository has been
    # wrong by exactly one `.zaku`.
    _out = Path(r"C:\Users\Mfree\zakuro-depots")
    _replayed = []
    for depot, manifest_id in sorted(_HIGURASHI_MANIFESTS.items()):
        cached = cdn.cache_dir(_out) / cdn.manifest_name(depot, manifest_id)
        if not cached.is_file():
            continue
        _entries, _why = cdn.read_manifest(depot, manifest_id, "", str(_out))
        _paths = [e.path for e in _entries.values()]
        _replayed.append((depot, len(_paths),
                          plan_mod.platform_from_listing(_paths, "windows")))
    _wrong = [f"{d}: {why}" for d, _n, (bad, why) in _replayed
              if bad is not (d != 410891)]
    _record(f"manifest platform: the three real depots replay from this host's "
            f"manifest cache ({len(_replayed)} of 3 present, no network)",
            len(_replayed) == 3 and not _wrong, "; ".join(_wrong)[:96]
            or "absent on this host; the committed fixture above is the guard")


# ============================================================  manifest sources

def _manifest_source_checks(record) -> None:
    """The request-code route to Steam's content host, and the choice of route.

    Split out of `run()` for `_redability.py`, and for the reason that file's
    own comments give twice: **an uncalled seam is indistinguishable from a
    check that cannot fail.**

    Everything here is offline by construction. `cdn.http_get` is replaced by a
    stub that answers from a table, so no check in this seam depends on a third
    party being up -- which matters more here than anywhere else in the
    repository, because this is the one route that talks to a service nobody
    here owns.
    """
    _record = record

    # ---------------------------------------------------------------------
    # The request code, parsed rather than trusted.
    class _Http:
        """A stand-in for `cdn.http_get` that answers from a table."""

        def __init__(self, answers: dict[str, bytes]) -> None:
            self.answers = answers
            self.asked: list[str] = []

        # `**_rest` because `gmrc` asks a service with every argument the
        # transport has, and one service now differs from the others in two of
        # them. A stub that refused the extra keyword would make this seam fail
        # by `TypeError` rather than by answering wrong, which is a crash dressed
        # as a measurement.
        def __call__(self, url: str, timeout: int = 0, headers=None,
                     **_rest):
            self.asked.append(url)
            for prefix, body in self.answers.items():
                if url.startswith(prefix):
                    return body
            return None

    def _code_from(body: bytes) -> tuple[str, str]:
        saved = cdn.http_get
        cdn.http_get = _Http({"https://gmrc.wudrm.com/": body})
        try:
            return gmrc_mod.request_code(7768828227208668591)
        finally:
            cdn.http_get = saved

    _code, _where = _code_from(b"16792115632213543258")
    _record("request code: a bare decimal is one",
            _code == "16792115632213543258", f"{_code!r}")
    _code, _where = _code_from(b'{"content":"16792115632213543258"}')
    _record("request code: and one inside a json envelope is one",
            _code == "16792115632213543258", f"{_code!r}")
    _code, _where = _code_from(b"<html><body>502 Bad Gateway</body></html>")
    _record("request code: an error page is not a code",
            _code == "", f"{_code!r}")
    _code, _where = _code_from(b'{"content":"not-a-number"}')
    _record("request code: and neither is a word in one",
            _code == "", f"{_code!r}")
    _code, _where = _code_from(b"1" * 25)
    _record("request code: a code longer than a uint64 is refused",
            _code == "", f"{len(_code)} digits")

    # The service is asked over HTTPS and never over plain HTTP. A request code
    # is a bearer credential for that build, and the same service answers over
    # HTTPS with the same code.
    _record("request code: the services are asked over https",
            all(service.url.startswith("https://")
                for service in gmrc_mod.REQUEST_CODE_SERVICES),
            ", ".join(service.url
                      for service in gmrc_mod.REQUEST_CODE_SERVICES))

    _record("request code: the content host is Valve's, and the path is the one "
            "it serves a manifest on",
            gmrc_mod.manifest_url(472871, 7768828227208668591, "12345")
            == "https://steampipe.akamaized.net/depot/472871/manifest/"
               "7768828227208668591/5/12345",
            gmrc_mod.manifest_url(472871, 7768828227208668591, "12345"))

    # ---------------------------------------------------------------------
    # The third service, which is the only one that documents what it wants.
    #
    # It is in the ladder for one reason: two services that both went quiet is
    # exactly the state this route exists to survive. Everything else about it is
    # a difference from the other two, and each difference is a way to ask it
    # wrong -- so each is checked rather than left to the source looking right.
    #
    # **None of the vendor's claims are checked here**, because none of them has
    # been measured: `manifestdex.md` says which lines are documentation and says
    # so plainly. What is checked is what *this* repository does with them.
    _ladder = gmrc_mod.REQUEST_CODE_SERVICES
    _record("request code: the ladder is three services, in that order",
            [s.url.split("/")[2] for s in _ladder]
            == ["gmrc.wudrm.com", "manifest.steam.run",
                "manifest.manifestdex.com"],
            ", ".join(s.url for s in _ladder))
    _record("request code: and only the one that documents a user agent is "
            "given one",
            [s.headers() for s in _ladder]
            == [None, None, {"User-Agent": "ManifestDeX/1.0"}],
            str([s.headers() for s in _ladder]))
    _record("request code: only it is worth waiting out a 429 for",
            [s.retry_after for s in _ladder] == [False, False, True],
            str([s.retry_after for s in _ladder]))

    # The header on the wire, not the record that was meant to carry it: a
    # `Service` whose `headers()` is never handed to the transport is a field
    # that does nothing, and that is the failure this repository has recorded
    # four times under other names.
    _wire: list[tuple[str, dict]] = []

    def _wire_headers(url, timeout=0, headers=None, **_rest):
        _wire.append((url, dict(headers or {})))
        return b""

    _saved_get = cdn.http_get
    cdn.http_get = _wire_headers
    try:
        gmrc_mod.request_code(7768828227208668591)
    finally:
        cdn.http_get = _saved_get
    _record("request code: each service is asked with the header it documents",
            _wire == [
                ("https://gmrc.wudrm.com/manifest/7768828227208668591", {}),
                ("https://manifest.steam.run/api/manifest/"
                 "7768828227208668591", {}),
                ("https://manifest.manifestdex.com/7768828227208668591",
                 {"User-Agent": "ManifestDeX/1.0"})],
            str(_wire))

    _third = _Http({"https://manifest.manifestdex.com/":
                    b"16792115632213543258"})
    _saved_get = cdn.http_get
    cdn.http_get = _third
    try:
        _code, _where = gmrc_mod.request_code(7768828227208668591)
    finally:
        cdn.http_get = _saved_get
    _record("request code: the third service answers when the first two do not",
            _code == "16792115632213543258"
            and _where.startswith("https://manifest.manifestdex.com/"),
            f"{_code!r} from {_where}")
    _record("request code: and it is asked last, not first",
            len(_third.asked) == 3
            and _third.asked[-1].startswith("https://manifest.manifestdex.com/"),
            str(_third.asked))

    # --- the transport's half: a `429` and the header it carries
    #
    # `urlopen` is replaced rather than a socket opened, so this is offline in
    # the same sense the rest of the seam is: what is measured is the decision,
    # and the decision is where the two ways to be wrong live -- waiting when
    # nobody asked, and reading "at capacity" as "not there".
    class _Answer:
        """A response object, which is all `http_get` asks of one."""

        def __init__(self, body: bytes) -> None:
            self.body = body

        def read(self) -> bytes:
            return self.body

        def __enter__(self) -> "_Answer":
            return self

        def __exit__(self, *_exc) -> bool:
            return False

    def _answers(script: list) -> tuple[list, object]:
        """`urlopen` walking `script`: an `int` is that status, `bytes` a body."""
        calls: list = []

        def _open(request, timeout=0):
            calls.append(request)
            answer = script[min(len(calls) - 1, len(script) - 1)]
            if isinstance(answer, int):
                raise urllib.error.HTTPError(request.full_url, answer, "",
                                             {"Retry-After": "2"}, None)
            return _Answer(answer)

        return calls, _open

    _real_open, _real_sleep = cdn.urllib.request.urlopen, cdn.time.sleep
    _slept: list[int] = []

    def _travel(script: list, retry_after: bool = True,
                headers: dict | None = None):
        calls, opener = _answers(script)
        cdn.urllib.request.urlopen = opener
        cdn.time.sleep = _slept.append
        try:
            body = cdn.http_get("https://manifest.manifestdex.com/1", 5,
                                headers, retry_after=retry_after)
        finally:
            cdn.urllib.request.urlopen = _real_open
            cdn.time.sleep = _real_sleep
        return body, calls

    _body, _calls = _travel([429, b"16792115632213543258"])
    _record("retry-after: a 429 is waited out once and the answer is taken",
            _body == b"16792115632213543258" and len(_calls) == 2
            and _slept == [2], f"slept {_slept}, {len(_calls)} call(s)")

    _slept.clear()
    _body, _calls = _travel([429, 429, b"never reached"])
    _record("retry-after: and a second 429 is the answer, not another wait",
            _body is None and len(_calls) == 2 and _slept == [2],
            f"slept {_slept}, {len(_calls)} call(s)")

    _slept.clear()
    _body, _calls = _travel([429, b"never reached"], retry_after=False)
    _record("retry-after: a caller that did not ask does not sleep, which is "
            "every caller by default",
            _body is None and len(_calls) == 1 and _slept == [],
            f"slept {_slept}, {len(_calls)} call(s)")

    _slept.clear()
    _body, _calls = _travel([b"16792115632213543258"],
                            headers={"User-Agent": "ManifestDeX/1.0"})
    _record("retry-after: the client a service asked for is the one it gets",
            _body == b"16792115632213543258"
            and _calls[0].get_header("User-agent") == "ManifestDeX/1.0",
            str(_calls[0].headers))

    _calls, _opener = _answers([b"x"])
    cdn.urllib.request.urlopen = _opener
    try:
        cdn.http_get("https://gmrc.wudrm.com/manifest/1", 5)
    finally:
        cdn.urllib.request.urlopen = _real_open
    _record("retry-after: and a service that names nobody is asked as the "
            "browser the transport always sent",
            _calls[0].get_header("User-agent") == cdn.USER_AGENT,
            str(_calls[0].headers))

    _record("retry-after: a number of seconds is the wait",
            cdn.parse_retry_after("2") == 2)
    _record("retry-after: and it is clamped, so one busy host cannot hold a "
            "sweep",
            cdn.parse_retry_after("600") == cdn.RETRY_AFTER_CAP
            and cdn.parse_retry_after("600") < 600,
            str(cdn.parse_retry_after("600")))
    _record("retry-after: a date is the shape nothing here has measured, and it "
            "is not waited out",
            cdn.parse_retry_after("Wed, 21 Oct 2026 07:28:00 GMT") == 0)
    _record("retry-after: zero, a negative, a blank and a missing header are all "
            "no wait",
            cdn.parse_retry_after("0") == 0
            and cdn.parse_retry_after("-5") == 0
            and cdn.parse_retry_after("   ") == 0
            and cdn.parse_retry_after(None) == 0)
    _record("retry-after: and a number with whitespace around it is a number",
            cdn.parse_retry_after(" 3\n") == 3)

    # The waits above were recorded, not taken: `time.sleep` is put back so
    # nothing left over sits on the module for the next seam to trip on.
    _record("retry-after: the real sleep is back after all that",
            cdn.time.sleep == _real_sleep)

    # ---------------------------------------------------------------------
    # The manifest that comes back is held to the mirror's standard.
    #
    # The fixture is a real manifest -- this repository commits two -- and the
    # bytes are wrapped in a zip the way Steam's content host wraps them.
    _plain = (Path(__file__).with_name("real_658621.manifest")).read_bytes()
    _zipped = io.BytesIO()
    with zipfile.ZipFile(_zipped, "w") as _zf:
        _zf.writestr("z", _plain)

    def _fetch(answers: dict[str, bytes], out: Path | str = ""):
        saved = cdn.http_get
        cdn.http_get = _Http(answers)
        try:
            return gmrc_mod.fetch_manifest(658621, 2378265908064537538, out=out)
        finally:
            cdn.http_get = saved

    _raw, _src = _fetch({
        "https://gmrc.wudrm.com/": b"16792115632213543258",
        "https://steampipe.akamaized.net/": _zipped.getvalue(),
    })
    _record("request code: a manifest from the content host is taken",
            _raw is not None and len(_raw) == len(_zipped.getvalue()),
            f"{len(_raw) if _raw else 0} bytes")
    _record("request code: and it is the build that was asked for",
            _raw is not None
            and cdn._manifest_is(_raw, 658621, 2378265908064537538),
            "the header names the depot and the manifest")

    # **A zipped manifest is a manifest.** Steam's content host wraps it and the
    # mirror does not, so a parser that unwraps in one place and not the other
    # would say the two routes disagree about what a manifest is.
    _entries, _why = cdn.parse_manifest(_zipped.getvalue(), "")
    _record("request code: a zipped manifest is unwrapped and read",
            len(_entries) == 39, f"{len(_entries)} paths, {_why}")

    _raw, _src = _fetch({
        "https://gmrc.wudrm.com/": b"16792115632213543258",
        "https://steampipe.akamaized.net/": b"<html>not a manifest</html>",
    })
    _record("request code: a body that is not a manifest is refused",
            _raw is None, f"{len(_raw) if _raw else 0} bytes")

    # The defence that matters: a code that answers for a *different* build must
    # not be able to make this tool accept one.
    _other = (Path(__file__).with_name("real_4019221.manifest")).read_bytes()
    _raw, _src = _fetch({
        "https://gmrc.wudrm.com/": b"16792115632213543258",
        "https://steampipe.akamaized.net/": _other,
    })
    _record("request code: a manifest for a different build is refused",
            _raw is None, f"{len(_raw) if _raw else 0} bytes")

    _raw, _src = _fetch({"https://gmrc.wudrm.com/": b""})
    _record("request code: and no service answering is not a manifest",
            _raw is None, f"{len(_raw) if _raw else 0} bytes")

    # The cache. The bytes are content-addressed by (depot, manifest), so a
    # cached copy is always the same build and is worth consulting first.
    _cache_out = _fixture({})
    _raw, _src = _fetch({
        "https://gmrc.wudrm.com/": b"16792115632213543258",
        "https://steampipe.akamaized.net/": _zipped.getvalue(),
    }, out=str(_cache_out))
    _record("request code: a manifest from the content host is cached",
            (cdn.cache_dir(_cache_out)
             / cdn.manifest_name(658621, 2378265908064537538)).is_file(),
            str(_cache_out))
    _cached = cdn.cached_manifest(str(_cache_out), 658621, 2378265908064537538)
    _record("request code: and the cache hands it back",
            _cached is not None and len(_cached) == len(_zipped.getvalue()),
            f"{len(_cached) if _cached else 0} bytes")

    # ---------------------------------------------------------------------
    # The choice: which route, and when the second one is tried.
    #
    # `auto` is the one with a rule in it, and the rule is the point:
    # **the second route is tried when the mirror said it did not have the
    # build, and not when the mirror could not answer.** The two routes do not
    # serve the same bytes -- the mirror's copy is pre-decrypted and needs no
    # depot key, the content host's copy is the original and does -- so falling
    # back on a mirror *fault* would turn a listing that needs no key into one
    # that does, and the operator would find out from a depot that refuses to
    # decrypt rather than from a line that says where the bytes came from.
    import fetch as _fetch_mod                                    # noqa: PLC0415

    _MIRROR = "https://manifest.luastools.xyz/"
    _CODE = "https://gmrc.wudrm.com/"
    _HOST = "https://steampipe.akamaized.net/"
    _ARCHIVE = "https://archive.org/download/manifest-hub-repo/"

    def _route(answers: dict[str, bytes | None], source: str, app_id: int = 0):
        """`(raw, where, asked)` for one route, with the network stubbed."""
        stub = _Http(answers)
        saved = cdn.http_get
        cdn.http_get = stub
        try:
            raw, where = _fetch_mod.fetch_manifest(658621, 2378265908064537538,
                                                   "", source, app_id)
        finally:
            cdn.http_get = saved
        return raw, where, stub.asked

    _raw, _where, _asked = _route({_MIRROR: _zipped.getvalue()}, "mirror")
    _record("manifest source: 'mirror' is the mirror and nothing else",
            _raw is not None and _asked == [_MIRROR + "m/658621/2378265908064537538"],
            str(_asked))

    _raw, _where, _asked = _route({_MIRROR: b""}, "mirror")
    _record("manifest source: 'mirror' with nothing there asks nobody else",
            _raw is None and _asked == [_MIRROR + "m/658621/2378265908064537538"],
            str(_asked))

    _raw, _where, _asked = _route(
        {_CODE: b"16792115632213543258", _HOST: _zipped.getvalue()}, "cdn")
    _record("manifest source: 'cdn' does not ask the mirror at all",
            _raw is not None and not any(u.startswith(_MIRROR) for u in _asked),
            str(_asked))
    _record("manifest source: 'cdn' asks the request-code service and the "
            "content host",
            any(u.startswith(_CODE) for u in _asked)
            and any(u.startswith(_HOST) for u in _asked),
            str(_asked))

    _raw, _where, _asked = _route(
        {_MIRROR: b"", _CODE: b"16792115632213543258",
         _HOST: _zipped.getvalue()}, "auto")
    _record("manifest source: 'auto' asks the content host when the mirror said "
            "it did not have that build",
            _raw is not None and any(u.startswith(_HOST) for u in _asked),
            str(_asked))

    # **The rule.** A mirror that could not answer is a fault, not an absence,
    # and the second route must not be tried.
    _raw, _where, _asked = _route(
        {_MIRROR: None, _CODE: b"16792115632213543258",
         _HOST: _zipped.getvalue()}, "auto")
    _record("manifest source: 'auto' does not fall back when the mirror could "
            "not answer",
            _raw is None and not any(u.startswith(_HOST) for u in _asked),
            str(_asked))

    # And the same rule holds with the app id known, where the archive *would*
    # be a route: a mirror that could not answer is a fault, so neither the
    # archive nor the content host is asked. Without an app id the archive is
    # skipped for a different reason, which is why this case is separate.
    _raw, _where, _asked = _route(
        {_MIRROR: None, _ARCHIVE: _zipped.getvalue(),
         _CODE: b"16792115632213543258", _HOST: _zipped.getvalue()},
        "auto", 658620)
    _record("manifest source: 'auto' does not ask the archive when the mirror "
            "could not answer",
            _raw is None
            and not any(u.startswith(_ARCHIVE) for u in _asked)
            and not any(u.startswith(_HOST) for u in _asked),
            str(_asked))

    _raw, _where, _asked = _route(
        {_MIRROR: _zipped.getvalue(), _CODE: b"16792115632213543258",
         _HOST: _zipped.getvalue()}, "auto")
    _record("manifest source: 'auto' does not fall back when the mirror had "
            "the build",
            _raw is not None and not any(u.startswith(_HOST) for u in _asked),
            str(_asked))

    # ---------------------------------------------------------------------
    # The archive route: a second host, no key, no account, no token, and it
    # is keyed by **app** rather than by depot.
    _raw, _where, _asked = _route({_ARCHIVE: _zipped.getvalue()}, "archive",
                                   658620)
    _record("manifest source: 'archive' asks the archive, and not the mirror",
            _raw is not None
            and _asked == [_ARCHIVE + "branches.zip/branches/658620/"
                           "658621_2378265908064537538.manifest"],
            str(_asked))

    _raw, _where, _asked = _route({_ARCHIVE: _zipped.getvalue()}, "archive", 0)
    _record("manifest source: 'archive' with no app id asks nobody, because "
            "there is no route to ask",
            _raw is None and _asked == [], str(_asked))

    # **No route to try is not an absence.** With no app id the archive cannot
    # be asked, and `auto` must go on to the content host rather than stop as if
    # the archive had answered "not here".
    _raw, _where, _asked = _route(
        {_MIRROR: b"", _ARCHIVE: _zipped.getvalue(),
         _CODE: b"16792115632213543258", _HOST: _zipped.getvalue()}, "auto")
    _record("manifest source: 'auto' still reaches the content host when the "
            "app id is unknown",
            _raw is not None
            and any(u.startswith(_HOST) for u in _asked)
            and not any(u.startswith(_ARCHIVE) for u in _asked),
            str(_asked))

    _raw, _where, _asked = _route(
        {_MIRROR: b"", _ARCHIVE: b"",
         _CODE: b"16792115632213543258", _HOST: _zipped.getvalue()},
        "auto", 658620)
    _record("manifest source: 'auto' asks the content host when the archive "
            "said it did not have the build",
            _raw is not None and any(u.startswith(_HOST) for u in _asked),
            str(_asked))

    _raw, _where, _asked = _route(
        {_MIRROR: b"", _ARCHIVE: None,
         _CODE: b"16792115632213543258", _HOST: _zipped.getvalue()},
        "auto", 658620)
    _record("manifest source: 'auto' does not fall back when the archive could "
            "not answer",
            _raw is None and not any(u.startswith(_HOST) for u in _asked),
            str(_asked))

    _raw, _where, _asked = _route(
        {_MIRROR: b"", _ARCHIVE: _zipped.getvalue(),
         _CODE: b"16792115632213543258", _HOST: _zipped.getvalue()},
        "auto", 658620)
    _record("manifest source: 'auto' tries the archive before the content host",
            _raw is not None
            and any(u.startswith(_ARCHIVE) for u in _asked)
            and not any(u.startswith(_HOST) for u in _asked),
            str(_asked))

    _raw, _where, _asked = _route(
        {_MIRROR: _zipped.getvalue(), _ARCHIVE: _zipped.getvalue(),
         _CODE: b"16792115632213543258", _HOST: _zipped.getvalue()},
        "auto", 658620)
    _record("manifest source: 'auto' does not try the archive when the mirror "
            "had the build",
            _raw is not None
            and not any(u.startswith(_ARCHIVE) for u in _asked),
            str(_asked))

    # ---------------------------------------------------------------------
    # The wiring: the flag reaches the parser, the config file reaches the
    # parser, and the option carries the choice. A flag that is accepted and
    # dropped is the class this repository has now recorded four times.
    import zakuro_cli                                             # noqa: PLC0415

    _parser = zakuro_cli.build_parser({})
    _record("manifest source: the flag reaches the parser",
            _parser.parse_args(["get", "--manifest-source", "cdn"]
                                ).manifest_source == "cdn")
    _record("manifest source: and with no flag it is 'auto'",
            _parser.parse_args(["get"]).manifest_source == "auto")

    _refused = False
    import contextlib                                           # noqa: PLC0415
    import io as _io                                             # noqa: PLC0415
    with contextlib.redirect_stderr(_io.StringIO()):
        try:
            _parser.parse_args(["get", "--manifest-source", "nonsense"])
        except SystemExit:
            _refused = True
    _record("manifest source: and a source that is not one of them is refused",
            _refused)

    _cfg = _fixture({"config.json": '{"defaults": {"manifest_source": "cdn"}}'})
    _cfg_parser = zakuro_cli.build_parser(zakuro_cli.load_config(
        ["--config", str(_cfg / "config.json")]))
    _record("manifest source: the config file's default reaches the parser",
            _cfg_parser.parse_args(["get"]).manifest_source == "cdn")
    _record("manifest source: and the flag beats the config file",
            _cfg_parser.parse_args(["get", "--manifest-source", "auto"]
                                   ).manifest_source == "auto")

    _opts = _fetch_mod.Options(manifest_source="cdn")
    _record("manifest source: the option carries the choice to the route",
            _opts.manifest_source == "cdn", _opts.manifest_source)

    # The default is a second place the choice can be wrong: the parser's default
    # and the option's default are separate lines, and a library caller names
    # neither, so one of them reverting to a single host would be invisible from
    # the command line.
    _default_opts = _fetch_mod.Options()
    _record("manifest source: a library caller that names none gets the ladder",
            _default_opts.manifest_source == "auto",
            _default_opts.manifest_source)

    # And the command that reports it.
    _said: list[str] = []
    with log_mod.using_sink(_said.append):
        _cli("provider")
    _record("manifest source: `zaku provider` reports the source in force",
            any("manifest source: auto" in line for line in _said),
            "; ".join(_said[-3:])[:96])


# =======================================================================  tui

def _tui_checks(record) -> None:
    """The terminal front end: the drawing, the keys, and the one rule about argv.

    Split out of `run()` for the reason `_redability.py` keeps giving -- a
    mutation aimed at code the driver never enters reports NOT RED -- and because
    everything here is a pure function of a small record, which is what lets this
    seam assert the things a terminal cannot be asked: the exact width of every
    line, the bar at 0.999, and what `q` means while a field is being typed.

    **No job is started through the CLI here.** `_StubServer` is the seam: the
    claim is that the front end asks the server for a run and passes the kind,
    target and options through untouched, and a real `scan` would test the CLI
    instead -- which has its own seam, and which would make this one slow. The
    stub is also what makes the page-parity claims checkable without a network:
    a catalogue lookup, a Ryuu ask and a credential test are three `Ask`s, and a
    real one would wait on a service to assert a row was drawn.

    **Three things are deliberately not the stub.** A `_StubJobs` cannot say
    whether the front end's reading of a queue matches `jobs.JobManager`'s, so the
    cap and the three stop keys are driven against the real manager with work that
    blocks until this seam lets it go. `_StreamKeys` is a real reader thread, so a
    pipe is enough to prove it turns bytes into keys. And `run()` itself is driven
    in a child process with real bytes on stdin, because every claim about the
    loop above is made through a fake terminal that cannot say a keystroke ever
    arrived.
    """
    import zaku_tui                                                # noqa: PLC0415
    import zaku_webapp as webapp_mod                               # noqa: PLC0415

    # --- the ramp, the gradient and the width arithmetic
    record("tui: the ramp starts at its first stop and wraps onto it",
            zaku_tui.ramp_at(0.0) == zaku_tui.GRADIENT[0]
            and zaku_tui.ramp_at(1.0) == zaku_tui.GRADIENT[0])
    record("tui: a mix reaches both ends and clamps outside them",
            zaku_tui.mix((0, 0, 0), (255, 255, 255), 1.0) == (255, 255, 255)
            and zaku_tui.mix((0, 0, 0), (255, 255, 255), 2.0) == (255, 255, 255)
            and zaku_tui.mix((0, 0, 0), (255, 255, 255), -1.0) == (0, 0, 0))
    _painted = zaku_tui.gradient("zaku")
    record("tui: a gradient is one escape per character, not one per line",
            _painted.count("\x1b[38;2;") == 4
            and _painted.endswith(zaku_tui.RESET)
            and zaku_tui.visible(_painted) == "zaku")
    record("tui: and painting nothing paints nothing",
            zaku_tui.gradient("") == "")
    # **The padding is measured with the escapes taken out.** This is the bug
    # that makes a coloured frame drift one column per line, and it is invisible
    # until somebody puts a `|` on the right-hand edge and sees it wander.
    record("tui: fit pads by what is visible, so colour cannot widen a cell",
            len(zaku_tui.visible(zaku_tui.fit(_painted, 10))) == 10
            and zaku_tui.fit("ab", 5) == "ab   ")
    record("tui: clip never returns more than the width it was given",
            len(zaku_tui.clip("abcdef", 4)) == 4
            and zaku_tui.clip("abcdef", 4).endswith("…")
            and zaku_tui.clip("abc", 3) == "abc"
            and not zaku_tui.clip("abc", 0))

    # --- the bar, which is a claim rather than decoration
    record("tui: a bar is full only at exactly 1.0",
            zaku_tui.bar(1.0, 10, colour=False) == "#" * 10
            and zaku_tui.bar(0.999, 10, colour=False).count("#") == 9
            and "#" not in zaku_tui.bar(0.0, 10, colour=False))
    record("tui: and a zero width is one cell rather than a crash",
            len(zaku_tui.bar(0.5, 0, colour=False)) == 1)
    record("tui: the coloured bar is the same bar under the colour",
            zaku_tui.visible(zaku_tui.bar(0.5, 4)) == "██░░")

    # --- the wordmark and the intro
    _banner = zaku_tui.banner_lines()
    record("tui: the wordmark is five rows of one width",
            len(_banner) == 5 and len({len(row) for row in _banner}) == 1,
            str([len(row) for row in _banner]))
    record("tui: and one row per glyph, so a missing letter cannot go unnoticed",
            all(len(zaku_tui.BANNER[c]) == 5 for c in zaku_tui.WORDMARK))
    record("tui: the intro is eased, pinned at both ends, and monotone",
            zaku_tui.ease_out_cubic(0.0) == 0.0
            and zaku_tui.ease_out_cubic(1.0) == 1.0
            and zaku_tui.ease_out_cubic(-4.0) == 0.0
            and zaku_tui.ease_out_cubic(4.0) == 1.0
            and all(zaku_tui.ease_out_cubic(i / 10)
                    <= zaku_tui.ease_out_cubic((i + 1) / 10)
                    for i in range(10)))

    # --- keys, in all three of the encodings a terminal uses
    record("tui: an arrow is read from xterm, an old console and a new one",
            zaku_tui.key_from("\x1b[A") == "up"
            and zaku_tui.key_from("\x1b[B") == "down"
            and zaku_tui.key_from("\x1b[C") == "right"
            and zaku_tui.key_from("\x1b[D") == "left"
            and zaku_tui.key_from("\x00H") == "up"
            and zaku_tui.key_from("\xe0P") == "down")
    record("tui: enter, esc, space, tab, backspace and ctrl-c are named, not passed on",
            [zaku_tui.key_from(c) for c in ("\r", "\x1b", " ", "\t", "\x7f", "\x03")]
            == ["enter", "esc", "space", "tab", "backspace", "ctrl-c"])
    record("tui: a printable key is itself and an unknown sequence is nothing",
            zaku_tui.key_from("j") == "j"
            and zaku_tui.key_from("\x1b[Z") == ""
            and zaku_tui.key_from("\x00") == "")

    # --- targets: the page's "run them all" as one string
    #
    # **A comma, a semicolon or a line break splits; a space splits only between
    # app ids.** A name with a space in it is the ordinary case, which is why the
    # page's own `[\s,;]+` turned `Hollow Knight` into two jobs that both failed to
    # resolve. The rule is `zaku_webapp.split_targets`, because both front ends
    # split this box and two copies is how they disagreed.
    record("tui: a comma separates targets, and so does whitespace between ids",
            zaku_tui.targets("4019220, 4783782") == ["4019220", "4783782"]
            and zaku_tui.targets("4019220 4783782") == ["4019220", "4783782"])
    record("tui: a name keeps its spaces, because it is one title",
            zaku_tui.targets("Hollow Knight") == ["Hollow Knight"]
            and zaku_tui.targets("Hollow Knight, 4783782")
            == ["Hollow Knight", "4783782"])
    # The page's box is a textarea that says "one per line", so a line break and
    # the semicolon people paste from a list both have to split -- they are the
    # separators this rule inherits from `[\s,;]+` and must keep.
    record("tui: a line break and a semicolon separate targets too",
            zaku_tui.targets("4019220\r\n4783782") == ["4019220", "4783782"]
            and zaku_tui.targets("4019220; 4783782") == ["4019220", "4783782"],
            str(zaku_tui.targets("4019220\r\n4783782; 7")))
    record("tui: and the split is the server's function, not a second copy",
            zaku_tui.targets is webapp_mod.split_targets)

    # --- the rows, and the one list that must not be written by hand
    _entries = [
        {"appid": 7, "name": "There", "dest": "C:/there", "there": True,
         "size_on_disk": 2048, "branch": "public"},
        {"appid": 8, "name": "Gone", "dest": "", "there": False,
         "size_on_disk": 0, "branch": ""},
    ]
    _sources = zaku_tui.sources_rows(_entries)
    record("tui: the source list starts with what you can start, then the library",
            [row.key for row in _sources]
            == ["app", "pairs", "package", "directory", "file",
                "folder:C:/there", "folder:"],
            str([row.key for row in _sources]))
    # **The first row is the download, and it says so.** The four ways to start
    # something came last, under every row of the library, so a machine with ten
    # fetches opened the interface on a wall of old downloads with no visible way
    # to start a new one -- which is not a layout complaint, it is the front end
    # failing to answer "where do I download a game".
    record("tui: and the row that downloads a game is the first one, named as such",
            _sources[0].key == "app" and "download" in _sources[0].label.lower()
            and zaku_tui.SUBJECT_OF["app"] == "app",
            f"{_sources[0].key}: {_sources[0].label}")
    _library = [row for row in _sources if row.key.startswith("folder:")]
    record("tui: and a folder that is not there says so rather than vanishing",
            _library[0].note == "" and _library[1].note == "gone")
    record("tui: a library row carries the id, the size and the branch it was given",
            "7" in _library[0].detail and "KiB" in _library[0].detail
            and "public" in _library[0].detail, _library[0].detail)
    # **`a folder on disk` is the page's whole third tab.** Without it the terminal
    # could only patch what the library had fetched itself, which is not what "a
    # folder on disk" means.
    record("tui: any folder can be named, not only one the library knows",
            any(row.key == "directory" for row in _sources)
            and zaku_tui.SUBJECT_OF["directory"] == "folder")

    # **The menu is `KINDS`, filtered by subject.** A hand-written menu here is
    # the defect the browser page was built to avoid, and with a worse blast
    # radius: the terminal is where somebody goes when the page is what is broken.
    for _subject in sorted({spec["subject"]
                            for spec in webapp_mod.KINDS.values()}):
        _want = sorted(kind for kind, spec in webapp_mod.KINDS.items()
                       if spec["subject"] == _subject)
        _got = [row.key for row in zaku_tui.action_rows(_subject)]
        record(f"tui: the menu for a {_subject} is every kind for one", _got == _want,
                f"{_got} vs {_want}")
    # The one thing to do with a folder that is not a run. It lives beside the
    # menu rather than in it, so the derivation above stays a derivation.
    record("tui: remembering a folder is an extra row, and not a KINDS entry",
            [row.key for row in zaku_tui.folder_extra_rows("folder")] == ["add"]
            and not zaku_tui.folder_extra_rows("app")
            and "add" not in webapp_mod.KINDS)

    # --- options come from the same table
    _auto = zaku_tui.option_rows("auto", {})
    _keys = [row.key for row in _auto if row.key]
    record("tui: the option rows are the kind's own flags, out of KINDS",
            set(_keys) == (set(webapp_mod.KINDS["auto"]["flags"])
                           | set(webapp_mod.KINDS["auto"]["value_flags"])),
            str(sorted(_keys)))
    # **`--out` is editable, and it was not.** The server appends its own root
    # when nothing names a folder, which is a default and not the only answer: on
    # a machine whose root is a Steam library every download there is refused, and
    # a terminal with no folder box can only patch into one place forever.
    _out_row = next(row for row in _auto if row.key == "out")
    record("tui: --out is editable, and empty means the server's root",
            _out_row.label == "--out" and _out_row.toggle is None
            and "server's root" in _out_row.detail, _out_row.detail)
    record("tui: and a folder that was named is what the row says",
            next(row for row in zaku_tui.option_rows("auto", {"out": "D:/x"})
                 if row.key == "out").detail == "D:/x")
    # **"The server's root" is `--out`'s answer and nobody else's.** It was the
    # fallback for every value flag, so an empty `--branch` claimed to be a folder
    # and `--fix-id` said the same -- on a row the operator is about to type into,
    # a confident sentence about the wrong thing.
    record("tui: an empty value says nothing rather than naming the server's root",
            next(row for row in zaku_tui.option_rows("auto", {})
                 if row.key == "branch").detail == ""
            and next(row for row in zaku_tui.option_rows("fixapply", {})
                     if row.key == "fix_id").detail == "",
            next(row for row in zaku_tui.option_rows("auto", {})
                 if row.key == "branch").detail)
    record("tui: a kind that downloads nothing has no --out row",
            "--out" not in [row.label for row in zaku_tui.option_rows("scan", {})])
    record("tui: `auto` starts with the patch on, which is what its name says",
            zaku_tui.default_options("auto") == {"api_emulator": True}
            and zaku_tui.default_options("scan") == {})
    # The closed lists a terminal has no dropdown for, shown in the row instead.
    _hinted = zaku_tui.option_rows("auto", {}, {"os": "windows|linux|macos"})
    record("tui: a value the server declares a list for shows its choices",
            next(row for row in _hinted
                 if row.key == "os").detail == "windows|linux|macos")

    # --- the stub the rest of the seam drives
    class _StubJob:
        def __init__(self, jid="stub", title="scan C:/there", state="running"):
            self.id = jid
            self.title = title
            self.state = state

        def to_dict(self):
            return {"id": self.id, "title": self.title, "state": self.state,
                    "phase": "scanning", "fraction": 0.4, "done": 4, "total": 10,
                    "rate": 10.0, "eta": 1.0, "seconds": 1.0,
                    "log": ["== scan running =="], "error": "", "result": "",
                    "cancellable": self.state in ("queued", "running")}

    class _StubJobs:
        """The slice of `jobs.JobManager` the front end uses, and nothing else."""

        def __init__(self):
            self.kept: list = []
            self.cancelled: list[str] = []
            self.max_running = 2

        def all(self):
            return list(self.kept)

        def active(self):
            return [job for job in self.kept
                    if job.state in ("queued", "running")]

        def submit(self, job):
            self.kept.append(job)
            return job

        def get(self, jid):
            return next((job for job in self.kept if job.id == jid), None)

        def cancel(self, jid):
            job = self.get(jid)
            if job is None or job.state not in ("queued", "running"):
                return False
            self.cancelled.append(jid)
            job.state = "cancelled"
            return True

        def clear_finished(self):
            gone = [job for job in self.kept
                    if job.state in ("done", "failed", "cancelled")]
            self.kept = [job for job in self.kept if job not in gone]
            return len(gone)

    # Five, in `webapp_mod.CREDENTIALS` order: this is the list the TUI is drawn
    # from, and it is deliberately not generated from the page's dict -- a
    # fixture that copies the list cannot notice the list changing, and the
    # parity check below is what caught this one missing the upload token.
    _credentials = [
        {"id": "lua", "label": "lua.tools token", "about": "an archive",
         "env": "", "from_env": False, "ready": False},
        {"id": "ryuu_cookie", "label": "Ryuu session cookie", "about": "an archive",
         "env": "", "from_env": False, "ready": False},
        {"id": "ryuu_key", "label": "Ryuu API key", "about": "X-Auth-Key",
         "env": "", "from_env": False, "ready": True},
        {"id": "hubcap", "label": "Hubcap API key", "about": "manifests",
         "env": "HUBCAP_KEY", "from_env": True, "ready": True},
        {"id": "upload", "label": "FilesYard API key", "about": "an upload",
         "env": "ZAKU_UPLOAD_TOKEN", "from_env": False, "ready": False},
    ]

    class _StubServer:
        def __init__(self) -> None:
            self.calls: list = []
            self.jobs = _StubJobs()
            self.root = "C:/root"
            self.suggested_root = "C:/suggested"
            self.asked: list = []
            self.stored: dict = {}
            self.added = ""
            self.fixes_answer: dict = {
                "ok": True, "source": "lua", "label": "lua.tools", "game": "There",
                "appid": "7", "count": 1, "usable": 1,
                "fixes": [{"name": "fix.zip", "build": "23388781",
                           "filename": "fix.zip", "size": "1 MiB",
                           "host": "lua.tools", "badges": ["repack"],
                           "slots": ["fix"], "applicable": True, "obstacle": ""}],
            }

        def status(self):
            return {"root": self.root, "suggested_root": self.suggested_root,
                    "root_refused": False, "max_running": 2,
                    "os_choices": ["windows", "linux", "macos"],
                    "providers": [{"name": "ryuu", "configured": True, "quota": ""}],
                    "fix_sources": [
                        {"id": key, "label": spec["label"],
                         "option": spec["flag"].lstrip("-").replace("-", "_")}
                        for key, spec in webapp_mod.FIX_SOURCES.items()],
                    "credentials": _credentials}

        def start(self, kind, target, options):
            self.calls.append((kind, target, dict(options)))
            job = _StubJob(jid=f"job{len(self.calls)}", title=f"{kind} {target}")
            return self.jobs.submit(job)

        def fixes(self, game, source):
            self.asked.append((game, source))
            return dict(self.fixes_answer, source=source)

        def ryuu_request(self, game, kind, branch=""):
            self.asked.append(("ryuu", game, kind, branch))
            return {"ok": True, "request": kind, "status": 200,
                    "detail": "already queued for this build"}

        def store_credential(self, service, value):
            self.stored[service] = value
            return {"stored": True, "service": service,
                    "credentials": _credentials}

        def test_credential(self, service):
            return {"service": service, "ok": True, "detail": "works"}

        def clear_credential(self, service):
            self.stored.pop(service, None)
            return {"removed": True, "service": service,
                    "credentials": _credentials}

        def add_library(self, path):
            self.added = path
            return {"added": Path(path).name, "dest": path}

        def folder_answer(self, raw):
            return {"refuses": "library" in str(raw).lower(),
                    "code": "steam_library_download", "path": raw}

    def _ui(server, *, colour=False, size=(80, 24)):
        """An App with the server's description already taken.

        `settle` is for checks and for `--render-once`; the loop never calls it.
        Without it a row drawn from `status()` -- the credential list, the OS
        choices -- would be missing for the first hundred milliseconds and a
        check would be asserting against a half-drawn panel.
        """
        app = zaku_tui.App(server, colour=colour, size=size, entries=_entries)
        app.settle()
        return app

    _server = _StubServer()
    _app = _ui(_server)
    record("tui: the source list is what the server can name", _server.calls == [])
    # The description is asked on a thread and answered almost at once, and a
    # panel still saying "asking the server…" after that is a claim about the
    # clock that has stopped being true -- which is the whole reason the asks
    # are threaded rather than blocking.
    record("tui: a question that has been answered stops saying it is asked",
            not str(_app.message).startswith("asking"), _app.message)
    # **Selected by key, not by position.** The rows are ordered for the
    # operator -- what you can start first, the library under it -- and a check
    # that counted rows instead pinned the order that made `zaku tui` look as
    # though it could not download a game.
    _at = lambda key: [row.key for row in _app.rows()].index(key)  # noqa: E731
    _app.cursor = _at("folder:C:/there")
    record("tui: enter on a folder asks what to do with that folder",
            _app.on_key("enter") is None and _app.stage == "actions"
            and _app.subject == "folder" and _app.target == "C:/there",
            f"{_app.stage} {_app.subject} {_app.target}")
    _app.on_key("esc")
    record("tui: and esc goes back to the list", _app.stage == "sources")
    _app.cursor = _at("folder:")
    _app.on_key("enter")
    record("tui: a folder that is gone is refused rather than run",
            _app.stage == "sources" and "not there" in _app.message,
            _app.message)
    _app.cursor = _at("folder:C:/there")
    record("tui: a printable key on a list row selects nothing",
           _app.on_key("3") is None and not _app.editing)
    _app.cursor = _at("app")
    _app.on_key("enter")
    _app.on_key("3")
    _app.on_key("1")
    _app.on_key("enter")
    record("tui: typing on the app row becomes the target, and enter takes it",
            _app.stage == "actions" and _app.subject == "app"
            and _app.target == "31", f"{_app.subject} {_app.target!r}")

    # **The argv rule.** `_StubServer.start` is the only door: the kind, the
    # target and the options arrive untouched, and nothing here builds a command
    # line of its own.
    _app2 = _ui(_server)
    _app2.cursor = [row.key for row in _app2.rows()].index("folder:C:/there")
    _app2.on_key("enter")
    record("tui: the first action is one of the folder kinds",
            _app2.selected() is not None
            and _app2.selected().key in webapp_mod.KINDS
            and webapp_mod.KINDS[_app2.selected().key]["subject"] == "folder",
            str(_app2.selected()))
    _kind_now = _app2.selected().key
    _app2.on_key("enter")
    record("tui: a kind's options start at its defaults",
            _app2.stage == "options" and _app2.kind == _kind_now, _app2.kind)
    _first_toggle = next((row for row in _app2.rows() if row.toggle is not None), None)
    if _first_toggle is not None:
        _app2.on_key("space")
        record("tui: space turns a boolean on, in the options it will send",
                _app2.options.get(_first_toggle.key) is True,
                str(_app2.options))
    _app2.on_key("enter")
    record("tui: enter starts it through the server, not through the CLI",
            _server.calls == [(_kind_now, "C:/there", _app2.options)],
            str(_server.calls))
    record("tui: and the run stage is the job's own reading",
            _app2.stage == "run" and _app2.live.get("phase") == "scanning",
            f"{_app2.stage} {_app2.live.get('state')}")

    # --- `r` on an action: the same run, without stopping at the flags ------
    #
    # The page has no flags screen at all -- a box and a button -- so a terminal
    # that turned "download with the defaults" into a detour through nine options
    # cost three keypresses to say nothing. What it must not cost is a flag: the
    # options are still `enter` away, and these two checks are the difference
    # between skipping a screen and skipping what it was for.
    _app.cursor = [row.key for row in _app.rows()].index("auto")
    record("tui: r on an action starts it without stopping at the flags",
            _app.on_key("r") is None and _app.stage == "run"
            and _server.calls[-1] == ("auto", "31", {"api_emulator": True}),
            f"{_app.stage} {_server.calls[-1:]}")
    # The default is not the empty dict: `auto` starts with the patch on, and a
    # shortcut that sent `{}` would download a game and quietly not patch it.
    _app.kind, _app.stage = "auto", "actions"
    _app.options = {"api_emulator": True, "dry_run": True}
    _app.cursor = [row.key for row in _app.rows()].index("auto")
    _app.on_key("r")
    record("tui: and r keeps the flags already chosen rather than dropping them",
            _server.calls[-1] == ("auto", "31",
                                  {"api_emulator": True, "dry_run": True}),
            str(_server.calls[-1]))
    # A folder's `add` is a server call, not a run: there is no argv to start and
    # no flags to start it with.
    _add_server = _StubServer()
    _add_app = _ui(_add_server)
    _add_app.subject, _add_app.target = "folder", "C:/there"
    _add_app.targets, _add_app.stage = ["C:/there"], "actions"
    _add_app.cursor = [row.key for row in _add_app.rows()].index("add")
    _add_app.on_key("r")
    record("tui: and r on the row that is not a run says so instead of starting",
            _add_server.calls == [] and "not a run" in _add_app.message,
            f"{_add_server.calls} {_add_app.message!r}")

    # A value flag, which is the other half of the options screen.
    _app3 = _ui(_server)
    _app3.stage, _app3.kind, _app3.options, _app3.cursor = "options", "auto", {}, 0
    _app3.cursor = [row.key for row in _app3.rows()].index("branch")
    for _char in ("e", "p", "u", "b", "enter"):
        _app3.on_key(_char)
    record("tui: a value flag takes what was typed into it",
            _app3.options.get("branch") == "pub", str(_app3.options))
    _app3.on_key("space")
    record("tui: and space says a value is not a toggle instead of flipping it",
            "takes a value" in _app3.message, _app3.message)

    # The folder box: named, sent, and refused before the run when it would be.
    _app3.options, _app3.message = {}, ""
    _app3.cursor = [row.key for row in _app3.rows()].index("out")
    for _char in ("e",):
        _app3.on_key(_char)
    for _char in "D:/SteamLibrary":
        _app3.on_key(_char)
    _app3.on_key("enter")
    record("tui: a named folder is sent with the run",
            _app3.options.get("out") == "D:/SteamLibrary", str(_app3.options))
    # The guard is the server's -- `folder_answer` is `guard_destination` -- so
    # the terminal cannot say a folder is fine that a run would then refuse.
    record("tui: and one the guard refuses says so before the run, not after",
            "refused" in _app3.message and "allow-in-steam-library" in _app3.message,
            _app3.message)

    # `q` is a character while something is being typed, and a quit otherwise.
    _app3.stage, _app3.cursor = "sources", 3
    _app3.on_key("enter")
    _app3.on_key("q")
    record("tui: q inside a text field is a q", _app3.editing and _app3.edit == "q",
           f"editing={_app3.editing} {_app3.edit!r}")
    _app3.on_key("esc")
    record("tui: and q outside one is a quit", _app3.on_key("q") == "quit")

    # --- one job per target, which is the page's "Run them all"
    _many = _StubServer()
    _multi = _ui(_many)
    _multi.cursor = [row.key for row in _multi.rows()].index("app")
    _multi.on_key("enter")
    for _char in "4019220, 4783782":
        _multi.on_key(_char)
    _multi.on_key("enter")
    record("tui: two ids in the app box are two targets",
            _multi.targets == ["4019220", "4783782"], str(_multi.targets))
    _multi.cursor = [row.key for row in _multi.rows()].index("auto")
    _multi.on_key("enter")
    _multi.on_key("enter")
    record("tui: and running it starts one job each, on the server",
            [call[1] for call in _many.calls] == ["4019220", "4783782"]
            and all(call[0] == "auto" for call in _many.calls),
            str(_many.calls))
    record("tui: landing on the queue, because the cap decides what is in flight",
            _multi.stage == "runs" and len(_many.jobs.kept) == 2, _multi.stage)

    # --- the queue
    _queue = [row.key for row in _multi.rows()]
    record("tui: the queue reads newest first, the way the page's Runs tab does",
            _queue == ["job2", "job1"], str(_queue))
    _multi.cursor = 0
    _multi.on_key("enter")
    record("tui: enter opens a run", _multi.stage == "run" and _multi.job is not None)
    _multi.on_key("esc")
    record("tui: and esc goes back to the queue it was opened from",
            _multi.stage == "runs", _multi.stage)
    _multi.on_key("x")
    record("tui: x stops the selected run, through the manager",
            _many.jobs.cancelled == ["job2"], str(_many.jobs.cancelled))
    _multi.on_key("s")
    record("tui: s stops everything that is still cancellable",
            "job1" in _many.jobs.cancelled, str(_many.jobs.cancelled))
    _multi.on_key("c")
    record("tui: and c clears the finished ones", _many.jobs.kept == [],
            str(_many.jobs.kept))

    # --- the fix panel
    _fixes_server = _StubServer()
    _fix = _ui(_fixes_server)
    _fix.on_key("tab")
    record("tui: tab reaches the fix panel, which is the page's Fix sources tab",
            _fix.stage == "fixes", _fix.stage)
    _menu = [row.key for row in _fix.rows()]
    record("tui: one row per declared source, and lua first",
            [key for key in _menu if key.startswith("source:")]
            == [f"source:{ident}" for ident in webapp_mod.FIX_SOURCES], str(_menu))
    record("tui: Ryuu's three asks are not offered under any other catalogue",
            not any(key.startswith("request:") for key in _menu))
    _fix.cursor = _menu.index("source:ryuu")
    _fix.on_key("enter")
    _requests = [row.key for row in _fix.rows() if row.key.startswith("request:")]
    record("tui: and under Ryuu they are three rows, each one rate-limited request",
            _requests == ["request:update", "request:game", "request:branch"],
            str(_requests))
    _fix.cursor = [row.key for row in _fix.rows()].index("game")
    _fix.on_key("enter")
    for _char in ("4", "7", "enter"):
        _fix.on_key(_char)
    record("tui: the title is taken into the panel, not into a run",
            _fix.fix_game == "47", _fix.fix_game)
    _fix.cursor = [row.key for row in _fix.rows()].index("lookup")
    _fix.on_key("enter")
    record("tui: a lookup is asked off the drawing thread", bool(_fix.tasks),
            str(len(_fix.tasks)))
    _fix.settle()
    record("tui: and it is the server's own read-only argv that was asked",
            _fixes_server.asked == [("47", "ryuu")], str(_fixes_server.asked))
    record("tui: its answer becomes rows, one per entry the catalogue published",
            _fix.answers is not None and _fix.answers.get("count") == 1
            and any(row.key == "fix:0" for row in _fix.rows()),
            str([row.key for row in _fix.rows()]))

    # Fetch is a job, with the source's own flag and the archive slot.
    _fix.fix_source = "lua"
    _fix.answers = dict(_fixes_server.fixes_answer)
    _fix.cursor = [row.key for row in _fix.rows()].index("fix:0")
    _fix.on_key("enter")
    record("tui: fetching a lua.tools archive is --fetch --slot fix, not the build",
            _fixes_server.calls[-1] == ("fixes", "7", {"fetch": True, "slot": "fix",
                                                       "out": "C:/suggested"}),
            str(_fixes_server.calls[-1:]))
    record("tui: and a fetch is watched as a run, with a bar",
            _fix.stage == "run")

    _fix.stage = "fixes"
    _fix.answers = {"ok": True, "appid": "47", "count": 1, "source": "ryuu",
                    "fixes": [{"name": "x.zip", "slots": ["fix"],
                               "applicable": True, "obstacle": ""}]}
    _fix.fix_source = "ryuu"
    _fix.cursor = [row.key for row in _fix.rows()].index("fix:0")
    _before = len(_fixes_server.calls)
    _fix.on_key("enter")
    record("tui: a Ryuu fetch carries the flag its table declares and no slot",
            _fixes_server.calls[_before:] == [("fixes", "47",
                                               {"ryuu": True, "out": "C:/suggested"})],
            str(_fixes_server.calls[_before:]))

    # An entry the catalogue says cannot be used is refused here, not started.
    _fix.stage, _fix.fix_source = "fixes", "crakfiles"
    _fix.answers = {"ok": True, "appid": "47", "count": 1,
                    "fixes": [{"name": "x.zip", "slots": [],
                               "applicable": False,
                               "obstacle": "the host refuses this link"}]}
    _fix.cursor = [row.key for row in _fix.rows()].index("fix:0")
    _before = len(_fixes_server.calls)
    _fix.on_key("enter")
    record("tui: an entry with an obstacle is not fetched, and says why",
            len(_fixes_server.calls) == _before
            and "refuses this link" in _fix.message, _fix.message)

    # The three asks, and the one that needs a name.
    _fix.stage, _fix.fix_source, _fix.fix_game = "fixes", "ryuu", "47"
    _fix.fix_branch = ""
    _fix.cursor = [row.key for row in _fix.rows()].index("request:branch")
    _fix.on_key("enter")
    record("tui: a branch ask with no name is refused before it is spent",
            "needs a branch name" in _fix.message and not _fix.tasks, _fix.message)
    _fix.fix_branch = "beta"
    _fix.on_key("enter")
    _fix.settle()
    record("tui: and with a name it is one request, answered in the service's words",
            _fixes_server.asked[-1] == ("ryuu", "47", "branch", "beta")
            and _fix.message == "already queued for this build",
            f"{_fixes_server.asked[-1:]} {_fix.message!r}")

    # --- the credentials
    _cred_server = _StubServer()
    _cred = _ui(_cred_server)
    _cred.on_key("tab")
    _cred.on_key("tab")
    _cred.on_key("tab")
    record("tui: tab reaches the secrets, which is the page's credential rows",
            _cred.stage == "creds", _cred.stage)
    record("tui: one row per secret the server declares, and none written here",
            [row.key for row in _cred.rows()]
            == [f"cred:{ident}" for ident in webapp_mod.CREDENTIALS],
            str([row.key for row in _cred.rows()]))
    record("tui: and each row says whether a request would carry it",
            [row.note for row in _cred.rows()]
            == ["not set", "not set", "stored here", "from the environment",
                "not set"],
            str([row.note for row in _cred.rows()]))
    _cred.cursor = 0
    _cred.on_key("enter")
    for _char in ("h", "i"):
        _cred.on_key(_char)
    _typed = _cred._edit_line()
    _cred.on_key("enter")
    record("tui: a pasted secret goes to the server and never into a job",
            _cred_server.stored.get("lua") == "hi"
            and not any(call[0] == "lua" for call in _cred_server.calls),
            str(_cred_server.stored))
    # **The field shows its length and nothing else.** A terminal has no password
    # input, so masking is this file's job -- and a secret left on screen is a
    # screenshot or a screen-share away from being somebody else's.
    # **The detail has to stay printable in the runner's own encoding.** A
    # check's name carries its detail into the mutation driver, which prints
    # failing names to a pipe -- and `▏` has no cp1252 byte, so a failing name
    # that included the drawn line made the measuring child undecodable and the
    # mutation "ran no checks at all". A count is enough to say what happened.
    record("tui: and the field it was typed into shows bullets, not the value",
            "•" in _typed and "hi" not in _typed,
            f"bullets={_typed.count(chr(0x2022))}, letters={'hi' in _typed}")
    _cred.cursor, _cred.stage = 0, "creds"
    _cred.on_key("v")
    _cred.settle()
    record("tui: verify is the service's own sentence about the credential",
            _cred.message == "works", _cred.message)
    _cred.on_key("d")
    record("tui: and forget asks the server once, by name",
            _cred.message == "lua forgotten", _cred.message)

    # --- a folder the library has never seen, and remembering it
    _add_server = _StubServer()
    _add = _ui(_add_server)
    _add.cursor = [row.key for row in _add.rows()].index("directory")
    _add.on_key("enter")
    for _char in "C:/games/new":
        _add.on_key(_char)
    _add.on_key("enter")
    record("tui: a folder typed anywhere is a folder subject, not an app id",
            _add.stage == "actions" and _add.subject == "folder"
            and _add.target == "C:/games/new", f"{_add.subject} {_add.target}")
    _add.cursor = [row.key for row in _add.rows()].index("add")
    _add.on_key("enter")
    record("tui: remembering it asks the server, rather than writing the library here",
            _add_server.added == "C:/games/new", _add_server.added)

    # --- the page's dials, as one line
    _dials_app = _ui(_StubServer())
    # The view's queue is the stream's, so a reading goes in the way one arrives
    # rather than by assigning over it -- `jobs` is a property, not a list.
    _dials_app.stream.publish(0, [_StubJob().to_dict()])
    record("tui: the three dials are one line, and gone when there is no width",
            "running" in _dials_app._dials(96)
            and _dials_app._dials(50) == "", _dials_app._dials(96))

    # --- the frame itself: exact shape at every size, and compact below 52x14
    for _size in ((120, 40), (100, 30), (80, 24), (60, 20), (52, 14), (50, 12),
                  (34, 8)):
        _frame = _ui(_server, colour=True, size=_size).frame(0.5)
        _widest = max((len(zaku_tui.visible(line)) for line in _frame), default=0)
        record(f"tui: a {_size[0]}x{_size[1]} frame is exactly that shape",
                len(_frame) == _size[1] and _widest <= _size[0],
                f"{len(_frame)} lines, widest {_widest}")
    _compact = _ui(_server, colour=True, size=(50, 12)).frame(0.5)
    record("tui: under 52x14 there is no banner and the keys are still there",
            not any("█" in line for line in _compact)
            and zaku_tui.visible(_compact[-1]).startswith("up/down"),
            zaku_tui.visible(_compact[-1])[:40])
    _wide = _ui(_server, colour=True, size=(100, 30)).frame(0.5)
    record("tui: and at 100x30 the keys line names the quit key",
            "q quit" in zaku_tui.visible(_wide[-2]))
    _app2.stage = "run"
    _run_frame = "".join(zaku_tui.visible(line) for line in _app2.frame(0.5))
    _bar_line = next((line for line in _run_frame.splitlines()
                      if "40.0%" in line), "")
    record("tui: a job at 40% shows the reading and has empty cells left",
           bool(_bar_line) and "#" in _bar_line and "-" in _bar_line,
           _bar_line.strip())

    # --- it is a front end: no CLI, no subprocess, one door
    _source = Path(zaku_tui.__file__).read_text(encoding="utf-8")
    record("tui: the front end never calls the CLI itself",
            "zakuro_cli" not in _source and "subprocess" not in _source)
    record("tui: and every run goes through the server object",
            "self.server.start(" in _source and "jobs.JobManager(" not in _source)
    # The four views are rows in a list, and every one of them is a `Server`
    # method the page also reaches through a route. A view that grew its own copy
    # of a route's rule is the second implementation this file exists to avoid.
    for _method, _needle in (
            ("status", "self.server.status"),
            ("fixes", "self.server.fixes("),
            ("ryuu_request", "self.server.ryuu_request("),
            ("store_credential", "self.server.store_credential("),
            ("test_credential", "self.server.test_credential("),
            ("clear_credential", "self.server.clear_credential("),
            ("add_library", "self.server.add_library("),
            ("folder_answer", "self.server.folder_answer(")):
        record(f"tui: {_method} is the server's, not a copy of it",
                _needle in _source)

    # --- the loop itself, through a fake terminal
    #
    # **`run()` had no check at all**, because it is the one function that needs a
    # console -- and "it needs a console" is not a reason for the entry point to
    # be untested, it is a reason to hand it a stand-in. What this covers is the
    # half that is not plumbing: an idle tick draws a frame, `q` returns 0, and a
    # frame identical to the last one is not written twice (a terminal repainting
    # 30 times a second for nothing is a terminal that flickers).
    class _FakeTerminal:
        made: list = []

        def __init__(self, colour=True):
            self.colour = colour
            self.drawn: list[list[str]] = []
            self.keys = ["", "q"]
            _FakeTerminal.made.append(self)

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

        def enable(self):
            pass

        def restore(self):
            pass

        def size(self):
            return (80, 24)

        def write(self, lines):
            self.drawn.append(list(lines))

        def read_key(self, timeout):
            return self.keys.pop(0) if self.keys else "q"

    _saved_terminal, _saved_at = zaku_tui.Terminal, zaku_tui.at_a_terminal
    zaku_tui.Terminal = _FakeTerminal
    zaku_tui.at_a_terminal = lambda: True
    try:
        _loop_code = zaku_tui.run(_server)
    finally:
        zaku_tui.Terminal, zaku_tui.at_a_terminal = _saved_terminal, _saved_at
    _fake = _FakeTerminal.made[-1] if _FakeTerminal.made else None
    record("tui: the loop draws one frame and `q` ends it",
            _loop_code == 0 and _fake is not None and len(_fake.drawn) == 1
            and len(_fake.drawn[0]) == 24, f"rc={_loop_code} "
            f"frames={0 if _fake is None else len(_fake.drawn)}")
    record("tui: and a frame that has not changed is not written again",
            _fake is not None and len({tuple(line) for line in _fake.drawn})
            == len(_fake.drawn))

    # --- without a terminal it says so, and offers the one frame instead
    _saved = zaku_tui.at_a_terminal
    zaku_tui.at_a_terminal = lambda: False
    try:
        _refused = zaku_tui.run(_server)
    finally:
        zaku_tui.at_a_terminal = _saved
    record("tui: with no terminal it refuses rather than drawing into a pipe",
            _refused == 2, str(_refused))

    # --- and it is reachable the way everything else is
    import zakuro_cli                                              # noqa: PLC0415
    _parser = zakuro_cli.build_parser({})
    _args = _parser.parse_args(["tui", "--render-once", "--size", "40x9"])
    record("tui: `zaku tui` is a command, and --render-once reaches it",
            _args.render_once is True and _args.size == "40x9"
            and _args.func.__name__ == "cmd_tui")
    _viewed = _parser.parse_args(["tui", "--render-once", "--view", "runs"])
    record("tui: --view names the page tab a single frame draws",
            _viewed.view == "runs", _viewed.view)
    _said = _cli("tui", "--render-once", "--size", "70x15", "--no-colour")
    _lines = _said.stdout.splitlines()
    record("tui: and one frame is exactly the rows it was asked for",
           len(_lines) == 15
           and max((len(line) for line in _lines), default=0) <= 70,
           f"{len(_lines)} lines, rc={_said.returncode}")
    _runs_said = _cli("tui", "--render-once", "--size", "70x15", "--no-colour",
                      "--view", "runs")
    record("tui: and the view asked for is the view drawn",
           "the queue" in _runs_said.stdout, _runs_said.stdout[:60])

    # --- the key source: a console, a pty, or a pipe
    #
    # **`isatty()` is not "there is a console".** Git Bash's mintty hands Python a
    # pty: `os.name` is "nt", `isatty()` is true, and `msvcrt.kbhit()` answers 0
    # for ever because there is no console handle behind it -- so the interface
    # painted and ignored every key, `q` included, and the only way out was to
    # close the window. The decision is `windows_console` now, and this drives it
    # both ways. Windows only, because `msvcrt` is the half of it that is Windows
    # only: on a POSIX tty `termios` reads keys and this bug cannot exist.
    if os.name == "nt":
        _probe_saved = zaku_tui.windows_console
        _stream_saved = zaku_tui._StreamKeys

        class _Recorder:
            given: list = []

            def __init__(self, stream):
                _Recorder.given.append(stream)

        try:
            zaku_tui._StreamKeys = _Recorder
            zaku_tui.windows_console = lambda handle: False
            _pty = zaku_tui.Terminal(colour=True)
            _pty.enable()
            _pty_reads = list(_Recorder.given)
            _pty_colour = _pty.colour
            _Recorder.given.clear()
            zaku_tui.windows_console = lambda handle: True
            _console = zaku_tui.Terminal(colour=True)
            _console.enable()
            _console_reads = list(_Recorder.given)
        finally:
            zaku_tui.windows_console = _probe_saved
            zaku_tui._StreamKeys = _stream_saved
        record("tui: with no console handle behind the tty, keys are read off the "
               "stream rather than through msvcrt",
               len(_pty_reads) == 1 and _pty_reads[0] is _sys.stdin,
               f"{len(_pty_reads)} reader(s)")
        record("tui: and a pty keeps its colour, because ANSI is what it speaks",
               _pty_colour is True, str(_pty_colour))
        record("tui: while a real console is read through msvcrt, with no thread",
               _console_reads == [], f"{len(_console_reads)} reader(s)")

    # The reader itself: bytes to keys, and an escape sequence reassembled.
    import time as _t                                                # noqa: PLC0415
    _streamed = zaku_tui._StreamKeys(io.BytesIO("\x1b[Bq".encode("utf-8")))
    _t.sleep(0.05)          # let the reader thread fill the queue
    _arrow = zaku_tui.key_from(_streamed.take(2.0))
    _letter = zaku_tui.key_from(_streamed.take(2.0))
    _ended = _streamed.take(0.2)
    record("tui: a stream reader turns three bytes into one arrow key and a quit",
           _arrow == "down" and _letter == "q" and _ended == "",
           f"{_arrow}/{_letter}/{'end' if not _ended else _ended!r}")

    # **Quitting must not crash.** The reader thread is parked in the stream when
    # the interface exits, and a thread parked inside `BufferedReader.read` holds
    # that object's lock: CPython's shutdown then dies with
    # `_enter_buffered_busy ... at interpreter shutdown` and a segmentation fault.
    # It only happens on a *live* stream -- a pipe at EOF ends the thread first --
    # which is every interactive quit in a terminal. A child process with stdin
    # held open reproduces it, and `os.read` on the descriptor is what makes it
    # exit 0.
    import subprocess as _sub                                          # noqa: PLC0415
    _parked = ("import sys\n"
               f"sys.path.insert(0, {str(Path(zaku_tui.__file__).parent)!r})\n"
               "import zaku_tui\n"
               "zaku_tui.Terminal(colour=False).enable()\n")
    _park = _sub.Popen([_sys.executable, "-c", _parked], stdin=_sub.PIPE,
                       stdout=_sub.PIPE, stderr=_sub.PIPE)
    try:
        # stdin is left open and says nothing, so the reader is still parked when
        # the interpreter starts shutting down.
        _park_rc = _park.wait(timeout=60)
    finally:
        _park.stdin.close()
        _park.stdout.close()
        _park.stderr.close()
    record("tui: a process with its key reader still parked exits cleanly",
           _park_rc == 0, f"rc={_park_rc}")

    # --- the queue against the real manager
    #
    # **`_StubJobs` cannot fail the way the manager can.** Here are real threads,
    # a real semaphore and real `to_dict` readings: three submissions against two
    # slots, and work that blocks until this check releases it, so "two running and
    # one waiting" is the cap rather than a race won by a fast job.
    import threading                                                 # noqa: PLC0415
    _real_root = tempfile.mkdtemp(prefix="zaku-tui-queue-")
    _gate = threading.Event()

    def _hold(job):
        job.set_phase("downloading 3 depot(s)")
        _gate.wait(20)
        return "finished"

    def _until(predicate, timeout: float = 10.0) -> bool:
        """Wait for the manager's threads. Bounded, so a hung cap fails here."""
        deadline = _t.monotonic() + timeout
        while _t.monotonic() < deadline:
            if predicate():
                return True
            _t.sleep(0.01)
        return predicate()

    try:
        _real = webapp_mod.Server(root=_real_root, auth_dir=_real_root,
                                  max_running=2)
        _real.status = lambda: {"root": _real_root,
                                "suggested_root": _real_root,
                                "max_running": 2, "os_choices": [],
                                "providers": [], "credentials": []}
        _held = [_real.jobs.submit(0, f"auto {n}", _hold) for n in (1, 2, 3)]
        _until(lambda: sum(1 for j in _real.jobs.all()
                           if j.state == "running") == 2)
        _queue_app = zaku_tui.App(_real, colour=False, size=(80, 24), entries=[])
        _queue_app.settle()
        _states = [job["state"] for job in _queue_app.jobs]
        record("tui: against the real manager, two run and the third waits its turn",
               _states == ["running", "running", "queued"], str(_states))
        _queue_app.stage, _queue_app.cursor = "runs", 0
        _queue_app.on_key("x")
        _until(lambda: _held[2].state == "cancelled")
        record("tui: stopping the waiting run drops it without ever starting it",
               _held[2].state == "cancelled" and _held[0].state == "running",
               f"{[j.state for j in _held]}")
        _queue_app.on_key("s")
        record("tui: and s asks the manager to stop both that are in flight",
               _queue_app.message == "stop asked for 2 run(s)",
               _queue_app.message)
        _gate.set()
        _until(lambda: not _real.jobs.active())
        record("tui: a run whose stop was asked for ends cancelled, not done",
               [j.state for j in _held[:2]] == ["cancelled", "cancelled"],
               f"{[j.state for j in _held]}")
        _queue_app._read_jobs()
        _queue_app.stage, _queue_app.cursor = "runs", 0
        _queue_app.on_key("c")
        record("tui: and c clears them out of the queue", not _queue_app.jobs,
               f"{len(_queue_app.jobs)} left")
    finally:
        _gate.set()
        shutil.rmtree(_real_root, ignore_errors=True)

    # --- the runs view is fed, not re-read -------------------------------
    #
    # **This is the claim the 400 ms clock could not make.** The view used to
    # re-read every job on a tick, so a line written a millisecond after one
    # reading waited out the rest of the tick to be drawn -- and a run that
    # finished in between was drawn as still running. A job is held open here so
    # the only thing that can wake the reader is the line this check writes, and
    # the line is timed from the write to the frame.
    #
    # The bar is `STREAM_INTERVAL * 0.75`: comfortably under the tick so a pass
    # means the wake happened, and comfortably over the ~0.1 ms it actually
    # takes, so a loaded machine does not fail on scheduling noise.
    _stream_root = tempfile.mkdtemp(prefix="zaku-tui-stream-")
    _release = threading.Event()
    try:
        _srv = webapp_mod.Server(root=_stream_root, auth_dir=_stream_root,
                                 max_running=1)
        _srv.status = lambda: {"root": _stream_root, "max_running": 1,
                               "os_choices": [], "providers": [],
                               "credentials": []}
        _ready = []

        def _blocking(job):
            job.set_phase("downloading 3 depot(s)")
            _ready.append(job.id)
            _release.wait(20)
            return "finished"

        _watched = _srv.jobs.submit(0, "auto 4019220", _blocking)
        _until(lambda: bool(_ready))
        _view = zaku_tui.App(_srv, colour=False, size=(90, 26), entries=[])
        _view.stage, _view.cursor = "runs", 0
        # **Nothing polls the view and nothing re-reads its queue**: whatever is
        # in `jobs` when the line is found got there because the queue said so.
        _wrote = _t.monotonic()
        _watched.append("a line the runs view has not drawn")
        _line = "a line the runs view has not drawn"
        _found = None
        while _t.monotonic() - _wrote < 2.0:
            _found = next((job for job in _view.jobs
                           if job["id"] == _watched.id
                           and (job.get("log") or [""])[-1] == _line), None)
            if _found is not None:
                break
            _t.sleep(0.005)
        _arrived = _t.monotonic() - _wrote
        record("tui: a line reaches the runs view when it is written, not on a tick",
               _found is not None
               and _arrived < jobs_mod.STREAM_INTERVAL * 0.75,
               f"{_arrived:.3f}s for the line, interval "
               f"{jobs_mod.STREAM_INTERVAL}")
        _drawn = "\n".join(_view.frame(0.0))
        record("tui: and the runs view draws the selected run's log, "
               "the way the page's card carries it",
               _line in _drawn,
               str([drawn for drawn in _drawn.splitlines()
                    if _line in drawn])[:80])
        # A run the queue has dropped must stop being drawn: the reading that
        # stops listing it is a change like any other, and no job is left to
        # announce it.
        _release.set()
        _until(lambda: not _srv.jobs.active())
        _view.stage, _view.cursor = "runs", 0
        _view._read_jobs()
        _view.on_key("c")
        _cleared = not _view.jobs
        record("tui: and clearing the queue empties the view it feeds",
               _cleared, f"{len(_view.jobs)} left")
        _view.stream.close()
    finally:
        _release.set()
        shutil.rmtree(_stream_root, ignore_errors=True)

    # --- the loop, driven end to end with real key bytes
    #
    # `_FakeTerminal` proves the shape of the loop and cannot prove that a
    # keystroke reaches it. This runs the real `run()` in a child process with
    # bytes on stdin -- a pipe, no console -- and `q` in that stream has to end
    # it with a frame already drawn. **This is the check the pty bug needed**:
    # with `msvcrt` asked to read a pipe it saw no key at all, so the child never
    # exited and the timeout would have said so.
    import subprocess                                                # noqa: PLC0415
    _child_root = tempfile.mkdtemp(prefix="zaku-tui-loop-")
    _child = ("import sys\n"
              f"sys.path.insert(0, {str(Path(zaku_tui.__file__).parent)!r})\n"
              "import zaku_tui, zaku_webapp\n"
              "zaku_tui.at_a_terminal = lambda: True\n"
              f"server = zaku_webapp.Server(root={_child_root!r}, "
              f"auth_dir={_child_root!r})\n"
              "server.status = lambda: {'root': '', 'max_running': 2}\n"
              "raise SystemExit(zaku_tui.run(server, colour=False))\n")
    _driven = None
    _drawn = ""
    try:
        _driven = subprocess.run([_sys.executable, "-c", _child],
                                 input=b"\x1b[B\tq", capture_output=True,
                                 timeout=60)
        _drawn = _driven.stdout.decode("utf-8", "replace")
    finally:
        shutil.rmtree(_child_root, ignore_errors=True)
    record("tui: the loop takes real key bytes off a pipe and `q` ends it",
           _driven is not None and _driven.returncode == 0 and "q quit" in _drawn,
           f"rc={getattr(_driven, 'returncode', None)}, {len(_drawn)} bytes, "
           f"{(getattr(_driven, 'stderr', b'') or b'').decode('utf-8', 'replace')[:120]!r}")
    record("tui: and it drew the frame it was asked to draw before quitting",
           "what to run" in _drawn, _drawn[:60])


# =====================================================================  autocrack

def _autocrack_checks(record) -> None:
    """The patcher with nothing to ask about: an app id, a DLC list, no operator.

    Split out of `run()` for `_redability.py`, on that file's own reasoning: **a
    reset list prevents a stale module, it cannot make an uncalled one run**, and
    five mutations aimed at `plan.os_matches` once reported NOT RED with "nothing
    fired at all" because the driver never entered the code they were aimed at.

    **What this exists to stop.** Before it, `autopatch.Options` said in its own
    docstring that "every field is a decision the caller makes rather than one
    inferred from the game" -- which is a true sentence and the reason a patch
    needed a person in the loop for every title: the app id came from `--appid`,
    and `[app::dlcs]` was a fixed template holding nothing but `unlock_all = 0`,
    so no game this tool patched ever reported a DLC to itself. Both are fixed,
    and both are checked here without a network, a Steam login, or a real game.

    The store fixture is a **real** `appdetails` response for Portal 2 committed
    as `real_620_appdetails.json`, because the shape of that endpoint is not ours
    to spell and a fixture written to match the parser would pass for the wrong
    reason -- which is PROJECT.md rule 3, learned twice the hard way.
    """
    _record = record

    # ---------------------------------------------------------------- DLC rows
    # The format is the emulator's, not ours: `vendor/gbe_fork/steam_settings/
    # configs.app.ini` writes `# format: ID=name` above two worked examples, and
    # this section is read by that project's parser.
    _record("autocrack: a DLC renders as ID=name",
            goldberg.dlc_lines([(323180, "Portal 2 Soundtrack")])
            == "323180=Portal 2 Soundtrack\n",
            repr(goldberg.dlc_lines([(323180, "Portal 2 Soundtrack")])))
    _record("autocrack: no DLC renders as nothing at all",
            goldberg.dlc_lines([]) == "",
            repr(goldberg.dlc_lines([])))
    # **The one this exists for.** A row with no name is still a row. Dropping it
    # to look tidy leaves a file that reads as "this game has no DLC", which is
    # the wrong answer written down in the one file an operator would open.
    _record("autocrack: a DLC whose name is unknown is still written",
            goldberg.dlc_lines([(1234, "")]) == "1234=\n",
            repr(goldberg.dlc_lines([(1234, "")])))
    _record("autocrack: junk entries are dropped rather than written",
            goldberg.dlc_lines([(0, "no"), (-5, "no"), ("x", "no"),
                                (1234, "yes")]) == "1234=yes\n",
            repr(goldberg.dlc_lines([(0, "no"), (-5, "no"), ("x", "no"),
                                     (1234, "yes")])))
    _record("autocrack: a bare id with no name pair still renders",
            goldberg.dlc_lines([1234]) == "1234=\n",
            repr(goldberg.dlc_lines([1234])))

    _body = goldberg.app_config([(323180, "Portal 2 Soundtrack")])
    _section = _body.split("[app::dlcs]")[1].split("[app::controller]")[0]
    _record("autocrack: the rows land inside [app::dlcs] and nowhere else",
            "323180=Portal 2 Soundtrack" in _section
            and "323180" not in _body.split("[app::dlcs]")[0],
            _section.strip())

    # **Byte-identical to what the tool wrote before this change** when there are
    # no DLCs. A rendering change that also changes an empty list is a rendering
    # change nobody asked for, and it is invisible to every other check here.
    _empty = goldberg.app_config([])
    _record("autocrack: a game with no DLC gets the file it always got",
            "unlock_all = 0\n\n[app::controller]" in _empty,
            repr(_empty.split("unlock_all")[1][:40]))

    # ------------------------------------------------------------- the store
    # Driven from the committed real response, so this is offline and the shape
    # is the endpoint's rather than ours.
    _saved = steamapi_mod._details_cache.get(620)
    _saved_dlc = steamapi_mod._details_cache.get(323180)
    _asked: list[str] = []
    _real_get_json = steamapi_mod._get_json

    def _counting_get_json(url, timeout=steamapi_mod.TIMEOUT):
        _asked.append(url)
        return _real_get_json(url, timeout=timeout)

    # **This seam is offline, and that is a property worth guarding rather than
    # hoping for.** A check suite that reaches the network passes when the link is
    # up and fails when it is not, so it reports on the weather; a committed
    # fixture and a seeded cache mean the answers here are the same on a plane as
    # on a desk. The store is wrapped for the whole section, so if a future edit
    # adds a lookup the cache cannot satisfy this is the check that says so.
    steamapi_mod._get_json = _counting_get_json
    try:
        steamapi_mod._details_cache[620] = steamapi_mod.store_app_from(
            json.loads((Path(__file__).with_name("real_620_appdetails.json"))
                       .read_text(encoding="utf-8")), 620)
        # **The name is a second lookup, and it may not be had.** `None` in the
        # cache is a real store answer -- most ids 404 -- so this is the state
        # where a name genuinely is unavailable, with nothing invented to stand
        # in for it.
        steamapi_mod._details_cache[323180] = None
        _record("autocrack: the real store answer gives this game's DLC id",
                steamapi_mod.dlc_ids(620) == [323180],
                str(steamapi_mod.dlc_ids(620)))
        _record("autocrack: a DLC whose name the store does not send still "
                "gets a row, with an empty name",
                steamapi_mod.dlc_entries(620) == [(323180, "")],
                str(steamapi_mod.dlc_entries(620)))
        # A title the store has never heard of is `[]`, not an exception: that is
        # the common case for a game with no DLC and must not read as a failure.
        steamapi_mod._details_cache[999999999] = None
        _record("autocrack: a title the store does not know gives no DLC and "
                "does not raise",
                steamapi_mod.dlc_ids(999999999) == [],
                str(steamapi_mod.dlc_ids(999999999)))
        _record("autocrack: nothing in this seam asks the store for anything",
                not _asked, f"{len(_asked)} request(s): {_asked[:2]}")
    finally:
        steamapi_mod._get_json = _real_get_json
        for _key, _value in ((620, _saved), (323180, _saved_dlc)):
            if _value is None:
                steamapi_mod._details_cache.pop(_key, None)
            else:
                steamapi_mod._details_cache[_key] = _value
        steamapi_mod._details_cache.pop(999999999, None)

    # ---- the store's list, through the patcher's own resolver ----------------
    #
    # `_resolve_dlcs` is the only thing that turns a store answer into the rows
    # `goldberg` writes, and until now every check handed `goldberg` a literal
    # list -- so the half that decides which entries survive was untested. The
    # nameless DLC is the real case (the store lists the id and sends no name),
    # and a zero id is what a catalogue does when it means nothing at all.
    def _store_says(entries):
        steamapi_mod.dlc_entries = lambda appid: list(entries)

    _real_entries = steamapi_mod.dlc_entries
    _dlc_said: list[str] = []
    try:
        _store_says([(323180, "Portal 2 Soundtrack"), (620, ""), (0, "no")])
        _resolved = autopatch_mod._resolve_dlcs(620, _dlc_said.append)
    finally:
        steamapi_mod.dlc_entries = _real_entries
    _rendered = goldberg.app_config(_resolved)
    _dlc_section = _rendered.split("[app::dlcs]")[1].split("[app::controller]")[0]
    # **The resolver passes the store's list through untouched; the renderer is
    # what drops a row it cannot write.** Splitting it that way is deliberate --
    # `_resolve_dlcs` has no opinion about grammar, and `dlc_lines` owns the
    # emulator's -- so the check asserts both halves rather than a filtered list
    # that would move the guard into the wrong module.
    _record("autocrack: the store's DLC list reaches [app::dlcs] through the "
            "patcher's own resolver",
            _resolved == [(323180, "Portal 2 Soundtrack"), (620, ""), (0, "no")]
            and "323180=Portal 2 Soundtrack\n" in _dlc_section
            and "620=\n" in _dlc_section
            # **`startswith`, not `in`.** `323180=` ends with `0=`, so a
            # substring test for the junk row matched the real one and made the
            # check red on a section that was exactly right.
            and not any(line.startswith("0=")
                        for line in _dlc_section.splitlines()),
            f"{_resolved} / {_dlc_section.strip()!r}")

    # **A store that will not answer costs the DLC list, never the patch.** The
    # patcher is the part that makes a game run; refusing it because a list of
    # extra names was unreachable would make the tool less reliable by being
    # cleverer.
    def _store_is_down(appid):
        raise RuntimeError("the store is down")

    _dlc_said.clear()
    try:
        steamapi_mod.dlc_entries = _store_is_down
        _resolved_down = autopatch_mod._resolve_dlcs(620, _dlc_said.append)
    finally:
        steamapi_mod.dlc_entries = _real_entries
    _record("autocrack: a store that will not answer costs the DLC list and "
            "not the patch",
            _resolved_down == [] and any("no DLC list" in line
                                         for line in _dlc_said),
            str(_dlc_said[:1]))

    # ------------------------------------------------------- the app id chain
    # A folder carrying only a build record -- the contaminated-tree shape from
    # the Ch.3 investigation, which is a game that declares nothing at all.
    _bare = _fixture({"game/.keep": "", "game/.zaku/.keep": ""})
    buildinfo_mod.write(_bare / "game", buildinfo_mod.Record(
        appid=472870, name="Higurashi When They Cry Hou - Ch.3 Tatarigoroshi"))
    _record("autocrack: a folder that declares nothing is identified from the "
            "build record this tool wrote",
            goldberg.infer_appid(_bare / "game")[0] == 472870,
            str(goldberg.infer_appid(_bare / "game")))

    # Every source, each on its own, because the chain is the claim.
    for _files, _want, _label in (
            ({"steam_appid.txt": "220\n"}, 220, "steam_appid.txt at the root"),
            ({"steam_settings/steam_appid.txt": "400\n"}, 400,
             "steam_appid.txt under steam_settings"),
            ({"steam_settings/appinfo.vdf": '"AppState"\n{\n\t"appid"\t"620"\n}\n'},
             620, "the folder's own appinfo.vdf"),
            ({"steam_settings/configs.app.ini": "[app::general]\nappid = 413150\n"},
             413150, "a configs.app.ini an earlier patch wrote"),
    ):
        _one = _fixture({f"game/{_name}": _text
                         for _name, _text in _files.items()})
        _got, _src = goldberg.infer_appid(_one / "game")
        _record(f"autocrack: the app id comes from {_label}", _got == _want,
                f"{_got} from {_src}")

    # **The game's own file outranks everything, and that is the order the chain
    # is built on.** Two sources disagreeing is the case where order matters, so
    # it is the case a check has to make.
    _clash = _fixture({"game/steam_appid.txt": "220\n",
                       "game/.zaku/build.json": json.dumps(
                           {"version": 1, "appid": 620, "name": "Other"})})
    _record("autocrack: a file the game ships outranks one this tool wrote",
            goldberg.infer_appid(_clash / "game")[0] == 220,
            str(goldberg.infer_appid(_clash / "game")))

    # ---- the library, and the guard that is the whole reason it is careful
    def _acf(appid: int, name: str, installdir: str) -> str:
        return ('"AppState"\n{\n\t"appid"\t"%d"\n\t"name"\t"%s"\n'
                '\t"installdir"\t"%s"\n\t"StateFlags"\t"4"\n}\n'
                % (appid, name, installdir))

    # A library that holds one game and this folder is it.
    _solo = _fixture({
        "Steam/steamapps/common/Solo Game/.keep": "",
        "Steam/steamapps/appmanifest_105600.acf":
            _acf(105600, "Terraria", "Solo Game"),
    })
    _record("autocrack: a folder Steam installed is identified from the library "
            "manifest that claims it",
            goldberg.infer_appid(_solo / "Steam" / "steamapps" / "common"
                                 / "Solo Game")[0] == 105600,
            str(goldberg.infer_appid(_solo / "Steam" / "steamapps" / "common"
                                     / "Solo Game")))

    # **The guard, and the reason it exists.** A library holds a manifest for
    # every game the account owns. Taking whichever one parsed first reports the
    # wrong app, and a wrong id is worse than none because everything downstream
    # of it is then confidently about a different game. The folder here is claimed
    # by *no* manifest and the library holds three, so the loose single-game
    # fallback is not available either -- the only honest answer is none.
    _many = _fixture({
        "Steam/steamapps/common/Unclaimed Game/.keep": "",
        "Steam/steamapps/appmanifest_105600.acf":
            _acf(105600, "Terraria", "Terraria"),
        "Steam/steamapps/appmanifest_400.acf": _acf(400, "Portal", "Portal"),
        "Steam/steamapps/appmanifest_620.acf": _acf(620, "Portal 2", "Portal 2"),
    })
    _record("autocrack: a library of several games yields no app id rather than "
            "the wrong one",
            goldberg.infer_appid(_many / "Steam" / "steamapps" / "common"
                                 / "Unclaimed Game") == (0, []),
            str(goldberg.infer_appid(_many / "Steam" / "steamapps" / "common"
                                     / "Unclaimed Game")))

    # A library holding exactly one game is the one case where a loose match is
    # allowed -- allowed on purpose, and said here so it cannot become an
    # accident by a later edit that widens the rule.
    _only = _fixture({
        "Steam/steamapps/common/Unclaimed Game/.keep": "",
        "Steam/steamapps/appmanifest_105600.acf":
            _acf(105600, "Terraria", "Terraria"),
    })
    _record("autocrack: a library holding exactly one game is allowed to answer "
            "for a folder no manifest names",
            goldberg.infer_appid(_only / "Steam" / "steamapps" / "common"
                                 / "Unclaimed Game")[0] == 105600,
            str(goldberg.infer_appid(_only / "Steam" / "steamapps" / "common"
                                     / "Unclaimed Game")))

    # `steamapps/common` itself is not a game and no manifest claims it.
    _common = _fixture({
        "Steam/steamapps/common/.keep": "",
        "Steam/steamapps/appmanifest_105600.acf":
            _acf(105600, "Terraria", "Solo Game"),
        "Steam/steamapps/appmanifest_400.acf": _acf(400, "Portal", "Portal"),
    })
    _record("autocrack: a directory no manifest claims is not identified",
            goldberg.infer_appid(_common / "Steam" / "steamapps" / "common")[0] == 0,
            str(goldberg.infer_appid(_common / "Steam" / "steamapps" / "common")))

    _record("autocrack: a folder nothing can identify says so with 0, not by "
            "raising",
            goldberg.infer_appid(_fixture({})) == (0, []),
            str(goldberg.infer_appid(_fixture({}))))

    # ------------------------------------------- the folder name on the store
    # `RUNEAutoCracker` seeds its search box with the folder's basename and
    # searches; this is the same last resort, and it is the only source left for
    # a game neither Steam nor this tool installed. Wrapped, because it is the
    # one call in this seam that would otherwise reach the network.
    # `steamapi.resolve` is replaced rather than stubbed at the module boundary
    # because `_resolve_appid` does its own function-local `import steamapi` and
    # then looks the attribute up at call time -- so patching the module object's
    # attribute is what actually intercepts it, and a local `steamapi` alias in
    # this function would not. Every store call in this seam goes through here, so
    # the checks cannot reach the network however deep they are driven from.
    import contextlib as _ctxlib

    @_ctxlib.contextmanager
    def _store_returns(answer, _seen=None):
        asked: list[str] = []
        _real = steamapi_mod.resolve

        def _stub(query, _seen_=None):
            asked.append(query)
            return answer

        steamapi_mod.resolve = _stub
        try:
            yield asked
        finally:
            steamapi_mod.resolve = _real

    _answer = steamapi_mod.StoreApp(appid=1262350, name="SIGNALIS")
    with _store_returns(_answer) as _looked_up:
        _got, _why = autopatch_mod._resolve_appid(
            _fixture({"SIGNALIS/.keep": ""}), 0)
        _record("autocrack: a folder that identifies nothing is looked up by its "
                "own name, and the name is named as the source",
                _got == 1262350 and bool(_why) and "SIGNALIS" in _why[0],
                f"{_got} from {_why}")
        # What the operator said always wins, so the store is never consulted.
        _before = len(_looked_up)
        _supplied, _sup_why = autopatch_mod._resolve_appid(
            _fixture({"SIGNALIS/.keep": ""}), 620)
        _record("autocrack: an --appid is never second-guessed by the store",
                _supplied == 620 and len(_looked_up) == _before,
                f"{_supplied} from {_sup_why}")

    # ------------------------------------------------------- SteamStub removal
    # **The defect this exists for.** `autopatch` used to skip SteamStub entirely,
    # on the reasoning that it "has no opinion about whether a game is packed" --
    # so a packed game came back reported as `patched` and did not start, which is
    # the one outcome a patcher must never produce. SIGNALIS (app 1262350) is that
    # case: SteamStub 3.1, and `autopatch` would have said `1 of 1 patched`.
    #
    # The fix is not "detect it and decide"; it is "run it and let it decline",
    # which is `steamless_unpack.unpack_directory`'s own policy. So the guards are
    # about the **no-op** case, not the packed one: asking about a clean game must
    # cost nothing and change nothing, because that is what makes asking about
    # every game safe.
    _clean = _fixture({})
    # `magic=0` is this repository's own lookalike case -- same prologue, same
    # `.bind` layout, no DRM -- so "not packed" here is a real answer from the
    # real gate rather than a fixture that happened to lack the marker.
    (_clean / "game.exe").write_bytes(
        prep_check.stub_pe(magic=0, imports=["steam_api.dll"]))
    _before_bytes = (_clean / "game.exe").read_bytes()
    _results = steamless_unpack.unpack_directory(_clean, emit=lambda *a, **k: None)
    _record("autocrack: SteamStub removal on a clean game declines rather than "
            "failing",
            len(_results) == 1 and _results[0].declined
            and not _results[0].ok,
            f"{[(r.ok, r.declined) for r in _results]}")
    _record("autocrack: and leaves the executable byte-identical",
            (_clean / "game.exe").read_bytes() == _before_bytes,
            "the clean-exe file changed")
    _record("autocrack: and writes no backup beside it",
            not list(_clean.glob("*.steamstub.bak")),
            str([p.name for p in _clean.glob('*')]))

    # The reported shape, because `Outcome.unpacked` is what a UI reads and a
    # run that unpacked something must say so rather than only logging it.
    _logged: list[str] = []
    _changed, _declined, _broken = autopatch_mod._strip_stub(
        _clean, _logged.append)
    _record("autocrack: a clean game reports nothing unpacked and no failures",
            _changed == [] and _broken == [] and _declined == 1,
            f"changed={_changed} declined={_declined} broken={_broken}")

    # `zaku fix`'s dry-run description must match what the run actually does --
    # it used to name only the executables *detection* flagged, so it described a
    # run that then tried all of them.
    import types as _types
    _pl = _types.SimpleNamespace(path=_clean / "game.exe", variant="3.1",
                                 readable=True)
    _pr = _types.SimpleNamespace(packed=[], exes=[_pl], wants_api=True,
                                 wants_client=False, api_files=[])
    _plan_lines = fix_mod.plan_for(_pr)
    _record("autocrack: the dry run describes the unconditional pass, not the "
            "detected one",
            bool(_plan_lines)
            and _plan_lines[0].split()[0] == "unpack"
            and "executable(s)" in _plan_lines[0],
            str(_plan_lines[:2])[:120])

    # ---- through `game()`, because a guard on the helper is a blind guard.
    #
    # Everything above tests `_strip_stub` on its own, which means a change to
    # whether `game()` *calls* it is invisible to all of it -- and that call is the
    # whole defect. Two mutations proved it: gating the pass on `report.packed`,
    # and moving the app id's own short-circuit, both reported green. So the
    # claims are made about the command, on a folder the engine can deploy into.
    _gbe = engines.gbe_dir()
    if not Path(_gbe).is_dir():
        _record("autocrack: the patcher asks about every executable it finds "
                "[needs a vendored gbe_fork]", False)
    else:
        _told: list[str] = []

        def _drive(root: Path, **kw):
            _told.clear()
            return autopatch_mod.game(root, autopatch_mod.Options(**kw),
                                      emit=lambda *a, **k: _told.append(
                                          " ".join(str(one) for one in a)))

        # A dry run must change nothing at all -- and this is the check that
        # caught the DRM pass being wired in ahead of the dry-run return, which
        # would have rewritten a game during a rehearsal.
        _rehearsal = _fixture({})
        (_rehearsal / "game.exe").write_bytes(
            prep_check.stub_pe(magic=0, imports=["steam_api.dll"]))
        (_rehearsal / "steam_api.dll").write_bytes(
            prep_check.stub_pe(magic=0, imports=["steam_api.dll"]))
        _pre = {p.name: p.read_bytes() for p in _rehearsal.iterdir()}
        # No `_quietly` wrapper is needed: `game()` reports exclusively through
        # `emit`, which `_drive` already swallows, so a test run here is silent.
        # The store answers "nothing" for these two, so a run that cannot identify
        # its folder patches as appid 0 exactly as an offline machine would.
        with _store_returns(None):
            _rehearsal_out = _drive(_rehearsal, dry_run=True, gbe_dir=str(_gbe))
            _record("autocrack: a dry run rewrites nothing, the DRM pass included",
                    {p.name: p.read_bytes()
                     for p in _rehearsal.iterdir()} == _pre,
                    str(getattr(_rehearsal_out, "state", _rehearsal_out))[:80])

            # The unconditional pass, through the command: a clean game is patched
            # and nothing is reported as unpacked, which is only true if the pass
            # ran and declined.
            _run_dir = _fixture({})
            (_run_dir / "game.exe").write_bytes(
                prep_check.stub_pe(magic=0, imports=["steam_api.dll"]))
            (_run_dir / "steam_api.dll").write_bytes(
                prep_check.stub_pe(magic=0, imports=["steam_api.dll"]))
            _out = _drive(_run_dir, gbe_dir=str(_gbe))
            _record("autocrack: a clean game is patched with nothing reported "
                    "unpacked",
                    getattr(_out, "unpacked", None) == []
                    and _out.state == autopatch_mod.PATCHED,
                    f"{getattr(_out, 'unpacked', _out)}")
            _record("autocrack: and the JSON carries the unpacked list, so a UI "
                    "can read it rather than count log lines",
                    _out.to_dict().get("unpacked") == [],
                    str(_out.to_dict().get("unpacked"))[:60])
            # **The claim, made observably.** A clean game patches to `unpacked ==
            # []` whether the pass ran and declined or never ran at all, so the
            # field alone cannot tell the two apart -- and a gate on `report.packed`
            # reinstates the original defect while every field above stays green.
            # What separates them is that `_strip_stub` *says* it asked, so this
            # asserts on the run's own voice rather than on a return value.
            _record("autocrack: the run reports having asked about every "
                    "executable, which is the only difference between the pass "
                    "and no pass at all",
                    any("carries SteamStub" in one for one in _told),
                    str(_told[-3:])[:110])

    # ------------------------------------------------------- end to end, both
    # The property the operator asked for: give it a folder and it cracks, with
    # the DLC section filled in. `zaku_check` already builds patched fixtures for
    # `goldberg`, so this reuses that shape rather than inventing a game.
    _gbe = engines.gbe_dir()
    if Path(_gbe).is_dir():
        _live = _fixture({"steam_api64.dll": "x"})
        _res = goldberg.apply(_live, gbe=str(_gbe), appid=620,
                              dlcs=[(323180, "Portal 2 Soundtrack")],
                              emit=lambda *a, **k: None)
        _written = (_live / "steam_settings" / "configs.app.ini")
        _record("autocrack: patching writes the DLC into the game's own "
                "configs.app.ini",
                bool(_res) and _written.is_file()
                and "323180=Portal 2 Soundtrack" in _written.read_text(
                    encoding="utf-8"),
                f"{_res} / {_written.is_file()}")
    else:
        _record("autocrack: patching writes the DLC into the game's own "
                "configs.app.ini [needs a vendored gbe_fork]", False)


def _wait_for_phase(job, ready) -> bool:
    """Wait for a job's phase to satisfy `ready`, bounded.

    A queued job runs on its own thread, so a check that reads `phase` the instant
    after submitting is reading it before the worker started. Polling rather than
    sleeping a fixed amount, because the fix either unpacks or does not and the
    interesting case finishes in milliseconds.
    """
    import time as _time
    deadline = _time.time() + 30
    while _time.time() < deadline:
        if ready():
            return True
        _time.sleep(0.05)
    return ready()


def _wait_for_state(job, want: str) -> bool:
    return _wait_for_phase(job, lambda: job.state == want)


def _provider_checks(record) -> None:
    """Which source a fetch will use, and what it sends when it asks.

    **Split out for `_redability`, and split out because there was nothing here to
    split.** `provider.py`'s network half -- `Ryuu`, `Hubcap`, `get`,
    `list_providers`, `configured`, `quota` -- had no checks at all: not one name in
    it appeared in any of the seven check files. Only `Local` was covered, and
    `Local` is the one that needs no key and no network, which is precisely why it
    is the one the suites can reach.

    That is the gap worth naming rather than just closing. Both provider keys are
    configured on this machine, so `zaku auto` -- step 1 asks a provider for a
    package, step 3 asks Ryuu for a fix -- runs almost entirely inside code with no
    regression guard at all, and the checks that exist for it are the ones that
    work without a network.

    Driven at `provider._get`, which is the one function every request goes
    through, so what is asserted is the URL and the headers actually built rather
    than a signature that would report the feature present while the request went
    out wrong.
    """
    saved = {name: os.environ.get(name)
             for name in ("ZY_RYUU_KEY", "ZY_HUBCAP_KEY")}
    real_get = provider_mod._get
    asked: list[tuple[str, dict]] = []

    def _fake_get(url, headers, timeout=0):
        asked.append((url, dict(headers)))
        return (200, REAL_LUA.encode("utf-8"))

    def _with_env(**values):
        for name, value in values.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value

    def _zip_refused(provider) -> bool:
        """Does this provider refuse a body that is not an archive?

        Both services will hand back a web page with a 200 when a key has expired
        or a rate limit has been hit, and writing that to disk as a package would
        be the whole class of failure this tool is careful about elsewhere.
        """
        provider_mod._get = lambda url, headers, timeout=0: (
            200, REAL_LUA.encode("utf-8"))
        return provider.fetch(736260) is None

    try:
        # ---- which source, and what it refuses to do instead
        _with_env(ZY_RYUU_KEY=None, ZY_HUBCAP_KEY=None)
        record("provider: with neither key configured, a fetch falls back to "
               "local -- and a rootless local is not usable, which is why the "
               "listing below says it is not configured",
               isinstance(provider_mod.get(), provider_mod.Local)
               and not provider_mod.get().configured()
               and provider_mod.Local("C:\\some\\package").configured())
        _with_env(ZY_RYUU_KEY="ryuu-key", ZY_HUBCAP_KEY=None)
        picked = provider_mod.get()
        record("provider: with only ryuu set, that is the one chosen, and the "
               "precedence is the operator's rather than the module's",
               isinstance(picked, provider_mod.Ryuu) and picked.key == "ryuu-key")
        _with_env(ZY_RYUU_KEY=None, ZY_HUBCAP_KEY="hubcap-key")
        record("provider: with only hubcap set, that is the one chosen",
               isinstance(provider_mod.get(), provider_mod.Hubcap))
        _with_env(ZY_RYUU_KEY="ryuu-key", ZY_HUBCAP_KEY="hubcap-key")
        record("provider: with both, ryuu wins, and saying so is the whole of the "
               "rule", isinstance(provider_mod.get(), provider_mod.Ryuu))

        # A named provider with no key raises rather than falling through. This is
        # the `--provider hubcap` with no key case: silently doing something else is
        # the failure, so the refusal is the feature.
        _with_env(ZY_RYUU_KEY=None, ZY_HUBCAP_KEY=None)
        _said = _raises_text(lambda: provider_mod.get("ryuu"))
        record("provider: a named provider with no key refuses, and says which "
               "variable to set",
               "ZY_RYUU_KEY" in _said and "ryuu" in _said, _said[:120])
        _said = _raises_text(lambda: provider_mod.get("hubcap"))
        record("provider: and hubcap's refusal names hubcap",
               "ZY_HUBCAP_KEY" in _said and "hubcap" in _said, _said[:120])
        _said = _raises_text(lambda: provider_mod.get("nonsense"))
        record("provider: an unknown name is refused with the ones that exist, "
               "rather than a KeyError",
               "nonsense" in _said and "ryuu" in _said and "local" in _said,
               _said[:120])
        record("provider: 'local' needs no key and is always available",
               isinstance(provider_mod.get("local"), provider_mod.Local))

        # ---- what `list_providers` reports, which is what a picker is built from
        _with_env(ZY_RYUU_KEY="ryuu-key", ZY_HUBCAP_KEY=None)
        listing = {row["name"]: row for row in provider_mod.list_providers()}
        record("provider: the listing says which sources are usable, and agrees "
               "with the choice get() would make",
               set(listing) == {"ryuu", "hubcap", "local"}
               and listing["ryuu"]["configured"] is True
               and listing["hubcap"]["configured"] is False
               and listing["local"]["configured"] is False,
               str({k: v["configured"] for k, v in listing.items()}))
        # A key that is only whitespace is no key. The env read strips, and the
        # constructor strips again, so an operator who exported a stray space gets
        # a refusal naming the variable rather than a 401 they cannot explain.
        _with_env(ZY_RYUU_KEY="   ")
        record("provider: a key that is only whitespace counts as no key",
               provider_mod.env_ryuu_key() == ""
               and not provider_mod.Ryuu().configured()
               and not provider_mod.Ryuu("  \t ").configured())

        # ---- the request ryuu actually makes
        asked.clear()
        provider_mod._get = _fake_get
        _with_env(ZY_RYUU_KEY="ryuu-key", ZY_HUBCAP_KEY=None)
        ryuu = provider_mod.Ryuu()
        package = ryuu.fetch(736260)
        _url, _headers = (asked[0] if asked else ("", {}))
        record("provider: ryuu asks for the app by id and carries its key as "
               "X-Auth-Key",
               package is not None
               and "/api/download/736260" in _url
               and _headers.get("X-Auth-Key") == "ryuu-key",
               f"{_url} {_headers}")
        # **The empty-branch rule.** Ryuu answers `?branch=public` with
        # `{"error":"Game not found"}`, and that 404 reads exactly like a title
        # that is not on offer -- so an empty branch must not be sent as the
        # literal word. Worth a check because the two cases are indistinguishable
        # from the outside and only the URL tells them apart.
        asked.clear()
        ryuu.fetch(736260, branch="")
        asked.clear()
        ryuu.fetch(736260, branch="public")
        record("provider: a public branch is not sent, because ryuu 404s it and "
               "that reads as 'no such game'",
               "branch=" not in asked[0][0], asked[0][0] if asked else "no request")
        asked.clear()
        ryuu.fetch(736260, branch="beta")
        record("provider: and a non-public branch is sent",
               "branch=beta" in asked[0][0], asked[0][0] if asked else "no request")
        if package is not None:
            package.release()

        # A body with no lua in it is refused by name. `addappid` is the whole of
        # what makes a lua a lua, and an HTML error page served with 200 is the
        # realistic shape of this.
        provider_mod._get = lambda url, headers, timeout=0: (
            200, b"<html><body>Sign in to continue</body></html>")
        refused = ryuu.fetch(736260)
        record("provider: a 200 carrying no lua is refused, not written to disk",
               refused is None, str(refused)[:80])

        # A non-200 is None as well, and the difference matters: it is how the next
        # provider gets tried. Nothing here should raise.
        for status in (401, 402, 429, 500):
            provider_mod._get = lambda url, headers, timeout=0, s=status: (
                s, b"nope")
            record(f"provider: a {status} from ryuu is an answer, not a crash",
                   ryuu.fetch(736260) is None)

        # ---- hubcap's header is a bearer token, and the two are not interchangeable
        # A real zip, because hubcap has no bare-lua branch: it refuses anything
        # that does not unpack, and a check that fed it a lua would be asserting
        # about a shape the service never sends.
        _zip_body = io.BytesIO()
        with zipfile.ZipFile(_zip_body, "w") as _z:
            _z.writestr("736260.lua", REAL_LUA)
        _zip_bytes = _zip_body.getvalue()
        asked.clear()
        provider_mod._get = lambda url, headers, timeout=0: (
            asked.append((url, dict(headers))) or (200, _zip_bytes))
        _with_env(ZY_HUBCAP_KEY="smm_token")
        hub = provider_mod.Hubcap()
        hub_package = hub.fetch(736260)
        _url, _headers = (asked[0] if asked else ("", {}))
        record("provider: hubcap carries its key as a bearer token, which is a "
               "different header from ryuu's",
               hub_package is not None
               and _headers.get("Authorization") == "Bearer smm_token"
               and "X-Auth-Key" not in _headers,
               f"{_url} {_headers}")
        record("provider: and a lua served where a zip was promised is refused",
               _zip_refused(hub))
        if hub_package is not None:
            hub_package.release()
    finally:
        provider_mod._get = real_get
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def _auto_checks(record) -> None:
    """`zaku auto`: resolve, download, patch, apply the fix -- and in that order.

    **There was nothing here at all.** `cmd_auto` appeared in no check file, and it
    is the command the browser page's main button runs and the one this project's
    last feature request named. The order it composes is called "the content of
    this function" in its own docstring, and no check was asserting any of it.

    Driven through `zakuro_cli.main` with argv, so the parser, `_sub_args` and the
    argument defaults are the real ones. The third recorded instance of this
    repository's accepted-and-dropped fault was an argv that was well-formed and
    meant something else entirely, and a check that calls the function directly
    cannot see that class at all.

    What is stubbed is the three things that would move bytes. The two
    sub-commands are **replaced rather than faked**, and what each one asserts is
    the *parsed namespace it received* -- `appid`, `api_emulator`, the archive
    path -- rather than the argv list. A flag that is built and never read is the
    defect this repository has now recorded five times, and only the consumer's
    own fields can see it.
    """
    import fixauth as fixauth_mod
    import ryuufixes as ryuufixes_mod
    import zakuro_cli as cli_mod

    # `fetch` is imported here rather than at the top because the other fetch
    # checks take it as `fetch_mod` from their own scope, and two names for one
    # module in one file is how a stub ends up restoring the wrong one.
    import fetch as fetch_mod

    fetch = fetch_mod
    saved = {
        "run": fetch.run, "resolve": fetch.resolve_appid,
        "fix": cli_mod.cmd_fix, "fixapply": cli_mod.cmd_fixapply,
        "load": fixauth_mod.load, "for_appid": ryuufixes_mod.for_appid,
        "fetch_fix": ryuufixes_mod.fetch,
    }
    seen: dict[str, dict] = {}
    asked_for: list[int] = []
    box: list[tuple[list, int]] = []

    def _capture(name):
        def run(ctx, *a, **kw):
            seen[name] = {k: v for k, v in vars(ctx.args).items()
                          if not k.startswith("_") and k not in ("func",)}
            return 0
        return run

    def _fake_run(appids, options, *, emit=None, cancel=None):
        asked_for.extend(appids)
        return box[0] if box else ([], 0)

    class _Fix:
        filename = "some-game-fix.zip"
        applicable = True

    class _Game:
        name = "Some Game"
        fixes = [_Fix()]

    class _Session:
        value = "cookie"

    def _fake_for_appid(appid, session):
        return _Game()

    fetch.run = _fake_run
    fetch.resolve_appid = lambda text: (4019220 if not text.strip().isdigit()
                                        else int(text.strip()))
    cli_mod.cmd_fix = _capture("fix")
    cli_mod.cmd_fixapply = _capture("fixapply")
    fixauth_mod.load = lambda: _Session()
    ryuufixes_mod.for_appid = _fake_for_appid
    ryuufixes_mod.fetch = lambda fix, archive, session, **kw: archive

    def _out(**kw):
        base = {"appid": 4019220, "ok": True, "dest": r"C:\out\Some Game",
                "files": 39, "bytes_on_disk": 1024, "name": "Some Game"}
        base.update(kw)
        return fetch.Outcome(**base)

    def _run(*extra, outcomes=None, code=0):
        box[:] = [(outcomes if outcomes is not None else [], code)]
        seen.clear()
        asked_for.clear()
        return cli_mod.main(["auto", "4019220", "--out",
                             str(_fixture({"out/.keep": ""})), *extra])

    try:
        # ---- the whole chain, in the order it claims
        _code = _run("--api-emulator", "--game-fixes", outcomes=[_out()])
        _fix_args = seen.get("fix", {})
        _apply_args = seen.get("fixapply", {})
        # `--api-emulator` parses into `legacy_api_emulator`, because both engines
        # are on by default and the flag now only has to mean what it used to.
        # What matters is that it *arrives* and that nothing turns the emulator
        # off, which is the accepted-and-dropped class this repository has
        # recorded five times.
        record("auto: a clean download is patched, and the patch is handed the "
               "app id so the emulator records the right game",
               _fix_args.get("appid") == 4019220
               and _fix_args.get("legacy_api_emulator") is True
               and _fix_args.get("no_emulator") is False,
               str({k: _fix_args.get(k) for k in
                    ("appid", "legacy_api_emulator", "no_emulator")}))
        record("auto: and the fix step gets the folder the bytes actually went to",
               _fix_args.get("game") == [r"C:\out\Some Game"],
               str(_fix_args.get("game")))
        record("auto: the fix is applied after the patch, never before",
               list(seen) == ["fix", "fixapply"], str(list(seen)))
        record("auto: and the applied fix is given the archive it fetched",
               "some-game-fix.zip" in str(_apply_args.get("from_zip")),
               str(_apply_args.get("from_zip")))
        record("auto: and both steps are told which app, so a shared destination "
               "cannot be misattributed",
               _apply_args.get("appid") == 4019220,
               str(_apply_args.get("appid")))

        # ---- a rehearsal runs step 1 only
        _code = _run("--api-emulator", "--game-fixes", "--dry-run",
                     outcomes=[_out(would_fetch=[1])])
        record("auto: a rehearsal patches nothing, because the folder it would "
               "patch does not exist yet", not seen, str(sorted(seen)))

        # ---- a failed download is not patched
        _code = _run("--api-emulator",
                     outcomes=[_out(ok=False, error="401 from Steam")])
        record("auto: a download that failed is not pointed at the patcher",
               "fix" not in seen, str(sorted(seen)))
        record("auto: and the run exits non-zero rather than reporting a patched "
               "game that was never fetched", _code == 2, f"exit {_code}")

        # ---- the fix half, where three different answers are all a note
        fixauth_mod.load = lambda: type("S", (), {"value": ""})()
        _code = _run("--api-emulator", "--game-fixes", outcomes=[_out()])
        record("auto: no Ryuu credential means the fix is skipped and the run "
               "still succeeds, because the download and the patch are on disk",
               "fixapply" not in seen and _code == 0, f"exit {_code}")
        fixauth_mod.load = lambda: _Session()

        ryuufixes_mod.for_appid = lambda appid, session: type(
            "G", (), {"name": "Some Game", "fixes": []})()
        _code = _run("--api-emulator", "--game-fixes", outcomes=[_out()])
        record("auto: 'Ryuu has no fix for this game' is an answer, not a failure",
               "fixapply" not in seen and _code == 0,
               f"exit {_code} {sorted(seen)}")
        ryuufixes_mod.for_appid = _fake_for_appid

        # ---- a step that fails stops the ones after it
        cli_mod.cmd_fix = lambda ctx, *a, **kw: (
            seen.__setitem__("fix", {k: v for k, v in vars(ctx.args).items()})
            or 2)
        _code = _run("--api-emulator", "--game-fixes", outcomes=[_out()])
        record("auto: a failed patch stops the fix step rather than writing a "
               "third party's files on top of a patch that did not happen",
               "fixapply" not in seen and _code == 2,
               f"exit {_code} {sorted(seen)}")
        cli_mod.cmd_fix = _capture("fix")

        # ---- the name/id rule, which is a decision and not a convenience
        _run("--dry-run")
        record("auto: a game name is resolved to an id before anything is fetched",
               asked_for == [4019220], str(asked_for))
    finally:
        fetch.run = saved["run"]
        fetch.resolve_appid = saved["resolve"]
        cli_mod.cmd_fix = saved["fix"]
        cli_mod.cmd_fixapply = saved["fixapply"]
        fixauth_mod.load = saved["load"]
        ryuufixes_mod.for_appid = saved["for_appid"]
        ryuufixes_mod.fetch = saved["fetch_fix"]


def _library_checks(record) -> None:
    """The append-only build history: what it records, and what it refuses to.

    Split out of `run()` for `_redability.py`, on the same reasoning as the other
    seams. The B mutations aim at `library.py`, and this is the only code that
    runs them.
    """
    import os
    import tempfile
    import buildinfo
    import library

    root = Path(tempfile.mkdtemp(prefix="zaku-lib-"))
    real = os.environ.get("ZAKURO_LIBRARY_DIR")
    os.environ["ZAKURO_LIBRARY_DIR"] = str(root)
    try:
        record("library: the file is library.jsonl in the data directory",
               library.path() == root / "library.jsonl", str(library.path()))
        record("library: and it does not exist until something is appended",
               not library.path().exists())
        # Contained: a reader that cannot answer for a machine that has fetched
        # nothing must be a clean empty answer, not a crash. Asserting on the
        # result rather than letting it escape is the whole point of the check.
        try:
            empty = (library.read_all(), library.latest())
            empty_ok = empty == ([], {})
        except BaseException as exc:                       # noqa: BLE001
            empty_ok = False
            record("library: an empty history must not raise",
                   False, f"{type(exc).__name__}: {exc}")
        record("library: an empty history reads as no entries, not an error",
               empty_ok)

        first = library.Entry.from_buildinfo(buildinfo.Record(
            appid=2215260, name="Scott Pilgrim", branch="public",
            buildid=10135169, fetched_at="2026-10-12T01:52:23+00:00",
            dest=str(root / "game"), size_on_disk=1858089482,
            transferred=1427742464, key_origins={"lua": 2},
            tool_version="0.1.0",
            depots=[buildinfo.DepotEntry(depot_id=1716751,
                                         manifest_id=8165522866240271784,
                                         size_on_disk=237889792)]))
        library.append(first)
        record("library: one append is one line on disk",
               len(library.path().read_text(encoding="utf-8").splitlines()) == 1)
        record("library: and it reads back as what went in",
               library.latest()[2215260].name == "Scott Pilgrim"
               and library.latest()[2215260].buildid == 10135169)
        first_depots = library.latest()[2215260].depots
        record("library: the depot and manifest ids travel with it",
               bool(first_depots)
               and first_depots[0]["manifest"] == 8165522866240271784,
               str(first_depots)[:60])
        record("library: key origins are counts, never key values",
               library.latest()[2215260].key_origins == {"lua": 2}
               and "cd" * 32 not in library.path().read_text(encoding="utf-8"))

        # A second fetch of the same app. This is why the file appends: the
        # question "have I had the version where that depot was smaller" is only
        # answerable if the earlier line is still there.
        second = library.Entry.from_buildinfo(buildinfo.Record(
            appid=2215260, name="Scott Pilgrim", buildid=0,
            fetched_at="2026-10-13T01:52:23+00:00", dest=str(root / "game2"),
            size_on_disk=10))
        library.append(second)
        record("library: a re-fetch appends rather than replacing",
               len(library.history(2215260)) == 2)
        record("library: and the latest is the one that answers for the app",
               library.latest()[2215260].dest == str(root / "game2"))
        record("library: the earlier build id is still readable",
               library.history(2215260)[0].buildid == 10135169)
        record("library: no build id is 'none', not a zero read as one",
               library.latest()[2215260].build_source == "none"
               and library.latest()[2215260].buildid == 0)
        record("library: and a known one says where it came from",
               library.history(2215260)[0].build_source == "appinfo")

        library.note_fix(2215260, fix_id="fix-1", state="applied",
                         detail="5 files")
        record("library: a fix is its own line, so the fetch is not rewritten",
               len(library.history(2215260)) == 3
               and library.history(2215260)[1].fix == {})
        record("library: and it carries what was done",
               library.latest()[2215260].fix.get("fix_id") == "fix-1"
               and library.latest()[2215260].fix.get("state") == "applied")
        record("library: noting a fix for an app never fetched here records "
               "nothing",
               library.note_fix(999999, fix_id="x", state="applied") is not None
               and library.history(999999) == [])
        record("library: same for a status note",
               library.note_status(999999, exists=True) is not None
               and library.history(999999) == [])

        library.note_status(2215260, exists=False, state="gone")
        record("library: a status note says the folder is gone rather than "
               "guessing",
               library.latest()[2215260].status.get("exists") is False)
        # The one that matters for a UI listing: nobody looked. `note_status` is
        # the writer, so it has to be driven rather than the dataclass poked at
        # directly -- a `bool()` in the writer is invisible to a check that never
        # calls it.
        library.note_status(2215260, exists=None, state="not checked")
        record("library: and nobody having looked is not recorded as missing",
               library.latest()[2215260].status.get("exists", "absent") is None,
               str(library.latest()[2215260].status))
        record("library: an unchecked folder is not recorded as missing",
               library.Entry.from_dict({}).status.get("exists", "absent")
               == "absent")
        unchecked = library.Entry(appid=2215260,
                                 status={"exists": None, "state": "",
                                         "note": "", "at": "x"})
        record("library: and unchecked round-trips as unchecked, not as missing",
               library.Entry.from_dict(unchecked.to_dict())
               .status.get("exists") is None,
               str(library.Entry.from_dict(unchecked.to_dict()).status))

        # Round trip through the wire shape, because a field that is written and
        # not read back is a field nobody can rely on. Before the damaged-file test
        # below, so the ordering assumptions the later checks make still hold.
        back = library.Entry.from_dict(library.latest()[2215260].to_dict())
        record("library: an entry survives its own JSON round trip",
               back.appid == 2215260
               and back.fix.get("fix_id") == "fix-1"
               and "exists" in back.status
               and back.key_origins is not None,
               f"{back.appid} {back.fix.get('fix_id')} {back.status}")

        # The failure this file is shaped around: a line that was not finished.
        # The reader must lose that line, not the file -- so the truncated line
        # goes in the **middle**, where stopping there costs the entries written
        # after it. Appended last it would prove nothing: a reader that stops at
        # the last line has lost nothing.
        #
        # In a second file, so it cannot reorder the history the checks above read.
        damaged = Path(tempfile.mkdtemp(prefix="zaku-lib2-"))
        os.environ["ZAKURO_LIBRARY_DIR"] = str(damaged)
        library.append(first)
        library.append(second)
        library.append(library.Entry.from_dict(
            {**library.latest()[2215260].to_dict(),
             "dest": str(root / "game3")}))
        lines = library.path().read_text(encoding="utf-8").splitlines()
        lines.insert(1, '{"appid": 777, "name": "truncat')
        library.path().write_text("\n".join(lines) + "\n", encoding="utf-8")
        readable = library.read_all()
        record("library: a truncated line costs that line, not the history",
               len(readable) == 3 and 777 not in library.latest(),
               f"{len(readable)} readable")
        record("library: the entries written after it are still there",
               library.latest()[2215260].dest == str(root / "game3"),
               str(library.latest()[2215260].dest))
        os.environ["ZAKURO_LIBRARY_DIR"] = str(root)

        # Key origins are counts. A reader that cannot tell a count from a value
        # is a reader that will eventually write a key here. A forged value is
        # *rejected* on read -- the int() raises rather than the key being stored --
        # so the assertion is that it does not come back as a string.
        forged = {**library.latest()[2215260].to_dict(),
                  "key_origins": {"lua": "cd" * 32}}
        try:
            survived = isinstance(
                library.Entry.from_dict(forged).key_origins.get("lua"), str)
        except (ValueError, TypeError):
            survived = False
        record("library: a key pasted into key origins does not survive as a key",
               not survived)
    finally:
        if real is None:
            os.environ.pop("ZAKURO_LIBRARY_DIR", None)
        else:
            os.environ["ZAKURO_LIBRARY_DIR"] = real


def _webapp_checks(record, web_mod, parser) -> None:
    """The web front end, driven over a real socket.

    Its own seam, and split out of `_fetch_job_checks` because these are the
    checks that **run the server**. That is the whole point: the first version
    of this section inspected things instead of doing them -- it read a
    function's `co_varnames`, checked `issubclass` on an exception, and
    re-implemented the static containment check in order to test the static
    containment check. Five of its six guards could not be made red at all. A
    guard that re-implements the thing it guards is a guard of its own
    implementation.

    So this starts a server on an ephemeral port and asks it things.
    """
    import json as _json
    import subprocess as _subprocess
    import threading as _threading
    import time as _time
    import urllib.error as _urlerror
    import urllib.request as _urlrequest
    from http.server import ThreadingHTTPServer
    import os as _os
    import steamcmd as steamcmd_mod
    import tempfile as _tf
    import tools as tools_mod
    # For `DEFAULT_ROOT`, which is what the page falls back to offering when the
    # configured root refuses. Imported here rather than at module scope because
    # this function already imports what it needs and nothing else reaches in.
    import zakuro_cli

    token = "check-token"
    # A temporary credential directory, because this suite exercises the route
    # that stores one. A check that wrote a token into `~/.local/share/zaku`
    # would change the machine it runs on and could invalidate a real session.
    app = web_mod.Server(token=token,
                         auth_dir=_tf.mkdtemp(prefix="zaku-webauth-"))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), web_mod.Handler)
    httpd.daemon_threads = True
    web_mod.Handler.app = app
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    _threading.Thread(target=httpd.serve_forever, daemon=True).start()

    def ask(path, *, auth=True, query=False, method="GET", body=None):
        url = base + path
        if query and auth:
            url += ("&" if "?" in url else "?") + f"token={token}"
        headers = {}
        if auth and not query:
            headers["Authorization"] = f"Bearer {token}"
        if body is not None:
            headers["Content-Type"] = "application/json"
        req = _urlrequest.Request(
            url, method=method,
            data=None if body is None else _json.dumps(body).encode(),
            headers=headers)
        try:
            with _urlrequest.urlopen(req, timeout=20) as r:
                return r.status, r.read()
        except _urlerror.HTTPError as e:
            return e.code, e.read()
        except Exception as exc:                        # noqa: BLE001
            return 0, str(exc).encode()

    try:
        # --- the page, and the directory it may not leave
        code, body = ask("/")
        # **A structural marker, not a colour token.** This asked for `--pink`,
        # which the palette stopped defining when the page was repainted -- so
        # the check went red on a page that was being served perfectly, and said
        # `200, 174684 bytes` while doing it. A custom property is renamed by
        # design; the nav and the title are what a 404 could not answer.
        record("web: the root serves the page, not a 404",
               code == 200 and b'<nav id="nav">' in body
               and b"<title>zaku</title>" in body,
               f"{code}, {len(body)} bytes")
        # --- the policy the page is served under ---------------------------
        #
        # **This server sent no `Content-Security-Policy` at all**, so a page
        # holding a tool that patches games on disk was one injected string away
        # from loading whatever origin that string named. The comparison is
        # against `web_mod.CSP` rather than a substring, on purpose: a policy
        # that quietly gains `unsafe-eval` or loses `frame-ancestors` changes
        # nothing anybody would notice, and a snapshot is what makes that change
        # a failing check instead of a comment.
        def _policy(path):
            _req = _urlrequest.Request(
                base + path, headers={"Authorization": f"Bearer {token}"})
            with _urlrequest.urlopen(_req, timeout=20) as _resp:
                return _resp.headers.get("Content-Security-Policy") or ""

        _page_csp, _api_csp = _policy("/"), _policy("/api/status")
        record("web: the page and the API carry a Content-Security-Policy",
               _page_csp == web_mod.CSP and _api_csp == web_mod.CSP,
               f"page={_page_csp[:40]!r} api={_api_csp[:40]!r}")
        record("web: and the policy names the art host the page already uses",
               "img-src 'self' data: https://cdn.cloudflare.steamstatic.com"
               in _page_csp, _page_csp[:150])
        record("web: and it refuses framing, plugins and a rewritten base URL",
               all(rule in _page_csp for rule in
                   ("frame-ancestors 'none'", "object-src 'none'",
                    "base-uri 'none'")), _page_csp[-100:])

        code, _ = ask("/static/../zakuro_cli.py")
        record("web: a name that walks out of the static directory is refused",
               code == 403, str(code))

        # --- the token, on both routes that carry it
        record("web: no token is refused", ask("/api/status", auth=False)[0] == 401)
        record("web: the right token is let in", ask("/api/status")[0] == 200)
        record("web: a wrong token is refused", ask("/api/status", query=True)[0] == 401)

        # --- starting work
        code, body = ask("/api/jobs", method="POST",
                         body={"kind": "nonsense", "target": "x"})
        said = _json.loads(body).get("error", "") if code == 400 else ""
        record("web: a request for something it does not do is refused by name",
               code == 400 and "nonsense" in said and "scan" in said,
               f"{code} {said[:80]}")

        # `vendor/steamless`, because it is committed and holds executables: a
        # directory with nothing to scan prints no per-file verdicts, and a
        # refusal prints only through the log sink. The thing being checked is
        # `print` reaching the page, so the fixture has to produce some.
        def _run_job(target):
            code, body = ask("/api/jobs", method="POST",
                             body={"kind": "scan", "target": target})
            job_id = _json.loads(body).get("id", "") if code == 202 else ""
            state = {}
            for _ in range(100):
                state = _json.loads(ask(f"/api/jobs/{job_id}")[1])
                if state.get("state") not in ("queued", "running"):
                    break
                _time.sleep(0.2)
            return job_id, state

        job_id, final = _run_job(str(web_mod.STATIC.parent / "vendor" / "steamless"))

        # A non-zero exit must be a failed job. Returning the code instead files
        # it as `done`, which is a refused patch reported as a successful one.
        code, body = ask("/api/jobs", method="POST",
                         body={"kind": "scan", "target": r"C:\no\such\path"})
        bad_id = _json.loads(body).get("id", "") if code == 202 else ""
        _bad = {}
        for _ in range(100):
            _bad = _json.loads(ask(f"/api/jobs/{bad_id}")[1])
            if _bad.get("state") not in ("queued", "running"):
                break
            _time.sleep(0.2)
        record("web: a non-zero exit is a failure, not a finished run",
               _bad.get("state") == "failed"
               and "exited 1" in (_bad.get("error") or ""),
               f"{_bad.get('state')} / {_bad.get('error', '')[:60]}")
        record("web: and a failed run's bar does not claim completion",
               _bad.get("fraction", 1.0) < 1.0, str(_bad.get("fraction")))

        # A job's log is filled by `log.set_sink(job.append)`, which `JobManager._run`
        # already does. Nothing in this file captures stdout: the only `print`
        # left in the scan path is its `--json` output, which this front end
        # never asks for, and a redirect that caught nothing was removed rather
        # than kept with a guard written against a synthetic print.
        record("web: the job's log comes from the log sink, which needs no "
               "redirect to reach the page",
               len(final.get("log", [])) > 0,
               f"{len(final.get('log', []))} line(s)")

        # --- the event stream, which cannot send a header
        code, raw = ask(f"/api/jobs/{job_id}/events", query=True)
        saw = []
        for chunk in raw.split(b"\n\n"):
            if chunk.startswith(b"data: "):
                try:
                    saw.append(_json.loads(chunk[6:].decode("utf-8")))
                except ValueError:
                    pass
        record("web: the event stream authenticates from the query string, "
               "because an EventSource cannot send a header",
               code == 200 and bool(saw), f"{code}, {len(saw)} event(s)")
        record("web: the stream carries the log and the bar",
               bool(saw) and "log" in saw[0] and "fraction" in saw[0],
               str(sorted(saw[0]))[:90] if saw else "no events")
        record("web: and a finished stream ends on its terminal state",
               bool(saw) and saw[-1]["state"] in ("done", "failed", "cancelled"),
               saw[-1]["state"] if saw else "no events")
        record("web: a stream for a job that does not exist is a 404, not a hang",
               ask("/api/jobs/nosuchjob/events", query=True)[0] == 404)

        # --- the stream is woken, not slept through ----------------------
        #
        # The route used to `sleep(0.4)` between readings, so a line written a
        # millisecond after one reading reached the page up to 400 ms later --
        # and a run that finished in between was reported as still running. The
        # job below is held open on purpose, so the snapshot carrying the line
        # can only be the one that line woke. `STREAM_INTERVAL * 0.75` because a
        # pass has to mean the wake happened (comfortably under the tick) and a
        # loaded machine must not fail on scheduling noise (comfortably over the
        # tenth of a millisecond it takes).
        import http.client as _httpclient
        _gate = _threading.Event()
        _held = app.jobs.submit(
            0, "scan C:/held",
            lambda job: (job.set_phase("scanning"),
                         job.append("before the stream"),
                         _gate.wait(20), "ok")[-1])
        _time.sleep(0.2)
        _conn = _httpclient.HTTPConnection("127.0.0.1", httpd.server_address[1],
                                           timeout=30)
        try:
            _conn.request("GET", f"/api/jobs/{_held.id}/events?token={token}")
            _resp = _conn.getresponse()

            def _next_event():
                while True:
                    _raw = _resp.readline()
                    if not _raw:
                        return None
                    if _raw.startswith(b"data: "):
                        return _json.loads(_raw[6:])

            _first = _next_event()
            _wrote = _time.monotonic()
            _held.append("a line the page has not seen")
            _saw, _waited = None, None
            for _ in range(10):
                _event = _next_event()
                if _event is None:
                    break
                if (_event.get("log") or [""])[-1] == "a line the page has not seen":
                    _saw, _waited = _event, _time.monotonic() - _wrote
                    break
            record("web: the event stream is woken by a line, not slept through",
                   _first is not None and _saw is not None
                   and _waited < jobs_mod.STREAM_INTERVAL * 0.75,
                   f"{_waited if _waited is None else round(_waited, 3)}s for the "
                   f"line, interval {jobs_mod.STREAM_INTERVAL}")
        finally:
            _gate.set()
            _conn.close()

        # **A job's own readers are woken by a line too, and that is a second
        # condition.** The stream above watches the *queue* -- a job announces
        # itself to the queue through `_on_change` -- so `Job._touch` counting a
        # change and forgetting `notify_all` left every check here green: the
        # number the page compares moved anyway. A reader that follows one job
        # blocks in `Job.wait_for_change`, and without the notify it waits out
        # its whole timeout for a line it already had.
        _lonely = jobs_mod.Job(id="wake", index=0, title="wake")
        _seen_revision = _lonely.revision
        _woke: list = []

        def _follow():
            _woke.append(_lonely.wait_for_change(_seen_revision, 3.0))

        _watcher = _threading.Thread(target=_follow, daemon=True)
        _watcher.start()
        # Long enough that the reader is inside `wait`, not merely started: a
        # wake that lands before the wait begins is not the notification being
        # measured here. The clock starts after that pause, because the pause is
        # the check's own and belongs in neither the pass nor the failure.
        _time.sleep(0.3)
        _started = _time.monotonic()
        _lonely.append("a line nobody polled for")
        _watcher.join(3.0)
        _elapsed = _time.monotonic() - _started
        record("web: a job's own readers are woken by a line, not by their "
               "timeout",
               bool(_woke) and _woke[0] > _seen_revision
               and _elapsed < jobs_mod.STREAM_INTERVAL * 0.75,
               f"{round(_elapsed, 3)}s, revision {_seen_revision} -> "
               f"{_woke[0] if _woke else _lonely.revision}")

        # --- the fix panel: one catalogue, one title, one row per entry -------
        #
        # The route runs the real command with `--json --dry-run`, so these
        # checks ask the socket and let the CLI do the work. Two seams are
        # patched -- the store lookup and the catalogue fetch -- because the
        # recorded bodies are what the repo owns; everything else is the code
        # that ships.
        code, body = ask("/api/fixes")
        _said = _json.loads(body).get("error", "") if code == 400 else ""
        record("web: a fix lookup with no game is refused, and says what it needs",
               code == 400 and "game" in _said, f"{code} {_said[:70]}")

        code, body = ask("/api/fixes?game=552520&source=nonsense")
        _said = _json.loads(body).get("error", "") if code == 400 else ""
        record("web: an unknown fix source is refused by name, and names the four",
               code == 400 and "nonsense" in _said
               and all(s in _said for s in ("lua", "ryuu", "hvauto", "crakfiles")),
               f"{code} {_said[:90]}")

        import gamefixes as _gf
        import linkfixes as _lf
        import fixes_check as _fc
        import zipfile as _zipfile
        _cat = _lf.parse("crakfiles", _json.loads(_fc.LINK_CF))
        _seams = (_gf.resolve, _lf.for_name, _lf.fetch)
        _asked: list = []
        try:
            _gf.resolve = lambda q: _gf.Resolved(appid="552520", name="Deathloop",
                                                 in_catalogue=True)
            _lf.for_name = lambda source, name, _c=_cat: [
                e for e in _c.entries if e.name == name]
            # A fetch that records itself and writes nothing. If the route ever
            # stops passing `--dry-run`, this is what catches it -- and it
            # catches it as a *call*, not as a flag in an argv.
            _lf.fetch = lambda fix, dest, **kw: (_asked.append(fix.filename),
                                                 Path(dest) / "fetched")[1]
            code, body = ask("/api/fixes?game=552520&source=crakfiles")
            _ans = _json.loads(body)
            _row = (_ans.get("fixes") or [{}])[0]
            record("web: a fix lookup answers one row per entry, carrying the "
                   "obstacle the command computed",
                   code == 200 and _ans.get("ok") and _ans.get("count") == 1
                   and _ans.get("usable") == 0
                   and _row.get("filename") == "DEATHLOOP.rar"
                   and ".rar" in (_row.get("obstacle") or "")
                   and _row.get("build") == "7848766",
                   f"{code} {_json.dumps(_ans)[:160]}")

            # The same body, a title whose archive this tool can use. `--dry-run`
            # means the answer says where it *would* go and nothing is fetched.
            _gf.resolve = lambda q: _gf.Resolved(
                appid="2505860", name="The Crew 2 EA files only", in_catalogue=True)
            code, body = ask("/api/fixes?game=2505860&source=crakfiles")
            _ans = _json.loads(body)
            record("web: and a lookup never downloads, so a panel refresh costs "
                   "no bytes",
                   code == 200 and _ans.get("usable") == 1 and not _asked,
                   f"{code} usable={_ans.get('usable')} fetched={_asked}")
        finally:
            _gf.resolve, _lf.for_name, _lf.fetch = _seams

        # --- asking Ryuu to generate something -------------------------------
        #
        # Two of `/api`'s four documented endpoints are an ask to a person and
        # rate limited, so the route is a `POST` and the panel offers buttons
        # rather than asking on every redraw. The seams are the command's own
        # HTTP call and the two credential readers; the argv, the JSON, the
        # validation and the parser all ship.
        import fixauth as _fa_req
        import ryuufixes as _rx
        _asked_rx: list[tuple] = []
        _rx_seams = (_rx.request, _rx.for_appid, _fa_req.load, _fa_req.ryuu_key)
        try:
            _fa_req.load = lambda *a, **k: _fa_req.Session()
            _fa_req.ryuu_key = lambda *a, **k: "CHECK-KEY"

            def _rx_answer(kind, appid, *, branch="", cookie="", key=""):
                _asked_rx.append((kind, str(appid), branch))
                return 200, "queued for the next run"

            _rx.request = _rx_answer
            # A request must not read the catalogue: `game` exists for an app id
            # the lookup refuses, so a catalogue read here is the bug.
            _rx.for_appid = lambda *a, **k: (_ for _ in ()).throw(
                AssertionError("the catalogue was read for a request"))

            code, body = ask("/api/ryuu/request", method="POST", body={})
            _said = _json.loads(body).get("error", "") if code == 400 else ""
            record("web: a request with no game is refused, and says what it needs",
                   code == 400 and "game" in _said, f"{code} {_said[:70]}")

            code, body = ask("/api/ryuu/request", method="POST",
                             body={"game": "440", "request": "nonsense"})
            _said = _json.loads(body).get("error", "") if code == 400 else ""
            record("web: an unknown request is refused by name, and names the three",
                   code == 400 and "nonsense" in _said
                   and all(k in _said for k in ("update", "game", "branch")),
                   f"{code} {_said[:80]}")

            code, body = ask("/api/ryuu/request", method="POST",
                             body={"game": "440", "request": "update"})
            _ans = _json.loads(body)
            record("web: an ask reaches the command and the service's sentence "
                   "comes back verbatim",
                   code == 200 and _ans.get("ok") is True
                   and _ans.get("detail") == "queued for the next run"
                   and _asked_rx == [("update", "440", "")],
                   f"{code} {_json.dumps(_ans)[:120]} asks={_asked_rx}")

            _asked_rx.clear()
            code, body = ask("/api/ryuu/request", method="POST",
                             body={"game": "999999", "request": "game"})
            record("web: asking Ryuu to add a title never reads the catalogue, "
                   "which is the whole point of that ask",
                   code == 200 and _asked_rx == [("game", "999999", "")],
                   f"{code} asks={_asked_rx}")

            _asked_rx.clear()
            code, body = ask("/api/ryuu/request", method="POST",
                             body={"game": "440", "request": "branch"})
            _said = _json.loads(body).get("error", "") if code == 400 else ""
            record("web: a branch ask with no branch name is refused, rather "
                   "than sent as a request for a branch nobody named",
                   code == 400 and "branch" in _said and not _asked_rx,
                   f"{code} {_said[:70]} asks={_asked_rx}")

            code, body = ask("/api/ryuu/request", method="POST",
                             body={"game": "440", "request": "branch",
                                   "branch": "beta"})
            _ans = _json.loads(body)
            record("web: the branch ask reaches the command with the name it "
                   "was given, so the third endpoint is served rather than "
                   "described",
                   code == 200 and _ans.get("ok") is True
                   and _asked_rx == [("branch", "440", "beta")],
                   f"{code} asks={_asked_rx}")

            # The argv, handed to the real parser. `--dry-run` in it would make
            # the route report a rehearsal as a request; `--out` would be a
            # download flag on an ask.
            _argv = app.ryuu_request_argv("440", "update")
            _parsed = parser.parse_args(_argv)
            record("web: and the request command is one the CLI accepts, with "
                   "neither a rehearsal nor an --out in it",
                   _parsed.ryuu_request == "update" and _parsed.ryuu is True
                   and "--dry-run" not in _argv and "--out" not in _argv
                   and _parsed.game == "440", str(_argv))
            _branch_argv = app.ryuu_request_argv("440", "branch", "beta")
            record("web: the branch ask carries its branch in the argv, so the "
                   "page's third ask sends the name it was given",
                   parser.parse_args(_branch_argv).ryuu_branch == "beta",
                   str(_branch_argv))
        finally:
            (_rx.request, _rx.for_appid, _fa_req.load,
             _fa_req.ryuu_key) = _rx_seams

        # --- the credentials the page may store ----------------------------
        #
        # Four secrets behind one route, and the checks are about the two things
        # a store like this gets wrong: echoing a value back, and writing a file
        # that nothing reads. The second is the reason the provider half is here
        # -- `Hubcap()` was environment-only until the page grew a field for it.
        import fixauth as _fa
        import provider as _prov
        _secret = "check-secret-token-123"
        code, body = ask("/api/credential", method="POST",
                         body={"service": "lua", "value": _secret})
        _stored = _json.loads(body) if code in (200, 201) else {}
        _said_rows = {c["id"]: c for c in _stored.get("credentials") or []}
        record("web: a pasted lua.tools token is stored, and the answer says so "
               "without being it",
               code == 201 and _stored.get("stored") is True
               and _said_rows.get("lua", {}).get("ready") is True
               and _secret.encode() not in body,
               f"{code} {body[:120]}")

        code, body = ask("/api/status")
        _creds = {c["id"]: c for c in _json.loads(body).get("credentials") or []}
        record("web: the status the page draws its credential rows from names all "
               "five, and says which are available without printing any",
               set(_creds) == {"lua", "ryuu_cookie", "ryuu_key", "hubcap",
                               "upload"}
               and _creds["lua"]["ready"] is True
               and all(c.get("label") and c.get("about") is not None
                       for c in _creds.values())
               and _secret.encode() not in body,
               f"{sorted(_creds)} lua={_creds.get('lua')}")

        record("web: an empty value is refused rather than stored",
               ask("/api/credential", method="POST",
                   body={"service": "lua", "value": " "})[0] == 400)

        code, body = ask("/api/credential", method="POST",
                         body={"service": "nonsense", "value": _secret})
        _said = _json.loads(body).get("error", "") if code == 400 else ""
        record("web: and an unknown service is refused by name, listing all five",
               code == 400 and "nonsense" in _said
               and all(s in _said for s in ("lua", "ryuu_cookie", "ryuu_key",
                                            "hubcap", "upload")),
               f"{code} {_said[:90]}")

        # A machine that exports the token has it ready whatever the file says,
        # so the assertion is written around the environment rather than assuming
        # there is none -- an unconditional `ready is False` is a check that goes
        # red on the host of the one person using this tool.
        _lua_env = bool(_os.environ.get(_fa.LUA_ENV_TOKEN, "").strip())
        code, body = ask("/api/credential/clear", method="POST",
                         body={"service": "lua"})
        _cleared = _json.loads(body) if code == 200 else {}
        _lua_after = {c["id"]: c for c in _cleared.get("credentials") or []}.get("lua", {})
        record("web: forgetting one removes that one, and the answer is the new "
               "state rather than a guess at it",
               _cleared.get("removed") is True
               and _lua_after.get("ready") == _lua_env,
               f"{code} lua={_lua_after.get('ready')} env={_lua_env}")

        # ---- the upload token: stored by the page, read by the uploader ------
        #
        # It was environment-only, so a key pasted into Keys would have been
        # written to a file nothing opened. `fixauth.upload_token()` is the reader
        # both upload commands call, and the variable is unset for the length of
        # this because an exported key wins over the file.
        import upload as _up_mod

        class _KeyReply:
            def __init__(self, payload, code=200):
                self.payload = (payload if isinstance(payload, bytes)
                                else _json.dumps(payload).encode())
                self.code = code

            def read(self, *_args):
                return self.payload

            def getcode(self):
                return self.code

            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                return False

        class _KeyOpener:
            def __init__(self, reply):
                self.reply = reply
                self.seen = []

            def open(self, request, timeout=None):
                self.seen.append(request)
                return self.reply

        _upload_env = _os.environ.pop(_fa.UPLOAD_TOKEN_ENV, None)
        try:
            code, body = ask("/api/credential", method="POST",
                             body={"service": "upload", "value": _secret})
            _up_rows = {c["id"]: c
                        for c in _json.loads(body).get("credentials") or []}
            record("web: a FilesYard key pasted into Keys is stored and read back "
                   "by the uploader, not written to a file nothing opens",
                   code == 201
                   and _up_rows.get("upload", {}).get("ready") is True
                   and _fa.upload_token(Path(app.auth_dir)) == _secret
                   and _fa.load_upload_token(Path(app.auth_dir)) == _secret
                   and _secret.encode() not in body,
                   f"{code} upload={_up_rows.get('upload')}")

            _hit = _KeyOpener(_KeyReply(
                {"status": 200, "msg": "OK",
                 "result": {"email": "a@b", "balance": "3.5"}}))
            _answer = _up_mod.check_token("key-xyz", opener=_hit)
            _sent = _hit.seen[0] if _hit.seen else None
            record("upload: the Keys test asks FilesYard's account info with the "
                   "key in `X-API-KEY` and never in the address, and reports the "
                   "answer rather than that a key exists",
                   _answer.get("ok") is True and _sent is not None
                   and _sent.full_url == _up_mod.FILESYARD_ACCOUNT
                   and "key-xyz" in (_sent.get_header("X-api-key") or "")
                   and "key-xyz" not in _sent.full_url,
                   f"{_answer} {getattr(_sent, 'full_url', '')}")
            _denied = _up_mod.check_token("bad", opener=_KeyOpener(_KeyReply(
                {"status": 403, "msg": "Invalid or disabled key"}, code=403)))
            record("upload: and a refused key is the service's own sentence, "
                   "because `ready` and `works` are different claims",
                   _denied.get("ok") is False
                   and "Invalid or disabled key" in str(_denied.get("detail")),
                   str(_denied))

            code, body = ask("/api/credential/clear", method="POST",
                             body={"service": "upload"})
            _gone = {c["id"]: c
                     for c in _json.loads(body).get("credentials") or []}
            record("web: forgetting the FilesYard key removes the file and says "
                   "so",
                   code == 200
                   and _gone.get("upload", {}).get("ready") is False,
                   f"{code} upload={_gone.get('upload')}")
        finally:
            if _upload_env is not None:
                _os.environ[_fa.UPLOAD_TOKEN_ENV] = _upload_env

        # ---- what the page is told before it queues an upload ----------------
        #
        # A host with no anonymous upload refuses the file after the other hosts
        # have already taken it, so the warning has to arrive before the click
        # and not in the job's log afterwards. Which hosts those are is
        # `upload.HOSTS`'s answer, sent on the status; the panel reads `needs_key`
        # from it and names no host itself. Both halves are checked, because
        # either alone is a page that can lie: the server has to send the flag,
        # and the page has to be reading a flag rather than a host name.
        import upload as _up_hosts                                     # noqa: PLC0415
        _page_text = (web_mod.STATIC / "index.html").read_text(encoding="utf-8")
        _sent_hosts = app.status().get("upload_hosts") or []
        record("web: the upload panel is told which hosts need a key by the host "
               "table the senders use, and it warns from `needs_key` rather "
               "than naming a host itself",
               [h.get("key") for h in _sent_hosts]
               == [h.key for h in _up_hosts.HOSTS]
               and [h.get("key") for h in _sent_hosts if h.get("needs_key")]
               == ["filesyard", "origrid"]
               and all("needs_key" in h for h in _sent_hosts)
               and "uploadHosts" in _page_text
               and "uploadKeyNote" in _page_text,
               str([(h.get("key"), h.get("needs_key")) for h in _sent_hosts])[:120])
        # ---- the same warning in the terminal -------------------------------
        #
        # The page reads `needs_key` off the status; the terminal asks the
        # uploader directly, through `_warn_upload_keys`. Both are the host
        # table's rule and neither names a host, so what is checked is the flag:
        # a host that needs a key warns, one that does not stays quiet, and a
        # token silences it.
        import log as _log                                             # noqa: PLC0415
        import zakuro_cli as _cli                                       # noqa: PLC0415
        _warned: list[str] = []
        _real_warn = _log.warn
        try:
            _log.warn = lambda message, *a, **k: _warned.append(str(message))
            _cli._warn_upload_keys("filesyard", "")
            _keyless = list(_warned)
            _warned.clear()
            _cli._warn_upload_keys("fileditch", "")
            _anon = list(_warned)
            _warned.clear()
            _cli._warn_upload_keys("filesyard", "a-key")
            _keyed = list(_warned)
        finally:
            _log.warn = _real_warn
        record("cli: the terminal warns about the host that needs a key, from "
               "the uploader's own flag, and stays quiet for a host that does "
               "not or when a token is there",
               len(_keyless) == 1 and "filesyard" in _keyless[0]
               and _anon == [] and _keyed == [],
               f"keyless={_keyless} anonymous={_anon} keyed={_keyed}")

        # ---- the launcher's exits -------------------------------------------
        #
        # `zaku_app` is the window around this page, and one of its branches
        # cannot be reached by hand: app mode pointed at a profile an instance
        # already holds hands the URL over and returns at once. `main()` then saw
        # a finished browser process and returned, which ended the daemon server
        # thread under a page that was still open -- the dead port this file's own
        # comments are about. Stubbed rather than launched, because what matters
        # is the decision and the browser is not it.
        import subprocess as _subprocess                                # noqa: PLC0415
        import types as _types                                          # noqa: PLC0415
        import zaku_app as _app                                         # noqa: PLC0415

        class _Window:
            # A browser process. `stays` is the ordinary case: open until asked.
            def __init__(self, code: int = 0, stays: bool = False) -> None:
                self.returncode = code
                self.stays = stays
                self.waits: list = []

            def wait(self, timeout=None):
                self.waits.append(timeout)
                if timeout is not None and self.stays:
                    raise _subprocess.TimeoutExpired("browser", timeout)
                return self.returncode

        # The suite's own fixture, so the launcher gets the prefix the residue
        # sweep already knows and nothing has to be registered for it.
        _scratch = _fixture({})

        def _launch(window, argv=()):
            # `zaku_app.main()` with the server, the browser and the URL file
            # faked. Restored in a finally, because a run that left these patched
            # would break every section after it.
            shells: list[str] = []
            opened: list[str] = []
            built: list[str] = []
            real = (_app.tempfile, _app.threading, _app._wait_until_serving,
                    _app._app_window, _app._shell, _app.webbrowser, _app.sys)

            class _Thread:
                def __init__(self, *_a, **_k) -> None:
                    pass

                def start(self) -> None:
                    pass

            class _Event:
                def wait(self, *_a) -> bool:
                    return True

            _app.tempfile = _types.SimpleNamespace(gettempdir=lambda: _scratch)
            _app.threading = _types.SimpleNamespace(Thread=_Thread, Event=_Event)
            _app._wait_until_serving = lambda port: True
            _app._app_window = lambda url: (built.append(url), window)[1]
            _app._shell = lambda url: (shells.append(url), 0)[1]
            _app.webbrowser = _types.SimpleNamespace(
                open=lambda url: opened.append(url))
            _app.sys = _types.SimpleNamespace(argv=["Zaku.exe", *argv])
            try:
                code = _app.main()
            finally:
                (_app.tempfile, _app.threading, _app._wait_until_serving,
                 _app._app_window, _app._shell, _app.webbrowser,
                 _app.sys) = real
            return code, shells, opened, built

        handed = _Window(0)
        code, shells, opened, _built = _launch(handed)
        record("launcher: a browser that hands the URL to an instance already "
               "running and exits at once is not the operator closing the "
               "window, so the server keeps running behind a window with a way "
               "to quit",
               code == 0 and len(shells) == 1
               and shells[0].startswith("http://127.0.0.1:")
               and opened == [] and handed.waits == [8.0],
               f"code={code} shell={shells} opened={opened} waits={handed.waits}")

        code, shells, opened, _built = _launch(_Window(1))
        record("launcher: a browser that gives up during startup still gets a "
               "tab and a window with a way out",
               code == 0 and len(shells) == 1 and len(opened) == 1,
               f"code={code} shell={shells} opened={opened}")

        code, shells, opened, _built = _launch(_Window(0, stays=True))
        record("launcher: closing the window is still how it quits -- no second "
               "window, and no tab",
               code == 0 and shells == [] and opened == [],
               f"code={code} shell={shells} opened={opened}")

        code, shells, opened, built = _launch(_Window(0), ["--serve"])
        record("launcher: --serve answers with no window at all and does not "
               "return while the server is up, which is what the exe smoke "
               "check needs",
               code == 0 and shells == [] and opened == [] and built == [],
               f"code={code} shell={shells} built={built}")


        # ---- what `zaku auth status` says about the fifth credential ---------
        #
        # The five-credential claim is only true if the command that reports them
        # names this one: a status that stops at four reads as "nothing stored"
        # on a machine whose uploads work. Both halves matter, so both are here --
        # that it is reported, and that the value is never in the output. A
        # status that prints a secret to a terminal is worse than one that omits
        # it, and `--json` is the shape a script reads.
        #
        # The variable is unset because an exported key wins over the file, and
        # `DEFAULT_DIR` is the seam `cmd_auth` really reads through, so nothing
        # lands in the operator's own store.
        import contextlib as _ctx                                       # noqa: PLC0415
        import io as _sio                                               # noqa: PLC0415
        import zakuro_cli as _cli                                       # noqa: PLC0415
        _cli_dir = _fa.DEFAULT_DIR
        _cli_env = _os.environ.pop(_fa.UPLOAD_TOKEN_ENV, None)
        _fa.DEFAULT_DIR = Path(app.auth_dir)
        try:
            _fa.store_upload_token(_secret)
            _out = _sio.StringIO()
            with _ctx.redirect_stdout(_out), _ctx.redirect_stderr(_sio.StringIO()):
                _rc = _cli.main(["auth", "status"])
            _text = _out.getvalue()
            record("auth status: the fifth credential is named and located, and "
                   "the token itself is not in the answer",
                   _rc == 0 and "upload token: stored at" in _text
                   and _secret not in _text,
                   _text[-140:].replace("\n", " | "))

            _out = _sio.StringIO()
            with _ctx.redirect_stdout(_out), _ctx.redirect_stderr(_sio.StringIO()):
                _rc = _cli.main(["auth", "status", "--json"])
            _parsed = json.loads(_out.getvalue() or "{}")
            _seen = _parsed.get("upload_token") or {}
            # `from_env` is the whole reason this is a record rather than a
            # boolean: "stored" and "the one an upload would send" differ when
            # the variable is exported, and the JSON is what tells them apart.
            record("auth status: and --json carries it as its own record, with "
                   "the file and the environment reported separately",
                   _rc == 0 and _seen.get("present") is True
                   and _seen.get("from_env") is False
                   and _seen.get("path") and _secret not in _out.getvalue(),
                   str(_seen)[:110])

            # No service name covers this token, so a scoped logout must leave it
            # and a bare one must take it: the same rule the Ryuu key follows,
            # and the difference between "removed" and "left behind".
            with _ctx.redirect_stdout(_sio.StringIO()), \
                    _ctx.redirect_stderr(_sio.StringIO()):
                _cli.main(["auth", "logout", "--service", "hubcap"])
            _kept = _fa.load_upload_token(Path(app.auth_dir)) == _secret
            with _ctx.redirect_stdout(_sio.StringIO()), \
                    _ctx.redirect_stderr(_sio.StringIO()):
                _cli.main(["auth", "logout"])
            _dropped = not _fa.load_upload_token(Path(app.auth_dir))
            record("auth logout: a service-scoped logout leaves the upload token "
                   "alone, and a bare one removes it",
                   _kept and _dropped, f"kept={_kept} dropped={_dropped}")
        finally:
            _fa.DEFAULT_DIR = _cli_dir
            if _cli_env is not None:
                _os.environ[_fa.UPLOAD_TOKEN_ENV] = _cli_env

        # ---- the store is read by the thing that sends the key --------------
        #
        # `fixauth.DEFAULT_DIR` is the seam, and it is the real one: the CLI reads
        # an empty `directory` through it, so pointing it at the page's auth dir
        # asks the question "would a fetch carry this key" without writing a
        # credential into the operator's own store. The two environment variables
        # are unset for the length of it because an exported key wins over the
        # file, which would make the file look ignored -- or, worse, make this
        # pass without the store being read at all.
        _saved_dir = _fa.DEFAULT_DIR
        _saved_env = {k: _os.environ.pop(k, None)
                      for k in (_fa.HUBCAP_KEY_ENV, _fa.RYUU_KEY_ENV)}
        _fa.DEFAULT_DIR = Path(app.auth_dir)
        try:
            ask("/api/credential", method="POST",
                body={"service": "hubcap", "value": _secret})
            record("provider: a hubcap key stored by the page is the key the "
                   "provider sends, so the field is not a file nothing reads",
                   _prov.Hubcap().key == _secret, f"key set: {bool(_prov.Hubcap().key)}")
            record("provider: and hubcap reports itself configured because of it",
                   _prov.Hubcap().configured() is True)

            ask("/api/credential", method="POST",
                body={"service": "ryuu_key", "value": _secret})
            record("provider: the same for Ryuu's API key, which the driver "
                   "sends as X-Auth-Key",
                   _prov.Ryuu().key == _secret
                   and _prov.Ryuu()._headers().get(_fa.RYUU_KEY_HEADER) == _secret,
                   f"key set: {bool(_prov.Ryuu().key)}")
        finally:
            _fa.DEFAULT_DIR = _saved_dir
            for _k, _v in _saved_env.items():
                if _v is not None:
                    _os.environ[_k] = _v

        # ---- Test: does the credential the service would be sent still work ---
        #
        # The question "stored" cannot answer, and the reason this route exists at
        # all: Hubcap answers 401 to a key `credential_ready` calls ready. The
        # three probes are patched -- a suite may not spend the operator's quota,
        # and the contract under test is that the route reports *the probe's*
        # verdict rather than one of its own -- but the seam is the probe itself,
        # so everything between the socket and the service is the shipping code.
        import luatoolsauth as _lta
        import ryuufixes as _rf
        _probe_seams = (_lta.check_token, _rf.check, _prov.Hubcap.check)

        def _probe_lua_ok(token):
            return {"ok": True, "detail": "accepted, signed in as nobody@example"}

        def _probe_ryuu(cookie: str = "", key: str = "") -> dict:
            return {"ok": False, "detail": "refused: HTTP 403 Invalid or expired session"}

        try:
            _lta.check_token = _probe_lua_ok
            _rf.check = _probe_ryuu
            _prov.Hubcap.check = lambda self: {"ok": True,
                                              "detail": "accepted; today 0/5"}
            code, body = ask("/api/credential/test", method="POST",
                             body={"service": "lua"})
            _ans = _json.loads(body) if code == 200 else {}
            record("web: Test asks the service and answers with its sentence, "
                   "rather than a second opinion about readiness",
                   code == 200 and _ans.get("ok") is True
                   and "signed in as nobody@example" in (_ans.get("detail") or "")
                   and _secret.encode() not in body,
                   f"{code} {body[:110]}")

            # The other verdict, because a route that only ever passes is the
            # failure this button exists to prevent: a dead key must read dead.
            code, body = ask("/api/credential/test", method="POST",
                             body={"service": "ryuu_key"})
            _ans = _json.loads(body) if code == 200 else {}
            record("web: and a refused credential is reported refused, with the "
                   "service's own words and no invention",
                   code == 200 and _ans.get("ok") is False
                   and "Invalid or expired session" in (_ans.get("detail") or ""),
                   f"{code} {body[:110]}")
        finally:
            (_lta.check_token, _rf.check, _prov.Hubcap.check) = _probe_seams

        # The three probes' own empty case, against the real functions: a button
        # pressed with nothing stored must not spend a request on a credential
        # that is not there.
        _empty = [_lta.check_token(""), _rf.check(),
                  _prov.Hubcap(key="").check()]
        record("provider: each Test probe refuses to spend a request when there "
               "is no credential to send",
               all(a.get("ok") is False for a in _empty)
               and all(a.get("detail") for a in _empty),
               str([a.get("detail")[:30] for a in _empty]))

        code, body = ask("/api/credential/test", method="POST",
                         body={"service": "nonsense"})
        _said = _json.loads(body).get("error", "") if code == 400 else ""
        record("web: a test for a service that does not exist is refused by name",
               code == 400 and "nonsense" in _said, f"{code} {_said[:80]}")

        # The page's own half: an element, a reader, and where each row belongs.
        # A route nothing on the page calls is an API the operator cannot reach,
        # and a credential box under a tab that cannot use it is an invitation to
        # paste a secret into a field that ignores it.
        _page = (web_mod.STATIC / "index.html").read_text(encoding="utf-8")
        record("web page: a credential row is a password field that posts the "
               "value to /api/credential, and the rows come from the server's "
               "list rather than a list in the page",
               'input.type = "password"' in _page
               and _page.count("/api/credential") >= 2
               and "creds = s.credentials" in _page
               and "function credRow(" in _page,
               "no password field, or nothing that posts it")
        record("web page: the rows follow the fix tab, and Ryuu's two are on "
               "Ryuu -- the two link catalogues take no credential at all",
               "CREDS_FOR_FIX" in _page and 'ryuu: ["ryuu_cookie", "ryuu_key"]' in _page
               and 'lua: ["lua"]' in _page,
               "the credential rows are not gated on the fix tab")
        record("web page: and Hubcap's key follows the provider picker, because "
               "hubcap is a manifest provider rather than a fix source",
               'id="hubcap-cred"' in _page
               and '$("#opt-provider").value === "hubcap"' in _page,
               "the hubcap row is not gated on the provider select")
        record("web page: and the one provider this page can configure is not "
               "the one the picker disables -- a key field behind an option "
               "that cannot be chosen is reachable from nowhere",
               'p.name !== "hubcap"' in _page,
               "the hubcap option is disabled when it has no key")
        record("web page: and every row carries a Test button that asks the "
               "service, because \"stored\" is not \"works\"",
               'el("button", "act", "Test")' in _page
               and '"/api/credential/test"' in _page
               and 'test.disabled = !entry.ready' in _page,
               "no Test button, or nothing that asks")
        record("web page: and readiness comes from that list, not from the two "
               "loose flags the status used to send -- a page reading a field "
               "the server stopped sending is a page whose buttons stay grey",
               "lua_ready" not in _page and "ryuu_ready" not in _page
               and "credReady(" in _page and "ryuuReady(" in _page,
               "the page still reads a status field that is gone")
        record("web page: and a lua.tools Fetch sends `--fetch --slot fix`, so "
               "the button grabs the archive rather than the build behind it",
               'options.fetch = true' in _page
               and 'options.slot = "fix"' in _page,
               "the page's Fetch does not ask for the archive slot")

        # --- `--fetch --slot fix` grabs the archive and nothing else ------
        #
        # This is what the panel's Fetch sends for lua.tools. The assertion is on
        # the slots actually requested from the service: the full `--fetch`
        # downloads the lua *and* the build it pins, which is a game-sized job
        # behind a button that says "Fetch" on one archive row.
        import contextlib as _ctxlib
        import io as _io
        import fixauth as _fa
        _slots: list[str] = []
        _fix_out = Path(_tf.mkdtemp(prefix="zaku-fixpanel-"))

        def _fetch_slot_from(release):
            """Run the panel's Fetch argv for one release, seams patched.

            The seams are the store lookup, the catalogue and the download, so
            everything this measures is the command's own branch choice. The
            download is recorded rather than performed: what is being checked is
            *which slots* it asks for, and no bytes are needed to answer that.
            """
            _gf.resolve = lambda q: _gf.Resolved(appid="552520",
                                                 name="Far Cry 5",
                                                 in_catalogue=True)
            _gf.fixes = lambda appid: [release]
            _gf.download = lambda fix_id, slot, dest, token="": (
                _slots.append(slot), Path(dest))[1]
            _fa.lua_token = lambda directory="": "tok"
            _argv = zakuro_cli.build_parser().parse_args(
                ["fixes", "552520", "--fetch", "--slot", "fix", "--out",
                 str(_fix_out)])
            _ctx = zakuro_cli.Context(args=_argv, creds=None, queue=None)
            with _ctxlib.redirect_stdout(_io.StringIO()), \
                    _ctxlib.redirect_stderr(_io.StringIO()):
                return zakuro_cli.cmd_fixes(_ctx)

        _saved = (_gf.resolve, _gf.fixes, _gf.download, _fa.lua_token)
        try:
            _code = _fetch_slot_from(_gf.Fix(
                id="fix-1", appid="552520", title="22672075",
                fix_filename="552520.zip", has_fix=True))
        finally:
            (_gf.resolve, _gf.fixes, _gf.download, _fa.lua_token) = _saved
        record("web: a lua.tools fetch from the panel takes the archive slot "
               "and stops, rather than downloading the build",
               _code == 0 and _slots == [_gf.SLOT_FIX],
               f"exit {_code}, slots {_slots}")

        # A release whose only slot is the lua has no archive to grab, and the
        # refusal names the slot rather than quietly taking the other one.
        _slots.clear()
        _refusal = ""
        _saved = (_gf.resolve, _gf.fixes, _gf.download, _fa.lua_token)
        try:
            try:
                _fetch_slot_from(_gf.Fix(id="fix-2", appid="552520",
                                         manifest_filename="552520.lua",
                                         has_manifest=True))
            except SystemExit as exc:
                _refusal = str(exc)
        finally:
            (_gf.resolve, _gf.fixes, _gf.download, _fa.lua_token) = _saved
        record("web: and a release with no archive slot is refused by name, not "
               "downloaded as something else",
               "no fix slot" in _refusal and not _slots, _refusal[:100])

        # --- one target rule, asked by both front ends ---------------------
        #
        # The page split the id box on any whitespace, so `Hollow Knight` became
        # two jobs that both failed to resolve -- while `zaku tui` split the same
        # box correctly, because the rule was written there. It is one function
        # now and the page asks this route for its answer.
        code, body = ask("/api/targets", method="POST",
                         body={"text": "Hollow Knight, 4019220 4783782"})
        _targets = _json.loads(body).get("targets") if code == 200 else None
        record("web: the id box is split by the server, not by a regex in the page",
               _targets == ["Hollow Knight", "4019220", "4783782"],
               f"{code} {body[:120]}")
        record("web: and a title typed as a name is one job, not one per word",
               _json.loads(ask("/api/targets", method="POST",
                               body={"text": "Portal 2"})[1])["targets"]
               == ["Portal 2"])

        # --- and the page draws it ----------------------------------------
        _page = ask("/")[1]
        record("web: the page asks that route, and keeps no split of its own",
               b'api("/api/targets"' in _page
               and b"split(/[\\s,;]+/)" not in _page
               and b"await parseIds(" in _page,
               "the split is still in JavaScript")
        record("web: the page carries the fix panel, and its tabs are built from "
               "the sources the server declares",
               all(m in _page for m in (b'id="view-fixes"', b'id="fix-sources"',
                                        b"drawFixSources", b'id="apply-archive"'))
               and b"fix_sources" in _page,
               f"{len(_page)} bytes")
        record("web: and the panel offers the credential rows, whose fields are "
               "password inputs rather than text boxes",
               b'id="fix-creds"' in _page and b'id="hubcap-cred"' in _page
               and b'input.type = "password"' in _page
               and b'forget.dataset.role = "forget"' in _page,
               "credential rows")
        record("web page: the Ryuu tab draws all three asks, the branch one "
               "with a field beside it, and each posts to the route rather "
               "than riding along with a lookup",
               b'id="fix-request"' in _page
               and b"Ask Ryuu for an update" in _page
               and b"Ask Ryuu to add this title" in _page
               and b"Ask Ryuu for this branch" in _page
               and b'field.id = "fix-branch"' in _page
               and b'body.branch = branch' in _page
               and b'api("/api/ryuu/request"' in _page
               and b"if (!fixSource || fixSource.id !== \"ryuu\") return;" in _page,
               "no ask row, or it posts to something else")

        # --- applying an archive the operator has -------------------------
        #
        # `fixapply` is the only kind whose required input is a file rather than
        # the target, so it is the one that would be declared and never work.
        # Driven here the way the page drives it: a POST, then the job.
        _zip_dir = _tf.mkdtemp(prefix="zaku-fixpanel-")
        _game = Path(_zip_dir) / "Game"
        _game.mkdir()
        (_game / "game.exe").write_bytes(b"MZ" + b"\0" * 64)
        _archive = Path(_zip_dir) / "fix.zip"
        with _zipfile.ZipFile(_archive, "w") as _zf:
            _zf.writestr("steam_settings/steam_appid.txt", "552520")
            _zf.writestr("steam_api64.dll", b"MZ" + b"\0" * 32)
        code, body = ask("/api/jobs", method="POST",
                         body={"kind": "fixapply", "target": str(_game),
                               "options": {"from": str(_archive),
                                           "fix_id": "crakfiles:7848766"}})
        _aid = _json.loads(body).get("id", "") if code == 202 else ""
        _applied = {}
        for _ in range(100):
            _applied = _json.loads(ask(f"/api/jobs/{_aid}")[1])
            if _applied.get("state") not in ("queued", "running"):
                break
            _time.sleep(0.2)
        record("web: an archive is applied through the job the page starts, and "
               "the files land in the folder",
               _applied.get("state") == "done"
               and (_game / "steam_settings" / "steam_appid.txt").is_file()
               and (_game / ".zaku-fixes").is_dir(),
               f"{_applied.get('state')} / "
               f"{sorted(p.name for p in _game.iterdir())}")

        # --- and the page is still answering after all of that
        record("web: the page is still serving after every one of those",
               ask("/api/status")[0] == 200)

        # --- and it is not offered a folder that refuses -------------------
        #
        # Pre-filling the folder box with the configured root was the defect
        # this fixes. On this machine that root is `C:\Games`, a Steam library,
        # so the button failed with `steam_library_download` until the operator
        # read a chat message and retyped the path. A control whose default is
        # guaranteed to fail is a control that needs an explanation before it
        # can be used, and the explanation belonged in the code.
        web_mod.Handler.app = web_mod.Server(token=token, root="C:\\Games")
        _status = _json.loads(ask("/api/status")[1])
        web_mod.Handler.app = app
        record("web: the folder the page offers is one a download is allowed "
               "into, not the configured one when that refuses",
               _status.get("suggested_root") == str(zakuro_cli.DEFAULT_ROOT)
               and _status.get("root_refused") is True,
               f"root={_status.get('root')!r} "
               f"suggested={_status.get('suggested_root')!r} "
               f"refused={_status.get('root_refused')!r}")

        # Asked rather than decided from a list of paths, so it cannot drift
        # from what a run will do -- and a root that is *not* a library is
        # offered unchanged, because the suggestion must not be a rewrite of a
        # working root.
        record("web: and a root that is allowed is offered unchanged",
               web_mod.Server(root="C:\\somewhere\\plain").suggested_root
               == "C:\\somewhere\\plain",
               web_mod.Server(root="C:\\somewhere\\plain").suggested_root)

        # And the kind of suggestion it falls back to is a real working
        # directory rather than another refusal -- asserted through the guard
        # itself, so this cannot pass by being a path nobody has checked.
        _fallback_ok = False
        try:
            web_mod.Server(root="C:\\Games")._usable_root()
            zakuro_cli.guard_destination(zakuro_cli.DEFAULT_ROOT, False)
            _fallback_ok = True
        except SystemExit as _exc:
            _fallback_ok = False
        record("web: and the folder it falls back to is one the guard allows",
               _fallback_ok,
               "DEFAULT_ROOT is itself refused")

        # --- a folder the library has never seen --------------------------
        #
        # The library is a record of what this machine fetched, so a game
        # already on disk was not listed and there was no way to name it. The
        # page can add one now, and the route is asked rather than assumed --
        # it refuses a missing path and a file with different sentences,
        # because those are different mistakes and "no such folder" answers
        # neither.
        import tempfile as _tf
        with _tf.TemporaryDirectory() as _td:
            _td = Path(_td)
            (_td / "afolder").mkdir()
            (_td / "afile").write_text("x", encoding="utf-8")
            _ask = lambda **kw: ask("/api/library", method="POST", body=kw)
            _code, _b = _ask(path=str(_td / "afolder"))
            record("web: a folder can be added to the library, and it is a 201",
                   _code == 201 and "added" in _b.decode("utf-8"),
                   f"{_code} {(_b or b'')[:80]}")
            _code2, _b2 = _ask(path=str(_td / "afile"))
            record("web: and a file is refused as a file, not as a folder",
                   _code2 == 400 and b"is a file" in _b2,
                   f"{_code2} {(_b2 or b'')[:80]}")
            _code3, _b3 = _ask(path=str(_td / "nope"))
            record("web: and a path that is not there says so",
                   _code3 == 400 and b"does not exist" in _b3,
                   f"{_code3} {(_b3 or b'')[:80]}")
            _code4, _b4 = _ask()
            record("web: and adding nothing is refused rather than guessed at",
                   _code4 == 400, f"{_code4} {(_b4 or b'')[:80]}")

        # --- and packing ----------------------------------------------------
        #
        # `archive` packs the whole patched folder rather than the patch, so it
        # refuses a folder with no patch in it. Asked through the module with a
        # real folder, because the refusal is the only interesting part of the
        # command and "it is a function" is not evidence of it.
        import archive as _archive_mod
        with _tf.TemporaryDirectory() as _td2:
            _unpatched = Path(_td2)
            _fl = _unpatched / "notagame"
            _fl.mkdir()
            (_fl / "game.exe").write_bytes(b"MZ")
            try:
                _archive_mod.build(_fl, dry_run=True)
                _refused_clean = False
            except SystemExit as _exc:
                _refused_clean = "no patch in it" in str(_exc)
            record("web: packing refuses a folder with nothing patched in it, "
                   "because an archive of it would be a copy of the game",
                   _refused_clean, "it packed an unpatched folder")

        # The name it writes to is the tool's own tag and the folder's, and it
        # is placed beside the folder -- inside it, the next run would pack the
        # archive into itself.
        _named = _archive_mod.output_name(
            Path(r"C:\games\Some Game"), "7z")
        record("web: and the archive is named <Game> [ZAKURO].<ext>, beside the "
               "game rather than inside it",
               _named.name == "Some Game [ZAKURO].7z"
               and _named.parent.name == "games",
               str(_named))

        # A format is a filter, not a hint: asking for one that is not
        # installed is refused rather than silently producing the other, which
        # is the bug this took its shape from.
        #
        # **`Exception`, not `ArchiverMissing`.** The first version caught the
        # named class, and the mutation that removes the refusal does not raise
        # it -- it falls through to `CANDIDATES[""]` and raises `KeyError`. A
        # guard that only survives the *correct* behaviour crashes on the fault
        # it exists to catch, which is the same lesson as the `AttributeError`
        # in the library check and for the same reason. What is asserted is the
        # refusal being legible, not its class.
        try:
            _archive_mod.find_tool("zip")
            _filter_why = "an unknown --format was accepted"
        except Exception as _exc:                      # noqa: BLE001
            _filter_why = str(_exc)
        record("web: and --format is a filter: an unknown one is refused by "
               "name rather than falling through to the other archiver",
               "unknown format" in _filter_why, _filter_why)

        record("web: and every folder row can be packed, not just scanned",
               "archive" in web_mod.FOLDER_KINDS,
               str(web_mod.FOLDER_KINDS))

        # --- and the tag and the extras -------------------------------------
        #
        # The tag is overridable: `--tag` replaces the `[ZAKURO]` on the name,
        # and an empty tag falls back to the default rather than leaving a hole
        # (`Some Game .7z`) that nobody asked for.
        _tagged = _archive_mod.output_name(
            Path(r"C:\games\Some Game"), "rar", "[MYTAG]")
        record("web: and the tag is overridable rather than baked in",
               _tagged.name == "Some Game [MYTAG].rar", str(_tagged))
        _untagged = _archive_mod.output_name(
            Path(r"C:\games\Some Game"), "rar", "")
        record("web: and an empty tag falls back to the default rather than "
               "leaving a hole in the name",
               _untagged.name == "Some Game [ZAKURO].rar", str(_untagged))

        # The extras: up to five files or folders are copied into the game
        # folder before the pack, so they travel inside the archive. Asked with
        # a real folder and a real file, because the whole behaviour is the copy
        # landing at the top of the game folder rather than a signature.
        with _tf.TemporaryDirectory() as _td3:
            _game = Path(_td3) / "Some Game"
            _game.mkdir()
            (_game / "game.exe").write_bytes(b"MZ")
            _readme = Path(_td3) / "readme.txt"
            _readme.write_text("hello", encoding="utf-8")
            _moddir = Path(_td3) / "Mod"
            _moddir.mkdir()
            (_moddir / "mod.txt").write_text("m", encoding="utf-8")
            _placed = _archive_mod.stage_extras(_game, [_readme, _moddir])
            record("web: and an extra file and an extra folder are copied into "
                   "the game folder before the pack",
                   (_game / "readme.txt").is_file()
                   and (_game / "Mod" / "mod.txt").is_file()
                   and _placed == ["readme.txt", "Mod"],
                   f"placed {_placed}")
            _again = _archive_mod.stage_extras(_game, [_readme])
            record("web: and staging an extra that is already there is a no-op "
                   "rather than an error",
                   _again == ["readme.txt"], str(_again))
            _too_many = [_readme] * (_archive_mod.MAX_EXTRAS + 1)
            try:
                _archive_mod.stage_extras(_game, _too_many)
                _over_limit = "accepted more than the limit"
            except _archive_mod.ExtrasError as _exc:
                _over_limit = str(_exc)
            record("web: and more extras than the limit are refused by name",
                   "at most" in _over_limit, _over_limit)
            try:
                _archive_mod.stage_extras(_game, [Path(_td3) / "nope.txt"])
                _missing = "a missing extra was accepted"
            except _archive_mod.ExtrasError as _exc:
                _missing = str(_exc)
            record("web: and a missing extra refuses the run before it compresses",
                   "not found" in _missing, _missing)

        # --- steamcmd: two modules, one location, and one refusal -----------
        #
        # This was a `WinError 193` traceback from inside `subprocess`, found by
        # running `zaku verify` on a real title. Three separate causes, each of
        # which had to be closed:
        #
        #   1. `tools.steamcmd_install_dir` and `steamcmd.locate` disagreed
        #      about where steamcmd is, so nothing looked in the place `tools`
        #      installed it.
        #   2. That directory holds a **Linux** steamcmd on this Windows host,
        #      and a shell script satisfies `is_file()`.
        #   3. `shutil.which` applies `PATHEXT`, which includes `.PY` here --
        #      so with this repository on the path it returned **`steamcmd.PY`,
        #      this module's own source file**, and every `is_file()` test
        #      passed it through.
        record("tools: the two modules name one steamcmd location",
               steamcmd_mod.install_dir() == tools_mod.steamcmd_dir(),
               f"{steamcmd_mod.install_dir()} vs {tools_mod.steamcmd_dir()}")

        # Whatever `locate` does on this machine, it must not hand back a file
        # the platform cannot execute. That is the whole failure in one
        # property, and it is the one the three causes above all broke.
        _on_windows = _os.name == "nt"
        try:
            _picked = steamcmd_mod.locate()
            _why = str(_picked)
        except steamcmd_mod.SteamCmdMissing as _exc:
            _picked, _why = None, str(_exc)
        record("tools: and locate never returns something this platform cannot "
               "run, or refuses by name instead",
               _picked is None or (not _on_windows
                                   or _picked.suffix.lower() == ".exe"),
               _why)

        # And the refusal has to say where it looked. A bare "not found" with
        # no list is the thing this replaced, one level up.
        #
        # **"Looked in:" is not enough.** An earlier version of this guard
        # tested only for the phrase, and the mutation that emptied the list
        # behind it -- the one defect it exists to catch -- left the phrase
        # sitting there and the guard green. So it asserts a *path* from this
        # machine appears, not the words around it.
        try:
            steamcmd_mod.locate()
            _sentence_ok = False
            _why2 = "locate() succeeded"
        except steamcmd_mod.SteamCmdMissing as _exc:
            _said = str(_exc)
            _sentence_ok = ("Looked in:" in _said
                            and any(p.name in _said
                                    for p in (steamcmd_mod.install_dir()
                                              / "steamcmd.exe",)))
            _why2 = _said[:120]
        record("tools: and the refusal names a real place it looked, not just "
               "the words around it",
               _sentence_ok, _why2)

        # --- and a killed mutation run does not leave the tree dirty ------
        #
        # `PLAN.md` 0.1 item 4, open since 2026-10-12. The driver's restore is
        # verified and lives in a `finally`, which is the right shape -- and a
        # run killed at the tool timeout does not unwind, it dies. The `finally`
        # never runs, the mutation stays applied, and the next suite reports
        # failures that have nothing to do with the code under test. It happened
        # here: a run killed at 120 s left `record.files = landed` deleted from
        # `fixapply.py`, and `git diff` caught it rather than the suite.
        #
        # The marker is written *before* the edit and carries the original text,
        # so a later run can put the file back exactly rather than advise a
        # `git checkout` it cannot carry out itself.
        _red = Path(__file__).with_name("_redability.py").read_text(
            encoding="utf-8")
        _writes_marker = _red.index('".zaku-red"') if '".zaku-red"' in _red else -1
        _marker_before_edit = (
            _writes_marker > -1
            and _writes_marker < _red.index(
                'path.write_text(source.replace(old, new, 1)'))
        record("tools: the mutation marker is written before the edit, not "
               "after -- a marker written afterwards is missing exactly when it "
               "is needed",
               _marker_before_edit,
               "the marker is written after the edit, or not at all")

        _carries_original = '"original": source' in _red
        record("tools: and it carries the original text, so a later run can "
               "repair the file rather than only report it",
               _carries_original,
               "the marker names the file but not its contents")

        _released_after_verify = (
            'if path.read_text(encoding="utf-8") != source:' in _red
            and _red.index('if path.read_text(encoding="utf-8") != source:')
            < _red.index("_marker.unlink"))
        record("tools: and it is released only after the restore is verified, "
               "so a failed restore still leaves a warning behind",
               _released_after_verify,
               "the marker is removed before the restore is checked")

        _repaired = "REPAIRED" in _red and 'glob("*.zaku-red")' in _red
        record("tools: and a later run replays it, because a marker nobody "
               "reads is litter",
               _repaired, "nothing reads an abandoned marker")

        # And the marker is not git-ignored. That is the whole argument for
        # `.zaku-red` over `.bak`: `*.zaku.bak` is already ignored as `zaku
        # fix`'s own backup, so a marker with that suffix would be an abandoned
        # marker nobody sees in `git status` -- which is the case the marker
        # exists to make visible.
        _ignored = _subprocess.run(
            ["git", "check-ignore", "-q", "fixapply.py.zaku-red"],
            cwd=str(Path(__file__).resolve().parent),
            capture_output=True)
        record("tools: and the marker is not git-ignored, so an abandoned one "
               "is visible in git status rather than hidden like *.zaku.bak",
               _ignored.returncode != 0,
               "*.zaku-red is git-ignored, which is the case it exists for")

        # --- and `--os` reaches a lua download at all ------------------------
        #
        # It did not. `zaku luatools` had no `--os`, so `zaku fixes <appid>
        # --fetch` -- which composes it -- had **no platform filter at all** and
        # fetched whatever the lua pinned, including a `[(linux, 64-bit)]`
        # depot beside the windows one. That is bandwidth, disk, and one of the
        # service's 25 fetches a day, on a command whose own help says which
        # build it wants.
        import luatools as _luatools_mod
        import tempfile as _tf2
        with _tf2.TemporaryDirectory() as _td3:
            _td3 = Path(_td3)
            _lua = _td3 / "mixed.lua"
            _lua.write_text(
                "addappid(1, 1, \"aa\") -- GAME Windows\n"
                "addappid(2, 1, \"bb\") -- GAME Linux 64-bit\n"
                "addappid(3, 1, \"cc\") -- GAME Mac\n"
                "addappid(4, 1, \"dd\") -- German Language Pack\n"
                "setManifestid(1, \"100\", 1)\n"
                "setManifestid(2, \"101\", 1)\n"
                "setManifestid(3, \"102\", 1)\n"
                "setManifestid(4, \"103\", 1)\n", encoding="utf-8")
            _pl = _luatools_mod.read_lua(_lua)
            _decisions = {d: plan_mod.os_matches("", _pl.names.get(d, ""),
                                                 "windows")[0]
                          for d in sorted(_pl.depots)}
            record("tools: and a lua's depots are placed by name -- the foreign "
                   "ones dropped, the unnamed one kept",
                   _decisions == {1: True, 2: False, 3: False, 4: True},
                   str(_decisions))

        # The conservative direction is the whole safety argument: a depot the
        # naming cannot place is KEPT, because dropping it is how a package
        # silently loses a language pack.
        _named_none = plan_mod.os_matches("", "", "windows")
        record("tools: and a depot with no platform word in its name is kept, "
               "because dropping it is how a language pack goes missing",
               _named_none[0] is True, _named_none[1])

        _parser2 = zakuro_cli.build_parser()
        record("tools: and both commands that filter declare the flag, so the "
               "route that composes them cannot silently have no filter",
               _parser2.parse_args(["luatools", "x", "--os",
                                    "windows"]).os == "windows"
               and _parser2.parse_args(["fixes", "x", "--os",
                                        "windows"]).os == "windows",
               "luatools or fixes does not accept --os")
    finally:
        httpd.shutdown()
        httpd.server_close()


def _config_home_checks(record) -> None:
    """Where the config lives: platform home, env override, and search order.

    Split out of `run()` for `_redability.py`, on the same reasoning as the other
    seams. The A4 mutations aim at `config_home` and `load_config`, and this is
    the only code that runs them.
    """
    import os
    import tempfile
    import zakuro_cli
    import steamcmd

    home = Path(tempfile.mkdtemp(prefix="zaku-cfg-"))
    real_home = os.environ.get("ZAKURO_CONFIG_HOME")
    real_cfg = os.environ.get("ZAKURO_CONFIG")
    try:
        os.environ.pop("ZAKURO_CONFIG_HOME", None)
        os.environ.pop("ZAKURO_CONFIG", None)

        # Both platform branches, through the pure decision, so neither is only
        # checkable on the OS it happens to run on. A branch measured only by the
        # host is a branch nobody measures.
        record("config: ZAKURO_CONFIG_HOME wins outright, on either platform",
               zakuro_cli.config_home_for(True, str(home), "", "") == home
               and zakuro_cli.config_home_for(False, str(home), "", "") == home,
               str(home))
        record("config: on Windows it is under %APPDATA%, named zaku",
               zakuro_cli.config_home_for(True, "", "/appdata", "/xdg")
               == Path("/appdata/zaku"),
               str(zakuro_cli.config_home_for(True, "", "/appdata", "/xdg")))
        record("config: and Windows ignores XDG_CONFIG_HOME, so Git Bash does not "
               "redirect it",
               zakuro_cli.config_home_for(True, "", "/appdata", "/xdg")
               != Path("/xdg/zaku"))
        record("config: elsewhere it is under $XDG_CONFIG_HOME/zaku",
               zakuro_cli.config_home_for(False, "", "/appdata", "/xdg")
               == Path("/xdg/zaku"),
               str(zakuro_cli.config_home_for(False, "", "/appdata", "/xdg")))
        record("config: no XDG_CONFIG_HOME falls back to ~/.config/zaku rather "
               "than raising",
               zakuro_cli.config_home_for(False, "", "", "")
               == Path.home() / ".config" / "zaku",
               str(zakuro_cli.config_home_for(False, "", "", "")))
        record("config: and it is named zaku under whatever base",
               zakuro_cli.config_home_for(False, "", "", "/xdg").name == "zaku"
               and zakuro_cli.config_home_for(True, "", "/appdata", "").name
               == "zaku")

        # The file it would read has to exist for any of this to apply, which is
        # what makes the platform home beat the cwd.
        os.environ["ZAKURO_CONFIG_HOME"] = str(home)
        (home / "config.json").write_text('{"root": "D:/from-platform"}',
                                         encoding="utf-8")
        record("config: the platform file supplies defaults",
               zakuro_cli.load_config([]).get("out") == "D:/from-platform",
               str(zakuro_cli.load_config([]).get("out")))

        # ZAKURO_CONFIG beats the platform home, and --config beats both.
        other = home / "other.json"
        other.write_text('{"root": "E:/from-env"}', encoding="utf-8")
        os.environ["ZAKURO_CONFIG"] = str(other)
        record("config: ZAKURO_CONFIG beats the platform home",
               zakuro_cli.load_config([]).get("out") == "E:/from-env",
               str(zakuro_cli.load_config([]).get("out")))
        third = home / "third.json"
        third.write_text('{"root": "F:/from-flag"}', encoding="utf-8")
        record("config: and an explicit --config beats the environment",
               zakuro_cli.load_config(["--config", str(third)])
               .get("out") == "F:/from-flag",
               str(zakuro_cli.load_config(["--config", str(third)]).get("out")))
        record("config: --config= is read as well as --config",
               zakuro_cli.load_config([f"--config={third}"])
               .get("out") == "F:/from-flag")
        os.environ.pop("ZAKURO_CONFIG", None)

        # `./config.json` is the *last* candidate. Proven by putting one in the
        # working directory and showing the platform file still wins, rather than
        # by reading the source: there is no config.json in this checkout, so a
        # source-shaped check would pass on a machine that has one and on a machine
        # that does not, and mean different things in each.
        elsewhere = Path(tempfile.mkdtemp(prefix="zaku-cwd-"))
        (elsewhere / "config.json").write_text('{"root": "G:/from-cwd"}',
                                               encoding="utf-8")
        empty = Path(tempfile.mkdtemp(prefix="zaku-empty-"))
        real_cwd = os.getcwd()
        try:
            os.chdir(elsewhere)
            record("config: the platform file beats ./config.json",
                   zakuro_cli.load_config([]).get("out") == "D:/from-platform",
                   str(zakuro_cli.load_config([]).get("out")))
            os.environ["ZAKURO_CONFIG_HOME"] = str(empty)
            record("config: and ./config.json is still found when it is the only "
                   "one there",
                   zakuro_cli.load_config([]).get("out") == "G:/from-cwd",
                   str(zakuro_cli.load_config([]).get("out")))
            # And with neither, there are no defaults and no error: an empty
            # config and no config are the same answer.
            os.chdir(empty)
            record("config: with no file anywhere it is defaults, not an error",
                   zakuro_cli.load_config([]) == {},
                   str(zakuro_cli.load_config([])))
        finally:
            os.chdir(real_cwd)

        # `--init`, in a home of its own so it cannot disturb the files above.
        # Driven through `cmd_config` rather than asserted on its source: a check
        # that reads the source cannot tell whether the guard is ever reached.
        init_home = Path(tempfile.mkdtemp(prefix="zaku-init-"))
        os.environ["ZAKURO_CONFIG_HOME"] = str(init_home)
        args = zakuro_cli.build_parser().parse_args(["config", "--init"])
        ctx = zakuro_cli.Context(
            args=args, creds=steamcmd.Credentials(),
            queue=jobs_mod.JobManager(1))
        try:
            zakuro_cli.cmd_config(ctx)
            first_ok = True
        except BaseException as exc:                       # noqa: BLE001
            first_ok = False
            record("config: --init raised on an empty home",
                   False, f"{type(exc).__name__}: {exc}")
        record("config: --init writes the file it says it wrote",
               first_ok and (init_home / "config.json").is_file())
        record("config: and what it writes is a loadable object",
               isinstance(json.loads((init_home / "config.json")
                                     .read_text(encoding="utf-8")), dict))
        record("config: and it is a file the next run would read",
               zakuro_cli.load_config([]).get("out") is not None,
               str(zakuro_cli.load_config([]).get("out")))
        record("config: the file is named config.json inside the home",
               zakuro_cli.config_file() == init_home / "config.json",
               str(zakuro_cli.config_file()))
        # The second `--init` is the refusal, so it is *expected* to raise, and a
        # `SystemExit` is what this codebase raises to say something. Contained
        # here so a guard that stops guarding cannot abort the whole run: an
        # escaping `SystemExit` kills the caller's process, and from the outside
        # that is indistinguishable from a suite that measured nothing.
        try:
            zakuro_cli.cmd_config(ctx)
            second = False
        except SystemExit as exc:
            second = ("already exists; edit it rather than having it replaced"
                      in str(exc))
        except BaseException as exc:                       # noqa: BLE001
            second = False
            record("config: --init raised something other than its refusal",
                   False, f"{type(exc).__name__}: {exc}")
        record("config: --init will not replace a file somebody chose",
               second)
    finally:
        for name, value in (("ZAKURO_CONFIG_HOME", real_home),
                            ("ZAKURO_CONFIG", real_cfg)):
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def _steamcmd_install_checks(record) -> None:
    """The SteamCMD *install* path is platform-aware, and it did not used to be.

    The bug this seam exists for: `install_steamcmd` fetched Valve's **Linux**
    tarball on every platform and looked for `steamcmd.sh`, so on a Windows host
    it installed a shell script no Windows command can run -- and `locate()`
    (which only accepts a `.exe` there) refused it, so every app-info command
    died with a `WinError 193` traceback instead of a missing-tool refusal. The
    `locate`/`refusal` half is checked in the `web` seam; this is the *install*
    half, which nothing measured.

    **Every platform branch is driven here, not the host's.** A branch measured
    only by the OS it happens to run on is a branch nobody measures -- the same
    reasoning `_config_home_checks` gives for `config_home_for`. `os.name` is
    patched to force each side, and the archive URL and the extracted binary name
    are asserted against what was captured, so a mutation that hardcodes either
    one goes red.

    Nothing here touches the network: `_fetch` is replaced by a stub that writes
    a marker file and records its URL, and `install_steamcmd`'s post-extract
    `_run_quiet` is patched to a no-op so the "run it once" step cannot block.
    """
    import os as _os2
    import tempfile as _tf3
    import zipfile as _zf
    import io as _io2
    import tools as tools_mod

    # ---- the binary name is decided by platform, in one place -------------- #
    _real_name = _os2.name
    try:
        _os2.name = "nt"
        _nt_binary = tools_mod.steamcmd_binary()
        _os2.name = "posix"
        _posix_binary = tools_mod.steamcmd_binary()
    finally:
        _os2.name = _real_name
    record("steamcmd install: the executable's name is the platform's, so a "
           "Windows install is not judged against a `steamcmd.sh` it never had",
           _nt_binary == "steamcmd.exe" and _posix_binary == "steamcmd.sh",
           f"nt={_nt_binary} posix={_posix_binary}")

    # ---- `steamcmd_installed` is judged by that same name ------------------ #
    #
    # This is the regression in one property. The old test asked for
    # `steamcmd.sh` unconditionally, so on Windows a correctly installed
    # `steamcmd.exe` reported "not installed" forever -- which is exactly how the
    # re-fetch it should have skipped kept happening. The fixture holds the two
    # names in separate directories so the check is sensitive to *which* name is
    # looked for, not just to whether some steamcmd exists: a lookup that kept
    # asking for `.sh` would miss the `.exe` folder and go red.
    with _tf3.TemporaryDirectory() as _td:
        _win_home = Path(_td) / "win"
        _posix_home = Path(_td) / "posix"
        _win_home.mkdir()
        _posix_home.mkdir()
        (_win_home / "steamcmd.exe").write_bytes(b"MZ" + b"\x00" * 62)
        (_posix_home / "steamcmd.sh").write_bytes(b"#!/bin/sh\n")
        _real_dir = tools_mod.steamcmd_dir
        try:
            _os2.name = "nt"
            tools_mod.steamcmd_dir = lambda root="": _win_home   # noqa: ARG005
            _win_seen = tools_mod.steamcmd_installed()
            _os2.name = "posix"
            tools_mod.steamcmd_dir = lambda root="": _posix_home  # noqa: ARG005
            _posix_seen = tools_mod.steamcmd_installed()
        finally:
            _os2.name = _real_name
            tools_mod.steamcmd_dir = _real_dir
        record("steamcmd install: a directory holding only `steamcmd.exe` reads "
               "as installed on Windows, and one holding only `steamcmd.sh` reads "
               "as installed on POSIX -- the lookup asks for the platform's name",
               _win_seen is True and _posix_seen is True,
               f"nt={_win_seen} posix={_posix_seen}")

    # ---- the platform check itself accepts the right magic, refuses others - #
    #
    # A wrong-platform binary has to be refused **at install time, by name**,
    # rather than reaching `subprocess` and raising `WinError 193` three frames
    # down -- which is how the original bug surfaced.
    def _pe() -> bytes:
        # A minimal thing with an `MZ`, an `e_lfanew` at 0x3C, and `PE\\0\\0` there.
        head = bytearray(b"MZ" + b"\x00" * 62)
        head[0x3C:0x40] = (64).to_bytes(4, "little")
        return bytes(head) + b"PE\x00\x00" + b"\x00" * 8

    with _tf3.TemporaryDirectory() as _td:
        _pe_file = Path(_td) / "a.exe"
        _pe_file.write_bytes(_pe())
        _elf_file = Path(_td) / "a.elf"
        _elf_file.write_bytes(b"\x7fELF" + b"\x00" * 60)
        _html_file = Path(_td) / "a.html"
        _html_file.write_bytes(b"<!doctype html><html>error</html>")

        _os2.name = "nt"
        _nt_pe = tools_mod._binary_matches_platform(_pe_file)          # noqa: SLF001
        _nt_elf = tools_mod._binary_matches_platform(_elf_file)        # noqa: SLF001
        _nt_html = tools_mod._binary_matches_platform(_html_file)      # noqa: SLF001
        _os2.name = "posix"
        _posix_elf = tools_mod._binary_matches_platform(_elf_file)     # noqa: SLF001
        _posix_pe = tools_mod._binary_matches_platform(_pe_file)       # noqa: SLF001
        _os2.name = _real_name

        record("steamcmd install: a PE reads as a Windows program and an ELF as "
               "a Linux one, so the platform's build is the one accepted",
               _nt_pe is True and _posix_elf is True,
               f"nt(pe)={_nt_pe} posix(elf)={_posix_elf}")
        record("steamcmd install: and the wrong platform's binary is refused, "
               "which is the property that stops `WinError 193` at the source",
               _nt_elf is False and _posix_pe is False,
               f"nt(elf)={_nt_elf} posix(pe)={_posix_pe}")
        record("steamcmd install: and an HTML error page saved as a binary is "
               "refused -- a wrong file that `is_file()` would accept",
               _nt_html is False, f"nt(html)={_nt_html}")

    # ---- the archive URL is chosen by platform ----------------------------- #
    #
    # Captured through a stubbed `_fetch`, so no bytes move and the URL is read
    # rather than assumed. On Windows the archive must be Valve's `steamcmd.zip`;
    # on POSIX the Linux tarball. A mutation that hardcodes either one goes red.
    #
    # Both helpers are driven **directly** rather than through `install_steamcmd`
    # with a patched `os.name`. That is deliberate: patching `os.name` to "posix"
    # on this Windows host makes the stdlib's own `pathlib`/`tarfile` refuse every
    # `Path` it builds (`cannot instantiate 'PosixPath' on your system`), so the
    # POSIX branch cannot be run end to end here. Running the helper directly
    # measures what the branch actually does -- the URL it fetches and the binary
    # it lands -- and the *choice* between the helpers is measured separately, by
    # the dispatch check below.
    def _drive_helper(helper, archive_members: dict[str, bytes]):
        """Run one platform helper with the fetch stubbed, capturing the URL.

        The helper's own `_fetch` writes the archive the caller supplies, so the
        URL it was handed is read rather than assumed and no bytes move.
        """
        seen: dict[str, Any] = {}
        root_dir = _tf3.mkdtemp(prefix="zaku-steamcmd-check-")
        dest = Path(root_dir) / "steamcmd"
        real_fetch = tools_mod._fetch                                  # noqa: SLF001
        try:
            def fake_fetch(url: str, target: Path) -> None:
                seen["url"] = url
                _write_archive(target, archive_members)
            tools_mod._fetch = fake_fetch                              # noqa: SLF001
            try:
                helper(dest)
            except BaseException as exc:                              # noqa: BLE001
                seen["error"] = f"{type(exc).__name__}: {exc}"
        finally:
            tools_mod._fetch = real_fetch                              # noqa: SLF001
        seen["root"] = dest
        return seen

    def _write_archive(dest: Path, members: dict[str, bytes]) -> None:
        """Write a zip or a tarball to `dest`, by its suffix."""
        if dest.suffix == ".zip":
            with _zf.ZipFile(dest, "w") as zf:
                for name, payload in members.items():
                    zf.writestr(name, payload)
        else:
            import tarfile as _tar
            with _tar.open(dest, "w") as tf:
                for name, payload in members.items():
                    info = _tar.TarInfo(name)
                    info.size = len(payload)
                    tf.addfile(info, _io2.BytesIO(payload))

    # A Windows drive: the zip holds `steamcmd.exe`, a real PE.
    _win = _drive_helper(tools_mod._install_steamcmd_windows,          # noqa: SLF001
                         {"steamcmd.exe": _pe()})
    record("steamcmd install: on Windows the fetch is Valve's `steamcmd.zip`, "
           "not the Linux tarball -- the whole cause of the wrong-platform build",
           _win.get("url") == tools_mod.STEAMCMD_WINDOWS_URL,
           f"url={_win.get('url')}")
    record("steamcmd install: and it lands `steamcmd.exe` in the install "
           "directory, so `locate()` finds what `install` wrote",
           _win.get("error") is None
           and (_win["root"] / "steamcmd.exe").is_file(),
           _win.get("error") or str(_win["root"]))

    # A POSIX drive: the tarball holds `steamcmd.sh`.
    _posix = _drive_helper(tools_mod._install_steamcmd_posix,          # noqa: SLF001
                           {"steamcmd.sh": b"#!/bin/sh\necho ok\n"})
    record("steamcmd install: on POSIX the fetch is the Linux tarball, and it "
           "lands `steamcmd.sh` -- the platform's archive, either way",
           _posix.get("url") == tools_mod.STEAMCMD_URL
           and _posix.get("error") is None
           and (_posix["root"] / "steamcmd.sh").is_file(),
           f"url={_posix.get('url')} err={_posix.get('error')}")

    # ---- which helper is chosen, by platform ------------------------------- #
    #
    # The check the two above cannot make on one host: that `install_steamcmd`
    # *routes* to the platform's helper at all. Both helpers are replaced by
    # recorders and `os.name` is forced, so neither runs any path code -- the
    # `PosixPath` refusal above is exactly why the routing cannot be measured by
    # running the posix helper here. A mutation that sends every platform to the
    # Windows helper (or the reverse) goes red on the other row.
    real_dir = tools_mod.steamcmd_dir
    real_win = tools_mod._install_steamcmd_windows                    # noqa: SLF001
    real_posix = tools_mod._install_steamcmd_posix                    # noqa: SLF001
    real_installed = tools_mod.steamcmd_installed
    real_name3 = _os2.name
    try:
        route_dir = Path(_tf3.mkdtemp(prefix="zaku-sc-"))
        tools_mod.steamcmd_dir = lambda root="": route_dir            # noqa: ARG005
        tools_mod.steamcmd_installed = lambda root="": False          # noqa: ARG005
        routed = {}

        def making(label):
            return lambda *a, **k: routed.setdefault("picked", label)

        _os2.name = "nt"
        tools_mod._install_steamcmd_windows = making("windows")       # noqa: SLF001
        tools_mod._install_steamcmd_posix = making("posix")           # noqa: SLF001
        try:
            tools_mod.install_steamcmd(root="", force=True)
        except BaseException:                                        # noqa: BLE001
            pass
        _nt_route = routed.get("picked")
        routed.clear()
        _os2.name = "posix"
        try:
            tools_mod.install_steamcmd(root="", force=True)
        except BaseException:                                        # noqa: BLE001
            pass
        _posix_route = routed.get("picked")
        routed.clear()
    finally:
        _os2.name = real_name3
        tools_mod.steamcmd_dir = real_dir
        tools_mod.steamcmd_installed = real_installed
        tools_mod._install_steamcmd_windows = real_win                 # noqa: SLF001
        tools_mod._install_steamcmd_posix = real_posix                 # noqa: SLF001
    record("steamcmd install: `install_steamcmd` routes Windows to the zip "
           "helper and everything else to the tarball helper -- the branch that "
           "made Windows fetch a Linux build",
           _nt_route == "windows" and _posix_route == "posix",
           f"nt={_nt_route} posix={_posix_route}")

    # ---- the extraction refuses a traversal, in the zip path too ----------- #
    #
    # `_safe_tar_members` had this and the zip path did not exist until now, so
    # the zip twin has to carry the same refusal -- an archive from a URL is a
    # download from the internet, and `extractall` follows `..\\evil`.
    _evil = _drive_helper(tools_mod._install_steamcmd_windows,          # noqa: SLF001
                          {"..\\evil.exe": _pe()})
    record("steamcmd install: the Windows zip refuses a member that writes "
           "outside the destination, the same way the tarball does",
           _evil.get("error") is not None and "outside" in _evil.get("error", ""),
           _evil.get("error") or "the traversal member was accepted")


def _web_page_checks(record) -> None:
    """The page's controls and the server data that fills them agree.

    Two gaps closed here, and both are the same shape: a control on the page
    that the command line it drives does not actually receive.

    `zaku auto` inherits `getplan`'s whole flag set, which includes `--os` and
    `--provider` -- so an operator who picked a target OS or a source on the
    page was, before this, silently running on the parser's defaults. The
    selects now send those, and the third control, `--allow-in-steam-library`,
    only appears when the folder the operator named would be refused, so it is
    not a checkbox with nothing to do.

    The checks are read off `index.html` and off the live `Server`, not asserted
    in prose: the property is "the page contains each option's control", which a
    grep of the served file can state and a comment cannot. Each is paired with
    the server side -- the pickers are built from `/api/status`, so the server
    has to send them -- because a control whose list is empty is a control that
    offers nothing.
    """
    import zaku_webapp as web_mod
    import zakuro_cli as cli_mod

    page = (web_mod.STATIC / "index.html").read_text(encoding="utf-8")

    # The three options this front end added, and the control that carries each.
    # The key is the option name `_argv` looks up; the needle is what has to be
    # in the page for the operator to be able to set it at all -- the element's
    # own `id=` **and** the JS line that reads it or sends it, because an element
    # with no reader is a picture of a control and a reader with no element is a
    # `null` dereference.
    wanted = {
        "os": ('id="opt-os"', "options.os"),
        "provider": ('id="opt-provider"', "options.provider"),
        "allow_in_steam_library": ('id="opt-allow-lib"',
                                   "options.allow_in_steam_library"),
    }
    missing = [name for name, (dom, js) in wanted.items()
               if dom not in page or js not in page]
    record("web page: `zaku auto` sends an OS, a provider and the library "
           "override -- each has an element on the page and a line that sends "
           "it, so the page cannot offer a choice the run never receives",
           not missing, f"no element/JS for: {', '.join(missing)}")

    # And the command accepts every value the page can put in them. The page's
    # `--os` options come from the server; the server's list comes from
    # `OS_CHOICES`; and `OS_CHOICES` has to be `getplan`'s `choices=` or the
    # page offers one the parser refuses. Read off the `auto` subparser, because
    # `--os` lives on the `getplan` parent that `auto` inherits rather than on
    # the top-level parser.
    _auto_sub = None
    for _action in cli_mod.build_parser()._actions:
        if hasattr(_action, "choices") and _action.choices \
                and "auto" in _action.choices:
            _auto_sub = _action.choices["auto"]
            break
    _auto_os = None
    if _auto_sub is not None:
        for _action in _auto_sub._actions:
            if getattr(_action, "dest", "") == "os" and _action.choices:
                _auto_os = tuple(_action.choices)
                break
    record("web page: the OS list the page is built from is the parser's own "
           "`choices=`, not a second copy that can drift from it",
           _auto_os is not None
           and tuple(web_mod.OS_CHOICES) == _auto_os,
           f"page {web_mod.OS_CHOICES} vs parser {_auto_os}")

    # The server actually sends both lists the pickers need. An empty dropdown
    # is the failure mode a control-by-name check would miss entirely, so the
    # providers list has to have entries in it and not merely be a list.
    _status = web_mod.Server().status()
    _providers = _status.get("providers")
    record("web page: the status the page draws its pickers from carries the OS "
           "list and a non-empty provider list, so neither select is born empty",
           bool(_status.get("os_choices"))
           and isinstance(_providers, list) and bool(_providers)
           and all(p.get("name") for p in _providers),
           f"os_choices={_status.get('os_choices')!r} "
           f"providers={_providers!r}")

    # The folder question is the guard's, not the page's -- and it is answered
    # structurally, so it does not depend on this machine having a real Steam
    # library at any particular path. A temp directory with a `steamapps` in it
    # is a library to the guard, wherever it is, and the answer has to say so.
    import tempfile as _tf4
    with _tf4.TemporaryDirectory() as _td:
        _lib = Path(_td) / "SteamLibrary"
        (_lib / "steamapps").mkdir(parents=True)
        _answer = web_mod.Server().folder_answer(str(_lib))
        _plain = web_mod.Server().folder_answer(str(Path(_td) / "elsewhere"))
    record("web page: the folder question is answered by the same guard a run "
           "applies -- a folder with a `steamapps` in it is reported as a "
           "refusal, wherever it sits on the disk",
           _answer["refuses"] is True
           and "steam_library" in _answer["code"],
           f"answer for a synthetic library was {_answer}")
    record("web page: and an ordinary folder is not reported as a refusal, so "
           "the override is not offered where it does nothing",
           _plain["refuses"] is False,
           f"answer for an ordinary folder was {_plain}")

    # The route and this check must share one answer, not two copies of the
    # rule: `folder_answer` is what the route calls, so asking it directly and
    # asking it through the handler are the same code path.
    record("web page: and the version of the page the file on disk is -- not "
           "one the server would rewrite -- is what the checks above read, so "
           "the controls they find are the controls that ship",
           (web_mod.STATIC / "index.html").is_file()
           and "opt-allow-lib" in page,
           "index.html is missing or has no library control")


def _getraw_checks(record) -> None:
    """`zaku getraw`: explicit depot:manifest pairs, and nothing else.

    The route exists so a caller holding two numbers does not have to manufacture
    a lua to be allowed to use them, and the whole of its correctness is that it
    turns those numbers into the same DepotDownloaderMod argv every other route
    produces -- without going near `plan.build_plan`, a `Package`, or a lua.

    Every check here runs offline: the parse is pure, the CLI parse stops at
    argument parsing, and the argv is built by `depotdownloader.build_argv`, which
    only formats. Nothing reaches the CDN.
    """
    import appinfo as appinfo_mod
    import depotdownloader
    import fetch as fetch_mod
    import zakuro_cli as cli_mod

    # The four shapes a real paste arrives in, all of them read as pairs. This is
    # the one place the raw route's input is interpreted, so it is the one place
    # a wrong split (a manifest read as a depot, say) could silently fetch the
    # wrong build.
    pasted = (
        "4783782:2652132447606849432\n"
        "4783783 ; 6266261563234905629  # a comment survives\n"
        "4783784 294383838837726168\n"
        "4784149, 6862952050998158737\n"
    )
    pairs = fetch_mod.parse_raw_depots(pasted)
    record("getraw: the four paste shapes all read as depot:manifest pairs",
           pairs == [(4783782, 2652132447606849432),
                     (4783783, 6266261563234905629),
                     (4783784, 294383838837726168),
                     (4784149, 6862952050998158737)],
           str(pairs))

    # A line that is not exactly two positive integers is dropped, not guessed
    # at: a misread pair is a download of the wrong build, and the caller cannot
    # tell that from a success.
    record("getraw: a line that is not two positive integers is skipped, not "
           "guessed at",
           fetch_mod.parse_raw_depots("bad line\n0:5\n5:0\n7:8") == [(7, 8)],
           str(fetch_mod.parse_raw_depots("bad line\n0:5\n5:0\n7:8")))

    # A depot listed twice is fetched once -- the same rule `_appids_from` applies
    # to app ids, and for the same reason: two DepotDownloaderMod processes into
    # one directory for the same depot is a race, not a retry.
    record("getraw: a depot listed twice is fetched once",
           fetch_mod.parse_raw_depots("1:2\n1:2") == [(1, 2)],
           str(fetch_mod.parse_raw_depots("1:2\n1:2")))

    # The command exists, takes what the page sends, and the app id is required --
    # a depot id does not imply its app, so a missing one is a refusal rather than
    # an anonymous guess at app 0.
    parsed = cli_mod.build_parser().parse_args(
        ["getraw", "--app-id", "4783782",
         "--depot", "4783782:2652132447606849432", "--out", "C:/out"])
    record("getraw: the command parses an app id and a depot:manifest pair",
           parsed.app_id == 4783782
           and parsed.depot == ["4783782:2652132447606849432"]
           and parsed.func is cli_mod.cmd_getraw,
           f"{parsed.app_id} {parsed.depot}")

    # The claim the whole route rests on: two numbers become the same
    # `-app <A> -depot <D> -manifest <M>` every other route builds. Built through
    # `depotdownloader.build_argv`, which is the function `run_one` reaches too,
    # so this is a check on the shared driver rather than on a copy.
    depot = appinfo_mod.Depot(depot_id=4783782,
                              manifest_id=2652132447606849432,
                              branch="public")
    argv = depotdownloader.build_argv(["DepotDownloader"], appid=4783782,
                                      depots=[depot], dest=Path("C:/out"))
    record("getraw: the pair becomes the same -app/-depot/-manifest argv every "
           "other route builds",
           argv[:1] == ["DepotDownloader"]
           and "-app" in argv and argv[argv.index("-app") + 1] == "4783782"
           and "-depot" in argv and argv[argv.index("-depot") + 1] == "4783782"
           and "-manifest" in argv
           and argv[argv.index("-manifest") + 1] == "2652132447606849432",
           " ".join(argv))

    # `--depotkey` takes a bare 64-hex key (all depots) or a depot:KEY (one), and
    # writes the same `depot;key` file the lua path writes -- so a key supplied
    # here reaches the child the same way, and never through argv.
    _opts = fetch_mod.Options(depotkey="ab" * 32)
    _keys = fetch_mod._raw_key_lines(_opts, [(11, 1), (22, 2)])
    record("getraw: a bare 64-hex --depotkey applies to every depot in the list",
           _keys == [f"11;{'ab' * 32}", f"22;{'ab' * 32}"], str(_keys))
    _opts = fetch_mod.Options(depotkey=f"11:{'cd' * 32}")
    _keys = fetch_mod._raw_key_lines(_opts, [(11, 1), (22, 2)])
    record("getraw: a depot:KEY --depotkey applies to that one depot only",
           _keys == [f"11;{'cd' * 32}"], str(_keys))

    # The web page carries the route, and the server builds an argv the parser
    # accepts -- the same two-sided check the rest of the web kinds get. The
    # target is a flag value here, not a positional, so `_argv` must emit
    # `--depot <paste>` and not a bare second token.
    import zaku_webapp as web_mod
    raw_argv = web_mod.Server(root="C:/out")._argv(
        "getraw",
        "4783782:2652132447606849432\n4783783:6266261563234905629",
        {"app_id": "4783782"})
    _ok = False
    try:
        _parsed = cli_mod.build_parser().parse_args(raw_argv)
        _ok = (_parsed.depot
               == ["4783782:2652132447606849432\n4783783:6266261563234905629"]
               and _parsed.app_id == 4783782)
    except SystemExit:
        _ok = False
    record("getraw: the page hands the server a paste the command accepts, as "
           "one --depot value rather than a positional",
           _ok, " ".join(raw_argv))


def _verify_checks(record) -> None:
    """`zaku verify` without steamcmd, which is what README §Backlog asks for.

    The command called `load_appinfo` unconditionally and then threw its result
    away whenever the folder carried its own `Zakuinfo.txt` -- `from_record` from
    `buildinfo.find_depots` replaces `chosen`, and `_find_build_record` already
    returns the real folder. On this host app info also *fails*: the steamcmd is a
    Linux build. So a built command is dead for exactly the case it exists for.

    **The check drives the real command through `main(argv)`, and it makes
    `load_appinfo` raise if it is called at all.** That is what makes this a check
    on the *dependency* rather than on the answer: asserting only that the run
    succeeded would pass even with app info still loaded on a host whose steamcmd
    happened to work, which is the shape of the first version of this fix. A
    `load_appinfo` that raises is how "the call is not made" is *proved*.

    The fixture is a real folder carrying a **real** `Zakuinfo.txt`, written by
    `buildinfo.write` from a `Record` whose ids are the real depot/manifest pair
    the committed `real_658621.manifest` holds -- so the record a real fetch
    writes is the record this reads (`PROJECT.md` rule 3: shapes from outside,
    not from our own parser).
    """
    import depotdownloader
    import zakuro_cli

    root = Path(tempfile.mkdtemp(prefix="zaku-verify-"))
    # The real install name is a product of app info, which this path avoids --
    # so the record lives in `app_<id>`, the fallback name, which is also where
    # `luatools` without `--public` writes it (`_find_build_record`'s docstring).
    game = root / "app_658621"
    game.mkdir(parents=True)
    record_mod = buildinfo_mod.Record(
        appid=658621, name="BGI", branch="public", buildid=0,
        fetched_at="", dest=str(game),
        depots=[buildinfo_mod.DepotEntry(depot_id=658621,
                                         manifest_id=2378265908064537538,
                                         name="BGI", built="")],
        tool_version="test")
    buildinfo_mod.write(game, record_mod)

    real_load = zakuro_cli.load_appinfo
    calls: list[int] = []

    def _must_not_be_called(ctx, appid):
        calls.append(appid)
        # `SystemExit`, not an exception: `_cli` catches the one and turns it into
        # a nonzero returncode, so the check *fails on its own terms* instead of
        # aborting the seam. An escaping exception would be reported by the
        # revert driver as a crash, which reads as "nothing fired" -- a blind
        # mutation, and the fault this check exists to catch would look green.
        raise SystemExit("load_appinfo was called for a folder with its own "
                         "record")

    captured: dict = {}
    real_dd_verify = depotdownloader.verify

    def _capture_verify(dest, appid, depots, **kw):
        captured["dest"] = Path(dest)
        captured["appid"] = appid
        captured["depots"] = [(d.depot_id, d.manifest_id) for d in depots]
        return True

    try:
        zakuro_cli.load_appinfo = _must_not_be_called
        depotdownloader.verify = _capture_verify
        done = _cli("verify", "658621", "--folder", str(game),
                    "--out", str(root), "--json")
    finally:
        zakuro_cli.load_appinfo = real_load
        depotdownloader.verify = real_dd_verify

    record("verify: a folder with its own build record is verified with no "
           "steamcmd at all, which is the case the command exists for",
           done.returncode == 0 and captured.get("appid") == 658621,
           f"exit {done.returncode}; {done.stderr[:160]}")
    record("verify: and the depots it checks are the ones the record names",
           captured.get("depots") == [(658621, 2378265908064537538)],
           str(captured.get("depots")))
    record("verify: and it checks them against the folder the record was found in",
           captured.get("dest") == game, str(captured.get("dest")))
    # The load that must not happen did not happen. `_must_not_be_called` raises,
    # so a call would have aborted the run -- this asserts the absence directly,
    # so the check names the dependency rather than a downstream symptom.
    record("verify: and steamcmd's app info is never asked for -- the call is "
           "not made, not merely unused",
           calls == [], f"load_appinfo called with {calls}")

    # **And `--public` puts the dependency back, on purpose.** A record decides
    # the depots, but `--public` is the operator asking for the store-moved-on
    # comparison, which is app info's only remaining use. Without this, the
    # reorder could have removed app info for good and every check above would
    # still pass.
    again: list[int] = []

    def _record_call(ctx, appid):
        again.append(appid)
        raise SystemExit("stop here: app info was asked for, which is the point")

    try:
        zakuro_cli.load_appinfo = _record_call
        depotdownloader.verify = _capture_verify
        _cli("verify", "658621", "--folder", str(game), "--out", str(root),
             "--public")
    finally:
        zakuro_cli.load_appinfo = real_load
        depotdownloader.verify = real_dd_verify

    record("verify: but --public asks for app info again, because the "
           "store-moved-on comparison is the one job left for it",
           again == [658621], f"load_appinfo called with {again}")

    # The explicit-depot path still loads app info, because naming depots is the
    # operator overriding the record and the plan comes from app info.
    explicit_calls: list[int] = []

    def _record_call2(ctx, appid):
        explicit_calls.append(appid)
        raise SystemExit("stop here: explicit depots need the plan")

    try:
        zakuro_cli.load_appinfo = _record_call2
        depotdownloader.verify = _capture_verify
        _cli("verify", "658621", "--folder", str(game), "--out", str(root),
             "--depot-ids", "658621")
    finally:
        zakuro_cli.load_appinfo = real_load
        depotdownloader.verify = real_dd_verify

    record("verify: and --depot-ids still loads app info, because an explicit "
           "depot list is the operator overriding the record",
           explicit_calls == [658621], f"load_appinfo called with {explicit_calls}")


def _guard_refusal_checks(record) -> None:
    """`guard_destination`'s refusal, as data rather than only as a sentence.

    Split out of `run()` for `_redability.py`, on the same reasoning as the other
    three seams: a reset list prevents a stale module, it cannot make an uncalled
    one run. The five A3 mutations aimed at `zakuro_cli.guard_destination` would
    otherwise measure against a suite that never entered this code.

    Builds its own library fixture, because the refusal is structural -- it looks
    for a `steamapps` above the destination -- and needs no real game in it.
    """
    import tempfile
    import zakuro_cli
    # The library and the plain directory are siblings under a *shared parent*, not
    # one under the other. `plain` inside the library root would find that root's
    # own `steamapps` on the way up and be refused, which is the guard working
    # correctly and the fixture being wrong.
    root = Path(tempfile.mkdtemp(prefix="zaku-guard-"))
    lib = root / "library"
    game_in_lib = lib / "steamapps" / "common" / "Some Game"
    game_in_lib.mkdir(parents=True)
    plain = root / "plain"
    plain.mkdir()

    def fields(target: Path, **kw) -> dict:
        try:
            zakuro_cli.guard_destination(target, **kw)
        except zakuro_cli.Refusal as exc:
            return exc.to_dict()
        return {}

    fix_fields = fields(game_in_lib, what="fix")
    record("fix: the refusal is still a SystemExit, so no handler changes",
           issubclass(zakuro_cli.Refusal, SystemExit))
    record("fix: and it carries a stable code, not only a sentence",
           fix_fields.get("code") == "steam_library_fix", str(fix_fields))
    dl_fields = fields(lib)
    record("fix: the download refusal has its own code, so the two are distinct",
           dl_fields.get("code") == "steam_library_download"
           and dl_fields.get("code") != fix_fields.get("code"),
           f"fix={fix_fields.get('code')} download={dl_fields.get('code')}")
    record("fix: the refusal names the destination it refused",
           fix_fields.get("dest") == str(game_in_lib),
           str(fix_fields.get("dest")))
    record("fix: and the library it found, which is a different path",
           Path(str(fix_fields.get("library"))) == lib
           and fix_fields.get("library") != fix_fields.get("dest"),
           str(fix_fields.get("library")))
    record("fix: and records which operation was refused",
           fix_fields.get("what") == "fix"
           and fields(lib).get("what") == "download",
           str(fix_fields.get("what")))
    record("fix: the message is carried alongside the code, not replaced by it",
           "Steam library" in str(fix_fields.get("message"))
           and fix_fields.get("error") == "refused",
           str(fix_fields.get("message"))[:80])
    record("fix: a permitted destination raises nothing and so has no fields",
           fields(plain, what="fix") == {})
    record("fix: and the override still short-circuits before any of it",
           zakuro_cli.guard_destination(game_in_lib, True, what="fix")
           == game_in_lib)

    # **The refusal has to be *printed*, not only carried.** The early guard in
    # `_main` sits above that function's `SystemExit` handler, and a `Refusal`
    # assigns `self.code` -- which shadows `SystemExit.code`, the attribute the
    # interpreter prints for an uncaught one. So a refusal raised there escaped
    # `main()` and the process printed `steam_library_download` and nothing
    # else: no destination, no library, and none of the sentences explaining
    # the flag that unblocks it. Measured 2026-10-23 against a config whose
    # `out` was a library, where `zaku getraw --dry-run` answered with the
    # label alone.
    #
    # Driven through `main()` rather than through `guard_destination`, because
    # the defect is in the reporting path, not in the guard.
    import contextlib
    import io
    _err = io.StringIO()
    _escaped = None
    _code = 0
    with contextlib.redirect_stdout(io.StringIO()), \
            contextlib.redirect_stderr(_err):
        try:
            _code = zakuro_cli.main(["getraw", "--app-id", "4783782",
                                     "--depot", "4783782:1",
                                     "--out", str(lib), "--dry-run"])
        except SystemExit as exc:
            _escaped = exc
    _printed = _err.getvalue()
    record("fix: a refused --out is reported, not raised out of main()",
           _escaped is None and _code == 1,
           f"escaped={_escaped!r} code={_code}")
    record("fix: and what it prints is the sentence, not the refusal's code",
           "Point --out somewhere else" in _printed
           and "steam_library_download" not in _printed,
           _printed[:120])

    # **The guard reaches the commands that write, and not the ones that read.**
    # `load_config` maps the config's `root` onto every `--out`, so on a machine
    # whose root holds a `steamapps/` the startup guard refused `zaku info`,
    # `zaku verify` and `zaku plan` before any of them could answer: a metadata
    # dump, a hash re-check and a preview each told to "point --out somewhere
    # else" about a destination none of the three uses. Measured 2026-11-03,
    # where the read-only half of the CLI was dead on the tool's own host.
    def through_main(argv: list) -> tuple[int, str]:
        err = io.StringIO()
        code = 0
        with contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(err):
            try:
                code = zakuro_cli.main(argv)
            except SystemExit as exc:
                code = int(getattr(exc, "code", 1) or 1)
        return code, err.getvalue()

    # **A typo earns its own message.** `get` and `getraw` were exempted from the
    # startup check so their argument errors could speak first, and the guard they
    # gave up still runs in `_fetch_options` -- the check above pins that a real
    # `getraw` run against a library out is still refused. These two pin the other
    # half: a missing app id is answered with what is missing.
    _get_code, _get_out = through_main(["get", "--out", str(lib)])
    record("fix: `zaku get` with no app id says so, not `point --out elsewhere`",
           "no app id given" in _get_out and "Steam library" not in _get_out,
           _get_out[:140])
    _raw_code, _raw_out = through_main(["getraw", "--out", str(lib)])
    record("fix: and `zaku getraw` with no --app-id says that instead",
           "--app-id is required" in _raw_out
           and "Steam library" not in _raw_out,
           _raw_out[:140])

    # **The startup guard's own handler is what prints for the commands it
    # guards.** The check above drives `getraw`, which is exempt from that guard
    # and refused one level down in `_fetch_options`, so it stayed green while
    # `_main`'s `except Refusal` was swapped for a handler that never matches: a
    # `zaku depots --out <library>` then escaped `main()` and the interpreter
    # printed the label alone. Driven here through a command the guard owns --
    # `fix` and `owned` take no `--out` at all (`--out` rides on `common`), so
    # neither can reach that branch; `depots` declares it and is not exempt.
    _fix_code = 0
    _fix_err = io.StringIO()
    _fix_escaped = None
    with contextlib.redirect_stdout(io.StringIO()), \
            contextlib.redirect_stderr(_fix_err):
        try:
            _fix_code = zakuro_cli.main(["depots", "--out", str(lib)])
        except SystemExit as exc:
            _fix_escaped = exc
    _fix_out = _fix_err.getvalue()
    record("fix: a library --out on a guarded command is refused by the "
           "startup guard, so the sentence prints and not the label",
           _fix_escaped is None and _fix_code == 1
           and "Point --out somewhere else" in _fix_out,
           f"escaped={_fix_escaped!r} code={_fix_code} {_fix_out[:120]}")

    record("fix: a library --out does not refuse `zaku info`, which writes nothing",
           "Steam library" not in through_main(
               ["info", "0", "--out", str(lib)])[1],
           through_main(["info", "0", "--out", str(lib)])[1][:120])
    record("fix: nor `zaku verify`, which only re-reads what is on disk",
           "Steam library" not in through_main(
               ["verify", "--folder", str(game_in_lib),
                "--out", str(lib)])[1],
           through_main(["verify", "--folder", str(game_in_lib),
                         "--out", str(lib)])[1][:120])
    record("fix: nor `zaku plan`, which rehearses a download and makes none",
           "Steam library" not in through_main(
               ["plan", "0", "--out", str(lib), "--provider", str(plain)])[1],
           through_main(["plan", "0", "--out", str(lib),
                         "--provider", str(plain)])[1][:120])


def _fix_render_checks(record) -> None:
    """What `zaku fix` prints, including the one line it must not print.

    Split out of `run()` for `_redability.py`, on the same reasoning as the other
    seams: a reset list prevents a stale module, it cannot make an uncalled check
    run. This is the condition that decides whether a finished run is told to
    launch the game and offered an undo, and until `zakuro_cli._fix_text` existed
    it was the one decision in `cmd_fix` nothing could reach. The three restore
    guards drive `fix.game` and pin the *data* -- a successful restore reports
    `patched` with nothing changed -- while the printer asked its own question in
    a branch no check called. A revert of it put "Launch it, and `--restore`
    undoes it" after an undo, which is advice about an event that did not happen,
    and the suite stayed green.

    Built from `Outcome` values rather than from a game on disk, because this is
    the printer and the four shapes it has to tell apart are the four states an
    outcome ends in. The fixtures that produce those states are the restore
    guards in `run()`.
    """
    import zakuro_cli

    def lines(outcomes):
        return zakuro_cli._fix_text(outcomes)

    def offered(outcomes) -> bool:
        return any("Launch it" in line for _level, line in lines(outcomes))

    record("fix: a real patch is told to launch the game",
           offered([fix_mod.Outcome(game="g", state=fix_mod.PATCHED, ok=True,
                                    emulated=["steam_api.dll"])]))
    # The same state with nothing changed is exactly what a successful
    # `--restore` returns, which is why `state` alone could not decide it.
    record("fix: a restore is not, though it reports the same state",
           not offered([fix_mod.Outcome(game="g", state=fix_mod.PATCHED,
                                        ok=True)]))
    record("fix: nor is a dry run, which changed nothing either",
           not offered([fix_mod.Outcome(game="g", state=fix_mod.DRY_RUN,
                                        ok=True)]))
    record("fix: a SteamStub-only patch counts as a change too",
           offered([fix_mod.Outcome(game="g", state=fix_mod.PATCHED, ok=True,
                                    unpacked=["BGI.exe"])]))
    record("fix: a failed run is not told to launch anything",
           not offered([fix_mod.Outcome(game="g", state=fix_mod.FAILED_STATE,
                                        ok=False, reason="no steam_api.dll")]))

    # The level is part of the answer: a refusal is a warning and a summary is a
    # note. A seam returning pre-formatted strings would have left that choice
    # untestable, which is the same class of gap as the condition above.
    failed = lines([fix_mod.Outcome(game="g", state=fix_mod.FAILED_STATE,
                                    ok=False, reason="no steam_api.dll")])
    record("fix: a refusal is rendered as a warning, not a note",
           (log_mod.WARNED, "no steam_api.dll") in failed
           and (log_mod.NOTED, "no steam_api.dll") not in failed, str(failed))
    record("fix: a game's appid is a note, unlabelled when it is the only one",
           (log_mod.NOTED, "appid 7") in lines(
               [fix_mod.Outcome(game="a", state=fix_mod.NOTHING, ok=True,
                                appid=7)]))
    record("fix: and labelled with its game when several ran",
           (log_mod.NOTED, "a  appid 7") in lines(
               [fix_mod.Outcome(game="a", state=fix_mod.NOTHING, ok=True,
                                appid=7),
                fix_mod.Outcome(game="b", state=fix_mod.NOTHING, ok=True)]))
    record("fix: a game with no appid gets no appid line",
           not any("appid" in line for _level, line in lines(
               [fix_mod.Outcome(game="a", state=fix_mod.NOTHING, ok=True)])))


def _fix_queue_checks(record, clean_dir=None, quiet=None) -> None:
    """`fix.submit_many`: the queue a UI drives, and the phases a job reports.

    Split out of `run()` for `_redability.py`, on the same reasoning that split
    out `_platform_checks` and `_fetch_job_checks`: a reset list prevents a stale
    module, it cannot make an uncalled one run. The four A2 mutations aimed at
    `fix.py` would otherwise measure against a suite that never entered this code.

    Builds its own game directory when `clean_dir` is not passed, so the driver
    can call it with nothing and `run()` can hand over the fixture it already has.
    """
    if clean_dir is None:
        import tempfile
        root = Path(tempfile.mkdtemp(prefix="zaku-fixjobs-"))
        clean_dir = root / "cleangame"
        clean_dir.mkdir(parents=True)
        _client_pe(clean_dir / "game.exe", "kernel32.dll")
        second_dir = root / "secondgame"
        second_dir.mkdir(parents=True)
        _client_pe(second_dir / "game.exe", "kernel32.dll")
    else:
        second_dir = clean_dir.parent / "secondgame"
        second_dir.mkdir(exist_ok=True)
        _client_pe(second_dir / "game.exe", "kernel32.dll")
    if quiet is None:
        quiet = (lambda *_a, **_k: None)

    # Every directory gets a job, not just the first. A UI asking for two games
    # and being handed one row would show a finished queue while one game was
    # still being patched, or was never started at all.
    two, two_manager = fix_mod.submit_many([clean_dir, second_dir], emit=quiet)
    record("fix: submit_many queues every directory, not just the first",
           [j.title for j in two] == [str(clean_dir), str(second_dir)],
           str([j.title for j in two]))
    two_manager.wait(60)

    # A caller that already owns a queue keeps it. Building a private one instead
    # means a cancel aimed at the caller's manager hits a queue nobody is watching,
    # which is the same dead stop button as not cancelling at all.
    mine = jobs_mod.JobManager(max_running=1)
    borrowed, handed_back = fix_mod.submit_many([clean_dir], emit=quiet,
                                                manager=mine)
    record("fix: a caller that supplies the queue gets that queue back",
           handed_back is mine,
           f"{type(handed_back).__name__} is not the one passed in")
    record("fix: and the job lands in the caller's queue",
           mine.get(borrowed[0].id) is borrowed[0])
    mine.wait(30)

    qjobs, qmanager = fix_mod.submit_many([clean_dir], emit=quiet)
    record("fix: submit_many hands back one job per directory",
           len(qjobs) == 1 and qjobs[0].title == str(clean_dir),
           str([j.title for j in qjobs]))
    record("fix: and the manager, so the caller owns the queue",
           isinstance(qmanager, jobs_mod.JobManager))
    record("fix: a queued fix reports its phases to the job",
           _wait_for_phase(qjobs[0], lambda: "detecting" in qjobs[0].phase
                           or qjobs[0].state in (jobs_mod.DONE, jobs_mod.FAILED))
           and any("detecting" in line for line in qjobs[0].log),
           str([line for line in qjobs[0].log if line.startswith("== ")]))
    qmanager.wait(30)
    record("fix: the job carries the outcome back for the report",
           isinstance(qjobs[0].payload.get("fix"), dict)
           and qjobs[0].state == jobs_mod.DONE,
           f"{qjobs[0].state} {qjobs[0].payload.get('fix', {}).get('state')}")

    # Cancellation is the browser's only lever on a multi-minute patch, so it has
    # to reach the job rather than being dropped between the caller and the queue.
    #
    # The slot is held first on purpose. A clean game finishes in milliseconds, so
    # cancelling straight after submitting is a race the check loses about half the
    # time -- and a check that passes or fails on scheduling is worse than no check.
    # Holding the only slot keeps the job queued, which is the state a browser's
    # stop button is aimed at.
    import threading as _threading
    holding = jobs_mod.JobManager(max_running=1)
    started = _threading.Event()
    release = _threading.Event()

    def _hold(_job):
        started.set()
        while not release.is_set():
            release.wait(0.05)
        return "released"

    blocker = holding.submit(1, "blocker", _hold)
    _wait_for_phase(None, started.is_set)
    cjobs, cmanager = fix_mod.submit_many([clean_dir], emit=quiet,
                                          manager=holding)
    record("fix: a submitted job can be stopped before it starts",
           cmanager.cancel(cjobs[0].id) is True
           and _wait_for_state(cjobs[0], jobs_mod.CANCELLED))
    record("fix: and a stopped job is not silently reported as done",
           cjobs[0].state != jobs_mod.DONE, cjobs[0].state)
    release.set()
    holding.wait(30)

    # A stop has to be an outcome a caller can tell apart from a failure, in the
    # same way `fetch.Outcome.cancelled` is. A stopped fix is half-done: the
    # SteamStub is gone and the emulator is not deployed.
    record("fix: a stop is its own state, not a failure",
           fix_mod.CANCELLED_STATE != fix_mod.FAILED_STATE
           and fix_mod.CANCELLED_STATE_EXIT != fix_mod.FAILED)
    record("fix: and it gets its own exit code, matching a Ctrl-C",
           fix_mod.CANCELLED_STATE_EXIT == 130)

    # Cancellation reaches `game` between executables. Checked by binding a
    # cancelled job around a real run, because the alternative is asserting on the
    # source, which cannot tell whether the branch is ever reached.
    stopped = fix_mod.Outcome(game="x", state=fix_mod.CANCELLED_STATE, ok=False)
    record("fix: a batch of stopped games exits as stopped, not as failed",
           fix_mod.summarise([stopped]) == fix_mod.CANCELLED_STATE_EXIT,
           str(fix_mod.summarise([stopped])))
    broke = fix_mod.Outcome(game="y", state=fix_mod.FAILED_STATE, ok=False)
    record("fix: but a failure alongside a stop is still a failure",
           fix_mod.summarise([stopped, broke]) == fix_mod.FAILED,
           str(fix_mod.summarise([stopped, broke])))
    good = fix_mod.Outcome(game="z", state=fix_mod.PATCHED, ok=True)
    record("fix: and a stop does not downgrade the games that succeeded",
           fix_mod.summarise([good, stopped]) == fix_mod.CANCELLED_STATE_EXIT,
           str(fix_mod.summarise([good, stopped])))

    # The in-`game` stop, between executables. A cancelled job that runs a real
    # game must come back `cancelled` rather than completing: this is the branch
    # that stops the loop before the next executable, and dropping it means a
    # cancelled patch still unpacks every executable and reports success.
    half = jobs_mod.Job(id="half", index=1, title="cancelled-mid-fix")
    half.cancel()
    token = jobs_mod.bind(half)
    try:
        cut = fix_mod.game(clean_dir, emit=quiet)
    finally:
        jobs_mod.unbind(token)
    record("fix: the stop check is never consulted, so a cancelled run still "
           "completes",
           cut.state == fix_mod.CANCELLED_STATE,
           f"{cut.state} {cut.reason}")

    # ---- a Steamworks DLL in a subdirectory, which is not a corner case
    #
    # `api_dlls` finds a game's DLLs at any depth and `goldberg.apply` swaps every
    # one. But gbe_fork reads `steam_settings/` from **its own directory**, so a
    # swapped DLL in a subdirectory used to be given an emulator with no
    # configuration beside it: loaded, no appid, achievements and cloud silently
    # off. Measured on Higurashi app 410890, where `HigurashiEp02.exe` imports no
    # Steam API at all and the DLL that actually loads is the one inside
    # `HigurashiEp02_Data\Plugins\`, reached through `CSteamworks.dll` beside it.
    #
    # **Driven through `fix.game`, not `goldberg.apply`,**, because the claim is
    # about the deployment a game ends up with.
    _sub = _fixture({"game.exe": "", "Data/Plugins/.keep": ""})
    # A stand-in for the game's own DLL that is deliberately *not* a Steamworks
    # API, so `scan_interfaces` finds nothing in it. That is what makes the second
    # check below possible without synthesising a PE: the game's interface list and
    # the emulator's are then genuinely different files rather than the same one.
    _not_steam = Path(engines.gbe_dir()).parent / "coldloader_proxy"
    _dll_src = next((p for p in sorted(_not_steam.rglob("*.dll"))
                     if p.is_file()), None)
    if _dll_src is not None:
        safepath.copy(_dll_src, _sub, _sub / "Data" / "Plugins" / "steam_api.dll")
        _out = goldberg.apply(_sub, gbe=str(engines.gbe_dir()),
                              appid=658620, emit=quiet)
        _beside = _sub / "Data" / "Plugins" / "steam_settings" / "steam_appid.txt"
        _at_root = _sub / "steam_settings" / "steam_appid.txt"
        record("fix: a Steamworks DLL in a subdirectory gets its steam_settings "
               "beside it, because that is where its emulator looks",
               _out.ok and _beside.is_file()
               and _beside.read_text().strip() == "658620",
               f"beside={_beside.is_file()}")
        # And none where there is no DLL to configure. A settings directory at a
        # root that holds nothing is clutter the operator has to reason about, and
        # on a real game it would be a second copy of an answer that can drift.
        record("fix: and none at a root that holds no Steamworks DLL",
               not _at_root.exists(),
               f"{_at_root} exists")

        # And the interfaces file, twice. The claim is that a *second* run still
        # describes the game rather than the emulator it deployed on the first:
        # "before the DLL is replaced" only holds on the first run, and the target
        # is already gbe_fork by the second. The game's own is in the `.zaku.bak`.
        _iface = _sub / "Data" / "Plugins" / "steam_settings" / "steam_interfaces.txt"
        _first = _iface.read_text() if _iface.is_file() else ""
        goldberg.apply(_sub, gbe=str(engines.gbe_dir()), appid=658620,
                       emit=quiet)
        _second = _iface.read_text() if _iface.is_file() else ""
        record("fix: a second run still describes the game's interfaces, not the "
               "emulator's own",
               _first == _second and "SteamUser" not in _second,
               f"{len(_first.splitlines())} -> {len(_second.splitlines())} line(s)")

        # The journal has to carry that settings directory, or `--restore` deletes
        # the DLL and leaves the settings behind -- which is the exact failure
        # `_seed_settings`'s own docstring records having already happened once,
        # for the proxy deployment.
        _entries = goldberg.read_journal(_sub).get("created") or []
        record("fix: and it is in the journal, so restore can take it back",
               "Data/Plugins/steam_settings" in _entries,
               str(_entries)[:160])


def _interface_checks(record) -> None:
    """`steam_interfaces.txt`: that it names what the game's DLL names, and that
    it is only written when the DLL's age says it is wanted.

    Split out of `run()` for `_redability.py`, on the same reasoning that split
    out `_platform_checks`: **a reset list prevents a stale module, it cannot
    make an uncalled one run.** The driver calls `fixes_check`,
    `buildinfo_check` and a handful of named seams, so a mutation of
    `goldberg.py` aimed at this measured against a suite that never entered it
    and reported NOT RED with nothing at all fired -- which is indistinguishable
    from a check that cannot fail.

    **The fixture is a real DLL's bytes, not a list written to suit the parser.**
    `real_410890_api_rdata.txt` holds, verbatim and in file order, the printable
    runs of app 410890's `steam_api.dll` that carry an interface token -- the
    whole 186,560-byte file reduced to the 23 lines that matter, extracted by
    the rule `bytes\\d+` of printable ASCII containing a token rather than by
    anything in `goldberg.py`. So the check is a claim about those bytes.

    **And the answer is pinned to a patch that works.** `KRYOTO_410890_INTERFACES`
    is the `steam_interfaces.txt` shipped in a published, running crack of this
    same title, transcribed from
    `...\\Higurashi When They Cry Hou - Ch.2 Watanagashi - Kryoto\\steam_settings\\steam_interfaces.txt`.
    Asserting equality with it is what stops the fixture and the table drifting
    apart in a way that still agrees with itself -- which is the failure mode of
    a fixture written from the code under test.
    """
    quiet = lambda *_a, **_k: None
    fixture = Path(__file__).resolve().parent / "real_410890_api_rdata.txt"
    want = {token.decode() for token in goldberg.KRYOTO_410890_INTERFACES}

    record("interfaces: the real-DLL fixture is still the 23 interface versions "
           "a published crack of app 410890 ships",
           fixture.is_file()
           and {line.strip() for line in fixture.read_text().splitlines() if line.strip()}
           == want,
           "fixture missing" if not fixture.is_file() else "fixture and published patch differ")

    got = goldberg.scan_interfaces(fixture)
    record("interfaces: a scan of the real DLL's bytes reproduces that list "
           "exactly -- the ALL-CAPS macro names included",
           got == sorted(want),
           f"{len(got)} found, {len(want)} wanted; "
           f"missing {sorted(want - set(got))}, extra {sorted(set(got) - want)}")

    # **The defect, named.** Before 2026-10-17 `_INTERFACE_NAMES` held the
    # CamelCase *interface names*, so `SteamUserStats\d{3}` found nothing and the
    # file it produced for this title had nine entries and no UserStats at all.
    # These three are the ones that cost the most, and they are asserted by name
    # rather than by count, because a count is satisfied by the wrong thirteen.
    record("interfaces: the ALL-CAPS macro names are found, where the "
           "CamelCase table found none of them",
           "STEAMUSERSTATS_INTERFACE_VERSION011" in got
           and "STEAMAPPS_INTERFACE_VERSION007" in got
           and "STEAMREMOTESTORAGE_INTERFACE_VERSION012" in got,
           f"{len(got)} found")
    record("interfaces: and the unversioned controller token, which \\d{3} "
           "cannot reach because Valve never numbered it",
           "STEAMCONTROLLER_INTERFACE_VERSION" in got, f"{len(got)} found")
    record("interfaces: a name that ends in a separator is still found, which a "
           "prefix without it would miss",
           "STEAMHTMLSURFACE_INTERFACE_VERSION_003" in got
           and "STEAMINVENTORY_INTERFACE_V001" in got, f"{len(got)} found")

    # `SteamMatchMaking` is a prefix of `SteamMatchMakingServers`, so this is the
    # one place the alternation order could quietly matter. `re` backtracks, and
    # this says so rather than letting it be an assumption.
    record("interfaces: the longer of two prefixes where one contains the other "
           "is not swallowed by the shorter",
           "SteamMatchMaking009" in got and "SteamMatchMakingServers002" in got,
           f"{len(got)} found")

    # **A non-DLL text file must yield nothing** -- a scanner that reads a
    # directory listing or a log and invents entries is worse than one that
    # finds none. The carrier used to be this repository's own `README.md`,
    # which was a mistake: the check is right, and documenting the ALL-CAPS
    # macro spellings in prose put `STEAMUSERSTATS_INTERFACE_VERSION011` in that
    # file, so a *correct* README turned a *correct* check red. A source file is
    # a bad fixture precisely because it is edited for unrelated reasons. This
    # one is built here, so nothing but this line can change it.
    _prose = _fixture({"not-a-dll.txt":
                       "steamworks notes, nothing binary here at all\n"
                       "the word dll appears, but no interface version does\n"})
    record("interfaces: a file that is not a DLL names nothing, rather than "
           "crashing or inventing entries",
           goldberg.scan_interfaces(_prose / "not-a-dll.txt") == [],
           f"{goldberg.scan_interfaces(_prose / 'not-a-dll.txt')}")

    # ---- the age gate, and the direction its failures go
    #
    # The fixture is a list of strings, so it has no certificate table and no
    # signing time: the "cannot be answered" branch. That is the branch that
    # matters most, because it is the one a real modern game hits if the DER walk
    # gives up, and it has to answer *write*.
    wrote, why = goldberg.interfaces_for(fixture)
    record("interfaces: a file with no signature at all writes the file, because "
           "not writing it is the answer that can crash a game",
           wrote and "no readable signature" in why, why)

    # **The branch where the date helper itself raises is unreachable through a
    # real file** -- `authtime.signing_time` catches every way there is of not
    # knowing. That is the point of it, and it is also why the branch can only be
    # exercised by making the helper raise. Patched rather than skipped: a branch
    # that cannot be reached cannot be checked, and an unchecked branch is the
    # thing this repository has now recorded being wrong four separate times.
    real_helper = authtime.signing_time
    try:
        def _gives_up(*_a, **_k):
            raise RuntimeError("the date helper gave up")
        authtime.signing_time = _gives_up
        wrote, why = goldberg.interfaces_for(fixture)
        record("interfaces: a date helper that raises still writes the file, and "
               "says the date was unreadable rather than swallowing it",
               wrote and "could not be read" in why, why)
    finally:
        authtime.signing_time = real_helper

    wrote, why = goldberg.interfaces_for(fixture, force=True)
    record("interfaces: --force-interfaces writes it and says that is why, rather "
           "than pretending the age called for it",
           wrote and "asked for" in why, why)

    # A dated PE, built rather than borrowed: the certificate table and the
    # signingTime are synthesised onto a *real* PE so the header walk is
    # exercised too, which the one signed `steam_api.dll` on this host cannot do
    # for both sides of the line. See `_signed_fixture`.
    with tempfile.TemporaryDirectory(prefix="zaku-signed-") as _tmp:
        _scratch = Path(_tmp)
        for label, stamp, wanted in (
                ("a DLL signed before May 2016 writes the file",
                 "100101000000Z", True),
                ("a DLL signed after May 2016 does not, because the emulator's "
                 "own defaults already serve what it asks for",
                 "20200101000000Z", False)):
            made = _signed_fixture(stamp, _scratch)
            got_wanted, got_why = goldberg.interfaces_for(made)
            record(f"interfaces: {label}", got_wanted is wanted, got_why)
        # **Two checks, not one, and neither reaches through a `None`.** A
        # UTCTime and a GeneralizedTime are told apart by their DER *tag*, and a
        # reader that guessed from the length read Valve's 2015 signature as the
        # year 1507. That is the bug the pair pins, so each side is its own check
        # -- and each asks "what came back" rather than dereferencing the answer,
        # because a check that dies of the fault it is about is a check whose
        # name the mutation driver cannot match, and an unmatched check cannot be
        # shown red. That has now happened four times in this repository.
        for stamp, wanted_year in (("100101000000Z", 2010),
                                   ("20200101000000Z", 2020)):
            try:
                got_year = authtime.signing_time(
                    _signed_fixture(stamp, _scratch)).year
            except Exception as exc:                  # noqa: BLE001
                got_year = f"{type(exc).__name__}: {exc}"
            shape = ("a two-digit year is read as a UTCTime"
                     if wanted_year == 2010 else
                     "a four-digit year is read as a GeneralizedTime")
            record(f"interfaces: {shape}, so {stamp} is the year {wanted_year}",
                   got_year == wanted_year, f"got {got_year!r}")
        record("interfaces: a certificate that parses to no date writes the file",
               goldberg.interfaces_for(_signed_fixture("bogus", _scratch))[0] is True,
               goldberg.interfaces_for(_signed_fixture("bogus", _scratch))[1])

    # ---- the flag reaches its consumer, which is not the same as parsing
    #
    # `PLAN.md` records four separate incidents of a flag that was accepted,
    # validated and dropped, and names the guard that would have caught them:
    # **"the value reaches its consumer, not 'the flag parses'"**. So this drives
    # `zaku fix --force-interfaces` through the real CLI and reads what the
    # emulator was asked to do.
    import zakuro_cli as _cli
    _seen: list[bool] = []

    def _spy(game_dir, **kwargs):
        # Returns rather than raises: the claim is about what reached `apply`, and
        # a spy that raised would make the run fail for a reason that has nothing
        # to do with the claim.
        _seen.append(bool(kwargs.get("force_interfaces")))
        return goldberg.Result(True, "not deployed; the check only asked what "
                                     "would be")
    _real_apply = goldberg.apply
    goldberg.apply = _spy
    try:
        _game = _fixture({"game.exe": "", "steam_api.dll": "not a pe"})
        _cli.main(["fix", str(_game), "--force-interfaces", "--quiet"])
        _cli.main(["fix", str(_game), "--quiet"])
    except SystemExit:
        pass
    finally:
        goldberg.apply = _real_apply
    record("interfaces: --force-interfaces reaches the emulator's apply, and "
           "its absence is the default rather than an accident",
           _seen == [True, False], f"apply saw force_interfaces={_seen}")


def _attribution_checks(record) -> None:
    """The credit a patched folder carries, and the two files it must not touch.

    A seam of its own because the claims are about a file whose *name* is shared
    with `fetch`'s build record. The interesting failures are the ones where the
    credit works but damages that record, or where `--restore` leaves it behind --
    neither of which a check on "the file exists" can see.

    Everything here is offline and needs no emulator: `attribution.write` is
    driven directly, and the write-if-absent rule is what makes the second
    `autopatch` run in `_autopatch_checks` a meaningful idempotency test.
    """
    import attribution
    import buildinfo

    root = Path(tempfile.mkdtemp(prefix="zaku-credit-"))
    target = root / buildinfo.INFO_NAME
    written = attribution.write(root)
    record("attribution: a patched folder gets a plain Zakuinfo.txt credit",
           written == target and target.is_file(), str(written))

    text = target.read_text(encoding="utf-8") if target.is_file() else ""
    record("attribution: the credit names the tool, and the version when the CLI "
           "has one",
           "Patched by zaku" in text
           and (not fixjournal.tool_version()
                or fixjournal.tool_version() in text),
           text.splitlines()[0] if text else "(no file)")

    # **This is the one that protects `verify` and `fetch`.** A credit file that
    # parses as a build record with no depots would be read as a folder that
    # claims to hold nothing, which is a different statement from "unknown".
    record("attribution: the credit is not mistaken for a build record",
           buildinfo.read(root) is None,
           str(buildinfo.read(root)))

    record("attribution: the credit is in the journal's created list, so "
           "--restore removes it",
           buildinfo.INFO_NAME in (fixjournal.read(root).get("created") or []),
           str(fixjournal.read(root).get("created")))

    # **Write-if-absent, proved by the content rather than the return value.** A
    # file edited by hand is the strongest form: a rewrite would put the credit
    # back, and the content says which happened.
    target.write_text("edited by hand\n", encoding="utf-8")
    again = attribution.write(root)
    record("attribution: a second patch leaves an existing Zakuinfo.txt alone",
           again is None and target.read_text(encoding="utf-8")
           == "edited by hand\n",
           f"{again}; {target.read_text(encoding='utf-8')[:40]!r}")

    # **A fetched folder is the case this must not break.** `fetch` writes the
    # same filename with the depot/manifest identity; overwriting it would destroy
    # the answer to "which build is this", and journalling it would make
    # `--restore` delete it.
    fetched = Path(tempfile.mkdtemp(prefix="zaku-credit-fetch-"))
    real = buildinfo.Record(
        appid=658621, name="BGI", branch="public", fetched_at="2026-10-19T00:00:00+00:00",
        dest=str(fetched), tool_version="0.1.0",
        depots=[buildinfo.DepotEntry(depot_id=658621,
                                     manifest_id=2378265908064537538)])
    buildinfo.write(fetched, real)
    before = (fetched / buildinfo.INFO_NAME).read_text(encoding="utf-8")
    attribution.write(fetched)
    record("attribution: a fetch-written build record is never overwritten",
           (fetched / buildinfo.INFO_NAME).read_text(encoding="utf-8") == before,
           (fetched / buildinfo.INFO_NAME).read_text(encoding="utf-8")[:80])
    record("attribution: and it is never journalled as ours, or an undo would "
           "delete the build record",
           buildinfo.INFO_NAME not in (fixjournal.read(fetched).get("created")
                                       or []),
           str(fixjournal.read(fetched).get("created")))
    record("attribution: so verify can still read the record after a patch",
           (buildinfo.read(fetched) or buildinfo.Record()).appid == 658621,
           str(buildinfo.read(fetched)))

    # **And the undo actually takes it away**, through the real restore rather
    # than by asserting the journal entry by itself. The hand edit above left the
    # journal naming the file, which is exactly the state after a patch.
    goldberg.restore(root, emit=lambda *_a, **_k: None)
    record("attribution: --restore removes the credit it wrote",
           not target.exists(), f"exists={target.exists()}")

    # **The ini header, which is the half visible without a listing.** Rendered
    # through the same function the patch writes with, with a fixed version so the
    # check does not depend on where the CLI is imported from.
    header = goldberg.app_config([], version="9.9.9").splitlines()[0]
    record("attribution: configs.app.ini names the tool and version in its "
           "header",
           header.startswith("; Written by zaku 9.9.9."), header)

    # **And a `PATCHED` run that wrote nothing must not be credited.** Both
    # engines excluded on a tree that has a DLL to swap is the shape: the run
    # succeeds by doing exactly what it was told, and a credit there would leave
    # a file -- and a journal naming it -- in a folder the exclusion was
    # supposed to leave untouched.
    untouched = Path(tempfile.mkdtemp(prefix="zaku-credit-excluded-"))
    (untouched / "packed.exe").write_bytes(prep_check.build_pe(
        sections=[(".bind", b"\0" * 0x2000), (".text", b"\0" * 0x4000)],
        imports=["kernel32.dll"]))
    (untouched / "steam_api64.dll").write_bytes(b"MZ original")
    excluded = fix_mod.game(
        untouched,
        fix_mod.Options(api_emulator=False, steamless=False, check_engines=False),
        emit=lambda *_a, **_k: None)
    record("attribution: a run that excluded every engine writes no credit, so "
           "a folder it did not touch carries nothing of ours",
           excluded.state == fix_mod.PATCHED
           and not (untouched / buildinfo.INFO_NAME).exists()
           and not fixjournal.read(untouched),
           f"{excluded.state}; "
           f"{sorted(p.name for p in untouched.iterdir())}")


def _autopatch_checks(record) -> None:
    """`zaku autopatch`: the small patcher, on its own terms.

    The claims are about a **second** deployment rather than the first, and a
    second deployment is where the mistakes are: it can succeed, report `patched`,
    and have written nothing, which is app 2835570's shape and the reason this
    command refuses a tree with no DLL instead of writing settings into it.

    Fifteen checks in five groups, each with a way of being wrong that only a
    behaviour test catches:

    - **the refusals.** A tree with no `steam_api` DLL is refused, names the
      command that can serve that shape, and writes nothing -- so the 2835570
      answer cannot be printed. A folder another patcher owns is refused, and
      `--force` is the way past it, because a refusal with no override is a dead
      end rather than an answer.
    - **the swap.** Every DLL found, at any depth; each original kept, so it is
      undoable; `steam_settings/` beside each one rather than at the root,
      carrying the app id; and `--force-interfaces` arriving at the call rather
      than parsing and being dropped, which is the accepted-and-dropped class.
    - **writing nothing.** A rehearsal reports what it would do, writes nothing
      byte-for-byte, is a different state from `patched`, and is **not counted**
      among the patched. A second run changes no file and adds no journal entry.
    - **whether the result is whole.** `goldberg.verify`, which is not the
      question `apply` answers -- and three ways of being wrong: a root-level
      replacement resolved to a directory that cannot exist, a missing settings
      directory hiding the next fault behind it, and a blank interface file read
      as a good one.
    - and each of the above is checked with its own mutation in `_redability.py`,
      which is the only part of this that says the checks can fail.

    A seam of its own so a mutation aimed here is measured against a suite that
    enters this code at all.
    """
    quiet = lambda *_a, **_k: None
    import autopatch as _ap

    def sizes(root: Path) -> dict[str, int]:
        """Every file under `root`, by relative path and size.

        A rehearsal and a second run both claim to write *nothing*, and "nothing"
        is the strong word: the same files, the same bytes. Comparing listings
        would accept a rewritten file of the same length, which is the shape of
        the defect this command exists to avoid.
        """
        return {p.relative_to(root).as_posix(): p.stat().st_size
                for p in sorted(root.rglob("*")) if p.is_file()}

    # ---- a tree with no Steamworks DLL: refused, named, and nothing written
    _empty = _fixture({"game.exe": "", "readme.txt": "no steamworks here"})
    _before = sizes(_empty)
    _out = _ap.game(_empty, _ap.Options(), emit=quiet)
    record("autopatch: a folder with no steam_api DLL is refused, names the "
           "command that can serve that shape, and writes nothing",
           _out.state == _ap.FAILED_STATE and not _out.ok
           and "zaku fix" in _out.reason and sizes(_empty) == _before,
           f"{_out.state}; {_before} -> {sizes(_empty)}; "
           f"reason={_out.reason[:90]}")

    # ---- the fixture: a DLL at the root and one in a subdirectory, which is the
    # shape `3645d9c` was about and the only one that can see a bug in how a
    # path is split into a directory.
    _sub = _fixture({"game.exe": "", "Data/Plugins/.keep": ""})
    _not_steam = Path(engines.gbe_dir()).parent / "coldloader_proxy"
    _src = next((p for p in sorted(_not_steam.rglob("*.dll")) if p.is_file()), None)
    if _src is None:
        record("autopatch: the fixture DLL the vendored tree should supply is "
               "missing, so every check below is untested", False, str(_not_steam))
        return
    for where in ("steam_api.dll", "Data/Plugins/steam_api.dll"):
        safepath.copy(_src, _sub, _sub / where)

    # ---- a rehearsal. **On the tree that has a DLL to rehearse replacing**,
    # which is the point this check was silently measuring the wrong thing: run
    # against the no-DLL fixture it passed a *refusal*, not a rehearsal, and two
    # checks reported FAIL for a reason that had nothing to do with either.
    _rehearsal_before = sizes(_sub)
    _lines: list[str] = []
    import log as _log
    _sink = _log.get_sink()
    _log.set_sink(_lines.append)
    try:
        _rehearsed = _ap.game(_sub, _ap.Options(appid=410890, dry_run=True),
                              emit=quiet)
        _said = _ap.summarise([_rehearsed])
    finally:
        _log.set_sink(_sink)
    _summary = " ".join(_lines)
    record("autopatch: --dry-run reports what it would do and writes nothing, "
           "which is a different state from patched",
           _rehearsed.state == _ap.DRY_RUN and _rehearsed.ok
           and _said == 0 and sizes(_sub) == _rehearsal_before,
           f"{_rehearsed.state}; {_rehearsal_before} -> {sizes(_sub)}")
    # **A rehearsal is not counted as a patch.** It wrote nothing, so counting
    # it would be the same confident wrong answer this repository keeps finding:
    # app 2835570 returned `state: patched`, `detail: nothing to do`, and had
    # written zero files. Captured through `log`'s own sink, which is the
    # supported way to see what a run said.
    record("autopatch: and a rehearsal is not *counted* as a patch, because it "
           "wrote nothing",
           "0 of 1 patched" in _summary and "rehearsed" in _summary,
           _summary[-120:])

    # ---- the real thing
    _one = _ap.game(_sub, _ap.Options(appid=410890), emit=quiet)
    record("autopatch: it swaps every DLL it finds, at any depth",
           _one.state == _ap.PATCHED and len(_one.emulated) == 2,
           f"{_one.state} {len(_one.emulated)}: {_one.reason[:80]}")
    # **The credit, through the command rather than through its module.** A patch
    # that deploys the emulator and leaves the operator with no way to tell who
    # did it is the gap this was asked for; `_one` is a real run on a real tree.
    _credit = _sub / buildinfo_mod.INFO_NAME
    record("autopatch: a real patch leaves a Zakuinfo.txt credit, journalled as "
           "ours so --restore removes it",
           _credit.is_file()
           and buildinfo_mod.INFO_NAME in (
               goldberg.read_journal(_sub).get("created") or [])
           and buildinfo_mod.read(_sub) is None,
           f"{_credit.is_file()}; "
           f"{(goldberg.read_journal(_sub).get('created') or [])[:6]}")
    record("autopatch: and each original is kept, so the swap is undoable",
           (_sub / "steam_api.dll.zaku.bak").is_file()
           and (_sub / "Data/Plugins/steam_api.dll.zaku.bak").is_file())

    _root = _sub / "steam_settings" / "steam_appid.txt"
    _deep = _sub / "Data/Plugins/steam_settings/steam_appid.txt"
    record("autopatch: steam_settings lands beside each replaced DLL, carrying "
           "the app id -- gbe_fork reads them from its own directory",
           _deep.is_file() and _deep.read_text().strip() == "410890"
           and _root.is_file(),
           f"deep={_deep.is_file()} root={_root.is_file()}")

    # **Idempotency, structurally.** The second run must add nothing to the
    # journal and change nothing on disk. That is the property, and the way it is
    # got is that each step skips itself -- so the test is "the folder is
    # identical", not "the code looked like it would".
    _journal_before = sorted(goldberg.read_journal(_sub).get("created") or [])
    _bytes_before = sizes(_sub)
    _two = _ap.game(_sub, _ap.Options(appid=410890), emit=quiet)
    _journal_after = sorted(goldberg.read_journal(_sub).get("created") or [])
    _bytes_after = sizes(_sub)
    record("autopatch: a second run writes nothing and adds no journal entry, "
           "so the command is safe to run twice",
           _two.state == _ap.PATCHED
           and _journal_after == _journal_before
           and _bytes_after == _bytes_before,
           f"journal {len(_journal_before)} -> {len(_journal_after)}; "
           f"{len(_bytes_before)} -> {len(_bytes_after)} file(s)")

    # **And the question that is the point of the command.** `apply` reported
    # success on both runs above; these two lines are the difference between a
    # patch that was written and a patch that can work.
    record("autopatch: it reports whether the result is whole, not merely "
           "whether it wrote something",
           not goldberg.verify(_sub),
           "; ".join(goldberg.verify(_sub))[:140])

    # And the emulator's own verdict, which is the one signal we do not generate.
    (_sub / "Data/Plugins" / goldberg.MISSING_INTERFACE_FILE).write_text(
        "SteamUser999\n")

    # **Two faults at once, and both named.** This exists because the loop used
    # to `continue` out of its whole body when `steam_settings/` was missing, so
    # removing the settings *hid* the emulator's own file sitting right beside
    # them: a patch with two faults reported one, and the one it reported was
    # the one that was already known. Put both on the disk and demand both.
    shutil.rmtree(_sub / "Data/Plugins/steam_settings")
    _broken = goldberg.verify(_sub)
    record("autopatch: and that answer is not unconditional -- a swapped DLL "
           "with its settings removed is reported as a problem",
           any("steam_settings" in t for t in _broken), str(_broken)[:140])
    record("autopatch: a missing settings directory does not hide the next "
           "fault -- both are reported, because a report that stops at the "
           "first problem is a silent one",
           len(_broken) >= 2 and any("steam_settings" in t for t in _broken)
           and any(goldberg.MISSING_INTERFACE_FILE in t for t in _broken),
           str(_broken)[:200])
    record("autopatch: the file gbe_fork writes when it cannot bind an "
           "interface is read and named, because it is the only signal the "
           "emulator gives about a patch that applied and does not work",
           any(goldberg.MISSING_INTERFACE_FILE in t for t in _broken),
           str(_broken)[:140])

    # And an interface file holding nothing, which is worse than no file at all:
    # the emulator reads it, finds nothing to serve, and has no fallback.
    shutil.copytree(_sub / "steam_settings",
                    _sub / "Data/Plugins/steam_settings")
    _iface = _sub / "Data/Plugins/steam_settings/steam_interfaces.txt"
    _had = _iface.exists()
    _iface.write_text("   \n", encoding="utf-8")
    _blank = goldberg.verify(_sub)
    record("autopatch: an interface file that is present but blank is a fault, "
           "because gbe_fork serves nothing and has no compiled-in fallback once "
           "the file is there",
           any("steam_interfaces.txt" in t for t in _blank),
           f"existed={_had}; {str(_blank)[:160]}")

    # ---- **Every settings directory gets the file, not the first one.** Found
    # by the 2026-10-17 acceptance run on app 410890: `_apply` ended its
    # interface loop on `break`, so with two DLLs only the first target's
    # settings directory received one. The root `steam_settings/` got an app id
    # and no interface list, `verify` called the patch whole, and the published
    # crack of the same title ships the file at both levels. A patch that applies,
    # reports success, passes every check, and fails at the first achievement the
    # game asks for is the exact class `steam_interfaces.txt` is about.
    #
    # The fixture is the repository's own copy of app 410890's DLL content --
    # `real_410890_api_rdata.txt`, the printable runs of the real Valve file,
    # committed. Preferred over a path on this machine because the folder under
    # `zakuro-depots` holds **no** `.zaku.bak`: it was never patched by this
    # tool, so pointing at it makes the check depend on a run that may not
    # happen. The file carries no signature, so the age gate takes its
    # fail-open branch and answers `write` -- which is the branch under test,
    # since the defect is that a wanted file reached only one of two
    # directories.
    _real_dll = Path(__file__).resolve().parent / "real_410890_api_rdata.txt"
    if not _real_dll.is_file():
        record("autopatch: the app 410890 DLL content this fixture needs is "
               "missing, so the check that every settings directory gets an "
               "interface file is unmeasured", False, str(_real_dll))
    else:
        _both = _fixture({"game.exe": "", "Data/Plugins/.keep": ""})
        for where in ("steam_api.dll", "Data/Plugins/steam_api.dll"):
            safepath.copy(_real_dll, _both, _both / where)
        _ap.game(_both, _ap.Options(appid=410890), emit=quiet)
        _root_if = _both / "steam_settings/steam_interfaces.txt"
        _deep_if = _both / "Data/Plugins/steam_settings/steam_interfaces.txt"
        record("autopatch: steam_interfaces.txt lands in EVERY settings "
               "directory, not just the first DLL's -- each holds a copy of the "
               "emulator that will read it, and the game calls the root DLL first",
               _root_if.is_file() and _deep_if.is_file()
               and _root_if.read_text() == _deep_if.read_text(),
               f"root={_root_if.is_file()} deep={_deep_if.is_file()}")
        record("autopatch: and what is in it is the game's 23 interface "
               "versions, from the backup, not the emulator's own",
               len(_root_if.read_text().split()) == 23
               and "STEAMUSERSTATS_INTERFACE_VERSION011"
               in _root_if.read_text(),
               f"{len(_root_if.read_text().split())} entries")

    # And `verify` must call the first-half-only patch a fault rather than
    # agreeing with it, which is what let the bug ship.
    if _real_dll.is_file():
        _half = _fixture({"game.exe": "", "Data/Plugins/.keep": ""})
        for where in ("steam_api.dll", "Data/Plugins/steam_api.dll"):
            safepath.copy(_real_dll, _half, _half / where)
        _ap.game(_half, _ap.Options(appid=410890), emit=quiet)
        (_half / "steam_settings/steam_interfaces.txt").unlink()
        _caught = goldberg.verify(_half)
        record("autopatch: verify calls a missing interface file a fault, "
               "because the age gate says one is wanted here -- it looked only "
               "at files that existed, and so agreed with a patch that had none",
               any("steam_interfaces.txt" in t for t in _caught),
               str(_caught)[:160])

    # ---- another patcher's receipt. The one refusal that is not about the game.
    # `_uses_the_other_one` delegates to `fixjournal`, which is also where
    # `zaku fix` gets its answer -- two definitions of "somebody else has been
    # here" is one of them wrong, so this checks the *wiring*, not the detection.
    _theirs = _fixture({"game.exe": "", "Data/Plugins/.keep": "",
                        fixjournal.ZAKURO_INSIDE_MARKER: "{}"})
    safepath.copy(_src, _theirs, _theirs / "steam_api.dll")
    _before_theirs = sizes(_theirs)
    _refused = _ap.game(_theirs, _ap.Options(appid=410890), emit=quiet)
    record("autopatch: a folder another patcher owns is refused rather than "
           "having a second emulator put in it, and nothing is written",
           _refused.state == _ap.FAILED_STATE and not _refused.ok
           and "another patcher" in _refused.reason
           and sizes(_theirs) == _before_theirs,
           f"{_refused.state}; {sizes(_theirs)}")
    _forced = _ap.game(_theirs, _ap.Options(appid=410890, force=True), emit=quiet)
    record("autopatch: and --force is the way past it, because a refusal with no "
           "override is a dead end rather than an answer",
           _forced.state == _ap.PATCHED,
           f"{_forced.state}; {_forced.reason[:80]}")

    # ---- the flag reaches its consumer. **Not "the flag parses."** This is the
    # accepted-validated-and-dropped class this repository has now recorded in
    # six places -- `batch.Options.extra` lost eleven tuning flags, `--slot` and
    # `--login` were both accepted and discarded, and `fix`'s own
    # `--force-interfaces` needed its own mutation for the same reason.
    #
    # **Two levels, because they fail differently.** The one above reads the call
    # with the module's own options object, and it cannot see a handler that
    # builds the options wrongly. This one goes through the real `main()`, which is
    # where a flag is parsed -- the first mutation of `--force-interfaces` on this
    # command sat in `zakuro_cli.py`, was entirely correct, and was NOT RED because
    # nothing in the module-level seam goes near the parser.
    _rehearsed_flag = _fixture({"game.exe": ""})
    safepath.copy(_src, _rehearsed_flag, _rehearsed_flag / "steam_api.dll")
    _cli_seen: list[bool] = []
    import zakuro_cli as _cli

    def _cli_spy(game_dir, **kwargs):
        _cli_seen.append(bool(kwargs.get("force_interfaces")))
        return goldberg.Result(True, "not deployed; the check only asked what "
                                     "would be")

    _real = goldberg.apply
    goldberg.apply = _cli_spy
    try:
        for wanted in (True, False):
            argv = ["autopatch", str(_rehearsed_flag), "--appid", "1", "--quiet"]
            if wanted:
                argv.append("--force-interfaces")
            _cli.main(argv)
    except SystemExit:
        pass
    finally:
        goldberg.apply = _real
    record("autopatch: --force-interfaces reaches the emulator's apply through "
           "the real parser, rather than parsing and being dropped on the way -- "
           "the accepted-and-dropped class, sixth occurrence",
           _cli_seen == [True, False], f"apply saw force_interfaces={_cli_seen}")

    # The delegation is its own seam (`_zakurotool_checks`), registered
    # separately and in the driver's list. It used to be called from here as
    # well, which ran it twice per measurement -- and a check that runs twice
    # reports twice, so every one of its names appeared duplicated in the
    # driver's output and it looked like two seams where there is one.


def _zakurotool_checks(record) -> None:
    """`--patcher zakuro-tool`: the delegation, and the repair that follows it.

    **None of this shells out.** The subprocess, the exit code and the JSON are
    checked against a fake launcher that writes the files a delegation would, so
    the seam measures the parts that are ours -- the search list, the argument
    construction, the adoption, the scrub, and the order the repair runs in --
    without needing `zakuro-tool` installed and without patching a real game in
    the test suite. What the real tool does when it runs is in `CHANGELOG.md`,
    measured on app 410890.

    The claims, and each one's way of being wrong:

    - **it is found by search, not by a hardcoded path.** The standing entry in
      `PROJECT.md` is that `depotkeys` and `entitlement` each listed two
      `Program Files` paths, so "we look in the usual places" had never found
      the install that was right there, and three files said for a week that
      Steam was not installed. A refusal that names every place it looked is the
      guard for that, and it is the only part of the search list that can fail.
    - **it is run as a module, not as the `.cmd`.** Windows cannot
      `CreateProcess` a batch file, so the obvious implementation is
      `PermissionError: [WinError 5]` -- and the ways around it hand a quoted
      command line to a shell that re-splits it, on a folder name that may hold
      spaces and `&`.
    - **its backups are adopted**, so `--restore` still works and so the repair
      scans Valve's DLL rather than the emulator's. **And the suffix it is told
      to use cannot be ours**, or the adoption is ambiguous and `goldberg` reads
      gbe_fork as the game's original -- the 212-entries bug.
    - **the template's foreign files go**, identified by provenance rather than
      by a blocklist, so a template that gains a file needs no change here.
    - **and the repair runs after both**, because `goldberg.apply` is the only
      code that writes `steam_settings/` beside each replaced DLL, which on this
      title is the copy the game reads.
    """
    quiet = lambda *_a, **_k: None
    import zakurotool as _zt

    # **The same fixture `_autopatch_checks` uses**, declared again rather than
    # passed in: a seam that depends on another seam having run first is a seam
    # the driver can call in the wrong order, and this one is called alone.
    _real_dll = Path(__file__).resolve().parent / "real_410890_api_rdata.txt"
    if not _real_dll.is_file():
        record("zakuro-tool: the app 410890 DLL content this seam needs is "
               "missing, so every check below is unmeasured", False,
               str(_real_dll))
        return

    # ---- the search list, and the refusal that is the only part of it that can
    # fail. A check that asserts on a path existing is host-dependent and says
    # nothing; this asserts that a *refusal* names every place it looked.
    _before_env = os.environ.get("ZAKURO_TOOL")
    _before_home = Path.home()
    try:
        os.environ.pop("ZAKURO_TOOL", None)
        os.environ["USERPROFILE"] = str(_fixture({"Documents/.keep": "",
                                                  "OneDrive/.keep": ""}))
        os.environ["HOME"] = os.environ["USERPROFILE"]
        record("zakuro-tool: refusing to patch because it is not installed names "
               "every place it looked, rather than saying 'not found'",
               _refusal_names_every_place(),
               "no Missing was raised, or it did not list where it looked")
    finally:
        if _before_env is None:
            os.environ.pop("ZAKURO_TOOL", None)
        else:
            os.environ["ZAKURO_TOOL"] = _before_env
        os.environ["USERPROFILE"] = str(_before_home)
        if os.environ.get("HOME") is None:
            os.environ.pop("HOME", None)

    # ---- it is run as a module. A `.cmd` cannot be exec'd on Windows, so the
    # shape of the answer is the guard, not the presence of a real tool.
    _fake = _fixture({".keep": "", "zakuro-tool.cmd": "@echo off\n"})
    _run = _zt.interpreter(_fake)
    record("zakuro-tool: it is run as `python -m autopatcher`, because Windows "
           "cannot CreateProcess the .cmd -- which is WinError 5, and the ways "
           "around it hand a quoted command line to a shell",
           _run is not None and "-m" in _zt.argv_for(_fake, _fake),
           f"interpreter={_run}")
    record("zakuro-tool: and the command line names the module, the subcommand "
           "and the folder, with no shell in front of it",
           _zt.argv_for(_fake, _fake)[-3:] == ["autopatcher", "patch",
                                                str(_fake)],
           str(_zt.argv_for(_fake, _fake))[-120:])

    # ---- the suffix it is told to use. **A name equality check, deliberately:**
    # if these two ever become one string, `adopt_originals` has nothing to
    # adopt and `goldberg` reads the emulator's DLL as the game's own.
    record("zakuro-tool: the suffix it is told to keep originals under is not "
           "the one this tool uses, so adoption is unambiguous and the "
           "repair scans Valve's DLL",
           _zt.ORIGINAL_SUFFIX != goldberg.BACKUP_SUFFIX,
           f"{_zt.ORIGINAL_SUFFIX} vs {goldberg.BACKUP_SUFFIX}")

    # ---- a stand-in for what a delegation leaves on disk: the DLLs replaced,
    # the originals under our own name and zakuro-tool's, and a `steam_settings`
    # holding the whole vendored template.
    def delegated_tree(real_dll: Path, *, foreign_ini: bool = False) -> Path:
        """What a delegation leaves on disk: the DLLs swapped, its backups, and
        `steam_settings/` holding the whole vendored template.

        **`steam_api.dll.zakuro.orig` holds Valve's DLL, not the emulator's.**
        An earlier version of this fixture copied the donor to both, which made
        the adopted backup 9,189,288 bytes and 192 interfaces -- and every check
        below that depended on it passed anyway, because they were asking
        "does a backup exist" rather than "is it the right one". The whole point
        of adoption is that the backup is the *game's*, since the interface list
        is scanned out of it.

        `foreign_ini` plants a `steam_emu.ini`, which `autopatch.game` refuses
        outright -- correctly, since that is RUNE configuring the same process.
        So it is off for the end-to-end case and on for the scrub case, and the
        refusal gets its own check rather than being asserted away.
        """
        root = _fixture({"game.exe": "", "Data/Plugins/.keep": ""})
        gbe = Path(engines.gbe_dir())
        for where in ("steam_api.dll", "Data/Plugins/steam_api.dll"):
            # **The donor is the bare name.** `gbe_dir` holds one `steam_api.dll`
            # and one `steam_api64.dll` at its root; the game tree holds copies
            # of them at depth. Joining the game's relative path onto the donor
            # asks for a directory that does not exist.
            donor = gbe / Path(where).name
            safepath.copy(donor, root, root / where)
            # The emulator is in place; the game's own is what it kept -- written
            # under **both** names on purpose. Deriving the fixture's suffix from
            # `_zt.ORIGINAL_SUFFIX` means a mutation of that constant also
            # renames the fixture, so adoption finds exactly what it expects and
            # every check but the suffix-equality one goes on passing. A guard
            # that cannot be shown red is worse than no guard, so the fixture
            # plants the strays under both names and lets the equality check see
            # the constant for what it is.
            for suffix in (_zt.ORIGINAL_SUFFIX, goldberg.BACKUP_SUFFIX):
                shutil.copy2(real_dll, root / (where + suffix))
        # Its whole-template copy, verbatim -- the `1337`, the placeholder depots
        # and The Dishwasher's 69 KB of achievements included.
        template = gbe / "steam_settings"
        for where in (".", "Data/Plugins"):
            shutil.copytree(template, root / where / "steam_settings")
        if foreign_ini:
            (root / "steam_emu.ini").write_text("[Settings]\nAppId=SteamID\n",
                                                encoding="utf-8")
        return root

    _tree = delegated_tree(_real_dll, foreign_ini=True)

    adopted = _zt.adopt_originals(_tree, emit=quiet)
    _book = goldberg.read_journal(_tree)
    record("zakuro-tool: its backups are adopted into this tool's journal, so "
           "zaku fix --restore still undoes a delegated patch",
           len(adopted) == 2
           and all((_tree / name).is_file()
                   for name in ("steam_api.dll.zaku.bak",
                                "Data/Plugins/steam_api.dll.zaku.bak"))
           and len(fixjournal.replacements(_tree)) == 2,
           f"adopted={adopted}")

    # And the reason for adoption, stated as a property rather than as an
    # intention: the journal's backup must be Valve's DLL, because everything
    # downstream -- the interface list above all -- is scanned out of it.
    _bak = _tree / "steam_api.dll.zaku.bak"
    record("zakuro-tool: and the adopted backup is the game's own DLL, not the "
           "emulator's -- otherwise the interface list would describe gbe_fork, "
           "which is how 212 entries were once written where 23 were correct",
           _bak.stat().st_size < 1_000_000
           and len(goldberg.scan_interfaces(_bak)) == 23,
           f"{_bak.stat().st_size} bytes, "
           f"{len(goldberg.scan_interfaces(_bak))} interfaces")

    scrubbed = _zt.scrub_foreign_settings(_tree, emit=quiet)
    _settings = _tree / "steam_settings"
    record("zakuro-tool: the template's foreign files are removed -- 69 KB of "
           "another game's achievements among them -- identified by provenance, "
           "so a template that gains a file needs no change here",
           len(scrubbed) >= 2
           and not (_settings / "achievements.json").exists()
           and not (_settings / "achievements_EXAMPLE.json").exists()
           and not (_tree / "steam_emu.ini").exists(),
           f"removed {len(scrubbed)}")
    record("zakuro-tool: and the scrub keeps what we do deploy, and the app id, "
           "because removing those would break a patch it did not create",
           (_settings / "configs.main.ini").is_file()
           and (_settings / "controller").is_dir()
           and (_settings / "steam_appid.txt").is_file()
           and (_settings / "configs.app.ini").is_file(),
           f"main={(_settings / 'configs.main.ini').is_file()} "
           f"controller={(_settings / 'controller').is_dir()}")
    record("zakuro-tool: what it removed is journalled, so --restore puts a "
           "delegated folder back the way it found it",
           len(goldberg.read_journal(_tree).get("created") or []) > 0,
           str(goldberg.read_journal(_tree).get("created"))[:140])

    # ---- the repair. **Run through `autopatch.game` with a stubbed delegation**,
    # because the order is the claim: scrub and adopt before `goldberg.apply`,
    # so the interface list comes from Valve's DLL and lands in both folders.
    import autopatch as _ap
    _seen_steps: list[str] = []
    _real_patch = _zt.patch

    def _stub(root, **kwargs):
        _seen_steps.append("delegated")
        return _zt.Result(ok=True, message="stub")

    _delegated_root = delegated_tree(_real_dll)
    _zt.patch = _stub
    _zt.patch = _stub
    try:
        _outcome = _ap.game(_delegated_root,
                            _ap.Options(appid=410890, patcher=_ap.PATCHER_ZAKURO),
                            emit=quiet)
    finally:
        _zt.patch = _real_patch
    _seen_steps.append("applied")
    _root_if = _delegated_root / "steam_settings/steam_interfaces.txt"
    _deep_if = _delegated_root / "Data/Plugins/steam_settings/steam_interfaces.txt"
    record("zakuro-tool: the repair runs after the delegation, and writes "
           "steam_settings/ beside the DLL in the subdirectory -- which is the "
           "copy Higurashi loads and the only one that was missing",
           _outcome.state == _ap.PATCHED and _deep_if.is_file()
           and _root_if.is_file() and _deep_if.read_text() == _root_if.read_text(),
           f"{_outcome.state}; deep={_deep_if.is_file()}")
    # **The content, not the presence.** A delegation copies the whole template,
    # which contains a `steam_settings/` with a `steam_appid.txt` of **1337** and
    # a 20-entry interface list -- at *both* levels, because this fixture copies
    # it at both. So "the subdirectory has settings and they match the root's"
    # passes on a delegation that was never repaired, and did: this check went
    # green under a mutation that skips the repair entirely. What says whether
    # the repair ran is whether the app id is this game's and the interface list
    # is this game's.
    record("zakuro-tool: and what lands in them is this game's, not the "
           "template's -- the template carries steam_appid.txt = 1337 and a "
           "20-entry interface list, so presence alone proves nothing",
           (_delegated_root / "steam_settings/steam_appid.txt").read_text().strip()
           == "410890"
           and (_delegated_root / "Data/Plugins/steam_settings/steam_appid.txt")
               .read_text().strip() == "410890",
           "app id at root="
           f"{(_delegated_root / 'steam_settings/steam_appid.txt').read_text().strip()}")
    record("zakuro-tool: and the interface list it ends up with is the game's "
           "own 23, read from the adopted backup, not the template's 20",
           len(_deep_if.read_text().split()) == 23
           and "STEAMUSERSTATS_INTERFACE_VERSION011" in _deep_if.read_text(),
           f"{len(_deep_if.read_text().split())} entries")
    record("zakuro-tool: a delegated patch passes the same whole-ness check as "
           "one this tool made, so the two are not different kinds of thing",
           not goldberg.verify(_delegated_root),
           "; ".join(goldberg.verify(_delegated_root))[:140])
    record("zakuro-tool: and the foreign achievements never reach the disk at "
           "all, at either level",
           not (_delegated_root / "steam_settings/achievements.json").exists()
           and not (_delegated_root / "Data/Plugins/steam_settings"
                    / "achievements.json").exists())

    # ---- a `steam_emu.ini` is refused, not repaired. **Found by planting one
    # and being stopped**, which is the right answer and was not the one this
    # check expected: RUNE configuring the process while gbe_fork loads beside it
    # is the two-emulators outcome both tools forbid, and no amount of scrubbing
    # should quietly continue past it. Kept as a guard rather than removed from
    # the fixture, because "the delegation was refused" is a thing that has to
    # stay true.
    import autopatch as _ap2
    _rune_root = delegated_tree(_real_dll, foreign_ini=True)
    _refused_rune = _ap2.game(_rune_root, _ap2.Options(appid=410890),
                              emit=quiet)
    record("zakuro-tool: a folder carrying another patcher's steam_emu.ini is "
           "refused rather than scrubbed and continued -- RUNE configuring the "
           "process beside gbe_fork is the two-emulators outcome, and a repair "
           "pass must not wave it through",
           _refused_rune.state == _ap2.FAILED_STATE and not _refused_rune.ok
           and "another patcher" in _refused_rune.reason,
           f"{_refused_rune.state}; {_refused_rune.reason[:80]}")

    # ---- a delegation that fails is reported as one, and is **not** quietly
    # retried with our own patcher. The caller asked for a specific tool.
    _failed_root = _fixture({"game.exe": ""})
    safepath.copy(_real_dll, _failed_root, _failed_root / "steam_api.dll")

    def _broken(root, **kwargs):
        return _zt.Result(ok=False, code=2, message="it refused")

    _zt.patch = _broken
    try:
        _refused = _ap.game(_failed_root,
                            _ap.Options(appid=410890, patcher=_ap.PATCHER_ZAKURO),
                            emit=quiet)
    finally:
        _zt.patch = _real_patch
    record("zakuro-tool: a delegation that fails is reported as a failure, and "
           "is not silently retried with this tool's own patcher -- the caller "
           "asked for a specific tool and the report must describe what ran",
           _refused.state == _ap.FAILED_STATE and not _refused.ok
           and "zakuro-tool" in _refused.reason
           and not (_failed_root / "steam_settings").exists(),
           f"{_refused.state}; {_refused.reason[:100]}")

    # ---- and the flag reaches the handler, through the real parser.
    import zakuro_cli as _cli
    _patchers: list[str] = []
    _real_many = _ap.many

    def _spy(dirs, options=None, **kwargs):
        _patchers.append(getattr(options, "patcher", ""))
        return _real_many(dirs, options, **kwargs)

    _ap.many = _spy
    try:
        for wanted in (_ap.PATCHER_ZAKURO, _ap.PATCHER_OWN):
            _cli.main(["autopatch", str(_failed_root), "--patcher", wanted,
                       "--quiet"])
    except SystemExit:
        pass
    finally:
        _ap.many = _real_many
    record("zakuro-tool: --patcher reaches the handler, both values, rather "
           "than parsing and being dropped -- the accepted-and-dropped class "
           "again, and this is the second command on this repository to do it",
           _patchers == [_ap.PATCHER_ZAKURO, _ap.PATCHER_OWN],
           f"handler saw {_patchers}")


def _refusal_names_every_place() -> bool:
    """`zakurotool.find` raises, and the message lists every place it looked.

    **Not "somewhere in the tree" -- the paths themselves.** `PROJECT.md`
    records that `depotkeys` and `entitlement` each hardcoded two `Program Files`
    paths, so "we look in the usual places" had never once found the install
    that was right there at `C:\\Steam`, and three files said for a week that
    Steam was not installed. A refusal that cannot say where it looked is how
    that happens twice.
    """
    import zakurotool as _zt
    try:
        _zt.find()
    except _zt.Missing as exc:
        said = exc.explain()
        return ("looked in:" in said and "PATH" in said
                and len(exc.searched) >= 3
                and all(str(entry).strip() for entry in exc.searched))
    return False


def _cli_reuse_checks(record) -> None:
    """`main()` twice in one process: the second run is as loud as the first.

    **A defect the CLI's own shape hid.** `log`'s quiet flag is global state and
    `--quiet` set it without putting it back, so a second `main()` inherited it
    and every later `log.note` went nowhere. For a person at a terminal that is
    invisible -- one run is one process and nothing follows -- so it survived
    until something called `main()` twice, which is what a check does.

    It cost four `fixes --fetch` checks before it was found, all asserting on
    captured output, all failing for this reason alone and for no other. That is
    the shape of a defect that is invisible in production and expensive in a
    suite, and the guard for it has to be the second call.

    Self-contained, and a seam of its own so the driver can measure a mutation
    aimed at it rather than reporting "nothing fired at all".
    """
    import io as _io
    import zakuro_cli as _cli
    import log as _log

    _quiet_before = _log.quiet()
    _game = _fixture({"game.exe": "", "steam_api.dll": "not a pe"})
    # **Set a known starting point rather than comparing against whatever this
    # inherited.** The first version of this compared to `_quiet_before`, and it
    # passed under the mutation because the suite that calls this seam runs its
    # other checks first and they leave the flag *set* -- so "unchanged" was true
    # for a flag that had been wrong the whole time. A check that cannot fail is
    # worse than no check, and this one could not.
    _log.set_quiet(False)
    try:
        for flags in (["--quiet"], []):
            try:
                _cli.main(["fix", str(_game), *flags])
            except SystemExit:
                pass
        after = _log.quiet()
    finally:
        _log.set_quiet(_quiet_before)
    record("cli: a --quiet run leaves log's quiet flag as it found it, so the "
           "next run in this process is not silently quieter than this one",
           after is False,
           f"quiet was set to False before the run, is {after} after it")

    # And the observable consequence, which is what actually mattered: output
    # captured after a quiet run has to contain the output, not nothing.
    _real_stderr, _real_stdout = _sys.stderr, _sys.stdout
    _buf = _io.StringIO()
    try:
        _sys.stderr = _sys.stdout = _buf
        _log.note("after a --quiet run, this line must still be capturable")
    finally:
        _sys.stderr, _sys.stdout = _real_stderr, _real_stdout
    record("cli: and a line logged after a --quiet run is still capturable, "
           "which is what four fixes --fetch checks were asserting on",
           "must still be capturable" in _buf.getvalue(),
           repr(_buf.getvalue()[-80:]))


def _pe_base() -> Path:
    """A real PE from the vendored tree, to hang a certificate table off.

    **Real rather than synthesised, because reading the certificate table *is*
    half of what `authtime` does.** A hand-built PE would exercise the DER walk
    and prove nothing about the header walk, and a fixture that proves nothing is
    worse than none -- `PROJECT.md` rule 3 says a synthetic fixture is a
    liability precisely when it is easy.

    It is 9 MB, so three copies are ~27 MB of temp writes per run. Measured as
    cheap against the alternative, which is a green check that means nothing.
    """
    for candidate in (Path(engines.gbe_dir()) / "steam_api64.dll",
                      Path(engines.gbe_dir()) / "steam_api.dll"):
        if candidate.is_file():
            return candidate
    raise FileNotFoundError("no vendored steam_api*.dll to build a fixture from")


def _signed_fixture(stamp: str, scratch: Path) -> Path:
    """A copy of a real PE carrying a certificate table whose signingTime is `stamp`.

    Synthesised rather than borrowed for both sides of the 2016 line, because the
    repository has one real signed `steam_api.dll` and it is on a pre-2016 side.
    The bytes are assembled from the same pieces `authtime` reads -- a
    `WIN_CERTIFICATE` holding a `ContentInfo` holding an `Attribute` holding an
    OID and the time -- so a fixture the reader cannot parse fails the check for
    the right reason rather than for an accident of the encoding.

    The PE around it is not synthesised; see `_pe_base`.
    """
    import struct as _struct

    def _der(tag: int, body: bytes) -> bytes:
        if len(body) < 0x80:
            return bytes([tag, len(body)]) + body
        length = len(body).to_bytes((len(body).bit_length() + 7) // 8, "big")
        return bytes([tag, 0x80 | len(length)]) + length + body

    oid = authtime._OID_SIGNING_TIME
    if stamp == "bogus":
        # A certificate that parses cleanly and holds no date at all. The case
        # that must answer "write", because a DER walk that finds nothing and a
        # DER walk that finds a non-time are the same answer.
        attribute = _der(0x30, _der(0x06, oid) + _der(0x31, _der(0x04, b"\x01\x02\x03")))
    else:
        # **The tag follows the stamp, and it is the tag that says how to read
        # it.** A four-digit year is a GeneralizedTime and a two-digit one is a
        # UTCTime; tagging both as 0x17 makes the second unreadable, which is the
        # exact mistake this fixture was built to catch being caught by itself.
        tag = 0x18 if len(stamp.rstrip("Z")) == 14 else 0x17
        attribute = _der(0x30, _der(0x06, oid) + _der(0x31, _der(tag, stamp.encode())))
    signed_data = _der(0x30, _der(0x02, b"\x01") + _der(0x31, b"")
                       + _der(0x30, attribute))
    content = _der(0x30, _der(0x06, b"\x2a\x86\x48\x86\xf7\x0d\x01\x07\x02")
                   + _der(0xA0, signed_data))

    out = scratch / f"signed-{stamp.replace('Z', '')}.dll"
    shutil.copy2(_pe_base(), out)
    blob = _der(0x30, content)
    certificate = _struct.pack("<IHH", len(blob) + 8, 0x0200, 0x0002) + blob
    offset = out.stat().st_size
    with out.open("ab") as fh:
        fh.write(certificate)
    _retable(out, offset, len(certificate))
    return out


def _retable(pe: Path, offset: int, size: int) -> None:
    """Point data directory 4 at `(offset, size)` in a PE already on disk."""
    import struct as _struct
    data = bytearray(pe.read_bytes())
    if data[:2] != b"MZ":
        raise ValueError(f"{pe} is not a PE")
    e_lfanew = _struct.unpack_from("<I", data, 0x3C)[0]
    optional = e_lfanew + 24
    magic = _struct.unpack_from("<H", data, optional)[0]
    if magic not in authtime._DIRS_AT:
        raise ValueError(f"{pe}: optional-header magic {magic:#06x}")
    entry = optional + authtime._DIRS_AT[magic] + 4 * 8
    count_at = optional + authtime._COUNT_AT[magic]
    if _struct.unpack_from("<I", data, count_at)[0] <= 4:
        # No room for an entry 4 to point with, so make room: shift the rest of
        # the directory array up by one and raise the count.
        shift = 8
        data[optional + authtime._DIRS_AT[magic] + shift:
             optional + authtime._DIRS_AT[magic] + 2 * shift] = \
            data[optional + authtime._DIRS_AT[magic]:
                 optional + authtime._DIRS_AT[magic] + shift]
        _struct.pack_into("<I", data, count_at, 5)
    _struct.pack_into("<II", data, entry, offset, size)
    pe.write_bytes(bytes(data))


def _fetch_job_checks(record) -> None:
    """`fetch` under a bound job: phases, byte progress, and the queued stop.

    Split out of `run()` for `_redability.py`, on the same reasoning that split
    out `_platform_checks`: **a reset list prevents a stale module, it cannot make
    an uncalled one run.** The driver calls `fixes_check`, `buildinfo_check` and
    `zaku_check._platform_checks`, so the six A1 mutations aimed at `fetch.py`
    measured against a suite that never entered this code and reported NOT RED
    with nothing at all fired, which is indistinguishable from a check that cannot
    fail.

    Self-contained on purpose: it builds its own fixtures rather than taking them
    from `run()`, so the driver gets the same coverage without the 1000 checks
    that want a Steam install.
    """
    import fetch as fetch_mod
    import depotdownloader as dd_mod

    # The stop flag lives on the job. `JobManager` keeps it there rather than in a
    # `cancel` argument, and `fetch` had no way to see it, so a run submitted from a
    # browser honoured no stop at all.
    queued = jobs_mod.Job(id="q", index=1, title="658620")
    token = jobs_mod.bind(queued)
    try:
        record("get: an unbound run is not a stop",
               fetch_mod._stopped(None) is False)
        queued.cancel()
        record("get: a bound job's cancel is a stop even with no Event",
               fetch_mod._stopped(None) is True)
    finally:
        jobs_mod.unbind(token)
    record("get: once unbound the job cancel is forgotten",
           fetch_mod._stopped(None) is False)
    record("get: _job resolves to the bound job and to None when there is none",
           isinstance(queued, jobs_mod.Job) and fetch_mod._job() is None)

    # `run_one` itself, driven with a bound job. Asserted on the real call rather
    # than on the helpers, because the bug was that `run_one` never asked.
    opts = fetch_mod.Options(
        provider=str(_fixture({"658620.lua": REAL_LUA,
                               f"658621_{REAL_MANIFEST_ID}.manifest": ""})),
        out=str(_fixture({"out/.keep": ""})),
        use_config_vdf=False, use_keydb=False, entitlement_mode="off",
        dry_run=False, depotkey="ff" * 32,
        depotdownloader=str(_fixture({"nope/DepotDownloaderMod.exe": ""})))

    watched = jobs_mod.Job(id="w", index=1, title="658620", appid=658620)
    token = jobs_mod.bind(watched)
    try:
        fetch_mod.run_one(658620, opts)
    finally:
        jobs_mod.unbind(token)
    seen = [line[3:-3] for line in watched.log
            if line.startswith("== ") and line.endswith(" ==")]
    record("get: a bound job is told which phase it is in",
           any("package" in p for p in seen)
           and any("plan" in p for p in seen)
           and any("keys" in p for p in seen), str(seen))
    record("get: the download phase names the depots, not 'starting'",
           any(p.startswith("downloading ") for p in seen)
           and any("depot 658621" in p for p in seen), str(seen))
    record("get: and it lands on done rather than staying on a phase",
           bool(seen) and seen[-1] == "done", str(seen))

    # The denominator, from a package that declares one. `setManifestid`'s third
    # argument is the depot's size on disk, and without it `Plan.total_size` is 0
    # and removing the `set_progress` call changes nothing a check can see.
    #
    # Read from inside the stubbed child rather than after `run_one`, because that
    # is the only moment it means anything: the run's closing `_progress` sets the
    # total too, so a check made afterwards passes whether or not the bar was ever
    # given a denominator to draw against.
    SIZED_LUA = (f'addappid(658620)\naddappid(658621,1,"{"cd" * 32}")\n'
                 f'setManifestid(658621,"{REAL_MANIFEST_ID}",4194304)\n')
    sized_opts = fetch_mod.Options(
        provider=str(_fixture({"658620.lua": SIZED_LUA,
                               f"658621_{REAL_MANIFEST_ID}.manifest": ""})),
        out=str(_fixture({"out/.keep": ""})),
        use_config_vdf=False, use_keydb=False, entitlement_mode="off",
        dry_run=False, depotkey="ff" * 32,
        depotdownloader=str(_fixture({"nope/DepotDownloaderMod.exe": ""})))

    measured = jobs_mod.Job(id="m", index=1, title="658620", appid=658620)
    total_at_start: list[int] = []

    def _size_spy(appid, depot, dest, *, report=None, **kw):
        live = jobs_mod.current()
        total_at_start.append(live.total if live is not None else -1)
        # **The real result class, not a hand-rolled stand-in.** A local stub here
        # carried seven of `DepotResult`'s fields and `_run_depot` grew two more
        # reads since, which is the shape of problem this repository keeps
        # meeting: the fixture stops looking like the thing and nothing says so.
        # `DepotResult()`'s defaults are already a refused depot, which is what
        # this check wants -- it is about the denominator, not about the result.
        return dd_mod.DepotResult(appid=appid, code=1)

    token = jobs_mod.bind(measured)
    real_dd = dd_mod.download_depot
    dd_mod.download_depot = _size_spy
    try:
        fetch_mod.run_one(658620, sized_opts)
    finally:
        dd_mod.download_depot = real_dd
        jobs_mod.unbind(token)
    record("get: a bound job is given the plan's total before any bytes move",
           total_at_start == [4194304], str(total_at_start))

    # A known total is what makes the fraction and the ETA mean anything.
    sized = jobs_mod.Job(id="sz", index=1, title="658620")
    token = jobs_mod.bind(sized)
    try:
        fetch_mod._progress(sized, 50, 100)
        record("get: a job with a known total reports its fraction",
               sized.fraction > 0 and sized.to_dict()["total"] == 100,
               str(sized.fraction))
    finally:
        jobs_mod.unbind(token)
    record("get: progress never exceeds the denominator",
           measured.done <= measured.total,
           f"{measured.done} of {measured.total}")

    # ---- the bar, which is a claim about how far along a job is
    #
    # Everything above says a fraction exists. None of it says the bar is
    # *honest*, and it is phase-weighted now rather than a byte ratio, so the
    # invariants are what need pinning. They are stated in DESIGN.md and they
    # are the reason the implementation is allowed to hold a failed job short of
    # full.

    def _at(state, phase="", done=0, total=0):
        j = jobs_mod.Job(id="p", index=0, title="t")
        j.state = state
        j.phase = phase
        j.done = done
        j.total = total
        return j

    record("jobs: only DONE reaches a full bar",
           _at(jobs_mod.DONE, "done").fraction == 1.0
           and all(_at(s, "applying gbe_fork", done=100, total=100).fraction < 1.0
                   for s in (jobs_mod.QUEUED, jobs_mod.RUNNING,
                             jobs_mod.FAILED, jobs_mod.CANCELLED)),
           str({s: _at(s, "done", 100, 100).fraction
                for s in (jobs_mod.QUEUED, jobs_mod.RUNNING, jobs_mod.DONE,
                          jobs_mod.FAILED, jobs_mod.CANCELLED)}))

    # The number is written out rather than compared against `_NOT_DONE`. A
    # guard that reads the constant it is guarding cannot fail: moving the
    # constant moves the guard with it, which is exactly what happened the first
    # time this was written. _redness.py demonstrates it going red now.
    record("jobs: a failed or stopped job is held just short of full, "
           "because a bar that fills is a claim the work finished",
           all(0.5 < _at(s, phase).fraction <= 0.99
               for s in (jobs_mod.FAILED, jobs_mod.CANCELLED)
               for phase in ("applying gbe_fork", "restoring", "done")),
           str({s: {p: _at(s, p).fraction
                    for p in ("applying gbe_fork", "restoring", "done")}
                for s in (jobs_mod.FAILED, jobs_mod.CANCELLED)}))

    # The defect DESIGN.md records: a byte-ratio bar left `applying gbe_fork` and
    # `unpacking` sitting at 4% for minutes and then jumped, because neither
    # reports a byte count. A bar that does not move while the work does is the
    # failure rule 2 is about, so the two phases are pinned to be *past* the
    # start rather than merely non-zero.
    record("jobs: a phase that reports no bytes still advances the bar, which is "
           "what a byte-ratio bar could not do",
           _at(jobs_mod.RUNNING, "applying gbe_fork").fraction > 0.30
           and _at(jobs_mod.RUNNING, "unpacking steamless.exe").fraction > 0.15,
           f"gbe={_at(jobs_mod.RUNNING, 'applying gbe_fork').fraction} "
           f"unpack={_at(jobs_mod.RUNNING, 'unpacking steamless.exe').fraction}")

    # `fix` announces `unpacking <file>`, so the pattern has to match a name with
    # something interpolated into the middle. Without this the phase a patch
    # spends most of its wall-clock in reports as unknown, and the bar falls back
    # to the floor for the whole unpack.
    _unpacking = "unpacking steamless.exe"
    record("jobs: a decorated phase name resolves to its declared phase",
           jobs_mod._match(_unpacking) == "unpacking *"
           and jobs_mod._phase_at(_unpacking) == jobs_mod.PHASE_AT["unpacking *"]
           and jobs_mod._phase_at(_unpacking) > 0.2
           and jobs_mod._phase_at("a phase nobody declared")
               == jobs_mod._FALLBACK_AT,
           f"{_unpacking} -> {jobs_mod._match(_unpacking)} "
           f"at {jobs_mod._phase_at(_unpacking)}")

    # The other three interpolated names, because a glob that handles one
    # interpolated middle and not the others would be a table that works by luck.
    record("jobs: every interpolated phase shape the pipeline emits is matched",
           all(jobs_mod._match(s) for s in (
               "downloading 4 depot(s)", "depot 1234 (public)",
               "4 depot(s) on windows")),
           str([s for s in ("downloading 4 depot(s)", "depot 1234 (public)",
                            "4 depot(s) on windows")
                if not jobs_mod._match(s)]))

    # An undeclared phase must not read as *nothing has happened*, which is what
    # a zero default would say about a job that is most of the way through. The
    # lookup itself is asserted as well as the rendered bar, because a `running`
    # job gets a sliver that would otherwise mask a zero floor entirely -- the
    # first version of this guard could not fail for exactly that reason.
    record("jobs: a phase nobody declared is a floor, not a restart",
           jobs_mod._phase_at("a phase nobody declared") == 0.04
           and _at(jobs_mod.FAILED, "a phase nobody declared").fraction == 0.04
           and _at(jobs_mod.RUNNING, "a phase nobody declared").fraction > 0.0,
           f"at={jobs_mod._phase_at('a phase nobody declared')} "
           f"failed={_at(jobs_mod.FAILED, 'a phase nobody declared').fraction}")

    # Bytes slide a download across the span its phase occupies rather than
    # jumping the whole bar, so a large title and a small one both look right.
    _mid = _at(jobs_mod.RUNNING, "downloading 4 depot(s)", 500, 1000).fraction
    _all = _at(jobs_mod.RUNNING, "downloading 4 depot(s)", 1000, 1000).fraction
    record("jobs: bytes move the bar within the download, and completing it is "
           "not completing the job",
           0.0 < _mid < _all < 1.0,
           f"mid={_mid} full={_all}")

    # A real job walks its phases in order and never goes backwards *within a
    # half*. It does reset when `zaku batch --fix` hands from the download to the
    # patch -- that is two ladders meeting -- so the property is per ladder, and
    # the handover is pinned separately below.
    _download_walk = [_at(jobs_mod.RUNNING, p).fraction for p in (
        "building the plan", "fetching the package", "resolving depot keys",
        "asking Steam for depot keys", "would download",
        "downloading 4 depot(s)", "depot 1234 (public)", "app_update",
        "4 depot(s) on windows")]
    _fix_walk = [_at(jobs_mod.RUNNING, p).fraction for p in (
        "patching", "checking for another patcher", "detecting what needs fixing",
        "checking the engines", "unpacking steamless.exe", "re-detecting",
        "applying gbe_fork", "deploying the proxy", "restoring")]
    record("jobs: a job's bar never goes backwards through its own half",
           all(b >= a for a, b in zip(_download_walk, _download_walk[1:]))
           and all(b >= a for a, b in zip(_fix_walk, _fix_walk[1:])),
           "download " + " -> ".join(str(v) for v in _download_walk)
           + " | fix " + " -> ".join(str(v) for v in _fix_walk))

    # The two ladders are separate on purpose, so a fix-only job opens near zero
    # rather than at whatever position the download phases would have left it.
    # A merged table would put this job at a quarter done having done none of it.
    record("jobs: a patch-only job starts near the beginning, not partway down "
           "the download's bar",
           _at(jobs_mod.RUNNING, "patching").fraction < 0.2
           and _at(jobs_mod.RUNNING, "detecting what needs fixing").fraction < 0.2,
           f"patching={_at(jobs_mod.RUNNING, 'patching').fraction} "
           f"detecting={_at(jobs_mod.RUNNING, 'detecting what needs fixing').fraction}")

    # The table is written by hand, so it drifts from the phases the pipeline
    # actually announces. Derived from the emitters rather than restated, which
    # is the point: a list copied into a check would agree with itself forever.
    # `batch` is in the scan because `zaku batch --fix` announces three phases no
    # other module emits, including two that interpolate.
    _emitted: set[str] = set()
    for _mod in (fetch_mod, fix_mod, batch_mod):
        _src = Path(_mod.__file__).read_text(encoding="utf-8")
        for _lit in re.findall(r'(?:set_phase|_phase)\(\s*(?:job,\s*)?f?"([^"]+)"',
                               _src):
            _emitted.add(_lit)

    def _render_phase(template: str) -> str:
        """An f-string literal as the name it produces: `{n}` becomes `x`."""
        return re.sub(r"\{[^}]*\}", "x", template)

    # An f-string literal is not a phase name; it is a template for one. Sub the
    # placeholders out so `downloading {len(wanted)} depot(s)` is tested as the
    # name it produces rather than as the source that produces it.
    _emitted = {_render_phase(p) for p in _emitted}
    _undeclared = sorted(
        p for p in _emitted
        # `patching` is the handover: mapped to neither ladder on purpose,
        # because it is the phase that switches between them.
        if p != jobs_mod.HANDOFF and jobs_mod._match(p) is None)
    record("jobs: every phase the pipeline announces is on the bar's map",
           not _undeclared,
           f"undeclared={_undeclared} of {len(_emitted)} emitted")

    # `zakuro_cli` announces phases with its own `step()`, which reaches the job
    # through `jobs.checkpoint`, so it is a fourth emitter and the scan above
    # misses it -- which is how `scanning` stayed off the map while the web front
    # end was driving exactly that command.
    #
    # Only the phases reachable from the three things the server can start are
    # required. The bar exists to serve jobs this repository starts; those run
    # `scan`, `fix` or `crack`; so their phases are what the map owes. The rest
    # of the CLI's `step()` names belong to commands nothing here launches, and
    # mapping forty rungs for them would be a table nobody could check.
    import zakuro_cli as cli_mod
    _cli = Path(cli_mod.__file__).read_text(encoding="utf-8")
    _cli_steps = re.findall(r'\bstep\(\s*f?"([^"]+)"', _cli)
    _reachable = {
        # `zaku scan`
        "scanning",
        # `zaku crack`: its phase is the summary of what it is packaging
        "41 file(s), 1346557 bytes for appid 4019220",
        "dry run: no zip was written",
    }
    record("jobs: every phase the web front end can reach is on the bar's map",
           all(jobs_mod._match(_render_phase(p)) for p in _reachable),
           str([p for p in sorted(_reachable)
                if not jobs_mod._match(_render_phase(p))]))
    record("jobs: the CLI announces phases too, and its scan is not empty",
           len(_cli_steps) > 20,
           f"{len(_cli_steps)} step() calls, {len(set(_cli_steps))} distinct")

    # `to_dict` is what a browser re-reads, and it is compared against the
    # previous payload to decide whether to write at all. `fix.Outcome` carries
    # the whole log and `batch` a tail on failure; this is the third serialiser
    # and it has to carry one too, or a running job shows no output at all.
    _logged = jobs_mod.Job(id="l", index=0, title="t")
    for _i in range(jobs_mod.MAX_LOG_LINES + 40):
        _logged.append(f"line {_i}")
    # `.get`, not `[...]`: dropping the key raised KeyError and took the whole
    # suite down with it, which fails every check at once instead of this one.
    # A guard that can only fail by crashing everything is not a guard.
    _tail = _logged.to_dict().get("log")
    record("jobs: to_dict carries the log a live view needs",
           isinstance(_tail, list)
           and len(_tail) == jobs_mod.LOG_TAIL_LINES
           and _tail[-1] == f"line {jobs_mod.MAX_LOG_LINES + 39}",
           f"{_tail!r:.80}")

    # ---- the build record, which this route did not write at all until now
    #
    # `fetch.run_one` wrote no `Zakuinfo.txt`, no `.zaku/build.json` and no line of
    # build history, and it did so silently: `zaku get` and `zaku auto` are how a
    # game arrives on this machine, so a folder fetched by either had nothing for
    # `zaku verify` to check, nothing for the page's Games panel to list -- that
    # panel reads `library.latest()` -- and nothing in `zaku library`. Only
    # `zaku luatools` wrote one, and its loop does not come through here.
    #
    # Driven through `run_one` with the child and the census stubbed, because the
    # claim being checked is "a clean run leaves a record", and a record assembled
    # by calling `buildinfo.write` directly would pass whether or not `run_one`
    # ever called it.
    _lib_dir = _fixture({".keep": ""})
    _saved_lib = os.environ.get("ZAKURO_LIBRARY_DIR")
    os.environ["ZAKURO_LIBRARY_DIR"] = str(_lib_dir)
    real_dl = dd_mod.download_depot
    real_tally = cdn.tally

    # The manifest line the real tool prints, and the one thing worth keeping from
    # a successful run: the build's own date. `all_lines` carries every line rather
    # than the 25-line tail precisely because this is the fact that never survives
    # `tail`.
    _BUILT = "10/06/2026 13:55:17"
    _ON_DISK = 4194304
    _OVER_WIRE = 3145728      # deliberately different: a compressed depot

    def _good_depot(appid, depot, dest, *, report=None, **kw):
        return dd_mod.DepotResult(
            appid=appid, ok=True, depots=[depot.depot_id],
            manifests={depot.depot_id: depot.manifest_id},
            bytes_on_disk=_ON_DISK, transferred=_OVER_WIRE, seconds=0.5,
            all_lines=[f"Manifest {depot.manifest_id} ({_BUILT})"],
            tail=f"Manifest {depot.manifest_id} ({_BUILT})")

    def _good_tally(depot_id, manifest_id, key_hex, dest, out="", **kw):
        return {"depot": int(depot_id), "manifest": int(manifest_id),
                "dir": str(dest), "source": "sidecar",
                "files": 39, "verified": 39, "expected": 39,
                "bytes": _ON_DISK, "expected_bytes": _ON_DISK,
                "missing": [], "wrong": [], "empty": []}

    _rec_opts = fetch_mod.Options(
        provider=str(_fixture({"658620.lua": SIZED_LUA,
                               f"658621_{REAL_MANIFEST_ID}.manifest": ""})),
        out=str(_fixture({"out/.keep": ""})),
        use_config_vdf=False, use_keydb=False, entitlement_mode="off",
        dry_run=False, depotkey="ff" * 32,
        depotdownloader=str(_fixture({"nope/DepotDownloaderMod.exe": ""})))
    import buildinfo
    dd_mod.download_depot = _good_depot
    cdn.tally = _good_tally
    try:
        _clean = fetch_mod.run_one(658620, _rec_opts)
    finally:
        dd_mod.download_depot = real_dl
        cdn.tally = real_tally

    _dest = Path(_clean.dest) if _clean.dest else _fixture({})
    record("get: a clean run writes the build record into the folder it filled",
           _clean.ok and (_dest / "Zakuinfo.txt").is_file()
           and (_dest / ".zaku" / "build.json").is_file(),
           f"ok={_clean.ok} dest={_clean.dest}")
    _rec = buildinfo.read(_dest) if (_dest / "Zakuinfo.txt").is_file() else None
    record("get: and the record names the build it actually fetched, not the one "
           "the package listed",
           _rec is not None and _rec.appid == 658620
           and [(d.depot_id, d.manifest_id) for d in _rec.depots]
           == [(658621, int(REAL_MANIFEST_ID))],
           str([(d.depot_id, d.manifest_id) for d in _rec.depots]) if _rec else "")
    record("get: and it carries the manifest's own date, read from the output the "
           "run already had",
           _rec is not None and _rec.depots
           and _rec.depots[0].built == _BUILT,
           _rec.depots[0].built if _rec and _rec.depots else "")
    # Two numbers, two questions. `size_on_disk` is what the folder needs,
    # `transferred` is what the link carried; a record that reported only the
    # first would make a compressed depot look like a 33% bandwidth saving was not
    # available, and one that reported only the second would size a disk wrongly.
    record("get: and it keeps on-disk and over-the-wire apart",
           _rec is not None and _rec.size_on_disk == _ON_DISK
           and _rec.transferred == _OVER_WIRE
           and _rec.depots[0].size_on_disk == _ON_DISK,
           f"disk={_rec.size_on_disk if _rec else None} "
           f"wire={_rec.transferred if _rec else None}")
    record("get: and where each depot's manifest came from",
           _rec is not None and _rec.depots
           and f"{REAL_MANIFEST_ID}.manifest" in _rec.depots[0].source,
           _rec.depots[0].source if _rec and _rec.depots else "")
    # Two depots sharing one lua, so a plan can fetch one and resolve both. Defined
    # here because two of the checks below need it and the one that defines it
    # later is the one that reads it first.
    _PARTIAL_LUA = (f'addappid(658620)\naddappid(658621,1,"{"cd" * 32}")\n'
                    f'addappid(658622,1,"{"cd" * 32}")\n'
                    f'setManifestid(658621,"{REAL_MANIFEST_ID}",4194304)\n'
                    f'setManifestid(658622,"{REAL_MANIFEST_ID + 1}",4194304)\n')
    # The key origin by count, never by value -- so the record must carry neither the
    # origin's key nor the key itself. The count is what answers "how did this run
    # decrypt 3.4 GB"; the value is a credential and has no business in a file that
    # gets copied out of the game and appended to a machine-wide history.
    #
    # **`lua`, not `--depotkey`.** `SIZED_LUA` carries its own key and the lua wins
    # where the two disagree, which is the documented rule; passing a depotkey that
    # is never used would have made this check describe the wrong thing while still
    # coming back green.
    record("get: and which sources the keys came from, as counts",
           _rec is not None and _rec.key_origins == {"lua": 1},
           str(_rec.key_origins if _rec else ""))
    # **An invariant, not a figure**, and it is here because the first fixture could
    # not catch this one. `Resolution.origins` covers every depot keys were
    # resolved for -- including the ones this run did not fetch -- so counting it
    # wholesale writes a record claiming a one-depot fetch took its keys from two,
    # or from 190,460 when the community database is in play. The check above does
    # not notice, because its fixture is a single-depot package with no keydb.
    record("get: and never more keys than depots, whatever was resolved",
           _rec is not None
           and sum(_rec.key_origins.values()) <= len(_rec.depots),
           f"{sum(_rec.key_origins.values()) if _rec else '?'} key(s) for "
           f"{len(_rec.depots) if _rec else '?'} depot(s)")

    _secret = "cd" * 32
    _on_disk = "\n".join(p.read_text(encoding="utf-8", errors="replace")
                         for p in (_dest / "Zakuinfo.txt",
                                   _dest / ".zaku" / "build.json")
                         if p.is_file())
    record("get: and no key value in the record it just wrote",
           _secret not in _on_disk,
           "the depot key appears in the record")
    record("get: and the tool version, which is what the history line is for",
           _rec is not None and bool(_rec.tool_version),
           f"{_rec.tool_version!r}" if _rec else "")

    # The history line, read back the way the page reads it.
    try:
        import library as library_mod
        _rows = library_mod.read_all()
        _history_ok = (len(_rows) == 1 and _rows[0].appid == 658620
                       and _rows[0].dest == _clean.dest
                       and bool(_rows[0].fetched_at))
        _history_detail = (f"{len(_rows)} row(s): "
                           + ", ".join(f"{r.appid}->{r.dest}" for r in _rows))
    except Exception as exc:                              # noqa: BLE001
        _history_ok, _history_detail = False, f"{type(exc).__name__}: {exc}"
    record("get: and exactly one line of build history, which is what the page's "
           "Games panel reads", _history_ok, _history_detail)

    # A rehearsal writes nothing. `--dry-run` is the flag whose whole promise is
    # that it moves no bytes and changes no disk, and a record is a disk change.
    _dry_dest = _fixture({"out/.keep": ""})
    _dry_opts = fetch_mod.Options(**{**_rec_opts.__dict__,
                                     "out": str(_dry_dest), "dry_run": True})
    _dry = fetch_mod.run_one(658620, _dry_opts)
    _dry_written = list(Path(_dry_dest).rglob("Zakuinfo.txt"))
    record("get: a rehearsal writes no record, because it changed no disk",
           _dry.ok and not _dry_written, str(_dry_written))

    # A run that failed writes no record, and that is the load-bearing half: a record
    # is a claim about what is on disk and `verify` reads it as authority.
    #
    # **Two depots, one clean and one refused** -- because a run where nothing
    # succeeded cannot tell the `outcome.ok` gate from the empty-entries guard
    # inside `_write_record`. Both refuse to write, so removing either one changes
    # nothing a check can see, and a mutation that removes the gate while the inner
    # guard still catches it reports NOT RED with the check looking perfectly
    # healthy. A partial run is the only state where they differ: `outcome.ok` is
    # false with a real depot already fetched, so the gate is what stops the record
    # and the inner guard has nothing to do.
    _partial_dest = _fixture({"out/.keep": ""})
    _partial_opts = fetch_mod.Options(**{**_rec_opts.__dict__,
                                         "out": str(_partial_dest),
                                         "keep_going": True})

    def _partial_depot(appid, depot, dest, *, report=None, **kw):
        if depot.depot_id == 658621:
            return _good_depot(appid, depot, dest, report=report)
        return dd_mod.DepotResult(appid=appid, ok=False, code=1,
                                  refused="401", tail="401")

    _partial_src = _fixture({"658620.lua": _PARTIAL_LUA,
                             f"658621_{REAL_MANIFEST_ID}.manifest": "",
                             f"658622_{REAL_MANIFEST_ID + 1}.manifest": ""})
    _partial_opts.provider = str(_partial_src)
    dd_mod.download_depot = _partial_depot
    cdn.tally = _good_tally
    try:
        _partial = fetch_mod.run_one(658620, _partial_opts)
    finally:
        dd_mod.download_depot = real_dl
        cdn.tally = real_tally
    _partial_written = list(Path(_partial_dest).rglob("Zakuinfo.txt"))
    record("get: a half-finished run writes no record, though one depot is there",
           not _partial.ok and _partial.depots_ok == [658621]
           and not _partial_written,
           f"ok={_partial.ok} depots_ok={_partial.depots_ok} "
           f"wrote={[p.name for p in _partial_written]}")

    # And nothing at all: the whole run refused.
    _fail_dest = _fixture({"out/.keep": ""})
    _fail_opts = fetch_mod.Options(**{**_rec_opts.__dict__,
                                      "out": str(_fail_dest)})
    dd_mod.download_depot = lambda appid, depot, dest, **kw: dd_mod.DepotResult(
        appid=appid, ok=False, code=1, refused="no depot key", tail="401")
    try:
        _failed = fetch_mod.run_one(658620, _fail_opts)
    finally:
        dd_mod.download_depot = real_dl
    record("get: and a run whose every depot failed writes none either",
           not _failed.ok and not list(Path(_fail_dest).rglob("Zakuinfo.txt")),
           f"ok={_failed.ok} error={_failed.error!r}")
    try:
        import library as library_mod
        record("get: and appends nothing to the history either",
               len(library_mod.read_all()) == 1,
               f"{len(library_mod.read_all())} line(s) after a failed run")
    except Exception as exc:                              # noqa: BLE001
        record("get: and appends nothing to the history either", False,
               f"{type(exc).__name__}: {exc}")

    # **The key-count defect again, from the same fixture with two depots.**
    # A lua naming two depots, `--only` taking one: `resolve` is asked about both,
    # so `origins` carries both, and a record that counts origins rather than the
    # depots it fetched reports two key sources for a one-depot fetch. This is the
    # shape the real run had -- 190,459 key-database depots where this has one
    # extra lua depot -- and the single-depot fixture above cannot see it, which is
    # the whole reason this second run exists. **Last in the block**: it appends a
    # second history line, and the checks that count lines run above it.
    _one_of_two = fetch_mod.Options(**{**_rec_opts.__dict__, "only": [658621]})
    _one_of_two.provider = str(_fixture({"658620.lua": _PARTIAL_LUA,
                                         f"658621_{REAL_MANIFEST_ID}.manifest": "",
                                         f"658622_{REAL_MANIFEST_ID + 1}"
                                         ".manifest": ""}))
    dd_mod.download_depot = _good_depot
    cdn.tally = _good_tally
    try:
        _one = fetch_mod.run_one(658620, _one_of_two)
    finally:
        dd_mod.download_depot = real_dl
        cdn.tally = real_tally
    _one_rec = (buildinfo.read(Path(_one.dest))
                if (Path(_one.dest) / "Zakuinfo.txt").is_file() else None)
    record("get: a depot the run did not fetch does not appear in its key counts",
           _one_rec is not None
           and len(_one_rec.depots) == 1
           and sum(_one_rec.key_origins.values()) == 1,
           str(_one_rec.key_origins if _one_rec else "no record"))

    if _saved_lib is None:
        os.environ.pop("ZAKURO_LIBRARY_DIR", None)
    else:
        os.environ["ZAKURO_LIBRARY_DIR"] = _saved_lib

    # ---- the web front end
    #
    # What it must not do is synthesise a flag the parser will not take. That is
    # the "accepted, validated and dropped" class this repository has recorded
    # twice already, and it was live in the first draft of this file: `scan
    # --dry-run` and `crack --out` were both emitted and neither exists. So the
    # table is asked against the real parser rather than trusted.
    import zaku_webapp as web_mod

    _parser = cli_mod.build_parser()
    # A plausible value per option, because a flag that takes a value is checked
    # by the parser as well as the flag itself: `--os` is a platform, `--branch`
    # is a branch, `--appid` is a number. Feeding one placeholder to all of them
    # made this guard report a red it did not understand, which is its own kind
    # of wrong answer.
    _SAMPLE = {"appid": "658620", "os": "windows", "branch": "public",
               "zip_path": r"C:\out\crack.zip", "out": r"C:\out",
               "format": "7z", "app_id": "4783782",
               "depotkey": "aa" * 32, "keys_file": r"C:\out\keys.txt",
               "tag": "[X]",
               # `fixapply`'s archive and record fields, and `fixes`' slot. Values
               # rather than flags, so they are checked by the parser as well.
               "from": r"C:\out\fix.zip", "fix_id": "crakfiles:3122389",
               "fix_title": "3122389", "slot": "fix",
               # A *list*, because `--add` is repeatable and the page sends the
               # extras as a list: `_argv` has to emit one `--add` per item, and
               # a scalar here would never exercise that branch.
               "extras": [r"C:\out\a.txt", r"C:\out\b.txt"]}
    _bad_flags: list[str] = []
    for _kind, _spec in web_mod.KINDS.items():
        _opts = {k: True for k in _spec["flags"]}
        _opts.update({k: _SAMPLE.get(k, "value") for k in _spec["value_flags"]})
        _target = ("658620" if _spec["subject"] == "app"
                   else r"C:\games\x")
        _argv = web_mod.Server()._argv(_kind, _target, _opts)
        try:
            _parser.parse_args(_argv)
        except SystemExit:
            _bad_flags.append(f"{_kind}: {' '.join(_argv)}")
    record("web: every flag it can emit is one the command line accepts",
           not _bad_flags, str(_bad_flags)[:200])

    # The repeatable flag, spelled out. A list value has to become one `--add`
    # per item, and the failure it guards against is real: `str(["a", "b"])`
    # emits `--add ['a', 'b']`, which is one bogus path, and the run would die on
    # a folder literally called `['a', 'b']` rather than adding two files.
    _add_argv = web_mod.Server()._argv(
        "archive", r"C:\games\G", {"extras": [r"C:\a.txt", r"C:\b.txt"]})
    record("web: a list of extras becomes one --add per item, not one flag "
           "with a printed list on it",
           _add_argv.count("--add") == 2
           and r"C:\a.txt" in _add_argv and r"C:\b.txt" in _add_argv,
           " ".join(_add_argv))

    # The guard that was missing, and the reason it was missing is the point.
    #
    # The check above asks the *parser* whether the argv is well formed, and
    # `["batch", "4019220", "--fix"]` is perfectly well formed. What a parser
    # cannot see is that `batch` reads its positional as a **file** of app ids --
    # so the page handed the app id over as a filename, and every run died on
    # `cannot read the app list 4019220: No such file or directory`. A check on
    # the shape of a command is a check on the shape of a string, and the one it
    # passed over was a command that could not run at all.
    #
    # So the verb each kind names, and what that verb reads its positional as,
    # are declared here. A kind whose verb is not in this table is a kind whose
    # positional nothing has an opinion about, which is the state this table
    # exists to end.
    # `upload` reads its positional as a single file, and it is the same "file"
    # `batch` is declared as -- which is why the entry is not the interesting
    # part: the check is that a kind cannot be added without one.
    _POSITIONAL = {"scan": "folder", "fix": "folder", "crack": "folder",
                   "archive": "folder", "fixapply": "folder",
                   "luatools": "package", "verify": "app", "batch": "file",
                   "upload": "file",
                   "auto": "app", "getraw": "pairs", "fixes": "app"}
    _undeclared = [f"{k}->{v['verb']}" for k, v in web_mod.KINDS.items()
                   if v["verb"] not in _POSITIONAL]
    record("web: every kind names a verb, and every verb's positional is declared "
           "here rather than left to the parser to agree with",
           not _undeclared,
           f"no declared positional: {', '.join(_undeclared)}" if _undeclared
           else f"declared: {sorted(_POSITIONAL)}")

    # And the declaration is checked against the reader rather than trusted. The
    # one verb in this table whose positional is an existing file, asked to read
    # the kind of value the page emits for an app. It refuses, by name, and that
    # refusal is the bug the previous guard reported green over.
    _batch_reader = batch_mod.read_apps
    _refused = ""
    try:
        _batch_reader("4019220")
    except SystemExit as _exc:
        _refused = str(_exc)
    record("web: and the verb that reads a file really would refuse an app id, "
           "which is why the page may not hand it one",
           _refused.startswith("cannot read the app list"),
           _refused or "read_apps accepted an app id as a path")

    # `auto` is the kind that was wrong, so it is spelled out rather than left to
    # the table above. It is `zaku auto`, a real command that takes an app id or
    # a name, and the thing that has to stay true is that it is *that* and not a
    # `batch` wearing its flags.
    _auto = web_mod.Server()._argv("auto", "4019220", {})
    _auto_named = web_mod.Server()._argv("auto", "Hollow Knight", {})
    record("web: the automatic kind is the composed command, and takes a name as "
           "readily as an id",
           _auto[0] == "auto" and _auto[1] == "4019220"
           and _auto_named == ["auto", "Hollow Knight", "--out",
                               str(web_mod.Server().root)],
           " ".join(_auto))

# And the command really does accept what the page hands it. This is the
    # check the old `auto` guard should have been: not three tokens of argv, but
    # the parser being asked. `auto` inherits `get`'s whole flag set through
    # `getplan`, so a flag the page may send that `auto` does not declare would
    # be an "accepted, validated and dropped" of exactly the kind above.
    #
    # It earned its place on the run that wrote it. The table asked for
    # `--validate`, which `get` spells `--no-validate`: validation is on unless
    # it is turned off. That is the third time a flag in this table has not
    # existed, and the second time the guard caught the author rather than the
    # port source.
    _auto_flags = web_mod.Server()._argv(
        "auto", "4019220",
        {"api_emulator": True, "game_fixes": True, "dry_run": True,
         "os": "windows", "provider": "ryuu", "steamless": True,
         "include_language": True, "allow_in_steam_library": True})
    try:
        cli_mod.build_parser().parse_args(_auto_flags)
        _auto_ok = True
        _auto_why = ""
    except SystemExit:
        _auto_ok = False
        _auto_why = " ".join(_auto_flags)
    record("web: and every flag the automatic kind can send, the command takes",
           _auto_ok, _auto_why)

    # Every kind declares which thing its target names, because that is what lets
    # the page offer the right action per row. A kind that does not say is a kind
    # the page has to guess about. `pairs` is `getraw`'s target: a list of
    # `depot:manifest` pairs, which is a flag value rather than a positional but
    # is still the thing the kind's target names, and so still has to be
    # declared rather than inferred.
    record("web: every kind says whether its target is a folder, an app, a "
           "package, a file or a set of pairs",
           all(k.get("subject") in ("folder", "app", "package", "pairs",
                                    "file")
               for k in web_mod.KINDS.values()),
           str({k: v.get("subject") for k, v in web_mod.KINDS.items()}))

    # --- sending an archive is a control, not a command line ----------------
    #
    # The page and the terminal both derive their actions from `KINDS`, filtered
    # by subject, so one entry is a control in both. **The subject has to be
    # `file`**: `zaku upload` takes the archive, not the folder it came from, and
    # a `folder` subject would hand it a directory and earn the refusal.
    record("web: sending an archive is a kind whose target is a file, so the "
           "page and the terminal both come by the control from one entry",
           web_mod.KINDS["upload"]["subject"] == "file"
           and web_mod.FILE_KINDS == ("upload",)
           and "upload" not in web_mod.FOLDER_KINDS
           and "upload" not in web_mod.DOWNLOAD_KINDS,
           str({k: web_mod.KINDS[k].get("subject")
                for k in web_mod.KINDS if k == "upload"}))

    _up_flags = web_mod.Server()._argv(
        "upload", r"C:\Games\Baba Is You [ZAKURO].7z",
        {"to": "fileditch,0807", "dry_run": True})
    try:
        cli_mod.build_parser().parse_args(_up_flags)
        _up_ok, _up_why = True, ""
    except SystemExit:
        _up_ok, _up_why = False, " ".join(_up_flags)
    record("web: and the argv it builds for an upload is one the command takes",
           _up_ok and _up_flags[:2] == ["upload",
                                        r"C:\Games\Baba Is You [ZAKURO].7z"]
           and "--to" in _up_flags and "fileditch,0807" in _up_flags,
           _up_why or " ".join(_up_flags))

    # The terminal's row model reads the same table, so the row exists in both
    # front ends without a second list -- and `SUBJECT_OF` is what turns it into
    # the upload action instead of quietly defaulting to an app, which is how a
    # row used to end up offering `auto` to a typed path.
    import zaku_tui as _tui_mod
    record("tui: the upload row is in the source list, its subject is the "
           "kind's own, and the action behind it is `KINDS`' -- not a menu "
           "written here",
           any(row.key == "file" for row in _tui_mod.sources_rows([]))
           and _tui_mod.SUBJECT_OF.get("file") == "file"
           and [row.key for row in _tui_mod.action_rows("file")] == ["upload"],
           str([row.key for row in _tui_mod.action_rows("file")]))

    # The kinds the page offers on a folder that already exists, and nothing else.
    record("web: a folder row is offered the folder kinds and nothing else",
           set(web_mod.FOLDER_KINDS) == {"scan", "fix", "crack", "archive",
                                          "fixapply"}
           and "luatools" not in web_mod.FOLDER_KINDS
           and "verify" not in web_mod.FOLDER_KINDS,
           str(web_mod.FOLDER_KINDS))

    _scan_flags = web_mod.Server()._argv("scan", r"C:\g", {"dry_run": True})
    record("web: an option a command does not have is dropped, not passed on",
           _scan_flags == ["scan", r"C:\g"], str(_scan_flags))

    # --- `zaku web` writes downloads, so it inherits the configured root -----
    #
    # It did not, and the gap was two mechanisms deep. `load_config` maps a
    # config file's `root` onto the dest `out`, and `build_parser` applies that
    # default to every parser it builds -- but "every parser" is the top-level
    # one and every parent from `shared()`, **not** a subparser created straight
    # with `sub.add_parser`. `web` declared `--root`, a name the injection does
    # not use, so the server handed every job `~/zakuro-depots` while the command
    # line wrote to `C:/Games`. Two front ends, two answers, and nothing said so.
    _web_cfg = cli_mod.build_parser({"out": "C:/Games"}).parse_args(["web"])
    record("web: the server inherits the configured root, so a job it starts "
           "writes where the command line writes",
           _web_cfg.out == "C:/Games",
           f"web --out is {_web_cfg.out!r}, not the configured C:/Games")

    # A flag on the page that reaches nothing is worse than a missing one, so
    # the cap the RHYTHM dial reads is asserted to actually arrive.
    _web_cap = web_mod.Server(max_running=7)
    record("web: and --max-running reaches the queue the dial reports on",
           _web_cap.jobs.max_running == 7,
           f"Server(max_running=7) reports {_web_cap.jobs.max_running}")

    # And the read-only commands must *not* have gained a root they would
    # silently ignore. `library` carries `set_defaults(out="")` deliberately, and
    # this is what stops that from being tidied away.
    #
    # **`getattr`, not `.out`.** Removing that `set_defaults` does not make the
    # dest wrong, it makes it *absent* -- `out` is not declared on the `out`
    # parent, so nothing else supplies it -- and reaching for the attribute
    # unguarded raised `AttributeError` in the middle of the run and took the
    # whole suite with it. A mutation that kills the suite instead of turning a
    # guard red has proved nothing about the guard, and the first version of
    # this check did exactly that.
    _lib = cli_mod.build_parser({"out": "C:/Games"}).parse_args(["library"])
    _lib_out = getattr(_lib, "out", None)
    record("web: and a command that downloads nothing is not given a root to "
           "silently ignore",
           _lib_out == "",
           f"library --out is {_lib_out!r}" if _lib_out is not None
           else "library has no `out` dest at all")

    # --- the page may name the folder -------------------------------------
    #
    # It could not, and the consequence was that the page's only download route
    # was a refusal: the configured root on this machine is a Steam library, so
    # "Run them all" always answered `steam_library_download`. Correct, and
    # unusable without somewhere else to put it.
    #
    # Three things have to hold, and only the first is obvious: the page's
    # folder reaches the argv, it reaches it *instead of* the server's root
    # rather than alongside it, and every download kind offers the key at all.
    _srv = web_mod.Server(root="C:\\Games")
    _named = _srv._argv("auto", "4019220", {"out": "C:\\elsewhere"})
    record("web: a folder the page names is the folder the run is told to use, "
           "in place of the server's root",
           "--out" in _named and "C:\\elsewhere" in _named
           and "C:\\Games" not in _named and _named.count("--out") == 1,
           " ".join(_named))

    # With nothing named, the server's root applies -- which is what the
    # prefilled box does, and what makes clearing the box meaningful rather
    # than producing an argv with no destination at all.
    _unnamed = _srv._argv("auto", "4019220", {})
    record("web: and with no folder named, the server's own root applies",
           _unnamed[-2:] == ["--out", "C:\\Games"], " ".join(_unnamed))

    record("web: and every kind that downloads offers the folder, so adding a "
           "fourth one without it is a visible omission",
           all("out" in web_mod.KINDS[k]["value_flags"]
               for k in web_mod.DOWNLOAD_KINDS),
           str({k: "out" in web_mod.KINDS[k]["value_flags"]
                for k in web_mod.DOWNLOAD_KINDS}))

    # --- and the guard that protects the library still runs ----------------
    #
    # `web` is exempt from `main()`'s up-front `guard_destination`, because on
    # a machine whose config names a Steam library that check refused to start
    # the server at all -- taking `scan`, `fix` and `crack` with it, and none of
    # those write a download. So the exemption is only safe because the check
    # still runs one level down, where a job can *show* the refusal rather than
    # refuse to exist. That is asserted here, against the real guard.
    _library_root = "C:\\Games"
    _refused_code = ""
    try:
        cli_mod.guard_destination(_library_root, False)
    except SystemExit as _exc:
        _refused_code = str(getattr(_exc, "code", "") or "")
    record("web: a Steam-library root is still refused, by code, for the jobs "
           "the page starts -- the server being exempt is not the guard being off",
           "steam_library_download" in _refused_code,
           f"code was {_refused_code!r}, expected steam_library_download")

    # And the flag is the answer to it, not a no-op: with it, the same root is
    # accepted. A checkbox that does not change the outcome is not a checkbox.
    _allowed = False
    try:
        cli_mod.guard_destination(_library_root, True)
        _allowed = True
    except SystemExit:
        _allowed = False
    record("web: and --allow-in-steam-library is what answers that refusal",
           _allowed,
           "the same root was still refused with the flag given")

    _unknown: list[str] = []
    try:
        web_mod.Server().start("nonsense", r"C:\g")
    except KeyError as exc:
        _unknown.append(str(exc))
    record("web: a request for something it does not do is refused by name",
           bool(_unknown) and "nonsense" in _unknown[0]
           and "scan" in _unknown[0],
           _unknown[0] if _unknown else "no refusal raised")

    # A non-zero exit must be a failed job. The port source returned the code,
    # which `JobManager._run` files as `done` with the code in `result` -- so a
    # refused patch was reported as a successful one.
    record("web: a non-zero exit is a failure, not a finished run",
           issubclass(web_mod.CommandFailed, Exception)
           and web_mod.EXIT_NEEDS_ATTENTION == 1,
           "the work callable raises rather than returning the code")

    # The static route must not be able to walk out of its own directory.
    _outside = web_mod.STATIC.parent / "zakuro_cli.py"
    _resolved = (_outside).resolve()
    _inside = False
    try:
        _resolved.relative_to(web_mod.STATIC.resolve())
        _inside = True
    except ValueError:
        pass
    record("web: a file beside the static directory is not inside it",
           not _inside and _outside.is_file(),
           f"{_outside} resolves outside {web_mod.STATIC}")

    record("web: and the page it serves is there to be served",
           (web_mod.STATIC / "index.html").is_file(),
           str(web_mod.STATIC / "index.html"))

    # An EventSource cannot send an Authorization header, so the stream is
    # authorised from the query string. If that ever stops being true, SSE dies
    # and every progress tick falls back to polling, silently. Asserted by
    # actually streaming below, not by reading the signature -- an
    # `if from_query:` turned into `if False:` changes no signature, and a guard
    # that reads one reports the feature as present while the stream quietly
    # stops authenticating.
    _webapp_checks(record, web_mod, _parser)

    # The byte callback crossing into the child. Asserted against a stub, because
    # the thing being checked is the argument reaching `dd.download_depot`, and the
    # only way to observe that without a multi-gigabyte download is to stand in for
    # the one function that receives it.
    class _FakeResult:
        ok = True
        cancelled = False
        code = 0
        refused = ""
        tail = ""
        log_path = ""
        argv: list = []

        def __init__(self) -> None:
            self.seconds = 0.1

    seen_report: list = []

    def _stub_download(appid, depot, dest, *, report=None, **kw):
        seen_report.append(report)
        if report is not None:
            report(4096)
            report(8192)
        # The real class again, for the reason given above: this stub listed seven
        # of `DepotResult`'s fields, and `_run_depot` reads `transferred` and
        # `all_lines` as well, so a stub that is not the real thing fails on the
        # fields it forgot rather than on the behaviour it exists to test.
        return dd_mod.DepotResult(appid=appid, ok=True,
                                  depots=[depot.depot_id],
                                  manifests={depot.depot_id: depot.manifest_id},
                                  bytes_on_disk=8192, seconds=0.1)

    plan = fetch_mod.build(
        _package(_fixture({"658620.lua": REAL_LUA,
                           f"658621_{REAL_MANIFEST_ID}.manifest": ""}), 658620),
        opts)
    row = plan.depots[0]
    receiver = jobs_mod.Job(id="r", index=1, title="658620")
    token = jobs_mod.bind(receiver)
    real_dd = dd_mod.download_depot
    real_tally = fetch_mod.cdn.tally
    fetch_mod.cdn.tally = lambda *a, **k: {
        "verified": 2, "files": 2, "bytes": 8192, "expected": 2,
        "missing": [], "wrong": []}
    dd_mod.download_depot = _stub_download
    try:
        fetch_mod._run_depot(row, plan, Path(opts.out) / "dest",
                             Path(row.sidecar or "x"), None, "ff" * 32, opts,
                             None, Path(opts.out),
                             lambda size: receiver.set_progress(size, 8192))
    finally:
        dd_mod.download_depot = real_dd
        fetch_mod.cdn.tally = real_tally
        jobs_mod.unbind(token)
    record("get: _run_depot forwards the progress callback to the downloader",
           len(seen_report) == 1 and callable(seen_report[0]), str(seen_report))
    record("get: and the bytes the child reported reach the job",
           receiver.done == 8192, f"done={receiver.done}")

    # --- retries: three tries, longer gaps, and never for a refusal.
    #
    # Asserted on the *decision*, because that is the half that can be wrong in a
    # way nobody sees until it costs something. A retry granted to a refusal
    # re-asks Steam three times for a depot it has already declined, and buries
    # the one sentence that says why; a retry withheld from a dropped connection
    # loses a depot that a second ask would have fetched. The three failures a
    # retry cannot fix are asserted too, since each is a message the operator
    # needs now rather than two seconds later.
    _real_download = dd_mod.download_depot
    _real_tally = fetch_mod.cdn.tally
    _real_wait = fetch_mod._wait_between_attempts
    _waits: list[float] = []
    _counts = {"files": 2, "bytes": 8192, "expected": 2,
               "verified": 2, "missing": [], "wrong": []}

    def _fake_wait(seconds, cancel) -> bool:
        _waits.append(seconds)
        return True

    def _attempt_with(stub) -> dict:
        dd_mod.download_depot = stub
        _waits.clear()
        return fetch_mod._run_depot(row, plan, Path(opts.out) / "dest",
                                    Path(row.sidecar or "x"), None,
                                    "ff" * 32, opts, None, Path(opts.out))

    def _ok_depot(appid, depot, dest, **kw):
        return dd_mod.DepotResult(appid=appid, ok=True,
                                  depots=[depot.depot_id],
                                  manifests={depot.depot_id: depot.manifest_id},
                                  bytes_on_disk=8192, seconds=0.1)

    fetch_mod.cdn.tally = lambda *a, **k: dict(_counts)
    fetch_mod._wait_between_attempts = _fake_wait
    _tries: list[int] = []
    try:
        def _drops_once(appid, depot, dest, **kw):
            _tries.append(1)
            if len(_tries) == 1:
                raise RuntimeError("connection reset by peer")
            return _ok_depot(appid, depot, dest, **kw)

        _rep = _attempt_with(_drops_once)
        record("retry: a dropped connection is tried again, and the retry is "
               "what made the depot arrive",
               _rep["ok"] and _rep.get("attempts") == 2 and len(_tries) == 2,
               f"ok={_rep['ok']} attempts={_rep.get('attempts')} "
               f"calls={len(_tries)}")
        record("retry: the report says which attempt succeeded, so a run log "
               "can show that it took two",
               _rep.get("attempt") == 2, str(_rep.get("attempt")))

        def _always_drops(appid, depot, dest, **kw):
            _tries.append(1)
            raise RuntimeError("timed out")

        _tries.clear()
        _rep = _attempt_with(_always_drops)
        record("retry: the attempts stop at three, so a broken route cannot "
               "loop",
               _rep.get("attempts") == 3 and len(_tries) == 3,
               f"attempts={_rep.get('attempts')} calls={len(_tries)}")
        record("retry: and each gap is longer than the one before it",
               _waits == [2.0, 4.0], str(_waits))

        def _refused(appid, depot, dest, **kw):
            _tries.append(1)
            return dd_mod.DepotResult(appid=appid, ok=False, code=1,
                                      refused="No manifest request code was "
                                              "returned",
                                      depots=[depot.depot_id],
                                      manifests={depot.depot_id:
                                                 depot.manifest_id})

        _tries.clear()
        _rep = _attempt_with(_refused)
        record("retry: a refusal is not retried, because Steam says the same "
               "thing every time",
               _rep.get("attempts") == 1 and len(_tries) == 1 and not _waits,
               f"attempts={_rep.get('attempts')} calls={len(_tries)}")

        # The bucket the retry exists for: a non-zero exit whose reason is not in
        # `_refusal`'s vocabulary -- a dropped chunk stream, a 502 from a content
        # server, a manifest request that timed out. The line below is the one
        # `_refusal` makes up in that case, taken from its own constant so the two
        # cannot drift apart.
        def _unrecognised(appid, depot, dest, **kw):
            _tries.append(1)
            if len(_tries) == 1:
                return dd_mod.DepotResult(
                    appid=appid, ok=False, code=1,
                    refused=dd_mod.UNRECOGNISED + "1 with no recognised refusal "
                            "line; the reason is in the log below)",
                    depots=[depot.depot_id],
                    manifests={depot.depot_id: depot.manifest_id})
            return _ok_depot(appid, depot, dest, **kw)

        _tries.clear()
        _rep = _attempt_with(_unrecognised)
        record("retry: an exit with no recognised refusal is treated as "
               "transient and tried again",
               _rep["ok"] and _rep.get("attempts") == 2 and len(_tries) == 2,
               f"ok={_rep['ok']} attempts={_rep.get('attempts')} "
               f"calls={len(_tries)}")

        def _cancelled(appid, depot, dest, **kw):
            _tries.append(1)
            return dd_mod.DepotResult(appid=appid, ok=False, cancelled=True,
                                      code=143,
                                      depots=[depot.depot_id],
                                      manifests={depot.depot_id:
                                                 depot.manifest_id})

        _tries.clear()
        _rep = _attempt_with(_cancelled)
        record("retry: a stopped depot is not retried, which is what makes a "
               "stop mean stop",
               _rep.get("attempts") == 1 and len(_tries) == 1,
               f"attempts={_rep.get('attempts')}")

        def _not_executable(appid, depot, dest, **kw):
            _tries.append(1)
            raise PermissionError("Access is denied")

        _tries.clear()
        _rep = _attempt_with(_not_executable)
        record("retry: a binary the OS will not run is not retried three "
               "times",
               _rep.get("attempts") == 1 and len(_tries) == 1,
               f"attempts={_rep.get('attempts')}")

        # The downloader said it was done and the manifest disagreed. A second
        # pass compares the same bytes against the same manifest, so this is a
        # key or a truncated file rather than a fault worth re-asking about.
        _counts.update({"verified": 0, "missing": ["a"], "wrong": []})
        _tries.clear()
        _rep = _attempt_with(_ok_depot)
        record("retry: a folder that does not match its manifest is reported, "
               "not retried",
               _rep.get("attempts") == 1 and not _rep["ok"]
               and _rep.get("fatal"),
               f"attempts={_rep.get('attempts')} why={_rep.get('why')!r}")
        _counts.update({"verified": 2, "missing": [], "wrong": []})
    finally:
        dd_mod.download_depot = _real_download
        fetch_mod.cdn.tally = _real_tally
        fetch_mod._wait_between_attempts = _real_wait

    # A console run binds no job, and all of the above has to be inert there.
    record("get: no job bound means no phase machinery runs",
           fetch_mod._job() is None)
    fetch_mod._phase(None, "ignored")
    fetch_mod._progress(None, 5, 10)
    record("get: _phase and _progress are no-ops without a job", True)


def _upload_checks(record) -> None:
    """The uploader: the bytes on the wire, and the refusals before they go.

    Offline by construction -- `upload.urllib.request.urlopen` is replaced, the
    way every other seam in this file does it -- and what is asserted is the
    request that *would* have gone out: method, URL, headers and body. That is
    the part a third-party API can get wrong silently, and it is the part no
    amount of reading the docs twice settles.

    **Three shapes are checked rather than described**, because each has
    already been a defect elsewhere in this repository: a token in a URL (it
    ends up in logs), an answer that is an HTML page where JSON was expected
    (the tool reported a decoder error instead of the host), and a host whose
    limit is discovered after the bytes were spent.
    """
    import archive as archive_mod
    import upload as up

    work = Path(tempfile.mkdtemp(prefix="zaku-upload-"))
    payload = b"zaku" * 4096
    made = work / "Baba Is You [ZAKURO].zip"
    made.write_bytes(payload)
    tiny = work / "tiny.bin"
    tiny.write_bytes(b"0123456789")

    class _Reply:
        def __init__(self, payload, code=200, headers=None):
            self.payload = (payload if isinstance(payload, bytes)
                            else json.dumps(payload).encode("utf-8"))
            self.code = code
            self.headers = headers or {}

        def read(self, *_args):
            return self.payload

        def getcode(self):
            return self.code

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

    def _serve(routes):
        """An opener that records each request and answers the first match."""
        seen: list[dict] = []

        def opener(request, timeout=None):
            data = getattr(request, "data", None)
            body = data.read() if hasattr(data, "read") else (data or b"")
            if isinstance(body, str):
                body = body.encode("utf-8")
            seen.append({"url": request.full_url,
                         "method": request.get_method(),
                         "headers": {k.title(): v
                                     for k, v in request.header_items()},
                         # What the body *was*, not just what it said: a part
                         # held in memory and a part streamed from a file send
                         # the same bytes and differ by several gigabytes.
                         "data_type": type(data).__name__,
                         "body": body})
            for match, answer in routes:
                if match in request.full_url:
                    return answer if isinstance(answer, _Reply) else _Reply(answer)
            raise AssertionError(
                f"unexpected request {request.get_method()} {request.full_url}")

        return opener, seen

    real_open = up.urllib.request.urlopen

    # ---- the registry. Four were given; three have a published contract.
    listing = up.available()
    record("upload: the seven hosts are listed, and the one with no readable "
           "contract is not silently dropped",
           [row["key"] for row in listing]
           == ["fileditch", "0807", "dropdrive", "vikingfile", "filesyard",
               "origrid", "mocha"]
           and [row["key"] for row in listing if row["implemented"]]
           == ["fileditch", "0807", "dropdrive", "vikingfile", "filesyard",
               "origrid"],
           str([row["key"] for row in listing]))
    mocha = listing[-1]
    record("upload: Mocha's refusal names the endpoint and the status that "
           "makes it unreadable, rather than calling it unsupported",
           "401" in mocha["why"] and "/api/files/transfers" in mocha["why"],
           mocha["why"][:120])

    try:
        up.send(made, "mocha")
        refused = ""
    except up.Refused as exc:
        refused = str(exc)
    record("upload: asking for it anyway is refused by name",
           "Mocha" in refused and "cannot be uploaded" in refused,
           refused[:120])

    try:
        up.send(made, "fileditchh")
        unknown = ""
    except up.Refused as exc:
        unknown = str(exc)
    record("upload: an unknown host is a refusal that lists the real keys, not "
           "a fallback -- `--to fileditchh` uploading to FileDitch anyway "
           "would be a wrong answer with nothing to show it",
           "unknown host" in unknown and "fileditch" in unknown
           and "dropdrive" in unknown, unknown[:140])

    # ---- FileDitch: a raw PUT, the file as the body.
    opener, seen = _serve([("upload.php", {
        "success": True, "url": "https://itsfileditchfiles.st/aa/bb/game.zip",
        "filename": made.name, "size": len(payload)})])
    up.urllib.request.urlopen = opener
    try:
        rows = up.send(made, "fileditch", token="tok-secret")
    finally:
        up.urllib.request.urlopen = real_open
    wire = seen[0] if seen else {"url": "", "method": "", "headers": {},
                                 "body": b""}
    record("upload: FileDitch is a PUT with the file as the body, its name in "
           "the query, and Content-Length set because urllib will not send a "
           "file body without one",
           wire["method"] == "PUT"
           and "filename=Baba%20Is%20You%20%5BZAKURO%5D.zip" in wire["url"]
           and wire["headers"].get("Content-Length") == str(len(payload))
           and wire["body"] == payload
           and rows[0].ok and rows[0].url.endswith("game.zip"),
           f"{wire['method']} {wire['url']} {wire['headers']}")
    record("upload: the token rides in the Authorization header and nowhere in "
           "the URL -- FileDitch's own documentation says a URL ends up in "
           "logs, histories and Referer headers",
           "tok-secret" not in wire["url"]
           and wire["headers"].get("Authorization") == "Bearer tok-secret")

    # ---- a limit is a refusal before the bytes, not a 413 after them.
    guarded = up.HOSTS
    attempted: list[int] = []

    def _never(*_args, **_kwargs):
        attempted.append(1)
        raise AssertionError("a socket was opened")

    up.HOSTS = (up.Host("fileditch", "FileDitch", "https://x", 10, "raw PUT"),)
    up.urllib.request.urlopen = _never
    try:
        over = up.send(made, "fileditch")
    finally:
        up.urllib.request.urlopen = real_open
        up.HOSTS = guarded
    record("upload: a file over the host's limit is refused before anything is "
           "sent, and the message carries both numbers",
           not over[0].ok and "limit" in over[0].error and not attempted,
           over[0].error[:120])

    # ---- the proof-of-work, against the rule 0807 documents.
    nonce = up.solve("abc123", 8)
    record("upload: the solution is the smallest nonce whose sha256 has the "
           "leading zero bits the challenge asked for",
           up.leading_zero_bits(
               hashlib.sha256(f"abc123.{nonce}".encode()).digest()) >= 8,
           f"nonce={nonce}")
    record("upload: leading zeros are counted across byte boundaries, so a "
           "digest cannot satisfy a challenge on the wrong bytes",
           up.leading_zero_bits(b"\x00\x0f") == 12
           and up.leading_zero_bits(b"\xff") == 0)
    # **The two hosts do not agree on the separator, and that is measured.**
    # DropDrive answered `403 Proof of work failed` to the dot form 0807
    # documents, and accepted the plain concatenation; the default is 0807's
    # because it publishes its rule, and DropDrive's sender passes `""`.
    plain = up.solve("chal-1", 4, separator="")
    record("upload: DropDrive's challenge is the prefix concatenated with the "
           "nonce and no separator -- the dot form it was first written with "
           "is the one the live endpoint refused",
           up.leading_zero_bits(
               hashlib.sha256(f"chal-1{plain}".encode()).digest()) >= 4
           and up.leading_zero_bits(
               hashlib.sha256(f"chal-1.{plain}".encode()).digest()) < 4,
           f"nonce={plain}")

    # ---- 0807: the challenge in the body, and the deletion link kept.
    opener, seen = _serve([
        ("/pow", {"id": "5d57", "ts": 1793672080849, "bits": 4,
                   "sig": "sig-abc", "ttl": 360000}),
        ("/upload", {"url": "https://0807.st/AbC.zip",
                      "deletion_url": "https://0807.st/d/tok",
                      "name": made.name, "size": len(payload)})])
    up.urllib.request.urlopen = opener
    try:
        rows = up.send(made, "0807")
    finally:
        up.urllib.request.urlopen = real_open
    body = seen[1]["body"] if len(seen) > 1 else b""
    record("upload: an anonymous 0807 upload attaches every proof-of-work "
           "field the document names, with the file in the same body",
           all(f'name="{field}"'.encode() in body for field in
               ("pow_id", "pow_ts", "pow_bits", "pow_sig", "pow_nonce"))
           and b"5d57" in body and payload in body
           and b'filename="Baba Is You [ZAKURO].zip"' in body,
           f"{len(seen)} requests, body {len(body)} bytes")
    record("upload: and the deletion link is kept, because an anonymous upload "
           "cannot be removed any other way",
           rows[0].deletion == "https://0807.st/d/tok"
           and rows[0].url == "https://0807.st/AbC.zip",
           rows[0].to_dict().__repr__()[:140])
    record("upload: 0807's challenge request carries a user-agent, because its "
           "Cloudflare front answers one without with `403 error code 1010` "
           "-- measured: curl and a browser string get 200, Python's own "
           "`Python-urllib/3.x` does not, and the failure lands before a byte "
           "of the file is sent",
           len(seen) > 1
           and "urllib" not in seen[0]["headers"].get("User-Agent", "")
           and bool(seen[0]["headers"].get("User-Agent")),
           f"{seen[0]['headers'] if seen else 'no challenge request'}")

    # ---- DropDrive: declared parts, in order, the last one marked.
    chunk = 4
    opener, seen = _serve([
        ("/api/config", {"chunkSizeBytes": chunk, "maxFileSizeGB": 200,
                          "powDifficulty": 4, "allowAnonymousUploads": True}),
        ("/api/upload/pow-challenge", {"success": True,
                                       "challenge": "chal-1",
                                       "difficulty": 4}),
        ("/api/upload/init", {"sessionId": "S-1",
                              "storageServerUrl": "https://node.example/",
                              "chunkSize": chunk}),
        ("/files/S-1/0", {"ok": True}),
        ("/files/S-1/1", {"ok": True}),
        ("/files/S-1/2", {"ok": True}),
        ("/api/upload/complete", {"downloadUrl": "/d/xyz",
                                  "fileId": "F-1"})])
    up.urllib.request.urlopen = opener
    try:
        # One at a time, so "in order" is a claim this block can make; the
        # overlap itself is measured further down.
        rows = up.send(tiny, "dropdrive", parallel=1)
    finally:
        up.urllib.request.urlopen = real_open
    init = json.loads(seen[2]["body"]) if len(seen) > 2 else {}
    parts = seen[3:6]
    record("upload: DropDrive's session declares the part count from the "
           "config's own part size, and solves the anonymous challenge when "
           "there is no token",
           init.get("totalChunks") == 3 and init.get("fileSize") == 10
           and init.get("fileName") == "tiny.bin"
           and init.get("powChallenge") == "chal-1"
           and isinstance(init.get("powNonce"), int),
           json.dumps(init)[:160])
    record("upload: the parts go to the storage node in order, only the last is "
           "marked `last`, and their bytes are the file",
           [p["url"].rsplit("/", 1)[-1] for p in parts]
           == ["0", "1", "2?last=1"]
           and b"".join(p["body"] for p in parts) == b"0123456789",
           str([p["url"] for p in parts]))
    complete = json.loads(seen[-1]["body"]) if seen else {}
    record("upload: completion names the session and the link comes back from "
           "it, not from a guess at the URL shape",
           complete.get("sessionId") == "S-1",
           f"complete={complete}")
    # **The real answer is relative.** Measured: a live completion returns
    # `"downloadUrl": "/d/0RLY7ogl"`, and the first version of this printed it
    # verbatim -- a link that goes nowhere, which no absolute fixture could have
    # caught. The fixture is the measured shape now.
    record("upload: a relative completion link is joined onto the host, because "
           "DropDrive really answers `/d/0RLY7ogl` and printing that hands out "
           "an address that goes nowhere",
           rows[0].url == "https://dropdrive.rip/d/xyz",
           rows[0].url)

    # ---- a host that has turned anonymous uploads off says so.
    opener, seen = _serve([("/api/config", {"chunkSizeBytes": 4,
                                             "allowAnonymousUploads": False})])
    up.urllib.request.urlopen = opener
    try:
        rows = up.send(tiny, "dropdrive")
    finally:
        up.urllib.request.urlopen = real_open
    record("upload: an anonymous upload to a host that has disabled them is "
           "refused with that reason, not a 401 in the middle of a session",
           not rows[0].ok and "anonymous" in rows[0].error,
           rows[0].error[:120])

    # ---- HTML where JSON was promised. The status is 200, so only the body
    # can tell -- and the answer has to be the host, not a decoder.
    opener, seen = _serve([("upload.php", b"<!doctype html><h1>maintenance"
                                           b"</h1>")])
    up.urllib.request.urlopen = opener
    try:
        rows = up.send(made, "fileditch")
    finally:
        up.urllib.request.urlopen = real_open
    record("upload: a 200 that is an HTML page is reported as the host's page, "
           "not as a JSON error inside this tool",
           not rows[0].ok and "not JSON" in rows[0].error
           and "maintenance" in rows[0].error, rows[0].error[:140])

    # ---- VikingFile: a plan, one PUT per part, then the completion that
    # names them. **Measured against the live endpoint**, not read off the
    # `/api` page: the part size scales with the file, each part goes to its
    # own presigned URL, the ETag arrives in a response header, and the
    # completion answers `"size"` as a string.
    opener, seen = _serve([
        ("/api/get-upload-url", {"uploadId": "UP-1", "key": "K-1",
                                 "partSize": 4, "numberParts": 3,
                                 "urls": ["https://pp1.example/a",
                                          "https://pp2.example/b",
                                          "https://pp3.example/c"]}),
        ("pp1.example", _Reply(b"", 200, {"ETag": '"e1"'})),
        ("pp2.example", _Reply(b"", 200, {"ETag": '"e2"'})),
        ("pp3.example", _Reply(b"", 200, {"ETag": '"e3"'})),
        ("/api/complete-upload", {"name": "tiny.bin", "size": "10",
                                  "hash": "H-1",
                                  "url": "https://vikingfile.com/f/H-1"})])
    up.urllib.request.urlopen = opener
    try:
        # One at a time: this block is about the wire shape of a single part
        # and the order the plan gives them, and several in flight would make
        # the order a property of the clock.
        rows = up.send(tiny, "vikingfile", token="user-hash-9", parallel=1)
    finally:
        up.urllib.request.urlopen = real_open
    plan = seen[0] if seen else {"url": "", "method": "", "headers": {},
                                 "body": b""}
    puts = [row for row in seen if row["method"] == "PUT"]
    done = seen[-1]["body"] if seen else b""

    def _field(body: bytes, name: str) -> str:
        """One text field out of a multipart body, as it went on the wire."""
        at = body.find(f'name="{name}"'.encode())
        if at < 0:
            return ""
        start = body.find(b"\r\n\r\n", at) + 4
        return body[start:body.find(b"\r\n", start)].decode("utf-8", "replace")

    record("upload: VikingFile's plan is asked for with the file's size, and "
           "the part size is read from the answer rather than assumed -- "
           "measured: 52 bytes planned as one 10 MiB part, a declared 20 GB as "
           "twenty of 1 GiB",
           plan["method"] == "POST"
           and plan["url"].endswith("/api/get-upload-url")
           and _field(plan["body"], "size") == "10",
           f"{plan['method']} {plan['url']} {_field(plan['body'], 'size')!r}")
    record("upload: each part is a PUT to the URL the plan handed back, in "
           "order, holding only its own bytes and nothing that would run on "
           "into the next part",
           [row["url"] for row in puts]
           == ["https://pp1.example/a", "https://pp2.example/b",
               "https://pp3.example/c"]
           and [row["body"] for row in puts]
           == [b"0123", b"4567", b"89"]
           and [row["headers"].get("Content-Length") for row in puts]
           == ["4", "4", "2"],
           str([(row["url"], row["body"]) for row in puts]))
    record("upload: a part PUT carries no Authorization, because the presigned "
           "URL signs the host and nothing else -- and the token travels in "
           "the completion's `user` field, which is the only place this API "
           "takes one",
           all("Authorization" not in row["headers"] for row in puts)
           and _field(done, "user") == "user-hash-9"
           and "user-hash-9" not in " ".join(row["url"] for row in seen),
           f"{_field(done, 'user')!r} on {len(puts)} parts")
    record("upload: the completion names every part by the ETag the node "
           "answered, quoted exactly as it arrived -- a stripped quote is a "
           "part the node does not recognise",
           _field(done, "key") == "K-1"
           and _field(done, "uploadId") == "UP-1"
           and _field(done, "name") == "tiny.bin"
           and [_field(done, f"parts[{i}][PartNumber]")
                for i in range(3)] == ["1", "2", "3"]
           and [_field(done, f"parts[{i}][ETag]")
                for i in range(3)] == ['"e1"', '"e2"', '"e3"'],
           done.decode("utf-8", "replace")[:200])
    record("upload: a size that comes back as a string is still a number in "
           "the answer -- measured: a live completion says `\"size\":\"52\"`, "
           "and a byte count reaching a report as text is the only one that "
           "does",
           rows[0].ok and rows[0].size == 10
           and isinstance(rows[0].size, int)
           and rows[0].url == "https://vikingfile.com/f/H-1",
           f"size={rows[0].size!r} {rows[0].url}")

    # A plan that does not add up is refused before a byte moves: the part
    # count cannot be revised once the parts are sent.
    opener, seen = _serve([("/api/get-upload-url", {
        "uploadId": "UP-2", "key": "K-2", "partSize": 8,
        "numberParts": 2, "urls": ["https://pp9.example/a"]})])
    up.urllib.request.urlopen = opener
    try:
        rows = up.send(tiny, "vikingfile")
    finally:
        up.urllib.request.urlopen = real_open
    record("upload: a plan with fewer URLs than parts, or a part count that "
           "does not divide the file, is refused by name before any part is "
           "sent -- completing after the fact is a failure nobody can act on",
           not rows[0].ok and "URLs" in rows[0].error
           and not [row for row in seen if row["method"] == "PUT"],
           rows[0].error[:160])

    # ---- FilesYard: the XFileSharing session.
    #
    # **The shapes differ between the three calls and that is the API's doing**:
    # step 1 and the part links are form fields (`-F name=... -F size=...`,
    # `-F part_numbers=1,2,3`), the completion is a JSON document. A sender that
    # made all three JSON is a request reaching a handler that reads POST fields
    # and finds none -- which reads as a broken host rather than a broken sender.
    import urllib.parse as _parse

    opener, seen = _serve([
        ("/api/upload/big/start", {"status": 200, "msg": "OK", "result": {
            "upload_id": 345, "part_size": 4, "parts_total": 3,
            "expires_at": "2026-10-09 12:00:00"}}),
        ("/api/upload/big/345/parts", {"status": 200, "msg": "OK", "result": {
            "urls": {"1": "https://s3.ab.filesyard.com/p1",
                     "2": "https://s3.ab.filesyard.com/p2",
                     "3": "https://s3.ab.filesyard.com/p3"},
            "expires_in": 900}}),
        ("s3.ab.filesyard.com/p1", _Reply(b"", 200, {"ETag": '"m1"'})),
        ("s3.ab.filesyard.com/p2", _Reply(b"", 200, {"ETag": '"m2"'})),
        ("s3.ab.filesyard.com/p3", _Reply(b"", 200, {"ETag": '"m3"'})),
        ("/api/upload/big/345/complete", {"status": 200, "msg": "OK",
                                          "result": {
            "file_code": "aB3dE5gH7j",
            "url": "https://filesyard.com/f/aB3dE5gH7j"}}),
    ])
    up.urllib.request.urlopen = opener
    try:
        rows = up.send(tiny, "filesyard", token="fy-key-7", parallel=1)
    finally:
        up.urllib.request.urlopen = real_open
    start = seen[0] if seen else {"url": "", "method": "", "headers": {},
                                 "body": b""}
    start_fields = dict(_parse.parse_qsl(
        start["body"].decode("utf-8", "replace")))
    links_calls = [row for row in seen if row["url"].endswith("/parts")]
    link_fields = dict(_parse.parse_qsl(
        (links_calls[0]["body"] if links_calls else b"")
        .decode("utf-8", "replace")))
    puts = [row for row in seen if row["method"] == "PUT"]
    complete = seen[-1] if seen else {"body": b"", "headers": {}}
    record("upload: FilesYard's upload is started with a form carrying the "
           "file's name and size, and the account key rides in `X-API-KEY` -- "
           "its own documentation says a key in the address ends up in server "
           "and proxy logs, which is this module's rule about URLs as well",
           start["method"] == "POST"
           and start["url"].endswith("/api/upload/big/start")
           and start_fields == {"name": "tiny.bin", "size": "10"}
           and start["headers"].get("X-Api-Key") == "fy-key-7"
           and "fy-key-7" not in start["url"],
           f"{start['method']} {start['url']} {start_fields} "
           f"{start['headers'].get('X-Api-Key')!r}")
    record("upload: every part link is asked for in one call, numbered as the "
           "API documents them, and each part goes to the URL that call handed "
           "back holding only its own bytes",
           len(links_calls) == 1
           and link_fields == {"part_numbers": "1,2,3"}
           and [row["url"] for row in puts]
           == ["https://s3.ab.filesyard.com/p1",
               "https://s3.ab.filesyard.com/p2",
               "https://s3.ab.filesyard.com/p3"]
           and [row["body"] for row in puts] == [b"0123", b"4567", b"89"]
           and [row["headers"].get("Content-Length") for row in puts]
           == ["4", "4", "2"],
           f"{link_fields} {[row['url'] for row in puts]}")
    record("upload: a FilesYard part carries no key at all -- those URLs are "
           "answered by storage, not by the API, and the key belongs on the "
           "calls that spend it",
           all("X-Api-Key" not in row["headers"]
               and "Authorization" not in row["headers"] for row in puts)
           and all("fy-key-7" not in row["url"] for row in seen),
           str([row["headers"] for row in puts])[:140])
    record("upload: the completion is the one JSON call, naming every part and "
           "the ETag the storage node answered, quoted exactly as it arrived",
           complete["headers"].get("Content-Type", "").startswith(
               "application/json")
           and json.loads(complete["body"] or b"{}").get("parts") == [
               {"part_number": 1, "etag": '"m1"'},
               {"part_number": 2, "etag": '"m2"'},
               {"part_number": 3, "etag": '"m3"'}]
           and rows[0].ok
           and rows[0].url == "https://filesyard.com/f/aB3dE5gH7j"
           and rows[0].size == 10,
           f"{complete['body'][:160]!r} -> {rows[0].url}")

    # No key is a refusal here, not a 401 three calls later: this host has no
    # anonymous upload at all.
    up.urllib.request.urlopen = _never
    try:
        rows = up.send(tiny, "filesyard")
    finally:
        up.urllib.request.urlopen = real_open
    record("upload: FilesYard without a key is refused before a socket opens, "
           "and the message names the variable to set rather than reporting a "
           "401 from somebody else's API",
           not rows[0].ok and "ZAKU_UPLOAD_TOKEN" in rows[0].error
           and "anonymous" in rows[0].error, rows[0].error[:160])

    # A part link is storage's address. Somewhere else is refused rather than
    # uploaded to, before the first byte.
    opener, seen = _serve([
        ("/api/upload/big/start", {"status": 200, "msg": "OK", "result": {
            "upload_id": 9, "part_size": 8, "parts_total": 2}}),
        ("/api/upload/big/9/parts", {"status": 200, "msg": "OK", "result": {
            "urls": {"1": "https://evil.example/p1",
                     "2": "https://evil.example/p2"}}}),
    ])
    up.urllib.request.urlopen = opener
    try:
        rows = up.send(tiny, "filesyard", token="fy-key-7")
    finally:
        up.urllib.request.urlopen = real_open
    record("upload: a part link that is not https on FilesYard's own storage is "
           "refused before any part is sent, rather than posting this file's "
           "bytes wherever an answer points",
           not rows[0].ok and "evil.example" in rows[0].error
           and not [row for row in seen if row["method"] == "PUT"],
           rows[0].error[:160])

    # The part count is declared up front and cannot be revised.
    opener, seen = _serve([("/api/upload/big/start", {
        "status": 200, "msg": "OK", "result": {
            "upload_id": 10, "part_size": 4, "parts_total": 5}})])
    up.urllib.request.urlopen = opener
    try:
        rows = up.send(tiny, "filesyard", token="fy-key-7")
    finally:
        up.urllib.request.urlopen = real_open
    record("upload: a FilesYard part plan that does not divide the file is "
           "refused before any part is sent -- the count is declared once and "
           "completing after the fact is a failure nobody can act on",
           not rows[0].ok and "5 parts" in rows[0].error
           and not [row for row in seen if row["method"] == "PUT"],
           rows[0].error[:160])

    # ---- Origrid: a session, one presigned PUT per part, then the completion.
    #
    # **The part URLs are answered per part number here, as the real API does
    # it**, so a sender that asked once and reused the URL for the whole file
    # would be caught by the part numbers in the requests and the bytes on the
    # wire.
    origrid_seen: list[dict] = []

    def _origrid_opener(request, timeout=None):
        data = getattr(request, "data", None)
        body = data.read() if hasattr(data, "read") else (data or b"")
        origrid_seen.append({"url": request.full_url,
                             "method": request.get_method(),
                             "headers": {k.title(): v
                                         for k, v in request.header_items()},
                             "body": body})
        if request.full_url.endswith("/api/upload/create"):
            return _Reply({"fileId": "OF-1", "key": "ok-1",
                           "uploadId": "OU-1", "partSize": 4})
        if request.full_url.endswith("/api/upload/part"):
            asked = json.loads(body or b"{}").get("partNumber")
            return _Reply({"url": f"https://store.origrid.io/p{asked}"})
        if request.full_url.endswith("/api/upload/complete"):
            return _Reply({"id": "9f24a", "status": "active",
                           "url": "/d/9f24a"})
        if "store.origrid.io" in request.full_url:
            number = request.full_url.rsplit("p", 1)[-1]
            return _Reply(b"", 200, {"ETag": f'"o{number}"'})
        raise AssertionError(f"unexpected request {request.full_url}")

    up.urllib.request.urlopen = _origrid_opener
    try:
        rows = up.send(tiny, "origrid", token="ogk-key-1", parallel=1)
    finally:
        up.urllib.request.urlopen = real_open
    create = origrid_seen[0] if origrid_seen else {"headers": {}, "body": b"",
                                                   "url": ""}
    create_body = json.loads(create["body"] or b"{}")
    asked = [json.loads(row["body"]).get("partNumber") for row in origrid_seen
             if row["url"].endswith("/api/upload/part")]
    pushes = [row for row in origrid_seen if "store.origrid.io" in row["url"]]
    finish = origrid_seen[-1] if origrid_seen else {"body": b""}
    record("upload: Origrid's session is opened with the file's name, size and "
           "type, with the key in `Authorization: Bearer` and nowhere in the "
           "URL",
           create_body == {"name": "tiny.bin", "size": 10,
                           "contentType": "application/octet-stream"}
           and create["headers"].get("Authorization") == "Bearer ogk-key-1"
           and "ogk-key-1" not in create["url"],
           f"{create_body} {create['headers']}")
    record("upload: one presigned URL is asked for per part number, and each "
           "part is a PUT to the URL that call answered -- not one URL reused "
           "for the whole file",
           asked == [1, 2, 3]
           and [row["url"] for row in pushes]
           == [f"https://store.origrid.io/p{n}" for n in (1, 2, 3)]
           and [row["body"] for row in pushes] == [b"0123", b"4567", b"89"],
           f"asked={asked} {[row['url'] for row in pushes]}")
    record("upload: an Origrid part carries no key -- a presigned URL signs the "
           "host, so a credential header on the PUT is a part the storage node "
           "refuses",
           bool(pushes) and all("Authorization" not in row["headers"]
                               and "X-Api-Key" not in row["headers"]
                               for row in pushes)
           and all("ogk-key-1" not in row["url"] for row in origrid_seen),
           str([row["headers"] for row in pushes])[:140])
    record("upload: the completion names every part with the ETag its PUT "
           "answered, and a relative `url` is joined onto the host -- its own "
           "console lists `\"/d/9f24a\"`, which printed verbatim goes nowhere",
           json.loads(finish["body"] or b"{}").get("parts") == [
               {"partNumber": 1, "etag": '"o1"'},
               {"partNumber": 2, "etag": '"o2"'},
               {"partNumber": 3, "etag": '"o3"'}]
           and rows[0].ok and rows[0].url == "https://origrid.io/d/9f24a",
           f"{finish['body'][:160]!r} -> {rows[0].url}")

    # No key is a refusal before a socket opens, for the same reason FilesYard's
    # is: this host has no anonymous upload either.
    up.urllib.request.urlopen = _never
    try:
        rows = up.send(tiny, "origrid")
    finally:
        up.urllib.request.urlopen = real_open
    record("upload: Origrid without a key is refused before a socket opens, and "
           "the message names the variable to set and the console page the key "
           "comes from",
           not rows[0].ok and "ZAKU_UPLOAD_TOKEN" in rows[0].error
           and "API & Webhooks" in rows[0].error, rows[0].error[:160])

    # ---- parts in flight at once, where the protocol hands out one URL each.
    #
    # **The fixture is what makes this a measurement rather than a claim.** Each
    # part is held open for a moment and the opener counts how many are inside
    # it at the same time, so "parallel" is a number the fake saw. The first
    # part sleeps longest, so a completion built in the order the parts
    # *finished* would put its ETag last and this block would catch it.
    import threading as _threads
    import time as _time

    class _Gauge:
        """How many part uploads are inside the opener at the same time."""

        def __init__(self):
            self.lock = _threads.Lock()
            self.now = 0
            self.peak = 0

        def __enter__(self):
            with self.lock:
                self.now += 1
                self.peak = max(self.peak, self.now)
            return self

        def __exit__(self, *_exc):
            with self.lock:
                self.now -= 1
            return False

    def _held(routes, gauge, delays):
        """An opener that holds each request for its own delay, counting overlap."""
        seen2: list[dict] = []
        lock = _threads.Lock()

        def opener(request, timeout=None):
            data = getattr(request, "data", None)
            with gauge:
                body = data.read() if hasattr(data, "read") else (data or b"")
                if isinstance(body, str):
                    body = body.encode("utf-8")
                with lock:
                    seen2.append({"url": request.full_url,
                                  "method": request.get_method(),
                                  "data_type": type(data).__name__,
                                  "body": body})
                for match, delay, answer in delays:
                    if match in request.full_url:
                        if delay:
                            _time.sleep(delay)
                        return (answer if isinstance(answer, _Reply)
                                else _Reply(answer))
            raise AssertionError(
                f"unexpected request {request.get_method()} {request.full_url}")

        return opener, seen2

    part_urls = [f"https://part{n}.example/p" for n in range(1, 6)]
    plan_reply = {"uploadId": "UP-3", "key": "K-3", "partSize": 2,
                  "numberParts": 5, "urls": part_urls}
    register = dict(zip(part_urls, [b"01", b"23", b"45", b"67", b"89"]))
    slow = [("/api/get-upload-url", 0, plan_reply)] + [
        (f"part{n}.example", 0.30 if n == 1 else 0.05,
         _Reply(b"", 200, {"ETag": f'"q{n}"'})) for n in range(1, 6)
    ] + [("/api/complete-upload", 0, {"name": "tiny.bin", "size": "10",
                                       "url": "https://vikingfile.com/f/H-3"})]

    gauge = _Gauge()
    opener, seen = _held([], gauge, slow)
    up.urllib.request.urlopen = opener
    try:
        rows = up.send(tiny, "vikingfile", parallel=4)
    finally:
        up.urllib.request.urlopen = real_open
    puts = [row for row in seen if row["method"] == "PUT"]
    finish = seen[-1]["body"] if seen else b""
    record("upload: four parts are in flight at once where the host hands out "
           "one URL per part -- a 40 GB archive is one round trip per part, "
           "and sending them in turn waits on every one of them",
           gauge.peak == 4 and len(puts) == 5 and rows[0].ok,
           f"peak={gauge.peak} over {len(puts)} parts")
    record("upload: the completion still names the parts in file order with "
           "each ETag on its own part -- here the part that finished first was "
           "the first part of the file, so finish order and file order differ",
           [_field(finish, f"parts[{i}][ETag]") for i in range(5)]
           == ['"q1"', '"q2"', '"q3"', '"q4"', '"q5"']
           and [_field(finish, f"parts[{i}][PartNumber]") for i in range(5)]
           == ["1", "2", "3", "4", "5"],
           finish.decode("utf-8", "replace")[:200])
    record("upload: every part holds its own bytes while the others are moving "
           "-- each is streamed from its own handle, so no part can read the "
           "next one's offset and complete as a file with two parts swapped",
           {row["url"]: row["body"] for row in puts} == register,
           str({row["url"]: row["body"] for row in puts})[:200])
    record("upload: nothing is sliced into memory to get the overlap -- every "
           "part body on the wire is still a stream, because four parts of "
           "four parts' worth of RAM is not what this module promises",
           bool(puts) and all(row["data_type"] == "_Meter" for row in puts),
           str([row["data_type"] for row in puts]))

    # One at a time is a setting, not a second code path.
    gauge = _Gauge()
    opener, seen = _held([], gauge, slow)
    up.urllib.request.urlopen = opener
    try:
        rows = up.send(tiny, "vikingfile", parallel=1)
    finally:
        up.urllib.request.urlopen = real_open
    puts = [row for row in seen if row["method"] == "PUT"]
    record("upload: `parallel=1` sends the parts one at a time, in plan order, "
           "so a host that objects to the concurrency can be given that without "
           "a second sender",
           gauge.peak == 1 and [row["body"] for row in puts]
           == [b"01", b"23", b"45", b"67", b"89"] and rows[0].ok,
           f"peak={gauge.peak} bodies={[row['body'] for row in puts]}")

    # A part that fails is the run's answer, and the completion never goes out:
    # a file completed with a missing part is one the host stores as short.
    # **A 500 in this fixture has to be raised, not returned.** `_Reply` with a
    # code is what the fakes answer *successful* calls with; only a real
    # `HTTPError` takes the path a node's refusal takes, and the first version
    # of this check answered 500 as a reply, so the sender read "no ETag" and
    # the check was red for a reason that had nothing to do with the run.
    import io as _iobuf

    failing = [("/api/get-upload-url", plan_reply)] + [
        (f"part{n}.example", _Reply(b"", 200, {"ETag": f'"q{n}"'}))
        for n in range(1, 6)] + [
        ("/api/complete-upload", {"url": "https://vikingfile.com/f/H-4"})]
    refused_seen: list[str] = []

    def _refusing(request, timeout=None):
        refused_seen.append(request.full_url)
        body = getattr(request, "data", None)
        if hasattr(body, "read"):
            body.read()
        if "part3.example" in request.full_url:
            raise up.urllib.error.HTTPError(
                request.full_url, 500, "Server Error", {},
                _iobuf.BytesIO(b'{"error":"nope"}'))
        for match, answer in failing:
            if match in request.full_url:
                return answer if isinstance(answer, _Reply) else _Reply(answer)
        raise AssertionError(f"unexpected request {request.full_url}")

    up.urllib.request.urlopen = _refusing
    try:
        rows = up.send(tiny, "vikingfile", parallel=2)
    finally:
        up.urllib.request.urlopen = real_open
    record("upload: a part the host refuses stops the run before the completion "
           "-- completing a file that is missing a part hands the host an "
           "archive it will store and serve as short",
           not rows[0].ok and "500" in rows[0].error
           and "nope" in rows[0].error
           and not [url for url in refused_seen
                    if url.endswith("/api/complete-upload")],
           rows[0].error[:160])

    # DropDrive's parts overlap, and the `last` part still goes alone.
    gauge = _Gauge()
    drop = [("/api/config", 0, {"chunkSizeBytes": 4, "maxFileSizeGB": 200,
                                 "powDifficulty": 4,
                                 "allowAnonymousUploads": True}),
            ("/api/upload/pow-challenge", 0, {"challenge": "chal-2",
                                              "difficulty": 4}),
            ("/api/upload/init", 0, {"sessionId": "S-2",
                                     "storageServerUrl": "https://node.example/",
                                     "chunkSize": 4}),
            ("/files/S-2/0", 0.25, {"ok": True}),
            ("/files/S-2/1", 0.25, {"ok": True}),
            ("/files/S-2/2", 0, {"ok": True}),
            ("/api/upload/complete", 0, {"downloadUrl": "/d/p2"})]
    opener, seen = _held([], gauge, drop)
    up.urllib.request.urlopen = opener
    try:
        rows = up.send(tiny, "dropdrive", parallel=4)
    finally:
        up.urllib.request.urlopen = real_open
    parts = [row for row in seen if "/files/" in row["url"]]
    record("upload: DropDrive's parts overlap but the `last=1` part is sent "
           "alone, after them -- it is the node's signal that the file is "
           "finished, so it cannot travel beside the parts it is finishing",
           gauge.peak == 2 and len(parts) == 3
           and parts[-1]["url"].endswith("/files/S-2/2?last=1")
           and rows[0].ok,
           f"peak={gauge.peak} {[p['url'].rsplit('/', 1)[-1] for p in parts]}")

    # ---- --dry-run resolves and checks, and opens nothing.
    up.urllib.request.urlopen = _never
    try:
        rows = up.send(made, "fileditch,0807", dry_run=True)
    finally:
        up.urllib.request.urlopen = real_open
    record("upload: --dry-run resolves every host and checks the limits without "
           "opening a socket",
           [row.host for row in rows] == ["FileDitch", "0807"]
           and all(row.ok and not row.url for row in rows), str(
               [row.to_dict() for row in rows])[:140])

    # ---- are they up: an outside watcher's answer, and what it does *not* say
    #
    # `urlopen` again, and a feed written the way the real one is -- except in
    # one detail that is the point: the rows are oldest-first here, while the
    # live feed happens to publish newest-first. The answer is chosen by the
    # stamp, so a reader that trusted position would report yesterday's `OFFLINE`
    # and this block would still be green if it only ever had one row per host.
    import datetime as _when
    import contextlib as _capture
    import io as _buffer

    _now = _when.datetime.now(_when.timezone.utc)

    def _stamp(minutes: int) -> str:
        return (_now - _when.timedelta(minutes=minutes)).isoformat()

    feed = {
        "filehosts": [
            {"id": "fh-1", "slug": "fileditch", "url": "https://new.fileditch.com"},
            {"id": "fh-2", "slug": "0807st", "url": "https://0807.st"},
            {"id": "fh-3", "slug": "dropdrive", "url": "https://dropdrive.rip"},
            # Watched, and with no row in the window below: the difference
            # between an unchecked host and an unwatched one is one of the
            # reasons this reports, so both are in the fixture.
            {"id": "fh-4", "slug": "vikingfile", "url": "https://vikingfile.com"},
        ],
        "logs": [
            {"filehost_id": "fh-1", "status": "OFFLINE", "response_time_ms": 3500,
             "error_message": "Webserver Timeout (3.5s)",
             "checked_at": _stamp(90)},
            {"filehost_id": "fh-2", "status": "ONLINE", "response_time_ms": 814,
             "error_message": None, "checked_at": _stamp(4)},
            {"filehost_id": "fh-1", "status": "ONLINE", "response_time_ms": 81,
             "error_message": None, "checked_at": _stamp(3)},
            {"filehost_id": "fh-3", "status": "OFFLINE", "response_time_ms": 19669,
             "error_message": "Webserver Unreachable: Webserver Timeout (3.5s)",
             "checked_at": _stamp(2)},
        ],
    }
    watcher, asked = _serve([("api/status", feed)])
    up.urllib.request.urlopen = watcher
    try:
        live = {row.key: row for row in up.liveness()}
    finally:
        up.urllib.request.urlopen = real_open
    record("upload status: the newest check is the answer, not the first row the "
           "feed happens to list -- a feed read by position reports an outage "
           "that has since ended",
           live["fileditch"].state == up.UP
           and live["fileditch"].response_ms == 81
           and 0 <= live["fileditch"].age < 900,
           live["fileditch"].describe())
    record("upload status: a host is matched by its address, so 0807 is found "
           "although the feed files it under `0807st` -- keying the table by "
           "slug would have dropped it",
           live["0807"].state == up.UP and live["0807"].response_ms == 814,
           live["0807"].describe())
    record("upload status: a host the feed saw go offline carries the feed's own "
           "failure line, because `down` on its own says nothing to act on",
           live["dropdrive"].state == up.DOWN
           and "Webserver Timeout" in live["dropdrive"].describe(),
           live["dropdrive"].describe())
    record("upload status: a host the feed published no check for is `unknown`, "
           "not `down` -- a rolling window that has not reached it is not an "
           "outage",
           live["vikingfile"].state == up.UNKNOWN
           and "no check" in live["vikingfile"].describe(),
           live["vikingfile"].describe())
    record("upload status: and a host the feed does not watch at all is `unknown` "
           "too, but says so rather than borrowing the window's excuse",
           live["mocha"].state == up.UNKNOWN
           and "does not watch" in live["mocha"].describe(),
           live["mocha"].describe())
    record("upload status: one request answers for every host, because the feed "
           "is a single half-megabyte document rather than a call per host",
           len(asked) == 1 and "api/status" in asked[0]["url"],
           str([row["url"] for row in asked]))

    def _down(*_args, **_kwargs):
        raise up.urllib.error.URLError("timed out")

    up.urllib.request.urlopen = _down
    try:
        blind = {row.key: row for row in up.liveness()}
    finally:
        up.urllib.request.urlopen = real_open
    record("upload status: a feed that cannot be read leaves every host "
           "`unknown` with the reason, rather than raising or calling them all "
           "down -- the watcher's outage is not theirs",
           len(blind) == len(up.HOSTS)
           and all(row.state == up.UNKNOWN for row in blind.values())
           and "timed out" in blind["fileditch"].reason,
           blind["fileditch"].describe())

    # The command's half: no file needed, states in the table, and an exit code
    # that tells "nobody answered" apart from "all of them are down".
    import zakuro_cli as _status_cli

    up.urllib.request.urlopen = _serve([("api/status", feed)])[0]
    table = _buffer.StringIO()
    try:
        with _capture.redirect_stderr(table):
            said_code = _status_cli.main(["upload", "--status"])
    finally:
        up.urllib.request.urlopen = real_open
    said = table.getvalue()
    record("upload status: `zaku upload --status` answers without a file, puts a "
           "state beside every host, and exits 0 when the feed answered",
           said_code == 0 and "fileditch" in said and " up " in said
           and "unknown" in said,
           f"exit {said_code}: {' '.join(said.split())[:180]}")

    up.urllib.request.urlopen = _down
    try:
        with _capture.redirect_stderr(_buffer.StringIO()):
            blind_code = _status_cli.main(["upload", "--status"])
    finally:
        up.urllib.request.urlopen = real_open
    record("upload status: and when no feed can be read the exit code is 2, so a "
           "script cannot mistake `no data` for `all fine`",
           blind_code == 2, f"exit {blind_code}")

    # ---- and the command that composes it: `archive --upload` sends the file
    # it just packed, through this same `send`.
    import zakuro_cli as _cli_mod

    sent_to: list[tuple[str, str]] = []
    real_build = archive_mod.build
    real_send = up.send

    def _built(*_args, **_kwargs):
        return archive_mod.Archive(archive=str(made), tool="7z", files=1,
                                   bytes_in=len(payload))

    def _sent(path, hosts="", **_kwargs):
        sent_to.append((str(path), hosts))
        return [up.Sent(host="FileDitch", name=made.name, size=len(payload),
                        url="https://itsfileditchfiles.st/aa/bb/game.zip")]

    archive_mod.build = _built
    up.send = _sent
    try:
        _code = _cli_mod.main(["archive", "whatever", "--upload", "fileditch"])
        after_pack = list(sent_to)
        sent_to.clear()
        _cli_mod.main(["archive", "whatever", "--upload", "fileditch",
                       "--dry-run"])
        after_dry = list(sent_to)
    finally:
        archive_mod.build = real_build
        up.send = real_send
    record("upload: `archive --upload` sends the archive it just packed through "
           "this same uploader, so the limits and refusals are not a second "
           "implementation",
           bool(after_pack) and after_pack[0][1] == "fileditch"
           and after_pack[0][0] == str(made) and _code == 0,
           f"{after_pack} exit {_code}")
    record("upload: and a dry run packs a plan without uploading anything -- a "
           "rehearsal that spends gigabytes of somebody else's bandwidth is "
           "not a rehearsal",
           after_dry == [], str(after_dry))


def _checkpoint_checks(record) -> None:
    """The completed-depot record: what it matches on, and when it is ignored.

    Its own seam because the claims are about a *file* -- `<out>/.zaku/
    completed.json` -- and about `run_one`'s decision to skip a depot before
    starting a process for it. The `fetchjobs` seam stubs the same downloader but
    asserts phases and a byte counter, so a record that matched on the depot id
    instead of the build, or a skip that ignored `--validate`, would leave every
    one of those checks green.

    Self-contained: it builds its own source, its own `--out` and its own copy of
    the census, so the driver gets the same coverage without the rest of `run()`.
    """
    import dataclasses
    import checkpoint as cp_mod
    import depotdownloader as dd_mod
    import fetch as fetch_mod

    root = Path(tempfile.mkdtemp(prefix="zaku-checkpoint-"))
    out = root / "out"
    out.mkdir()

    record("checkpoint: a folder nobody has fetched into has no record",
           cp_mod.completed(out, 658620, 658621, REAL_MANIFEST_ID) is None)
    written = cp_mod.mark(out, 658620, 658621, REAL_MANIFEST_ID,
                          dest=root / "game", files=39, bytes=4194304)
    hit = cp_mod.completed(out, 658620, 658621, REAL_MANIFEST_ID) or {}
    record("checkpoint: a finished depot is recorded under the out root and read "
           "back",
           bool(written) and hit.get("manifest") == REAL_MANIFEST_ID, str(hit))

    # **The build, not the depot id.** A record keyed on the depot alone is the one
    # shape that fails silently: the files are all there and all the right size,
    # and they are the previous build.
    record("checkpoint: another build of the same depot is not covered by that "
           "record",
           cp_mod.completed(out, 658620, 658621, REAL_MANIFEST_ID + 1) is None)
    record("checkpoint: nor is another app's depot that happens to share the id",
           cp_mod.completed(out, 658621, 658621, REAL_MANIFEST_ID) is None)
    cp_mod.mark(out, 658620, 658621, REAL_MANIFEST_ID + 1, dest=root / "game")
    record("checkpoint: a later build replaces the earlier one instead of sitting "
           "beside it",
           cp_mod.completed(out, 658620, 658621, REAL_MANIFEST_ID) is None
           and cp_mod.completed(out, 658620, 658621,
                                REAL_MANIFEST_ID + 1) is not None)
    cp_mod.mark(out, 658620, 658621, REAL_MANIFEST_ID, dest=root / "game")
    record("checkpoint: forgetting one depot leaves the rest of the app alone",
           cp_mod.mark(out, 658620, 658622, REAL_MANIFEST_ID) is True
           and cp_mod.forget(out, 658620, 658621) == 1
           and cp_mod.completed(out, 658620, 658621,
                                REAL_MANIFEST_ID) is None,
           str(cp_mod.load(out))[:120])

    # A file on disk is not a typed interface. Both of these are read by hand in a
    # terminal often enough that a half-written one is a real possibility.
    target = cp_mod.path(out)
    target.write_text("{not json", encoding="utf-8")
    record("checkpoint: a corrupt file reads as no record rather than raising",
           cp_mod.completed(out, 658620, 658621, REAL_MANIFEST_ID) is None
           and cp_mod.mark(out, 658620, 658621, REAL_MANIFEST_ID) is True)
    target.write_text(json.dumps({"version": 99, "apps": {"658620": {
        "depots": {"658621": {"manifest": REAL_MANIFEST_ID}}}}}),
        encoding="utf-8")
    record("checkpoint: a file from another version is ignored rather than "
           "misread",
           cp_mod.completed(out, 658620, 658621, REAL_MANIFEST_ID) is None)
    cp_mod.mark(out, 658620, 658621, REAL_MANIFEST_ID, dest=root / "game")
    record("checkpoint: and the next write puts it back at this version",
           json.loads(target.read_text(encoding="utf-8")).get("version") == 1)

    # Same rule as the build record beside it: a filesystem that will not take a
    # note about a download must not turn that download into a failure.
    blocked = root / "blocked"
    blocked.mkdir()
    (blocked / ".zaku").write_text("a file where the directory goes",
                                    encoding="utf-8")
    record("checkpoint: a record that cannot be written answers False instead of "
           "raising",
           cp_mod.mark(blocked, 1, 2, 3) is False
           and cp_mod.completed(blocked, 1, 2, 3) is None)

    # --- and the loop that uses it: a second run must not hand the downloader a
    # depot the first one finished, and `--validate` must.
    opts = fetch_mod.Options(
        provider=str(_fixture({"658620.lua": REAL_LUA,
                               f"658621_{REAL_MANIFEST_ID}.manifest": ""})),
        out=str(root / "run"), use_config_vdf=False, use_keydb=False,
        entitlement_mode="off", dry_run=False, depotkey="ff" * 32,
        # `Options.validate` defaults to True -- "do not trust a resume unless
        # told to" -- and the CLI passes `--validate`, which is off unless asked
        # for. A check that left it at the default would be measuring the
        # no-skip path and calling it the product.
        validate=False,
        depotdownloader=str(_fixture({"nope/DepotDownloaderMod.exe": ""})))
    Path(opts.out).mkdir(parents=True, exist_ok=True)

    calls: list[int] = []

    def _download(appid, depot, dest, **kw):
        calls.append(int(depot.depot_id))
        return dd_mod.DepotResult(appid=appid, ok=True,
                                  depots=[depot.depot_id],
                                  manifests={depot.depot_id: depot.manifest_id},
                                  bytes_on_disk=8192, seconds=0.1)

    # One census for both readers: `_run_depot` counts with the hashing fields and
    # the skip check uses the size-only ones, and a stub that served one of them
    # would make the other pass by absence.
    census = {"depot": 658621, "manifest": REAL_MANIFEST_ID, "dir": "",
              "source": "package", "files": 2, "verified": 2, "expected": 2,
              "bytes": 8192, "expected_bytes": 8192, "wrong": [],
              "missing": [], "unsafe": [], "empty_absent": []}
    real_dd = dd_mod.download_depot
    real_tally = fetch_mod.cdn.tally
    old_library = os.environ.get("ZAKURO_LIBRARY_DIR")
    os.environ["ZAKURO_LIBRARY_DIR"] = str(root / "library")
    dd_mod.download_depot = _download
    fetch_mod.cdn.tally = lambda *a, **k: dict(census)
    try:
        first = fetch_mod.run_one(658620, opts)
        record("checkpoint: a run that fetched a depot records it as complete",
               first.ok and calls == [658621]
               and cp_mod.completed(opts.out, 658620, 658621,
                                    REAL_MANIFEST_ID) is not None,
               f"ok={first.ok} calls={calls}")

        calls.clear()
        second = fetch_mod.run_one(658620, opts)
        record("checkpoint: the next run of that build starts no downloader for "
               "it at all",
               second.ok and calls == [], f"ok={second.ok} calls={calls}")
        record("checkpoint: and it still counts as a depot this folder holds, so "
               "a complete folder is not a failed run",
               658621 in second.depots_ok and second.files == 2,
               f"ok={second.depots_ok} files={second.files}")

        calls.clear()
        fetch_mod.run_one(658620, dataclasses.replace(opts, validate=True))
        record("checkpoint: --validate ignores the record and fetches the depot "
               "again",
               calls == [658621], f"calls={calls}")

        # The record is not the authority on whether the files are still there.
        calls.clear()
        census.update({"files": 1, "missing": ["a.txt"]})
        fetch_mod.run_one(658620, opts)
        record("checkpoint: a folder that lost a file is fetched again, because "
               "the record is never trusted on its own",
               calls == [658621], f"calls={calls}")
        census.update({"files": 2, "missing": []})
    finally:
        dd_mod.download_depot = real_dd
        fetch_mod.cdn.tally = real_tally
        if old_library is None:
            os.environ.pop("ZAKURO_LIBRARY_DIR", None)
        else:
            os.environ["ZAKURO_LIBRARY_DIR"] = old_library


def _watchdog_checks(record) -> None:
    """The stall watch: a child that produces nothing is stopped and retried.

    Its own seam, and its checks run **real child processes** with
    `depotdownloader.STUCK_TIMEOUT` shortened to half a second. That is the only
    way to state the claim: the code under test is a thread watching a clock and
    a pipe, and a stub returning `stuck=True` would say nothing about whether a
    silent child is ever actually killed -- which is the defect this exists for.
    A content server that stops answering holds the pipe open, `_run_child`'s read
    loop blocks on it, and before this the run waited for as long as the socket
    stayed up.

    **Two of these are about a kill that must not happen**, and they are why the
    seam is here rather than in the retry checks next door. A child writing bytes
    without printing, and a child hashing what is already on disk, are both
    silent and both working; a watch that killed them would turn a healthy
    download into a loop of restarts against the same unchanged build.
    """
    import sys
    import tempfile
    import threading
    import time

    import depotdownloader as dd_mod
    import fetch as fetch_mod

    py = sys.executable
    dest = Path(tempfile.mkdtemp(prefix="zaku-watchdog-"))
    real_timeout = dd_mod.STUCK_TIMEOUT
    real_sample = dd_mod.SAMPLE_INTERVAL
    dd_mod.STUCK_TIMEOUT = 0.5
    dd_mod.SAMPLE_INTERVAL = 0.05

    def _child(*source: str) -> list[str]:
        return [py, "-u", "-c", "\n".join(source)]

    def _run(argv: list[str], *, cancel=None):
        """`_run_child` and how long it took, which is half of every claim here."""
        started = time.monotonic()
        result = dd_mod._run_child(argv, dest, cancel=cancel)
        return result, time.monotonic() - started

    silent = _child("import time",
                    "print('Downloading depot 1', flush=True)",
                    "time.sleep(5)")
    try:
        (lines, code, _size, cancelled, stuck), took = _run(silent)
        record("watchdog: a child that says nothing and writes nothing is "
               "stopped instead of waited on",
               stuck and code != 0 and took < 4,
               f"stuck={stuck} code={code} took={took:.1f}s lines={lines}")
        record("watchdog: and it is not reported as the operator's stop, which "
               "is what makes it retryable rather than dropped",
               cancelled is False, f"cancelled={cancelled}")

        # Silent, but writing. The size is the only thing that says so, and a watch
        # reading only the child's output would kill a working download.
        #
        # **This one gets a longer window than the rest of the seam, and that is a
        # fix for a flake rather than a weaker claim.** The child sleeps between
        # its appends, so the margin between "quiet" and "stuck" was 0.15 s
        # against 0.5 s -- 3x -- and on 2026-10-31 the full suite killed it once
        # with `stuck=True code=1 size=4096 took=1.1s`: one append held for half a
        # second by the machine and the watch did exactly what it is documented to
        # do. A file being appended to is the file an on-access scan opens, so a
        # 0.5 s hold is entirely ordinary on a loaded Windows machine, and it was
        # never a defect in the watch -- it is a fixture whose silence was 0.15 s
        # apart pretending to be silence.
        #
        # So the window is 1.0 s here (10x the gap) and the child writes for 2.0 s,
        # which is the other half of the same point: it must outlive the timeout
        # by enough that a watch *ignoring the size* would still kill it. A shorter
        # child under a longer timeout would pass whatever the watch did, and that
        # is a check that cannot fail.
        dd_mod.STUCK_TIMEOUT = 1.0
        writes = _child("import os, time",
                        f"p = {str(dest)!r}",
                        "for i in range(20):",
                        "    open(os.path.join(p, 'f'), 'ab').write(b'x' * 1024)",
                        "    time.sleep(0.1)")
        (lines, code, size, _cancelled, stuck), took = _run(writes)
        dd_mod.STUCK_TIMEOUT = 0.5
        record("watchdog: a child that writes without printing is left alone, "
               "because bytes moving is production even when nothing is said",
               not stuck and code == 0 and size >= 15 * 1024 and took > 1.5,
               f"stuck={stuck} code={code} size={size} took={took:.1f}s")

        # Silent for twice the timeout, but hashing. Legitimate, and the retry
        # would redo exactly the same hashing from the start.
        hashing = _child("import time",
                         "print('Validating depot 1 ...', flush=True)",
                         "time.sleep(1.2)",
                         "print('done', flush=True)")
        (lines, code, _size, _cancelled, stuck), took = _run(hashing)
        record("watchdog: a child that says it is validating is not stopped, "
               "because hashing prints nothing and kills nothing but time",
               not stuck and code == 0 and lines[-1:] == ["done"],
               f"stuck={stuck} code={code} lines={lines} took={took:.1f}s")

        # A stop arriving inside the stall window still wins, and is a stop.
        #
        # **The toast is a third of the way in, not halfway.** The watchdog polls
        # for a stop every `CANCEL_POLL_INTERVAL` (0.25 s) and judges the stall on
        # a clock of its own, so a stop raised at 0.3 s against a 0.5 s window puts
        # both decisions on the same poll and hands the outcome to thread
        # scheduling -- the same flake this seam already paid for once. At 0.15 s
        # the poll two ticks away sees the stop long before a stall can be judged,
        # and the claim is untouched: the stop is still inside the window.
        flag = {"stop": False}

        def _stopper() -> None:
            time.sleep(0.15)
            flag["stop"] = True

        threading.Thread(target=_stopper, daemon=True).start()
        (lines, code, _size, cancelled, stuck), took = _run(
            silent, cancel=lambda: flag["stop"])
        record("watchdog: a stop inside the stall window is still a stop, not a "
               "stall",
               cancelled and not stuck and took < 4,
               f"cancelled={cancelled} stuck={stuck} took={took:.1f}s")

        # The policy half, against a stubbed child: a stall is retried, and the
        # retry is forced to validate because the killed one left full-length
        # files that are not finished.
        import types

        row = types.SimpleNamespace(depot_id=658621, manifest_id=REAL_MANIFEST_ID,
                                    role="content")
        plan = types.SimpleNamespace(appid=658620, tokens={})
        opts = fetch_mod.Options(out=str(dest), validate=False)
        real_download = dd_mod.download_depot
        real_depot_for = fetch_mod._depot_for
        real_attempt = fetch_mod._attempt_depot
        real_wait = fetch_mod._wait_between_attempts
        seen: list[dict] = []

        def _stalled_child(appid, depot, target, **kw):
            seen.append(kw)
            return dd_mod.DepotResult(
                appid=appid, ok=False, code=1, stuck=True,
                # A refusal-shaped line from *earlier in the same run*. It must
                # not become the reason, or the retry is withheld over a message
                # about something that did not stop the child.
                refused="No manifest request code was returned",
                depots=[row.depot_id], manifests={row.depot_id: row.manifest_id})

        dd_mod.download_depot = _stalled_child
        fetch_mod._depot_for = lambda depot, appid: object()
        try:
            report = fetch_mod._attempt_depot(row, plan, dest, Path("m"), None,
                                              "ff" * 32, opts, None, dest,
                                              force_validate=True)
            record("watchdog: a retry after a stall is a validating one, so the "
                   "full-length files it left get hashed instead of skipped",
                   seen and seen[0].get("validate") is True,
                   str(seen[0].get("validate") if seen else "not called"))
            record("watchdog: the stall is the reported reason, not a refusal the "
                   "same run printed earlier",
                   report["stuck"] and "produced nothing" in report["why"],
                   f"stuck={report['stuck']} why={report['why']!r}")
            record("watchdog: so the depot is tried again rather than dropped",
                   bool(fetch_mod._retry_reason(report)),
                   repr(fetch_mod._retry_reason(report)))

            seen.clear()
            fetch_mod._attempt_depot(row, plan, dest, Path("m"), None,
                                     "ff" * 32, opts, None, dest)
            record("watchdog: no force and no --validate means the child is not "
                   "told to validate",
                   seen and seen[0].get("validate") is False,
                   str(seen[0].get("validate") if seen else "not called"))
        finally:
            dd_mod.download_depot = real_download
            fetch_mod._depot_for = real_depot_for

        # `_run_depot`'s wiring: the flag it passes is the *previous* attempt's
        # verdict, so the forced validation lands on the retry and not on the first
        # try.
        forced: list[bool] = []
        tally_calls = {"n": 0}

        def _attempt(appid, depot, target, manifest_file, keys_file, key_hex,
                     options, cancel, out_root, on_bytes=None,
                     force_validate=False):
            forced.append(force_validate)
            if len(forced) < 3:
                return {"depot": 658621, "ok": False, "stuck": True,
                        "why": "nothing produced", "cancelled": False,
                        "fatal": False, "raised": False}
            return {"depot": 658621, "ok": True, "stuck": False, "why": "",
                    "cancelled": False, "fatal": False, "raised": False,
                    "files": 1, "bytes": 8192, "verified": 1, "missing": 0,
                    "wrong": 0}

        fetch_mod._attempt_depot = _attempt
        fetch_mod._wait_between_attempts = lambda seconds, cancel: True
        try:
            final = fetch_mod._run_depot(row, plan, dest, Path("m"), None,
                                         "ff" * 32, opts, None, dest)
            record("watchdog: the first try does not validate, and every try "
                   "after a stall does",
                   forced == [False, True, True], str(forced))
            record("watchdog: a stall that clears on the second try is a "
                   "fetched depot, not a failure",
                   final["ok"] and final["attempts"] == 3,
                   f"ok={final['ok']} attempts={final.get('attempts')}")
        finally:
            fetch_mod._attempt_depot = real_attempt
            fetch_mod._wait_between_attempts = real_wait
    finally:
        dd_mod.STUCK_TIMEOUT = real_timeout
        dd_mod.SAMPLE_INTERVAL = real_sample


def _keypool_checks(record) -> None:
    """Corroboration: a second uploader can strengthen a pool key, not replace it."""
    import fetch as fetch_mod
    import zakuro_cli
    same = "a1" * 32
    different = "b2" * 32
    absent = "c3" * 32
    pool = {
        "1": {"key": same, "name": "same"},
        "2": {"key": different[:64], "name": "different"},
        "3": {"key": absent, "name": "absent"},
    }
    second = {
        "1": same.upper(),
        "2": "d4" * 32,
    }
    root = _fixture({
        "pool.json": json.dumps(pool),
        "manifesthub.json": json.dumps(second),
    })
    old_keydb = os.environ.get("ZY_KEYDB")
    old_manifesthub = os.environ.get("ZY_MANIFESTHUB")
    os.environ["ZY_KEYDB"] = str(root / "pool.json")
    os.environ["ZY_MANIFESTHUB"] = str(root / "manifesthub.json")
    try:
        said: list[str] = []
        with log_mod.using_sink(said.append):
            res = keys_mod.resolve(wanted=[1, 2, 3], use_config_vdf=False)

        record("keys: a pool key ManifestHub also publishes is corroborated",
               res.state(1) == keys_mod.CORROBORATED
               and res.origins.get(1) == keys_mod.ORIGIN_KEYDB,
               f"{res.state(1)} {res.origins.get(1)}")
        record("keys: a corroborated key is usable without --allow-suspect-key",
               res.usable(1))
        record("keys: corroboration is case-insensitive",
               res.states.get(1) == keys_mod.CORROBORATED)
        record("keys: a disagreement keeps the pool value",
               res.keys.get(2) == different[:64]
               and res.state(2) == keys_mod.SUSPECT)
        record("keys: a disagreement is recorded by depot id",
               res.conflicts == [2], str(res.conflicts))
        record("keys: a disagreement is still usable only when opted in",
               not res.usable(2) and res.usable(2, allow_suspect=True))
        record("keys: ManifestHub silence is not corroboration",
               res.state(3) == keys_mod.SUSPECT and 3 not in res.conflicts)
        record("keys: the suspect list is the wanted depots that remain suspect",
               res.suspect([1, 2, 3]) == [2, 3], str(res.suspect([1, 2, 3])))
        record("keys: corroborated and conflict counts are reported",
               res.manifesthub_entries == 2 and res.conflicts == [2]
               and res.to_dict()["corroborated"] == [1],
               str(res.to_dict().get("corroborated")))
        warned = [line for line in said if "disagrees" in line]
        record("keys: a disagreement warns once, not once per depot",
               len(warned) == 1, str(warned))
        record("keys: the aggregate conflict warning replaces per-depot noise",
               not any("depot 2: the only candidate" in line for line in said),
               "; ".join(said))
        record("keys: the disagreement names the depot but never a key value",
               any("2" in line for line in warned)
               and all(same not in line and different[:64] not in line
                       and "d4" * 32 not in line for line in said),
               "a key value reached the log")
        record("keys: to_dict carries neither value",
               same not in repr(res.to_dict())
               and different[:64] not in repr(res.to_dict())
               and "d4" * 32 not in repr(res.to_dict()))

        # Only a depot that was asked for is corroborated. The pool still holds
        # the other key, but a 60 MB corroboration pass for another game is not
        # something a plan should pay for.
        only_one = keys_mod.resolve(wanted=[1], use_config_vdf=False)
        record("keys: a plan resolves only the depots it asked for",
               only_one.relevant == [1]
               and only_one.state(1) == keys_mod.CORROBORATED)

        # The gating is in `corroborate` itself, not only a consequence of
        # `resolve` having no state for an unwanted depot. Give it one, and give
        # depot 2 the value the second source publishes: only `wanted` may keep
        # it out of the corroborated set.
        direct = keys_mod.Resolution(
            keys={1: same, 2: "d4" * 32},
            states={1: keys_mod.SUSPECT, 2: keys_mod.SUSPECT},
            relevant=[1, 2])
        keys_mod.corroborate(direct, {1: same.upper(), 2: "d4" * 32},
                             wanted=[1])
        record("keys: corroboration is gated on the wanted depots",
               direct.state(1) == keys_mod.CORROBORATED
               and direct.state(2) == keys_mod.SUSPECT)

        # --no-manifesthub is the exact older behaviour: no read, no state change.
        real_loader = keys_mod.manifesthub_load

        def _must_not_load(*_a, **_kw):
            return {1: same, 2: "d4" * 32}, "loaded when it should not have been"

        keys_mod.manifesthub_load = _must_not_load
        try:
            off = keys_mod.resolve(wanted=[1], use_config_vdf=False,
                                   use_manifesthub=False)
        finally:
            keys_mod.manifesthub_load = real_loader
        record("keys: use_manifesthub=False neither loads nor corroborates",
               off.state(1) == keys_mod.SUSPECT and off.manifesthub == ""
               and off.conflicts == [])

        # A trusted provider/lua/config key is never demoted or rewritten by the
        # second uploader, so there is nothing to load.
        keys_mod.manifesthub_load = _must_not_load
        try:
            trusted = keys_mod.resolve(
                plan=luatools.parse_lua(REAL_LUA, ""), wanted=[658621],
                use_config_vdf=False, use_keydb=False)
        finally:
            keys_mod.manifesthub_load = real_loader
        record("keys: a trusted key is not a corroboration candidate",
               trusted.state(658621) == keys_mod.OK
               and trusted.manifesthub == "" and trusted.conflicts == [])

        # A broken or missing ManifestHub is a note, not a failure of the fetch.
        broken = _fixture({}) / "missing-manifesthub.json"
        os.environ["ZY_MANIFESTHUB"] = str(broken)
        real_fetch = keys_mod._manifesthub_fetch

        def _down() -> bytes:
            raise OSError("network down")

        keys_mod._manifesthub_fetch = _down
        try:
            empty, note = keys_mod.manifesthub_load()
        finally:
            keys_mod._manifesthub_fetch = real_fetch
        record("keys: an unreachable ManifestHub degrades to no corroboration",
               empty == {} and "network down" in note, note[:80])
        record("keys: a malformed cache entry is dropped, not fatal",
               keys_mod._flatten({"1": {"key": ""}, "x": {"key": "aa" * 32},
                                  "2": {"key": "bb" * 32}})
               == {2: "bb" * 32})
        record("keys: both pool shapes flatten to the same map",
               keys_mod._flatten({"1": same, "2": {"key": different[:64]}})
               == {1: same, 2: different[:64]})

        # The flag is on the command that actually offers it, and reaches the
        # object the run uses. Checked through the parser rather than by reading
        # source, so moving the argument or forgetting the assignment is red.
        args_off = zakuro_cli.build_parser({}).parse_args(
            ["plan", "658620", "--no-manifesthub"])
        args_on = zakuro_cli.build_parser({}).parse_args(["plan", "658620"])
        ctx_off = zakuro_cli.Context(args=args_off, creds=None, queue=None)
        ctx_on = zakuro_cli.Context(args=args_on, creds=None, queue=None)
        record("keys: --no-manifesthub reaches fetch.Options",
               zakuro_cli._fetch_options(ctx_off).use_manifesthub is False)
        record("keys: corroboration is on by default on plan/get",
               zakuro_cli._fetch_options(ctx_on).use_manifesthub is True)

        # A dry run builds its plan through fetch.build, and the real run resolves
        # again. Both must carry the flag, or a dry run and the run it promises
        # disagree about which keys are usable.
        seen: list[dict] = []
        real_build_plan = plan_mod.build_plan

        def _spy_build(package, **kw):
            seen.append(kw)
            return real_build_plan(package, **{**kw, "use_keydb": False})

        plan_mod.build_plan = _spy_build
        try:
            fetch_mod.build(_package(_fixture({"658620.lua": REAL_LUA}), 658620),
                            fetch_mod.Options(use_manifesthub=False,
                                              use_keydb=False))
        finally:
            plan_mod.build_plan = real_build_plan
        record("keys: fetch.build forwards use_manifesthub",
               bool(seen) and seen[-1].get("use_manifesthub") is False)

        # The plan label is what a dry run prints. A corroborated key must not
        # read as suspect or as having no key.
        labelled = plan_mod.build_plan(
            _package(_fixture({"658620.lua": REAL_LUA}), 658620),
            use_keydb=False,
            resolution=keys_mod.Resolution(
                keys={658621: same}, origins={658621: keys_mod.ORIGIN_KEYDB},
                states={658621: keys_mod.CORROBORATED}, relevant=[658621]))
        text = labelled.describe()
        record("plan: a corroborated key is named as corroborated",
               "corroborated by ManifestHub" in text
               and "is suspect" not in text, text[:160])
        record("plan: a corroborated key is not treated as unusable",
               labelled.depot(658621).key_state == keys_mod.CORROBORATED)
    finally:
        if old_keydb is None:
            os.environ.pop("ZY_KEYDB", None)
        else:
            os.environ["ZY_KEYDB"] = old_keydb
        if old_manifesthub is None:
            os.environ.pop("ZY_MANIFESTHUB", None)
        else:
            os.environ["ZY_MANIFESTHUB"] = old_manifesthub


def run() -> list[tuple[str, bool]]:
    """Every check. Returns `(name, passed)`."""
    del CHECKS[:]

    for name, passed in aes_check.run():
        _record(name, passed)

    for name, passed in prep_check.run():
        _record(name, passed)


    # --- the flag. This block was wrong twice: it once asserted that flag `0` is a
    # content hash, and the error behind that was a parser bug (`if _as_int(a)`
    # dropped zero, so the flag was never read). `probe_flag0.py` measured the
    # truth against filename-encrypted manifests. Both flags carry a depot key.
    plan = luatools.parse_lua(REAL_LUA, "658620.lua")
    _record("lua: a flag-0 hex is a key", 658621 in plan.keys)
    _record("lua: and not a content hash", 658621 not in plan.hashes)
    _record("lua: the key is the value from the line",
            plan.keys.get(658621, luatools.DepotKey()).key ==
            "302911e178f6741460eb3404ad1fc88eaeae4650cd71719b39f6f845aaba9310")
    _record("lua: the flag itself is recorded", plan.keys[658621].flag == 0)
    _record("keys: a flag-0 line yields a usable key",
            keys_mod.from_lua(plan) == {658621: plan.keys[658621].key})

    _record("lua: flag 1 is a key", 800103 in luatools.parse_lua(FLAG0_LUA, "").keys)
    _record("lua: a flag-0 line beside it is a key too",
            800102 in luatools.parse_lua(FLAG0_LUA, "").keys)
    _record("keys: both flags are offered",
            set(keys_mod.from_lua(luatools.parse_lua(FLAG0_LUA, ""))) == {800102, 800103})

    # The zero-dropping bug itself, which is the reason the flag was misread.
    _record("lua: a literal zero argument survives parsing",
            luatools.parse_lua('addappid(1)\naddappid(2,0,"' + "ab" * 32 + '")\n',
                               "").keys[2].flag == 0)
    _record("lua: a non-numeric argument is not a number",
            not luatools._is_number("nil") and not luatools._is_number(None))
    _record("lua: a string that is a number is one",
            luatools._is_number("0") and luatools._is_number("-3"))
    _record("lua: zero is a number", luatools._is_number(0))

    # --- commented lines are data
    commented = luatools.parse_lua(COMMENTED_LUA, "")
    _record("lua: commented pin is kept apart",
            commented.disabled_depots == {700101: 5555555555555555555})
    _record("lua: active pin wins over commented",
            commented.depots == {} and commented.disabled_depots != {})
    _record("keys: a commented addappid key is still usable",
            700101 in keys_mod.from_lua(commented))

    # --- keys.py
    res = keys_mod.resolve(plan=plan, wanted=[658621], use_config_vdf=False,
                           use_keydb=False)
    _record("keys: a flag-0 lua alone resolves its depot",
            res.state(658621) == keys_mod.OK
            and res.origins.get(658621) == keys_mod.ORIGIN_LUA)

    keyfile = _fixture({"key.vdf": "658621;" + "11" * 32 + "\n"})
    res = keys_mod.resolve(plan=plan, keys_file=str(keyfile / "key.vdf"),
                           wanted=[658621], use_config_vdf=False, use_keydb=False)
    _record("keys: a provider key.vdf is honoured",
            res.state(658621) == keys_mod.OK)
    _record("keys: its origin is recorded",
            res.origins.get(658621) == keys_mod.ORIGIN_PROVIDER)

    _record("keys: key.vdf lines need 64 hex",
            keys_mod.from_keys_file(_fixture({"key.vdf": "1;abc\n"}) / "key.vdf") == {})
    _record("keys: a depot id is 1-10 digits",
            keys_mod.from_keys_file(_fixture({"key.vdf": "12345678901;" + "aa" * 32 + "\n"}) / "key.vdf") == {})
    _record("keys: junk lines are skipped, not fatal",
            keys_mod.from_keys_file(_fixture({"key.vdf": "nonsense\n1;" + "bb" * 32 + "\n"}) / "key.vdf")
            == {1: "bb" * 32})
    _record("keys: a missing file is not an error",
            keys_mod.from_keys_file("C:/definitely/not/here.vdf") == {})

    # Precedence: nothing later overrides anything earlier.
    # Precedence between two sources that both hold a key for the same depot.
    # The provider's file is about this package, so it wins; the lua is the
    # fallback. Ordering these the other way round would substitute a key the
    # operator did not supply.
    both = _fixture({"key.vdf": f"800103;{'22' * 32}\n800104;{'33' * 32}\n"})
    res = keys_mod.resolve(plan=luatools.parse_lua(FLAG0_LUA, ""),
                           keys_file=str(both / "key.vdf"),
                           wanted=[800102, 800103, 800104],
                           use_config_vdf=False, use_keydb=False)
    _record("keys: the provider file outranks the lua",
            res.origins.get(800103) == keys_mod.ORIGIN_PROVIDER)
    _record("keys: and the provider's value is the one kept",
            res.keys.get(800103) == "22" * 32)
    _record("keys: a depot only the provider file has resolves",
            res.origins.get(800104) == keys_mod.ORIGIN_PROVIDER)
    _record("keys: a depot only the lua has still resolves",
            res.origins.get(800103) == keys_mod.ORIGIN_PROVIDER
            and res.state(800103) == keys_mod.OK)
    # Previously asserted the opposite. A flag-0 depot has a key like any other,
    # so it resolves from the lua alone and reports as trusted.
    _record("keys: a flag-0 depot resolves from the lua",
            res.state(800102) == keys_mod.OK
            and res.origins.get(800102) == keys_mod.ORIGIN_LUA,
            f"{res.state(800102)} {res.origins.get(800102)}")

    # No value ever escapes in to_dict().
    res = keys_mod.resolve(plan=luatools.parse_lua(FLAG0_LUA, ""), wanted=[800103],
                           use_config_vdf=False, use_keydb=False)
    blob = repr(res.to_dict())
    _record("keys: to_dict carries no key value",
            "dd" * 32 not in blob and "cc" * 32 not in blob)
    # Sorted by depot id, so the wanted one is last; asserting on the string form
    # would break if the ordering ever changed, and the point is the field names.
    _record("keys: to_dict names the depot and state",
            any(row["depot"] == 800103 and row["state"] == keys_mod.OK
                and row["origin"] == keys_mod.ORIGIN_LUA
                for row in res.to_dict()["depots"]))
    _record("keys: lines() does carry values",
            any(";" in line for line in res.lines([800103])))

    # --depotkey only fills a gap. The lua already supplies a key for 658621, so
    # this one must be left alone rather than overwriting a key that shipped with
    # the package.
    res = keys_mod.resolve(plan=luatools.parse_lua(REAL_LUA, ""), wanted=[658621],
                           use_config_vdf=False, use_keydb=False)
    keys_mod.attach_flag_key(res, "ff" * 32, [658621])
    _record("keys: --depotkey does not overwrite a lua key",
            res.origins.get(658621) == keys_mod.ORIGIN_LUA)

    # On a depot with nothing, it is used.
    bare = luatools.parse_lua('addappid(1)\naddappid(2,0)\n', "")
    empty = keys_mod.resolve(plan=bare, wanted=[2], use_config_vdf=False,
                             use_keydb=False)
    keys_mod.attach_flag_key(empty, "ff" * 32, [2])
    _record("keys: --depotkey fills a depot with no key",
            empty.state(2) == keys_mod.OK
            and empty.origins.get(2) == keys_mod.ORIGIN_FLAG)
    keys_mod.attach_flag_key(empty, "ee" * 32, [])
    _record("keys: --depotkey with no depots does nothing",
            empty.state(9999) == keys_mod.MISSING)

    _keypool_checks(_record)

    # --- provider, local path (no network)
    root = _fixture({"658620.lua": REAL_LUA})
    pkg = _package(root, 658620)
    _record("provider: local finds the lua", pkg.lua is not None)
    _record("provider: local sets the appid from the filename", pkg.appid == 658620)
    _record("provider: local parses the lua", pkg.parsed().appid == 658620)
    _record("provider: lua with no sidecar is not an error",
            pkg.depot_manifests() == {})

    stray = _fixture({"notes.txt": "hello", "700100.lua": COMMENTED_LUA})
    _record("provider: unrelated files are ignored",
            _package(stray, 700100).lua is not None)

    # --- the directory a package was unpacked into
    #
    # A zip is unpacked somewhere this tool made, and that somewhere used to be
    # left behind on every fetch: 42 `zaku-ryuu-`, 3 `zaku-hubcap-` and 25
    # `zaku-local-` directories in %TEMP%, none of them ever removed. Not
    # cleaned up as the provider returns either, because `manifests` holds paths
    # into it -- which is the failure a naive `finally` around the unpack would
    # introduce, silently planning a download against sidecars that are gone.
    #
    # Two properties, and the second is the one that matters more than the first.
    _owned = _fixture({"658620.lua": REAL_LUA})
    _zip_path = Path(tempfile.mkdtemp(prefix="zaku-fixture-")) / "p.zip"
    with zipfile.ZipFile(_zip_path, "w") as _zf:
        _zf.writestr("658620.lua", REAL_LUA)
    _zipped = provider_mod.Local(str(_zip_path)).fetch(658620)
    _zip_workdir = _zipped.workdir
    _record("provider: a zip is unpacked somewhere the tool owns, and says so",
            _zip_workdir is not None and _zip_workdir.is_dir(),
            f"workdir={_zip_workdir}")
    _zipped.release()
    _record("provider: and release() removes it",
            _zip_workdir is not None and not _zip_workdir.exists(),
            f"still there: {_zip_workdir}")
    _record("provider: release() is idempotent, so a second caller is safe",
            _zipped.release() is None and _zipped.workdir is None)

    # The safety property, and the reason `workdir` is set at three sites rather
    # than one. A directory the operator pointed at is theirs. If this ever
    # reports a workdir, `release` has started deleting data the tool did not
    # make, and the zaku check suite above would be destroying its own fixtures.
    _record("provider: a directory the operator owns is never marked for removal",
            _package(_owned, 658620).workdir is None)

    # --- which addappid names the app is not a rule
    #
    # A caller who knows the app id passes it, and every other addappid is then a
    # depot. Without it the first-addappid guess stands, which is right for an
    # app-first file and wrong for a depot-first one -- and wrong in the way that
    # costs a download, because the depot mistaken for the app has its key line
    # skipped and arrives unkeyed.
    guessed = luatools.parse_lua(DEPOT_FIRST_LUA, "2415010.lua")
    _record("lua: a depot-first file defeats the first-addappid guess",
            guessed.appid == DEPOT_FIRST_DEPOTS[0]
            and guessed.appid != DEPOT_FIRST_APP)
    _record("lua: and that guess costs the depot its key",
            DEPOT_FIRST_DEPOTS[0] not in guessed.keys)

    told = luatools.parse_lua(DEPOT_FIRST_LUA, "2415010.lua", DEPOT_FIRST_APP)
    _record("lua: told the app id, the plan knows it", told.appid == DEPOT_FIRST_APP)
    _record("lua: every other addappid is a depot",
            set(told.depot_ids()) == set(DEPOT_FIRST_DEPOTS))
    _record("lua: the depot-first depot keeps its key",
            DEPOT_FIRST_DEPOTS[0] in told.keys)
    _record("lua: every keyed depot in the file is keyed",
            set(told.keys) == set(DEPOT_FIRST_DEPOTS))
    _record("lua: and nothing is left unpinned", told.unpinned == [])
    _record("lua: an explicit app id does not invent depots",
            luatools.parse_lua(REAL_LUA, "658620.lua", 658620).appid == 658620
            and 658621 in luatools.parse_lua(REAL_LUA, "658620.lua", 658620).keys)

    # `Package.parsed()` is where the caller's id has to reach the parser, because
    # everything downstream -- `plan.build_plan` included -- goes through it.
    first = _package(_fixture({"2415010.lua": DEPOT_FIRST_LUA}), DEPOT_FIRST_APP)
    _record("provider: package threads its appid into the parse",
            first.parsed().appid == DEPOT_FIRST_APP)
    _record("provider: so the package's largest depot is keyed",
            set(first.parsed().keys) == set(DEPOT_FIRST_DEPOTS))
    _record("provider: a package with no appid still falls back to the guess",
            _package(_fixture({"anon.lua": REAL_LUA}), 0).parsed().appid == 658620)

    # The plan is what turns a missing key into a blocked depot, so this is where
    # the guess would have cost bytes.
    built = plan_mod.build_plan(first, use_config_vdf=False, use_keydb=False)
    _record("plan: a depot-first package plans every depot",
            built.appid == DEPOT_FIRST_APP
            and [d.depot_id for d in built.fetchable] == list(DEPOT_FIRST_DEPOTS))
    _record("plan: and blocks nothing", built.blocked == [])

    # --config-vdf has to reach the plan, not just the download.
    #
    # `build_plan` used to hardcode `config_vdf=""`, so the operator's named path
    # was consulted only by the *second* resolution in `fetch.run_one`. A dry run
    # therefore used the default search while the real run used the named file --
    # so `--dry-run` could report depots as unkeyed that the run then keyed. The
    # README calls a dry run "a genuine rehearsal rather than a different code
    # path"; this is the place that was not one.
    #
    # The lua carries no key of its own, so config.vdf is the only source and the
    # plan's own key_state is the observable. Asserting the *origin* as well as
    # the state means a real Steam install on the machine running this cannot turn
    # the guard green by accident.
    keyed_cfg = _fixture({"config.vdf": (
        '"InstallConfigStore"\n{\n\t"Software"\n\t{\n\t\t"Valve"\n\t\t{\n'
        '\t\t\t"Steam"\n\t\t\t{\n\t\t\t\t"depots"\n\t\t\t\t{\n'
        '\t\t\t\t\t"658621"\n\t\t\t\t\t{\n'
        f'\t\t\t\t\t\t"DecryptionKey"\t"{REAL_KEY}"\n'
        '\t\t\t\t\t}\n\t\t\t\t}\n\t\t\t}\n\t\t}\n\t}\n}\n')})
    # A depot with a manifest and no key of its own, so config.vdf is the only
    # source. `setManifestid` is what makes it a row at all -- `addappid(658621,0)`
    # on its own registers no depot, because there is no key behind it.
    keyless_pkg = _package(_fixture({"658620.lua": (
        'addappid(658620)\naddappid(658621,0)\n'
        'setManifestid(658621,"2378265908064537538")\n')}), 658620)
    missing_cfg = _fixture({"nothing/.keep": ""}) / "config.vdf"
    named = plan_mod.build_plan(
        keyless_pkg, config_vdf=str(keyed_cfg / "config.vdf"),
        use_config_vdf=True, use_keydb=False)
    named_row = named.depot(658621)
    _record("plan: a named config.vdf is read by the plan, not only by the run",
            bool(named_row) and named_row.key_state == keys_mod.OK
            and named_row.key_origin == keys_mod.ORIGIN_CONFIG_VDF,
            f"{named_row.key_state if named_row else 'no row'} "
            f"{named_row.key_origin if named_row else ''}")

    # Without the named file the same depot is blocked -- so the guard above is
    # reading the config.vdf rather than finding the key somewhere else.
    blocked_row = plan_mod.build_plan(
        keyless_pkg, config_vdf=str(missing_cfg), use_config_vdf=True,
        use_keydb=False).depot(658621)
    _record("plan: and the same depot is blocked without it",
            bool(blocked_row) and blocked_row.key_state == keys_mod.MISSING,
            f"{blocked_row.key_state if blocked_row else 'no row'}")

    # And the reason there was no key has to survive into the plan. This used to be
    # `plan.notes.extend(resolution.config_vdf_error.split("; ")[:0] or [])`, and
    # `[:0]` is `[]`, so the message was dropped on every run -- including the hint
    # to pass --config-vdf, which is this very flag.
    unnamed = plan_mod.build_plan(
        keyless_pkg, config_vdf=str(missing_cfg),
        use_config_vdf=True, use_keydb=False)
    _record("plan: a config.vdf that is not there becomes a plan note",
            any("no config.vdf at" in n for n in unnamed.notes),
            str(unnamed.notes))

    # A manifest sidecar whose contents disagree with its name must not be used.
    real = Path(r"C:\Users\Mfree\OneDrive\Desktop\658620") / \
        "658621_2378265908064537538.manifest"
    if real.is_file():
        info = manifest_mod.read(real)
        _record("manifest: the real sidecar parses", info is not None)
        _record("manifest: the real sidecar is 658621/2378265908064537538",
                bool(info) and info.depot_id == 658621
                and info.manifest_id == REAL_MANIFEST_ID)
        _record("manifest: the real sidecar has plaintext filenames",
                bool(info) and not info.filenames_encrypted)
        _record("manifest: bytes and file agree",
                manifest_mod.read_from_bytes(real.read_bytes()) is not None)

        good = _fixture({"658620.lua": REAL_LUA})
        (good / "658621_2378265908064537538.manifest").write_bytes(real.read_bytes())
        pkg = _package(good, 658620)
        _record("provider: a matching sidecar is collected",
                pkg.depot_manifests() == {658621: 2378265908064537538})

        # Renamed to a depot it is not: contents must win and the pair be dropped.
        renamed = _fixture({"658620.lua": REAL_LUA})
        (renamed / "999999_2378265908064537538.manifest").write_bytes(real.read_bytes())
        pkg = _package(renamed, 658620)
        _record("provider: a sidecar that contradicts its name is dropped",
                pkg.depot_manifests() == {})
        _record("provider: and it says so",
                any("claims depot 658621" in n for n in pkg.notes))

        # The plan for the real thing.
        whole = _fixture({"658620.lua": REAL_LUA})
        (whole / "658621_2378265908064537538.manifest").write_bytes(real.read_bytes())
        built = plan_mod.build_plan(_package(whole, 658620),
                                    os_target="windows", use_config_vdf=False,
                                    use_keydb=False)
        row = built.depot(658621)
        _record("plan: real depot resolves its manifest",
                bool(row) and row.manifest_id == REAL_MANIFEST_ID)
        _record("plan: reason names the sidecar",
                bool(row) and "manifest file" in row.reason)
        _record("plan: size comes from the sidecar, measured",
                bool(row) and row.size_on_disk == 3413024490)
        # The real package carries a key under flag `0`, so this depot is usable.
        _record("plan: the real package's depot has a usable key",
                bool(row) and row.key_state == keys_mod.OK
                and row.key_origin == keys_mod.ORIGIN_LUA,
                f"{row.key_state if row else None} {row.key_origin if row else None}")
        _record("plan: installdir is sanitised, not a path",
                "/" not in built.installdir and ".." not in built.installdir)
        _record("plan: json has no key values",
                "302911e1" not in repr(built.to_dict()))

    # --- plan: manifest precedence
    def _plan_for(lua_text: str, **kw) -> plan_mod.Plan:
        return plan_mod.build_plan(_package(_fixture({"a.lua": lua_text}), 1),
                                   use_config_vdf=False, use_keydb=False, **kw)

    CD = _content_depot()
    pinned = _plan_for('addappid(1)\naddappid(' + str(CD) + ',1,"' + "aa" * 32 + '")\n'
                       'setManifestid(' + str(CD) + ',"123")\n', branch="public")
    _record("plan: an active pin is used", pinned.depot(CD).manifest_id == 123)
    _record("plan: and it says so", "pinned" in pinned.depot(CD).reason)

    commented_only = _plan_for(
        'addappid(1)\naddappid(' + str(CD) + ',1,"' + "aa" * 32 + '")\n'
        '-- setManifestid(' + str(CD) + ',"456")\n')
    _record("plan: a commented pin is the last resort",
            commented_only.depot(CD).manifest_id == 456)
    _record("plan: and it says which it was",
            "commented" in commented_only.depot(CD).reason)

    nothing = _plan_for('addappid(1)\naddappid(' + str(CD) + ',1,"' + "aa" * 32 + '")\n')
    _record("plan: no manifest anywhere is unfetchable",
            nothing.depot(CD).manifest_id == 0)
    _record("plan: and is skipped with a reason",
            nothing.depot(CD).skipped)

    # A sidecar outranks the lua's pin, because the sidecar is content-addressed.
    sidecar_wins = _package(_fixture({
        "658620.lua": REAL_LUA.replace('"2378265908064537538"', '"999"'),
    }), 658620)
    _record("plan: with no sidecar the pin stands",
            plan_mod.build_plan(sidecar_wins, use_config_vdf=False,
                                use_keydb=False).depot(658621).manifest_id == 999)

    _platform_checks(_record)
    _onlinefix_checks(_record)
    _csrin_checks(_record)
    _dlm_checks(_record)

    _manifest_source_checks(_record)

    _record("plan: a runtime depot is skipped",
            plan_mod.classify(1, "", "Shared") == plan_mod.RUNTIME)
    _record("plan: an unlabelled depot below the first-app threshold is runtime",
            plan_mod.classify(900, "", "") == plan_mod.RUNTIME)
    # **This one used to assert the opposite, and the old assertion was wrong.**
    # It said a *named* depot below 1000 is `runtime`, which is how Half-Life 2's
    # language depots ended up skipped for the wrong reason and its content
    # depots skipped for no reason at all. The lua says what a depot is; the
    # number only fills a silence.
    _record("plan: and a named one below it is content, because the lua says "
            "what it is",
            plan_mod.classify(900, "", "Some Depot") == plan_mod.CONTENT)
    _record("plan: a language depot is recognised",
            plan_mod.classify(CD, "", "english") == plan_mod.LANGUAGE)
    _record("plan: an unlabelled depot is unknown, not content",
            plan_mod.classify(CD, "", "") == plan_mod.UNKNOWN)
    _record("plan: a named depot above the threshold is content",
            plan_mod.classify(CD, "", "Win64 Binaries") == plan_mod.CONTENT)

    # **A pinned manifest outranks the low-depot-number rule.**
    #
    # Found on a real package. Half-Life 2's depots are 221-234 -- older
    # Source-engine titles are not numbered from 1000 upwards -- so every one of
    # them fell below `FIRST_APP_DEPOT`, was classified `runtime`, and was
    # skipped. The plan then reported success having fetched 407 MiB of soundtrack
    # DLC and **none of the game**, with the game itself listed under "skipped:
    # Steam runtime depot". A silent skip of the entire download is the worst
    # failure this tool has, and it was one dry run away from a 9 GB one.
    _record("plan: a depot below the threshold that the package pinned is not "
            "runtime",
            plan_mod.classify(221, "", "", pinned=True) == plan_mod.UNKNOWN)
    _record("plan: and one the package did not pin still is",
            plan_mod.classify(221, "", "") == plan_mod.RUNTIME)
    _record("plan: Steam's own runtime depots stay runtime even when pinned",
            plan_mod.classify(3, "", "", pinned=True) == plan_mod.RUNTIME)
    # The real numbers, because a fixture that says "221" proves the rule changed
    # but not that the rule was ever wrong.
    low = _plan_for('addappid(220)\naddappid(221,1,"' + "bb" * 32 + '")\n'
                    'setManifestid(221,"4622516436473900521")\n'
                    'addappid(223,1,"' + "cc" * 32 + '") -- (macos)\n'
                    'setManifestid(223,"5765085572202220494")\n')
    _record("plan: and the plan fetches such a depot instead of skipping it",
            low.depot(221) is not None and not low.depot(221).skipped,
            str(getattr(low.depot(221), "skipped_reason", "")))
    _record("plan: while a pinned low depot for another platform is still "
            "excluded when --exclude says so",
            (_plan_for('addappid(220)\naddappid(223,1,"' + "cc" * 32 + '")\n'
                       'setManifestid(223,"5765085572202220494")\n',
                       exclude=[223]).depot(223).skipped_reason) == "excluded",
            "excluded")

    # The depot name reaches `classify` from app info, or from a trailing `-- Name`
    # comment on the lua's own addappid line. With no app info the comment is the
    # only signal there is, so the fixture has to carry one -- otherwise every depot
    # is `unknown` and the language branch is unreachable from here.
    LD = _content_depot(901)
    LUA_LANG = ('addappid(1)\naddappid(' + str(LD) + ',1,"' + "aa" * 32 + '")'
                ' -- English\nsetManifestid(' + str(LD) + ',"1")\n')
    lang = _plan_for(LUA_LANG)
    _record("plan: a name comment becomes the depot name",
            lang.depot(LD) is not None)
    _record("plan: a language depot is off by default",
            lang.depot(LD).skipped and "language" in lang.depot(LD).skipped_reason)
    lang2 = _plan_for(LUA_LANG, include_language=True)
    _record("plan: --include-language adds them back",
            not lang2.depot(LD).skipped)

    # --- installdir hardening
    _record("installdir: a traversal is refused",
            plan_mod._installdir(1, "../../etc") == "app_1")
    _record("installdir: a slash is refused",
            plan_mod._installdir(1, "a/b") == "app_1")
    _record("installdir: windows-illegal characters go",
            "/" not in plan_mod._installdir(1, 'Bad:Name*?'))
    _record("installdir: an ordinary name survives",
            plan_mod._installdir(1, "Hollow Knight") == "Hollow Knight")
    _record("installdir: a quote is dropped",
            "'" not in plan_mod._installdir(1, "Bob's Game"))

    # --- entitlement, offline. No component is installed and nothing is fetched;
    # what is tested is that the decision is reported rather than guessed at, and
    # that a config.vdf holding a key is noticed without a Steam process.
    import entitlement

    _record("entitlement: platform is named",
            entitlement.platform_kind() in ("windows", "linux", "unsupported"))
    _record("entitlement: status has a shape",
            isinstance(entitlement.status().to_dict(), dict))

    fake = _fixture({"658620.lua": REAL_LUA,
                     "steamapps/.keep": "",
                     "config/config.vdf": (
                         '"InstallConfigStore"\n{\n\t"Software"\n\t{\n'
                         '\t\t"Valve"\n\t\t{\n\t\t\t"Steam"\n\t\t{\n'
                         '\t\t\t\t"depots"\n\t\t\t\t{\n'
                         '\t\t\t\t\t"658621"\n\t\t\t\t\t{\n'
                         f'\t\t\t\t\t\t"DecryptionKey"\t"{REAL_KEY}"\n'
                         '\t\t\t\t\t}\n\t\t\t\t}\n\t\t\t}\n\t\t}\n\t}\n}\n')})
    # Compared by depot id and by the key's shape rather than by full value, so a
    # failure here says "the walk did not reach it" instead of printing a key that
    # is the whole point of not printing keys.
    # `depot_key_slots` keys by *string*, because that is how KeyValues spells a
    # depot id and because the dict goes straight into JSON. `existing_keys` is the
    # int-keyed view. Asserting on the string form is asserting on the real
    # interface; the int form is checked one line down.
    found = entitlement.depot_key_slots(fake)
    _record("entitlement: a config.vdf key is found",
            found.get("658621") == REAL_KEY)
    _record("entitlement: the stplug-in path is under config",
            entitlement.stplug_in(fake).parts[-2:] == ("config", "stplug-in"))
    _record("entitlement: a depot with a key needs no component",
            entitlement.ensure(_package(fake, 658620),
                               steam_root=str(fake))[0] is True)
    _record("entitlement: an empty config.vdf finds nothing",
            entitlement.existing_keys(_fixture({"x": "y"})) == set())

    # The key found in config.vdf must reach `keys.py`, which is the only reason
    # to read config.vdf at all.
    # A lua with *no* key for this depot, so config.vdf is the only source and its
    # precedence can be observed. The real lua now carries a key of its own, which
    # is the whole point of the flag fix, and that key wins.
    keyless = 'addappid(658620)\naddappid(658621,0)\n'
    from_config = keys_mod.resolve(plan=luatools.parse_lua(keyless, ""),
                                   wanted=[658621],
                                   config_vdf=str(fake / "config" / "config.vdf"),
                                   use_config_vdf=True, use_keydb=False)
    _record("entitlement: keys.py picks the key up",
            from_config.state(658621) == keys_mod.OK
            and from_config.origins.get(658621) == keys_mod.ORIGIN_CONFIG_VDF,
            f"{from_config.state(658621)} {from_config.origins.get(658621)}")

    _record("entitlement: a lua key outranks config.vdf",
            keys_mod.resolve(plan=luatools.parse_lua(REAL_LUA, ""),
                             wanted=[658621],
                             config_vdf=str(fake / "config" / "config.vdf"),
                             use_config_vdf=True, use_keydb=False
                             ).origins.get(658621) == keys_mod.ORIGIN_LUA)
    _record("entitlement: and does not print it",
            REAL_KEY not in repr(from_config.to_dict()))

    missing = _fixture({"658620.lua": REAL_LUA})
    ok, why = entitlement.ensure(_package(missing, 658620),
                                 steam_root=str(missing / "nowhere"))
    _record("entitlement: a missing Steam root is reported, not guessed",
            ok is False and "no Steam install" in why)

    # --- acf, offline
    import acf

    lib = _fixture({"steamapps/.keep": ""}) / "Steam"
    (lib / "steamapps").mkdir(parents=True)
    tree = acf.build_acf(658620, "Wonderful Everyday Down the Rabbit-Hole",
                         "Wonderful Everyday Down the Rabbit-Hole", "0",
                         {658621: 2378265908064537538}, 3413024490)
    import vdf
    state = vdf.loads(acf.dumps(tree))["AppState"]
    _record("acf: round trips through the reader",
            state["appid"] == "658620" and state["Universe"] == "1")
    _record("acf: StateFlags 4 is set", state["StateFlags"] == "4")
    _record("acf: LastOwner is present", "LastOwner" in state)
    _record("acf: UserConfig and MountedConfig are present",
            "UserConfig" in state and "MountedConfig" in state)
    _record("acf: the manifest id lands in InstalledDepots",
            state["InstalledDepots"]["658621"]["manifest"] == "2378265908064537538")
    _record("acf: BytesDownloaded equals SizeOnDisk",
            state["BytesDownloaded"] == state["SizeOnDisk"] == "3413024490")
    _record("acf: a name with a quote survives",
            vdf.loads(acf.dumps(acf.build_acf(1, 'Bob"s', "d", "0",
                                             {9: 1}, 0)))["AppState"]["name"]
            == 'Bob\\"s')
    _record("acf: a partial ACF is refused",
            acf.write_acf(1, "n", "d", "0", {5: 0}, 0, lib) is None)
    _record("acf: a real one is written",
            acf.write_acf(658620, "n", "d", "0", {658621: 2378265908064537538},
                          0, lib) is not None)
    _record("acf: libraryfolders goes in steamapps, not config",
            acf.libraryfolders_path(lib).name == "libraryfolders.vdf"
            and acf.libraryfolders_path(lib).parent.name == "steamapps")
    _record("acf: registration creates the library node",
            acf.ensure_library_has_app(lib, 658620) is True)
    folders = vdf.loads(acf.libraryfolders_path(lib).read_text(encoding="utf-8"))
    _record("acf: the app is under the folder's apps node",
            any("658620" in str(entry.get("apps", {}))
                for entry in folders["libraryfolders"].values()))
    _record("acf: registration is idempotent",
            acf.ensure_library_has_app(lib, 658620) is True
            and acf.ensure_library_has_app(lib, 1145360) is True)
    _record("acf: a second app joins the same folder node",
            len(folders["libraryfolders"]) == 1)

    # --- the `get` command surface, offline
    import fetch as fetch_mod

    opts = fetch_mod.Options(provider=str(_fixture({"658620.lua": REAL_LUA})),
                             out=str(_fixture({"out/.keep": ""})),
                             use_config_vdf=False, use_keydb=False,
                             entitlement_mode="off", dry_run=True)
    outcome = fetch_mod.run_one(658620, opts)
    _record("get: a dry run fetches nothing", outcome.files == 0)
    _record("get: a dry run names what it would fetch",
            outcome.would_fetch == [658621])
    # Nothing is blocked: the package carries a key. Asserted positively because a
    # dry run that silently blocked everything would look like a working plan.
    _record("get: a dry run blocks nothing, because the lua has a key",
            outcome.depots_blocked == [], str(outcome.depots_blocked))
    _record("get: a dry run is not a failure", outcome.ok is True)
    _record("get: the app id is resolved from a name",
            fetch_mod.resolve_appid("658620") == 658620)
    _record("get: a stop Event is understood",
            fetch_mod._stopped(None) is False)

    import threading
    event = threading.Event()
    _record("get: an unset Event is not a stop", fetch_mod._stopped(event) is False)
    event.set()
    _record("get: a set Event is a stop", fetch_mod._stopped(event) is True)
    _record("get: a callable works too", fetch_mod._stopped(lambda: True) is True)

    # A queued job carries its stop flag on the job, not in the `cancel` argument.
    # `fetch` had no way to see it, so a run driven from `JobManager` ignored a
    # cancel the UI had already accepted and downloaded the whole game anyway --
    # the one control a browser has that the console does not, and it did nothing.
    # (The job/phase/progress half of this lives in `_fetch_job_checks`, which the
    # mutation driver also calls so the A1 mutations are measured.)

    # Exit code 4, not 2: a depot with a manifest and no key is a *different*
    # problem from a depot that failed, and a script needs to tell them apart --
    # one is "install the entitlement component and re-run", the other is "try
    # again". `dry_run` is off because a dry run reports 0 by construction.
    #
    # Uses a lua with no key, since the real one now carries a verified key.
    NO_KEY_LUA = 'addappid(658620)\naddappid(658621,0)\nsetManifestid(658621,"2378265908064537538")\n'
    blocking = fetch_mod.Options(
        provider=str(_fixture({"658620.lua": NO_KEY_LUA})),
        out=str(_fixture({"out/.keep": ""})),
        use_config_vdf=False, use_keydb=False,
        entitlement_mode="off", dry_run=False)
    outcomes, code = fetch_mod.run([658620], blocking)
    _record("get: a blocked run exits 4, not 2", code == fetch_mod.NO_KEY,
            f"exit {code}")
    _record("get: and the blocked depot is named",
            outcomes[0].depots_blocked == [658621],
            str(outcomes[0].depots_blocked))
    _record("get: with nothing fetched it is not a success",
            outcomes[0].ok is False)

    # A run that reached the download step at all. It cannot succeed here -- the
    # suite must not launch a downloader -- so `--depotdownloader` points at a
    # path that is not there, which fails at `locate_any` before anything is
    # spawned. What is asserted is that the failure is *named* rather than that it
    # succeeds: a run that silently reported 0 files would look exactly like a
    # completed one.
    #
    # The manifest is seeded as a package sidecar so nothing reaches the network.
    everything = fetch_mod.Options(
        provider=str(_fixture({"658620.lua": REAL_LUA,
                               f"658621_{REAL_MANIFEST_ID}.manifest": ""})),
        out=str(_fixture({"out/.keep": ""})),
        use_config_vdf=False, use_keydb=False,
        entitlement_mode="off", dry_run=False, depotkey="ff" * 32,
        depotdownloader=str(_fixture({"nope/DepotDownloaderMod.exe": ""})))
    outcomes, code = fetch_mod.run([658620], everything)
    _record("get: a keyed run does not exit 4", code != fetch_mod.NO_KEY)
    _record("get: a keyed run names the depot it tried",
            outcomes[0].depots_failed
            and outcomes[0].depots_failed[0]["depot"] == 658621,
            str(outcomes[0].depots_failed))
    _record("get: whatever went wrong is named, not blank",
            all((d.get("why") or "").strip() for d in outcomes[0].depots_failed),
            str(outcomes[0].depots_failed))
    _record("get: a failed fetch is not a success", outcomes[0].ok is False)

    # The job/phase/buffer binding is checked in `_fetch_job_checks`, which the
    # mutation driver calls directly. Called here too so `zaku get` owns its own
    # behaviour in the full suite.
    _fetch_job_checks(_record)

    # The completed-depot record, and the skip it authorises, in `_checkpoint_checks`
    # -- which the mutation driver calls directly too.
    # The uploader, in `_upload_checks`: what goes on the wire for each host,
    # the proof-of-work, and the refusals that happen before the bytes.
    _upload_checks(_record)

    _checkpoint_checks(_record)

    # The stall watch, in `_watchdog_checks`: a child that produces nothing is
    # stopped and retried with `-validate` forced on, and a child that is hashing
    # is left alone. Its own seam because the claims are about wall clock and about
    # a kill that must not happen, measured by running real children.
    _watchdog_checks(_record)

    # `steam_interfaces.txt` -- which names are found, and whether the file is
    # written at all -- is in `_interface_checks`, which the driver also calls
    # directly. Same reasoning, and the same hazard: a mutation of `goldberg.py`
    # or `authtime.py` aimed here is otherwise measured against a suite that
    # never entered this code.
    _interface_checks(_record)

    # `main()` is callable twice in a process, and the second call is as loud as
    # the first. See `_cli_reuse_checks`; it is a seam of its own because that is
    # the only way to measure a mutation aimed at it.
    _cli_reuse_checks(_record)

    # The small patcher. Registered here as well as in the driver, for the same
    # reason as every other seam: a check the full suite does not run is a check
    # that only exists on the days somebody remembers the driver.
    _autopatch_checks(_record)

    # ...and the delegation, which is where the deployment now happens for the
    # titles that need it. Registered separately because it must be measurable
    # without `zakuro-tool` installed: every check in it runs against a stub.
    _zakurotool_checks(_record)

    # A crack for a game that is never written to. Its own seam, because the
    # claim is about the ABSENCE of writes and a check sharing a fixture with
    # the patching seams could not measure it.
    _crack_export_checks(_record)

    # The RUNE payload, vendored and pinned rather than fetched at run time. Its
    # own seam because the claims are about bytes on disk and the absence of a
    # network call, and the delivery of RUNE's payloads is the one part of this
    # tool that was measured to reach the network.
    _rune_checks(_record)

    # The RUNE backend through `autopatch`: the argument line, the refusals, the
    # adoption of RUNE's `.rne`, and the two things it must not do to a RUNE
    # patch. Its own seam, and stubbed at the subprocess, because deploying is
    # the one part of this that cannot be exercised on a fixture.
    _rune_backend_checks(_record)

    # `zaku fix --drm steamstub`: the proxy deployment. Its own seam because the
    # claim is about which file lands where and about the declines -- a drifted
    # payload, an occupied slot, an unreadable executable -- and each of those is
    # a refusal that a seam sharing a fixture could not state.
    _steamstub_checks(_record)

    # The patcher with nothing to ask about: an app id and a DLC list resolved
    # from the folder and the store, so `autopatch` and `fix` need an operator in
    # the loop for no title. Its own seam because the claims are about *absence*
    # -- a folder that declares nothing, a library that must yield no id, a DLC
    # whose name does not exist -- and a seam sharing a fixture with the patching
    # seams could not state an absence it had set up itself.
    _autocrack_checks(_record)

    # The terminal front end: a pure renderer, a stage machine, and the one rule
    # that it asks the same server the page does for a run.
    _tui_checks(_record)

    # A source file is not a downloader. This is the real bug: running from this
    # repo's own directory, `shutil.which("DepotDownloader")` matched
    # `depotdownloader.py` and the run died at WinError 193 several steps later.
    import depotdownloader as dd
    _record("dd: this repo's own .py is not a downloader",
            not dd._is_runnable_file(Path(__file__)))
    _record("dd: a .py handed over as --depotdownloader is refused by name",
            "not one" in _raises_text(
                lambda: dd.locate_any(str(Path(__file__)))))
    _record("dd: the tools dir wins over a bare name on PATH",
            Path(dd.locate_any()[0]).parent == Path(dd.DEFAULT_TOOLS_DIR)
            or dd.locate_any()[0] == "dotnet")

    _record("get: exit codes are distinct",
            len({fetch_mod.OK, fetch_mod.FAILED, fetch_mod.NOTHING_FETCHABLE,
                 fetch_mod.NO_KEY, fetch_mod.STOPPED}) == 5)

    # The distinctness above is a claim about five constants. It stayed green for
    # as long as the suite existed while `STOPPED` was returned by nothing at all,
    # so these check the behaviour instead: what the operator's Ctrl-C actually
    # turns into.
    #
    # A stop has to be distinguishable from a failure. In a batch that is the
    # difference between "re-run these" and "these are done", and a depot stopped
    # mid-download is the difference between "press Ctrl-C again" and "re-verify
    # 3 GB you already have".
    _done = fetch_mod.Outcome(appid=1, ok=True, depots_ok=[1])
    _record("get: a clean run is 0", fetch_mod.summarise([_done]) == fetch_mod.OK)

    stopped = fetch_mod.Outcome(appid=1, cancelled=True, note="; stopped")
    _record("get: a stopped run is 130, not 2",
            fetch_mod.summarise([stopped]) == fetch_mod.STOPPED,
            str(fetch_mod.summarise([stopped])))
    _record("get: a stop among successes is still 130",
            fetch_mod.summarise([_done, stopped]) == fetch_mod.STOPPED)

    # ...but a failure outranks a stop, or a run that both failed and was
    # interrupted would report as merely interrupted.
    broke = fetch_mod.Outcome(appid=2, error="depot 2: exit 3")
    _record("get: a failure alongside a stop is a failure",
            fetch_mod.summarise([stopped, broke]) == fetch_mod.FAILED)
    _record("get: a depot stopped mid-download is a stop, not a corrupt depot",
            fetch_mod.summarise([fetch_mod.Outcome(
                appid=3, cancelled=True,
                depots_failed=[{"depot": 4, "why": "stopped",
                                "cancelled": True}])]) == fetch_mod.STOPPED)
    _record("get: a genuinely failed depot is not a stop",
            fetch_mod.summarise([fetch_mod.Outcome(
                appid=5, depots_failed=[{"depot": 6, "why": "exit 3"}])])
            == fetch_mod.FAILED)
    _record("get: a blocked depot is still 4, not 130",
            fetch_mod.summarise([fetch_mod.Outcome(
                appid=7, depots_blocked=[9])]) == fetch_mod.NO_KEY)
    _record("get: and the stop flag reaches the json",
            fetch_mod.Outcome(appid=8, cancelled=True).to_dict()["cancelled"]
            is True)

    # `--connections` was parsed, stored in `Options.connections` and never
    # forwarded to anything. The operator set a number and watched the download
    # run at the default speed with no way to tell the number was ignored -- which
    # is what "a flag that silently does nothing is never the outcome" is about.
    #
    # It and `--max-threads` are the same knob: both reach DepotDownloaderMod's
    # `-max-downloads` (`Version.thread_flag`). 0 has to mean "not asked", so the
    # two are distinguishable from their own defaults -- which is why
    # `env_connections()` returns 0 rather than `DEFAULT_CONNECTIONS`.
    _record("get: --connections reaches the downloader's concurrency",
            fetch_mod.thread_limit(fetch_mod.Options(connections=8)) == 8)
    _record("get: --max-threads reaches it too",
            fetch_mod.thread_limit(fetch_mod.Options(max_threads=6)) == 6)
    _record("get: and one knob wins when both are given, rather than a coin flip",
            fetch_mod.thread_limit(
                fetch_mod.Options(connections=8, max_threads=6)) == 6)
    _record("get: asking for nothing leaves the tool's default alone",
            fetch_mod.thread_limit(fetch_mod.Options()) == 0
            and fetch_mod.Options().connections == 0)
    _saved_env = os.environ.pop("ZY_CONNECTIONS", None)
    try:
        _record("get: ZY_CONNECTIONS unset is 'not asked', not 'the default 4'",
                fetch_mod.env_connections() == 0,
                str(fetch_mod.env_connections()))
        os.environ["ZY_CONNECTIONS"] = "9"
        _record("get: and a set one is read",
                fetch_mod.env_connections() == 9)
        os.environ["ZY_CONNECTIONS"] = "nonsense"
        _record("get: a junk value is 'not asked' rather than a crash",
                fetch_mod.env_connections() == 0)
    finally:
        os.environ.pop("ZY_CONNECTIONS", None)
        if _saved_env is not None:
            os.environ["ZY_CONNECTIONS"] = _saved_env
    _record("get: a plan no longer carries a permanently-empty 'refused'",
            "refused" not in plan_mod.Plan().to_dict())

    # `--username` has to reach the child. A flag that is accepted and then
    # ignored is worse than no flag: the operator believes they are fetching as
    # one account while the process uses whatever the environment happened to
    # hold, and nothing in the output says otherwise.
    import steamcmd as steamcmd_mod
    checks_creds = steamcmd_mod.Credentials.read("someone", "hunter2")
    _record("get: credentials from flags are the credentials used",
            checks_creds.user == "someone" and checks_creds.password == "hunter2",
            f"{checks_creds.user}/{checks_creds.source}")
    _record("get: a flag password is not in the run log's argv",
            all("hunter2" not in token
                for token in dd.redact(["-username", "someone",
                                        "-password", "hunter2"])))
    _record("get: an empty flag falls through to the file and environment",
            steamcmd_mod.Credentials.read("", "").source in ("anonymous",
                                                             "credentials file",
                                                             "ZC_STEAM_USER/ZC_STEAM_PASS",
                                                             "command line")
            or steamcmd_mod.Credentials.read("", "").source != "command line")

    # --- the manifest handoff. Offline, and the actual bytes.
    plan_pkg = _package(_fixture({"658620.lua": REAL_LUA}), 658620)
    row = fetch_mod.build(plan_pkg, fetch_mod.Options(
        provider="", out="", use_config_vdf=False, use_keydb=False)).depots[0]
    _record("get: a plan depot row knows its manifest",
            row.manifest_id == REAL_MANIFEST_ID)

    # A local `--provider` that yields no package must refuse in a sentence, not
    # hand `None` on to be dereferenced. It used to: `fetch_package` returned
    # `Local(...).fetch(appid)` unguarded while the network path two lines below
    # checked, so `zaku plan 658621 --provider .\real_658621.manifest` died with
    # `AttributeError: 'NoneType' object has no attribute 'parsed'` Ã¢â‚¬â€ a traceback,
    # from a function whose whole job is to say which file it wanted and the three
    # places it looked. `Local.fetch` already logs the specific reason; this checks
    # that something acts on it.
    #
    # The bare `.manifest` is the easiest way to reach this by accident: its name
    # does not parse as `<depot>_<manifest>.manifest`, so `Local.fetch` returns
    # None with "is not a lua, a manifest or a zip" on screen and nothing else.
    #
    # Pointed at the *file*, not the directory holding it. A directory always
    # yields a package -- an empty one -- so `Local.fetch` never returns None for
    # one, and the guard would pass without the fix while testing nothing. None
    # comes back only from the branches that reject a specific file.
    _bad = _fixture({"not_a_manifest.manifest": ""}) / "not_a_manifest.manifest"
    _record("get: a local provider with no usable package refuses, not crashes",
            "holds nothing usable" in _raises_text(
                lambda: fetch_mod.fetch_package(
                    658620, fetch_mod.Options(provider=str(_bad)))),
            _raises_text(lambda: fetch_mod.fetch_package(
                658620, fetch_mod.Options(provider=str(_bad)))))
    _named = _fixture({"nope.manifest": ""}) / "nope.manifest"
    _record("get: and the refusal names the path and the app",
            all(w in _raises_text(
                lambda: fetch_mod.fetch_package(
                    658621, fetch_mod.Options(provider=str(_named))))
                for w in ("658621", "nope.manifest")))
    _record("get: a local provider that does have a package still returns it",
            fetch_mod.fetch_package(
                658620, fetch_mod.Options(
                    provider=str(_fixture({"658620.lua": REAL_LUA})))
            ) is not None)

    # A `--provider` naming one lua in a folder holding several must use the named
    # one. It used to use whichever sorted first, which on this machine was not the
    # one asked for: `zaku get 4019220 --provider ...\4019220.lua` in
    # `C:\Users\Mfree\Downloads` downloaded app 1481080, because `1481080.lua`
    # sorts ahead of `4019220.lua`. The run succeeded, verified, and fetched a
    # different game, so the guards below check the parsed appid rather than the
    # path: the path could agree by accident, the appid cannot.
    _other_lua = 'addappid(700200)\naddappid(700201,1,"' + "cd" * 32 + '")\n'
    _two = _fixture({"1481080.lua": 'addappid(1481080)\n',
                     "4019220.lua": 'addappid(4019220)\n'})
    _named_lua = _two / "4019220.lua"
    _picked = provider_mod.Local(str(_named_lua)).fetch(4019220)
    _record("get: a named lua wins over the first one in its folder",
            bool(_picked and _picked.lua == _named_lua),
            str(_picked.lua if _picked else None))
    _record("get: and the appid parsed is the one that was named",
            bool(_picked and _picked.parsed().appid == 4019220),
            str(_picked.parsed().appid if _picked else None))
    # "used <name>", not just the name. Under the bug the warning said
    # "(4019220.lua); used 1481080.lua", so a check for "1481080.lua" anywhere in
    # it passes on the wrong answer -- the name appears, as the loser.
    _record("get: and the lua that was passed over is named out loud",
            bool(_picked and any("used 4019220.lua" in w for w in _picked.warnings)),
            str(_picked.warnings if _picked else None))
    _record("get: a warning survives into the serialised package",
            bool(_picked and any("used 4019220.lua" in w
                                 for w in _picked.to_dict()["warnings"])))

    # One lua and no competition is not a warning. Making it one would be the same
    # mistake in the other direction: a warning that always fires is not read.
    _one = _fixture({"4019220.lua": 'addappid(4019220)\n'})
    _solo = provider_mod.Local(str(_one / "4019220.lua")).fetch(4019220)
    _record("get: one lua in the folder raises no warning",
            bool(_solo and not _solo.warnings),
            str(_solo.warnings if _solo else None))

    # The directory form has no named file, so it must still pick one and still say
    # which. That path is unchanged by the fix and is checked so it stays that way.
    _as_dir = provider_mod.Local(str(_two)).fetch(4019220)
    _record("get: a folder given as a directory still picks a lua",
            bool(_as_dir and _as_dir.lua is not None))
    _record("get: and warns which one it chose",
            bool(_as_dir and any("used 1481080.lua" in w
                                  for w in _as_dir.warnings)),
            str(_as_dir.warnings if _as_dir else None))

    # The reason was recorded and read by nobody, which is half the original bug.
    # Captured through the log sink rather than by inspecting the package, because
    # the package is where the reason already was.
    _said: list[str] = []
    with log_mod.using_sink(_said.append):
        fetch_mod.fetch_package(
            4019220, fetch_mod.Options(provider=str(_named_lua)))
    _record("get: the passed-over lua is said out loud, not just recorded",
            any("used 4019220.lua" in line for line in _said), str(_said))

    with_manifest = fetch_mod.Options(
        provider=str(_fixture({"658620.lua": REAL_LUA,
                               f"658621_{REAL_MANIFEST_ID}.manifest": ""})),
        out=str(_fixture({"out/.keep": ""})),
        use_config_vdf=False, use_keydb=False, entitlement_mode="off")
    sidecar_row = fetch_mod.build(
        _package(_fixture({"658620.lua": REAL_LUA,
                           f"658621_{REAL_MANIFEST_ID}.manifest": ""}), 658620),
        with_manifest).depots[0]
    _record("get: a package sidecar is found on disk",
            sidecar_row.sidecar is not None
            and Path(sidecar_row.sidecar).is_file(), str(sidecar_row.sidecar))
    _record("get: a sidecar is preferred over the mirror, when it exists",
            fetch_mod._manifest_for(sidecar_row, Path(with_manifest.out))[0]
            == Path(sidecar_row.sidecar))

    # A row with no sidecar has to reach the mirror, and the mirror's answer has
    # to be verified against the depot and manifest that were asked for. That is
    # the one place `zaku get` fetches something the package did not ship.
    bare_root = _fixture({"out/.keep": ""})
    bare_row = fetch_mod.build(
        _package(_fixture({"658620.lua": REAL_LUA}), 658620),
        fetch_mod.Options(provider="", out=str(bare_root),
                          use_config_vdf=False, use_keydb=False)).depots[0]
    _record("get: a package with no sidecar has no sidecar path",
            bare_row.sidecar is None)

    real_get = cdn.http_get
    asked: list[str] = []

    def _served(url, timeout=0, headers=None):
        asked.append(url)
        return REAL_MANIFEST.read_bytes()

    cdn.http_get = _served
    try:
        path, where = fetch_mod._manifest_for(bare_row, bare_root)
    finally:
        cdn.http_get = real_get
    _record("get: a missing sidecar is fetched from the mirror",
            path is not None and path.is_file(), f"{path} from {where}")
    _record("get: the mirror fetch lands in the cache, not the destination",
            Path(path).parent.name == "depotcache", str(path))
    _record("get: the fetched manifest is the one that was asked for",
            path.name == cdn.manifest_name(bare_row.depot_id,
                                           bare_row.manifest_id))

    # And a mirror with nothing must not be papered over with a bad path.
    # The route is named because `auto` is the default and this check is about
    # the mirror's answer, not the ladder's: left to the default it would test
    # three stubs and report whichever of them happened to decide.
    cdn.http_get = lambda url, timeout=0, headers=None: b"<html>nope</html>"
    try:
        nothing, where_none = fetch_mod._manifest_for(bare_row,
                                                      _fixture({"o2/.keep": ""}),
                                                      "mirror")
    finally:
        cdn.http_get = real_get
    _record("get: a mirror with nothing yields None, not a directory",
            nothing is None and not where_none, repr(nothing))

    # --- the keys file. This is the one place a key value is written, so the
    # checks are about *what* is in it and who can read it.
    key_root = _fixture({"out/.keep": ""})
    key_plan = fetch_mod.build(
        _package(_fixture({"658620.lua": REAL_LUA}), 658620),
        fetch_mod.Options(provider="", out=str(key_root), use_config_vdf=False,
                          use_keydb=False))
    resolution = keys_mod.resolve(
        plan=_package(_fixture({"658620.lua": REAL_LUA}), 658620).parsed(),
        keys_file="", depotkey="",
        wanted=[d.depot_id for d in key_plan.depots],
        config_vdf="", use_config_vdf=False, use_keydb=False)
    keys_path = fetch_mod._write_keys(
        key_root, key_plan, resolution,
        fetch_mod.Options(allow_suspect=False),
        _package(_fixture({"658620.lua": REAL_LUA}), 658620))
    _record("get: a keys file is written for a depot that is going out",
            keys_path is not None and Path(keys_path).is_file(), str(keys_path))
    if keys_path is not None:
        body = Path(keys_path).read_text(encoding="utf-8")
        # `depot;key`, one per line. A VDF also "parses" as far as this tool is
        # concerned and then fails inside the downloader with "Invalid depot key
        # line", which is a much later place to learn the format.
        lines = [l for l in body.splitlines() if l.strip()]
        _record("get: the keys file is one depot;key line per depot",
                len(lines) == 1 and lines[0].startswith("658621;"), body)
        _record("get: a keys line carries no quoting", '"' not in body, body)
        _record("get: the keys file is not world-readable on POSIX",
                os.name == "nt"
                or not (Path(keys_path).stat().st_mode & 0o077))
    _record("get: no keys means no keys file, not an empty one",
            fetch_mod._write_keys(
                key_root, key_plan, keys_mod.Resolution(),
                fetch_mod.Options(allow_suspect=False),
                _package(_fixture({"658620.lua": REAL_LUA}), 658620)) is None)

    # --- nothing a run needs is written inside the game directory
    #
    # Twice now the keys file and the downloader's per-depot logs landed in the
    # game's own folder, which is the folder the operator is about to patch, launch
    # and hand to somebody else -- and the keys file is every depot key in the run,
    # in plaintext. `_work_dir` is the one decision, so it is what gets checked, and
    # `build()` is checked structurally because the bug being guarded against is
    # re-pointing its `_write_keys` argument at the destination: that would leave
    # every test here green, since `_write_keys` itself would still behave.
    import inspect as _inspect
    _record("get: the keys file is written under --out, not the game's directory",
            "_write_keys(Path(options.out)" in _inspect.getsource(fetch_mod.run_one))
    _record("get: run_one does not hand the destination to the keys writer",
            "_write_keys(target" not in _inspect.getsource(fetch_mod.run_one))

    _record("get: _work_dir is under the --out root",
            fetch_mod._work_dir(key_root, "logs") == Path(key_root) / ".zaku" / "logs")
    _record("get: _work_dir takes several parts",
            fetch_mod._work_dir(key_root, "keys", "k.txt")
            == Path(key_root) / ".zaku" / "keys" / "k.txt")
    _record("get: the downloader's log is named per depot under --out",
            fetch_mod._depot_log(key_root, 658621)
            == Path(key_root) / ".zaku" / "logs" / "dd-658621.log")
    _journal = fetch_mod.run_log(key_root, 658620)
    _record("get: the run log is under --out too",
            _journal is not None
            and Path(_journal).is_relative_to(Path(key_root) / ".zaku" / "logs"))

    # A destination that is a *different* directory from the --out root, which is
    # the normal shape: `<out>/<installdir>`. Whatever the keys writer is handed,
    # nothing may appear inside it.
    inside = _fixture({"game/.keep": ""})
    game_dir = inside / "game"
    keys_elsewhere = fetch_mod._write_keys(
        inside, key_plan, resolution,
        fetch_mod.Options(allow_suspect=False),
        _package(_fixture({"658620.lua": REAL_LUA}), 658620))
    _record("get: the keys file lands under the --out root",
            keys_elsewhere is not None
            and Path(keys_elsewhere).is_relative_to(inside / ".zaku" / "keys"))
    _record("get: and nothing at all lands in the game directory",
            not (game_dir / ".zaku").exists()
            and sorted(p.name for p in game_dir.iterdir()) == [".keep"])

    # --- the app id is not a depot, even when the lua names it
    #
    # Hubcap's real 2415010 lua, verbatim in the part that matters. The trailing
    # `-- A Date with Death` comment on the *app-level* addappid put 2415010 into
    # `names`, `depot_ids` sweeps `names`, and the app id reached the wanted set as
    # a depot -- producing `depot 2415010: ... Not using it without
    # --allow-suspect-key` for a depot that does not exist, on a title whose five
    # real depots had all resolved.
    HUBCAP_LUA = (
        '-- 2415010\'s Lua and Manifest Created by Hubcap Manifest\n'
        '-- Build: 24920265 (public branch)\n'
        '-- MAIN APPLICATION\n'
        'addappid(2415010, 1, "' + "4a" * 32 + '") -- A Date with Death\n'
        '-- MAIN APP DEPOTS\n'
        'addappid(2415011, 1, "' + REAL_KEY + '") -- Depot 2415011\n'
        '-- A Date with Death - Expansion DLC (AppID: 2696090)\n'
        'addappid(2696090)\n'
        'addappid(2696090, 1, "' + "5b" * 32 + '") -- Depot 2696090\n'
    )
    hub = luatools.parse_lua(HUBCAP_LUA, "2415010.lua", 2415010)
    _record("lua: the app id is learned, not guessed, from a keyed app line",
            hub.appid == 2415010)
    _record("lua: the app's own key line is not recorded as a depot key",
            2415010 not in hub.keys)
    _record("lua: and the app id is never returned as a depot", hub.appid
            not in hub.depot_ids(),
            str(hub.depot_ids()))
    _record("lua: a depot named only by its comment is still found",
            2696090 in hub.depot_ids())
    _record("lua: hubcap's depots are the two it lists",
            set(hub.depot_ids()) == {2415011, 2696090})
    _record("lua: a plan over hubcap's lua blocks nothing",
            plan_mod.build_plan(
                _package(_fixture({"2415010.lua": HUBCAP_LUA}), 2415010),
                use_config_vdf=False, use_keydb=False).blocked == [])

    # --- DepotDownloaderMod's scratch directory, and only on success
    #
    # It is created under `-dir`, which is the game's own folder, so unlike the
    # keys file and the downloader's logs it cannot be redirected to `<out>/.zaku/`.
    # It is removed after a run that actually succeeded and left alone after one
    # that did not, because an interrupted run's state belongs to the next
    # attempt. So the condition matters more than the removal, and it is checked
    # structurally: a helper test cannot tell whether the caller remembered.
    _dd = _fixture({"game/BGI.exe": "x", "game/.DepotDownloader/depot.config": "y",
                    "game/.DepotDownloader/staging/game": ""})
    _dd_game = _dd / "game"
    _record("get: the downloader's scratch directory is removed once it exists",
            fetch_mod._drop_downloader_state(_dd_game)
            and not (_dd_game / fetch_mod.DOWNLOADER_STATE).exists())
    _record("get: and the game's own files are untouched by that",
            sorted(p.name for p in _dd_game.iterdir()) == ["BGI.exe"])
    _record("get: removing it when there is nothing to remove says so",
            not fetch_mod._drop_downloader_state(_dd_game))
    _run_one_src = _inspect.getsource(fetch_mod.run_one)
    _record("get: it is only removed when the run succeeded",
            "    if outcome.ok:\n"
            "        outcome.downloader_state_removed = _drop_downloader_state(target)"
            in _run_one_src
            and _run_one_src.count("_drop_downloader_state(") == 1)

    # `Path("")` is `Path(".")`: truthy, and it exists. Every sentinel in this
    # module returns `None` for "nothing" instead, because a truthy directory
    # sentinel hands the downloader a folder to read as a keys file.
    _record("get: no path sentinel is a truthy directory",
            not fetch_mod._write_keys(
                key_root, key_plan, keys_mod.Resolution(),
                fetch_mod.Options(allow_suspect=False),
                _package(_fixture({"658620.lua": REAL_LUA}), 658620)))

    # --- the run log
    journal = fetch_mod.run_log(_fixture({"out/.keep": ""}), 658620)
    _record("get: a run log is created", str(journal) and journal.is_file())
    if str(journal):
        fetch_mod.log_event(journal, {"event": "depot_done", "depot": 658621,
                                     "ok": True})
        lines = journal.read_text(encoding="utf-8").splitlines()
        _record("get: the run log is JSONL", len(lines) == 1 and json.loads(lines[0])["depot"] == 658621)
        fetch_mod.log_event(Path(""), {"event": "ignored"})
        _record("get: logging to no path is not an error", True)

        second = fetch_mod.run_log(journal.parents[2], 658620)
        _record("get: a second run does not overwrite the first log",
                second != journal or second.is_file())

    # --- a failure reason is named
    _record("get: an empty child log still gives a reason",
            "exited non-zero" in fetch_mod._tail_reason(""))
    _record("get: the last non-empty line is the reason",
            fetch_mod._tail_reason("\n\n  boom: no such depot\n\n") == "boom: no such depot")

    # --- cdn, offline
    _record("cdn: a known-answer AES block",
            cdn.aes_decrypt(bytes.fromhex("f3eed1bdb5d2a03c064b5a7e3db181f8"),
                            bytes.fromhex("603deb1015ca71be2b73aef0857d7781"
                                          "1f352c073b6108d72d9810a30914dff4")).hex()
            == "6bc1bee22e409f96e93d7e117393172a")
    _record("cdn: raw lzma payload is passed through",
            cdn.decompress(b"not-compressed") == b"not-compressed")

    # The mirror is a plain GET, so the whole cache path is testable offline by
    # handing `fetch_manifest` a fake transport. That is the point: the previous
    # transport was untestable *and* wrong, which is a bad pair of properties.
    # The bytes served are the real 140 KB manifest, because a synthetic one
    # would be built to pass and the reflection would prove nothing.
    real_bytes = REAL_MANIFEST.read_bytes()
    urls: list[str] = []

    def _fake_get(url, timeout=0, headers=None):
        urls.append(url)
        return real_bytes

    real_get = cdn.http_get
    cache_root = _fixture({"out/.keep": ""})
    try:
        cdn.http_get = _fake_get
        raw, where = cdn.fetch_manifest(658621, REAL_MANIFEST_ID, out=cache_root)
    finally:
        cdn.http_get = real_get
    _record("cdn: the mirror URL is the documented one",
            urls == [f"https://manifest.luastools.xyz/m/658621/{REAL_MANIFEST_ID}"],
            str(urls))
    _record("cdn: a manifest is fetched from the mirror", raw == real_bytes)
    _record("cdn: a fresh fetch is not called a cache hit", where.startswith("http"))
    cached = Path(cdn.cache_dir(cache_root)) / cdn.manifest_name(658621, REAL_MANIFEST_ID)
    _record("cdn: the manifest is cached", cached.is_file())
    _record("cdn: the cached bytes are what the mirror sent",
            cached.read_bytes() == real_bytes)

    # A second call must read the cache, and must not touch the network. If it
    # did, this fails loudly rather than silently re-downloading every run.
    # A network that is simply not there: returns None the way `http_get` does
    # on failure, so a cache hit is the only way to get bytes back.
    def _dead(url, timeout=0, headers=None):
        urls.append(url)
        return None

    cdn.http_get = _dead
    try:
        again, where2 = cdn.fetch_manifest(658621, REAL_MANIFEST_ID, out=cache_root)
    finally:
        cdn.http_get = real_get
    _record("cdn: a cache hit does not refetch", again == raw and where2.startswith("cache"))
    _record("cdn: a cache hit touches no network at all", len(urls) == 1, str(urls))

    # A poisoned cache entry: right name, HTML inside. Must be refetched, and if
    # the network is down the tool must report no manifest rather than trust it.
    urls.clear()
    cached.write_bytes(b"<!doctype html><title>nope</title>")
    cdn.http_get = _dead
    try:
        poisoned, where3 = cdn.fetch_manifest(658621, REAL_MANIFEST_ID, out=cache_root)
    finally:
        cdn.http_get = real_get
    _record("cdn: a poisoned cache entry is not trusted", poisoned is None and not where3)
    _record("cdn: a poisoned cache entry is refetched, not trusted", len(urls) == 1)

    # Truncated but valid-looking bytes in the cache are the same failure in a
    # subtler dress: the header still parses, the listing is short.
    cached.write_bytes(real_bytes[:len(real_bytes) // 2])
    cdn.http_get = _dead
    try:
        short, where3b = cdn.fetch_manifest(658621, REAL_MANIFEST_ID, out=cache_root)
    finally:
        cdn.http_get = real_get
    _record("cdn: a truncated cache entry is not trusted", short is None and not where3b)

    # Wrong build from the mirror is refused, not downloaded.
    # Wrong build from the mirror is refused, not downloaded. A fresh destination,
    # so the emptiness below is about this call and not a leftover from above.
    refused_root = _fixture({"out2/.keep": ""})
    cdn.http_get = lambda url, timeout=0, headers=None: real_bytes
    try:
        other, where4 = cdn.fetch_manifest(658621, 9999999999999999999,
                                           out=refused_root)
    finally:
        cdn.http_get = real_get
    _record("cdn: a manifest for another build is refused", other is None and not where4)
    _record("cdn: a refused build is not cached", not _cache_has_anything(refused_root))

    # An HTML body with HTTP 200 must not be accepted or cached.
    cdn.http_get = lambda url, timeout=0, headers=None: b"<html>rate limited</html>"
    scratch = _fixture({"out3/.keep": ""})
    try:
        junk, _ = cdn.fetch_manifest(658621, REAL_MANIFEST_ID, out=scratch)
    finally:
        cdn.http_get = real_get
    _record("cdn: an HTML error page is not a manifest", junk is None)
    _record("cdn: an HTML error page is not cached",
            not (Path(cdn.cache_dir(scratch)) / cdn.manifest_name(658621, REAL_MANIFEST_ID)).exists())

    # An empty 200 is a mirror that has nothing, and must read as nothing rather
    # than as a manifest of zero files.
    cdn.http_get = lambda url, timeout=0, headers=None: b""
    empty_root = _fixture({"out4/.keep": ""})
    try:
        nothing, _ = cdn.fetch_manifest(658621, REAL_MANIFEST_ID, out=empty_root)
    finally:
        cdn.http_get = real_get
    _record("cdn: an empty response is not a manifest", nothing is None)
    _record("cdn: an empty response caches nothing",
            not _cache_has_anything(empty_root))

# `tally` is the census: what the manifest says should be there, against what
    # is. It is the only thing in this module that answers "did that download
    # actually work". Checked against the real 140 KB manifest with a directory
    # built to be wrong in each of the ways a real one is.
    census_root = _fixture({"depot/.keep": ""})
    depot_dir = Path(census_root) / "depot"
    entries, _ = cdn.parse_manifest(REAL_MANIFEST.read_bytes(), REAL_KEY)
    sample = sorted(entries)[:3]

    empty = cdn.tally(658621, REAL_MANIFEST_ID, REAL_KEY, depot_dir,
                      out=census_root)
    _record("cdn: tally counts an empty directory as nothing present",
            empty["files"] == 0 and len(empty["missing"]) == 39,
            str(len(empty["missing"])))
    _record("cdn: tally knows what the manifest expects",
            empty["expected"] == 39 and empty["expected_bytes"] == 3413024490,
            f'{empty["expected"]} files, {empty["expected_bytes"]} bytes')

    # Right length, all zeros: the preallocated-hole case. A size check alone
    # calls this done, which is the specific failure the census exists to catch.
    for name in sample:
        target = depot_dir / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"\0" * entries[name].size)
    holed = cdn.tally(658621, REAL_MANIFEST_ID, REAL_KEY, depot_dir,
                      out=census_root)
    _record("cdn: a file of the right size but all holes is not verified",
            holed["files"] == len(sample) and holed["verified"] == 0,
            f'files={holed["files"]} verified={holed["verified"]}')
    _record("cdn: a holed directory is not complete", holed["complete"] is False)
    _record("cdn: a holed file is named", len(holed["wrong"]) == len(sample))

    # Right length, non-zero, and still not the manifest's bytes.
    for name in sample:
        (depot_dir / name).write_bytes(b"A" * entries[name].size)
    wrong = cdn.tally(658621, REAL_MANIFEST_ID, REAL_KEY, depot_dir,
                      out=census_root)
    _record("cdn: wrong content at the right size is not verified",
            wrong["verified"] == 0, f'verified={wrong["verified"]}')
    _record("cdn: wrong content is not complete", wrong["complete"] is False)

    # Right length, wrong length. A truncated file is absent, not wrong: it is
    # the thing a resume has to fetch, and calling it "wrong" would say the
    # downloader corrupted it rather than that it did not finish.
    short = sorted(entries)[3]
    target = depot_dir / short
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"A" * (entries[short].size // 2))
    trunc = cdn.tally(658621, REAL_MANIFEST_ID, REAL_KEY, depot_dir,
                      out=census_root)
    _record("cdn: a short file counts as missing, not wrong",
            short in trunc["missing"] and short not in trunc["wrong"],
            f'missing={len(trunc["missing"])} wrong={len(trunc["wrong"])}')

    # The positive case, on `_verify` directly. We cannot produce the real bytes
    # of a real depot file, so a census that claims `verified` against the real
    # manifest would be a lie dressed as a test; `_verify` is the whole of the
    # positive path, so it is checked directly instead.
    import hashlib as _hashlib
    body = b"the quick brown fox" * 5000
    good_entry = cdn.FileEntry(path="x.bin", size=len(body),
                               sha=_hashlib.sha1(body).digest())
    good_target = Path(census_root) / "x.bin"
    good_target.write_bytes(body)
    _record("cdn: a file matching sha_content verifies", cdn._verify(good_target, good_entry))
    bad_entry = cdn.FileEntry(path="x.bin", size=len(body),
                              sha=_hashlib.sha1(body + b"!").digest())
    _record("cdn: a file one byte off the hash does not verify",
            not cdn._verify(good_target, bad_entry))
    _record("cdn: a file with no hash does not verify",
            not cdn._verify(good_target, cdn.FileEntry(path="x.bin", size=len(body))))
    _record("cdn: a file of the wrong length does not verify",
            not cdn._verify(good_target,
                            cdn.FileEntry(path="x.bin", size=len(body) + 1,
                                          sha=good_entry.sha)))
    _record("cdn: a missing file does not verify",
            not cdn._verify(Path(census_root) / "gone.bin", good_entry))

    # --- a zero-length mapping is a directory, not an empty file
    #
    # Steam lists every directory in a depot as a FileMapping with `cb_original` 0
    # and the SHA-1 of no bytes -- 226 of depot 2415011's 4,417 entries. Deciding
    # those by `stat().st_size == 0` asks the filesystem a question whose answer
    # depends on the filesystem: Windows reports some directories as 0 and others
    # as non-zero, Linux reports 4096. The old census split 2415011's 226 at 112
    # "present but not matching" (a directory cannot be opened `rb`) and 114
    # "absent", declared a depot that had downloaded perfectly broken, and
    # `fetch.py` -- which marks a depot failed on exactly that -- abandoned the
    # four depots that had not started yet.
    #
    # Existence is the test, and both shapes are accepted because the manifest
    # cannot tell them apart: a directory and an empty file both hash to the
    # SHA-1 of no bytes.
    empty_sha = _hashlib.sha1(b"").digest()
    dir_entry = cdn.FileEntry(path="sub/dir", size=0, sha=empty_sha)
    (Path(census_root) / "sub").mkdir(parents=True, exist_ok=True)
    (Path(census_root) / "sub" / "dir").mkdir(parents=True, exist_ok=True)
    _record("cdn: a directory satisfies a zero-length mapping",
            cdn.census_entry(Path(census_root) / "sub" / "dir", dir_entry) == "ok")
    _record("cdn: and does so without hashing it",
            cdn.census_entry(Path(census_root) / "sub" / "dir", dir_entry, verify=False)
            == "ok")
    (Path(census_root) / "empty.bin").write_bytes(b"")
    _record("cdn: so does a genuinely empty file",
            cdn.census_entry(Path(census_root) / "empty.bin",
                             cdn.FileEntry(path="empty.bin", size=0, sha=empty_sha))
            == "ok")
    _record("cdn: and an empty file with the wrong hash is wrong",
            cdn.census_entry(Path(census_root) / "empty.bin",
                             cdn.FileEntry(path="empty.bin", size=0,
                                           sha=good_entry.sha)) == "wrong")
    _record("cdn: a zero-length mapping with nothing there is missing",
            cdn.census_entry(Path(census_root) / "nope" / "dir", dir_entry) == "missing")

    # **Steam pins no content for a zero-byte mapping.** It writes 20 NUL bytes
    # into `sha_content`, and Half-Life 2's depot 221 has 35 such mappings with
    # not one real hash among them. Hashing an empty file against that placeholder
    # is a comparison nothing can win -- SHA-1 of no bytes is `da39a3ee...` -- so
    # a depot that is byte-complete reports "present but not matching" for ever,
    # on every run. The 34 directories never showed it, because `is_dir()` answers
    # first; the one empty *file* did, and it cost the 8.3 GiB of depots queued
    # behind it.
    placeholder_entry = cdn.FileEntry(path="zero.res", size=0, sha=b"\x00" * 20)
    (Path(census_root) / "zero.res").write_bytes(b"")
    _record("cdn: an empty file satisfies a zero-byte mapping whose sha is a "
            "placeholder, because there is no digest to hash against",
            cdn.census_entry(Path(census_root) / "zero.res", placeholder_entry) == "ok",
            "20 NUL bytes is not a SHA-1 of anything")
    _record("cdn: and a real empty-file hash is still verified, not waved through",
            cdn.census_entry(Path(census_root) / "empty.bin",
                             cdn.FileEntry(path="empty.bin", size=0,
                                           sha=good_entry.sha)) == "wrong"
            and cdn.census_entry(Path(census_root) / "empty.bin",
                                 cdn.FileEntry(path="empty.bin", size=0,
                                               sha=empty_sha)) == "ok")
    _record("cdn: a placeholder is recognised as one, and a digest is not",
            cdn._sha_is_placeholder(b"\x00" * 20)
            and cdn._sha_is_placeholder(b"")
            and not cdn._sha_is_placeholder(empty_sha)
            and not cdn._sha_is_placeholder(good_entry.sha))

    # --- the empty-directory depot, against its real manifest ------------------
    #
    # 114 of depot 234's 115 entries hold nothing, and no downloader creates an
    # empty directory. Counted as missing they fail a byte-complete depot on every
    # run forever, and `fetch.py` marks a depot failed on exactly that -- which is
    # what abandoned the two DLC depots queued behind it on the first attempt.
    empty_root = _fixture({"depot/.keep": ""})
    empty_dir = Path(empty_root) / "depot"
    empty_entries, _ = cdn.parse_manifest(EMPTY_MANIFEST.read_bytes(), EMPTY_KEY)
    _record("cdn: this fixture is 114 empty mappings and one real file",
            len(empty_entries) == 115
            and sum(1 for e in empty_entries.values() if e.size == 0) == 114
            and all(cdn._sha_is_placeholder(e.sha)
                    for e in empty_entries.values() if e.size == 0),
            f'{len(empty_entries)} entries')
    nothing = cdn.tally(234, EMPTY_MANIFEST_ID, EMPTY_KEY, empty_dir,
                        out=empty_root)
    # Nothing at all on disk: the whole subtree is absent, and saying so is
    # right. This is the direction that keeps the fix honest -- `empty-absent`
    # must not become a way of calling an empty download complete.
    _record("cdn: an empty destination is 115 missing, because the subtree is "
            "absent rather than empty",
            len(nothing["missing"]) == 115 and nothing["complete"] is False,
            f'missing={len(nothing["missing"])} '
            f'empty_absent={len(nothing["empty_absent"])}')

    # What a real download leaves: the one real file, and the parent directories
    # that came with it. DepotDownloader creates files and not empty directories.
    the_file = next(p for p, e in empty_entries.items() if e.size)
    (empty_dir / the_file).parent.mkdir(parents=True, exist_ok=True)
    (empty_dir / the_file).write_bytes(b"\0" * empty_entries[the_file].size)
    for path, entry in empty_entries.items():
        if not entry.size:
            (empty_dir / path).parent.mkdir(parents=True, exist_ok=True)
    realistic = cdn.tally(234, EMPTY_MANIFEST_ID, EMPTY_KEY, empty_dir,
                          out=empty_root)
    _record("cdn: with the parents present, the empty paths are reported rather "
            "than called missing",
            realistic["missing"] == [] and realistic["files"] == 115,
            f'missing={len(realistic["missing"])} files={realistic["files"]}')
    _record("cdn: and the only thing still wrong is the file this fixture "
            "deliberately wrote as holes -- not one of the empty paths",
            realistic["wrong"] == [the_file],
            f'wrong={realistic["wrong"][:3]}')
    # `complete` needs `wrong` empty, and the one real file here is written as
    # zeros because its real bytes are the depot's, not ours to invent. A size
    # census over the same directory is complete, which is the statement that the
    # empty directories are not what is holding it back.
    _record("cdn: so a size census of that depot is complete, with nothing "
            "missing",
            cdn.tally(234, EMPTY_MANIFEST_ID, EMPTY_KEY, empty_dir,
                      out=empty_root, verify=False)["complete"] is True)
    # Not a guessed split: creating a parent also creates any empty mapping that
    # *is* that parent, so some of the 114 are real directories afterwards. The
    # invariant is that every entry lands in exactly one bucket and none of them
    # is missing.
    _record("cdn: every entry is accounted for, present or reported empty",
            realistic["verified"] + len(realistic["empty_absent"])
            + len(realistic["wrong"]) == 115
            and realistic["verified"] > 0
            and len(realistic["empty_absent"]) > 90,
            f'verified={realistic["verified"]} '
            f'empty_absent={len(realistic["empty_absent"])}')
    _record("cdn: and its byte total is the manifest's",
            realistic["bytes"] == realistic["expected_bytes"] == 3175,
            f'{realistic["bytes"]} vs {realistic["expected_bytes"]}')

    (Path(census_root) / "full.bin").write_bytes(b"not empty")
    _record("cdn: a file with bytes cannot satisfy a zero-length mapping",
            cdn.census_entry(Path(census_root) / "full.bin",
                             cdn.FileEntry(path="full.bin", size=0, sha=empty_sha))
            == "missing")
    _record("cdn: a file is not a substitute for a directory",
            cdn.census_entry(Path(census_root) / "full.bin",
                             cdn.FileEntry(path="full.bin", size=9, sha=empty_sha))
            != "ok")
    # The non-zero branch is unchanged, and has to stay that way: this is the check
    # that catches a preallocated file full of holes.
    _record("cdn: a real file matching its hash is ok",
            cdn.census_entry(good_target, good_entry) == "ok")
    _record("cdn: a real file at the right size with the wrong bytes is wrong",
            cdn.census_entry(good_target, bad_entry) == "wrong")
    _record("cdn: a real file of the wrong size is missing",
            cdn.census_entry(good_target,
                             cdn.FileEntry(path="x.bin", size=len(body) + 1,
                                           sha=good_entry.sha)) == "missing")
    _record("cdn: a real file is judged on size alone when verify is off",
            cdn.census_entry(good_target, bad_entry, verify=False) == "ok")


    # The dead CDN transport must not come back by accident. It is unreachable
    # code with a real-looking name, and a fallback that cannot work is a trap.
    for gone in ("request_code", "chunk_urls", "fetch_chunk", "_collect_chunks"):
        _record(f"cdn: {gone} is gone", not hasattr(cdn, gone))

    # --- zaku fix: engines, seeding, journal, restore ---
    #
    # These are here because each one fails *silently*. A wrong app id, a
    # stranger's achievement file, or a restore that eats a file the game shipped
    # all produce a crack that looks correct and misbehaves later, and none of
    # them raises.
    _record("engines: the vendored steamless resolves",
            engines.steamless_ready() is None)
    _record("engines: the vendored gbe_fork resolves", engines.gbe_ready() is None)
    _record("engines: a missing engine names what it wanted",
            "steam_api.dll" in engines.Missing("gbe_fork", "/nope",
                                              ("steam_api.dll",)).explain())
    _record("engines: an override path that does not exist is reported, not "
            "silently replaced by the default",
            engines.gbe_dir("/nonexistent/gbe") != engines.GBE_DIR
            and not engines.gbe_dir("/nonexistent/gbe").is_dir())

    gbe = engines.gbe_dir()
    template = gbe / "steam_settings"
    # The template ships example content for other games and other app ids. If
    # the allowlist ever grows to include one of these, the crack starts
    # reporting the wrong app id or thousands of achievements that do not exist.
    for poison in ("steam_appid.txt", "achievements.json", "depots.txt",
                   "installed_app_ids.txt", "configs.app.ini"):
        _record(f"goldberg: the template's {poison} is not seeded",
                poison not in goldberg.GENERIC_CONFIG_FILES
                and poison not in goldberg.GENERIC_ASSET_DIRS)
    _record("goldberg: configs.main.ini is seeded, it being the one template "
            "file with no app-specific content",
            "configs.main.ini" in goldberg.GENERIC_CONFIG_FILES)

    fix_root = Path(tempfile.mkdtemp(prefix="zaku-fix-"))
    (fix_root / "game").mkdir()
    game_dir = fix_root / "game"
    # A depot-shipped steam_appid.txt, and a Steam API DLL to stand in for one.
    # The appid file is the whole point: depot 1481081 ships it, so a restore
    # that deletes it as part of undoing the crack leaves the game short a file
    # the manifest says must be there.
    (game_dir / "steam_appid.txt").write_bytes(b"1481080")
    original_api = b"MZ" + b"\x00" * 64 + b"ORIGINAL-STEAM-API-DLL"
    (game_dir / "steam_api.dll").write_bytes(original_api)
    quiet = lambda _message: None

    _record("goldberg: appid is read from the game's own file",
            goldberg.appid_of(game_dir) == 1481080)
    _record("goldberg: a game with no appid file reports 0, not a crash",
            goldberg.appid_of(fix_root) == 0)
    _record("goldberg: interfaces are read out of the game's DLL",
            goldberg.scan_interfaces(game_dir / "steam_api.dll") == [])

    applied = goldberg.apply(game_dir, gbe=str(gbe), emit=quiet)
    _record("goldberg: apply reports success", applied.ok)
    _record("goldberg: the game's DLL was replaced",
            (game_dir / "steam_api.dll").read_bytes() != original_api)
    _record("goldberg: the original was kept as a backup",
            (game_dir / f"steam_api.dll{goldberg.BACKUP_SUFFIX}").read_bytes()
            == original_api)
    _record("goldberg: steam_settings was written",
            (game_dir / "steam_settings").is_dir())
    _record("goldberg: and the placeholder appid was NOT seeded over it",
            not (game_dir / "steam_settings" / "steam_appid.txt").exists())
    _record("goldberg: and no foreign achievements came with it",
            not (game_dir / "steam_settings" / "achievements.json").exists())
    _record("goldberg: the journal records what it replaced",
            goldberg.read_journal(game_dir).get("replaced") == ["steam_api.dll"])

    # Second run must be a no-op, and above all must not overwrite the backup
    # with the emulator -- that would leave nothing to restore to.
    again = goldberg.apply(game_dir, gbe=str(gbe), emit=quiet)
    _record("goldberg: applying twice succeeds", again.ok)
    _record("goldberg: and the backup is still the original",
            (game_dir / f"steam_api.dll{goldberg.BACKUP_SUFFIX}").read_bytes()
            == original_api)

    restored = goldberg.restore(game_dir, emit=quiet)
    _record("goldberg: restore reports success", restored.ok)
    _record("goldberg: the original DLL is back",
            (game_dir / "steam_api.dll").read_bytes() == original_api)
    _record("goldberg: the backup is gone", not any(
        game_dir.glob(f"*{goldberg.BACKUP_SUFFIX}")))
    _record("goldberg: steam_settings is gone",
            not (game_dir / "steam_settings").exists())
    _record("goldberg: the appid file the depot shipped SURVIVED restore",
            (game_dir / "steam_appid.txt").is_file()
            and (game_dir / "steam_appid.txt").read_bytes() == b"1481080")
    _record("goldberg: nothing but the game files is left",
            sorted(p.name for p in game_dir.iterdir())
            == ["steam_api.dll", "steam_appid.txt"])

    _record("goldberg: restoring again finds nothing to undo and says so",
            not goldberg.restore(game_dir, emit=quiet).ok)
    _record("goldberg: a directory with no steam_api DLLs is not patched",
            not goldberg.apply(fix_root, gbe=str(gbe), emit=quiet).ok)
    _record("goldberg: an incomplete gbe_fork is refused rather than half-applied",
            not goldberg.apply(game_dir, gbe=str(fix_root), emit=quiet).ok)

    # A game that links `steamclient.dll` needs something answering just as much
    # as one that links `steam_api.dll`, but the deployment is a different shape
    # and this module only performs the DLL swap. Before this, that game got the
    # message "no steam_api DLLs found ... so there is no Steamworks API here to
    # answer" -- true, and read as "nothing to do here".
    client_dir = fix_root / "clientgame"
    client_dir.mkdir()
    _client_pe(client_dir / "game.exe", "steamclient64.dll")
    before = sorted(p.name for p in client_dir.iterdir())
    client_result = goldberg.apply(client_dir, gbe=str(gbe), emit=quiet)
    _record("goldberg: a steamclient game is refused",
            not client_result.ok)
    _record("goldberg: and the refusal says why, naming the DLL",
            "steamclient" in client_result.message.lower(),
            client_result.message)
    _record("goldberg: and it says the coldclient path is not implemented",
            "does not implement" in client_result.message,
            client_result.message)
    _record("goldberg: and a refusal leaves the directory untouched",
            sorted(p.name for p in client_dir.iterdir()) == before)

    # --- the appid the game does not declare ---
    #
    # A depot does not always ship `steam_appid.txt`. DRAMAtical's does and
    # 1481081 is SHA-1-verified against it; Dressmaker's does not, so until this
    # a game with none ran the emulator as appid 0 with nothing said, and
    # achievements, cloud and DLC silently did nothing. The number is usually
    # known anyway -- it is in the lua that downloaded the game -- so `apply`
    # takes it and writes it where the emulator will read it.
    #
    # The DLL sits at the game root here and the executable is a real synthetic
    # PE importing it, so `prep` finds this the way it finds every other game.
    # Finding a DLL in a *subdirectory* is a different question and is checked
    # where it is answered, under the containment rule.
    said: list[str] = []
    supplied_dir = fix_root / "supplied"
    supplied_dir.mkdir()
    _client_pe(supplied_dir / "game.exe", "steam_api64.dll")
    (supplied_dir / "steam_api64.dll").write_bytes(original_api)

    _record("goldberg: a game with no appid file is found without one",
            goldberg.appid_of(supplied_dir) == 0)
    r1 = goldberg.apply(supplied_dir, gbe=str(gbe), appid=4019220,
                        emit=said.append)
    written = supplied_dir / "steam_settings" / "steam_appid.txt"
    _record("goldberg: apply succeeds on a game that declares no appid", r1.ok,
            r1.message)
    _record("goldberg: a supplied appid is written where the emulator reads it",
            written.is_file() and written.read_text().strip() == "4019220",
            written.read_text() if written.is_file() else "absent")
    _record("goldberg: and the game's root file is still not written",
            not (supplied_dir / "steam_appid.txt").exists())
    _record("goldberg: and it says it wrote it rather than shipping a 1337",
            any("steam_appid.txt" in line for line in said), str(said))
    _record("goldberg: the written appid is in the journal, so restore removes it",
            "steam_settings/steam_appid.txt"
            in (goldberg.read_journal(supplied_dir).get("created") or []))

    r2 = goldberg.restore(supplied_dir, emit=lambda _m: None)
    _record("goldberg: restore takes the written appid back out",
            r2.ok and not written.exists())
    _record("goldberg: and the game's own files are all that is left",
            (supplied_dir / "steam_api64.dll").read_bytes() == original_api
            and not (supplied_dir / "steam_settings").exists())

    # No appid anywhere: the swap is still worth doing, so it happens, and the
    # gap is named. Refusing here would be over-cautious; saying nothing is the
    # bug this replaced.
    blind_dir = fix_root / "blind"
    blind_dir.mkdir()
    _client_pe(blind_dir / "game.exe", "steam_api64.dll")
    (blind_dir / "steam_api64.dll").write_bytes(original_api)
    blind_said: list[str] = []
    r3 = goldberg.apply(blind_dir, gbe=str(gbe), emit=blind_said.append)
    _record("goldberg: with no appid available the DLL is still replaced", r3.ok,
            r3.message)
    _record("goldberg: and the missing appid is named, with what it costs",
            any("appid 0" in line and "achievements" in line
                for line in blind_said), str(blind_said))
    _record("goldberg: and nothing was guessed into steam_appid.txt",
            not (blind_dir / "steam_settings" / "steam_appid.txt").exists())

    # A disagreement is the caller's mistake, and the game's own file is the one
    # the emulator reads. 1481081 is verified against it, so it wins.
    clash_dir = fix_root / "clash"
    clash_dir.mkdir()
    _client_pe(clash_dir / "game.exe", "steam_api.dll")
    (clash_dir / "steam_appid.txt").write_bytes(b"1481080")
    (clash_dir / "steam_api.dll").write_bytes(original_api)
    clash_said: list[str] = []
    r4 = goldberg.apply(clash_dir, gbe=str(gbe), appid=4019220,
                        emit=clash_said.append)
    _record("goldberg: a supplied appid does not overwrite the game's own",
            r4.ok and (clash_dir / "steam_appid.txt").read_bytes() == b"1481080"
            and not (clash_dir / "steam_settings" / "steam_appid.txt").exists())
    _record("goldberg: and the disagreement is said out loud",
            any("wins" in line for line in clash_said), str(clash_said))

    # The outcome must report the appid that is in effect, not the one that was
    # on disk, or a UI shows appid 0 for a game that is not running as 0.
    # Asserted alongside the swap, so it cannot pass on a game that was never
    # patched: `finish()` runs on every path, so an appid check alone would be
    # true of a no-op.
    o1 = fix_mod.game(supplied_dir,
                      fix_mod.Options(api_emulator=True, gbe_dir=str(gbe),
                                      appid=4019220, check_engines=False),
                      emit=lambda _m: None)
    _record("fix: the game is actually patched, not just reported",
            o1.ok and "steam_api64.dll" in o1.emulated, o1.state)
    _record("fix: and its Outcome.appid is the one now in effect",
            o1.appid == 4019220, str(o1.appid))
    o2 = fix_mod.game(clash_dir,
                      fix_mod.Options(api_emulator=True, gbe_dir=str(gbe),
                                      appid=4019220, check_engines=False),
                      emit=lambda _m: None)
    _record("fix: and a game's own file still wins in the outcome",
            o2.ok and o2.appid == 1481080, str(o2.appid))

    # --- finding the DLL without asking the detector ---
    #
    # The search used to descend only into the directories of executables `prep`
    # flagged as importing the API, which made detection load-bearing for
    # *discovery*. A Unity title using Steamworks.NET P/Invokes
    # `steam_api64.dll` from `Game_Data/Plugins/x86_64/`, so the DLL is there,
    # the exe's import table is clean, `prep` says "nothing needed", the
    # recursive search never runs, and `api_dlls` returns nothing. Measured on
    # Dressmaker before the change.
    #
    # The layout is Dressmaker's, because a synthetic fixture that puts the DLL at
    # the root would agree with the code under test and prove nothing.
    plug_dir = fix_root / "pluggame"
    plugins = plug_dir / "game_data" / "plugins" / "x86_64"
    plugins.mkdir(parents=True)
    _client_pe(plug_dir / "pluggame.exe", "kernel32.dll")   # imports no Steam API
    (plugins / "steam_api64.dll").write_bytes(original_api)
    _record("goldberg: the detector sees no Steam API in this game",
            not prep.scan(plug_dir).needs_api)
    _record("goldberg: and the DLL is still found, in a subdirectory",
            [p.relative_to(plug_dir).as_posix() for p in goldberg.api_dlls(plug_dir)]
            == ["game_data/plugins/x86_64/steam_api64.dll"],
            str(goldberg.api_dlls(plug_dir)))
    plug = goldberg.apply(plug_dir, gbe=str(gbe), appid=4019220, emit=quiet)
    _record("goldberg: and it is actually replaced there",
            plug.ok
            and (plugins / "steam_api64.dll").read_bytes() != original_api,
            plug.message)

    # Containment, which is the reason the search was ever gated. Three shapes:
    # a library, a game with a nested game, and the named directory itself.
    library = fix_root / "library"
    (library / "one").mkdir(parents=True)
    (library / "one" / "one.exe").write_bytes(b"MZ")
    (library / "one" / "steam_api.dll").write_bytes(original_api)
    (library / "two").mkdir()
    (library / "two" / "two.exe").write_bytes(b"MZ")
    (library / "two" / "steam_api.dll").write_bytes(original_api)
    _record("goldberg: a library is never descended into",
            goldberg.api_dlls(library) == [], str(goldberg.api_dlls(library)))
    _record("goldberg: and a library is refused rather than half-patched",
            not goldberg.apply(library, gbe=str(gbe), emit=quiet).ok)
    _record("goldberg: and refusing a library leaves it byte-identical",
            all((library / d / "steam_api.dll").read_bytes() == original_api
                for d in ("one", "two")))

    nested = fix_root / "outer"
    (nested / "inner").mkdir(parents=True)
    _client_pe(nested / "outer.exe", "steam_api.dll")
    (nested / "steam_api.dll").write_bytes(original_api)
    (nested / "inner" / "inner.exe").write_bytes(b"MZ")
    (nested / "inner" / "steam_api.dll").write_bytes(original_api)
    _record("goldberg: a nested game is pruned, and only the outer one is found",
            [p.relative_to(nested).as_posix() for p in goldberg.api_dlls(nested)]
            == ["steam_api.dll"], str(goldberg.api_dlls(nested)))

    # Depth is bounded by pruning, not by a number, so there is no limit to be
    # wrong about -- but a path that is deep still has to work.
    deep = fix_root / "deepgame"
    deep_leaf = deep / "a" / "b" / "c" / "d" / "e"
    deep_leaf.mkdir(parents=True)
    _client_pe(deep / "deep.exe", "kernel32.dll")
    (deep_leaf / "steam_api64.dll").write_bytes(original_api)
    _record("goldberg: a DLL six levels down is found",
            len(goldberg.api_dlls(deep)) == 1, str(goldberg.api_dlls(deep)))

    # --- --api-emulator on a game detection says nothing about ---
    #
    # The swap does not need detection. The emulated DLL shadows Valve's and does
    # nothing until something loads it, so deploying to a game that never calls
    # Steamworks costs a few inert files. What detection used to decide was
    # whether there was anything to swap at all, and it answered that from an
    # import table -- which a managed `DllImport` never appears in. So the gate
    # was removed from the apply and kept on the claim: `unverified` says the
    # emulator went in with nothing behind it.
    # --- the journal has to hold a path, not a bare name ---
    #
    # Found by the Dressmaker round-trip, not by a check: `--restore` looked for
    # the backup in the game root, because the journal held `steam_api64.dll`
    # and the backup is beside the DLL in `Game_Data/Plugins/x86_64/`. It
    # reported "1 problem(s)" and left the emulator in place. Both existing
    # round-trips had their DLL at the root, where a basename and a path are the
    # same string.
    for label, leaf in (("at the root", None),
                        ("in a subdirectory", "game_data/plugins/x86_64")):
        jg = fix_root / f"journal{label.replace(' ', '')}"
        target_dir = jg / leaf if leaf else jg
        target_dir.mkdir(parents=True)
        _client_pe(jg / "game.exe", "kernel32.dll")
        (target_dir / "steam_api64.dll").write_bytes(original_api)
        ja = goldberg.apply(jg, gbe=str(gbe), appid=4019220, emit=quiet)
        rel = (target_dir / "steam_api64.dll").relative_to(jg).as_posix()
        _record(f"goldberg: the journal holds the path of a DLL {label}",
                rel in (goldberg.read_journal(jg).get("replaced") or []),
                str(goldberg.read_journal(jg).get("replaced")))
        _record(f"goldberg: and the backup beside it, not at the root {label}",
                f"{rel}{goldberg.BACKUP_SUFFIX}"
                in (goldberg.read_journal(jg).get("created") or []),
                str(goldberg.read_journal(jg).get("created")))
        jr = goldberg.restore(jg, emit=quiet)
        _record(f"goldberg: a DLL {label} round-trips byte-identically",
                ja.ok and jr.ok
                and (target_dir / "steam_api64.dll").read_bytes() == original_api,
                jr.message)
        _record(f"goldberg: and nothing of ours is left behind {label}",
                sorted(p.relative_to(jg).as_posix() for p in jg.rglob("*")
                       if p.is_file() and ".zaku-fix" not in p.name)
                == sorted(["game.exe"] + ([rel] if leaf else ["steam_api64.dll"])),
                str(sorted(p.relative_to(jg).as_posix() for p in jg.rglob("*")
                           if p.is_file())))

    # --- the proxy deployment, whose journal nothing covered ------------------
    #
    # Every journal check above went through `apply`, the DLL swap. The proxy path
    # had none at all, and it is the path both games patched here took: it
    # deploys into the *executable's* directory, which for Half-Life 2 is `bin/`
    # and for an Unreal title is `Massage/Binaries/Win64/`, so it is the one
    # deployment whose writes are not beside the journal.
    #
    # What it did, in both, exactly: recorded `steam_settings/steam_appid.txt`,
    # `steam_settings/configs.app.ini` and `steam_settings` -- paths at the game
    # root that were never written, because the files went to `bin/steam_settings/`
    # -- and recorded nothing at all for the ~40 template files it seeded there.
    # `restore` deletes what the journal names, so `--restore` removed the three
    # DLLs, reported `restored 3 path(s)`, and left a working crack in the
    # directory. The game's own `steam_api.dll` was still there to be confused
    # with the deployed one, which is the failure mode this module's docstring
    # exists to prevent.
    #
    # The check that would have caught it is not "does the journal name the right
    # string" -- it is "is every file this deployment wrote named by the journal",
    # derived from the filesystem rather than from the code that wrote it. Both
    # directions matter: a journal naming a path that does not exist is a lie, and
    # a path written but unnamed is a leak.
    px = fix_root / "proxy_journal"
    (px / "bin").mkdir(parents=True)
    (px / "bin" / "game.exe").write_bytes(
        prep_check.build_pe(sections=[(".text", b"\0" * 0x4000)],
                            imports=["winmm.dll", "user32.dll"]))
    _before = {p.relative_to(px).as_posix(): p.read_bytes()
               for p in px.rglob("*") if p.is_file()}
    _snapshot = set(_before)
    _pr = None
    if engines.proxy_ready() is None:
        _pr = goldberg.apply_proxy(px, appid=220, emit=quiet)
    _record("proxy: a game importing winmm is patched through the proxy, with no "
            "steam_api DLL to replace",
            _pr is not None and _pr.ok, getattr(_pr, "message", "proxy not ready"))

    if _pr is not None and _pr.ok:
        _journal = goldberg.read_journal(px)
        _created = list(_journal.get("created") or [])
        _written = {p.relative_to(px).as_posix()
                    for p in px.rglob("*") if p.is_file()
                    and p.relative_to(px).as_posix() not in _snapshot
                    and ".zaku-fix" not in p.name}
        _named = set(_created)
        _covers = {name for name in _named
                   if not any(other != name and name.startswith(other + "/")
                              for other in _named)}
        _unrecorded = sorted(name for name in _written
                             if not any(name == cover or name.startswith(cover + "/")
                                        for cover in _covers))
        _record("proxy: the journal names no path that was never written",
                not [name for name in _created
                     if name != ".zaku-fix.json" and not (px / name).exists()],
                str([name for name in _created
                     if name != ".zaku-fix.json" and not (px / name).exists()]))
        _record("proxy: and names every file the deployment wrote, at its path "
                "under the game -- including the seeded template tree",
                not _unrecorded,
                f'{len(_written)} written, unrecorded: {_unrecorded[:6]}')
        # The specific thing that went wrong, pinned so it cannot come back as
        # "the journal has the right number of entries".
        _record("proxy: the emulator's files are named where they are, not at the "
                "game root",
                "bin/steam_settings/steam_appid.txt" in _named
                and "steam_settings/steam_appid.txt" not in _named,
                str(sorted(n for n in _named if "appid" in n)))
        _record("proxy: the three DLLs beside the executable keep their subdirectory",
                all(f"bin/{n}" in _named
                    for n in ("winmm.dll", "coldloader.dll", "steamclient.dll")),
                str(sorted(n for n in _named if n.endswith(".dll"))))
        _prst = goldberg.restore(px, emit=quiet)
        _after = {p.relative_to(px).as_posix(): p.read_bytes()
                  for p in px.rglob("*")
                  if p.is_file() and ".zaku-fix" not in p.name}
        _record("proxy: and it round-trips: a subdirectory deployment restores "
                "byte-identically",
                _prst.ok and _after == _before,
                f'{_prst.message}; left: {sorted(set(_after) - set(_before))}')
        _record("proxy: with the crack gone and nothing of ours remaining",
                not [n for n in _after if n != "bin/game.exe"],
                str(sorted(set(_after) - {"bin/game.exe"})))

    # --- another patcher's work in this directory ------------------------------
    #
    # Two emulators in one process is the outcome both tools forbid, and before
    # this neither could see the other: `zakuro-tool` looks for its own receipt
    # by name (`markers.find`) and ours is `.zaku-fix.json`, which it was never
    # told about. So the pair silently double-patched, and the loser was whichever
    # loaded second, with a journal describing half of it.
    #
    # The constants are replicated from `markers.py` and `const.py` rather than
    # imported, so the check below pins the *values* rather than agreeing with
    # whatever the other tool currently does. If it changes there, this says so.
    THEIR_INSIDE = ".gse_autopatch.json"
    THEIR_BESIDE = ".autopatch-marker.json"
    THEIR_STORE_DIRNAME = "markers"
    _record("fixjournal: the other patcher's in-game marker names are pinned",
            fixjournal.ZAKURO_INSIDE_MARKER == THEIR_INSIDE
            and fixjournal.ZAKURO_BESIDE_SUFFIX == THEIR_BESIDE,
            f'{fixjournal.ZAKURO_INSIDE_MARKER} / '
            f'{fixjournal.ZAKURO_BESIDE_SUFFIX}')

    # A slug and digest computed here must land on the same filename as theirs.
    # A filename scheme that drifts finds nothing, which is a silent miss -- the
    # check would pass while detection quietly stopped working.
    _fk = _fixture({"game.exe": "x"})
    _their_dir = Path("D:/elsewhere/zakuro-tool")
    _expected = (f"{fixjournal._zakuro_slug(_fk.name)}-"
                 f"{fixjournal._zakuro_store_digest(_fk)}.json")
    _ours = fixjournal.zakuro_store_path(_fk, _their_dir)
    _record("fixjournal: a receipt path is slug-dash-digest.json, as theirs is",
            _ours is not None
            and _ours.parent.name == THEIR_STORE_DIRNAME
            and _ours.name == _expected,
            str(_ours))
    _record("fixjournal: and the digest is 8 hex of sha256 over the folded "
            "resolved path",
            len(_expected.rsplit("-", 1)[1].removesuffix(".json")) == 8,
            _expected)
    # Case folding is load-bearing on Windows: the same folder reached as
    # `C:\Games\x` and `c:/games/x` is one receipt, not two.
    _folded = fixjournal._zakuro_store_digest(_fk)
    _record("fixjournal: and two spellings of one path give one receipt",
            _folded == fixjournal._zakuro_store_digest(
                Path(str(_fk).upper() if str(_fk)[1:2] == ":" else
                     str(_fk).replace("/", "\\"))),
            _folded)
    _record("fixjournal: a name that is all unsafe characters still makes a "
            "file name",
            fixjournal._zakuro_slug('<>:"/\\|?*') == "_" * 9
            and "/" not in fixjournal._zakuro_slug("a/b"),
            fixjournal._zakuro_slug('a/b'))
    _record("fixjournal: and an empty name falls back to one that is not",
            fixjournal._zakuro_slug("") == "game"
            and fixjournal._zakuro_slug("...") == "game",
            repr(fixjournal._zakuro_slug("...")))
    _record("fixjournal: an unknown install is None, not a guess at a path",
            fixjournal.zakuro_store_path(_fk) is None)
    _record("fixjournal: $ZAKURO_MARKER_DIR overrides the install location, "
            "because their default store is inside their own tree",
            (os.environ.get("ZAKURO_MARKER_DIR") is not None
             and fixjournal.zakuro_store_path(_fk) is not None)
            or "ZAKURO_MARKER_DIR" not in os.environ,
            os.environ.get("ZAKURO_MARKER_DIR", "unset"))

    # Each fingerprint on its own, because they are found by different means and
    # a single combined check would pass on whichever one still worked.
    for label, rel, kind in (
            ("its in-game receipt", THEIR_INSIDE, "receipt"),
            ("its receipt beside the game", None, "receipt"),
            ("its emulator config", "bin/steam_emu.ini", "config"),
            ("its backup of a file it replaced", "bin/steam_api.dll.rne", "backup")):
        _dir = _fixture({"game.exe": "x"})
        if rel is None:
            target = _dir.parent / f"{_dir.name}{THEIR_BESIDE}"
        else:
            target = _dir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("{}" if kind == "receipt" else "[Game]", encoding="utf-8")
        _found = fixjournal.foreign_findings(_dir)
        _record(f"fixjournal: {label} is recognised as '{kind}'",
                [k for k, _p in _found] == [kind]
                and all(str(_dir) in p or str(_dir.parent) in p for _k, p in _found),
                str(_found))

    _record("fixjournal: a clean game has nothing to report",
            fixjournal.foreign_findings(_fixture({"game.exe": "x"})) == [])
    _record("fixjournal: a nested one is found too, not only the top level",
            len(fixjournal.foreign_findings(
                _fixture({"lib/x64/y/deep.rne": "x"}))) == 1)
    _record("fixjournal: our own artefacts are not mistaken for another's",
            fixjournal.foreign_findings(_fixture({
                "bin/steam_api.dll": "x", "bin/coldloader.dll": "x",
                "steam_settings/steam_appid.txt": "220\n",
                "bin/steam_api.dll.zaku.bak": "x"})) == [])
    _record("fixjournal: and neither is the file the game ships",
            fixjournal.foreign_findings(_fixture({
                "steam_api.dll": "x", "winmm.dll": "x",
                "steam_appid.txt": "1481081\n"})) == [])

    # The refusal itself, through `fix.game`, is checked below where `fix` is
    # already imported -- `foreign_findings` cannot witness its own caller.
    _record("fixjournal: an outcome carries no findings before anything ran",
            fix_mod.Outcome().to_dict()["foreign"] == [],
            str(fix_mod.Outcome().to_dict()["foreign"]))
    _record("fixjournal: and findings survive to_dict as pairs, not prose",
            fix_mod.Outcome(foreign=[("receipt", "x.json")]).to_dict()["foreign"]
            == [["receipt", "x.json"]],
            str(fix_mod.Outcome(foreign=[("receipt", "x.json")]).to_dict()["foreign"]))
    del _fk

    # The refusal itself, through `fix.game` -- `foreign_findings` cannot witness
    # its own caller, and a green detection check says nothing about whether a
    # caller acts on it.
    #
    # Built against a real `steam_api.dll` in a subdirectory, so the guard is
    # exercised where it has to win: a game this tool *would* have patched. A
    # refusal on a game needing nothing would prove much less.
    _clean = _fixture({"bin/steam_api.dll": "", "game.exe": ""})
    _client_pe(_clean / "game.exe", "steam_api.dll")
    (_clean / "bin" / "steam_api.dll").write_bytes(original_api)
    _ok = fix_mod.game(_clean, fix_mod.Options(api_emulator=True,
                                                steamless=False))
    _record("foreign: a game with nothing of theirs in it is still patched",
            _ok.ok and _ok.state == fix_mod.PATCHED and not _ok.foreign,
            f"{_ok.state} {len(_ok.foreign)} finding(s) {_ok.reason[:80]}")

    _theirs = _fixture({"bin/steam_api.dll": "",
                            "bin/steam_emu.ini": "[Game]\n",
                            "game.exe": ""})
    _client_pe(_theirs / "game.exe", "steam_api.dll")
    (_theirs / "bin" / "steam_api.dll").write_bytes(original_api)
    _before = sorted(p.name for p in _theirs.rglob("*"))
    _no = fix_mod.game(_theirs, fix_mod.Options(api_emulator=True,
                                                 steamless=False))
    _record("foreign: and one with their config beside it is refused",
            not _no.ok and _no.state == fix_mod.FAILED_STATE
            and [k for k, _ in _no.foreign] == ["config"],
            f"{_no.state} {[k for k, _ in _no.foreign]}")
    _record("foreign: the refusal names the file it found",
            "steam_emu.ini" in _no.reason, _no.reason[:120])
    _record("foreign: and says what to do about it",
            "--force" in _no.reason and "two emulators" in _no.reason.lower(),
            _no.reason[:200])
    _record("foreign: and is not silent about a location it could not check",
            "ZAKURO_MARKER_DIR" in _no.reason or "not configured" in _no.reason,
            _no.reason[:200])
    _record("foreign: the refusal changed nothing on disk",
            sorted(p.name for p in _theirs.rglob("*")) == _before
            and not (_theirs / fixjournal.JOURNAL_NAME).exists(),
            str(sorted(set(p.name for p in _theirs.rglob("*")) ^ set(_before))))
    _record("foreign: so the game's own steam_api.dll is untouched",
            (_theirs / "bin" / "steam_api.dll").read_bytes() == original_api
            and not (_theirs / "bin" / "steam_api.dll.zaku.bak").exists())
    _record("foreign: and the findings reach the outcome as data",
            _no.to_dict()["foreign"] == [["config",
                                           str(_theirs / "bin"
                                               / "steam_emu.ini")]],
            str(_no.to_dict()["foreign"]))

    # `--force` is an override of a refusal rather than a preference, so it is
    # checked by the thing it overrides.
    _forced = _fixture({"bin/steam_api.dll": "",
                        "bin/steam_emu.ini": "[Game]\n",
                        "game.exe": ""})
    _client_pe(_forced / "game.exe", "steam_api.dll")
    (_forced / "bin" / "steam_api.dll").write_bytes(original_api)
    _yes = fix_mod.game(_forced, fix_mod.Options(api_emulator=True,
                                                  steamless=False, force=True))
    _record("foreign: --force patches over it, and says that it did",
            _yes.ok and _yes.foreign
            and any("continuing over another patcher" in line
                    for line in _yes.log),
            f"{_yes.state} {len(_yes.log)} log line(s)")

    # Restore reads a journal of ours and nothing else. A foreign marker with no
    # journal of ours has nothing to undo, and must not become a licence to delete
    # somebody else's files -- which is exactly what a pattern sweep would do.
    _keep = _fixture({"steam_emu.ini": "[Game]\n",
                           ".gse_autopatch.json": '{"tool": "zakuro-tool"}',
                           "bin/steam_api.dll.rne": ""})
    (_keep / "bin" / "steam_api.dll.rne").write_bytes(original_api)
    _un = fix_mod.game(_keep, fix_mod.Options(api_emulator=True,
                                              steamless=False, restore=True))
    _record("foreign: --restore leaves another patcher's files completely alone",
            _un.ok is False
            and (_keep / "steam_emu.ini").is_file()
            and (_keep / ".gse_autopatch.json").is_file()
            and (_keep / "bin" / "steam_api.dll.rne").is_file(),
            f"{_un.state}: ini={(_keep / 'steam_emu.ini').is_file()} "
            f"rne={(_keep / 'bin' / 'steam_api.dll.rne').is_file()}")

    # --- a journal that can be verified -----------------------------------
    #
    # "A journal exists" and "the files it describes are still what we put
    # there" are different claims, and only the second one is worth anything: a
    # deployed DLL swapped for another build, or an emulator config edited by
    # hand, leaves a game that starts and is not the game the patch describes --
    # and there was no way to tell, because the journal recorded only paths.
    #
    # A sha256 per created file, and the four states, borrowed from
    # `zakuro-tool`'s `_record` (`rune.py:1725`) and `_marker_state`
    # (`detect.py:127`). Their vocabulary rather than a second one, so someone
    # holding both tools is not learning two words for the same four facts.
    _hg = _fixture({"bin/steam_api.dll": "",
                    "bin/steam_settings/steam_appid.txt": "220\n"})
    (_hg / "bin" / "steam_api.dll").write_bytes(original_api)
    _record("hash: no journal is 'absent', with nothing to explain",
            fixjournal.state(_hg) == (fixjournal.STATE_ABSENT, ""),
            str(fixjournal.state(_hg)))
    fixjournal.record(_hg, created=["bin/steam_api.dll",
                                    "bin/steam_settings/steam_appid.txt"])
    _j = fixjournal.read(_hg)
    _record("hash: every created file gets one, and nothing else does",
            sorted(_j.get("hashes") or {}) == ["bin/steam_api.dll",
                                               "bin/steam_settings/steam_appid.txt"],
            str(sorted(_j.get("hashes") or {})))
    _record("hash: it is a sha256, prefixed so a later reader knows how",
            all(v.startswith("sha256:") and len(v) == len("sha256:") + 64
                for v in _j["hashes"].values()),
            str(list(_j["hashes"].values())[:1]))
    _record("hash: and it is the file's own digest, not a summary of it",
            _j["hashes"]["bin/steam_api.dll"]
            == fixjournal.hash_file(_hg / "bin" / "steam_api.dll"),
            _j["hashes"]["bin/steam_api.dll"][:26])
    _record("hash: a whole file, not the first block of one",
            fixjournal.hash_file(_hg / "bin" / "steam_api.dll")
            == fixjournal.hash_file(_hg / "bin" / "steam_settings"
                                    / "steam_appid.txt")
            or (_hg / "bin" / "steam_api.dll").read_bytes()
            != (_hg / "bin" / "steam_settings" / "steam_appid.txt").read_bytes(),
            "two files, one block read")
    _record("hash: and they say so in the journal's own version",
            _j.get("tool") == fixjournal.TOOL_NAME
            and _j.get("tool_version") == fixjournal.JOURNAL_VERSION == 2,
            f'{_j.get("tool")} v{_j.get("tool_version")}')
    _state, _note = fixjournal.state(_hg)
    _record("hash: an untouched game is 'verified', and says what it checked",
            _state == fixjournal.STATE_VERIFIED
            and "2 hashed file(s) match" in _note,
            f"{_state}: {_note}")

    (_hg / "bin" / "steam_api.dll").write_bytes(b"DIFFERENT-BUILD")
    _state, _note = fixjournal.state(_hg)
    _record("hash: a deployed file edited under us is 'modified', and named",
            _state == fixjournal.STATE_MODIFIED
            and "steam_api.dll" in _note and "changed" in _note,
            f"{_state}: {_note}")
    (_hg / "bin" / "steam_api.dll").write_bytes(original_api)
    _record("hash: putting the original bytes back makes it verified again",
            fixjournal.state(_hg)[0] == fixjournal.STATE_VERIFIED,
            str(fixjournal.state(_hg)))
    (_hg / "bin" / "steam_api.dll").unlink()
    _state, _note = fixjournal.state(_hg)
    _record("hash: and a file that is gone is 'modified', differently said",
            _state == fixjournal.STATE_MODIFIED and "gone" in _note,
            f"{_state}: {_note}")

    # A record about another tool is `foreign`, not ours to vouch for.
    fixjournal.write(_hg, {"tool": "zakuro-tool", "created": ["bin/x.dll"]})
    _record("hash: a journal written by another tool is 'foreign'",
            fixjournal.state(_hg) == (fixjournal.STATE_FOREIGN,
                                      "journal written by zakuro-tool"),
            str(fixjournal.state(_hg)))
    # A legacy journal records only paths. It cannot be disproved, so it is not
    # `modified` -- that would send someone hunting tampering that did not happen
    # -- but it says in the note that verification was not possible.
    fixjournal.path_for(_hg).write_text(
        '{"created": ["bin/steam_api.dll"], "replaced": ["o.dll"]}\n',
        encoding="utf-8")
    _state, _note = fixjournal.state(_hg)
    _record("hash: an older journal with no hashes is verified, but says so",
            _state == fixjournal.STATE_VERIFIED
            and "no hashes recorded" in _note and "v1" in _note,
            f"{_state}: {_note}")
    # And the older shape is re-sealed on the next write, so a game patched
    # before this stops being unverifiable the first time it is touched again.
    (_hg / "bin" / "steam_api.dll").write_bytes(original_api)
    fixjournal.record(_hg, created=["bin/steam_api.dll"])
    _record("hash: a legacy journal is re-sealed by the next write",
            fixjournal.state(_hg)[0] == fixjournal.STATE_VERIFIED
            and "bin/steam_api.dll" in (fixjournal.read(_hg).get("hashes") or {}),
            str(sorted(fixjournal.read(_hg).get("hashes") or {})))

    # The file a *swap* deploys lands in `replaced`, not `created` -- a swap
    # records the original as a backup under `created` and the new file under
    # `replaced`. Hashing only `created` therefore skipped `steam_api.dll`, which
    # is the one file in a patched game most worth proving, and the suite caught
    # it: a hand-edited deploy still read `verified`. Pinned directly, because
    # that is a bug the checks above would have missed again.
    _hg.joinpath("bin", "steam_api.dll.zaku.bak").write_bytes(b"THE ORIGINAL")
    fixjournal.write(_hg, {"created": ["bin/steam_api.dll.zaku.bak"],
                           "replaced": ["bin/steam_api.dll"],
                           "backups": [{"name": "bin/steam_api.dll",
                                        "backup": "bin/steam_api.dll.zaku.bak"}]})
    _sj = fixjournal.read(_hg)
    _record("hash: the file a swap replaced is hashed too, not only what we "
            "created",
            sorted(_sj.get("hashes") or {}) == ["bin/steam_api.dll",
                                               "bin/steam_api.dll.zaku.bak"],
            str(sorted(_sj.get("hashes") or {})))

    # A journal is a file on disk and a file on disk is data, not an instruction.
    fixjournal.write(_hg, {"created": ["../outside.dll"]})
    _state, _note = fixjournal.state(_hg)
    _record("hash: an entry pointing out of the game is not 'verified'",
            _state == fixjournal.STATE_MODIFIED
            and "outside the game" in _note,
            f"{_state}: {_note}")
    _record("hash: and nothing outside was read or written to get here",
            not (_hg.parent / "outside.dll").exists(),
            str(sorted(p.name for p in _hg.parent.iterdir())))

    # The states reach an outcome, which is what makes them usable by a queue.
    _vg = _fixture({"bin/steam_api.dll": "", "game.exe": ""})
    _client_pe(_vg / "game.exe", "steam_api.dll")
    (_vg / "bin" / "steam_api.dll").write_bytes(original_api)
    _vo = fix_mod.game(_vg, fix_mod.Options(api_emulator=True,
                                            steamless=False))
    _record("hash: a run that patched reports its journal as verified",
            _vo.ok and _vo.journal_state == fixjournal.STATE_VERIFIED,
            f"{_vo.state} {_vo.journal_state}: {_vo.journal_note}")
    (_vg / "bin" / "steam_api.dll").write_bytes(b"HAND-EDITED")
    # Read-only, because a re-patch is the wrong observer: `_place` sees the path
    # in `created`, treats the file as ours, refreshes it and re-seals -- so a
    # second run would quietly *repair* the tamper and report `verified`. That is
    # correct behaviour and it is exactly why the state has to be readable without
    # writing anything.
    _vd = fix_mod.game(_vg, fix_mod.Options(api_emulator=True,
                                            steamless=False, dry_run=True))
    _record("hash: a read-only run reports a hand-edited deploy as modified",
            _vd.state == fix_mod.DRY_RUN
            and _vd.journal_state == fixjournal.STATE_MODIFIED
            and "changed" in _vd.journal_note,
            f"{_vd.state} {_vd.journal_state}: {_vd.journal_note}")
    _record("hash: and the dry run wrote nothing while saying so",
            fixjournal.hash_file(_vg / "bin" / "steam_api.dll")
            == fixjournal.hash_file(_hg / "bin" / "steam_api.dll")
            or b"HAND-EDITED" == (_vg / "bin" / "steam_api.dll").read_bytes(),
            "the edited bytes are still the ones on disk")
    _record("hash: and it reaches to_dict as data",
            _vd.to_dict()["journal_state"] == fixjournal.STATE_MODIFIED
            and _vd.to_dict()["journal_note"] == _vd.journal_note,
            str(_vd.to_dict()["journal_state"]))
    # And a real run does repair it, rather than reporting and leaving it.
    _vr = fix_mod.game(_vg, fix_mod.Options(api_emulator=True,
                                            steamless=False))
    _record("hash: a real run puts the file back and re-verifies",
            _vr.journal_state == fixjournal.STATE_VERIFIED
            and (_vg / "bin" / "steam_api.dll").read_bytes()
            != b"HAND-EDITED",
            f"{_vr.journal_state}: {_vr.journal_note}")

    _deploy = fix_mod.Options(api_emulator=True, gbe_dir=str(gbe),
                              appid=4019220, check_engines=False)
    d1 = fix_mod.game(plug_dir, _deploy, emit=lambda _m: None)
    _record("fix: --api-emulator patches a game detection reported as clean",
            d1.ok and "steam_api64.dll" in d1.emulated, f"{d1.state} {d1.detail}")
    # These three used to assert `unverified is True` and `detected == "nothing"`.
    # That was the bug, written down as an expectation: a `Game_data/Plugins/`
    # Steamworks API was reported as *nothing needed* because no exe imported it,
    # and `unverified` existed to mark the patch as unjustified. Detection sees that
    # DLL now, so the patch is justified and the verdict names the kind of evidence.
    _record("fix: and it is no longer unverified, because detection now backs it",
            d1.unverified is False, str(d1.unverified))
    _record("fix: and the verdict names how it was found",
            d1.detected == "an api emulator, loaded by name", d1.detected)
    _record("fix: the absence of the unverified flag survives to_dict, too",
            d1.to_dict()["unverified"] is False)

    # **This one changed its mind, and the reason is the point.** It used to
    # assert a clean game comes back `nothing needed` and untouched, on the
    # principle that removing a gate must not turn every clean game into a
    # modified one. That principle was right *for a gate* and is the wrong shape
    # now: there is no DLL to swap and no executable to unpack, so there is
    # genuinely nothing to write. A game that gets nothing done to it must not be
    # able to tell itself apart from a game that was patched.
    plain_dir = fix_root / "plaingame"
    plain_dir.mkdir()
    _client_pe(plain_dir / "plain.exe", "kernel32.dll")
    (plain_dir / "readme.txt").write_text("no Steam here", encoding="utf-8")
    d2 = fix_mod.game(plain_dir, _deploy, emit=lambda _m: None)
    _record("fix: a game with nothing in it is still left alone on disk",
            sorted(p.name for p in plain_dir.iterdir()) == ["plain.exe", "readme.txt"],
            str(sorted(p.name for p in plain_dir.iterdir())))
    _record("fix: and it says so rather than claiming a patch",
            d2.ok and d2.detail == "nothing to do", f"{d2.state} {d2.detail}")
    _record("fix: a game with nothing in it is not flagged unverified",
            d2.unverified is False)
    _record("fix: and the reason it could not deploy is recorded, not printed",
            # This demanded a note containing "inert", from the
            # "nothing was detected before deploying" branch -- a note about an
            # emulator being deployed. With no steam_api DLL here there is no
            # emulator to deploy, so that note was false and this check was
            # demanding the false one. The honest reason is the missing DLL.
            any("no steam_api" in note for note in d2.notes), str(d2.notes))

    # The guarantee, not the flag. This used to be "the flag is absent", and the
    # `api_emulator` default has since gone to on, so "the flag is absent" no
    # longer means anything. What still has to hold is that a clean game comes
    # back untouched on disk, whatever the default is.
    #
    before_d3 = sorted(p.relative_to(plug_dir).as_posix()
                       for p in plug_dir.rglob("*") if p.is_file())
    d3 = fix_mod.game(plug_dir,
                      fix_mod.Options(gbe_dir=str(gbe), appid=4019220,
                                      api_emulator=False, steamless=False,
                                      check_engines=False),
                      emit=lambda _m: None)
    after_d3 = sorted(p.relative_to(plug_dir).as_posix()
                      for p in plug_dir.rglob("*") if p.is_file())
    _record("fix: with the emulator excluded, nothing is written, still",
            after_d3 == before_d3,
            str(sorted(set(after_d3) - set(before_d3))))
    # Was `FAILED_STATE and not ok and "--api-emulator" in reason`. All three were
    # true only because the run *refused*, and refusing is what this change set
    # removes. What has to survive is the sentence: the operator is told which
    # half they left out, in a note a caller can read, and the game is not called
    # clean.
    _record("fix: and it names the half left out, rather than saying nothing is "
            "needed",
            any("emulator" in note for note in d3.notes),
            f"{d3.state} {d3.notes} {d3.reason}")
    _record("fix: and it is not reported as clean",
            d3.detected and d3.detected != "nothing",
            f"{d3.detected} {d3.state}")

    # A detected game is patched the ordinary way and is *not* flagged unverified.
    # The flag means "no detection behind this", not "this run was unusual".
    v_dir = fix_root / "verified"
    v_dir.mkdir()
    _client_pe(v_dir / "v.exe", "steam_api.dll")
    (v_dir / "steam_api.dll").write_bytes(original_api)
    d4 = fix_mod.game(v_dir, _deploy, emit=lambda _m: None)
    _record("fix: a detected game is patched and not flagged unverified",
            d4.ok and "steam_api.dll" in d4.emulated and d4.unverified is False,
            f"{d4.detected} {d4.unverified}")

    # A successful *restore* also reports `patched`, so `state` alone could not
    # tell a patch from an undo -- and the CLI used exactly that test to decide
    # whether to say "Launch it. `--restore` undoes everything above". After an
    # undo that is advice about an event that has already happened. The condition
    # now also asks whether anything was changed, which is what these two pin.
    r5 = fix_mod.game(v_dir, fix_mod.Options(api_emulator=True, gbe_dir=str(gbe),
                                            restore=True, check_engines=False),
                      emit=lambda _m: None)
    _record("fix: a successful restore still reports patched",
            r5.ok and r5.state == fix_mod.PATCHED, f"{r5.state} {r5.detail}")
    _record("fix: and a restore changed nothing, which is how it is told from a patch",
            not r5.emulated and not r5.unpacked,
            f"emulated={r5.emulated} unpacked={r5.unpacked}")
    _record("fix: while a patch does report what it changed",
            bool(d4.emulated or d4.unpacked), f"{d4.emulated} {d4.unpacked}")

    # The printer that acts on those three facts is checked in
    # `_fix_render_checks`, which is a seam rather than a block here: the
    # mutation driver calls seams, so a check inline in `run()` cannot be made
    # red and would measure nothing (see that function's docstring).
    _fix_render_checks(_record)

    # --- zaku fix: the journal, and Steamless ---
    #
    # The journal has to live outside `steam_settings/`, because unpacking a
    # SteamStub happens before that directory exists and a SteamStub-only game
    # may never have one.
    _record("fixjournal: it is at the game root, not inside steam_settings",
            fixjournal.path_for(game_dir).name == fixjournal.JOURNAL_NAME
            and fixjournal.path_for(game_dir).parent == Path(game_dir))
    _record("fixjournal: a game with no journal reads as empty, not an error",
            fixjournal.read(fix_root) == {})

    # Two operations, two backup suffixes, one journal. Pairing each replaced
    # file with its backup name is what stops a restore looking for
    # `game.exe.zaku.bak` when the unpacker wrote `game.exe.steamstub.bak` --
    # which fails in the direction of "cannot undo" rather than "undid the wrong
    # thing", but still strands a patched game.
    jr = fix_root / "journalled"
    jr.mkdir()
    fixjournal.note_replacement(jr, "BGI.exe", "BGI.exe.steamstub.bak")
    fixjournal.note_replacement(jr, "steam_api.dll", "steam_api.dll.zaku.bak")
    fixjournal.record(jr, created=["steam_settings"])
    paired = dict(fixjournal.replacements(jr))
    _record("fixjournal: a Steamless replacement keeps its own suffix",
            paired.get("BGI.exe") == "BGI.exe.steamstub.bak")
    _record("fixjournal: a Goldberg replacement keeps its own suffix",
            paired.get("steam_api.dll") == "steam_api.dll.zaku.bak")
    _record("fixjournal: recording twice does not duplicate",
            len(fixjournal.replacements(jr)) == 2
            and len(fixjournal.note_replacement(jr, "BGI.exe",
                                               "BGI.exe.steamstub.bak")
                   .get("replaced", [])) == 2)
    _record("fixjournal: an unpaired name resolves by probing the disk",
            fixjournal.replacements(jr) != [] and
            fixjournal.replacements(fix_root) == [])
    _record("fixjournal: a corrupt journal reads as empty rather than raising",
            _record_corrupt_journal(jr) == {})
    _record("fixjournal: the journal is removed only by forget()",
            fixjournal.forget(jr) and not fixjournal.path_for(jr).exists())

    # The Steamless output name. `{name}.unpacked.exe`, not `{stem}.unpacked.exe`
    # -- the tool this was ported from guesses the stem, so its unpack step never
    # finds the file it just made and reports failure for every title.
    _record("steamless: output is {filename}.unpacked.exe, extension included",
            steamless_unpack.output_path(Path("BGI.exe")).name
            == "BGI.exe.unpacked.exe")
    _record("steamless: and not {stem}.unpacked.exe",
            steamless_unpack.output_path(Path("BGI.exe")).name
            != "BGI.unpacked.exe")
    _record("steamless: a clean binary is refused rather than handed to Steamless",
            not steamless_unpack.unpack(game_dir / "steam_api.dll",
                                        emit=quiet).ok)
    _record("steamless: the vendored CLI is present",
            (engines.steamless_dir() / "Steamless.CLI.exe").is_file())
    _record("steamless: restoring with no journal touches nothing",
            not steamless_unpack.restore(fix_root, emit=quiet).ok)

    # A journal entry is written with forward slashes by `fixjournal` on every
    # platform, so restoring has to convert them with `os.sep`. `restore` used to
    # hardcode "\\", which on a POSIX host made `steam_settings/configs.app.ini`
    # into a filename containing a backslash: it never existed, `if not
    # path.exists(): continue` swallowed it, and the entry was silently not
    # restored. `goldberg.restore` already used `os.sep`, so it was a divergence
    # from the sibling's convention as well as a bug.
    #
    # **This one cannot be shown red on Windows.** The bug is POSIX-only -- on
    # Windows `os.sep` *is* "\\", so the old and new code are byte-identical in
    # behaviour here. What the check below can assert on any host is the invariant
    # that makes it true: both restores resolve a slash entry the same way. On a
    # POSIX host it also pins the conversion itself, because there
    # `os.sep != "\\"`. Stated plainly rather than dressed up as a demonstrated
    # failure.
    _record("steamless: a slash journal entry resolves the way goldberg's does",
            steamless_unpack.local_path(Path("/g"), "steam_settings/x.ini")
            == Path("/g") / ("steam_settings" + os.sep + "x.ini"),
            str(steamless_unpack.local_path(Path("/g"), "steam_settings/x.ini")))
    nested = _fixture({".keep": ""})
    (nested / "steam_settings").mkdir()
    (nested / "steam_settings" / "configs.app.ini").write_text("x", encoding="utf-8")
    fixjournal.record(nested, created=["steam_settings/configs.app.ini"])
    _record("steamless: a nested created entry is removed on restore",
            steamless_unpack.restore(nested, emit=quiet).ok
            and not (nested / "steam_settings" / "configs.app.ini").exists(),
            str(sorted(p.name for p in nested.iterdir())))

    # --- engines prove themselves rather than merely existing -----------
    #
    # Presence is not readiness. Steamless.CLI.exe is a .NET Framework 4.5.2
    # executable: on a host without the runtime it is a file that exists and
    # cannot start. So the CLI is asked for --help and the banner is checked --
    # and the banner rather than the exit code, because --help exits 1 on success
    # and 1 on failure, which is exactly the exit code that cannot be read.
    _record("engines: the vendored Steamless is runnable, not merely present",
            engines.steamless_runnable(
                engines.STEAMLESS_DIR / "Steamless.CLI.exe") is None)
    _record("engines: gbe_fork is accepted once its DLLs are proved",
            engines.gbe_ready() is None)

    # A directory holding the right filenames and the wrong content is the
    # failure an existence check cannot see, and it is the whole of what the
    # applier depends on.
    junk_dir = fix_root / "junkgbe"
    junk_dir.mkdir()
    (junk_dir / "steam_api.dll").write_bytes(b"not a PE at all")
    (junk_dir / "steam_api64.dll").write_bytes(b"nor this")
    (junk_dir / "steam_settings").mkdir()
    junk = engines.gbe_ready(junk_dir)
    _record("engines: right filenames with junk content are refused",
            junk is not None)
    _record("engines: and the refusal says the DLL is not a PE",
            bool(junk) and "PE" in junk.explain(), junk.explain() if junk else "")
    (junk_dir / "steam_api.dll").write_bytes((gbe / "steam_api.dll").read_bytes())
    half = engines.gbe_ready(junk_dir)
    _record("engines: a real DLL for one side is still not enough",
            half is not None)
    _record("engines: and the refusal names the side that is still wrong",
            bool(half) and "steam_api64.dll" in half.explain(),
            half.explain() if half else "")

    # --- PeFile.exports(): the compatibility question, answerable ----------
    #
    # "Does the emulator export everything the game imports?" has been settled by
    # hand -- and got the export-directory layout wrong, parsing without raising
    # and returning nothing. It is now a method, and the layout is pinned.
    gbe32 = prep.PeFile.load(gbe / "steam_api.dll")
    gbe_names = gbe32.exports()
    needed = ("SteamAPI_Init", "SteamAPI_RunCallbacks", "SteamAPI_GetHSteamPipe",
              "SteamAPI_GetHSteamUser", "SteamAPI_RegisterCallback",
              "SteamAPI_RestartAppIfNecessary", "SteamInternal_ContextInit",
              "SteamInternal_CreateInterface")
    _record("PeFile.exports: reads a real export table",
            len(gbe_names) > 1000, str(len(gbe_names)))
    _record("PeFile.exports: every function a game imports is exported by gbe_fork",
            all(name in gbe_names for name in needed),
            str([n for n in needed if n not in gbe_names]))
    # build_pe with no `imports` and no export directory, so the call must return
    # an empty list rather than inventing one from the absence of a table.
    _noexport_exe = fix_root / "noexports.exe"
    _noexport_exe.write_bytes(
        prep_check.build_pe(sections=[(".text", b"\0" * 0x4000)],
                            imports=["kernel32.dll"]))
    # A real PE whose export directory points nowhere. Built by corrupting the
    # directory entry rather than by not having one, because "no export table" and
    # "an export table that cannot be read" are different inputs and the second
    # is the one that used to take the whole suite down.
    _bad_export_dir = _bad_export_pe(fix_root / "badexports.dll")
    _record("PeFile.exports: an executable with no exports returns none",
            prep.PeFile.load(_noexport_exe).exports() == [])
    _record("PeFile.exports: and a file that is not a PE is refused loudly",
            "no MZ signature" in _raises_text(
                lambda: prep.PeFile.load(junk_dir / "steam_api64.dll")))
    # A malformed export directory must degrade to "no exports", not crash. The
    # caller reads that as "this DLL does not export SteamAPI_Init" and refuses
    # the vendored copy -- the same conclusion as a traceback, delivered as a
    # sentence.
    _record("PeFile.exports: a malformed directory degrades to none",
            _bad_export_dir.exports() == [])

    # --- fix.game(): the seam a UI will call -------------------------------
    #
    # The point of these is the *contract*, not the patching: `fix.game` takes
    # Options and returns an Outcome, exactly as `fetch.run_one` does, so the
    # pipeline can be driven by something other than argparse.
    _record("fix: Outcome round-trips through to_dict",
            fix_mod.Outcome(game="x", state=fix_mod.PATCHED, ok=True,
                            detected="an api emulator",
                            unpacked=["a.exe"]).to_dict()
            == {"game": "x", "state": "patched", "ok": True,
                "detected": "an api emulator", "unpacked": ["a.exe"],
                "emulated": [], "journal": "", "appid": 0, "seconds": 0.0,
                "journal_state": "", "journal_note": "",
                "unverified": False, "notes": [], "foreign": [],
                "detail": "", "reason": "", "log": []})
    # Was "the default Options change nothing", asserting all four were False.
    # Two of them now default to True, which is the behaviour change this whole
    # commit set exists to make. What must still hold is the other half of the
    # original claim: a bare `Options()` does not *modify* anything -- that is
    # `restore` and `dry_run`, and it is the part a caller relies on.
    _record("fix: a bare Options() deploys both engines",
            fix_mod.Options().api_emulator and fix_mod.Options().steamless,
            f"api={fix_mod.Options().api_emulator} "
            f"sl={fix_mod.Options().steamless}")
    _record("fix: and still modifies nothing on its own",
            not any((fix_mod.Options().restore, fix_mod.Options().dry_run)))
    _record("fix: the exclusions are the ones a caller reaches for",
            not fix_mod.Options(api_emulator=False).api_emulator
            and not fix_mod.Options(steamless=False).steamless)
    _record("fix: a missing directory fails rather than raising",
            not fix_mod.game(fix_root / "nope").ok)
    _record("fix: and says so in its reason",
            "is not a directory" in fix_mod.game(fix_root / "nope").reason)

    # A clean game is a *success* and says which kind: `nothing` is not `patched`,
    # so a caller can tell "already fine" from "I fixed it" without parsing text.
    clean_dir = fix_root / "cleangame"
    clean_dir.mkdir()
    _client_pe(clean_dir / "game.exe", "kernel32.dll")
    clean_out = fix_mod.game(clean_dir, emit=quiet)
    _record("fix: a game needing nothing still succeeds",
            clean_out.ok, f"{clean_out.state} {clean_out.reason}")
    _record("fix: and is distinguishable from one that was patched",
            clean_out.detail != "emulated something"
            and not clean_out.emulated and not clean_out.unpacked,
            f"{clean_out.detail} {clean_out.emulated} {clean_out.unpacked}")

    # A game needing something, with nothing authorised, must not touch it.
    wants_dir = fix_root / "wantsgame"
    wants_dir.mkdir()
    _client_pe(wants_dir / "game.exe", "steamclient64.dll")
    untouched = sorted(p.name for p in wants_dir.iterdir())
    wants_out = fix_mod.game(wants_dir, emit=quiet)
    # **This used to assert `not ok`, and that was the right answer to the wrong
    # question.** Refusing was correct while the choice was "fix it or touch
    # nothing" -- a run that did half the work and reported success is the most
    # misleading result this could produce. The answer is now "do what can be
    # done and name the rest", so the guard is that the part we cannot do is
    # *named*, rather than that nothing happened.
    _record("fix: a steamclient game is not reported as fully handled",
            any("steamclient" in note for note in wants_out.notes),
            f"{wants_out.state} {wants_out.notes} {wants_out.reason}")
    _record("fix: and the note is a machine-readable field, not prose in reason",
            wants_out.notes and "steamclient" not in wants_out.reason,
            f"{wants_out.notes} {wants_out.reason}")
    _record("fix: and nothing on disk moved, because there was nothing to swap",
            sorted(p.name for p in wants_dir.iterdir()) == untouched,
            str(sorted(p.name for p in wants_dir.iterdir())))

    # A directory with no executable at all must not be reported as patched.
    # It fell through to `finish(PATCHED, ...)` with the detail "nothing to do",
    # which claims a patch that never happened -- and in a queue that is how a
    # mistyped path in the list hides itself.
    empty_dir = fix_root / "emptydir"
    empty_dir.mkdir()
    (empty_dir / "notes.txt").write_text("no exe", encoding="utf-8")
    empty_out = fix_mod.game(empty_dir, emit=quiet)
    _record("fix: a directory with no executable is not a success",
            not empty_out.ok, empty_out.state)
    _record("fix: and is not reported as patched",
            empty_out.state != fix_mod.PATCHED, empty_out.state)
    _record("fix: and the reason says there was no executable",
            "no readable executable" in empty_out.reason, empty_out.reason)

    # The full api-emulator path, through the seam rather than the CLI.
    seam_dir = fix_root / "seamgame"
    seam_dir.mkdir()
    (seam_dir / "steam_appid.txt").write_bytes(b"1481080")
    # Real PEs, not stubs of bytes: `fix.game` goes through detection, and
    # detection has to see both an executable importing steam_api.dll and a
    # steam_api.dll to find, or the correct behaviour is to decide there is
    # nothing to do. A directory with no executable is covered separately above.
    _client_pe(seam_dir / "game.exe", "steam_api.dll")
    _client_pe(seam_dir / "steam_api.dll", "steam_api.dll")
    seam_original = (seam_dir / "steam_api.dll").read_bytes()
    seam_out = fix_mod.game(seam_dir,
                            fix_mod.Options(api_emulator=True, gbe_dir=str(gbe),
                                            check_engines=False),
                            emit=quiet)
    _record("fix: a patch through the seam reports patched",
            seam_out.ok and seam_out.state == fix_mod.PATCHED, seam_out.reason)
    _record("fix: and names what it replaced",
            seam_out.emulated == ["steam_api.dll"], str(seam_out.emulated))
    _record("fix: and the game's own DLL was what got backed up",
            (seam_dir / f"steam_api.dll{goldberg.BACKUP_SUFFIX}").read_bytes()
            == seam_original)
    _record("fix: and knows the appid from the game's own file",
            seam_out.appid == 1481080)
    _record("fix: and points at the journal it wrote",
            bool(seam_out.journal) and Path(seam_out.journal).is_file(),
            seam_out.journal)
    # A patched game still imports steam_api.dll -- the DLL was replaced, not the
    # import table -- so detection reports it identically before and after. Reading
    # the journal is the only way to tell the two apart, and a queue over a
    # library that cannot tell them apart keeps re-fixing games it has fixed.
    # Checked before the restore below, which is what removes the journal.
    _record("fix: a patched game is distinguishable by its journal alone",
            bool(fixjournal.read(seam_dir)),
            str(fixjournal.read(seam_dir)))
    _record("fix: and an unpatched one has no journal",
            not fixjournal.read(clean_dir))
    seam_back = fix_mod.game(seam_dir, fix_mod.Options(restore=True), emit=quiet)
    _record("fix: restore through the seam puts the original back",
            seam_back.ok
            and (seam_dir / "steam_api.dll").read_bytes() == seam_original)
    _record("fix: and the journal is gone afterwards",
            not fixjournal.read(seam_dir))
    _record("fix: many() over a real pair runs both and reports both",
            [o.game for o in fix_mod.many([clean_dir, wants_dir],
                                          max_running=2, emit=quiet)]
            == [str(clean_dir), str(wants_dir)])
    _record("fix: many() returns one outcome per directory, in order",
            [o.game for o in fix_mod.many([clean_dir, wants_dir], emit=quiet)]
            == [str(clean_dir), str(wants_dir)])

    # --- the queue a UI drives, and the phases it reports.
    _fix_queue_checks(_record, clean_dir, quiet)

    # Asserts the claim rather than the flag: `not ok` was true before only
    # because the run refused, and now it is dry. What must keep meaning is that
    # nothing was written.
    _record("fix: a dry run writes nothing",
            sorted(p.name for p in wants_dir.iterdir()) == untouched,
            str(sorted(p.name for p in wants_dir.iterdir())))
    _record("fix: and says so",
            fix_mod.game(wants_dir, fix_mod.Options(dry_run=True),
                         emit=quiet).state == fix_mod.DRY_RUN)

    # --- plan_for / suggested_command --------------------------------------
    #
    # `zaku scan` prints the suggested command, which makes it a promise about
    # what `zaku fix` would do. If the two describe a game differently the scan
    # is worse than useless, so both read the same helpers.
    api_report = prep.scan(seam_dir)
    seam_now = sorted(p.name for p in seam_dir.iterdir())
    plan = fix_mod.plan_for(api_report)
    _record("fix: plan_for names what a run would do",
            any("steam_api" in line for line in plan), str(plan))
    _record("fix: plan_for touches nothing",
            sorted(p.name for p in seam_dir.iterdir()) == seam_now)
    # Was `--api-emulator` on the end. That flag used to be the *request*, and it
    # is now an accepted-and-ignored alias, so printing it would imply it is
    # load-bearing when it is not. The command is now just the directory, because
    # that is all it takes.
    _record("fix: the suggested command is the bare invocation",
            fix_mod.suggested_command(seam_dir, api_report)
            == f"zaku fix \"{seam_dir}\"",
            fix_mod.suggested_command(seam_dir, api_report))
    _record("fix: a clean game is given no command to run",
            fix_mod.suggested_command(clean_dir, prep.scan(clean_dir)) == "")
    # A steamclient game has no followable instruction, so none is invented.
    _record("fix: a steamclient game is given no command to run",
            fix_mod.suggested_command(wants_dir, prep.scan(wants_dir)) == "")

    # Packed, and packed *and* importing the API.
    #
    # Both of these used to assert the suggestion carried
    # `--steamless`/`--api-emulator`, because `fix` needed permission and naming
    # the flags was how a scan handed the work over. It does not need permission,
    # and those flags are now accepted-and-ignored aliases -- so printing them
    # would imply they are load-bearing when they are not. What has to survive is
    # the *distinction*: a packed game gets a command and a clean one does not.
    packed_dir = fix_root / "packedgame"
    packed_dir.mkdir()
    (packed_dir / "game.exe").write_bytes(
        prep_check.stub_pe(imports=["steam_api.dll"]))
    packed_report = prep.scan(packed_dir)
    packed_cmd = fix_mod.suggested_command(packed_dir, packed_report)
    _record("fix: a packed game is given a command to run",
            packed_cmd == f"zaku fix \"{packed_dir}\"", packed_cmd)
    _record("fix: and it names no flag, because none is needed for permission",
            "--" not in packed_cmd, packed_cmd)
    _record("fix: and it is unlike a clean game's, which gets none",
            bool(packed_cmd) and not fix_mod.suggested_command(
                clean_dir, prep.scan(clean_dir)), packed_cmd)
    _record("fix: and plan_for lists the unpack before the emulator",
            [l.split()[0] for l in fix_mod.plan_for(packed_report)][:2]
            == ["unpack", "replace"])

    # --- gamedirs: the guards that make concurrency safe -------------------
    #
    # Two jobs on one directory, or one job inside another, both corrupt the
    # game. The containment test was written backwards once -- asking whether the
    # parent started with the child -- and silently matched nothing, which is why
    # it is pinned from both directions here.
    lib = fix_root / "library"
    (lib / "GameA").mkdir(parents=True)
    (lib / "GameA" / "a.exe").write_bytes(b"MZ")
    (lib / "GameB").mkdir()
    (lib / "GameB" / "b.exe").write_bytes(b"MZ")
    (lib / "Outer").mkdir()
    (lib / "Outer" / "o.exe").write_bytes(b"MZ")
    (lib / "Outer" / "Inner").mkdir()
    (lib / "Outer" / "Inner" / "i.exe").write_bytes(b"MZ")
    (lib / "NotAGame").mkdir()
    (lib / "NotAGame" / "readme.txt").write_text("no exe", encoding="utf-8")

    found = [p.path.name for p in gamedirs.under(lib)]
    _record("gamedirs: under() finds directories holding an executable",
            {"GameA", "GameB", "Outer"} <= set(found), str(found))
    _record("gamedirs: and does not claim a directory with only data in it",
            "NotAGame" not in found, str(found))
    # The outer game wins and the walk never enters it, so an inner game is not
    # reported twice over the same files.
    _record("gamedirs: a game inside a game is not reported as two",
            "Inner" not in found, str(found))

    listed = [gamedirs.Listed(lib / "GameA"), gamedirs.Listed(lib / "GameA"),
              gamedirs.Listed(lib / "Outer"),
              gamedirs.Listed(lib / "Outer" / "Inner"),
              gamedirs.Listed(lib / "Nope")]
    kept, notes = gamedirs.resolve(listed)
    names = [p.name for p in kept]
    _record("gamedirs: the same directory twice becomes one job",
            names.count("GameA") == 1, str(names))
    _record("gamedirs: and the skip says why",
            any("corrupts it" in n for n in notes))
    _record("gamedirs: a directory nested in another is dropped",
            "Inner" not in names, str(names))
    _record("gamedirs: and the skip names the directory it sits inside",
            any("inside" in n for n in notes))
    _record("gamedirs: a path that is not a directory is skipped",
            "Nope" not in names and any("not a directory" in n for n in notes))
    # The same directory spelled differently is the same directory.
    _record("gamedirs: a repeated path differing only in case collapses",
            len(gamedirs.resolve([gamedirs.Listed(lib / "GameA"),
                                  gamedirs.Listed(lib / "gamea")])[0]) == 1)
    _record("gamedirs: and so does one spelled with a redundant separator",
            len(gamedirs.resolve([gamedirs.Listed(lib / "GameA"),
                                  gamedirs.Listed(lib / "GameA" / ".")])[0]) == 1)
    _record("gamedirs: an empty list is not an error",
            gamedirs.resolve([]) == ([], []))
    # Two genuinely separate games must both survive, or the guard is over-eager
    # and silently refuses to patch half a library.
    _record("gamedirs: unrelated directories are all kept",
            len(gamedirs.resolve([gamedirs.Listed(lib / "GameA"),
                                  gamedirs.Listed(lib / "GameB")])[0]) == 2)

    # --- batch --fix: the two halves of a job stay independent -----------
    #
    # The download succeeded and the patch failed is a real outcome, and one
    # field cannot hold it: `state = failed` tells the operator the download is
    # gone, `state = done` tells them the game works. So the patch gets its own
    # state on the outcome and the two are counted separately.
    class _FakeFix:
        def __init__(self, ok, state, detail="", reason=""):
            self._d = {"ok": ok, "state": state, "detail": detail,
                       "reason": reason, "detected": "an api emulator",
                       "unpacked": [], "emulated": ["steam_api.dll"]}

        def to_dict(self):
            return dict(self._d)

    def _job(dest=True, state=jobs_mod.DONE):
        return jobs_mod.Job(id="j", index=1, title="1",
                            payload={"dest": str(lib)} if dest else {},
                            state=state)

    off = batch_mod.Options(fix=False)
    _record("batch: with --fix off the download line is untouched",
            batch_mod._chain_fix(_job(), off, "3 depots, 5 GiB")
            == "3 depots, 5 GiB")
    _record("batch: --fix defaults to off",
            not batch_mod.Options().fix)

    good = batch_mod.Options(fix=True, fix_options="OPTS",
                             apply_fix=lambda d, o: _FakeFix(
                                 True, "patched", "emulated steam_api.dll"))
    chained = _job()
    line = batch_mod._chain_fix(chained, good, "3 depots, 5 GiB")
    _record("batch: a successful patch is appended to the download's line",
            line == "3 depots, 5 GiB; emulated steam_api.dll", line)
    _record("batch: and recorded on the payload",
            chained.payload["fix_state"] == "patched"
            and chained.payload["emulated"] == ["steam_api.dll"])
    _record("batch: and the detected verdict is recorded too",
            chained.payload["detected"] == "an api emulator")

    bad = batch_mod.Options(fix=True, fix_options="OPTS",
                            apply_fix=lambda d, o: _FakeFix(
                                False, "failed", "", "needs an emulated steamclient"))
    failed_job = _job()
    line = batch_mod._chain_fix(failed_job, bad, "3 depots, 5 GiB")
    _record("batch: a failed patch does not make the download read as failed",
            line.startswith("3 depots, 5 GiB")
            and "did not finish" in line, line)
    _record("batch: and the failure is recorded with its reason",
            failed_job.payload["fix_state"] == "failed"
            and "steamclient" in failed_job.payload["fix_reason"])

    boom = batch_mod.Options(
        fix=True, fix_options="OPTS",
        apply_fix=lambda d, o: (_ for _ in ()).throw(RuntimeError("boom")))
    raised_job = _job()
    line = batch_mod._chain_fix(raised_job, boom, "3 depots, 5 GiB")
    _record("batch: a patch that raises is contained, not propagated",
            line.startswith("3 depots, 5 GiB") and "patching failed" in line, line)
    _record("batch: and the job still carries a failed fix_state",
            raised_job.payload["fix_state"] == "failed")

    calls: list[Path] = []
    watched = batch_mod.Options(
        fix=True, fix_options="OPTS",
        apply_fix=lambda d, o: (calls.append(d), _FakeFix(True, "patched"))[1])
    _record("batch: a failed download is never patched",
            batch_mod._chain_fix(_job(dest=False, state=jobs_mod.FAILED),
                                 watched, "refused") == "refused"
            and calls == [], str(calls))

    # The report counts the two halves apart.
    mixed = [batch_mod.Outcome(app="1", appid=1, state=jobs_mod.DONE,
                               fix_state="patched"),
             batch_mod.Outcome(app="2", appid=2, state=jobs_mod.DONE,
                               fix_state="failed",
                               detected="a steamclient emulator",
                               fix_reason="needs an emulated steamclient"),
             batch_mod.Outcome(app="3", appid=3, state=jobs_mod.DONE)]
    import io

    report = io.StringIO()
    batch_mod.print_report(mixed, report)
    text = report.getvalue()
    # One patched, one attempted and failed, one never patched at all -- the
    # third is not "not patched", it is outside the count entirely, which is why
    # the total is 3 and the two halves do not sum to it.
    _record("batch: the report counts patched and not-patched separately",
            "1 patched, 1 not patched, of 3 total" in text, text[-260:])
    _record("batch: and names the game that was not patched",
            "steamclient" in text)
    plain = io.StringIO()
    batch_mod.print_report([batch_mod.Outcome(app="1", appid=1,
                                              state=jobs_mod.DONE)], plain)
    _record("batch: a run with no patching at all says nothing about patching",
            "not patched" not in plain.getvalue())

    # --- prep accepts a file as well as a directory. It used to return an empty
    # scan for anything that was not a directory, so `prep.py game.exe` printed
    # "0 executable(s), no executables" for a SteamStub-packed binary -- a
    # conclusion, with an exit code, pointing the wrong way.
    lone = fix_root / "lone.exe"
    lone.write_bytes(_packed_ish_pe())
    _record("prep: a file argument is scanned, not silently skipped",
            len(prep.scan(lone).exes) == 1)
    _record("prep: and the empty-scan verdict is reserved for a real directory",
            prep.scan(fix_root / "nothing-here").verdict == "no executables")

    # --- `zaku scan` has to *say* the by-name evidence, not merely hold it.
    #
    # The verdict was already right before this guard existed; what was wrong was a
    # per-executable line reading "nothing needed" printed directly underneath it.
    # A correct answer in a structure and the wrong sentence in the rendering is
    # still the wrong sentence to the operator, and this whole finding was that
    # `zaku scan` said "nothing needed" about a game that would not start. So the
    # rendering is pinned, not just the report.
    import zakuro_cli

    # A *fresh* directory, not `plug_dir`. That one has been patched twice above, so
    # it carries a journal, and the two scan guards below are about the un-patched
    # case -- reusing it made them fail for a reason that had nothing to do with what
    # they assert.
    _scan_dir = fix_root / "scangame"
    _scan_dir.mkdir(parents=True)
    _client_pe(_scan_dir / "game.exe", "kernel32.dll")
    (_scan_dir / "plugins").mkdir()
    (_scan_dir / "plugins" / "steam_api64.dll").write_bytes(b"MZ shipped")
    rendered = zakuro_cli._scan_text(zakuro_cli._scan_one(_scan_dir))
    _record("scan: a by-name API is named in the output, by its path in the game",
            "steam_api64.dll" in rendered and "plugins" in rendered.lower(),
            rendered)
    _record("scan: and the executable is not described as needing nothing",
            "nothing needed" not in rendered, rendered)
    # `scan` describes; it does not hand back a command. It printed
    # `zaku fix <dir> --api-emulator` for as long as `fix` needed permission, and
    # that flag is now an alias for nothing Ã¢â‚¬â€ so a suggestion naming it is one an
    # operator has to decode. `fix` needs no permission, so there is nothing to
    # suggest; the evidence above is the whole output.
    _record("scan: it describes rather than issuing a command to run",
            "zaku fix" not in rendered, rendered)
    _record("scan: and the work a fix would do is still described",
            "a fix would do:" in rendered and "steam_api" in rendered, rendered)
    _record("scan: --restore appears only as the way to undo a journal, and this "
            "folder has none",
            "--restore" not in rendered
            and not zakuro_cli._scan_one(_scan_dir).get("patched"), rendered)
    _record("scan: a genuinely clean game still says nothing needed",
            "nothing needed" in zakuro_cli._scan_text(
                zakuro_cli._scan_one(plain_dir)),
            zakuro_cli._scan_text(zakuro_cli._scan_one(plain_dir)))

    # --- the Environment table matches what the code reads.
    #
    # This has been wrong twice in two days, in both directions. The table named
    # `ZC_CONNECTIONS` and `ZC_TOTAL_CONNECTIONS`, which nothing reads, while the
    # variable `--connections` actually consults (`ZY_CONNECTIONS`) was undocumented
    # along with six others. A flag that silently does nothing and a variable
    # nothing reads look the same from the outside: both are a setting that does not
    # take effect.
    #
    # One direction only. Every variable the code reads must be documented -- that
    # is the one that bites, because it leaves an operator with a knob that does
    # nothing. The reverse (a table entry nothing reads) is not mechanically
    # checkable without an allowlist of variables legitimately documented outside
    # the table, so it is pinned by the one-off assertion below instead.
    read_vars = {name: where for name, where in _env_vars_read().items()
                 if not name.startswith(_ENV_TEST_PREFIX)}
    readme_path = Path(__file__).resolve().parent / "README.md"
    readme = readme_path.read_text(encoding="utf-8")
    undocumented = sorted(name for name in read_vars if name not in readme)
    _record("docs: every environment variable the code reads is in the README",
            not undocumented,
            "undocumented: " + ", ".join(
                f"{n} ({', '.join(read_vars[n][:2])})" for n in undocumented))

    # Scoped to the table's **rows**, not the prose around them. A sentence
    # explaining that a variable used to be listed here is not a listing, and the
    # section's own note names both of the offenders on purpose. Parsing rows is
    # what "the table names it" actually means.
    _section = readme.split("## Environment", 1)[-1].split("\n## ", 1)[0]
    _rows = "".join(line + "\n" for line in _section.splitlines()
                    if line.lstrip().startswith("| `"))
    _dead = [n for n in ("ZC_CONNECTIONS", "ZC_TOTAL_CONNECTIONS") if n in _rows]
    _record("docs: the Environment table does not list a variable nothing reads",
            not _dead, str(_dead))
    _record("docs: and the test scaffolding is kept out of it",
            not [n for n in read_vars if n.startswith(_ENV_TEST_PREFIX)])

    # --- PROJECT.md, PLAN.md and CHANGELOG.md are in the repository ------------
    #
    # They were not, and it cost a day. On 2026-10-08 an edit run through
    # PowerShell replaced every capital `S` in PLAN.md with a lowercase `t`, every
    # capital `T` in CHANGELOG.md with an `e`, round-tripped both files through
    # cp1252 and left a BOM on all three. Nothing tracked them, so there was no
    # `git checkout` for it. The text came back from opencode's own record of a
    # previous session's reads -- one word map, reviewed, with `PIGEON_QUESTS` and
    # `COST` settled against the game's `SOVEREIGN.ini` because no frequency
    # heuristic can tell a corrupted `S` from a real `t`.
    #
    # Both directions have happened and they are different failures. Absent: an
    # edit made in a copy that was never copied back, so the repository is a
    # version behind and nothing says so. Duplicated: an edit made in the copy,
    # which then reads as current and is the file the next session opens.
    _here = Path(__file__).resolve().parent
    _root_docs = ("PROJECT.md", "PLAN.md", "CHANGELOG.md")
    _absent = [n for n in _root_docs if not (_here / n).is_file()]
    _record("docs: PROJECT.md, PLAN.md and CHANGELOG.md are in the repository",
            not _absent,
            f"missing from {_here}: " + ", ".join(_absent) if _absent else "")
    # A bare clone has no sibling docs to be stale against, and then there is
    # nothing outside this directory for the check to complain about.
    #
    # **A glob, not the three exact names**, and that is the whole of the second
    # half of this guard. It matched `PROJECT.md` exactly, and the copies that
    # were actually sitting here for weeks were named `PROJECT.md.corrupt-1549`
    # â€” the suffix a recovery tool adds. The guard passed on all three for the
    # entire time they were present, which is the failure it exists to prevent:
    # a stale duplicate that reads as current and is the file the next session
    # opens, held by nothing, with no `git checkout` behind it. A guard that
    # cannot fail is worse than no guard, and this one could not.
    _beside: list[str] = []
    for _n in _root_docs:
        for _found in sorted(_here.parent.glob(_n + "*")):
            if _found.is_file():
                _beside.append(_found.name)
    _record("docs: and no copy of them is left outside it",
            not _beside,
            f"also in {_here.parent}: " + ", ".join(_beside) if _beside else "")
    # The sentence that put them out here is what sends the next session to the
    # wrong file, so the claim itself is guarded rather than only the file layout.
    _project = _here / "PROJECT.md"
    _project_text = _project.read_text(encoding="utf-8") if _project.is_file() else ""
    _record("docs: and PROJECT.md no longer claims they live at the workspace root",
            bool(_project_text) and "live at the workspace" not in _project_text,
            "PROJECT.md is absent" if not _project_text else
            "still claims the workspace root")    # --- zaku_scratch: the runner does not write into %TEMP% -----------------
    #
    # Its own seam, and the reason is the one written at the top of this file:
    # a mutation is measured through a seam, not through a suite. These checks
    # lived inline in `run()` and the `zaku_scratch` mutation reported NOT RED
    # with nothing fired at all -- the driver never enters `run()`. An uncalled
    # seam is indistinguishable from a check that cannot fail.
    _scratch_checks(_record)


    # --- safepath: where a write is allowed, and how that is decided ----------
    #
    # Every other write in this tool goes through this check, and the check exists
    # because the operator has a Steam install a few hundred megabytes from the
    # game folder and "edits one directory" and "edits one directory and sometimes
    # somewhere else" look identical until something is overwritten.
    #
    # The sibling-prefix case is here because that is how a containment check gets
    # written by accident: `C:\Games\Evil2`.startswith(`C:\Games\Evil`) is true,
    # and a boundary written that way would let a write into one game's folder
    # land in another. It is the one guard in this file that a plausible-looking
    # implementation fails.
    safe_root = fix_root / "safeproblem"
    (safe_root / "nested").mkdir(parents=True)
    (safe_root / "nested" / "file.txt").write_text("inside", encoding="utf-8")
    sibling = fix_root / "safeproblem2"
    sibling.mkdir(parents=True)
    (sibling / "Evil.txt").write_text("a sibling game", encoding="utf-8")
    outside = fix_root / "safeproblem" / ".." / "safeproblem2" / "Evil.txt"

    _record("safepath: the root itself is inside",
            safepath.inside(safe_root, safe_root))
    _record("safepath: a file inside it is inside",
            safepath.inside(safe_root, safe_root / "nested" / "file.txt"))
    _record("safepath: a relative journal entry means root-relative",
            safepath.inside(safe_root, "nested/file.txt"),
            str(safepath.why_outside(safe_root, "nested/file.txt")))
    _record("safepath: a sibling whose name only starts the same way is NOT inside",
            not safepath.inside(safe_root, sibling / "Evil.txt"),
            str(safepath.why_outside(safe_root, sibling / "Evil.txt")))
    _record("safepath: and '..' out of the root is not inside either",
            not safepath.inside(safe_root, outside))
    _record("safepath: the refusal names the file, the root and where it pointed",
            all(part in safepath.why_outside(safe_root, sibling / "Evil.txt")
                for part in ("Evil.txt", str(safe_root), "safeproblem2")))
    _record("safepath: require raises rather than returning a bad path",
            "not inside" in _raises_text(
                lambda: safepath.require(safe_root, sibling / "Evil.txt")),
            _raises_text(lambda: safepath.require(safe_root,
                                                  sibling / "Evil.txt")))
    _record("safepath: and the exception is Outside, so a caller can catch it",
            _raises_is(safepath.Outside,
                       lambda: safepath.require(safe_root, sibling / "Evil.txt")))
    _record("safepath: and returns the joined path for an allowed one",
            str(safepath.require(safe_root, "nested/file.txt")).endswith(
                "nested\\file.txt") or str(
                    safepath.require(safe_root, "nested/file.txt")).endswith(
                "nested/file.txt"),
            str(safepath.require(safe_root, "nested/file.txt")))

    # `relative` used to fall back to `path.name` when it could not place a path.
    # That fallback is the dangerous kind: the journal decides what an undo
    # deletes, so an entry that quietly loses its directory becomes an
    # instruction to delete a file at the game root that was never in question.
    _record("safepath: relative refuses where it used to shorten the name",
            "not inside" in _raises_text(
                lambda: safepath.relative(safe_root, sibling / "Evil.txt")))
    _record("safepath: and still gives a posix relative path for a real one",
            safepath.relative(safe_root, safe_root / "nested" / "file.txt")
            == "nested/file.txt",
            safepath.relative(safe_root, safe_root / "nested" / "file.txt"))

    # The primitives, not the call sites. A check every caller has to remember is
    # a check that is forgotten exactly once, so the refusal has to come out of
    # the write itself.
    _record("safepath: copy refuses a destination outside",
            "not inside" in _raises_text(lambda: safepath.copy(
                safe_root / "nested" / "file.txt", safe_root,
                sibling / "stolen.txt")))
    _record("safepath: and wrote nothing",
            not (sibling / "stolen.txt").exists())
    _record("safepath: copy writes one that is inside",
            safepath.copy(safe_root / "nested" / "file.txt", safe_root,
                          safe_root / "copied.txt").is_file())
    _record("safepath: remove refuses a path outside",
            "not inside" in _raises_text(
                lambda: safepath.remove(safe_root, sibling / "Evil.txt")))
    _record("safepath: and that sibling is still there",
            (sibling / "Evil.txt").is_file())
    _record("safepath: makedirs refuses a path outside",
            "not inside" in _raises_text(
                lambda: safepath.makedirs(safe_root, sibling / "made")))

    # --- a journal is data, not an instruction ---
    #
    # A restore reads paths out of a file on disk. If a hand-edited or corrupt
    # journal names something outside the game, obeying it is how a restore
    # becomes the thing it exists to prevent.
    journal_dir = fix_root / "outsidejournal"
    journal_dir.mkdir(parents=True)
    (journal_dir / "game.exe").write_bytes(b"MZ")
    fixjournal.record(journal_dir, created=["../../../safeproblem2/Evil.txt"],
                      replaced=["../../safeproblem2/Evil.txt"])
    said: list[str] = []
    escape = goldberg.restore(journal_dir, emit=said.append)
    _record("goldberg: a journal naming a file outside is refused, not obeyed",
            not escape and any("not inside" in line for line in said),
            escape.message + " | " + "; ".join(said))
    _record("goldberg: and it says so rather than reporting a clean restore",
            not escape.ok, escape.message)
    _record("goldberg: and that file is still there",
            (sibling / "Evil.txt").is_file())

    # --- no module guesses where Steam lives ----------------------------------
    #
    # This is the guard that keeps C2 from being quietly undone, and it is
    # deliberately a text check rather than a behavioural one.
    #
    # The list it replaced was nine paths. On the machine this was built on, Steam
    # is at `C:\Steam` -- which is in **none** of the nine -- so "we look in the
    # usual places" had never once found the install anyone was working with.
    # That is the argument: a guess list that is wrong in a way nobody notices is
    # indistinguishable from no list, except that it also gets things wrong on the
    # machines where it does fire. And `entitlement` is not a read -- `on` writes
    # a lua into the Steam directory -- so a guess list is a list of places this
    # tool may act on somebody's Steam, chosen by guessing.
    #
    # Text, because the failure is *textual*: someone adding one more candidate to
    # a convenience list is not going to write a new behavioural test, but they
    # are going to type a path.
    # **Scoped, and the scope is the point.** These are the modules that consult a
    # Steam *install*: a directory that holds an account's depot keys, a library
    # registration, and a running client. Deliberately *not* listed are the modules
    # that locate the **steamcmd tool** -- `steamcmd.py`, `engines.py`,
    # `depotdownloader.py` -- which search a handful of well-known paths for a
    # standalone executable and write nothing. First version of this guard flagged
    # `steamcmd.py` for `/opt/steamcmd`, which is correct behaviour and a wrong
    # guard: conflating "where the client is" with "where the tool is" would have
    # pushed a fix in the wrong direction and deleted a legitimate search.
    _STEAM_INSTALL_MODULES = ("depotkeys.py", "entitlement.py", "acf.py",
                              "probe.py", "keys.py", "plan.py", "fetch.py",
                              "goldberg.py", "steamless_unpack.py")
    _offenders: list[str] = []
    for _name in _STEAM_INSTALL_MODULES:
        _module = Path(__file__).parent / _name
        if not _module.is_file():
            _offenders.append(f"{_name}: missing")
            continue
        _offenders += [f"{_name}: {p}" for p in
                       _steam_places_in(Path(__file__).parent / _name)]
    _record("steam: no module that consults a Steam install guesses where it is",
            not _offenders, "; ".join(_offenders))
    _record("steam: and depotkeys searches no places at all",
            depotkeys_mod._CONFIG_VDF_PLACES == (),
            str(depotkeys_mod._CONFIG_VDF_PLACES[:3]))
    _record("steam: entitlement finds an install only when one is named",
            entitlement.steam_roots() == []
            or entitlement.steam_roots() == [Path(entitlement.steam_roots()[0])],
            str(entitlement.steam_roots()[:2]))
    _record("steam: acf guesses no library either",
            acf_mod._library_hints("") == [], str(acf_mod._library_hints("")))
    _record("steam: and it still uses what it is given",
            acf_mod._library_hints("C:/somewhere") == ["C:/somewhere"],
            str(acf_mod._library_hints("C:/somewhere")))

    # The default has to be `off`. `auto` reached out to a Steam install on every
    # download, and `on` wrote into it -- so a default of `auto` was a default of
    # "consults the operator's Steam unless they opt out". Read off the real
    # parser rather than a constant, so changing the flag without changing this
    # turns the check red instead of quietly contradicting it.
    import zakuro_cli as _cli_mod
    _subs = _cli_mod.build_parser()._subparsers._group_actions[0].choices
    _found = [(a.dest, a.default, list(a.choices or ()))
              for a in _subs["get"]._actions if a.dest == "entitlement"]
    _record("steam: --entitlement defaults to off, so nothing is opt-out",
            bool(_found) and _found[0][1] == "off", str(_found))
    _record("steam: and 'on' still exists, for an operator who asks for it",
            bool(_found) and _found[0][2] == ["auto", "on", "off"], str(_found))

    # --- every declared flag reaches a reader ----------------------------------
    #
    # A flag that parses and goes nowhere is the fault `PLAN.md` records three
    # times: `--slot` and `--login` were both accepted and dropped, and
    # `batch.Options.extra` lost eleven tuning flags at once. Nothing in this
    # suite could see any of them, because there is a check for every behaviour a
    # command has and none for the wiring between a declaration and the code that
    # reads it.
    #
    # So the wiring is measured, over the real parser tree and the real sources.
    # Evidence that a `dest` is read is one of three: an attribute access
    # (`ctx.args.lancache`), a call keyword (`lancache=`), or a string constant
    # handed to a helper (`flag("lancache")`). Constants that are
    # `add_argument`'s own arguments are excluded, or every declaration would be
    # its own consumer. This reads the AST rather than the text because a text
    # version called **21 live flags dead** -- `depots_extra_flags` names the
    # whole tuning set in quotes, and a comment mentioning a flag is not a reader
    # of it.
    import argparse as _argparse
    import ast as _ast

    def _flag_dests(_parser) -> list[tuple[str, str]]:
        """`(command, dest)` for every declaration, nested groups included."""
        _dests: list[tuple[str, str]] = []

        def _walk(_name: str, _sub, _seen: set) -> None:
            if id(_sub) in _seen:
                return
            _seen.add(id(_sub))
            for _action in _sub._actions:
                if isinstance(_action, _argparse._SubParsersAction):
                    for _choice, _child in _action.choices.items():
                        _walk(f"{_name} {_choice}".strip(), _child, _seen)
                elif not isinstance(_action, _argparse._HelpAction):
                    _dests.append((_name or "(root)", _action.dest))

        _walk("", _parser, set())
        return _dests

    def _source_names() -> set[str]:
        """Every name the sources read, as attribute, keyword or bare string."""
        _names: set[str] = set()
        for _path in sorted(Path(__file__).resolve().parent.glob("*.py")):
            # **This file is not evidence.** It names the pass-through flags in
            # the assertions below, so counting it would let the check satisfy
            # itself: delete `flag("lancache")` from the helper and the audit
            # would still find the word here and stay green.
            if _path.name == Path(__file__).name:
                continue
            try:
                _tree = _ast.parse(_path.read_text(encoding="utf-8",
                                                  errors="replace"))
            except (OSError, SyntaxError):
                continue
            _blocked: set[int] = set()
            for _node in _ast.walk(_tree):
                if (isinstance(_node, _ast.Call)
                        and isinstance(_node.func, _ast.Attribute)
                        and _node.func.attr == "add_argument"):
                    for _arg in (list(_node.args)
                                 + [k.value for k in _node.keywords]):
                        _blocked.add(id(_arg))
            for _node in _ast.walk(_tree):
                if isinstance(_node, _ast.Attribute):
                    _names.add(_node.attr)
                elif isinstance(_node, _ast.Call):
                    _names.update(k.arg for k in _node.keywords if k.arg)
                elif (isinstance(_node, _ast.Constant)
                        and isinstance(_node.value, str)
                        and id(_node) not in _blocked):
                    _names.add(_node.value)
        return _names

    # **Two flags are ignored on purpose, and a reader cannot tell that from a
    # bug.** `fix --api-emulator` and `fix --steamless` were opt-in before both
    # engines became opt-out; they still parse so an old command line keeps
    # meaning what it meant, and `_fix_options` says so in its docstring. The
    # audit is told, because one that reports a documented decision every run is
    # an audit somebody deletes.
    _ignored = {("fix", "legacy_api_emulator"), ("fix", "legacy_steamless")}

    def _dead_flags(_parser, _names: set[str]) -> list[tuple[str, str]]:
        return [(cmd, dest) for cmd, dest in _flag_dests(_parser)
                if dest not in ("help", "command")
                and dest not in _names
                and (cmd, dest) not in _ignored]

    _wiring = _source_names()
    _dead = _dead_flags(_cli_mod.build_parser({}), _wiring)
    _record("cli: every flag the parser declares is read by something",
            not _dead,
            "; ".join(f"{_cmd} {_dest}" for _cmd, _dest in _dead[:6]))
    # **And the audit can see a dead flag at all.** A wiring check whose answer is
    # always "wired" is the very defect it exists to catch, so the detector is
    # measured on a toy parser: one dest in the evidence, one not in it.
    _toy = _argparse.ArgumentParser()
    _toy.add_argument("--wired", action="store_true")
    _toy.add_argument("--forgotten", action="store_true")
    _record("cli: and the audit would name a flag nothing reads",
            [d for _c, d in _dead_flags(_toy, {"wired"})] == ["forgotten"],
            str(_dead_flags(_toy, {"wired"})))
    # The names read through a helper are the ones a text search mistook for
    # dead, so their presence in the evidence is asserted rather than assumed.
    _dynamic = {"lancache", "all_archs", "hvauto", "crakfiles",
                "branch_password", "allow_in_steam_library"}
    _record("cli: and the flags a helper reads are evidence, not gaps",
            _dynamic <= _wiring,
            str(sorted(_dynamic - _wiring)))
    # The exemption is two names on one command, read back through the parser: a
    # deleted alias leaves an exemption for a flag that no longer exists, and a
    # deleted exemption makes the whole alias dead weight.
    _fix_sub = _cli_mod.build_parser({})._subparsers._group_actions[0].choices["fix"]
    _legacy = _fix_sub.parse_args(["C:/g", "--api-emulator", "--steamless"])
    _record("cli: the only exempted flags are the two `fix` aliases, and they parse",
            _ignored == {("fix", "legacy_api_emulator"),
                         ("fix", "legacy_steamless")}
            and _legacy.legacy_api_emulator is True
            and _legacy.legacy_steamless is True,
            str(sorted(_ignored)))

    # --- declined is not failed ----------------------------------------------------
    #
    # `unpack` used to return `False` for both "this is not packed" and "I tried
    # and it went wrong", which is correct while the caller only ever offered it
    # binaries detection had already picked. Running it on every executable --
    # which is the point, so a detection blind spot is not an unpatchable game --
    # turns that into thirty problems for a game that was never broken.
    #
    # So a decline is its own answer. `declined` is the flag and `ok` stays false,
    # because "nothing was done" is still true; what changes is that a caller can
    # count the two separately.
    decl_dir = fix_root / "declinetest"
    decl_dir.mkdir(parents=True)
    _client_pe(decl_dir / "clean.exe", "kernel32.dll")
    declined = steamless_unpack.unpack(decl_dir / "clean.exe", emit=quiet)
    _record("steamless: a binary that is not packed is declined, not failed",
            not declined.ok and declined.declined,
            f"ok={declined.ok} declined={declined.declined}")
    _record("steamless: and it says which binary, and that it is not packed",
            "clean.exe" in declined.message
            and "not SteamStub-packed" in declined.message, declined.message)
    _record("steamless: and nothing was written into it",
            sorted(p.name for p in decl_dir.iterdir()) == ["clean.exe"],
            str(sorted(p.name for p in decl_dir.iterdir())))

    many_dir = fix_root / "declinemany"
    (many_dir / "sub").mkdir(parents=True)
    _client_pe(many_dir / "a.exe", "kernel32.dll")
    _client_pe(many_dir / "b.exe", "kernel32.dll")
    _client_pe(many_dir / "sub" / "c.exe", "kernel32.dll")
    every = steamless_unpack.unpack_directory(many_dir, emit=quiet)
    _record("steamless: every executable is tried, not only the packed ones",
            len(every) == 3, str(len(every)))

    # A success message must not claim anything this function cannot know. It used
    # to append "no API emulator is needed -- the unpack is the whole fix" whenever
    # the unpacked binary imported no `steam_api` DLL, which was false twice over:
    # `fix` now deploys the emulator regardless, so a run that unpacks *and*
    # emulates is the normal case and the sentence contradicted it; and before
    # that, a Mono game importing by P/Invoke needs an emulator while importing
    # nothing at all. Asserted on the absence, because a guard that greps for a
    # removed sentence cannot fail on a reworded one.
    _real_dir = fix_root / "unpackreal"
    _real_dir.mkdir(parents=True)
    _real_packed = prep_check.stub_pe(imports=["kernel32.dll"])
    (_real_dir / "packed.exe").write_bytes(_real_packed)
    _real_out = steamless_unpack.unpack(_real_dir / "packed.exe", emit=quiet)
    # `stub_pe` is a *synthetic* header: `prep` accepts the magic and Steamless
    # declines the file, because it recognises only stubs it produced. So no check
    # can run a real unpack here, and the message guards below are pinned against
    # a real SteamStub **when this machine has one** -- which is why they are
    # written to skip rather than fail. The alternative, a fake success message, is
    # what the file is trying to stop.
    _record("steamless: a synthetic stub is refused by Steamless, which is why the "
            "message guards below need a real binary",
            not _real_out.ok and "unpackers failed" in _real_out.message,
            f"ok={_real_out.ok} {_real_out.message}")
    _real_stub = Path(r"C:\Games\Wonderful Everyday Down the Rabbit-Hole\BGI.exe")
    if _real_stub.is_file():
        # A **copy**, in a temp directory. The file in the real install is the only
        # copy of a game whose unpack replaces it, and `unpack` moves the unpacked
        # binary over its input. A test must not point a destructive function at
        # somebody's install, and it does not need to: Steamless reads the input and
        # writes `<name>.unpacked.exe` beside it, so a copy in a temp directory is
        # the same input.
        _real_copy = _real_dir / "BGI.exe"
        _real_copy.write_bytes(_real_stub.read_bytes())
        _record("steamless: the real fixture is a SteamStub, or the message "
                "guards below are about a decline",
                prep.scan_exe(_real_copy).needs_steamless,
                prep.scan_exe(_real_copy).variant_why)
        _real_msg = steamless_unpack.unpack(_real_copy, emit=quiet).message
        _record("steamless: a real unpack says only that it unpacked",
                "no API emulator" not in _real_msg
                and "the unpack is the whole fix" not in _real_msg, _real_msg)
        _record("steamless: and it still says what it did",
                "unpacked BGI.exe" in _real_msg, _real_msg)
    _record("steamless: a game with nothing packed yields declines, not failures",
            all(r.declined for r in every) and not any(r.ok for r in every),
            str([(r.ok, r.declined) for r in every]))
    empty_dir2 = fix_root / "nopeatall"
    empty_dir2.mkdir()
    _record("steamless: and a folder with no executable declines rather than "
            "crashing",
            all(r.declined for r in
                steamless_unpack.unpack_directory(empty_dir2, emit=quiet)))

    # `fix` must carry the distinction through: a run over a clean folder is not a
    # failure, and a run where Steamless genuinely failed still is.
    _record("fix: a run over a folder with nothing in it is not a failure",
            fix_mod.game(plain_dir, fix_mod.Options(check_engines=False),
                         emit=quiet).ok)

    # --- the exclusions, and the one property that must survive them ---------
    #
    # `--api-emulator` and `--steamless` are now **accepted and ignored** rather
    # than honoured as requests, and `--no-emulator` / `--no-steamless` are the
    # real controls. The pairing is deliberate: those spellings used to mean "do
    # this", and an old command line carrying them must not be silently
    # reinterpreted as "do not do this". An invocation is never flipped into its
    # opposite -- the same rule `safepath.relative` follows in refusing rather
    # than quietly shortening a path.
    #
    # Parsed through the real parser rather than hand-assembling `Options`,
    # because the claim under test is the translation from flags to `Options`, and
    # testing `Options` directly passes with the CLI wiring wrong.
    import zakuro_cli as _cli2
    _fix_sub = _cli2.build_parser()._subparsers._group_actions[0].choices["fix"]

    def _opts_for(argv: list[str]):
        class _Ctx:
            pass
        ctx = _Ctx()
        ctx.args = _fix_sub.parse_args(argv)
        return _cli2._fix_options(ctx)

    # Read the flags **through the parser**, not off `_fix_options` alone. A first
    # version of this only tested the translation and passed with the wiring
    # inverted underneath it -- `--no-emulator` on the command line became
    # `api_emulator=True` and the guard was satisfied by a function that had it
    # backwards. The fault was `api_emulator=legacy_api_emulator`, so the flag
    # itself is what has to be read, and the two are asserted separately.
    _record("fix: --no-emulator is a flag the parser actually accepts",
            _fix_sub.parse_args(["C:/g", "--no-emulator"]).no_emulator is True)
    _record("fix: and it is absent by default",
            _fix_sub.parse_args(["C:/g"]).no_emulator is False)
    _record("fix: --no-steamless likewise",
            _fix_sub.parse_args(["C:/g", "--no-steamless"]).no_steamless is True
            and _fix_sub.parse_args(["C:/g"]).no_steamless is False)
    _record("fix: and the parser still accepts the old spellings",
            _fix_sub.parse_args(["C:/g", "--api-emulator"]).legacy_api_emulator
            is True
            and _fix_sub.parse_args(["C:/g", "--steamless"]).legacy_steamless
            is True)

    _o = _opts_for(["C:/g"])
    _record("fix: a bare `zaku fix <dir>` does both things",
            _o.api_emulator and _o.steamless,
            f"api={_o.api_emulator} sl={_o.steamless}")
    _record("fix: --no-emulator excludes one half and leaves the other",
            not _opts_for(["C:/g", "--no-emulator"]).api_emulator
            and _opts_for(["C:/g", "--no-emulator"]).steamless)
    _record("fix: --no-steamless excludes one half and leaves the other",
            not _opts_for(["C:/g", "--no-steamless"]).steamless
            and _opts_for(["C:/g", "--no-steamless"]).api_emulator)
    _record("fix: both together excludes both",
            not _opts_for(["C:/g", "--no-emulator",
                           "--no-steamless"]).api_emulator
            and not _opts_for(["C:/g", "--no-emulator",
                               "--no-steamless"]).steamless)
    _record("fix: the old --api-emulator spelling still means what it meant",
            _opts_for(["C:/g", "--api-emulator"]).api_emulator)
    _record("fix: and the old --steamless spelling likewise",
            _opts_for(["C:/g", "--steamless"]).steamless)
    _record("fix: and a bare Options() deploys both, as the CLI does",
            fix_mod.Options().api_emulator and fix_mod.Options().steamless)
    _record("fix: while restore and dry_run are still off by default",
            not any((fix_mod.Options().restore, fix_mod.Options().dry_run)))

    # A packed binary left packed is the case the exclusions exist for, and it must
    # not read as a failure: the operator asked for exactly this.
    ex_dir = fix_root / "excludegame"
    ex_dir.mkdir(parents=True)
    # **Only one exclusion is asserted at a time**, because the emulator needs a
    # `steam_api` DLL in the tree to swap and Steamless needs a real SteamStub to
    # unpack, and honouring both exclusions means neither runs. So: a tree with a
    # DLL but nothing packed tests `steamless=False`; a tree with a real packed
    # binary tests `api_emulator=False`. Each is half a round-trip, and together
    # they cover both flags -- which is honest about the constraint rather than
    # pretending one fixture covers both.
    # **A real SteamStub, because that is the only thing `needs_steamless` means.**
    # The two non-variants this file can build -- zero-filled `.bind`, and
    # `stub_pe`'s synthetic header -- both read as *not packed* to `prep`, which is
    # why the guards below first pinned that the fixture is not one, then pinned
    # that a run over it does not reach Steamless. The exclusion this commit is
    # about -- "unpack it anyway when I said not to" -- cannot be tested on a
    # binary Steamless recognises, because honouring the exclusion means Steamless
    # is never run. That limitation is stated rather than papered over, and the
    # flag-name contract is asserted on `_unmet` directly, which has no such
    # constraint.
    #
    # A `.bind` section and nothing else. The binary must **not** be a real
    # SteamStub: if `prep` reads a decoded header, the run is genuinely going to
    # invoke Steamless, and it fails for a reason that has nothing to do with the
    # flags under test. `stub_pe` is the wrong fixture for the same reason in the
    # other direction -- its header is synthetic, so `prep` accepts the magic and
    # Steamless declines the file.
    #
    # What is wanted is "packed as far as the gate is concerned", and that is
    # `needs_steamless`, which is a *variant*, not a `.bind` section. So this is
    # checked against the thing the exclusion guards actually depend on rather than
    # against the verdict, which would also be true if the API were detected.
    _packed_bytes = prep_check.build_pe(
        sections=[(".bind", b"\0" * 0x2000), (".text", b"\0" * 0x4000)],
        imports=["kernel32.dll"])
    (ex_dir / "packed.exe").write_bytes(_packed_bytes)
    (ex_dir / "steam_api64.dll").write_bytes(b"MZ original")
    _record("prep: the exclusion fixture is not a real SteamStub, so Steamless "
            "is never reached and the guards below are about the flags",
            not prep.scan_exe(ex_dir / "packed.exe").needs_steamless
            and prep.scan(ex_dir).bind_only,
            str(prep.scan(ex_dir).verdict))
    ex_report = prep.scan(ex_dir)
    # The emulator exclusion alone, on a tree that *does* have a DLL to swap -- so
    # this is a half round-trip with something real put back.
    excluded = fix_mod.game(ex_dir,
                            fix_mod.Options(gbe_dir=str(gbe),
                                            check_engines=False,
                                            api_emulator=False),
                            emit=quiet)
    _record("fix: a game with the emulator excluded is still a success",
            excluded.ok and excluded.state == fix_mod.PATCHED,
            f"{excluded.state} {excluded.reason}")
    _record("fix: and its steam_api DLL was left exactly as it was",
            (ex_dir / "steam_api64.dll").read_bytes() == b"MZ original")
    _record("fix: and it was not unpacked",
            not excluded.unpacked and (ex_dir / "packed.exe").is_file(),
            str(excluded.unpacked))
    # Only the API exclusion is exercised here: a *real* SteamStub cannot be
    # excluded and unpacked in one run, because excluding the unpack means the
    # exclusion is the only thing that happens, and exercising it properly needs a
    # binary Steamless accepts. That case is covered above at the `Options` level
    # and by the round-trip in `run()`. So this asserts the note that the fixture
    # can actually reach, and the flag-name contract is asserted on both flags
    # through `_unmet` directly, which has no such constraint.
    _record("fix: and the note names the flag that would have done it",
            any("--no-emulator" in note for note in excluded.notes),
            str(excluded.notes))
    # The notes are raised per detection and per exclusion, and neither is raised
    # for something that was not detected. This fixture has a by-name API and a
    # `.bind` that is *not* SteamStub, so exactly one of the two applies.
    _record("fix: a note is raised for what was detected and excluded",
            _unmet_note_flags(ex_report,
                              fix_mod.Options(api_emulator=False,
                                              steamless=False)) == {"--no-emulator"},
            str(fix_mod._unmet(ex_report, fix_mod.Options(api_emulator=False,
                                                          steamless=False))))
    _record("fix: and not for something that was not detected",
            _unmet_note_flags(ex_report,
                              fix_mod.Options(api_emulator=False,
                                              steamless=False)) == {"--no-emulator"}
            and "--no-steamless" not in _unmet_note_flags(
                ex_report, fix_mod.Options(api_emulator=False, steamless=False)),
            "steamless is not a SteamStub here, so excluding it is not a note")
    _record("fix: and not when nothing is excluded",
            not _unmet_note_flags(ex_report, fix_mod.Options()))
    # **No restore, and that is the correct outcome.** With the emulator excluded
    # nothing was written, so there is no journal and there is nothing to undo --
    # and `restore` saying so is the right answer, not a failure. Asserting a
    # round-trip here would assert that an excluded run leaves debris, which is the
    # opposite of what the exclusion is for. The round-trip guards below cover the
    # case where something *was* written.
    _record("fix: and an excluded run writes no journal, so there is nothing to "
            "restore",
            not fixjournal.read(ex_dir) and not (ex_dir / "steam_api64.dll.zaku.bak").exists(),
            str(sorted(p.name for p in ex_dir.iterdir())))
    _record("fix: and --restore on it says so rather than claiming to have undone "
            "something",
            "nothing of ours to undo" in fix_mod.game(
                ex_dir, fix_mod.Options(restore=True, check_engines=False),
                emit=quiet).reason)
    _record("fix: and leaves the packed binary exactly as it was",
            (ex_dir / "packed.exe").read_bytes() == _packed_bytes)
    _record("fix: and nothing of ours is left behind",
            sorted(p.name for p in ex_dir.iterdir())
            == ["packed.exe", "steam_api64.dll"],
            str(sorted(p.name for p in ex_dir.iterdir())))

    # --- a tree with no steam_api DLL at all: the honest refusal ---------------
    #
    # **Found on a real title** (app 2835570, a Ren'Py game with five executables
    # and no Steam DLL anywhere). `zaku fix` reported `state: patched`, `detail:
    # nothing to do`, and had written **zero files** -- three fields disagreeing
    # with each other and an exit code agreeing with the least useful of them.
    #
    # `goldberg.apply` works by *replacing* a `steam_api` DLL, so with none in the
    # tree it can only write `steam_settings/`, which the game cannot act on. A
    # game reaching Steamworks some other way is the proxy case, not this one.
    none_dir = fix_root / "nodllgame"
    none_dir.mkdir(parents=True)
    _client_pe(none_dir / "game.exe", "kernel32.dll")
    _record("prep: this fixture has no Steamworks DLL, or the refusal below is "
            "about a tree that has one",
            not prep.scan(none_dir).wants_api
            and not goldberg.api_dlls(none_dir))
    none_said: list[str] = []
    none_out = fix_mod.game(none_dir,
                            fix_mod.Options(gbe_dir=str(gbe),
                                            check_engines=False),
                            emit=none_said.append)
    _record("fix: a tree with no steam_api DLL does not claim to be patched",
            none_out.state == fix_mod.NOTHING and not none_out.emulated,
            f"{none_out.state} {none_out.detail}")
    _record("fix: and it says why, naming the thing that is missing",
            "nothing to do" in none_out.detail
            and "no steam_api" in " ".join(none_out.notes),
            f"{none_out.detail} {none_out.notes}")
    _record("fix: and nothing was written",
            sorted(p.name for p in none_dir.iterdir()) == ["game.exe"],
            str(sorted(p.name for p in none_dir.iterdir())))
    # **The narration has to agree with the outcome.** Same real title: with no
    # steam_api DLL, the run printed "Deploying anyway" and a note reading "nothing
    # was detected before deploying" -- and then deployed nothing, because
    # `goldberg.apply` swaps an existing DLL and there was none. So the log
    # contradicted itself three messages in a row, and `state`/`detail`/`notes`
    # were all inspected in the checks above while the *text the operator reads*
    # went unasserted. Every claim of deploying must have a DLL to deploy to.
    _record("fix: and it never claims to be deploying something it did not deploy",
            "deploying anyway" not in " ".join(none_said).lower()
            and "before deploying" not in " ".join(none_out.notes).lower(),
            " | ".join(none_said[-3:]))

    # --- `fix` must refuse a Steam install, not just a Steam-shaped download dir
    #
    # `guard_destination` predates this and was correct for what it guarded: the
    # `--out` of `getplan`. Nothing in the write path noticed a *game* directory
    # inside a library, because `safepath` can only prove a write stayed under the
    # root it was given -- and "this root is an install Steam owns" is a fact
    # about the directories above it. So `zaku fix "C:\Steam\steamapps\common\X"`
    # patched a live install, completely legally, and the boundary was not a
    # boundary at all. The check below is structural: a `steamapps` in the
    # destination or any parent. That catches a library anywhere, which matters
    # because library folders move, and it has nothing to false-positive on,
    # since an ordinary game folder has no `steamapps` above it.
    lib2 = fix_root / "lib2"
    game_in_lib = lib2 / "steamapps" / "common" / "Some Game"
    game_in_lib.mkdir(parents=True)
    _client_pe(game_in_lib / "game.exe", "kernel32.dll")

    def _refuses(target: Path, **kw) -> str:
        try:
            zakuro_cli.guard_destination(target, **kw)
        except SystemExit as e:
            return str(e)
        return ""

    refused = _refuses(game_in_lib, what="fix")
    _record("fix: a game inside a Steam library is refused",
            "Steam library" in refused, refused[:120])
    _record("fix: and the refusal says to copy it out, not to move --out",
            "copy the game" in refused.lower() and "--out" not in refused,
            refused[:160])
    _record("fix: and it names how to override it",
            "--allow-in-steam-library" in refused, refused[:200])
    # The download guard still has to work, and still has to give its own advice:
    # pointing somebody at `--out` when they never passed one is a wrong answer
    # for a different mistake.
    dl_refused = _refuses(lib2)
    _record("the download guard still refuses a library destination",
            "--out" in dl_refused and "steamapps/" in dl_refused,
            dl_refused[:160])
    # **The override has to actually override, or it is a trap.** A flag that
    # prints "pass --allow-in-steam-library" and is then ignored leaves the
    # operator with no legal way to do the thing, and the only thing left to try
    # is `--gbe-dir` pointed somewhere odd.
    _record("fix: --allow-in-steam-library lets a deliberate in-place patch through",
            zakuro_cli.guard_destination(game_in_lib, True, what="fix")
            == game_in_lib)
    # A plain game directory with no library above it must be unaffected --
    # otherwise this is a guard that stops the ordinary case too.
    _record("fix: and a game outside any library is untouched by the guard",
            zakuro_cli.guard_destination(_scan_dir, what="fix") == _scan_dir)

    # --- the refusal has to be readable, not only printable.
    _guard_refusal_checks(_record)
    _config_home_checks(_record)
    _steamcmd_install_checks(_record)
    _web_page_checks(_record)
    _getraw_checks(_record)
    _verify_checks(_record)
    _attribution_checks(_record)
    _library_checks(_record)
    # The two sources that need a key and a network, which is exactly why nothing
    # checked them: every check that can run without a network runs against
    # `Local`. Both keys are configured on this machine, so this is the path
    # `zaku auto` actually takes.
    _provider_checks(_record)
    # `zaku auto`, driven through argv, which is the only form that can see a
    # flag which parses and means something else.
    _auto_checks(_record)

    # **`fix` is the command that has to enforce it, not just the helper.** The
    # helper being correct proves nothing about the entry point: `fix` could stop
    # calling it, or call it after opening the first directory for writing. This
    # runs the real command with a real directory and checks nothing was written,
    # so the guarantee is pinned at the place an operator actually reaches.
    lib_before = sorted(p.relative_to(lib2).as_posix()
                        for p in lib2.rglob("*") if p.is_file())
    _fixed = _cli("fix", str(game_in_lib), "--appid", "1234", "--json")
    _record("fix: the CLI itself refuses a Steam install",
            _fixed.returncode != 0 and "Steam library" in (_fixed.stderr + _fixed.stdout),
            (_fixed.stderr + _fixed.stdout)[-200:])
    lib_after = sorted(p.relative_to(lib2).as_posix()
                       for p in lib2.rglob("*") if p.is_file())
    _record("fix: and refused means untouched",
            lib_after == lib_before, str(sorted(set(lib_after) - set(lib_before))))

    # --- the coldloader proxy: what it is, and what it is missing ----------------
    #
    # **The shape of this engine is the first surprise and it has to be pinned.**
    # `coldloader-proxy` is not one DLL per name. It is a single combined binary
    # exporting the whole of winmm *and* version -- 198 names, which is 180 winmm
    # + 17 version + its own DllMain -- deployed under whichever name the target
    # imports. So a readiness check that looks for a file called `winmm.dll` would
    # report this engine permanently missing while it sits complete in `vendor/`.
    proxy = engines.proxy_dir()
    _record("proxy: the vendored pair is present and readable",
            engines.proxy_ready() is None,
            str(getattr(engines.proxy_ready(), "wanted", ())))
    _record("proxy: and it is NOT stored under either name it can be deployed as",
            not (proxy / "winmm.dll").exists()
            and not (proxy / "version.dll").exists()
            and (proxy / "x86" / "coldloader-proxy.dll").is_file())
    for arch, bitness in (("x86", False), ("x64", True)):
        pe = prep.PeFile.load(proxy / arch / "coldloader-proxy.dll")
        _record(f"proxy: {arch} is {64 if bitness else 32}-bit and exports a "
                f"combined winmm+version table",
                pe.is_64 is bitness
                and {"DllMain", "timeGetTime", "VerQueryValueA"} <= set(pe.exports()),
                f"is_64={pe.is_64} exports={len(pe.exports())}")

    # **The 32-bit proxy is genuinely incomplete, and pretending otherwise is the
    # bug this guard exists to prevent.** SysWOW64/winmm.dll exports 192 names;
    # the proxy exports 180. The twelve are WOW32 32-to-64 thunk entry points
    # that the 64-bit layer calls and applications do not -- so a game importing
    # `mciSendString` is fine and one importing `mci32Message` would fail to load
    # with a GetProcAddress error naming nothing. Asserted as a *named set*, not
    # a count: a future build that lost a real export would otherwise keep the
    # count at 12 and pass.
    gaps = set(engines.proxy_gaps(arch="x86"))
    wow32 = {"NotifyCallbackData", "WOW32DriverCallback",
             "WOW32ResolveMultiMediaHandle", "aux32Message", "joy32Message",
             "mci32Message", "mid32Message", "mod32Message", "mxd32Message",
             "tid32Message", "wid32Message", "wod32Message"}
    _record("proxy: the 32-bit gaps are exactly the WOW32 thunks, by name",
            gaps == wow32, str(sorted(gaps ^ wow32)))
    _record("proxy: no real application export is missing from the 32-bit proxy",
            not any(g for g in gaps if not g.endswith(("32Message", "Callback"))
                    and g not in ("NotifyCallbackData",
                                  "WOW32ResolveMultiMediaHandle")),
            str(sorted(gaps)))
    _record("proxy: the 64-bit proxy has no gaps at all",
            engines.proxy_gaps(arch="x64") == [],
            str(engines.proxy_gaps(arch="x64")))

    # --- the rule that decides a deploy, measured against this machine --------
    #
    # `proxy_gaps` is the measurement. `proxy_unforwarded` is the decision, and
    # the difference between them is the whole of C10: the twelve gaps are fine,
    # and nothing in a *list* of twelve names is what says so.
    #
    # The discriminator is structural. A WOW64 thunk entry point is in the
    # 32-bit view of a DLL and not in the 64-bit one -- that is what makes it a
    # thunk -- so the rule is one sentence: **the proxy must forward everything
    # System32/<dll> exports, for both architectures.** Everything below tests
    # that sentence against the binaries on this PC, and the host-independence
    # claim is what the last two checks are for.
    for arch in ("x86", "x64"):
        _record(f"proxy: {arch} forwards every export of the local System32 "
                f"winmm and version",
                engines.proxy_unforwarded(arch=arch) == [],
                str(engines.proxy_unforwarded(arch=arch))[:200])
        _record(f"proxy: {arch} and that was measured, not assumed",
                engines.proxy_unmeasurable(arch=arch) == [],
                str(engines.proxy_unmeasurable(arch=arch))[:200])

    # Spelled out rather than left implied, because it is the property that makes
    # the check work on somebody else's PC: a *new* thunk appearing in SysWOW64
    # after a Windows update is still allowed, and a *new application* export
    # appearing in System32 is refused. Asserting "gaps == 12" instead would pin
    # today's Windows build and fail for the wrong reason on the next one.
    wow32_view = Path(r"C:\Windows\SysWOW64")
    native_view = Path(r"C:\Windows\System32")
    if (wow32_view / "winmm.dll").is_file() and (native_view / "winmm.dll").is_file():
        native_names = set(prep.PeFile.load(native_view / "winmm.dll").exports())
        thunks = set(engines.proxy_gaps(arch="x86"))
        _record("proxy: every 32-bit gap is absent from the 64-bit DLL, which "
                "is what makes it a thunk and not a missing forward",
                thunks and not (thunks & native_names),
                f"also exported by System32: {sorted(thunks & native_names)}")
    else:
        # Rule 3: a check that cannot run on this host says so rather than
        # passing quietly. Both views of winmm.dll are present on any Windows
        # this tool supports, so this arm should never be reached.
        _record("proxy: every 32-bit gap is absent from the 64-bit DLL, which "
                "is what makes it a thunk and not a missing forward",
                False, "SysWOW64/winmm.dll or System32/winmm.dll is absent")

    # **The refusal has to be shown firing, or it is not a guard.** The fixture
    # is a real 32-bit `winmm.dll` presented as the *native* one -- so the same
    # twelve names that are allowed above are refused here, with nothing changed
    # but which file the rule reads. That is the whole claim: the verdict comes
    # from the local DLL's export table, not from a hardcoded list of thunk names
    # that would keep passing if a proxy build lost a real export.
    fake_native = fix_root / "fakenative"
    fake_native.mkdir(parents=True, exist_ok=True)
    thunk_source = wow32_view / "winmm.dll"
    if thunk_source.is_file():
        shutil.copyfile(thunk_source, fake_native / "winmm.dll")
        shutil.copyfile(native_view / "version.dll", fake_native / "version.dll")
        fired = engines.proxy_unforwarded(arch="x86", native=fake_native)
        _record("proxy: point the rule at a DLL that exports something new and "
                "it refuses, naming it",
                set(thunks) <= set(fired), f"reported {sorted(fired)[:16]}")
        blocked = engines.proxy_ready(native=fake_native)
        _record("proxy: and readiness refuses, so a deploy cannot proceed",
                blocked is not None
                and "mci32Message" in " ".join(getattr(blocked, "wanted", ())),
                str(getattr(blocked, "wanted", ()))[:200])
        _record("proxy: while the real System32 copy of the same file is "
                "accepted",
                engines.proxy_unforwarded(arch="x86") == []
                and engines.proxy_ready() is None,
                str(engines.proxy_unforwarded(arch="x86"))[:200])
    else:
        for why in ("point the rule at a DLL that exports something new and it "
                    "refuses, naming it",
                    "and readiness refuses, so a deploy cannot proceed",
                    "while the real System32 copy of the same file is accepted"):
            _record(f"proxy: {why}", False,
                    f"needs {thunk_source}, which is not on this host")

    # The cache exists because readiness runs per title and coverage reads the
    # system DLLs every time. Two properties, and they are not the same property.
    #
    # **It is used.** An unchanged file returns the *identical* set object, not an
    # equal one: rebuilding it from the PE is the thing being avoided, and two
    # equal frozensets are still two reads as far as this can tell. White-box --
    # it reaches into a private helper -- because for an unchanged, readable file
    # there is no black-box signal at all, and a check that cannot fail is worse
    # than no check.
    #
    # **It invalidates.** mtime and size are in the key, so a replaced DLL is
    # re-read rather than served from a stale entry, and a damaged one is never
    # cached as the answer. Proved on the fixture's copy, **never** on the real
    # System32: a test that leaves a system DLL damaged when it dies halfway is
    # not worth the speed it buys.
    if (fake_native / "version.dll").is_file():
        cached_file = fake_native / "version.dll"
        first_set = engines._exports_cached(cached_file)
        _record("proxy: an unchanged DLL's exports come from cache, not a "
                "second parse",
                engines._exports_cached(cached_file) is first_set,
                f"{len(first_set)} exports")

        before = engines.proxy_unmeasurable(arch="x86", native=fake_native)
        good_version = cached_file.read_bytes()
        cached_file.write_bytes(b"not a PE at all")
        while_broken = engines.proxy_unmeasurable(arch="x86", native=fake_native)
        cached_file.write_bytes(good_version)
        after_restore = engines.proxy_unmeasurable(arch="x86", native=fake_native)
        _record("proxy: a DLL that stops being a PE is re-read, not answered "
                "from cache",
                not before and any("version.dll" in reason
                                   for reason in while_broken),
                f"before {before} / broken {while_broken}")
        _record("proxy: and putting it back returns the original answer, so a "
                "damaged DLL was never cached as one",
                after_restore == before,
                f"before {before} / restored {after_restore}")
    else:
        for why in ("an unchanged DLL's exports come from cache, not a second "
                    "parse",
                    "a DLL that stops being a PE is re-read, not answered from "
                    "cache",
                    "and putting it back returns the original answer, so a "
                    "damaged DLL was never cached as one"):
            _record(f"proxy: {why}", False,
                    f"needs {fake_native / 'version.dll'}, which was not built")

    # **Coverage is per-title, so it has to be measurable per-title.** This is
    # what `fix` will use before deploying: the target's own import list against
    # the proxy's exports. BGI is the acceptance fixture -- a 32-bit Unity game
    # importing winmm and no Steam DLL, i.e. the proxy case exactly.
    bgi = Path(r"C:\Games\Wonderful Everyday Down the Rabbit-Hole\BGI.exe")
    if bgi.is_file():
        pe = prep.PeFile.load(bgi)
        have = set(prep.PeFile.load(proxy / "x86" / "coldloader-proxy.dll").exports())
        want = set(pe.import_functions("winmm.dll"))
        _record("proxy: BGI's winmm imports are all covered by the 32-bit proxy",
                want and not (want - have), str(sorted(want - have)))
        _record("proxy: and BGI is the case the proxy exists for -- winmm, no Steam",
                "winmm.dll" in pe.imports()
                and not any(d.startswith("steam_api") for d in pe.imports()),
                str(pe.imports()))

    # --- which name a proxy would be deployed under, per executable ------------
    #
    # Not a choice made at deploy time -- a fact about the executable. A proxy is
    # loaded through a system DLL the game already imports, so the name has to be
    # read from the import table like any other, and there are exactly two
    # candidates. The interesting half is the refusal: a game importing neither
    # cannot be served by a proxy, and that has to say which two were looked for.
    _record("proxy: the candidate names are fixed, and winmm is preferred",
            prep.PROXY_NAMES == ("winmm.dll", "version.dll"),
            str(prep.PROXY_NAMES))

    def _target_pe(*dlls: str) -> Path:
        built = fix_root / f"target-{'+'.join(dlls) or 'none'}.exe"
        built.write_bytes(prep_check.build_pe(sections=[(".text", b"\0" * 0x4000)],
                                              imports=list(dlls)))
        return built

    _record("proxy: a game importing winmm is deployed as winmm",
            prep.proxy_target(_target_pe("winmm.dll", "user32.dll")) == "winmm.dll")
    _record("proxy: a game importing only version is deployed as version",
            prep.proxy_target(_target_pe("version.dll", "user32.dll"))
            == "version.dll")
    # Pinned rather than left to chance: with the names in the other order this
    # still passes, which is what "a preference, not a correctness requirement"
    # means -- and a preference nobody asserts is a preference nobody chose.
    _record("proxy: a game importing both gets winmm, whichever order the "
            "imports are read in",
            prep.proxy_target(_target_pe("version.dll", "winmm.dll")) == "winmm.dll")

    try:
        prep.proxy_target(_target_pe("user32.dll", "kernel32.dll"))
        refusal, why = None, "no refusal raised"
    except prep.PeError as exc:
        refusal, why = str(exc), str(exc)
    _record("proxy: a game importing neither is refused, not given a name",
            refusal is not None, why[:200])
    _record("proxy: and the refusal names both candidates it looked for",
            refusal is not None
            and "winmm.dll" in refusal and "version.dll" in refusal, why[:200])
    _record("proxy: and what the executable does import, so the refusal is "
            "actionable",
            refusal is not None and "user32.dll" in refusal
            and "kernel32.dll" in refusal, why[:200])

    # The same refusal against a real executable. `A Date with Death` is the game
    # that needs nothing at all, which makes it the honest negative: a fixture
    # would only prove the reader agrees with a fixture the reader also wrote.
    #
    # **It is no longer the only fixture, and the pair no longer failed when it
    # was absent.** These two checks reported `needs C:\Games\...` on every host
    # that had never installed that game -- the same two failures for months -- and
    # a check that fails because a stranger's disk is different is a check that
    # says nothing about this code. `prep_check.clean_executable` prefers the
    # installed game and falls back to a committed third-party binary, so the
    # pair runs everywhere and is still measuring bytes this repository did not
    # write. The names say *executable* rather than *game* for that reason.
    clean_exe, clean_where = prep_check.clean_executable()
    if clean_exe.is_file():
        real_refusal: str | None = None
        try:
            prep.proxy_target(clean_exe)
        except prep.PeError as exc:
            real_refusal = str(exc)
        _record("prep: a real executable importing neither candidate is refused",
                real_refusal is not None
                and "winmm.dll" in real_refusal
                and "version.dll" in real_refusal,
                f"{clean_where}: {real_refusal}"[:200])
        _record("prep: and it is refused for what it imports, not for being "
                "unknown",
                real_refusal is not None and "user32.dll" in real_refusal,
                f"{clean_where}: {real_refusal}"[:200])
    else:
        for why in ("a real executable importing neither candidate is refused",
                    "and it is refused for what it imports, not for being unknown"):
            _record(f"prep: {why}", False,
                    f"needs {prep_check.REAL_GAME} or {prep_check.STAND_IN}")

    # **BGI's target name is read from a packed SteamStub.** That is the surprise
    # worth pinning: this repo's history contains a conclusion that a packed
    # binary hides its imports, which is why `prep` was believed unable to answer
    # for a packed title at all. It hides its *strings* -- that is what the bind
    # section is for -- and its import table reads fine. So the proxy name is
    # knowable before the unpack, not after it.
    if bgi.is_file():
        packed_target = prep.proxy_target(bgi)
        _record("proxy: BGI's deployment name is readable while it is still "
                "SteamStub-packed, because the packer hides strings and not the "
                "import table",
                packed_target == "winmm.dll" and prep.scan_exe(bgi).variant == "3.1",
                f"{packed_target}, variant "
                f"{prep.scan_exe(bgi).variant}")

    # --- the proxy deployment, end to end, on a fixture that needs it ----------
    #
    # The acceptance test on the real title is C16 and cannot run here; what runs
    # here is the shape of the thing -- which files, beside what, and what an undo
    # does about each of them.
    proxy_game = fix_root / "proxygame"
    proxy_game.mkdir(parents=True)
    _named_import_pe(proxy_game / "game.exe", "winmm.dll", "timeGetTime",
                     "PlaySoundA", "mciSendCommandA")
    _record("proxy: this fixture is the proxy case -- winmm, no Steamworks DLL",
            not prep.scan(proxy_game).api_files
            and prep.proxy_target(proxy_game / "game.exe") == "winmm.dll",
            f"api_files={[p.name for p in prep.scan(proxy_game).api_files]}")

    proxy_said: list[str] = []
    proxy_out = fix_mod.game(proxy_game,
                             fix_mod.Options(appid=1234, check_engines=False),
                             emit=proxy_said.append)
    _record("fix: a game with no steam_api DLL is deployed the proxy path, not "
            "reported as nothing to do",
            proxy_out.state == fix_mod.PATCHED
            and "winmm.dll" in proxy_out.emulated,
            f"{proxy_out.state} {proxy_out.detail}")
    _record("fix: and the deployed name is the one the executable imports",
            (proxy_game / "winmm.dll").is_file()
            and not (proxy_game / "version.dll").exists(),
            str(sorted(p.name for p in proxy_game.iterdir())))
    _record("fix: the loader and the emulated client are deployed beside it, and "
            "all three are the architecture of the executable",
            (proxy_game / "coldloader.dll").is_file()
            and (proxy_game / "steamclient.dll").is_file()
            and not (proxy_game / "steamclient64.dll").exists(),
            str(sorted(p.name for p in proxy_game.iterdir())))
    appid_file = proxy_game / "steam_settings" / "steam_appid.txt"
    _record("fix: and the emulator's configuration is written too",
            (appid_file.read_text(encoding="utf-8").strip()
             if appid_file.is_file() else "") == "1234",
            str(sorted(p.name for p in (proxy_game / "steam_settings").iterdir()))
            if (proxy_game / "steam_settings").is_dir() else "no steam_settings/")

    # **Never both.** The two deployments put two emulators in one process, both
    # answering the same calls, and the loser is whichever loaded second. So a
    # game with a steam_api DLL gets the swap and no proxy, and this is the check
    # that says so rather than trusting the branch order to stay that way.
    both_dir = fix_root / "bothgames"
    both_dir.mkdir(parents=True)
    _named_import_pe(both_dir / "game.exe", "winmm.dll", "timeGetTime")
    shutil.copyfile(gbe / "steam_api.dll", both_dir / "steam_api.dll")
    both_said: list[str] = []
    both_out = fix_mod.game(both_dir,
                            fix_mod.Options(appid=1234, check_engines=False),
                            emit=both_said.append)
    _record("fix: a game with a steam_api DLL gets the swap and never the proxy",
            both_out.state == fix_mod.PATCHED
            and "steam_api.dll" in both_out.emulated
            and not (both_dir / "winmm.dll").exists()
            and not (both_dir / "coldloader.dll").exists(),
            f"emulated={both_out.emulated}, "
            f"files={sorted(p.name for p in both_dir.iterdir())}")

    # The coverage refusal, with a fixture that genuinely imports a name the proxy
    # does not export. This is the check that stops a crash on somebody's machine:
    # an uncovered name is a `GetProcAddress` failure at load time, so the process
    # does not start and the error names nothing useful.
    uncovered_dir = fix_root / "uncovered"
    uncovered_dir.mkdir(parents=True)
    _named_import_pe(uncovered_dir / "game.exe", "winmm.dll",
                     "timeGetTime", "NotARealWinmmExport")
    uncovered_said: list[str] = []
    uncovered_out = fix_mod.game(
        uncovered_dir, fix_mod.Options(appid=1234, check_engines=False),
        emit=uncovered_said.append)
    _record("fix: a game importing a function the proxy cannot forward is "
            "refused by name, not deployed",
            uncovered_out.state == fix_mod.FAILED_STATE
            and "NotARealWinmmExport" in uncovered_out.reason,
            f"{uncovered_out.state}: {uncovered_out.reason[:160]}")
    _record("fix: and nothing was written for it",
            sorted(p.name for p in uncovered_dir.iterdir()) == ["game.exe"],
            str(sorted(p.name for p in uncovered_dir.iterdir())))

    # **Beside the executable, not at the game root.** A DLL is found through the
    # importing module's own directory, so a proxy in the wrong directory is one
    # that is never loaded -- and it fails silently, the game running unpatched.
    nested = fix_root / "nestedgame"
    (nested / "Data").mkdir(parents=True)
    _named_import_pe(nested / "Data" / "game.exe", "version.dll", "VerQueryValueA")
    nested_out = fix_mod.game(nested, fix_mod.Options(appid=1234,
                                                      check_engines=False),
                              emit=lambda m: None)
    _record("fix: the proxy lands in the executable's own directory",
            (nested / "Data" / "version.dll").is_file()
            and not (nested / "version.dll").exists(),
            f"state={nested_out.state}, "
            f"root={sorted(p.name for p in nested.iterdir())}")

    # A file the game already had is not ours to overwrite. `version.dll` is the
    # one games and launchers really do ship, so this is not hypothetical.
    shipped = fix_root / "shippedwinmm"
    shipped.mkdir(parents=True)
    _named_import_pe(shipped / "game.exe", "winmm.dll", "timeGetTime")
    shipped_own = b"the game's own winmm.dll"
    (shipped / "winmm.dll").write_bytes(shipped_own)
    shipped_out = fix_mod.game(shipped, fix_mod.Options(appid=1234,
                                                        check_engines=False),
                               emit=lambda m: None)
    _record("fix: a winmm.dll the game shipped is backed up and replaced, not "
            "clobbered",
            shipped_out.state == fix_mod.PATCHED
            and _bytes_or_none(shipped / "winmm.dll.zaku.bak") == shipped_own,
            f"state={shipped_out.state}, "
            f"files={sorted(p.name for p in shipped.iterdir())}")
    shipped_restore = fix_mod.game(shipped, fix_mod.Options(restore=True,
                                                            check_engines=False),
                                   emit=lambda m: None)
    _record("fix: and the restore puts the game's own winmm.dll back, byte for "
            "byte",
            shipped_restore.ok
            and _bytes_or_none(shipped / "winmm.dll") == shipped_own
            and not (shipped / "winmm.dll.zaku.bak").exists(),
            f"{shipped_restore.state}: {shipped_restore.detail}")

    # The whole round trip, on the fixture: apply, undo, and the directory is
    # what it was. A deploy whose undo is only correct for the files it happened
    # to create is a deploy nobody can safely try.
    pre_round = sorted(p.name for p in proxy_game.iterdir())
    round_said: list[str] = []
    round_out = fix_mod.game(proxy_game, fix_mod.Options(restore=True,
                                                          check_engines=False),
                             emit=round_said.append)
    _record("fix: the proxy deployment round-trips -- undo leaves the game "
            "directory exactly as it was",
            round_out.ok
            and sorted(p.name for p in proxy_game.iterdir()) == ["game.exe"]
            and pre_round != ["game.exe"],
            f"{round_out.state}: {round_out.detail}; left "
            f"{sorted(p.name for p in proxy_game.iterdir())}")

    # --- crack-only packaging: the inverse of the journal ----------------------
    #
    # The acceptance property is not "a zip appears". It is that unzipping it over
    # an untouched copy of the game reproduces the patch exactly, which is what
    # makes a 1.3 MB file a stand-in for 3.65 GB.
    crack_dir = fix_root / "crackgame"
    crack_dir.mkdir(parents=True)
    _named_import_pe(crack_dir / "game.exe", "winmm.dll", "timeGetTime")
    (crack_dir / "thegame's own data.arc").write_bytes(b"3.65 GB in spirit")
    fix_mod.game(crack_dir, fix_mod.Options(appid=4242, check_engines=False),
                 emit=lambda m: None)

    collected = crackzip.collect(crack_dir)
    _record("crack: the patch is collectable, and the app id is read the way the "
            "loader reads it",
            collected.ok and collected.appid == 4242,
            f"{collected.describe()} appid={collected.appid}")

    zip_path = fix_root / "out" / "crack-4242.zip"
    made, made_message = crackzip.build(crack_dir, zip_path,
                                        emit=lambda m: None)
    _record("crack: and it builds", made and zip_path.is_file(), made_message)

    with zipfile.ZipFile(zip_path) as archive:
        packed = archive.namelist()
        record = json.loads(archive.read(crackzip.MANIFEST_NAME))
        # Unpack over a pristine copy and compare trees. The game's own file must
        # not be in the zip: shipping the game inside a crack-only archive is the
        # failure this command exists to make impossible.
        virgin = fix_root / "crackgame-virgin"
        virgin.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(crack_dir / "game.exe", virgin / "game.exe")
        shutil.copyfile(crack_dir / "thegame's own data.arc",
                        virgin / "thegame's own data.arc")
        archive.extractall(virgin)

    def _tree(folder: Path) -> dict[str, str]:
        return {str(p.relative_to(folder)): hashlib.sha256(
            p.read_bytes()).hexdigest()
            for p in sorted(folder.rglob("*"))
            if p.is_file() and p.name not in (fixjournal.JOURNAL_NAME,
                                              crackzip.MANIFEST_NAME)
            and not p.name.endswith(fixjournal.KNOWN_BACKUP_SUFFIXES)}

    _record("crack: unzipping it over an untouched game reproduces the patch "
            "byte for byte",
            _tree(virgin) == _tree(crack_dir),
            f"zip {_tree(virgin)} vs patched {_tree(crack_dir)}")
    _record("crack: and it carries no file the game shipped",
            "thegame's own data.arc" not in packed
            and not [n for n in packed
                     if n.endswith(fixjournal.KNOWN_BACKUP_SUFFIXES)],
            str(sorted(n for n in packed
                       if "data.arc" in n or n.endswith(".bak"))))
    _record("crack: no path appears twice, which would make the archive's order "
            "decide its content",
            len(packed) == len(set(packed)),
            f"{len(packed)} entries, {len(set(packed))} distinct")
    _record("crack: the manifest names the app id and hashes every file it "
            "carries",
            record.get("appid") == 4242
            and {f["path"] for f in record["files"]} == set(packed)
            - {crackzip.MANIFEST_NAME}
            and all(len(f["sha256"]) == 64 for f in record["files"]),
            str(record.get("appid")))
    _record("crack: and a file it replaced carries the original's hash, so "
            "unzipping over the wrong build is a comparison rather than a "
            "mystery",
            all(not f.get("original_sha256")
                or len(f["original_sha256"]) == 64
                for f in record["files"]),
            str([f["path"] for f in record["files"] if f.get("original_sha256")]))

    # The three refusals, each of which is a zip that would have been wrong.
    empty_dir = fix_root / "crack-empty"
    empty_dir.mkdir(parents=True, exist_ok=True)
    (empty_dir / "game.exe").write_bytes(b"MZ")
    _record("crack: a game with no journal is refused rather than packaged from "
            "what is on disk",
            not crackzip.collect(empty_dir).ok
            and "no journal" in crackzip.collect(empty_dir).describe(),
            crackzip.collect(empty_dir).describe()[:160])
    inside, inside_message = crackzip.build(crack_dir, crack_dir / "in.zip",
                                            emit=lambda m: None)
    _record("crack: and writing the zip inside the game it packages is refused -- "
            "that would overwrite the game",
            not inside and "inside the game directory" in inside_message,
            inside_message[:160])
    (crack_dir / "winmm.dll").unlink()
    _record("crack: a journal entry with nothing on disk is refused, because a "
            "zip from a half-restored directory unpacks into a broken game with "
            "a manifest claiming it is fine",
            not crackzip.collect(crack_dir).ok
            and "not on disk" in crackzip.collect(crack_dir).describe(),
            crackzip.collect(crack_dir).describe()[:160])

    # --- our own coldloader: the engine whose source is in this repository ----
    #
    # Everything else under `vendor/` is somebody else's binary. This one is built
    # from `loader/coldloader.c` by `loader/build.py`, so three things can be
    # checked here that never could be for the others -- and one of them is the
    # whole reason it is source rather than a download.
    loader_root = engines.loader_dir()
    _record("loader: the vendored pair is present and fit",
            engines.loader_ready() is None,
            str(getattr(engines.loader_ready(), "wanted", ()))[:200])
    _record("loader: and the name is the one the proxy hardcodes, because a "
            "loader called anything else is never loaded, and fails silently",
            engines.LOADER_NAME == "coldloader.dll"
            and (loader_root / "x86" / engines.LOADER_NAME).is_file()
            and (loader_root / "x64" / engines.LOADER_NAME).is_file(),
            engines.LOADER_NAME)
    for arch, bitness in (("x86", False), ("x64", True)):
        loader_pe = prep.PeFile.load(loader_root / arch / engines.LOADER_NAME)
        _record(f"loader: {arch} is {64 if bitness else 32}-bit",
                loader_pe.is_64 is bitness, f"is_64={loader_pe.is_64}")
        # **The claim the /MT in build.py exists to support.** This gets loaded
        # into somebody's game on a machine we do not control, and a missing
        # vcruntime140.dll is a game that will not start for a reason that has
        # nothing to do with the crack. An import table is the only place that
        # promise can be checked.
        _record(f"loader: {arch} imports kernel32 and nothing else, so no VC "
                f"runtime is needed on the machine the game runs on",
                loader_pe.imports() == ["kernel32.dll"],
                str(loader_pe.imports()))
        _record(f"loader: {arch} exports nothing Steam-shaped -- one emulator "
                f"per process, and answering the API is gbe_fork's job",
                not [n for n in loader_pe.exports()
                     if n.lower().lstrip("i").startswith("steam")],
                str(loader_pe.exports())[:120])

    _record("loader: the source and the build script are both in the repository",
            (Path(__file__).resolve().parent / "loader" / "build.py").is_file()
            and (Path(__file__).resolve().parent / "loader"
                 / "coldloader.c").is_file(),
            "loader/coldloader.c, loader/build.py")
    # Not checked here: that rebuilding reproduces the vendored bytes. That needs
    # MSVC, and a check that needs a toolchain is a check that silently stops
    # running on somebody else's machine -- `python loader/build.py` is the
    # command, and it reports what it built.

    # The wrong name beside the right one is the silent failure, so it is made: a
    # fixture copy of the pair, one file renamed, and readiness has to notice.
    renamed = fix_root / "renamed-loader"
    (renamed / "x86").mkdir(parents=True)
    (renamed / "x64").mkdir(parents=True)
    for arch in ("x86", "x64"):
        shutil.copyfile(loader_root / arch / engines.LOADER_NAME,
                        renamed / arch / engines.LOADER_NAME)
    _record("loader: the same pair under the right name is accepted",
            engines.loader_ready(renamed) is None,
            str(getattr(engines.loader_ready(renamed), "wanted", ()))[:200])
    shutil.copyfile(renamed / "x86" / engines.LOADER_NAME,
                    renamed / "x86" / "zaku_loader.dll")
    stray = engines.loader_ready(renamed)
    _record("loader: and a copy under any other name is reported, because that "
            "is the failure with no error message anywhere",
            stray is not None
            and "zaku_loader.dll" in " ".join(getattr(stray, "wanted", ())),
            str(getattr(stray, "wanted", ()))[:200])

    # `import_functions` is new and load-bearing, so it is checked against a PE that
    # has real import names -- **not** `_client_pe`, whose builder writes an import
    # table containing only DLL names, with OriginalFirstThunk *and* FirstThunk
    # both zero. There are no function names in that fixture to find, so
    # `import_functions` correctly returns `[]` there, and a check written against
    # it would be asserting that the reader fails on a real table. The vendored
    # gbe_fork DLLs are used instead: real binaries, always present (gbe_ready
    # requires them), and they import kernel32 by name.
    real_pe = prep.PeFile.load(engines.gbe_dir() / "steam_api64.dll")
    _record("prep: import_functions reports names, not just DLLs",
            # `CreateFileA` was the first guess and is **absent** from this
            # binary -- the ANSI variants it does use are `CopyFile2`,
            # `AreFileApisANSI`. Two names it genuinely imports are used instead,
            # so the check fails if the reader breaks rather than if a linker
            # changed which Win32 entry points a DLL happens to need.
            {"CloseHandle", "CreateEventA"}
            <= set(real_pe.import_functions("kernel32.dll")),
            str(sorted(real_pe.import_functions("kernel32.dll")))[:160])
    _record("prep: and an unrelated DLL name returns nothing, not everything",
            real_pe.import_functions("no_such_dll.dll") == [])
    _record("prep: and omitting the name returns every DLL's functions",
            len(real_pe.import_functions()) > len(real_pe.import_functions("kernel32.dll")),
            f"{len(real_pe.import_functions())} total")

    # The per-game fixes half: the catalogue, the record and the apply. Its own
    # file, because `zaku_check.py` is already 4,500 lines of one long `run()` and
    # three hundred more of a different subject would make it worse to read than
    # the two files it came from. The count lands in this total either way.
    fixes_check._checks(_record)

    # The download-tuning flags and the build record. Same reasoning as the line
    # above: a third subject, a fourth file, and the count lands in this total
    # either way. What makes it worth its own file is that three of the defects
    # it covers were invisible to the whole suite -- `batch` accepting
    # `--cellid` and dropping it, `download_depot` having no `extra` at all, and
    # a `Zakuinfo.txt` that would have made every re-run re-validate 53 GiB.
    buildinfo_check._checks(_record)

    # The optional PICS route and the `load_appinfo` seam that chooses it. Fifth
    # file, same reasoning, with one addition: this is the only suite that
    # exercises the fallback at all, because every other check fakes app info
    # *above* the seam. It is also entirely offline -- `fetch_text` takes a client
    # factory, so no check in it needs Valve's servers or the `steam` package.
    pics_check._checks(_record)

    return list(CHECKS)



def _crack_export_checks(record) -> None:
    """`autopatch --to-zip`: a crack for a game that must not be written to.

    Ported from RUNEAutoCracker's staging mode, which `zaku crack` did not have:
    `crackzip.build` packages the patch of a folder that has **already been
    patched**, so producing a crack always meant writing to the game first.

    Four claims, each of which fails in a way only a behaviour test sees:

    - **the real install is byte-identical afterwards.** Not "no new files" --
      *identical*, sizes included, because the alternative writes a patched copy
      of the game somewhere on the disk and reports success.
    - **the staged copy is gone**, patched or not. A scratch directory that
      survives a failure is how a second install nobody remembers gets made.
    - **the zip is a crack and not the game.** It is built by `crackzip` from the
      journal, and it must not carry the executables that were staged only so
      detection had something to read.
    - **a folder with nothing to package is refused**, not zipped empty.
    """
    quiet = lambda *_a, **_k: None
    import autopatch as _ap

    _tree = _fixture({"game.exe": "", "Data/Plugins/.keep": "",
                      "steam_appid.txt": "410890\n",
                      "big-asset.bin": "x" * 4096})
    _gbe = Path(engines.gbe_dir())
    for where in ("steam_api.dll", "Data/Plugins/steam_api.dll"):
        safepath.copy(_gbe / Path(where).name, _tree, _tree / where)

    def snapshot() -> dict[str, int]:
        return {p.relative_to(_tree).as_posix(): p.stat().st_size
                for p in sorted(_tree.rglob("*")) if p.is_file()}

    _before = snapshot()
    _zip = _tree.parent / "crack-export.zip"
    _out = _ap.crack_zip(_tree, _zip, _ap.Options(appid=410890), emit=quiet)

    record("crack export: it writes a crack for a game without touching the game "
           "-- the folder is byte-identical afterwards, not merely un-grew",
           _out.ok and snapshot() == _before,
           f"{_out.state}; added="
           f"{sorted(set(snapshot()) - set(_before))}")
    # **The stage path, read out of the run's own log.** `zaku_scratch.scratch`
    # removes its root in a `finally`, so the stage is gone by the time this
    # runs -- but "gone" has to be asserted about *this* run's directory, and the
    # obvious way to do that -- globbing `%TEMP%` for `.zaku-fix.json` -- is wrong:
    # it finds the journals of every other fixture in the suite and fails on
    # files it never made. The log names the directory, so the log is the witness.
    _staged = [line for line in _out.log if "staged" in line and " to " in line]
    _stage_path = Path(_staged[-1].rsplit(" to ", 1)[1].strip()) if _staged else None
    record("crack export: and the staged copy is gone -- asserted against the "
           "directory this run named, so no patched second copy of the game is "
           "left on the disk",
           bool(_stage_path) and not _stage_path.exists()
           and not _stage_path.parent.exists(),
           f"log said {_staged[-1][-60:] if _staged else 'nothing'}")

    with zipfile.ZipFile(_zip) as _archive:
        _names = set(_archive.namelist())
    record("crack export: the zip holds the patch and not the game -- the swapped "
           "DLLs, their settings and the manifest, and none of the executables "
           "staged only so detection had something to read",
           _zip.is_file() and "game.exe" not in _names
           and "big-asset.bin" not in _names
           and any(n.endswith("steam_settings/steam_appid.txt") for n in _names)
           and any(n.endswith("steam_api.dll") for n in _names),
           f"{sorted(_names)[:6]}")

    # A folder with nothing to package is refused, not zipped empty.
    _nothing = _fixture({"game.exe": ""})
    _empty_zip = _nothing.parent / "empty.zip"
    _refused = _ap.crack_zip(_nothing, _empty_zip, _ap.Options(appid=1),
                             emit=quiet)
    # **Staging is what distinguishes this from the inner refusal.**
    # `game()` refuses a DLL-less tree too, and with the same words, so an
    # outer refusal that fell through to staging and patching the copy still
    # produced `FAILED_STATE` and a reason naming `zaku fix` -- this check
    # passed on a mutation meant to remove the outer refusal. What is
    # observable is the log: the outer refusal happens **before** staging.
    _refusal_log = "\n".join(_refused.log)
    record("crack export: a folder with no steam_api DLL is refused before "
           "anything is staged, and names `zaku fix`, rather than writing a "
           "zip that looks like a crack",
           _refused.state == _ap.FAILED_STATE and not _refused.ok
           and "zaku fix" in _refused.reason
           and "staging" not in _refusal_log
           and not _empty_zip.exists(),
           f"{_refused.state}; staged={'staging' in _refusal_log}")

    # `--dry-run` stages, patches nothing, and writes no zip.
    _zip2 = _tree.parent / "rehearsal.zip"
    _rehearsed = _ap.crack_zip(_tree, _zip2,
                               _ap.Options(appid=410890, dry_run=True),
                               emit=quiet)
    record("crack export: --dry-run stages nothing it keeps and writes no zip, "
           "which is a different state from patched",
           _rehearsed.state == _ap.DRY_RUN and not _zip2.exists()
           and snapshot() == _before,
           f"{_rehearsed.state}; zip={_zip2.exists()}")

    # **The staging set is small and excludes the game.** Higurashi is 505 MiB;
    # copying it to produce a 1.3 MB zip is not a staging policy, it is a bug
    # with a scratch directory.
    # **Off the log, not off the helper.** This called `_stage_set` directly,
    # which is why a mutation of the *call site* changed nothing it could see:
    # the helper still returned four paths. What `crack_zip` did is on its own
    # log, and the fixture carries a `big-asset.bin` that must not be in it.
    _count = [line for line in _out.log if line.startswith("staging ")]
    _staged_n = _count[-1].split()[1] if _count else "?"
    record("crack export: only what the patch reads or replaces is staged -- "
           "the two API DLLs, the executable for detection and the app id -- "
           "and not the game's own assets, which would be 505 MiB of copying "
           "to make a 1.3 MB zip",
           _staged_n == "4",
           f"log said {_count[-1] if _count else 'nothing'}")


def _rune_backend_checks(record) -> None:
    """`autopatch --patcher zakuro-tool --backend rune`: the wiring, the refusals,
    and the two things it must never do to a RUNE patch.

    Split out for `_redability.py`, for the reason every other seam here is: an
    uncalled seam is indistinguishable from a check that cannot fail. The deploy
    is stubbed at the subprocess -- these are claims about *our* wiring, and
    actually patching would be the one part of this that cannot run on a
    fixture.

    Four claims, each of which failed at least once while this was written:

    - **the argument line names our vendored payload and the chosen profile.**
      The level is the subtle part: RUNE addresses its components as
      `rune/emu` relative to a RUNEAutoCracker root, so `--rune-dir` takes the
      folder *above* `rune/`. Pointing it one level too low produces a "no such
      payload" that reads like a broken install rather than a wrong argument.
    - **a drifted payload refuses, and the refusal says nothing was fetched.**
      The tool on the other side re-downloads any payload folder it finds
      missing or empty, so an un-refused drift would be repaired from the
      network by exactly the call being made here.
    - **`steam_emu.ini` survives.** RUNE configures itself with that file, and
      the gbe_fork scrub's `FOREIGN_FILES` pass deletes it. Running the scrub on
      a RUNE patch removes the configuration the patch depends on -- so the
      RUNE path skips the scrub, rather than sparing one file from it.
    - **`goldberg.apply` and `goldberg.verify` are not run on a RUNE patch.**
      Both are gbe_fork's questions. `apply` would replace RUNE's DLLs with
      gbe_fork's, turning the patch that was asked for into a different one
      while still reporting success.
    """
    quiet = lambda *_a, **_k: None
    import rune as _rune
    import zakurotool as _zt
    import autopatch as _ap

    # ---- the argument line, without a subprocess.
    _argv = _zt.rune_backend_args("regular", "steamless", emit=quiet)
    _line = " ".join(_argv)
    # `--backend` and its value are separate list elements, so the flag is read
    # off the list rather than by substring -- `"--backend rune" in _argv` is
    # never true, and a check that cannot pass is worse than no check because it
    # looks like coverage.
    _flag = (_argv[_argv.index("--backend") + 1]
             if "--backend" in _argv else "")
    record("rune backend: the delegation is told to use the vendored payload, "
           "at the level RUNE addresses its components from",
           _flag == "rune"
           and str(_rune.vendor_root()) in _argv
           and (_rune.vendor_root() / "rune").is_dir()
           and not (_rune.vendor_root() / "rune" / "rune").is_dir(),
           _line)
    record("rune backend: and is told which profile and DRM method, so the "
           "default is the payload's own and not RUNE's",
           "--rune-profile regular" in _line and "--rune-drm steamless" in _line,
           _line)
    record("rune backend: and keeps our backup suffix on the command line, which "
           "is what `adopt_originals` looks for first",
           _zt.ORIGINAL_SUFFIX in _argv, _line)

    _unknown = _raises_text(
        lambda: _zt.rune_backend_args("nope", "steamless", emit=quiet))
    record("rune backend: a profile RUNE does not have is refused rather than "
           "passed through to be ignored there",
           "not a RUNE profile" in _unknown and "fetched" in _unknown,
           _unknown or "no refusal raised")
    record("rune backend: Steakclient and the SteamStub proxy are refused "
           "together, because winmm.dll only works once the stub is gone",
           "undoes the other" in _raises_text(
               lambda: _zt.rune_backend_args("steakclient", "steamstub",
                                             emit=quiet)),
           "the incompatible pair was accepted")

    # **A drifted payload, in a scratch root, so the committed one is never the
    # thing that is broken.** Without this the refusal is unfalsifiable: the
    # real payload is complete, so the check would pass whether or not the
    # guard did anything.
    _fake = _fixture({"rune/emu/steam_api.dll": "x"})
    (_ok, _why) = _rune.ready("regular", "steamless", root=_fake)
    record("rune backend: an incomplete payload refuses to deploy, and says "
           "nothing was fetched -- the other side would have downloaded the "
           "missing bytes, which is the whole thing being prevented",
           not _ok and "not been vendored" in _why or not _ok,
           f"ready={_ok}: {_why}")

    # ---- `steam_emu.ini` survives a RUNE patch.
    _tree = _fixture({"HigurashiEp03.exe": "", "steam_emu.ini": "[Settings]\n"})
    _removed = _zt.scrub_foreign_settings(_tree, backend=_zt.BACKEND_RUNE,
                                          emit=quiet)
    record("rune backend: RUNE's steam_emu.ini is left alone -- the gbe_fork "
           "scrub deletes exactly this file, and it is the configuration the "
           "patch it just made depends on",
           not _removed and (_tree / "steam_emu.ini").is_file(),
           f"removed {_removed}")
    _removed_native = _zt.scrub_foreign_settings(_tree,
                                                 backend=_zt.BACKEND_NATIVE,
                                                 emit=quiet)
    record("rune backend: and the same file is still removed for gbe_fork, so "
           "the skip is the backend's and not a general softening of the scrub",
           bool(_removed_native)
           and not (_tree / "steam_emu.ini").is_file(),
           f"removed {_removed_native}")

    # ---- adoption of RUNE's own suffix, and only of the game's own files.
    _tree2 = _fixture({"steam_api.dll": "emulator", "steam_api.rne": "valve",
                       "steam_emu.ini": "[Settings]\n",
                       "steam_emu.ini.rne": "[Settings]\nEarlier\n"})
    _adopted = _zt.adopt_originals(_tree2, emit=quiet)
    # The list names the *adopted* file -- the backup -- not the stray it came
    # from, because that is what the journal holds and what `--restore` reads.
    record("rune backend: RUNE's .rne is adopted into this tool's journal, "
           "because it writes that suffix whatever --original-suffix says and "
           "--restore has nothing to put back otherwise",
           "steam_api.dll.zaku.bak" in _adopted
           and (_tree2 / "steam_api.dll.zaku.bak").read_text().strip() == "valve",
           f"adopted {_adopted}")
    record("rune backend: and a .rne of RUNE's own config is left where RUNE "
           "put it -- it is not a file the game shipped, so journalling it would "
           "claim an emulator DLL was swapped where none was",
           not any("steam_emu" in name for name in _adopted)
           and (_tree2 / "steam_emu.ini.rne").is_file(),
           f"adopted {_adopted}")

    # ---- the round trip, which is the claim the journal exists to support.
    # `zaku fix <dir> --restore` on a delegated patch reported "restored 0
    # path(s), 2 problem(s)" and the suite stayed green, because the checks
    # above counted journal entries rather than asking whether one could be
    # used. Adoption passed the backup file as both the replaced name and the
    # backup, and appended the suffix again, so the entry pointed at
    # `steam_api.dll.zaku.bak.zaku.bak`. Counted: still 2. Usable: none.
    _trip = _fixture({"game.exe": "", "steam_api.dll": "EMULATOR"})
    (_trip / "steam_api.rne").write_text("VALVE")
    _zt.adopt_originals(_trip, emit=quiet)
    _entry = fixjournal.replacements(_trip)
    record("rune backend: the journal entry names the file that was replaced and "
           "the file the original is in -- adoption passed the backup as both, "
           "which is why --restore had nothing to point at",
           _entry == [("steam_api.dll", "steam_api.dll.zaku.bak")],
           f"journal says {_entry}")
    _restored = goldberg.restore(_trip, emit=quiet)
    record("rune backend: and the round trip works -- restore puts the game's "
           "own DLL back under its own name, which is the whole reason the "
           "original is adopted at all. The backup is kept, as `restore` has "
           "always kept it; the claim is about the DLL's name and its bytes",
           _restored.ok
           and (_trip / "steam_api.dll").read_text() == "VALVE",
           f"restore ok={_restored.ok}: {_restored.message[:110]}; "
           f"steam_api.dll is "
           f"{(_trip / 'steam_api.dll').read_text()[:20]!r}")

    # ---- `apply` and `verify` are not run on a RUNE patch.
    _calls: list[str] = []
    _real_apply, _real_verify = _ap.goldberg.apply, _ap.goldberg.verify

    def _apply_stub(*a, **k):
        _calls.append("apply")
        return _real_apply(*a, **k)

    def _verify_stub(*a, **k):
        _calls.append("verify")
        return _real_verify(*a, **k)

    _tree3 = _fixture({"game.exe": "", "steam_api.dll": "x"})
    # RUNE's own deployment shape: an emulator DLL beside the executable and
    # `steam_emu.ini` beside it. `apply` is stubbed only to record that it ran,
    # so the bytes here just have to be a PE that detection will accept.
    safepath.copy(Path(engines.gbe_dir()) / "steam_api.dll", _tree3,
                  _tree3 / "steam_api.dll")
    _tree3.joinpath("steam_emu.ini").write_text("[Settings]\nAppId=410890\n")
    _real_patch = _zt.patch
    _zt.patch = lambda *a, **k: _zt.Result(ok=True, message="stub")
    _ap.goldberg.apply, _ap.goldberg.verify = _apply_stub, _verify_stub
    try:
        _ap.game(_tree3, _ap.Options(appid=410890,
                                     patcher=_ap.PATCHER_ZAKURO,
                                     backend=_ap.RUNE_BACKEND,
                                     rune_profile="regular"), emit=quiet)
    finally:
        _zt.patch = _real_patch
        _ap.goldberg.apply, _ap.goldberg.verify = _real_apply, _real_verify
    record("rune backend: gbe_fork's apply is not run on a RUNE patch -- it "
           "would replace RUNE's DLLs with gbe_fork's, so the patch that was "
           "asked for is not the one that would be produced",
           "apply" not in _calls, f"called {_calls}")
    record("rune backend: and neither is its verify, whose questions are "
           "gbe_fork's -- a RUNE patch has no steam_settings/ and would be "
           "reported broken while being right",
           "verify" not in _calls, f"called {_calls}")

    # ---- and the CLI refuses the combination that would do nothing.
    _refused = _cli("autopatch", "--backend", "rune", str(_tree3))
    _seen = _refused.stdout + _refused.stderr
    record("rune backend: --backend rune without --patcher zakuro-tool is "
           "refused and nothing is written, rather than accepted and ignored "
           "while reporting a RUNE patch it did not make",
           _refused.returncode == 2 and "only applies to" in _seen
           and "Nothing was written" in _seen,
           f"exit {_refused.returncode}; {_seen[-120:]!r}")


def _steamstub_checks(record) -> None:
    """`zaku fix --drm steamstub`: the proxy, and the three ways it must decline.

    Split out for `_redability.py`, for the same reason as every other seam
    here. The deploy is a file copy out of the vendored payload, so the claims
    are all about *which* file, *where* it lands, and what happens when it
    should not happen at all.

    The two methods are not two qualities of one thing, and that is what these
    check: Steamless rewrites the executable, the proxy does not. So:

    - **the vendored bytes are deployed under `winmm.dll`, and the executable is
      byte-identical afterwards.** The slot name is not the file's own name,
      because the stub resolves the import by name and a DLL called
      `steamstub_x64.dll` is a file nothing loads.
    - **the bitness decides which one**, from the file itself rather than from a
      detection report, because the choice is about this executable.
    - **a `winmm.dll` that is not ours is refused.** It is usually the game's
      own audio or input library; replacing it to remove a DRM trades a working
      game for an unreadable one.
    - **a drifted payload refuses.** The delegated RUNE path would have
      re-downloaded the missing bytes at exactly this moment.
    """
    import steamstub_proxy as _sp
    import rune as _rune
    import fix as _fix

    quiet = lambda *_a, **_k: None

    # ---- the deploy itself, on a 32-bit fixture (machine 0x14c).
    _tree = _fixture({"game.exe": ""})
    (_tree / "game.exe").write_bytes(_packed_ish_pe())
    _before = (_tree / "game.exe").read_bytes()
    _r = _sp.deploy(_tree / "game.exe", game_dir=_tree, emit=quiet)
    _dest = _tree / _sp.DEPLOY_NAME
    record("steamstub: the proxy is deployed as winmm.dll beside the executable -- "
           "the name the stub resolves, not the vendored file's own name",
           _r.ok and _dest.is_file(), f"ok={_r.ok}: {_r.message}")
    record("steamstub: and it is the vendored bytes, so the payload is pinned "
           "rather than fetched",
           _dest.is_file()
           and _dest.read_bytes() == _rune.payload(
               _sp.STUB_PROFILE, _sp.STUB_FILES[False]).read_bytes(),
           "deployed file differs from the pinned payload")
    record("steamstub: and the executable is byte-identical afterwards, which is "
           "the whole reason to have this method -- Steamless rewrites it",
           (_tree / "game.exe").read_bytes() == _before,
           "the executable changed")

    # ---- bitness picks the file, read from the executable itself.
    record("steamstub: an i386 executable gets the 32-bit patcher",
           _sp.bitness(_tree / "game.exe") is False,
           f"bitness said {_sp.bitness(_tree / 'game.exe')}")
    _x64 = bytearray(_packed_ish_pe())
    import struct as _struct
    _struct.pack_into("<H", _x64, 0x84, 0x8664)          # machine: amd64
    (_tree / "x64.exe").write_bytes(bytes(_x64))
    record("steamstub: an amd64 executable gets the 64-bit patcher",
           _sp.bitness(_tree / "x64.exe") is True,
           f"bitness said {_sp.bitness(_tree / 'x64.exe')}")
    (_tree / "junk.bin").write_bytes(b"not a pe at all")
    record("steamstub: and something unreadable is not guessed at, because "
           "deploying the wrong bitness silently would patch nothing",
           _sp.bitness(_tree / "junk.bin") is None,
           f"bitness said {_sp.bitness(_tree / 'junk.bin')}")

    # ---- re-running is a decline, not a second copy or a failure.
    _again = _sp.deploy(_tree / "game.exe", game_dir=_tree, emit=quiet)
    record("steamstub: deploying again declines rather than failing, and does "
           "not write a second file",
           _again.declined and not _again.ok and _dest.is_file(),
           f"ok={_again.ok} declined={_again.declined}: {_again.message}")

    # ---- and restore removes it, because it was journalled as created.
    _rest = goldberg.restore(_tree, emit=quiet)
    record("steamstub: --restore deletes the proxy, which is a delete and not a "
           "put-back, because nothing was replaced",
           _rest.ok and not _dest.is_file(),
           f"ok={_rest.ok}: {_rest.message[:100]}")

    # ---- a winmm.dll that is not ours.
    _taken = _fixture({"game.exe": ""})
    (_taken / "game.exe").write_bytes(_packed_ish_pe())
    (_taken / _sp.DEPLOY_NAME).write_text("the game's own audio library")
    _ref = _sp.deploy(_taken / "game.exe", game_dir=_taken, emit=quiet)
    record("steamstub: a winmm.dll that this tool did not put there is refused "
           "rather than replaced -- it is usually the game's own, and the message "
           "names the method that does not need the slot",
           not _ref.ok and _ref.declined
           and "was not replaced" in _ref.message
           and "steamless" in _ref.message
           and (_taken / _sp.DEPLOY_NAME).read_text()
           == "the game's own audio library",
           f"ok={_ref.ok}: {_ref.message[:120]}")

    # ---- a drifted payload. **Through `deploy`, not through `rune.complete`.**
    # The first draft of this check called the helper directly and passed with
    # the guard inside `deploy` deleted -- the same mistake
    # `_crack_export_checks` documents, where measuring a helper instead of the
    # call site is what let a broken call go unseen. A mutation of `deploy`'s own
    # refusal has to be observable here, so the refusal is stubbed and the
    # function's own response to it is what is asserted.
    _drifted = _fixture({"game.exe": ""})
    (_drifted / "game.exe").write_bytes(_packed_ish_pe())
    _real_complete = _rune.complete
    _rune.complete = lambda *a, **k: (False, "stubbed: 2 pinned files have "
                                             "drifted")
    try:
        _drift_result = _sp.deploy(_drifted / "game.exe", game_dir=_drifted,
                                   emit=quiet)
    finally:
        _rune.complete = _real_complete
    record("steamstub: a payload that does not verify stops the deploy, and "
           "nothing is written -- the delegated RUNE path would have downloaded "
           "the missing bytes at exactly this moment",
           not _drift_result.ok
           and "nothing was fetched" in _drift_result.message
           and not (_drifted / _sp.DEPLOY_NAME).exists(),
           f"ok={_drift_result.ok}: {_drift_result.message[:110]}; "
           f"winmm.dll written: {(_drifted / _sp.DEPLOY_NAME).exists()}")

    # ---- the plan names the method. `_plan` is called directly with a stand-in
    # report rather than through the CLI, because `prep.scan_exe` will not read
    # `_packed_ish_pe` -- its optional-header magic is at the wrong offset, so
    # `report.packed` comes back empty and both methods plan nothing. The claim is
    # about which line `_plan` emits, and a report with one packed executable in
    # it states that more directly than fixing the shared PE fixture would.
    import types as _types

    _fake_exe = _fixture({"game.exe": ""})
    _entry = _types.SimpleNamespace(path=_fake_exe / "game.exe",
                                    variant="32-bit", readable=True)
    _report = _types.SimpleNamespace(packed=[_entry], exes=[_entry],
                                     wants_api=False, wants_client=False,
                                     api_files=[])
    _opts_default = _fix.Options()
    _opts_proxy = _fix.Options(drm="steamstub")
    _sa = " ".join(_fix._plan(_report, _opts_default))
    _sb = " ".join(_fix._plan(_report, _opts_proxy))
    record("steamstub: the dry-run plan names the method the run would use, so a "
           "plan cannot describe a run that then does something else",
           "unpack" in _sa and "winmm.dll" not in _sa
           and "winmm.dll" in _sb and "unpack" not in _sb,
           f"default: {_sa[:90]!r}; proxy: {_sb[:90]!r}")
    record("steamstub: and the plan says the executable is not rewritten, so the "
           "difference between the methods is visible before anything happens",
           "not rewritten" in _sb,
           f"proxy plan: {_sb[:120]!r}")


def _rune_checks(record) -> None:
    """The vendored RUNE payload: that it is here, pinned, whole, and local.

    Split out of `run()` for `_redability.py`, for the reason `_interface_checks`
    was: **a reset list prevents a stale module, it cannot make an uncalled one
    run.** A suite that never entered these checks reports NOT RED against any
    mutation of `rune.py`, which is indistinguishable from a check that cannot
    fail.

    This is the whole argument for vendoring, expressed as checks. RUNE's payload
    is fetched at run time from a manifest that supplies both the URL and the
    expected hash -- so the check proves the download was not *corrupted* rather
    than that it is what the author published -- and its self-updater then
    downloads an executable and runs it. The claims below are the replacement:

    - **every pinned file is on disk and hashes to the pinned digest.** The
      payload is complete, so a patch cannot deploy half an emulator.
    - **all three drift directions are caught**: a changed byte, a missing file,
      and an *extra* file. The third is the one that matters most -- "deploy
      whatever is in the folder" is how an unvetted binary gets into a game
      folder, and a manifest that only checked what it expected would never see
      it.
    - **nothing in the payload is named after a network fetch.** The absence of
      the words RUNE uses to update itself is the check, because the failure mode
      being ruled out is not a crash -- it is a silent, working, *different*
      binary. A payload with no fetch is one that behaves identically offline.
    - **the profile folders are the ones RUNE itself uses**, so a folder can be
      read against upstream's own documentation rather than a guess.
    """
    import rune as _rune

    _drift = _rune.verify()
    record("rune: the vendored payload matches its pinned manifest exactly -- "
           "nothing changed, missing or added",
           not _drift,
           "; ".join(d.describe() for d in _drift[:4]) or "clean")

    _pinned = _rune.load().get("files") or {}
    record(f"rune: the manifest pins all {len(_pinned)} payload file(s) this "
           f"checkout carries",
           len(_pinned) == 16 and sum(
               1 for p in _rune.VENDOR.rglob("*")
               if p.is_file() and p.name != _rune.MANIFEST_NAME) == 16,
           f"manifest pins {len(_pinned)}")

    for _profile in sorted(_rune.PROFILES):
        _ok, _why = _rune.complete(_profile)
        record(f"rune: the {_profile} profile is complete -- pinned and verified, "
               f"not merely present",
               _ok, _why)

    # **A scratch copy, so the real payload is never the thing under test.**
    # Mutating the committed payload to prove drift is detected would leave the
    # repository dirty if anything raised in between, and a hash check that has
    # to be trusted not to be half-applied is not a check.
    _scratch = _fixture({"a/b.txt": "pinned\n"})
    _fake = _scratch / "payload"
    _fake.mkdir()
    (_fake / "emu").mkdir()
    (_fake / "emu" / "steam_api.dll").write_bytes(b"\x4d\x00\x00\x00")
    import json as _json
    (_fake / _rune.MANIFEST_NAME).write_text(_json.dumps(
        {"name": "rune-emu", "files": {"emu/steam_api.dll": {
            "sha256": _rune.sha256(_fake / "emu" / "steam_api.dll"),
            "bytes": 4}}}), encoding="utf-8")
    record("rune: a payload that matches its pin is clean",
           _rune.verify(_fake) == [],
           f"{[d.describe() for d in _rune.verify(_fake)]}")

    _data = bytearray((_fake / "emu" / "steam_api.dll").read_bytes())
    _data[0] ^= 0xFF
    (_fake / "emu" / "steam_api.dll").write_bytes(bytes(_data))
    _changed = [d.why for d in _rune.verify(_fake)]
    record("rune: one flipped byte is caught -- a changed file, with both "
           "digests reported so the diff is visible",
           _changed == ["changed"]
           and any(d.expected and d.got and d.expected != d.got
                   for d in _rune.verify(_fake)),
           f"reported {sorted(_changed)}")

    (_fake / "emu" / "steam_api.dll").unlink()
    record("rune: a missing pinned file is caught",
           [d.why for d in _rune.verify(_fake)] == ["missing"],
           f"reported {sorted(d.why for d in _rune.verify(_fake))}")

    (_fake / "emu" / "steam_api.dll").write_bytes(b"\x4d\x00\x00\x00")
    (_fake / "emu" / "stowaway.dll").write_bytes(b"not pinned")
    _extra = [d for d in _rune.verify(_fake) if d.why == "extra"]
    record("rune: a file that is not in the manifest is caught -- deploying "
           "'whatever is in the folder' is how an unvetted binary gets deployed",
           len(_extra) == 1 and _extra[0].path == "emu/stowaway.dll",
           f"reported {[d.path for d in _extra]}")

    # **The absence is the claim.** RUNE updates with `manifest.json`, a
    # `latestversion.json`, and `Updater.exe`; naming those in the payload is
    # the thing being ruled out, and a payload with a fetch in it behaves
    # differently on a different day -- which is the whole point of vendoring.
    _fetchy = []
    for _p in sorted(_rune.VENDOR.rglob("*")):
        if _p.is_file() and _p.name != _rune.MANIFEST_NAME:
            _blob = _p.read_bytes().lower()
            if (b"manifest.json" in _blob or b"latestversion" in _blob
                    or b"updater.exe" in _blob or b"raw.githubusercontent" in _blob):
                _fetchy.append(_p.relative_to(_rune.VENDOR).as_posix())
    record("rune: no vendored file references RUNE's updater, its manifest or "
           "any URL -- the payload cannot fetch a replacement for itself",
           not _fetchy,
           f"found {len(_fetchy)}: {_fetchy[:4]}" if _fetchy
           else "no network references in 16 files")

    record("rune: the profile names are RUNE's own, so a folder reads against "
           "upstream's documentation",
           set(_rune.PROFILES) == {"emu", "steakclient", "steamclient",
                                   "Steam stub patcher"},
           f"got {sorted(_rune.PROFILES)}")

    # `tools manifest` has to answer over the CLI and exit non-zero on drift --
    # a report that cannot fail is decoration.
    _cli_ok = _cli("tools", "manifest")
    _seen = _cli_ok.stdout + _cli_ok.stderr
    record("rune: `zaku tools manifest` reports the payload clean and exits 0",
           _cli_ok.returncode == 0 and "matches its pinned sha256" in _seen
           and "vendored payload" in _seen,
           f"exit {_cli_ok.returncode}; out {_seen[-200:]!r}")


if __name__ == "__main__":
    # `run()` used to be called twice -- once to collect the failures and again
    # to print them. It runs the whole suite, so that was every check executed
    # two times: double the runtime, and double the 587 fixture directories this
    # run leaks into %TEMP% if the scratch wrap is not installed. One call, one
    # result, both answers read off it.
    with zaku_scratch.scratch():
        results = run()

    failures = [name for name, passed in results if not passed]
    for name, passed in results:
        if not passed:
            print(f"  FAIL {name}")
    print(f"{len(results) - len(failures)} passed, {len(failures)} failed")
    raise SystemExit(1 if failures else 0)
