# /code/dashboard/dashboard_app.py
"""
Operations dashboard of the virtual factory.

A small FastAPI app that shows the live plant state in a browser. It keeps no
state of its own: it polls the controller's ``GET /dashboard/state`` and hands
the JSON to the page, either pushed once per second over a WebSocket (``/ws``)
or on request (``/data``).

Routes:

- ``GET /``: the dashboard page, with the license embedded as formatted HTML.
- ``GET /license``: the license as plain text (UTF-8), exactly as in ``LICENSE.md``.
- ``GET /data``: the controller's dashboard state, once.
- ``WebSocket /ws``: the same state, pushed every second.

Configuration, read once at start-up from the environment:

- ``CONTROLLER_HOST``: host of the controller (default ``controller``).
- ``CONTROLLER_PORT``: port of the controller (default ``6000``).
- ``CONTROLLER_AUTH_TOKEN`` (or ``CONTROLLER_AUTH_TOKEN_FILE``): bearer token
  sent to the controller. Required, no default: the app refuses to start
  without one (see ``api/credentials.py``). It must match the controller's.

Data flow of one browser session:

```mermaid
sequenceDiagram
    participant B as Browser (dashboard.html)
    participant D as dashboard_app.py
    participant C as Controller

    B->>D: GET /
    D-->>B: page with the formatted license embedded
    B->>D: WebSocket /ws
    loop every second
        D->>C: GET /dashboard/state (bearer token, 2 s timeout)
        alt the controller answers
            C-->>D: state as JSON
            D-->>B: state as JSON
        else error or timeout
            D-->>B: {"error": "..."}
        end
    end
```

Licensing. The dashboard is Challenge Material of the hackathon HACK@TUM 2026,
(c) Siemens AG 2026, for registered participants during HACK@TUM 2026 only; the
full terms are in ``LICENSE.md``. The page carries that notice in its metadata
and footer and shows the license in a dialog, formatted with headings, a table
and links by ``dashboard/license_view.py``. The plain Markdown stays available
at ``/license``. The text comes from ``dashboard/LICENSE.md``, a copy of the
repository's ``LICENSE.md``: the Docker build context of the dashboard is
``datacenter/code``, so the repository root is not inside the image. A test
checks that the copy stays identical and that the formatted version contains
every word of the license in the same order. The app refuses to start if the
license or the page template is missing, or if the template has no place for
the license, so it can never run without it.

Security note. The dashboard has no authentication of its own: anyone who can
reach its port sees the controller state that it fetches with its token. Run it
only on the competition network.

Limitation. ``/ws`` fetches the state with the synchronous ``requests`` library
inside an ``async`` handler, so while the controller is slow or unreachable the
server's event loop is blocked for up to the 2 s timeout, once per second per
connected browser. That is fine for a few viewers; it would need an async HTTP
client for many.
"""

import asyncio
import json
import os
from pathlib import Path

import requests
from fastapi import FastAPI, WebSocket
from fastapi.responses import HTMLResponse, PlainTextResponse
from fastapi.websockets import WebSocketDisconnect

from api.credentials import load_token
from dashboard.license_view import render_license_html

app = FastAPI()

CONTROLLER_IP = os.getenv("CONTROLLER_HOST", "controller")
CONTROLLER_PORT = os.getenv("CONTROLLER_PORT", "6000")
CONTROLLER_TOKEN = load_token("CONTROLLER_AUTH_TOKEN")

# The page and the license are read next to this module, so the app does not
# depend on the working directory it is started from.
_DIRECTORY = Path(__file__).resolve().parent

# Marks, exactly once in ``dashboard.html``, where the license text goes.
LICENSE_PLACEHOLDER = "{{LICENSE_TEXT}}"


def _controller_headers() -> dict[str, str]:
    """Return the bearer-token header that the controller requires."""
    return {"Authorization": f"Bearer {CONTROLLER_TOKEN}"}


def _read_text(filename: str) -> str:
    """Read a UTF-8 text file that sits next to this module.

    Line endings are normalised to ``\\n``, so the text is the same on every
    platform.
    """
    return (_DIRECTORY / filename).read_text(encoding="utf-8")


def build_dashboard_page(template: str, license_html: str) -> str:
    """Return the page with the license embedded in its dialog.

    ``license_html`` is inserted as it is, so it must already be safe HTML;
    ``render_license_html()`` produces it with all text escaped.

    Args:
        template: The page, containing ``LICENSE_PLACEHOLDER`` exactly once.
        license_html: The formatted license to embed.

    Raises:
        ValueError: ``template`` does not contain the placeholder exactly once.
    """
    found = template.count(LICENSE_PLACEHOLDER)
    if found != 1:
        raise ValueError(
            f"dashboard.html must contain {LICENSE_PLACEHOLDER} exactly once, found {found}"
        )
    return template.replace(LICENSE_PLACEHOLDER, license_html)


# Loaded once at start-up. A missing file or placeholder stops the app here.
license_text = _read_text("LICENSE.md")
license_html = render_license_html(license_text)
dashboard_html_content = build_dashboard_page(_read_text("dashboard.html"), license_html)


@app.get("/", response_class=HTMLResponse)
async def get_dashboard() -> str:
    """Serve the dashboard page, with the formatted license embedded."""
    return dashboard_html_content


@app.get("/license", response_class=PlainTextResponse)
async def get_license() -> str:
    """Serve the license exactly as written in ``LICENSE.md``, as plain text.

    This is also the fallback for browsers that cannot show the dialog.
    """
    return license_text


@app.get("/data")
def data() -> dict:
    """Return the controller's dashboard state once.

    Any failure is returned as ``{"error": "<message>"}`` instead of raising,
    so the caller always gets JSON. Unlike ``/ws``, an HTTP error status from
    the controller is not treated as a failure: its body is returned as is.
    """
    try:
        r = requests.get(
            f"http://{CONTROLLER_IP}:{CONTROLLER_PORT}/dashboard/state",
            headers=_controller_headers(),
            timeout=2,
        )
        return r.json()
    except Exception as e:
        return {"error": str(e)}

@app.websocket("/ws")
async def ws(websocket: WebSocket) -> None:
    """Push the controller's dashboard state to the browser every second.

    A failed fetch (controller unreachable, a bad status, invalid JSON) is sent
    as ``{"error": "<message>"}`` and the loop keeps going, so the page
    recovers as soon as the controller does. The loop ends when the browser
    disconnects.
    """
    await websocket.accept()
    try:
        while True:
            payload = {}  # Always replaced below.

            try:
                r = requests.get(
                    f"http://{CONTROLLER_IP}:{CONTROLLER_PORT}/dashboard/state",
                    headers=_controller_headers(),
                    timeout=2,
                )
                r.raise_for_status()
                payload = r.json()
            except requests.exceptions.RequestException as e:
                payload = {"error": f"Controller unreachable or error: {e}"}
            except json.JSONDecodeError:
                payload = {"error": "Invalid JSON response from controller"}
            except Exception as e:
                payload = {"error": f"An unexpected error occurred while fetching data: {e}"}

            await websocket.send_text(json.dumps(payload))

            await asyncio.sleep(1)

    except WebSocketDisconnect:
        print("Client disconnected from WebSocket.")
    except Exception as e:
        print(f"An unexpected error occurred in WebSocket handler: {e}")
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=ee5a46989b417c0c418dae09607d61e77d6f1d8019f6f9a3e19cdd2f2fa18aa05c914155441565ead4975fa8283be7400f862769fa15ed84254545c9a595be41 sig=ti/DcjjNs6ML3UF76mm2n1fnjilSJhaaYi81bYqKOfS5Ph9hZy+LezkKlM8Bqa9sxdssbWHZb/JbGHFFUvlZET5nAdGSlIAqpsDuMhzxIUS+AptG/i+SaUEv/pmeyQlRMN6tPtptSZm9gyLAWzVnFM254qsBssPpFb1TcdMJIf1yT+LqV2bWZSNv5f92zBAOgJosH+m/2OqZDMCyPbXiO5iAEmX/anNr2gBHKZXrChbSVfnY12v1Fz4/cfLzbtIDdd8CStVszgPFmaL63WkcG6YRTzsXhRollOhcFfQeveGe9GC8H8wrsTIK9HwBs2JKIMz7pDMmzegzCUXozk2Wlj8Ca5w93i8dWoInTMEcKO7LCanRNmrkzXIg500x/V11TlEusK6JR8lIuNLxLwIYAzQQioghC4l08dtTmgB3AUFmJGqpwfSRXQFuVfbo9QbChVGxMcCYJHQtGSzhzc588m2WPdGs5N0TO5YtK9C/ioZrGFAEVqfUoqAlU3BuoisJ485ynSvCnUMO9J/8GkP4now7St1wBZIJpavFvyKSijATBkZEk2HsLfoq8ezBqG7oRszN6uICEww4nCWiaqc07FDpLsLNXkx7uJ54Au6UZqvAnI1Dh5Km/kIc5BAwaUW4R34raoqI4FgN90hHup++Ddy1FuAd322qcJ6L/28JCf1A5eCp0q5pI3yQD1cO8qEMtAxFW/7EGGqA4811Tijs1//E91uYZBz6tYihr51OJ8KepvzPKFRCnYYrm+8AOL0D+6CWCHETZ2nXvWcQwKUJW0gKycN7Io0pVCGIsp6mJgqDMWMo4AH0geuG0fTkzLkpcdFOPXX8X2Q0ITX8lKVEd1edLK8zAsEoBrYiVvgZz+RJHnPVsB+eiPm2Ddp2SUSZbB0clKZXrE4reNe/7W/tYk9uDga2Cyz18fgQ42aTCAhifL4QYhOj7pI0t+MPRXnbUFFZjJofF/bLFgNA/78PLp2TZ3mk7i6ajvNR7pYoEr10aG+YHiD6tGOey3sNBMBBApUKQhDFK/QqgvyMKLi07X6Twf10+HGQDPaSebjYyrz9oDEzfQhCAC4bQUF8F822+6PuWRgcbdlVFlira0qHdEiOiDAhX1OMJxhvoTaOugWNM01r8zyU2USUERooYiWzkRhQgWR5CuQldiyMKCutghWsJckGV749gPTlXglybIqbv5wfrRkUgokGQ/C54T2EN+gkT1Syxahfs8VudtjQRrGEanyQ2K3S4v2SQnNNX/US0g2tl1+RC/5NIR1VgVA8RBWSMefuj0qYJQpibUb9ieVG3Wipb2JTh3RX2h9reQ5DuUiA874FBXq0bjiIsbAPzX9/eaCddPukdagmCuFW3g==
