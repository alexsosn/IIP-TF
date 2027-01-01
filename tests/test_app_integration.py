"""RED/green tests for standard native TF app bootstrap (#8)."""

from __future__ import annotations

import sys
import time
from html.parser import HTMLParser
from pathlib import Path
from subprocess import PIPE, STDOUT, Popen, TimeoutExpired
from typing import Any
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener

import yaml  # type: ignore[import-untyped]
from tf.app import use  # type: ignore[import-untyped]
from tf.browser.command import argApp, getPort  # type: ignore[import-untyped]
from tf.browser.web import setup  # type: ignore[import-untyped]
from tf.fabric import Fabric  # type: ignore[import-untyped]

from iip_tf.text_parser import parse_epidoc_file
from iip_tf.tf_writer import write_tf_corpus


class _VisibleText(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"


def test_app_config_uses_only_documented_advanced_tf_settings() -> None:
    config = yaml.safe_load((APP / "config.yaml").read_text(encoding="utf-8"))
    assert config["apiVersion"] == 3
    # Browser navigation is section-scoped; native TF T.defaultFormat stays primary-only.
    assert config["dataDisplay"]["textFormat"] == "text-section-normalized-unicode-full"
    assert config["provenanceSpec"]["version"] == ""
    assert config["provenanceSpec"]["corpus"]
    assert "org" not in config["provenanceSpec"]
    assert "repo" not in config["provenanceSpec"]
    assert config["typeDisplay"]["inscription"]["label"] == "{inscription_id}"
    assert config["typeDisplay"]["line"]["label"] == "{line_n}"


def test_advanced_app_can_wrap_native_tf_data_offline(tmp_path: Path) -> None:
    source = tmp_path / "minimal.xml"
    source.write_text(
        '<TEI xmlns="http://www.tei-c.org/ns/1.0">'
        "<teiHeader><fileDesc><titleStmt><title>Sample</title>"
        "<respStmt><resp>Creator</resp><name>Editor</name></respStmt>"
        "</titleStmt><publicationStmt><idno>minimal</idno></publicationStmt>"
        "</fileDesc></teiHeader>"
        '<text><body><div type="edition" subtype="transcription">'
        "<p>ABC</p></div></body></text></TEI>",
        encoding="utf-8",
    )
    ir = parse_epidoc_file(source, source_revision="fixture-revision")
    data_dir = tmp_path / "native-tf"
    write_tf_corpus((ir,), data_dir, converter_commit="fixture-commit")
    api: Any = Fabric(locations=str(data_dir), silent=True).loadAll(silent=True)
    assert api

    # Local app and preloaded native data: no network, no published corpus.
    app: Any = use(f"app:{APP}", api=api, silent="deep")
    assert app is not None
    assert app.api.F.otype.s("inscription")
    inscription = app.api.F.otype.s("inscription")[0]
    assert app.api.F.inscription_id.v(inscription) == "minimal"
    assert app.api.T.text(inscription, fmt="text-orig-full").strip() == "ABC"
    line = app.api.F.otype.s("line")[0]
    rendered = app.plain(line, _asString=True)
    assert isinstance(rendered, str)
    text = _VisibleText()
    text.feed(rendered)
    assert "ABC" in "".join(text.parts)


def test_local_browser_wsgi_loads_native_app_and_passage_without_download(tmp_path: Path) -> None:
    """RED: the production browser loader must resolve a locally built TF corpus."""
    source = tmp_path / "minimal.xml"
    source.write_text(
        '<TEI xmlns="http://www.tei-c.org/ns/1.0">'
        "<teiHeader><fileDesc><titleStmt><title>Sample</title>"
        "<respStmt><resp>Creator</resp><name>Editor</name></respStmt>"
        "</titleStmt><publicationStmt><idno>minimal</idno></publicationStmt>"
        "</fileDesc></teiHeader>"
        '<text><body><div type="edition" subtype="transcription">'
        "<p>ABC</p></div></body></text></TEI>",
        encoding="utf-8",
    )
    data_dir = tmp_path / "native-tf"
    write_tf_corpus(
        (parse_epidoc_file(source, source_revision="fixture-revision"),),
        data_dir,
        converter_commit="fixture-commit",
    )
    # Unlike tf.app.use(..., api=preloaded_api), this path loads corpus files
    # using exactly the app/config.yaml data-resolution rules used by the CLI.
    webapp: Any = setup(False, f"app:{APP}", f"--locations={data_dir}", "-noweb")
    assert webapp is not None, "local app could not resolve the generated TF dataset"
    with webapp.test_client() as client:
        response = client.get("/")
        assert response.status_code == 200
        assert b"<html" in response.data.lower()

        # TF 13 browser uses POST form fields, not GET query parameters.
        passage = client.post(
            "/passage", data={"sec0": "minimal", "sec1": "transcription"}
        )
        assert passage.status_code == 200
        passage_data = passage.get_json()
        assert isinstance(passage_data, dict)
        rendered = passage_data["table"]
        assert isinstance(rendered, str)
        visible = _VisibleText()
        visible.feed(rendered)
        assert "ABC" in "".join(visible.parts)

        search = client.post(
            "/query",
            data={"query": "inscription inscription_id=minimal", "condenseType": "line"}
        )
        assert search.status_code == 200
        result = search.get_json()
        assert isinstance(result, dict)
        assert result["status"] is True
        assert result["nResults"] == 1


def test_browser_cli_serves_http_offline(tmp_path: Path) -> None:
    """Actual TF browser process: -noweb skips GUI but still serves HTTP."""
    source = tmp_path / "minimal.xml"
    source.write_text(
        '<TEI xmlns="http://www.tei-c.org/ns/1.0">'
        "<teiHeader><fileDesc><titleStmt><title>Sample</title>"
        "<respStmt><resp>Creator</resp><name>Editor</name></respStmt>"
        "</titleStmt><publicationStmt><idno>minimal</idno></publicationStmt>"
        "</fileDesc></teiHeader>"
        '<text><body><div type="edition" subtype="transcription">'
        "<p>ABC</p></div></body></text></TEI>",
        encoding="utf-8",
    )
    data_dir = tmp_path / "native-tf"
    write_tf_corpus(
        (parse_epidoc_file(source, source_revision="fixture-revision"),),
        data_dir,
        converter_commit="fixture-commit",
    )

    args = [f"app:{APP}", f"--locations={data_dir}", "-noweb"]
    port = getPort(argApp(args, True))
    # Disable proxies even on CI runners: this is a local-only test.
    client = build_opener(ProxyHandler({}))
    process = Popen(
        [sys.executable, "-m", "tf.browser.start", *args],
        stdout=PIPE,
        stderr=STDOUT,
        text=True,
    )
    try:
        for _ in range(75):
            if process.poll() is not None:
                assert process.stdout is not None
                raise AssertionError(
                    "TF browser exited without serving HTTP:\n" + process.stdout.read()
                )
            try:
                with client.open(f"http://localhost:{port}/", timeout=1) as response:
                    assert response.status == 200
                    html = response.read()
                    assert b"<html" in html.lower()
                    return
            except URLError:
                time.sleep(0.2)
        raise AssertionError(f"TF browser did not respond on localhost:{port}")
    finally:
        if process.poll() is None:
            process.terminate()
        try:
            process.communicate(timeout=8)
        except TimeoutExpired:
            process.kill()
            process.communicate()



def test_source_links_follow_only_pinned_brown_provenance(tmp_path: Path) -> None:
    """#8 RED: a local fixture must never get a fabricated Brown EpiDoc URL."""
    from iip_tf.taxonomy_audit import PINNED_SOURCE_REVISION

    source = tmp_path / "minimal.xml"
    source.write_text(
        '<TEI xmlns="http://www.tei-c.org/ns/1.0">'
        "<teiHeader><fileDesc><titleStmt><title>Evidence</title>"
        "</titleStmt><publicationStmt><idno>minimal</idno></publicationStmt>"
        "</fileDesc></teiHeader><text><body>"
        '<div type="edition" subtype="transcription"><p>ABC</p></div>'
        "</body></text></TEI>",
        encoding="utf-8",
    )
    native = tmp_path / "tf"
    write_tf_corpus(
        (parse_epidoc_file(source, source_revision="unversioned-local"),),
        native,
        converter_commit="fixture-commit",
    )
    api: Any = Fabric(locations=str(native), silent=True).loadAll(silent=True)
    record = api.T.nodeFromSection(("minimal",))
    assert record is not None
    line = api.L.d(record, otype="line")[0]
    assert api.F.source_file.v(record) == "minimal.xml"

    # This app is also used by Agora with unversioned-local user data; it
    # must not imply that those fixtures occur in the authenticated Brown pin.
    local_app: Any = use(f"app:{APP}", api=api, silent="deep")
    assert local_app.webLink(record, urlOnly=True) is None
    assert local_app.webLink(line, urlOnly=True) is None

    # Simulate native TF feature metadata of the authenticated release; a
    # separate complete-pinned CI gate checks these values on actual Brown
    # files, not merely on this fixture.
    api.F.inscription_id.meta["sourceCommit"] = PINNED_SOURCE_REVISION
    pinned_app: Any = use(f"app:{APP}", api=api, silent="deep")
    expected = (
        "https://github.com/Brown-University-Library/iip-texts/blob/"
        f"{PINNED_SOURCE_REVISION}/epidoc-files/minimal.xml"
    )
    assert pinned_app.webLink(record, urlOnly=True) == expected
    assert pinned_app.webLink(line, urlOnly=True) == expected
    result = pinned_app.webLink(
        record, text="Original EpiDoc", _asString=True
    )
    # In the programmatic API TF formats links as text, not HTML.
    # The authenticated browser-mode test checks real href markup separately.
    assert result == f"Original EpiDoc => {expected}"


def test_bundled_app_source_link_configuration_matches_standard_app() -> None:
    """An installed Agora package must show the same links as a local build."""
    bundled = ROOT / "src/iip_tf/_bundled_app"
    for path in ("config.yaml", "app.py", "static/display.css"):
        assert (APP / path).read_bytes() == (bundled / path).read_bytes()
    config = yaml.safe_load((APP / "config.yaml").read_text(encoding="utf-8"))
    assert config["provenanceSpec"]["webFeature"] == "source_file"
    assert config["provenanceSpec"]["webHint"].startswith("Original EpiDoc")



def test_browser_mode_exposes_source_hyperlink_in_real_passage(tmp_path: Path) -> None:
    """Check the source link in actual TF browser output, not just the API."""
    from iip_tf.taxonomy_audit import PINNED_SOURCE_REVISION

    source = tmp_path / "minimal.xml"
    source.write_text(
        '<TEI xmlns="http://www.tei-c.org/ns/1.0">'
        "<teiHeader><fileDesc><titleStmt><title>Source link fixture</title>"
        "</titleStmt><publicationStmt><idno>minimal</idno></publicationStmt>"
        "</fileDesc></teiHeader><text><body>"
        '<div type="edition" subtype="transcription"><p>'
        '<choice><orig>X</orig><reg>Y</reg></choice>BC'
        '</p></div>'
        "</body></text></TEI>",
        encoding="utf-8",
    )
    output = tmp_path / "tf"
    write_tf_corpus(
        (parse_epidoc_file(source, source_revision=PINNED_SOURCE_REVISION),),
        output,
        converter_commit="fixture-commit",
    )
    # The real pinned-corpus workflow independently verifies the source tree.
    # Here this header is only a small, deliberate browser-mode fixture.
    browser: Any = setup(False, f"app:{APP}", f"--locations={output}", "-noweb")
    expected = (
        "https://github.com/Brown-University-Library/iip-texts/blob/"
        f"{PINNED_SOURCE_REVISION}/epidoc-files/minimal.xml"
    )
    with browser.test_client() as client:
        passage = client.post(
            "/passage", data={"sec0": "minimal", "sec1": "transcription"}
        )
    assert passage.status_code == 200
    payload = passage.get_json()
    assert isinstance(payload, dict)
    assert isinstance(payload.get("table"), str)
    assert f'href="{expected}"' in payload["table"]
    visible = _VisibleText()
    visible.feed(payload["table"])
    assert "YBC" in "".join(visible.parts)


def test_pinned_passage_links_only_explicit_pleiades_place_references(tmp_path: Path) -> None:
    """Real origin/settlement shape from Brown chor0001 and abil0001."""
    from iip_tf.taxonomy_audit import PINNED_SOURCE_REVISION

    refs = {
        "sample1": "https://pleiades.stoa.org/places/678091",
        "sample2": "http://pleiades.stoa.org/places/677994",
        "sample3": "",
        "sample4": "https://pleiades.stoa.org.evil.example/places/678091",
        "sample5": "https://pleiades.stoa.org/places/678091?redirect=evil",
        "sample6": "https://pleiades.stoa.org/places/678091 https://example.org",
    }
    records = []
    for record_id, ref in refs.items():
        source = tmp_path / f"{record_id}.xml"
        source.write_text(
            '<TEI xmlns="http://www.tei-c.org/ns/1.0">'
            "<teiHeader><fileDesc><titleStmt><title>Place</title></titleStmt>"
            f"<publicationStmt><idno>{record_id}</idno></publicationStmt>"
            "<sourceDesc><msDesc><history><origin><placeName>"
            f'<settlement ref="{ref}">Attested place</settlement>'
            "</placeName></origin></history></msDesc></sourceDesc>"
            "</fileDesc></teiHeader><text><body>"
            '<div type="edition" subtype="transcription"><p>'
            "<choice><orig>X</orig><reg>Y</reg></choice>BC"
            "</p></div></body></text></TEI>",
            encoding="utf-8",
        )
        records.append(parse_epidoc_file(source, source_revision=PINNED_SOURCE_REVISION))
    output = tmp_path / "tf"
    write_tf_corpus(tuple(records), output, converter_commit="fixture-commit")
    api: Any = Fabric(locations=str(output), silent=True).loadAll(silent=True)
    browser: Any = setup(False, f"app:{APP}", f"--locations={output}", "-noweb")
    with browser.test_client() as client:
        for record_id, ref in refs.items():
            record = api.T.nodeFromSection((record_id,))
            assert record is not None
            assert (api.F.settlement_ref.v(record) or "") == ref
            response = client.post(
                "/passage", data={"sec0": record_id, "sec1": "transcription"}
            )
            assert response.status_code == 200
            html = response.get_json()["table"]
            if record_id in {"sample1", "sample2"}:
                expected = ref.replace("http://", "https://", 1)
                assert html.count('class="iip-pleiades-link"') == 1
                assert f'href="{expected}"' in html
            else:
                assert 'class="iip-pleiades-link"' not in html
            assert html.count('class="iip-epidoc-link"') == 1
            visible = _VisibleText()
            visible.feed(html)
            assert "YBC" in "".join(visible.parts)


def test_pinned_facsimile_links_are_exact_and_record_local(tmp_path: Path) -> None:
    from iip_tf.taxonomy_audit import PINNED_SOURCE_REVISION

    records = []
    for rid, graphics in {
        "hamm0013": (
            "<surface><desc>Zev Radovan</desc><graphic url='hamm0013.jpg'/></surface>"
            "<surface><desc><persName role='photographer'>A &amp; B &lt;C&gt;</persName>"
            "</desc><graphic url='hamm0013a.jpg'/></surface>"
        ),
        "jeru0566": "<graphic url='jeru0565b.jpg'/>",
        "masa0775": (
            "<graphic/><graphic url=''/><graphic url='BS0002.reg.gif'/>"
            "<graphic url='CHOR0001.jpg'/><graphic url='../chor0001.jpg'/>"
            "<graphic url='chor0001.jpg?x'/><graphic url='chor0001.jpg chor0001.jpg'/>"
        ),
    }.items():
        source = tmp_path / f"{rid}.xml"
        source.write_text(
            '<TEI xmlns="http://www.tei-c.org/ns/1.0">'
            "<teiHeader><fileDesc><titleStmt><title>Images</title></titleStmt>"
            f"<publicationStmt><idno>{rid}</idno></publicationStmt></fileDesc></teiHeader>"
            f"<facsimile>{graphics}</facsimile><text><body>"
            '<div type="edition" subtype="transcription"><p>ABC</p></div>'
            "</body></text></TEI>", encoding="utf-8",
        )
        records.append(parse_epidoc_file(source, source_revision=PINNED_SOURCE_REVISION))
    output = tmp_path / "tf"
    write_tf_corpus(tuple(records), output, converter_commit="fixture-commit")
    browser: Any = setup(False, f"app:{APP}", f"--locations={output}", "-noweb")
    base = (
        "https://github.com/Brown-University-Library/iip-images/blob/"
        "7856b92502170b4ebfc974c09df2ab78e39804ff/"
    )
    with browser.test_client() as client:
        for rid, names in {
            "hamm0013": ["hamm0013.jpg", "hamm0013a.jpg"],
            "jeru0566": ["jeru0565b.jpg"],
            "masa0775": [],
        }.items():
            response = client.post("/passage", data={"sec0": rid, "sec1": "transcription"})
            assert response.status_code == 200
            html = response.get_json()["table"]
            assert html.count('class="iip-facsimile-link"') == len(names)
            for name in names:
                assert html.count(f'href="{base}{name}"') == 1
            if rid == "hamm0013":
                assert "Zev Radovan" in html
                assert "photographer" in html and "A &amp; B &lt;C&gt;" in html
            else:
                assert "Zev Radovan" not in html
