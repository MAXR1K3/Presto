"""
设备能力表：Presto 能按场景切哪些东西、每样东西由哪个设备模块来读写。

场景层（scene_switcher）和界面（mouse_switcher）都从这里取，不再按型号写分支。三类能力：

  PROFILES   板载配置：一台设备一个场景字段（keyboard_profile / rakka_profile / pad_profile …）。
             配置号是设备自己的，「第 2 套」在两把键盘上不是一回事，所以不能合成一个字段。
  NOISE      降噪模式：所有耳机共用场景字段 noise_mode，插着哪台就写哪台。
  MICE       鼠标：轮询率 / DPI，所有正式支持的鼠标一起写。

**接一把新键盘**：写好协议模块（read_profiles() / set_profile(n)，n 从 0 数，出错抛带「未找到」的异常表示没插），
在 PROFILES 里加一项 KeyboardProfile；场景页、设备页、概览、提示卡、恢复原配置都会自动带上它。
产品图来源（product_images.SOURCES）、品牌名（brand_logos.NAMES）、打包清单（packaging/build.sh）另外加，不加也能用。

**接一种新鼠标**：在 MICE 里加一个 MouseBackend 子类。

字段名写进用户的 config.toml，发布以后不能改名；新设备用 `<模块名>_profile`。
只在真正要读写时才 import 设备模块：测试里替换模块函数、没装某个模块时都不受影响。
"""
from __future__ import annotations

import importlib
from dataclasses import dataclass, field


class Absent(Exception):
    """设备没插 / 没开机 / 配套软件没运行：这次跳过，之后补。"""


class DeviceError(Exception):
    """设备在，但读写失败。"""


def _translate(e: Exception, absent_marks: tuple[str, ...] = ("未找到",)) -> Exception:
    """设备模块的异常 → Absent / DeviceError（各模块用「未找到 …」「耳机未连接」这类话说明设备不在）。"""
    return (Absent if any(m in str(e) for m in absent_marks) else DeviceError)(str(e))


# ============================================================
#  板载配置
# ============================================================
@dataclass(frozen=True)
class ProfileDevice:
    key: str                 # 场景字段
    card: str                # 设备页 / 瓦片 / 「见过的设备」用的键
    module: str              # 协议模块
    name: str                # 全名：八宝 60 HE
    short: str               # 提示卡、标签上的叫法：八宝
    count: int               # 场景里能填的最大配置号
    category: str = "keyboard"

    def check(self, v) -> str | None:
        """场景里的值不合法时返回原因。"""
        if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= self.count:
            return f"{self.key} 必须是 1-{self.count}"
        return None

    def _mod(self):
        return importlib.import_module(self.module)

    def read(self) -> int | None:
        """当前配置号（1 起）；设备不在 / 读不到时抛异常。"""
        raise NotImplementedError

    def write(self, n: int) -> None:
        """切到第 n 套（1 起）。没插抛 Absent，失败抛 DeviceError。"""
        raise NotImplementedError


@dataclass(frozen=True)
class KeyboardProfile(ProfileDevice):
    """协议模块提供 read_profiles() → {current（0 起）, names, polling_rate?} 和 set_profile(n)（0 起）的键盘。"""
    eyebrow: str = ""        # 详情页设备名上面那行
    model: str = ""          # 详情页大标题，空 = name
    tile_short: str = ""     # 瓦片 / 面板格子上的短名，空 = name
    panel_short: str = ""    # 场景面板格子上的短名，空 = name
    brand: str = ""          # brand_logos 的品牌键
    has_rate: bool = False   # 能读到回报率
    web: tuple[str, str] | None = None    # (官方网页驱动地址, 一句说明)
    absent_hint: str = ""    # 没插时瓦片上「未连接」后面补一句
    demo: dict = field(default_factory=dict, hash=False)  # 演示模式的读数

    def read(self) -> int | None:
        m = self._mod()
        cur = m.current_profile() if hasattr(m, "current_profile") else m.read_profiles().get("current")
        return cur + 1 if isinstance(cur, int) else None

    def write(self, n: int) -> None:
        try:
            self._mod().set_profile(int(n) - 1)
        except Exception as e:  # noqa: BLE001  各模块异常类型不同
            raise _translate(e) from e


@dataclass(frozen=True)
class FlydigiProfile(ProfileDevice):
    """飞智手柄：经飞智空间站后台服务读写；set_profile 的配置号从 1 数。"""

    def read(self) -> int | None:
        return self._mod().current_profile()

    def write(self, n: int) -> None:
        fd = self._mod()
        try:
            fd.set_profile(int(n))
        except (fd.ServiceMissing, fd.ServiceBusy, fd.NoController) as e:
            raise Absent(e.reason) from e
        except fd.FlydigiError as e:
            raise DeviceError(e.reason) from e


PROFILES: list[ProfileDevice] = [
    KeyboardProfile(
        "keyboard_profile", "keyboard", "babao60he", "八宝 60 HE", "八宝", 4,
        eyebrow="无缺 WuqueStudio · 我的键盘", model="八宝 BABAO60 HE", brand="wuque", has_rate=True,
        web=("https://drives-hid.wuquestudio.cn/hub/performance", "无缺官方网页驱动：键程、快速触发、各套板载配置的内容"),
        demo={"current": 3, "names": ["日常打字", "瓦", "GO", "Game"], "polling_rate": 8000}),
    KeyboardProfile(
        "rakka_profile", "rakka", "rakka60atlas", "Rakka 60 Atlas", "Rakka", 6,
        eyebrow="Rakka · 我的键盘", tile_short="Rakka", panel_short="Rakka 60", brand="rakka",
        web=("https://kb.rakka.dev/#/", "Rakka 官方网页驱动：键程、快速触发、各套板载配置的内容（需固件 0.4.0 以上）"),
        absent_hint="插上后自动补上",
        demo={"current": 2, "names": ["打字", "瓦GO", "FPS", "普通", "默认", "默认"]}),
    FlydigiProfile("pad_profile", "flydigi", "flydigi", "飞智手柄", "手柄", 8, category="gamepad"),
]


def keyboards() -> list[KeyboardProfile]:
    return [p for p in PROFILES if isinstance(p, KeyboardProfile)]


def profile(key: str) -> ProfileDevice | None:
    """场景字段 → 设备；不是板载配置字段返回 None。"""
    return next((p for p in PROFILES if p.key == key), None)


def profile_keys() -> tuple[str, ...]:
    return tuple(p.key for p in PROFILES)


# ============================================================
#  耳机降噪（所有耳机共用 noise_mode）
# ============================================================
NOISE_KEY = "noise_mode"
NOISE_MODES = ("off", "transparency", "anc")


@dataclass(frozen=True)
class NoiseBackend:
    """模块提供 read_status() → {connected, noise_mode} 和 set_noise_mode(mode)。"""
    module: str
    name: str
    modes: tuple[str, ...] = NOISE_MODES

    def read(self) -> str | None:
        st = importlib.import_module(self.module).read_status()
        return st["noise_mode"] if st["connected"] else None

    def write(self, mode: str) -> None:
        if mode not in self.modes:
            raise DeviceError(f"{self.name} 没有这一档降噪")
        try:
            importlib.import_module(self.module).set_noise_mode(mode)
        except Exception as e:  # noqa: BLE001
            raise _translate(e, ("未找到", "未连接")) from e


NOISE: list[NoiseBackend] = [NoiseBackend("arctis_nova", "Arctis Nova Pro Wireless")]


def read_noise() -> str | None:
    """第一台连着的耳机的降噪模式；都没连着返回 None，全都读失败抛最后一个错。"""
    err: Exception | None = None
    for b in NOISE:
        try:
            v = b.read()
            if v is not None:
                return v
        except Exception as e:  # noqa: BLE001
            err = e
    if err is not None:
        raise err
    return None


def write_noise(mode: str) -> None:
    """写到所有连着的耳机。一台都没连着抛 Absent；连着的都失败抛 DeviceError。"""
    done, absent, errors = 0, [], []
    for b in NOISE:
        try:
            b.write(mode)
            done += 1
        except Absent as e:
            absent.append(str(e))
        except DeviceError as e:
            errors.append(str(e))
    if errors and not done:
        raise DeviceError("；".join(errors))
    if not done:
        raise Absent("；".join(absent) or "没有连着能切降噪的耳机")


# ============================================================
#  鼠标（轮询率 / DPI）
# ============================================================
class MouseBackend:
    name = ""      # 日志 / 报错里的叫法
    label = ""     # 「没找到鼠标」提示里列的型号

    def set_polling(self, hz: int) -> tuple[int, int]:
        """所有在线的设成 hz（各自取最接近的档）。返回 (设好几只, 几只在休眠)；没插抛 Absent，全失败抛 DeviceError。"""
        raise NotImplementedError

    def effective(self, hz: int) -> int:
        """这种鼠标实际会设到的档（写日志用）。"""
        return hz

    def set_dpi(self, dpi: "int | dict") -> list[dict]:
        """当前档改成 dpi；dict = {设备 key: (档, 值)} 只写这些（恢复原值）。每只一项，见各模块说明。"""
        raise NotImplementedError

    def read_all(self) -> list[dict]:
        """插着的每只鼠标一项（鼠标卡片用的格式）；没插返回 [] 或抛异常。"""
        raise NotImplementedError


class PulsarMice(MouseBackend):
    name, label = "Pulsar", "Pulsar"

    def set_polling(self, hz: int) -> tuple[int, int]:
        import pulsar_x2cl as m
        try:
            return m.set_polling_rate(hz)
        except m.PulsarOffline:
            return 0, 1
        except m.PulsarError as e:
            raise _translate(e) from e

    def set_dpi(self, dpi) -> list[dict]:
        import pulsar_x2cl as m
        return m.set_dpi_all(dpi)

    def read_all(self) -> list[dict]:
        import pulsar_x2cl as m
        return [{"brand": "Pulsar", **d} for d in m.read_all_info()]


class RogOmniMice(MouseBackend):
    """华硕 Omni 接收器（龙鳞 ACE mini）：没有 8K 加速时最高 1000 Hz。"""
    name, label = "ROG", "龙鳞"

    def set_polling(self, hz: int) -> tuple[int, int]:
        import rog_mouse as m
        try:
            done, offline = m.set_polling_omni(hz)
        except (m.RogError, OSError) as e:
            raise DeviceError(str(e)) from e
        if not done and not offline:
            raise Absent("未找到华硕 Omni 接收器")
        return done, offline

    def effective(self, hz: int) -> int:
        return min(hz, 1000)

    def set_dpi(self, dpi) -> list[dict]:
        import rog_mouse as m
        return m.set_dpi_omni(dpi)

    def read_all(self) -> list[dict]:
        import rog_mouse as m
        return m.read_all_omni()


class RazerNativeMice(MouseBackend):
    """正式支持的雷蛇（razer_hid.NATIVE_MODELS）。"""
    name, label = "雷蛇", "雷蛇 Basilisk Mobile"

    def set_polling(self, hz: int) -> tuple[int, int]:
        import razer_hid as m
        try:
            done, offline = m.set_polling_native(hz)
        except (m.RazerError, OSError) as e:
            raise DeviceError(str(e)) from e
        if not done and not offline:
            raise Absent("")  # 不提它：没有这款鼠标的人看到「未找到雷蛇」只会困惑
        return done, offline

    def effective(self, hz: int) -> int:
        import razer_hid as m
        return m.nearest_rate(hz)

    def set_dpi(self, dpi) -> list[dict]:
        import razer_hid as m
        return m.set_dpi_native(dpi)

    def read_all(self) -> list[dict]:
        import razer_hid as m
        return m.read_all_native()


MICE: list[MouseBackend] = [PulsarMice(), RogOmniMice(), RazerNativeMice()]


def read_mice() -> tuple[list[dict], list[tuple[str, Exception]]]:
    """(所有正式支持的鼠标, [(哪种, 错误)])。一种出错不影响其他。"""
    devices, errors = [], []
    for b in MICE:
        try:
            devices += b.read_all()
        except Exception as e:  # noqa: BLE001
            errors.append((b.name, e))
    return devices, errors
