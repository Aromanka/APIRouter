import httpx


def client(cfg, transport=None):
    options = cfg.http
    limits = httpx.Limits(
        max_connections=options.max_connections,
        max_keepalive_connections=options.max_keepalive_connections,
        keepalive_expiry=options.keepalive_expiry,
    )
    if transport is None:
        transport = httpx.AsyncHTTPTransport(
            proxy=cfg.proxy.url if cfg.proxy.enabled else None,
            trust_env=False,
            retries=0,
            limits=limits,
        )
    return httpx.AsyncClient(
        transport=transport,
        trust_env=False,
        follow_redirects=False,
        timeout=httpx.Timeout(**options.timeout.model_dump()),
    )
