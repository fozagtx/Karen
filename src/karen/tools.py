"""The tools ZeroClaw can call, served as MCP over HTTP at /mcp/<one-time token>."""
import hashlib
import json
import logging

from . import agent, connectors, db, improve, jobs, rulebook, security, sync

log = logging.getLogger("karen")


class ToolError(Exception):
    """Shown to the agent so it can correct itself."""


def _schema(required: list[str], **properties) -> dict:
    return {"type": "object", "properties": properties, "required": required}


TEXT = {"type": "string"}
TEXTS = {"type": "array", "items": TEXT}
SPECS = {
    "rulebook_route": ("Load the rules and recipes that apply to a question. Always call this first.",
                       _schema(["question"], question=TEXT, also_open={
                           **TEXTS, "description": "ids of extra files to open, taken from the not_loaded list"})),
    "pinecone_search": ("Search the full text of the person's files. Use only when the rulebook does not settle it.",
                        _schema(["query"], query=TEXT)),
    "submit_answer": ("Give the final answer. Call exactly once, last.", _schema(
        ["answer", "sources"],
        answer={**TEXT, "description": "What the person reads. Short, plain Markdown."},
        sources={**TEXTS, "description": "The `source` values of files that support the answer. Empty if none."},
        checkpoint={"type": "object", "description": "Only when you must ask instead of guessing.",
                    "properties": {"reason": TEXT, "question": TEXT, "options": TEXTS},
                    "required": ["reason", "question"]})),
    "box_sync": ("Start checking Box for new and changed files.", _schema([])),
    "deepgram_transcribe": ("Transcribe an audio file that is in the person's Box folder.",
                            _schema(["file_name"], file_name=TEXT)),
    "diagnose_and_compile": ("Start working out a fix when the person corrects your previous answer.",
                             _schema(["correction"], correction={**TEXT, "description": "The person's own words"})),
    "lint_rulebook": ("Check every rulebook file for errors.", _schema([])),
    "run_replay_eval": ("Start re-testing every past correction against the current rulebook.", _schema([])),
    "policy_probe": ("Try a forbidden Box action and report how the gateway refused it.", _schema([])),
}


async def rulebook_route(run: agent.Run, question: str, also_open: list[str] = ()) -> dict:
    found = rulebook.route(run.root, question, also_open)
    files = []
    for page in found["loaded"]:
        content = page.render()
        run.files[page.path] = {"path": page.path, "title": page.meta["title"], "content": content,
                                "sha": hashlib.sha256(content.encode()).hexdigest()[:12],
                                "box_id": page.meta.get("source_box_id"), "file": page.meta.get("source_name")}
        files.append({"source": page.path, "original_file": page.meta.get("source_name"), "content": content})
    rules = [p for p in found["loaded"] if p.path.startswith("positions/")]
    run.step(f"Opened {len(rules)} {'page' if len(rules) == 1 else 'pages'} of your rulebook")
    return {"files": files, "terms": found["terms"], "not_loaded": found["others"]}


async def pinecone_search(run: agent.Run, query: str) -> dict:
    run.step("Searching the full text of your files")
    versions = [f"{d['box_id']}:{d['sha1']}" for d in db.rows("SELECT box_id, sha1 FROM docs WHERE status='ok'")]
    hits = await connectors.pinecone_query(query, versions)
    for hit in hits:
        key = f"box:{hit['box_id']}"
        kept = run.hits.setdefault(key, {"source": key, "box_id": hit["box_id"], "file": hit["name"], "passages": []})
        if hit["text"] not in kept["passages"]:
            kept["passages"].append(hit["text"])
    return {"results": [{"source": f"box:{h['box_id']}", "file": h["name"], "text": h["text"]} for h in hits]}


async def submit_answer(run: agent.Run, answer: str, sources: list[str], checkpoint: dict | None = None) -> dict:
    if not answer.strip():
        raise ToolError("answer is empty")
    known = {**run.files, **run.hits}
    unknown = [s for s in sources if s not in known]
    if unknown:
        raise ToolError(f"These sources were not loaded in this turn: {', '.join(unknown)}. Use only: {', '.join(known)}")
    if checkpoint and not str(checkpoint.get("question", "")).strip():
        checkpoint = None
    if checkpoint:
        checkpoint = {"reason": str(checkpoint.get("reason", "")), "question": str(checkpoint["question"]),
                      "options": [str(o) for o in checkpoint.get("options") or []][:4]}
    citations = []
    for s in dict.fromkeys(sources):
        if s.startswith("recipes/"):
            continue  # a recipe is a way of working, not evidence
        item = known[s]
        citations.append({"source": s, "box_id": item.get("box_id"),
                          "file": item.get("file") or item.get("title"), "kind": "rule" if s in run.files else "text"})
    run.submission = {"answer": answer.strip(), "checkpoint": checkpoint, "citations": citations}
    return {"ok": True}


async def box_sync(run: agent.Run) -> dict:
    run.step("Checking Box")
    jobs.start("sync", sync.run)
    return {"started": True, "note": "The person can watch progress in the side panel."}


async def deepgram_transcribe(run: agent.Run, file_name: str) -> dict:
    wanted = file_name.strip().lower()
    matches = [d for d in db.rows("SELECT box_id, name FROM docs") if wanted in d["name"].lower()
               and sync.audio_type(d["name"])]
    if len(matches) != 1:
        names = [d["name"] for d in (matches or db.rows("SELECT name FROM docs")) if sync.audio_type(d["name"])]
        raise ToolError(f"Found {len(matches)} recordings with that name. Recordings: {', '.join(names) or 'none'}")
    run.step(f"Listening to {matches[0]['name']}")
    audio = await connectors.box_download(matches[0]["box_id"])
    text = await connectors.transcribe(audio, sync.audio_type(matches[0]["name"]))
    key = f"box:{matches[0]['box_id']}"
    run.hits[key] = {"source": key, "box_id": matches[0]["box_id"], "file": matches[0]["name"], "passages": [text]}
    return {"source": key, "transcript": text}


async def diagnose_and_compile(run: agent.Run, correction: str) -> dict:
    previous = db.row("SELECT id FROM turns WHERE conversation=? AND status='done' AND id!=? "
                      "ORDER BY created DESC LIMIT 1", run.conversation, run.turn)
    if not previous:
        raise ToolError("There is no earlier answer in this conversation to correct.")
    run.proposal = improve.start(previous["id"], correction)
    run.step("Working out what to change")
    return {"started": True, "note": "The proposed change will appear under your reply for the person to approve."}


async def lint_rulebook(run: agent.Run) -> dict:
    run.step("Checking the rulebook for errors")
    return rulebook.lint(run.root)


async def run_replay_eval(run: agent.Run) -> dict:
    run.step("Re-testing past corrections")
    cases = len(improve.load_cases()["cases"])
    if cases:
        jobs.start("regression", improve.run_regression)
    return {"started": bool(cases), "past_corrections": cases}


async def policy_probe(run: agent.Run) -> dict:
    run.step("Trying a forbidden action")
    return await security.probe()


HANDLERS = {name: globals()[name] for name in SPECS}


async def handle(token: str, body: dict) -> dict | None:
    """Answer one JSON-RPC message. None means a notification, which needs no reply."""
    run = agent.RUNS.get(token)
    if run is None:
        raise KeyError("unknown token")
    if "id" not in body:
        return None
    method, params = body.get("method"), body.get("params") or {}
    if method == "initialize":
        result = {"protocolVersion": params.get("protocolVersion", "2024-11-05"), "capabilities": {"tools": {}},
                  "serverInfo": {"name": "karen", "version": "0.1.0"}}
    elif method == "tools/list":
        result = {"tools": [{"name": n, "description": SPECS[n][0], "inputSchema": SPECS[n][1]} for n in run.tools]}
    elif method == "tools/call":
        name = params.get("name")
        try:
            if name not in run.tools:
                raise ToolError(f"There is no tool called {name}")
            value, failed = await HANDLERS[name](run, **(params.get("arguments") or {})), False
        except (ToolError, TypeError, connectors.ConnectorError) as e:
            value, failed = {"error": str(e)}, True
        result = {"content": [{"type": "text", "text": json.dumps(value, ensure_ascii=False)}], "isError": failed}
    elif method == "ping":
        result = {}
    else:
        return {"jsonrpc": "2.0", "id": body["id"], "error": {"code": -32601, "message": "Method not found"}}
    return {"jsonrpc": "2.0", "id": body["id"], "result": result}
