"""Run pytest with outbound socket connections restricted to loopback."""

import ipaddress
import socket
import sys


def local(host) -> bool:
    if isinstance(host, bytes):
        host = host.decode("ascii", errors="replace")
    if host in ("localhost", None):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def main():
    original_resolve = socket.getaddrinfo
    original_connect = socket.socket.connect
    original_connect_ex = socket.socket.connect_ex
    def resolve(host, *args, **kwargs):
        if not local(host):
            raise OSError("External DNS disabled during tests")
        return original_resolve(host, *args, **kwargs)
    def connect(sock, address):
        if isinstance(address, tuple) and not local(address[0]):
            raise OSError("External connections disabled during tests")
        return original_connect(sock, address)
    def connect_ex(sock, address):
        if isinstance(address, tuple) and not local(address[0]):
            raise OSError("External connections disabled during tests")
        return original_connect_ex(sock, address)
    socket.getaddrinfo = resolve
    socket.socket.connect = connect
    socket.socket.connect_ex = connect_ex
    import pytest
    return pytest.main(sys.argv[1:] or ["webapp/backend/tests", "-q", "-p", "no:cacheprovider"])


if __name__ == "__main__":
    raise SystemExit(main())
