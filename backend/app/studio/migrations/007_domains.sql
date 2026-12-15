-- 007 domains: the installed capability packs, versioned synthetic sources and raw observations per project, local artifacts and their simulated delivery receipts. Sources, observations, artifacts and receipts are append-only (the current revision of a source is its highest version).
CREATE TABLE domain_pack(pack TEXT PRIMARY KEY, catalog_digest TEXT NOT NULL, installed_seq INTEGER NOT NULL) STRICT;
CREATE TABLE source_doc(project_id TEXT NOT NULL REFERENCES project, doc_id TEXT NOT NULL, version INTEGER NOT NULL CHECK(version>0), body TEXT NOT NULL CHECK(json_valid(body)), digest TEXT NOT NULL, installed_seq INTEGER NOT NULL, PRIMARY KEY(project_id,doc_id,version)) STRICT;
CREATE TRIGGER source_doc_immutable BEFORE UPDATE ON source_doc BEGIN SELECT RAISE(ABORT,'a source revision is append-only'); END;
CREATE TRIGGER source_doc_no_delete BEFORE DELETE ON source_doc BEGIN SELECT RAISE(ABORT,'a source revision is append-only'); END;
CREATE TABLE observation(project_id TEXT NOT NULL REFERENCES project, obs_id TEXT NOT NULL, kind TEXT NOT NULL, body TEXT NOT NULL CHECK(json_valid(body)), digest TEXT NOT NULL, installed_seq INTEGER NOT NULL, PRIMARY KEY(project_id,obs_id)) STRICT;
CREATE TRIGGER observation_immutable BEFORE UPDATE ON observation BEGIN SELECT RAISE(ABORT,'an observation is append-only'); END;
CREATE TRIGGER observation_no_delete BEFORE DELETE ON observation BEGIN SELECT RAISE(ABORT,'an observation is append-only'); END;
CREATE TABLE local_artifact(artifact_id TEXT PRIMARY KEY, run_id TEXT NOT NULL, op_id TEXT NOT NULL, kind TEXT NOT NULL, intent_key TEXT NOT NULL, body TEXT NOT NULL CHECK(json_valid(body)), state TEXT NOT NULL, seq INTEGER NOT NULL, UNIQUE(run_id,kind,intent_key)) STRICT;
CREATE TRIGGER local_artifact_immutable BEFORE UPDATE ON local_artifact BEGIN SELECT RAISE(ABORT,'a local artifact is immutable'); END;
CREATE TRIGGER local_artifact_no_delete BEFORE DELETE ON local_artifact BEGIN SELECT RAISE(ABORT,'a local artifact is immutable'); END;
CREATE TABLE merge_receipt(receipt_id TEXT PRIMARY KEY, artifact_id TEXT NOT NULL REFERENCES local_artifact, delivery_key TEXT NOT NULL UNIQUE, body TEXT NOT NULL CHECK(json_valid(body)), seq INTEGER NOT NULL) STRICT;
CREATE TRIGGER merge_receipt_immutable BEFORE UPDATE ON merge_receipt BEGIN SELECT RAISE(ABORT,'a delivery receipt is immutable'); END;
CREATE TRIGGER merge_receipt_no_delete BEFORE DELETE ON merge_receipt BEGIN SELECT RAISE(ABORT,'a delivery receipt is immutable'); END;
