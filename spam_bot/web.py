"""Key-entry web server: GET /key renders the form, POST /key stores the key,
GET /health is the liveness probe. Runs in the same asyncio loop as polling."""
import logging

from aiohttp import web

from .core import crypto, keys, tokens
from .core.ratelimit import RateLimiter

try:
    from google import genai  # type: ignore
except Exception:
    genai = None

_post_limit = RateLimiter(limit=5, window=60.0)  # per token / min


def validate_gemini_key(key: str) -> bool:
    """A tiny live call confirms the key works. Monkeypatched in tests.
    Fails CLOSED: if the genai lib is missing we can't use the key anyway, so
    reject rather than store an unvalidated (and unusable) key."""
    if genai is None:
        logging.warning("validate_gemini_key: google-genai unavailable — rejecting key")
        return False
    try:
        client = genai.Client(api_key=key)
        client.models.generate_content(
            model="gemini-3.1-flash-lite", contents="ping")
        return True
    except Exception as e:
        # Never log the exception body — it can echo the key. Log only the type.
        logging.info("key validation failed: %s", type(e).__name__)
        return False


def _page(title: str, body: str) -> web.Response:
    html = (
        f"<!doctype html><meta name=viewport content='width=device-width,initial-scale=1'>"
        f"<title>{title}</title>"
        f"<body style='font-family:system-ui;max-width:32rem;margin:2rem auto;padding:0 1rem'>"
        f"{body}</body>"
    )
    # The /key page carries a one-time token in its URL: keep it out of referrers
    # and out of caches/back-forward history.
    return web.Response(text=html, content_type="text/html", headers={
        "Referrer-Policy": "no-referrer",
        "Cache-Control": "no-store",
    })


async def get_key(request: web.Request) -> web.Response:
    grant = tokens.validate(request.query.get("t", ""))
    if not grant:
        return _page("Link expired",
                     "<h2>This link is invalid or has expired.</h2>"
                     "<p>Run /setkey in your group again for a fresh link.</p>")
    guide = "https://gemini.google.com/share/dbde5edfe69b"
    body = (
        f"<h2>Enable AI moderation</h2>"
        f"<p>Paste your Google Gemini API key below. "
        f"<a href='{guide}' target='_blank' rel='noopener noreferrer'>How to get a key</a>.</p>"
        f"<form method=post action='/key'>"
        f"<input type=hidden name=t value='{grant['token']}'>"
        f"<input name=key placeholder='Gemini API key' style='width:100%;padding:.5rem' autocomplete=off>"
        f"<button style='margin-top:1rem;padding:.5rem 1rem'>Save key</button></form>"
    )
    return _page("Set Gemini key", body)


async def post_key(request: web.Request) -> web.Response:
    data = await request.post()
    tok = data.get("t", "")
    key = (data.get("key") or "").strip()

    grant = tokens.validate(tok)
    if not grant:
        return _page("Link expired",
                     "<h2>This link is invalid or has expired.</h2>"
                     "<p>Run /setkey in your group again for a fresh link.</p>")
    if not _post_limit.allow(tok):
        return _page("Slow down", "<h2>Too many attempts. Wait a minute and retry.</h2>")
    if not key:
        return _page("Missing key",
                     "<h2>No key entered.</h2><p>Go back and paste your Gemini key.</p>")
    if not validate_gemini_key(key):
        return _page("Key rejected",
                     "<h2>That key didn't work.</h2>"
                     "<p>Check it and open the link again (run /setkey for a fresh link).</p>")
    if not keys.set_key(grant["chat_id"], key, grant["created_by"]):
        return _page("Not configured",
                     "<h2>Key storage isn't configured on this bot.</h2>"
                     "<p>Contact the bot operator.</p>")
    tokens.consume(tok)
    return _page("Done",
                 "<h2>✅ AI moderation is on for your group.</h2>"
                 "<p>You can close this page.</p>")


async def health(request: web.Request) -> web.Response:
    from pathlib import Path
    try:
        v = (Path(__file__).resolve().parents[1] / "VERSION").read_text().strip()
    except Exception:
        v = "?"
    return web.json_response({"status": "ok", "version": v})


def build_app() -> web.Application:
    app = web.Application()
    app.add_routes([
        web.get("/key", get_key),
        web.post("/key", post_key),
        web.get("/health", health),
    ])
    return app
