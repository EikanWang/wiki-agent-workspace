# MS1 · Owner decision

**Hands-on authoring MVP · Agent Studio V15.4 · Owner disposition: ACCEPT · 2026-12-16**

The owner confirmed completion of U02 and U03 and accepted attempt 3. The evidence counts and pending items
below describe the frozen U01 submission. The trial observations, independent verdict and signed checklist
were not supplied with the confirmation. This record does not attest to those details on the participants' behalf.

## Candidate record at U01 submission

The table preserves the submission as it stood on December 15, before the human trials. The final row records
the owner's subsequent decision on December 16.

| Record | Value |
|---|---|
| Attempt ID and submission time in UTC | `ms1-u01-attempt-3`. Evidence observed at 2026-12-15T15:48:24Z (`TraceEvidence.csv`, observedAtUtc). |
| Prior accepted decision reference and digest | No predecessor |
| Application revision and executable SHA-256 | WAW commit `73e0b0d185577b71171b4a1b8ba0e35223dbfbef` (clean tree). buildSha256 `3b764da4b537cae3c12a82fe60c6c74a31e153728d129fbef28799ad102d7478` covers 835 files: 509 tracked source, lock, script, harness and fixture files, and 326 UI build files (`receipts/build-manifest.json`). A rebuild from the same commit in a second directory gave the same digest. |
| Frozen base manifest SHA-256 and separate trial manifest references | The same build manifest. No trial has run, so there is no trial manifest. Author stores: `author-wiki` and `author-perf`. Technical store: `diagnostic`. All three were reset with fresh ids at schema 7 before the run; the author stores still have no projects after it (`receipts/m0-transcript.txt`, last section; `receipts/first-run.txt`, Author stores after the first run). |
| Capability catalog SHA-256 | `879bf167650524b8712037a7f0d35f800dd4f0ac6f39c91a298a55282235ab5f` (`receipts/catalog-manifest.json`): packs `core`, `intake`, `perf`, `perftask`, `profile`, `wiki` and `wikitask`; 50 implementations, 7 deterministic local providers, 5 tools; budget ceiling 512; network false. |
| Evidence manifest URI and SHA-256 | `docs/studio/ms1/receipts/index.json`, SHA-256 `0e92a19eda85f49b3c652ebf10c59792864745373888acae8b862cc34aebadac`. |
| Task evidence for 32 new tasks | `Evidence.csv`. **Pass (30):** F01, F02, A01, A02, A03, K01, K02, T01, A04, N01, C01, C02, C03, N02, C04, N03, D01, D02, D03, H01, N04, B01, W01, W02, W03, P01, P02, P03, N05, U01. **Unverified (2):** U02 and U03, the human trials the owner arranges later. |
| Acceptance group evidence for 14 checks and their subcases | `Acceptance.csv`. **Pass (12):** MS1-A01, A02, A11, A12, A13, A03, A04, A05, A14, A06, A07, A08. **Unverified (2):** the human groups A09 and A10. |
| Language evidence for 22 cumulative cases | `NL_Acceptance.csv`. RT-01 to RT-20 pass. HU-01 and HU-02 are unverified and blank. |
| Cumulative trace review for all 232 rows, checker output and authorized exclusion records | 228 technical rows: 228 pass. The 4 human rows (NATIVE/AUTHOR, NATIVE/REVIEW, NL/HU-01, NL/HU-02) are unverified and blank. No exclusions. `checks/review_evidence.py MS1 --candidate-only` exits 0: "MS1 U01 only. Technical receipt structure verified for 228 rows. Four human rows are pending. MS1 remains open and MS2 stays locked." (`receipts/checker-output.txt`). The checker's index and artifact checks pass for all 228 rows (`receipts/structure-check.txt`). |
| Inherited tests, applicability, earlier regressions and human records | M0, reproduced in a disposable directory from `reference/baseline/V13/bootstrap.py`: 15 files, doctor, two inits at 002, the 8 M0 tests OK, restarts, replay and conflict, and the browser probe (`receipts/m0-transcript.txt`). First run on the sandbox candidate over HTTP, in the `diagnostic` store: the Wiki evidence review (C7@E12@2 / C9@E14@1, nothing unresolved) and the performance optimizer (100 → 76 → 69 µs, 2 promotions, 31 %) (`receipts/first-run.txt`). Studio tests on this build: backend 824 passed (`receipts/studio-pytest.txt`), browser 35 passed (`receipts/studio-e2e.txt`). WAW regression on this build: `scripts/test.sh` 1334 passed; `scripts/test.sh --e2e` 234 passed (including `native.spec.ts`, `canvas.spec.ts`, `composition.spec.ts` and the `Workflows:` specs), first run, no retry. ruff (F, E9) and tsc (`--noUnusedLocals --noUnusedParameters`) are clean. No human records. |
| Verified profiles and explicit exclusions | Local profile only: Linux, CPython 3.14.4 (`.venv`), SQLite 3.46.1, Chromium headless (Playwright), loopback 127.0.0.1:8790. The M0 reproduction ran on CPython 3.12.16. Nothing external is enabled: no network, model, GPU, PR, Wiki account or external write. **Stack deviation (owner decision):** see below. |
| Failed attempts, defects, pending evidence and follow-up | Attempt 1 (`ms1-u01-attempt-1`, WAW `f732484`, buildSha256 `76741e32…`): 13 of 228 technical rows passed and the checker exited 1. It was returned in two review rounds; every round-2 item was fixed with a regression test in attempt 2. Its registers were never committed and are kept outside the repository. Attempt 2 (`ms1-u01-attempt-2`, WAW `86c42ae`, buildSha256 `899810be…`): 228 of 228 technical rows passed and the checker exited 0, but review round 2 part B returned it on eight UI and editor defects that the suites did not assert (the debug canvas did not follow the run, wrong run-inspector text, no Policy rules, a Model editor without first-class fields, WAW's draft bar and wording inside Studio, a small canvas with duplicated definition lists, no restore after reload, the unlabelled interaction-mode group). Each was fixed in attempt 3 with a regression test on the rendered page; its registers are in the history (`f5612a2`). Residual observations that cite no trace row: `receipts/known-gaps.md`. Pending: U02 and U03, which need two independent people. |
| Independent reviewer, recommendation, date and record | Pending. The implementing agent self-checked the rows (`integrator-agent`). That self-check is not an independent review. |
| Product owner, disposition, UTC date and decision reference | Product owner · **ACCEPT** · 2026-12-16 · owner message quoted below |

### Original checklist (completed copy not attached)
- [ ] I can identify the exact candidate and the applicable predecessor.
- [ ] Every required task, intervention, human observation and regression has reviewed evidence on this candidate.
- [ ] The reviewer confirmed the evidence independently. No mandatory item is failed, blocked, missing or unverified.
- [ ] The release statement matches the tested profiles and excludes all untested effects.

## Owner decisions on record

- **2026-12-16 · ACCEPT.** The product owner confirmed: “U02 and U03 done and MS1 acceptance is done”.
  This supersedes the 2026-12-15 PENDING disposition. MS2 still requires explicit authorization.

- **Restricted literals are revision source (owner decision, 2026-12-15).** A value typed into a graph as a
  literal is part of the revision source and is visible to anyone who may read that revision, whatever its type; it
  is not redacted and is not a gap. Restricted data enters as a run input or a produced value
  (`docs/AGENT_STUDIO.md`, Access, isolation and private markers).

**PENDING** keeps work in MS1. **RETURN** identifies a defect and requires another attempt. **ACCEPT** requires all four statements and the product owner's recorded agreement. An MS1 acceptance makes MS2 eligible. An unchecked form, an automated run or a reviewer recommendation cannot stand in for approval.

## Stack deviation

The handoff's baseline stack (`reference/baseline/V13/Greenfield.md` §3) is the Python standard library
(`http.server`, a worker thread), a static HTML, CSS and JS client with no framework or bundler, and `PyYAML` as
the only M1 dependency. On the owner's decision, the candidate runs inside Wiki Agent Workspace instead:
FastAPI, uvicorn and pydantic for the backend, and React, Vite and TypeScript for the UI, with the pins in
`requirements.lock` and `frontend/package-lock.json`.

**Affected rows.** The rows that name the client or server: NATIVE/BOOT, NATIVE/DURABLE (F01, F02), NATIVE/CANVAS
and the V13/UIX-* rows (A02), NATIVE/INPUT (N01), and U01's "one build". F01 and F02 are met on the unchanged M0,
which is generated by the handoff's bootstrap and run with its own standard-library server. The candidate is
checked separately, without touching M0.

**Why isolation and integrity are not weakened:**

- **Stores.** Each store is its own SQLite file (`<state>/agent-studio/<store>.sqlite3`) with application id
  `0x53545544`, its own ledger (migrations 001–007), STRICT tables, foreign keys, WAL, and triggers that make
  revisions, blobs, input versions and capability rows immutable. WAW's own database is never shared.
- **Access.** Every Studio route is under WAW's sign-in (`deps.require_auth`). Mutating routes also need
  `require_auth_mutating`: CSRF token and Origin check. Each store adds its principals (`X-Studio-Token`, 0600 file).
- **Network.** The sandbox candidate the evidence runs on binds to 127.0.0.1. The catalog declares `network: false`. The only write
  capability is the isolated sink table.
- **Integrity of the build.** The UI build is hashed file by file into buildSha256 and is reproducible from the
  commit. The live `frontend/dist`, the deployed WAW on port 8765 and its state directory were never used.
