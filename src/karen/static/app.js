// Karen's page. Plain modules, no framework. All text from files or the model goes in as text, never as HTML.

const $ = (id) => document.getElementById(id);

function h(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === undefined || value === null || value === false) continue;
    if (key === "class") node.className = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value === true ? "" : value);
  }
  node.append(...children.flat().filter((c) => c !== null && c !== undefined && c !== false));
  return node;
}

async function api(path, { method = "GET", json, body, type } = {}) {
  const headers = { "x-karen": "1" };
  if (json) headers["content-type"] = "application/json";
  if (type) headers["content-type"] = type;
  let response;
  try {
    response = await fetch(path, { method, headers, body: json ? JSON.stringify(json) : body });
  } catch {
    throw new Error("I can't be reached right now. Check your connection and try again.");
  }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(typeof data.detail === "string" ? data.detail : `Something went wrong (${response.status}).`);
  }
  return data;
}

const sleep = (ms) => new Promise((done) => setTimeout(done, ms));
const plural = (n, one, many = one + "s") => `${n} ${n === 1 ? one : many}`;

/** Ask `path` until it stops being busy. Short drops in the connection are ridden out. */
async function follow(path, busy, onChange, alive = () => true) {
  let misses = 0;
  while (alive()) {
    try {
      const row = await api(path);
      misses = 0;
      onChange(row);
      if (!busy.includes(row.status)) return row;
    } catch (error) {
      if (++misses > 5) throw error;
    }
    await sleep(900);
  }
}

function notify(text) {
  $("notice").textContent = text || "";
  $("notice").classList.toggle("hidden", !text);
}

// --- Small Markdown: paragraphs, lists, bold, italic, code --------------------------------------

function inline(text) {
  const out = [];
  let last = 0;
  for (const m of text.matchAll(/\*\*(.+?)\*\*|`([^`]+)`|(?<![\w*])\*([^*\s][^*]*)\*(?![\w*])/g)) {
    out.push(text.slice(last, m.index));
    out.push(m[1] ? h("strong", { class: "font-semibold" }, m[1])
      : m[2] ? h("code", { class: "font-mono text-[.9em]" }, m[2]) : h("em", {}, m[3]));
    last = m.index + m[0].length;
  }
  out.push(text.slice(last));
  return out.filter((part) => part !== "");
}

function markdown(text) {
  const root = h("div", { class: "prose" });
  let list = null;
  let paragraph = null;
  for (const line of text.split("\n")) {
    const item = line.match(/^\s*(?:([-*•])|(\d+)[.)])\s+(.*)/);
    if (item) {
      const tag = item[1] ? "UL" : "OL";
      if (!list || list.tagName !== tag) root.append((list = h(tag.toLowerCase())));
      list.append(h("li", {}, inline(item[3])));
      paragraph = null;
    } else if (!line.trim()) {
      paragraph = null;
      // A blank line between list items keeps the same list.
    } else {
      const clean = line.replace(/^#+\s+/, "");
      if (paragraph) paragraph.append(" ", ...inline(clean));
      else root.append((paragraph = h("p", {}, inline(clean))));
      list = null;
    }
  }
  return root;
}

// --- Voice --------------------------------------------------------------------------------------

const MIC = "M12 15a3 3 0 0 0 3-3V6a3 3 0 0 0-6 0v6a3 3 0 0 0 3 3Zm6-3a6 6 0 0 1-12 0M12 18v3";
const STOP = "M8 8h8v8H8z";
const PLUS = "M12 5v14M5 12h14";
const BIN = "M5 7h14M10 7V5h4v2M7 7l1 12h8l1-12M10.500 11v5M13.500 11v5";

function icon(d, size = 22) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  for (const [k, v] of Object.entries({ viewBox: "0 0 24 24", width: size, height: size, fill: "none", stroke: "currentColor",
    "stroke-width": 1.8, "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true" })) svg.setAttribute(k, v);
  const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
  path.setAttribute("d", d);
  svg.append(path);
  return svg;
}

/** Turn a button into a microphone: press to record, press again to stop and transcribe. */
function microphone(button, label, onText, onError) {
  let recorder = null;
  const show = (on, busy = false) => {
    button.toggleAttribute("data-on", on);
    button.disabled = busy;
    button.setAttribute("aria-label", on ? "Stop recording" : busy ? "Writing down what you said" : label);
    button.title = button.getAttribute("aria-label");
    button.replaceChildren(icon(on ? STOP : MIC));
    button.classList.toggle("waiting", busy);
  };
  show(false);
  button.addEventListener("click", async () => {
    if (recorder) return recorder.stop();
    onError("");
    if (!state?.connectors.deepgram) return onError("Voice needs the Deepgram connector. Open Connections to add it.");
    if (!navigator.mediaDevices || !window.MediaRecorder) return onError("This browser can't record sound. You can type instead.");
    let stream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch {
      return onError("I can't hear you: the microphone is blocked. Allow it in your browser, or type instead.");
    }
    const type = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4"].find((t) => MediaRecorder.isTypeSupported(t));
    const parts = [];
    recorder = new MediaRecorder(stream, type ? { mimeType: type } : undefined);
    const limit = setTimeout(() => recorder?.stop(), 120000);
    recorder.ondataavailable = (e) => e.data.size && parts.push(e.data);
    recorder.onstop = async () => {
      clearTimeout(limit);
      stream.getTracks().forEach((t) => t.stop());
      const kind = (recorder.mimeType || type || "audio/webm").split(";")[0];
      recorder = null;
      show(false, true);
      try {
        const { text } = await api("/api/transcribe", { method: "POST", body: new Blob(parts, { type: kind }), type: kind });
        if (text) onText(text);
        else onError("I didn't catch any words. Please try again.");
      } catch (error) {
        onError(error.message);
      } finally {
        show(false);
      }
    };
    recorder.start();
    show(true);
  });
}

// --- Dialog -------------------------------------------------------------------------------------

function sheet(title, ...content) {
  $("sheet-title").textContent = title;
  $("sheet-body").replaceChildren(...content);
  if (!$("sheet").open) $("sheet").showModal();
  $("sheet-body").scrollTop = 0;
}

async function openPage(path, title) {
  sheet(title, h("p", { class: "waiting text-muted" }, "Opening"));
  try {
    const { text } = await api(`/api/rulebook/${path}`);
    const [, head = "", body = text] = text.match(/^---\n([\s\S]*?)\n---\n([\s\S]*)$/) || [];
    const file = head.match(/^source_name: (.*)$/m)?.[1];
    const box = head.match(/^source_box_id: '?(\d+)'?$/m)?.[1];
    sheet(title,
      file && h("p", { class: "mb-4 text-sm text-muted" }, "From ", box ? boxLink(box, file) : file),
      ...body.trim().split(/^## /m).filter((s) => s.trim()).map((part) => {
        const cut = part.indexOf("\n");
        const headed = body.includes(`## ${part.slice(0, cut)}\n`);
        return h("section", { class: "mb-6" },
          headed && h("h3", { class: "mb-2 font-semibold" }, part.slice(0, cut)),
          markdown(headed ? part.slice(cut) : part));
      }),
      h("details", { class: "text-sm" }, h("summary", { class: "cursor-pointer text-muted" }, "File on disk: ", h("span", { class: "font-mono" }, `rulebook/${path}`)),
        h("pre", { class: "mt-3 overflow-x-auto rounded-lg bg-panel p-3 font-mono text-xs whitespace-pre-wrap" }, text)));
  } catch (error) {
    sheet(title, h("p", { class: "text-bad" }, error.message));
  }
}

const boxLink = (id, name) => h("a", { href: `https://app.box.com/file/${encodeURIComponent(id)}`, target: "_blank", rel: "noopener",
  class: "underline decoration-line-strong underline-offset-4 hover:decoration-moss" }, name);

// --- Side panel ---------------------------------------------------------------------------------

let state = null;
let syncing = null; // {text, error}
let chats = [];
let allChats = false;

async function refresh() {
  [state, chats] = await Promise.all([api("/api/state"), api("/api/conversations")]);
  drawSide();
  if (!turns.length) drawThread();
  if (state.running && !syncing) watchSync(state.running.id);
}

function ago(seconds) {
  const minutes = Math.round((Date.now() / 1000 - seconds) / 60);
  if (minutes < 2) return "just now";
  if (minutes < 90) return `${minutes} minutes ago`;
  if (minutes < 60 * 36) return `${Math.round(minutes / 60)} hours ago`;
  return `${Math.round(minutes / 1440)} days ago`;
}

const day = (iso) => new Date(`${iso}T12:00:00`).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });

function group(title, ...children) {
  return h("section", { class: "mt-6 first:mt-1" }, h("h2", { class: "mb-1 text-sm font-semibold" }, title), ...children);
}

function missing() {
  const names = { box: "Box", pinecone: "Pinecone", llm: "a language model" };
  return Object.entries(names).filter(([key]) => !state.connectors[key]).map(([, name]) => name);
}

const busy = () => Boolean(syncing && !syncing.error);

function syncButton(kind, label = "Check Box") {
  return h("button", { class: kind, type: "button", disabled: busy() || missing().length > 0, onclick: startSync }, busy() ? "Working" : label);
}

function addButton(kind) {
  return h("button", { class: kind, type: "button", disabled: busy() || missing().length > 0, onclick: () => $("files").click() }, "Add files");
}

function syncStatus() {
  if (syncing?.error) return h("p", { class: "mt-2 rounded-lg bg-bad-soft px-3 py-2 text-sm text-bad", role: "alert" }, syncing.error);
  if (syncing) return h("p", { class: "waiting mt-2 text-sm text-muted" }, syncing.text);
  return null;
}

/** Put files from this device into the Box folder, then read them. */
async function addFiles(files) {
  files = [...files];
  if (!files.length) return;
  if (missing().length) return notify(`Connect ${missing().join(" and ")} first.`);
  if (busy()) return notify("I'm still working on your files. Try again in a moment.");
  notify("");
  const problems = [];
  for (const [i, file] of files.entries()) {
    syncing = { text: files.length > 1 ? `Adding ${i + 1} of ${files.length} to Box` : `Adding ${file.name} to Box` };
    redrawSync();
    try {
      await api(`/api/files?name=${encodeURIComponent(file.name)}`, { method: "POST", body: file, type: "application/octet-stream" });
    } catch (error) { problems.push(error.message); }
  }
  syncing = null;
  if (problems.length < files.length) await startSync();
  else redrawSync();
  if (problems.length) notify(problems.join(" "));
}

function chatRow(chat) {
  const row = h("div", { class: "flex items-center gap-1" });
  const show = () => row.replaceChildren(
    h("button", { class: `row min-w-0 flex-1 ${chat.id === conversation ? "bg-moss-soft font-medium" : ""}`, type: "button",
      "aria-current": chat.id === conversation ? "true" : null, onclick: () => { side(false); openChat(chat.id); } }, h("span", { class: "truncate" }, chat.title)),
    h("button", { class: "icon-button", type: "button", "aria-label": `Delete chat: ${chat.title}`, title: "Delete chat", onclick: ask }, icon(BIN, 18)));
  const ask = () => {
    const yes = h("button", { class: "quiet text-bad", type: "button", onclick: async () => {
      yes.disabled = true;
      try {
        await api(`/api/conversations/${chat.id}`, { method: "DELETE" });
        if (chat.id === conversation) startChat();
        await refresh();
      } catch (error) { side(false); notify(error.message); show(); }
    } }, "Delete");
    row.replaceChildren(h("span", { class: "flex-1 px-2 py-2 text-sm" }, "Delete this chat?"), yes, h("button", { class: "quiet", type: "button", onclick: show }, "Keep"));
    yes.focus();
  };
  show();
  return row;
}

function drawSide() {
  const files = state.pages.filter((p) => p.path.startsWith("positions/"));
  const recipes = state.pages.filter((p) => p.path.startsWith("recipes/"));
  const unread = state.docs.filter((d) => d.status !== "ok");
  const parts = [];
  parts.push(group("Your files",
    h("p", { class: "text-sm text-muted" }, missing().length ? `Not connected: ${missing().join(", ")}`
      : files.length ? `In your Box folder${state.last_sync ? `, checked ${ago(state.last_sync)}` : ""}` : "Nothing here yet"),
    h("div", { class: "mt-3 mb-2 flex gap-2" }, addButton("primary flex-1 py-2 text-sm"), syncButton("secondary flex-1 py-2 text-sm")), syncStatus(),
    files.map((p) => h("button", { class: "row justify-between", type: "button", onclick: () => openPage(p.path, p.title) },
      h("span", { class: "min-w-0 truncate" }, p.file || p.title), p.corrected && h("span", { class: "shrink-0 text-xs font-medium text-moss" }, "corrected"))),
    unread.map((d) => h("p", { class: "px-2 py-1.5 text-sm" }, d.name, h("span", { class: "block text-warn" }, `Not read: ${d.reason}`)))));
  if (state.deadlines.length) {
    parts.push(group("Coming up", state.deadlines.slice(0, 5).map((d) =>
      h("button", { class: "row items-start", type: "button", onclick: () => openPage(d.page, d.file || d.page) },
        h("span", { class: "min-w-0" }, h("span", { class: d.days <= 14 ? "font-medium text-warn" : "font-medium" }, day(d.date)),
          h("span", { class: "block text-muted" }, d.what))))));
  }
  if (chats.length) {
    parts.push(group("Chats", (allChats ? chats : chats.slice(0, 6)).map(chatRow),
      chats.length > 6 && h("button", { class: "quiet mt-1", type: "button", onclick: () => { allChats = !allChats; drawSide(); } }, allChats ? "Show fewer" : `Show all ${chats.length}`)));
  }
  parts.push(group("How I work", recipes.map((p) => h("button", { class: "row", type: "button", onclick: () => openPage(p.path, p.title) },
    h("span", { class: "truncate" }, p.title))),
    state.corrections > 0 && h("div", { class: "px-2 pt-2 text-sm text-muted" }, `I remember ${plural(state.corrections, "correction")} from you. `,
      h("button", { class: "underline decoration-line-strong underline-offset-4", type: "button", onclick: testAll }, "Test them again"))));
  $("side-body").replaceChildren(...parts);
}

async function startSync() {
  try {
    const { id } = await api("/api/sync", { method: "POST" });
    await watchSync(id);
  } catch (error) {
    syncing = { error: error.message };
    redrawSync();
  }
}

function redrawSync() {
  drawSide();
  if (!turns.length) drawThread();
}

async function watchSync(id) {
  syncing = { text: "Starting" };
  redrawSync();
  try {
    const job = await follow(`/api/jobs/${id}`, ["running"], (row) => {
      if (syncing.text !== row.stage) { syncing = { text: row.stage }; redrawSync(); }
    });
    syncing = job.status === "failed" ? { error: job.error } : null;
  } catch (error) {
    syncing = { error: error.message };
  }
  await refresh().catch((error) => notify(error.message));
}

async function testAll() {
  const body = h("div", {}, h("p", { class: "waiting text-muted" }, "Asking each corrected question again"));
  sheet("Testing your corrections", body);
  try {
    const { id } = await api("/api/regression", { method: "POST" });
    const job = await follow(`/api/jobs/${id}`, ["running"], () => {});
    if (job.status === "failed") throw new Error(job.error);
    body.replaceChildren(h("p", { class: "mb-4" }, `${job.result.passed} of ${job.result.total} passed.`), ...job.result.results.map(testResult));
  } catch (error) {
    body.replaceChildren(h("p", { class: "text-bad" }, error.message));
  }
}

const testResult = (r) => h("div", { class: "border-t border-line py-3" },
  h("p", { class: "flex items-start justify-between gap-4" }, h("span", { class: "font-medium" }, r.question),
    h("span", { class: `badge shrink-0 ${r.pass ? "good" : "bad"}` }, r.pass ? "Passed" : "Failed")),
  h("p", { class: "mt-1 text-sm text-muted" }, `Must agree with: ${r.expected_rule}`),
  h("p", { class: "mt-1 text-sm text-muted" }, r.reason));

// --- Conversation -------------------------------------------------------------------------------

let conversation = localStorage.getItem("karen-conversation") || newConversation();
let turns = [];
const nodes = new Map();     // turn id -> element
const proposals = new Map(); // proposal id -> {row, owner}

function newConversation() {
  const id = Array.from(crypto.getRandomValues(new Uint8Array(12)), (b) => b.toString(16).padStart(2, "0")).join("");
  localStorage.setItem("karen-conversation", id);
  return id;
}

function showChat(id) {
  conversation = id;
  localStorage.setItem("karen-conversation", id);
  turns = [];
  nodes.clear();
  proposals.clear();
  notify("");
  drawThread();
}

const startChat = () => showChat(newConversation());

async function openChat(id) {
  showChat(id);
  drawSide();
  try {
    const rows = await api(`/api/conversations/${id}`);
    if (id !== conversation) return;
    for (const row of rows) {
      if (nodes.has(row.id)) continue; // sent while this was loading
      addTurn(row);
      if (row.status === "running") watchTurn(row.id);
      else if (row.proposal) watchProposal(row.proposal, row.id);
    }
    toBottom();
  } catch (error) { if (id === conversation) notify(error.message); }
}

function atBottom() {
  const s = $("scroll");
  return s.scrollHeight - s.scrollTop - s.clientHeight < 120;
}

function toBottom() {
  $("scroll").scrollTo({ top: $("scroll").scrollHeight });
}

function drawThread() {
  if (turns.length) return;
  $("thread").replaceChildren(welcome());
}

function welcome() {
  const box = h("div", { class: "pt-[9vh]" });
  const title = (text) => h("h1", { class: "text-3xl font-semibold tracking-tight text-balance sm:text-4xl" }, text);
  const lead = (text) => h("p", { class: "mt-3 max-w-xl text-lg text-muted text-pretty" }, text);
  if (!state) return box;
  const known = state.pages.filter((p) => p.path.startsWith("positions/"));
  if (missing().length) {
    box.append(title("Almost ready"), lead(`I still need to be connected to ${missing().join(" and ")}.`),
      h("button", { class: "primary mt-7", type: "button", onclick: openConnections }, "Open connections"));
  } else if (!known.length) {
    box.append(title("Hand me your files"),
      lead("Add contracts, receipts, notes or voice memos. I'll keep them in your Box folder, write down the rules and dates that matter, and answer from them."),
      h("div", { class: "mt-7 flex flex-wrap gap-2" }, addButton("primary"), syncButton("secondary", "Read what's in Box")), syncStatus() || "",
      h("p", { class: "mt-4 text-sm text-muted" }, "PDF, Word, text, CSV and audio, up to 40 MB each."));
  } else {
    const due = state.deadlines[0];
    const ideas = known.slice(0, 3).map((p) => `What are the key points in ${p.file || p.title}?`);
    if (due) ideas.unshift("What dates do I need to act on?");
    box.append(title("What do you need?"), lead(`I've read ${plural(known.length, "file")}. Ask by typing or by voice, and I'll show you which file each answer came from.`), syncStatus() || "");
    if (due) {
      box.append(h("button", { class: "mt-7 block w-full rounded-2xl bg-moss-soft px-5 py-4 text-left", type: "button", onclick: () => openPage(due.page, due.file || due.page) },
        h("span", { class: "block text-sm font-medium text-moss" }, due.days === 0 ? "Due today" : `Next date, in ${plural(due.days, "day")}`),
        h("span", { class: "mt-1 block text-lg font-semibold text-balance" }, due.what),
        h("span", { class: "mt-1 block text-sm text-muted" }, `${day(due.date)}${due.file ? `, from ${due.file}` : ""}`)));
    }
    box.append(h("div", { class: "mt-4 grid gap-2 sm:grid-cols-2" }, ideas.slice(0, 4).map((q) =>
      h("button", { class: "idea", type: "button", onclick: () => send(q) }, q))));
  }
  return box;
}

async function send(question) {
  question = question.trim();
  if (!question) return;
  notify("");
  let id;
  try {
    ({ id } = await api("/api/chat", { method: "POST", json: { conversation, question } }));
  } catch (error) {
    $("question").value = question;
    return notify(error.message);
  }
  $("question").value = "";
  grow($("question"));
  addTurn({ id, question, status: "running", steps: [] });
  toBottom();
  watchTurn(id);
  api("/api/conversations").then((list) => { chats = list; drawSide(); }).catch(() => {});
}

function addTurn(row) {
  if (!turns.length) $("thread").replaceChildren();
  turns.push(row);
  const node = h("article", {});
  nodes.set(row.id, node);
  $("thread").append(node);
  drawTurn(row);
}

async function watchTurn(id) {
  const mine = conversation;
  try {
    const row = await follow(`/api/turns/${id}`, ["running"], (r) => { const stick = atBottom(); drawTurn(r); if (stick) toBottom(); }, () => mine === conversation);
    if (!row) return;
    if (row.proposal) watchProposal(row.proposal, row.id);
    if (row.steps.some((s) => s.label === "Checking Box")) refresh();
  } catch (error) {
    if (mine === conversation) notify(error.message);
  }
}

function drawTurn(row) {
  const index = turns.findIndex((t) => t.id === row.id);
  if (index < 0) return;
  turns[index] = row;
  const node = nodes.get(row.id);
  const question = h("div", { class: "ml-auto w-fit max-w-[85%] rounded-2xl rounded-br-md bg-panel px-4 py-2.5 whitespace-pre-wrap" }, row.question);
  const reply = h("div", { class: "mt-5" });
  if (row.status === "running") {
    reply.append(h("p", { class: "waiting text-muted" }, row.steps.at(-1)?.label || "Reading your question"));
  } else if (row.status === "failed") {
    reply.append(h("p", { class: "text-bad" }, row.error), h("button", { class: "secondary mt-3 text-sm", type: "button", onclick: () => send(row.question) }, "Ask again"));
  } else {
    reply.append(h("div", { class: "text-[1.0625rem] leading-relaxed" }, markdown(row.answer)), sources(row), row.checkpoint ? checkpoint(row) : "",
      h("div", { class: "correct mt-3" }, h("button", { class: "quiet -ml-2.5", type: "button", onclick: () => openCorrection(row) }, "Correct this")),
      h("div", { class: "proposal" }));
  }
  node.replaceChildren(question, reply);
}

function sources(row) {
  const wrap = h("div", { class: "mt-4 text-sm text-muted" });
  if (row.unchecked) wrap.append(h("p", { class: "text-warn" }, "I couldn't tie this answer to a file. Check it before you rely on it."));
  if (row.citations.length) {
    const links = row.citations.flatMap((c, i) => [i ? ", " : "", c.box_id ? boxLink(c.box_id, c.file)
      : h("button", { class: "underline decoration-line-strong underline-offset-4", type: "button", onclick: () => openPage(c.source, c.file) }, c.file)]);
    wrap.append(h("p", {}, "From ", ...links));
  }
  if (row.used.length || row.searched.length) {
    wrap.append(h("details", { class: "mt-1" }, h("summary", { class: "w-fit cursor-pointer" }, "What I looked at"),
      h("ul", { class: "mt-1.5 ml-4 list-disc space-y-1" }, row.used.map((f) => h("li", {},
        h("button", { class: "text-left underline decoration-line-strong underline-offset-4", type: "button", onclick: () => openPage(f.path, f.title) }, f.title))),
        row.searched.map((f) => h("li", {}, `${f} (full text search)`)))));
  }
  return wrap;
}

function checkpoint(row) {
  const c = row.checkpoint;
  return h("section", { class: "mt-5 rounded-2xl bg-warn-soft px-5 py-4" },
    h("p", { class: "font-semibold" }, c.question), h("p", { class: "mt-1 text-sm" }, c.reason),
    c.options.length > 0 && h("div", { class: "mt-3 flex flex-wrap gap-2" }, c.options.map((o) =>
      h("button", { class: "secondary py-2 text-left text-sm", type: "button", onclick: () => send(o) }, o))));
}

// --- Corrections --------------------------------------------------------------------------------

function openCorrection(row) {
  const place = nodes.get(row.id).querySelector(".correct");
  const close = () => place.replaceChildren(h("button", { class: "quiet -ml-2.5", type: "button", onclick: () => openCorrection(row) }, "Correct this"));
  const problem = h("p", { class: "mt-2 hidden text-sm text-bad", role: "alert" });
  const fail = (text) => { problem.textContent = text; problem.classList.toggle("hidden", !text); };
  const field = h("textarea", { class: "field", rows: 3, maxlength: 4000, id: `fix-${row.id}`, placeholder: "For example: no, we always ask for 50% upfront" });
  const mic = h("button", { class: "mic", type: "button" });
  const go = h("button", { class: "primary", type: "submit" }, "Fix it for good");
  microphone(mic, "Correct by voice", (text) => { field.value = `${field.value} ${text}`.trim(); field.focus(); }, fail);
  place.replaceChildren(h("form", { class: "rounded-2xl border border-line-strong p-4", onsubmit: async (e) => {
    e.preventDefault();
    if (field.value.trim().length < 2) return fail("Tell me what the right answer is.");
    go.disabled = true;
    try {
      const { id } = await api(`/api/turns/${row.id}/correct`, { method: "POST", json: { correction: field.value.trim() } });
      close();
      watchProposal(id, row.id);
    } catch (error) { go.disabled = false; fail(error.message); }
  } },
  h("label", { class: "mb-2 block font-medium", for: `fix-${row.id}` }, "What's the right answer?"), field, problem,
  h("div", { class: "mt-3 flex items-center gap-2" }, go, mic, h("button", { class: "quiet ml-auto", type: "button", onclick: close }, "Cancel"))));
  field.focus();
}

async function watchProposal(id, owner) {
  // One made in chat belongs to the reply that announced it, not to the answer it corrects.
  const before = proposals.get(id);
  if (before && before.owner !== owner) nodes.get(before.owner)?.querySelector(".proposal")?.replaceChildren();
  const entry = { owner };
  proposals.set(id, entry);
  const mine = conversation;
  const live = () => mine === conversation && proposals.get(id) === entry;
  try {
    const row = await follow(`/api/proposals/${id}`, ["working"], (r) => { if (live()) { const stick = atBottom(); drawProposal(r, owner); if (stick) toBottom(); } }, live);
    if (row?.status === "approved" && row.backup?.status === "working") {
      await sleep(1200);
      if (live()) watchProposal(id, owner);
    }
  } catch (error) {
    if (live()) notify(error.message);
  }
}

function drawProposal(p, owner) {
  const place = nodes.get(owner)?.querySelector(".proposal");
  if (!place) return;
  const act = (action) => async (e) => {
    const buttons = place.querySelectorAll("button");
    buttons.forEach((b) => { b.disabled = true; });
    try {
      await api(`/api/proposals/${p.id}/${action}`, { method: "POST" });
      if (action === "approve") refresh();
    } catch (error) { notify(error.message); }
    buttons.forEach((b) => { b.disabled = false; });
    watchProposal(p.id, owner);
  };
  const card = h("section", { class: "mt-4 rounded-2xl border border-line-strong bg-card p-5" });
  const said = h("p", { class: "text-sm text-muted" }, `You said: “${p.correction}”`);
  if (p.status === "dismissed") {
    return place.replaceChildren(h("p", { class: "mt-3 text-sm text-muted" }, "Change discarded. My rulebook stays as it was."));
  }
  if (p.status === "working") {
    card.append(h("h3", { class: "font-semibold" }, "Working out the fix"), said, h("p", { class: "waiting mt-3 text-sm" }, p.stage));
  } else if (p.status === "failed") {
    card.append(h("h3", { class: "font-semibold" }, "I couldn't work out a fix"), said, h("p", { class: "mt-3 text-sm text-bad" }, p.error),
      h("div", { class: "mt-4 flex gap-2" }, h("button", { class: "secondary", type: "button", onclick: act("recheck") }, "Try again"),
        h("button", { class: "quiet", type: "button", onclick: act("dismiss") }, "Discard")));
  } else {
    const d = p.diagnosis;
    const heading = { ready: "Here's the fix", blocked: "This fix didn't pass its checks", approved: "Remembered" }[p.status];
    card.append(h("h3", { class: "text-lg font-semibold" }, heading), said,
      h("p", { class: "mt-3" }, h("span", { class: "font-medium" }, d.root_cause === "rule" ? "Missing or wrong rule. " : "Reasoning mistake. "), d.explanation));
    if (d.supersedes.length) card.append(h("p", { class: "mt-2 rounded-lg bg-warn-soft px-3 py-2 text-sm" }, `This replaces something you told me before: ${d.supersedes.map((s) => s.expected_rule).join(" ")}`));
    const diff = h("div", { class: "mt-4 space-y-3" }, p.diff.filter((f) => !f.generated).map(diffTable));
    card.append(p.status === "approved" ? h("details", { class: "mt-3 text-sm" }, h("summary", { class: "cursor-pointer text-muted" }, "Show the change"), diff) : diff, checks(p));
    if (p.status === "ready") {
      card.append(h("div", { class: "mt-5 flex flex-wrap items-center gap-2" }, h("button", { class: "primary", type: "button", onclick: act("approve") }, "Approve"),
        h("button", { class: "quiet", type: "button", onclick: act("dismiss") }, "Discard")));
    } else if (p.status === "blocked") {
      card.append(h("div", { class: "mt-5 flex flex-wrap items-center gap-2" }, h("button", { class: "secondary", type: "button", onclick: act("recheck") }, "Try again"),
        h("button", { class: "quiet", type: "button", onclick: act("dismiss") }, "Discard")));
    } else {
      card.append(backup(p, act));
    }
  }
  place.replaceChildren(card);
}

function backup(p, act) {
  const b = p.backup || {};
  if (b.status === "done") return h("p", { class: "mt-4 text-sm text-muted" }, "Backed up to Box: ", boxLink(b.file_id, `${b.folder}/${b.name}`));
  if (b.status === "failed") {
    return h("div", { class: "mt-4 text-sm" }, h("p", { class: "text-warn" }, `The rule is saved here, but the Box backup didn't work. ${b.error}`),
      h("button", { class: "secondary mt-2 py-2", type: "button", onclick: act("backup") }, "Back up again"));
  }
  return h("p", { class: "waiting mt-4 text-sm text-muted" }, "Backing up to Box");
}

function checks(p) {
  const blind = p.replay?.blind;
  const past = p.replay?.past || [];
  const pastGood = past.filter((r) => r.pass).length;
  const badge = (ok, text) => h("span", { class: `badge ${ok ? "good" : "bad"}` }, text);
  return h("details", { class: "mt-4" },
    h("summary", { class: "flex cursor-pointer list-none flex-wrap items-center gap-2" },
      badge(p.lint.ok, p.lint.ok ? "Lint passed" : "Lint failed"),
      blind && badge(blind.pass, blind.pass ? "Blind replay passed" : "Blind replay failed"),
      past.length > 0 && badge(pastGood === past.length, `${pastGood} of ${past.length} past corrections passed`),
      h("span", { class: "text-sm text-muted underline decoration-line-strong underline-offset-4" }, "Details")),
    h("div", { class: "mt-3" },
      h("ul", { class: "mb-3 space-y-1 text-sm" }, p.lint.checks.map((c) => h("li", {}, `${c.name}: `, h("span", { class: c.ok ? "text-moss" : "text-bad" }, c.ok ? "yes" : c.issues.join("; "))))),
      blind && h("div", { class: "border-t border-line py-3 text-sm" }, h("p", { class: "font-medium" }, "Your question, asked again without saying what changed"),
        h("div", { class: "mt-2 rounded-lg bg-panel px-3 py-2" }, markdown(blind.answer || "No answer")), h("p", { class: "mt-2 text-muted" }, blind.reason)),
      past.map(testResult)));
}

function diffTable(file) {
  const cell = (side, pair, changed) => h("div", { class: `${side} ${changed && pair ? (side === "left" ? "gone" : "added") : ""}` },
    h("span", { class: "num" }, pair ? String(pair[0]) : ""), h("span", { class: "min-w-0 flex-1" }, pair ? pair[1] : ""));
  return h("div", { class: "overflow-hidden rounded-xl border border-line" },
    h("p", { class: "border-b border-line bg-panel px-3 py-2 font-mono text-xs" }, file.path, file.new && h("span", { class: "text-moss" }, " (new page)")),
    h("div", { class: "overflow-x-auto" }, h("div", { class: "diff" },
      h("div", { class: "left text-muted" }, "Before"), h("div", { class: "text-muted" }, "After"),
      file.rows.flatMap((r) => r.kind === "gap" ? [h("div", { class: "left text-muted" }, "…"), h("div", { class: "text-muted" }, "…")]
        : [cell("left", r.left, r.kind === "change"), cell("right", r.right, r.kind === "change")]))));
}

// --- Connections --------------------------------------------------------------------------------

const SERVICES = [["box", "Box", "Your files and backups"], ["llm", "AI model", "Writes the answers"], ["pinecone", "Pinecone", "Searches inside your files"],
  ["deepgram", "Deepgram", "Turns your voice into text"]];
const linkTo = (href, text, kind = "secondary py-2 text-sm") => h("a", { class: `${kind} shrink-0`, href, target: "_blank", rel: "noopener" }, text);

async function openConnections() {
  const body = h("div", {}, h("p", { class: "waiting text-muted" }, "Asking Fly what's connected"));
  sheet("Connections", h("p", { class: "mb-5 text-muted text-pretty" }, "You connect each account in Fly, which keeps the key. I only get to use it."), body);
  const load = async () => {
    try {
      const c = await api("/api/connections");
      refresh().catch(() => {});
      body.replaceChildren(
        h("ul", { class: "divide-y divide-line rounded-xl border border-line" }, SERVICES.map(([key, name, job]) => serviceRow(name, key === "llm" && c.model ? `${job} (${c.model})` : job, c.services[key])),
          discordRow(c)),
        h("div", { class: "mt-4 flex flex-wrap items-center gap-3" }, h("button", { class: "quiet -ml-2.5", type: "button", onclick: load }, "Check again"),
          !c.model && h("p", { class: "text-sm text-warn" }, "No AI model is chosen yet. Set its address and name in karen.toml.")));
    } catch (error) {
      body.replaceChildren(h("p", { class: "text-bad" }, error.message), h("button", { class: "secondary mt-3", type: "button", onclick: load }, "Try again"));
    }
  };
  await load();
}

function serviceRow(name, job, s) {
  const on = s.fly === "connected";
  const note = s.fly === "restricted" ? "Connected, but closed to this Sprite. Add its name under Name prefix in Fly."
    : s.open ? "Open to all your Sprites. In Fly, limit it to this one with a Name prefix." : null;
  return h("li", { class: "flex items-center justify-between gap-4 px-4 py-3" },
    h("div", { class: "min-w-0" }, h("p", { class: "flex flex-wrap items-center gap-2 font-medium" }, name, on && h("span", { class: "text-sm font-medium text-moss" }, "Connected")),
      h("p", { class: "text-sm text-muted" }, job), note && h("p", { class: "mt-1 text-sm text-warn" }, note)),
    s.url && linkTo(s.url, on || s.fly === "restricted" ? "Manage" : "Connect"));
}

function discordRow(c) {
  const d = c.discord;
  return h("li", { class: "flex items-center justify-between gap-4 px-4 py-3" },
    h("div", { class: "min-w-0" }, h("p", { class: "flex flex-wrap items-center gap-2 font-medium" }, "Discord", d.person && h("span", { class: "text-sm font-medium text-moss" }, "Connected")),
      h("p", { class: "text-sm text-muted" }, d.person ? `Ask me in #${d.channel}` : "Ask me from a Discord channel"), d.error && h("p", { class: "mt-1 text-sm text-warn" }, d.error)),
    h("button", { class: "secondary shrink-0 py-2 text-sm", type: "button", onclick: openDiscord }, d.person ? "Manage" : "Connect"));
}

async function openDiscord() {
  const body = h("div", {}, h("p", { class: "waiting text-muted" }, "Asking Fly what's connected"));
  sheet("Discord", body, h("button", { class: "quiet mt-6 -ml-2.5", type: "button", onclick: openConnections }, "Back to connections"));
  const open = () => body.isConnected && $("sheet").open;
  const fail = (error) => body.replaceChildren(h("p", { class: "text-bad" }, error.message), h("button", { class: "secondary mt-3", type: "button", onclick: load }, "Try again"));
  const ask = async () => { const c = await api("/api/connections"); return { ...c.services.discord, ...c.discord }; };
  const draw = (c) => body.replaceChildren(...discordSteps(c, load, fail));
  const load = async () => {
    try {
      let c = await ask();
      draw(c);
      while (c.code && open()) { // waiting for the code to arrive in Discord
        await sleep(3000);
        const next = await ask();
        if (open() && (next.code !== c.code || next.error !== c.error)) draw(next);
        c = next;
      }
    } catch (error) { if (open()) fail(error); }
  };
  await load();
}

function discordSteps(c, load, fail) {
  const out = (href, text) => h("a", { class: "font-medium text-moss underline underline-offset-4", href, target: "_blank", rel: "noopener" }, text);
  const change = (method, json) => async (e) => {
    e.target.disabled = true;
    try { await api("/api/connections/discord", { method, json }); await load(); } catch (error) { fail(error); }
  };
  const warn = c.error && h("p", { class: "mb-4 rounded-lg bg-warn-soft px-3 py-2 text-sm text-warn" }, c.error);
  const off = h("button", { class: "secondary mt-5", type: "button", onclick: change("DELETE") }, "Disconnect this channel");
  if (c.fly === "unavailable") return [h("p", {}, "Fly doesn't offer a Discord connector for this Sprite.")];
  if (c.fly !== "connected") {
    return [h("h3", { class: "mb-3 font-semibold" }, "Step 1 of 3: connect your bot"),
      c.fly === "restricted" ? h("p", {}, "Your Discord connector doesn't allow this Sprite yet. Open it in Fly and add this Sprite's name under Name prefix.")
        : h("ol", { class: "list-decimal space-y-2 pl-5" },
          h("li", {}, "In the ", out("https://discord.com/developers/applications", "Discord Developer Portal"), ", create an application, then open Bot."),
          h("li", {}, "Turn on Message Content Intent and save. Press Reset Token and copy the token."),
          h("li", {}, "Under OAuth2, make an invite link with the bot scope and these permissions: View Channels, Send Messages, Read Message History. Open it to add the bot to your server."),
          h("li", {}, "Paste the token into Fly, never here. Give the connector this Sprite's name as its Name prefix.")),
      h("div", { class: "mt-5 flex flex-wrap items-center gap-2" }, c.url && h("a", { class: "primary", href: c.url, target: "_blank", rel: "noopener" }, "Open Fly"),
        h("button", { class: "secondary", type: "button", onclick: load }, "I've done that"))];
  }
  if (!c.channel) {
    const field = h("input", { class: "field", id: "discord-link", type: "url", inputmode: "url", autocomplete: "off", placeholder: "https://discord.com/channels/…" });
    const problem = h("p", { class: "mt-2 hidden text-sm text-bad", role: "alert" });
    const go = h("button", { class: "primary mt-4", type: "submit" }, "Use this channel");
    return [h("h3", { class: "mb-3 font-semibold" }, "Step 2 of 3: choose a channel"),
      h("p", { class: "mb-4 text-pretty" }, "Use a private channel that only you and the bot can see. Everyone in the channel can read my answers."),
      h("form", { onsubmit: async (e) => {
        e.preventDefault();
        go.disabled = true;
        problem.classList.add("hidden");
        try { await api("/api/connections/discord", { method: "POST", json: { link: field.value.trim() } }); await load(); }
        catch (error) { go.disabled = false; problem.textContent = error.message; problem.classList.remove("hidden"); }
      } }, h("label", { class: "mb-2 block font-medium", for: "discord-link" }, "Channel link"), field,
      h("p", { class: "mt-2 text-sm text-muted" }, "In Discord, press and hold the channel (or right-click it) and choose Copy Link."), problem, go)];
  }
  if (!c.person) {
    return [warn, h("h3", { class: "mb-3 font-semibold" }, "Step 3 of 3: show me it's you"),
      h("p", {}, `Send this code in #${c.channel}. I'll answer only the person who sends it.`),
      h("p", { class: "mt-4 w-fit rounded-xl bg-moss-soft px-5 py-3 font-mono text-2xl font-semibold tracking-wider select-all" }, c.code),
      h("p", { class: "waiting mt-4 text-sm text-muted" }, "Waiting for your message"), off].filter(Boolean);
  }
  return [warn, h("p", { class: "badge good" }, "Connected"),
    h("p", { class: "mt-4" }, `Ask me in #${c.channel}. I answer only ${c.person}, and only while my Sprite is awake. If I'm quiet there, open this page to wake me.`), off].filter(Boolean);
}

// --- Security -----------------------------------------------------------------------------------

async function openSecurity() {
  const scan = h("div", {}, h("p", { class: "waiting text-muted" }, "Searching this computer for keys"));
  const result = h("div", { class: "mt-4" });
  const button = h("button", { class: "primary", type: "button", onclick: async () => {
    button.disabled = true;
    result.replaceChildren(h("p", { class: "waiting text-muted" }, "Asking Box to delete a file"));
    try { result.replaceChildren(probeResult(await api("/api/security/probe", { method: "POST" }))); }
    catch (error) { result.replaceChildren(h("p", { class: "text-bad" }, error.message)); }
    button.disabled = false;
  } }, "Try a forbidden delete");
  sheet("Security", h("p", { class: "mb-5 text-muted text-pretty" }, "The keys to your Box and other accounts are held by Fly, not by me. I can only ask Fly to do things for me, and it refuses what I'm not allowed to do. You can check both here."),
    h("h3", { class: "mb-2 font-semibold" }, "Is a key stored on my computer?"), scan,
    h("h3", { class: "mt-7 mb-1 font-semibold" }, "Can I delete your files?"),
    h("p", { class: "mb-4 text-sm text-muted" }, "This sends a real delete request through the Box connector. It names a file that cannot exist, so nothing is at risk."), button, result);
  try {
    const s = await api("/api/security");
    scan.replaceChildren(h("ul", { class: "divide-y divide-line rounded-xl border border-line" }, s.providers.map((p) =>
      h("li", { class: "flex items-start justify-between gap-4 px-4 py-2.5" }, h("span", {}, p.name, p.found.length > 0 && h("span", { class: "block font-mono text-xs text-bad" }, p.found.join(", "))),
        h("span", { class: `badge ${p.clean ? "good" : "bad"}` }, p.clean ? "No key here" : "Key found")))),
    h("p", { class: "mt-2 text-sm text-muted" }, `Checked just now: ${s.checked.variables} variable names across ${plural(s.checked.processes, "process", "processes")}, and ${plural(s.checked.files, "file")} in my folder. Files are checked for Pinecone keys and the common language model key formats. Box, Deepgram and some model keys have no fixed format, so those are checked by variable name.`),
    s.other.length > 0 && h("p", { class: "mt-2 text-sm text-warn" }, `Other names that look like credentials: ${s.other.join(", ")}`));
  } catch (error) { scan.replaceChildren(h("p", { class: "text-bad" }, error.message)); }
}

function probeResult(r) {
  const title = { blocked: "Blocked by the gateway", not_blocked: "Not blocked. Tighten the Box connector's access policy.", unreachable: "The gateway could not be reached" }[r.verdict];
  const status = (c) => (c.status === null ? c.reason : `${c.status} ${c.reason}`);
  return h("div", {}, h("p", { class: `badge ${r.verdict === "blocked" ? "good" : "bad"}` }, title),
    h("pre", { class: "mt-3 overflow-x-auto rounded-xl bg-panel p-4 font-mono text-xs leading-relaxed whitespace-pre-wrap" },
      `${r.allowed.request}\n→ ${status(r.allowed)}\n\n${r.blocked.request}\n→ ${status(r.blocked)}\n${r.blocked.body}`));
}

// --- Start --------------------------------------------------------------------------------------

function grow(field) {
  field.style.height = "auto";
  field.style.height = `${field.scrollHeight}px`;
}

function side(open) {
  $("side").toggleAttribute("data-open", open);
  $("shade").classList.toggle("hidden", !open);
}

$("composer").addEventListener("submit", (e) => { e.preventDefault(); send($("question").value); });
$("question").addEventListener("input", (e) => grow(e.target));
$("question").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send($("question").value); }
});
$("open-side").addEventListener("click", () => side(true));
$("shade").addEventListener("click", () => side(false));
$("open-security").addEventListener("click", openSecurity);
$("open-connections").addEventListener("click", openConnections);
$("sheet-close").addEventListener("click", () => $("sheet").close());
$("sheet").addEventListener("click", (e) => { if (e.target === $("sheet")) $("sheet").close(); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape") side(false); });
$("new").addEventListener("click", () => { startChat(); drawSide(); $("question").focus(); });
$("close-side").addEventListener("click", () => side(false));
microphone($("mic"), "Ask by voice", send, notify);

$("add").append(icon(PLUS));
$("add").addEventListener("click", () => $("files").click());
$("files").addEventListener("change", (e) => { const picked = [...e.target.files]; e.target.value = ""; side(false); addFiles(picked); });
for (const type of ["dragover", "dragleave", "drop"]) {
  document.addEventListener(type, (e) => {
    if (!e.dataTransfer?.types.includes("Files")) return;
    e.preventDefault();
    document.body.classList.toggle("dropping", type === "dragover");
    if (type === "drop") addFiles(e.dataTransfer.files);
  });
}

function theme(dark) {
  if (dark) document.documentElement.setAttribute("data-theme", "dark");
  else document.documentElement.removeAttribute("data-theme");
  $("theme").textContent = dark ? "Light mode" : "Dark mode";
}
$("theme").addEventListener("click", () => {
  const dark = !document.documentElement.hasAttribute("data-theme");
  localStorage.setItem("karen-theme", dark ? "dark" : "light");
  theme(dark);
});
theme(localStorage.getItem("karen-theme") === "dark");

try {
  await refresh();
  await openChat(conversation);
} catch (error) {
  notify(error.message);
}
