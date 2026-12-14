-- CreateEnum
CREATE TYPE "TaskStatus" AS ENUM ('CREATED', 'OPEN', 'COMMIT_CLOSED', 'REVEAL_OPEN', 'REVEAL_CLOSED', 'AGGREGATING', 'VERIFIED', 'REWARDED', 'CANCELLED');

-- CreateEnum
CREATE TYPE "GradientStatus" AS ENUM ('COMMITTED', 'REVEALED', 'VERIFIED', 'REJECTED');

-- CreateEnum
CREATE TYPE "BlockStatus" AS ENUM ('PENDING', 'FINALIZED');

-- CreateTable
CREATE TABLE "Task" (
    "id" TEXT NOT NULL,
    "taskID" TEXT NOT NULL,
    "publisher" TEXT NOT NULL,
    "publisherPublicKey" TEXT,
    "commitHash" TEXT NOT NULL,
    "nonceTP" TEXT NOT NULL,
    "deadline" BIGINT NOT NULL,
    "status" "TaskStatus" NOT NULL DEFAULT 'CREATED',
    "dataset" TEXT NOT NULL DEFAULT 'chestxray',
    "initialModelLink" TEXT,
    "validationDataLink" TEXT,
    "aggregatorAddress" TEXT,
    "minMiners" INTEGER NOT NULL DEFAULT 3,
    "maxMiners" INTEGER NOT NULL DEFAULT 5,
    "targetAccuracy" DOUBLE PRECISION NOT NULL DEFAULT 0.8,
    "currentRound" INTEGER NOT NULL DEFAULT 1,
    "publishTx" TEXT,
    "escrowContractAddress" TEXT,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "Task_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "Miner" (
    "id" TEXT NOT NULL,
    "taskID" TEXT NOT NULL,
    "address" TEXT NOT NULL,
    "publicKey" TEXT,
    "stake" BIGINT DEFAULT 0,
    "proof" TEXT,
    "proofVerified" BOOLEAN NOT NULL DEFAULT false,
    "flClientUrl" TEXT,

    CONSTRAINT "Miner_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "Gradient" (
    "id" TEXT NOT NULL,
    "taskID" TEXT NOT NULL,
    "minerAddress" TEXT NOT NULL,
    "round" INTEGER,
    "scoreCommit" TEXT NOT NULL,
    "encryptedHash" TEXT NOT NULL,
    "ciphertext" TEXT,
    "signature" TEXT,
    "status" "GradientStatus" NOT NULL DEFAULT 'COMMITTED',
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT "Gradient_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "WalletAuthNonce" (
    "id" TEXT NOT NULL,
    "nonceHash" TEXT NOT NULL,
    "address" TEXT NOT NULL,
    "action" TEXT NOT NULL,
    "resource" TEXT NOT NULL,
    "expiresAt" TIMESTAMP(3) NOT NULL,
    "consumedAt" TIMESTAMP(3),
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT "WalletAuthNonce_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "Block" (
    "id" TEXT NOT NULL,
    "taskID" TEXT NOT NULL,
    "round" INTEGER,
    "modelHash" TEXT NOT NULL,
    "modelLink" TEXT,
    "accuracy" BIGINT NOT NULL,
    "candidateHash" TEXT,
    "participants" TEXT[] DEFAULT ARRAY[]::TEXT[],
    "scoreCommits" TEXT[] DEFAULT ARRAY[]::TEXT[],
    "aggregatorPK" TEXT,
    "signatureA" TEXT,
    "artifactHash" TEXT,
    "modelMetadata" JSONB,
    "candidateTimestamp" BIGINT,
    "status" "BlockStatus" NOT NULL DEFAULT 'PENDING',

    CONSTRAINT "Block_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "KeyDelivery" (
    "id" TEXT NOT NULL,
    "taskID" TEXT NOT NULL,
    "aggregatorAddress" TEXT NOT NULL,
    "encryptedKey" TEXT NOT NULL,
    "deliveredAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT "KeyDelivery_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "Verification" (
    "id" TEXT NOT NULL,
    "taskID" TEXT NOT NULL,
    "minerAddress" TEXT NOT NULL,
    "candidateHash" TEXT NOT NULL DEFAULT '',
    "verdict" TEXT NOT NULL,
    "reason" TEXT NOT NULL DEFAULT '',
    "message" TEXT,
    "signature" TEXT,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT "Verification_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "Reward" (
    "id" TEXT NOT NULL,
    "taskID" TEXT NOT NULL,
    "minerAddress" TEXT NOT NULL,
    "score" BIGINT NOT NULL,
    "amountETH" TEXT NOT NULL,
    "txHash" TEXT,
    "status" TEXT NOT NULL DEFAULT 'CALCULATED',
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT "Reward_pkey" PRIMARY KEY ("id")
);

-- CreateIndex
CREATE UNIQUE INDEX "Task_taskID_key" ON "Task"("taskID");

-- CreateIndex
CREATE UNIQUE INDEX "Miner_taskID_address_key" ON "Miner"("taskID", "address");

-- CreateIndex
CREATE INDEX "Gradient_taskID_minerAddress_idx" ON "Gradient"("taskID", "minerAddress");

-- CreateIndex
CREATE UNIQUE INDEX "Gradient_taskID_minerAddress_round_key" ON "Gradient"("taskID", "minerAddress", "round");

-- CreateIndex
CREATE UNIQUE INDEX "WalletAuthNonce_nonceHash_key" ON "WalletAuthNonce"("nonceHash");

-- CreateIndex
CREATE INDEX "WalletAuthNonce_address_action_resource_expiresAt_idx" ON "WalletAuthNonce"("address", "action", "resource", "expiresAt");

-- CreateIndex
CREATE UNIQUE INDEX "Block_taskID_key" ON "Block"("taskID");

-- CreateIndex
CREATE UNIQUE INDEX "KeyDelivery_taskID_aggregatorAddress_key" ON "KeyDelivery"("taskID", "aggregatorAddress");

-- CreateIndex
CREATE UNIQUE INDEX "Verification_taskID_minerAddress_candidateHash_key" ON "Verification"("taskID", "minerAddress", "candidateHash");

-- CreateIndex
CREATE INDEX "Reward_taskID_idx" ON "Reward"("taskID");

-- AddForeignKey
ALTER TABLE "Miner" ADD CONSTRAINT "Miner_taskID_fkey" FOREIGN KEY ("taskID") REFERENCES "Task"("taskID") ON DELETE RESTRICT ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "Gradient" ADD CONSTRAINT "Gradient_taskID_fkey" FOREIGN KEY ("taskID") REFERENCES "Task"("taskID") ON DELETE RESTRICT ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "Gradient" ADD CONSTRAINT "Gradient_taskID_minerAddress_fkey" FOREIGN KEY ("taskID", "minerAddress") REFERENCES "Miner"("taskID", "address") ON DELETE RESTRICT ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "Block" ADD CONSTRAINT "Block_taskID_fkey" FOREIGN KEY ("taskID") REFERENCES "Task"("taskID") ON DELETE RESTRICT ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "KeyDelivery" ADD CONSTRAINT "KeyDelivery_taskID_fkey" FOREIGN KEY ("taskID") REFERENCES "Task"("taskID") ON DELETE RESTRICT ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "Verification" ADD CONSTRAINT "Verification_taskID_fkey" FOREIGN KEY ("taskID") REFERENCES "Task"("taskID") ON DELETE RESTRICT ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "Verification" ADD CONSTRAINT "Verification_taskID_minerAddress_fkey" FOREIGN KEY ("taskID", "minerAddress") REFERENCES "Miner"("taskID", "address") ON DELETE RESTRICT ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "Reward" ADD CONSTRAINT "Reward_taskID_fkey" FOREIGN KEY ("taskID") REFERENCES "Task"("taskID") ON DELETE RESTRICT ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "Reward" ADD CONSTRAINT "Reward_taskID_minerAddress_fkey" FOREIGN KEY ("taskID", "minerAddress") REFERENCES "Miner"("taskID", "address") ON DELETE RESTRICT ON UPDATE CASCADE;
