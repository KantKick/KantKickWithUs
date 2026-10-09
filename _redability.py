"""Prove each new fixes check can go red, by reverting the fix it guards.

A check that cannot fail is worse than no check (PROJECT.md, rule 1). This
mutates one behaviour at a time, runs only the fixes half, and reports which
check names fired. A mutation that leaves the suite green is a check that is not
looking at what it claims to.

Run:  python _redability.py
"""

from __future__ import annotations

import io
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

CHECKS: list[tuple[str, bool]] = []


def _record(name: str, passed: bool, detail: str = "") -> None:
    CHECKS.append((name if not detail else f"{name} [{detail}]", bool(passed)))


def run_fixes_checks() -> list[tuple[str, bool]]:
    """Import fresh and run only `fixes_check`, so module-level state resets.

    A mutation that makes the code **raise** counts as red, and loudly: a crash
    is a stronger signal than a failed assertion, and letting it escape would
    abort the whole run and silently skip every mutation after it.

    **`batch` and `zakuro_cli` are on the reset list too, and leaving them off
    makes eleven mutations blind.** They were not named here when this was first
    written, because nothing in `fixes_check` imported them; the chain checks
    added both, and a cached `batch` means the mutated file is never read -- every
    check passes against the unmutated module and the mutation is reported as
    "nothing fired at all". That is the worst report this driver can give, because
    it looks exactly like a check that cannot fail.
    """
    del CHECKS[:]
    for name in ("fixes_check", "gamefixes", "fixrecord", "fixapply", "fixjournal",
                 "batch", "zakuro_cli", "jobs"):
        sys.modules.pop(name, None)
    import fixes_check  # noqa: PLC0415

    try:
        fixes_check._checks(_record)
    except Exception as exc:  # noqa: BLE001 - a crashing mutation is still red
        CHECKS.append((f"CRASH {type(exc).__name__}: {exc}", False))
    return list(CHECKS)


# (label, file, old, new, a substring the guard check must contain)
MUTATIONS = [
    (
        "fixrecord: the prefix is no longer stripped off the EXPECTED digest, so "
        "a `sha256:`-prefixed hash stops matching",
        "fixrecord.py",
        'bare = expected.strip().removeprefix("sha256:").strip().lower()',
        'bare = expected.strip().lower()',
        "a prefixed hash",
    ),
    (
        "fixrecord: the prefix is no longer stripped off the ACTUAL digest, so a "
        "bare-hex record stops matching",
        "fixrecord.py",
        '    actual = fixjournal.hash_file(target).removeprefix("sha256:").lower()',
        '    actual = fixjournal.hash_file(target).lower()',
        "a bare hex hash",
    ),
    (
        "fixrecord: case folding dropped, so an upper-case digest no longer matches",
        "fixrecord.py",
        '.removeprefix("sha256:").lower()\n    return actual == bare',
        '.removeprefix("sha256:").lower()\n    return actual == bare.upper()',
        "upper-case bare hash",
    ),
    (
        "fixrecord: the fallback digest now hashes a PATH, not the id text",
        "fixrecord.py",
        'return "fix-" + hashlib.sha256(fix_id.encode("utf-8")).hexdigest()[:16]',
        'return "fix-" + fixjournal.hash_file(fix_id)[7:23]',
        "still produces a filename",
    ),
    (
        "fixrecord: the record directory is renamed to the patch journal's name",
        "fixrecord.py",
        'RECORD_DIR = ".zaku-fixes"',
        'RECORD_DIR = ".zaku-fix"',
        "not .zaku-fix/",
    ),
    (
        "fixrecord: state() always reports applied, whatever is on disk",
        "fixrecord.py",
        "    if total and out.present == 0:\n        out.state = STATE_GONE",
        "    if False:\n        out.state = STATE_GONE",
        "uninstalled",
    ),
    (
        "fixrecord: state() cannot see drift, because the hash is never compared",
        "fixrecord.py",
        "        if entry.hash_after and not _unchanged(target, entry.hash_after):",
        "        if False:",
        "reports drifted",
    ),
    (
        "fixrecord: a malformed record raises instead of reading as absent",
        "fixrecord.py",
        "    except (OSError, ValueError):\n        return None\n    if not isinstance(data, dict):\n        return None",
        "    except OSError:\n        return None\n    if not isinstance(data, dict):\n        return None",
        "reads as absent rather than raising",
    ),
    (
        "gamefixes: a game's tags are no longer resolved through the catalogue",
        "gamefixes.py",
        "        tags.append(by_id.get(raw_tag.id) or raw_tag)",
        "        tags.append(raw_tag)",
        "resolved from the catalogue by id",
    ),
    (
        "gamefixes: hasManifest is ignored, so a fix with no lua is read as "
        "having one",
        "gamefixes.py",
        'has_manifest=_flag(raw.get("hasManifest")), has_fix=_flag(raw.get("hasFix")),',
        'has_manifest=True, has_fix=_flag(raw.get("hasFix")),',
        "parses as having none",
    ),
    (
        "gamefixes: the slots line is hardcoded rather than derived from the flags",
        "gamefixes.py",
        "    slots = [s for s in (SLOT_MANIFEST, SLOT_FIX) if fix.has_slot(s)]",
        '    slots = [SLOT_MANIFEST, SLOT_FIX]',
        "slots reported come from those two flags",
    ),
    (
        "gamefixes: a non-object body is read as an empty catalogue instead",
        "gamefixes.py",
        "    if not isinstance(data, dict):\n"
        '        raise Unreachable(f"the fix catalogue answered with "\n'
        '                          f"{type(data).__name__}, not an object")\n'
        "    return data",
        "    return data if isinstance(data, dict) else {}",
        "read as an empty",
    ),
    (
        "gamefixes: a guest is no longer refused, and the request is attempted",
        "gamefixes.py",
        "    bearer = (token or env_token()).strip()\n    if not bearer:",
        '    bearer = (token or env_token()).strip()\n    if False:',
        "refused by name",
    ),
    (
        "gamefixes: an unknown slot is no longer refused before the request",
        "gamefixes.py",
        '    if slot not in (SLOT_MANIFEST, SLOT_FIX):',
        '    if False:',
        "refused before any request",
    ),
    (
        "gamefixes: the token is read through the constant, so the documentation "
        "guard cannot see this module's read",
        "gamefixes.py",
        '    return os.environ.get("ZY_FIXES_TOKEN", "").strip()',
        '    return os.environ.get(ENV_TOKEN, "").strip()',
        "environment read is visible to zaku_check's documentation guard",
    ),
    (
        "fixapply: a traversal entry is skipped instead of refusing the archive",
        "fixapply.py",
        "            except safepath.Outside as exc:\n"
        "                # Closed, not skipped. See the module docstring.\n"
        "                raise Refused(str(exc)) from exc",
        "            except safepath.Outside as exc:\n"
        "                log.warn(str(exc))\n"
        "                continue",
        "refuses the WHOLE archive",
    ),
    (
        "fixapply: the refusal no longer names the member that caused it",
        "fixapply.py",
        'raise Refused(str(exc)) from exc\n            out.append(Member(',
        'raise Refused("refused") from exc\n            out.append(Member(',
        "names the member",
    ),
    (
        "fixapply: directory entries are extracted as files",
        "fixapply.py",
        "            if info.is_dir():\n                continue",
        "            if False:\n                continue",
        "directory entries are skipped",
    ),
    (
        "fixapply: a dry run now writes the files it was only going to describe",
        "fixapply.py",
        "    if options.dry_run:\n        out.state = DRY_RUN",
        "    if False:\n        out.state = DRY_RUN",
        "touches nothing",
    ),
    (
        "fixapply: the record is never settled, so a partial apply claims the "
        "file that failed",
        "fixapply.py",
        "    record.files = landed\n    try:\n        fixrecord.write(root, record)",
        "    try:\n        fixrecord.write(root, record)",
        "lists only the file that landed",
    ),
    (
        "fixapply: a file that cannot be written is swallowed instead of counted",
        "fixapply.py",
        "                failed += 1\n                log.warn(f\"{member.relative_path}: {exc}\")",
        "                log.warn(f\"{member.relative_path}: {exc}\")",
        "counted, not swallowed",
    ),
    (
        "fixapply: added-vs-replaced is decided by the archive, not by existence",
        "fixapply.py",
        'action="modified" if target.exists() else "added"',
        'action="modified"',
        "decided by whether the file was there",
    ),
    (
        "fixrecord: two fixes on one game share one record",
        "fixrecord.py",
        "    return dir_for(game_dir) / f\"{safe_key(fix_id)}.json\"",
        "    return dir_for(game_dir) / \"record.json\"",
        "two records, not one history",
    ),
    (
        "fixapply: the write is paired off by one, so a member's content lands "
        "on another member's path",
        "fixapply.py",
        "                target = member.target",
        "                target = members[(members.index(member) + 1) % len(members)].target",
        "each get their own content",
    ),
    (
        "fixapply: a game directory that is not there is accepted silently",
        "fixapply.py",
        '        raise Refused(f"{root} is not a directory, so there is no game to apply "\n'
        '                      f"a fix to")',
        "        pass",
        "refused by name",
    ),
    # The chain. Ten mutations for the ten checks `_chain_checks` holds, and the
    # first is the defect this section was written after: `fixes_applied` built
    # from the catalogue rather than from what was written, so `--json` reported a
    # fix as applied that nothing had touched.
    (
        "batch: fixes_applied is rebuilt from the catalogue rather than from what "
        "was written",
        "batch.py",
        '    job.payload["fixes_applied"] = [str(i) for i in applied]',
        '    job.payload["fixes_applied"] = [str(getattr(f, "id", "")) for f in available]',
        "names what was written",
    ),
    (
        "batch: --fix off returns straight through, so --game-fixes needs --fix",
        "batch.py",
        "    if not options.fix:\n        return _chain_fixes(job, options, None, download_line)",
        "    if not options.fix:\n        return download_line",
        "works without --fix",
    ),
    (
        "batch: a patch that raised returns without giving the fix its turn",
        "batch.py",
        '        return _chain_fixes(job, options, carried,\n'
        '                            download_line + "; patching failed")',
        '        return download_line + "; patching failed"',
        "still hands off to the fix",
    ),
    (
        "batch: the fix lookup moved after the app info, so it is after the "
        "download rather than before it",
        "batch.py",
        "        if options.fix_lookup is not None:\n"
        "            try:\n"
        "                found = options.fix_lookup(appid)\n"
        "            except Exception as exc:  # noqa: BLE001 - a catalogue is not a download\n"
        "                job.payload[\"fixes\"] = []\n"
        "                job.payload[\"fixes_reason\"] = f\"{type(exc).__name__}: {exc}\"\n"
        "                log.note(f\"{appid}: could not ask about fixes ({exc})\")\n"
        "            else:\n"
        "                job.payload[\"fixes\"] = list(found)\n"
        "                if found:\n"
        "                    job.payload[\"fixes_found\"] = len(found)\n"
        "                    log.note(f\"{appid}: {len(found)} published fix(es)\")\n"
        "\n"
        "        info = options.load_info(appid)\n",
        "        info = options.load_info(appid)\n"
        "\n"
        "        if options.fix_lookup is not None:\n"
        "            try:\n"
        "                found = options.fix_lookup(appid)\n"
        "            except Exception as exc:  # noqa: BLE001 - a catalogue is not a download\n"
        "                job.payload[\"fixes\"] = []\n"
        "                job.payload[\"fixes_reason\"] = f\"{type(exc).__name__}: {exc}\"\n"
        "                log.note(f\"{appid}: could not ask about fixes ({exc})\")\n"
        "            else:\n"
        "                job.payload[\"fixes\"] = list(found)\n"
        "                if found:\n"
        "                    job.payload[\"fixes_found\"] = len(found)\n"
        "                    log.note(f\"{appid}: {len(found)} published fix(es)\")\n",
        "before the app info is loaded",
    ),
    (
        "batch: a catalogue that cannot be reached raises out of the worker "
        "instead of becoming the job's reason",
        "batch.py",
        "            except Exception as exc:  # noqa: BLE001 - a catalogue is not a download\n",
        "            except ValueError as exc:  # noqa: BLE001 - a catalogue is not a download\n",
        "a reason on the job",
    ),
    (
        "batch: a fix that cannot be fetched records no reason",
        "batch.py",
        '        job.payload["fixes_reason"] = f"{type(exc).__name__}: {exc}"\n'
        '        return line + "; no fix applied"',
        '        job.payload["fixes_reason"] = ""\n'
        '        return line + "; no fix applied"',
        "a reason on the job, not a",
    ),
    (
        "batch: --game-fixes off no longer stops the fix half",
        "batch.py",
        "    if not options.apply_game_fixes or options.apply_fixes is None:\n        return line",
        "    if options.apply_fixes is None:\n        return line",
        "records nothing at all",
    ),
    (
        "batch: a title with no published fixes still runs the fix half, so the "
        "line no longer reads as it did",
        "batch.py",
        '    available = job.payload.get("fixes") or []\n    if not available:\n        return line',
        '    available = job.payload.get("fixes") or []\n    if False:\n        return line',
        "leaves the job's line exactly",
    ),
    (
        "batch: a job with no destination is handed one so a fix has somewhere "
        "to go",
        "batch.py",
        '    dest = job.payload.get("dest")\n    if not dest:\n        return line',
        '    dest = job.payload.get("dest")\n    if False:\n        return line',
        "not given one in order to",
    ),
    (
        "batch: the report no longer counts the fix half on its own line",
        "batch.py",
        "    applied = [o for o in outcomes if o.fixes_applied]\n    if applied:",
        "    applied = [o for o in outcomes if o.fixes_applied]\n    if False:",
        "counts the fix half on its own line",
    ),
]


def _clear_bytecode() -> None:
    """Delete the compiled form of every module the fixes half pulls in.

    CPython keys a `.pyc` on the source's **mtime truncated to whole seconds**
    and its size. Mutating and restoring a file inside one second therefore
    restores the size, and if a `__pycache__` entry happens to carry that same
    second the import reads the stale bytecode instead of the source on disk.

    That is not theoretical. It made this driver report `hasManifest` NOT RED
    roughly one run in four while the same mutation went red every time it was
    measured on its own -- a verdict that depends on the clock, which is worse
    than no verdict, because most runs say 35 of 35.
    """
    cache = HERE / "__pycache__"
    if not cache.is_dir():
        return
    for name in ("fixes_check", "gamefixes", "fixrecord", "fixapply", "fixjournal",
                 "batch", "zakuro_cli", "jobs", "safepath"):
        for stale in cache.glob(f"{name}.*.pyc"):
            stale.unlink(missing_ok=True)


def main() -> int:
    if "--emit" in sys.argv:
        # The child half: print the names that failed, one per line, on stdout.
        sys.dont_write_bytecode = True
        for name, ok in run_fixes_checks():
            if not ok:
                print(name)
        return 0

    _clear_bytecode()
    baseline = [n for n, ok in run_fixes_checks() if not ok]
    print(f"baseline: {len(run_fixes_checks()) - len(baseline)} passed, "
          f"{len(baseline)} failed")
    if baseline:
        for name in baseline:
            print(f"  BASELINE FAIL {name}")
        return 1

    # **Each mutation is measured in its own process.** Re-importing in-process
    # left `sys.modules`, `__pycache__` and the interpreter's own import caches
    # as three channels through which one mutation could reach the next one's
    # measurement; the clock-keyed `.pyc` was the one that actually fired. A
    # subprocess has none of them, so the only thing a mutation can affect is
    # the file it edited.
    import os
    import subprocess

    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    blind = 0
    for label, filename, old, new, expect in MUTATIONS:
        path = HERE / filename
        source = path.read_text(encoding="utf-8")
        if old not in source:
            print(f"  SKIP (pattern gone)  {label}")
            blind += 1
            continue
        try:
            path.write_text(source.replace(old, new, 1), encoding="utf-8")
            _clear_bytecode()
            done = subprocess.run(
                [sys.executable, str(HERE / "_redability.py"), "--emit"],
                capture_output=True, text=True, env=env, cwd=str(HERE),
                timeout=600)
            fired = [line for line in done.stdout.splitlines() if line.strip()]
        finally:
            path.write_text(source, encoding="utf-8")
            _clear_bytecode()
            # **The restore is verified, not assumed.** Two mutations in a row
            # touch `gamefixes.py`, and a restore that silently did not take meant
            # the next mutation was measured against the *previous* one's broken
            # source -- which is how a mutation ends up reported as "fired the
            # wrong checks" when in truth it was never measured. An unverified
            # restore is the same class of problem as an unchecked guard.
            if path.read_text(encoding="utf-8") != source:
                print(f"  ** RESTORE FAILED for {label}; the tree is dirty **")
                return 1

        hit = [n for n in fired if expect in n]
        if hit:
            print(f"  RED  {label}")
            print(f"       via: {hit[0][:96]}")
        else:
            blind += 1
            print(f"  ** NOT RED ** {label}")
            for name in fired[:12]:
                print(f"       fired instead: {name[:96]}")
            if not fired:
                print("       (nothing fired at all -- the check cannot fail)")

    print()
    print(f"{len(MUTATIONS) - blind} of {len(MUTATIONS)} mutations went red")
    return 1 if blind else 0


if __name__ == "__main__":
    raise SystemExit(main())
