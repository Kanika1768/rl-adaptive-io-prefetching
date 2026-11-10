# Dependencies and Installation Guide

## RL-Based Disk I/O Prefetching for Linux

This document defines the development environment, system dependencies, Python packages, and installation procedures for all five team members.

The project uses real-time Linux I/O observations, workload feature extraction, a Reinforcement Learning agent, Linux file-prefetching APIs, and a benchmarking framework.

## 1. Supported Environments

| Environment | Purpose | Support |
|---|---|---|
| Ubuntu 24.04 LTS x86-64 | Linux integration and benchmarking | Primary |
| Ubuntu 24.04 LTS ARM64 | Linux development and integration | Supported, subject to tracing compatibility |
| macOS Apple Silicon | Python development, RL and testing | Development only |
| Windows 10/11 | Python development and testing | Optional; use WSL2 for Linux testing |

**Important:** Real Linux kernel tracing and file-prefetch execution must be validated on Linux. macOS and Windows development environments cannot directly replace Linux kernel tracing.

Virtual machines are useful for integration testing, but storage performance measured in a VM must not be presented as native Linux storage performance.

---

## 2. Project Dependency Strategy

The project has four dependency groups:

1. Common Python packages used by most modules.
2. RL-specific packages used by the RL agent.
3. Linux system packages used for tracing, compilation and benchmarking.
4. Optional development tools.

Do not install every optional package on every machine.

### Dependency ownership

| Member | Required dependencies |
|---|---|
| Member 1 — I/O Collector | Linux tracing tools, Python, optional C compiler |
| Member 2 — Feature Engineering | Python standard library; pytest for tests |
| Member 3 — RL Agent | Python, NumPy, PyTorch, optional Gymnasium |
| Member 4 — Prefetch Executor | Linux, Python, optional C compiler and Linux headers |
| Member 5 — Evaluation | Python, NumPy, Pandas, Matplotlib, fio |

The current `features/` implementation for Member 2 intentionally uses only
Python's standard library. `pytest` is needed to run its tests; NumPy, Pandas
and Pydantic are not runtime requirements for this module. Install optional
packages only when another project component needs them.

All members should use the same Python minor version and the repository's pinned dependencies.

---

## 3. Ubuntu 24.04 LTS Installation

Ubuntu is the primary integration platform.

### 3.1 Update the operating system

```bash
sudo apt update
sudo apt upgrade
```

Check the operating system and architecture:

```bash
cat /etc/os-release
uname -m
uname -r
```

Expected architecture:

- `x86_64` for Intel/AMD systems.
- `aarch64` for ARM64 systems.

### 3.2 Install common system dependencies

```bash
sudo apt install -y \
  git \
  curl \
  build-essential \
  pkg-config \
  python3 \
  python3-venv \
  python3-pip \
  python3-dev \
  fio \
  sysstat \
  linux-headers-$(uname -r)
```

These packages provide:

- Git for version control.
- Build tools for optional C components.
- Python and virtual environments.
- fio for storage workloads.
- sysstat for system performance monitoring.
- Kernel headers for compatible kernel-development and tracing workflows.

If the exact kernel-header package is unavailable, inspect the active kernel and available packages before changing the kernel or installing a different header version.

### 3.3 Install Linux tracing tools

Try installing bpftrace and BCC tools:

```bash
sudo apt install -y bpftrace bpfcc-tools
```

Verify the installations:

```bash
bpftrace --version
command -v bpftrace
```

BCC commands may be installed under distribution-specific names. Check available commands:

```bash
dpkg -L bpfcc-tools 2>/dev/null | grep '/bin/'
```

Look for tools such as `biosnoop`, `biolatency`, or `biosnoop-bpfcc`, depending on the package version.

If these tools are unavailable, inspect the package index:

```bash
apt-cache policy bpftrace bpfcc-tools
apt-cache search bpfcc
```

Do not assume the same BCC executable names or installation packages are available on every Ubuntu image.

### 3.4 Verify tracing support

Check the kernel:

```bash
uname -r
```

Check whether tracefs is available:

```bash
mount | grep tracefs
ls /sys/kernel/tracing
```

If tracefs is not mounted and the system permits it:

```bash
sudo mount -t tracefs tracefs /sys/kernel/tracing
```

Inspect available block tracepoints:

```bash
sudo cat /sys/kernel/tracing/available_events | grep '^block:'
```

The exact tracepoints depend on the running kernel.

If the tracepoints or BPF features needed by the project are unavailable, document the limitation and select a compatible tracing method. Do not proceed as if tracing were working merely because the package installed successfully.

### 3.5 Check fio

```bash
fio --version
```

The benchmark scripts should use a dedicated test directory and explicitly configure file sizes, access patterns, and runtime.

Never run destructive fio workloads against a production device or a raw disk.

---

## 4. Python Environment

Use **Python 3.12** for the project wherever possible.

Check the version:

```bash
python3 --version
```

If Python 3.12 is not available under that command, use the distribution's available Python installation or install Python 3.12 through a documented, supported method.

Do not replace the operating system's system Python.

### 4.1 Create a virtual environment

From the repository root:

```bash
python3 -m venv .venv
source .venv/bin/activate
```

If the executable is specifically named `python3.12`, use:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
```

Upgrade pip:

```bash
python -m pip install --upgrade pip
```

Verify:

```bash
python --version
python -m pip --version
```

All Python dependencies must be installed inside `.venv`.

### 4.2 Common Python dependencies

The initial common dependency set is:

```text
numpy
pandas
PyYAML
pydantic
pytest
matplotlib
psutil
```

Install them:

```bash
pip install numpy pandas PyYAML pydantic pytest matplotlib psutil
```

Purpose:

| Package | Purpose |
|---|---|
| NumPy | Numerical computation |
| Pandas | Trace and benchmark analysis |
| PyYAML | Configuration loading |
| Pydantic | Event and action schema validation |
| pytest | Unit and integration tests |
| Matplotlib | Performance plots |
| psutil | Process and resource monitoring |

These are the initial dependencies. Once the repository stabilizes, the team should pin tested versions in `requirements.txt` or use a lockfile.

---

## 5. RL Dependencies

Member 3 owns the RL dependency setup.

### 5.1 PyTorch

Activate the project's virtual environment:

```bash
source .venv/bin/activate
pip install torch
```

Verify the installation:

```bash
python -c "import torch; print(torch.__version__)"
```

Check whether CUDA is available:

```bash
python -c "import torch; print(torch.cuda.is_available())"
```

CUDA is not required for this project. CPU training is sufficient for an initial small RL model.

### 5.2 Optional Gymnasium

Install Gymnasium only if the agent uses its environment interface:

```bash
pip install gymnasium
```

The project can also implement a lightweight custom environment without Gymnasium.

### 5.3 RL design constraints

- Begin with a small discrete action space.
- Use synthetic workloads for initial training.
- Keep training separate from the real-time event collector.
- Start with offline training and inference-only integration.
- Enable online learning only after reward calculation and outcome association have been validated.

A large GPU or distributed training framework is not required.

---

## 6. macOS Apple Silicon Setup

The Mac users can independently implement feature extraction, RL, schema validation, and benchmarking analysis.

They should not assume macOS tracing provides the same information as Linux block-layer tracing.

### 6.1 Install developer tools

Install Apple's command-line tools:

```bash
xcode-select --install
```

If Homebrew is installed, install the required utilities:

```bash
brew install git python@3.12
```

Verify:

```bash
python3.12 --version
git --version
```

### 6.2 Create the environment

From the repository root:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
```

Install common dependencies:

```bash
pip install numpy pandas PyYAML pydantic pytest matplotlib psutil
```

Install PyTorch for the RL member:

```bash
pip install torch
```

Apple Silicon acceleration through PyTorch's MPS backend is optional. Verify availability:

```bash
python -c "import torch; print(torch.backends.mps.is_available())"
```

If it returns `False`, CPU execution is fine for the initial model.

### 6.3 What Mac developers should test

- Feature extraction from synthetic or replayed events.
- RL state/action validation.
- Training on small synthetic workloads.
- Reward calculation.
- Benchmark CSV parsing and plotting.
- Unit tests and API contracts.

Do not use macOS benchmark results as substitutes for Linux kernel tracing or Linux prefetching results.

---

## 7. Optional Windows Setup

Windows developers can work on platform-independent modules directly.

For Linux tracing and prefetching, use a compatible Linux environment. WSL2 is useful for development but may not expose all required kernel tracing features or reproduce native storage behavior.

### 7.1 Native Windows Python environment

Install Python 3.12 and Git.

From PowerShell, create a virtual environment:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
```

Install common dependencies:

```powershell
pip install numpy pandas PyYAML pydantic pytest matplotlib psutil
```

For the RL module:

```powershell
pip install torch
```

Use native Windows only for modules that do not require Linux-specific system calls or kernel tracing.

### 7.2 WSL2

If using WSL2, install a supported Ubuntu distribution and follow the Ubuntu instructions in this document.

Verify the environment:

```bash
uname -a
cat /etc/os-release
```

Before using WSL2 for collection, confirm that the required tracepoints and BPF capabilities are accessible. If not, use a native Linux integration machine.

---

## 8. Common Environment Validation

Every member should run the following from the activated virtual environment:

```bash
python --version
python -c "import numpy, pandas, yaml, pydantic, pytest, matplotlib, psutil"
python -c "print('Common dependencies OK')"
```

For the RL member:

```bash
python -c "import torch; print('PyTorch:', torch.__version__)"
```

For the Linux collector:

```bash
bpftrace --version
```

Also confirm that the selected tracing tool can observe a controlled test workload.

For the evaluation member:

```bash
fio --version
```

Successful package installation alone is not sufficient. Each module must also pass its own functional test.

---

## 9. Recommended Dependency Files

Keep dependencies organized as follows:

```text
requirements/
├── common.txt
├── rl.txt
└── dev.txt

requirements.txt
```

Suggested contents:

**`requirements/common.txt`**

```text
numpy
pandas
PyYAML
pydantic
psutil
```

**`requirements/rl.txt`**

```text
-r common.txt
torch
gymnasium
```

Gymnasium is optional. Remove it if the team implements a custom RL environment.

**`requirements/dev.txt`**

```text
-r common.txt
pytest
matplotlib
```

**Root `requirements.txt`**

```text
-r requirements/common.txt
-r requirements/dev.txt
```

The duplicate inclusion of `common.txt` is harmless to pip, but the team may simplify the files once the final dependency split is established.

Install common and development dependencies:

```bash
pip install -r requirements.txt
```

Install RL dependencies separately:

```bash
pip install -r requirements/rl.txt
```

Do not leave the final repository dependent on unpinned packages indefinitely. Once the first integrated prototype passes, record tested versions and maintain a reproducible dependency set for each supported platform.

---

## 10. Safety and Permissions

The project interacts with storage and kernel tracing. Follow these rules:

1. Start with observation-only tracing.
2. Use dedicated test files and directories.
3. Do not write to raw block devices.
4. Do not run arbitrary privileged commands supplied by the RL agent.
5. Validate all prefetch file identifiers, offsets and lengths.
6. Apply limits to prefetch sizes and outstanding requests.
7. Do not run the whole application as root merely because the collector needs elevated privileges.
8. Document the permissions required by each tracing method.
9. Do not collect file contents or unrelated sensitive application data.
10. Do not run destructive storage benchmarks against important filesystems.

The initial executor should use supported file-level prefetch interfaces such as `readahead()` or `posix_fadvise()` with `POSIX_FADV_WILLNEED`.

These APIs are advisory. A successful call does not guarantee that data has reached memory or that subsequent reads will be faster.

---

## 11. Troubleshooting

### Python package installation fails

Verify that the virtual environment is active:

```bash
which python
python -m pip --version
```

On Windows PowerShell, use:

```powershell
Get-Command python
```

Do not install project dependencies into the operating system's managed Python environment.

### PyTorch installation fails

Check the Python version and architecture:

```bash
python --version
python -c "import platform; print(platform.machine())"
```

Use a PyTorch distribution compatible with the operating system, Python version and processor architecture.

### BPF tools install but cannot trace events

Check:

- Kernel version.
- Tracepoint availability.
- Required privileges and capabilities.
- Kernel configuration and BPF support.
- Compatibility between tracing tools and the running kernel.

Use the project's documented fallback tracing method if the selected tool is incompatible.

### Kernel headers are unavailable

Check:

```bash
uname -r
apt-cache search linux-headers
```

Do not install unrelated headers and assume they match the active kernel. Follow the Linux distribution's supported kernel/header installation procedure.

### Results differ between a VM and native Linux

Virtualized storage, host caching, filesystem behavior and the storage backend may all affect the measurements.

Use the VM for functional testing and use a controlled native Linux setup for final storage performance claims whenever possible.

---

## 12. Final Setup Checklist

Before contributing code, each team member should confirm:

- [ ] Git is installed and the repository is cloned.
- [ ] The required Python version is available.
- [ ] The virtual environment is created and activated.
- [ ] Common dependencies are installed.
- [ ] The module-specific dependencies are installed.
- [ ] The module's basic test passes.
- [ ] The environment and any known limitations are documented.

The Linux integration owner must additionally confirm:

- [ ] Ubuntu version and kernel version are recorded.
- [ ] Required I/O tracing tools are installed.
- [ ] Required tracepoints are available.
- [ ] The collector can observe a controlled workload.
- [ ] The prefetch executor can operate on a dedicated test file.
- [ ] A safe benchmark can run without targeting production storage.

**Final rule:** Use Python for portable logic, Linux-specific tooling for actual kernel observation and prefetching, and a common documented interface between modules. Avoid unnecessary dependencies until the project demonstrates that they are needed.