"""Does `addappid(depot, 0, "<64 hex>")` carry a depot key, or a content hash?

Settled by construction rather than by consensus. A manifest whose metadata says
`filenames_encrypted` stores each path as base64(AES-ECB-wrapped-IV || CBC body).
Decrypting one with the depot key either yields a readable path or fails the
PKCS#7 check, and nothing else in the manifest needs a key. That makes a
filename-encrypted depot a free oracle: no CDN, no download, no Steam session.

Controls, because a test that cannot fail proves nothing:

- a deliberately wrong key, which must decrypt nothing;
- the *plaintext* depots in the same packages, which must parse with no key at
  all -- so "it parsed" is never mistaken for "the key worked".
"""
from __future__ import annotations

import sys

import cdn
import manifest as manifest_mod
import provider as provider_mod

# One that is encrypted is worth more than many that are not. Portal (401) and
# its sequel (620), Hades (1145361), and a few others that have shipped at least
# one filename-encrypted depot at some point.
APPIDS = (620, 1145361, 400, 1091500, 6202, 620, 2050650, 292030, 379720, 2622380)


def _payload(raw: bytes) -> bytes:
    for magic, body in cdn.sections(raw):
        if magic == cdn.PAYLOAD_MAGIC:
            return body
    return b""


def try_key(payload: bytes, candidate: str, label: str,
            encrypted: bool) -> tuple[int, str]:
    """Decrypt with `candidate`. `(entries recovered, first path)`.

    On an encrypted depot the count is the whole answer: zero means the key is
    wrong, and a positive count means every filename in the manifest decrypted,
    which a wrong key cannot manage to do by accident across thousands of
    records.
    """
    key = cdn.key_from_hex(candidate)
    if key is None:
        return 0, f"{label}: not 64 hex characters"
    entries = cdn._read_payload(payload, key, filenames_encrypted=encrypted)
    first = sorted(entries)[0] if entries else ""
    return len(entries), f"{label}: {len(entries)} path(s)" + (
        f", first {first!r}" if first else "")


def main() -> int:
    print("Oracle: a manifest with filenames_encrypted decrypts its paths only\n"
          "        with the correct depot key.\n")

    encrypted_ok = 0
    encrypted_tested = 0
    control_ok = 0
    control_total = 0
    plaintext_ok = 0
    plaintext_tested = 0
    saw_encrypted = 0

    # Every fetch unpacks into a directory the tool made, and this reads the
    # sidecars out of it, so it cannot be released per iteration -- the reads
    # happen inside the loop below. Held until the end, which is a one-shot
    # script: releasing each one as soon as its depot loop finishes would mean
    # re-indenting the whole body into a `try`, for no gain.
    held: list = []

    for appid in APPIDS:
        try:
            package = provider_mod.Ryuu().fetch(appid)
        except Exception as exc:  # noqa: BLE001 - provider misses are routine
            print(f"\n=== app {appid}: {exc}")
            continue
        if package is None:
            continue
        held.append(package)
        if package.lua is None:
            continue

        parsed = package.parsed()
        print(f"\n=== app {parsed.appid} {package.name!r}")
        print(f"  flag-0 depots: {len(parsed.hashes)}  flag-1 depots: {len(parsed.keys)}")

        for depot in sorted(parsed.hashes):
            path = package.manifests.get(depot)
            if path is None:
                continue
            raw = path.read_bytes()
            info = manifest_mod.read_from_bytes(raw)
            if info is None:
                continue
            payload = _payload(raw)

            if not info.filenames_encrypted:
                # Control for the parser itself: a plaintext depot needs no key,
                # so if this does not parse the parser is wrong, not the key.
                if plaintext_tested < 3:
                    plaintext_tested += 1
                    n, note = try_key(payload, parsed.hashes[depot],
                                      "plaintext depot, no key needed", False)
                    print(f"  depot {depot}: {note}")
                    if n:
                        plaintext_ok += 1
                continue

            saw_encrypted += 1
            if encrypted_tested >= 4:
                continue
            encrypted_tested += 1
            candidate = parsed.hashes[depot]
            print(f"  depot {depot}: filenames_encrypted=True, "
                  f"{info.size_on_disk} bytes on disk")
            print(f"    lua value  {candidate[:40]}...")
            n, note = try_key(payload, candidate, "with the flag-0 value", True)
            print(f"    {note}")
            if n:
                encrypted_ok += 1

            control_total += 1
            n, note = try_key(payload, "0" * 64, "CONTROL: a wrong key", True)
            print(f"    {note}")
            if n:
                control_ok += 1

    for package in held:
        package.release()

    print(f"\n{'=' * 62}")
    print(f"filename-encrypted depots found : {saw_encrypted}")
    print(f"  flag-0 value decrypted them    : {encrypted_ok} of {encrypted_tested}")
    print(f"  wrong key decrypted them       : {control_ok} of {control_total}")
    print(f"plaintext depots parsed with no key: {plaintext_ok} of {plaintext_tested}")
    print()
    if not encrypted_tested:
        print("VERDICT: untested -- no filename-encrypted depot in the packages "
              "fetched.")
        return 1
    if encrypted_ok == encrypted_tested and control_ok == 0:
        print("VERDICT: flag 0 IS a depot key.")
        print("         Every flag-0 value decrypted a real manifest into real")
        print("         paths; no wrong key decrypted anything.")
        return 0
    if encrypted_ok == 0:
        print("VERDICT: flag 0 is NOT a depot key.")
        return 1
    print("VERDICT: inconclusive -- see above.")
    return 1


if __name__ == "__main__":
    sys.exit(main())