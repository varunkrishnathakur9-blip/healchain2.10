BEGIN;

ALTER TABLE "Task"
  ADD COLUMN "finalizationClaimId" TEXT,
  ADD COLUMN "finalizationLeaseExpiresAt" TIMESTAMP(3),
  ADD COLUMN "finalizationPreviousStatus" "TaskStatus",
  ADD COLUMN "finalizationFailedAt" TIMESTAMP(3),
  ADD COLUMN "finalizationAttempts" INTEGER NOT NULL DEFAULT 0;

COMMIT;
