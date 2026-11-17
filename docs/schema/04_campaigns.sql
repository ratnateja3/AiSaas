-- 04_campaigns.sql : outbound campaigns (needs 01, 02, 03)
CREATE TABLE campaigns (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  name text NOT NULL,
  agent_id uuid NOT NULL REFERENCES agents(id),
  from_number_id uuid NOT NULL REFERENCES phone_numbers(id),
  list_id uuid NOT NULL REFERENCES contact_lists(id),
  status text NOT NULL DEFAULT 'draft',  -- draft, scheduled, running, paused, completed, cancelled
  start_at timestamptz,
  calling_window_start time NOT NULL DEFAULT '09:00',
  calling_window_end time NOT NULL DEFAULT '19:00',
  timezone text NOT NULL DEFAULT 'Asia/Kolkata',
  max_concurrent int NOT NULL DEFAULT 3,
  max_attempts int NOT NULL DEFAULT 2,
  retry_delay_minutes int NOT NULL DEFAULT 120,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE campaign_contacts (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  campaign_id uuid NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
  contact_id uuid NOT NULL REFERENCES contacts(id),
  org_id uuid NOT NULL,
  status text NOT NULL DEFAULT 'pending',  -- pending, in_progress, completed, failed, skipped
  attempts int NOT NULL DEFAULT 0,
  next_attempt_at timestamptz,
  last_call_id uuid,
  UNIQUE (campaign_id, contact_id)
);
CREATE INDEX ON campaign_contacts (campaign_id, status, next_attempt_at);
