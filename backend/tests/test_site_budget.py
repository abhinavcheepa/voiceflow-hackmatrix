"""The website stays light: an update that makes it slow fails here, before it can go live.

Bytes as they travel (the .br copies). A limit is a promise to a visitor on a slow phone: make the page lighter
rather than the number bigger.
"""

import os
import re

import pytest

WEBUI = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "webui")
KB = 1024
PUBLIC = sorted(f for f in os.listdir(os.path.join(WEBUI, "site")) if f.endswith(".html"))


def _travels(name: str) -> int:
    path = os.path.join(WEBUI, *name.split("/"))
    return os.path.getsize(path + ".br" if os.path.exists(path + ".br") else path)


def _first_load(page: str) -> dict[str, int]:
    """What a browser fetches before the page is complete."""
    with open(os.path.join(WEBUI, page), encoding="utf-8") as f:
        return {name: _travels(name) for name in set(re.findall(r'(?:src|href)="/(assets/[^"]+)"', f.read()))}


@pytest.mark.parametrize("page", [*(f"site/{p}" for p in PUBLIC), "index.html"])
def test_a_first_visit_stays_light(page):
    files = _first_load(page)
    assert sum(files.values()) < 160 * KB, files
    assert max(size for name, size in files.items() if not name.endswith(".js")) < 35 * KB, files


def test_no_part_of_the_app_grows_out_of_hand():
    scripts = {f: _travels(f"assets/{f}") for f in os.listdir(os.path.join(WEBUI, "assets")) if f.endswith((".js", ".css"))}
    main = next(f for f in scripts if f.startswith("index-") and f.endswith(".js"))
    assert scripts.pop(main) < 70 * KB
    assert max(scripts.values()) < 17 * KB, scripts
    assert sum(scripts.values()) < 170 * KB
    assert all(os.path.exists(os.path.join(WEBUI, "assets", f + ".br")) for f in scripts)


@pytest.mark.parametrize("page", ["site/home.html", "index.html"])
def test_the_main_picture_comes_first(page):
    with open(os.path.join(WEBUI, page), encoding="utf-8") as f:
        html = f.read()
    picture = re.search(r'<link rel="preload" as="image"[^>]*voiceguru-mark[^>]*fetchpriority="high"', html)
    assert picture and picture.start() < html.index('rel="stylesheet"')
