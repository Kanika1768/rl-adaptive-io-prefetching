
import argparse
import os
import random
import time
from pathlib import Path


TEST_FILE = Path.home() / "io_test.bin"
BLOCK_SIZE = 4096


def run_workload(pattern, test_file=TEST_FILE):
    test_file = Path(test_file)
    if not test_file.exists():
        raise FileNotFoundError(
            f"{test_file} not found. Create the test file on disk first."
        )

    file_size = test_file.stat().st_size
    block_count = file_size // BLOCK_SIZE
    offsets = list(range(block_count))

    if pattern == "random":
        random.Random(42).shuffle(offsets)
    elif pattern == "repeated":
        offsets = offsets[:64] * 8

    with test_file.open("rb", buffering=0) as file:
        os.posix_fadvise(
            file.fileno(),
            0,
            0,
            os.POSIX_FADV_DONTNEED,
        )

        for block in offsets:
            file.seek(block * BLOCK_SIZE)
            file.read(BLOCK_SIZE)

            if pattern == "repeated":
                time.sleep(0.001)

    print(f"Workload: {pattern}")
    print(f"Read operations requested: {len(offsets)}")
    print(f"Test file size: {file_size} bytes")
    print(f"Test file: {test_file}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "pattern",
        choices=["sequential", "random", "repeated"],
    )
    parser.add_argument(
        "--file",
        default=str(TEST_FILE),
        help=f"Workload file path (default: {TEST_FILE})",
    )
    args = parser.parse_args()
    run_workload(args.pattern, args.file)


if __name__ == "__main__":
    main()
