"""用程序里同一个图标函数生成 app.ico（多尺寸）。"""
import io, os, runpy, sys
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PIL import Image
from PySide6.QtCore import QBuffer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication
app = QApplication([])
mod = runpy.run_path(sys.argv[1], run_name="icon")
imgs = []
for size in (256, 128, 64, 48, 32, 24, 16):
    pm = mod["make_icon"](QColor("#0067C0"), size).pixmap(size, size)
    buf = QBuffer(); buf.open(QBuffer.ReadWrite); pm.save(buf, "PNG")
    imgs.append(Image.open(io.BytesIO(bytes(buf.data()))).convert("RGBA"))
imgs[0].save(sys.argv[2], format="ICO", bitmap_format="bmp", sizes=[(i.width, i.height) for i in imgs], append_images=imgs[1:])
print("icon ->", sys.argv[2])
