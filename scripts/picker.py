"""One-shot local picker for track's picks: serves one HTML form on 127.0.0.1 and takes one save.

Security model:
- listens on 127.0.0.1 only, on a free port the OS picks (127.0.0.1:0);
- every path starts with a random URL token, compared in constant time; the URL loads the form ONCE,
  a second load gets 404;
- the browser is never given that URL as an argument (process arguments are readable by other users):
  it opens a launcher file, mode 0600 in a fresh 0700 folder, that redirects to the URL; the file is
  deleted after the first load of the form or when the picker exits;
- the loaded form carries a second, per-load save token (in its embedded data, never in a URL, an
  argument or the terminal); a save must send it in the X-Track-Save header;
- the Host header must be exactly 127.0.0.1:<port> (stops DNS rebinding);
- the save request must carry Origin http://127.0.0.1:<port>, a JSON content type and a Content-Length
  of at most 1 MB; chunked bodies are refused;
- the form is rendered with textContent only, under a CSP of default-src 'none' plus a per-run nonce;
- after one accepted save, or when the timeout passes, the listener closes.
The request reader is deliberately small and strict: one request per connection, capped line and
header sizes, a per-connection socket timeout, and an overall deadline.
"""
import hmac, json, os, secrets, shutil, socket, socketserver, subprocess, sys, tempfile, threading, time
from pathlib import Path

MAX_BODY = 1_000_000
MAX_LINE = 8192
MAX_HEADERS = 64
CONN_TIMEOUT = 10  # seconds a single connection may stay open, in all
REASONS = {200: "OK", 400: "Bad Request", 403: "Forbidden", 404: "Not Found", 405: "Method Not Allowed",
           413: "Payload Too Large", 415: "Unsupported Media Type", 409: "Conflict", 431: "Request Header Fields Too Large"}


class BadRequest(Exception):
    def __init__(self, code, msg):
        super().__init__(msg)
        self.code, self.msg = code, msg


def embed_json(data):
    """JSON safe inside a <script type="application/json"> block: no '<', '>', '&' or line separators."""
    s = json.dumps(data, ensure_ascii=False)
    for ch, esc in (("<", "\\u003c"), (">", "\\u003e"), ("&", "\\u0026"), (" ", "\\u2028"), (" ", "\\u2029")):
        s = s.replace(ch, esc)
    return s


def build_html(template_path, data, nonce):
    html = Path(template_path).read_text()
    return html.replace("{{NONCE}}", nonce).replace("{{DATA}}", embed_json(data))  # data last: it cannot inject a nonce


def csp(nonce):
    return (f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; connect-src 'self'; "
            "img-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


def read_request(rfile):
    """(method, path, headers) from one HTTP/1.x request head. Header names are lower-cased; a repeated
    Host, Origin, Content-Length or Content-Type header is refused."""
    line = rfile.readline(MAX_LINE + 1)
    if len(line) > MAX_LINE:
        raise BadRequest(400, "request line too long")
    parts = line.decode("latin-1").rstrip("\r\n").split(" ")
    if len(parts) != 3 or not parts[2].startswith("HTTP/1."):
        raise BadRequest(400, "bad request line")
    headers = {}
    for _ in range(MAX_HEADERS + 1):
        h = rfile.readline(MAX_LINE + 1)
        if len(h) > MAX_LINE:
            raise BadRequest(431, "header too long")
        h = h.decode("latin-1").rstrip("\r\n")
        if not h:
            return parts[0], parts[1], headers
        if ":" not in h:
            raise BadRequest(400, "bad header")
        name, value = h.split(":", 1)
        name = name.strip().lower()
        if name in headers and name in ("host", "origin", "content-length", "content-type", "transfer-encoding",
                                        "x-track-save"):
            raise BadRequest(400, f"repeated {name} header")
        headers[name] = value.strip()
    raise BadRequest(431, "too many headers")


class Picker:
    """State the handler reads and sets: the token, the form, the save callback and whether a save happened."""

    def __init__(self, html_for, save):
        self.token = secrets.token_urlsafe(24)  # in the URL: good for one load of the form
        self.save_token = None  # made when the form loads; only the loaded form knows it
        self.html_for = html_for
        self.save = save
        self.saved = False
        self.port = None
        self.launcher = None  # private folder holding the launcher file, until the form loads

    def drop_launcher(self):
        if self.launcher:
            shutil.rmtree(self.launcher, ignore_errors=True)
            self.launcher = None


def make_handler(state):
    class Handler(socketserver.StreamRequestHandler):
        timeout = CONN_TIMEOUT  # per read

        def setup(self):
            super().setup()
            # A total cap too: a peer that sends one byte every few seconds is cut off after CONN_TIMEOUT.
            self.cutoff = threading.Timer(CONN_TIMEOUT, self.cut)
            self.cutoff.daemon = True
            self.cutoff.start()

        def cut(self):
            try:
                self.connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

        def finish(self):
            self.cutoff.cancel()
            try:
                super().finish()
            except OSError:
                pass

        def send(self, code, body, ctype="application/json", extra=()):
            data = body if isinstance(body, bytes) else body.encode()
            head = [f"HTTP/1.1 {code} {REASONS.get(code, 'Error')}", f"Content-Type: {ctype}",
                    f"Content-Length: {len(data)}", "Connection: close", "Cache-Control: no-store",
                    "X-Content-Type-Options: nosniff", "Referrer-Policy: no-referrer", *extra]
            self.wfile.write(("\r\n".join(head) + "\r\n\r\n").encode("latin-1") + data)

        def fail(self, code, msg):
            self.send(code, json.dumps({"ok": False, "errors": [msg]}))

        def handle(self):
            try:
                method, path, headers = read_request(self.rfile)
                self.route(method, path, headers)
            except BadRequest as e:
                self.fail(e.code, e.msg)
            except OSError:  # timeout, reset or cut off: nothing to answer
                pass

        def route(self, method, path, headers):
            origin = f"http://127.0.0.1:{state.port}"
            if headers.get("host") != f"127.0.0.1:{state.port}":
                return self.fail(403, "wrong Host header")
            seg = path.split("/")  # "/<token>/" -> ["", token, ""]; "/<token>/save" -> ["", token, "save"]
            if len(seg) != 3 or not hmac.compare_digest(seg[1].encode(), state.token.encode()):
                return self.fail(404, "not found")
            if seg[2] == "" and method == "GET":
                if state.save_token is not None:  # the form was loaded already: the URL is spent
                    return self.fail(404, "not found")
                state.save_token = secrets.token_urlsafe(24)
                state.drop_launcher()
                nonce = secrets.token_urlsafe(18)
                return self.send(200, state.html_for(nonce, state.save_token), "text/html; charset=utf-8",
                                 [f"Content-Security-Policy: {csp(nonce)}"])
            if seg[2] != "save":
                return self.fail(404, "not found")
            if method != "POST":
                return self.fail(405, "use POST")
            if headers.get("origin") != origin:
                return self.fail(403, "wrong or missing Origin header")
            sent = headers.get("x-track-save", "")
            if state.save_token is None or not hmac.compare_digest(sent.encode(), state.save_token.encode()):
                return self.fail(403, "wrong or missing save token (load the form from the printed URL)")
            if "transfer-encoding" in headers:
                return self.fail(400, "chunked bodies are not accepted")
            if headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
                return self.fail(415, "send application/json")
            try:
                length = int(headers.get("content-length", ""))
            except ValueError:
                return self.fail(400, "Content-Length required")
            if length < 0:
                return self.fail(400, "bad Content-Length")
            if length > MAX_BODY:
                return self.fail(413, f"body over {MAX_BODY} bytes")
            if state.saved:
                return self.fail(409, "already saved")
            body = self.rfile.read(length)
            if len(body) != length:
                return self.fail(400, "body shorter than Content-Length")
            try:
                payload = json.loads(body.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                return self.fail(400, "body is not JSON")
            try:
                ok, messages = state.save(payload)
            except OSError as e:  # picks.json not writable, disk full: say so here and in the form
                print(f"picker: save failed: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
                return self.send(500, json.dumps({"ok": False, "errors": [f"could not write picks: {type(e).__name__}"]}))
            if not ok:
                return self.send(400, json.dumps({"ok": False, "errors": messages}))
            state.saved = True
            self.send(200, json.dumps({"ok": True, "messages": messages}))

    return Handler


class Listener(socketserver.TCPServer):
    allow_reuse_address = False

    def handle_error(self, request, peer):  # a broken connection is not worth a traceback
        pass


def write_launcher(url):
    """A private file that sends the browser on to <url>: (folder, file). Folder 0700, file 0600, so the
    token never shows in a process list and other users cannot read it."""
    folder = tempfile.mkdtemp(prefix="track-picker-")  # created 0700
    os.chmod(folder, 0o700)
    path = os.path.join(folder, "open.html")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write('<!DOCTYPE html><meta charset="utf-8"><meta name="referrer" content="no-referrer">'
                f'<meta http-equiv="refresh" content="0;url={url}"><title>Track picker</title>\n')
    return folder, path


def open_in_browser(path, browser):
    """Open the launcher file. browser: True = the system browser, a string = that command (tests)."""
    file_url = "file://" + path
    if isinstance(browser, str):
        subprocess.Popen([browser, file_url], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
        return
    import webbrowser
    webbrowser.open(file_url)


def run(template_path, data, save, timeout, open_browser=False, out=sys.stdout):
    """Serve the picker until one save is accepted (returns 0) or <timeout> seconds pass (returns 2)."""
    state = None
    try:
        state = Picker(None, save)
        return _serve(state, template_path, data, timeout, open_browser, out)
    finally:
        if state:
            state.drop_launcher()


def _serve(state, template_path, data, timeout, open_browser, out):
    state.html_for = lambda nonce, save_token: build_html(template_path, {**data, "save_token": save_token}, nonce)
    with Listener(("127.0.0.1", 0), make_handler(state)) as srv:
        state.port = srv.socket.getsockname()[1]
        url = f"http://127.0.0.1:{state.port}/{state.token}/"
        print(f"picker: open {url}", file=out, flush=True)
        print(f"picker: waiting up to {timeout}s for Save", file=out, flush=True)
        if open_browser:
            print("picker: opening your browser; if it does not show the picker, paste the URL above into it",
                  file=out, flush=True)
            try:
                state.launcher, path = write_launcher(url)
                open_in_browser(path, open_browser)
            except Exception:  # no browser, or it cannot read temp files: the printed URL still works
                state.drop_launcher()
        deadline = time.monotonic() + timeout
        while not state.saved:
            left = deadline - time.monotonic()
            if left <= 0:
                print(f"picker: timed out after {timeout}s; nothing was saved", file=out, flush=True)
                return 2
            srv.timeout = min(left, 1.0)
            srv.handle_request()
        print("picker: picks saved", file=out, flush=True)
        return 0
