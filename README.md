# Scout: a coordinator agent for place search

A small LangGraph system that shows how one coordinator agent keeps control of a flow using tools and two sub-agents (scout and answer), running on Groq. A third small agent, outside that flow, picks the box shown under an answer.

```
you ──> Coordinator (system prompt in prompts/coordinator.md)
          ├── ask_user(question)     tool · human-in-the-loop: pauses the graph until you answer
          ├── ask_browser()          tool · pauses the graph and asks your browser for your position ("near me")
          ├── scout_agent(request)   sub-agent used as a tool (prompts/scout.md)
          │     ├── geocode(place)       tool · searches Google Maps in a headless browser, no key
          │     └── search_places(...)   tool · the gosom Google Maps scraper (gmaps binary, fast mode)
          └── answer_agent(question, search_ids)   sub-agent used as a tool (prompts/answer.md), one model call, no tools

after an answer ──> Visualization agent (prompts/visual.md), called by code, one model call: a ready-made box or none
```

The coordinator decides what to call next from its system prompt:

1. The **scout agent** decides what the search needs: a **business type** and a place, which is an **area and a city**, or, for a "near me" request, the person's own position. The coordinator never decides that.
2. If something is missing, the scout says so. For a detail in words the coordinator calls `ask_user` and the run **pauses** (LangGraph `interrupt`). Your answer resumes the same run.
3. When the place is named, the scout calls `geocode` for the area, then runs the Google Maps search (`search_places`) with that pin.
4. For "near me" the scout (an AI reading the request, not a word list) reports `missing ["location"]`. The coordinator calls `ask_browser`, the page asks the browser for the position (the person taps Allow), and the scout is told one line: `DEVICE LOCATION: available`, `not available`, or nothing yet. See "Near me" below.
5. The full results are stored by search id and never pass through the coordinator. The scout agent reports only the count and the best few; the coordinator tells the person in two sentences, and the chat page loads the stored results and shows every place with all its data (see "The search step" below).
6. A question about places already found, or about the chat itself, goes to the **answer agent** instead of a new search. See "The answer agent" below.
7. After such an answer, the code asks the **visualization agent** whether one ready-made box under it would help. The coordinator is not involved. See "The box under an answer" below.

## Run

```powershell
cd D:\AI_Projects\Search_Agent_2\Place_Discover_Negotiating-AGENT
.\.venv\Scripts\python.exe -m app.server      # web UI at http://127.0.0.1:8000
.\.venv\Scripts\python.exe cli.py             # or talk to it in the terminal
```

Everyone signs in (email and password, or Google), and each account sees only its own chats. For a laptop, list accounts in `.env` (`SEED_USERS=email:password;email:password`, see `.env.example`); `docs/DEPLOYMENT.md` has the Google setup.

The app reads only the keys it needs from `.env` (`GROQ_API_KEY` and the three `LANGFUSE_*` values) and does not export the rest of the file, so other tracing keys stored there (LangSmith) are not switched on by it. Override the model with `LLM_MODEL` (default `openai/gpt-oss-120b`) and `LLM_REASONING_EFFORT` (default `low`). `VISUAL_MODEL` chooses another Groq model for the visualization agent only; left out, it is `LLM_MODEL`. It is sent the same reasoning effort, so it must be a model that accepts that setting (the smaller `openai/gpt-oss-20b` does, but in trials it showed a box where none belongs).

## Langfuse

With `LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY` set (see `.env.example`), every conversation turn is traced to Langfuse:

- **Traces:** one trace per turn, named like "Turn 2 (answer): Indiranagar", with the coordinator's model calls, the `scout_agent` tool, the scout sub-agent nested inside it, and its `geocode` calls, each with model and token usage. Turns of one chat share a Langfuse session (the chat's thread id). A retried model call shows up as an extra generation.
- **Prompts:** at startup `prompts/coordinator.md`, `prompts/scout.md`, `prompts/answer.md` and `prompts/visual.md` are saved as `coordinator`, `scout-agent`, `answer-agent` and `visual-agent`, label `production`. A new version is created only when the file text changed. The files stay the source of truth. Each trace records the prompt versions in its metadata.
- **Environment:** every trace carries a Langfuse environment (and the same word as a tag): `development` on a laptop, `production` on the deployed API (the Dockerfile sets `LANGFUSE_TRACING_ENVIRONMENT=production`). Filter Traces or Sessions by Environment in Langfuse to see only one of them. The prompts' `production` label is a different thing: it is the prompt version the app reads.
- **Off switch:** `LANGFUSE_TRACING=false`. If Langfuse is unreachable the app runs the same and just skips tracing.

## Where things are

| File | What it is |
|---|---|
| `prompts/coordinator.md`, `prompts/scout.md`, `prompts/answer.md`, `prompts/visual.md` | The system prompts. Edit these to change behaviour; no code change needed. |
| `app/coordinator.py` | The coordinator agent, the pause/resume logic and the event stream. |
| `app/tools.py` | `ask_user`, `ask_browser`, `geocode`, `search_places`, `scout_agent`, `answer_agent`. |
| `app/answer_agent.py` | The answer sub-agent, which of this chat's searches it may read, and `RelayAnswer`, which hands its answer to the person as written. |
| `app/answer_data.py`, `app/chat_results.py` | A saved search written as text for the answer agent; the searches and words a chat holds. Pure functions. |
| `app/screen.py` | What the person's page shows (the `screen` field of a message), checked and cut to size. |
| `app/visual_agent.py` | The visualization agent: picks the box under an answer, checks its choice, and gives up after 6 seconds. |
| `app/location.py` | The device position for one request: checked, rounded to about 110 m, held in memory only, in one of three states (held, could not be read, not asked). |
| `app/scout_agent.py` | The scout sub-agent, its `Report` output schema, and `complete()`, the code check on a ready report. |
| `app/auth.py` | Accounts and sign-in: email and password, Google, session tokens, who owns which chat, the laptop's seed accounts. |
| `app/access.py` | Who may call the API: other sites, the signed-in account, message and sign-in limits. |
| `app/gmaps.py` | Runs the scraper binary (the only file that knows about it). |
| `app/places.py` | The place model: scraper record to place, scores, opening hours, phone kinds, summary, data coverage. Pure functions. |
| `app/searches.py` | Stored searches (one JSON file each in `data/searches/`), reuse of recent identical searches, and `perform()`. |
| `static/places.js`, `static/places.css` | The results view: summary, picks, sort and filters, one card per place, CSV and JSON download. It also says which places are on screen, in numbered order. |
| `static/panel.js`, `static/panel.css` | The split view (lists on the right), the full-screen list on a phone, and the thinking line. |
| `static/boxes.js`, `static/boxes.css` | The box under an answer, drawn from the stored search with fixed templates. |
| `static/reply.js` | How a reply is shown: a list, bold words and place numbers instead of the markdown marks for them, and the typing effect. |
| `static/car.js`, `static/car.css` | The typing car above the message box and its on/off button. |
| `static/config.js` | Where the API is (empty = the same site). Written at build time when the page is hosted elsewhere. |
| `Dockerfile`, `render.yaml`, `netlify.toml`, `scripts/write-config.mjs` | Deployment: the API on Render, the page on Netlify. See `docs/DEPLOYMENT.md`. |
| `app/server.py`, `static/` | FastAPI server (server-sent events) and the chat UI. |
| `static/auth.js`, `static/auth.css` | The sign-in screen, the session token, and the profile (bottom of the history drawer). |
| `tests/test_offline.py`, `tests/test_search.py`, `tests/test_access.py`, `tests/test_auth.py`, `tests/test_llm.py` | Offline unit tests (no model, no network, no scraper binary). |
| `tests/test_near_me.py`, `tests/test_near_me_flow.py` | Offline tests for "near me": the scout's code checks, the position holder, `ask_browser`, the route and a whole scripted conversation. |
| `tests/test_report_safety.py` | Offline tests: a search that ran still reaches the person when the scout's report fails. |
| `tests/test_answer.py` | Offline tests for the answer agent, from the saved search text to a whole scripted turn. |
| `tests/test_screen_order.py`, `tests/test_visual.py` | Offline tests: the `screen` field and the numbering that follows it; the visualization agent and the `view` event. |
| `tests/test_page.py`, `tests/test_car.py` | Offline tests for the page's own rules and the typing car, run in `node` (skipped when it is not installed). Layout is checked in a browser, not here. |
| `tests/live_scenarios.py`, `tests/live_answer_scenarios.py` | Scenarios against the real model. |

## The answer agent

"Which one opens earliest?" is not a new search. The coordinator (an AI, no word list) hands it to `answer_agent` with only the question and the search ids.

- **The app reads the results.** The saved search is loaded by id and written as short text (`app/answer_data.py`). Open now, earliest opening, latest closing, nearest and most reviews are worked out in code; the model reads them.
- **It answers what you see.** Places are numbered as your screen shows them now, after your own sort and filters, so "number 2" is your number 2. Places your filters hide are listed without a number. When the page says nothing (an older page, or a list that shows no places), the order is "Best overall". Numbers in earlier replies may come from an older order, so the agent goes by names.
- **Only this chat.** An id is opened only when a scout result of this chat names it. At most two searches are read for one question (the free model's token limit).
- **Facts only.** One model call with no tools; what the results do not hold (doctors, parking, fees) is said to be missing. Its answer reaches the person as written, without a second coordinator call.
- **Near me stays private.** For a search around the person's own position the model gets no coordinates and no distances, only which places are nearer.

## What the page does around an answer

| What happens | What you see |
|---|---|
| A new search | One column: the places appear in the chat, and "What the agents did" is on the right. |
| An answer that read saved results | The lists it read move to a panel on the right (two lists get tabs); a button stays in the chat where each list was. Sort, filters and opened details are kept. |
| The same, in the panel view | The steps show as one grey line above each reply ("Checked your saved places"); a click opens them. |
| A new search starts, or the panel is closed | One column again. The button in the chat opens the panel again. |
| A screen 900px wide or narrower | No split. The button in the chat opens the list over the whole screen. |
| While you type | A small car rides above the cursor with your speed in words per minute, and drives to Send. The button beside Send turns it off. Nothing about typing is stored or sent. With "reduce motion" on, the car stands still. |

A reopened chat shows the same screen again, because it is rebuilt from the saved events. Sort and filter choices are not saved.

## The box under an answer

After the answer agent's words reach you, `app/visual_agent.py` makes one more model call that may pick one box:

- **pick**: one place, with rating, hours, distance, address and Call / Directions / View on map.
- **compare**: 2 to 4 places side by side.
- **call**: 1 to 5 places to phone or check online, when the results do not hold what you asked.
- **none**: counts, questions about the chat, refusals.

The model only chooses a template and place numbers. The code turns the numbers into ids and checks them, and the page draws the box from the stored search, so no text a model wrote is ever shown as HTML. "Show in the list" brings that place into view.

The box is extra and never an error. There is no box when the model is rate-limited, fails, replies with something that does not fit the rules, or takes longer than 6 seconds. The Send button stays off until the box is decided (about 1 to 3 seconds in trials, 6 at the most). On Groq's free limits the box is often missing: in a trial chat the answer had usually just used up that minute's allowance on both keys, so 7 of 10 answered questions got no box.

## Between the page and the API

The two are deployed separately, so both additions are optional: an older server ignores `screen` and sends no `view`, and an older page ignores `view`.

- **Request.** `POST /api/chat` may carry `screen`: `{"<search id>": ["<place id>", ...]}`, the visible places of every list on the page in numbered order. The server takes at most 10 searches of 200 ids, each up to 200 characters; a bad entry is ignored and never refuses the message. It is used for that request only.
- **Event.** `{"type": "view", "view": {"template": "pick" | "compare" | "call", "search_id": "<id>", "places": ["<place id>", ...]}}`, at most once, after the answer's `message` event and before `done`.

## Near me

"Gyms near me" names no place, so the app asks the person's device where they are, once per request.

```
Scout (AI) reads the request:  a place is named   -> area + city -> geocode -> search          (as always)
                               near me, no line   -> needs_input, missing ["location"]
Coordinator: ask_browser  ->  the page asks Chrome (Allow)  ->  the position goes to the server, not into the chat
Scout is told one line:        DEVICE LOCATION: available  -> ready, no area, no city, no geocode; the code searches around the position
                               DEVICE LOCATION: not available -> it asks for the area and city in words, like any request without a place
```

- **The AI decides "near me", the code decides what is possible.** The scout prompt describes the idea (no word list); `finalize()` in `app/scout_agent.py` checks the answer against what the app really holds, so a model that believes it has a position it does not have is overruled.
- **The numbers stay out of the models.** The page sends the position in its own field (`location`, or `location_error`), only when the app asked for it. `ask_browser` returns one sentence ("Position received."), so the conversation memory, the traces and the saved chats never contain it. The code uses it as the search pin and rounds it to about 110 m. The search stored for the page is marked `pin: device` and shows "around your location".
- **Three levels on the page.** The browser answers (Allow); or after 10 seconds a "Use my location" button appears and a tap asks again (the page runs its own clock, because Chrome's timeout starts only after Allow); or the person types the area and city, which answers the request too. If the person blocks location, the page goes straight to typing.
- **Run it with `LANGFUSE_TRACING=false` while the prompts are drafts.** At startup the prompt files are saved in Langfuse with the label `production`.

## The search step

```
geocode -> pin -> search_places(query, lat, lng, radius_m, lang) -> gmaps binary (fast mode, up to 20 places)
                       |
                       +-> app/places.py builds the stored document -> data/searches/<search id>.json
                       +-> the model gets only {search_id, count, top 3}
chat page: GET /api/searches/<search id>  ->  summary, picks, sort and filters, cards, CSV / JSON
```

- **Ready means searched.** `complete()` in `app/scout_agent.py` checks the model's report against what the tools did: the pin is the one `geocode` returned (not coordinates the model wrote), and a search really ran for exactly these arguments (when the model skipped it, it runs there). Results found: `ready`. Nothing found: `needs_input` (a wider area is asked for). The scraper broke: `failed`, with the reason.
- **One shape for every screen.** `app/places.py` turns the scraper's record into a place (name, categories, rating, reviews, weighted score, distance from the pin, phone with kind and `+91` form, hours as readable minutes, links) and keeps the scraper's own record untouched in `place["raw"]`. The page lists every non-empty raw field, so a field the scraper adds later shows up without a code change. A map or charts later read `GET /api/searches/<id>` the same way.
- **Live facts are computed when read, not stored.** Open or closed now (in the place's own time zone) is added by `places.view()` on every read, so a chat opened tomorrow does not say "open now" from yesterday. A place whose hours cannot be read gets "Hours not listed", never a guess.
- **Weighted score.** A Bayesian average (a rating counts for more the more people gave it), so a 5.0 from 3 people does not beat a 4.9 from 1,000.
- **Data coverage.** For every field Google returned: how many places have it. Fast mode gives about 20 fields per place; photos, price, review text and emails come back empty (the page says so).
- **Limits.** One search at a time by default (`GMAPS_PARALLEL`), 90 s timeout, results stored per search id (old ones are not deleted yet). Fast mode only reads list searches ("gyms in Koramangala Bangalore") and needs the pin.
- **Binary.** `bin/gmaps.exe` (git-ignored). Set `GMAPS_BIN` to use another path.

## Deploying

The API runs on Render and the page on Netlify: `docs/DEPLOYMENT.md` has the layout, the settings and the steps.

## Tests

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v   # offline
.\.venv\Scripts\python.exe tests\live_scenarios.py            # calls Groq
```

## Adding the next agents

- **Reviews, negotiation:** either wrap each as another sub-agent tool (the coordinator keeps control), or hand off with a `Command(goto=...)` when the conversation should change role, prompt and tools.

## Things to know

- Groq rejects its JSON mode when combined with other tools, so the scout agent returns its structured result through `ToolStrategy` (a tool call).
- An area Google Maps does not recognise makes `geocode` fail. The scout agent then asks for another spelling or a landmark instead of inventing a location.
- `geocode` opens Google Maps in one shared headless Chromium (about 8 to 10 seconds and roughly 1 GB of memory per lookup). Run `playwright install chromium` once after installing the requirements. `SCOUT_MAPS_PARALLEL` (default 4) caps how many lookups run at once.
- Conversation state is saved on disk (`SqliteSaver` in `data/`), so open conversations survive a restart.
