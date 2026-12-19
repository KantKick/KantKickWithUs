import base64
import hashlib
import json
import shutil
import struct
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parents[1]
FIX = HERE / "fixtures"
sys.path.insert(0, str(ROOT))
import cdn  # noqa: E402

PAYLOAD = 0x71F617D0
METADATA = 0x1F4812BE
END = 0x32C415AB
KEY_HEX = "11" * 32
KEY = bytes.fromhex(KEY_HEX)


def varint(n):
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def f_var(num, n):
    return varint(num << 3) + varint(n)


def f_bytes(num, b):
    return varint((num << 3) | 2) + varint(len(b)) + b


def section(magic, body):
    return struct.pack("<II", magic, len(body)) + body


def aes_block(block, keys, sbox, shift, mul):
    state = [block[i] ^ keys[0][i] for i in range(16)]
    for r in range(1, 15):
        state = [sbox[b] for b in state]
        state = [state[shift[i]] for i in range(16)]
        if r != 14:
            out = []
            for col in range(4):
                a = state[col * 4 : col * 4 + 4]
                out.extend([
                    mul[a[0]][2] ^ mul[a[1]][3] ^ a[2] ^ a[3],
                    a[0] ^ mul[a[1]][2] ^ mul[a[2]][3] ^ a[3],
                    a[0] ^ a[1] ^ mul[a[2]][2] ^ mul[a[3]][3],
                    mul[a[0]][3] ^ a[1] ^ a[2] ^ mul[a[3]][2],
                ])
            state = out
        state = [state[i] ^ keys[r][i] for i in range(16)]
    return bytes(state)


def aes_ecb(data, key):
    cdn._AES._build_tables()
    sbox = cdn._AES._SBOX
    shift = cdn._SHIFT
    mul = cdn._AES._MUL
    keys = cdn._AES._expand(key)
    return b"".join(aes_block(data[i:i + 16], keys, sbox, shift, mul) for i in range(0, len(data), 16))


def aes_cbc(data, key, iv):
    prev = iv
    out = bytearray()
    for i in range(0, len(data), 16):
        block = bytes(data[i + j] ^ prev[j] for j in range(16))
        c = aes_ecb(block, key)
        out.extend(c)
        prev = c
    return bytes(out)


def encrypt_name(name):
    iv = b"0123456789abcdef"
    raw = name.encode("utf-8")
    pad = 16 - len(raw) % 16
    raw += bytes([pad]) * pad
    return base64.b64encode(aes_ecb(iv, KEY) + aes_cbc(raw, KEY, iv))


def sha(b):
    return hashlib.sha1(b).digest()


def mapping(name, size, digest, flags=0, link=None):
    body = f_bytes(1, name) + f_var(2, size)
    if flags:
        body += f_var(3, flags)
    if digest is not None:
        body += f_bytes(5, digest)
    if link is not None:
        body += f_bytes(7, link.encode())
    return f_bytes(1, body)


def manifest_bytes(depot, mid, payloads, encrypted=False, meta_override=None):
    payload = b"".join(payloads)
    if meta_override is not None:
        meta = meta_override
    else:
        meta = f_var(1, depot) + f_var(2, mid)
        if encrypted:
            meta += f_var(4, 1)
        meta += f_var(5, 123)
    return section(PAYLOAD, payload) + section(METADATA, meta) + struct.pack("<II", END, 0)


def write(path: Path, data: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def cleanup():
    for name in ["dest_ok", "dest_mixed", "dest_enc", "dest_empty", "pkg_ok", "empty_pkg"]:
        shutil.rmtree(FIX / name, ignore_errors=True)
    for name in ["pkg_ok.zip", "pkg_traversal.zip", "m_ok.zip", "m_ok_traversal.zip"]:
        (FIX / name).unlink(missing_ok=True)
    (FIX / "real_658621.manifest").write_bytes((ROOT / "real_658621.manifest").read_bytes())


cleanup()

ok_files = {
    "ok.txt": b"hello\n",
    "sub/deep.dat": bytes((i * 7) % 256 for i in range(100)),
}
mixed_files = {"good.txt": b"abc", "wrong.txt": b"abc", "wrongsize.txt": b"ab", "dup.txt": b"ok", "weird/name.txt": b"w"}
enc_files = {"secret/file.txt": b"top secret"}
for base, files in [("dest_ok", ok_files), ("dest_mixed", mixed_files), ("dest_enc", enc_files)]:
    for rel, data in files.items():
        write(FIX / base / rel, data)
write(FIX / "dest_ok/zero.bin", b"")
(FIX / "dest_ok/emptydir").mkdir(parents=True, exist_ok=True)
write(FIX / "dest_mixed/zw.bin", b"")
write(FIX / "dest_mixed/zok.bin", b"")
(FIX / "dest_empty").mkdir(parents=True, exist_ok=True)
write(FIX / "dest_empty/keep.txt", b"keep")
write(FIX / "empty_pkg/readme.txt", b"empty")

m_ok = manifest_bytes(
    9001, 9002,
    [
        mapping(b"ok.txt", len(ok_files["ok.txt"]), sha(ok_files["ok.txt"])),
        mapping(b"sub/deep.dat", len(ok_files["sub/deep.dat"]), sha(ok_files["sub/deep.dat"])),
        mapping(b"zero.bin", 0, sha(b"")),
        mapping(b"emptydir", 0, b"\x00" * 20),
        mapping(b"/abs/one.txt", 3, sha(b"one")),
        mapping(b"win\\path.txt", 3, sha(b"win")),
        mapping(b"skipdir/", 0, None),
        mapping(b"flaggeddir", 0, b"\x00" * 20, flags=0x800),
    ],
)
write(FIX / "dest_ok/abs/one.txt", b"one")
write(FIX / "dest_ok/win/path.txt", b"win")

m_mixed = manifest_bytes(
    9003, 9004,
    [
        mapping(b"good.txt", 3, sha(b"abc")),
        mapping(b"wrong.txt", 3, sha(b"abd")),
        mapping(b"wrongsize.txt", 3, sha(b"abc")),
        mapping(b"absent.txt", 4, sha(b"abcd")),
        mapping(b"empdir", 0, b"\x00" * 20),
        mapping(b"nested/missing", 0, b"\x00" * 20),
        mapping(b"zw.bin", 0, sha(b"x")),
        mapping(b"zok.bin", 0, sha(b"")),
        mapping(b"link.txt", 9, sha(b"anything"), link="good.txt"),
        mapping(b"dup.txt", 2, sha(b"no")),
        mapping(b"dup.txt", 2, sha(b"ok")),
        mapping(b"weird\\name.txt", 1, sha(b"w")),
    ],
)
m_enc = manifest_bytes(9005, 9006, [mapping(encrypt_name("secret/file.txt"), 10, sha(enc_files["secret/file.txt"]))], encrypted=True)
m_enc_plain_names = manifest_bytes(9007, 9008, [mapping(b"good.txt", 3, sha(b"abc"))], encrypted=True)
m_bad_meta = manifest_bytes(9003, 9004, [mapping(b"good.txt", 3, sha(b"abc"))], meta_override=b"\x80")
payload_only = section(PAYLOAD, mapping(b"good.txt", 3, sha(b"abc"))) + struct.pack("<II", END, 0)
payload_mixed = section(PAYLOAD, payloads := b"".join([
    mapping(b"good.txt", 3, sha(b"abc")),
    mapping(b"wrong.txt", 3, sha(b"abd")),
    mapping(b"absent.txt", 4, sha(b"abcd")),
]))

FIX.mkdir(parents=True, exist_ok=True)
real_658621 = (ROOT / "real_658621.manifest").read_bytes()
real_234 = (ROOT / "real_234.manifest").read_bytes()

with zipfile.ZipFile(FIX / "m_ok.zip", "w", zipfile.ZIP_DEFLATED) as z:
    z.writestr("0readme.txt", b"not the manifest")
    z.writestr("x.manifest", m_ok)
with zipfile.ZipFile(FIX / "m_mixed.zip", "w", zipfile.ZIP_DEFLATED) as z:
    z.writestr("z", m_mixed)
with zipfile.ZipFile(FIX / "bad.zip", "w") as z:
    z.writestr("z", b"not a zip? actually yes")
bad_zip = (FIX / "bad.zip").read_bytes()[:10]
(FIX / "bad.zip").unlink()

pkg = FIX / "pkg_ok"
lua = (
    "-- addappid(777,0,\"" + "22" * 32 + "\")\n"
    "addappid(658620)\n"
    f"addappid(9003,0,\"{KEY_HEX}\")\n"
    f"addappid(9001, 1, '{KEY_HEX}')\n"
    f"addappid(9005,0,\"{KEY_HEX}\") -- encrypted depot\n"
    "setManifestid(9001,\"9002\")\n"
)
write(pkg / "658620.lua", lua.encode())
write(pkg / "9001_9002.manifest", m_ok)
write(pkg / "9003_9004.manifest", m_mixed)
write(pkg / "9005_9006.manifest", m_enc)
write(pkg / "777_888.manifest", m_ok)
write(pkg / "5_6.manifest", b"not a manifest")
write(pkg / "notnamed.manifest", b"x")
with zipfile.ZipFile(FIX / "pkg_ok.zip", "w", zipfile.ZIP_DEFLATED) as z:
    z.writestr("658620.lua", lua.encode())
    z.writestr("9001_9002.manifest", m_ok)
    z.writestr("9003_9004.manifest", m_mixed)
with zipfile.ZipFile(FIX / "pkg_traversal.zip", "w") as z:
    z.writestr("658620.lua", lua.encode())
    z.writestr("../evil.txt", b"nope")


def b64(b):
    return {"$bytes": list(b)}


def path(p):
    return {"$path": str(p)}


dest_ok = FIX / "dest_ok"
dest_mixed = FIX / "dest_mixed"
dest_enc = FIX / "dest_enc"
dest_empty = FIX / "dest_empty"

lines = [
    {"fn": "check_depot", "args": [path(dest_ok), 9001, 9002, b64(m_ok), "", "m_ok"]},
    {"fn": "check_depot", "args": [path(dest_mixed), 9003, 9004, b64(m_mixed), "", "m_mixed"]},
    {"fn": "check_depot", "args": [path(dest_mixed), 9003, 9004, b64(m_mixed)]},
    {"fn": "check_depot", "args": [path(dest_empty), 9001, 9002, b64(m_ok), "zz" * 32, "wrong key ignored"]},
    {"fn": "check_depot", "args": [path(dest_enc), 9005, 9006, b64(m_enc), KEY_HEX, "enc"]},
    {"fn": "check_depot", "args": [path(dest_enc), 9005, 9006, b64(m_enc), "00" * 32, "enc wrong key"]},
    {"fn": "check_depot", "args": [path(dest_enc), 9005, 9006, b64(m_enc), "", "enc no key"]},
    {"fn": "check_depot", "args": [path(dest_enc), 9005, 9006, b64(m_enc), " " + KEY_HEX[:32] + "\t" + KEY_HEX[32:], "enc spaced key"]},
    {"fn": "check_depot", "args": [path(dest_mixed), 9007, 9008, b64(m_enc_plain_names), "", "enc flag plain names"]},
    {"fn": "check_depot", "args": [path(dest_mixed), 9003, 9004, b64(m_bad_meta), "", "bad metadata fallback"]},
    {"fn": "check_depot", "args": [path(dest_mixed), 9003, 9004, b64(payload_only), "", "payload only"]},
    {"fn": "check_depot", "args": [path(dest_mixed), 9003, 9004, b64(payload_mixed), "", "payload mixed no meta"]},
    {"fn": "check_depot", "args": [path(dest_ok), 9001, 9002, b64((FIX / "m_ok.zip").read_bytes()), "", "zip manifest"]},
    {"fn": "check_depot", "args": [path(dest_mixed), 9003, 9004, b64((FIX / "m_mixed.zip").read_bytes()), "", "zip z"]},
    {"fn": "check_depot", "args": [path(dest_mixed), 9003, 9004, b64(bad_zip), "", "bad zip"]},
    {"fn": "check_depot", "args": [path(dest_mixed), 9003, 9004, b64(b"PK\x03\x04garbage"), "", "bad zip pk"]},
    {"fn": "check_depot", "args": [path(dest_mixed), 9003, 9004, b64(real_658621), "", "real 658621"]},
    {"fn": "check_depot", "args": [path(dest_mixed), 234, 488462887721122399, b64(real_234), "", "real 234"]},
    {"fn": "check_depot", "args": [path(dest_mixed), 0, 0, b64(b""), "", ""]},
    {"fn": "check_depot", "args": [path(dest_mixed), 0, 0, b64(b"<html>nope</html>"), "", ""]},
    {"fn": "check_depot", "args": [path(dest_mixed), 0, 0, b64(b"\xd0\x17\xf6\x71\x01\x00\x00\x00\x00"), "", "truncated section"]},
    {"fn": "check_depot", "args": [path(dest_mixed), 0, 0, b64(section(PAYLOAD, b"") + section(METADATA, b"")), "", "empty payload"]},
    {"fn": "check_depot", "args": [path(dest_mixed), 0, 0, b64(section(METADATA, b"\x08\x01") + struct.pack("<II", END, 0)), "", "no payload"]},
    {"fn": "check_depot", "args": [path(dest_mixed), 0, 0, b64(section(PAYLOAD, f_bytes(1, b"\x08\x00")) + section(METADATA, f_var(1, 1))), "", "empty name mapping"]},
    {"fn": "check_depot", "args": [path(dest_mixed), 0, 0, b64(section(PAYLOAD, mapping(b"x", 1, b"")) + section(METADATA, f_var(1, 1))), "", "no sha"]},
]

ok_result = {
    "depot": 9001, "manifest": 9002, "total": 6, "present": 6, "correct": 6, "bytes": 112,
    "why": "", "source": "pkg/9001_9002.manifest",
    "wrong": [],
    "missing": [],
}
why_result = {"depot": 0, "manifest": 0, "why": "not a package", "source": ""}
rows_wrong = [{"$tuple": ["a" * 70 + "/file.txt", 5]}, {"$tuple": ["zero.bin", 0]}, {"$tuple": ["big.bin", 1234567890123]}]
rows_missing = [{"$tuple": [f"dir/f{i}.dat", i * 1000]} for i in range(17)]
big_result = {
    "depot": 9001, "manifest": 9002, "total": 25, "present": 20, "correct": 17,
    "bytes": {"$int": "100000000000000000000"}, "why": "", "source": "pkg.zip", "wrong": rows_wrong, "missing": rows_missing,
}
fail_result = {
    "depot": 9001, "manifest": 9002, "total": 2, "present": 1, "correct": 1, "bytes": 0,
    "why": "", "source": "", "wrong": [{"$tuple": ["bad", 0]}], "missing": [],
}
zero_result = {"depot": 1, "manifest": 2, "total": 0, "present": 0, "correct": 0, "bytes": 0}
weird_rows = {"depot": 1, "manifest": 2, "total": 1, "present": 1, "correct": 1, "bytes": 0, "wrong": [{"$tuple": ["onlyone"]}], "missing": []}


def obj(attrs):
    return {"$object": "Result", "attrs": attrs}


lines += [
    {"fn": "report", "args": [obj(ok_result)]},
    {"fn": "report", "args": [obj(why_result)]},
    {"fn": "report", "args": [obj(big_result)]},
    {"fn": "report", "args": [obj(fail_result)]},
    {"fn": "report", "args": [obj(zero_result)]},
    {"fn": "report", "args": [obj(weird_rows)]},
    {"fn": "report", "args": [{}]},
    {"fn": "report", "args": [None]},
    {"fn": "report", "args": [5]},
    {"fn": "report", "args": ["Result"]},
    {"fn": "report", "args": [[]]},
]

pkg_path = FIX / "pkg_ok"
lines += [
    {"fn": "from_package", "args": [path(dest_ok), str(pkg_path), 0]},
    {"fn": "from_package", "args": [path(dest_ok), str(pkg_path), 658620]},
    {"fn": "from_package", "args": [path(dest_mixed), str(pkg_path), 0]},
    {"fn": "from_package", "args": [path(dest_enc), str(pkg_path), 0]},
    {"fn": "from_package", "args": [path(dest_ok), str(FIX / "pkg_ok.zip"), 0]},
    {"fn": "from_package", "args": [path(dest_ok), str(FIX / "pkg_traversal.zip"), 0]},
    {"fn": "from_package", "args": [path(dest_ok), str(FIX / "empty_pkg"), 0]},
    {"fn": "from_package", "args": [path(dest_ok), str(pkg_path / "9001_9002.manifest"), 0]},
    {"fn": "from_package", "args": [path(dest_ok), str(pkg_path / "658620.lua"), 0]},
    {"fn": "from_package", "args": [path(dest_ok), str(FIX / "nonexistent-xyz"), 0]},
    {"fn": "from_package", "args": [path(dest_ok), "", 0]},
    {"fn": "from_package", "args": [path(dest_ok), ".", 0]},
    {"fn": "from_package", "args": [path(dest_ok), str(pkg_path), -5]},
    {"fn": "from_fixture", "args": [path(dest_empty)]},
    {"fn": "from_fixture", "args": [path(dest_ok)]},
    {"fn": "from_fixture", "args": [path(dest_mixed)]},
    {"fn": "from_fixture", "args": [path(FIX / "nonexistent-dest")]},
    {"fn": "from_fixture", "args": ["plain-string-dest"]},
]

(HERE / "inputs.jsonl").write_text(
    "\n".join(json.dumps(line, ensure_ascii=False) for line in lines) + "\n", encoding="utf-8"
)
print("wrote", len(lines), "rows")
