"""Receive the Google redirect on a local desktop callback listener."""

from http.server import BaseHTTPRequestHandler, HTTPServer
from time import monotonic
from urllib.parse import parse_qs, urlsplit
import webbrowser


class CallbackHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        # Do not log URLs containing OAuth authorization codes.
        pass

    def do_GET(self):
        url = urlsplit(self.path)
        values = parse_qs(url.query)
        valid = url.path == "/oauth2callback" and values.get("state") == [self.server.expected_state]
        code = values.get("code", [])
        error = values.get("error", [])
        if valid and len(code) == 1 and not error:
            self.server.result = {"code": code[0]}
            text = "Google sign-in received. Return to Fantasy XI."
        elif valid and len(error) == 1 and not code:
            self.server.result = {"error": "Google sign-in was cancelled or denied."}
            text = "Sign-in cancelled. Return to Fantasy XI."
        else:
            text = "Invalid callback. Return to the original Google sign-in page."
        body = f"<!doctype html><html><title>Fantasy XI</title><body><h1>{text}</h1></body></html>".encode()
        self.send_response(200 if valid else 400)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class CallbackServer(HTTPServer):
    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(2)
        return connection, address


def receive_google_code(begin, cancel=None):
    with CallbackServer(("127.0.0.1", 0), CallbackHandler) as listener:
        listener.timeout = .5
        listener.result = None
        response = begin(listener.server_port)
        if not response["ok"]:
            return response
        listener.expected_state = response["state"]
        url = response["url"]
        parsed = urlsplit(url)
        if (parsed.scheme, parsed.netloc, parsed.path) != ("https", "accounts.google.com", "/o/oauth2/v2/auth"):
            raise ValueError("Invalid Google authorization URL.")
        if not webbrowser.open(url, new=2):
            return {"ok": False, "error": "Could not open your web browser."}
        deadline = monotonic() + 180
        while listener.result is None and monotonic() < deadline and not (cancel and cancel.is_set()):
            listener.handle_request()
        if listener.result is None:
            return {"ok": False, "error": "Google sign-in cancelled or timed out. Try again."}
        if "error" in listener.result:
            return {"ok": False, **listener.result}
        return {"ok": True, "state": listener.expected_state, "code": listener.result["code"]}
