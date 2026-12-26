# SPDX-License-Identifier: GPL-3.0-or-later
import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtQml import QJSEngine
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QComboBox, QLineEdit

from core.web_variables_pane import VariablesPane


@pytest.fixture
def pane():
    app = QApplication.instance() or QApplication(["test", "-platform", "offscreen"])
    engine = QJSEngine()
    engine.evaluate("var root={}, window={SugarCube:{State:{variables:root}}}")

    def evaluate(script, callback):
        result = engine.evaluate(script)
        assert not result.isError(), result.toString()
        callback(result.toString())

    widget = VariablesPane(evaluate)
    widget.show()
    widget.refresh()
    app.processEvents()
    yield widget, engine.evaluate
    widget.close()
    app.processEvents()


def test_tree(pane):
    w, js = pane
    assert "no variables yet" in w.status.text()
    js("root.player={money:250};root.a=['<b>Hi</b><script>alert(1)</script>',true]")
    w.refresh()
    assert w.model.item(0, 1).text() == "1 entry"
    assert w.model.item(1, 1).text() == "2 entries"
    assert [w.model.item(0).child(0, i).text() for i in range(3)] == [
        "money",
        "250",
        "number",
    ]
    html = w.model.item(1).child(0, 1)
    assert html.text() == "<b>Hi</b><script>alert(1)</script>" and not html.toolTip()
    js("root.big='x'.repeat(10001)")
    w.refresh()
    assert "list is incomplete" in w.status.text()
    assert not w.model.item(2, 1).isEditable()


def settle(w):
    # Qt closes the field later, and the pane shows new values only after that.
    for _ in range(1000):
        QTest.qWait(5)
        if w.editor is None and not w.pending:
            return
    raise AssertionError("the edited field stays open")


def edit(w, row, text, escape=False):
    w.tree.edit(w.model.index(row, 1))
    field = w.tree.findChild(QLineEdit)
    field.setText(text)
    QTest.keyClick(field, Qt.Key.Key_Escape if escape else Qt.Key.Key_Return)
    settle(w)


def test_edit(pane):
    w, js = pane
    js("root.n=1;root.t='hi';root.b=false")
    w.refresh()
    edit(w, 0, "3.5")
    assert js("root.n").toNumber() == 3.5 and w.model.item(0, 1).text() == "3.5"
    edit(w, 1, "abc", True)
    assert js("root.t").toString() == "hi"
    edit(w, 1, "7")
    assert js("root.t==='7'").toBool()
    edit(w, 0, "invalid")
    assert "finite" in w.status.text() and js("root.n").toNumber() == 3.5
    w.tree.edit(w.model.index(2, 1))
    combo = w.tree.findChild(QComboBox)
    combo.setCurrentIndex(1)
    combo.activated.emit(1)
    settle(w)
    assert js("root.b").toBool()
    js("delete root.n")
    edit(w, 0, "10")
    assert "changed" in w.status.text() and js("root.n").isUndefined()


def test_search(pane):
    w, js = pane
    js("root.a={x:1};root.b={y:2}")
    w.refresh()
    w.tree.expand(w.items[("a",)].index())
    w.search.setText("$B.Y")
    assert w.expanded() == {("b",)}
    w.search.setText("absent")
    assert "No variable matches" in w.status.text()
    w.search.clear()
    assert w.expanded() == {("a",)}


def test_refresh(pane):
    w, js = pane
    js("root.a=Array(100).fill(0)")
    w.refresh()
    w.tree.expandAll()
    w.tree.setCurrentIndex(w.items["a", "50"].index())
    w.tree.scrollTo(w.items["a", "45"].index(), w.tree.ScrollHint.PositionAtTop)
    scroll = w.tree.verticalScrollBar().value()
    js("root.b=2")
    w.refresh()
    assert w.expanded() == {("a",)} and w.tree.currentIndex().data() == "50"
    assert w.tree.verticalScrollBar().value() == scroll > 0
    w.tree.edit(w.model.index(1, 1))
    field = w.tree.findChild(QLineEdit)
    field.setText("123")
    js("root.b=3;root.c=4")
    w.refresh()
    assert field.text() == "123" and field.isVisible()
    QTest.keyClick(field, Qt.Key.Key_Escape)
    QTest.qWait(10)
    assert w.model.rowCount() == 3 and w.model.item(1, 1).text() == "3"
    name = w.model.item(1)
    js("root.b=5")
    QTest.qWait(1200)
    assert name is w.model.item(1) and w.model.item(1, 1).text() == "5"
    w.hide()
    w.evaluate = lambda *_: pytest.fail("hidden")
    w.refresh()
    assert not w.timer.isActive()


def test_wait(pane):
    w, js = pane
    w.set_ready(False)
    assert w.status.text() == "Waiting for the game…" and not w.timer.isActive()
    assert w.hint.parent() == w and w.hint.isVisible()
    js("root.a=1")
    w.set_ready(True)
    assert w.model.rowCount() == 1
    w.close_button.click()
    assert w.isHidden()


def test_tab_edit_survives_refresh(pane):
    w, js = pane
    js("root.a=1;root.b=2;root.c=3")
    w.refresh()
    w.tree.setCurrentIndex(w.model.index(0, 1))
    w.tree.edit(w.model.index(0, 1))
    field = w.tree.findChild(QLineEdit)
    field.setText("9")
    QTest.keyClick(field, Qt.Key.Key_Tab)
    field = w.editor
    assert isinstance(field, QLineEdit) and js("root.a").toNumber() == 9
    field.setText("typed")
    js("root.b=77")
    w.refresh()
    QTest.qWait(5)
    assert field is w.editor and field.text() == "typed"


def test_unchanged_edit_keeps_game_value(pane):
    w, js = pane
    js("root.a=1;root.b=false")
    w.refresh()
    w.tree.edit(w.model.index(0, 1))
    js("root.a=5")
    QTest.keyClick(w.tree.findChild(QLineEdit), Qt.Key.Key_Return)
    settle(w)
    assert js("root.a").toNumber() == 5
    w.tree.edit(w.model.index(1, 1))
    js("root.b=true")
    w.tree.findChild(QComboBox).activated.emit(0)
    settle(w)
    assert js("root.b").toBool()


def test_line_breaks_keep_rows_low(pane):
    w, js = pane
    js("root.a='x\\n'.repeat(200);root.b=1")
    w.refresh()
    assert "\n" not in w.model.item(0, 1).text()
    assert not w.model.item(0, 1).isEditable()
    row = w.tree.visualRect(w.model.index(0, 0)).height()
    assert row < 4 * w.fontMetrics().height()


def test_search_keeps_collapsed_entries(pane):
    w, js = pane
    js("root.a={m1:1};root.b={m2:2}")
    w.refresh()
    w.search.setText("m")
    assert w.expanded() == {("a",), ("b",)}
    w.tree.collapse(w.items[("a",)].index())
    js("root.a.m1=3")
    w.refresh()
    assert w.expanded() == {("b",)}
    js("root.c={m3:3}")
    w.refresh()
    assert w.expanded() == {("b",), ("c",)}
    w.search.setText("entry")
    assert "No variable matches" in w.status.text()


def test_page_load_keeps_expanded_entries(pane):
    w, js = pane
    js("root.a={x:1}")
    w.refresh()
    w.tree.expand(w.items[("a",)].index())
    w.set_ready(False)
    assert w.model.rowCount() == 0
    w.set_ready(True)
    assert w.expanded() == {("a",)}


def test_scroll_stays_when_top_row_is_removed(pane):
    w, js = pane
    js("for(var i=0;i<200;i++)root['v'+i]=i")
    w.refresh()
    w.tree.verticalScrollBar().setValue(100)
    top = w.tree.indexAt(w.tree.viewport().rect().topLeft()).data()
    js(f"delete root.{top}")
    w.refresh()
    assert w.tree.verticalScrollBar().value() == 100
