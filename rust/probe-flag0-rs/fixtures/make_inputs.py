import base64
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
import cdn  # noqa: E402


def enc(bb):
    return base64.b64encode(bb).decode("ascii")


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


def field(num, wire, payload):
    if wire == 2:
        return varint((num << 3) | 2) + varint(len(payload)) + payload
    return varint((num << 3) | wire) + varint(payload)


def aes_encrypt_block(block, keys, rnd_keys, sbox, shift, mul):
    state = [block[i] ^ keys[0][i] for i in range(16)]
    for r in range(1, 15):
        state = [sbox[b] for b in state]
        state = [state[shift[i]] for i in range(16)]
        if r != 14:
            out = []
            for col in range(4):
                a = state[col * 4 : col * 4 + 4]
                out.extend(
                    [
                        mul[a[0]][2] ^ mul[a[1]][3] ^ a[2] ^ a[3],
                        a[0] ^ mul[a[1]][2] ^ mul[a[2]][3] ^ a[3],
                        a[0] ^ a[1] ^ mul[a[2]][2] ^ mul[a[3]][3],
                        mul[a[0]][3] ^ a[1] ^ a[2] ^ mul[a[2]][2] * 0 ^ mul[a[3]][2],
                    ]
                )
            state = out
        state = [state[i] ^ keys[r][i] for i in range(16)]
    return bytes(state)


def aes_ecb(data, key):
    cdn._AES._build_tables()
    sbox = cdn._AES._SBOX
    shift = cdn._SHIFT
    mul = cdn._AES._MUL
    keys = cdn._AES._expand(key)
    return b"".join(
        aes_encrypt_block(data[at : at + 16], keys, None, sbox, shift, mul)
        for at in range(0, len(data), 16)
    )


def aes_cbc(data, key, iv):
    prev = iv
    out = bytearray()
    for at in range(0, len(data), 16):
        block = bytes(data[at + i] ^ prev[i] for i in range(16))
        c = aes_ecb(block, key)
        out.extend(c)
        prev = c
    return bytes(out)


def encrypt_name(name, key):
    iv = b"0123456789abcdef"
    iv_ct = aes_ecb(iv, key)
    raw = name.encode("utf-8")
    pad = 16 - (len(raw) % 16)
    raw = raw + bytes([pad]) * pad
    body = aes_cbc(raw, key, iv)
    return enc(iv_ct + body)


KEY_HEX = "11" * 32
KEY = bytes.fromhex(KEY_HEX)
names = ["dir/file one.txt", "a\\b.txt", "/root.txt", "quote's.txt", "Ünïcödé/日本語.txt"]
payload = b""
for name in names:
    blob = encrypt_name(name, KEY).encode("ascii")
    payload += field(1, 2, field(1, 2, blob) + field(2, 0, 100))
# a directory record that must be skipped
dblob = encrypt_name("skipme/", KEY).encode("ascii")
payload += field(1, 2, field(1, 2, dblob) + field(3, 0, 0x800))

raw658621 = (ROOT / "real_658621.manifest").read_bytes()
plain_payload = next(body for magic, body in cdn.sections(raw658621) if magic == cdn.PAYLOAD_MAGIC)

lines = [
    {"fn": "try_key", "args": [{"$bytes": list(plain_payload)}, "00" * 32, "plain real", False]},
    {"fn": "try_key", "args": [{"$bytes": list(plain_payload)}, "00" * 32, "plain real enc", True]},
    {"fn": "try_key", "args": [{"$bytes": list(payload)}, KEY_HEX, "encrypted", True]},
    {"fn": "try_key", "args": [{"$bytes": list(payload)}, "00" * 32, "wrong key", True]},
    {"fn": "try_key", "args": [{"$bytes": list(payload)}, KEY_HEX, "encrypted as plain", False]},
    {"fn": "try_key", "args": [{"$bytes": list(payload)}, "zz" * 32, "bad hex", True]},
    {"fn": "try_key", "args": [{"$bytes": list(payload)}, "11" * 30 + " " * 4, "short via spaces", True]},
    {"fn": "try_key", "args": [{"$bytes": []}, KEY_HEX, "empty", True]},
]
out = Path(__file__).resolve().parents[1] / "inputs.jsonl"
out.write_text("\n".join(json.dumps(line, ensure_ascii=False) for line in lines) + "\n", encoding="utf-8")
print("wrote", out, len(lines))
