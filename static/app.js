(() => {
const $ = s => document.querySelector(s);
const el = (tag, text, cls) => { const e = document.createElement(tag); if (text !== undefined) e.textContent = text; if (cls) e.className = cls; return e; };
const EXAMPLES = ['I want gyms in Koramangala Bangalore', 'Find cafes in Indiranagar', 'Best pharmacies near me', 'Hospitals in Hyderabad'];
const newId = () => (crypto.randomUUID ? crypto.randomUUID().replace(/-/g, '') : String(Date.now()) + Math.random().toString(16).slice(2));
// Every API call goes through auth.js, which adds the signed-in account's token. The API may live on another site (config.js).
// The server files chats under the account, so a signed-in person only ever sees their own history.
const api = (path, options) => Auth.fetch(path, options);
let threadId = newId(), waiting = false, busy = false, typingEl = null, locked = false, locating = null;  // locating: the open "asking your device" card
let lastReply = null;  // this turn's reply on screen: the box of a `view` event goes under it
// Live events are revealed one at a time so a person can follow them; reopening a saved chat skips the pacing.
const REDUCED = window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches;
const PAUSE = { thought: 900, tool_call: 1100, tool_result: 1100, sub: 950, interrupt: 300, browser: 300, message: 300, view: 300, error: 300, done: 0 };
// "Near me": the coordinator asks the browser for the position. Chrome's own timeout starts only after the person taps Allow, so the page keeps its own clock.
const LOCATE_BUTTON_MS = 10000, LOCATE_WAIT_MS = 12000;
const sleep = ms => new Promise(r => setTimeout(r, ms));
let live = false, queue = [], draining = null;

// History: each chat keeps its messages and the server's events, so opening it replays the same screen.
// The server stores them as files in its data folder; `chats` holds only the summaries for the sidebar.
const MAX_LOG = 300;
let chats = [], current = null;
// Several chats can be at work at once (a new one can be started while another is still answering), so everything that belongs
// to a reply is tied to its own chat, never to whatever is on the screen when it arrives.
const working = new Map();  // chat id -> the chat, from the moment something is sent until its reply has ended
const saves = new Map();  // chat id -> its last save on the way, so that saves arrive in order
let signIns = 0, shown = 0;  // these go up when the signed-in account changes, and when the screen is given to another chat
async function loadChats() { try { const r = await api('/api/chats'); const list = r.ok ? await r.json() : []; chats = Array.isArray(list) ? list : []; } catch (e) { chats = []; } renderHistory(); }
// Saves one chat, on the screen or not. Nothing is saved of a deleted chat, or under another account than the one it was made in.
function save(chat) {
  if (!chat) return Promise.resolve();
  const who = signIns;
  const next = (saves.get(chat.id) || Promise.resolve()).then(() => {
    if (who !== signIns || chat.gone) return;
    return api('/api/chats/' + chat.id, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ title: chat.title, updated: chat.updated, log: chat.log }) });
  }).catch(() => { /* offline: the chat stays on screen but is not saved */ });
  saves.set(chat.id, next);
  return next;
}
function ago(t) { const m = Math.round((Date.now() - t) / 60000); return m < 1 ? 'just now' : m < 60 ? m + ' min ago' : m < 1440 ? Math.round(m / 60) + ' h ago' : new Date(t).toLocaleDateString(); }
function add(chat, entry) {
  chat.log.push(entry); if (chat.log.length > MAX_LOG) chat.log.splice(0, chat.log.length - MAX_LOG);
  chat.updated = Date.now();
  const summary = chats.find(c => c.id === chat.id); if (summary) summary.updated = chat.updated;
}
// What the person types goes to the chat on the screen, which is started here when there is none yet.
function record(entry, title) {
  if (!current) { current = { id: threadId, title: short(title || 'New chat', 48), updated: Date.now(), log: [] }; chats.unshift({ id: current.id, title: current.title, updated: current.updated }); }
  add(current, entry);
  syncSession();
}
function bucket(t) {
  const day = 86400000, start = new Date().setHours(0, 0, 0, 0);
  return t >= start ? 'Today' : t >= start - day ? 'Yesterday' : t >= start - 6 * day ? 'Previous 7 days' : 'Older';
}
function renderHistory() {
  const box = $('#hist'); box.replaceChildren();
  const q = $('#hist-search').value.trim().toLowerCase();
  const list = chats.filter(c => c.title.toLowerCase().includes(q)).sort((a, b) => b.updated - a.updated);
  if (!list.length) { box.append(el('p', chats.length ? 'No chats match your search.' : 'Your chats will be saved here.', 'hist-empty')); return; }
  let group = '';
  list.forEach(c => { const g = bucket(c.updated); if (g !== group) { group = g; box.append(el('div', g, 'gh')); } box.append(historyRow(c)); });
}
function historyRow(c) {
  const row = el('div', undefined, 'hrow' + (c.id === threadId ? ' on' : '')), open = el('button', undefined, 'open'); open.type = 'button';
  open.title = 'Session ID: ' + c.id;
  open.append(el('span', c.title), el('small', ago(c.updated))); open.addEventListener('click', () => openChat(c.id));
  const edit = el('button', '✎', 'act'); edit.type = 'button'; edit.title = 'Rename'; edit.setAttribute('aria-label', 'Rename chat ' + c.title);
  edit.addEventListener('click', () => beginRename(row, c));
  const del = el('button', '×', 'act del'); del.type = 'button'; del.title = 'Delete chat'; del.setAttribute('aria-label', 'Delete chat ' + c.title);
  del.addEventListener('click', () => removeChat(c.id));
  row.append(open, edit, del); return row;
}
function beginRename(row, c) {
  const input = el('input', undefined, 'rename'); input.value = c.title; input.maxLength = 80; input.setAttribute('aria-label', 'Chat name');
  row.replaceChildren(input); input.focus(); input.select();
  let done = false;
  const finish = async apply => { if (done) return; done = true; if (apply) await renameChat(c.id, input.value); renderHistory(); };
  input.addEventListener('keydown', e => { if (e.key === 'Enter') finish(true); else if (e.key === 'Escape') finish(false); });
  input.addEventListener('blur', () => finish(true));
}
async function renameChat(id, title) {
  title = title.trim().slice(0, 80); if (!title) return;
  try {
    const chat = working.get(id) || (current && current.id === id ? current : await (await api('/api/chats/' + id)).json());
    chat.title = title;
    const r = await api('/api/chats/' + id, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ title, updated: chat.updated, log: chat.log }) });
    if (!r.ok) return;
    const summary = chats.find(c => c.id === id); if (summary) summary.title = title;
  } catch (e) { /* the old name stays */ }
}
function setDrawer(open) {
  $('#drawer').classList.toggle('open', open); $('#drawer').inert = !open; $('#scrim').classList.toggle('show', open);
  $('#open-history').setAttribute('aria-expanded', String(open));
  if (open) { $('#hist-search').value = ''; renderHistory(); (matchMedia('(hover:none)').matches ? $('#close-history') : $('#hist-search')).focus(); /* a phone would raise the keyboard over the list */ } else $('#open-history').focus();
}
async function removeChat(id) {
  const atWork = working.get(id);
  if (atWork) atWork.gone = true;  // whatever is still arriving for it is dropped, and it is not saved again
  await saves.get(id);  // a save already on its way must land before the delete
  try { await api('/api/chats/' + id, { method: 'DELETE' }); } catch (e) { if (atWork) atWork.gone = false; return; }
  working.delete(id);
  chats = chats.filter(c => c.id !== id); if (id === threadId) reset(); else renderHistory();
}
async function openChat(id) {
  const asked = ++shown;  // of two quick clicks only the last one is shown
  let chat = working.get(id);  // a chat still at work is shown from memory: the server's copy is behind
  if (!chat) {
    await saves.get(id);
    try { const r = await api('/api/chats/' + id); if (!r.ok) throw Error(); chat = await r.json(); } catch (e) { return; }
    if (asked !== shown) return;
  }
  clearScreen(); const mine = shown; threadId = id; current = chat; started(); syncSession(); setDrawer(false);
  chat.log.forEach(e => { if (e.u !== undefined) { addUser(e.u); typedStep(e.u); } else handle(e.ev); });  // handle() sets `waiting`, so a saved answer is told from a new query as it was live
  if (working.has(id)) { showTyping(); setBusy(true); renderHistory(); return; }  // the rest of the reply appears as it arrives
  thinkDone(); hideTyping(); if (typeof Panel !== 'undefined') Panel.finish();
  let state; try { state = await (await api('/api/thread/' + id)).json(); } catch (e) { state = { exists: false }; }
  if (mine !== shown) return;
  locked = !state.exists; waiting = !!state.waiting;
  setBusy(false); renderHistory();
}

// The session id is the chat's thread id. It is also the Langfuse session id, so it finds the chat's traces there.
// The button shows only once a chat exists, because Langfuse has no session before the first message.
function syncSession() {
  const b = $('#copy-session'); b.hidden = !current; b.title = current ? 'Langfuse session ID: ' + current.id : '';
}
async function copySession() {
  if (!current) return;
  const id = current.id, b = $('#copy-session');
  try { await navigator.clipboard.writeText(id); }
  catch (e) { const t = el('textarea'); t.value = id; document.body.append(t); t.select(); try { document.execCommand('copy'); } catch (e2) { /* nothing more to try */ } t.remove(); }
  b.textContent = 'Copied ✓'; b.classList.add('copied');
  setTimeout(() => { b.textContent = 'Copy session ID'; b.classList.remove('copied'); }, 1500);
}

function scrollDown() { window.scrollTo({ top: document.body.scrollHeight, behavior: 'smooth' }); }
// The right-hand column shows "what Scout can do" only on a fresh page. The first message (or opening a saved chat) swaps it for the
// "Coordinator is thinking" card, and that card stays for the rest of the chat. A new chat brings "what Scout can do" back.
function started() { $('.chatcol').classList.add('started'); $('.tracecol').classList.add('thinking'); }

function addUser(text) { started(); lastReply = null; const m = el('div', undefined, 'msg user'); m.append(el('div', text, 'bubble')); $('#thread').append(m); scrollDown(); }
// Every message of the agents has a heading that says what was done, so no message is just "Coordinator".
// It is built from what the agents really did (the scout agent's report), never from reading the person's words.
let turnWork = '';  // what the agents did for the message being shown: '' (nothing), 'found' or 'failed'
let askMissing = [];  // what the scout agent said it still needs: it decides the heading of the question
let lastType = '';  // the kind of place of the last search in this chat: a later reply can refer to it
const HEAD = {
  working: ['bot-work', 'Agents are on it'], device: ['📍', 'Asking your device where you are'], deviceNote: ['📍', 'Asked your device where you are'],
  pick: ['⭐', 'The agents’ top pick'], wrong: ['bot-bad', 'Here’s what went wrong'], snag: ['bot-bad', 'The agents hit a snag'], quick: ['💬', 'One quick question'], hello: ['👋', 'Hello from Scout']
};
const DEVICE_HEAD = { 'location shared': ['📍', 'Got your location'], 'location blocked': ['🚫', 'Location is blocked'], 'not shared': ['📵', 'This browser can’t share a location'], 'no answer': ['⏳', 'Your device did not answer'], 'typed instead': ['✍️', 'You typed the place instead'] };
// The symbol of a heading: an emoji, or the glowing robot button for what the agents themselves did ('bot', 'bot-work' while they work, 'bot-bad' when it went wrong).
const ROBOT = '<svg viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="#fff" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
  + '<path d="M8 1.9v2.1"/><circle cx="8" cy="1.6" r=".7" fill="#fff" stroke="none"/><rect x="2.8" y="4.2" width="10.4" height="8.4" rx="2.6"/>'
  + '<circle cx="6" cy="8.2" r=".95" fill="#fff" stroke="none"/><circle cx="10" cy="8.2" r=".95" fill="#fff" stroke="none"/><path d="M6.3 10.5h3.4"/><path d="M1.3 7.2v2.4M14.7 7.2v2.4"/></svg>';
function symbol(icon) {
  if (!icon.startsWith('bot')) return el('span', icon, 'wi');
  const s = el('span', undefined, 'wi rbt' + (icon === 'bot-work' ? ' work' : icon === 'bot-bad' ? ' bad' : '')); s.innerHTML = ROBOT; return s;  // ROBOT is a fixed string, never page text
}
function head([icon, text]) { const h = el('div', undefined, 'who'); h.append(symbol(icon), document.createTextNode(text)); return h; }
function setHead(h, [icon, text]) { h.replaceChildren(symbol(icon), document.createTextNode(text)); }
function askHead() {
  if (askMissing.includes('business_type')) return ['🔎', 'What should the agents look for?'];
  if (askMissing.includes('area')) return ['📍', 'Where should the agents search?'];
  if (askMissing.includes('city')) return ['🏙️', 'Which city should the agents search?'];
  return HEAD.quick;
}
function replyHead() { return turnWork === 'found' ? HEAD.pick : turnWork === 'failed' ? HEAD.wrong : lastType ? ['💬', `About your “${lastType}” search`] : HEAD.hello; }
function foundHead(data) {
  const a = data.args || {}, near = data.use_device_location || a.pin === 'device', n = data.search && data.search.count;
  const kind = data.business_type || a.query || 'places', where = near ? ' around you' : data.business_type && data.area && data.city ? ` in ${data.area}, ${data.city}` : '';  // a bare query already names the place
  return ['bot', `Agents brought back ${n ? (n === 1 ? '1 place' : n + ' places') : 'places'} for “${kind}”${where}`];
}

function addBot(text, kind) {
  // the model's unbreakable spaces and hyphens glue a list into one long "word" that is then cut anywhere, and its invisible marks show as boxes in some fonts
  text = String(text).replace(/[\u00a0\u2007\u2009\u200a\u202f\u205f\u3000]/g, ' ').replace(/\u2011/g, '-').replace(/[\u00ad\u200b-\u200d\u2060\ufeff]/g, '');
  started(); const m = el('div', undefined, 'msg bot' + (kind ? ' ' + kind : ''));
  const b = el('div', undefined, 'bubble rich'), body = kind === 'ask' ? el('div', undefined, 'rich') : b;  // reply.js: a list, bold words and place numbers instead of the marks for them
  if (kind === 'ask') b.append(el('div', 'needs your input', 'tag'), body);
  m.append(head(kind === 'ask' ? askHead() : replyHead()), b); $('#thread').append(m);
  if (kind !== 'ask') lastReply = m;
  if (typeof Panel !== 'undefined') Panel.reply(m);  // the thinking line goes directly above the reply
  scrollDown();
  if (typeof Reply === 'undefined') { body.textContent = text; return Promise.resolve(); }  // reply.js did not load: the words still show
  if (!live || REDUCED) { Reply.render(body, text); return Promise.resolve(); }
  return Reply.type(body, text, { step: Math.max(1, Math.ceil(text.length / 90)), ms: 22, tick: scrollDown });  // write the reply out, like someone typing
}
function showTyping() { hideTyping(); typingEl = el('div', undefined, 'msg bot pending'); const t = el('div', undefined, 'bubble'); const dots = el('span', undefined, 'typing'); dots.append(el('i'), el('i'), el('i')); t.append(dots); typingEl.append(head(HEAD.working), t); $('#thread').append(typingEl); scrollDown(); }
function hideTyping() { if (typingEl) { typingEl.remove(); typingEl = null; } }

function kvRow(label, value) { const r = el('div', undefined, 'kv'); r.append(el('span', label), el('b', value)); return r; }
// The scout agent's report. When it found places, the results come first and the report folds away under them.
function addResult(data) {
  const a = data.args || {}, failed = data.status === 'failed', found = !failed && data.search && data.search.id;
  const card = el(found ? 'details' : 'div', undefined, found ? 'report' : 'result' + (failed ? ' warn' : ''));
  if (found) card.append(el('summary', 'How the scout agent built this search'));
  else card.append(el('div', failed ? 'scout agent could not finish' : 'scout agent report', 'tag'), el('h3', failed ? 'Search request' : a.query));
  if (failed) card.append(el('p', data.problem || 'Unknown problem.', 'problem'));
  const near = data.use_device_location || a.pin === 'device';  // a search around the person's own position: the numbers are never shown
  const top = el('div', undefined, 'msg bot'); top.append(head(found ? foundHead(data) : HEAD.snag));
  card.append(kvRow('business', data.business_type || '-'), kvRow('area', data.area || (near ? 'around you' : '-')), kvRow('city', data.city || (near ? 'where you are' : '-')));
  if (!failed && a.query) {
    const { lat, lng, ...shown } = a;  // map numbers are not printed on the page
    card.append(el('div', 'tool arguments', 'args-title'), el('pre', JSON.stringify(shown, null, 2), 'args'));
    const parts = ['search', '-fast-mode', '-json', '-c 1', `-geo "${near ? 'your position' : 'map pin'}"`];
    if (a.radius_m != null) parts.push('-radius ' + a.radius_m);
    if (a.lang && a.lang !== 'en') parts.push('-lang ' + a.lang);
    parts.push('-input q.txt');
    card.append(el('div', 'as a command', 'args-title'), el('pre', parts.join(' ') + '\n# q.txt: ' + a.query, 'cmd'));
  }
  if (!found) { top.append(card); $('#thread').append(top); scrollDown(); return Promise.resolve(); }
  const host = el('div', undefined, 'places-host'); top.append(host); $('#thread').append(top, card);
  if (typeof Panel !== 'undefined') Panel.add(host, { id: data.search.id, query: a.query, count: data.search.count });
  return window.Places.render(host, data.search.id).then(loaded => { if (!loaded && typeof Panel !== 'undefined') Panel.drop(host); scrollDown(); });
}

// The box under an answer (a `view` event): at most one, drawn from the stored search. Nothing is drawn when anything is missing.
function showInList(doc, placeId, from) {
  if (typeof Panel !== 'undefined') return Panel.reveal(doc, placeId, from);
  const host = [...document.querySelectorAll('.places-host[data-search]')].filter(h => h.dataset.search === doc.id).pop();  // without panel.js the list is still in the chat
  if (host && host.showPlace) host.showPlace(placeId);
}
function showBox(view) {
  if (typeof Boxes === 'undefined' || !lastReply) return;
  const under = lastReply; lastReply = null;
  return Boxes.show(view, under, { load: api, show: showInList }).then(drawn => { if (drawn) scrollDown(); });  // like a list: a replayed chat ends at its end
}

function short(value, n = 150) { const s = typeof value === 'string' ? value : JSON.stringify(value); return s.length > n ? s.slice(0, n - 1) + '…' : s; }
// "Coordinator is thinking": a running timeline of decisions in plain words. The newest item pulses until the next one arrives.
const FIELD_NAMES = { business_type: 'the type of place', area: 'the area', city: 'the city', location: 'where you are' };
const THINK_IDLE = 'Send a message and Coordinator\'s decisions show up here, step by step.';
let askingStep = null;  // the timeline line for "asking your device": it changes when the device answers
let waitingStep = null;  // the timeline line for a question to the person: it changes when they answer
function think(title, detail, cls) {
  const list = $('#think'); list.querySelectorAll('li.idle').forEach(li => li.remove());
  list.querySelectorAll('li.active').forEach(li => li.classList.remove('active'));
  const li = el('li', undefined, 'active ' + (cls || '')); li.append(el('i'));
  const d = el('div'); d.append(el('b', title)); if (detail) d.append(el('span', detail)); li.append(d); list.append(li); list.scrollTop = list.scrollHeight;
  if (typeof Panel !== 'undefined') Panel.step(li);  // the same step shows in the thinking line of the split view
  return li;
}
// Change a line that is already in the timeline (title, detail, and whether it still looks like a question to the person).
function stepText(li, title, detail, cls) {
  const d = li.querySelector('div'); if (!d) return;
  if (title !== undefined) d.querySelector('b').textContent = title;
  if (detail !== undefined) { let s = d.querySelector('span'); if (!s) { s = el('span'); d.append(s); } s.textContent = detail; }
  if (cls !== undefined) li.classList.toggle('ask', cls === 'ask');
  if (typeof Panel !== 'undefined') Panel.step(li);
}
// What the person did, in words, from the one sentence the coordinator got back (never the position itself).
function deviceOutcome(sentence) {
  const s = String(sentence || '');
  if (s.startsWith('Position received')) return ['You allowed your location', 'The search runs around you. The position is used for this search only.'];
  if (s.startsWith('The person typed instead')) return ['You typed the place instead', short(s.slice('The person typed instead: '.length).replace(/\.$/, ''), 80)];
  if (s.includes('blocked')) return ['Location is blocked for this site', 'I\'ll ask for the area and city in words'];
  return ['Your device did not share a location', 'I\'ll ask for the area and city in words'];
}
function answeredDevice(sentence) {
  const [title, detail] = deviceOutcome(sentence);
  if (askingStep) { stepText(askingStep, title, detail, ''); askingStep.classList.remove('active'); askingStep = null; } else think(title, detail);
}
function thinkDone() { $('#think').querySelectorAll('li.active').forEach(li => li.classList.remove('active')); }
function thinkReset() { const li = el('li', undefined, 'idle'); li.append(el('i')); const d = el('div'); d.append(el('span', THINK_IDLE)); li.append(d); $('#think').replaceChildren(li); }
// The step for what the person typed. An answer to a pending question belongs to the same query; a new query starts the timeline afresh.
function typedStep(text) {
  if (typeof Panel !== 'undefined') Panel.turnStart();
  if (waiting && waitingStep) { stepText(waitingStep, 'You answered, so I\'m handing it back to scout_agent', short(text, 100), ''); waitingStep.classList.remove('active'); waitingStep = null; }
  else if (waiting) think('You answered, so I\'m handing it back to scout_agent', short(text, 100));
  else { $('#think').replaceChildren(); askingStep = waitingStep = null; think('You asked', short(text, 120), 'turn'); }
  turnWork = '';
}

function explainCall(ev) {
  if (ev.name === 'scout_agent') return ['I\'ll ask scout_agent what the search tool needs', short(ev.args.request, 140)];
  if (ev.name === 'ask_user') return ['scout_agent needs more from you, so I\'m asking you', short(ev.args.question, 140)];
  if (ev.name === 'ask_browser') return ['Asking your device where you are', 'you decide: Allow or Block'];
  if (ev.name === 'answer_agent') return ['I’ll ask answer_agent to check what was found', short(ev.args.question, 140)];
  return [`Calling ${ev.name}`, short(ev.args, 120)];
}
function explainScout(data) {
  if (data.status === 'ready') {
    const n = data.search && data.search.count, best = data.search && data.search.highlights && data.search.highlights.best;
    return n ? [`scout_agent searched and found ${n} places`, best ? `best overall: ${best.name} (${best.rating} ★, ${best.reviews} reviews)` : data.args && data.args.query]
             : ['scout_agent says it is ready and built the search arguments', data.args && data.args.query];
  }
  if (data.status === 'needs_input') return ['scout_agent says it is missing ' + ((data.missing || []).map(m => FIELD_NAMES[m] || m).join(' and ') || 'a detail'), (data.missing || []).join() === 'location' ? 'I\'ll ask your device' : 'I\'ll relay its question to you'];
  return ['scout_agent could not finish', data.problem];
}
function explainAnswer(data) {
  if (data.status === 'gone') return ['The saved results are no longer there', undefined, 'bad'];
  if (data.status === 'needs_search') return ['answer_agent needs one more search, so I\'ll ask scout_agent', data.search_again];
  if (data.status !== 'answered') return ['answer_agent could not answer', undefined, 'bad'];
  const read = (data.searches || []).map(s => `${s.query} (${s.count} place${s.count === 1 ? '' : 's'})`).join('; ');
  return read ? ['answer_agent read the saved results', read] : ['answer_agent answered from this chat'];
}

function handle(ev) {
  switch (ev.type) {
    case 'thought':
      think(ev.text, undefined, 'note'); break;
    case 'tool_call': {
      if (ev.name === 'scout_agent' && typeof Panel !== 'undefined') Panel.newSearch();  // a new search shows in one column
      const [title, detail] = explainCall(ev); const line = think(title, detail, ev.name === 'ask_user' || ev.name === 'ask_browser' ? 'ask' : '');
      if (ev.name === 'ask_browser') askingStep = line;
      break;
    }
    case 'tool_result':
      if (ev.name === 'scout_agent' && ev.data && typeof ev.data === 'object') {
        const [title, detail] = explainScout(ev.data); think(title, detail, ev.data.status === 'failed' ? 'bad' : '');
        askMissing = ev.data.status === 'needs_input' ? ev.data.missing || [] : [];
        if (ev.data.status === 'ready') { turnWork = 'found'; lastType = ev.data.business_type || (ev.data.args && ev.data.args.query) || lastType; } else if (ev.data.status === 'failed') turnWork = 'failed';
        if (ev.data.status !== 'needs_input') return addResult(ev.data);
      } else if (ev.name === 'ask_user') think('Got your answer', short(ev.data, 100));
      else if (ev.name === 'ask_browser') answeredDevice(ev.data);
      else if (ev.name === 'answer_agent' && ev.data && typeof ev.data === 'object') {
        turnWork = '';  // the answer is this turn's reply, even right after a search: it gets the heading of any follow-up answer
        think(...explainAnswer(ev.data));
        if (typeof Panel !== 'undefined') Panel.answered(ev.data);  // the searches it read move to the right
      }
      break;
    case 'sub':
      if (ev.kind === 'tool_call' && ev.name === 'search_places') think('scout_agent is searching for places', ev.args.query + (ev.args.pin === 'device' ? ' around you' : '') + (ev.args.radius_m ? ` within ${ev.args.radius_m / 1000} km` : ''));
      else if (ev.kind === 'tool_call') think('scout_agent is looking up the map pin', (ev.args.area ? `${ev.args.area}, ${ev.args.city}` : short(ev.args, 100)));
      else if (ev.kind === 'tool_result' && ev.name === 'search_places') {
        const n = /"count":\s*(\d+)/.exec(ev.content || '');
        if (n) think(`The search returned ${n[1]} places`); else think('The place search failed', undefined, 'bad');
      } else if (ev.kind === 'tool_result' && /error/.test(ev.content || '')) think('Map lookup failed, trying again or asking', undefined, 'bad');
      break;
    case 'interrupt':
      hideTyping(); waiting = true; waitingStep = think('Paused. Waiting for your answer', undefined, 'ask'); return addBot(ev.question, 'ask');
    case 'browser':
      hideTyping(); waiting = true;
      if (askingStep) stepText(askingStep, undefined, 'waiting for you: Allow or Block', 'ask'); else askingStep = think('Asking your device where you are', 'waiting for you: Allow or Block', 'ask');
      return askBrowser();
    case 'message':
      hideTyping(); think('Done. Replying to you'); thinkDone(); return addBot(ev.text);
    case 'view':
      hideTyping(); return showBox(ev.view);
    case 'error': {
      hideTyping(); started(); const m = el('div', undefined, 'msg err'); m.append(el('div', ev.message, 'bubble')); $('#thread').append(m); think('Something went wrong', ev.message, 'bad'); thinkDone();
      if (typeof Panel !== 'undefined') Panel.reply(m, true);
      break;
    }
    case 'done':
      hideTyping(); waiting = !!ev.waiting; thinkDone(); if (typeof Panel !== 'undefined') Panel.finish(); break;
  }
}

function setBusy(on) {
  busy = on; $('#send').disabled = on || locked; $('#input').disabled = locked;  // while the agents work the next message can be typed; send() refuses it until they finish
  $('#think-title').textContent = on ? 'AGENTS ARE WORKING' : 'WHAT THE AGENTS DID';
  $('#think').classList.toggle('brief', !on && (locked || !waiting));  // finished and nothing pending: the steps show their titles only
  const hint = $('#composer-hint'); hint.hidden = !((waiting || locked) && !on);
  hint.textContent = locked ? 'This chat has ended. Start a new chat to continue' : locating ? 'Waiting for your device. You can also type the area and city' : 'The coordinator is waiting for your answer';
  $('#input').placeholder = locked ? 'Start a new chat to ask again…' : locating ? 'Or type the area and city…' : waiting ? 'Type your answer…' : matchMedia('(max-width:640px)').matches ? 'Find a place…' : 'Ask the coordinator to find a place…';
  if (!on && !locked && !matchMedia('(hover:none)').matches) $('#input').focus(); // on a phone this would raise the keyboard over the answer
}

// An event belongs to the chat that asked for it: it is recorded there, and drawn only while that chat is on the screen.
function onEvent(ev, chat) {
  if (chat.gone) return;
  add(chat, { ev });
  if (chat.id !== threadId) return;
  queue.push(ev); if (!draining) draining = drain();
}
// Events are shown through a queue, one step at a time. When the screen is given to another chat it gets a new queue, and the
// steps still waiting in the old one are not drawn (they are in their chat, and show when it is opened again).
async function drain() {
  const mine = queue; live = true;
  while (mine === queue && mine.length) {
    const ev = mine.shift();
    if (!['done', 'error', 'interrupt', 'message', 'view'].includes(ev.type)) showTyping();  // a box simply appears under its answer
    await sleep(REDUCED ? 0 : (ev.type === 'interrupt' || ev.type === 'message') ? 700 : 350);  // a beat of "thinking" before each step
    if (mine !== queue) return;
    hideTyping(); await handle(ev);
    await sleep(REDUCED ? 0 : PAUSE[ev.type] || 0);
  }
  if (mine === queue) { live = false; draining = null; }
}

async function send(text) {
  if (busy || locked || !text.trim()) return;
  document.dispatchEvent(new CustomEvent('scout:sent'));  // accepted: the typing car (car.js) drives to the Send button
  cancelLocating('You typed an answer instead.');
  record({ u: text }, text); save(current); renderHistory();  // saved at once: it is there even if the person leaves before the reply
  addUser(text); $('#input').value = ''; autosize(); setBusy(true); showTyping();
  typedStep(text);
  await stream({ thread_id: threadId, message: text }, current);
}

// The answer to "where are you?": the position (or the reason there is none) travels next to the chat, never inside a message.
// It is not shown in the chat and not saved with it. It goes to the chat that asked, even if another one is on the screen by now.
async function answerBrowser(fields, asker) {
  const who = signIns;
  while (working.has(asker.id)) await sleep(60);  // the stream that asked is still finishing
  if (who !== signIns || asker.gone) return;
  const chat = current && current.id === asker.id ? current : asker;
  if (chat.id === threadId) { if (locked) return; setBusy(true); showTyping(); if (typeof Panel !== 'undefined') Panel.resume(); }
  await stream({ thread_id: chat.id, ...fields }, chat);
}

async function stream(body, chat) {
  const who = signIns;
  working.set(chat.id, chat);
  try {
    const screen = body.thread_id === threadId && typeof Places !== 'undefined' ? Places.screen() : undefined;  // the places as numbered on this page, for the answer agent
    const resp = await api('/api/chat', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(screen ? { ...body, screen } : body) });
    if (!resp.ok) { const e = await resp.json().catch(() => ({})); throw Error(e.error || 'The server rejected the message.'); }
    const reader = resp.body.getReader(), dec = new TextDecoder(); let buf = '';
    for (;;) {
      const { value, done } = await reader.read(); if (done) break;
      buf += dec.decode(value, { stream: true }); const parts = buf.split('\n\n'); buf = parts.pop();
      parts.forEach(p => { const line = p.split('\n').find(l => l.startsWith('data: ')); if (line) { try { onEvent(JSON.parse(line.slice(6)), chat); } catch (e) { /* ignore a malformed event */ } } });
    }
  } catch (e) { onEvent({ type: 'error', message: e.message || 'Could not reach the server.' }, chat); onEvent({ type: 'done', waiting: false }, chat); }
  while (chat.id === threadId && draining) await draining;  // let the last steps finish appearing before the box unlocks
  if (who !== signIns || chat.gone) return;  // signed out meanwhile, or the chat was deleted
  working.delete(chat.id);
  save(chat); renderHistory();
  if (chat.id !== threadId) return;  // another chat has the screen: nothing on it changes
  if (typeof Panel !== 'undefined') Panel.finish();  // also when the stream broke off before its last event
  setBusy(false);
}

// ---- Asking the device (the coordinator's ask_browser)
//  Level 1  Chrome answers by itself (Allow, or already allowed): the position is sent.
//  Level 2  nothing yet after 10 s: a "Use my location" button; a tap asks Chrome again (a fresh 12 s wait for the device).
//  Level 3  blocked, or the second try failed, or the person types: the scout agent asks for the area and city in words.
function getPosition(waitMs) {
  return new Promise(resolve => {
    if (!navigator.geolocation) return resolve({ error: 'unsupported' });
    navigator.geolocation.getCurrentPosition(
      p => resolve({ position: { lat: p.coords.latitude, lng: p.coords.longitude, accuracy_m: p.coords.accuracy } }),
      e => resolve({ error: e.code === 1 ? 'denied' : e.code === 3 ? 'timeout' : 'unavailable' }),
      { enableHighAccuracy: false, timeout: waitMs, maximumAge: 120000 });
  });
}
function cancelLocating(note) { if (locating) locating.cancel(note); }
function addNote(text) { started(); const m = el('div', undefined, 'msg bot'); m.append(head(HEAD.deviceNote), el('div', text, 'bubble')); $('#thread').append(m); scrollDown(); }
function askBrowser() {
  cancelLocating();
  if (!live) { addNote('I asked your device for your location.'); return Promise.resolve(); }  // a saved chat is shown again: nothing is asked
  started();
  const asker = current;  // the chat the answer belongs to
  const m = el('div', undefined, 'msg bot ask'), b = el('div', undefined, 'bubble');
  const line = el('div', 'Asking your device where you are. Please tap Allow in the popup.'), note = el('div', 'Used for this search only. It is not saved.', 'loc-note');
  const actions = el('div', undefined, 'loc-actions'), button = el('button', '📍 Use my location', 'chip loc-btn'); button.type = 'button'; button.hidden = true;
  const tag = el('div', 'needs your location', 'tag'); actions.append(button); b.append(tag, line, note, actions);
  const heading = head(HEAD.device); m.append(heading, b); $('#thread').append(m); scrollDown();
  let finished = false, tries = 0, timer = null;
  const close = (text, label) => { finished = true; clearTimeout(timer); line.textContent = text; if (label) { tag.textContent = label; if (DEVICE_HEAD[label]) setHead(heading, DEVICE_HEAD[label]); } button.hidden = true; note.hidden = true; locating = null; setBusy(busy); };
  const done = (text, fields, label) => { if (finished) return; close(text, label); answerBrowser(fields, asker); };
  const showButton = why => { if (finished) return; button.hidden = false; button.disabled = false; line.textContent = why; scrollDown(); };
  const attempt = async () => {
    const mine = ++tries; button.disabled = true; clearTimeout(timer);
    timer = setTimeout(() => showButton('Still waiting for your device. If no popup appeared, tap the button, or just type the area and city below.'), LOCATE_BUTTON_MS);
    const got = await getPosition(LOCATE_WAIT_MS);
    if (finished) return;
    if (got.position) return done(`Got your location${got.position.accuracy_m ? ` (accurate to about ${Math.round(got.position.accuracy_m)} m)` : ''}. Searching around you.`, { location: got.position }, 'location shared');
    if (mine !== tries) return;  // an older try that failed after the person tapped again: the newer one decides
    if (got.error === 'denied' || got.error === 'unsupported') return done(got.error === 'denied' ? 'Location is blocked for this site, so I\'ll ask for the area and city instead.' : 'This browser cannot share a location, so I\'ll ask for the area and city instead.', { location_error: got.error }, got.error === 'denied' ? 'location blocked' : 'not shared');
    if (mine >= 2) return done('Your device did not answer, so I\'ll ask for the area and city instead.', { location_error: got.error }, 'no answer');
    showButton('Your device did not answer. Tap the button to try again, or just type the area and city below.');
  };
  button.addEventListener('click', attempt);
  locating = { cancel: note => { if (!finished) close(note || 'Stopped asking your device.', 'typed instead'); } };
  attempt(); setBusy(busy);
  return Promise.resolve();
}

function autosize() { const t = $('#input'); t.style.height = 'auto'; t.style.height = Math.min(t.scrollHeight, 140) + 'px'; }
function clearScreen() {
  shown++; cancelLocating(); askingStep = null; waitingStep = null; turnWork = ''; askMissing = []; lastType = '';
  waiting = false; busy = false; locked = false; queue = []; live = false; draining = null; hideTyping();
  lastReply = null; if (typeof Panel !== 'undefined') Panel.reset();
  $('#thread').replaceChildren();
  $('.chatcol').classList.remove('started'); $('.tracecol').classList.remove('thinking'); thinkReset();
}
function reset() {
  clearScreen(); threadId = newId(); current = null; syncSession(); setBusy(false); renderHistory(); window.scrollTo({ top: 0 });
}

EXAMPLES.forEach(t => { const c = el('button', t, 'chip'); c.type = 'button'; c.addEventListener('click', () => send(t)); $('#chips').append(c); });
$('#composer').addEventListener('submit', e => { e.preventDefault(); send($('#input').value); });
$('#input').addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send($('#input').value); } });
$('#input').addEventListener('input', autosize);
$('#new-chat').addEventListener('click', reset);
$('#copy-session').addEventListener('click', copySession);
$('#open-history').addEventListener('click', () => setDrawer(true));
$('#close-history').addEventListener('click', () => setDrawer(false));
$('#scrim').addEventListener('click', () => setDrawer(false));
$('#drawer-new').addEventListener('click', () => { reset(); setDrawer(false); });
$('#hist-search').addEventListener('input', renderHistory);
document.addEventListener('keydown', e => {
  if (e.key !== 'Escape' || e.target.classList.contains('rename')) return;
  if (!$('#profile-menu').hidden) setProfileMenu(false); else if ($('#drawer').classList.contains('open')) setDrawer(false);
});

// ---- the signed-in person: profile in the history drawer, and what happens when they sign in or out
const METHODS = { password: 'Email and password', google: 'Google' };
function renderProfile(person) {
  const initial = (person.name || person.email || '?').trim().charAt(0);
  $('#avatar').textContent = initial; $('#pname').textContent = person.name; $('#pemail').textContent = person.email;
  $('#pm-name').textContent = person.name; $('#pm-email').textContent = person.email;
  $('#pm-method').textContent = (person.methods || []).map(m => METHODS[m] || m).join(' + ') || '-';
  $('#pm-since').textContent = new Date((person.created || 0) * 1000).toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' });
}
function setProfileMenu(open) { $('#profile-menu').hidden = !open; $('#profile-btn').setAttribute('aria-expanded', String(open)); }
// Another account, or none: replies still arriving belong to the one before, so nothing of them is shown or saved.
function leaveChats() { signIns++; working.forEach(chat => { chat.gone = true; }); working.clear(); saves.clear(); }
function signedIn(person) { // a fresh screen for this account, so nothing from a previous account can show
  leaveChats(); renderProfile(person); setProfileMenu(false); setDrawer(false); chats = []; current = null; threadId = newId();
  clearScreen(); syncSession(); setBusy(false); loadChats(); window.scrollTo({ top: 0 });
}
function signedOut() { leaveChats(); chats = []; current = null; threadId = newId(); clearScreen(); syncSession(); setDrawer(false); setProfileMenu(false); $('#hist').replaceChildren(); }
$('#profile-btn').addEventListener('click', () => setProfileMenu($('#profile-menu').hidden));
$('#logout').addEventListener('click', () => Auth.logout());
document.addEventListener('click', e => { if (!$('#profile-menu').hidden && !$('#profile').contains(e.target)) setProfileMenu(false); });
setBusy(false); Auth.init({ onSignIn: signedIn, onSignOut: signedOut, onProfile: renderProfile });
})();
