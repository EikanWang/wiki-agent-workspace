# Skill Editor — Final implementation brief

**For the engineering agent · Supersedes Skill Editor V4 · Standalone authoring, Workflow Engine V4 and V5 integration**

**Host integration.** This module owns package editing. For schema 4, apply [child bindings](../contracts/Composition.md) and [Agent Editor](05-Agents.md) at the host boundary. See [the section map](../contracts/Shared.md) for the earlier engine references. The sample graph for §5.1 is [skill-editor-probe.json](../fixtures/graphs/skill-editor-probe.json).

## 1. Start here

Build a working editor in the target repository. An engineer must be able to open a real Skill package, change one instruction, inspect the exact changes, persist the draft, reopen it and export a package that survives re-import. A save must never change a published Skill, a workflow binding or an active run.

Build package transport, package tests and draft persistence over M0. Integrate the new inspector, policy and resolver as part of M1. Complete the isolated local execution tests through module 07. Record files, entry points, commands and failures.

| Delivery | When required | Observable finish |
|---|---|---|
| **A. Package editor** | Always | The user can perform the entire edit and export cycle in a UI. The automated tests in §3 pass after a clean start without a model, credentials or GPU. |
| **B. Bound Skill inspection** | Required in the new workflow editor | Integrate with the real Agent inspector. Resolve the exact pinned binding, enforce source access and demonstrate the applicable schema checks in §§4–5. |
| **C. Execution verification** | Required for the local scripted runner | Run the supported checks in §6. Identify exactly which package ran. Distinguish reference fixtures from candidate verification. |
| **D. External integrations** | Separately enabled live providers | Preserve the host controls in §7. The local M5 evaluation and adoption path works without a live provider. |

**Implementation default.** Use the project, stack, fixtures and application stages in [Greenfield](../Greenfield.md). Implement lossless local transport with an immutable input and a private working copy.

**Ownership.** The editor owns package content, author-visible diffs and local validation. The host owns graph schemas, bindings, policy, execution, trusted evidence, publication and rollback. Build a narrow adapter to the application services. Do not build another scheduler, workflow canvas, registry or approval service.

## 2. Required authoring behavior

### 2.1 What the user sees

Provide a package explorer, source editor, safe Markdown preview, file diff and diagnostics. These can be panes or tabs. Keep the selected file visible, show unsaved and conflicting state, and make errors navigable to the affected file and location. Keep editable metadata and read-only host information visibly distinct.

| Action | Acceptance rule |
|---|---|
| **New** | Ask for a portable package name and description. Create a matching root directory and `SKILL.md` with YAML frontmatter and a Markdown body. Allow incomplete work to be saved. |
| **Open / Import** | Accept one package root through a documented directory or archive path. Preserve the original bytes. An imported local package opens in a separate draft. A host revision opens read-only. |
| **Create draft** | Fork the entire authorized source snapshot. Keep its immutable origin for comparison. If only a subset is readable, prevent a misleading full-package fork. |
| **Edit** | Create, edit, rename, move and remove text files. Preserve opaque binary files. Show affected references before moving or removing a file. Never rewrite related files silently. |
| **Review / Undo** | Compare the working tree with its origin, including after save and reopen. Show additions, deletions, text changes, mode changes and binary changes. A rename may appear as delete plus add. Support undo of the last local edit and recovery of a removed file. |
| **Save / Reopen** | Persist the draft independently of its origin. Reopen it after restarting the application. On switching drafts or closing with unsaved edits, offer save, discard or cancel where the platform permits. Protect unsaved text on failed writes. |
| **Check / Export** | Check one saved snapshot. Show blocking errors and warnings separately. Export the reviewed package to a distinct target. Never overwrite the origin or another existing target silently. |

Use the real files as the source of truth. Direct editing of YAML is sufficient. Structured forms and AI suggestions are optional. Respect arbitrary Markdown headings. Show the complete export file list. Keep the editor's history, credentials, grader answers, hidden tests, traces and approval records outside the package. Preserve existing user files and flag known private material for review.

### 2.2 Persistence and conflicts

Keep three things separate. The **origin** supplies the baseline diff. A **draft token** protects a save against concurrent edits. A **snapshot identity** identifies the complete content used in a check. For a new package the origin is an empty tree. A local draft ID or path is enough to reopen work. Do not depend on a mutable remote revision to reconstruct a historical diff.

- Compare the expected token before writing. On conflict, keep the author's buffer and show the newer saved content. Support explicit reload or save as a separate draft. Automatic merging is unnecessary.
- Make one consistent file set visible per save. Stage multi-file changes before switching the saved version. After a failed or interrupted save, recovery yields the complete old or new snapshot. A rejected or no-op edit changes no files.
- Before checking or exporting, save the working buffers or let the user select an explicitly labeled saved version. A failed save must never cause a quiet export of an older copy. Prevent a time-of-check versus time-of-use error by exporting the exact validated snapshot.
- Mark results for another snapshot as historical immediately after a change. If a result arrives late, attach it only to the snapshot it tested. An identical document with different resources can behave differently.

### 2.3 Validation and package safety

| Condition | Required behavior |
|---|---|
| Path escape, unsafe link, duplicate or colliding destination, unsupported entry, archive exceeding configured limits | Reject before replacing the current draft or writing outside the target. Recheck paths on rename and extraction. |
| Missing `SKILL.md`, invalid or duplicate YAML keys, invalid required fields, name/root mismatch, broken required resource | Allow editing and draft save. Block ready-to-use export and execution. Identify the file, cause and repair. |
| Editorial advice, optional outline, unfamiliar portable extension | Preserve the source. Distinguish advice from an actual format or host error. |
| Valid portable package with an unavailable or incompatible host | Allow portable export. Explain the unavailable host action. |
| Export cannot preserve required bytes or executable flags | Offer a supported lossless path or stop that export and identify the affected file. Unknown metadata must not silently become false. |

Validate `name` and `description` against the [Agent Skills format](https://agentskills.io/specification). Validate local package links in `SKILL.md` relative to the root, including Markdown references to bundled files. Ignore fenced examples, URLs and same-document anchors for file existence checks. Never fetch remote content, execute package scripts or render active content during import, editing, validation, preview or diff.

Preserve comments, quotes, code fences, original line endings, untouched bytes, binary assets and executable flags. A text edit must preserve byte ranges outside the edit. Convert display selections to original byte ranges when needed. A text widget may normalize CRLF or count UTF-16 code units. Do not calculate a byte offset from the normalized text.

## 3. First executable acceptance test

Create a package named `sample` with two regular files. Decode the JSON below once or load the identical [edit vector](../fixtures/skill/edit-vector.json). Write the UTF-8 bytes of `source` to `SKILL.md` and the bytes `00 ff` to `assets/x.bin`. Both executable flags initially equal false. All other JSON fields are test expectations. Do not put this JSON into the package.

```json
{
  "source": "---\r\nname: sample\r\ndescription: Test edits.\r\n---\r\nCafé 🟢 draft.\r\n",
  "originalFileSha256": "861cd540ed5e56f29e6aa517e199c3a9c3fa6a03f98f10a769d6badf275f8422",
  "startByte": 61,
  "endByte": 66,
  "expected": "draft",
  "replacement": "final",
  "editedFileSha256": "1adc2b4d1b2525b75dfc298e4ff20c377034da14135e6f477685f121396a8357"
}
```

1. Import, export without editing and re-import through the product. Compare every relative path, raw byte and executable flag. Ignore archive timestamps and compression.
2. Edit only `[61,66)`, save, close, reopen and inspect the diff. The two text versions are 69 bytes each. Confirm the edited file hash and unchanged binary asset. Re-import the export and verify that the original still has its original hash.
3. In independent copies change only one byte of the binary asset, then only its executable flag. Each change must invalidate the prior package check. Confirm mode preservation after actual re-import, including on an archive transport.
4. Break the YAML and add a missing local link. Save and reopen the invalid draft. Verify the YAML diagnostic. Repair the YAML, confirm the link still blocks export, then repair the link and export successfully. Race two saves from the same token and simulate an interrupted multi-file save. Check §2.2.
5. Exercise New, rename, removal and undo. Attempt an escaping import, a script and a remote preview resource. Assert the existing draft survives and there are no unauthorized writes, executions or network requests.

**Local package identity.** Compare the root name and the sorted set of `(relativePath, byteLength, SHA-256 of raw bytes, executable flag)` entries. This is sufficient for local equality. Use the host's versioned algorithm for a host digest. Verify the mapping to the complete reviewed file set. Neither text digest above identifies the entire package.

## 4. Workflow integration for leaf Agents in schemas 2–4

### 4.1 Open a bound Skill

Expose **Open bound Skill** only on real `kind: agent` nodes. Use stable identifiers from the selected workflow or run. A node label, a handler name or a data connection does not uniquely identify the binding. If an unsaved graph has no resolved binding, show that state and do not substitute a published version.

The following pseudocode specifies information passing. Implement an in-process service with an API or CLI binding. The methods can share one host call. `sourceAccess` distinguishes readable, denied and unavailable source when policy allows that distinction.

```text
resolveBinding(authenticatedContext, hostId, workflowId, revision, nodePath[], selection?)
  -> schemaVersion, registry, handler, role, skillRef, digest,
     authorizedContractView, sourceAccess, verifiedSourceRef?
openPackage(authenticatedContext, verifiedSourceRef)
  -> packageRoot, immutableFiles, verifiedContentIdentity
```

For a direct, saved leaf, the project, exact owner revision and local node path identify the binding. Pass an authorized selection for other origins. Resolve its references on the server before looking up any package.

| Origin | Selection and checks |
|---|---|
| Saved nested caller | Start at the pinned root. Follow the ordered call sites through their exact child revisions. Confirm the resolved owner and local node path. Enforce the complete delegation path even when sibling calls share a child. |
| Editor draft | Use the draft ID, generation, selected site and resolved dependency snapshot. If the draft changed or has no resolved pin, keep it editable and require a fresh selection. Never substitute a saved sibling. |
| Run or replay | Resolve the run, invocation, operation and selected attempt at the authorized cut. Show the frozen binding separately from the actual load receipt. A before stop with no dispatch has no load receipt. Reopening a run must not execute its package. |

Bind any source reference to the authorized project, principal, selected binding and package digest. Recheck rights on every fetch. A user may inspect a public binding while lacking permission to read or fork the package. An author’s right to read several Skills cannot expand the runtime tool set of any leaf.

- Resolve by host, immutable workflow revision and full path segments, such as `["optimization_loop","propose"]`. Include the workflow ID. For replay obtain these coordinates from the pinned run. Use the original run's activation context for value previews.
- A host may return the verified bytes directly. Otherwise return an opaque, scoped `verifiedSourceRef` only when source reading is permitted. Reauthorize on open. If it expires, resolve the same pin again. A metadata-only result shows the permitted binding and why a fork is unavailable. Never reconstruct source from a digest.
- Verify the returned root, revision and package identity before making a draft. A mismatched digest or missing release stops the fork. A separately imported local package has no host provenance until verified.
- **Return to workflow** preserves the selected node, unsaved graph edits, view and layout. Saving or exporting the Skill leaves the graph untouched. A later adoption must use the host's current-head checks.

### 4.2 Keep all six legacy bindings

The V4 reference graphs and their V5 legacy views use `schemaVersion = 2`, workflow revision 4 and `registry = reference@4`. The four `review_loop` paths belong to `wiki-evidence-review` and the two `optimization_loop` paths to `kernel-performance-optimization`. Compare the resolved tuples to this table in tests. Never derive `role`, `handler` or `skill` by spelling rules. In particular, the `experiment` handler and role differ.

| Node path | Handler | Role | Skill revision | Outcome | Next node |
|---|---|---|---|---|---|
| `review_loop/research` | `wiki.research` | `wiki.research` | `wiki.research@1` | `done` | `source_review` |
| `review_loop/source_review` | `wiki.source_review` | `wiki.source_review` | `wiki.source_review@2` | `done` | `source_gate` |
| `review_loop/write` | `wiki.write` | `wiki.write` | `wiki.write@2` | `done` | `final_review` |
| `review_loop/final_review` | `wiki.final_review` | `wiki.final_review` | `wiki.final_review@2` | `done` | `review_gate` |
| `optimization_loop/propose` | `perf.propose` | `perf.propose` | `perf.propose@1` | `done` | `select` |
| `optimization_loop/experiment` | `perf.implement_plan` | `perf.implement` | `perf.implement@1` | `candidate` | `validate` |

Use schema 2 `inputs` and `outputs`. Omission selects registry defaults. An explicit map replaces that side entirely. Preserve omissions and optional inputs on round trip. Validate required ports, type, role scope, write ownership and availability on every incoming route, including repeats. Apply the authorized projection after mapping. Build a schema 1 importer for older projects. Reject ambiguous bindings.

### 4.3 Permission and version boundaries

Separate package read, authoring, execution, audit and adoption privileges. Authorize each operation under current policy, including reopen, replay, export and suggestion requests. Protect cached host content and drafts according to host policy. A runtime grant does not confer author access. Do not expose a hidden source, raw trace or privileged artifact through an error message.

The host binds one role and one approved Skill per Single Agent invocation. It checks the intersection of role, Skill manifest, node grants and current policy at load and tool invocation. Block indirect invocation or delegation. Preserve isolation by project, principal, run, invocation ancestry, node activation, role and Skill revision. A wrapper holds no additional Skill. When a leaf calls a tool, check its effective delegation chain. Record the requested pin, decision, authorized projection and actual load status per attempt. A denied request before loading has no observed package identity. A denied tool call after loading retains the original load receipt. Shared immutable package bytes cannot expose another invocation’s instructions, memory or tool results. A repeat rebuilds projected inputs. A retry preserves the logical operation and the bound inputs required by its schema. Neither can use a newly edited Skill.

## 5. Workflow Engine V5 compatibility

The legacy integration in §4 remains valid even when the host supports only schema 2. A V5 host can display legacy and native projects. Determine behavior from the selected definition's schema. Report the two paths separately.

| Concern | V4 or V5 legacy project | V5 native project |
|---|---|---|
| Port bindings | `inputs` and `outputs` reference typed state paths. Data nodes can be derived views. | `in` and `out` reference typed data IDs. Each output retains its own identity. |
| Inspector | Show the real handler outcome and its successor. A derived switch adds no runtime step. | Show authorized named input and output ports, stable data IDs, bound versions and permitted lineage. |
| Control | Preserve existing `next` routes, carry, gates and traces. | Data availability alone never activates an Agent. The host owns control eligibility, feedback and Fork/Join matching. |
| Editing | Preserve schema 2 on ordinary Skill edits. | Preserve the native schema, data maps, slots, feedback, routes and result bindings. |

Do not mix the map formats. No Skill is attached to Data, Task, Wait, Decision, Branch, Merge, Fork, Join, Loop, End or a derived switch. Changing a label, folding a value or moving a node cannot change the binding. Never maintain a second editable list of graph edges inside the Skill editor.

**Access checks.** A structurally compatible type cannot authorize a Reviewer-to-Writer transfer. Apply the most restrictive input visibility to derived data unless the host authorizes a trusted projection. Protect branch choices, Decision results, lineage, copied nodes, labels, previews, exports and logs. A viewer may lack permission even to know which branch ran. Use the exact historical activation, iteration and fork arm when inspecting a run. Never replace an old value with a newer version.

**Unsupported hosts.** Retain the draft and report the unsupported schema or capability. Do not silently convert a native graph into schema 2. Only the workflow host may perform an explicit **Save as native revision** after checking mappings, carry, grants and equivalent fixture behavior. A Skill save never triggers migration.

### 5.1 Test native integration with both a negative and a positive case

**Negative.** Workflow Engine V5 part E, `latency-canvas`, contains no Agent. Its `tune/measure` node is a Task. The entire graph must expose zero bound-Skill actions. A successful latency run alone cannot verify native Skill integration.

**Positive.** Build the following separate test variant through the host fixture setup. Compare its exported graph with [the supplied probe](../fixtures/graphs/skill-editor-probe.json). Preserve the canonical project and its release.

1. Copy the part E definition into a new test project, `skill-editor-probe`, with a fresh project revision and an approved test-only release, for example `skill-probe@1`. Keep all data definitions, types, control routes, Loop mappings, input values and the `fixture.finish` contract. Replace only the body node `tune/measure` with this complete node.

   ```json
   {
     "kind": "agent",
     "handler": "fixture.measure_agent",
     "role": "fixture.analyst",
     "skill": "fixture.measure_agent@1",
     "in": {"baseline": "current", "round": "round"},
     "out": {"verified": "verified", "saved": "saved"},
     "next": {"done": {"node": "compare"}}
   }
   ```

2. Register the test binding with the host's real loader. Give it a read-only test package and no external tools. Use a separate portable name, for example `fixture-measure-agent`. Preserve the original port types. Script the model response only. Map baseline and round `(100,1)` to verified and saved `(76,24)` and `(76,2)` to `(69,7)`. Both return `done`. Reject any other pair.
3. With `startUs = 100` and `goalUs = 70`, exactly one node offers **Open bound Skill**. Verify the observed binding on both activations, distinct output ports and versions, and the second round's input from the first round's verified result. Expect `completed / target_met` at 69 µs. The test is synthetic. It grants no promotion authority.
4. Reopen the bound Skill, create a draft and save it. Confirm the project, registry, historical values and prior load identities remain unchanged. If the test release cannot be provisioned, report the positive case as unverified.

## 6. Verification with the local application

### 6.1 Identify what ran

| Label | Evidence required | Limit |
|---|---|---|
| Local check | Saved package identity and validation results | No host execution claim |
| Reference fixture | Trusted invocation of a known approved sample | A sample pass belongs to that sample |
| Candidate fixture | Authorized immutable binding to the exact candidate and observed load through the real host | Scripted model replies verify integration only |
| Live comparison | Comparable real model trials for the recorded baseline and candidate | Identify simulated external adapters and unmeasured effects |

To run an edited draft, request a host-approved immutable test binding or use a permitted, published but unadopted revision. Never execute mutable bytes under an existing ID. A test graph with changed semantics receives its own immutable identity. If neither route is available, retain local checks and identify the gap. Do not publish automatically to satisfy a test prerequisite. No production writes may occur in test runs.

For each expected load record the authorized run reference, node path, iteration, activation, attempt, actual Skill revision and package identity. Use a trusted loader receipt or the observed loaded revision plus a verified immutable registry mapping. Planned bindings do not establish actual loads. Check every occurrence of a repeated node.

Display host status and exit reason, case verdict and applicability to the current snapshot separately. A correct rejection can pass a negative case. A run that reaches its goal before invoking the selected node leaves a positive load check incomplete. An unexpected digest invalidates comparison. A change to inputs, binding, policy, evaluator or settings requires a fresh eligibility check.

### 6.2 Legacy host scenarios

**Performance.** In engine v4 §8.2, run the rejection variant with candidate samples `[99,99,99]` µs against the 100 µs baseline. Let the real gate reject `spill`. On the next pass the analyst returns `done` with no new plans and a coverage explanation. The real `perf.select_plan` must select retained `sync`. Stop at reservation two. Replay cannot create a third reservation. Reject an analyst-emitted `no_candidate` as invalid output. Separate this fixture from the live question of whether the instruction improves evidence quality.

**Wiki.** Use engine v4 §8.1. Invalidate `E12@1` and verify the Writer receives only current approved replacements as evidence and the closed feedback projection. The Writer may see invalid citations flagged in its own prior draft. They confer no approval. Check `C7 → E12@2` and `C9 → E14@1` after rework. A stale approval cannot restore the old draft. Seed private markers in Reviewer rationale and search text. Verify their absence in the actual Writer inputs and ordinary editor views while retaining the exact authorized quotation.

Use the real validator, scheduler, projections and gates. Script model responses and external observations only. Never supply expected routes, plan selections, trusted audit records or preapproved gate results to the executor. Scripted reviewer verdicts remain proposals until the checking gate validates them. Check persisted state, actual assembled role inputs through authorized instrumentation, and absence of forbidden effects.

## 7. Host-owned operations and external integrations

### 7.1 Suggestions and comparisons

**Suggest edit (optional).** When enabled, offer one focused text replacement with its rationale and expected effect. Use only authorized context. Show a diff with accept, reject and undo. Verify the saved draft token, original bytes and range before applying. Reject stale, overlapping or split-character edits. Apply a multi-hunk selection atomically. Keep suggestions separate from test verdicts, permissions and release authority.

**Compare versions.** Pair trials by case and trial index. Hold starting inputs, model settings, tools, budgets and grading rules constant. Use fresh contexts. Report improvements, regressions, unchanged results, missing or confounded trials and denominators. Report unknown cost as unknown. A first version without a baseline supports absolute checks only. Every bound leaf requires its selected Skill. At M5 run the paired comparison using local fixtures. Report live comparisons separately.

### 7.2 Publish, adopt and roll back

Implement the local release flow at M5 using [the approval and rollback rules](11-Architecture.md). Publishing a Skill creates no workflow update. For adoption or rollback require current authority, the applicable passing evidence and human approval of the exact candidate, scope and evidence digests. Block an action with missing prerequisites and explain why. An optional external release service can consume an authorized export. Keep the local flow usable without that service.

1. Start from the current head. Resolve the exact new Skill. Reuse the approved release only if it permits the target binding. Otherwise choose a compatible immutable release. Never mutate a published release or shared allowlist.
2. For a single-node change in the workflow that directly owns the leaf, the only executable body differences allowed are the target `skill` and, when needed, the top-level `registry`. For a nested occurrence, also allow the exact new parent pins and corresponding binding records in the [reviewed chain](01-Library.md). Recompute revision identities and digests. An unrelated sibling pin change fails the review. For example, in a comparison copy of the performance fixture change `/nodes/optimization_loop/nodes/propose/skill` from `perf.propose@1` to `perf.propose@2` and optionally `/registry` from `reference@4` to a hypothetical approved `reference@5`. A comparison copy retaining revision 4 cannot be stored as that revision.
3. Validate the entire graph under its original schema. Compare effective contracts at every affected node, including roles shared across paths. Check handlers, default and explicit maps, typed ports, outcomes, projections, tools, grants, wait settings and runtime policy. Treat an unrelated change, wider access or an unverified difference as a separate migration. A Boolean or route label cannot confer approval.
4. Require explicit confirmation of the reviewed diff. At commit verify the expected head, package, release, current authority and evidence. A changed executable head or invalidated review requires a new preview. Preserve compatible layout changes separately. Let the host allocate a fresh revision.
5. Rollback is a new, reviewed substitution against the current head. Preserve later unrelated edits and all running snapshots. Do not restore withdrawn permissions.

**Remote effects.** Reuse host idempotency and recovery. Uniquely identify a request by host scope, authenticated actor, operation and request ID. Store a separate payload digest. An authorized identical retry returns the prior result after a lost response. Different content under that key conflicts. Reconcile an uncertain launch or write before retrying. Keep one logical job per planned trial even across restarts.

**Release acceptance.** Pause performance run A at the first `wait_merge`. Adopt another approved version. Restart and deliver the same authorized first merge twice. Verify a single promotion, unchanged wait identity and deadline before delivery, and the original Skill on A's next proposal. Start B and observe the new Skill. Roll back, start C and verify the original Skill on C while B stays pinned. Give each run independent synthetic provider state. Exercise the host's real recovery path.

## 8. Acceptance and handoff

### 8.1 Required editor tests

The following maps all 30 previous editor test IDs to their implementation boundaries. Run each applicable assertion. When only part of a scenario is available, identify the exact missing assertion. A deferred or blocked test cannot count as passed.

| Boundary | V3 cases | When to run and what to prove |
|---|---|---|
| Core package editor | E01, E02, E03, E04, E05, E25 | Every editor build. Use §3. Apply generated-patch checks only when suggestions exist and late-result checks when evaluations exist. |
| Host binding and isolation | E10, E13, E15 | On integration. Resolve all six rows in §4.2, reject a wrong digest or unauthorized binding, and test access revocation and private markers. |
| Workflow-owned behavior | E11, E12, E19, E20 | Reuse host tests for schema migration, layout, port replacement, carry, restart and graph routing. Run the full suite for host conformance. |
| Candidate execution | E06, E14, E22 | At M4. Run both legacy examples in §6.2, verify candidate identity and exercise the missing-binding path without production writes. Preserve the host's stale-evidence and permission checks. |
| Evaluation | E09, E16, E26 | At M5 with scripted providers, and again when live comparisons are enabled. Cover unavailable adapters, mismatched settings, wrong loads, lost trials, changed evaluators and skipped nodes. |
| Trial delivery | E27 | At M5 with a scripted job adapter, and again for live jobs. Lost responses and restart must resolve to one logical run. A late result belongs to the original draft snapshot. |
| Publication | E07, E21, E28 | At M5 with an isolated publisher, and again for authorized external publication. Check identical retries, conflicting payloads, revoked receipt access and ambiguous provider state. |
| Workflow changes | E08, E17, E18, E23, E24, E29, E30 | At M5 for local adoption and rollback. Exercise §7.2, including an unchanged registry, unrelated default-map drift, a shared role, changed policy, concurrent layout changes and lost commit replies. |

### 8.2 Engine compatibility claims

For a package-only change, run §3 and the relevant editor tests. Where integration exists, run the applicable checks in §§4–6. For V5, specifically cover CAN-11 (private data and branch visibility), CAN-12 (legacy bindings, omitted maps and active runs) and the positive and negative cases in §5.1. For edits to shared execution, registration, authorization or schema handling, and before claiming full conformance, run the corresponding complete host suite.

- **Engine V4 / schema 2.** Use both canonical fixtures, their independent trace expectations and all 40 named engine cases. Include CFG-02's author-created graph. Preserve the original runtime's retry, handoff, deadline, sealing and replay behavior.
- **Engine V5 / schema 3.** Retain the V4 suite, add CAN-01 through CAN-14 and verify native Agent access. The latency example by itself is insufficient. Report legacy and native results separately.
- **Schema 4.** Keep the prior suites. Run [CMP-01 through CMP-12](../contracts/Composition.md) and [WFA-01 through WFA-16](../acceptance/Conversion.md). Check the actual leaf load receipts before and after conversion, both sibling occurrences and a scoped Skill change through a nested caller.

### 8.3 Required output from the development agent

Deliver the working code, automated tests, reproducible fixtures and a short README. Include exact commands from a fresh checkout, dependencies, changes by file, supported import/export transport, a walkthrough and any unverified assumptions. Run the tests and report observed results. For failures provide the first divergent field or transition, expected and actual values, and reproduction steps.

Report package authoring, legacy binding, native binding, candidate execution, live comparison and release integration separately. Use **passed**, **failed**, **unavailable** or **out of scope**, with supporting evidence or the specific reason. Never collapse a missing host into a passing integration result.

**Completion rule.** Delivery A requires a usable UI and a passing §3 round trip. In this product, delivery B requires the real inspector integration for each supported schema. Delivery C requires an actual execution trace from the local scripted runner. If capabilities are missing, finish the independent work and state exactly which claims remain unverified. Delivery D does not hold up the core editor.

**Host references.** Use the [section map](../contracts/Shared.md) to locate the V4 behavior in §§2–9. [Native parts A–G](../contracts/Native.md) define the schema 3 extension. The [composition contract](../contracts/Composition.md) adds schema 4. The positive test variant in §5.1 is an editor acceptance fixture introduced here. Both canonical host definitions stay unchanged.

## V13.0 integration | Skill boundary

Pin the selected package per authorized leaf call site. Record its loader receipt, isolate its context and reject the propagation of Skill text, credentials or private scratch data through child ports.

Apply [Workbench](../contracts/Workbench.md) and [Execution](../contracts/Execution.md) at the host boundary. Verify the affected [integration cases](../acceptance/Integration.md).

## Implementation order · V13.0

M1 builds the editor, package store and pinned invocation adapter. M2 integrates nested binding inspection. M4 verifies the six legacy bindings through module 07. M5 adds measured Skill adoption and rollback. Report live support separately.

Use [the repository plan](../Greenfield.md) for file ownership, migration dependencies and exit checks.

## V13.0 · Composite contract

Retain the exact Skill revision and private configuration on Step 1. A wrapper cannot inherit or propagate the active Skill.

Follow [Conversion](../contracts/Conversion.md) and [its release checks](../acceptance/Conversion.md).
