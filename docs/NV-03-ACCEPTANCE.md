# NV-03 acceptance and runtime rollback procedure

Status: proposed, 2026-12-01. Implementation and synthetic regression testing
authorize none of the runtime operations below. Independent review and explicit
hardware-validation authorization are required before isolated hardware work.
Deployment, live GUI recovery and cold-install acceptance require their own
explicit authorization. No snapshot has been created or restored by NV-03.

This procedure supersedes the proposed GUI recovery section of the preserved
`nvidia-nv02-20261201/NV-02-REPORT.md`. Preserve that report as baseline evidence.

## Independent source review

Verify the supplied NV-03 commit, tree, ordered commits, patch hashes, bundle and
complete source hash inventory against the NV-02 parent
`baba902369183952f4398c40a334050d13f1c622`, tree
`0e416a315426f6d87289ebadc687e0f1f85fadc5`. Recheck existing exact-source integrity
normalization and the unchanged CUDA profile and worker discovery/binding code.
Review every test failure and the explicit installed-package exclusions. The
inherited packaging and support-harness failures remain release acceptance gaps.

## Isolated hardware validation, after authorization

1. Record protected payload hashes/modes, original evidence hashes and relevant
   runtime state. Establish sufficient space. Use a disposable candidate payload,
   private REAPER resource directory, independent runtime, models and writable
   wheelcache. Copies may use copy-on-write cloning, never shared hardlinks.
   Keep the reviewed source worktree outside installation and build destinations.
2. Audit the full path graph before any candidate interpreter is executed:
   managed Python, every venv, `pyvenv.cfg`, interpreter and library symlinks,
   console-script shebangs, user-site paths, environment variables, model paths,
   temporary directories and all cache destinations. Resolve references to the
   protected original and either copy/redirect them safely or stop. A renamed
   venv is not assumed relocatable. When relocation cannot be demonstrated,
   create an independently provisioned runtime at its intended final path.
3. After path isolation, use the candidate interpreter with `-m pip`, and verify
   `sys.executable`, `sys.prefix`, `sys.base_prefix`, module locations and writable
   destinations. Include pip, wheelcache, Torch/Hugging Face, XDG, Python bytecode,
   Numba/JIT and model caches. Cache verification may quarantine files; it must
   use the independent cache. Stop if anything can write into the original.
4. Require the exact profile: torch/torchaudio `2.10.0+cu128`, torchvision
   `0.25.0+cu128`, CUDA `12.8`, no HIP, and the qualified RTX 3060 Laptop identity
   with compute capability `8.6`. Require valid unique nonzero GPU UUIDs,
   positive memory and compatible compiled CUDA architectures through canonical
   discovery. Verify indexed worker binding and physical identity, including
   visibility masks. Dependency-independent stack identity must remain true when
   only downstream components are missing; full readiness must remain false.
5. In separate disposable fixtures, exercise initial downstream installation and
   dependency repair. Require PyPI plus the selected cu128 wheel bucket, exact
   constraints, no CPU substitution, no replacement of a verified torch trio,
   dependency consistency, strict imports and a NumPy/Numba JIT check. Repeat
   Apply and verify satisfied packages are reused without unnecessary reinstall.
6. Exercise model-only failure, bootstrap failure, final component-verification
   failure, successful recovery, multiple attempts and optional deselection.
   Reconcile the raw latest and retained receipts, candidate source hashes,
   reciprocal parent/child links, previous/superseded links, bootstrap identity,
   timestamps, log sizes and byte ranges. Export a support ZIP and reconstruct
   the chain from the ZIP alone. Check `provisioning_history.env` for missing,
   conflicting, unsafe, oversized or omitted evidence. Require a complete receipt
   graph for acceptance; preserve full logs separately whenever
   `log_content_complete=no`. Missing or conflicting provenance cannot verify
   provisioning. Provisioning success cannot prove inference success.
7. Only within explicit inference authorization, run trusted verified
   `htdemucs`, `htdemucs_ft` and `htdemucs_6s` models. Require successful checkpoint
   loading, observed CUDA execution, expected stem sets, finite samples, correct
   channels/sample rate/duration and current worker evidence. Confirm Normal
   Stems alone creates no DrumSep interpreter, models or installation logs.
8. Stop on protected-path access, torch replacement, CPU substitution, device
   qualification failure, invalid output or inconsistent evidence. Preserve the
   failed sandbox and logs. Recheck protected hashes before declaring acceptance.

## Mandatory rollback protection before live GUI recovery

After isolated acceptance and separate deployment/live-recovery authorization,
require **a fully restorable runtime snapshot or a complete independent runtime
copy** before making any change. Copies of source, receipts and logs alone cannot
undo package installation, uninstallation or ABI/dependency changes.

The rollback boundary includes the complete managed Python distribution, all
virtual environments (including `.venv` and any auxiliary environments),
`pyvenv.cfg`, site-packages and distribution metadata, interpreter and library
links, scripts and their shebangs, runtime configuration, state, logs and relevant
model/cache state. Include every mutable target outside the runtime tree reached
through symlinks or configuration, or isolate that destination and document its
separate restore plan. Inventory package versions and hashes, file modes,
symlinks, absolute paths and cache destinations. Confirm the capture can restore
package bytes and deletions as well as additions. Never use hardlinks for the
rollback copy.

Quiesce REAPER, provisioning and worker processes for a consistent capture.
Validate the copy/snapshot manifest, capacity and restore method before candidate
deployment. A filesystem snapshot must cover all affected subvolumes and external
mutable destinations; an untested snapshot name is insufficient. Verify the
restoration method using a disposable copy. No rehearsal may target the active
runtime. Keep the original ZIP and rollback artifact immutable during recovery.

Interpreter relocation needs explicit treatment. A copied venv can still point
to the original managed Python through `bin/python`, `pyvenv.cfg` or an absolute
shebang. Prefer restoring the entire original runtime at its original absolute
path. For a test or recovery copy at a new path, verify/recreate all such
references before execution; if that is infeasible, use a separately provisioned
runtime. Run pip through the intended interpreter's `-m pip`. Record the resolved
interpreter, base prefix and module paths before and after the operation.

Once rollback protection is verified, deploy the reviewed payload through the
established integration mechanism. Select only Normal Stem Separation/CUDA and
use component Apply/repair. Expect recognition of the existing exact torch trio,
retention of its cu128 bucket and installation of only missing/incompatible
downstream packages. Abort on proposed venv deletion, verified torch replacement,
CPU substitution, protected-cache writes or inconsistent provenance. Progress
labels do not establish completion. Capture new logs, full receipt history and
before/after stack identities. Keep a separately authorized inference check
distinct from provisioning acceptance.

On rollback, stop candidate processes and preserve the failed candidate runtime
and evidence. Restore the complete captured runtime as a unit at the original
absolute path; overlaying old state or site-packages can leave added packages and
stale files behind. Restore external mutable destinations, payload, configuration
and links consistently, then verify the restoration manifest, interpreter paths,
package bytes, shebangs and cache destinations. Do not repair or clean the failed
runtime to approximate a rollback. Live rollback itself must be covered by the
explicit live-recovery authorization.

## Separate cold-install and release acceptance

Use a new empty runtime, models and wheelcache with a private REAPER profile.
Require managed Python checksum verification, one initial qualified CUDA stack
installation, exact downstream constraints, complete dependencies/models and
strict device/readiness checks. Repeat with warm caches for idempotence. In a
disposable fixture remove availability of the required CUDA wheel and require
one deterministic actionable failure with no constraint relaxation or identical
retry; restore availability and recover that fixture. Inference still requires
the three-model acceptance above. Resolve inherited release/index and headless
support-harness failures before claiming release acceptance.

Provisioning progress, Live Log and status-label UX remain a separate workstream.
