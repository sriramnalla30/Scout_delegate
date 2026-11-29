// The split view and the thinking line (docs/superpowers/specs/2026-11-29-answer-views-design.md, P1 and P2).
// After an answer has read saved results, those lists move to a panel on the right and a button stays where each one was. The
// list itself moves, so the person's sort, filters and opened details stay. A new search puts every list back. On a narrow
// screen there is no split: the button opens the list as a full-screen sheet. In the split view the steps of each turn show as
// one grey line above its reply, made from the same steps the "What the agents did" card records.
(() => {
const NARROW = '(max-width:900px)';  // the width at which style.css turns the page into one column
const BEHIND = ['.pill', '#open-history', '#new-chat', '.chatcol', '.tracecol', '#copy-session'];  // out of reach under a sheet
const $ = id => document.getElementById(id);
const el = (tag, text, cls) => { const e = document.createElement(tag); if (text !== undefined) e.textContent = text; if (cls) e.className = cls; return e; };
// Fixed drawings, never page text.
const CHEVRON = '<svg viewBox="0 0 16 16" width="12" height="12" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="m6 3.5 4.5 4.5L6 12.5"/></svg>';
const LIST = '<svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 6h11M9 12h11M9 18h11M4 6h.01M4 12h.01M4 18h.01"/></svg>';
function drawing(svg, cls) { const s = el('span', undefined, cls); s.innerHTML = svg; s.setAttribute('aria-hidden', 'true'); return s; }

// ---- the rules -------------------------------------------------------------------------------------------------------

// `wanted`: the last answer asked for the panel and the person has not closed it. `sheet`: the person opened it on a narrow screen.
function nextView(view, what) {
  const v = { ...view };
  if (what === 'answer') v.wanted = true;
  else if (what === 'open') { v.wanted = true; v.sheet = v.narrow; }
  else if (what === 'close' || what === 'clear') { v.wanted = false; v.sheet = false; }
  else if (what === 'narrow') { v.narrow = true; v.sheet = false; }  // a sheet never jumps up by itself
  else if (what === 'wide') { v.narrow = false; v.sheet = false; }
  return v;
}
function shownAs(view, lists) { return { split: !view.narrow && view.wanted && lists > 0, sheet: view.narrow && view.sheet && lists > 0 }; }
// The searches an answer read. Only a real answer counts: not a failed one, and not one made from the chat alone.
function readBy(data) { return data && data.status === 'answered' && Array.isArray(data.searches) ? data.searches.map(s => s && s.id).filter(Boolean) : []; }
function listLabel(count, query) { return `${count === undefined || count === null ? 'Places' : count + (count === 1 ? ' place' : ' places')} · ${query}`; }
function lineTitle(turn) {
  if (!turn.done) { const last = turn.rows[turn.rows.length - 1]; return last ? last[0] : 'Working on it'; }
  return turn.failed ? 'Something went wrong' : turn.read ? 'Checked your saved places' : 'Worked out a reply';
}

// ---- the panel -------------------------------------------------------------------------------------------------------

const media = window.matchMedia(NARROW);
let view = { narrow: media.matches, wanted: false, sheet: false };
let lists = [];  // every list of results on the page, oldest first: { host, id, query, count, stub, pane, top }
let active = null, opener = null, panes = 0;

const moved = () => lists.filter(item => item.pane);
const newest = id => [...lists].reverse().find(item => item.id === id);

// A change of layout must not lose the person's place: what they clicked stays put, and the end of the chat stays the end.
function keeping(anchor, change) {
  const atEnd = window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 60;
  const box = anchor && anchor.isConnected ? anchor.getBoundingClientRect() : null;
  const seen = box && box.bottom > 0 && box.top < window.innerHeight;
  change();
  if (document.body.classList.contains('sheet')) return;
  if (seen && anchor.isConnected) window.scrollBy({ top: anchor.getBoundingClientRect().top - box.top, behavior: 'instant' });
  else if (atEnd) window.scrollTo({ top: document.documentElement.scrollHeight, behavior: 'instant' });
}

// The button that stands where a list was: it says what is open on the right.
function stubFor(item) {
  const b = el('button', undefined, 'list-stub'); b.type = 'button'; b.setAttribute('aria-controls', 'panel'); b.setAttribute('aria-expanded', 'false');
  const words = el('span', undefined, 'list-words'); words.append(el('b', listLabel(item.count, item.query)), el('small', 'Show the list'));
  b.append(drawing(LIST, 'list-ico'), words, drawing(CHEVRON, 'list-go'));
  b.addEventListener('click', e => { if (b.getAttribute('aria-expanded') === 'true') close(e.detail === 0); else open(item, b); });
  return b;
}
function moveIn(item) {
  if (item.pane) return;
  item.stub = stubFor(item); item.host.replaceWith(item.stub);
  const pane = el('div', undefined, 'panel-pane'); pane.id = 'panel-pane-' + (++panes); pane.append(item.host); $('panel-body').append(pane);
  pane.addEventListener('scroll', () => { if (!pane.hidden) item.top = pane.scrollTop; });
  item.pane = pane; item.top = 0;
}
function moveBack(item) {
  if (!item.pane) return;
  item.stub.replaceWith(item.host); item.pane.remove(); item.stub = item.pane = null;
}

function drawHead(items) {
  const box = $('panel-tabs'), many = items.length > 1;
  if (many) { box.setAttribute('role', 'tablist'); box.setAttribute('aria-label', 'Searches'); } else { box.removeAttribute('role'); box.removeAttribute('aria-label'); }
  items.forEach(item => {
    if (many) { item.pane.setAttribute('role', 'tabpanel'); item.pane.setAttribute('aria-labelledby', item.pane.id + '-tab'); }
    else { item.pane.removeAttribute('role'); item.pane.removeAttribute('aria-labelledby'); }
  });
  if (!many) { box.replaceChildren(el('h2', active ? listLabel(active.count, active.query) : '', 'panel-title')); return; }
  box.replaceChildren(...items.map(item => {
    const tab = el('button', undefined, 'panel-tab'); tab.type = 'button'; tab.id = item.pane.id + '-tab'; tab.title = listLabel(item.count, item.query);
    tab.setAttribute('role', 'tab'); tab.setAttribute('aria-selected', String(item === active)); tab.setAttribute('aria-controls', item.pane.id);
    tab.tabIndex = item === active ? 0 : -1;
    tab.append(el('span', item.query)); if (item.count !== undefined && item.count !== null) tab.append(el('small', String(item.count)));
    tab.addEventListener('click', () => pick(item));
    return tab;
  }));
}
function pick(item) { active = item; paint(); $(item.pane.id + '-tab')?.focus(); }

// Puts the page in the state the rules ask for.
function paint() {
  const items = moved(), panel = $('panel');
  if (!items.includes(active)) active = items[items.length - 1] || null;
  const { split, sheet } = shownAs(view, items.length);
  document.body.classList.toggle('split', split); document.body.classList.toggle('sheet', sheet);
  panel.hidden = !(split || sheet);
  if (sheet) { panel.setAttribute('role', 'dialog'); panel.setAttribute('aria-modal', 'true'); } else { panel.removeAttribute('role'); panel.removeAttribute('aria-modal'); }
  BEHIND.forEach(s => { const behind = document.querySelector(s); if (behind) behind.inert = sheet; });
  drawHead(items);
  items.forEach(item => {
    item.pane.hidden = item !== active;
    if (!item.pane.hidden && !panel.hidden) item.pane.scrollTop = item.top;
    const open = !panel.hidden && item === active;
    item.stub.setAttribute('aria-expanded', String(open));
    item.stub.querySelector('small').textContent = open ? 'Open on the right' : 'Show the list';
  });
}

function open(item, from) {
  keeping(from, () => { active = item; opener = from; view = nextView(view, 'open'); startLines(); paint(); });
  $('panel-close').focus({ preventScroll: true });
}
// Closing hands the focus back to the button that opened the list. Only a keyboard user is scrolled to it.
function close(byKeyboard) {
  const back = opener && opener.isConnected ? opener : active && active.stub;
  keeping(back, () => { view = nextView(view, 'close'); paint(); });
  if (back) back.focus({ preventScroll: !byKeyboard });
  opener = null;
}

function add(host, { id, query, count }) { lists.push({ host, id, query: query || 'search', count, stub: null, pane: null, top: 0 }); }
// A list that could not be loaded does not count as being on the page.
function drop(host) {
  const item = lists.find(l => l.host === host); if (!item) return;
  keeping(null, () => { moveBack(item); lists = lists.filter(l => l !== item); paint(); });
}
function answered(data) {
  const ids = readBy(data); if (!ids.length) return;
  if (turn) turn.read = true;
  const read = ids.map(newest).filter(Boolean); if (!read.length) return;  // none of those searches has a list on the page
  keeping(null, () => {
    read.forEach(moveIn);
    if (!read.includes(active)) active = read[read.length - 1];
    view = nextView(view, 'answer');
    startLines();
    paint();
  });
}
function newSearch() {
  lining = false; if (turn && turn.line) { turn.line.remove(); turn.line = null; }  // this turn is a search: it shows in one column
  keeping(null, () => { moved().forEach(moveBack); active = opener = null; view = nextView(view, 'clear'); paint(); });
}
function reset() {
  lists = []; active = opener = turn = null; lining = false;
  $('panel-body').replaceChildren(); view = nextView(view, 'clear'); paint();
}
// "Show in the list" in a box: open that search's list if it is not on screen, then bring the place into view.
async function reveal(doc, placeId, from) {
  let item = newest(doc.id);
  if (!item) {  // the answer read a search that has no list on the page: it gets one under the box, opened like the others
    const message = from.closest('.msg'); if (!message) return;
    const row = el('div', undefined, 'msg bot'), host = el('div', undefined, 'places-host'); row.append(host); message.after(row);
    add(host, { id: doc.id, query: doc.args && doc.args.query, count: doc.places.length });
    item = newest(doc.id); window.Places.render(host, doc.id).then(ok => { if (!ok) drop(host); }); moveIn(item);
  }
  if (item.pane) open(item, from);
  if (await item.host.ready && item.host.showPlace) item.host.showPlace(placeId);
}

$('panel-close').addEventListener('click', e => close(e.detail === 0));
$('panel-tabs').addEventListener('keydown', e => {
  const items = moved(), at = items.indexOf(active);
  const to = e.key === 'ArrowRight' ? at + 1 : e.key === 'ArrowLeft' ? at - 1 : e.key === 'Home' ? 0 : e.key === 'End' ? items.length - 1 : null;
  if (items.length < 2 || to === null) return;
  e.preventDefault(); pick(items[(to + items.length) % items.length]);
});
document.addEventListener('keydown', e => { if (e.key === 'Escape' && !$('panel').hidden && (view.sheet || $('panel').contains(document.activeElement))) close(true); });
media.addEventListener('change', e => keeping(null, () => { view = nextView(view, e.matches ? 'narrow' : 'wide'); paint(); }));

// ---- the thinking line -----------------------------------------------------------------------------------------------
// One per turn, from the first turn that split the page until the next search. It shows only in the split view (panel.css).

let turn = null, lining = false, boxes = 0;

// The recorded steps as [title, detail, wentWrong]. The echo of what the person typed is left out: it is right above.
function rowsOf(steps) {
  return steps.filter(li => !li.classList.contains('turn')).map(li => {
    const title = li.querySelector('b'), detail = li.querySelector('span');
    return [title ? title.textContent : '', detail ? detail.textContent : '', li.classList.contains('bad')];
  }).filter(row => row[0]);
}
function drawLine(t) {
  if (!t.line) return;
  t.line.classList.toggle('working', !t.done);
  t.line.querySelector('.tl-title').textContent = lineTitle(t);
  t.line.querySelector('.tl-box').replaceChildren(...t.rows.map(([title, detail, bad]) => {
    const li = el('li', undefined, bad ? 'bad' : ''); li.append(el('b', title)); if (detail) li.append(el('span', detail)); return li;
  }));
}
function makeLine(t) {
  const line = el('div', undefined, 'tl'), button = el('button', undefined, 'tl-btn'), box = el('ol', undefined, 'tl-box');
  button.type = 'button'; box.id = 'tl-' + (++boxes); box.hidden = true;
  button.setAttribute('aria-expanded', 'false'); button.setAttribute('aria-controls', box.id);
  const dot = el('i', undefined, 'tl-dot'); dot.setAttribute('aria-hidden', 'true');
  button.append(dot, el('span', undefined, 'tl-title'), drawing(CHEVRON, 'tl-go'));
  button.addEventListener('click', () => { box.hidden = !box.hidden; button.setAttribute('aria-expanded', String(!box.hidden)); });
  line.append(button, box); t.line = line;
  if (t.reply) t.reply.before(line); else $('thread').append(line);
  drawLine(t);
}
// From now until the next search every turn gets a line. A turn still at work gets it at once, with the steps so far; when
// an answer opens the panel, so does its own turn.
function startLines() { lining = true; if (turn && !turn.line && !turn.done) makeLine(turn); }
function turnStart() { finish(); turn = { steps: [], rows: [], line: null, reply: null, read: false, failed: false, done: false }; if (lining) makeLine(turn); }
// A step was added to the card, or one of its lines changed. A finished turn keeps the words it ended with.
function step(li) {
  if (!turn || turn.done || !li) return;
  if (!turn.steps.includes(li)) turn.steps.push(li);
  turn.rows = rowsOf(turn.steps); drawLine(turn);
}
function finish() { if (!turn || turn.done) return; turn.done = true; drawLine(turn); }
// The turn's reply (or its question, or its error) is on screen: the line goes directly above it and says what was done.
function reply(message, failed) {
  if (!turn) return;
  if (failed) { turn.failed = true; drawLine(turn); }
  finish(); turn.reply = message; if (turn.line) message.before(turn.line);
}
function resume() { if (turn) { turn.done = false; drawLine(turn); } }  // the same turn goes on after the device answered

window.Panel = { add, drop, answered, newSearch, reset, reveal, turnStart, step, reply, finish, resume };
})();
