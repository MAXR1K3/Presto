"""
品牌 logo（2026-12-02）：概览展台卡片下半部分、设备详情信息列的背景里，淡淡地画一个品牌 logo 作识别。

和官网产品图一样：运行时从品牌官网下载，只存在本机数据目录（`<数据目录>\\logos\\<品牌>.svg|png`），不随程序分发；
受设置「自动下载官网产品图」控制，演示模式不下。每个品牌按顺序试几个地址，下到一个就不再下；都失败下次启动再试。
界面那边只用 logo 的形状（透明度当蒙版），统一染成正文色、很低的不透明度，所以官网 logo 的颜色无所谓。

地址都是 2026-12-02 在各官网页面里实测找到的：
  pulsar       pulsar.gg 页头 logo（Shopify CDN，透明底 PNG）
  rog          rog.asus.com 页头 logo（SVG）
  razer        razer.com 页头三头蛇（SVG，只有轮廓）
  steelseries  steelseries.com 页头 logo（Contentful SVG，白色）
  shure        shure.com.cn 页面里的 logo（widen.net，?w=800 取大图）
  wuque        wuquestudio.cn 店铺头像（无缺「W」标，512 PNG）
  rakka        rakka.dev 当天连不上，没找到地址：界面退回品牌名文字
  flydigi      flydigi.com 对程序一律 Cloudflare 人机验证（2026-12-04 实测 403），不绕：只画品牌名
"""
from __future__ import annotations

from pathlib import Path

import product_images

SOURCES: dict[str, list[str]] = {
    "pulsar": ["https://www.pulsar.gg/cdn/shop/files/Pulsar_logo_1024x.png"],
    "rog": ["https://rog.asus.com/rog/nuxtStatic/img/logo-rog.svg"],
    "razer": ["https://assets2.razerzone.com/images/phoenix/razer-ths-logo.svg"],
    "steelseries": ["https://images.ctfassets.net/w5r1fvmogo3f/7yR0TjTRvdR61jdqqjy0sj/"
                    "933a1407eb6cdc79951f72b51d2fbdc3/logo.svg"],
    "shure": ["https://shure.widen.net/content/t0w379jsk1/png/Shure%20Logo.png?w=800"],
    "wuque": ["https://up.img.heidiancdn.com/o_1f00iqkkb4an1ppg1lbov421dgc0G15011.png"],
    "rakka": [],
    "flydigi": [],
}
# 下不到 logo 时画的品牌名（也用在演示模式）
NAMES = {"pulsar": "pulsar", "rog": "ROG", "razer": "RAZER", "steelseries": "steelseries", "shure": "SHURE",
         "wuque": "WUQUE", "rakka": "RAKKA", "flydigi": "FLYDIGI"}


def folder(data_dir: Path) -> Path:
    return Path(data_dir) / "logos"


def path_of(data_dir: Path, brand: str) -> Path | None:
    """已经下好的 logo 文件；没有返回 None。"""
    for ext in (".svg", ".png"):
        p = folder(data_dir) / f"{brand}{ext}"
        if p.is_file() and p.stat().st_size > 0:
            return p
    return None


def _looks_ok(data: bytes, svg: bool) -> bool:
    if svg:
        head = data[:400].lstrip().lower()
        return b"<svg" in data[:4000].lower() and not head.startswith(b"<!doctype html")
    return data[:8] == b"\x89PNG\r\n\x1a\n"


def download(data_dir: Path, brand: str) -> Path | None:
    """下载一个品牌的 logo（已有就不下）。网络 / 格式不对返回 None，不抛异常。"""
    have = path_of(data_dir, brand)
    if have is not None:
        return have
    for url in SOURCES.get(brand, []):
        svg = url.split("?")[0].lower().endswith(".svg")
        try:
            data = product_images.http_get(url)
        except Exception:  # noqa: BLE001  网络不通、网站改版：下次启动再试
            continue
        if len(data) > 2_000_000 or not _looks_ok(data, svg):
            continue
        out = folder(data_dir) / f"{brand}{'.svg' if svg else '.png'}"
        try:
            out.parent.mkdir(parents=True, exist_ok=True)
            tmp = out.with_suffix(out.suffix + ".tmp")
            tmp.write_bytes(data)
            tmp.replace(out)
        except OSError:
            return None
        return out
    return None


def brand_of(kind: str, brand: str = "") -> str:
    """设备 → 品牌键。kind：mouse / headset / keyboard / rakka / mic；鼠标看 brand（Pulsar / ROG / Razer）。"""
    if kind == "mouse":
        return {"ROG": "rog", "Razer": "razer"}.get(brand, "pulsar")
    return {"headset": "steelseries", "keyboard": "wuque", "rakka": "rakka", "mic": "shure"}.get(kind, "")
