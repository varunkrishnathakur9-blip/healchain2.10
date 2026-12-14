# HealChain M6 Automated Publication Authentication Report

## Status

**BLOCKED before implementation.** No application code, configuration, tests, schema, migrations, deployment artifacts, or audit reports were modified. The requested secure repair cannot be implemented without resolving which identity the M6 request is supposed to authenticate and how that identity is made available to the automated caller.

## Root cause and current flow

`aggregator/src/backend_iface/sender.py::BackendSender.publish_payload()` posts the existing publication metadata to `/aggregator/publish`, but does not send `address`, `message`, or `signature`.

`backend/src/api/aggregatorRoutes.ts` requires all three fields and then runs `requireWalletAuth("aggregator.publish")`. The middleware obtains the request address from `address` (or `publisher`), verifies an EIP-191 signature against the message, and checks that the nonce exists, is unexpired, unused, and matches the normalized address, action, and route resource (`taskID`). A database conditional update consumes it once. Thus the automated sender is rejected before `publishOnChain()`.

The existing frontend publication path in `frontend/src/app/tasks/[id]/page.tsx` calls `createAuthProof(address, "aggregator.publish", task.taskID)`, which requests a nonce through `frontend/src/hooks/useWallet.ts` and signs the returned message with the connected wallet. The publication route additionally requires that authenticated address to equal `task.aggregatorAddress` (the selected aggregator). `backend/src/services/publisherService.ts::publishOnChain()` then submits the transaction through the backend's configured blockchain signer.

The identities and roles found in source are:

- **Contract owner/deployer:** administers the `BlockPublisher` publisher allowlist.
- **Authorized backend publisher:** deployment scripts use `BACKEND_PUBLISHER_ADDRESS`; backend contract adapters transact using `BACKEND_PRIVATE_KEY`. The backend config does not derive and compare these values in source inspected for this task.
- **Selected aggregator:** task metadata's `aggregatorAddress`; the existing `/aggregator/publish` route requires this identity to authenticate.
- **Aggregator signing material:** `AGGREGATOR_SK` is loaded as the aggregator cryptographic scalar. `aggregator/scripts/derive_address.py` can derive an Ethereum address from it, but source does not establish that this is the configured backend publisher identity or that it is authorized as the backend transaction signer. No actual secret or environment value was read.

## Exact mismatch

There are two mismatches to resolve, not only missing request fields:

1. The automated sender provides no wallet-auth proof, so middleware rejects the call.
2. The existing route's wallet identity is the selected aggregator, while the task requirement says the authenticated identity must be the configured and authorized **backend publisher**. Those may be distinct addresses. Replacing one with the other would also conflict with the existing frontend flow and the route's selected-aggregator check unless deployment guarantees and verifies identity equality.

The aggregator code has a private scalar, but it is the aggregator identity. No safe code path was found that gives the aggregator access to the backend publisher's signing key or to a narrowly scoped remote signing capability. Copying `BACKEND_PRIVATE_KEY` into the aggregator would collapse the service/key boundary and was not treated as an acceptable repair.

## Minimum decision needed

Choose one identity model before implementation:

1. **Selected-aggregator authentication:** keep the current route and frontend behavior; permit the aggregator to sign the action/resource nonce using its own wallet identity. Clarify whether the requirement that the request wallet equal the backend publisher is to be revised. The backend remains the on-chain transaction signer. This preserves the current route identity, but does not satisfy the stated backend-publisher identity requirement.
2. **Backend-publisher authentication:** define a backend-owned signing/orchestration boundary that can authorize the exact task publication without exposing `BACKEND_PRIVATE_KEY` to the aggregator. Specify how the selected aggregator is authorized to request that action, and how the existing frontend flow remains supported. This changes the current identity/authentication boundary and needs explicit approval before code changes.

No identity equality between selected aggregator and backend publisher was established from source or runtime configuration. Do not assume it, infer it from `AGGREGATOR_SK`, or silently change the route's security check.

## Files inspected

- `AGENTS.md` (read completely)
- `aggregator/src/backend_iface/sender.py`
- `backend/src/api/aggregatorRoutes.ts`
- `backend/src/middleware/auth.ts`
- `backend/src/api/authRoutes.ts`
- `backend/src/services/publisherService.ts`
- `backend/src/config/env.ts`
- `backend/src/config/blockchain.config.ts`
- `backend/src/contracts/blockPublisher.ts`
- `backend/test/walletAuthReplay.test.ts`
- `frontend/src/hooks/useWallet.ts`
- `frontend/src/app/tasks/[id]/page.tsx`
- `frontend/src/lib/api.ts`
- `aggregator/src/state/key_manager.py`
- `aggregator/scripts/derive_address.py`
- `aggregator/scripts/start_api_service.py`
- Deployment scripts referencing `BACKEND_PUBLISHER_ADDRESS`

## Tests and verification

No tests were run because implementation stopped at the identity-model conflict. The existing wallet replay test source was inspected, including nonce replay/concurrency coverage and an actual `/aggregator/submit-update` case; it does not exercise automated M6 publication. No live database, service, or chain was accessed. No typecheck, lint, or aggregator test command was run.

## Remaining concerns

- The backend configuration uses `BACKEND_PRIVATE_KEY` for blockchain transactions, while deployment scripts separately accept `BACKEND_PUBLISHER_ADDRESS`; no source-level equality check was found in the inspected backend config.
- The wallet proof binds wallet, action, resource, and nonce, but not the complete publication request body. This limitation predates this task and was not changed.
- Existing nonce semantics should remain unchanged: 32-byte random nonce, five-minute expiry, address/action/resource association, EIP-191 signature verification, and atomic single-use consumption.
- M6 is **not verified** for the automated aggregator path. The frontend path has nonce proof construction in source, but no publication integration test or live-chain verification was performed here.

## Files changed

- Added this report only: `m6AuthReport.md`.
- No production or test files changed.
