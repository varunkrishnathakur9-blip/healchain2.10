console.error(
  "Refusing ambiguous prisma:migrate. Use prisma:migrate:fresh only for a new database. The legacy path is disabled pending a separately reviewed existing-database recovery plan."
);
process.exitCode = 2;
