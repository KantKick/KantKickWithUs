"""Reading a Steam `.manifest` file -- the binary listing that travels with a lua.

A LuaTools package is a `.lua` plus one `<depot>_<manifest>.manifest` per depot.
The lua says *which* build is wanted; the manifest beside it is the listing of
what that build contains -- every file, its size, its SHA-1 and its chunk table
-- and it is what DepotDownloaderMod is handed as `-manifestfile` so the fetch is
checkable rather than merely plausible.

**What is read here, and what is deliberately not.** `ContentManifestMetadata` is
a protobuf and this module reads four scalar fields out of it: the depot id, the
manifest id, whether the filenames are encrypted, and the size on disk. That is
enough to answer three questions that matter before a multi-gigabyte download
starts -- is this file the one its name claims, how big is it, and does it need a
key -- and not enough to fabricate a manifest, which is the point.

The file list itself is **not** decoded, and that is a decision rather than a
gap. Decoding it means a protobuf with nested repeated messages, a per-file chunk
table, and the AES filename cipher on top, and the output would be a second
opinion about a file DepotDownloaderMod already parses. Two parsers of one format
disagree eventually, and the disagreement would be discovered as a wrong file
count rather than as a parse error. So the header is read for what it is good
for, and the listing is left to the tool that has to act on it.

**The header is also the only way to check the filename.** `<depot>_<manifest>
.manifest` is a naming convention, and a convention is not evidence: the two
numbers come from wherever the package came from. The metadata carries both of
them independently, so comparing the name against the bytes catches a sidecar
that has been renamed, mismatched during extraction, or truncated and
half-rewritten -- which is precisely the case where fetching it anyway produces a
successful download of the wrong build.
"""

from __future__ import annotations

import io
import struct
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Section magics, little-endian on disk. SteamKit2 writes these; the tool that
# has to act on the file is SteamKit2.
PAYLOAD_MAGIC = 0x71F617D0
METADATA_MAGIC = 0x1F4812BE
EOF_MAGIC = 0x32C415AB

# ContentManifestMetadata field numbers, from DepotDownloader's manifest.proto.
_FIELD_DEPOT_ID = 1
_FIELD_GID = 2
_FIELD_FILENAMES_ENCRYPTED = 4
_FIELD_SIZE_ON_DISK = 5

# A .manifest for a large game is tens of megabytes and this reads only a header,
# so the cap is generous rather than tight -- but it is a cap, because an
# unbounded read of a file that arrived over the internet is a way to run out of
# memory on a file that is not what it claims to be.
MAX_BYTES = 64 << 20

# A varint that claims more than this is not a varint, it is a length field read
# as one. 10 bytes is the most a 64-bit value can occupy.
_MAX_VARINT_BYTES = 10


@dataclass
class ManifestInfo:
    """The header of one `.manifest`, as far as it is read here."""

    depot_id: int = 0
    manifest_id: int = 0
    filenames_encrypted: bool = False
    size_on_disk: int = 0
    source: str = ""
    zipped: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "depot": self.depot_id,
            "manifest": self.manifest_id,
            "filenames_encrypted": self.filenames_encrypted,
            "size_on_disk": self.size_on_disk,
            "zipped": self.zipped,
            "source": self.source,
        }


def _read_varint(data: bytes, at: int) -> tuple[int, int]:
    """One protobuf varint: `(value, next_offset)`.

    Returns `(-1, at)` on anything malformed rather than raising, because every
    caller here is a scanner over a file it did not produce and a bad byte should
    end the scan quietly -- a truncated file yields the fields before the
    truncation and no error, which is the honest answer.
    """
    value = 0
    shift = 0
    for _ in range(_MAX_VARINT_BYTES):
        if at >= len(data):
            return -1, at
        byte = data[at]
        at += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, at
        shift += 7
    return -1, at


def _skip_field(data: bytes, at: int, wire: int) -> int:
    """The offset just past a field this module does not decode."""
    if wire == 0:
        _value, at = _read_varint(data, at)
        return at
    if wire == 1:
        return at + 8
    if wire == 5:
        return at + 4
    if wire == 2:
        length, at = _read_varint(data, at)
        return -1 if length < 0 else at + length
    return -1


def _parse_metadata(meta: bytes) -> ManifestInfo | None:
    """The four scalar fields, or `None` if the walk does not survive."""
    info = ManifestInfo()
    at = 0
    while at < len(meta):
        tag, at = _read_varint(meta, at)
        if tag < 0:
            return None
        field, wire = tag >> 3, tag & 0x07
        if wire == 0:
            value, at = _read_varint(meta, at)
            if value < 0:
                return None
            if field == _FIELD_DEPOT_ID:
                info.depot_id = value
            elif field == _FIELD_GID:
                info.manifest_id = value
            elif field == _FIELD_FILENAMES_ENCRYPTED:
                info.filenames_encrypted = value != 0
            elif field == _FIELD_SIZE_ON_DISK:
                info.size_on_disk = value
        else:
            at = _skip_field(meta, at, wire)
            if at < 0:
                return None
    return info


def _sections(data: bytes):
    """Yield `(magic, payload)` for each section in the container.

    The layout is a flat run of `[uint32 magic][uint32 length][payload]`. Unknown
    magics are skipped rather than treated as the end, because the payload
    section is the largest part of the file and arrives *before* the metadata in
    practice -- stopping at the first surprise would mean reading nothing.
    """
    at = 0
    total = len(data)
    while at + 8 <= total:
        magic, length = struct.unpack_from("<II", data, at)
        at += 8
        if magic == EOF_MAGIC:
            return
        if length > total - at:
            return                      # truncated; whatever came before still counts
        if magic == METADATA_MAGIC:
            yield magic, data[at:at + length]
        at += length


def unwrap_zip(raw: bytes) -> bytes | None:
    """The first entry of a zipped manifest, or `None`.

    A manifest served inside a zip is a real thing that happens -- the entry is
    literally named `z` -- and it is detected by the `PK` header rather than by
    extension, because the wrapper is frequently saved with a `.manifest` name.

    **Public because two modules need it**: this one reads the header, and
    `cdn` reads the listing out of the same bytes. Steam's own content host
    serves a manifest wrapped; the mirror serves the same build unwrapped, and a
    parser that unwraps in one place and not the other would say the two routes
    disagree about what a manifest is.
    """
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            names = [n for n in zf.namelist() if not n.endswith("/")]
            if not names:
                return None
            # `manifest_*.manifest` first if the archive holds more than one
            # entry, so the real listing wins over a readme.
            names.sort(key=lambda n: (not n.lower().endswith(".manifest"), n))
            return zf.read(names[0])
    except (zipfile.BadZipFile, OSError, RuntimeError, zlib.error):
        return None


def read_from_bytes(raw: bytes, source: str = "<bytes>") -> ManifestInfo | None:
    """Header info for manifest bytes already in hand.

    Split out from `read` so the CDN path can check a body it fetched over HTTP
    without writing it to disk first. `read` is this plus the file handling, and
    the zip-wrapper unwrap applies identically to bytes either way -- the wrapper
    is routinely saved with a `.manifest` name, so the `PK` sniff cannot be keyed
    on the extension.
    """
    if len(raw) < 8:
        return None
    zipped = raw[:2] == b"PK"
    if zipped:
        try:
            raw = unwrap_zip(raw)
        except (OSError, zipfile.BadZipFile):
            return None
    for magic, payload in _sections(raw):
        if magic != METADATA_MAGIC:
            continue
        info = _parse_metadata(payload)
        if info is not None:
            info.source = source
            info.zipped = zipped
        return info
    return None


def read(path: Path | str) -> ManifestInfo | None:
    """The header of `path`, or `None` when it is not a manifest this can read.

    `None` is a normal answer and never an error: a lua package may contain a
    truncated sidecar, an unrelated `.manifest`, or nothing but the lua. Callers
    treat a miss as "fall back to `-manifest <id>` by number", which still
    fetches the right build -- it just cannot be checked against the listing.
    """
    p = Path(path).expanduser()
    try:
        if not p.is_file():
            return None
        raw = p.read_bytes()[:MAX_BYTES]
    except OSError:
        return None
    if len(raw) < 8:
        return None

    zipped = raw[:2] == b"PK"
    if zipped:
        inner = unwrap_zip(raw)
        if inner is None:
            return None
        raw = inner
        if len(raw) < 8:
            return None

    for magic, payload in _sections(raw):
        if magic != METADATA_MAGIC:
            continue
        info = _parse_metadata(payload)
        if info is None:
            return None
        info.source = str(p)
        info.zipped = zipped
        return info
    return None


def matches(path: Path | str, depot_id: int, manifest_id: int) -> bool:
    """Does this file really hold the depot and manifest its name claims?

    `False` covers both "no" and "could not tell" -- an unreadable file does not
    pass a check it was never able to make, and the caller decides what an
    unverifiable sidecar means. `read()` is there for that decision.
    """
    info = read(path)
    if info is None:
        return False
    return info.depot_id == int(depot_id) and info.manifest_id == int(manifest_id)


def name_matches(path: Path | str) -> bool:
    """Does the *name* parse as `<depot>_<manifest>.manifest`?

    Separate from `matches` because this asks about the filename alone, which is
    the only thing available when the bytes cannot be read at all.
    """
    import luatools

    try:
        luatools.from_manifest_name(Path(path).name)
    except ValueError:
        return False
    return True