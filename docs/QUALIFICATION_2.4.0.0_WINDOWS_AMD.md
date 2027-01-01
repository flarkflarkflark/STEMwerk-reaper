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

After the second round the user ran Kit Split, Vocals HQ and Cancel with the mouse in the test REAPER: all three were
good.

Fixed after that, covered by automated tests and not yet seen in REAPER: the remaining time of a phase counted only
the current pass of a model that runs several passes (`htdemucs_ft`, and Quality for the normal stems); at 8% it showed
0:26 while the phase still needed about 2:25.

Found and still open (minor): on the CPU the device is shown as its family and stepping string.

## Upgrade and the last two repair rounds

The user upgraded their own installation from 2.3.1.3 to 2.4.0.0 (`0add11d`) with the installer. It succeeded and that
build is in daily use. This is the user's report; the installation was not inspected.

First repair round (`de1e663`, `5052234`, `4596fba`):

- Setup and paths: Component Setup applies the same Radeon memory rule as processing; a clean runtime rebuild keeps the
  model folder and component choices; bundled models are unpacked where Setup looks for them; folders and Windows user
  names with non-ASCII characters or `[ ]` work (at `0add11d` a user name such as "Jörg" could not process at all); a
  drive root works as the model folder.
- Support bundle: DirectML DrumSep records are no longer reported as invalid; media and project paths are hidden.
- Stems are kept in the project folder by default. An unsaved project uses the Temp folder and says so. A stored Temp
  choice is asked about once. A copy is verified before the original is removed and nothing is overwritten.
- Run in the test REAPER on DirectML: Kit Split, Vocals HQ and De-Reverb with a saved and an unsaved project, with
  Undo and Redo. After this round the user ran six check steps in the test REAPER; all passed.

Second repair round, after that:

- The storage question is answered only by one of its two buttons. Esc, the close button or a click outside changes
  nothing and the question returns.
- Stem file names no longer repeat the source's audio extension ("mix - Kick.wav"). Other dots stay, and an existing
  file is not overwritten.
- Folder chooser without js_ReaScriptAPI: only a marked, existing, full path is accepted. Cancelling and failing are
  told apart; after a failure the old folder stays and the typed field opens with a message. A stored folder that is
  not a folder is asked for again instead of failing the run. Tried in the test REAPER with a normal user profile
  (non-ASCII folder and Cancel). The error text that had been stored as a folder came from the simulated test profile,
  which had no Desktop folder.
- Ctrl+V in the folder field works without SWS through the system clipboard. Copy and cut still need SWS.
- An unsaved project is explained under "Project" in Advanced mode, before processing in Simple mode, and in the
  warning colour on the result screen.
- A passed DirectML output check is remembered (see "Silent wrong audio on DirectML").

## Vocals HQ and Vocal De-Reverb models

Setup downloads these models when the component is selected and confirmed, never during processing. The sources are
the pinned `TRvlvr` URLs; size and SHA-256 are checked before a file is used. No installer contains them. A folder
with the files can be given instead.

Proven with real downloads into an empty folder: all files match their pinned size and SHA-256; a connection cut
after 120 MB was retried and succeeded; a Setup killed after 224 MB left no model file behind and the next run
succeeded (it starts again, it does not resume); a damaged and a truncated file were set aside and downloaded again;
a damaged file in the user's own folder was refused.

What Ultimate Vocal Remover says (README, `THIRD_PARTY_NOTICES.md` and model catalogue of its `master` branch at
`d086c9d`, read 2026-12-25):

- Its README addresses third-party developers who use UVR's code or models and asks them to credit UVR and its
  developers ("please honor the MIT license by providing credit to UVR and its developers"). So UVR expects other
  programs to use the models with credit.
- The same README and notices say the MIT licence covers UVR's code only: each model belongs to its authors and
  keeps their licence, which is to be followed along with crediting them. UVR therefore does not, and cannot, grant a
  licence for these two models, which it did not publish under its own.
- UVR's model catalogue records a licence for 66 of 171 models, and none for BS-Roformer-Viperx-1297 or Reverb HQ by
  FoxJoy. The `TRvlvr` repositories the files come from carry no licence.

So credit is given as asked (UVR and its developers, ViperX and FoxJoy, in `THIRD_PARTY_NOTICES.md`), no term that
forbids the download was found, and no licence from the model authors was found either.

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

A check that passes, in a run that also succeeds, is remembered per model and video card in
`state/directml_selfcheck.json` in the STEMwerk runtime folder, and later runs skip it (they log
`directml_selfcheck=skipped_verified_earlier`). It is repeated when the card name, driver version, Windows build,
torch or torch-directml version, model file hash, check version or STEMwerk version differs or cannot be read. A failed
check removes the remembered result, and an unreadable or read-only file never stops processing. Measured on the
RX 9070 with 10 s clips: Vocals HQ 62.4 s the first time and 24.0 s the second, De-Reverb 60.5 s and 27.2 s, with
identical output samples.

## Speed and setup round

From `ef62e1b`, on the test machine with the RX 9070. "Song" is a 2:50 track at 48 kHz unless stated.

| What | Before | After |
|---|---|---|
| Vocals HQ on the song in REAPER, click to imported tracks | 236 s | 164 s |
| Separation by the model (same song) | 216 s | 153 s |
| Reading the song out of REAPER (2:50 / 5:33) | 6.1 s / 9.6 s | 1.4 s / 1.7 s |
| Wait after the worker is done (Vocals HQ) | 5.4 s | 0.6 s |
| Graphics card check in the first Vocals HQ and De-Reverb run | 24 to 27 s each | none, done by Setup (not in `d662ea6`, see below) |

**Check in Setup.** At the end of the installation the worker loads each chosen Plus model as processing does and
compares one block with the processor, on a signal it makes itself (a sung-like tone with vibrato and reverb; plain
tones or noise made the vocal model answer with near-silence, which a card returning nothing would also pass). ViperX
is checked once for both workflows, adapters that are not offered are not checked, and a result that still counts is
skipped. It took 44 s on this machine and 5 s when there was nothing to do. It stops after 300 s, Cancel skips it,
and whatever does not finish leaves the installation successful and the first processing checks as before. Run with
the real models through the worker (133.6 and 119.5 dB) and in tests with stand-ins. A ReaPack-only update does not run
Setup.

**In `d662ea6` this check did nothing in the real installer.** Seen on the test machine with the online installer:
`bootstrap.log` said "Graphics card check passed", `graphics_check.jsonl` was empty, nothing was remembered, and the
first Vocals HQ in REAPER did the check after all (60 s, then 32 s). Setup started the worker with the base Python that
runs Component Setup instead of the runtime's. That Python has no STEMwerk packages of its own (here: another version of
`audio-separator`), so the worker offered no card, checked nothing and ended with exit code 0, which Setup read as
passed. The tests passed the interpreter in by hand and did not see it.

**Repaired.** The check starts `.venv\Scripts\python.exe` of the runtime; without it Setup logs that the check could not
run. The worker reports each chosen component as checked now, still valid, no suitable card or not remembered, and Setup
logs "passed" only when all are checked or still valid. A Python that cannot check is an error, not a PC without a card.
Run with the installer's own lines, the installed runtime and models (read only) and an empty state folder: 36.8 s, both
checked (133.6 and 119.5 dB), then a 20 s Vocals HQ and De-Reverb run both reported `skipped_verified_earlier`. The
second check took 3.8 s and checked nothing. No installed file changed. The log line "(0 of 0): verifying" at the start
of the component step is gone.

**Remembered check.** The Windows build is now used without the monthly patch number.

**End wait.** Most of it was REAPER starting the output check after the worker: two new Python processes. The worker
now checks its own files and leaves the answer for REAPER; the old check stays as the fallback.

**Reading the song.** Samples are packed a block at a time. 22 old against new comparisons in REAPER gave identical
bytes: play rate, pitch, fades, take volume, channel modes, 44.1 and 48 kHz.

**Separation.** The DirectML network waits for the card after every sixteen attention splits instead of after each.
Against a processor run of the whole song: 115.2 dB (vocals) and 124.9 dB (instrumental), as before; video memory
9.9 GB, as before. Running GLU on the card instead of the processor gave nothing on a whole song (154.5 s against
153.1 s) and is not included, so the log still reports `aten::glu.out` falling back.

**Overlap, research only, nothing changed in the product.** Vocals HQ computes every moment four times.

| Source | 4x | 2x | Vocals difference | Instrumental difference |
|---|---|---|---|---|
| 2:50 song | 150.6 s | 75.4 s | 18.2 dB below the 4x vocals | 27.9 dB below |
| 4:00 test track | 210.1 s | 105.3 s | 42.5 dB below | 43.3 dB below |

Whether 2x sounds the same is for a listening test; the numbers say the difference on the song is not small.

**Fallback output check.** It wrote paths in the Windows code page but counted UTF-8 bytes, so a path with a letter
such as "é" made REAPER refuse good Vocals HQ and De-Reverb stems, and a letter outside the code page made the check
fail. Reproduced, and it writes UTF-8 now. The worker's own answer was already UTF-8.

## Setup, names and first start round

On top of `e6b4cee`.

- **First installation on a clean Windows.** Downloads trust the system store and the bundled roots; the Visual C++
  runtime is judged by loading its files and can be installed from Setup; disk space is asked for the nearest existing
  folder. The bootstrap's own download function went from 1.62 to 12.3 MB/s on the test machine, with identical files.
- **Names.** Stem Split, Kit Split, Direct Kit, Vocals HQ and Vocals De-Reverb in every language; ids, settings, script
  names and Command IDs are unchanged.
- **Setup pages.** One installation page with four steps, a success page and a failure page with `Try again` and a
  Support Bundle that needs neither REAPER nor STEMwerk's Python.
- **First start.** The success page has `Open REAPER` (`Get REAPER` when REAPER is missing or older than 7.0) and
  `Close`. It starts REAPER with `-nonewinst`, so an open REAPER runs the script itself. The script registers the
  actions, asks once about a toolbar, checks the components in the background and shows either the ready window or the
  component screen. The background check is Windows only; elsewhere no readiness is claimed.

Seen on the test machine: the Setup pages with the preview build (a recorded progress file through the real page code),
in English, Dutch and German, dark and light, 150% imitated with a larger font; the toolbar script in a portable REAPER
7.86 with the keyboard, where a new toolbar appeared without a restart. The mouse in that window is covered only by a
test with a stand-in for `gfx`. Neither installer was run.

## Automated tests

Full `tests` suite before the two repair rounds, compared by test id with the unchanged base `176f624` on the same host.
Both systems ran it with `audio-separator` 0.40.0, **not** the versions the product pins (0.23.0, 0.24.4, 0.34.1).

| Windows, Python 3.11 | Total | Passed | Failed | Errors | Skipped |
|---|---|---|---|---|---|
| Base `176f624` | 5075 | 3072 | 1662 | 8 | 333 |
| This branch | 5267 | 3378 | 1546 | 8 | 335 |

| Linux (Ubuntu 24.04, WSL2), Python 3.12, CPU, downloads blocked | Total | Passed | Failed | Skipped |
|---|---|---|---|---|
| Base `176f624` | 5346 | 4717 | 470 | 159 |
| This branch | 5540 | 4886 | 446 | 208 |

On Linux no test that passes on the base fails here. On Windows one new test does:
`test_real_provisioner_through_the_bootstrap_reports_an_unreachable_source` starts the Linux bootstrap through
`/bin/sh`, which Windows Python cannot start; with Git's `sh` and a real Python 3.11 it passes. Seven test ids of the
base were replaced along with the behaviour they described.
Some `test_od7_deferred_gate.py` tests pass in one Windows run and fail in the next: the gate recognises memory
addresses in lower case only and Windows writes them in upper case. It is a defect of that test tool.
`tests/test_s1b5_windows_process_handling.py` needs Python 3.12 and was run separately: 149 passed, 35 skipped.

The Windows suite has to run without a WSL distribution. With one installed, tests that call `bash` execute inside it,
as root and with the Windows drives mounted.

The Linux run was added at the end and found what Windows had not shown:

- Six component setup and lifecycle tests planned without the model folder and applied with one, so the refusal was
  correct. On Windows they could not run or already failed on the base.
- A stand-in in a DrumSep repair test did not accept an argument the product has passed since the Apple Silicon work. It
  failed this way on the base too; on Windows a file lock hid it.
- Three tests of Windows behaviour built Windows paths that Linux cannot open.
- One added local variable had pushed the support bundle over Lua's limit in the tests that extend it. Windows skips
  those tests (they look for `lua5.4`).

A test that fails on the base and here can hide a new defect behind its old failure. All such tests whose Windows
message changed were read (25 before the fixes below, 21 after). Besides the stand-in above, three macOS workflow tests
had a defect of their own, made on this branch (a file written to the wrong drive); both are fixed. One variant of
`test_stale_verification_does_not_override_apply` reports `runtime_identity_unavailable` instead of `model_load_failed`
(on Linux already on the base; not fixed, not investigated further). The rest comes from the test machine.

Still hidden, on the base as well as here: 12 tests in `test_windows_normal_route_matrix.py` fail on an outdated
stand-in (`model_cache`), and more generally nothing that fails on both can be trusted to guard its behaviour.

### Last repair round

Full suite at `9096e87`, compared by test id and failure message with `4596fba` (the start of the round) and `0add11d`
(the build in use), on the same host and in the same test environments. After each test the environment is restored now: two test files left
`AUDIO_SEPARATOR_MODEL_DIR` set, which made eleven main-window tests fail on the base and hid eight outdated ones.

| Linux (Ubuntu 24.04, WSL2) | Total | Passed | Failed | Skipped |
|---|---|---|---|---|
| `0add11d` | 5548 | 4913 | 427 | 208 |
| `4596fba` | 5659 | 4989 | 435 | 235 |
| `9096e87` | 5740 | 5074 | 427 | 239 |

On Linux no test fails on `9096e87` that passes on either base.

On Windows (Python 3.11) the full suite on `9096e87` ran 5463 tests: 3596 passed, 1524 failed, 8 errors, 335 skipped.
The two full base runs had a WSL distribution installed and this one did not, so the 29 test files with a difference
were run again on all three without it. Of those 1489 tests, 635 fail on `0add11d`, 635 on `4596fba` and 634 on
`9096e87`, with no new failure. 30 of the failures are tests that call `bash` and need a distribution; they run on
Linux. The Python 3.12 module: 149 passed, 35 skipped.

### Speed and setup round

Windows full suite at `77de7fa`, compared by test id and failure message with `ef62e1b` without a WSL distribution:
5499 tests, 3631 passed, 1522 failed, 8 errors, 338 skipped. No new failure, four old ones fixed, 40 new tests passed.
The Python 3.12 module: 149 passed, 35 skipped. The 639 MB stand-in models of six test files are sparse files now;
written in full they had filled the system drive.

Linux (Ubuntu 24.04, WSL2) full suite at `77de7fa` against `ef62e1b`: 5110 passed, 427 failed, 243 skipped against
5074, 427 and 239. No new failure and no other failure message; the four extra skips are the new installer tests,
which need Windows PowerShell.

### Setup check repair

The test files that name the installer, the worker or the output validator (81 files), compared by test id and failure
message with `d662ea6`. No WSL distribution was installed during the Windows runs.

| | `d662ea6` | Repair |
|---|---|---|
| Windows: passed / failed / skipped | 1920 / 416 / 113 | 1938 / 415 / 113 |
| Linux: passed / failed / skipped | 2402 / 141 / 150 | 2410 / 141 / 159 |

No new failure and no other failure message on either system. The Windows run broke off inside pytest on both commits
(a Python 3.11 traceback formatting error); the remaining 22 files were run again with `--tb=native`. The one Windows
test that passes now and failed before is a scheduler test that this repair does not touch. The nine extra Linux skips
need Windows PowerShell. The Python 3.12 module: 149 passed, 35 skipped on both.

### Setup, names and first start round

Related test files only, on Windows, compared by test name with `e6b4cee`; no full suite and no Linux run. After the
last change no related test fails that passes on the base. Two tests of the toolbar helper in
`test_dereverb_action_registration_p2.py` fail on Windows on the base as well (their stand-in calls `mkdir -p`); run
from a copy with a Windows folder command, all 13 tests of that file pass.

### Review of that round

Reviewed and tested on Linux, on top of `53274a0`:

- Two renamed texts changed files whose exact content a DrumSep receipt depends on (`STEMwerk_Bootstrap_Linux.sh`,
  `stemwerk_drumsep_process.py`), so Kit Split and Direct Kit were refused on Linux. Both files are again identical to
  `e6b4cee`; `test_2400_pinned_sources.py` now fails on every platform when one of them changes.
- Cancel did nothing after Microsoft's Visual C++ package had not helped. It now uses Setup's own cancel event.
- The files Setup needs before the installation come first in the archive. With a bundled test build of the same size,
  the wait before the graphics card check went from 7.8 to 0.1 s.
- The first STEMwerk window in REAPER starts in the language of Setup, unless a language was chosen before.

The installer was compiled with Inno Setup 6.7.3 and run in Wine with a stand-in for PowerShell: Cancel on every page,
during and after the Visual C++ step, the failure page in three languages and `Try again`. Nothing was really installed
that way, so the list under "Not yet proven" is unchanged. The full test suite on Linux has no new failures compared
with `e6b4cee`.

## First use of the new Setup in the VM

26 December 2026, online installer, a Windows whose four Visual C++ files are filled with zeros.

- FFmpeg came from gyan.dev at 0.13 MB/s. Setup now takes the same pinned file as the bundled installer, from the
  builder's GitHub release: 8 MB/s.
- The test of the Visual C++ files needed `csc.exe`, which Setup could not start, so Setup went on and PyTorch failed at
  the end. The test needs no compiler any more and also reads the files, also from the 32-bit PowerShell of Setup.
- Microsoft's own package could not repair this Windows: it wanted the installation files of the old version. STEMwerk
  therefore gets its own copy of these files (`msvc-runtime`, signed by Microsoft) in each Python environment, and only
  when Windows has none that work. No question, no administrator rights, no change to Windows. PyTorch was loaded this
  way by hand on that same Windows; a whole installation still has to prove it.
- The Support Bundle of the failure page was saved and read: no user name or computer name in it.

## Limitations

- Only the RX 9070 was tested as a discrete card. Other Radeon RX cards are allowed but untested.
- Vocals HQ and Vocal De-Reverb used about 10 GB of video memory, also on 10 s clips. Cards with less than 12 GB are
  therefore not offered for them; the other workflows were not tested on such a card.
- The CPU comparison covers the first block with signal only. A later block that goes wrong is not detected.
- Once remembered, the comparison is not run again until something in its key changes. A card that starts to compute
  wrong audio with the same driver and software is then not detected.
- Removing the source extension from names also applies to `.mp4` and `.mov` sources.
- Demucs and MDX23C DrumSep also run on torch-directml with no output comparison, so the same kind of silent error
  is possible there in principle. It was not observed (above 120 dB on both adapters, 10 s clips).
- Vocals HQ and Vocal De-Reverb need their models to be downloaded by Setup, or supplied in a folder.
- Lua allows 200 local variables at the top level of a script. `STEMwerk.lua` has no room left and
  `STEMwerk_Setup_Internal.lua` room for one, both as on the base: one more stops the script from loading.
- The check at the end of Setup covers the adapters offered at that moment and the STEMwerk version installed; after a
  ReaPack-only update the first processing checks again.

## Not yet proven

- A fresh installation with the real installer, and a machine without Python or the Visual C++ runtime.
- An upgrade to the current build. The upgrade from 2.3.1.3 was done with `0add11d` (see above), not with the current
  installers. An earlier rehearsal build lacked a Drum Separation script; that is fixed and covered by a package
  completeness test.
- Paste from the clipboard on a real macOS or Linux system, and with the real Windows clipboard (the automated test
  replaces the clipboard command).
- Behaviour on a real Radeon with less than 12 GB of video memory.
- The installer at 150% display scaling (only imitated with a larger font; screenshots at 125% are real), and the
  component screen at 125% and 150%.
- Linux and macOS in use. Shared code changed, including the model download. The automated tests ran on Linux, but
  nothing was processed there with real models, and nothing ran on macOS.
- The installers are unsigned.
- The repaired graphics card check in a real run of the installer, and its page text, Cancel and time limit there. The
  installer's lines were run with stand-ins, and with the real runtime and models outside the installer.
- The new attention interval on any card but the RX 9070, and the speed gains on another computer.

- From the Setup, names and first start round: STEMwerk's own Visual C++ files in a whole installation; the disk space
  question, the log and Cancel on the new page in a real installation; `Open REAPER` and `Get REAPER` from the real
  installer; finding a REAPER installed elsewhere; the first start right after a fresh installation, with real mouse
  clicks.

## Open before release

- `index.xml`: add `stemwerk_drumsep_launcher.py` and `stemwerk_drum_identity.py`.
- Version lines in the three Windows setup guides and the license file still say 2.3.1.3.
- Test `STEMwerk-Setup-2.4.0.0.exe` and `STEMwerk-Setup-2.4.0.0-bundled.exe`, built from the same commit, each in a
  clean VM.
- Run the test suite on macOS.

Known and unchanged: the warning for starting STEMwerk from a non-standard folder never appears for an installed
copy (the same on Linux and macOS).
