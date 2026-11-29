"""What a chat holds, read from its messages: the searches it has results for, the newest thing the person typed, and a short
account of what was said. Pure functions over LangChain messages, for the answer agent and the agents that come after it.

Only what the app's own tools returned counts as a search of this chat: an id typed by the person or written by a model is not one."""
import json

TYPED_INSTEAD = 'The person typed instead: '  # how an ask_browser result begins when the person typed (coordinator.browser_answer)
_SEARCH_FIELDS = ('id', 'query', 'business_type', 'area', 'city', 'count')


def text_of(content) -> str:
    if isinstance(content, str):
        return content
    return ''.join(b.get('text', '') for b in content if isinstance(b, dict)) if isinstance(content, list) else ''


def json_of(content) -> dict:
    """A tool result as the dict it was, or {} when it cannot be read (an error message, for one)."""
    try:
        data = json.loads(text_of(content))
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _result_of(message, name: str) -> bool:
    return getattr(message, 'type', None) == 'tool' and message.name == name and getattr(message, 'status', None) != 'error'


def _part(report: dict, key: str) -> dict:
    return report[key] if isinstance(report.get(key), dict) else {}


def searches_in(messages) -> list[dict]:
    """Every stored search the scout results of this chat name, as {"id", "query", "business_type", "area", "city", "count"}:
    one entry per id, ordered by its latest appearance, newest last. A detail no report gave is None."""
    found: dict = {}
    for message in messages:
        if not _result_of(message, 'scout_agent'):
            continue
        report = json_of(message.content)
        saved = report.get('saved') if isinstance(report.get('saved'), list) else []
        shown, args = _part(report, 'search'), _part(report, 'args')
        entries = [{'id': s.get('id'), 'query': s.get('query'), 'count': s.get('count')} for s in saved if isinstance(s, dict)]
        # last, so that of one report's searches the one on the person's screen is the newest
        entries.append({'id': shown.get('id'), 'query': args.get('query'), 'count': shown.get('count'),
                        **{key: report.get(key) for key in ('business_type', 'area', 'city')}})
        for entry in entries:
            if isinstance(entry['id'], str) and entry['id']:
                known = found.pop(entry['id'], dict.fromkeys(_SEARCH_FIELDS))
                found[entry['id']] = {**known, **{k: v for k, v in entry.items() if v is not None}}
    return list(found.values())


def _typed_instead(message) -> str:
    """What the person typed instead of sharing their position, when this message is that ask_browser result; otherwise ''."""
    if not (_result_of(message, 'ask_browser') and text_of(message.content).startswith(TYPED_INSTEAD)):
        return ''
    return text_of(message.content).removeprefix(TYPED_INSTEAD).removesuffix('.').strip()  # the app added the full stop


def latest_words(messages) -> str:
    """The newest thing the person typed: a message, an answer to ask_user, or what they typed instead of sharing their position."""
    for message in reversed(messages):
        if getattr(message, 'type', None) == 'human' or _result_of(message, 'ask_user'):
            words = text_of(message.content).strip()
        else:
            words = _typed_instead(message)
        if words:
            return words
    return ''


def transcript(messages, limit: int = 10, width: int = 400) -> list[str]:
    """What was said, as "Person: ..." and "Assistant: ..." lines: messages, replies, the questions asked with their answers, and
    what was typed instead of sharing the position. Tool calls and their notes are left out. The last `limit` lines, each cut to
    `width` characters."""
    said = []
    for message in messages:
        kind = getattr(message, 'type', None)
        if kind == 'human' or _result_of(message, 'ask_user'):
            said.append(('Person', text_of(message.content)))
        elif kind == 'tool':
            said.append(('Person', _typed_instead(message)))  # an empty line is dropped below
        elif kind == 'ai' and message.tool_calls:
            said += [('Assistant', str(c['args'].get('question') or '')) for c in message.tool_calls if c['name'] == 'ask_user']
        elif kind == 'ai':
            said.append(('Assistant', text_of(message.content)))
    return [f'{who}: {" ".join(words.split())}'[:width] for who, words in said if words.strip()][-limit:]
