"""``fhir-ehr demo``: one command: server, synthetic data and the assistant.

The assistant opens in a native window (pywebview) and starts its guided tour by itself. Without the
``desktop`` extra, or with ``--browser``, it opens in the default web browser instead.
"""

from __future__ import annotations

import os
import socket
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path


def _free_port(preferred: int) -> int:
    for port in (preferred, 0):
        with socket.socket() as sock:
            try:
                sock.bind(("127.0.0.1", port))
            except OSError:
                continue
            return int(sock.getsockname()[1])
    raise RuntimeError("no free port")


def _wait_ready(url: str, timeout: float = 45.0) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            with urllib.request.urlopen(url + "/health", timeout=2):  # noqa: S310
                return
        except urllib.error.HTTPError:
            return  # any HTTP answer, even 401, means the server is up
        except OSError:
            time.sleep(0.3)
    raise RuntimeError("the server did not start in time")


def run(
    *,
    port: int = 8000,
    patients: int = 12,
    window: bool = True,
    tour: bool = True,
    speed: float = 1.0,
    language: str | None = None,
) -> int:
    home = Path(os.environ.get("FHIR_EHR_HOME", Path.home() / ".fhir-ehr-demo"))
    home.mkdir(parents=True, exist_ok=True)
    port = _free_port(port)
    base = f"http://127.0.0.1:{port}"
    os.environ.setdefault("EHR_DATABASE_URL", f"sqlite+pysqlite:///{(home / 'demo.db').as_posix()}")
    os.environ["EHR_BASE_URL"] = base

    from fhir_ehr.cli import seed  # imported late so the environment above is already in place

    loaded = seed(patients, 42)
    note = f"loaded {loaded} synthetic patients" if loaded else "using existing data"
    print(f"fhir-ehr demo: {note}")

    import uvicorn

    from fhir_ehr.api.app import create_app

    server = uvicorn.Server(
        uvicorn.Config(create_app(), host="127.0.0.1", port=port, log_level="warning")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    _wait_ready(base)

    query = []
    if tour:
        query.append("tour=1")
    if speed != 1.0:
        query.append(f"speed={speed}")
    if language:
        query.append(f"lang={language}")
    url = f"{base}/assistant" + ("?" + "&".join(query) if query else "")
    print(f"fhir-ehr demo: assistant at {url}")

    try:
        if window:
            try:
                import webview
            except ImportError:
                print(
                    "fhir-ehr demo: pywebview missing ('pip install .[desktop]'); using the browser"
                )
            else:
                webview.create_window(
                    "Clinical Assistant · fhir-patient-record",
                    url,
                    width=1180,
                    height=820,
                    min_size=(820, 600),
                )
                webview.start()
                return 0
        webbrowser.open(url)
        print("fhir-ehr demo: press Ctrl+C to stop")
        while thread.is_alive():
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.should_exit = True
        thread.join(timeout=5)
    return 0
