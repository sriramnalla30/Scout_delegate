"""A saved search written as the short text the answer agent reads.

Every value the search returned for a place is written whole, so the model decides from all of it. Left out on purpose: the pin,
plus code and map links (a person's position could be read from them; distances are worked out from the pin here) and the
scraper's internal ids. For a search around the person's own position no distance goes in either, only which places are nearer.
Whatever has to be worked out (open now, earliest opening, latest closing, nearest, most reviews) is worked out here, so the
model reads it and never calculates it. Pure: the clock is passed in."""
from datetime import datetime

from app import places as model

TOP = 5  # how many places a ranked line names


def on_screen(places: list[dict]) -> list[dict]:
    """The places in the order the page numbers them: its default sort, "Best overall" in static/places.js."""
    return sorted(places, key=lambda p: (p.get('score') or 0, p.get('reviews') or 0), reverse=True)  # stable, like the page's sort


def numbered(places: list[dict], order: list[str] | None = None) -> tuple[list[dict], list[dict]]:
    """(the places on the person's screen in the order the page numbers them, the places their filters hide).
    `order` is the place ids the page says it lists (app/screen.py). Without it, or when it names none of these places, every place
    is on the screen, in "Best overall" order."""
    by_id = {p['id']: p for p in places}
    shown = [by_id[i] for i in dict.fromkeys(order or []) if i in by_id]
    if not shown:
        return on_screen(places), []
    listed = {p['id'] for p in shown}
    return shown, on_screen([p for p in places if p['id'] not in listed])


def _day_text(ranges) -> str:
    if not ranges:
        return 'closed'
    if ranges == [[0, 1440]]:
        return 'open 24 hours'
    return ', '.join(f'{model._clock(start)}-{model._clock(end)}' for start, end in ranges)


def hours_text(schedule) -> str:
    """The week in a few words, neighbouring days with equal hours together: "Mon-Fri 6 am-10 pm; Sat 6 am-9 pm; Sun closed"."""
    if schedule is None:
        return 'not listed'
    if all(ranges == [[0, 1440]] for ranges in schedule):
        return 'open 24 hours every day'
    groups: list = []  # [first day, last day, hours]
    for day, ranges in zip(model.DAYS, schedule):
        text = _day_text(ranges)
        if groups and groups[-1][2] == text:
            groups[-1][1] = day[:3]
        else:
            groups.append([day[:3], day[:3], text])
    return '; '.join(f'{first if first == last else f"{first}-{last}"} {text}' for first, last, text in groups)


def _clean(value) -> str:
    """A value from a listing as part of one line: no line breaks, and no "|" that would read as the next field."""
    return ' '.join(str(value or '').replace('|', ' ').split())


def _distance(metres: int) -> str:
    """As the page writes it."""
    return f'{metres} m' if metres < 1000 else f'{metres / 1000:.{1 if metres < 10_000 else 0}f} km'


def _line(number: int | None, place: dict, on_device: bool) -> str:
    """One place on one line. A place hidden by the person's filters has no number on the screen, so none here."""
    mark = '(hidden)' if number is None else f'#{number}'
    parts = [f'{mark} {_clean(place["name"])}', ', '.join(_clean(c) for c in place.get('categories') or [])]
    rating, reviews = place.get('rating'), place.get('reviews') or 0
    if rating:
        few = ' [few reviews]' if reviews < model.FEW_REVIEWS else ''
        parts.append(f'{rating:.1f} stars ({reviews} review{"" if reviews == 1 else "s"}){few}')
    else:
        parts.append('no rating')
    if not on_device and place.get('distance_m') is not None:
        parts.append(_distance(place['distance_m']))
    parts += [f'now: {place["live"]["text"]}', f'hours: {hours_text(place.get("schedule"))}']
    phone, website = _clean((place.get('phone') or {}).get('display')), _clean(place.get('website'))
    parts += [f'phone {phone}' if phone else 'no phone', f'website {website}' if website else 'no website']
    for label, key in (('address', 'address'), ('price', 'price_range'), ('status', 'business_status'), ('description', 'description')):
        value = _clean(place.get(key))
        if value:
            parts.append(f'{label} {value}')
    return ' | '.join(p for p in parts if p)


def _worked_out(shown: list[dict], on_device: bool, now: datetime) -> list[str]:
    """The lines the model would otherwise have to calculate. A line with nothing to name is left out."""
    numbered = list(enumerate(shown, 1))
    today = []  # (number, today's opening ranges) of every place whose hours are known
    for number, place in numbered:
        zone = model._zone(place.get('timezone') or 'Asia/Kolkata')
        if place.get('schedule') is not None and zone is not None:
            today.append((number, place['schedule'][now.astimezone(zone).weekday()]))
    all_day = [number for number, ranges in today if ranges == [[0, 1440]]]
    timed = [(number, ranges) for number, ranges in today if ranges and ranges != [[0, 1440]]]
    earliest = sorted((min(start for start, _ in ranges), number) for number, ranges in timed)[:TOP]
    latest = sorted(((max(end for _, end in ranges), number) for number, ranges in timed), key=lambda x: (-x[0], x[1]))[:TOP]
    near = sorted((p['distance_m'], n) for n, p in numbered if p.get('distance_m') is not None)[:TOP]
    reviewed = sorted(((p['reviews'], n) for n, p in numbered if p.get('reviews')), key=lambda x: (-x[0], x[1]))[:TOP]

    def numbers(wanted) -> str:
        return ', '.join(f'#{n}' for n, p in numbered if p['live']['open'] is wanted)

    listed: dict[str, list[int]] = {}  # category -> the places that list it, so the model need not search the lines for them
    for number, place in numbered:
        for category in dict.fromkeys(_clean(c) for c in place.get('categories') or []):
            listed.setdefault(category, []).append(number)
    categories = '; '.join(f'{category}: {", ".join(f"#{n}" for n in found)}' for category, found in listed.items())

    if on_device:  # which is nearer, never how far
        order = ', '.join(f'#{n}' for _, n in near)
        nearest = ('Nearest to the person first', order and f'{order} (the screen shows the distances)')
    else:
        nearest = ('Nearest to the searched spot', ', '.join(f'#{n} ({_distance(metres)})' for metres, n in near))
    facts = [
        ('Open now', numbers(True)),
        ('Closed now', numbers(False)),
        ('Hours not listed', numbers(None)),
        ('Open 24 hours today', ', '.join(f'#{n}' for n in all_day)),
        ('Opens earliest today', ', '.join(f'#{n} at {model._clock(start)}' for start, n in earliest)),
        ('Closes latest today', ', '.join(f'#{n} at {model._clock(end)}' + (' (after midnight)' if end > 1440 else '') for end, n in latest)),
        nearest,
        ('Most reviews', ', '.join(f'#{n} ({count})' for count, n in reviewed)),
        ('Categories listed', categories),
    ]
    return [f'- {label}: {value}' for label, value in facts if value]


def search_block(doc: dict, number: int, now: datetime, order: list[str] | None = None) -> str:
    """One stored search as text. `now` is timezone-aware; places are numbered as the person sees them on screen: in `order`, the
    place ids their page lists, when it is given (see numbered()). The places it leaves out follow without numbers."""
    seen = model.view(doc, now)
    shown, hidden = numbered(seen['places'], order)
    on_device = doc['args'].get('pin') == 'device'
    around = " around the person's own position" if on_device else ''
    total = len(shown) + len(hidden)
    count = f'{total} place{"" if total == 1 else "s"}' + (f', {len(shown)} on the screen' if hidden else '')
    local = now.astimezone(model.IST)
    clock = f'{local.hour % 12 or 12}:{local.minute:02d} {"am" if local.hour < 12 else "pm"}'
    left_out = ["Hidden by the person's filters (in the results but not on the screen, so they have no number):",
                *(_line(None, place, on_device) for place in hidden)] if hidden else []
    return '\n'.join([
        f'Search {number}: "{_clean(doc["args"]["query"])}"{around} (id {doc["id"]}, {count})',
        f'Time in India now: {model.DAYS[local.weekday()]} {clock}',
        f'Worked out by the app{" for the places on the screen" if hidden else ""} (#n is the number of a place on the screen):',
        *_worked_out(shown, on_device, now),
        'Places:',
        *(_line(n, place, on_device) for n, place in enumerate(shown, 1)),
        *left_out,
    ])
