"""SPEC 3.4 helpers; the live server is checked by hand (docs/DEVELOPMENT.md)."""

import json
from pathlib import Path

from hermetic.explore import explore_out, notebook_id, ws_url


def test_ws_url_keeps_token_and_host():
    url = ws_url("http://localhost:27181?access_token=abc-DEF_1")
    assert url.startswith("ws://localhost:27181/ws?session_id=s_")
    assert url.endswith("&access_token=abc-DEF_1")


def test_notebook_id_matches_path_and_port(tmp_path: Path):
    nb = tmp_path / "notebook.py"
    listing = json.dumps(
        {
            "notebooks": [
                {"id": "nb-other", "path": str(nb), "url": "http://127.0.0.1:2718"},
                {"id": "nb-mine", "path": str(nb), "url": "http://127.0.0.1:27181"},
            ]
        }
    )
    assert notebook_id(listing, nb, 27181) == "nb-mine"
    assert notebook_id(listing, nb, 9999) is None


def test_explore_out_is_outside_repo():
    assert explore_out("Q0001").parts[-3:] == ("hermetic", "Q0001", "explore")


def test_explore_stop_and_status(initialised, tmp_path, monkeypatch):
    """SPEC 3.4: --stop ends the explore process and reports the saved cells; --status shows it."""
    import os
    import subprocess
    import sys
    import threading

    from click.testing import CliRunner

    from hermetic import explore, git
    from hermetic.cli import main
    from hermetic.new import new

    monkeypatch.setattr(explore.tempfile, "gettempdir", lambda: str(tmp_path / "tmp"))
    new(initialised, [], "q", "c")
    (tmp_path / "tmp/hermetic/Q0001").mkdir(parents=True)
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    threading.Thread(target=proc.wait, daemon=True).start()  # reap it once it is killed
    notebook = initialised / ".hermetic/workspaces/Q0001/notebook.py"
    explore.write_server("Q0001", {
        "url": "http://localhost:1?access_token=t", "notebook_id": "nb-1", "pid": proc.pid,
        "notebook": str(notebook), "git_common_dir": str(git.common_dir(initialised)),
    })  # fmt: skip

    old = os.getcwd()
    os.chdir(initialised)
    try:
        runner = CliRunner()
        env = {"HERMETIC_QUESTION": ""}
        status = runner.invoke(main, ["explore", "Q0001", "--status"], env=env)
        assert "Notebook:   nb-1" in status.output and f"PID:        {proc.pid}" in status.output
        stopped = runner.invoke(main, ["explore", "Q0001", "--stop"], env=env)
        assert stopped.exit_code == 0, stopped.output
        assert stopped.output == f"Stopped. Notebook saved: 2 cells in {notebook}.\n"
        assert proc.poll() is not None
        again = runner.invoke(main, ["explore", "Q0001", "--status"], env=env)
        assert again.output == "No explore server is running for Q0001.\n"
    finally:
        os.chdir(old)
