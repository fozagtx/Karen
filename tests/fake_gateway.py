"""TEST ONLY. Stands in for the Sprites gateway so karen can be exercised away from a Sprite.

It keeps a small Box folder and a Pinecone index in memory and refuses what the policy does not list. Language-model
calls go to a real OpenAI-compatible endpoint (UPSTREAM_LLM). karen never imports this file.
"""
import hashlib
import json
import math
import os
import re
from pathlib import Path

import httpx
from fastapi import FastAPI, Request, Response

app = FastAPI()
ROOT = "/v1/gateway"
FILES: dict[str, dict] = {}
FOLDERS: dict[str, dict] = {"0": {"name": "All Files", "parent": None}}
VECTORS: dict[str, dict] = {}
SEEN: list[dict] = []          # every request, so a test can assert that no credential was ever sent
TRANSCRIPT = os.environ.get("FAKE_TRANSCRIPT", "What upfront payment does Client A owe?")
POLICY = [("GET", r"2\.0/folders/\d+(/items)?"), ("GET", r"2\.0/files/\d+/content"), ("POST", r"2\.0/folders"),
          ("POST", r"upload/files/content")]


def put(name: str, data: bytes, parent: str = "0") -> str:
    found = next((i for i, f in FILES.items() if f["name"] == name and f["parent"] == parent), None)
    fid = found or str(1000 + len(FILES))
    FILES[fid] = {"name": name, "data": data, "parent": parent, "sha1": hashlib.sha1(data).hexdigest()}
    return fid


def load(folder: str) -> None:
    for path in sorted(Path(folder).iterdir()):
        put(path.name, path.read_bytes())


if os.environ.get("FAKE_BOX_DIR"):
    load(os.environ["FAKE_BOX_DIR"])


@app.middleware("http")
async def record(request: Request, call_next):
    SEEN.append({"method": request.method, "path": request.url.path, "authorization": request.headers.get("authorization")})
    return await call_next(request)


@app.get("/seen")
async def seen():
    return SEEN


@app.post("/box/{name}")
async def change(name: str, request: Request):
    return {"id": put(name, await request.body())}


@app.get("/box")
async def listing():
    return [{"id": i, "name": f["name"], "parent": FOLDERS[f["parent"]]["name"], "size": len(f["data"])}
            for i, f in FILES.items()]


@app.api_route(ROOT + "/box/{conn}/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def box(conn: str, path: str, request: Request):
    if not any(request.method == m and re.fullmatch(p, path) for m, p in POLICY):
        return Response(json.dumps({"error": "access denied by connector policy"}), 403, media_type="application/json")
    if path == "2.0/folders":
        body = await request.json()
        fid = str(500 + len(FOLDERS))
        FOLDERS[fid] = {"name": body["name"], "parent": body["parent"]["id"]}
        return Response(json.dumps({"id": fid}), 201, media_type="application/json")
    if path == "upload/files/content":
        form = await request.form()
        attributes = form["attributes"]
        attributes = json.loads(attributes if isinstance(attributes, str) else await attributes.read())
        fid = put(attributes["name"], await form["file"].read(), attributes["parent"]["id"])
        return Response(json.dumps({"entries": [{"id": fid}]}), 201, media_type="application/json")
    oid = path.split("/")[2]
    if path.endswith("/items"):
        entries = [{"type": "folder", "id": i, "name": f["name"]} for i, f in FOLDERS.items() if f["parent"] == oid]
        entries += [{"type": "file", "id": i, "name": f["name"], "sha1": f["sha1"], "size": len(f["data"])}
                    for i, f in FILES.items() if f["parent"] == oid]
        offset, limit = int(request.query_params.get("offset", 0)), int(request.query_params.get("limit", 100))
        return {"total_count": len(entries), "entries": entries[offset:offset + limit]}
    if path.endswith("/content"):
        return Response(FILES[oid]["data"]) if oid in FILES else Response(status_code=404)
    return {"id": oid, "name": FOLDERS[oid]["name"]}


def _vector(text: str) -> list[float]:
    """Hashed bag of words: enough for related text to score higher than unrelated text."""
    v = [0.0] * 1024
    for word in re.findall(r"[a-z0-9]+", text.lower()):
        v[int(hashlib.md5(word.encode()).hexdigest(), 16) % 1024] += 1
    norm = math.sqrt(sum(x * x for x in v)) or 1
    return [x / norm for x in v]


@app.post(ROOT + "/pinecone/{conn}/{path:path}")
async def pinecone(conn: str, path: str, request: Request):
    body = await request.json()
    if path == "embed":
        return {"data": [{"values": _vector(i["text"])} for i in body["inputs"]]}
    if path == "indexes/karen/upsert":
        VECTORS.update({v["id"]: v for v in body["vectors"]})
        return {"upsertedCount": len(body["vectors"])}
    if path == "indexes/karen/query":
        allowed = (body.get("filter") or {}).get("version", {}).get("$in")
        scored = [{"id": i, "score": sum(a * b for a, b in zip(v["values"], body["vector"], strict=True)),
                   "metadata": v["metadata"]}
                  for i, v in VECTORS.items() if allowed is None or v["metadata"]["version"] in allowed]
        return {"matches": sorted(scored, key=lambda m: -m["score"])[:body["topK"]]}
    return Response(status_code=404)


@app.post(ROOT + "/deepgram/{conn}/v1/listen")
async def deepgram(conn: str, request: Request):
    if len(await request.body()) < 100:
        return Response(status_code=400)
    return {"results": {"channels": [{"alternatives": [{"transcript": TRANSCRIPT}]}]}}


@app.api_route(ROOT + "/llm/{conn}/{path:path}", methods=["GET", "POST"])
async def llm(conn: str, path: str, request: Request):
    async with httpx.AsyncClient(timeout=180) as client:
        r = await client.request(request.method, f"{os.environ['UPSTREAM_LLM']}/{path}", content=await request.body(),
                                 headers={"content-type": "application/json"})
    return Response(r.content, r.status_code, media_type=r.headers.get("content-type"))
