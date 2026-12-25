"""SSRF regression tests for DNS-pinned public HTTP requests."""

from __future__ import annotations

import http.client
import io
import socket
from unittest.mock import Mock

import pytest

import services.url_safety as url_safety
from services.url_safety import PublicHTTPResponse, UnsafePublicURL


def _dns_result(ip: str, port: int) -> list[tuple]:
    family = socket.AF_INET6 if ":" in ip else socket.AF_INET
    sockaddr = (ip, port, 0, 0) if family == socket.AF_INET6 else (ip, port)
    return [(family, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", sockaddr)]


@pytest.mark.parametrize(
    "ip",
    [
        "127.0.0.1",
        "10.0.0.1",
        "169.254.169.254",
        "100.64.0.1",
        "192.0.2.1",
        "::1",
        "fe80::1",
    ],
)
def test_is_safe_public_http_url_rejects_non_global_addresses(
    monkeypatch: pytest.MonkeyPatch,
    ip: str,
) -> None:
    monkeypatch.setattr(
        url_safety.socket,
        "getaddrinfo",
        lambda host, port, **kwargs: _dns_result(ip, port),
    )

    assert url_safety.is_safe_public_http_url("https://model.example/score") is False


def test_is_safe_public_http_url_requires_every_resolved_address_to_be_public(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        url_safety.socket,
        "getaddrinfo",
        lambda host, port, **kwargs: [
            *_dns_result("93.184.216.34", port),
            *_dns_result("127.0.0.1", port),
        ],
    )

    assert url_safety.is_safe_public_http_url("https://model.example/score") is False


def test_request_uses_the_validated_numeric_socket_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connected_to: list[tuple] = []

    class _Socket:
        def settimeout(self, timeout: float) -> None:
            assert timeout == 7

        def connect(self, sockaddr: tuple) -> None:
            connected_to.append(sockaddr)

        def close(self) -> None:
            pass

    def _unexpected_dns(*args, **kwargs):
        raise AssertionError("socket.connect must not perform another hostname lookup")

    monkeypatch.setattr(url_safety.socket, "socket", lambda *args: _Socket())
    monkeypatch.setattr(url_safety.socket, "getaddrinfo", _unexpected_dns)
    addresses = tuple(
        (family, socktype, proto, sockaddr)
        for family, socktype, proto, _canonname, sockaddr in _dns_result(
            "93.184.216.34", 443
        )
    )

    sock = url_safety._connect_resolved_addresses(addresses, 7)

    assert sock is not None
    assert connected_to == [("93.184.216.34", 443)]


def test_request_revalidates_and_blocks_a_private_redirect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requests: list[str] = []

    def _getaddrinfo(host: str, port: int, **kwargs):
        ip = "93.184.216.34" if host == "public.example" else "169.254.169.254"
        return _dns_result(ip, port)

    def _request_once(target, **kwargs):
        requests.append(target.parsed.geturl())
        return PublicHTTPResponse(
            status=302,
            body=b"",
            headers={"location": "http://metadata.example/latest"},
            url=target.parsed.geturl(),
        )

    monkeypatch.setattr(url_safety.socket, "getaddrinfo", _getaddrinfo)
    monkeypatch.setattr(url_safety, "_request_once", _request_once)

    with pytest.raises(UnsafePublicURL, match="non-public"):
        url_safety.request_public_http_url("https://public.example/score")

    assert requests == ["https://public.example/score"]


def test_cross_origin_redirect_drops_authorization_and_re_resolves(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resolved_hosts: list[str] = []
    requests: list[tuple[str, str, bytes | None, dict[str, str]]] = []

    def _getaddrinfo(host: str, port: int, **kwargs):
        resolved_hosts.append(host)
        return _dns_result("93.184.216.34", port)

    def _request_once(target, **kwargs):
        requests.append(
            (
                target.parsed.geturl(),
                kwargs["method"],
                kwargs["data"],
                dict(kwargs["headers"]),
            )
        )
        if len(requests) == 1:
            return PublicHTTPResponse(
                status=307,
                body=b"",
                headers={"location": "https://other.example/v2/score"},
                url=target.parsed.geturl(),
            )
        return PublicHTTPResponse(
            status=200,
            body=b"{}",
            headers={},
            url=target.parsed.geturl(),
        )

    monkeypatch.setattr(url_safety.socket, "getaddrinfo", _getaddrinfo)
    monkeypatch.setattr(url_safety, "_request_once", _request_once)

    response = url_safety.request_public_http_url(
        "https://model.example/score",
        method="POST",
        data=b"payload",
        headers={"Authorization": "Bearer secret", "Content-Type": "application/json"},
    )

    assert response.status == 200
    assert resolved_hosts == ["model.example", "other.example"]
    assert requests[1][1:3] == ("POST", b"payload")
    assert "Authorization" not in requests[1][3]
    assert requests[1][3]["Content-Type"] == "application/json"


def _serve_responses(monkeypatch: pytest.MonkeyPatch, *messages: bytes):
    """Use real HTTP response parsing with one in-memory connection per hop."""
    monkeypatch.setattr(
        url_safety.socket,
        "getaddrinfo",
        lambda host, port, **kwargs: _dns_result("93.184.216.34", port),
    )
    connections = []
    for message in messages:
        sock = Mock()
        sock.makefile.return_value = io.BytesIO(message)
        response = http.client.HTTPResponse(sock)
        response.begin()
        connection = Mock(spec=http.client.HTTPConnection)
        connection.getresponse.return_value = response
        connections.append(connection)
    monkeypatch.setattr(
        url_safety, "_PinnedHTTPConnection", Mock(side_effect=connections)
    )
    return connections


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_redirect_closes_unread_body_before_following(monkeypatch, status):
    redirect, final = _serve_responses(
        monkeypatch,
        f"HTTP/1.1 {status} Redirect\r\n".encode()
        + b"Location: /old\r\nlOcAtIoN: /final\r\nConnection: close\r\n"
        + b"Content-Length: 100\r\n\r\nabandoned redirect body",
        b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nOK",
    )
    intermediate = redirect.getresponse.return_value
    intermediate.read = Mock(side_effect=AssertionError("read discarded redirect body"))

    def check_closed(*args, **kwargs):
        assert intermediate.closed
        redirect.close.assert_called_once_with()

    final.request.side_effect = check_closed
    result = url_safety.request_public_http_url(
        "http://public.example/start",
        method="POST",
        data=b"payload",
        max_response_bytes=2,
    )
    assert result.status == 200
    assert result.body == b"OK"
    assert result.url == "http://public.example/final"
    expected_method, expected_data = (
        ("POST", b"payload") if status in {307, 308} else ("GET", None)
    )
    final.request.assert_called_once_with(
        expected_method, "/final", body=expected_data, headers={}
    )
    intermediate.read.assert_not_called()
    final.close.assert_called_once_with()


@pytest.mark.parametrize("limit", [0, 2])
def test_redirect_loop_obeys_hop_limit_with_large_bodies(monkeypatch, limit):
    message = (
        b"HTTP/1.1 302 Found\r\nLocation: /loop\r\nContent-Length: 4\r\n\r\nbody"
    )
    connections = _serve_responses(monkeypatch, *([message] * (limit + 1)))
    with pytest.raises(ValueError, match="exceeded the redirect limit"):
        url_safety.request_public_http_url(
            "http://public.example/loop", max_redirects=limit, max_response_bytes=2
        )
    for connection in connections:
        connection.close.assert_called_once_with()
        assert connection.getresponse.return_value.closed


@pytest.mark.parametrize(
    "headers",
    [
        b"200 OK\r\nLocation: /unused",
        b"404 Missing",
        b"300 Multiple Choices\r\nLocation: /unused",
        b"302 Found",
        b"302 Found\r\nLocation: /unused\r\nLocation: ",
    ],
)
@pytest.mark.parametrize("limit", [3, 4])
def test_terminal_responses_keep_bounded_bodies(monkeypatch, headers, limit):
    (connection,) = _serve_responses(
        monkeypatch, b"HTTP/1.1 " + headers + b"\r\nContent-Length: 4\r\n\r\nbody"
    )
    url = "http://public.example/terminal"
    if limit == 4:
        response = url_safety.request_public_http_url(url, max_response_bytes=limit)
        assert response.body == b"body"
        assert response.status == int(headers[:3])
        assert response.url == url
    else:
        with pytest.raises(ValueError, match="exceeded the size limit"):
            url_safety.request_public_http_url(url, max_response_bytes=limit)
    assert connection.getresponse.return_value.closed
    connection.close.assert_called_once_with()


def test_truncated_chunked_body_is_ignored_only_on_intermediate_hop(monkeypatch):
    truncated = b"Transfer-Encoding: chunked\r\n\r\n5\r\nab"
    redirect, final = _serve_responses(
        monkeypatch,
        b"HTTP/1.1 302 Found\r\nLocation: /final\r\n" + truncated,
        b"HTTP/1.1 200 OK\r\n" + truncated,
    )
    with pytest.raises(http.client.IncompleteRead):
        url_safety.request_public_http_url("http://public.example/start")
    final.request.assert_called_once_with("GET", "/final", body=None, headers={})
    for connection in (redirect, final):
        assert connection.getresponse.return_value.closed
        connection.close.assert_called_once_with()


def test_short_content_length_final_body_keeps_http_client_bounded_read(monkeypatch):
    _serve_responses(
        monkeypatch, b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\nab"
    )
    # HTTPResponse.read(amount) returns the available bytes on premature EOF.
    response = url_safety.request_public_http_url("http://public.example/final")
    assert response.body == b"ab"
