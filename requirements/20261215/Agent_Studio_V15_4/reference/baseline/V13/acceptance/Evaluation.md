# Incremental verification matrix

Use independent provider stubs and an audited scheduler. Verify product UI, exported records and stored evidence. P3 rows specify future pilot conditions only.

| ID | Scenario | Pass criteria |
|---|---|---|
| USG-01 | P0a. Provider exposes no usage or internal calls. | Null tokens and unknown internal request count. Host calls, duration and output remain available. |
| USG-02 | P0a. Six of ten eligible calls report 8,000 in total. | Show 6/10, subtotal 8,000 and unknown full total. No extrapolation. |
| USG-03 | P0a. Matched tokenizer sees only user text and reply. | Visible estimate with revision and omissions. Unknown provider total. No raw content retained for counting. |
| USG-04 | P0a. Receive cumulative 10, 25, final 30 twice. | Report 30 once. No cumulative addition. |
| USG-05 | P0a. Failed attempt without usage followed by successful retry. | Two attempts, one known, missing charge unresolved. No zero substitution. |
| USG-06 | P0a. Explicit zero, missing, cached subset and reasoning subset. | Zero remains known. No overlapping addition or conversion of missing to zero. |
| USG-07 | P0b. Replay five rounds and rerun two. | Fresh spend includes only two executed rounds. Inherited amounts displayed separately. |
| USG-08 | P1. Receive delayed account-level invoice. | Account scope preserved. No invented per-agent allocation. Prior snapshot unchanged. |
| USG-09 | P1. Request unsupported strict token ceiling. | Reject that launch before dispatch. Offer enforceable time or attempt bounds for explicit selection. |
| USG-10 | P1. Compare complete and partial token coverage. | No cost winner on tokens. Comparable correctness and time visible. |
| AST-01 | P0c. Reject 99 against 100 under a 3 percent rule. | Rejection valid. Deliberate promotion fails with exact input references. |
| AST-02 | P0c. Remove required evidence then restrict access. | Distinguish missing from restricted where authorized. No hidden evidence disclosure or green verdict. |
| AST-03 | P0c. Repeat rejected hypothesis with same context then change baseline. | Warn on first recurrence only. Route unchanged. |
| AST-04 | P0c. Evaluate a skipped optional branch and incompatible units. | Skipped recorded. Invalid units rejected before check activation. |
| REG-01 | P0c. Capture a historical failure as a case. | Immutable sanitized fixture and independent expected result. Secret material excluded. |
| REG-02 | P0c. Change the tested Skill. | New Skill actually runs. Recorded answers cannot satisfy fresh behavior test. |
| REG-03 | P0c. Attempt to bless a failing output automatically. | Baseline unchanged. Require reviewed revision. |
| REG-04 | P1. Inject a deterministic policy violation and a noisy latency change. | Block policy failure. Advisory result for uncalibrated latency. |
| REG-05 | P1. Missing GPU or mismatched driver. | Insufficient evidence on affected measurements. Preserve deterministic outcomes. |
| EXP-01 | P1. Fork two arms from a single round boundary. | Equal state digest, distinct runs, recorded execution order and pinned changes. |
| EXP-02 | P1. Baseline 100 and candidate 90, second pair incomplete. | First pair improvement 10 percent. One of two complete. No winner for a two-pair minimum. |
| EXP-03 | P1. Concurrent variants exhaust the last reserved job. | At most one admission. Pending costs retained. No overrun. |
| EXP-04 | P1. Change both model and Skill. | List both changes. No single-factor attribution. |
| EXP-05 | P1. Compare a conditional suffix trial with a full-policy trial. | Separate scopes and summaries. No pooling. |
| DIF-01 | P1. Equal 69 with goals 70 and 68 at the limit. | Identify changed operand, requested repeat and effective budget exit. |
| DIF-02 | P1. Branch exits early and two independent arms diverge. | Missing path explicit. Preserve concurrent differences. No fabricated ordering. |
| DIF-03 | P2. Trace a changed output across an unknown external read. | Show gap and avoid causal claim. |
| CST-01 | P2. Two overlapping ten-second jobs nested under a parent. | Ten wall seconds for full overlap, twenty device-seconds on separate devices. Parent not added. |
| CST-02 | P2. Missing spans or incompatible price scope. | No invented critical path or bill. Known observations retained. |
| LAB-01 | P3. Reviewer receives incomplete redacted evidence. | Abstention or qualified hypothesis with authorized citations. No mutation. |
| LAB-02 | P3. Potential reuse includes an unknown dependency. | Shadow evaluation declines reuse. Fresh execution preserved. |
| LAB-03 | P3. A live pause expires before approval. | No external action. Recheck authority before any continuation. |
