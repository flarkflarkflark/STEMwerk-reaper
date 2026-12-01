# NV-05 Root Cause Analysis and Phase 3E Continuation

2026-12-01. Persistent root cause analysis for the Phase 3E isolated Linux NVIDIA acceptance stop on `corrections/nv03` (`b5abcc21e71791cd724fc55dd3c70dc302d7fd60`) and continuation boundary for `corrections/nv05`.

## 1. Phase 3E failure summary

During Phase 3E isolated hardware qualification (`nvidia-phase3e-20261201`), the separate `repair` fixture withheld `beartype` and its `.dist-info` directory (`beartype` is declared in `audio-separator 0.23.0` as `Requires-Dist: beartype (>=0.18.5,<0.19.0)`).

- Component Apply for `normal_stems` / `cuda` returned exit `0`, emitted `component_ready`, and recorded `STATUS=ok`, `STATUS_REASON=component_verified` (`ATTEMPT_ID=dab1569eda884676a447802242c39084`).
- No bootstrap or dependency repair ran (`LOG_START_BYTES=51482`, `LOG_END_BYTES=51482`).
- Independent `pip check` immediately exited `1`: `audio-separator 0.23.0 requires beartype, which is not installed.`
- Production receipt classification accepted the `ok` receipt as `provisioned_not_inference_verified`, triggering the mandatory inconsistent-evidence stop.

## 2. Root cause

1. **Incomplete readiness subset and drift against bootstrap verification.**
   In `corrections/nv03`, `scripts/reaper/_internal/stemwerk_component_setup.py`:
   - `cuda_runtime_available()` checked `cuda_stack_available()`, metadata versions for 11 `cuda_profile` packages, and imports for 6 modules (`stemwerk_core`, `audio_separator.separator.architectures.demucs_separator`, `onnx`, `onnxruntime`, `onnx2torch`, `samplerate`), omitting `beartype` and other `audio-separator` runtime dependencies verified by `STEMwerk_Bootstrap_Linux.sh`'s `verify_audio_separator_runtime_deps()`.
   - `MAIN_PROBE` gated `main.cuda` on `cuda_runtime_available()`, checked `beartype`/`einops`/`rotary_embedding_torch` only under `viperx`, and inserted `vendor/stemwerk-core/src` onto `sys.path` before importing `stemwerk_core` (allowing vendored source fallback to mask a missing installed `stemwerk-core` package).
   - `ensure_runtime()` skips `bootstrap(..., "component-main", ...)` whenever `probes["main"][backend]` is truthy, so `apply_selection()` bypassed bootstrap entirely and recorded `component_verified`.
2. **Equivalent false-readiness exposure on `main.cpu` and `main.rocm`.**
   - In `MAIN_PROBE`, `main.cpu` and `main.rocm` checked only `md.version("audio-separator") == "0.23.0"`, `md.version("numpy") == "1.26.4"`, torch version/HIP/ROCm adapter checks, and the 5 initial imports. Both paths returned `True` when `beartype` (or other `audio-separator` runtime dependencies or transitive metadata requirements) were missing or conflicting.
   - In `STEMwerk_Bootstrap_Linux.sh`, `probe_main_runtime_ready()` (`ready-to-go-verify`) only imported 4 modules (`audio_separator`, `onnxruntime`, `stemwerk_core`, `torchaudio`) on CPU/ROCm without checking the full dependency set or metadata consistency.
3. **Absence of distribution metadata consistency evaluation.**
   - Neither `MAIN_PROBE` nor `verify_audio_separator_runtime_deps()` nor `RUNTIME_VERIFY_PROBE` evaluated PEP 508 distribution metadata (`Requires-Dist`, transitive dependencies, version specifiers, and environment markers).
   - In `STEMwerk_Bootstrap_Linux.sh`, `pip install audio-separator==0.23.0` repairs missing packages whose `.dist-info` is absent, but when module files are deleted while `.dist-info` metadata remains satisfied, pip skips reinstalling without targeted `--force-reinstall --no-deps`.

## 3. Sibling component and platform assessment

| Path | Exposure assessment | Disposition in NV-05 |
| --- | --- | --- |
| `normal_stems` (`cpu`, `rocm`, `cuda`) | Directly exposed in `MAIN_PROBE`, `cuda_runtime_available()`, `probe_main_runtime_ready()`, `verify_audio_separator_runtime_deps()`, `RUNTIME_VERIFY_PROBE`. | Fixed via shared contract in `stemwerk_component_setup.py` and unified in `STEMwerk_Bootstrap_Linux.sh`. |
| `vocals_hq` / `vocal_dereverb` (`cpu`, `rocm`, `cuda`) | Depend on `main` plus `viperx` / `foxjoy` probes; previously relied on `main` without full metadata consistency. | Inherit shared `main` dependency consistency; `viperx` and `foxjoy` retain their extra checks (`onnx2torch==1.5.15`). |
| `drum_separation` (`cpu`, `rocm`) | Already runs `verify_drumsep_package_integrity()` (`pip check`, allowing only unused Demucs-only `diffq` on `audio-separator 0.34.1`), hashes `*.dist-info/METADATA` and `RECORD` in `drum_identity()`, and loads the pinned model. | Preserved untouched; `nvidia_provisioning_identity` refreshed after verifying DrumSep verifier semantics remain unchanged. |
| `STEMwerk_Bootstrap_macOS.sh` | `verify_audio_separator_runtime_deps()` checks static imports (+ `samplerate` arch check) without metadata graph consistency; macOS is outside Linux modular Component Manager `apply` for `normal_stems`/`vocals_hq`/`vocal_dereverb`. | Assessed and documented; left unchanged to avoid unrelated cross-platform bootstrap rewrites. |
| `STEMwerk_Bootstrap_Windows.ps1` | `ProbeMainRuntimeReady` checks `("audio_separator", "onnxruntime", "stemwerk_core")` + torch/kernel probe without full metadata consistency; Windows setup is handled by the external installer. | Assessed and documented; left unchanged to avoid unrelated cross-platform bootstrap rewrites. |

## 4. Authoritative separation of concerns

NV-05 keeps five verification levels strictly distinct:

1. **Torch stack identity** (`cuda_stack_available(require_device=False)`, `rocm_stack`, `cpu_stack`): pinned torch/torchvision/torchaudio versions and build flavour only.
2. **Physical device qualification** (`cuda_stack_available(require_device=True)`, ROCm `discover_hip_devices()`): canonical adapter/UUID/memory/arch qualification only.
3. **Dependency consistency** (`evaluate_distribution_consistency()`, `evaluate_main_runtime_dependencies()`): pinned package versions, required module imports, and PEP 508 distribution metadata consistency (transitive closure, version specifiers, environment markers, extra propagation, corrupt/duplicate metadata).
4. **Component readiness** (`readiness()`): combines runtime probes, hardware qualification, model asset verification, and persisted verification failure receipts.
5. **Actual inference evidence** (`inference_verified` in support bundles / Phase 3E+ inference runs): remains distinct and is never inferred from provisioning success (`provisioned_not_inference_verified`).

## 5. Independent review and Phase 3E continuation procedure

1. **Independent source & artifact review (before any runtime action):**
   - Verify `NV-05-source.bundle`, `PATCH-MANIFEST.json`, `patches/`, `candidate-source.sha256`, and `SHA256SUMS`.
   - Replay all NV-05 patches onto the accepted NV-03 commit (`b5abcc21e71791cd724fc55dd3c70dc302d7fd60`) and verify matching tree hashes.
   - Review `stemwerk_component_setup.py`, `STEMwerk_Bootstrap_Linux.sh`, and `stemwerk_components.json` (`nvidia_provisioning_identity`), confirming DrumSep verifier preservation and unchanged CUDA profile/worker device policy.
2. **Authorized isolated Phase 3E continuation (against `docs/NV-03-ACCEPTANCE.md`):**
   - Preserve all existing protected paths, original runtime, and retained Phase 3E fixtures untouched.
   - Provision/copy a fresh isolated `repair` fixture from the retained healthy/seeded runtime with `beartype` + `.dist-info` withheld, run `inspect` / `plan` (non-mutating: confirm `main.cuda=false`, `dependency_consistency.ok=false`, `normal_stems.cuda=backend_unverified`, `torch_stack.cuda=true`), then run `apply` and verify:
     - valid `torch` trio (`2.10.0+cu128`, `torchvision 0.25.0+cu128`, `torchaudio 2.10.0+cu128`) is preserved without uninstall/reinstall;
     - `beartype` is repaired cleanly;
     - post-repair `MAIN_PROBE`, `pip check` (exit `0`), complete imports, and NumPy/Numba JIT check pass before `component_ready` and `STATUS=ok`;
     - receipt chain and ZIP-only reconstruction succeed.
   - Re-verify healthy repeat `apply` idempotence and complete the remaining controlled failure/recovery cases stopped in Phase 3E.
   - Proceed to isolated 3-model CUDA inference (`htdemucs`, `htdemucs_ft`, `htdemucs_6s`) only after all Phase 3E provisioning/repair/recovery/receipt gates pass and explicit inference authorization is granted.
