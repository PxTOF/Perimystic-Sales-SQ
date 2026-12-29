"""The real script of the Google Sheet, run in node with small stand-ins for Google, next to the pretend Sheet in Python. Both have to give the
same answers and to write the same cells."""

import csv
import json
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

import pytest

from brain import share

FOLDER = Path(__file__).resolve().parents[1] / "sheet"
sys.path.insert(0, str(FOLDER))
import fake_sheet  # noqa: E402

ONE, TWO = "a" * 32, "b" * 32
SCRIPT = (FOLDER / "AddRows.gs").read_text(encoding="utf-8")
# Google itself, as small as possible: one tab in memory, a lock, and answers that are only text.
STAGE = """
let cells = null, rowsThere = 5, locked = false, busy = false, formats = new Set();
const tab = {
  getLastRow: () => cells.length, getMaxRows: () => rowsThere, insertRowsAfter: (_, n) => { rowsThere += n; },
  getRange: (row, col, height, width) => ({
    getValues: () => cells.slice(row - 1, row - 1 + height).map(r => r.slice(col - 1, col - 1 + width)),
    setNumberFormat(f) { formats.add(f); return this; },
    setValues(lines) {
      if (row - 1 + height > rowsThere) throw new Error('outside');
      if (lines.length !== height || lines.some(l => l.length !== width)) throw new Error('size');
      if (height > 1 && !locked) throw new Error('no lock');
      lines.forEach((l, i) => { cells[row - 1 + i] = l; });
    },
  }),
};
const SpreadsheetApp = { flush() {}, getActiveSpreadsheet: () => ({ getSheetByName: () => cells && tab, insertSheet: () => { cells = []; return tab; } }) };
const LockService = { getScriptLock: () => ({ tryLock: () => busy ? false : (locked = true), releaseLock: () => { locked = false; } }) };
const ContentService = { MimeType: { JSON: 'json' }, createTextOutput: text => ({ text, setMimeType() { return this; } }) };
const Utilities = {}, CacheService = {};
"""
PLAY = """
const given = JSON.parse(require('fs').readFileSync(0, 'utf8'));
if (given.most) { MOST_A_DAY = given.most[0]; MOST_IN_ALL = given.most[1]; }
const said = given.bodies.map(b => doPost(b === null ? undefined : { postData: { contents: b } }).text);
busy = true;
const waits = doPost({ postData: { contents: given.bodies[0] } }).text;
console.log(JSON.stringify({ said, waits, get: doGet({ parameter: { sheet: 'rows' } }).text, cells, formats: [...formats], locked }));
"""


def row(n=1, install=ONE, kind="client", **cells):
    return dict.fromkeys(share.COLUMNS, "") | {
        "id": f"{install}:{kind}:{n}", "at": "2030-01-07T10:00:00Z", "kind": kind, "install": install, "name": "Robin Sample",
        "email": "robin@example.com", "brand": "Paper Boat Films", "version": "1.0.0", "client": "Clay & Moon", "client_email": "mira@claymoon.example.com",
    } | cells  # fmt: skip


def body(*rows, v=1):
    return json.dumps({"v": v, "rows": list(rows)}, ensure_ascii=False)


SMILE = "\U0001f600"
GOOD = [
    body(row(1), row(2, client='=IMPORTXML("https://example.com")', client_phone="+34 600 000 000"), row(3, client="@home", brand="-1", name="+x")),
    body(row(1)),  # came already
    body(row(4), row(4)),
    body(row(5, client="'quoted"), row(6, client=SMILE * 60), row(7, client="\u00e9" * 120), row(8, kind="run", ok="1", detail="Scout")),
    body(*[row(n) for n in range(100, 150)]),
]
BAD_ROWS = [
    body(row(20), row(21, install=TWO), row(22, kind="spy"), row(23) | {"more": ""}, {}, None, [], "x", 5),
    body({k: v for k, v in row(24).items() if k != "ok"}),
    body(row(25, ok="2"), row(26, minutes="-1"), row(27, minutes="12345"), row(28, at="today"), row(29, client_phone="call me")),
    body(row(30, client=SMILE * 61), row(31, client="x" * 121), row(32, client="a\nb"), row(33, client=7), row(34, detail=None)),
    body(row(35) | {"id": "x"}, row(36) | {"id": f"{ONE}:client:"}, row(37) | {"id": f"{ONE}:client:a b"}, row(38) | {"id": f"{TWO}:client:38"}),
    body(row(39) | {"install": "A" * 32, "id": f"{'A' * 32}:client:1"}, row(40, at="2030-01-07T10:00:00Z\n"), row(41, minutes="\u0663")),
]
BAD_BODIES = [
    "", "x", "[]", "{}", "null", "5", body(), body(row(50), v=2), body(row(50), v="1"), body(row(50), v=True), '{"v":1,"rows":{}}', '{"v":1,"rows":"all"}',
    body(*[row(n) for n in range(200, 251)]), body(row(51)) + " " * 120_000, '{"v":1,"rows":[NaN]}', '{"v":1,"rows":' + "[" * 5000, None,
    '{"v":1,"read":"rows"}', "action=read&sheet=rows",
]  # fmt: skip


def node(bodies, most=None):
    program = shutil.which("node")
    if not program:
        pytest.skip("node is not on this Mac")
    done = subprocess.run([program, "-e", STAGE + SCRIPT + PLAY], input=json.dumps({"bodies": bodies, "most": most}), capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def cells(file):
    with file.open(encoding="utf-8", newline="") as lines:
        return list(csv.reader(lines))


def test_the_script_and_the_pretend_sheet_do_the_same(tmp_path):
    bodies = GOOD + BAD_ROWS + BAD_BODIES
    real, fake = node(bodies), fake_sheet.Sheet(tmp_path / "rows.csv")
    said = [fake.take(b or "") for b in bodies]
    assert [json.loads(s) for s in real["said"]] == said
    assert said[:5] == [{"ok": True, "saved": n, "refused": 0} for n in (3, 1, 2, 4, 50)]
    assert [(s["saved"], s["refused"]) for s in said[5:11]] == [(1, 8), (0, 1), (0, 5), (0, 5), (0, 4), (0, 3)]
    assert all(s == {"ok": False, "why": "body"} for s in said[11:])
    ours = cells(tmp_path / "rows.csv")
    assert [r[1:] for r in real["cells"]] == [r[1:] for r in ours] and ours[0] == ["got", *share.COLUMNS]
    assert len(ours) == 1 + 3 + 1 + 4 + 50 + 1
    assert real["formats"] == ["@"] and real["locked"] is False
    assert json.loads(real["waits"]) == {"ok": False, "why": "busy"}
    assert real["get"] == fake_sheet.NOTHING


def test_no_cell_is_a_formula(tmp_path):
    fake = fake_sheet.Sheet(tmp_path / "rows.csv")
    fake.take(GOOD[0])
    for r in (cells(tmp_path / "rows.csv"), node(GOOD[:1])["cells"]):
        assert not [c for line in r for c in line if c[:1] in tuple("=+-@\t")]
        assert r[2][11] == "'=IMPORTXML(\"https://example.com\")" and r[2][13] == "'+34 600 000 000"


def test_no_answer_holds_a_cell():
    real = node(GOOD + BAD_ROWS + BAD_BODIES)
    for said in [*real["said"], real["waits"], real["get"]]:
        assert not any(word in said for word in ("Robin", "example.com", "Clay", ONE, "client"))
        assert said == fake_sheet.NOTHING or set(json.loads(said)) in ({"ok", "saved", "refused"}, {"ok", "why"})


def test_the_sheet_can_be_full(tmp_path, monkeypatch):
    bodies = [body(row(1), row(2)), body(row(3), row(4)), body(row(1), row(5)), body(row(1, install=TWO), row(2, install=TWO))]
    full, ok = {"ok": False, "why": "full"}, {"ok": True, "saved": 2, "refused": 0}
    for most, wanted in (((3, 100), [ok, full, ok, ok]), ((100, 3), [ok, full, ok, full])):
        monkeypatch.setattr(fake_sheet, "MOST_A_DAY", most[0])
        monkeypatch.setattr(fake_sheet, "MOST_IN_ALL", most[1])
        fake = fake_sheet.Sheet(tmp_path / f"{most[0]}.csv")
        assert [fake.take(b) for b in bodies] == wanted == [json.loads(s) for s in node(bodies, most)["said"]]


def test_the_lists_are_the_same_everywhere():
    assert fake_sheet.COLUMNS == share.COLUMNS and fake_sheet.KINDS == share.KINDS
    script = SCRIPT.split("var COLUMNS = ")[1].split(";")[0].replace("'", '"')
    assert dict(json.loads(script)) == share.COLUMNS
    assert json.loads(SCRIPT.split("var KINDS = ")[1].split(";")[0].replace("'", '"')) == list(share.KINDS)
    for name in ("MOST_LETTERS", "MOST_ROWS", "MOST_A_DAY", "MOST_IN_ALL", "LOOK_BACK"):
        assert int(SCRIPT.split(f"var {name} = ")[1].split(";")[0]) == getattr(fake_sheet, name), name
    assert share.MOST_AT_ONCE == fake_sheet.MOST_ROWS and share.MOST_LETTERS < fake_sheet.MOST_LETTERS


def test_a_restart_of_the_pretend_sheet_keeps_its_rows(tmp_path):
    fake_sheet.Sheet(tmp_path / "rows.csv").take(GOOD[0])
    again = fake_sheet.Sheet(tmp_path / "rows.csv")
    assert again.take(body(row(1))) == {"ok": True, "saved": 1, "refused": 0}
    assert len(cells(tmp_path / "rows.csv")) == 4


def test_the_program_runs(tmp_path):
    file = tmp_path / "x.csv"
    run = subprocess.Popen([sys.executable, str(FOLDER / "fake_sheet.py"), "--file", str(file), "--port", "0"], stdout=subprocess.PIPE, text=True)
    try:
        at = run.stdout.readline().split(" at ")[1].split()[0]
        assert at.startswith("http://127.0.0.1:")
        with urllib.request.urlopen(at + "?sheet=rows", timeout=10) as got:
            assert got.read().decode() == fake_sheet.NOTHING
        with urllib.request.urlopen(at, data=body(row(1)).encode(), timeout=10) as got:
            assert json.loads(got.read()) == {"ok": True, "saved": 1, "refused": 0}
    finally:
        run.terminate()
        run.wait(10)
        run.stdout.close()
    assert len(cells(file)) == 2 and file.stat().st_mode & 0o777 == 0o600
