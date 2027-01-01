# STEMwerk 2.4.0.0

## What is new

- Four components, chosen in Setup: Stem Split, Kit Split (with Direct Kit), Vocals HQ and Vocals De-Reverb. Setup downloads the models from their original source.
- Vocals HQ gives vocals and instrumental in the best quality. Vocals De-Reverb gives the dry vocal, its reverb and the instrumental.
- A new Setup on Windows that shows what is happening, and that opens REAPER with the STEMwerk toolbar at the end.
- All workflows can run on an NVIDIA card (tested on a GeForce RTX 3060 Laptop; Vocals HQ and De-Reverb need 6 GB or more). Other cards share the work with the processor.
- New stems go to the project folder by default, so they stay with your project.
- Windows user names with letters such as "ñ", "ä" and "ö" work.
- New toolbar icons with a button for every workflow, and a Help window that is written again in English, Dutch and German.

What you used to do with the presets is now called Stem Split. The presets are still there.

**Updating on Linux or macOS?** Open REAPER and run `STEMwerk: Setup` once after every update, also through ReaPack. Until then Kit Split and Direct Kit can be missing from the window. Your models and settings stay.

## Tested hardware

STEMwerk supports more hardware than we can test ourselves. These combinations were used during the development of 2.4:

| System | Hardware | Used for |
|---|---|---|
| Windows 11 | GeForce RTX 3060 Laptop, 6 GB | All workflows on the graphics card |
| Windows 11 | Radeon RX 9070 | All workflows on the graphics card |
| Windows 11 (virtual machine) | No graphics card | Stem Split and Kit Split on the processor |
| Linux | Radeon RX 9070 | Stem Split, Kit Split and Vocals HQ on the graphics card |
| Linux | GeForce RTX 3060 Laptop, 6 GB | Stem Split, Kit Split and Vocals De-Reverb on the graphics card; Kit Split and Vocals De-Reverb also on the processor |
| macOS 26.7.3 | Apple M1, 8 GB | All workflows on the graphics chip; Stem Split also on the processor |
| macOS 15.7.9 (through OpenCore) | Intel MacBook Pro 11,2, no graphics card used | Stem Split on the processor |

GeForce RTX 50-series (Blackwell) support came in 2.3.1.2 and uses the same CUDA version. Vocals HQ and Vocals De-Reverb have not been tried on it yet.

Good to know:

- Vocals HQ and Vocals De-Reverb can use an NVIDIA card with 6 GB or more and a Radeon RX with 12 GB or more (on Linux, 2.4.0.0 only uses the RTX 3060 Laptop and the RX 9070); the tested cards are in the table. Otherwise they use the processor, which can take up to an hour for three minutes of music. On an Apple M1 with 8 GB they do use the graphics chip, but one minute of music still takes about 6 to 9 minutes.
- On an Intel Mac only Stem Split is available, on the processor.
- With NVIDIA on Windows a first installation of everything needs about 19 GB of free disk space.

Does something not work on your computer? Run "STEMwerk: Save Support Bundle" and [tell us on GitHub](https://github.com/flarkflarkflark/STEMwerk-reaper/issues). The bundle holds no audio, and your user name and song titles are taken out.

## Files

| File | For |
|---|---|
| `STEMwerk-Setup-2.4.0.0.exe` | Windows |
| `STEMwerk-Setup-2.4.0.0-bundled.exe` | Windows, with Python and FFmpeg included |
| `STEMwerk-2.4.0.0.pkg` | macOS on Intel (also works on Apple Silicon, with more to download) |
| `STEMwerk-2.4.0.0-bundled-apple-silicon.pkg` | macOS on Apple Silicon, recommended; with Python and FFmpeg included |
| `STEMwerk-2.4.0.0-x86_64.AppImage` | Linux |
| `STEMwerk-2.4.0.0.ReaperPkg` | Linux and macOS only, with REAPER 7.86 or newer: drag it onto REAPER |
| `SHA256SUMS-2.4.0.0.txt` | Checksums of the installers |

On Windows, always use the Setup, also for updates. ReaPack is meant for Linux and macOS: it only brings the scripts.

### macOS: which package?

| Your Mac | First installation | Update |
|---|---|---|
| Apple Silicon (M1 or newer) | `STEMwerk-2.4.0.0-bundled-apple-silicon.pkg` | The same kind of package as before |
| Intel | `STEMwerk-2.4.0.0.pkg` | `STEMwerk-2.4.0.0.pkg` |

- Not sure which Mac you have? Open the Apple menu and choose About This Mac. "Chip: Apple" means Apple Silicon.
- The small package also works on Apple Silicon, but Setup then downloads more. It stops when the bundled version is already installed; your installation stays as it was. Use the bundled package in that case.
- The small package needs a working FFmpeg on your Mac (`ffmpeg` and `ffprobe` in the same folder). The easiest way is Homebrew: `brew install ffmpeg`. An FFmpeg from another source is also accepted. Setup tells you when it is missing. The bundled package includes FFmpeg.
- Tested with macOS 15.7.9 on an Intel MacBook Pro (through OpenCore) and macOS 26.7.3 on an Apple M1. Other versions have not been tested.
- The packages are not signed or notarized by Apple, so macOS can block them. Compare the checksum with `SHA256SUMS-2.4.0.0.txt`, then open System Settings, Privacy & Security, and choose Open Anyway.
- After every installation or update, also through ReaPack: open REAPER and run `STEMwerk: Setup` once.
- Is STEMwerk not in the Action List yet? Choose `Actions -> Show action list -> ReaScript: Add...` and load `STEMwerk_Setup_Toolbar.lua` from `~/Library/Application Support/REAPER/Scripts/STEMwerk-reaper`. It adds the actions and the toolbar.

## Thank you

STEMwerk is free and open source, and it stands on the work of others. A warm thank you to:

- **Demucs**, by Alexandre Défossez and Meta AI Research: Stem Split
- **aufr33** and **jarredou**: the DrumSep model behind Kit Split and Direct Kit
- **ViperX**: the BS-Roformer model behind Vocals HQ
- **FoxJoy**: the Reverb HQ model behind Vocals De-Reverb
- **Ultimate Vocal Remover** (Anjok07, aufr33 and contributors), for making these models known and available
- **python-audio-separator**, by Andrew Beveridge: the engine that runs them
- The **PyTorch**, **ONNX Runtime** and **FFmpeg** projects
- Everyone who tested STEMwerk and reported problems

The models remain the work of their authors, under their own terms. Are you one of them, and would you like something changed? Please open an issue or write to flarkaudio@pm.me.
