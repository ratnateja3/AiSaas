-- 06_billing.sql : wallets, usage, subscriptions, invoices (needs 01, 05)
CREATE TABLE wallets (
  org_id uuid PRIMARY KEY REFERENCES organizations(id),
  balance_paise bigint NOT NULL DEFAULT 0,
  low_balance_threshold_paise bigint NOT NULL DEFAULT 10000
);

CREATE TABLE wallet_transactions (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id uuid NOT NULL REFERENCES organizations(id),
  type text NOT NULL CHECK (type IN ('credit','debit')),
  amount_paise bigint NOT NULL,
  balance_after_paise bigint NOT NULL,
  reference_type text,           -- payment, call, adjustment, refund
  reference_id text,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE usage_records (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id uuid NOT NULL,
  call_id uuid REFERENCES calls(id),
  metric text NOT NULL,          -- telephony_seconds, stt_seconds, tts_chars, llm_tokens
  quantity numeric NOT NULL,
  cost_paise int NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE subscriptions (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id uuid NOT NULL REFERENCES organizations(id),
  plan_id uuid NOT NULL REFERENCES plans(id),
  status text NOT NULL,          -- active, past_due, cancelled
  current_period_start timestamptz,
  current_period_end timestamptz,
  payment_provider_ref text
);

CREATE TABLE invoices (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id uuid NOT NULL REFERENCES organizations(id),
  period_start date,
  period_end date,
  amount_paise bigint NOT NULL,
  gst_paise bigint NOT NULL DEFAULT 0,
  status text NOT NULL DEFAULT 'draft',  -- draft, issued, paid
  pdf_storage_key text,
  created_at timestamptz NOT NULL DEFAULT now()
);
