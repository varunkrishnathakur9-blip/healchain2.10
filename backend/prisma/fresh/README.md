# Fresh-install Prisma history

This directory is the explicit fresh-install path. It contains a copy of the canonical datamodel and a full-schema `0_baseline` migration generated from that datamodel. The legacy history in `../migrations` remains unchanged.

Use `npm run prisma:migrate:fresh` or `npx prisma migrate deploy --schema prisma/fresh/schema.prisma` only for a newly provisioned empty database. `npm run prisma:migrate` intentionally fails and requires a path choice. `npm run prisma:migrate:legacy` is disabled and fails without connecting to a database. Do not invoke the legacy CLI directly against an empty database. Existing-database migration remains blocked pending a separate approved recovery plan.

The baseline is immutable after adoption. For each future schema change:

1. Update `prisma/schema.prisma` and copy the canonical schema to `prisma/fresh/schema.prisma`; verify the files are byte-identical.
2. Review the change against both migration lineages. Add a forward migration to the fresh history. Add a compatible legacy migration only after the target legacy state and migration procedure are separately verified.
3. Test both histories in disposable PostgreSQL databases. Do not regenerate `0_baseline` or edit any applied legacy migration.
4. Run `npm run prisma:validate:fresh`, `npm run prisma:generate:fresh`, and `npm run prisma:migrate:fresh` for the fresh path. Use the schema comparison procedure in the baseline validation report.

No existing-database cutover is implemented here. The legacy history's migration ordering and recent partial-state behavior remain unresolved for existing installations.
