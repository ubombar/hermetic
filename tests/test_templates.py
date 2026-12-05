import ast

from hermetic import templates


def test_render_replaces_known_placeholders_once():
    text = "{{QUESTION_ID}} {{QUESTION}} {{OTHER}}"
    out = templates.render(text, {"QUESTION_ID": "Q0001", "QUESTION": "about {{QUESTION_ID}}"})
    assert out == "Q0001 about {{QUESTION_ID}} {{OTHER}}"


def test_claude_md_template_has_placeholders():
    text = templates.claude_md_template()
    for name in ("QUESTION_ID", "QUESTION_TITLE", "PARENTS", "QUESTION_CONTENT"):
        assert "{{" + name + "}}" in text


def test_notebook_is_valid_python_with_question_id():
    source = templates.notebook("Q0042")
    ast.parse(source)
    assert '"Q0042"' in source
    assert "{{" not in source
    assert '"marimo==0.26.1"' in source
    assert 'log_comment": f"{QUESTION}/{RUN}"' in source
