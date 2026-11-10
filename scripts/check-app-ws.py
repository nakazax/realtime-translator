"""Deployed-app health check: opens /api/ws through the Databricks Apps proxy
and waits for Azure's session.created, the same handshake the browser makes.

Usage:
  .venv/bin/python scripts/check-app-ws.py --profile <cli-profile> --url https://<app>.databricksapps.com
  .venv/bin/python scripts/check-app-ws.py --url https://<app>.databricksapps.com   # service principal

Without --profile the token comes from a service principal (OAuth M2M), read
from DATABRICKS_HOST, DATABRICKS_CLIENT_ID and DATABRICKS_CLIENT_SECRET.

The session is closed as soon as session.created arrives, so the check costs
seconds of realtime-session time. Exit code 0 means the whole path
(browser -> app -> Azure) works; anything else prints the reason.
"""

import argparse
import base64
import asyncio
import json
import os
import subprocess
import sys
import urllib.parse
import urllib.request

import websockets


def profile_token(profile: str) -> str:
    """U2M token of a CLI profile. The SP variables are dropped: with them set the
    CLI would not use the profile's own login."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("DATABRICKS_")}
    return json.loads(
        subprocess.check_output(["databricks", "auth", "token", "-p", profile], env=env)
    )["access_token"]


def sp_token() -> str:
    """OAuth M2M token of the service principal in the environment."""
    host = os.environ["DATABRICKS_HOST"].rstrip("/")
    request = urllib.request.Request(
        f"{host}/oidc/v1/token",
        data=urllib.parse.urlencode(
            {"grant_type": "client_credentials", "scope": "all-apis"}
        ).encode(),
    )
    credentials = f"{os.environ['DATABRICKS_CLIENT_ID']}:{os.environ['DATABRICKS_CLIENT_SECRET']}"
    request.add_header(
        "Authorization", "Basic " + base64.b64encode(credentials.encode()).decode()
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)["access_token"]


async def check(profile: str | None, url: str, timeout: float) -> str:
    token = profile_token(profile) if profile else sp_token()
    ws_url = url.rstrip("/").replace("https://", "wss://", 1) + "/api/ws?target=ja"
    async with websockets.connect(
        ws_url,
        additional_headers={"Authorization": f"Bearer {token}"},
        open_timeout=timeout,
    ) as ws:
        event = json.loads(await asyncio.wait_for(ws.recv(), timeout))
    if event.get("type") != "session.created":
        raise RuntimeError(f"expected session.created, got {json.dumps(event)[:300]}")
    return event["session"]["id"]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--profile", help="Databricks CLI profile (U2M); omit to use the SP in the environment"
    )
    parser.add_argument("--url", required=True, help="App URL (https://...)")
    parser.add_argument("--timeout", type=float, default=30)
    args = parser.parse_args()
    try:
        session_id = asyncio.run(check(args.profile, args.url, args.timeout))
    except Exception as error:  # report any failure as a single line
        print(f"app WS check failed: {error!r}", file=sys.stderr)
        sys.exit(1)
    print(f"app WS check ok: session.created ({session_id})")


if __name__ == "__main__":
    main()
