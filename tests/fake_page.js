// A pretend page and server, just enough to run the whole of static/app.js in node and to act like a person using it:
// type, start a new chat, open an older one, rename or delete it, sign out. Used by tests/test_chats.py. The test decides
// when each piece of a reply arrives.
class El {
  constructor(tag = 'div', text = '') { Object.assign(this, { tagName: tag, children: [], parent: null, listeners: {}, attributes: {}, own: text, value: '', hidden: false, disabled: false, className: '', dataset: {}, style: {}, title: '', scrollHeight: 0, inert: false }); }
  get classList() {
    const names = () => this.className.split(/\s+/).filter(Boolean);
    const set = list => { this.className = [...new Set(list)].join(' '); };
    return { add: (...c) => set([...names(), ...c]), remove: (...c) => set(names().filter(n => !c.includes(n))), contains: c => names().includes(c),
      toggle: (c, on) => { const want = on === undefined ? !names().includes(c) : !!on; set(want ? [...names(), c] : names().filter(n => n !== c)); return want; } };
  }
  adopt(node) { const kid = typeof node === 'string' ? new El('#text', node) : node; kid.remove(); kid.parent = this; return kid; }
  append(...kids) { kids.forEach(k => this.children.push(this.adopt(k))); }
  replaceChildren(...kids) { this.children.forEach(c => { c.parent = null; }); this.children = []; this.own = ''; this.append(...kids); }
  remove() { if (this.parent) { this.parent.children = this.parent.children.filter(c => c !== this); this.parent = null; } }
  at(node, offset) { if (!this.parent) return; const p = this.parent, kid = p.adopt(node); p.children.splice(p.children.indexOf(this) + offset, 0, kid); }
  before(node) { this.at(node, 0); }
  after(node) { this.at(node, 1); }
  replaceWith(node) { this.before(node); this.remove(); }
  get textContent() { return this.own + this.children.map(c => c.textContent).join(''); }
  set textContent(v) { this.children = []; this.own = String(v); }
  set innerHTML(v) { this.children = []; this.own = ''; }
  matches(selector) { const [tag, ...classes] = selector.split('.'); return (!tag || this.tagName === tag) && classes.every(c => this.classList.contains(c)); }
  querySelectorAll(selector) { return this.children.flatMap(c => [...(c.matches(selector) ? [c] : []), ...c.querySelectorAll(selector)]); }
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
  contains(node) { return node === this || this.children.some(c => c.contains(node)); }
  addEventListener(type, fn) { (this.listeners[type] = this.listeners[type] || []).push(fn); }
  fire(type, extra = {}) { (this.listeners[type] || []).forEach(fn => fn({ preventDefault() {}, target: this, ...extra })); }
  click() { this.fire('click', { detail: 1 }); }
  setAttribute(k, v) { this.attributes[k] = String(v); }
  getAttribute(k) { return this.attributes[k]; }
  removeAttribute(k) { delete this.attributes[k]; }
  focus() {} select() {} scrollIntoView() {}
}

const found = {};
const document = { body: new El('body'), documentElement: new El('html'), activeElement: null,
  querySelector: s => (found[s] = found[s] || new El()), querySelectorAll: () => [], createElement: tag => new El(tag), createTextNode: text => new El('#text', text),
  addEventListener() {}, dispatchEvent() {} };
let ids = 0;
for (const [name, value] of Object.entries({ document, window: globalThis,
  crypto: { randomUUID: () => 'chat' + String(++ids).padStart(8, '0') },
  navigator: { geolocation: { getCurrentPosition: ok => setTimeout(() => ok({ coords: { latitude: 17.4, longitude: 78.3, accuracy: 20 } }), 5) } },
  matchMedia: query => ({ matches: query.includes('reduced-motion'), addEventListener() {} }), scrollTo() {} })) {
  Object.defineProperty(globalThis, name, { value, configurable: true, writable: true });
}

// ---- the server: one history per account; the test sends each reply piece by piece
const server = { account: 'first', saved: {}, puts: [], streams: [], waiting: {} };
const history = () => (server.saved[server.account] = server.saved[server.account] || {});
const reply = (data, status = 200) => ({ ok: status === 200, status, json: async () => JSON.parse(JSON.stringify(data)) });
function openStream(body) {
  const chunks = [], waiting = [];
  const give = chunk => (waiting.length ? waiting.shift()(chunk) : chunks.push(chunk));
  server.streams.push({ body, push: (...events) => events.forEach(e => give({ done: false, value: new TextEncoder().encode(`data: ${JSON.stringify(e)}\n\n`) })), end: () => give({ done: true }) });
  return { ok: true, status: 200, body: { getReader: () => ({ read: () => new Promise(r => (chunks.length ? r(chunks.shift()) : waiting.push(r))) }) } };
}
const Auth = {
  init(callbacks) { Auth.callbacks = callbacks; },
  logout() {},
  async fetch(path, options = {}) {
    const method = options.method || 'GET', body = options.body ? JSON.parse(options.body) : null, id = path.split('/')[3];
    if (path === '/api/chat') return openStream(body);
    if (path.startsWith('/api/thread/')) return reply({ exists: true, waiting: !!server.waiting[path.split('/')[3]] });
    if (path === '/api/chats') return reply(Object.entries(history()).map(([chat, c]) => ({ id: chat, title: c.title, updated: c.updated })));
    if (method === 'PUT') { history()[id] = body; server.puts.push({ account: server.account, id, body }); return reply({ ok: true }); }
    if (method === 'DELETE') { delete history()[id]; return reply({ ok: true }); }
    return history()[id] ? reply({ id, ...history()[id] }) : reply({ error: 'Chat not found.' }, 404);
  },
};

// ---- the person
const settle = () => new Promise(r => setTimeout(r, 60));
const $$ = s => document.querySelector(s);
const person = {
  async types(text) { $$('#input').value = text; $$('#composer').fire('submit'); await settle(); },
  async newChat() { $$('#new-chat').click(); await settle(); },
  row(chat) { return $$('#hist').children.find(r => r.children[0] && r.children[0].title === 'Session ID: ' + chat); },
  async opens(chat) { person.row(chat).children[0].click(); await settle(); },
  async deletes(chat) { person.row(chat).children[2].click(); await settle(); },
  async renames(chat, name) { const row = person.row(chat); row.children[1].click(); const box = row.children[0]; box.value = name; box.fire('keydown', { key: 'Enter' }); await settle(); },
  async signsInAs(account) { server.account = account; Auth.callbacks.onSignIn({ name: account, email: account + '@example.test', methods: ['password'], created: 0 }); await settle(); },
  async signsOut() { Auth.callbacks.onSignOut(); await settle(); },
};
const arrives = async (stream, ...events) => { server.streams[stream].push(...events); await settle(); };
const ends = async stream => { server.streams[stream].end(); await settle(); };
const page = () => ({ text: $$('#thread').textContent, sendOff: !!$$('#send').disabled });
const typed = chat => (history()[chat] ? history()[chat].log.filter(e => e.u !== undefined).map(e => e.u) : null);
const said = chat => (history()[chat] ? history()[chat].log.filter(e => e.ev && (e.ev.text || e.ev.question)).map(e => e.ev.text || e.ev.question) : null);
