"""Talking to the Phaneris API. Standard library only.

Every limit (role, workspace, disclosures in reach, question allowance) is decided by the server; this client only
shows what the server answers.
"""

import json
import platform
import urllib.error
import urllib.request

from . import __version__

TIMEOUT = 120  # scoring on the site can take a while


class ApiError(Exception):
    def __init__(self, status, message, code=None):
        super().__init__(message)
        self.status, self.message, self.code = status, message, code


HOST_ERRORS = {  # what the hosting service (not Phaneris) answers when a request runs too long or fails there
    502: "The server could not answer just now. Nothing was counted; try again in a minute.",
    503: "The server is busy. Nothing was counted; try again in a minute.",
    504: "That took longer than the server allows. Nothing was counted; try a narrower question, or try again.",
}


def error_text(status, err):
    """(message, code) from any error body: Phaneris answers {"error": "text", "code": "..."}, while the hosting
    service can answer {"error": {"code": "504", "message": "..."}} or plain text. Always returns a string message."""
    raw = err.get("error") if isinstance(err, dict) else None
    code = err.get("code") if isinstance(err, dict) and isinstance(err.get("code"), str) else None
    if isinstance(raw, dict):  # the host's own error page, not the app's
        return HOST_ERRORS.get(status, str(raw.get("message") or f"The server answered {status}.")), code or "host_error"
    if isinstance(raw, str) and raw.strip():
        return raw, code
    return HOST_ERRORS.get(status, f"The server answered {status}."), code


class Api:
    def __init__(self, server, token=None):
        self.server = server.rstrip("/")
        self.token = token

    def call(self, method, path, body=None, raw=False, background=False, content=None):
        """`body` is sent as JSON; `content` bytes are sent as they are (a graph piece)."""
        data = content if content is not None else (None if body is None else json.dumps(body).encode())
        req = urllib.request.Request(self.server + "/api" + path, data=data, method=method)
        req.add_header("User-Agent", f"phaneris-cli/{__version__} ({platform.system()})")
        req.add_header("Accept", "application/json")
        if content is not None:
            req.add_header("Content-Type", "application/octet-stream")
        elif data is not None:
            req.add_header("Content-Type", "application/json")
        if self.token:
            req.add_header("Authorization", f"Bearer {self.token}")
        if background:  # a refresh nobody asked for (the status line): not a sign of the person being active
            req.add_header("X-Phaneris-Background", "1")
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as res:  # noqa: S310  the server URL is https or this machine
                payload = res.read()
                if raw:
                    return payload, res.headers.get("Content-Type", "")
                return json.loads(payload) if payload else {}
        except urllib.error.HTTPError as e:
            try:
                err = json.loads(e.read() or b"{}")
            except ValueError:
                err = {}
            message, code = error_text(e.code, err)
            if e.code == 401 and code == "idle_signed_out" and self.token:
                from . import store

                store.delete_token(self.server)  # the server ended it; nothing should keep the old token here
            raise ApiError(e.code, message, code) from None
        except urllib.error.URLError as e:
            if isinstance(e.reason, TimeoutError):
                raise ApiError(0, "The server took too long to answer. Nothing was counted; try again.", "timeout") from None
            raise ApiError(0, f"Could not reach {self.server}: {e.reason}", "unreachable") from None
        except TimeoutError:
            raise ApiError(0, "The server took too long to answer. Nothing was counted; try again.", "timeout") from None
        except (ConnectionError, OSError) as e:  # a dropped connection mid-answer, for example
            raise ApiError(0, f"The connection to {self.server} was lost ({type(e).__name__}). Try again.", "unreachable") from None

    def get(self, path, **kw):
        return self.call("GET", path, **kw)

    def post(self, path, body=None):
        return self.call("POST", path, body if body is not None else {})

    def put_bytes(self, path, content):
        return self.call("PUT", path, content=content)


class CachedApi:
    """The same API, remembering what it read: a full-screen pane re-drawn at a new width reads nothing again (so it
    spends no more lookups). Writes are never cached."""

    def __init__(self, api):
        self.api, self.server, self.token, self._seen = api, api.server, api.token, {}

    def get(self, path, **kw):
        key = (path, tuple(sorted(kw.items())))
        if key not in self._seen:
            self._seen[key] = self.api.get(path, **kw)
        return self._seen[key]

    def post(self, path, body=None):
        return self.api.post(path, body)

    def call(self, *a, **kw):
        return self.api.call(*a, **kw)
