-- 03_telephony_contacts.sql : telephony accounts, phone numbers, contacts (needs 01, 02)
CREATE TABLE telephony_accounts (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id uuid REFERENCES organizations(id),   -- NULL = platform-owned account
  provider text NOT NULL CHECK (provider IN ('exotel','plivo','twilio')),
  credentials_encrypted bytea NOT NULL,
  status text NOT NULL DEFAULT 'active'
);

CREATE TABLE phone_numbers (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id uuid NOT NULL REFERENCES organizations(id),
  telephony_account_id uuid NOT NULL REFERENCES telephony_accounts(id),
  e164 text UNIQUE NOT NULL,
  provider_ref text,
  number_type text NOT NULL DEFAULT 'service',  -- service, promotional
  inbound_agent_id uuid REFERENCES agents(id),
  status text NOT NULL DEFAULT 'active',
  monthly_cost_paise int NOT NULL DEFAULT 0,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE contact_lists (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  name text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE contacts (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  list_id uuid NOT NULL REFERENCES contact_lists(id) ON DELETE CASCADE,
  phone_e164 text NOT NULL,
  name text,
  email text,
  preferred_language text,
  custom_fields jsonb NOT NULL DEFAULT '{}',   -- used as prompt variables
  dnd_status text NOT NULL DEFAULT 'unknown',  -- unknown, clear, registered
  opted_out_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (list_id, phone_e164)
);
