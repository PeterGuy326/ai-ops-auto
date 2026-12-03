import asyncio
from contextlib import closing
from datetime import UTC, datetime
import ipaddress
import socket

import httpx
import pytest
from fastapi.testclient import TestClient

from ai_ops.api.main import app
from ai_ops.config import settings
from ai_ops.news import sources, workflow


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(workflow, "root", lambda: tmp_path)
    monkeypatch.setattr(settings, "api_key", "test-news-key")
    with closing(TestClient(app, base_url="https://localhost")) as http:
        yield http


def test_manage_feed_through_admin_session(client, tmp_path, monkeypatch):
    url = "https://example.org/feed"
    name = "科技/周刊"
    body = {"name": name, "url": url}
    checked = []

    async def read(_client, name, url, headers=None):
        checked.append((name, url))
        return [], None, None

    monkeypatch.setattr(sources, "read_feed", read)
    endpoint = "/admin/api/news/sources"
    assert client.post(endpoint, json=body).status_code == 401
    login = client.post("/admin/session", headers={"X-API-Key": "test-news-key"})
    assert login.status_code == 200
    assert client.post(endpoint, json=body).status_code == 403
    client.headers["X-CSRF-Token"] = login.json()["csrf"]
    assert client.post(endpoint, json=body).json() == {**body, "enabled": True}
    assert client.post(endpoint, json={**body, "name": "重复网址"}).status_code == 409
    assert client.post(endpoint, json={**body, "url": url + "/other"}).status_code == 409
    assert client.patch(endpoint, json={"name": "未知来源", "enabled": False}).status_code == 404

    now = datetime.now(UTC).isoformat()
    with sources.ledger(tmp_path) as db:
        db.execute("INSERT INTO stories VALUES(?,?,?,?,?,?)", (name, url + "/item", "旧闻", now, "", now))
        db.execute("UPDATE feeds SET etag='old',modified='old',enabled=(name=?)", (name,))
    assert client.patch(endpoint, json={"name": name, "enabled": False}).json() == {
        **body, "enabled": False
    }
    with sources.ledger(tmp_path) as db:
        assert db.execute("SELECT enabled FROM feeds WHERE name=?", (name,)).fetchone()[0] == 0
        assert db.execute("SELECT first_seen FROM stories").fetchone()[0] == now
    checked.clear()
    assert client.post("/admin/api/news/scan").json() == {"errors": {}}
    assert checked == []
    assert client.patch(endpoint, json={"name": name, "enabled": True}).json() == {
        **body, "enabled": True
    }
    assert checked == [(name, url)]
    assert client.post("/admin/api/news/scan").json() == {"errors": {}}
    assert checked == [(name, url), (name, url)]
    with sources.ledger(tmp_path) as db:
        assert tuple(db.execute("SELECT etag,modified FROM feeds WHERE name=?", (name,)).fetchone()) == (None, None)
        assert db.execute("SELECT count(*) FROM stories").fetchone()[0] == 1


@pytest.mark.parametrize("local_answer", ["8.8.8.8", "198.18.0.5"])
async def test_feed_transport_keeps_public_hostname_and_checks_redirect(monkeypatch, local_answer):
    requests = []
    dns_queries = []

    async def resolve(host, port, **kwargs):
        ip = local_answer if host == "source.example" else "127.0.0.1"
        return [(socket.AF_INET, socket.SOCK_STREAM, 0, "", (ip, port))]

    async def public_resolve(host):
        dns_queries.append(host)
        return [ipaddress.ip_address("8.8.8.8")]

    async def send(self, request):
        requests.append((request.url.host, request.headers["host"], request.extensions["sni_hostname"]))
        return httpx.Response(302, headers={"location": "https://destination.example/feed"})

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", resolve)
    monkeypatch.setattr(sources, "public_dns_addresses", public_resolve)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    async with sources.feed_client() as http:
        with pytest.raises(ValueError, match="公网"):
            await sources.read_feed(http, "source", "https://source.example/feed")
        with pytest.raises(ValueError, match="公网"):
            await sources.read_feed(http, "source", "https://198.18.0.5/feed")
    assert requests == [("8.8.8.8", "source.example", "source.example")]
    assert dns_queries == (["source.example"] if local_answer == "198.18.0.5" else [])


@pytest.mark.parametrize(("status", "content"), [(200, b"<html>"), (304, b"")])
def test_invalid_feed_cannot_be_added_or_reenabled(client, tmp_path, monkeypatch, status, content):
    client.headers["X-API-Key"] = "test-news-key"
    with sources.ledger(tmp_path) as db:
        db.execute("UPDATE feeds SET enabled=0 WHERE name='NVIDIA'")

    def response(request):
        return httpx.Response(status, content=content)

    monkeypatch.setattr(sources, "feed_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(response)))
    assert client.patch("/news/sources", json={"name": "NVIDIA", "enabled": True}).status_code == 422
    assert client.post("/news/sources", json={"name": "new", "url": "https://example.org/"}).status_code == 422
    assert client.post("/news/sources", json={"name": "new", "url": "http://example.org/"}).status_code == 422
    with sources.ledger(tmp_path) as db:
        assert db.execute("SELECT enabled FROM feeds WHERE name='NVIDIA'").fetchone()[0] == 0
        assert db.execute("SELECT name FROM feeds WHERE name='new'").fetchone() is None


@pytest.mark.parametrize(("status", "content"), [(403, b""), (200, b"invalid json")])
async def test_public_dns_failure_identifies_the_resolver(monkeypatch, status, content):
    async def get(self, url, **kwargs):
        return httpx.Response(status, content=content, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx.AsyncClient, "get", get)
    with pytest.raises(sources.FeedDNSUnavailable, match="公共 DNS"):
        await sources.public_dns_addresses("source.example")
