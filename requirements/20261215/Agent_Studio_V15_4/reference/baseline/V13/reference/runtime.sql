-- V11.0 control records. Install after schema.sql on each new store.
-- Projection into the trace is transactional. Existing historical traces alone cannot resume.
PRAGMA foreign_keys=ON;
CREATE TABLE rt_head(
 run_id TEXT PRIMARY KEY REFERENCES run, seq INTEGER NOT NULL CHECK(seq>=0),
 generation INTEGER NOT NULL CHECK(generation>=1),
 status TEXT NOT NULL CHECK(status IN('running','waiting','stopping','completed','partial','failed','blocked','cancelled')),
 reason TEXT, last_verified TEXT, check_verdict TEXT NOT NULL DEFAULT 'pending',
 last_tick INTEGER NOT NULL DEFAULT 0 CHECK(last_tick>=0),
 FOREIGN KEY(run_id,last_verified) REFERENCES value_version,
 CHECK(status NOT IN('completed','partial','failed','blocked','cancelled') OR reason IS NOT NULL)
) STRICT;

-- This durable local work queue doubles as the transactional outbox.
CREATE TABLE work_item(
 run_id TEXT NOT NULL REFERENCES rt_head, work_id TEXT NOT NULL,
 kind TEXT NOT NULL, round_id TEXT, op_id TEXT,
 state TEXT NOT NULL CHECK(state IN('ready','held','leased','retry_wait','waiting','done','fenced')),
 generation INTEGER NOT NULL, epoch INTEGER NOT NULL DEFAULT 0,
 attempt_no INTEGER NOT NULL DEFAULT 0, due INTEGER NOT NULL DEFAULT 0,
 owner TEXT, lease_until INTEGER,
 PRIMARY KEY(run_id,work_id),
 FOREIGN KEY(run_id,round_id) REFERENCES round_instance,
 FOREIGN KEY(run_id,op_id) REFERENCES operation,
 CHECK((state='leased' AND owner IS NOT NULL AND lease_until IS NOT NULL)
    OR (state<>'leased' AND owner IS NULL AND lease_until IS NULL)),
 CHECK(epoch>=0 AND attempt_no>=0)
) STRICT;
CREATE INDEX due_work ON work_item(state,due,run_id);
CREATE INDEX stale_claim ON work_item(state,lease_until,run_id);
CREATE TABLE command_receipt(
 run_id TEXT NOT NULL REFERENCES rt_head, actor TEXT NOT NULL, request_id TEXT NOT NULL,
 request_digest TEXT NOT NULL, committed_seq INTEGER NOT NULL,
 response_json TEXT NOT NULL CHECK(json_valid(response_json)),
 PRIMARY KEY(run_id,actor,request_id)
) STRICT;
CREATE TABLE pause_gate(
 run_id TEXT NOT NULL, token_ref TEXT NOT NULL, work_id TEXT NOT NULL, op_id TEXT NOT NULL,
 rule_revision TEXT NOT NULL, phase TEXT NOT NULL CHECK(phase IN ('before','after_commit')),
 generation INTEGER NOT NULL, created_seq INTEGER NOT NULL, expires_at INTEGER NOT NULL,
 resolution TEXT CHECK(resolution IN('resumed','cancelled','expired')), resolved_seq INTEGER,
 PRIMARY KEY(run_id,token_ref), UNIQUE(run_id,op_id,rule_revision,phase),
 FOREIGN KEY(run_id,work_id) REFERENCES work_item,
 FOREIGN KEY(run_id,op_id) REFERENCES operation,
 CHECK((resolution IS NULL)=(resolved_seq IS NULL))
) STRICT;
CREATE TABLE result_seal(
 run_id TEXT NOT NULL, inv_id TEXT NOT NULL, sealed_seq INTEGER NOT NULL,
 result_kind TEXT NOT NULL CHECK(result_kind IN('completed','partial')),
 manifest_json TEXT NOT NULL CHECK(json_valid(manifest_json)), digest TEXT NOT NULL,
 consumed_seq INTEGER, PRIMARY KEY(run_id,inv_id),
 FOREIGN KEY(run_id,inv_id) REFERENCES invocation,
 CHECK(consumed_seq IS NULL OR consumed_seq>=sealed_seq)
) STRICT;
CREATE TRIGGER seal_immutable BEFORE UPDATE ON result_seal
 WHEN OLD.consumed_seq IS NOT NULL OR NEW.consumed_seq IS NULL OR
 NEW.digest<>OLD.digest OR NEW.manifest_json<>OLD.manifest_json OR
 OLD.run_id<>NEW.run_id OR OLD.inv_id<>NEW.inv_id OR OLD.result_kind<>NEW.result_kind OR OLD.sealed_seq<>NEW.sealed_seq
 BEGIN SELECT RAISE(ABORT,'seal is immutable or consumed'); END;

CREATE TABLE effect_intent(
 run_id TEXT NOT NULL, op_id TEXT NOT NULL, effect_slot TEXT NOT NULL,
 provider TEXT NOT NULL, account TEXT NOT NULL, intent_key TEXT NOT NULL,
 request_digest TEXT NOT NULL, created_seq INTEGER NOT NULL,
 state TEXT NOT NULL CHECK(state IN('prepared','in_flight','confirmed','unknown','void')),
 external_ref TEXT, PRIMARY KEY(run_id,op_id,effect_slot),
 UNIQUE(provider,account,intent_key), FOREIGN KEY(run_id,op_id) REFERENCES operation,
 CHECK((state='confirmed')=(external_ref IS NOT NULL))
) STRICT;
CREATE TABLE inbox(
 commit_order INTEGER PRIMARY KEY, provider TEXT NOT NULL, account TEXT NOT NULL,
 delivery_id TEXT NOT NULL, resource TEXT NOT NULL, event_kind TEXT NOT NULL,
 head_ref TEXT NOT NULL, committed_at INTEGER NOT NULL, payload_digest TEXT NOT NULL,
 UNIQUE(provider,account,delivery_id)
) STRICT;
CREATE INDEX match_inbox ON inbox(provider,account,resource,event_kind,head_ref,committed_at,commit_order);
CREATE TABLE wait_slot(
 run_id TEXT NOT NULL, op_id TEXT NOT NULL, provider TEXT NOT NULL, account TEXT NOT NULL,
 resource TEXT NOT NULL, head_ref TEXT NOT NULL, event_kind TEXT NOT NULL,
 deadline INTEGER NOT NULL, state TEXT NOT NULL CHECK(state IN('open','matched','timeout','cancelled')),
 delivery_order INTEGER REFERENCES inbox(commit_order), resolved_seq INTEGER,
 PRIMARY KEY(run_id,op_id), FOREIGN KEY(run_id,op_id) REFERENCES operation,
 CHECK((state='matched')=(delivery_order IS NOT NULL)),
 CHECK((state='open')=(resolved_seq IS NULL))
) STRICT;

CREATE TRIGGER frozen_head BEFORE UPDATE ON rt_head
 WHEN OLD.status IN('completed','partial','failed','blocked','cancelled')
 BEGIN SELECT RAISE(ABORT,'terminal run'); END;
CREATE TRIGGER wait_deadline_fixed BEFORE UPDATE OF deadline ON wait_slot
 WHEN NEW.deadline<>OLD.deadline BEGIN SELECT RAISE(ABORT,'original deadline required'); END;
CREATE TRIGGER resolved_wait BEFORE UPDATE ON wait_slot
 WHEN OLD.state<>'open' BEGIN SELECT RAISE(ABORT,'wait already resolved'); END;
CREATE TRIGGER frozen_receipt BEFORE UPDATE ON command_receipt
 BEGIN SELECT RAISE(ABORT,'receipt is immutable'); END;


CREATE TRIGGER no_receipt_delete BEFORE DELETE ON command_receipt
 BEGIN SELECT RAISE(ABORT,'immutable receipt'); END;
CREATE TRIGGER no_seal_delete BEFORE DELETE ON result_seal
 BEGIN SELECT RAISE(ABORT,'immutable result seal'); END;
CREATE TRIGGER fixed_wait_match BEFORE UPDATE ON wait_slot WHEN
 (NEW.run_id,NEW.op_id,NEW.provider,NEW.account,NEW.resource,NEW.head_ref,NEW.event_kind)
 <> (OLD.run_id,OLD.op_id,OLD.provider,OLD.account,OLD.resource,OLD.head_ref,OLD.event_kind)
 BEGIN SELECT RAISE(ABORT,'wait scope is immutable'); END;
CREATE TRIGGER fixed_gate BEFORE UPDATE ON pause_gate WHEN OLD.resolution IS NOT NULL
 OR NEW.resolution IS NULL OR NEW.resolved_seq<OLD.created_seq
 OR (OLD.run_id,OLD.token_ref,OLD.work_id,OLD.op_id,OLD.rule_revision,OLD.phase,OLD.generation,OLD.created_seq,OLD.expires_at)
 <> (NEW.run_id,NEW.token_ref,NEW.work_id,NEW.op_id,NEW.rule_revision,NEW.phase,NEW.generation,NEW.created_seq,NEW.expires_at)
 BEGIN SELECT RAISE(ABORT,'invalid gate mutation'); END;
CREATE TRIGGER fixed_intent BEFORE UPDATE ON effect_intent WHEN
 (OLD.run_id,OLD.op_id,OLD.effect_slot,OLD.provider,OLD.account,OLD.intent_key,OLD.request_digest,OLD.created_seq)
 <> (NEW.run_id,NEW.op_id,NEW.effect_slot,NEW.provider,NEW.account,NEW.intent_key,NEW.request_digest,NEW.created_seq)
 OR NOT ((OLD.state='prepared' AND NEW.state IN ('in_flight','void'))
 OR (OLD.state='in_flight' AND NEW.state IN ('confirmed','unknown')))
 BEGIN SELECT RAISE(ABORT,'invalid intent mutation'); END;
CREATE TRIGGER immutable_inbox BEFORE UPDATE ON inbox BEGIN SELECT RAISE(ABORT,'immutable delivery'); END;
CREATE TRIGGER no_inbox_delete BEFORE DELETE ON inbox BEGIN SELECT RAISE(ABORT,'immutable delivery'); END;
CREATE TRIGGER no_gate_delete BEFORE DELETE ON pause_gate BEGIN SELECT RAISE(ABORT,'immutable gate'); END;
CREATE TRIGGER no_intent_delete BEFORE DELETE ON effect_intent BEGIN SELECT RAISE(ABORT,'immutable intent'); END;
CREATE TRIGGER no_wait_delete BEFORE DELETE ON wait_slot BEGIN SELECT RAISE(ABORT,'immutable wait'); END;

-- Each command in this single-run harness owns one freshly advanced sequence.
CREATE UNIQUE INDEX one_response_per_commit ON command_receipt(run_id,committed_seq);
CREATE TRIGGER receipt_at_head BEFORE INSERT ON command_receipt WHEN
 NEW.committed_seq IS NOT (SELECT seq FROM rt_head WHERE run_id=NEW.run_id)
 OR NEW.committed_seq IS NOT (SELECT max(seq) FROM event WHERE run_id=NEW.run_id)
 OR json_extract(NEW.response_json,'$.seq') IS NOT NEW.committed_seq
 OR json_extract(NEW.response_json,'$.status') IS NOT (SELECT status FROM rt_head WHERE run_id=NEW.run_id)
 OR json_extract(NEW.response_json,'$.generation') IS NOT (SELECT generation FROM rt_head WHERE run_id=NEW.run_id)
 OR json_extract(NEW.response_json,'$.cursor.viewRun') IS NOT NEW.run_id
 OR json_extract(NEW.response_json,'$.cursor.ownerRun') IS NOT NEW.run_id
 OR json_extract(NEW.response_json,'$.cursor.asOfCommit') IS NOT NEW.committed_seq
 OR json_extract(NEW.response_json,'$.cursor.eventId') IS NOT
    (SELECT event_id FROM event WHERE run_id=NEW.run_id AND seq=NEW.committed_seq ORDER BY ord DESC LIMIT 1)
 BEGIN SELECT RAISE(ABORT,'receipt outside command'); END;
CREATE TRIGGER seal_at_head BEFORE UPDATE OF consumed_seq ON result_seal WHEN
 NEW.consumed_seq<=OLD.sealed_seq
 OR NEW.consumed_seq IS NOT (SELECT seq FROM rt_head WHERE run_id=OLD.run_id)
 OR NEW.consumed_seq IS NOT (SELECT max(seq)+1 FROM event WHERE run_id=OLD.run_id)
 BEGIN SELECT RAISE(ABORT,'consumption requires a fresh command'); END;
CREATE TRIGGER wait_at_head BEFORE UPDATE ON wait_slot WHEN
 NEW.resolved_seq IS NOT (SELECT seq FROM rt_head WHERE run_id=OLD.run_id)
 OR NEW.resolved_seq IS NOT (SELECT max(seq)+1 FROM event WHERE run_id=OLD.run_id)
 OR (NEW.state='timeout' AND OLD.deadline>(SELECT last_tick FROM rt_head WHERE run_id=OLD.run_id))
 OR (NEW.state IN ('matched','timeout') AND NEW.delivery_order IS NOT (
    SELECT i.commit_order FROM inbox i JOIN rt_head h ON h.run_id=OLD.run_id
    WHERE (i.provider,i.account,i.resource,i.head_ref,i.event_kind)=
          (OLD.provider,OLD.account,OLD.resource,OLD.head_ref,OLD.event_kind)
    AND i.committed_at<=OLD.deadline AND i.committed_at<=h.last_tick
    ORDER BY i.committed_at,i.commit_order LIMIT 1))
 BEGIN SELECT RAISE(ABORT,'wait resolution outside serialized decision'); END;

-- Capture the seed boundary once. Only an unreceipted CAS advance can extend
-- the history, including the final ordinal of the latest committed sequence.
CREATE TABLE seed_cut AS SELECT run_id,max(seq) AS seq FROM event GROUP BY run_id;
CREATE TRIGGER fixed_seed BEFORE UPDATE ON seed_cut BEGIN SELECT RAISE(ABORT,'fixed seed'); END;
CREATE TRIGGER keep_seed BEFORE DELETE ON seed_cut BEGIN SELECT RAISE(ABORT,'fixed seed'); END;
CREATE TRIGGER closed_seed BEFORE INSERT ON seed_cut BEGIN SELECT RAISE(ABORT,'fixed seed'); END;
CREATE VIEW pending_command AS
 SELECT h.run_id,h.seq FROM rt_head h JOIN seed_cut s USING(run_id)
 WHERE h.seq=1+coalesce((SELECT max(committed_seq) FROM command_receipt WHERE run_id=h.run_id),s.seq);
CREATE TRIGGER current_event BEFORE INSERT ON event WHEN
 NEW.seq IS NOT (SELECT seq FROM pending_command WHERE run_id=NEW.run_id)
 BEGIN SELECT RAISE(ABORT,'event outside command'); END;
CREATE TRIGGER current_cause BEFORE INSERT ON cause WHEN NOT EXISTS (
 SELECT 1 FROM pending_command JOIN event USING(run_id,seq) WHERE run_id=NEW.run_id AND event_id=NEW.after_id)
 BEGIN SELECT RAISE(ABORT,'cause outside command'); END;
CREATE TRIGGER current_version BEFORE INSERT ON value_version WHEN
 NEW.published IS NOT (SELECT seq FROM pending_command WHERE run_id=NEW.run_id)
 BEGIN SELECT RAISE(ABORT,'output outside command'); END;
CREATE TRIGGER current_derivation BEFORE INSERT ON derivation WHEN NOT EXISTS (
 SELECT 1 FROM pending_command p JOIN value_version v ON v.run_id=p.run_id AND v.published=p.seq
 WHERE v.run_id=NEW.run_id AND v.producer_op=NEW.producer_op AND v.output_port=NEW.output_port)
 BEGIN SELECT RAISE(ABORT,'derivation outside command'); END;
CREATE TRIGGER current_receipt BEFORE INSERT ON command_receipt WHEN
 NEW.committed_seq IS NOT (SELECT seq FROM pending_command WHERE run_id=NEW.run_id)
 BEGIN SELECT RAISE(ABORT,'receipt outside command'); END;
CREATE TRIGGER current_gate BEFORE UPDATE ON pause_gate WHEN
 NEW.resolved_seq IS NOT (SELECT seq FROM pending_command WHERE run_id=OLD.run_id)
 OR (NEW.resolution='resumed' AND OLD.expires_at<=(SELECT last_tick FROM rt_head WHERE run_id=OLD.run_id))
 OR (NEW.resolution='expired' AND OLD.expires_at>(SELECT last_tick FROM rt_head WHERE run_id=OLD.run_id))
 BEGIN SELECT RAISE(ABORT,'invalid pause resolution'); END;
CREATE TRIGGER current_operation BEFORE INSERT ON operation WHEN
 NEW.bound IS NOT (SELECT seq FROM pending_command WHERE run_id=NEW.run_id)
 BEGIN SELECT RAISE(ABORT,'operation outside command'); END;
CREATE TRIGGER current_input_edge BEFORE INSERT ON input_edge WHEN
 NEW.bound IS NOT (SELECT seq FROM pending_command WHERE run_id=NEW.run_id)
 BEGIN SELECT RAISE(ABORT,'input_edge outside command'); END;
CREATE TRIGGER current_round_close BEFORE INSERT ON round_close WHEN
 NEW.closed IS NOT (SELECT seq FROM pending_command WHERE run_id=NEW.run_id)
 BEGIN SELECT RAISE(ABORT,'round_close outside command'); END;
CREATE TRIGGER current_attempt BEFORE INSERT ON attempt WHEN
 NEW.started IS NOT (SELECT seq FROM pending_command WHERE run_id=NEW.run_id)
 BEGIN SELECT RAISE(ABORT,'attempt outside command'); END;
CREATE TRIGGER current_invocation BEFORE INSERT ON invocation WHEN
 NEW.entered IS NOT (SELECT seq FROM pending_command WHERE run_id=NEW.run_id)
 BEGIN SELECT RAISE(ABORT,'invocation outside command'); END;
CREATE TRIGGER current_loop_instance BEFORE INSERT ON loop_instance WHEN
 NEW.entered IS NOT (SELECT seq FROM pending_command WHERE run_id=NEW.run_id)
 BEGIN SELECT RAISE(ABORT,'loop_instance outside command'); END;
CREATE TRIGGER current_round_instance BEFORE INSERT ON round_instance WHEN
 NEW.entered IS NOT (SELECT seq FROM pending_command WHERE run_id=NEW.run_id)
 BEGIN SELECT RAISE(ABORT,'round_instance outside command'); END;
CREATE TRIGGER current_result_seal BEFORE INSERT ON result_seal WHEN
 NEW.sealed_seq IS NOT (SELECT seq FROM pending_command WHERE run_id=NEW.run_id)
 BEGIN SELECT RAISE(ABORT,'result_seal outside command'); END;

-- Small trusted fixture policy. A bounded grant is always history-only.
CREATE TABLE fixture_access(
 run_id TEXT NOT NULL REFERENCES rt_head, actor TEXT NOT NULL CHECK(actor IN('host','debugger')),
 can_read INTEGER NOT NULL CHECK(can_read IN (0,1)),
 can_control INTEGER NOT NULL CHECK(can_control IN (0,1)),
 through_seq INTEGER CHECK(through_seq>=0),
 PRIMARY KEY(run_id,actor)
) STRICT;

-- A registration must be born in the same command as its owning transition.
CREATE TRIGGER open_gate BEFORE INSERT ON pause_gate WHEN NEW.resolution IS NOT NULL OR NOT EXISTS (
 SELECT 1 FROM pending_command p JOIN rt_head h USING(run_id,seq) JOIN work_item w USING(run_id,generation)
 WHERE p.run_id=NEW.run_id AND p.seq=NEW.created_seq AND w.work_id=NEW.work_id
 AND w.op_id=NEW.op_id AND w.generation=NEW.generation AND w.state='held'
 AND NEW.expires_at=h.last_tick+300)
 BEGIN SELECT RAISE(ABORT,'pause requires a held command'); END;
CREATE TRIGGER register_wait BEFORE INSERT ON wait_slot WHEN NEW.state<>'open' OR NOT EXISTS (
 SELECT 1 FROM pending_command p JOIN work_item w USING(run_id)
 WHERE p.run_id=NEW.run_id AND w.op_id=NEW.op_id AND w.kind='wait' AND w.state='ready')
 BEGIN SELECT RAISE(ABORT,'wait requires a ready command'); END;
CREATE TRIGGER prepare_intent BEFORE INSERT ON effect_intent WHEN NEW.state<>'prepared' OR NOT EXISTS (
 SELECT 1 FROM pending_command p JOIN work_item w USING(run_id)
 WHERE p.run_id=NEW.run_id AND p.seq=NEW.created_seq AND w.op_id=NEW.op_id AND w.kind='effect' AND w.state='ready')
 BEGIN SELECT RAISE(ABORT,'intent requires a ready command'); END;
CREATE TRIGGER change_intent BEFORE UPDATE ON effect_intent WHEN NOT EXISTS (
 SELECT 1 FROM pending_command WHERE run_id=OLD.run_id)
 BEGIN SELECT RAISE(ABORT,'intent outside command'); END;
CREATE TRIGGER keep_work BEFORE DELETE ON work_item
 BEGIN SELECT RAISE(ABORT,'work retained for recovery'); END;
CREATE TRIGGER monotonic_clock BEFORE UPDATE OF last_tick ON rt_head
 WHEN NEW.last_tick<OLD.last_tick OR NEW.last_tick<coalesce((SELECT max(committed_at) FROM inbox),0)
 BEGIN SELECT RAISE(ABORT,'clock regression'); END;
CREATE TRIGGER fixed_lease_owner BEFORE UPDATE OF owner ON work_item
 WHEN OLD.state='leased' AND NEW.state='leased' AND OLD.owner IS NOT NEW.owner
 BEGIN SELECT RAISE(ABORT,'lease owner is fixed until release'); END;
