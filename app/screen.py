"""What the person's page shows: for each result list on it, the ids of the places that are visible, in the order the page numbers
them (after the person's sort and filters). The page sends it with a message as {"<search_id>": ["<place_id>", ...]}, so that
"number 2" means the same place to the agents as it does to the person.

It comes from the browser, so it is optional and untrusted: what is not usable is left out and never refuses the message. An id here
only orders the places of a search this chat may already read (app/answer_agent.py); it never opens one."""

MAX_SEARCHES = 10
MAX_PLACES = 200  # ids kept for one search
MAX_ID = 200      # characters of one id


def _is_id(value) -> bool:
    return isinstance(value, str) and 0 < len(value) <= MAX_ID


def clean(value) -> dict[str, list[str]] | None:
    """The usable part of what the page sent, or None when nothing of it is."""
    if not isinstance(value, dict):
        return None
    shown: dict[str, list[str]] = {}
    for search_id, ids in value.items():
        if len(shown) == MAX_SEARCHES:
            break
        if not (_is_id(search_id) and isinstance(ids, list)):
            continue
        places = list(dict.fromkeys(i for i in ids if _is_id(i)))[:MAX_PLACES]
        if places:
            shown[search_id] = places
    return shown or None
