"""`python -m karen.preflight`: call every connector once, work out its routes, and say what to fix."""
import asyncio
import json

from . import config, connectors


async def _try(name: str, method: str, path: str, whole: bool = False, **kw) -> tuple[int | None, str]:
    for wait in (1, 3, None):  # the gateway can answer 502 on the first call after a pause
        try:
            r = await connectors.client().request(method, f"{connectors.base(name)}/{path}", timeout=60, **kw)
        except Exception as e:
            return None, str(e) or type(e).__name__
        if wait is None or r.status_code not in (502, 503, 504):
            break
        await asyncio.sleep(wait)
    return r.status_code, r.text if whole else r.text[:200]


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
        status, text = await _try("pinecone", "POST", f"indexes/{cfg['pinecone']['index']}/query", json=query)
        if status == 200:
            routes["pinecone_style"] = "named"
        elif (await _try("pinecone", "POST", "query", json=query))[0] == 200:  # a custom connector for one index
            status, routes["pinecone_style"] = 200, "raw"
        report["pinecone"] = {"ok": status == 200, "detail": "" if status == 200 else
                              f"query answered {status}: {text}. Is there a 1024-dimension index called "
                              f"{cfg['pinecone']['index']}?"}

    status, text = await _try("deepgram", "POST", "v1/listen", params={"model": cfg["deepgram"]["model"]},
                              content=_silence(), headers={"Content-Type": "audio/wav"})
    report["deepgram"] = {"ok": status == 200, "detail": "" if status == 200 else f"{status}: {text}"}

    report["llm"] = await _check_llm(cfg, routes)
    return {"routes": routes, "report": report}


async def _check_llm(cfg: dict, routes: dict) -> dict:
    """Any provider with an OpenAI-style chat/completions address works, if the model can call tools."""
    model, tried = cfg["llm"]["model"], []
    usual = ["v1", "", "api/v1", "openai/v1", "v1beta/openai"]
    prefixes = list(dict.fromkeys([cfg["routes"]["llm_prefix"].strip("/"), *usual]))
    if not model:
        return {"ok": False, "detail": "llm.model is not set in karen.toml." + await _models(prefixes)}
    tool = {"type": "function", "function": {"name": "ready", "description": "Say that you are ready.",
                                             "parameters": {"type": "object", "properties": {}}}}
    messages = [{"role": "system", "content": "You are being tested."},
                {"role": "user", "content": "Call the ready tool now."}]
    for prefix in prefixes:
        try:
            reply = await connectors.complete(model, messages, 1000, prefix=prefix, tools=[tool], tool_choice="auto")
            called = reply["choices"][0]["message"].get("tool_calls")
        except connectors.ConnectorError as e:
            tried.append(f"/{prefix}: {e}")
            if e.status is None:
                break
            continue
        except (KeyError, IndexError, TypeError, ValueError):
            tried.append(f"/{prefix}: the reply was not a chat completion")
            continue
        routes["llm_prefix"] = prefix
        return {"ok": bool(called), "detail": "" if called else
                f"{model} answered but did not call the test tool. Karen needs a model that can call tools."}
    return {"ok": False, "detail": " | ".join(tried) + await _models(prefixes)}


async def _models(prefixes: list[str]) -> str:
    """Name some of the models this key can use, if the provider lists them."""
    for prefix in prefixes:
        status, text = await _try("llm", "GET", f"{prefix}/models".lstrip("/"), whole=True)
        if status is None:
            break
        try:
            listed = json.loads(text)
            names = sorted(m.get("id") or m["modelId"] for m in listed.get("data") or listed["items"])
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
        if status == 200 and names:
            more = f" and {len(names) - 40} more" if len(names) > 40 else ""
            return f"\n      Models your key can use: {', '.join(names[:40])}{more}"
    return ""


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
