"""Independent check: are the files on disk actually the manifest's files?

The downloader reports bytes *transferred*, so it is not evidence on its own.
This hashes every file against `sha_content` from the manifest, using our own
parser and Python's `hashlib` -- nothing from DepotDownloaderMod is trusted,
because DepotDownloaderMod is the thing under test.

    python verify_depot.py <destination-directory>

Where a destination directory is `<out>/<installdir>`, or anything else holding
the depot's files. It needs no manifest on disk: `real_658621.manifest` is the
fixture and describes depot 658621 / manifest 2378265908064537538.
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import cdn

DEPOT = 658621
MANIFEST = 2378265908064537538
FIXTURE = Path(__file__).with_name("real_658621.manifest")


def check(dest: Path) -> int:
    entries, why = cdn.parse_manifest(FIXTURE.read_bytes())
    if not entries:
        print(f"the fixture manifest would not parse: {why}")
        return 2
    print(f"manifest: {len(entries)} files, {why}")

    present = correct = 0
    wrong: list[tuple[str, int]] = []
    missing: list[tuple[str, int]] = []
    total_bytes = 0

    for path, entry in sorted(entries.items()):
        target = dest / path
        if not target.is_file() or target.stat().st_size != entry.size:
            missing.append((path, entry.size))
            continue
        digest = hashlib.sha1()
        with target.open("rb") as handle:
            for block in iter(lambda: handle.read(1 << 22), b""):
                digest.update(block)
        present += 1
        total_bytes += entry.size
        if entry.sha and digest.digest() == entry.sha:
            correct += 1
        else:
            wrong.append((path, entry.size))

    print(f"present  : {present}/{len(entries)}")
    print(f"verified : {correct}/{len(entries)}")
    print(f"bytes    : {total_bytes:,}")
    for label, rows in (("wrong", wrong), ("missing", missing)):
        if rows:
            print(f"\n{label}:")
            for name, size in rows[:15]:
                print(f"  {size:>14,}  {name}")
            if len(rows) > 15:
                print(f"  ... and {len(rows) - 15} more")
    ok = not wrong and not missing and present == len(entries)
    print("\n" + ("depot matches the manifest" if ok else "DOES NOT MATCH"))
    return 0 if ok else 1


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        raise SystemExit(2)
    raise SystemExit(check(Path(sys.argv[1]).expanduser()))