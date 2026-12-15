# Natural language in Agent Studio

**V15.4 · Normative product contract for V15**  
The owner builds the graph. A person using the graph can supply a goal in ordinary language, answer questions and inspect the result without knowing the graph's internal types. The same workspace will also support proposals for creating or changing a design. Those actions have different targets, permissions and evidence.

## 1. Choose the target explicitly

| Mode selected in the Interaction Panel | User example | Authorized result | Delivery |
|---|---|---|---|
| Run Time | “Does kernel K support Windows, and did CI verify it?” | One run of the selected frozen workflow, including its clarification turns and authorized output | Required for the authoring MVP, tasks N01–N05 |
| Design Time | “Add a second independent reviewer after the Writer.” | A proposed change to one identified editable draft. The user may review, revise, discard or apply it. | Required in G1 task N06 and tested again at G2 |
| Existing typed entry | An API call already binds the validated input versions | Normal typed invocation without conversation | Continues to work at every stage |

**NL-01 · Mode isolation.** Before submission always display mode, project, target name and exact revision or draft generation. Never infer the mode from verbs such as “run”, “change” or “approve”. Selecting Design or Debug changes the canvas view. It does not redirect a message. Maintain separate composer buffers and histories per mode and target. Switching mode cannot submit a buffer, answer a pending question or modify an active run. Revalidate a changed target before accepting anything. Until G1 the Design Time option explains its release stage and cannot submit requests.

**NL-02 · Interaction Panel.** Provide a collapsible **Interact** dock in the existing workspace alongside History. Support multiline text, explicit Send, an authorized attachment picker, visible context chips, progress, questions, replies, final results and links to the selected graph event. A plain Enter inserts a newline. Ctrl+Enter or Cmd+Enter submits the focused composer. Show **Start run** for a new message and **Answer** only for an explicitly selected open question. Display waiting target, remaining turns and deadline. Keep composer drafts on recoverable errors. Separate a runtime approval control from both actions. The user can expand the dock for a long document without navigating to another screen.

Key draft messages by actor, project, mode and frozen revision or draft ID and generation. Also bind replies to the run, Wait ID, question ID and revision, or the selected draft path, proposal version and design question. Display those targets before submission. A late reply, selection change or late network response must never redirect a buffer. Preserve recoverable text in its original scope. Clear inaccessible content upon sign-out or loss of authority. Suppress the submit shortcut during input-method composition. Retry a lost response with the original request identity. A deliberate new submission receives a fresh identity.

## 2. Build the graph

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

## 3. Versioned data contracts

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

### Example of two distinct values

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

## 4. Multi-turn clarification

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

**NL-08 · One engine.** Use schema 4 and the scheduler in [Runtime](Runtime.md). The stencils and human-facing labels introduce no new serialized node kinds. Keep one flat outer workflow and two independently callable children for the structured path.

1. The root binds `request` and any separately validated profile pins. It calls **Prepare task**, a pinned child with its own local Loop and End. The root continues through the Branch, Merge and root End described below. The child's declared returns are `completed` and `partial`. Both publish `ready: Boolean` and `result: IntakeResult`. Accept only completed with true and ready, or partial with false and incomplete. Reject inconsistent output before consuming it.
2. In the child, initialize the IntakeSlot with the tagged literal `uninitialized`. On the first pass the Open task constructs a bound IntakeState from the immutable request and pinned contract with zero replies. On repeat it unwraps the active slot and verifies the same request, contract and selected profile on the carried state. Read the immutable original request as a separate outer input on each pass. Run interpretation, then Validate. A Branch on the validation disposition selects a ready exit, a terminal gap exit or **Ask**. Only Ask reaches the T13 Wait. An answer routes to **Append** then requests repeat at the first operation. Feedback maps the slot to Append.nextState. A timeout exits explicitly.
3. Use one common type for the Loop result. Register a producer on every exit, including a safe fallback from Append on a denied repeat. The host supplies the reason. A planned final unresolved pass takes the explicit limit exit. Unexpected local exhaustion stays partial with `budget_exhausted`. The child End projects the tag and Boolean.
4. Map both child return labels explicitly to the caller's Branch on `ready`. The true case unwraps the checked TaskSpec and binds a typed adapter output to the chosen business child. Recheck grants, mapped values and required inputs before T06. The false case produces an incomplete UserResponse. Never send a placeholder domain input.
5. Map every declared business return explicitly. In the two labs pin a callable revision whose registered End also projects a public `status` agreeing with the sealed child metadata. If the original End does not expose it, create a separate compatible revision without changing the original typed caller. Wire both raw return keys to the same authorized formatter. It binds the declared status and all other required outputs to one UserResponse, preserving partial and its reason. Merge only the chosen ready or incomplete case. One root End projects the authorized User Output. Failed and blocked stops use T15. No successful End may be inferred from a stopped child.

Use the same compiler, scheduler, activation ledger and debugger. The combined lab profile reserves at most 512 root activations across all children, with the inherited counting rule. The original 100-activation compatibility fixture is unchanged. Exercise a smaller global cap separately. Limit exhaustion at the root is a blocked stop. Neither local Loop counter renumbers the other.

### Wiring table for the two native labs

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

## 5. Output, inspection and release

**NL-09 · User Output.** Bind User Output to the public End projection. Show the answer, relevant citations, gaps, execution status and check verdict separately. A delivered business answer must retain its sealed scope and evidence. Preserve explicitly partial replies. A disputed or stale claim cannot reappear through a generated summary. A blocked or failed run displays the permitted diagnostic and last verified facts without manufacturing a normal End.

**NL-10 · Debugger.** Select any message, question, reply, parsed field or response to navigate to the authorized source value and exact execution occurrence. Trace request → proposal → validation → Wait → answer → sealed task → mapped input → child result → response. Compare two interpretation passes. Expose the observable rule, permitted input values and decision reason. Keep hidden model reasoning, private prompts, credentials and unrelated session content out of the transcript. An earlier cut cannot show a later reply. Reopening or replaying a trace cannot send a message, consume a Wait or publish again.

**NL-11 · Design Time.** The same dock targets a draft only when the user explicitly selects Design Time. Follow [the proposal contract](Design_Time.md). Ask design questions in a separate proposal conversation. Require a human-readable diff and a generation-checked Apply. A design proposal cannot satisfy a runtime question or approve an action. A runtime request cannot create a draft patch.

**NL-12 · Acceptance.** Apply the [natural-language acceptance matrix](NL_Acceptance.md) alongside the [author trial](Author_Trial.md). Technical and human evidence remain distinct. The offline guide describes these requirements. Its local expression and handoff exercises cannot close any new application gate.
