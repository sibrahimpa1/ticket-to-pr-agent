"""The service layer every product here shares: a SQLite store (Postgres-ready schema), background
jobs with retries and idempotency keys, a hash-chained audit log, roles, structured logs and
integration adapters with mocks. Standard library only, so the offline demo and CI need nothing."""
