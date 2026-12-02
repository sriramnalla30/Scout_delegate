# tools-first

## Idea
The rule for the second call lives in the answer_agent description, where tool choice is made. The prompt changes only
step 5, only enough to lift "stop calling tools" and point to that description.

## Size
Prompt: one line (step 5, 79 to 97 words). Tools: the answer_agent description, 60 to about 110 words. scout_agent is
unchanged.

## Diff

```diff
--- prompts/coordinator.md
+++ tests/routing/variants/tools-first/coordinator.md
@@ -22 +22 @@
-5. If it returns status ready, stop calling tools. The search has already run. Reply in two short sentences: how many places of that type it found in which area and city (when the report has no area and no city, say "near you" only if the search was around the person), and the best one from its report (name, rating, number of reviews). The screen already shows every place with all its details, so do not list them.
+5. If it returns status ready, the search has already run. If the description of answer_agent calls for it now, call answer_agent, the only tool still allowed. Otherwise call no tool and reply in two short sentences: how many places of that type it found in which area and city (when the report has no area and no city, say "near you" only if the search was around the person), and the best one from its report (name, rating, number of reviews). The screen already shows every place with all its details, so do not list them.
```

Tool descriptions against today's:

```diff
--- answer_agent description (app/tools.py)
+++ answer_agent description (tools.json)
@@ -1,3 +1,5 @@
 Hand the answer agent a question about places already found in this chat, or about this chat. It reads the saved search
-results itself and its reply goes straight to the person. question: the person's question in one sentence that stands on its own.
+results itself and its reply goes straight to the person.
+Right after a scout_agent report with status ready, call it when, and only when, something the person said for that search asks or requires more about the places than the search settles. A search settles only the kind of place, where to look, a distance, and which places are good or best.
+question: the person's question in one sentence that stands on its own.
 search_ids: the search.id of each search it is about; leave it out for the newest one.
```

## Hypothesis
A "when, and only when" condition tied to "right after a ready report" is enough for the model to make the second call.
Classification and Searching steps 1 to 4 are untouched, so today's behaviour should hold. It uses the same "a search
settles only ..." test as step5-only, so comparing the two shows whether the place of the rule matters.

## Cases most at risk
1. New: a ready report for a request with a question still gets the two-sentence reply. The pointer from step 5 to a
   tool description is indirect, and low reasoning effort may not follow it. This is the main risk.
2. New: the same after a pause for the city or the location, where the question is several messages back.
3. Keep: "best ... in an area" calls answer_agent (see the class B tension below; here the counter-rule is not in the
   prompt).
4. Keep: another kind of place with a condition, after an earlier search, is answered from the old list. "Already found"
   in the first sentence of the description is the guard, and the description is now longer.
5. Keep: a request phrased as a question ("are there any ...", "how many ...") calls answer_agent after the search.
6. Both: the question sent to answer_agent gains a condition the person never stated.

## For whoever applies it
The new text replaces the docstring of answer_agent in app/tools.py. It still contains "search_ids".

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
