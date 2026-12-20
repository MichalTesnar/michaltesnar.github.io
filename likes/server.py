"""Blog backend: post likes (one per IP) and newsletter subscribers, stored in SQLite.

GET    /likes?url=<post url>  -> {"count": n, "liked": bool}
POST   /likes?url=<post url>  -> adds this IP's like (idempotent), same reply
DELETE /likes?url=<post url>  -> removes this IP's like, same reply
POST   /subscribe             -> form field email=..., {"success": true}
GET    /unsubscribe           -> page with an email form; POST removes that email
IPs are stored only as salted SHA-256 hashes; the salt lives in the DB.

Subscriber list is not exposed over HTTP; read it with your fly login:
  fly ssh console -a michaltesnar-likes -C "python /app/server.py list"
  fly ssh console -a michaltesnar-likes -C "python /app/server.py add a@b.com '2026-12-08 22:59'"
  fly ssh console -a michaltesnar-likes -C "python /app/server.py remove a@b.com"
"""

import hashlib
import html
import json
import os
import re
import secrets
import sqlite3
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

DB_PATH = os.environ.get("DB_PATH", "likes.db")
POST_URL = re.compile(r"^https://michaltesnar\.github\.io/blog/\d{4}/[^/?#]{1,120}/$")
EMAIL = re.compile(r"^[^@\s<>,;\"]{1,64}@[^@\s<>,;\"]+\.[^@\s<>,;\"]{2,}$")
ORIGINS = {"https://michaltesnar.github.io", "http://localhost:4000", "http://127.0.0.1:4000"}

db = sqlite3.connect(DB_PATH, check_same_thread=False)
lock = threading.Lock()  # ponytail: one global lock, fine for a blog's traffic
db.executescript(
    """
    create table if not exists likes (
      url text not null, voter text not null, at text default current_timestamp,
      primary key (url, voter));
    create table if not exists meta (k text primary key, v text);
    create table if not exists subscribers (
      email text primary key collate nocase, at text default current_timestamp);
    """
)
db.execute("insert or ignore into meta values ('salt', ?)", (secrets.token_hex(16),))
db.commit()
SALT = db.execute("select v from meta where k = 'salt'").fetchone()[0]


def add_subscriber(email, at=None):
    email = email.strip()
    if len(email) > 254 or not EMAIL.match(email):
        return False
    with lock:
        db.execute("insert or ignore into subscribers (email, at) values (?, coalesce(?, current_timestamp))", (email, at))
        db.commit()
    return True


def remove_subscriber(email):
    with lock:
        db.execute("delete from subscribers where email = ?", (email.strip(),))
        db.commit()


PAGE = """<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Unsubscribe</title>
<body style="font-family: sans-serif; max-width: 28rem; margin: 4rem auto; padding: 0 1rem">{}</body>"""
FORM = """<h2>Unsubscribe</h2><p>Enter your email to stop getting new posts from Michal's blog.</p>
<form method="post"><input name="email" type="email" required placeholder="your@email.com" style="padding: .4rem; width: 16rem">
<button style="padding: .4rem">Unsubscribe</button></form>"""


class Handler(BaseHTTPRequestHandler):
    def reply(self, code, body, ctype="application/json"):
        data = b"" if body is None else (body if ctype != "application/json" else json.dumps(body)).encode()
        self.send_response(code)
        origin = self.headers.get("Origin")
        if origin in ORIGINS:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE")
        self.send_header("Vary", "Origin")
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def form(self):
        n = min(int(self.headers.get("Content-Length") or 0), 4096)
        return {k: v[0] for k, v in parse_qs(self.rfile.read(n).decode(errors="replace")).items()}

    def handle_likes(self, action):
        url = parse_qs(urlparse(self.path).query).get("url", [""])[0]
        if not POST_URL.match(url):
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

    def route(self, method):
        path = urlparse(self.path).path
        if path == "/likes":
            return self.handle_likes({"GET": None, "POST": "like", "DELETE": "unlike"}[method])
        if path == "/subscribe" and method == "POST":
            # ponytail: no rate limit or confirmation email; Michal reviews new signups before each send
            if add_subscriber(self.form().get("email", "")):
                return self.reply(200, {"success": True})
            return self.reply(400, {"message": "Please enter a valid email address"})
        if path == "/unsubscribe" and method == "GET":
            return self.reply(200, PAGE.format(FORM), "text/html")
        if path == "/unsubscribe" and method == "POST":
            email = self.form().get("email", "")
            remove_subscriber(email)
            msg = f"<h2>Unsubscribed</h2><p>{html.escape(email)} will not get any more emails. Sorry to see you go!</p>"
            return self.reply(200, PAGE.format(msg), "text/html")
        self.reply(404, {"error": "not found"})

    def do_GET(self):
        self.route("GET")

    def do_POST(self):
        self.route("POST")

    def do_DELETE(self):
        self.route("DELETE")

    def do_OPTIONS(self):  # CORS preflight for DELETE
        self.reply(204, None)

    def log_message(self, *args):  # don't log IPs
        pass


if __name__ == "__main__":
    cmd = sys.argv[1:2]
    if cmd == ["list"]:
        for email, at in db.execute("select email, at from subscribers order by at"):
            print(f"{at}\t{email}")
    elif cmd == ["add"]:
        print("added" if add_subscriber(sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else None) else "invalid email")
    elif cmd == ["remove"]:
        remove_subscriber(sys.argv[2])
        print("removed")
    else:
        ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", 8080))), Handler).serve_forever()
