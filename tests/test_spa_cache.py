"""Панель после выкатки должна обновляться сама.

Файлы сборки названы по хешу содержимого, и только `index.html` говорит, какие
это имена. Если браузеру разрешить его кэшировать, он будет грузить прежний
бандл сколько угодно долго: выкатка прошла, а человек видит старую панель.
Так и случилось с ролью судьи — роль была на сервере, а в диалоге не появлялась.
"""
from pathlib import Path

import pytest

DIST = Path(__file__).resolve().parents[1] / "frontend" / "dist"

pytestmark = pytest.mark.skipif(
    not (DIST / "index.html").is_file(),
    reason="фронтенд не собран — проверять нечего",
)


def test_the_page_is_never_served_from_cache(client):
    """Любой адрес панели отдаётся с запретом на кэш: клиентский роутинг
    означает, что каждый из них — это `index.html`."""
    for path in ("/", "/verify", "/players", "/favicon.ico"):
        res = client.get(path)
        assert res.status_code == 200, path
        assert res.headers.get("cache-control") == "no-cache", path
