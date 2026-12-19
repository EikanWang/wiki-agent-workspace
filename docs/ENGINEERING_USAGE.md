# Engineering usage and the per-issue budget

Engineering counts what an issue's work used across all of its Studio missions and every attempt in them,
including failed verifications. The queue checks the repository's `token_limit` before each new attempt. It
leaves the optional dollar gate disabled. The code is in `backend/app/engineering_usage.py`. It only reads durable Studio records and
makes no external calls. See `docs/ENGINEERING.md` for the product design and
[Agent Studio](AGENT_STUDIO.md) for runs and their usage ledger.

## Upgrade and recovery

For **each existing store**, open **Studio Settings → Update**, even if migration 017 is already installed.
Older stores can apply 017 and 018 in one update. New stores apply both at initialization. Migration 018
adds nullable invocation, operation, provider, usage scope, attempt and call number to `pending_dispatch`.
Existing pending and interrupted rows survive with those fields unknown. The main application database
does not change.

Recovery assumes one Studio server process per store on Linux. At restart, a worker still preparing a
call loses permission to start it. If the provider has already been entered, the entire root run waits
for that worker to finish recording usage. Other runs can recover independently. A late reply cannot
complete an operation whose awaiting task was cancelled: the checkpoint can run again and both calls
are charged. Inspect any side effects before repeating work. There is no exactly-once guarantee.

For an old reservation without worker identity or from another network namespace, Studio cannot tell
whether the provider stopped. The owner sees `recoveryHold` on the active run and a message on Engineering
inspection. Check the old worker or container and confirm it has stopped. **Cancel the mission on its
board**, or **Cancel** a standalone Studio run, then inspect outputs and start fresh if needed. Cancellation
ends the workflow; it cannot terminate an unidentified provider or establish its usage. Clearing the token
limit alone does not release a held run. The reservation remains until a final report arrives. On terminal
runs this uncertainty appears in `detail.reasons` without implying work is still in flight.

## `await usage(app, project_id, mission_ids, *, store=None)`

This function reads one snapshot of the Studio store. By default it reads the configured store
(`[studio] store`). The queue calls it once per store and project of an issue's missions, each in the store its
attempt was launched in (older history entries without a store: the configured one), and adds the results up. It
returns:

| Key | Meaning |
| --- | --- |
| `tokens` | The known input and output tokens. The figure is exact only when `detail.tokensComplete` is true; otherwise it is a lower bound. It is `null` when no token count is known. |
| `cost_usd` | The dollar amount, or `null` when unknown. |
| `complete` | True only when every token and every dollar is metered. |
| `detail` | `tokensComplete`, `costComplete`, `inputTokens`, `outputTokens`, `runs`, `attempts`, `metered`, `opaque` (attempt IDs), `unreported` (attempts with missing metrics), `inFlight` (run IDs), `missingMissions`, `reasons` (readable explanations), and `missions` (per mission: `tokens`, `cost_usd`, `complete`, `runs` and `attempts`). |

What is counted:

* **Runs.** A mission's runs are its `force_dispatch` reservations and every run on its board: the manager
  and every task attempt, including superseded and failed attempts. Every fork (`branch_origin`) of any of
  those runs or their nested invocations is also counted, transitively. A nested workflow call records its
  provider attempts under its root run, so child runs are included.
* **Tokens.** An attempt (`dispatch_record`) is metered when its provider reports request usage and it has
  a known `input_tokens` and `output_tokens` value. A reported zero counts as known. Studio's own rule picks
  the value: the last final report, otherwise the largest cumulative report, otherwise the sum of the
  deltas. Cached and reasoning tokens are subsets, so they are not added again. Visible-text estimates
  never count.
* **Unknown, never zero.** The following make the count incomplete:
  * an attempt of a `usageScope: host` provider, which is one opaque CLI invocation;
  * an attempt with a missing or `absent` report, such as an attempt of the host CLI provider;
  * a running engine or an outstanding provider call, even after cancellation. Studio migration 017 adds
    `pending_dispatch(call_id, run_id)` for each invocation and its root run. A reservation is removed in
    the same transaction that records usage. Cancellation before reservation prevents the call. If reservation
    wins first, even a cancelled run remains in flight until finalization. An audit or usage extraction failure
    records the provider attempt with unknown usage. Each worker holds a Linux abstract Unix socket until it
    finishes, even if the application restarts. Before resuming engines, Studio checks whether the address
    can be bound again in the same network namespace. Only then does it mark the reservation interrupted.
    Studio and Engineering count that marker once with unknown usage, retaining the operation and call
    number when known. A missing origin uses `interrupted:<call ID>` and is omitted from restricted reads;
    a hidden child's calls stay hidden. An opaque or unknown scope leaves provider request counts unknown. A late
    final report replaces the marker atomically. The final dispatch ledger remains immutable. Legacy reservations
    without a worker identity and reservations outside the current namespace stay pending when ownership cannot
    be established;
  * a mission ID that is not in the project;
  * a Studio store that cannot be opened.
* **Dollars.** No Studio record stores a dollar amount, and no prices are assumed. `cost_usd` is therefore
  `0.0` only when nothing has been dispatched and nothing is running. Otherwise it is `null`.

An empty `mission_ids` list returns `{tokens: 0, cost_usd: 0.0, complete: true}`.

## `budget_block(usage, token_limit, usd_limit) -> str`

This is a pure function. It returns the reason to start no new attempt, or `''` if an attempt may start. A
limit of `0` disables that limit. A negative or non-numeric limit blocks with an "invalid limits" reason.

1. **Exhausted.** The block applies when `tokens >= token_limit` or `cost_usd >= usd_limit`. A known
   lower bound is enough to block.
2. **Unavailable.** The block also applies when an enabled limit cannot be checked: its figure is unknown,
   or `detail.tokensComplete` or `detail.costComplete` is false. If `detail` is absent, `complete` is used
   instead. The reason quotes `detail.reasons`.

A dollar limit therefore blocks every further attempt after the first dispatch until a provider records
dollar amounts. In-progress attempts continue; the gate applies only to new attempts. Raising or clearing a
limit is an explicit owner decision. Raising a limit can resolve exhaustion when usage is known. An interrupted
call leaves the issue's total incomplete unless a final record replaces it. Review the mission and clear the repository token limit
(`0`) to authorize another attempt with unknown usage. This disables the gate for **all** issues in that
repository until you set a limit again.
