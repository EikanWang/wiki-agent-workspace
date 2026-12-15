CREATE TABLE installation(singleton INTEGER PRIMARY KEY CHECK(singleton=1), store_id TEXT UNIQUE NOT NULL) STRICT;
CREATE TABLE project(project_id TEXT PRIMARY KEY, name TEXT NOT NULL) STRICT;
CREATE TABLE component_pin(project_id TEXT NOT NULL REFERENCES project, ref TEXT NOT NULL, kind TEXT NOT NULL, payload TEXT NOT NULL CHECK(json_valid(payload)), digest TEXT NOT NULL, PRIMARY KEY(project_id,ref)) STRICT;
