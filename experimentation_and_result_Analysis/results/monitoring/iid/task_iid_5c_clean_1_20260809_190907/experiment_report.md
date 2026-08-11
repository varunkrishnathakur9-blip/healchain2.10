# HealChain Experiment Report

## Experiment Setup

| Item | Value |
| --- | --- |
| Task ID | `task_iid_5c_clean_1` |
| Experiment ID | `task_iid_5c_clean_1_20260809_190907` |
| Dataset | ChestXRay |
| Task | Binary Chest X-Ray classification |
| Classes | NORMAL, PNEUMONIA |
| Distribution | IID |
| Dirichlet alpha | N/A |
| Number of clients | 5 |
| Attack type | none |
| Attack ratio | 0.00% |
| Final observed status | REWARDED |

## Key Results

| Metric | Value |
| --- | --- |
| Best accuracy | 53.00% |
| Worst accuracy | 50.00% |
| Final accuracy | 53.00% |
| Precision | 60.00% |
| Recall / sensitivity | 18.00% |
| Specificity | 88.00% |
| F1 score | 27.69% |
| ROC AUC | N/A |
| PR AUC | N/A |
| Convergence round | N/A |

## Robustness Under Attack

| Metric | Value |
| --- | --- |
| Attack success rate | N/A |
| Clean accuracy | 53.00% |
| Robust accuracy | N/A |
| Accuracy drop | N/A |
| Detection TPR | N/A |
| Detection FPR | N/A |
| Detection F1 | N/A |
| Malicious filtered | N/A |
| Benign incorrectly filtered | N/A |

## Performance And Overheads

| Metric | Value |
| --- | --- |
| Max local training time | 2458.010 s |
| Mean local training time | 1190.899 s |
| Training pipeline wall proxy | 2820.212 s |
| Aggregation including communication | 10284.362 s |
| NDD-FE encrypt + decrypt overhead | 7047.255 s |
| Digital signature overhead | 9.328 s |
| Communication uploaded | 956973946 bytes |
| Communication downloaded | 0 bytes |
| Total communication | 912.6415 MB |

## Blockchain Overhead

| Metric | Value |
| --- | --- |
| Transaction count | 3 |
| Successful transactions | 3 |
| Failed transactions | 0 |
| Average gas used | 287772.33 |
| Total ETH cost | 0.00899771 |
| Total USD cost | 31.4920 |
| Total INR cost | 2613.84 |
| Mean confirmation time | N/A |
| Mean block inclusion delay | 5.67 |

## Resource Usage

| Metric | Value |
| --- | --- |
| Average CPU usage | 37.63% |
| Peak CPU usage | 100.00% |
| Average RAM usage | 7017.04 MB |
| Peak RAM usage | 8022.79 MB |
| Disk usage growth | 14461.71 MB |
| Average GPU utilization | N/A% |
| Peak GPU memory | N/A MB |

## Fairness And Scalability

| Metric | Value |
| --- | --- |
| Jain fairness index | 0.9595 |
| Mean reward | 4.00000000 ETH |
| Reward std | 0.91833144 ETH |
| Scalability clients | 5 |
| Throughput | 0.0018 clients/s |

## Generated Artifacts

- CSV files: `round_metrics.csv`, `client_metrics.csv`, `blockchain_metrics.csv`, `attack_metrics.csv`, `system_metrics.csv`
- JSON summary: `experiment_summary.json`
- LaTeX tables: `tables/`
- Figures: `C:\repos\healchain\experimentation_and_result_Analysis\results\plots\iid\task_iid_5c_clean_1_20260809_190907`

Values shown as `N/A` indicate that the corresponding metric was not emitted by
the running service during this experiment. The included integration examples
show the event payload fields expected by this monitor.
