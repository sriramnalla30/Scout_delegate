# Answer views, thinking line, typing car: design and work contract

Date: 2026-11-29. The person approved building this and asked for the work to be split between agents.

## Intent
1. After a follow-up question, the places move to the right and the chat shows the answer on the left.
2. When the answer is finished, a visualization agent may add one ready-made box under it.
3. The answer agent answers according to what the person sees on screen (their sort and filters).
4. In the split view, the agents' steps show as a Claude-style line above the answer.
5. A small car follows the typing cursor and shows the typing speed.

## Non-goals
- No change to how a normal search looks.
- No AI-written HTML. Boxes are fixed templates.
- No new framework or build step. Plain JavaScript, CSS and Python as the app has today.
- No keyword lists or regexes for what a person means. Meaning is decided by a model.

## Approaches considered
- A separate visualization agent called by code after the answer (**chosen**): the answer cannot be spoiled; one small extra model call.
- The answer agent also picks the box: no extra call, but one prompt does two jobs.
- A model writes HTML: rejected (unsafe, uneven, costly).

## File ownership (never edit a file another part owns)
| Part | Owns |
|---|---|
| Car | `static/car.js`, `static/car.css`, `tests/test_car.py` |
| Page | `static/app.js`, `static/places.js`, `static/places.css`, `static/style.css`, `static/index.html`, `static/panel.js`, `static/panel.css`, `static/boxes.js`, `static/boxes.css`, `tests/test_page.py` |
| Server | `app/**`, `prompts/**`, `.env.example`, every other file in `tests/` |
| Checker (last, alone) | may fix anything; also owns `README.md` |

Already wired before the work started: `index.html` loads `panel.css boxes.css car.css` and, deferred, `config.js places.js auth.js panel.js boxes.js app.js car.js`; `app/server.py` serves those six files. `panel.*`, `boxes.*`, `car.*` are stubs.

## Contract between the parts

### C1. Page -> server: what is on screen
Every `POST /api/chat` body (a message, and the answer to a location request) may carry:
```json
"screen": {"<search_id>": ["<place_id>", "..."]}
```
For every search result list currently in the page (thread, side panel or phone sheet): the ids of the places that are visible, in the order the page numbers them (after the person's sort and filters). If a search is listed twice on the page, use the one the person is looking at (the newest, or the one in the panel). A list showing no places is left out. The key is omitted when nothing is listed.

Server: optional and untrusted. At most 10 searches, 200 ids each, ids are strings of at most 200 characters. A bad entry is ignored; it never rejects the message.

### C2. Answer agent follows the screen
`stream_events(..., screen=None)` hands it to the `answer_agent` tool (LangGraph run config, `configurable.screen`), which hands it to `answer(...)`.
- With an order for a search: the visible places are numbered 1..n in that order; places not in it are listed without numbers as hidden by the person's filters; the worked-out facts use the visible numbers.
- Without one (or with no known id in it): "Best overall" order, as today.
- The answer prompt says: numbers match the screen as it is now; give the name with any number; numbers in earlier replies may be from an older order, so go by names.

### C3. Server -> page: the box
After the answer's `message` event and before `done`, at most one:
```json
{"type": "view", "view": {"template": "pick" | "compare" | "call", "search_id": "<id>", "places": ["<place_id>", "..."]}}
```
- Only when the turn's reply is the relayed answer of `answer_agent` with status `answered` that read at least one search.
- `pick`: exactly 1 place. `compare`: 2 to 4. `call`: 1 to 5, each with a phone or a website.
- All ids come from that one stored search. Code checks all of this; anything invalid means no event.
- A failure of the visualization agent (rate limit, bad output, any exception) means no event and no error for the person.

### C4. Visualization agent
`app/visual_agent.py`, prompt `prompts/visual.md` (saved in Langfuse as `visual-agent` like the others). One model call. Input: the question, the finished answer, and for each search the answer read: the visible places as `#n name` plus whether each has a phone and a website. Output through a typed tool or structured output: template (or none), search number, place numbers. Code turns numbers into ids. The model comes from `VISUAL_MODEL`; default to a smaller Groq model if real test calls show it works reliably, else `LLM_MODEL`. Uses the backup key like the other agents. Traced in the same Langfuse trace, model call named `Visualization agent: model call`.

When to choose what (for the prompt): `pick` when the answer points to one place; `compare` when it weighs 2 to 4 places; `call` when the results do not hold what was asked and the person should call or check a website; none when no box adds anything (counts, "what did I ask?", refusals).

## Page behaviour

### P1. Split view
| What happens | Screen |
|---|---|
| New search | One column, places inline in the chat (as today) |
| `tool_result` of `answer_agent` with `status: "answered"` and non-empty `searches`, and at least one of those lists is on the page | Split: those lists move to a right panel; a small button stays where each was ("20 places · <query>") |
| Answer from the chat only, failed, or gone | No change |
| `tool_call` of `scout_agent` (a new search starts) | Back to one column; lists return to their places |
| Close button on the panel | One column; the small button opens it again; the next answer that reads a search opens it again |
| New chat, opening another chat | Reset; reopening a saved chat rebuilds the same screen from its events |
| Width 900px or less | No split; the small button (added when the answer reads a search) opens the list as a full-screen sheet with a close button |

Move the existing DOM node, so sort, filters and opened details survive. Two searches read: tabs in the panel. The panel scrolls on its own. Place numbering stays as it is today (renumbered by sort).

### P2. Thinking line (only in split view)
- One column: the right-hand card "What the agents did" stays exactly as today.
- Split: the card is gone. Each turn shows one grey line above its reply. While working: the latest step title, a small moving dot and a chevron. When done: "Checked your saved places" (or "Worked out a reply" when no search was read) and a chevron. Clicking opens a bordered box with one row per step (title and detail). It is a real button with `aria-expanded`. Use the steps the page already records; no new server data.
- The turn during which the split happens gets the line, with the steps so far.

### P3. Boxes (`window.Boxes`)
A `view` event is handled after the answer has finished typing (the event queue already does this; show no typing dots before it). The page loads `GET /api/searches/<search_id>` and draws a fixed template under the answer; if the search or the ids are missing, nothing is drawn.
- `pick`: name, rating and reviews, open/closed text, distance and address; Call (if phone), Directions, View on map, "Show in the list".
- `compare`: one column per place: rating, reviews, open/closed, distance, phone; "Show in the list".
- `call`: one row per place: name, Call button and/or Website link; "Show in the list".

Boxes show names, never place numbers (numbers change with sorting). "Show in the list" opens the list if needed and scrolls to and flashes that card, clearing filters that hide it. Text from results is set with `textContent`; links only `http(s)` and `tel:`. Calm layout in the spirit of a clean action card: white card, soft border, one primary button. Use the app's existing colours and fonts.

### P4. Typing car
- Our own small SVG car facing right (system vehicle emojis face left), wheels turn while typing.
- Sits just above the cursor of `#input` and follows it, also on new lines; never covers the letters; stays inside the message box width.
- Beside it the speed, like `44` with a small raised `wpm`.
- Speed: characters typed in the last 5 seconds / 5, per minute (5 characters = 1 word); shown after at least 5 characters and 1 second; pasted, dropped or auto-replaced text is not counted; phone keyboards that type by composition are counted by the characters added.
- Stops after 1.5 s without typing; fades after 3 s; hidden when the box is empty.
- On send the page fires `document.dispatchEvent(new CustomEvent('scout:sent'))` (the Page part adds this in `send()` once the message is accepted, only for typed messages and example chips). The car drives fast to the Send button (about half a second) and disappears. Sending is never delayed.
- `prefers-reduced-motion`: no wheel spin or driving; the still car and the number only.
- A small on/off button by the message box, remembered in `localStorage` (`scout.car`). The car and number are `aria-hidden` and ignore pointer events. Nothing about typing is stored or sent.

## Words on screen
Plain, short, simple English.

## Checks
- Offline tests: `.venv\Scripts\python.exe -m unittest discover -s tests` (321 tests passed before this work). `tests/test_answer.py` runs `explainCall`, `explainAnswer`, `handle` and `short` of `static/app.js` in node with only `think` and `answeredDevice` provided: keep their `function name(` form, and guard any new global used inside the paths it runs (for example `typeof Panel !== 'undefined'`).
- Run the app only with `LANGFUSE_TRACING=false` (otherwise new prompt versions are saved to the shared Langfuse project), on a port other than 8000 and 8100, with a temporary `SCOUT_DATA_DIR`.
- No commits, no pushes (this branch deploys when pushed).
