"""Read previous opencode conversations out of opencode's SQLite database.

The conversation history lives at `~/.local/share/opencode/opencode.db` -- about
2.2 GB, with an active write-ahead log. It is not in the repository and not in
git, so this script exists so that picking up where a previous session left off
is one command rather than an archaeology exercise.

    python convos.py                              # list recent sessions
    python convos.py --limit 40                  # more of them
    python convos.py --subagents                 # include subagent sessions
    python convos.py ses_eecd16c04ffeKDxV1dgVPXPjmu   # dump one transcript
    python convos.py <id> --user-turns           # just what was asked
    python convos.py <id> --tail 40              # the end of it, not the whole

**It opens that database in place, read-only, and writes nothing** -- no copy,
no temp directory, nothing to clean up. This used to copy the `.db`, its `-wal`
and its `-shm` aside before reading, 2.2 GB on every single run. See `_connect`
for why `mode=ro` needs none of that; the short version is that it makes SQLite
itself refuse writes, and a WAL reader never blocks the writer.

Text lives in `part.data`, where `json_extract(data,'$.type')` is `'text'` and
the body is the `text` field. `session_message` exists in the schema but is
empty for current sessions -- `message` plus `part` is the live pair.

Subagent sessions have a `parent_id` and a title ending in
`(@explore subagent)`. They are excluded by default because their transcripts
read as fragments of somebody else's reasoning; pass `--subagents` when you
want them.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import time
from pathlib import Path

DB_DIR = Path.home() / ".local" / "share" / "opencode"

TEXT_PART = ("select data from part where message_id=? and "
             "json_extract(data,'$.type')='text' order by time_created")


def _connect() -> sqlite3.Connection:
    """Open the live database read-only, in place, writing nothing at all.

    This used to copy `opencode.db`, its `-wal` and its `-shm` into a temp
    directory first -- 2.18 GB per run, made on every invocation, to end up
    reading exactly the same rows. The copy bought two things, and both are
    cheaper than it:

    * **"Don't disturb the live database."** `mode=ro` settles that inside
      SQLite: the connection is opened with `SQLITE_OPEN_READONLY`, so the
      engine refuses any write to the `.db` or the `.wal` rather than relying
      on this script to be careful. Nothing is copied, so nothing needs
      cleaning up.
    * **"Don't lock the running editor."** The file is in WAL mode, and a WAL
      reader never blocks the writer, so a read-only connection takes only a
      shared read mark that opencode shares with every other reader.

    Reading in place is also the only way to get the *current* history. The WAL
    holds recent writes, and a copy taken mid-write can miss them -- which is
    the difference between picking up yesterday's session and finding it empty.

    **`immutable=1` would undo all of this.** It is the usual way to open a
    read-only database, and it is wrong here: it tells SQLite the file cannot
    change, which makes it skip the `-wal` entirely and serve stale rows.
    """
    db = DB_DIR / "opencode.db"
    if not db.is_file():
        raise SystemExit(f"no conversation database at {db}")

    # `as_uri()` rather than a hand-built `file:` string, so a path holding a
    # space or a `#` is percent-encoded instead of truncating the filename.
    # `readonly_shm=1` (SQLite 3.22+) is the retry for the one case `mode=ro`
    # alone cannot cover: the `-shm` present but not openable read/write.
    base = db.as_uri()
    problem = ""
    for query in ("?mode=ro", "?mode=ro&readonly_shm=1"):
        conn = None
        try:
            conn = sqlite3.connect(base + query, uri=True)
            # The open itself is lazy: a `-shm` that cannot be initialised
            # fails on the first *read*, not on the connect. Probe, so the
            # retry below actually covers the case it exists for.
            conn.execute("select count(*) from sqlite_schema").fetchone()
            return conn
        except sqlite3.Error as exc:
            problem = f"{type(exc).__name__}: {exc}"
            if conn is not None:
                conn.close()
    raise SystemExit(f"cannot read {db} read-only ({problem}). It is normally "
                     f"opened exactly this way, so this means the database is "
                     f"mid-recovery or its -shm is unreadable. Nothing was "
                     f"written, and nothing was copied.")


def _when(ms: int) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ms / 1000))


def _same_dir(stored: str, wanted: str) -> bool:
    """Do two directory strings name the same place?

    Normalised rather than compared, because opencode records the working
    directory with forward slashes on Windows (`C:/Users/...`) while `Path.cwd()`
    gives backslashes. Comparing them literally matches nothing at all, and the
    filter silently returning empty is indistinguishable from having no history --
    which is the worst way for this tool to fail.
    """
    if not stored or not wanted:
        return False
    return os.path.normcase(os.path.normpath(stored)) == \
        os.path.normcase(os.path.normpath(wanted))


def sessions(db: sqlite3.Connection, *, limit: int, subagents: bool,
             here: str = "") -> list[sqlite3.Row]:
    """Recent sessions, newest first. Filtered to this directory by default.

    Filtering by directory is the useful default: the database holds every project
    on the machine, and the ones you want are the ones from here.
    """
    found = []
    for row in db.execute(
            "select id, title, directory, time_created, time_updated, parent_id "
            "from session order by time_updated desc"):
        if not subagents and row[5]:
            continue
        if here and not _same_dir(row[2], here):
            continue
        found.append(row)
        if len(found) >= limit:
            break
    return found


def dump(db: sqlite3.Connection, session_id: str, *, user_turns: bool,
         tail: int, text_width: int) -> None:
    """Print a transcript: user turns and assistant text, in order."""
    found = db.execute("select title, directory, time_created from session "
                       "where id=?", (session_id,)).fetchone()
    if found is None:
        raise SystemExit(f"no session {session_id!r}")
    print(f"== {found[0]}")
    print(f"   id       {session_id}")
    print(f"   where    {found[1]}")
    print(f"   started  {_when(found[2])}")
    print()

    rows = []
    for mid, tc, data in db.execute(
            "select id, time_created, data from message where session_id=? "
            "order by time_created", (session_id,)):
        role = json.loads(data).get("role")
        if role == "user" and not user_turns:
            continue
        parts = [json.loads(p[0]).get("text", "") for p in
                 db.execute(TEXT_PART, (mid,))]
        body = "".join(t for t in parts if t).strip()
        if body:
            rows.append((tc, role, body))

    if tail and len(rows) > tail:
        print(f"... {len(rows) - tail} earlier message(s) omitted "
              f"(--tail 0 for all)\n")
        rows = rows[-tail:]

    for tc, role, body in rows:
        who = "you" if role == "user" else "assistant"
        body = " ".join(body.split())
        if len(body) > text_width:
            body = body[:text_width] + " ..."
        print(f"{_when(tc)}  {who:>9}  {body}")
    print()
    print(f"{len(rows)} message(s)")


def _use_utf8() -> None:
    """Put stdout on UTF-8 so a transcript can be printed at all.

    Windows consoles default to cp1252, which has no arrow, em dash or box
    character in it -- and this project's own documents are full of them. So
    `print()` raised `UnicodeEncodeError` partway down a dump, and it raised it
    only on sessions that happened to contain one. That is the worst shape for
    the tool whose whole job is picking up where a session left off: a dump that
    dies halfway looks like there is no history, which is the answer you are
    trying to rule out.

    `errors="replace"` as well, so a byte sequence no encoding can name costs
    one character rather than the run. Both attributes exist on 3.7+; the
    `hasattr` is for a stdout that is not a `TextIOWrapper`, which is what a
    piped or captured run can hand back.
    """
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("session", nargs="?", default="",
                        help="a session id to dump; omit to list sessions")
    parser.add_argument("--dir", default="",
                        help="list sessions from this directory instead of the "
                             "one this was started in. This file lives in "
                             "zaku/ but the sessions it is for were recorded "
                             "against its parent, so run here it needs `--dir ..`")
    parser.add_argument("--limit", type=int, default=20,
                        help="how many sessions to list (default: 20)")
    parser.add_argument("--subagents", action="store_true",
                        help="include subagent sessions")
    parser.add_argument("--all-projects", action="store_true",
                        help="list every project, not just this directory")
    parser.add_argument("--user-turns", action="store_true",
                        help="print only what was asked, not the answers")
    parser.add_argument("--tail", type=int, default=0,
                        help="show only the last N messages (0 = all)")
    parser.add_argument("--width", type=int, default=300,
                        help="truncate each message to this width (default: 300)")
    args = parser.parse_args(argv)

    _use_utf8()

    db = _connect()
    try:
        if args.session:
            dump(db, args.session, user_turns=args.user_turns, tail=args.tail,
                 text_width=args.width)
            return 0

        here = "" if args.all_projects else str(Path(args.dir).resolve())
        found = sessions(db, limit=args.limit, subagents=args.subagents, here=here)
        if not found:
            print("no sessions"
                  + (f" for {here}" if here else "")
                  + " (try --all-projects, or --dir .., or --limit)")
            return 1
        # The id is printed whole. It was sliced to 26, which is four characters
        # short of the 30 opencode actually uses, so every id this listing showed
        # was unusable: pasted into `convos.py <id>` it answered "no session",
        # and the one thing this tool is for is being handed an id that works.
        # The header width is 32 so a future id grows into the padding rather
        # than being cut again.
        print(f"{'when':<17} {'session id':<32} title")
        print("-" * 106)
        for row in found:
            print(f"{_when(row[4]):<17} {row[0]:<32} {row[1][:52]}")
        print()
        print("dump one with:  python convos.py <session id>")
        if not args.all_projects:
            print("(filtered to this directory; --all-projects to widen)")
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())