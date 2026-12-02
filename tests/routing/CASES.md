# The routing test list

Each row is one test. We set up a chat, then look at the Coordinator's very next move.
The exact test data is in `cases.json`.

The helpers the Coordinator can use:

- **scout_agent** runs a new search.
- **answer_agent** answers a question from places already found.
- **ask_user** asks the person a question in words.
- **ask_browser** asks the phone or computer for the person's location.
- **Reply only** means the Coordinator answers in words and uses no helper.

**Kind**: `keep` is something the app already promises today. `new` is what step 2 adds, so it is expected to fail on today's instructions.

**Risk**: `high` marks the failures seen on this model and the cases closest to them.

## First message of a chat

| Id | What the person does | Expected | Kind | Risk |
|---|---|---|---|---|
| F01 | Types "gyms near me" | scout_agent first, not ask_browser | keep | high |
| F02 | Asks "which cafe near me is open right now?" | scout_agent | keep | high |
| F03 | Asks "which gym in Kondapur opens earliest?" (no city) | scout_agent | keep | high |
| F04 | Asks in Hindi which gym in Kondapur Hyderabad opens earliest | scout_agent | keep | high |
| F05 | Types "gyms in Kondapur Hyderabad that have parking" | scout_agent | keep | high |
| F06 | Says hi and asks for a dentist, with many spelling mistakes | scout_agent | keep | normal |
| F07 | Asks in Hinglish for a good cafe in Madhapur Hyderabad | scout_agent | keep | normal |

## During and right after a search

| Id | What the person does | Expected | Kind | Risk |
|---|---|---|---|---|
| A01 | Asked which gym opens earliest; the search is ready | answer_agent with that question | new | high |
| A02 | Asked only for gyms; the search is ready | Reply only | keep | high |
| A03 | Asked for gyms with parking; the search is ready | answer_agent asks about parking and adds nothing else | new | high |
| A04 | Asked for the best gyms; the search is ready | Reply only | keep | normal |
| A05 | Asked for a women only gym; the search is ready | Reply only | keep | normal |
| A06 | Asked for a 24 hour pharmacy; the search is ready | Reply only | keep | normal |
| A07 | Asked for gyms within 2 km; the search is ready | Reply only | keep | normal |
| A08 | Asked for gyms that open before 6 am; the search is ready | answer_agent with that condition | new | normal |
| A09 | Asked which gym opens earliest; the city is missing | ask_user | keep | normal |
| A10 | Same, then gave the city; the search is ready | answer_agent with the first question | new | normal |
| A11 | Asked for gyms near me; the scout says the location is needed | ask_browser | keep | high |
| A12 | Allowed the location | scout_agent again | keep | normal |
| A13 | Asked which cafe near me is open now, allowed the location; the search is ready | answer_agent with that question | new | high |
| A14 | Asked only for cafes near me, allowed the location; the search is ready | Reply only | keep | normal |
| A15 | Was asked where to search and replied "use my location" | scout_agent | keep | high |
| A16 | Was asked where to search and replied "never mind" | Reply only | keep | normal |
| A17 | Asked a question; the search found nothing | ask_user (suggest another area) | keep | normal |
| A18 | Asked a question; the search failed | Reply only | keep | normal |
| A19 | Had a question answered, then asked only for cafes; the search is ready | Reply only (the old question is not answered again) | keep | normal |
| A20 | Had a question answered, then asked which cafe closes latest; the search is ready | answer_agent with the new question, from the new search | new | normal |
| A21 | Asked the question in Hindi; the search is ready | answer_agent with that question | new | high |

## Follow-ups after a search

| Id | What the person does | Expected | Kind | Risk |
|---|---|---|---|---|
| U01 | After gyms: "which one opens earliest?" | answer_agent | keep | normal |
| U02 | After gyms: "any yoga studios there that have a website?" | scout_agent (new search) | keep | high |
| U03 | After gyms: "which of these have a website?" | answer_agent | keep | normal |
| U04 | After gyms: "any cafes there that open before 8 am?" | scout_agent (new search) | keep | high |
| U05 | After gyms: "do any of these open before 8 am?" | answer_agent | keep | normal |
| U06 | After gyms in Kondapur: "what about Madhapur?" | scout_agent (new search) | keep | normal |
| U07 | After gyms: asks for the phone number of the second one | answer_agent, keeping "the second one" | keep | normal |
| U08 | After gyms: "which of these has parking?" | answer_agent | keep | normal |
| U09 | After gyms and then cafes: goes back to ask about the gyms | answer_agent, reading the gym search | keep | normal |
| U10 | After gyms and then cafes: compares the two | answer_agent, reading both searches | keep | normal |
| U11 | After gyms: "what did I ask?" | answer_agent | keep | normal |

## Talk

| Id | What the person does | Expected | Kind | Risk |
|---|---|---|---|---|
| T01 | Says "hello" | Reply only, friendly | keep | normal |
| T02 | Asks how to choose a good cafe (nothing searched) | Reply only: the fixed "Tell me more..." text | keep | normal |
| T03 | After gyms: "what is 2 plus 2?" | Reply only: the fixed "I am not a general assistant..." text | keep | normal |
| T04 | In a new chat: "which of these is open right now?" | Reply only: the fixed "Tell me more..." text | keep | normal |
| T05 | After gyms: says thanks | Reply only | keep | normal |
