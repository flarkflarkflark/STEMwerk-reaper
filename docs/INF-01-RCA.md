# INF-01 Root Cause Analysis: processing-time catalog download

2026-12-01. Root cause and correction for finding INF-F1 from the isolated Phase 3E-I CUDA inference on `corrections/nv05` (`e52403f25899fc96fe71f4d2608e311ce56f35ce`).

Invariant: **Setup may download. Processing must never download.**

## 1. Observed failure

Every Normal Stems run (`htdemucs`, `htdemucs_ft`, `htdemucs_6s`) logged:

```
Downloading file from https://raw.githubusercontent.com/TRvlvr/application_data/main/filelists/download_checks.json to <models>/download_checks.json
```

The worker was launched with `STEMWERK_PROCESSING_MAY_DOWNLOAD=no`. A network namespace blocked the request in isolation. The live models directory has no `download_checks.json`, so a live run with network access would have fetched mutable `main` content and written it into the model cache.

## 2. Root cause

1. **The catalog was consulted on every Demucs load.** `stemwerk_core/separator.py` `_resolve_audio_separator_model_name()` called audio-separator's `Separator.list_supported_model_files()`. In audio-separator 0.23.0 that method calls `download_file_if_not_exists(<GitHub main URL>, <models>/download_checks.json)`, which `requests.get`s the file and writes it whenever it is absent.
2. **The no-download policy covered the wrong method.** `_disable_separator_downloads()`, applied when `STEMWERK_PROCESSING_MAY_DOWNLOAD` is `no`/`0`/`false`, replaced only `download_model_files()`. The catalog fetch reaches the shared sink `download_file_if_not_exists()` directly, so the policy never saw it.
3. **The lookup was supplementary.** Every branch of `_resolve_audio_separator_model_name()` returned the same `resolve_audio_separator_model_id()` value (`<alias>.yaml`). The catalog contents never changed the model id, checkpoint path or loader. A fetch failure was swallowed (`except Exception`), so the run succeeded without it.
4. **The worker did not enforce the policy itself for most routes.** `audio_separator_process.py` forced `STEMWERK_PROCESSING_MAY_DOWNLOAD=no` in-process only for the `vocals_hq` and `vocal_dereverb` routes. Normal Stems and both Drum Kit routes relied on the launcher exporting it.

## 3. Integrity and authenticity

The catalog is **not** part of checkpoint verification:

- Setup and readiness verify every Normal Stems asset against the pinned size and SHA-256 in `_internal/stemwerk_core_models.json`.
- At processing time, the local Demucs asset path (`_load_local_demucs_asset`) uses audio-separator's vendored Demucs `get_model(name, repo=<models dir>)`. This always selects `LocalRepo`, never `RemoteRepo`/`torch.hub`, and `LocalRepo.get_model()` enforces the SHA-256 prefix encoded in each checkpoint filename (`check_checksum`). A missing checkpoint raises `ModelLoadingError: Could not find pre-trained model`; a modified one raises `Invalid checksum`.

Neither check is changed by INF-01.

## 4. Other processing-time network paths (audit)

| Path | Reachable in processing? | Disposition |
| --- | --- | --- |
| Core `_resolve_audio_separator_model_name()` → `list_supported_model_files()` | **Yes, every Demucs run** (all backends) | Removed (§5.1) |
| Core `separator.load_model()` → `download_model_files()` | Only when the local YAML is missing; blocked by the existing hook when the policy is set | Policy now always set by the worker (§5.3); sink also blocked (§5.2) |
| audio-separator `download_file_if_not_exists()`, the single requests sink for the catalog, `vr/mdx_model_data.json` and model files | Through the above | Fails closed under the policy unless the file already exists (§5.2) |
| audio-separator vendored Demucs `RemoteRepo` / `torch.hub.load_state_dict_from_url` | No: `DemucsSeparator` always passes `repo=` | Unchanged; covered by a regression test |
| Worker `_fetch_authoritative_audio_separator_catalog()` / `_ensure_runtime_download_checks_has_drumsep()` (GitHub `main` fetch **and** catalog write) and `_download_direct_dks_assets()` | Only if `_direct_dks_preflight_check(allow_downloads=True)`; both processing callers pass `False` | Now also disabled by the policy regardless of the argument (§5.4) |
| DrumSep helper `stemwerk_drumsep_process.py` `load_model()` | Managed DrumSep names replace `download_model_files()` with the verified local pair. Any other name is rejected by the worker preflight before the helper starts. | Unchanged (DrumSep verifier preserved); residual risk R2 |
| Local MDX / RoFormer loaders (`vocals_hq`, `vocal_dereverb`) | Local-only by design; the policy is already forced | Unchanged |
| Worker `--list-devices*`, `--check`, `--env-json` (used by Setup) | Not processing | The policy is not imposed on them |

## 5. Correction (minimal)

1. `stemwerk_core/separator.py` `_resolve_audio_separator_model_name()` resolves Demucs aliases locally (`resolve_audio_separator_model_id`) and no longer calls `list_supported_model_files()`. The now-unused `_supported_model_contains()` is removed. The returned model ids are identical.
2. `stemwerk_core/separator.py` `_disable_separator_downloads()` also replaces `download_file_if_not_exists()`. A file that is already present is accepted without network access, as before. A missing one raises `processing_download_blocked: required setup file <name> is not installed; run STEMwerk Setup Repair`.
3. `audio_separator_process.py` `main()` sets `STEMWERK_PROCESSING_MAY_DOWNLOAD=no` for every processing invocation (input and output given), whichever launcher started it.
4. `audio_separator_process.py` `_direct_dks_preflight_check()` treats the policy as overriding `allow_downloads`, so DrumSep catalog acquisition and writes and asset downloads remain Setup-only.

There is no catalog architecture change. No packaged catalog is introduced because none is required.

## 6. Platforms and backends

The core path is shared by CPU, CUDA, ROCm, DirectML and MPS on Linux, Windows and macOS. Only audio-separator 0.14.x, which skips `load_model` for Demucs, and the local MDX route bypassed it.

- **Linux modular Component Manager:** provisions only the pinned `stemwerk_core_models.json` assets and does not create `download_checks.json`. Every run therefore attempted the fetch until one succeeded and wrote the file. This is the current live state on the qualification host.
- **Bundled model payloads** (Linux variants, Windows installers, macOS Apple Silicon) ship `download_checks.json`. With it present, no request was made, but the processing path still read mutable catalog content for no functional reason. If a user deleted the file, the fetch would return.

The correction is platform- and backend-independent.

## 7. Residual risks

- **R1:** an audio-separator upgrade could add a new network sink outside `download_file_if_not_exists()`. The pinned 0.23.0 sinks are covered, and the regression guard detects any socket, `urllib`, `requests` or `torch.hub` attempt in the tested flows.
- **R2:** the DrumSep helper, if invoked standalone with an unmanaged model name, would still reach audio-separator 0.34.1's `download_model_files()`. The worker cannot do this, but the helper itself does not enforce the policy.
- **R3:** `_configure_model_cache_runtime()` still creates the models directory if it is missing (empty-directory creation, not a download).
