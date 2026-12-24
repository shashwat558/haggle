import json
import time
from collections.abc import AsyncIterator

import httpx
import pytest

from haggle.db.repo import Repo
from haggle.db.session import Database
from haggle.domain.models import Brief, CallState, Outcome, Speaker
from haggle.events.log import EventLog
from haggle.events.replay import replay
from haggle.tools.app import create_app
from haggle.tools.client import ToolClient, ToolServerError
from haggle.tools.contracts import CreateCall
from haggle.tools.security import sign, signed_headers, verify

SECRET = "test-secret"
BRIEF = Brief(customer="Acme", item="office chair", quantity=10, ceiling_total=50_000_00)


@pytest.fixture
async def client(db: Database) -> AsyncIterator[ToolClient]:
    app = create_app(db=db, secret=SECRET)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as http:
        yield ToolClient(http, SECRET)


async def open_call(c: ToolClient) -> str:
    call_id = await c.create_call(CreateCall(brief=BRIEF, vendor_id="v1", vendor_name="V"))
    await c.transition(call_id, CallState.DISCLOSE)
    await c.turn(
        call_id, 1, Speaker.AGENT, "Hi, I'm an AI assistant calling for Acme.", disclosure=True
    )
    await c.transition(call_id, CallState.QUALIFY)
    await c.transition(call_id, CallState.OPEN)
    return call_id


def test_signature_roundtrip() -> None:
    body = b'{"a":1}'
    h = signed_headers(body, SECRET)
    assert verify(body, SECRET, h["X-Haggle-Signature"], h["X-Haggle-Timestamp"])
    assert not verify(body + b" ", SECRET, h["X-Haggle-Signature"], h["X-Haggle-Timestamp"])
    old = int(time.time()) - 3600
    assert not verify(body, SECRET, sign(body, SECRET, old), str(old))


async def test_unsigned_request_rejected(client: ToolClient) -> None:
    r = await client.http.post(
        "/tools/get_brief", content=json.dumps({"call_id": "x", "seq": 1, "args": {}})
    )
    assert r.status_code == 401


async def test_full_negotiation_over_http(client: ToolClient, db: Database) -> None:
    c = client
    call_id = await open_call(c)
    brief = await c.tool(call_id, 2, "get_brief", {})
    assert brief.ok and brief.result and brief.result["brief"]["quantity"] == 10

    opening = await c.tool(call_id, 3, "next_move", {})
    assert opening.result and opening.result["action"] == "open"

    await c.turn(call_id, 4, Speaker.VENDOR, "Sixty thousand for all 10.")
    q = await c.tool(call_id, 4, "record_quote", {"unit_price": 6_000_00, "quantity": 10})
    assert q.ok and q.result and q.result["allowed"] is False

    counter = await c.tool(call_id, 5, "next_move", {})
    assert counter.result and counter.result["action"] == "counter"
    anchor = counter.result["authorized_price"]
    await c.turn(call_id, 5, Speaker.AGENT, f"Could you do {anchor // 100} for the lot?")

    await c.turn(call_id, 6, Speaker.VENDOR, f"Okay, {anchor // 100} works.")
    q2 = await c.tool(call_id, 6, "record_quote", {"unit_price": anchor // 10, "quantity": 10})
    assert q2.ok

    accept = await c.tool(call_id, 7, "next_move", {})
    assert accept.result and accept.result["action"] == "accept"
    assert accept.result["state"] == "confirm"

    early = await c.tool(call_id, 8, "end_call", {"outcome": "deal", "reason": "agreed"})
    assert not early.ok and early.error and early.error.code == "confirm"

    await c.turn(call_id, 9, Speaker.VENDOR, f"Yes, final is {anchor // 100}.")
    await c.turn(call_id, 10, Speaker.AGENT, f"Great, confirming {anchor // 100} total.")
    done = await c.tool(call_id, 11, "end_call", {"outcome": "deal", "reason": "agreed"})
    assert done.ok, done.error

    with db.session() as s:
        repo = Repo(s)
        assert repo.get_call(call_id).outcome is Outcome.DEAL
        assert repo.quotes(call_id)[-1].total == anchor
        assert [d.action.value for d in repo.decisions(call_id)] == ["open", "counter", "accept"]
        assert replay(EventLog(repo).load(call_id)).ok


async def test_idempotent_on_call_and_seq(client: ToolClient, db: Database) -> None:
    call_id = await open_call(client)
    await client.turn(call_id, 2, Speaker.VENDOR, "60000 total")
    a = await client.tool(call_id, 3, "record_quote", {"unit_price": 6_000_00, "quantity": 10})
    b = await client.tool(call_id, 3, "record_quote", {"unit_price": 6_000_00, "quantity": 10})
    assert a.result == b.result and b.replayed
    with db.session() as s:
        assert len(Repo(s).quotes(call_id)) == 1


async def test_quote_must_match_spoken_number(client: ToolClient) -> None:
    call_id = await open_call(client)
    await client.turn(call_id, 2, Speaker.VENDOR, "60000 total")
    r = await client.tool(call_id, 3, "record_quote", {"unit_price": 5_000_00, "quantity": 10})
    assert not r.ok and r.error and r.error.code == "quote_mismatch"


async def test_agent_price_without_authorization_is_409(client: ToolClient) -> None:
    call_id = await open_call(client)
    with pytest.raises(ToolServerError) as e:
        await client.turn(call_id, 2, Speaker.AGENT, "How about 30000?")
    assert e.value.status == 409 and e.value.code == "unauthorized_price"


async def test_price_before_disclosure_is_409(client: ToolClient) -> None:
    call_id = await client.create_call(CreateCall(brief=BRIEF, vendor_id="v1"))
    await client.transition(call_id, CallState.DISCLOSE)
    with pytest.raises(ToolServerError) as e:
        await client.turn(call_id, 1, Speaker.AGENT, "Can you do 30000?")
    assert e.value.code == "disclosure"


async def test_walk_away_requires_policy(client: ToolClient) -> None:
    call_id = await open_call(client)
    r = await client.tool(call_id, 2, "end_call", {"outcome": "walk_away", "reason": "meh"})
    assert not r.ok and r.error and r.error.code == "policy"


async def test_tools_refuse_after_close(client: ToolClient) -> None:
    call_id = await open_call(client)
    await client.close(call_id, Outcome.ABANDONED, "line dropped")
    r = await client.tool(call_id, 2, "next_move", {})
    assert not r.ok and r.error and r.error.code == "closed"
