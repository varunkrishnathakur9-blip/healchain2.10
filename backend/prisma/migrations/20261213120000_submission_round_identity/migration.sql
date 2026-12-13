BEGIN;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1
    FROM information_schema.columns
    WHERE table_schema = current_schema()
      AND table_name = 'Gradient'
      AND column_name = 'round'
  ) THEN
    ALTER TABLE "Gradient" ADD COLUMN "round" INTEGER;
  END IF;

  ALTER TABLE "Gradient" ALTER COLUMN "round" DROP NOT NULL;

  -- If round exists without the index, it may be the partial old migration
  -- that filled rounds from Task.currentRound. Those labels are untrusted.
  -- Successful executions create the index below, so a rerun preserves later
  -- validated non-NULL submissions.
  IF NOT EXISTS (
    SELECT 1
    FROM pg_indexes
    WHERE schemaname = current_schema()
      AND indexname = 'Gradient_taskID_minerAddress_round_key'
  ) AND EXISTS (
    SELECT 1
    FROM information_schema.columns
    WHERE table_schema = current_schema()
      AND table_name = 'Gradient'
      AND column_name = 'round'
  ) THEN
    UPDATE "Gradient"
    SET "round" = NULL
    WHERE "round" IS NOT NULL;
  END IF;
END $$;

-- PostgreSQL unique indexes permit multiple NULLs. New application inserts
-- provide a validated non-NULL round, for which this index enforces uniqueness.
CREATE UNIQUE INDEX IF NOT EXISTS "Gradient_taskID_minerAddress_round_key"
ON "Gradient"("taskID", "minerAddress", "round");

COMMIT;
