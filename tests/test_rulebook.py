import json

import pytest

from karen import config, db, improve, rulebook, security, sync


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    for name, path in (("HOME", ""), ("DATA", "data"), ("RULEBOOK", "rulebook")):
        monkeypatch.setattr(config, name, tmp_path / path)
    monkeypatch.setattr(config, "EVALS", tmp_path / "evals" / "regression.json")
    monkeypatch.setattr(config, "FOUND_FILE", tmp_path / "data" / "connections.json")
    monkeypatch.setattr(config, "ROUTES_FILE", tmp_path / "data" / "routes.json")
    rulebook.ensure(config.RULEBOOK)
    yield tmp_path
    db.close()


def add(pid, title, triggers, body="## From documents\n\n- A rule.", depends=(), **extra):
    meta = {"id": pid, "title": title, "triggers": triggers, "depends_on": list(depends), "referenced_by": [],
            "source_box_id": "1", "source_name": f"{pid}.txt", "deadlines": [], **extra}
    page = rulebook.Page(f"positions/{pid}.md", meta, body)
    (config.RULEBOOK / page.path).write_text(page.render())
    rulebook.relink(config.RULEBOOK)


def failing(report):
    return {c["name"] for c in report["checks"] if not c["ok"]}


def test_the_seed_rulebook_is_valid():
    assert rulebook.lint(config.RULEBOOK)["ok"]


def test_lint_finds_each_kind_of_fault():
    root = config.RULEBOOK
    add("a", "Lease", ["lease"])
    add("b", "Deposit", ["deposit"], depends=["a"])
    assert rulebook.lint(root)["ok"]

    add("a", "Lease", ["lease"], depends=["b"])
    assert failing(rulebook.lint(root)) == {"No circular links"}

    add("a", "Lease", ["lease"], depends=["nowhere"])
    assert failing(rulebook.lint(root)) == {"Links point somewhere"}

    add("a", "Lease", ["lease"], body="x" * (rulebook.FILE_BUDGET + 1))
    assert failing(rulebook.lint(root)) == {"Files are small enough"}

    add("a", "Lease", ["lease"])
    (root / "routing-index.md").write_text("old")
    assert failing(rulebook.lint(root)) == {"Index is up to date"}

    (root / "positions" / "a.md").write_text("---\nid: [broken\n---\ntext")
    assert "Headers are valid" in failing(rulebook.lint(root))


def test_routing_is_exact_and_follows_links():
    add("lease", "Mill Lane lease", ["rent", "notice period"], depends=["deposit-rules"])
    add("deposit-rules", "Deposit rules", ["bond"])
    add("van", "Van insurance", ["van"])
    found = rulebook.route(config.RULEBOOK, "What is the notice period on my lease?")
    ids = [p.id for p in found["loaded"]]
    assert {"master-router", "contract-check", "lease", "deposit-rules"} <= set(ids)
    assert "van" not in ids and "van" in [o["id"] for o in found["others"]]
    again = rulebook.route(config.RULEBOOK, "What is the notice period on my lease?")
    assert ids == [p.id for p in again["loaded"]]


def test_corrections_and_added_triggers_survive_a_resync():
    add("client-a", "Client A", ["client a"], body="## From documents\n\n- A deposit may be asked for.")
    improve.apply_edits(config.RULEBOOK, "rule", [
        {"op": "add_correction", "path": "positions/client-a.md", "text": "- 2027-01-01: Always 50% upfront."},
        {"op": "add_trigger", "path": "positions/client-a.md", "trigger": "Upfront"}])
    sync._write(config.RULEBOOK, {"id": "1", "path": "new.txt"}, "client-a",
                {"title": "Client A, new version", "triggers": ["client a"], "rules": ["The day rate is 700."]})
    rulebook.relink(config.RULEBOOK)
    text = (config.RULEBOOK / "positions/client-a.md").read_text()
    assert text.count("Always 50% upfront.") == 1 and "700" in text and "may be asked" not in text
    assert "upfront" in rulebook.parse("x", text).meta["triggers"]
    assert rulebook.lint(config.RULEBOOK)["ok"]


@pytest.mark.parametrize("cause, edits", [
    ("rule", [{"op": "replace", "path": "recipes/contract-check.md", "old": "amendment", "new": "x"}]),   # wrong folder
    ("rule", [{"op": "add_correction", "path": "positions/../../karen.toml", "text": "x"}]),              # outside
    ("rule", [{"op": "replace", "path": "positions/a.md", "old": "A rule.", "new": "Another."}]),         # lost on re-sync
    ("rule", [{"op": "add_correction", "path": "positions/a.md", "text": "## Corrections\n"}]),           # nothing said
    ("reasoning", [{"op": "add_correction", "path": "recipes/contract-check.md", "text": "Client A pays 50%"}]),
    ("reasoning", [{"op": "replace", "path": "recipes/contract-check.md", "old": "not in there", "new": "x"}]),
])
def test_unsafe_edits_are_refused(cause, edits):
    add("a", "A", ["a thing"])
    with pytest.raises(improve.BadEdit):
        improve.apply_edits(rulebook.candidate("t"), cause, edits)


def test_a_replaced_correction_must_be_removed():
    add("a", "A", ["thing"], body="## Corrections\n\n- 2027-01-01: Pay 50%.\n\n## From documents\n\n- A rule.")
    db.insert("proposals", id="old", turn="t", correction="c", status="approved", created=0,
              edits=[{"op": "add_correction", "path": "positions/a.md", "text": "Pay 50%."}])
    with pytest.raises(improve.BadEdit, match="Pay 50%"):
        improve.check_replaced(config.RULEBOOK, [{"id": "old"}])
    improve.apply_edits(config.RULEBOOK, "rule", [
        {"op": "replace", "path": "positions/a.md", "old": "- 2027-01-01: Pay 50%.", "new": ""},
        {"op": "add_correction", "path": "positions/a.md", "text": "Pay 40%."}])
    improve.check_replaced(config.RULEBOOK, [{"id": "old"}])
    assert rulebook.lint(config.RULEBOOK)["ok"]


def test_links_that_would_form_a_circle_are_left_out():
    add("a", "A", ["one"])
    add("b", "B", ["two"])
    sync._link(config.RULEBOOK, {"a": ["b", "missing"], "b": ["a"]})
    rulebook.relink(config.RULEBOOK)
    assert rulebook.lint(config.RULEBOOK)["ok"]


def test_chunks_cover_the_whole_text():
    text = " ".join(f"Sentence number {i}." for i in range(900))
    parts = sync.chunks(text)
    assert all(len(p) <= 1400 for p in parts)
    assert all(f"number {i}." in " ".join(parts) for i in range(900))


def test_connector_urls_may_not_carry_credentials(home):
    (home / "karen.toml").write_text('[connectors]\nbox = "https://user:pw@example.com/x"\n')
    with pytest.raises(config.ConfigError):
        config.load()


def test_scan_finds_keys_without_showing_them(home, monkeypatch):
    value = "pcsk_" + "a1B2" * 10
    monkeypatch.setenv("PINECONE_API_KEY", value)
    (home / "stray.txt").write_text("sk-" + "proj-" + "Z9y8" * 10)
    result = security.scan()
    found = {p["name"]: p["found"] for p in result["providers"]}
    assert not result["clean"] and found["Pinecone"] and found["Language model"] == ["stray.txt (file)"]
    assert value not in json.dumps(result)


def test_many_corrections_never_block_a_sync():
    add("a", "A", ["thing"])
    path = config.RULEBOOK / "positions/a.md"
    page = rulebook.parse("positions/a.md", path.read_text())
    for i in range(60):
        rulebook.add_correction(page, f"Correction {i} about a clause, as long as an ordinary sentence usually is.")
    path.write_text(page.render())
    rules = [f"Rule {i} from the document, also of an ordinary length for a sentence." for i in range(80)]
    sync._write(config.RULEBOOK, {"id": "1", "path": "a.txt"}, "a", {"title": "A", "triggers": ["thing"], "rules": rules})
    rulebook.relink(config.RULEBOOK)
    text = path.read_text()
    assert rulebook.lint(config.RULEBOOK)["ok"] and all(f"Correction {i} " in text for i in range(60))


def test_a_name_in_the_glossary_leads_to_its_page():
    add("lease", "Mill Lane lease", ["rent"])
    add("van", "Van insurance", ["van"])
    sync._glossary(config.RULEBOOK, {"lease": [{"term": "Tomasz", "meaning": "The site manager"}]}, set())
    found = rulebook.route(config.RULEBOOK, "Who is Tomasz?")
    assert "lease" in [p.id for p in found["loaded"]] and "site manager" in found["terms"][0]
    assert "van" not in [p.id for p in found["loaded"]]


def test_deleting_a_chat_keeps_what_was_approved():
    from fastapi import HTTPException

    from karen import main
    for turn, chat, status in (("t1", "chat-one", "done"), ("t2", "chat-two", "done"), ("t3", "chat-busy", "running")):
        db.insert("turns", id=turn, conversation=chat, question=f"Question {turn}", context=[], status=status, created=1)
    for pid, turn, status in (("kept", "t1", "approved"), ("draft", "t1", "ready"), ("other", "t2", "ready")):
        db.insert("proposals", id=pid, turn=turn, correction="x", status=status, created=1)
    main.forget("chat-one")
    with pytest.raises(HTTPException):
        main.forget("chat-busy")
    assert {r["id"] for r in db.rows("SELECT id FROM turns")} == {"t2", "t3"}
    assert {r["id"] for r in db.rows("SELECT id FROM proposals")} == {"kept", "other"}


def test_discord_wording_keeps_sources_and_questions():
    from karen import channels
    turn = {"status": "done", "answer": "It depends.", "citations": [{"file": "Lease.pdf"}, {"file": "Lease.pdf"}],
            "checkpoint": {"question": "Which lease?", "options": ["Car", "Studio"]}}
    assert channels._wording(turn) == "It depends.\n\n**Which lease?**\n- Car\n- Studio\n\nFrom Lease.pdf"
    assert channels.LINK.search("https://discord.com/channels/12/345").group(1) == "345"
    assert not channels.LINK.search("https://example.com/12/345")
