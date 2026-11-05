"""Browsing cs.rin.ru, and reading the files a thread points at.

Steam Underground (`cs.rin.ru`) is a phpBB board: per-game `[Info]` threads in
the content-sharing forums, with depot lists, manifest ids and upload links in
the posts. It is the place a manifest id or a clean-file upload usually comes
from, which is why this tool wants to read it rather than be told about it.

**It is signed in or it is nothing.** The index answers anonymously; a forum
(`f=20` Developer Forum, `f=22` Steam Content Sharing) answers **401 to a plain
request with no session** -- measured 2026-10-21 and recorded in `HANDOVER.md`
§2b. So there is no guest mode here to fall back to, and the refusal says so
rather than reporting an empty result. What it will not do is log in for you:
the cookie comes from the operator (`zaku auth csrin --cookie`), for the reason
`fixauth.py` gives about every other credential in this tool.

**Parsing is by the board's own markup, not by a browser.** phpBB renders topic
rows as `<dl class="row-item">` blocks with a `topictitle` anchor and `posts` /
`views` counts, and attachment links as `download/file.php?id=N`. Nothing here
runs JavaScript, follows a redirect chain for you, or clicks anything.

**A thread is read as two lists, and the split matters.** Attachments
(`download/file.php?id=N`) are files the board is serving, gated by the same
session as the page. Everything else is a `links` entry: the mirrors people post
(1fichier, pixeldrain, Google Drive, the author's own host). The first list is
what `zaku csrin get` queues by default; the second is there because half the
useful uploads on that board are not attachments and pretending otherwise would
make the browser useless for exactly the threads it is for.
"""

from __future__ import annotations

import http.cookiejar
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any

import fixauth
import log

BASE = "https://cs.rin.ru/forum"

# The board is a phpBB behind a CDN, and the UA is not a disguise: a plain
# `Python-urllib` request to a member forum is answered 401 as well, so the
# difference between the two would only ever show up as a mystery.
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36")
TIMEOUT = 30
ATTEMPTS = 3

# What phpBB says when it wants a session, in the three forms it uses: the
# redirect to the login form, the "not authorised" page, and the guest notice.
# Matched case-insensitively against the body, because a member forum answers
# **200 with a login page** as often as it answers 401 -- and a parser that only
# read the status code would report "0 topics found" for a thread that is
# sitting right there behind a login.
LOGIN_PHRASES = (
    "you must be logged in",
    "you need to be logged in",
    "you are not authorised",
    "not authorised to read this forum",
    "information\n\n  you are not logged in",     # the board's own guest block
)

AUTH_HINT = ("cs.rin.ru needs a session for this page. Log in there once, then "
             "run `zaku auth csrin --cookie` with the forum's own Cookie header "
             "(F12 -> Network -> any viewtopic request -> Request Headers -> "
             "Cookie).")

# phpBB's own links, which are not download targets and would otherwise fill a
# queue with `ucp.php`, `memberlist.php` and the reply buttons.
_IGNORED_PATHS = ("/ucp.php", "/memberlist.php", "/posting.php", "/search.php",
                  "/mcp.php", "/report.php", "/faq.php", "/viewonline.php",
                  "/download/file.php?mode=view")


class Refused(RuntimeError):
    """The board answered in a way that stops a run."""


@dataclass
class Topic:
    """One row from a forum listing or a search result."""

    topic_id: str
    title: str
    url: str = ""
    replies: int = 0
    views: int = 0
    forum_id: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"topic_id": self.topic_id, "title": self.title,
                "url": self.url, "replies": self.replies,
                "views": self.views, "forum_id": self.forum_id}


@dataclass
class Download:
    """One attachment the board is serving, ready to be queued."""

    url: str
    name: str
    attachment_id: str
    post_id: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"url": self.url, "name": self.name,
                "attachment_id": self.attachment_id, "post_id": self.post_id}


@dataclass
class Link:
    """One external mirror posted in a thread."""

    url: str
    label: str
    host: str = ""
    post_id: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"url": self.url, "label": self.label, "host": self.host,
                "post_id": self.post_id}


@dataclass
class Thread:
    """A topic page: what it is called, and what it points at."""

    topic_id: str
    title: str = ""
    url: str = ""
    downloads: list[Download] = field(default_factory=list)
    links: list[Link] = field(default_factory=list)
    pages: int = 1

    def to_dict(self) -> dict[str, Any]:
        return {"topic_id": self.topic_id, "title": self.title, "url": self.url,
                "pages": self.pages,
                "downloads": [d.to_dict() for d in self.downloads],
                "links": [link.to_dict() for link in self.links]}


@dataclass
class Search:
    """A search's answer, kept as one object so `--json` has a shape."""

    term: str
    url: str
    topics: list[Topic] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"term": self.term, "url": self.url,
                "topics": [t.to_dict() for t in self.topics]}


# ------------------------------------------------------------------ URL shapes

def forum_url(forum_id: str = "", page: int = 0) -> str:
    """A forum listing, page 0 first. `start` is a post count in phpBB."""
    query: dict[str, str] = {}
    if forum_id:
        query["f"] = str(forum_id)
    if page:
        query["start"] = str(page * 25)
    tail = f"?{urllib.parse.urlencode(query)}" if query else ""
    return BASE + "/viewforum.php" + tail


def search_url(term: str, forum_id: str = "", page: int = 0) -> str:
    """The board's own search, in the shape its form submits.

    `sf=titleonly` because the threads this tool is looking for are named after
    the game -- a body search returns every reply that mentions the title, which
    for a popular title is hundreds of posts about it and none of the thread.
    """
    query = {
        "keywords": term,
        "terms": "all",
        "sf": "titleonly",
        "sr": "topics",
        "sk": "t",
        "sd": "d",
        "st": "0",
    }
    if forum_id:
        query["fid[]"] = str(forum_id)
    if page:
        query["start"] = str(page * 25)
    return BASE + "/search.php?" + urllib.parse.urlencode(query)


def topic_url(topic_id: str | int, start: int = 0) -> str:
    """One topic page. `start` is the post offset, exactly as phpBB takes it."""
    query = {"t": str(topic_id)}
    if start:
        query["start"] = str(start)
    return BASE + "/viewtopic.php?" + urllib.parse.urlencode(query)


def absolute(href: str, page_url: str = BASE + "/") -> str:
    """Resolve a board link, and drop the session id phpBB puts in every one.

    The `sid` in a topic link is the *reader's* session, so keeping it means a
    URL that only works for the person who copied it, and writing it anywhere
    means writing somebody's session id down. It is removed here rather than at
    the call sites because every call site would otherwise have to remember.
    """
    joined = urllib.parse.urljoin(page_url, (href or "").strip())
    parts = urllib.parse.urlsplit(joined)
    kept = [(k, v) for k, v in urllib.parse.parse_qsl(parts.query,
                                                      keep_blank_values=True)
            if k.lower() != "sid"]
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path,
                                    urllib.parse.urlencode(kept), ""))


def topic_id_of(url: str) -> str:
    """The `t=` value of a topic URL, or `""`. Accepts a bare id too."""
    text = (url or "").strip()
    if text.isdigit():
        return text
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(text).query)
    found = (query.get("t") or [""])[0]
    return found if found.isdigit() else ""


# ---------------------------------------------------------------- page reading

_ANCHOR = re.compile(r"<a\b([^>]*)>(.*?)</a>", re.I | re.S)
_HREF = re.compile(r'href\s*=\s*"([^"]*)"', re.I)
_CLASS = re.compile(r'class\s*=\s*"([^"]*)"', re.I)
_TAGS = re.compile(r"<[^>]+>")
_ROW = re.compile(r'<dl\b[^>]*class="[^"]*row-item[^"]*"[^>]*>(.*?)</dl>',
                  re.I | re.S)
_COUNT = re.compile(r'class="[^"]*(posts|views)[^"]*"[^>]*>\s*([\d.,]+)',
                    re.I)
_POST_ANCHOR = re.compile(r'id="p(\d+)"', re.I)
_TITLE = re.compile(r"<h2\b[^>]*>(.*?)</h2>", re.I | re.S)


def text_of(html: str) -> str:
    """Visible text of a fragment, whitespace collapsed."""
    from html import unescape
    return " ".join(unescape(_TAGS.sub(" ", html or "")).split())


def anchors(html: str) -> list[tuple[str, str, str]]:
    """`(href, text, class)` for every anchor, in page order."""
    out: list[tuple[str, str, str]] = []
    for match in _ANCHOR.finditer(html or ""):
        attrs, body = match.group(1), match.group(2)
        href = _HREF.search(attrs)
        if not href:
            continue
        klass = _CLASS.search(attrs)
        out.append((href.group(1), text_of(body),
                    klass.group(1).lower() if klass else ""))
    return out


def _count(block: str, which: str) -> int:
    for match in _COUNT.finditer(block):
        if match.group(1).lower() == which:
            digits = re.sub(r"\D", "", match.group(2))
            return int(digits) if digits else 0
    return 0


def _forum_of(url: str) -> str:
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
    return (query.get("f") or [""])[0]


def topic_rows(html: str, page_url: str = BASE + "/") -> list[Topic]:
    """Topic rows from a forum listing.

    Two shapes are read: the `row-item` block a forum listing uses, and the bare
    `topictitle` anchors a search results page emits. **The block is tried
    first and the anchors are the fallback**, because a listing with no counts
    is still a usable listing -- whereas a parser that demanded `row-item` would
    return nothing at all for a search result, and "no topics found" is the
    wrong answer to give somebody about a page full of topics.
    """
    found: dict[str, Topic] = {}
    for block in _ROW.findall(html or ""):
        anchor = next(((href, label) for href, label, klass in anchors(block)
                       if "topictitle" in klass), None)
        if anchor is None:
            continue
        url = absolute(anchor[0], page_url)
        topic_id = topic_id_of(url)
        if not topic_id:
            continue
        found[topic_id] = Topic(topic_id=topic_id, title=anchor[1].strip(),
                                url=url, replies=_count(block, "posts"),
                                views=_count(block, "views"),
                                forum_id=_forum_of(url))
    for href, label, klass in anchors(html):
        if "topictitle" not in klass:
            continue
        url = absolute(href, page_url)
        topic_id = topic_id_of(url)
        if topic_id and topic_id not in found:
            found[topic_id] = Topic(topic_id=topic_id, title=label.strip(),
                                    url=url, forum_id=_forum_of(url))
    return list(found.values())


def thread_title(html: str) -> str:
    """The `<h2>` phpBB puts over a topic, or `""`."""
    match = _TITLE.search(html or "")
    return text_of(match.group(1)) if match else ""


def _post_at(html: str, index: int) -> str:
    """The id of the post the markup at `index` sits in, or `""`.

    phpBB numbers posts `id="p12345678"`, and a download link's owner is the
    last one of those before the link. This is what makes it possible to say
    *which post* supplied a mirror when a thread has forty of them.
    """
    last = ""
    for match in _POST_ANCHOR.finditer(html, 0, index):
        last = match.group(1)
    return last


def downloads_of(html: str, page_url: str = BASE + "/") -> list[Download]:
    """Every attachment link on the page, deduplicated by attachment id.

    `download/file.php?id=N` is the board serving a file itself, so it carries
    the reader's session and has to be fetched with the same cookie as the page.
    The label is the filename phpBB printed; when it printed nothing the id is
    used, because an empty name would be written to a directory as a nameless
    file.
    """
    out: list[Download] = []
    seen: set[str] = set()
    for match in re.finditer(r'<a\b([^>]*)>(.*?)</a>', html or "", re.I | re.S):
        attrs, body = match.group(1), match.group(2)
        href_match = _HREF.search(attrs)
        if not href_match:
            continue
        href = href_match.group(1)
        if "download/file.php" not in href:
            continue
        url = absolute(href, page_url)
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        attachment_id = (query.get("id") or [""])[0]
        if not attachment_id or attachment_id in seen:
            continue
        seen.add(attachment_id)
        label = text_of(body)
        out.append(Download(url=url, name=label or f"attachment-{attachment_id}",
                            attachment_id=attachment_id,
                            post_id=_post_at(html, match.start())))
    return out


def links_of(html: str, page_url: str = BASE + "/") -> list[Link]:
    """External mirrors posted on the page, in page order, deduplicated.

    An internal link is the board talking to itself -- the next page, a quote, a
    profile -- and none of it is a download. The filter is by host against the
    page's own host rather than by a list of known mirrors, because the mirrors
    change and the board does not.
    """
    own = urllib.parse.urlsplit(page_url).netloc.lower()
    out: list[Link] = []
    seen: set[str] = set()
    for match in re.finditer(r'<a\b([^>]*)>(.*?)</a>', html or "", re.I | re.S):
        attrs, body = match.group(1), match.group(2)
        href_match = _HREF.search(attrs)
        if not href_match:
            continue
        href = href_match.group(1).strip()
        if not href.lower().startswith(("http://", "https://")):
            continue
        url = absolute(href, page_url)
        parts = urllib.parse.urlsplit(url)
        host = parts.netloc.lower()
        if not host or host == own or host.endswith(".rin.ru"):
            continue
        if parts.path.lower() in _IGNORED_PATHS or url in seen:
            continue
        seen.add(url)
        out.append(Link(url=url, label=text_of(body) or host, host=host,
                        post_id=_post_at(html, match.start())))
    return out


def page_count(html: str) -> int:
    """How many pages the topic has, from its pager. 1 when it has none."""
    best = 1
    for href, _label, _klass in anchors(html):
        if "viewtopic.php" not in href:
            continue
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(
            absolute(href)).query)
        for value in query.get("start") or []:
            if value.isdigit():
                best = max(best, int(value) // 25 + 1)
    return best


def is_login_wall(html: str, status: int = 200) -> bool:
    """Does this answer want a session?

    Status first, because 401 and 403 are unambiguous, then the phrases -- the
    board answers **200 with its login page** for a member forum as well, and a
    parser that trusted the status code would report an empty topic list for a
    page that was never shown.
    """
    if status in (401, 403):
        return True
    lowered = (html or "").lower()
    return any(phrase in lowered for phrase in LOGIN_PHRASES)


def safe_name(name: str, fallback: str = "download") -> str:
    """A filename that cannot leave the directory it is written into.

    The label comes from somebody else's markup, and phpBB prints whatever the
    uploader called the file. So it is reduced to a single path component here --
    `..\\..\\Start Menu` becomes `Start Menu` -- rather than trusting `Path` to
    keep it where it was aimed.
    """
    # The last path component first, then the illegal characters. The other way
    # round replaces the separators with underscores and leaves `_.._etc_passwd`
    # -- safe, and not the file anybody asked for.
    component = (name or "").replace("\\", "/").rsplit("/", 1)[-1]
    cleaned = re.sub(r"[\\/:*?\"<>|\x00-\x1f]", "_", component).strip(" .")
    return cleaned or fallback


# ------------------------------------------------------------------ the wire

_OPENER: urllib.request.OpenerDirector | None = None


def opener() -> urllib.request.OpenerDirector:
    """One opener with a cookie jar, shared by every request in a run.

    The jar is not how the session gets in -- the operator's cookie is sent as a
    `Cookie` header -- but phpBB hands out a `_sid` on the first response and
    expects it back on redirects, and a bare `urlopen` per call would lose it.
    """
    global _OPENER
    if _OPENER is None:
        _OPENER = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        _OPENER.addheaders = [("User-Agent", UA),
                              ("Accept-Language", "en;q=0.9")]
    return _OPENER


def request(url: str, *, cookie: str = "", referer: str = ""
            ) -> urllib.request.Request:
    headers = {"User-Agent": UA, "Accept-Language": "en;q=0.9",
               "Accept": "text/html,application/xhtml+xml"}
    if referer:
        headers["Referer"] = referer
    if cookie:
        headers["Cookie"] = cookie
    return urllib.request.Request(url, headers=headers)


def decode(raw: bytes, charset: str = "") -> str:
    """The page's text, in the encoding it actually uses.

    phpBB declares `utf-8` in its own meta tag, but this board has been around
    long enough that a `windows-1251` fallback costs nothing and stops a page of
    replacement characters reading as an empty result set.
    """
    for encoding in (charset, "utf-8", "cp1251"):
        if not encoding:
            continue
        try:
            return raw.decode(encoding)
        except (LookupError, UnicodeDecodeError):
            continue
    return raw.decode("utf-8", errors="replace")


def fetch(url: str, *, cookie: str = "", referer: str = "",
          timeout: float = TIMEOUT, attempts: int = ATTEMPTS
          ) -> tuple[str, str]:
    """`(text, final url)`. Raises `Refused` for a login wall or a dead host.

    **A 401 is not retried.** The board will say the same sentence on all three
    attempts, and three waits is a slower way to print the message the operator
    needs on the first one. A connection that dropped is the opposite case and is
    retried.
    """
    last = ""
    for attempt in range(attempts):
        try:
            with opener().open(request(url, cookie=cookie, referer=referer),
                               timeout=timeout) as response:
                raw = response.read()
                charset = (response.headers.get_content_charset()
                           if hasattr(response.headers, "get_content_charset")
                           else "") or ""
                text = decode(raw, charset)
                if is_login_wall(text, getattr(response, "status", 200) or 200):
                    raise Refused(AUTH_HINT)
                return text, response.geturl()
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                raise Refused(AUTH_HINT) from exc
            last = f"{type(exc).__name__}: {exc}"
        except Refused:
            raise
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last = f"{type(exc).__name__}: {exc}"
        if attempt < attempts - 1:
            time.sleep(1.5 * (attempt + 1))
    raise Refused(f"could not fetch {url} ({last})")


def cookie() -> str:
    """The stored cs.rin.ru cookie, or `""`. Never printed by anything here."""
    return fixauth.csrin_cookie()


# --------------------------------------------------------------- what commands do

def search(term: str, *, forum_id: str = "", page: int = 0,
           cookie_text: str = "") -> Search:
    """Search the board by thread title.

    A term with nothing in it is refused rather than searched: `search.php` with
    an empty `keywords` answers its own error page, and calling that "no results"
    would be a lie about the site.
    """
    wanted = (term or "").strip()
    if not wanted:
        raise Refused("no search term given")
    url = search_url(wanted, forum_id, page)
    text, final = fetch(url, cookie=cookie_text or cookie(), referer=BASE + "/")
    return Search(term=wanted, url=final, topics=topic_rows(text, final))


def forum(forum_id: str = "", *, page: int = 0,
          cookie_text: str = "") -> list[Topic]:
    """A forum's topic list."""
    url = forum_url(forum_id, page)
    text, final = fetch(url, cookie=cookie_text or cookie(), referer=BASE + "/")
    return topic_rows(text, final)


def thread(topic: str, *, start: int = 0, cookie_text: str = "",
           with_links: bool = True) -> Thread:
    """One topic page: its title, attachments, and (by default) mirrors."""
    topic_id = topic_id_of(topic)
    if not topic_id:
        raise Refused(f"{topic!r} is not a topic id or a cs.rin.ru topic URL")
    url = topic_url(topic_id, start)
    text, final = fetch(url, cookie=cookie_text or cookie(),
                        referer=BASE + "/")
    return Thread(topic_id=topic_id, title=thread_title(text) or f"t={topic_id}",
                  url=final, downloads=downloads_of(text, final),
                  links=links_of(text, final) if with_links else [],
                  pages=page_count(text))


def main(argv: list[str] | None = None) -> int:
    """`python csrin.py <search TERM | latest [F] | topic T>` -- for looking at."""
    import argparse

    parser = argparse.ArgumentParser(
        description="Browse cs.rin.ru from the terminal.")
    parser.add_argument("action", choices=["search", "latest", "topic"])
    parser.add_argument("target", nargs="?", default="")
    parser.add_argument("--forum", default="", metavar="ID")
    args = parser.parse_args(argv)

    try:
        if args.action == "search":
            result = search(args.target, forum_id=args.forum)
            for topic in result.topics:
                print(f"{topic.topic_id:>8}  {topic.replies:>4}  {topic.title}")
            return 0 if result.topics else 3
        if args.action == "latest":
            for topic in forum(args.forum or args.target):
                print(f"{topic.topic_id:>8}  {topic.replies:>4}  {topic.title}")
            return 0
        found = thread(args.target)
        print(found.title)
        for item in found.downloads:
            print(f"  attachment {item.attachment_id}  {item.name}")
        for link in found.links:
            print(f"  {link.host}  {link.url}")
        return 0
    except Refused as exc:
        log.warn(str(exc))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
