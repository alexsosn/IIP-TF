"""Source-critical display annotations for the standard Text-Fabric browser.

All actual characters still come from native TF's currently requested text
format. Editorial notes are visual labels, never changes to source reading.
"""

from __future__ import annotations

import re
import types
from html import escape
from typing import Any

from tf.advanced.app import App

_ANNOTATION_FEATURES = {
    "supplied": ("reason", "cert"),
    "unclear": ("cert",),
    "abbr": ("cert",),
    "ex": ("cert",),
    "gap": ("reason", "extent", "unit", "quantity", "cert"),
    "glyph": ("ref", "cert"),
}
_RENDERED_MARKUP = frozenset(_ANNOTATION_FEATURES)


def _is_selected_sign(app: Any, node: int, fmt: str | None) -> bool:
    """Prevent a nonprimary layer's apparatus from leaking into primary text."""
    api = app.api
    layer = api.F.layer.v(node)
    role = api.F.reading_role.v(node)
    layer_for_format = {
        "text-transcription-full": "transcription",
        "text-diplomatic-full": "diplomatic",
        "text-translation-full": "translation",
        "text-commentary-full": "commentary",
    }
    if fmt in {
        "text-orig-full",
        "text-orig-refs-full",
        "text-orig-unicode-full",
        "text-source-full",
    }:
        owners = tuple(api.L.u(node, otype="inscription"))
        if len(owners) != 1 or layer != api.F.primary_layer.v(owners[0]):
            return False
        allowed = {"both", "source"} if fmt == "text-source-full" else {"both", "normalized"}
        return role in allowed
    if fmt in {"text-section-normalized-full", "text-section-normalized-unicode-full"}:
        return layer in layer_for_format.values() and role in {"both", "normalized"}
    if fmt in layer_for_format:
        return layer == layer_for_format[fmt] and role in {"both", "normalized"}
    if fmt == "text-layer-full":
        return True
    # Unknown TF text formats are rendered verbatim, without guessed
    # primary-source apparatus overlays.
    return False


def _annotation_label(app: Any, markup: int) -> str:
    """Escape native TF feature values; never insert raw EpiDoc into HTML."""
    F = app.api.F
    kind = F.kind.v(markup)
    if kind not in _RENDERED_MARKUP:
        return ""
    pieces = [kind]
    for feature in _ANNOTATION_FEATURES[kind]:
        fapi = getattr(F, feature, None)
        value = fapi.v(markup) if fapi is not None else None
        if value not in (None, ""):
            pieces.append(f"{feature}={value}")
    return " ".join(pieces)


_SPAN_KINDS = frozenset({"supplied", "unclear", "abbr", "ex"})
# Native otext composes these features after the actual glyph/ref token.
# A source-tail space may attach to the sign BEFORE an editor's end boundary;
# the boundary must precede that space while retaining its exact bytes.
_AFTER_FEATURE = {
    "text-orig-full": "primary_after",
    "text-orig-refs-full": "primary_after",
    "text-orig-unicode-full": "primary_after",
    "text-layer-full": "after",
    "text-source-full": "source_after",
    "text-transcription-full": "transcription_after",
    "text-diplomatic-full": "diplomatic_after",
    "text-translation-full": "translation_after",
    "text-commentary-full": "commentary_after",
}


def _markup_depth(app: Any, markup: int) -> int:
    """Native parent edges decide ordering for equal-slot nested scopes."""
    api = app.api
    parent_api = getattr(api.E, "parent", None)
    if parent_api is None:
        return 0
    seen = {markup}
    frontier = {markup}
    depth = 0
    while frontier and depth < 64:
        next_frontier: set[int] = set()
        for node in frontier:
            for parent in parent_api.f(node):
                if parent not in seen and api.F.otype.v(parent) == "markup":
                    next_frontier.add(parent)
        if not next_frontier:
            break
        depth += 1
        seen.update(next_frontier)
        frontier = next_frontier
    return depth


def _eligible_slots(app: Any, markup: int, fmt: str | None) -> tuple[int, ...]:
    """Keep boundaries on the actually selected reading, not hidden variants."""
    slots: tuple[int, ...] = tuple(app.api.E.oslots.s(markup))
    if fmt is None:
        return slots
    return tuple(s for s in slots if _is_selected_sign(app, s, fmt))


def _is_source_markup(app: Any, markup: int) -> bool:
    """Do not display a projected segmented glyph as authored source evidence."""
    api = app.api
    kind = api.F.kind.v(markup)
    annotation_source = getattr(api.F, "annotation_source", None)
    return not (
        kind == "glyph"
        and annotation_source is not None
        and annotation_source.v(markup) == "transcription_segmented"
    )


def _sign_annotations(
    app: Any, node: int, fmt: str | None = None
) -> list[str]:
    """Opening labels precede first *visible* sign; source gaps stay points."""
    api = app.api
    synthetic_feature = getattr(api.F, "synthetic_kind", None)
    synthetic = synthetic_feature.v(node) if synthetic_feature is not None else None
    point_kind = {"gap": "gap", "glyph_ref": "glyph"}.get(synthetic)
    candidates: list[tuple[int, int, int, str]] = []
    for markup in api.L.u(node, otype="markup"):
        kind = api.F.kind.v(markup)
        if kind not in _RENDERED_MARKUP or not _is_source_markup(app, markup):
            continue
        slots = _eligible_slots(app, markup, fmt)
        if not slots or slots[0] != node:
            continue
        if kind in {"gap", "glyph"} and kind != point_kind:
            continue
        label = _annotation_label(app, markup)
        if label:
            # Longer/outer scopes open before shorter/inner scopes.
            candidates.append((_markup_depth(app, markup), -len(slots), markup, label))
    return [entry[3] for entry in sorted(candidates)]


def _end_annotations(app: Any, node: int, fmt: str) -> list[tuple[str, bool]]:
    """Close inner scopes first; source whitespace ownership decides placement.

    Trailing space attached to a sign can be XML-inside or XML-outside a
    markup node. The sparse native feature preserves this otherwise-lost
    distinction without changing the code-point slot or text format.
    """
    api = app.api
    ownership = getattr(api.F, "source_trailing_space_inside", None)
    candidates: list[tuple[int, int, int, str, bool]] = []
    for markup in api.L.u(node, otype="markup"):
        kind = api.F.kind.v(markup)
        if kind not in _SPAN_KINDS:
            continue
        slots = _eligible_slots(app, markup, fmt)
        if not slots or slots[-1] != node:
            continue
        inside = ownership is not None and ownership.v(markup) == "yes"
        candidates.append(
            (-_markup_depth(app, markup), len(slots), markup, kind, inside)
        )
    return [(entry[3], entry[4]) for entry in sorted(candidates)]


def _original_epidoc_link(app: Any, node: int, fmt: str | None) -> str:
    """Show one source link per textpart in the standard browser passage.

    TF's own internal passage links deliberately use href="#"; its webLink()
    alone does not yield a clickable outbound link in the passage. Reuse the
    existing sign customization to expose a separate, safe external anchor.
    """
    if not getattr(app.context, "webBase", None) or not _is_selected_sign(app, node, fmt):
        return ""
    parts = tuple(app.api.L.u(node, otype="textpart"))
    if len(parts) != 1:
        return ""
    # A textpart may start with an <orig> sign hidden by the selected
    # normalized <reg> reading. Cache the first actually displayed sign by
    # (textpart, text format), to avoid scanning its slots once per character.
    key = (parts[0], fmt)
    first_visible = getattr(app, "_iip_source_link_first", None)
    if first_visible is None:
        first_visible = {}
        app._iip_source_link_first = first_visible
    if key not in first_visible:
        first_visible[key] = next(
            (
                sign for sign in app.api.E.oslots.s(parts[0])
                if _is_selected_sign(app, sign, fmt)
            ),
            None,
        )
    if node != first_visible[key]:
        return ""
    source_url = app.webLink(parts[0], urlOnly=True)
    if not isinstance(source_url, str) or not source_url.startswith(
        "https://github.com/Brown-University-Library/iip-texts/blob/"
    ):
        return ""
    return (
        '<a class="iip-epidoc-link" target="_blank" rel="noopener noreferrer" '
        f'href="{escape(source_url, quote=True)}" '
        'title="Compare this reading with the original EpiDoc XML">'
        "Original EpiDoc</a> "
    )


# Intersection of explicit graphic URLs with the pinned Brown image tree.
# The pinned audit workflow checks this offline browser list against both sources.
_IMAGE_REVISION = "7856b92502170b4ebfc974c09df2ab78e39804ff"
_IMAGE_PATHS = frozenset("""
achz0001.jpg ahma0001.jpg akld0007.jpg akld0008.jpg anna0001.jpg anna0001b.jpg apol0002.jpg
apol0100.jpg arch0001.jpg arch0002.jpg arch0003.jpg arch0004.jpg ashk0010.jpg ashk0015.jpg
balf0001.jpg balf0001a.jpg balf0002.jpg bani0002.jpg bani0004.jpg bani0005.jpg barn0001.jpg
beer0001.jpg beer0003.jpg beer0004.jpg beer0005.jpg beer0006.jpg beer0007.jpg beer0008.jpg
beer0009.jpg beer0010.jpg belv0001.jpg beth0061.jpg beth0061a.jpg beth0127.jpg beth0133.jpg
beth0141.jpg beth0149.jpg beth0149a.jpg beth0184.jpg beth0186.jpg beth0194.jpg beth0195.jpg
beth0223.jpg beth0226.jpg beth0230.jpg beth0231.jpg beth0233.jpg beth0243.jpg beth0246.jpg
beth0282.jpg bett0005.jpg bguv0102.jpg bguv0103.jpg bguv0105.jpg bleh0002.jpg bloy0001.jpg
bloy0002.jpg bloy0003.jpg bloy0004.jpg bloy0006.jpg bloy0007.jpg bqut0001.jpg bqut0001a.jpg
bqut0002.jpg bqut0002d.jpg bshe0004.jpg bshe0004a.jpg bshe0004b.jpg bshe0010.jpg bshe0010b.jpg
bshe0011.jpg bshe0020.jpg bshe0145.jpg bshe0145a.jpg bshe0148.jpg bshe0148b.jpg bshe0148c.jpg
bshe0148d.jpg bshe0148e.jpg bshe0148f.jpg bshe0152.jpg bshe0153.jpg bshe0153b.jpg bshe0155.jpg
bshe0157.jpg bshe0158.jpg bshe0160.jpg bshe0162.jpg bshe0163.jpg bshe0164.jpg bsil0001.jpg
bsil0002.jpg caes0003.jpg caes0039.jpg caes0043.jpg caes0044.jpg caes0045.jpg caes0047.jpg
caes0049.jpg caes0051.jpg caes0052.jpg caes0053.jpg caes0054.jpg caes0078.jpg caes0079.jpg
caes0119.jpg caes0129.jpg caes0130.jpg caes0145.jpg caes0149.jpg caes0443.jpg caes0679.jpg
caes0680.jpg caes0681.jpg caes0682.jpg caes0683.jpg caes0684.jpg caes0685.jpg caes0687.jpg
cana0001.jpg cape0001.jpg cape0001b.jpg cape0002.jpg cape0002b.jpg cape0003.jpg cape0003b.jpg
carm0003.jpg carm0004.jpg carm0005.jpg carm0006.jpg carm0007.jpg carm0008.jpg carm0009.jpg
carm0010.jpg chor0001.jpg dabb0001.jpg dabb0006.jpg egal0002.jpg egal0002b.jpg egal0002c.jpg
egal0002d.jpg einf0001.jpg eing0001.jpg eing0002.jpg eing0003.jpg eing0004.jpg eing0005.jpg
einn0002.jpg elat0001.jpg elat0002.jpg elus0106.jpg emma0001.jpg emma0002.jpg emma0007.jpg
emma0009.jpg firi0001.jpg firi0001b.jpg firi0001c.jpg firi0001d.jpg gado0001.jpg gaza0116.jpg
gaza0118.jpg geze0001.jpg geze0006.jpg gmiv0001a.jpg gmiv0001c.jpg gmiv0001d.jpg goph0001.jpg
habr0001.jpg hada0001.jpg hali0001.jpg hamm0001.jpg hamm0001b.jpg hamm0002.jpg hamm0003.jpg
hamm0004.jpg hamm0005.jpg hamm0006.jpg hamm0007.jpg hamm0008.jpg hamm0008a.jpg hamm0009.jpg
hamm0010.jpg hamm0010a.jpg hamm0011.jpg hamm0011a.jpg hamm0012.jpg hamm0012a.jpg hamm0013.jpg
hamm0013a.jpg hamm0014.jpg hamm0017.jpg hamm0017a.jpg hamm0018.jpg hamm0018a.jpg hamm0019.jpg
hamm0020.jpg hamm0021.jpg hamm0022.jpg hamm0023.jpg hamm0023a.jpg hamm0023b.jpg hamm0025.jpg
hamm0026.jpg hamm0026a.jpg hamm0027.jpg hamm0029.jpg hamm0030.jpg hamm0031.jpg hamm0032.jpg
hamm0033.jpg hamm0035.jpg hamm0036.jpg hamm0037.jpg hamm0038.jpg hamm0039.jpg hamm0040.jpg
hamm0046.jpg hamm0047.jpg hamm0048.jpg hamm0049.jpg hamm0050.jpg hamm0051.jpg hamm0052.jpg
hamm0053.jpg hamm0054.jpg hamm0054a.jpg hamm0054b.jpg hamm0055.jpg hamm0056.jpg hamm0057.jpg
hamm0058.jpg hamm0059.jpg hamm0061.jpg hamm0062.jpg hamm0063.jpg hamm0065.jpg hamm0066.jpg
hamm0067.jpg hamm0068.jpg hamm0069.jpg hamm0071.jpg hazo0001.jpg hazo0004.jpg hefz0001.jpg
hept0001.jpg hept0001b.jpg hept0002.jpg hept0002b.jpg hero0003.jpg hesh0004.jpg hgad0001.jpg
hgad0001a.jpg hgad0002.jpg hgad0002a.jpg hgad0002b.jpg hhan0001.jpg hkur0001.jpg htin0001.jpg
htin0003.jpg huld0001.jpg huld0002.jpg huqo0001.jpg irab0001.jpg irab0001b.jpg irab0002.jpg
irab0003.jpg isfi0002.jpg isha0001.jpg jaba0001.jpg jaba0002.jpg jaff0001.jpg jaff0009.jpg
jaff0018.jpg jaff0018b.jpg jaff0021.jpg jaff0024.jpg jaff0026.jpg jaff0027.jpg jaff0027b.jpg
jaff0028.jpg jaff0028b.jpg jaff0028c.jpg jaff0029.jpg jaff0029b.jpg jaff0030.jpg jaff0030b.jpg
jaff0031.jpg jaff0031b.jpg jaff0032.jpg jaff0032b.jpg jaff0033.jpg jaff0033b.jpg jaff0034.jpg
jaff0034b.jpg jaff0035.jpg jaff0035b.jpg jaff0036.jpg jaff0036b.jpg jaff0037.jpg jaff0037b.jpg
jaff0037c.jpg jaff0038.jpg jaff0039.jpg jaff0039b.jpg jaff0040.jpg jaff0040b.jpg jaff0041.jpg
jaff0041b.jpg jaff0041c.jpg jaff0041d.jpg jaff0042.jpg jaff0042b.jpg jaff0043.jpg jaff0043b.jpg
jaff0044.jpg jaff0044b.jpg jaff0045.jpg jaff0045b.jpg jaff0046.jpg jaff0046b.jpg jaff0048.jpg
jaff0048b.jpg jaff0049.jpg jaff0049b.jpg jaff0050.jpg jaff0050b.jpg jaff0058.jpg jaff0059.jpg
jaff0061.jpg jaff0062.jpg jaff0063.jpg jaff0083.jpg jaff0084.jpg jatt0001.jpg jera0009.jpg
jera0010.jpg jeri0002.jpg jeri0004.jpg jeri0005.jpg jeri0007.jpg jeri0011.jpg jeri0011a.jpg
jeri0012.jpg jeri0012a.jpg jeri0013.jpg jeri0014.jpg jeri0015.jpg jeri0016.jpg jeri0017.jpg
jeri0022.jpg jeru0005.jpg jeru0059.jpg jeru0060.jpg jeru0061.jpg jeru0062.jpg jeru0062a.jpg
jeru0064.jpg jeru0065.jpg jeru0092.jpg jeru0093.jpg jeru0094.jpg jeru0095.jpg jeru0097.jpg
jeru0099.jpg jeru0101.jpg jeru0125.jpg jeru0162.jpg jeru0197.jpg jeru0234.jpg jeru0235.jpg
jeru0235b.jpg jeru0236.jpg jeru0300.jpg jeru0303.jpg jeru0309.jpg jeru0309b.jpg jeru0309c.jpg
jeru0310.jpg jeru0311.jpg jeru0327.jpg jeru0350.jpg jeru0357.jpg jeru0361.jpg jeru0367.jpg
jeru0383.jpg jeru0384.jpg jeru0385.jpg jeru0386.jpg jeru0387.jpg jeru0388.jpg jeru0389.jpg
jeru0389a.jpg jeru0390.jpg jeru0391.jpg jeru0392.jpg jeru0393.jpg jeru0394.jpg jeru0395.jpg
jeru0397.jpg jeru0398.jpg jeru0399.jpg jeru0400.jpg jeru0401.jpg jeru0402.jpg jeru0403.jpg
jeru0404.jpg jeru0405.jpg jeru0406.jpg jeru0408.jpg jeru0409.jpg jeru0411.jpg jeru0412.jpg
jeru0413.jpg jeru0415.jpg jeru0416.jpg jeru0417.jpg jeru0417a.jpg jeru0418.jpg jeru0419.jpg
jeru0421.jpg jeru0422.jpg jeru0423.jpg jeru0424.jpg jeru0425.jpg jeru0430.jpg jeru0431.jpg
jeru0432.jpg jeru0433.jpg jeru0434.jpg jeru0435.jpg jeru0436.jpg jeru0437.jpg jeru0438.jpg
jeru0439.jpg jeru0440.jpg jeru0441.jpg jeru0442.jpg jeru0443.jpg jeru0460.jpg jeru0460b.jpg
jeru0468.jpg jeru0489.jpg jeru0489a.jpg jeru0491.jpg jeru0494.jpg jeru0497.jpg jeru0497b.jpg
jeru0512.jpg jeru0534.jpg jeru0535.jpg jeru0536.jpg jeru0537.jpg jeru0537b.jpg jeru0537c.jpg
jeru0538.jpg jeru0540.jpg jeru0541.jpg jeru0541a.jpg jeru0542.jpg jeru0542b.jpg jeru0543.jpg
jeru0545.jpg jeru0546.jpg jeru0547.jpg jeru0547b.jpg jeru0547c.jpg jeru0548.jpg jeru0548b.jpg
jeru0549.jpg jeru0552.jpg jeru0552b.jpg jeru0552c.jpg jeru0554.jpg jeru0554a.jpg jeru0555.jpg
jeru0556.jpg jeru0556b.jpg jeru0557.jpg jeru0557b.jpg jeru0558.jpg jeru0559.jpg jeru0560.jpg
jeru0561.jpg jeru0562.jpg jeru0563.jpg jeru0563b.jpg jeru0564.jpg jeru0564b.jpg jeru0564c.jpg
jeru0565b.jpg jeru0567.jpg jeru0567b.jpg jeru0570.jpg jeru0570a.jpg jeru0570b.jpg jeru0571.jpg
jeru0574.jpg jeru0574b.jpg jeru0579.jpg jeru0583.jpg jeru0586.jpg jeru0587.jpg jeru0588.jpg
jeru0591.jpg jeru0592.jpg jeru0598.jpg jeru0599.jpg jeru0601.jpg jeru0602.jpg jeru0603.jpg
jeru0630.jpg jeru0631.jpg jeru0708.jpg kdei0001.jpg kdei0001b.jpg kdei0002.jpg kefa0001.jpg
kefa0001b.jpg keni0001.jpg khan0001.jpg khur0001.jpg khur0002.jpg kiss0004.jpg kisu0001.jpg
kmas0001.jpg kmur0001.jpg ksus0001.jpg ktru0001.jpg lach0001.jpg mamp0003.jpg mare0140.jpg
mare0141.jpg mare0180.jpg mare0205.jpg mare0227.jpg mare0398.jpg mare0507.jpg mari0004.jpg
mart0003.jpg masa0329.jpg masa0360.jpg masa0398.jpg masa0408.jpg masa0420.jpg masa0421.jpg
masa0429.jpg masa0430.jpg masa0432.jpg masa0433.jpg masa0434.jpg masa0435.jpg masa0436.jpg
masa0437.jpg masa0438.jpg masa0439.jpg masa0440.jpg masa0441.jpg masa0441b.jpg masa0452.jpg
masa0461.jpg masa0461b.jpg masa0466.jpg masa0516.jpg masa0519.jpg masa0554.jpg masa0560.jpg
masa0560b.jpg masa0561.jpg masa0564.jpg masa0564b.jpg masa0571.jpg masa0571b.jpg masa0577.jpg
masa0577b.jpg masa0585.jpg masa0772.jpg masa0772b.jpg masa0773.jpg masa0773b.jpg masa0774.jpg
masa0776.jpg masa0778.jpg masa0795.jpg masa0796.jpg masa0853.jpg mazu0001.jpg megi0001.jpg
megi0002.jpg mero0001.jpg mgha0001.jpg mgha0001b.jpg mgha0002.jpg mher0001.jpg mikh0002.jpg
mikh0003.jpg mogh0001.jpg mtab0001.jpg mtab0002.jpg mtgr0002.jpg nabl0001.jpg nabl0001b.jpg
nabl0002.jpg nabl0002a.jpg nabl0003.jpg nabl0004.jpg nabl0005.jpg nabl0006.jpg nabl0007.jpg
nabl0009.jpg narr0007.jpg narr0008.jpg narr0009.jpg narr0010.jpg naza0002.jpg odob0001.jpg
odob0002.jpg odob0003.jpg odob0004.jpg odob0006.jpg odob0016.jpg odob0019.jpg odob0020.jpg
odob0025.jpg qast0001.jpg qast0001a.jpg raph0001.jpg raqi0001.jpg reho0014.jpg rimm0001.jpg
seba0003.jpg seba0003b.jpg sepp0001.jpg sepp0002.jpg sepp0003.jpg sepp0004.jpg sepp0005.jpg
sepp0006.jpg sepp0007.jpg sepp0008.jpg sepp0009.jpg sepp0010.jpg sepp0011.jpg sepp0012.jpg
sepp0013.jpg sepp0013b.jpg sepp0014.jpg sepp0015.jpg sepp0016.jpg sepp0017.jpg sepp0017b.jpg
sepp0018.jpg sepp0019.jpg sepp0020.jpg sepp0021.jpg sepp0022.jpg sepp0023.jpg sepp0024.jpg
sepp0031.jpg sepp0031b.jpg sepp0031c.jpg sepp0031d.jpg sepp0031e.jpg sepp0031f.jpg sepp0031g.jpg
sepp0031h.jpg sepp0034.jpg sepp0035.jpg sepp0036.jpg shap0002.jpg shel0001.jpg shik0004.jpg
shil0004.jpg shiv0003.jpg surm0001.jpg surm0002.jpg surm0003.jpg surm0004.jpg susi0001.jpg
susi0003.jpg susi0008.jpg susi0010.jpg susi0011.jpg susi0012.jpg susi0013.jpg susi0013b.jpg
susi0016.jpg tibe0001.jpg tibe0003.jpg tibe0004.jpg tibe0005.jpg tibe0012.jpg tibe0013.jpg
tibr0002.jpg tqas0001.jpg tqas0002.jpg tqas0002b.jpg tqas0003.jpg treh0001.jpg tsha0001.jpg
tsha0002.jpg tsha0003.jpg unkn0130.jpg unkn0131.jpg unkn0136.jpg wham0001.jpg yavn0001.jpg
yotv0001.jpg zoor0363.jpg zoor0414.jpg zoor0416.jpg zoor0416a.jpg zoor0460.jpg zoor0460a.jpg
zoor0463.jpg
""".split())


def _facsimile_links(app: Any, node: int) -> str:
    """Follow explicit image ownership, never incidental slot overlap."""
    api = app.api
    owners = tuple(api.L.u(node, otype="inscription"))
    membership = getattr(api.E, "in_inscription", None)
    urls = getattr(api.F, "url", None)
    if len(owners) != 1 or membership is None or urls is None:
        return ""
    links = []
    for image in membership.t(owners[0]):
        if api.F.otype.v(image) != "image" or len(membership.f(image)) != 1:
            continue
        name = urls.v(image)
        if name not in _IMAGE_PATHS:
            continue
        target = f"https://github.com/Brown-University-Library/iip-images/blob/{_IMAGE_REVISION}/{name}"
        credit = getattr(api.F, "credit", None)
        role = getattr(api.F, "credit_role", None)
        description = getattr(api.F, "description", None)
        person = credit.v(image) if credit else None
        caption = description.v(image) if description else None
        if person:
            label = (role.v(image) if role else None) or "Credit"
            caption = f"{label}: {person}"
        suffix = f" — {escape(caption)}" if caption else ""
        links.append(
            '<span class="iip-facsimile"><a class="iip-facsimile-link" '
            f'href="{target}" target="_blank" rel="noopener noreferrer">'
            f'Image {name}</a>{suffix}</span> '
        )
    return "".join(links)


def _pleiades_settlement_link(app: Any, node: int) -> str:
    """Expose only explicit single-place references, without guessing a findspot."""
    api = app.api
    owners = tuple(api.L.u(node, otype="inscription"))
    feature = getattr(api.F, "settlement_ref", None)
    if len(owners) != 1 or feature is None:
        return ""
    value = feature.v(owners[0])
    if not isinstance(value, str):
        return ""
    match = re.fullmatch(r"https?://pleiades\.stoa\.org/places/([0-9]+)", value)
    if match is None:
        return ""
    # Use HTTPS for navigation only; preserve the original native feature.
    target = f"https://pleiades.stoa.org/places/{match[1]}"
    return (
        '<a class="iip-pleiades-link" target="_blank" rel="noopener noreferrer" '
        f'href="{target}" title="Settlement reference supplied by the source">'
        "Pleiades settlement</a> "
    )


def render_sign(app: Any, options: Any, chunk: Any, n_type: str, outer: bool) -> str:
    """Render one sign without suppressing its original characters or spacing."""
    node = chunk[0]
    fmt = getattr(options, "fmt", None)
    # The standard TF browser and app.plain() may pass fmt=None while
    # displaying context.textFormat. Do not mistake that for an unknown
    # corpus layer, or the annotation overlay silently disappears.
    display_fmt = fmt or getattr(app.context, "textFormat", None)
    if display_fmt is None:
        display_fmt = app.api.T.defaultFormat
    # The app may select a non-corpus-default format while options.fmt=None.
    # Use the SAME effective format for text and source-critical badges.
    original = app.api.T.text(node, fmt=display_fmt)
    material = escape("" if original is None else str(original))
    note_html = ""
    if _is_selected_sign(app, node, display_fmt):
        for label in _sign_annotations(app, node, display_fmt):
            note_html += (
                '<span class="iip-editorial-note" role="note">'
                f"⟦{escape(label)}⟧"
                "</span>"
            )
        closings = _end_annotations(app, node, display_fmt)
    else:
        closings = []

    # Text-Fabric's after-space can belong either inside or outside the
    # source markup; it is not represented by a separate sign slot.
    after_html = ""
    if closings:
        after_feature_name = (
            f"{layer}_after" if display_fmt in {
                "text-section-normalized-full", "text-section-normalized-unicode-full"
            }
            and (layer := app.api.F.layer.v(node)) in {
                "transcription", "diplomatic", "translation", "commentary"
            }
            else _AFTER_FEATURE.get(display_fmt)
        )
        after_feature = (
            getattr(app.api.F, after_feature_name, None)
            if after_feature_name is not None else None
        )
        after_value = after_feature.v(node) if after_feature is not None else None
        if isinstance(after_value, str) and after_value and str(original).endswith(after_value):
            material = escape(str(original)[:-len(after_value)])
            after_html = f'<span class="iip-source-sign">{escape(after_value)}</span>'

    def closing_label(kind: str) -> str:
        escaped = escape(kind)
        return (
            '<span class="iip-editorial-note iip-editorial-end" role="note" '
            f'aria-label="End of {escaped}">⟦/{escaped}⟧</span>'
        )

    # For nested spans, source ownership necessarily closes the *inner*
    # non-owning spans before this space, then the owning outer spans
    # after the same space. Never invent or duplicate any whitespace.
    early = "".join(closing_label(kind) for kind, inside in closings if not inside)
    late = "".join(closing_label(kind) for kind, inside in closings if inside)
    source_link = _original_epidoc_link(app, node, display_fmt)
    if source_link:
        source_link += _pleiades_settlement_link(app, node)
        source_link += _facsimile_links(app, node)
    return (
        f'{source_link}{note_html}<span class="iip-source-sign">{material}</span>'
        f'{early}{after_html}{late}'
    )

# Do not misrepresent an arbitrary local EpiDoc source tree as a record at
# Brown's authenticated frozen revision.
_PINNED_BROWN_REVISION = "0b7dc8358ccdfd0c9391f049da4839fbd91c26e5"


def install_verified_source_links(app: Any) -> None:
    """Enable stock TF external links only for the authenticated source pin.

    The same browser app is bundled for the Agora user-local materializer. A
    source file named 'chor0001.xml' alone is not evidence of Brown provenance.
    """
    api = getattr(app, "api", None)
    record_feature = getattr(api.F, "inscription_id", None) if api is not None else None
    metadata = getattr(record_feature, "meta", {}) if record_feature is not None else {}
    app._iip_source_link_first = {}
    if metadata.get("sourceCommit") != _PINNED_BROWN_REVISION:
        for setting in ("webBase", "webFeature", "webUrl"):
            setattr(app.context, setting, None)


def install_editorial_renderer(app: Any) -> None:
    """Register one sign-only renderer in TF's existing method registry."""
    custom = getattr(app, "customMethods", None)
    plain = getattr(custom, "plainCustom", None) if custom is not None else None
    if plain is None or app.api is None:
        return
    plain["sign"] = types.MethodType(render_sign, app)


class TfApp(App):
    """IIP-TF app with native, unambiguous source-critical display notes."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        install_verified_source_links(self)
        install_editorial_renderer(self)

    def reinit(self) -> None:
        install_verified_source_links(self)
        install_editorial_renderer(self)
