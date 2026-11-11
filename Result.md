# Reinforcement Learning-Based Disk I/O Prefetching for Linux

## 1. Project Overview

### 1.1 Project Title
**Reinforcement Learning-Based Disk I/O Prefetching for Linux**

### 1.2 Introduction

Disk I/O (Input/Output) operations involve reading data from and writing data to storage devices such as HDDs and SSDs. These operations can introduce latency because storage devices are generally slower than the CPU and RAM.

When an application requests data that is not already available in memory, the operating system may need to retrieve it from the storage device. This increases the time required to complete the operation.

To reduce this delay, operating systems use caching and read-ahead mechanisms. Prefetching is another technique in which data expected to be accessed in the near future is loaded into memory in advance.

This project aims to develop a Reinforcement Learning (RL)-based disk I/O prefetching system for Linux. The system observes file access patterns, extracts relevant features, predicts potential future data requirements, and uses an RL-based decision engine to select prefetch actions.

The selected actions are executed through Linux file-access advisory interfaces. The system evaluates its behavior using demand-read latency and page-cache residency measurements.

### 1.3 Project Objectives

The main objectives are:

1. Collect and analyze disk I/O activity in a Linux environment.
2. Extract useful features from observed I/O access patterns.
3. Identify sequential and other file access patterns.
4. Generate candidate future file regions for prefetching.
5. Implement a Reinforcement Learning-based decision engine.
6. Execute prefetch requests using Linux system interfaces.
7. Measure demand-read latency and prefetch behavior.
8. Evaluate the effectiveness of different prefetching policies.
9. Use performance feedback to improve future prefetch decisions.

---

## 2. System Architecture

The project is divided into the following major modules:

1. I/O Data Collection
2. Event Parsing and Normalization
3. Feature Extraction
4. Prefetch Candidate Generation
5. RL Decision Engine
6. Prefetch Executor
7. Evaluation and Feedback

### 2.1 Overall Workflow

```text
              Linux I/O Activity
                      |
                      v
              I/O Data Collector
                      |
                      v
               Event Parser
                      |
                      v
             Feature Extraction
                      |
                      v
          Prefetch Candidate Generation
                      |
                      v
             RL Decision Engine
                      |
                      v
              Action Selection
                      |
                      v
              Prefetch Executor
                      |
                      v
           Linux POSIX_FADV_WILLNEED
                      |
                      v
               Demand Read
                      |
                      v
          Performance Measurement
                      |
                      v
         Latency and Cache Residency
                      |
                      v
             Evaluation Feedback
```

**Note:** The current implementation has two separate input paths. The tracefs collector collects actual Linux block I/O events, while the controlled online experiment generates synthetic events containing known file offsets. The online experiment does not yet directly consume the tracefs collector output.

---

## 3. Development Environment and Technologies

The project was developed and tested using the following environment:

| Component | Technology |
|---|---|
| Operating System | Ubuntu Linux |
| Virtualization | UTM |
| Host Machine | MacBook Air M3 |
| Architecture | ARM64 / AArch64 |
| Programming Language | Python 3.14.4 |
| Testing Framework | Pytest |
| Kernel I/O Monitoring | Linux tracefs |
| File Prefetching | POSIX_FADV_WILLNEED |
| Cache Residency Measurement | Linux mincore() |
| Reinforcement Learning | Q-learning |
| Data Format | JSON / JSONL |

### 3.1 Linux Environment

The experiments are executed inside an Ubuntu virtual machine running on an Apple Silicon Mac.

The Linux environment provides access to kernel tracing interfaces and file-access advisory operations required by the project.

The test workload is stored in:

```text
$HOME/io_test.bin
```

The test file has a size of 256 MiB.

---

## 4. Module 1: I/O Data Collection

### 4.1 Purpose

The I/O Data Collection module observes block-level I/O activity in Linux.

Linux provides an interface called tracefs, which exposes kernel tracing events.

The project uses tracefs to collect block I/O events.

### 4.2 Tracepoints Used

The following block I/O tracepoints are used:

| Tracepoint | Description |
|---|---|
| block_bio_queue | Records when a block I/O operation is queued |
| block_rq_issue | Records when a request is issued to the block device |
| block_rq_complete | Records when a request completes |

### 4.3 Implementation

The collector is implemented in:

```text
collector/
    tracefs_collector.py
    event_parser.py
```

The collector performs the following operations:

1. Accesses Linux tracefs.
2. Enables the required block I/O tracepoints.
3. Collects generated kernel events.
4. Parses and normalizes the collected events.
5. Records event information for further processing.
6. Restores tracepoint states after collection.

### 4.4 Live Collection Results

A live tracefs collection experiment produced the following results:

| Metric | Count |
|---|---:|
| Total events | 184,853 |
| block_bio_queue | 92,435 |
| block_rq_issue | 46,207 |
| block_rq_complete | 46,211 |
| READ operations | 184,791 |
| WRITE operations | 50 |
| OTHER operations | 12 |

Additional observations:

- Collection metadata status was 0.
- Skipped line count was 0.
- Tracepoint states were restored after collection.

### 4.5 Limitation

Block-level tracepoints provide device-level information such as device identifiers and sector addresses. They do not automatically provide reliable file IDs and file-relative offsets for every event.

Therefore, the current tracefs collector and controlled file-level online experiment operate as separate input paths.

---

## 5. Module 2: Event Parsing and Normalization

### 5.1 Purpose

Raw kernel tracing events are converted into structured records that can be processed by the feature extraction module.

### 5.2 Implementation

The event parser extracts and normalizes information such as:

- Event type
- Timestamp
- Read/write operation
- Device information
- Sector address
- Request size, where available

The normalized event representation provides a consistent format for downstream processing.

### 5.3 Files

```text
collector/
    event_parser.py

tests/
    test_event_parser.py
    fixtures/
        normalized_trace.jsonl
```

The parser is tested using predefined trace fixtures and unit tests.

---

## 6. Module 3: Feature Extraction

### 6.1 Purpose

The Feature Extraction module converts observed I/O events into numerical features describing the application's access behavior.

These features are used by the prefetching policies and RL decision engine.

### 6.2 Features Extracted

The implemented feature extraction system includes:

| Feature | Description |
|---|---|
| Sequential Run Length | Number of consecutive sequential accesses |
| Sequential Transitions | Number of sequential transitions observed |
| Sequentiality | Indicates how strongly accesses follow a sequential pattern |
| Recent Read Frequency | Frequency of recent read operations |
| Interarrival Time | Time interval between consecutive accesses |
| Mean Interarrival Time | Average interval between accesses |
| Working Set | Estimated amount of actively accessed data |
| Page Frequency | Frequency of access to a page |
| Reuse Distance | Number of distinct pages accessed since a previous page access |
| Access Size | Size of the current access |

### 6.3 Sequential Access Detection

Sequential access occurs when file blocks are accessed in an ordered manner.

Example:

```text
Block 1 -> Block 2 -> Block 3 -> Block 4
```

Random access occurs when blocks are accessed in an irregular order.

Example:

```text
Block 1 -> Block 50 -> Block 8 -> Block 100
```

Identifying sequentiality helps the system generate future prefetch candidates.

### 6.4 Prefetch Candidate Generation

The feature extractor also generates possible future file regions that can be prefetched.

Each candidate contains information such as:

- Candidate ID
- File ID
- Starting offset
- Length in bytes
- Confidence
- Rank
- Reason for candidate generation

The candidate information is passed to the decision engine.

---

## 7. Module 4: Reinforcement Learning Decision Engine

### 7.1 Purpose

The RL Decision Engine determines whether prefetching should be performed and selects an appropriate prefetch action.

Instead of relying exclusively on fixed rules, the system uses a Q-learning-based agent.

### 7.2 Reinforcement Learning Concepts

The implementation uses the following RL concepts:

| Concept | Meaning in the Project |
|---|---|
| Agent | Q-learning-based decision-making component |
| Environment | Controlled file I/O workload |
| State | Extracted I/O access features |
| Action | Selected prefetch action |
| Reward | Feedback based on measured performance |
| Policy | Strategy used to select actions |
| Q-table | Stores estimated values of state-action pairs |

### 7.3 Q-Learning Algorithm

Q-learning is a model-free reinforcement learning algorithm that estimates the value of performing an action in a particular state.

The Q-value update equation is:

\[
Q(s,a) \leftarrow Q(s,a) +
\alpha \left[
r + \gamma \max_{a'}Q(s',a')-Q(s,a)
\right]
\]

Where:

- \(s\): Current state
- \(a\): Selected action
- \(r\): Reward
- \(s'\): Next state
- \(\alpha\): Learning rate
- \(\gamma\): Discount factor
- \(Q(s,a)\): Estimated value of the selected action

### 7.4 Training Configuration

The previous RL training experiment used:

| Parameter | Value |
|---|---:|
| Algorithm | Q-learning |
| Learning Rate | 0.1 |
| Discount Factor | 0.9 |
| Epsilon | 0.1 |
| Training Episodes | 5 |
| Random Seed | 7 |

### 7.5 Transition Generation

The RL training process uses transitions containing:

```text
State
Action
Reward
Next State
```

A transition-generation module converts experiment logs into these records.

The following command was used:

```bash
python3 -m rl.build_transitions \
    /tmp/prefetch-online-verify/sequential-adaptive-1.jsonl \
    "$HOME/prefetch-transitions.jsonl"
```

The command generated:

```text
65,536 transitions
```

### 7.6 Reward Function Used in the Previous Training Run

The initial reward function was latency-based.

\[
R = -\frac{\text{Demand Latency}}{100}
\]

An additional penalty was applied when prefetch requests were rejected or failed.

This means the previous training process used demand latency and request failure information as feedback.

**Important:** The initial reward function does not directly use measured useful prefetched bytes. Integrating the new cache-residency measurement into the RL reward is still pending.

### 7.7 Model Training

The RL agent was trained using:

```bash
python3 -m rl.train \
    "$HOME/prefetch-transitions.jsonl" \
    --checkpoint "$HOME/rl-verified-policy.json" \
    --episodes 5 \
    --seed 7
```

The resulting checkpoint was saved at:

```text
$HOME/rl-verified-policy.json
```

The saved checkpoint contains the Q-table and training configuration.

### 7.8 Offline and Online Behavior

The current implementation uses two distinct stages:

**Offline Training:**

- Previously recorded transitions are loaded.
- The Q-learning algorithm updates its Q-values.
- The trained Q-table is saved as a checkpoint.

**Online Experiment:**

- The saved checkpoint is loaded.
- The agent receives newly extracted I/O features.
- It selects prefetch actions.
- The executor performs the selected actions.
- Demand-read latency is measured.

The current online experiment does not automatically generate a new checkpoint or retrain the model after every live run.

---

## 8. Module 5: Prefetch Executor

### 8.1 Purpose

The Prefetch Executor converts selected actions into actual Linux prefetch requests.

### 8.2 Linux Interface Used

The project uses:

```python
os.posix_fadvise(
    fd,
    offset,
    length,
    os.POSIX_FADV_WILLNEED
)
```

`POSIX_FADV_WILLNEED` is an advisory interface that informs the operating system that a specified file region is expected to be needed soon.

Linux may initiate read-ahead or bring the requested data into the page cache.

### 8.3 Execution Workflow

1. Receive the selected prefetch action.
2. Validate the file and requested region.
3. Check request constraints.
4. Apply duplicate-request suppression.
5. Reserve the prefetch submission budget.
6. Submit the advisory request.
7. Record the execution result.
8. Release the file descriptor lease.

### 8.4 Execution Statuses

The executor records different outcomes:

| Status | Meaning |
|---|---|
| SUBMITTED | The advisory request was accepted |
| REJECTED | The request was rejected by validation or execution constraints |
| ERROR | An execution error occurred |
| DRY_RUN | The request was simulated without actual submission |
| NO_PREFETCH | No prefetch action was selected |

**Important:** SUBMITTED does not guarantee that data became resident in RAM or that the prefetch improved performance.

### 8.5 Additional Executor Features

The implementation includes:

- File registration
- Request validation
- Duplicate suppression
- Submission budget management
- Error handling
- Execution logging
- Dry-run support

### 8.6 Live Prefetching

The online experiment uses the `--live` argument to enable actual prefetch submission.

Without `--live`, the experiment operates in dry-run mode.

---

## 9. Module 6: Controlled Online Experiment

### 9.1 Purpose

The controlled online experiment evaluates prefetching using a real file workload.

It combines feature extraction, policy decisions, prefetch execution and demand-read measurement in one experiment.

### 9.2 Implementation

The main implementation is:

```text
integration/
    online_experiment.py
    compare_online.py
```

### 9.3 Workload Configuration

The controlled experiment uses:

| Parameter | Value |
|---|---:|
| Test File | io_test.bin |
| File Size | 256 MiB |
| Block Size | 4096 bytes |
| Number of Reads | 65,536 |
| Prefetch Chunk Size | 65,536 bytes |
| Prefetch Budget | 32 MiB |
| Prefetch Interval | Every 16 accesses |

The workload generator supports:

- Sequential access
- Random access
- Repeated access

### 9.4 Experiment Workflow

1. Open the test file.
2. Generate the required access sequence.
3. Request a best-effort cache reset when configured.
4. Generate a synthetic block I/O event with a known file offset.
5. Extract the current access features.
6. Generate prefetch candidates.
7. Ask the selected policy to choose an action.
8. Convert the decision into a prefetch request.
9. Execute the request in dry-run or live mode.
10. Read the requested file block.
11. Measure demand-read latency.
12. Record the experiment result.

### 9.5 Demand-Read Latency

Demand-read latency is measured using Python's high-resolution performance counter.

Conceptually:

```python
started = time.perf_counter_ns()

stream.seek(offset)
read_bytes = len(stream.read(block_size))

latency_us = (
    time.perf_counter_ns() - started
) // 1000
```

The result is recorded in microseconds.

### 9.6 Online Experiment Output

The experiment records:

- Sequence number
- File offset
- Number of bytes read
- Demand-read latency
- Selected action
- Decision reason
- Extracted snapshot
- Prefetch execution status
- Timestamp

The results are stored in JSONL format.

---

## 10. Module 7: Cache Residency Measurement

### 10.1 Purpose

A major objective of the project is to evaluate whether prefetched data becomes available in memory before the application requests it.

Measuring only whether the Linux advisory request was accepted is insufficient.

Therefore, the project includes a page-cache residency measurement mechanism.

### 10.2 Linux mincore()

The project uses Linux `mincore()` through Python's `ctypes` interface.

`mincore()` reports whether mapped file pages are currently resident in memory.

The implementation accounts for:

- System page size
- Page-aligned memory mappings
- Requested file offsets
- Requested lengths
- File-size boundaries
- Final partial pages
- Unsupported measurement environments

The Ubuntu system used in the experiment reports a page size of 4096 bytes.

### 10.3 Newly Resident Prefetched-Range Accounting

The implementation was improved to avoid counting pages that were already resident before explicit prefetch submission.

The current measurement follows this process:

1. Check residency of the requested prefetch range before submission.
2. Identify pages that were initially nonresident.
3. Submit the prefetch request.
4. Track eligible ranges only when the executor returns `SUBMITTED`.
5. Before a later demand read, check page residency again.
6. Count only newly resident bytes overlapping eligible prefetched ranges.
7. Avoid counting the same bytes more than once.

The output field is:

```text
useful_bytes
```

If residency measurement is unavailable, the value is recorded as `null`.

### 10.4 Measurement Limitation

Page residency is not proof that an explicit prefetch request caused the page to become resident.

Other mechanisms, such as Linux automatic read-ahead or unrelated file access, may also cause pages to become resident.

Therefore, `useful_bytes` is treated as an estimate of newly resident prefetched-range bytes rather than a definitive causal cache-hit measurement.

---

## 11. Performance Evaluation

### 11.1 Policies Compared

The implementation supports four policies:

| Policy | Description |
|---|---|
| No-Prefetch | Does not issue prefetch requests |
| Heuristic | Uses sequential access rules |
| Adaptive | Uses an adaptive sequential prefetch strategy |
| RL | Uses the trained Q-learning policy |

### 11.2 Performance Metrics

The online experiment measures:

- Average demand-read latency
- Median demand-read latency
- Total number of reads
- Number of prefetch decisions
- Number of submitted requests
- Number of rejected requests
- Total wall-clock execution time
- Useful prefetched bytes, where measurable

### 11.3 Previous No-Prefetch vs Adaptive Results

Three repetitions were conducted using the sequential workload.

| Repetition | No-Prefetch Average Latency (µs) | Adaptive Average Latency (µs) | No-Prefetch Wall Time (µs) | Adaptive Wall Time (µs) |
|---|---:|---:|---:|---:|
| 1 | 1.3763 | 0.6387 | 7,032,973 | 7,136,568 |
| 2 | 0.5746 | 0.7334 | 6,830,821 | 7,214,093 |
| 3 | 0.6464 | 0.7159 | 6,792,102 | 7,285,973 |
| Mean | 0.8651 | 0.6960 | 6,885,299 | 7,212,245 |

The adaptive policy showed lower mean demand-read latency in these three runs, but its mean wall-clock time was higher.

These measurements are preliminary and do not establish statistically significant performance improvement.

### 11.4 Previous RL Results

The trained RL policy was also tested in three live online experiments.

| Repetition | Average Demand Latency (µs) | Wall Time (µs) |
|---|---:|---:|
| 1 | 0.8690 | 7,407,527 |
| 2 | 1.3161 | 7,372,148 |
| 3 | 0.7221 | 7,356,729 |
| Mean | 0.9691 | 7,378,801 |

In these preliminary runs, the adaptive policy had lower mean demand-read latency than the RL policy.

Further testing and improved reward feedback are required before drawing conclusions about the effectiveness of RL-based prefetching.

### 11.5 Cache Residency Experiment

A subsequent live experiment was performed after introducing the improved newly-resident byte accounting.

Configuration:

- Pattern: Sequential
- Policy: Heuristic
- Mode: Live
- Total reads: 65,536
- Prefetch chunk: 65,536 bytes
- Prefetch budget: 32 MiB
- Prefetch interval: 16 accesses

Results:

| Metric | Result |
|---|---:|
| Total Reads | 65,536 |
| Submitted Prefetch Requests | 4,095 |
| Average Demand Latency | 1.4855 µs |
| Newly Resident Useful Bytes | 0 |
| Unavailable Measurements | 0 |

All 4,095 prefetch requests were recorded as `SUBMITTED`.

However, none of the demand reads met the strict newly-resident accounting criteria.

One possible explanation is that Linux automatic read-ahead had already made the upcoming pages resident. This has not yet been conclusively established.

---

## 12. Testing and Validation

### 12.1 Unit and Integration Testing

The project includes tests for:

- Event parsing
- Tracefs collection
- Feature extraction
- Metrics calculation
- Workload generation
- Prefetch execution
- RL logic
- Online experiments
- Comparison experiments

### 12.2 Test Execution

The complete test suite is executed using:

```bash
python3 -m pytest -q
```

### 12.3 Latest Test Results

The complete test suite produced:

```text
137 passed in 0.66s
```

Additional validation performed:

- Live tracefs collection
- Event normalization
- Synthetic workload generation
- Dry-run prefetch pipeline
- Live Linux prefetch submission
- RL transition generation
- RL checkpoint training
- RL online inference
- Demand-read latency measurement
- Linux mincore() availability
- Page-residency detection
- Newly resident byte accounting
- Duplicate byte-accounting prevention
- Unsupported-platform measurement handling

The online experiment regression tests also passed.

---

## 13. Current Project Limitations

The following limitations are important when interpreting the current implementation.

### 13.1 Tracefs Integration

The tracefs collector gathers actual Linux block I/O events, but the current controlled online experiment generates synthetic events with known file-relative offsets.

A complete tracefs-to-file-level online RL pipeline is not yet implemented.

### 13.2 Prefetch Advisory Behavior

`POSIX_FADV_WILLNEED` is advisory.

A successful submission does not guarantee that all requested data is immediately available in memory.

### 13.3 Cache Reset

`POSIX_FADV_DONTNEED` is used as a best-effort cache-eviction hint.

A successful call does not guarantee that the entire file cache has been cleared.

### 13.4 Cache Residency Attribution

`mincore()` reports page residency but cannot establish that a particular prefetch request caused the page to become resident.

The current useful-byte accounting reduces false credit by considering pre-submission residency, but it does not establish causation.

### 13.5 RL Feedback Integration

The previously trained RL model uses a latency-based reward with rejection/error penalties.

The new useful-byte measurement has not yet been incorporated into the RL reward function.

### 13.6 Online Learning

The current RL model is trained offline using recorded transitions.

During online experiments, the saved checkpoint is used to select actions. The experiment does not automatically retrain and save the model after every run.

---

## 14. Remaining Work

The following tasks are planned to complete the project:

1. **Control automatic read-ahead:** Evaluate the controlled workload using `POSIX_FADV_RANDOM` on the demand-read descriptor while preserving explicit `POSIX_FADV_WILLNEED` requests.
2. **Validate cache-residency measurements:** Run a controlled live experiment and investigate whether newly resident prefetched-range bytes can be detected.
3. **Improve the RL reward function:** Incorporate useful-byte measurements alongside demand latency and request-failure penalties.
4. **Retrain the RL model:** Generate updated transitions and save a new checkpoint.
5. **Final policy comparison:** Compare no-prefetch, heuristic/adaptive and RL policies using consistent workloads and experimental settings.
6. **Final evaluation:** Analyze latency, useful prefetched bytes, rejected requests and execution overhead.

---

## 15. Conclusion

The project currently provides a working prototype of a Linux disk I/O prefetching system with a Q-learning-based decision engine.

The implemented system supports I/O event collection through tracefs, feature extraction, prefetch candidate generation, RL policy decisions, Linux advisory prefetch execution and online performance measurement.

A controlled file-based experiment has been implemented to evaluate prefetching policies. The system has also been extended with Linux page-residency measurement using `mincore()` to estimate whether previously nonresident prefetched-range bytes become resident before subsequent demand reads.

The complete automated feedback-driven RL learning loop and final demonstration of RL performance improvement remain under development.

The current implementation establishes the core architecture and provides a foundation for evaluating intelligent prefetching decisions on Linux.