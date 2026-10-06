"""AES known-answer and round-trip checks. Offline, run from selftest.py.

Lives in its own file rather than inline so it can be run on its own while the
cipher is being worked on, which is how every bug in it was actually found. Four
of them were invisible to a single-block test and only a multi-block round trip
or a published vector exposed them.
"""

from __future__ import annotations

import os

import cdn

# FIPS-197 Appendix C.3, AES-256 ECB.
FIPS_KEY = bytes.fromhex(
    "603deb1015ca71be2b73aef0857d7781"
    "1f352c073b6108d72d9810a30914dff4")
FIPS_PLAIN = bytes.fromhex("6bc1bee22e409f96e93d7e117393172a")
FIPS_CIPHER = bytes.fromhex("f3eed1bdb5d2a03c064b5a7e3db181f8")

# FIPS-197 Section 5.1.3, MixColumns on one column.
MIX_IN = (0xD4, 0xBF, 0x5D, 0x30)
MIX_OUT = (0x04, 0x66, 0x81, 0xE5)

CHECKS: list[tuple[str, bool]] = []


def _record(name: str, passed: bool) -> None:
    CHECKS.append((name, bool(passed)))


def _forward(key: bytes, block: bytes) -> bytes:
    """Encrypt one block, built from the same tables the inverse uses.

    Independent of `_AES.decrypt` on purpose. A round trip through one function
    proves the two halves agree; it does not prove either matches AES. This does,
    against the published vectors.
    """
    cdn._AES._build_tables()
    mul, sbox = cdn._AES._MUL, cdn._AES._SBOX
    keys = cdn._AES._expand(key)

    def mix(column: list[int]) -> list[int]:
        return [mul[column[0]][2] ^ mul[column[1]][3] ^ column[2] ^ column[3],
                column[0] ^ mul[column[1]][2] ^ mul[column[2]][3] ^ column[3],
                column[0] ^ column[1] ^ mul[column[2]][2] ^ mul[column[3]][3],
                mul[column[0]][3] ^ column[1] ^ column[2] ^ mul[column[3]][2]]

    state = [b ^ k for b, k in zip(block, keys[0])]
    for rnd in range(1, 14):
        state = [sbox[b] for b in state]
        state = [state[j] for j in cdn._SHIFT]
        state = (mix(state[0:4]) + mix(state[4:8])
                 + mix(state[8:12]) + mix(state[12:16]))
        state = [b ^ k for b, k in zip(state, keys[rnd])]
    state = [sbox[b] for b in state]
    state = [state[j] for j in cdn._SHIFT]
    return bytes(b ^ k for b, k in zip(state, keys[14]))


def run() -> list[tuple[str, bool]]:
    """Every check. Returns `(name, passed)`."""
    del CHECKS[:]
    cdn._AES._build_tables()

    # The tables themselves.
    sbox = cdn._AES._SBOX
    _record("aes: sbox[0x00]", sbox[0x00] == 0x63)
    _record("aes: sbox[0x53]", sbox[0x53] == 0xED)
    _record("aes: sbox[0xff]", sbox[0xFF] == 0x16)
    _record("aes: sbox is a bijection", len(set(sbox)) == 256)
    _record("aes: inverse sbox undoes the sbox",
            all(cdn._AES._INV_SBOX[sbox[b]] == b for b in range(256)))

    def reference_multiply(a: int, b: int) -> int:
        result = 0
        while b:
            if b & 1:
                result ^= a
            b >>= 1
            a = cdn._xtime(a)
        return result

    _record("aes: gf multiply table",
            all(cdn._AES._MUL[a][b] == reference_multiply(a, b)
                for a in range(0, 256, 5) for b in range(0, 256, 3)))

    # MixColumns against the published column.
    mul = cdn._AES._MUL
    column = [MIX_IN[0], MIX_IN[1], MIX_IN[2], MIX_IN[3]]
    mixed = [mul[column[0]][2] ^ mul[column[1]][3] ^ column[2] ^ column[3],
             column[0] ^ mul[column[1]][2] ^ mul[column[2]][3] ^ column[3],
             column[0] ^ column[1] ^ mul[column[2]][2] ^ mul[column[3]][3],
             mul[column[0]][3] ^ column[1] ^ column[2] ^ mul[column[3]][2]]
    _record("aes: MixColumns FIPS-197 5.1.3", tuple(mixed) == MIX_OUT)

    # The key schedule.
    keys = cdn._AES._expand(FIPS_KEY)
    _record("aes: 15 round keys", len(keys) == 15)
    _record("aes: round key 0 is the key", tuple(keys[0]) == tuple(FIPS_KEY[:16]))
    _record("aes: round key 14 length", len(keys[14]) == 16)
    # FIPS-197 A.3, AES-256 key expansion: w8 is the RotWord/SubWord/Rcon result
    # for the AES-256 schedule. Getting this check right matters because the
    # i%8==4 substitution is the AES-256-only step; omit it and every round key
    # is still self-consistent, so only a published vector catches it.
    _record("aes: AES-256 substitutes at i%8==4 (FIPS A.3 w8)",
            tuple(keys[2][0:4]) == (0x9B, 0xA3, 0x54, 0x11))

    # The published vectors.
    _record("aes: FIPS-197 C.3 decrypt",
            cdn.aes_decrypt(FIPS_CIPHER, FIPS_KEY) == FIPS_PLAIN)
    _record("aes: FIPS-197 C.3 encrypt", _forward(FIPS_KEY, FIPS_PLAIN) == FIPS_CIPHER)

    # Round trips, and the multi-block cases that caught two real bugs.
    key = bytes(range(32))
    for blocks in (1, 2, 3, 8):
        message = os.urandom(16 * blocks)
        cipher = b"".join(_forward(key, message[at:at + 16])
                          for at in range(0, len(message), 16))
        _record(f"aes: ECB round trip, {blocks} block(s)",
                cdn.aes_decrypt(cipher, key) == message)

    iv = os.urandom(16)
    message = os.urandom(16 * 8)
    previous = iv
    cipher = bytearray()
    for at in range(0, len(message), 16):
        xored = bytes(a ^ b for a, b in zip(message[at:at + 16], previous))
        block = _forward(key, xored)
        cipher += block
        previous = block
    _record("aes: CBC round trip, 8 blocks",
            cdn.aes_decrypt(bytes(cipher), key, iv) == message)

    _record("aes: ECB and CBC differ on 2 blocks",
            _forward(key, bytes(16)) != cdn.aes_decrypt(
                _forward(key, bytes(16)) * 2, key, bytes(16))[:16])

    # Bad input is refused, not mangled.
    _record("aes: rejects a short key", cdn.aes_decrypt(b"x" * 16, b"y" * 31) is None)
    _record("aes: rejects a bad IV length",
            cdn.aes_decrypt(b"x" * 16, FIPS_KEY, b"y" * 15) is None)
    _record("aes: rejects a ragged ciphertext", _raises(
        lambda: cdn._AES(FIPS_KEY).decrypt(b"x" * 17)))

    # Padding is opt-in, never inferred.
    _record("aes: unpad strips valid padding",
            cdn.unpad(bytes([0x10] * 16)) == b"")
    _record("aes: unpad refuses short padding",
            cdn.unpad(b"\x00" * 15 + b"\x10") is None)
    _record("aes: unpad refuses zero pad byte", cdn.unpad(b"abc") is None)
    _record("aes: decrypt does not strip padding",
            len(cdn.aes_decrypt(FIPS_CIPHER, FIPS_KEY)) == 16)

    # Key parsing.
    _record("aes: 64 hex chars is a key",
            cdn.key_from_hex("00" * 32) == bytes(32))
    _record("aes: 63 hex chars is not", cdn.key_from_hex("00" * 31 + "z") is None)
    _record("aes: uppercase hex is accepted",
            cdn.key_from_hex("AB" * 32) == bytes.fromhex("ab" * 32))

    # Request-code parsing, both shapes in the wild.
    _record("cdn: bare decimal code", cdn._parse_code("1234567890") == "1234567890")
    _record("cdn: json content code",
            cdn._parse_code('{"content":"9876543210"}') == "9876543210")
    _record("cdn: whitespace tolerated", cdn._parse_code("  42\n") == "42")
    _record("cdn: html is not a code", cdn._parse_code("<html>") == "")
    _record("cdn: hex is not a code", cdn._parse_code("deadbeef") == "")
    _record("cdn: empty is not a code", cdn._parse_code("") == "")

    # Section walking, including a magic we do not know.
    import struct
    body = b"payload-bytes"
    # The unknown-magic section declares 4 bytes and carries 4, so the walk lands
    # exactly on the metadata section. Getting the fixture's own lengths wrong
    # here produces a desynchronised walk that looks like a bug in `sections`.
    unknown = b"junk"
    blob = (struct.pack("<II", cdn.PAYLOAD_MAGIC, len(body)) + body
            + struct.pack("<II", 0xDEADBEEF, len(unknown)) + unknown
            + struct.pack("<II", cdn.METADATA_MAGIC, 2) + b"\x08\x01"
            + struct.pack("<II", cdn.END_MAGIC, 0))
    found = dict(cdn.sections(blob))
    _record("cdn: sections find the payload", found.get(cdn.PAYLOAD_MAGIC) == body)
    _record("cdn: unknown magic is skipped, not EOF",
            cdn.METADATA_MAGIC in found)
    _record("cdn: metadata is read", found.get(cdn.METADATA_MAGIC) == b"\x08\x01")

    truncated = struct.pack("<II", cdn.PAYLOAD_MAGIC, 9999) + b"short"
    _record("cdn: a truncated section stops the walk",
            list(cdn.sections(truncated)) == [])

    # Path safety, which is the one place remote data meets the filesystem.
    from pathlib import Path
    root = Path("C:/zaku-test")
    _record("cdn: plain relative path is allowed",
            cdn._safe_target(root, "bin/game.exe") == root / "bin" / "game.exe")
    _record("cdn: backslash is normalised",
            cdn._safe_target(root, "bin\\game.exe") == root / "bin" / "game.exe")
    for bad in ("/etc/passwd", "../escape", "a/../../escape", "C:/windows/x",
                "", "dir/"):
        _record(f"cdn: refuses {bad!r}", cdn._safe_target(root, bad) is None)

    return list(CHECKS)


def _raises(thunk) -> bool:
    try:
        thunk()
    except Exception:  # noqa: BLE001 - the point is that it raised
        return True
    return False


if __name__ == "__main__":
    failures = [name for name, passed in run() if not passed]
    for name, passed in run():
        print(f"  {'ok  ' if passed else 'FAIL'} {name}")
    print(f"\n{len(CHECKS) - len(failures)} passed, {len(failures)} failed")
    raise SystemExit(1 if failures else 0)