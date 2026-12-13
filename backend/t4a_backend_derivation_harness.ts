import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { Wallet } from "ethers";
import { prisma } from "./src/config/database.config.js";
import { deriveFunctionalEncryptionKey } from "./src/crypto/keyDerivation.js";

const inputPath = path.join(os.tmpdir(), "healchain_t4a_dense_fixture.json");
const outputPath = path.join(os.tmpdir(), "healchain_t4a_derivation_fixture.json");
const fixture = JSON.parse(fs.readFileSync(inputPath, "utf8"));
const walletFor = (scalar: number) => new Wallet(`0x${scalar.toString(16).padStart(64, "0")}`);
const publisher = walletFor(1);
const minerWallets = [walletFor(2), walletFor(3), walletFor(4)];
const task = {
  taskID: fixture.taskID,
  publisher: publisher.address,
  nonceTP: fixture.nonceTP,
  miners: fixture.minerPublicKeys.map((publicKey: string, index: number) => ({
    address: minerWallets[index].address,
    publicKey,
  })),
};

// Isolate the real derivation function from PostgreSQL by stubbing only its
// metadata read. The derivation implementation itself is not replaced.
(prisma.task as any).findUnique = async ({ where }: { where: { taskID: string } }) =>
  where.taskID === fixture.taskID ? task : null;

const scalar = await deriveFunctionalEncryptionKey(fixture.taskID);
fs.writeFileSync(
  outputPath,
  JSON.stringify({ ...fixture, publisherAddress: publisher.address, backendSkFE: scalar.toString() }),
  "utf8",
);
console.log("backend_derivation_module=", new URL("./src/crypto/keyDerivation.ts", import.meta.url).pathname);
console.log("backend_scalar_decimal=", scalar.toString());
console.log("publisher_address=", publisher.address);
console.log("miner_metadata_keys=", task.miners.length);
console.log("fixture=", outputPath);
await prisma.$disconnect();
