"""Reset the prep-rs fixtures and write inputs.jsonl.

All fixtures are synthetic.  Nothing here reads a real game folder, a real
Steam library, or the network.
"""

from __future__ import annotations

import json
import shutil
import struct
from pathlib import Path

HERE = Path(__file__).resolve().parent
PE_DIR = HERE / "pe"
TREE_DIR = HERE / "tree"
INPUTS = HERE.parent / "inputs.jsonl"

MACHINE = {"x86": 0x014C, "x64": 0x8664, "arm64": 0xAA64}
V1_SIGNATURE = "60 81 EC 00 10 00 00 BE ?? ?? ?? ?? B9 6A"
V2_SIGNATURE = "53 51 52 56 57 55 8B EC 81 EC 00 10 00 00 BE"
V21_SIGNATURE = "53 51 52 56 57 55 8B EC 81 EC 00 10 00 00 C7"
V3_X86_SIGNATURE = (
    "E8 00 00 00 00 50 53 51 52 56 57 55 "
    "8B 44 24 1C 2D 05 00 00 00 8B CC 83 E4 F0 51 51 51 50"
)
V3_X64_SIGNATURE = "E8 00 00 00 00 50 53 51 52 56 57 55 41 50"


def hexbytes(text: str) -> bytes:
    return bytes(0 if tok in ("??", "?") else int(tok, 16) for tok in text.split())


def align(n: int, a: int = 0x200) -> int:
    return (n + a - 1) // a * a


def encode_stub_header(plain: bytes) -> bytes:
    """Encode a SteamStub header so prep.steam_xor decodes word 1 to the magic."""
    out = bytearray(plain)
    (key,) = struct.unpack_from("<I", out, 0)
    for at in range(4, len(out) - 3, 4):
        (value,) = struct.unpack_from("<I", out, at)
        key = value ^ key
        struct.pack_into("<I", out, at, key)
    return bytes(out)


def _import_payload(imports, base_vaddr, no_null=False):
    names = [n.encode("latin-1") if isinstance(n, str) else bytes(n) for n in imports]
    count = len(names)
    desc_count = count if no_null else count + 1
    desc_size = 20 * desc_count
    pool = bytearray()
    offsets = {}
    for name in names:
        if name not in offsets:
            offsets[name] = len(pool)
            pool.extend(name + b"\x00")
    out = bytearray(desc_size)
    for i, name in enumerate(names):
        name_rva = base_vaddr + desc_size + offsets[name]
        struct.pack_into("<IIIII", out, i * 20, 0, 0, 0, name_rva, 0)
    out.extend(pool)
    return bytes(out), base_vaddr, desc_size


def _export_payload(export_names, base_vaddr):
    names = [n.encode("latin-1") if isinstance(n, str) else bytes(n) for n in export_names]
    count = len(names)
    funcs_off = 40
    names_off = funcs_off + 4 * count
    ords_off = names_off + 4 * count
    dll_off = ords_off + 2 * count
    dll = b"test.dll\x00"
    strings = bytearray(dll)
    name_offsets = []
    for name in names:
        name_offsets.append(dll_off + len(strings))
        strings.extend(name + b"\x00")
    out = bytearray(40)
    struct.pack_into(
        "<IIIHHIIIIII",
        out,
        0,
        0,
        0,
        0,
        0,
        base_vaddr + dll_off,
        1,
        count,
        count,
        base_vaddr + funcs_off,
        base_vaddr + names_off,
        base_vaddr + ords_off,
    )
    out.extend(b"\x00" * (4 * count))
    for off in name_offsets:
        out.extend(struct.pack("<I", base_vaddr + off))
    for i in range(count):
        out.extend(struct.pack("<H", i))
    out.extend(strings)
    return bytes(out), base_vaddr, len(out)


def build_pe(
    *,
    arch: str = "x86",
    sections=None,
    entry_rva: int = 0,
    imports=None,
    timestamp: int = 0x65432100,
    machine: int | None = None,
    opt_size: int | None = None,
    magic: int | None = None,
    export_names=None,
    import_rva_override: int | None = None,
    import_size_override: int | None = None,
    export_rva_override: int | None = None,
    export_size_override: int | None = None,
    nsects_override: int | None = None,
    file_len: int | None = None,
    pe_sig: bytes = b"PE\x00\x00",
    e_lfanew: int = 0x80,
    decoy_strings: bytes = b"",
    import_no_null: bool = False,
    raw_start: int = 0x400,
) -> bytes:
    is64 = arch in ("x64", "arm64")
    if machine is None:
        machine = MACHINE.get(arch, 0x014C)
    if opt_size is None:
        opt_size = 0xF0 if is64 else 0xE0
    if magic is None:
        magic = 0x20B if is64 else 0x10B

    if sections is None:
        sections = [(".text", b"\x00" * 0x40)]
    specs = []
    for item in sections:
        if isinstance(item, dict):
            specs.append(dict(item))
        else:
            specs.append({"name": item[0], "data": item[1]})

    need_rdata = imports is not None or export_names is not None or bool(decoy_strings)
    if need_rdata and not any(s["name"] == ".rdata" for s in specs):
        specs.append({"name": ".rdata", "data": b""})

    layout = []
    next_raw = raw_start
    bind_count = 0
    for i, spec in enumerate(specs):
        name = spec["name"]
        data = spec.get("data", b"")
        raw_size = spec.get("raw_size", len(data))
        vsize = spec.get("vsize", 0x1000 if name == ".bind" else len(data))
        if name == ".bind":
            default_vaddr = 0x3000 + 0x1000 * bind_count
            bind_count += 1
        elif name == ".rdata":
            default_vaddr = 0x2000
        else:
            default_vaddr = 0x1000 * (i + 1)
        vaddr = spec.get("vaddr", default_vaddr)
        raw_off = spec.get("raw_off", next_raw)
        layout.append(
            {
                "name": name,
                "data": data,
                "vsize": vsize,
                "vaddr": vaddr,
                "raw_size": raw_size,
                "raw_off": raw_off,
            }
        )
        next_raw = align(raw_off + raw_size)

    import_rva = import_size = 0
    export_rva = export_size = 0
    if need_rdata:
        rdata = next(s for s in layout if s["name"] == ".rdata")
        payload = bytearray()
        if export_names is not None:
            exp, export_rva, export_size = _export_payload(
                export_names, rdata["vaddr"] + len(payload)
            )
            payload.extend(exp)
        if imports is not None:
            imp, import_rva, import_size = _import_payload(
                imports, rdata["vaddr"] + len(payload), no_null=import_no_null
            )
            payload.extend(imp)
        payload.extend(decoy_strings)
        rdata["data"] = bytes(payload)
        if "raw_size" not in next((s for s in specs if s["name"] == ".rdata"), {}):
            rdata["raw_size"] = len(payload)
        if "vsize" not in next((s for s in specs if s["name"] == ".rdata"), {}):
            rdata["vsize"] = len(payload)

    if import_rva_override is not None:
        import_rva = import_rva_override
    if import_size_override is not None:
        import_size = import_size_override
    if export_rva_override is not None:
        export_rva = export_rva_override
    if export_size_override is not None:
        export_size = export_size_override

    max_end = raw_start
    for s in layout:
        if s["data"]:
            max_end = max(max_end, s["raw_off"] + len(s["data"]))
        else:
            max_end = max(max_end, s["raw_off"])
    blob = bytearray(max_end)

    blob[0:2] = b"MZ"
    struct.pack_into("<I", blob, 0x3C, e_lfanew)
    blob[e_lfanew : e_lfanew + 4] = pe_sig
    coff = e_lfanew + 4
    nsects = len(layout) if nsects_override is None else nsects_override
    struct.pack_into(
        "<HHIIIHH",
        blob,
        coff,
        machine,
        nsects,
        timestamp,
        0,
        0,
        opt_size,
        0x0102,
    )
    opt = coff + 20
    struct.pack_into("<H", blob, opt, magic)
    struct.pack_into("<I", blob, opt + 16, entry_rva)
    struct.pack_into("<I", blob, opt + 28, 0x00400000)
    struct.pack_into("<I", blob, opt + 32, 0x1000)
    struct.pack_into("<I", blob, opt + 36, 0x200)
    struct.pack_into("<I", blob, opt + 60, raw_start)
    dirs = opt + (112 if is64 else 96)
    if dirs + 16 <= len(blob):
        struct.pack_into("<II", blob, dirs, export_rva, export_size)
        struct.pack_into("<II", blob, dirs + 8, import_rva, import_size)

    table = opt + opt_size
    for i, s in enumerate(layout):
        rec = table + i * 40
        if rec + 40 > len(blob):
            break
        name = s["name"].encode("latin-1")[:8].ljust(8, b"\x00")
        blob[rec : rec + 8] = name
        struct.pack_into(
            "<IIII",
            blob,
            rec + 8,
            s["vsize"],
            s["vaddr"],
            s["raw_size"],
            s["raw_off"],
        )
        data = s["data"]
        if data and s["raw_off"] + len(data) <= len(blob):
            blob[s["raw_off"] : s["raw_off"] + len(data)] = data

    if file_len is not None:
        if file_len < len(blob):
            blob = blob[:file_len]
        else:
            blob.extend(b"\x00" * (file_len - len(blob)))
    return bytes(blob)


def stub_pe(
    *,
    magic: int = 0xC0DEC0DF,
    arch: str = "x86",
    signature: str = V3_X86_SIGNATURE,
    header_size: int = 0xF0,
    bind_offset: int = 0x10,
    imports=None,
    entry_rva: int = 0x3400,
    bind_size: int = 0x400,
    header_at: int | None = None,
) -> bytes:
    bind = bytearray(bind_size)
    if signature:
        planted = hexbytes(signature)
        bind[bind_offset : bind_offset + len(planted)] = planted
    if header_at is None:
        header_at = 0x400 - header_size
    if header_at >= 0 and header_at + header_size <= len(bind):
        plain = bytearray(header_size)
        struct.pack_into("<I", plain, 0, 0x12345678)
        struct.pack_into("<I", plain, 4, magic or 0xDEADBEEF)
        encoded = encode_stub_header(bytes(plain))
        bind[header_at : header_at + header_size] = encoded
    return build_pe(
        arch=arch,
        sections=[(".text", b"\x00" * 0x40), (".bind", bytes(bind))],
        entry_rva=entry_rva,
        imports=imports,
    )


def write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def make_pe_fixtures() -> None:
    PE_DIR.mkdir(parents=True, exist_ok=True)

    write(PE_DIR / "clean_x86.exe", build_pe())
    write(PE_DIR / "clean_x64.exe", build_pe(arch="x64", timestamp=0x60000000))
    write(PE_DIR / "arm64.exe", build_pe(arch="arm64"))
    write(PE_DIR / "unknown_machine.exe", build_pe(machine=0x01C0, timestamp=0x11111111))
    write(PE_DIR / "no_imports.exe", build_pe())

    write(
        PE_DIR / "api_x86.exe",
        build_pe(imports=["KERNEL32.dll", "STEAM_API.DLL"]),
    )
    write(
        PE_DIR / "api_client_x64.exe",
        build_pe(
            arch="x64",
            imports=["steam_api64.dll", "steamclient64.dll", "USER32.dll"],
        ),
    )
    write(PE_DIR / "client_only_x86.exe", build_pe(imports=["SteamClient.dll"]))
    write(
        PE_DIR / "imports_edge.exe",
        build_pe(
            imports=["StEaM_Api.DLL", "DLL_\xe9.dll", "winmm.dll"],
            decoy_strings=b"decoy.dll\x00",
        ),
    )
    write(
        PE_DIR / "imports_decoy.exe",
        build_pe(
            imports=["kernel32.dll"],
            decoy_strings=b"steam_api.dll\x00steam_api64.dll\x00steamclient.dll\x00",
        ),
    )
    write(
        PE_DIR / "imports_cap.exe",
        build_pe(imports=["a.dll"] * 512, import_no_null=True),
    )
    write(
        PE_DIR / "import_unmapped.exe",
        build_pe(import_rva_override=0x2000, import_size_override=0),
    )
    write(PE_DIR / "proxy_winmm.exe", build_pe(imports=["winmm.dll", "version.dll"]))
    write(PE_DIR / "proxy_version.exe", build_pe(imports=["VERSION.DLL"]))
    write(PE_DIR / "proxy_none.exe", build_pe(imports=["kernel32.dll"]))
    write(
        PE_DIR / "proxy_none_two.exe",
        build_pe(imports=["KERNEL32.dll", "user32.dll"]),
    )
    write(PE_DIR / "proxy_latin.exe", build_pe(imports=["DLL_\xc9.DLL"]))
    write(
        PE_DIR / "exports_x86.exe",
        build_pe(
            imports=["kernel32.dll"],
            export_names=["SteamAPI_Init", "SteamAPI_Shutdown", "SteamAPI_RestartAppIfNecessary"],
        ),
    )

    write(PE_DIR / "bad_tiny.bin", b"MZ" + b"\x00" * 10)
    write(PE_DIR / "bad_mz_3f.bin", b"MZ" + b"\x00" * 61)
    write(PE_DIR / "bad_nomz.bin", b"XX" + b"\x00" * 256)
    blob = bytearray(256)
    blob[0:2] = b"MZ"
    struct.pack_into("<I", blob, 0x3C, 0x80)
    blob[0x80:0x84] = b"PX\x00\x00"
    write(PE_DIR / "bad_lfanew_nosig.bin", bytes(blob))
    blob = bytearray(128)
    blob[0:2] = b"MZ"
    struct.pack_into("<I", blob, 0x3C, 0xFFFFFFF0)
    write(PE_DIR / "bad_lfanew_oob.bin", bytes(blob))
    write(PE_DIR / "bad_magic.bin", build_pe(magic=0x0999))
    write(PE_DIR / "trunc_opt.bin", build_pe(opt_size=1))
    write(PE_DIR / "trunc_opt2.bin", build_pe(file_len=153))
    write(PE_DIR / "trunc_section_table.bin", build_pe(nsects_override=20, file_len=512))

    write(PE_DIR / "bind_empty_x86.exe", build_pe(sections=[(".text", b"\x00" * 0x40), (".bind", b"")]))
    write(
        PE_DIR / "bind_overrun_x86.exe",
        build_pe(
            sections=[
                {"name": ".text", "data": b"\x00" * 0x40, "raw_off": 0x400, "raw_size": 0x40},
                {"name": ".bind", "data": b"", "raw_off": 0x400, "raw_size": 0x2000, "vsize": 0x2000},
            ],
            file_len=0x440,
        ),
    )
    write(
        PE_DIR / "bind_lookalike_x86.exe",
        stub_pe(magic=0, signature=V3_X86_SIGNATURE, header_size=0xB0, entry_rva=0, header_at=0x350),
    )
    write(
        PE_DIR / "bind_sig_no_magic_x86.exe",
        stub_pe(magic=0, signature=V3_X86_SIGNATURE, header_size=0xB0, entry_rva=0x3400, header_at=0x350),
    )
    write(PE_DIR / "bind_v1_x86.exe", stub_pe(signature=V1_SIGNATURE, entry_rva=0, header_size=0xB0, header_at=0x350))
    write(PE_DIR / "bind_v1_at310_x86.exe", stub_pe(signature=V1_SIGNATURE, bind_offset=0x310, entry_rva=0, header_size=0xB0, header_at=0x350))
    write(PE_DIR / "bind_v2_x86.exe", stub_pe(signature=V2_SIGNATURE, entry_rva=0, header_size=0xB0, header_at=0x350))
    write(PE_DIR / "bind_v21_x86.exe", stub_pe(signature=V21_SIGNATURE, entry_rva=0, header_size=0xB0, header_at=0x350))
    write(PE_DIR / "bind_v3_stub30_x86.exe", stub_pe(magic=0xC0DEC0DE, header_size=0xB0, entry_rva=0x3400, header_at=0x350))
    write(PE_DIR / "bind_v3_stub30d0_x86.exe", stub_pe(magic=0xC0DEC0DE, header_size=0xD0, entry_rva=0x3400, header_at=0x330))
    write(PE_DIR / "bind_v3_stub31_x86.exe", stub_pe(magic=0xC0DEC0DF, header_size=0xF0, entry_rva=0x3400, header_at=0x310))
    write(PE_DIR / "bind_v3_stub30_x64.exe", stub_pe(arch="x64", magic=0xC0DEC0DE, signature=V3_X64_SIGNATURE, header_size=0xB0, entry_rva=0x3400, header_at=0x350))
    write(PE_DIR / "bind_v3_stub31_x64.exe", stub_pe(arch="x64", magic=0xC0DEC0DF, signature=V3_X64_SIGNATURE, header_size=0xF0, entry_rva=0x3400, header_at=0x310))
    write(PE_DIR / "bind_v3_arch_mismatch.exe", stub_pe(arch="x64", magic=0xC0DEC0DE, signature=V3_X86_SIGNATURE, header_size=0xB0, entry_rva=0x3400, header_at=0x350))
    write(
        PE_DIR / "bind_two_x86.exe",
        build_pe(
            sections=[
                (".text", b"\x00" * 0x40),
                (".bind", (b"\x00" * 0x10 + hexbytes(V1_SIGNATURE)).ljust(0x400, b"\x00")),
                (".bind", stub_pe(magic=0xC0DEC0DE, header_size=0xB0, entry_rva=0x4400, header_at=0x350)[0x600:0xA00]),
            ],
            entry_rva=0x4400,
        ),
    )


def make_tree_fixtures() -> None:
    TREE_DIR.mkdir(parents=True, exist_ok=True)
    (TREE_DIR / "empty").mkdir(exist_ok=True)

    text = b"text\r\n"
    write(TREE_DIR / "single" / "app.exe", stub_pe(magic=0xC0DEC0DE, header_size=0xB0, imports=["steam_api.dll"]))
    write(TREE_DIR / "single" / "NOTES.EXE", build_pe(arch="x64"))
    write(TREE_DIR / "single" / "readme.txt", text)

    write(TREE_DIR / "game" / "Game.exe", build_pe(imports=["steam_api.dll"]))
    write(TREE_DIR / "game" / "TOOL.EXE", b"not a pe\r\n")
    write(TREE_DIR / "game" / "game.EXE.bak", text)
    write(TREE_DIR / "game" / "Steam_Api.dll", text)
    write(TREE_DIR / "game" / "steam_api64.dll", text)
    write(TREE_DIR / "game" / "steamclient.dll", text)
    write(TREE_DIR / "game" / "steam_api.txt", text)
    write(TREE_DIR / "game" / "steam_settings" / "steam_api.dll", text)
    write(TREE_DIR / "game" / "steam_settings" / "steam_api64.dll", text)
    write(TREE_DIR / "game" / "steam_settings" / "steamclient.dll", text)
    write(TREE_DIR / "game" / "bundle" / "steam_api.dll", text)
    write(TREE_DIR / "game" / "bundle" / "sub" / "steam_api.dll", text)
    write(TREE_DIR / "game" / "bundle" / "sub" / "steamclient64.dll", text)
    write(TREE_DIR / "game" / "nested" / "nested.exe", build_pe(arch="x64"))
    write(TREE_DIR / "game" / "nested" / "nested2" / "deep.exe", build_pe())
    write(TREE_DIR / "game" / "nested" / "nested2" / "steam_api64.dll", text)
    write(TREE_DIR / "game" / "nested" / "steam_api.dll", text)
    write(TREE_DIR / "game" / "nested" / "steamclient64.dll", text)
    write(TREE_DIR / "game" / "nested" / "steam_settings" / "steam_api.dll", text)

    write(TREE_DIR / "library" / "steam_api64.dll", text)
    write(TREE_DIR / "library" / "sub" / "steam_api.dll", text)
    write(TREE_DIR / "library" / "sub" / "deep" / "steam_api.dll", text)
    write(TREE_DIR / "library" / "sub" / "deep" / "steamclient64.dll", text)

    write(TREE_DIR / "quirks" / "steam_settings" / "one.dll", text)
    write(TREE_DIR / "quirks" / "steam_settings" / "sub" / "one.dll", text)
    write(TREE_DIR / "quirks" / "steam_settings" / "sub" / "deep" / "one.dll", text)
    write(TREE_DIR / "quirks" / "sub" / "one.dll", text)
    write(TREE_DIR / "quirks" / "sub" / "steam_settings" / "one.dll", text)
    write(TREE_DIR / "quirks" / "sub" / "steam_settings" / "deep" / "one.dll", text)

    write(TREE_DIR / "rootgame" / "root.exe", build_pe())
    write(TREE_DIR / "rootgame" / "steam_settings" / "steam_api.dll", text)
    write(TREE_DIR / "rootgame" / "steam_settings" / "steam_api64.dll", text)
    write(TREE_DIR / "rootgame" / "steam_settings" / "steamclient.dll", text)
    write(TREE_DIR / "rootgame" / "steam_settings" / "deep" / "steam_api.dll", text)
    write(TREE_DIR / "rootgame" / "steam_settings" / "deep" / "steamclient.dll", text)
    write(TREE_DIR / "rootgame" / "steam_settings" / "steam_settings" / "steam_api64.dll", text)


def p(name: str) -> dict:
    return {"$path": str(PE_DIR / name)}


def t(name: str) -> dict:
    return {"$path": str(TREE_DIR / name)}


def b(data: bytes) -> dict:
    return {"$bytes": list(data)}


def make_inputs() -> None:
    lines = []

    def add(fn, args, kwargs=None):
        item = {"fn": fn, "args": args}
        if kwargs:
            item["kwargs"] = kwargs
        lines.append(item)

    # parse_pattern
    for text in [
        "60 81 EC ?? ?? 6A",
        "60 81 ec ?? ?? 6a",
        "??",
        "?",
        "",
        "   ",
        "01\t02\n03",
        "01 02 03",
        "1",
        "123",
        "GG",
        "0x",
        "+1",
        "-0",
        "-1",
        "1_",
        "_1",
        "é",
        "éé",
        "ff 00",
        "FF 0a",
        "?a",
        "0x1",
    ]:
        add("parse_pattern", [text])

    # find_pattern
    add("find_pattern", [b(b"\xaa\xbb\xcc"), "BB CC"])
    add("find_pattern", [b(b"\x01\x02\x03\x04\x05"), "01 ?? 03 ?? 05"])
    add("find_pattern", [b(b"\x01\x02\x03\x04\x05"), "01 ?? 04 ?? 05"])
    add("find_pattern", [b(b"\x01\x02"), "FF EE"])
    add("find_pattern", [b(b"\x01"), "01 02 03 04"])
    add("find_pattern", [b(b"\x01\x02\x03"), ""])
    add("find_pattern", [b(b"\x00\x01\x02"), "?? 01 02"])
    add("find_pattern", [b(b"\x01\x02\x01\x02"), "01 02", 1])
    add("find_pattern", [b(b"\x01\x02\x01\x02"), "01 02"])
    add("find_pattern", [b(b"\x01\x02"), "02", -1])
    add("find_pattern", [b(b"\x01\x02"), "01", -5])
    add("find_pattern", [b(b"\x01\x02"), "02", 1])
    add("find_pattern", [b(b"\x01\x02"), "02", 2])
    add("find_pattern", [b(b"\x01\x02"), "02", 100])
    add("find_pattern", [b(b"\x01\x02"), "GG"])
    add("find_pattern", [b(b"\x01\x02"), "01 02"], {"start": 1})

    # steam_xor
    chain = struct.pack("<III", 0x11111111, 0x22222222, 0x33333333)
    add("steam_xor", [b(chain)])
    add("steam_xor", [b(chain), 0x11111111])
    add("steam_xor", [b(b"")])
    add("steam_xor", [b(b"\x01")])
    add("steam_xor", [b(b"\x01\x02\x03")])
    add("steam_xor", [b(b"\x01\x02\x03\x04")])
    add("steam_xor", [b(b"\x01\x02\x03\x04\x05")])
    add("steam_xor", [b(b"\x01\x02\x03\x04\x05\x06\x07")])
    add("steam_xor", [b(b"\x01\x02\x03\x04\x05\x06\x07\x08")])
    add("steam_xor", [b(b"\x01\x02\x03\x04\x05\x06\x07\x08\x09")])
    add("steam_xor", [b(b"\x01\x02\x03"), 0x12345678])
    add("steam_xor", [b(b"\x01\x02\x03\x04"), 0xFFFFFFFF])
    add("steam_xor", [b(b"\x01\x02\x03\x04"), 0x100000000])
    add("steam_xor", [b(b"\x01\x02\x03\x04"), -1])
    add("steam_xor", [b(chain)], {"key": 0x01020304})

    # steam_dlls
    api = {"$tuple": ["steam_api64.dll", "steam_api.dll"]}
    client = {"$tuple": ["steamclient64.dll", "steamclient.dll"]}
    both = {"$tuple": ["steam_api.dll", "steam_api64.dll", "steamclient.dll", "steamclient64.dll"]}
    one = {"$tuple": ["one.dll"]}
    for folder in ["game", "library", "quirks", "rootgame", "single", "empty"]:
        add("steam_dlls", [t(folder), api])
        add("steam_dlls", [t(folder), client])
    add("steam_dlls", [t("game"), both])
    add("steam_dlls", [t("game"), one])
    add("steam_dlls", [t("quirks"), one])
    add("steam_dlls", [t("game"), {"$tuple": []}])
    add("steam_dlls", [t("game"), ["steam_api.dll"]])
    add("steam_dlls", [t("game"), "steam_api.dll"])
    add("steam_dlls", [str(TREE_DIR / "game"), api])
    add("steam_dlls", [t("missing"), api])
    add("steam_dlls", [t("single/app.exe"), api])
    add("steam_dlls", [t("game"), {"$tuple": ["STEAM_API.DLL"]}])

    # proxy_target
    for name in [
        "proxy_winmm.exe",
        "proxy_version.exe",
        "proxy_none.exe",
        "proxy_none_two.exe",
        "proxy_latin.exe",
        "imports_edge.exe",
        "api_x86.exe",
        "clean_x86.exe",
        "bad_tiny.bin",
    ]:
        add("proxy_target", [p(name)])
    add("proxy_target", [str(PE_DIR / "proxy_winmm.exe")])
    add("proxy_target", [{"$path": str(PE_DIR / "missing.exe")}])
    add("proxy_target", [{"$path": str(PE_DIR)}])
    add("proxy_target", [{"$object": "PeFile", "attrs": {}}])

    # scan_exe
    for path in sorted(PE_DIR.iterdir()):
        add("scan_exe", [{"$path": str(path)}])
    add("scan_exe", [{"$path": str(PE_DIR / "missing.exe")}])
    add("scan_exe", [{"$path": str(PE_DIR)}])
    add("scan_exe", [str(PE_DIR / "clean_x86.exe")])

    # scan
    for folder in ["game", "library", "quirks", "rootgame", "single", "empty"]:
        add("scan", [t(folder)])
        add("scan", [t(folder)], {"recursive": False})
    add("scan", [str(TREE_DIR / "game")])
    add("scan", [t("missing")])
    add("scan", [t("single/app.exe")])
    add("scan", [t("single/readme.txt")])
    add("scan", [{"$path": str(PE_DIR)}])
    add("scan", [{"$path": str(PE_DIR)}], {"recursive": False})
    add("scan", [p("clean_x86.exe")])
    add("scan", [p("bad_tiny.bin")])
    add("scan", [p("missing.exe")])

    INPUTS.write_text(
        "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in lines),
        encoding="utf-8",
    )


def main() -> None:
    for folder in (PE_DIR, TREE_DIR):
        if folder.exists():
            shutil.rmtree(folder)
    make_pe_fixtures()
    make_tree_fixtures()
    make_inputs()
    print(f"wrote {len(list(PE_DIR.iterdir()))} PE fixtures, tree fixtures, and {INPUTS}")


if __name__ == "__main__":
    main()
