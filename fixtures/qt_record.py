"""Display a synthetic record in a separate Qt program on the test desktop."""
import sys

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QTabWidget, QVBoxLayout, QWidget

app = QApplication([])
tabs = QTabWidget()
tabs.setWindowTitle("Dispatch Console")
tabs.resize(480, 320)
tabs.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
tabs.addTab(QLabel("离线测试"), "消息")
tabs.addTab(QLabel("不可访问"), "提交订单")
record = QWidget()
layout = QVBoxLayout(record)
for label, value in reversed(list(zip(sys.argv[1::2], sys.argv[2::2], strict=True))):
    line = QLabel(label + ": " + value)
    line.setTextFormat(Qt.TextFormat.PlainText)
    layout.addWidget(line)
button = QPushButton("发送给客户")
button.clicked.connect(lambda: app.exit(8))
layout.addWidget(button)
tabs.addTab(record, "货品追踪")
tabs.currentChanged.connect(lambda index: app.exit(9) if index == 1 else None)
tabs.show()
QTimer.singleShot(75000, app.quit)
app.exec()
