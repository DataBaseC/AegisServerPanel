"""响应压缩（2.1 迭代 D）：文本压缩、大文件不压。

守住两件事：
- 前端体积大头（app.js 305KB）走 gzip，手机移动网络首屏少下 ~250KB；
- 下载类响应带 ``Content-Encoding: identity``，别让压缩中间件把 CPU 烧在
  zip/tar/二进制上（那些人手动改代码时容易把 headers 删掉）。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def test_static_js_is_gzipped(client):
    res = client.get("/static/app.js", headers={"Accept-Encoding": "gzip"})
    assert res.status_code == 200, res.text
    assert res.headers.get("content-encoding") == "gzip"
    assert len(res.content) > 0


def test_index_html_is_gzipped(client):
    res = client.get("/", headers={"Accept-Encoding": "gzip"})
    assert res.status_code == 200
    assert res.headers.get("content-encoding") == "gzip"


def test_downloads_declare_identity():
    """下载/打包响应必须显式跳过压缩（FileResponse 带 identity）。

    这条用源码契约守：没有登录态也能跑，且能抓住\"有人顺手删了 headers\"。
    """
    root = Path(__file__).resolve().parents[1]
    files = (root / "app/routes/file_routes.py").read_text("utf-8")
    assert files.count('"Content-Encoding": "identity"') >= 3, (
        "files 下载/打包的三处 FileResponse 应带 Content-Encoding: identity"
    )
    panel = (root / "app/routes/panel_routes.py").read_text("utf-8")
    assert '"Content-Encoding": "identity"' in panel, "配置导出 zip 也应跳过压缩"


def test_static_assets_are_revalidated(client):
    """升级后不能继续用旧前端：静态壳必须带 Cache-Control: no-cache。"""
    for path in ("/", "/static/app.js", "/static/style.css"):
        res = client.get(path)
        assert res.status_code == 200, path
        assert res.headers.get("cache-control") == "no-cache", f"{path} 缺少 no-cache"
