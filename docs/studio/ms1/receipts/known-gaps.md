# Agent Studio MS1 candidate: known gaps

What the U01 candidate (attempt 3) does not do, or does only in part. No technical trace row cites a section of
this file: every one of the 228 technical rows is `pass` on this build in `receipts/index.json`. The sections
below are residual observations from review round 2, recorded so that they are not lost. None of them was replaced
by a substitute observation.

## Human gates

U02 (independent author) and U03 (reviewer) are human trials that the owner arranges later. The human rows
NATIVE/AUTHOR, NATIVE/REVIEW, NL/HU-01 and NL/HU-02 are `unverified` with their later fields blank. MS1 stays
PENDING on these trials and the owner's disposition; MS2 has not been authorized (`Decision.md`, Owner decisions
on record).

The operator's steps for the performance trial (recording the project's observations and delivering a merge
notification) are admin API calls, `POST …/projects/{project}/observations` and `POST …/projects/{project}/deliveries`,
as `tools/first_run.py` makes them. Unlike the Wiki trial's `sources --add`, they have no CLI command yet; the owner
may want one before U02.

## Shared engine on the event loop

Studio's own async routes and coroutines do their store work in worker threads
(`test_async_paths_do_no_store_work_on_the_event_loop`). The shared WAW engine's coroutines (`drive`,
`deliver_event`, `tick`, `recover` in `backend/app/workflows`) and the task implementations they run, including
the domain packs' tasks, still read and write the store synchronously on the loop, as they do for WAW's own
Workflows. Moving them would change the WAW engine; it is left for a later milestone.

## Store integrity checks between opens

A store is fully checked (`quick_check`, `foreign_key_check`, probe history) when it is first opened, when its
file identity changes or it shrinks, and at init or reset. Requests after an ordinary commit run only the
constant-time checks (application id, ledger, schema, pins, installation id). Row-level corruption that only a
scan finds is therefore detected at the next open or restart, not on the next request.

## Artifact references in run inputs

A pack reads a sealed artifact only from its own run tree (or the run it was forked from), in the same project,
while the launcher holds `read` (`Artifacts.get`). The engine's validation of an artifact reference carried in a
data value (`release.LocalArtifacts.known`) still looks the id up across the whole store and returns its digest and
size, never its content. A run can therefore learn whether a (random) artifact id exists in another project of the
same store.

## Review round 2, part B

- **Stores created before this build.** The provider descriptors now declare a `capabilities` object. A store
  created earlier keeps its providers' old tag-list declarations: they still run, with no model identifier or
  limits of their own, but re-installing a changed pack there is refused ("installed with another interface") by
  the existing install check. The candidate's three stores were reset on this build; the installed service has no
  Studio store.
- **Model connections.** A Model's connection reference is checked against the references the host authorizes.
  This host authorizes none and the local doubles take none, so only "none" is accepted; the accepted case is
  covered by a test that injects an authorized reference.
- **Model time limit in the isolated test** is measured on the wall clock (there is no run clock outside a run).
  In a run it is measured on the run clock.
- **Policy budget.** A Policy's `budget` now bounds each bound Agent's activations in one run and is enforced at
  dispatch (`policy_budget_exhausted`). The default is 100, so a run launched with a budget above 100 stops such an
  Agent after its 100th activation. No shipped test, fixture or first-run flow comes near that bound.
- **Policy rules** name exact revision ids (the Agent's role is its pinned Role revision). The Tool editor's own
  isolated test applies the rules without a role, so a rule that names a role does not cover it there.
- **Restored navigation** (store, project, open definition, selection, viewport, the folded component column) is
  kept in this browser only, not synced to the account. The in-view store / project picker chooses; creating a
  store or project stays in the sidebar.
