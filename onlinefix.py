"""Installing a prebuilt online fix from `online-fix.me`.

The source is DepotDL's `OnlineFixService.cs` (Apache-2.0, 31 KB), translated
rather than reinvented. What it does: search the site for a title, take the best
name match, open the game page, follow the "download fix from server" link to the
file host, pick the archive, download it, extract it with the site's published
password, and copy the result into the game folder.

**No browser, and the C# needed one only by accident.** DepotDL drives a headless
Chromium through Puppeteer, carries cookies from `online-fix.me` to
`uploads.online-fix.me`, and clicks the button by its Russian text. Measured on
2026-10-23: the search results and game pages are server-rendered `windows-1251`
DLE pages, the download button is a plain `<a href>`, and the uploads host serves
an open Apache-style directory listing — the whole path answers 200 to
`urllib` with a desktop user agent, no cookies and no script execution. So there
is no Chromium download, no Playwright dependency, and no login step here; where
the button is missing the failure names the page it looked at instead of guessing.

What is *not* avoided: extracting the archive. `online-fix.me` is the password
and the files are `.rar`/`.zip`/`.7z`. Zip goes through `zipfile`; RAR and 7z need
7-Zip or WinRAR, located the same way `archive.py` locates them, and refused by
name when neither is installed.

Two things the C# does that are kept because they are not cosmetic:

- **A STAR emulator is removed first.** It restores `steam_api*.dll.bak` and
  deletes `STAR/` plus the launcher the emulator wrote; leaving both in place
  puts two Steam API implementations in one process.
- **`.onlinefix_applied` is written.** One marker, so a second run against the
  same folder can say so rather than layering a second fix.
"""

from __future__ import annotations

import difflib
import http.cookiejar
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import safepath

BASE = "https://online-fix.me"
SEARCH_URL = BASE + "/index.php?do=search&subaction=search&story="
ARCHIVE_PASSWORD = "online-fix.me"
MARKER = ".onlinefix_applied"
MATCH_THRESHOLD = 0.5
DOWNLOAD_TEXT = "Скачать фикс с сервера"
ARCHIVE_SUFFIXES = (".rar", ".zip", ".7z")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36")
TIMEOUT = 30
ATTEMPTS = 3

# Where the packers live, copied from `archive.CANDIDATES` rather than imported:
# that module's job is packing, and an extractor is the other direction.
UNPACKERS = (
    ("7z", (r"C:\Program Files\7-Zip\7z.exe",
            r"C:\Program Files (x86)\7-Zip\7z.exe")),
    ("unrar", (r"C:\Program Files\WinRAR\UnRAR.exe",
               r"C:\Program Files (x86)\WinRAR\UnRAR.exe")),
)


class Refused(RuntimeError):
    """The site, the archive or the folder answered in a way that stops a run."""


@dataclass
class Hit:
    title: str
    url: str
    ratio: float = 0.0

    def to_dict(self) -> dict:
        return {"title": self.title, "url": self.url,
                "ratio": round(self.ratio, 3)}


@dataclass
class Result:
    ok: bool = False
    title: str = ""
    page: str = ""
    archive: str = ""
    tool: str = ""
    written: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    marker: str = ""
    reason: str = ""
    dry_run: bool = False

    def to_dict(self) -> dict:
        return {"ok": self.ok, "title": self.title, "page": self.page,
                "archive": self.archive, "tool": self.tool,
                "written": list(self.written), "removed": list(self.removed),
                "marker": self.marker, "reason": self.reason,
                "dry_run": self.dry_run}


# --------------------------------------------------------------------- the web

_OPENER: urllib.request.OpenerDirector | None = None


def opener() -> urllib.request.OpenerDirector:
    """One opener with a cookie jar, shared by every request in a run.

    The uploads host sets a signed `online_fix_auth` cookie on the directory
    listing and refuses the archive without it: measured 2026-10-23, the file
    answers `401` with no cookie and `403` with the Referer alone. A port that
    used a bare `urlopen` per call would get the listing, then be told it may not
    download what it just listed.
    """
    global _OPENER
    if _OPENER is None:
        jar = http.cookiejar.CookieJar()
        _OPENER = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(jar))
        _OPENER.addheaders = [("User-Agent", UA),
                              ("Accept-Language", "ru,en;q=0.8")]
    return _OPENER


def _request(url: str, *, referer: str = "", data: bytes | None = None
             ) -> urllib.request.Request:
    headers = {"User-Agent": UA, "Accept-Language": "ru,en;q=0.8"}
    if referer:
        headers["Referer"] = referer
    return urllib.request.Request(url, headers=headers, data=data)


def decode(raw: bytes, charset: str = "") -> str:
    """The page's text, in the encoding it actually uses.

    `online-fix.me` answers `charset=windows-1251`; decoding that as UTF-8 yields
    a page of replacement characters where every link label used to be, which is
    how a scraper comes to believe a site has no download button.
    """
    for encoding in (charset, "utf-8", "cp1251"):
        if not encoding:
            continue
        try:
            return raw.decode(encoding)
        except (LookupError, UnicodeDecodeError):
            continue
    return raw.decode("cp1251", errors="replace")


def fetch(url: str, *, referer: str = "", data: bytes | None = None,
          timeout: float = TIMEOUT,
          attempts: int = ATTEMPTS) -> tuple[str, str]:
    """`(text, final url)`, retried, with the encoding read off the headers."""
    last = ""
    for attempt in range(attempts):
        try:
            with opener().open(_request(url, referer=referer, data=data),
                               timeout=timeout) as response:
                raw = response.read()
                charset = (response.headers.get_content_charset()
                           if hasattr(response.headers, "get_content_charset")
                           else "") or ""
                return decode(raw, charset), response.geturl()
        except (urllib.error.URLError, urllib.error.HTTPError,
                TimeoutError, OSError) as exc:
            last = f"{type(exc).__name__}: {exc}"
            if attempt < attempts - 1:
                time.sleep(1.5 * (attempt + 1))
    raise Refused(f"could not fetch {url} ({last})")


_ANCHOR = re.compile(r'<a\b[^>]*href="([^"]+)"[^>]*>(.*?)</a>', re.I | re.S)
_TAGS = re.compile(r"<[^>]+>")


def anchors(html: str) -> list[tuple[str, str]]:
    """`(href, visible text)` for every anchor, in page order."""
    from html import unescape
    out = []
    for match in _ANCHOR.finditer(html):
        text = unescape(_TAGS.sub(" ", match.group(2)))
        out.append((match.group(1), " ".join(text.split())))
    return out


def ratio(want: str, got: str) -> float:
    """How alike two titles are, 0 to 1. Case-blind, whitespace-collapsed."""
    left = " ".join((want or "").lower().split())
    right = " ".join((got or "").lower().split())
    if not left or not right:
        return 0.0
    return difflib.SequenceMatcher(None, left, right).ratio()


def search_hits(html: str, name: str = "") -> list[Hit]:
    """Game links in a search results page, scored against `name`.

    The results page emits the same game more than once -- a thumbnail anchor
    with no text, then the title anchor, then a `#comment` anchor -- so the label
    is taken from the longest text for that URL rather than the first. Taking the
    first is how a scorer sees an empty title at ratio 0 and reports no match for
    a game that is on the page.
    """
    seen: dict[str, Hit] = {}
    for href, text in anchors(html):
        if "/games/" not in href:
            continue
        url = urllib.parse.urljoin(BASE + "/", href).split("#", 1)[0]
        had = seen.get(url)
        if had is None or len(text) > len(had.title):
            seen[url] = Hit(title=text, url=url, ratio=ratio(name, text))
    return list(seen.values())


def search(name: str) -> list[Hit]:
    """Results for `name`, through the site's own POST search form.

    The GET form (`index.php?do=search&subaction=search&story=`) is accepted and
    ignored: measured 2026-10-23 it answers with the latest-articles page, so a
    search for one game returned whatever was published that week. The POST body
    is what actually filters, which is why the C# browser works and a naive GET
    port would quietly install the wrong game's fix.
    """
    fields = {
        "do": "search", "subaction": "search", "search_start": "0",
        "full_search": "0", "result_from": "1", "story": name,
    }
    body = urllib.parse.urlencode(fields, encoding="cp1251").encode("ascii")
    text, _ = fetch(BASE + "/index.php?do=search", data=body)
    return search_hits(text, name)


def best(hits: list[Hit], name: str = "") -> Hit | None:
    scored = [h for h in hits if not name or h.ratio]
    if not scored:
        return None
    winner = max(scored, key=lambda h: h.ratio)
    return winner if winner.ratio >= MATCH_THRESHOLD else None


def fix_link(html: str, page_url: str) -> str:
    """The "download fix from server" href, absolute, or `""`.

    Matched on the label the site uses. The C# clicks it; here the href is read
    straight out of the markup, which is the same link without a browser.
    """
    for href, text in anchors(html):
        if DOWNLOAD_TEXT.lower() in text.lower():
            return urllib.parse.urljoin(page_url, href)
    return ""


def listing_links(html: str, url: str) -> tuple[list[str], list[str]]:
    """`(subdirectories, archives)` from an Apache-style index page."""
    dirs: list[str] = []
    files: list[str] = []
    for href, _text in anchors(html):
        if href.startswith(".."):
            continue
        target = urllib.parse.urljoin(url, href)
        path = urllib.parse.urlparse(target).path.lower()
        if path.endswith("/"):
            dirs.append(target)
        elif path.endswith(ARCHIVE_SUFFIXES):
            files.append(target)
    return dirs, files


def _is_fix_folder(url: str) -> bool:
    name = urllib.parse.unquote(url.rstrip("/").rsplit("/", 1)[-1])
    return bool(re.search(r"fix|repair", name, re.I))


def find_archive(start_url: str, *, depth: int = 2,
                 emit=lambda _line: None) -> str:
    """The fix archive under `start_url`, preferring `fix`/`repair` folders.

    **Root archives are the game, not the fix.** The host says so itself when
    asked for one: *"You cannot download game files directly from the server.
    You can access and download only files that are located in Fix Repair
    folder."* A `Dungeon Defenders` upload holds a 10 GB game `.rar` at the root
    and the 17 MB fix in `Fix Repair/`; returning the first archive found is how
    a port downloads ten gigabytes and then gets a 403.
    """
    seen: set[str] = set()

    def walk(url: str, level: int) -> str:
        if url in seen or level > depth:
            return ""
        seen.add(url)
        html, final = fetch(url)
        dirs, files = listing_links(html, final)
        preferred = [d for d in dirs if _is_fix_folder(d)]
        for child in preferred:
            hit = walk(child, level + 1)
            if hit:
                return hit
        if files and level > 0:
            return sorted(files)[0]
        if files and not dirs:
            return sorted(files)[0]
        if not preferred:
            for child in dirs:
                hit = walk(child, level + 1)
                if hit:
                    return hit
        emit(f"no archive at {url}; {len(dirs)} subfolder(s) checked")
        return ""

    found = walk(start_url, 0)
    if not found:
        raise Refused(f"no .rar/.zip/.7z archive under {start_url}")
    return found


def download(url: str, dest: Path, *, referer: str = "",
             emit=lambda _line: None) -> Path:
    """Stream `url` to `dest`, three attempts, no partial file left behind."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    last = ""
    for attempt in range(ATTEMPTS):
        try:
            with opener().open(_request(url, referer=referer),
                               timeout=TIMEOUT) as response:
                total = int(response.headers.get("Content-Length") or 0)
                done = 0
                with dest.open("wb") as handle:
                    while True:
                        block = response.read(1 << 20)
                        if not block:
                            break
                        handle.write(block)
                        done += len(block)
                        if total:
                            emit(f"  {done * 100 // total}% "
                                 f"({done >> 20}/{total >> 20} MiB)")
            if dest.is_file() and dest.stat().st_size:
                return dest
            last = "empty response"
        except (urllib.error.URLError, urllib.error.HTTPError,
                TimeoutError, OSError) as exc:
            last = f"{type(exc).__name__}: {exc}"
        if attempt < ATTEMPTS - 1:
            time.sleep(2.0 * (attempt + 1))
    dest.unlink(missing_ok=True)
    raise Refused(f"download failed after {ATTEMPTS} attempts: {last}")


# ------------------------------------------------------------------ extraction

def unpacker() -> tuple[str, Path]:
    """`(name, path)` for an extractor, or a refusal naming both programs."""
    for name, candidates in UNPACKERS:
        for candidate in candidates:
            if Path(candidate).is_file():
                return name, Path(candidate)
        found = shutil.which(name)
        if found:
            return name, Path(found)
    looked = ", ".join(p for _n, paths in UNPACKERS for p in paths)
    raise Refused(
        "no extractor is installed, so the fix archive cannot be opened. "
        f"Install 7-Zip or WinRAR (looked in {looked}).")


def extract(archive: Path, dest: Path) -> str:
    """Unpack `archive` into `dest`. Returns the tool that did it."""
    dest.mkdir(parents=True, exist_ok=True)
    if archive.suffix.lower() == ".zip":
        try:
            with zipfile.ZipFile(archive) as bundle:
                bundle.extractall(dest, pwd=ARCHIVE_PASSWORD.encode())
            return "zipfile"
        except (zipfile.BadZipFile, RuntimeError, NotImplementedError):
            pass       # AES or a damaged index: the external tool handles both.
    name, tool = unpacker()
    if name == "7z":
        argv = [str(tool), "x", "-y", f"-p{ARCHIVE_PASSWORD}",
                f"-o{dest}", str(archive)]
    else:
        argv = [str(tool), "x", "-y", f"-p{ARCHIVE_PASSWORD}",
                str(archive), str(dest) + os.sep]
    done = subprocess.run(argv, capture_output=True, text=True, timeout=600)
    if done.returncode != 0:
        tail = (done.stderr or done.stdout or "").strip().splitlines()
        raise Refused(f"{name} could not open {archive.name}: "
                      f"{tail[-1] if tail else f'exit {done.returncode}'}")
    return name


# ----------------------------------------------------------------------- apply

def remove_star(game_dir: Path) -> list[str]:
    """Undo a STAR emulator, the way the C# does before installing a fix.

    Restoring `*.bak` matters more than deleting: a game that shipped its own
    `steam_api64.dll` got it replaced, and the fix expects the original back.
    """
    root = Path(game_dir)
    removed: list[str] = []
    cleared: set[Path] = set()
    for name in ("steam_api.dll.bak", "steam_api64.dll.bak",
                 "libsteam_api.so.bak", "libsteam_api.dylib.bak"):
        for backup in root.rglob(name):
            original = backup.with_name(backup.name[:-4])
            shutil.copy2(backup, original)
            backup.unlink()
            cleared.add(backup.parent)
            removed.append(str(backup.relative_to(root)))
    for folder in list(root.rglob("STAR")):
        if folder.is_dir():
            shutil.rmtree(folder, ignore_errors=True)
            removed.append(str(folder.relative_to(root)))
    for folder in cleared:
        stray = folder / "steam_appid.txt"
        if stray.is_file():
            stray.unlink()
            removed.append(str(stray.relative_to(root)))
    for name in ("Launch.bat", "launch.sh"):
        for script in root.rglob(name):
            if script.is_file():
                script.unlink()
                removed.append(str(script.relative_to(root)))
    return removed


def merge(source: Path, game_dir: Path, *, dry_run: bool = False) -> list[str]:
    """Copy everything under `source` into `game_dir`, contained and recorded.

    Contained because this is a folder of files written by somebody else and
    named `..\\..\\Start Menu`: `safepath` refuses anything resolving outside the
    game folder, and a refusal aborts rather than skipping the one entry.
    """
    root = Path(game_dir)
    written: list[str] = []
    for item in sorted(source.rglob("*")):
        if not item.is_file():
            continue
        relative = item.relative_to(source)
        target = safepath.require(root, root / relative,
                                  what=f"the fix's {relative}")
        if dry_run:
            written.append(str(relative))
            continue
        safepath.makedirs(root, target.parent)
        safepath.copy(item, root, target)
        written.append(str(relative))
    return written


def install(game_dir: Path | str, name: str = "", *, dry_run: bool = False,
            keep: str = "", emit=lambda _line: None) -> Result:
    """Search, download, unpack and apply. Returns a `Result`, never raises."""
    root = Path(game_dir)
    if not root.is_dir():
        return Result(reason=f"{root} is not a directory")
    query = (name or root.name).strip()
    try:
        hits = search(query)
        winner = best(hits, query)
        if winner is None:
            return Result(reason=f'no online-fix match for "{query}" '
                                 f"({len(hits)} result(s))", title=query)
        emit(f'match: {winner.title!r} ({winner.ratio:.0%}) {winner.url}')
        page, page_url = fetch(winner.url, referer=BASE + "/")
        link = fix_link(page, page_url)
        if not link:
            return Result(reason=f"no download link on {page_url}",
                          title=winner.title, page=page_url)
        emit(f"file host: {link}")
        archive_url = find_archive(link, emit=emit)
        emit(f"archive: {archive_url}")
        with tempfile.TemporaryDirectory(prefix="zaku-onlinefix-") as work:
            archive = download(archive_url, Path(work) / Path(
                urllib.parse.urlparse(archive_url).path).name,
                referer=urllib.parse.urljoin(archive_url, "./"), emit=emit)
            if keep:
                shutil.copy2(archive, keep)
                emit(f"kept {keep}")
            unpacked = Path(work) / "unpacked"
            tool = extract(archive, unpacked)
            emit(f"unpacked with {tool}")
            removed = remove_star(root) if not dry_run else []
            written = merge(unpacked, root, dry_run=dry_run)
            # **An archive that unpacks to nothing is not an install.**
            # The package can be a tree of empty directories, or hold only
            # the `*.url` launchers `remove_star` has already deleted -- and
            # the second shape is worse than useless, because the game is
            # now missing files with a success line printed over the top of
            # it. Aether's changelog records this exact failure on a Tauri
            # installer, which is where the guard came from; the count is
            # what makes "nothing" and "installed" different sentences.
            if not written:
                return Result(ok=False, title=winner.title, page=page_url,
                              archive=archive_url, tool=tool,
                              removed=removed, dry_run=dry_run,
                              reason="the archive unpacked to no files, so "
                                     "there was nothing to apply")
            marker = ""
            if not dry_run:
                marker = str(safepath.write_text(
                    root, root / MARKER,
                    f"online-fix.me\n{winner.title}\n{archive_url}\n").relative_to(root))
    except Refused as exc:
        return Result(reason=str(exc), title=query)
    return Result(ok=True, title=winner.title, page=page_url,
                  archive=archive_url, tool=tool, written=written,
                  removed=removed, marker=marker, dry_run=dry_run)


def applied(game_dir: Path | str) -> bool:
    return (Path(game_dir) / MARKER).is_file()


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        description="Install a prebuilt online fix from online-fix.me.")
    parser.add_argument("game", help="the game's directory")
    parser.add_argument("--name", default="",
                        help="title to search for (default: the folder name)")
    parser.add_argument("--dry-run", action="store_true",
                        help="say what would be written and stop")
    parser.add_argument("--search", default="",
                        help="only search, and list the matches")
    args = parser.parse_args(argv)

    if args.search:
        for hit in sorted(search(args.search), key=lambda h: -h.ratio)[:10]:
            print(f"{hit.ratio:5.0%}  {hit.title}  {hit.url}")
        return 0

    result = install(args.game, args.name, dry_run=args.dry_run,
                     emit=lambda line: print(line, file=sys.stderr))
    print(result.reason if not result.ok else
          f"{result.title}: {len(result.written)} file(s) from {result.archive}")
    return 0 if result.ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
