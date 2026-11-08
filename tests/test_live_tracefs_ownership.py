import importlib.util
import os
import stat
from pathlib import Path
from types import SimpleNamespace


SCRIPT_PATH = (
    Path(__file__).parent / "integration" / "live_tracefs.py"
)
SCRIPT_SPEC = importlib.util.spec_from_file_location("live_tracefs", SCRIPT_PATH)
live_tracefs = importlib.util.module_from_spec(SCRIPT_SPEC)
SCRIPT_SPEC.loader.exec_module(live_tracefs)


def test_staged_collector_outputs_remain_user_owned_and_writable(tmp_path):
    output_path = tmp_path / "capture.jsonl"
    metadata_path = output_path.with_suffix(output_path.suffix + ".metadata.json")
    output_path.write_text("previous capture\n", encoding="utf-8")
    metadata_path.write_text('{"previous": true}\n', encoding="utf-8")

    temporary_output, temporary_metadata = (
        live_tracefs.prepare_collector_outputs(output_path)
    )
    assert temporary_output.stat().st_uid == os.getuid()
    assert temporary_metadata.stat().st_uid == os.getuid()

    temporary_output.write_text('{"sequence":0}\n', encoding="utf-8")
    temporary_metadata.write_text('{"status":0}\n', encoding="utf-8")
    live_tracefs.publish_collector_outputs(
        temporary_output, temporary_metadata, output_path
    )

    for path in (output_path, metadata_path):
        file_stat = path.stat()
        assert file_stat.st_uid == os.getuid()
        assert stat.S_IMODE(file_stat.st_mode) & stat.S_IWUSR
        with path.open("a", encoding="utf-8") as file:
            file.write("")

    assert output_path.read_text(encoding="utf-8") == '{"sequence":0}\n'
    assert metadata_path.read_text(encoding="utf-8") == '{"status":0}\n'


def test_collector_command_still_uses_sudo_for_regular_user(
    tmp_path, monkeypatch
):
    output_path = tmp_path / "capture.jsonl"
    args = SimpleNamespace(
        duration=10,
        output=output_path,
        tracefs=Path("/sys/kernel/tracing"),
        workload_id="test-workload",
        workload_file=tmp_path / "workload.bin",
    )
    monkeypatch.setattr(os, "geteuid", lambda: 501)

    command = live_tracefs.build_collector_command(args, output_path)

    assert command[:3] == ["sudo", "-n", os.sys.executable]
    assert command[command.index("--output") + 1] == str(output_path)
