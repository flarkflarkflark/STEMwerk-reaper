<p>
  <img src="https://raw.githubusercontent.com/flarkflarkflark/STEMwerk-reaper/main/installer/assets/stemwerk.png" alt="STEMwerk" width="64">
</p>

Local-first stem separation inside REAPER (open source, ReaPack).<br>
Split vocals, drums, bass, and more directly in your DAW for practical production, editing, remix, and karaoke workflows.

## What is STEMwerk-reaper?
STEMwerk-reaper is a REAPER script package that runs high-quality stem separation on selected items or time selections and brings the results back into your project as new tracks or in-place takes. It uses a Python backend and keeps processing on your machine.

## Release status
This README describes STEMwerk `2.3.1.3`, the current release.

- `2.3.1.3` is the current release for the 2.3 line and is published as a tagged GitHub Release.
- It hardens Setup/Repair and DrumSep reliability: Windows repair dispatch stays outside REAPER, Linux gfx1031 overrides reach single-item workers, runtime verification allows slow healthy DrumSep startup, explicit CPU remains selected for Windows NVIDIA DrumSep/Kit Split, and the bundled Windows FFmpeg download uses its reproducible pinned release URL.
- The previous `2.3.1.2` release added Windows NVIDIA Blackwell support and cross-platform DrumSep/Kit Split correctness fixes validated on real hardware; those fixes remain included in `2.3.1.3`.
- The current official macOS artifacts are `STEMwerk-2.3.1.3.pkg` and `STEMwerk-2.3.1.3-bundled-apple-silicon.pkg`. The bundled artifact is runtime-only and contains no models.
- Previous release artifacts must not be treated as the current `2.3.1.3` macOS artifacts.
- `2.3.1.1` was a macOS Apple Silicon FFmpeg hotfix (pinned, self-contained Apple Silicon FFmpeg/ffprobe payload and fail-closed package audits); it is now the previous 2.3 release baseline.
- `2.3.1.0` introduced macOS online Repair and moved required model installation into Setup/Repair.
- `2.3.0.7` was a ReaPack distribution hotfix on top of `2.3.0.6` (Linux ReaPack fix for the missing managed diffq wheel).
- `2.3.0.6` was a previous installer release before `2.3.1.0`.
- `2.3.0.0` is the original historical 2.3 full-release baseline.
- The ReaPack index declares `2.3.1.3`; the currently downloadable assets are on the published release page.
- GitHub Release (current): <https://github.com/flarkflarkflark/STEMwerk-reaper/releases/tag/v2.3.1.3>
- GitHub Release (previous scripts / ReaPack hotfix): <https://github.com/flarkflarkflark/STEMwerk-reaper/releases/tag/v2.3.0.7>
- GitHub Release (previous installer assets): <https://github.com/flarkflarkflark/STEMwerk-reaper/releases/tag/v2.3.0.6>
- ReaPack index: <https://raw.githubusercontent.com/flarkflarkflark/STEMwerk-reaper/main/index.xml>

For full release notes, asset checksums, and current download details, use the published GitHub Release pages.

![STEMwerk in action](docs/assets/stemwerk_fullscreen.gif)

## What's new in 2.3.1.3

- Windows Setup/Repair and Rebuild requests launched from inside REAPER now hand off safely instead of attempting repair work in the REAPER process.
- On Linux AMD Radeon RX 6700-series (Navi 22 / `gfx1031`) GPUs, the ROCm compatibility override now reaches single-item workers as well as multi-item processing. This is a compatibility workaround, not an AMD-officially-supported ROCm configuration.
- DrumSep runtime verification now allows up to 120 seconds, avoiding false setup failures on slow but healthy startup.
- An explicit CPU choice for Windows NVIDIA DrumSep and Kit Split is preserved end to end instead of being redirected back to CUDA.
- The bundled Windows installer now downloads the pinned FFmpeg archive through the stable release-asset URL, restoring reproducible fresh builds.

### Installer interface improvements

- **Windows installer:** Refreshed the welcome and finish pages, with native light/dark theme support, theme-aware text and consistent STEMwerk wizard artwork in both appearances.
- **macOS PKG installers:** Added STEMwerk artwork to the native installer window, with dedicated branding validation.

### Related issue context

- **#127 (Drum Kit Separation Fail):** The DrumSep runtime verification timeout was increased to 120 seconds to reduce false failures on slow but healthy startups. A final retest on the reporter's machine is still pending; the entire issue is not claimed resolved.
- **#118 (Windows NVIDIA/Blackwell):** CUDA runtime compatibility was addressed in 2.3.1.2 and remains included in 2.3.1.3. See the historical section below.

## Historical: what was new in 2.3.1.2
Windows NVIDIA Blackwell (RTX 50-series) hotfix (issue #118):
- The Windows CUDA backend now installs `torch==2.7.1+cu128` / `torchvision==0.22.1+cu128` / `torchaudio==2.7.1+cu128` (previously `2.4.1+cu121`), adding the compiled kernels Blackwell (sm_120) GPUs need. Validated on real Blackwell hardware and on this line's regression machine (RTX 3060, sm_86); Windows CPU and DirectML keep their existing, independently-pinned torch stacks.
- The separate Drum Kit Split (DrumSep) CUDA runtime is migrated the same way, independently of Normal Stems.
- Setup/Repair now detects an existing `2.3.1.1`-era cu121 install and rebuilds it to the matched cu128 stack automatically; an already-correct cu128 runtime is verified and left alone instead of being reinstalled on every Repair.
- CUDA readiness verification now launches a real kernel (not just `torch.cuda.is_available()`), so a stale or broken CUDA runtime is caught and repaired before a separation run starts instead of failing partway through.
- A CUDA architecture/kernel failure is now classified and surfaced as such, instead of falling through as a generic error or being confused with a model-download/network failure.
- Fixed an offline Drum Kit Split NVIDIA payload defect where both `onnxruntime` and `onnxruntime-gpu` could be requested together, which could silently leave CUDA acceleration unavailable.

DrumSep / Kit Split correctness fixes (all platforms):
- UVR-equivalent DrumSep MDXC reconstruction: forensic A/B testing against real UVR 5.6.0 output (byte-identical checkpoint, YAML config, source audio, and settings) found the DrumSep MDXC path (the Jarredou MDX23C model) diverged meaningfully only on the Snare stem. Reproducing UVR's own chunk-building and accumulation strategy for that path closes the gap: Snare correlation against real UVR output moves from 0.68 to 0.9998, verified on real CUDA hardware through both the direct helper CLI and the production Direct Kit / Kit Split entrypoints.
- DrumSep no longer pre-attenuates already near-full-scale source audio before separation: `normalization_threshold` is now explicitly set to `1.0` (audio-separator's previous default of `0.9` discarded headroom with no clipping-prevention benefit), matching UVR's own default of no output-level renormalization.
- macOS DrumSep now always routes through the same UVR-equivalent MDXC reconstruction used on Windows/Linux, instead of a legacy direct-demix path that bypassed it.
- Kit Split (Drum Kit extraction) now identifies each separator output by the generator's own stem token instead of substring-matching the output filename, so a source file whose name happens to contain a stem-like word can no longer be misclassified.
- A stem-amplification default that silently drifted across audio-separator versions (`0.6` on macOS's bundled `0.23.0`, `0.0` on Windows/Linux's `0.34.1`) is now explicitly disabled everywhere, version-neutrally, so naturally-quiet DrumSep stems (Toms/Ride/Crash) are no longer force-amplified on macOS while Windows/Linux left them untouched.

## Historical: what was new in 2.3.0.6 / 2.3.0.7
2.3.0.6 (narrow corrective release on the official 2.3.0.4 line):
- Intel Mac Drum Kit Split crash fixed; when a kit split genuinely cannot run, STEMwerk now fails with a safe, explicit message instead of crashing.
- DrumSep / Direct Kit checkpoint resolution fixed: the audio-separator catalog checkpoint resolves to the managed canonical checkpoint and configuration; no more processing-time checkpoint alias copies.
- Verify / Check-only is strictly read-only and no longer writes to your settings.
- Auto device selection on GPU-less machines now selects the best available device instead of silently failing.
- Runtime verification imports NumPy and Numba and runs a compiled Numba JIT probe; the macOS constraints pin NumPy 1.26.4 as the numba-compatible combination.
- Apple Silicon Repair safety: Repair verifies the complete bundled recovery payload before any `.venv` rebuild cleanup; a bundled Apple Silicon installer ships as a `2.3.0.6` release asset.
- Support bundle diagnostics now include current runs, current-session evidence, and policy events.
- Various i18n corrections (including restored German umlauts).

2.3.0.7 (ReaPack distribution hotfix):
- Fixes ReaPack installs on Linux (managed Python 3.12) failing Setup/Repair with `audio_separator_install_failed`: the managed diffq wheel was missing from the ReaPack package.
- Recovery on Linux: update via ReaPack, then run `STEMwerk: Setup` → Repair once.
- No new installer assets — the `2.3.0.6` packages and checksums remain current; scripts update via ReaPack.

## Historical known issue: Apple Silicon Repair (2.3.0.6/2.3.0.7)
This issue applied to the old `2.3.0.6`/`2.3.0.7` releases and is fixed in current versions (`2.3.1.0` introduced a proper online Repair; `2.3.1.1` ships the portable arm64 FFmpeg/ffprobe payload in the bundled Apple Silicon package).

On those old releases, Setup → Repair on Apple Silicon required the bundled payload. If Repair failed with `apple_silicon_requires_bundled_payload` (or a numpy/numba conflict), the workaround was:
1. Download `STEMwerk-2.3.0.6-bundled-apple-silicon.pkg` from the [2.3.0.6 release page](https://github.com/flarkflarkflark/STEMwerk-reaper/releases/tag/v2.3.0.6).
2. Install that pkg FIRST.
3. Then run `STEMwerk: Setup` → Repair in REAPER.
4. Afterwards, let ReaPack update you to `2.3.0.7`.

On `2.3.0.6`/`2.3.0.7`, installing the small `STEMwerk-2.3.0.6.pkg` over a bundled install removed the bundled payload. A proper online Repair (no bundled payload needed) shipped in `2.3.1.0`.

## Platform screenshots
### Windows
![STEMwerk 2.3 Windows Kit Split](docs/assets/stemwerk-2.3-windows-kit-split.png)

### Linux (AMD ROCm)
![STEMwerk 2.3 Linux AMD ROCm Kit Split](docs/assets/stemwerk-2.3-linux-amd-rx9070-kit-split.png)

### Linux (NVIDIA CUDA)
![STEMwerk 2.3 Linux NVIDIA CUDA Kit Split](docs/assets/stemwerk-2.3-linux-nvidia-rtx3060-kit-split.png)

### macOS (Apple Silicon / MPS)
![STEMwerk 2.3 macOS Kit Split](docs/assets/stemwerk-2.3-macos-kit-split.png)

## Features
- Stem separation for vocals, drums, bass, other, and drum-kit workflows
- Time selection and per-item workflows for multi-item tracks
- New-tracks or in-place replacement as takes
- Presets for quick workflows
- Batch and multi-track processing queue
- Device selection with CPU and GPU fallback
- Local-first processing with transparent logs

## Who is this for?
- Producers and remixers who need quick stems without leaving REAPER
- Editors and podcasters cleaning dialog or music beds
- Sound designers and educators building isolated parts
- Anyone who wants a fast local stem workflow

## Requirements
- 64-bit REAPER
- 64-bit Windows, Linux, or macOS
- Internet access is recommended for first-time setup, runtime/package installation, and first model download
- Enough free disk space for runtime files, package cache, temporary files, model cache, and output stems

Recommended free space:
- Windows standard installer: at least 8 GB free during first setup
- Windows NVIDIA CUDA and Linux ROCm setups may need more
- Bundled installers include Python and FFmpeg, but can still require backend package and model downloads
- Large offline allmodels installers need additional free space for the installer itself, extracted assets, cache, and output stems

### GPU compatibility and tested hardware (2.3.1.3)

STEMwerk supports CPU processing on the platforms listed below. GPU acceleration depends on the operating system, driver, installed runtime and selected separation method. **This is a tested-hardware reference, not an exhaustive GPU certification list**; supported backend does not mean that every GPU model and every workflow has been validated.

| Platform | Backend | Named hardware with validation evidence | Scope / qualification |
|---|---|---|---|
| Windows | NVIDIA CUDA | GeForce RTX 3060; GeForce RTX 50-series / Blackwell (real-hardware validation for the #118 fix) | CUDA runtime and affected processing routes tested; other models require a compatible NVIDIA driver and runtime |
| Windows | AMD DirectML | Radeon RX 9070; Radeon 780M integrated graphics | Tested processing and scheduler cases; integrated GPUs may require lower concurrency |
| Linux | NVIDIA CUDA | GeForce RTX 3060 Laptop GPU | Tested normal and drum workflows on NVIDIA Linux hardware |
| Linux | AMD ROCm | Radeon RX 9070 | Tested ROCm processing; compatible ROCm/driver installation required |
| macOS Apple Silicon | Apple MPS | Apple M1 (8 GB) | Tested GPU processing; memory-dependent concurrency limits apply |
| macOS Intel | CPU | Intel Mac (CPU path) | Stem Split supported; Direct Kit / Kit Split unsupported by design |

**Additional compatibility case (not officially supported by AMD ROCm):** AMD Radeon RX 6700-series / Navi 22 (`gfx1031`) on Linux may use STEMwerk's narrowly scoped `HSA_OVERRIDE_GFX_VERSION=10.3.0` workaround. It has issue #123 validation evidence, but should **not** be described as officially ROCm-supported or guaranteed to work across drivers and models.

Other compatible hardware may work, but absence from this table means **not individually certified by these release notes**, not automatically incompatible. CPU fallback is available where the selected workflow supports it.

## Backend support

### CPU
- Windows: validated
- macOS Intel: supported
- Apple Silicon: supported
- Linux: supported

### Windows GPU
- NVIDIA CUDA: validated for the installer/runtime path
- AMD DirectML: validated for the installer/runtime path

### Linux GPU
- Linux is supported via ReaPack and the `AppImage` release asset.
- GPU acceleration depends on a compatible CUDA or ROCm environment.
- ROCm support remains hardware and driver dependent.

### Apple Silicon and macOS
- macOS Intel and Apple Silicon are supported through the setup flow.
- Apple Silicon MPS (GPU-accelerated) is validated for this release; it remains hardware and runtime dependent.
- macOS Intel: CPU Stem Split is supported and validated; Direct Kit / Kit Split are unsupported by design on Intel Macs.
- CPU remains a supported fallback path when GPU acceleration is unavailable.

## Downloads

### Recommended install path
- Windows users: use the current Windows installer for both first-time installs and updates. ReaPack is not the recommended Windows install/update route.
- macOS users: use the `.pkg` installer, or ReaPack for existing installs (ReaPack remains the preferred update path for scripts and actions).
- Linux users: use ReaPack (preferred update path for scripts and actions) or the `STEMwerk-2.3.1.3-x86_64.AppImage` release asset.

After install or update, use `STEMwerk: Setup` (`STEMwerk-SETUP.lua`) when runtime verification or repair is needed, then launch `STEMwerk: Main` (`STEMwerk.lua`).

Windows installer note: the installer copies the REAPER script payload to `%APPDATA%\REAPER\Scripts\STEMwerk-reaper`, but REAPER action entries may still need to be registered from inside REAPER. If `STEMwerk:` actions are missing, open `Actions -> Show action list -> ReaScript: Add...`, load `STEMwerk_Setup_Toolbar.lua`, and cancel the toolbar prompt if you only need action registration.

### GitHub release assets for 2.3.1.3
`2.3.1.3` is published at the [current GitHub Release](https://github.com/flarkflarkflark/STEMwerk-reaper/releases/tag/v2.3.1.3) with these five platform assets and the checksum manifest:

| File | Description |
|---|---|
| `STEMwerk-Setup-2.3.1.3.exe` | Windows standard installer |
| `STEMwerk-Setup-2.3.1.3-bundled.exe` | Windows bundled installer |
| `STEMwerk-2.3.1.3.pkg` | macOS installer |
| `STEMwerk-2.3.1.3-bundled-apple-silicon.pkg` | macOS Apple Silicon bundled recovery installer |
| `STEMwerk-2.3.1.3-x86_64.AppImage` | Linux AppImage |
| `SHA256SUMS-2.3.1.3.txt` | SHA256 manifest |

Linux `.deb`, `.rpm` and Arch packages are not part of the published `2.3.1.3` asset set; the AppImage is the Linux release asset.

### Historical 2.3.1.0 / 2.3.1.1 artifact evidence
The repository retains the previous `2.3.1.0`, `2.3.1.1`, and `2.3.1.2` cross-platform artifact names and checksum inventory as historical release evidence. They are not the current `2.3.1.3` release assets.

GitHub also provides automatic source archives (`.zip` / `.tar.gz`) on the release page, but those are not the recommended end-user downloads.

### Large offline allmodels installers (separate / optional)
These large offline/full installers deliberately remain on the `2.3.0.0` line and are not rebuilt for hotfix releases. They remain available separately for users who specifically want the larger offline allmodels installers with bundled runtime/model payloads. They are not part of the current `2.3.1.3` main-artifact matrix; the current bundled Apple Silicon package is runtime-only and contains no models.

The large Windows offline allmodels installers remain at [`2.3.0.0`](https://github.com/flarkflarkflark/STEMwerk-reaper/releases/tag/2.3.0.0) as optional historical downloads. They are not current `2.3.1.3` release assets.

| File | Platform | Download |
|---|---|---|
| `STEMwerk-Setup-2.3.0.0-offline-bundled-cpu-allmodels.exe` | Windows CPU | [Google Drive](https://drive.google.com/file/d/1yfqURi2sllPPdIVu8RepaJmDQKuLyVWX/view?usp=drivesdk) |
| `STEMwerk-Setup-2.3.0.0-offline-bundled-amd-gpu-allmodels.exe` | Windows AMD / DirectML | [Google Drive](https://drive.google.com/file/d/15Lpi_CjcjvZndqdpZevwA76wslcXASkm/view?usp=drivesdk) |
| `STEMwerk-Setup-2.3.0.0-offline-bundled-nvidia-gpu-allmodels.exe` | Windows NVIDIA / CUDA | [Google Drive](https://drive.google.com/file/d/1mS_TmmXBlqPPBbJGZt_YoDC05N7DWZCh/view?usp=drivesdk) |
| `STEMwerk-2.3.0.0-offline-bundled-intel-cpu-allmodels.pkg` | macOS Intel CPU | [Google Drive](https://drive.google.com/file/d/1PAjHndTmYgQkyJ9ZOEqHEUSRYxvCHmQ-/view?usp=drivesdk) |
| `STEMwerk-2.3.0.0-offline-bundled-apple-silicon-mps-allmodels.pkg` | macOS Apple Silicon / MPS | [Google Drive](https://drive.google.com/file/d/1zIKV3BrYoNFjQzw34mTox7wV60nZ5bts/view?usp=drivesdk) |

No current public Linux large offline allmodels download URLs are listed here because those larger Linux offline builds were not part of the public lightweight `2.3` release set.

### Runtime and model downloads
Setup/Repair installs or downloads the required runtime, models and other assets during runtime preparation. Processing never automatically downloads a required model or asset: if one is missing when processing starts, STEMwerk fails closed before doing work and directs the user back to Setup/Repair.

Approximate model-cache downloads:
- `Fast` (`htdemucs`): about 84 MB
- `Quality` (`htdemucs_ft`): about 337 MB
- `6-Stem` (`htdemucs_6s`): about 55 MB
- Kit Split (DrumSep) models are handled by the separate DrumSep runtime and model setup and can require additional downloads.

Bundled installers include Python + FFmpeg, but not necessarily every backend package and model cache. Large offline/allmodels installers are separate assets for users who need more complete offline model payloads.

## Code signing policy

Free code signing provided by [SignPath.io](https://signpath.io/), certificate by [SignPath Foundation](https://signpath.org/).

Project roles:

- Committer, reviewer and approver: Ben van Essen (`flarkflarkflark`)

Privacy policy:

STEMwerk processes audio locally. It only connects to network services when requested or required by the user for downloading open-source runtime components, dependencies, models, updates or release files. STEMwerk does not transmit users' audio files or REAPER projects to the maintainer.

## Installation

### Recommended
1. Windows: use the current Windows installer release asset.
2. macOS: use the current `.pkg` installer or install through ReaPack.
3. Linux: use ReaPack or the current `STEMwerk-2.3.1.3-x86_64.AppImage` release asset.
4. In REAPER, run `STEMwerk: Setup` (`STEMwerk-SETUP.lua`) when prompted or when runtime verification or repair is needed.
5. Start the main UI with `STEMwerk: Main` (`STEMwerk.lua`).

Notes:
- On Windows, the installer is the preferred path for both first-time setup and updates.
- On macOS and Linux, `STEMwerk: Setup` is the normal in-REAPER setup and repair entry point.
- ReaPack installs scripts and actions; runtime validation still happens through `STEMwerk: Setup`.

### Manual or developer install
1. Install a supported 64-bit Python 3 version and ensure it is on your `PATH`.
2. Clone or download this repository.
3. In REAPER, open `Actions -> Show action list -> ReaScript: Add ReaScript...`
4. Load and run `scripts/reaper/STEMwerk-SETUP.lua`.
5. Then run `scripts/reaper/STEMwerk.lua`.

### ReaPack
Repository URL:

```text
https://raw.githubusercontent.com/flarkflarkflark/STEMwerk-reaper/main/index.xml
```

To add the repository:
1. In REAPER, open `Extensions -> ReaPack -> Import repositories...`
2. Add the URL above.
3. Open `Browse packages...`
4. Search for `STEMwerk`.
5. Install or update the package.
6. Synchronize packages.

After installing or updating via ReaPack, run `STEMwerk: Setup` once.

> **Windows note**: ReaPack is not the recommended Windows install or update route. Use the current Windows installer for both first-time installs and updates.

## Windows Notes
- The current stable Windows target is `2.3.1.3`.
- The small Windows patch-only path is retired.
- Existing Windows users should uninstall older STEMwerk versions first, then install the full online or bundled `2.3.1.3` installer.
- NVIDIA users on an existing Windows install: running the `2.3.1.3` installer (Repair) automatically detects and migrates a CUDA runtime from the previous `2.3.1.1` release; no manual steps are required.
- After install, run `STEMwerk-SETUP.lua` once to verify paths and runtime state.
- If setup still reports missing runtime or bootstrap pieces, rerun the installer first, then rerun `STEMwerk-SETUP.lua`.

## REAPER Action List
For normal use:
- `STEMwerk: Setup` (`STEMwerk-SETUP.lua`)
- `STEMwerk: Main` (`STEMwerk.lua`)
- `STEMwerk: Karaoke`
- `STEMwerk: Vocals Only`
- `STEMwerk: Drums Only`
- `STEMwerk: Bass Only`
- `STEMwerk: All Stems`
- `STEMwerk: Kit Split`
- `STEMwerk: Direct Kit`
- `STEMwerk: Vocals HQ`
- `STEMwerk: Vocals De-Reverb`
- `STEMwerk: Explode Takes (In Place)`

Windows installer note:
- If STEMwerk does not appear in REAPER Actions after install, open `Actions -> Show action list -> ReaScript: Add...` and first try `STEMwerk_Setup_Toolbar.lua` from `%APPDATA%\REAPER\Scripts\STEMwerk-reaper`.
- If you prefer manual registration, load only `STEMwerk-SETUP.lua`, `STEMwerk.lua`, `STEMwerk_Drum_Kit_Split.lua`, `STEMwerk_Direct_Kit.lua`, `STEMwerk_Vocals_HQ.lua`, `STEMwerk_De-Reverb.lua`, and `STEMwerk_Explode_Takes.lua`.
- Do not load every `.lua` file in that folder, and do not load files under `scripts/reaper/_internal/`.
- `STEMwerk_AI_Separate.lua` is a compatibility wrapper for older action bindings and is not needed on a fresh install.

Internal or troubleshooting content:
- Files under `scripts/reaper/_internal/` are runtime helpers and not normal user entry points.

## First-run expectations
- First setup can take a while while STEMwerk creates or verifies its runtime, installs backend packages, and downloads the selected model.
- Setup time depends on OS, backend path, internet speed, and package resolver speed.
- This is expected on a first install or major update.

## Troubleshooting
- If setup fails or runtime looks incomplete, run `STEMwerk: Setup`.
- Check the STEMwerk logs shown by the setup/runtime flow to identify the failing step.
- CPU is the safest fallback path if CUDA, DirectML, ROCm, or MPS is unavailable on your machine.
- On Windows, if bootstrap or runtime files are missing, rerun the installer first and then rerun `STEMwerk: Setup`.
