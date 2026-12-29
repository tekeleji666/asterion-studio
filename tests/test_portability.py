import io
import json
import os
import subprocess
import sys
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import pytest
from pydantic import ValidationError

from asterion import Issue, Material, Task, export_task, import_task
from asterion.tasks import MAX_UPLOAD, parse_json


def zipped(entries):
    output = io.BytesIO()
    with ZipFile(output, "w", compression=ZIP_DEFLATED) as archive:
        for name, data in entries:
            archive.writestr(name, data)
    return output.getvalue()


@pytest.mark.parametrize(
    "name,data,title,text",
    [
        ("name.md", "\ufeff# Title\r\n\nlines", "Title", "lines"),
        ("ABC.TXT", "hello\r\nworld", "ABC", "hello\r\nworld"),
        ("data.json", '{"instructions":"text"}', "text", "text"),
    ],
)
def test_plain_and_json(name, data, title, text):
    task = import_task(name, data.encode())
    assert (task.title, task.instructions) == (title, text)
    assert task.mode == "review"
    assert task.limit() == 5


def test_round_trip_with_and_without_files():
    task = Task(
        title="一",
        instructions="标题\n内容",
        format="json",
        mode="direct",
        required=["入"],
        forbidden=["出"],
        json_keys=["a"],
        criteria=["b"],
        min_length=2,
        max_length=120,
        files=[Material(name="甲.txt", text="第一行\n第二行\r\n"), Material(name="x.csv", text="a,1")],
    )
    data = export_task(task)
    assert task.limit() == 1
    with ZipFile(io.BytesIO(data)) as z:
        assert z.namelist() == ["task.json", "files/甲.txt", "files/x.csv"]
        desc = json.loads(z.read("task.json"))
        assert (
            not {"files", "key", "model", "base_url", "data_rules", "confirm_unverified"} & desc.keys()
        )
    assert import_task("x.zip", data) == task
    assert import_task("x.zip", export_task(task, False)) == task.model_copy(update={"files": []})


@pytest.mark.parametrize(
    "patch",
    [
        {"version": True},
        {"version": 2},
        {"rounds": 0},
        {"rounds": "2"},
        {"rounds": True},
        {"criteria": ["k", " k"]},
        {"required": ["  "]},
        {"forbidden": ["x"], "required": ["axb"]},
        {"json_keys": ["x"]},
        {"min_length": 4, "max_length": 2},
        {"criteria": ["a\nb"]},
        {"model": "x"},
        {"base_url": "x"},
        {"key": "x"},
        {"run": "x"},
        {"instructions": " \t "},
        {"instructions": "x" * 30001},
        {"files": [{"name": "x.txt", "text": "x" * 90000}]},
        {"files": [{"name": "x.txt", "text": "x"}, {"name": "X.TXT", "text": "y"}]},
        {"files": [{"name": f"{i}.txt", "text": "x"} for i in range(13)]},
    ],
)
def test_invalid_task_fields(patch):
    with pytest.raises(ValidationError):
        Task.model_validate({"instructions": "x", **patch})


@pytest.mark.parametrize(
    "name",
    [
        "../name.txt",
        "/path.txt",
        "a\\b.txt",
        "AUX.txt",
        ".env",
        "x.py",
        "a\0.txt",
        "a:b.txt",
        "name\u202e.txt",
        "name.txt ",
        "lpt2.csv",
        "x" * 101 + ".md",
    ],
)
def test_portable_names(name):
    with pytest.raises(ValidationError):
        Material(name=name, text="x")


@pytest.mark.parametrize(
    "raw", ["NaN", "Infinity", "1e999", "-Infinity", '{"k":1,"k":2}', r'"\ud800"', "[", "[" * 1500]
)
def test_strict_json(raw):
    with pytest.raises(Issue):
        parse_json(raw)


@pytest.mark.parametrize(
    "name,data",
    [
        ("a.md", b"\0"),
        ("a.md", b""),
        ("a.txt", b"\xff"),
        ("a.xml", b"data"),
        ("a.txt", b"A" * (MAX_UPLOAD + 1)),
        ("a.json", b'{"instructions":"a","instructions":"b"}'),
        ("a.zip", b"bad"),
    ],
)
def test_invalid_input(name, data):
    with pytest.raises(Issue):
        import_task(name, data)


@pytest.mark.parametrize(
    "path",
    ["../x.txt", "files/../x.txt", "files/deep/n.txt", "files/q.exe", "_task.json", "files/hidden.cmd"],
)
def test_invalid_archive_paths(path):
    data = zipped([("task.json", '{"instructions":"x"}'), (path, "extra")])
    with pytest.raises(Issue):
        import_task("a.zip", data)


def test_missing_duplicate_link_and_oversize():
    sym = ZipInfo("files/link.txt")
    sym.external_attr = 0o120777 << 16
    manifest = ("task.json", '{"instructions":"ok"}')
    for rows in [
        [("files/a.txt", "1")],
        [manifest, ("TASK.JSON", "2")],
        [manifest, (sym, "target")],
        [manifest, ("files/a.txt", "a" * (MAX_UPLOAD + 1))],
        [("task.json", '{"instructions":"ok","files":[]}')],
    ]:
        with pytest.raises(Issue):
            import_task("t.zip", zipped(rows))


def test_cli_has_no_model_dependency_and_never_overwrites(tmp_path):
    def cli(*args):
        env = dict(
            os.environ,
            PYTHONUTF8="1",
            ASTERION_HOME=str(tmp_path / "unused"),
            ASTERION_API_KEY="invalid input",
        )
        return subprocess.run(
            [sys.executable, "-m", "asterion", *map(str, args)],
            cwd=Path(__file__).parents[1],
            capture_output=True,
            env=env,
            timeout=15,
            check=False,
        )

    inp = tmp_path / "task.json"
    res = tmp_path / "result.txt"
    package = tmp_path / "out.zip"
    inp.write_bytes(b'{"instructions":"x","required":["y"]}')
    assert cli("check", inp).returncode == 0
    assert cli("pack", inp, package).returncode == 0
    previous = package.read_bytes()
    assert cli("pack", inp, package).returncode == 2
    assert package.read_bytes() == previous
    res.write_bytes(b"x")
    assert cli("evaluate", package, res).returncode == 1
    res.write_bytes(b"y")
    good = cli("evaluate", package, res)
    assert good.returncode == 0 and json.loads(good.stdout)["passed"]
    task = Task(
        instructions="x",
        format="json",
        criteria=["amount", "style"],
        confirm_unverified=True,
        files=[{"name": "s.csv", "text": "n\n0.1\n0.2"}],
        data_rules=[
            {
                "source": "s.csv",
                "criterion": "amount",
                "operation": "sum",
                "column": "n",
                "target": "/n",
            }
        ],
    )
    inp.write_text(task.model_dump_json(), encoding="utf8")
    res.write_bytes(b'{"n":0.4}')
    mismatch = cli("evaluate", inp, res)
    assert mismatch.returncode == 1 and json.loads(mismatch.stdout)["checks"][-1]["expected"] == "0.3"
    res.write_bytes(b'{"n":0.3}')
    correct = cli("evaluate", inp, res)
    assert correct.returncode == 0 and json.loads(correct.stdout)["unchecked"] == ["style"]
    inp.write_text(task.model_dump_json(exclude={"files"}), encoding="utf8")
    assert cli("check", inp).returncode == 2
    assert not (tmp_path / "unused").exists()


def test_cli_can_use_explicit_plugin_without_web_or_key(tmp_path):
    src = tmp_path / "cli_hook.py"
    src.write_text(
        """from asterion import Assessment,Extension,hookimpl
def assess(task,ctx,s):
    return Assessment(checks={"valid":s.isnumeric()},score=int(s) if s.isnumeric() else None)
@hookimpl
def asterion_extensions():
    return [Extension("test","1","T",assess,metric="value",solve=lambda t,c,v: str(len(v)+1))]
""",
        encoding="utf8",
    )
    task = tmp_path / "task.json"
    task.write_text('{"instructions":"x","strategy":"optimize","rounds":2}')
    out = tmp_path / "result.txt"
    out.write_text("9")

    def invoke(*args):
        return subprocess.run(
            [sys.executable, "-m", "asterion", *map(str, args)],
            env=dict(
                os.environ,
                PYTHONPATH=str(tmp_path),
                PYTHONUTF8="1",
                ASTERION_HOME=str(tmp_path / "unused"),
            ),
            cwd=Path(__file__).parents[1],
            timeout=15,
            check=False,
            capture_output=True,
        )

    got = invoke("solve", task, "--plugin", "cli_hook")
    assert got.returncode == 0 and json.loads(got.stdout)["best"]["output"] == "2"
    check = invoke("evaluate", task, out, "--plugin", "cli_hook", "--extension", "test@1")
    assert check.returncode == 0 and json.loads(check.stdout)["metric"]["value"] == 9
    assert invoke("solve", task, "--plugin", "cli_hook", "--extension", "test@2").returncode == 2
    assert not (tmp_path / "unused").exists()


def test_checked_in_schema_and_blank_template():
    root = Path(__file__).parents[1] / "docs"
    schema = json.loads((root / "task.schema.json").read_text(encoding="utf8"))
    assert schema == Task.model_json_schema()
    template = json.loads((root / "task.template.json").read_text(encoding="utf8"))
    template["instructions"] = "x"
    assert Task.model_validate(template) == Task(instructions="x", strategy="adaptive", rounds=8)
    # Existing manifests which omit a policy retain their original request budget.
    legacy = Task.model_validate({"instructions": "x"})
    assert legacy.strategy == "first" and legacy.rounds == 2 and legacy.limit() == 5
