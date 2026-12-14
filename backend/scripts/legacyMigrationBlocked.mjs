console.error(
  "Refusing legacy Prisma migration: the legacy history is incomplete for fresh installs and has unresolved recovery risks. No database command was run. Use prisma:migrate:fresh only for a newly provisioned empty database; existing-database migration requires a separately reviewed recovery plan."
);
process.exitCode = 2;
