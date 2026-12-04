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
