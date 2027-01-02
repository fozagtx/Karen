"""What Karen is connected to, and asking her from a Discord channel. Fly holds every key, the bot's included.

In Discord, Karen reads one channel, and answers one person: whoever sent the code shown on Karen's own page.
"""
import asyncio
import json
import logging
import re
import secrets

from . import agent, config, connectors, db

log = logging.getLogger("karen")
API = "api/v10"
LINK = re.compile(r"discord(?:app)?\.com/channels/\d+/(\d+)")
NO_WORDS = ("I can see a message, but not its words. In the Discord Developer Portal, "
            "open Bot and turn on Message Content Intent.")


class BadLink(Exception):
    pass


def settings() -> dict:
    return db.get_meta("discord") or {}


def save(**values) -> None:
    db.set_meta("discord", {**settings(), **values})


async def status() -> dict:
    """Each service as Fly has it now, plus what is left to do for Discord. New connections are put to use here."""
    listing = await connectors.gateway_list()
    connected = listing.get("connections") or []
    services, found = {}, {}
    for name in config.CONNECTORS:
        address = config.load()["connectors"][name]
        # The model can come from any provider, so it is recognised by its address; the rest by their name.
        match = next((c for c in connected if address and c.get("gateway_base_url", "").rstrip("/") == address), None)
        if not match and name != "llm":
            match = next((c for c in connected if c.get("provider") == name), None)
            if match:
                found[name] = match["gateway_base_url"]
        if match:
            policy = match.get("access_policy") or {}
            services[name] = {"fly": "connected", "url": match.get("manage_url"), "open": bool(policy.get("allow_all"))}
            continue
        provider = "custom_api" if name == "llm" else name
        closed = name != "llm" and next((c for c in listing.get("restricted") or [] if c.get("provider") == name), None)
        offer = next((c for c in listing.get("available") or [] if c.get("provider") == provider), None) or {}
        services[name] = {"fly": "restricted", "url": closed.get("manage_url") or offer.get("setup_url")} if closed else {
            "fly": "available" if offer else "unavailable", "url": offer.get("setup_url")}
    if found:
        config.DATA.mkdir(parents=True, exist_ok=True)
        before = json.loads(config.FOUND_FILE.read_text()) if config.FOUND_FILE.exists() else {}
        config.FOUND_FILE.write_text(json.dumps({**before, **found}, indent=2))
    s = settings()
    return {"services": services, "model": config.load()["llm"]["model"], "discord": {
        "channel": s.get("channel_name") if s.get("channel") else None, "person": s.get("person_name"),
        "code": s.get("code"), "error": s.get("error")}}


async def choose(link: str) -> None:
    """Start reading the channel behind a link, and make a code that proves who the person is."""
    match = LINK.search(link)
    if not match:
        raise BadLink("That isn't a link to a Discord channel. It looks like https://discord.com/channels/123/456.")
    channel = match.group(1)
    info = (await connectors.request("discord", "GET", f"{API}/channels/{channel}")).json()
    newest = (await connectors.request("discord", "GET", f"{API}/channels/{channel}/messages", params={"limit": 1})).json()
    save(channel=channel, channel_name=info.get("name") or "your channel", last=newest[0]["id"] if newest else "0",
         code=secrets.token_hex(4), person=None, person_name=None, error=None)


def stop() -> None:
    db.set_meta("discord", {})


def _wording(turn: dict) -> str:
    if turn["status"] != "done":
        return turn["error"] or "Something went wrong. Please ask me again."
    text = turn["answer"]
    if turn["checkpoint"]:
        text += "\n\n**" + turn["checkpoint"]["question"] + "**"
        text += "".join(f"\n- {o}" for o in turn["checkpoint"]["options"])
    files = list(dict.fromkeys(c["file"] for c in turn["citations"] or []))
    return text + (f"\n\nFrom {', '.join(files)}" if files else "")


async def _say(channel: str, text: str, reply_to: str) -> None:
    for start in range(0, len(text), 1900):  # Discord refuses messages over 2000 characters
        await connectors.request("discord", "POST", f"{API}/channels/{channel}/messages", json={
            "content": text[start:start + 1900], "allowed_mentions": {"parse": []},
            "message_reference": {"message_id": reply_to, "fail_if_not_exists": False}})


async def check() -> None:
    """Read what is new in the channel and answer it, oldest first."""
    channel = settings()["channel"]
    new = (await connectors.request("discord", "GET", f"{API}/channels/{channel}/messages",
                                    params={"after": settings()["last"], "limit": 50})).json()
    for item in sorted(new, key=lambda m: int(m["id"])):
        s = settings()
        if s.get("channel") != channel:
            return  # turned off, or moved to another channel, in the meantime
        save(last=item["id"])  # first, so a restart never answers the same message twice
        author = item["author"]
        if author.get("bot"):
            continue
        text = re.sub(r"<@[!&]?\d+>", "", item.get("content") or "").strip()
        if not s.get("person"):
            if not text:
                save(error=NO_WORDS)
            elif secrets.compare_digest(text.lower().encode(), s["code"].encode()):
                save(person=author["id"], person_name=author.get("global_name") or author["username"], code=None, error=None)
                await _say(channel, "That's you. Ask me anything about your files. I answer only you here.", item["id"])
        elif author["id"] == s["person"]:
            if not text:
                await _say(channel, NO_WORDS, item["id"])
                continue
            turn = agent.ask(f"discord-{channel}", text[:8000])
            while (row := db.row("SELECT * FROM turns WHERE id=?", turn)) and row["status"] == "running":
                await asyncio.sleep(0.5)
            if row:
                await _say(channel, _wording(row), item["id"])


async def listen() -> None:
    """Discord can't call a private Sprite, so look for new messages every few seconds while awake."""
    while True:
        await asyncio.sleep(3)
        if not settings().get("channel"):
            continue
        try:
            await check()
            if (settings().get("error") or "").startswith("Discord "):
                save(error=None)
        except Exception as e:
            log.warning("discord: %s", e)
            if settings().get("channel"):
                known = isinstance(e, connectors.ConnectorError)
                save(error=str(e) if known else "Discord could not be read. I'll keep trying.")
            await asyncio.sleep(20)
