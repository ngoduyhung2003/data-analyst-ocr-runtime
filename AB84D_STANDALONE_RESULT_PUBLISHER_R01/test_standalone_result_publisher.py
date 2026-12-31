import copy
import json
import multiprocessing as mp
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import patch
import standalone_result_publisher as p

REPORT = json.loads((Path(__file__).parent / "reported_manifest_result.json").read_text())
TARGET = p.Target(999, 123456789)
BODY = p.result_body(REPORT)

def comment():
    return dict(id=888, html_url=f"https://github.com/{p.REPO}/issues/999#issuecomment-888",
                issue_url="https://api.github.com"+TARGET.path, user={"id":p.AUTHOR_ID},
                body=BODY, updated_at="2026-12-28T01:00:00Z")

class Fake:
    def __init__(self):
        self.repo = dict(id=p.REPO_ID, full_name=p.REPO, private=True)
        self.issue = dict(id=TARGET.issue_id, number=TARGET.number, state="open", locked=False,
                          title=p.TITLE, body=p.issue_contract(), user={"id":p.AUTHOR_ID},
                          repository_url="https://api.github.com"+p.ROOT)
        self.rows = []
        self.calls = []
        self.fail = None
    def request(self, method, path, payload=None):
        self.calls.append((method,path))
        if method == "POST":
            assert path == TARGET.comments
            assert json.loads(payload) == {"body":BODY}
            self.rows.append(comment())
            if self.fail == "post":
                raise TimeoutError()
            return copy.deepcopy(self.rows[0])
        if path == p.ROOT:
            return copy.deepcopy(self.repo)
        if path == TARGET.path:
            return dict(self.issue, comments=len(self.rows))
        assert path == TARGET.comments+"?per_page=100&page=1"
        if self.rows and self.fail == "readback":
            raise TimeoutError()
        return copy.deepcopy(self.rows)

def reserve_process(path, event, queue):
    ledger = p.Ledger(path)
    event.wait(10)
    try:
        ledger.reserve(TARGET, BODY)
        queue.put("WIN")
    except p.Stop as e:
        queue.put(str(e))

class Tests(unittest.TestCase):
    def setUp(self):
        self.guard = patch.object(socket.socket, "connect", side_effect=AssertionError("NETWORK_FORBIDDEN"))
        self.guard.start()
        self.addCleanup(self.guard.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)/"attempts.db"
        self.ledger = p.Ledger(self.path)
        self.wire = Fake()
    def attempt(self, **kwargs):
        return p.Publisher(self.wire,self.ledger).publish(TARGET,REPORT,authorized=True,**kwargs)
    def stop(self, code):
        with self.assertRaisesRegex(p.Stop,code):
            self.attempt()
        self.assertNotIn("POST",[m for m,_ in self.wire.calls])
    def test_01_sha256_vectors(self):
        self.assertEqual(p.hash_body(""),"e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855")
        self.assertEqual(p.hash_body("abc"),"ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")
        self.assertEqual(p.hash_body("abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq"),"248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1")
    def test_02_unauthorized(self):
        with self.assertRaisesRegex(p.Stop,"PUBLICATION_NOT_AUTHORIZED"):
            p.Publisher(self.wire,self.ledger).publish(TARGET,REPORT)
        self.assertEqual(self.wire.calls,[])
    def test_03_valid_publish_and_independent_duplicate(self):
        a=self.attempt()
        self.assertEqual(a["status"],"PUBLISHED_READBACK_VERIFIED")
        self.assertEqual([m for m,_ in self.wire.calls],["GET","GET","GET","POST","GET"])
        self.ledger=p.Ledger(self.path)
        self.wire.calls.clear()
        b=self.attempt()
        self.assertEqual(b["status"],"DUPLICATE_CONTENT_MATCH")
        self.assertEqual(a["body_sha256"],b["body_sha256"])
        self.assertEqual([m for m,_ in self.wire.calls],["GET"]*3)
    def test_04_repo_wrong(self):
        self.wire.repo["id"]=1476547815
        self.stop("REPO_IDENTITY_MISMATCH")
    def test_05_wrong_issue(self):
        self.wire.issue["id"]=7
        self.stop("ISSUE_CONTRACT_MISMATCH")
    def test_06_executable_issue(self):
        self.wire.issue["body"]=p.issue_contract().replace('"executable":false','"executable":true')
        self.stop("ISSUE_CONTRACT_MISMATCH")
    def test_07_conflicting_comment(self):
        self.wire.rows=[dict(comment(),body=BODY+" ")]
        self.stop("COMMENT_CONTENT_CONFLICT")
    def test_08_wrong_comment_author(self):
        self.wire.rows=[dict(comment(),user={"id":0})]
        self.stop("COMMENT_AUTHOR_MISMATCH")
    def test_09_wrong_comment_url(self):
        self.wire.rows=[dict(comment(),html_url="https://example.com")]
        self.stop("COMMENT_BINDING_MISMATCH")
    def test_10_multiple_comments(self):
        self.wire.rows=[comment(),comment()]
        self.stop("COMMENT_INVENTORY_MISMATCH")
    def test_11_invalid_report(self):
        for r in [dict(REPORT,verified_entries=261),dict(REPORT,manifest_unchanged=1), dict(REPORT, live_authorized=True)]:
            with self.assertRaisesRegex(p.Stop,"REPORT_CONTRACT_MISMATCH"):
                p.Publisher(self.wire,self.ledger).publish(TARGET,r,authorized=True)
        self.assertEqual(self.wire.calls,[])
    def test_12_lost_post_response_no_retry(self):
        self.wire.fail="post"
        with self.assertRaisesRegex(p.Stop,"POST_OR_READBACK_UNCERTAIN_NO_RETRY"):
            self.attempt()
        self.assertEqual(sum(m=="POST" for m,_ in self.wire.calls),1)
        # Even if the remote result is not visible, a fresh invocation cannot send again.
        self.wire.rows=[]; self.wire.calls=[]; self.wire.fail=None
        self.ledger=p.Ledger(self.path)
        self.stop("ATTEMPT_ALREADY_RESERVED_NO_RETRY")
    def test_13_lost_readback_no_retry(self):
        self.wire.fail="readback"
        with self.assertRaisesRegex(p.Stop,"POST_OR_READBACK_UNCERTAIN_NO_RETRY"):
            self.attempt()
        self.wire.calls=[]; self.wire.fail=None
        self.assertEqual(self.attempt()["status"],"DUPLICATE_CONTENT_MATCH")
        self.assertNotIn("POST",[m for m,_ in self.wire.calls])
    def test_14_concurrent_two_processes(self):
        ctx=mp.get_context("spawn")
        event=ctx.Event(); queue=ctx.Queue()
        ps=[ctx.Process(target=reserve_process,args=(self.path,event,queue)) for _ in range(2)]
        for proc in ps: proc.start()
        event.set()
        try:
            results=[queue.get(timeout=10) for _ in ps]
            self.assertCountEqual(results,["WIN","ATTEMPT_ALREADY_RESERVED_NO_RETRY"])
        finally:
            for proc in ps:
                proc.join(10)
                if proc.is_alive(): proc.terminate(); proc.join()
        self.assertTrue(all(proc.exitcode==0 for proc in ps))
    def test_15_interrupted_after_reservation(self):
        self.ledger.reserve(TARGET,BODY)
        self.ledger=p.Ledger(self.path)
        self.stop("ATTEMPT_ALREADY_RESERVED_NO_RETRY")
    def test_16_target_and_transport_scope(self):
        with self.assertRaisesRegex(p.Stop,"DEDICATED_FRESH_ISSUE_REQUIRED"):
            p.Target(5,1)
        t=p.GitHubHTTPS("github_pat_TEST_ONLY",TARGET)
        with self.assertRaisesRegex(p.Stop,"REQUEST_SCOPE_FORBIDDEN"):
            t.request("POST","/repos/ngoduyhung2003/ai-agent-bridge-queue/issues/999/comments")
    def test_17_strict_json(self):
        with self.assertRaisesRegex(p.Stop,"DUPLICATE_JSON_KEY"):
            p.strict_json('{"a":1,"a":2}')
    def test_18_http_adapter_rejects_redirect_and_pagination(self):
        t=p.GitHubHTTPS("github_pat_TEST_ONLY",TARGET)
        for status,headers,expected in [(302,{},"HTTP_STATUS_REJECTED"),(200,{"Link":"next"},"PAGINATION_FORBIDDEN")]:
            with patch.object(p.http.client,"HTTPSConnection") as cls:
                conn=cls.return_value; res=conn.getresponse.return_value
                res.status=status; res.getheader.side_effect=lambda name:headers.get(name)
                with self.assertRaisesRegex(p.Stop,expected): t.request("GET",p.ROOT)
                conn.request.assert_called_once(); conn.close.assert_called_once()
    def test_19_readback_mismatch(self):
        orig=self.wire.request
        def altered(method,path,payload=None):
            result=orig(method,path,payload)
            if method=="GET" and path.startswith(TARGET.comments) and result:
                result[0]["id"]=9999
            return result
        self.wire.request=altered
        with self.assertRaisesRegex(p.Stop,"POST_OR_READBACK_UNCERTAIN_NO_RETRY"):
            self.attempt()
        self.assertEqual(sum(m=="POST" for m,_ in self.wire.calls),1)

if __name__=="__main__":
    unittest.main()
