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

CREATE UNIQUE INDEX "WalletAuthNonce_nonceHash_key" ON "WalletAuthNonce"("nonceHash");
CREATE INDEX "WalletAuthNonce_address_action_resource_expiresAt_idx"
    ON "WalletAuthNonce"("address", "action", "resource", "expiresAt");
