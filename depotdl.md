# DepotDL — repo and feature inventory

**Repo:** https://github.com/Bink-lab/DepotDL
**Audited at:** the state of `main` on 2026-10-23 (last push 2026-07-08)
**Language:** C# / .NET 9 · **165 tracked files** · 10 stars
**Licence:** Apache-2.0. Translation into another language is permitted; keep the NOTICE, the
attribution and the licence text with any derived work.

A depot downloader with two front ends: a WPF desktop app (Windows only) and a CLI that runs
interactively or scripted. It spawns DepotDownloaderMod per depot, exactly as zaku does, and wraps
that in a store browser, a steam-metadata provider and a download manager.

## Front ends

### DepotDL.GUI — WPF, Windows x64 only

| Feature | Where |
|---|---|
| Tabs: Library, Download, Store, Settings | `MainWindow.xaml` (41 KB), `Views/*.xaml` |
| Store browsing with prices, screenshots, requirements | `StoreView.xaml` (52 KB), `StoreViewModel.cs` (22 KB) |
| PC spec comparison against the game's requirements | `Helpers/RequirementsParser.cs`, `PcSpecsHelper.cs`, `Models/PcSpecs.cs` |
| Benchmark scoring, 466 KB of CPU data | `Services/BenchmarkService.cs`, `Assets/cpu_benchmarks.json` |
| Drag-and-drop lua, zip import | `Services/ZipImportService.cs`, `DownloadView.xaml` |
| Checkpoint resume across sessions | `Shared/DepotCheckpoint.cs`, `DownloadViewModel.cs` (37 KB) |
| online-fix catalogue and fix install | `Services/OnlineFixService.cs` (31 KB) |
| Custom theme, icons, smooth scrolling, image loader | `Styles/Theme.xaml` (42 KB), `Helpers/SmoothScroll.cs`, `ImageLoader.cs` |

### DepotDL.CLI — Windows x64, Linux x64, macOS arm64

- Automated: `--lua`, `--manifests-dir`, `--output`, `--ddmod <dll>`, `--dotnet <exe>`,
  `--max-downloads` (1–128, default 64).
- Interactive TUI: `Tui/TuiDashboard.cs` is **150 KB**, plus `DownloadTui.cs`, `TuiSession.cs`,
  `TuiText.cs` — file picker, depot selector, download management.
- `GameLauncher.cs` (29 KB): launches a downloaded title through Steam, including an optional Web API
  key path.
- `LibraryManager.cs`: what has been fetched, keyed by app.

## Download core

| Feature | Where |
|---|---|
| Vendored DepotDownloaderMod (21 files, ~68 KB `ContentDownloader.cs`) | `DepotDownloaderMod/` — built from source, not downloaded |
| Spawn per depot with a generated VDF and a single `-manifestfile` | `DepotDL.CLI/Program.cs` (71 KB) |
| Conflict detection across depots | `DepotDL.Shared/ConflictGroupBuilder.cs` — union-find over each depot's file list, one lock per overlapping group, used by both front ends |
| Manifest size without downloading | `DepotDL.Shared/ManifestSizeReader.cs` |
| Manifest helpers, download result model | `ManifestHelper.cs`, `ManifestDownloadResult.cs` |
| Runtime discovery for dotnet / DDMod | `RuntimeResolver.cs` |
| Progress parsing from the child process | `Program.cs`, `Tui/DownloadTui.cs` |

## Metadata and provider services

| Service | What it does |
|---|---|
| `SteamAppInfoProvider.cs` (17 KB) | **anonymous PICS** through SteamKit — depots, branches, `oslist`, buildid, name, with no login |
| `SteamStoreService.cs` (15 KB), `SteamMetadataService.cs` (16 KB) | store details, prices, media, requirements |
| `SteamDlcClient.cs` / `SteamDlcService.cs` | DLC lists, with a global DLC index prefetched once from `api.bonker.dev` (`type=dlc`) and cached |
| `RyuuApiClient.cs`, `RyuuService.cs` | ryuu manifest fetch |
| `HubcapApiClient.cs`, `HubcapService.cs` | hubcap manifest fetch |
| `StoreApiClient.cs` | store front end |
| `OnlineFixService.cs` | online-fix catalogue and fix download |
| `IniSettings.cs` | `.ini` config; carries `ryuu.api_key` and `hubcap.api_key` |

All store metadata, DLC lists and header images route through `api.bonker.dev` — including
`https://api.bonker.dev/api/image-cache/app_{AppId}_header.jpg` built inside a property getter on
`StoreGame`.

## Bundled tools

- `tools/star/steam_api.dll`, `steam_api64.dll` — Goldberg-style stubs (886 KB / 1 MB).
- `tools/steamless/` — Steamless CLI plus nine unpacker plugins for Variant 1.0 through 3.1.

Windows binaries; nothing here runs on Linux or macOS.

## Build, packaging, update

| Item | Detail |
|---|---|
| Build | `dotnet build -c Release`; per-project `build.bat` / `build.sh` |
| Production | `build-prod.ps1 -Version X.Y.Z` bakes version + git SHA, emits four ZIPs and a Velopack installer |
| Update | `UpdateCheckerCore.cs` (GitHub releases API, 5 s timeout at GUI start) + Velopack `GithubSource` self-update |
| Nightly archive | `depotdl-v.s3.filebase.io`, listing served as bucket XML |
| CI | `.github/workflows/build.yml` (10 KB), plus a Codacy workflow |

## Gaps

- No test project anywhere in the tree.
- GUI is Windows-only by construction (WPF); the CLI's macOS build is `arm64` only.
- Requires the .NET 9 runtime on the machine — the same requirement zaku already pays.
- The store, DLC and image surfaces all depend on one person's server; the app-list endpoint they
  use returns 195,614 games and 66,730 DLC keylessly, but it is not Valve's.

## Licence consequences

Apache-2.0 is permissive: porting `ConflictGroupBuilder`, `ManifestSizeReader` or
`SteamAppInfoProvider` to Python is allowed, provided the NOTICE file and attribution travel with it
and any modified files are marked. That is the opposite of Shino's AGPL-3.0, so of the two repos this
is the one where a direct translation is legally clean.
