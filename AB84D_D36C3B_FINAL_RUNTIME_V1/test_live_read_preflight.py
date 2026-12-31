import copy, io, json, unittest
from unittest.mock import patch
import live_read_preflight as p
from plan_protocol import Invalid

TOKEN='github_pat_'+'X'*30
class Response:
    def __init__(self,url,data,status=200,link=None):
        self.url=url; self.status=status; self.headers={} if link is None else {'Link':link};self.data=data
    def __enter__(self): return self
    def __exit__(self,*_): pass
    def geturl(self): return self.url
    def read(self,n): return self.data[:n]
class Opener:
    def __init__(self,items): self.items=list(items);self.calls=[]
    def open(self,req,timeout):
        self.calls.append((req.get_method(),req.full_url,timeout,req.data))
        r=self.items.pop(0)
        if isinstance(r,Exception): raise r
        return r

def fixtures():
    rows=[dict(number=n,id=n,repository_url=p.BASE,url=p.BASE+'/issues/'+str(n),state='open',title='old',body=None) for n in range(1,17)]
    rows[-1].update(id=6693800912,title='[TASK] AB7-AB84-A — bounded autonomous loop',comments=1,body='AB7-AB84-A 538bba641670d2c3becfbcabf22d0e78',user={'login':p.LOGIN})
    return [{'id':1476547815,'full_name':p.REPO,'private':True},rows,[dict(id=7275214119,issue_url=p.BASE+'/issues/16',user={'login':p.LOGIN},body=rows[-1]['body'])]]

def transport(items=None):
    o=Opener([Response(u,json.dumps(v).encode()) for u,v in zip(p.ROUTES,items if items is not None else fixtures())]);return p.ReadOnly(TOKEN,o),o

class PreflightTests(unittest.TestCase):
    def test_happy(self):
        t,o=transport();self.assertEqual(p.checkpoint(t.get)['issue_count'],16);self.assertEqual(t.attempts,3);self.assertEqual(o.calls,[('GET',u,12,None) for u in p.ROUTES]);self.assertRaises(Invalid,t.get,p.ROUTES[0])
    def test_wrong_route(self):
        t,o=transport();self.assertRaises(Invalid,t.get,'https://example.com');self.assertEqual(o.calls,[])
    def test_wrong_order(self):
        t,o=transport();self.assertRaises(Invalid,t.get,p.ROUTES[1]);self.assertEqual(t.attempts,0)
    def test_bad_token(self): self.assertRaises(Invalid,p.ReadOnly,'invalid',Opener([]))
    def test_wrong_repo(self):
        f=fixtures();f[0]['id']=1;t,o=transport(f);self.assertRaises(Invalid,p.checkpoint,t.get);self.assertEqual(t.attempts,1)
    def test_public_repo(self):
        f=fixtures();f[0]['private']=False;t,o=transport(f);self.assertRaises(Invalid,p.checkpoint,t.get)
    def test_old_b(self):
        f=fixtures();f[1][0]['body']='AB7-AB84-B';t,o=transport(f);self.assertRaises(Invalid,p.checkpoint,t.get);self.assertEqual(t.attempts,2)
    def test_old_probe(self):
        f=fixtures();f[1][0]['title']='AB84C-WRITE-PROBE-001';t,o=transport(f);self.assertRaises(Invalid,p.checkpoint,t.get)
    def test_changed_count(self):
        f=fixtures();f[1].append(copy.deepcopy(f[1][0]));t,o=transport(f);self.assertRaises(Invalid,p.checkpoint,t.get)
    def test_duplicate(self):
        f=fixtures();f[1][0]['number']=2;f[1][0]['url']=p.BASE+'/issues/2';t,o=transport(f);self.assertRaises(Invalid,p.checkpoint,t.get)
    def test_wrong_issue_scope(self):
        f=fixtures();f[1][0]['repository_url']='wrong';t,o=transport(f);self.assertRaises(Invalid,p.checkpoint,t.get)
    def test_wrong_a(self):
        f=fixtures();f[1][-1]['body']='wrong';t,o=transport(f);self.assertRaises(Invalid,p.checkpoint,t.get)
    def test_wrong_receipt(self):
        f=fixtures();f[2][0]['id']=2;t,o=transport(f);self.assertRaises(Invalid,p.checkpoint,t.get)
    def test_wrong_comment_author(self):
        f=fixtures();f[2][0]['user']['login']='wrong';t,o=transport(f);self.assertRaises(Invalid,p.checkpoint,t.get)
    def test_pagination(self):
        t,o=transport();o.items[1].headers['Link']='next';self.assertRaises(Invalid,p.checkpoint,t.get);self.assertEqual(t.attempts,2)
    def test_redirect(self):
        t,o=transport();o.items[0].url='https://example.com';self.assertRaises(Invalid,p.checkpoint,t.get)
    def test_http_status(self):
        t,o=transport();o.items[0].status=403;self.assertRaises(Invalid,p.checkpoint,t.get)
    def test_timeout(self):
        t,o=transport();o.items[0]=TimeoutError();self.assertRaises(Invalid,p.checkpoint,t.get);self.assertEqual(t.attempts,1)
    def test_duplicate_json(self): self.assertRaises(Invalid,p.strict_json,b'{"a":1,"a":2}')
    def test_nonfinite(self): self.assertRaises(Invalid,p.strict_json,b'{"a":NaN}')
    def test_response_limit(self): self.assertRaises(Invalid,p.strict_json,b' '* (p.MAX_BYTES+1))
    def test_no_secret_output(self):
        output=io.StringIO()
        with patch.object(p,'read_vault',side_effect=ValueError(TOKEN)),patch('sys.stdout',output): self.assertEqual(p.main(),3)
        self.assertNotIn(TOKEN,output.getvalue());self.assertIn('GITHUB_WRITES: 0',output.getvalue())
    def test_no_redirect_handler(self): self.assertIsNone(p.NoRedirect().redirect_request())
if __name__=='__main__': unittest.main()
