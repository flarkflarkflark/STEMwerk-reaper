# INF-02 Root Cause Analysis: native ONNX Runtime telemetry during offline processing

2026-12-01. Root cause and correction for finding `INF01-REVAL-1` from the isolated INF-01 physical CUDA revalidation (`corrections/inf01`, `776662318d74af9912c04bdb59cafc8d9ceac88f`).

Invariant: **STEMwerk processing must not initiate network requests, downloads or unsolicited telemetry.**

## 1. Observed failure

During INF-01 physical CUDA revalidation under Bubblewrap `--share-net` and seccomp+ptrace syscall monitoring, `htdemucs` (Fast) had already:

- loaded the INF-01 vendored `stemwerk_core`;
- skipped `download_checks.json` (`0` `Downloading file from` lines, `download_checks.json` absent);
- opened `htdemucs.yaml` read-only.

At `+12.134 s` after worker `exec` (during cold-cache `Loading audio from file`), a spawned native thread called `connect(fd=51, addr=AF_UNIX:/run/systemd/resolve/io.systemd.Resolve)`. The syscall monitor aborted the process tree pre-kernel (`exit_code = 99`).

An isolated `LD_PRELOAD` backtrace (`onnxruntime-telemetry-diagnosis.json`) identified the caller:

```text
onnxruntime_pybind11_state.cpython-312-x86_64-linux-gnu.so
  -> getaddrinfo("mobile.events.data.microsoft.com")
  -> gethostbyname2_r
  -> libnss_resolve.so.2:_nss_resolve_gethostbyname3_r
  -> connect("/run/systemd/resolve/io.systemd.Resolve")
```

## 2. Root cause

1. **Why ONNX Runtime is initialized during Demucs processing:**
   - `stemwerk_core/separator.py` (`StemSeparator._get_separator()`) imports `from audio_separator.separator import Separator` (`audio_separator/separator/__init__.py:1` -> `audio_separator/separator/separator.py`).
   - `audio_separator/separator/separator.py:19` executes `import onnxruntime as ort` unconditionally at module top level, and `Separator.__init__()` (`separator.py:182, 190, 246`) calls `log_onnxruntime_packages()` and `ort.get_available_providers()` even for PyTorch-only Demucs models.
   - Any `from audio_separator.separator.*` import also executes `audio_separator/separator/__init__.py`, loading `onnxruntime`.
2. **Which initialization path activates OneCollector telemetry:**
   - `onnxruntime/__init__.py:26` executes `from onnxruntime.capi._pybind_state import (...)`, which loads `onnxruntime.capi.onnxruntime_pybind11_state` (`_pybind_state.py:32`).
   - During C++ module initialization, ONNX Runtime initializes its native `Environment` / `PosixTelemetry` / OneCollector client, writes `$HOME/.cache/Microsoft/DeveloperTools/.onnxruntime/{deviceid,onnxruntime.db*}`, and starts a background timer thread.
3. **Why the native thread resolves `mobile.events.data.microsoft.com`:**
   - The installed `onnxruntime 1.29.0` build enables Microsoft OneCollector telemetry (`https://mobile.events.data.microsoft.com/OneCollector/1.0/`) by default.
   - Approximately 9 seconds after `import onnxruntime`, the background telemetry thread flushes queued process/session telemetry and resolves `mobile.events.data.microsoft.com` via `getaddrinfo()`.
   - Cold-cache `htdemucs` exceeded ~9 s during Numba JIT audio loading, exposing the timer; short warm-cache runs can exit before the ~9 s timer fires, masking the defect.
   - Because `getaddrinfo()` is called directly from C++ (`onnxruntime_pybind11_state`), Python-level `sys.addaudithook` and `requests`/`socket` monkeypatches did not intercept it, and Bubblewrap `--unshare-net` masked it in Phase 3E-I.
4. **Effective semantics and timing of `ORT_DISABLE_TELEMETRY` vs `disable_telemetry_events()` (empirically verified on `onnxruntime 1.29.0`):**
   - `ORT_DISABLE_TELEMETRY=1` **before** `import onnxruntime`: `rc=0`, `0` outbound attempts over `12.16 s`, `0` `.onnxruntime` files created in `HOME`, `ort.get_available_providers()` and `ort.InferenceSession` fully functional.
   - `ORT_DISABLE_TELEMETRY` unset or `"0"`: `rc=99`, outbound DNS attempt at `9.13-9.15 s`, `.onnxruntime/{deviceid,onnxruntime.db*}` created.
   - `ort.disable_telemetry_events()` called **after** `import onnxruntime` (without `ORT_DISABLE_TELEMETRY=1` prior to import): **`rc=99`, outbound DNS attempt still fires at `9.19 s`**. Calling `disable_telemetry_events()` post-import does not stop the OneCollector background flush thread already created at module load.

## 3. Cross-backend and component exposure

| Path / Backend | Exposure status | Basis |
| --- | --- | --- |
| Normal Stems (`htdemucs`, `htdemucs_ft`, `htdemucs_6s`) on Linux CPU / CUDA (`onnxruntime 1.29.0`) | **Confirmed** | Directly observed in INF-01 revalidation and isolated `onnxruntime 1.29.0` probes |
| Normal Stems & De-Reverb (`MDX`) across ROCm, DirectML, MPS (`onnxruntime`, `onnxruntime-gpu`, `onnxruntime-directml`, `onnxruntime-silicon`) | **Potential (shared code path)** | Same `audio_separator.separator` / `stemwerk_core.separator` import chain and upstream Microsoft ONNX Runtime `ORT_DISABLE_TELEMETRY` initialization mechanism |
| `audio_separator_process.py` probes & routes (`--check`, `--list-devices*`, `--plus-preflight`, `vocals_hq`, `vocal_dereverb`, `dereverb`, `extract_dks`, `direct_dks`) | **Potential / Protected by INF-02** | `check_installation()`, `_run_plus_preflight()`, `_verify_drumsep_runtime()`, `_probe_cuda_helper_isolation()`, and `StemSeparator` import `onnxruntime` or `audio_separator` |
| Optional DrumSep helper (`_internal/stemwerk_drumsep_process.py`) | **Potential / Protected via worker env** | Helper imports `onnxruntime` and `audio_separator`; `audio_separator_process.py` injects `ORT_DISABLE_TELEMETRY=1` via `_clean_env()` and `build_drumsep_subprocess_env()` before spawning it (`stemwerk_drumsep_process.py` itself is left unmodified to preserve `stemwerk_component_setup.drum_identity()` / `stage_g` receipt hashes) |

## 4. Assessment of avoiding ONNX Runtime initialization in Normal Stems

Avoiding `import onnxruntime` during Demucs-only Normal Stems processing would require bypassing `audio_separator.separator.Separator` entirely (because `audio_separator/separator/__init__.py` and `audio_separator/separator/separator.py:19` import `onnxruntime` unconditionally on import, and modifying third-party `site-packages` is prohibited). Replacing `Separator` orchestration with custom Demucs-only loading is a larger architectural change and is recorded separately for future optimization rather than implemented here.

## 5. Correction (minimal)

1. **`scripts/reaper/vendor/stemwerk-core/src/stemwerk_core/separator.py`:**
   - Added `disable_onnxruntime_telemetry()`, which unconditionally sets `os.environ["ORT_DISABLE_TELEMETRY"] = "1"` and defensively invokes `disable_telemetry_events()` if `onnxruntime` is already loaded in `sys.modules`.
   - Called at module import time and before every `onnxruntime` / `audio_separator` import site (`_has_onnxruntime_directml_provider`, `_load_local_demucs_asset`, `_load_local_mdx_asset`, `load_local_roformer`, `_patch_audio_separator_soundfile_writer`, `StemSeparator.__init__`, `StemSeparator._get_separator`).
2. **`scripts/reaper/audio_separator_process.py`:**
   - Added `_disable_onnxruntime_telemetry()` and called it at the top of `main()` (before `--plus-cuda-probe`, `--plus-preflight`, early routes, device queries, and processing dispatch), inside `_run_vocals_hq_route()`, `_run_vocal_dereverb_route()`, `_run_plus_preflight()`, `_require_core()`, and `check_installation()`.
   - Enforced `ORT_DISABLE_TELEMETRY="1"` inside `_clean_env()`, `build_drumsep_subprocess_env()`, and inline subprocess scripts (`_verify_drumsep_runtime`, `_probe_cuda_helper_isolation`).

## 6. Residual risks

- **INF02-R1:** Standalone direct invocation of `_internal/stemwerk_drumsep_process.py` outside `audio_separator_process.py` without `ORT_DISABLE_TELEMETRY=1` in the environment is unprotected because `stemwerk_drumsep_process.py` is kept unmodified to preserve the `drum_identity` provisioning verifier.
- **INF02-R2:** Any future caller that imports `onnxruntime` directly in-process *before* importing `stemwerk_core` or launching `audio_separator_process.py` would already have initialized ONNX Runtime's C++ module constructor; post-import `disable_telemetry_events()` does not stop an already-started OneCollector background flush timer.
- **INF02-R3:** Future `onnxruntime` major upgrades must continue to honor `ORT_DISABLE_TELEMETRY=1`; native seccomp+ptrace tests in `tests/test_inf02_onnxruntime_telemetry_invariant.py` guard this behavior against regressions.
