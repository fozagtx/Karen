"""The rulebook: Markdown files with YAML headers, a deterministic router, and the linter."""
import datetime as dt
import hashlib
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

import yaml

from . import config

CORRECTIONS = "## Corrections"
FROM_DOCS = "## From documents"
FILE_BUDGET = 8_000        # characters in one file
ROUTE_BUDGET = 30_000      # characters loaded for one question
MAX_POSITIONS = 6
REQUIRED = {"id": str, "title": str, "triggers": list, "depends_on": list, "referenced_by": list}
STOP = set("a an and are as at be by do does did for from has have how i in is it its me my of on or our "
           "should that the their them there they this to was we what when where which who will with you your".split())


@dataclass
class Page:
    path: str   # relative to the rulebook, for example positions/acme-contract.md
    meta: dict
    body: str

    @property
    def id(self) -> str:
        return self.meta.get("id", "")

    def render(self) -> str:
        head = yaml.safe_dump(self.meta, sort_keys=False, allow_unicode=True, width=1000)
        return f"---\n{head}---\n\n{self.body.strip()}\n"


def parse(path: str, text: str) -> Page:
    match = re.match(r"---\n(.*?)\n---\n?(.*)", text, re.S)
    if not match:
        raise ValueError("the YAML header is missing")
    try:
        meta = yaml.safe_load(match.group(1))
    except yaml.YAMLError as e:
        raise ValueError(f"the YAML header is not valid: {str(e).splitlines()[0]}") from e
    if not isinstance(meta, dict):
        raise ValueError("the YAML header is not a set of fields")
    return Page(path, meta, match.group(2).strip())


def page_paths(root: Path) -> list[str]:
    return [str(p.relative_to(root)) for folder in ("positions", "recipes") for p in sorted((root / folder).glob("*.md"))]


def pages(root: Path) -> list[Page]:
    return [parse(p, (root / p).read_text()) for p in page_paths(root)]


def ensure(root: Path = config.RULEBOOK) -> None:
    if not root.exists():
        shutil.copytree(config.SEED, root)
        (root / "positions" / ".gitkeep").unlink(missing_ok=True)
        relink(root)


def digest(root: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(root.rglob("*.md")):
        h.update(str(p.relative_to(root)).encode() + b"\0" + p.read_bytes() + b"\0")
    return h.hexdigest()


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60].strip("-") or "note"


# --- Links and index -------------------------------------------------------------------------------

def render_index(all_pages: list[Page]) -> str:
    lines = ["# Routing index", "", "Built automatically from the file headers. If a question contains every word of a "
             "trigger, the files beside it are loaded.", "", "| Trigger | Files |", "| --- | --- |"]
    table: dict[str, list[str]] = {}
    for page in all_pages:
        for trigger in page.meta.get("triggers") or []:
            table.setdefault(str(trigger).lower().replace("|", "/"), []).append(page.path)
    lines += [f"| {t} | {', '.join(table[t])} |" for t in sorted(table)]
    return "\n".join(lines) + "\n"


def relink(root: Path) -> None:
    """Rebuild the generated parts: referenced_by (the reverse of depends_on) and the routing index."""
    all_pages = pages(root)
    for page in all_pages:
        refs = sorted(p.id for p in all_pages if page.id in (p.meta.get("depends_on") or []))
        if page.meta.get("referenced_by") != refs:
            page.meta["referenced_by"] = refs
            (root / page.path).write_text(page.render())
    (root / "routing-index.md").write_text(render_index(all_pages))


# --- Router ----------------------------------------------------------------------------------------

def words(text: str) -> set[str]:
    found = re.findall(r"[a-z0-9]+", text.lower())
    return {w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w for w in found}


def route(root: Path, question: str, also_open: list[str] = ()) -> dict:
    """Pick files for a question with plain word matching: same question, same files, every time."""
    all_pages = pages(root)
    by_id = {p.id: p for p in all_pages}
    asked = words(question)

    def score(page: Page) -> int:
        hits = 0
        for trigger in page.meta.get("triggers") or []:
            wanted = words(str(trigger)) - STOP
            if wanted and wanted <= asked:
                hits += 2 * len(wanted)
        return hits + len((words(page.meta.get("title", "")) - STOP) & asked)

    ranked = sorted(((score(p), p) for p in all_pages), key=lambda pair: (-pair[0], pair[1].path))
    positions = [p for s, p in ranked if s and p.path.startswith("positions/")][:MAX_POSITIONS]
    recipes = [p for s, p in ranked if s and p.path.startswith("recipes/") and p.id != "master-router"][:2]
    queue = [p for p in [by_id.get("master-router")] if p]
    queue += [by_id[i] for i in also_open if i in by_id] + positions + recipes
    loaded: list[Page] = []
    size = 0
    while queue:
        page = queue.pop(0)
        if page in loaded or size + len(page.render()) > ROUTE_BUDGET:
            continue
        loaded.append(page)
        size += len(page.render())
        queue += [by_id[i] for i in page.meta.get("depends_on") or [] if i in by_id]
    others = [{"id": p.id, "title": p.meta.get("title", "")} for p in all_pages
              if p not in loaded and p.path.startswith("positions/")]
    return {"loaded": loaded, "others": others}


# --- Linter ----------------------------------------------------------------------------------------

def lint(root: Path) -> dict:
    """Deterministic checks. Returns {ok, checks: [{name, ok, issues}]}."""
    issues: dict[str, list[str]] = {"Headers are valid": [], "Links point somewhere": [], "No circular links": [],
                                    "Files are small enough": [], "Index is up to date": []}
    good: list[Page] = []
    for path in page_paths(root):
        text = (root / path).read_text()
        if len(text) > FILE_BUDGET:
            issues["Files are small enough"].append(f"{path} has {len(text)} characters; the limit is {FILE_BUDGET}")
        try:
            page = parse(path, text)
        except ValueError as e:
            issues["Headers are valid"].append(f"{path}: {e}")
            continue
        bad = [f"{path}: {key} is missing or has the wrong type" for key, kind in REQUIRED.items()
               if not isinstance(page.meta.get(key), kind)]
        for key in ("triggers", "depends_on", "referenced_by"):
            if isinstance(page.meta.get(key), list) and not all(isinstance(v, str) for v in page.meta[key]):
                bad.append(f"{path}: every entry in {key} must be text")
        if page.meta.get("id") != Path(path).stem:
            bad.append(f"{path}: id must match the file name")
        if page.meta.get("triggers") == []:
            bad.append(f"{path}: needs at least one trigger, or it can never be loaded")
        if path.startswith("recipes/") and "source_box_id" in page.meta:
            bad.append(f"{path}: recipes hold steps, not facts from a document")
        if path.startswith("positions/") and "source_box_id" not in page.meta:
            bad.append(f"{path}: source_box_id is missing")
        for item in page.meta.get("deadlines") or []:
            try:
                dt.date.fromisoformat(item["date"])
            except (KeyError, TypeError, ValueError):
                bad.append(f"{path}: a deadline has no valid date")
        issues["Headers are valid"] += bad
        if not bad:
            good.append(page)

    ids: dict[str, Page] = {}
    for page in good:
        if page.id in ids:
            issues["Headers are valid"].append(f"{page.path}: id {page.id} is used twice")
        ids[page.id] = page
    for page in good:
        for key in ("depends_on", "referenced_by"):
            for target in page.meta[key]:
                if target not in ids:
                    issues["Links point somewhere"].append(f"{page.path}: {key} names {target}, which does not exist")
        for target in page.meta["depends_on"]:
            if target in ids and page.id not in ids[target].meta["referenced_by"]:
                issues["Links point somewhere"].append(f"{ids[target].path}: referenced_by should list {page.id}")
        for source in page.meta["referenced_by"]:
            if source in ids and page.id not in ids[source].meta["depends_on"]:
                issues["Links point somewhere"].append(f"{page.path}: {source} does not depend on it")
    cycle = find_cycle({i: p.meta["depends_on"] for i, p in ids.items()})
    if cycle:
        issues["No circular links"].append(" → ".join(cycle))

    index = root / "routing-index.md"
    if not issues["Headers are valid"] and (not index.exists() or index.read_text() != render_index(good)):
        issues["Index is up to date"].append("routing-index.md does not match the file headers")
    try:
        parse("glossary.md", (root / "glossary.md").read_text())
    except (OSError, ValueError) as e:
        issues["Headers are valid"].append(f"glossary.md: {e}")
    checks = [{"name": name, "ok": not found, "issues": found} for name, found in issues.items()]
    return {"ok": all(c["ok"] for c in checks), "checks": checks, "files": len(page_paths(root))}


def find_cycle(graph: dict[str, list[str]]) -> list[str] | None:
    done: set[str] = set()

    def visit(node: str, trail: list[str]) -> list[str] | None:
        if node in trail:
            return trail[trail.index(node):] + [node]
        if node in done:
            return None
        for target in graph.get(node, []):
            found = visit(target, trail + [node])
            if found:
                return found
        done.add(node)
        return None

    for start in sorted(graph):
        found = visit(start, [])
        if found:
            return found
    return None


# --- Sections and swapping -------------------------------------------------------------------------

def section(body: str, heading: str) -> str:
    match = re.search(rf"^{re.escape(heading)}\n(.*?)(?=^## |\Z)", body, re.S | re.M)
    return match.group(1).strip() if match else ""


def plain(text: str) -> str:
    """One line of text, without any headings, bullets or dates the model put in front."""
    lines = [re.sub(r"^(?:[-*•]\s+|\d{4}-\d\d-\d\d:\s*)+", "", ln.strip()) for ln in text.splitlines()
             if not ln.lstrip().startswith("#")]
    return " ".join(" ".join(lines).split())


def add_correction(page: Page, text: str) -> None:
    """Corrections get their own section, which a re-sync from Box never touches."""
    line = f"- {dt.date.today().isoformat()}: {plain(text)}"
    existing = section(page.body, CORRECTIONS)
    rest = re.sub(rf"^{re.escape(CORRECTIONS)}\n.*?(?=^## |\Z)", "", page.body, flags=re.S | re.M).strip()
    page.body = f"{CORRECTIONS}\n\n{existing + chr(10) if existing else ''}{line}\n\n{rest}".strip()


def candidate(name: str) -> Path:
    """A scratch copy of the live rulebook to change and test."""
    path = config.DATA / "candidates" / name
    shutil.rmtree(path, ignore_errors=True)
    shutil.copytree(config.RULEBOOK, path)
    return path


def promote(path: Path) -> None:
    """Make a checked candidate live, keeping the old rulebook in data/history."""
    history = config.DATA / "history" / dt.datetime.now(dt.UTC).strftime("%Y%m%dT%H%M%S%f")
    history.parent.mkdir(parents=True, exist_ok=True)
    config.RULEBOOK.rename(history)
    try:
        path.rename(config.RULEBOOK)
    except OSError:
        history.rename(config.RULEBOOK)
        raise
