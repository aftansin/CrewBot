"""Общая часть прокси-обхода, вынесенная из ``icalendar_feed.fetch``.

Та же идея: список узлов перемешивается на каждую попытку, обход внутри
попытки идёт подряд, первый ответивший — победил, мёртвый узел не держит
очередь. Используется и старым ICS-фетчером (напрямую, без этого модуля,
чтобы не трогать рабочий и покрытый тестами код), и новым клиентом
личного кабинета.
"""

from __future__ import annotations

import logging
import random

logger = logging.getLogger(__name__)


def proxy_order(proxies: list[str]) -> list[str | None]:
    if not proxies:
        return [None]
    order = list(proxies)
    random.shuffle(order)
    return order


def mask_proxy(proxy: str | None) -> str:
    if not proxy:
        return "напрямую"
    if "@" in proxy:
        scheme, _, tail = proxy.partition("://")
        return f"{scheme}://\u2026@{tail.rsplit('@', 1)[-1]}"
    return proxy


def socks_connector(proxy: str):
    """Коннектор для SOCKS5. Кидает ImportError, если aiohttp-socks не стоит."""
    from aiohttp_socks import ProxyConnector

    return ProxyConnector.from_url(proxy)


__all__ = ["mask_proxy", "proxy_order", "socks_connector"]
