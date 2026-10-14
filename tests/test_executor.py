import asyncio
import json
import os

import pytest

from app.core import executor as ex
from app.core.executor import ExecutionStatus, PlaybookExecutor
from app.core.logging_utils import read_status_log
from app.core.streaming import STDERR, STDOUT


@pytest.fixture
def executor(paths, playbook):
    return PlaybookExecutor(
        playbooks_dir=paths["base"] / "playbooks",
        inventory_path=paths["base"] / "inventory" / "inventory.ini",
        timeout=60,
    )


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:  # a zombie still answers kill(0); check its state
        with open(f"/proc/{pid}/stat") as fh:
            return fh.read().split()[2] != "Z"
    except OSError:
        return False


async def test_execute_streams_output_and_redacts_secrets(executor, paths, monkeypatch, tmp_path):
    record = tmp_path / "record.json"
    monkeypatch.setenv("FAKE_PB_MODE", "ok")
    monkeypatch.setenv("FAKE_PB_RECORD", str(record))
    result = await executor.execute(
        "demo", extra_vars={"user_password": "hunter2", "region": "x", "__ssh_private_key_content": "KEY"},
        user="alice", execution_id="exec0001",
    )
    assert result.status == ExecutionStatus.SUCCESS and result.return_code == 0
    assert result.user == "alice"

    buf = executor.get_stream("exec0001")
    assert buf.closed and buf.final["status"] == "success"
    assert buf.final["recap"]["_totals"]["ok"] == 1
    streams = {s for _, s, _ in buf.since(0)}
    assert {STDOUT, STDERR} <= streams
    text = buf.text()
    assert text.index("PLAY [demo]") < text.index("PLAY RECAP")

    # the subprocess received the merged role/collection paths
    seen = json.loads(record.read_text())
    assert str(paths["base"] / "galaxy" / "roles") in seen["roles"]

    log = open(result.log_file, encoding="utf-8").read()
    assert "hunter2" not in log and "KEY" not in log
    entry = next(e for e in read_status_log(50) if e["execution_id"] == "exec0001")
    assert entry["extra_vars"]["user_password"] == "********"
    assert "__ssh_private_key_content" not in entry["extra_vars"]
    assert result.to_dict()["extra_vars"]["user_password"] == "********"
    assert ex._read_active_registry() == {}


async def test_secret_values_are_scrubbed_from_output(executor, monkeypatch):
    monkeypatch.setenv("FAKE_PB_MODE", "echo")
    result = await executor.execute("demo", extra_vars={"ansible_become_password": "S3cr3t!"}, execution_id="exec0006")
    assert "args:" in result.stdout
    for text in (result.stdout, executor.get_stream("exec0006").text(), open(result.log_file).read()):
        assert "S3cr3t!" not in text


async def test_failed_run_reports_failure(executor, monkeypatch):
    monkeypatch.setenv("FAKE_PB_MODE", "fail")
    result = await executor.execute("demo", execution_id="exec0002")
    assert result.status == ExecutionStatus.FAILED and result.return_code == 2
    assert executor.get_stream("exec0002").final["recap"]["_totals"]["failed"] == 1


async def test_missing_playbook_closes_stream(executor):
    result = await executor.execute("nope", execution_id="exec0003")
    assert result.status == ExecutionStatus.FAILED
    assert executor.get_stream("exec0003").closed


async def test_cancel_kills_whole_process_group(executor, monkeypatch, tmp_path):
    pidfile = tmp_path / "child.pid"
    monkeypatch.setenv("FAKE_PB_MODE", "slow")
    monkeypatch.setenv("FAKE_PB_CHILD_PID", str(pidfile))
    task = asyncio.create_task(executor.execute("demo", user="alice", execution_id="exec0004"))
    for _ in range(100):
        if pidfile.exists() and pidfile.read_text():
            break
        await asyncio.sleep(0.05)
    child = int(pidfile.read_text())
    assert "exec0004" in ex._read_active_registry()
    assert executor.cancel_execution("exec0004")
    result = await asyncio.wait_for(task, timeout=20)
    assert result.status == ExecutionStatus.CANCELLED
    assert result.termination_reason == "cancelled"
    await asyncio.sleep(0.2)
    assert not _pid_alive(child), "child process of ansible-playbook survived cancellation"
    assert executor.get_stream("exec0004").final["termination_reason"] == "cancelled"
    assert not executor.cancel_execution("exec0004")


async def test_timeout_terminates(executor, monkeypatch, tmp_path):
    monkeypatch.setenv("FAKE_PB_MODE", "slow")
    monkeypatch.setenv("FAKE_PB_CHILD_PID", str(tmp_path / "c.pid"))
    executor.timeout = 1
    result = await executor.execute("demo", execution_id="exec0005")
    assert result.status == ExecutionStatus.FAILED and result.termination_reason == "timeout"


async def test_concurrent_runs_do_not_mix_output(executor, monkeypatch):
    monkeypatch.setenv("FAKE_PB_MODE", "burst")
    a, b = await asyncio.gather(
        executor.execute("demo", execution_id="execA"),
        executor.execute("demo", execution_id="execB"),
    )
    assert a.log_file != b.log_file
    for eid in ("execA", "execB"):
        text = executor.get_stream(eid).text()
        assert text.count("burst line 2999\n") == 1


def test_recover_interrupted_executions(paths):
    ex._write_active_registry({"dead0001": {
        "playbook": "demo", "user": "alice", "started_at": "2026-01-01T00:00:00",
        "log_file": "", "hosts": [], "pid": 999999,
    }})
    assert ex.recover_interrupted_executions() == 1
    entry = next(e for e in read_status_log(50) if e["execution_id"] == "dead0001")
    assert entry["termination_reason"] == "server_restart" and entry["status"] == "failed"
    assert ex._read_active_registry() == {}


async def test_server_shutdown_terminates_run_and_records_it(executor, monkeypatch, tmp_path):
    pidfile = tmp_path / "child.pid"
    monkeypatch.setenv("FAKE_PB_MODE", "slow")
    monkeypatch.setenv("FAKE_PB_CHILD_PID", str(pidfile))
    task = asyncio.create_task(executor.execute("demo", user="alice", execution_id="exec0007"))
    for _ in range(100):
        if pidfile.exists() and pidfile.read_text():
            break
        await asyncio.sleep(0.05)
    child = int(pidfile.read_text())
    task.cancel()                       # what uvicorn's shutdown does to pending tasks
    with pytest.raises(asyncio.CancelledError):
        await task
    result = executor.get_execution("exec0007")
    assert result.status == ExecutionStatus.FAILED and result.termination_reason == "server_restart"
    entry = next(e for e in read_status_log(50) if e["execution_id"] == "exec0007")
    assert entry["status"] == "failed" and entry["termination_reason"] == "server_restart"
    assert ex._read_active_registry() == {}
    await asyncio.sleep(0.5)
    assert not _pid_alive(child), "ansible-playbook children survived server shutdown"
