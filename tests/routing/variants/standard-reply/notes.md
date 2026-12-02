# standard-reply

## Idea
Judge by the outcome, not by sorting the request: would the usual two-sentence reply leave something open? That reply is
defined once, followed by a "use" line and a "do not use" line. The important rule comes first (after ready, only
answer_agent is allowed). It also says that the report is not a source for answering.

## Size
Step 5 only: one line becomes three (79 to 158 words). No tools.json.

## Diff

```diff
--- prompts/coordinator.md
+++ tests/routing/variants/standard-reply/coordinator.md
@@ -22 +22,3 @@
-5. If it returns status ready, stop calling tools. The search has already run. Reply in two short sentences: how many places of that type it found in which area and city (when the report has no area and no city, say "near you" only if the search was around the person), and the best one from its report (name, rating, number of reviews). The screen already shows every place with all its details, so do not list them.
+5. If it returns status ready, the search has already run, and the only tool still allowed is answer_agent. The standard reply is two short sentences: how many places of that type it found in which area and city (when the report has no area and no city, say "near you" only if the search was around the person), and the best one from its report (name, rating, number of reviews). The screen already shows every place with all its details, so do not list them.
+   - Use answer_agent instead when anything the person said for this search asks or requires something the standard reply leaves open. Do not answer that yourself, even from the report.
+   - Do not use it at this step when the standard reply covers what they said. A wish for good or best places is covered, and so is a distance, which the search applies. Call no tool and give the standard reply.
```

Tool descriptions: no change.

## Hypothesis
The model already knows exactly what its reply says, so "does that cover it" is easier to judge than a list of what a
search can filter. Clear use and do-not-use lines should hold plain searches better, and "even from the report" should
stop the likeliest wrong turn on a question: answering from the report's few top places. "At this step" keeps the
do-not-use line away from ordinary follow-ups.

The two lines are the two sides of one choice; the second adds only what counts as covered (good or best, distance).

## Cases most at risk
1. Keep: "show" or "list" requests, since the standard reply lists nothing. The sentence about the screen is the guard.
2. Keep: "top 3 ..." or another number of best places, since the standard reply names one.
3. Keep: a kind of place with a qualifier may be judged open.
4. Keep: a follow-up about found places is held back by the do-not-use line.
5. Keep: a new plain search after an earlier question carries the old question over.
6. New: a question close to "best" (closest, most reviewed, cheapest) is judged covered by "the best one".
7. Both: it is the longest of the three, and indented lines inside the numbered list are new in this prompt.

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
