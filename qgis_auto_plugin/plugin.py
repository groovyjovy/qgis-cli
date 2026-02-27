"""QGIS Auto Plugin - Socket server for external control of QGIS."""

import io
import json
import socket
import sys
import traceback

from qgis.core import (
    Qgis,
    QgsApplication,
    QgsCoordinateReferenceSystem,
    QgsMessageLog,
    QgsProject,
    QgsRasterLayer,
    QgsVectorLayer,
)
from qgis.PyQt.QtCore import QObject, Qt, QTimer, pyqtSignal
from qgis.PyQt.QtWidgets import (
    QAction,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDockWidget,
    QLabel,
    QLineEdit,
    QMenu,
    QMenuBar,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QTextEdit,
    QToolBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)
from qgis.utils import active_plugins, plugins


LOG_TAG = "QGIS Auto"


class QgisAutoServer(QObject):
    """TCP socket server that receives JSON commands and executes QGIS operations."""

    def __init__(self, host="localhost", port=9876, iface=None):
        super().__init__()
        self.host = host
        self.port = port
        self.iface = iface
        self.running = False
        self.socket = None
        self.client = None
        self.buffer = b""
        self.timer = None

    def start(self):
        self.running = True
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            self.socket.bind((self.host, self.port))
            self.socket.listen(1)
            self.socket.setblocking(False)
            self.timer = QTimer()
            self.timer.timeout.connect(self._poll)
            self.timer.start(100)
            QgsMessageLog.logMessage(
                f"Server started on {self.host}:{self.port}", LOG_TAG
            )
            return True
        except Exception as e:
            QgsMessageLog.logMessage(f"Failed to start: {e}", LOG_TAG, Qgis.Critical)
            self.stop()
            return False

    def stop(self):
        self.running = False
        if self.timer:
            self.timer.stop()
            self.timer = None
        if self.client:
            self.client.close()
            self.client = None
        if self.socket:
            self.socket.close()
            self.socket = None
        self.buffer = b""
        QgsMessageLog.logMessage("Server stopped", LOG_TAG)

    # -- networking --------------------------------------------------------

    def _poll(self):
        if not self.running:
            return
        try:
            self._accept()
            self._recv()
        except Exception as e:
            QgsMessageLog.logMessage(f"Poll error: {e}", LOG_TAG, Qgis.Critical)

    def _accept(self):
        if self.client or not self.socket:
            return
        try:
            self.client, addr = self.socket.accept()
            self.client.setblocking(False)
            QgsMessageLog.logMessage(f"Client connected: {addr}", LOG_TAG)
        except BlockingIOError:
            pass

    def _recv(self):
        if not self.client:
            return
        try:
            data = self.client.recv(65536)
            if not data:
                self._disconnect_client()
                return
            self.buffer += data
            self._try_process()
        except BlockingIOError:
            pass
        except Exception as e:
            QgsMessageLog.logMessage(f"Recv error: {e}", LOG_TAG, Qgis.Warning)
            self._disconnect_client()

    def _try_process(self):
        try:
            command = json.loads(self.buffer.decode("utf-8"))
            self.buffer = b""
            response = self._dispatch(command)
            payload = json.dumps(response, ensure_ascii=False, default=str)
            self.client.sendall(payload.encode("utf-8"))
        except json.JSONDecodeError:
            pass  # incomplete data, wait for more

    def _disconnect_client(self):
        QgsMessageLog.logMessage("Client disconnected", LOG_TAG)
        if self.client:
            self.client.close()
        self.client = None
        self.buffer = b""

    # -- command dispatch --------------------------------------------------

    HANDLERS = {}  # populated by @_cmd decorator below

    def _dispatch(self, command):
        cmd_type = command.get("type", "")
        params = command.get("params", {})
        handler = self.HANDLERS.get(cmd_type)
        if not handler:
            return {"status": "error", "message": f"Unknown command: {cmd_type}"}
        try:
            result = handler(self, **params)
            return {"status": "success", "result": result}
        except Exception as e:
            QgsMessageLog.logMessage(
                f"Handler error [{cmd_type}]: {e}\n{traceback.format_exc()}",
                LOG_TAG,
                Qgis.Critical,
            )
            return {"status": "error", "message": str(e)}


def _cmd(name):
    """Decorator to register a command handler on QgisAutoServer."""

    def decorator(fn):
        QgisAutoServer.HANDLERS[name] = fn
        return fn

    return decorator


# -- ping ------------------------------------------------------------------


@_cmd("ping")
def _ping(self, **kw):
    return {"pong": True}


# -- widget ----------------------------------------------------------------


def _widget_info(w):
    """Extract a summary dict for one widget."""
    cls = type(w).__name__
    info = {
        "class": cls,
        "name": w.objectName() or "",
        "visible": w.isVisible(),
        "enabled": w.isEnabled(),
    }
    # text content
    if isinstance(w, (QLabel, QPushButton, QToolButton, QCheckBox, QRadioButton)):
        info["text"] = w.text()
    elif isinstance(w, QLineEdit):
        info["text"] = w.text()
        info["placeholder"] = w.placeholderText()
    elif isinstance(w, QTextEdit):
        info["text"] = w.toPlainText()[:200]
    elif isinstance(w, QComboBox):
        info["current_text"] = w.currentText()
        info["current_index"] = w.currentIndex()
        info["items"] = [w.itemText(i) for i in range(min(w.count(), 50))]
    elif isinstance(w, QSpinBox):
        info["value"] = w.value()
        info["range"] = [w.minimum(), w.maximum()]
    # check state
    if isinstance(w, (QCheckBox, QRadioButton)):
        info["checked"] = w.isChecked()
    # geometry
    geo = w.geometry()
    info["rect"] = [geo.x(), geo.y(), geo.width(), geo.height()]
    return info


def _walk_widgets(root, depth, max_depth, visible_only):
    """Recursively walk widget tree, returning a nested dict."""
    if max_depth > 0 and depth > max_depth:
        return None
    if visible_only and not root.isVisible():
        return None

    node = _widget_info(root)
    children = []
    for child in root.children():
        if not isinstance(child, QWidget):
            continue
        child_node = _walk_widgets(child, depth + 1, max_depth, visible_only)
        if child_node is not None:
            children.append(child_node)
    if children:
        node["children"] = children
    return node


def _collect_actions(root):
    """Collect all QActions from menus and toolbars."""
    results = []
    # Menu bar actions
    menu_bar = root.findChild(QMenuBar)
    if menu_bar:
        for action in menu_bar.actions():
            _collect_menu_actions(action, [], results)
    # Toolbar actions
    for tb in root.findChildren(QToolBar):
        tb_name = tb.objectName() or tb.windowTitle()
        for action in tb.actions():
            if action.text():
                results.append({
                    "text": action.text().replace("&", ""),
                    "name": action.objectName() or "",
                    "enabled": action.isEnabled(),
                    "checked": action.isChecked() if action.isCheckable() else None,
                    "shortcut": action.shortcut().toString() if action.shortcut() else "",
                    "location": f"toolbar:{tb_name}",
                })
    return results


def _collect_menu_actions(action, path, results):
    """Recursively collect menu actions with their menu path."""
    text = action.text().replace("&", "")
    current_path = path + [text] if text else path
    menu = action.menu()
    if menu:
        for child_action in menu.actions():
            if child_action.isSeparator():
                continue
            _collect_menu_actions(child_action, current_path, results)
    else:
        if text:
            results.append({
                "text": text,
                "name": action.objectName() or "",
                "enabled": action.isEnabled(),
                "checked": action.isChecked() if action.isCheckable() else None,
                "shortcut": action.shortcut().toString() if action.shortcut() else "",
                "path": " > ".join(current_path),
                "location": "menu",
            })


@_cmd("widget.tree")
def _widget_tree(self, max_depth=3, visible_only=True, root=None, **kw):
    """Dump the widget tree. Like Playwright's page.snapshot()."""
    if root == "dialogs":
        results = []
        for w in QApplication.topLevelWidgets():
            if isinstance(w, QDialog) and w.isVisible():
                results.append(_walk_widgets(w, 0, max_depth, visible_only))
        return results
    main_win = self.iface.mainWindow()
    return _walk_widgets(main_win, 0, max_depth, visible_only)


@_cmd("widget.actions")
def _widget_actions(self, filter=None, **kw):
    """List all available actions (menu items + toolbar buttons)."""
    main_win = self.iface.mainWindow()
    actions = _collect_actions(main_win)
    if filter:
        f = filter.lower()
        actions = [a for a in actions if f in a.get("text", "").lower()
                   or f in a.get("path", "").lower()
                   or f in a.get("name", "").lower()]
    return actions


@_cmd("widget.find")
def _widget_find(self, text=None, class_name=None, name=None, visible_only=True, **kw):
    """Find widgets by text, class name, or object name."""
    main_win = self.iface.mainWindow()
    roots = [main_win] + [
        w for w in QApplication.topLevelWidgets()
        if isinstance(w, QDialog) and w.isVisible()
    ]
    results = []
    for root in roots:
        for w in root.findChildren(QWidget):
            if visible_only and not w.isVisible():
                continue
            if class_name and type(w).__name__ != class_name:
                continue
            if name and w.objectName() != name:
                continue
            if text:
                w_text = ""
                if hasattr(w, "text") and callable(w.text):
                    w_text = w.text()
                elif hasattr(w, "currentText") and callable(w.currentText):
                    w_text = w.currentText()
                elif hasattr(w, "title") and callable(w.title):
                    w_text = w.title()
                if text.lower() not in w_text.lower():
                    continue
            results.append(_widget_info(w))
            if len(results) >= 50:
                break
    return results


@_cmd("widget.click")
def _widget_click(self, text=None, name=None, action_path=None, **kw):
    """Click a widget or trigger an action."""
    main_win = self.iface.mainWindow()

    if action_path:
        target = action_path.lower().strip()
        all_actions = _collect_actions(main_win)
        for a_info in all_actions:
            match_path = a_info.get("path", "").lower()
            match_text = a_info.get("text", "").lower()
            if target == match_path or target == match_text:
                for action in main_win.findChildren(QAction):
                    act_text = action.text().replace("&", "")
                    if act_text == a_info["text"]:
                        action.trigger()
                        return {"triggered": act_text, "by": "action_path"}
        raise RuntimeError(f"Action not found: {action_path}")

    roots = [main_win] + [
        w for w in QApplication.topLevelWidgets()
        if isinstance(w, QDialog) and w.isVisible()
    ]

    for root in roots:
        for w in root.findChildren(QWidget):
            if not w.isVisible() or not w.isEnabled():
                continue
            if name and w.objectName() == name:
                w.click() if hasattr(w, "click") else None
                return {"clicked": name, "class": type(w).__name__}
            if text:
                w_text = ""
                if hasattr(w, "text") and callable(w.text):
                    w_text = w.text()
                if text.lower() == w_text.replace("&", "").lower():
                    if hasattr(w, "click"):
                        w.click()
                    elif hasattr(w, "trigger"):
                        w.trigger()
                    return {"clicked": w_text, "class": type(w).__name__}

    raise RuntimeError(f"Widget not found: text={text}, name={name}")


@_cmd("widget.fill")
def _widget_fill(self, value, name=None, text=None, class_name=None, **kw):
    """Set text/value on an input widget."""
    main_win = self.iface.mainWindow()
    roots = [main_win] + [
        w for w in QApplication.topLevelWidgets()
        if isinstance(w, QDialog) and w.isVisible()
    ]

    for root in roots:
        for w in root.findChildren(QWidget):
            if not w.isVisible():
                continue
            if name and w.objectName() != name:
                continue
            if class_name and type(w).__name__ != class_name:
                continue
            if text:
                w_text = ""
                if hasattr(w, "placeholderText") and callable(w.placeholderText):
                    w_text = w.placeholderText()
                if text.lower() not in w_text.lower():
                    continue

            if isinstance(w, QLineEdit):
                w.setText(str(value))
                return {"filled": w.objectName(), "class": "QLineEdit", "value": str(value)}
            elif isinstance(w, QTextEdit):
                w.setPlainText(str(value))
                return {"filled": w.objectName(), "class": "QTextEdit", "value": str(value)}
            elif isinstance(w, QSpinBox):
                w.setValue(int(value))
                return {"filled": w.objectName(), "class": "QSpinBox", "value": int(value)}
            elif isinstance(w, QComboBox):
                idx = w.findText(str(value))
                if idx >= 0:
                    w.setCurrentIndex(idx)
                    return {"filled": w.objectName(), "class": "QComboBox", "value": str(value)}

    raise RuntimeError(f"Input widget not found: name={name}, text={text}")


@_cmd("widget.check")
def _widget_check(self, name=None, text=None, checked=True, **kw):
    """Set check state on a checkbox or radio button."""
    main_win = self.iface.mainWindow()
    roots = [main_win] + [
        w for w in QApplication.topLevelWidgets()
        if isinstance(w, QDialog) and w.isVisible()
    ]

    for root in roots:
        for w in root.findChildren((QCheckBox, QRadioButton)):
            if not w.isVisible():
                continue
            if name and w.objectName() != name:
                continue
            if text and text.lower() not in w.text().lower():
                continue
            w.setChecked(checked)
            return {"checked": checked, "text": w.text(), "class": type(w).__name__}

    raise RuntimeError(f"Checkbox/radio not found: name={name}, text={text}")


@_cmd("widget.dialogs")
def _widget_dialogs(self, **kw):
    """List currently open dialogs."""
    results = []
    for w in QApplication.topLevelWidgets():
        if isinstance(w, QDialog) and w.isVisible():
            results.append({
                "class": type(w).__name__,
                "name": w.objectName(),
                "title": w.windowTitle(),
                "rect": [w.x(), w.y(), w.width(), w.height()],
            })
    return results


# -- exec ------------------------------------------------------------------


@_cmd("exec")
def _exec_code(self, code, **kw):
    stdout_buf = io.StringIO()
    stderr_buf = io.StringIO()
    orig_stdout, orig_stderr = sys.stdout, sys.stderr
    try:
        sys.stdout = stdout_buf
        sys.stderr = stderr_buf
        namespace = {
            "iface": self.iface,
            "QgsProject": QgsProject,
            "QgsApplication": QgsApplication,
            "QgsVectorLayer": QgsVectorLayer,
            "QgsRasterLayer": QgsRasterLayer,
            "QgsCoordinateReferenceSystem": QgsCoordinateReferenceSystem,
            "plugins": plugins,
            "active_plugins": active_plugins,
        }
        exec(code, namespace)
        return {
            "executed": True,
            "stdout": stdout_buf.getvalue(),
            "stderr": stderr_buf.getvalue(),
        }
    except Exception as e:
        return {
            "executed": False,
            "error": str(e),
            "traceback": traceback.format_exc(),
            "stdout": stdout_buf.getvalue(),
            "stderr": stderr_buf.getvalue(),
        }
    finally:
        sys.stdout = orig_stdout
        sys.stderr = orig_stderr


# ==========================================================================
# Plugin UI (dock widget)
# ==========================================================================


class QgisAutoDock(QDockWidget):
    closed = pyqtSignal()

    def __init__(self, iface):
        super().__init__("QGIS Auto")
        self.iface = iface
        self.server = None
        self._build_ui()

    def _build_ui(self):
        w = QWidget()
        layout = QVBoxLayout()
        w.setLayout(layout)

        layout.addWidget(QLabel("Port:"))
        self.port_spin = QSpinBox()
        self.port_spin.setRange(1024, 65535)
        self.port_spin.setValue(9876)
        layout.addWidget(self.port_spin)

        self.btn_start = QPushButton("Start Server")
        self.btn_start.clicked.connect(self._start)
        layout.addWidget(self.btn_start)

        self.btn_stop = QPushButton("Stop Server")
        self.btn_stop.clicked.connect(self._stop)
        self.btn_stop.setEnabled(False)
        layout.addWidget(self.btn_stop)

        self.status_label = QLabel("Stopped")
        layout.addWidget(self.status_label)

        self.setWidget(w)

    def _start(self):
        if not self.server:
            self.server = QgisAutoServer(
                port=self.port_spin.value(), iface=self.iface
            )
        if self.server.start():
            self.status_label.setText(f"Running on port {self.server.port}")
            self.btn_start.setEnabled(False)
            self.btn_stop.setEnabled(True)
            self.port_spin.setEnabled(False)

    def _stop(self):
        if self.server:
            self.server.stop()
            self.server = None
        self.status_label.setText("Stopped")
        self.btn_start.setEnabled(True)
        self.btn_stop.setEnabled(False)
        self.port_spin.setEnabled(True)

    def closeEvent(self, event):
        self._stop()
        self.closed.emit()
        super().closeEvent(event)


# ==========================================================================
# Main plugin class
# ==========================================================================


class QgisAutoPlugin:
    def __init__(self, iface):
        self.iface = iface
        self.dock = None
        self.action = None

    def initGui(self):
        self.action = QAction("QGIS Auto", self.iface.mainWindow())
        self.action.setCheckable(True)
        self.action.triggered.connect(self._toggle)
        self.iface.addPluginToMenu("QGIS Auto", self.action)
        self.iface.addToolBarIcon(self.action)

    def _toggle(self, checked):
        if checked:
            if not self.dock:
                self.dock = QgisAutoDock(self.iface)
                self.iface.addDockWidget(Qt.RightDockWidgetArea, self.dock)
                self.dock.closed.connect(lambda: self.action.setChecked(False))
            else:
                self.dock.show()
        else:
            if self.dock:
                self.dock.hide()

    def unload(self):
        if self.dock:
            self.dock._stop()
            self.iface.removeDockWidget(self.dock)
            self.dock = None
        self.iface.removePluginMenu("QGIS Auto", self.action)
        self.iface.removeToolBarIcon(self.action)
