import asyncio
import json
import sys

import pytest

from app.core.admin_jobs import AdminJobManager, JobBusy
from app.core.streaming import LineBuffer, parse_last_event_id, sse_stream


async def _never_disconnected():
    return False


def _parse_frames(frames):
    events = []
    for frame in frames:
        if frame.startswith((":", "retry")):
            continue
        ev = {"id": None}
        for line in frame.strip().splitlines():
            key, _, val = line.partition(": ")
            ev[key] = val
        ev["data"] = json.loads(ev["data"])
        events.append(ev)
    return events


async def _collect(buffer, after=0, hello=None):
    return _parse_frames([f async for f in sse_stream(buffer, after, _never_disconnected, hello=hello)])


def test_line_buffer_bounds_and_since():
    buf = LineBuffer(max_items=3, max_bytes=1000)
    for i in range(5):
        buf.append("o", f"line {i}\n")
    assert buf.last_seq == 5 and buf.first_seq == 3
    assert [s for s, _, _ in buf.since(0)] == [3, 4, 5]
    assert [s for s, _, _ in buf.since(4)] == [5]
    assert buf.since(5) == []


def test_parse_last_event_id():
    assert parse_last_event_id("12", None) == 12
    assert parse_last_event_id(None, 7) == 7
    assert parse_last_event_id("junk", 3) == 3
    assert parse_last_event_id(None, None) == 0


async def test_sse_stream_replays_resumes_and_reports_gaps():
    buf = LineBuffer(max_items=4)
    for i in range(6):
        buf.append("o" if i % 2 else "e", f"{i}\n")
    buf.close({"status": "success"})

    events = await _collect(buf, hello={"execution_id": "x"})
    assert events[0]["event"] == "hello"
    assert events[1]["event"] == "gap" and events[1]["data"] == {"dropped": 2}
    chunk = events[2]
    assert chunk["event"] == "chunk" and chunk["id"] == "6"
    assert [t for _, t in chunk["data"]] == ["2\n", "3\n", "4\n", "5\n"]
    assert events[-1]["event"] == "end" and events[-1]["data"]["status"] == "success"

    resumed = await _collect(buf, after=5)
    assert [e["event"] for e in resumed] == ["chunk", "end"]
    assert resumed[0]["data"] == [["o", "5\n"]]


async def test_sse_stream_follows_live_output():
    buf = LineBuffer()

    async def producer():
        for i in range(50):
            buf.append("o", f"{i}\n")
            await asyncio.sleep(0.001)
        buf.close({"status": "success"})

    task = asyncio.create_task(producer())
    events = await asyncio.wait_for(_collect(buf), timeout=10)
    await task
    lines = [t for e in events if e["event"] == "chunk" for _, t in e["data"]]
    assert lines == [f"{i}\n" for i in range(50)]
    assert events[-1]["event"] == "end"


# ── Admin jobs ────────────────────────────────────────────────────────────────

async def _wait_done(job, timeout=20):
    for _ in range(int(timeout / 0.05)):
        if not job.active:
            return
        await asyncio.sleep(0.05)
    raise AssertionError(f"job still {job.status}")


async def test_job_runs_and_persists(tmp_path):
    mgr = AdminJobManager(tmp_path / "jobs.log")
    job = mgr.start("pip", "install", "demo", [sys.executable, "-c", "print('hello'); print('world')"], "admin", 30)
    await _wait_done(job)
    assert job.status == "success" and job.return_code == 0
    assert "hello\nworld\n" in job.buffer.text()
    assert job.buffer.closed

    reloaded = AdminJobManager(tmp_path / "jobs.log")
    again = reloaded.get(job.id)
    assert again.status == "success" and "world" in again.buffer.text()


async def test_job_failure_and_busy(tmp_path):
    mgr = AdminJobManager(tmp_path / "jobs.log")
    slow = mgr.start("pip", "install", "slow", [sys.executable, "-c", "import time; time.sleep(1)"], "admin", 30)
    with pytest.raises(JobBusy):
        mgr.start("pip", "install", "other", [sys.executable, "-c", "pass"], "admin", 30)
    other_kind = mgr.start("galaxy", "install", "x", [sys.executable, "-c", "raise SystemExit(3)"], "admin", 30)
    await _wait_done(other_kind)
    assert other_kind.status == "failed" and other_kind.return_code == 3
    await _wait_done(slow)
    assert slow.status == "success"


async def test_job_timeout_and_cancel_kill_process_group(tmp_path):
    mgr = AdminJobManager(tmp_path / "jobs.log")
    t = mgr.start("pip", "install", "t", [sys.executable, "-c", "import time; time.sleep(30)"], "admin", 1)
    await _wait_done(t, timeout=10)
    assert t.status == "timeout"

    c = mgr.start("pip", "install", "c", [sys.executable, "-c", "import time; print('go', flush=True); time.sleep(30)"], "admin", 60)
    await asyncio.sleep(0.5)
    assert mgr.cancel(c.id)
    await _wait_done(c, timeout=10)
    assert c.status == "cancelled"


async def test_job_missing_executable(tmp_path):
    mgr = AdminJobManager(tmp_path / "jobs.log")
    job = mgr.start("pip", "install", "x", ["/nonexistent/python", "-m", "pip"], "admin", 10)
    await _wait_done(job)
    assert job.status == "failed" and "not found" in job.error


async def test_live_stream_ends_on_server_shutdown(monkeypatch):
    from app.core import streaming

    monkeypatch.setattr(streaming, "_shutting_down", False)
    buf = LineBuffer()
    buf.append("o", "first\n")
    frames = []

    async def consume():
        async for frame in sse_stream(buf, 0, _never_disconnected):
            frames.append(frame)

    task = asyncio.create_task(consume())
    await asyncio.sleep(0.2)
    assert not task.done()          # still following a running execution
    streaming.begin_shutdown()
    await asyncio.wait_for(task, timeout=2)   # ends immediately, not after the keepalive
    assert any("first" in f for f in frames)
    assert not any("event: end" in f for f in frames)   # client reconnects and resumes later


async def test_job_interrupted_by_shutdown(tmp_path):
    mgr = AdminJobManager(tmp_path / "jobs.log")
    ran_post_step = []

    async def post(job):
        ran_post_step.append(job.id)

    job = mgr.start("pip", "install", "x", [sys.executable, "-c", "import time; time.sleep(30)"], "admin", 60, on_finish=post)
    await asyncio.sleep(0.5)
    task = mgr._tasks[job.id]
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert job.status == "failed" and "shutdown" in job.error
    assert not ran_post_step
    assert AdminJobManager(tmp_path / "jobs.log").get(job.id).status == "failed"
