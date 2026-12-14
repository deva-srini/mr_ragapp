"""The solution overview served by the app: only files it links to, links rewritten."""

from pathlib import Path

from answer_engine.overview import Overview


def site(tmp_path: Path) -> Overview:
    (tmp_path / "docs" / "spec").mkdir(parents=True)
    (tmp_path / "docs" / "solution-overview.html").write_text(
        '<a href="spec/SPEC.md#s10">spec</a> <a href="../README.md">readme</a> '
        '<a href="#top">top</a> <a href="https://example.org">web</a> '
        '<a href="../missing.md">missing</a> <a href="../../outside.md">outside</a>'
    )
    (tmp_path / "docs" / "spec" / "SPEC.md").write_text(
        "# Spec\n\nSee the [plan](../plan.md).\n\n<script>alert(1)</script>\n"
    )
    (tmp_path / "docs" / "plan.md").write_text("# Plan\n")
    (tmp_path / "README.md").write_text("# Readme\n")
    (tmp_path / "secret.py").write_text("KEY = 'x'\n")
    (tmp_path / ".env").write_text("KEY=x\n")
    return Overview(tmp_path)


def test_links_to_project_files_are_rewritten_and_the_rest_left_alone(tmp_path) -> None:
    page = site(tmp_path).page()

    assert 'href="/overview/files/docs/spec/SPEC.md#s10"' in page
    assert 'href="/overview/files/README.md"' in page
    assert 'href="#top"' in page and 'href="https://example.org"' in page
    assert 'href="../missing.md"' in page and 'href="../../outside.md"' in page


def test_only_linked_files_are_served_including_links_from_linked_markdown(tmp_path) -> None:
    overview = site(tmp_path)

    assert overview.allowed == {"docs/spec/SPEC.md", "README.md", "docs/plan.md"}
    for path in ("secret.py", ".env", "../outside.md", "docs/../.env", "/etc/passwd"):
        assert overview.file(path) is None, path


def test_markdown_is_rendered_without_raw_html(tmp_path) -> None:
    page = site(tmp_path).file("docs/spec/SPEC.md")

    assert page is not None
    assert "<h1>Spec</h1>" in page
    assert 'href="/overview/files/docs/plan.md"' in page
    assert "<script>" not in page


def test_golden_conversation_ids_get_anchors(tmp_path) -> None:
    site(tmp_path)
    (tmp_path / "eval").mkdir()
    (tmp_path / "eval" / "golden.yaml").write_text("conversations:\n  - id: C01\n    turns: []\n")
    (tmp_path / "docs" / "solution-overview.html").write_text(
        '<a href="../eval/golden.yaml#C01">C01</a>'
    )

    page = Overview(tmp_path).file("eval/golden.yaml")

    assert page is not None and '<span id="C01">  - id: C01</span>' in page


def test_embedded_images_are_served_and_their_src_rewritten(tmp_path) -> None:
    site(tmp_path)
    (tmp_path / "docs" / "images").mkdir()
    (tmp_path / "docs" / "images" / "shot.png").write_bytes(b"\x89PNG")
    (tmp_path / "docs" / "images" / "unused.png").write_bytes(b"\x89PNG")
    (tmp_path / "docs" / "solution-overview.html").write_text('<img src="images/shot.png">')
    overview = Overview(tmp_path)

    assert 'src="/overview/files/docs/images/shot.png"' in overview.page()
    assert overview.image("docs/images/shot.png") == tmp_path.resolve() / "docs/images/shot.png"
    assert overview.image("docs/images/unused.png") is None  # not embedded
    assert overview.file("docs/images/shot.png") is None  # an image is not a text page
