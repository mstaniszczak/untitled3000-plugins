"""OCP CAD Preview inside the real editor (plugin API 1.3), with a real web view: the 3D page
loads three-cad-viewer under the editor's Content Security Policy, gets a WebGL 2 context (or
shows why not), renders a recorded model (``tests/ocp_cad_preview/data/sample_model.json``,
a plate and a pin), and picks round-trip — an object (its show_object line) and a face (the
backend's ``pick``, the info panel with the selector hints). An error greys the model out
and becomes a diagnostic (Problems pane); a Python tab without cadquery / build123d gets no
3D preview (the content condition); a write by another program to a module the script
imported runs it again; a screenshot comes as a blob.

The backend is an in-process stand-in that answers like ``backend/server.py`` (no CadQuery
needed). With ``U3K_TEST_CAD_PYTHON`` (a Python with CadQuery) also the real backend and
*CAD: Debug Script* under the editor's debugger (debugpy): a stop shows the shapes. Run from
an editor checkout with API 1.3 (editor 0.5.0); older editors skip it."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from conftest import pump
from untitled3000 import api

pytestmark = pytest.mark.skipif(
    not hasattr(api.PluginContext, "watch"),
    reason="ocp_cad_preview 0.2 needs plugin API 1.3 (editor 0.5.0)",
)

# Editors before 0.6.0 (plugin API 1.4) cannot tell whether a folder is trusted: the plugin
# runs nothing on its own there. The editor 0.6.0 fixtures trust the tests' tmp_path.
TRUST = hasattr(api.PluginContext, "is_trusted")
# the tests that hold on an editor without trust; the others need the automatic run
WITHOUT_TRUST = {"test_without_editor_trust_nothing_runs_on_its_own"}

REPO = Path(__file__).resolve().parent.parent
PLUGIN_SRC = REPO / "ocp_cad_preview"
SAMPLE = REPO / "tests" / "ocp_cad_preview" / "data" / "sample_model.json"
MODULE = "u3k_plugins.ocp_cad_preview.main"
TIMEOUT = 60
SCRIPT = """import cadquery as cq

plate = cq.Workplane("XY").box(20, 10, 4).faces(">Z").workplane().hole(4)
pin = cq.Workplane("XY").cylinder(8, 1.5).translate((7, 0, 6))
show_object(plate, name="plate")
show_object(pin, name="pin")
"""


class StandInBackend:
    """Answers like the plugin's backend: ``run`` with the recorded model (or an error when
    the script contains ``raise``), ``pick`` with a face and its hints."""

    def __init__(self, script: Path) -> None:
        self.script = script
        self.model = json.loads(SAMPLE.read_text(encoding="utf-8"))
        self.requests: list[tuple[str, Any]] = []
        self.runs = 0
        self.state = "ready"
        self.name = "main"
        self.imports: list[str] = []  # the "project modules" a run reports

    def local_path(self, remote: str) -> Path | None:
        return Path(remote)

    def remote_path(self, local: str | Path) -> str | None:
        return str(local)

    def objects(self) -> list[dict[str, Any]]:
        return [
            {
                "path": "/Group/plate",
                "name": "plate",
                "parent": None,
                "kind": "cadquery.Workplane",
                "file": str(self.script),
                "line": 5,
                "color": "#e8b024",
                "alpha": 1.0,
                "edge_color": "#707070",
                "debug": False,
                "children": [],
            },
            {
                "path": "/Group/pin",
                "name": "pin",
                "parent": None,
                "kind": "cadquery.Workplane",
                "file": str(self.script),
                "line": 6,
                "color": "#5b9bd5",
                "alpha": 1.0,
                "edge_color": "#707070",
                "debug": False,
                "children": [],
            },
        ]

    async def request(
        self,
        method: str,
        params: Any = None,
        *,
        timeout: Any = None,
        on_progress: Callable[[Any], None] | None = None,
    ) -> Any:
        self.requests.append((method, params))
        if method == "run":
            self.runs += 1
            if on_progress is not None:
                on_progress({"log": {"time": time.time(), "level": "stdout", "message": "hi"}})
            if "raise" in params["text"]:
                return {
                    "run": self.runs,
                    "status": "error",
                    "library": "cadquery",
                    "model": None,
                    "objects": [],
                    "variables": [],
                    "log": [],
                    "duration_ms": 5,
                    "error": {
                        "type": "ValueError",
                        "message": "boom",
                        "frames": [
                            {"file": params["file"], "line": 3, "name": "<module>", "text": "raise"}
                        ],
                    },
                }
            return {
                "run": self.runs,
                "status": "ok",
                "library": "cadquery",
                "model": self.model,
                "objects": self.objects(),
                "variables": [
                    {"name": "plate", "type": "Workplane", "value": "<plate>", "cad": True}
                ],
                "error": None,
                "log": [{"time": time.time(), "level": "stdout", "message": "hi"}],
                "duration_ms": 12,
                "imports": list(self.imports),
            }
        if method == "pick":
            return {
                "items": [
                    {
                        "path": "/Group/plate",
                        "kind": "face",
                        "index": 6,
                        "geom_type": "PLANE",
                        "center": [0.0, 0.0, 2.0],
                        "normal": [0.0, 0.0, 1.0],
                        "size": 186.43,
                        "bbox": {"min": [-10, -5, 2], "max": [10, 5, 2]},
                    }
                ],
                "hints": [{"code": '.faces(">Z")', "library": "cadquery", "count": 1}],
                "index_form": ".faces()[6]",
            }
        return {}

    def notify(self, method: str, params: Any = None) -> None: ...

    def on_notification(self, method: str, fn: Any) -> api.Disposable:
        return api.Disposable()

    def on_state(self, fn: Any) -> api.Disposable:
        return api.Disposable()

    def cancel_all(self) -> None: ...

    async def stop(self) -> None: ...

    def methods(self) -> list[str]:
        return [m for m, _ in self.requests]


@pytest.fixture(autouse=True)
def _needs_trust(request: pytest.FixtureRequest) -> None:
    if (request.node.originalname in WITHOUT_TRUST) == TRUST:
        pytest.skip(
            "runs only on an editor with trust (0.6.0): the file runs on its own"
            if not TRUST
            else "the editor has trust (0.6.0): tested by the other tests"
        )


@pytest.fixture
def cad_home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    data = home / "data"
    (data / "plugins").mkdir(parents=True)
    shutil.copytree(
        PLUGIN_SRC,
        data / "plugins" / "ocp_cad_preview",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    (data / "plugins.json").write_text(json.dumps({"ocp_cad_preview": {"enabled": True}}))
    return home


@pytest.fixture
def frame(cad_home: Path, u3k: Any) -> Iterator[Any]:
    host = u3k.app.plugins
    host.start(defer=False)
    rec = host.records["ocp_cad_preview"]
    assert rec.state in ("inactive", "active"), rec.error
    yield u3k
    host.shutdown()
    for mod in [m for m in sys.modules if m.startswith("u3k_plugins")]:
        del sys.modules[mod]


def plugin() -> Any:
    module = sys.modules.get(MODULE)
    return module.PLUGIN if module is not None else None


def open_script(frame: Any, path: Path, text: str) -> tuple[Any, StandInBackend]:
    path.write_text(text, encoding="utf-8")
    frame.open_file(path)
    assert pump(lambda: frame.find_view(path.resolve()) is not None, timeout=TIMEOUT)
    view = frame.find_view(path.resolve())
    assert pump(lambda: plugin() is not None, timeout=TIMEOUT)
    backend = StandInBackend(path.resolve())

    def use(tab: Any) -> StandInBackend:
        tab.backend = backend
        return backend

    plugin().backend = use
    return view, backend


def show_preview(frame: Any, view: Any) -> Any:
    assert frame.run_command("cad.show_preview")
    assert pump(lambda: view.buffer.id in plugin().tabs, timeout=TIMEOUT)
    tab = plugin().tabs[view.buffer.id]
    assert pump(lambda: tab.page is not None, timeout=TIMEOUT)
    assert pump(lambda: bool(tab.page_info), timeout=TIMEOUT), "the page never said hello"
    return tab


def probe(tab: Any) -> dict[str, Any]:
    tab.probe = {}
    tab.page.post({"kind": "probe"})
    assert pump(lambda: bool(tab.probe), timeout=TIMEOUT)
    return tab.probe


def test_the_page_loads_three_cad_viewer_and_renders_a_model(frame: Any, tmp_path: Path) -> None:
    view, backend = open_script(frame, tmp_path / "part.py", SCRIPT)
    tab = show_preview(frame, view)
    info = tab.page_info
    assert info.get("error") is None, info
    assert info.get("version") == "5.2.1"
    if info.get("webgl2") is False:
        page = probe(tab)
        assert "WebGL 2" in (page.get("notice") or "")
        pytest.skip("no WebGL 2 in this web view: the page shows the fallback message")
    assert info["webgl2"] is True
    assert pump(lambda: bool(tab.rendered), timeout=TIMEOUT), (
        backend.methods(),
        tab.state.status,
        tab.state.message,
        list(tab.state.log),
        probe(tab),
    )
    assert tab.rendered.get("ok") is True, tab.rendered
    assert backend.methods() == ["run"]
    page = probe(tab)
    assert page["viewer"]["rendered"] is True
    assert page["viewer"]["leaves"] == 2  # the plate and the pin in the viewer's tree
    assert page["viewer"]["canvas"] and page["viewer"]["canvas"][0] > 0
    assert page["notice"] is None and page["stale"] is False
    assert [o["name"] for o in tab.state.objects] == ["plate", "pin"]


def test_without_editor_trust_nothing_runs_on_its_own(frame: Any, tmp_path: Path) -> None:
    view, backend = open_script(frame, tmp_path / "part.py", SCRIPT)
    tab = show_preview(frame, view)
    assert pump(
        lambda: any("outside a trusted folder" in str(e) for e in tab.state.log), timeout=TIMEOUT
    ), list(tab.state.log)
    assert backend.methods() == []
    assert frame.run_command("cad.run")  # CAD: Run runs the file once
    assert pump(lambda: backend.methods() == ["run"], timeout=TIMEOUT), backend.methods()


def test_picks_round_trip(frame: Any, tmp_path: Path) -> None:
    view, backend = open_script(frame, tmp_path / "pick.py", SCRIPT)
    tab = show_preview(frame, view)
    if tab.page_info.get("webgl2") is False:
        pytest.skip("no WebGL 2 in this web view")
    assert pump(lambda: tab.rendered.get("ok") is True, timeout=TIMEOUT)
    # an object, as a click in the viewer's tree: selected, the caret on its show_object line
    tab.page.post({"kind": "probe_pick", "path": "/Group/pin"})
    assert pump(lambda: tab.state.selected == "/Group/pin", timeout=TIMEOUT)
    assert view.LineFromPosition(view.GetCurrentPos()) == 5  # 0-based: show_object(pin…)
    assert "pick" not in backend.methods()
    # a face, as a double click: the backend identifies it, the page shows the hints
    tab.page.post(
        {"kind": "probe_pick", "path": "/Group/plate", "component": "/Group/plate/faces/faces_6"}
    )
    assert pump(lambda: "pick" in backend.methods(), timeout=TIMEOUT)
    params = dict(backend.requests)["pick"]
    assert params["picks"] == [{"path": "/Group/plate", "component": "/Group/plate/faces/faces_6"}]

    def shown() -> bool:
        return '.faces(">Z")' in (probe(tab).get("info") or "")

    assert pump(shown, timeout=TIMEOUT), probe(tab)
    text = probe(tab)["info"]
    assert "PLANE" in text and "fragile" in text and ".faces()[6]" in text


def test_an_error_greys_the_model_and_is_a_problem(frame: Any, tmp_path: Path) -> None:
    view, backend = open_script(frame, tmp_path / "err.py", SCRIPT)
    tab = show_preview(frame, view)
    if tab.page_info.get("webgl2") is False:
        pytest.skip("no WebGL 2 in this web view")
    assert pump(lambda: tab.rendered.get("ok") is True, timeout=TIMEOUT)
    view.SetText(SCRIPT.replace("pin = ", "raise ValueError('boom')\npin = ", 1))
    assert frame.run_command("cad.run")
    assert pump(lambda: backend.runs == 2 and not tab.running, timeout=TIMEOUT)
    assert tab.state.status == "error"
    page = probe(tab)
    assert page["stale"] is True  # the plate and the pin stay, greyed out
    assert page["viewer"]["leaves"] == 2
    assert "boom" in (page["notice"] or "")
    # the Problems pane lists it (source "cad"), F8 goes to the line
    pane = frame.problems
    pane.ensure_built()
    assert pump(lambda: any("boom" in r.message for r in pane.rows), timeout=TIMEOUT)
    row = next(r for r in pane.rows if "boom" in r.message)
    assert (row.source, row.code) == ("cad", "ValueError")
    view.GotoPos(0)
    frame.lsp.features.next_problem(view)
    assert view.LineFromPosition(view.GetCurrentPos()) == 2
    # a good run clears it
    view.SetText(SCRIPT)
    assert frame.run_command("cad.run")
    assert pump(lambda: not any("boom" in r.message for r in pane.rows), timeout=TIMEOUT)


def test_a_python_tab_without_cad_imports_gets_no_preview(frame: Any, tmp_path: Path) -> None:
    view, backend = open_script(frame, tmp_path / "plain.py", "print('hello')\n")
    assert frame.run_command("cad.show_preview")
    pump(lambda: False, timeout=1.0)
    tab = plugin().tabs.get(view.buffer.id)
    assert tab is None or tab.page is None  # the provider does not apply here
    assert tab is None or plugin().provider.state(tab.view) is None
    assert backend.methods() == []
    # once it imports cadquery the preview applies (500 ms after the edit)
    view.SetText(SCRIPT)
    assert pump(
        lambda: (
            plugin().tabs.get(view.buffer.id) is None
            or plugin().provider.state(plugin().tabs[view.buffer.id].view) is not None
        ),
        timeout=TIMEOUT,
    )
    tab = show_preview(frame, view)
    assert pump(lambda: backend.runs == 1, timeout=TIMEOUT)


def test_an_outside_write_to_an_imported_module_runs_again(frame: Any, tmp_path: Path) -> None:
    jig = tmp_path / "jig.py"
    jig.write_text("WIDTH = 20\n", encoding="utf-8")
    view, backend = open_script(frame, tmp_path / "auto.py", "import jig\n" + SCRIPT)
    backend.imports = [str(jig)]
    tab = show_preview(frame, view)
    assert pump(lambda: backend.runs == 1 and not tab.running, timeout=TIMEOUT)
    assert pump(lambda: tab.watch is not None, timeout=TIMEOUT)
    assert {Path(p).name for p in tab.watched} == {"auto.py", "jig.py"}
    pump(lambda: False, timeout=1.5)  # the watch starts a moment after the call
    jig.write_text("WIDTH = 30\n", encoding="utf-8")  # another program
    assert pump(lambda: backend.runs == 2, timeout=TIMEOUT), list(tab.state.log)[-3:]
    # the script itself, written by another program while its tab has no changes
    (tmp_path / "auto.py").write_text("import jig\n" + SCRIPT + "# v2\n", encoding="utf-8")
    assert pump(lambda: backend.runs == 3, timeout=TIMEOUT), list(tab.state.log)[-3:]
    assert backend.requests[-1][1]["text"].endswith("# v2\n")
    # the editor's own save runs it once (run_on_save), not twice
    assert pump(lambda: not tab.running, timeout=TIMEOUT)
    view.AppendText("# v3\n")
    assert frame.run_command("file.save")
    assert pump(lambda: backend.runs == 4, timeout=TIMEOUT)
    pump(lambda: False, timeout=1.5)
    assert backend.runs == 4


def test_a_screenshot_comes_as_a_blob(frame: Any, tmp_path: Path) -> None:
    view, _backend = open_script(frame, tmp_path / "shot.py", SCRIPT)
    tab = show_preview(frame, view)
    if tab.page_info.get("webgl2") is False:
        pytest.skip("no WebGL 2 in this web view")
    assert pump(lambda: tab.rendered.get("ok") is True, timeout=TIMEOUT)
    target = tmp_path / "shots" / "view.png"
    cad = plugin()
    cad.screenshots[77] = (tab, target)  # what the save dialog's answer does
    tab.page.post({"kind": "screenshot", "id": 77, "name": "screenshot-77.png"})

    def written() -> bool:
        """The whole PNG is there: the file can exist (empty or partial) before the write ends."""
        try:
            data = target.read_bytes()
        except OSError:
            return False
        return data.startswith(b"\x89PNG\r\n\x1a\n") and data.endswith(b"IEND\xaeB`\x82")

    assert pump(written, timeout=TIMEOUT), list(tab.state.log)[-3:]


def test_the_parameters_pane_runs_with_other_values(frame: Any, tmp_path: Path) -> None:
    text = SCRIPT.replace("box(20, 10, 4)", "box(width, 10, 4)").replace(
        "plate = ", "width = 20.0\nplate = ", 1
    )
    view, backend = open_script(frame, tmp_path / "params.py", text)
    tab = show_preview(frame, view)
    assert pump(lambda: backend.runs == 1 and not tab.running, timeout=TIMEOUT)
    cad = plugin()
    hello: list[Any] = []
    real = cad.pane_message

    def spy(pane: str, msg: Any) -> None:
        if pane == "parameters" and isinstance(msg, dict) and msg.get("kind") == "hello":
            hello.append(msg)
        real(pane, msg)

    cad.pane_message = spy
    surface = cad.panes["parameters"]
    if not surface.visible:
        assert frame.run_command("cad.toggle_parameters")
    # the page loaded and ran its script (it says hello last)
    assert pump(lambda: surface.visible and bool(hello), timeout=TIMEOUT)
    assert [p.name for p in tab.params] == ["width"]
    cad.pane_message("parameters", {"kind": "set", "name": "width", "value": 33})
    assert pump(lambda: backend.runs == 2, timeout=TIMEOUT)
    assert "width = 33.0" in backend.requests[-1][1]["text"]

    def code() -> str:  # the file was written with the platform's line ends
        return view.GetText().replace("\r\n", "\n")

    assert code() == text  # the file is not edited
    cad.pane_message("parameters", {"kind": "write"})
    assert "width = 33.0\n" in code()
    view.Undo()
    assert code() == text  # one undo step


def test_the_panes_follow_the_active_tab(frame: Any, tmp_path: Path) -> None:
    """A tab that is not a CAD script hides the shown CAD panes; the CAD script shows them
    again (ocp_cad_preview.panes_follow_tab)."""
    view, _backend = open_script(frame, tmp_path / "follow.py", SCRIPT)
    show_preview(frame, view)
    cad = plugin()
    objects = cad.panes["objects"]
    if not pump(lambda: objects.visible, timeout=2.0):
        assert frame.run_command("cad.toggle_objects")
    assert pump(lambda: objects.visible, timeout=TIMEOUT)
    notes = tmp_path / "notes.txt"
    notes.write_text("notes\n", encoding="utf-8")
    frame.open_file(notes)
    assert pump(lambda: frame.find_view(notes.resolve()) is not None, timeout=TIMEOUT)
    assert pump(lambda: not objects.visible, timeout=TIMEOUT)
    assert "objects" in cad.memory.hidden
    assert not any(s.visible for s in cad.panes.values())
    frame.focus_view(view)
    assert pump(lambda: objects.visible, timeout=TIMEOUT)
    assert cad.memory.hidden == ()


# -- the real backend (optional): U3K_TEST_CAD_PYTHON = a Python with CadQuery -------------------
CAD_PYTHON = os.environ.get("U3K_TEST_CAD_PYTHON")


def cad_project(frame: Any, tmp_path: Path) -> Path:
    from tests.ui.conftest import wait_project

    root = tmp_path / "proj"
    (root / ".untitled").mkdir(parents=True)
    (root / ".untitled" / "project.json").write_text(json.dumps({"python": CAD_PYTHON}))
    frame.workspace.load(root)
    wait_project(frame)
    return root


@pytest.mark.skipif(not CAD_PYTHON, reason="U3K_TEST_CAD_PYTHON names no Python with CadQuery")
def test_the_real_backend_end_to_end(frame: Any, tmp_path: Path) -> None:
    root = cad_project(frame, tmp_path)
    path = root / "real.py"
    path.write_text(SCRIPT, encoding="utf-8")
    frame.open_file(path)
    assert pump(lambda: frame.find_view(path.resolve()) is not None, timeout=TIMEOUT)
    view = frame.find_view(path.resolve())
    assert pump(lambda: plugin() is not None, timeout=TIMEOUT)
    tab = show_preview(frame, view)
    if tab.page_info.get("webgl2") is False:
        pytest.skip("no WebGL 2 in this web view")
    assert pump(lambda: tab.rendered.get("ok") is True, timeout=180), (
        tab.state.status,
        tab.state.message,
        tab.state.error,
        list(tab.state.log)[-5:],
    )
    assert [o["path"] for o in tab.state.objects] == ["/Group/plate", "/Group/pin"]
    page = probe(tab)
    assert page["viewer"]["leaves"] == 2
    tab.page.post(
        {"kind": "probe_pick", "path": "/Group/plate", "component": "/Group/plate/faces/faces_5"}
    )

    def hints() -> bool:
        return "fragile" in (probe(tab).get("info") or "")

    assert pump(hints, timeout=TIMEOUT), probe(tab)
    print("pick info:", probe(tab)["info"])
    # the inspector: the Workplane's stack as extra shapes under the model's root
    errors: list[str] = []
    plugin().viewer_message = _spy(plugin().viewer_message, errors)
    plugin().inspect(tab, "plate")
    assert pump(lambda: probe(tab)["viewer"]["leaves"] > 2, timeout=TIMEOUT), probe(tab)
    assert errors == []


DEBUG_SCRIPT = """import cadquery as cq

plate = cq.Workplane("XY").box(20, 10, 4)
show_object(plate, name="plate")


def make_pin(height):
    pin = cq.Workplane("XY").cylinder(height, 1.5)
    moved = pin.translate((7, 0, 6))
    return moved


result = make_pin(8)
show_object(result, name="pin")
"""


@pytest.mark.skipif(not CAD_PYTHON, reason="U3K_TEST_CAD_PYTHON names no Python with CadQuery")
@pytest.mark.skipif(
    importlib.util.find_spec("debugpy") is None, reason="the editor's debugpy is missing"
)
def test_a_debug_stop_shows_the_shapes(frame: Any, tmp_path: Path) -> None:
    root = cad_project(frame, tmp_path)
    path = root / "dbg.py"
    path.write_text(DEBUG_SCRIPT, encoding="utf-8")
    frame.open_file(path)
    assert pump(lambda: frame.find_view(path.resolve()) is not None, timeout=TIMEOUT)
    view = frame.find_view(path.resolve())
    assert pump(lambda: plugin() is not None, timeout=TIMEOUT)
    tab = show_preview(frame, view)
    if tab.page_info.get("webgl2") is False:
        pytest.skip("no WebGL 2 in this web view")
    assert pump(lambda: tab.rendered.get("ok") is True, timeout=180), list(tab.state.log)[-5:]
    frame.debug.store.add(str(path.resolve()), 9)  # "return moved" (0-based line 9)
    assert frame.run_command("cad.debug")
    # the stop: the shown plate + the frame's CAD locals pin and moved, tessellated in the
    # debuggee; the Variables pane shows the frame's locals
    assert pump(lambda: str(tab.state.run).startswith("debug:"), timeout=180), (
        tab.state.status,
        list(tab.state.log)[-5:],
    )
    names = {(o["name"], bool(o.get("local"))) for o in tab.state.objects if not o["parent"]}
    assert names == {("plate", False), ("pin", True), ("moved", True)}
    assert tab.debug is not None and tab.debug.place == "dbg.py:10"
    assert pump(lambda: probe(tab)["viewer"]["leaves"] == 3, timeout=TIMEOUT), probe(tab)
    # the Variables rows arrive after the stop (the debuggee sends them): wait for them
    assert pump(
        lambda: {"height", "pin", "moved"} <= {r["name"] for r in tab.state.variables},
        timeout=TIMEOUT,
    ), list(tab.state.variables)
    rows = {r["name"]: r for r in tab.state.variables}
    assert rows["pin"]["cad"] is True and rows["height"]["cad"] is False
    # a pick at the stop is answered by the debugged program
    tab.page.post(
        {"kind": "probe_pick", "path": "/Group/moved", "component": "/Group/moved/faces/faces_0"}
    )
    assert pump(lambda: "fragile" in (probe(tab).get("info") or ""), timeout=TIMEOUT), probe(tab)
    # go on: the session ends, the whole run's objects stay
    assert frame.run_command("debug.continue")
    assert pump(lambda: tab.debug is None, timeout=120)
    assert pump(lambda: tab.state.status == "ok", timeout=TIMEOUT), tab.state.status
    assert [o["name"] for o in tab.state.objects] == ["plate", "pin"]


def _spy(fn: Callable[..., Any], errors: list[str]) -> Callable[..., Any]:
    def spy(tab: Any, msg: dict[str, Any]) -> Any:
        if msg.get("kind") == "page_error":
            errors.append(str(msg.get("message")))
        return fn(tab, msg)

    return spy
