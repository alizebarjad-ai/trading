# Production rollout runbook: migration 0019 (gold asset class)

Status: **PREPARATION ONLY**. This document does not authorize a production migration, deployment, or live trading.

## 1. Scope and release gates

This release adds `gold` to the accepted asset-class constraints for `market_data.instruments` and `strategy.strategies`. It does not provide a validated gold transaction-cost model and does not enable execution for `XAU-USD`.

Do not proceed to production until all gates below are explicitly satisfied:

- [ ] The release commit and PR have been reviewed and approved.
- [ ] A fresh, encrypted, off-database backup has been created and its checksum recorded.
- [ ] A restore drill into a separate, isolated database has completed successfully.
- [ ] The exact production target (Neon project, branch, endpoint, database, and host) has been independently verified.
- [ ] The migration chain has been tested against a production-equivalent empty database and its resulting schema has been inspected.
- [ ] A maintenance window, operator, approver, and stop/rollback decision owner have been recorded.
- [ ] Application deployment compatibility with the expanded CHECK constraints has been verified.

The production AAT database was observed as having no application schemas/tables at the time of the pre-release read-only inspection. Re-run the inventory immediately before release; never rely on a historical observation.

## 2. Important migration-chain behavior

### Fresh database requirement

The migration chain is a bootstrap sequence, not a general-purpose reconciliation tool for arbitrary pre-existing schemas. In particular:

- `0001_phase0` creates core schemas and tables. It is not safe to run against a partially initialized database containing conflicting application objects.
- `0003_feature_values_timeframe` deletes all rows from `feature_store.feature_values` before changing its primary key and timeframe column. Its downgrade also deletes those rows.
- `0001_phase0` downgrade drops the initial application tables and schemas.
- Other historical downgrades may also remove application data.

**Never use `alembic downgrade` as the production rollback procedure.** Recovery is by restoring the verified pre-release backup or a provider snapshot into a controlled target, then switching the application back only after validation.

## 3. Preflight: verify target without exposing credentials

Use a dedicated release shell/session. Do not paste connection strings, passwords, tokens, or credential-bearing command output into tickets, chat, or CI logs.

Set the migration safety variables from the approved production connection details using a secret manager or hidden prompt:

- `AAT_MIGRATION_DATABASE_URL`
- `AAT_MIGRATION_EXPECTED_HOST`
- `AAT_MIGRATION_EXPECTED_DATABASE`

The expected host and database must be independently checked against the Neon console. The migration environment validates these values as a guardrail; it does not replace human verification.

Before any write, confirm all of the following from the provider console and a read-only SQL session:

1. Project ID and organization.
2. Branch ID and branch name.
3. Compute endpoint ID and hostname.
4. Database name and role.
5. Current Alembic revision, if the application migration table exists.
6. Application schemas, tables, row counts, extensions, and TimescaleDB hypertables.

Stop if the endpoint or database differs from the approved release record, if the Alembic revision is unexpected, or if an unreviewed application schema/table is present.

## 4. Backup and restore drill

1. Create a Neon provider snapshot/restore point immediately before the maintenance window.
2. Also create a logical PostgreSQL backup in custom format, stored encrypted outside the database provider and outside the application host.
3. Record UTC timestamp, project/branch/database identifiers, backup object location, file size, and SHA-256 checksum. Do not record credentials.
4. Verify the archive can be listed with `pg_restore --list`.
5. Restore the archive into a separate, isolated disposable database with no application traffic.
6. Verify schema inventory, critical table counts, constraints, indexes, extensions, and representative application queries.
7. Record the restore duration and the operator/approver sign-off.

Example commands (run only after setting a credential-safe `DATABASE_URL`; do not echo it):

```bash
pg_dump --format=custom --no-owner --no-acl --file="$BACKUP_FILE" "$DATABASE_URL"
pg_restore --list "$BACKUP_FILE" > /dev/null
sha256sum "$BACKUP_FILE"
```

A successful dump or archive listing is not a restore drill. Do not pass the gate until an isolated restore has been verified.

## 5. Migration rehearsal

Use a disposable database matching the production PostgreSQL major version and required extensions. Do not rehearse by writing to production.

1. Start from a genuinely empty database with the same extension availability and permissions.
2. Set the migration URL and expected host/database guard variables to that disposable target.
3. Run the full migration chain to head using the repository's Alembic configuration.
4. Confirm Alembic reports revision `0019_gold_asset_class`.
5. Inspect both CHECK constraints and confirm `gold` is accepted while unrelated invalid values are rejected.
6. Verify all expected schemas, tables, indexes, foreign keys, TimescaleDB hypertables, and extension state.
7. Run the database schema integration tests against the rehearsal database.
8. Capture the migration logs with secrets redacted and record total runtime.

Do not infer success solely from the Alembic exit code. Compare the resulting schema with the approved schema documentation and inspect migration side effects.

## 6. Production execution sequence (approval required)

Only after every gate in section 1 is signed off:

1. Announce the maintenance window and pause all application writers, workers, schedulers, and trading execution services.
2. Reconfirm target identifiers and take the final provider snapshot and logical backup.
3. Re-run the read-only inventory and confirm the database has not drifted since preflight.
4. Run Alembic upgrade to head exactly once from the approved release commit, using the explicit guarded production URL. Do not run ad hoc SQL to imitate the migration.
5. Verify the Alembic revision is `0019_gold_asset_class`.
6. Verify the two asset-class CHECK constraints include `gold`.
7. Run read-only application smoke tests and database schema tests with a production-safe test plan. Do not insert synthetic trading orders or enable execution.
8. Resume non-trading application services first; observe errors, database load, and logs.
9. Keep order execution disabled for gold. Resume other services only after the release owner approves.

Stop immediately on an unexpected schema difference, migration error, failed smoke test, unexpected data mutation, or degraded database health. Do not attempt a downgrade.

## 7. Recovery procedure

If the migration or post-migration validation fails:

1. Keep all application writers and trading execution stopped.
2. Preserve logs and the failed database state for diagnosis; do not make further schema changes.
3. Restore the verified pre-release snapshot/backup into a separate recovery branch/database.
4. Validate the restored database before directing any application traffic to it.
5. Switch application configuration to the recovered target only with release-owner approval.
6. Reconcile any writes that may have occurred after the backup before reopening services.
7. Document the incident and update this runbook before retrying.

Never drop schemas, delete migration history, use `stamp` to conceal a failed migration, or downgrade through the historical destructive migrations as an improvised recovery.

## 8. Gold-specific operational controls

The migration only makes `gold` a valid database asset-class value. It does **not** establish that a gold strategy is economically testable or executable.

- Gold backtests remain blocked until spread, commission, slippage, financing/swap where applicable, quote conventions, and contract units are sourced and validated.
- Forexer MT5 `XAU-USD` remains `tradable = false` with an empty capability set until the Forexer MT5 execution adapter, account permissions, market sessions, margin rules, order types, tick/lot increments, commission, financing, and risk controls are independently verified. Imported Forexer metadata currently records contract size 100 oz, volume step/minimum 0.01 lots, maximum 50 lots, and tick size 0.01; commission is unknown and the imported specification/cost records are unverified.
- Do not create placeholder cost assumptions or enable order capabilities to make tests pass.
- A separate reviewed change, with broker evidence, a working Forexer MT5 execution adapter, verified costs, and dedicated tests, is required to enable gold execution.

## 9. Release record

Complete this section during an approved release:

| Field | Value |
|---|---|
| Release commit | |
| PR / approval reference | |
| Neon project / branch / endpoint | |
| Database / PostgreSQL version | |
| Pre-release Alembic revision | |
| Post-release Alembic revision | |
| Snapshot identifier / timestamp (UTC) | |
| Logical backup location / SHA-256 | |
| Restore drill evidence / duration | |
| Migration start / end (UTC) | |
| Smoke-test result | |
| Operator / approver | |
| Decision and incident reference | |


## 10. Pre-release provider branch rehearsal record (2026-12-29)

A non-production rehearsal was performed using Neon branches cloned from the AAT production branch:

- Source: production branch `br-bitter-hat-bh62ulov` (read-only; no writes performed).
- First isolated clone: `aat-production-restore-drill-20261229` (`br-delicate-star-bh2fmlno`).
- Second-generation recovery clone: `aat-production-restore-drill-clone-20261229` (`br-ancient-silence-bh2un1d5`).
- The second clone was provisioned with a separate 0.25 CU compute endpoint and opened successfully.
- Both clones reported PostgreSQL 18.7 and the same nine `neon_auth` tables. No AAT application tables or application schemas were present.
- The second clone exposed only `neon_auth` and `public` as non-system schemas; its extension inventory contained `plpgsql`.

This verifies that Neon provider branch cloning from the production branch and a second-generation clone can provision and expose the expected database metadata. It is **not** a logical `pg_dump` / `pg_restore` test, does not verify off-provider backup integrity, and does not satisfy the logical-backup restore gate in section 1. Do not mark the backup/restore release gate complete based on this rehearsal alone.

The rehearsal created no writes to the production branch. The two disposable branches and their compute resources are retained for inspection and should be deleted after their evidence has been recorded and the release owner approves cleanup.
