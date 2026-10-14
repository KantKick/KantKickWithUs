"""Independent check: are the files on disk actually the manifest's files?

The downloader reports bytes *transferred*, so it is not evidence on its own.
This hashes every file against `sha_content` from the manifest, using our own
parser and Python's `hashlib` -- nothing from DepotDownloaderMod is trusted,
because DepotDownloaderMod is the thing under test.

    python verify_depot.py <destination-directory> [--package PATH]

`--package` is a directory or `.zip` holding the lua and its `.manifest`
sidecars, and **every depot in it is checked**. That is the shape an operator is
actually holding after a download, and it is the only way to audit a title with
more than one depot: this was hardcoded to depot 658621 and its bundled fixture,
which made it useless for anything except the run that produced it. Depots with
no sidecar are reported as unverified rather than skipped, because a silent skip
reads exactly like a pass.

Without `--package` it falls back to that fixture, so the documented one-depot
command still works.

A depot verifies when every entry the manifest names is accounted for: a file
present at the size the manifest states and hashing to its `sha_content`, or a
directory where the manifest lists a zero-length mapping. An entry the manifest
gives no hash for cannot be verified and is reported as wrong rather than
counted -- unverifiable is not the same as verified, and the direction that errs
is the one that matters.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from pathlib import Path

import cdn
import provider as provider_mod

# The 658620 fixture, kept for the no-`--package` call. `real_658621.manifest`
# is the sidecar that run shipped with; it is the only depot this can describe
# without being told which manifests to read.
FIXTURE_DEPOT = 658621
FIXTURE_MANIFEST = 2378265908064537538
FIXTURE = Path(__file__).with_name("real_658621.manifest")

MAX_LISTED = 15


@dataclass
class Result:
    """One depot's verdict. `ok` is the only thing callers should branch on."""

    depot: int
    manifest: int
    total: int = 0
    present: int = 0
    correct: int = 0
    bytes: int = 0
    why: str = ""
    source: str = ""
    wrong: list[tuple[str, int]] = field(default_factory=list)
    missing: list[tuple[str, int]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return (not self.why and bool(self.total) and self.present == self.total
                and not self.wrong and not self.missing)


def check_depot(dest: Path, depot: int, manifest_id: int, raw: bytes,
                key_hex: str = "", source: str = "") -> Result:
    """Hash every file one manifest names against what is on disk.

    `key_hex` is only needed for a filename-encrypted manifest, where the paths
    themselves are ciphertext. `enc` is False on every sidecar measured so far,
    and passing a key that is not needed costs nothing.

    The per-entry decision is `cdn.census_entry` rather than a third
    implementation of it. That is not tidiness: this tool and `cdn.tally` answer
    the same question, `fetch.py` marks a depot failed when `tally` disagrees with
    the disk, and the two once disagreed about whether a Steam manifest entry is a
    file or a directory. One rule, one place.
    """
    out = Result(depot=depot, manifest=manifest_id, source=source)

    entries, why = cdn.parse_manifest(raw, key_hex)
    if not entries:
        out.why = f"manifest would not parse: {why}"
        return out
    out.total = len(entries)

    for path, entry in sorted(entries.items()):
        state = cdn.census_entry(dest / path, entry, verify=True)
        if state == "ok":
            out.present += 1
            out.correct += 1
            out.bytes += entry.size
        elif state == "wrong":
            out.present += 1
            out.bytes += entry.size
            out.wrong.append((path, entry.size))
        else:
            out.missing.append((path, entry.size))

    return out


def report(result: Result) -> None:
    head = f"depot {result.depot}  manifest {result.manifest}"
    if result.source:
        head += f"  from {result.source}"
    print(f"\n{head}")
    if result.why:
        print(f"  {result.why}")
        return
    print(f"  files    : {result.total}")
    print(f"  present  : {result.present}/{result.total}")
    print(f"  verified : {result.correct}/{result.total}")
    print(f"  bytes    : {result.bytes:,}")
    for label, rows in (("wrong", result.wrong), ("missing", result.missing)):
        if rows:
            print(f"  {label}:")
            for name, size in rows[:MAX_LISTED]:
                print(f"    {size:>14,}  {name}")
            if len(rows) > MAX_LISTED:
                print(f"    ... and {len(rows) - MAX_LISTED} more")
    print("  " + ("matches the manifest" if result.ok else "DOES NOT MATCH"))


def from_package(dest: Path, spec: str, appid: int) -> list[Result]:
    """Every depot the package ships a sidecar for, checked against `dest`.

    `depot_manifests()` reads each sidecar's own metadata and refuses any whose
    contents contradict its filename, so a mismatch is reported and dropped
    rather than verified against the wrong build.
    """
    source = Path(spec).expanduser()
    package = provider_mod.Local(str(source)).fetch(appid)
    if package is None:
        return [Result(depot=0, manifest=0, why=f"{source} is not a usable package")]
    try:
        results: list[Result] = []
        for note in package.notes:
            print(f"note: {note}")

        sidecars = package.depot_manifests()
        if not sidecars:
            return [Result(depot=0, manifest=0,
                           why=f"{source} ships no .manifest sidecar to check against")]

        keys = {depot: entry.key for depot, entry in package.parsed().keys.items()}
        for depot, manifest_id in sorted(sidecars.items()):
            path = package.manifests[depot]
            try:
                raw = path.read_bytes()
            except OSError as exc:
                results.append(Result(depot=depot, manifest=manifest_id,
                                      why=f"could not read {path.name}: {exc}"))
                continue
            results.append(check_depot(dest, depot, manifest_id, raw,
                                       keys.get(depot, ""), path.name))

        return results
    finally:
        # Only ever a directory the tool made. `Local` leaves `workdir` None
        # when the operator pointed at their own directory, so `release` does
        # nothing there -- deleting that would be destroying their data. A
        # `finally` rather than a line before the return, because the two
        # refusals above leak exactly as much as the success path did.
        package.release()


def from_fixture(dest: Path) -> list[Result]:
    try:
        raw = FIXTURE.read_bytes()
    except OSError as exc:
        return [Result(depot=FIXTURE_DEPOT, manifest=FIXTURE_MANIFEST,
                       why=f"could not read {FIXTURE.name}: {exc}")]
    return [check_depot(dest, FIXTURE_DEPOT, FIXTURE_MANIFEST, raw,
                        source=FIXTURE.name)]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Check downloaded depot contents against their manifests.")
    parser.add_argument("dest", help="the directory the depots were written to")
    parser.add_argument("--package", default="",
                        help="a package directory, .zip, .lua or .manifest to "
                             "take the manifests from. Every depot it names is "
                             "verified. Omit it to use the bundled 658621 fixture.")
    parser.add_argument("--app", type=int, default=0,
                        help="app id, for the provider's own naming only")
    args = parser.parse_args(argv)

    dest = Path(args.dest).expanduser()
    if not dest.is_dir():
        print(f"{dest} is not a directory")
        return 2

    print(f"checking {dest}")
    results = from_package(dest, args.package, args.app) if args.package \
        else from_fixture(dest)

    for result in results:
        report(result)

    failed = [r for r in results if not r.ok]
    print()
    if not results:
        print("nothing was checked")
        return 2
    if failed:
        print(f"{len(results) - len(failed)}/{len(results)} depots match their manifests")
        for result in failed:
            print(f"  depot {result.depot} or {result.manifest}: did not verify")
        return 1
    total = sum(r.bytes for r in results)
    print(f"all {len(results)} depot(s) match their manifests ({total:,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
