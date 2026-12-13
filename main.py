import json
import time
from http.client import IncompleteRead
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from config import API_URL

MAX_ATTEMPTS = 3


class RequestFailure(Exception):
    def __init__(self, attempts, transient):
        self.attempts = attempts
        self.transient = transient
        super().__init__(attempts[-1]["error"])


def get_response(payload, key):
    request = Request(
        API_URL,
        data=json.dumps(payload, allow_nan=False).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "X-OpenRouter-Cache": "false",
        },
        method="POST",
    )
    attempts = []
    for attempt in range(MAX_ATTEMPTS):
        started = time.time()
        try:
            with urlopen(request, timeout=90) as response:
                body = response.read().decode("utf-8", errors="replace")
                cache_status = response.headers.get("X-OpenRouter-Cache-Status")
            attempts.append({"started": started, "finished": time.time(), "cache_status": cache_status})
            return body, attempts
        except HTTPError as error:
            status = error.code
            print(error.read().decode("utf-8", errors="replace"))
            error.close()
            transient = status in (408, 429) or 500 <= status <= 599
            reason = f"HTTP {status}"
        except (URLError, TimeoutError, ConnectionError, IncompleteRead) as error:
            transient = True
            reason = type(error).__name__
        attempts.append({"started": started, "finished": time.time(), "error": reason})
        if not transient or attempt + 1 == MAX_ATTEMPTS:
            raise RequestFailure(attempts, transient)
        time.sleep(2 ** attempt)
