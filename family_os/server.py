from __future__ import annotations

import argparse
import ssl
import hmac
import json
import mimetypes
import os
import secrets
import threading
import time
from http.cookies import SimpleCookie
from contextlib import contextmanager, nullcontext
from types import SimpleNamespace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

from . import voice
from .camera import Watcher
from .brief import add_event, ask, evening_brief
from .core import ConsequenceEngine, FamilyStore, Fact, ModelInterpreter, RuleParser, parse_time, now_local
from .providers import CloudCliProvider, provider_from_environment, ProviderError
from .visual_memory import VisualMemory
from .photos import PhotoCapture
from .trial import TrialJournal, MorningOutcomes
from .guarded_inference import GuardedPhotoProvider, GuardedLocalProvider
from scripts import model_resources


ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"


class PendingParser:
    name = "saved; waiting for interpretation"

    def parse(self, text, observed_at):
        return [Fact("note", "household note", "pending_interpretation", text, 1.0)]


class App:
    def __init__(self, database: Path):
        self.lock = threading.RLock()
        # Model requests queue behind each other here; self.lock is released
        # while one waits for the model so pages and quick edits keep working.
        self.inference_lock = threading.Lock()
        self.store = FamilyStore(database)
        self.trial = TrialJournal(self.store)
        self.outcomes = MorningOutcomes(self.store)
        self.visual_memory = VisualMemory(self.store)
        self.photos = PhotoCapture(self.store, self.visual_memory, database.parent / (database.stem + "-photos"))
        self.provider = provider_from_environment()
        # Every explicit model request uses the same bounded GPU lifecycle.
        self.guarded_provider = GuardedLocalProvider(self.provider) if self.provider else None
        self.resource_message = ""
        self.configure()
        if self.provider:
            self.provider.preflight = self.require_capacity
            self.guarded_provider.release_lock = self.lock
        self.session_token = None  # no passcode: this computer only
        self.login_failures = {}
        self.cameras = None  # a camera.Watcher when the server is started with --camera

    def set_passcode(self, passcode: str) -> None:
        """Require a household passcode from other devices. The cookie holds a derived token, never the passcode."""
        secret = self.store.setting("session_secret") or secrets.token_hex(32)
        self.store.set_setting("session_secret", secret)
        self.session_token = hmac.new(secret.encode(), passcode.encode(), "sha256").hexdigest()

    def login(self, client: str, passcode) -> str | None:
        """The session token for a correct passcode, None when wrong; PermissionError while locked out."""
        count, until = self.login_failures.get(client, (0, 0.0))
        if time.monotonic() < until:
            raise PermissionError("Too many wrong passcodes. Wait a minute and try again.")
        secret = self.store.setting("session_secret")
        offered = hmac.new(secret.encode(), str(passcode).encode(), "sha256").hexdigest()
        if hmac.compare_digest(offered, self.session_token):
            self.login_failures.pop(client, None)
            return self.session_token
        count += 1
        # ponytail: in-memory per-address lockout; enough for a home network, not for internet exposure
        self.login_failures[client] = (0, time.monotonic() + 60) if count >= 5 else (count, 0.0)
        return None

    def configure(self, talk: str | None = None) -> dict:
        """The model switch. talk: 'local' (Qwen) or 'cloud' (text only, via the claude command line).
        Pictures are always read by Qwen on this computer."""
        talk = talk or self.store.setting("talk_model") or os.environ.get("FAMILY_OS_TALK", "local")
        if talk not in {"local", "cloud"}:
            raise ValueError("talk must be local or cloud")
        self.store.set_setting("talk_model", talk)
        self.talk = talk
        text = CloudCliProvider() if talk == "cloud" else self.guarded_provider
        self.parser = ModelInterpreter(text, fallback=RuleParser()) if text else RuleParser()
        self.engine = ConsequenceEngine(text)
        return {"talk": talk, "talk_model": text.name if text else "rules",
                "pictures_leave_this_computer": False}

    def picture_reader(self, in_session: bool = False):
        """The provider that turns a picture into item/place text; None when it cannot run now.
        in_session: the caller wraps the call in model_session(pictures=True)."""
        if not self.guarded_provider or not self._qwen_ok():
            return None
        if in_session:
            return self.guarded_provider
        guarded = GuardedPhotoProvider(self.provider)
        guarded.release_lock = self.lock
        return guarded

    @contextmanager
    def model_session(self, pictures: bool = False):
        """Load the model at most once for a whole save or check."""
        if not self.guarded_provider or (self.talk == "cloud" and not pictures):
            yield
            return
        with self.guarded_provider.session():
            yield
        if self.guarded_provider.last_session.get("release_error"):
            self.resource_message = "Model release could not be verified. Use Release VRAM and check resources."

    def resources(self) -> dict:
        with self.lock:
            paused = self.store.setting("model_paused", "false") == "true"
        result = {"paused": paused,
                  "model": self.provider.model if self.provider else None, "required_free_mib": 22528,
                  "resident": False, "model_vram_mib": None, "can_run": False}
        if self.guarded_provider and self.guarded_provider.last_resources:
            result["last_inference"] = self.guarded_provider.last_resources
        if self.guarded_provider and self.guarded_provider.last_session:
            result["last_session"] = self.guarded_provider.last_session
        try:
            result.update(model_resources.gpu_memory())
            if self.provider and self.provider.kind == "ollama":
                residents = model_resources.resident_models(self.provider.base_url)
                selected = next((r for r in residents if r.get("name") == self.provider.model or r.get("model") == self.provider.model), None)
                result["resident"] = selected is not None
                result["model_vram_mib"] = round(selected.get("size_vram", 0) / 1048576) if selected else 0
                # An already resident model must not count against its own load
                # budget. This is a snapshot, never a GPU reservation.
                result["can_run"] = not result["paused"] and result["free_mib"] + result["model_vram_mib"] >= 22528
            elif self.provider:
                result["error"] = "Automatic VRAM ownership checks and release currently support Ollama only. Use rules or manage LM Studio manually."
        except (RuntimeError, OSError, ValueError) as error:
            result["error"] = str(error)
        return result

    def require_capacity(self):
        status = self.resources()
        if not status["can_run"]:
            self.resource_message = "Model use is paused." if status["paused"] else status.get("error", "Insufficient free VRAM; note saved for later interpretation.")
            raise ProviderError(self.resource_message)
        self.resource_message = ""

    @property
    def text_model(self) -> bool:
        """Whether notes and advice go through a model at all (else plain rules)."""
        return self.talk == "cloud" or bool(self.provider)

    def allowed(self):
        """Whether the talk/notes/advice model can run now (cloud mode needs no graphics memory)."""
        return self.talk == "cloud" or self._qwen_ok()

    def _qwen_ok(self):
        if not self.provider:
            return True
        try:
            self.require_capacity()
            return True
        except ProviderError:
            return False

    def evaluate(self, at=None, persist=True):
        if self.allowed():
            return self.engine.evaluate(self.store, at, persist=persist)
        return ConsequenceEngine().evaluate(self.store, at, persist=persist)

    def capture(self, text):
        with self.model_session():
            return self._capture(text)

    def capture_soon(self, text):
        """Save a note at once and let the model read it in the background, for callers that cannot wait."""
        if not self.text_model:
            return self.store.add_note(text, self.parser, now_local())
        rows = self.store.add_note(text, PendingParser(), now_local())

        def work():
            try:
                with self.inference_lock, self.lock, self.model_session():
                    self.interpret_pending()
            except ProviderError:
                pass  # the note stays queued for the next check

        threading.Thread(target=work, daemon=True).start()
        return rows

    def check(self):
        with self.model_session():
            self.interpret_pending()
            self.store.outstanding_suggestion() or self.evaluate()

    def _capture(self, text):
        at = now_local()
        if self.text_model and self.allowed():
            facts = self.parser.parse(text, at)
            if self.parser.last_error:
                rows = self.store.add_note(text, PendingParser(), at)
                self.resource_message = "Note saved and queued; model interpretation did not finish."
                # Do not immediately load the model again for advice after a failure.
                return rows, None
            parsed = SimpleNamespace(parse=lambda text, at: facts)
            rows = self.store.add_note(text, parsed, at)
        else:
            rows = self.store.add_note(text, self.parser if not self.text_model else PendingParser(), at)
        return rows, self.evaluate()

    def interpret_pending(self):
        if not self.allowed():
            return
        for row in self.store.active():
            if row["predicate"] != "pending_interpretation":
                continue
            observed_at = parse_time(row["observed_at"])
            facts = self.parser.parse(row["raw_text"], observed_at)
            if getattr(self.parser, "last_error", None):
                # A rules fallback is not successful interpretation of this queue item.
                # Keep the original timestamp and avoid inserting fallback duplicates.
                self.resource_message = "Note remains queued; model interpretation did not finish."
                break
            parsed = SimpleNamespace(parse=lambda text, at: facts)
            self.store.add_note(row["raw_text"], parsed, observed_at)
            self.store.mutate(row["id"], "complete")

    def state(self):
        observations=self.store.active()
        views={item['id']:item for item in self.store.reasoning_facts()}
        for item in observations:
            view=views.get(item['id'])
            if view:
                item['freshness']=view['freshness']
                if view.get('time_scope'):item['time_scope']=view['time_scope']
                if view.get('recurrence_event_id') and item['predicate']=='scheduled_for':item['next_occurrence']=view['occurrence_date']
        return {"mode": self.mode, "observations": observations,
                "suggestion": self.store.outstanding_suggestion(), "limitations": self.limitations,
                "resource_message": self.resource_message,
                "last_checked": self.store.setting("last_checked") or None}

    @property
    def mode(self) -> str:
        return f"{self.parser.name}; {self.engine.mode}"

    @property
    def limitations(self) -> str:
        if not self.text_model:
            return "Notes use transparent limited rules; unmatched notes remain unstructured. Family OS cannot observe or track unseen household changes."
        if getattr(self.parser, "last_error", None) or self.engine.last_error:
            return "The local model was unavailable or rejected, so Family OS safely fell back to limited rules or silence. It cannot track unseen changes."
        return "Local model outputs are schema-checked and evidence-gated. This remains an evaluation prototype and cannot observe or track unseen household changes."


class Handler(BaseHTTPRequestHandler):
    app: App

    def log_message(self, format: str, *args) -> None:
        return

    def body(self) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        if length < 0 or length > 12 * 1024 * 1024:
            raise ValueError("Request is too large")
        value = json.loads(self.rfile.read(length) or b"{}")
        if not isinstance(value, dict):
            raise ValueError("Request must be an object")
        return value

    def send_json(self, payload, status=200):
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    # Requests that may call the model, or release it, wait their turn here
    # first. Lock order is always inference_lock, then lock.
    MODEL_PATHS = ("/api/notes", "/api/check", "/api/photos/detect", "/api/model/release", "/api/observations/", "/api/evaluate")

    def serialized(self, action):
        slow = urlparse(self.path).path.startswith(self.MODEL_PATHS)
        with self.app.inference_lock if slow else nullcontext(), self.app.lock:
            return action()

    LOOPBACK = ("127.0.0.1", "::1")
    OPEN_PAGES = ("/login.html", "/styles.css", "/manifest.json", "/icon.svg", "/icon-192.png", "/icon-512.png", "/icon-512-maskable.png")  # the sign-in page and what installing the app needs

    def admitted(self) -> bool:
        """Other devices need the household passcode; this computer does not."""
        token = self.app.session_token
        if token is None or self.client_address[0] in self.LOOPBACK:
            return True
        offered = SimpleCookie(self.headers.get("Cookie", "")).get("fos")
        return offered is not None and hmac.compare_digest(offered.value, token)

    def do_GET(self):
        path = urlparse(self.path).path
        if not self.admitted() and path not in self.OPEN_PAGES:
            if path.startswith("/api/"):
                return self.send_json({"error": "Enter the household passcode."}, 401)
            self.send_response(303)
            self.send_header("Location", "/login.html")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        return self.serialized(self.get)

    def sign_in(self):
        try:
            with self.app.lock:
                token = self.app.login(self.client_address[0], self.body().get("passcode", ""))
        except PermissionError as error:
            return self.send_json({"error": str(error)}, 429)
        except ValueError as error:
            return self.send_json({"error": str(error)}, 400)
        if token is None:
            return self.send_json({"error": "That passcode is not right."}, 401)
        data = b'{"ok": true}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Set-Cookie", f"fos={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age=2592000")
        self.end_headers()
        self.wfile.write(data)

    def get(self):
        parsed = urlparse(self.path)
        if parsed.path == "/api/trial":
            return self.send_json(self.app.trial.review())
        if parsed.path == "/api/outcomes":
            return self.send_json(self.app.outcomes.review())
        if parsed.path == "/api/outcomes/pattern":
            query = parse_qs(parsed.query)
            item, plan = (query.get(key, [""])[0].strip() for key in ("item", "plan"))
            if not plan or len(item) > 100 or len(plan) > 100:
                return self.send_json({"error": "Provide a plan word and an optional item, each up to 100 characters."}, 400)
            return self.send_json(self.app.outcomes.pattern(item, plan))
        if parsed.path == "/api/voice":
            return self.send_json({"available": voice.available()})
        if parsed.path == "/api/cameras":
            return self.send_json({"cameras": self.app.cameras.status if self.app.cameras else {}})
        if parsed.path == "/api/brief":
            return self.send_json(evening_brief(self.app.store, self.app.visual_memory))
        if parsed.path == "/api/items":
            return self.send_json({"items": self.app.visual_memory.items()})
        if parsed.path == "/api/photos":
            return self.send_json({"photos": self.app.photos.list_photos()})
        if parsed.path.startswith("/api/photos/"):
            try:
                row = self.app.photos.get(parsed.path.rsplit("/", 1)[1])
                data = Path(row['path']).read_bytes()
            except (ValueError, OSError):
                return self.send_error(404)
            self.send_response(200)
            self.send_header("Content-Type", "image/png" if row['path'].endswith('.png') else "image/jpeg")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
            return
        if parsed.path == "/api/state":
            self.send_json(self.app.state())
            return
        if parsed.path == "/api/objects/last-seen":
            item = parse_qs(parsed.query).get("item", [""])[0].strip()
            if not item or len(item) > 200:
                return self.send_json({"error": "Provide an item name of 1 to 200 characters."}, 400)
            return self.send_json(self.app.visual_memory.last_seen(item, now_local()))
        if parsed.path == "/api/model":
            return self.send_json(self.app.resources())
        if parsed.path == "/api/models":
            return self.send_json(self.app.configure(self.app.talk))
        if parsed.path == "/api/briefing":
            # Read-only dry run: no model calls, no new advice, no notifications.
            return self.send_json({**self.app.state(), "dry_run": True, "delivery_enabled": False,
                                   "pending_notes": sum(r["predicate"] == "pending_interpretation" for r in self.app.store.active())})
        if parsed.path.startswith("/api/evaluate"):
            query = dict(pair.split("=", 1) for pair in parsed.query.split("&") if "=" in pair)
            at = parse_time(query.get("at"))
            self.send_json({"at": at.isoformat(), "suggestion": self.app.evaluate(at, persist=False)})
            return
        path = WEB / ("index.html" if parsed.path == "/" else parsed.path.lstrip("/"))
        try:
            resolved = path.resolve()
            if WEB.resolve() not in resolved.parents and resolved != WEB.resolve():
                raise FileNotFoundError
            data = resolved.read_bytes()
        except (FileNotFoundError, IsADirectoryError):
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", mimetypes.guess_type(resolved.name)[0] or "application/octet-stream")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        # A page on another website must not be able to post into the household.
        origin = self.headers.get("Origin")
        if origin and urlparse(origin).netloc != self.headers.get("Host"):
            return self.send_json({"error": "Cross-site requests are not accepted."}, 403)
        if urlparse(self.path).path == "/api/login" and self.app.session_token is not None:
            return self.sign_in()
        if not self.admitted():
            return self.send_json({"error": "Enter the household passcode."}, 401)
        return self.serialized(self.post)

    def post(self):
        parsed = urlparse(self.path)
        try:
            if parsed.path == "/api/trial":
                return self.send_json(self.app.trial.save(self.body()))
            if parsed.path == "/api/outcomes":
                return self.send_json(self.app.outcomes.save(self.body()))
            payload = self.body()
            if parsed.path == "/api/models":
                with self.app.inference_lock, self.app.lock:  # never switch in the middle of a model request
                    return self.send_json(self.app.configure(payload.get("talk")))
            if parsed.path == "/api/model/release":
                self.app.store.set_setting("model_paused", "true")
                self.app.resource_message = "Model use is paused. Notes can still be saved."
                if not self.app.provider or self.app.provider.kind != "ollama":
                    return self.send_json({"paused": True, "error": "Automatic release supports Ollama only; manage other runtimes manually."}, 409)
                try:
                    released = model_resources.unload_model(self.app.provider.base_url, self.app.provider.model)
                    return self.send_json({**released, "paused": True, "resources": self.app.resources()})
                except (OSError, RuntimeError, ValueError) as error:
                    return self.send_json({"paused": True, "error": f"Model use paused, but release could not be verified: {error}"}, 503)
            if parsed.path == "/api/model/resume":
                self.app.store.set_setting("model_paused", "false")
                self.app.resource_message = ""
                return self.send_json(self.app.resources())
            if parsed.path == "/api/check":
                self.app.check()
                self.app.store.set_setting("last_checked", now_local().isoformat())
                return self.send_json(self.app.state())
            if parsed.path == "/api/calendar":
                add_event(self.app.store, payload.get("title"), payload.get("date"), payload.get("time") or "", bool(payload.get("weekly")))
                return self.send_json(evening_brief(self.app.store, self.app.visual_memory), 201)
            if parsed.path == "/api/voice":
                return self.send_json(voice.turn(self.app, payload))
            if parsed.path == "/api/say":
                return self.send_json(voice.speech(payload))
            if parsed.path == "/api/ask":
                return self.send_json(voice.typed(self.app, payload.get("question")))
            if parsed.path == "/api/items":
                return self.send_json({"items": self.app.visual_memory.add_item(payload.get("name"), payload.get("description"), payload.get("used_for"))}, 201)
            if parsed.path == "/api/rooms":
                room = str(payload.get("room", "")).strip()
                if not room or len(room) > 100:
                    return self.send_json({"error": "Name the room (1 to 100 characters)."}, 400)
                return self.send_json({"room": room, "layout": self.app.photos.room_layout(room, payload.get("layout") if "layout" in payload else None)})
            if parsed.path == "/api/items/delete":
                return self.send_json({"items": self.app.visual_memory.remove_item(payload.get("name", ""))})
            if parsed.path == "/api/photos":
                return self.send_json(self.app.photos.upload(payload), 201)
            if parsed.path == "/api/photos/delete":
                return self.send_json(self.app.photos.delete(str(payload.get("id", ""))))
            if parsed.path == "/api/photos/detect":
                reader = self.app.picture_reader()
                if not reader:
                    return self.send_json({"error": self.app.resource_message or "Picture reader unavailable; enter items manually."}, 409)
                result = self.app.photos.detect(str(payload.get('id','')), reader)
                return self.send_json({**result, 'resources': getattr(reader, 'last_resources', None)})
            if parsed.path == "/api/photos/confirm":
                if payload.get('reviewed') is not True:
                    raise ValueError("Review the objects before saving")
                rows = self.app.photos.confirm(str(payload.get('id','')), payload.get('objects'))
                return self.send_json({"observations": rows}, 201)
            if parsed.path == "/api/notes":
                text = str(payload.get("text", "")).strip()
                if not text:
                    return self.send_json({"error": "Note is required"}, 400)
                rows, suggestion = self.app.capture(text)
                return self.send_json({"observations": rows, "suggestion": suggestion, "state": self.app.state()}, 201)
            if parsed.path.startswith("/api/observations/"):
                observation_id = int(parsed.path.rsplit("/", 1)[1])
                parser = self.app.parser
                if payload.get("action") == "correct" and not self.app.allowed():
                    parser = PendingParser()
                rows = self.app.store.mutate(observation_id, payload.get("action", ""), parser, payload.get("text"))
                return self.send_json({"observations": rows})
            if parsed.path.startswith("/api/suggestions/"):
                suggestion_id = int(parsed.path.rsplit("/", 1)[1])
                rating = payload.get("rating", "")
                if rating not in {"useful", "not_useful", "already_done", "wrong_state"}:
                    return self.send_json({"error": "Unsupported feedback"}, 400)
                self.app.store.feedback(suggestion_id, rating)
                return self.send_json({"ok": True})
        except ProviderError as exc:
            return self.send_json({"error": str(exc)}, 503)
        except (ValueError, KeyError) as exc:
            return self.send_json({"error": str(exc)}, 400)
        self.send_error(404)


def require_safe_exposure(host: str, passcode: str | None) -> None:
    """Refuse to listen beyond this computer without a household passcode."""
    if host not in ("127.0.0.1", "localhost", "::1") and (not passcode or len(passcode) < 8):
        raise SystemExit("Listening on the home network requires a passcode of at least 8 characters "
                         "(--passcode-file or FAMILY_OS_PASSCODE). Nothing was started.")


def main():
    parser = argparse.ArgumentParser(description="Run the local Family OS prototype")
    parser.add_argument("--host", default="127.0.0.1", help="127.0.0.1 for this computer only; 0.0.0.0 for the home network (needs a passcode)")
    parser.add_argument("--port", default=8765, type=int)
    parser.add_argument("--db", default=str(ROOT / "data" / "family_os.db"))
    parser.add_argument("--passcode-file", help="text file holding the household passcode; keep it out of shared folders")
    parser.add_argument("--camera", action="append", default=[], metavar="ROOM=SOURCE",
                        help="watch a room: a stream address, a folder of pictures or a picture file; what the model sees is saved without review")
    parser.add_argument("--camera-every", default=300, type=int, help="seconds between looks (at least 60)")
    parser.add_argument("--cert-file", help="certificate (PEM) to serve https; phones need https to use the microphone")
    parser.add_argument("--key-file", help="private key (PEM) for --cert-file")
    args = parser.parse_args()
    passcode = os.environ.get("FAMILY_OS_PASSCODE")
    if args.passcode_file:
        passcode = Path(args.passcode_file).read_text(encoding="utf-8").strip()
    require_safe_exposure(args.host, passcode)
    Handler.app = App(Path(args.db))
    if passcode:
        Handler.app.set_passcode(passcode)
    if args.camera:
        cameras = dict(entry.split("=", 1) for entry in args.camera if "=" in entry)
        if len(cameras) != len(args.camera) or not Handler.app.provider:
            raise SystemExit("--camera needs ROOM=SOURCE entries and a local model (FAMILY_OS_PROVIDER). Nothing was started.")
        Handler.app.cameras = Watcher(Handler.app, cameras, max(60, args.camera_every)).start()
        print(f"Camera feed on for: {', '.join(cameras)} (saved without review)")
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    if args.cert_file:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(args.cert_file, args.key_file)
        # The handshake runs in each request's own thread, so one stalled or plain-http client cannot hold up the rest.
        server.socket = context.wrap_socket(server.socket, server_side=True, do_handshake_on_connect=False)
    print(f"Family OS running at {'https' if args.cert_file else 'http'}://{args.host}:{args.port}")
    print(f"Mode: {Handler.app.mode}; data: {Path(args.db).resolve()}")
    server.serve_forever()


if __name__ == "__main__":
    main()
