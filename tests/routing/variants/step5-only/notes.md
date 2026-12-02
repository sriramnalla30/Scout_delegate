# step5-only

## Idea
Everything is said at the one place where the model decides what follows a ready report. Tool descriptions stay.

## Size
One line (step 5, 79 to 131 words). No tools.json.

## Diff

```diff
--- prompts/coordinator.md
+++ tests/routing/variants/step5-only/coordinator.md
@@ -22 +22 @@
-5. If it returns status ready, stop calling tools. The search has already run. Reply in two short sentences: how many places of that type it found in which area and city (when the report has no area and no city, say "near you" only if the search was around the person), and the best one from its report (name, rating, number of reviews). The screen already shows every place with all its details, so do not list them.
+5. If it returns status ready, the search has already run, and the only tool still allowed is answer_agent. A search settles only the kind of place, where to look, a distance, and which places are good or best. If anything the person said for this search asks or requires more about the places than that, call answer_agent with their question. Otherwise call no tool and reply in two short sentences: how many places of that type it found in which area and city (when the report has no area and no city, say "near you" only if the search was around the person), and the best one from its report (name, rating, number of reviews). The screen already shows every place with all its details, so do not list them.
```

Tool descriptions: no change.

## Hypothesis
Step 5 is what blocks the second call today, so replacing it with a two-way choice is enough. Naming what a search
settles (kind, where, distance, good or best) gives a short test without example sentences. The branch is gated on a
ready report, so it should not pull a new search or the near-me path away from scout_agent.

## Cases most at risk
1. Keep: a request phrased as a question ("are there any ...", "how many ...") is read as asking "more" and calls
   answer_agent.
2. Keep: a kind of place with a qualifier (vegetarian, women only, 24 hours) may count as a requirement. Where the
   qualifier is part of the kind, a plain reply is right; where a search cannot filter it, the call is right. The model
   has to draw that line.
3. Keep: "best ..." or "top 3 ..." calls answer_agent.
4. Keep: a new plain search after an earlier question carries the old question over. "For this search" is the guard.
5. New: the model answers from the report's top places instead of calling (nothing here forbids it beyond the opening
   line).
6. New: the question is lost after a pause. "Anything the person said for this search" mirrors step 1.
7. Both: the question gains a condition (the reply wording names rating and review count right after the new branch).

## Checked against the rest of the prompt

All lines outside the diff are as in the current prompt. No text was added between Searching steps 1 and 2, and the
added wording has no example sentences.

- Opening line (no answers from own knowledge, pass work on): agrees with the new call.
- Tools list (places already found in this chat): after a ready report the places are found. Agrees.
- Class A (do Searching) leads to step 5, which now allows one more call. Agrees.
- Class B (call answer_agent once, do not search again): agrees with the call after a search, since nothing is
  searched twice. **Open tension:** B lists "best" as a question about found places, while a wish for good or best
  places in a new request must stay a plain search. Until now "stop calling tools" kept B out of this step; now only
  the new good-or-best wording does. B is left unchanged on purpose: longer classification lines broke cases before.
- Searching step 4 (an answer to ask_user goes to scout_agent) and step 6 (failed): unchanged, no conflict.
- Rules: answer_agent on its own, and one sentence before each tool call, apply to the new call as written. The
  limits on ask_user and ask_browser are unchanged.
- Leaving search_ids out reads the newest search, which is the new one. A call that names the new id is also right.
- The strings that the offline prompt tests look for are all still present (checked by script, tests not run).
