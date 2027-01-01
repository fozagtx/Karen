"""The zero-secrets proof: look for credentials on this machine, and try something the gateway must refuse."""
import json
import os
import re
from pathlib import Path

import httpx

from . import config, connectors

PROVIDERS = {"Box": ("BOX",), "Pinecone": ("PINECONE",), "Deepgram": ("DEEPGRAM",),
             "Language model": ("LLM", "OPENAI", "ANTHROPIC", "OPENROUTER", "GEMINI", "GOOGLE_API", "GROQ", "MISTRAL",
                                "TOGETHER", "FIREWORKS", "DEEPSEEK", "XAI", "COHERE", "CEREBRAS")}
SECRET_NAME = re.compile(r"(API_?KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL|PRIVATE_KEY)", re.I)
SECRET_VALUE = {
    "Language model": re.compile(rb"\b(?:sk-|gsk_|xai-|AIza)[A-Za-z0-9_-]{20,}"),
    "Pinecone": re.compile(rb"\bpcsk_[A-Za-z0-9_]{20,}"),
}
SKIP_DIRS = {".git", ".venv", "node_modules", "__pycache__", "bin"}


def _environments() -> list[tuple[str, dict[str, str]]]:
    """This process and every other process whose environment we may read."""
    found = [("this app", dict(os.environ))]
    for path in Path("/proc").glob("[0-9]*/environ"):
        try:
            pairs = [p.split("=", 1) for p in path.read_bytes().decode(errors="replace").split("\0") if "=" in p]
            name = (path.parent / "comm").read_text().strip()
        except OSError:
            continue
        found.append((name, dict(pairs)))
    return found


def scan() -> dict:
    """Report names and places only. A value is never returned, even if one is found."""
    findings: dict[str, set[str]] = {p: set() for p in PROVIDERS}
    other: set[str] = set()
    holders: dict[str, set[str]] = {}
    environments = _environments()
    names = set()
    for process, env in environments:
        for name, value in env.items():
            names.add(name)
            holders.setdefault(name, set()).add(process)
            if not value:
                continue
            owner = next((p for p, marks in PROVIDERS.items() if any(m in name.upper() for m in marks)), None)
            if SECRET_NAME.search(name):
                (findings[owner] if owner else other).add(name)
            for provider, pattern in SECRET_VALUE.items():
                if pattern.search(value.encode()):
                    findings[provider].add(name)
    files = 0
    for folder, dirs, entries in os.walk(config.HOME):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for entry in entries:
            path = Path(folder) / entry
            try:
                if path.stat().st_size > 50_000_000:
                    continue
                data = path.read_bytes()
            except OSError:
                continue
            files += 1
            for provider, pattern in SECRET_VALUE.items():
                if pattern.search(data):
                    findings[provider].add(f"{path.relative_to(config.HOME)} (file)")

    def where(found: set[str]) -> list[str]:
        return [f"{n} (in {', '.join(sorted(holders[n]))})" if n in holders else n for n in sorted(found)]

    return {"clean": not any(findings.values()),
            "providers": [{"name": p, "clean": not f, "found": where(f)} for p, f in findings.items()],
            "other": sorted(other), "checked": {"variables": len(names), "processes": len(environments), "files": files}}


async def probe() -> dict:
    """One allowed call, then one forbidden call. File 0 cannot exist, so even a missing policy deletes nothing."""
    folder = config.load()["box"]["folder_id"]
    allowed = await _call("GET", f"2.0/folders/{folder}")
    blocked = await _call("DELETE", "2.0/files/0")
    try:
        body = json.loads(blocked["body"])
        from_box = isinstance(body, dict) and body.get("type") == "error" and "request_id" in body
    except ValueError:
        from_box = False
    if blocked["status"] == 403 and not from_box:
        verdict = "blocked"
    elif blocked["status"] is None:
        verdict = "unreachable"
    else:
        verdict = "not_blocked"
    return {"verdict": verdict, "allowed": allowed, "blocked": blocked}


async def _call(method: str, path: str) -> dict:
    try:
        response = await connectors.client().request(method, f"{connectors.base('box')}/{path}", timeout=30)
    except (httpx.HTTPError, connectors.ConnectorError) as e:
        return {"request": f"{method} /{path}", "status": None, "reason": str(e) or type(e).__name__, "body": ""}
    shown = response.text[:600] if method == "DELETE" else ""  # the allowed call's body is the person's folder
    return {"request": f"{method} /{path}", "status": response.status_code, "reason": response.reason_phrase, "body": shown}
