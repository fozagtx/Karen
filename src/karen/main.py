"""The web service: the page, its API, and the agent's tool endpoint, all on one port."""
import asyncio
import contextlib
import logging
import shutil
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import agent, config, connectors, db, improve, jobs, rulebook, security, sync, tools

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)


class HideTokens(logging.Filter):
    """Tool addresses contain a one-time token, so keep them out of the access log."""
    def filter(self, record: logging.LogRecord) -> bool:
        return "/mcp/" not in record.getMessage()


logging.getLogger("uvicorn.access").addFilter(HideTokens())
log = logging.getLogger("karen")
STATIC = Path(__file__).parent / "static"


async def keep_time() -> None:
    """Scheduled check-ins. After the Sprite sleeps, the clock has moved on, so an overdue one runs on waking."""
    while True:
        await asyncio.sleep(60)
        try:
            cfg = config.load()
            last = (db.get_meta("last_checkin") or {}).get("at") or db.get_meta("last_sync")
            ready = cfg["connectors"]["box"] and cfg["connectors"]["llm"] and cfg["llm"]["model"] and last
            if ready and time.time() - last > cfg["secretary"]["checkin_hours"] * 3600:
                failed = db.row("SELECT updated FROM jobs WHERE kind='checkin' AND status='failed' "
                                "ORDER BY updated DESC LIMIT 1")
                if not failed or time.time() - failed["updated"] > 3600:
                    jobs.start("checkin", sync.checkin)
        except Exception:
            log.exception("check-in could not start")


@contextlib.asynccontextmanager
async def lifespan(_: FastAPI):
    rulebook.ensure()
    db.mark_interrupted()
    shutil.rmtree(config.DATA / "runs", ignore_errors=True)
    timer = asyncio.create_task(keep_time())
    yield
    timer.cancel()
    await jobs.stop()
    await connectors.close()
    db.close()


app = FastAPI(title="karen", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def guard(request: Request, call_next):
    # Other websites cannot send this header, so they cannot act as the signed-in person.
    if request.method != "GET" and request.url.path.startswith("/api/") and request.headers.get("x-karen") != "1":
        return JSONResponse({"detail": "Missing x-karen header"}, 403)
    response = await call_next(request)
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Cache-Control"] = "no-store" if request.url.path.startswith("/api/") else "no-cache"
    return response


@app.exception_handler(connectors.ConnectorError)
async def connector_error(_: Request, e: connectors.ConnectorError):
    return JSONResponse({"detail": str(e)}, 502)


@app.exception_handler(config.ConfigError)
async def config_error(_: Request, e: config.ConfigError):
    return JSONResponse({"detail": str(e)}, 500)


def found(row: dict | None) -> dict:
    if row is None:
        raise HTTPException(404, "Not found")
    return row


@app.get("/api/state")
async def state():
    cfg = config.load()
    pages = rulebook.pages(config.RULEBOOK)
    running = db.row("SELECT id, kind FROM jobs WHERE status='running' AND kind IN ('sync','checkin') LIMIT 1")
    return {
        "connectors": {n: bool(u and (n != "llm" or cfg["llm"]["model"])) for n, u in cfg["connectors"].items()},
        "docs": db.rows("SELECT box_id, name, status, reason, position FROM docs ORDER BY name"),
        "pages": [{"path": p.path, "title": p.meta["title"], "file": p.meta.get("source_name"),
                   "corrected": bool(rulebook.section(p.body, rulebook.CORRECTIONS))} for p in pages],
        "corrections": len(improve.load_cases()["cases"]),
        "deadlines": sync.deadlines(),
        "last_sync": db.get_meta("last_sync"), "last_checkin": db.get_meta("last_checkin"), "running": running}


class Ask(BaseModel):
    conversation: str = Field(pattern=r"^[A-Za-z0-9-]{8,64}$")
    question: str = Field(min_length=1, max_length=8000)


@app.post("/api/chat")
async def chat(body: Ask):
    return {"id": agent.ask(body.conversation, body.question.strip())}


@app.get("/api/turns/{turn}")
async def turn(turn: str):
    row = found(db.row("SELECT * FROM turns WHERE id=?", turn))
    proposal = db.row("SELECT id FROM proposals WHERE turn=? AND status!='dismissed' ORDER BY created DESC LIMIT 1", turn)
    return _public(row, proposal)


def _public(row: dict, proposal: dict | None) -> dict:
    trace = row.pop("trace") or {}
    row.pop("context")
    return {**row, "steps": trace.get("steps", []), "unchecked": trace.get("unchecked", False),
            "used": [{"path": f["path"], "title": f["title"]} for f in trace.get("files", [])],
            "searched": [h["file"] for h in trace.get("hits", [])],
            "proposal": (proposal or {}).get("id") or trace.get("proposal")}


@app.get("/api/conversations/{conversation}")
async def conversation(conversation: str):
    return [await turn(r["id"]) for r in
            db.rows("SELECT id FROM turns WHERE conversation=? ORDER BY created", conversation)]


@app.post("/api/transcribe")
async def transcribe(request: Request):
    kind = request.headers.get("content-type", "")
    if not kind.startswith("audio/"):
        raise HTTPException(415, "That is not a recording")
    audio = bytearray()
    async for part in request.stream():
        audio += part
        if len(audio) > 25_000_000:
            raise HTTPException(413, "That recording is too long")
    return {"text": await connectors.transcribe(bytes(audio), kind)}


@app.post("/api/sync")
async def start_sync():
    connectors.base("box"), connectors.base("pinecone"), connectors.base("llm")
    return {"id": jobs.start("sync", sync.run)}


@app.post("/api/checkin")
async def start_checkin():
    return {"id": jobs.start("checkin", sync.checkin)}


@app.post("/api/regression")
async def start_regression():
    return {"id": jobs.start("regression", improve.run_regression)}


@app.get("/api/jobs/{job}")
async def job(job: str):
    return found(db.row("SELECT * FROM jobs WHERE id=?", job))


class Correction(BaseModel):
    correction: str = Field(min_length=2, max_length=4000)


@app.post("/api/turns/{turn}/correct")
async def correct(turn: str, body: Correction):
    row = found(db.row("SELECT status FROM turns WHERE id=?", turn))
    if row["status"] != "done":
        raise HTTPException(409, "There is no answer to correct yet")
    return {"id": improve.start(turn, body.correction)}


@app.get("/api/proposals/{proposal}")
async def proposal(proposal: str):
    return found(db.row("SELECT * FROM proposals WHERE id=?", proposal))


@app.post("/api/proposals/{proposal}/{action}")
async def decide(proposal: str, action: str):
    row = found(db.row("SELECT status FROM proposals WHERE id=?", proposal))
    if action == "approve":
        try:
            return await improve.approve(proposal)
        except improve.NotReady as e:
            raise HTTPException(409, str(e)) from e
    if action == "dismiss" and row["status"] in ("ready", "blocked", "failed"):
        db.update("proposals", proposal, status="dismissed", decided=time.time())
        shutil.rmtree(config.DATA / "candidates" / proposal, ignore_errors=True)
    elif action == "recheck" and row["status"] in ("blocked", "failed", "ready"):
        improve.recheck(proposal)
    elif action == "backup" and row["status"] == "approved":
        await improve.backup(proposal)
    else:
        raise HTTPException(409, "That is not possible right now")
    return db.row("SELECT * FROM proposals WHERE id=?", proposal)


@app.get("/api/rulebook/{path:path}")
async def page(path: str):
    allowed = [*rulebook.page_paths(config.RULEBOOK), "glossary.md", "routing-index.md"]
    if path not in allowed:
        raise HTTPException(404, "Not found")
    return {"path": path, "text": (config.RULEBOOK / path).read_text()}


@app.get("/api/security")
async def security_scan():
    return await asyncio.to_thread(security.scan)


@app.post("/api/security/probe")
async def security_probe():
    return await security.probe()


@app.post("/mcp/{token}")
async def mcp(token: str, request: Request):
    try:
        reply = await tools.handle(token, await request.json())
    except KeyError:
        raise HTTPException(404, "Not found") from None
    return Response(status_code=202) if reply is None else JSONResponse(reply)


@app.get("/healthz")
async def healthz():
    return {"ok": True}


@app.get("/")
async def home():
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")


def serve() -> None:
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=config.PORT, proxy_headers=False)


if __name__ == "__main__":
    serve()
