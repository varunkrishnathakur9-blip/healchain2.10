# HealChain Migration Strategy and Recovery Design

**Scope:** Read-only source review. No database connection, migration, or source/schema/history/configuration change was made. Proposed commands below were not executed.

## 1. Assessment

The repository proves the migration defects but cannot establish any particular existing database's recovery state. No `_prisma_migrations` records, target schema, backup, or authoritative provenance for Gradient rounds were inspected. The Batch A database was disposable and is not evidence about an installation.

Confirmed issues:

- The first tracked migration alters `Task`, but the next migration is the one that creates `Task`; the history cannot initialize an empty database.
- Step 5A can set every non-NULL `Gradient.round` to NULL if the column exists and its named unique index does not. That can erase valid labels.
- Step 5B creates a table and indexes without an explicit transaction or retry guards. Interruption can leave a partial object set, and a rerun begins with a failing `CREATE TABLE`.
- The current Prisma schema contains `Task.targetAccuracy`, `Task.currentRound`, and `Miner.flClientUrl`, but no tracked migration adds these columns. Fixing only the first migration order still would not reproduce the current schema.

**No safe production recovery can be declared from source alone.** Stop migration deployment to an existing database until its history, schema, data, and backup are inventoried.

## 2. Evidence and history status

Inspected `AGENTS.md`, `batch_A_remediation_report.md`, `intrgration_consistency_auditReport.md`, migration-relevant context in `T1Report.md`, all 14 migration SQL files, `schema.prisma`, `migration_lock.toml`, and `backend/package.json`. No separate Step 5A/5B report was found. Installed Prisma CLI and client are 5.22.0; provider is PostgreSQL. No environment file or credential was read.

The repository does not say which migrations have been applied in existing installations. Any legacy migration may be applied; the December 2026 migrations may be pending, applied, failed, or partial. Migration files alone are not deployment history.

## 3. Dependency map (lexical order)

| Migration | DDL/dependency |
| --- | --- |
| `20250113120000_add_min_max_miners` | Adds min/max miner columns to `Task`; requires `Task` before this tracked sequence. |
| `20251222074604_add_enums` | Creates TaskStatus/GradientStatus/BlockStatus, then Task, Miner, Gradient, Block; creates task/miner/gradient indexes and FKs. Gradient's composite FK depends on unique Miner `(taskID,address)`. It creates Task too late for migration 1. |
| `20251231064627_add_dataset_field` | Adds Task.dataset/default. |
| `20260103141324_varun` | Adds Miner publicKey/stake and Task aggregatorAddress; creates KeyDelivery, Verification, Reward; creates their indexes/FKs to Task/Miner. |
| `20260103154436_add_initial_model_link` | Adds Task.initialModelLink. |
| `20260103160320_add_miner_proof_verification` | Adds Miner proof/proofVerified. |
| `20260108114121_add_escrow_contract_address` | Adds Task.escrowContractAddress. |
| `20260111124145_add_ciphertext_to_gradient` | Adds nullable Gradient ciphertext/signature and createdAt default; its warning text says required ciphertext, inconsistent with the SQL. |
| `20260310190000_add_publisher_public_key` | Adds Task.publisherPublicKey. |
| `20260322213000_add_validation_data_link` | Adds Task.validationDataLink. |
| `20260323150000_add_block_candidate_metadata` | Adds candidate metadata to Block. |
| `20260323163000_strict_m5_feedback` | Adds Block.round and Verification metadata; replaces task/miner uniqueness with task/miner/candidate uniqueness, which can fail on duplicate data. |
| `20261213120000_submission_round_identity` | Adds nullable Gradient.round if absent, conditionally updates it, and creates unique `(taskID,minerAddress,round)`. PostgreSQL permits multiple NULLs. |
| `20261214120000_wallet_auth_nonce` | Creates WalletAuthNonce, unique nonceHash index, and address/action/resource/expiry index. |

## 4. Root causes and compatibility

The first migration assumes an untracked pre-existing schema; a later migration creates the table it alters. A later migration cannot repair this because Prisma stops at the first failure.

Step 5A's explicit `BEGIN`/`COMMIT` makes its SQL transaction-scoped in PostgreSQL. A failure before commit should roll back its DDL/update, but a failed Prisma history row can remain; a connection loss after commit but before success recording can leave the schema fully applied. Inspect both database objects and migration history. Its update is unsafe whenever `round` exists without the named index: it cannot distinguish old unknown values from valid newer labels. Never infer historical rounds from `Task.currentRound`.

Step 5B has no explicit transaction. DDL can leave the table and zero/one/two indexes after interruption. Because the first statement is `CREATE TABLE`, a blind rerun fails if the table remains. Never drop it to make retry pass; it may contain nonce records.

Prisma's migration directory and `_prisma_migrations` checksums/history are separate from actual schema state. Equivalent tables do not prove identical applied SQL or data effects, and a matching checksum does not prove the live schema/data is correct. Preserve applied migration bytes. Prisma documents the migration-history/checksum relationship and warns against editing/deleting applied migrations ([migration histories](https://www.prisma.io/docs/orm/v6/prisma-migrate/understanding-prisma-migrate/migration-histories)).

## 5. Fresh-install recommendation

**Recommended direction: a staged baseline lineage, with legacy history retained unchanged.** Do not timestamp-shuffle or edit old migrations. Do not put a full current-schema baseline before the old migrations in one active history and then replay all of them: table/column creation will conflict. Create a reviewed baseline from the reconciled canonical schema and an explicit clean-install migration entrypoint. Keep existing installations on a separately controlled legacy path until each is inventoried and migrated. While paths are separate, every schema change must be checked against both, or deployment must pause until a tested history cutover is approved.

This is a design recommendation, not an implemented path. A second Prisma schema/migrations path requires deliberate `--schema` selection and schema-parity checks. The exact transition from existing `_prisma_migrations` rows to a baseline was not tested, so no single path can be certified safe for deployed databases yet.

Prisma documents generating a baseline from an empty datamodel and using `migrate resolve --applied` only when a database already matches it; failed migrations can be marked rolled back or applied after manual reconciliation ([baselining](https://www.prisma.io/docs/orm/v6/prisma-migrate/workflows/baselining), [patching and hotfixing](https://www.prisma.io/docs/orm/v6/prisma-migrate/workflows/patching-and-hotfixing)). Those docs are v6; this repository uses 5.22.0, so validate behavior with that CLI on disposable PostgreSQL first.

Proposed clean-install steps: reconcile current schema; generate and review a baseline; apply it only through the clean-install history on an empty disposable database; compare all tables, enums, defaults, indexes and FKs; run deploy again and assert no changes. Do not run the legacy sequence against an empty database. `schema.prisma`-based baseline generation must include the missing current-schema fields, and any database-only objects need separate review.

Proposed command template (not executed; `prisma\fresh\schema.prisma` does not exist):

```powershell
Set-Location C:\repos\healchain\backend
npx.cmd prisma migrate diff --from-empty --to-schema-datamodel prisma\schema.prisma --script --output prisma\fresh\migrations\0_baseline\migration.sql
npx.cmd prisma migrate deploy --schema prisma\fresh\schema.prisma
npx.cmd prisma migrate status --schema prisma\fresh\schema.prisma
```

Local Prisma 5.22 `migrate diff --help` confirmed these flags. No datasource was contacted and no SQL was generated.

## 6. Existing database recovery matrices

First take/verify a restorable backup and collect read-only `migrate status`, `_prisma_migrations` rows (name, checksum, start/finish/rollback times, logs), table/column/index definitions, duplicate groups, and a row-level Gradient before-image. Never print the connection URL. Example SQL:

```sql
SELECT migration_name, checksum, started_at, finished_at, rolled_back_at, logs
FROM "_prisma_migrations" ORDER BY started_at, migration_name;
SELECT indexname, indexdef FROM pg_indexes
WHERE schemaname = current_schema() AND tablename IN ('Gradient','WalletAuthNonce');
SELECT "id", "taskID", "minerAddress", "round", "status", "createdAt"
FROM "Gradient" ORDER BY "id";
```

### `20261213120000_submission_round_identity`

| State | Procedure |
| --- | --- |
| Not applied, round column absent | Verify expected Gradient shape; validate the add-column/index path on a representative disposable upgrade first. Existing rows should remain NULL. |
| Not applied, round column present | Treat as partial/manual. Inventory every label; do not run current SQL because it may NULL all non-NULL values. |
| Fully applied and recorded | Verify nullable integer column, exact unique index, and row-level labels; do not rerun or rewrite history. |
| Failed and recorded | Inspect logs and whether transaction committed. Mark rolled back only if no effects remain or rollback is verified; mark applied only if all schema/data effects are complete and verified. |
| Partial, index absent | Stop before retry. Preserve every row and known label. Duplicate known tuples block uniqueness; no automatic nulling, deletion, or deduplication. |
| Schema present, history inconsistent | Compare exact objects, duplicates and labels; use supported resolution only after exact state is proven. Never edit `_prisma_migrations` directly. |

If labels were actually erased, recover only from authoritative source/backup. If unavailable, they remain unknown; do not reconstruct from currentRound.

### `20261214120000_wallet_auth_nonce`

| State | Procedure |
| --- | --- |
| Not applied, no objects | Verify no name collision; apply only after corrected/reviewed transaction and recovery plan is tested. |
| Fully applied and recorded | Verify exact columns, primary key, unique nonceHash index and lookup index; do not replay. |
| Failed, no objects remain | Fix cause; resolve rolled back only after confirming no table/index/data remains. |
| Failed/partial, table exists | Do not rerun. Inspect columns, constraints, rows, duplicate hashes and each index definition; preserve rows and add only missing verified objects via reviewed repair. |
| Table plus some indexes | Validate definitions, not names. Duplicate hashes block unique-index creation; preserve records and stop for a reviewed disposition. |
| Schema/history inconsistent | Reconcile only after exact equivalence is established. Test `migrate resolve --applied` for this exact Prisma 5.22 state on disposable PostgreSQL. |

`migrate resolve` records migration state; it does not execute SQL or validate data. These proposed commands are mutually exclusive and must follow backup/inventory:

```powershell
# Only if a failed migration has no remaining effects or was fully rolled back:
npx.cmd prisma migrate resolve --rolled-back 20261213120000_submission_round_identity
# Only if every statement/data effect is already present and verified:
npx.cmd prisma migrate resolve --applied 20261213120000_submission_round_identity
# After resolving the cause and reviewing the target:
npx.cmd prisma migrate deploy
```

Use the corresponding `20261214120000_wallet_auth_nonce` name for Step 5B. Do not execute these templates on an uninspected database.

## 7. Disposable PostgreSQL validation matrix

Proposed only; not run in this read-only task. Use isolated PostgreSQL databases, Prisma 5.22, synthetic data, and before/after row-level snapshots.

| Scenario | Expected assertions |
| --- | --- |
| Empty install | Baseline applies; all schema matches the reconciled contract; status current; second deploy is a no-op; old migrations are not replayed. |
| Representative pre-change install | Upgrade supported schema/history; preserve Gradient IDs/counts/known labels and other task/miner rows; assign no inferred rounds. |
| Valid round labels | Every label remains unchanged; index created only if keys satisfy uniqueness. |
| Duplicate task/miner/round | Migration fails closed; originals/labels unchanged; no nulling/deletion/deduplication. |
| Multiple legacy NULL rounds | Rows remain; NULLs remain; unique index permits them; current-round reads exclude them; known rounds remain unique. |
| Valid uniqueness | Same task/miner/round duplicate rejected; different miner same round and same miner later round accepted. |
| Nonce table only / one index missing | Preserve rows; validate present definitions; create only truly missing objects; repeat recovery no-op. |
| Wrong same-name index | Fail closed; do not assume `IF NOT EXISTS` proves definition. |
| Duplicate nonceHash | Unique index fails without deleting/rewriting rows. |
| Interrupt Step 5B after table or each index | Record exact objects/history; recovery preserves rows and completes/reconciles without blind replay. |
| Interrupt Step 5A before commit / simulate history failure after commit | Before-commit SQL effects roll back; post-commit state is recognized as complete before resolution; labels unchanged. |
| Repeated deployment | First deploy applies pending work; second changes neither schema nor data. Distinguish Prisma skip of a recorded migration from raw SQL replay. |
| Checksum | Compare DB checksum to tracked bytes; altered disposable copy is detected; restore original source, never edit stored checksum. |

For each case compare row IDs, task/miner keys, round labels, status/timestamps and counts. Also ensure no WalletAuthNonce record is lost.

## 8. Risks and unresolved assumptions

- Actual per-installation migration history/schema is unknown.
- Legacy SQL omits `targetAccuracy`, `currentRound`, and `flClientUrl`.
- Cutover behavior with existing `_prisma_migrations` rows and archived migration directories is untested.
- A split history requires deliberate selection and dual-history CI for later schema changes.
- Existing Verification, Gradient, or nonce duplicates may prevent unique indexes.
- Test transaction behavior with Prisma's actual migration runner as well as SQL fault injection.
- Prisma workflow references are v6; project is 5.22.0. CLI help was inspected, but no database behavior was exercised here.

## 9. Proposed operator command inventory (not executed)

Templates only; select one explicitly approved nonproduction database and keep its URL out of logs/history. The alternate schema path below is not present yet.

```powershell
Set-Location C:\repos\healchain\backend
npx.cmd prisma migrate status
npx.cmd prisma migrate diff --from-empty --to-schema-datamodel prisma\schema.prisma --script --output prisma\fresh\migrations\0_baseline\migration.sql
npx.cmd prisma migrate deploy --schema prisma\fresh\schema.prisma
npx.cmd prisma migrate status --schema prisma\fresh\schema.prisma
npx.cmd prisma migrate resolve --rolled-back 20261214120000_wallet_auth_nonce
npx.cmd prisma migrate resolve --applied 20261214120000_wallet_auth_nonce
npx.cmd prisma migrate deploy
```

Do not run the templates until baseline layout, per-database history, backup, cutover, and recovery tests have been reviewed. `--rolled-back` and `--applied` are alternatives chosen from verified state, not consecutive steps.

## 10. Final assessment

Source inspection rules out a timestamp shuffle or in-place edit as a safe universal repair. It does not establish a safe recovery for any particular existing database. A staged baseline/legacy-history separation is the safest direction to validate next; Step 5A/5B recovery must be selected per database after read-only inventory and backup.

This report does not begin Batch B, change migration state, or declare HealChain freeze-ready.
