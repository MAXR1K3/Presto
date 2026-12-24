"""
检查新版本（2026-12-02）：查 GitHub 公开发布页的最新 Release，比 Presto 版本号新就提示。

只查、不自动下载 / 安装：提示里给「下载新版」按钮，用默认浏览器打开发布页，用户自己下安装包。
请求只有一个 GET（不带任何本机信息）；查不到（没网、GitHub 慢）就安静跳过，下次再查。

发布约定：标签写 `v1.1`（或 `1.1`），说明正文第一段当作「新版有什么」；附件里有 `*-Setup.exe` / `*.zip` 时直接给下载地址。
`REPO` 是公开发布仓库（owner/name）；为空时不检查。
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request

REPO = "MAXR1K3/Presto"  # 公开发布仓库（安装包和源码都在这里）
TIMEOUT = 15
EVERY = 24 * 3600  # 自动检查间隔（秒）


def configured() -> bool:
    return bool(REPO)


def page_url() -> str:
    return f"https://github.com/{REPO}/releases/latest" if REPO else ""


def parse_version(s: str) -> tuple[int, ...]:
    """'v1.1' / '1.1.2' / 'Presto 1.1' → (1, 1) / (1, 1, 2)；认不出 → ()。"""
    m = re.search(r"(\d+(?:\.\d+)*)", s or "")
    return tuple(int(x) for x in m.group(1).split(".")) if m else ()


def newer(remote: str, local: str) -> bool:
    r, l = parse_version(remote), parse_version(local)
    if not r or not l:
        return False
    n = max(len(r), len(l))
    return r + (0,) * (n - len(r)) > l + (0,) * (n - len(l))


def summary(body: str, limit: int = 120) -> str:
    """发布说明 → 一行摘要（第一段，去掉 Markdown 标记）。"""
    para = (body or "").replace("\r\n", "\n").strip().split("\n\n")[0]  # GitHub 返回的换行是 \r\n
    text = " · ".join(re.sub(r"^[#>*\-\s]+", "", ln).strip() for ln in para.splitlines() if ln.strip())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _get(url: str) -> bytes:  # 测试里替换
    req = urllib.request.Request(url, headers={"User-Agent": "Presto", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:  # noqa: S310  只访问固定的 api.github.com
        return r.read()


def latest() -> dict | None:
    """→ {version, tag, notes, url, download}；还没有发布 → {}；没配置 / 查不到 → None。"""
    if not REPO:
        return None
    try:
        rel = json.loads(_get(f"https://api.github.com/repos/{REPO}/releases/latest").decode("utf-8"))
    except urllib.error.HTTPError as e:
        return {} if e.code == 404 else None  # 404 = 还没有发布（查到了，只是没有新版）
    except Exception:  # noqa: BLE001  没网 / 被墙：安静跳过
        return None
    tag = rel.get("tag_name") or rel.get("name") or ""
    ver = ".".join(map(str, parse_version(tag)))
    if not ver:
        return {}
    assets = rel.get("assets") or []
    pick = (next((a for a in assets if a.get("name", "").lower().endswith("-setup.exe")), None)
            or next((a for a in assets if a.get("name", "").lower().endswith(".zip")), None))
    return {"version": ver, "tag": tag, "notes": summary(rel.get("body", "")),
            "url": rel.get("html_url") or page_url(), "download": (pick or {}).get("browser_download_url", "")}


def check(current: str) -> dict | None:
    """有比 current 新的版本 → latest() 的结果；否则 None。"""
    rel = latest()
    return rel if rel and newer(rel["version"], current) else None
