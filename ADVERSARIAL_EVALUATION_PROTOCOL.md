# HealChain Adversarial Evaluation Protocol

## Scope and threat model

This protocol evaluates the checked-out NIFE v2 and incentive-v2 implementation, not a formal security definition. Experimental attack code belongs under `experimentation_and_result_Analysis/adversarial_evaluation/`; it must never be imported by normal miner, backend, aggregator, TP-client or contract execution paths. Use synthetic identities and local disposable chains. Do not use production credentials, databases, deployed contracts or live transactions.

The malicious miner controls its own legitimate client and may lie about its score, scale/reverse/randomize its update, withhold a reveal, replay its own messages, or collude. It does not obtain honest miners' keys. The malicious aggregator may make arbitrary off-protocol computations; tests concern only the authorized TP key-release interface. The malicious backend may alter or replay messages but does not gain the authorized backend publisher identity. M6 settlement still trusts that authorized publisher to submit backend-verified accepted-set data. Publisher/TP–aggregator collusion is explicitly outside the privacy protection claimed by this construction and can recover individual updates.

## Hypotheses and baselines

- **B0:** plaintext weighted aggregation of exactly the local quantized vectors and descriptor weights.
- **B1:** the same DGC coordinate selections, without minimum-contributor suppression.
- **B2:** the same selections and threshold-two eligibility rule as NIFE v2; suppressed coordinates are zero.
- **B3:** legacy uncapped reward comparison, analytical only where the existing legacy contract cannot settle a v2 task. Mark it as an analytical reference, not an executed transaction.
- **B4:** actual v2 commitment and median-capped settlement. For identical accepted vectors/weights, score-only changes must leave the aggregate unchanged.

Control initial weights, data partition, local updates, integer weights, quantization scale, task/session, and seeds across each attack comparison. Report single-round counterfactual replays separately from independently trained multi-round results. The FL-client update sign is `gradient = initial_weights - trained_weights`; reconstruction is `new_weights = initial_weights - aggregated_gradient`.

## Attack cases

Execute E1–E12 as bounded in the companion report. Priority order is: E1 score inflation; E5 collusion; E6 selective reveal; E7 commitment substitution; E8 replay; E9 TP release authorization/idempotency; E10 envelope and manifest tampering; E11 contributor threshold; E12 IID/non-IID DGC coordinate overlap. E2–E4 use actual update vectors and production compression, quantization, score, encryption and validation functions where feasible. An attacker-selected but valid vector is not a cryptographic rejection case.

For attacks, record attack inputs, fixed seed, expected and actual rejection stages, accepted/rejected status, persistence effects, raw/effective scores, reward totals, recovered update, model metrics, and error category. Do not log private scalars, signatures, nonces, plaintext masks, patient filenames, or image contents.

## Data and model configuration

The dataset root is supplied at runtime. The audit harness accepts class-folder JPEGs and reads only split metadata, relative path membership, class counts, and image dimensions. It excludes `__MACOSX`. Do not copy the dataset. Record the exact selected split, manifest seed, per-client class counts, and training/evaluation sample counts. Keep `test/` and `val/` outside training. The current miner `load_local_dataset()` expects a different `.npy`/`labels.json` layout; any JPEG adapter must remain experimental and be disclosed.

Inspect the actual model checkpoint and source rather than assuming ResNet-18. Record architecture, parameter count/order, optimizer, learning rate, local epochs, batch size, image preprocessing, DGC ratio, quantization scale, integer weights, contributor threshold and random seed. If only a small model/low-resolution smoke run is feasible, label it as such; do not report it as ChestXRay-scale convergence evidence.

## Metrics

Record accuracy, balanced accuracy, precision, recall, F1, validation loss and confusion matrix when real model predictions exist. For protocol-only tests, mark learning metrics `not_applicable`; do not synthesize them. Record update norms, cosine similarity as diagnostic only, coordinate set sizes/union/intersections/Jaccard, contributor histogram, suppression ratio, relative suppression distortion, recovered integer error, effective reward, miner/aggregator payouts, refund, and pool conservation. Identify runtime and memory measurement methods. Python `tracemalloc` is not process RSS.

For E12, use:

```text
SuppressionRatio = count(j: 0 < contributors[j] < 2) / count(j: contributors[j] > 0)
D = ||g_sparse - g_eligible||_2 / ||g_sparse||_2
```

Define both values as zero when their denominator is zero, and record that case explicitly. Separate compression distortion, suppression distortion, and cryptographic recovery error.

## Reproduction

From the repository root, use the installed Python interpreter for the test suite and an explicit temporary pytest directory (the default Windows pytest temp root may be ACL-restricted):

```powershell
py -3.14 -m pytest tests\nife_v2 -q -p no:cacheprovider --basetemp <unique-writable-temp-directory>
py -3.14 -m pytest tests\nife_v2\test_incentive_commitment.py -q -p no:cacheprovider --basetemp <unique-writable-temp-directory>
py -3.14 -m pytest tests\test_fl_client_validation.py -q -p no:cacheprovider --basetemp <unique-writable-temp-directory>
```

The existing local contract regression uses actual compiled contracts:

```powershell
cd contracts
npx.cmd hardhat run scripts/incentive-v2-regression.ts
```

Dataset metadata audit (does not copy images):

```powershell
py -3.14 experimentation_and_result_Analysis\adversarial_evaluation\audit_chest_xray.py `
  --dataset-root "<dataset-root>" `
  --output experimentation_and_result_Analysis\adversarial_evaluation\results\dataset_audit.json
```

Run additional harness commands only after they have been added to this directory and list their exact output/exit code in `ADVERSARIAL_EVALUATION_REPORT.md`. Use a fresh, named disposable database and in-process/local Hardhat chain only when the service path under test requires them. A listening local PostgreSQL or Ganache port is not proof that its database/chain state is disposable.

## Limitations

Unit and local synthetic results establish only the tested code paths. Median capping is not a defense against valid malicious updates, score truthfulness, or collusion that controls the valid-reveal median. Threshold two is not general collusion resistance. Publisher–aggregator collusion is not protected. Single-round results do not establish convergence. A successful cryptographic oracle does not establish privacy, Byzantine robustness, production readiness or a complete M1–M7 workflow.
