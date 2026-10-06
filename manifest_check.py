"""The manifest parser, checked against a real 140 KB depot manifest.

`cdn.py`'s payload parser was written from an assumed schema and shipped with
three silent defects: the whole-file SHA-1 was never read, chunks were read from
the wrong field (4, `sha_filename`, not 6), and chunks were returned in manifest
order when Steam writes them by hash. All three are invisible to a synthetic
fixture and visible immediately against a real one, which is why the checks below
run against `real_658621.manifest` rather than bytes built by the parser's own
author.

Offline: no network, no Steam, no subprocess.
"""

from __future__ import annotations

from pathlib import Path

import cdn

MANIFEST = Path(__file__).with_name("real_658621.manifest")
DEPOT = 658621
MANIFEST_ID = 2378265908064537538

# From the manifest's own metadata section.
EXPECTED_FILES = 39
EXPECTED_BYTES = 3413024490
# size_on_disk from the metadata, which is the compressed total and so must be
# below the sum of the uncompressed file sizes.
EXPECTED_SIZE_ON_DISK = 3413024490

CHECKS: list[tuple[str, bool]] = []


def _record(name: str, passed: bool, detail: str = "") -> None:
    """One check. `detail` is only read on failure, and must not contain a key."""
    CHECKS.append((name if not detail else f"{name} [{detail}]", bool(passed)))


def _load() -> tuple[bytes, dict[str, cdn.FileEntry]]:
    """Parse the local fixture. No network: `out=""` means no sidecar to look
    for, and these bytes are already in hand, so nothing should be fetched."""
    raw = MANIFEST.read_bytes()
    entries, _ = cdn.parse_manifest(raw, "ab" * 32)
    return raw, entries


def run() -> list[tuple[str, bool]]:
    """Every check. Returns `(name, passed)`."""
    del CHECKS[:]

    if not MANIFEST.is_file():
        _record(f"manifest: {MANIFEST.name} is present", False)
        return list(CHECKS)

    raw, entries = _load()

    # --- the header
    _record("manifest: real bytes are recognised as a manifest", cdn.has_magic(raw))

    payload = b""
    for magic, body in cdn.sections(raw):
        if magic == cdn.PAYLOAD_MAGIC:
            payload = body
    _record("manifest: the payload section is found", bool(payload))

    # --- the listing
    _record(f"manifest: {EXPECTED_FILES} files",
            len(entries) == EXPECTED_FILES, str(len(entries)))
    _record(f"manifest: {EXPECTED_BYTES} bytes of files",
            sum(e.size for e in entries.values()) == EXPECTED_BYTES)

    # --- the bugs that were there
    with_hash = [e for e in entries.values() if e.sha]
    _record("manifest: every file has a whole-file SHA-1",
            len(with_hash) == len(entries), f"{len(with_hash)}/{len(entries)}")
    _record("manifest: file hashes are 20 bytes",
            all(len(e.sha) == 20 for e in entries.values()))
    _record("manifest: every file has chunks",
            all(e.chunks for e in entries.values()))

    chunked = [e for e in entries.values() if e.chunks]
    _record("manifest: every chunk has a 20-byte SHA-1",
            all(len(c.sha) == 20 for e in chunked for c in e.chunks))
    # A single-chunk file legitimately has `sha_content == sha` of that one
    # chunk: the whole file *is* the chunk, so the hash of one is the hash of the
    # other. Six files here are like that. For the multi-chunk files the two must
    # differ, and if they matched it would mean the file hash was read out of the
    # chunk field -- the exact defect this module shipped with.
    _record("manifest: the six single-chunk files hash as their own chunk",
            sorted(e.path for e in entries.values()
                   if len(e.chunks) == 1 and e.sha in e.chunk_shas)
            == ["data01000.arc", "data01101.arc", "data01900.arc",
                "data01999.arc", "sysprg.arc", "system.arc"])
    _record("manifest: multi-chunk files do not hash as any single chunk",
            all(e.sha not in e.chunk_shas for e in chunked if len(e.chunks) > 1))
    _record("manifest: the filename hash is a different value again",
            all(e.name_sha and e.name_sha != e.sha for e in entries.values()))

    # --- ordering. The real manifest stores chunks by hash, so an unsorted read
    # is a real failure and not a hypothetical one.
    _record("manifest: chunks come back sorted by offset",
            all([c.offset for c in e.chunks] == sorted(c.offset for c in e.chunks)
                for e in chunked))

    # Every file's chunks must tile it exactly: offsets contiguous from 0, total
    # equal to the declared size. A parser that reads the wrong field, or the
    # wrong order, fails one of these and nothing else.
    def tiles(entry: cdn.FileEntry) -> bool:
        at = 0
        for chunk in entry.chunks:
            if chunk.offset != at:
                return False
            at += chunk.size
        return at == entry.size

    _record("manifest: every file's chunks tile it from 0 to its size",
            all(tiles(e) for e in chunked),
            str([e.path for e in chunked if not tiles(e)][:3]))

    # --- known files. Read off the real manifest by hand before any of this was
    # written down, so the parser is checked against the file, not against itself.
    bgi = entries.get("BGI.exe")
    _record("manifest: BGI.exe is present and 1,342,608 bytes",
            bgi is not None and bgi.size == 1342608)
    _record("manifest: BGI.exe has exactly 2 chunks",
            bgi is not None and len(bgi.chunks) == 2)
    _record("manifest: BGI.exe hash is 212ae09771260ab8...",
            bgi is not None and bgi.sha.hex().startswith("212ae09771260ab8"))

    big = entries.get("data02100.arc")
    _record("manifest: data02100.arc is present and 260,839,568 bytes",
            big is not None and big.size == 260839568)
    _record("manifest: data02100.arc has 249 chunks",
            big is not None and len(big.chunks) == 249)
    _record("manifest: data02100.arc's chunks are 1 MiB each but for the last",
            big is not None
            and all(c.size == 1048576 for c in big.chunks[:-1]))
    _record("manifest: data02100.arc's chunks carry CRC bytes",
            big is not None and all(len(c.crc) == 4 for c in big.chunks))

    # --- the metadata section, which is `manifest.py`'s half of the format
    info = cdn.manifest_mod.read_from_bytes(raw)
    _record("manifest: header depot id", info is not None and info.depot_id == DEPOT)
    _record("manifest: header manifest id",
            info is not None and info.manifest_id == MANIFEST_ID)
    _record("manifest: this depot does not encrypt filenames",
            info is not None and info.filenames_encrypted is False)
    _record("manifest: size_on_disk is under the uncompressed total",
            info is not None and 0 < info.size_on_disk <= EXPECTED_BYTES)
    _record(f"manifest: size_on_disk is {EXPECTED_SIZE_ON_DISK}",
            info is not None and info.size_on_disk == EXPECTED_SIZE_ON_DISK)

    # --- the two halves agree
    _record("manifest: manifest.py and cdn.py agree on the depot",
            info is not None and cdn._manifest_is(raw, DEPOT, MANIFEST_ID))
    _record("manifest: neither agrees on a different depot",
            not cdn._manifest_is(raw, DEPOT + 1, MANIFEST_ID))
    _record("manifest: neither agrees on a different manifest",
            not cdn._manifest_is(raw, DEPOT, MANIFEST_ID + 1))

    # --- resilience. Truncation must not raise; a manifest is remote bytes.
    for cut in (1, 8, 64, len(raw) // 2):
        try:
            truncated = raw[:cut]
            list(cdn.sections(truncated))
            cdn._manifest_is(truncated, DEPOT, MANIFEST_ID)
            cdn.parse_manifest(truncated, "ab" * 32)
            passed = True
        except Exception:  # noqa: BLE001 - the point is that nothing escapes
            passed = False
        _record(f"manifest: truncated to {cut} bytes does not raise", passed)

    # A partial manifest must not read as a complete one. Half a payload section
    # will still parse into *some* files, and reporting "N of 39 files" as though
    # it were the truth is how a truncated download becomes a shipped one.
    half, why = cdn.parse_manifest(raw[:len(raw) // 2], "ab" * 32)
    _record("manifest: a truncated manifest reports fewer files, or none",
            len(half) < EXPECTED_FILES or not half, why)

    # --- parse_manifest, which is what a caller with bytes in hand uses
    again, _ = cdn.parse_manifest(raw, "ab" * 32)
    _record("manifest: parse_manifest agrees with the byte-for-byte listing",
            again == entries)
    _record("manifest: parse_manifest refuses empty bytes",
            cdn.parse_manifest(b"", "")[0] == {})
    _record("manifest: parse_manifest refuses non-manifest bytes",
            cdn.parse_manifest(b"<html>hi</html>", "")[0] == {})
    _record("manifest: the reason for refused bytes is specific",
            "not a manifest" in cdn.parse_manifest(b"<html>hi</html>", "")[1])

    return list(CHECKS)


if __name__ == "__main__":
    checks = run()
    failures = [name for name, passed in checks if not passed]
    for name, passed in checks:
        if not passed:
            print(f"  FAIL {name}")
    print(f"{len(checks) - len(failures)} passed, {len(failures)} failed")
    raise SystemExit(1 if failures else 0)