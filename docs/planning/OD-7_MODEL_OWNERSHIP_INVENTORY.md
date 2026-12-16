# OD-7: restore the model-ownership inventory

**Status:** open. **Release blocker:** the next release must not ship until every box below is checked.
**Deferred:** 2026-12-16, LI-03.4 MS6-R7, by decision of the maintainer. The R6 implementation was not accepted.

## What is missing

The support bundle should list files in the model folder that no declared model owns ("unowned"), without
changing, copying or deleting them (decision register OD-7, qualification row Q50). It currently writes only
a notice that the inventory is temporarily unavailable. Model verification, downloads and readiness do not
depend on it and are unchanged.

## Why six revisions failed review

Lua cannot read the model registry: one half is JSON, the other half a Python dictionary. Every revision
therefore started Python during the export, and the findings came from that process and its transport, not
from the classification itself.

| Revision | Approach | Finding in independent review |
|---|---|---|
| up to R1 | Generated Python file in a fixed temp folder | The fixed path was reused and an existing file overwritten; failed cleanup went unnoticed |
| R2 | Unique temp folder, cleanup reported | A file inserted between check and write was overwritten; one early return left the folder behind without notice |
| R3 | Exclusive creation | Partial helper left behind; replaced files deleted; recursive Windows `rd` |
| R4 | Verified cleanup | Finding 6: lookup never worked on Windows with Lua 5.4 (6-A), unrelated object removed (6-B), truncated helper executed (6-C), false leftovers on LuaJIT (6-D), hang on a FIFO (6-E) |
| R5 | `python -c`, no file | A declared file named like the end marker cut the list short; an interpreter that stalls at launch was not bounded |
| R6 | Framed response, shell watchdog | R6-A: invalid UTF-8 and NUL in names accepted, size not bounded, NUL bytes lost in the shell relay. R6-B: an orphaned child survives; slow `ps` breaks the deadline; signals sent by PID without checking identity |

The last implementation is commit `6a6b08308f087b0a5ae9ae30d120ab6ad21fdff7`.

## Direction for the next design

Start from a simpler architecture instead of repairing R6. Evaluate first: a plain list of declared file
names that is generated from the registry at build time, shipped with the package and read directly by Lua.
That needs no process, transport, temp file or deadline during the export. A test has to prove that the list
equals the registry. This is a suggestion, not a decision. It needs packaging entries for macOS, Windows and
ReaPack, and a rule for a list that is missing or does not match the installed version.

## Requirements

Function:

- [ ] Ownership comes from the complete registry (`stemwerk_core_models.json` plus `MODEL_CATALOG`), without a second hand-maintained list.
- [ ] Every declared file counts as owned, whatever its name: Unicode, spaces, quotes, or text that looks like framing.
- [ ] If the ownership data is missing, incomplete, malformed, oversized or contains invalid names, the bundle says "unavailable" and classifies nothing.
- [ ] Top level only. Links are described and not followed. Subfolders are listed and not entered. File contents are never copied.
- [ ] Nothing in the model folder or temp folder is created, changed or removed. Readiness and removal decisions never use the result.
- [ ] At most 64 entries, with a notice when the limit is reached. Home folders are redacted (OD-13).
- [ ] A FIFO, device or stalled program cannot hold up the export. If a process is used at all: a limit that includes its launch, and no process left behind.
- [ ] Same behaviour on Lua 5.4 and LuaJIT.

Tests:

- [ ] The 51 test functions (154 cases) in `tests/od7_deferred_tests.json` are handled one by one: the test passes again, or its replacement is justified. Their files are unchanged since R6.
- [ ] The reproductions of the R5 and R6 reviews are covered: invalid UTF-8, NUL, oversized responses, orphaned child, slow process list.
- [ ] The list, `tests/od7_expected_failures.json`, `tests/od7_deferred_gate.py` and its tests are removed, and the notice tests in `tests/test_li03_4_ms6_r7_inventory_deferral.py` are replaced.

Until then the 154 cases fail in every ordinary test run. `python tests/od7_deferred_gate.py` runs all LI-03.4 tests
and passes only if each case fails exactly as recorded and nothing else fails. A few recorded failures contain text or
line numbers of the support bundle script, so an edit there can require a new judgement of those cases.

Native qualification, never done so far, only simulated:

- [ ] Windows: in REAPER, with Unicode paths and real `ExecProcess` behaviour if a process is used.
- [ ] macOS: in REAPER, with the system's own tools, on Intel and Apple silicon.
- [ ] Linux: in REAPER.
- [ ] Q50 on the AMD system: `download_checks.json` is listed as unowned, not deleted, and readiness is unaffected.
- [ ] An independent review accepts the result.

## Related debt, separate from OD-7 and also open

- [ ] **DrumSep FIFO.** `appendDrumsepRuntimeBlock` opens two fixed model file names (`aufr33-jarredou_DrumSep_model_mdx23c_ep_141_sdr_10.8059`, `.ckpt` and `.yaml`). A FIFO at one of them blocks the export. Present since LI-03.3.
- [ ] **Other interpreter launches.** The Python version check and the runtime diagnostics use `execCommand`. Linux sends only TERM at the limit, macOS has no limit, and a run without output can be started again through `ExecProcess`. A stalled interpreter can still hold up the export there.

## Evidence

Outside this repository, in the LI-03 evidence folder `evidence/LI-03.4/`:

- Independent reviews: `independent-source-evidence-review.md`, `independent-source-evidence-reverification*.md`.
- Revision gates: `ms6-r1-…` to `ms6-r7-review-gate.md`; DrumSep: `ms6-r6-drumsep-fifo-debt.md`.
- Reviewer reproductions: `review-r4-*`, `ms6-r7-od7-reproductions/r5` and `…/r6`.
