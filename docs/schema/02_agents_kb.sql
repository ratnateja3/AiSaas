-- 02_agents_kb.sql : agents, versions, tools, knowledge base (needs 01)
CREATE TABLE agents (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  name text NOT NULL,
  description text,
  direction text NOT NULL DEFAULT 'both' CHECK (direction IN ('inbound','outbound','both')),
  status text NOT NULL DEFAULT 'draft',      -- draft, active, archived
  active_version_id uuid,                     -- FK added after agent_versions
  created_at timestamptz NOT NULL DEFAULT now(),
  deleted_at timestamptz
);

CREATE TABLE agent_versions (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  agent_id uuid NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
  version int NOT NULL,
  system_prompt text NOT NULL,
  first_message text,
  primary_language text NOT NULL,             -- hi-IN, te-IN, ta-IN ...
  secondary_languages text[] DEFAULT '{}',
  stt_config jsonb NOT NULL DEFAULT '{}',
  llm_config jsonb NOT NULL DEFAULT '{}',     -- model, temperature, max_tokens
  tts_config jsonb NOT NULL DEFAULT '{}',     -- voice, pace
  vad_config jsonb NOT NULL DEFAULT '{}',
  max_call_seconds int NOT NULL DEFAULT 600,
  silence_timeout_seconds int NOT NULL DEFAULT 15,
  transfer_number text,
  created_by uuid REFERENCES users(id),
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (agent_id, version)
);
ALTER TABLE agents ADD FOREIGN KEY (active_version_id) REFERENCES agent_versions(id);

CREATE TABLE tools (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  name text NOT NULL,
  description text NOT NULL,
  kind text NOT NULL CHECK (kind IN ('webhook','transfer_call','end_call','builtin')),
  parameters_schema jsonb NOT NULL DEFAULT '{}',   -- JSON Schema for arguments
  endpoint_url text,
  headers_encrypted bytea,
  timeout_ms int NOT NULL DEFAULT 5000,
  UNIQUE (org_id, name)
);

CREATE TABLE agent_tools (
  agent_id uuid REFERENCES agents(id) ON DELETE CASCADE,
  tool_id uuid REFERENCES tools(id) ON DELETE CASCADE,
  PRIMARY KEY (agent_id, tool_id)
);

CREATE TABLE knowledge_bases (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  name text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE kb_documents (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  kb_id uuid NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
  org_id uuid NOT NULL,
  title text NOT NULL,
  source_type text NOT NULL,                 -- pdf, txt, url, faq
  storage_key text,
  status text NOT NULL DEFAULT 'processing', -- processing, ready, failed
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE kb_chunks (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  document_id uuid NOT NULL REFERENCES kb_documents(id) ON DELETE CASCADE,
  org_id uuid NOT NULL,
  chunk_index int NOT NULL,
  content text NOT NULL,
  embedding vector(1024)
);
CREATE INDEX ON kb_chunks USING hnsw (embedding vector_cosine_ops);

CREATE TABLE agent_knowledge_bases (
  agent_id uuid REFERENCES agents(id) ON DELETE CASCADE,
  kb_id uuid REFERENCES knowledge_bases(id) ON DELETE CASCADE,
  PRIMARY KEY (agent_id, kb_id)
);
