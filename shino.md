# Shino — repo and feature inventory

**Repo:** https://github.com/Bink-lab/Shino
**Audited at:** `b20f6e4` (2026-10-22), the commit the site lists as the current master build
**Language:** Go 1.27 · **52 files** · **7 commits** · 0 stars · last push 2026-10-22
**Licence:** AGPL-3.0-or-later, plus a trademark clause — the Shino name and logo are not granted
for use with modified versions. See "Licence consequences" below before copying any code.

A terminal depot downloader: point it at a `.lua` config and a folder of `.manifest` files (or one
zip holding both) and it pulls the depots from Steam's CDN. Ships five platform builds and its own
web service at `shino.my`.

## Download engine — `internal/download`

| Feature | Detail |
|---|---|
| Transport | native, speaks Steam CM itself: `steam.ConnectAnonymous` → `sess.Servers()` → `BuildEndpoints` |
| CDN endpoints | built from `IContentServerDirectoryService`, with proxy endpoint support (`UseAsProxy`, `ProxyRequestPathTemplate`), scheme/port derivation from protocol |
| Concurrency | `MaxParallel` chunks per depot (default 16, `-max-downloads`), **one depot at a time** |
| Host failover | round-robin start per chunk (`atomic.AddUint64(&chunkRR, 1)`), rotate to the next host on failure, give up only when every host fails |
| Tokens | cached per `TokenHost` (not per URL host), 30 s negative cache for a host that refused token issuance |
| Integrity | per-chunk CRC (`cdn.VerifyChecksum`), VZip/VZstd size checks |
| Writes | `.shino-part-*` temp file per file, then rename; no whole-depot verification |
| Path safety | manifest paths are rejected if unsafe before writing |
| HTTP | `MaxIdleConnsPerHost: 16`; chunk bodies capped at `MaxChunkSize+1` |

**No resume.** There is no seek, offset or offset-table logic anywhere in the package — an
interrupted run starts the depot again from zero.

## Lua and manifests

- `addappid(id[, flag[, key]])`, `setManifestid(depot, gid)`, `pinapp(id)`, `setoslist(depot, list)`.
- `SplitOSList` / `NormalizeOSList`: `Windows,OSX` → `windows,macos`, `win64 linux32 + macos` →
  `windows,linux,macos`, unknown tokens dropped, `steamos` dropped entirely.
- Depots without a key or a manifest fail at download time rather than being skipped.
- `internal/manifest` is a thin re-export of the manifest protobuf reader.

## PICS / app info

- `internal/appinfo`: fetches a gzipped KeyValues appinfo blob over HTTPS, 32 MB compressed /
  64 MB decompressed caps, parses with `steam-go`'s KeyValues.
- `internal/steam/depotos.go`: resolves a depot's OS from appinfo, with an HTTP-keyed cache.
- `internal/dump/steam.go` (20 KB): PICS package walk → owned appids → depot ids →
  `GetDepotDecryptionKey` + `GetManifestRequestCode`.

## Account dump — `internal/dump`

| Feature | Detail |
|---|---|
| Login | QR code, credential stored in the OS keyring (`qr.go`, `credentials.go`) |
| Machine id | stable per-machine identity (`machine.go`) |
| Manifest cache | keyed `{depot}_{gid}.manifest` (`cache.go`) |
| Output | JSON summary of the dump (`output.go`) |
| Donation | multipart upload of `shino-donation.zip`: 8 MiB parts, 2 GiB cap, 5 starts/hour (`upload.go`) |
| DLC handling | keeps DLC depots for free base games, falls back to PICS `listofdlc` when the store misses, writes shared manifests once |

## Library providers — `internal/library`

Three providers behind one picker, each with its own credential file in the config dir (`0600`,
atomic write):

| Provider | Endpoint | Credential |
|---|---|---|
| ryuu | `generator.ryuu.lol/secure_download?appid=&auth_code=` | `ryuu-auth-code` |
| hubcap | `hubcapmanifest.com/api/v1/manifest/{appid}`, Bearer | `hubcap-api-key` |
| shino | `shino.my/api/v1/games/{appid}/download`, Bearer, follows `download_url` | `shino-api-key` |

Catalog and cover images come from `api.bonker.dev`; DLC ids and names from
`store.steampowered.com/api/appdetails`. `ClientConfig` can override the ryuu, hubcap, store and
app-list URLs — but **not** `DefaultShinoWebURL`, which is a bare const.

## Terminal UI — `internal/tui`

- Frame loop: `tea.Tick` at 33/50/80/120 ms per stage; `View()` rebuilds every row and returns a
  string; bubbletea diffs and repaints.
- Colour: `lipgloss` per-rune styling; `renderGradientText` emits one SGR sequence **per character**
  over seven hex stops blended with `go-colorful`; `easeOutCubic` intro.
- Cover art: `image/jpeg` decode → `coverBounds` crop → 2×1 pixel average per cell → `▀` with the
  top pixel as foreground, bottom as background (2 pixels per terminal cell).
- Layout: box-drawn window `╭─╮│╰╯`, fixed `layout()` math, second renderer `viewSmall()` under
  52×14, mouse hit-testing for the close button.
- Native file dialogs: `dialog_windows.go` (5 KB), `dialog_darwin.go`, no-op elsewhere.
- Stages: source (lua+manifests / zip / donate by QR) → provider picker → library → depot picker →
  download → done. Bundle import from a zip (`bundle.go`), temp dir cleaned on exit.
- Banner is a hand-drawn 5-row block-letter "SHINO".

## CLI

```
Shino.exe -lua app_123456.lua -manifests-dir ./manifests -output ./game \
          -max-downloads 16 -download
```

| Flag | Meaning |
|---|---|
| `-lua` | config file; omit it and the TUI starts |
| `-manifests-dir` | manifest folder; a depot whose manifest is missing fails |
| `-output` | target directory, required with `-download` |
| `-max-downloads` | parallel chunks per depot, default 16 |
| `-download` | actually download; without it, parse and report only |

## Build and release

- `go build -o Shino.exe .`; GitHub Actions matrix produces five artifacts
  (`darwin/amd64`, `darwin/arm64`, `linux/amd64`, `linux/arm64`, `windows/amd64`), ~6 MB each.
- `shino.my/downloads` resolves the newest green workflow run and links its artifacts.
- `shino.my` itself: Next.js + Auth.js (Discord), Cloudflare, `/api/v1/games/{id}`,
  `/download`, `/versions`, `/usage`, donation multipart upload, 5 downloads per rolling 24 h plus
  1 per donated game, presigned S3 URLs valid 300 s, up to 10 keys per account.

## Gaps

- No resume, anywhere.
- No tests — seven test files were deleted in `32aa9e9`; they are recoverable from `32aa9e9^`.
- No whole-file verification after a transfer (chunk CRC only).
- macOS file dialogs exist but the platform-specific branch is a stub beyond the picker.

## Licence consequences

AGPL-3.0. Translating its code into zaku makes zaku a derivative work: if zaku is distributed or
served over a network, its source has to be offered under the same terms. The trademark clause also
forbids shipping a modified version under the Shino name.

What is safe to take:

1. **Behaviour and protocol facts** — the oslist table, the CDN retry shape, the manifest cache
   naming. Facts are not copyrightable.
2. **Test assertions** — the deleted tests describe expected behaviour; writing your own test that
   asserts the same table is not copying the code.

What is not: pasting `renderGradientText`, `thumbnailLines`, or `BuildEndpoints` into zaku.
