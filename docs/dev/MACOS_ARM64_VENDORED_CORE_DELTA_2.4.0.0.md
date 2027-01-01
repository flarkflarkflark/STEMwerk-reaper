# Vendored `stemwerk-core` Delta — macOS Apple Silicon (2.4.0.0 Phase 04)

File modified in this repository:
`scripts/reaper/vendor/stemwerk-core/src/stemwerk_core/separator.py`

Baseline: `fe75e1b952f33e93907a4c52eaa2e50577bacd92` (`integration/2.4.0.0-r2`)
Branch: `dev/2.4.0.0-macos-apple-silicon`

## Summary of Vendored Changes

All changes are narrowly scoped to Darwin `arm64`/`aarch64` (`sys.platform == "darwin"`) and leave Linux, Windows, CUDA, ROCm, DirectML, and Intel macOS behavior unchanged.

### 1. `load_local_roformer()` — explicit MPS device branch
- Previously, any `device != "cpu"` without `cuda_adapter` fell through to `bind_rocm_device(device)`, rejecting `--device mps` with `local_roformer_device_unsupported:expected an indexed ROCm device such as cuda:1`.
- Added an explicit `if device == "mps":` branch verifying:
  - `sys.platform == "darwin"`
  - `platform.machine() in {"arm64", "aarch64"}`
  - `torch.backends.mps.is_built()` and `torch.backends.mps.is_available()`
- Binds `gpu_device = torch.device("mps")` and reuses the existing math-SDPA override and `_demix_roformer_on_gpu` path.

### 2. `StemSeparator.separate()` (`preserve_local_mdx_gain`) — explicit MPS device branch
- Previously, `self.preserve_local_mdx_gain and str(self.device).lower() != "cpu"` fell through to `bind_rocm_device(self.device)`, rejecting FoxJoy Stage 2 on MPS.
- Added an explicit `if str(self.device).lower() == "mps":` branch performing the same Apple Silicon MPS check and setting `gpu_device = torch.device("mps")`, `device_name = "Apple MPS"`.
- Updated the `audio-separator` version-error backend label to report `"MPS"` when `str(gpu_device) == "mps"`.

### 3. `StemSeparator._get_separator()` — enforce `CPUExecutionProvider` on explicit macOS CPU
- When `self.preserve_local_mdx_gain` is `True`, `separator_device == "cpu"`, and `sys.platform == "darwin"`, constructs `LocalCpuSeparator` setting `self.onnx_execution_provider = ["CPUExecutionProvider"]`.
- Prevents `audio-separator` / `onnxruntime` from auto-selecting `CoreMLExecutionProvider` when explicit CPU is requested on macOS (observed during Phase 04 `vocal_dereverb --device cpu` qualification).

## Upstream Reconciliation Notes
- Port items 1–3 directly into upstream `STEMwerk-core` with unit tests mocking `sys.platform`, `platform.machine`, and `torch.backends.mps`.
- No new Python dependencies are required (`torch 2.5.1`, `audio-separator 0.23.0`, `onnxruntime 1.27.0`).
- Remove this temporary delta note once vendored `stemwerk-core` is updated from an upstream release containing these changes.
