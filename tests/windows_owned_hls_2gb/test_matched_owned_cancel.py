"""Data-only exact source verification, local owned cleanup, and fail-closed policy."""
import ast
import copy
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


if __name__=="__main__":
    unittest.main(verbosity=2)
