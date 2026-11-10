import os

from workloads.generate_workload import run_workload


def test_controlled_workload_reads_selected_file(tmp_path, capsys, monkeypatch):
    test_file = tmp_path / "controlled.bin"
    test_file.write_bytes(b"x" * (4096 * 4))
    monkeypatch.setattr(os, "posix_fadvise", lambda *_args: None, raising=False)
    monkeypatch.setattr(os, "POSIX_FADV_DONTNEED", 4, raising=False)

    run_workload("sequential", test_file)

    output = capsys.readouterr().out
    assert "Workload: sequential" in output
    assert "Read operations requested: 4" in output
    assert f"Test file: {test_file}" in output
