# T1 / T1-B — Backend–Aggregator Functional-Key Derivation Audit

## Assessment

**Partial pass.** The actual backend and aggregator derivation functions produced the exact same functional-key scalar for the deterministic synthetic vector in this report. The independently computed Keccak-256 digest matched the actual backend result and the aggregator result.

The runtime metadata path is **not fully verified**. Source inspection found that backend derivation queries all task miner records while the metadata endpoint consumed by the aggregator filters to proof-verified miners. If an unverified miner row exists, the two implementations can derive from different public-key lists. No production database was queried to determine whether that condition occurred in an actual task. The aggregator's `sha3.keccak_256()` fallback was also not executable in the inspected environment and is not a declared dependency. T1-B should not be marked fully complete until the runtime miner-list scope is reconciled or a runtime record proves both lists are identical, and the fallback behavior is tested or removed through separate approval.

No production implementation, database, environment file, or configuration was changed for this report. Only synthetic fixtures and the existing test harnesses were used. No production secret or functional-key value was printed.

## 1. Source paths and derivation functions

- `backend/src/crypto/keyDerivation.ts::deriveFunctionalEncryptionKey`
- `backend/src/crypto/keyDerivation.ts::validateKeyDerivationInputs`
- `backend/src/services/minerSelectionService.ts::finalizeMiners`
- `backend/src/api/aggregatorRoutes.ts` — `GET /aggregator/key-derivation/:taskID`
- `aggregator/src/backend_iface/receiver.py::BackendReceiver.fetch_key_derivation_metadata`
- `aggregator/src/state/key_manager.py::KeyManager.derive_skfe_from_task`
- `aggregator/src/state/key_manager.py::KeyManager.load`
- `aggregator/src/utils/env_sync.py` was not part of the original T1 derivation, but current task startup no longer syncs task values through that helper following the approved multi-task configuration refactor.

## 2. Implemented derivation

Both derivation functions construct the following UTF-8 text:

```text
lower(publisherAddress) || sorted(minerPublicKeyStrings) || taskID || nonceTP
```

The `||` text delimiter is included between every item. The backend calls ethers `keccak256(toUtf8Bytes(inputString))`; the aggregator's primary path calls PyCryptodome `Crypto.Hash.keccak` with a 256-bit digest. Both convert the digest to an unsigned integer and reduce modulo the P-256 subgroup order:

```text
N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
skFE = digestInteger mod N
```

Both paths reject a zero result. Keccak-256 and standardized SHA3-256 are distinct primitives. The backend source comment calls its primitive “keccak256 (SHA-3),” but the invoked ethers function is Keccak-256; the comment should not be read as a SHA3-256 implementation.

## 3. Executed deterministic vector

This run reused the existing T4A synthetic metadata fixture so the actual backend export could be invoked without a live database. It contained three synthetic P-256 miner public keys and no production values.

| Input | Test value |
| --- | --- |
| Task ID | `T4A-DENSE-SYNTHETIC` |
| Publisher | `0x7E5F4552091A69125d5DfCb7b8C2659029395Bdf` |
| Publisher nonce | `0xa5` repeated 32 times |
| Miner public keys | Three synthetic P-256 public-point strings; sorted lexicographically as shown in the input below |

Exact canonical input string:

```text
0x7e5f4552091a69125d5dfcb7b8c2659029395bdf||51590b7a515140d2d784c85608668fdfef8c82fd1f5be52421554a0dc3d033ed,e0c17da8904a727d8ae1bf36bf8a79260d012f00d4d80888d1d0bb44fda16da4||5ecbe4d1a6330a44c8f7ef951d4bf165e6c6b721efada985fb41661bc6e7fd6c,8734640c4998ff7e374b06ce1a64a2ecd82ab036384fb83d9a79b127a27d5032||e2534a3532d08fbba02dde659ee62bd0031fe2db785596ef509302446b030852,e0f1575a4c633cc719dfee5fda862d764efc96c3f30ee0055c42c23f184ed8c6||T4A-DENSE-SYNTHETIC||0xa5a5a5a5a5a5a5a5a5a5a5a5a5a5a5a5a5a5a5a5a5a5a5a5a5a5a5a5a5a5a5a5
```

The exact UTF-8 byte sequence, in hexadecimal, was:

```text
3078376535663435353230393161363931323564356466636237623863323635393032393339356264667c7c353135393062376135313531343064326437383463383536303836363866646665663863383266643166356265353234323135353461306463336430333365642c653063313764613839303461373237643861653162663336626638613739323630643031326630306434643830383838643164306262343466646131366461347c7c356563626534643161363333306134346338663765663935316434626631363565366336623732316566616461393835666234313636316263366537666436632c383733343634306334393938666637653337346230366365316136346132656364383261623033363338346662383364396137396231323761323764353033327c7c653235333461333533326430386662626130326464653635396565363262643030333166653264623738353539366566353039333032343436623033303835322c653066313537356134633633336363373139646665653566646138363264373634656663393663336633306565303035356334326332336631383465643863367c7c5434412d44454e53452d53594e5448455449437c7c307861356135613561356135613561356135613561356135613561356135613561356135613561356135613561356135613561356135613561356135613561356135
```

| Measurement | Result |
| --- | --- |
| ethers Keccak-256 digest | `36c26a7ff82261549b94ff8f27279e4353ce0efe6261a0e4ef90b4f2b2f45a89` |
| Integer represented by digest | `24768397189220969586612497960372016103298495027952897932892236070980441889417` |
| P-256 reduced scalar | `24768397189220969586612497960372016103298495027952897932892236070980441889417` |
| Actual backend `deriveFunctionalEncryptionKey` result | `24768397189220969586612497960372016103298495027952897932892236070980441889417` |
| Actual aggregator `derive_skfe_from_task` result | `24768397189220969586612497960372016103298495027952897932892236070980441889417` |
| Equality | **PASS** — backend, aggregator, and independent PyCryptodome digest reduction matched exactly |

This is a synthetic audit value only. It is not a production functional key.

## 4. Input ordering and representation behavior

The actual aggregator derivation function was executed with the same fixture while varying one input at a time:

| Variation | Same scalar as baseline? | Source-level behavior |
| --- | :---: | --- |
| Reverse miner-key order | Yes | The function sorts the key strings before joining. |
| Permute miner-key order | Yes | Same sorting behavior. |
| Change publisher address to uppercase | Yes | Publisher is lowercased before joining. |
| Uppercase hexadecimal letters in miner public-key strings | No | Miner key contents are sorted but not normalized; raw representation is hashed. |
| Append a duplicate miner public key | No | Duplicates are retained and hashed as additional list entries. |
| Change task ID | No | Task ID is included verbatim. |
| Change publisher nonce | No | Nonce is included verbatim. |

The sorting and publisher-case behavior is consistent between the source implementations. Public-key casing or duplicate membership must match exactly across the backend producer and aggregator consumer; neither function canonicalizes nor deduplicates the list.

## 5. Hash implementation and fallback

- **Backend:** ethers `keccak256` over `toUtf8Bytes(inputString)`.
- **Aggregator primary:** PyCryptodome `Crypto.Hash.keccak`, `digest_bits=256`. This was executed and matched the backend scalar and the independent digest for the vector above.
- **Aggregator fallback:** `import sha3; sha3.keccak_256()`. The `sha3` import is supplied by the `pysha3` distribution, whose package documentation describes both the `sha3` module and its Keccak constructors, including the pre-standardization Keccak padding distinction ([pysha3 package documentation](https://pypi.org/project/pysha3/)).
- `aggregator/requirements.txt` declares `pycryptodome>=3.19.0`; it does not declare `pysha3`.
- The inspected Python environment reported `sha3_module_present=False`; the fallback could not be executed. Its equivalence to ethers Keccak-256 is therefore **not verified by this audit**. Do not infer equivalence solely from the function name. Standardized SHA3-256 must not be substituted for Keccak-256.

## 6. Runtime metadata trace and consistency

### Backend derivation producer

`finalizeMiners()` in `minerSelectionService.ts` selects `proofVerified` miners for its eligibility count and aggregator selection. It calls `validateKeyDerivationInputs()`, then `deriveFunctionalEncryptionKey()`.

`deriveFunctionalEncryptionKey()` independently queries `task.miners` with `orderBy address: 'asc'` and **does not filter `proofVerified`**. It requires every returned miner to have a public key, then sorts the public-key strings lexicographically before hashing.

### Aggregator metadata consumer

The backend `GET /aggregator/key-derivation/:taskID` route queries task miners with `where: { proofVerified: true }`, checks that every returned verified miner has a public key, sorts that verified-only public-key list, and returns it with publisher, task ID, and `nonceTP`. `BackendReceiver.fetch_key_derivation_metadata()` consumes that response. `KeyManager.derive_skfe_from_task()` sorts the returned keys again and constructs the same canonical serialization.

### Finding

There is a **confirmed source-level query-scope mismatch**: backend derivation uses all miner rows; the metadata endpoint uses verified miner rows. If a task has any unverified miner record, the backend and aggregator may hash different lists. `Miner` is unique by `(taskID, address)`, but this does not establish that all rows are verified or that distinct miners have distinct public-key strings. Missing public keys cause rejection in both paths (at different query scopes); duplicates are retained in both paths if present.

The actual T4A synthetic harness used the same three miner keys for the backend stub and aggregator fixture, so its exact scalar equality does not resolve the query-scope discrepancy. This audit did not query a live application database or run both producer and consumer against the same persisted task records. Runtime list equality, actual missing/duplicate-row behavior, and whether production tasks can contain unverified miner rows at finalization remain **not verified**.

Other fields are aligned by source for the tested path: publisher is lowercased, task ID and nonce are passed through, and the public-key strings retain their stored representation. The backend miner-selection call and the metadata route are separate reads; source inspection does not prove they observed a frozen database snapshot.

## 7. Environment fallback behavior

`KeyManager.load()` first attempts derivation from metadata. When derivation succeeds, `FE_FUNCTION_KEY` does not override the derived scalar. If metadata is unavailable or derivation raises, the code warns and uses the configured FE fallback when present. The fallback value is not compared with the metadata-derived scalar and can therefore produce a different `skFE` when metadata derivation fails. A run using that fallback must not be described as successful metadata-based derivation.

In current startup wiring, the fallback is captured into task configuration from `FE_FUNCTION_KEY`; it is not read from mutable task-thread environment during `KeyManager.load()`. The scalar's correctness relative to backend metadata is still not verified when fallback is selected.

## 8. Key-delivery boundary and terminology

`minerSelectionService.ts::finalizeMiners()` calls `secureDeliverKey()` after derivation. The existing delivery helper stores a Keccak digest derived from the aggregator address and scalar in `KeyDelivery.encryptedKey`; the repository has no inverse/decryption operation for that value. This database field is not evidence that the backend securely transports a recoverable `skFE` to the aggregator. The aggregator's actual derivation path is from returned metadata, with the fallback described above.

The implementation uses NDD-FE terminology and file names. The research manuscript's NIFE terminology must not be treated as mathematically equivalent without comparing the actual constructions and security properties.

## 9. Commands and observed outcomes

Executed from `backend/`:

```powershell
npx.cmd tsx t4a_backend_derivation_harness.ts
```

Observed the actual exported backend derivation function return `24768397189220969586612497960372016103298495027952897932892236070980441889417`. The harness replaced only `prisma.task.findUnique` with a synthetic task record and disconnected Prisma afterward; it did not connect to a database.

Executed from `aggregator/`:

```powershell
python -B C:\Users\Lenovo\AppData\Local\Temp\healchain_t1_vector_check.py
```

Observed the actual `KeyManager.derive_skfe_from_task()` result, independent PyCryptodome digest/reduction, input-order/casing/duplicate variations, and `sha3_module_installed=False`. The temporary runner was removed after execution. It used only `aggregator/src` and a synthetic temp fixture.

Executed from `backend/` to compare the direct ethers digest for the same canonical bytes:

```powershell
node --input-type=module -e "import fs from 'node:fs'; import os from 'node:os'; import path from 'node:path'; import {keccak256,toUtf8Bytes} from 'ethers'; const f=JSON.parse(fs.readFileSync(path.join(os.tmpdir(),'healchain_t4a_derivation_fixture.json'),'utf8')); const canonical=[f.publisherAddress.toLowerCase(),...f.minerPublicKeys.slice().sort(),f.taskID,f.nonceTP].join('||'); const digest=keccak256(toUtf8Bytes(canonical)); console.log('ethers_keccak256=',digest); console.log('backend_scalar=',f.backendSkFE); console.log('canonical_utf8_hex=',Buffer.from(canonical,'utf8').toString('hex'));"
```

Observed ethers digest `0x36c26a7ff82261549b94ff8f27279e4353ce0efe6261a0e4ef90b4f2b2f45a89`, matching the PyCryptodome digest.

The previous `aggregator/t4a_dense_consistency_harness.py` was also invoked unchanged after the recent `KeyManager` constructor was refactored to require `TaskConfiguration`. It stopped at construction with `TypeError: KeyManager requires an immutable TaskConfiguration`. The audit harness was not modified; the direct temporary runner exercised the actual derivation method using the current constructor API. This is a harness compatibility limitation, not a derivation mismatch.

## 10. Files and remaining work

Created:

- `T1Report.md` — this report.

No production code, migration, test, original T1–T4A report, or committed audit harness was modified. The temporary derivation runner was deleted; synthetic fixture files remain only in the OS temp directory as prior T4A artifacts.

Before calling T1-B fully complete, verify the actual persisted miner set used at M2 finalization and by the aggregator metadata endpoint. In particular, make both paths use the same authoritative verified-miner list or demonstrate with isolated runtime database records that both returned lists are identical. Separately test the `sha3.keccak_256()` fallback against ethers using the same input bytes if retaining that fallback is intended.
