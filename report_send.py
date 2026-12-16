"""
参与适配 → 把报告发给开发者（2026-12-02）：Presto 直接把报告文件发给开发者。

走哪条路，按顺序试（配置了才试）：
  0. 自己的中转服务 `RELAY_URL`（2026-12-16，代码在 tools/report_relay/）：密钥只放在中转服务里，不随程序分发。
  1. 企业微信群机器人（国内直连、不用代理）：先 upload_media 传文件拿 media_id，再发一条「文件」消息；
     说明文字另发一条 text。`WECOM_KEY` 是群机器人 Webhook 地址里的 key。
  2. Telegram 机器人（后备）：sendDocument。

用户这边只点一下「发送给开发者」（确认框里能看到发什么、发到哪），不用注册账号、不用找联系方式。
走 Telegram Bot API `sendDocument`：报告 .txt 当附件，说明里带编号、设备、Presto 版本、用户自愿填的联系方式。
联系方式只放进这条消息，不写进报告文件。

网络：urllib 自动用 Windows 系统代理（Clash 等「系统代理」模式）；连不上就报「连不上 Telegram」，
界面上提示开代理或改用导出文件手动发。

配置：`BOT_TOKEN` / `CHAT_ID`（开发者在 @BotFather 建机器人，给机器人发一句话后用 getUpdates 取 chat id）。
没配置时 `configured()` 为假，界面不显示发送按钮。测试 / 临时可用环境变量 PRESTO_TG_TOKEN / PRESTO_TG_CHAT 覆盖。
"""
from __future__ import annotations

import json
import os
import secrets
import urllib.error
import urllib.request

# 密钥不写进代码（2026-12-16 清掉：程序是公开分发的，写在这里等于公开）。tests/test_report_send_update.py 会检查这几项是空的。
# 正式版只填 RELAY_URL；自己电脑上要直连机器人时用环境变量 PRESTO_WECOM_KEY / PRESTO_TG_TOKEN / PRESTO_TG_CHAT
RELAY_URL = ""  # 中转服务地址（https://…）；空 = 没部署：发送页不显示「发送给开发者」，用「在 GitHub 提交」/「导出文件」
WECOM_KEY = ""  # 企业微信群机器人 Webhook 的 key
BOT_TOKEN = ""  # Telegram 机器人令牌（@BotFather）
CHAT_ID = ""    # 报告发到哪个对话
BOT_NAME = "Prestooobot"  # 机器人用户名（不带 @），发送失败时给用户一个手动发的地址 t.me/<名字>
TIMEOUT = 30
CAPTION_MAX = 1000  # Telegram 附件说明最长 1024


class SendError(Exception):
    """发送失败；str() 是给用户看的短句。"""


def _token() -> str:
    return os.environ.get("PRESTO_TG_TOKEN") or BOT_TOKEN


def _chat() -> str:
    return os.environ.get("PRESTO_TG_CHAT") or CHAT_ID


def _wecom() -> str:
    return os.environ.get("PRESTO_WECOM_KEY", WECOM_KEY)


def _relay() -> str:
    return os.environ.get("PRESTO_RELAY_URL", RELAY_URL)


def configured() -> bool:
    return bool(_relay() or _wecom() or (_token() and _chat()))


def manual_url() -> str:
    """发送失败时让用户手动发的地址（没配机器人名字就是空）。"""
    return f"https://t.me/{BOT_NAME}" if BOT_NAME else ""


def new_ticket(vid: int, pid: int) -> str:
    """报告编号：P-厂商号-产品号-4 位随机，用户和开发者都按它对上同一份报告。"""
    return f"P-{vid:04X}-{pid:04X}-{secrets.token_hex(2).upper()}"


def caption(ticket: str, device: str, version: str, contact: str = "", extra: str = "") -> str:
    lines = [f"参与适配报告 {ticket}", device, f"Presto {version}"]
    if extra:
        lines.append(extra)
    if contact.strip():
        lines.append(f"联系方式：{contact.strip()}")
    return "\n".join(lines)[:CAPTION_MAX]


def _multipart(fields: dict[str, str], file_field: str, filename: str, data: bytes,
               ctype: str = "text/plain; charset=utf-8") -> tuple[bytes, str]:
    boundary = "----presto" + secrets.token_hex(12)
    out = bytearray()
    for k, v in fields.items():
        out += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n").encode("utf-8")
    out += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{file_field}\"; filename=\"{filename}\"\r\n"
            f"Content-Type: {ctype}\r\n\r\n").encode("utf-8")
    out += data + f"\r\n--{boundary}--\r\n".encode("ascii")
    return bytes(out), f"multipart/form-data; boundary={boundary}"


def _open(req: urllib.request.Request):  # 测试里替换
    return urllib.request.urlopen(req, timeout=TIMEOUT)  # noqa: S310  只访问固定的 api.telegram.org


def _post_json(url: str, body: bytes, ctype: str) -> dict:
    req = urllib.request.Request(url, data=body, headers={"Content-Type": ctype, "User-Agent": "Presto"}, method="POST")
    with _open(req) as r:
        return json.loads(r.read().decode("utf-8") or "{}")


def _safe_name(filename: str) -> str:
    return "".join(c if c.isascii() and (c.isalnum() or c in "-_.") else "_" for c in filename) or "report.txt"


def send_wecom(text: str, filename: str, cap: str) -> None:
    """企业微信群机器人：传文件 → 发说明 → 发文件消息。失败抛 SendError。"""
    key = _wecom()
    base = "https://qyapi.weixin.qq.com/cgi-bin/webhook"
    try:
        body, ctype = _multipart({}, "media", _safe_name(filename), text.encode("utf-8"), "application/octet-stream")
        up = _post_json(f"{base}/upload_media?key={key}&type=file", body, ctype)
        if up.get("errcode") or not up.get("media_id"):
            raise SendError(f"企业微信拒收 · {up.get('errmsg', '')}".rstrip(" ·"))
        for msg in ({"msgtype": "text", "text": {"content": cap}},
                    {"msgtype": "file", "file": {"media_id": up["media_id"]}}):
            r = _post_json(f"{base}/send?key={key}", json.dumps(msg, ensure_ascii=False).encode("utf-8"),
                           "application/json")
            if r.get("errcode"):
                raise SendError(f"企业微信拒收 · {r.get('errmsg', '')}".rstrip(" ·"))
    except SendError:
        raise
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        raise SendError("连不上企业微信") from None


def send_relay(text: str, filename: str, cap: str) -> None:
    """交给自己的中转服务转发。失败抛 SendError（短句）。"""
    body = json.dumps({"caption": cap, "filename": _safe_name(filename), "text": text}, ensure_ascii=False).encode("utf-8")
    try:
        res = _post_json(_relay(), body, "application/json; charset=utf-8")
    except urllib.error.HTTPError as e:
        raise SendError("发得太频繁 · 稍后再试" if e.code == 429 else f"中转服务拒收（{e.code}）") from None
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        raise SendError("连不上中转服务") from None
    if not (isinstance(res, dict) and res.get("ok")):
        raise SendError("中转服务发送失败")


def send(text: str, filename: str, cap: str) -> str:
    """发一份报告：中转服务 → 企业微信 → Telegram，配置了的才试。返回走的哪条路；都不行抛 SendError（第一条路的原因）。"""
    routes = [(name, fn) for name, fn, on in (("中转服务", send_relay, _relay()), ("企业微信", send_wecom, _wecom()),
                                              ("Telegram", send_telegram, _token() and _chat())) if on]
    if not routes:
        raise SendError("没有配置发送地址")
    first = None
    for name, fn in routes:
        try:
            fn(text, filename, cap)
            return name
        except SendError as e:
            first = first or e
    raise SendError(str(first)) from None


def send_telegram(text: str, filename: str, cap: str) -> None:
    """Telegram 机器人 sendDocument。失败抛 SendError（短句）。"""
    # 文件名里的中文 Telegram 能收，但有的代理会搞坏 multipart 头里的非 ASCII：文件名只留 ASCII
    safe = _safe_name(filename)
    body, ctype = _multipart({"chat_id": _chat(), "caption": cap}, "document", safe, text.encode("utf-8"))
    req = urllib.request.Request(f"https://api.telegram.org/bot{_token()}/sendDocument", data=body,
                                 headers={"Content-Type": ctype, "User-Agent": "Presto"}, method="POST")
    try:
        with _open(req) as r:
            res = json.loads(r.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        try:
            res = json.loads(e.read().decode("utf-8") or "{}")
        except Exception:  # noqa: BLE001
            res = {}
        if e.code == 429:
            raise SendError("发得太频繁 · 稍后再试") from None
        raise SendError(f"服务器拒收（{e.code}）· {res.get('description', '')}".rstrip(" ·")) from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise SendError("连不上 Telegram") from None
    if not res.get("ok"):
        raise SendError(f"发送失败 · {res.get('description', '未知原因')}")
