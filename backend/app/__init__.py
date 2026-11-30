"""Package init. Its one job is to make TLS use the operating system's own
trust store before anything opens a connection.

Why it has to happen here, and this early: every HTTPS client in this project
— httpx, requests, aiohttp — builds its default SSL context from `certifi`, a
fixed bundle of public roots. On a network that terminates TLS at a corporate
proxy, the certificate the client is actually shown is signed by that proxy's
own root, which is installed in the machine's store and is not in certifi. The
handshake then fails with "self-signed certificate in certificate chain".

That failure is invisible in this product. `get_live_price` catches every
exception and returns None, and the morning briefing prints "н/д" for the
value. On 2026-11-30 the public digest went out with SBER, GAZP and LKOH all
reading "н/д" — the entire MOEX block, which is 57% of what this platform
covers — while ISS was answering perfectly and had SBER at 287.39. The
subscribers were told there was no data about the Russian market; what there
actually was, was a proxy certificate.

`truststore` makes the standard library build its contexts from the OS store
instead, so enterprise roots work and public ones keep working. It is injected
on import of `app`, which every entry point and script does before it can
reach the network. On a server with no such proxy this changes nothing.
"""

import logging as _logging

try:
    import truststore as _truststore

    _truststore.inject_into_ssl()
except Exception as _exc:  # pragma: no cover - optional dependency
    # Never fatal: without it the public roots still work, which is every
    # network except one behind an intercepting proxy.
    _logging.getLogger(__name__).info(
        "truststore unavailable (%s); TLS falls back to the certifi bundle, "
        "which fails behind a TLS-intercepting proxy", _exc)
