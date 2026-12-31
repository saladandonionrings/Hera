import os
import sys
import io
import json
import asyncio
import re
import subprocess
import threading
import queue
import time
import traceback
import uuid
import requests
from flask import Flask, render_template, request, jsonify, Response

from main import EpeiosPro
from core.config import detect_target_type
from core import history

VALID_TARGET_TYPES = {"phone", "email", "ip", "domain", "username"}

app = Flask(__name__)
history.init_db()

# Pending Telegram logins, keyed by a one-time token: token -> {api_id, api_hash, phone, phone_code_hash}
_telegram_login_sessions = {}

# Pending Instagram logins awaiting a 2FA code, keyed by a one-time token: token -> {username, password}
_instagram_login_sessions = {}

def clean_ansi(text):
    ansi_escape = re.compile(r'\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])')
    return ansi_escape.sub('', text)

def _ensure_event_loop():
    """Flask's dev server handles each request in its own worker thread, but
    asyncio only auto-creates a loop on the main thread - Telethon's sync
    wrapper needs one to exist in whichever thread it runs in."""
    try:
        asyncio.get_event_loop()
    except RuntimeError:
        asyncio.set_event_loop(asyncio.new_event_loop())

def _persist_telegram_credentials(api_id, api_hash):
    """Writes TELEGRAM_API_ID/TELEGRAM_API_HASH to .env so modules/phone.py
    picks them up immediately (it re-reads .env on every scan) and so they
    survive a server restart, without requiring a manual .env edit."""
    from dotenv import set_key
    dotenv_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    if not os.path.exists(dotenv_path):
        open(dotenv_path, "a").close()
    set_key(dotenv_path, "TELEGRAM_API_ID", api_id)
    set_key(dotenv_path, "TELEGRAM_API_HASH", api_hash)

def _persist_instagram_credentials(username, password):
    """Writes INSTAGRAM_USERNAME/INSTAGRAM_PASSWORD to .env so
    modules/instagram_session.py picks them up immediately and so they
    survive a server restart, without requiring a manual .env edit."""
    from dotenv import set_key
    dotenv_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    if not os.path.exists(dotenv_path):
        open(dotenv_path, "a").close()
    set_key(dotenv_path, "INSTAGRAM_USERNAME", username)
    set_key(dotenv_path, "INSTAGRAM_PASSWORD", password)

DISCORD_WEBHOOK_PREFIXES = (
    "https://discord.com/api/webhooks/",
    "https://discordapp.com/api/webhooks/",
    "https://ptb.discord.com/api/webhooks/",
    "https://canary.discord.com/api/webhooks/",
)

def _persist_discord_webhook(url):
    """Writes DISCORD_WEBHOOK_URL to .env so it survives a server restart,
    same pattern as the Telegram/Instagram credentials above."""
    from dotenv import set_key
    dotenv_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    if not os.path.exists(dotenv_path):
        open(dotenv_path, "a").close()
    set_key(dotenv_path, "DISCORD_WEBHOOK_URL", url)

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/ghunt-login', methods=['POST'])
def ghunt_login():
    """auth GHunt non-interactively using a base64 cookie"""
    payload = request.get_json(silent=True) or {}
    cookies_b64 = (payload.get('cookies_b64') or '').strip()

    if not cookies_b64:
        return jsonify({"error": "No cookies provided."}), 400

    try:
        subprocess.run(["ghunt", "login", "--clean"], capture_output=True, text=True, timeout=15)

        process = subprocess.run(
            ["ghunt", "login"],
            input=f"2\n{cookies_b64}\n",
            capture_output=True,
            text=True,
            timeout=30,
        )
        output = clean_ansi(f"{process.stdout}\n{process.stderr}").strip()
        success = "Cookies and osids generated" in output

        return jsonify({"success": success, "output": output})
    except subprocess.TimeoutExpired:
        return jsonify({"error": "ghunt login timed out."}), 504
    except FileNotFoundError:
        return jsonify({"error": "`ghunt` command not found on the server."}), 500
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route('/telegram-login/start', methods=['POST'])
def telegram_login_start():
    """Step 1: connect with the user's own Telegram API app and request a login code."""
    payload = request.get_json(silent=True) or {}
    api_id = (payload.get('api_id') or '').strip()
    api_hash = (payload.get('api_hash') or '').strip()
    phone = (payload.get('phone') or '').strip()

    if not (api_id and api_hash and phone):
        return jsonify({"error": "API ID, API Hash and phone number are all required."}), 400
    if not api_id.isdigit():
        return jsonify({"error": "API ID must be numeric."}), 400

    try:
        from telethon.sync import TelegramClient
    except ImportError:
        return jsonify({"error": "telethon not installed on the server (pip install telethon)."}), 500

    session_name = os.getenv("TELEGRAM_SESSION", "hera_telegram")
    _ensure_event_loop()

    client = None
    try:
        client = TelegramClient(session_name, int(api_id), api_hash)
        client.connect()

        if client.is_user_authorized():
            me = client.get_me()
            _persist_telegram_credentials(api_id, api_hash)
            return jsonify({"success": True, "message": f"Already authenticated as {me.first_name}."})

        sent = client.send_code_request(phone)
        token = uuid.uuid4().hex
        # Only the phone_code_hash needs to survive to the next request - the
        # client connection itself doesn't (and can't safely be kept alive
        # across requests, which may land on different worker threads).
        _telegram_login_sessions[token] = {
            "api_id": api_id,
            "api_hash": api_hash,
            "phone": phone,
            "phone_code_hash": sent.phone_code_hash,
        }
        return jsonify({"success": True, "token": token, "message": "Code sent - check your Telegram app."})
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        if client is not None:
            client.disconnect()

@app.route('/telegram-login/verify', methods=['POST'])
def telegram_login_verify():
    """Step 2: complete the login with the received code, and the 2FA password if Telegram asks for one."""
    payload = request.get_json(silent=True) or {}
    token = (payload.get('token') or '').strip()
    code = (payload.get('code') or '').strip()
    password = payload.get('password') or ''

    pending = _telegram_login_sessions.get(token)
    if not pending:
        return jsonify({"error": "No pending login for this token - send a code first."}), 400
    if not code:
        return jsonify({"error": "Code is required."}), 400

    try:
        from telethon.sync import TelegramClient
        from telethon.errors import SessionPasswordNeededError, PhoneCodeInvalidError, PhoneCodeExpiredError
    except ImportError:
        return jsonify({"error": "telethon not installed on the server (pip install telethon)."}), 500

    session_name = os.getenv("TELEGRAM_SESSION", "hera_telegram")
    _ensure_event_loop()

    # Reconnect fresh rather than reusing a client kept alive from /start -
    # that request may have run on a different worker thread. The same
    # session file + the saved phone_code_hash is enough to finish the login.
    client = None
    try:
        client = TelegramClient(session_name, int(pending["api_id"]), pending["api_hash"])
        client.connect()

        try:
            client.sign_in(pending["phone"], code, phone_code_hash=pending["phone_code_hash"])
        except SessionPasswordNeededError:
            if not password:
                return jsonify({"success": True, "needs_password": True, "message": "2FA is enabled - enter your Telegram password and verify again."})
            client.sign_in(password=password)

        me = client.get_me()
        _persist_telegram_credentials(pending["api_id"], pending["api_hash"])
        del _telegram_login_sessions[token]
        return jsonify({"success": True, "message": f"Authenticated as {me.first_name}. Session saved for future scans."})
    except (PhoneCodeInvalidError, PhoneCodeExpiredError) as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        if client is not None:
            client.disconnect()

def _instagram_login_attempt(cl, username, password):
    """Runs one login attempt against instagrapi and returns a Flask
    response for its three recognized outcomes (success, 2FA needed, known
    failure). Any other exception is left to propagate - the caller decides
    whether a retry (e.g. with a clean client) is worth it."""
    from instagrapi.exceptions import TwoFactorRequired, ChallengeRequired, BadCredentials
    from modules.instagram_session import SESSION_FILE
    try:
        cl.login(username, password)
        cl.dump_settings(SESSION_FILE)
        _persist_instagram_credentials(username, password)
        return jsonify({"success": True, "message": f"Authenticated as {username}. Session saved for future scans."})
    except TwoFactorRequired:
        token = uuid.uuid4().hex
        _instagram_login_sessions[token] = {"username": username, "password": password}
        return jsonify({"success": True, "needs_code": True, "token": token, "message": "Two-factor code required - check your authenticator app or SMS."})
    except ChallengeRequired:
        return jsonify({"error": "Instagram is requiring a security challenge (email/SMS confirmation or similar) on this account - log into it from a real browser first to clear it, then try again here."}), 400
    except BadCredentials:
        return jsonify({"error": "Incorrect username or password."}), 400

@app.route('/instagram-login/start', methods=['POST'])
def instagram_login_start():
    """Step 1: log into the configured Instagram account. Succeeds outright
    unless Instagram asks for a two-factor code, in which case the caller
    moves on to /instagram-login/verify."""
    payload = request.get_json(silent=True) or {}
    username = (payload.get('username') or '').strip()
    password = payload.get('password') or ''

    if not (username and password):
        return jsonify({"error": "Username and password are both required."}), 400

    try:
        from instagrapi import Client
    except ImportError:
        return jsonify({"error": "instagrapi not installed on the server (pip install instagrapi)."}), 500

    from modules.instagram_session import SESSION_FILE

    cl = Client()
    used_saved_session = False
    if os.path.exists(SESSION_FILE):
        try:
            cl.load_settings(SESSION_FILE)
            used_saved_session = True
        except Exception:
            # A stale/incompatible session file must not permanently break
            # logins - fall back to a clean client; a successful login
            # below overwrites the bad file.
            cl = Client()

    try:
        return _instagram_login_attempt(cl, username, password)
    except Exception as e:
        # instagrapi >=3.2.3 raises this specific ClientError when
        # Instagram doesn't hand back a password-encryption key for the
        # request - not a stale-session problem (a retry below won't help),
        # but Instagram itself rate-limiting or blocking this login flow.
        # An older, unpatched instagrapi crashes with a bare, unhelpful
        # TypeError instead of this - see requirements.txt's instagrapi
        # version pin.
        if "password encryption key" in str(e):
            return jsonify({"error": "Instagram didn't return a password-encryption key for this attempt - it's likely rate-limiting or blocking this login flow right now. Wait a few minutes and retry; if it keeps happening, make sure instagrapi is up to date (pip install --upgrade instagrapi)."}), 502
        # Printed to the server's own console (not sent to the browser) -
        # instagrapi's internal login flow can raise all sorts of generic
        # exceptions that give no useful context as a bare message alone
        # (e.g. a TypeError deep in its own response parsing), so the full
        # traceback is what's actually needed to diagnose a new failure
        # mode here.
        traceback.print_exc()
        if not used_saved_session:
            return jsonify({"error": str(e)}), 500
        # A loaded session can carry stale/incompatible internal state that
        # crashes deep inside instagrapi's own login internals in ways that
        # have nothing to do with the credentials (e.g. a corrupted field
        # from an older instagrapi version) - a completely clean client
        # sidesteps whatever bad state was carried over, so it's worth one
        # retry before surfacing a confusing low-level error to the user.
        try:
            return _instagram_login_attempt(Client(), username, password)
        except Exception as retry_error:
            traceback.print_exc()
            return jsonify({"error": f"Login failed even with a fresh session ({retry_error})."}), 500

@app.route('/instagram-login/verify', methods=['POST'])
def instagram_login_verify():
    """Step 2: complete the login with the two-factor code Instagram sent."""
    payload = request.get_json(silent=True) or {}
    token = (payload.get('token') or '').strip()
    code = (payload.get('code') or '').strip()

    pending = _instagram_login_sessions.get(token)
    if not pending:
        return jsonify({"error": "No pending login for this token - start a login first."}), 400
    if not code:
        return jsonify({"error": "Verification code is required."}), 400

    try:
        from instagrapi import Client
    except ImportError:
        return jsonify({"error": "instagrapi not installed on the server (pip install instagrapi)."}), 500

    from modules.instagram_session import SESSION_FILE

    cl = Client()
    try:
        cl.login(pending["username"], pending["password"], verification_code=code)
        cl.dump_settings(SESSION_FILE)
        _persist_instagram_credentials(pending["username"], pending["password"])
        del _instagram_login_sessions[token]
        return jsonify({"success": True, "message": f"Authenticated as {pending['username']}. Session saved for future scans."})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route('/facebook-cookies', methods=['POST'])
def facebook_cookies_save():
    """Save exported Facebook session cookies (Credentials drawer) to the
    file modules/facebook_gql.py reads on every scan (FACEBOOK_COOKIES_FILE
    in .env, defaults to facebook_cookies.json in the project root) -
    pasted straight from a browser extension like Cookie-Editor, whose
    export is a JSON array of cookie objects."""
    payload = request.get_json(silent=True) or {}
    raw = (payload.get('cookies_json') or '').strip()
    if not raw:
        return jsonify({"error": "No cookies JSON given."}), 400

    try:
        parsed = json.loads(raw)
    except Exception:
        return jsonify({"error": "That's not valid JSON - paste the exact export from Cookie-Editor."}), 400
    if not isinstance(parsed, list) or not parsed:
        return jsonify({"error": "Expected a JSON array of cookie objects (Cookie-Editor's export format)."}), 400

    from dotenv import load_dotenv
    load_dotenv(override=True)
    cookies_path = os.getenv("FACEBOOK_COOKIES_FILE", "facebook_cookies.json")
    with open(cookies_path, 'w') as f:
        json.dump(parsed, f)
    return jsonify({"success": True})

@app.route('/detect-type')
def detect_type():
    """Best-effort target-type detection, used by the UI to pre-select the
    type dropdown (email/phone/ip/domain/username) before a scan - the user
    can always override it, which is sent back as &type= on /scan-stream."""
    target = (request.args.get('target') or '').strip()
    return jsonify({"type": detect_target_type(target)})

@app.route('/scan', methods=['POST'])
def start_investigation():
    payload = request.get_json(silent=True) or {}
    target = (payload.get('target') or '').strip()
    forced_type = payload.get('type') or None
    if forced_type not in VALID_TARGET_TYPES:
        forced_type = None

    if not target:
        return jsonify({"error": "No target given."}), 400

    output_capture = io.StringIO()
    sys.stdout = output_capture

    try:
        epeios = EpeiosPro(target, forced_type=forced_type)
        asyncio.run(epeios.scan())
    except Exception as e:
        print(f"Error: {e}")
    finally:
        sys.stdout = sys.__stdout__

    raw_logs = clean_ansi(output_capture.getvalue())
    scan_id = history.record_scan(target, forced_type, raw_logs)

    return jsonify({
        "raw_logs": raw_logs,
        "scan_id": scan_id,
    })

@app.route('/scan-stream')
def scan_stream():
    """Same scan as /scan, but streamed to the client as it runs (SSE) so the
    UI can render results as soon as each module prints them, instead of
    waiting for the entire multi-module scan to finish."""
    target = (request.args.get('target') or '').strip()
    forced_type = request.args.get('type') or None
    if forced_type not in VALID_TARGET_TYPES:
        forced_type = None

    if not target:
        return jsonify({"error": "No target given."}), 400

    def generate():
        output_queue = queue.Queue()

        class QueueWriter:
            def write(self, s):
                if s:
                    output_queue.put(s)
            def flush(self):
                pass

        error_holder = {}

        def run_scan():
            old_stdout = sys.stdout
            sys.stdout = QueueWriter()
            try:
                epeios = EpeiosPro(target, forced_type=forced_type)
                asyncio.run(epeios.scan())
            except Exception as e:
                error_holder['error'] = str(e)
            finally:
                sys.stdout = old_stdout
                output_queue.put(None)

        threading.Thread(target=run_scan, daemon=True).start()

        buffer = ""
        done = False
        while not done:
            chunk = output_queue.get()  # blocks until the next write, or the sentinel
            if chunk is None:
                break
            buffer += chunk
            # Drain anything else already queued so a burst of prints from the
            # same module becomes one update instead of many tiny ones.
            while True:
                try:
                    more = output_queue.get_nowait()
                except queue.Empty:
                    break
                if more is None:
                    done = True
                    break
                buffer += more
            yield f"data: {json.dumps({'raw_logs': clean_ansi(buffer)})}\n\n"

        final_logs = clean_ansi(buffer)
        scan_id = history.record_scan(target, forced_type, final_logs)

        if 'error' in error_holder:
            yield f"event: scan_error\ndata: {json.dumps({'error': error_holder['error'], 'scan_id': scan_id})}\n\n"
        else:
            yield f"event: done\ndata: {json.dumps({'raw_logs': final_logs, 'scan_id': scan_id})}\n\n"

    return Response(generate(), mimetype='text/event-stream', headers={
        'Cache-Control': 'no-cache',
        'X-Accel-Buffering': 'no',
        'Connection': 'keep-alive',
    })

@app.route('/history')
def history_list():
    """Every past scan (not just saved ones) - the UI's History drawer."""
    saved_only = request.args.get('saved') == '1'
    return jsonify({"scans": history.list_scans(saved_only=saved_only)})

@app.route('/history/<int:scan_id>')
def history_get(scan_id):
    """Full raw_logs for one past scan, re-rendered client-side the same
    way a live scan's stream is - no re-scanning needed to revisit it."""
    scan = history.get_scan(scan_id)
    if not scan:
        return jsonify({"error": "Not found."}), 404
    return jsonify(scan)

@app.route('/history/<int:scan_id>/save', methods=['POST'])
def history_save(scan_id):
    """Flip (or set) the "saved" flag on a past scan, optionally attaching
    a short label - every scan is already kept regardless, this just pins
    the ones worth keeping track of."""
    payload = request.get_json(silent=True) or {}
    saved = payload.get('saved', True)
    label = payload.get('label')
    if not history.set_saved(scan_id, bool(saved), label=label):
        return jsonify({"error": "Not found."}), 404
    return jsonify({"success": True})

@app.route('/history/<int:scan_id>', methods=['DELETE'])
def history_delete(scan_id):
    if not history.delete_scan(scan_id):
        return jsonify({"error": "Not found."}), 404
    return jsonify({"success": True})

@app.route('/discord-webhook', methods=['POST'])
def discord_webhook_save():
    """Save the user's own Discord webhook URL (Credentials drawer) -
    persisted to .env so the "Send to Discord" button can use it."""
    payload = request.get_json(silent=True) or {}
    url = (payload.get('webhook_url') or '').strip()
    if not url:
        return jsonify({"error": "No webhook URL given."}), 400
    if not url.startswith(DISCORD_WEBHOOK_PREFIXES):
        return jsonify({"error": "That doesn't look like a Discord webhook URL."}), 400
    _persist_discord_webhook(url)
    return jsonify({"success": True})

@app.route('/discord/send', methods=['POST'])
def discord_send():
    """Relays pre-built Discord message batches (content + embeds, already
    chunked client-side to fit Discord's 10-embeds/message limit) to the
    user's saved webhook. The frontend does all the formatting - this just
    holds the secret webhook URL server-side and paces the requests so a
    scan with many hits doesn't trip Discord's rate limit."""
    from dotenv import load_dotenv
    load_dotenv(override=True)
    webhook_url = os.getenv("DISCORD_WEBHOOK_URL")
    if not webhook_url:
        return jsonify({"error": "No Discord webhook configured - add one in the Credentials drawer."}), 400
    if not webhook_url.startswith(DISCORD_WEBHOOK_PREFIXES):
        return jsonify({"error": "Saved webhook URL looks invalid - re-save it in the Credentials drawer."}), 400

    payload = request.get_json(silent=True) or {}
    batches = payload.get('batches')
    if not isinstance(batches, list) or not batches:
        return jsonify({"error": "No content to send."}), 400
    if len(batches) > 20:
        return jsonify({"error": "Too many messages at once."}), 400

    sent = 0
    for batch in batches:
        if not isinstance(batch, dict):
            continue
        body = {}
        if batch.get('content'):
            body['content'] = str(batch['content'])[:2000]
        embeds = batch.get('embeds')
        if isinstance(embeds, list) and embeds:
            body['embeds'] = embeds[:10]
        if not body:
            continue

        try:
            res = requests.post(webhook_url, json=body, timeout=15)
            if res.status_code == 429:
                retry_after = 1
                try:
                    retry_after = float((res.json() or {}).get('retry_after', 1))
                except Exception:
                    pass
                time.sleep(min(retry_after, 5))
                res = requests.post(webhook_url, json=body, timeout=15)
        except Exception as e:
            return jsonify({"error": f"Request to Discord failed: {str(e)[:120]}", "sent": sent}), 502

        if res.status_code not in (200, 204):
            return jsonify({"error": f"Discord returned HTTP {res.status_code}: {res.text[:200]}", "sent": sent}), 502

        sent += 1
        time.sleep(0.4)

    return jsonify({"success": True, "sent": sent})

if __name__ == '__main__':
    debug_mode = os.getenv("FLASK_DEBUG", "0") == "1"
    app.run(debug=debug_mode, port=8000, threaded=True)
