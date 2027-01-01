"""Pinned IIP-TF app + browser smoke, against already verified native TF data.

Runs after validate_pinned_tf.py; never downloads data or interprets EpiDoc.
"""

from __future__ import annotations

import argparse
from html import escape
from html.parser import HTMLParser
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from tf.advanced.app import findApp  # type: ignore[import-untyped]
from tf.browser import kernel, web  # type: ignore[import-untyped]

from iip_tf.glyph_unicode import glyph_display_token
from iip_tf.researcher_queries import (
    find_inscriptions_by_main_language,
    verify_pinned_examples,
)

ROOT = Path(__file__).resolve().parents[1]
APP_DIR = ROOT / "app"


class VisibleText(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)



def validate_native_reference_tokens(api: Any) -> int:
    """Verify all source-backed primary glyph-reference tokens, not a sample."""
    F, L = api.F, api.L
    annotation_source = getattr(F, "annotation_source", None)
    matched = 0
    referenced_owners: set[int] = set()
    for slot in F.synthetic_kind.s("glyph_ref"):
        if F.glyph.v(slot) is not None:
            raise RuntimeError(f"glyph reference slot {slot} gained fabricated source text")
        glyph_markups = [
            node for node in L.u(slot, otype="markup")
            if F.kind.v(node) == "glyph"
            and not (
                annotation_source is not None
                and annotation_source.v(node) == "transcription_segmented"
            )
        ]
        if len(glyph_markups) != 1:
            raise RuntimeError(f"glyph ref slot {slot} has ambiguous/missing native markup")
        source_ref = F.ref.v(glyph_markups[0])
        owners = L.u(slot, otype="inscription")
        if len(owners) != 1:
            raise RuntimeError(f"glyph ref slot {slot} lacks unique inscription owner")
        primary = (
            F.layer.v(slot) == F.primary_layer.v(owners[0])
            and F.reading_role.v(slot) in {"both", "normalized"}
        )
        expected = (
            f"(({escape(source_ref, quote=True)}))"
            if primary and source_ref else None
        )
        actual = F.primary_ref_token.v(slot)
        if actual != expected:
            raise RuntimeError(
                f"glyph reference slot {slot}: expected {expected!r}, actual {actual!r}"
            )
        role = F.reading_role.v(slot)
        layer = F.layer.v(slot)
        reviewed = glyph_display_token(source_ref) if source_ref else None
        selected = role in {"both", "normalized"}
        primary_unicode_expected = reviewed if primary else None
        if F.primary_unicode_ref_token.v(slot) != primary_unicode_expected:
            raise RuntimeError(
                f"glyph ref slot {slot}: reviewed primary Unicode/fallback token mismatch"
            )
        if layer in {"transcription", "diplomatic", "translation", "commentary"}:
            layer_feature = getattr(F, f"{layer}_unicode_ref_token")
            layer_expected = reviewed if selected else None
            if layer_feature.v(slot) != layer_expected:
                raise RuntimeError(
                    f"glyph ref slot {slot}: reviewed {layer} Unicode/fallback token mismatch"
                )
        if expected:
            matched += 1
            referenced_owners.add(owners[0])

    if matched < 1000:
        raise RuntimeError(f"unexpectedly low pinned primary glyph-ref coverage: {matched}")

    # Complete pinned release acceptance (#58): a record whose selected
    # primary source text consists only of empty glyph-ref positions must
    # have a nonblank reviewed display. Check ALL such records, not just
    # handpicked Masada canaries.
    source_glyph_only = 0
    for owner in sorted(referenced_owners):
        if api.T.text(owner, fmt="text-orig-full").strip():
            continue
        source_glyph_only += 1
        if not api.T.text(owner, fmt="text-orig-unicode-full").strip():
            record_id = F.inscription_id.v(owner)
            raise RuntimeError(
                f"pinned ref-only record {record_id}: derived glyph text remains blank"
            )
    if source_glyph_only == 0:
        raise RuntimeError("pinned glyph-only source records unexpectedly missing")
    print(f"Pinned glyph-only inscriptions with visible Unicode/fallback text: {source_glyph_only}")

    for record_id, expected_refs in (
        ("masa0286", ("phoen-gaml", "phoen-delt")),
        ("masa0290", ("phoen-wau", "phoen-mem")),
    ):
        owner = api.T.nodeFromSection((record_id,))
        if owner is None:
            raise RuntimeError(f"missing native glyph-reference example: {record_id}")
        plain = api.T.text(owner, fmt="text-orig-full")
        with_refs = api.T.text(owner, fmt="text-orig-refs-full")
        with_unicode = api.T.text(owner, fmt="text-orig-unicode-full")
        if plain.strip():
            raise RuntimeError(f"{record_id} unexpectedly contains visible source glyphs")
        for ref in expected_refs:
            if f"(({ref}))" not in with_refs:
                raise RuntimeError(f"{record_id}: missing opt-in glyph ref {ref}")
            if glyph_display_token(ref) not in with_unicode:
                raise RuntimeError(f"{record_id}: missing reviewed Unicode {ref}")
    print(f"Pinned native glyph-reference display: {matched} primary tokens verified")
    return matched



def validate_prose_languages(api: Any) -> dict[str, int]:
    """Fail the full pinned corpus if translated prose inherits source language."""
    F = api.F
    inferred: dict[str, int] = {"translation": 0, "commentary": 0}
    for slot in F.otype.s("sign"):
        layer = F.layer.v(slot)
        if layer not in inferred:
            continue
        source = F.lang_source.v(slot)
        lang = F.lang.v(slot)
        if source == "textLang.mainLang":
            raise RuntimeError(
                f"source inscription language leaked into {layer} sign {slot}"
            )
        if source == f"layer:{layer}":
            if lang != "eng":
                raise RuntimeError(
                    f"converter-inferred {layer} sign {slot} has {lang!r}, not eng"
                )
            inferred[layer] += 1

    # Both source layer types are extensive in this pinned IIP corpus.
    if any(count < 1_000 for count in inferred.values()):
        raise RuntimeError(f"pinned English prose coverage unexpectedly low: {inferred}")
    for record_id in ("abil0001", "bloy0002"):
        owner = api.T.nodeFromSection((record_id,))
        if owner is None:
            raise RuntimeError(f"missing source English-prose example: {record_id}")
        for layer in ("translation", "commentary"):
            parts = [
                node for node in api.L.d(owner, otype="textpart")
                if F.layer.v(node) == layer
            ]
            if not parts:
                raise RuntimeError(f"{record_id}: {layer} textpart not found")
            slots = [
                sign for node in parts for sign in api.L.d(node, otype="sign")
                if F.glyph.v(sign)
            ]
            if not slots or not any(
                F.lang.v(sign) == "eng"
                and F.lang_source.v(sign) == f"layer:{layer}"
                for sign in slots
            ):
                raise RuntimeError(
                    f"{record_id}: missing converted English {layer} signs"
                )
    print(
        "Pinned prose language: "
        f"{inferred['translation']} translation, "
        f"{inferred['commentary']} commentary signs assigned eng"
    )
    return inferred



def validate_source_whitespace_ownership(api: Any) -> int:
    """Count and audit true source-inside normalized spaces on real markup."""
    feature = getattr(api.F, "source_trailing_space_inside", None)
    if feature is None:
        print("Pinned source-inside editorial spaces: 0 (feature absent)")
        return 0
    nodes = tuple(feature.s("yes"))
    per_kind: dict[str, int] = {}
    examples: list[str] = []
    for node in nodes:
        if api.F.otype.v(node) != "markup":
            raise RuntimeError("source whitespace ownership attached to a non-markup node")
        slots = api.E.oslots.s(node)
        if not slots or api.F.after.v(slots[-1]) != " ":
            raise RuntimeError("source-owned closing space lacks its native sign after")
        kind = api.F.kind.v(node)
        per_kind[kind] = per_kind.get(kind, 0) + 1
        if len(examples) < 5:
            owner = api.L.u(node, otype="inscription")
            if owner:
                examples.append(str(api.F.inscription_id.v(owner[0])))
    print(
        f"Pinned source-inside editorial spaces: {len(nodes)} markup nodes; "
        f"kinds={sorted(per_kind.items())}; examples={examples}"
    )
    return len(nodes)



def validate_main_language_variants(api: Any) -> None:
    """Source-faithful record query unions over the entire pinned native TF."""
    hebrew_exact = tuple(api.F.main_lang.s("he"))
    hebrew_long = tuple(api.F.main_lang.s("heb"))
    if len(hebrew_exact) != 405 or len(hebrew_long) != 4:
        raise RuntimeError(
            "pinned main_lang source distribution drifted: "
            f"he={len(hebrew_exact)}, heb={len(hebrew_long)}"
        )
    groups = {
        "heb": {"he": 405, "heb": 4},
        "lat": {"la": 284, "lat": 0},
        "kat": {"geo": 3, "Geo": 1},
    }
    for iso3, counts_by_code in groups.items():
        codes = tuple(counts_by_code)
        actual_counts = {
            code: len(api.F.main_lang.s(code)) for code in codes
        }
        if actual_counts != counts_by_code:
            raise RuntimeError(
                f"{iso3}: pinned native source main_lang counts changed: "
                f"{actual_counts!r} != {counts_by_code!r}"
            )
        expected = set().union(*(set(api.F.main_lang.s(code)) for code in codes))
        found = find_inscriptions_by_main_language(api, iso3)
        if set(found) != expected or len(found) != len(expected):
            raise RuntimeError(f"{iso3}: alias union diverges from native source values")
        counts = ", ".join(
            f"{code}={len(api.F.main_lang.s(code))}" for code in codes
        )
        print(f"Pinned main-language alias {iso3}: {len(found)} records ({counts})")
    if len(find_inscriptions_by_main_language(api, "heb")) != 409:
        raise RuntimeError("pinned Hebrew-language inscription union no longer has 409 nodes")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("tf_dir", type=Path)
    args = parser.parse_args()

    # Load through TF's production browser-mode app loader, not by passing
    # a preloaded Fabric API. The latter bypasses its module/provenance setup
    # (app.provenance), which is required by the HTML index route.
    # This also loads 1.47M slots only once, avoiding memory amplification.
    app: Any = findApp(
        f"app:{APP_DIR}",
        None,
        None,
        "github",
        True,
        locations=str(args.tf_dir.resolve()),
        silent="deep",
    )
    if app is None or app.api is None or not hasattr(app, "provenance"):
        raise RuntimeError("pinned browser loader did not initialize native TF")
    api: Any = app.api

    if len(api.F.otype.s("inscription")) != 5535:
        raise RuntimeError("pinned app did not load 5,535 inscriptions")

    for source_id in ("abil0001", "chor0001", "caes0260", "masa0286"):
        node = api.T.nodeFromSection((source_id,))
        if node is None or api.F.inscription_id.v(node) != source_id:
            raise RuntimeError(f"native IIP section navigation failed: {source_id}")

    # A browser result must link to the actual authenticated original EpiDoc,
    # not to a guessed live-edition page or a locally invented source.
    brown = (
        "https://github.com/Brown-University-Library/iip-texts/blob/"
        "0b7dc8358ccdfd0c9391f049da4839fbd91c26e5/epidoc-files/"
    )
    for record_id in ("abil0001", "chor0001", "masa0286", "haif0003"):
        record = api.T.nodeFromSection((record_id,))
        assert record is not None
        source_file = api.F.source_file.v(record)
        if source_file != f"{record_id}.xml":
            raise RuntimeError(f"{record_id}: source filename provenance missing")
        target = brown + source_file
        if app.webLink(record, urlOnly=True) != target:
            raise RuntimeError(f"{record_id}: wrong original EpiDoc link")
        lines = api.L.d(record, otype="line")
        if not lines or app.webLink(lines[0], urlOnly=True) != target:
            raise RuntimeError(f"{record_id}: nested section links to wrong source")
        linked = app.webLink(record, text="Original EpiDoc", _asString=True)
        if not isinstance(linked, str) or f'href="{target}"' not in linked:
            raise RuntimeError(f"{record_id}: source link absent from native browser HTML")
    print("Pinned browser original EpiDoc links: source files and nested sections verified")

    chor = api.T.nodeFromSection(("chor0001",))
    assert chor is not None
    content = api.T.text(chor, fmt="text-orig-full")
    if not content.strip():
        raise RuntimeError("Aramaic-source inscription lost its visible TF text")

    # Original Phoenician source refs remain queryable, while the browser's
    # additive display now uses exact reviewed Unicode or source-label fallback.
    masada = api.T.nodeFromSection(("masa0286",))
    assert masada is not None
    native_refs = [
        api.F.ref.v(markup)
        for markup in api.L.d(masada, otype="markup")
        if api.F.kind.v(markup) == "glyph"
    ]
    if "phoen-gaml" not in native_refs:
        raise RuntimeError("paleo-Hebrew inscription glyph reference was lost")

    validate_native_reference_tokens(api)
    validate_prose_languages(api)
    validate_source_whitespace_ownership(api)

    # The opt-in ref view uses precisely the primary normalized sign
    # selection and must not suppress source-critical notes in the TF app.
    # Exercise the production custom renderer against REAL Brown source
    # slots, before creating the Flask browser, with no second TF load.
    custom = getattr(app, "customMethods", None)
    plain_custom = getattr(custom, "plainCustom", {}) if custom is not None else {}
    render_sign = plain_custom.get("sign")
    if render_sign is None:
        raise RuntimeError("IIP native browser sign renderer unavailable")
    options = SimpleNamespace(fmt="text-orig-refs-full")
    glyph_nodes = [
        node for node in api.L.d(masada, otype="markup")
        if api.F.kind.v(node) == "glyph" and api.F.ref.v(node) == "phoen-gaml"
    ]
    if len(glyph_nodes) != 1:
        raise RuntimeError("pinned Masada primary source ref not unique")
    glyph_slot = api.E.oslots.s(glyph_nodes[0])[0]
    glyph_html = render_sign(options, (glyph_slot,), "sign", False)
    if "glyph ref=phoen-gaml" not in glyph_html or "((phoen-gaml))" not in glyph_html:
        raise RuntimeError("opt-in native glyph label/reading not rendered")
    unicode_options = SimpleNamespace(fmt="text-orig-unicode-full")
    unicode_html = render_sign(unicode_options, (glyph_slot,), "sign", False)
    if "glyph ref=phoen-gaml" not in unicode_html or "𐤂" not in unicode_html:
        raise RuntimeError("reviewed Unicode glyph and native editorial label missing")

    abil = api.T.nodeFromSection(("abil0001",))
    if abil is None:
        raise RuntimeError("pinned source critical inscription missing")
    supplied = [
        node for node in api.L.d(abil, otype="markup")
        if api.F.kind.v(node) == "supplied"
        and api.F.layer.v(node) == api.F.primary_layer.v(abil)
    ]
    if not supplied:
        raise RuntimeError("pinned primary supplied text evidence missing")
    supplied_slot = api.E.oslots.s(supplied[0])[0]
    supplied_html = render_sign(options, (supplied_slot,), "sign", False)
    if "⟦supplied" not in supplied_html:
        raise RuntimeError("opt-in source-reference view suppressed supplied note")

    # Exercise real native browser route creation and returned HTML against the
    # full corpus, without spawning another process or loading the corpus twice.
    browser_kernel = kernel.makeTfKernel(app, f"app:{APP_DIR}")
    webapp = web.factory(web.Web(browser_kernel))
    with webapp.test_client() as client:
        response = client.get("/")
        if response.status_code != 200:
            raise RuntimeError(f"TF browser failed: HTTP {response.status_code}")
        text = VisibleText()
        text.feed(response.get_data(as_text=True))
        if "IIP" not in "".join(text.parts) and "Inscriptions" not in "".join(
            text.parts
        ):
            raise RuntimeError("TF browser response lacks IIP corpus identity")

        # These are actual browser endpoints, not just core TF section lookups.
        # A three-level corpus with browseNavLevel=2 requires both the
        # inscription (sec0) and textpart (sec1) for line content.
        sections = api.L.d(chor, otype="line")
        if not sections:
            raise RuntimeError("pinned inscription has no browseable line")
        section = api.T.sectionFromNode(sections[0])
        passage = client.post(
            "/passage", data={"sec0": "chor0001", "sec1": str(section[1])}
        )
        payload = passage.get_json()
        if passage.status_code != 200 or not isinstance(payload, dict):
            raise RuntimeError("pinned browser passage endpoint failed")
        if not isinstance(payload.get("table"), str) or not payload["table"]:
            raise RuntimeError("pinned browser returned empty passage HTML")

        # Source-grounded HTTPS and HTTP settlement references, not inferred places.
        for record_id, source_ref in (
            ("chor0001", "https://pleiades.stoa.org/places/678091"),
            ("abil0001", "http://pleiades.stoa.org/places/677994"),
        ):
            record = api.T.nodeFromSection((record_id,))
            if record is None or api.F.settlement_ref.v(record) != source_ref:
                raise RuntimeError(f"{record_id}: native settlement reference changed")
            line = api.L.d(record, otype="line")[0]
            part = api.T.sectionFromNode(line)[1]
            result = client.post("/passage", data={"sec0": record_id, "sec1": str(part)})
            data = result.get_json()
            html = data.get("table") if isinstance(data, dict) else None
            target = source_ref.replace("http://", "https://", 1)
            if result.status_code != 200 or not isinstance(html, str) or (
                html.count('class="iip-pleiades-link"') != 1
                or f'href="{target}"' not in html
            ):
                raise RuntimeError(f"{record_id}: source settlement link absent in browser")

        image_base = (
            "https://github.com/Brown-University-Library/iip-images/blob/"
            "7856b92502170b4ebfc974c09df2ab78e39804ff/"
        )
        for record_id, filenames in {
            "chor0001": ("chor0001.jpg",),
            "hamm0013": ("hamm0013.jpg", "hamm0013a.jpg"),
            "jeru0566": ("jeru0565b.jpg",),
            "masa0775": (),
            "beth0002": (),
        }.items():
            record = api.T.nodeFromSection((record_id,))
            line = api.L.d(record, otype="line")[0]
            part = api.T.sectionFromNode(line)[1]
            response = client.post("/passage", data={"sec0": record_id, "sec1": str(part)})
            html = response.get_json()["table"]
            if response.status_code != 200 or (
                html.count('class="iip-facsimile-link"') != len(filenames)
                or any(html.count(f'href="{image_base}{name}"') != 1 for name in filenames)
                or (filenames and "Zev Radovan" not in html)
            ):
                raise RuntimeError(f"{record_id}: unexpected image links or missing caption")
        print("Pinned image links verified on five records, including two negative controls")

        # Researcher E2E through the actual HTML passage endpoint: primary
        # source-only Masada ostracon is no longer a blank browser reading.
        masada_lines = api.L.d(masada, otype="line")
        if not masada_lines:
            raise RuntimeError("masa0286: no source glyph line for browser smoke")
        masada_section = api.T.sectionFromNode(masada_lines[0])
        glyph_passage = client.post(
            "/passage",
            data={"sec0": "masa0286", "sec1": str(masada_section[1])},
        )
        glyph_payload = glyph_passage.get_json()
        if glyph_passage.status_code != 200 or not isinstance(glyph_payload, dict):
            raise RuntimeError("masa0286: glyph browser passage failed")
        glyph_markup = glyph_payload.get("table")
        if not isinstance(glyph_markup, str):
            raise RuntimeError("masa0286: browser glyph passage has no HTML")
        visible_glyph = VisibleText()
        visible_glyph.feed(glyph_markup)
        rendered_glyph = "".join(visible_glyph.parts)
        if "𐤂" not in rendered_glyph or "𐤃" not in rendered_glyph:
            raise RuntimeError("masa0286: reviewed glyphs absent in browser passage")

        search = client.post(
            "/query",
            data={"query": "inscription inscription_id=abil0001", "condenseType": "line"}
        )
        query_payload = search.get_json()
        if (
            search.status_code != 200
            or not isinstance(query_payload, dict)
            or query_payload.get("status") is not True
            or query_payload.get("nResults") != 1
        ):
            raise RuntimeError(f"pinned browser exact-ID search failed: {query_payload!r}")
    # Nonprimary section browser visibility, grounded in pinned Brown
    # EpiDoc. The core TF default remains the primary-only source view;
    # the browser must instead show the chosen textpart's normalized layer.
    if api.T.defaultFormat != "text-orig-full":
        raise RuntimeError("core TF default primary reading changed unexpectedly")
    for record_id, layer, source_snippet in (
        ("haif0003", "diplomatic", "ΜΝΗΣΘΗ"),
        ("bloy0002", "translation", "Moriah"),
    ):
        owner = api.T.nodeFromSection((record_id,))
        if owner is None:
            raise RuntimeError(f"{record_id}: missing pinned nonprimary record")
        if api.F.primary_layer.v(owner) == layer:
            raise RuntimeError(f"{record_id}: expected {layer} to be nonprimary")
        textparts = [
            n for n in api.L.d(owner, otype="textpart")
            if api.F.layer.v(n) == layer
        ]
        matches = [
            line for part in textparts for line in api.L.d(part, otype="line")
            if source_snippet in api.T.text(
                line, fmt="text-section-normalized-full"
            )
        ]
        if not matches:
            raise RuntimeError(
                f"{record_id}: existing {layer} text missing from normalized layer format"
            )
        target_line = matches[0]
        if api.T.text(target_line, fmt="text-orig-full").strip():
            raise RuntimeError(
                f"{record_id}: the primary-only core format silently changed"
            )
        section = api.T.sectionFromNode(target_line)
        with webapp.test_client() as client:
            result = client.post(
                "/passage", data={"sec0": record_id, "sec1": str(section[1])}
            )
        payload = result.get_json()
        if result.status_code != 200 or not isinstance(payload, dict):
            raise RuntimeError(f"{record_id}: nonprimary browser route failed")
        html = payload.get("table")
        if not isinstance(html, str):
            raise RuntimeError(f"{record_id}: nonprimary browser HTML missing")
        extracted = VisibleText()
        extracted.feed(html)
        if source_snippet not in "".join(extracted.parts):
            raise RuntimeError(
                f"{record_id}: browser still hides {layer} content"
            )
    print("Pinned normalized-per-section browser: diplomatic and translation visible")

    # Source-critical reading: choose the textpart containing the actual
    # editorial node, not a guessed section index or a synthetic placeholder.
    for record_id, kind, expected in (
        ("abil0001", "gap", "gap"),
        ("abil0001", "supplied", "supplied"),
        ("abil0001", "unclear", "unclear"),
        ("caes0260", "abbr", "abbr"),
        ("caes0260", "ex", "ex"),
        ("masa0286", "glyph", "phoen-gaml"),
    ):
        owner = api.T.nodeFromSection((record_id,))
        if owner is None:
            raise RuntimeError(f"missing pinned editorial record: {record_id}")
        markups = [
            m for m in api.L.d(owner, otype="markup")
            if api.F.kind.v(m) == kind
        ]
        if not markups:
            raise RuntimeError(f"{record_id}: missing source editorial kind={kind}")
        target_line = next(
            (
                line
                for m in markups
                for line in api.L.u(m, otype="line")
                if api.F.layer.v(m) == api.F.primary_layer.v(owner)
            ),
            None,
        )
        if target_line is None:
            raise RuntimeError(f"{record_id}: no primary text line for {kind}")
        textpart = api.T.sectionFromNode(target_line)[1]
        with webapp.test_client() as client:
            endpoint = client.post(
                "/passage", data={"sec0": record_id, "sec1": str(textpart)}
            )
        if endpoint.status_code != 200:
            raise RuntimeError(f"{record_id}: editorial browser route not HTTP 200")
        endpoint_data = endpoint.get_json()
        html = endpoint_data.get("table") if isinstance(endpoint_data, dict) else None
        if not isinstance(html, str):
            raise RuntimeError(f"{record_id}: missing passage HTML")
        visible_note = VisibleText()
        visible_note.feed(html)
        if expected not in " ".join(visible_note.parts):
            raise RuntimeError(
                f"{record_id}: {kind} source evidence invisible in browser"
            )
        if kind in {"supplied", "unclear", "abbr", "ex"}:
            closing_marker = f"⟦/{kind}⟧"
            if closing_marker not in "".join(visible_note.parts):
                raise RuntimeError(
                    f"{record_id}: native {kind} editorial end boundary invisible"
                )
        elif kind in {"gap", "glyph"} and f"⟦/{kind}⟧" in "".join(visible_note.parts):
            raise RuntimeError(
                f"{record_id}: a zero-width {kind} point was falsely given an end boundary"
            )
    # Brown bshe0146: an authored transcription <g ref=cross/> shares
    # its slot with a transcription_segmented <g/>. Both native markup
    # nodes must survive, but only authored evidence gets a browser badge.
    bshe = api.T.nodeFromSection(("bshe0146",))
    if bshe is None:
        raise RuntimeError("pinned bshe0146 source record missing")
    authored_glyphs = [
        m for m in api.L.d(bshe, otype="markup")
        if api.F.kind.v(m) == "glyph"
        and api.F.ref.v(m) == "cross"
        and api.F.annotation_source.v(m) != "transcription_segmented"
        and any(
            api.F.synthetic_kind.v(slot) == "glyph_ref"
            for slot in api.E.oslots.s(m)
        )
    ]
    if len(authored_glyphs) != 1:
        raise RuntimeError("bshe0146 authored reference not uniquely source-backed")
    native_slots = api.E.oslots.s(authored_glyphs[0])
    if len(native_slots) != 1:
        raise RuntimeError("bshe0146 expected one source glyph-reference slot")
    projected = [
        m for m in api.L.u(native_slots[0], otype="markup")
        if api.F.kind.v(m) == "glyph"
        and api.F.annotation_source.v(m) == "transcription_segmented"
    ]
    if len(projected) != 1:
        raise RuntimeError("bshe0146 projected segmented glyph disappeared")
    bshe_line = api.L.u(native_slots[0], otype="line")
    if len(bshe_line) != 1:
        raise RuntimeError("bshe0146 reference has no unique line")
    bshe_part = api.T.sectionFromNode(bshe_line[0])[1]
    with webapp.test_client() as client:
        displayed = client.post(
            "/passage", data={"sec0": "bshe0146", "sec1": str(bshe_part)}
        )
    html_data = displayed.get_json()
    if (
        displayed.status_code != 200
        or not isinstance(html_data, dict)
        or not isinstance(html_data.get("table"), str)
    ):
        raise RuntimeError("bshe0146 source glyph browser passage failed")
    native_text = VisibleText()
    native_text.feed(html_data["table"])
    content = "".join(native_text.parts)
    if content.count("⟦glyph ref=cross⟧") != 1 or "⟦glyph⟧" in content:
        raise RuntimeError("bshe0146 duplicate or missing source glyph badge")

    validate_main_language_variants(api)
    research_results = verify_pinned_examples(api)
    print(
        "Researcher examples verified: "
        + ", ".join(row["inscription_id"] for row in research_results["records"])
    )
    print("Pinned TF app: 5,535 sections; reference glyph preserved; HTTP / = 200")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
