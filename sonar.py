"""
SteelSeries GG · Sonar 音频配置：列出 / 读取当前 / 切换。

Sonar 的本地 HTTP 接口没有官方文档，以下来自社区逆向（DataNext27/SteelSeries-NET-API、
wex/sonar-rev、Mark7888/steelseries-sonar-js），GG 更新后可能变化：
  1. %ProgramData%\\SteelSeries\\GG\\coreProps.json 里的 ggEncryptedAddress（127.0.0.1:端口，HTTPS 自签名证书）
  2. GET https://<地址>/subApps → subApps.sonar.metadata.webServerAddress（http://localhost:端口，每次 GG 重启都会变）
  3. GET  /configs/selected        每个通道当前选中的配置（数据量小）
     GET  /configs                 所有配置（含 EQ 数据，超过 1MB，不要频繁请求）
     PUT  /configs/{id}/select     切换配置
     GET  /classicRedirections     经典模式下每个通道（game / chat / media / aux / mic）接的真实设备 id（只读）
     GET  /audioDevices            所有音频设备的 id → 名字（只读）
"""
from __future__ import annotations

import json
import os
import ssl
import threading
import urllib.parse
import urllib.request
from pathlib import Path

TIMEOUT = 5
CHANNEL_NAMES = {"game": "游戏", "chatRender": "聊天", "chat": "聊天", "media": "媒体", "aux": "辅助",
                 "chatCapture": "麦克风", "mic": "麦克风"}
CHANNEL_ORDER = ["game", "chatRender", "chat", "media", "aux", "chatCapture", "mic"]

_lock = threading.Lock()
_base: str | None = None
_configs_cache: list[dict] | None = None


class SonarError(Exception):
    pass


class SonarUnavailable(SonarError):
    """GG 没运行 / Sonar 没开启：跳过，不算失败。"""


def channel_name(vad: str) -> str:
    return CHANNEL_NAMES.get(vad, vad)


def _core_props_paths() -> list[Path]:
    if os.environ.get("MSW_SONAR_COREPROPS"):  # 测试用
        return [Path(os.environ["MSW_SONAR_COREPROPS"])]
    pd = Path(os.environ.get("ProgramData", r"C:\ProgramData"))
    return [pd / "SteelSeries" / "GG" / "coreProps.json",
            pd / "SteelSeries" / "SteelSeries Engine 3" / "coreProps.json"]


def _opener():
    # 只访问本机：不走系统代理；GG 的证书是自签名的，只对 127.0.0.1 / localhost 放宽校验
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=ctx))


def _request(url: str, method: str = "GET"):
    host = urllib.parse.urlsplit(url).hostname
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise SonarError(f"拒绝访问非本机地址 {host}")
    req = urllib.request.Request(url, method=method, data=b"" if method == "PUT" else None)
    with _opener().open(req, timeout=TIMEOUT) as r:
        body = r.read()
    return json.loads(body.decode("utf-8")) if body else None


def discover(force: bool = False) -> str:
    global _base
    with _lock:
        if _base and not force:
            return _base
        props = next((p for p in _core_props_paths() if p.exists()), None)
        if props is None:
            raise SonarUnavailable("未检测到 SteelSeries GG")
        try:
            addr = json.loads(props.read_text(encoding="utf-8-sig"))["ggEncryptedAddress"]
            sub = _request(f"https://{addr}/subApps")
        except (OSError, ValueError, KeyError) as e:
            raise SonarUnavailable(f"SteelSeries GG 没有运行（{e}）") from e
        sonar = (sub or {}).get("subApps", {}).get("sonar") or {}
        if not sonar.get("isEnabled"):
            raise SonarUnavailable("Sonar 没有在 GG 里启用")
        if not sonar.get("isRunning") or not sonar.get("isReady", True):
            raise SonarUnavailable("Sonar 正在启动或未运行")
        web = (sonar.get("metadata") or {}).get("webServerAddress")
        if not web or web == "null":
            raise SonarUnavailable("Sonar 正在启动")
        _base = web.rstrip("/")
        return _base


def _call(path: str, method: str = "GET"):
    """调用 Sonar；连不上时重新查一次地址（GG 重启后端口会变）。"""
    for attempt in (0, 1):
        base = discover(force=attempt == 1)
        try:
            return _request(f"{base}/{path.lstrip('/')}", method)
        except OSError as e:
            if attempt == 1:
                raise SonarUnavailable(f"连不上 Sonar（{e}）") from e


def _brief(c: dict) -> dict:
    return {"id": c.get("id"), "name": c.get("name") or "（未命名）",
            "vad": c.get("virtualAudioDevice"), "preset": bool(c.get("isPreset")),
            "selected": bool(c.get("isSelected"))}


def list_configs(force: bool = False) -> list[dict]:
    """所有配置的摘要（不含 EQ 数据）。结果缓存：原始数据很大，只在需要时重新获取。"""
    global _configs_cache
    if _configs_cache is None or force:
        data = _call("configs") or []
        _configs_cache = [_brief(c) for c in data if c.get("id")]
    return _configs_cache


def selected() -> dict[str, dict]:
    """{通道: {id, name}}"""
    data = _call("configs/selected") or []
    return {c.get("virtualAudioDevice"): {"id": c.get("id"), "name": c.get("name") or ""}
            for c in data if c.get("virtualAudioDevice")}


def routing() -> dict:
    """（只读）Sonar 每个通道接的真实设备：{"mode", "mic": 名字, "outputs": {通道: 名字}}。连不上抛 SonarUnavailable。"""
    devices = {d.get("id"): d.get("friendlyName") or "" for d in (_call("audioDevices") or [])}
    out = {"mode": "", "mic": "", "outputs": {}}
    try:
        out["mode"] = _call("mode") or ""
    except SonarError:
        pass
    for r in _call("classicRedirections") or []:
        name = devices.get(r.get("deviceId"), "")
        if r.get("id") == "mic":
            out["mic"] = name
        elif r.get("id"):
            out["outputs"][r["id"]] = name
    return out


def select(config_id: str) -> None:
    _call(f"configs/{urllib.parse.quote(config_id)}/select", "PUT")


def apply(wanted: dict[str, str]) -> dict[str, str]:
    """把各通道切到指定配置（只改有变化的）。返回 {通道: 配置名} 实际改了的。"""
    cur = selected()
    changed = {}
    names = {c["id"]: c["name"] for c in (_configs_cache or [])}
    for vad, cid in wanted.items():
        if not cid or (cur.get(vad) or {}).get("id") == cid:
            continue
        select(cid)
        changed[vad] = names.get(cid, cid)
    return changed


def mic_processing() -> dict:
    """（只读）Sonar 麦克风通道当前配置开着的处理：{name, clearcast: {enabled, value}, noise_gate, noise_reduction,
    volume_stabilizer}。/configs/selected 里的数据可能是旧的（实测 GG 里改完不更新），所以按 id 到 /configs 取最新的。"""
    sel = next((c for c in (_call("configs/selected") or []) if c.get("virtualAudioDevice") == "chatCapture"), None)
    if not sel:
        return {}
    fresh = next((c for c in (_call("configs") or []) if c.get("id") == sel.get("id")), sel)
    d = fresh.get("data") or {}
    pick = lambda k: {"enabled": bool((d.get(k) or {}).get("enabled")), "value": (d.get(k) or {}).get("value", 0)}  # noqa: E731
    return {"name": fresh.get("name") or "", "clearcast": pick("noiseCancelingState"),
            "noise_gate": pick("noiseGateState"), "noise_reduction": pick("noiseReductionState"),
            "volume_stabilizer": pick("volumeStabilizerState")}
