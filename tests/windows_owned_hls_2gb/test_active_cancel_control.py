import hashlib
from contextlib import closing
from http.client import HTTPConnection
import json
from pathlib import Path
import os
import subprocess
import sys
import tempfile
from time import sleep
import unittest

import active_cancel_witness as w
from native_active_cancel_control import accepted_child, SCHEMA
from windows_cancel_native import EngineSubprocessWitness


def prefix(path, amount):
    with path.open("rb") as f:
        first = f.read(amount)
        if len(first) != amount:
            raise OSError("short_file")
        return first


class LocalTransport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        location = os.getenv("OWNED_LOCKED_FIXTURE")
        if not location:
            raise unittest.SkipTest("provide an already-existing exact owned fixture")
        work = Path(location)
        base = work / "fixture"
        cls.playlist = (base / "index.m3u8").read_bytes()
        manifest = json.loads((work / "fixture-manifest.json").read_text())
        cls.assets = w.fixture_inputs(base, cls.playlist, manifest, prefix)

    def session(self):
        return w.PacedOrigin(self.playlist, self.assets)

    def response(self, origin, name="s000000.ts", *, nonce=None, headers=None):
        host, port = origin.host.split(":")
        c = HTTPConnection(host, int(port), timeout=3)
        c.request("GET", f"/hls/{nonce or origin.nonce}/{name}", headers=headers or {})
        return c, c.getresponse()

    def prepare(self, origin):
        c, r = self.response(origin, "index.m3u8")
        with closing(c), r:
            self.assertEqual(200, r.status)
            self.assertEqual("no-store", r.getheader("Cache-Control"))
            self.assertEqual(self.playlist, r.read())

    def owned(self, tmp):
        job, digest = "a" * 32, "b" * 64
        d = Path(tmp) / (".myvideoapp-" + job + ".tmp")
        d.mkdir()
        (d / "owner.json").write_text(json.dumps({"job_id": job, "request_digest": digest}))
        return d, job, digest

    def started(self, origin):
        self.prepare(origin)
        c, r = self.response(origin)
        self.assertEqual(200, r.status)
        body = r.read(w.BODY_MIN)
        self.assertEqual(w.BODY_MIN, len(body))
        return c, r, body

    def test_actual_fixture_admission(self):
        self.assertEqual(307, len(self.assets))
        self.assertEqual(2_304_308_480, sum(v[1] for v in self.assets.values()))
        self.assertEqual(307, len({v[3] for v in self.assets.values()}))

    def test_real_incomplete_next_to_owned_part(self):
        with tempfile.TemporaryDirectory() as tmp, self.session() as origin:
            d, job, digest = self.owned(tmp)
            c, r, body = self.started(origin)
            with closing(c), r:
                (d / "source-0.mp4.part-Frag1.part").write_bytes(body[:w.CHUNK])
                token, _, size, digest = w.witness(origin, d, job, digest, prefix)
                self.assertEqual(w.CHUNK, size)
                self.assertEqual(hashlib.sha256(body[:w.CHUNK]).hexdigest(), digest)
                self.assertLessEqual(w.BODY_MIN, token[2])
                self.assertLess(token[2], token[3])
                with origin.for_click(token) as elapsed:
                    self.assertGreater(elapsed, 0)

    def test_headers_or_empty_part_never_pass(self):
        with tempfile.TemporaryDirectory() as tmp, self.session() as origin:
            d, job, digest = self.owned(tmp)
            self.prepare(origin)
            c, r = self.response(origin)
            with closing(c), r:
                (d / "source-0.mp4.part-Frag1.part").touch()
                self.assertIsNone(w.witness(origin, d, job, digest, prefix))

    def test_bad_owner_never_passes(self):
        with tempfile.TemporaryDirectory() as tmp, self.session() as origin:
            d, job, digest = self.owned(tmp)
            (d / "owner.json").write_text('{"job_id":"foreign"}')
            with self.assertRaisesRegex(w.Blocked, "owner_mismatch"):
                w.witness(origin, d, job, digest, prefix)

    def test_stale_latch_never_passes(self):
        with tempfile.TemporaryDirectory() as tmp, self.session() as origin:
            d, job, digest = self.owned(tmp)
            c, r, body = self.started(origin)
            with closing(c), r:
                (d / "source-0.mp4.part-Frag1.part").write_bytes(body[:w.CHUNK])
                token, *_ = w.witness(origin, d, job, digest, prefix)
                sleep(.58)
                with self.assertRaisesRegex(w.Blocked, "stale_active_witness"):
                    with origin.for_click(token):
                        self.fail("expired proof")

    def test_wrong_nonce_or_range_is_rejected(self):
        for kwargs in ({"nonce": "0" * 32}, {"headers": {"Range": "bytes=0-255"}}):
            with self.session() as origin:
                c, r = self.response(origin, **kwargs)
                with closing(c), r:
                    self.assertEqual(400, r.status)
                with self.assertRaisesRegex(w.Blocked, "origin_rejection"):
                    origin.poll()

    def test_head_is_measured_as_post_cancel_origin_reactivation(self):
        with self.session() as origin:
            self.prepare(origin)
            _, starts_before, manifests_before, bytes_before = origin.poll()
            host, port = origin.host.split(":")
            c = HTTPConnection(host, int(port), timeout=3)
            with closing(c):
                c.request("HEAD", f"/hls/{origin.nonce}/s000000.ts")
                with c.getresponse() as r:
                    self.assertEqual(200, r.status)
                    self.assertEqual(b"", r.read())
            _, starts_after, manifests_after, bytes_after = origin.poll()
            self.assertEqual(starts_before + 1, starts_after)
            self.assertEqual(manifests_before, manifests_after)
            self.assertEqual(bytes_before, bytes_after)

    def test_unrelated_or_wrong_prefix_is_not_evidence(self):
        with tempfile.TemporaryDirectory() as tmp, self.session() as origin:
            d, job, digest = self.owned(tmp)
            c, r, body = self.started(origin)
            with closing(c), r:
                (d / "source-0.mp4.part").write_bytes(body[:w.CHUNK])
                self.assertIsNone(w.witness(origin, d, job, digest, prefix))
                (d / "source-0.mp4.part-Frag1.part").write_bytes(b"x" * w.CHUNK)
                self.assertIsNone(w.witness(origin, d, job, digest, prefix))

    def test_complete_http_body_is_not_active(self):
        with tempfile.TemporaryDirectory() as tmp, self.session() as origin:
            d, job, digest = self.owned(tmp)
            self.prepare(origin)
            c, r = self.response(origin)
            with closing(c), r:
                body = r.read()
                self.assertEqual(self.assets["s000000.ts"][1], len(body))
                self.assertEqual(self.assets["s000000.ts"][2], hashlib.sha256(body).hexdigest())
                (d / "source-0.mp4.part-Frag1.part").write_bytes(body[:w.CHUNK])
                self.assertIsNone(w.witness(origin, d, job, digest, prefix))


class EntryPolicies(unittest.TestCase):
    def test_child_roles_are_command_and_path_exact(self):
        root = Path("/x/isolated")
        proxy = EngineSubprocessWitness(None, root)
        command = [str(root / "runtime" / "python" / "python.exe"), "-I", "-B",
                   str(root / "desktop" / "engine.py"), "--extract-worker"]
        self.assertEqual("extract", proxy.classify(command))
        self.assertEqual("unexpected", proxy.classify(command[:-1]))
        self.assertEqual("unexpected", proxy.classify(["/other/ffmpeg.exe", "-version"]))
        self.assertEqual("ffmpeg-version", proxy.classify([str(root / "runtime/ffmpeg/ffmpeg.exe"), "-version"]))

    def test_output_attestation_excludes_incomplete_or_fabricated_status(self):
        observed = {"schema": SCHEMA, "phase": "done", "status": "active_cancel_observed",
                    "witness": {"sameActiveAsset": True, "ownedMarkerMatched": True,
                                "visibleNativeCancel": True, "storedPrefixBytes": w.CHUNK,
                                "prefixSha256": "0" * 64, "remoteBodyBytesAtLatch": w.BODY_MIN,
                                "assetBytes": w.BODY_MIN * 32, "stagedFileBytesAtRead": w.CHUNK, "clickAgeMs": 30},
                    "terminal": {"uiAndDbCancelled": True, "cancelEventOrder": True, "committedOutput": False,
                                 "resourceGatesQuiet": True, "knownNativeChildrenExited": 3,
                                 "postClickOriginDwellMs": 1050.1, "endToQuietDwellMs": 3384.1},
                    "cleanup": {"classification": "shipping_double_part_residue_reproduced",
                                "remainingOwnedFragments": 1}}
        self.assertTrue(accepted_child(observed))
        self.assertFalse(accepted_child({**observed, "witness": None}))
        self.assertFalse(accepted_child({**observed, "cleanup": {**observed["cleanup"], "remainingOwnedFragments": 0}}))
        self.assertFalse(accepted_child({**observed, "terminal": {**observed["terminal"], "postClickOriginDwellMs": 999}}))
        self.assertFalse(accepted_child({**observed, "witness": {**observed["witness"], "remoteBodyBytesAtLatch": 7}}))
 
    def test_nonwindows_cli_refuses_before_report(self):
        if sys.platform == "win32":
            self.skipTest("non-Windows negative")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            script = Path(__file__).with_name("native_active_cancel_control.py")
            outcome = subprocess.run([sys.executable, "-I", "-B", str(script), "child",
                                      "--stage", tmp, "--report", str(root / "must-not-exist.json")],
                                     capture_output=True, text=True, timeout=4)
            self.assertEqual(3, outcome.returncode)
            self.assertEqual([], list(root.iterdir()))


if __name__ == "__main__":
    unittest.main(verbosity=2)

