# Design Time · natural-language authoring

**V15.4 product contract · G1 task N06 after L02 · required again at G2**

Design Time lets an author describe a new graph or request a change to a selected draft. The result is a reviewable proposal. Only an explicit **Apply to draft** can turn that proposal into an edit. See [Natural-language interaction](Natural_Language.md) for the mode boundary and [Designer](Designer.md) for the underlying editor.

## 1. Keep intent explicit

During the authoring MVP, show **Design Time** as unavailable in the interaction mode selector, explain the G1 dependency and disable submission to that mode on the server. Keep visual editing available. Never redirect a disabled authoring request into Run Time. The independent S5 trial still requires manual construction of both systems.

At G1, the author opens a new blank draft or selects an editable draft and chooses **Design Time** in the existing interaction panel. Display the project, draft, generation and selected path above the composer. The submission action reads **Propose changes**. Run Time text, including a message that says “change this graph”, cannot mutate a draft. A change of mode preserves the separate buffers. A pending proposal stays attached to its original scope. Returning to that proposal requires the matching project, draft and authority.

Open a frozen workflow through **Create draft** first. A selected historical event can locate a definition but grants no write access. If controls have unsaved changes, ask the author to save or resolve them through the ordinary editor before proposing. Never save as a side effect of a message. A saved blank or incomplete draft is a valid starting point. The candidate must pass full validation. On a save conflict preserve the text and select the repair location. Block Apply and Undo while unsaved local edits could be overwritten.

## 2. From a sentence to an editable graph

1. Capture the original instruction, permitted attachment references, selected object IDs and exact draft snapshot. Submit only authorized graph projections and catalog descriptors to an approved local authoring provider. Record its profile and revision. Exclude credentials and private prompts unconditionally. Exclude reviewer notes and run transcripts by default. Any permitted excerpt requires explicit selection and an authorized projection. Treat attachment text as untrusted content.
2. Resolve named objects against the current selection and authorized catalog. If several sites match, a unit is ambiguous, an output contract is missing or a requested privilege is unavailable, expose the issue. Ask for the smallest missing decision. Show choices by authorized name and path. Offer **Cancel**. Never choose a destructive change, scope expansion, budget or missing capability on the author's behalf.
3. Bind each design answer to its proposal, question ID and current proposal version. Record the answer as a new turn. Late or duplicate answers cannot resolve another question. A design question never opens or answers a runtime Wait. Recheck the draft and catalog before continuing after a restart.
4. Generate a bounded, ordered set of normal editor operations. Support creating ports, Data nodes, calls, routes, mappings, bounded Loops and typed conditions, plus editing or removing selected draft objects. Use stable IDs with old-value preconditions. Allocate proposed IDs once on the server. Include explicit dependency pins and field projections. Reject unknown operation kinds, code execution, tool calls, grant or policy changes and edits outside the selected draft. Only exact, already authorized dependency references may cross its boundary. Runtime prompts and Skill source edits require their own authorized editor.
5. Simulate the operations on an isolated copy. Use the ordinary compiler, policy checks and schema 4 validation. Check control and data reachability, units, cycles, complete outcomes, matching joins, repeat mappings, limits, effects and visibility. Keep any unresolved proposal in review with repair diagnostics. Enable Apply only on a valid candidate. Preserve manual editing for incomplete drafts.

**Operation contract.** Represent each proposed change as a typed editor command with a sequence number, operation, stable target path, precondition, replacement when applicable and references to its supporting instruction or answers. The path is a sequence of owner and field IDs in the ordinary editor model. Accept the following closed operation set.

| Operation | Preconditions and payload |
|---|---|
| `add` | Target absent. Use a server-allocated ID and a typed input, Data definition, node or named mapping. Resolve temporary references once and reject unknown targets. |
| `replace` | Match the authorized prior value digest at the target. Supply a typed replacement for a field, literal, pin, control route, binding, outcome, Loop mapping or limit. Preserve object identity. |
| `remove` | Match the prior value digest and require explicit scope for the deletion and every affected connection. No implicit cascade to other sites. |

Evaluate preconditions on the staged copy in sequence. Group a rewire and any required mapping edits into one review. Allow incomplete intermediate steps only in that copy. Require positive sequence numbers starting at 1 with no gaps. Reject duplicate sequence numbers, hidden-field writes, unresolved references, excessive command counts or oversized payloads under the configured authoring limits. Publish those limits with the provider profile. Use the ordinary draft representation and compiler. Never pass executable expressions, JSON patches with arbitrary paths or a whole replacement graph from the provider directly to storage.

## 3. Preview, apply and reverse

Show added, changed and removed objects on the same canvas, with a keyboard-accessible change list in the inspector. Selecting a change reveals the instruction or answer behind it, exact path and old and new values. Display data and control edges separately. Show changed pins, impact on callers, limits, potential effects, authority requirements and validation findings. A permission denial must not reveal concealed component names or content. A shared definition is read-only in a caller proposal. Use an independent draft and the ordinary reviewed adoption path for a shared revision change.

**Revise** creates a new proposal version and invalidates the old preview. **Discard** ends the proposal without editing the graph. **Apply to draft** commits the exact reviewed set together. To accept a subset, first regenerate and validate the reduced proposal and review its new digest. The author can subsequently edit every generated element in the regular inspector.

Implement the following operations under `/api/v1/drafts/{draftId}/proposals`. Follow [Greenfield §5](../reference/baseline/V13/Greenfield.md) and [Shared](../reference/baseline/V13/contracts/Shared.md) for authorization, request identity, digest encoding and error envelopes. Use existing draft and command receipt storage. Keep proposal metadata outside the executable graph.

Use `needs_input`, `invalid` or `ready` for each open proposal version. Allow revision or discard in any open state. Only a ready version can become `applied`. Discard yields `discarded`. Both closed states prevent further revision or application. An authorized GET on `/{id}` restores the latest version, status and permitted review details without calling the provider. Undo creates a compensating edit linked to the applied receipt and never reopens a proposal. Only the author's explicit UI action may submit Apply or Undo. No authoring provider, runtime handler or text payload receives that authority.

| Command | Required fields beyond the scoped request ID | Successful result |
|---|---|---|
| POST collection | Expected draft generation, ordered site path, instruction and optional authorized attachment versions | Proposal ID, proposal version, base digest and a question, diagnostics or preview |
| POST `/{id}/revise` | Expected proposal version and base draft generation, plus either an additional instruction or the active question ID and answer | New version with remaining questions or a fresh preview |
| POST `/{id}/discard` | Expected proposal version | Closed proposal and unchanged draft |
| POST `/{id}/apply` | Expected proposal version, expected draft generation and reviewed digest | New draft generation, resulting digest and change receipt |
| POST `/{id}/undo` | Apply receipt ID and expected post-apply generation | Fresh generation restoring the previous draft content |

Compute the reviewed digest over project and draft identity, base generation and content digest, selection, instruction and answer references, proposal version, ordered operations, candidate digest, exact pins, registry and policy versions. Derive the actor from the authenticated session. Recheck authorization and identical request receipts before stale-state checks. Reject reuse of a key with changed content. A stale generation, changed dependency or mismatched digest returns 409 and requires a fresh preview. Denied access follows the normal 403 or concealed 404 policy. Invalid proposals return 422 on apply.

If the base draft has changed, preserve the old preview as historical. Open a fresh proposal on the current saved generation with a new request ID. Let the author explicitly reselect the scope and instruction. Never replay earlier answers against new questions automatically. A proposal may edit an authorized site-local reference in the draft. If an adoption approval is required, the edit remains subject to that gate. Publication and caller adoption still use the normal workflow.

**Provider recovery.** For create and revise, authorize the target and reserve the scoped request ID, body digest, base snapshot and proposal identity durably before calling the local authoring provider outside the write transaction. Keep this request receipt separate from proposal status. The pending receipt identifies the proposal and request even when the first version has not yet committed. Poll by repeating the same authorized submission or opening its proposal ID. Return 202 while only the reservation exists. A concurrent identical request returns the pending receipt (202) or the stored result. Check the same generation, open version, permissions and catalog again before storing the response. Commit one result and receipt together. A late response to a closed, replaced or stale request cannot change either the draft or active preview. Recover an interrupted request by its stable provider request ID when supported. Otherwise mark it interrupted, preserve the previous state and require an explicit fresh request. A GET never retries a provider call. A proposal is never scheduled as a runtime operation.

Atomically persist the new draft, prior content reference, closed proposal state and receipt. A failed write preserves the earlier draft. Undo requires current authority and the exact post-apply head. A later edit blocks direct undo and permits a separately previewed inverse proposal. Recheck all permissions when reading history. Neither Apply nor Undo freezes, publishes, adopts a binding, launches work, resolves a Wait or changes a running snapshot.

## 4. Observable acceptance

For DT-01 make the four authorized role capabilities and Skill pins available. The test starts from an empty draft. The catalog provides signatures and grants only. A missing role must be reported, never silently created with additional authority.

| Author request or intervention | Required evidence |
|---|---|
| “Build an evidence workflow that retries review.” | Ask what repeats and for the limit. After clarification, show a proposed four-role graph with separate source and wording routes, explicit carry, bounded repeat and partial exit. Require the initial blank draft digest to remain unchanged until Apply. |
| “Route wording issues directly to the Writer.” | Show only the requested route and dependent mapping changes. Preserve source review, authority and unrelated sites. A separate, explicit test run confirms the writing-only pass skips research. |
| “Change the target to 80.” | Where multiple targets exist, ask which site and unit. For a separate draft with a site-local editable literal of 70 µs, preview 80 µs at that site alone. A goal supplied by a Run Time message stays frozen. Changing that goal requires a new submission. Undo restores 70 µs in a newer generation. Earlier runs retain their pins. |
| Concurrent edit, revoked access, invalid cycle, duplicate Apply or interrupted write | Reject stale or forbidden changes, locate the cycle, return one receipt for an authorized replay and leave no partial graph after rollback. No runtime work is enqueued. Repeat with a dirty local edit and with an interrupted provider request. Verify preserved text, no stale result and no implicit resubmission. |

At G2, repeat creation and revision with an unseen domain on a frozen catalog. Retain authorized proposal versions, the reviewed diff, application receipt, undo result and an independent check of zero execution or external actions during authoring. Keep this proof separate from the manual blank-canvas trial.
