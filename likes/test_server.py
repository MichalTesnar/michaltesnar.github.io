"""Self-check: python3 likes/test_server.py"""

import json
import os
import tempfile
import threading
import urllib.request
from http.server import ThreadingHTTPServer

os.environ["DB_PATH"] = os.path.join(tempfile.mkdtemp(), "t.db")
import server  # noqa: E402

srv = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{srv.server_port}/likes?url="
POST = "https://michaltesnar.github.io/blog/2026/gratitude/"


def call(url, method="GET", ip="1.1.1.1"):
    req = urllib.request.Request(BASE + url, method=method, headers={"Fly-Client-IP": ip})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, None


assert call(POST) == (200, {"count": 0, "liked": False})
assert call(POST, "POST") == (200, {"count": 1, "liked": True})
assert call(POST, "POST") == (200, {"count": 1, "liked": True})  # same IP: no double like
assert call(POST, "POST", ip="2.2.2.2") == (200, {"count": 2, "liked": True})
assert call(POST, ip="3.3.3.3") == (200, {"count": 2, "liked": False})
assert call(POST, "DELETE", ip="3.3.3.3") == (200, {"count": 2, "liked": False})  # can't unlike others
assert call(POST, "DELETE") == (200, {"count": 1, "liked": False})
assert call(POST, "POST") == (200, {"count": 2, "liked": True})  # like again after unlike
assert call("https://evil.example/blog/2026/x/", "POST")[0] == 400
assert call("https://michaltesnar.github.io/blog/2026/gratitude/?x=1", "POST")[0] == 400
print("ok")
