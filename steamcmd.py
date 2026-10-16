"""Driving SteamCMD: Valve's own client, in batch mode.

SteamCMD is the reference implementation of a Steam download and it is the right
answer for most of what this tool does. It handles the parts that are genuinely
hard -- authentication, licence checks, CDN redirection, chunk reassembly,
delta patching against what is already on disk, and the `installscript.vdf` a
game needs before it will launch -- so reimplementing any of that here would be
strictly worse.

Two things it does *not* do, which is why the depot path exists at all:

- It will only fetch "the version your licence points at". It takes a branch as
  an argument but not a manifest id, so there is no way to ask it for one
  specific historical build. Archival wants exactly that.
- It lays files out in Steam's own depot structure under `force_install_dir`,
  which is right for a Steam library and wrong for "give me the depot contents
  as a directory".

Invocation notes, all learned from the tool rather than guessed:

- **Argument order matters.** `+force_install_dir` before `+login`, or the
  login wipes the setting. The whole command is one argv: steamcmd takes
  `+commands`, not separate shell words, and there is no shell involved.
- **A `+command` and its arguments are one argv item.** SteamCMD joins its whole
  argv and splits on `+`, so `+app_info_print 1145360` is one command while
  `+app_info_print` `+1145360` is two -- the first with no argument, which the
  real tool answers with usage text and a *zero* exit code. This is the single
  most confusing failure in this whole area, and `fakestack.py` reproduces it
  exactly so it cannot come back.
- **`app_info_print` writes to stdout mixed with steamcmd's own logging.** Its
  output is found by balancing braces from the `AppID <n>` line rather than by
  pattern-matching the shape, because the block is four levels deep and contains
  quoted numbers that look like keys of the wrong level.
- **`app_info_print` answers "No app info for AppID n" and still exits 0.** So
  the exit code means nothing on its own for that command and the answer has to
  be read out of the text.
- **Anonymous login is enough for most public app info and for free titles.**
  Everything else needs a real session, and steamcmd takes that as
  `+login <user> <password>`. **The password is in the argv**, because that is the
  only form SteamCMD accepts -- which means it is visible in `ps` to other
  processes on the machine for the life of the run. There is no way around that
  and this file does not pretend otherwise; the mitigations are that
  `DepotDownloader.redact` keeps it out of logs and error messages, and that
  `argv` is only populated at all when the caller supplied a password rather than
  defaulting one from somewhere it should not have.

Nothing here reads or writes a `steamapps/` tree that the tool did not create,
and nothing here tries to satisfy a licence check -- if steamcmd says an
account cannot have an app, that is the answer and it is passed on.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

import appinfo as appinfo_mod
import log

# steamcmd self-updates on first run and prints a wall of text about it. This
# goes in a log rather than to the terminal.
LOG_FILE = "logs/steamcmd.log"

# The first run installs itself into `steamapps/`, which takes a while and is
# silent. Long enough to be patient, short enough that a hung run is noticed.
FIRST_RUN_TIMEOUT = 600

# `app_update` on a large title legitimately runs for hours.
UPDATE_TIMEOUT = 0

# Steam's own progress output is sparse and its wording changes between
# versions. Rather than parse it for numbers, the depot files' sizes are read
# from disk on a timer, which is honest -- it measures what is actually there
# rather than what the client says it has written.
#
# Two seconds, not ten. A ten-second tick means a progress bar sits at zero for
# the first ten seconds of every download and then jumps in steps, which reads as
# a hang; and a job's ETA is computed from the rate these samples imply, so a
# coarse tick makes it wrong for the first minute of a long run. The cost of the
# tick is one directory walk, and a walk of a game directory is not free -- so
# this is a balance rather than an optimum, and 2s is where it stops being
# noticeable rather than where it is cheapest.
SAMPLE_INTERVAL = 2.0

# How often the stop request is looked at. Deliberately much tighter than the
# sample interval, because the two jobs are different: a progress figure that is
# two seconds stale is nothing anybody notices, while a stop that is two seconds
# late means the user has already hit Ctrl-C a second time and started believing
# the tool has hung. Cheap either way -- it is one boolean read.
CANCEL_POLL_INTERVAL = 0.25

_APPID_HEADER = re.compile(r'^\s*AppID\s+(\d+)\s+"?([^"\r\n]*)"?\s*\{', re.MULTILINE)
_NO_APP_INFO = re.compile(r"No app info for AppID\s+(\d+)", re.IGNORECASE)

# The wording steamcmd uses to say it cannot have the app. Not a licence
# decision by this tool -- it is steamcmd relaying one, and it is surfaced
# verbatim because the distinction matters to whoever is reading the output.
REFUSED_MARKERS = (
    "no subscription",
    "not purchased",
    "you do not own",
    "missing licenses",
    "no license",
    "requires a license",
    "app not found",
    "no app info",
    "the app you are trying to access is not available",
    "error code 250",
)


class SteamCmdMissing(RuntimeError):
    """steamcmd is not installed or not where it was said to be."""


class SteamCmdRefused(RuntimeError):
    """steamcmd ran and declined. The message is steamcmd's own."""


@dataclass
class Credentials:
    """A login, and where it came from.

    `anonymous` is not a special case of this -- it is `user == ""`, which is
    what steamcmd's `+login anonymous` means and what its `+login` with no
    arguments means too.

    `source` exists because a credential can arrive three ways and the operator
    needs to be able to tell them apart when something is wrong: a flag, an
    environment variable, or a file. A run that silently used a stale file is
    worse than one that stopped.

    `guard_code` is the Steam Guard code the operator fetched from their email,
    for the case where nobody is at the keyboard to type it at the prompt. It is
    a secret with a lifetime measured in minutes, so it is only ever read from
    the environment -- never a flag, because a flag lands in the process table
    and in the `argv` this module echoes back in results.
    """

    user: str = ""
    password: str = ""
    source: str = "anonymous"
    guard_code: str = ""

    @property
    def anonymous(self) -> bool:
        return not self.user

    def describe(self) -> str:
        return "anonymous" if self.anonymous else f"{self.user} (from {self.source})"

    @classmethod
    def read(cls, user: str = "", password: str = "", config_dir: str = "") -> "Credentials":
        """Flags first, then the environment, then `~/.steam/credentials`.

        The file is `username` / `password` lines, which is SteamCMD's own
        convention. A file with neither is not an error -- it just means the
        anonymous path, which is what most free titles need.
        """
        if user:
            return cls(user, password or _prompt_password(user),
                       "command line", _guard_code())
        env_user = os.environ.get("ZC_STEAM_USER", "").strip()
        env_pass = os.environ.get("ZC_STEAM_PASS", "")
        if env_user:
            return cls(env_user, env_pass, "ZC_STEAM_USER/ZC_STEAM_PASS",
                       _guard_code())
        path = Path(config_dir or Path.home() / ".steam") / "credentials"
        try:
            lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
        except OSError:
            return cls()
        found: dict[str, str] = {}
        for line in lines:
            key, _, value = line.strip().partition(" ")
            key = key.strip().lower()
            if key in ("username", "password"):
                found[key] = value.strip()
        if found.get("username"):
            return cls(found["username"], found.get("password", ""), str(path),
                       _guard_code())
        return cls()


def _guard_code() -> str:
    """The Steam Guard code from the environment, if the operator left one.

    Steam Guard codes expire in minutes, so there is nothing to cache and
    nothing worth writing to disk. Absent or blank is not an error: the
    downloader is then expected to prompt for it, which is the right thing on a
    terminal and a failure anywhere else.
    """
    return os.environ.get("ZC_STEAM_GUARD_CODE", "").strip()


def _prompt_password(user: str) -> str:
    """Read a password without echoing, when one was not supplied.

    Only reached when a username was given as a flag and no password was. An
    empty answer is allowed and is the right thing when Steam Guard is doing the
    authenticating -- which it has to be, from a machine with no interactive
    session.
    """
    try:
        import getpass
        return getpass.getpass(f"password for {user} (blank if Steam Guard will prompt): ")
    except (EOFError, KeyboardInterrupt):
        return ""


def install_dir() -> Path:
    """Where this project's own steamcmd lives.

    **It lives here rather than in `tools.py` because `tools` imports this
    module**, so a second copy of this function over there would be exactly the
    disagreement that produced the bug this fixes. `tools.steamcmd_install_dir`
    now calls *this*; one function, and if the location moves it moves once.

    Before that, `tools.steamcmd_install_dir()` answered `~/.local/share/
    zakuro-cli/steamcmd` and `locate` did not know that directory existed. The
    gap between them is how a Linux `steamcmd.sh` on a Windows host turned into
    a `WinError 193` traceback from inside `subprocess` instead of the named
    refusal this module has carried from the start.
    """
    root = os.environ.get("ZC_HOME", "").strip()
    base = Path(root).expanduser() if root else (Path.home() / ".local"
                                                  / "share" / "zakuro-cli")
    return base / "steamcmd"


def locate(explicit: str = "") -> Path:
    """Find steamcmd, or raise saying where it looked.

    The order is: an explicit path, the environment, **this project's own
    install directory**, the conventional install locations, then `PATH`.

    **On Windows, only a `.exe` is a candidate.** Not an optimisation -- it is
    the fix for the bug this search was rewritten for. The install directory on
    a Windows host holds `steamcmd.sh` and `linux32/steamcmd`, both real files,
    so the `is_file()` test accepted them and `CreateProcess` then refused with
    WinError 193. A search that returns a file the platform cannot execute has
    not found anything, and skipping it here means the refusal is the named
    `SteamCmdMissing` rather than an `OSError` from three frames down.
    """
    windows = os.name == "nt"
    here = install_dir()
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    env = os.environ.get("ZC_STEAMCMD", "").strip()
    if env:
        candidates.append(Path(env).expanduser())
    if windows:
        # This project's own install first, and only the Windows binary.
        candidates += [here / "steamcmd.exe",
                       here / "windows" / "steamcmd.exe",
                       Path.home() / ".steam" / "steamcmd" / "steamcmd.exe"]
    else:
        candidates += [here / "steamcmd.sh",
                       Path.home() / ".steam" / "steamcmd" / "steamcmd.sh",
                       Path.home() / ".local" / "share" / "Steam" / "steamcmd.sh",
                       Path("/usr/local/bin/steamcmd"),
                       Path("/opt/steamcmd/steamcmd.sh"),
                       Path("/usr/games/steamcmd/steamcmd.sh")]
    for candidate in candidates:
        if not candidate.is_file():
            continue
        if windows and candidate.suffix.lower() != ".exe":
            continue
        return candidate
    found = (shutil.which("steamcmd") if windows
             else (shutil.which("steamcmd") or shutil.which("steamcmd.sh")))
    # **`which` is filtered too, and it had to be.** On Windows `which` applies
    # `PATHEXT`, and on this machine that includes `.PY` -- so with this
    # repository on the path, `shutil.which("steamcmd")` returned
    # **`steamcmd.PY`, which is this module's own source file**. It is a real
    # file, so every `is_file()` test in this function passed it straight
    # through, and the run would have tried to execute the parser. The `.exe`
    # test below is the only thing standing between a broken steamcmd and
    # executing a `.py`.
    if (found and Path(found).is_file()
            and (not windows or Path(found).suffix.lower() == ".exe")):
        return Path(found)
    raise SteamCmdMissing(
        "steamcmd not found. Looked in: "
        + ", ".join(str(c) for c in candidates)
        + ("" if windows else ", $PATH")
        + ". Install it (`zaku steamcmd install`), or point --steamcmd / "
        "ZC_STEAMCMD at one."
        + ("" if windows else
           " On Windows only steamcmd.exe will do -- a steamcmd.sh beside a "
           "linux32/ is the Linux build and cannot run here.")
    )


def _base_command(exe: Path, home: Path) -> list[str]:
    """The argv prefix every invocation shares.

    `-i` is what makes it a console application rather than a curses UI, and
    `+@noverify` skips the update check that otherwise adds a minute to the
    first run of the day. `+login` is not here: it has to come after
    `force_install_dir`, and the two are different commands for different calls.
    """
    return [str(exe), "-i", f"+force_install_dir {home}",
            "+@noverify", "+@silent", "-console"]


@dataclass
class Run:
    """The result of one steamcmd invocation."""

    argv: list[str] = field(default_factory=list)
    code: int = 0
    stdout: str = ""
    stderr: str = ""
    seconds: float = 0.0

    @property
    def ok(self) -> bool:
        return self.code == 0

    def refused(self) -> str:
        """Why steamcmd declined, in its own words, or "" if it did not.

        Matched case-insensitively over both streams, because steamcmd sends
        the interesting sentence to whichever one it feels like that day.
        """
        blob = f"{self.stdout}\n{self.stderr}".lower()
        for marker in REFUSED_MARKERS:
            if marker in blob:
                for line in blob.splitlines():
                    if marker in line:
                        return line.strip()
                return marker
        return ""


def run(commands: Sequence[str], *, exe: Path | None = None,
          home: str = "", timeout: int = UPDATE_TIMEOUT,
          cwd: str = "", stdin_text: str = "", interactive: bool = False) -> Run:
    """Invoke steamcmd with a list of `+command` strings.

    `commands` are the `+` arguments only -- the caller does not prefix them, so
    it cannot get the leading `+` wrong on one and not another.

    Output is captured rather than streamed. That is a deliberate trade: the
    live output from a long `app_update` is one progress line at a time and this
    tool reports progress from the filesystem instead, which is both quieter and
    more accurate. The capture is capped in `truncate()` so a stuck run cannot
    fill memory.

    `stdin_text` goes in as `input`, and `stdin` is left alone when there is any.
    Passing both is not a style question -- `subprocess.run` raises
    `ValueError("stdin and input arguments may not both be used")`, and because
    the password is the only reason `input` is ever non-empty, that ValueError
    landed on *every authenticated call* while anonymous ones worked fine. A tool
    that only fails for people who signed in is a particularly well-camouflaged
    bug.
    """
    home_dir = home or str(Path.home() / ".steam" / "steamcmd")
    base = _base_command(exe or locate(), Path(home_dir))
    argv = base + [c if c.startswith("+") else f"+{c}" for c in commands]
    argv.append("+quit")

    extra: dict[str, Any] = {}
    if stdin_text:
        extra["input"] = stdin_text
    elif interactive:
        extra["stdin"] = None  # inherit terminal stdin for interactive prompts
    else:
        # No secret to send, so the child gets an empty stdin rather than
        # inheriting ours: it must never be able to block reading a terminal.
        extra["stdin"] = subprocess.DEVNULL

    started = time.time()
    try:
        proc = subprocess.run(
            argv, cwd=cwd or None, timeout=timeout or None,
            capture_output=True, text=True, errors="replace",
            encoding="utf-8", **extra,
        )
    except FileNotFoundError as exc:
        raise SteamCmdMissing(f"cannot run {argv[0]}: {exc}") from exc
    except OSError as exc:
        # **`OSError`, not `FileNotFoundError`, and the specific codes are
        # named.** `FileNotFoundError` is the *only* case handled above, and it
        # is the rarest one here: by the time this runs, `steamcmd` has usually
        # been resolved to a path that exists. What is actually on this machine
        # is a *Linux* steamcmd -- `steamcmd.sh` beside a `linux32/steamcmd`
        # whose first four bytes are ELF -- reached through
        # `tools.steamcmd_install_dir()`, which `find_exe` does not know about.
        # `CreateProcess` on a shell script answers WinError **193**, "not a
        # valid Win32 application", which is an `OSError` and not a
        # `FileNotFoundError`, so it fell through every handler here and reached
        # the operator as a Python traceback from inside `subprocess`.
        #
        # Both codes are the same fact: **this is not a program Windows can
        # run**, whether because it is not there (2) or is not this machine's
        # kind of file (193). A refusal that says so is worth more than a
        # traceback three frames from the cause.
        if exc.winerror in (2, 193):                 # noqa: F841
            raise SteamCmdMissing(
                f"{argv[0]} is not something Windows can run (WinError "
                f"{exc.winerror}). It may not be installed, or it may be a "
                f"build for another platform -- a Linux `steamcmd.sh` beside a "
                f"`linux32/steamcmd` is the shape that produces 193 here. "
                f"Install the Windows steamcmd, or point --steamcmd / "
                f"ZC_STEAMCMD at one."
            ) from exc
        raise
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(
            f"steamcmd gave up after {exc.timeout}s; raise the timeout if this "
            f"title legitimately takes longer"
        ) from exc
    return Run(
        argv=argv,
        code=proc.returncode,
        stdout=truncate(proc.stdout or ""),
        stderr=truncate(proc.stderr or ""),
        seconds=time.time() - started,
    )


# A long app_update produces megabytes of progress chatter. 4 MB is far more
# than any diagnostic here needs and small enough to hold in memory while four
# downloads run at once.
CAPTURE_LIMIT = 4 << 20


def truncate(text: str, limit: int = CAPTURE_LIMIT) -> str:
    """Keep the head and the tail, drop the middle.

    The head has the login and any refusal, which is what a caller reads; the
    tail has the completion line and any error, which is what a caller also
    reads. The middle is progress output, which nobody reads.
    """
    if len(text) <= limit:
        return text
    half = limit // 2
    dropped = len(text) - limit
    return (text[:half] + f"\n... [{dropped} bytes of progress output dropped] "
            f"...\n" + text[-half:])


# ----------------------------------------------------------------- app info

def extract_blocks(text: str, appid: int = 0) -> str:
    """Slice the `AppID <n> { ... }` block(s) out of `app_info_print` output.

    Done by brace balancing from the header rather than by regex over the body,
    because the body contains quoted numbers and nested blocks and any pattern
    that reads "the value after key X" walks straight past the level it is on.
    A block that never closes is taken to the end of the text rather than
    discarded -- a truncated dump still names the depots it got, and dropping it
    would turn "one depot missing from this answer" into "no answer at all".
    """
    pieces: list[str] = []
    for match in _APPID_HEADER.finditer(text):
        if appid and int(match.group(1)) != appid:
            continue
        depth = 0
        at = match.end() - 1          # the `{` that just matched
        while at < len(text):
            if text[at] == "{":
                depth += 1
            elif text[at] == "}":
                depth -= 1
                if depth == 0:
                    break
            at += 1
        pieces.append(text[match.start(): min(at + 1, len(text))])
    return "\n".join(pieces)


def app_info_print(appid: int, *, creds: Credentials | None = None,
                   exe: Path | None = None, home: str = "") -> appinfo_mod.AppInfo:
    """Ask Valve's servers what this app is made of.

    Anonymous first, because it needs no secret and succeeds for every public
    app. A real login second, for the apps whose metadata is not public -- a
    dedicated server, a press build, or anything in a private beta.

    The empty-tree case is distinguished from the no-app-info case because they
    mean different things and lead to different advice: the first is "you are not
    logged in to something that can see this", the second is "that app id does
    not exist".
    """
    appid = int(appid)
    if appid <= 0:
        raise ValueError(f"{appid} is not an app id")

    creds = creds or Credentials.read()
    attempts: list[tuple[Credentials, str]] = [(Credentials(), "anonymous")]
    if not creds.anonymous:
        attempts.append((creds, creds.describe()))

    last = ""
    for attempt, label in attempts:
        log.note(f"asking steam for app info on {appid} as {label}")
        # The login and the app_info_print have to be one invocation. steamcmd
        # is told to quit at the end of every run and drops its session when it
        # is, so asking in two runs means the second one is anonymous again and
        # the whole second attempt is wasted.
        if attempt.anonymous:
            login_cmd = "+login anonymous"
            stdin_text = ""
        else:
            login_cmd = f"+login {attempt.user} {attempt.password}"
            stdin_text = f"{attempt.password}\n"
        # The command and its argument must be ONE argv item.
        #
        # SteamCMD joins its whole argv and splits on `+`, so `+app_info_print`
        # followed by `+1145360` is two commands -- `app_info_print` with no
        # argument, and `1145360` as a command in its own right. The real tool
        # answers the first with its usage text and exits 0, so this looks like a
        # successful run that returned no app info. Passing
        # `+app_info_print 1145360` as a single item is the form that works.
        #
        # `run()` prefixes `+` to anything that lacks it, which is what let the
        # argument become its own command in the first place.
        result = run([login_cmd, f"app_info_print {appid}"],
                     exe=exe, home=home, timeout=FIRST_RUN_TIMEOUT,
                     stdin_text=stdin_text)

        body = extract_blocks(result.stdout, appid)
        if body.strip():
            parsed = appinfo_mod.parse_app_info_print(body, appid)
            if parsed is not None and (parsed.depots or parsed.name):
                parsed.source = f"steamcmd ({label})"
                return parsed
        if _no_app_info_confirmed(result.stdout + result.stderr, appid):
            last = "steamcmd reported no app info for that id"
        else:
            last = result.refused() or (
                f"exit {result.code}" if result.stderr.strip()
                else "no app info returned")
        log.note(f"no app info from {label}: {last}")

    raise SteamCmdRefused(
        f"steamcmd has no app info for {appid}: {last}. If the app id is right, "
        f"this is usually a title whose metadata is not public -- give the run "
        f"a real account with ZC_STEAM_USER/ZC_STEAM_PASS."
    )


def discover(appid: int, *, creds: Credentials | None = None,
             exe: Path | None = None, home: str = "") -> appinfo_mod.AppInfo:
    """`app_info_print` with the output cleaned up first.

    The wrapper exists because the output needs two steps before it is parseable
    and both are easy to forget: the logging lines have to go, and the block has
    to be extracted. Every caller wants the same result, so the sequence lives
    once.
    """
    return app_info_print(appid, creds=creds, exe=exe, home=home)


def _no_app_info_confirmed(text: str, appid: int) -> bool:
    """Did steamcmd say outright that it has no info for this app?"""
    for match in _NO_APP_INFO.finditer(text):
        if int(match.group(1)) == appid:
            return True
    return False


# ----------------------------------------------------------------- downloading

@dataclass
class UpdateResult:
    """What an `app_update` did."""

    appid: int = 0
    code: int = 0
    ok: bool = False
    cancelled: bool = False
    bytes_on_disk: int = 0
    peak_bytes: int = 0
    seconds: float = 0.0
    log_path: str = ""
    refused: str = ""
    tail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "appid": self.appid,
            "ok": self.ok,
            "cancelled": self.cancelled,
            "bytes_on_disk": self.bytes_on_disk,
            "peak_bytes": self.peak_bytes,
            "seconds": round(self.seconds, 1),
            "refused": self.refused,
            "tail": self.tail,
        }


def app_update(appid: int, target: Path, *, branch: str = "", validate: bool = False,
               creds: Credentials | None = None, exe: Path | None = None,
               home: str = "", log_to: str = "", cancel=None,
               report=None) -> UpdateResult:
    """Fetch or update a title through SteamCMD.

    Progress is measured from the filesystem, not scraped from steamcmd's output.
    SteamCMD prints one sparse line per depot and says nothing useful until the
    end, so a bar driven by its output would sit at nothing for an hour and then
    jump. A sampler thread walks the destination on a timer and calls
    `report(bytes_on_disk)`; the files themselves are the truth.

    `cancel` is a callable, polled by that same thread, because the main thread is
    blocked in a read on the child's stdout and a read that returns nothing stays
    blocked -- a cancel checked from there would not be noticed until the next
    line of progress, which between two depot files can be minutes away. It sends
    SIGTERM rather than SIGKILL so steamcmd can close what it has open, and the
    result comes back with `cancelled` set. That is a *different outcome* from a
    failure and has to be reported as one, or a batch that was deliberately
    stopped reads as a run full of errors.

    `validate` asks steamcmd to re-check every file it already has. It is
    dramatically slower and it is the only way to know a local install is not
    quietly corrupt, so it is off by default and available.

    Returns rather than raises on a refusal, because "steamcmd said no" is an
    answer this tool has to be able to print and act on, not a crash.
    """
    appid = int(appid)
    creds = creds or Credentials.read()
    target = Path(target).expanduser()
    target.mkdir(parents=True, exist_ok=True)
    home_dir = home or str(Path.home() / ".steam" / "steamcmd")

    commands = [f"force_install_dir {target}"]
    if creds.anonymous:
        commands.append("login anonymous")
    else:
        # One `+` item, with the username and password inside it. SteamCMD joins
        # its whole argv and splits on `+`, so three separate items are three
        # separate commands: `+login` with no argument, then `+username`, then
        # `+password`. The first is what makes the rest of the line meaningless,
        # and steamcmd answers a bare `login` with a prompt rather than an error
        # -- so this reads as a run that hangs waiting for input on stdin, which
        # is a subprocess nobody is writing to. `app_info_print` gets this right
        # already; the two paths building their own command lists is how they
        # drifted apart.
        commands.append(f"login {creds.user} {creds.password}")
    commands.append(f"app_update {appid} {branch}".strip())
    if validate:
        commands[-1] += " validate"

    exe = exe or locate()
    argv = [str(exe), "-i", f"+force_install_dir {target}", "+@noverify",
            "+@silent", "-console"] + [f"+{c}" for c in commands] + ["+quit"]

    log_path = Path(log_to) if log_to else Path(home_dir) / LOG_FILE
    started = time.time()
    log.note(f"steamcmd app_update {appid}"
             f"{' ' + branch if branch else ''} -> {target}")

    try:
        proc = subprocess.Popen(
            argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            stdin=subprocess.PIPE, text=True, errors="replace",
            encoding="utf-8", bufsize=1,
        )
    except FileNotFoundError as exc:
        raise SteamCmdMissing(f"cannot run {argv[0]}: {exc}") from exc

    finished = threading.Event()
    peak = 0

    def measure() -> int:
        """Bytes on disk in the destination, and the high-water mark."""
        nonlocal peak
        try:
            size = dir_size(target)
        except OSError:
            size = 0
        if size > peak:
            peak = size
        if report is not None:
            try:
                report(size)
            except Exception:                             # noqa: BLE001
                pass         # a progress display must never kill a download
        return size

    # Captured here, on this thread, because the sampler runs on one it is about
    # to spawn and a new thread inherits nothing thread-local.
    job_sink = log.capture_sink()

    def sample_loop() -> None:
        """Watch for a stop request, and measure on a slower tick.

        Its own thread because the main thread is blocked reading the child's
        stdout, and a read that returns nothing stays blocked -- so a stop
        checked from there is not noticed until the client prints something, and
        a depot between two files can be minutes without a line.

        The stop check and the directory walk are on different cadences on
        purpose: polling for a stop is a boolean read and can be frequent, while
        the walk is real work and does not need to be.
        """
        with log.using_sink(job_sink):
            last_sample = 0.0
            while not finished.is_set():
                now = time.monotonic()
                if now - last_sample >= SAMPLE_INTERVAL:
                    last_sample = now
                    measure()
                if cancel is not None and cancel():
                    log.warn("stop requested; asking steamcmd to stop")
                    _terminate(proc)
                    return
                finished.wait(CANCEL_POLL_INTERVAL)

    sampler = threading.Thread(target=sample_loop, daemon=True)
    sampler.start()

    lines: list[str] = []
    assert proc.stdout is not None
    try:
        for line in proc.stdout:
            lines.append(line.rstrip())
            if len(lines) > 4000:
                del lines[:2000]
        # Steam Guard's prompt, when one is configured, arrives after the command
        # line has been sent. Feeding a newline is what answers "no prompt
        # wanted" and dismisses the code request on some installs.
        if proc.stdin is not None and not creds.anonymous:
            try:
                proc.stdin.write("\n")
                proc.stdin.flush()
            except (BrokenPipeError, ValueError, OSError):
                pass
        proc.wait(timeout=None)
    finally:
        finished.set()
        sampler.join(timeout=SAMPLE_INTERVAL * 2 + 1)
        if proc.poll() is None:
            _terminate(proc)
            try:
                proc.wait(timeout=30)
            except subprocess.TimeoutExpired:
                proc.kill()
        for stream in (proc.stdout, proc.stdin):
            try:
                if stream is not None:
                    stream.close()
            except OSError:
                pass

    was_cancelled = finished.is_set() and proc.returncode not in (0,) and _asked_to_stop(cancel)
    # One last measurement. The sampler's final tick can land before the last
    # file is written, and a progress bar that stops short of where the run
    # actually got to is worse than no bar -- it reads as "almost done" and then
    # the job ends.
    final_size = measure()
    blob = "\n".join(lines)
    refused = ""
    for line in lines:
        low = line.lower()
        if any(m in low for m in REFUSED_MARKERS):
            refused = line.strip()
            break

    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_text(blob, encoding="utf-8", errors="replace")
    except OSError:
        log_path = Path("")

    return UpdateResult(
        appid=appid,
        code=proc.returncode or 0,
        # A cancelled run is not a failed one. SteamCMD's exit code after a
        # SIGTERM is its own, and folding that into `ok` would turn a deliberate
        # stop into a line of errors in the batch summary.
        ok=(proc.returncode == 0 and not refused and not was_cancelled),
        cancelled=was_cancelled,
        bytes_on_disk=final_size,
        peak_bytes=peak,
        seconds=time.time() - started,
        log_path=str(log_path) if log_path else "",
        refused=refused,
        tail="\n".join(lines[-25:]),
    )


def _asked_to_stop(cancel) -> bool:
    """Was a stop actually requested?

    Asked *after* the run rather than remembered in a flag set by the sampler,
    because the sampler returns the moment it terminates the child and the flag
    would need setting on two paths. Calling `cancel` once at the end is cheap and
    cannot be forgotten.
    """
    if cancel is None:
        return False
    try:
        return bool(cancel())
    except Exception:                                     # noqa: BLE001
        return False


def _terminate(proc: subprocess.Popen) -> None:
    """Ask a child to stop, then insist.

    SIGTERM first so the child can close what it has open; a depot download
    killed outright leaves whatever recovery its own tools needed to not happen.
    SIGKILL after a grace period, because a child that ignores SIGTERM would
    otherwise leave the batch waiting on it forever.
    """
    if proc.poll() is not None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=20)
    except subprocess.TimeoutExpired:
        proc.kill()
    except OSError:
        pass

def dir_size(path: Path) -> int:
    """Total bytes under `path`.

    Used for progress. It is a walk, so on a large title it is not free -- which
    is why the sampler runs on a timer rather than on every output line.
    """
    total = 0
    try:
        for base, _dirs, files in os.walk(path):
            for name in files:
                try:
                    total += os.lstat(os.path.join(base, name)).st_size
                except OSError:
                    continue
    except OSError:
        return total
    return total


def installed_apps(root: str) -> list[appinfo_mod.InstalledApp]:
    """Everything under a SteamCMD root that looks installed.

    SteamCMD's root has the same `steamapps/appmanifest_*.acf` layout a real
    client does, so this is the same reader rather than a second one.
    """
    steamapps = Path(root).expanduser() / "steamapps"
    if not steamapps.is_dir():
        return []
    out: list[appinfo_mod.InstalledApp] = []
    for acf in sorted(steamapps.glob("appmanifest_*.acf")):
        try:
            app = appinfo_mod.read_appmanifest(acf)
        except OSError:
            continue
        if app.appid:
            out.append(app)
    return out


def licences_print(exe: Path | None = None, home: str = "") -> str:
    """`+licenses_print`, which lists what the logged-in account holds.

    Informational only, and deliberately never used to gate a download. It is
    here because it is the fastest way for somebody to check that the tool is
    logged in as they think it is -- a wrong-account failure otherwise shows up
    as an opaque `app_update` refusal twenty minutes in.
    """
    creds = Credentials.read()
    if creds.anonymous:
        return "(anonymous session holds no licences)"
    # Same one-item rule as app_info_print: `+login` takes its username and
    # password as arguments *of that command*, not as commands of their own.
    result = run([f"+login {creds.user} {creds.password}", "+licenses_print"],
                 exe=exe, home=home, timeout=FIRST_RUN_TIMEOUT,
                 stdin_text=f"{creds.password}\n")
    tail = [line for line in result.stdout.splitlines()
            if line.strip() and "AppID" in line or "Package" in line]
    return "\n".join(tail[-40:]) or truncate(result.stdout, 4000)


def free_bytes(path: Path) -> int | None:
    """Free space on the filesystem holding `path`, or None if unknowable.

    None and 0 are different answers and the caller must treat them differently:
    a run that cannot ask should say "not sure", not "no space".
    """
    probe = path if path.exists() else path.parent
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    try:
        return shutil.disk_usage(probe).free
    except OSError:
        return None
