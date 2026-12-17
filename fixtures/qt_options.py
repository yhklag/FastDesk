"""Show Matplotlib's own Qt figure editor for an isolated plot; do not activate it."""
import os
import tempfile

with tempfile.TemporaryDirectory() as temp:
    os.environ.update(QT_API="pyside6", MPLCONFIGDIR=temp)
    from PySide6.QtCore import QEvent, QObject, QTimer, Qt
    from PySide6.QtWidgets import QApplication, QWidget
    from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
    from series import figure
    from matplotlib.figure import Figure
    from matplotlib.backends.qt_editor.figureoptions import figure_edit

    class Background(QObject):
        def eventFilter(self, obj, event):
            if event.type() == QEvent.Type.Polish and isinstance(obj, QWidget) and obj.isWindow():
                obj.setWindowFlag(Qt.WindowType.WindowDoesNotAcceptFocus, True)
                obj.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
            return False

    app = QApplication([])
    protection = Background()
    app.installEventFilter(protection)
    host = QWidget()
    axes = Figure().subplots()
    axes.plot([1, 4, 2], label="Example")
    axes.imshow([[0, 1], [1, 0]])
    figure_edit(axes, parent=host)
    plots = [FigureCanvasQTAgg(figure(kind)) for kind in ("line", "bars", "candles")]
    for canvas, kind in zip(plots, ("line", "bars", "candles")):
        canvas.setWindowTitle("FastDesk " + kind)
        canvas.show()
    QTimer.singleShot(45000, app.quit)
    app.exec()
