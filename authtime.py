"""When was this DLL signed? Read from the Authenticode certificate, not guessed.

**Why this module exists.** `goldberg` has to decide whether a game's
`steam_api*.dll` needs a `steam_interfaces.txt` pinning it to the interface
versions it was built against, or whether gbe_fork's own compiled-in defaults
already serve everything that game asks for. Both published sources that address
the question draw the line at a *date* -- May 2016 -- and the date that matters
is the one on the DLL's signature.

So this answers one question, as narrowly as the question allows:

    signing_time("steam_api.dll") -> datetime | None

`None` means **not answered**, which is not the same as "unsigned": an absent
certificate table, a truncated one and a DER walk that gives up all return it,
and `goldberg.interfaces_for` treats all three the same way -- write the file.
That is the direction in which a mistake cannot crash a game.

**Why not shell out.** `Get-AuthenticodeSignature` would answer this in one line
of PowerShell and is what I used to establish the fact that sent this module
being written -- Higurashi's `steam_api.dll` is Valve-signed and its certificate
ran out on 2015-11-23, which is what makes that title one of the cases the file
is for. But a patcher that needs PowerShell is a patcher that does not work on a
machine without it, or under a policy that forbids it, and this whole tool is
otherwise stdlib-only. Reading the bytes is not much code.

**How little ASN.1 this needs.** The certificate is a PKCS#7 `SignedData`, and
the value wanted is the `signingTime` attribute -- OID 1.2.840.113549.1.9.5 --
inside the signer's authenticated attributes. Rather than implement enough of
X.509 to *verify* anything, this walks TLV headers looking for that one OID and
reads the time beside it. Verification is not the question and is not attempted:
a signature's validity is Authenticode's business, and all this needs from it is
a date it already put there.

    python authtime.py <a PE file>          # print what it found, or why not
"""

from __future__ import annotations

import datetime
import struct
import sys
from pathlib import Path

# 1.2.840.113549.1.9.5, `id-smime-aa-signingTime`, DER-encoded as an OID value
# body. The two leading bytes are the tag (0x06, OBJECT IDENTIFIER) and the
# length (9), so this is the whole TLV and not just its contents.
_OID_SIGNING_TIME = b"\x2a\x86\x48\x86\xf7\x0d\x01\x09\x05"
_OID_TAG = b"\x06"

_TAG_UTCTIME = 0x17
_TAG_GENERALIZEDTIME = 0x18
_CONSTRUCTED = 0x20

# A DER walk that recurses needs a floor. Real SignedData nests about four deep;
# a hostile or corrupt blob can nest as deep as it likes, and this is a parser
# fed bytes from a game folder.
_MAX_DEPTH = 24

# PE optional-header magic, and the offset of the data-directory array within
# each. Entry 4 of that array is IMAGE_DIRECTORY_ENTRY_SECURITY -- the only data
# directory whose "address" is a **file offset** rather than an RVA, which is
# why it cannot go through the section table.
_PE32 = 0x10B
_PE32PLUS = 0x20B
_DIRS_AT = {0x10B: 96, 0x20B: 112}
_COUNT_AT = {0x10B: 92, 0x20B: 108}
_SECURITY_ENTRY = 4


class Malformed(Exception):
    """The bytes are not a PE, or not a DER blob, or not one this can walk."""


def when(year: int, month: int, day: int) -> datetime.datetime:
    """A UTC midnight on the given date, for comparing against a signing time.

    Named `when` rather than inlined because `goldberg` needs the same constant
    in its own prose, and two spellings of one threshold is one of them wrong.
    """
    return datetime.datetime(year, month, day, tzinfo=datetime.timezone.utc)


def _certificate_table(data: bytes) -> tuple[int, int]:
    """`(file offset, size)` of the PE certificate table, or raise `Malformed`.

    Reads through the file headers rather than trusting any length it finds: a
    directory table is attacker-shaped data in the sense that a truncated or
    hostile file can put anything in it, and this is fed game folders.
    """
    if len(data) < 0x40 or data[:2] != b"MZ":
        raise Malformed("no MZ header")
    e_lfanew = struct.unpack_from("<I", data, 0x3C)[0]
    if e_lfanew + 24 > len(data) or data[e_lfanew:e_lfanew + 4] != b"PE\0\0":
        raise Malformed("no PE signature")
    optional = e_lfanew + 24
    if optional + 2 > len(data):
        raise Malformed("truncated optional header")
    magic = struct.unpack_from("<H", data, optional)[0]
    if magic not in _DIRS_AT:
        raise Malformed(f"unknown optional-header magic {magic:#06x}")
    count_at = optional + _COUNT_AT[magic]
    if count_at + 4 > len(data):
        raise Malformed("truncated optional header")
    (count,) = struct.unpack_from("<I", data, count_at)
    if count <= _SECURITY_ENTRY:
        return (0, 0)                      # legitimately unsigned
    entry = optional + _DIRS_AT[magic] + _SECURITY_ENTRY * 8
    if entry + 8 > len(data):
        raise Malformed("truncated data directory")
    offset, size = struct.unpack_from("<II", data, entry)
    return (offset, size)


def _read_tlv(data: bytes, at: int, end: int) -> tuple[int, int, int, int]:
    """One TLV at `at`: `(tag, value_at, value_end, next_at)`.

    Raises `Malformed` rather than returning a guess. DER lengths are definite
    form, so a length that runs past `end` is a malformed blob and not a short
    read to be tolerated.
    """
    if at + 2 > end:
        raise Malformed("truncated tag")
    tag = data[at]
    first = data[at + 1]
    at += 2
    if first < 0x80:
        length = first
    else:
        howmany = first & 0x7F
        # 0x80 is BER's indefinite length, which DER does not permit; anything
        # longer than four length bytes is past every certificate in existence.
        if howmany == 0 or howmany > 4 or at + howmany > end:
            raise Malformed("unusable length")
        length = int.from_bytes(data[at:at + howmany], "big")
        at += howmany
    stop = at + length
    if stop > end:
        raise Malformed("length runs past the end of the blob")
    return (tag, at, stop, stop)


def _time_value(data: bytes, at: int, end: int,
                depth: int = 0) -> tuple[int, str] | None:
    """The first UTCTime or GeneralizedTime in `[at, end)`, as `(tag, text)`.

    Descends into constructed values, because an `AttributeValues` SET is
    allowed to wrap the time in a SEQUENCE and a parser that only looked at its
    immediate children would report "not answered" for a perfectly ordinary
    signature rather than the wrong date -- which is the failure mode worth
    having, but only if nothing can be done about it.

    **The tag comes back with the text because the tag is what says how to read
    it.** A UTCTime and a GeneralizedTime of the same length differ in whether
    the year is two digits or four, and guessing that from the length reads
    Valve's 2015 signature as the year 1507.
    """
    while at + 2 <= end:
        try:
            tag, inner_at, inner_end, nxt = _read_tlv(data, at, end)
        except Malformed:
            return None
        if tag in (_TAG_UTCTIME, _TAG_GENERALIZEDTIME):
            return (tag, data[inner_at:inner_end].decode("ascii", "replace").strip())
        if tag & _CONSTRUCTED and depth < _MAX_DEPTH:
            found = _time_value(data, inner_at, inner_end, depth + 1)
            if found:
                return found
        at = nxt
    return None


def _search(data: bytes, at: int, end: int, depth: int) -> tuple[int, str] | None:
    """Walk the TLVs in `[at, end)`, returning the first `signingTime` found."""
    while at + 2 <= end:
        try:
            tag, inner_at, inner_end, nxt = _read_tlv(data, at, end)
        except Malformed:
            return None
        if tag == 0x06 and data[inner_at:inner_end] == _OID_SIGNING_TIME:
            # **The next sibling, not this value.** An OID TLV's own contents are
            # the nine bytes of the OID, so searching inside it finds the OID
            # again and never the date beside it. `Attribute ::= SEQUENCE
            # { attrType OID, attrValues SET OF ANY }`, and it is the second
            # field that holds the `signingTime`.
            if nxt < end:
                try:
                    _, value_at, value_end, _ = _read_tlv(data, nxt, end)
                except Malformed:
                    return None
                found = _time_value(data, value_at, value_end, depth + 1)
                if found:
                    return found
        elif tag & _CONSTRUCTED and depth < _MAX_DEPTH:
            found = _search(data, inner_at, inner_end, depth + 1)
            if found:
                return found
        at = nxt
    return None


def _parse_time(tag: int, text: str) -> datetime.datetime | None:
    """A DER `UTCTime` or `GeneralizedTime` as a UTC datetime.

    `YYMMDDhhmm[ss]Z` under tag 0x17 and `YYYYMMDDhhmm[ss][.f]Z` under 0x18,
    per RFC 5280 -- so the two-digit year has the 50-year window applied to it
    and the four-digit one does not. Anything else is `None` rather than a best
    effort: a time parsed wrong is a date that gates a file, and a wrong date
    here is indistinguishable from no date once it has been acted on.
    """
    body = text.rstrip("Z")
    if "." in body:
        body = body.split(".", 1)[0]
    try:
        if tag == _TAG_GENERALIZEDTIME:
            if len(body) not in (12, 14):
                return None
            year, rest = int(body[0:4]), body[4:]
        else:
            if len(body) not in (10, 12):
                return None
            two = int(body[0:2])
            year, rest = (1900 + two if two >= 50 else 2000 + two), body[2:]
        month, day = int(rest[0:2]), int(rest[2:4])
        hour, minute = int(rest[4:6]), int(rest[6:8])
        second = int(rest[8:10]) if len(rest) >= 10 else 0
        return datetime.datetime(year, month, day, hour, minute, second,
                                 tzinfo=datetime.timezone.utc)
    except (ValueError, IndexError):
        return None


def signing_time(path: Path | str) -> datetime.datetime | None:
    """When `path` was signed, or `None` if that cannot be answered.

    `None` covers every way of not knowing: not a PE, no certificate table, a
    certificate that is not DER, an OID whose value is not a time. It never
    raises, because the caller's decision has a safe default and an exception
    would only be one more thing to handle at the call site.
    """
    try:
        data = Path(path).read_bytes()
    except OSError:
        return None
    try:
        offset, size = _certificate_table(data)
    except (Malformed, struct.error):
        return None
    if not size:
        return None
    # `WIN_CERTIFICATE`: dwLength, wRevision, wCertificateType, then the
    # certificate itself. 8 bytes of header before the PKCS#7.
    if offset + 8 > len(data):
        return None
    length = struct.unpack_from("<I", data, offset)[0]
    body_at = offset + 8
    body_end = body_at + max(0, min(length, size) - 8)
    if body_at >= body_end or body_end > len(data):
        return None
    try:
        found = _search(data, body_at, body_end, 0)
    except (Malformed, RecursionError):
        return None
    return _parse_time(*found) if found else None


def main(argv: list[str] | None = None) -> int:
    args = list(argv if argv is not None else sys.argv[1:])
    if not args:
        print("usage: python authtime.py <pe file> [...]")
        return 0
    for name in args:
        when_signed = signing_time(name)
        print(f"{name}: {when_signed if when_signed else 'not answered'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())