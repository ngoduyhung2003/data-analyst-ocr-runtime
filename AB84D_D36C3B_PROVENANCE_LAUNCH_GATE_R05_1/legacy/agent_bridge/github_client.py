"""GitHub REST client (standard library). Bound to ONE Owner-approved repository.

Credentials: only via a TokenProvider that reads an environment variable at call
time. The token is never stored in config, logs, state or exception messages.
AB1.1 tests inject a fake transport; UrllibTransport is never exercised live.
"""
import json
import re
import urllib.error
import urllib.parse
import urllib.request

MAX_RESPONSE = 2 * 1024 * 1024
_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


class GitHubError(Exception):
    def __init__(self, code, status=None):
        super().__init__(code)
        self.code = code
        self.status = status


class AuthNotConfigured(GitHubError):
    pass


class EnvTokenProvider:
    """Reads the token from an env var each call. Interface for Owner setup."""

    def __init__(self, env_var, environ=None):
        self.env_var = env_var
        self._environ = environ

    def get(self):
        import os
        env = self._environ if self._environ is not None else os.environ
        v = env.get(self.env_var)
        if not v:
            raise AuthNotConfigured("token_env_var_not_set")
        return v

    def __repr__(self):
        return "EnvTokenProvider(env_var=%r)" % self.env_var


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


class UrllibTransport:
    ALLOWED_HOSTS = ("api.github.com",)

    def request(self, method, url, headers, body, timeout=20):
        p = urllib.parse.urlsplit(url)
        if p.scheme != "https" or p.hostname not in self.ALLOWED_HOSTS or p.port not in (None, 443):
            raise GitHubError("host_not_allowed")
        req = urllib.request.Request(url, data=body, method=method, headers=headers)
        opener = urllib.request.build_opener(_NoRedirect)
        try:
            resp = opener.open(req, timeout=timeout)
            return resp.status, dict(resp.headers), resp.read(MAX_RESPONSE)
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), e.read(MAX_RESPONSE)


class GitHubClient:
    def __init__(self, transport, token_provider, repo_allowed, api_base, redactor,
                 per_page=30, max_pages=3):
        self.transport = transport
        self.tokens = token_provider
        self.repo = repo_allowed
        self.api_base = api_base
        self.redactor = redactor
        self.per_page = per_page
        self.max_pages = max_pages

    def _request(self, method, path, query=None, payload=None):
        if not self.repo or not _REPO_RE.match(self.repo):
            raise GitHubError("repository_not_approved")
        prefix = "/repos/" + self.repo + "/"
        if not path.startswith(prefix):
            raise GitHubError("path_outside_approved_repository")
        url = self.api_base + urllib.parse.quote(path, safe="/:")
        if query:
            url += "?" + urllib.parse.urlencode(query)
        token = self.tokens.get()
        self.redactor.register_secret(token)
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "agent-bridge/1.1",
            "Authorization": "Bearer " + token,
        }
        body = None
        if payload is not None:
            body = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        try:
            status, _h, data = self.transport.request(method, url, headers, body)
        except GitHubError:
            raise
        except Exception as e:  # never include str(e): may carry URL/headers
            raise GitHubError("transport_error:" + type(e).__name__)
        if status >= 400:
            raise GitHubError("http_%d" % status, status)
        if not data:
            return None
        try:
            return json.loads(data.decode("utf-8"))
        except ValueError:
            raise GitHubError("bad_json_response", status)

    # ---- operations (Issues + comments + labels only) ----------------
    def list_issues(self, label, limit):
        out = []
        for page in range(1, self.max_pages + 1):
            items = self._request("GET", "/repos/%s/issues" % self.repo, {
                "labels": label, "state": "open", "per_page": self.per_page,
                "page": page, "sort": "created", "direction": "asc"})
            if not isinstance(items, list):
                raise GitHubError("unexpected_response")
            out.extend(items)
            if len(items) < self.per_page or len(out) >= limit:
                break
        return out[:limit]

    def list_comments(self, issue_number):
        out = []
        for page in range(1, self.max_pages + 1):
            items = self._request(
                "GET", "/repos/%s/issues/%d/comments" % (self.repo, issue_number),
                {"per_page": self.per_page, "page": page})
            if not isinstance(items, list):
                raise GitHubError("unexpected_response")
            out.extend(items)
            if len(items) < self.per_page:
                break
        return out

    def create_comment(self, issue_number, body):
        return self._request(
            "POST", "/repos/%s/issues/%d/comments" % (self.repo, issue_number), None,
            {"body": body})

    def add_labels(self, issue_number, labels):
        return self._request(
            "POST", "/repos/%s/issues/%d/labels" % (self.repo, issue_number), None,
            {"labels": list(labels)})

    def remove_label(self, issue_number, label):
        try:
            self._request("DELETE", "/repos/%s/issues/%d/labels/%s" % (
                self.repo, issue_number, label))
        except GitHubError as e:
            if e.status != 404:
                raise
