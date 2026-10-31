r"""Reading depot manifests. The *transfer* is a subprocess; see `fetch.py`.

**What this module does.** Fetches a manifest for one build (from a provider's
sidecar or from a mirror), parses it, and reports the file listing: how many
files, how many bytes, which paths. That is enough to answer every question a
person has *before* spending anything -- is this the build I asked for, how big
is it, what is in it.

**What it does not do, and why not.** It does not fetch chunks. A chunk needs a
CDN auth token, and only a Steam CM session can issue one; DepotDownloaderMod
reaches the same wall and the updated SFF fork documents it explicitly:

    # CDNClient() blocks on CM round-trips (server list + licenses).
    # Steam now refuses manifest requests from clients that don't own
    # the depot, so an anonymous login just stalls here - this path is dead.

An earlier version of this module built chunk URLs from
`steampipe.akamaized.net/depot/<d>/manifest/<m>/5/<code>` and looked as though it
worked. That URL 404s, and not because of a typo: manifests are fetched over
SteamKit2's TCP content protocol with a CM-issued token, and a request code
without one is a bare number. The code that guessed has been deleted rather than
left as a fallback, because a fallback that cannot work is a trap.

So the division of labour is: this module for manifests and listings, and
`depotdownloader.download_depot()` for the bytes.

**Still here because it is correct and useful:** AES-256 with no dependencies,
verified against FIPS-197 and SP800-38A in `aes_check.py`; the container format;
and `decompress()`, which unpacks depot *content* when a listing has to be
measured against something real.

The format, from `manifest.py` and the parts it deliberately does not read:

    file  := [u32 magic][u32 length][payload] ... [u32 EOF_MAGIC][u32 0]

    PAYLOAD_MAGIC   0x71F617D0   per-file records: size, path hash, chunk hashes
    METADATA_MAGIC  0x1F4812BE   depot id, gid, filenames-encrypted, size-on-disk
    SIGNATURE_MAGIC 0x1B81B817   RSA signature over the payload
    END_MAGIC       0x32C415AB

`manifest.py` stops at the four scalars in the metadata section and leaves the
file list alone, for a reason worth repeating here because this module depends on
it: two parsers of one format disagree eventually, and the disagreement surfaces
as a wrong file count rather than as a parse error. `manifest.py` is the header
reader. This is the payload reader. Neither re-implements the other's half.

**The payload is plain protobuf.** Not encrypted, not compressed, and with no IV
prefix. Two earlier assumptions here were wrong and both failed silently: skipping
16 bytes as an AES-encrypted IV threw away the start of the first mapping, and
running the section through the decompressor did nothing because there is no
`VZa` header. Together they meant the depot key was never consulted, so a correct
key and a wrong one produced byte-identical output -- a test that could not fail.

A manifest is a flat run of `[uint32 magic][uint32 length][payload]` sections.
Unknown magics are skipped rather than treated as end-of-file, since Valve adds
sections and stopping early would read as "this build is corrupt".

**Encrypted filenames are the one place the depot key appears in a manifest.**
When `filenames_encrypted` is set, each path is
`base64(AES-256-ECB(key, iv_ciphertext) ‖ AES-256-CBC(key, iv, body))` behind a
PKCS#7 check -- the key is needed twice, and a wrong one fails the padding rather
than producing an obvious error.

That construction is also an **oracle**, which is how the `0`/`1` flag on
`addappid` was settled: decrypt every path with a candidate key, and a correct key
yields all of them while `0`*64 yields none. Measured across thirteen real
filename-encrypted depots in `probe_flag0.py`. Both flags carry a depot key.

**Resuming is decided by content, never by file size.** Depot files are
preallocated at full size, so "the file exists" and "the file is the right size"
are both worthless as evidence. Zakuro's README records the concrete cost of
getting this wrong: 284 MB of holes reported as 271.5 MB downloaded, shipped, and
deleted. `_verify` SHA-1s a file before deciding it is done.

**Failures are named, never raised.** A mirror that 404s, a manifest for the
wrong build, a depot no mirror has -- outcomes, not crashes, and the wording is
the diagnosis. A manifest that disagrees with the depot and manifest it was
requested for is *refused*, because fetching it would be a successful download of
a build nobody asked for.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import lzma
import struct
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable

import log
import manifest as manifest_mod

PAYLOAD_MAGIC = 0x71F617D0
METADATA_MAGIC = 0x1F4812BE
SIGNATURE_MAGIC = 0x1B81B817
END_MAGIC = 0x32C415AB

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"

# A manifest is ~140 KB and the mirror is overseas half the time; 120s is a
# ceiling, not an expectation. The default timeout for every HTTP call here.
MIRROR_TIMEOUT = 120

# The longest a `429` is ever waited out. A service that documents a rate
# limit says how long in `Retry-After`, and honouring it is the difference
# between "at capacity" and "not reachable" -- but a caller here is a guest
# on somebody else's budget with a cache and two other routes to try, so the
# wait is bounded rather than taken at its word. ManifestDeX's own documented
# limit is 60 requests a minute; five seconds covers a queue of a few while
# making "wait an hour, do not come back" cost five seconds, not an hour.
RETRY_AFTER_CAP = 5

# Compression containers. Valve changed from LZMA1 to Zstd and both are in the
# wild depending on depot age. Kept because `decompress()` is used on depot
# *content*, which this module can still describe even though it does not fetch.
LZMA_MAGIC = b"VZa"
ZSTD_MAGIC = b"VSZ"
_VZ = b"zv"
_VSZ = b"zsv"


class Refused(RuntimeError):
    """Steam or a mirror declined. The message is the answer, not a summary."""


# ------------------------------------------------------------------ sections

def sections(data: bytes) -> Iterable[tuple[int, bytes]]:
    """`(magic, payload)` for each section, unknown magics skipped.

    Skipping rather than stopping matters: the payload section is the largest
    part and can arrive after a section a future build introduces. Treating an
    unrecognised magic as end-of-file would truncate a manifest that is otherwise
    perfectly readable, which reads as "this build is corrupt" when it is not.
    """
    at = 0
    total = len(data)
    while at + 8 <= total:
        magic, length = struct.unpack_from("<II", data, at)
        at += 8
        if magic == END_MAGIC:
            return
        if length > total - at:
            return
        if magic in (PAYLOAD_MAGIC, METADATA_MAGIC, SIGNATURE_MAGIC):
            yield magic, data[at:at + length]
        at += length


def _varint(data: bytes, at: int) -> tuple[int, int]:
    """A protobuf varint. `(value, next_offset)`, or `(-1, at)` if truncated."""
    result = 0
    shift = 0
    while at < len(data) and shift < 70:
        byte = data[at]
        at += 1
        result |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return result, at
        shift += 7
    return -1, at


def _skip(data: bytes, at: int, wire: int) -> int:
    """Step over one protobuf field we do not want. `-1` if it cannot be."""
    if wire == 0:
        _, at = _varint(data, at)
        return at
    if wire == 1:
        return at + 8
    if wire == 5:
        return at + 4
    if wire == 2:
        length, at = _varint(data, at)
        return at + length if length >= 0 else -1
    return -1


def _strings(data: bytes) -> list[str]:
    """Every length-delimited field in the payload, as text.

    The payload section holds one record per file and, for an encrypted-filenames
    depot, one per directory. Both are protobuf-encoded; reading them as "all the
    strings" is deliberately tolerant of Valve adding fields, where a positional
    parser would break on the next build and report a wrong file count.
    """
    out: list[str] = []
    at = 0
    while at < len(data):
        key, at = _varint(data, at)
        if key < 0:
            break
        wire = key & 7
        if wire == 2:
            length, at = _varint(data, at)
            if length < 0 or at + length > len(data):
                break
            out.append(data[at:at + length])
            at += length
        else:
            at = _skip(data, at, wire)
            if at < 0:
                break
    return out


# ----------------------------------------------------------------- crypto

def aes_decrypt(data: bytes, key: bytes, iv: bytes = b"") -> bytes | None:
    """AES-256-CBC, or AES-256-ECB when no IV is given.

    Pure stdlib. `cryptography` and `pycryptodome` are both obvious answers and
    both mean a dependency plus a build step on the platforms this has to run on,
    which is the same reason the rest of the tool is stdlib-only.

    **No padding is stripped.** A depot file's length comes from the manifest, and
    the last data byte is as likely to be a real byte as a length -- so the
    caller truncates to the size the manifest promised. Stripping on a guess
    truncates every file whose length is an exact multiple of 16.

    Returns None rather than raising. A wrong key is an expected outcome here --
    it is what a content hash used as a depot key looks like -- and the caller's
    response is to say so, not to unwind.
    """
    if len(key) != 32:
        return None
    if iv and len(iv) != 16:
        log.warn(f"an AES IV is 16 bytes; this one is {len(iv)}")
        return None
    try:
        return _AES(key, iv).decrypt(data)
    except _CryptoError as exc:
        log.warn(f"AES decryption failed: {exc}")
        return None


class _CryptoError(Exception):
    """Padding or length failure inside the cipher. Not a bug, a wrong key."""


def _xtime(value: int) -> int:
    """Multiply by 2 in GF(2^8): shift, and reduce when the top bit went out."""
    return ((value << 1) ^ 0x1B) & 0xFF if value & 0x80 else (value << 1) & 0xFF


class _AES:
    """AES-256 in ECB or CBC, built from the FIPS-197 tables.

    Written out rather than imported so the tool has no dependencies. Performance
    is adequate and unremarkable: a depot is decrypted in 16-byte blocks across a
    worker pool, and the network is the bottleneck by a wide margin.
    """

    # `_MUL[a][b]` is a*b in GF(2^8), built once at class setup. The full 256x256
    # table is 64 KB of ints and takes the multiply out of the inner loop entirely;
    # the alternative, `_xtime` chains per byte, is measurably slower and no
    # clearer.
    _MUL: tuple[tuple[int, ...], ...] = ()

    _SBOX: tuple[int, ...] = ()
    _INV_SBOX: tuple[int, ...] = ()
    _RCON = (0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36,
             0x6C, 0xD8, 0xAB, 0x4D)

    @classmethod
    def _build_tables(cls) -> None:
        if cls._SBOX:
            return

        # a*2^n is _xtime applied n times, and a*(2^m + 2^n) is the xor of the
        # two, so eight doublings give all 256 products by summing over the bits
        # of b. Built once; the inner loop does a table lookup per byte.
        table: list[tuple[int, ...]] = []
        for a in range(256):
            powers = [a]
            for _ in range(7):
                powers.append(_xtime(powers[-1]))
            row = [0] * 256
            for b in range(1, 256):
                value = 0
                remaining = b
                bit = 0
                while remaining:
                    if remaining & 1:
                        value ^= powers[bit]
                    remaining >>= 1
                    bit += 1
                row[b] = value
            table.append(tuple(row))
        cls._MUL = tuple(table)

        # S-box: the affine transform of the multiplicative inverse.
        #
        # The inverse is found by search rather than by the usual p/q
        # generator, and the reason is that the generator is easy to get
        # subtly wrong in a way no test catches: it shifts `q` four times with a
        # mask between each one, whereas the reference masks once at the end.
        # Getting that wrong yields a table that is a permutation and is
        # therefore not detectable by "is it a bijection", and the failure
        # surfaces as plausible-looking wrong plaintext. A 65,536-operation
        # search at first use costs nothing measurable and cannot be wrong.
        def multiply(a: int, b: int) -> int:
            result = 0
            while b:
                if b & 1:
                    result ^= a
                b >>= 1
                a = _xtime(a)
            return result

        def affine(q: int) -> int:
            return (q ^ _rotl8(q, 1) ^ _rotl8(q, 2) ^ _rotl8(q, 3)
                    ^ _rotl8(q, 4) ^ 0x63) & 0xFF

        sbox = [0] * 256
        for index in range(256):
            if index == 0:
                sbox[0] = 0x63
                continue
            for candidate in range(1, 256):
                if multiply(index, candidate) == 1:
                    sbox[index] = affine(candidate)
                    break

        # Verify against a known pair before anyone relies on this. A wrong S-box
        # does not fail loudly -- it produces plausible-looking plaintext of the
        # wrong length, which reads downstream as a corrupt download.
        if sbox[0x00] != 0x63 or sbox[0x53] != 0xED or sbox[0xFF] != 0x16:
            raise _CryptoError("the AES S-box generator produced a wrong table")

        cls._SBOX = tuple(sbox)
        inverse = [0] * 256
        for index, value in enumerate(sbox):
            inverse[value] = index
        cls._INV_SBOX = tuple(inverse)

    def __init__(self, key: bytes, iv: bytes = b"") -> None:
        _AES._build_tables()
        if len(iv) not in (0, 16):
            raise _CryptoError(f"an IV is 16 bytes; this one is {len(iv)}")
        self._iv = iv
        self._round_keys = self._expand(key)

    @staticmethod
    def _expand(key: bytes) -> list[list[int]]:
        """FIPS-197 key expansion for Nk=8, Nr=14 -- 60 words, 15 round keys.

        The AES-256 schedule has **two** substitution steps and an AES-128/192
        schedule has one: `i % 8 == 0` does rotword + subword + rcon, and
        `i % 8 == 4` does subword alone. Omitting the second is the classic
        AES-256 bug and it does not fail loudly -- the round keys are still
        consistent with each other, so every self-consistency check passes and
        only the FIPS-197 known-answer vector catches it.
        """
        words = [list(key[i:i + 4]) for i in range(0, 32, 4)]
        sbox = _AES._SBOX
        rcon = _AES._RCON
        for i in range(8, 60):
            temp = list(words[i - 1])
            if i % 8 == 0:
                temp = temp[1:] + temp[:1]
                temp = [sbox[b] for b in temp]
                temp[0] ^= rcon[i // 8 - 1]
            elif i % 8 == 4:
                temp = [sbox[b] for b in temp]
            words.append([a ^ b for a, b in zip(words[i - 8], temp)])
        return [sum(words[r * 4:r * 4 + 4], []) for r in range(15)]

    def decrypt(self, data: bytes) -> bytes:
        """Inverse cipher, one 16-byte block at a time.

        The round order is **not** the encryption order walked backwards:
        InvShiftRows, InvSubBytes, AddRoundKey, then InvMixColumns, with the
        final round skipping the column mix. And the shift is a *different*
        permutation from the forward one, not the same tuple applied again --
        InvShiftRows rotates row r by -r rather than +r.

        Both permutations are derived from one table at import rather than written
        out twice. The forward direction was verified against FIPS-197 C.3 before
        the inverse existed, and the first version of the inverse reused the
        forward tuple, which produced a plausible-looking wrong answer rather than
        an exception -- the kind of failure that reaches a file as corruption.
        """
        if len(data) % 16:
            raise _CryptoError(f"ciphertext is {len(data)} bytes, not a multiple of 16")
        out = bytearray()
        keys = self._round_keys
        sbox = _AES._INV_SBOX
        mul = _AES._MUL
        # CBC chains each block to the previous block's *ciphertext*. ECB has no
        # chaining at all, and that distinction is load-bearing: an earlier
        # version carried one loop that always chained, seeded from an all-zero
        # IV when none was given. Single-block ECB therefore decrypted correctly
        # and matched every known-answer vector, while two-block ECB silently
        # behaved like CBC -- the right length, plausible bytes, wrong content.
        # `self._iv` being empty is the only signal that this is ECB.
        previous = self._iv

        for at in range(0, len(data), 16):
            block = data[at:at + 16]
            state = [block[i] ^ keys[14][i] for i in range(16)]
            for rnd in range(13, -1, -1):
                state = [state[j] for j in _INV_SHIFT]
                state = [sbox[b] for b in state]
                state = [state[i] ^ keys[rnd][i] for i in range(16)]
                if rnd:
                    state = _inv_mix_columns(state, mul)
            if previous:
                out.extend(state[i] ^ previous[i] for i in range(16))
            else:
                out.extend(state)
            previous = block if previous else b""

        return bytes(out)


def _rotl8(value: int, count: int) -> int:
    return ((value << count) | (value >> (8 - count))) & 0xFF


# ShiftRows as a flat permutation of the 16 state bytes. AES holds the state
# column-major, so byte `4*c + r` is row `r` of column `c`; ShiftRows rotates row
# `r` left by `r`.
#
#   new[4*c + r] = old[4*((c + r) % 4) + r]
_SHIFT = tuple(
    4 * ((i // 4 + i % 4) % 4) + i % 4 for i in range(16)
)

# InvShiftRows rotates row `r` *right* by `r`, which is a different permutation
# and not the forward tuple read backwards. Derived from `_SHIFT` rather than
# written out, because a hand-transcribed 16-number table is exactly the sort of
# thing that is right in twelve entries and wrong in one.
_INV_SHIFT = tuple(_SHIFT.index(i) for i in range(16))


def _inv_mix_columns(state: list[int], mul) -> list[int]:
    out: list[int] = []
    for col in range(4):
        a = state[col * 4:col * 4 + 4]
        out.extend([
            mul[a[0]][14] ^ mul[a[1]][11] ^ mul[a[2]][13] ^ mul[a[3]][9],
            mul[a[0]][9] ^ mul[a[1]][14] ^ mul[a[2]][11] ^ mul[a[3]][13],
            mul[a[0]][13] ^ mul[a[1]][9] ^ mul[a[2]][14] ^ mul[a[3]][11],
            mul[a[0]][11] ^ mul[a[1]][13] ^ mul[a[2]][9] ^ mul[a[3]][14],
        ])
    return out


def unpad(data: bytes) -> bytes | None:
    """Strip PKCS#7 padding, or None if the padding does not check out.

    Not applied automatically. A depot file's true length is in the manifest,
    not in a padding byte, so the caller truncates to the size it was promised
    and this is only available for the small blobs that really are padded. Guessing
    the length from the last byte would be wrong for every file whose size is an
    exact multiple of the block size -- a silent truncation on 1-in-16 files.
    """
    if not data:
        return None
    pad = data[-1]
    if pad < 1 or pad > 16 or pad > len(data) or data[-pad:] != bytes([pad]) * pad:
        return None
    return data[:-pad]


def key_from_hex(value: str) -> bytes | None:
    """64 hex characters to 32 bytes, or None."""
    text = (value or "").strip()
    if len(text) != 64:
        return None
    try:
        return bytes.fromhex(text)
    except ValueError:
        return None


def decrypt_filename(blob: bytes, key: bytes) -> str | None:
    """One encrypted manifest path, or None when the key is wrong.

    The construction is odd and worth stating precisely, because it is the only
    part of a manifest the depot key touches:

        blob  := base64( iv_ciphertext[16] || body )
        iv    := AES-256-ECB(key, iv_ciphertext)
        plain := unpad(AES-256-CBC(key, iv, body))

    So the key is needed twice, and a wrong one fails the PKCS#7 padding check
    rather than producing an obvious error. That is what makes this the decisive
    test for whether a given 64-hex value is a depot key: a correct key yields a
    readable path, a wrong one yields None.
    """
    if not key or len(key) != 32:
        return None
    text = "".join(ch for ch in blob.decode("ascii", "ignore") if not ch.isspace())
    try:
        raw = base64.b64decode(text)
    except (binascii.Error, ValueError):
        return None
    if len(raw) < 32:
        return None

    iv = aes_decrypt(raw[:16], key)
    if not iv:
        return None
    plain = aes_decrypt(raw[16:], key, iv[:16])
    if plain is None:
        return None
    unpadded = unpad(plain)
    if unpadded is None:
        return None
    end = unpadded.find(b"\x00")
    if end >= 0:
        unpadded = unpadded[:end]
    try:
        return unpadded.decode("utf-8")
    except UnicodeDecodeError:
        return None


# The old name is kept as an alias because `decrypt_filenames` was what the first
# version called this and a wrong-key caller should not silently start working.
decrypt_filenames = decrypt_filename


# ----------------------------------------------------------------- transport

def parse_retry_after(value: str | None, cap: int = RETRY_AFTER_CAP) -> int:
    """Whole seconds to wait, from a `Retry-After` header. `0` means do not wait.

    The header has two legal shapes -- a number of seconds and an HTTP date --
    and only the first is acted on. A date is the shape nobody sends and this
    code has no measurement of, so it reads as "no wait" rather than as a guess
    at the clock; a header that is not a positive integer reads the same way.

    **Clamped to `cap`, not taken at its word.** The number is a stranger's
    estimate of its own queue, and the caller is holding a sweep: waiting the
    number out is the failure mode where one busy host stalls a library for an
    hour and every line in the log says the tool is working.
    """
    if not value:
        return 0
    text = value.strip()
    if not text.isdigit():
        return 0
    return min(int(text), cap)


def http_get(url: str, timeout: int = MIRROR_TIMEOUT,
             headers: dict[str, str] | None = None,
             retry_after: bool = False) -> bytes | None:
    """GET a URL.

    **`None` when the request did not complete** -- a timeout, a DNS failure, a
    connection refused, a status the server did not want to talk about.
    **Empty bytes when the server answered "there is nothing here"** (404 or
    410), which is a different answer from a request that never completed, and
    the difference matters to a caller with another route to try: a mirror that
    says it does not have this build is an *absence*, and a mirror that could
    not be reached is a *fault*.

    **`retry_after` opts in to treating a `429` as an instruction.** A service
    that documents a rate limit says how long to wait, and a caller that asks
    for this waits once -- for `parse_retry_after`'s answer, capped -- and tries
    again. It is off by default and off for every caller that did not ask: a
    host that is busy is a host that is busy, and silently sleeping on its
    behalf is a decision nobody made.

    Never raises for a network condition: a mirror that is down is an outcome to
    report, and the caller has other mirrors and a cache to try. The warning is
    the reason, so the log says which URL failed and how.
    """
    waited = False
    while True:
        request = urllib.request.Request(
            url, headers={"User-Agent": USER_AGENT, **(headers or {})})
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.read()
        except urllib.error.HTTPError as exc:
            if exc.code in (404, 410):
                log.note(f"{url} -> HTTP {exc.code}")
                return b""
            wait = 0
            if retry_after and not waited and exc.code == 429:
                wait = parse_retry_after(exc.headers.get("Retry-After")
                                         if exc.headers else None)
            if wait:
                waited = True
                log.note(f"{url} -> HTTP 429, waiting {wait}s as it asked")
                time.sleep(wait)
                continue
            log.warn(f"{url} -> HTTP {exc.code}")
            return None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            log.warn(f"{url} -> {exc}")
            return None


def _parse_code(text: str) -> str:
    """A bare unsigned decimal, or one inside `{"content": "..."}`.

    Kept because it is the only thing here that can be tested offline, and
    because a response body is still worth parsing before it is called garbage.

    **It has a caller again.** The docstring here used to say it did not, and
    why: "a request code on its own cannot fetch a manifest without the CM
    session that issued it". That was tested on 2026-10-21 and it is false -- a
    request code from a third-party service fetches the manifest from Steam's
    own content host with no session at all. The route is `gmrc.py`, and
    `HANDOVER.md` section 2b has the measurement.
    """
    stripped = text.strip()
    if stripped.isdigit() and len(stripped) <= 24:
        return stripped
    start = stripped.find('"content"')
    if start < 0:
        return ""
    open_quote = stripped.find('"', start + 9)
    if open_quote < 0:
        return ""
    close_quote = stripped.find('"', open_quote + 1)
    if close_quote < 0:
        return ""
    candidate = stripped[open_quote + 1:close_quote].strip()
    return candidate if candidate.isdigit() and len(candidate) <= 24 else ""


# ------------------------------------------------------------ manifest mirror
#
# Manifests come from a plain HTTPS GET, not from Steam's CDN. This is the single
# most useful thing the updated SFF fork adds, and it replaces a route that
# upstream had and the fork deleted.
#
# Upstream's headless equivalent fetched a *request code* from a mirror, then
# `GET steampipe.akamaized.net/depot/<d>/manifest/<m>/5/<code>`. The fork deleted
# those mirrors and the guess with them, and added this instead:
#
#     GET https://manifest.luastools.xyz/m/{depot}/{manifest}
#     -> raw manifest bytes. No request code, no session, no key.
#
# Verified against a real one: HTTP 200, 140,655 bytes, byte-identical
# (sha256 8b506229...) to the `.manifest` sidecar a provider had already shipped
# for depot 658621 / manifest 2378265908064537538.
#
# **This comment was wrong about one thing, and it was wrong in a way that
# mattered.** It said the upstream URL "404s, because it was never how manifests
# are fetched", and that a request code "cannot fetch a manifest without the CM
# session that issued it". Both were tested on 2026-10-21 and both are false:
#
#     GET https://steampipe.akamaized.net/depot/472871/manifest/7768828227208668591/5/<code>
#     -> 200, 154,764 bytes, a zip wrapping the 193,034-byte manifest
#
# where `<code>` came from a **third-party** request-code service, not from a CM
# session, and the account owns nothing. The URL was never the problem; a
# *valid* code was, and the code does not have to come from Steam. See
# `gmrc.py`, which is the route, and `HANDOVER.md` section 2b for the long form.
#
# **This only makes the manifest readable.** Chunks still need a CDN auth token
# from a CM session, which is why the download is a DepotDownloaderMod
# subprocess -- see `fetch.py`. The mirror removes a request, not the session.
MANIFEST_MIRRORS = (
    "https://manifest.luastools.xyz/m/{depot}/{manifest}",
)

# **A second mirror, and it needs no key, no account and no token.**
#
# The Internet Archive holds a snapshot of the ManifestHub repository, and it
# serves the individual files out of the snapshot's zip by path. So the same
# manifests are on a second host, with no API key, no CAPTCHA and no OAuth --
# which is the redundancy `PLAN.md` section 5 has said this repository lacks.
#
# It is keyed by **app**, not by depot: a depot id does not imply the app that
# owns it, so the app id has to be plumbed through to reach it. A template with
# `{app}` in it is skipped when the app id is not known -- there is no route to
# try, which is not the same as a route that failed.
#
# **It is a redundancy source, not a primary.** It is a third-party mirror of a
# third-party repository, and its coverage is uneven: measured 2026-10-21, the
# Higurashi depots 472872 and 472873 answer 503 consistently -- three attempts
# each, not a transient -- while 472871 answers 200. The snapshot is what it
# is.
#
# **The bytes are the mirror's bytes.** Measured: the archive's copy of depot
# 658621 / manifest 2378265908064537538 is 140,655 bytes with sha256
# `8b506229...`, which is byte-for-byte the copy `manifest.luastools.xyz`
# serves -- and the same hash this file's comment below records as identical to
# a provider's own sidecar. Both serve the build pre-decrypted.
ARCHIVE_MIRRORS = (
    "https://archive.org/download/manifest-hub-repo/branches.zip/branches/"
    "{app}/{depot}_{manifest}.manifest",
)

# **What a mirror fetch that failed actually means.** The two are different
# answers and the difference matters: a mirror that answered and did not have
# the build is an *absence*, and a mirror that did not answer is a *fault*. A
# caller with another route to try (see `fetch.fetch_manifest`) falls back on an
# absence and reports a fault, because the two routes do not serve the same
# bytes -- the mirror's copy is pre-decrypted and the content host's copy is
# the original, which needs the depot key.
MIRROR_MISSING = "no mirror had that build"
MIRROR_FAILED = "a mirror did not answer"

# Where fetched manifests are kept. Under `--out` rather than next to the game so
# `zaku get` leaves one directory, and named `<depot>_<manifest>.manifest`
# because those bytes are content-addressed and immutable: the same pair always
# yields the same file, so a second run reads the cache rather than refetching.
CACHE_SUBDIR = ("depotcache",)


def cache_dir(out: Path | str) -> Path:
    return Path(out).expanduser().joinpath(".zaku", *CACHE_SUBDIR)


def manifest_name(depot_id: int, manifest_id: int) -> str:
    return f"{int(depot_id)}_{int(manifest_id)}.manifest"


def has_magic(raw: bytes) -> bool:
    """Does this look like a manifest, rather than an error page?

    A CDN or a mirror that is unhappy answers HTML with HTTP 200 often enough to
    matter, and a saved HTML page named `.manifest` is a poisoning failure: it
    sits on disk under a plausible name forever and is handed to the downloader,
    which fails on it with a parse error several steps from the cause. The fork
    added this same check (`sff/manifest/crypto.py:43`).
    """
    if raw[:2] == b"PK":
        return True                       # a zip-wrapped manifest, which is legal
    return any(magic == PAYLOAD_MAGIC for magic, _ in sections(raw))


def fetch_manifest(depot_id: int, manifest_id: int, out: Path | str = "",
                   mirrors: Iterable[str] = MANIFEST_MIRRORS,
                   cache: bool = True,
                   outcome: list[str] | None = None,
                   app_id: int = 0) -> tuple[bytes | None, str]:
    """Manifest bytes for one build. `(raw, where)`, where is "" on failure.

    The cache is consulted first, and a cache hit is verified the same way a
    fresh fetch is -- a truncated file that got saved under the right name is
    exactly the failure this refuses.

    The returned bytes are checked against the *requested* depot and manifest.
    That check is the whole reason this is not a bare `http_get`: fetching a
    mirror's idea of a build when we asked for a different one is not a failure,
    it is a successful download of a depot nobody wanted, and it would be
    discovered only by comparing the wrong bytes afterwards.

    **`app_id` is for the mirrors that are keyed by app.** A template with
    `{app}` in it is skipped when the app id is not known, because there is no
    route to try -- which is not the same as a route that failed, and the
    difference is what tells a caller with another route whether to try it.

    **`outcome`, when given, is a one-element list the reason for a failure is
    written into**: `MIRROR_MISSING` when every mirror answered and none of them
    had this build, `MIRROR_FAILED` when a mirror did not answer usefully. It
    is left empty when **no template could be used at all** -- an app-keyed
    mirror with no app id has no route to try, which is neither an absence nor
    a fault, and a caller with another route must be able to tell that apart.
    It is an out-parameter rather than a third return value because the second
    return value is the *source* of the bytes, and a caller that got a reason
    where it expected a source would read it as a URL. A caller with another
    route to try needs the difference -- see the note above the constants.
    """
    depot_id, manifest_id = int(depot_id), int(manifest_id)

    if cache and out:
        cached = cached_manifest(out, depot_id, manifest_id)
        if cached is not None:
            return cached, f"cache {cache_dir(out)}/{manifest_name(depot_id, manifest_id)}"

    incomplete = False
    tried = False
    for template in mirrors:
        if "{app}" in template and not app_id:
            # No route to try: the app id is what the route is keyed by, and a
            # depot id does not imply it. Skipping is not failing.
            continue
        tried = True
        url = template.format(depot=depot_id, manifest=manifest_id,
                               app=int(app_id))
        body = http_get(url, timeout=MIRROR_TIMEOUT)
        if body is None:
            # The request did not complete. That is a fault, not an absence: it
            # says nothing about whether the mirror has this build, and a
            # caller with another route must not read it as "not here".
            incomplete = True
            continue
        if not body:
            # The server answered "there is nothing here". An absence.
            continue
        if not has_magic(body):
            log.warn(f"{url} returned {len(body)} bytes that are not a manifest")
            continue
        if not _manifest_is(body, depot_id, manifest_id):
            log.warn(f"{url} returned a manifest for a different build; "
                     "not using it")
            continue
        log.note(f"manifest {depot_id}/{manifest_id} from {url} "
                 f"({len(body)} bytes)")
        if cache and out:
            cache_manifest(out, depot_id, manifest_id, body)
        return body, url

    if not tried:
        # **Nothing was asked, so there is no answer to report.** This is not an
        # absence and not a fault, and the caller with another route must be
        # told the difference -- otherwise `auto` stops before the content host
        # merely because the archive is keyed by an app id it was not given.
        return None, ""

    if outcome is not None:
        outcome.append(MIRROR_FAILED if incomplete else MIRROR_MISSING)
    if incomplete:
        log.warn(f"a source did not answer for depot {depot_id} "
                 f"manifest {manifest_id}")
    else:
        log.warn(f"no source had a manifest for depot {depot_id} "
                 f"manifest {manifest_id}")
    return None, ""


def _manifest_is(raw: bytes, depot_id: int, manifest_id: int) -> bool:
    """Do these bytes describe exactly this depot at exactly this manifest?"""
    info = manifest_mod.read_from_bytes(raw)
    if info is None:
        return False
    return info.depot_id == depot_id and info.manifest_id == manifest_id


def cached_manifest(out: Path | str, depot_id: int,
                    manifest_id: int) -> bytes | None:
    """The cached bytes for one build, if the cache holds them.

    A truncated file saved under the right name is exactly the failure this
    refuses, so the cached bytes are checked the same way a fresh fetch is --
    and a cached file that does not match is reported and ignored, not used.

    Split out of `fetch_manifest` because the second route to a manifest needs
    it too, and two copies of "read the cache" are two copies that can drift.
    """
    if not out:
        return None
    cached = cache_dir(out) / manifest_name(int(depot_id), int(manifest_id))
    if not cached.is_file():
        return None
    try:
        raw = cached.read_bytes()
    except OSError:
        return None
    if not raw:
        return None
    if not _manifest_is(raw, int(depot_id), int(manifest_id)):
        log.warn(f"{cached.name} in the cache does not match; refetching")
        return None
    return raw


def cache_manifest(out: Path | str, depot_id: int, manifest_id: int,
                   raw: bytes) -> Path | None:
    """Write the manifest to the cache. Never fatal on failure."""
    target = cache_dir(out) / manifest_name(int(depot_id), int(manifest_id))
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        temp = target.with_suffix(".part")
        temp.write_bytes(raw)
        temp.replace(target)
    except OSError as exc:
        log.warn(f"could not cache {target.name}: {exc}")
        return None
    return target


# -------------------------------------------------------------------- files

@dataclass
class Chunk:
    """One chunk of a depot file, as the manifest describes it.

    `sha` is what the CDN is addressed by. `offset` is where the chunk's
    *uncompressed* bytes land in the finished file, and it is **not** the order
    the manifest lists chunks in: a real file in 658621 lists offsets
    193986560, 199229440, 202375168, 153092096, ... in that order. Assembling in
    manifest order produces a file that is the right length, hashes to nothing,
    and passes a size check. Sorting by offset is mandatory, not a tidy-up.
    """
    sha: bytes
    offset: int = 0
    crc: bytes = b""
    size: int = 0            # cb_original: bytes in the finished file
    compressed: int = 0      # cb_compressed: bytes on the CDN

    def to_dict(self) -> dict[str, Any]:
        return {"sha": self.sha.hex(), "offset": self.offset,
                "size": self.size, "compressed": self.compressed}


@dataclass
class FileEntry:
    """One file in a depot.

    `sha` is the SHA-1 of the **whole file** (`sha_content`), which is what proves
    a resumed or preallocated file is real; `chunks` are the SHA-1s the CDN is
    addressed by. Both are needed and they are not the same value -- a file is the
    ordered concatenation of its chunks, and its own hash covers all of them.

    Getting these two fields mixed up is silent in both directions. Reading the
    file hash out of the chunk field yields 20 bytes that parse as nothing, so
    every file looks unhashed and every resume re-downloads the whole depot;
    reading a chunk as the file hash means a file verifies against one chunk of
    itself. The field numbers differ, which is the only reason to be careful.
    """

    path: str
    size: int = 0
    sha: bytes = b""         # sha_content: the whole file
    name_sha: bytes = b""    # sha_filename: lowercased, backslashed path
    chunks: list[Chunk] = field(default_factory=list)

    @property
    def chunk_shas(self) -> list[bytes]:
        return [c.sha for c in self.chunks]

    @property
    def on_disk(self) -> int:
        """Bytes the finished file occupies, per the manifest's own numbers."""
        return sum(c.size for c in self.chunks) or self.size

    def to_dict(self) -> dict[str, Any]:
        return {"path": self.path, "size": self.size,
                "sha": self.sha.hex(), "chunks": len(self.chunks)}


def decompress(data: bytes) -> bytes:
    """Inner container by magic. Raw data passes through untouched."""
    if data[:3] == LZMA_MAGIC and data[3:5] == _VZ:
        return lzma.decompress(data[5:], format=lzma.FORMAT_ALONE)
    if data[:3] == ZSTD_MAGIC and data[3:5] == _VSZ:
        return _zstd(data[5:])
    if data[:2] == _VZ:
        return lzma.decompress(data[2:], format=lzma.FORMAT_ALONE)
    return data


def _zstd(data: bytes) -> bytes:
    """Zstd where the runtime has it, and a fallback where it does not.

    `compression.zstd` arrived in 3.14 and this tool's floor is 3.10, so the
    import is attempted rather than assumed. The fallback shells out to `zstd -d`
    where the binary exists, and says so plainly when it does not -- a depot that
    needs Zstd and has neither is a named failure, not a truncated file.
    """
    try:
        from compression import zstd as _zstd_mod  # Python 3.14+
        return _zstd_mod.decompress(data)
    except ImportError:
        pass
    import shutil
    import subprocess
    import tempfile

    binary = shutil.which("zstd") or shutil.which("unzstd")
    if not binary:
        raise _CryptoError(
            "this depot's files are Zstd-compressed and this Python has no "
            "compression.zstd (3.14+) and no zstd binary on PATH")
    with tempfile.NamedTemporaryFile(suffix=".zst", delete=False) as tmp:
        tmp.write(data)
        path = tmp.name
    try:
        proc = subprocess.run([binary, "-d", "-c", path], capture_output=True,
                              timeout=120)
        if proc.returncode != 0:
            raise _CryptoError(f"zstd -d failed: "
                               f"{(proc.stderr or b'').decode('utf-8', 'replace')[:160]}")
        return proc.stdout
    finally:
        Path(path).unlink(missing_ok=True)


@dataclass
class DepotResult:
    """What one call in this module reported.

    Two things coexist here that used to be one thing. `find_extractor` and
    `_unrar` come from the original archive path and are untouched. `tally`
    returns a plain dict rather than this, because it is a *census* rather than an
    outcome -- it has no success flag of its own, only `files` and `verified` --
    and giving it a dataclass with `ok` would invite exactly the conflation this
    module's notes keep warning about: "the downloader exited 0" and "the files
    are correct" are different claims.

    Kept as a dataclass rather than deleted because the extractor path still
    returns one, and two return shapes in one module would be the inconsistency
    the rest of this file keeps apologising for.
    """
    depot_id: int = 0
    manifest_id: int = 0
    ok: bool = False
    files: int = 0
    pending: int = 0
    bytes_on_disk: int = 0
    seconds: float = 0.0
    refused: str = ""
    error: str = ""
    manifest_source: str = ""
    skipped_files: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"depot": self.depot_id, "manifest": self.manifest_id, "ok": self.ok,
                "files": self.files, "pending": self.pending,
                "bytes_on_disk": self.bytes_on_disk,
                "seconds": round(self.seconds, 1),
                "refused": self.refused, "error": self.error,
                "manifest_source": self.manifest_source,
                "skipped_files": list(self.skipped_files)}


def _protobuf_fields(data: bytes) -> list[tuple[int, int, Any]]:
    """Every top-level protobuf field as `(field_number, wire_type, value)`.

    A generic walk rather than a hand-rolled positional parse, because Valve
    adds fields and a positional parser then reports a wrong file count instead
    of failing. Length-delimited values are returned as raw bytes and decoded by
    the caller, since the same wire type carries strings, submessages and `bytes`.

    Truncation ends the walk rather than raising. A manifest is a file that
    arrived over the network, and "here is what parsed" beats an exception.
    """
    out: list[tuple[int, int, Any]] = []
    at = 0
    total = len(data)
    while at < total:
        key, at = _varint(data, at)
        if key < 0:
            break
        number, wire = key >> 3, key & 7
        if number == 0:
            break
        if wire == 0:
            value, at = _varint(data, at)
            if value < 0:
                break
            out.append((number, wire, value))
        elif wire == 1:
            out.append((number, wire, data[at:at + 8]))
            at += 8
        elif wire == 2:
            length, at = _varint(data, at)
            if length < 0 or at + length > total:
                break
            out.append((number, wire, data[at:at + length]))
            at += length
        elif wire == 5:
            out.append((number, wire, data[at:at + 4]))
            at += 4
        else:
            break
    return out


# Field numbers from SteamKit2's generated `ContentManifestPayload`
# (`SteamKit2/Base/Generated/ContentManifest.cs`). Taken from the generated
# schema rather than guessed, because guessing them produced a parser that
# returned a plausible file count and no hashes at all.
#
#   ContentManifestPayload.FileMapping
#     1 filename (string)   2 size (uint64)    3 flags (uint32)
#     4 sha_filename        5 sha_content      6 chunks (repeated ChunkData)
#     7 linktarget (string)
#
#   ContentManifestPayload.ChunkData
#     1 sha (20 bytes)      2 crc (fixed32)    3 offset (uint64)
#     4 cb_original         5 cb_compressed
_MAPPING = 1
_MAP_FILENAME = 1
_MAP_SIZE = 2
_MAP_FLAGS = 3
_MAP_SHA_FILENAME = 4
_MAP_SHA_CONTENT = 5
_MAP_CHUNKS = 6
_MAP_LINKTARGET = 7
_CHUNK_SHA = 1
_CHUNK_CRC = 2      # fixed32: wire type 5, not a varint
_CHUNK_OFFSET = 3
_CHUNK_ORIGINAL = 4
_CHUNK_COMPRESSED = 5

# `flags` bit 0x800 marks a directory record. It also has no chunks, so the
# chunkless test below catches it -- but the flag is explicit and cheap.
_FLAG_DIRECTORY = 0x800


def _read_payload(payload: bytes, key: bytes | None,
                  filenames_encrypted: bool) -> dict[str, FileEntry]:
    """`{path: FileEntry}` for one manifest's payload section.

    **The payload is plain protobuf.** It is not encrypted and not compressed,
    and it carries no IV prefix. Two earlier assumptions here were wrong and both
    failed quietly: skipping 16 bytes as an AES-encrypted IV threw away the start
    of the first mapping, and running the whole section through the decompressor
    did nothing at all because there is no `VZa` header. Together they meant the
    depot key was never consulted, so a correct key and a wrong one produced
    byte-identical output -- a test that could not fail.

    The depot key appears in exactly one place here: when the manifest says
    `filenames_encrypted`, each `filename` field is a base64 blob that is
    AES-256-ECB-wrapped-IV plus CBC body, and the key decrypts it. A wrong key
    fails the PKCS#7 padding check, which is the check that makes this testable --
    see `probe_flag0.py`.

    Chunks are **not** returned in file order. Steam's writer emits them by chunk
    hash, and the manifest for a real 260 MB file lists offsets 193986560,
    199229440, 202375168, 153092096 in that order. They are sorted by offset here,
    because a caller that concatenates them in manifest order produces a file of
    exactly the right length that hashes to nothing at all -- the most expensive
    kind of wrong.
    """
    entries: dict[str, FileEntry] = {}
    for number, wire, value in _protobuf_fields(payload):
        if number != _MAPPING or wire != 2:
            continue

        name = ""
        size = 0
        flags = 0
        sha = b""
        name_sha = b""
        link = ""
        chunks: list[Chunk] = []
        unreadable = False

        for number_, sub_wire, sub_value in _protobuf_fields(value):
            if number_ == _MAP_FILENAME and sub_wire == 2:
                if filenames_encrypted:
                    plain = decrypt_filename(sub_value, key or b"")
                    if plain is None:
                        # Wrong key, or a layout we do not know. Dropping the
                        # record leaves a short listing rather than a wrong one.
                        unreadable = True
                        break
                    name = plain
                else:
                    name = sub_value.decode("utf-8", "replace")
            elif number_ == _MAP_SIZE and sub_wire == 0:
                size = int(sub_value)
            elif number_ == _MAP_FLAGS and sub_wire == 0:
                flags = int(sub_value)
            elif number_ == _MAP_SHA_FILENAME and sub_wire == 2:
                name_sha = sub_value
            elif number_ == _MAP_SHA_CONTENT and sub_wire == 2:
                sha = sub_value
            elif number_ == _MAP_LINKTARGET and sub_wire == 2:
                link = sub_value.decode("utf-8", "replace")
            elif number_ == _MAP_CHUNKS and sub_wire == 2:
                chunk = _read_chunk(sub_value)
                if chunk is not None:
                    chunks.append(chunk)

        if unreadable:
            continue

        name = name.replace("\\", "/").lstrip("/")
        if not name or name.endswith("/") or flags & _FLAG_DIRECTORY:
            continue          # a directory record, or one we could not decrypt
        chunks.sort(key=lambda c: c.offset)
        entry = FileEntry(path=name, size=size, sha=sha, name_sha=name_sha,
                          chunks=chunks)
        if link:
            # A hard link: same bytes as another file in this depot, so it is
            # recorded but never fetched. Reporting it as a missing file would
            # be a false alarm, and writing a second copy wastes the disk space
            # the link exists to save.
            log.debug(f"{name} is a link to {link}; not downloading it")
            entry.size = 0
            entry.chunks = []
        entries[name] = entry
    return entries


def _read_chunk(raw: bytes) -> Chunk | None:
    """One `ChunkData` submessage, or None if it has no SHA-1.

    The CRC is wire type 5 (fixed32) and stays four raw bytes: it is an Adler-32
    of the chunk, and inverting the byte order to read it as a varint produces a
    number that looks fine and means nothing.
    """
    sha = b""
    crc = b""
    offset = 0
    size = 0
    compressed = 0
    for number, wire, value in _protobuf_fields(raw):
        if number == _CHUNK_SHA and wire == 2:
            sha = value
        elif number == _CHUNK_CRC and wire == 5:
            crc = value
        elif number == _CHUNK_OFFSET and wire == 0:
            offset = int(value)
        elif number == _CHUNK_ORIGINAL and wire == 0:
            size = int(value)
        elif number == _CHUNK_COMPRESSED and wire == 0:
            compressed = int(value)
    if len(sha) != 20:
        return None
    return Chunk(sha=sha, offset=offset, crc=crc, size=size, compressed=compressed)


def _safe_target(dest: Path, relative: str) -> Path | None:
    """Where one manifest path may be written, or None if it may not.

    A manifest path is remote data going straight into a filesystem path, and
    Steam's own manifest check covers paths it does not control. `..`, an
    absolute path, a drive letter and a backslash all get refused rather than
    rewritten -- rewriting would invent a location nobody asked for and hide that
    the manifest contained something it should not have.
    """
    name = relative.replace("\\", "/").strip()
    if not name or name.endswith("/"):
        return None
    if name.startswith("/") or name.startswith("../") or "/../" in name:
        log.warn(f"refusing manifest path {relative!r}: it writes outside the destination")
        return None
    if any(part == ".." for part in name.split("/")):
        log.warn(f"refusing manifest path {relative!r}: it writes outside the destination")
        return None
    if len(name) > 2 and name[1] == ":":
        log.warn(f"refusing manifest path {relative!r}: it names a drive")
        return None
    target = dest / name
    try:
        target.resolve().relative_to(dest.resolve())
    except ValueError:
        log.warn(f"refusing manifest path {relative!r}: it escapes the destination")
        return None
    return target


def parse_manifest(raw: bytes, key_hex: str = "") -> tuple[dict[str, FileEntry], str]:
    """`{path: FileEntry}` from manifest bytes already in hand. `({}, why)` on failure.

    Split out from `read_manifest` so a caller that *has* the bytes -- a test, a
    provider that shipped them, an HTTP response it just read -- does not have to
    write them to a sidecar and read them back to parse them. A function that
    forces a round trip through the filesystem to do an in-memory job is a
    function nobody calls from the one place that already has the data.
    """
    key = key_from_hex(key_hex)
    if not raw:
        return {}, "no manifest bytes"
    if not has_magic(raw):
        return {}, "these bytes are not a manifest"

    # **A manifest served inside a zip is a real thing.** Steam's own content
    # host serves one wrapped -- the entry is literally named `z` -- while the
    # mirror serves the same build unwrapped, and `manifest.read_from_bytes`
    # unwraps it for the header check. This parser has to unwrap it too, or the
    # two routes disagree about what a manifest is: the header says "a
    # manifest" and the listing says "no file listing", which reads as a
    # corrupt build rather than as a wrapper.
    if raw[:2] == b"PK":
        inner = manifest_mod.unwrap_zip(raw)
        if not inner:
            return {}, "the zipped manifest could not be opened"
        raw = inner

    payload = b""
    for magic, body in sections(raw):
        if magic == PAYLOAD_MAGIC:
            payload = body
            break
    if not payload:
        return {}, "the manifest holds no file listing"

    # The flag says whether the filenames are ciphertext. Reading it beats guessing
    # it, and this used to guess: plaintext was tried first on the reasoning that
    # only ~1.5% of depots encrypt filenames, which is true and irrelevant, because
    # the plaintext attempt does not *fail* on an encrypted manifest. A base64 blob
    # decodes as a perfectly valid UTF-8 string, so the trial returned a full
    # listing of 288 ciphertext paths and the encrypted trial was never reached.
    # On depot 4019221 that made a complete, byte-exact 1.19 GiB download report as
    # "287 file(s) absent", so the tool failed a download that had succeeded, and
    # pointed at the operator's disk rather than at this line.
    #
    # `manifest.py` is the header reader and this is the payload reader, and neither
    # re-implements the other's half -- so the flag is asked for across that
    # boundary rather than parsed a second time here.
    info = manifest_mod.read_from_bytes(raw)
    if info is not None:
        entries = _read_payload(payload, key,
                                filenames_encrypted=info.filenames_encrypted)
        if entries:
            return entries, "manifest"
        if info.filenames_encrypted:
            # Named rather than retried. The other branch would "succeed" here and
            # hand back exactly the ciphertext listing this whole branch exists to
            # avoid, which is how a wrong key becomes a plausible wrong answer.
            return {}, ("the manifest says filenames are encrypted and none of them "
                       "decoded; the depot key may be wrong")
        return {}, "no files listed; the manifest may be malformed"

    # No readable metadata section, so nothing says which branch is right. Guess,
    # because refusing would change the answer for every caller holding a manifest
    # this old reader could not header -- but this is a fallback, not the design.
    for encrypted in (False, True):
        entries = _read_payload(payload, key, filenames_encrypted=encrypted)
        if entries:
            return entries, "manifest"
    return {}, "no files listed; the key may be wrong"


def read_manifest(depot_id: int, manifest_id: int, key_hex: str,
                  out: Path | str = "", *,
                  sidecar: Path | str | None = None,
                  fetch: Callable[[int, int, str], tuple[bytes | None, str]] | None = None
                  ) -> tuple[dict[str, FileEntry], str]:
    """A depot's file listing, from a sidecar or a mirror. `({}, reason)` on failure.

    This is the whole of what this module still does on the download path, and
    it is genuinely useful on its own: the listing is what tells a person what a
    depot holds, how big it is, and whether a build is the one they asked for --
    all before a byte is fetched.

    **The package's own manifest is read first, and the network is not touched
    until there is nothing local.** `sidecar` is the file the provider shipped
    beside the lua -- the one the plan was built against -- and it is checked
    against the depot and manifest actually asked for, because the package's
    sidecar is keyed by depot and the build the plan wants can be a different
    one. Adopting a sidecar that describes another build would put a wrong
    listing in front of the platform check, and that check is what decides
    which depots a title downloads at all.

    **`fetch` is the route to the network**, so a caller with more than one
    route chooses here rather than this module knowing about the others. It
    defaults to the mirror; `fetch.py` passes the one the operator chose.

    The plaintext path is tried first. Only ~1.5% of depots encrypt filenames, so
    the common case needs no key at all and never should be gated behind one; the
    encrypted path is the fallback for the rest. The reverse order also works, but
    it makes every ordinary depot decrypt with a key it does not need, which turns
    a wrong key from an error into a plausible-looking wrong listing.
    """
    raw = b""
    source = ""
    if sidecar is not None:
        beside = Path(sidecar).expanduser()
        if beside.is_file():
            try:
                body = beside.read_bytes()
            except OSError:
                body = b""
            if body and _manifest_is(body, depot_id, manifest_id):
                raw = body
                source = f"package {beside.name}"
            elif body:
                log.warn(f"{beside.name} does not describe depot {depot_id} "
                         f"manifest {manifest_id}; not using it")
    if not raw:
        local = Path(out).expanduser() / manifest_name(depot_id, manifest_id)
        if local.is_file():
            try:
                raw = local.read_bytes()
                source = f"sidecar {local.name}"
            except OSError:
                raw = b""
    if not raw:
        get = fetch or fetch_manifest
        raw, source = get(depot_id, manifest_id, out)
    if not raw:
        return {}, f"no manifest for depot {depot_id} manifest {manifest_id}"

    # `key_hex` is passed through rather than a decoded key, so the two key
    # orders stay in one place -- `parse_manifest`'s -- and cannot drift apart.
    entries, why = parse_manifest(raw, key_hex)
    if not entries:
        return {}, why
    return entries, source


def _sha_is_placeholder(sha: bytes) -> bool:
    """Is this mapping's `sha_content` a placeholder rather than a digest?

    **Steam writes 20 NUL bytes into `sha_content` for a mapping it describes as
    zero bytes.** Half-Life 2's depot 221 has 35 such mappings -- 34 of them
    directories, one of them a genuinely empty file -- and not one of them
    carries a real hash.

    Which makes hashing an empty file against it a comparison nothing can win:
    SHA-1 of no bytes is `da39a3ee...`, the placeholder is `b"\\x00" * 20`, and
    every empty file misses. The 34 directories never got there because the
    `is_dir()` test answers first, so the only way to see it is a depot that
    happens to contain an empty *file* -- and then the census reports "present
    but not matching the manifest" for a depot that is byte-complete, on every
    run, for ever.

    That is what happened: depot 221 verified 1323/1324 with its byte total exact,
    the one "wrong" entry was unsatisfiable, and the run abandoned the 8.3 GiB of
    depots behind it.

    A real digest is 20 bytes of SHA-1 and will not be all NUL with any
    meaningful probability -- and where it somehow is, the file is empty and
    accepting it is the right answer anyway.
    """
    return not sha or not bytes(sha).strip(b"\x00")


def census_entry(target: Path, entry: FileEntry, verify: bool = True) -> str:
    """`"missing"`, `"wrong"` or `"ok"` for one manifest entry against disk.

    A zero-length `FileMapping` is a **directory**, not an empty file, and that
    distinction is not cosmetic. Steam lists every directory in a depot as a
    mapping with `cb_original` 0 and the SHA-1 of no bytes -- including the
    intermediate ones that hold nothing. On 2415010's depot 2415011 that is 226
    of the manifest's 4,417 entries.

    Comparing `stat().st_size` against 0 therefore asks the filesystem a question
    whose answer depends on the filesystem: Windows reports a directory's size as
    0 for some directories and as a non-zero value for others, and Linux reports
    4096. So the comparison splits those 226 arbitrarily -- 112 counted as present
    and then failed hashing, because a directory cannot be opened for reading,
    and 114 counted as absent -- and the depot is reported as broken after the
    downloader correctly downloaded every byte of it. That is the worst shape a
    bug in a *checker* takes: it does not merely miss a problem, it manufactures
    one, and then `tally`'s caller marks a finished depot failed and abandons the
    depots that had not started yet.

    Existence is the test instead, and either shape is accepted -- a directory, or
    a genuinely empty file, because a depot may contain one of those too. And for
    a zero-byte mapping Steam usually pins no content at all: `sha_content` is 20
    NUL bytes, a placeholder rather than a digest, so there is nothing to hash
    *against* and hashing anyway would fail every time. See
    `_sha_is_placeholder`, and depot 221 for what that costs when it is missed.

    `"empty-absent"` is the fourth state, and it exists because of depot 234.
    That depot is 115 entries of which **114 are empty directories** -- 3,175
    bytes of real content in one file, and the rest paths that hold nothing.
    DepotDownloader creates files and does not create empty directories, so those
    114 paths are not on disk and always will not be. Reported as `missing` they
    fail a byte-complete depot on every run, and `fetch.py` marks a depot failed on
    exactly that -- which abandoned the two DLC depots queued behind it.

    So it is reported and not fatal, which is the honest shape: an empty directory
    carries no content, so its absence does not make the depot incomplete, and
    nothing here claims it was verified. The parent must exist, or the whole
    subtree is genuinely absent and `missing` is the right answer.
    """
    if entry.size == 0:
        placeholder = _sha_is_placeholder(entry.sha)
        try:
            if target.is_dir():
                return "ok"
            if target.is_file() and target.stat().st_size == 0:
                if not verify or placeholder:
                    return "ok"
                return "ok" if _verify(target, entry) else "wrong"
            if placeholder and target.parent.is_dir():
                return "empty-absent"
        except OSError:
            return "missing"
        return "missing"

    try:
        if not target.is_file() or target.stat().st_size != entry.size:
            return "missing"
    except OSError:
        return "missing"
    if not verify:
        return "ok"
    return "ok" if _verify(target, entry) else "wrong"


def tally(depot_id: int, manifest_id: int, key_hex: str, dest: Path | str,
          out: Path | str = "", verify: bool = True) -> dict[str, Any]:
    """What is actually on disk for one depot, against what the manifest says.

    Used after a download to report what arrived, and usable on its own to audit
    a directory somebody else produced.

    Two counts, and the difference between them is the point:

    `files` is how many of the manifest's files are present and the right size.
    `verified` is how many of those also hash to `sha_content`. A directory can
    reach the first without the second -- depot files are preallocated, so an
    interrupted run leaves files at full length that are mostly holes -- so a
    report that printed only `files` would call a half-written depot complete.
    That is the specific failure Zakuro's README records: 284 MB of holes
    reported as 271.5 MB downloaded, shipped, and deleted.

    With `verify=False` this is a size census and costs one `stat` per file.
    Hashing 3.4 GB takes about half a minute, which is why it is opt-out rather
    than opt-in, but a report that cannot say `verified` is only half a report.

    `out` is the `--out` root, not the destination: it is where the manifest
    cache and any provider sidecar live, and passing the game's own directory
    instead means a refetch of a manifest this run already has.
    """
    dest = Path(dest).expanduser()
    root = Path(out).expanduser() if out else dest.parent
    entries, source = read_manifest(depot_id, manifest_id, key_hex, root)
    result: dict[str, Any] = {
        "depot": int(depot_id), "manifest": int(manifest_id), "dir": str(dest),
        "source": source, "files": 0, "verified": 0, "expected": len(entries),
        "bytes": 0, "expected_bytes": sum(e.size for e in entries.values()),
        # An empty directory the manifest lists and the downloader does not
        # create. Counted, named, and not a failure -- see `census_entry`.
        "wrong": [], "missing": [], "unsafe": [], "empty_absent": [],
    }
    for path, entry in sorted(entries.items()):
        target = _safe_target(dest, path)
        if target is None:
            result["unsafe"].append(path)
            continue
        state = census_entry(target, entry, verify)
        if state == "missing":
            result["missing"].append(path)
            continue
        if state == "empty-absent":
            result["empty_absent"].append(path)
        result["files"] += 1
        # The manifest's size, not the file's. They are equal for a real file --
        # `census_entry` has already established that -- and for a directory the
        # manifest says 0 while the filesystem says whatever it likes, so summing
        # the stat is how `bytes` came to exceed `expected_bytes` on a depot that
        # was entirely correct.
        result["bytes"] += entry.size
        if verify:
            # `empty-absent` is counted as present and deliberately not as
            # verified: it has no content to verify. Putting it in `wrong` would
            # say "you fetched this badly" about a path no downloader creates.
            if state == "ok":
                result["verified"] += 1
            elif state == "wrong":
                result["wrong"].append(path)
    result["complete"] = (not result["missing"] and not result["wrong"]
                          and result["files"] == result["expected"])
    return result


def inspect(depot_id: int, manifest_id: int, key_hex: str = "",
            out: Path | str = "") -> dict[str, Any]:
    """What one depot holds: file count, total size, the paths. For `--dry-run`.

    Read-only. Nothing is written and nothing is fetched beyond the manifest.
    """
    entries, source = read_manifest(depot_id, manifest_id, key_hex, out)
    names = sorted(entries)
    return {
        "depot": int(depot_id),
        "manifest": int(manifest_id),
        "source": source,
        "files": len(entries),
        "bytes": sum(e.size for e in entries.values()),
        "sample": names[:20],
    }


def _verify(target: Path, entry: FileEntry) -> bool:
    """Is this file already correct?

    Content, never size. A depot file is preallocated at full size, so a file of
    exactly the right length may be entirely holes -- and reporting that as a
    completed download is the specific failure this check exists to prevent.
    """
    try:
        if not target.is_file() or target.stat().st_size != entry.size:
            return False
    except OSError:
        return False
    if not entry.sha:
        return False
    digest = hashlib.sha1()
    try:
        with target.open("rb") as handle:
            for block in iter(lambda: handle.read(1 << 20), b""):
                digest.update(block)
    except OSError:
        return False
    return hmac.compare_digest(digest.digest(), entry.sha)
