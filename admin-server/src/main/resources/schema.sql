CREATE TABLE IF NOT EXISTS permission_state (
    id INT PRIMARY KEY CHECK (id = 1),
    draft_revision BIGINT NOT NULL,
    draft_payload CLOB,
    published_version BIGINT NOT NULL,
    published_draft_revision BIGINT NOT NULL
);
INSERT INTO permission_state (id, draft_revision, published_version, published_draft_revision)
    SELECT 1, 0, 0, 0 WHERE NOT EXISTS (SELECT 1 FROM permission_state WHERE id = 1);

CREATE TABLE IF NOT EXISTS permission_versions (
    version BIGINT PRIMARY KEY,
    published_at TIMESTAMP WITH TIME ZONE NOT NULL,
    payload CLOB NOT NULL
);
