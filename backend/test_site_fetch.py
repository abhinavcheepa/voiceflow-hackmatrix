"""Offline tests for the website fetch boundary. No test opens a network connection."""

import asyncio
import gzip
import socket
from types import SimpleNamespace

import httpx
import pytest

import outbound_http
import rag
import site_fetch


PUBLIC = "93.184.216.34"
SHOP = "https://shop.test"


def reply(body=b"ok", *, status=200, mime="text/plain", **headers):
    return httpx.Response(status, headers={"Content-Type": mime, **headers}, stream=httpx.ByteStream(body))


@pytest.fixture
def network(monkeypatch):
    net = SimpleNamespace(hosts={"shop.test": [PUBLIC]}, lookups=[], requests=[], responses=[])
    numeric_lookup = socket.getaddrinfo

    def resolve(host, port, family, socktype, proto):
        net.lookups.append(host)
        records = []
        for address in net.hosts.get(host, [host]):
            # The OS handles every numeric spelling exactly as it would for a real
            # connection. AI_NUMERICHOST prevents DNS traffic even for a typo.
            records.extend(numeric_lookup(address, port, family, socktype, proto, socket.AI_NUMERICHOST))
        return records

    def handle(request):
        net.requests.append(request)
        assert net.responses, "Unexpected outgoing request"
        response = net.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    monkeypatch.setattr(site_fetch.httpx, "AsyncHTTPTransport", lambda *, trust_env: httpx.MockTransport(handle))
    monkeypatch.setattr(outbound_http, "ALLOW_EXTERNAL_WEB_CRAWL", True)
    return net


def fetch(url=SHOP, **options):
    return asyncio.run(site_fetch.fetch_page(url, **options))


@pytest.mark.parametrize("url,code", [
    ("http://localhost", "blocked_address"),
    ("http://127.0.0.1", "blocked_address"),
    ("http://0.0.0.0", "blocked_address"),
    ("http://169.254.169.254", "blocked_address"),
    ("http://[::1]", "blocked_address"),
    ("http://[::ffff:127.0.0.1]", "blocked_address"),
    ("http://2130706433", "blocked_address"),
    ("http://0x7f000001", "blocked_address"),
    ("http://0177.0.0.1", "blocked_address"),
    ("http://224.0.0.1", "blocked_address"),
    ("http://[ff02::1]", "blocked_address"),
    ("http://100.64.0.1", "blocked_address"),
    ("http://user@127.0.0.1", "blocked_address"),
    ("https://user:password@shop.test", "blocked_address"),
    ("https://@shop.test", "blocked_address"),
    ("ftp://shop.test", "bad_scheme"),
    ("http://shop.test:22", "blocked_address"),
    ("https:///missing-host", "blocked_address"),
])
def test_disallowed_destinations_never_connect(network, url, code):
    with pytest.raises(site_fetch.SiteFetchError) as caught:
        fetch(url)
    assert caught.value.code == code
    assert not network.requests


@pytest.mark.parametrize("records", [["10.0.0.5"], [PUBLIC, "::1"], [PUBLIC, "::ffff:10.0.0.5"]])
def test_every_address_is_checked_for_fetch_and_rag(network, records):
    network.hosts["shop.test"] = records
    with pytest.raises(site_fetch.SiteFetchError, match="blocked") as caught:
        fetch()
    assert caught.value.code == "blocked_address"
    with pytest.raises(ValueError, match="blocked"):
        rag.validate_external_url(SHOP)
    assert not network.requests


def test_crawl_switch_is_independent_and_blocks_before_dns(network, monkeypatch):
    monkeypatch.setattr(outbound_http, "ALLOW_EXTERNAL_WEB_CRAWL", False)
    monkeypatch.setattr(outbound_http, "ALLOW_EXTERNAL_TTS", True)
    for url in (SHOP, "http://localhost"):
        with pytest.raises(RuntimeError, match="ALLOW_EXTERNAL_WEB_CRAWL=false"):
            outbound_http.check_outbound_url_policy(url, purpose="crawl")
    with pytest.raises(site_fetch.SiteFetchError) as caught:
        fetch()
    assert caught.value.code == "blocked_address"
    assert not network.lookups and not network.requests
    assert rag.validate_external_url(SHOP) is True  # validation alone does not fetch


@pytest.mark.parametrize("mime", sorted(site_fetch._CONTENT_TYPES))
def test_public_page_returns_metadata_and_pins_the_connection(network, mime):
    data = "Café".encode("iso-8859-1")
    modified = "Wed, 04 Nov 2026 12:00:00 GMT"
    network.responses.append(reply(data, mime=mime + "; charset=iso-8859-1",
                                   ETag='"v1"', **{"Last-Modified": modified}))
    result = fetch(SHOP + "/menu?lang=fr#top", max_bytes=len(data))
    assert result == site_fetch.FetchResult(SHOP + "/menu?lang=fr", 200, mime, "Café", '"v1"', modified, 4)
    request, = network.requests
    assert network.lookups == ["shop.test"]
    assert request.url == httpx.URL("https://" + PUBLIC + "/menu?lang=fr")
    assert request.headers["host"] == "shop.test"
    assert request.extensions["sni_hostname"] == "shop.test"
    assert request.headers["user-agent"] == "VoiceGuruBot/1.0"


def test_redirect_to_private_is_blocked_before_second_request(network):
    network.hosts["redirect.test"] = ["10.0.0.5"]
    network.responses.append(reply(status=302, Location="https://redirect.test/new"))
    with pytest.raises(site_fetch.SiteFetchError) as caught:
        fetch()
    assert caught.value.code == "blocked_address"
    assert len(network.requests) == 1


def test_relative_and_cross_host_redirects_use_the_logical_url(network):
    network.hosts["other.test"] = [PUBLIC]  # shared hosting still needs its own TLS name
    network.responses.extend([reply(status=301, Location="../menu"),
                              reply(status=307, Location="https://other.test:80/hours"), reply()])
    result = fetch(SHOP + "/about/contact")
    assert result.final_url == "https://other.test:80/hours"
    assert [r.url.path for r in network.requests] == ["/about/contact", "/menu", "/hours"]
    assert [r.headers["host"] for r in network.requests] == ["shop.test", "shop.test", "other.test:80"]
    assert [r.extensions["sni_hostname"] for r in network.requests] == network.lookups
    assert all(r.url.host == PUBLIC for r in network.requests)


def test_fourth_redirect_is_refused(network):
    network.responses.extend(reply(status=302, Location=f"/{i}") for i in range(4))
    with pytest.raises(site_fetch.SiteFetchError) as caught:
        fetch()
    assert caught.value.code == "http_error"
    assert len(network.requests) == 4


def test_connect_failure_can_use_another_checked_address(network):
    network.hosts["shop.test"] = ["2606:4700:4700::1111", PUBLIC]
    network.responses.extend([httpx.ConnectError("first connection failed"), reply()])
    assert fetch().text == "ok"
    assert [r.url.host for r in network.requests] == network.hosts["shop.test"]
    assert network.lookups == ["shop.test"]


class CheckedStream(httpx.AsyncByteStream):
    def __init__(self, pieces):
        self.pieces = pieces
        self.read = 0
        self.closed = False

    async def __aiter__(self):
        for piece in self.pieces:
            self.read += 1
            yield piece

    async def aclose(self):
        self.closed = True


@pytest.mark.parametrize("headers,expected_read", [({"Content-Length": "30"}, 0), ({}, 2)])
def test_oversized_body_stops_and_closes_the_stream(network, headers, expected_read):
    stream = CheckedStream([b"123", b"456", b"never read"])
    network.responses.append(httpx.Response(200, headers={"Content-Type": "text/plain", **headers}, stream=stream))
    with pytest.raises(site_fetch.SiteFetchError) as caught:
        fetch(max_bytes=5)
    assert caught.value.code == "too_large"
    assert stream.closed and stream.read == expected_read


def test_gzip_size_limit_applies_to_decoded_content(network):
    compressed = gzip.compress(b"x" * 400)
    network.responses.extend(reply(compressed, **{"Content-Encoding": "gzip"}) for _ in range(2))
    with pytest.raises(site_fetch.SiteFetchError) as caught:
        fetch(max_bytes=100)
    assert caught.value.code == "too_large"
    assert fetch(max_bytes=400).text == "x" * 400


@pytest.mark.parametrize("status,mime,code", [
    (200, "image/png", "bad_content_type"), (404, "text/html", "http_error"),
])
def test_errors_do_not_disclose_url_query_or_page_body(network, status, mime, code):
    network.responses.append(reply(b"private body", status=status, mime=mime))
    with pytest.raises(site_fetch.SiteFetchError) as caught:
        fetch(SHOP + "/?key=private-query")
    assert caught.value.code == code
    assert "private body" not in str(caught.value) and "private-query" not in str(caught.value)


def test_deadline_includes_the_stream_and_closes_it(network):
    class StalledStream(CheckedStream):
        async def __aiter__(self):
            yield b"start"
            await asyncio.Event().wait()

    stream = StalledStream([])
    network.responses.append(httpx.Response(200, headers={"Content-Type": "text/plain"}, stream=stream))
    with pytest.raises(site_fetch.SiteFetchError) as caught:
        fetch(timeout=0.2)
    assert caught.value.code == "timeout" and stream.closed
