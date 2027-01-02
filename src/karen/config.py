"""Settings. Connector URLs only: there is no field for a key anywhere in karen."""
import json
import os
import tomllib
from pathlib import Path
from urllib.parse import urlsplit

HOME = Path(os.environ.get("KAREN_HOME") or Path(__file__).resolve().parents[2])
DATA = HOME / "data"
RULEBOOK = HOME / "rulebook"
EVALS = HOME / "evals" / "regression.json"
SEED = Path(__file__).resolve().parents[2] / "seed"
ROUTES_FILE = DATA / "routes.json"  # written by preflight
FOUND_FILE = DATA / "connections.json"  # addresses Karen found by asking Fly, used where karen.toml has none
PORT = int(os.environ.get("PORT", "8080"))

CONNECTORS = ("box", "pinecone", "deepgram", "llm", "discord")

DEFAULTS = {
    "connectors": {name: "" for name in CONNECTORS},
    "box": {"folder_id": "0"},
    "pinecone": {
        "index": "karen",
        "namespace": "karen",
        "embed_model": "multilingual-e5-large",
        "embed_with": "pinecone",
        "llm_embed_model": "text-embedding-3-small",
    },
    "deepgram": {"model": "nova-3"},
    "llm": {"model": "", "judge_model": ""},
    "secretary": {"checkin_hours": 12, "timezone": "UTC"},
    "routes": {"llm_prefix": "v1", "box_upload_prefix": "upload", "pinecone_style": "named"},
}


class ConfigError(Exception):
    pass


def load() -> dict:
    """Defaults, then routes found by preflight, then karen.toml. Read on each use, so edits apply live."""
    cfg = {section: dict(values) for section, values in DEFAULTS.items()}
    if ROUTES_FILE.exists():
        cfg["routes"].update(json.loads(ROUTES_FILE.read_text()))
    path = HOME / "karen.toml"
    if path.exists():
        for section, values in tomllib.loads(path.read_text()).items():
            if section not in cfg:
                raise ConfigError(f"karen.toml: unknown section [{section}]")
            unknown = set(values) - set(DEFAULTS[section])
            if unknown:
                raise ConfigError(f"karen.toml: unknown setting {', '.join(sorted(unknown))} in [{section}]")
            cfg[section].update(values)
    if FOUND_FILE.exists():
        for name, url in json.loads(FOUND_FILE.read_text()).items():
            cfg["connectors"][name] = cfg["connectors"].get(name) or url
    for name, url in cfg["connectors"].items():
        if not url:
            continue
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise ConfigError(f"karen.toml: connectors.{name} is not a web address")
        if parts.username or parts.password or parts.query:
            raise ConfigError(f"karen.toml: connectors.{name} must not carry a credential or query string")
        cfg["connectors"][name] = url.rstrip("/")
    return cfg
