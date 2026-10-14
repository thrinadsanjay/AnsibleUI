"""
Schedules API endpoints for playbook scheduling (APScheduler, file-based storage).
"""
import asyncio
import os
import json
import uuid
import datetime
from fastapi import APIRouter, HTTPException, Depends, Body
from pydantic import BaseModel
from typing import Any, Dict, List, Optional
from ..auth.middleware import get_current_user
from ..core.licensing import require_feature
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger
from apscheduler.triggers.interval import IntervalTrigger
from ..core.logging_utils import app_logger, error_logger

router = APIRouter(
    prefix="/api/schedules",
    tags=["schedules"],
    dependencies=[Depends(require_feature("scheduling"))],
)

SCHEDULES_FILE = os.path.abspath(
    os.path.join(os.path.dirname(__file__), '../../schedules.json')
)
scheduler = BackgroundScheduler()
scheduler.start()

# Executor reference (set by main app after it initialises the executor)
_executor = None


def set_executor(e) -> None:
    """Called by main.py to inject the shared executor instance."""
    global _executor
    _executor = e


# --- Models ------------------------------------------------------------------

class ScheduleJob(BaseModel):
    id: str
    playbook: str
    playbook_file: str = "main.yml"
    date: str
    time: str
    recurrence: str
    cron: Optional[str] = None
    status: Optional[str] = "scheduled"
    next_run: Optional[str] = None
    label: Optional[str] = None          # human-readable name shown in the schedules table
    hosts: Optional[List[str]] = None
    group: Optional[str] = None
    extra_vars: Optional[Dict[str, Any]] = None
    check_mode: bool = False
    verbose: int = 0
    use_master_inventory: bool = False
    inventory_file: Optional[str] = None   # one of the discovered inventory files (see core/inventory_sources.py)
    # key fields that point at saved keys (Credentials & Files); vault / pasted secrets are not stored
    secret_refs: Optional[Dict[str, Dict[str, Any]]] = None


# --- Storage helpers ---------------------------------------------------------

def load_jobs():
    if not os.path.isfile(SCHEDULES_FILE):
        return []
    with open(SCHEDULES_FILE, 'r', encoding='utf-8') as f:
        return json.load(f)


def save_jobs(jobs):
    with open(SCHEDULES_FILE, 'w', encoding='utf-8') as f:
        json.dump(jobs, f, indent=2)


def _inventory_kwargs(inventory_file):
    """Only executors that support it (local mode) receive the inventory file."""
    import inspect
    if inventory_file and _executor is not None and "inventory_file" in inspect.signature(_executor.execute).parameters:
        return {"inventory_file": inventory_file}
    return {}


def _check_schedule_refs(refs):
    """Schedules may only reference saved keys — never store a password or pasted key."""
    for var, ref in (refs or {}).items():
        if not isinstance(ref, dict) or ref.get("source") != "store" or set(ref) - {"source", "id", "kind"}:
            raise HTTPException(status_code=400, detail=f"{var}: schedules can only use saved keys "
                                                        "(pasted keys and vault passwords are not stored)")


def _secret_kwargs(playbook_name, refs, extra_vars):
    """Resolve saved-key references at run time (same rules as interactive runs)."""
    if not refs or _executor is None:
        return {}
    import inspect
    if "secret_files" not in inspect.signature(_executor.execute).parameters:
        return {}
    from ..core import secret_refs as sr
    kinds, formats = {}, {}
    try:
        from . import playbooks as _pb
        pb = _pb.scanner.get_playbook(playbook_name) if _pb.scanner else None
        for f in (pb.fields if pb else []):
            if f.field_type in ("public_key", "private_key", "password"):
                kinds[f.name] = f.field_type
                if f.key_format:
                    formats[f.name] = f.key_format
    except Exception:
        pass
    refs = {k: {**v, **({"as": formats[k]} if k in formats else {})} for k, v in refs.items()}
    values, files, secret = sr.resolve(refs, kinds)
    for k in files:
        extra_vars.pop(k, None)
    extra_vars.update(values)
    return {"secret_files": files, "secret_var_names": secret}


# --- Scheduled-job runner (sync wrapper, called by APScheduler) --------------

def _run_playbook_sync(
    playbook_name: str,
    triggered_by: str = "scheduler",
    playbook_file: str = "main.yml",
    hosts=None,
    group=None,
    extra_vars=None,
    check_mode: bool = False,
    verbose: int = 0,
    use_master_inventory: bool = False,
    inventory_file: Optional[str] = None,
    secret_refs: Optional[Dict[str, Dict[str, Any]]] = None,
) -> None:
    """
    Fire-and-forget wrapper that APScheduler calls in a thread-pool worker.
    Spins up a fresh event loop so we can await the async executor.
    """
    if _executor is None:
        app_logger.warning(
            f"Scheduler tried to run '{playbook_name}' but executor is not set"
        )
        return
    try:
        extra_vars = dict(extra_vars or {})
        secret_kwargs = _secret_kwargs(playbook_name, secret_refs, extra_vars)
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            result = loop.run_until_complete(
                _executor.execute(
                    playbook_name=playbook_name,
                    playbook_file=playbook_file,
                    hosts=hosts,
                    group=group,
                    extra_vars=extra_vars,
                    check_mode=check_mode,
                    verbose=verbose,
                    use_master_inventory=use_master_inventory,
                    user=triggered_by,
                    **_inventory_kwargs(inventory_file),
                    **secret_kwargs,
                )
            )
            app_logger.info(
                f"Scheduled run finished: playbook={playbook_name}"
                f"  status={result.status.value}"
                f"  triggered_by={triggered_by}"
            )
        finally:
            loop.close()
    except Exception as exc:
        error_logger.error(
            f"Scheduled run error: playbook={playbook_name}  error={exc}"
        )


# --- API Endpoints -----------------------------------------------------------

@router.get("", response_model=List[ScheduleJob])
async def list_schedules(user: str = Depends(get_current_user)):
    return load_jobs()


@router.post("", response_model=ScheduleJob)
async def create_schedule(
    job: ScheduleJob = Body(...),
    user: str = Depends(get_current_user),
):
    _check_schedule_refs(job.secret_refs)
    jobs    = load_jobs()
    job.id  = str(uuid.uuid4())
    dt_str  = f"{job.date} {job.time}"
    job.next_run = dt_str

    jobs.append(job.dict())
    save_jobs(jobs)

    # Parse into a proper datetime so APScheduler never sees a seconds-less string
    try:
        run_dt = datetime.datetime.strptime(dt_str, "%Y-%m-%d %H:%M")
    except ValueError:
        # Fallback: try with seconds already present
        run_dt = datetime.datetime.strptime(dt_str, "%Y-%m-%d %H:%M:%S")

    # Add to APScheduler
    if job.recurrence == 'once':
        trigger = DateTrigger(run_date=run_dt)
    elif job.recurrence == 'daily':
        trigger = IntervalTrigger(days=1, start_date=run_dt)
    elif job.recurrence == 'weekly':
        trigger = IntervalTrigger(weeks=1, start_date=run_dt)
    elif job.recurrence == 'cron' and job.cron:
        trigger = CronTrigger.from_crontab(job.cron)
    else:
        raise HTTPException(status_code=400, detail="Invalid recurrence or missing cron expression")

    scheduler.add_job(
        _run_playbook_sync,
        trigger,
        id=job.id,
        replace_existing=True,
        kwargs={
            "playbook_name":       job.playbook,
            "triggered_by":        f"schedule:{job.id}",
            "playbook_file":       job.playbook_file,
            "hosts":               job.hosts,
            "group":               job.group,
            "extra_vars":          job.extra_vars or {},
            "check_mode":          job.check_mode,
            "verbose":             job.verbose,
            "use_master_inventory": job.use_master_inventory,
            "inventory_file":       job.inventory_file,
            "secret_refs":          job.secret_refs,
        },
    )
    app_logger.info(
        f"Schedule created: id={job.id}  playbook={job.playbook}"
        f"  recurrence={job.recurrence}  by={user}"
    )
    return job


@router.delete("/{job_id}")
async def delete_schedule(job_id: str, user: str = Depends(get_current_user)):
    jobs = [j for j in load_jobs() if j['id'] != job_id]
    save_jobs(jobs)
    try:
        scheduler.remove_job(job_id)
    except Exception:
        pass
    app_logger.info(f"Schedule deleted: id={job_id}  by={user}")
    return {"message": "Schedule deleted"}


@router.put("/{job_id}", response_model=ScheduleJob)
async def update_schedule(
    job_id: str,
    job: ScheduleJob = Body(...),
    user: str = Depends(get_current_user),
):
    _check_schedule_refs(job.secret_refs)
    """Update an existing scheduled job (date, time, recurrence, vars, etc.)."""
    jobs = load_jobs()
    idx  = next((i for i, j in enumerate(jobs) if j['id'] == job_id), None)
    if idx is None:
        raise HTTPException(status_code=404, detail="Schedule not found")

    job.id = job_id          # keep the original id
    dt_str = f"{job.date} {job.time}"
    try:
        run_dt = datetime.datetime.strptime(dt_str, "%Y-%m-%d %H:%M")
    except ValueError:
        run_dt = datetime.datetime.strptime(dt_str, "%Y-%m-%d %H:%M:%S")

    job.next_run = dt_str
    jobs[idx] = job.dict()
    save_jobs(jobs)

    # Replace APScheduler job
    try:
        scheduler.remove_job(job_id)
    except Exception:
        pass

    if job.recurrence == 'once':
        trigger = DateTrigger(run_date=run_dt)
    elif job.recurrence == 'daily':
        trigger = IntervalTrigger(days=1, start_date=run_dt)
    elif job.recurrence == 'weekly':
        trigger = IntervalTrigger(weeks=1, start_date=run_dt)
    elif job.recurrence == 'cron' and job.cron:
        trigger = CronTrigger.from_crontab(job.cron)
    else:
        raise HTTPException(status_code=400, detail="Invalid recurrence or missing cron expression")

    scheduler.add_job(
        _run_playbook_sync,
        trigger,
        id=job_id,
        replace_existing=True,
        kwargs={
            "playbook_name":        job.playbook,
            "triggered_by":         f"schedule:{job_id}",
            "playbook_file":        job.playbook_file,
            "hosts":                job.hosts,
            "group":                job.group,
            "extra_vars":           job.extra_vars or {},
            "check_mode":           job.check_mode,
            "verbose":              job.verbose,
            "use_master_inventory": job.use_master_inventory,
            "inventory_file":       job.inventory_file,
            "secret_refs":          job.secret_refs,
        },
    )
    app_logger.info(f"Schedule updated: id={job_id}  playbook={job.playbook}  by={user}")
    return job


@router.get("/{job_id}", response_model=ScheduleJob)
async def get_schedule(job_id: str, user: str = Depends(get_current_user)):
    for j in load_jobs():
        if j['id'] == job_id:
            return j
    raise HTTPException(status_code=404, detail="Schedule not found")


@router.post("/{job_id}/run")
async def run_schedule_now(job_id: str, user: str = Depends(get_current_user)):
    """Trigger a scheduled job immediately (manual run)."""
    for j in load_jobs():
        if j['id'] == job_id:
            playbook = j['playbook']
            app_logger.info(
                f"Manual trigger of scheduled job: id={job_id}  playbook={playbook}  by={user}"
            )
            if _executor:
                extra_vars = dict(j.get('extra_vars') or {})
                try:
                    secret_kwargs = await asyncio.to_thread(_secret_kwargs, playbook, j.get('secret_refs'), extra_vars)
                except ValueError as exc:            # SecretRefError: e.g. a saved key was deleted
                    raise HTTPException(status_code=400, detail=str(exc))
                # Run asynchronously so we don't block the HTTP response
                asyncio.create_task(
                    _executor.execute(
                        playbook_name=playbook,
                        playbook_file=j.get('playbook_file', 'main.yml'),
                        hosts=j.get('hosts'),
                        group=j.get('group'),
                        extra_vars=extra_vars,
                        check_mode=j.get('check_mode', False),
                        verbose=j.get('verbose', 0),
                        use_master_inventory=j.get('use_master_inventory', False),
                        user=f"manual:{user}",
                        **_inventory_kwargs(j.get('inventory_file')),
                        **secret_kwargs,
                    )
                )
            else:
                app_logger.warning("run_schedule_now: executor not set")
            return {"message": f"Triggered '{playbook}'"}
    raise HTTPException(status_code=404, detail="Schedule not found")
