import io
import json
import urllib.error

import pytest
from household_mcp.google import GoogleError, TokenSource


class Reply(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def token_file(tmp_path, **extra):
    path = tmp_path / "google-token.json"
    path.write_text(json.dumps({"client_id": "id", "client_secret": "secret", "refresh_token": "r1", **extra}))
    return path


def test_access_token_is_refreshed_and_cached(tmp_path):
    calls = []

    def opener(request, timeout):
        calls.append(request.data.decode())
        return Reply(json.dumps({"access_token": f"a{len(calls)}", "expires_in": 3600}).encode())

    now = [1000.0]
    tokens = TokenSource(token_file(tmp_path), opener, clock=lambda: now[0])
    assert tokens.access_token() == "a1"
    assert tokens.access_token() == "a1"
    assert len(calls) == 1 and "refresh_token=r1" in calls[0]
    now[0] += 3600
    assert tokens.access_token() == "a2"


def test_rotated_refresh_token_is_saved(tmp_path):
    path = token_file(tmp_path)

    def opener(request, timeout):
        return Reply(json.dumps({"access_token": "a", "expires_in": 3600, "refresh_token": "r2"}).encode())

    TokenSource(path, opener).access_token()
    assert json.loads(path.read_text())["refresh_token"] == "r2"
    assert oct(path.stat().st_mode & 0o777) == "0o600"


def test_refused_refresh_asks_for_new_authorization(tmp_path):
    def opener(request, timeout):
        raise urllib.error.HTTPError("u", 400, "bad", {}, io.BytesIO(b"{}"))

    with pytest.raises(GoogleError, match="authorize again"):
        TokenSource(token_file(tmp_path), opener).access_token()


def test_missing_token_file_is_reported(tmp_path):
    with pytest.raises(GoogleError, match="cannot read"):
        TokenSource(tmp_path / "none.json").access_token()
