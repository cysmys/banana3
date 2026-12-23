"""Pin public DNS results while retaining the original TLS hostname."""

import httpx


class PublicHTTPTransport(httpx.BaseTransport):
    def __init__(self):
        self.transport = httpx.HTTPTransport(retries=0, trust_env=False)

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        from webapp.backend.provider import _public_addresses, ProviderError

        if request.url.scheme != "https":
            raise httpx.ConnectError("HTTPS required", request=request)
        host = request.url.raw_host.decode("ascii")
        try:
            address = _public_addresses(host)[0]
        except ProviderError as exc:
            code = "provider_dns_failed" if isinstance(exc.__cause__, OSError) else "provider_address_blocked"
            raise ProviderError(code) from None
        pinned = httpx.Request(request.method, request.url.copy_with(host=address),
                               headers=request.headers, stream=request.stream,
                               extensions={**request.extensions, "sni_hostname": host})
        return self.transport.handle_request(pinned)

    def close(self):
        self.transport.close()
