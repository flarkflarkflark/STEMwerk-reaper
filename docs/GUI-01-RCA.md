# GUI-01 — Component Inspection Performance & Post-Apply Reconciliation RCA

2026-12-02 · `flarktop25` · Baseline `corrections/inf02` (`fb8113dfcbc62125107c450d39b33cfa49d794f3`, tree `4a9fe11aea0f62d0fa4dbd46b9ff10396ea991db`) · Evidence bundle: `STEMwerk-support-bundle-20261202-031326.zip`.

## 1. Incident Summary

During Phase 3F-C live GUI recovery (`Apply / Repair`) on the deployed INF-02 candidate:

- **Provisioning succeeded** (`Apply` duration `256 s`, `STATUS=ok`, `STATUS_REASON=component_verified`, `EXIT_CODE=0`, `BOOTSTRAP_STATUS=ok`, `MAIN_RUNTIME_STATUS=ok`, `normal_stems` verified on `cuda`, existing CUDA torch trio preserved, Audio Separator dependencies complete, `9/9` Normal models verified, `0` current fatal provisioning errors).
- **GUI subsequently reported:**
  `"Setup finished. The readiness check failed. Environment check timed out. Click Retry to inspect again."`

## 2. Root Causes

### 2.1 Watchdog source and post-Apply inspection path (`PROBE_TIMEOUT_S = 45`)

- `scripts/reaper/_internal/STEMwerk_Setup_Internal.lua:11530,11623-11626` enforces `PROBE_TIMEOUT_S = 45` on all non-`apply` helper invocations (`inspect` and `plan`).
- `stemwerk_component_setup.py apply` returns only `{"event": "result", "errors": errors, "ok": not errors}` without a refreshed `view`, `readiness`, or `plan` payload.
- Upon `apply` success, `STEMwerk_Setup_Components.lua:747-770` sets `applyOperation.workerSucceeded = true`, clears `view.readiness = nil`, and launches `plan` (`launch("plan", false)`).
- Because `plan` exceeded `45 s`, `poll()` terminated the subprocess (`cleanupComponentJob(job, true)`) and returned `{ ok = false, reason = "probe_timeout" }`.

### 2.2 Primary latency defect: full ZIP decompression + SHA-256 on 7.918 GiB wheelcache during read-only `inspect`/`plan`

- `stemwerk_component_setup.py:1668` calls `wheel_cache.inspect_wheelcache_summary(...)` unconditionally during `inspect` and `plan` solely to report informational `cached_bytes` and `torch_cached_bytes`.
- Previously, `inspect_wheelcache_summary()` called `list_verified_wheels()` -> `verify_cached_wheel()`, which for every wheel in `pypi` (`4.1 GiB`), `cu128` (`3.9 GiB`), and `cpu` executed:
  1. `_verify_zip_wheel()` (`ZipFile.testzip()`, full zlib decompression + CRC32 across `111` wheels / `7.918 GiB`), and
  2. `_sha256_file()` (second full read + SHA-256 hash of `7.918 GiB`).
- Moreover, `verify_cached_wheel()` calls `_quarantine_wheel()` (`unlink()`) on missing/mismatched metadata, violating the read-only invariant of `inspect`/`plan`.
- Live sandbox measurement on `fb8113d` confirmed `inspect_wheelcache_summary()` alone took **60.386 s** (`55.785 s` `testzip()` + `4.647 s` SHA-256 in the initial RCA probe) out of **64.856–65.203 s** total (`93%` of total time).

### 2.3 Secondary redundant work in `inspect`/`plan`

- **`MAIN_PROBE` (`stemwerk_component_setup.py`):** Previously ran `cuda_stack_available(require_device=False)` + `cuda_stack_available(require_device=True)` (re-checking torch imports/versions and re-executing `devices.py`), ran `evaluate_main_runtime_dependencies()` **twice** when `cuda_stack` was true (repeating 29 module imports and full `evaluate_distribution_consistency()` graph evaluation), and re-imported `viperx`/`foxjoy` modules already covered by `MAIN_RUNTIME_IMPORTS`.
- **Duplicate model SHA-256 verification:** `main()` called `make_plan()` up to 3–6 times (`load_state()`/`migrate()`, `plan`, `inventory`, `before_plan`) without per-invocation asset status reuse (`34` `provision.verify_file` calls vs `16` unique checks on this environment, hashing the `454 MiB` Normal models `3x`).

### 2.4 Why provisioning success was masked and Retry alone failed

- Because `plan` was killed at `45 s`, `STEMwerk_Setup_Components.lua` skipped the `view = result; planCurrent = true` update (leaving `view.readiness = nil` -> `Unknown`, `planCurrent = false` -> `Apply / Repair` disabled) and entered `finishReconciliation()` (`components_reconcile_failed` + `components_probe_timeout` in `error` tone).
- Clicking **Retry** calls `launch(view and "plan" or "inspect", true)`, which hits the same `45 s` watchdog against the same `65-73 s` code path and deterministically times out again.

## 3. Remediation Implemented (`corrections/gui01`)

- **GUI-01A:** Replaced `list_verified_wheels()` inside `inspect_wheelcache_summary()` with read-only `list_estimated_wheels()` / `inspect_cached_wheel_metadata()` (validating filename, target ABI/platform, `.meta.json` schema, and `stat().st_size` with zero ZIP decompression, zero wheel SHA-256 hashing, and zero filesystem mutation). Explicitly marked estimates as `integrity_verified: False` / `inventory_mode: "metadata_estimate"`, reporting `"unknown"` (`cached_wheel_bytes = None`) when metadata is missing/malformed/size-mismatched and no valid entries exist, while preserving full `verify_cached_wheel()` (`ZipFile.testzip()` + `_sha256_file()`) inside `cache_and_install()`.
- **GUI-01B:** Made `MAIN_PROBE` run `evaluate_main_runtime_dependencies(scope="main")` once (deriving `cuda_deps_ok` via the remaining CUDA-profile `md.version()` pins while preserving independent `cpu` and `rocm` readiness), reused the loaded `devices` module for CUDA device discovery, and added a per-invocation in-memory `status_cache` to `make_plan()` / `load_state()` / `migrate()`.
- **GUI-01C:** Separated `apply` provisioning success (`sessionProvisionedOk`) from post-Apply refresh timeout (`components_reconcile_refresh_timeout` in `warning` tone with actionable `Retry` without re-applying, and without inferring component readiness from the earlier receipt).

## 4. Measured Impact (`flarktop25` Bubblewrap sandbox on disposable live runtime copy)

- `inspect` (warm): `65.203 s` -> **`3.884 s`** median (**16.8x** faster; **11.6x** margin below `45 s`).
- `plan` (warm): `64.870 s` -> **`3.884 s`** median (**16.7x** faster; **11.6x** margin below `45 s`).
- `inspect` / `plan` (cold, `posix_fadvise` evicted): **`5.590 s`** / **`5.573 s`**.
- Wheelcache inventory: `60.386 s` -> **`0.0055 s`** (`0` `ZipFile` calls, `0` `_sha256_file` calls).
- Model verification calls: `34` -> **`16`** (`0.778 s` -> `0.262 s`).
