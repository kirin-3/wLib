# SPDX-License-Identifier: GPL-3.0-or-later
"""Native SugarCube variable browser for the standalone player."""

from collections.abc import Callable
from time import monotonic
from typing import cast, final, override

from PyQt6.QtCore import QAbstractItemModel, QModelIndex, QPoint, Qt, QTimer
from PyQt6.QtGui import QHideEvent, QShowEvent, QStandardItem, QStandardItemModel
from PyQt6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTreeView,
    QVBoxLayout,
    QWidget,
)

from core.web_variables import (
    Node,
    Path,
    Snapshot,
    filter_nodes,
    parse_input,
    parse_snapshot,
    snapshot_script,
    write_script,
)

type Evaluate = Callable[[str, Callable[[object], None]], None]


@final
class ValueDelegate(QStyledItemDelegate):
    def __init__(self, pane: "VariablesPane"):
        super().__init__(pane.tree)
        self.pane = pane

    @override
    def createEditor(
        self, parent: QWidget | None, option: QStyleOptionViewItem, index: QModelIndex
    ) -> QWidget:
        self.pane.editing = True
        node = cast(Node, index.data(Qt.ItemDataRole.UserRole))
        if node.kind == "boolean":
            combo = QComboBox(parent)
            combo.addItems(["False", "True"])  # pyright: ignore[reportUnknownMemberType]

            def commit() -> None:
                self.commitData.emit(combo)
                self.closeEditor.emit(combo)

            _ = combo.activated.connect(commit)  # pyright: ignore[reportUnknownMemberType]
            return combo
        return QLineEdit(parent)

    @override
    def setEditorData(self, editor: QWidget | None, index: QModelIndex) -> None:
        if isinstance(editor, QComboBox):
            editor.setCurrentText(cast(str, index.data()).title())
        elif isinstance(editor, QLineEdit):
            editor.setText(cast(str, index.data()))
            editor.selectAll()

    @override
    def setModelData(
        self,
        editor: QWidget | None,
        model: QAbstractItemModel | None,
        index: QModelIndex,
    ) -> None:
        if isinstance(editor, (QComboBox, QLineEdit)):
            text = (
                editor.currentText() if isinstance(editor, QComboBox) else editor.text()
            )
            self.pane.write(cast(Node, index.data(Qt.ItemDataRole.UserRole)), text)


@final
class VariablesPane(QWidget):
    def __init__(self, evaluate: Evaluate, close: Callable[[], None] | None = None):
        super().__init__()
        self.evaluate = evaluate
        self.tree = QTreeView(self)
        self.tree.setUniformRowHeights(True)
        self.model = QStandardItemModel(self)
        self.model.setHorizontalHeaderLabels(["Name", "Value", "Type"])  # pyright: ignore[reportUnknownMemberType]
        self.tree.setModel(self.model)
        self.editing = False
        self.error = ""
        self.delegate = ValueDelegate(self)
        self.tree.setItemDelegate(self.delegate)
        _ = self.delegate.closeEditor.connect(self.finish_edit)  # pyright: ignore[reportUnknownMemberType]
        self.pending = False
        self.tree.setColumnWidth(0, 145)
        self.tree.setColumnWidth(1, 130)
        self.status = QLabel(self)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        layout = QVBoxLayout(self)
        header = QHBoxLayout()
        header.addWidget(QLabel("Variables"), 1)
        self.close_button = QPushButton("Close")
        _ = self.close_button.clicked.connect(close or self.hide)  # pyright: ignore[reportUnknownMemberType]
        header.addWidget(self.close_button)
        layout.addLayout(header)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search names, paths and values")
        self.search.setClearButtonEnabled(True)
        self.before_search: set[Path] | None = None
        self.query = ""
        _ = self.search.textChanged.connect(self.search_changed)  # pyright: ignore[reportUnknownMemberType]
        layout.addWidget(self.search)
        layout.addWidget(self.tree)
        layout.addWidget(self.status)
        self.hint = QLabel(
            "Go to another passage to apply your changes before saving. The game can change values again."
        )
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        self.ready = True
        self.request = 0
        self.epoch = 0
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        _ = self.timer.timeout.connect(self.refresh)  # pyright: ignore[reportUnknownMemberType]
        self.snapshot = Snapshot("", False, [])
        self.items: dict[Path, QStandardItem] = {}

    def finish_edit(self) -> None:
        self.editing = False
        if self.pending:
            QTimer.singleShot(0, self.apply_snapshot)  # pyright: ignore[reportUnknownMemberType]

    def write(self, node: Node, text: str) -> None:
        try:
            value = parse_input(node.kind, text)
        except ValueError as exc:
            self.error = str(exc)
            self.status.setText(self.error)
            return
        if not self.ready:
            return
        epoch = self.epoch

        def complete(reply: object) -> None:
            if epoch != self.epoch:
                return
            self.error = (
                ""
                if isinstance(reply, str) and reply.startswith("[")
                else "This variable changed in the game. Edit refused."
            )
            self.status.setText(self.error)
            self.snapshot.digest = ""
            self.refresh()

        self.evaluate(write_script(node.path, node.kind, value), complete)

    @override
    def showEvent(self, a0: QShowEvent | None) -> None:
        super().showEvent(a0)
        self.refresh()

    @override
    def hideEvent(self, a0: QHideEvent | None) -> None:
        self.timer.stop()
        self.request += 1
        super().hideEvent(a0)

    def set_ready(self, ready: bool) -> None:
        self.ready = ready
        self.epoch += 1
        self.request += 1
        self.timer.stop()
        self.error = ""
        if ready:
            self.refresh()
        else:
            self.tree.reset()
            self.editing = False
            self.snapshot = Snapshot("", False, [])
            self.apply_snapshot()

    def refresh(self) -> None:
        if not self.ready or not self.isVisible():
            return
        self.timer.stop()
        self.request += 1
        request = self.request
        start = monotonic()

        def received(reply: object) -> None:
            if request != self.request:
                return
            elapsed = monotonic() - start
            self.receive(reply)
            self.timer.start(max(1000, int(elapsed * 20000)))

        self.evaluate(snapshot_script(self.snapshot.digest), received)

    def receive(self, reply: object) -> None:
        try:
            result = parse_snapshot(reply)
        except ValueError:
            self.snapshot.digest = ""
            self.status.setText("Could not read the game variables.")
            return
        if result is not None:
            self.snapshot = result
            self.apply_snapshot()

    def expanded(self) -> set[Path]:
        return {
            p
            for p, i in self.items.items()
            if i.hasChildren() and self.tree.isExpanded(i.index())
        }

    def search_changed(self, text: str) -> None:
        if text and not self.query:
            self.before_search = self.expanded()
        self.query = text
        self.apply_snapshot()

    def apply_snapshot(self) -> None:
        self.pending = self.editing
        if self.editing:
            return
        nodes = filter_nodes(self.snapshot.nodes, self.query)
        if not self.update_values(nodes):
            self.rebuild(nodes)
        if self.query:
            self.tree.expandAll()
        elif self.before_search is not None:
            self.tree.collapseAll()
            for path in self.before_search:
                if path in self.items:
                    self.tree.expand(self.items[path].index())
            self.before_search = None
        message = ""
        if not self.ready:
            message = "Waiting for the game…"
        elif not self.snapshot.nodes:
            message = "The game has no variables yet."
        elif not nodes:
            message = "No variable matches."
        if self.snapshot.cut:
            message += " The list is incomplete. The game exceeds the display limits."
        self.status.setText((self.error + " " + message).strip())

    def update_values(self, nodes: list[Node]) -> bool:
        # A different order, path or kind requires rebuilding the tree.
        def update(parent: QStandardItem, rows: list[Node]) -> bool:
            if parent.rowCount() != len(rows):
                return False
            for row, node in enumerate(rows):
                name = parent.child(row)
                value = parent.child(row, 1)
                assert name and value
                old = cast(Node, value.data(Qt.ItemDataRole.UserRole))
                if old.path != node.path or old.kind != node.kind:
                    return False
                if old.value != node.value or old.locked != node.locked:
                    value.setText(node.value)
                    value.setEditable(not node.locked)
                    value.setData(node, Qt.ItemDataRole.UserRole)
                if not update(name, node.children):
                    return False
            return True

        root = self.model.invisibleRootItem()
        assert root
        return update(root, nodes)

    def rebuild(self, nodes: list[Node]) -> None:
        def path_at(index: QModelIndex) -> Path:
            return (
                cast(Node, index.siblingAtColumn(1).data(Qt.ItemDataRole.UserRole)).path
                if index.isValid()
                else ()
            )

        expanded = self.expanded()
        current = self.tree.currentIndex()
        column = current.column()
        selected = path_at(current)
        top = path_at(self.tree.indexAt(QPoint(1, 1)))
        self.items.clear()
        _ = self.model.removeRows(0, self.model.rowCount())

        def append(parent: QStandardItem, rows: list[Node]) -> None:
            for node in rows:
                name = QStandardItem(node.path[-1])
                value = QStandardItem(node.value)
                kind = QStandardItem(node.kind)
                name.setEditable(False)
                value.setEditable(not node.locked)
                value.setData(node, Qt.ItemDataRole.UserRole)
                kind.setEditable(False)
                parent.appendRow([name, value, kind])  # pyright: ignore[reportUnknownMemberType]
                self.items[node.path] = name
                append(name, node.children)

        root = self.model.invisibleRootItem()
        assert root
        append(root, nodes)
        for path in expanded:
            if path in self.items:
                self.tree.expand(self.items[path].index())
        if selected in self.items:
            self.tree.setCurrentIndex(
                self.items[selected].index().siblingAtColumn(column)
            )
        if top in self.items:
            self.tree.scrollTo(
                self.items[top].index(), QTreeView.ScrollHint.PositionAtTop
            )
