-- 013 agentsmd: the AGENTS.md component kind (a versioned Markdown instruction file an Agent is given in order, project-wide or per Agent). SQLite cannot change a CHECK, so `definition` is rebuilt with the same columns and rows; the runner suspends foreign-key enforcement for a rebuild and checks every key before it commits.
CREATE TABLE definition_v13(def_id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES project, kind TEXT NOT NULL CHECK(kind IN ('workflow','agent','skill','type','model','tool','policy','role','source','agentsmd')), name TEXT NOT NULL, archived INTEGER NOT NULL DEFAULT 0 CHECK(archived IN (0,1)), created_by TEXT NOT NULL, created_seq INTEGER NOT NULL, UNIQUE(project_id,kind,name)) STRICT;
INSERT INTO definition_v13(def_id,project_id,kind,name,archived,created_by,created_seq) SELECT def_id,project_id,kind,name,archived,created_by,created_seq FROM definition;
DROP TABLE definition;
ALTER TABLE definition_v13 RENAME TO definition;
