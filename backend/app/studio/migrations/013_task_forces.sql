-- Task force design and runtime state are separate: edits never affect a launched mission.
CREATE TABLE force_catalog(project_id TEXT PRIMARY KEY REFERENCES project, generation INTEGER NOT NULL CHECK(generation>0), body TEXT NOT NULL CHECK(json_valid(body))) STRICT;
CREATE TABLE force_mission(mission_id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES project, status TEXT NOT NULL, created REAL NOT NULL, updated REAL NOT NULL, body TEXT NOT NULL CHECK(json_valid(body))) STRICT;
CREATE INDEX force_history ON force_mission(project_id,created DESC);
-- Reserved in the same transaction as run_meta, before the workflow engine can start.
CREATE TABLE force_dispatch(attempt_id TEXT PRIMARY KEY, mission_id TEXT NOT NULL, run_id TEXT NOT NULL UNIQUE REFERENCES run_meta, workspace TEXT NOT NULL) STRICT;
CREATE INDEX force_assignments ON force_dispatch(mission_id);
CREATE TABLE force_lesson(lesson_id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES project, mission_id TEXT NOT NULL REFERENCES force_mission, body TEXT NOT NULL, enabled INTEGER NOT NULL CHECK(enabled IN (0,1)), created REAL NOT NULL) STRICT;
CREATE INDEX force_knowledge ON force_lesson(project_id,created DESC);
