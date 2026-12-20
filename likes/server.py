"""Like counter for blog posts: one like per IP per post, stored in SQLite.

GET  /likes?url=<post url>  -> {"count": n, "liked": bool}
POST /likes?url=<post url>  -> adds this IP's like (idempotent), same reply
DELETE /likes?url=<post url> -> removes this IP's like, same reply
IPs are stored only as salted SHA-256 hashes; the salt lives in the DB.
"""

import hashlib
import json
import os
import re
import secrets
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

DB_PATH = os.environ.get("DB_PATH", "likes.db")
POST_URL = re.compile(r"^https://michaltesnar\.github\.io/blog/\d{4}/[^/?#]{1,120}/$")
ORIGINS = {"https://michaltesnar.github.io", "http://localhost:4000", "http://127.0.0.1:4000"}

db = sqlite3.connect(DB_PATH, check_same_thread=False)
lock = threading.Lock()  # ponytail: one global lock, fine for a blog's traffic
db.executescript(
    """
    create table if not exists likes (
      url text not null, voter text not null, at text default current_timestamp,
      primary key (url, voter));
    create table if not exists meta (k text primary key, v text);
    """
)
db.execute("insert or ignore into meta values ('salt', ?)", (secrets.token_hex(16),))
db.commit()
SALT = db.execute("select v from meta where k = 'salt'").fetchone()[0]


class Handler(BaseHTTPRequestHandler):
    def reply(self, code, body):
        data = b"" if body is None else json.dumps(body).encode()
        self.send_response(code)
        origin = self.headers.get("Origin")
        if origin in ORIGINS:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE")
        self.send_header("Vary", "Origin")
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def handle_likes(self, action):
        parsed = urlparse(self.path)
        url = parse_qs(parsed.query).get("url", [""])[0]
        if parsed.path != "/likes" or not POST_URL.match(url):
            return self.reply(400, {"error": "unknown post"})
        ip = self.headers.get("Fly-Client-IP") or self.client_address[0]  # set by Fly's proxy
        voter = hashlib.sha256(f"{SALT}:{ip}".encode()).hexdigest()
        with lock:
            if action == "like":
                db.execute("insert or ignore into likes (url, voter) values (?, ?)", (url, voter))
            elif action == "unlike":
                db.execute("delete from likes where url = ? and voter = ?", (url, voter))
            db.commit()
            count = db.execute("select count(*) from likes where url = ?", (url,)).fetchone()[0]
            liked = db.execute("select 1 from likes where url = ? and voter = ?", (url, voter)).fetchone()
        self.reply(200, {"count": count, "liked": bool(liked)})

    def do_GET(self):
        self.handle_likes(None)

    def do_POST(self):
        self.handle_likes("like")

    def do_DELETE(self):
        self.handle_likes("unlike")

    def do_OPTIONS(self):  # CORS preflight for DELETE
        self.reply(204, None)

    def log_message(self, *args):  # don't log IPs
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", 8080))), Handler).serve_forever()
