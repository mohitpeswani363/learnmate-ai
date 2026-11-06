"""Shared rendering helpers for the LearnMate pages (no business logic here)."""

from __future__ import annotations

import html

import altair as alt
import pandas as pd
import streamlit as st

SOURCE_LABEL = {"verified_official": "Verified", "self_declared": "Self-declared", "simulated": "Simulated",
                "diagnostic": "Diagnostic", "derived": "LearnMate analysis", "missing": "Not saved",
                "conversation": "From our chats"}
#: Categorical slots (validated: scripts/validate_palette.js, light surface). Assigned in fixed order.
SERIES = ["#3D9BE9", "#0FFCBE", "#F5B455", "#E56B8F", "#B8B4FF", "#8FB0CC"]   # brand blue + mint first
INK, MUTED, RULE = "#E8F4FF", "#8FB0CC", "rgba(64,160,230,0.18)"


def esc(text: object) -> str:
    return html.escape(str(text if text is not None else ""))


def chip(source: str) -> str:
    return f"<span class='src src--{esc(source)}'>{esc(SOURCE_LABEL.get(source, source))}</span>"


def md(html_text: str) -> None:
    st.markdown(html_text, unsafe_allow_html=True)


def header(title: str, sub: str = "") -> None:
    md(f"<h1 class='lm-heading'>{esc(title)}</h1>" + (f"<p class='lm-sub'>{esc(sub)}</p>" if sub else ""))


def section(title: str) -> None:
    md(f"<p class='lm-section'>{esc(title)}</p>")


def meter(value: float, of: float, label: str, detail: str = "") -> str:
    """A thin progress bar with its numbers written out (never colour alone)."""
    share = 0 if not of else max(0.0, min(1.0, value / of))
    return (f"<div class='mt'><div class='mt-top'><span>{esc(label)}</span><span class='mt-num'>{esc(detail)}</span>"
            f"</div><div class='mt-track' role='img' aria-label='{esc(label)}: {esc(detail)}'>"
            f"<div class='mt-fill' style='width:{share * 100:.0f}%'></div></div></div>")


def _axis():
    return dict(labelColor=MUTED, titleColor=MUTED, gridColor=RULE, domainColor=RULE, tickColor=RULE,
                labelFont="system-ui", titleFont="system-ui")


def line_chart(df: pd.DataFrame, x: str, y: str, series: str, y_title: str, height: int = 240):
    """Lines per series with markers, legend and a tooltip on every point."""
    domain = list(dict.fromkeys(df[series]))[: len(SERIES)]
    df = df[df[series].isin(domain)]
    color = alt.Color(f"{series}:N", scale=alt.Scale(domain=domain, range=SERIES[: len(domain)]),
                      legend=alt.Legend(orient="bottom", title=None, labelColor=INK))
    base = alt.Chart(df).encode(
        x=alt.X(f"{x}:T", title=None, axis=alt.Axis(format="%d %b", **_axis())),
        y=alt.Y(f"{y}:Q", title=y_title, scale=alt.Scale(domain=[0, 100]), axis=alt.Axis(**_axis())),
        color=color,
        tooltip=[alt.Tooltip(f"{series}:N", title="Subject"), alt.Tooltip(f"{x}:T", title="Date", format="%d %b %Y"),
                 alt.Tooltip("type:N", title="Assessment"), alt.Tooltip(f"{y}:Q", title=y_title, format=".1f")])
    lines = base.mark_line(strokeWidth=2)
    points = base.mark_point(size=70, filled=True, stroke="#0C1E33", strokeWidth=2)
    return (lines + points).properties(height=height).configure_view(stroke=None).configure(background="transparent")


def bar_chart(df: pd.DataFrame, x: str, y: str, x_title: str, y_title: str, height: int = 180, max_y=None):
    """Single-series bars (one hue), value in the tooltip."""
    scale = alt.Scale(domain=[0, max_y]) if max_y else alt.Undefined
    return alt.Chart(df).mark_bar(color="#106EBE", cornerRadiusTopLeft=4, cornerRadiusTopRight=4, size=26).encode(
        x=alt.X(f"{x}:N", title=x_title, sort=None, axis=alt.Axis(labelAngle=0, **_axis())),
        y=alt.Y(f"{y}:Q", title=y_title, scale=scale, axis=alt.Axis(**_axis())),
        tooltip=[alt.Tooltip(f"{x}:N", title=x_title), alt.Tooltip(f"{y}:Q", title=y_title)],
    ).properties(height=height).configure_view(stroke=None).configure(background="transparent")


# --------------------------------------------------------------------------- illustrations (inline SVG, original)
def mascot(size: int = 150, wave: bool = True, uid: str = "m") -> str:
    """LearnMate's buddy: a friendly robot drawn for this app (inline SVG, no external assets)."""
    arm = (f"<g class='lm-wave'><path d='M128 112 q18 -10 22 -34' stroke='url(#{uid}b)' stroke-width='11' fill='none' "
           f"stroke-linecap='round'/><circle cx='151' cy='74' r='10' fill='url(#{uid}b)'/></g>") if wave else \
        f"<path d='M128 112 q14 10 16 26' stroke='url(#{uid}b)' stroke-width='11' fill='none' stroke-linecap='round'/>"
    return f"""<svg class='lm-mascot' width='{size}' height='{size}' viewBox='0 0 170 170' role='img'
 aria-label='LearnMate buddy, a friendly robot' xmlns='http://www.w3.org/2000/svg'>
<defs>
 <linearGradient id='{uid}b' x1='0' y1='0' x2='1' y2='1'><stop offset='0' stop-color='#E6F6FF'/>
  <stop offset='1' stop-color='#5FB4F0'/></linearGradient>
 <linearGradient id='{uid}v' x1='0' y1='0' x2='0' y2='1'><stop offset='0' stop-color='#0A2A4A'/>
  <stop offset='1' stop-color='#051526'/></linearGradient>
 <radialGradient id='{uid}g' cx='.5' cy='.5' r='.5'><stop offset='0' stop-color='#0FFCBE' stop-opacity='.55'/>
  <stop offset='1' stop-color='#0FFCBE' stop-opacity='0'/></radialGradient>
</defs>
<circle cx='85' cy='92' r='78' fill='url(#{uid}g)'/>
<line x1='85' y1='14' x2='85' y2='34' stroke='#8CCBF5' stroke-width='4'/>
<circle cx='85' cy='12' r='7' fill='#0FFCBE'/>
<rect x='26' y='60' width='14' height='28' rx='7' fill='url(#{uid}b)'/>
<rect x='130' y='60' width='14' height='28' rx='7' fill='url(#{uid}b)'/>
<rect x='34' y='30' width='102' height='88' rx='40' fill='url(#{uid}b)'/>
<rect x='46' y='46' width='78' height='56' rx='26' fill='url(#{uid}v)'/>
<path d='M64 74 q8 -10 16 0' stroke='#0FFCBE' stroke-width='5' fill='none' stroke-linecap='round'/>
<path d='M90 74 q8 -10 16 0' stroke='#0FFCBE' stroke-width='5' fill='none' stroke-linecap='round'/>
<path d='M74 86 q11 9 22 0' stroke='#0FFCBE' stroke-width='4' fill='none' stroke-linecap='round'/>
<path d='M52 118 h66 a14 14 0 0 1 14 14 v20 a10 10 0 0 1 -10 10 h-74 a10 10 0 0 1 -10 -10 v-20 a14 14 0 0 1 14 -14z'
 fill='url(#{uid}b)'/>
<rect x='72' y='128' width='26' height='14' rx='7' fill='#106EBE'/>
<path d='M42 122 q-16 8 -16 28' stroke='url(#{uid}b)' stroke-width='11' fill='none' stroke-linecap='round'/>
{arm}
</svg>""".replace("\n", " ")


def logo(size: int = 42) -> str:
    """Graduation-cap mark for the sidebar brand."""
    return f"""<svg width='{size}' height='{size}' viewBox='0 0 48 48' aria-hidden='true' xmlns='http://www.w3.org/2000/svg'>
<defs><linearGradient id='lgc' x1='0' y1='0' x2='1' y2='1'><stop offset='0' stop-color='#0FFCBE'/>
<stop offset='1' stop-color='#106EBE'/></linearGradient></defs>
<path d='M24 8 L45 18 L24 28 L3 18 Z' fill='url(#lgc)'/>
<path d='M12 23 v9 c0 3 6 7 12 7 s12 -4 12 -7 v-9 l-12 6 z' fill='#0B5FA8'/>
<path d='M41 20 v11' stroke='#0FFCBE' stroke-width='2.5' stroke-linecap='round'/>
<circle cx='41' cy='33' r='2.6' fill='#0FFCBE'/></svg>""".replace("\n", " ")
