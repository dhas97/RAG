"""Read-only checks for the public Render service. No credentials or model calls."""

import argparse
import json
import time
from urllib.error import HTTPError
from urllib.request import urlopen

ORIGIN = "https://folio-rag-j0et.onrender.com"


def check(revision):
    for path, expected in [
        ("/health", 200),
        ("/ready", 200),
        ("/", 200),
        ("/metrics", 401),
        ("/api/admin/dashboard/", 401),
        ("/api/admin/invites/", 401),
        ("/api/documents/", 401),
    ]:
        try:
            response = urlopen(ORIGIN + path, timeout=60)
        except HTTPError as e:
            response = e
        with response:
            if response.status != expected:
                raise ValueError(
                    f"{path} returned {response.status}, expected {expected}"
                )
            release = response.headers.get("X-Release")
            if revision and release != revision[:12]:
                raise ValueError(f"Waiting for new release on {path}")
            if path == "/" and b"<title>Folio" not in response.read(8192):
                raise ValueError("Missing Folio page")
            if path in ("/health", "/ready"):
                key = path.strip("/") if path == "/ready" else "alive"
                if json.load(response).get(key) is not True:
                    raise ValueError(f"{path} not healthy")
            print(path, expected, release, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--revision")
    parser.add_argument("--wait", type=int, default=0)
    args = parser.parse_args()
    deadline = time.monotonic() + args.wait
    while True:
        try:
            check(args.revision)
            break
        except (ValueError, OSError) as error:
            if time.monotonic() >= deadline:
                raise SystemExit(str(error))
            print(error, flush=True)
            time.sleep(20)
