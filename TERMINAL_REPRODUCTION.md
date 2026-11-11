# Terminal-Only Reproduction Guide

This guide runs the project from a Mac terminal while using the Linux UTM
virtual machine over SSH. It reproduces the controlled sequential experiment,
trains the RL checkpoint, evaluates it, calculates summary results, and
restores the original Linux block-device readahead setting.

The commands assume:

- Mac project path: `/Users/saumyadalsania/WORK/Projects/RL-based-Disk-I-O-prefetching-for-OS`
- Linux user: `infinix`
- UTM Linux IP: `192.168.64.2`
- Linux project path: `~/RL-based-Disk-I-O-prefetching-for-OS`
- Test file: `~/io_test.bin`

## 1. Connect from the Mac terminal

Open a Mac Terminal and connect to Linux:

```bash
ssh infinix@192.168.64.2
ssh hanee2006@192.168.64.2
```

In the Linux SSH shell:

```bash
cd ~/RL-based-Disk-I-O-prefetching-for-OS
source .venv/bin/activate


cd ~/RL-based-Disk-I-O-prefetching-for-OS
source .venv/bin/activate
```

## 2. Sync Mac changes to Linux

Use a second Mac Terminal window:

```bash
rsync -avz --progress \
  --exclude '.venv' \
  --exclude '__pycache__' \
  /Users/saumyadalsania/WORK/Projects/RL-based-Disk-I-O-prefetching-for-OS/ \
  infinix@192.168.64.2:~/RL-based-Disk-I-O-prefetching-for-OS/


rsync -avz --progress \
  --exclude '.venv' \
  --exclude '__pycache__' \
  ~/Desktop/RL-based-Disk-I-O-prefetching-for-OS/ \
  hanee2006@192.168.64.2:~/RL-based-Disk-I-O-prefetching-for-OS/
```

Return to the Linux SSH terminal and verify the code:

```bash
cd ~/RL-based-Disk-I-O-prefetching-for-OS
source .venv/bin/activate
python -m pytest -q
```

## 3. Prepare Linux

Create the test file if it does not exist:

```bash
mkdir -p data models results
test -f "$HOME/io_test.bin" || \
  dd if=/dev/urandom of="$HOME/io_test.bin" \
  bs=1M count=256 conv=fdatasync status=progress
```

Find the device containing the test file and save its original readahead:

```bash
DEVICE=$(findmnt -no SOURCE --target "$HOME/io_test.bin")
ORIGINAL_RA=$(sudo blockdev --getra "$DEVICE")
printf 'device=%s original_readahead=%s\n' "$DEVICE" "$ORIGINAL_RA"
```

Disable block-device readahead for the controlled experiment:

```bash
sudo blockdev --setra 0 "$DEVICE"
test "$(sudo blockdev --getra "$DEVICE")" = 0
```

## 4. Train from an online measured run

The online run records feature snapshots, policy actions, demand-read latency,
and executor status in one timeline:

```bash
python -m integration.online_experiment \
  "$HOME/io_test.bin" \
  --pattern sequential \
  --policy adaptive \
  --live \
  --prefetch-every 64 \
  --prefetch-chunk-bytes 65536 \
  --output results/training-online.jsonl \
  --prefetch-log results/training-prefetch.jsonl
```

Build measured transitions and train a JSON checkpoint:

```bash
python -m rl.build_transitions \
  results/training-online.jsonl \
  data/training-transitions.jsonl

python -m rl.train \
  data/training-transitions.jsonl \
  --checkpoint models/policy.json \
  --episodes 5 \
  --seed 7
```

## 5. Run matched baseline and RL measurements

Each command requests cache eviction before its run. Run the baseline:

```bash
python -m integration.online_experiment \
  "$HOME/io_test.bin" \
  --pattern sequential \
  --policy no_prefetch \
  --live \
  --output results/rl-disabled-baseline.jsonl \
  --prefetch-log results/rl-disabled-baseline-prefetch.jsonl
```

Run the trained RL policy with the same workload and disabled readahead:

```bash
python -m integration.online_experiment \
  "$HOME/io_test.bin" \
  --pattern sequential \
  --policy rl \
  --model models/policy.json \
  --live \
  --prefetch-every 64 \
  --prefetch-chunk-bytes 65536 \
  --output results/rl-disabled-trained.jsonl \
  --prefetch-log results/rl-disabled-trained-prefetch.jsonl
```

For a repeatable comparison instead of manually pairing commands:

```bash
python -m integration.compare_online \
  "$HOME/io_test.bin" \
  --pattern sequential \
  --repetitions 3 \
  --live \
  --prefetch-every 64 \
  --prefetch-chunk-bytes 65536 \
  --output-dir results/rl-disabled-comparison
```

## 6. Calculate results

Summarize repeated runs:

```bash
python - <<'PY'
import json
from pathlib import Path

rows = json.loads(
    Path("results/rl-disabled-comparison/summary.json").read_text()
)
for policy in ("no_prefetch", "adaptive"):
    selected = [row for row in rows if row["policy"] == policy]
    print(
        policy,
        "mean_latency_us=",
        sum(row["average_demand_latency_us"] for row in selected) / len(selected),
        "mean_wall_time_us=",
        sum(row["wall_time_us"] for row in selected) / len(selected),
    )
PY
```

For a direct baseline/RL calculation from saved JSON output:

```bash
python - <<'PY'
baseline = [55.2838134765625, 53.76380920410156, 53.51258850097656]
rl = [41.37519836425781, 40.67481994628906, 41.23908996582031]
baseline_wall = [13.858990, 10.683651, 10.807951]
rl_wall = [10.287346, 10.136461, 10.206235]

mean = lambda values: sum(values) / len(values)
latency_gain = (mean(baseline) - mean(rl)) / mean(baseline) * 100
wall_gain = (mean(baseline_wall) - mean(rl_wall)) / mean(baseline_wall) * 100
print(f"mean baseline latency: {mean(baseline):.3f} us")
print(f"mean RL latency:       {mean(rl):.3f} us")
print(f"latency improvement:   {latency_gain:.2f}%")
print(f"mean baseline wall:    {mean(baseline_wall):.3f} s")
print(f"mean RL wall:          {mean(rl_wall):.3f} s")
print(f"wall-time improvement: {wall_gain:.2f}%")
PY
```

## 7. Restore Linux readahead

Always restore the saved value, even after an interrupted experiment:

```bash
sudo blockdev --setra "$ORIGINAL_RA" "$DEVICE"
printf 'restored_readahead=%s\n' "$(sudo blockdev --getra "$DEVICE")"
```

For the recorded experiment, the original value was `16384` sectors:

```bash
sudo blockdev --setra 16384 /dev/mapper/ubuntu--vg-ubuntu--lv
```

## Recorded results

The controlled Linux UTM experiment used:

- 256 MiB test file
- Sequential 4 KiB reads
- Three paired runs
- Cache reset requested and supported for every run
- Block-device readahead disabled: `0`
- Original readahead restored afterward: `16384`
- RL prefetch interval: every 64 reads
- Prefetch chunk: 65,536 bytes

| Metric | No prefetch mean | Trained RL mean | Change |
|---|---:|---:|---:|
| Demand latency | 54.187 us | 41.096 us | 24.16% lower |
| Wall time | 11.784 s | 10.210 s | 13.35% lower |

The result supports an improvement for this specific Linux UTM workload with
kernel block-device readahead disabled. It does not establish that RL is
better on all kernels, filesystems, storage devices, or workloads. Re-run
with readahead enabled and with random/repeated workloads before making a
general performance claim.
