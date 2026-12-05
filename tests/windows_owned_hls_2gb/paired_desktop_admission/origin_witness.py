"""Passive timestamps around the existing audited, hash-checking LocalOrigin."""
import collections
import statistics
import time
from paired_provenance import r2
from paired_protocol import need


class AuditOrigin(r2.LocalOrigin):
    def __init__(self, folder, playlist, info, delay_ms):
        super().__init__(folder, playlist, info, delay_ms, verify_served_digests=True)
        owner = self
        self.intervals = collections.defaultdict(list)
        BaseHandler = self.server.RequestHandlerClass

        class Handler(BaseHandler):
            def start_stamp(self):
                self.audit_code = None
                self.headers_written = None
                self.request_start = time.perf_counter_ns()

            def send_response(self, code, message=None):
                self.audit_code = int(code)
                return super().send_response(code, message)

            def end_headers(self):
                super().end_headers()
                self.headers_written = time.perf_counter_ns()

            def handle_owned(self, head=False):
                found = r2.PATHNAME.fullmatch(self.path)
                self.start_stamp()
                try:
                    super().handle_owned(head)
                finally:
                    finish = time.perf_counter_ns()
                    if found:
                        nonce, name = found.groups()
                        with owner.lock:
                            if nonce in owner.arms:
                                owner.intervals[nonce].append((name, head, self.audit_code, self.request_start,
                                                               self.headers_written, finish))

        self.server.RequestHandlerClass = Handler

    def summarize_timing(self, nonce, audit):
        # Base validate waits for no ongoing response. The subclass's post-return
        # witness may arrive a few instructions later; wait outside timed region.
        until = time.monotonic() + 2
        with self.lock:
            count = len(self.intervals[nonce])
        while count != len(audit["requestAudit"]) and time.monotonic() < until:
            time.sleep(.02)
            with self.lock:
                count = len(self.intervals[nonce])
        with self.lock:
            events = list(self.intervals[nonce])
        matching = [x for x in events if not x[1] and x[2] == 200 and x[4] is not None]
        manifest = [x for x in matching if x[0] == "index.m3u8"]
        media = [x for x in matching if x[0] in self.by_name]
        # Optional telemetry must not weaken or redefine the independent body audit.
        if not manifest or len(events) != len(audit["requestAudit"]) or len(media) != audit["bodyCount"]:
            return None
        def ms(value):
            return value / 1_000_000
        def peak(start_index):
            active = highest = 0
            for _, delta in sorted([tick for row in media for tick in ((row[start_index], 1), (row[5], -1))]):
                active += delta
                highest = max(highest, active)
            return highest
        endpoints = [x for row in media for x in (row[3], row[5])]
        header_wait = [ms(row[4] - row[3]) for row in media]
        gaps = []
        last_end = -1
        for start, finish in sorted((x[3], x[5]) for x in media):
            if last_end >= 0 and start > last_end:
                gaps.append(ms(start - last_end))
            last_end = max(finish, last_end)
        return {
            "sourceRequestStartToLastHandlerReturnMs": ms(max(endpoints) - min(endpoints)),
            "medianManifestHandlerHeaderWaitMs": statistics.median(ms(x[4] - x[3]) for x in manifest),
            "medianAssetHandlerHeaderWaitMs": statistics.median(header_wait),
            "assetRequestHandlerPeak": peak(3),
            "outstandingAfterHeadersPeak": peak(4),
            "gapsBetweenAssetHandlersMs": sum(gaps),
            "isPassiveOriginWindowNotUnmixedNetworkTime": True,
        }
