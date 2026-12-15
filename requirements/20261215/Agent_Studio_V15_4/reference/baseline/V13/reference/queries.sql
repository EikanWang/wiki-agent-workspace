-- Q1 :: ordered path to an exact round. Caller supplies the owner run and authorized cut.
WITH RECURSIVE path(depth,round_id,local_no,loop_id,loop_def,inv_id,parent_round,branch_ref) AS (
 SELECT 0,r.round_id,r.local_no,l.loop_id,l.loop_def,r.inv_id,l.parent_round,l.branch_ref
 FROM round_instance r JOIN loop_instance l USING(run_id,loop_id)
 WHERE r.run_id=:run AND r.round_id=:round AND r.entered<=:cut
 UNION ALL
 SELECT p.depth+1,r.round_id,r.local_no,l.loop_id,l.loop_def,r.inv_id,l.parent_round,l.branch_ref
 FROM path p JOIN round_instance r ON r.run_id=:run AND r.round_id=p.parent_round
 JOIN loop_instance l ON l.run_id=r.run_id AND l.loop_id=r.loop_id
 WHERE r.entered<=:cut
)
SELECT * FROM path ORDER BY depth DESC;

-- Q2 :: direct lookup, including a round still open at this position.
SELECT r.round_id,r.inv_id,r.local_no,r.entered,c.closed,c.requested,c.effective,c.reason
FROM round_instance r LEFT JOIN round_close c ON c.run_id=r.run_id AND c.round_id=r.round_id AND c.closed<=:cut
WHERE r.run_id=:run AND r.loop_id=:loop AND r.local_no=:n AND r.entered<=:cut;

-- Q3 :: set of exact upstream versions. UNION de-duplicates shared ancestors.
WITH RECURSIVE history(id) AS (
 SELECT version_id FROM value_version WHERE run_id=:run AND version_id=:v AND published<=:cut
 UNION
 SELECT l.source_version FROM history h JOIN lineage l ON l.run_id=:run AND l.version_id=h.id AND l.published<=:cut
)
SELECT v.version_id,v.producer_op,v.output_port,v.payload_json,v.published
FROM history h JOIN value_version v ON v.run_id=:run AND v.version_id=h.id ORDER BY v.published DESC,v.version_id;

-- Q4 :: all direct consumers. Do not collapse equal payloads or parallel readers.
SELECT e.consumer_op,e.input_port,e.member,e.kind,e.mapping_ref,o.node_def,o.round_id
FROM input_edge e JOIN operation o ON e.run_id=o.run_id AND e.consumer_op=o.op_id
WHERE e.run_id=:run AND e.source_version=:v AND e.bound<=:cut ORDER BY e.bound,e.consumer_op,e.input_port,e.member;

-- Q5 :: step inspection. Keep the attempt and event identities in the result.
SELECT event_id,seq,ord,kind,attempt_no,facts FROM event
WHERE run_id=:run AND op_id=:op AND seq<=:cut ORDER BY seq,ord;

-- Q6 :: inputs are visible at bind. No output is visible until commit.
SELECT 'in' AS direction,e.input_port AS port,e.member,v.version_id,v.payload_json,v.unit,NULL AS attempt_no
FROM input_edge e JOIN value_version v ON e.run_id=v.run_id AND e.source_version=v.version_id
WHERE e.run_id=:run AND e.consumer_op=:op AND e.bound<=:cut AND v.published<=:cut
UNION ALL SELECT 'out',v.output_port,0,v.version_id,v.payload_json,v.unit,e.attempt_no
FROM value_version v JOIN event e ON e.run_id=v.run_id AND e.op_id=v.producer_op
 AND e.kind='committed' AND e.seq=v.published
WHERE v.run_id=:run AND v.producer_op=:op AND v.published<=:cut
ORDER BY direction,port,member;

-- Q7 :: event anchor and exact execution coordinates. No implicit "latest" fallback.
SELECT e.run_id,e.event_id,e.seq,e.ord,e.kind,e.attempt_no,e.op_id,o.node_def,COALESCE(o.inv_id,r.inv_id) AS inv_id,
 COALESCE(o.branch_ref,l.branch_ref) AS branch_ref,e.round_id,r.loop_id,r.local_no FROM event e
 LEFT JOIN operation o ON o.run_id=e.run_id AND o.op_id=e.op_id
 LEFT JOIN round_instance r ON r.run_id=e.run_id AND r.round_id=e.round_id
 LEFT JOIN loop_instance l ON l.run_id=r.run_id AND l.loop_id=r.loop_id
 WHERE e.run_id=:run AND e.event_id=:event AND e.seq<=:cut;

-- Q8 :: immediate causes. Display order is not evidence of dependency.
SELECT c.relation,b.event_id AS before_id,b.kind,b.seq,b.ord FROM cause c
JOIN event a ON a.run_id=c.run_id AND a.event_id=c.after_id
JOIN event b ON b.run_id=c.run_id AND b.event_id=c.before_id
WHERE c.run_id=:run AND c.after_id=:event AND a.seq<=:cut AND b.seq<=:cut ORDER BY b.seq,b.ord;

