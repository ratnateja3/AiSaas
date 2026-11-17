-- 05_calls.sql : calls, transcripts, events, recordings, analysis (needs 01-04)
CREATE TABLE calls (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id uuid NOT NULL REFERENCES organizations(id),
  agent_id uuid NOT NULL REFERENCES agents(id),
  agent_version_id uuid NOT NULL REFERENCES agent_versions(id),
  campaign_id uuid REFERENCES campaigns(id),
  campaign_contact_id uuid REFERENCES campaign_contacts(id),
  direction text NOT NULL CHECK (direction IN ('inbound','outbound')),
  from_number text NOT NULL,
  to_number text NOT NULL,
  provider_call_sid text,
  status text NOT NULL DEFAULT 'queued',   -- queued, ringing, in_progress, completed, failed, no_answer, busy
  end_reason text,                          -- caller_hangup, agent_hangup, timeout, transfer, error
  queued_at timestamptz,
  answered_at timestamptz,
  ended_at timestamptz,
  duration_seconds int,
  billable_seconds int,
  cost_paise int,
  detected_language text,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON calls (org_id, created_at DESC);
CREATE INDEX ON calls (campaign_id, status);

CREATE TABLE call_turns (
  id bigserial PRIMARY KEY,
  call_id uuid NOT NULL REFERENCES calls(id) ON DELETE CASCADE,
  seq int NOT NULL,
  speaker text NOT NULL CHECK (speaker IN ('agent','caller','system')),
  text text NOT NULL,
  language text,
  start_ms int,
  end_ms int,
  stt_latency_ms int,
  llm_latency_ms int,
  tts_latency_ms int,
  was_interrupted bool NOT NULL DEFAULT false
);

CREATE TABLE call_events (
  id bigserial PRIMARY KEY,
  call_id uuid NOT NULL REFERENCES calls(id) ON DELETE CASCADE,
  type text NOT NULL,           -- ringing, answered, barge_in, tool_called, transfer, error
  payload jsonb NOT NULL DEFAULT '{}',
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE tool_invocations (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  call_id uuid NOT NULL REFERENCES calls(id) ON DELETE CASCADE,
  tool_id uuid NOT NULL REFERENCES tools(id),
  arguments jsonb,
  response jsonb,
  status text NOT NULL,
  latency_ms int,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE recordings (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  call_id uuid UNIQUE NOT NULL REFERENCES calls(id) ON DELETE CASCADE,
  storage_key text NOT NULL,
  format text NOT NULL DEFAULT 'mp3',
  duration_seconds int,
  size_bytes bigint
);

CREATE TABLE call_analyses (
  call_id uuid PRIMARY KEY REFERENCES calls(id) ON DELETE CASCADE,
  summary text,
  sentiment text,                -- positive, neutral, negative
  outcome text,                  -- interested, not_interested, callback, resolved ...
  extracted_data jsonb NOT NULL DEFAULT '{}',
  created_at timestamptz NOT NULL DEFAULT now()
);
