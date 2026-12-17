BEGIN;

ALTER TABLE "Task"
  ADD COLUMN IF NOT EXISTS "protocolVersion" TEXT NOT NULL DEFAULT 'nddfe_sparse_v1';

CREATE TABLE IF NOT EXISTS "NifeV2Session" (
  "id" TEXT NOT NULL,
  "taskID" TEXT NOT NULL,
  "round" INTEGER NOT NULL,
  "sessionID" TEXT NOT NULL,
  "descriptor" JSONB NOT NULL,
  "descriptorHash" TEXT NOT NULL,
  "status" TEXT NOT NULL DEFAULT 'AUTHORIZED',
  "finalManifestHash" TEXT,
  "finalManifest" JSONB,
  "functionalKeyEnvelope" TEXT,
  "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
  "updatedAt" TIMESTAMP(3) NOT NULL,
  CONSTRAINT "NifeV2Session_pkey" PRIMARY KEY ("id"),
  CONSTRAINT "NifeV2Session_taskID_fkey"
    FOREIGN KEY ("taskID") REFERENCES "Task"("taskID") ON DELETE RESTRICT ON UPDATE CASCADE
);

CREATE UNIQUE INDEX IF NOT EXISTS "NifeV2Session_sessionID_key"
  ON "NifeV2Session"("sessionID");
CREATE UNIQUE INDEX IF NOT EXISTS "NifeV2Session_taskID_round_key"
  ON "NifeV2Session"("taskID", "round");
CREATE INDEX IF NOT EXISTS "NifeV2Session_taskID_status_idx"
  ON "NifeV2Session"("taskID", "status");

CREATE TABLE IF NOT EXISTS "NifeV2Submission" (
  "id" TEXT NOT NULL,
  "taskID" TEXT NOT NULL,
  "round" INTEGER NOT NULL,
  "sessionID" TEXT NOT NULL,
  "minerAddress" TEXT NOT NULL,
  "counter" BIGINT NOT NULL,
  "manifest" JSONB NOT NULL,
  "envelope" JSONB NOT NULL,
  "signature" TEXT NOT NULL,
  "scoreCommit" TEXT NOT NULL,
  "payloadHash" TEXT NOT NULL,
  "envelopeHash" TEXT NOT NULL,
  "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT "NifeV2Submission_pkey" PRIMARY KEY ("id"),
  CONSTRAINT "NifeV2Submission_taskID_fkey"
    FOREIGN KEY ("taskID") REFERENCES "Task"("taskID") ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT "NifeV2Submission_taskID_minerAddress_fkey"
    FOREIGN KEY ("taskID", "minerAddress") REFERENCES "Miner"("taskID", "address") ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT "NifeV2Submission_sessionID_fkey"
    FOREIGN KEY ("sessionID") REFERENCES "NifeV2Session"("sessionID") ON DELETE RESTRICT ON UPDATE CASCADE
);

CREATE UNIQUE INDEX IF NOT EXISTS "NifeV2Submission_taskID_round_minerAddress_key"
  ON "NifeV2Submission"("taskID", "round", "minerAddress");
CREATE UNIQUE INDEX IF NOT EXISTS "NifeV2Submission_sessionID_minerAddress_counter_key"
  ON "NifeV2Submission"("sessionID", "minerAddress", "counter");
CREATE INDEX IF NOT EXISTS "NifeV2Submission_taskID_round_createdAt_idx"
  ON "NifeV2Submission"("taskID", "round", "createdAt");

COMMIT;
