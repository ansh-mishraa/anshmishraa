"""Presentation creator: topic or document -> one self-contained HTML file.

Graph:  load_brand -> outline -> critique <-> revise (self-check, capped) -> render

  * Brand rules are data (defaults < the brand guidelines in the seed folder < DATA_DIR/brand.json),
    and the critique step enforces them (bullet counts, title length, forbidden words, chart data).
  * Templates build on each other: base <- corporate <- talk (CSS and slide layouts are merged along
    the chain, the most specific one wins).
  * Charts and the cover art are generated here as inline SVG, so the single .html file has no
    external requests and opens offline.
"""

from __future__ import annotations

import hashlib
import html
import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from app.agents.common import Deps, step_retry_policy, wrap_untrusted
from app.agents.spec import GraphSpec
from app.errors import NotFoundError, ValidationAppError
from app.settings import get_settings

MAX_SOURCE_CHARS = 40_000
MAX_CHART_POINTS = 12

DEFAULT_BRAND: dict[str, Any] = {
    "name": "Lumora",
    "colors": {"primary": "#1F4E79", "accent": "#F28C28", "background": "#FFFFFF", "text": "#1B1B1B", "muted": "#6B7280"},
    "fonts": {"heading": "Georgia, 'Times New Roman', serif", "body": "'Segoe UI', Arial, sans-serif"},
    "rules": {
        "max_slides": 20, "max_bullets": 5, "max_words_per_bullet": 14, "max_title_words": 9,
        "sentence_case_titles": True, "forbidden_words": [],
    },
    "logo_svg": None,
}


# -- brand rules ---------------------------------------------------------------------


def _safe_svg(svg: str) -> str | None:
    """Only inline an SVG that cannot run code or fetch anything."""
    if re.search(r"<script|on\w+\s*=|https?://(?!www\.w3\.org)|<image|xlink:href|<foreignObject", svg, re.I):
        return None
    return svg if svg.lstrip().startswith("<svg") else None


def load_brand(data_dir: Path | None = None) -> dict[str, Any]:
    root = Path(data_dir or get_settings().data_dir)
    brand = json.loads(json.dumps(DEFAULT_BRAND))
    guide = root / "seed" / "brand" / "lumora-brand-guidelines.md"
    if guide.is_file():
        text = guide.read_text(encoding="utf-8", errors="replace")
        for name in ("primary", "accent", "background", "text", "muted"):
            m = re.search(rf"(?i)\b{name}\b[^#\n]{{0,60}}(#[0-9a-f]{{6}})\b", text)
            if m:
                brand["colors"][name] = m.group(1)
        m = re.search(r"(?i)(?:avoid|never use|forbidden|banned)[^:\n]*:\s*([^\n]+)", text)
        if m:
            brand["rules"]["forbidden_words"] = [w.strip().strip("\"'").lower() for w in re.split(r"[,;]", m.group(1)) if w.strip()]
    logo = root / "seed" / "brand" / "lumora-logo.svg"
    if logo.is_file():
        brand["logo_svg"] = _safe_svg(logo.read_text(encoding="utf-8", errors="replace"))
    custom = root / "brand.json"  # the user's own rules always win
    if custom.is_file():
        try:
            override = json.loads(custom.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ValidationAppError(f"brand.json is not valid JSON: {exc}") from exc
        for key in ("colors", "fonts", "rules"):
            brand[key].update(override.get(key, {}))
        if override.get("name"):
            brand["name"] = str(override["name"])
        if override.get("logo_svg"):
            brand["logo_svg"] = _safe_svg(str(override["logo_svg"]))
    return brand


# -- outline checks (the self-check) ---------------------------------------------------


def _words(text: str) -> list[str]:
    return re.findall(r"\S+", text)


def _numeric(v: Any) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def lint_outline(outline: dict[str, Any], rules: dict[str, Any]) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    slides = outline.get("slides", [])
    if not slides:
        issues.append({"slide": None, "problem": "the outline has no slides"})
    if len(slides) > rules["max_slides"]:
        issues.append({"slide": None, "problem": f"{len(slides)} slides; the limit is {rules['max_slides']}"})
    forbidden = [w for w in rules.get("forbidden_words", []) if w]
    for i, s in enumerate(slides):
        title = str(s.get("title", "")).strip()
        if not title:
            issues.append({"slide": i, "problem": "missing title"})
        if len(_words(title)) > rules["max_title_words"]:
            issues.append({"slide": i, "problem": f"title longer than {rules['max_title_words']} words"})
        ws = _words(title)
        if rules.get("sentence_case_titles") and len(ws) >= 3 and all(w[:1].isupper() for w in ws if w[:1].isalpha()):
            issues.append({"slide": i, "problem": "title is in Title Case; brand uses sentence case"})
        bullets = s.get("bullets", [])
        if len(bullets) > rules["max_bullets"]:
            issues.append({"slide": i, "problem": f"{len(bullets)} bullets; the limit is {rules['max_bullets']}"})
        for b in bullets:
            if len(_words(str(b))) > rules["max_words_per_bullet"]:
                issues.append({"slide": i, "problem": f"bullet over {rules['max_words_per_bullet']} words: {str(b)[:40]}..."})
        blob = " ".join([title, *map(str, bullets)]).lower()
        for w in forbidden:
            if re.search(rf"\b{re.escape(w)}\b", blob):
                issues.append({"slide": i, "problem": f"uses the word '{w}', which the brand avoids"})
        chart = s.get("chart")
        if chart:
            data = chart.get("data") if isinstance(chart, dict) else None
            points = {str(k): _numeric(v) for k, v in (data or {}).items()}
            if chart.get("type") not in {"bar", "line"} if isinstance(chart, dict) else True:
                issues.append({"slide": i, "problem": "chart type must be bar or line"})
            if len(points) < 2 or any(v is None for v in points.values()) or len(points) > MAX_CHART_POINTS:
                issues.append({"slide": i, "problem": f"chart needs 2-{MAX_CHART_POINTS} numeric points"})
    return issues


def autofix_outline(outline: dict[str, Any], rules: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Last resort when the revision cap is reached: make the outline legal, and say what was cut."""
    notes: list[str] = []
    forbidden = [w for w in rules.get("forbidden_words", []) if w]
    fixed_slides = []
    for s in outline.get("slides", [])[: rules["max_slides"]]:
        s = dict(s)
        title_words = _words(str(s.get("title", "")))[: rules["max_title_words"]]
        if rules.get("sentence_case_titles") and len(title_words) >= 3 and all(w[:1].isupper() for w in title_words if w[:1].isalpha()):
            title_words = [w if (i == 0 or w.isupper()) else w.lower() for i, w in enumerate(title_words)]
            notes.append("changed a title to sentence case")
        s["title"] = " ".join(title_words) or "Untitled"
        bullets = []
        for b in s.get("bullets", []):
            if any(re.search(rf"\b{re.escape(w)}\b", str(b), re.I) for w in forbidden):
                notes.append("removed a bullet with a word the brand avoids")
                continue
            ws = _words(str(b))
            if len(ws) > rules["max_words_per_bullet"]:
                notes.append("shortened a long bullet")
            bullets.append(" ".join(ws[: rules["max_words_per_bullet"]]))
        if len(bullets) > rules["max_bullets"]:
            notes.append("dropped extra bullets")
        s["bullets"] = bullets[: rules["max_bullets"]]
        chart = s.get("chart")
        if chart and any(i.get("slide") == 0 for i in lint_outline({"slides": [{"title": "x", "chart": chart}]}, rules) if "chart" in i["problem"]):
            notes.append("removed a chart with unusable data")
            s["chart"] = None
        fixed_slides.append(s)
    return {**outline, "slides": fixed_slides}, sorted(set(notes))


# -- svg: charts and cover art --------------------------------------------------------------


def _fmt(v: float) -> str:
    return f"{v:,.2f}".rstrip("0").rstrip(".") if v != int(v) else f"{int(v):,}"


def chart_svg(kind: str, data: dict[str, Any], colors: dict[str, str], title: str = "") -> str:
    pts = [(str(k), _numeric(v) or 0.0) for k, v in data.items()][:MAX_CHART_POINTS]
    w, h, left, bottom, top = 560, 300, 48, 46, 34
    hi = max([v for _, v in pts] + [1e-9])
    lo = min(0.0, min(v for _, v in pts))
    span = (hi - lo) or 1.0
    plot_h, plot_w = h - bottom - top, w - left - 16
    step = plot_w / len(pts)

    def y(v: float) -> float:
        return top + plot_h * (1 - (v - lo) / span)

    parts = [
        f'<svg viewBox="0 0 {w} {h}" role="img" aria-label="{html.escape(title or "chart")}" xmlns="http://www.w3.org/2000/svg">',
        f'<text x="{left}" y="20" font-size="14" font-weight="600" fill="{colors["text"]}">{html.escape(title)}</text>',
        f'<line x1="{left}" y1="{y(0):.1f}" x2="{w - 16}" y2="{y(0):.1f}" stroke="{colors["muted"]}" stroke-width="1"/>',
    ]
    if kind == "line":
        coords = [(left + step * (i + 0.5), y(v)) for i, (_, v) in enumerate(pts)]
        parts.append(f'<polyline fill="none" stroke="{colors["primary"]}" stroke-width="3" points="{" ".join(f"{x:.1f},{yy:.1f}" for x, yy in coords)}"/>')
        for (x, yy), (_, v) in zip(coords, pts):
            parts.append(f'<circle cx="{x:.1f}" cy="{yy:.1f}" r="4" fill="{colors["accent"]}"/>')
            parts.append(f'<text x="{x:.1f}" y="{yy - 9:.1f}" font-size="11" text-anchor="middle" fill="{colors["text"]}">{_fmt(v)}</text>')
    else:
        bar_w = step * 0.62
        for i, (_, v) in enumerate(pts):
            x = left + step * i + (step - bar_w) / 2
            top_y, base_y = sorted((y(v), y(0)))
            parts.append(f'<rect x="{x:.1f}" y="{top_y:.1f}" width="{bar_w:.1f}" height="{max(1.0, base_y - top_y):.1f}" rx="3" fill="{colors["primary"]}"/>')
            parts.append(f'<text x="{x + bar_w / 2:.1f}" y="{top_y - 6:.1f}" font-size="11" text-anchor="middle" fill="{colors["text"]}">{_fmt(v)}</text>')
    for i, (label, _) in enumerate(pts):
        parts.append(f'<text x="{left + step * (i + 0.5):.1f}" y="{h - 22}" font-size="11" text-anchor="middle" fill="{colors["muted"]}">{html.escape(label[:14])}</text>')
    parts.append("</svg>")
    return "".join(parts)


def cover_art_svg(colors: dict[str, str], seed: str) -> str:
    """A generated abstract illustration in the brand colours (same topic = same picture)."""
    h = hashlib.sha256(seed.encode()).digest()
    shapes = []
    for i in range(7):
        cx, cy, r = 40 + h[i] % 320, 30 + h[i + 7] % 200, 22 + h[i + 14] % 70
        fill = colors["primary"] if i % 3 == 0 else colors["accent"] if i % 3 == 1 else colors["muted"]
        shapes.append(f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="{fill}" opacity="{0.25 + (h[i + 21] % 50) / 100:.2f}"/>')
    return f'<svg viewBox="0 0 400 260" role="img" aria-label="Decorative cover art" xmlns="http://www.w3.org/2000/svg">{"".join(shapes)}</svg>'


# -- templates that build on each other -----------------------------------------------------------


@dataclass(frozen=True)
class Template:
    name: str
    extends: str | None
    css: str = ""
    layouts: dict[str, str] = field(default_factory=dict)


BASE_CSS = """
:root{--primary:{primary};--accent:{accent};--bg:{background};--text:{text};--muted:{muted};--hf:{heading};--bf:{body}}
*{box-sizing:border-box}html,body{margin:0;height:100%}body{font-family:var(--bf);background:var(--bg);color:var(--text)}
.deck{height:100vh;overflow-y:auto;scroll-snap-type:y mandatory}
section.slide{min-height:100vh;scroll-snap-align:start;padding:6vh 8vw;display:flex;flex-direction:column;justify-content:center;gap:2vh;position:relative}
h1,h2{font-family:var(--hf);color:var(--primary);margin:0}h1{font-size:clamp(2rem,5vw,3.6rem)}h2{font-size:clamp(1.5rem,3.4vw,2.4rem)}
ul{font-size:clamp(1rem,2.2vw,1.5rem);line-height:1.5;padding-left:1.2em}li{margin:.4em 0}li::marker{color:var(--accent)}
.sub{color:var(--muted);font-size:1.2rem}.row{display:flex;gap:4vw;align-items:center;flex-wrap:wrap}.row>*{flex:1 1 300px}
.logo{position:absolute;top:3vh;right:4vw;width:110px}.logo svg{width:100%;height:auto}
.notes{display:none;border-left:4px solid var(--accent);padding-left:1em;color:var(--muted)}body.show-notes .notes{display:block}
.pager{position:absolute;bottom:2vh;right:4vw;color:var(--muted);font-size:.9rem}
@media print{.deck{height:auto;overflow:visible}section.slide{min-height:auto;page-break-after:always}}
""".strip()

LAYOUTS_BASE = {
    "title": '<section class="slide title"><div class="logo">{logo}</div><div class="row"><div><h1>{title}</h1><p class="sub">{subtitle}</p></div><div class="art">{art}</div></div></section>',
    "bullets": '<section class="slide"><div class="logo">{logo}</div><h2>{title}</h2><ul>{items}</ul><aside class="notes">{notes}</aside><div class="pager">{n}</div></section>',
    "chart": '<section class="slide"><div class="logo">{logo}</div><h2>{title}</h2><div class="row"><ul>{items}</ul><figure class="chart">{chart}</figure></div><aside class="notes">{notes}</aside><div class="pager">{n}</div></section>',
}

TEMPLATES: dict[str, Template] = {
    "base": Template("base", None, BASE_CSS, LAYOUTS_BASE),
    "minimal": Template("minimal", "base", "section.slide{padding:10vh 12vw}h1,h2{font-weight:400}.logo{opacity:.7}"),
    "corporate": Template(
        "corporate", "base",
        "section.slide{border-top:10px solid var(--primary)}section.title{background:linear-gradient(135deg,#fff 60%,color-mix(in srgb,var(--accent) 18%,#fff))}h2{border-bottom:3px solid var(--accent);padding-bottom:.2em}",
    ),
    # builds on corporate: bigger type for a stage, and a two-tone title slide
    "talk": Template(
        "talk", "corporate",
        "ul{font-size:clamp(1.3rem,2.8vw,2rem)}section.title{background:var(--primary)}section.title h1,section.title .sub{color:#fff}",
        {"title": '<section class="slide title"><div class="logo">{logo}</div><div class="row"><div><h1>{title}</h1><p class="sub">{subtitle}</p></div><div class="art">{art}</div></div></section>'},
    ),
}


def resolve_template(name: str) -> tuple[str, dict[str, str], list[str]]:
    """Merge a template with everything it extends. Returns (css, layouts, chain root->leaf)."""
    if name not in TEMPLATES:
        raise ValidationAppError(f"Unknown template '{name}'. Choose from: {sorted(TEMPLATES)}")
    chain: list[Template] = []
    cur: str | None = name
    while cur:
        chain.append(TEMPLATES[cur])
        cur = TEMPLATES[cur].extends
    chain.reverse()
    css = "\n".join(t.css for t in chain if t.css)
    layouts: dict[str, str] = {}
    for t in chain:
        layouts.update(t.layouts)
    return css, layouts, [t.name for t in chain]


def render_deck(outline: dict[str, Any], brand: dict[str, Any], template: str) -> str:
    css, layouts, _ = resolve_template(template)
    colors, fonts = brand["colors"], brand["fonts"]
    for key, value in {**colors, "heading": fonts["heading"], "body": fonts["body"]}.items():
        css = css.replace("{" + key + "}", value)  # not str.format: CSS is full of braces
    esc = html.escape
    logo = brand.get("logo_svg") or ""
    title = str(outline.get("title", "Untitled"))
    parts = [layouts["title"].format(
        logo=logo, title=esc(title), subtitle=esc(str(outline.get("subtitle", ""))), art=cover_art_svg(colors, title)
    )]
    for n, s in enumerate(outline.get("slides", []), start=2):
        items = "".join(f"<li>{esc(str(b))}</li>" for b in s.get("bullets", []))
        chart = s.get("chart")
        common = {"logo": logo, "title": esc(str(s.get("title", ""))), "items": items, "notes": esc(str(s.get("notes", ""))), "n": n}
        if chart:
            parts.append(layouts["chart"].format(chart=chart_svg(chart["type"], chart["data"], colors, str(chart.get("title", ""))), **common))
        else:
            parts.append(layouts["bullets"].format(**common))
    script = "document.addEventListener('keydown',e=>{const d=document.querySelector('.deck'),h=innerHeight;if(['ArrowDown','PageDown',' '].includes(e.key)){d.scrollBy({top:h,behavior:'smooth'});e.preventDefault()}if(['ArrowUp','PageUp'].includes(e.key)){d.scrollBy({top:-h,behavior:'smooth'});e.preventDefault()}if(e.key==='n')document.body.classList.toggle('show-notes')})"
    return (
        f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{esc(title)}</title><style>{css}</style></head><body><main class=\"deck\">{''.join(parts)}</main><script>{script}</script></body></html>"
    )


def is_self_contained(doc: str) -> bool:
    """No external requests of any kind (www.w3.org is only an SVG namespace string)."""
    stripped = doc.replace("http://www.w3.org/2000/svg", "")
    return not re.search(r"""(?:src|href)\s*=\s*["']?(?:https?:)?//|url\(\s*["']?(?:https?:)?//|@import|<link\b|<script[^>]+src=|<iframe|<img\b""", stripped, re.I)


# -- graph -------------------------------------------------------------------------------------------


class DeckState(TypedDict, total=False):
    topic: str
    audience: str
    source_text: str
    template: str
    slide_count: int
    chart_data: dict[str, Any]
    brand: dict[str, Any]
    outline: dict[str, Any]
    issues: list[dict[str, Any]]
    revisions: int
    warnings: list[str]
    artifact: dict[str, Any]


def build_presentation_graph(deps: Deps) -> StateGraph:
    retry = step_retry_policy(deps.settings)
    max_rev = max(0, deps.settings.agent_max_revisions)

    async def load_brand_node(state: DeckState) -> dict[str, Any]:
        return {"brand": load_brand(deps.settings.data_dir), "revisions": 0, "warnings": []}

    def _prompt(state: DeckState) -> str:
        rules = state["brand"]["rules"]
        src = f"\nSOURCE MATERIAL:\n{wrap_untrusted(state['source_text'])}" if state.get("source_text") else ""
        data = f"\nCHART DATA to use where it fits: {json.dumps(state['chart_data'])}" if state.get("chart_data") else ""
        return (
            f"Topic: {state['topic']}\nAudience: {state.get('audience') or 'general'}\n"
            f"Slides: about {state.get('slide_count', 6)} content slides.\n"
            f"Brand rules: at most {rules['max_bullets']} bullets per slide, bullets under {rules['max_words_per_bullet']} words, "
            f"titles under {rules['max_title_words']} words in sentence case. Avoid these words: {rules.get('forbidden_words') or 'none'}.{src}{data}"
        )

    async def outline(state: DeckState) -> dict[str, Any]:
        data = await deps.llm.json(
            'Create a presentation outline. JSON: {"title": "...", "subtitle": "...", "slides": [{"title": "...", '
            '"bullets": ["..."], "notes": "speaker notes", "chart": null or {"type": "bar|line", "title": "...", '
            '"data": {"label": number}}}]}. Only use numbers that appear in the material or chart data; never invent figures.',
            _prompt(state), purpose="presentation.outline", max_tokens=2500,
        )
        if not isinstance(data, dict) or not isinstance(data.get("slides"), list):
            raise ValidationAppError("The model's outline had no slides")
        return {"outline": data}

    async def critique(state: DeckState) -> dict[str, Any]:
        final = state.get("revisions", 0) >= max_rev
        issues = lint_outline(state["outline"], state["brand"]["rules"])
        if issues and final:
            fixed, notes = autofix_outline(state["outline"], state["brand"]["rules"])
            left = lint_outline(fixed, state["brand"]["rules"])
            warnings = [*state.get("warnings", []), *notes, *(f"unresolved: {i['problem']}" for i in left)]
            return {"outline": fixed, "issues": [], "warnings": warnings}
        return {"issues": issues}

    def after_critique(state: DeckState) -> str:
        return "revise" if state.get("issues") else "render"

    async def revise(state: DeckState) -> dict[str, Any]:
        data = await deps.llm.json(
            "Fix these brand-rule problems in the outline and return the full corrected outline JSON (same shape).",
            f"PROBLEMS: {json.dumps(state['issues'])}\nOUTLINE: {json.dumps(state['outline'])}\n{_prompt(state)}",
            purpose="presentation.revise", max_tokens=2500,
        )
        if not isinstance(data, dict) or not isinstance(data.get("slides"), list):
            return {"revisions": state.get("revisions", 0) + 1}  # keep the old outline; the cap will end this
        return {"outline": data, "revisions": state.get("revisions", 0) + 1}

    async def render(state: DeckState) -> dict[str, Any]:
        doc = render_deck(state["outline"], state["brand"], state.get("template", "corporate"))
        if not is_self_contained(doc):
            raise ValidationAppError("Rendered deck is not self-contained (external reference found)")
        sha = hashlib.sha256(doc.encode()).hexdigest()
        out_dir = Path(deps.settings.data_dir) / "artifacts"
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / f"presentation-{sha[:16]}.html"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(doc, encoding="utf-8")
        tmp.replace(path)  # same content = same file, so a re-run writes nothing new
        _, _, chain = resolve_template(state.get("template", "corporate"))
        await deps.emit("artifact_written", {"path": str(path)})
        return {"artifact": {"path": str(path), "bytes": len(doc.encode()), "sha256": sha, "slides": len(state["outline"]["slides"]) + 1,
                             "template": state.get("template", "corporate"), "template_chain": chain, "self_contained": True}}

    g = StateGraph(DeckState)
    g.add_node("load_brand", load_brand_node)
    g.add_node("outline", outline, retry_policy=retry)
    g.add_node("critique", critique)
    g.add_node("revise", revise, retry_policy=retry)
    g.add_node("render", render, retry_policy=retry)
    g.add_edge(START, "load_brand")
    g.add_edge("load_brand", "outline")
    g.add_edge("outline", "critique")
    g.add_conditional_edges("critique", after_critique, ["revise", "render"])
    g.add_edge("revise", "critique")
    g.add_edge("render", END)
    return g


def normalize_input(data: dict[str, Any]) -> dict[str, Any]:
    topic = str(data.get("topic") or "").strip()
    text = str(data.get("source_text") or "")
    path = str(data.get("source_path") or "")
    if path and not text:
        text = _read_source(path)
    if not topic and not text:
        raise ValidationAppError("Give a topic and/or source material (source_text or source_path).")
    template = str(data.get("template") or "corporate")
    resolve_template(template)  # validates the name
    chart_data = data.get("chart_data") or {}
    if chart_data and (not isinstance(chart_data, dict) or any(_numeric(v) is None for v in chart_data.values())):
        raise ValidationAppError("chart_data must be an object of label -> number")
    count = int(data.get("slide_count") or 6)
    return {
        "topic": topic or text[:80].strip(), "audience": str(data.get("audience") or ""),
        "source_text": text[:MAX_SOURCE_CHARS], "template": template,
        "slide_count": max(1, min(count, 20)), "chart_data": chart_data,
    }


def _read_source(path: str) -> str:
    """Source documents must sit inside the workspace boundary and not in a denied folder."""
    from app.knowledge.boundary import path_is_allowed
    from app.knowledge.loaders import load_document
    from app.services.files import FileService

    resolved = FileService().resolve_allowed(path)
    if not path_is_allowed(resolved):
        raise NotFoundError(f"Document not available: {path}")
    return load_document(resolved).text


def to_result(values: dict[str, Any]) -> dict[str, Any]:
    outline = values.get("outline", {})
    return {
        "title": outline.get("title"), "artifact": values.get("artifact"),
        "slide_titles": [s.get("title") for s in outline.get("slides", [])],
        "warnings": values.get("warnings", []),
    }


SPEC = GraphSpec(
    kind="presentation",
    description="Build a self-contained HTML presentation in the brand style from a topic or document.",
    build=build_presentation_graph,
    nodes=("load_brand", "outline", "critique", "render"),
    normalize_input=normalize_input,
    to_result=to_result,
    patchable=("template", "slide_count", "audience"),
)
