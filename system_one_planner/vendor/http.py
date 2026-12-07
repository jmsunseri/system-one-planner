"""The one HTTP call every vendor module uses: POST, no redirects, hard timeout.

Redirects are refused rather than followed so a key can never leave the host it was configured for.
"""

from __future__ import annotations

import urllib.error
import urllib.request


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001, D401
        return None


def post_json(url: str, body: bytes, headers: dict[str, str], timeout_s: float) -> tuple[int, dict, bytes]:
    """Return ``(status, headers, raw_body)``; HTTP errors come back as data, not exceptions."""
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    opener = urllib.request.build_opener(_NoRedirect())
    try:
        with opener.open(request, timeout=max(1.0, timeout_s)) as response:
            return int(response.status), dict(response.headers), response.read()
    except urllib.error.HTTPError as error:
        return int(error.code), dict(error.headers or {}), error.read()
