import { defineConfig } from "hardhat/config";
import hardhatEthers from "@nomicfoundation/hardhat-ethers";

export default defineConfig({
  plugins: [hardhatEthers],
  paths: { sources: "./src", tests: "./test", cache: "./cache", artifacts: "./artifacts" },
  solidity: { version: "0.8.28", settings: { optimizer: { enabled: true, runs: 200 }, viaIR: true, evmVersion: "london" } },
  networks: { hardhat: { type: "edr-simulated", chainType: "l1", chainId: 31337 } },
});
