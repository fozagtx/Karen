"""Every outside call goes through a Sprites connector. No request here ever carries a credential."""
import asyncio
import json
import re

import httpx

from . import config

LABELS = {"box": "Box", "pinecone": "Pinecone", "deepgram": "Deepgram", "llm": "The language model",
          "discord": "Discord"}


class ConnectorError(Exception):
    def __init__(self, name: str, message: str, status: int | None = None):
        super().__init__(message)
        self.name, self.status = name, status


_client: httpx.AsyncClient | None = None


def client() -> httpx.AsyncClient:
    global _client
    if _client is None or _client.is_closed:
        _client = httpx.AsyncClient(timeout=httpx.Timeout(180, connect=15), follow_redirects=True)
    return _client


async def close() -> None:
    if _client is not None:
        await _client.aclose()


def base(name: str) -> str:
    url = config.load()["connectors"][name]
    if not url:
        raise ConnectorError(name, f"{LABELS[name]} is not connected yet. Open Connections to add it.")
    return url


async def gateway_list() -> dict:
    """Every connection this Sprite may use, those closed to it, and what could be added, as Fly reports them."""
    known = next((u for u in config.load()["connectors"].values() if "/v1/gateway/" in u), None)
    root = known.split("/v1/gateway/")[0] if known else "http://sprite.internal"
    try:
        response = await client().get(f"{root}/v1/gateway/list", timeout=30)
        response.raise_for_status()
        return response.json()
    except (httpx.HTTPError, ValueError) as e:
        raise ConnectorError("fly", f"Fly's connector list could not be read ({type(e).__name__}).") from e


async def request(name: str, method: str, path: str, *, ok=(200, 201, 202), retry: bool = True, **kw) -> httpx.Response:
    """Call a connector. Retries only rate limits and gateway hiccups, which are safe to repeat here."""
    url = f"{base(name)}/{path.lstrip('/')}"
    for attempt in range(4):
        try:
            response = await client().request(method, url, **kw)
        except httpx.HTTPError as e:
            if attempt < 2 and retry and isinstance(e, httpx.ConnectError):
                await asyncio.sleep(1 + attempt)
                continue
            raise ConnectorError(name, f"{LABELS[name]} could not be reached ({type(e).__name__}).") from e
        if response.status_code in ok:
            return response
        if retry and response.status_code in (429, 502, 503, 504) and attempt < 3:
            await asyncio.sleep(min(float(response.headers.get("retry-after", 2**attempt)), 20))
            continue
        detail = response.text[:300].strip()
        if response.status_code == 403:
            message = f"{LABELS[name]} refused this (403). Check the connector's access policy. {detail}"
        elif response.status_code == 402:
            message = (f"{LABELS[name]} is out of credit or has reached its spend limit (402). "
                       f"Add credit or raise the limit with the provider. {detail}")
        else:
            message = f"{LABELS[name]} answered {response.status_code}. {detail}"
        raise ConnectorError(name, message, response.status_code)
    raise AssertionError("unreachable")


# --- Box -------------------------------------------------------------------------------------------

SNAPSHOT_FOLDER = "karen-snapshots"


async def box_list(folder_id: str) -> list[dict]:
    """Every file under a folder, including subfolders. Skips Karen's own backups."""
    files, queue, seen = [], [(folder_id, "")], set()
    while queue:
        fid, prefix = queue.pop(0)
        if fid in seen:
            continue
        seen.add(fid)
        offset = 0
        while True:
            page = (await request("box", "GET", f"2.0/folders/{fid}/items", params={
                "fields": "id,type,name,sha1,size,modified_at", "limit": 500, "offset": offset})).json()
            entries = page["entries"]
            for item in entries:
                if item["type"] == "folder" and item["name"] != SNAPSHOT_FOLDER:
                    queue.append((item["id"], f"{prefix}{item['name']}/"))
                elif item["type"] == "file":
                    files.append({**item, "path": prefix + item["name"]})
            offset += len(entries)
            if not entries or offset >= page.get("total_count", 0):
                break
    return files


async def box_download(file_id: str) -> bytes:
    return (await request("box", "GET", f"2.0/files/{file_id}/content")).content


async def box_upload(parent: str, name: str, content: bytes, kind: str) -> dict:
    attributes = json.dumps({"name": name, "parent": {"id": parent}})
    # Box needs `attributes` before the file part; httpx keeps this order.
    parts = [("attributes", (None, attributes, "application/json")), ("file", (name, content, kind))]
    prefix = config.load()["routes"]["box_upload_prefix"].strip("/")
    sent = await request("box", "POST", f"{prefix}/files/content", files=parts, retry=False)
    return sent.json()["entries"][0]


async def box_upload_snapshot(name: str, content: bytes) -> dict:
    parent = str(config.load()["box"]["folder_id"])
    folder = None
    offset = 0
    while folder is None:
        page = (await request("box", "GET", f"2.0/folders/{parent}/items", params={
            "fields": "id,type,name", "limit": 500, "offset": offset})).json()
        folder = next((i["id"] for i in page["entries"]
                       if i["type"] == "folder" and i["name"] == SNAPSHOT_FOLDER), None)
        offset += len(page["entries"])
        if not page["entries"] or offset >= page.get("total_count", 0):
            break
    if folder is None:
        folder = (await request("box", "POST", "2.0/folders", json={
            "name": SNAPSHOT_FOLDER, "parent": {"id": parent}})).json()["id"]
    entry = await box_upload(folder, name, content, "application/zip")
    return {"file_id": entry["id"], "name": name, "folder": SNAPSHOT_FOLDER}


# --- Pinecone --------------------------------------------------------------------------------------

def _pinecone_path(operation: str) -> str:
    cfg = config.load()
    path = operation if operation == "query" else f"vectors/{operation}"
    return f"indexes/{cfg['pinecone']['index']}/{path}" if cfg["routes"]["pinecone_style"] == "named" else path


async def embed(texts: list[str], kind: str) -> list[list[float]]:
    """kind is 'passage' for documents and 'query' for questions."""
    pc = config.load()["pinecone"]
    vectors = []
    for start in range(0, len(texts), 90):
        batch = texts[start:start + 90]
        if pc["embed_with"] == "llm":
            prefix = config.load()["routes"]["llm_prefix"].strip("/")
            data = (await request("llm", "POST", f"{prefix}/embeddings".lstrip("/"), json={
                "model": pc["llm_embed_model"], "input": batch, "dimensions": 1024})).json()["data"]
            vectors += [d["embedding"] for d in data]
        else:
            data = (await request("pinecone", "POST", "embed", json={
                "model": pc["embed_model"],
                "parameters": {"input_type": kind, "truncate": "END"},
                "inputs": [{"text": t} for t in batch]})).json()["data"]
            vectors += [d["values"] for d in data]
    return vectors


async def pinecone_upsert(records: list[dict]) -> None:
    namespace = config.load()["pinecone"]["namespace"]
    for start in range(0, len(records), 100):
        await request("pinecone", "POST", _pinecone_path("upsert"),
                      json={"vectors": records[start:start + 100], "namespace": namespace})


async def pinecone_query(text: str, versions: list[str], top_k: int = 6) -> list[dict]:
    """Search, limited to the current version of each file, so replaced files never resurface."""
    if not versions:
        return []
    [vector] = await embed([text], "query")
    found = (await request("pinecone", "POST", _pinecone_path("query"), json={
        "vector": vector, "topK": top_k, "includeMetadata": True,
        "namespace": config.load()["pinecone"]["namespace"],
        "filter": {"version": {"$in": versions}}})).json()
    return [{"score": round(m.get("score", 0), 4), **m["metadata"]} for m in found.get("matches", [])]


# --- Deepgram --------------------------------------------------------------------------------------

async def transcribe(audio: bytes, content_type: str) -> str:
    model = config.load()["deepgram"]["model"]
    result = (await request("deepgram", "POST", "v1/listen", content=audio,
                            params={"model": model, "smart_format": "true"},
                            headers={"Content-Type": content_type})).json()
    channels = result.get("results", {}).get("channels") or [{}]
    alternatives = channels[0].get("alternatives") or [{}]
    return alternatives[0].get("transcript", "").strip()


# --- Language model --------------------------------------------------------------------------------

def llm_uri() -> str:
    prefix = config.load()["routes"]["llm_prefix"].strip("/")
    return f"{base('llm')}/{prefix}".rstrip("/")


_limit_field = {}  # model -> the name its provider uses for the reply limit


async def complete(model: str, messages: list[dict], limit: int, prefix: str | None = None, **extra) -> dict:
    """One chat completion from whichever provider the connector holds."""
    if prefix is None:
        prefix = config.load()["routes"]["llm_prefix"]
    path = f"{prefix.strip('/')}/chat/completions".lstrip("/")
    field = _limit_field.get(model, "max_tokens")
    try:
        reply = await request("llm", "POST", path, json={"model": model, "messages": messages, field: limit, **extra})
    except ConnectorError as e:
        # Newer OpenAI models refuse max_tokens and name the field they want instead.
        if e.status != 400 or field != "max_tokens" or "max_completion_tokens" not in str(e):
            raise
        field = "max_completion_tokens"
        reply = await request("llm", "POST", path, json={"model": model, "messages": messages, field: limit, **extra})
    _limit_field[model] = field
    return reply.json()


async def llm_problem() -> str | None:
    """Ask the provider directly what is wrong, because ZeroClaw reports only that the call failed."""
    try:
        await complete(config.load()["llm"]["model"], [{"role": "system", "content": "Reply briefly."},
                                                       {"role": "user", "content": "Say ok"}], 256)
    except ConnectorError as e:
        return str(e)
    return None


async def llm_json(system: str, user: str, *, judge: bool = False, check=None) -> dict:
    """One completion that must be a JSON object. `check` may raise ValueError; the model gets one chance to fix it."""
    llm = config.load()["llm"]
    model = (judge and llm["judge_model"]) or llm["model"]
    if not model:
        raise ConnectorError("llm", "No model is set. Add llm.model to karen.toml.")
    messages = [{"role": "system", "content": system + "\n\nReply with one JSON object and nothing else."},
                {"role": "user", "content": user}]
    problem = ""
    for _ in range(3):
        body = await complete(model, messages, 6000)
        text = body["choices"][0]["message"].get("content") or ""
        try:
            match = re.search(r"\{.*\}", text, re.S)
            if not match:
                raise ValueError("there was no JSON object in the reply")
            value = json.loads(match.group(0))
            if check:
                check(value)
            return value
        except ValueError as e:
            problem = str(e)
            messages += [{"role": "assistant", "content": text or "(empty)"},
                         {"role": "user", "content": f"That cannot be used: {problem}. Send the corrected JSON object."}]
    raise ConnectorError("llm", f"The language model did not return a usable result: {problem}")
