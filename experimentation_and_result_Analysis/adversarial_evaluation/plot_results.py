"""Generate publication-ready figures from captured executed results only."""
from __future__ import annotations

import json
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results"
OUT = HERE / "figures"
OUT.mkdir(parents=True, exist_ok=True)

contract = json.loads((RESULTS / "incentive_v2_contract_regression.json").read_text(encoding="utf-8"))
smoke = json.loads((RESULTS / "chest_xray_training_smoke.json").read_text(encoding="utf-8"))
if contract.get("status") != "PASS" or smoke.get("status") != "EXECUTED_BOUNDED_REAL_IMAGE_TRAINING_SMOKE":
    raise RuntimeError("Expected completed measured result artifacts are missing")

plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 10, "axes.spines.top": False,
                     "axes.spines.right": False, "figure.dpi": 150, "savefig.dpi": 300})

def save(fig, stem: str) -> None:
    fig.tight_layout()
    fig.savefig(OUT / f"{stem}.png", dpi=300, bbox_inches="tight")
    fig.savefig(OUT / f"{stem}.pdf", bbox_inches="tight")
    plt.close(fig)


# Actual settlement measurements, with the legacy uncapped line explicitly
# retained as a calculated reference emitted by the contract harness.
rows = contract["scoreInflationExperiments"]
factors = [row["factor"] for row in rows]
pool = 10**18
actual = [int(row["contractAttackerPayoutWei"]) / pool * 100 for row in rows]
uncapped = [int(row["uncappedAllocationReferenceWei"]) / pool * 100 for row in rows]
fig, ax = plt.subplots(figsize=(6.4, 4.2))
ax.plot(factors, actual, marker="o", linewidth=2, label="Median-capped contract (executed)")
ax.plot(factors, uncapped, marker="s", linestyle="--", linewidth=1.7, label="Uncapped allocation (analytical)")
ax.set_xscale("log")
ax.set_xlabel("Malicious miner's reported-score inflation factor")
ax.set_ylabel("Attacker payout (% of 1 ETH pool)")
ax.set_title("Single-miner score inflation")
ax.grid(True, alpha=.25)
ax.legend(frameon=False)
save(fig, "e1_score_inflation_rewards")

collusion = contract["collusionExperiments"]
fig, ax = plt.subplots(figsize=(6.4, 4.2))
ax.plot([row["colluders"] for row in collusion],
        [int(row["contractAttackerGroupShareOfMinerPoolBps"]) / 100 for row in collusion],
        marker="o", linewidth=2, color="#a33b20")
ax.set_xticks([row["colluders"] for row in collusion])
ax.set_xlabel("Colluding miners (of 5 accepted participants)")
ax.set_ylabel("Combined attacker share of miner reward pool (%)")
ax.set_title("Colluding revealers can control the median cap")
ax.set_ylim(0, 105)
ax.grid(True, axis="y", alpha=.25)
save(fig, "e5_collusion_reward_share")

selective = contract["selectiveRevealResults"]
labels = [row["label"].replace("_", "\n") for row in selective]
categories = ["honestPayoutWei", "maliciousPayoutWei", "aggregatorRewardWei", "publisherRefundWei"]
names = ["Honest miners", "Malicious miners", "Aggregator", "Publisher refund"]
colors = ["#4472c4", "#c0504d", "#70ad47", "#a5a5a5"]
fig, ax = plt.subplots(figsize=(8.2, 4.5))
bottom = np.zeros(len(selective))
for key, name, color in zip(categories, names, colors):
    values = np.array([int(row[key]) / pool for row in selective])
    ax.bar(labels, values, bottom=bottom, label=name, color=color)
    bottom += values
ax.set_ylabel("Reward-pool fraction")
ax.set_title("Executed selective-reveal settlement cases")
ax.set_ylim(0, 1.05)
ax.legend(frameon=False, ncols=2, loc="upper center")
ax.grid(True, axis="y", alpha=.2)
save(fig, "e6_selective_reveal_settlement")

run_by_key = {row["partition"]: row for row in smoke["runs"]}
labels = ["3 miners", "5 miners"]
groups = [
    ("IID", [run_by_key["train_iid_3_clients"], run_by_key["train_iid_5_clients"]]),
    ("Non-IID", [run_by_key["train_non_iid_3_clients"], run_by_key["train_non_iid_5_clients"]]),
]
x = np.arange(2)
width = .34
fig, ax = plt.subplots(figsize=(6.4, 4.2))
for offset, (name, data) in zip((-width / 2, width / 2), groups):
    ax.bar(x + offset, [row["suppression_ratio"] * 100 for row in data], width,
           label=name, color="#4472c4" if name == "IID" else "#ed7d31")
ax.set_xticks(x, labels)
ax.set_ylabel("Singleton coordinates suppressed (%)")
ax.set_title("DGC overlap on bounded ChestXRay training smoke")
ax.legend(frameon=False)
ax.grid(True, axis="y", alpha=.25)
ax.text(.01, -.24, "Two sampled training images per client; one epoch; not convergence evidence.",
        transform=ax.transAxes, fontsize=8)
save(fig, "e12_suppression_iid_vs_noniid")

fig, ax = plt.subplots(figsize=(7.2, 4.3))
for partition, row in run_by_key.items():
    hist = row["contributor_count_histogram"]
    n = row["selected_client_count"]
    union = max(row["coordinate_union"], 1)
    pct = [100 * int(hist.get(str(k), 0)) / union for k in range(1, n + 1)]
    ax.plot(range(1, n + 1), pct, marker="o", label=partition.replace("train_", "").replace("_clients", ""))
ax.set_xlabel("Number of contributing miners per coordinate")
ax.set_ylabel("Share of nonzero coordinate union (%)")
ax.set_title("Contributor-count distribution in the measured smoke")
ax.legend(frameon=False, fontsize=8)
ax.grid(True, alpha=.25)
save(fig, "e12_contributor_distribution")

print(json.dumps({"figures": sorted(p.name for p in OUT.iterdir())}, indent=2))
