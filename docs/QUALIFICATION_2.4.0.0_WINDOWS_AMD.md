# STEMwerk 2.4.0.0: Windows AMD qualification

Status on 2026-12-25: **not released**. This branch (`dev/2.4.0.0-windows-amd`, based on `176f624`) holds the
Windows AMD work. The automated and worker-level results below are in; the release blockers are listed at the end.

## Test machine

Windows 11 Pro, AMD Ryzen 7 7840HS with Radeon 780M (integrated), AMD Radeon RX 9070 16 GB (external, OCuLink).
AMD acceleration goes through DirectML (torch-directml 0.2.5, torch 2.4.1, audio-separator 0.24.4, Python 3.11).

## Processing matrix

Run with the worker of an installed test copy (not the production installation, not through the REAPER window),
10 s clips, identical Demucs shifts in every run. Downloads were blocked. Seconds, with the agreement with the CPU
result in dB (error relative to the input level; higher is closer).

| Workflow | CPU | Auto (RX 9070) | RX 9070 | Radeon 780M |
|---|---|---|---|---|
| Normal Fast (htdemucs) | 10.4 | 11.9 (123.4) | 11.3 (123.4) | 13.7 (123.0) |
| Quality (htdemucs_ft) | 20.6 | 20.7 (120.3) | 18.5 (120.3) | 24.1 (122.2) |
| 6-Stem (htdemucs_6s) | 11.5 | 13.8 (128.6) | 10.8 (128.6) | 11.7 (128.3) |
| Direct Kit | 58.8 | 16.3 (140.5) | 16.5 (140.5) | 35.8 (140.7) |
| Kit Split | 92.0 | 37.7 (123.1) | 37.2 (123.1) | 60.1 (125.8) |
| Vocals HQ | 160.1 | 57.2 (121.0) | 52.6 (121.0) | not supported |
| Vocal De-Reverb | 182.5 | 67.8 (131.8) | 58.1 (131.8) | not supported |

26 cells pass and 2 are not supported (refused with a device error, no stems, no CPU substitution). Every passing
cell had the expected stems with finite samples, the input length and sample rate, zero lag, GPU work only on the
selected adapter, no network connection, no change to model files and no process left running.

A 240 s song on the RX 9070 (not compared with a CPU run):

| Workflow | Time | Dedicated + shared video memory | Peak committed memory |
|---|---|---|---|
| Vocals HQ | 342 s | 9.6 + 0.6 GB | 12.0 GB |
| Kit Split | 254 s | 5.4 + 1.0 GB | 12.6 GB |

## Silent wrong audio on DirectML

While investigating the Radeon 780M, torch-directml returned wrong audio without raising an error, in an
instrumented diagnostic variant of the model (read-back after every layer). The unmodified product path crashed on
that adapter. Vocals HQ and Vocal De-Reverb are therefore offered on Radeon RX adapters only.

For those two workflows the first block that contains signal is now also computed on the CPU. Below 60 dB
agreement, or on a non-finite value or a different shape, the run stops, REAPER suggests the CPU and nothing is
imported. Verified from the installed copy with a deliberately corrupted GPU result (26 to 30 dB). Correct runs
measured 120 to 133 dB. The check adds about 24 s (Vocals HQ) and 27 s (Vocal De-Reverb) on the RX 9070.

## Automated tests

Full `tests` suite on Windows, Python 3.11, compared by test id with the unchanged base `176f624` on the same host:

| | Total | Passed | Failed | Errors | Skipped |
|---|---|---|---|---|---|
| Base `176f624` | 5075 | 3072 | 1662 | 8 | 333 |
| This branch | 5199 | 3306 | 1550 | 8 | 335 |

No test that passes on the base fails here. 112 failures of the base pass. One test id of the base was replaced by
three per-system ids, which pass. The remaining failures also occur on the base on this host; most come from
running tests written for Linux or macOS on Windows (POSIX shell, symlink privilege, `fcntl`). 25 of them now fail
with a different message than on the base. `tests/test_s1b5_windows_process_handling.py` needs Python 3.12 and was
run separately: 149 passed, 35 skipped.

## Limitations

- Only the RX 9070 was tested as a discrete card. Other Radeon RX cards are allowed but untested.
- Vocals HQ and Vocal De-Reverb used about 10 GB of video memory, also on 10 s clips. Cards with 8 GB are untested.
- The CPU comparison covers the first block with signal only. A later block that goes wrong is not detected.
- Demucs and MDX23C DrumSep also run on torch-directml with no output comparison, so the same kind of silent error
  is possible there in principle. It was not observed (above 120 dB on both adapters, 10 s clips).
- Vocals HQ and Vocal De-Reverb need local model files that STEMwerk does not download.

## Not yet proven

- A fresh installation with the real installer, and a machine without Python or the Visual C++ runtime.
- An upgrade from 2.3.1.3 with the current build. An earlier build upgraded successfully, but Drum Separation then
  failed because a script was missing from the package. That is fixed and covered by a package completeness test.
- The current build inside a real REAPER window: Component Setup screen, device list, Cancel, Undo/Redo.
- Linux and macOS. Shared code changed and was only run on Windows.
- Installers built during qualification are unsigned and were built before these commits.

## Open before release

- `index.xml`: add `stemwerk_drumsep_launcher.py` and `stemwerk_drum_identity.py`.
- Version lines in the three Windows setup guides and the license file still say 2.3.1.3.
- Build `STEMwerk-Setup-2.4.0.0.exe` and `STEMwerk-Setup-2.4.0.0-bundled.exe` from the same commit, test each in a
  clean VM, and state in the guides that the bundled version still downloads packages and models.
- Run the test suite on Linux and macOS.

Known and unchanged: the warning for starting STEMwerk from a non-standard folder never appears for an installed
copy (the same on Linux and macOS).
