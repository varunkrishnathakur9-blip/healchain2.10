# HealChain Task Publisher Client (TP-client)

The TP-client is a publisher-operated local authority for the opt-in `nife_p256_coord_v2` research prototype. It owns the publisher P-256 signing key, validates enrollment/session/final-manifest approvals, checks the escrow task through a read-only JSON-RPC provider, derives weighted coordinate mask keys, and persists one-use releases in local SQLite.

It is not the backend, does not train or decrypt miner gradients, and must not be run as a public unauthenticated service. The implementation has not received a formal security proof. Read `NIFE_PROTOCOL_V2.md` and `NIFE_REDESIGN_IMPLEMENTATION_REPORT.md` before operating it.

## Trust boundaries and storage

- The publisher P-256 private key is written as an encrypted PKCS#8 PEM. `keygen` prompts for a passphrase; the passphrase is not a command-line argument. Store the key and passphrase separately with restrictive Windows ACLs or an OS secret manager.
- SQLite stores enrollment/session metadata and the already encrypted functional-key envelope used for an identical retry. It does not store plaintext coordinate keys. Protect and back up the state file as authority state; losing or rolling it back can undermine the one-use guarantee.
- `TP_INTERNAL_TOKEN` is a shared service credential. The default server listens on `127.0.0.1`; keep it loopback-only for local use. Remote access requires private network controls and TLS. The Flask development server is not a production server.
- The authority learns participant identities, public keys, weights, sparse index sets, counters, and public envelope hashes. It does not receive individual NIFE ciphertext points through the supported flow.
- Publisher-aggregator collusion defeats individual-update confidentiality in this construction. Threshold two is a non-colluding research assumption, not general collusion protection.

## Windows setup

Run from the repository root in PowerShell. Use an existing project virtual environment if it already has compatible dependencies; otherwise create an isolated TP-client environment:

```powershell
$TpVenv = Join-Path $env:TEMP 'healchain-tp-client-venv'
python -m venv $TpVenv
& "$TpVenv\Scripts\python.exe" -m pip install -r .\tp_client\requirements.txt
```

The source imports the shared package from the repository root, so invoke the module from `C:\repos\healchain`. Do not copy `nife_protocol_v2` into another component or add both component `src` directories to one Python import path.

Create a publisher key. The command prints only its public key and path:

```powershell
& "$TpVenv\Scripts\python.exe" -m tp_client.cli keygen --out "$env:LOCALAPPDATA\HealChain\TP\publisher-p256.pem"
```

`tp_client/nife-v2.env.example` lists runtime variable names without any secrets. Do not commit a populated copy. For an isolated local authority, set variables in the authority process only:

```powershell
$env:TP_KEY_PATH = "$env:LOCALAPPDATA\HealChain\TP\publisher-p256.pem"
$env:TP_STATE_DB_PATH = "$env:LOCALAPPDATA\HealChain\TP\authority-state.sqlite3"
$TpPassword = Read-Host 'Publisher P-256 key passphrase' -AsSecureString
$env:TP_KEY_PASSWORD = [System.Net.NetworkCredential]::new('', $TpPassword).Password
Remove-Variable TpPassword
$env:TP_INTERNAL_TOKEN = Read-Host 'TP internal token'
$env:TP_RPC_URL = 'http://127.0.0.1:8545'
$env:TP_HOST = '127.0.0.1'
$env:TP_PORT = '5010'
& "$TpVenv\Scripts\python.exe" -m tp_client.cli serve
```

Use a disposable local chain and a funded, locked task when testing the real chain verifier. Do not point `TP_RPC_URL` at a production or public network for these instructions. The integration test uses a disposable Hardhat network; its signer is synthetic and must never be reused.

## Enrollment

Create a wallet/P-256 enrollment bundle after the task exists on the configured chain:

```powershell
& "$TpVenv\Scripts\python.exe" -m tp_client.cli prepare-enrollment `
  --key "$env:LOCALAPPDATA\HealChain\TP\publisher-p256.pem" `
  --task-id 'LOCAL_TASK_ID' `
  --publisher '0x0000000000000000000000000000000000000001' `
  --chain-id 31337 `
  --escrow-contract '0x0000000000000000000000000000000000000002' `
  --task-commit-hash 'REPLACE_WITH_64_HEX_CHAR_COMMIT' `
  --out "$env:TEMP\tp-enrollment.json"
```

Replace all example identifiers with synthetic disposable-chain values. The example addresses and commitment are placeholders, not valid deployment configuration. The publisher Ethereum wallet must sign the returned `walletMessageToSign` as an EIP-191 message. Add that signature to the JSON field `walletSignature` using a trusted local wallet flow, then submit it:

```powershell
$env:TP_AUTHORITY_URL = 'http://127.0.0.1:5010'
$env:TP_INTERNAL_TOKEN = Read-Host 'TP internal token'
& "$TpVenv\Scripts\python.exe" -m tp_client.cli submit-enrollment --input "$env:TEMP\tp-enrollment.json"
```

The authority verifies the wallet signature, P-256 proof of possession, expiry, task/commitment binding, deployed contract code, publisher, locked task state, deadline, and escrow balance. No browser enrollment flow is implemented yet.

## Session authorization and operation sequence

V2 session approval is currently operator-mediated. The UI does not construct a v2 descriptor. The proposal must be generated from the actual current task, round, selected aggregator, verified M2 roster, weights and model metadata; do not infer or fabricate those values. `aggregator/scripts/prepare_nife_v2_session.py` adds the selected aggregator's EVM signature and P-256 key proofs to an unsigned descriptor using `NIFE_V2_AGGREGATOR_KEYRING`.

Illustrative commands, run from the repository root after a correct unsigned descriptor and task-local key-role keyring have been prepared:

```powershell
python .\aggregator\scripts\prepare_nife_v2_session.py `
  --descriptor "$env:TEMP\unsigned-session.json" `
  --out "$env:TEMP\aggregator-session-bundle.json"
python -m tp_client.cli approve-session `
  --key "$env:LOCALAPPDATA\HealChain\TP\publisher-p256.pem" `
  --descriptor "$env:TEMP\aggregator-session-bundle.json" `
  --out "$env:TEMP\publisher-session-approval.json"
python -m tp_client.cli authorize-session `
  --input "$env:TEMP\aggregator-session-bundle.json" `
  --approval-file "$env:TEMP\publisher-session-approval.json" `
  --out "$env:TEMP\authorized-session.json"
```

Before running these commands, configure `NIFE_V2_AGGREGATOR_KEYRING` only in the aggregator/operator process. It contains private credentials and must never be placed in this repository, task metadata, backend, logs, or a committed example. `authorize-session` talks to the TP authority and relays the signed descriptor to the backend using its internal token.

After the submission deadline, the aggregator writes a final accepted-set manifest to `NIFE_V2_MANIFEST_DIR` and fails closed until the publisher approves that exact file. Approve it with:

```powershell
python -m tp_client.cli approve-final-manifest `
  --key "$env:LOCALAPPDATA\HealChain\TP\publisher-p256.pem" `
  --manifest 'PATH_TO_THE_EXACT_FINAL_MANIFEST_JSON' `
  --out 'PATH_EXPECTED_BY_NIFE_V2_FINAL_MANIFEST_APPROVAL_FILE'
```

Then rerun/resume the aggregator task with the same `NIFE_V2_FINAL_MANIFEST_APPROVAL_FILE` path. A different accepted set for the same session is rejected. Identical retries return the previously persisted encrypted envelope. No automatic operator approval UI or complete failure/replacement-session workflow is implemented.

## Running the local components

These commands assume dependencies are already installed and a disposable local PostgreSQL database and local chain are running. They do not perform a deployment or migration automatically.

Backend (from a disposable database; use the explicit fresh path only for a new database):

```powershell
Set-Location .\backend
$env:DATABASE_URL = 'SET_TO_A_DISPOSABLE_LOCAL_POSTGRES_URL'
$env:AGGREGATOR_INTERNAL_TOKEN = Read-Host 'Aggregator internal token'
npm.cmd run prisma:migrate:fresh
npm.cmd run prisma:generate:fresh
npm.cmd run dev
```

TP-client: use the environment and `serve` command above.

Aggregator API (from another PowerShell window):

```powershell
Set-Location .\aggregator
$env:PYTHONPATH = 'src'
$env:BACKEND_URL = 'http://127.0.0.1:3000'
$env:AGGREGATOR_INTERNAL_TOKEN = Read-Host 'Aggregator internal token'
$env:TP_AUTHORITY_URL = 'http://127.0.0.1:5010'
$env:TP_INTERNAL_TOKEN = Read-Host 'TP internal token'
$env:PROMPT_FOR_AGGREGATOR_SK = '0'
python .\scripts\start_api_service.py
```

The aggregator also needs a protected `NIFE_V2_AGGREGATOR_KEYRING` containing distinct EVM, NIFE and transport private keys. Set this out of band in the process environment. The v2 NIFE key is presently coupled to the registered P-256 candidate-signing identity for existing downstream compatibility.

FL-client service (from another PowerShell window):

```powershell
Set-Location .\fl_client
$env:BACKEND_URL = 'http://127.0.0.1:3000'
$env:MINER_ADDRESS = Read-Host 'Synthetic local miner address'
$env:MINER_PRIVATE_KEY = Read-Host 'Synthetic local miner P-256 scalar (hex)'
python .\scripts\start_service.py
```

The v2 lifecycle branch uses the task's signed session descriptor and `MINER_PRIVATE_KEY`. Local training also needs the FL-client's TensorFlow/PyTorch dependencies and local dataset/model files. No FL-client dependency lockfile or local ChestXRay data is included in this change; the full local-training run was not verified.

Frontend can be started with `Set-Location .\frontend; npm.cmd run dev`, but it currently exposes the legacy task workflow and does not provide v2 key enrollment/session approvals. Do not treat the UI as a v2 setup wizard.

## Reproducing the v2 integration test

Create a disposable PostgreSQL database whose name includes `test`, bind it only to loopback, and set the following in PowerShell to its connection string. Never use a production URL:

```powershell
$env:NIFE_V2_INTEGRATION_DATABASE_URL = 'postgresql://USER:PASSWORD@127.0.0.1:PORT/DATABASE_TEST?schema=public'
python -m pytest .\tests\nife_v2 -q -s
```

The harness refuses non-loopback databases and requires `test` in the database name. It starts a real Express process and TP Flask HTTP server, submits synthetic signed/encrypted miner fixtures, uses the actual aggregator v2 decryption/BSGS path, and checks an independent plaintext oracle. It also runs a disposable local Hardhat escrow test when the contract build artifacts are present. It does not train a model or run the complete M1-M7 workflow.

For Python imports in aggregator tests, run from `aggregator` with:

```powershell
$env:PYTHONPATH = 'src'
python -m pytest -q
```

The complete aggregator suite currently has one known legacy dense test failure; see `AGENTS.md` and the implementation report. Do not hide it or describe dense aggregation as supported.

## Failure, restart, and legacy handling

- Invalid signatures, wrong task/round/session/recipient, malformed points/envelopes, inconsistent rosters, missing approvals, expired submissions, replayed counters, wrong manifest hashes, and invalid chain state fail closed.
- TP release state is durable only as long as its SQLite file and backups remain trustworthy. Do not restore an old snapshot after releases without a reviewed recovery procedure.
- Backend PostgreSQL and TP SQLite are separate state stores. There is no atomic transaction spanning them. A partial relay failure may require an identical retry; the TP's idempotent retry helps only when the same session and manifest are used.
- `nddfe_sparse_v1` remains the default legacy protocol. Never submit v1 payloads to a v2 task or route v2 envelopes through legacy base-mask/skFE handlers.
- Do not expose passphrases, bearer tokens, signatures, private keys, coordinate keys, or plaintext gradients in logs or support tickets.
