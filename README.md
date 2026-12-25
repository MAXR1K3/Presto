<p align="center">
  <img src="assets/logo/icon-256.png" width="96" alt="Presto 图标">
</p>

<h1 align="center">Presto</h1>

<p align="center">打开什么程序，外设就切到什么设置。Windows 托盘程序，界面全中文。</p>

<p align="center">
  <img src="assets/screenshots/场景.png" width="860" alt="场景页，演示数据">
</p>

## 能做什么

- **按前台程序切换**：进游戏时轮询率升到 4000 Hz，回到桌面再降下来。每个场景各设各的，没设的项不动，离开后恢复原样。
- **自动认游戏**：没建场景的游戏，用「游戏（自动识别）」那一套。
- **电量和续航**：鼠标、耳机、手柄的电量，推算还能用多久，每天用了多长时间。
- **麦克风测试**：看音量是否合适，录几秒回放。
- **输入法**：进游戏切英文，切到聊天窗口再换回中文。

<p align="center">
  <img src="assets/screenshots/概览.png" width="425" alt="概览页，深色">
  <img src="assets/screenshots/续航.png" width="425" alt="续航页，深色">
</p>

## 支持的设备

| 类型 | 真机验证过的型号 | 能切换的设置 |
|---|---|---|
| 鼠标 | Pulsar X2 CrazyLight | 轮询率、DPI |
| 鼠标 | 华硕 ROG 龙鳞 ACE mini（Omni 接收器） | 轮询率、DPI |
| 鼠标 | 雷蛇 Basilisk Mobile | 轮询率、DPI |
| 键盘 | 八宝 60 HE、Rakka 60 Atlas | 板载配置 |
| 耳机 | 赛睿 Arctis Nova Pro Wireless | 降噪模式 |
| 麦克风 | Shure MV7+ | 增益、降噪、监听、压缩等 |
| 手柄 | 飞智八爪鱼 4（要装飞智空间站） | 板载配置 |
| 软件 | SteelSeries GG Sonar | 音频配置 |
| 输入法 | 微软拼音、微信输入法、美式键盘 | 中文 / 英文 |

其他罗技、雷蛇、华硕鼠标有一部分能读电量和轮询率，但没在真机上验证过，默认不写入。

VXE、ATK、VGN 等 Compx 方案的无线鼠标能读电量、轮询率和 DPI，同样没在真机上验证过，场景里不写入。有这类鼠标的话，在「参与适配」里测一遍就能帮忙转正。

没有你的设备？打开「设备 › 其他外设」，点「参与适配」，按提示录一份报告，再到本仓库的 Issues 提交。报告不含序列号、用户名和电脑名。

## 下载和安装

到[发布页](https://github.com/MAXR1K3/Presto/releases/latest)下载，两种任选一种。需要 64 位 Windows 10 / 11，不用另装 Python。

- **安装版** `Presto-1.1-Setup.exe`：双击安装，不需要管理员权限。升级时直接装新版，设置会保留。
- **便携版** `Presto-1.1-portable.zip`：解压后双击 `MouseSceneSwitcher.exe`，配置跟着文件夹走。

安装包没有购买数字签名。Windows 弹出「已保护你的电脑」时，确认是从本页下载的，再点「更多信息 › 仍要运行」。

使用时注意：

- 游戏用管理员身份运行时，Presto 也要用管理员身份运行，否则认不出游戏。
- 官方驱动开着时可能占住设备，Presto 会连不上。
- 独占全屏的游戏里看不到切换提示，改成「无边框窗口」就能看到。

配置和日志的位置：安装版在 `%APPDATA%\MouseSceneSwitcher`，便携版在程序旁边的 `data` 文件夹。

## 联网

Presto 没有账号，也不上传使用数据。它只在这些时候联网：

- 到本仓库的发布页检查新版本，可以在设置里关掉。
- 到厂商官网下载你的设备的产品图和品牌标志，只存在本机。
- 你自己点「发送」提交适配报告时。源码里没填接收地址，所以默认没有这个按钮。

## 从源码运行

需要 [Python 3.12](https://www.python.org/downloads/)。下载源码后双击 `安装依赖.bat`，再双击 `mouse_switcher.pyw`。没有这些外设也能看界面：

```bat
python mouse_switcher.pyw --demo
```

从源码运行时，配置和日志就存在程序文件夹里，更新代码时别把自己的 `config.toml` 覆盖掉。

## 开发

跑测试：

```bat
python -m unittest discover -s tests
```

测试不碰真实设备。少数界面测试依赖 Windows 自带的字体，在其他系统上会失败。

| 文件 | 作用 |
|---|---|
| `mouse_switcher.pyw` | 界面、托盘、切换提示 |
| `ui_kit.py`、`tokens.py` | 自己写的界面组件，颜色 / 字号 / 动效的统一取值 |
| `scene_switcher.py` | 配置读写、场景匹配、应用和恢复设置 |
| `device_caps.py` | 设备能力表：哪些设备的哪些项能按场景切换。加键盘、耳机、鼠标从这里开始 |
| `drivers.py`、`hidio.py` | 设备识别、通用 HID 读写 |
| `pulsar_x2cl.py`、`compx_mouse.py`、`rog_mouse.py`、`razer_hid.py` 等 | 各设备的通信协议，说明写在文件开头 |
| `packaging/` | 打包脚本（在 Linux 上交叉打包） |

### 接入新设备

1. 写协议模块，先只做读取。命令用白名单，名单以外的一律不发。**恢复出厂、固件升级、校准的命令不要加进去；能只改当前、不写存储的，就不写存储。**
2. 写入后立刻读回核对，对不上就报错。鼠标的轮询率还要用「实测轮询率」核对：同一套协议在不同型号上档位编码可能不同，写错了读回也会一致。
3. 在 `device_caps.py` 里登记，场景页、设备页、提示卡和恢复原设置会自动带上它：
   - 键盘：在 `PROFILES` 里加一项 `KeyboardProfile`
   - 能切降噪的耳机：在 `NOISE` 里加一项 `NoiseBackend`
   - 鼠标：在 `MICE` 里加一个 `MouseBackend` 子类
4. 还没在真机上验证过的，先在 `drivers.py` 里加 `Driver` 子类做成只读，验证过才放进 `WRITE_VERIFIED`。
5. 新模块加进 `packaging/build.sh` 的文件清单。

## 许可证

**源码公开，禁止商用。** 按 [PolyForm Noncommercial 1.0.0](LICENSE) 授权：

- 可以：个人和其他非商业用途免费使用、修改、分享，分享时带上 `LICENSE`。
- 不可以：商业使用，包括拿去卖、改了再卖。

这里只是简单说明，以 `LICENSE` 全文为准。第三方组件按各自的许可证授权，见 [licenses](licenses/第三方许可.txt)。

## 声明

这是个人项目，和上面提到的厂商都没有关系，产品名和商标归各自厂商所有。设备协议来自公开资料和对自己设备的抓包，不是官方接口，厂商升级固件后可能失效。程序不提供任何担保。
