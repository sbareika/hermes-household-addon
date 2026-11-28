"""One-time Google authorization, run on a laptop (not in the add-on).

    python3 -m household_mcp.bootstrap --client-secret client_secret.json --out google-token.json

Sign in as the bot account in the browser. The command writes a token file that is uploaded to the
add-on's config folder as household/google-token.json. It needs only the Python standard library.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import http.server
import json
import secrets
import sys
import threading
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

from .google import SCOPES, TOKEN_URI, write_private_json

AUTH_URI = "https://accounts.google.com/o/oauth2/v2/auth"


def load_client(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    client = data.get("installed")
    if not client or not client.get("client_id") or not client.get("client_secret"):
        sys.exit("The file is not a desktop OAuth client secret (it has no 'installed' section).")
    return client


def authorize(client: dict, open_browser: bool = True) -> dict:
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(16)
    result: dict = {}
    done = threading.Event()

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if query.get("state") != [state]:
                self.send_response(400)
                self.end_headers()
                return
            result["code"] = (query.get("code") or [""])[0]
            result["error"] = (query.get("error") or [""])[0]
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"Authorized. You can close this tab.")
            done.set()

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    redirect = f"http://127.0.0.1:{server.server_port}"
    url = AUTH_URI + "?" + urllib.parse.urlencode(
        {
            "client_id": client["client_id"],
            "redirect_uri": redirect,
            "response_type": "code",
            "scope": " ".join(SCOPES),
            "access_type": "offline",
            "prompt": "consent",
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print("Open this URL and sign in as the BOT account:\n\n" + url + "\n")
    if open_browser:
        webbrowser.open(url)
    done.wait(timeout=600)
    server.shutdown()
    if not result.get("code"):
        sys.exit(f"Authorization failed: {result.get('error') or 'timed out'}")
    form = urllib.parse.urlencode(
        {
            "grant_type": "authorization_code",
            "code": result["code"],
            "redirect_uri": redirect,
            "client_id": client["client_id"],
            "client_secret": client["client_secret"],
            "code_verifier": verifier,
        }
    ).encode()
    with urllib.request.urlopen(urllib.request.Request(client.get("token_uri") or TOKEN_URI, data=form, method="POST")) as reply:
        return json.loads(reply.read())


def build_token_file(client: dict, reply: dict) -> dict:
    granted = set(reply.get("scope", "").split())
    if granted != set(SCOPES):
        sys.exit(f"Unexpected scopes granted: {sorted(granted)}. Expected exactly: {sorted(SCOPES)}")
    if not reply.get("refresh_token"):
        sys.exit("Google returned no refresh token. Revoke the app's access in the bot account and run again.")
    return {
        "client_id": client["client_id"],
        "client_secret": client["client_secret"],
        "refresh_token": reply["refresh_token"],
        "token_uri": client.get("token_uri") or TOKEN_URI,
        "scopes": sorted(granted),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--client-secret", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=Path("google-token.json"))
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    client = load_client(args.client_secret)
    token = build_token_file(client, authorize(client, not args.no_browser))
    write_private_json(args.out, token)
    print(f"Wrote {args.out}. Upload it to the add-on config folder as household/google-token.json, then restart the add-on.")


if __name__ == "__main__":
    main()
