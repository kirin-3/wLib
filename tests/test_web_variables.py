# SPDX-License-Identifier: GPL-3.0-or-later
import json

import pytest
from PyQt6.QtQml import QJSEngine
from PyQt6.QtWidgets import QApplication

from core import web_variables as v


@pytest.fixture
def js():
    app = QApplication.instance() or QApplication(["test", "-platform", "offscreen"])
    engine = QJSEngine()

    def run(script):
        result = engine.evaluate(script)
        assert not result.isError(), result.toString()
        return result.toString()

    run("var window={}, root={};")
    yield run
    assert app


@pytest.fixture
def game(js):
    js("window.SugarCube={State:{variables:root}}")
    return js


def test_missing(js):
    assert js(v.DETECT) == "false"
    assert js(v.snapshot_script()) == "null"


def test_snapshot(game):
    assert game(v.DETECT) == "true"
    game("""var calls=0, item={money:250};
    root={player:item, other:item, stats:[NaN], m:new Map([['x',item]]),
    s:new Set([1]), d:new Date(), c:new (class {constructor(){this.x=1}})(),
    get computed(){calls++;return 1}, multi:'a\\nb', n:null, u:undefined, f:function(){}};
    root.self=root;window.SugarCube.State.variables=root""")
    h, cut, rows = json.loads(game(v.snapshot_script()))
    assert not cut
    nodes = {r[0]: r for r in rows}
    assert (
        nodes["player"][4]
        == nodes["other"][4]
        == [["money", "number", "250", False, []]]
    )
    assert nodes["stats"][4][0][2] == "NaN"
    for key, kind in [("m", "Map"), ("s", "Set"), ("c", "class")]:
        assert nodes[key][1] == kind and nodes[key][4][0][3]
    assert nodes["m"][4][0][4][0][3]
    for key, kind in [
        ("d", "date"),
        ("computed", "accessor"),
        ("self", "circular"),
        ("multi", "text"),
        ("n", "null"),
        ("u", "undefined"),
        ("f", "function"),
    ]:
        assert nodes[key][1] == kind and nodes[key][3]
    assert json.loads(game(v.snapshot_script(h))) == "unchanged"
    assert game("calls") == "0"


@pytest.mark.parametrize(
    "expr",
    [
        "'x'.repeat(10001)",
        "Array(50001).fill(0)",
        "Array(33).fill(1).reduce((x)=>[x],0)",
    ],
)
def test_limits(game, expr):
    game("root.x=" + expr)
    _, cut, rows = json.loads(game(v.snapshot_script()))
    assert cut and rows[0][3]
    assert len(rows[0][2]) <= 10000 and len(rows[0][4]) < 50000


@pytest.mark.parametrize(
    "path,kind,value",
    [
        (("n",), "number", -3.5),
        (("a", "1"), "text", "7"),
        (("flag",), "boolean", True),
        (('é"雪',), "text", '"\n☀'),
    ],
)
def test_write(game, path, kind, value):
    game("""Object.assign(root,{n:5,a:[1,"5"],flag:false,'é"雪':'old'})""")
    assert json.loads(game(v.write_script(path, kind, value))) == [value]
    assert (
        json.loads(
            game(
                "JSON.stringify(root"
                + "".join("[" + json.dumps(k) + "]" for k in path)
                + ")"
            )
        )
        == value
    )
    assert game("root.a.length") == "2"


@pytest.mark.parametrize(
    "path",
    [
        ("missing",),
        ("n",),
        ("__proto__", "x"),
        ("locked", "x"),
        ("c", "x"),
        ("a", "1"),
        ("s",),
        ("get",),
    ],
)
def test_refuse(game, path):
    game("""var calls=0;Object.assign(root,{a:[0],n:'5',s:'two\\nlines',c:new (class {constructor(){this.x=1}})()});
    Object.defineProperty(root,'locked',{value:{x:1}});
    Object.defineProperty(root,'get',{get(){calls++;return 1}});
    Object.prototype.x=2""")
    before = game("JSON.stringify(root)")
    assert game(v.write_script(path, "number", 10)) == "null"
    assert game("JSON.stringify(root)") == before
    assert game("calls===0 && root.locked.x===1 && Object.prototype.x===2") == "true"


@pytest.mark.parametrize(
    "reply",
    [
        None,
        42,
        "{",
        "[]",
        '["x",false,[[]]]',
        '["x",false,[[3,"text","x",false,[]]]]',
        "[" * 2000,
        " " * (33 * 1024 * 1024),
    ],
)
def test_bad_reply(reply):
    with pytest.raises(ValueError):
        v.parse_snapshot(reply)


def test_cut(monkeypatch):
    item = ["x", "text", "x" * 10001, False, []]
    rows = [item]
    for _ in range(35):
        rows = [["y", "object", "1", True, rows]]
    assert v.parse_snapshot(json.dumps(["x", False, rows])).cut
    monkeypatch.setattr(v, "MAX_NODES", 1)
    snap = v.parse_snapshot(json.dumps(["x", False, [item, item]]))
    assert snap.cut and len(snap.nodes) == 1 and snap.nodes[0].locked
    assert len(snap.nodes[0].value) == 10000


@pytest.mark.parametrize(
    "query", ["NAME", "$inventory[0].Name", "$name", "HoRsE", "inventory[0].name"]
)
def test_filter(game, query):
    game("root.inventory=[{name:'horse',other:1}];root.extra=false")
    snap = v.parse_snapshot(game(v.snapshot_script()))
    tree = v.filter_nodes(snap.nodes, query)
    assert len(tree) == 1
    fields = tree[0].children[0].children
    assert len(fields) == 1 and fields[0].label == "inventory[0].name"
    assert not v.filter_nodes(snap.nodes, "bad")


@pytest.mark.parametrize("value", ["abc", "", "Infinity", "1e400", "NaN"])
def test_bad_number(value):
    with pytest.raises(ValueError):
        v.parse_input("number", value)


@pytest.mark.parametrize(
    "kind,value,result",
    [
        ("number", "-3.5", -3.5),
        ("boolean", "False", False),
        ("boolean", "True", True),
        ("text", " 7 ", " 7 "),
    ],
)
def test_input(kind, value, result):
    assert v.parse_input(kind, value) == result
