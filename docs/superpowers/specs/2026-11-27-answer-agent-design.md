# Answer agent, step 1: design

## Intent

Today the app can only search. Any other question gets a refusal or a new search. This step adds an **answer agent** that answers questions about the places already found in the chat, and about the chat itself.

## Goals

- A route in the coordinator: new search -> scout agent; question about this chat or its results -> answer agent.
- The coordinator sends the answer agent only a question and search ids. The app loads the saved results. Results never pass through the coordinator.
- No search result is lost, even when the scout agent's report fails after a good search.
- Each chat is separate. The answer agent can only open searches that belong to the current chat.

## Not in this step

- Search first, then hand the new results to the answer agent in the same turn.
- A sources panel on the right, or any layout change.
- Web search, reviews, searching a named place.

## What the person gets

| Message | Reply |
|---|---|
| A new search | Same as today |
| A question about found places or this chat | The answer agent's reply, from saved results only |
| Asked about something the results lack (doctors, parking, fees, newness) | Says it is not in the results; gives phone or website |
| About places, but nothing to answer from and nothing to search | "Tell me more. What kind of place do you need, and in which area and city? Then I can search and answer from the results." |
| Not about this app | "I am not a general assistant. I can find places in India and answer questions about the results. Tell me what kind of place you need, and the area and city." |
| Greeting or thanks | One friendly sentence |

The screen keeps its layout. The thinking card gets lines for the answer agent.

## Approaches considered

1. **Answer agent as a second coordinator tool (chosen).** Same pattern as the scout. The coordinator passes a question and search ids. Small change.
2. Hand-off to a LangGraph sub-graph. More wiring, no gain for one agent.
3. A separate router step before the coordinator. One more model call per message on a free quota of 8,000 tokens a minute.

## Decisions

- The answer agent is one model call with no tools.
- Code works out open now, earliest opening, latest closing, nearest and most reviewed. The model reads those facts; it does not calculate them.
- Places are numbered as the screen shows them ("Best overall" order).
- The answer goes to the person as written: the coordinator does not call the model again to rewrite it.
- At most 2 searches are read for one question (free token limit).
- Searches around the person's own position: no coordinates and no distances go to the model, only which places are nearer.
- Whether a message is a search or a question is decided by the model, never by keyword rules.
