# Zakuro-CLI

**Download** Steam depot contents addressed by app id or by manifest, and **patch**
a downloaded game so it runs without Steam. It began as stage one of a
three-stage pipeline, with patch and repack as separate programs. Both are here
now, and the third became `zaku crack`: packaging the patch as a zip, so a crack
can be shared without shipping the 3.65 GB it applies to.

It fetches content that a logged-in Steam account is entitled to, and that is
the whole of what it does. `app_update` and DepotDownloader both ask Steam
whether the session may have a given manifest; when the answer is no, that
refusal is what this tool reports. There is no licence bypass, no key
redemption and no token handling here, and nothing that tries to satisfy a check
an account fails â€” when a title will not download, the useful output is *why*,
and the job is to make the reason legible.

```
zaku get 658620                   # app id -> depot contents on disk
zaku auto "Hollow Knight"         # the whole chain: download, patch, fix
zaku plan 658620                  # what `get` would do, and stop
zaku provider                     # which manifest sources are usable
zaku entitlement status           # the entitlement component
zaku info 1145360                 # what depots, branches and manifests does it have
zaku search "hollow knight"       # name -> app id
zaku probe ./Dota2                # which app is this folder?
zaku app 1145360                  # SteamCMD: what my licence points at
zaku depots 1145360               # DepotDownloader: specific manifests
zaku getraw --app-id 1145360 --depot 1145361:2652132447606849432   # two numbers, no lua
zaku luatools ./DarkAndDarker.zip # a LuaTools package, one process per depot
zaku verify 1145360               # re-check what is on disk
zaku verify 3768760               # ...against the build Zakuinfo.txt records, not
                                  #   whatever the store ships today
zaku batch apps.txt               # a whole list, through the queue
zaku owned                        # what is in this library
zaku describe 658620.lua          # read a lua or .manifest, print the plan
zaku harvest --json               # every installed manifest, machine-readable
zaku tools install                # fetch DepotDownloaderMod (+ steamcmd, this platform's)
zaku tools status --deep          # is everything actually runnable
zaku scan "<game dir>"            # what does this need? writes nothing
zaku fix "<game dir>"             # make it run without Steam
zaku fix "<game dir>" --restore   # undo, exactly
zaku crack "<game dir>"           # package that patch as a zip
zaku fixes 2161700                 # what fixes exist for this title. No account needed
zaku fixapply "<game dir>" --from fix.zip   # drop one in. One-way, and recorded
zaku onlinefix "<game dir>"                # search online-fix.me, fetch its fix, install it
zaku csrin search "hollow knight"           # cs.rin.ru threads, by title. Needs a session
zaku csrin latest --forum 22                # Steam Content Sharing, newest first
zaku csrin topic 159676                     # one thread: attachments and mirrors
zaku csrin get 159676 --out DIR             # queue that thread's files
zaku download <url> --out DIR               # the queue itself: aria2, surge, or built in
zaku auth csrin --cookie "<value>"          # store the board's Cookie header, once
zaku auth status                   # is a credential stored? never prints it
zaku auth ryuu --cookie <value>    # store a Ryuu login cookie, once
zaku auth luatools --code ABC123   # store a lua.tools session from `/login`; renews itself
zaku fixes <appid> --ryuu --out D  # ask Ryuu's catalogue for this title, fetch its fix
zaku fixes <appid> --crakfiles --out D   # CrakFiles: build-keyed, and sha256-verified
zaku fixes <appid> --hvauto        # HVAuto: readable, and nothing in it can be fetched
zaku fixes 3768760 --fetch         # build + fix straight from lua.tools, with no local files
zaku fixes 3768760 --fetch --dry-run   # the same, rehearsed -- fetches nothing
zaku fixes 3768760 --fetch         # the fix's build, then the fix. One command
zaku library                       # what this machine has fetched, and what became of it
zaku library --app 2215260         # every fetch of one game, oldest first
zaku library --paths               # is each recorded folder still there?
zaku config                        # where the settings file is, and whether it exists
zaku config --init                 # write a commented starting point
```

## `zaku get` â€” app id to files on disk

The shortest route from an app id to a directory of depot contents, with no .NET,
no SteamCMD and no Steam client required for the download itself.

```
zaku get 658620                              # from the first configured provider
zaku get 658620 --provider ./658620          # from a package you already have
zaku get 658620 --os windows                 # which platform's content
zaku plan 658620 --json                      # the plan, machine-readable
zaku get ids.txt --emit library              # also register it in a Steam library
```

Set a provider key to go online:

| variable | for |
|---|---|
| `ZY_RYUU_KEY` | `generator.ryuu.lol` â€” `X-Auth-Key` |
| `ZY_HUBCAP_KEY` | `hubcapmanifest.com` â€” `Bearer smm_...` |

A local directory needs no key at all, and is the reference implementation:
`--provider` takes a folder, a `.zip`, a bare `.lua` or a single `.manifest`.
That is also why the live path and the offline test are the same code path.

`--os windows` is the default, so a Linux host fetches Windows builds by
default. `--app-info` additionally asks Steam for depot metadata, which is where
`oslist` comes from; without it, platform filtering falls back to depot names and
says so.

### Where a depot key comes from, and why that is the hard part

A depot key is AES-256 and it is **never derived**. Every source is a copy of a
copy: an account where Steam wrote
`Software\Valve\Steam\depots\<id>\DecryptionKey` into `config.vdf`, then a lua,
then a community database. `zaku get` looks in four places, in this order:

| source | trust |
|---|---|
| a provider's `key.vdf` (`depot;key` lines) | trusted â€” it came with this package |
| the lua's `addappid(depot, <flag>, "<hex>")` | trusted â€” either flag, see below |
| `config/config.vdf` | trusted â€” Steam or `zaku entitlement` wrote it |
| the community key database | **suspect** â€” it records no provenance |

### The second argument is not what it looks like

```lua
addappid(658621,0,"302911e1...")   -- the depot key
addappid(658621,1,"302911e1...")   -- also the depot key
```

**Both flags carry the AES-256 depot key.** It is very tempting to read `0` as
"not encrypted, so this is a content hash" â€” `luatools.py` in this repo asserted
exactly that for years, and four implementations in this ecosystem ignore
argument 2 entirely, which made the belief look settled.

It was measured rather than argued. A manifest whose metadata sets
`filenames_encrypted` stores each path as
`base64(AES-ECB(key, iv) â€– AES-CBC(key, iv, body))` behind a PKCS#7 check, so
decrypting one is a free oracle: correct key yields every path, wrong key yields
none. Across thirteen real filename-encrypted depots (Portal, Portal 2 and
others), every flag-`0` value decrypted **all** of its paths while `0`*64
decrypted **none**.

```
depot 402: filenames_encrypted=True
  with the flag-0 value: 170 path(s), first 'bin'
  CONTROL: a wrong key:  0 path(s)
```

`probe_flag0.py` is that test. Run it to re-check.

Two things came out of it that were not the flag:

- **The parser was dropping the flag.** `numbers = [_as_int(a) for a in args if
  _as_int(a)]` filters on the *converted* value, and `_as_int` maps both a
  non-numeric argument and a literal `0` to `0` â€” so a flag of `0` was silently
  deleted before anything could read it. The absence of the flag was then
  interpreted as "no flag means hash". `_is_number` now decides on the argument.
- **The community pool's provenance is genuinely weaker**, because it records no
  flag. That is what `suspect` means here — unverifiable, not suspect-as-in-wrong.
  Pass `--allow-suspect-key` to use one.
- **A second pool can corroborate, and only corroborate.** ManifestHub publishes
  a separately uploaded `depotkeys.json` — 288,381 entries, 175,781 with a key,
  175,741 of which agree with the community pool. When a `suspect` community-pool
  key for a depot you actually asked for agrees with ManifestHub's value, the
  state becomes `corroborated` and it is usable without `--allow-suspect-key`.
  It is never a key source of its own, never overrides a provider, lua or
  `config.vdf` key, and the four depots where the pools genuinely disagree
  (2473120, 2473121, 3029930, 3929250) stay `suspect`: the run keeps the pool
  value and reports the ids, never the two values. `--no-manifesthub` turns the
  corroborator off; `ZY_MANIFESTHUB` moves its cache.

### One lua per package directory, and the one you name is the one you get

`--provider` accepts a directory, a `.zip`, a `.lua`, or a `.manifest`. When you
name a **file**, that file is the lua, and the directory around it is still read
for the sidecars and the keys file that belong with it.

When you name a **directory** holding several luas, the alphabetically first one
is used and the tool says which, in as many words.

This used to go the other way and quietly: naming `4019220.lua` in a folder that
also held `1481080.lua` downloaded app **1481080**. The run succeeded, validated,
and put a different game on disk, and the folder it created was named for the app
that was *asked for*. The reason was recorded in `Package.notes`, which reaches
`--json` and which nothing on the plain-text path read, so it was never said.
Now it is a `Package.warning` and `fetch.fetch_package` prints it before any
bytes move. See `CHANGELOG.md` `46e3dd5`.

The practical advice is unchanged and still worth giving: **keep one package per
directory.**

**And that advice is now enforced for sidecars, which is where it was being
broken.** `zaku luatools 1574820.lua` once queued depot 3768761 — 007 First
Light's, **53.36 GiB** — into an Until Then download, because a sidecar for
another game was sitting beside the lua and was adopted wholesale. It passed
every guard: it really *is* depot 3768761 manifest 88787727931606958, it is a
perfectly valid sidecar, just for a different title.

    depot 3768761 manifest 88787727931606958 (from the .manifest file)
    estimated bytes: 7,192,224,328          <- 6.70 GiB, for a run that would move 60

A sidecar now has to be for a depot **the lua pins**, or it is dropped with a
warning naming the file. One package per directory is still the good advice —
this just stops the failure being silent when you don't follow it.


### `zaku entitlement` â€” when no key is published anywhere

For a depot nobody publishes a key for, the only remaining copy is Steam itself.
`zaku entitlement` installs the component that reads the lua inside the Steam
process (LumaCore on Windows, SLSsteam on Linux) so the key lands in
`config.vdf`, and the ordinary path picks it up from there.

**This is the one part that is not headless.** It needs Steam running once after
the lua is in place, and the tool says so rather than hanging:

```
zaku entitlement install
zaku entitlement status
zaku get 658620            # reports the missing key and stops
# start Steam once, let it load, stop it
zaku get 658620            # now resolves
```

`--entitlement` defaults to **`off`**, and this is the one part of the tool that
acts on a Steam install rather than on a game directory. `install` **writes a lua
into your Steam directory**, so it is off until you ask for it and it needs a
named install:

```
zaku entitlement install --steam-root "C:\Steam"
zaku entitlement status   --steam-root "C:\Steam"
zaku get 658620           # reports the missing key and stops
# start Steam once, let it load, stop it
zaku get 658620           # now resolves
```

`off` is the default because of two facts, both of which used to be argued the
other way in this file:

- **Depot keys belong to an account.** Reading them makes the tool's answer depend
  on who is logged in on the machine it happens to be running on, which is what
  makes a result impossible to reproduce later.
- **`install` writes into your Steam.** So this is not "read a file if it is
  there", it is "modify a directory you care about", and the two deserve different
  defaults.

**Nothing here goes looking for Steam.** `depotkeys` and `entitlement` used to
carry nine candidate paths between them, and the machine this was built on has
Steam at `C:\Steam`, which was in none of them — so a tool with Steam on disk had
been reporting no Steam for the whole life of the project. The lists are gone.
`--config-vdf PATH` and `ZY_STEAM_ROOT` name a file or an install; there is no
search, and a guard keeps one from coming back.

No ticket forging, no ownership spoofing of our own, and **no emulator layer** â€”
no Goldberg, CreamAPI, ColdLoader, Steamless or gbe_fork. SteaMidra applies
Steamless unprompted (`sff/linux/linux_download.py:279-281`); this does not.

### Exit codes

| code | meaning |
|---|---|
| 0 | all fine |
| 2 | a depot failed |
| 3 | nothing was fetchable |
| 4 | a depot has a manifest but no usable key |
| 130 | stopped |

`4` is separate from `2` on purpose: one means "install the entitlement
component and re-run", the other means "try again".

`130` means the run was stopped and **nothing actually failed** — a failure outranks
a stop, so a run that both failed and was interrupted reports `2`. In a batch that is
the difference between "re-run these" and "these are done"; for a single run it is
the difference between "press Ctrl-C again" and "re-verify 3 GB you already have". A
depot stopped mid-download counts as stopped, not as a corrupt depot, because
DepotDownloaderMod reports a cancelled child as `ok: False` and the two are otherwise
identical.

## Requirements

Python 3.10 or newer. Nothing else â€” no dependencies, no build step. The two
external binaries are installed on demand:

| tool | for | install |
|---|---|---|
| `steamcmd` | app info, `app_update` | `zaku tools install` |
| `DepotDownloader` | manifest-addressed fetches | `zaku tools install` |

```
git clone <this repo> && cd Zakuro-Cli
python zakuro_cli.py tools install
python zakuro_cli.py --help
```

SteamCMD's first run self-installs and wants `libc6-i386` on x86-64; if it exits
non-zero on a fresh install, that is the usual cause and `zaku tools status`
says so.

## `zaku getraw` — two numbers, no lua

Every other download route has to build a plan first: `zaku get` reads a provider
package, `zaku luatools` reads a `.lua`, `zaku auto` derives one from app info.
`zaku getraw` skips all of it. Hand it an app id and one or more
`depot:manifest` pairs and it drives DepotDownloaderMod directly — the same
per-depot subprocess every other route ends in, with no package, no `.lua` and no
`plan.build_plan` anywhere in the path.

```
zaku getraw --app-id 1145360 --depot 1145361:2652132447606849432
zaku getraw --app-id 1145360 --depot-file pairs.txt --out ./Dota2
zaku getraw --app-id 1145360 --depot 1145361:2652132447606849432 --dry-run
```

Use it when you already hold the two numbers — a manifest id from a sidecar, a
forum post, or another tool — and manufacturing a `.lua` just to be allowed to
use them would be busywork. It is the *rawest* route: it will not look up a
branch, will not pick a platform, and will not verify the pair against anything.
A wrong manifest id is a download of the wrong build, and nothing here will tell
you so.

`--depot` takes one pair and may be repeated; `--depot-file` reads pairs from a
file. A line is split on `:`, `;` or whitespace, `#` starts a comment, a line
that is not exactly two positive integers is skipped with a warning, and a depot
listed twice is fetched once. **The app id is required**: DepotDownloaderMod
addresses its CDN session by app, and a depot id does not imply its app, so there
is no guessing it and no default.

| flag | |
|---|---|
| `--app-id <n>` | required; the app the depot belongs to |
| `--depot <d:m>` | a `depot:manifest` pair; repeatable |
| `--depot-file <path>` | read pairs from a file, one or more per line |
| `--depotkey <hex>` | a bare 64-hex key for every depot, or `depot:HEX` for one |
| `--keys-file <path>` | a `depot;key` file, as the other routes write |
| `--out <dir>` | where the contents land |

A key is only needed if a depot is encrypted, and it is supplied the same way as
everywhere else — written to a `depot;key` file, never onto the command line of
the child. Entitlement is unchanged too: entitlement to a title still comes from
the Steam CM handshake DepotDownloaderMod performs, and an unowned or locked
depot is refused there with the child's own message.

## `zaku luatools` â€” a LuaTools package

LuaTools (the GUI at github.com/madoiscool/LuaTools) hands out a package: an
`<appid>.lua` pinning an app to specific depot manifests, plus one
`<depot>_<manifest>.manifest` per depot. This command takes one of those and
fetches it, and it is the shortest route to the build a package names.

```
zaku luatools ./658620.zip
zaku luatools ./unpacked-folder
zaku luatools 658620.lua --out ~/games
zaku luatools ./658620.zip --dry-run --json 2>/dev/null | jq .plan
```

A `.zip`, a folder, a bare `.lua` and a single `.manifest` are all accepted,
because all four are what you end up holding.

**Anonymous by default, like LuaTools.** No `-username`, no `-password` â€” the
tool logs on anonymously and the depot keys do the work. A key is a 256-bit AES
key the Steam client is given for the depots of a title the account is entitled
to, and it is both necessary and sufficient to decrypt one. Two sources, lua
first:

- `addappid(<depot>, 1, "<64 hex>")` in the lua, and
- Steam's own `config/config.vdf`, which has a key for every depot of every
  owned title. **Only if you name it**: `--config-vdf PATH` points at one, and
  there is no search. `--no-config-vdf` is therefore the default now rather than
  a flag anybody needs.

`--login` switches to the logged-in account for depots that need an entitlement
rather than only a key.

**One DepotDownloader process per depot, and that is not optional.**
`-manifestfile` is single-valued in the tool: it is read once into one field and
then applied to every depot in its internal loop. Ask for four depots with four
manifest files in a single invocation and the first file wins for all four â€”
three depots are fetched against another depot's file list, the tool exits 0,
and the result looks complete and is wrong. So this command never batches, and
**`--os` filters by the depot's own name**, because this command deliberately
does not ask steamcmd what the app looks like — asking would be the difference
between fetching an archived build and fetching the current one while appearing
to do the former. So the name tier of `plan.os_matches` decides, with the
conservative direction that matters: a depot whose name carries no platform word
is **kept**, and only one the naming positively places elsewhere is dropped.
Dropping a depot it cannot place is how a package silently loses the German
language pack.

    depot 2130462 (FATAL FRAME Linux 64-bit) skipped: named linux; not windows
    depot 2130464 (GAME Mac) skipped: named mac; not windows
    3 of 5 depot(s) kept for windows

It had no `--os` at all until 2026-10-15, which meant `zaku fixes --fetch` —
which composes this command — fetched whatever the lua pinned. `--all-platforms`
overrides it when both are given.

`--validate` is turned on automatically whenever the destination already holds
files (without it a resumed run compares the files against the manifest it was
just handed, finds them all matching, and exits 0 having downloaded nothing).

A `.manifest` sidecar is only used when its contents agree with its name. The
depot id and manifest id are both in the file's metadata as well as in its
filename, so a package that was renamed or mis-extracted is caught rather than
fetched â€” that failure is a successful download of the wrong build, which is the
one outcome worth being paranoid about.

### Which manifest each depot gets

In order, and the order is the point:

1. an active `setManifestid` â€” the file asked for that exact build;
2. the public branch's current manifest, with `--public` (needs steamcmd);
3. a **commented-out** `setManifestid` â€” LuaTools writes these deliberately when
   "Auto Update Apps" is on, and for a beta-branch depot with no public manifest
   it is the only build the file knows of.

A depot with a pin that disagrees with what public ships is flagged before the
download starts. It is not overridden: pinning is the whole point.

`--dry-run` prints that plan, the resolved keys (never their values), the
estimated size and the destination, and stops.

## Linux

Python 3.10 or newer, and no build step. The two external binaries install on
demand, and on Linux they need three things that a Windows box does not:

```bash
sudo apt install p7zip-full libc6-i386        # Debian / Ubuntu
sudo dnf install p7zip-full glibc.i686       # Fedora

python zakuro_cli.py tools install
python zakuro_cli.py tools status --deep
```

| need | why |
|---|---|
| `p7zip-full` (or `unrar`) | DepotDownloaderMod ships as one `Release.rar` and nothing in the standard library reads RAR. `7z` does not have to be on `PATH` â€” the usual install locations are tried. |
| .NET **runtime** 9 | DepotDownloaderMod targets `net9.0`. On Linux it runs as `dotnet DepotDownloaderMod.dll`, so the runtime â€” not the SDK â€” is what has to be there. `sudo apt install dotnet-runtime-9`, or dot.net/download. |
| `libc6-i386` | SteamCMD's first run self-installs a 32-bit Linux client and will not start without it. Only needed for the `app` and `info` paths, not for `luatools`. |

`tools status` names whichever of these is missing rather than failing later
with a framework error or a usage message. The SteamCMD path is Linux-first:
the installer fetches Valve's own `steamcmd_linux.tar.gz`, and there is no
Windows installer here â€” on Windows, install SteamCMD yourself and point
`--steamcmd` or `ZC_STEAMCMD` at it.

## The two download paths, and when each is right

They are not interchangeable, and neither is a fallback for the other.

**`zaku app` â€” SteamCMD.** Valve's own client. It fetches what the account's
licence currently points at, lays it out as an installed game, runs the app's
`installscript.vdf`, and delta-patches against whatever is already on disk. Use
it when the goal is *a playable game directory*.

**`zaku depots` â€” DepotDownloader.** Takes an explicit `-depot`/`-manifest` pair
and gets exactly that immutable build. SteamCMD cannot do this â€” it takes a
branch, not a manifest â€” which is the whole reason the second path exists. Use
it for archival, for a reproducible build, and for anything already installed
whose manifest is no longer advertised. Use `zaku harvest` first to find the
manifests a local install actually has.

## How `zaku get` actually gets the bytes

It runs **DepotDownloaderMod** as a subprocess, one process per depot. That is
not a preference; it is the only arrangement that works, and the reason is worth
knowing because it explains several design decisions downstream.

A depot's chunks are addressed by a CDN auth token that only a Steam CM session
can issue. DepotDownloaderMod opens that session. This tool does not, and
cannot fake it: the updated SFF fork documents the same dead end in its own
source.

```
# CDNClient() blocks on CM round-trips (server list + licenses).
# Steam now refuses manifest requests from clients that don't own the
# depot, so an anonymous login just stalls here - this path is dead.
```

An earlier version of `cdn.py` guessed a `steampipe.akamaized.net` chunk URL from
a "request code" fetched from a third-party mirror. The *guess* was deleted — a
fallback that cannot work is a trap — and the comment explaining why was wrong
in a way that mattered. It said the URL "404s, because it was never how
manifests are fetched", and that a request code "cannot fetch a manifest without
the CM session that issued it". **Both were tested on 2026-10-21 and both are
false:**

```
GET https://steampipe.akamaized.net/depot/472871/manifest/7768828227208668591/5/<code>
  -> 200, 154,764 bytes, a zip wrapping the 193,034-byte manifest
```

where `<code>` came from a **third-party** request-code service, not from a CM
session, and the account owns nothing. The URL was never the problem; a *valid*
code was, and the code does not have to come from Steam.

That is now a route: `gmrc.py`. It is **not** the default, and it is not free —
see *Choosing where a manifest comes from* below.

What survives in `cdn.py` is the half that is genuinely useful and testable:

| | |
|---|---|
| `cdn.fetch_manifest` | `GET https://manifest.luastools.xyz/m/{depot}/{manifest}` — a plain HTTPS GET, no session, no key. Verified byte-identical (140,655 bytes, sha256 `8b506229…`) to a provider's own sidecar. |
| `cdn.cache` | `<out>/.zaku/depotcache/{depot}_{manifest}.manifest`, content-addressed, so a second run reads rather than refetches. A cache hit is verified as strictly as a fresh fetch — a poisoned or truncated entry is refetched, never trusted. |
| `cdn.parse_manifest` | The payload is plain protobuf. Field numbers come from SteamKit's generated schema, not from a guess. **Whether the filenames are encrypted is read from the manifest's own metadata, not guessed** — see below. |
| `cdn.tally` | What is on disk against what the manifest says: `files`, `verified`, `missing`, `wrong`. This is what answers "did that download work". One entry's worth of it is `cdn.census_entry`, which both `tally` and `verify_depot.py` go through. |
| `gmrc.fetch_manifest` | The request-code route: a code from a third-party service, then the manifest from Valve's own content host. **Opt-in** — see *Choosing where a manifest comes from*. |

### Filenames are sometimes ciphertext, and it is stated in the file

Roughly 1.5% of depots encrypt their filenames. When they do, each path in the
payload is `base64(AES-256-ECB(key, iv_ciphertext) ‖ AES-256-CBC(key, iv, body))`,
so the depot key is needed twice and a wrong one fails the PKCS#7 padding rather
than producing an obvious error. The depot key is the **only** place it appears in
a manifest; the payload itself is plaintext.

Whether a given manifest does this is one field in its metadata section, which
`manifest.read_from_bytes` decodes. `cdn.parse_manifest` reads it. It used to
guess instead, by trying the plaintext branch first and taking whatever came
back, on the reasoning that the encrypted case is rare. **That reasoning has a
hole: the plaintext branch does not fail on an encrypted manifest**, because a
base64 blob decodes as valid UTF-8. So it returned a full listing of 288
ciphertext paths, and a complete, byte-exact download was reported as *287 files
absent*. The two branches share no filename at all, so nothing downstream could
have told the answers apart by counting. See `CHANGELOG.md` `b278ba2`, and
`real_4019221.manifest` for the fixture that pins it.

A wrong key on such a depot is now refused by name rather than answered with
ciphertext.

### Is the hubcap-free path real? The manifest half is; the chunk half is shown by pure-Rust tools

This was checked against working tools, not reasoned about.
[`jericjan/SMD`](https://github.com/jericjan/SMD) is a
Python manifest-decrypt tool whose own source proves the manifest half is
hubcap-free: it gets gids from anonymous PICS (`steam.client.SteamClient` ->
`get_product_info` -> `depots[id].manifests.public.gid`), fetches the manifest body
with a bare `httpx.get` (using `CDNClient` only to pick the content server) once it
has a request code, and decrypts filenames with its own AES implementation of the
same construction `cdn.parse_manifest` reads. Two implementations of one format,
independently. (SMD's own README lists `aria2`/`axel` as its transfer and requires
GreenLuma, so it is prior art for the manifest *technique*, not a GreenLuma-free
tool.)

Two things the manifest-only reading does **not** settle, and the README should not
imply they are:

- **It fetches the request code from a third-party server**, a base64-obfuscated
  endpoint with a Morrenus fallback. It never computes one from its own CM session.
  A zaku that wants no third-party dependency would have to do the real CM path.
  **`gmrc.py` does the same thing and says so**: the code is bought, not computed.
- **The request code is the real gate.** Since May 2022 the CDN needs a
  short-lived code issued per `(app, depot, manifest, branch)`, gated on the asking
  account's entitlement and returned identically to all users; `0` is a refusal,
  server-side and keyed to entitlement not IP. The January 2025 lockdown stopped
  codes for deep history on most games.

**The second bullet is about *Steam's* GMRC, and that is not the whole of it.**
Steam's own request-code service is entitlement-gated. A **third-party** one is
not: the services `gmrc.py` uses will issue a code for a manifest the account
does not own, and Valve's content server accepts it. Measured 2026-10-21, on
depot 472871 / manifest 7768828227208668591 — a title this tool has no licence to:

| | |
|---|---|
| the code | `GET https://gmrc.wudrm.com/manifest/7768828227208668591` → a bare decimal, **over HTTPS** (the plain-HTTP form works and is refused on purpose: a request code is a bearer credential for that build) |
| the manifest | `GET https://steampipe.akamaized.net/depot/472871/manifest/7768828227208668591/5/<code>` → 200, 154,764 bytes, a zip wrapping the 193,034-byte manifest |
| what it is | the **original**, with `filenames_encrypted=True` — the mirror serves the same build pre-decrypted, at 140,742 bytes with `filenames_encrypted=False` |
| that it is the same build | decrypted with the depot key it reads **914 paths**, the identical path set the mirror's pre-decrypted copy gives |

**The codes are per-request and ephemeral.** Every call returns a different code
for the same manifest. They are not a credential, not a cache key, and nothing
stores one.

**Three services are asked, in order, and the third is the only one that asks to be
addressed by name.** `manifest.manifestdex.com` documents a required
`User-Agent: ManifestDeX/1.0` and a `429` carrying `Retry-After`; both are honoured,
and the wait is **one retry, capped at five seconds**, because a sweep that sits
still on one busy host looks exactly like one that is working. It is asked **last**,
only when the two anonymous services both say nothing. **Nothing that service says
about itself has been measured** -- no request has left this tree for it -- and
`manifestdex.md` sets its documentation beside the six claims the checks assert.

The **chunk half is not a wall**: two independent pure-Rust tools do it with no
`.NET`. [`MCbabel/Steam-Manifest-Downloader`](https://github.com/MCbabel/Steam-Manifest-Downloader)
ships a default built-in Rust engine (`steam-vent`) that does anonymous login,
manifest request codes, and **chunk download and decryption in process**;
[`landaire/steamroom`](https://github.com/landaire/steamroom) is a pure-Rust crate
that does the same (chunk decrypt + decompress: AES-256-CBC, Valve LZMA, Valve
zstd, zip) with a CDN server pool. So a `.NET`-free transfer is demonstrated; the
open question is entitlement, not mechanism.

Whether any of it matters depends on a question the operator **has** now
answered: *"the whole point of the tool is to download unowned games."* That is
the **unowned** branch, where **Steam's own** GMRC returns `0` server-side,
keyed to entitlement -- for exactly the titles the tool exists to fetch, so a
`.NET`-free chunk engine would fetch none of the catalogue. The manifest half
stays useful and is already covered (`cdn.fetch_manifest` is an anonymous GET,
and `zaku get`/`zaku auto` take the provider package path). The thread is
**closed**, not parked: the two Rust tools are the proof that a `.NET`-free
chunk path *exists*, not a plan for this tool. `CHANGELOG.md` has the re-read
and `HANDOVER.md` section 2b has the long form.

**One correction to that, dated 2026-10-21, and it is a correction of the
*closure* rather than of the reading.** The paragraph above is right about
Steam's GMRC and wrong about what that means, because the request code does not
have to come from Steam. A third-party service will issue one for a manifest
the account does not own, and Valve's content server accepts it -- measured, in
the table above. **The route exists; what it costs is a third party in the
path**, which is a decision for the operator rather than a fact about the
mechanism. It is therefore a **choice**, and the default is the route that has
no third party in it.

### Choosing where a manifest comes from

```bash
zaku get 472870 --provider ./472870.lua --manifest-source cdn
```

| value | where the manifest comes from | who is in the path |
|---|---|---|
| `mirror` | `https://manifest.luastools.xyz/m/{depot}/{manifest}` — byte-for-byte what this tool has always done, and one host with no fallback | the mirror |
| `archive` | the Internet Archive's snapshot of ManifestHub: `.../manifest-hub-repo/branches.zip/branches/{app}/{depot}_{manifest}.manifest` | the archive |
| `cdn` | a request code from a third-party service, then the manifest from `steampipe.akamaized.net` | the request-code service, and Valve |
| `auto` | **the default** — the mirror, then the archive, then the content host | the mirror, and each later host only if it is needed |

**`auto` falls back only on an absence, not on a fault.** A mirror that
answered and did not have the build is an absence, and the next route is worth
trying. A mirror that is *broken* is a fault, and it is reported rather than
worked around — and the reason is not tidiness: **the routes do not all serve
the same bytes.** The mirror's copy and the archive's copy are pre-decrypted and
need no depot key; the content host's copy is the original, with the filenames
encrypted, and needs the key. Falling back on a fault would silently turn a
listing that needs no key into one that does, and the operator would find out
from a depot that refuses to decrypt rather than from a line that says where the
bytes came from. **The archive is tried before the content host** because it
serves the same pre-decrypted bytes the mirror does, so it can stand in for the
mirror without changing anything about the result.

**The archive is keyed by app, not by depot**, so it is used only where the app
id is known; without one it is skipped and `auto` goes on to the content host.
Its coverage is uneven — measured 2026-10-21, Higurashi depots 472872 and 472873
answer 503 consistently while 472871 answers 200 — so it is a **redundancy
source, not a primary**. Where it does answer, its bytes were byte-identical to
the mirror's: depot 658621 / manifest 2378265908064537538, 140,655 bytes, sha256
`8b506229...`.

**Where the choice is set.** `--manifest-source` is on `zaku get`, `zaku getraw`,
`zaku plan`, `zaku auto` and `zaku luatools`; `defaults.manifest_source` in
`config.json` sets it for good; the flag beats the file. `zaku provider` reports
the source in force and what each one costs, without downloading anything.

**The default is `auto`, and it costs nothing in the ordinary case.** A mirror
that has the build is the only host asked; the ladder moves only when the mirror
answers that it does not have that build. A mirror that *could not answer* is
still a fault and is still reported, so the default does not hand a request-code
service a list of builds to chase just because a host was busy.

**What it costs, plainly.** The request-code service is told which manifest ids
are wanted, which is a list of the builds being chased. The codes are
per-request and ephemeral — every call returns a different code for the same
manifest — and nothing stores one. The mirror needs no key and learns nothing
per fetch beyond the manifest id it was asked for. The archive also needs no key
and no account, but it does learn the app id and the manifest id, because both
are in the path; it is the one route that is a third-party *host* of the bytes
rather than a party in the fetch.



## `zaku csrin` — the board, and `zaku download` — the queue

Steam Underground (`cs.rin.ru`) is where a manifest id or a clean upload is
usually posted first: per-game `[Info]` threads with depot lists, and a
content-sharing forum with the files. This reads it.

```
zaku csrin search "hollow knight"      # by thread title
zaku csrin latest --forum 22           # Steam Content Sharing
zaku csrin topic 159676                # attachments and mirrors
zaku csrin get 159676 --out ./game     # fetch what the thread points at
zaku csrin get 159676 --links          # ...including the mirrors, not only the board's own files
```

**It needs a session, and it says so.** The index is public; `f=20` (Developer
Forum) and `f=22` (Steam Content Sharing) answer **401 to a plain request**
(measured 2026-10-21, `HANDOVER.md` §2b). There is no guest mode to fall back to,
so the refusal names the credential instead of reporting no results:

```
zaku auth csrin --cookie 'phpbb3_x_sid=...; phpbb3_x_u=...'
```

That is the **Cookie header** from a signed-in `viewtopic` request, not a single
cookie's value, because the board sets several and which one is load-bearing is
not something to guess. Nothing logs in for you: the form is a POST with a token
and a captcha, so a stored password would mean replaying somebody's login rather
than being handed a session. The cookie is never printed, and
`zaku auth logout --service csrin` removes it.

**A thread is read as two lists.** `downloads` are the board's own attachments
(`download/file.php?id=N`) — session-gated, fetched with the same cookie, and
named from the link's label. `links` are the external mirrors people post
(1fichier, pixeldrain, Drive, the author's host). `get` queues the first list;
`--links` adds the second. A thread with nothing on it says so rather than
producing an empty queue.

**`zaku auth status` reports it** with the rest of the credentials, and never
prints any of them.

### The download manager

`zaku download` is the same queue the browser uses, on its own:

```
zaku download https://host/a.zip --out DIR
zaku download https://host/a.zip https://host/b.zip --engine aria2
zaku download https://host/a.zip --name a.zip --force
```

Three engines, tried in this order:

| engine | when | notes |
|---|---|---|
| `aria2` | `aria2c` is on `PATH`, or `--engine aria2` | one batch file for the whole queue, `out=` per job, `continue=true`, up to 16 connections per file |
| `surge` | [Surge](https://github.com/SurgeDM/Surge) is on `PATH`, or `--engine surge` | `surge server --batch … --exit-when-done`; needs a job whose filename its URL already carries |
| `builtin` | always | `parallel.py`: ranges, resume with a span sidecar, throttling-aware retries, and a single-connection fallback for a host that ignores `Range` |

`--engine auto` (the default) prefers the external engines and uses the built-in
one when neither is installed. **An explicit engine that is not installed is a
line saying so and a run on the built-in path**, not a refusal: a machine without
`aria2c` is the normal case, and "cannot download" would be a lie about it.

A Surge batch cannot rename a file — it derives each name from its URL — so a
board attachment (`download/file.php?id=9`, whose real name is `GFX.rar`) is not
handed to it; those jobs go to the built-in engine while the mirrors go to Surge.
A Surge server that will not start (its daemon already holding the port, most
likely) hands its jobs to the built-in engine rather than failing the queue.

**One job's failure never stops the rest**, and the summary counts rather than
reassures: `3 downloaded (512.00 MiB), 1 already there, 1 failed`, with the
reason printed per file. A file already on disk is **skipped** and reported as a
skip — "already there" and "just fetched" are different claims, and `--force` is
how you ask for the second one.

## `zaku prep` detection - does this game need Steamless?

```python
python prep.py "<out>/A Date with Death"
```

Detection only. Nothing is written, renamed or launched, and the answer comes
with the evidence so a wrong one can be argued with.

Three separate questions, and none of them implies another:

1. **Is the executable SteamStub-packed?** Valve's DRM tool wraps the game binary:
   a `.bind` section holds a stub that runs before the entry point, checks
   ownership through the live client, and decrypts `.text`. Steamless removes it.
2. **Does it import the Steamworks API?** Then something has to answer it, which is
   what gbe_fork (Goldberg) provides.
3. **Does it import `steamclient.dll`?** Older titles link the emulated client
   directly instead of going through the `steam_api` shim. They need something
   answering just as much, but the fix is a different shape — the client DLL plus
   a loader beside it — so they are reported separately.

The gate for (1) is the **decoded header magic**, not the byte pattern. This is the
whole design and it is worth stating why:

> The v3.x signature starts `E8 00 00 00 00` -- `call $+5`, the get-EIP idiom
> every position-independent prologue emits. `BGI.exe` has that exact 30-byte
> sequence at `.bind+0x310` inside 129,680 bytes of the BGI engine's own packed
> asset data. Matching the pattern alone called it SteamStub 3.0.

So the pattern only selects a candidate; the header, decoded with Steamless'
`SteamXor` chaining cipher from immediately before the entry point, must yield
`0xC0DEC0DE` (3.0) or `0xC0DEC0DF` (3.1) at word 1. The magic also *names* the
generation. When it validates on `BGI.exe` the rest of the header agrees:
`ImageBase` `0x400000`, `AddressOfEntryPoint` matching the PE's real entry
point, and a bind-code offset of `0x310` -- the very offset the prologue was found
at. Per-generation field offsets differ (`SteamAppId` is at `0x30` in 3.0 and
`0x38` in 3.1), so nothing beyond the magic and generation is parsed.

### `BGI.exe` is SteamStub 3.1

This corrects an earlier conclusion in this repo's history. `BGI.exe` was reported
as carrying no Steam references at all -- no `steam_api` import, and no `steam`,
`appid` or `valve` string in either ASCII or UTF-16 anywhere in the file -- and
the conclusion drawn was that it therefore had nothing to do with Steam and the
launch error must have been Steam saying it had no record of the install.

**That was wrong, and the string scan was the reason.** A SteamStub resolves
everything at runtime through `GetProcAddress` using RVAs the header stores, so a
static scan finds nothing in *any* SteamStub binary. Structural detection is the only
kind that works. The launch error was the DRM's ownership check, which is exactly
what `zaku prep` is for.

v1.0 and v2.x are reported as **candidates, explicitly unconfirmed**: their headers
decode differently (v1.0 with `byte ^= index*index`, v2.x by disassembling the
entry point), so a signature match is not asserted as a fact. Steamless would have
to try them to be sure too.
**Nothing a run needs is written inside the game directory.** `<out>` is where
the depot contents land, and everything else the run produces goes under
`<out>/.zaku/` instead:

| | |
|---|---|
| `<out>/.zaku/depotcache/` | manifests, content-addressed |
| `<out>/.zaku/logs/<appid>-<timestamp>.jsonl` | the run log |
| `<out>/.zaku/logs/dd-<depot>.log` | DepotDownloaderMod's own log |
| `<out>/.zaku/keys/keys-<appid>.txt` | `-depotkeys`, `0600` |
| `<out>/.zaku/completed.json` | which depots finished here, at which manifest — so a re-run skips them (see below) |

`fetch._work_dir` is the only thing that decides this. The keys file and the
downloader logs used to go in the game's own folder, which put every depot key in
the run in plaintext inside the directory the operator is about to patch, launch
and hand to somebody else.

**A depot that finished here is not fetched again.** `checkpoint.py` records it
under `.zaku/completed.json`, keyed on **app, depot and manifest** — a depot id
alone does not say which build, and a re-run of the same depot at a new manifest
is a new download. Before skipping, `fetch.run_one` re-reads the manifest and
stats every file the manifest names: one `stat` per file, no hashing. A record of
a download and a folder that still holds it are different claims, and only the
second one is worth acting on after somebody has deleted a file. `--validate`
turns the skip off and fetches the depot as it always did; deleting
`.zaku/completed.json` does the same for the whole root.

**A depot that stops producing is restarted, not waited on.** Each depot gets three
attempts, two seconds times the attempt between them, and a child that has produced
_nothing_ for 120 s is stopped so the next attempt can start. Silent is not slow: a
content server that stops answering holds the pipe open, `_run_child`'s read loop
blocks on it, and before this the run waited for as long as the socket stayed up.
"Nothing" is measured two ways, because either alone is misleading — the
destination's size, which is no signal on its own since depot files are preallocated
at full length the moment they are created, and the child's own output, which misses a
transfer that runs quietly. Neither moving for the full window is a stall.

A refusal is never retried: Steam declining a key, a build or a request code says the
same sentence every time, so attempts two and three only postpone the message the
operator needs. A stall is the opposite — the connection that went quiet is not the
one the retry opens — so it is retried, and the retry passes `-validate`. That part is
not optional: the stopped child left files at full length that are not finished, and
without `-validate` the next attempt skips every one of them by size and reports
success over a hole. Validation is also the one phase the watchdog stands down for,
because hashing writes nothing and can print nothing for minutes on a large depot;
killing that would redo the same hashing three times and then blame a depot that was
never at fault. `Ctrl-C` is honoured throughout.

One thing cannot be redirected, because DepotDownloaderMod creates it under `-dir`
and offers no flag for it: its `.DepotDownloader` scratch directory. It is removed
after a run that **succeeded** and left in place after one that did not, since an
interrupted run's state belongs to the next attempt.

What is in it is not worth having. `depot.config` measures 19 bytes for 658620's
249-chunk depot and 90 bytes for depot 2415011's 5,470 â€” a header, not a
per-chunk ledger â€” and `staging/` is nothing but empty directories, 226 of them
for depot 2415011, mirroring the manifest's own directory entries including the
macOS `.app` tree. Removing it costs no resume capability: a re-run validates by
hashing what is already on disk, and a run that deleted its own state and then
reported `Downloaded 0 bytes` on all five depots is what that looks like.

This is also what LuaTools does â€” `SteamService.cs` removes the same directory
once a download succeeds.

**That scratch directory is not content, and treating it as content is how a
53 GiB download reported success having fetched nothing.** `zaku luatools` decided
whether a run was a resume with `any(dest.iterdir())`, which is *true* for a
directory holding nothing but `.DepotDownloader`. A run stopped before writing a
single byte leaves exactly that behind, so the next run called itself a resume,
passed `-validate`, compared an empty directory against the manifest, and finished:

```
[1/1] depot 3768761 manifest 88787727931606958  (resuming, validating first)
done: 0 B in C:\zaku-test\app 3768761
```

Whether a destination is a resume is now asked of **content** rather than of
directory entries: any entry that is not `.DepotDownloader`, at any depth, since a
depot can legitimately put its files in a subdirectory and a directory holding only
subdirectories is still a partial download worth resuming.

**And exit code 0 is not evidence that anything was fetched.** DepotDownloaderMod,
given an encrypted depot whose filename list it cannot decrypt â€” no key, the wrong
key, or a key the run never had â€” has nothing to write, validates an empty directory
against nothing, and exits clean. So a depot that claims success while the
destination holds no game files is counted as a failure and says which of the two
ways it happened, instead of being read as progress. The destination check is what
tells it apart from a *resumed* depot that wrote nothing this run and is a
legitimate completion of an earlier one.

**One process per depot** because `-manifestfile` is single-valued. Passing
several manifests would hand every depot the same one.

**`-validate` is not an optimisation.** With `-manifestfile`, the downloader
compares what is on disk against the manifest it was just handed, so without
`-validate` a resumed run skips every existing file, fetches nothing, and exits 0
over a half-written directory. It is on by default for that reason;
`--no-validate` trades a real risk for a little speed and says so.

## Which build is this? `Zakuinfo.txt`

A depot directory has no name that says what it is. `C:\Games\app 3768760` is
53 GiB of content and tells a reader nothing. So a successful download writes the
answer into the folder it just filled:

```
007 First Light -- fetched by zakuro-cli 0.1.0

  Fetched       2026-10-09T16:37:41+00:00
  App id        3768760
  Branch        public
  Steam build   (not fetched; app info is not read on this route)

  Build identity -- depot and manifest ids. These are what this
  folder holds, and they are stable: asking for the same manifest
  id again is how you get the same bytes. A Steam buildid is not,
  because it moves whenever a new build ships.

         depot              manifest  built                  size
       3768761     88787727931606958  10/06/2026 13:55:17    53.36 GiB
                                      from the .manifest file

  On disk       53.36 GiB (57,291,721,105 bytes)
  Transferred   50.72 GiB (54,456,030,224 bytes over the network)
  Depot keys    1 from lua
```

**The depot and manifest ids are the identity, and Steam's `buildid` is not.** A
`buildid` is what the store's public branch points at; it moves when a new build
ships whether or not these bytes changed, and nothing on the `luatools` route
fetches app info unless `--public` was passed, so there is usually none to write.

**The date is the manifest's own timestamp**, read out of DepotDownloaderMod's
`Manifest 88787727931606958 (10/06/2026 13:55:17)` line — the most useful single
fact about a fetch, and it costs nothing because the output is already in memory to
decide whether the run succeeded. Nothing reopens the log file; the next run of the
same depot overwrites it.

**Written only after a clean run.** A record is a claim about what is on disk, and
one written after a partial fetch would name a build that is not there -- read by
`zaku verify` as authority. A missing file says nothing and costs one re-download.

**Every route writes it: `zaku luatools`, `zaku get` and `zaku auto` alike.** This
section used to be true of `luatools` only, and said so in a way that read as a
general property -- `fetch.run_one` called neither `buildinfo.write` nor
`library.append`, so a game fetched by the command the page's own button runs left
no record, no history line, and therefore nothing for the Games panel to list and
nothing for `verify` to check. `CHANGELOG.md` 2026-10-16 has the measurement and the
four things that were quietly not working.

A machine-readable twin lives at `.zaku/build.json`, written first and atomically
through a `.part`, because the text file is the one people edit and the JSON is the
one a program should parse. `Zakuinfo.txt` is skipped by the resume test above,
along with `.zaku/`, so the second run after a clean fetch is not mistaken for a
resume and does not re-validate 53 GiB for nothing.

### `zaku verify` checks the folder, not the store

`zaku verify` used to derive every manifest from current Steam app info, which
answers *"is this folder still current?"*. For an archival download — the entire
reason `zaku luatools` pins manifests — that is the wrong question: verifying an
older build compared it against a manifest it was never fetched from and reported
the result as though it were about the bytes on disk.

So it reads `Zakuinfo.txt` first and verifies the depot/manifest pairs in it, and
says so when the store has moved on since. The record is **searched for**, not
derived, because the two commands do not derive the same folder: `luatools` only
reads app info under `--public`, so a normal download lands in `<out>/app 3768760`
while `verify` derives `<out>/007 First Light`. It looks in `--folder` first, then
the derived path, then one level under `--out`, matched on **the appid recorded
inside each file** rather than on the folder's name. An explicit
`--depot-ids`/`--skip-depot` still wins. No record means the old behaviour.

### Choosing a platform: `--os`, and how a depot name is read

A title usually ships one depot per platform, and the question is which of them to
fetch. `oslist` is the primary signal and it is often absent: Steam stopped writing
it on the depot itself, and current app info carries it in the depot's `config`
block, which `parse_depots` reads — with the depot's own top-level field winning
when a dump has both. A depot silent in both places is **kept**, with a visible
reason, because guessing wrong in either direction is expensive.

**`osarch`, and a language pack whose name says nothing.** Both sit in the same
`config` block and both are read now: `zaku info` reports `osarch` (`"64"` where
Steam states it, empty where it does not), and a depot with `config/language` set
is a language pack whatever it is called — before this, only a name containing
"Language", "French" and so on was. `--osarch` was always a pass-through to
DepotDownloaderMod; what was missing was zaku's own table being able to say which
depot that flag would pick.

**And a number rule with one exception.** Steam numbers a title's own depots from
1000 upwards, so anything below it is shared config — except on the handful of old
Valve titles that predate the convention. Portal's depots are 401-410 and
Half-Life 2's are 221-234; read by number alone, the whole game was `config`, a
default run selected nothing and exited 0. When the app id *and* every depot it
manifests are below 1000, they are content — decided once in `parse_depots`, not
by a lower threshold, so every modern app is untouched.

When there is no `oslist`, the **depot name** decides, from two vocabularies
consulted in order:

| vocabulary | form | source |
|---|---|---|
| `PLATFORM_TAGS` | bracketed — `[win]`, `[win64]`, `[mac osx]`, `[steamos]` | SFF's fallback names |
| `BARE_PLATFORM_TOKENS` | whole words — `win`, `windows`, `win64`, `mac`, `macos`, `macosx`, `osx`, `linux` | the 42 lua.tools packages in `C:\Steam\config\stplug-in` |

**The second table exists because the first matched none of them.** It had only
bracketed forms; lua.tools tags its depots `(windows)`, `(macos)` and, far more
often, plain prose — `data_windows`, `DEV_WINDOWS`, `Disco Elysium English Win64`,
`NEEDY GIRL OVERDOSE Win`/`Mac`, `Higurashi Watanagashi OSX Depot`, `Linux - App`.
Across 309 depot names, 198 carry a platform word and the bracketed table saw
**none** of them. `--os windows` therefore fetched the macOS depot too — 1.22 GiB
of it, measured.

Two things about the second table that are not obvious:

- **Whole tokens, never substrings.** `mac` inside `Mac - App` is a platform;
  `mac` inside `Machina` is not evidence of anything. Splitting on every
  non-alphanumeric is also what makes `data_windows_lang_en` a Windows depot while
  `data_lang_en`, in the same package, stays a language depot and is kept.
- **The bracketed table is asked first**, so a bracketed name keeps the reason it
  has always reported and every pre-existing answer is byte-identical. The bare
  table is only reached when the bracketed one found nothing.

**The conservative direction is the point and it is checked.** A tag that matches
too eagerly drops content, so the guarantee is that all 111 corpus names carrying
no platform word at all are still kept, under every target — verified by replaying
every real name in the corpus, not by a curated list.

#### When the name says nothing at all, the depot's own manifest decides

Both of those tables read metadata written *about* a depot, and on a modern app
there is none. **App 410890 (Higurashi Ch.2) publishes all three of its depots with
no name and no `oslist`**, so `os_matches` answered `no oslist and no platform tag;
kept` for every one of them and `zaku get` downloaded all three into the Windows
tree. Measured on the real manifests:

| depot | files | `.exe`/`.dll` | foreign shape | at the depot root |
|---|---|---|---|---|
| 410891 Windows | 868 | 19, incl. `HigurashiEp02.exe` and `steam_api.dll` | none | a Windows executable |
| 410892 Linux | 880 | **15, all Unity `*_Data/Managed/*.dll`** | 10 `.so` | `HigurashiEp02.x86_64` |
| 410893 macOS | 903 | **15, every one inside `HigurashiEp02.app/`** | 903 `*.app/` | the bundle |

The Linux depot ships four **empty** directories —
`HigurashiEp02_Data/Plugins/x86/`, `x86_64/`, `Mono/x86/`, `Mono/x86_64/` — and the
empty `Plugins/x86/` is enough: Mono resolves `CSteamworks` there instead of
`HigurashiEp02_Data/Plugins/CSteamworks.dll`, `System.DllNotFoundException` is
raised twice inside `Assets.Scripts.Core.GameSystem.OnDestroy`, and the game exits
after about 1.1 s with no error anyone is shown. The macOS depot is 903 paths of
bundle in the same folder. `zaku fix` is not involved and needs no change; the
patch is not the fault.

So there is a third tier, and it is the only one that can see a manifest:

> **A depot is another platform's when its manifest carries a shape no build for
> the target carries, *and* it ships no executable of the target's own.**

| | shapes |
|---|---|
| Linux's | `.so` |
| macOS's | `.dylib`, `.nib`, a `*.app/` segment, a `*.bundle/` segment, `Contents/MacOS` |

Three things about that sentence are not decoration, and each is a bug the other
way round:

- **Both halves are load-bearing.** Signature alone drops a Windows depot that
  legitimately bundles a `.so` beside its `.exe` — a Linux launcher, a crash
  handler. "Ships nothing for us" alone drops every depot whose root executable this
  cannot recognise. A depot carrying `.so` **and** a root `.exe` is kept.
- **A shape is foreign to every target but its own.** A Linux depot is made of
  `.so` and a macOS one of `*.app/`, so a flat table of "foreign things" would skip
  the very depot being asked for. The tables are keyed by owner and the target's
  own shapes are not consulted against it — which is what keeps 410892 for `--os
  linux` and 410893 for `--os macos`.
- **The target executable is a *path*, and the root is in it.** "Has a `.dll`" is
  true of all three depots above and true of nothing at all: 410892's fifteen are
  shared Unity managed assemblies and 410893's fifteen all live inside
  `HigurashiEp02.app/`. A `.dll` outside a bundle and outside a subdirectory is what
  separates the first from the second. macOS is the one target whose executable is
  *not* at the root — its root holds a bundle directory, so the binary is
  `Game.app/Contents/MacOS/Game` — and both are accepted.

**It fails open in every direction, and a depot it cannot weigh is kept.** No
listing, an unreadable manifest, a depot with no usable key, an unknown `--os` — all
keep. A false negative puts a Linux depot in a Windows folder, which is the bug;
a false positive leaves a folder with no game in it, which is worse. A depot whose
listing could not be read is **named on the plan** rather than silently kept, so
"kept" is never mistaken for a verdict.

**What it costs.** One manifest fetch per depot that survives the naming tiers,
before any content byte moves. **The package's own manifest wins** — then
`<out>/.zaku/depotcache/`, then the mirror — so a second run reads rather than
refetches, and a package that shipped its manifests is not asked about them.
`plan.py` is still the no-network module its first line claims to be:
the listing arrives through an injected `listing` callable and `fetch.py` is the
only thing that touches a disk or a socket. `zaku luatools --os` filters by depot
**name** only and is unchanged.

**Fixed 2026-10-21: the tier was asking the mirror for a listing the package
already had.** The download path always preferred the package's sidecar
(`fetch._manifest_for`), so a package carrying its manifests was *fetched* from
them — but the *listing*, which is the thing that decides which depots belong
to another platform, went to `manifest.luastools.xyz` instead. `HANDOVER.md` §2
settled the Higurashi Ch.3 question and named the cause in one row of its table:
**"the tier missed the package-local manifest sidecars and was forced through the
mirror, which is a different fetch path."** That row is fixed.

The package's sidecar is **checked against the build being asked for** before it
is adopted, because the sidecars are keyed by depot and the build the plan
wants can be a different one from the one that was shipped. A sidecar that does
not describe the depot and manifest asked for is refused, and the refusal is
logged rather than silent — adopting another build's listing would put a wrong
answer in front of the check that decides which depots a title downloads at all.

#### Fixed 2026-10-19: a depot kept with *no* evidence was reported as one resting on a name

The sentence above — "kept is never mistaken for a verdict" — was **not true when
the package carries no depot names**, and Higurashi Ch.3 (app 472870) is the case
that showed it. Found 2026-10-18, fixed 2026-10-19; the finding below is kept as
the record because the tier's non-firing is still only a hypothesis.

**What happened.** A package whose lua had no `addappid` name comments — the
manifest ids were all there, the platform names were not — produced a plan that
kept depots `472871`, `472872` (OSX) and `472873` (Linux), and all three were
downloaded into the Windows tree: 1,822 files, ~1.35 GB, with `libsteam_api.so`
sitting in `HigurashiEp03_Data/Plugins/x86`. It looked like a patcher failure and
was not.

**The third tier would have caught it, and this was checked rather than assumed.**
Run against the exact manifests that run left in its cache:

| depot | manifest verdict for `--os windows` |
|---|---|
| 472871 | kept (914 paths, ships `HigurashiEp03.exe`) |
| 472872 | **skipped** — `manifest carries *.app/ and no windows executable` |
| 472873 | **skipped** — `manifest carries .so and no windows executable` |

The mirror carries all three manifests, `--out` has a non-empty default, and
`fetch.build()` forwards the listing on every path. The tier was committed at
14:26 local and the download ran 17:47–17:53 local the same day, so it existed
and did not fire. **Why it did not fire is not established.** The leading
hypothesis is that the manifest could not be decoded because no depot key was
usable at plan time — the community key database is refused without
`--allow-suspect-key`, an unreadable listing then fails open, and all three are
kept. That is consistent with what a reproduction attempt prints, but it is a
hypothesis and has not been confirmed against the original run's log.

**The part that was confirmed was the reporting, and that is the part fixed.**
`plan.build_plan` collected every depot it could not weigh into one `unread` list
and reported it as:

> *N depot(s) kept with no readable manifest, so their platform rests on the depot
> name alone*

For a package with no depot names **there is no name to rest on**, and the message
read as reassurance when the tool in fact knew nothing. A depot kept with zero
evidence was presented exactly like one positively confirmed, which is the failure
mode the sentence two paragraphs above claims to prevent.

The platform filter itself is not changed — failing open is the right policy,
because refusing a depot whose manifest cannot be read would break every first
fetch of a depot the mirror does not carry. What changed is that the plan now says
which tier decided each depot, and says something *different* when none did:

- **The `unread` bucket is split in two.** A depot whose `oslist` or name placed it
  keeps the original note — the platform genuinely rests on that label. A depot
  with neither gets a second, louder note, **"no evidence at all"**, that says in
  so many words that nothing placed it and it was kept only because nothing argued
  against it, and names the three fixes (a name, `--app-info`, a sidecar or a
  working key).
- **Each row carries `os_evidence`** — `oslist`, `name`, `listing` or `none` — in
  `to_dict()` as well as the text, so a machine reading only the JSON can tell a
  keep from a confirmation. `os_evidence_of` shares `PLATFORM_TAGS` and
  `BARE_PLATFORM_TOKENS` with `os_matches`, and a check fails if the label ever
  disagrees with the verdict.
- **A manifest that is present but whose key is missing is its own reason.** That
  is the case the hypothesis above points at, and it is the one the operator can
  fix, so the row says `manifest present but no usable key: …` rather than filing
  it under "no readable manifest". The phrase is `cdn.parse_manifest`'s own,
  produced in the check by parsing the committed encrypted manifest with a wrong
  key — not quoted by hand.

The three claims are proved in `zaku_check.py`'s `_platform_checks` and each has a
`_redability.py` mutation that folds it back (`os evidence:` — 3 of 3 red).

**If a plan still keeps several content depots**, confirm the list before
committing to the download: `zaku plan <app> --provider <pkg> --os windows`, then
fetch the one you want with `--only <depot>`. That is what worked on Ch.3.

### Downloading faster: `--cellid`, `--lancache`, `--max-downloads`

DepotDownloaderMod **is** a SteamKit2 client — the same library LuaTools and
BetterSteamTools use, the same CDN, the same depot keys. There is no faster
"Steam route" to switch to. SteamCMD's `app_update` cannot do this job at all: it
takes an app id and a branch, never a depot or a manifest id, so it can only fetch
"the version your licence points at" and lays files out in Steam's depot structure
rather than a flat directory.

What is real is three settings, now on `depots`, `luatools`, `get`, `plan` and
`batch`:

| flag | effect |
|---|---|
| `--cellid N` | fetch from a specific CDN edge. Omit for the one Steam suggests |
| `--lancache` | use a LAN cache. **No effect on a first fetch** — it only has something to serve on a re-download, where it is the one setting that is genuinely transformative |
| `--max-downloads N` | concurrent chunk downloads. Alias of `--max-threads`, resolved by one function for every command, which says which it used |

They were declared on `depots` alone, so the two routes that do the most
downloading could not reach either flag, and `batch` declared `--cellid` and
`--lancache` and **silently dropped all eleven of its DepotDownloader flags**.
`download_depot` had no `extra` parameter at all, which is the deeper half: there
was no route from a flag to argv for `luatools` or `get`. `--cellid` also had no
validation, so a typo reached the subprocess as `-cellid abc`.

**Measure before believing.** One measured 53.36 GiB fetch on a fast line ran at
**320–425 Mbps**, which is most of what the connection can carry — the entire
remaining headroom is about 2x, and `-cellid` only helps if a nearer edge exists.

## `zaku scan` — what does this game need?

```
zaku scan "<game dir>"            # human
zaku scan "<game dir>" --json     # the same, machine-readable
```

Read-only, and the counterpart to `fix`. `prep.py` could always do this, but only
as a script with its own argument parsing and its own exit codes; this puts it on
the same footing as every other command and adds the one thing that is new — a
command line that would do the work:

```
.. C:\Games\DRAMAtical Murder: 1 executable(s), 0 unreadable -- an api emulator
..   DMMd_en_Steam.exe (x86); imports steam_api.dll
..   would replace steam_api DLL(s) with gbe_fork from ...\vendor\gbe_fork
..   would write steam_settings/ and steam_interfaces.txt
..
..   zaku fix "C:\Games\DRAMAtical Murder" --api-emulator
```

Exit codes match the rest of the CLI: `0` nothing needed, `1` something needed,
`2` something could not be read.

**A game needing something this tool cannot deploy gets no suggested command**,
because printing a `zaku fix` invocation that would refuse is an instruction that
cannot be followed. The `would_do` lines and the verdict are still reported, so
the answer is complete even when the remedy is not available.

`scan` and `fix` read the same `plan_for` / `suggested_command` helpers, so the
command `scan` prints cannot describe a different job from the one `fix` runs.

## `zaku fix` — answering the Steamworks API

```
zaku fix "<game dir>" --dry-run        # say what would happen
zaku fix "<game dir>"                  # do it: both engines, by default
zaku fix "<game dir>" --no-emulator    # ...except the emulator
zaku fix "<game dir>" --no-steamless   # ...except the unpack
zaku fix "<game dir>" --restore        # undo it, exactly
```

`prep` says what a game needs; `fix` acts on it. They are separate commands
because `prep` never writes anything, which is what makes it safe to point at a
game you care about — and because a command that reports *and* patches gives you
no way to see the report before the patch.

**Both engines deploy by default**, and the flags are exclusions:
`--no-emulator` and `--no-steamless` turn one half off. `--api-emulator` and
`--steamless` survive as accepted aliases, because they used to say "do this" and
an old command line must not silently become "do not do this".

What stopped this being the default was a false *negative*, not a cost. A Mono
game using Steamworks.NET imports no Steam API at all -- the import lives in the
assembly's P/Invoke table -- and was told *"If this game still will not start,
the problem is not a Steamworks API or SteamStub."* That sentence was false, the
game was on this machine, and it was printed with a straight face. There is no
way to detect every way a game reaches Steamworks, so there is no point asking;
the deployment is inert until something loads it.

### What gets deployed

The gbe_fork `steam_api.dll` for the bitness the game ships, a `steam_settings/`
directory seeded from the vendored template, and `steam_interfaces.txt`
regenerated from the game's **own** original DLL — before it is replaced, since
scanning the copy about to be overwritten would describe gbe_fork's interfaces
rather than the game's. The original is kept as `steam_api.dll.zaku.bak`.

Both binaries are vendored under `vendor/` (47.7 MiB) rather than downloaded at
run time. A crack has to work when the network does not and when the upstream
release moves; a tool that silently downloads a different binary on a different
day is one whose behaviour nobody can reproduce. Override with `--gbe-dir` or
`$ZAKU_GBE_DIR`. An override pointing nowhere is reported as missing rather than
falling back to the vendored copy, because building the crack from a different
engine than the one you asked for is not a thing that should happen quietly.

### `steam_interfaces.txt`, and why nine entries where twenty-three were needed

gbe_fork serves an interface only if it is told the interface exists. Ask it for
one it has no line for and the call fails — `SteamUserStats.GetAchievement
failed` in the game's own log, which is how this was found. The file that fixes
it is read out of **the game's own original DLL**, before it is replaced, since
scanning the copy about to be overwritten would describe gbe_fork's interfaces
rather than the game's. On a second run the file is read from
`steam_api.dll.zaku.bak`, which is Valve's and untouched: a second pass that
scanned the deployed copy wrote **212** entries where the game declares
**23**.

Valve's DLLs do not contain the CamelCase names (`SteamUserStats`,
`SteamRemoteStorage`). They contain the **ALL-CAPS macros** — the same code, a
different spelling:

```
STEAMUSERSTATS_INTERFACE_VERSION011
STEAMREMOTESTORAGE_INTERFACE_VERSION014
```

Matching the wrong spelling finds nothing and writes a file holding nothing,
which is worse than no file: gbe_fork reads it, serves no interface at all, and
does not fall back to its compiled-in table once the file is there.

**The list written is the union of two sources**, and that is an invariant
rather than a preference:

| source | entries |
|---|---|
| what the game's own DLL names | 23 |
| the vendored `steam_settings/steam_interfaces.txt` | every version gbe_fork can serve |
| **written** | **the union, never the narrower of the two** |

A union can only widen, and every entry in the template is a version the emulator
genuinely serves, so the cost of over-writing is nil and the cost of
under-writing is a game that launches and then fails at the first call it makes.
The defect this replaced was a **9-entry table written where 23 were correct** —
strictly worse than not writing the file at all, and nothing in the suite could
see it.

**The age gate, and why it fails open.** gbe_fork's own compiled-in table
serves a current `steam_api.dll` perfectly, so writing the file for a modern
title tells the emulator something narrower than it would have chosen for
itself. The boundary is May 2016, and it is decided by the **Authenticode
signing time** in the original DLL — Higurashi's is Valve-signed and expired
**2015-11-23**, which is exactly the case the file exists for. `authtime.py`
reads it from PE data directory 4 with a minimal DER walk.

**Anything unreadable writes the file anyway.** No certificate table, an
unparseable signature, a DER walk that gives up — all three write the union.
The one direction a gate may not fail in is "less", because less is a crash at
run time and more is a line the emulator already knew.

`zaku verify` (and `goldberg.verify`, which `zaku fix` and `zaku autopatch` both
call) checks the result rather than the effort: every replaced DLL's directory
holds a `steam_settings/` carrying the app id, an interface file that is
present is not blank, and no `EMU_MISSING_INTERFACE.txt` sits beside any
replaced DLL. **That last one is the emulator's own verdict** — the file it
writes when it cannot bind an interface the game asked for, and the only signal
in this whole area that nobody here generates.

### Two deployments, and never both

The deployment above works by **replacing** a `steam_api` DLL, which is the
problem for every title that ships none: a Mono/Unity game using Steamworks.NET,
and any game whose SteamStub resolves the API at runtime. For those there is a
second one, deployed beside the executable:

| | file | |
|---|---|---|
| proxy | `winmm.dll` or `version.dll` | the combined coldloader proxy, under whichever of the two the executable imports |
| | `coldloader.dll` | ours, from `loader/coldloader.c`, which the proxy `LoadLibrary`s and calls nothing in |
| | `steamclient[64].dll` | the emulated client, which our loader loads |

**A `steam_api` DLL in the tree is the swap, and none is the proxy.** Never both:
two emulators in one process would both answer the same calls, and the loser is
whichever loaded second.

Beside the **executable**, not the game root. A DLL is found through the
importing module's own directory, so a proxy in the wrong directory is one that
is never loaded, and it fails silently -- the proxy logs nothing and the game runs
unpatched. A file already at that name is backed up and replaced rather than
overwritten; `version.dll` in particular is something games and launchers really
do ship. Both deployments write `steam_settings/` through one shared
`_seed_settings`, because a second copy of that allowlist would be a second copy
of the `1337` decision.

The proxy deployment **refuses** rather than deploys when the proxy would not
forward a function the game imports. That is a `GetProcAddress` failure at load
time: the process does not start, and the error names nothing useful.

**Proven on a real title.** `BGI.exe` (app 658620, SteamStub 3.1, no
`steam_api` DLL anywhere) staged to a copy, unpacked, given the proxy, launched:

```
coldloader.dll running as pid 21060
SteamAppId=658620 read from ...\steam_settings\steam_appid.txt
loaded steamclient.dll -- done
```

and restoring left 2053 files, none added, none removed, none changed, with
`BGI.exe` SHA-256 identical. That run also found that the registry values upstream
coldloader writes are **not** load-bearing here: nothing wrote one, the client
loaded and the game stayed up.

### The template is not copied wholesale

`vendor/gbe_fork/steam_settings/` is gbe_fork's **example** directory, not a
neutral starting point, and seeding it wholesale produces a crack that looks
right and behaves wrongly. What is actually in there:

| file | contents |
|---|---|
| `steam_appid.txt` | `1337` — a placeholder app id |
| `achievements.json` | 69 KB belonging to *The Dishwasher* |
| `configs.app.ini` | `[app::dlcs]` `1234=DLCNAME`; `[app::paths]` `556760=../DLCRoot0`; `publisher_name/some_game` cloud saves |
| `depots.txt`, `installed_app_ids.txt` | Steam's shared depots; a readme |

So `goldberg.py` seeds an explicit allowlist — `configs.main.ini` and the
`controller`/`sounds`/`fonts` asset directories, which are the only entries with
no app-specific content — and writes `configs.app.ini` itself. A wrong
`steam_appid.txt` under `steam_settings/` outranks the one at the game root, so
copying the template's would make the game report itself as app 1337 while every
other sign said the crack was fine.

### The engines prove themselves, and are told apart from a missing file

Both binaries are vendored under `vendor/` (47.7 MiB) rather than downloaded at
run time. A crack has to work when the network does not and when the upstream
release moves; a tool that silently downloads a different binary on a different
day is one whose behaviour nobody can reproduce. Override with `--gbe-dir` or
`$ZAKU_GBE_DIR` (and `--engine-dir` / `$ZAKU_STEAMLESS_DIR` for Steamless). An
override pointing nowhere is reported as missing rather than falling back to the
vendored copy, because building the crack from a different engine than the one
asked for should not happen quietly.

**Presence is not readiness, so readiness is measured.** `Steamless.CLI.exe` is a
.NET Framework 4.5.2 executable: on a host without the runtime it is a file that
exists and cannot start. So `engines.steamless_ready` runs it with `--help` and
looks for its banner — **the banner, not the exit code**, because `--help` exits
1 on success and 1 on failure, which is exactly the exit code that cannot be read
as an answer.

`engines.gbe_ready` goes further and asks the DLLs to *prove* they export
`SteamAPI_Init`, rather than merely to be there. A DLL of the right name and the
wrong content is the failure a size or existence check cannot see, and it is the
whole of what the applier depends on.

That needed `prep.PeFile.exports()`, which answers a question that had been settled
by hand — and got wrong. The export directory has ten fields before the name
array; skipping eight parses without raising and returns nothing at all. It is now
a method with the layout spelled out, and:

- it reads the **export table**, not the bytes — a `SteamAPI_Init` string sitting
  in a resource or a debug string is not an answer to "is this exported";
- it returns `[]` for a malformed directory rather than raising, because the
  caller reads that as "does not export `SteamAPI_Init`" and refuses the DLL — the
  same conclusion as a traceback, delivered as a sentence;
- it settles the compatibility question directly: **all 8 functions DRAMAtical
  Murder's executable imports from `steam_api.dll` are exported by both vendored
  gbe_fork builds**, 1,265 names each. (Two names gbe_fork lacks —
  `ShowAnalogActionOrigins`, `ShowDigitalActionOrigins` — are never reached,
  because the game resolves every interface through `SteamInternal_CreateInterface`
  at runtime and never imports them.)

### The coldloader proxy is one binary with two names

`vendor/coldloader_proxy/{x86,x64}/coldloader-proxy.dll` is the third vendored
engine, and its shape is the first thing worth knowing about it. **It is not one
DLL per proxied name.** It is a single combined binary exporting the whole of
both `winmm` and `version` — 198 names, being 180 winmm exports, 17 version
exports, and its own `DllMain` — and it is deployed under whichever of those two
names the target actually imports. It is stored as `coldloader-proxy.dll` rather
than as `winmm.dll` precisely so that a readiness check cannot mistake a name it
happens to be deployed under for the engine itself.

It answers for a game that ships **no `steam_api` DLL at all**, which is the case
`gbe_fork` cannot: gbe_fork works by *replacing* an existing Steamworks DLL, so
with no such DLL in the tree it has nothing to swap and `zaku fix` now says so
and writes nothing. The proxy is loaded through an ordinary system DLL the game
already imports, so it does not need one.

**The 32-bit build is genuinely incomplete, and this is measured rather than
assumed.** `engines.proxy_gaps(arch="x86")` returns the functions
`SysWOW64/winmm.dll` exports that the proxy does not, and the answer is twelve:
`NotifyCallbackData`, `WOW32DriverCallback`, `WOW32ResolveMultiMediaHandle`, and
the nine `*32Message` thunks (`aux32`, `joy32`, `mci32`, `mid32`, `mod32`,
`mxd32`, `tid32`, `wid32`, `wod32`). These are the WOW32 32-to-64 entry points —
called by the 64-bit layer, never by an application. `x64` has no gaps at all.
Coverage for any *given* game is per-title and is measured with
`prep.PeFile.import_functions()`, because a name the proxy does not export is a
load-time `GetProcAddress` failure rather than a warning.

`engines.proxy_ready()` reports whether the pair is present, readable, the right
architecture, exporting something from each of the two DLLs it answers for, **and
forwarding everything the local `System32` copy of those DLLs exports.**
Override the location with `$ZAKU_PROXY_DIR`. There is no `--proxy-dir` flag:
the engine does deploy — `fix.py` takes this path whenever the tree holds no
`steam_api` DLL — so the flag is a gap to fill rather than an option that would
have nothing to select.

#### Which name a proxy is deployed under

The deployment name is not a choice made at deploy time. A proxy is loaded
through a system DLL the game *already imports*, so the name is a fact about the
executable and has to be read from the import table:

```python
prep.proxy_target(exe)     # "winmm.dll" | "version.dll", or raises PeError
prep.PROXY_NAMES           # ("winmm.dll", "version.dll"), in preference order
```

`winmm.dll` is preferred, and the reason is evidence: `BGI.exe` — the acceptance
title for this path — imports `winmm.dll` and not `version.dll`. A title
importing **both** is fine either way, since the proxy is loaded through one of
them and the other resolves to the real System32 DLL exactly as before. What
follows the choice is the coverage obligation: `proxy_unforwarded` has to hold
for the chosen name, and only for that name.

It **raises** rather than returning nothing, and the refusal names both
candidates and what the executable actually imports — `imports neither winmm.dll
nor version.dll … this executable imports user32.dll, kernel32.dll` — because
"no target" is not actionable and an empty string reads as "no proxy needed",
which is the one answer certainly wrong here.

**`BGI.exe`'s name is readable while it is still SteamStub-packed.** This
repository's history contains a conclusion that a packed binary hides its
imports, which is why `prep` was believed unable to say anything about a packed
title before the unpack. It hides its *strings* — that is what the bind section
is for — and the import table reads fine. So the proxy name is knowable before
the unpack rather than after it, and that is now a check.

**Known limit: delay-load imports are not read.** `imports()` walks the ordinary
import directory only, so a game that delay-loads `winmm.dll` is reported as
importing neither and refused. That is the conservative direction — a delay-load
title is refused rather than half-patched — and it is written down because it is
the kind of limit that otherwise gets rediscovered by a game.

`proxy_target` has two callers: `fix._proxy_name`, which both the decision and
the dry-run plan consult so a plan cannot describe a run that does something
else, and `goldberg._apply_proxy`, per executable. **The choice between swapping
a Steamworks DLL and proxying lives in `fix.py`, not in the detector** — a `zaku
scan` line reading "needs the proxy" would be wrong for every title that has a
`steam_api` DLL to swap, and `scan` still does not say it.


The twelve gaps above are *fine*, and a check that refused them would be wrong.
So something has to say which gaps are allowed, and the obvious answer — a
hardcoded set of WOW32 thunk names — is the wrong one twice over. It pins today's
Windows build, and it keeps passing if a proxy build loses `mciSendString` while
still lacking all twelve.

The rule is one sentence, and nothing else decides a deploy:

> **The proxy must forward every export of `System32\<dll>`, for both
> architectures.**

Stated against the 64-bit DLL rather than the arch's own view because that is the
set a game can actually *use*. The 32-bit view of `winmm.dll` exports 192 names
to System32's 180, and the extra twelve are WOW64 thunk entry points — in
SysWOW64, absent from System32 — which the 64-bit layer calls and applications
never do. So a thunk appearing after a Windows update is still allowed, and an
application export appearing in System32 is refused.

| | |
|---|---|
| `engines.proxy_gaps(arch)` | the raw measurement, every gap including thunks. `x86` → twelve, `x64` → none |
| `engines.proxy_unforwarded(arch)` | the gaps that are not thunks. `[]` on both arches today |
| `engines.proxy_unmeasurable(arch)` | why coverage could not be measured at all — separate, because an empty list is exactly what a broken measurement also returns |

`proxy_ready()` refuses on either, naming what is missing. Two details worth
knowing:

- **A non-Windows host is refused**, with that as the reason. Coverage *is* this
  check, and it is measured against `System32` and `SysWOW64`; a host that has
  neither cannot answer it, and "cannot answer" is not "ready" — the same rule as
  Steamless, for the same reason.
- **Export reads are cached** on path + mtime + size. Coverage reads four System32
  PEs and readiness is consulted once per title, so a `--all-under` sweep would
  otherwise pay for the same two DLLs once per game. The key carries mtime and
  size because Windows replaces those DLLs in place, which is the only case where
  a stale cache matters — and it is the case the rule exists to catch.

### Our coldloader is the one engine whose source is here

`vendor/loader/{x86,x64}/coldloader.dll` is built from `loader/coldloader.c` by
`loader/build.py`. Every other binary under `vendor/` is somebody else's code;
this one can be read, changed and rebuilt here:

```bash
python loader/build.py            # both architectures
python loader/build.py --arch x64
python loader/build.py --check    # build nothing; report what is vendored
```

The build is deterministic (`/Brepro`), so rebuilding twice gives identical bytes
and a difference from the vendored copy means the source or the toolchain
changed — which is the only reason anybody would run it. Without that flag the PE
header carries the link time and two builds of one source differ byte-for-byte,
which makes "rebuild it and compare" a comparison of behaviour only.

**Its file name is not ours to choose.** The proxy's source hardcodes
`const DLLS: [&str; 1] = ["coldloader.dll"]` and joins it against its own
directory. A loader called anything else is never loaded, and the failure is
silent — the proxy logs "Failed to load library" nowhere, carries on forwarding
winmm, and the game starts behaving as unpatched. `loader_ready` refuses a
directory holding anything but that name.

**The contract is `DllMain`, and nothing else.** The proxy `LoadLibrary`s it and
calls no export — it imports `GetProcAddress`, but no string in either binary
names an entry point. So the entire interface is what the DLL does on attach:
set `SteamAppId` from the `steam_appid.txt` beside it, then load the
architecture-correct `steamclient[64].dll`, and write what happened to
`steam_settings/zaku-loader.log`. That log is what the acceptance test reads,
since gbe_fork here logs nothing of its own.

**It imports `kernel32` and nothing else.** It is loaded into somebody's game on
a machine we do not control, where a missing `vcruntime140.dll` is a game that
will not start for a reason that has nothing to do with the crack. `build.py`
links the CRT statically (`/MT`) and `zaku_check` reads the built DLL's import
table, so the promise is measured rather than intended. It is 85 KB and 103 KB,
nearly all of that the static CRT.

Three things it deliberately does **not** do:

- **No registry writes.** Upstream sets two HKCU values under
  `Software\Valve\Steam\ActiveProcess\<pid>`. Whether those are load-bearing is a
  measurement this repository has not taken, and zaku's journal restores registry
  state without a watchdog. (This machine's Windows SDK has no `advapi32.h` at
  all, which is what made the choice concrete rather than theoretical: keeping
  them would have meant hand-declaring Win32 prototypes in a DLL injected into
  somebody's game, which is not a trade worth making for an unmeasured feature.)
- **No watchdog process.** Upstream spawns a hidden `rundll32` to undo its
  registry writes when the game exits, because `DLL_PROCESS_DETACH` never fires
  on a hard kill. A process whose only job is undoing writes that are not being
  made is a process doing nothing.
- **No `TerminateProcess` on failure.** If the client will not load, the game is
  unpatched rather than broken, and the log says which.

`DllMain` starts one thread and returns immediately: `LoadLibrary` from inside
`DllMain` runs under the loader lock and is the documented way to deadlock a
process.

### Requirements for the engines

| engine | needs |
|---|---|
| gbe_fork | nothing; it is a DLL |
| coldloader-proxy | nothing; it is a DLL — but **Windows**, because readiness measures its forward coverage against the local `System32`/`SysWOW64` and refuses on a host that has neither. Needs a Windows loader path for the name it is deployed as, and our `coldloader.dll` beside it. **Deployed** by `goldberg.apply_proxy`; proven on `BGI.exe` (2053 files, restore identical) |
| coldloader (ours) | nothing at run time; it is a DLL built from source in this repository. Rebuilding it needs **MSVC** — the Visual Studio Build Tools with the C++ workload — and nothing else; `python loader/build.py` refuses with that message rather than falling back to a prebuilt binary |
| Steamless | **.NET Framework ≥ 4.5.2** (ships by default on Windows 10/11), and **Windows** — the CLI is a Windows PE, and on other hosts the tool says so rather than failing as an opaque exec error |

### Restore undoes what apply did, and nothing else

`apply` writes `steam_settings/.zaku-journal.json` listing every file it created
and every file it replaced. `restore` replays that and deletes the rest.

A restore that guesses — scanning for `*.bak`, deleting `steam_appid.txt`
because that is a thing a crack writes — is wrong here immediately: **depot
`1481081` ships its own `steam_appid.txt`**, so deleting it as collateral leaves
the game one file short of the state the manifest describes. Verified round-trip
on a manifest-verified copy of DRAMAtical Murder: after `fix` then `--restore`,
all 16 depot files SHA-1 match the manifest with nothing extra left behind.

### Two import families, and one of them is detection-only

`steam_api.dll` and `steamclient.dll` are both "something has to answer this", and
they were previously one bucket. They are not the same problem:

| imports | verdict | fix |
|---|---|---|
| `steam_api.dll` / `steam_api64.dll` | `an api emulator` | swap the DLL - `zaku fix --api-emulator` |
| `steamclient.dll` / `steamclient64.dll` | `a steamclient emulator` | client DLL **plus** a loader |
| both | `an api emulator and a steamclient emulator` | both |
| neither | `nothing` | - |

Merging them cost more than a tidier table. `needs_nothing` did not look at
`steamclient` at all, so a game that links it was reported as **"nothing needed"**
- a wrong answer, with an exit code, about a game that will not start. That is the
one thing this module exists to avoid saying. `zaku fix` now blocks on it by name
rather than doing the half it can and reporting success.

#### An import is one of four ways in, and it was the only one checked

The table above reads **PE import tables**. A game reaches Steamworks four ways,
and only the first is an import table entry:

| | how | seen on |
|---|---|---|
| 1 | an import in the exe | DRAMAtical (`1481080`) |
| 2 | an import in a native plugin DLL | - |
| 3 | a **managed P/Invoke** - the target is in the assembly's P/Invoke table, which is not a PE import table | Dressmaker (`4019220`), Steamworks.NET |
| 4 | `LoadLibrary` + `GetProcAddress` by name | - |

App 4019220 is case 3, and it was reported **"nothing needed"** with exit code 0.
`Dressmaker.exe` imports `GetProcAddress` and `LoadLibraryExW` and nothing
Steam-related, while the install ships Valve's own `steam_api64.dll` at
`Dressmaker_Data\Plugins\x86_64\` - 317,080 bytes, exactly the size its own
`Steamworks.NET.txt` records.

So `Scan` carries a second channel beside the imports:

| | `needs_api` | `api_by_name` |
|---|---|---|
| what it is | an executable that **imports** the DLL | a Steamworks DLL **in the tree** with no import behind it |
| strength | proof | evidence, and named as such |
| verdict | `an api emulator` | `an api emulator, loaded by name` |

The wording is the point. A report that cannot tell proof from evidence is a
report that cannot be argued with, and the per-executable line now says **"imports
no Steam API"** instead of "nothing needed" - because "nothing needed" is a claim
about the *game*, and it is false.

**Why presence is read at all**, given it can be wrong: the false positive is an
inert emulator that never loads and that `--restore` removes. The false negative
was a game reported as clean that cannot start. That asymmetry is the whole
argument.

Two consequences worth knowing:

- **The structural walk lives in `prep.steam_dlls` now**, and `goldberg.api_dlls`
  calls it. They were separate copies, which is the arrangement where each grows
  a case the other does not - and the copy that stops finding things is the one
  the operator believes.
- **Our own `steam_settings/` is not evidence.** Without that, a patched game
  re-scans as still needing patching. Only the two exact names
  (`steam_api.dll`, `steam_api64.dll`) are collected, never a `steam_api*.dll`
  glob: a swap is a write into a game directory.

Finding this needed a real title. Nothing about it is visible from a fixture
written to agree with the reader.

**A `steamclient` title is served by the proxy, not by gbe_fork's own loader.**
`vendor/gbe_fork/` ships `steamclient.dll`, `steamclient64.dll`,
`steamclient_loader_x86.exe` and `steamclient_extra_*.dll`. The two client DLLs
**are** used: `goldberg._apply_proxy` deploys `steamclient[64].dll` beside our
`coldloader.dll`, and the loader is what brings that client into the process.
`steamclient_loader_x86.exe` and the `extra_*` DLLs are not used at all — the
proxy replaces that route rather than calling it.

So the two shapes read:

| tree | what runs |
|---|---|
| no `steam_api` DLL, imports `winmm` or `version` | proxy as that name + our `coldloader.dll` + emulated `steamclient[64].dll` |
| imports `steam_api` **and** `steamclient` | the swap only, and `fix._unmet` says so: two emulators in one process would both answer the same calls |

That second case is the only one still half-served, and it is named rather than
quietly patched. The category is rare — 0 of the 41 executables in a real game
library import it. Detection being wrong about such a game — `nothing needed`,
exit 0 — was the actual harm, and that is fixed; this is about the deployment
that follows it.

### Download and patch in one queue

```
zaku batch games.txt --fix --api-emulator
zaku batch games.txt --fix --steamless
zaku batch games.txt --fix --api-emulator --game-fixes
```

`--fix` is **off by default**, so `zaku batch` does exactly what it did before.
With it, each job patches the game it just downloaded, in place, and one list of
app ids goes in and playable games come out.

`--game-fixes` is a third, independent flag — see
[`zaku fixes` and `zaku fixapply`](#zaku-fixes-and-zaku-fixapply--per-game-fixes-from-luatools).
It looks up the title's published fixes **before the depots** and applies them
**after the patch**, and its counters are counted separately from the download's
and the patch's, for the same reason they are: a game downloaded, patched and
then fixed is a third state, and folding it into either of the other two makes
both wrong.

The hook already existed: `_work_depots` records the destination at
`job.payload["dest"]` (batch.py), so the patch chains onto whatever the download
half decided, which is the same directory `appinfo.destination` chose.

**The two halves of a job are counted separately, because they can genuinely
differ.** A download that succeeded and a patch that failed is a real and common
outcome, and one field cannot hold it honestly — mark the job failed and the
operator thinks the download is gone; mark it done and they think the game works.
So `state` stays the download's answer and `fix_state` is the patch's:

```
3 ok, 0 failed, 0 stopped, 3 total
1 patched, 1 not patched, of 3 total
         2  a steamclient emulator  needs an emulated steamclient
```

Note the total is 3 and the two halves do not sum to it: a game never patched
because it needed nothing is outside the count, not a failure.

**A patch failure can never cost you the download.** The patch runs after the
download has finished, never before and never instead of it. A patch that fails
*or raises* is recorded on the job and the line still reads as a successful
download with "; patching did not finish" after it. A failed download is never
patched at all — there is nothing at `dest` — and that is pinned by a check that
counts the calls.

The engine check is **not** skipped here, unlike `fix.game`'s quiet mode: a queue
that had silently patched nothing for fifty apps because `vendor/` was missing is
the worst possible outcome, and saying it fifty times is the cheapest way to
notice.

What it inherits is the 401 wall — a title you do not own fails at the download
and never reaches the patch. That is now reported **per job** instead of failing
the run, which is an improvement.

### Several games at once

```
zaku fix "C:\Games\A" "C:\Games\B" --api-emulator
zaku fix --list games.txt --api-emulator          # one directory per line, or -
zaku fix --all-under "C:\Games" --api-emulator     # every game in a library
zaku scan --all-under "C:\Games"                  # read-only, same three forms
```

Concurrency is the queue downloads already use. `jobs.JobManager` is a thread pool
and `batch.Display` renders a live table from any `Job` — **neither mentions an app
id anywhere**, so both transfer as they are rather than being rebuilt for the patch
half. Default `--max-running 2`, matching downloads; Steamless is heavier than a
download (a .NET process per executable), so the knob is a ceiling on something
expensive rather than a free setting.

Two threads on two different game directories share nothing: the engines are
read-only and each game writes only inside itself. That is only true because of
the guards below, which is why they exist rather than being left to chance.

**`gamedirs` refuses the two shapes that corrupt a game.** Both are dropped
*loudly*, because a silently skipped entry is a job you believe ran:

| input | outcome |
|---|---|
| the same directory twice, in any spelling | one job |
| `C:\Games` **and** `C:\Games\SomeGame` | the outer one, the inner dropped |
| a path that is not a directory | dropped, named in the notes |

`--all-under` treats a directory as a game root only if it holds a `.exe`
**directly**, and the walk does not descend into a directory it has already
claimed — so a game shipping another inside its own folder is one game, not two,
and a library costs one directory read per game rather than a tree scan each.

That test finds every directory holding an executable, which is **not the same as
finding every game**: over a real library of 41 executables it reports 12
directories, 11 of them vcredist and redistributable folders. They all come back
`nothing needed` and `fix` is a no-op on them, so this is harmless — but it is
worth knowing that the count is "directories with a binary in them", not "games",
and no attempt is made to guess which of those is a real install. A wrong guess
that skips a genuine game would be worse than one extra folder in the list.

Case folding and `normpath` are what make `GameA`, `gamea` and `GameA\.` one
directory. The containment test was written backwards once — asking whether the
*parent* started with the child — and matched nothing at all, silently, which is
why it is pinned by a check from both directions.

Restoring a list is allowed but warns first: the journal decides what is undone,
so a wrong entry there is unrecoverable in a way a wrong entry on apply is not.

### A patched game still looks unpatched

Detection answers *"what does this game import"*, never *"what has been done to
it"*. A patched game still imports `steam_api.dll` — the DLL was replaced, not the
import table — so re-scanning an already-patched game gives the same verdict as a
fresh one. The journal is the only record of the difference, so `scan` reports it:

```
.. C:\Games\DRAMAtical Murder: 1 executable(s), 0 unreadable -- an api emulator
..   already patched by this tool (journal: ...\.zaku-fix.json); `zaku fix --restore` undoes it
```

Without that line a queue over a library would keep claiming to fix games it has
already fixed.

### The shape a UI drives

`fix` exists as a function with an `Options` and an `Outcome` for one reason: a
future UI has to be able to call it, and a function buried in a `cmd_*` cannot be
called by anything except argparse. It deliberately mirrors `fetch.py`, which is
already the download side's version of the same contract:

| download | patch |
|---|---|
| `fetch.Options` / `fetch.Outcome` | `fix.Options` / `fix.Outcome` |
| `fetch.run_one(appid, options)` | `fix.game(dir, options)` |
| `fetch.run(appids, options)` | `fix.many(dirs, options)` |
| `fetch.summarise(outcomes)` | `fix.summarise(outcomes)` |

`cmd_fix` builds an `Options` and prints an `Outcome`, and contains no logic of
its own. So `zaku fix <dir> --json` is a real machine-readable outcome, which is
the shape a UI wants:

```json
{
  "game": "C:\\Games\\DRAMAtical Murder",
  "state": "patched",
  "ok": true,
  "detected": "an api emulator",
  "unpacked": [],
  "emulated": ["steam_api.dll"],
  "journal": "C:\\Games\\DRAMAtical Murder\\.zaku-fix.json",
  "appid": 1481080,
  "detail": "emulated steam_api.dll",
  "reason": ""
}
```

`state` separates `patched` from `nothing`, so a caller can tell "I fixed it" from
"it was already fine" without parsing prose. `detail` and `reason` are separate
fields for the same reason `fetch.Outcome` has them separate: one is what was
*done*, the other why it *stopped*.

**A directory with no readable executable is a failure, not a success.** It is
not a game directory, and in a queue that is nearly always a mistyped path — so it
is reported as a failure rather than quietly skipped, since a success there hides
a bad entry in the list.

### SteamStub unpacking

A SteamStub-packed executable is Valve's DRM wrapper around the game binary
itself: a `.bind` section runs before the entry point, verifies ownership through
the live Steam client, and decrypts `.text` on the way in. Such a game will not
start without Steam running.

```
zaku fix "<game dir>" --steamless
```

`--steamless` is a separate flag from `--api-emulator` because the two fix
different things and a game may need either, both, or neither.

**Unpacking runs first, then the game is re-detected.** That order is the point.
A SteamStub binary resolves everything at runtime and hides its imports, so
static detection *cannot* say what the game will turn out to need — the answer
only exists once the packing is gone. `zaku fix` therefore asks again afterwards
and applies gbe_fork only if the unpacked binary actually imports `steam_api`.
For `BGI.exe` (658620) it does not, and the unpack is the entire fix; that is
determined by the re-scan, not assumed.

**Success is not "a file appeared."** Steamless has two exit codes and every
plugin wraps its work in a catch-and-return-false, so "no plugin matched" and
"a plugin matched and then threw" are indistinguishable from the exit code and
nearly from the console text. `steamless_unpack` therefore gates on its own
detection, and then requires `prep` — which decodes the SteamStub header rather
than pattern-matching it — to agree that the packing is **gone** from the
unpacked binary. If it does not, the game is left exactly as it was.

Verified on a staged copy of 658620: `BGI.exe` SteamStub 3.1 → clean, no
`.bind`, no `steam_api` import, and after `--restore` the directory is
byte-identical to the untouched original.

#### The output filename is `{filename}.unpacked.exe`

`BGI.exe` unpacks to `BGI.exe.unpacked.exe` — the whole filename, extension
included. The natural spelling, `{stem}.unpacked.exe`, never appears. This is
worth stating because getting it wrong is *invisible*: the unpack succeeds, the
expected file is not there, and the caller concludes Steamless failed. The tool
this was ported from guesses the stem, so its unpack step reports failure for
every title regardless of what Steamless actually did.

A stale `.unpacked.exe` from an interrupted run is deleted before invoking
Steamless, so "did Steamless write a file" means something.

**There is a second method, and it is not a second setting.** `zaku fix --drm
steamstub` deploys a proxy `winmm.dll` beside the main executable and leaves
every executable **byte-identical**, so `--restore` is a delete rather than a
put-back. Everything above about Steamless still applies to the default; see
`--drm steamstub` under `zaku autopatch` below for the one that does not.

### The journal

`zaku fix` writes `<game>/.zaku-fix.json` recording every file it created and
every file it replaced, paired with the name of that file's backup. `zaku fix
<dir> --restore` replays it.

It lives at the game root, not inside `steam_settings/`, because unpacking a
SteamStub happens before any `steam_settings/` exists and a SteamStub-only game
may never have one — a journal that cannot be written on the first of the two
operations is a journal for one of them.

## `zaku autopatch` - the small one

```
zaku autopatch "<game dir>" [<dir> ...] [--appid N] [--force-interfaces]
                            [--restore] [--force] [--max-running N]
                            [--dry-run] [--quiet] [--json]
                            [--patcher zaku|zakuro-tool] [--zakuro-dir DIR]
                            [--backend rune] [--rune-profile ...] [--rune-drm ...]
```

`zaku fix` is the careful one: it detects, it negotiates with whatever else has
touched the folder, it unpacks SteamStub, it can restore, and it reports in
**seventeen fields** because a queue and a UI both read them. All of that is
earned — every branch in it exists because something was measured.

`zaku autopatch` is the other one, and it is what an operator reaches for when
they have a folder in front of them and want the emulator in it:

```
detect (as a reporter, never as a gate)
  -> settle the app id, and the DLC list, from the folder and the store
  -> ask every executable here whether it is SteamStub-packed, and unpack the
     ones that are
  -> swap every steam_api*.dll, keeping the original
  -> write steam_settings/ beside each one, carrying the app id
  -> write steam_interfaces.txt where the DLL's age calls for it
  -> ask whether the result is whole
  -> report
```

**SteamStub is removed here too, and it used not to be.** `autopatch` skipped it,
on the reasoning that it "has no opinion about whether a game is packed" — which
is true, and the wrong reason to decline on, because a packed game then came back
reported as `patched` and did not start. Now every readable executable is asked,
and `steamless_unpack` decides by reading the PE header: an unpacked file declines
without a subprocess, so the question costs nothing on the common case. That is
`RUNEAutoCracker`'s policy — it runs Steamless over every `.exe` it finds — and
this is the cheaper spelling of it. `--dry-run` asks nothing, because a rehearsal
that rewrites the game is not a rehearsal.

**The app id is found, not asked for.** `--appid` still wins and is never
second-guessed, but a folder that declares none is identified anyway, in trust
order: `steam_appid.txt` at the root, then under `steam_settings/`, then that
folder's `appinfo.vdf`, then an `appid =` line in a `configs.app.ini` an earlier
patch wrote, then our own `.zaku/build.json`, then the Steam library manifest,
and last **the folder's own name asked of the store** — the same last resort
`RUNEAutoCracker` takes, and the only source left for a game nobody installed
through Steam. It is last because it is the weakest: `SIGNALIS` resolves to
`1262350`, while `Higurashi 04 - Himatsubushi` resolves to nothing and patches as
appid 0, saying so. A renamed folder is a miss, not a wrong answer.
**Every source it used is printed**, which is the difference between
"we knew" and "we guessed":

```
app id 472870, from the build record this tool wrote
```

The library lookup matches the manifest whose `installdir` is *this* folder. A
library holds one manifest per installed game, so taking whichever parsed first
reports the wrong app — and a wrong id is worse than no id, because everything
downstream of it is then confidently about a different game. A library holding
exactly one game is the only case where a loose match is allowed. With no id at
all the run still patches and says so, because the id affects achievements, cloud
and DLC, not whether the emulator loads.

**`[app::dlcs]` is generated, which it never was.** Every patched game used to get
a `configs.app.ini` whose DLC section held `unlock_all = 0` and nothing else —
so the tool reported to every game it touched that it had no downloadable
content, and the only route to fixing that was a text editor, per game. The list
now comes from the store:

```
app id 620, as asked for
1 DLC(s) for app 620: 323180
```

```
[app::dlcs]
unlock_all = 0
323180=Portal 2 Soundtrack
```

The row format is the emulator's own (`# format: ID=name`, from the template
`vendor/gbe_fork/steam_settings/configs.app.ini` ships), and a DLC whose name the
store will not supply is written with an empty name rather than dropped — a
missing row is what an operator reads as "this game has no DLC". **A store that is
down yields no DLC section and no failure**: the list is an enrichment, and
refusing to patch a game because a list of extra names could not be fetched would
make this less reliable by being cleverer.

`zaku fix` does the same two things, from the same two functions.

**The last step is the one that did not exist before it.** `apply` reports what
it did; this reports whether the result can work. Those are different questions
and only the second one has ever caught anything — see
`steam_interfaces.txt` above, where a 9-entry file was written over 23 correct
ones, every step reported success, and nothing anywhere noticed.

**A command beside `fix`, not a mode of it.** Its own subcommand, its own flags,
its own parser — because a flag set that can only ever disable most of what
`fix` does is a command wearing a disguise, and an operator who reaches for it
deserves to get the small one. `cmd_autopatch` holds **no pipeline logic** at
all: build the options, hand them to `autopatch.many`, print, return the count.

**What it will not do, each naming `zaku fix` in the refusal**, because a
command that cannot do something must say which command can:

| | |
|---|---|
| the proxy deployment | a game reaching Steamworks with no `steam_api` DLL to swap is `zaku fix`'s coldloader path |
| Steamless | `autopatch` has no opinion about whether a game is packed |
| restore | one-way by choice; `zaku autopatch <dir> --restore` exists, `zaku fix --restore` is the general one |
| another patcher's work | refused, because two emulators in one process means whichever loads second loses |

**A tree holding no `steam_api` DLL is refused, exits 1, and writes nothing.**
It names the deployment that fits and exits. What it does *not* do is write
`steam_settings/` into a tree with no DLL to read them and report `patched` —
that is app 2835570, recorded in this repository: `state: patched`,
`detail: nothing to do`, zero files written.

**Idempotency is structural, not a state machine.** Every step asks whether the
folder already satisfies it and skips itself, so a second run is a no-op
without a marker file or an "already patched" branch. A rehearsal is **not**
counted among the patched, for the reason above — it wrote nothing, so counting
it would be the same confident wrong answer.

**Detection is a reporter here and never a gate.** `prep.scan` is called, its
verdict printed, and used for nothing else. It has said "nothing needed" about a
game that could not start — `03ea88f` — and the reason it is safe to print and
unsafe to obey is that a Mono title using Steamworks.NET imports no Steam API
at all.

### `--to-zip`: a crack for a game you may not write to

```
zaku autopatch "<game dir>" --appid 410890 --to-zip "crack.zip"
```

`zaku crack` packages the patch of a folder that has **already been patched**,
so producing a crack always meant writing to the game first. This does not:
the Steamworks DLLs at any depth, the executables (detection reads them), the
game's own `steam_appid.txt` and any `steam_settings/` are copied to a scratch
directory, **the copy** is patched, **the copy** is zipped by `crackzip` from
the copy's journal, and the scratch directory is removed.

Four files on Higurashi rather than 1,009. Relative paths are preserved, so a
DLL's placement survives — and placement decides which copy of a Unity plugin's
`steam_api.dll` actually loads. Staging the whole tree would also stage the
answer to "is this folder already patched", which makes the question unaskable.

Measured: **1,009 files / 530,014,583 bytes before and after**, no
`steam_settings/`, no `.zaku.bak`, and a 79-entry zip that unzipped over the
same clean game launches and reports `Steamworks initialized. AppId: 410890`.

From [RUNEAutoCracker](https://github.com/Mush-iii/RUNEAutoCracker), which has
this mode and this tool did not.

**The self-updating emulator download is still deliberately not taken**, and the
reason has not changed: this tool vendors its payloads so a crack works when the
network does not and when upstream moves. The other two ideas — a `SHELL32.dll`
import rewrite for the `steamclient` profile, and a SteamStub patcher delivered
as a `winmm.dll` — used to be listed as unavailable because they ship in that
project's release archive and not in its repository. **They are vendored now**,
pinned by hash, and reachable: see `--backend rune` and `--drm steamstub` below.

### `--patcher zakuro-tool --backend rune`

```
zaku autopatch "<game dir>" --appid 472870 \
    --patcher zakuro-tool --backend rune [--rune-profile regular|steakclient|steamclient]
                           [--rune-drm steamless|steamstub] [--rune-mode crack|crackonly|both]
```

Deploys RUNE instead of gbe_fork, from the **vendored, hash-pinned** payload.
Three things about it are not obvious:

- **A RUNE flag without `--patcher zakuro-tool` is refused**, not ignored. Those
  flags belong to `zakuro-tool`'s command line; accepted and dropped they would
  report a RUNE patch and produce a gbe_fork one.
- **A drifted payload refuses, and nothing is fetched to fix it.** Delegating
  with a truncated payload would be repaired from the network by the tool on the
  other side, at the moment of use. `rune.ready()` runs first.
- **gbe_fork's three post-steps are skipped**, because they are gbe_fork's
  questions. The scrub deletes `steam_emu.ini`, which *is* RUNE's
  configuration; `apply` would replace RUNE's DLLs with gbe_fork's; `verify`
  reports a correct RUNE patch as broken because it has no `steam_settings/`.
  `verify_rune` asks RUNE's own question instead.

RUNE keeps originals under its own `.rne`, and replaces the extension rather
than appending to the name — both adopted into this tool's journal so
`zaku fix --restore` works on a RUNE patch.

Measured on Higurashi Ch.3 (app 472870): `AppId=472870`, `UserName=RUNE`,
reaches `TitleScreen`, 16 `GetAchievement failed` and no other errors, alive at
50 s, and the deployed DLL's sha256 matches the pinned payload.

### `zaku tools manifest` — is the vendored payload still what it was

```
zaku tools manifest [--json]
```

Reports every vendored file against its pinned sha256, over **no network at
all**, and exits 1 on drift. This is the inverse of an updater, which is the
point: RUNE's own manifest supplies both the URL and the expected hash from the
same origin, so its check proves a download was not *corrupted* rather than that
it is what the author published, and its self-updater then downloads an
executable and runs it.

All three drift directions are caught, and the third matters most: a file that
is **not** in the manifest. "Deploy whatever is in the folder" is how an
unvetted binary gets into a game, and a manifest that only checked what it
expected would never see it.

### `zaku fix --drm steamstub` — remove SteamStub without touching the game

```
zaku fix "<game dir>" [--drm steamless|steamstub] [--dry-run]
```

Two methods that are not two settings of one thing, because they leave different
things behind:

| | `steamless` (default) | `steamstub` |
|---|---|---|
| the executable | **rewritten** on disk | **byte-identical** |
| how | decrypts and replaces it | the stub loader already imports `winmm.dll`; the patcher is deployed under that name and patches in memory at load |
| `--restore` | a put-back from a backup | **a delete** |

It is a branch in `fix.py`, not a swapped call: iterating the per-executable
loop would deploy a proxy into the directory of every executable in a game,
including the redistributables Steam ships beside it, in places the loader never
looks. A `winmm.dll` that this tool did not put there is **refused** rather
than replaced — it is usually the game's own audio or input library — and the
refusal names the method that does not need the slot.

`Outcome` has **ten** fields against `fix`'s seventeen. The ones carrying
structure for a program — `journal_state`, `foreign`, `unverified`, `notes` —
are sentences in `detail` and `reason` here, and a caller wanting them should
use `zaku fix`.

Two details that matter:

- **Each replaced file is paired with its own backup.** `goldberg` writes
  `.zaku.bak` and the unpacker writes `.steamstub.bak`; a single journal-wide
  suffix can only describe one of them. An older journal with an unpaired name
  resolves by probing the disk rather than guessing.
- **The journal is removed only after a clean restore.** While it exists a
  restore can be retried; removing it first would make an interrupted undo
  unrecoverable, because the evidence of what was changed would be gone.

### `prep` accepts a file, not only a folder

`python prep.py game.exe` used to print `0 executable(s), no executables` for a
binary that was in fact SteamStub-packed, because `scan` returned an empty
result for anything that was not a directory. That is the one thing the module
exists to avoid saying, and it said it because the argument was a file.

### Reading flags out of the binary

`depotdownloader.probe_version` asks the binary which flags it accepts, rather
than identifying the build and looking up its flags. Two things made this
necessary, both found by running the real thing:

- `DepotDownloaderMod.exe --version` prints `DepotDownloader v3.4.0+â€¦`, with no
  "Mod" in it. A banner match concluded "upstream" and silently dropped
  `-validate`.
- It has **no `--help` at all**. `--help` is parsed as an unknown argument and
  answered with `Error: -app not specified!`, which yields exactly one token that
  looks like a flag.

So the flag list is read from the managed assembly's string table as UTF-16LE â€”
the only encoding .NET stores literals in â€” and the `.exe` beside it is skipped,
because it is an apphost whose entire table is `-app`. On this machine that finds
23 of 24 candidate flags; `-max-downloads` is present and `-maxthreads` is not,
which is precisely how the fork differs from upstream.

When the probe gets no answer, optional flags are skipped. That is the safe
direction to be wrong in.

## Attribution - what a patched folder says about who patched it

An operator asked whether the deployed DLLs could carry this tool's name in the
filename, so a crack cannot be passed off as somebody else's. **They cannot, and
the reason is structural rather than a matter of taste.** Every filename the
emulator depends on is dictated by something that is not this repository:

| file | who dictates the name |
|---|---|
| `steam_api.dll` / `steam_api64.dll` | the **game's own PE import table** — a literal string |
| `steamclient.dll` / `steamclient64.dll` | the same |
| `winmm.dll` / `version.dll` | the game's imports; which one is used is read from the import table (`prep.PROXY_NAMES`) |
| `coldloader.dll` | this tool's own proxy DLL imports it by name, and `coldloader.dll` hardcodes the name |
| `steam_settings/` | a literal **inside the prebuilt `steam_api.dll`** |

Renaming any of them means the loader never finds the file and the game exits
with `STATUS_DLL_NOT_FOUND` before reaching a line of its own code. Renaming
`steam_settings/` is worse than inert: the emulator binary carries the strings
`steam_settings`, `configs.app.ini`, `configs.main.ini`, `configs.user.ini`,
`configs.overlay.ini`, `steam_interfaces.txt`, `steam_appid.txt`, `stats.json`,
`EMU_MISSING_INTERFACE.txt`, `achievements.json` and a dozen more, so a renamed
folder means it finds no configuration at all.

Embedding a marker **inside** the binaries is a different matter and is also out
of reach: `vendor/gbe_fork` is nine prebuilt DLLs plus assets, with no source.
Adding a version resource that names this tool means vendoring Goldberg's C++
and building it, which is a toolchain project and would replace binaries that are
currently hash-pinned.

**What a patched folder carries now:**

| what | where | path |
|---|---|---|
| a plain-text credit | `Patched by zaku <version> on <date>.` | `Zakuinfo.txt`, when absent |
| a branded backup beside every replaced DLL | `steam_api64.dll.zaku.bak` | per DLL |
| a runtime log, written by this tool's own loader | `zaku-loader.log` | `steam_settings/`, **proxy path only** |
| the journal | `"tool": "zaku"`, `"tool_version"` | `<game>/.zaku-fix.json` |
| the build record | depot and manifest rows, `.zaku/build.json` | `Zakuinfo.txt` written by `fetch` |
| a header comment | `; Written by zaku <version>. ...` | `steam_settings/configs.app.ini` |

`fix` and `autopatch` write the credit in `finish`, so every path that actually
changed something carries it. **Only when absent**: a folder `fetch` handled
keeps its `Zakuinfo.txt`, because that file is the depot and manifest identity
of what was downloaded, not a place for the patcher to sign. The file is
journalled only when this tool creates it, so `--restore` removes the credit and
never the build record.

The credit line is deliberately outside `buildinfo`'s grammar -- no app id and
no depot rows -- so `buildinfo.read()` returns `None` for a credit-only file.
`verify`, `infer_appid` and `library` still read a fetched folder's identity,
and a credit is never mistaken for a build that holds zero depots.

**A run that wrote nothing gets no credit.** `PATCHED` means "nothing failed",
not "something was written": with both engines excluded the folder is left
exactly as it was found, and a credit there would be litter in a directory the
operator asked to leave alone. The guard is `out.emulated or out.unpacked`, and
an excluded-run check plus its mutation pin it.

Before 2026-10-20, `autopatch` -- the easiest command to reach for, and the one
SIGNALIS went through -- left only the `.zaku.bak` suffix and the ini comment,
so a game patched from a folder the operator downloaded themselves carried
nothing human-readable in the listing.

## `zaku crack` -- the patch without the 3.65 GB

A patched game directory is depot content: 3.65 GB for `BGI.exe`, of which the
patch is 1.3 MB. `crack` packages the patch, built from the same journal
`zaku fix --restore` reads, so the two cannot disagree about what is ours.

```
zaku crack "<game dir>"                     # crack-<appid>.zip beside the game
zaku crack "<game dir>" --zip out.zip       # somewhere else
zaku crack "<game dir>" --dry-run           # what would go in it
```

| journal says | zip contains |
|---|---|
| `created` | that file, as patched |
| `replaced` | that file as patched, and the SHA-256 of what it displaced |
| anything else | nothing |

Nothing is inferred from the filesystem, for the same reason the undo infers
nothing: depot `1481081` ships its own `steam_appid.txt`, and a packager that
decided "a crack writes `steam_appid.txt`, so include it" would ship the game's
own file as part of the crack.

Three details that are not obvious and were each found by running it:

- **Backups are excluded.** `created` means "we made this file"; it does not mean
  "this file is part of the patch". `BGI.exe.steamstub.bak` is 1.3 MB of the
  game's own packed executable, and shipping it inside a crack-only archive
  defeats the point of the command.
- **A directory entry means the whole tree.** The journal records what
  `safepath.tree` created as the *directory*, so seeding gbe_fork's
  `controller/glyphs/`, `fonts/` and `sounds/` is one entry covering 34 files.
  Treating it as empty produced a zip that was byte-perfect on every file it had
  and silently missing the overlay sounds.
- **A file can be reachable twice** -- named in the journal *and* inside the
  directory entry that seeding created. Both statements are true and writing it
  twice makes an archive whose extraction order decides its content.

`zaku-crack.json` travels with it: the app id, every path with its SHA-256, and
for each replaced file the SHA-256 of the original. Hashing rather than shipping
the originals because the originals are the game, and because a mismatch is what
turns "unzipped over the wrong build" from a mystery into a comparison.

Verified: 41 files, **1,346,557 bytes**, unzipped over an untouched copy of
`BGI.exe`, reproducing the patched tree byte for byte.

It refuses rather than builds when there is no journal, when a journal entry has
nothing on disk (a half-restored directory would unpack into a broken game with a
manifest claiming it is fine), and when the destination is inside the game
directory -- a zip written over the install it describes is a patch that deletes
the game.

Staging a patch without touching an install is `zaku fix <copy>` then
`zaku crack <copy>`; `fix` takes any directory.

## `zaku fixes` and `zaku fixapply` -- per-game fixes from lua.tools

`zaku fix` answers the Steamworks API and unpacks SteamStub. **A fix is neither of
those.** A lua.tools fix is a per-game bundle for problems Steam never covered --
OnlineFix, Rockstar, Ubisoft, `SteamTools Achievements Fix`, Denuvo, voices38 --
and it lands **after** the patch, not instead of it.

Where the two overlap, and they do, the fix wins: the reference implementation's
own record for app 2161700 lists six `steam_api64.dll` replacements and nine
`steam_settings/` additions. Running the patch afterwards would mean gbe_fork
overwriting the fix's own build seconds later. So it runs the other way round, and
where a patch *failed* the fix still gets its turn -- on some titles it is the
whole remedy.

### Looking, which needs nothing

```
zaku fixes 2161700                  # this title, asked of the server
zaku fixes "persona 3 reload"       # ...or by name
zaku fixes --tag voices38-crack     # everything carrying a tag
zaku fixes --search "resident evil" # substring, across the whole catalogue
zaku fixes "<game dir>" --applied   # what is applied in this folder; no network
```

Both catalogue endpoints are public and both were verified live, so this half
works on a machine with no lua.tools account at all. **Only the download needs a
token.**

`zaku fixes <appid>` asks the *server*, not the cached catalogue, so a fix
published since the catalogue was fetched is not reported as "none". That is the
difference between a cached third-party view and the thing that knows.

Exit codes mirror `scan`, its sibling read-only command: **0** nothing to do,
**1** something to do, **2** could not read. A title with no fixes is `1` -- you
asked and there is something to know -- and an unknown tag slug is `0` with the
known slugs named, because nothing failed.

Measured 2026-10-09 against the live service: **1,833 games**, 8 tags, **31**
carrying `voices38-crack`, and app 2161700 carrying **2**.

### Applying, which needs a token unless you have the zip

```
zaku fixapply "<game dir>" --from fix.zip --fix-id <id> --title <build> --appid <n>
zaku fixapply "<game dir>" --from fix.zip --dry-run
```

**Do not run `zaku fix` on a game whose fix supplies its own `steam_api64.dll`, and
`zaku fixapply` refuses to let you get it wrong.**

The documented order — `zaku fix` first, `zaku fixapply` second — is right. `zaku fix`
deploys more than one Steam DLL: gbe_fork replaces `steam_api64.dll`, and the
coldloader-proxy path adds `coldloader.dll`, an emulated `steamclient64.dll`, and a
`winmm.dll`/`version.dll` proxy that loads the loader. A fix that ships its own
`steam_api64.dll` overwrites **only that one file**, so the other three survive and the
process is left with two implementations of the same API.

**That is not, however, what crashed app 3768760, and this section was wrong about it
for a while.** Windows recorded `0xc0000005` at fault offset `0x000000000c9fd01c` on
every launch — the same address every time, and **the same address whether or not
`zaku fix` had been deployed**. A cause that is identical with and without the thing
blamed for it is not that cause. The real one is below: the fix was built for a
different build of the game. The check stays, because the arrangement is genuinely bad
and genuinely detectable, but it did not prevent this.

`zaku fixapply` checks for it before writing anything, naming the command that
resolves it:

```
XX this fix supplies its own Steam API (Retail/steam_api64.dll), and `zaku fix` has
   already deployed another one here (steamclient64.dll, coldloader.dll). ... Run
   `zaku fix --restore <dir>` first, then apply this fix on its own; it needs no
   emulator, because it is one.
```

`--force` overrides it, for an operator who knows.

**Only `coldloader.dll` and `steamclient64.dll` count as our deployment, and the
proxy's own name deliberately does not.** The first version checked `winmm.dll` and
`version.dll` too, and refused app 3768760 for a *game-supplied* `winmm.dll` on a
folder `zaku fix` had never touched — that game ships its own, dated months before
anything here ran. A refusal that fires on a clean game is worse than none: the
operator learns to pass `--force`, and then it never fires at all.

### Which build is the fix for? The fix's own lua says

**This is the check that would have prevented the crash above, and it was the last
one written.** A lua.tools fix carries **two slots** (LuaTools' own
`FixesViewModel`: `CanDownloadManifest => HasManifest && ...`,
`CanDownloadFix => HasFix && GameInstalled && !IsApplied`):

- **manifest slot** — a lua pinning the exact depot manifests the fix was cut
  against. LuaTools installs it to `<Steam>/config/stplug-in/<appid>.lua`, and its
  own fix description says to put it there.
- **fix slot** — the zip, extracted over the game folder.

The manifest slot is not documentation. **It is the download descriptor**: it is how
you get the build the fix fits.

For app 3768760 the two luas on that machine disagreed, and that was the entire crash:

| lua | pins |
|---|---|
| `Downloads\3768760.lua` — a freshly generated download package | `88787727931606958` (latest) |
| `Steam\config\stplug-in\3768760.lua` — the fix's own manifest slot | `7322178669849310269` |

The crack was built for the second. Applied to the first, the game died with an
access violation at a fixed offset inside its own image. Both numbers were known the
whole time — the folder's build in its `Zakuinfo.txt`, the fix's build in the lua —
and nothing compared them.

So:

```
zaku fixapply "<game dir>" --from fix.zip --for-lua "<Steam>/config/stplug-in/<appid>.lua"
```

refuses when the folder's build is not one the lua names, and names the command that
fetches the right one. `--for-lua` is optional; a lua beside the archive or in the game
directory is used if there is one, and **no lua at all is not a mismatch** — Ryuu
publishes archives with no manifest slot, and refusing those would make the check
useless rather than careful.

`zaku fixes <appid>` now finds and prints the local lua, which is token-free and works
before anything can be downloaded:

```
build 23388781  [voices38 (crack), SteamTools Achievements Fix]  slots: manifest+fix
    this fix ships a lua pinning the build it was made for, and you have it:
    C:\Steam\config\stplug-in\3768760.lua
        pins depot 3768761 manifest 7322178669849310269
        download that build with:  zaku luatools "C:\Steam\config\stplug-in\3768760.lua"
```

`zaku fixes` finds it only when you name your Steam install — `--steam-root`, or
`ZY_STEAM_ROOT`. It is never guessed; see `entitlement.steam_roots` for why.

### The manifest file, and why the 401 happens

A lua is a **pin**, not a package. `setManifestid(3768761, "…")` names a build and
carries nothing about what is in it. To download that build, DepotDownloader needs the
build's *manifest listing* — the file names, sizes and hashes — and there are two ways
to get it:

| | what it costs |
|---|---|
| `-manifest <id>` | Steam issues a **manifest request code**, and refuses for a build the session has no entitlement to |
| `-manifestfile <path>` | you hand it the listing; no code is requested at all |

Asking by number is what produces:

```
No manifest request code was returned for depot 3768761 from app 3768760,
  manifest 7322178669849310269
Encountered 401 for depot manifest 3768761 7322178669849310269. Aborting.
```

That is app 3768760's real failure, and it is why a fix could not be installed
despite already holding **both** the depot key and the lua naming the exact build. The
key is not the thing being asked for — Steam never issues the code.

**`zaku luatools` fetches the manifest file when one is not beside the lua**, from
`manifest.luastools.xyz`, which needs no token:

```
no 3768761_7322178669849310269.manifest beside the lua; fetching the manifest
listing for depot 3768761 manifest 7322178669849310269 rather than asking Steam
for it, which needs an entitlement this session may not have
manifest listing: 2,361,849 bytes from https://manifest.luastools.xyz/m/…
```

A file already beside the lua is used as it is and never re-fetched — a build you
shipped is the build you meant. Fetched bytes are checked against the depot and manifest
actually requested, so a mirror answering with a different build is refused rather than
downloaded. The result is cached under `<out>/.zaku/`, so a re-run costs no network.

**When no mirror answers, the run continues and names the 401.** Some depots *are*
anonymously downloadable, so a mirror being down says nothing about whether this depot
needs Steam, and a hard stop would take those down with it.

**One case is still a token, and it says so.** `-manifestfile` skips the manifest request
code, but not the **app access token**, which some depots need and which `-apptoken`
provides. If a manifest file was handed over and Steam still declines a credential, the
error now names the token and the branch rather than repeating "insufficient
privileges" — which sends the reader looking for a purchase when no purchase is what was
asked about.

`zaku fixes --applied` now also reports which build a fix went onto, read from the
folder's own record at apply time.

### `zaku fixes --fetch` — the whole thing as one command

```
zaku fixes 3768760 --fetch --steam-root "C:\Steam" --out DIR
zaku fixes 3768760 --fetch --out DIR --from fix.zip      # zip you already have
zaku fixes 3768760 --fetch --out DIR --dry-run            # the plan, nothing moved
zaku fixes 3768760 --fetch --login --out DIR              # as the account, not anonymous
```

The three commands above are what `--fetch` runs, **in that order**: take the fix's
manifest-slot lua, download *that* build, then apply the fix's zip. The order is the
content of the command — it is LuaTools' own order, and doing it the other way round is
how the crash above happens.

**`--login` is forwarded to the download.** The composed `zaku luatools` call is
built by hand, so a flag has to be passed into it explicitly; `--login` was not, and
`fixes` had no way to set it, so every `--fetch` ran anonymous and a depot needing an
app access token failed with the same 401 as one needing no login at all. Only the
flag crosses — the credential itself stays on `ctx.creds` and is never spliced into
the composed argv, because an argv is visible to every process on the box. Read it
from `~/.steam/credentials` or `ZC_STEAM_USER`/`ZC_STEAM_PASS` rather than the flag
for the same reason.

Note that `-manifestfile` skips Steam's *manifest request code* lookup but not the
**app access token**, which some depots require and which comes from `addtoken` in the
lua. That is the case `--login` is for, and a refusal naming a token after a manifest
file was supplied is about the token rather than about ownership.

Every input can come from disk or from the service, and only the service needs a token:

| | from disk | from lua.tools |
|---|---|---|
| the lua | `--for-lua`, else `<Steam>/config/stplug-in/<appid>.lua` | fetched (token) |
| the zip | `--from` | fetched (token) |

**A machine with no token can still do the whole thing for any title whose lua it
already has** — the common case, since LuaTools installs that lua as part of using the
fix at all. What a token adds is starting from nothing.

With neither input and no token it refuses and says which of the two is missing,
rather than downloading something and guessing. A `--dry-run` prints the plan, spends no
token and moves no bytes, and **still returns whatever the apply would return** — a
rehearsal that found a real problem exits non-zero.

`zaku batch --fix --game-fixes` now does the same for the whole list: it fetches the
manifest slot as well as the fix slot, and hands the lua to the apply. **A fix that pins
a build whose lua cannot be fetched is refused rather than applied unchecked** — an
unchecked apply is the exact crash this exists to prevent, arriving through the one
command that had no guard on it. A fix with no manifest slot at all (Ryuu) is still
applied, because there was never anything to check against.

### `zaku-loader.log`, and a dangling pointer in the loader

Our `coldloader` sets `SteamAppId` from `steam_appid.txt` and logs which file it
read. On 007 First Light every line said `read from` and then printed **nothing** —
which reads as "read from nowhere" and is misleading, because the appid it had
just set was correct.

`zaku_read_appid` took a `const wchar_t **found` and pointed it at `path`, a
`wchar_t[512]` declared **inside the loop body**, then returned. The caller's
pointer referred to a dead stack frame, and it logged whatever bytes happened to be
left there. It had been there for the loader's whole life and had never shown,
because on the machine it was written on the dead stack still held the path — the
README's sample output shows a correct-looking line. That is luck, not a passing
test, and it was also undefined behaviour: the same code could have printed a
plausible *wrong* path. The path is copied into caller-owned storage now.

**And there was no acceptance test, which is why it survived.** There is now one: a
tiny host process loads the built DLL against a fixture and reads the log back.
Against the pre-fix source it scores **2 of 4** and reproduces the empty path
exactly; against the fix, **4 of 4**, with every case naming the file it read —
root `steam_appid.txt`, `steam_settings/steam_appid.txt`, no file at all, and a
file that exists but holds no digits.

`--from` is **required**, and that is the point. The download needs a token; a
command that could only obtain its own input would work nowhere except a
signed-in machine. A zip you already have works everywhere, which is also what
makes this testable off-host.

**Nothing here is undoable, by decision.** No backups are kept and there is no
restore -- this is not `zaku fix`, and it does not pretend otherwise. What is left
behind is a record under `<game>/.zaku-fixes/`, and `zaku fixes --applied` reads
it back:

```
zaku fixes "<game dir>" --applied
22672075  [applied]  4 of 4 file(s) present  unchanged since it was applied
22672075  [drifted]  4 of 4 file(s) present  1 replaced since -- a game update, most likely
```

`.zaku-fixes/` rather than `.zaku-fix/`, which is one character from this tool's
existing `.zaku-fix.json` journal -- exactly the near-collision that makes somebody
delete the wrong thing.

The record carries **no `hash_before`**, and its absence is deliberate: with no
backup and no restore, a pre-overwrite hash would be a claim nothing could ever
check, which is worse than absent. `hash_after` is there precisely so `--applied`
can tell a game update from a hand-edit.

### What it refuses

- **One bad member refuses the whole archive.** A traversal entry
  (`../../Windows/System32/...`), a drive-qualified path or an absolute path is
  named, with the path it resolved to, and nothing is written. Skipping the
  offender and writing the rest is what the reference implementation does, and it
  turns a hostile zip into a partly-patched game.
- **A game directory that is not there is refused by name**, and the directory is
  *not created*. Without that guard the run makes the tree and writes the fix
  into it -- found by a mutation, not by reading the code.
- A file that is not a zip, an archive holding only directory entries, and a
  backup that already exists are each refused with the reason rather than
  half-done.

`added` versus `replaced` is decided by **whether the file was there**, never by
what the archive calls it. The real app 2161700 record carries the same
`steam_api64.dll` at three different paths, so anything keyed by filename
collapses them.

### The record is the truth, and the index is a cache

Every entry is confirmed against the per-game record, never against a cached list
of "applied" ids -- which is how a fix reads as applied when the files under it
were removed by a Steam verify.

### In one queue

```
zaku batch games.txt --fix --api-emulator --game-fixes
```

`--game-fixes` is **off by default** and independent of `--fix`: patching is safe
and needs no credential, a fix overwrite is one-way and its download needs a
token, so neither should happen unasked and neither implies the other.

The **lookup runs before the depots** -- so a multi-gigabyte download never
starts before you can ask what fix exists for it -- and the **apply runs after
the patch**, per job, with its own line in the report and its own counters in
`--json`. A title with no published fixes leaves the job's line exactly as it was,
because a catalogue that found nothing is not a run that did nothing.

A catalogue that cannot be reached is recorded as a reason and as zero, and the
download goes on: an outage must not stop fifty downloads that have nothing to
do with it.

### Verified against the reference implementation

Driven from the real prior apply on this machine -- app **2161700**, fix
`a761a38f-…`, **16 files** (6 replaced, 10 added), recorded at
`%APPDATA%\LuaToolsGui\applied-fixes.json` and in the game's own
`.luatools-fix/a761a38f-….json`:

| | result |
|---|---|
| the six `.bak` originals, rebuilt and hashed | **6/6** match the record's `hashBefore` |
| the ten post-fix files, written and hashed | **10/10** match the record's `hashAfter` |
| added/replaced split across all 16 paths | **10 added, 6 replaced** -- the record's own split |
| `steam_appid.txt` | ours `1f2c24ec615b487d516ec1f4966e92e7247496bf493ce4f7393442a844018744`, the record's `hashAfter` byte for byte |

The six replaced binaries are no longer on this host -- Steam replaced them since
the apply on 2026-09-20 -- so their post-fix side is not compared. Everything that
can be compared, is.

### Ryuu: a public JSON catalogue, and a gated archive

`generator.ryuu.lol` publishes **520 per-game fixes across 512 games**. Its
catalogue is a public JSON file and the archives are direct gated URLs.
Measured 2026-10-23:

```
GET /files/fixes.json                   200, 512 games / 520 fixes, no credential
GET /fixes                              302 -> /login?next=/fixes  (the HTML page)
GET /fixes/<name>.zip                   401 {"error":"Login, auth_key, or auth_code required."}
GET /fixes/<name>.zip (session cookie)  200, the archive
```

So the catalogue is **read as JSON** and the archive fetched. `/api/fixes` and
`/api/fixes/list` both 404 -- what the site actually serves is under `/files/`.
A fix with extra steps carries the note as an `extra_steps` string on the entry
(2 of the 520 do), which is why there is no second link shape to parse. Ryuu
names three credential routes in its own error — `Login`, `auth_key`,
`auth_code` — and **two are implemented, both measured**:

| route | what it is | state |
|---|---|---|
| `Login` | the `session` cookie a Discord login sets | **measured**: `206 application/zip` on an archive, 2026-10-23 |
| `auth_key` | the generator key `/api` documents (`X-Auth-Key` header, or `?auth_key=`) | **measured**: `206 application/zip` on an archive with only the header — and a full 12,228,026-byte fetch on the key alone, cookie suppressed, 2026-10-23 |
| `auth_code` | named by the 401 only | not implemented: nothing public documents it, and a guess is a credential spent on a request that cannot work |

**The key is sent as a header, never as `?auth_key=`.** The query form is
documented too, and a key in a query string is a key in somebody's access log.
Both are sent when both are held — a bogus key beside a working cookie still
downloaded the 12,228,026-byte Forza Horizon 6 archive on 2026-10-23, so the
server does not let an unusable key veto a valid session — and a 401 says which
credential was refused instead of telling everybody to log in again.

```
zaku auth ryuu --cookie <value>         # the proven route. never echoed back
zaku auth ryuu --key <value>            # the generator key, sent as X-Auth-Key
zaku auth status                        # whether either is stored. never the values
zaku auth logout                        # removes both

zaku fixes 3768760 --ryuu --dry-run     # what would be fetched, and where. needs no credential
zaku fixes 3768760 --ryuu --out DIR     # fetch it, verified, then print the fixapply line
zaku fixes 3768760 --ryuu --ryuu-key K  # ... using this key instead of the stored one
zaku fixes 3768760 --ryuu --slot fix    # the only slot Ryuu publishes; 'manifest' is refused
```

`ZY_RYUU_KEY` wins over the stored key when both exist, which is the same
precedence `ZY_FIXES_TOKEN` has over the lua.tools session: a variable somebody
exported by hand should not lose to a file they may not know about.

**`--slot` is honoured, and `manifest` is refused with the reason.** Ryuu's fixes are
archives with no lua pinning a build, so there is no manifest to fetch — and that is
also why `fixapply` will tell you the build a Ryuu fix was made for is unknown rather
than guess it. A `--slot` value that is neither name is refused naming both. This flag
parsed and did nothing for its whole life; it is one of the two flags this repo's
"accepted and ignored" class, and both are recorded in `CHANGELOG.md` 2026-10-10.

**The other three endpoints `/api` documents, at last.** `provider.Ryuu` knew four
paths and used one: `/api/download/{appid}`. `/requestupdate`, `/request` and
`/requestbranch` existed as a method with no caller, under a docstring saying they
were "exposed as subcommands" — a capability described and not wired, which reads
from the outside exactly like one that works. They are wired now, as one flag
because they are one kind of act:

```
zaku fixes 440 --ryuu --ryuu-request update   # the fix for the build Steam serves now
zaku fixes 999999 --ryuu --ryuu-request game # ask for a title the catalogue does not list
zaku fixes 440 --ryuu --ryuu-request branch --ryuu-branch beta
zaku fixes 440 --ryuu --ryuu-request update --dry-run   # the URL, and nothing sent
```

**They are an ask, not a lookup.** All three are rate limited, none is called from
a batch, and `--dry-run` says which URL would go without spending one. `game` runs
**before** the catalogue is read, which is the whole of it: it exists for a title
Ryuu does not list, and the lookup that decides what a game has would refuse
exactly that app id. Exit codes are two — **0** the service accepted it, **2** it
did not — and the service's own sentence is printed either way, because "already
queued" and "slow down" are sentences only the body has.

**Measured 2026-10-26, and two of the docs were wrong about them.** One request
each: `/requestupdate` answered `200 {"message":"Already the latest version"}`,
`/request` `200 {"message":"Game is already in database"}`, and
`/requestbranch?branch=public` `400 {"error":"The public branch cannot be
requested"}`. The auth is not the documented three-way one: **only `X-Auth-Key`
opens these three** — the live session cookie that downloads archives is silently
ignored and answers the same HTML `403` as no credential, and a refusal is a
`403`, never the archive's `401`. So a refused ask is reported with the service's
sentence and a note naming the key, instead of a page of HTML and an offer to log
in again. [`ryuu.md`](ryuu.md) carries the matrix, the `file_type` difference, the
`branch=public` trap, and what is deliberately not implemented.

**007 First Light, end to end, measured:**

```
220,728,564 bytes, 9 members, sha256 4fb638bfec01a668...
  Retail/007FirstLight.exe                     342,512,008
  Retail/steam_api64.dll                         11,253,160
  Retail/steam_api64.v38                            319,584
  Retail/steam_settings/configs.app.ini              1,156
  Retail/steam_settings/configs.user.ini               90
  Retail/steam_settings/steam_appid.txt                 7   <- 3768760
  Retail/voices38.dll                            4,796,128
```

**A fetched archive is verified before it is called fetched.** `Content-Length`
against the bytes received, the zip magic, then the archive **opened and
listed**. A 200 whose body is an HTML error page passes a status check, and
handing that to `fixapply` is a half-patched game. The archive is validated in
memory, never by re-opening the file it is about to write.

**The schema is unversioned, so the guards refuse rather than answer short.** No
schema, no version field, no deprecation path -- so each of these is a **refusal**
naming the reason, never a shorter catalogue: a document that is not an array, an
empty array, an entry without `appid` or `fixes`, and a fix without `href` or
`filename`. A renamed field must not read as "this game has no fixes".

The page parser this replaced guarded the same way, with a worse instrument: it
cross-checked each card's parsed count against the count the page declared in
`data-fix-count`, because three bugs found by running against the live page each
made a real fix vanish silently -- `fix-item-right` matching a *child* of an
entry, `fix-item-click` likewise, and `--extra` read as a suffix on the first
class token when it is a second one. That parser is gone; `CHANGELOG.md`
2026-10-09 keeps the record of the bugs, since they are the reason the guards
above are not just belt and braces.

**23 of the 520 are `.rar`**, which `fixapply` cannot read. Each is named and
refused rather than skipped, because "Ryuu has a fix for this game" and "this
tool can use it" are different claims.

**Nothing here reads another application's files.** The DPAPI route --
decrypting LuaTools' `%AppData%\LuaToolsGui\auth.dat` -- was designed, written
down in `PLAN.md`, and then **declined at the operator's instruction**, because it
means lifting a session token out of somebody else's credential store. What
`zaku auth ryuu` reads is what you paste into it.

### Both credential routes, both measured

**Ryuu's `auth_key`.** `ZY_RYUU_KEY` (`X-Auth-Key`) is what `provider.py` uses
for the *manifest* endpoint, and it downloads a **fix archive** too: measured
2026-10-23, `206 application/zip` from the header alone, then a full
12,228,026-byte archive fetched with the session cookie suppressed. That it was
ever in doubt is worth recording -- a wrong key and no key answer the identical
401, so no amount of probing could separate them, and the route stayed documented
as unverified until there was a real key to spend.

**The two are not the same session.** `/api/download/440` answers `403 Invalid
or expired session` to the very cookie that fetches an archive, so the services
are separate on one host -- which is why the *key* is the credential that works
on both, and the reason it is the one to reach for when a browser is not handy.

### Not built

**Ryuu's `auth_code`.** Named by the server's 401 and documented nowhere. A
guessed credential is a request that cannot work, and one that could leak if it
did -- so it is not attempted until there is something to read.

**LuaTools' own credential file.** `%AppData%\LuaToolsGui\auth.dat` is
DPAPI-encrypted to the current user and holds the same session this tool can get
from a login code. Reading it was specified, and declined: it is another
application's credential store, and the fact that DPAPI would only decrypt it
for the account that wrote it makes it *technically* safe, which is not the
point. It is their file. `zaku auth luatools --code` gets the same token from a
code the operator is handed.

**A rar reader.** The no-dependencies promise outranks 23 fixes. `7z` and `unrar`
are installed on this machine, but nothing here shells out to one; the refusal
names the file and the reason instead.

## Backup fix sources — `--hvauto` and `--crakfiles`

**Four fix sources, and they answer different questions.** lua.tools is the one
with a manifest slot (a lua pinning the build a fix was cut for); Ryuu is a
public catalogue keyed by app id with gated archives; the two below are public
catalogues **keyed by build id** with rehost links. All four are readable with no
account. What differs is whether the archive can be fetched, and by what.

**One flag, one catalogue.** With no flag `zaku fixes` asks lua.tools; `--ryuu`,
`--hvauto` and `--crakfiles` each ask a different one, and passing two is refused by
name — `--hvauto and --crakfiles ask two different catalogues. Pick one: --ryuu,
--hvauto, --crakfiles.` — rather than merged: a merged answer would need a precedence
over sources whose keys do not even agree (app id against build id), and nothing here
has measured one.

```
zaku fixes 287700 --crakfiles            # what this catalogue has, and whether it is usable
zaku fixes 287700 --crakfiles --dry-run  # where the archive would go; requests nothing
zaku fixes 287700 --crakfiles --out DIR  # fetch it, sha256-verified, then print the fixapply line
zaku fixes 20773316 --hvauto             # read HVAuto's entry. it cannot fetch
```

| | lua.tools | Ryuu | HVAuto | CrakFiles |
|---|---|---|---|---|
| keyed by | app id | app id | **build id** | **build id** |
| needs an account to browse | no | no | no | no |
| needs one to fetch | yes, `ZY_FIXES_TOKEN` | yes, cookie or `X-Auth-Key` | **nothing can fetch it** | no |
| archive verified against | the server's filename | `Content-Length`, zip magic, opens | — | **the host's sha256** |
| measured 2026-10-25 | 1,833 games | 512 games, 520 fixes | 108 games, 108 fixes | 48 games, 48 fixes |

**The two new ones are tiny, and the honest numbers are in the module.** HVAuto
sends `"filename": ""` on **all 108** entries, and 107 of the links are on
`buzzheavier.com`, which answers `403` with a Cloudflare `Just a moment...`
interstitial to a plain client — the one entry that is not on buzzheavier (Lost
In Random) is on `vikingfile.com`, whose page redirects into the same kind of
gate. So HVAuto is a catalogue you can **read and not fetch**, and it says that
per entry rather than failing at the last step. Passing either host needs a
browser, which is the dependency `onlinefix.py` was written to avoid.

**CrakFiles is fetchable, and 43 of its 48 archives are ones this tool cannot
open**: 42 `.rar` and one `.7z`, against five zips. A rar is refused by name,
with the same sentence Ryuu's 23 rars get, because "the catalogue has a fix" and
"this tool can use it" are different claims.

**pixeldrain publishes a checksum, so this is the only source whose archive is
proved to be the one the catalogue pointed at.** `/u/<id>` is the page,
`/api/file/<id>` is the bytes, and `/api/file/<id>/info` carries `size`,
`can_download`, `availability` and `hash_sha256`. All four are checked before
anything is written; a mismatch refuses rather than saving.

**`availability` is the field that decides, and `can_download` is not.** All five
zips report `can_download: true`; three serve bytes and two answer `403` with
`availability: "file_rate_limited_captcha_required"` — *"Hotlinking is only
supported when either the uploader or the downloader has a paid subscription"*.
Readers of `can_download` alone would queue a 254 MB download to be refused at
the end of it, so the check is on `availability`, the refusal happens before the
request, and it quotes the host's own sentence because that names the condition
a paid account would change.

**The join is the title, and it is exact — modulo two decorations.** These
catalogues carry no app id anywhere, so the title `zaku fixes <appid>` already
resolved is the join. Folding covers case, invisible whitespace and the trademark
signs: Steam calls app 552520 **`Far Cry® 5`** (U+00AE) and the catalogue says
`Far Cry 5`, and without folding the tool reported a game it does not have a fix
for as one the catalogue does not list. It is *not* fuzziness — `Hogwarts` does
not match `Hogwarts Legacy`, `Far Cry5` is not `Far Cry 5`, and
`Far Cry: New Dawn` is not `Far Cry New Dawn` (all measured against the live
catalogue). A name mismatch is a refusal that names how many entries were
searched, so "not in a catalogue of 48" cannot be confused with "a catalogue
that parsed three entries".

**The build id is reported, not used.** Every entry names the build its fix was
cut for, and `zaku fixes --crakfiles` prints it. It is not a lookup key: an app id
and a build id are different numbers about different things, and `fixapply`'s own
build check — which compares the fix's pinned manifest against the folder's
record — is the thing that decides whether a fix belongs on the copy on disk.

**One CrakFiles entry has no build id at all** (Assassin's Creed: Valhalla). It is
kept, because dropping it would drop a fix that exists, and the drop would be
invisible: the entry would not appear in the count either.

## Two different numbers

Almost every confusing answer in this area is a depot id read as a manifest id.
They are different numbers about different things and this tool keeps them apart
throughout:

- a **depot** is a container of files
- a **branch** is a line of builds, and manifest `0` on `public` has nothing to
  do with manifest `0` on `beta`
- a **manifest** is one immutable build of one depot

`zaku info` groups by branch precisely so the same depot id appearing twice with
two values does not read as a contradiction. Where a depot has several public
manifests, the *highest* index is the current build and that is what a download
asks for; `zaku info` still lists the rest, because a superseded manifest stops
being advertised the moment the new one ships and is only reachable by an id
somebody wrote down earlier.

## Credentials

In order of precedence:

1. `--steam-user` / `--steam-pass` (password is prompted if omitted)
2. `ZC_STEAM_USER` / `ZC_STEAM_PASS`
3. `~/.steam/credentials`, in SteamCMD's own `username` / `password` format

Blank means an anonymous session, which is enough for public app info and for
free titles. The config file's `pass` field is never read â€” a password in a file
beside a source tree is a password that eventually gets committed.

## Output

`--json` puts a machine-readable result on **stdout**; every other line goes to
**stderr**. The two can be separated with a pipe:

```
zaku info 1145360 --json 2>/dev/null | jq '.depots[] | select(.content)'
zaku harvest --library ~/.local/share/Steam --json 2>/dev/null > owned.json
```

`--dry-run` on `app` and `depots` prints the plan â€” depots, manifests, branch,
destination, estimated size â€” and stops. That plan is the same JSON a real run
emits before it starts, so a dry run is a genuine rehearsal rather than a
different code path.

### The run log

`zaku get --log-run` appends one JSON object per line to
`<out>/.zaku/logs/<appid>-<timestamp>.jsonl`, `0600` on POSIX. The timestamp is
in the filename on purpose: a log exists to outlive the next attempt, and a
download that failed and was retried is exactly the pair you want to compare.

```json
{"event":"depot_start","depot":658621,"manifest":2378265908064537538,"key_origin":"lua"}
{"event":"depot_done","depot":658621,"ok":true,"files":39,"verified":39,
 "bytes":3413024490,"code":0,"argv":["...","-validate"],"missing":0,"wrong":0}
{"event":"end","ok":true,"error":"","depots_ok":[658621],"failed":[]}
```

The `argv` is redacted. So is everything else: **no key value is ever written.**
The log records which depots and builds were fetched for this account, which is a
history rather than a credential, and `0600` is there because that history is
worth keeping private rather than because it is secret.

Two fields matter more than the rest. `verified` is the census from
`cdn.tally`, not the downloader's own word â€” the downloader reports bytes
*transferred*, which is 0 for a resumed run that found everything already
present, so trusting it prints `0 files, 0 B` over a complete 3.4 GB depot.
`code` is the child's exit status.

## Configuration

Settings are **searched for**, not assumed:

1. `--config PATH`, or `--config=PATH`
2. `ZAKURO_CONFIG` (a path)
3. the platform config home, `config.json` inside it
4. `./config.json`

Command-line flags always beat all of them. `zaku config` prints the path the
next run would use, and `zaku config --init` writes a commented starting point
and refuses to replace a file that already exists.

The platform home is `%APPDATA%\zaku` on Windows and `$XDG_CONFIG_HOME/zaku`
elsewhere, falling back to `~/.config/zaku`; `ZAKURO_CONFIG_HOME` overrides it
outright. `./config.json` is **last** on purpose. It used to be the only place
looked, which meant the settings a run used depended on the directory it was
started from: fine for a shell, wrong for a desktop launcher or a local web
server, both of which have a working directory nobody chose.

It is not the same directory as `tools.DEFAULT_ROOT`. That one is
`~/.local/share/zakuro-cli` and holds third-party binaries downloaded at runtime;
this one holds settings somebody edits. See `config.example.json` for the shape.

The **build history** is somewhere else again, under `~/.local/share/zaku/`
alongside the depot-key pool and the stored LuaTools session, because it is
machine state rather than something anybody edits. `zaku library` reads it.

## Environment

Five prefixes, and what distinguishes them:

| prefix | |
|---|---|
| `ZC_` | where Steam, SteamCMD and DepotDownloader live |
| `ZY_` | the download path's own knobs |
| `ZAKU_` | the engines (`ZAKU_GBE_DIR`, `ZAKU_STEAMLESS_DIR`, `ZAKU_PROXY_DIR`, `ZAKU_LOADER_DIR`) — three vendored third-party binaries and one we build |
| `ZAKURO_DIR` | where `zakuro-tool` is installed, so `zaku fix` can recognise a patch it made before adding a second emulator beside the same executable. Same default as the flag: unset. Without it, only the in-game fingerprints are checked, and the run says so rather than claiming the directory was clean |
| `ZAKURO_TOOL` | where `zakuro-tool` lives, for `zaku autopatch --patcher zakuro-tool`. Same tool as `ZAKURO_DIR` names and deliberately a different variable: `ZAKURO_DIR` is about recognising somebody else's patch, `ZAKURO_TOOL` is about invoking it, and one of the two being set should not imply the other. Overrides `--zakuro-dir`; the search otherwise runs the usual documents folders and then `PATH`, and a refusal names every place it looked |
| `ZAKURO_MARKER_DIR` | just the folder `zakuro-tool` keeps its receipts in, for when it is installed somewhere else or moved. Read by that tool too, so setting it helps both |
| `ZAKURO_FAKE_` | test scaffolding only; never set them by hand |

Every variable the code reads is listed here, and `zaku_check.py` fails if one is
missing from this table — the table used to name `ZC_CONNECTIONS` and
`ZC_TOTAL_CONNECTIONS`, which **nothing reads**, while the variable
`--connections` actually consults was undocumented.

| variable | default | |
|---|---|---|
| `ZC_STEAM_USER` / `ZC_STEAM_PASS` | | credentials |
| `ZC_STEAMCMD` | | path to steamcmd |
| `ZC_APPINFO` | `auto` | which route app info takes: `auto` is steamcmd first and PICS second, `steamcmd` refuses the fallback, `pics` skips steamcmd entirely. PICS is an anonymous CM session through the `steam` package — the route for a host where steamcmd cannot be installed, and the only one in this tool that needs something installed (`pip install "steam[client]"`; the extra is not optional, a bare install omits `eventemitter` and `gevent`). A value that is none of the three stops the run and names them, rather than reading as `auto` |
| `ZC_STEAM_GUARD_CODE` | | a Steam Guard code for a non-interactive login; blank means the downloader prompts |
| `ZC_STEAM_CONFIG_VDF` | | the `config.vdf` to read keys from. There is no search; this is the only way one is found |
| `ZC_DEPOTDOWNLOADER` | | path to DepotDownloader |
| `ZC_DDM_TOOLS` | `~/.local/share/zakuro-cli/tools` | where DepotDownloaderMod is looked for |
| `ZC_HOME` | `~/.local/share/zakuro-cli` | where `tools install` puts things |
| `ZC_MAX_RUNNING` | 2 | downloads in flight together |
| `ZY_RYUU_KEY` | | `generator.ryuu.lol` — `X-Auth-Key`. Used for the manifest endpoint and, since 2026-10-23, for a fix archive too; it wins over a key stored with `zaku auth ryuu --key`. **The archive half is unverified**: Ryuu's 401 names `auth_key` and a bad key and no key answer identically, so nothing here can confirm the archive accepts it. The `Login` cookie is the proven route |
| `ZY_HUBCAP_KEY` | | `hubcapmanifest.com` — `Bearer smm_...` |
| `ZY_FIXES_TOKEN` | | a lua.tools access token, for **downloading** a per-game fix. Reading the catalogue needs none — `zaku fixes` works as a guest. Measured: this expires in an hour (the live service issued `expires_in` 3599), so `zaku auth luatools --code` stores a session that renews itself instead — and this variable still wins over the store when both are present |
| `ZY_KEYDB` | `~/.local/share/zaku/fallback_depotkeys.json` | where the community depot-key pool is cached |
| `ZY_MANIFESTHUB` | `~/.local/share/zaku/manifesthub_depotkeys.json` | where ManifestHub's separate depot-key upload is cached. It is only read to corroborate a community-pool key, never as a key source of its own |
| `ZY_LIBRARY` | | Steam library root for `--emit library`, instead of searching |
| `ZY_STEAM_ROOT` | | the Steam install `zaku entitlement` writes into. Also the only way one is found |
| `ZY_CONNECTIONS` | unset | concurrent downloads one download asks for |
| `ZAKU_LOADER_DIR` | `vendor/loader` | where our own `coldloader` pair is looked for; the only engine in this table whose source is in this repository |
| `ZAKURO_CONFIG_HOME` | `%APPDATA%\zaku` on Windows, `$XDG_CONFIG_HOME/zaku` elsewhere | where the settings file lives. Overrides the platform location outright, which is what makes a portable install or a second checkout on one machine able to keep its own settings |
| `ZAKURO_CONFIG` | | one config file by path, beating `ZAKURO_CONFIG_HOME` but losing to an explicit `--config`. Read-only: it never makes a file, so pointing it at something that is not there is a plain "defaults" rather than a surprise |
| `ZAKURO_LIBRARY_DIR` | `~/.local/share/zaku` | where the append-only build history lives. Same directory as the depot-key pool and the stored LuaTools session, because it is the same kind of thing: machine state rather than something anybody edits |
| `ZAKU_TOKEN` | | a token `zaku web` requires on every request. Unset means no token and an open API, which is the right default **only** because the server binds loopback; set it for anything else. `--token` on the command line beats it |
| `ZAKU_UPLOAD_TOKEN` | | the login token `zaku upload` sends to the hosts that take one: the `Authorization` header, FilesYard's `X-API-KEY`, or VikingFile's `user` field. Wins over the key stored in the page's Keys view, and `--token` wins over both. Never put in a URL — a URL ends up in logs, histories and `Referer` headers |

The config file is searched for rather than assumed: an explicit `--config`, then
`ZAKURO_CONFIG`, then the platform home, and only then `./config.json`.
`./config.json` is **last** on purpose. It used to be the only place looked, which
meant the settings a run used depended on the directory it was started from --
fine for a shell, and wrong for a desktop launcher or a local web server, both of
which have a working directory nobody chose. `zaku config` prints the path the
next run would use, and `zaku config --init` writes a commented starting point and
refuses to replace a file that already exists.

`ZY_CONNECTIONS` unset means **"not asked"**, so DepotDownloaderMod's own default
stands; it is not read as 4. "Not asked" has to be distinguishable from "asked for
4", which is why the default is unset rather than a number.

**`--connections` and `--max-threads` are the same knob.** Both reach
DepotDownloaderMod's `-max-downloads` (or `-maxthreads` on upstream, chosen by
`Version.thread_flag` from what the binary's own string table admits it has), and
`--max-threads` wins if both are given. Neither is a silent default: a run that
resolved one says so, on the plan, so `--dry-run` shows it too. `--connections` used
to be parsed and then never forwarded to anything at all.

This is not the process-wide allowance, and there isn't one from the environment.
`parallel.set_budget` holds a whole-process budget, but it is only ever set
programmatically — so on the download path `ZY_CONNECTIONS` and
`--max-threads` are the only concurrency controls there are.

## `zaku tui` — the same thing in a terminal

```
zaku tui
zaku tui --render-once --size 100x30 | less    # one frame, no terminal needed
```

**Downloading a game is the first row.** `enter` on it opens a field, you type an
app id or a name -- several at once, separated by a comma, a space between ids, or
one per line -- `enter` again lists the actions, and then either `enter` on `auto`
to see its flags or `r` to start it with the flags it would have opened with (the
defaults, unless you changed them for that kind). `auto` is the page's **Get a
game**: download, patch and fix in that order, with `--api-emulator` on. The other three rows are the page's other
download panels: `download by depot` is Get by depot, `download a package` is the
dropped `.lua`, and `a folder on disk` is everything that was already installed.
The library is under them, as history rather than as the first thing you see.

`Bink-lab/Shino`'s `internal/tui` is the best-looking thing in either repo, and
this is its shape reimplemented: a seven-stop gradient painted **per character**
rather than per line, a box-drawn frame, a five-row block-letter wordmark, per-stage
frame rates, an `easeOutCubic` intro, and a compact layout under 52x14. No
`curses` (`Curses` is not on Windows), no `rich`, no dependency: the escapes are
ANSI, and VT is turned on through `ctypes` in a Windows console. Keys come from
`msvcrt` there, from `termios`/`select` on a POSIX tty, and from a reader thread
when Windows hands over a pty — Git Bash's `mintty` is one, and it is why the
interface looked frozen under `bash`: `isatty()` is true, `os.name` is `nt`, and
`msvcrt.kbhit()` answers 0 for ever because there is no console handle behind it.
A console that refuses VT gets the same interface in ASCII rather than an error.

**It drives the same server `zaku web` does.** `zaku_webapp.Server` builds every
argv and `jobs.JobManager` runs it, so a run started from the terminal is the run
the page would have started — one pipeline, three front ends. The action menu is
*derived* from `KINDS` too, so a kind the server cannot run cannot appear as a row.

Stages, in order: **sources** (the machine's library, plus an app id, a `.lua`
package, or pasted `depot:manifest` pairs) → **actions** (every kind that fits that
subject) → **options** (that kind's own flags, `auto` starting with the patch on
because that is what its name says) → **run** (phase, bar, rate, ETA, log tail) →
**done**.

**What it does not have is cover art.** Shino draws a JPEG at two pixels per cell
as `▀`, and nothing in the standard library decodes JPEG. The wordmark is the
substitute; a dependency for six rows of a header is not worth the property the
rest of the tool keeps. `zaku tui --textual` draws the art, from the store's PNG
logo rather than its JPEG header — see below.

`--render-once` is not a debugging leftover: a suite has no terminal, so a front end
that cannot render one frame to a pipe is a front end nothing can assert anything
about. That is where the `zaku_check` claims about this file come from — the width
of every line at seven sizes, the bar at 0.999, which key opens a field, that every
run goes through `Server.start` rather than a command line of its own, and, in a
child process with real bytes on stdin, that a keystroke reaches the loop at all.

### `zaku tui --textual` — the same interface with real widgets

```
zaku tui --textual
```

**Why it is a flag and not the default.** `zaku_tui.py` is ANSI escapes and
`msvcrt` so that this tool runs on a machine with nothing installed. Textual is
four packages. A default that depended on what happened to be importable would be
a front end that differs by machine and a suite that passes or fails by one, so
the dependency-free renderer is what `zaku tui` gives you and this asks for the
other. Install it with `pip install textual`.

What it adds is everything a hand-drawn frame has to reinvent: scrolling that
follows the log, an input line with a cursor you can move inside and word-delete,
mouse clicks and selection, four panes instead of a `tab` key, and a queue you can
scroll while it updates. What it does not change is anything below the widgets —
`zaku_textual.py` imports the row model from `zaku_tui` (`sources_rows`,
`action_rows`, `option_rows`, `default_options`, `fixes_menu`, `runs_rows`,
`creds_rows`, `targets`) and drives `zaku_tui.App`'s own handlers, so both front
ends offer the same kinds with the same default flags and print the same sentence
when the server refuses.

**Cover art is drawn in the get pane**, from `/steam/apps/<appid>/logo.png`. It is
a PNG because it has to be: Textual ships no image decoder and neither does
anything it depends on, so `cover.py` decodes PNG itself — `zlib` and the five
per-scanline filters — and draws it two pixels to a cell with `▀`, which is the
one thing `zaku_tui.py` could not do. Steam's `header.jpg`, the 460×215 art the
page uses, is JPEG and would mean adding Pillow for a picture nobody can read at
56 columns; the logo is already a wordmark, and it arrives on transparency,
composited onto a fixed dark background so the art does not change colour with
the operator's theme. A game the store does not list gets a sentence instead, and
an answer that arrives for an id the box has moved past is dropped.

The panes are the page's: **get** (pick a subject, type a box, choose one of the
actions `KINDS` allows for it, and its flags sit under them), **fixes** (the four
catalogues, look up, fetch, and Ryuu's three asks), **runs** (the queue with the
selected run's log underneath, fed by `jobs.stream`, with stop, stop all and
clear), and **secrets** (one row per storable credential, stored through a masked
dialog, verifiable and forgettable). `1`–`4` switch panes, `r` runs, `space`
toggles a flag, `x` stops, `q` quits.

Its checks are `python textual_check.py`, a module of their own because
`zaku_check` must keep running with nothing installed. They drive the real
widgets through Textual's pilot — typing in the box, pressing `x`, clicking a
button — rather than calling the methods those keys reach.

## `zaku web` — the same thing in a browser

```
zaku web
zaku web --port 0 --token "$ZAKU_TOKEN"
```

Stdlib only, so looking at a progress bar installs nothing — the same property
the CLI has. The page is one self-contained `static/index.html` with no CDN, no
fonts and no build step. `DESIGN.md` is the design of record.

**It starts commands; it does not implement any.** Every run is an argv handed to
`zakuro_cli.main`, which is why the argument validation, the safety defaults and
`--dry-run` behave identically to the command line, and why there is only one
pipeline to keep correct.

| | |
|---|---|
| **Get a game** | an app id **or game name** per line; each becomes its own queued job running `zaku auto <id> --api-emulator`, with `--game-fixes` when the box is ticked |
| **A package** | drop a `.lua`, a `.manifest` or the `<appid>.zip` onto the page, or pick one; it is written to `<root>/packages/` and `zaku luatools` downloads its depots |
| **Get by depot** | an app id and one or more `depot:manifest` pairs, pasted straight in; runs `zaku getraw` with no lua, package or plan — the rawest route, for when you already hold the two numbers |
| **Fix sources** | a title's published fixes from lua.tools, Ryuu, HVAuto or CrakFiles — one tab each, one row per entry, and the obstacle on the entries this tool cannot use. Fetch queues the archive; Apply drops one you already have into a folder; under Ryuu, two buttons ask the service to generate one |
| **Games** | what `library.latest()` holds, with a **folder not there** marker — the library is a record of downloads, not a promise that they exist |
| **Runs** | every job, live, over SSE with a 4 s poll always running behind it |

### One tab, one view, and three controls that used to be missing

The page is six views -- **Get a game**, **Get by depot**, **A folder on
disk**, **Fix sources**, **Library**, **Runs** -- and each is the whole of what
it does. The tab you were last on is remembered per browser, so a reload lands
where you were.

Three controls were added, because each was a choice the command line never
received:

| control | what it was | what it is now |
|---|---|---|
| **target OS** | a select drawing the parser's `OS_CHOICES`, sending nothing | sent as `--os`, and only when you picked one, so the command's own default stands otherwise |
| **source** | a select drawing the provider list, sending nothing | sent as `--provider`; a provider that is not configured is listed, disabled, and marked |
| **allow it in a Steam library** | nothing at all | a checkbox that appears only when the folder you named would actually be refused |

The third one is asked by the server, not by the page: `/api/check-folder` runs
the same guard a run would, so a folder with a `steamapps` in it is reported as
a refusal wherever it sits on the disk, and an ordinary folder is not.

There is no one-button "download, patch and fix" *in this file*. It is
`zaku auto`, a real command that takes an id or a name, and this file starts it
— which is what keeps one pipeline rather than two that drift. See the section
above for why it was a `batch` call here once, and what the guard beside it
could not see.

### The fix panel, and the one thing it must never do

**Fix sources** asks one catalogue about one title and renders what comes back:
a row per entry, its build id, its host, its badges, and — on every entry this
tool cannot use — the sentence saying why. That sentence is computed by the
command (`_link_for_appid`'s `blocked()` is the union of *the archive is not a
zip* and *the host will not serve it*), carried in `--json` as `obstacle`, and
printed by the page verbatim. Nothing here decides that a rar is unusable; the
command says so and the page repeats it.

**A lookup cannot download.** The route is
`GET /api/fixes?game=<id or name>&source=<lua|ryuu|hvauto|crakfiles>`, and it
runs `zaku fixes <game> --json --dry-run` with that source's flag. The
rehearsal is what makes a GET safe to repeat: refreshing the panel, retyping the
name, switching tabs and coming back all cost one catalogue request and no
archive bytes. **Fetch is a queued job**, not a request the browser waits on,
and it is the only path that writes — which is why it has a bar and a log.

**Three of Ryuu's four endpoints are an ask, and the panel offers all three.**
`POST /api/ryuu/request` takes `{game, request, branch?}` and runs `zaku fixes
<game> --ryuu --ryuu-request update|game|branch --json`: one button asks for the
fix of the build Steam serves now, one asks for a title the catalogue does not
carry, one asks for a non-public branch to be packaged. It is a `POST` because it
costs something — a rate-limited allowance at Ryuu — so it happens when a button
is pressed and never as part of a lookup. The answer is the service's own
sentence, printed verbatim, and the asks are separate buttons rather than one
that guesses: the answer that most needs "add this title" is an error, not an
empty row list, and a button that decided from it would confidently offer the
wrong ask. The branch ask alone needs an argument, so it has a text field beside
it — disabled while the box is empty — and the route refuses a `branch` request
with no name rather than sending one nobody named.

**lua.tools is browsable without an account and fetchable with a pasted token.**
Its catalogue is public; its archive is not. So the panel carries a password
field: **four secrets, one route, one file each.** `POST /api/credential` takes
`{"service": ..., "value": ...}` and the value goes in the **body** and nowhere
else — not a query string (browser history, access logs), not a job's argv
(`ps`, and the job's own log). `/api/status` answers a list with a `ready`
boolean per secret and never a value, and every field is cleared on the way out
whatever the server said.

| service | stores | sent as | also supplied by |
|---|---|---|---|
| `lua` | the pasted lua.tools token | `Authorization: Bearer` | `ZY_FIXES_TOKEN`, a session |
| `ryuu_cookie` | Ryuu's session cookie | `Cookie` | — |
| `ryuu_key` | Ryuu's API key | `X-Auth-Key` | `ZY_RYUU_KEY` |
| `hubcap` | Hubcap's API key | `Authorization: Bearer` | `ZY_HUBCAP_KEY` |

**The environment wins over the file**, in every reader, so a row whose variable
is already exported says so and does not invite a paste that would be shadowed.
Each `Forget` removes that one file and nothing else: forgetting the pasted
lua.tools token leaves a signed-in session, and forgetting the Ryuu key leaves
the cookie, because those are two credentials with two lifetimes and one button
must not sign anybody out.

The rows are placed where the secret is used rather than in one "keys" panel.
`lua` sits under the lua.tools tab and `ryuu_cookie`/`ryuu_key` under the Ryuu
tab — the two link catalogues take nothing, so a box under either would be a
field that ignores what is typed into it. `hubcap` follows the *provider picker*
on the download panel, because hubcap is a manifest provider and not a fix
source at all; the page shows that row when, and only when, hubcap is the chosen
source. A Fetch with no credential is disabled with the reason
(*paste a lua.tools token above first*) rather than queued to fail.

**`ready` is not "works", and each row has a Test button that asks.** A key can
be present, outrank the file, and be dead — this machine's `ZY_HUBCAP_KEY` is set
and Hubcap answers `401 {"detail":"API key not found or expired"}`, so a panel
that stopped at "stored" would be vouching for a credential it had never asked
about. `POST /api/credential/test` spends exactly one request per service, the
cheapest that needs the credential and changes nothing:

| service | asked | good answer |
|---|---|---|
| `lua` | Supabase `/auth/v1/user` with the anon key and the bearer | 200 + the address on the account |
| `ryuu_cookie`, `ryuu_key` | the archive gate for app id 1, which is not a game | 404 `Game not found` — the gate opened on the *game*, not on you |
| `hubcap` | `/user/stats` | 200 + today's `used/limit` |

The page prints the service's own sentence and nothing of its own — no
"refused" prefix, because a probe that timed out was not refused. With nothing
stored, a probe returns *nothing to ask* without spending a request.

**A stored key has to be one the driver reads, or the field is theatre.**
`provider.Hubcap()` and `provider.Ryuu()` now compose `fixauth.hubcap_key()` /
`fixauth.ryuu_key()` — argument, then environment, then the file — which is why
the same paste makes `hubcap` report itself configured in the picker. Hubcap was
environment-only before this, so there was nowhere for a pasted key to go; that
is the check that goes red if the store stops being consulted.

**Fetch for lua.tools sends `--fetch --slot fix`.** Not `--fetch`: that one
downloads the build the fix was cut for and then applies the zip, which is right
in a terminal and wrong behind a button on one archive row — it would put a game
the operator never asked for into the queue. The slot narrows it to the archive
and stops, and a release with no archive slot gets no button at all. `--dry-run`
is checked before the token gate in that branch, so a rehearsal on a machine with
no account still prints the plan instead of refusing.

HVAuto is the other way round — a catalogue you can read and cannot fetch, so
its rows carry a Cloudflare obstacle and a disabled button.

The four tabs are drawn from `/api/status`, not from a list in the HTML, for the
reason the OS and provider pickers are: a tab naming a source the command has no
flag for is a button that dies in `parse_args`. Adding a fifth source to
`FIX_SOURCES` in `zaku_webapp.py` adds a tab, and `zaku_check` fails if the flag
it declares is not one the parser takes.

**Apply** is the other half, and it is `zaku fixapply`: a folder, an archive you
already have, and an optional fix id for the record. **Rehearse** sends
`--dry-run` through the same job, so the listing that comes back is the real
one rather than a second guess at what apply would do.

Loopback unless told otherwise, and it says so on startup when it is not. The
two dials that are not decoration: **ENERGY** is bytes/second and shows `--`
rather than `0 B/s` when nothing is downloading, because a patch has no rate
and `0` reads as a stall that is not happening; **RHYTHM** is running against
the cap, and the cap is the point — the tool runs **two at a time** because each
wants room for its own depot contents, so a queue of forty at 0% with no sign of
the cap would be telling you something false. **MOTION** is the current phase,
and the bar behind it is phase-weighted: it advances when the phase changes,
because most phases report no byte count at all.

A non-zero exit is a **failed** job, not a finished one. That is the single
most important thing the page has to get right and the port source had it wrong.

Set `ZAKU_TOKEN` for anything but loopback. It is sent as a bearer header, and
as a query parameter on the event stream only, because a browser's `EventSource`
cannot set a header — a credential in a URL, which lands in browser history. The
reason it is accepted rather than solved with cookie auth is in `DESIGN.md`.

### Where the page's downloads go, and how that is decided

`zaku web` writes where the config file says, which is what every other command
does. Getting there took two fixes, because two mechanisms had to be true at
once:

- `load_config` maps the config's `root` onto the dest **`out`**, and
  `build_parser` applies that default to every parser it builds — the top-level
  one and every parent from `shared()`, **not** a subparser created straight
  with `sub.add_parser`.
- `web` declared `--root`, a name the injection never uses, and was not
  registered in the list defaults are applied to.

It now inherits the `out` parent — which also brings `--max-running`, the cap the
**RHYTHM** dial reports — and is registered. The startup banner and
`/api/status` both show the root, so a disagreement would be visible rather than
silent.

**`zaku web` is exempt from the up-front `guard_destination`**, because it has
to be: on a machine whose config names a Steam library that check refused to
start the server, taking `scan` and `fix` and `crack` with it, and none of those
write a download. The guard still runs one level down — every job the page
starts is a real command with its own `Context.root` — so the refusal arrives as
a **failed job carrying its code**, which the page can show, rather than the
page not existing. `--allow-in-steam-library` is in the `auto` options for
exactly that reason.

## `zaku archive` — pack a patched game to send it on

```
zaku archive "C:\Games\Baba Is You"
zaku archive "C:\Games\Baba Is You" --format rar --zip D:\share\game.rar
zaku archive "C:\Games\Baba Is You" --add D:\readme.txt --add D:\Mods\HD --tag "[MINE]"
zaku archive --tools
```

`zaku crack` packages the **patch** — 1.3 MB, for somebody who already has the
game. This packages the **whole patched folder**, which is tens of gigabytes and
for somebody who does not.

**They are separate commands because a `--whole-game` flag would be a flag that
is either safe to send or impossible to.** One produces something you can put in
a message; the other produces something you cannot, and a control that means
both depending on a checkbox is a control whose meaning is in the checkbox.

| | |
|---|---|
| **Refuses an unpatched folder** | the journal is the test, not the contents: a folder with `steam_api64.dll` in it is not evidence, and plenty of unpatched games ship one |
| **7-Zip preferred, WinRAR second** | 7-Zip is free and its output opens anywhere a RAR does |
| **`--format` is a filter, not a hint** | asking for one that is not installed is **refused by name**, because `--format 7z` quietly producing a `.rar` is a wrong answer with nothing to show it |
| **`<Game Name> [ZAKURO].<ext>`, beside the folder** | inside it, the next run would pack the archive into itself. `--tag` replaces the tag |
| **`--add PATH`, up to five** | copies a file or folder into the game folder before packing, so it travels **inside** the archive. The copies stay in the folder afterwards, so a second run is a no-op |
| **`.zaku/` is kept** | the journal and the fix records say what was done to this folder and whether it is still there. A crack without its journal is a crack nobody can undo |
| **`.DepotDownloader/` is pruned in place** | not skipped afterwards — skipping still walks it, and a 70 GB folder costs the same traversal either way |
| **Never overwrites** | it is the one destructive thing here, and it would do it to a file named after a game |

**Extras travel in.** `--add` takes a file or a folder and copies it to the top
of the game folder under its own name — `--add D:\Mods\HD` lands as
`<game>\HD\`, contents and all — so what the archive holds is the game *and* the
things you wanted along. At most five, because the copies land loose in the
folder and an unbounded number of them would make the pack an unbounded copy
target. A missing extra refuses the run **before** it starts compressing, and an
extra that is already in place is left alone rather than copied again.

Measured on Baba Is You, app 736260: **6418 files, 121 MiB in, 86.5 MB out,
1.47:1**.

## `zaku upload` — send the archive somewhere

```
zaku upload "Baba Is You [ZAKURO].7z"
zaku upload game.zip --to fileditch,dropdrive
zaku upload game.zip --parallel 8
zaku archive "C:\Games\Baba Is You" --upload all
zaku upload --hosts
zaku upload --status --json
```

`zaku archive` makes a file whose only use is being sent, and this is the
sending. It streams the file — a game archive is tens of gigabytes and the
machine that just compressed it is the machine running this — to one or more
public hosts, and prints the links.

**Where a host hands out one URL per part, the parts go out together.**
DropDrive, VikingFile, FilesYard and Origrid plan the file into parts and answer
one address per part, so `--parallel` (default 4, ceiling 16) parts are in flight at
once and a 40 GB archive waits on its parts several at a time rather than one
after another. The parts are not buffered to get there — each streams from its
own handle, so four in flight costs four blocks of memory rather than four
parts — and the completion still names every part in file order, so a part that
finishes first is not a part the host files first. FileDitch and 0807 take a
single body and ignore the setting. `--parallel 1` sends the parts one at a
time, in order, for a host that objects to the concurrency; DropDrive's
`last=1` part is always sent alone, after the rest, because it is what tells the
node the file is finished.

| | |
|---|---|
| **FileDitch** | a raw `PUT`, the file as the body. Anonymous, no account, 150 GB |
| **0807** | one multipart `POST` with a proof-of-work attached. Anonymous 2 GB per POST; a partner token skips the proof-of-work |
| **DropDrive** | a session, one `POST` per part, then a `complete` call. Anonymous uploads need a proof-of-work; an account token skips it |
| **VikingFile** | a presigned part plan, one `PUT` per part, then a `complete` call. Anonymous, and it publishes no size limit — a declared 20 GB was planned as twenty parts of 1 GiB |
| **FilesYard** | the XFileSharing shape: an upload session, one `PUT` per 64 MB part straight to storage, then a `complete` call. An account key in `X-API-KEY`, and **no anonymous upload**; a single POST carries 95 MB, which is not an archive, so this takes the big-file flow |
| **Origrid** | a session, one `PUT` per presigned part straight to storage, then a `complete` call. An account key from its console's **API & Webhooks** page, sent as `Authorization: Bearer` or `X-API-Key`, and **no anonymous upload** |
| **Mocha** | **refused by name.** Its API docs are rendered in the browser rather than served and its upload endpoint answers `401` without an account, so there is no published request body to implement against |

**A failure is one host's, not the run's.** The reason to send to more than one
host is that one of them may be down; stopping at the first failure would undo
exactly that. Each is attempted, its answer is a row, and the exit code is `2`
if any of them failed.

**Two refusals happen before a socket opens**: a file over the host's limit
(the limit is in the message, rather than discovered after an hour at `413`),
and a host that is not one of them — `--to fileditchh` is refused and the
real keys are named, because uploading to FileDitch anyway is a wrong answer
that looks like a right one. `--dry-run` resolves the hosts and checks the
limits without sending anything.

**`--status` asks a watcher that is not this machine.** A host that refuses
*this* box — a Cloudflare interstitial, a region block, a stale DNS entry — is
indistinguishable from a host that is down, and the upload's own error cannot
tell them apart. `zaku upload --status` prints what `matchaup.my` last saw for
each host:

```
zaku upload --status
  .. ok  fileditch  up       https://new.fileditch.com
  ..     answered in 81 ms, checked 29m ago
  .. ok  0807       up       https://0807.st
  ..     answered in 814 ms, checked 29m ago
```

It is **one request for every host** — the feed is a single half-megabyte JSON
document — and it is **slow**: measured 5.9 s from here, and its own page warns
about it, which is why the fetch gets two minutes rather than an upload
operation's sixty seconds.

**`unknown` is a state of its own.** The feed's `logs` are a rolling thousand
checks covering about a day, and five of the hundred and one hosts it watches
had no row in it — so a host it has not reached, and a host it does not watch at
all, both come back `unknown` with the reason, never `down`. A feed that cannot
be read at all leaves every row `unknown` and exits `2`, so a script cannot read
"no data" as "all fine"; a host that is merely down exits `0` and says so,
because that is the answer to the question asked. `--status --json` is the same
rows as an object — `state`, `response_ms`, `age` and `reason` per host — for a
script that should not be parsing a table.

The token these hosts accept is read from `--token`, then
`$ZAKU_UPLOAD_TOKEN`, then the key the page's **Keys** view stored on this
machine (`fixauth.upload_token()` is the one reader, so a CLI run, a queued job
and the packaged app all find the same value), and written only into the
`Authorization` header — or, for VikingFile, its `user`
field, which is the only place its API takes an identity, and for FilesYard the
`X-API-KEY` header, because the XFileSharing family reads no bearer. **Never into
a URL**, which is FileDitch's own instruction about its login token and
FilesYard's about `?key=` reaching proxy logs.

**FilesYard has no anonymous upload**: its API is driven by a key from its own
API keys page, and without one the refusal says so before a socket opens. The
key needs no account beyond that — the free key is enough for the API calls, and
the account's own storage limits are whatever the plan says.

`archive --upload HOSTS` composes the two commands for the common case: pack,
then send what was packed, through this same uploader.

**Both front ends have a control for it, and it is one `KINDS` entry.**
`upload` is a kind whose subject is `file` — the target is the archive, not the
folder it was packed from — so the page draws its *Upload an archive* panel
(a path box, a hosts box, Rehearse and Upload) and the terminal draws an *upload
an archive* row from the same table. Neither spells the command out by hand, so
a kind the server cannot run cannot appear as a control. In the terminal: `e`
types the path, `enter` opens the flags (`--to`, `--dry-run`), `enter` queues it
— the same three keys as every other subject.

**`--token` is not one of the flags offered.** In `KINDS` it would become an
argument of a queued job, and a job's argv is kept in the queue and its log;
the environment variable is the way in from a browser, and `--token` from a
terminal.

## Batch


```
zaku batch apps.txt --max-running 3
zaku batch - --via app < wanted.txt
```

One app per line; `#` starts a comment. Names are looked up on the store, ids are
taken as ids. Duplicates are dropped with a warning â€” two jobs writing one
directory corrupts it.

Each app is independent: a refusal, an unknown id, a missing branch, a tool that
is not installed â€” each fails that app alone and the rest carry on. Progress is
one redrawn table (or, redirected to a file, one line per state change), and each
app's log is kept rather than interleaved â€” two downloads writing to one stream
produce a log in which no line can be attributed to a run. The log behind a
failure is printed once, at the end, under that app.

Exit codes are distinct, because a script needs to tell them apart: `0` all fine,
`2` something failed, `130` the batch was stopped.

## Tests

```
python selftest.py
```

482 checks, no network, no Steam login.

Everything that only calls a function is faked at the `urlopen` boundary. The
**drivers** cannot be tested that way â€” they build an argv, start a child
process, and read its stdout â€” so `fakestack.py` provides stand-in `steamcmd`
and `DepotDownloader` executables that speak the real command-line protocols:
`steamcmd` joins its argv and splits on `+`, prints banner noise before its
output, and answers a refusal with a zero exit code; `DepotDownloader` takes
`-depot`/`-manifest`/`-dir`, writes files, and exits non-zero for a manifest it
will not serve. The drivers are then run against them end to end, offline.

That is not scaffolding for its own sake. Six real bugs lived in the plumbing and
none of them were reachable from a unit test:

| bug | what it did |
|---|---|
| `subprocess.run(input=..., stdin=...)` | raised `ValueError` on **every authenticated call**; anonymous ones worked, so it looked like a login problem |
| `+app_info_print` sent as two argv items | steamcmd split it into `app_info_print` with no argument and answered usage text with **exit 0** |
| `--steamcmd` / `--depotdownloader` parsed and never passed on | the driver used whatever was on `PATH` instead |
| plan built from `AppInfo.depots` | a depot with two public manifests was fetched **twice** â€” old build, then current |
| cancel asked again *after* the run | a completed download was reported as cancelled |
| `log` sink captured on the child thread | a driver's watchdog logged to the terminal instead of the job's log, which looked like noise |
| `+login user pass` as three `+` items in `app_update` | steamcmd ran a bare `login` and waited on a prompt nobody was writing to â€” a hang, on a path the other steamcmd call got right |
| `find_extractor` returned the program *and* its flags, and `_extract` appended a second set | `unrar x -y x -y -o<dir> <archive>`: a differently-shaped request rather than an error, so it failed on 2 of the 3 fallbacks and looked intermittent |
| `tarfile.extractall(dest, filter="data")` | `TypeError` from inside the stdlib on Python 3.10/3.11, on a supported runtime, saying nothing about tar or SteamCMD |
| binary KeyValues decoded to `str` before walking | a real `config.vdf` holds raw little-endian ints, so the decode raised on the first `LastUpdated` and the file was unreadable |
| a binary KeyValues reader that returned only the tree | the caller never learned how far it had read, so each block was also re-read as a sibling of itself: `config.vdf` appeared to hold one depot where it holds thousands |

### `zaku onlinefix` — the prebuilt fix, without an archive in hand

```
zaku onlinefix "<game dir>"                     # search, download, unpack, install
zaku onlinefix --search "Dungeon Defenders"     # ranked matches; installs nothing
zaku onlinefix "<game dir>" --dry-run           # unpack and list what would be written
zaku onlinefix "<game dir>" --name "Title"      # when the folder is not named after it
zaku onlinefix "<game dir>" --keep fix.rar      # keep the downloaded archive
```

Translated from DepotDL's `OnlineFixService.cs` (Apache-2.0, 31 KB). It searches
online-fix.me, takes the best title match above 0.5 similarity, opens the game
page, follows the link labelled `Скачать фикс с сервера`, picks the archive out of
the uploads host, downloads it, unpacks it with the site's published password
(`online-fix.me`), removes a STAR emulator if one is there, copies the result into
the game folder, and writes `.onlinefix_applied`.

**It needs no browser.** The C# drives a headless Chromium because it clicks the
button by its text. Measured on 2026-10-23, the search results, game pages and
file host are server-rendered: the button is a plain `<a href>`, and the file
listing answers `urllib`. So there is no Chromium download, no Playwright and no
login step — three things the C# pays for and this does not.

The measurements that shaped it, because each one is a wrong answer avoided:

| Fact | What it changed |
|---|---|
| The site is `charset=windows-1251` | decoding as UTF-8 turns every link label into replacement characters, and a scraper then reports "no download button" |
| The GET search form is accepted and **ignored** | it answers with the latest articles, so a naive port installs whatever was published that week. The POST body is what filters |
| The uploads root holds the game archive; the fix is in `Fix Repair/` | the host says so itself when asked for the root file: *"You cannot download game files directly from the server."* Root-first would fetch 10 GB and then 403 |
| The listing sets `online_fix_auth`; the file is 401 without it, 403 with only a Referer | one cookie jar for the run, and the archive is fetched with the listing as its Referer |

`.rar` needs 7-Zip or WinRAR, located the way `zaku archive` locates them; `.zip`
goes through `zipfile`. With neither installed the command refuses by name rather
than failing halfway.

## `zaku auto` — download, patch and fix, in that order

```
zaku auto 4019220 --api-emulator --game-fixes
zaku auto "Hollow Knight" --dry-run
```

One app id **or game name** in, a game that runs without Steam on disk. Three
commands in a fixed order, and **the order is the content of the command**:

| | step | why there |
|---|---|---|
| 1 | `zaku get <appid> --out <root>` | the package's depots, fetched from the provider |
| 2 | `zaku fix <dest> --api-emulator` | answer the Steamworks API |
| 3 | `zaku fixapply <dest> --from <zip>` | the title's own fix, if it has one |

**Step 3 is last because a fix is a third party's answer to a problem that is
not Steam DRM** — OnlineFix, Rockstar, Ubisoft, voices38. It goes *on top of*
the emulator, not instead of it: our patch answers Steamworks, the fix supplies
what Steamworks never covered. LuaTools' own client draws the same line by
asking whether the game is installed (`CanDownloadFix => GameInstalled &&
!IsApplied`) while a `manifest` slot does not.

**It takes the package path, not the manifest path.** `zaku batch` is the other
way to do all three and it goes through manifests, which are anonymous — and an
anonymous manifest request for a title you do not own returns **401**. That is an
ownership check, reported per job, and it is the ceiling on `batch` for almost
everything you would type into this command. `zaku get` asks a provider for the
package by app id instead, and both provider keys are configured on this machine.

`--provider` is left unset by default, and that is deliberate rather than lazy:
`zaku get`'s own default is *the first configured of ryuu then hubcap*, so the
command inherits the CLI's precedence instead of re-deciding it. `zaku provider
list` prints each one's state and quota.

**Names work because `_appids_from` looks them up**, which is the same function
`zaku get` uses. An id is never searched for as a name, because a store search
for a numeric string returns unrelated games. The name is resolved *before* a
byte moves, which is the ordering rule the per-game-fixes half already had: ask
what a title has before deciding what to do about it.

**A fix that needs an account this machine has not got is a note, not a
failure.** No Ryuu credential means the lookup is skipped with a line saying so
and the run still exits 0 — the download and the patch are on disk and good, and
reporting exit 2 would tell a script the whole thing failed when the part that
failed was optional. `ryuufixes.for_appid` distinguishes "not on Ryuu" from
"Ryuu could not be reached", and only the first is a quiet note.

**A rehearsal runs steps 1 only and names the rest.** `--dry-run` resolves the
plan, which is the part that decides everything downstream, and then says what
it would patch and which fix it would apply. It does *not* hand the
not-yet-created destination to `zaku fix --dry-run`, because that command would
refuse the run and the rehearsal would report a failure for a step that was
never going to touch the disk.

### Why this is a command and not a sequence in the browser

It was an `auto` kind in `zaku_webapp.py` emitting `zaku batch <appid> --fix`.
`batch` reads its positional as a **file** of app ids, so every run died on
`cannot read the app list 4019220`, and the guard beside it compared three tokens
of argv and stayed green throughout.

`["batch", "4019220", "--fix"]` is a perfectly well-formed argv. A parser checks
that a command line is *shaped* right; it cannot check that the command means
the same thing by the string the page handed it. That is this repository's third
recorded instance of the same fault at a different altitude — `--slot`,
`--login`, then `batch.Options.extra` — and the first time what was dropped was
a **positional** rather than a flag.

So the composition lives in the command, beside `fixes --fetch`, which composes
the same way through `_sub_args`. The page starts a run and nothing else.

**Step 1 calls `fetch.run` directly rather than re-invoking `cmd_get`**, for one
reason: it needs the destination, and `cmd_get` does not return it. `fetch`
resolves it against `plan.installdir`, which is *not* `appinfo.destination` and
does not always give the same answer for the same app — so `outcome.dest` is
where the bytes actually went. Asking this command to recompute it would risk
pointing `fix` at a folder that was never written to.

## Design notes worth knowing before changing this

These are the decisions that are not obvious from the code, and most of them
exist because the obvious version is wrong.

**`-manifestfile` is single-valued, so a manifest-addressed download is one
process per depot.** DepotDownloader reads the flag once into one static field
and then applies that single file to every depot in its loop. Batching depots
that each have their own manifest file therefore feeds them all the first one:
every depot after the first is fetched against another depot's file list, the
tool exits 0, and the directory looks complete. `depotdownloader.download_depot`
is the unit of work and `download`'s multi-depot signature is kept only for the
paths that do not pass a manifest file, where each depot asks the CDN for its own
manifest by id and there is nothing to mix up.

**`-validate` is mandatory on a resume, not an optimisation.** With
`-manifestfile` the tool compares each file on disk against the manifest it was
just handed â€” the same manifest â€” so the comparison always matches and every
existing file is skipped. Without `-validate` a resumed run downloads nothing,
finds nothing wrong, and exits 0. Files are preallocated at full size, so "the
file exists" is not evidence of anything either.

**A depot key is what proves ownership, and there is no account check.**
DepotDownloader's anonymous path has no licence check in it at all; what it
cannot do without a key is decrypt a depot. So the two sources for keys â€” the
lua's `addappid(..., 1, "<key>")` and Steam's `config/config.vdf` â€” are not a
workaround for a login, they are the actual mechanism, and `zaku luatools` uses
them the way LuaTools does. The lua wins where they disagree, because the key in
the package is the one the package was built to be used with.

**A `.manifest` sidecar's name is checked against its contents before use.** Both
ids appear in the file's metadata as well as in its filename, so the comparison
is free. It catches a package that was renamed, mis-extracted or truncated â€” and
fetching a mismatched sidecar is not a failure, it is a successful download of a
build nobody asked for. Only four scalar fields are read out of the metadata
(depot id, manifest id, encrypted filenames, size on disk); the file list is
left to the tool that has to act on it, because two parsers of one format
disagree eventually and the disagreement would surface as a wrong file count
rather than as a parse error.

**`vdf.loads_binary` reads both dialects now, and `appinfo.py` still does not use
it on `appinfo.vdf`.** The stated reason used to be that supporting binary meant
a second parser â€” which stopped being true the moment `config.vdf` needed one.
The refusal now costs a real capability and buys nothing. `appinfo.vdf` is
skipped on its own merits: the authenticated `app_info_print` covers the same
ground in text, and the only thing wanted from the local cache â€” the app list â€”
Steam also writes in plain text elsewhere.

**A hostile `installdir` is refused, not rewritten.** It arrives from a remote
server and goes straight into a path. An earlier version took the last path
segment â€” also safe â€” and turned `../../etc` into a folder called `etc`: inside
the root, and named after something Steam never asked for. No real `installdir`
contains a separator, so a value that does is not a Steam value, and falling
back to `app_<id>` is both safe and honest.

**Downloaded archives are checked before they are unpacked.** The SteamCMD
tarball and the DepotDownloader zip both come over HTTP, and `extractall` will
happily follow `../../etc/cron.d/whatever`. Members are checked first and the
whole archive refused if one is wrong â€” an archive containing a traversal is
not an archive to be unpacking at all. Links, devices and setuid bits are refused
too; none has any business being in either tarball.

**The `.spans` sidecar is what makes resume honest.** A preallocated file is the
right size and entirely holes, so a run that trusts its own file size reports
success on nothing. This is not theoretical: it happened in the sibling tool
this downloader was ported from â€” 284 MB of zeros reported as 271.5 MB
downloaded, shipped, and deleted. Completed ranges are recorded as they are
confirmed, and resume asks the sidecar rather than the file. Overlapping records
are merged before they are counted, because summing lengths reads `0-399` plus
`200-599` as 800 bytes of a 600-byte stretch, and that number is what the
progress bar is drawn from.

**A rate-limited chunk is not a failed download.** Each span carries its own
budget, spends it only on attempts that produced *zero* bytes, and resumes from
wherever it got to. Progress forgives the count, so a slow but healthy span that
hiccups now and then never runs out of budget, while ten consecutive silent
failures means the host is not serving that slice at all.

**The log sink is thread-local.** Two downloads run at once and each keeps its
own log. A module-global handler sends whichever job installed last all of the
output, including from threads that never installed anything â€” and the lines
then look right while belonging to the wrong app, which is unrecoverable after
the fact. `jobs.JobManager` sets the sink once per worker thread.

**`SystemExit` is the channel for anything the user should read**, which makes it
a `BaseException`. Three places catch it deliberately and say why: `JobManager`
records it as the job's message rather than losing it to `except Exception`, and
`main` prints it as a sentence rather than a traceback. Every other handler in
the tree catches `BaseException` for the same reason.

**A refusal is a result, not an exception.** "Steam says this manifest is not
available to you" is the single most common outcome for a manifest this tool can
enumerate. Both drivers return it in a `refused` field and pass on steamcmd's own
wording, because paraphrasing the reason for a DRM refusal is exactly where
paraphrasing stops being useful.

**A `+command` and its arguments are one argv item.** SteamCMD joins its whole
argv and splits on `+`, so `+app_info_print 1145360` is one command while
`+app_info_print` `+1145360` is two â€” the first with no argument, which the real
tool answers with usage text and a *zero* exit code. It reads as a successful run
that returned no app info.

**A cancelled run is not a failed run.** And not a *completed* one either: a stop
requested a moment after the last byte landed does not retroactively cancel
anything, because in a batch that is the difference between "re-run these" and
"these are done". A run counts as cancelled only if the child was actually
interrupted.

**The log sink is thread-local, and a thread inherits nothing from its parent.**
Two downloads run at once and each keeps its own log; a module-global handler
sends whichever job installed last all of the output, including from threads that
never installed anything, and the lines then look right while belonging to the
wrong app. The same trap catches the *drivers'* own watchdog threads, which is
why the sink is captured on the parent (`log.capture_sink`) and applied on the
child (`log.using_sink`) rather than looked up from the wrong side.

**A `SystemExit` is the message, not an error to be decorated.** The batch report
shows the sentence Steam wrote, not `SystemExit: <sentence>` followed by a stack
trace â€” a traceback under a message that was already the answer buries the other
forty-nine outcomes. Anything that is *not* a `SystemExit` is a bug, and gets the
traceback.

**A UTF-8 BOM is stripped, not treated as content.** It is not whitespace to the
tokenizer, so without stripping it a manifest parses *successfully* into an empty
document â€” every field reads as zero and no error is raised anywhere. Found here
by a fixture written by PowerShell. `appinfo.InstalledApp.body_read` exists for
the same class of problem: an app whose id is known but whose body was not read is
reported as unreadable rather than as an app with no name and no depots.

**Only flags the binary actually has get sent.** DepotDownloaderMod's option list
was read out of DepotDownloaderMod.dll's own string table, and anything not in
it is dropped with a warning rather than passed. That is structural, not a
convention: an unrecognised option makes the tool print usage and exit non-zero,
which is indistinguishable from a download that failed. It is also how
-maxthreads was caught -- the docs left the question open, and the binary
contains -max-downloads and no -maxthreads at all.

**A .NET runtime is checked, because having it installed is not the same as
having the right one.** DepotDownloaderMod targets 
et9.0; a machine with .NET 8
has everything installed and still cannot run it, and what it prints in that case
is a page of apphost framework text that reads like a broken download. The check
uses dotnet --list-runtimes rather than --version, because --version
answers for the SDK and a runtime-only install -- enough to run the tool, and
what most people have -- reports it as a load failure.

**Cancel is a flag, not a signal.** Ctrl-C sets an event that is polled at each
phase boundary and between downloader output lines, so a stop during a
three-hour download takes effect at the next boundary rather than killing a
subprocess mid-write and leaving its state to recover from. A second Ctrl-C gives
up immediately.

## Layout

```
zakuro_cli.py       CLI, the stage machine, config loading
batch.py            the job queue, the live table, the run report
appinfo.py          depots, branches, manifests; appmanifest_*.acf
vdf.py              Valve's KeyValues, text and binary
luatools.py         a stplug-in lua -> depot keys, manifests, names
manifest.py         a .manifest sidecar's header, checked against its name
depotkeys.py        depot keys, from the lua, and from a config.vdf you name
steamapi.py         app id <-> name, from the public store
probe.py            which app is this folder
steamcmd.py         the SteamCMD driver
steamcmd_pics.py    app info over PICS, anonymously, when steamcmd is absent
depotdownloader.py  the DepotDownloader driver, one depot per process
tools.py            locating, installing and reporting on both
parallel.py         resumable ranged HTTP fetch (ported; see its docstring)
jobs.py             job model, thread-local log binding, the queue
log.py              output, three levels, thread-local sink
fakestack.py        stand-in steamcmd and DepotDownloader, for the tests
selftest.py         482 offline checks
testserver.py       a local HTTP host in both of its moods

--- the appid path (zaku get) ---

provider.py         where a lua + .manifest package comes from
plan.py             depots, manifests, keys, all decided before anything moves
keys.py             which key to use, and whether to trust it
cdn.py              manifest fetch, parse and cache; AES-256; the on-disk census
entitlement.py      one key off a live Steam install you name (off by default)
acf.py              opt-in library registration
fetch.py            the get command: order of operations, and the report
aes_check.py        47 AES/format known-answer checks
manifest_check.py   48 checks against two real depot manifests, one with
                    plaintext filenames and one with encrypted
zaku_check.py       2179 checks over the modules above. It **runs** aes_check,
                    prep_check, pics_check, fixes_check and buildinfo_check itself --
                    the line here used to say it did not, which was the opposite of
                    the truth and had been for a while.
real_658621.manifest  a fixture: a real manifest, so the parser is checked
                    against Steam's output rather than against its own author
real_ryuu_catalogue.json  a fixture: the whole `/files/fixes.json` body, recorded
                    2026-10-23 -- 512 games, 520 fixes. `fixes_check` parses all
                    of it, because a three-entry slice cannot tell a parser
                    change from a coincidence.
real_fixes_2161700.json  a fixture: a real `/api/denuvo/fixes?appid=2161700`
                    body, recorded 2026-10-22. `buildinfo_check._recorded_fixes`
                    parses it and parameterises the app id and the two catalogue
                    filenames; fifteen `--fetch` checks that used to call the
                    service for this input were red on a clean tree without a
                    lua.tools credential, which stopped `_redability.py` at its
                    baseline gate (CHANGELOG 2026-10-22).
real_4019221.manifest  the second fixture, and the reason there is one:
                    every manifest measured before it had *plaintext* filenames,
                    so nothing could tell that `parse_manifest` guessed whether to
                    decrypt instead of reading the flag. It did, and the guess
                    handed back 288 ciphertext paths on a complete download
                    (CHANGELOG `b278ba2`).
verify_depot.py     audit a downloaded directory against a package's manifests,
                    trusting nothing the downloader said about it
prep.py             what a downloaded game folder needs before it will run:
                    SteamStub detection, Steamworks-API and steamclient imports,
                    and PE import/export parsing
prep_check.py       58 checks over prep, mostly against synthetic PEs, because
                    the positive path needs a packed binary and there are none
                    to hand
probe_flag0.py      the flag test: needs a provider key, no download
zaku_scratch.py     one temporary directory per run, removed at the end. Every
                    check suite builds fixtures under this; without it a single
                    `zaku_check.py` left 587 directories and 219 MB in %TEMP%,
                    and %TEMP% had reached 402,878 top-level entries

--- the crack (zaku fix) ---

safepath.py         where a write is allowed: containment by resolved path,
                    and every write in the patch half goes through it
fix.py              the patch half as a function: Options/Outcome/game/many,
                    the contract a UI drives (mirrors fetch.py)
gamedirs.py         which directories to act on: a list, a library root, and the
                    two shapes that must never become two jobs on one game
goldberg.py         put gbe_fork in a game: replace steam_api, or deploy the
                    proxy path beside the executable; write steam_settings; and
                    a journal so restore is exact
steamless_unpack.py drive the vendored Steamless CLI; success is decided by
                    re-detecting, not by a file appearing
fixjournal.py       what fix changed, shared by both, so restore is exact
crackzip.py         the patch as a zip: the inverse of the journal, plus a
                    manifest of what it displaces
engines.py          where the four engines live, and whether they are whole:
                    Steamless, gbe_fork, coldloader-proxy, and our own coldloader
loader/coldloader.c our loader: sets the appid, loads the emulated client, logs
                    what it did. Built by loader/build.py
loader/build.py     builds it for both architectures into vendor/loader/
vendor/steamless/   Steamless.CLI.exe + Plugins/  (1.7 MiB)
vendor/gbe_fork/    steam_api*.dll + steam_settings/ template  (46.0 MiB)
vendor/coldloader_proxy/  the proxy, one binary for winmm and version  (242 KiB)
vendor/loader/      our built coldloader, x86 and x64  (188 KiB)
```

### Tests

```
python selftest.py       # 482 checks, the original suite
python zaku_check.py     # 2179 checks over provider/plan/keys/cdn/acf/fetch/prep/fix/web
python aes_check.py      #  47 checks, AES against the FIPS-197 vectors
python manifest_check.py #  48 checks against two real manifests
python textual_check.py  #  33 checks, the terminal front end; needs `textual` installed
python buildinfo_check.py# 187 checks over the build record
python prep_check.py     #  58 checks, mostly synthetic PEs
python _redability.py    # 368 mutations, each shown to turn a check red
python _redability.py --jobs 8   # the same sweep, eight at a time, about an hour
python zaku_scratch.py   # the residue sweep: leftover temp entries, exit 1 if any
```

**2694 distinct checks across the suites above; 2742 with `manifest_check`.**
`zaku_check` calls `aes_check.run()`, `prep_check.run()`, `fixes_check._checks()`
and `buildinfo_check._checks()` itself from its own `run()`, so those 47 (aes),
58 (prep), 56 (pics), 206 (fixes) and 187 (buildinfo) are **already inside the
2179** — adding them again is what made the previous `1679` wrong. Only
`manifest_check` is
genuinely additional. (These figures are read off the **2026-11-15** runs; `zaku_check` gained 86
since 2026-11-03, from the six survivor fixes the first full parallel sweep turned
up, and mutations went 354 -> 368. Of the 1848 read on 2026-10-25, the last
twenty-two are `_webapp_checks`', for the fix panel, `/api/fixes` and the four
credentials — six for the four-source panel, sixteen for the credential rows, the
Test probe and the Fetch that spends them; before them the 41
`_link_checks` the HVAuto and CrakFiles catalogues added -- and before those the
ManifestHub corroboration work and its 25 offline `_keypool_checks`, then the
Ryuu JSON switch, whose 25 page-parser checks became 22 catalogue checks, then
18 for Ryuu's API key -- 206 in `fixes_check` now, measured by calling
`_checks` on its own -- and then 15 for the completed-depot
checkpoint and 11 for the stall watch, 1 for the fixture-sibling guard and 2 for the
residue sweep that found the ten `prep-check-*` directories a `zaku*` glob missed. The `2091`/`2139` this block carried before
that were the 2026-10-21 figures and had aged by **72** checks, 71 in `zaku_check`
and one in `prep_check`.)

Both numbers are in these docs deliberately, because a total is only meaningful
next to what it totals — 628 + 61 + 477 was quoted as "1261" for a while, which is
the five-suite figure, with no indication that a different set was being
counted. The totals have since been wrong three more times for the other reason, a
figure carried forward rather than read off a run; and once, on 2026-10-16, for a
third: **not written down at all** after the previous session, so 37 of the 52
missing checks were never added up anywhere. The per-suite numbers sit beside it
so the total can be checked instead of trusted, and the line carries the date it
was read.

The suites are offline: no Steam login, no child process against a real download.
`zaku_check.py` does read the vendored binaries under `vendor/` — it asserts the
Steamless CLI, the gbe_fork DLLs, the proxy and our own loader are present and
whole — so it wants a checkout rather than a bare source tree. Nothing is ever
*run* from there.

**That sentence was false for `_redability.py` until 2026-10-24.** Its baseline
went to the live services — a store search from three seams, the 564 KB
`listings()` catalogue from `buildinfo_check`'s fetch harnesses, the lua.tools and
hubcap endpoints — **67 requests, 17 distinct URLs, all under a 20-second
timeout**. Where the network answers that is 61 s and green; where it blackholes,
67 × 20 s is past the driver's own 600 s child timeout and the sweep dies at the
gate. `_redability._offline()` now refuses every non-loopback request and prints
how many it refused: the baseline is **1375 checks, 0 failed, ~55 s, 58 refused
(18 distinct)**, and stays at 52.5 s with the resolver made slow. Loopback is let
through, because the web seam serves its own page on 127.0.0.1 and that is the
thing under test rather than a dependency.

The full sweep is therefore bounded, not hung: **368 mutations × ~55 s ≈ 5.6
hours** in one process, so it is a background run. `--only` remains the thing a
commit needs.

**`--jobs N` measures N of them at once, and the copies are the whole reason it
is safe.** A mutation edits a module in place and the measuring child imports
it, so two mutations in one tree at the same time means one of them is measured
against the other's edit — a verdict about a tree that never existed, and much
harder to see than a crash. `--jobs` therefore builds N throwaway copies of the
directory under `%TEMP%` (sources copied, everything else hard-linked where the
volume allows, so the 220 MB fixture zip is not duplicated) and runs one child
per copy on a strided share of the list. The copies cost about 4 MB each and buy
two things: the arithmetic is N times the throughput, and **the real tree is not
written at all while a parallel sweep runs** — a kill costs the copies and not a
marker in `zaku/`. `--slice i/N` is the child half of that and is not meant to be
typed by hand. Measured on 2026-11-14: **368 mutations in 72 minutes at
`--jobs 8`**, against 5.6 hours serially. **362 of the 368 went red in that one
run**; the six it turned up were red at `--only` after the fixes, so all 368 are
red as of that date, but not from a single pass.

`verify_depot.py` is not a test but the audit that makes the others mean
something. Give it the package, and it checks **every depot in it**:

```
python verify_depot.py "<out>/A Date with Death" --package 2415010.zip
```

Without `--package` it falls back to the bundled 658621 fixture, which is what
the one-depot form does:

```
python verify_depot.py "<out>/Wonderful Everyday Down the Rabbit-Hole"
```

It SHA-1s every entry against `sha_content` and exits non-zero on any mismatch.
A depot with no sidecar in the package is reported as unverified rather than
skipped, because a silent skip reads exactly like a pass. Checked against a real
3,413,024,490-byte depot (39/39) and against a copy with one byte of `sysprg.arc`
flipped (38/39, exit 1) â€” which is the failure a size check cannot see and the
reason `-validate` is on by default.

Two things a Steam manifest contains that a file listing does not, both of which
this audit has to get right or it invents failures:

- **A zero-length `FileMapping` is a directory**, not an empty file. Steam lists
  every directory in a depot â€” down to the intermediate ones holding nothing â€”
  with `cb_original` 0 and the SHA-1 of no bytes. That is 226 of depot 2415011's
  4,417 entries. `cdn.census_entry` is the single implementation of the rule, and
  both `cdn.tally` and this audit go through it, because they answer the same
  question and `fetch.py` marks a depot failed when `tally` disagrees with disk.
- **Which `addappid` names the app is not a rule.** Some luas are written
  app-first and some depot-first; Morrenus/ManifestHub3 write depot-first. Take
  the first `addappid` as the app â€” which is what `luatools` used to do â€” and on
  2415010's package it makes depot 2415011 the app, drops that depot's own key
  line, and leaves the largest depot in the package unkeyed and blocked. Every
  caller knows the app id, so it is passed in and the guess is only a fallback.

  **Where the caller does not know, the filename does.** Passing the appid through
  the CLI fixed the plumbing and left `zaku luatools <file>.lua` with no `--app`
  still wrong, because nothing told the parser anything. LuaTools names a package
  `<appid>.lua` â€” that is where the zip it serves got its name â€” so a purely
  numeric stem is the app id by convention, used only when the caller passed
  nothing and the guess would otherwise be taken. A stem that is not a number
  changes nothing. App 3768760's package is the case: depot `3768761` listed
  first, app `3768760` second, so the guess named the depot, discarded the key
  sitting in the same file, and printed `1 depot(s) have no key from the lua` for
  a 53.36 GiB depot whose only purpose is to carry one.

All offline. `zaku_check.py` uses the real 658620 package as a fixture where it
helps, because it is the case the whole `keys.py` design exists for: a lua whose
only 64-hex argument carries flag `0`, next to a 3.4 GB manifest. A synthetic
fixture would have been built to pass.

`manifest_check.py` exists because of a specific failure. `cdn.py`'s payload
parser was written from an assumed schema and shipped with three defects that a
synthetic fixture could not catch and a synthetic fixture would have hidden:

- the whole-file SHA-1 was never read, so `sha_content` was always empty and
  `_verify` returned `False` for every file â€” every resume would have
  re-downloaded the whole depot
- chunks were read from field 4, which is `sha_filename`, rather than field 6
- chunks were returned in manifest order, when Steam writes them by hash. The
  real 260 MB file lists offsets 193986560, 199229440, 202375168, 153092096 in
  that order. Assembling in that order produces a file of exactly the right
  length that hashes to nothing

The field numbers are now read from SteamKit's generated
`ContentManifestPayload` schema rather than assumed, and checked against
`real_658621.manifest`: 39 files, 3,413,024,490 bytes, every file's chunks
tiling it from 0 to its declared size.

`probe_flag0.py` is the exception â€” it needs a provider key, and it settles
whether a flag-`0` value is a depot key by decrypting real manifests. It
downloads nothing:

```
ZY_RYUU_KEY=... python probe_flag0.py
```

`parallel.py` is a port of the sibling tool's downloader and is kept as its own
copy rather than imported, because the two are separate programs. It is not the
main path here â€” Steam's CDN is fetched by SteamCMD and DepotDownloader, which
handle authentication and chunk reassembly properly â€” and it is kept because a
resumable downloader that survives a bad host is worth having in the toolbox even
when the main path does not need it.

## Backlog

Known gaps, with what has already been established about each — so the next
person starts from the finding rather than re-deriving it.

### `zaku verify` needs steamcmd it did not use — **done, 2026-10-19**

Found while running `zaku verify 736260`, and left unfixed on purpose. What is
established already, so nobody re-derives it:

**`cmd_verify` calls `load_appinfo` unconditionally, and that is its only
steamcmd dependency — but everything the call is used for is discarded
afterwards.**

| the call is used for | then |
|---|---|
| `info.depots` → `build_plan` → `chosen` | `from_record = buildinfo.find_depots(recorded)` **replaces** `chosen` with the pairs out of the folder's own `Zakuinfo.txt` |
| `info.installdir` / `info.name` → derived `dest` | `_find_build_record` **searches** for the real folder and returns it |
| `info.depots`, once more | only to note "the store now ships a different manifest", which is information rather than input |

The command's own docstring says it: *checks the build the folder holds, not the
build the store ships … the depot/manifest pairs in [the record] are what get
verified.* So app info is a prefetch whose result is thrown away **in precisely
the case the command exists for**, and a folder carrying its own record can be
verified with no steamcmd at all.

**The fix, in the order the command already documents**

1. Resolve the appid, then run `_find_build_record` **first**. Its three-way
   search needs no app info: `--folder`, the derived dest, and one level under
   `--out` matched on the appid *recorded inside* each file.
2. A record found and no `--depot-ids`/`--skip-depot` given → verify from the
   record and **skip `load_appinfo` entirely**, saying so.
3. Load app info only where it decides something: no record found, explicit depots
   given, or `--public`.
4. The "store now ships a different manifest" note becomes best-effort —
   suppressed when app info is unavailable, not an error.

This also lines up with `zaku get`, whose `use_app_info` already defaults to
`False`, and with the same reasoning `cmd_luatools` uses.

**Separately, and not to be conflated with the above: the steamcmd on this
machine is a *Linux* build.** `~/.local/share/zakuro-cli/steamcmd` holds
`steamcmd.sh` and a `linux32/steamcmd` whose first four bytes are ELF, and there
is no `steamcmd.exe` anywhere. `steamcmd.py` now refuses by name and names every
place it looked — see the `WinError 193` entry in `CHANGELOG.md` — which is the
reporting fixed and the search fixed, **not** the command made to work. Before
installing anything, it is worth working out why a Linux build landed on a
Windows host; `zaku steamcmd install` exists and repeating the mistake is the
likely outcome.

**Fixed 2026-10-21: the install half.** `zaku tools install` now fetches
Valve's Windows `steamcmd.zip` on a Windows host -- the Linux tarball only on
POSIX -- and checks the extracted binary by its signature (a PE here, an ELF
there) before the install is called done, so a Linux build cannot be installed
on this machine again. `steamcmd_installed()` asks for the platform's own
binary name, so a correct Windows install is recognised instead of being
re-fetched forever, which is what the old `steamcmd.sh`-only test did here.
The paragraph above is history: it says the search and the refusal were fixed
on 2026-10-15 and the install was not, which was true until this.

**Nothing regressed here, and nothing was exercised.** `steamcmd.py` has had two
commits ever — the original and the 2026-10-15 fix — so the unconditional call
predates all of this. `verify` became a page button in `2df20b7`, this session,
so there is no earlier UI run. And the download path that *is* proven here,
`zaku get 4019220 --provider`, never touches steamcmd at all.

**Fixed 2026-10-19, exactly as steps 1–4 above.** `cmd_verify` now resolves the
appid, runs `_find_build_record` first with the `app_<id>` fallback name, and
builds `chosen` from the folder's own record when one is found and no explicit
depots are named — `load_appinfo` is reached only when no record is found, when
`--depot-ids`/`--skip-depot` is given, or when `--public` asks for the
store-moved-on comparison. `--public` is a new flag on `verify`; the comparison
note is computed whenever app info was loaded and suppressed, not raised, when it
cannot be read. `ctx.emit` gained `from_record` and `store_compared`.

Proved in `zaku_check.py`'s `_verify_checks` (six checks, its own `_redability.py`
seam) by **instrumenting `load_appinfo` to raise and driving the real command
through `main(argv)`**: a folder carrying its own record verifies with the call
never made, `--public` and `--depot-ids` each put the dependency back, and the
depots verified are the ones the record names against the folder it was found in.
The revert mutation (`plan.py`-style: `if not use_record:` → `if True:`) turns
those checks red. The unrelated Linux-steamcmd observation below still stands —
this makes the command work *without* steamcmd for the record case, it does not
fix the missing Windows `steamcmd.exe`.

---

### Open bugs, 2026-10-12

Carried from the work in `7932326`, `9080757`, `fdf03e0`, `8e3f5cd`, `25c8386`.

**A killed `_redability.py` run leaves the tree dirty.** The driver restores each
mutation in a `finally` and verifies the restore, which is the right shape, but a
process killed mid-run never reaches the `finally`. It happened: a run stopped at
the 120 s tool timeout left `record.files = landed` deleted from `fixapply.py`,
and the next `zaku_check` reported two `fixapply` failures unrelated to the code
under test. Found with `git diff`. The fix is a `.zaku-red` marker written before
each edit, carrying the original text, and removed after a verified restore — so
an abandoned mutation is repaired rather than silently measured. **The full run
exceeds any tool timeout**, so it needs a filter or a background run, or this
keeps happening.

> **Updated 2026-10-24.** The marker, the replay pass and `--only` have all
> landed, and the reason the run kept being killed at the gate is now known and
> fixed: its baseline was making 67 live requests with 20-second timeouts, so a
> slow network read as a hang. See § Tests above. A full sweep is ~4.6 hours by
> measurement (301 × ~55 s), not by estimate.

**`zaku config --init` wrote into the real `%APPDATA%` during a manual test.**
The file was removed and the checks now use `ZAKURO_CONFIG_HOME` throughout, but a
command whose default target is the user's real config directory should default to
an override when tested.

### The desktop/web UI — built, with one thing left

`zaku web` serves it; `zaku-ui.cmd` opens it. `DESIGN.md` is the design of
record and says which of its own claims turned out wrong.

**It drives the CLI, not the library.** Every run is an argv handed to
`zakuro_cli.main`, so there is one pipeline rather than two that drift and the
file contains no pipeline logic. The kinds on offer:

| kind | command | target |
|---|---|---|
| `scan` | `zaku scan` | a folder |
| `fix` | `zaku fix` | a folder |
| `crack` | `zaku crack` | a folder |
| `archive` | `zaku archive` | a folder |
| `verify` | `zaku verify` | an app id |
| `luatools` | `zaku luatools` | a `.lua`, `.manifest` or `<appid>.zip` |
| `auto` | `zaku auto` | an app id, or a game name |

`auto` is the whole pipeline for one app id **or game name** — resolve, download
the package, patch, then apply the title's own fix — and it is one command rather
than a sequence the page holds. The box on the page takes one id or name per line
and queues one job for each, so every title shows its own progress and stops on
its own. **What separates one target from the next is the server's rule, not the
page's** — `zaku_webapp.split_targets`, asked through `/api/targets`: a comma, a
semicolon or a line break always splits, a space only between app ids, so
`Hollow Knight` is one title while `4019220 4783782` is two runs.

A package is dropped onto the page or chosen with a file picker. It is posted
raw with its name in the query string — no multipart parser, because a package
is kilobytes — and lands in `<root>/packages/`, not in a temp directory, since
it is the thing you gave us rather than scratch.

A folder the library has never seen can be named by hand: a path box beside the
game list takes a directory, and Scan / Fix / Pack / Add all act on it. **Add**
remembers it, which is the other half — the library is a record of what this
machine *fetched*, so a game that was already on disk was invisible to the panel
until there was a way to say so. That was shipped on 2026-10-15, and this entry
used to list it as the first thing the page could not do.

**The archiver shipped the same day**, and this entry used to describe it as not
existing. `zaku archive` packs the whole patched folder; the Pack button beside
the path box runs it. The page carries the two pack-only controls the command
has: a text area of files or folders to carry in (one path per line, sent as one
`--add` each) and a tag box that replaces the `[ZAKURO]` on the name. Both the
folder panel and the Games panel have them, because a Pack can be started
from either.

**All three `auto` options have controls, and this passage used to say they did
not** (`PLAN.md` §4 carries the correction). `--os` and `--provider` are selects
filled from `/api/status`, and `#allow-lib-label` is a checkbox shown **only
when `/api/check-folder` says the named folder would be refused** — a control
that is always present for a condition that is usually false is a control the
operator learns to ignore. `_web_page_checks` holds all three, and holds them as
pairs: each needs its element *and* the JS line that sends it, because an
element with no reader is a picture of a control.

Also undecided, and deliberately: `.desktop` is for a Linux host and this is
Windows; the token travels as `?token=` on the event stream because an
`EventSource` cannot send a header, and the cost of that is recorded in
`DESIGN.md` rather than left to be found.

### Achievements

**Not started, and the design that was here is wrong.** Kept, because the
reasoning about what is *not* blocked is sound and a wrong plan deleted is a
wrong plan re-derived.

What is known, from `1481080` / DRAMAtical Murder:

| piece | source | needs a Steam Web API key? |
|---|---|---|
| achievement **API names** | ASCII string literals in the game exe - `ACH_1` . `ACH_18`, found next to `Steam::Achievement '%s' unlocked!` | **no** |
| display names / descriptions | SteamDB, or the Web API | no (a scrape) |
| **icons** | Steam CDN, keyed by the API's icon hashes | **yes** |

So a name-only `steam_settings/achievements.json` is fully achievable offline, and
the icons are the only genuinely gated piece - depot `1481081` does not contain
them, so a reference patch that shipped real art had to fetch it from outside.

Two things that make this the right shape to build later:

- **No key is needed for the functional part.** How CODEX/PLAZA/RELOADED manage
  without one is that the *game* already knows its own achievement names - it
  calls `ISteamUserStats::SetAchievement("ACH_1")`, and the emulator just records
  what it is handed. SteamDB is only consulted by whoever wants to read the
  result, not by the crack.
- **RUNE/Sovereign uses the same model**: its `[Achievements]` section in
  `SOVEREIGN.ini` is a plain name list, and the overlay says *"This game has no
  [Achievements] section in its SOVEREIGN.ini"* when it is absent. Goldberg's
  `achievements.json` is the direct analogue.

**What app 4019220 does to this, 2026-08.** Both halves of the name scan fail on
the second title, and it is a Unity/Mono game using Steamworks.NET:

- **Not one of its 32 names matches `ACH_\d+`.** `SOVEREIGN.ini` carries
  `VIVIAN_CAMPAIGN`, `MAX_QUALITY`, `PIGEON_QUESTS`, `TRIM`, `COST` and 27 more.
  The caveat above predicted exactly this.
- **Not one of them is in the game executable.** They are in
  `Dressmaker_Data\Managed\Assembly-CSharp.dll` and `resources.assets`. Scanning
  the exe finds nothing, and scanning the assembly finds the strings without
  knowing which are achievements.

So "ASCII literals in the game exe" is aimed at the wrong *file* for the whole
Unity catalogue, before the name pattern is even considered. What replaces it is
a decision, not an implementation: parse managed IL call sites
(`MemberRef` named `SetAchievement`, take the `ldstr` operands of its callers),
or ask SteamDB by appid, or both with a loud refusal when neither yields
anything. The first is exact but needs a .NET metadata and IL reader; the second
is a small scrape.

**The free route is closed.** "Patch with no `achievements.json`, run the game
once, record what it asked for" was the cheapest design and it does not exist:
this build of gbe_fork does not log at all - no `steam_log.txt`, no environment
variable in either DLL, nothing in `configs.main.ini`, and no dump knob. There
is nothing to read. Checked before designing around it.

**Constraints for whatever replaces this.** Never overwrite an existing
`achievements.json`. **Never report success on an empty list** - zero names is a
refusal with its reason, not a pass. Report the count and print the names.

Ground truth is on disk and free:
`C:\Users\Mfree\Downloads\Dressmaker\Dressmaker\SOVEREIGN.ini` - 32 names, each
with a display name, a real description, a `hidden` flag and a global percentage,
plus 32 icon `.jpg`s beside it. `displayName` and `description` are therefore
**not** unobtainable; the earlier note that they should be left empty rather
than invented was right only because one title was known.

### The ColdClient apply mode — **done, 2026-10-08**

It was "detection only, the driving code is missing" for as long as there was
nothing to drive. It is now the proxy path: `prep.proxy_target` reads the
deployment name from the executable, `engines` refuses a proxy that would not
forward what the local `System32` exports, `goldberg.apply_proxy` deploys it
beside the executable, and `loader/coldloader.c` loads the emulated client once the
proxy is there. Proven end to end on `BGI.exe` — see *Two deployments* above.

What is still open is the part that was always uncertain: whether the two HKCU
values upstream coldloader writes are load-bearing. They are **not**, for this
title — nothing wrote one, the client loaded and the game ran — so the watchdog
that undoes them was never built.

### Terminal UI (shino) — **done 2026-10-27**, in `zaku_tui.py`

**The estimate was wrong in one direction and right in another.** It said "1–2
days (`curses` or `rich`) plus a dependency either way"; the dependency was the
part that had to be abandoned — `curses` is not on Windows and `rich` is a package
this repo does not take — so the renderer is ANSI plus `ctypes` for VT, and it is
one file. What it does cost is the one thing `curses` would have given for free:
every width, every wrap and every box edge is arithmetic that a test has to pin,
which is why `zaku_check` measures the frame at seven sizes instead of trusting
the layout to look right.

**Not built, deliberately:** half-block cover art (`▀` fg/bg, two pixels per cell)
needs a JPEG decoder, which is a dependency. Native file dialogs are the same
story. Mouse hit-testing is a console-mode feature that does not exist on every
terminal it would have to run in. The wordmark, the gradient, the intro, the
per-stage frame rates and the 52x14 compact mode are all in.

Licence: Shino is AGPL-3.0. The shapes above are facts and can be reimplemented;
pasting `renderGradientText` or `thumbnailLines` verbatim would make this repo a
derivative work.

**A later pass made it the page's equal rather than a subset of it.** The first
version could start one run and watch it; the browser could ask four catalogues
what they publish, see the whole queue, stop everything, remember a folder the
library had never seen, and hold the four credentials the fix tabs need. All of
that is here now, as four views on `tab` -- `sources` (Get, By depot, A folder on
disk and Library, which are one question), `fixes`, `runs`, `creds`:

| The page | The terminal |
|---|---|
| "Run them all" over the id box | one job per target, split by `zaku_webapp.split_targets` -- the same function the page now asks through `/api/targets`, so a name with a space stays one title in both and `4019220 4783782` is two runs in both |
| the Runs tab | the queue, newest first, fed by the same stream the page reads -- and under the rows, the selected run's last six log lines, which is the page's per-card log tail: `enter` opens a run, `x` stops one, `s` stops everything, `c` clears what finished |
| Get a game, Get by depot, A package, A folder on disk | four rows at the top of `sources`, labelled with the page's own words -- `download a game` is the Get box, and the library sits under them as history |
| Fix sources | the same lookup (`zaku fixes <game> --json --dry-run` with the source's flag), the same rows with the command's own obstacle, Fetch as a job, and Ryuu's three asks under its tab with the branch field |
| the credential rows | `enter` pastes, `v` spends the one request that says whether it works, `d` forgets; the field draws bullets, because a terminal has no password input |
| the folder box and its guard | `--out` is editable, and a folder the guard refuses says so before the run rather than after it |
| Add to the library | an extra row on a folder, and the rule moved onto `Server.add_library` so the route and the terminal ask one function |

**Three things are asked off the drawing thread**, which is the difference
between a front end and a hang: a catalogue lookup, a credential test and a Ryuu
request each wait on a service, so they run as an `Ask` -- a thread, and an answer
`poll` takes when it is there. Writing is never an `Ask`: a fetch, an apply and a
scan are jobs, with a bar and a log.

**And the queue is streamed to it, not re-read by it.** The runs view used to
re-read every job on a 400 ms clock, which showed what the queue had looked like
at the last tick: a line that landed a millisecond after one reading waited out
the tick to be drawn, and a run that finished in between was drawn as still
running. The page had never worked that way -- `/api/jobs/<id>/events` holds a
request open and pushes a snapshot when the job moves -- so the reading moved into
`jobs.stream`, and both front ends take it: the route writes each snapshot to the
socket, the terminal's `JobStream` republishes it and the frame draws it. A line
now reaches either screen in about a millisecond of being written; the 400 ms
interval is only the ceiling for the numbers that move *without* a line -- bytes,
rate, ETA -- which `set_progress` deliberately does not announce.

What stays page-only is what a browser has and a terminal does not need: the file
picker (a terminal can read a path) and drag-and-drop.

## Not in this repository

**Downloading a game you do not own.** Anonymous manifest requests for a title
your account is not entitled to return 401, and that refusal is reported per job
rather than worked around.

**A ticket forge, an ownership spoof, or an emulator layered over the Steam
client.** The patch side deploys two specific emulators for titles that need
them; it does not impersonate a client.

**A `goldberg_updater` equivalent.** gbe_fork is vendored, not fetched. A crack
has to work when the network does not and when upstream moves.

**An installer.** Nothing writes outside the destination and `~/.zaku`.
