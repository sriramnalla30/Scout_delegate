// The one box under an answer (docs/superpowers/specs/2026-11-29-answer-views-design.md, P3). A model only picks a template
// and place ids; the box is drawn here from the stored search with fixed templates, so nothing a model or a search result
// wrote is ever read as HTML. Boxes show names, never place numbers: the numbers change when the person sorts.
(() => {
const el = (tag, text, cls) => { const e = document.createElement(tag); if (text !== undefined) e.textContent = text; if (cls) e.className = cls; return e; };
const add = (parent, ...kids) => { kids.forEach(k => k && parent.append(k)); return parent; };
const LIMITS = { pick: [1, 1], compare: [2, 4], call: [1, 5] };  // how many places each template takes
const TITLES = { pick: 'Top pick', compare: 'Side by side', call: 'Call or check' };

// ---- the rules -------------------------------------------------------------------------------------------------------

// The places of a box, in the order given, or null when anything is missing or wrong: then nothing is drawn.
function boxPlaces(view, doc) {
  const template = view && view.template;
  if (!Object.hasOwn(LIMITS, template) || !doc || doc.id !== view.search_id || !Array.isArray(doc.places) || !Array.isArray(view.places)) return null;
  const [least, most] = LIMITS[template], ids = view.places;
  if (ids.length < least || ids.length > most || new Set(ids).size !== ids.length) return null;
  const found = ids.map(id => doc.places.find(p => p.id === id));
  return found.every(Boolean) ? found : null;
}
function webLink(url) { return typeof url === 'string' && /^https?:\/\//i.test(url) ? url : ''; }
function phoneLink(phone) {
  const digits = String((phone && phone.e164) || '').replace(/[ ()-]/g, '');
  return /^\+?\d{3,}$/.test(digits) ? 'tel:' + digits : '';
}

// ---- the parts -------------------------------------------------------------------------------------------------------

const rated = p => p.rating ? p.rating.toFixed(1) + ' ★' : 'No rating yet';
const reviews = p => `${window.Places.num(p.reviews || 0)} review${p.reviews === 1 ? '' : 's'}`;
const hours = p => (p.live && p.live.text) || 'Hours not listed';
const openClass = p => !p.live || p.live.open === null || p.live.open === undefined ? '' : p.live.open ? 'bx-open' : 'bx-closed';
const distance = p => p.distance_m === null || p.distance_m === undefined ? '' : window.Places.dist(p.distance_m);
const origin = doc => doc.args && doc.args.pin === 'device' ? 'you' : 'the pin';  // a search around the person's own position

function button(href, text, primary) { return href ? window.Places.link(href, text, 'pl-btn' + (primary ? ' primary' : '')) : null; }
function call(p, primary) { const b = button(phoneLink(p.phone), 'Call', primary); if (b) b.title = p.phone.display || ''; return b; }
function showButton(p, show) {
  const b = el('button', 'Show in the list', 'bx-show'); b.type = 'button'; b.setAttribute('aria-label', `Show ${p.name} in the list`);
  b.addEventListener('click', () => show(p, b));
  return b;
}

function pickBox([p], doc, show) {
  const rows = el('dl', undefined, 'bx-rows');
  const row = (label, value, cls) => value && add(rows, add(el('div', undefined, 'bx-row'), el('dt', label), el('dd', value, cls)));
  row('Rating', p.rating ? `${rated(p)} · ${reviews(p)}` : 'No rating yet');
  row('Hours', hours(p), openClass(p));
  row('Distance', distance(p) && `${distance(p)} from ${origin(doc)}`);
  row('Address', p.address || 'No address');
  const phone = call(p, true);
  const acts = add(el('div', undefined, 'bx-acts'), phone, button(webLink(p.directions_url), 'Directions', !phone), button(webLink(p.maps_url), 'View on map'), showButton(p, show));
  return [el('h4', p.name, 'bx-name'), rows, acts];
}

function compareBox(places, doc, show) {
  const columns = el('div', undefined, 'bx-cols'); columns.dataset.n = String(places.length);
  places.forEach(p => {
    const column = add(el('div', undefined, 'bx-col'), el('h4', p.name, 'bx-name'));
    const cell = (label, value) => add(column, add(el('div', undefined, 'bx-cell'), el('span', label), value));
    const phone = phoneLink(p.phone);
    cell('Rating', el('b', rated(p)));
    cell('Reviews', el('b', window.Places.num(p.reviews || 0)));
    cell('Hours', el('b', hours(p), openClass(p)));
    cell('From ' + origin(doc), el('b', distance(p) || 'Not known'));
    cell('Phone', phone ? window.Places.link(phone, p.phone.display || p.phone.e164, 'bx-tel') : el('b', (p.phone && p.phone.display) || 'None listed'));
    add(columns, add(column, showButton(p, show)));
  });
  return [columns];
}

function callBox(places, doc, show) {
  const list = el('ul', undefined, 'bx-list');
  places.forEach((p, i) => {
    const phone = call(p, i === 0), site = button(webLink(p.website), 'Website', i === 0 && !phone);  // one filled button: the first thing to do
    add(list, add(el('li', undefined, 'bx-item'), el('h4', p.name, 'bx-name'), add(el('div', undefined, 'bx-acts'), phone, site, showButton(p, show))));
  });
  return [list];
}

const DRAW = { pick: pickBox, compare: compareBox, call: callBox };

// Draws the box of one `view` event at the end of `under` (the reply it belongs to). `load` is the signed-in fetch and
// `show(doc, placeId, button)` opens the list. Resolves true when a box is on screen, false when nothing was drawn.
async function show(view, under, helpers) {
  if (!view || typeof view.search_id !== 'string') return false;
  const host = el('div', undefined, 'bx-host'); under.append(host);  // its place is taken at once, so a replayed chat keeps its order
  try {
    const r = await helpers.load('/api/searches/' + encodeURIComponent(view.search_id));
    const doc = r.ok ? await r.json() : null, places = boxPlaces(view, doc);
    if (places) {
      const card = el('section', undefined, 'bx bx-' + view.template); card.setAttribute('aria-label', TITLES[view.template]);
      add(card, el('div', TITLES[view.template], 'bx-eyebrow'), ...DRAW[view.template](places, doc, (p, from) => helpers.show(doc, p.id, from)));
      host.append(card); return true;
    }
  } catch (e) { /* the answer stands on its own: no box and no error */ }
  host.remove(); return false;
}
window.Boxes = { show };
})();
