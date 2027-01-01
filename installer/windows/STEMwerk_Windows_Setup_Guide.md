# STEMwerk Windows Setup Guide

This guide is for the Windows installer build of STEMwerk 2.4.0.1.

## What the installer attempts to do

If setup completed without errors, the Windows installer:

- installed the STEMwerk REAPER scripts
- prepared the STEMwerk runtime under `%LOCALAPPDATA%\STEMwerk`
- created or updated the Python environment used by STEMwerk
- checked FFmpeg and the core runtime packages
- installed bundled Kit Split runtime and offline model payloads when included in the installer

If you saw an error during setup, or the `STEMwerk: Setup` screen reports a problem, one or more of these steps may not have actually completed. Check `%LOCALAPPDATA%\STEMwerk\logs\bootstrap.log` before assuming any of the above finished successfully.

The Windows installer remains the recommended fresh-install and repair route on Windows.

On a computer that does not have STEMwerk yet, download the installer, then install `2.4.0.1` fresh.

To update an older Windows STEMwerk install, run the new installer over it. Do not uninstall first: the installer updates the scripts and the runtime in place and keeps your models.

## Installer types

- `online installer`: smaller installer; it can download runtime or model assets when needed
- `bundled installer`: includes Python and FFmpeg. It is not an offline installer: setup still downloads the Python packages and the models, so it needs an internet connection
- `offline-bundled ... allmodels installer`: includes the bundled runtime payloads needed for a fully offline install for its target backend

The large offline allmodels installers remain on the `2.3.0.0` release line and are still valid unless you specifically need the latest Windows setup/runtime fixes from `2.4.0.1`.

## Offline allmodels variants

If you downloaded an offline allmodels installer, the filename indicates the bundled backend:

- `offline-bundled-cpu-allmodels`: CPU Kit Split runtime and offline models
- `offline-bundled-nvidia-gpu-allmodels`: NVIDIA/CUDA Kit Split runtime and offline models
- `offline-bundled-amd-gpu-allmodels`: DirectML Kit Split runtime and offline models

These installers are intended to complete setup fully offline from bundled wheels and payloads for their target runtime.

## What to do next

1. Choose `Open REAPER` on the last page of Setup. STEMwerk adds its actions, asks once whether to add a toolbar, and checks the installation. If REAPER is not installed yet, the button reads `Get REAPER`.
2. If `STEMwerk` actions are already visible, run `STEMwerk: Setup` if you want to check the runtime.
3. The component screen checks the installation when it opens; use `Refresh` to check again.
4. Run `Stemwerk: Main` from the Actions menu for normal use.
5. If `STEMwerk` actions are missing, open `Actions -> Show action list -> ReaScript: Add...`.
6. Preferred one-time registration helper:
   `C:\Users\<Username>\AppData\Roaming\REAPER\Scripts\STEMwerk-reaper\STEMwerk_Setup_Toolbar.lua`
7. That helper registers the normal STEMwerk actions inside REAPER. If you only need the actions, choose `Not now` when it asks about the toolbar.

## Components

The installer sets up the components you select. Run it again at any time to add, repair or remove one.

| Component | What you get | Model files |
| --- | --- | --- |
| Stem Split | Fast, Quality and 6-Stem | downloaded by the installer |
| Kit Split | Direct Kit and Kit Split | downloaded by the installer |
| Vocals HQ | vocals and instrumental, ViperX model | downloaded by the installer |
| Vocals De-Reverb | dry vocal, vocal reverb and instrumental | downloaded by the installer |

The installer downloads the Vocals HQ and Vocals De-Reverb models only when you select those components, and shows the source and size before you confirm. They come from the Ultimate Vocal Remover project on GitHub (`TRvlvr/model_repo` and `TRvlvr/application_data`): about 0.6 GB for Vocals HQ and 0.7 GB for both, because they share the ViperX model. Every file is checked for size and SHA-256 before it is used. STEMwerk never downloads a model while processing. The models are by ViperX and FoxJoy; no licence is stated for the model files.

If the source cannot be reached, or you prefer not to download, put the files in a folder and select it on the `Processing and model storage` page; they are copied from there. Use these exact names. Both components need the first two files, Vocals De-Reverb also needs the third:

- `model_bs_roformer_ep_317_sdr_12.9755.ckpt` (639,331,213 bytes)
- `model_bs_roformer_ep_317_sdr_12.9755.yaml` (2,273 bytes)
- `Reverb_HQ_By_FoxJoy.onnx` (66,780,123 bytes)

### Graphics cards for Vocals HQ and Vocals De-Reverb

- NVIDIA: a card with 6 GB of video memory or more can be used, when the installer has verified it for these components. Tested on a GeForce RTX 3060 Laptop (6 GB); not yet tried on an RTX 50-series card, and other models are not individually tested. A card with less memory uses the CPU.
- AMD: a Radeon RX card with 12 GB of dedicated video memory or more can be used, because these models need about 10 GB there. Tested on a Radeon RX 9070 only. STEMwerk compares the first block with the CPU; if they differ it stops and imports nothing. Choose `CPU` then.
- Every other graphics card uses the CPU, which is much slower: up to an hour for three minutes of music.
- On a Radeon 780M they are shown as not available, because DirectML crashes on these models. `Auto` uses the CPU. The other workflows can still use the 780M.

## Setup and repair

On Windows, install, update, and repair are handled by the STEMwerk installer, not by `STEMwerk: Setup` inside REAPER. `STEMwerk: Setup` shows the same component screen as on Linux and macOS: which components are installed and verified, per runtime. It installs nothing. On that screen:

- `Refresh` checks the installation again
- `Save Support Bundle` collects diagnostics
- `Change or repair…` opens the STEMwerk installer that was kept at `%LOCALAPPDATA%\STEMwerk\installer`, or the download page when there is none

If the screen reports a problem, re-run the same STEMwerk installer (online or bundled) you used before; it repairs the runtime in place. Re-run it also when the installed script payload is missing or damaged, or when you want to reinstall bundled payloads.

Uninstall removes STEMwerk runtime data and installed STEMwerk REAPER scripts. It asks whether to also delete the downloaded models in `%LOCALAPPDATA%\STEMwerk\models`; the default is No. Your projects, REAPER settings and a custom model folder are kept.

## When something is missing

1. First confirm the installed script folder exists:
   `%APPDATA%\REAPER\Scripts\STEMwerk-reaper`
2. If the folder exists but no `STEMwerk` actions appear, REAPER has not registered the scripts yet.
3. In REAPER, open `Actions -> Show action list -> ReaScript: Add...`.
4. Preferred one-time registration helper:
   `STEMwerk_Setup_Toolbar.lua`
5. If you do not want to use the helper, manually load only:
   `STEMwerk-SETUP.lua`, `STEMwerk.lua`, `STEMwerk_Drum_Kit_Split.lua`, `STEMwerk_Direct_Kit.lua`, `STEMwerk_Vocals_HQ.lua`, `STEMwerk_De-Reverb.lua`, `STEMwerk_Explode_Takes.lua`
6. Do not load every `.lua` file in the folder.
7. Do not load files under `_internal\`.
8. `STEMwerk_AI_Separate.lua` is a compatibility wrapper for older installs and is not needed on a fresh install.
9. After registration, run `STEMwerk: Setup` and check the component screen. If it reports a problem, re-run the STEMwerk installer to repair the runtime.
10. Use `Save Support Bundle` when asking for help.

## Old STEMwerk entries in the action list

Earlier installations and test copies can leave several `STEMwerk` entries in the REAPER action list. They look alike but start different files. Current scripts are in `%APPDATA%\REAPER\Scripts\STEMwerk-reaper`. Remove the entries that point somewhere else; the installer does not change your action list.

## Support bundles

Support bundles are stored at:

`%APPDATA%\REAPER\STEMwerk-support-bundles\`

Each save creates both:

- `STEMwerk-support-bundle-YYYYMMDD-HHMMSS\`
- `STEMwerk-support-bundle-YYYYMMDD-HHMMSS.zip`

Attach the `.zip` when contacting support.

A support bundle includes, where available:

- bootstrap/runtime logs
- state/capabilities files
- recent run logs/artifacts
- `support_bundle_timings.txt`
- `processing_summary.txt`

Support bundles intentionally exclude audio, model, wheel, binary, and runtime payload files.

## Parallel vs Sequential (Multi-track)

STEMwerk can process multi-track jobs in parallel when Parallel is enabled and the selected backend/job layout supports it.

It may fall back to Sequential for stability depending on backend, device choice, job layout, time selection/item isolation, or when only one job is queued.

The progress window shows the active mode and the fallback reason when a fallback happens.

## Open the setup log

Bootstrap/setup log:

`%LOCALAPPDATA%\STEMwerk\logs\bootstrap.log`

`Save Support Bundle` includes it.

## What scripts are for normal use

Normal use:

- `STEMwerk: Setup`
- `Stemwerk: Main`
- `Stemwerk: Karaoke`
- `Stemwerk: Vocals Only`
- `Stemwerk: Drums Only`
- `Stemwerk: Bass Only`
- `Stemwerk: All Stems`
- `Stemwerk: Kit Split`
- `Stemwerk: Direct Kit`
- `Stemwerk: Vocals HQ`
- `Stemwerk: Vocals De-Reverb`
- `Stemwerk: Explode Takes (In Place)` for selected multi-take items

Support and repair:

- `STEMwerk: Save Support Bundle`

Optional setup convenience:

- `STEMwerk_Setup_Toolbar.lua`

Compatibility wrapper:

- `STEMwerk_AI_Separate.lua` exists so older REAPER action bindings do not break, but new installs should use `STEMwerk.lua`.
