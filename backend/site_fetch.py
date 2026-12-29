"""Fetch a public website page with DNS pinning and a bounded response."""

import asyncio
import ipaddress
import socket
import zlib
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

import httpx

import egress
import outbound_http


_CONTENT_TYPES = {
    "text/html", "application/xhtml+xml", "text/plain", "application/xml",
    "text/xml", "application/json", "application/ld+json",
}
_REDIRECTS = {301, 302, 303, 307, 308}


class SiteFetchError(ValueError):
    """The code is stable and the message is safe to show to the site owner."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class FetchResult:
    final_url: str
    status: int
    content_type: str
    text: str
    etag: str | None
    last_modified: str | None
    bytes: int


def resolve_public_target(url: str) -> tuple[httpx.URL, tuple[str, ...]]:
    """Validate the logical URL and return the numeric destinations safe to dial."""
    if not isinstance(url, str) or "\\" in url or any(
        char.isspace() or ord(char) < 32 or ord(char) == 127 for char in url
    ):
        raise SiteFetchError("blocked_address", "Malformed website address is blocked.")
    try:
        parts = urlsplit(url)
        port = parts.port
        target = httpx.URL(url).copy_with(fragment=None)
    except (ValueError, httpx.InvalidURL):
        raise SiteFetchError("blocked_address", "Malformed website address or port is blocked.") from None
    if parts.scheme not in ("http", "https"):
        raise SiteFetchError("bad_scheme", "Only HTTP and HTTPS website URLs are allowed.")
    host = target.raw_host.decode("ascii")
    if not host or "@" in parts.netloc or "%" in host or port not in (None, 80, 443):
        raise SiteFetchError("blocked_address", "Website URLs with a missing host, userinfo or disallowed port are blocked.")
    name = host.lower().rstrip(".")
    if name in ("localhost", "metadata.google.internal") or name.endswith(".localhost"):
        raise SiteFetchError("blocked_address", "Local website addresses are blocked.")

    try:
        with egress.anywhere():
            records = socket.getaddrinfo(host, port or (443 if target.scheme == "https" else 80),
                                         socket.AF_UNSPEC, socket.SOCK_STREAM, socket.IPPROTO_TCP)
    except TimeoutError:
        raise SiteFetchError("timeout", "Website address lookup timed out.") from None
    except (OSError, UnicodeError):
        raise SiteFetchError("http_error", "Could not resolve the website address.") from None
    if not records:
        raise SiteFetchError("http_error", "The website has no address records.")

    addresses = []
    for family, _, _, _, sockaddr in records:
        if family not in (socket.AF_INET, socket.AF_INET6):
            raise SiteFetchError("blocked_address", "Unsupported address family is blocked.")
        try:
            address = ipaddress.ip_address(sockaddr[0])
        except ValueError:
            raise SiteFetchError("blocked_address", "Invalid website address record is blocked.") from None
        if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
            address = address.ipv4_mapped
        if (not address.is_global or address.is_multicast or address.is_reserved
                or (isinstance(address, ipaddress.IPv6Address) and address.is_site_local)):
            raise SiteFetchError("blocked_address", "Non-public website addresses are blocked.")
        numeric = str(address)
        if numeric not in addresses:
            addresses.append(numeric)
    return target, tuple(addresses)


async def _request(transport, target, addresses, timeout):
    headers = {"Host": target.netloc, "User-Agent": "VoiceGuruBot/1.0", "Accept-Encoding": "gzip, identity"}
    extensions = {
        "sni_hostname": target.raw_host.decode("ascii"),
        "timeout": dict.fromkeys(("connect", "read", "write", "pool"), timeout),
    }
    for address in addresses:
        request = httpx.Request("GET", target.copy_with(host=address), headers=headers, extensions=extensions)
        try:
            return await transport.handle_async_request(request)
        except httpx.ConnectError:
            if address == addresses[-1]:
                raise


async def _read_page(response, target, max_bytes):
    content_type = response.headers.get("content-type", "").partition(";")[0].strip().lower()
    if content_type not in _CONTENT_TYPES:
        raise SiteFetchError("bad_content_type", "The response is not a supported text format.")
    too_large = "Website response exceeds the size limit."
    length = response.headers.get("content-length")
    if length is not None:
        try:
            declared_length = int(length)
        except ValueError:
            raise SiteFetchError("http_error", "Invalid website response length.") from None
        if declared_length < 0:
            raise SiteFetchError("http_error", "Invalid website response length.")
        if declared_length > max_bytes:
            raise SiteFetchError("too_large", too_large)

    encoding = response.headers.get("content-encoding", "identity").strip().lower()
    if encoding not in ("gzip", "identity"):
        raise SiteFetchError("http_error", "Website returned an unsupported content encoding.")
    decoder = zlib.decompressobj(16 + zlib.MAX_WBITS) if encoding == "gzip" else None
    body = bytearray()
    received = 0
    async for piece in response.aiter_raw():
        received += len(piece)
        if received > max_bytes:
            raise SiteFetchError("too_large", too_large)
        if decoder is None:
            body.extend(piece)
            continue
        # Bound decoded bytes as well as wire bytes, including concatenated gzip members.
        while piece:
            if decoder.eof:
                decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
            body.extend(decoder.decompress(piece, max_bytes - len(body) + 1))
            if len(body) > max_bytes:
                raise SiteFetchError("too_large", too_large)
            piece = decoder.unused_data
    if decoder is not None and not decoder.eof:
        raise SiteFetchError("http_error", "Incomplete compressed website response.")
    try:
        text = body.decode(response.encoding or "utf-8", errors="replace")
    except LookupError:
        text = body.decode("utf-8", errors="replace")
    return FetchResult(str(target), response.status_code, content_type, text, response.headers.get("etag"),
                       response.headers.get("last-modified"), len(body))


async def fetch_page(url: str, *, max_bytes: int = 1_500_000, timeout: float = 8.0,
                     max_redirects: int = 3) -> FetchResult:
    """Fetch one page within a single deadline covering DNS, redirects and streaming."""
    try:
        async with asyncio.timeout(timeout):
            for hop in range(max_redirects + 1):
                try:
                    outbound_http.check_outbound_url_policy(url, purpose="crawl")
                except RuntimeError:
                    raise SiteFetchError("blocked_address", "Website crawling is disabled by policy.") from None
                target, addresses = await asyncio.to_thread(resolve_public_target, url)
                # A fresh pool per hop prevents TLS reuse across names that share an IP.
                async with httpx.AsyncHTTPTransport(trust_env=False) as transport:
                    response = await _request(transport, target, addresses, timeout)
                    try:
                        if response.status_code in _REDIRECTS:
                            location = response.headers.get("location")
                            if not location or hop >= max_redirects:
                                raise SiteFetchError("http_error", "Missing redirect destination or redirect limit reached.")
                            try:
                                url = urljoin(str(target), location)
                            except ValueError:
                                raise SiteFetchError("blocked_address", "Malformed redirect address is blocked.") from None
                            continue
                        if not 200 <= response.status_code < 300:
                            raise SiteFetchError("http_error", f"Website returned HTTP {response.status_code}.")
                        return await _read_page(response, target, max_bytes)
                    finally:
                        await response.aclose()
    except (TimeoutError, httpx.TimeoutException):
        raise SiteFetchError("timeout", "Website request timed out.") from None
    except (httpx.HTTPError, OSError, zlib.error):
        raise SiteFetchError("http_error", "Could not read the website response.") from None
    raise SiteFetchError("http_error", "Website redirect limit reached.")
