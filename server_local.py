from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent

class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/evento":
            self.path = "/evento.html" + ("?" + parsed.query if parsed.query else "")
        super().do_GET()

if __name__ == "__main__":
    print("Servidor em http://127.0.0.1:3000")
    ThreadingHTTPServer(("127.0.0.1", 3000), Handler).serve_forever()