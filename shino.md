# Shino — complete feature inventory

**Repo:** https://github.com/Bink-lab/Shino
**Read at:** `b20f6e4` (2026-10-22), the commit the project site lists as the current build
**Language:** Go 1.27 · **52 entries** (41 source files) · **7 commits** · 0 stars
**Licence:** AGPL-3.0-or-later plus a trademark clause — see the end of this file before copying anything.

A terminal depot downloader that either takes a `.lua` plus a folder of `.manifest` files, or walks
your own Steam licences and dumps a donation bundle. Sells its own web service at `shino.my`. What
it does not do: patch anything, verify a finished depot, or resume a transfer.

Everything below was read from source at the commit above.

---

## 1. Command line — `main.go`

```
Shino.exe -lua app_123456.lua -manifests-dir ./manifests -output ./game \
          -max-downloads 16 -download
```

| Flag | Meaning |
|---|---|
| `-lua` | config file; omit it and the TUI starts |
| `-manifests-dir` | folder of `.manifest` files; a depot without one fails |
| `-output` | target directory, required with `-download` |
| `-max-downloads` | parallel chunk downloads per depot, default 16 |
| `-download` | actually transfer; without it, parse and report only |
| `-dump` | licence dump mode (QR sign-in, donation bundle) |
| `-dump-output` | dump directory, default `shino-donation` |
| `-dump-appids` | comma-separated appids to include; default all owned |
| `-remember-login` | store the refresh token in the OS keyring |
| `-upload` | upload the finished bundle to `shino.my` |
| `-version` | print the build tag and exit |

Without `-lua` it launches the TUI as the primary interface.

## 2. Terminal UI — `internal/tui`

- Stage machine: **source** (lua + manifests / zip bundle / donate by QR) → **provider** picker →
  **library** → **depot** picker → **download** → **done**.
- Renderer: bubbletea + lipgloss, one SGR sequence per character for a seven-stop gradient,
  `easeOutCubic` intro, per-stage frame rates (33/50/80/120 ms), box-drawn frame `╭─╮│╰╯`,
  mouse hit-testing for the close button, compact layout under 52×14 (`viewSmall`).
- Cover art: JPEG decoded and cropped, 2×1 pixel average per cell drawn as `▀` with the top pixel
  as foreground and the bottom as background.
- Native file dialogs: `dialog_windows.go` (5 KB), `dialog_darwin.go`, no-op elsewhere.
- Bundle import from zip, temp directory cleaned on exit.
- Hand-drawn 5-row block-letter "SHINO" banner.
- Donation screen (`donate.go`, 24 KB): QR sign-in, keyring forget, upload progress.

## 3. Download engine — `internal/download`

Native, in-process transfer. No subprocess, no .NET, no external downloader.

### Session and endpoints

- `steam.ConnectAnonymous` → CM session → `sess.Servers()` (`IContentServerDirectoryService`).
- `BuildEndpoints` derives scheme/port per endpoint type and honours a proxy endpoint
  (`UseAsProxy`, `ProxyRequestPathTemplate`).
- Depot order is sequential (`DownloadAll` loops `cfg.Depots`); a failed depot is logged, counted,
  and the run continues, with an aggregate error at the end.

### Per-file transfer

- Manifest resolved from `--manifests-dir`; filenames decrypted with the depot key when needed.
- File list filtered: symlinks skipped with a warning, unsafe paths skipped, chunkless non-empty
  files skipped, empty directories created.
- **Skip rule:** a file whose on-disk size equals the manifest size is counted as cached and not
  fetched. That is the entire "resume" behaviour.
- Each file gets a `.shino-part-*` temp, truncated to final size; chunks written with `WriteAt`;
  then `rename` over the destination (delete-and-retry when rename fails).
- **No whole-file verification.** Per-chunk CRC only.
- No parallelism *between* files: one file at a time, chunks of that file in parallel.

### Chunk fetch — `downloadChunk`

- Global semaphore, default 16 concurrent chunks.
- Round-robin start host per chunk (`atomic.AddUint64(&chunkRR, 1) % len(endpoints)`).
- Up to 8 attempts, cycling hosts; 20 s per attempt; exponential backoff 250 ms → 4 s.
- 4xx other than 408/429 is fatal for that host; abort once every host has failed fatally.
- CDN token per `TokenHost`, cached; 30 s negative cache for a host that refused a token.
- AES-256-CBC decrypt → VZip/VZstd decompress → CRC check against the manifest chunk.
- Chunk body capped at `MaxChunkSize + 1`; client timeouts 5 s dial, 5 s TLS, 10 s headers, 30 s total.
- Progress reported as bytes done / total where total includes already-cached files.

### Failure behaviour

- Any chunk error cancels the depot, deletes that file's part and returns.
- Forfeited progress: a 19 GB file restarts from zero.
- Warnings (skipped symlinks, unsafe paths, token failures) are collected and printed at the end.

## 4. Lua and manifest handling

- Supported statements: `addappid(id[, flag[, key]])`, `setManifestid(depot, gid)`, `pinapp(id)`,
  `setoslist(depot, list)`.
- `SplitOSList` / `NormalizeOSList`: `Windows,OSX` → `windows,macos`;
  `win64 linux32 + macos` → `windows,linux,macos`; unknown tokens dropped; `steamos` dropped. Ported to zaku on 2026-10-23 as
`appinfo.normalize_oslist`, with the table asserted in `zaku_check.py`.
- Depot OS resolved from appinfo (`internal/steam/depotos.go`) with an HTTP-keyed cache.
- A depot with no key or no manifest fails at download time rather than being skipped.
- `internal/manifest` is a thin re-export over the proto manifest reader.

### Where the lua and manifests come from

Four sources. **None of them fetches a manifest during a download** — the
resolver only opens a file.

1. **`-lua` + `-manifests-dir`.** `resolveManifest` builds exactly one path:
   `filepath.Join(dir, "<depot>_<gid>.manifest")` (`manifest.FileName`). No index,
   no alternative spellings, no search — a file named otherwise is a depot that
   fails with "manifest not found". That is why `-manifests-dir` is not optional
   in practice.
2. **A bundle zip, through the TUI.** `tui/bundle.go` requires **exactly one**
   `.lua` (≤ 16 MB) and any number of `.manifest` files (≤ 256 MB each, ≤ 2 GB
   total), extracts the manifests to a temp directory, and hands that directory
   to the same resolver. A zip with two luas is refused by count, not by guess.
3. **A provider bundle.** The picker labels them "auth code · lua + manifests"
   (ryuu), "api key · lua + manifests" (hubcap) and "api key · cached bundle"
   (shino.my); all three land in the same `loadBundle` path, so the zip shape is
   the contract.
4. **A licence dump, for donations only.** `internal/dump` asks Steam for a
   manifest request code and stores the bytes under
   `%CACHE%/Shino/manifests/<depot>_<gid>` (no extension, per-account, cleared
   when the SteamID changes). Nothing in the download path reads that cache; it
   exists to build `shino-donation.zip`.

## 5. Metadata

### `internal/appinfo`

Fetches a gzipped **KeyValues** appinfo blob over plain HTTPS — the same text format
`steamcmd +app_info_print` prints. Caps: 32 MB compressed, 64 MB decompressed. Parsed with
`steam-go`'s KeyValues package. No CM session needed for this path.

### PICS — licence-scoped, not app-scoped

`internal/dump/steam.go` (20 KB):

- Logon: anonymous (`LogOnAnonymous`) or token (`CMsgClientLogon` with access token, language,
  OS type, machine id), then wait for `LoggedOn`.
- `GetOwnedPackageIDs()` → chunks of 20 → `PICSGetAccessTokensSync` → `NewPICSRequestWithToken` →
  package product info → owned app ids + depot ids.
- Paced: 700 ms between CM calls, 400 ms between package chunks, 30 s negative cache on failures.
- Then `GetDepotDecryptionKey` and `GetManifestRequestCode` per depot.
- Chunk of the walk that returns nothing is tolerated; partial dumps are summarised, not fatal.

## 6. Account dump — `internal/dump`

**Not coming to zaku.** This whole module exists to build `shino-donation.zip` and post it to
`shino.my` for download quota. Strip the upload and what is left is "what does this account own",
which `zaku licenses` already answers without a login. Read the section as documentation of their
design, not as a porting list — see `PORTING.md` "Do not port".

The "donation" pipeline: what the account owns, packaged for upload.

| Feature | Detail |
|---|---|
| Login | QR via Steam Mobile, or a stored refresh token |
| Credential store | OS keyring (`qr.go`, `credentials.go`) |
| Machine identity | stable per machine (`machine.go`) |
| Manifest cache | keyed `{depot}_{gid}.manifest`, per SteamID (`cache.go`) |
| App filter | `-dump-appids` comma list, else everything owned |
| App-type filter | non-game types skipped and counted by name |
| DLC handling | store `listofdlc` merged with PICS `listofdlc`; DLC depots attached to the base game |
| Free games | base depots skipped when the store says the app is free and it has no attached DLC depots |
| Licence gate | with a complete depot walk, depots not in the licence set are skipped and counted |
| Concurrency | 4 apps at once (`sem := make(chan struct{}, 4)`) |
| Output | `File{Version, Generator: "shino-dump", SteamID}` + manifests + `run.log` + archive |
| Summary | apps, depots, manifests, reused, skipped-no-licence, failed-transient, free-skipped |
| Upload | multipart to `shino.my`, 8 MiB parts, 2 GiB cap, 5 starts/hour, needs a saved API key |

## 7. Library providers — `internal/library`

One picker, three paid/free services, each with its own credential file (mode `0600`, atomic write):

| Provider | Endpoint | Credential |
|---|---|---|
| ryuu | `generator.ryuu.lol/secure_download?appid=&auth_code=` | `ryuu-auth-code` |
| hubcap | `hubcapmanifest.com/api/v1/manifest/{appid}`, Bearer | `hubcap-api-key` |
| shino.my | `shino.my/api/v1/games/{appid}/download`, Bearer, follows `download_url` | `shino-api-key` |

- Catalogue: `api.bonker.dev/api/applist?type=game&format=names` (64 MB cap).
- Cover images: `api.bonker.dev/api/appdetails` → `header_image` / `background_image` (16 MB cap).
- Store facts: `store.steampowered.com/api/appdetails` with a desktop user agent.
- Size caps per surface: 64 MB app list, 1 MB details, 16 MB image, 1 GB provider bundle.
- `ClientConfig` can override ryuu, hubcap, store and app-list URLs; `DefaultShinoWebURL` cannot
  be overridden.

## 8. Build and release

- `go build -o Shino.exe .`; GitHub Actions matrix builds `darwin/amd64`, `darwin/arm64`,
  `linux/amd64`, `linux/arm64`, `windows/amd64` (~6 MB each).
- `shino.my/downloads` resolves the newest green workflow run and links its artifacts.
- The service itself: Next.js + Auth.js (Discord), Cloudflare, `/api/v1/games/{id}`, `/download`,
  `/versions`, `/usage`, donation multipart upload, 5 downloads per rolling 24 h plus 1 per donated
  game, presigned S3 URLs valid 300 s, up to 10 keys per account.

## 9. What it does not have

- No resume. Not a partial-file resume, not a chunk-offset resume. Matched-size files only.
- No whole-file hash verification after a transfer.
- No patching, no emulator deployment, no DRM handling, no launcher.
- No tests — seven test files were deleted in `32aa9e9`; recoverable from `32aa9e9^`.
- No parallel depots, and no conflict detection if it ever gained them.
- No store browsing UI beyond a provider picker and cover art.

## 10. Licence

AGPL-3.0-or-later. Translating its code into zaku makes zaku a derivative work: if zaku is
distributed or served over a network, its source has to be offered under the same terms. The
trademark clause separately forbids shipping a modified version under the Shino name.

Safe to take:

1. **Behaviour and protocol facts** — the oslist table, the CDN retry shape, the token cache rules,
   the PICS chunking and pacing. Facts are not copyrightable.
2. **Test assertions** — the deleted tests describe behaviour; asserting the same table in your own
   test is not copying code.

Not safe: pasting `renderGradientText`, `thumbnailLines`, `BuildEndpoints` or `downloadChunk` into
zaku.
