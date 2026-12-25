# RL-Based Adaptive I/O Prefetching for Linux

A reinforcement learning-based disk I/O prefetching system that learns from file access patterns to make adaptive prefetching decisions on Linux.

The project explores how machine learning can complement traditional operating system heuristics by combining kernel I/O tracing, workload analysis, Q-learning and controlled prefetch execution.

## Tech Stack

![Python](https://img.shields.io/badge/Python-3776AB?style=flat-square&logo=python&logoColor=white)
![Linux](https://img.shields.io/badge/Linux-FCC624?style=flat-square&logo=linux&logoColor=black)
![Reinforcement Learning](https://img.shields.io/badge/Reinforcement_Learning-Q--Learning-blue?style=flat-square)
![Pytest](https://img.shields.io/badge/Testing-Pytest-0A9EDC?style=flat-square&logo=pytest&logoColor=white)

## Overview

Traditional disk prefetching relies on predefined heuristics to anticipate future data accesses. While effective for predictable workloads, these strategies may be less suitable for changing access patterns.

This project implements a modular prefetching framework that extracts I/O access features, generates candidate file regions and uses a trained reinforcement learning policy to select prefetch actions.

It also provides a controlled experimental environment for comparing learning-based and conventional prefetching strategies.

## Key Features

- **Linux I/O monitoring:** Collects kernel-level block I/O events using tracefs and normalizes them into structured records.
- **Workload analysis:** Extracts access-pattern features and generates candidate prefetch regions.
- **Reinforcement learning:** Implements tabular Q-learning with offline training, checkpoint persistence and online policy inference.
- **Safe prefetch execution:** Validates file ranges, suppresses duplicate requests, manages submission budgets and handles execution failures.
- **Linux system interfaces:** Uses `posix_fadvise()` for advisory prefetching and `mincore()` for page-residency measurements.
- **Policy benchmarking:** Supports no-prefetch, heuristic, adaptive and reinforcement learning strategies.
- **Automated testing:** Includes unit and integration tests across the collection, learning, execution and evaluation modules.

## System Architecture

```mermaid
flowchart TD
    A[Linux Block I/O] --> B[Tracefs Collector]
    B --> C[Event Parser and Normalization]
    C --> D[Feature Extraction]
    S[Controlled File I/O Workload] --> D
    D --> E[Prefetch Candidate Generation]
    E --> F[Policy Decision Engine]
    G[Offline Q-Learning Training] --> H[Policy Checkpoint]
    H --> F
    F --> I[Prefetch Executor]
    I --> J[Linux Page Cache]
    J --> K[Demand Reads]
    K --> L[Performance Evaluation]
    L -. Recorded Transitions .-> G
```

The tracefs collector and controlled online experiment are separate input paths. Live tracefs-to-file-level RL integration remains an extension of the current implementation.

## Reinforcement Learning

The decision engine uses tabular Q-learning to estimate the value of prefetch actions based on observed I/O states.

| Component | Implementation |
|---|---|
| Agent | Q-learning |
| State | Extracted I/O access features |
| Action | Prefetch decision |
| Reward | Demand-read latency with request failure penalties |
| Training | Offline learning from recorded transitions |
| Inference | Checkpoint-based action selection |

The training pipeline converts recorded experiments into state-action-reward transitions, updates the Q-table and saves the trained policy for subsequent online experiments.

A documented training run generated **65,536 transitions** and trained the policy over five episodes using a fixed random seed.

## Prefetch Execution

The execution layer converts selected actions into Linux file-access advisory requests using:

```python
os.posix_fadvise(
    fd,
    offset,
    length,
    os.POSIX_FADV_WILLNEED
)
```

The executor includes:

- File registration and descriptor management
- File-range and request validation
- Duplicate-request suppression
- Prefetch submission budget enforcement
- Structured execution results and error handling
- Dry-run and live execution modes

Successful advisory submission is distinguished from actual cache residency to avoid treating accepted requests as guaranteed prefetch hits.

## Repository Structure

```text
rl-adaptive-io-prefetching/
├── collector/       # Linux I/O collection and event parsing
├── features/        # Feature extraction and candidate generation
├── rl/              # Q-learning, policies and training
├── prefetch/        # Safe Linux prefetch execution
├── integration/     # Integrated pipeline and online experiments
├── evaluation/      # Benchmarking and policy evaluation
├── processor/       # I/O metrics and workload comparison
├── workloads/       # Workload generation
├── tests/           # Unit and integration tests
└── docs/            # Technical documentation
```

## Getting Started

The Linux-specific functionality requires a Linux environment. The project was developed and evaluated on Ubuntu ARM64.

### Clone the repository

```bash
git clone https://github.com/Kanika1768/rl-adaptive-io-prefetching.git
cd rl-adaptive-io-prefetching
```

### Set up the environment

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install pytest
```

Additional platform-specific setup is documented in the [collector setup guide](docs/collector_setup.md) and [dependency documentation](dependencies.md).

### Run the tests

```bash
python -m pytest -q
```

### Train the RL policy

Generate training transitions from a recorded experiment:

```bash
python -m rl.build_transitions \
    experiment.jsonl \
    transitions.jsonl
```

Train and save the policy:

```bash
python -m rl.train \
    transitions.jsonl \
    --checkpoint policy.json \
    --episodes 5 \
    --seed 7
```

Replace `experiment.jsonl` with the path to a recorded experiment log.

## Performance Evaluation

The evaluation framework compares four prefetching strategies:

| Policy | Approach |
|---|---|
| No-prefetch | Baseline without explicit prefetching |
| Heuristic | Sequential access rules |
| Adaptive | Adaptive sequential prefetching |
| RL | Trained Q-learning policy |

Experiments measure demand-read latency, execution time, submitted and rejected requests, and newly resident prefetched-range bytes.

Preliminary experiments showed that the adaptive policy achieved lower mean demand-read latency than the no-prefetch baseline, but introduced additional execution overhead. The trained RL policy did not consistently outperform conventional strategies.

Detailed experimental results and measurement caveats are available in [Result.md](Result.md).

## Testing

The project includes automated tests covering:

- Event parsing and tracefs collection
- Feature extraction and workload generation
- Reinforcement learning and transition generation
- Prefetch validation, execution and duplicate suppression
- Pipeline integration and online experiments
- Benchmarking and performance metrics