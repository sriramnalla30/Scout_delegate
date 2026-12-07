import os
import re
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parent.parent
# dotenv_values reads the file without exporting it, so unrelated keys in .env
# (LangSmith, Langfuse, ...) are not switched on by this app.
_env = dotenv_values(ROOT / '.env')


def _get(name, default=''):
    return os.environ.get(name) or _env.get(name) or default


# Everything the app remembers between runs (agent memory + chat history) lives in this one folder.
DATA_DIR = Path(_get('SCOUT_DATA_DIR') or ROOT / 'data')

GROQ_API_KEY = _get('GROQ_API_KEY')
GROQ_API_KEY_BACKUP = _get('GROQ_API_KEY_BACKUP')  # optional: takes over while the first key's limit is used up
# Optional: a key only for the Coordinator. Groq counts a limit per account, so the Coordinator and the other agents (Scout, Answer, Visualization)
# no longer share one 8,000-tokens-a-minute limit when this key is from a different account. Left out, the Coordinator uses GROQ_API_KEY.
GROQ_API_KEY_COORDINATOR = _get('GROQ_API_KEY_COORDINATOR')
LANGFUSE_PUBLIC_KEY = _get('LANGFUSE_PUBLIC_KEY')
LANGFUSE_SECRET_KEY = _get('LANGFUSE_SECRET_KEY')
LANGFUSE_BASE_URL = _get('LANGFUSE_BASE_URL') or _get('LANGFUSE_HOST') or 'https://cloud.langfuse.com'
# Tracing is on when both keys exist; set LANGFUSE_TRACING=false to switch it off without removing them.
LANGFUSE_ENABLED = bool(LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY) and _get('LANGFUSE_TRACING', 'true').lower() != 'false'
# The Langfuse environment every trace is filed under (the Environment filter in Langfuse). 'development' on a
# laptop; the Dockerfile sets 'production' for the deployed API. Langfuse allows lowercase letters, digits, - and _.
LANGFUSE_ENVIRONMENT = _get('LANGFUSE_TRACING_ENVIRONMENT', 'development').strip().lower()
if not re.fullmatch(r'(?!langfuse)[a-z0-9_-]{1,40}', LANGFUSE_ENVIRONMENT):
    LANGFUSE_ENVIRONMENT = 'development'
LLM_MODEL = _get('LLM_MODEL', 'openai/gpt-oss-120b')
LLM_REASONING_EFFORT = _get('LLM_REASONING_EFFORT', 'low')
# The model of the visualization agent (app/visual_agent.py), which only picks the box under an answer. Empty means LLM_MODEL:
# in live trials the smaller openai/gpt-oss-20b showed a box where none belongs (an asked-for place that is not in the results).
VISUAL_MODEL = _get('VISUAL_MODEL') or LLM_MODEL

# The Google Maps search tool: the gosom google-maps-scraper binary ("gmaps"), run in fast mode.
GMAPS_BIN = Path(_get('GMAPS_BIN') or ROOT / 'bin' / ('gmaps.exe' if os.name == 'nt' else 'gmaps'))
GMAPS_TIMEOUT = int(_get('GMAPS_TIMEOUT', '90'))              # seconds one scrape may take
GMAPS_PARALLEL = int(_get('GMAPS_PARALLEL', '1'))             # scrapes that may run at once (be gentle with Google)
GMAPS_QUEUE_WAIT = int(_get('GMAPS_QUEUE_WAIT', '120'))       # seconds a search waits for a free slot
# The same search (query, pin, radius, language) inside this many minutes reuses the stored result. 0 switches it off.
SEARCH_CACHE_MINUTES = int(_get('SEARCH_CACHE_MINUTES', '30'))

# Hosting. Locally the app listens on 127.0.0.1:8000 and serves its own page. Deployed (see docs/DEPLOYMENT.md) the page can live on another site.
HOST = _get('HOST', '127.0.0.1')
PORT = int(_get('PORT', '8000'))
# Other sites whose pages may call this API from a browser, comma separated, for example https://ramplacesearch.netlify.app
ALLOWED_ORIGINS = [o.strip().rstrip('/') for o in _get('ALLOWED_ORIGINS').split(',') if o.strip()]
# Messages one visitor (by account) may send per hour. 0 means no limit. Protects the model key on a public deployment.
CHAT_RATE_PER_HOUR = int(_get('CHAT_RATE_PER_HOUR', '0'))

# Accounts (app/auth.py). Everyone signs in, and each account sees only its own chats.
# Google sign-in: the OAuth "Web application" client id from Google Cloud Console. Empty hides the working Google button.
GOOGLE_CLIENT_ID = _get('GOOGLE_CLIENT_ID').strip()
SESSION_DAYS = int(_get('SESSION_DAYS', '30'))                # how long a sign-in lasts before the person must sign in again
# Accounts created at startup from "email:password;email:password". For a laptop only: leave it unset on a public deployment.
SEED_USERS = _get('SEED_USERS')
# Chats saved before accounts existed (data/chats/*.json) are copied into this account's history, once. Local use only.
LEGACY_CHATS_OWNER = _get('LEGACY_CHATS_OWNER').strip().lower()
