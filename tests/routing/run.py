"""How the Coordinator routes a fixed list of chats (tests/routing/cases.json). Each chat is seeded into the app's own graph, the
model decides once and the decision is checked (harness.py). Nothing is searched and no tool runs. Run from the repo root:

    python tests/routing/run.py [--variant DIR] [--cases FILE] [--only F01,F02] [--group G] [--kind keep|new]
           [--risk high] [--repeat N] [--stop-on-fail] [--key NAME] [--out FILE] [--resume] [--pause SECONDS]
    python tests/routing/run.py --compare BEFORE.json AFTER.json

A case passes only when all its repeats pass. A rate limit or a network error is not a fail: it is noted apart and tried again.
The results file is saved after every decision, and --resume with the same --out does only the repeats that are missing.

Exit codes: 0 done, 1 --compare found a keep case that got worse, 2 the run could not start or the key was refused, 3 the daily
limit is reached, 4 some decisions are still missing after errors.
Contract: docs/superpowers/specs/2026-11-30-step2-tested-design.md (C2)."""
import argparse
import contextlib
import hashlib
import json
import os
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path[:0] = [folder for folder in (str(ROOT), str(HERE)) if folder not in sys.path]

import groq  # noqa: E402

import harness  # noqa: E402
from app import config, llm  # noqa: E402
from harness import SetupError  # noqa: E402

DEFAULT_CASES = HERE / 'cases.json'
RESULTS_DIR = HERE / 'results'
DEFAULT_KEY = 'GROQ_API_KEY_BACKUP'
RATE_TRIES = 30    # tries of one decision that a per-minute limit may refuse
SERVER_TRIES = 5   # tries of one decision when the model cannot be reached
GIVE_UPS = 3       # decisions in a row that could not be had: the run stops
WHY = {'daily': 'the daily limit of the free model is reached', 'minute': 'refused by a per-minute limit',
       'server': 'the model could not be reached', 'key': 'the key was refused', 'other': 'the decision could not be made'}
UNREADABLE = "the model's reply could not be read (the model server refused it, also after the app's own retries)"


class Stop(Exception):
    """The run ends early, with this exit code. What is done is already saved."""

    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code


# ---- errors ---------------------------------------------------------------------------------------------------------

def what_kind(error: Exception) -> str:
    """daily, minute, server, key, unreadable or other. An error's own text is never shown or saved: it can name the
    organisation or hold a key."""
    if isinstance(error, groq.RateLimitError):
        return 'daily' if 'per day' in str(error).lower() else 'minute'  # "tokens per day (TPD)", "requests per day"
    if isinstance(error, (groq.APIConnectionError, groq.InternalServerError)):
        return 'server'
    if isinstance(error, (groq.AuthenticationError, groq.PermissionDeniedError)):
        return 'key'
    return 'unreadable' if llm._is_unparseable_output(error) else 'other'


def retry_after(error: Exception) -> float:
    """The seconds Groq says to wait."""
    try:
        return min(max(float(error.response.headers.get('retry-after')), 1.0), 300.0)
    except (AttributeError, TypeError, ValueError):
        return 20.0


def one_repeat(graph, case: dict, record: dict, save, sleep, key: str) -> dict | None:
    """One checked decision, or None when it could not be had. Every error on the way is noted in the case's record."""
    refusals = failures = 0
    while True:
        usage = harness.Usage()
        try:
            decision = harness.decide(graph, case['steps'], usage)
        except Exception as error:  # whatever it was, the run goes on or stops cleanly
            kind = what_kind(error)
            if kind == 'unreadable':  # the model's own failure: the person would get an error, so it counts
                return {'pass': False, 'tool': None, 'args': None, 'reply': None, 'more_calls': [], 'failed': [UNREADABLE],
                        'model_calls': usage.calls, 'tokens': usage.tokens()}
            wait = None
            if kind == 'minute':
                refusals += 1
                wait = retry_after(error) + 1 if refusals < RATE_TRIES else None
            elif kind == 'server':
                failures += 1
                wait = 2 ** failures if failures < SERVER_TRIES else None
            why = WHY[kind]
            if kind == 'other':  # where it happened, to find a fault of the runner or the app
                frame = traceback.extract_tb(error.__traceback__)[-1]
                why += f' (at {Path(frame.filename).name}:{frame.lineno})'
            noted = {'type': type(error).__name__, 'status': getattr(error, 'status_code', None),
                     'what': why + (f', waiting {wait:.0f} s' if wait else '')}
            if usage.calls:
                noted['tokens'] = usage.tokens()
            record['errors'].append(noted)
            save()
            print(f'  {case["id"]}: {noted["type"]}{" " + str(noted["status"]) if noted["status"] else ""}: {noted["what"]}', flush=True)
            if kind == 'daily':
                raise Stop(3, f'Stopped: {why}.')
            if kind == 'key':
                raise Stop(2, f'Stopped: the key in {key} was refused.')
            if wait is None:
                return None
            sleep(wait)
            continue
        failed = harness.check(case['expect'], decision, case['steps'])
        return {'pass': not failed, **{name: decision[name] for name in ('tool', 'args', 'reply', 'more_calls')}, 'failed': failed,
                'model_calls': usage.calls, 'tokens': usage.tokens()}


# ---- the results file -----------------------------------------------------------------------------------------------

def shown_path(path: Path) -> str:
    path = Path(path).resolve()
    return path.relative_to(ROOT).as_posix() if path.is_relative_to(ROOT) else path.as_posix()


def case_hash(case: dict) -> str:
    measured = {'steps': case['steps'], 'expect': case['expect']}  # what a decision depends on
    return hashlib.sha256(json.dumps(measured, ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()[:16]


def read_results(path) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        raise SetupError(f'cannot read the results file {path}: {type(error).__name__}') from None
    if not (isinstance(data, dict) and isinstance(data.get('meta'), dict) and isinstance(data.get('cases'), dict)):
        raise SetupError(f'{path} is not a results file')
    return data


def write_results(path: Path, results: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.tmp')  # a killed run never leaves half a file
    temporary.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding='utf-8')
    os.replace(temporary, path)


def prepare(args, cases: list[dict], variant, out: Path) -> dict:
    """The results to fill: a new file's, or with --resume those of the file, which must be of the same wording and model."""
    now = datetime.now().astimezone().isoformat(timespec='seconds')
    meta = {'variant': shown_path(variant.path) if variant.path else None, 'cases_file': shown_path(args.cases),
            'prompt_hash': harness.settings_hash(variant), 'model': config.LLM_MODEL,
            'reasoning_effort': config.LLM_REASONING_EFFORT, 'key': args.key}
    if args.resume and out.exists():
        results = read_results(out)
        for name, words in (('variant', 'variant'), ('prompt_hash', 'prompt text or tool descriptions'), ('model', 'model'),
                            ('reasoning_effort', 'reasoning effort')):
            if results['meta'].get(name) != meta[name]:
                raise SetupError(f'--resume refused: {out} was made with a different {words}.')
        results['meta']['resumed'].append({'time': now, 'key': args.key})
    elif out.exists():
        raise SetupError(f'{out} exists already: add --resume to finish it, or name another --out.')
    else:
        results = {'meta': {**meta, 'started': now, 'repeat': 1, 'resumed': []}, 'cases': {}}
    repeat = args.repeat or results['meta']['repeat']
    results['meta']['repeat'] = repeat
    for case in cases:
        digest, record = case_hash(case), results['cases'].get(case['id'])
        if record and record['case_hash'] != digest:
            print(f'{case["id"]}: the case has changed since it was run, so it is run again')
            record = None
        results['cases'][case['id']] = {**{name: case[name] for name in ('kind', 'group', 'risk')}, 'case_hash': digest,
                                        'wanted': repeat, 'repeats': record['repeats'] if record else [],
                                        'errors': record['errors'] if record else []}
    return results


# ---- running --------------------------------------------------------------------------------------------------------

def select(cases: list[dict], args) -> list[dict]:
    if args.only:
        wanted = [name.strip() for name in args.only.split(',') if name.strip()]
        unknown = [name for name in wanted if name not in {case['id'] for case in cases}]
        if unknown:
            raise SetupError(f'no such case: {", ".join(unknown)}')
        cases = [case for case in cases if case['id'] in wanted]
    for name in ('group', 'kind', 'risk'):
        if getattr(args, name):
            cases = [case for case in cases if case[name] == getattr(args, name)]
    if not cases:
        raise SetupError('no case matches these options')
    return cases


def got(repeat: dict) -> str:
    """What the model did, in one short line."""
    if repeat['tool']:
        calls = [{'tool': repeat['tool'], 'args': repeat['args']}, *repeat['more_calls']]
        text = ' + '.join(f'{c["tool"]} {json.dumps(c["args"], ensure_ascii=False)}' for c in calls)
    else:
        text = f'reply: "{repeat["reply"]}"' if repeat['reply'] else 'nothing'
    text = ' '.join(text.split())
    return text if len(text) <= 110 else text[:107] + '...'


def run_cases(graph, cases: list[dict], results: dict, args, save, sleep) -> None:
    """Round after round: every case once, then every case again, so a run that stops early has still seen them all."""
    repeat, made, given_up = results['meta']['repeat'], 0, 0
    for turn in range(repeat):
        for case in cases:
            record = results['cases'][case['id']]
            done = record['repeats']
            if len(done) > turn or (args.stop_on_fail and not all(r['pass'] for r in done)):
                continue
            if made and args.pause:
                sleep(args.pause)
            made += 1
            result = one_repeat(graph, case, record, save, sleep, args.key)
            if result is None:
                given_up += 1
                if given_up >= GIVE_UPS:
                    raise Stop(4, f'Stopped: {GIVE_UPS} decisions in a row could not be had.')
                continue
            given_up = 0
            done.append(result)
            save()
            verdict = 'pass' if result['pass'] else f'FAIL ({"; ".join(result["failed"])})'
            print(f'{case["id"]} repeat {len(done)}/{repeat}: {verdict}  {got(result)}', flush=True)


# ---- the report -----------------------------------------------------------------------------------------------------

def outcome(record: dict) -> str:
    """'pass', 'fail', or 'open' while repeats are missing and none has failed."""
    if not all(r['pass'] for r in record['repeats']):
        return 'fail'
    return 'pass' if len(record['repeats']) >= record['wanted'] else 'open'


def percent(part: int, whole: int) -> str:
    return f'{round(100 * part / whole)}%' if whole else '-'


def report(results: dict) -> None:
    """The table of every case in the results, and the summary."""
    records = results['cases']
    print(f'\n{"id":<8} {"kind":<5} {"risk":<7} {"repeats":<8} {"result":<6} what the model did')
    for case_id, record in records.items():
        repeats, state = record['repeats'], outcome(record)
        marks = ''.join('P' if r['pass'] else 'F' for r in repeats) + '-' * (record['wanted'] - len(repeats))
        example = next((r for r in repeats if not r['pass']), repeats[-1] if repeats else None)
        print(f'{case_id:<8} {record["kind"]:<5} {record["risk"]:<7} {marks:<8} {"FAIL" if state == "fail" else state:<6} '
              f'{got(example) if example else ""}')
        for line in dict.fromkeys(line for r in repeats for line in r['failed']):
            print(f'{"":<8} - {line}')

    print('\nCases passed, all repeats:')
    for title, chosen in (('keep', [r for r in records.values() if r['kind'] == 'keep']),
                          ('new', [r for r in records.values() if r['kind'] == 'new']),
                          ('high risk', [r for r in records.values() if r['risk'] == 'high']), ('all', list(records.values()))):
        states = [outcome(r) for r in chosen]
        unfinished = f' ({states.count("open")} not finished)' if 'open' in states else ''
        print(f'  {title}: {states.count("pass")}/{len(states)}{unfinished}')

    print('Passed in each repeat:')
    for turn in range(max((len(r['repeats']) for r in records.values()), default=0)):
        passed = [r['repeats'][turn]['pass'] for r in records.values() if len(r['repeats']) > turn]
        absent = len(records) - len(passed)
        print(f'  repeat {turn + 1}: {sum(passed)}/{len(passed)} ({percent(sum(passed), len(passed))})'
              + (f', {absent} not run' if absent else ''))

    used = [item['tokens'] for r in records.values() for item in (*r['repeats'], *r['errors']) if 'tokens' in item]
    total = {name: sum(tokens[name] for tokens in used) for name in ('input', 'cached', 'output')}
    print(f'Tokens: input {total["input"]:,} (cached {total["cached"]:,}, {percent(total["cached"], total["input"])}), '
          f'output {total["output"]:,}')


# ---- comparing two runs ---------------------------------------------------------------------------------------------

def passed_of(record: dict) -> tuple[int, int]:
    return sum(r['pass'] for r in record['repeats']), len(record['repeats'])


def compare(before_path, after_path) -> int:
    """What changed from one results file to the other. Returns 1 when a keep case got worse."""
    before, after = read_results(before_path), read_results(after_path)
    changes = {'fixed': [], 'broken': [], 'still failing': [], 'unchanged passing': []}
    skipped, worse = [], []
    names = {('fail', 'pass'): 'fixed', ('pass', 'fail'): 'broken', ('fail', 'fail'): 'still failing', ('pass', 'pass'): 'unchanged passing'}
    for case_id in dict.fromkeys([*before['cases'], *after['cases']]):
        old, new = before['cases'].get(case_id), after['cases'].get(case_id)
        kind = (new or old)['kind']
        reason = (f'only in the {"after" if old is None else "before"} file' if old is None or new is None
                  else 'the case itself changed' if old['case_hash'] != new['case_hash']
                  else 'not finished' if 'open' in (outcome(old), outcome(new)) else None)
        if reason:
            skipped.append((kind, case_id, f'{case_id:<8} {reason}'))
        else:
            (was, of_was), (now, of_now) = passed_of(old), passed_of(new)
            line = f'{case_id:<8} {was}/{of_was} -> {now}/{of_now}'
            change = names[outcome(old), outcome(new)]
            if change in ('broken', 'still failing'):
                line += f'  got: {got(next(r for r in new["repeats"] if not r["pass"]))}'
            changes[change].append((kind, case_id, line))
            if kind == 'keep' and now / of_now < was / of_was:
                worse.append((case_id, f'{was}/{of_was} -> {now}/{of_now}'))

    for title, path, results in (('before', before_path, before), ('after', after_path, after)):
        meta = results['meta']
        print(f'{title}: {path} (variant {meta.get("variant") or "none"}, wording {meta.get("prompt_hash")}, {meta.get("model")})')
    for title, found in (*changes.items(), ('not compared', skipped)):
        print(f'{title}: {len(found)}')
        for kind in harness.KINDS:
            for line in (line for of_kind, _, line in found if of_kind == kind):
                print(f'  {kind:<5} {line}')

    unseen = [case_id for kind, case_id, _ in skipped if kind == 'keep']
    print()
    if worse:
        print(f'WARNING, KEEP CASES GOT WORSE: {", ".join(f"{case_id} ({rates})" for case_id, rates in worse)}')
    else:
        print('No compared keep case got worse.' if unseen else 'No keep case got worse.')
    if unseen:
        print(f'{len(unseen)} keep case(s) could not be compared: {", ".join(unseen)}')
    return 1 if worse else 0


# ---- the command ----------------------------------------------------------------------------------------------------

def parser() -> argparse.ArgumentParser:
    options = argparse.ArgumentParser(prog='run.py', description="Measure the Coordinator's routing on a fixed list of cases.")
    options.add_argument('--variant', metavar='DIR', help='folder with coordinator.md and/or tools.json to try')
    options.add_argument('--cases', metavar='FILE', default=DEFAULT_CASES)
    options.add_argument('--only', metavar='IDS', help='case ids, comma separated')
    options.add_argument('--group', choices=harness.GROUPS)
    options.add_argument('--kind', choices=harness.KINDS)
    options.add_argument('--risk', choices=harness.RISKS)
    options.add_argument('--repeat', type=int, metavar='N', help='times each case is run (1, or with --resume as before)')
    options.add_argument('--stop-on-fail', action='store_true', help='skip the remaining repeats of a failed case')
    options.add_argument('--key', default=DEFAULT_KEY, metavar='NAME', help=f'setting that holds the Groq key ({DEFAULT_KEY})')
    options.add_argument('--out', metavar='FILE', help='results file (default: tests/routing/results/)')
    options.add_argument('--resume', action='store_true', help='do only what is missing in --out')
    options.add_argument('--pause', type=float, default=0, metavar='SECONDS', help='wait between decisions')
    options.add_argument('--compare', nargs=2, metavar=('BEFORE', 'AFTER'), help='compare two results files')
    return options


def measure(args, model, sleep) -> int:
    if args.repeat is not None and args.repeat < 1:
        raise SetupError('--repeat must be 1 or more')
    if args.pause < 0:
        raise SetupError('--pause cannot be negative')
    if args.resume and not args.out:
        raise SetupError('--resume needs --out: the results file to finish')
    variant = harness.load_variant(args.variant)
    cases = select(harness.load_cases(args.cases), args)
    named = variant.path.name if variant.path else 'base'
    out = Path(args.out) if args.out else RESULTS_DIR / f'{named}-{datetime.now():%Y%m%d-%H%M%S}.json'
    key = harness.use_key(args.key) if model is None else contextlib.nullcontext()  # a stand-in model needs no key
    with harness.sandbox(), key:
        results = prepare(args, cases, variant, out)
        graph = harness.build_graph(variant, model)

        def save():
            write_results(out, results)
        save()
        todo = sum(max(0, r['wanted'] - len(r['repeats'])) for r in (results['cases'][c['id']] for c in cases))
        print(f'{len(cases)} cases, {results["meta"]["repeat"]} repeat(s): {todo} decisions to make with {args.key}, '
              f'{config.LLM_MODEL} (reasoning {config.LLM_REASONING_EFFORT}). Results: {out}', flush=True)
        code, ending = 0, 'Done.'
        try:
            run_cases(graph, cases, results, args, save, sleep)
        except Stop as stop:
            code, ending = stop.code, str(stop)
    report(results)
    if code == 0 and any(outcome(results['cases'][case['id']]) == 'open' for case in cases):
        code, ending = 4, 'Some decisions are still missing.'
    print(f'\n{ending} Results: {out}')
    if code:
        print('Finish it with the same options plus: --resume --out ' + f'"{out}"')
    return code


def main(argv=None, model=None, sleep=time.sleep) -> int:
    """`model` and `sleep` stand in for the real model and the real waiting in the offline tests."""
    args = parser().parse_args(argv)
    try:
        return compare(*args.compare) if args.compare else measure(args, model, sleep)
    except SetupError as error:
        print(error)
        return 2


if __name__ == '__main__':
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding='utf-8', errors='replace')  # cases and replies can be in any language
    sys.exit(main())
