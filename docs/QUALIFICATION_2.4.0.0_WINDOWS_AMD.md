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

The matrix ran Kit Split with the Quality drum extraction (`htdemucs_ft`) only. Fast and 6-Stem extraction were run
on Auto (RX 9070) in the REAPER test below, not on the CPU or the 780M.

A 240 s song on the RX 9070 (not compared with a CPU run):

| Workflow | Time | Dedicated + shared video memory | Peak committed memory |
|---|---|---|---|
| Vocals HQ | 342 s | 9.6 + 0.6 GB | 12.0 GB |
| Kit Split | 254 s | 5.4 + 1.0 GB | 12.6 GB |

## Test in REAPER by hand

A user clicked through an isolated REAPER 7.86 with an installed test copy, 10 s clips, DirectML. All 17 steps passed:
start, Component Setup, opening the installer from "change or repair", the device list, Mix Stems (Fast, Quality,
6-Stem), Undo/Redo, Direct Kit, Kit Split (Fast, Quality, 6-Stem), Vocals HQ, Vocal De-Reverb, explicit 780M, RX 9070
and CPU, Cancel on a 240 s clip and the remembered device choice. Production REAPER and STEMwerk were not changed.

Found in this test and fixed afterwards:

- Component Setup opened a black console window while it checked the components. Confirmed gone in the same REAPER.
- Mix Stems and the first stage of Kit Split showed no percentage on DirectML. Confirmed with the worker on a 240 s
  clip; not yet seen again in the REAPER window.

Fixed after this test and covered by automated tests (what has been seen since is listed below):

- The Direct Kit completion screen names the card.
- Vocals HQ and De-Reverb tracks and takes are named after the source track and item. The greyed 780M line stays
  inside its box, device buttons use the short card names, two status lines that stayed English are translated, the
  one-stage Vocals HQ bar no longer says "Stage", and "bron item" is one word.
- While the processor checks the graphics card (about half a minute) the progress window says so.
- Cancel removes the copy of the input audio; a file that is still open is removed at the next run. Cancel was run
  from the installed copy for Fast, Vocals HQ and Vocal De-Reverb, both while computing and right after the start:
  no process, no stem and no input copy left (6 of 6).
- Component screen: long German texts wrap instead of being cut off (checked on a rendered screen).
- Installer: the button captions fit, the Ready page names the button, and the failure page gives the cause and
  preselects the setup log. Checked by tests and seen in screenshots of a rehearsal build of the installer.
- Installer progress page: four steps (Preparing, Python and FFmpeg, Components, Final check), only the chosen
  components with a counter, model downloads in MiB, step and component names in EN, NL and DE. German setup texts
  use umlauts.
- Installer Cancel: stops during a model download (the partial file is removed) or between steps; a running software
  install finishes first. In a rehearsal build with real downloads, cancel was run in EN, NL and DE: no partial file,
  the 12 model files already present unchanged; running it again after a cancel completed all four components. The
  buttons were pressed by script.

Second round, same day: a script operated the rehearsal installer and the test REAPER with injected mouse clicks,
in Dutch, and each screen was judged from screenshots. It is not a test by a person.

- Installer: all pages, a cancel during the De-Reverb download through the title bar and the Cancel button (the
  question was answered No, then Yes), a second run that fetched only the missing 64 MiB, a third run with nothing
  to change, and a run without a source that ended on the failure page.
- REAPER: the component screen with all four components ready, in NL, DE and EN, and no console window when it
  opens; Direct Kit with its completion screen naming the RX 9070; Mix Stems Fast on a 240 s clip with percentage,
  segment counter and remaining time; the 780M line and the processor-check message for Vocals HQ.
- Not seen again: the track names of Vocals HQ and De-Reverb, and the percentage in the first stage of Kit Split.

Found in the second round and fixed:

- The failure page was taller than the window and lost its last lines. It now shows the cause, the advice and the
  setup log row. Seen again in NL with clicks; EN and DE in screenshots.
- The component list gave the full De-Reverb size with the shared model already present, and the Ready page kept
  "auto" and an English component name in Dutch.
- With "Open setup log" ticked, Setup stayed running until Notepad was closed.
- A short click on Cancel during processing was often ignored: the progress windows read the mouse button only when
  they drew a frame. This is also how 2.3.1.3 behaves. Measured with Vocals HQ and 50 ms clicks, first click only:
  3 of 8 before the fix, 12 of 12 (one track) and 10 of 10 (two tracks) after it. With 100 ms clicks before the fix,
  14 of 16.

Found and still open (minor): on the CPU the device is shown as its family and stepping string.

## Vocals HQ and Vocal De-Reverb models

Setup downloads these models when the component is selected and confirmed, never during processing. The sources are
the pinned `TRvlvr` URLs; size and SHA-256 are checked before a file is used. No installer contains them. A folder
with the files can be given instead.

Proven with real downloads into an empty folder: all files match their pinned size and SHA-256; a connection cut
after 120 MB was retried and succeeded; a Setup killed after 224 MB left no model file behind and the next run
succeeded (it starts again, it does not resume); a damaged and a truncated file were set aside and downloaded again;
a damaged file in the user's own folder was refused.

No licence that forbids this download was found, and none that permits it: Ultimate Vocal Remover states that its
MIT licence covers its code only, and the `TRvlvr` model repositories carry no licence. The authors are credited in
`THIRD_PARTY_NOTICES.md`.

## Video memory limit for Vocals HQ and Vocal De-Reverb

These two workflows use about 10 GB of video memory. A supported Radeon with less than 12 GB of dedicated memory is
treated like the 780M: Auto runs on the CPU and says so, and choosing the card is refused with the reason in English,
Dutch and German. The size is read from DXGI (`DedicatedVideoMemory`); the limit in code is 11 GiB, because a 12 GB
card reports slightly less than 12 GiB. A size that cannot be read counts as not enough.

Checked on this machine: the real readings (RX 9070 15.87 GiB accepted, 780M 0.41 GiB) and the whole path with the
reading replaced by 8 GB and by "unreadable". No card with less than 12 GB was available.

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
| This branch | 5265 | 3370 | 1552 | 8 | 335 |

No test that passes on the base fails here. 110 failures of the base pass, and one more
(`test_od7_deferred_gate.py::test_a_failure_outside_the_list_fails_the_gate`) passes in some runs and not in
others on this host, with or without the latest commits. Seven test ids of the base were replaced along with the
behaviour they described. One new test fails on this host:
`test_real_provisioner_through_the_bootstrap_reports_an_unreachable_source` starts the Linux bootstrap through
`/bin/sh`, which Windows Python cannot start, like its older sibling tests in the same file. Run with Git's `sh` and a
real Python 3.11, it passes. The other failures also occur on the base on this host; most come from running tests
written for Linux or macOS on Windows (POSIX shell, symlink privilege, `fcntl`). 27 of them now fail with a different
message than on the base. `tests/test_s1b5_windows_process_handling.py` needs Python 3.12 and was run separately:
149 passed, 35 skipped.

## Limitations

- Only the RX 9070 was tested as a discrete card. Other Radeon RX cards are allowed but untested.
- Vocals HQ and Vocal De-Reverb used about 10 GB of video memory, also on 10 s clips. Cards with less than 12 GB are
  therefore not offered for them; the other workflows were not tested on such a card.
- The CPU comparison covers the first block with signal only. A later block that goes wrong is not detected.
- Demucs and MDX23C DrumSep also run on torch-directml with no output comparison, so the same kind of silent error
  is possible there in principle. It was not observed (above 120 dB on both adapters, 10 s clips).
- Vocals HQ and Vocal De-Reverb need their models to be downloaded by Setup, or supplied in a folder.

## Not yet proven

- A fresh installation with the real installer, and a machine without Python or the Visual C++ runtime.
- An upgrade from 2.3.1.3 with the current build. An earlier build upgraded successfully, but Drum Separation then
  failed because a script was missing from the package. That is fixed and covered by a package completeness test.
- Behaviour on a real Radeon with less than 12 GB of video memory.
- The installer at 150% display scaling (only imitated with a larger font; screenshots at 125% are real), and the
  component screen at 125% and 150%.
- Linux and macOS. Shared code changed, including the model download, and was only run on Windows.
- Installers built during qualification are unsigned and were built before these commits.

## Open before release

- `index.xml`: add `stemwerk_drumsep_launcher.py` and `stemwerk_drum_identity.py`.
- Version lines in the three Windows setup guides and the license file still say 2.3.1.3.
- Build `STEMwerk-Setup-2.4.0.0.exe` and `STEMwerk-Setup-2.4.0.0-bundled.exe` from the same commit, test each in a
  clean VM, and state in the guides that the bundled version still downloads packages and models.
- Run the test suite on Linux and macOS.

Known and unchanged: the warning for starting STEMwerk from a non-standard folder never appears for an installed
copy (the same on Linux and macOS).
