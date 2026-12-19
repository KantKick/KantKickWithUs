"""Reset engines-rs fixtures and write inputs.jsonl.

Run before record, diff and gate:
    python rust/engines-rs/fixtures/make_fixtures.py
"""

from __future__ import annotations

import json
import shutil
import struct
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
CRATE = HERE.parent
FIX = HERE / "work"
STUB_SRC = HERE / "stub.rs"
STUB_EXE = FIX / "steamless_stub.exe"


def write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def make_pe(machine: int, is64: bool, exports: list[str], imports: list[str]) -> bytes:
    opt_size = 0xF0 if is64 else 0xE0
    data = bytearray(0x400)
    data[0:2] = b"MZ"
    struct.pack_into("<I", data, 0x3C, 0x80)
    data[0x80:0x84] = b"PE\0\0"
    coff = 0x84
    struct.pack_into("<HHIIIHH", data, coff, machine, 1, 0, 0, 0, opt_size, 0x2022)
    opt = coff + 20
    magic = 0x20B if is64 else 0x10B
    struct.pack_into("<H", data, opt, magic)
    dirs = opt + (112 if is64 else 96)
    raw_off = 0x400
    vaddr = 0x1000
    table = opt + opt_size
    payload = bytearray()
    export_rva = 0
    export_size = 0
    import_rva = 0
    import_size = 0

    if exports:
        exp_at = len(payload)
        payload.extend(b"\0" * 40)
        name_rvas = []
        for name in exports:
            off = len(payload)
            payload.extend(name.encode("ascii") + b"\0")
            name_rvas.append(vaddr + off)
        while len(payload) % 4:
            payload.append(0)
        funcs_at = len(payload)
        for _ in exports:
            payload.extend(struct.pack("<I", 0x1000))
        names_at = len(payload)
        for rva in name_rvas:
            payload.extend(struct.pack("<I", rva))
        ords_at = len(payload)
        for i in range(len(exports)):
            payload.extend(struct.pack("<H", i))
        while len(payload) % 4:
            payload.append(0)
        dll_at = len(payload)
        payload.extend(b"fixture.dll\0")
        struct.pack_into(
            "<IIIHHIIIIII", payload, exp_at,
            0, 0, 0, 0, vaddr + dll_at, 1, len(exports), len(exports),
            vaddr + funcs_at, vaddr + names_at, vaddr + ords_at,
        )
        export_rva = vaddr + exp_at
        export_size = len(payload) - exp_at

    if imports:
        while len(payload) % 4:
            payload.append(0)
        imp_at = len(payload)
        count = len(imports) + 1
        payload.extend(b"\0" * (count * 20))
        for i, dll in enumerate(imports):
            off = len(payload)
            payload.extend(dll.encode("ascii") + b"\0")
            struct.pack_into("<IIIII", payload, imp_at + i * 20, 0, 0, 0, vaddr + off, 1)
        import_rva = vaddr + imp_at
        import_size = count * 20

    struct.pack_into("<II", data, dirs, export_rva, export_size)
    struct.pack_into("<II", data, dirs + 8, import_rva, import_size)
    sec = table
    data[sec:sec + 8] = b".rdata\0\0"
    struct.pack_into("<IIII", data, sec + 8, len(payload), vaddr, len(payload), raw_off)
    out = bytes(data) + bytes(payload)
    return out


def bad_pe(kind: str) -> bytes:
    if kind == "not":
        return b"not a pe"
    if kind == "sig":
        b = bytearray(0x80)
        b[0:2] = b"MZ"
        struct.pack_into("<I", b, 0x3C, 0x40)
        return bytes(b)
    good = make_pe(0x14C, False, ["X"], [])
    b = bytearray(good)
    if kind == "magic":
        struct.pack_into("<H", b, 0x98, 0x0999)
    elif kind == "opt":
        struct.pack_into("<H", b, 0x84 + 16, 1)
    return bytes(b)


def reset() -> None:
    if FIX.exists():
        shutil.rmtree(FIX)
    FIX.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["rustc", "--edition=2021", "-O", str(STUB_SRC), "-o", str(STUB_EXE)],
        check=True,
    )

    def steamless(name: str, cli: bool = True, plugins: bool = True, bad: bool = False) -> Path:
        d = FIX / name
        d.mkdir(parents=True, exist_ok=True)
        if cli:
            if bad:
                write(d / "Steamless.CLI.exe", b"not an executable\n")
            else:
                shutil.copyfile(STUB_EXE, d / "Steamless.CLI.exe")
        if plugins:
            (d / "Plugins").mkdir(parents=True, exist_ok=True)
            write(d / "Plugins" / "a.plugin", b"plugin\n")
        return d

    steamless("steamless_good")
    steamless("steamless_quiet")
    steamless("steamless_err")
    steamless("steamless_missing_cli", cli=False)
    steamless("steamless_missing_plugins", plugins=False)
    steamless("steamless_bad_exe", bad=True)

    dll32 = lambda exports, imports=(): make_pe(0x14C, False, list(exports), list(imports))
    dll64 = lambda exports, imports=(): make_pe(0x8664, True, list(exports), list(imports))

    good_api = ["SteamAPI_Init"]

    def gbe(name: str, settings=True, api=("SteamAPI_Init", "good"), api64=("SteamAPI_Init", "good")) -> Path:
        d = FIX / name
        d.mkdir(parents=True, exist_ok=True)
        if settings:
            (d / "steam_settings").mkdir(parents=True, exist_ok=True)
        for fname, spec, builder, default in (
            ("steam_api.dll", api, dll32, good_api),
            ("steam_api64.dll", api64, dll64, good_api),
        ):
            if spec[1] == "missing":
                continue
            if spec[1] == "bad":
                write(d / fname, bad_pe("not"))
            else:
                write(d / fname, builder(spec[0] if isinstance(spec[0], (list, tuple)) else default))
        return d

    gbe("gbe_good")
    gbe("gbe_no_settings", settings=False)
    gbe("gbe_missing64", api64=(None, "missing"))
    gbe("gbe_bad_pe", api=(None, "bad"))
    gbe("gbe_no_export", api=(["OtherExport"], "good"))

    proxy_exports = [
        "DllMain",
        "timeGetTime",
        "mciSendStringA",
        "GetFileVersionInfoA",
        "VerQueryValueA",
    ]

    def proxy(name: str, x86="good", x64="good") -> Path:
        d = FIX / name
        d.mkdir(parents=True, exist_ok=True)
        for arch, spec, builder, want64 in (("x86", x86, dll32, False), ("x64", x64, dll64, True)):
            if spec is None:
                continue
            if spec == "bad":
                write(d / arch / "coldloader-proxy.dll", bad_pe("magic"))
            elif spec == "wrong":
                write(d / arch / "coldloader-proxy.dll", dll64(proxy_exports) if not want64 else dll32(proxy_exports))
            elif isinstance(spec, list):
                write(d / arch / "coldloader-proxy.dll", builder(spec))
            else:
                write(d / arch / "coldloader-proxy.dll", builder(proxy_exports))
        return d

    proxy("proxy_good")
    proxy("proxy_missing_arch", x64=None)
    proxy("proxy_bad_pe", x86="bad")
    proxy("proxy_wrong_arch", x86="wrong")
    proxy("proxy_no_dllmain", x86=[n for n in proxy_exports if n != "DllMain"])
    proxy("proxy_no_markers", x86=["DllMain"])
    proxy("proxy_gap", x86=["DllMain", "timeGetTime", "GetFileVersionInfoA"])
    write(FIX / "proxy_gap" / "x64" / "coldloader-proxy.dll", dll64(proxy_exports))

    write(FIX / "native_good" / "winmm.dll", dll64(["timeGetTime", "mciSendStringA"]))
    write(FIX / "native_good" / "version.dll", dll64(["GetFileVersionInfoA", "VerQueryValueA"]))
    write(FIX / "native_gap" / "winmm.dll", dll64(["timeGetTime", "mciSendStringA", "ExtraExport", "AnotherGap"]))
    write(FIX / "native_gap" / "version.dll", dll64(["GetFileVersionInfoA", "VerQueryValueA"]))
    write(FIX / "native_missing" / "winmm.dll", dll64(["timeGetTime", "mciSendStringA"]))
    write(FIX / "native_partial" / "winmm.dll", dll64(["timeGetTime"]))
    write(FIX / "native_partial" / "version.dll", dll64(["GetFileVersionInfoA"]))
    write(FIX / "native_bad" / "winmm.dll", bad_pe("not"))
    write(FIX / "native_bad" / "version.dll", dll64(["GetFileVersionInfoA", "VerQueryValueA"]))

    def loader(name: str, x86="good", x64="good", ex86=None, ex64=None, stray=()) -> Path:
        d = FIX / name
        d.mkdir(parents=True, exist_ok=True)
        for arch, spec, builder, want64, exports in (("x86", x86, dll32, False, ex86), ("x64", x64, dll64, True, ex64)):
            if spec is None:
                continue
            if spec == "bad":
                write(d / arch / "coldloader.dll", bad_pe("sig"))
            elif spec == "wrong":
                write(d / arch / "coldloader.dll", dll64([], ["kernel32.dll"]) if not want64 else dll32([], ["kernel32.dll"]))
            elif isinstance(spec, list):
                write(d / arch / "coldloader.dll", builder(spec))
            else:
                write(d / arch / "coldloader.dll", builder(exports or [], ["kernel32.dll"]))
        for rel in stray:
            write(d / rel, b"stray\n")
        return d

    loader("loader_good")
    loader("loader_missing", x64=None)
    loader("loader_bad_pe", x86="bad")
    loader("loader_wrong", x86="wrong")
    loader("loader_imports")
    # Load with an extra imported DLL.
    write(FIX / "loader_imports" / "x86" / "coldloader.dll", dll32([], ["kernel32.dll", "user32.dll"]))
    write(FIX / "loader_imports" / "x64" / "coldloader.dll", dll64([], ["kernel32.dll"]))
    loader("loader_steam", ex86=["SteamAPI_Init"])
    loader("loader_steam_client", ex86=["ISteamClient"])
    loader("loader_stray", stray=["x86/other.dll", "x64/extra.dll"])


def path(p: Path) -> dict:
    return {"$path": str(p)}


def main() -> int:
    reset()
    w = FIX
    lines = [
        # directory resolvers
        {"fn": "steamless_dir", "args": []},
        {"fn": "steamless_dir", "args": [str(w / "steamless_good")]},
        {"fn": "steamless_dir", "args": ["relative/dir"]},
        {"fn": "steamless_dir", "args": [" "]},
        {"fn": "steamless_dir", "args": ["~/x"]},
        {"fn": "gbe_dir", "args": []},
        {"fn": "gbe_dir", "args": [str(w / "gbe_good")]},
        {"fn": "proxy_dir", "args": []},
        {"fn": "proxy_dir", "args": [str(w / "proxy_good")]},
        {"fn": "loader_dir", "args": []},
        {"fn": "loader_dir", "args": ["relative/loader"]},
        {"fn": "steamless_dir", "args": ["a", "b"]},
        # steamless readiness and runnable
        {"fn": "steamless_ready", "args": [path(w / "steamless_good")]},
        {"fn": "steamless_ready", "args": [str(w / "steamless_good")]},
        {"fn": "steamless_ready", "args": [path(w / "steamless_quiet")]},
        {"fn": "steamless_ready", "args": [path(w / "steamless_err")]},
        {"fn": "steamless_ready", "args": [path(w / "steamless_missing_cli")]},
        {"fn": "steamless_ready", "args": [path(w / "steamless_missing_plugins")]},
        {"fn": "steamless_ready", "args": [path(w / "no-such-dir")]},
        {"fn": "steamless_ready", "args": [""]},
        {"fn": "steamless_runnable", "args": [path(w / "steamless_good" / "Steamless.CLI.exe")]},
        {"fn": "steamless_runnable", "args": [path(w / "steamless_quiet" / "Steamless.CLI.exe")]},
        {"fn": "steamless_runnable", "args": [path(w / "steamless_err" / "Steamless.CLI.exe")]},
        {"fn": "steamless_runnable", "args": ["missing-cli.exe"]},
        {"fn": "steamless_runnable", "args": [path(w / "steamless_bad_exe" / "Steamless.CLI.exe")]},
        {"fn": "steamless_runnable", "args": [1]},
        # gbe_fork readiness
        {"fn": "gbe_ready", "args": []},
        {"fn": "gbe_ready", "args": [path(w / "gbe_good")]},
        {"fn": "gbe_ready", "args": [str(w / "gbe_good")]},
        {"fn": "gbe_ready", "args": [path(w / "gbe_no_settings")]},
        {"fn": "gbe_ready", "args": [path(w / "gbe_missing64")]},
        {"fn": "gbe_ready", "args": [path(w / "gbe_bad_pe")]},
        {"fn": "gbe_ready", "args": [path(w / "gbe_no_export")]},
        {"fn": "gbe_ready", "args": [path(w / "no-such-dir")]},
        {"fn": "gbe_ready", "args": [""]},
        {"fn": "gbe_ready", "args": [123]},
        # proxy readiness
        {"fn": "proxy_ready", "args": [path(w / "proxy_good")], "kwargs": {"native": path(w / "native_good")}},
        {"fn": "proxy_ready", "args": [str(w / "proxy_good")], "kwargs": {"native": path(w / "native_good")}},
        {"fn": "proxy_ready", "args": [path(w / "proxy_missing_arch")], "kwargs": {"native": path(w / "native_good")}},
        {"fn": "proxy_ready", "args": [path(w / "proxy_bad_pe")], "kwargs": {"native": path(w / "native_good")}},
        {"fn": "proxy_ready", "args": [path(w / "proxy_wrong_arch")], "kwargs": {"native": path(w / "native_good")}},
        {"fn": "proxy_ready", "args": [path(w / "proxy_no_dllmain")], "kwargs": {"native": path(w / "native_good")}},
        {"fn": "proxy_ready", "args": [path(w / "proxy_no_markers")], "kwargs": {"native": path(w / "native_good")}},
        {"fn": "proxy_ready", "args": [path(w / "proxy_good")], "kwargs": {"native": path(w / "native_gap")}},
        {"fn": "proxy_ready", "args": [path(w / "proxy_good")], "kwargs": {"native": path(w / "native_missing")}},
        {"fn": "proxy_ready", "args": [path(w / "proxy_good")], "kwargs": {"native": path(w / "native_bad")}},
        {"fn": "proxy_ready", "args": [path(w / "proxy_gap")], "kwargs": {"native": path(w / "native_good")}},
        {"fn": "proxy_ready", "args": [path(w / "proxy_gap")], "kwargs": {"native": path(w / "native_gap")}},
        {"fn": "proxy_ready", "args": [""]},
        {"fn": "proxy_ready", "args": [None]},
        # loader readiness
        {"fn": "loader_ready", "args": []},
        {"fn": "loader_ready", "args": [path(w / "loader_good")]},
        {"fn": "loader_ready", "args": [str(w / "loader_good")]},
        {"fn": "loader_ready", "args": [path(w / "loader_missing")]},
        {"fn": "loader_ready", "args": [path(w / "loader_bad_pe")]},
        {"fn": "loader_ready", "args": [path(w / "loader_wrong")]},
        {"fn": "loader_ready", "args": [path(w / "loader_imports")]},
        {"fn": "loader_ready", "args": [path(w / "loader_steam")]},
        {"fn": "loader_ready", "args": [path(w / "loader_steam_client")]},
        {"fn": "loader_ready", "args": [path(w / "loader_stray")]},
        {"fn": "loader_ready", "args": [path(w / "no-such-dir")]},
        {"fn": "loader_ready", "args": [""]},
        {"fn": "loader_ready", "args": [123]},
        # proxy gaps / unforwarded / unmeasurable
        {"fn": "proxy_gaps", "args": [path(w / "proxy_good"), "x86"], "kwargs": {"system": path(w / "native_good")}},
        {"fn": "proxy_gaps", "args": [path(w / "proxy_good"), "x64"], "kwargs": {"system": path(w / "native_good")}},
        {"fn": "proxy_gaps", "args": [path(w / "proxy_good"), "x86"], "kwargs": {"system": path(w / "native_gap")}},
        {"fn": "proxy_gaps", "args": [path(w / "proxy_good"), "x86"], "kwargs": {"system": path(w / "native_missing")}},
        {"fn": "proxy_gaps", "args": [path(w / "proxy_good"), "x86"], "kwargs": {"system": path(w / "native_partial")}},
        {"fn": "proxy_gaps", "args": [path(w / "proxy_good"), "x86"], "kwargs": {"system": path(w / "native_bad")}},
        {"fn": "proxy_gaps", "args": [path(w / "proxy_bad_pe"), "x86"], "kwargs": {"system": path(w / "native_good")}},
        {"fn": "proxy_gaps", "args": ["", "x86"]},
        {"fn": "proxy_unforwarded", "args": [path(w / "proxy_good"), "x86"]},
        {"fn": "proxy_unforwarded", "args": [path(w / "proxy_gap"), "x86"]},
        {"fn": "proxy_unforwarded", "args": [path(w / "proxy_gap"), "x64"], "kwargs": {"native": path(w / "native_gap")}},
        {"fn": "proxy_unforwarded", "args": [path(w / "proxy_good"), "x86"], "kwargs": {"native": path(w / "native_missing")}},
        {"fn": "proxy_unforwarded", "args": [path(w / "proxy_bad_pe"), "x86"], "kwargs": {"native": path(w / "native_good")}},
        {"fn": "proxy_unmeasurable", "args": [path(w / "proxy_good"), "x86"], "kwargs": {"native": path(w / "native_good")}},
        {"fn": "proxy_unmeasurable", "args": [path(w / "proxy_good"), "x86"], "kwargs": {"native": path(w / "native_missing")}},
        {"fn": "proxy_unmeasurable", "args": [path(w / "proxy_good"), "x86"], "kwargs": {"native": path(w / "native_bad")}},
        {"fn": "proxy_unmeasurable", "args": [path(w / "proxy_bad_pe"), "x86"], "kwargs": {"native": path(w / "native_good")}},
        {"fn": "proxy_unmeasurable", "args": ["", "x86"]},
        # describe and errors
        {"fn": "describe", "args": []},
        {"fn": "describe", "args": [1]},
    ]
    (CRATE / "inputs.jsonl").write_text(
        "\n".join(json.dumps(line, ensure_ascii=False) for line in lines) + "\n",
        encoding="utf-8",
    )
    print("engines-rs fixtures ready;", len(lines), "inputs")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
