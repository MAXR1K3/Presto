#!/usr/bin/env bash
# 在 Linux 上交叉打包 Windows 版：便携版 zip + 安装程序 setup.exe
# 依赖：python3.12 + PySide6（生成图标/编译 pyc）、x86_64-w64-mingw32-gcc、makensis、zip
set -euo pipefail
export LC_ALL=C.UTF-8   # makensis 在 C locale 下处理中文会崩溃
HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="$(dirname "$HERE")"
DL="${DL:-/home/user/build/dl}"            # python-3.12.10.nupkg 和 wheels/ 所在目录
OUT="${OUT:-$SRC/dist}"
VERSION="1.2"
FILEVER="$VERSION"; while [ "$(tr -dc . <<<"$FILEVER" | wc -c)" -lt 3 ]; do FILEVER="$FILEVER.0"; done  # 安装程序的文件版本要正好四段
WORK="$(mktemp -d)"
STAGE="$WORK/MouseSceneSwitcher"
SP="$STAGE/runtime/Lib/site-packages"
mkdir -p "$STAGE/app" "$OUT"

echo "==> Python 运行环境"
python3 - "$DL/python-3.12.10.nupkg" "$STAGE/runtime" <<'PY'
import sys, zipfile, os
z = zipfile.ZipFile(sys.argv[1]); dst = sys.argv[2]
skip = ("tools/include/", "tools/libs/", "tools/Lib/test/", "tools/Lib/idlelib/", "tools/Lib/tkinter/",
        "tools/Lib/turtledemo/", "tools/Lib/ensurepip/", "tools/Lib/lib2to3/", "tools/Lib/pydoc_data/",
        "tools/Lib/site-packages/", "tools/Scripts/")
for n in z.namelist():
    if not n.startswith("tools/") or n.endswith("/") or n.startswith(skip):
        continue
    p = os.path.join(dst, n[len("tools/"):])
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        f.write(z.read(n))
PY

echo "==> 依赖包"
mkdir -p "$SP"
for w in "$DL"/wheels/*.whl; do python3 -c "import zipfile,sys; zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])" "$w" "$SP"; done

echo "==> 精简 Qt（只保留界面需要的模块）"
Q="$SP/PySide6"
rm -rf "$Q/translations" "$Q/qml" "$Q/examples" "$Q/include" "$Q/typesystems" "$Q/glue" "$Q/scripts" "$Q/metatypes" "$Q/resources"
rm -f "$Q"/*.exe "$Q"/opengl32sw.dll "$Q"/Qt6Designer*.dll "$Q"/Qt6Quick*.dll "$Q"/Qt6Qml*.dll "$Q"/Qt6Pdf*.dll \
      "$Q"/Qt6Help.dll "$Q"/Qt6Sql.dll "$Q"/Qt6Test.dll "$Q"/Qt6Concurrent.dll "$Q"/Qt6DBus.dll "$Q"/Qt6UiTools.dll \
      "$Q"/Qt6Designer*.dll "$Q"/Qt6OpenGL*.dll "$Q"/Qt6PrintSupport.dll "$Q"/Qt6ShaderTools.dll "$Q"/Qt6VirtualKeyboard.dll \
      "$Q"/Qt6Labs*.dll "$Q"/Qt6Quick*.dll
for m in QtQml QtQuick QtQuickControls2 QtQuickWidgets QtQuickTest QtPdf QtPdfWidgets QtDesigner QtHelp QtSql QtTest \
         QtConcurrent QtDBus QtUiTools QtOpenGL QtOpenGLWidgets QtPrintSupport QtStateMachine; do
  rm -f "$Q/$m".pyd "$Q/$m".pyi
done
rm -rf "$Q/plugins/qmltooling" "$Q/plugins/sqldrivers" "$Q/plugins/designer" "$Q/plugins/printsupport" \
       "$Q/plugins/platforms/qdirect2d.dll" "$Q/plugins/platforms/qminimal.dll" "$Q/plugins/platforms/qoffscreen.dll"
find "$SP" -name "*.pyi" -delete
find "$SP" -type d -name "__pycache__" -prune -exec rm -rf {} +
rm -rf "$SP/qframelesswindow/webengine"
# 2026-12-16 起界面用自己的 ui_kit.py。Fluent Widgets 是 GPLv3，混进安装包就不能用现在的许可证发布
if [ -e "$SP/qfluentwidgets" ]; then echo "错误：wheels 里还有 Fluent Widgets，请删掉再打包" >&2; exit 1; fi

echo "==> 程序文件"
cp "$SRC/mouse_switcher.pyw" "$SRC/ui_kit.py" "$SRC/ui_icons.py" "$SRC/scene_switcher.py" "$SRC/device_caps.py" "$SRC/rate_meter.py" "$SRC/compx_mouse.py" "$SRC/pulsar_x2cl.py" "$SRC/arctis_nova.py" "$SRC/product_images.py" "$SRC/sonar.py" "$SRC/game_locator.py" "$SRC/tokens.py" "$SRC/babao60he.py" "$SRC/rakka60atlas.py" "$SRC/hidio.py" "$SRC/drivers.py" "$SRC/logitech_hidpp.py" "$SRC/razer_hid.py" "$SRC/rog_mouse.py" "$SRC/shure_mv7.py" "$SRC/mic_test.py" "$SRC/mouse_runtime.py" "$SRC/ime.py" "$SRC/game_detect.py" "$SRC/adapt_report.py" "$SRC/adapt_capture.py" "$SRC/adapt_capture.js" "$SRC/adapt_verify.py" "$SRC/report_send.py" "$SRC/updater.py" "$SRC/brand_logos.py" "$SRC/gamepad.py" "$SRC/flydigi.py" "$SRC/pad_test.py" "$SRC/flydigi_art.py" "$SRC/flydigi_config.py" "$SRC/diag_export.py" "$STAGE/app/"
cp "$HERE/default_config.toml" "$STAGE/app/config.toml"
cp "$HERE/使用说明.txt" "$SRC/LICENSE" "$STAGE/"
cp -r "$SRC/licenses" "$STAGE/licenses"

echo "==> 源码包（公开源码：和安装包放到同一个 Release）"
SRCPKG="$WORK/src/Presto-$VERSION-source"
mkdir -p "$SRCPKG"
(cd "$STAGE/app" && find . -maxdepth 1 -type f \( -name '*.py' -o -name '*.pyw' -o -name '*.js' \) -exec cp {} "$SRCPKG/" \;)
cp -r "$SRC/packaging" "$SRC/licenses" "$SRC/LICENSE" "$SRC/requirements.txt" "$SRCPKG/"
rm -f "$SRCPKG/packaging/app.ico" "$OUT/Presto-$VERSION-source.zip"
(cd "$WORK/src" && zip -qr -9 "$OUT/Presto-$VERSION-source.zip" "Presto-$VERSION-source")
python3.12 -m compileall -q -j0 "$STAGE/app" "$STAGE/runtime/Lib" >/dev/null || true

echo "==> 图标 + 启动器"
python3.12 "$HERE/make_icon.py" "$SRC/mouse_switcher.pyw" "$HERE/app.ico" 2>/dev/null | grep -v -i tips || true
(cd "$HERE" && x86_64-w64-mingw32-windres launcher.rc -O coff -o "$WORK/launcher.res")
x86_64-w64-mingw32-gcc -O2 -s -municode -mwindows -o "$STAGE/MouseSceneSwitcher.exe" \
    "$HERE/launcher.c" "$WORK/launcher.res" -lshell32

echo "==> 便携版"
PORT="$WORK/portable/MouseSceneSwitcher"
mkdir -p "$(dirname "$PORT")"
cp -r "$STAGE" "$PORT"
mkdir -p "$PORT/data"
echo "这个文件夹保存配置。有它就是便携版：配置跟着程序走，不写入系统。" > "$PORT/data/说明.txt"
rm -f "$OUT/Presto-$VERSION-portable.zip"
(cd "$WORK/portable" && zip -qr -9 "$OUT/Presto-$VERSION-portable.zip" MouseSceneSwitcher)

echo "==> 安装程序"
(cd "$HERE" && makensis -V2 -DVERSION="$VERSION" -DFILEVER="$FILEVER" -DSTAGE="$STAGE" -DOUTFILE="$OUT/Presto-$VERSION-Setup.exe" installer.nsi)

du -sh "$STAGE" | sed 's/^/解压后大小: /'
ls -la "$OUT"
rm -rf "$WORK"
