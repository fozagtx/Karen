"""Background work the web page can follow. State lives in SQLite; tasks live in this process."""
import asyncio
import logging
import time

from . import db

log = logging.getLogger("karen")
_tasks: set[asyncio.Task] = set()


def spawn(coro) -> asyncio.Task:
    task = asyncio.create_task(coro)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return task


def start(kind: str, work) -> str:
    """Run `work(stage)` as a job. If one of this kind is already running, return that one."""
    running = db.row("SELECT id FROM jobs WHERE kind=? AND status='running'", kind)
    if running:
        return running["id"]
    job = db.new_id()
    now = time.time()
    db.insert("jobs", id=job, kind=kind, status="running", stage="Starting", created=now, updated=now)

    def stage(text: str) -> None:
        db.update("jobs", job, stage=text, updated=time.time())

    async def run():
        try:
            result = await work(stage)
            db.update("jobs", job, status="done", result=result, updated=time.time())
        except Exception as e:
            log.exception("%s failed", kind)
            db.update("jobs", job, status="failed", error=str(e) or type(e).__name__, updated=time.time())

    spawn(run())
    return job


async def stop() -> None:
    for task in list(_tasks):
        task.cancel()
    await asyncio.gather(*_tasks, return_exceptions=True)
