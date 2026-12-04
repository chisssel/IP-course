CREATE TABLE tasks (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    operation text NOT NULL CHECK (operation IN ('text_stats', 'word_search', 'sha256')),
    input_text text NOT NULL,
    search_word text,
    priority smallint NOT NULL CHECK (priority BETWEEN 1 AND 3),
    deadline_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    status text NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued', 'running', 'succeeded', 'expired', 'failed')),
    active_attempt_id bigint,
    result jsonb,
    finished_at timestamptz,
    failure_reason text,
    CHECK ((status = 'running') = (active_attempt_id IS NOT NULL)),
    CHECK ((status = 'succeeded') = (result IS NOT NULL)),
    CHECK ((status IN ('succeeded', 'expired', 'failed')) = (finished_at IS NOT NULL)),
    CHECK ((operation = 'word_search') = (search_word IS NOT NULL)),
    CHECK (deadline_at > created_at)
);

CREATE TABLE task_attempts (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    task_id bigint NOT NULL REFERENCES tasks (id),
    attempt_no smallint NOT NULL CHECK (attempt_no BETWEEN 1 AND 3),
    worker_id text NOT NULL,
    started_at timestamptz NOT NULL,
    lease_until timestamptz NOT NULL,
    finished_at timestamptz,
    outcome text CHECK (outcome IN ('succeeded', 'lease_expired', 'deadline', 'error')),
    UNIQUE (task_id, attempt_no),
    UNIQUE (task_id, id),
    CHECK ((finished_at IS NULL) = (outcome IS NULL))
);

ALTER TABLE tasks ADD CONSTRAINT active_attempt_belongs_to_task
    FOREIGN KEY (id, active_attempt_id) REFERENCES task_attempts (task_id, id);

CREATE UNIQUE INDEX one_open_attempt_per_task ON task_attempts (task_id)
    WHERE outcome IS NULL;

CREATE INDEX task_queue_order ON tasks (priority DESC, deadline_at, created_at, id)
    WHERE status = 'queued';

CREATE INDEX task_deadlines ON tasks (deadline_at)
    WHERE status IN ('queued', 'running');
