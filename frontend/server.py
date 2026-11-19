"""Local read-only dashboard server and API proxy."""
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import urlopen
import os

os.chdir(Path(__file__).resolve().parent)

class Handler(SimpleHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith('/api/v2/'):
            try:
                with urlopen(os.environ.get('V2_API_URL', 'http://127.0.0.1:8002') + self.path, timeout=120) as response:
                    body = response.read()
                    self.send_response(response.status)
                    self.send_header('Content-Type', 'application/json')
                    self.end_headers()
                    self.wfile.write(body)
            except HTTPError as error:
                self.send_response(error.code)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(error.read())
            except URLError:
                self.send_error(502, 'V2 API unavailable')
        else:
            super().do_GET()

if __name__ == '__main__':
    ThreadingHTTPServer(('127.0.0.1', int(os.environ.get('V2_FRONTEND_PORT', '8080'))), Handler).serve_forever()
