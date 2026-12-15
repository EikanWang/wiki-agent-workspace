# Agent Studio V15.4 · Natural-language interaction and acceptance

**General-Purpose Visual Programming Environment for Agent Systems**

This reading edition brings together the new requirements, service contracts, two user trials and all 30 new cases. The canonical module files, typed lab instructions, task register, fixture inputs and machine-readable plan are included in the full ZIP. References to other files below identify their paths in that package.

| Stage | What must work |
|---|---|
| MS1 · N01 to N05, U01 to U03 | Hand-design both systems, operate them using ordinary messages, clarify gaps, inspect exact inputs and preserve the original typed interface. |
| MS2 · N06 in G1 | Create and revise a draft using natural language through a reviewed proposal, with no automatic run or publication. |
| MS3 · G2 | Verify manual construction and assisted authoring independently on the released build. |

Each milestone requires an independent review and an explicit owner decision on the submitted candidate. The tests describe required application behavior. A reader or transcript does not implement these features.


## Part 1 · Run Time and shared data

**V15.4 · Normative product contract for V15**  
The owner builds the graph. A person using the graph can supply a goal in ordinary language, answer questions and inspect the result without knowing the graph's internal types. The same workspace will also support proposals for creating or changing a design. Those actions have different targets, permissions and evidence.

### 1. Choose the target explicitly

| Mode selected in the Interaction Panel | User example | Authorized result | Delivery |
|---|---|---|---|
| Run Time | “Does kernel K support Windows, and did CI verify it?” | One run of the selected frozen workflow, including its clarification turns and authorized output | Required for the authoring MVP, tasks N01–N05 |
| Design Time | “Add a second independent reviewer after the Writer.” | A proposed change to one identified editable draft. The user may review, revise, discard or apply it. | Required in G1 task N06 and tested again at G2 |
| Existing typed entry | An API call already binds the validated input versions | Normal typed invocation without conversation | Continues to work at every stage |

**NL-01 · Mode isolation.** Before submission always display mode, project, target name and exact revision or draft generation. Never infer the mode from verbs such as “run”, “change” or “approve”. Selecting Design or Debug changes the canvas view. It does not redirect a message. Maintain separate composer buffers and histories per mode and target. Switching mode cannot submit a buffer, answer a pending question or modify an active run. Revalidate a changed target before accepting anything. Until G1 the Design Time option explains its release stage and cannot submit requests.

**NL-02 · Interaction Panel.** Provide a collapsible **Interact** dock in the existing workspace alongside History. Support multiline text, explicit Send, an authorized attachment picker, visible context chips, progress, questions, replies, final results and links to the selected graph event. A plain Enter inserts a newline. Ctrl+Enter or Cmd+Enter submits the focused composer. Show **Start run** for a new message and **Answer** only for an explicitly selected open question. Display waiting target, remaining turns and deadline. Keep composer drafts on recoverable errors. Separate a runtime approval control from both actions. The user can expand the dock for a long document without navigating to another screen.

Key draft messages by actor, project, mode and frozen revision or draft ID and generation. Also bind replies to the run, Wait ID, question ID and revision, or the selected draft path, proposal version and design question. Display those targets before submission. A late reply, selection change or late network response must never redirect a buffer. Preserve recoverable text in its original scope. Clear inaccessible content upon sign-out or loss of authority. Suppress the submit shortcut during input-method composition. Retry a lost response with the original request identity. A deliberate new submission receives a fresh identity.

### 2. Build the graph

**NL-03 · User Input Node.** In the stencil palette choose **User Input**. This visual boundary declares a named public Data node, by default `request` of type `UserRequest`. The binding inspector selects the accepted fields, required content, allowed media, byte limits, context scope and visibility. The author may expose several inputs. Supply every required public input at launch. Omit unbound optional inputs from the run map. Resolve optionality, nullability and defaults using pinned public contract metadata outside the closed schema 4 record. Without this metadata all declared public inputs are required. Apply permitted defaults only to proven absence. Explicit null requires a nullable type. A supplied invalid or unauthorized version fails validation even on an optional port. For the missing-device trial keep the profile optional across the entire intake path. None of these steps may invent a profile. The trigger determines when to submit. The node declares what is accepted. Selecting a node never starts a run.

Offer plain text first. The same boundary can accept typed fields, documents, images, code, URLs, repository references and explicitly selected conversation excerpts through authorized immutable references. A reference is data. Resolving remote content requires an independently granted adapter. Never execute attached code, import historical instructions as trusted policy or forward the entire conversation by default. Require at least one permitted nonempty element, enforce the selected input contract and reject unrecognized or oversized parts before dispatch. Preserve original Unicode, whitespace and language separately from any normalized copy. Empty or whitespace-only text is insufficient for a text-required port.

**NL-04 · Task Understanding Agent.** This is an optional ordinary Agent, configurable as a leaf with one pinned Skill or as a reusable Workflow Agent. Authors select authorized input projections, candidate fields and the output contract. Configure a model, instructions and Skill only on leaf definitions. A Workflow Agent delegates through its pinned callable graph without adding a session. They can replace it, bypass it or invoke it in another workflow. The editor must allow all three paths.

| When | Visual connections |
|---|---|
| Simple question answering | User Input → authorized text projection → response Agent → User Output |
| Structured task from language | User Input → interpretation and clarification workflow → checked mapping → existing business workflow → User Output |
| Fully typed input | Validated input versions → existing business workflow → typed result |

The business workflow keeps its existing public inputs. In the labs, create the Prepare task child visually and place interpretation and validation inside its Loop. A Wiki workflow still accepts `question: WikiQuestion` and performance accepts `initial: PerfState`. Do not change every downstream component to consume messages. At MVP supply an approved local interpreter for the authored lab contracts. It must process variations, prior answers and explicit corrections. A lookup that maps a whole sentence, example ID or Round number to a prerecorded task fails acceptance. A live model is optional. Show the active provider and its limitations.

**Reproducible local interpretation.** Before independent trials, freeze the local adapter, task schema, validator, language coverage, vocabulary, normalization rules and supported units. The reference lab profile accepts ordinary English for structured interpretation. Keep direct Unicode entry, including Chinese, independent of language support. No network, provider key or live service is required. Publish the supported phrasing categories to testers. Keep withheld sentences and expected results outside the adapter and authoring catalog.

- Extract fields from separately matched clauses and spans. Support changes of clause order, whitespace, punctuation and keyword case. Preserve case-sensitive identifiers and dimension order. Recognize “support” and “compatible with” for the platform inquiry and “CI” and “continuous integration” for the verification inquiry. Extract the subject, platform and release independently. Do not infer a successful verification from the question.
- For performance, extract the workload or explicitly selected profile, device, dtype and dimensions where relevant. Accept “median latency” or “p50 latency”, “at most”, “no more than” or “≤”, and µs, μs, us or microseconds. Normalize those spellings to the registered microsecond unit and an inclusive upper bound. A bare number supplies neither a unit nor a metric. Other units require a declared checked conversion. Preserve source bytes and record each normalization.
- Combine compatible facts across turns. A marked correction such as “replace R1 with R2” supersedes the cited user value while retaining its origin. Two distinct candidates without clear precedence require clarification. Unsupported, negated or ambiguous critical constraints must remain unresolved until expressly clarified. Ask within the configured allowance and otherwise return the corresponding partial result. Do not run the business child on a guessed interpretation.
- After the freeze, an independent tester paraphrases each supported request and changes one value. Verify equivalent typed values for a paraphrase, the corresponding change for a changed value, and distinct source spans where text differs. Include unsupported input and a contradiction. Capture the versioned interpretation and validator outputs, any addressed questions and the actual number of business calls.

**NL-05 · Validation.** A pinned Task validates required fields, type, presence, range, unit, contradictions, allowed values, access scope and evidence of origin. It derives the missing or disputed field list independently of the Agent. Treat model suggestions as candidates. Require explicit, unambiguous support for critical identifiers, limits, target metrics and measurement units, or an allowed named profile selected by the user. Never infer permission, reviewer identity, verification results, a baseline, a merge or a credential from text. Optional defaults must be visible and traceable. Failure to read a protected field must not trigger a fallback to a weaker source.

### 3. Versioned data contracts

Use registered type revisions. Keep service metadata outside the closed graph records. Distinguish absent from explicit null, false, zero and empty lists. An authorized correction creates a new version. Reject a conflicting edit to an earlier message in a sealed run. Stable field IDs survive changes to display names.

| Record | Required content and ownership |
|---|---|
| `UserRequest` | Exact `text`, ordered `attachmentRefs` and `contextRefs` arrays. Optional `locale` and typed `fields`. The service records message ID, session, actor, project, mode, timestamp, digest and classification in the trusted envelope. |
| `IntakeSlot` | Tagged slot value. The initial variant `uninitialized` has no payload. The `active` variant holds an IntakeState. The initial literal, current slot and feedback use the same registered type. |
| `IntakeState` | Immutable original request reference, ordered answered-turn references, previously validated values with provenance, unresolved fields, answer count, pinned task contract and the selected profile version if present. Initial count is zero. |
| `TaskProposal` | Task type, field candidates and supporting message spans or approved profile references, optional uncertainties and suggested questions. It cannot set the validation verdict. |
| `ValidationReport` | Revision of the rule set, normalized fields, origins per field, required omissions, conflicting alternatives, diagnostics and the next allowed action. Only a ready report can carry the validator's sealed TaskSpec reference. Invalid technical output and authorization failures are faults. |
| `ClarificationRequest` | Question ID, target field IDs, prompt, allowed response contract, expected state version, permitted respondent scope, deadline and wait identity. The service owns routing metadata. |
| `Answer` | Exact new message and approved attachment references, question ID and immutable link to the admitted response receipt. Never edit the first message to append a reply. |
| `TaskSpec` | A new immutable value sealed only after successful validation. Records task type, typed parameters, units, explicit constraints, validator revision and authorized origins. Required open fields must be empty. |
| `IntakeResult` | Tagged value. The ready variant carries a checked TaskSpec reference. The incomplete variant carries safe gap IDs and a reason, with no dispatchable task reference. |
| `UserResponse` | Renderable text or document reference, permitted citations, unresolved items, outcome, reason and source event references. Preserve partial status and distinguish execution state from check quality. |

Store field origins as a stable field ID plus source kind and version. For a text span include message version and a zero-based half-open UTF-8 byte range. For a structured source use its immutable value ID and field path. Store the transformation name for normalization. Unmodified spans use identity. The example below omits identity metadata. An untrusted model cannot invent service-owned origin IDs. Check referenced bytes and current grants. Require permitted projections at every child boundary. Preserve hidden provenance server-side and return redacted navigation when a source is inaccessible.

#### Example of two distinct values

A visible message submitted in Run Time may have this payload.

```json
{
  "text": "Does kernel K support Windows, and did CI verify it?",
  "attachmentRefs": [],
  "contextRefs": [],
  "locale": "en"
}
```

The selected workflow requires a release. After the user answers “R2, on Windows.” the validator can seal the following TaskSpec. The version IDs below are illustrative.

```json
{
  "taskType": "wiki.review",
  "parameters": {"kernel": "K", "platform": "Windows", "release": "R2"},
  "constraints": {"criticalQuestions": ["support", "ciVerification"]},
  "validatorRevision": "wiki.task@1",
  "origins": {
    "kernel": {"source": "message", "version": "msg-1", "bytes": [12, 13]},
    "platform": {"source": "message", "version": "msg-1", "bytes": [22, 29]},
    "release": {"source": "message", "version": "msg-2", "bytes": [0, 2]},
    "criticalQuestions": [
      {"source": "message", "version": "msg-1", "bytes": [14, 21]},
      {"source": "message", "version": "msg-1", "bytes": [39, 48]},
      {"source": "profile", "version": "wiki.r2-check@1", "path": "/criticalQuestions"}
    ]
  },
  "openFields": []
}
```

The profile supplies the required coverage checklist. The two actual subquestions must be supported by the original request. The trusted adapter intersects the requested source scope with the permitted scope when assembling WikiQuestion. Identical text in two runs has distinct message identities.

### 4. Multi-turn clarification

**NL-06 · Resolution policy.** Ask only about fields needed to proceed. Permit one answer to supply several fields. Keep valid fields not changed by the answer. Treat an explicit correction to a user-owned field as a new candidate, invalidate affected derived values and revalidate. If two readings remain plausible, present the alternatives and request confirmation. While a question is open, its authorized field list must include any user-owned fields the respondent may correct. Reject out-of-scope edits. A correction cannot rewrite sealed inputs or expand grants. Once the task is sealed, even before domain dispatch, a correction requires an explicit new submission and a new run with a visible link to the previous one. It never changes history.

**NL-07 · Bounded interaction.** The author sets a finite reply limit N and an absolute deadline. For the two native labs use N = 3 and a 15-minute clarification window capped by the root deadline. For these labs calculate the absolute deadline when the first question commits and persist it once. Later questions and restarts do not extend the window. Before asking again, if the window has ended, resolve expiry through the normal Wait timeout path without offering a live question. Honor previously admitted answers under T13. Set the normal local Loop limit to N + 1. A successful last reply must still be validated. N = 0 allows one evaluation with no question. Replies accepted as relevant messages but still incomplete consume one turn. Empty transport bodies, duplicates and unauthorized attempts do not. A clarification does not reserve a performance experiment, count as a research pass or retry an operation.

| Event | Durable response |
|---|---|
| Complete on entry | Seal the task and admit exactly one authorized business call. No Wait. |
| Missing or conflicting fields with turns available | Commit one addressed Wait before showing its question. Yield the worker. |
| Accepted response | Append one Answer, advance the intake state once and evaluate again. Do not create another root run. |
| Still incomplete after N answers | Return partial with `clarification_limit` and the allowed unresolved list. No further question or business call. |
| All task fields supplied but no matching capability exists | Return partial with `profile_unavailable`. Never substitute a different device. An explicitly forbidden resource instead follows the normal access failure path. |
| Question deadline wins | Return partial with `clarification_timeout`. A later response cannot reactivate the question. A root stop already committed takes precedence. |
| User stops or authority is revoked | Use T15 cancellation or the applicable access failure. Preserve committed events and refuse stale input. |

**NL-08 · One engine.** Use schema 4 and the scheduler in Runtime (`docs/Runtime.md`). The stencils and human-facing labels introduce no new serialized node kinds. Keep one flat outer workflow and two independently callable children for the structured path.

1. The root binds `request` and any separately validated profile pins. It calls **Prepare task**, a pinned child with its own local Loop and End. The root continues through the Branch, Merge and root End described below. The child's declared returns are `completed` and `partial`. Both publish `ready: Boolean` and `result: IntakeResult`. Accept only completed with true and ready, or partial with false and incomplete. Reject inconsistent output before consuming it.
2. In the child, initialize the IntakeSlot with the tagged literal `uninitialized`. On the first pass the Open task constructs a bound IntakeState from the immutable request and pinned contract with zero replies. On repeat it unwraps the active slot and verifies the same request, contract and selected profile on the carried state. Read the immutable original request as a separate outer input on each pass. Run interpretation, then Validate. A Branch on the validation disposition selects a ready exit, a terminal gap exit or **Ask**. Only Ask reaches the T13 Wait. An answer routes to **Append** then requests repeat at the first operation. Feedback maps the slot to Append.nextState. A timeout exits explicitly.
3. Use one common type for the Loop result. Register a producer on every exit, including a safe fallback from Append on a denied repeat. The host supplies the reason. A planned final unresolved pass takes the explicit limit exit. Unexpected local exhaustion stays partial with `budget_exhausted`. The child End projects the tag and Boolean.
4. Map both child return labels explicitly to the caller's Branch on `ready`. The true case unwraps the checked TaskSpec and binds a typed adapter output to the chosen business child. Recheck grants, mapped values and required inputs before T06. The false case produces an incomplete UserResponse. Never send a placeholder domain input.
5. Map every declared business return explicitly. In the two labs pin a callable revision whose registered End also projects a public `status` agreeing with the sealed child metadata. If the original End does not expose it, create a separate compatible revision without changing the original typed caller. Wire both raw return keys to the same authorized formatter. It binds the declared status and all other required outputs to one UserResponse, preserving partial and its reason. Merge only the chosen ready or incomplete case. One root End projects the authorized User Output. Failed and blocked stops use T15. No successful End may be inferred from a stopped child.

Use the same compiler, scheduler, activation ledger and debugger. The combined lab profile reserves at most 512 root activations across all children, with the inherited counting rule. The original 100-activation compatibility fixture is unchanged. Exercise a smaller global cap separately. Limit exhaustion at the root is a blocked stop. Neither local Loop counter renumbers the other.

#### Wiring table for the two native labs

Use this as a construction recipe. The author creates all connections. Names are examples in the catalog. Dispatch by pinned type, binding and handler revision. The labels have no special meaning in the compiler.

| Operation | Data bindings | Route or publication |
|---|---|---|
| Open · Task | Original request, current state slot, pinned task contract, optional selected profile | Emit bound state and a restricted view of the message history. Continue to Interpret. |
| Interpret · Agent | Authorized history view and visible contract | Emit TaskProposal. Continue to Validate. |
| Validate · Task | Open.state, proposal, allowed schema and any explicitly selected authorized profile | Emit ValidationReport and a disposition. Only a valid ready report can contain a TaskSpec reference. |
| Choose · Branch | Validate.disposition | Select ready, ask, limit or unavailable. Route to Seal, Ask, Limit or Unavailable. Each terminal task emits the same IntakeResult type. |
| Seal · Task | Validated ready report | Wrap the existing immutable TaskSpec reference in the ready IntakeResult. Never issue a second task. |
| Limit or Unavailable · Task | Validated gaps | Use distinct exits clarification_limit and profile_unavailable. No TaskSpec on either. |
| Ask · Wait | Report and state, permitted respondent and deadline configuration | Register the question. On an answer bind its immutable receipt and continue to Append. On timeout route to Expire. |
| Append · Task | Open.state, current report and admitted answer | Emit nextState as an active IntakeSlot and an incomplete fallback with the unresolved fields. Request repeat at Open with nextState. |
| Expire · Task | Timeout receipt and safe question fields | Emit an incomplete result and exit clarification_timeout. |

The three terminal tasks and Expire supply one publication per corresponding exit. Bind the denied-repeat publication to Append's fallback. Every exit maps to the same local End. Routes use the ordinary node, repeat and exit encodings. No unbound field from a skipped arm is required. When no profile exists and the contract's user-supplied task fields are complete, choose unavailable immediately. No permission check can be deferred to avoid a denial.

At the caller, the ready Branch has a matching Merge. Its true path chooses a domain adapter, one pinned business Workflow Agent and a formatter. Its false path formats the unresolved fields with the original reason. Each supplies the same response type. Preserve the source map through the Merge and End. In the Wiki trial issue the original question as two independently reviewable subquestions. In the performance trial supply no placeholder baseline, device or goal. Use only the active authorized profile and validated goal.

**Worked counterexample.** “Optimize RMSNorm on BMG.” is followed by “FP16, shape [4096, 8192].” and “Target median latency at most 70 microseconds.” Without a matching device profile these three intake evaluations produce two clarifications and a partial result. They produce zero profiling jobs, zero experiments and no performance assertion about BMG.

### 5. Output, inspection and release

**NL-09 · User Output.** Bind User Output to the public End projection. Show the answer, relevant citations, gaps, execution status and check verdict separately. A delivered business answer must retain its sealed scope and evidence. Preserve explicitly partial replies. A disputed or stale claim cannot reappear through a generated summary. A blocked or failed run displays the permitted diagnostic and last verified facts without manufacturing a normal End.

**NL-10 · Debugger.** Select any message, question, reply, parsed field or response to navigate to the authorized source value and exact execution occurrence. Trace request → proposal → validation → Wait → answer → sealed task → mapped input → child result → response. Compare two interpretation passes. Expose the observable rule, permitted input values and decision reason. Keep hidden model reasoning, private prompts, credentials and unrelated session content out of the transcript. An earlier cut cannot show a later reply. Reopening or replaying a trace cannot send a message, consume a Wait or publish again.

**NL-11 · Design Time.** The same dock targets a draft only when the user explicitly selects Design Time. Follow the proposal contract (`docs/Design_Time.md`). Ask design questions in a separate proposal conversation. Require a human-readable diff and a generation-checked Apply. A design proposal cannot satisfy a runtime question or approve an action. A runtime request cannot create a draft patch.

**NL-12 · Acceptance.** Apply the natural-language acceptance matrix (`docs/NL_Acceptance.md`) alongside the author trial (`docs/Author_Trial.md`). Technical and human evidence remain distinct. The offline guide describes these requirements. Its local expression and handoff exercises cannot close any new application gate.


## Part 2 · Interaction Panel and controls

See Natural Language (`docs/Natural_Language.md`) for the binding types, Runtime §7 (`docs/Runtime.md`) for message and Wait commits, and Design Time (`docs/Design_Time.md`) for authoring proposals. Keep the canvas mounted throughout. This panel shares the selection with the other docks.

| Control | Required observable behavior |
|---|---|
| Interact | Open a resizable dock next to or tabbed with History. Keep the target, active question and mode in the dock header. Focus returns to the last selected node on close. |
| Mode | Choose Run Time or Design Time independently of the Design and Debug view buttons. Show the unavailable authoring option with its G1 explanation before enablement. Preserve unsent text separately by target. Mode changes never move a draft message or acknowledge a Wait. |
| User Input | Choose the default message form, permitted structured fields and references, bind the public port and preview the authorized value. The user sees a text composer, with no JSON requirement. |
| Task Understanding Agent | Add a Single Agent or existing Workflow Agent through Add Node. Select the pinned task contract and Skill where applicable. Configure the field mapping independently of the model and the validation Task. |
| Clarification | Add a Wait with purpose clarification and a question editor for allowed field IDs, respondent policy, accepted content, deadline and missing-field text. Show the feedback edge, reply cap and timeout exit. |
| User Output | Select the End projection for text, references, citations and gaps. The same response in History navigates to the producing execution. |
| Details | Inspect original message, attributed candidates, normalization, validation failures, policy defaults, reply links and actual task sent to the child. Redact unavailable fields. A selected source link focuses the relevant node, version and event with a return path. |

The author must be able to draw the direct route and the guarded route from a blank project. Show every generated Data node, closed branch outcome and typed boundary in expanded view. An empty branch, missing timeout route, incompatible projection or unbounded clarification path is a validation error. Changing the active editor does not change a pending reply's target. Display stale or expired questions read-only with a reason. Never request a secret to repair a denied binding.

For a long conversation keep each reply visually associated with its question, show the active run ID and expose explicit **Answer**, **Stop**, **Start run** and **View trace** actions as applicable. A user returning from another project must neither send a draft to the wrong run nor accidentally submit a queued answer. A screen reader must announce pending questions, validation errors, completion and failure without relying on color. Separate approval controls show the action, actor requirement and exact subject.

For the authoring MVP, the existing structured-input editor remains valid. The user must also be able to send an ordinary sentence in both labs. The independent trial begins with an empty graph and manual wiring. After G1, rerun that manual trial with the design assistant disabled and test proposal-based authoring separately.


## Part 3 · Run Time service and recovery

This section gives the wire and transaction rules for Natural Language (`docs/Natural_Language.md`). Use the existing local service under `/api/v1`. A session groups messages in the UI. It is never authority to resume a run. Distinguish the execution mode already present on launch (normal or debug) from the Interaction Panel target (Run Time or Design Time).

#### First message and output

1. Build a typed `UserRequest` with the ordinary `kind=input` draft path. Resolve allowed references, media, size and context projections. Freeze it at the saved generation. The service owns its authenticated message envelope. Use the resulting immutable value version as the durable message identity. Display a client-only pending entry until launch commits. If launch fails, keep the draft or frozen version available for a deliberate retry. Do not display a fictitious run.
2. Post to `/runs` with the existing `requestId`, frozen root `revisionId`, one frozen version per configured public binding in `inputVersionIds` (`request` is the default port), any declared profile bindings, execution mode and optional approved debug plan. T01 links the message version and interaction scope to the new run, its event and initial work in the same commit. A retried launch with identical IDs returns the same run. A deliberate new submission freezes a new message version and uses a fresh launch key. A lost-response retry reuses the original key and exact frozen version IDs. A message cannot select a different execution target.
3. Project messages and results from the same authorized event stream as History. Store ordered references on typed values, question registrations, inbox receipts, result commits and terminal events. Read with `GET /runs/{id}/events` at an authorized cut. Resolve versioned content under current grants. Never build a second mutable conversation log as the execution source of truth.
4. For an entry graph that calls the Wiki workflow as a child, perform its freshness check, invalidation, release decision and pure End seal at T07 in one publication. This replaces the standalone root's T10/T11 path only for that invocation. T08 projects the authorized return. The flat entry root at T11 may only display what that seal permits. It cannot generate new claims. Recheck visibility on delivery. Failure to consume a child seal must never trigger a second review or promotion.

#### Clarification Wait

Register a handler for the existing `wait` kind under a distinct purpose `clarification`. An ordinary T13 operation owns the question. The server returns permitted question data through the run event stream, including wait ID, question ID, revision, subject digest, deadline and field IDs. Use a distinct `POST /runs/{runId}/waits/{waitId}/answers` route. Requests carry these fields.

```json
{
  "requestId": "reply-2",
  "questionId": "q-release",
  "expectedWaitRevision": 1,
  "subjectDigest": "sha256-of-the-authorized-question",
  "answer": {
    "text": "R2, on Windows.",
    "attachmentRefs": []
  }
}
```

The digest above stands for the exact server-provided digest, never an instruction to compute one from the screen. Resolve principal, project, run generation, owning operation, activation path and authorized respondent from the server. A question digest binds those identities, purpose, field list, constraints, input state version and absolute deadline. The reply references new permitted attachments only. Do not trust identity, answers, approvals or mode selectors embedded inside text.

| Boundary | Required behavior |
|---|---|
| T13a | Store the live question, immutable subject and timer before yielding. Show it only after commit. Restart restores its original ID, head, grants and deadline with current authority rechecked. |
| T13b | Authenticate, validate envelope and grants, deduplicate the actor-scoped request, and verify wait purpose, identity and head. Serialize admission with expiry and competing answers. Record the immutable Answer and receipt durably. Reply 202 with receipt ID and wait ID. This acknowledges admission only. |
| T13c | Consume the first eligible admitted reply once. Publish winner, typed answer binding, outcome, event and one continuation atomically. A timeout resolves the timeout outcome once. The scheduler rechecks generation, authority and any stop fence. |
| T09 | Append consumes the accepted Answer version. Its new state and derived origins are durable before repeating. T09 carries exactly that state to one new intake Round. A crash cannot create a duplicate message, repeat, reply charge or downstream invocation. |

**Race rules.** Reuse the original immutable receipt after a lost response under current access. Check the idempotency key and canonical body before testing the old wait head. A changed body under an existing key, a second distinct winning attempt, a resolved question or a mismatched version returns 409 with no action. Reserve a single admissible answer slot at T13b. Serialize different authorized responders against that slot. No new candidate may replace an admitted answer. If authority is lost between admission and resolution, fence the slot and apply T15 with `access_denied` unless a stronger blocked reason applies. Retain the protected receipt. Publish no usable binding and dispatch no business work.

The first eligible durable admission by the deadline wins, including equality if committed first. Drain pending admissions before timeout. A timeout committed first cannot be overturned. A late, duplicate or delayed event cannot attach to a later question. Return 400 for malformed syntax, 422 for wrong purpose or invalid content and 403 or concealed 404 for denied resources. A structurally valid but semantically incomplete answer proceeds to validation and consumes one turn.

**Isolation.** The approval endpoint and provider inbox reject clarification payloads. The answer endpoint rejects approval and provider wait IDs. A debug resume cannot satisfy any of them. Never interpret “yes” in the composer as authorization of an action. A cancellation fences pending work. An access revocation cannot turn missing authority into a request for credentials.

#### Persistence and trace coordinates

Reuse the records planned for 003–006. Add the typed contracts and classification at 003, immutable message values and ordered events at 004, wait purpose, deadline, subject revision, inbox identity, correlation indexes and one resolution at 005, then debug source navigation at 006. Use the existing project-scoped records or companion tables in the corresponding unapplied migration. Never rewrite applied SQL. A pre-existing installation that already applied those migrations needs a separately reviewed forward compatibility migration before enablement. The empty-repository plan still follows 001–008 in order.

Use an immutable message reference and a unique run-scoped turn per admitted user contribution. Display clarifying questions at their own event coordinates. Keep operation, attempt, invocation, Loop instance, Round, arm, commit and ordinal. A pending cursor reads only the selected authorized cut. Resume or stop requires the live continuation. No provider response, generated field or transcript rendering is a substitute for a committed event.

#### Required fault injections

Crash after T13a, after T13b before its response, after T13c before Append, after Append before T09, and after T07 before T08. Reopen the run and resend the original accepted ID where applicable. Assert one prompt per wait, at most one accepted reply, a single loop transition, one business invocation when ready and no business work on incomplete termination. Add races at the deadline, concurrent replies from two tabs, revocation during the wait and a child waiting while a sibling advances. See NL acceptance (`docs/NL_Acceptance.md`).


## Part 4 · Design Time proposals

**V15.4 product contract · G1 task N06 after L02 · required again at G2**

Design Time lets an author describe a new graph or request a change to a selected draft. The result is a reviewable proposal. Only an explicit **Apply to draft** can turn that proposal into an edit. See Natural-language interaction (`docs/Natural_Language.md`) for the mode boundary and Designer (`docs/Designer.md`) for the underlying editor.

### 1. Keep intent explicit

During the authoring MVP, show **Design Time** as unavailable in the interaction mode selector, explain the G1 dependency and disable submission to that mode on the server. Keep visual editing available. Never redirect a disabled authoring request into Run Time. The independent S5 trial still requires manual construction of both systems.

At G1, the author opens a new blank draft or selects an editable draft and chooses **Design Time** in the existing interaction panel. Display the project, draft, generation and selected path above the composer. The submission action reads **Propose changes**. Run Time text, including a message that says “change this graph”, cannot mutate a draft. A change of mode preserves the separate buffers. A pending proposal stays attached to its original scope. Returning to that proposal requires the matching project, draft and authority.

Open a frozen workflow through **Create draft** first. A selected historical event can locate a definition but grants no write access. If controls have unsaved changes, ask the author to save or resolve them through the ordinary editor before proposing. Never save as a side effect of a message. A saved blank or incomplete draft is a valid starting point. The candidate must pass full validation. On a save conflict preserve the text and select the repair location. Block Apply and Undo while unsaved local edits could be overwritten.

### 2. From a sentence to an editable graph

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

### 3. Preview, apply and reverse

Show added, changed and removed objects on the same canvas, with a keyboard-accessible change list in the inspector. Selecting a change reveals the instruction or answer behind it, exact path and old and new values. Display data and control edges separately. Show changed pins, impact on callers, limits, potential effects, authority requirements and validation findings. A permission denial must not reveal concealed component names or content. A shared definition is read-only in a caller proposal. Use an independent draft and the ordinary reviewed adoption path for a shared revision change.

**Revise** creates a new proposal version and invalidates the old preview. **Discard** ends the proposal without editing the graph. **Apply to draft** commits the exact reviewed set together. To accept a subset, first regenerate and validate the reduced proposal and review its new digest. The author can subsequently edit every generated element in the regular inspector.

Implement the following operations under `/api/v1/drafts/{draftId}/proposals`. Follow Greenfield §5 (`reference/baseline/V13/Greenfield.md`) and Shared (`reference/baseline/V13/contracts/Shared.md`) for authorization, request identity, digest encoding and error envelopes. Use existing draft and command receipt storage. Keep proposal metadata outside the executable graph.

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

### 4. Observable acceptance

For DT-01 make the four authorized role capabilities and Skill pins available. The test starts from an empty draft. The catalog provides signatures and grants only. A missing role must be reported, never silently created with additional authority.

| Author request or intervention | Required evidence |
|---|---|
| “Build an evidence workflow that retries review.” | Ask what repeats and for the limit. After clarification, show a proposed four-role graph with separate source and wording routes, explicit carry, bounded repeat and partial exit. Require the initial blank draft digest to remain unchanged until Apply. |
| “Route wording issues directly to the Writer.” | Show only the requested route and dependent mapping changes. Preserve source review, authority and unrelated sites. A separate, explicit test run confirms the writing-only pass skips research. |
| “Change the target to 80.” | Where multiple targets exist, ask which site and unit. For a separate draft with a site-local editable literal of 70 µs, preview 80 µs at that site alone. A goal supplied by a Run Time message stays frozen. Changing that goal requires a new submission. Undo restores 70 µs in a newer generation. Earlier runs retain their pins. |
| Concurrent edit, revoked access, invalid cycle, duplicate Apply or interrupted write | Reject stale or forbidden changes, locate the cycle, return one receipt for an authorized replay and leave no partial graph after rollback. No runtime work is enqueued. Repeat with a dirty local edit and with an interrupted provider request. Verify preserved text, no stale result and no implicit resubmission. |

At G2, repeat creation and revision with an unseen domain on a frozen catalog. Retain authorized proposal versions, the reviewed diff, application receipt, undo result and an independent check of zero execution or external actions during authoring. Keep this proof separate from the manual blank-canvas trial.


## Part 5 · Wiki trial

Run this additional MVP trial at S5 in N05, then repeat it independently for human acceptance. Start with the blank project for S4W in Wiki (`docs/Wiki.md`). Once you have constructed the review workflow, make the revision callable through a Workflow Agent. For this entry graph use the variant whose pure End also exposes `status` consistent with its completed or partial seal. Keep the original typed example available. Within the same project create a blank entry graph. In the designer, add a **User Input Node** for the public input `request` of type `UserRequest`. Connect the raw request to a manually built **Prepare task** Workflow Agent. Inside its own Loop wire the **Task Understanding Agent** and its `TaskProposal` to deterministic **Validate**. Other callers can still bind a valid `WikiQuestion` directly.

Use the shared interaction contract (`docs/Natural_Language.md`) for Ask, Append and the bounded repeat. Wire both child returns to a Branch on `ready` and check agreement with `result: IntakeResult`. Only the true arm maps the immutable `TaskSpec` and authorized profile to one frozen `WikiQuestion`. Bind it to the review workflow's `question` port. Format both `completed` and `partial` returns from that workflow with their sealed status, reason, document, citations and gaps. The false arm formats only the intake gaps and reason. Merge the chosen `UserResponse` and project **User Output** at one root End. A T15 stop cannot produce a normal response. The six-Round review Loop starts at 1 after intake.

| Interaction or observation | Required result |
|---|---|
| In **Run Time**, send “Does kernel K support Windows, and did CI verify it?” | Retain the exact message and authorized `attachmentRefs` and `contextRefs` as separate data. Propose kernel K, Windows, a support question and a CI question. Validate finds that the release is missing. No search, draft or source receipt exists yet. |
| Ask which release applies to both questions. Restart the worker before the reply. | Reopen the same unresolved Clarification Wait. Keep the question, message history and pending field visible. A debugger command cannot answer. |
| Reply “R2, on Windows.” | Resolve that Wait once. Derive Q1 for Windows support and Q2 for Windows CI verification, both in R2. Link the release to the reply and the two questions to the original turn. The permitted prefix and recognized scopes come from the authenticated source profile. Neither message assigns grants. |
| Before the first final review, atomically append the corrected summary and the R2 log. | Invoke the business workflow once. Its two research passes produce the approved C7 with E12@2 and C9 with E14@1. Select the displayed answer to inspect its release event, both citations and the version of `question` derived from the conversation. |

Start a fresh run from the initial rows. At the same breakpoint append only the corrected summary and withhold the R2 CI log. Show the surviving support claim and an explicit Q2 gap in the panel. A conversational summary cannot add an unsupported CI claim. Test a message requesting access outside the permitted collection. Enforce the access policy before any prohibited read. A citation in a message or attachment cannot bypass independent review.

Change the requested release in a fresh run. Inspect the new typed binding before search. Read-only replay of the earlier run must retain R2 and its exact source revisions under current permissions, without new provider calls. Apply the language acceptance checks (`docs/NL_Acceptance.md`) to the run and its interaction history.


## Part 6 · Performance trial

At S5 run N05 after the typed S4P trials in Performance (`docs/Performance.md`). Repeat it independently for human acceptance. Starting from the blank project, construct the optimizer and publish it as a Workflow Agent. In a new empty entry graph in the same project, add a **User Input Node** exposing `request` of type `UserRequest`. Call the **Prepare task** workflow you build using the bounded clarification path (`docs/Natural_Language.md`). Inside its own Loop wire a **Task Understanding Agent** to propose a `TaskProposal` with field-level message references, then add deterministic **Validate**, Ask and Append. Keep the original messages and authorized `attachmentRefs` and `contextRefs` intact. The explicit Agent binding is optional outside this trial.

Route both Prepare task returns to a Branch on `ready`. Check that the return and `result: IntakeResult` agree. Only the true arm maps the immutable `TaskSpec` and trusted profile to a frozen `PerfState` and binds the optimizer's `initial` port. Format both `completed` and `partial` optimizer returns using report, status and reason. On false, format only the intake gaps and reason. Merge the selected `UserResponse` and project it at one root End. T15 stops have no ordinary return. Show the selected device, measurement unit, effective thresholds and provenance in the Interaction Panel. The role authorized to answer a clarification gains no approval or merge authority. Keep the proposal validator separate from the optimizer's **Validate** task, which checks candidate measurements.

##### Controlled run on the synthetic device

1. Select the authorized synthetic profile explicitly labeled **Local test · fake-gpu-0**. In **Run Time** send “Optimize the kernel in the local test profile.” The profile supplies the pinned repository, configuration, verified baseline, workload descriptors, guard policy and budgets. Require a user-supplied latency goal for this exercise. The earlier typed example's 70 must never silently fill that field.
2. Ask for the target metric, direction, value and unit. Before reply, require zero profiling calls, reservations and PR pairs. Reply “Target median latency at most 70 microseconds.” Associate T's median latency, inclusive upper bound and 70 µs with this message. Match the metric and unit against the workload descriptor. Only an authorized adapter may supply baseline observations and identity.
3. Run the existing optimizer once. Resolve each separate Review and Observe Wait with the independent synthetic provider and authorized reviewer defined by the S4P gates in Performance (`docs/Performance.md`). **User Output** must label the data synthetic, show 100 → 76 → 69 µs, two verified promotions, 31% latency reduction and `target_met`. Select the result to trace the two measurement phases, the goal binding and its originating reply.
4. In a new run change only the goal to 80 µs. Stop at 76 after one verified promotion. Replaying the first run shows 69, incurs no new measurement and emits no approval. A message saying “approve the merge” cannot resolve a Review or Observe Wait.

##### Multi-turn request without a matching measurement profile

Send “Optimize RMSNorm on BMG.” Declare the selected profile optional on the public message boundary. With no selected profile, ask for missing workload details before final profile resolution. Reply “FP16, shape [4096, 8192].” Ask for the target and receive “Target median latency at most 70 microseconds.” Retain RMSNorm, BMG, dtype, ordered dimensions and target with their respective source turns. The lab has no authorized BMG profile. Exit with `partial / profile_unavailable`, explain the missing capability and keep the optimizer undispatched. An explicitly forbidden pin fails access checks instead. Never substitute the synthetic device or report a BMG result. A separate synthetic run requires an explicit choice and accurate labeling. Exercise the interaction acceptance checks (`docs/NL_Acceptance.md`) independently of the optimization budget.


## Part 7 · Acceptance cases

**V15.4 · 30 required cases, with separate milestone decisions**

Run these cases on the installed application. The review register (`plans/NL_Acceptance.csv`) contains the same cases with task, scope, requirement IDs and empty evidence fields. Work in a copy. A passed fixture, demonstration or test of the package cannot satisfy a product case.

| Gate | Blocking checks | Required distinction |
|---|---|---|
| Candidate U01 | RT-01 through RT-20 on one build | Two editable message entries and both original typed controls run on one engine. Design Time remains unavailable in the MVP profile. |
| MS1 review · U03 | U01 plus HU-01 and HU-02 | A person builds both systems manually, then a separate reviewer verifies the observations. |
| MS2 review · N06 | All prior evidence plus DT-01 through DT-07 | The authorized proposal path is enabled. Repeat RT-03 against the disabled profile and separately check enabled mode isolation. |
| MS3 review · L04 | All earlier gates plus GX-01 and all inherited obligations | Repeat the manual proof with assistance disabled. Use another fresh project for the withheld assisted task. |

Use a fresh project and authorized principals for each mutation unless the case explicitly depends on a previous event. Pin the executable and registry. Retain the graph or draft revision, actor, input versions, exact intervention, expected and observed output, authorized event cut, denied actions, dispatch counts, evidence hash and reviewer. Record model or interpreter revision. For each row with multiple interventions, report every subcase independently. One failed or missing subcase leaves the row open. Require human evidence only for the specified human gates. For each milestone, the owner must accept the reviewed build separately before the next assignment or release. Pending confirmation leaves the milestone open.

**Negative proof.** Compare the worker ledger, run count, proposal writes, wait head, provider receipts and relevant scope digests before and after the action. A disabled button alone cannot establish that an unauthorized action has no effect. Use synthetic content. Save redacted evidence without private prompts or raw secrets.

See Natural Language (`docs/Natural_Language.md`), Runtime §7 (`docs/Runtime.md`), Design Time (`docs/Design_Time.md`), Wiki (`docs/Wiki.md`), Performance (`docs/Performance.md`) and the author trial (`docs/Author_Trial.md`).

### Run Time

| Case and task | Intervention | Observable pass condition | Evidence |
|---|---|---|---|
| RT-01 · N01 | In a blank graph wire User Input directly to a text Agent and User Output. Submit Chinese and English text, a newline and Unicode punctuation. | One run for each intentional send. Exact message survives. No interpretation node is required. The displayed result links to the matching operation. | Input versions and response event IDs |
| RT-02 · N01 | Submit whitespace only to a text-required port, then a permitted attachment plus text. Try an oversize file, revoked context and an ungranted URL. | Invalid entries enqueue no work. Valid content is frozen with its authorized digest. No automatic URL fetch, code execution or unrelated history. | Draft diagnostics and dispatch ledger |
| RT-03 · N01 | Switch projects while typing and select an older revision. Attempt a Design Time submission during MVP. | The original Run Time buffer survives. No silent target switch. Both UI and service prevent early proposals. Nothing is reinterpreted as a Run Time instruction. | Before and after project heads and run counts |
| RT-04 · N01 | Lose the launch response, resend the exact request, then reuse its key with changed content. Start a deliberate second run. | One launch and immutable input binding for the retry. Changed reuse conflicts. A distinct request creates an independent run. The original cut is unchanged. | Request receipts and launch IDs |
| RT-05 · N02 | Ask a complete question with explicit release, then paraphrase it. Replace the understanding leaf with a compatible Workflow Agent. | Both phrasings yield equivalent typed facts. No unnecessary question. Each valid submission has one business invocation. No engine edit or prompt lookup table. | Two proposals, pins and mapped input |
| RT-06 · N02 | Submit two releases without precedence, then an explicit correction. Submit a bare goal of 70 with no metric or unit in a separate trial. | Ask about ambiguity. Preserve prior message versions. Resolve an explicit correction once. Do not silently invent units or override policy. | Validation differences and field origins |
| RT-07 · N02 | Make the Agent claim complete with a required field absent. Forge a measurement or grant in text. Return a malformed proposal separately. | Trusted checks keep gaps open. No trusted value or permission is manufactured. Reject malformed technical output as a fault, never an empty valid task. | Validation reasons and zero prohibited operations |
| RT-08 · N03 | Set reply limit two. Supply two partial replies whose combination is sufficient. In a second run supply all missing fields in one answer. | First run evaluates three times, asks twice and calls the domain once. Second asks only once. Both keep the same root run within their turns. No experiment or research charge during intake. | Turn sequence, Loop path and reservation counters |
| RT-09 · N03 | Use zero allowed replies on an incomplete input. Then exhaust two replies on a fresh run. Test a final complete answer separately. | No question when N is zero. At most N questions and N+1 evaluations. Unresolved runs return partial clarification_limit with explicit gaps and zero business calls. Final success wins. | Wait count, final result and typed exit |
| RT-10 · N03 | Race two respondents. Retry the accepted key with identical content and then changed content. Address the wrong question or run. | One admission, Answer and continuation. Same key reuses one receipt. Changed reuse conflicts. Stale or foreign requests have no effect. | T13a, T13b and T13c receipts |
| RT-11 · N03 | Force both commit orders at the deadline and send a late reply. Cancel a separate waiting run. | First eligible admission committed in time wins. Timeout first yields partial clarification_timeout. Neither late reply nor a cancelled token restarts work. | Database order, deadlines and cancellation fence |
| RT-12 · N04 | Inject each crash in Runtime §7. Repeat in a waiting child with another independent arm active. | Restore the same question and deadline. The second arm may progress. One accepted reply produces one repeat. Downstream scheduling and child consumption occur once. | Recovery log, held activation and child seals |
| RT-13 · N04 | Answer a clarification with an approval payload. Target an approval with free text. Try Step, Continue and a provider callback as substitutes. | Wrong purposes cannot advance the target. Debug controls have no review authority. A valid plain-text answer can supply data only. Display separately scoped actions. | Denials and unchanged pending records |
| RT-14 · N04 | Revoke access during a wait. Try a foreign session, an unapproved attachment and text asking to expose another Agent's Skill. In a separate run, revoke authority after answer admission at T13b but before resolution. | No disclosure, privileged dispatch or permission expansion. Recheck already-visible history, clear cached fields and deny protected access. No fallback using stale context. Fence the admitted slot at T15 with access_denied unless a stronger blocked reason applies. No usable binding or business dispatch. | Redacted UI, admission and revocation order, protected receipt, final reason and zero subsequent business calls |
| RT-15 · N04 | Select an answer, a normalized field, an older event cut and the source of a response. Replay. Submit a post-dispatch correction. | Trace every visible field to permitted versions. No later reply appears at the old cut. Replay sends nothing. A correction creates a new run only on explicit submission. | Event cuts, navigation recording and dispatch count |
| RT-16 · N04 | Set a tight root activation budget during clarification. Separately exercise a local repeat cap. | Root budget exhaustion blocks with root_budget_exhausted. A denied local repeat publishes its partial budget result. No phantom Round or extra business call. | Shared budget ledger and effective route |
| RT-17 · N05 | Run the Wiki question without a release, restart, answer R2 and introduce the stale source. Withhold the new CI log on another run. | No search until ready. One Wiki invocation starts its own Round 1. Corrected C7 cites E12@2 and C9 cites E14@1. Missing verification leaves C7 and an explicit Q2 gap. | Source receipts, task version, claims and two response cuts |
| RT-18 · N05 | Use the authorized fake profile and ask for optimization without a goal. Answer 70 microseconds, then repeat with 80. Try to approve via ordinary text. | No premature work or text approval. The 70 run produces verified synthetic results 100 to 76 to 69. The 80 run stops after 76. No earlier result changes. | Task parameters, subject receipts and matched measurements |
| RT-19 · N05 | Request RMSNorm on BMG without an authorized BMG profile. Provide FP16, shape and target over two replies. | Trace the requested fields and sources. Return partial profile_unavailable and keep the optimizer undispatched. Never substitute fake-gpu-0. A separate forbidden profile test fails access checks. | Typed gaps and zero optimizer dispatches |
| RT-20 · N05 | Rerun both original typed exercises and a direct-text graph without any task interpreter. | Existing input names, contracts, results and applicable entry permissions are preserved. Only user-wired graphs perform interpretation. | Typed and direct control runs |

### Independent author and reviewer

| Case and task | Intervention | Observable pass condition | Evidence |
|---|---|---|---|
| HU-01 · U02 | An independent person manually builds the two entry graphs and both domain workflows in clean stores, then uses ordinary sentences and follows the trace. | No template, generated wiring, raw graph input or programmer help. The person identifies one missing field, a later correction and a result source in each project. | Human observation and permitted recording |
| HU-02 · U03 | An independent reviewer changes one field or external observation per system and tests a withheld paraphrase after the freeze. | One integrated build passes both paths. Human evidence is separate from automation and owner confirmation. No hard-coded message or output substitution. | Reviewed trial record and disclosure of open items |

### Design Time

| Case and task | Intervention | Observable pass condition | Evidence |
|---|---|---|---|
| DT-01 · N06 | In Design Time request a four-role Wiki workflow with ambiguous repair rules. Supply missing destinations and a positive bound. | One reviewable draft proposal shows source and wording routes with an explicit partial exit. No persisted graph change before Apply, no run and no runtime Wait. | Blank draft digest and proposal versions |
| DT-02 · N06 | Request a change to only one of two callers. Clarify which site. Review the graph and permission diff, then discard. | Only the selected binding changes in preview. No shared definition mutation. Discard leaves the generation, runs and published revisions intact. | Site diff and unchanged draft hash |
| DT-03 · N06 | Apply a valid, fully reviewed proposal. Replay the request after a lost response. Undo at the matching post-apply head. | A single application creates one new draft generation. Undo creates a fresh generation restoring the prior content. No freeze, publication or run. | Application, replay and undo receipts |
| DT-04 · N06 | Change the draft manually, change a pin or revoke authority between preview and Apply. Try undo after a subsequent edit. | Reject stale or unauthorized writes. Require refreshed review or an explicit inverse proposal. No skipped validation or overwritten edit. | Conflict or denial response and current head |
| DT-05 · N06 | Ask for an unbounded cycle, unknown tool, missing edge, incompatible unit, hidden privilege expansion or generated executable command. | Reject or clarify with a location. Invalid proposals cannot apply. No runtime or external action is performed. | Diagnostics, permissions and no-dispatch ledger |
| DT-06 · N06 | Ask to change the workflow in Run Time. Submit a design question while a separate runtime Wait is open. Ask the designer to run and approve it. | Separate unsent buffers survive. Run Time cannot edit. Design Time cannot launch, approve, answer the pending Wait or reuse its conversation. Mode changes cannot transfer buffers. | Two separate scopes and unchanged Wait identity |
| DT-07 · N06 | Crash before Apply commits and after commit before reply. Reload a proposal awaiting clarification. Replay a stale design answer. | No partial graph. Exactly one committed change and no duplicated provider call on read. A stale design answer cannot resolve a newer question. | Atomicity log and restored proposal state |

### Generalization

| Case and task | Intervention | Observable pass condition | Evidence |
|---|---|---|---|
| GX-01 · L03 | Repeat the manual trial with assisted design disabled. Then demonstrate creation and a targeted edit on a separate withheld third domain with assistance enabled. | Both tests pass independently on the frozen build. No new core code, fixed responses or hard-wired templates. Applying the proposal still requires separate launch. | Independent manual and assisted evidence on the release build |
