# Build Agent Studio from an empty repository

## Assignment

Deliver a **General-Purpose Visual Programming Environment for Agent Systems**. Give the owner one workspace to create, run, inspect, revise and reuse their own systems. The first usable milestone is a working local product in which a person can hand-build a Wiki evidence Agent and a performance optimization Agent from empty graphs. Use four independent evidence roles, a fresh ranking after each verified optimization and a shared debugger. Keep the application free of workflow names, fixture-dependent scheduling and domain-specific pages.

## Mandatory scope

Read [Traceability](docs/Traceability.md) before scheduling. The [40 tasks](plans/Tasks.csv) retain all earlier task IDs. Each assignment includes its feature criteria, inherited source contracts and individual case IDs in the acceptance groups. A high-level group summary cannot waive a linked case.

- **MS1** includes the seven [component editors](docs/Component_Editors.md), [metering](docs/Usage.md) at dispatch and a safe [historical fork](docs/Historical_Fork.md). Plan 004–006 before applying them. K01 and T01 each require A02 and A03. K02 follows K01. A04 needs both tracks. H01 and N04 follow D03 and converge at B01.
- **MS2 only after acceptance** adds the remaining compatibility and debugger cases at L01, evaluates changes through [Q01–Q03](docs/Evaluation.md), verifies M5 at L02 and completes N06.
- **Every assignment** delivers a copy of TraceEvidence.csv for the exact candidate. For U01 use the MS1 --candidate-only procedure with every technical row and exactly four empty human results. At U03 repeat the check in full mode with all human results. Follow [Evidence Review](docs/Evidence_Review.md). Original templates stay unmodified. U01 cannot become an accepted MVP without the independent author, reviewer and owner.

## Execute one milestone

**Default assignment · MS1 only.** Read the [milestone policy](docs/Milestones.md) and [MS1 plan](milestones/MS1/PLAN.md). Start at S0 in an empty application repository. Deliver U01 with exact launch commands, resettable clean stores and a frozen manifest. At U02 a person builds both workflows in the UI. At U03 an independent reviewer changes the inputs and checks the result. Then submit the evidence to the product owner. Keep each missing human step pending. Stop here.

| Assignment | Required previous decision | Plan and checkpoint |
|---|---|---|
| MS1 · Hands-on MVP | None | [32 tasks](milestones/MS1/Tasks.csv) through U03. Follow the [owner walkthrough](docs/MVP_Walkthrough.md). |
| MS2 · Assisted design and evaluation | MS1 ACCEPT | [Plan](milestones/MS2/PLAN.md) for L01, Q01–Q03, L02 and N06. Repeat MS1 at the final build. |
| MS3 · General product release | MS2 ACCEPT and valid MS1 | [Plan](milestones/MS3/PLAN.md) for L03 and L04. Repeat both earlier gates. |

Do not start a later milestone or combine assignments. For an explicitly assigned later stage verify the preceding owner decision and candidate manifest, then continue from the accepted repository. Skip initial bootstrap. A failed or pending decision keeps later work locked. No task result or automatic check signs for a person.

## Source of authority

1. [Milestones](docs/Milestones.md) governs assignments and approval. [Implementation plan](docs/Implementation.md) and [V15.4 build order](plans/Build_Order.json) specify sequence and scope. [Designer](docs/Designer.md) and [Runtime](docs/Runtime.md) define the application. [Wiki](docs/Wiki.md) and [Performance](docs/Performance.md) each start with a native lab. [Author trial](docs/Author_Trial.md) governs acceptance. Read these contracts before finalizing the architecture.

   **V15.4 language requirements.** Use [Natural Language](docs/Natural_Language.md), [Design Time](docs/Design_Time.md), the [acceptance matrix](docs/NL_Acceptance.md) and the [30-row register](plans/NL_Acceptance.csv). N01–N05 are part of MVP. The owner must be able to manually wire both systems and run each from an ordinary sentence, answer a bounded clarification and trace the final output. Keep the typed controls. Do not count automatic graph creation toward manual authoring. N06 is mandatory in G1 after L02. Design proposals must remain disabled in the MVP profile. G2 retests the manual and assisted paths separately.
2. Retain [the general product contract](reference/docs/Unified_Product.md) and [Greenfield](reference/baseline/V13/Greenfield.md) for setup, repository, APIs, migrations and test procedures. The [contract index](reference/baseline/V13/contracts/Shared.md) and linked specifications define persistent semantics and compatibility. V15.4 changes early delivery order and adds acceptance tests. Full M0–M6 gates stay cumulative. Use [the crosswalk](docs/Legacy_Map.md) for exact inheritance. V15.4 G1 and G2 name delivery slices, distinct from pilot labels.
3. The top-level V15.4 instructions supersede older entry instructions for project priority. Treat `reference/` as a read-only V14 distribution. Do not execute its nested assignment instead of this one. Do not ship the old reader, embed the teaching scheduler in the service or conflate sample JSON with native graph data. The reference files are implementation guidance and regression inputs.
4. [The offline workbench](index.html) and [practice notes](docs/Practice.md) demonstrate interaction. Their successful runs are package evidence. Product work begins with an empty repository. Unresolved semantic conflicts must be recorded with an affected test, then resolved without weakening isolation, data integrity or release controls.

## MS1 implementation order

Use the MS1 subset of the 40-task plan. After the first flat typed execution, implement the User Input Node and the same-screen Interaction Panel. Add the replaceable Task Understanding Agent, validation and durable clarification Wait before the two domain packs. Run both native language exercises on the integrated build at N05, then repeat on the U01 candidate. Never map general messages to preselected flows or grant permissions from text. Match the named deliverables and record evidence. Product checks start unverified.

## First boot · new MS1 repository only

Use a disposable extraction. In a POSIX terminal start at the directory containing this file. The application target must be a new or empty sibling. If resuming an existing application, verify its revision, store and migrations instead of bootstrapping again. Use CPython 3.12 with SQLite 3.37 or later and Node.js 20 or later. No package install is needed for these checks.

```sh
unset STUDIO_DB
python3 -B checks/verify.py --full
python3 -B reference/baseline/V13/bootstrap.py ../agent-app
cd ../agent-app
git init
python3 manage.py doctor
python3 manage.py init
python3 manage.py init
python3 manage.py status
python3 -m unittest discover -s tests -v
python3 manage.py enqueue --key first --value 7
python3 manage.py serve --port 8765
```

Compare the two init responses with status. In a second terminal in the same folder and environment, poll `python3 manage.py read RUN_ID` with the printed enqueue ID until completed. On Windows substitute `py -3.12` for `python3`. Expect 8 and two events. Match the store with `/health` on the server’s printed origin. Run the browser probe with 7 using its own key. Read its distinct ID with the CLI. Stop and restart serve twice, checking both IDs and unchanged events after each restart. Repeat the original CLI command with key first and value 7 to confirm idempotency. Reusing first with 8 must conflict. Run the restart checks in [Greenfield §2](reference/baseline/V13/Greenfield.md). The generated scaffold implements the diagnostic path only.

On Windows, use PowerShell. From the extracted V15.4 root run the following, then follow the same second-terminal procedure using `py -3.12` in place of `python3`.

```powershell
Remove-Item Env:STUDIO_DB -ErrorAction SilentlyContinue
py -3.12 -B checks/verify.py --full
py -3.12 -B reference/baseline/V13/bootstrap.py ../agent-app
Set-Location ../agent-app
git init
py -3.12 manage.py doctor
py -3.12 manage.py init
py -3.12 manage.py init
py -3.12 manage.py status
py -3.12 -m unittest discover -s tests -v
py -3.12 manage.py enqueue --key first --value 7
py -3.12 manage.py serve --port 8765
```

## What to repeat at each gate

At S0 confirm the generated files before running any command that creates a database or bytecode. On later submissions reproduce the **15-file, eight-test M0 reference at store 002** in a fresh disposable directory. Build and test the submitted application separately. Its store reaches **007 in MS1** and **008 thereafter**. Native workflow schema 4 is a document format. Verify the candidate diagnostic path on an isolated store, then launch the product on separate fresh stores for the two manual trials. Keep technical projects and diagnostic fixtures out of both author stores.

Run these commands from an unchanged extraction. Save evidence outside it. The manifest check detects missing, changed and extra files. A different archive and manifest together require an independently trusted digest.

## Delivery discipline

- Build one feature path through the browser, service, store, worker and inspector at a time. Start with a change to a wire that changes the result. A painted diagram without real execution fails.
- Only approved capabilities, types, local data and policies may be seeded for the independent trial. The author supplies the roles, bindings, wiring and feedback. Record actual project creation and edits. Treat provider requests, approval decisions and debugger commands as separate operations.
- Copy the five evidence and decision templates from the active milestone folder to the application report directory. Retain all failed attempts and append new evidence after each fix. Do not modify this handoff. Re-run the affected and preceding gates on every integrated build.
- If an independent human is unavailable, mark U02 and U03 pending. Deliver the tested U01 candidate with a working launch path and blank projects. Continue only independent MS1 checks, then stop for the human trial. Never infer human acceptance from a replay or automated test.
- Deliver a status table with task IDs, commands, build digests, run references, first failures and unverified profiles. Supply one installer or reproducible bootstrap, one designer, two clean authoring briefs and a way to reset an isolated trial store without deleting user work. Leave external writes disabled.
