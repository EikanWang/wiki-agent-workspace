# Visual Programming Environment for Agent Systems

**Product requirements · V7**

An engineer should be able to assemble an Agent system on a canvas, run it, inspect what each Agent actually received and change one component without disturbing other workflows.

A definition describes a reusable component. A binding selects its version and data at one site. An instance records the exact invocation.

### What each user needs to accomplish

| User | Action | Observable result |
|---|---|---|
| Workflow author | Connect Agents, data and controls, then save the graph. | Another author can import it and reproduce its routes. |
| Component owner | Revise a Skill or data type and inspect its callers. | Only explicitly selected callers adopt the change. |
| Reviewer | Trace a claim or optimization back to its inputs. | The exact evidence, version, decision and unresolved issues are visible. |

### The first product demonstration

Add an L2 hit-rate counter to an existing profile. Show that the Analyst still receives its original input. Then connect the new counter to one call site and compare the two runs. A single example now tests data evolution, reuse, permissions and replay.

**Scope of this release**

Build one visual environment with one execution engine. Start with local storage and synthetic examples so the team can verify the design without a GPU or external credentials.

## One canvas, three views

The combined view shows computation, data and control together. Data and Control views let authors focus on one set of connections in the same graph.

```mermaid
flowchart TD
    M[Measure] --> D{"At goal?"}
    M -.-> V["76 µs"]
    V -.-> D
    G["Goal 70 µs"] -.-> D
    D --> B[Branch]
    D -.-> R[False]
    R -.-> B
    B -->|Repeat| M
    B -->|Exit| E[End]
```

Solid arrows show control routes. Dashed arrows show data bindings.

In the synthetic example, Measure emits 76 µs. Decision compares it to 70 µs and emits false. Branch takes the repeat route and carries 76 µs into the next iteration.

### What an author can change

| Surface | Author action | Execution rule |
|---|---|---|
| Computation | Use a Skill or open a child workflow inside an Agent. | The caller uses named inputs, outputs and return paths. |
| Data | Connect multiple inputs and outputs. Reuse one value at several sites. | Each output has a data node. A reader receives only its authorized selection. |
| Control | Use Decision and Branch, or split work with Fork and Join. | A branch selects one case. A join waits for the required arms. |
| Loop | Choose the repeat destination, carried values and limit. | The next iteration receives only the declared feedback. |

**When a node can run**

The node needs an active control path and all required inputs. A value arriving on an inactive branch cannot trigger execution.

## A new field should be a local change

Authors can edit the shape of a record, add measurements and choose what each consumer receives. These actions have different effects on the saved project.

### A profile grows while the Analyst keeps two input ports

| Profile field | Sample value | Binding A | Binding B |
|---|---|---|---|
| Measured latency | 76 µs | Included | Included |
| Bandwidth | 315 GB/s | Included | Included |
| Occupancy | 68% | Omitted | Omitted |
| L2 hit rate | 87% added later | Omitted | Included |
| Trace attachment | Private artifact | Restricted | Restricted |

The two inputs are the selected profile and the 70 µs goal. Adding a counter row changes the data version. Adding a field to the record changes the type version. Selecting another counter for one call changes that caller’s revision.

### Choose an editor that matches the value

| Value | Editing surface | Example |
|---|---|---|
| Scalar or record | Unit-aware control or field tree | Goal, shape, data type |
| Collection or map | Table with stable keys and filters | Hardware counters |
| Document | Text, Markdown or code editor | Root cause analysis |
| Artifact | Versioned reference and preview | Trace, image or PDF |

**A correction has a history**

Keep measured results and approved evidence as snapshots. An editable copy gets a new identity. A simulated value cannot authorize a live result.

## An Agent can contain a workflow

The author can collapse a workflow into one reusable Agent, inspect its public ports, then open its internal graph. Each call has private state and local limits within a shared run budget.

The parent checks the verified goal. A Round Agent retries rejected candidates. A Candidate Agent contains an Analyst and an Implementer.

### Two parent rounds, three local attempts

| Parent | Attempt | Observed | What the parent sees |
|---|---|---|---|
| Round 1 | 1 | 99 µs | Rejected locally. The parent continues waiting. |
| Round 1 | 2 | 76 µs | Accepted. The next parent round starts at 76 µs. |
| Round 2 | 1 | 69 µs | Accepted. The 70 µs goal is satisfied. |

This synthetic fixture requires a 3% reduction for each accepted change. The first attempt saves only 1%. Across the two accepted rounds, latency falls from 100 to 69 µs, a 31% reduction.

**Failure stays visible**

If the inner attempts both fail, the child returns a partial result with the verified 100 µs baseline. The parent records that outcome without promoting a failed candidate.

## A reviewer can follow every claim

The Wiki workflow answers a release question. Does kernel K support Windows in R2, and did Windows CI verify it? A corrected source changes what the author can safely publish.

### The original summary supported both claims

| Claim | Original citation | After the correction |
|---|---|---|
| C7 · Support | Release summary v1 | Use the corrected release summary v2 to confirm support. |
| C9 · CI result | Release summary v1 | Use the R2 CI log. The old summary referred to an R1 test. |

When the summary changes, reopen both claims. If the R2 CI log is missing, publish C7 only after review and explicitly mark CI verification unresolved.

### Who is responsible for what?

| Role | Observable responsibility |
|---|---|
| Researcher | Find source revisions, quotations and coverage gaps. |
| Source Reviewer | Independently read each source and search for contradictory evidence. The host records the actual access. |
| Writer | Use approved excerpts and scope. Cite exact revisions. |
| Final Reviewer | Check each claim and all critical questions. Return source defects to research and overreach to writing. |
| Runtime | Enforce role access, invalidate dependent claims and seal only the current verified subset. |

**What crosses a role boundary**

The Writer receives permitted evidence and structured issues. Private reviewer instructions, search history and credentials remain confined to the authorized role.

## How the team can review progress

Use the same product demonstration for architecture review and engineering acceptance. Ask the engineer to show the actual version, input and route at each step.

### Four demonstrations for a release review

| Demonstration | Evidence the reviewer should see |
|---|---|
| 1   Evolve a profile | DAT-01, DAT-02, OBS-02. Add a counter, check the original input, change the mapping and compare both runs. |
| 2   Reuse a component | LIB-01, AGT-04. Update one caller, reopen the project and verify the other caller still loads its pinned version. |
| 3   Run a nested loop | CMP-02, CMP-07. Inspect a failed attempt in a successful round. Restart after a child returns and verify one continuation. |
| 4   Verify a decision | WIKI-02, PERF-01. Trace a corrected answer and a promoted baseline back to source revisions and verified measurements. |

### Where the implementation details live

| Question | Engineering owner |
|---|---|
| What can authors reuse? | 01 Component library · 02 Models and tools |
| What can they edit? | 03 Skill Editor · 04 Data Editor |
| How do components connect? | 05 Agent Editor · 06 Workflow canvas |
| How do we verify a run? | 07 Runtime · 08 Run inspection |

**How to read the engineering package**

Start with START_HERE.md. Shared contracts define cross-module rules. Use the case IDs above to find tests in acceptance/Cases.csv. Report synthetic, live and unverified checks separately.
