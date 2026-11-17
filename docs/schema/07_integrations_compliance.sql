-- 07_integrations_compliance.sql : webhooks, suppression, consent, audit (needs 01, 03)
CREATE TABLE webhook_endpoints (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  url text NOT NULL,
  secret text NOT NULL,
  events text[] NOT NULL,        -- call.completed, call.analyzed, campaign.completed
  is_active bool NOT NULL DEFAULT true
);

CREATE TABLE webhook_deliveries (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  endpoint_id uuid NOT NULL REFERENCES webhook_endpoints(id) ON DELETE CASCADE,
  event_type text NOT NULL,
  payload jsonb NOT NULL,
  status_code int,
  attempts int NOT NULL DEFAULT 0,
  next_retry_at timestamptz,
  delivered_at timestamptz
);

CREATE TABLE suppression_list (
  org_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  phone_e164 text NOT NULL,
  reason text NOT NULL,          -- opted_out, dnd, complaint
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (org_id, phone_e164)
);

CREATE TABLE consent_logs (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id uuid NOT NULL,
  contact_id uuid REFERENCES contacts(id),
  consent_type text NOT NULL,    -- call_contact, call_recording
  granted bool NOT NULL,
  source text,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE audit_logs (
  id bigserial PRIMARY KEY,
  org_id uuid,
  user_id uuid,
  action text NOT NULL,
  entity_type text,
  entity_id text,
  metadata jsonb NOT NULL DEFAULT '{}',
  ip inet,
  created_at timestamptz NOT NULL DEFAULT now()
);
