# HealChain Fresh-Install Baseline Validation Report

## Result

The separate Prisma fresh-install baseline was implemented and validated on a new disposable PostgreSQL database. It applied successfully, matched the current Prisma datamodel with no schema diff, and a second deployment was a no-op. Existing legacy migration SQL and its lock file were preserved byte-for-byte.

This validates the current Prisma schema on a clean local database. It does not prove the schema matches unknown objects or historical state in any existing installation. No existing database was used, no migration history was reconciled, and no production or live-chain operation occurred.

## Schema inspection

- Prisma CLI and client: `5.22.0`; provider: PostgreSQL.
- Root `backend/prisma/schema.prisma` validated successfully.
- Confirmed fields absent from legacy migration SQL but present in the canonical schema: `Task.targetAccuracy` (`Float`, required, default `0.8`), `Task.currentRound` (`Int`, required, default `1`), and `Miner.flClientUrl` (`String?`, nullable text, no default).
- The tracked migrations define three PostgreSQL enums, tables, indexes, unique constraints, and foreign keys represented by Prisma. A scan found no tracked triggers, views, procedures, custom sequences, extensions, or policies absent from Prisma. Source cannot establish whether unknown live databases contain additional objects.
- The fresh schema is byte-identical to the canonical root schema at implementation time (SHA-256 `88893430634CE6131C4F0A77444067A778C1C6B5E1E4255183D712F2DDD8E594`). The generated baseline is 6,699 bytes.

## Baseline design

The separate fresh-install path is `backend/prisma/fresh/`, with a copy of the canonical schema, its own PostgreSQL migration lock, and one full-schema migration named `0_baseline`. The legacy history remains in `backend/prisma/migrations/` and is not selected by the fresh command.

The ambiguous `prisma:migrate` command fails closed. `prisma:migrate:fresh` selects only the fresh schema. `prisma:migrate:legacy` is disabled and exits without connecting to a database. Existing-database cutover is not implemented.

Future schema changes must update the canonical and fresh schema copies together and verify byte parity. Add reviewed forward migrations to the appropriate lineages; test each in disposable PostgreSQL. Do not edit applied legacy migrations or regenerate the baseline. See [fresh-path instructions](backend/prisma/fresh/README.md).

## Files created or modified

- Created `backend/prisma/fresh/schema.prisma` (canonical schema copy).
- Created `backend/prisma/fresh/migrations/migration_lock.toml`.
- Created `backend/prisma/fresh/migrations/0_baseline/migration.sql`.
- Created `backend/prisma/fresh/README.md`.
- Created `backend/scripts/requireMigrationPath.mjs` and `backend/scripts/legacyMigrationBlocked.mjs`.
- Modified `backend/package.json` with explicit fresh validation, generation, deploy, status, and blocked migration commands.
- Created this report.

SHA-256 hashes of all 14 legacy `migration.sql` files and `backend/prisma/migrations/migration_lock.toml` were captured before and after; all were unchanged. No existing `_prisma_migrations` table was accessed or modified.

## Commands and results

All following commands ran from `backend` unless stated otherwise.

### Schema validation, generation, and baseline creation

```powershell
npx.cmd prisma validate --schema prisma\schema.prisma
npm.cmd run prisma:validate:fresh
npm.cmd run prisma:generate:fresh
npx.cmd prisma migrate diff --from-empty --to-schema-datamodel prisma\fresh\schema.prisma --script --output prisma\fresh\migrations\0_baseline\migration.sql
```

Results: root and fresh schemas valid; Prisma Client v5.22.0 generated successfully; schema-only diff exited 0 and generated the 6,699-byte baseline. No datasource was contacted during baseline generation.

### Disposable PostgreSQL deployment

PostgreSQL 18.1 was initialized under the OS temp directory and bound only to `127.0.0.1:55451`. Databases were new and task-specific. The temporary `DATABASE_URL` used local trust authentication; no password or production URL was used. The cluster and SQL check files were stopped and removed afterward.

```powershell
initdb.exe -D "$env:TEMP\healchain_fresh_baseline_pgdata" -U postgres --auth-local=trust --auth-host=trust --no-instructions
pg_ctl.exe -D "$env:TEMP\healchain_fresh_baseline_pgdata" -l "$env:TEMP\healchain_fresh_baseline_pg.log" -o "-p 55451 -h 127.0.0.1" -w start
createdb.exe -h 127.0.0.1 -p 55451 -U postgres healchain_fresh_baseline_test
npm.cmd run prisma:migrate:fresh
npx.cmd prisma migrate status --schema prisma\fresh\schema.prisma
npx.cmd prisma migrate diff --from-schema-datasource prisma\fresh\schema.prisma --to-schema-datamodel prisma\fresh\schema.prisma --exit-code
```

First deploy: one migration found; `0_baseline` applied; “All migrations have been successfully applied.” Status: “Database schema is up to date!” Schema comparison: “No difference detected.” Exit code 0.

Catalog queries found all eight expected tables (`Task`, `Miner`, `Gradient`, `Block`, `KeyDelivery`, `Verification`, `Reward`, `WalletAuthNonce`) and three enums (`TaskStatus`, `GradientStatus`, `BlockStatus`). The three explicit fields were:

| Field | PostgreSQL type | Nullable | Default |
| --- | --- | --- | --- |
| `Task.targetAccuracy` | `double precision` | no | `0.8` |
| `Task.currentRound` | `integer` | no | `1` |
| `Miner.flClientUrl` | `text` | yes | none |

Prisma's schema comparison found no differences for all model fields, types, nullability, defaults, indexes, unique constraints, or foreign keys.

### Repeat deploy and legacy-path protection

```powershell
npm.cmd run prisma:migrate:fresh
npx.cmd prisma migrate status --schema prisma\fresh\schema.prisma
npx.cmd prisma migrate diff --from-schema-datasource prisma\fresh\schema.prisma --to-schema-datamodel prisma\fresh\schema.prisma --exit-code
npm.cmd run prisma:migrate:legacy
npm.cmd run prisma:migrate
```

Second deploy: “No pending migrations to apply”; status up to date; schema diff empty. Before and after that deploy, the temporary `_prisma_migrations` table had one completed migration and one applied step, the database had eight user tables, and the user tables had zero rows. No schema or data change was observed.

The final legacy command exited 2 without a database URL; its blocked script contains no database client or Prisma migration invocation. The generic command exited 2 and required path selection. During validation, an earlier preflight guard also refused both an empty database and the baseline database; it was replaced by the unconditional block so no existing database can be altered through the package legacy entrypoint. No legacy migration was executed against an empty database.

## Evidence and remaining compatibility risks

- **Source inspection:** all legacy migration SQL, current schema, lock, package scripts, and DDL object types.
- **Schema tools:** validation and client generation passed; Prisma database-to-datamodel diff was empty.
- **Disposable PostgreSQL integration:** fresh baseline deploy, catalog checks, status, repeat deploy, schema equality, and path guards passed.
- **Not verified:** any existing installation's schema/history; database-only objects in existing databases; migration-history cutover; legacy upgrade behavior.

The legacy history is still unsuitable for fresh installation and remains blocked. A production migration cutover was not performed or tested. No production database, deployment, or live-chain operation was accessed. HealChain is not declared freeze-ready.
