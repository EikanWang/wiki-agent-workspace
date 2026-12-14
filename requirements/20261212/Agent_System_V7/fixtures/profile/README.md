# First product demonstration · Add one counter

**Question.** Can a profile grow without changing what an Agent sees? Use these synthetic values to test the full editor, saved bindings and actual assembled inputs. The Analyst has two input ports in every run.

## Setup

- Register the supplied `profile-analyst/SKILL.md` package as `profile.analyst@1` in the isolated fixture host. Compute its package identity using the host loader. Both sample releases pin the same reviewed package and scripted adapter. There are no external tools.
- `registry-1.json` and `registry-2.json` are fixture metadata for the host's registered contracts. Translate them into the repository's actual registry format and verify exact digests. Their difference is the explicit projection for `analyze.profile`. Include the release IDs and map in the comparison. Scope the change to the sample project.
- Load the two schema 4 projects using their given identities. A is the starting point. B is the expected saved revision after the author adopts the changed map. Keep the graph format closed. In the UI demonstration create B by editing A and compare it with the supplied B.
- The trace reference is private synthetic metadata. The fixture resolver returns the UTF-8 bytes `test-trace-7` only for the authorized reviewer. Compute its digest on registration. The Analyst may read neither its metadata nor its bytes. Only the trusted projection task can access the full sample in the execution path.

## Handler contract

`profile.project` validates the full record. Copy the latency and only the declared item fields for the pinned counter IDs, in selection order. Reject duplicate IDs, unknown units, missing selected IDs, nonfinite values or data outside the permitted schema before model dispatch. Unknown top-level fields require a new producer contract. Additional rows of the declared Counter type are valid. The sample treats a percentage outside 0–100 or negative bandwidth as invalid.

`profile.analyze` invokes the actual bound leaf with the visible data object and goal. Script only the model response. Return `analysis.gapUs` equal to latency minus goal and `analysis.usedIds` in the order actually received. Capture the assembled data portion at the adapter boundary, excluding protected instructions. The End handler `profile.finish` returns that analysis with status `completed`. The comparison of actual versus expected remains outside the agent's context.

| Project | Run input | Expected observation |
|---|---|---|
| A | [Initial](input-initial.json) | [Expected A](expected-A.json). Bandwidth is visible. Occupancy is absent. |
| A | [Expanded](input-expanded.json) | Same Agent input as A despite the additional L2 row. A new data version exists. |
| B | [Expanded](input-expanded.json) | [Expected B](expected-B.json). The Agent receives bandwidth and L2. |
| B | [Reordered](input-reordered.json) | Same Agent input as B. Selection uses ID and mapping order. |
| B | Initial | Required L2 is missing. Identify the missing key and perform zero model calls. |

Repeat A after saving B. Inspect its original pin and projection. Record the first changed binding in B and the unchanged observer permissions. Run the negative access, draft and history cases in [the Data Editor requirements](../../modules/04-Data.md).
