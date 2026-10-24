# DepotDL — complete feature inventory

**Repo:** https://github.com/Bink-lab/DepotDL
**Read at:** `b611aa7` (the state of `main` on 2026-10-23; last push 2026-07-08)
**Language:** C# / .NET 9 · **165 tracked files** · 10 stars
**Licence:** Apache-2.0 — translation is permitted; keep NOTICE, attribution and mark modified files.

A depot downloader with two front ends (an Avalonia desktop app and a CLI with an interactive
dashboard), wrapping a vendored `DepotDownloaderMod` per depot. On top of the download it carries a
metadata provider, a storefront, a STAR emulator applier, a Steamless bundle, an online-fix
installer, and a launcher. Everything below was read from source at the commit above.

---

## 1. Front ends

### `DepotDL.GUI` — Avalonia desktop app

| Area | Files |
|---|---|
| Shell and tabs (Library, Download, Store, Settings) | `MainWindow.xaml` (41 KB), `App.xaml`, `Program.cs` |
| Library view + view model | `Views/LibraryView.xaml` (38 KB), `ViewModels/LibraryViewModel.cs` (16 KB) |
| Download view + view model | `Views/DownloadView.xaml` (51 KB), `ViewModels/DownloadViewModel.cs` (37 KB) |
| Store view + view model | `Views/StoreView.xaml` (52 KB), `ViewModels/StoreViewModel.cs` (22 KB) |
| Settings view + view model | `Views/SettingsView.xaml` (24 KB), `ViewModels/SettingsViewModel.cs` (5 KB) |
| Dialogs | `ConfirmDialog`, `ErrorDialog`, `InputDialog` (XAML + code-behind) |
| Theme and icons | `Styles/Theme.xaml` (42 KB), `Styles/LucideIcons.xaml` |
| Helpers | `ImageLoader`, `SmoothScroll`, `TransformOpsAnimator`, `PriceFormatter`, `PcSpecsHelper`, `RequirementsParser` |

Notable behaviours:

- Drag-and-drop of a `.lua`, or a zip holding lua + manifests.
- Checkpoint-based queue: depots already marked complete are shown as "Already done".
- Per-depot slots with status, percent, speed, active validation file, file sizes.
- Store: paginated grid (default 48/page, settings 12–120), 250 ms debounced name filter,
  transition animation, detail overlay with description, requirements and spec comparison,
  provider picker (Ryuu/Hubcap, enabled only when keys exist), and a download hand-off.

### `DepotDL.CLI`

- Automated mode: `--lua`, `--manifests-dir`, `--output`, `--ddmod <dll>`, `--dotnet <exe>`,
  `--max-downloads` (1–128, default 64).
- Interactive TUI: `Tui/TuiDashboard.cs` is **150 KB**, plus `DownloadTui.cs`, `TuiSession.cs`,
  `TuiText.cs` — file picker, depot selector, live download management.
- `GameLauncher.cs` (30 KB): find the game's entry point and start it; apply STAR first
  (§6).
- `LibraryManager.cs` (10 KB): what has been fetched, keyed by app.
- `IniSettings.cs` (6 KB): the same `.ini` the GUI reads.

## 2. Download core

| Feature | Where |
|---|---|
| Vendored DepotDownloaderMod, built from source (21 files) | `DepotDownloaderMod/` — `ContentDownloader.cs` 68 KB, `Steam3Session.cs` 27 KB, `Program.cs` 26 KB, `ProtoManifest.cs`, `CDNClientPool.cs`, `DepotKeyStore.cs`, `ConsoleAuthenticator.cs`, `AccountSettingsStore.cs`, `HttpClientFactory.cs`, `Util.cs`, `Ansi*.cs`, `PlatformUtilities.cs` |
| One child process per depot, keys in a temp VDF (`depot;key` lines), `-validate` always on, `-os` set to the host OS | `DepotDL.GUI/Services/DownloadService.cs` |
| Parallel depot slots, `SemaphoreSlim(maxParallel)`; `max_parallel_depots` clamped 1–8 | `DownloadService.cs`, `SettingsService.cs` |
| Per-depot retry: 3 attempts, 2 s × attempt backoff, 120 s stuck timeout | `DownloadService.cs` — **ported to zaku 2026-10-23 (retry) and 2026-10-24 (stuck timeout), but the timeout reads two liveness signals and the retry validates; see `PORTING.md` §9** |
| Provider fallback after a depot fails: fetch the app's zip from ryuu or hubcap, import its manifests, retry that depot | `DownloadService.cs`, `ZipImportService`, `RyuuService`, `HubcapService` |
| Conflict detection across depots: union-find over each depot's file list, one lock per overlapping group, taken before a depot starts | `DepotDL.Shared/ConflictGroupBuilder.cs` |
| Cross-session checkpoint: completed depot ids persisted under the output dir, skipped next run, cleared when everything is done | `DepotDL.Shared/DepotCheckpoint.cs` — **ported to zaku as `checkpoint.py` on 2026-10-23, keyed on the manifest and never trusted over the folder; see `README.md` and `CHANGELOG.md`** |
| Manifest size without downloading | `DepotDL.Shared/ManifestSizeReader.cs` |
| GCD/manifest helpers, result model | `DepotDL.Shared/ManifestHelper.cs`, `ManifestDownloadResult.cs` |
| `.DepotDownloader` scratch cleanup in output, app and DDMod directories | `DownloadService.cs` |
| Runtime discovery for `dotnet` and DDMod | `DepotDL.Shared/RuntimeResolver.cs` |
| CLI automated mode: generate a VDF and spawn DDMod with a single `-manifestfile` | `DepotDL.CLI/Program.cs` (72 KB) |
| Progress parsed from child stdout: percent, speed, bytes | `Program.cs`, `Tui/DownloadTui.cs`, `DownloadService.cs` |

## 3. Metadata

| Service | What it does |
|---|---|
| `SteamAppInfoProvider.cs` (17 KB) | **anonymous PICS** over SteamKit: `LogOnAnonymous` → `CMsgClientPICSProductInfoRequest`; app name, `branches.public.buildid`, per-depot `name`/`oslist`/`osarch`, manifest→buildid map; disk cache in `api_cache.json` under `app_info_{appid}`; falls back to the cache before the network |
| `LuaParserService.cs` | regex parse of `addappid` / `setManifestid`; keeps only depots that carry a key and are not the app itself; enriches name/oslist/osarch from `api_cache.json` |
| `SteamDlcService.cs` | global DLC id set from `api.bonker.dev/api/applist?type=dlc`, cached in memory, one in-flight fetch |
| `SteamMetadataService.cs` (16 KB), `SteamStoreService.cs` (15 KB), `StoreApiClient.cs` (11 KB) | store details, prices, media, requirements, header images — cached with configurable hours |
| `SteamDlcClient.cs` | DLC lists |
| `RyuuApiClient.cs`, `SteamAppInfoProvider` caches | provider manifest fetches plus metadata caches |
| `HubcapApiClient.cs` | hubcap manifest fetch with Bearer key |

Image URLs are built inside a property getter on `StoreGame`:
`https://api.bonker.dev/api/image-cache/app_{AppId}_header.jpg`.

### Where the lua and manifests come from

**The lua** is a file the operator points at, or one extracted from an imported
zip. `ZipImportService` copies `.lua` and `.manifest` into
`%APPDATA%/DepotDL/imports/<name>/` (zip-slip guarded), and `LuaParserService`
regex-parses `addappid` / `setManifestid`. Two filters are worth knowing: a depot
is kept only when it carries a decryption key **and** is not the app's own id, and
`oslist`/`name` are backfilled from `api_cache.json` rather than re-fetched.

**The manifests** come from three places, in this order:

1. **A directory.** `ManifestHelper.BuildManifestMap` splits each filename on `_`
   and indexes it three ways — `{depot}_{gid}`, `{depot}`, `{gid}` — so a file
   named `228981_9876543210987654321.manifest` is findable by depot, by manifest,
   or by the pair. This is the only reason a differently-named manifest still
   works here and does not in Shino.
2. **DepotDownloaderMod itself.** When a manifest is not in the map, the child is
   still given `-manifest <gid>` and fetches it from Steam over its own session;
   that succeeds for depots the account can reach and is the usual path for an
   anonymous appid-scoped download.
3. **A provider package.** After a depot fails, the GUI pulls the whole app zip
   from ryuu (`resellerrequestupdate` then `secure_download`) or hubcap
   (`/api/v1/manifest/{appid}`), imports it, and retries that one depot with the
   manifest it found.

So DepotDL has no manifest source of its own: local folder, DDMod's session, or a
provider's zip. Zaku's `fetch.py` covers the same three plus a mirror and a CDN
listing route.

## 4. Patching and launching surface

| Feature | Where |
|---|---|
| STAR emulator apply: drop `steam_api.dll` / `steam_api64.dll` from `tools/star/` where the game already has one, back up the original, write `Launch.bat` or `launch.sh` | `GameLauncher.EnsureStarApplied` |
| Achievement icons for STAR, via the Steam Web API key when configured | `GameLauncher.cs`, settings |
| Launch target discovery: `Launch.bat`/`launch.sh`, else the largest `.exe` skipping uninstallers, redistributables, crash handlers, anticheat and editors; on Linux/macOS an ELF/Mach-O scan | `GameLauncher.FindLaunchTarget`, `FindMainExe`, `FindMainNativeBinary` |
| `chmod +x` before launching native binaries | `GameLauncher.Launch` |
| Steamless: `tools/steamless/Steamless.CLI.exe` plus nine unpacker plugins (Variant 1.0, 2.0, 2.1, 3.0, 3.1; x86 and x64) and `SharpDisasm.dll` | `tools/steamless/` |
| online-fix installer: headless Chromium (~170 MB), search `online-fix.me`, fuzzy name match ≥ 0.5, optional site login, `Скачать фикс с сервера` link, cookie hand-off to `uploads.online-fix.me`, listing scrape for `fix`/`repair` subdirs, 3-attempt download, extract with password `online-fix.me`, remove STAR first, leave `.onlinefix_applied` | `DepotDL.GUI/Services/OnlineFixService.cs` (31 KB) — **ported to zaku as `onlinefix.py` on 2026-10-23, with the browser replaced by plain HTTP; see `PORTING.md` §7** |
| Pack a downloaded folder into a zip (temp file, then rename; compression level selectable) | `PackService.cs` |

## 5. Library, imports and archives

| Feature | Where |
|---|---|
| `library.json` of fetched apps: appid, name, output dir, size, verified flag | `LibraryService.cs`, `Models/LibraryGame.cs` |
| Verify: mark an entry unverified when its folder is gone | `LibraryService.VerifyAll` |
| Remove: delete the entry and the folder, clearing read-only flags, 10 attempts with 150 ms spacing | `LibraryService.Remove` |
| Zip import: extract `.lua` and `.manifest` from a bundle into `%APPDATA%/DepotDL/imports`, zip-slip guarded | `ZipImportService.cs` |
| Size formatting (B/KB/MB/GB, em dash for unknown) | `LibraryService.FormatSize` |
| Directory size measurement | `LibraryService.GetDirectorySize` |

## 6. Settings and configuration

`%LOCALAPPDATA%/DepotDL.CLI/DepotDL.CLI.ini` (macOS: `~/Library/Application Support/DepotDL`).
Sections: `[paths]`, `[ryuu]`, `[hubcap]`, `[steam]`, `[settings]`, `[onlinefix]`.

| Key | Range / default |
|---|---|
| `paths.manifests_dir`, `paths.download_base_dir` | free text |
| `ryuu.api_key`, `hubcap.api_key`, `steam.web_api_key` | free text |
| `settings.max_parallel_depots` | 1–8 |
| `settings.download_achievement_icons` | default true |
| `settings.auto_select_os_by_os` | default true |
| `settings.store_cache_hours` | 1–168, default 24 |
| `settings.gpu_cache_days` | 1–30, default 7 |
| `settings.store_page_size` | 12–120, default 48 |
| `settings.search_debounce_ms` | 0–2000, default 250 |
| `settings.scroll_sensitivity`, `scroll_duration_ms` | 0.1–10.0 / 50–1000 |
| `settings.theme` | System / light / dark |
| `onlinefix.user`, `onlinefix.pass` | password DPAPI-encrypted on Windows, base64 elsewhere |

## 7. Store and spec comparison

| Feature | Where |
|---|---|
| Catalogue load + client-side filter + pagination | `StoreViewModel.cs` |
| Detail overlay: description, requirements, screenshots | `SteamStoreService.cs`, `SteamMetadataService.cs` |
| Requirements parsing from store HTML | `Helpers/RequirementsParser.cs` |
| Local specs detection | `Helpers/PcSpecsHelper.cs` |
| CPU score lookup, 466 KB dataset | `Services/BenchmarkService.cs`, `Assets/cpu_benchmarks.json` |
| Price formatting | `Helpers/PriceFormatter.cs` |
| Image loading and caching | `Helpers/ImageLoader.cs` |

## 8. Build, packaging and updates

- `dotnet build -c Release`; per-project `build.bat` / `build.sh`; `DepotDL.sln`, `global.json`.
- `build-prod.ps1 -Version X.Y.Z` bakes version + git SHA, emits four ZIPs and a Velopack installer.
- `UpdateCheckerCore.cs` (9 KB) hits the GitHub releases API with a 5 s timeout at GUI start;
  Velopack `GithubSource` self-updates.
- Nightly archive at `depotdl-v.s3.filebase.io`, listing served as bucket XML.
- CI: `.github/workflows/build.yml` (10 KB) and a Codacy workflow.
- GUI manifest: `DepotDL.GUI/app.manifest`.

## 9. What it does not have

- **No test project anywhere.** No tests, no fixtures, no CI test step.
- Requires the .NET 9 runtime plus the vendored DDMod build on disk.
- The GUI is Avalonia and written for Windows x64; the macOS CLI build is `arm64` only.
- Every metadata, DLC, image and store surface routes through one person's server
  (`api.bonker.dev`), which is not Valve's.
- The online-fix installer depends on a third-party site's markup and on a Chromium download, and
  it needs a site account for gated downloads.
- The Steamless bundle is nine opaque Windows DLLs; the tool does not verify that an unpack worked.
- No whole-library verification: `VerifyAll` only checks that the folder exists.

## 10. Licence

Apache-2.0 is permissive: porting `ConflictGroupBuilder`, `ManifestSizeReader`,
`SteamAppInfoProvider` or `OnlineFixService` to Python is allowed, provided the NOTICE file and
attribution travel with it and modified files are marked. That is the opposite of Shino's
AGPL-3.0, so of the two repos this is the one where a direct translation is legally clean.
