// The typing car: a small car that rides on the top edge of the message box, above the text cursor, and shows the typing speed.
// Nothing about typing is stored or sent. The one thing kept is whether the car is switched on (localStorage, "scout.car").
(() => {
// Words per minute (5 characters = 1 word). `strokes` is a list of [time in ms, characters added], oldest first. The speed is what
// was typed in the last 5 seconds over that time (over the time since this run of typing began, if that is shorter). A pause of more
// than 3 seconds starts a new run. null until the run has 5 characters and is 1 second old.
function typingSpeed(strokes, now) {
  const WINDOW = 5000, PAUSE = 3000;
  let first = strokes.length, next = now;
  while (first > 0 && next - strokes[first - 1][0] <= PAUSE) next = strokes[--first][0];
  while (first < strokes.length && !strokes[first][1]) first++;  // erasing does not start the clock
  const run = strokes.slice(first);
  if (!run.length || now - run[0][0] < 1000 || run.reduce((sum, s) => sum + s[1], 0) < 5) return null;
  const from = Math.max(run[0][0], now - WINDOW);  // what arrived at the starting moment only starts the clock
  const typed = run.reduce((sum, s) => sum + (s[0] > from ? s[1] : 0), 0);
  return typed ? Math.round((typed / 5) / ((now - from) / 60000)) : null;
}

// How many characters one input event typed: a number (0 for erasing), or null when it was not typing (paste, drop, autocorrect,
// undo, cut, dictation). `type` and `data` come from the event; `before` and `after` are the length of the box around it.
function typedCount(type, data, before, after) {
  if (type === 'insertLineBreak' || type === 'insertParagraph') return 1;
  if (type === 'insertText' || type === 'insertCompositionText') {
    // A composing keyboard (most phones) sends the whole word every time, so there only the growth of the box counts.
    const added = type === 'insertText' && data ? Array.from(data).length : Math.max(0, after - before);
    return added <= 24 ? added : null;  // more at once than any word: a keyboard's clipboard button, or dictation
  }
  return String(type).startsWith('delete') && type !== 'deleteByCut' && type !== 'deleteByDrag' ? 0 : null;
}

const input = document.getElementById('input'), box = document.getElementById('composer'), send = document.getElementById('send');
if (!input || !box || !send) return;

const KEY = 'scout.car';
const STOP_MS = 1500, FADE_MS = 3000;  // after the last key: the wheels stop, then the car fades
const READ_MS = 250, SETTLE_MS = 400, ROLL_MS = 220;  // the speed: read this often, held this long after the last key, rolled this fast
const WIDTH = 38, HEIGHT = 20, EDGE = 15;  // the car's size, and how close it may come to the sides (room for its speed lines)
const calm = window.matchMedia ? matchMedia('(prefers-reduced-motion: reduce)') : { matches: false };

const wheel = x => `<g class="tc-wheel"><circle cx="${x}" cy="15.8" r="4.2" fill="#334155" stroke="#fff"/><circle cx="${x}" cy="15.8" r="1.5" fill="#e2e8f0"/>`
  + `<path d="M${x} 12.9v5.8M${x - 2.9} 15.8h5.8" stroke="#e2e8f0" stroke-width=".8"/></g>`;
// Our own drawing, facing right (the system's car emojis face left). Fixed text only: nothing typed is ever put in here.
const CAR = '<span class="tc-lines"><i></i><i></i><i></i></span>'
  + `<svg class="tc-car" width="${WIDTH}" height="${HEIGHT}" viewBox="0 0 38 20">`
  + '<path class="tc-flame" d="M2.5 11.6C0 10.4-3 12.2-6 12.4c2.6 .6 4.6 2.8 8.5 2z" fill="#f59e0b"/>'
  + '<g class="tc-body"><path fill="#18aa7e" stroke="#0b7656" stroke-width=".8" stroke-linejoin="round" d="M1.6 15.4V10.8q0-2 2-2.4l4-.8 4.2-4.6Q13 1.8 14.8 1.8h8q1.8 0 3 1.4l4 4.7 4.6 1q2.2.6 2.2 2.8v3.7q0 1-1 1H2.6q-1 0-1-1z"/>'
  + '<path fill="#d0fae5" d="M10.2 7.8l3.4-3.7q.5-.5 1.3-.5h3.4v4.2zM19.8 3.6h3q.9 0 1.5.7l2.9 3.5h-7.4z"/>'
  + '<rect x="34.1" y="10.4" width="2.6" height="2.2" rx="1" fill="#fde68a"/><rect x="2" y="10.2" width="1.7" height="2.6" rx=".7" fill="#fb7185"/></g>'
  + wheel(9.5) + wheel(28.5) + '</svg>'
  + '<span class="tc-speed"><b></b><sup>wpm</sup></span>';
const ICON = '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
  + '<path d="M5 16.5H3v-5l2.8-.8L9 7h6l3.5 3.8 2.5.8v4.9h-2.2M9.4 16.5h5.2"/><circle cx="7.2" cy="16.5" r="2.2"/><circle cx="16.8" cy="16.5" r="2.2"/>'
  + '<path class="tc-slash" d="M4 3.5l16 17"/></svg>';

// The car lives in a clipped layer over the message box, so wherever it is it can never widen the page or bring up a scrollbar.
const road = document.createElement('div'); road.className = 'tc-road'; road.setAttribute('aria-hidden', 'true');
const car = document.createElement('div'); car.className = 'typecar'; car.dataset.gear = '1'; car.innerHTML = CAR;
road.append(car); box.append(road);
const body = car.querySelector('.tc-body'), tag = car.querySelector('.tc-speed'), number = tag.querySelector('b');
// The usual way to find the text cursor in a textarea: a hidden copy that wraps the same way, with a mark where the cursor is.
const mirror = document.createElement('div'); mirror.className = 'tc-mirror'; mirror.setAttribute('aria-hidden', 'true'); document.body.append(mirror);
const COPIED = ['direction', 'fontFamily', 'fontSize', 'fontStyle', 'fontWeight', 'fontStretch', 'fontVariant', 'letterSpacing', 'wordSpacing', 'lineHeight',
  'textTransform', 'textIndent', 'textAlign', 'tabSize', 'paddingTop', 'paddingRight', 'paddingBottom', 'paddingLeft', 'wordBreak', 'overflowWrap'];

let on = true; try { on = localStorage.getItem(KEY) !== 'off'; } catch (e) { /* storage blocked: on for this visit */ }
let strokes = [], lastKey = -Infinity, before = null;
let shown = false, frameId = 0, x = EDGE, flipped = false, measured = '', caret = 0;
let speed = null, rolling = 0, rollFrom = 0, rollStart = 0, lastRead = 0, lastPuff = 0;
let trip = 0, drive = null;  // the drive to the Send button

// How far the text cursor is from the left side of the textarea.
function caretOffset(at) {
  const style = getComputedStyle(input);
  COPIED.forEach(p => { mirror.style[p] = style[p]; });
  mirror.style.width = input.clientWidth + 'px';  // without the scrollbar a long message has
  const mark = document.createElement('span'); mark.textContent = input.value.slice(at) || '​';
  mirror.replaceChildren(input.value.slice(0, at), mark);
  const left = mark.offsetLeft;
  mirror.replaceChildren();  // no copy of what was typed is left lying around
  return left - input.scrollLeft;
}
// Put the car above the cursor, inside the width of the box, with the number on the side where it fits.
function place() {
  const at = input.selectionDirection === 'backward' ? input.selectionStart : input.selectionEnd;
  const key = `${at}:${input.clientWidth}:${input.value}`;
  if (key !== measured) { measured = key; caret = caretOffset(at); }
  const room = box.clientWidth;
  x = Math.round(Math.max(EDGE, Math.min(input.offsetLeft + caret - WIDTH / 2, room - WIDTH - EDGE)));
  const need = tag.offsetWidth + 14, ahead = room - x - WIDTH;
  if (ahead < need) flipped = true; else if (ahead > need + 28) flipped = false;  // the gap between the two stops it flickering
  car.classList.toggle('flip', flipped);
  const to = `translateX(${x}px)`; if (car.style.transform !== to) car.style.transform = to;
}
function show() {
  if (shown) return;
  shown = true; speed = null; flipped = false; measured = '';
  car.classList.add('jump'); car.classList.remove('has-speed'); setGear(1);
  place(); void car.offsetWidth;  // there at once: it does not slide over from where it was last
  car.classList.remove('jump'); car.classList.add('shown');
}
// Take the car off the screen: fading, or at once.
function hide(atOnce) {
  shown = false; cancelAnimationFrame(frameId); cancelAnimationFrame(trip); frameId = trip = 0; measured = '';
  car.classList.toggle('jump', !!atOnce); car.classList.remove('shown', 'driving', 'away');
  if (drive) { drive.onfinish = null; drive.cancel(); drive = null; }
}
function setGear(gear) {
  const was = Number(car.dataset.gear); if (gear === was) return;
  car.dataset.gear = String(gear);
  if (gear > was && !calm.matches) tag.animate([{ scale: '1' }, { scale: '1.18' }, { scale: '1' }], { duration: 260, easing: 'ease-out' });
}
// A new reading of the speed. The gears (slow, quick, flying) drop a little lower than they rise, so they do not flutter.
function read(value, now) {
  if (value === null) { speed = null; car.classList.remove('has-speed'); setGear(1); return; }
  if (speed === null || calm.matches) { rolling = value; number.textContent = value; }
  rollFrom = rolling; rollStart = now; speed = value; car.classList.add('has-speed');
  const gear = Number(car.dataset.gear);
  setGear(value >= (gear >= 3 ? 60 : 65) ? 3 : value >= (gear >= 2 ? 30 : 35) ? 2 : 1);
}
function roll(now) {  // the number counts up or down to the new reading instead of jumping
  if (speed === null || rolling === speed) return;
  rolling = Math.round(rollFrom + (speed - rollFrom) * Math.min(1, (now - rollStart) / ROLL_MS));
  number.textContent = rolling;
}
// While the car is on screen, every frame: the box may have scrolled, resized, grown or been emptied by the page without a key press.
function frame() {
  frameId = 0;
  if (!shown) return;
  const now = performance.now(), idle = now - lastKey;
  if (!input.value) { strokes = []; hide(); return; }
  if (idle >= FADE_MS) { hide(); return; }
  if (idle >= STOP_MS) car.classList.remove('driving');
  // Soon after the last key the number is left as it is: a person who stops should see the speed they reached, not watch it sink.
  else if (now - lastRead >= READ_MS && (speed === null || idle < SETTLE_MS)) { lastRead = now; read(typingSpeed(strokes, now), now); }
  roll(now); place();
  frameId = requestAnimationFrame(frame);
}
function bounce(now) {  // one small hop and a puff of dust for a key
  if (calm.matches) return;
  body.animate([{ transform: 'translateY(0)' }, { transform: 'translateY(-1.6px)' }, { transform: 'translateY(0)' }], { duration: 140, easing: 'ease-out' });
  if (now - lastPuff < 170) return;
  lastPuff = now;
  const puff = document.createElement('i'); puff.className = 'tc-puff'; car.append(puff);
  puff.animate([{ opacity: .9, transform: 'translate(0,0) scale(.6)' }, { opacity: 0, transform: 'translate(-9px,-5px) scale(1.5)' }], { duration: 420, easing: 'ease-out' })
    .onfinish = () => puff.remove();
}

input.addEventListener('beforeinput', () => { before = input.value.length; });
input.addEventListener('input', e => {
  const length = input.value.length, count = typedCount(e.inputType, e.data, before === null ? length : before, length);
  before = null;
  if (!on) return;
  const away = car.classList.contains('away');
  if (!length) { if (!away) hide(); return; }
  if (count === null) { if (shown) place(); return; }
  if (away) hide(true);  // the next message is being typed while the car is still on its way
  const now = performance.now(); lastKey = now;
  strokes.push([now, count]); while (now - strokes[0][0] > 60000) strokes.shift();
  show(); place(); car.classList.add('driving'); bounce(now);
  if (!frameId) { lastRead = 0; frameId = requestAnimationFrame(frame); }
});

// The page says a message was sent: the car dashes to the Send button and is gone. Nothing waits for it.
document.addEventListener('scout:sent', () => {
  strokes = []; lastKey = -Infinity;
  if (!on || calm.matches) { hide(true); return; }
  if (car.classList.contains('away')) hide(true);
  show();  // an example chip, or a message sent after a long think: the car appears at the cursor first
  const start = x;
  cancelAnimationFrame(frameId); frameId = 0; shown = false;
  car.classList.add('driving', 'away'); setGear(3);
  cancelAnimationFrame(trip);
  trip = requestAnimationFrame(() => {  // one frame later the box has shrunk back to one line
    const b = box.getBoundingClientRect(), s = send.getBoundingClientRect();
    const endX = s.left - b.left - box.clientLeft + (s.width - WIDTH) / 2, endY = s.top - b.top - box.clientTop + (s.height + HEIGHT) / 2;
    drive = car.animate([
      { transform: `translate(${start}px,0px) rotate(0deg) scale(1)`, opacity: 1 },
      { transform: `translate(${start + (endX - start) * .75}px,0px) rotate(3deg) scale(1)`, opacity: 1, offset: .6 },
      { transform: `translate(${endX}px,${endY}px) rotate(24deg) scale(.45)`, opacity: 0 }
    ], { duration: 520, easing: 'cubic-bezier(.45,.05,.8,.6)', fill: 'forwards' });
    drive.onfinish = () => hide(true);
  });
});

// The on/off button, next to Send.
const toggle = document.createElement('button'); toggle.type = 'button'; toggle.className = 'tc-toggle'; toggle.innerHTML = ICON; toggle.setAttribute('aria-label', 'Typing car');
function paintToggle() {
  toggle.setAttribute('aria-pressed', String(on)); toggle.title = on ? 'Typing car is on. Click to turn it off.' : 'Typing car is off. Click to turn it on.';
  document.body.classList.toggle('typecar-on', on);
}
toggle.addEventListener('mousedown', e => e.preventDefault());  // the cursor (and a phone's keyboard) stays in the message box
toggle.addEventListener('click', () => {
  on = !on;
  try { localStorage.setItem(KEY, on ? 'on' : 'off'); } catch (e) { /* not remembered */ }
  if (!on) { strokes = []; lastKey = -Infinity; hide(true); }
  paintToggle();
});
paintToggle(); send.before(toggle);
})();
