"""
开发者工具：给「测试驱动文件」签名（参与适配第 3 步）。Presto 只运行带认可签名的测试驱动。

  python tools/test_driver_tool.py keygen          生成密钥（私钥存到 %APPDATA%\\PrestoDev\\signing_key.txt，
                                                   打印公钥：填进 adapt_verify.TRUSTED_KEYS）
  python tools/test_driver_tool.py sign 文件.json   检查格式并签名（原地改写）
  python tools/test_driver_tool.py check 文件.json  检查格式和签名，列出会发的命令

私钥别放进仓库、别发给别人；丢了就重新生成并更新 TRUSTED_KEYS（旧签名的文件会失效）。
"""
from __future__ import annotations

import json
import os
import secrets
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import adapt_verify as av  # noqa: E402

KEY_FILE = Path(os.environ.get("PRESTO_SIGNING_KEY")
                or Path(os.environ.get("APPDATA", Path.home())) / "PrestoDev" / "signing_key.txt")


def keygen() -> None:
    if KEY_FILE.exists():
        sys.exit(f"已经有密钥了：{KEY_FILE}（要换先自己删掉）")
    secret = secrets.token_bytes(32)
    KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
    KEY_FILE.write_text(secret.hex() + "\n", "ascii")
    print(f"私钥已存到 {KEY_FILE}（请备份）")
    print(f"公钥：{av.public_key(secret).hex()}")


def _secret() -> bytes:
    try:
        return bytes.fromhex(KEY_FILE.read_text("ascii").strip())
    except OSError:
        sys.exit(f"没有密钥：先运行 keygen（{KEY_FILE}）")


def sign(path: str) -> None:
    p = Path(path)
    drv = json.loads(p.read_text("utf-8"))
    av.parse_driver(json.dumps(drv), require_signature=False)  # 先查格式
    out = av.sign_driver(drv, _secret())
    p.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", "utf-8")
    pub = av.public_key(_secret()).hex()
    name = next((k for k, v in av.TRUSTED_KEYS.items() if v == pub), None)
    print(f"已签名：{p}" + ("" if name else "（注意：这把公钥还不在 TRUSTED_KEYS 里，Presto 不会认）"))


def check(path: str) -> None:
    drv = av.parse_driver(Path(path).read_text("utf-8"), require_signature=False)
    print(f"{drv.get('name')}  设备 {drv['_vid']:04X}:{drv['_pid']:04X}  用途页 {drv['_page']:04X}  "
          f"报告 ID {drv['_rid']:02X}  {drv['_method']}")
    print(f"签名：{drv['signer'] or '没有 / 不认识'}")
    for d in av.describe(drv):
        print(f"  {d['name']}  读 {d['read']}  写 {d['write']}  测试值 {d['values']}")


if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] not in ("keygen", "sign", "check") or \
            (sys.argv[1] != "keygen" and len(sys.argv) < 3):
        sys.exit(__doc__)
    try:
        {"keygen": lambda: keygen(), "sign": lambda: sign(sys.argv[2]), "check": lambda: check(sys.argv[2])}[sys.argv[1]]()
    except av.DriverError as e:
        sys.exit(f"文件有问题：{e}")
