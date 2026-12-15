# Agent Studio V14 · development assignment

Build one visual programming environment for user-defined Agent systems. Start with a blank project on the designer canvas. A user must be able to build, execute, stop, inspect, modify and run an unfamiliar graph without the development team changing any code. Every action has to work on the user's graph. A catalog of preconstructed examples fails this assignment.

## Authority

1. Read [Unified Product](docs/Unified_Product.md). V14 owns the entry experience, shared identity across edit and debug, cross-module tests and extra acceptance criteria. Its Section 6 is the primary end-to-end test.
2. Read [the existing engineering contract](baseline/V13/START_HERE.md), [setup](baseline/V13/Greenfield.md), [the delivery plan](baseline/V13/Build_Order.json) and [the inherited verification requirements](baseline/START_AGENT.md). The baseline is the complete V13.7 distribution, including V13.0 production contracts. Preserve its schema 4, loaders, API, migrations, state machines, security model and mandatory acceptance criteria. Resolve paths in its build plan relative to `baseline/V13/`. The earlier reader and galleries have no authority over the new product's entry point.
3. Use [the executable prototype](index.html), [the operator walkthrough](README.md) and [the challenge cases](docs/Acceptance.md) to reproduce the interaction. Translate behavior into the product contracts. The local teaching format `graph-lab/1` is not a production interchange format. Never build a second scheduler for the debugger or choose an execution path from a template name. Keep old fixtures in the test suite.

## Reproduce before implementation

Use CPython 3.12, SQLite 3.37 or later and Node.js 20 or later. Work in a disposable extraction. Run these commands at its root.

```sh
python3 -B baseline/checks/verify_handoff.py
node --test tests/*.test.cjs
node runner.cjs examples/eligibility.json
```

The local roster decision is Recruit, with counts 5 and 7. The command line and the browser share [flow.js](app/flow.js). The [host adapter](docs/Host.md) demonstrates how an authorized provider could supply a leaf result. The local adapter runs with Node process privileges. Do not give this prototype production credentials or enterprise data.

To regenerate the offline HTML and four importable projects from source, run `python3 -B build.py` in a working copy. This overwrites `index.html`, `app/examples.js` and the four tracked files in `examples/`. The batch example is constructed by `Model.sample()`. No dependency install is needed for the prototype.

## Create a new application

For a new POSIX checkout with an absent or empty sibling directory named `agent-app`, start at the extracted package root. For an existing checkout, inspect the project and database first. Resume in that repository without reinitializing it. The Greenfield instructions include the Windows procedure.

```sh
unset STUDIO_DB
cd baseline/V13
python3 bootstrap.py ../../../agent-app
cd ../../../agent-app
git init
python3 manage.py doctor
python3 manage.py init
python3 manage.py status
python3 -m unittest discover -s tests -v
python3 manage.py enqueue --key first --value 7
python3 manage.py serve --port 8765
```

Use another terminal in the new application directory to read the returned ID with `python3 manage.py read RUN_ID`. Require output 8 and two events. Restart, read the same record and retry the same key and input without duplicates. Complete all other M0 checks. This probe establishes the initial service boundary only.

## Implement through the same workspace

Follow M0 through M6 in order. Read Section 7 of Unified Product alongside every milestone and retain the earlier gates. Each change must advance an observable workflow that survives the previous changes.

- **First usable path.** Persist a new graph, validate and freeze it, schedule it in the worker and map its data versions back to the same canvas. Change one input binding. Reopen both runs and prove each retains its source graph.
- **Composition.** Convert a selected call, keep the original configured leaf, publish the child, reuse it twice and add bounded control flow. Bind every emitted value to a Data node. Reject recursive references and ambiguous joins before launch.
- **Debugging.** Address events by run, exact call site path, Loop instance, Round, arm, operation, attempt and commit. Stop at just one reused occurrence. Step across its boundary. Inspect results and a previously recorded failure. Recover from a crash without duplicating a transition.
- **Domain acceptance.** Build both evidence review and iterative performance work using ordinary components, adapters and editable graphs. In the former, route a disputed source back to research, invalidate dependent claims and require complete independent review. In the latter, remeasure before choosing the next bottleneck and expose budget exhaustion. No per-domain canvas, run endpoint or debugger.
- **Release.** A tester removes the examples, invents a new workflow and executes both branches. The binaries and provider registry remain frozen. Reproduce the workflow in a clean authorized store. A closeout requires the inherited tests and these cumulative scenarios.

## Source guide

| Component | Source | Responsibility in this prototype |
|---|---|---|
| Draft | [model](app/model.js), [edit](app/edit.js) | Create, insert, convert, extract, bind and make independent copies |
| Runtime | [flow](app/flow.js), [expressions](app/expr.js) | Validate, capture a snapshot, execute, pause, record provenance and evaluate rules |
| Shell | [UI](app/ui.js), [layout](app/style.css), [entry](app/index.html) | Present a single design selection or an event from a frozen run |
| Integration | [runner](runner.cjs), [host instructions](docs/Host.md) | Run the same graph and validate responses to pending requests |
| Evidence | [vertical regression](tests/vertical.test.cjs), [composition tests](tests/composition.test.cjs), [verification record](docs/Verification.md) | Explain local evidence and what remains unverified |

Return the application revision, exact commands, stage status, failed cases, build-matched test evidence and first unresolved blocker. Never promote a local reference test or browser screenshot to a product pass.
