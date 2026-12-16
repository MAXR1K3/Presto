"""
从官网获取产品图（在用户电脑上运行时下载，只缓存在本机配置文件夹，不随程序分发）。

按「来源」取图：SOURCES 里每一项是一类设备的官网来源（品牌、网站、怎么从页面里找图）。
  mouse     Pulsar：官网是 Shopify，/products.json 列出全部商品（所有鼠标型号 / 限定款），按读到的型号自动配
  headset   赛睿 Arctis Nova Pro：商品页里托管在 images.ctfassets.net（Contentful）的图片
  keyboard  无缺 八宝 60 HE：无缺母公司 Meletrix 的官方商店（Shopify，商品名 Flux60 HE（Babao 60 HE））。
            无缺国内官网只有场景照、海外店 shop.wuquestudio.com 有人机验证，都不用
  rakka     Rakka 60 Atlas：rakka.dev 商品页，图片只有 AVIF（Qt 解不了，用 Windows 自带的 WIC 解码，
            需要系统里有「AV1 视频扩展」，Win11 一般自带；解不了就安静失败、保留插画）
  mic       Shure MV7+：舒尔中国官网商品页（Next.js 数据里的透明底 PNG，products.shure.com.cn）。
            国际站的图片服务器 products.shureweb.eu 对程序有人机验证，不用
  other     「其他外设」里认出的产品：CATALOG 按品牌 + 设备名关键词对应官网商品页，取页面 JSON-LD 里的商品图
            （罗技 G、雷蛇都验证过能取到）；Pulsar 的其他型号走 Pulsar 官网按型号找

加新品牌 / 型号：写一个 fetch（款式 → 候选图片列表）加进 SOURCES，或在 CATALOG 里加一行商品页。
所有网络请求只访问固定的官网地址，不改 UA、不绕过任何验证；取不到时抛异常，调用方安静失败。
"""
from __future__ import annotations

import json
import re
import sys
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Callable

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) MouseSceneSwitcher"
TIMEOUT = 15
MAX_SIDE = 800  # 处理后的图最长边：详情页大图 200×148 在 2 倍缩放下也够用，存的文件小、去背景快


def http_get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:  # noqa: S310 (仅访问固定的官网地址)
        return r.read()


def get_image(url: str) -> bytes:
    """下载图片；带尺寸参数的地址失败时，去掉参数用原图再试一次。"""
    try:
        return http_get(url)
    except OSError:
        if "?" not in url:
            raise
        return http_get(url.split("?")[0])


def _sized(url: str, width: int) -> str:
    if "cdn.shopify.com" in url or "/cdn/shop/" in url:
        return url + ("&" if "?" in url else "?") + f"width={width}"
    if "ctfassets.net" in url:
        return url.split("?")[0] + f"?w={width}"
    return url


def _abs(url: str) -> str:
    return "https:" + url if url.startswith("//") else url


def _unwrap(url: str) -> str:
    """图片缩放代理（如雷蛇 assets3.razerzone.com/…/300x300/https%3A%2F%2F…）→ 原图地址。
    雷蛇的代理主机证书链不全，Python 校验不过；它代理的原图在雷蛇自己的 medias-p1.phoenix.razer.com 上。"""
    m = re.search(r"/(https?%3A%2F%2F[^?#]+)$", url)
    return urllib.parse.unquote(m.group(1)) if m else url


# ============================================================
#  Pulsar（Shopify）
# ============================================================
PULSAR_HANDLES = {"medium": "x2-crazylight-gaming-mouse-1", "mini": "x2-crazylight-gaming-mouse"}
_X2CL = re.compile(r"\bx2 crazylight\b", re.I)
_MOUSE = re.compile(r"\bmouse\b", re.I)
_NOT_MOUSE = re.compile(r"mouse ?pad|mousepad|\bbag\b|skate|\bgrip|cable|dongle|receiver|\btest\b", re.I)
_products_cache: list[dict] | None = None


def filter_mice(products: list[dict]) -> list[dict]:
    """从 Pulsar 商品列表里挑出所有鼠标：标准款 X2 CrazyLight 排最前，其次 X2 CrazyLight 各种限定款，再其他型号。"""
    out = [p for p in products if _MOUSE.search(p.get("title", "")) and not _NOT_MOUSE.search(p.get("title", ""))
           and "pad" not in str(p.get("product_type", "")).lower() and p.get("images")]

    def order(p):
        std = p["handle"] in PULSAR_HANDLES.values()
        return (not std, p["handle"] != PULSAR_HANDLES["medium"], not _X2CL.search(p["title"]), p["title"].lower())
    return sorted(out, key=order)


def filter_x2cl(products: list[dict]) -> list[dict]:
    """只要 X2 CrazyLight（标准款 + 限定 / 联名款）。"""
    return [p for p in filter_mice(products) if _X2CL.search(p["title"])]


def product_label(p: dict) -> str:
    t = p["title"].replace("Gaming Mouse", "").strip()
    t = re.sub(r"\s+", " ", t)
    return t or p["title"]


def _words(s: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", s.lower().replace("é", "e"))


def pulsar_handle_for(model: str, products: list[dict]) -> str:
    """按鼠标读出来的型号名（如 X2H CrazyLight Medium、X2 CrazyLight Pokémon Pikachu (Mini)）找官网商品。
    系列（x2 / x2h / xlite …）必须一致；词配上得越多越好，同分时标准款优先于联名款。"""
    size = "mini" if "mini" in model.lower() else "medium"
    words = [w for w in _words(model) if w not in ("gaming", "mouse", "medium", "mini", "pulsar")]
    if not words or words == ["x2", "crazylight"]:
        return PULSAR_HANDLES[size]
    best, best_score = PULSAR_HANDLES[size], 0
    for p in products:
        t = set(_words(p["title"]))
        if words[0] not in t:
            continue
        hit = sum(w in t for w in words)
        score = hit * 10 + (5 if size in t else 0) - (3 if "[" in p["title"] else 0)
        if hit >= min(2, len(words)) and score > best_score:
            best, best_score = p["handle"], score
    return best


def resolve_pulsar(variant: str, products: list[dict] | None = None) -> str:
    """款式 → 商品 handle。variant：medium / mini / 商品 handle / "model:<型号名>"。"""
    if variant.startswith("model:"):
        return pulsar_handle_for(variant[6:], products or [])
    return PULSAR_HANDLES.get(variant or "medium", variant)


def parse_shopify(data: dict) -> list[dict]:
    """Shopify 商品 JSON → 图片列表。每种颜色 / 款式的图片排在一起；名字来自带 variant_ids 的第一张。"""
    p = data["product"] if "product" in data else data
    names = {v["id"]: v["title"] for v in p.get("variants", [])}
    out, color, n = [], "", 0
    for im in sorted(p.get("images", []), key=lambda x: x.get("position", 0)):
        vids = im.get("variant_ids") or []
        if vids and vids[0] in names:
            color, n = names[vids[0]], 0
        n += 1
        out.append({"label": f"{color} · {n}" if color else f"图片 {len(out) + 1}", "url": im["src"],
                    "primary": n == 1, "variant": color})
    return out


parse_pulsar = parse_shopify  # 旧名字


def pulsar_products() -> list[dict]:
    """Pulsar 官网所有鼠标（带图片）。结果缓存，一次运行只取一次。"""
    global _products_cache
    if _products_cache is None:
        allp: list[dict] = []
        for page in range(1, 6):
            batch = json.loads(http_get(f"https://www.pulsar.gg/products.json?limit=250&page={page}")
                               .decode("utf-8")).get("products", [])
            if not batch:
                break
            allp += batch
        _products_cache = filter_mice(allp)
    return _products_cache


def fetch_pulsar(variant: str) -> list[dict]:
    try:
        prods = pulsar_products()
    except (OSError, ValueError):
        prods = []
    handle = resolve_pulsar(variant, prods)
    prod = next((p for p in prods if p["handle"] == handle), None)
    if prod is None:
        prod = json.loads(http_get(f"https://www.pulsar.gg/products/{handle}.json").decode("utf-8"))
    return parse_shopify(prod)


# ============================================================
#  赛睿 Arctis Nova Pro（Contentful 图片）
# ============================================================
STEELSERIES_PAGE = "https://steelseries.com/gaming-headsets/arctis-nova-pro"
_CTF = "https://images.ctfassets.net/hmm5mo4qf4mf/"
# 页面结构变化时的后备（2026-11 从官网页面取得）
STEELSERIES_FALLBACK = [
    # 注意：文件名带 "__1920x1080_..." 后缀才是有效地址，去掉后缀会返回 400
    _CTF + "4EwYTpKVVXomhKP0iwxz5l/eee8a3f7c09dab1956a92d984523ee0c/"
           "arctis_nova_pro_wl_black_img_buy_1.png__1920x1080_crop-fit_optimize_subsampling-2-227.png",
]


def parse_steelseries(html: str) -> list[dict]:
    urls = re.findall(r'https://images\.ctfassets\.net/[A-Za-z0-9]+/[A-Za-z0-9]+/[a-f0-9]+/'
                      r'arctis_nova_pro_wl_[a-z0-9_]+\.png(?:__[A-Za-z0-9_\-]+\.png)?', html)
    seen, out = set(), []
    for u in urls:
        if u in seen:
            continue
        seen.add(u)
        out.append(u)
    if not out:
        out = list(STEELSERIES_FALLBACK)

    def base(u: str) -> str:
        return u.rsplit("/", 1)[-1].split("__")[0]

    # 同一张图可能同时出现带后缀和不带后缀的写法，优先保留带后缀的（有效地址）
    by_base: dict[str, str] = {}
    for u in out:
        if base(u) not in by_base or "__" in u:
            by_base[base(u)] = u
    out = list(by_base.values())

    def label(u: str) -> str:
        name = base(u)
        color = "黑色" if "_black_" in name else "白色" if "_white_" in name else ""
        plat = "Xbox 版" if "_xbox_" in name else "PS 版" if "_ps_" in name else "PC 版"
        num = "".join(re.findall(r"img_buy_([0-9_]+)\.png", name)) or ""
        return f"{color} {plat}".strip() + (f" · {num.replace('_', '-')}" if num else "")

    # PC 版（无 xbox/ps 标记）、黑色、主图优先
    def order(u: str):
        n = base(u)
        return ("_xbox_" in n or "_ps_" in n, "_white_" in n, n)
    return [{"label": label(u), "url": u, "primary": base(u) == "arctis_nova_pro_wl_black_img_buy_1.png"}
            for u in sorted(out, key=order)]


def fetch_steelseries(variant: str) -> list[dict]:
    try:
        return parse_steelseries(http_get(STEELSERIES_PAGE).decode("utf-8", "replace"))
    except OSError:
        return parse_steelseries("")  # 页面打不开时用后备图片地址


# ============================================================
#  无缺 八宝 60 HE（Meletrix 官方商店，Shopify）
# ============================================================
BABAO_PRODUCT = "https://meletrix.com/products/flux60-he-babao-60-he-module.json"
# 2026-11 取得：「不带轴」款的白底图（能去背景）；其余几张是场景照
BABAO_FALLBACK = "https://cdn.shopify.com/s/files/1/0607/2474/0287/files/WechatIMG4297.png"


def parse_babao(data: dict) -> list[dict]:
    items = parse_shopify(data)
    for i, it in enumerate(items):
        v = it.pop("variant", "").lower()
        it["label"] = "白底 · 不带轴" if v.startswith("without") else f"八宝 60 HE · {i + 1}"
        it["primary"] = v.startswith("without")
    if items and not any(it["primary"] for it in items):
        items[-1]["primary"] = True
    return items


def fetch_babao(variant: str) -> list[dict]:
    try:
        return parse_babao(json.loads(http_get(BABAO_PRODUCT).decode("utf-8")))
    except (OSError, ValueError, KeyError):
        return [{"label": "白底 · 不带轴", "url": BABAO_FALLBACK, "primary": True}]


# ============================================================
#  Rakka 60 Atlas（rakka.dev，AVIF）
# ============================================================
RAKKA_PAGE = "https://rakka.dev/atlas-60?lang=zh-Hans"
RAKKA_FALLBACK = "https://static.rakka.dev/product/rakka-60-atlas-mod/layout.avif"
RAKKA_NAMES = {"layout": "键帽布局", "key-visual": "主视觉", "knolling": "零件平铺", "package-contents": "包装内容",
               "daughterboard": "子板", "mobius_switch": "磁轴"}


def parse_rakka(html: str) -> list[dict]:
    urls = re.findall(r"https://static\.rakka\.dev/product/rakka-60-atlas[a-z0-9-]*/[A-Za-z0-9_/.@-]+?"
                      r"\.(?:avif|png|jpe?g|webp)", html)
    seen: list[str] = []
    for u in urls:
        name = u.rsplit("/", 1)[-1]
        if "@2x" in name or name.startswith("arrow-key") or u in seen:  # 2 倍图 / 视频封面不要
            continue
        seen.append(u)
    if not seen:
        seen = [RAKKA_FALLBACK]
    out, shots = [], 0
    for u in seen:
        stem = u.rsplit("/", 1)[-1].rsplit(".", 1)[0]
        if stem in RAKKA_NAMES:
            label = RAKKA_NAMES[stem]
        else:
            shots += 1
            label = f"实拍 {shots}"
        out.append({"label": label, "url": u, "primary": stem == "layout"})
    out.sort(key=lambda it: not it["primary"])
    if not any(it["primary"] for it in out):
        out[0]["primary"] = True
    return out


def fetch_rakka(variant: str) -> list[dict]:
    try:
        return parse_rakka(http_get(RAKKA_PAGE).decode("utf-8", "replace"))
    except OSError:
        return parse_rakka("")


# ============================================================
#  Shure MV7+（舒尔中国官网，Next.js 页面数据）
# ============================================================
SHURE_PAGE = "https://www.shure.com.cn/zh-CN/products/microphones/mv7"
SHURE_FALLBACK = ("https://products.shure.com.cn/shure_product_db/product_main_images/files/a55/4b7/22-/"
                  "large_transparent/fe71d068e73acc951e1c9a0458a7093c.png")
SHURE_COLORS = {"black": "黑色", "white": "白色"}


def parse_shure(html: str) -> list[dict]:
    """商品页 __NEXT_DATA__ → 各颜色（不含套装）的透明底图片。黑色主图排第一、作为默认。"""
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    out: list[dict] = []
    if m:
        try:
            pd = json.loads(m.group(1))["props"]["pageProps"]["productData"]
        except (ValueError, KeyError, TypeError):
            pd = {}
        variants = [v for v in pd.get("included", []) if "variant" in str(v.get("type", ""))]
        variants.sort(key=lambda v: (v.get("attributes", {}).get("color") != "black",
                                     str(v.get("attributes", {}).get("sku", ""))))
        seen: set[str] = set()
        for v in variants:
            at = v.get("attributes", {})
            if "BNDL" in str(at.get("sku", "")).upper():  # 套装（带支架 / 耳机）不要
                continue
            color = SHURE_COLORS.get(at.get("color"), at.get("color") or "")
            n = 0
            for im in [at.get("main_image")] + list(at.get("images") or []):
                st = (im or {}).get("styles") or {}
                url = (st.get("large_transparent") or st.get("large") or {}).get("url")
                if not url:
                    continue
                key = url.rsplit("/", 1)[-1]  # 同一张图主图和图集里各有一份（目录不同、文件名相同）
                if key in seen:
                    continue
                seen.add(key)
                n += 1
                thumb = (st.get("thumb_transparent") or st.get("medium_transparent") or {}).get("url") or url
                out.append({"label": f"{color} · {n}".strip(" ·"), "url": url, "thumb": thumb, "full": url,
                            "primary": not out})
    if not out:
        out = [{"label": "黑色 · 1", "url": SHURE_FALLBACK, "primary": True}]
    return out


def fetch_shure(variant: str) -> list[dict]:
    try:
        return parse_shure(http_get(SHURE_PAGE).decode("utf-8", "replace"))
    except OSError:
        return parse_shure("")


# ============================================================
#  华硕 ROG 鼠标（rog.asus.com 商品「画廊」页：透明底 PNG，dlcdnwebimgs.asus.com/gain/<ID>）
# ============================================================
ROG_GAIN = "https://dlcdnwebimgs.asus.com/gain/"
# 型号关键词（小写）→ (画廊页, 默认那张的 ID)。2026-12-02 实测：程序能直接读到，画廊顺序 = 黑白合照 2 张、黑色 9 张、白色 9 张；
# 默认用黑色正面俯视图（和 Pulsar 默认图的角度一致）
ROG_MODELS = {
    "ace mini": ("https://rog.asus.com/mice-mouse-pads/mice/ambidextrous/rog-harpe-ace-mini/gallery/",
                 "5616B063-CF36-4AE1-9F10-F37DC82591CB"),
}
ROG_ALIASES = {"龙鳞 ace mini": "ace mini", "harpe ace mini": "ace mini"}


def rog_model_key(name: str) -> str:
    low = (name or "").lower().removeprefix("model:").strip()
    for alias, key in ROG_ALIASES.items():
        if alias in low:
            return key
    return next((k for k in ROG_MODELS if k in low), "ace mini")


def parse_rog_gallery(html: str, default_id: str) -> list[dict]:
    ids: list[str] = []
    for m in re.finditer(r"dlcdnwebimgs\.asus\.com(?:\.cn)?/gain/([0-9A-Fa-f-]{36})", html):
        i = m.group(1).upper()
        if i not in ids:
            ids.append(i)
    # 2026-12-02 的画廊是 20 张：黑白合照 2 + 黑色 9 + 白色 9；张数对得上才按颜色起名，否则只编号
    colors = ["黑白"] * 2 + ["黑色"] * 9 + ["白色"] * 9 if len(ids) == 20 else []
    count: dict[str, int] = {}
    out = []
    for n, i in enumerate(ids, 1):
        c = colors[n - 1] if colors else ""
        count[c] = count.get(c, 0) + 1
        out.append({"label": f"{c} · {count[c]}" if c else f"图片 {n}", "url": ROG_GAIN + i, "thumb": f"{ROG_GAIN}{i}/w240/h176",
                    "full": f"{ROG_GAIN}{i}/w900/h660", "primary": i == default_id.upper()})
    if out and not any(o["primary"] for o in out):
        out[0]["primary"] = True
    return out


def fetch_rog(variant: str) -> list[dict]:
    page, default_id = ROG_MODELS[rog_model_key(variant)]
    try:
        html = http_get(page).decode("utf-8", "replace")  # 只认原样的地址：还原转义的斜杠会多配上页面里别的商品图（39 张）
        items = parse_rog_gallery(html, default_id)
    except OSError:
        items = []
    if not items:  # 页面改版 / 取不到：至少给默认那张
        items = [{"label": "黑色", "url": ROG_GAIN + default_id, "thumb": f"{ROG_GAIN}{default_id}/w240/h176",
                  "full": f"{ROG_GAIN}{default_id}/w900/h660", "primary": True}]
    return items


# ============================================================
#  通用：官网商品页里的 JSON-LD 商品图片（罗技 G、雷蛇等）
# ============================================================
COLOR_WORDS = {"black": "黑色", "white": "白色", "pink": "粉色", "magenta": "粉色", "blue": "蓝色",
               "red": "红色", "green": "绿色", "lilac": "紫色", "purple": "紫色", "gray": "灰色", "grey": "灰色"}


def parse_page_images(html: str) -> list[dict]:
    imgs: list[str] = []
    for m in re.finditer(r"<script[^>]+application/ld\+json[^>]*>(.*?)</script>", html, re.S):
        try:
            d = json.loads(m.group(1))
        except ValueError:
            continue
        items = d if isinstance(d, list) else d.get("@graph", [d]) if isinstance(d, dict) else []
        for it in items:
            if not isinstance(it, dict) or it.get("@type") not in ("Product", "ProductGroup"):
                continue
            got = it.get("image")
            for g in got if isinstance(got, list) else [got]:
                u = g if isinstance(g, str) else (g or {}).get("url") if isinstance(g, dict) else None
                if u and _unwrap(_abs(u)) not in imgs:
                    imgs.append(_unwrap(_abs(u)))
    if not imgs:
        m = re.search(r'<meta[^>]+property=["\']og:image["\'][^>]*content=["\']([^"\']+)', html)
        if m:
            imgs.append(_abs(m.group(1)))
    out = []
    for i, u in enumerate(imgs):
        name = urllib.parse.unquote(u).rsplit("/", 1)[-1].lower()
        color = next((c for w, c in COLOR_WORDS.items() if re.search(rf"(?<![a-z]){w}(?![a-z])", name)), "")
        out.append({"label": color or f"图片 {i + 1}", "url": u, "primary": i == 0})
    return out


def fetch_page(page: str) -> list[dict]:
    items = parse_page_images(http_get(page).decode("utf-8", "replace"))
    if not items:
        raise ValueError("官网页面里没有找到产品图")
    return items


# 正式支持的雷蛇鼠标（razer_hid.NATIVE_MODELS）→ 雷蛇官网商品页（2026-12-02 实测页面 JSON-LD 有一张黑色产品图）
RAZER_PAGES = {"basilisk mobile": "https://www.razer.com/gaming-mice/razer-basilisk-mobile"}


def fetch_razer(variant: str) -> list[dict]:
    name = variant.removeprefix("model:").lower()
    page = next((u for k, u in RAZER_PAGES.items() if k in name), None)
    if page is None:
        raise ValueError(f"雷蛇官网没有登记这个型号：{variant}")
    return fetch_page(page)


@dataclass(frozen=True)
class Product:
    """「其他外设」里认出的产品 → 官网商品页。"""
    brand: str                 # 品牌英文名（小写），和 drivers.brand_of 的结果比对：logitech / razer / pulsar
    keywords: tuple[str, ...]  # 设备名（小写）里都要出现的词
    name: str                  # 显示名
    page: str                  # 官网商品页；"pulsar" 表示在 Pulsar 官网按型号找


# 2026-11 实测：这些页面程序能直接读到，页面里的 JSON-LD 带产品图
CATALOG: tuple[Product, ...] = (
    Product("logitech", ("superlight 2",), "PRO X SUPERLIGHT 2",
            "https://www.logitechg.com/en-us/products/gaming-mice/pro-x2-superlight-wireless-mouse.html"),
    Product("razer", ("viper v3 pro",), "Viper V3 Pro", "https://www.razer.com/gaming-mice/razer-viper-v3-pro"),
    Product("razer", ("basilisk mobile",), "Basilisk Mobile", RAZER_PAGES["basilisk mobile"]),
    Product("razer", ("deathadder v3 pro",), "DeathAdder V3 Pro",
            "https://www.razer.com/gaming-mice/razer-deathadder-v3-pro"),
    Product("pulsar", (), "Pulsar 鼠标", "pulsar"),
)


def catalog_match(brand: str, names: list[str]) -> Product | None:
    b = (brand or "").lower()
    for p in CATALOG:
        if p.brand not in b:
            continue
        for n in names:
            low = (n or "").lower()
            if low and all(k in low for k in p.keywords):
                return p
    return None


def other_variant(p: Product, names: list[str]) -> str:
    """CATALOG 项 → candidates("other", …) 的款式参数。"""
    if p.page == "pulsar":
        return "pulsar:" + next((n for n in names if n), "")
    return p.page


def fetch_other(variant: str) -> list[dict]:
    if variant.startswith("pulsar:"):
        return fetch_pulsar("model:" + variant[7:])
    return fetch_page(variant)


# ============================================================
#  来源注册表
# ============================================================
@dataclass(frozen=True)
class Source:
    brand: str                              # 品牌（界面显示）
    site: str                               # 图片从哪个网站下载（界面显示）
    fetch: Callable[[str], list[dict]]      # 款式 → 候选图片 [{label, url, primary[, thumb, full]}]（联网）


SOURCES: dict[str, Source] = {
    "mouse": Source("Pulsar", "pulsar.gg", fetch_pulsar),
    "rog": Source("华硕 ROG", "rog.asus.com", fetch_rog),
    "razer": Source("雷蛇", "razer.com", fetch_razer),
    "headset": Source("赛睿", "steelseries.com", fetch_steelseries),
    "keyboard": Source("无缺", "meletrix.com", fetch_babao),
    "rakka": Source("Rakka", "rakka.dev", fetch_rakka),
    "mic": Source("舒尔", "shure.com.cn", fetch_shure),
    "other": Source("", "", fetch_other),
}


def site_of(kind: str, variant: str = "") -> str:
    """界面上显示的「图片来自哪个网站」。"""
    if kind == "other":
        if variant.startswith("pulsar:"):
            return "pulsar.gg"
        host = urllib.parse.urlsplit(variant).hostname or ""
        return host.removeprefix("www.")
    src = SOURCES.get(kind)
    return src.site if src else ""


def candidates(kind: str, variant: str = "") -> list[dict]:
    """kind：mouse / headset / keyboard / rakka / mic / other。
    variant：mouse 时是 medium / mini / 商品 handle / "model:<型号名>"；other 时是官网商品页（见 other_variant）。"""
    src = SOURCES[kind]
    items = src.fetch(variant if kind != "mouse" else (variant or "medium"))
    if not items:
        raise ValueError("官网没有找到产品图")
    for it in items:
        it.setdefault("thumb", _sized(it["url"], 240))
        it.setdefault("full", _sized(it["url"], 900))
    return items


def auto_pick(items: list[dict]) -> dict:
    return next((i for i in items if i.get("primary")), items[0])


# ============================================================
#  解码：Qt 能解的直接解；AVIF 等 Qt 解不了的交给 Windows 自带的 WIC
# ============================================================
def decode(data: bytes):
    """图片字节 → QImage（ARGB32）。解不了抛 ValueError。"""
    from PySide6.QtGui import QImage
    img = QImage.fromData(data)
    if img.isNull() and sys.platform == "win32":
        try:
            img = wic_decode(data)
        except OSError:
            img = QImage()
    if img.isNull():
        raise ValueError("无法解码图片")
    return img.convertToFormat(QImage.Format_ARGB32)


def wic_decode(data: bytes):
    """用 Windows Imaging Component 解码（AVIF 需要系统装了 AV1 视频扩展）。只读内存里的数据，不写文件。"""
    import ctypes
    import uuid
    from ctypes import POINTER, byref, c_long, c_uint, c_void_p

    from PySide6.QtGui import QImage

    class GUID(ctypes.Structure):
        _fields_ = [("d1", ctypes.c_uint32), ("d2", ctypes.c_uint16), ("d3", ctypes.c_uint16),
                    ("d4", ctypes.c_ubyte * 8)]

    def guid(s: str) -> GUID:
        u = uuid.UUID(s)
        g = GUID(u.fields[0], u.fields[1], u.fields[2])
        g.d4[:] = list(u.bytes[8:])
        return g

    def call(obj, index, *args, argtypes=()):
        vtbl = ctypes.cast(obj, POINTER(POINTER(c_void_p))).contents
        return ctypes.WINFUNCTYPE(c_long, c_void_p, *argtypes)(vtbl[index])(obj, *args)

    def check(hr, what):
        if hr < 0:
            raise OSError(f"{what} 失败（{hr & 0xFFFFFFFF:#010x}）")

    ole32 = ctypes.WinDLL("ole32")
    shlwapi = ctypes.WinDLL("shlwapi")
    codecs = ctypes.WinDLL("windowscodecs")
    ole32.CoInitializeEx.argtypes = [c_void_p, ctypes.c_ulong]
    ole32.CoInitializeEx.restype = c_long
    ole32.CoCreateInstance.argtypes = [c_void_p, c_void_p, ctypes.c_ulong, c_void_p, POINTER(c_void_p)]
    ole32.CoCreateInstance.restype = c_long
    shlwapi.SHCreateMemStream.argtypes = [ctypes.c_char_p, c_uint]
    shlwapi.SHCreateMemStream.restype = c_void_p
    codecs.WICConvertBitmapSource.argtypes = [c_void_p, c_void_p, POINTER(c_void_p)]
    codecs.WICConvertBitmapSource.restype = c_long

    hr_init = ole32.CoInitializeEx(None, 0)  # 后台线程：多线程套间；界面线程已经初始化过会返回「模式不同」，照样能用
    objs: list[c_void_p] = []
    try:
        fac = c_void_p()
        check(ole32.CoCreateInstance(byref(guid("cacaf262-9370-4615-a13b-9f5539da4c0a")), None, 1,
                                     byref(guid("ec5ec8a9-c395-4314-9c77-54d7a935ff70")), byref(fac)),
              "创建 WIC")
        objs.append(fac)
        stream = c_void_p(shlwapi.SHCreateMemStream(data, len(data)))
        if not stream:
            raise OSError("创建内存流失败")
        objs.append(stream)
        dec = c_void_p()
        check(call(fac, 4, stream, None, 0, byref(dec),  # CreateDecoderFromStream
                   argtypes=(c_void_p, c_void_p, c_uint, POINTER(c_void_p))), "识别图片格式")
        objs.append(dec)
        frame = c_void_p()
        check(call(dec, 13, 0, byref(frame), argtypes=(c_uint, POINTER(c_void_p))), "读取图片")  # GetFrame
        objs.append(frame)
        conv = c_void_p()
        check(codecs.WICConvertBitmapSource(byref(guid("6fddc324-4e03-4bfe-b185-3d77768dc90f")),  # 32bppBGRA
                                            frame, byref(conv)), "转换像素格式")
        objs.append(conv)
        w, h = c_uint(), c_uint()
        check(call(conv, 3, byref(w), byref(h), argtypes=(POINTER(c_uint), POINTER(c_uint))), "读取尺寸")
        if not (0 < w.value <= 16384 and 0 < h.value <= 16384):
            raise OSError("图片尺寸不对")
        stride = w.value * 4
        buf = ctypes.create_string_buffer(stride * h.value)
        check(call(conv, 7, None, stride, len(buf), buf, argtypes=(c_void_p, c_uint, c_uint, c_void_p)),
              "读取像素")  # CopyPixels
        return QImage(buf.raw, w.value, h.value, stride, QImage.Format_ARGB32).copy()
    finally:
        for o in reversed(objs):
            call(o, 2)  # Release
        if hr_init in (0, 1):
            ole32.CoUninitialize()


# ============================================================
#  图片处理：去背景 + 裁掉多余边距和角落里的文字标签
# ============================================================
def prepare_image(data: bytes):
    """返回处理好的 QImage（透明背景、只保留主体）。"""
    from PySide6.QtCore import QRect, Qt
    from PySide6.QtGui import QColor

    img = decode(data)
    if max(img.width(), img.height()) > MAX_SIDE:
        img = img.scaled(MAX_SIDE, MAX_SIDE, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    w, h = img.width(), img.height()

    # 1) 背景不透明时（白底 / 黑底 / 纯色底）：从四边泛洪，把与背景色相近的像素变透明
    corner = QColor.fromRgba(img.pixel(1, 1))
    if corner.alpha() > 200:
        img = _flood_clear(img, corner)

    # 2) 只保留最大的一块主体：按列投影找最长的连续非空区间（去掉角落的 "Medium" 等文字），再按行
    def longest_run(flags):
        best, cur, start, bs = 0, 0, 0, 0
        for i, f in enumerate(flags + [False]):
            if f:
                if cur == 0:
                    start = i
                cur += 1
            else:
                if cur > best:
                    best, bs = cur, start
                cur = 0
        return bs, bs + best

    small = img.scaled(min(w, 300), min(h, 300))  # 投影在缩小图上算，快
    sw, sh = small.width(), small.height()
    cols = [any(QColor.fromRgba(small.pixel(x, y)).alpha() > 24 for y in range(sh)) for x in range(sw)]
    x0, x1 = longest_run(cols)
    rows = [any(QColor.fromRgba(small.pixel(x, y)).alpha() > 24 for x in range(x0, x1)) for y in range(sh)]
    y0, y1 = longest_run(rows)
    if x1 <= x0 or y1 <= y0:
        return img
    fx, fy = w / sw, h / sh
    pad = int(max(w, h) * 0.02)
    rect = QRect(max(0, int(x0 * fx) - pad), max(0, int(y0 * fy) - pad),
                 min(w, int((x1 - x0) * fx) + 2 * pad), min(h, int((y1 - y0) * fy) + 2 * pad))
    return img.copy(rect)


def _flood_clear(img, bg, tol: int = 28):
    """从四条边泛洪，把和背景色相近的像素清成透明。直接操作像素字节（逐像素调 QColor 太慢）。返回新的 QImage。"""
    from PySide6.QtGui import QImage
    w, h = img.width(), img.height()
    bpl = img.bytesPerLine()
    buf = bytearray(bytes(img.constBits())[: bpl * h])
    br, bgc, bb = bg.red(), bg.green(), bg.blue()
    seen = bytearray(w * h)
    stack = [(x, 0) for x in range(w)] + [(x, h - 1) for x in range(w)] + \
            [(0, y) for y in range(h)] + [(w - 1, y) for y in range(h)]
    pop, push = stack.pop, stack.append
    while stack:
        x, y = pop()
        i = y * w + x
        if seen[i]:
            continue
        seen[i] = 1
        o = y * bpl + x * 4  # ARGB32 小端：B G R A
        if buf[o + 3] == 0:
            pass  # 已经透明：继续往里走
        elif abs(buf[o + 2] - br) > tol or abs(buf[o + 1] - bgc) > tol or abs(buf[o] - bb) > tol:
            continue
        buf[o:o + 4] = b"\0\0\0\0"
        if x > 0:
            push((x - 1, y))
        if x < w - 1:
            push((x + 1, y))
        if y > 0:
            push((x, y - 1))
        if y < h - 1:
            push((x, y + 1))
    return QImage(bytes(buf), w, h, bpl, QImage.Format_ARGB32).copy()
