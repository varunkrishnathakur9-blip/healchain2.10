# Batch A Remediation Report

## Executive result

Tasks 1 and 2 are implemented and verified locally. Task 3 is **not complete**: the current migration chain fails on a clean database, and the recent migrations have recovery behavior that can lose valid round labels or fail on retry. I left Prisma migrations and schema unchanged because the repository does not establish which migrations have already been applied to existing databases. Rewriting those files without a controlled baseline/recovery plan could invalidate deployed migration checksums or damage data.

Batch A therefore does not meet its full completion criteria. No production database, deployment, or live-chain transaction was used.

## Findings verified against current source

### 1. Redeployment publisher authorization

`BlockPublisher` exposes owner-controlled `authorizePublisher` and `authorizedPublishers`. The redeployment script deployed a new `BlockPublisher` but did not authorize the backend publisher, so backend calls from its configured signer would be rejected by both `publishBlock` overloads.

The script now resolves `BACKEND_PUBLISHER_ADDRESS` from the explicit process environment value or the existing backend environment file, validates and checksum-normalizes it, and rejects missing, malformed, or zero addresses. An explicitly malformed value does not fall back to the file value. After deploying, it confirms the deployer remains `owner()`, authorizes the configured publisher, and reads the authorization mapping back. Existing escrow address resolution and reuse were left intact. The script was not executed.

### 2. Hardhat regression harness

The installed versions are Hardhat `3.1.0` and `@nomicfoundation/hardhat-ethers` `4.0.3`. The config imported the ethers plugin for side effects but did not register it in Hardhat 3's `plugins` array. The regression script therefore reached `hre.network.connect()` without the expected ethers network connection extension.

The config now registers the installed plugin. The regression harness now counts assertion checks and completed scenarios, making an import-only or zero-assertion run visible. The executed run completed 15 scenarios and 36 counted assertions.

### 3. Prisma migration chain and recovery

- The first migration, `20250113120000_add_min_max_miners`, alters `Task`. The later `20251222074604_add_enums` migration creates `Task`. This order cannot initialize an empty database.
- On the disposable empty database, Prisma failed at the first migration with P3018 / PostgreSQL `42P01`, `relation "Task" does not exist`. A retry returned P3009 because Prisma recorded the migration failure.
- `20261213120000_submission_round_identity` wraps its SQL in a transaction and uses a conditional index creation, but if `round` exists and the index does not, it sets **every non-NULL round to NULL**. The condition does not distinguish untrusted historical backfill from legitimate round labels. In a disposable partial-state fixture, two existing rows with rounds 1 and 2 remained present but both labels were erased. A second application after index creation succeeded, which does not undo the first run's data loss.
- PostgreSQL's unique index permits multiple NULL rounds and rejects duplicate non-NULL `(taskID, minerAddress, round)` values. The isolated constraint check confirmed that duplicate known rounds are rejected, different miners can share a round, the same miner can have a later round, and multiple NULL rows remain possible.
- `20261214120000_wallet_auth_nonce` has no explicit transaction or idempotence guards. Applying it twice failed with `relation "WalletAuthNonce" already exists`. A simulated partial state with the table already present and migration indexes absent also failed immediately on the table creation. Blindly retrying is therefore not a recovery strategy.
- A full representative pre-change schema migration was not completed: the ordered chain fails before it can reach the schema required by later migrations. The isolated partial-state fixtures test the SQL behavior of the two recent migrations, not a complete historical database upgrade.

## Changes made

- [redeploy-m6-m7-keep-escrow.mjs](contracts/scripts/redeploy-m6-m7-keep-escrow.mjs): validate configured publisher and authorize it on the newly deployed BlockPublisher while retaining the deployer as owner and reusing the existing escrow.
- [publisherConfig.mjs](contracts/scripts/publisherConfig.mjs): isolated address resolution and fail-closed validation helper.
- [redeployPublisherConfig.test.mjs](contracts/test/redeployPublisherConfig.test.mjs): four configuration regression tests.
- [hardhat.config.ts](contracts/hardhat.config.ts): register the Hardhat 3 ethers plugin.
- [SecurityRemediation.regression.ts](contracts/test/SecurityRemediation.regression.ts): count checks/scenarios and report their totals.
- [batch_A_remediation_report.md](batch_A_remediation_report.md): this report.

No Prisma migration, schema, or migration-history file was changed. Pre-existing untracked `T1Report.md` and `integrated_M6_post_remediation_audit.md` were preserved.

## Commands executed and results

### Contract deployment configuration tests

Working directory: `contracts`

```powershell
node --test test/redeployPublisherConfig.test.mjs
```

Result: 4 tests passed, 0 failed. Covered explicit address normalization, backend-file fallback, missing/malformed/zero rejection, and fail-closed handling of a malformed explicit value.

### Solidity security regression harness

Working directory: `contracts`

```powershell
npx.cmd hardhat run test/SecurityRemediation.regression.ts
```

Result: exit 0; 15 scenarios and 36 counted assertions passed. Coverage included zero-address grant rejection, owner-only grant/revoke, both unauthorized publication overloads, revoked publisher rejection, successful authorized publication and escrow `PUBLISHED`, duplicate accuracy reveal and unchanged deadline, refund rejection after publication, score reveal and reward distribution to `COMPLETED`, pre-publication refund, and atomic rollback after failed publication handoff.

No deployment script or blockchain deployment was run. Hardhat assertions used the local simulated network.

### Disposable PostgreSQL checks

The locally installed tools reported PostgreSQL `18.1`. A new cluster was initialized under the OS temp directory and bound only to `127.0.0.1:55449`; disposable databases were created there. The project `.env` was not used to select the database: the migration command received an explicit temporary `DATABASE_URL`.

The relevant commands were:

```powershell
initdb.exe -D "$env:TEMP\healchain_batcha_pgdata" -U postgres --auth-local=trust --auth-host=trust --no-instructions
pg_ctl.exe -D "$env:TEMP\healchain_batcha_pgdata" -l "$env:TEMP\healchain_batcha_pg.log" -o "-p 55449 -h 127.0.0.1" -w start
createdb.exe -h 127.0.0.1 -p 55449 -U postgres healchain_batcha_empty
$env:DATABASE_URL = 'postgresql://postgres@127.0.0.1:55449/healchain_batcha_empty?schema=public'
npx.cmd prisma migrate deploy
```

Result: migration failed at `20250113120000_add_min_max_miners` because `Task` did not exist (P3018). Repeating `prisma migrate deploy` returned P3009 for the failed migration.

On isolated synthetic fixtures, the Step 5A SQL was applied to existing Gradient rows with valid rounds 1 and 2. Query result after application: `rows=2`, `nonnull_rounds=0`, `null_rounds=2`. Reapplying after its unique index existed succeeded. A follow-up uniqueness check produced `total_rows=7`, `labeled_rows=3`, `legacy_null_rows=4`; a duplicate non-NULL tuple raised `unique_violation`, while another miner in the same round, a later round for the same miner, and multiple NULL rows were accepted.

The Step 5B SQL succeeded once on an empty synthetic database. A second application exited 3 with `relation "WalletAuthNonce" already exists`. A simulated partial state with the table present but indexes absent also exited 3 at `CREATE TABLE`.

These are **disposable-database integration observations**, not a complete migration-chain pass. The empty-install test failed, and the representative full upgrade could not proceed past the ordering defect.

### Diff hygiene

```powershell
git -c safe.directory=C:/repos/healchain diff --check
```

Result: passed with no whitespace errors. Git required a per-command safe-directory override because the workspace owner SID differs from the sandbox process; no global Git config was changed.

## Migration compatibility implications and safe recovery requirement

Do not edit or resolve existing production migration history based only on this report. Before changing the migration lineage, the database owner must identify each database's state from a backup and read-only inspection of `_prisma_migrations`, actual tables/indexes, duplicate rows, and the provenance of non-NULL round values.

The required controlled process is:

1. Establish whether each target is pre-migration, partially migrated, or has recorded either recent migration as applied/failed. Preserve a restorable backup before any repair.
2. For existing databases, reconcile the actual schema and migration records without deleting Gradient rows, overwriting known rounds, or blindly marking migrations applied/rolled back. Recover unknown round provenance as unknown; only restore labels from an authoritative backup/source.
3. For a partially applied Step 5A state, inspect the existing `round` values and unique index before any rerun. Do not rerun the current SQL where the index is absent if those labels may be valid: the observed SQL sets them all to NULL.
4. For a partially applied Step 5B state, inspect the table and both indexes. The current migration cannot be safely retried when the table exists; complete or reconcile the missing objects under a reviewed, database-specific procedure, then reconcile migration history according to Prisma's supported workflow.
5. For clean installs, first agree on a versioned baseline/lineage that creates the schema in dependency order. Because `20250113120000_add_min_max_miners` may already be checksum-recorded on existing installations, changing it in place is not a safe universal repair. Validate the chosen baseline against a clean disposable database and a copy of each supported pre-change schema before release.

No concrete production recovery commands are prescribed here: the current repository does not contain the target database's migration state, data provenance, or backup, and no production database was accessed. A database-specific plan is required before migration changes can safely be completed.

## Evidence classification and limitations

- **Source inspection:** deployment script, BlockPublisher authorization API, Hardhat config/plugin version, regression harness, Prisma schema, and all 14 migration filenames/SQL reviewed.
- **Unit tests:** four publisher configuration tests passed.
- **Local simulated-chain integration:** 15 Hardhat regression scenarios / 36 assertions passed; no live chain.
- **Disposable database:** PostgreSQL 18.1 reproduced the clean-install failure, Prisma failed-migration retry behavior, Step 5A round-label loss, index semantics, and Step 5B repeat/partial-state failures.
- **Not verified:** any production database's migration status; migration recovery on an actual pre-change database; a repaired fresh-install chain; deployment behavior against a configured chain; backend signer address on a deployment.

## Remaining risks and completion status

- The contract redeployment path will authorize only the explicitly configured nonzero publisher address, but the script still requires an operator to configure and review that address before any future deployment.
- The Hardhat regression harness now executes the security checks locally, but it does not establish deployed-contract behavior.
- The migration chain is still broken for fresh installs, and existing partial-state migrations are not safely retryable in all observed states. Batch A is **not complete** until a reviewed baseline/controlled recovery design is implemented and validated on disposable empty and representative databases.
- No production database, deployment, or live-chain transaction was used.
