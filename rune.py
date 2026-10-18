"""The RUNE payload, vendored and pinned. Hash it, do not download it.

**Why these bytes are here and not fetched.** RUNE keeps its payload current
over the network: `manifest.json` names both the download URL and the expected
`sha256`, and both come from the same origin, so the check proves the download
was not *corrupted* rather than that it is what the author published. Its
self-updater is worse -- it downloads an executable and runs it, with nothing
tying those bytes to the version that was advertised. Whoever controls that
repository branch gets code execution on the machine, silently, at launch.

This tool's position is already written down for gbe_fork and it applies here
unchanged: a crack has to work when the network does not and when upstream
moves, and a tool that silently downloads a different binary on a different day
is one whose behaviour nobody can reproduce.

So the payload is committed with a `MANIFEST.json` of per-file digests, and
`verify()` compares what is on disk against it. That is the useful half of an
updater with none of the rest: a swapped or truncated binary becomes a visible
diff rather than a surprise at run time.

**No network call exists in this module**, deliberately and permanently. That is
the whole point of it, and a check enforces it.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
VENDOR = HERE / "vendor" / "rune"
MANIFEST_NAME = "MANIFEST.json"

# The payloads RUNE ships, and what each is for. The names are the ones RUNE
# itself uses (`const.COMPONENT_DIRS`), so a folder can be read against its own
# documentation.
PROFILES = {
    "emu": "the regular profile: steam_api*.dll plus steam_emu.ini",
    "steakclient": "winmm.dll proxy deployment; needs Steamless run first",
    "steamclient": "the emulated client, loaded through rune.dll",
    "Steam stub patcher": "SteamStub removal by proxy, no unpacking",
}

# **RUNE's own profile names, as its CLI spells them, against the folder each
# one deploys from.** `regular` is RUNE's name for what it calls `rune_emu` in
# its manifest and keeps in a folder called `emu`; the mapping is spelled out
# here because the two names differ and a guess between them deploys the wrong
# files while reporting success.
PROFILE_DIRS = {
    "regular": "emu",
    "steakclient": "steakclient",
    "steamclient": "steamclient",
}
PROFILE_DEFAULT = "regular"
DRM_METHODS = ("steamless", "steamstub")
# The one DRM method that is not a Steamless run: the proxy patcher RUNE ships
# beside the profiles. Named as a folder because it is vendored as one.
DRM_DIRS = {"steamstub": "Steam stub patcher"}

# RUNE refuses this pair too (its `INCOMPATIBLE_PROFILE_DRM`): Steakclient
# deploys `winmm.dll`, which only works once Steamless has removed the stub, so
# asking for both means the second silently undoes the first.
INCOMPATIBLE = (("steakclient", "steamstub"),)


class Drift:
    """One payload file that is not what the manifest says."""

    def __init__(self, path: str, why: str, expected: str = "", got: str = "",
                 size: int = 0):
        self.path = path
        self.why = why
        self.expected = expected
        self.got = got
        self.size = size

    def describe(self) -> str:
        if self.why == "changed":
            return (f"{self.path}: sha256 {self.got[:16]} is not the pinned "
                    f"{self.expected[:16]} ({self.size:,} bytes)")
        if self.why == "missing":
            return f"{self.path}: pinned in the manifest and not on disk"
        return f"{self.path}: on disk and not in the manifest ({self.size:,} bytes)"

    def to_dict(self) -> dict:
        return {"path": self.path, "why": self.why,
                "expected": self.expected, "got": self.got, "bytes": self.size}


def manifest_path(root: Path | str = "") -> Path:
    return Path(root) / MANIFEST_NAME if root else VENDOR / MANIFEST_NAME


def sha256(path: Path, *, chunk: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(chunk), b""):
            digest.update(block)
    return digest.hexdigest()


def load(root: Path | str = "") -> dict:
    """The manifest, or `{}` when it is not there."""
    path = manifest_path(root)
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise ValueError(f"{path} is not readable JSON: {exc}") from exc


def profile_dir(profile: str, root: Path | str = "") -> Path:
    """`emu` / `steakclient` / `steamclient` / `Steam stub patcher` as a folder."""
    return (Path(root) if root else VENDOR) / profile


def payload(profile: str, name: str, root: Path | str = "") -> Path:
    """One file out of one profile, or a path that does not exist.

    A missing file is returned as a path rather than raised on, because the
    callers are deployment steps that report their own problems with the reason
    -- and "the file is not in the payload" is the same shape of message whether
    it is a missing engine or a missing emulator build.
    """
    return profile_dir(profile, root) / name


def verify(root: Path | str = "") -> list[Drift]:
    """Every file that is not what the manifest pins. Empty means untouched.

    **All three directions, because a manifest that only checks what it expects
    would miss the interesting one.** A missing file is a broken install; an
    extra file is someone having dropped something into the payload folder, and
    a tool that deploys "whatever is in there" would deploy it without a word.
    """
    base = Path(root) if root else VENDOR
    pinned = load(base)
    if not pinned:
        return [Drift(MANIFEST_NAME, "missing")]
    expected: dict[str, dict] = pinned.get("files") or {}
    found: list[Drift] = []

    for name in sorted(expected):
        item = base / name
        if not item.is_file():
            found.append(Drift(name, "missing", expected[name].get("sha256", "")))
            continue
        got = sha256(item)
        if got != expected[name].get("sha256"):
            found.append(Drift(name, "changed", expected[name].get("sha256", ""),
                               got, item.stat().st_size))
    for item in sorted(base.rglob("*")):
        if not item.is_file():
            continue
        name = item.relative_to(base).as_posix()
        if name == MANIFEST_NAME:
            continue
        if name not in expected:
            found.append(Drift(name, "extra", size=item.stat().st_size))
    return found


def describe() -> list[str]:
    """One line per profile, for `zaku tools manifest`."""
    pinned = load()
    versions = pinned.get("upstream_versions") or {}
    out = []
    for profile in sorted(PROFILES):
        folder = profile_dir(profile)
        if not folder.is_dir():
            out.append(f"{profile:<20} not vendored")
            continue
        count = sum(1 for p in folder.rglob("*") if p.is_file())
        size = sum(p.stat().st_size for p in folder.rglob("*") if p.is_file())
        out.append(f"{profile:<20} {count} file(s), {size:,} bytes -- "
                   f"{PROFILES[profile]}")
    if versions:
        out.append("")
        out.append("upstream versions recorded at vendoring: "
                   + ", ".join(f"{k} {v}" for k, v in sorted(versions.items())))
    out.append(f"vendored from: {pinned.get('source', 'unknown')}")
    out.append(f"on {pinned.get('vendored_at', 'unknown')}")
    return out


def complete(profile: str, root: Path | str = "") -> tuple[bool, str]:
    """Is this profile's payload whole? `(answer, why)`.

    A profile is *complete* when every file the manifest pins under it is
    present and hashes correctly -- not merely present, because a truncated
    payload that deploys is a patch that fails at run time with nothing to
    compare against.
    """
    base = Path(root) if root else VENDOR
    pinned = load(base)
    if not pinned:
        return False, (f"no {MANIFEST_NAME} in {base}; the payload has not "
                       f"been vendored, and it is not fetched either")
    prefix = profile.rstrip("/") + "/"
    names = [n for n in (pinned.get("files") or {}) if n.startswith(prefix)]
    if not names:
        return False, f"the manifest pins nothing under {prefix!r}"
    drifted = {d.path for d in verify(base)}
    wanted = [n for n in sorted(names) if n not in drifted]
    if not wanted:
        return False, (f"every file the manifest pins under {prefix!r} has "
                       f"drifted; re-vendor the payload rather than deploying it")
    if len(wanted) != len(names):
        return False, (f"{len(names) - len(wanted)} of {len(names)} pinned "
                       f"file(s) under {prefix!r} have drifted")
    return True, f"{len(names)} pinned file(s) verified under {prefix!r}"


def vendor_root() -> Path:
    """The folder to hand `zakuro-tool` as `--rune-dir`.

    RUNE's components are addressed relative to a RUNEAutoCracker root as
    `rune/emu`, `rune/steakclient`, `steamless/Steamless.CLI.exe` -- so the
    argument is *this* repo's `vendor/`, not `vendor/rune`. Pointing it at the
    wrong level produces a "no such payload" that reads like an install
    problem, so the level is this one function's whole job.
    """
    return HERE / "vendor"


def ready(profile: str = PROFILE_DEFAULT, drm: str = "steamless",
          root: Path | str = "") -> tuple[bool, str]:
    """May this be deployed at all? `(answer, why)`.

    **This is the interlock that makes the no-fetch rule ours.** Asked before a
    delegation and not after, because the tool on the other side has a
    `repair_missing_components` that re-downloads any folder it finds missing or
    empty, and that is exactly the silent fetch this module exists to prevent.
    Our payload is complete, so that repair has nothing to do -- but a
    *truncated* payload would be handed to it, and it would quietly go and get
    the missing bytes from upstream.

    So the check runs first and refuses. A payload that has drifted is a thing
    to re-vendor, never a thing to go and fix over the network.
    """
    base = Path(root) if root else VENDOR
    if profile not in PROFILE_DIRS:
        return False, (f"{profile!r} is not a RUNE profile; choose one of "
                       + ", ".join(sorted(PROFILE_DIRS)))
    if drm and drm not in DRM_METHODS:
        return False, (f"{drm!r} is not a DRM method; choose one of "
                       + ", ".join(DRM_METHODS))
    for bad_profile, bad_drm in INCOMPATIBLE:
        if profile == bad_profile and drm == bad_drm:
            return False, (f"the {bad_profile} profile deploys winmm.dll, which "
                           f"only works once {bad_drm}'s removal has run, so "
                           f"asking for both means one undoes the other")

    ok, why = complete(PROFILE_DIRS[profile], base)
    if not ok:
        return False, why
    folder = DRM_DIRS.get(drm)
    if folder:
        ok, why = complete(folder, base)
        if not ok:
            return False, f"{drm} needs the patcher payload: {why}"
    return True, (f"{why}; nothing will be fetched, because a payload that "
                  f"needed fetching would have been refused here")