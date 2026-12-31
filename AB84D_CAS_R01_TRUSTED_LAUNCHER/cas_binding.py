"""Isolated synthetic-only binding. No live credential or network support."""
import base64, json, re
from urllib.parse import quote, urlencode
from registry_schema_v2 import RegistryError, RegistryConflict, RegistryUncertain, git_blob_sha1, validate_registry
from github_client import GitHubClient, GitHubError

class SyntheticWire:
    """In-memory Contents API fixture, never opens a socket."""
    def __init__(self, content):
        self.content = content
        self.calls = []
        self.mode = ''
    def request(self, method, url, headers, body, timeout=20):
        self.calls.append((method,url,body))
        if method == 'GET':
            sha = git_blob_sha1(self.content.encode())
            data = {'encoding':'base64','content':base64.b64encode(self.content.encode()).decode(),'sha':sha if self.mode!='bad_blob' else '0'*40}
            return 200, {}, json.dumps(data).encode()
        if method != 'PUT': raise AssertionError('method')
        p=json.loads(body)
        if self.mode=='conflict' or p['sha']!=git_blob_sha1(self.content.encode()): return 409,{},b'{}'
        if self.mode=='timeout': raise TimeoutError()
        self.content=base64.b64decode(p['content'],validate=True).decode()
        if self.mode=='lost_ack': raise TimeoutError()
        data={'content':{'sha':git_blob_sha1(self.content.encode())},'commit':{'sha':'a'*40}}
        if self.mode=='bad_receipt': data={}
        return 200,{},json.dumps(data).encode()

class _FixtureIdentity:
    def get(self): return 'SYNTHETIC_ONLY_NOT_A_CREDENTIAL'
    def register_secret(self, value): pass

class _CheckedSyntheticWire:
    def __init__(self, wire): self._wire = wire
    def request(self, method, url, headers, body, timeout=20):
        status, headers, data = self._wire.request(method, url, headers, body, timeout)
        if status != 200:
            raise GitHubError('unexpected_http_status', status)
        return status, headers, data

class RegistryCASBinding:
    def __init__(self, wire):
        if type(wire) is not SyntheticWire: raise RegistryError('SYNTHETIC_ONLY')
        self.location=('fixture/registry','recovery/registry.json','sandbox')
        identity=_FixtureIdentity()
        self._client=GitHubClient(_CheckedSyntheticWire(wire),identity,self.location[0],'https://api.github.com',identity)
    def _path(self, repository,path,branch):
        if (repository,path,branch)!=self.location: raise RegistryError('LOCATION_DENIED')
        return '/repos/'+repository+'/contents/'+path
    def fetch_file(self, *, repository,path,branch):
        p=self._path(repository,path,branch)
        r=self._client._request('GET',p,{'ref':branch})
        try:
            if r['encoding']!='base64': raise ValueError()
            raw=base64.b64decode(''.join(r['content'].split()),validate=True)
            if git_blob_sha1(raw)!=r['sha']: raise ValueError()
            return {'content':raw.decode('utf-8'),'sha':r['sha']}
        except Exception: raise RegistryError('FETCH_INVALID') from None
    def update_file(self, *, repository,path,branch,content,sha,message):
        p=self._path(repository,path,branch)
        if not re.fullmatch('[0-9a-f]{40}',sha): raise RegistryError('EXPECTED_SHA_INVALID')
        doc=json.loads(content); validate_registry(doc)
        if doc['schema_version']!=2: raise RegistryError('MIGRATION_DISABLED')
        # Enforce append-only even when called outside PersistentRegistryV2.
        from registry_schema_v2 import verify_append_only_transition
        current=self.fetch_file(repository=repository,path=path,branch=branch)
        if current['sha']!=sha: raise RegistryConflict('CAS_CONFLICT_NO_RETRY')
        if json.loads(current['content'])['schema_version'] != 2: raise RegistryError('MIGRATION_DISABLED')
        verify_append_only_transition(current['content'],content)
        try:
            r=self._client._request('PUT',p,payload={'branch':branch,'sha':sha,'message':message,'content':base64.b64encode(content.encode()).decode()})
            blob=r['content']['sha']; commit=r['commit']['sha']
            if blob!=git_blob_sha1(content.encode()) or not re.fullmatch('[0-9a-f]{40}',commit): raise ValueError()
        except GitHubError as e:
            if e.status==409: raise RegistryConflict('CAS_CONFLICT_NO_RETRY') from None
            raise RegistryUncertain('WRITE_UNCERTAIN_NO_RETRY') from None
        except Exception: raise RegistryUncertain('WRITE_UNCERTAIN_NO_RETRY') from None
        return {'content_sha':blob,'commit_sha':commit}
    def verify_readback(self, receipt):
        from registry_schema_v2 import sha256_text
        repo,path,branch=self.location
        r=self.fetch_file(repository=repo,path=path,branch=branch)
        if r['sha']!=receipt['content_sha'] or sha256_text(r['content'])!=receipt['raw_sha256']:
            raise RegistryUncertain('READBACK_MISMATCH')
        return r

# Mock admission only. This is not an OS security boundary or live factory.
class MockAdmission:
    def __init__(self, *, authorized, credential):
        if authorized is not True or credential != 'MOCK_REGISTRY_ONLY':
            raise RegistryError('MOCK_ADMISSION_DENIED')
        self.active = True
        self.put_consumed = False
    def close(self): self.active = False
    def get(self):
        if not self.active: raise RegistryError('SESSION_CLOSED')
        return 'MOCK_REGISTRY_ONLY'
    def register_secret(self, value):
        if value != 'MOCK_REGISTRY_ONLY': raise RegistryError('CREDENTIAL_DENIED')

class _AdmittedMockWire:
    def __init__(self, wire, admission):
        self._wire, self._admission = wire, admission
    def request(self, method, url, headers, body, timeout=20):
        a = self._admission
        if not a.active: raise RegistryError('SESSION_CLOSED')
        expected = 'https://api.github.com/repos/fixture/registry/contents/recovery/registry.json'
        if headers.get('Authorization') != 'Bearer MOCK_REGISTRY_ONLY':
            raise RegistryError('CREDENTIAL_DENIED')
        if method == 'GET' and url == expected+'?ref=sandbox' and body is None:
            pass
        elif method == 'PUT' and url == expected:
            if a.put_consumed: raise RegistryError('WRITE_BUDGET_CONSUMED')
            p = json.loads(body)
            if set(p) != {'branch','sha','message','content'} or p['branch'] != 'sandbox' or not re.fullmatch('[0-9a-f]{40}',p['sha']):
                raise RegistryError('PAYLOAD_DENIED')
            a.put_consumed = True
        else: raise RegistryError('TRANSPORT_DENIED')
        return _CheckedSyntheticWire(self._wire).request(method,url,headers,body,timeout)

def admitted_mock_binding(wire, admission):
    if type(wire) is not SyntheticWire or type(admission) is not MockAdmission or not admission.active:
        raise RegistryError('MOCK_ADMISSION_DENIED')
    binding = RegistryCASBinding(wire)
    binding._client = GitHubClient(_AdmittedMockWire(wire,admission),admission,binding.location[0],'https://api.github.com',admission)
    return binding
