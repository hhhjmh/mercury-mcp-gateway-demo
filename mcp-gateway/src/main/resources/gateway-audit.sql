CREATE TABLE IF NOT EXISTS call_audit (
    recorded_at TIMESTAMP WITH TIME ZONE NOT NULL, trace_id VARCHAR(64), request_id VARCHAR(64),
    parent_id VARCHAR(64), downstream_id VARCHAR(128), application VARCHAR, kind VARCHAR(24),
    subject_ref VARCHAR(64), key_id VARCHAR(32), environment VARCHAR, ns VARCHAR,
    server_id VARCHAR, tool_name VARCHAR, policy_version BIGINT, stage VARCHAR(20),
    dispatched BOOLEAN, outcome VARCHAR(48), elapsed_us BIGINT, executed BOOLEAN,
    PRIMARY KEY(request_id,stage)
);
CREATE INDEX IF NOT EXISTS ix_call_trace ON call_audit(trace_id);
CREATE INDEX IF NOT EXISTS ix_call_time ON call_audit(recorded_at,server_id);
CREATE INDEX IF NOT EXISTS ix_call_subject ON call_audit(application,subject_ref);
