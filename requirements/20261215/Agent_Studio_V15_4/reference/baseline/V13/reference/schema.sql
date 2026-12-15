-- Nested Loop and Round | local trace read model, SQLite 3.37+
-- One database per authorized project in this example. No secrets or live effects.
PRAGMA foreign_keys=ON;

CREATE TABLE run (
 run_id TEXT PRIMARY KEY, plan_ref TEXT NOT NULL, mode TEXT NOT NULL,
 parent_run TEXT REFERENCES run, parent_cut INTEGER, snapshot_ref TEXT,
 CHECK ((parent_run IS NULL AND parent_cut IS NULL AND snapshot_ref IS NULL)
     OR (parent_run IS NOT NULL AND parent_cut IS NOT NULL AND snapshot_ref IS NOT NULL
         AND parent_run<>run_id AND parent_cut>=0))
) STRICT;

CREATE TABLE invocation (
 run_id TEXT NOT NULL REFERENCES run, inv_id TEXT NOT NULL, workflow_ref TEXT NOT NULL,
 caller_op TEXT, entered INTEGER NOT NULL CHECK(entered>0),
 PRIMARY KEY(run_id,inv_id), UNIQUE(run_id,caller_op),
 FOREIGN KEY(run_id,caller_op) REFERENCES operation(run_id,op_id)
) STRICT;
CREATE UNIQUE INDEX one_root ON invocation(run_id) WHERE caller_op IS NULL;

-- parent_round is the closest enclosing active round, even across a call.
-- branch_ref identifies the full fork activation ancestry plus arm keys.
CREATE TABLE loop_instance (
 run_id TEXT NOT NULL, loop_id TEXT NOT NULL, inv_id TEXT NOT NULL, loop_def TEXT NOT NULL,
 parent_round TEXT, branch_ref TEXT NOT NULL, entry_key TEXT NOT NULL,
 max_rounds INTEGER NOT NULL CHECK(max_rounds>=1), entered INTEGER NOT NULL,
 PRIMARY KEY(run_id,loop_id), UNIQUE(run_id,inv_id,loop_def,entry_key),
 UNIQUE(run_id,loop_id,inv_id),
 FOREIGN KEY(run_id,inv_id) REFERENCES invocation,
 FOREIGN KEY(run_id,parent_round) REFERENCES round_instance(run_id,round_id)
) STRICT;
CREATE INDEX children ON loop_instance(run_id,parent_round,entered);

CREATE TABLE round_instance (
 run_id TEXT NOT NULL, round_id TEXT NOT NULL, loop_id TEXT NOT NULL, inv_id TEXT NOT NULL,
 local_no INTEGER NOT NULL CHECK(local_no>=1), entered INTEGER NOT NULL,
 PRIMARY KEY(run_id,round_id), UNIQUE(run_id,loop_id,local_no),
 UNIQUE(run_id,round_id,inv_id),
 FOREIGN KEY(run_id,loop_id,inv_id) REFERENCES loop_instance(run_id,loop_id,inv_id)
) STRICT;
CREATE TRIGGER round_order BEFORE INSERT ON round_instance BEGIN
 SELECT CASE WHEN NEW.local_no > (SELECT max_rounds FROM loop_instance WHERE
   run_id=NEW.run_id AND loop_id=NEW.loop_id) THEN RAISE(ABORT,'round limit') END;
 SELECT CASE WHEN NEW.local_no>1 AND NOT EXISTS(
   SELECT 1 FROM round_instance r JOIN round_close c USING(run_id,round_id)
    WHERE r.run_id=NEW.run_id AND r.loop_id=NEW.loop_id AND r.local_no=NEW.local_no-1
      AND c.effective='repeat' AND c.closed=NEW.entered)
    THEN RAISE(ABORT,'need prior committed repeat in this commit') END;
END;
CREATE TABLE round_close (
 run_id TEXT NOT NULL, round_id TEXT NOT NULL, closed INTEGER NOT NULL,
 requested TEXT NOT NULL, effective TEXT NOT NULL, reason TEXT NOT NULL,
 remaining INTEGER NOT NULL CHECK(remaining>=0),
 PRIMARY KEY(run_id,round_id), FOREIGN KEY(run_id,round_id) REFERENCES round_instance
) STRICT;
CREATE TRIGGER check_close BEFORE INSERT ON round_close BEGIN
 SELECT CASE WHEN EXISTS(
 SELECT 1 FROM round_instance r JOIN loop_instance l USING(run_id,loop_id)
 WHERE r.run_id=NEW.run_id AND r.round_id=NEW.round_id AND
 (NEW.closed<r.entered OR (NEW.effective='repeat' AND r.local_no>=l.max_rounds)
 OR NEW.remaining<>l.max_rounds-r.local_no))
 THEN RAISE(ABORT,'invalid close or repeat') END;
END;

-- One logical operation per activation in this projection. An invocation may
-- have operations outside its own loops. A caller supplies the enclosing path.
CREATE TABLE operation (
 run_id TEXT NOT NULL, op_id TEXT NOT NULL, inv_id TEXT NOT NULL, round_id TEXT,
 node_def TEXT NOT NULL, branch_ref TEXT NOT NULL, activation_key TEXT NOT NULL,
 binding_ref TEXT NOT NULL, bound INTEGER NOT NULL,
 PRIMARY KEY(run_id,op_id), UNIQUE(run_id,inv_id,activation_key),
 FOREIGN KEY(run_id,inv_id) REFERENCES invocation,
 FOREIGN KEY(run_id,round_id,inv_id) REFERENCES round_instance(run_id,round_id,inv_id)
) STRICT;
CREATE INDEX ops_by_round ON operation(run_id,round_id,node_def,bound);
CREATE TABLE attempt (
 run_id TEXT NOT NULL, op_id TEXT NOT NULL, attempt_no INTEGER NOT NULL CHECK(attempt_no>0),
 started INTEGER NOT NULL, PRIMARY KEY(run_id,op_id,attempt_no),
 FOREIGN KEY(run_id,op_id) REFERENCES operation
) STRICT;

-- seq is a run-local commit position. ord is presentation order within it.
CREATE TABLE event (
 run_id TEXT NOT NULL REFERENCES run, event_id TEXT NOT NULL, seq INTEGER NOT NULL CHECK(seq>=1),
 ord INTEGER NOT NULL CHECK(ord>=0), kind TEXT NOT NULL, op_id TEXT, attempt_no INTEGER,
 round_id TEXT, facts TEXT NOT NULL CHECK(json_valid(facts)),
 PRIMARY KEY(run_id,event_id), UNIQUE(run_id,seq,ord),
 FOREIGN KEY(run_id,op_id) REFERENCES operation,
 FOREIGN KEY(run_id,round_id) REFERENCES round_instance,
 FOREIGN KEY(run_id,op_id,attempt_no) REFERENCES attempt,
 CHECK(attempt_no IS NULL OR op_id IS NOT NULL)
) STRICT;
CREATE INDEX by_round_time ON event(run_id,round_id,seq,ord);
CREATE INDEX by_op_time ON event(run_id,op_id,seq,ord);
CREATE UNIQUE INDEX terminal_op ON event(run_id,op_id) WHERE kind IN('committed','failed','cancelled');
CREATE UNIQUE INDEX one_return ON event(run_id,op_id) WHERE kind='return_consumed';
CREATE UNIQUE INDEX terminal_try ON event(run_id,op_id,attempt_no)
 WHERE attempt_no IS NOT NULL AND kind IN('committed','failed','retryable_error','cancelled');
CREATE TABLE cause (
 run_id TEXT NOT NULL, before_id TEXT NOT NULL, after_id TEXT NOT NULL, relation TEXT NOT NULL,
 PRIMARY KEY(run_id,before_id,after_id,relation),
 FOREIGN KEY(run_id,before_id) REFERENCES event, FOREIGN KEY(run_id,after_id) REFERENCES event,
 CHECK(before_id<>after_id)
) STRICT;
CREATE INDEX reverse_cause ON cause(run_id,after_id);

-- Each port publishes at most one committed version per op. Collections are
-- one typed value. Use member ordinals for fan-in. SQL NULL is not JSON null.
CREATE TABLE value_version (
 run_id TEXT NOT NULL, version_id TEXT NOT NULL, data_def TEXT NOT NULL,
 producer_op TEXT NOT NULL, output_port TEXT NOT NULL, type_ref TEXT NOT NULL, unit TEXT,
 visibility TEXT NOT NULL, payload_json TEXT NOT NULL CHECK(json_valid(payload_json)),
 digest TEXT NOT NULL, published INTEGER NOT NULL,
 PRIMARY KEY(run_id,version_id), UNIQUE(run_id,producer_op,output_port),
 FOREIGN KEY(run_id,producer_op) REFERENCES operation
) STRICT;
CREATE TRIGGER only_committed BEFORE INSERT ON value_version BEGIN
 SELECT CASE WHEN NOT EXISTS(SELECT 1 FROM event WHERE run_id=NEW.run_id AND op_id=NEW.producer_op
 AND kind='committed' AND seq=NEW.published) THEN RAISE(ABORT,'no committed producer') END;
END;
CREATE TABLE input_edge (
 run_id TEXT NOT NULL, consumer_op TEXT NOT NULL, input_port TEXT NOT NULL,
 member INTEGER NOT NULL CHECK(member>=0), source_version TEXT NOT NULL,
 kind TEXT NOT NULL CHECK(kind IN ('initial','read','carry','call','return','predicate','join','observation','effect','publish')),
 mapping_ref TEXT NOT NULL, bound INTEGER NOT NULL,
 PRIMARY KEY(run_id,consumer_op,input_port,member),
 FOREIGN KEY(run_id,source_version) REFERENCES value_version,
 FOREIGN KEY(run_id,consumer_op) REFERENCES operation
) STRICT;
CREATE INDEX readers ON input_edge(run_id,source_version,bound);
CREATE TRIGGER available_input BEFORE INSERT ON input_edge BEGIN
 SELECT CASE WHEN NOT EXISTS(
 SELECT 1 FROM value_version v JOIN operation o ON o.run_id=v.run_id
 WHERE v.run_id=NEW.run_id AND v.version_id=NEW.source_version AND o.op_id=NEW.consumer_op
 AND o.bound=NEW.bound AND v.published<=NEW.bound AND v.producer_op<>NEW.consumer_op)
 THEN RAISE(ABORT,'input unavailable at bind') END;
END;
-- Fine-grained provenance supplements, never replaces, the actual read set.
CREATE TABLE derivation (
 run_id TEXT NOT NULL, producer_op TEXT NOT NULL, output_port TEXT NOT NULL,
 input_port TEXT NOT NULL, member INTEGER NOT NULL, transform_ref TEXT NOT NULL,
 PRIMARY KEY(run_id,producer_op,output_port,input_port,member),
 FOREIGN KEY(run_id,producer_op,output_port) REFERENCES value_version(run_id,producer_op,output_port),
 FOREIGN KEY(run_id,producer_op,input_port,member) REFERENCES input_edge(run_id,consumer_op,input_port,member)
) STRICT;

CREATE VIEW lineage AS
 SELECT v.run_id,v.version_id,v.producer_op,v.output_port,e.input_port,e.member,
 e.source_version,e.kind,e.mapping_ref,d.transform_ref,v.published
 FROM value_version v JOIN derivation d USING(run_id,producer_op,output_port)
 JOIN input_edge e ON e.run_id=d.run_id AND e.consumer_op=d.producer_op
   AND e.input_port=d.input_port AND e.member=d.member;
CREATE TRIGGER freeze_value BEFORE UPDATE ON value_version BEGIN SELECT RAISE(ABORT,'immutable value'); END;
CREATE TRIGGER freeze_edge BEFORE UPDATE ON input_edge BEGIN SELECT RAISE(ABORT,'immutable binding'); END;
CREATE TRIGGER freeze_event BEFORE UPDATE ON event BEGIN SELECT RAISE(ABORT,'immutable event'); END;


-- Trace identities and dependency history remain fixed once appended.
-- Open each writer with recursive_triggers enabled to include REPLACE deletes.
PRAGMA recursive_triggers=ON;
CREATE TRIGGER scope_loop BEFORE INSERT ON loop_instance WHEN
 NEW.entered < (SELECT entered FROM invocation WHERE run_id=NEW.run_id AND inv_id=NEW.inv_id)
 OR (NEW.parent_round IS NOT NULL AND NOT EXISTS (
  SELECT 1 FROM round_instance r LEFT JOIN round_close c USING(run_id,round_id)
  WHERE r.run_id=NEW.run_id AND r.round_id=NEW.parent_round AND r.entered<=NEW.entered
  AND (c.closed IS NULL OR c.closed>NEW.entered)))
 BEGIN SELECT RAISE(ABORT,'loop outside parent lifetime'); END;
CREATE TRIGGER scope_round BEFORE INSERT ON round_instance WHEN NEW.local_no=1 AND
 NEW.entered<>(SELECT entered FROM loop_instance WHERE run_id=NEW.run_id AND loop_id=NEW.loop_id)
 BEGIN SELECT RAISE(ABORT,'initial round must enter with loop'); END;
CREATE TRIGGER scope_op BEFORE INSERT ON operation WHEN
 NEW.bound<(SELECT entered FROM invocation WHERE run_id=NEW.run_id AND inv_id=NEW.inv_id)
 OR (NEW.round_id IS NOT NULL AND NOT EXISTS (
  SELECT 1 FROM round_instance r LEFT JOIN round_close c USING(run_id,round_id)
  WHERE r.run_id=NEW.run_id AND r.round_id=NEW.round_id AND r.entered<=NEW.bound
  AND (c.closed IS NULL OR c.closed>NEW.bound)))
 BEGIN SELECT RAISE(ABORT,'operation outside active scope'); END;
CREATE TRIGGER scope_attempt BEFORE INSERT ON attempt WHEN
 NEW.started<(SELECT bound FROM operation WHERE run_id=NEW.run_id AND op_id=NEW.op_id)
 OR EXISTS (SELECT 1 FROM event WHERE run_id=NEW.run_id AND op_id=NEW.op_id
            AND kind IN ('committed','failed','cancelled'))
 OR (NEW.attempt_no>1 AND NOT EXISTS (SELECT 1 FROM event WHERE run_id=NEW.run_id AND op_id=NEW.op_id
     AND attempt_no=NEW.attempt_no-1 AND kind='retryable_error' AND seq<=NEW.started))
 BEGIN SELECT RAISE(ABORT,'invalid attempt sequence'); END;
CREATE TRIGGER scope_event BEFORE INSERT ON event WHEN
 (NEW.op_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM operation o
   WHERE o.run_id=NEW.run_id AND o.op_id=NEW.op_id AND o.round_id IS NEW.round_id AND o.bound<=NEW.seq))
 OR (NEW.round_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM round_instance r LEFT JOIN round_close c USING(run_id,round_id)
   WHERE r.run_id=NEW.run_id AND r.round_id=NEW.round_id AND r.entered<=NEW.seq AND (c.closed IS NULL OR c.closed>=NEW.seq)))
 OR (NEW.attempt_no IS NOT NULL AND NOT EXISTS (SELECT 1 FROM attempt a
   WHERE a.run_id=NEW.run_id AND a.op_id=NEW.op_id AND a.attempt_no=NEW.attempt_no AND a.started<=NEW.seq))
 BEGIN SELECT RAISE(ABORT,'event outside operation, attempt or round'); END;
CREATE TRIGGER ordered_cause BEFORE INSERT ON cause WHEN NOT EXISTS (
 SELECT 1 FROM event a JOIN event b USING(run_id)
 WHERE a.run_id=NEW.run_id AND a.event_id=NEW.before_id AND b.event_id=NEW.after_id
 AND (a.seq,a.ord)<(b.seq,b.ord))
 BEGIN SELECT RAISE(ABORT,'causal predecessor must precede event'); END;
CREATE TRIGGER freeze_run_UPDATE BEFORE UPDATE ON run BEGIN SELECT RAISE(ABORT,'immutable run'); END;
CREATE TRIGGER freeze_run_DELETE BEFORE DELETE ON run BEGIN SELECT RAISE(ABORT,'immutable run'); END;
CREATE TRIGGER freeze_invocation_UPDATE BEFORE UPDATE ON invocation BEGIN SELECT RAISE(ABORT,'immutable invocation'); END;
CREATE TRIGGER freeze_invocation_DELETE BEFORE DELETE ON invocation BEGIN SELECT RAISE(ABORT,'immutable invocation'); END;
CREATE TRIGGER freeze_loop_instance_UPDATE BEFORE UPDATE ON loop_instance BEGIN SELECT RAISE(ABORT,'immutable loop_instance'); END;
CREATE TRIGGER freeze_loop_instance_DELETE BEFORE DELETE ON loop_instance BEGIN SELECT RAISE(ABORT,'immutable loop_instance'); END;
CREATE TRIGGER freeze_round_instance_UPDATE BEFORE UPDATE ON round_instance BEGIN SELECT RAISE(ABORT,'immutable round_instance'); END;
CREATE TRIGGER freeze_round_instance_DELETE BEFORE DELETE ON round_instance BEGIN SELECT RAISE(ABORT,'immutable round_instance'); END;
CREATE TRIGGER freeze_round_close_UPDATE BEFORE UPDATE ON round_close BEGIN SELECT RAISE(ABORT,'immutable round_close'); END;
CREATE TRIGGER freeze_round_close_DELETE BEFORE DELETE ON round_close BEGIN SELECT RAISE(ABORT,'immutable round_close'); END;
CREATE TRIGGER freeze_operation_UPDATE BEFORE UPDATE ON operation BEGIN SELECT RAISE(ABORT,'immutable operation'); END;
CREATE TRIGGER freeze_operation_DELETE BEFORE DELETE ON operation BEGIN SELECT RAISE(ABORT,'immutable operation'); END;
CREATE TRIGGER freeze_attempt_UPDATE BEFORE UPDATE ON attempt BEGIN SELECT RAISE(ABORT,'immutable attempt'); END;
CREATE TRIGGER freeze_attempt_DELETE BEFORE DELETE ON attempt BEGIN SELECT RAISE(ABORT,'immutable attempt'); END;
CREATE TRIGGER freeze_event_DELETE BEFORE DELETE ON event BEGIN SELECT RAISE(ABORT,'immutable event'); END;
CREATE TRIGGER freeze_cause_UPDATE BEFORE UPDATE ON cause BEGIN SELECT RAISE(ABORT,'immutable cause'); END;
CREATE TRIGGER freeze_cause_DELETE BEFORE DELETE ON cause BEGIN SELECT RAISE(ABORT,'immutable cause'); END;
CREATE TRIGGER freeze_value_version_DELETE BEFORE DELETE ON value_version BEGIN SELECT RAISE(ABORT,'immutable value_version'); END;
CREATE TRIGGER freeze_input_edge_DELETE BEFORE DELETE ON input_edge BEGIN SELECT RAISE(ABORT,'immutable input_edge'); END;
CREATE TRIGGER freeze_derivation_UPDATE BEFORE UPDATE ON derivation BEGIN SELECT RAISE(ABORT,'immutable derivation'); END;
CREATE TRIGGER freeze_derivation_DELETE BEFORE DELETE ON derivation BEGIN SELECT RAISE(ABORT,'immutable derivation'); END;

-- The trace writer binds inputs before 'bound', publishes each result directly
-- after its commit, and adds causes while the receiving event is the tail.
-- Freezing UPDATE/DELETE alone does not stop a later INSERT changing an old cut.
CREATE TRIGGER append_event BEFORE INSERT ON event WHEN
 NEW.seq NOT IN (COALESCE((SELECT max(seq) FROM event WHERE run_id=NEW.run_id),0),
                  COALESCE((SELECT max(seq) FROM event WHERE run_id=NEW.run_id),0)+1)
 OR NEW.ord<>COALESCE((SELECT max(ord)+1 FROM event WHERE run_id=NEW.run_id AND seq=NEW.seq),0)
 OR (SELECT kind FROM event WHERE run_id=NEW.run_id ORDER BY seq DESC,ord DESC LIMIT 1)
      IN ('run_completed','run_failed','run_cancelled','run_blocked','run_partial')
 BEGIN SELECT RAISE(ABORT,'events must append in order to an open run'); END;
CREATE TRIGGER bind_before_event BEFORE INSERT ON input_edge WHEN
 EXISTS(SELECT 1 FROM event WHERE run_id=NEW.run_id AND op_id=NEW.consumer_op)
 OR NEW.bound<(SELECT max(seq) FROM event WHERE run_id=NEW.run_id)
 BEGIN SELECT RAISE(ABORT,'binding already closed'); END;
CREATE TRIGGER publish_at_commit BEFORE INSERT ON value_version WHEN NOT EXISTS(
 SELECT 1 FROM event e WHERE e.run_id=NEW.run_id AND e.op_id=NEW.producer_op
 AND e.kind='committed' AND e.event_id=(SELECT event_id FROM event WHERE run_id=NEW.run_id
 ORDER BY seq DESC,ord DESC LIMIT 1))
 BEGIN SELECT RAISE(ABORT,'closed publication'); END;
CREATE TRIGGER derive_at_commit BEFORE INSERT ON derivation WHEN NOT EXISTS(
 SELECT 1 FROM event e WHERE e.run_id=NEW.run_id AND e.op_id=NEW.producer_op
 AND e.kind='committed' AND e.event_id=(SELECT event_id FROM event WHERE run_id=NEW.run_id
 ORDER BY seq DESC,ord DESC LIMIT 1))
 BEGIN SELECT RAISE(ABORT,'closed provenance'); END;
CREATE TRIGGER cause_at_event BEFORE INSERT ON cause WHEN
 NEW.after_id IS NOT (SELECT event_id FROM event WHERE run_id=NEW.run_id ORDER BY seq DESC,ord DESC LIMIT 1)
 BEGIN SELECT RAISE(ABORT,'cause must accompany its receiving event'); END;
CREATE TRIGGER scope_invocation BEFORE INSERT ON invocation WHEN NEW.caller_op IS NOT NULL AND (
 NEW.entered<(SELECT bound FROM operation WHERE run_id=NEW.run_id AND op_id=NEW.caller_op)
 OR EXISTS(SELECT 1 FROM event WHERE run_id=NEW.run_id AND op_id=NEW.caller_op
   AND kind IN ('committed','failed','cancelled','return_consumed') AND seq<=NEW.entered)
 OR EXISTS(SELECT 1 FROM operation o JOIN round_close c USING(run_id,round_id)
   WHERE o.run_id=NEW.run_id AND o.op_id=NEW.caller_op AND c.closed<=NEW.entered))
 BEGIN SELECT RAISE(ABORT,'invocation outside call lifetime'); END;
-- A nested loop may have a local parent. Across invocation boundaries walk
-- through callers with no local Round, stopping at the nearest enclosing Round.
CREATE TRIGGER enclosing_round BEFORE INSERT ON loop_instance WHEN
 NOT EXISTS(SELECT 1 FROM round_instance WHERE run_id=NEW.run_id AND inv_id=NEW.inv_id AND round_id=NEW.parent_round)
 AND NEW.parent_round IS NOT (
   WITH RECURSIVE callers(inv_id,rid) AS (
     SELECT NEW.inv_id,NULL UNION ALL
     SELECT o.inv_id,o.round_id FROM callers c JOIN invocation i ON i.run_id=NEW.run_id AND i.inv_id=c.inv_id
     JOIN operation o ON o.run_id=i.run_id AND o.op_id=i.caller_op WHERE c.rid IS NULL
   ) SELECT rid FROM callers WHERE rid IS NOT NULL LIMIT 1)
 BEGIN SELECT RAISE(ABORT,'wrong enclosing Round'); END;

-- A parent can complete only after every open child has settled. Within one
-- commit, publish child closures first, then the enclosing closure.
CREATE TRIGGER descendant_close BEFORE INSERT ON round_close WHEN
 EXISTS(SELECT 1 FROM loop_instance l JOIN round_instance r USING(run_id,loop_id)
        LEFT JOIN round_close c USING(run_id,round_id)
        WHERE l.run_id=NEW.run_id AND l.parent_round=NEW.round_id
        AND (c.closed IS NULL OR c.closed>NEW.closed))
 OR EXISTS(SELECT 1 FROM event WHERE run_id=NEW.run_id AND round_id=NEW.round_id AND seq>NEW.closed)
 OR EXISTS(SELECT 1 FROM operation o LEFT JOIN attempt a USING(run_id,op_id)
        WHERE o.run_id=NEW.run_id AND o.round_id=NEW.round_id
        AND (o.bound>NEW.closed OR a.started>NEW.closed))
 BEGIN SELECT RAISE(ABORT,'Round still has active or later work'); END;
CREATE TRIGGER attempt_before_close BEFORE INSERT ON attempt WHEN EXISTS(
 SELECT 1 FROM operation o JOIN round_close c USING(run_id,round_id)
 WHERE o.run_id=NEW.run_id AND o.op_id=NEW.op_id AND c.closed<=NEW.started)
 BEGIN SELECT RAISE(ABORT,'attempt outside Round lifetime'); END;
-- Settlement of an outer caller also ends the lifetime of descendants
-- reached through helpers without their own local Round.
CREATE VIEW invocation_limit AS
 WITH RECURSIVE limits(run_id,inv_id,stop) AS (
   SELECT i.run_id,i.inv_id,e.seq FROM invocation i
   JOIN event e ON e.run_id=i.run_id AND e.op_id=i.caller_op
   WHERE e.kind IN ('committed','failed','cancelled','return_consumed')
   UNION
   SELECT i.run_id,i.inv_id,c.closed FROM invocation i
   JOIN operation o ON o.run_id=i.run_id AND o.op_id=i.caller_op
   JOIN round_close c ON c.run_id=o.run_id AND c.round_id=o.round_id
   UNION
   SELECT child.run_id,child.inv_id,l.stop FROM limits l
   JOIN operation o ON o.run_id=l.run_id AND o.inv_id=l.inv_id
   JOIN invocation child ON child.run_id=o.run_id AND child.caller_op=o.op_id)
 SELECT run_id,inv_id,min(stop) AS stop FROM limits GROUP BY run_id,inv_id;
CREATE TRIGGER work_before_return BEFORE INSERT ON operation WHEN EXISTS(
 SELECT 1 FROM invocation_limit WHERE run_id=NEW.run_id AND inv_id=NEW.inv_id AND stop<=NEW.bound)
 BEGIN SELECT RAISE(ABORT,'caller already settled'); END;
CREATE TRIGGER invocation_before_return BEFORE INSERT ON invocation WHEN EXISTS(
 SELECT 1 FROM operation o JOIN invocation_limit l USING(run_id,inv_id)
 WHERE o.run_id=NEW.run_id AND o.op_id=NEW.caller_op AND l.stop<=NEW.entered)
 BEGIN SELECT RAISE(ABORT,'ancestor already settled'); END;
CREATE TRIGGER loop_before_return BEFORE INSERT ON loop_instance WHEN EXISTS(
 SELECT 1 FROM invocation_limit WHERE run_id=NEW.run_id AND inv_id=NEW.inv_id AND stop<=NEW.entered)
 BEGIN SELECT RAISE(ABORT,'caller already settled'); END;
CREATE TRIGGER round_before_return BEFORE INSERT ON round_instance WHEN
 EXISTS(SELECT 1 FROM invocation_limit WHERE run_id=NEW.run_id AND inv_id=NEW.inv_id AND stop<=NEW.entered)
 OR EXISTS(SELECT 1 FROM loop_instance l JOIN round_close c ON c.run_id=l.run_id AND c.round_id=l.parent_round
           WHERE l.run_id=NEW.run_id AND l.loop_id=NEW.loop_id AND c.closed<=NEW.entered)
 BEGIN SELECT RAISE(ABORT,'enclosing scope already settled'); END;
CREATE TRIGGER attempt_before_return BEFORE INSERT ON attempt WHEN EXISTS(
 SELECT 1 FROM operation o JOIN invocation_limit l USING(run_id,inv_id)
 WHERE o.run_id=NEW.run_id AND o.op_id=NEW.op_id AND l.stop<=NEW.started)
 BEGIN SELECT RAISE(ABORT,'caller already settled'); END;

-- An operation may commit without a worker. Once leased it must name its
-- latest started attempt, even when the preceding attempt has timed out.
CREATE UNIQUE INDEX one_start ON event(run_id,op_id,attempt_no) WHERE kind='attempt_started';
CREATE TRIGGER attempt_identity BEFORE INSERT ON event WHEN
 NEW.kind IN ('attempt_started','retryable_error','committed','failed','cancelled') AND (
 NEW.op_id IS NULL OR NEW.attempt_no IS NOT (
   SELECT max(attempt_no) FROM attempt WHERE run_id=NEW.run_id AND op_id=NEW.op_id)
 OR (NEW.kind IN ('attempt_started','retryable_error') AND NEW.attempt_no IS NULL)
 OR (NEW.kind='attempt_started' AND NEW.seq IS NOT (
   SELECT started FROM attempt WHERE run_id=NEW.run_id AND op_id=NEW.op_id AND attempt_no=NEW.attempt_no))
 OR (NEW.attempt_no IS NOT NULL AND NEW.kind<>'attempt_started' AND NOT EXISTS (
    SELECT 1 FROM event WHERE run_id=NEW.run_id AND op_id=NEW.op_id
      AND attempt_no=NEW.attempt_no AND kind='attempt_started')))
 BEGIN SELECT RAISE(ABORT,'invalid attempt identity'); END;

-- The local projection has explicit call, return and carry adapters. Verify
-- actual boundary identities, even when two values happen to be equal.
CREATE TRIGGER input_boundary BEFORE INSERT ON input_edge WHEN NOT EXISTS(
 SELECT 1 FROM operation dst JOIN value_version v ON v.run_id=dst.run_id
 JOIN operation src ON src.run_id=v.run_id AND src.op_id=v.producer_op
 WHERE dst.run_id=NEW.run_id AND dst.op_id=NEW.consumer_op AND v.version_id=NEW.source_version
 AND CASE NEW.kind
 WHEN 'call' THEN EXISTS(
   SELECT 1 FROM invocation child JOIN operation site ON site.run_id=child.run_id AND site.op_id=child.caller_op
   JOIN input_edge arg ON arg.run_id=site.run_id AND arg.consumer_op=site.op_id
   WHERE child.run_id=dst.run_id AND child.inv_id=dst.inv_id AND site.inv_id=src.inv_id
   AND arg.source_version=NEW.source_version AND site.bound<=NEW.bound)
 WHEN 'return' THEN v.visibility='workflow' AND EXISTS(
   SELECT 1 FROM invocation child JOIN operation site ON site.run_id=child.run_id AND site.op_id=child.caller_op
   JOIN event seal ON seal.run_id=src.run_id AND seal.op_id=src.op_id AND seal.kind='child_sealed'
   JOIN json_each(seal.facts,'$.ports') port
   WHERE child.run_id=src.run_id AND child.inv_id=src.inv_id AND site.inv_id=dst.inv_id
   AND site.round_id IS dst.round_id AND port.value=NEW.source_version AND seal.seq<NEW.bound
   AND NOT EXISTS(SELECT 1 FROM event e WHERE e.run_id=site.run_id AND e.op_id=site.op_id
       AND e.kind IN ('return_consumed','committed','failed','cancelled')))
 WHEN 'carry' THEN EXISTS(
   SELECT 1 FROM round_instance r JOIN round_instance prev USING(run_id,loop_id)
   JOIN round_close c ON c.run_id=prev.run_id AND c.round_id=prev.round_id
   WHERE r.run_id=dst.run_id AND r.round_id=dst.round_id AND prev.round_id=src.round_id
   AND prev.local_no+1=r.local_no AND c.effective='repeat' AND c.closed=NEW.bound)
 ELSE src.inv_id=dst.inv_id AND (src.round_id IS NULL OR src.round_id IS dst.round_id)
 END)
 BEGIN SELECT RAISE(ABORT,'input crosses an unresolved boundary'); END;

-- In this projection a successful Call consumes the exact sealed invocation
-- before publishing its own terminal event.
CREATE TRIGGER consume_sealed_child BEFORE INSERT ON event WHEN NEW.kind='return_consumed'
 AND NOT EXISTS(
  SELECT 1 FROM invocation i JOIN operation o USING(run_id,inv_id)
  JOIN event e ON e.run_id=o.run_id AND e.op_id=o.op_id AND e.kind='child_sealed'
  WHERE i.run_id=NEW.run_id AND i.caller_op=NEW.op_id AND i.inv_id=json_extract(NEW.facts,'$.child')
    AND NOT EXISTS(SELECT 1 FROM round_instance r LEFT JOIN round_close c USING(run_id,round_id)
                   WHERE r.run_id=i.run_id AND r.inv_id=i.inv_id AND c.closed IS NULL)
    AND NOT EXISTS(SELECT 1 FROM invocation_limit WHERE run_id=i.run_id AND inv_id=i.inv_id AND stop<=NEW.seq))
 BEGIN SELECT RAISE(ABORT,'return requires corresponding sealed child'); END;
CREATE TRIGGER commit_after_return BEFORE INSERT ON event WHEN NEW.kind='committed'
 AND EXISTS(SELECT 1 FROM invocation WHERE run_id=NEW.run_id AND caller_op=NEW.op_id)
 AND NOT EXISTS(SELECT 1 FROM event WHERE run_id=NEW.run_id AND op_id=NEW.op_id
                AND kind='return_consumed' AND seq=NEW.seq)
 BEGIN SELECT RAISE(ABORT,'missing return in caller commit'); END;
