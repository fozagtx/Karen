# Karen

Karen is a personal secretary on its own private computer. It reads the contracts, receipts and notes in your Box
folder, answers by text or voice, and sleeps when you don't need it. When it gets something wrong, you correct it once.
It finds the cause, tests a fix, and keeps the rule after you approve it.

It runs on a [Fly.io Sprite](https://sprites.dev) with [ZeroClaw](https://github.com/zeroclaw-labs/zeroclaw) as the
agent. Box, Pinecone, Deepgram and the language model are all reached through Sprites connectors, so no API key is ever
on the Sprite.

## How it works

```
browser ──► FastAPI on :8080 ──► zeroclaw (a fresh process for each question)
                 ▲                    │ 
                 └── /mcp/<token> ◄───┘  tools: rulebook_route, pinecone_search, submit_answer, …
                 │
                 └──► Sprites gateway ──► Box · Pinecone · Deepgram · language model
```

**Answering.** Each question starts a new ZeroClaw process with a one-time tool address. Plain word matching picks the
rulebook pages to load, so the same question always loads the same pages. Karen searches Pinecone only if those pages
don't settle it. An answer can cite only files that were opened for that question, and the server checks this. If the
question is ambiguous, Karen asks instead of guessing.

**Correcting.**

1. *Diagnose.* The model gets the pages that were loaded for the wrong answer and decides whether a rule was missing or
   wrong, or the reasoning was.
2. *Draft.* It proposes a small edit, made on a copy of the rulebook. Code limits what it may touch: a rule fix can
   change only `positions/`, a reasoning fix only `recipes/`.
3. *Check.* The linter checks headers, links, circular links, file sizes and the index. Then your question is asked
   again by a fresh agent that isn't told anything changed, and the answer is graded against your correction. Every
   earlier correction is re-tested too.
4. *Approve.* You see the change side by side with its results. Approving makes it live, adds it to the tests, and
   uploads a snapshot to `karen-snapshots/` in Box. The server refuses to approve anything that failed or that was
   tested on an older rulebook.

Corrections are kept apart from what came out of the documents, so syncing a changed file never removes them.

## Set it up

**1. Create the connectors** in the Fly dashboard under Sprites → Connectors. A connector refuses every Sprite until you
give it an access policy. Allow your Sprite, and only these calls:

| Connector | Allow |
| --- | --- |
| Box | `GET 2.0/folders/*`, `GET 2.0/files/*/content`, `POST 2.0/folders`, `POST upload/files/content` |
| Pinecone | `POST embed`, `POST indexes/karen/query`, `POST indexes/karen/upsert` |
| Deepgram | `POST v1/listen` |
| OpenRouter or OpenAI | `POST …/chat/completions` |

If a service has no ready-made connector, use a custom API connector with the same calls.

**2. Create a Pinecone index** called `karen`: dense, 1024 dimensions, cosine.

**3. Install it on the Sprite:**

```bash
sprite create karen
sprite console -s karen
git clone https://github.com/fozagtx/Karen.git /workspace/karen && cd /workspace/karen
scripts/setup_sprite.sh
```

The script installs ZeroClaw (checksum verified) and the Python packages, finds your connector addresses, tests each
one and starts the service. Then set two things in `karen.toml`: `box.folder_id` (the number in the folder's Box
address) and `llm.model`. Run the script again to re-test.

**Keep the Sprite's address private**, which is the default. Karen has no login of its own: anyone who can open the
page can read your files' contents and change the rulebook. For a public demo, point it at a folder of sample files.

## Check-ins while it sleeps

A sleeping Sprite can't wake itself. While awake, Karen re-checks Box every 12 hours, and catches up when it wakes if
one was missed. For a fixed schedule, run this from any machine that stays on:

```bash
sprite exec -s karen -- curl -fsS -X POST -H 'x-karen: 1' http://localhost:8080/api/checkin
```

## On disk

```
zeroclaw.toml            ZeroClaw config, filled in for each run
karen.toml               connector addresses and settings (no secrets)
rulebook/positions/      rules from your documents, plus your corrections
rulebook/recipes/        step-by-step ways of working, with no facts in them
rulebook/glossary.md     names and terms
rulebook/routing-index.md  which words load which pages (built automatically)
evals/regression.json    every approved correction, re-tested before each new one
data/                    SQLite database and earlier rulebooks
```

## Development

```bash
uv venv && uv pip install -e . --group dev
.venv/bin/python -m pytest
scripts/build_css.sh     # after changing classes in the page; app.css is committed
```

To run everything away from a Sprite, `tests/fake_gateway.py` stands in for the gateway with sample Box files. It needs
an OpenAI-compatible endpoint for the model. Start it with
`cd tests && FAKE_BOX_DIR=box UPSTREAM_LLM=<url> uvicorn fake_gateway:app --port 8091` and point the connectors in
`karen.toml` at `http://127.0.0.1:8091/v1/gateway/<box|pinecone|deepgram|llm>/test`.

## Limits

- Reads text, Markdown, CSV, HTML, JSON, email, PDF, Word and audio files. Scans, photos and spreadsheets are listed
  under "Not read".
- The replay test uses a language model, so a correct fix can occasionally fail it. "Try again" repeats the checks.
- If the Sprite restarts during a sync or a correction, Karen says so and you start it again.

Figtree, the page's typeface, is used under the SIL Open Font License (`src/karen/static/figtree-LICENSE.txt`).
