"""Private synthetic-only paced HLS witness; does not call the application."""
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
import secrets
import stat
from threading import BoundedSemaphore, Lock, Thread
from time import monotonic, sleep

CHUNK = 64 * 1024
BODY_MIN = 4 * CHUNK
PART = re.compile(r"source-\d+\.[a-z0-9]+\.part-Frag\d+\.part\Z")
SEGMENT = re.compile(r"s\d{6}\.ts\Z")
JOB = re.compile(r"[0-9a-f]{32}\Z")
HEX = re.compile(r"[0-9a-f]{64}\Z")
COND = frozenset(("range", "if-range", "if-match", "if-none-match", "if-modified-since",
                  "if-unmodified-since", "cookie", "authorization"))
FIXTURE = (2_304_308_480, 307, "d6031daecc6da733d9eff9e0d6bf41eba2a6e9373858e87092ef86f9b1e0809f",
           "1b32a21929c9cbcd013102b4e6ba2b2d6023ae1a2be595556c714cc945fc4b04")


class Blocked(RuntimeError):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def check(condition, code):
    if not condition:
        raise Blocked(code)


def safe(path, mode):
    st = path.lstat()
    check(mode(st.st_mode) and not getattr(st, "st_file_attributes", 0) & 0x400,
          "unsafe_owned_path")
    return st


def object_only(pairs):
    result = {}
    for k, v in pairs:
        check(k not in result, "duplicate_owner_field")
        result[k] = v
    return result


def checked_owner(directory, job_id, digest):
    safe(directory, stat.S_ISDIR)
    marker = directory / "owner.json"
    check(safe(marker, stat.S_ISREG).st_size <= 1024, "owner_size")
    with marker.open("rb") as f:
        owner = json.loads(f.read(1025), object_pairs_hook=object_only)
    check(owner == {"job_id": job_id, "request_digest": digest}, "owner_mismatch")


def fixture_inputs(folder, playlist, manifest, read_prefix, *, lock=FIXTURE):
    """Recompute ordered identity and verify size/prefix for each item; stager hashed full bytes."""
    safe(folder, stat.S_ISDIR)
    records = manifest["segments"]
    names = [x["name"] for x in records]
    ledger = hashlib.sha256(json.dumps(records, sort_keys=True, separators=(",", ":")).encode("ascii")).hexdigest()
    check((sum(r["bytes"] for r in records), len(records), hashlib.sha256(playlist).hexdigest(), ledger)
          == lock, "fixture_identity")
    check(playlist.startswith(b"#EXTM3U\n") and b"#EXT-X-ENDLIST\n" in playlist and
          not re.search(rb"#EXT-X-(?:KEY|SESSION-KEY|MAP|BYTERANGE)", playlist), "fixture_shape")
    playable = [line for line in playlist.decode("ascii").splitlines() if line and not line.startswith("#")]
    check(playable == names and len(set(names)) == len(names)
          and len({x["sha256"] for x in records}) == len(records), "fixture_names")
    assets, prefixes = {}, set()
    for i, r in enumerate(records):
        name, size, sha = r["name"], r["bytes"], r["sha256"]
        check(SEGMENT.fullmatch(name) and name == f"s{i:06d}.ts" and HEX.fullmatch(sha)
              and BODY_MIN * 2 <= size <= 16 * 1024 * 1024 and size % 188 == 0, "fixture_record")
        path = folder / name
        check(safe(path, stat.S_ISREG).st_size == size, "fixture_member_size")
        prefix = hashlib.sha256(read_prefix(path, CHUNK)).hexdigest()
        check(prefix not in prefixes, "fixture_prefix_collision")
        prefixes.add(prefix)
        assets[name] = (path, size, sha, prefix)
    return assets


@dataclass
class Visit:
    name: str
    size: int
    sent: int = 0
    done: bool = False
    finished_at: float = 0.0
    failure: bool = False
    hold_until: float = 0.0


class PacedOrigin:
    def __init__(self, playlist, assets):
        self.playlist, self.assets = playlist, assets
        self.nonce, self.lock = secrets.token_hex(16), Lock()
        self.log = []
        self.rejects = self.manifests = 0
        self._reject_codes, self._reject_samples = Counter(), []
        self._diagnostic_started = monotonic()
        self._cancel_ack_at = None
        self._first_reject_guard = None
        self.click_at = self.total_starts = self.all_starts = self.all_active = 0
        self.active, self.outcomes = {}, Counter()
        self.slots = BoundedSemaphore(8)
        source = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"

            def log_message(self, *args):
                pass

            def do_HEAD(self):
                source.handle(self, head=True)

            def do_GET(self):
                source.handle(self, head=False)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = Thread(target=self.server.serve_forever, kwargs={"poll_interval": .05}, daemon=True)
        self.host = f"127.0.0.1:{self.server.server_port}"
        self.url = f"http://{self.host}/hls/{self.nonce}/index.m3u8"

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(.5)

    def _offset_ms(self, timestamp):
        return round((timestamp - self._diagnostic_started) * 1000, 3)

    def _reject_locked(self, reason, head, route, started, *, header_kinds=(), io_kind=None, error_number=None):
        # This is additive diagnostic evidence. The same rejection decisions stay fatal.
        self.rejects += 1
        self._reject_codes[reason] += 1
        if len(self._reject_samples) < 12:
            self._reject_samples.append({
                "reason": reason,
                "method": "HEAD" if head else "GET",
                "objectClass": route,
                "requestMs": self._offset_ms(started),
                "rejectMs": self._offset_ms(monotonic()),
                "acceptedHandlersActive": self.all_active,
                "mediaHandlersActive": len(self.active),
                "mediaRequestsAdmitted": self.total_starts,
                "prohibitedHeaderKinds": list(header_kinds),
                "ioKind": io_kind,
                "errorNumber": error_number,
            })

    def note_cancel_acknowledged(self):
        # Call only after the GUI Cancel handler acknowledged the actual click.
        with self.lock:
            if self._cancel_ack_at is None:
                self._cancel_ack_at = monotonic()

    def _rejection_snapshot_locked(self, capture):
        return {
            "capturedAt": capture,
            "rejectionCount": self.rejects,
            "reasonCounts": dict(self._reject_codes),
            "samples": list(self._reject_samples),
            "clickLatchMs": self._offset_ms(self.click_at) if self.click_at else None,
            "guiCancelAckMs": self._offset_ms(self._cancel_ack_at) if self._cancel_ack_at else None,
            "acceptedRequestCount": self.all_starts,
            "acceptedHandlersActive": self.all_active,
            "mediaRequestCount": self.total_starts,
            "concurrentHandlerCap": 8,
            "mediaRequestBudget": 400,
        }

    def rejection_diagnostics(self):
        with self.lock:
            if self._first_reject_guard is not None:
                return self._first_reject_guard
            return self._rejection_snapshot_locked("failing_arm_snapshot") if self.rejects else None

    def handle(self, handler, *, head):
        started = monotonic()
        prefix = f"/hls/{self.nonce}/"
        path_matches = handler.path.startswith(prefix)
        name = handler.path.removeprefix(prefix)
        route = ("playlist" if name == "index.m3u8" else
                 "asset" if name in self.assets else "unknown")
        handler.connection.settimeout(2.0)
        reason = None
        header_kinds = ()
        if not path_matches:
            reason = "wrong_nonce_or_route"
        elif route == "unknown":
            reason = "unknown_object"
        elif handler.headers.get_all("Host") != [self.host]:
            reason = "unexpected_host"
        elif header_kinds := tuple(sorted({key.lower() for key in handler.headers if key.lower() in COND})):
            reason = "prohibited_request_header"
        elif not self.slots.acquire(blocking=False):
            reason = "concurrent_handler_limit"
        if reason:
            with self.lock:
                self._reject_locked(reason, head, route if path_matches else "unknown", started,
                                    header_kinds=header_kinds)
            handler.send_error(400)
            return
        with self.lock:
            self.all_starts += 1
            self.all_active += 1
        visit = None
        metadata_io_step = "head_response" if head else "playlist_headers"
        try:
            if name == "index.m3u8":
                size, media_type = len(self.playlist), "application/vnd.apple.mpegurl"
            else:
                path, size, _sha, _prefix = self.assets[name]
                media_type = "video/mp2t"
                if not head:
                    with self.lock:
                        if self.total_starts >= 400:
                            self._reject_locked("media_request_limit", head, route, started)
                            return
                        self.total_starts += 1
                        visit = Visit(name, size)
                        self.active[self.total_starts] = visit
                        ident = self.total_starts
            handler.send_response(200)
            handler.send_header("Content-Type", media_type)
            handler.send_header("Content-Length", str(size))
            handler.send_header("Cache-Control", "no-store")
            handler.send_header("Connection", "close")
            handler.end_headers()
            if head:
                return
            if visit is None:
                metadata_io_step = "playlist_body"
                check(handler.wfile.write(self.playlist) == size, "short_manifest_write")
                with self.lock:
                    self.manifests += 1
                return
            deadline = monotonic() + 14.0
            whole, prefix_digest = hashlib.sha256(), hashlib.sha256()
            with path.open("rb") as stream:
                while chunk := stream.read(CHUNK):
                    while True:
                        with self.lock:
                            hold = visit.hold_until - monotonic()
                        if hold <= 0:
                            break
                        sleep(min(.02, hold))
                    check(monotonic() < deadline, "transport_body_deadline")
                    check(handler.wfile.write(chunk) == len(chunk), "short_body_write")
                    with self.lock:
                        visit.sent += len(chunk)
                        initial = visit.sent == len(chunk)
                    if initial:
                        prefix_digest.update(chunk)
                        check(prefix_digest.hexdigest() == _prefix, "served_prefix_changed")
                    whole.update(chunk)
                    sleep(.040)
            check(visit.sent == size and whole.hexdigest() == _sha, "served_body_changed")
        except (OSError, Blocked) as err:
            if visit is not None:
                with self.lock:
                    visit.failure = True
            else:
                io_kind = ("timeout" if isinstance(err, TimeoutError) else
                           "broken_pipe" if isinstance(err, BrokenPipeError) else
                           "connection_reset" if isinstance(err, ConnectionResetError) else
                           "connection_aborted" if isinstance(err, ConnectionAbortedError) else
                           "bounded_write_failed" if isinstance(err, Blocked) else "other_io_error")
                number = getattr(err, "winerror", None) or getattr(err, "errno", None)
                if type(number) is not int or not 0 <= number <= 65535:
                    number = None
                with self.lock:
                    self._reject_locked(metadata_io_step + "_failure", head, route, started,
                                        io_kind=io_kind, error_number=number)
        finally:
            with self.lock:
                if visit is not None:
                    visit.done = True
                    visit.finished_at = monotonic()
                    self.log.append(visit)
                    del self.active[ident]
                self.all_active -= 1
            self.slots.release()

    def reserve(self, prefix_digest):
        """A short hold prevents completion between the witness and the actual UI click."""
        with self.lock:
            now = monotonic()
            if self.rejects or self.manifests < 1 or self.click_at:
                return None
            matches = [(ident, v) for ident, v in self.active.items()
                       if self.assets[v.name][3] == prefix_digest and not v.failure
                       and BODY_MIN <= v.sent <= v.size - 2 * CHUNK]
            if len(matches) != 1:
                return None
            ident, v = matches[0]
            if any(x.name == v.name for x in self.log):
                return None
            v.hold_until = now + .55
            return ident, now, v.sent, v.size

    @contextmanager
    def for_click(self, token):
        ident, observed_at, sent, _ = token
        with self.lock:
            now = monotonic()
            v = self.active.get(ident)
            check(v is not None and now - observed_at < .35 and now < v.hold_until and
                  not v.failure and sent <= v.sent < v.size and not self.click_at, "stale_active_witness")
            self.click_at = now
        try:
            yield now
        finally:
            with self.lock:
                if (active := self.active.get(ident)) is not None:
                    active.hold_until = 0.0

    def poll(self):
        with self.lock:
            if self.rejects and self._first_reject_guard is None:
                self._first_reject_guard = self._rejection_snapshot_locked("first_origin_guard")
            check(not self.rejects, "origin_rejection")
            check(not any(v.failure and v.finished_at < self.click_at for v in self.log),
                  "preclick_origin_failure")
            # Count every accepted request across the post-cancel dwell, including
            # HEAD and manifests. A late metadata probe cannot masquerade as quiet.
            return (self.all_active, self.all_starts, self.manifests,
                    sum(v.sent for v in self.log) + sum(v.sent for v in self.active.values()))


def witness(origin, directory, job_id, digest, read_prefix):
    if not directory.is_dir():
        return None
    check(JOB.fullmatch(job_id) and HEX.fullmatch(digest) and
          directory.name == f".myvideoapp-{job_id}.tmp", "owner_name")
    try:
        checked_owner(directory, job_id, digest)
    except FileNotFoundError:
        return None
    for fragment in directory.iterdir():
        if not PART.fullmatch(fragment.name):
            continue
        try:
            st = safe(fragment, stat.S_ISREG)
            if st.st_size < CHUNK:
                continue
            sha = hashlib.sha256(read_prefix(fragment, CHUNK)).hexdigest()
        except FileNotFoundError:
            continue
        except PermissionError:
            origin.outcomes["sharing_denied"] += 1
            continue
        if token := origin.reserve(sha):
            return token, fragment.name, st.st_size, sha
    return None


def request_digest(url, resolved, quality="highest", output="original"):
    return hashlib.sha256(json.dumps([url, str(resolved), quality, output], ensure_ascii=True).encode()).hexdigest()

