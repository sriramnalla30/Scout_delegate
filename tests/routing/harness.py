"""One routing case against the app's own Coordinator: the case file, the chat of a case as the app would have it, the one
decision the model takes after that chat, and what the case expects of it. Nothing is searched and no tool runs. run.py is the
command line. The shapes are fixed by docs/superpowers/specs/2026-11-30-step2-tested-design.md (contracts C1 to C3)."""
import contextlib
import hashlib
import json
import os
import re
import tempfile
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from unittest import mock

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.utils.function_calling import convert_to_openai_tool
from langgraph.checkpoint.memory import InMemorySaver

from app import answer_agent, chat_results, config, coordinator, gmaps, llm, places, scout_agent, searches, visual_agent
from app.location import HELD
from app.prompts import load_prompt


class SetupError(Exception):
    """The run cannot start: a bad case file, variant, option or key setting. The message is safe to print."""


TOOLS = ('ask_user', 'ask_browser', 'scout_agent', 'answer_agent')  # the order the app gives them to the model
KINDS = ('keep', 'new')
GROUPS = ('first', 'after_search', 'follow_up', 'talk')
RISKS = ('high', 'normal')


# ---- the case file --------------------------------------------------------------------------------------------------

TEXT_STEPS = ('person', 'reply', 'browser')
# the other steps: (fields that must be there, fields that may be)
FIELDS = {'scout': ({'request', 'result'}, {'search', 'query', 'business_type', 'area', 'city', 'near_me', 'ask_about'}),
          'asked': ({'question', 'answer'}, set()),
          'answered': ({'question', 'text'}, {'search'})}
RESULTS = ('ready', 'needs_city', 'needs_location', 'none_found', 'failed')
LAST_STEPS = ('person', 'scout', 'asked', 'browser')  # after these the Coordinator decides what comes next
# the checks that go with each expected tool (None: a reply in words)
CHECKS = {'scout_agent': {'request_has'}, 'answer_agent': {'search_ids', 'question_has', 'question_lacks'},
          'ask_user': set(), 'ask_browser': set(), None: {'reply_has'}}


def _is_text(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _is_words(value) -> bool:
    return isinstance(value, list) and bool(value) and all(_is_text(word) for word in value)


def _step_problems(steps) -> tuple[list[str], set[str]]:
    """What is wrong with the chat of a case, and the labels of the searches it holds."""
    if not isinstance(steps, list) or not steps:
        return ['steps must be a list with at least one step'], set()
    problems, labels, coordinators_turn = [], set(), False
    for number, step in enumerate(steps, 1):
        where = f'step {number}'
        kind = next(iter(step)) if isinstance(step, dict) and len(step) == 1 else None
        if kind not in TEXT_STEPS and kind not in FIELDS:
            problems.append(f'{where}: expected one of {", ".join((*TEXT_STEPS, *FIELDS))}, alone')
            continue
        value = step[kind]
        if kind == 'person' and coordinators_turn:
            problems.append(f'{where}: the person cannot type before the Coordinator has replied (add a "reply" step)')
        elif kind != 'person' and not coordinators_turn:
            problems.append(f'{where}: "{kind}" needs a message from the person before it')
        coordinators_turn = kind not in ('reply', 'answered')  # words to the person end the turn
        if kind in TEXT_STEPS:
            if not _is_text(value):
                problems.append(f'{where}: "{kind}" must be some text')
            continue
        required, optional = FIELDS[kind]
        if not isinstance(value, dict):
            problems.append(f'{where}: "{kind}" must be an object')
            continue
        if kind == 'scout' and value.get('result') == 'ready':
            required = required | {'search', 'query'}
        problems += [f'{where}: unknown key "{key}"' for key in value if key not in required | optional]
        problems += [f'{where}: "{key}" is needed' for key in sorted(required) if not _is_text(value.get(key))]
        if kind == 'scout':
            if value.get('result') not in RESULTS:
                problems.append(f'{where}: result must be one of {", ".join(RESULTS)}')
            elif value['result'] == 'ready' and _is_text(value.get('search')):
                labels.add(value['search'])
        elif kind == 'answered' and 'search' in value and value['search'] not in labels:
            problems.append(f'{where}: search "{value["search"]}" was not found earlier in this chat')
    if not (isinstance(steps[-1], dict) and any(kind in steps[-1] for kind in LAST_STEPS)):
        problems.append(f'the last step must be one of {", ".join(LAST_STEPS)}')
    return problems, labels


def _expect_problems(expect, labels: set[str]) -> list[str]:
    if not isinstance(expect, dict):
        return ['expect must be an object']
    if 'any_of' in expect:
        options = expect['any_of']
        if set(expect) != {'any_of'} or not (isinstance(options, list) and options) or any('any_of' in o for o in options if isinstance(o, dict)):
            return ['expect: any_of is a list of expectations, used instead of every other key']
        return [problem for option in options for problem in _expect_problems(option, labels)]
    tool = expect.get('tool', '')
    if not isinstance(tool, (str, type(None))) or tool not in CHECKS:
        return [f'expect: tool must be one of {", ".join(TOOLS)} or null']
    problems = [f'expect: "{key}" is not a check for {tool or "a reply"}' for key in expect if key != 'tool' and key not in CHECKS[tool]]
    for key in ('request_has', 'question_has', 'reply_has'):
        if key in expect and not (isinstance(expect[key], list) and expect[key] and all(_is_words(g) for g in expect[key])):
            problems.append(f'expect: {key} is a list of groups, each a list of words')
    for key in ('question_lacks', 'search_ids'):
        if key in expect and not _is_words(expect[key]):
            problems.append(f'expect: {key} is a list of strings')
    if _is_words(expect.get('search_ids')):
        problems += [f'expect: search "{label}" is not in this chat' for label in expect['search_ids'] if label not in labels]
    return problems


def _case_problems(case) -> list[str]:
    if not isinstance(case, dict):
        return ['not an object']
    problems = [] if _is_text(case.get('id')) else ['no id']
    for key, allowed in (('kind', KINDS), ('group', GROUPS), ('risk', RISKS)):
        if case.get(key) not in allowed:
            problems.append(f'{key} must be one of {", ".join(allowed)}')
    step_problems, labels = _step_problems(case.get('steps'))
    return problems + step_problems + _expect_problems(case.get('expect'), labels)


def load_cases(path) -> list[dict]:
    """The cases of a cases file, checked. Raises SetupError naming every case that is wrong, so a typo cannot pass unnoticed."""
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    except (OSError, ValueError) as error:
        raise SetupError(f'cannot read the cases file {path}: {error}') from None
    cases = data.get('cases') if isinstance(data, dict) else None
    if not isinstance(cases, list) or not cases:
        raise SetupError(f'{path}: expected {{"cases": [...]}} with at least one case')
    problems, seen = [], set()
    for number, case in enumerate(cases, 1):
        name = case.get('id') if isinstance(case, dict) else None
        label = name if _is_text(name) else f'case number {number}'
        found = _case_problems(case)
        if _is_text(name):
            if name in seen:
                found.append('the id is used twice')
            seen.add(name)
        problems += [f'{label}: {problem}' for problem in found]
    if problems:
        raise SetupError(f'{path} has mistakes:\n  ' + '\n  '.join(problems))
    return cases


# ---- the chat of a case ---------------------------------------------------------------------------------------------

PIN = {'lat': 17.4615, 'lng': 78.3688}    # the made-up map pin of a named area
DEVICE = {'lat': 17.44, 'lng': 78.349}    # the made-up position of the person, which the model never sees
ELAPSED_MS = 2400
SEARCH_FAILED = 'Google Maps did not answer within 90 seconds.'
MADE_UP = (('Sunrise', 4.8, 410), ('Lakeside', 4.7, 560), ('Metro', 4.5, 210), ('Corner', 4.3, 150), ('Green Park', 4.1, 60),
           ('Maple', 3.9, 35))  # the places of every made-up search: name, rating, reviews


def search_id(label: str) -> str:
    """A case's search label ("s1") as an id the app accepts, the same in every run."""
    return label if searches.SEARCH_ID.match(label) else 's' + hashlib.sha1(label.encode('utf-8')).hexdigest()[:12]


def _one(business_type: str | None) -> str:
    """"yoga studios" -> "Yoga Studio", for the names of made-up places."""
    word = (business_type or 'places').strip()
    if word.endswith('ies'):
        word = word[:-3] + 'y'
    elif word.endswith('s') and not word.endswith('ss'):
        word = word[:-1]
    return word.title()


def search_document(label: str, args: dict, business_type: str | None = None, area: str | None = None, city: str | None = None) -> dict:
    """A made-up stored search, built by the app's own code from made-up places."""
    kind, where = _one(business_type), ''.join(f', {part}' for part in (area, city) if part)
    raws = [{'data_id': f'0x1:0x{i:x}', 'title': f'{name} {kind}', 'category': kind, 'address': f'Plot {i}, Main Road{where}',
             'latitude': args['lat'] + i * 0.002, 'longitude': args['lng'], 'review_rating': rating, 'review_count': reviews,
             'phone': f'09000 {10000 + i}'} for i, (name, rating, reviews) in enumerate(MADE_UP, 1)]
    return {'id': search_id(label), 'created_at': 0.0, **places.build(raws, args, ELAPSED_MS)}


def scout_report(spec: dict, question: str | None = None) -> dict:
    """The report scout_agent returns for one "scout" step, made by the app's own code (app/scout_agent.py). `question` is what
    the Coordinator asks next, when the report is the one that asked for it."""
    result, kind, area, city = spec['result'], spec.get('business_type'), spec.get('area'), spec.get('city')
    asks = spec.get('ask_about')  # the question the scout says is left to answer (an app without the field ignores it)
    if result == 'needs_location':
        return scout_agent.finalize(scout_agent.Report(status='needs_input', business_type=kind, missing=['location'], ask_about=asks))
    if result == 'needs_city':
        return scout_agent.finalize(scout_agent.Report(status='needs_input', business_type=kind, area=area, missing=['city'], question=question,
                                                       ask_about=asks))
    near = bool(spec.get('near_me'))
    query = spec.get('query') or ' '.join(part for part in (kind or 'places', 'in' if area or city else '', area, city) if part)
    if near:  # around the person: the kind of place alone, no area, no city
        kind = kind or query
        report = scout_agent.finalize(scout_agent.Report(status='ready', business_type=kind, use_device_location=True,
                                                         args=scout_agent.GmapsArgs(query=kind), ask_about=asks), HELD)
        args = gmaps.clean_args(kind, **DEVICE, pin='device')
    else:
        report = scout_agent.Report(status='ready', business_type=kind, area=area, city=city, ask_about=asks,
                                    args=scout_agent.GmapsArgs(query=query, **PIN)).model_dump()
        args = gmaps.clean_args(query, **PIN)
    if result == 'ready':
        ran = searches.outcome(search_document(spec['search'], args, kind, report['area'], report['city']), cached=False)
    elif result == 'none_found':
        ran = {'ok': True, 'search_id': None, 'count': 0, 'cached': False, 'elapsed_ms': ELAPSED_MS, 'args': args, 'highlights': {}, 'top': []}
    else:
        ran = {'ok': False, 'kind': 'timeout', 'message': SEARCH_FAILED, 'args': args}
    # the app's last check turns what the search returned into the report; it is handed the search, so it runs none
    done = ToolMessage(content='{}', name='search_places', tool_call_id='search', artifact=ran)
    return scout_agent.complete(report, [done], device=DEVICE if near else None)


def history(steps: list[dict]) -> list:
    """The messages the Coordinator holds after these steps, as the app would have stored them."""
    messages = []
    for number, step in enumerate(steps, 1):
        ((kind, value),) = step.items()
        if kind == 'person':
            messages.append(HumanMessage(value))
            continue
        if kind == 'reply':
            messages.append(AIMessage(content=value))
            continue
        if kind == 'scout':
            following = steps[number] if number < len(steps) else {}
            name, args = 'scout_agent', {'request': value['request']}
            result = scout_report(value, (following.get('asked') or {}).get('question'))
        elif kind == 'asked':
            name, args, result = 'ask_user', {'question': value['question']}, value['answer']
        elif kind == 'browser':
            name, args, result = 'ask_browser', {}, value
        else:  # answered
            ids = [search_id(value['search'])] if value.get('search') else None
            read = answer_agent.choose(chat_results.searches_in(messages), ids)
            name, args = 'answer_agent', {'question': value['question'], **({'search_ids': ids} if ids else {})}
            result = {'status': 'answered', 'answer': value['text'],
                      'searches': [{key: search[key] for key in ('id', 'query', 'count')} for search in read]}
        call_id = f'call_step{number}'
        content = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False)  # as LangChain writes a tool's result
        messages += [AIMessage(content='', tool_calls=[{'name': name, 'args': args, 'id': call_id, 'type': 'tool_call'}]),
                     ToolMessage(content=content, name=name, tool_call_id=call_id)]
        if kind == 'answered':  # RelayAnswer gives the answer to the person as the reply
            messages.append(AIMessage(content=value['text']))
    return messages


# ---- a variant, a key and the graph ---------------------------------------------------------------------------------

@dataclass(frozen=True)
class Variant:
    path: Path | None = None
    prompt: str | None = None                                    # replaces prompts/coordinator.md
    descriptions: dict = field(default_factory=dict)             # tool name -> description


def load_variant(folder=None) -> Variant:
    """The wording to try (contract C3), or the app's own when no folder is given."""
    if folder is None:
        return Variant()
    folder = Path(folder)
    prompt_file, tools_file = folder / 'coordinator.md', folder / 'tools.json'
    if not prompt_file.is_file() and not tools_file.is_file():
        raise SetupError(f'variant {folder}: no coordinator.md and no tools.json there')
    prompt, descriptions = None, {}
    if prompt_file.is_file():
        prompt = prompt_file.read_text(encoding='utf-8-sig').strip()
        if not prompt:
            raise SetupError(f'{prompt_file} is empty')
    if tools_file.is_file():
        try:
            data = json.loads(tools_file.read_text(encoding='utf-8-sig'))
        except ValueError as error:
            raise SetupError(f'cannot read {tools_file}: {error}') from None
        if not (isinstance(data, dict) and all(name in TOOLS and isinstance(entry, dict) and set(entry) == {'description'}
                                               and _is_text(entry['description']) for name, entry in data.items())):
            raise SetupError(f'{tools_file}: expected {{"<tool>": {{"description": "..."}}}} with tools out of {", ".join(TOOLS)}')
        descriptions = {name: entry['description'] for name, entry in data.items()}
    return Variant(folder.resolve(), prompt, descriptions)


def _wording(variant: Variant) -> tuple[str, dict]:
    """The system prompt and the tools as the model will be given them."""
    prompt = variant.prompt if variant.prompt is not None else load_prompt('coordinator')
    offered = {name: getattr(coordinator, name) for name in TOOLS}
    for name, description in variant.descriptions.items():
        offered[name] = offered[name].model_copy(update={'description': description})  # the app's tool stays as it is
    return prompt, offered


def settings_hash(variant: Variant) -> str:
    """Changes when the system prompt, a tool description or a tool's arguments change."""
    prompt, offered = _wording(variant)
    given = {'prompt': prompt, 'tools': [convert_to_openai_tool(offered[name]) for name in TOOLS]}
    return hashlib.sha256(json.dumps(given, ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()[:16]


def build_graph(variant: Variant | None = None, model=None):
    """The app's own Coordinator graph (app.coordinator.get_coordinator, middleware included) with the variant's wording and a
    memory that lives only here. `model` stands in for the real one in the offline tests."""
    prompt, offered = _wording(variant or Variant())
    memory = InMemorySaver()

    def chat_model(name=None, **kwargs):
        return model if model is not None else llm.get_llm(name, retries=0)  # no hidden retries: run.py waits and counts them

    with mock.patch.multiple(coordinator, get_checkpointer=lambda: memory, get_llm=chat_model, load_prompt=lambda name: prompt, **offered):
        coordinator.get_coordinator.cache_clear()
        try:
            return coordinator.get_coordinator()
        finally:
            coordinator.get_coordinator.cache_clear()


def _forget_agents() -> None:
    for agent in (coordinator.get_coordinator, scout_agent.get_scout_agent, answer_agent.get_answer_agent, visual_agent.get_visual_agent):
        agent.cache_clear()


@contextlib.contextmanager
def use_key(name: str):
    """The Groq key stored under this setting name (environment or .env) as the only key: no fail-over to another one."""
    if not re.fullmatch(r'GROQ_[A-Z0-9_]+', name or ''):  # the text is not repeated: it may be a key pasted by mistake
        raise SetupError('--key takes the NAME of a setting that holds a Groq key, such as GROQ_API_KEY_BACKUP')
    value = config._get(name)
    if not value:
        raise SetupError(f'{name} is not set (looked in the environment and in {config.ROOT / ".env"}). Nothing was run.')
    with mock.patch.multiple(config, GROQ_API_KEY=value, GROQ_API_KEY_BACKUP=''):
        _forget_agents()
        try:
            yield
        finally:
            _forget_agents()


@contextlib.contextmanager
def sandbox():
    """Tracing off and the app's data in a temporary folder, for as long as this lasts."""
    off = {'LANGFUSE_TRACING': 'false', 'LANGSMITH_TRACING': 'false', 'LANGCHAIN_TRACING_V2': 'false'}
    with tempfile.TemporaryDirectory(prefix='scout-routing-') as folder, mock.patch.dict(os.environ, off), \
            mock.patch.multiple(config, DATA_DIR=Path(folder), LANGFUSE_ENABLED=False):
        yield


# ---- the one decision -----------------------------------------------------------------------------------------------

class Usage(BaseCallbackHandler):
    """The tokens of every model call one decision took, the calls the middleware made again included."""

    def __init__(self):
        super().__init__()
        self.calls = self.input = self.cached = self.output = 0

    def on_llm_end(self, response, **kwargs):
        self.calls += 1
        for generations in response.generations:
            for generation in generations:
                used = getattr(getattr(generation, 'message', None), 'usage_metadata', None) or {}
                self.input += used.get('input_tokens') or 0
                self.output += used.get('output_tokens') or 0
                self.cached += (used.get('input_token_details') or {}).get('cache_read') or 0

    def tokens(self) -> dict:
        return {'input': self.input, 'cached': self.cached, 'output': self.output}


def decide(graph, steps: list[dict], usage: Usage | None = None) -> dict:
    """Seed a chat with the steps and let the model decide once. The graph stops before any tool runs.

    Returns {"tool", "args", "reply", "more_calls", "unreadable", "nodes"}: the first tool call (or the words), any further
    calls of the same reply, whether a call could not be read, and the graph steps that ran."""
    messages = history(steps)
    chat = {'configurable': {'thread_id': uuid.uuid4().hex}, 'callbacks': [usage or Usage()]}
    if messages[-1].type == 'human':  # the person typed: the earlier turns are over and this is new input, as in the app
        earlier, new_input, wrote_last = messages[:-1], {'messages': messages[-1:]}, 'model'
    else:  # a tool has just returned: the graph goes on from there, to the model
        earlier, new_input, wrote_last = messages, None, 'tools'
    if earlier:
        graph.update_state(chat, {'messages': earlier}, as_node=wrote_last)
    ran = graph.stream(new_input, chat, stream_mode='updates', interrupt_before=['tools'])
    nodes = [node for chunk in ran for node in chunk if node != '__interrupt__']
    reply = graph.get_state(chat).values['messages'][len(messages)]
    calls = [{'tool': c['name'], 'args': c['args']} for c in reply.tool_calls]
    return {'tool': calls[0]['tool'] if calls else None, 'args': calls[0]['args'] if calls else None,
            'reply': None if calls else chat_results.text_of(reply.content).strip(), 'more_calls': calls[1:],
            'unreadable': bool(reply.invalid_tool_calls) and not calls, 'nodes': nodes}


# ---- the checks -----------------------------------------------------------------------------------------------------

# gpt-oss writes curly quotes, non-breaking hyphens and narrow spaces where a case holds the plain ones
_PLAIN = str.maketrans({'‘': "'", '’': "'", '“': '"', '”': '"', '‐': '-', '‑': '-',
                        ' ': ' ', ' ': ' ', ' ': ' '})


def _plain(text) -> str:
    return str(text).translate(_PLAIN).casefold()


def _missing(groups: list, text, where: str) -> list[str]:
    """One line for each group of which not a single word is in the text."""
    return [f'{where} does not mention any of: {" / ".join(group)}' for group in groups
            if not any(_plain(word) in _plain(text) for word in group)]


def _read_problems(labels: list, search_ids, steps: list[dict]) -> list[str]:
    """Whether the searches the app would read for these ids (app.answer_agent.choose) include the expected ones."""
    if search_ids is not None and not (isinstance(search_ids, list) and all(isinstance(i, str) for i in search_ids)):
        return ['search_ids is not a list of search ids']
    read = [search['id'] for search in answer_agent.choose(chat_results.searches_in(history(steps)), search_ids)]
    named = {search_id(label): label for label in (s['scout'].get('search') for s in steps if 'scout' in s) if label}
    shown = ', '.join(named.get(i, i) for i in read) or 'none'
    return [f'did not read search {label} (read: {shown})' for label in labels if search_id(label) not in read]


def check(expect: dict, decision: dict, steps: list[dict]) -> list[str]:
    """What the decision fails of the expectation, in words. An empty list is a pass."""
    if 'any_of' in expect:
        failed = [check(option, decision, steps) for option in expect['any_of']]
        if not all(failed):
            return []
        return ['none of the allowed answers held: ' + '; or '.join(f'({n}) {", ".join(p)}' for n, p in enumerate(failed, 1))]
    wanted, tool = expect['tool'], decision['tool']
    if decision.get('unreadable'):
        return ['the tool call could not be read']
    if decision['more_calls']:
        names = ', '.join([tool] + [c['tool'] for c in decision['more_calls']])
        return [f'expected exactly one tool call, got several: {names}']
    if tool != wanted:
        got = f'a call to {tool}' if tool else 'a reply in words' if decision['reply'] else 'nothing'
        return [f'expected {wanted or "a reply in words"}, got {got}']
    if tool is None:
        if not decision['reply']:
            return ['the model ended its turn with nothing']
        return _missing(expect.get('reply_has', []), decision['reply'], 'the reply')
    args = decision['args'] or {}
    if tool == 'scout_agent':
        return _missing(expect.get('request_has', []), args.get('request') or '', 'the request')
    if tool == 'answer_agent':
        question = args.get('question') or ''
        problems = _missing(expect.get('question_has', []), question, 'the question')
        problems += [f'the question adds: {word}' for word in expect.get('question_lacks', []) if _plain(word) in _plain(question)]
        if 'search_ids' in expect:
            problems += _read_problems(expect['search_ids'], args.get('search_ids'), steps)
        return problems
    return []
