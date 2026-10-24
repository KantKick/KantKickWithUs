"""Checks for `prep.py`: does this folder need Steamless, and does it need an
API emulator.

Mostly this module builds **synthetic PEs**. That is not a shortcut around testing
the real thing -- it is the only way to reach the positive path offline, because
a positive means "this file is SteamStub-packed" and the only SteamStub-packed
executables anyone has are the games themselves. Hand-assembling the bytes lets
every branch be reached on demand, including the ones that matter most and are
impossible to arrange by accident:

* a real header magic, which must be detected;
* a *near* miss -- the v3.x prologue present but the magic wrong -- which must
  **not** be reported as SteamStub;
* a directory entry that is a SteamStub and one that is not, so a folder verdict
  is not decided by one file.

The real binaries are used too, guarded by `is_file()`, because a detector that
has only ever seen fixtures has not been tested. The two on this machine between
them are the whole case: `BGI.exe` is SteamStub 3.1, and `ADatewithDeath.exe` is
not protected and does not import the Steamworks API at all.

Run standalone with `python prep_check.py`.
"""

from __future__ import annotations

import struct
import sys
from pathlib import Path

import prep
import zaku_scratch

CHECKS: list[tuple[str, bool]] = []

MACHINE = {"x86": 0x014C, "x64": 0x8664}
OPT_SIZE = 0xE0

# The v3.x prologue, byte for byte, as it appears in Steamless' tables.
V3_SIGNATURE = ("E8 00 00 00 00 50 53 51 52 56 57 55 8B 44 24 1C 2D 05 "
                "00 00 00 8B CC 83 E4 F0 51 51 51 50")
V1_SIGNATURE = "60 81 EC 00 10 00 00 BE ?? ?? ?? ?? B9 6A"


def _record(name: str, passed: bool, detail: str = "") -> None:
    CHECKS.append((name if not detail else f"{name} [{detail}]", bool(passed)))


def hexbytes(text: str) -> bytes:
    """Pattern text to concrete bytes, with `??` planted as 0x00.

    A fixture has to contain real bytes, and a wildcard in the table has to be
    *something* when we plant it. 0x00 is fine: the matcher treats it as a
    wildcard on the way in and as a literal on the way out, so a pattern still
    matches its own fixture and a fixture still fails a pattern that should not
    match it.
    """
    return bytes(0 if tok in ("??", "?") else int(tok, 16) for tok in text.split())


def encode_stub_header(plain: bytes) -> bytes:
    """Apply SteamStub's chaining XOR, the inverse of `prep.steam_xor`.

    Decode reads a word, writes `word ^ key`, and makes the key the word it just
    read. So encoding is: `cipher = plain ^ key`, then the key becomes `cipher`.
    Written out separately rather than reusing the decoder because the decoder is
    not self-inverse -- feeding it twice would "work" and prove nothing.
    """
    out = bytearray(plain)
    (key,) = struct.unpack_from("<I", out, 0)
    for at in range(4, len(out) - 3, 4):
        (value,) = struct.unpack_from("<I", out, at)
        key = value ^ key
        struct.pack_into("<I", out, at, key)
    return bytes(out)


def build_pe(*, arch: str = "x86", sections: list[tuple[str, bytes]] | None = None,
             entry_rva: int = 0, imports: list[str] | None = None) -> bytes:
    """A minimal but *structurally real* PE: headers, a section table, sections.

    Enough that `prep.PeFile` parses it the way it parses a game -- same DOS
    stub, same COFF and optional headers, same 40-byte section records. The
    import table lives in its own `.idata` section laid out after the payload, so
    the name RVAs are derived from the real file layout. Deriving them from
    unpadded payload lengths instead, which is what this did first, puts the
    directory one 0x200-byte page off and the API check then reads nothing --
    a fixture that silently tests nothing.
    """
    sections = list(sections or [(".bind", b"\0" * 0x2000)])
    if imports:
        sections = sections + [(".idata", b"")]  # filled once the layout is known

    e_lfanew = 0x80
    coff = e_lfanew + 4
    opt = coff + 20
    table = opt + OPT_SIZE
    raw_start = 0x200
    align = 0x200

    # Lay the sections out: file offset, RVA and padded size for each.
    layout: list[tuple[str, bytes, int, int, int]] = []  # name, data, vaddr, rawoff, rawsize
    vaddr = 0x1000
    rawoff = raw_start
    for name, payload in sections:
        padded = (-len(payload)) % align
        layout.append((name, payload, vaddr, rawoff, len(payload) + padded))
        vaddr += (len(payload) + padded)
        rawoff += len(payload) + padded

    idata_index = len(layout) - 1 if imports else -1
    if imports:
        idata_rva = layout[idata_index][2]
        names = b"".join(n.encode("latin-1") + b"\x00" for n in imports)
        pad = (-len(names)) % 0x200
        descriptors = bytearray(20 * (len(imports) + 1))
        name_base = idata_rva + 20 * (len(imports) + 1)
        for i, n in enumerate(imports):
            struct.pack_into("<I", descriptors, i * 20 + 12,
                             name_base + sum(len(x) + 1 for x in imports[:i]))
        payload = bytes(descriptors) + names + b"\0" * pad
        name, _old, iv, io, isz = layout[idata_index]
        layout[idata_index] = (name, payload, iv, io,
                               len(payload) + ((-len(payload)) % align))

    blob = bytearray(rawoff + layout[-1][4])
    blob[0:2] = b"MZ"
    struct.pack_into("<I", blob, 0x3C, e_lfanew)
    blob[e_lfanew:e_lfanew + 4] = b"PE\0\0"

    is64 = arch == "x64"
    struct.pack_into("<HHIIIHH", blob, coff,
                     MACHINE[arch], len(layout), 0x12345678, 0, 0, OPT_SIZE, 0x0102)
    struct.pack_into("<H", blob, opt, 0x20B if is64 else 0x10B)
    struct.pack_into("<I", blob, opt + 16, entry_rva)      # AddressOfEntryPoint
    struct.pack_into("<I", blob, opt + 28, 0x00400000)     # ImageBase
    struct.pack_into("<I", blob, opt + 32, 0x1000)         # SectionAlignment
    struct.pack_into("<I", blob, opt + 36, align)          # FileAlignment
    struct.pack_into("<I", blob, opt + 60, raw_start)      # SizeOfHeaders
    dirs = opt + (112 if is64 else 96)
    if imports:
        struct.pack_into("<II", blob, dirs + 8,
                         layout[idata_index][2], 20 * (len(imports) + 1))

    for i, (name, payload, va, ro, rsz) in enumerate(layout):
        rec = table + i * 40
        blob[rec:rec + 8] = name.encode("latin-1").ljust(8, b"\x00")[:8]
        struct.pack_into("<IIII", blob, rec + 8, len(payload), va, rsz, ro)
        blob[ro:ro + len(payload)] = payload
    return bytes(blob)


def stub_pe(*, magic: int = 0xC0DEC0DF, arch: str = "x86",
            signature: str = V3_SIGNATURE, header_size: int = 0xF0,
            bind_offset: int = 0x310, imports: list[str] | None = None) -> bytes:
    """A PE carrying a SteamStub header, or looking exactly like one.

    The header goes where Steamless looks for it -- immediately before the entry
    point -- and the entry point is inside `.bind`, because that is what a wrapped
    binary looks like. `magic=0` corrupts only the magic, which is how the
    lookalike case is built: same prologue, same structure, no DRM.

    `imports` is here because a real SteamStub binary has an import table too --
    it resolves its API at runtime through `GetProcAddress`, but it still links
    kernel32 -- and because "packed *and* imports steamclient" is a combination
    that has to be expressible to test the verdict that names it.
    """
    entry_at = header_size + 0x400
    bind = bytearray(0x4000)
    if signature:
        planted = hexbytes(signature)
        bind[bind_offset:bind_offset + len(planted)] = planted

    plain = bytearray(header_size)
    struct.pack_into("<I", plain, 0, 0x2061763F)          # XorKey
    struct.pack_into("<I", plain, 4, magic or 0xDEADBEEF)  # Signature
    struct.pack_into("<I", plain, 8, 0x00400000)           # ImageBase (low)
    struct.pack_into("<I", plain, 16, 0x1000 + entry_at)  # AddressOfEntryPoint
    struct.pack_into("<I", plain, 28, bind_offset)        # bind code offset
    encoded = encode_stub_header(bytes(plain))
    bind[entry_at - header_size:entry_at] = encoded
    return build_pe(arch=arch, sections=[(".bind", bytes(bind))],
                    entry_rva=0x1000 + entry_at, imports=imports)


def _exe(tmp: Path, name: str, data: bytes) -> Path:
    path = tmp / name
    path.write_bytes(data)
    return path


# The game these checks were written against, and the committed executable that
# stands in for it on a host where it is not installed.
REAL_GAME = Path(r"C:\Games\A Date with Death\ADatewithDeath.exe")
STAND_IN = Path(__file__).resolve().parent / "vendor" / "gbe_fork" / "steamclient_loader_x86.exe"


def clean_executable() -> tuple[Path, str]:
    """A real executable that imports neither Steamworks API, and where it is from.

    `ADatewithDeath.exe` is the better fixture and stays the first choice: it is
    a **game**, and "this title needs nothing" is the claim. But it lives on one
    machine, and where it is absent the check used to be **skipped** -- the quiet
    version of the failure `PROJECT.md` rule 1 is about, a check that appears
    nowhere in the log and reads as one that passed.

    So the installed game is preferred and a committed binary stands in:
    gbe_fork's `steamclient_loader_x86.exe`, a real third-party build that is in
    the checkout on every host, imports `user32`/`kernel32`/`advapi32` and
    neither `winmm` nor `version`, and needs nothing done to it.

    **It is not this repository's own bytes**, which is the property that makes a
    negative worth having: a fixture written by the same reader only proves the
    reader agrees with itself, and that is exactly what a synthetic "clean game"
    would be. It is also not a game, so the check's name says *executable*; the
    installed game is what the comment above each use names as the stronger case.
    """
    if REAL_GAME.is_file():
        return REAL_GAME, "the installed game"
    return STAND_IN, "the committed gbe_fork loader"


def run(tmp: Path | None = None) -> list[tuple[str, bool]]:
    """Every check. Returns `(name, passed)`."""
    del CHECKS[:]
    import tempfile

    root = Path(tempfile.mkdtemp(prefix="prep-check-")) if tmp is None else tmp

    # --- pattern matching
    _record("pattern: exact bytes are found",
            prep.find_pattern(b"\xaa\xbb\xcc", "BB CC") == 1)
    _record("pattern: ?? matches any byte",
            prep.find_pattern(b"\x01\x02\x03\x04\x05", "01 ?? 03 ?? 05") == 0)
    _record("pattern: a near miss is not a match",
            prep.find_pattern(b"\x01\x02\x03\x04\x05", "01 ?? 04 ?? 05") == -1)
    _record("pattern: nothing found is -1, not an exception",
            prep.find_pattern(b"\x01\x02", "FF EE") == -1)
    _record("pattern: a pattern longer than the data is -1",
            prep.find_pattern(b"\x01", "01 02 03 04") == -1)

    # --- steam_xor, against a hand-computed chain
    # key = w0; out[1] = w1 ^ w0; key = w1; out[2] = w2 ^ w1
    chain = struct.pack("<III", 0x11111111, 0x22222222, 0x33333333)
    got = struct.unpack("<III", prep.steam_xor(chain))
    _record("steam_xor: the key is the previous *ciphertext* word",
            got == (0x11111111, 0x22222222 ^ 0x11111111, 0x33333333 ^ 0x22222222),
            str([hex(v) for v in got]))
    _record("steam_xor: round-trips through the inverse",
            prep.steam_xor(encode_stub_header(chain)) == chain)
    _record("steam_xor: the base key word is left alone",
            struct.unpack_from("<I", prep.steam_xor(chain), 0)[0] == 0x11111111)

    # --- the table, against what upstream actually contains
    sigs = {v.signature for v in prep.STUB_VARIANTS}
    _record("table: the v3.x prologue is transcribed exactly",
            V3_SIGNATURE in sigs, V3_SIGNATURE)
    _record("table: the v1.0 prologue is transcribed exactly",
            V1_SIGNATURE in sigs, V1_SIGNATURE)
    _record("table: v2.0 is present",
            "53 51 52 56 57 55 8B EC 81 EC 00 10 00 00 BE" in sigs)
    _record("table: v2.1 is present",
            "53 51 52 56 57 55 8B EC 81 EC 00 10 00 00 C7" in sigs)
    _record("table: the x64 signature is present",
            "E8 00 00 00 00 50 53 51 52 56 57 55 41 50" in sigs)
    _record("table: 3.0 and 3.1 are told apart by size, not by pattern",
            {s for v in prep.STUB_VARIANTS for s in v.sizes} >= {0xB0, 0xD0, 0xF0})
    _record("table: the magic names both v3 generations",
            prep.STUB_MAGIC == {0xC0DEC0DE: "3.0", 0xC0DEC0DF: "3.1"})

    # --- the positive path: a real header
    packed = prep.scan_exe(_exe(root, "packed.exe", stub_pe()))
    _record("detect: a valid 3.1 header is SteamStub 3.1",
            packed.variant == "3.1", packed.variant)
    _record("detect: and the reason cites the magic",
            "0xC0DEC0DF" in packed.variant_why, packed.variant_why)
    _record("detect: a packed binary needs Steamless", packed.needs_steamless)
    _record("detect: and reports no API import, because none was built",
            not packed.needs_api_emulator)

    older = prep.scan_exe(_exe(root, "packed30.exe", stub_pe(magic=0xC0DEC0DE,
                                                             header_size=0xB0)))
    _record("detect: a 0xC0DEC0DE header is generation 3.0",
            older.variant == "3.0", older.variant)
    _record("detect: and it is found at the 0xB0 header size",
            "176" in older.variant_why, older.variant_why)

    # --- the near miss, which is the case that matters
    fake = prep.scan_exe(_exe(root, "lookalike.exe", stub_pe(magic=0)))
    _record("detect: the v3 prologue alone is NOT SteamStub",
            not fake.needs_steamless, fake.variant)
    _record("detect: a lookalike is reported as a lookalike",
            "lookalike" in fake.note, fake.note)
    _record("detect: and it never reads as clean",
            fake.needs_nothing and fake.note != "")

    # --- v1.0: signature only, explicitly a candidate
    v1 = prep.scan_exe(_exe(root, "v1.exe", stub_pe(
        signature=V1_SIGNATURE, magic=0, header_size=0x100)))
    _record("detect: a v1.0 prologue is a candidate, not a claim",
            v1.needs_steamless and "unconfirmed" in v1.variant, v1.variant)

    # --- the API import path
    api_pe = build_pe(sections=[(".text", b"\0" * 0x4000)],
                      imports=["steam_api64.dll", "kernel32.dll"])
    api = prep.scan_exe(_exe(root, "api.exe", api_pe))
    _record("detect: importing steam_api64.dll needs an emulator",
            api.needs_api_emulator and api.api_dlls == ["steam_api64.dll"],
            str(api.api_dlls))
    _record("detect: and does not imply SteamStub",
            not api.needs_steamless)
    clean_pe = build_pe(sections=[(".text", b"\0" * 0x4000)],
                        imports=["kernel32.dll", "user32.dll"])
    clean = prep.scan_exe(_exe(root, "clean.exe", clean_pe))
    _record("detect: an ordinary binary needs nothing",
            clean.needs_nothing, clean.describe())

    # --- the steamclient import path
    #
    # The regression this pins: `needs_nothing` ignored `steamclient` entirely,
    # so a game that links it was reported as needing nothing -- a wrong answer,
    # stated confidently, about a game that will not start.
    client_pe = build_pe(sections=[(".text", b"\0" * 0x4000)],
                         imports=["steamclient64.dll", "kernel32.dll"])
    client = prep.scan_exe(_exe(root, "client.exe", client_pe))
    _record("detect: importing steamclient64.dll needs an emulator",
            client.needs_client_emulator
            and client.client_dlls == ["steamclient64.dll"],
            str(client.client_dlls))
    _record("detect: and it is NOT reported as needing nothing",
            not client.needs_nothing, client.describe())
    _record("detect: and it does not imply the steam_api path",
            not client.needs_api_emulator)
    _record("detect: the report names the DLL it found",
            "steamclient64.dll" in client.describe(), client.describe())

    both_kinds = build_pe(sections=[(".text", b"\0" * 0x4000)],
                          imports=["steam_api.dll", "steamclient.dll"])
    mixed = prep.scan_exe(_exe(root, "mixed.exe", both_kinds))
    _record("detect: a binary importing both families needs both",
            mixed.needs_api_emulator and mixed.needs_client_emulator
            and not mixed.needs_nothing, mixed.describe())

    # The three verdicts have to be distinguishable, or "which fix does this
    # game need" cannot be read off the output.
    vf = root / "verdicts"
    vf.mkdir(exist_ok=True)
    (vf / "api.exe").write_bytes(api_pe)
    (vf / "client.exe").write_bytes(client_pe)
    (vf / "clean.exe").write_bytes(clean_pe)
    _record("verdict: steam_api alone reads as an api emulator",
            prep.scan(vf / "api.exe").verdict == "an api emulator")
    _record("verdict: steamclient alone reads as a steamclient emulator",
            prep.scan(vf / "client.exe").verdict == "a steamclient emulator",
            prep.scan(vf / "client.exe").verdict)
    _record("verdict: a clean binary still reads as nothing",
            prep.scan(vf / "clean.exe").verdict == "nothing")
    (vf / "packed.exe").write_bytes(stub_pe(imports=["steamclient64.dll"]))
    _record("verdict: packed plus steamclient is reported as both",
            prep.scan(vf / "packed.exe").verdict
            == "steamless and a steamclient emulator",
            prep.scan(vf / "packed.exe").verdict)
    (vf / "packed_api.exe").write_bytes(stub_pe(imports=["steam_api.dll"]))
    _record("verdict: packed plus steam_api keeps its existing wording",
            prep.scan(vf / "packed_api.exe").verdict
            == "steamless and an api emulator",
            prep.scan(vf / "packed_api.exe").verdict)

    # --- rubbish in, answer out, never an exception
    junk = _exe(root, "notpe.exe", b"this is not a PE file at all, not even close")
    junk_report = prep.scan_exe(junk)
    _record("detect: a non-PE is reported, not raised",
            not junk_report.readable and "MZ" in junk_report.why, junk_report.why)
    tiny = _exe(root, "tiny.exe", b"MZ")
    _record("detect: a truncated MZ is reported, not raised",
            not prep.scan_exe(tiny).readable)
    missing = prep.scan_exe(root / "does-not-exist.exe")
    _record("detect: a missing file is reported, not raised",
            not missing.readable and missing.why != "", missing.why)

    # --- folder verdict
    folder = root / "game"
    folder.mkdir(exist_ok=True)
    (folder / "a.exe").write_bytes(stub_pe())
    (folder / "b.exe").write_bytes(clean_pe)
    (folder / "notes.txt").write_text("not an exe", encoding="utf-8")
    result = prep.scan(folder)
    _record("folder: only .exe files are scanned", len(result.exes) == 2)
    _record("folder: one packed file makes the folder need Steamless",
            result.verdict == "steamless", result.verdict)
    (folder / "c.exe").write_bytes(build_pe(sections=[(".text", b"\0" * 0x4000)],
                                            imports=["steam_api.dll"]))
    both = prep.scan(folder)
    _record("folder: packed plus api is reported as both",
            both.verdict == "steamless and an api emulator", both.verdict)
    _record("folder: and each exe is still itemised",
            len(both.packed) == 1 and len(both.needs_api) == 1)

    # --- a Steamworks API that nothing imports
    #
    # The Unity/Mono case, and it is a class rather than an edge. A title using
    # Steamworks.NET P/Invokes `steam_api64.dll` *by name* out of
    # `Game_Data/Plugins/x86_64/`; the game's own executable imports
    # `GetProcAddress` and `LoadLibraryExW` and nothing Steam-related, because the
    # import is recorded in the managed assembly's P/Invoke table, which is not a
    # PE import table. Reading imports alone answers "nothing", with an exit code,
    # about a game that will not start.
    #
    # Found on app 4019220, where `zaku scan` reported `nothing needed` for a title
    # that demonstrably needed the emulator.
    #
    # The DLL here is a stub on purpose: nothing here reads it, so a synthetic one
    # cannot agree with the code under test about anything but its name, and the
    # name is the whole subject. Real bytes would add 317 KB to say less.
    mono = root / "mono"
    (mono / "Game_Data" / "Plugins" / "x86_64").mkdir(parents=True)
    _exe(mono, "Game.exe", build_pe(sections=[(".text", b"\0" * 0x4000)],
                                    imports=["kernel32.dll"]))
    (mono / "Game_Data" / "Plugins" / "x86_64" / "steam_api64.dll").write_bytes(
        b"MZ not really")
    found = prep.scan(mono)
    _record("by-name: an API nothing imports is not 'nothing'",
            found.verdict == "an api emulator, loaded by name", found.verdict)
    _record("by-name: and the import channel stays empty, which is the point",
            not found.needs_api and found.wants_api,
            f"{len(found.needs_api)} {found.wants_api}")
    _record("by-name: the file that proves it is named",
            [p.name for p in found.api_by_name] == ["steam_api64.dll"],
            str(found.api_by_name))
    _record("by-name: describe() says why rather than only what",
            "no executable imports it" in found.describe()
            and "Game_Data" in found.describe(), found.describe())
    _record("by-name: the exe itself still reports its own imports, unaltered",
            len(found.exes) == 1 and not found.exes[0].api_dlls)

    # A game with nothing Steam-shaped anywhere is still "nothing". The false
    # positive this buys is an inert emulator that never loads; the false negative
    # it costs is a game that does not start. That asymmetry is the whole argument
    # for reading presence at all, so it is pinned here rather than argued in a
    # comment alone.
    clean = root / "cleanfolder"
    clean.mkdir()
    _exe(clean, "plain.exe", build_pe(sections=[(".text", b"\0" * 0x4000)],
                                      imports=["kernel32.dll"]))
    nothing = prep.scan(clean)
    _record("by-name: a game with no Steam DLL anywhere is still nothing",
            nothing.verdict == "nothing" and not nothing.api_by_name,
            nothing.verdict)

    # Our own output is not evidence that the game wants Steamworks. A patched
    # game must not be able to convince the detector it still needs doing, and the
    # backup of a replaced DLL must not be read as a second API needing a swap.
    # Both would make `scan` non-idempotent: patch, re-scan, and it would still
    # claim work is outstanding.
    ours = root / "ours"
    (ours / "steam_settings").mkdir(parents=True)
    _exe(ours, "game.exe", build_pe(sections=[(".text", b"\0" * 0x4000)],
                                    imports=["kernel32.dll"]))
    (ours / "steam_settings" / "steam_api64.dll").write_bytes(b"ours")
    (ours / "steam_api64.dll.zaku.bak").write_bytes(b"backup")
    ours_scan = prep.scan(ours)
    _record("by-name: our own steam_settings/ is not evidence",
            not ours_scan.api_by_name and ours_scan.verdict == "nothing",
            ours_scan.verdict)
    # The name test is exact, and that is load-bearing: the old code globbed
    # `steam_api*.dll` and then filtered, so a lookalike was one edit away from
    # being swapped, and a swap is a write into a game directory. A guard that
    # cannot fail is worse than no guard, so this one is pinned against the exact
    # names rather than against the backups it was first written for -- backups end
    # in `.bak` and never matched the allowlist in the first place, which made that
    # version of the check unfailable and it was removed.
    (ours / "steam_api96.dll").write_bytes(b"lookalike")
    ours_scan = prep.scan(ours)
    _record("by-name: only the two exact names are collected, not a glob",
            prep.steam_dlls(ours, prep.API_DLLS) == [],
            str(prep.steam_dlls(ours, prep.API_DLLS)))

    # Containment is `gamedirs.under`'s rule and is unchanged, but it is now the
    # rule that decides what detection reports, so it is pinned on this side too.
    nested = root / "nested"
    (nested / "inner").mkdir(parents=True)
    _exe(nested, "outer.exe", build_pe(sections=[(".text", b"\0" * 0x4000)],
                                       imports=["kernel32.dll"]))
    (nested / "inner" / "game.exe").write_bytes(b"MZ inner")
    (nested / "inner" / "steam_api64.dll").write_bytes(b"MZ dll")
    _record("by-name: a nested game's API is not this game's",
            prep.steam_dlls(nested, prep.API_DLLS) == [],
            str(prep.steam_dlls(nested, prep.API_DLLS)))
    library = root / "library"
    (library / "somegame").mkdir(parents=True)
    (library / "somegame" / "game.exe").write_bytes(b"MZ")
    (library / "somegame" / "steam_api64.dll").write_bytes(b"MZ dll")
    _record("by-name: a library root is not descended into",
            prep.steam_dlls(library, prep.API_DLLS) == [],
            str(prep.steam_dlls(library, prep.API_DLLS)))
    _record("by-name: the game's own root still is found",
            len(prep.steam_dlls(nested / "inner", prep.API_DLLS)) == 1)

    # The other family, found the same way, because a `steamclient` title that is
    # loaded by name needs the same deployment we do not have.
    client = root / "clientbyname"
    client.mkdir()
    _exe(client, "game.exe", build_pe(sections=[(".text", b"\0" * 0x4000)],
                                      imports=["kernel32.dll"]))
    (client / "steamclient64.dll").write_bytes(b"MZ dll")
    client_scan = prep.scan(client)
    _record("by-name: an emulated steamclient nobody imports is still found",
            client_scan.wants_client and not client_scan.needs_client
            and client_scan.verdict == "a steamclient emulator",
            client_scan.verdict)

    # --- the real binaries, when they are there
    real_packed = Path(r"C:\Games\Wonderful Everyday Down the Rabbit-Hole\BGI.exe")
    if real_packed.is_file():
        report = prep.scan_exe(real_packed)
        _record("real: BGI.exe is SteamStub 3.1", report.variant == "3.1",
                report.variant)
        _record("real: BGI.exe's magic is the one we expect",
                "0xC0DEC0DF" in report.variant_why, report.variant_why)
        _record("real: and it carries no static Steam string to find",
                not report.api_dlls)
    real_clean, where = clean_executable()
    if real_clean.is_file():
        report = prep.scan_exe(real_clean)
        _record("real: an executable importing neither API needs nothing",
                report.needs_nothing, f"{where}: {report.describe()}")
    else:
        # Both are missing, so the checkout is not a checkout. Saying so beats
        # recording nothing, which is how this check used to disappear.
        _record("real: an executable importing neither API needs nothing", False,
                f"needs {REAL_GAME} or {STAND_IN}")

    return list(CHECKS)


if __name__ == "__main__":
    with zaku_scratch.scratch():
        results = run()
    failed = [n for n, ok in results if not ok]
    for name, ok in results:
        if not ok:
            print(f"FAIL {name}")
    print(f"{len(results) - len(failed)} passed, {len(failed)} failed")
    raise SystemExit(1 if failed else 0)
