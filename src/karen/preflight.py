"""`python -m karen.preflight`: call every connector once, work out its routes, and say what to fix."""
import asyncio
import json

from . import config, connectors


async def _try(name: str, method: str, path: str, **kw) -> tuple[int | None, str]:
    try:
        r = await connectors.client().request(method, f"{connectors.base(name)}/{path}", timeout=60, **kw)
        return r.status_code, r.text[:200]
    except Exception as e:
        return None, str(e) or type(e).__name__


async def check() -> dict:
    """Read-only calls, except one tiny embedding and one tiny completion. Nothing is written to Box or Pinecone."""
    cfg, routes, report = config.load(), {}, {}

    status, text = await _try("box", "GET", f"2.0/folders/{cfg['box']['folder_id']}/items", params={"limit": 1})
    report["box"] = {"ok": status == 200, "detail": "" if status == 200 else f"{status}: {text}"}

    if cfg["pinecone"]["embed_with"] == "pinecone":
        status, text = await _try("pinecone", "POST", "embed", json={
            "model": cfg["pinecone"]["embed_model"], "parameters": {"input_type": "query"}, "inputs": [{"text": "hello"}]})
        embeds = status == 200
    else:
        embeds, status, text = True, None, ""
    if not embeds:
        report["pinecone"] = {"ok": False, "detail": f"embed answered {status}: {text}"}
    else:
        query = {"vector": [0.1] * 1024, "topK": 1, "namespace": cfg["pinecone"]["namespace"]}
        for style, path in (("named", f"indexes/{cfg['pinecone']['index']}/query"), ("raw", "query")):
            status, text = await _try("pinecone", "POST", path, json=query)
            if status == 200:
                routes["pinecone_style"] = style
                break
        report["pinecone"] = {"ok": status == 200, "detail": "" if status == 200 else
                              f"query answered {status}: {text}. Is there a 1024-dimension index called "
                              f"{cfg['pinecone']['index']}?"}

    status, text = await _try("deepgram", "POST", "v1/listen", params={"model": cfg["deepgram"]["model"]},
                              content=_silence(), headers={"Content-Type": "audio/wav"})
    report["deepgram"] = {"ok": status == 200, "detail": "" if status == 200 else f"{status}: {text}"}

    if not cfg["llm"]["model"]:
        report["llm"] = {"ok": False, "detail": "llm.model is not set in karen.toml"}
    else:
        tried = []
        for prefix in ("v1", "", "api/v1"):
            status, text = await _try("llm", "POST", f"{prefix}/chat/completions".lstrip("/"), json={
                "model": cfg["llm"]["model"], "max_tokens": 16, "messages": [
                    {"role": "system", "content": "Reply briefly."}, {"role": "user", "content": "Say ok"}]})
            if status == 200:
                routes["llm_prefix"] = prefix
                break
            tried.append(f"/{prefix} answered {status}: {text}")
        report["llm"] = {"ok": status == 200, "detail": "" if status == 200 else "; ".join(tried)}
    return {"routes": routes, "report": report}


def _silence() -> bytes:
    """A quarter second of silent 8 kHz mono WAV."""
    import io
    import wave
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(b"\0\0" * 2000)
    return buffer.getvalue()


async def main() -> int:
    result = await check()
    await connectors.close()
    config.DATA.mkdir(parents=True, exist_ok=True)
    config.ROUTES_FILE.write_text(json.dumps(result["routes"], indent=2))
    for name, item in result["report"].items():
        detail = f": {item['detail']}" if item["detail"] else ""
        print(f"{'ok  ' if item['ok'] else 'FAIL'}  {connectors.LABELS[name]}{detail}")
    return 0 if all(i["ok"] for i in result["report"].values()) else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
