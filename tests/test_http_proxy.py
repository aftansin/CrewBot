"""Общий прокси-обход (используется и старым фетчером, и порталом)."""
from __future__ import annotations

from app.http.proxy import mask_proxy, proxy_order


def test_empty_list_means_direct():
    assert proxy_order([]) == [None]


def test_single_proxy_is_the_only_step():
    assert proxy_order(["socks5://1.2.3.4:1080"]) == ["socks5://1.2.3.4:1080"]


def test_order_covers_both_and_is_full():
    orders = {tuple(proxy_order(["socks5://a:1080", "socks5://b:1081"])) for _ in range(50)}
    assert orders == {
        ("socks5://a:1080", "socks5://b:1081"),
        ("socks5://b:1081", "socks5://a:1080"),
    }


def test_mask_proxy_hides_credentials():
    masked = mask_proxy("socks5://user:secret@1.2.3.4:1080")
    assert "secret" not in masked
    assert "1.2.3.4:1080" in masked


def test_mask_proxy_none_means_direct():
    assert mask_proxy(None) == "напрямую"
