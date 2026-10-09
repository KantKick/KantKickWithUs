"""Does this game need anything done to it before it will run?

**Detection only.** Nothing in this module writes, renames, patches or launches
anything. It answers one question per executable -- *is this protected, and by
what* -- and the answer is reported with the evidence, so a wrong answer can be
argued with rather than acted on.

The gates here are the same ones Steamless and SteamAutoCrack use, because
those gates are what decide whether Steamless is worth running at all. That
matters more than it sounds: Steamless has exactly two exit codes, 0 and 1, and
its plugins wrap every check in `catch { return false; }`, so "no plugin
matched" and "a plugin matched and then failed" are indistinguishable from the
exit code and nearly from the console text. Deciding *before* invoking it is the
only way to tell those apart -- and it means we never pay for eight failed
plugin loads on a game that never needed them.

The three things that get detected:

1. **A SteamStub-packed executable.** Valve's Steamworks DRM tool wraps the
   game binary itself: a `.bind` section holds a stub that runs before the entry
   point, checks ownership through the live client, and decrypts `.text` on the
   way in. Steamless removes it. It is recognised by the `.bind` section plus a
   short byte pattern per DRM generation.

2. **An import of the Steamworks API.** A game that imports
   `steam_api.dll`/`steam_api64.dll` will not start without something answering
   it, which is what gbe_fork (Goldberg) provides. This is a different problem
   from the first and neither implies the other: a packed game may not need an
   emulator, and an unpacked one may.

3. **An import of `steamclient.dll`.** Older titles link the emulated client
   directly rather than going through the `steam_api` shim. They need something
   answering just as much, but there is no shipped DLL to replace -- the fix is
   the client DLL plus a loader beside it. Detected and reported separately,
   because folding it into (2) would hide the difference between a swap this tool
   can do and one it cannot. See `CLIENT_DLLS`.

All three are read out of the file rather than guessed at. The import checks read
the import directory. The SteamStub check reads the `.bind` section *only* --
never the whole file, because a 200 MB binary would otherwise be scanned end to
end to find a pattern that lives in a section of a few kilobytes.

    python prep.py "<out>/A Date with Death"

Exits 0 when nothing is needed and 1 when something is -- **and never 2**, which
this docstring used to promise for "when it cannot tell" and `main` has never
returned. The condition is real and is reported in the text (`unreadable`, counting
files that would not parse as PE), but this script has no exit code for it: it has
two, and folding "cannot tell" into "something is needed" would be a lie in the
direction that matters, since the whole point of the count is that a file nobody
could read is not a clean result.

`zaku scan` is the one that gives it a code -- `cmd_scan` returns 2 when any
executable in the scanned directories was unreadable -- and that is the exit code to
script against. A `--list` that cannot be read is not a 2 from either; it raises
`SystemExit`, which `main` prints as a sentence.

This is a *report*, not a verdict: `zaku fix` is the thing that acts on it, and it
acts explicitly.
"""

from __future__ import annotations

import os
import struct
from dataclasses import dataclass, field
from pathlib import Path

MAX_EXE_BYTES = 512 << 20  # refuse anything absurd rather than read it into memory

# Section name Valve's DRM tool creates. Every SteamStub variant needs it; none
# of the other things we detect do.
BIND_SECTION = ".bind"

# The DLLs whose absence stops a game starting.
API_DLLS = ("steam_api64.dll", "steam_api.dll")

# ...and the other family. A game that links `steamclient.dll` directly, rather
# than going through the `steam_api` shim, needs an emulator just as much --
# there is simply no shipped DLL for it to replace. Titles from the pre-Steamworks
# era did this, and plenty of catalogue-era releases still do.
#
# Kept separate from `API_DLLS` rather than merged, because the two need
# different fixes: the `steam_api` path is a DLL swap, while `steamclient` wants
# the emulated client DLL *plus* a loader beside it. Reporting them as one thing
# would hide that -- and, before this set existed, a `steamclient` game was
# reported as needing nothing at all, which is the wrong answer stated
# confidently and is worse than no answer.
CLIENT_DLLS = ("steamclient64.dll", "steamclient.dll")


# ------------------------------------------------- where a Steam DLL would be

def _holds_exe(directory: Path) -> bool:
    """Does this directory hold an executable **directly**?

    "Directly" is the whole test, and it is `gamedirs.under`'s: "somewhere below"
    would make every ancestor of every game a candidate, and the library root
    itself one.
    """
    try:
        return any(name.lower().endswith(".exe")
                   for name in os.listdir(directory))
    except OSError:
        return False


def steam_dlls(game_dir: Path | str, names: tuple[str, ...]) -> list[Path]:
    """Every file named in `names` that belongs to this game, in a stable order.

    **Containment is structural, not detector-derived.** Two rules, and the first
    one is the one that matters:

    - If the directory named **holds an executable directly**, it is one game, and
      the search descends into it while pruning any subdirectory that also holds
      an executable -- the shape a nested game has. `gamedirs.under` already
      claims directories exactly that way, for the same reason, so the two cannot
      disagree about what counts as a separate game.
    - If it **holds no executable directly**, it is a library, and nothing below
      it is searched at all.

    The second rule is what stops `zaku fix C:\\Games` writing into every game in
    the library. It is unchanged from before. Depth is bounded by pruning rather
    than by a number, so there is no arbitrary limit to be wrong about.

    `rglob` returns directory-traversal order, which is not stable across
    platforms; sorting means a run's log reads the same way twice.

    Lives here rather than in `goldberg` because it is a *detection* question --
    "is there a Steamworks API in this tree" -- and `goldberg` calls it. It used to
    be duplicated, which is the arrangement where one side grows a case the other
    does not, and the half that stops finding things is the half that is believed.
    """
    root = Path(game_dir)
    found: dict[str, Path] = {}
    wanted = {name.lower() for name in names}

    def take(directory: Path) -> None:
        try:
            entries = sorted(directory.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            return
        for path in entries:
            if not path.is_file() or path.name.lower() not in wanted:
                continue
            # An exact name, not a `steam_api*.dll` glob. The glob is broader than
            # the two names that matter -- `steam_api96.dll`, `steam_api_old.dll`
            # and every backup this tool writes end in `.zaku.bak` rather than
            # `.dll` -- and a swap keyed on a glob would put the emulator somewhere
            # the game never loads from. `steam_settings/` is pruned above, for the
            # same reason it is not evidence: a patch must not be able to convince
            # the detector that the game it patched still needs doing.
            if "steam_settings" in {p.lower() for p in path.parts[-2:]}:
                continue
            found.setdefault(str(path).lower(), path)

    take(root)
    if not _holds_exe(root):
        return sorted(found.values(), key=lambda p: str(p).lower())

    for dirpath, dirnames, filenames in os.walk(root, topdown=True):
        here = Path(dirpath)
        if here != root:
            if any(name.lower().endswith(".exe") for name in filenames):
                dirnames[:] = []          # a nested game: out, and do not descend
                continue
            dirnames.sort(key=lambda n: n.lower())
            dirnames[:] = [d for d in dirnames if d.lower() != "steam_settings"]
        take(here)
    return sorted(found.values(), key=lambda p: str(p).lower())


class PeError(Exception):
    """Not a PE we can read. A reason, not a crash."""


# ------------------------------------------------------------------ patterns

def parse_pattern(text: str) -> tuple[bytes, bytes]:
    """`"60 81 EC ?? ?? 6A"` -> (mask bytes, value bytes).

    Steamless writes its patterns as space-separated hex with `??` for a
    wildcard; this keeps that spelling rather than inventing one, so the tables
    below can be compared against the originals by eye.
    """
    value = bytearray()
    mask = bytearray()
    for token in text.split():
        if token in ("??", "?"):
            value.append(0)
            mask.append(0)
            continue
        if len(token) != 2:
            raise ValueError(f"bad pattern token {token!r}")
        try:
            byte = int(token, 16)
        except ValueError:
            raise ValueError(f"bad pattern token {token!r}") from None
        value.append(byte)
        mask.append(1)
    return bytes(value), bytes(mask)


def find_pattern(data: bytes, pattern: str, start: int = 0) -> int:
    """Offset of the first match, or -1. `??` matches any byte.

    Same contract as Steamless's `Pe32Helpers.FindPattern`, including the -1.
    A rejected pattern here is worth more than a plausible answer, so the caller's
    job is to decide what -1 means, not to guess.
    """
    needle, mask = parse_pattern(pattern)
    if not needle or len(needle) > len(data):
        return -1
    first = needle[0] if mask[0] else None
    last = len(needle) - 1
    for at in range(start, len(data) - last):
        if first is not None and data[at] != first:
            continue
        for i in range(1, len(needle)):
            if mask[i] and data[at + i] != needle[i]:
                break
        else:
            return at
    return -1


@dataclass(frozen=True)
class StubVariant:
    """One SteamStub generation, and the evidence that identifies it.

    `header` and `sizes` are how the v3.x sub-versions are told apart, because
    they share one signature. Upstream `Variant30.x86` accepts header sizes
    `0xB0`/`0xD0` and upstream `Variant31.x86` accepts only `0xF0`, so the size is
    what separates 3.0 from 3.1 -- not the pattern, which overlaps. Transcribing
    the patterns without the sizes is how this table got 3.0 wrong the first time.
    """

    name: str
    arch: str            # "x86" or "x64"
    signature: str       # searched inside .bind
    header: str = ""     # searched inside .bind; presence is the sub-version test
    sizes: tuple[int, ...] = ()  # header lengths that make this the right answer
    note: str = ""


def _header_size(bind: bytes, at: int, pattern: str) -> int:
    """The header length a `48 8D 91 ?? ?? ?? ?? 48`-style pattern encodes.

    Those instructions are `lea reg, [rcx + imm32]`, so the length is the 32-bit
    displacement sitting at the first wildcard after the opcode -- which is why
    the wildcard run in the pattern is exactly the width of the field being read.
    """
    _needle, mask = parse_pattern(pattern)
    for i, bit in enumerate(mask):
        if not bit and i >= 2:
            start = at + i
            if start + 4 > len(bind):
                return 0
            return abs(struct.unpack_from("<i", bind, start)[0])
    return 0


def steam_xor(data: bytes, key: int = 0) -> bytes:
    """SteamStub's header decode: a chaining XOR over 32-bit words.

    Transcribed from `SteamStubHelpers.SteamXor`. With no key given, the first
    four bytes are the base key and are left alone; every word after that is
    XORed with the running key, and the running key becomes the word that was
    just consumed -- so each word is masked by its own ciphertext, not the
    original. A naive `xor with a fixed key` produces plausible-looking garbage
    and a wrong answer, which is exactly the failure mode worth being careful
    about here.

    A trailing fragment too short to be a whole word is left as-is rather than
    raising: the header lengths in the table are all multiples of four, so
    anything else is a caller bug and the caller is checking the magic anyway.
    """
    out = bytearray(data)
    offset = 0
    if key == 0 and len(out) >= 4:
        (key,) = struct.unpack_from("<I", out, 0)
        offset = 4
    for at in range(offset, len(out) - 3, 4):
        (value,) = struct.unpack_from("<I", out, at)
        struct.pack_into("<I", out, at, value ^ key)
        key = value
    return bytes(out)


# Both live in the header at offset 4, immediately after the base XOR key. The
# generation is in the magic itself: 3.0 ends in DE, 3.1 in DF. So the magic is
# not merely a yes/no gate, it is the answer to "which generation" -- which is
# better than inferring it from header patterns, and is why the sub-variant
# patterns below are only ever used to find candidate *sizes*.
STUB_MAGIC = {0xC0DEC0DE: "3.0", 0xC0DEC0DF: "3.1"}

# Header lengths upstream accepts: 0xB0/0xD0 for 3.0, 0xF0 for 3.1. Tried in
# order; the first whose decoded magic validates is the one.
STUB_HEADER_SIZES = (0xB0, 0xD0, 0xF0)


def _find_stub(pe: PeFile) -> tuple[str, int, int] | None:
    """`(generation, magic, header_size)` if this really is a SteamStub.

    The header sits immediately before the entry point -- Steamless reads it at
    `entryPointFileOffset - headerSize` -- and `Signature` is the second word.

    This is the gate that matters, and it is the reason the detector can be
    trusted. The byte patterns that *select* a candidate plugin are not proof of
    anything: the v3.x signature begins `E8 00 00 00 00`, which is `call $+5`, the
    standard get-EIP idiom every position-independent prologue emits. BGI.exe --
    the 658620 executable -- has that exact 30-byte sequence at `.bind+0x310`
    inside 129,680 bytes of its own packed engine data, and matching on it alone
    called the game SteamStub 3.0. The magic is not reachable by coincidence, and
    when it does validate the rest of the header agrees: BGI.exe's decodes to
    ImageBase 0x400000, AddressOfEntryPoint 0x18C310 (its real PE entry point),
    and bind-code offset 0x310 (where the signature sits).

    Only the magic and the generation are read. Per-generation field offsets
    differ -- `SteamAppId` is at 0x30 in the 3.0 struct and 0x38 in the 3.1 one --
    so nothing else is parsed. Guessing an offset to report an app id nobody asked
    for is how a detector starts producing confident nonsense.
    """
    at = pe.entry_offset()
    if at is None:
        return None
    for size in STUB_HEADER_SIZES:
        if size >= at:
            continue
        blob = pe.raw[at - size:at]
        if len(blob) < 8:
            continue
        (magic,) = struct.unpack_from("<I", steam_xor(blob), 4)
        generation = STUB_MAGIC.get(magic)
        if generation:
            return generation, magic, size
    return None


# The table, transcribed from Steamless' own `CanProcessFile` gates and checked
# byte-for-byte against both `atom0s/Steamless` and the copy vendored in
# `SteamAutoCracks/Steam-auto-crack`, which are the same patterns. Matching the
# upstream gates rather than approximating them is the whole point: a looser gate
# reports games as protected that Steamless would then fail on, and the operator
# has no way to tell which of the two is wrong.
#
# v1.0 and v2.x are identified by a single prologue pattern. All of v3.x shares
# one signature and is separated by which header pattern is present *and* what
# size that header is.
STUB_VARIANTS: tuple[StubVariant, ...] = (
    StubVariant("1.0", "x86",
                "60 81 EC 00 10 00 00 BE ?? ?? ?? ?? B9 6A",
                note="XOR x^2 header, no code-section decryption"),
    StubVariant("2.0", "x86",
                "53 51 52 56 57 55 8B EC 81 EC 00 10 00 00 BE",
                note="disassembly-derived header, chaining-XOR code section"),
    StubVariant("2.1", "x86",
                "53 51 52 56 57 55 8B EC 81 EC 00 10 00 00 C7",
                note="variable-length header, AES-CBC code section, XTEA SteamDRMP"),
    StubVariant("3.0", "x86",
                "E8 00 00 00 00 50 53 51 52 56 57 55 "
                "8B 44 24 1C 2D 05 00 00 00 8B CC 83 E4 F0 51 51 51 50",
                header="55 8B EC 81 EC ?? ?? ?? ?? 53 ?? ?? ?? ?? ?? 68",
                sizes=(0xB0, 0xD0),
                note="signature 0xC0DEC0DE"),
    StubVariant("3.0", "x86",
                "E8 00 00 00 00 50 53 51 52 56 57 55 "
                "8B 44 24 1C 2D 05 00 00 00 8B CC 83 E4 F0 51 51 51 50",
                header="55 8B EC 81 EC ?? ?? ?? ?? 53 ?? ?? ?? ?? ?? 8D 83",
                sizes=(0xB0, 0xD0),
                note="signature 0xC0DEC0DE"),
    StubVariant("3.1", "x86",
                "E8 00 00 00 00 50 53 51 52 56 57 55 "
                "8B 44 24 1C 2D 05 00 00 00 8B CC 83 E4 F0 51 51 51 50",
                header="55 8B EC 81 EC ?? ?? ?? ?? 53 ?? ?? ?? ?? ?? 68",
                sizes=(0xF0,),
                note="signature 0xC0DEC0DF"),
    StubVariant("3.1.1", "x86",
                "E8 00 00 00 00 50 53 51 52 56 57 55 "
                "8B 44 24 1C 2D 05 00 00 00 8B CC 83 E4 F0 51 51 51 50",
                header="55 8B EC 81 EC ?? ?? ?? ?? 53 ?? ?? ?? ?? ?? 8D 83",
                sizes=(0xF0,),
                note="signature 0xC0DEC0DF"),
    StubVariant("3.1.2", "x86",
                "E8 00 00 00 00 50 53 51 52 56 57 55 "
                "8B 44 24 1C 2D 05 00 00 00 8B CC 83 E4 F0 51 51 51 50",
                header="55 8B EC 81 EC ?? ?? ?? ?? 56 ?? ?? ?? ?? ?? ?? ?? ?? ?? ?? 8D",
                sizes=(0xF0,),
                note="signature 0xC0DEC0DF"),
    StubVariant("3.0", "x64",
                "E8 00 00 00 00 50 53 51 52 56 57 55 41 50",
                header="48 8D 91 ?? ?? ?? ?? 48",
                note="upstream matches 48 for 3.0 and 41 for 3.1"),
    StubVariant("3.1", "x64",
                "E8 00 00 00 00 50 53 51 52 56 57 55 41 50",
                header="48 8D 91 ?? ?? ?? ?? 41",
                note="header size 0xF0"),
)


# ------------------------------------------------------------------ PE reader

@dataclass
class Section:
    name: str
    vaddr: int
    vsize: int
    raw_off: int
    raw_size: int

    @property
    def contains(self) -> tuple[int, int]:
        return self.vaddr, self.vaddr + max(self.vsize, self.raw_size)


class PeFile:
    """Just enough PE to answer the two questions above.

    Deliberately small. It reads the DOS stub, the COFF and optional headers, the
    section table, and then only two things out of the rest: the import directory
    and one named section. That is enough for the API check and the SteamStub
    check, and it means an untrusted 200 MB binary is mapped, not parsed.
    """

    def __init__(self, data: bytes) -> None:
        if len(data) > MAX_EXE_BYTES:
            raise PeError(f"file is {len(data):,} bytes, refusing to read it")
        if len(data) < 0x40 or data[:2] != b"MZ":
            raise PeError("no MZ signature: not a PE file")
        (pe_off,) = struct.unpack_from("<I", data, 0x3C)
        if pe_off + 24 > len(data) or data[pe_off:pe_off + 4] != b"PE\0\0":
            raise PeError("no PE signature where e_lfanew points")

        coff = pe_off + 4
        (self.machine, self.sections_count, self.timestamp,
         _symtab, _nsyms, self.opt_size, _chars) = struct.unpack_from(
            "<HHIIIHH", data, coff)

        opt = coff + 20
        if self.opt_size < 2 or opt + 2 > len(data):
            raise PeError("truncated optional header")
        (magic,) = struct.unpack_from("<H", data, opt)
        if magic == 0x10B:
            self.is_64 = False
            dirs = opt + 96
        elif magic == 0x20B:
            self.is_64 = True
            dirs = opt + 112
        else:
            raise PeError(f"unknown optional header magic 0x{magic:04X}")

        self.arch = {0x014C: "x86", 0x8664: "x64", 0xAA64: "arm64"}.get(
            self.machine, f"0x{self.machine:04X}")

        # AddressOfEntryPoint, fixed position 16 in the optional header. A
        # SteamStub binary's entry point points at the stub inside `.bind`, which
        # is what puts the DRM header immediately before it -- see
        # `_decode_stub_header`.
        self.entry_point = 0
        if opt + 20 <= len(data):
            (self.entry_point,) = struct.unpack_from("<I", data, opt + 16)

        self.import_rva, self.import_size = 0, 0
        self.export_rva, self.export_size = 0, 0

        if dirs + 8 * 2 <= len(data):
            self.import_rva, self.import_size = struct.unpack_from(
                "<II", data, dirs + 8)  # DataDirectory[1] is the import table
        if dirs + 8 * 1 <= len(data):
            self.export_rva, self.export_size = struct.unpack_from(
                "<II", data, dirs)       # DataDirectory[0] is the export table

        table = opt + self.opt_size
        self.sections: list[Section] = []
        for i in range(self.sections_count):
            at = table + i * 40
            if at + 40 > len(data):
                break
            raw_name = data[at:at + 8].split(b"\0", 1)[0]
            vsize, vaddr, raw_size, raw_off = struct.unpack_from(
                "<IIII", data, at + 8)
            self.sections.append(Section(
                raw_name.decode("latin-1"), vaddr, vsize, raw_off, raw_size))

        self._data = data

    @property
    def names(self) -> list[str]:
        return [s.name for s in self.sections]

    @property
    def raw(self) -> bytes:
        return self._data

    def entry_offset(self) -> int | None:
        """File offset of the entry point, or None if the RVA maps nowhere."""
        return self._offset(self.entry_point) if self.entry_point else None

    def section_bytes(self, name: str) -> bytes | None:
        """Raw bytes of one section, or None if there is no such section."""
        for s in self.sections:
            if s.name == name:
                if s.raw_off + s.raw_size > len(self._data):
                    return None
                return self._data[s.raw_off:s.raw_off + s.raw_size]
        return None

    def _offset(self, rva: int) -> int | None:
        for s in self.sections:
            low, high = s.contains
            if low <= rva < high:
                return s.raw_off + (rva - s.vaddr)
        return None  # inside the headers, which we never need to read

    def _cstr(self, at: int, limit: int = 260) -> str:
        end = self._data.find(b"\0", at, at + limit)
        if end < 0:
            end = min(at + limit, len(self._data))
        return self._data[at:end].decode("latin-1", "replace")

    def exports(self) -> list[str]:
        """Named exports. `[]` when there is no export table.

        Read from the directory rather than by scanning for strings, because
        "does this DLL export `SteamAPI_Init`" is a question about the export
        *table*, and a string that happens to be present in a resource or a
        debug string is not an answer to it. `engines.gbe_ready` asks exactly
        that, and the same call answers "does the emulator export everything the
        game imports?" -- a compatibility question that otherwise has to be
        settled by hand, or by guessing from a byte scan that gets it wrong.

        The directory is nine DWORD-ish fields before the name array, and the
        layout has been written wrong in both directions before: too few skipped
        and every name read as something else, which parses without raising and
        returns nothing. Hence the explicit unpack of all eleven fields.
        """
        if not self.export_rva:
            return []
        base = self._offset(self.export_rva)
        if base is None:
            return []
        # Characteristics, TimeDateStamp, Major, Minor, Name, Base,
        # NumberOfFunctions, NumberOfNames, AddressOfFunctions,
        # AddressOfNames, AddressOfNameOrdinals.
        try:
            (_ch, _ts, _maj, _min, _name, _ordinal_base, _nfuncs, nnames,
             _addr_funcs, names_rva, _ordinals) = struct.unpack_from(
                "<IIIHHIIIIII", self._data, base)
        except (struct.error, ValueError):
            # A directory this malformed means there are no names to report, and
            # `[]` is the safe answer rather than an exception: the caller is
            # `engines.gbe_ready`, which reads an empty list as "this DLL does not
            # export SteamAPI_Init" and refuses the vendored copy. A crash would
            # be the same conclusion delivered as a traceback.
            return []
        if not nnames or nnames > 0x10000:      # 65536 names is a broken header
            return []
        table = self._offset(names_rva)
        if table is None:
            return []
        out: list[str] = []
        for i in range(nnames):
            at = table + i * 4
            if at + 4 > len(self._data):
                break
            (name_rva,) = struct.unpack_from("<I", self._data, at)
            off = self._offset(name_rva)
            if off is None:
                continue
            name = self._cstr(off)
            # Names are NUL-terminated ASCII by definition. Anything else here
            # means the RVA was not a name at all, and decoding it as one would
            # put junk in a list somebody is about to assert against.
            if name and all(32 <= ord(c) < 127 for c in name):
                out.append(name)
        return out

    def imports(self) -> list[str]:
        """Imported DLL names, lowercased. `[]` when there is no import table."""
        if not self.import_rva:
            return []
        base = self._offset(self.import_rva)
        if base is None:
            return []
        out: list[str] = []
        for i in range(512):  # a binary with 512 DLLs is a broken binary
            at = base + i * 20
            if at + 20 > len(self._data):
                break
            _oft, _ts, _fwd, name_rva, _ft = struct.unpack_from(
                "<IIIII", self._data, at)
            if not any((_oft, name_rva, _ft)):
                break  # the null terminator
            off = self._offset(name_rva)
            if off is None:
                continue
            out.append(self._cstr(off).lower())
        return out

    def import_functions(self, dll: str = "") -> list[str]:
        """Names of the functions imported from `dll`, or from every DLL.

        **`imports()` is not enough for the proxy decision, and the difference is
        the whole decision.** `imports()` answers "does this binary pull in
        `winmm.dll`", which is what detection has always needed. The proxy has to
        answer a sharper question: *which* functions. A name we forward is
        resolved against the real System32 DLL at load time, and a name we do not
        forward is a `GetProcAddress` failure at load time -- the process does not
        start, with an error that names nothing useful. So the coverage check is
        `set(import_functions("winmm.dll")) <= set(proxy.exports())`, and it
        cannot be written without the names.

        Ordinals are reported as `"#<n>"`. A game may import by ordinal, in which
        case there is no name to match, and pretending otherwise would let an
        uncovered ordinal through as if it were covered. The proxy guard treats
        those as uncovered rather than guessing which name the ordinal means --
        and winmm has no ordinal-only exports today, so an ordinal here means the
        table is being read wrong, not that a real case exists.
        """
        if not self.import_rva:
            return []
        base = self._offset(self.import_rva)
        if base is None:
            return []
        wanted = dll.lower()
        out: list[str] = []
        for i in range(512):  # a binary with 512 DLLs is a broken binary
            at = base + i * 20
            if at + 20 > len(self._data):
                break
            oft, _ts, _fwd, name_rva, first_thunk = struct.unpack_from(
                "<IIIII", self._data, at)
            if not any((oft, name_rva, first_thunk)):
                break  # the null terminator
            off = self._offset(name_rva)
            if off is None:
                continue
            name = self._cstr(off).lower()
            if wanted and name != wanted:
                continue
            # The lookup table is OriginalFirstThunk when present, and
            # FirstThunk when it is not -- the bound case, where the loader has
            # already overwritten the addresses. OriginalFirstThunk first, and
            # only fall back, so a bound binary is read the same way as an
            # unbound one.
            thunk = self._offset(oft) or self._offset(first_thunk)
            if thunk is None:
                continue
            for j in range(4096):
                slot = thunk + j * 8 if self.is_64 else thunk + j * 4
                if slot + (8 if self.is_64 else 4) > len(self._data):
                    break
                fmt = "<Q" if self.is_64 else "<I"
                (value,) = struct.unpack_from(fmt, self._data, slot)
                if value == 0:
                    break
                ordinal_flag = 1 << (63 if self.is_64 else 31)
                if value & ordinal_flag:
                    out.append(f"#{value & 0xffff}")
                    continue
                hint_off = self._offset(value)
                if hint_off is None:
                    continue
                # +2 skips the IMAGE_IMPORT_BY_NAME ordinal hint.
                fn = self._cstr(hint_off + 2)
                if fn and all(32 <= ord(c) < 127 for c in fn):
                    out.append(fn)
        return out

    def load(path: Path) -> "PeFile":
        return PeFile(Path(path).read_bytes())


# ------------------------------------------------------------------- the proxy

# The system DLLs the vendored coldloader proxy answers for, in preference order.
#
# The order is a preference, not a correctness requirement, and the reason is
# evidence rather than taste: `BGI.exe` -- the acceptance title for the proxy
# path -- imports `winmm.dll` and not `version.dll`, and `winmm` is the import a
# game is far likelier to have. A title importing both is still fine either way:
# the proxy is loaded through *one* of them, and the other resolves to the real
# System32 DLL, which is exactly what it did before. What does follow the choice
# is the coverage obligation -- `engines.proxy_unforwarded` has to hold for the
# name chosen here and only for that name.
PROXY_NAMES = ("winmm.dll", "version.dll")


def proxy_target(exe: "PeFile | Path | str") -> str:
    """The name a proxy has to be deployed as for `exe`, or `PeError`.

    A proxy is not injected; it is *loaded through a system DLL the game already
    imports*, so the deployment name is not a choice to be made at deploy time --
    it is a fact about the executable, and it has to be read from the import table
    like any other. `winmm.dll` if the game imports it, else `version.dll` if it
    does, else a refusal naming both and why.

    Takes a `PeFile` or a path. A path is convenient and a `PeFile` is what a
    caller holding one already has, and re-reading an executable to answer a
    question about it is exactly the cost this module avoids elsewhere.

    **Raises rather than returning nothing.** An empty string here would be read
    as "no proxy needed", which is the one answer that is certainly wrong: this
    function is only ever asked when something believes a proxy is in play.

    **A refusal names what was looked for and what was found.** "Neither
    winmm.dll nor version.dll, and this executable imports ..." can be acted on;
    "no target" cannot.

    **Known limit: delay-load imports are not read.** `imports()` walks the
    ordinary import directory only, so a game that delay-loads `winmm.dll` is
    reported as importing neither and refused here. That is the conservative
    direction -- a refusal rather than a deploy under a name nothing imports --
    and the proxy is not deployed by anything yet, so there is no case where this
    has been wrong in the field. It is written down because it is the kind of
    limit that otherwise gets rediscovered by a game.
    """
    pe = exe if isinstance(exe, PeFile) else PeFile.load(Path(exe))
    dlls = pe.imports()
    for name in PROXY_NAMES:
        if name in dlls:
            return name
    found = ", ".join(dlls) if dlls else "nothing at all"
    raise PeError(
        f"imports neither {' nor '.join(PROXY_NAMES)}, and a proxy can only "
        f"be loaded through one of them -- this executable imports {found}")


# ------------------------------------------------------------------ reporting

@dataclass
class ExeReport:
    path: Path
    arch: str = ""
    readable: bool = True
    why: str = ""
    error: str = ""
    api_dlls: list[str] = field(default_factory=list)
    client_dlls: list[str] = field(default_factory=list)
    bind: bool = False
    bind_size: int = 0
    variant: str = ""
    variant_why: str = ""
    note: str = ""
    appid: int = 0
    timestamp: int = 0

    @property
    def needs_steamless(self) -> bool:
        return bool(self.variant)

    @property
    def needs_api_emulator(self) -> bool:
        return bool(self.api_dlls)

    @property
    def needs_client_emulator(self) -> bool:
        """Needs the emulated *client* -- a different fix from an API DLL swap.

        Named apart from `needs_api_emulator` because conflating them produces
        the worst kind of wrong answer: a game that needs something, reported as
        needing nothing.
        """
        return bool(self.client_dlls)

    @property
    def needs_nothing(self) -> bool:
        return (not self.variant and not self.api_dlls
                and not self.client_dlls and not self.error)

    def describe(self) -> str:
        if not self.readable:
            return f"{self.path.name}: not a readable PE -- {self.why}"
        if self.error:
            return f"{self.path.name} ({self.arch}): analysis failed -- {self.error}"
        bits = [f"{self.path.name} ({self.arch})"]
        if self.variant:
            bits.append(f"SteamStub {self.variant} -- {self.variant_why}")
        if self.api_dlls:
            bits.append(f"imports {', '.join(self.api_dlls)}")
        if self.client_dlls:
            bits.append(f"imports {', '.join(self.client_dlls)}, which needs the "
                        f"emulated client rather than an API DLL swap")
        if self.note:
            bits.append(self.note)
        if self.needs_nothing and not self.note:
            bits.append("nothing needed")
        return "; ".join(bits)


def scan_exe(path: Path) -> ExeReport:
    """One executable. Never raises.

    Three outcomes, deliberately kept apart because they mean different things to
    whoever reads the report:

    * **not a readable PE** -- almost certainly not a game executable; a launcher
      stub, a resource file, or a PE this parser does not handle.
    * **analysis failed** -- it parsed, and then something in the analysis threw.
      That is our bug, and it must never read as "clean", because the whole point
      of the tool is to be the thing that notices.
    * **a verdict** -- with the evidence attached, so a wrong one can be argued
      with.
    """
    report = ExeReport(path=Path(path))
    try:
        pe = PeFile.load(path)
    except (PeError, OSError) as exc:
        report.readable = False
        report.why = str(exc)
        return report
    except Exception as exc:  # noqa: BLE001 - a malformed PE is an answer too
        report.readable = False
        report.why = f"{type(exc).__name__}: {exc}"
        return report

    try:
        report.arch = pe.arch
        report.timestamp = pe.timestamp
        report.api_dlls = [d for d in pe.imports() if d in API_DLLS]
        report.client_dlls = [d for d in pe.imports() if d in CLIENT_DLLS]

        bind = pe.section_bytes(BIND_SECTION)
        if bind is None:
            return report
        report.bind = True
        report.bind_size = len(bind)
        _identify(report, pe, bind)
        return report
    except Exception as exc:  # noqa: BLE001 - reported, never raised
        report.error = f"{type(exc).__name__}: {exc}"
        return report


def _identify(report: ExeReport, pe: PeFile, bind: bytes) -> None:
    """Name the SteamStub generation, or say plainly that we could not.

    Two stages, and the order is the whole design:

    1. **A pattern picks a candidate.** Cheap, and it narrows 129 KB of `.bind`
       to the few headers worth decoding.
    2. **The decoded magic decides.** Nothing is reported as SteamStub without
       `0xC0DEC0DE`/`0xC0DEC0DF` at word 1 of the header, and that magic also
       names the generation.

    v1.0 and v2.x do not get the magic treatment -- their headers decode a
    different way (v1.0 with `byte ^= index*index`, v2.x by disassembling the
    entry point) -- so a signature match for those is reported as a *candidate*,
    explicitly unconfirmed, rather than asserted. Steamless would have to try
    those to be sure too.
    """
    arch = pe.arch
    candidates = [v for v in STUB_VARIANTS if v.arch == arch]
    sig_hit = None
    for variant in candidates:
        at = find_pattern(bind, variant.signature)
        if at >= 0:
            sig_hit = (variant, at)
            break
    if sig_hit is None:
        report.note = (f"has a {len(bind):,}-byte .bind section with no SteamStub "
                       f"signature -- another packer, or its own data")
        return

    variant, at = sig_hit
    if not variant.header:
        report.variant = f"{variant.name} (unconfirmed)"
        report.variant_why = (f"signature at .bind+0x{at:X}; v{variant.name} headers "
                              f"are not decoded here, so this is a candidate only")
        return

    found = _find_stub(pe)
    if found is None:
        report.note = (f"has a {len(bind):,}-byte .bind section holding the "
                       f"v{variant.name} prologue at .bind+0x{at:X}, but no SteamStub "
                       f"header magic -- a lookalike, not the DRM")
        return

    generation, magic, size = found
    report.variant = generation
    report.variant_why = (f"header magic 0x{magic:08X} in the {size}-byte header "
                          f"immediately before the entry point")


@dataclass
class Scan:
    folder: Path
    exes: list[ExeReport] = field(default_factory=list)
    unreadable: int = 0
    api_files: list[Path] = field(default_factory=list)
    client_files: list[Path] = field(default_factory=list)

    @property
    def packed(self) -> list[ExeReport]:
        return [e for e in self.exes if e.needs_steamless]

    @property
    def needs_api(self) -> list[ExeReport]:
        """Executables that **import** the API. Positive evidence, per file."""
        return [e for e in self.exes if e.needs_api_emulator]

    @property
    def needs_client(self) -> list[ExeReport]:
        """Executables that need the emulated steamclient, not an API swap."""
        return [e for e in self.exes if e.needs_client_emulator]

    @property
    def api_by_name(self) -> list[Path]:
        """A Steamworks API is in the tree and **nothing imports it**.

        This is the Unity case, and it is a whole class rather than an edge. A
        Mono title using Steamworks.NET P/Invokes `steam_api64.dll` *by name* out
        of `Game_Data/Plugins/x86_64/`; the game's own executable imports
        `GetProcAddress` and `LoadLibraryExW` and nothing Steam-related, because
        the import is recorded in the managed assembly's P/Invoke table, which is
        not a PE import table. Read the imports alone and the answer is "nothing",
        with an exit code, about a game that will not start.
        """
        return self.api_files

    @property
    def client_by_name(self) -> list[Path]:
        return self.client_files

    @property
    def wants_api(self) -> bool:
        """Does this game need an API emulator, by either kind of evidence?"""
        return bool(self.needs_api or self.api_by_name)

    @property
    def wants_client(self) -> bool:
        return bool(self.needs_client or self.client_by_name)

    @property
    def loaded_by_name(self) -> bool:
        """Is the API here with no import behind it?

        The wording exists because the two kinds of evidence deserve different
        sentences. An import is proof. A DLL sitting in the install that nothing
        imports is strong evidence -- Steamworks.NET ships Valve's own copy
        precisely so the resolver finds it -- but it is not proof, so it is
        reported as what it is and the reason travels with it.
        """
        return bool(self.api_by_name) and not self.needs_api

    @property
    def bind_only(self) -> list[ExeReport]:
        """Executables with a `.bind` section and no SteamStub signature.

        Informational. Kept as its own list because it is the honest way to say
        "something else packed this, and it is not us" -- see `scan_exe`.
        """
        return [e for e in self.exes if e.bind and not e.needs_steamless]

    @property
    def verdict(self) -> str:
        if not self.exes and not (self.api_by_name or self.client_by_name):
            return "no executables"
        loaded = ", loaded by name" if self.loaded_by_name else ""
        if self.packed and self.wants_api and self.wants_client:
            return f"steamless and both emulators{loaded}"
        if self.packed and self.wants_api:
            return f"steamless and an api emulator{loaded}"
        if self.packed and self.wants_client:
            return "steamless and a steamclient emulator"
        if self.packed:
            return "steamless"
        if self.wants_api and self.wants_client:
            return f"an api emulator and a steamclient emulator{loaded}"
        if self.wants_api:
            return f"an api emulator{loaded}"
        if self.wants_client:
            return "a steamclient emulator"
        return "nothing"

    def describe(self) -> str:
        lines = [f"{self.folder}: {len(self.exes)} executable(s), "
                 f"{self.unreadable} unreadable -- {self.verdict}"]
        for exe in self.exes:
            lines.append("  " + exe.describe())
        if self.loaded_by_name:
            lines.append("  a Steamworks API is present and no executable imports "
                         "it, so something loads it by name:")
            for path in self.api_by_name:
                lines.append(f"    {path.relative_to(self.folder)}")
            lines.append("  that is what a Mono game using Steamworks.NET does -- "
                         "it P/Invokes the DLL out of Game_Data/Plugins/, which is "
                         "not a PE import. Treat this as needing the emulator, and "
                         "as evidence rather than proof.")
        if self.client_by_name and not self.needs_client:
            lines.append("  an emulated steamclient is present and nothing imports "
                         "it:")
            for path in self.client_by_name:
                lines.append(f"    {path.relative_to(self.folder)}")
        if self.unreadable:
            lines.append(f"  {self.unreadable} file(s) could not be read as PE; "
                         f"a packed binary that will not parse is still a packed "
                         f"binary, so this is not a clean result")
        if self.bind_only:
            lines.append(f"  {len(self.bind_only)} file(s) carry a .bind section "
                         f"that is not SteamStub; noted, not acted on")
        return "\n".join(lines)


def scan(folder: Path | str, *, recursive: bool = True) -> Scan:
    """Every executable under `folder`, or `folder` itself if it is one file.

    Accepting a file is not a convenience. Handed a path that is not a directory
    this used to return an empty scan, so `prep.py game.exe` printed "0
    executable(s), no executables" for a binary that was in fact SteamStub-packed
    -- a conclusion, with an exit code, that pointed the wrong way. That is the
    one thing this module exists to avoid saying, and it said it because the
    argument was a file rather than a folder.
    """
    root = Path(folder).expanduser()
    out = Scan(folder=root)
    if root.is_file():
        if root.suffix.lower() == ".exe":
            report = scan_exe(root)
            if not report.readable:
                out.unreadable += 1
            out.exes.append(report)
        return out
    if not root.is_dir():
        return out
    globber = root.rglob if recursive else root.glob
    for path in sorted(globber("*")):
        if path.is_dir() or path.suffix.lower() not in (".exe",):
            continue
        report = scan_exe(path)
        if not report.readable:
            out.unreadable += 1
        out.exes.append(report)
    if recursive:
        # Structural, and deliberately not derived from the loop above. A game
        # can reach Steamworks without any executable importing it, and the search
        # that finds it must not depend on the imports having been found first --
        # that arrangement makes a detection blind spot into an answer.
        out.api_files = steam_dlls(root, API_DLLS)
        out.client_files = steam_dlls(root, CLIENT_DLLS)
    return out


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        description="Report what a downloaded game folder needs, if anything.")
    parser.add_argument("folder", help="the game's directory")
    parser.add_argument("--json", action="store_true", help="machine-readable")
    args = parser.parse_args(argv)

    result = scan(args.folder)
    if args.json:
        import json

        print(json.dumps({
            "folder": str(result.folder),
            "verdict": result.verdict,
            "unreadable": result.unreadable,
"exes": [{"path": str(e.path), "arch": e.arch, "readable": e.readable,
                       "why": e.why, "api_dlls": e.api_dlls,
                       "client_dlls": e.client_dlls, "bind": e.bind,
                       "variant": e.variant, "variant_why": e.variant_why,
                       "needs_steamless": e.needs_steamless,
                       "needs_api_emulator": e.needs_api_emulator,
                       "needs_client_emulator": e.needs_client_emulator}
                     for e in result.exes],
        }, indent=1))
    else:
        print(result.describe())

    return 0 if result.verdict == "nothing" else 1


if __name__ == "__main__":
    raise SystemExit(main())
