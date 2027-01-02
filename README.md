# Karen

**A personal secretary that lives on a [Fly.io](https://fly.io) stateful computer, on call 24/7.** Built for Fly.io
Hack-mas, with [ZeroClaw](https://github.com/zeroclaw-labs/zeroclaw) as the agent.

Give Karen your contracts, receipts, notes and voice memos. Ask by typing or talking, and every answer names the file it
came from. Correct her once and she keeps the rule.

## Why I built it

I'm a student, and I wanted an AI secretary. What I didn't have was a budget for one. This is the era of expensive
sandboxes, and a secretary who forgets everything when her sandbox closes isn't much use.

So I gave mine her own computer instead: a Fly.io Sprite. It's stateful, so her rulebook, our chats and everything I've
corrected stay on its disk. It sleeps when I don't need it and wakes up remembering all of it. And because Fly.io holds my
keys, I can let her use my real accounts without putting a single key on her computer.

## What she does

| You can | How |
| --- | --- |
| Add files | Press **Add files**, or drop them on the page. They go into your own Box folder. |
| Ask | Type, or press the microphone. |
| Check an answer | Open the file it names, or **What I looked at**. |
| Fix an answer | Press **Correct this**. You approve the change before it counts. |
| Manage chats | Reopen or delete any past chat from the side panel. |
| See what's due | Dates to act on appear on the home screen. |

## How Fly.io makes it work

Two parts of Fly.io make this possible:

- **A [Sprite](https://sprites.dev) is her computer.** Her rulebook, past chats and every correction you approve are on
  its disk. It sleeps when nobody needs it and wakes with everything still there when you open the page.
- **Sprites connectors hold the keys.** Karen uses your Box, Pinecone, Deepgram and language model accounts, but no API key
  is ever on the Sprite. Fly adds the key to each request on the way out and refuses what isn't allowed. Karen's
  **Security** page shows this live: it asks Box to delete a file, and Fly blocks it.

Fly also guards the front door. The Sprite's address opens only for people in your Fly organization.

## What Karen is built with

| Integration | What it does | How it connects |
| --- | --- | --- |
| **Fly.io Sprite** | Karen's computer: runs everything and keeps her memory | – |
| **Sprites connectors** | Hold every key and decide what Karen may do | – |
| **Box** | Your files, and a backup each time you approve a correction | Fly connector |
| **Pinecone** | Finds the right passage when her rules don't settle a question | Fly connector |
| **Deepgram** | Turns your voice and your recordings into text | Fly connector |
| **Your language model** | Any OpenAI-style provider that can call tools, with your own key | Fly connector |
| **Discord** (optional) | Ask Karen from a private channel | Fly connector |
| **ZeroClaw** | The agent that works through each question | Runs on the Sprite |

## How it fits together

```
your browser
     │  Fly.io login
     ▼
┌─ Fly.io Sprite ─────────────────────────────────────────┐
│  Karen's page and API ──► ZeroClaw agent                │
│         ▲                      │ calls Karen's tools    │
│         └──────────────────────┘                        │
│  on disk: rulebook · corrections · chats                │
└─────────────────────────┬───────────────────────────────┘
                          │  no keys in here
                          ▼
              Fly.io Sprites connectors  ◄── your keys live here
                          │
                          ▼
        Box · Pinecone · Deepgram · language model
```

Each question starts a new ZeroClaw process, set up from [`zeroclaw.toml`](zeroclaw.toml), so nothing carries over by
accident. ZeroClaw can normally run commands and edit files. Here it gets only Karen's own tools
([`tools.py`](src/karen/tools.py)), and the server accepts only sources that were really opened for that question.

## How answers and corrections work

**Answering.** Plain word matching picks the rulebook pages to load, so the same question always loads the same pages.
Karen searches Pinecone only if those pages don't settle it. If the question is ambiguous, Karen asks instead of
guessing.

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

Do the steps in order. Steps 1–3 happen in your browser, step 4 on your own computer, and steps 5–8 inside the Sprite.
Your keys go into Fly's dashboard only. Never put one in this repository, in `karen.toml` or on the Sprite.

You need accounts with [Fly.io](https://fly.io), [Box](https://box.com), [Pinecone](https://pinecone.io) and
[Deepgram](https://deepgram.com).

**Bring your own key for the language model.** Karen has no default provider or model. Use any provider that offers an
OpenAI-style `chat/completions` address, and any of its models that can call tools.

### 1. Prepare Box and Pinecone

- **Box:** make a folder for Karen. It can be empty, because you can add files from Karen's page later. Open it and copy
  the number at the end of its address: in `app.box.com/folder/123456789` it is `123456789`.
- **Pinecone:** create an index with these settings. Choose your own vectors, not an integrated embedding model.

  | Setting | Value |
  | --- | --- |
  | Name | `karen` |
  | Type | dense |
  | Dimension | `1024` |
  | Metric | cosine |

### 2. Create the Sprite

On your own computer (macOS or Linux), install the Sprites command line, sign in and create the Sprite:

```bash
curl -fsSL https://sprites.dev/install.sh | sh
sprite login
sprite create karen
```

If that leaves you in a shell inside the Sprite, type `exit` to come back.

### 3. Add the four connectors

In the Fly dashboard, open **Sprites → Connectors** and add these:

| Connector | What it asks for |
| --- | --- |
| Box | sign in with Box |
| Pinecone | an API key from the Pinecone console |
| Deepgram | an API key from the Deepgram console |
| Your model provider | your own API key for it |

If your model provider isn't in the list, choose **Custom API**. Enter the provider's base address (the part before
`/chat/completions`) and your key, sent as a bearer token.

**Then give each one an access policy that includes the `karen` Sprite:** type `karen` under *Name prefix*. Without a policy, a connector refuses every
Sprite. Leave its path limits open for now; step 9 tightens them.

### 4. Copy the code to the Sprite

If this repository is **private**, run this on your own computer. It sends the code over without putting a GitHub login
on the Sprite:

```bash
git clone https://github.com/fozagtx/Karen.git && cd Karen
git archive --format=tar.gz HEAD | sprite exec -s karen -- bash -c 'mkdir -p ~/karen && tar -xzf - -C ~/karen'
```

If it is **public**, skip that and run `git clone https://github.com/fozagtx/Karen.git ~/karen` inside the Sprite.

Now open a shell in the Sprite. Everything up to step 8 runs there:

```bash
sprite console -s karen
cd ~/karen && ls        # you should see karen.example.toml
```

### 5. Install ZeroClaw and the Python packages

```bash
V=v0.9.1; T=x86_64-unknown-linux-gnu
curl -fsSL -o /tmp/zeroclaw.tgz https://github.com/zeroclaw-labs/zeroclaw/releases/download/$V/zeroclaw-$T.tar.gz
echo "970e2fe0f2edb7d3fe5bb76b23540e37e69f13fd20f910996003ad3615b1d6e8  /tmp/zeroclaw.tgz" | sha256sum -c
mkdir -p bin && tar -xzf /tmp/zeroclaw.tgz -C bin zeroclaw
bin/zeroclaw --version

python3 --version       # must be 3.11 or newer
python3 -m venv .venv
.venv/bin/pip install -e .
```

The checksum line must say `OK`. On an ARM machine (`uname -m` says `aarch64`), use `scripts/setup_sprite.sh` instead.

### 6. Fill in karen.toml

Ask the Sprite for each connector's address:

```bash
sprite-env connectors find box
sprite-env connectors find pinecone
sprite-env connectors find deepgram
sprite-env connectors list        # find your model provider's connector here
```

Each connector has an address like `http://sprite.internal/v1/gateway/box/<connection id>`. On older Sprites it starts with
`https://api.sprites.dev/v1/gateway/`. If one says `restricted`, its access policy leaves this Sprite out: go back to
step 3.

Copy the example and open it in an editor:

```bash
cp karen.example.toml karen.toml
nano karen.toml         # or vi
```

Set these, and leave the rest alone:

```toml
[connectors]
box = "the Box address"
pinecone = "the Pinecone address"
deepgram = "the Deepgram address"
llm = "your model provider's address"

[box]
folder_id = "123456789"     # your number from step 1; "0" means your whole Box account

[llm]
model = "the model you want"  # exactly as your provider writes it
```

Not sure of the model's exact name? Leave it empty and do step 7. It lists the models your key can use, if your provider
offers a list.

### 7. Test the real connections

```bash
.venv/bin/python -m karen.preflight
```

This calls all four services once and checks that your model can call tools. You want:

```
ok    Box
ok    Pinecone
ok    Deepgram
ok    The language model
```

Fix any `FAIL` with the table below and run it again. Don't go on until all four say `ok`.

### 8. Start Karen

```bash
sprite-env services create karen --cmd "$PWD/.venv/bin/python" --args "-m,karen.main" --dir "$PWD" --http-port 8080
curl http://localhost:8080/healthz      # {"ok":true}
```

Then, on your own computer, run `sprite proxy 8080 -s karen`, leave it running and open <http://localhost:8080>. For the
Sprite's own web address, run `sprite url -s karen`.

Try it:

1. Press **Add files** and choose one of your own. Karen puts it in your Box folder and reads it. If the folder already
   has files, press **Check Box** instead.
2. Ask something one of your files answers. The answer should name the file.
3. Press the microphone button and ask a question by voice.
4. Press **Correct this** on an answer, approve the fix, and look for a `karen-snapshots` folder in Box.

### 9. Tighten the access policies

Once everything works, limit each connector to the paths Karen uses. Write them in the form the policy editor asks for:

| Connector | Paths |
| --- | --- |
| Box | `2.0/folders` and below, `2.0/files/<id>/content`, `upload/files/content` |
| Pinecone | `embed`, `indexes/karen/query`, `indexes/karen/vectors/upsert` |
| Deepgram | `v1/listen` |
| Your model provider | the one ending in `chat/completions` |

Run step 7 again afterwards. In Karen, open **Security** and press **Try a forbidden delete**: Fly should refuse
it with a 403.

## Who can open Karen

Only people signed in to Fly.io who belong to your Fly organization. Everyone else is sent to Fly's login page. That is
the default, and it is the only lock: Karen has no login of its own, so anyone who gets past it can read your files'
contents and change the rulebook.

- Don't set the Sprite's address to *public* while it holds private files.
- Check who is in your Fly organization, and remove anyone who shouldn't see them.
- Give every connector the name prefix `karen`, so your other Sprites can't use your Box or your keys.

## If something fails

| You see | Do this |
| --- | --- |
| `is not connected yet` | That address is still empty in `karen.toml`. |
| `403` | The connector's access policy doesn't include this Sprite, or its path limits are too tight. |
| `401` | The key or sign-in saved in the connector is wrong or has expired. Replace it in Fly's dashboard. |
| Box `404` | `folder_id` is wrong, or the Box account you signed in with can't open that folder. |
| Pinecone `query answered 404` or `400` | The index isn't called `karen`, or isn't 1024 dimensions. |
| The language model fails on every path | Check the model's name and that your provider account has credit. If its address has an unusual path, add `[routes]` and `llm_prefix = "the part before /chat/completions"` to the end of `karen.toml`. |
| `did not call the test tool` | That model can't call tools, which Karen needs. Choose another in `llm.model`. |
| Box upload fails after approving | Add `[routes]` and `box_upload_prefix = "2.0"` to the end of `karen.toml`. |
| The page doesn't open | Run `sprite-env services get karen`. To see the error itself, run `sprite-env services stop karen`, then `.venv/bin/python -m karen.main`. |

Changes to `karen.toml` apply straight away. After changing the code, run `sprite-env services restart karen`.

If `restart` isn't available on your Sprite, use `stop` and then `start`.

**Shortcut:** `scripts/setup_sprite.sh <model connector>` does steps 5 to 8 for you. You still set the Box folder and the
model in `karen.toml`, then run it again.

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

## Connections and Discord

Open **Connections** in Karen to see every account and whether it's connected. Each has a button that opens it in Fly,
which is the only place a key is ever typed. Box, Pinecone and Deepgram are put to use as soon as Fly has them. The
language model also needs its address and name in `karen.toml`.

**Discord.** You can ask Karen from a Discord channel too. **Connections → Discord** walks you through it: connect your
bot in Fly, paste the channel's link, then send the code Karen shows you. She answers only the person who sent it. Use a
private channel, because everyone in it can read her answers.

Karen looks for new messages only while the Sprite is awake. If she's quiet, open her page to wake her.

**Slack and Telegram** aren't built. With its default permissions, Fly's Slack bot can read only public channels. Telegram
puts the bot's key in the web address, where the Sprite could read it.

## Development

```bash
uv venv && uv pip install -e . --group dev
.venv/bin/python -m pytest
scripts/build_css.sh     # after changing classes in the page; app.css is committed
```

These tests cover the rulebook, linter, router and edit rules, which need no outside service. Everything else needs the
real services: `python -m karen.preflight` calls each one and prints `ok` or `FAIL`.

## Limits

- Reads text, Markdown, CSV, HTML, JSON, email, PDF, Word and audio files. Scans, photos and spreadsheets are listed
  under "Not read".
- The replay test uses a language model, so a correct fix can occasionally fail it. "Try again" repeats the checks.
- If the Sprite restarts during a sync or a correction, Karen says so and you start it again.

## Credits

The agent is [ZeroClaw](https://github.com/zeroclaw-labs/zeroclaw), used under its MIT or Apache 2.0 license. The ZeroClaw
name and logo are trademarks of ZeroClaw Labs, shown here only as credit. This project isn't affiliated with them.

Figtree, the page's typeface, is used under the SIL Open Font License (`src/karen/static/figtree-LICENSE.txt`).
