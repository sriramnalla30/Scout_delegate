// How an agent's reply is shown. The reply is meant to be plain text, but a model still adds a little markdown now and then: a dash
// before each line of a list, **bold** words, a # before a heading or a place number. Shown as it is, those marks look like stray
// symbols in the middle of normal words. Here they become what they stand for: real lists, bold words, a small number badge.
// This is formatting only: it never decides what a reply means, and nothing in a reply is ever read as page code, because every
// word goes in as a text node.
(() => {
const BULLET = /^\s*[-*•‣▪–—]\s+(?=\S)/;  // a dash, star or dot and a space: "-5 degrees" and "Pan-Asian" are not bullets
const NUMBER = /^\s*\d{1,2}[.)]\s+(?=\S)/;
const HEADING = /^\s*#{1,6}\s+(?=\S)/;
const RULE = /^\s*(?:[-*_]\s*){3,}$/;
const QUOTE = /^\s*>\s?/;
const BOLD = /(\*\*|__)(\S(?:.*?\S)?)\1/;
const ITALIC = /(^|[^*\w])\*(\S(?:[^*]*?\S)?)\*(?![*\w])/;
const RANK = /^#(\d{1,3})(?!\w)\s*/;  // "#16": the number a place has on the screen

// One line of words as runs: { text } plus bold, italic or rank when it is one. Marks that never closed are dropped.
function inline(raw) {
  const out = [], add = (text, kind) => { if (text) out.push(kind ? { text, [kind]: true } : { text }); };
  const plain = (s, kind) => { s = s.replace(/\*\*+|__+/g, ''); if (kind) add(s, kind); else add(s); };
  const italics = s => {
    for (let m; (m = ITALIC.exec(s));) { plain(s.slice(0, m.index) + m[1]); add(m[2], 'italic'); s = s.slice(m.index + m[0].length); }
    plain(s);
  };
  let s = raw.replace(/`/g, '').trim();
  const rank = RANK.exec(s);
  if (rank) { add(rank[1], 'rank'); s = s.slice(rank[0].length); }
  for (let m; (m = BOLD.exec(s));) { italics(s.slice(0, m.index)); add(m[2], 'bold'); s = s.slice(m.index + m[0].length); }
  italics(s);
  return out.reduce((all, run) => {  // neighbouring plain runs are one run
    const last = all[all.length - 1];
    if (last && Object.keys(last).length === 1 && Object.keys(run).length === 1) last.text += run.text; else all.push(run);
    return all;
  }, []);
}

// The reply as blocks: { kind: 'p', lines: [runs] } or { kind: 'ul' | 'ol', items: [runs] }.
function blocks(reply) {
  const out = []; let open = null;
  const line = runs => { if (!open || open.kind !== 'p') out.push(open = { kind: 'p', lines: [] }); open.lines.push(runs); };
  const item = (kind, runs) => { if (!open || open.kind !== kind) out.push(open = { kind, items: [] }); open.items.push(runs); };
  String(reply == null ? '' : reply).split(/\r?\n/).forEach(raw => {
    const text = raw.replace(/\s+$/, '');
    if (!text.trim()) { open = null; return; }
    if (RULE.test(text) || (text.includes('|') && /^\s*\|?[\s:|-]*-[\s:|-]*\|?\s*$/.test(text))) return;  // a line or a table's header rule
    if (/^\s*\|/.test(text)) return line(inline(text.trim().replace(/^\|\s*|\s*\|$/g, '').split('|').map(c => c.trim()).filter(Boolean).join(' · ')));
    if (HEADING.test(text)) return line(inline(text.replace(HEADING, '')).map(run => ({ ...run, bold: true })));
    if (BULLET.test(text)) return item('ul', inline(text.replace(BULLET, '')));
    if (NUMBER.test(text)) return item('ol', inline(text.replace(NUMBER, '')));
    line(inline(text.replace(QUOTE, '')));
  });
  return out.filter(b => (b.lines || b.items).some(runs => runs.length));
}

// ---- drawing ---------------------------------------------------------------------------------------------------------

const make = (tag, cls) => { const e = document.createElement(tag); if (cls) e.className = cls; return e; };
function nodes(runs) {
  return runs.map(run => {
    const word = document.createTextNode(run.text);
    const wrapper = run.rank ? make('span', 'rk') : run.bold ? make('strong') : run.italic ? make('em') : null;
    if (!wrapper) return word;
    wrapper.append(word); return wrapper;
  });
}
// Puts the reply into `target`, replacing what is there.
function render(target, reply) {
  target.replaceChildren(...blocks(reply).map(block => {
    if (block.kind === 'p') {
      const p = make('p');
      block.lines.forEach((runs, i) => { if (i) p.append(make('br')); p.append(...nodes(runs)); });
      return p;
    }
    const list = make(block.kind);
    block.items.forEach(runs => { const li = make('li', runs[0] && runs[0].rank ? 'ranked' : ''); li.append(...nodes(runs)); list.append(li); });
    return list;
  }));
}
// Writes the reply out a few letters at a time, like someone typing. The finished page is built first and its words are shown
// gradually, so a mark such as ** is never on screen, not even for a moment. Resolves when the last letter is shown.
function type(target, reply, { step = 1, ms = 22, tick = () => {} } = {}) {
  render(target, reply);
  const words = [], walker = document.createTreeWalker(target, NodeFilter.SHOW_TEXT);
  for (let n; (n = walker.nextNode());) words.push(n);
  const full = words.map(n => n.data), total = full.reduce((sum, s) => sum + s.length, 0), parts = [...target.querySelectorAll('p, li')];
  const show = upto => {
    let left = upto;
    words.forEach((n, k) => { n.data = full[k].slice(0, Math.max(0, Math.min(full[k].length, left))); left -= full[k].length; });
    parts.forEach(part => { part.hidden = !part.textContent.length; });  // a line or item shows when its first letter does
  };
  return new Promise(done => {
    let i = 0; show(0);
    const timer = setInterval(() => { i = Math.min(total, i + step); show(i); tick(); if (i >= total) { clearInterval(timer); done(); } }, ms);
  });
}

window.Reply = { blocks, render, type };
})();
