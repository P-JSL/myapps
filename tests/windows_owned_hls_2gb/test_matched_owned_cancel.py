"""Data-only exact source verification, local owned cleanup, and fail-closed policy."""
import ast
import copy
from contextlib import closing
from email.message import Message
from http.client import HTTPConnection
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest

import active_cancel_witness as w
import matched_cancel_policy as policy
import matched_cancel_provenance as pv
from matched_owned_cancel import STOCK_TREE, STOCK_MANIFEST


def prefix(path,n):
    with path.open("rb") as f:
        return f.read(n)


def arm(role,cpu,variant,index):
    return {"schema":policy.SCHEMA,"status":"native_cancel_witnessed","role":role,"variant":variant,
            "cpu":cpu,"engineBlob":{"A":pv.STOCK_ENGINE,"B":pv.CLEAN_ENGINE}[role],
            "nonceEvidence":f"{index:064x}",
            "witness":{"sameNonce":True,"ownedMarkerAndDbMatched":True,"visibleNativeCancel":True,
                       "storedPrefixBytes":w.CHUNK,"prefixSha256":policy.FIRST_PREFIX,
                       "assetBytes":policy.FIRST_ASSET_BYTES,"remoteBodyBytesAtLatch":w.BODY_MIN,
                       "stagedFileBytesAtRead":w.CHUNK,"clickAgeMs":3.2},
            "terminal":{"uiAndDbCancelled":True,"cancelEventOrder":True,
                        "committedOutput":False,"resourceGatesQuiet":True,"knownNativeChildrenExited":3,
                        "postClickOriginDwellMs":1014.1,"endToQuietDwellMs":1045.7},
            "cleanup":{"remainingOwnedFragments":2 if role=="A" else 0,
                       "stageAbsent":role=="B" and variant=="clean","sentinelMode":variant=="sentinel",
                       "sentinelSha256":"a"*64 if variant=="sentinel" else None,
                       "outsideUnchanged":variant=="sentinel"}}


class PolicyChecks(unittest.TestCase):
    def setUp(self):
        self.cpu={"groupCount":1,"affinityMask":15,"systemMask":15,"logicalCpu":4}

    def test_exact_wire_plan_and_nonces(self):
        rows=[[arm(r,self.cpu,"clean",2*i+j) for j,r in enumerate(order)] for i,order in enumerate(policy.ORDER)]
        sent=[arm(r,self.cpu,"sentinel",7+j) for j,r in enumerate(policy.SENTINEL_ORDER)]
        self.assertTrue(policy.valid_pair_set(rows,sent,self.cpu))
        bad=copy.deepcopy(rows)
        bad[2][0]["nonceEvidence"]=bad[0][1]["nonceEvidence"]
        self.assertFalse(policy.valid_pair_set(bad,sent,self.cpu))
        self.assertFalse(policy.valid_pair_set(rows[1:]+rows[:1],sent,self.cpu))
        sent[1]["cleanup"]["sentinelSha256"]="b"*64
        self.assertFalse(policy.valid_pair_set(rows,sent,self.cpu))

    def test_reject_elapsed_settings_fake_cancel_and_shape(self):
        for field,key,value in (("witness","visibleNativeCancel",False),
                                ("witness","prefixSha256","0"*64),
                                ("witness","remoteBodyBytesAtLatch",policy.MAX_LATCH_BYTES+1),
                                ("witness","clickAgeMs",400),
                                ("terminal","knownNativeChildrenExited",2),
                                ("terminal","postClickOriginDwellMs",899),
                                ("cleanup","remainingOwnedFragments",0)):
            x=arm("A",self.cpu,"clean",1)
            x[field][key]=value
            self.assertFalse(policy.valid_arm(x,"A","clean",self.cpu))
        x=arm("B",self.cpu,"clean",1)
        x["cleanup"]["remainingOwnedFragments"]=1
        self.assertFalse(policy.valid_arm(x,"B","clean",self.cpu))
        self.assertFalse(policy.valid_arm(None,"B","clean",self.cpu))
        x=arm("A",self.cpu,"clean",1)
        x["cpu"]={**self.cpu,"affinityMask":3}
        self.assertFalse(policy.valid_arm(x,"A","clean",self.cpu))

    def test_native_only_entry_points(self):
        if sys.platform=="win32":
            self.skipTest("non-Windows negative only")
        with tempfile.TemporaryDirectory() as tmp:
            cwd=Path(tmp)
            for file,args in (("matched_owned_cancel.py",["control","--stage",tmp,"--report",str(cwd/"no.json")]),
                              ("matched_cancel_gui.py",["--packages",tmp,"--fixture-work",tmp,
                                                       "--arm-dir",tmp,"--role","B","--variant","clean"])):
                demo=subprocess.run([sys.executable,"-I","-B",str(Path(__file__).with_name(file)),*args],
                                    capture_output=True,timeout=4)
                self.assertEqual(3,demo.returncode)
                self.assertEqual([],list(cwd.iterdir()))

    def test_fake_quality_does_not_pass(self):
        rows=[{"role":role,"freshBodyBytes":policy.FIXTURE_BODY_BYTES,
               "freshBodyCount":policy.FIXTURE_ASSETS,"fullAssetDigestsMatch":True,
               "outputDecodedSha256":policy.FULL_AV,"unexpectedSaveFiles":0,
               "video":["h264",1280,720],"audio":["aac","48000",1],
               "outputBytes":2250826316,"durationSec":1227.26,"originalScaleConfirmed":True}
              for role in policy.SAVE_ORDER]
        self.assertTrue(policy.valid_save(rows))
        rows[0]["outputDecodedSha256"]={**policy.FULL_AV,"a":"0"*64}
        self.assertFalse(policy.valid_save(rows))


class ExactOwnedCleanup(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        src=os.getenv("A904_SOURCE")
        if not src:
            raise unittest.SkipTest("need already-reviewed a904 source dossier")
        engine=Path(src)/"desktop/engine.py"
        stock=pv.read_small(engine,150_000)
        cls.raw={"A":stock,"B":pv.apply_fix(stock)}
        cls.methods={}
        for role,source in cls.raw.items():
            tree=ast.parse(source)
            clsobj=next(v for v in tree.body if isinstance(v,ast.ClassDef) and v.name=="Engine")
            functions=[v for v in clsobj.body if isinstance(v,ast.FunctionDef)
                       and v.name in ("_owned_directory","_clean_owned")]
            cls.methods[role]=functions

    def sub(self,role):
        # Compile only these two already verified pure filesystem methods; never execute the app or a vendor binary.
        class EngineError(Exception):
            pass
        ns={"Path":Path,"os":os,"json":json,"re":re,"EngineError":EngineError}
        module=ast.fix_missing_locations(ast.Module(body=self.methods[role],type_ignores=[]))
        exec(compile(module,"<exact-isolated-two-cleanup-methods>","exec"),ns)
        obj=SimpleNamespace()
        obj._owned_directory=lambda *args: ns["_owned_directory"](obj,*args)
        obj.clean=lambda *args,**kw: ns["_clean_owned"](obj,*args,**kw)
        return obj

    def test_one_line_only(self):
        self.assertEqual(pv.STOCK_ENGINE,pv.git(self.raw["A"]))
        self.assertEqual(pv.CLEAN_ENGINE,pv.git(self.raw["B"]))
        self.assertEqual(1,sum(a!=b for a,b in zip(self.raw["A"].splitlines(),self.raw["B"].splitlines())))
        with self.assertRaises(pv.Gate):
            pv.apply_fix(self.raw["A"]+b"\n")

    def test_clean_and_sentinels_affect_only_owned_parts(self):
        job,digest="1"*32,"2"*64
        media=b"local synthetic prefix"*4900
        part="source-0.mp4.part-Frag10.part"
        sha=hashlib.sha256(media[:w.CHUNK]).hexdigest()
        for role in ("A","B"):
            for variant in ("clean","sentinel"):
                with self.subTest(role=role,variant=variant),tempfile.TemporaryDirectory() as d:
                    root=Path(d)
                    obj=self.sub(role)
                    stage=obj._owned_directory(root,job,digest)
                    owned_part=stage/part
                    owned_part.write_bytes(media)
                    (stage/"selection.json").write_text("test")
                    if variant=="sentinel":
                        policy.add_foreign(root)
                        policy.add_own_noise(stage,job,digest)
                    obj.clean(stage,job,digest,remove=True)
                    result=policy.cleanup_snapshot(root,stage,job,digest,part,sha,variant,role,prefix)
                    self.assertEqual(1 if role=="A" else 0,result["remainingOwnedFragments"])
                    self.assertEqual(role=="B" and variant=="clean",result["stageAbsent"])

    def test_wrong_owner_and_link_fail_closed(self):
        job,digest="1"*32,"2"*64
        for role in ("A","B"):
            with self.subTest(role=role),tempfile.TemporaryDirectory() as d:
                root=Path(d); obj=self.sub(role)
                stage=obj._owned_directory(root,job,digest)
                other=root/"foreign.dat"
                other.write_bytes(b"unrelated file")
                link=stage/"source-0.mp4.part-Frag11.part"
                link.symlink_to(other)
                own=stage/"source-0.mp4.part-Frag10.part"
                own.write_bytes(b"regular")
                obj.clean(stage,job,"0"*64,remove=True)
                self.assertEqual(b"regular",own.read_bytes())
                obj.clean(stage,job,digest,remove=True)
                self.assertTrue(link.is_symlink())
                self.assertEqual(b"unrelated file",other.read_bytes())

    def test_physical_package_touch_scope(self):
        work=os.getenv("MATCHED_PACKAGE_DATA")
        if not work:
            self.skipTest("physical package trees already constructed separately")
        roots=Path(work)
        a=pv.scan(roots/"A","A",need_tree=STOCK_TREE,need_manifest=STOCK_MANIFEST)
        b=pv.scan(roots/"B","B",need_tree=pv.CLEAN_TREE,need_manifest=pv.CLEAN_MANIFEST)
        proof=pv.verify_delta(a,b)
        self.assertEqual("desktop/engine.py",proof["onlyChangedMember"])
        self.assertEqual(3240,proof["both"]["B"]["runtimeCount"])


class RejectDiagnostics(unittest.TestCase):
    """Actual loopback is used for admission; controlled IO faults exercise reason attribution."""

    def get(self, origin, path, headers=None):
        c = HTTPConnection("127.0.0.1", origin.server.server_port, timeout=3)
        c.request("GET", path, headers=headers or {})
        return c, c.getresponse()

    def request_reject(self, origin, *, path=None, headers=None):
        c, response = self.get(origin, path or ("/hls/" + origin.nonce + "/index.m3u8"), headers)
        with closing(c), response:
            self.assertEqual(400, response.status)
            response.read()

    def guard_report(self, origin):
        with self.assertRaisesRegex(w.Blocked, "origin_rejection"):
            origin.poll()
        return origin.rejection_diagnostics()

    def test_real_requests_keep_strict_route_host_and_header_rejection(self):
        generic = b"#EXTM3U\n#EXT-X-ENDLIST\n"
        for why, route, headers, kinds in (
            ("wrong_nonce_or_route", lambda x: "/hls/"+"0"*32+"/index.m3u8", None, []),
            ("unknown_object", lambda x: "/hls/"+x.nonce+"/x", None, []),
            ("unexpected_host", None, {"Host": "bad-origin.invalid"}, []),
            ("prohibited_request_header", None,
             {"Range": "bytes=10-20", "Cookie": "never-emit-this-cookie-value"}, ["cookie","range"]),
        ):
            with self.subTest(why=why), w.PacedOrigin(generic,{}) as origin:
                self.request_reject(origin, path=route(origin) if route else None, headers=headers)
                out=self.guard_report(origin)
                self.assertEqual({"reasonCounts": {why: 1}, "capturedAt": "first_origin_guard"},
                                 {k:out[k] for k in ("reasonCounts","capturedAt")})
                row=out["samples"][0]
                self.assertEqual(kinds,row["prohibitedHeaderKinds"])
                encoded=json.dumps(out)
                for value in (origin.nonce,origin.host,"never-emit-this","bad-origin.invalid","bytes=10-20"):
                    self.assertNotIn(value,encoded)

    def test_capacity_rejection_keeps_same_eight_slot_cap(self):
        with w.PacedOrigin(b"#EXTM3U\n#EXT-X-ENDLIST\n",{}) as origin:
            held=[origin.slots.acquire(blocking=False) for _ in range(8)]
            self.assertTrue(all(held))
            try:
                self.request_reject(origin)
                out=self.guard_report(origin)
                self.assertEqual({"concurrent_handler_limit":1},out["reasonCounts"])
                self.assertEqual(8,out["concurrentHandlerCap"])
                self.assertEqual(0,out["acceptedRequestCount"])
            finally:
                for grabbed in held:
                    if grabbed:
                        origin.slots.release()

    def test_media_request_limit_remains_a_distinct_reject(self):
        def noop(*a,**k):
            return None
        with w.PacedOrigin(b"#EXTM3U\n#EXT-X-ENDLIST\n",{"s000000.ts":(None,100,None,None)}) as origin:
            origin.total_starts=400
            header=Message()
            header["Host"]=origin.host
            stub=SimpleNamespace(path=f"/hls/{origin.nonce}/s000000.ts",headers=header,
                                 connection=SimpleNamespace(settimeout=noop))
            origin.handle(stub,head=False)
            out=self.guard_report(origin)
            self.assertEqual({"media_request_limit":1},out["reasonCounts"])
            self.assertEqual(400,out["mediaRequestBudget"])
            self.assertEqual(0,out["acceptedHandlersActive"])

    def test_metadata_write_breakage_is_distinct_and_still_fails(self):
        def noop(*a,**k):
            return None
        def reset(*a,**k):
            raise ConnectionResetError(104,"never-emit-raw-error")
        for head, fail_at, why in ((True,"headers","head_response_failure"),
                                   (False,"headers","playlist_headers_failure"),
                                   (False,"body","playlist_body_failure")):
            with self.subTest(why=why), w.PacedOrigin(b"#EXTM3U\n#EXT-X-ENDLIST\n",{}) as origin:
                header=Message()
                header["Host"]=origin.host
                stub=SimpleNamespace(path=f"/hls/{origin.nonce}/index.m3u8",headers=header,
                                     connection=SimpleNamespace(settimeout=noop),send_response=noop,
                                     send_header=noop,end_headers=reset if fail_at=="headers" else noop,
                                     wfile=SimpleNamespace(write=reset))
                origin.handle(stub,head=head)
                out=self.guard_report(origin)
                self.assertEqual({why:1},out["reasonCounts"])
                self.assertEqual("connection_reset",out["samples"][0]["ioKind"])
                self.assertEqual(104,out["samples"][0]["errorNumber"])
                self.assertNotIn("never-emit",json.dumps(out))

    def test_first_guard_snapshot_is_not_mutated_by_later_shutdown_activity(self):
        with w.PacedOrigin(b"#EXTM3U\n#EXT-X-ENDLIST\n",{}) as origin:
            self.request_reject(origin,headers={"Range":"bytes=1-2"})
            first=self.guard_report(origin)
            self.request_reject(origin,path="/outside-approved-route/index.m3u8")
            self.assertEqual(2,origin.rejects)
            self.assertEqual(first,origin.rejection_diagnostics())
            self.assertEqual(1,first["rejectionCount"])
            self.assertIsNone(first["clickLatchMs"])

    def test_real_live_receipt_locates_retry_relative_to_click_and_ack(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp)
            data=bytes(range(256))*(24*w.CHUNK//256)
            asset=base/"source-input.ts"
            asset.write_bytes(data)
            sha=hashlib.sha256(data).hexdigest()
            digest=hashlib.sha256(data[:w.CHUNK]).hexdigest()
            playlist=b"#EXTM3U\ns000000.ts\n#EXT-X-ENDLIST\n"
            with w.PacedOrigin(playlist,{"s000000.ts":(asset,len(data),sha,digest)}) as origin:
                stem="/hls/"+origin.nonce+"/"
                c, response=self.get(origin,stem+"index.m3u8")
                with closing(c), response:
                    self.assertEqual(playlist,response.read())
                c, response=self.get(origin,stem+"s000000.ts")
                with closing(c), response:
                    received=response.read(w.BODY_MIN)
                    self.assertEqual(w.BODY_MIN,len(received))
                    token=origin.reserve(digest)
                    self.assertIsNotNone(token)
                    with origin.for_click(token):
                        # Only the prior real socket witness is native-independent here;
                        # this acknowledgement is of the diagnostic test double, not a Qt run.
                        origin.note_cancel_acknowledged()
                    self.request_reject(origin,path=stem+"s000000.ts",headers={"Range":"bytes=65536-"})
                    out=self.guard_report(origin)
                    self.assertEqual({"prohibited_request_header":1},out["reasonCounts"])
                    self.assertLessEqual(out["clickLatchMs"],out["guiCancelAckMs"])
                    self.assertLessEqual(out["guiCancelAckMs"],out["samples"][0]["requestMs"])
                    self.assertLessEqual(out["samples"][0]["requestMs"],out["samples"][0]["rejectMs"])


if __name__=="__main__":
    unittest.main(verbosity=2)
