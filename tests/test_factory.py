"""PILOT-02: our adapter against the Week 2 harness's own front door, on this computer."""

import base64
import os
import socket
import subprocess
import tarfile
import time
from pathlib import Path

import httpx
import pytest

from operator_agent.connectors.base import CallFailed, CallUnknown
from operator_agent.connectors.factory import Delivery, FactoryStandIn, FactoryV1

ROOT = Path(__file__).resolve().parent.parent
pytestmark = pytest.mark.xdist_group("front-door")
WEEK2 = Path(os.environ.get("WEEK2_HARNESS", ROOT.parent.parent / "week-2" / "technical-challenge"))
COMMIT = "29660f5"
NOW = "2027-01-08T12:00:00"
WORLD = {"mcp_url": "https://world.example/mcp", "factory_token": "none", "app_token": "none"}
SECRET = "whsec_" + base64.b64encode(b"only for this local test").decode()


def order(key="order-1", **changes):
    fields = {"order_id": key, "run_id": "run-1", "kind": "new_product", "client_name": "Marlow Tickets"}
    return fields | {"channel": "factory-v1", "request_text": "Two small changes."} | changes


@pytest.fixture(scope="module")
def front_door(tmp_path_factory):
    if not (WEEK2 / ".git").exists():
        pytest.skip("the Week 2 repository is not on this computer")
    code = ROOT / "state" / f"week2-{COMMIT}"
    if not (code / "pyproject.toml").exists():
        code.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "-C", WEEK2, "archive", "-o", code / "code.tar", COMMIT], check=True)
        with tarfile.open(code / "code.tar") as tar:
            tar.extractall(code, filter="data")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    # No key of ours reaches it, and it doesn't work on orders, so it can't call a model.
    env = {
        k: v
        for k, v in os.environ.items()
        if not any(w in k for w in ("KEY", "TOKEN", "SECRET", "VIRTUAL_ENV"))
    }
    folder = tmp_path_factory.mktemp("week2")
    args = [
        "uv",
        "run",
        "--quiet",
        "--no-dev",
        "--project",
        code,
        "python",
        ROOT / "scripts" / "front_door.py",
    ]
    with open(folder / "log.txt", "w") as log:
        server = subprocess.Popen(
            [*map(str, args), str(folder), str(port), SECRET], env=env, stdout=log, stderr=log
        )
    url = f"http://127.0.0.1:{port}"
    for _ in range(240):
        try:
            httpx.get(f"{url}/health", timeout=1)
            break
        except httpx.HTTPError:
            assert server.poll() is None, (folder / "log.txt").read_text()[-1500:]
            time.sleep(0.25)
    yield f"{url}/mcp"
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(server.pid)], capture_output=True)
    else:
        server.terminate()


@pytest.mark.req("PILOT-02", "PILOT-01")
async def test_the_week_2_front_door_accepts_our_order_once_and_reports_on_it(front_door):
    factory = FactoryV1(front_door, SECRET, WORLD, lambda: NOW)
    delivery = Delivery({"factory-v1": factory})
    about = await factory.describe()
    assert about["contract_version"] == "1" and about["name"] == "delivery-harness"
    assert await delivery.read("order_status", "order-1") is None
    placed = await delivery.call("submit_order", order(), "order-1")
    assert placed["id"] and placed == await delivery.call("submit_order", order(), "order-1")
    status = await delivery.read("order_status", "order-1")
    assert (status["id"], status["state"]) == ("order-1", "queued")
    await factory.aclose()


async def test_a_wrong_signature_is_a_refusal_and_a_dead_line_is_unknown(front_door):
    stranger = FactoryV1(front_door, "whsec_" + base64.b64encode(b"wrong").decode(), WORLD, lambda: NOW)
    with pytest.raises(CallFailed, match="401"):
        await stranger.describe()
    nobody = FactoryV1("http://127.0.0.1:9/mcp", SECRET, WORLD, lambda: NOW)
    with pytest.raises(CallUnknown):
        await nobody.call("submit_order", order(), "order-1")


@pytest.mark.req("PILOT-01")
async def test_an_order_without_the_contract_fields_or_with_an_unknown_channel_is_refused(tmp_path):
    delivery = Delivery({"factory-v1": FactoryStandIn(tmp_path / "s.db", lambda: NOW)})
    for wrong in (order(request_text=""), order(kind="gift"), order(price=5), order(channel="email")):
        with pytest.raises(CallFailed):
            await delivery.call("submit_order", wrong, "order-1")
    assert delivery.all() == []
