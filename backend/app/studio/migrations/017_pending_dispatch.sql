-- A provider call can outlive a cancelled run. Remove its reservation only with the final ledger write.
CREATE TABLE pending_dispatch(call_id TEXT PRIMARY KEY, run_id TEXT NOT NULL) STRICT;
CREATE INDEX pending_dispatch_run ON pending_dispatch(run_id);
