"""
dashboard_app.py
University DGBI System — professional frontend redesign.

Preserves the existing PostgreSQL role connections, governance enforcement,
queries, calculations and dashboard functionality. Adds a real multi-page
navigation architecture so the UI matches the approved mockups:

    theme.py (design tokens, inline)
      -> shared components (sidebar_nav, topbar, metric_card, data_table)
        -> NAV_CONFIG (role -> ordered list of pages, with icons)
          -> one render_* function per page
            -> existing PostgreSQL data layer (try_query, get_engine)

Run:
    streamlit run etl/dashboard_app.py
"""

import hashlib
import hmac
import html
import io
import json
import logging
import os
import re
import secrets
import time
from urllib.parse import unquote

import pandas as pd
import plotly.express as px
import streamlit as st
import plotly.graph_objects as go
from sqlalchemy import create_engine, text
from dotenv import dotenv_values
from fpdf import FPDF
from sqlalchemy.exc import DBAPIError
from streamlit import config as st_config

from db import role_url

log = logging.getLogger("dgbi")
ENV_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env")

st.set_page_config(
    page_title="University DGBI System",
    page_icon=None,
    layout="wide",
    initial_sidebar_state="expanded",
)

# ---------------------------------------------------------------------------
# Roles
# ---------------------------------------------------------------------------

# These keys MUST match the role_key values allowed by the
# dgbi_users_role_check CONSTRAINT in dgbi_auth_setup.sql. If the two ever
# drift apart, login fails with "invalid DGBI role assignment" because the
# app cannot map the person's stored role onto a governed database role.
# Passwords are not in the code: get_engine reads <ROLE>_PASSWORD from .env.
ROLES = {
    "Registry": "registry_role",
    "Bursary": "bursary_role",
    "HR": "hr_role",
    "Exams Office": "exams_role",
    "Research Office": "research_role",
    "University Management": "management_role",
}

ROLE_SUBTITLES = {
    "Registry": "Monitor student enrolment and admissions across all faculties.",
    "Bursary": "Track fee collection and revenue across all sessions.",
    "HR": "Monitor staffing levels and compensation across departments.",
    "Exams Office": "Track examination performance and pass rates by session.",
    "Research Office": "Monitor research output and funding trends over time.",
    "University Management": "A unified, cross-domain view of the university's key metrics.",
}

ROLE_SHORT = {
    "Registry": "Registry",
    "Bursary": "Bursary",
    "HR": "Human Resources",
    "Exams Office": "Exams Office",
    "Research Office": "Research Office",
    "University Management": "University Management",
}

# Application-level users are stored in PostgreSQL (dgbi_users). Each user maps
# to one of the governed database roles, so the person's identity and the
# database permission boundary remain separate concerns.


# ---------------------------------------------------------------------------
# Navigation config — one place that decides what each role sees.
# Every entry is (page_id, label, icon_glyph). Icons are plain unicode glyphs
# so no HTML/SVG injection is needed inside st.button labels.
# ---------------------------------------------------------------------------

ICON = {
    "dashboard": "dashboard",
    "students": "groups",
    "admissions": "person_add",
    "enrolment": "school",
    "financials": "payments",
    "staffing": "badge",
    "exams": "fact_check",
    "research": "science",
    "reports": "description",
    "settings": "settings",
    "audit": "history",
    "access": "admin_panel_settings",
    "quality": "verified",
    "review": "join_inner",
    "profile": "person_search",
    "users": "manage_accounts",
}

# Sidebar is grouped into sections (Overview / Academic / Administration /
# Intelligence / Governance / System), per the institutional-BI structure:
# each role only sees the groups and items it's authorized for. A single-office
# role's Dashboard already is its office's page (see PAGE_RENDERERS), so that
# page isn't listed a second time under another name.
NAV_CONFIG = {
    "registry_role": [
        ("Overview", [("dashboard", "Dashboard")]),
        ("Academic", [("students", "Students"), ("admissions", "Admissions")]),
        ("Intelligence", [("reports", "Reports")]),
        ("System", [("settings", "Settings")]),
    ],
    "bursary_role": [
        ("Overview", [("dashboard", "Dashboard")]),
        ("Intelligence", [("reports", "Reports")]),
        ("System", [("settings", "Settings")]),
    ],
    "hr_role": [
        ("Overview", [("dashboard", "Dashboard")]),
        ("Intelligence", [("reports", "Reports")]),
        ("System", [("settings", "Settings")]),
    ],
    "exams_role": [
        ("Overview", [("dashboard", "Dashboard")]),
        ("Intelligence", [("reports", "Reports")]),
        ("System", [("settings", "Settings")]),
    ],
    "research_role": [
        ("Overview", [("dashboard", "Dashboard")]),
        ("Intelligence", [("reports", "Reports")]),
        ("System", [("settings", "Settings")]),
    ],
    "management_role": [
        ("Overview", [("dashboard", "Dashboard")]),
        ("Academic", [("students", "Students"), ("profile", "Student Profile"), ("admissions", "Admissions"),
                      ("enrolment", "Enrolment"), ("exams", "Examinations")]),
        ("Administration", [("financials", "Finance"), ("staffing", "Human Resources"),
                             ("research", "Research")]),
        ("Intelligence", [("reports", "Reports")]),
        ("Governance", [("quality", "Data Quality"), ("review", "Match Review"),
                        ("audit", "Audit Logs"), ("access", "Access Control"), ("users", "User Management")]),
        ("System", [("settings", "Settings")]),
    ],
}

PAGE_SUBTITLES = {
    "students": "Search and review student records for your faculties.",
    "admissions": "Recent admissions activity across sessions.",
    "enrolment": "Student population and enrolment trends across faculties.",
    "financials": "Fee collection and payment activity across sessions.",
    "staffing": "Staff distribution, salaries and departmental composition.",
    "exams": "Score distribution and pass-rate indicators.",
    "research": "Research activity and funding trends over time.",
    "reports": "Generate and export standard reports for this role.",
    "settings": "Dashboard, notification and account preferences.",
    "audit": "Who signed in, viewed, exported and changed what, and when.",
    "access": "What each role can read and change, read live from PostgreSQL.",
    "quality": "What every warehouse load found wrong in the source data, and how records were linked.",
    "review": "Records the loader would not link on its own. Your decision is applied on the next load.",
    "profile": "One student across Registry, Exams and Bursary, and how their records were reconciled.",
    "users": "Dashboard accounts: roles, access and sign-in security.",
}

# A single categorical color sequence so every chart across every page uses
# the same palette, matching the mockup's consistent legend colors.
CHART_COLORS = ["#356FE8", "#23B26D", "#7B61FF", "#D99A2B", "#E25B63", "#5B8DEF"]
# Plotly Express picks colors when a figure is built, so set them as its default.
px.defaults.color_discrete_sequence = CHART_COLORS

# ---------------------------------------------------------------------------
# Theme
# ---------------------------------------------------------------------------

def cookie(name: str) -> str | None:
    """A browser cookie as sent when this page was loaded (st.context.cookies
    is a snapshot from page load, so it never reflects later writes)."""
    value = st.context.cookies.get(name)
    return unquote(value) if value else None


def write_cookies(cookies: dict):
    """Set browser cookies from Python: {name: (value, max_age_seconds)}, or
    {name: None} to delete one. Streamlit has no cookie-writing API, so this
    emits a tiny script; the hidden-script CSS rule keeps it out of the layout."""
    secure = "; secure" if (st.context.url or "").startswith("https:") else ""
    lines = []
    for name, entry in cookies.items():
        if entry is None:
            lines.append(f'document.cookie = "{name}=; path=/; max-age=0; samesite=strict{secure}";')
        else:
            value, max_age = entry
            literal = json.dumps(str(value)).replace("<", "\\u003c")   # can't close the <script>
            lines.append(
                f'document.cookie = "{name}=" + encodeURIComponent({literal})'
                f' + "; path=/; max-age={int(max_age)}; samesite=strict{secure}";'
            )
    st.html("<script>" + "".join(lines) + "</script>", unsafe_allow_javascript=True)


ONE_YEAR = 365 * 24 * 3600

LANDING_PAGES = {"Dashboard": "dashboard", "Reports": "reports"}


def prefs() -> dict:
    """Settings-page preferences. Kept outside widget state, which Streamlit
    discards whenever the Settings page isn't on screen (so the old
    checkboxes silently reset and nothing ever read them)."""
    if "prefs" not in st.session_state:
        landing = cookie("dgbi_landing")
        st.session_state.prefs = {
            "show_deltas": True,
            "notify_etl": True,
            "notify_quality": True,
            "landing": landing if landing in LANDING_PAGES.values() else "dashboard",
        }
    return st.session_state.prefs

if "theme" not in st.session_state:
    st.session_state.theme = cookie("dgbi_theme") if cookie("dgbi_theme") in ("Dark", "Light") else "Dark"

THEMES = {
    "Dark": {
        "bg": "#08111F",
        "sidebar": "#0B172A",
        "panel": "#101E33",
        "panel2": "#13243C",
        "border": "#1E2E46",
        "text": "#F4F7FB",
        "muted": "#8EA0B8",
        "accent": "#356FE8",
        "accent2": "#5B8DEF",
        "success": "#23B26D",
        "danger": "#E25B63",
        "warning": "#D99A2B",
        "input": "#0C1A2E",
        "chart_grid": "rgba(255,255,255,0.07)",
        "table_head": "#152741",
        "shadow": "0 2px 10px rgba(0,0,0,0.16)",
    },
    "Light": {
        "bg": "#EEF3F8",
        "sidebar": "#F8FAFC",
        "panel": "#FFFFFF",
        "panel2": "#F2F6FA",
        "border": "#D8E0EA",
        "text": "#172033",
        "muted": "#68758A",
        "accent": "#2459C5",
        "accent2": "#3C73DF",
        "success": "#168A54",
        "danger": "#C83F4B",
        "warning": "#A96D09",
        "input": "#FFFFFF",
        "chart_grid": "#E6EBF2",
        "table_head": "#F1F5F9",
        "shadow": "0 4px 16px rgba(31,50,81,0.06)",
    },
}

T = THEMES[st.session_state.theme]


def sync_native_theme():
    """Point Streamlit's own widgets (inputs, selects, tables, popovers) at the
    same palette as our CSS.

    Without this, Streamlit kept its default light theme underneath the custom
    dark CSS, so every select box, table and pager button rendered as a white
    block. Streamlit sends the theme at the start of each run, so after a change
    we rerun once to deliver it.
    """
    wanted = {
        "theme.base": st.session_state.theme.lower(),
        "theme.primaryColor": T["accent"],
        "theme.backgroundColor": T["bg"],
        "theme.secondaryBackgroundColor": T["input"],
        "theme.textColor": T["text"],
        "theme.borderColor": T["border"],
        "theme.dataframeHeaderBackgroundColor": T["table_head"],
        "theme.baseRadius": "8px",
        "theme.showWidgetBorder": True,
        "theme.sidebar.backgroundColor": T["sidebar"],
        "theme.sidebar.secondaryBackgroundColor": T["panel2"],
    }
    # ponytail: theme config is process-wide, so two people using the app at
    # once with different themes would flip each other's widgets on their next
    # click. Fine for a single-user demo; per-session theming would need
    # Streamlit's config.toml [theme.light]/[theme.dark] plus its own switcher.
    stale = {k: v for k, v in wanted.items() if st.get_option(k) != v}
    if stale:
        for key, value in stale.items():
            st_config.set_option(key, value)
        st.rerun()


sync_native_theme()


def md_escape(value) -> str:
    """Data shown through a Markdown-rendering widget (st.markdown, radio
    labels, alerts) as literal text: no links, images or formatting can be
    smuggled in through a name or a source record."""
    return re.sub(r"([\\`*_{}\[\]()<>#+\-.!|~:])", r"\\\1", str(value))


def html_md(content: str) -> None:
    """Render raw HTML through st.markdown, safely.

    ROOT CAUSE of the literal "</div>" text appearing on screen:
    Streamlit's markdown parser treats a blank OR whitespace-only line inside
    a raw-HTML block as the END of that block. Everything after it is then
    re-parsed as plain markdown and, because it is still indented, renders as
    an escaped code block.

    Our HTML is built from indented multi-line f-strings, so any conditional
    value that substitutes to "" leaves a whitespace-only line. Example:
    section_header("Gender summary") with no caption makes {caption_html} ""
    -> whitespace-only line -> the closing </div> renders as visible text.

    Collapsing all whitespace between tags means Streamlit always receives a
    single line, so the bug cannot occur regardless of future edits.
    """
    collapsed = re.sub(r">\s+<", "><", content.strip())
    st.markdown(collapsed, unsafe_allow_html=True)


CSS_VAR_KEYS = ["bg", "sidebar", "panel", "panel2", "border", "text", "muted",
                "accent", "accent2", "success", "danger", "warning", "shadow",
                "input", "chart_grid"]


def css_vars(palette: dict) -> str:
    return " ".join(f"--{key}: {palette[key]};" for key in CSS_VAR_KEYS)


def inject_css():
    st.markdown(
        f"""
        <style>
        :root {{
            {css_vars(T)}
            --nav-h: 64px;
        }}

        /* Both palettes, keyed on <html data-dgbi-theme>, so the theme toggle
           can recolor the page in the browser the moment it's clicked instead
           of waiting for Streamlit's reruns. */
        :root[data-dgbi-theme="Dark"] {{ {css_vars(THEMES["Dark"])} }}
        :root[data-dgbi-theme="Light"] {{ {css_vars(THEMES["Light"])} }}

        /* Only while switching theme: ease the surfaces that change color.
           A curated list, not `*`: easing every element at once (~1,000
           transitions) made the switch stutter. */
        html.theme-switching :is(
            .stApp, [data-testid="stHeader"], [data-testid="stMain"],
            section[data-testid="stSidebar"], [data-testid="stSidebarContent"],
            .metric-card, [class*="st-key-card_"], .panel, .page-head *, .section-head *,
            .card-title, .card-caption, .nav-group-label, .topbar-brand *,
            section[data-testid="stSidebar"] .stButton button,
            .st-key-topbar button, .st-key-topbar [data-baseweb="input"],
            .st-key-topbar [data-baseweb="base-input"], .st-key-topbar input,
            [data-testid="stAppDeployButton"] button, [data-baseweb="input"],
            [data-testid="stTextInputRootElement"],
            [data-baseweb="select"] > div, [data-baseweb="base-input"],
            [data-testid="stMarkdownContainer"], [data-testid="stCaptionContainer"],
            [data-testid="stWidgetLabel"], [data-baseweb="tab"], .js-plotly-plot text,
            .js-plotly-plot .gridlayer path, .js-plotly-plot .zerolinelayer path,
            .js-plotly-plot path.xline, .js-plotly-plot path.yline
        ) {{
            transition: background-color .35s ease, color .35s ease, border-color .35s ease,
                        fill .35s ease, stroke .35s ease !important;
        }}

        html.theme-switching [role="tooltip"],
        html.theme-switching [data-testid="stTooltipContent"] {{
            display: none !important;
        }}

        /* Native widgets that sit on our surfaces follow the CSS palette, so
           they switch with the page instead of a rerun later. */
        [data-testid="stTextInputRootElement"],
        .st-key-topbar [data-baseweb="input"],
        .st-key-topbar [data-baseweb="base-input"],
        [data-baseweb="select"] > div,
        [data-testid="stTextInput"] [data-baseweb="input"],
        [data-testid="stTextInput"] [data-baseweb="base-input"] {{
            background-color: var(--input) !important;
            border-color: var(--border) !important;
        }}

        .st-key-topbar input, [data-baseweb="select"] > div, [data-testid="stTextInput"] input {{
            color: var(--text) !important;
        }}

        .st-key-topbar input::placeholder, [data-testid="stTextInput"] input::placeholder {{
            color: var(--muted) !important;
        }}

        .st-key-topbar .stButton button,
        .st-key-topbar [data-testid="stPopoverButton"] {{
            background-color: var(--panel2) !important;
            border-color: var(--border) !important;
            color: var(--text) !important;
        }}

        [data-testid="stMarkdownContainer"], [data-testid="stWidgetLabel"] p, [data-baseweb="tab"] p {{
            color: var(--text);
        }}

        [data-testid="stCaptionContainer"] {{
            color: var(--muted) !important;
        }}

        /* Charts are drawn theme-neutral (see chart_layout); their text, grid
           and axis colors come from here, so a theme switch never rebuilds them. */
        .js-plotly-plot .main-svg text {{
            fill: var(--muted) !important;
        }}

        .js-plotly-plot .main-svg text.legendtext, .js-plotly-plot .main-svg text.bartext {{
            fill: var(--text) !important;
        }}

        .js-plotly-plot .main-svg text.slicetext {{
            fill: #FFFFFF !important;
        }}

        .js-plotly-plot .main-svg text.annotation-text {{
            fill: {CHART_COLORS[4]} !important;
        }}

        .js-plotly-plot .gridlayer path, .js-plotly-plot .zerolinelayer path {{
            stroke: var(--chart_grid) !important;
        }}

        .js-plotly-plot path.xline, .js-plotly-plot path.yline {{
            stroke: var(--border) !important;
        }}

        html, body, [class*="css"] {{
            font-family: Inter, ui-sans-serif, -apple-system, BlinkMacSystemFont,
                         "Segoe UI", sans-serif;
        }}

        /* No visible scrollbars anywhere (content still scrolls). */
        * {{
            scrollbar-width: none;
        }}

        *::-webkit-scrollbar {{
            display: none;
            width: 0;
            height: 0;
        }}

        /* ---------- App frame ----------
           Top bar and sidebar share one color and form an L-shaped frame; the
           page sits inside it as a rounded panel. */
        .stApp {{
            background: var(--sidebar);
            color: var(--text);
        }}

        [data-testid="stMain"] {{
            margin-top: var(--nav-h);
            height: calc(100dvh - var(--nav-h)) !important;
            background: var(--bg);
            border-top: 1px solid var(--border);
        }}

        @media (min-width: 769px) {{
            .stApp:has(section[data-testid="stSidebar"]) [data-testid="stMain"] {{
                border-left: 1px solid var(--border);
                border-top-left-radius: 18px;
            }}
        }}

        section[data-testid="stSidebar"], [data-testid="stSidebarContent"] {{
            background-color: var(--sidebar) !important;
            border-right: 0 !important;
        }}

        section[data-testid="stSidebar"] {{
            margin-top: var(--nav-h);
            height: calc(100dvh - var(--nav-h)) !important;
        }}

        /* The shield in the top bar toggles the sidebar, so Streamlit's own
           collapse/expand arrows (and the header strip that held them) go. */
        [data-testid="stSidebarHeader"], [data-testid="stExpandSidebarButton"] {{
            display: none !important;
        }}

        /* ROOT CAUSE of elements rendering on top of each other: Streamlit
           gives every markdown container margin-bottom:-1rem to cancel a
           trailing <p> margin. html_md blocks have no <p>, so that negative
           margin pulled the next element 16px up over them (sidebar buttons
           covering group labels, charts touching KPI cards). */
        [data-testid="stMarkdownContainer"]:not(:has(> p, > ul, > ol, > h1, > h2, > h3, > h4)) {{
            margin-bottom: 0 !important;
        }}

        /* The motion <script> block is empty but would still take a layout gap. */
        .stElementContainer:has(> [data-testid="stHtml"] > script:only-child) {{
            display: none;
        }}

        .block-container {{
            max-width: 1440px;
            padding: 12px 2.5rem 3rem;
        }}

        #MainMenu, footer {{
            display: none;
        }}

        /* ---------- Top bar ----------
           Streamlit's header (which holds the Deploy button) becomes a
           full-width bar above the sidebar. Our own controls live in one
           fixed .st-key-topbar layer: brand left, search centered, actions
           right (left of Deploy). */
        [data-testid="stHeader"] {{
            position: fixed !important;
            left: 0 !important;
            right: 0;
            width: 100% !important;
            height: var(--nav-h);
            background: var(--sidebar);
            z-index: 999992;
        }}

        [data-testid="stToolbar"] {{
            top: 0;
            height: var(--nav-h);
            right: 1.25rem;
            display: flex;
            align-items: center;
        }}

        [data-testid="stAppDeployButton"] button {{
            height: 38px;
            padding: 0 16px;
            border: 1px solid var(--border) !important;
            border-radius: 8px;
            background: var(--panel2) !important;
            color: var(--text) !important;
            font-weight: 650;
        }}

        .st-key-topbar {{
            position: fixed;
            inset: 0 0 auto 0;
            height: var(--nav-h);
            z-index: 999993;
            pointer-events: none;
            display: block;
        }}

        .st-key-topbar > * {{
            pointer-events: auto;
        }}

        .topbar-brand {{
            position: fixed;
            top: 0;
            left: 18px;
            height: var(--nav-h);
            display: flex;
            align-items: center;
            gap: 12px;
        }}

        .topbar-brand .brand-mark {{
            border: 0;
            padding: 0;
            font: inherit;
        }}

        .topbar-brand button.brand-mark {{
            cursor: pointer;
            transition: transform .15s ease, box-shadow .15s ease, background-color .15s ease;
        }}

        .topbar-brand button.brand-mark:hover {{
            transform: scale(1.06);
            box-shadow: 0 0 0 4px color-mix(in srgb, var(--accent) 25%, transparent);
        }}

        .topbar-brand button.brand-mark:active {{
            transform: scale(.96);
        }}

        .st-key-topsearch {{
            position: absolute !important;
            top: 0;
            left: 50%;
            transform: translateX(-50%);
            /* Centered, and shrinks so it never reaches the action buttons. */
            width: clamp(160px, calc(100vw - 880px), 440px) !important;
            height: var(--nav-h);
            justify-content: center;
        }}

        /* Dev-mode role picker joined to the search bar as one control. The
           bar widens for it, but never past the action buttons on the right. */
        .st-key-topsearch:has([data-testid="stPopover"]) {{
            width: clamp(160px, calc(100vw - 880px), 580px) !important;
            gap: 0 !important;
        }}
        .st-key-topsearch:has([data-testid="stPopover"]) [data-testid="stTextInputRootElement"] {{
            border-top-right-radius: 0 !important;
            border-bottom-right-radius: 0 !important;
        }}
        .st-key-topsearch [data-testid="stPopover"] button {{
            height: 38px;
            min-height: 38px;
            margin-left: -1px;
            white-space: nowrap;
            border-top-left-radius: 0 !important;
            border-bottom-left-radius: 0 !important;
        }}

        .st-key-topnav {{
            position: absolute !important;
            top: 0;
            right: 8.5rem;
            height: var(--nav-h);
            width: auto !important;
            align-items: center;
            justify-content: flex-end;
            flex-wrap: nowrap;
        }}

        /* A help tooltip ("Notifications") shouldn't hang over its own open popover. */
        body:has([data-testid="stPopoverButton"][aria-expanded="true"]) [role="tooltip"],
        body:has([data-testid="stPopoverButton"][aria-expanded="true"]) [data-testid="stTooltipContent"] {{
            display: none !important;
        }}

        /* Streamlit's run status ("Running…", "Source file changed · Rerun")
           lives in the header toolbar, under our navbar; float it bottom-right. */
        [data-testid="stStatusWidget"] {{
            position: fixed;
            right: 20px;
            bottom: 20px;
            z-index: 999992;
            padding: 6px 12px;
            border-radius: 10px;
            background: var(--panel);
            border: 1px solid var(--border);
            box-shadow: var(--shadow);
        }}

        /* ...but only the file-change notice (it has Rerun buttons); the
           per-click "running" indicator would just flash a pill each rerun. */
        [data-testid="stStatusWidget"]:not(:has(button)) {{
            display: none;
        }}

        .st-key-topnav .stButton button,
        .st-key-topnav [data-testid="stPopover"] button {{
            height: 38px;
            min-height: 38px;
            white-space: nowrap;
        }}

        .st-key-topbar [data-testid="stTextInput"] input {{
            height: 38px;
        }}

        /* ---------- Sidebar ---------- */
        [data-testid="stSidebarUserContent"] {{
            padding-top: 8px !important;
        }}

        section[data-testid="stSidebar"] [data-testid="stVerticalBlock"] {{
            gap: 2px;
        }}

        .brand-mark {{
            width: 40px;
            height: 40px;
            border-radius: 10px;
            display: grid;
            place-items: center;
            background: var(--accent);
            color: white;
            flex: 0 0 auto;
        }}

        .brand-name {{
            font-size: 15px;
            line-height: 1.25;
            font-weight: 750;
            color: var(--text);
            white-space: nowrap;
        }}

        .brand-sub {{
            margin-top: 3px;
            font-size: 11px;
            line-height: 1.35;
            color: var(--muted);
            white-space: nowrap;
        }}

        .nav-group-label {{
            color: var(--muted);
            font-size: 11px;
            font-weight: 700;
            text-transform: uppercase;
            letter-spacing: .08em;
            padding: 16px 12px 6px;
        }}

        section[data-testid="stSidebar"] .stButton button {{
            justify-content: flex-start;
            background: transparent;
            border: 1px solid transparent;
            color: var(--muted);
            font-size: 14px;
            font-weight: 600;
            border-radius: 8px;
            padding: 8px 12px;
            min-height: 40px;
        }}

        section[data-testid="stSidebar"] .stButton button > div,
        section[data-testid="stSidebar"] .stButton button > div > span {{
            justify-content: flex-start;
            width: 100%;
            gap: 10px;
        }}

        section[data-testid="stSidebar"] .stButton button:hover {{
            background: var(--panel2);
            color: var(--text);
        }}

        section[data-testid="stSidebar"] .stButton button[kind="primary"] {{
            background: var(--accent);
            border-color: var(--accent);
            color: white;
        }}

        section[data-testid="stSidebar"] .stButton button {{
            transition: background-color .18s ease, color .18s ease, border-color .18s ease;
        }}

        /* Rail labels: one tooltip element positioned from the hovered icon's
           real on-screen rect (see MOTION_JS), so it can't drift when the
           rail is scrolled. */
        .rail-tip {{
            position: fixed;
            z-index: 1000000;
            padding: 6px 10px;
            border-radius: 6px;
            background: var(--panel2);
            border: 1px solid var(--border);
            color: var(--text);
            box-shadow: var(--shadow);
            font-size: 14px;
            white-space: nowrap;
            pointer-events: none;
            opacity: 0;
            transform: translate(-4px, -50%);
            transition: opacity .12s ease, transform .12s ease;
        }}

        .rail-tip.show {{
            opacity: 1;
            transform: translate(0, -50%);
        }}

        /* ---------- Collapsed sidebar = icon rail ----------
           Streamlit's collapse slides the sidebar fully off-screen; on desktop
           we keep a narrow rail of nav icons instead. */
        @media (min-width: 769px) {{
            section[data-testid="stSidebar"] {{
                transition: min-width .28s ease, max-width .28s ease, width .28s ease !important;
            }}

            /* Fixed widths: 300px open, 76px rail; no drag-to-resize. */
            section[data-testid="stSidebar"][aria-expanded="true"] {{
                width: 300px !important;
                min-width: 300px !important;
                max-width: 300px !important;
            }}

            section[data-testid="stSidebar"] div[style*="-resize"] {{
                display: none !important;
            }}

            section[data-testid="stSidebar"][aria-expanded="false"] {{
                transform: none !important;
                width: 76px !important;
                min-width: 76px !important;
                max-width: 76px !important;
            }}

            section[data-testid="stSidebar"][aria-expanded="false"] [data-testid="stSidebarContent"] {{
                overflow-x: hidden;
                padding-left: 0 !important;
                padding-right: 0 !important;
            }}

            section[data-testid="stSidebar"][aria-expanded="false"] [data-testid="stSidebarUserContent"] {{
                padding-left: 0 !important;
                padding-right: 0 !important;
                margin: 0 !important;
                width: 76px !important;
            }}

            /* Everything in the rail sits on its 76px centerline. */
            section[data-testid="stSidebar"][aria-expanded="false"] [data-testid="stSidebarUserContent"] [data-testid="stVerticalBlock"] {{
                align-items: center;
            }}

            section[data-testid="stSidebar"][aria-expanded="false"] .nav-group-label {{
                font-size: 0;
                padding: 0;
                height: 1px;
                width: 44px;
                margin: 10px auto;
                background: var(--border);
            }}

            section[data-testid="stSidebar"][aria-expanded="false"] .stButton button {{
                justify-content: center;
                padding: 8px 0;
                width: 44px;
                min-width: 44px;
                display: flex;  /* inline-flex ignores margin:auto centering */
                margin: 0 auto;
            }}

            section[data-testid="stSidebar"][aria-expanded="false"] .stButton button > div,
            section[data-testid="stSidebar"][aria-expanded="false"] .stButton button > div > span {{
                justify-content: center;
            }}

            section[data-testid="stSidebar"][aria-expanded="false"] .stButton button [data-testid="stMarkdownContainer"] {{
                display: none;
            }}
        }}

        /* ---------- Motion ---------- */
        @media (prefers-reduced-motion: reduce) {{
            *, *::before, *::after {{
                transition: none !important;
                animation: none !important;
            }}
        }}

        /* ---------- Page header ---------- */
        .page-head {{
            margin-bottom: 24px;
        }}

        .page-kicker {{
            color: var(--muted);
            font-size: 12px;
            font-weight: 700;
            text-transform: uppercase;
            letter-spacing: .09em;
            margin-bottom: 6px;
        }}

        .page-title {{
            color: var(--text);
            font-size: 30px;
            line-height: 1.15;
            font-weight: 760;
            letter-spacing: -0.03em;
        }}

        .page-sub {{
            color: var(--muted);
            font-size: 14px;
            margin-top: 6px;
        }}

        .muted {{
            color: var(--muted) !important;
        }}

        /* ---------- KPI cards ---------- */
        .metric-card {{
            background: var(--panel);
            border: 1px solid var(--border);
            border-radius: 12px;
            padding: 20px 22px;
            min-height: 124px;
            box-shadow: var(--shadow);
            transition: transform .2s ease, box-shadow .2s ease, border-color .2s ease;
        }}

        .metric-card:hover {{
            transform: translateY(-3px);
            border-color: color-mix(in srgb, var(--accent) 45%, var(--border));
            box-shadow: 0 12px 28px rgba(0,0,0,.18);
        }}

        .metric-label {{
            color: var(--muted);
            font-size: 13px;
            font-weight: 600;
            margin-bottom: 10px;
        }}

        .metric-value {{
            color: var(--text);
            font-size: 28px;
            line-height: 1.1;
            font-weight: 760;
            letter-spacing: -0.02em;
        }}

        .metric-delta {{
            display: inline-block;
            margin-top: 12px;
            padding: 3px 8px;
            border-radius: 999px;
            font-size: 12px;
            font-weight: 700;
        }}

        .metric-delta.positive {{ background: color-mix(in srgb, var(--success) 14%, transparent); }}
        .metric-delta.negative {{ background: color-mix(in srgb, var(--danger) 14%, transparent); }}
        .metric-delta.neutral  {{ background: var(--panel2); }}

        .positive {{ color: var(--success) !important; }}
        .negative {{ color: var(--danger) !important; }}
        .neutral {{ color: var(--muted) !important; }}

        /* ---------- Card grid ----------
           Cards in a row share one height (columns stretch and every wrapper
           between a column and its card passes that height down; cards stacked
           in one column split it), and sit 24px apart across and down. */
        .block-container [data-testid="stHorizontalBlock"]:has(.metric-card, [class*="st-key-card_"]) {{
            align-items: stretch;
            column-gap: 24px !important;
        }}

        .block-container > [data-testid="stVerticalBlock"],
        [data-testid="stColumn"] > [data-testid="stVerticalBlock"]:has([class*="st-key-card_"]) {{
            row-gap: 24px;
        }}

        [data-testid="stColumn"] > [data-testid="stVerticalBlock"]:has(.metric-card, [class*="st-key-card_"]) {{
            height: 100%;
        }}

        [data-testid="stColumn"] [data-testid="stElementContainer"]:has(.metric-card),
        [data-testid="stColumn"] [data-testid="stLayoutWrapper"]:has(> [class*="st-key-card_"]) {{
            flex: 1 1 auto;
            display: flex;
            flex-direction: column;
        }}

        [data-testid="stColumn"] [data-testid="stMarkdown"]:has(.metric-card),
        [data-testid="stColumn"] [data-testid="stMarkdown"]:has(.metric-card) > div,
        [data-testid="stColumn"] [data-testid="stMarkdownContainer"]:has(> .metric-card),
        .metric-card {{
            flex: 1 1 auto;
            height: 100%;
            box-sizing: border-box;
        }}

        [data-testid="stLayoutWrapper"] > [class*="st-key-card_"] {{
            flex: 1 1 auto;
        }}

        /* ---------- Cards (charts, tables, panels) ---------- */
        [class*="st-key-card_"] {{
            background: var(--panel);
            border: 1px solid var(--border);
            border-radius: 12px;
            padding: 20px 22px 14px;
            box-shadow: var(--shadow);
            transition: border-color .2s ease, box-shadow .2s ease;
        }}

        [class*="st-key-card_"]:hover {{
            border-color: color-mix(in srgb, var(--accent) 35%, var(--border));
        }}

        .card-title {{
            color: var(--text);
            font-size: 16px;
            font-weight: 700;
        }}

        .card-caption {{
            color: var(--muted);
            font-size: 13px;
            margin-top: 3px;
        }}

        .section-head {{
            margin: 32px 0 12px;
        }}

        .section-title {{
            color: var(--text);
            font-size: 18px;
            font-weight: 720;
        }}

        .section-caption {{
            color: var(--muted);
            font-size: 13px;
            margin-top: 4px;
        }}

        .panel {{
            background: var(--panel);
            border: 1px solid var(--border);
            border-radius: 12px;
            padding: 20px 22px;
            box-shadow: var(--shadow);
        }}

        .status-badge {{
            display: inline-block;
            padding: 4px 10px;
            border-radius: 999px;
            font-size: 12px;
            font-weight: 700;
        }}

        .status-success {{ background: rgba(35,178,109,.12); color: var(--success); }}
        .status-danger  {{ background: rgba(226,91,99,.12);  color: var(--danger); }}
        .status-warning {{ background: rgba(217,154,43,.12); color: var(--warning); }}

        /* Access matrix / issue tables */
        .access-table {{
            width: 100%;
            border-collapse: collapse;
            font-size: 14px;
            color: var(--text);
        }}
        .access-table th, .access-table td {{
            padding: 12px 14px;
            border-bottom: 1px solid var(--border);
            text-align: left;
        }}
        .access-table tr:last-child td {{ border-bottom: 0; }}
        .access-table th {{
            color: var(--muted);
            font-size: 12px;
            text-transform: uppercase;
            letter-spacing: .06em;
        }}
        .tick-yes {{ color: var(--success); font-weight: 750; }}
        .tick-no {{ color: var(--danger); font-weight: 750; }}
        .tick-part {{ color: var(--warning); font-weight: 750; }}
        .access-scroll {{ overflow-x: auto; }}
        .access-table .sub {{ display: block; color: var(--muted); font-size: 11px; font-weight: 500; }}

        [data-testid="stExpander"] {{
            background: var(--panel);
            border: 1px solid var(--border);
            border-radius: 12px;
        }}

        /* ---------- Login ---------- */
        .st-key-login_card {{
            max-width: 1100px;
            margin: 2vh auto 0;
            background: var(--panel);
            border: 1px solid var(--border);
            border-radius: 16px;
            overflow: hidden;
            box-shadow: var(--shadow);
        }}

        .st-key-login_card [data-testid="stHorizontalBlock"] {{
            gap: 0;
        }}

        .login-visual {{
            min-height: 620px !important;
            padding: 48px;
            display: flex;
            flex-direction: column;
            justify-content: space-between;
            color: white;
            height: 100%;
        }}

        .login-crest {{
            width: 52px;
            height: 52px;
            border: 1px solid rgba(255,255,255,.28);
            border-radius: 14px;
            display: grid;
            place-items: center;
            background: rgba(255,255,255,.08);
        }}

        .login-brand {{
            margin-top: 18px;
            font-size: 13px;
            font-weight: 750;
            letter-spacing: .08em;
            color: rgba(255,255,255,.9);
        }}

        .login-big {{
            color: white !important;
            font-size: clamp(34px, 3.6vw, 52px) !important;
            line-height: 1.05;
            font-weight: 780;
            letter-spacing: -.04em;
            margin: 0;
            padding: 0;
        }}

        .login-copy {{
            color: rgba(255,255,255,.78) !important;
            max-width: 440px;
            font-size: 15px;
            line-height: 1.65;
            margin-top: 18px;
        }}

        .login-features {{
            display: flex;
            gap: 10px;
            flex-wrap: wrap;
        }}

        .login-features span {{
            padding: 6px 12px;
            border-radius: 999px;
            background: rgba(255,255,255,.12);
            color: rgba(255,255,255,.9);
            font-size: 12px;
            font-weight: 650;
        }}

        .st-key-login_form {{
            padding: 48px clamp(28px, 4.5vw, 64px);
            gap: 18px;
        }}

        .login-form-title {{
            color: var(--text);
            font-size: 30px;
            font-weight: 760;
            letter-spacing: -.03em;
        }}

        .login-form-sub {{
            color: var(--muted);
            font-size: 15px;
            margin-top: 6px;
        }}

        .login-note {{
            color: var(--muted);
            font-size: 13px;
            line-height: 1.6;
            padding-top: 16px;
            border-top: 1px solid var(--border);
        }}

        @media (max-width: 900px) {{
            .login-visual {{ min-height: 320px !important; padding: 32px; }}
            .block-container {{ padding-left: 1rem; padding-right: 1rem; }}
            /* Phones: no centered search or brand text; icon-only actions. */
            .st-key-topnav {{ right: 7.5rem; }}
            .st-key-topsearch, .topbar-brand .brand-text,
            .st-key-topnav [data-testid="stPopover"] [data-testid="stMarkdownContainer"] {{ display: none; }}
        }}
        </style>
        """,
        unsafe_allow_html=True,
    )


inject_css()
st.html(
    f"<script>document.documentElement.dataset.dgbiTheme = {json.dumps(st.session_state.theme)};</script>",
    unsafe_allow_javascript=True,
)

# Motion that CSS alone can't do in Streamlit, because a rerun rebuilds
# the page without remounting it:
#   - page headers, KPI cards, chart cards and tables fade up (staggered)
#     whenever they first appear, e.g. after switching pages;
#   - KPI numbers count up to their value;
#   - charts draw themselves in (bars grow, lines trace, donuts spin open);
#   - the theme toggle recolors the page instantly in the browser and eases
#     the colors, rather than waiting for Streamlit's two reruns.
# Installed once per browser tab; later reruns find the flag and return.
# Never write an HTML tag (even in a JS comment) in here: Streamlit's
# sanitizer then drops the whole script.
MOTION_JS = """
<script>
(() => {
  if (window.__dgbiMotion) return;
  window.__dgbiMotion = true;
  const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const SEL = '.page-head, .metric-card, [class*="st-key-card_"], .section-head, .panel,'
            + ' .st-key-login_card, [data-testid="stDataFrame"], [data-testid="stTabs"]';
  const seen = new WeakMap();
  let batch = 0, batchTimer;

  const countUp = (el, delay) => {
    const final = el.textContent;
    const m = final.match(/^(\\D*?)(\\d[\\d,]*(?:\\.\\d+)?)(\\D*)$/);
    if (!m) return;  // e.g. "15,000 / 15,000" or a timestamp
    const [, pre, num, suf] = m;
    const target = parseFloat(num.replace(/,/g, ""));
    if (!pre && !suf && !num.includes(",") && target >= 1900 && target <= 2100) return;  // a year
    const decimals = (num.split(".")[1] || "").length;
    const fmt = x => pre + x.toLocaleString("en-US", {
      minimumFractionDigits: decimals, maximumFractionDigits: decimals }) + suf;
    const start = performance.now() + delay, dur = 800;
    const run = el.__countRun = {};  // a newer count-up on this element wins
    let written = null;
    const step = now => {
      if (el.__countRun !== run) return;
      // Streamlit reuses card elements across pages; if it has put a new
      // value in mid-animation, stop -- writing `final` now would bring the
      // previous page's number back.
      if (written !== null && el.textContent !== written) return;
      const p = Math.min(1, Math.max(0, (now - start) / dur));
      el.textContent = written = p < 1 ? fmt(target * (1 - Math.pow(1 - p, 3))) : final;
      if (p < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  };

  const enter = el => {
    if (el.parentElement && el.parentElement.closest(SEL)) return;  // parent animates it
    const key = (String(el.className).match(/st-key-\\S+/) || ["-"])[0];
    if (seen.get(el) === key) return;
    seen.set(el, key);
    const delay = Math.min(batch++ * 55, 440);
    clearTimeout(batchTimer);
    batchTimer = setTimeout(() => { batch = 0; }, 150);
    el.animate(
      [{ opacity: 0, transform: "translateY(12px)" }, { opacity: 1, transform: "none" }],
      { duration: 460, delay, easing: "cubic-bezier(.2,.7,.2,1)", fill: "backwards" }
    );
    el.querySelectorAll(".metric-value").forEach(v => countUp(v, delay));
  };

  // Charts draw themselves: bars grow from their baseline, lines trace
  // left to right, donuts spin open, box plots rise from their middle.
  // Once per chart card per page visit, so a theme switch or filter change
  // (which redraws the same chart) doesn't replay it.
  const chartsDone = new Set();
  let chartsPage = null;
  const EASE = "cubic-bezier(.2,.7,.2,1)";

  const drawChart = gd => {
    const bars = (gd._fullData || []).filter(t => t.type === "bar");
    gd.querySelectorAll(".barlayer .trace").forEach((trace, i) => {
      const horizontal = (bars[i] || {}).orientation === "h";
      trace.querySelectorAll(".point path").forEach((path, j) => {
        path.style.transformBox = "fill-box";
        path.style.transformOrigin = horizontal ? "0% 50%" : "50% 100%";
        path.animate(
          [{ transform: horizontal ? "scaleX(0)" : "scaleY(0)" }, { transform: "none" }],
          { duration: 700, delay: Math.min(j * 45 + i * 90, 700), easing: EASE, fill: "backwards" }
        );
      });
    });
    gd.querySelectorAll(".scatterlayer .js-line").forEach((path, i) => {
      const len = path.getTotalLength();
      if (!len) return;
      path.style.strokeDasharray = `${len}`;
      path.animate([{ strokeDashoffset: `${len}` }, { strokeDashoffset: "0" }],
        { duration: 1100, delay: i * 150, easing: "ease-in-out", fill: "backwards" }
      ).onfinish = () => { path.style.strokeDasharray = ""; };
    });
    // markers carry their own SVG transform, so they only fade (a CSS
    // transform would override it and move them)
    gd.querySelectorAll(".scatterlayer .points path").forEach((point, j) =>
      point.animate([{ opacity: 0 }, { opacity: 1 }],
        { duration: 300, delay: 250 + j * 90, fill: "backwards" }));
    gd.querySelectorAll(".pielayer .trace").forEach(trace => {
      trace.style.transformBox = "fill-box";
      trace.style.transformOrigin = "50% 50%";
      trace.animate(
        [{ opacity: 0, transform: "rotate(-120deg) scale(.6)" }, { opacity: 1, transform: "none" }],
        { duration: 900, easing: EASE, fill: "backwards" }
      );
    });
    gd.querySelectorAll(".boxlayer .trace path").forEach((path, j) => {
      path.style.transformBox = "fill-box";
      path.style.transformOrigin = "50% 50%";
      path.animate([{ opacity: 0, transform: "scaleY(0)" }, { opacity: 1, transform: "none" }],
        { duration: 650, delay: Math.min(j * 60, 600), easing: EASE, fill: "backwards" });
    });
  };

  const watchChart = gd => {
    const page = document.querySelector(".page-title")?.textContent || "";
    if (page !== chartsPage) { chartsPage = page; chartsDone.clear(); }
    const card = gd.closest('[class*="st-key-card_"]');
    const id = card ? String(card.className).match(/st-key-\\S+/)[0] : null;
    if (!id || chartsDone.has(id)) return;
    chartsDone.add(id);
    // Plotly draws asynchronously and may redraw once it knows its width;
    // wait until its SVG has been quiet for a moment, then animate.
    let quiet;
    const settle = () => {
      clearTimeout(quiet);
      quiet = setTimeout(() => { obs.disconnect(); drawChart(gd); }, 140);
    };
    const obs = new MutationObserver(settle);
    obs.observe(gd, { childList: true, subtree: true });
    settle();
  };

  if (!reduce) {
    const visit = node => {
      if (node.nodeType !== 1) return;
      if (node.matches(SEL)) enter(node);
      node.querySelectorAll(SEL).forEach(enter);
      if (node.matches(".js-plotly-plot")) watchChart(node);
      node.querySelectorAll(".js-plotly-plot").forEach(watchChart);
    };
    visit(document.body);
    new MutationObserver(muts => {
      for (const m of muts) {
        if (m.type === "attributes") {
          if (m.target.matches(SEL)) enter(m.target);
          // Plotly marks an existing div as a plot by adding this class
          if (m.target.matches(".js-plotly-plot")) watchChart(m.target);
        }
        else m.addedNodes.forEach(visit);
      }
    }).observe(document.body, { childList: true, subtree: true,
                                attributes: true, attributeFilter: ["class"] });
  }

  // The shield in the top bar toggles the sidebar by clicking Streamlit's own
  // (hidden) collapse/expand control, so Streamlit keeps owning the state.
  document.addEventListener("click", e => {
    if (!e.target.closest(".brand-toggle")) return;
    const sidebar = document.querySelector('section[data-testid="stSidebar"]');
    const control = sidebar && sidebar.getAttribute("aria-expanded") === "true"
      ? document.querySelector('[data-testid="stSidebarCollapseButton"] button')
      : document.querySelector('[data-testid="stExpandSidebarButton"]');
    if (control) control.click();
  });

  // Rail labels. One tooltip, placed from the hovered icon's on-screen rect
  // (a CSS-only tooltip drifted to the wrong icon once the rail scrolled).
  const tip = document.createElement("div");
  tip.className = "rail-tip";
  document.body.appendChild(tip);
  const RAIL_BTN = 'section[data-testid="stSidebar"][aria-expanded="false"] .stButton button';
  document.addEventListener("mouseover", e => {
    const btn = e.target.closest(RAIL_BTN);
    if (!btn) { tip.classList.remove("show"); return; }
    const r = btn.getBoundingClientRect();
    tip.textContent = btn.querySelector('[data-testid="stMarkdownContainer"]')?.textContent.trim() || "";
    tip.style.top = `${r.top + r.height / 2}px`;
    tip.style.left = `${r.right + 12}px`;
    tip.classList.add("show");
  });
  document.addEventListener("scroll", () => tip.classList.remove("show"), true);

  // Page scrolling. The wheel sets a target and the page eases toward it.
  // Scroll areas inside the page (tables, long lists) only take the wheel
  // once the user has clicked or tabbed into them, and never mid-gesture:
  // scrolling the page past a table keeps scrolling the page.
  let scrollTarget = null, scrollFrame = null, lastPageWheel = 0, activeRegion = null;
  const pageScroller = () => document.querySelector('[data-testid="stMain"]');
  const stopScroll = () => {
    if (scrollFrame) cancelAnimationFrame(scrollFrame);
    scrollTarget = scrollFrame = null;
  };
  const scrollStep = () => {
    const sc = pageScroller();
    const diff = scrollTarget - sc.scrollTop;
    if (Math.abs(diff) < 0.5) {
      sc.scrollTop = scrollTarget;
      scrollTarget = scrollFrame = null;
      return;
    }
    sc.scrollTop += diff * 0.16;
    scrollFrame = requestAnimationFrame(scrollStep);
  };
  // The scroll area (if any) between a target and the page.
  const innerScroller = (target, sc) => {
    const table = target.closest && target.closest('[data-testid="stDataFrame"]');
    if (table && sc.contains(table)) return table;
    for (let el = target; el && el !== sc; el = el.parentElement) {
      const oy = getComputedStyle(el).overflowY;
      if ((oy === "auto" || oy === "scroll") && el.scrollHeight > el.clientHeight + 1) return el;
    }
    return null;
  };
  const activate = e => {
    const sc = pageScroller();
    activeRegion = sc && sc.contains(e.target) ? innerScroller(e.target, sc) : null;
  };
  document.addEventListener("pointerdown", activate, true);
  document.addEventListener("focusin", activate, true);

  window.addEventListener("wheel", e => {
    const sc = pageScroller();
    if (e.ctrlKey || !sc || !sc.contains(e.target)) return;
    const inner = innerScroller(e.target, sc);
    const midGesture = performance.now() - lastPageWheel < 300;
    const innerActive = inner && activeRegion && (inner === activeRegion || inner.contains(activeRegion));
    if (inner && innerActive && !midGesture) return;  // let the focused area scroll itself
    if (Math.abs(e.deltaX) > Math.abs(e.deltaY) && !inner) return;  // sideways: native
    // The page takes this wheel event, including when it's over an
    // inactive table (stopPropagation keeps the table's own handler out).
    e.preventDefault();
    e.stopPropagation();
    lastPageWheel = performance.now();
    const unit = e.deltaMode === 1 ? 40 : e.deltaMode === 2 ? sc.clientHeight : 1;
    const max = sc.scrollHeight - sc.clientHeight;
    if (reduce) { sc.scrollTop += e.deltaY * unit; return; }
    scrollTarget = Math.max(0, Math.min(max, (scrollTarget ?? sc.scrollTop) + e.deltaY * unit));
    if (!scrollFrame) scrollFrame = requestAnimationFrame(scrollStep);
  }, { capture: true, passive: false });

  // Every page starts at the top: reset on a sidebar click (immediately)
  // and whenever the page title changes (covers any other navigation).
  const toTop = () => {
    stopScroll();
    activeRegion = null;
    const sc = pageScroller();
    if (sc) sc.scrollTop = 0;
  };
  document.addEventListener("click", e => {
    if (e.target.closest('section[data-testid="stSidebar"] .stButton button')) toTop();
  }, true);
  let shownTitle = null;
  new MutationObserver(() => {
    const title = document.querySelector(".page-title")?.textContent;
    if (title && title !== shownTitle) {
      if (shownTitle !== null) toTop();
      shownTitle = title;
    }
  }).observe(document.body, { childList: true, subtree: true, characterData: true });

  // Theme switch: recolor in the browser immediately (both palettes live in
  // the CSS) and ease the main surfaces. Charts are theme-neutral and the top
  // bar's widgets follow the CSS palette, so Streamlit's rerun has little left
  // to change when it lands.
  document.addEventListener("click", e => {
    if (!e.target.closest(".st-key-theme_toggle")) return;
    const root = document.documentElement;
    const next = root.dataset.dgbiTheme === "Light" ? "Dark" : "Light";
    if (!reduce) {
      root.classList.add("theme-switching");
      clearTimeout(window.__dgbiThemeTimer);
      window.__dgbiThemeTimer = setTimeout(() => root.classList.remove("theme-switching"), 1600);
    }
    root.dataset.dgbiTheme = next;
  }, true);

  // Dropdowns are lists, not text boxes. Streamlit draws each over a text
  // input element, which browser autofill and password managers treat as fillable
  // (Chrome offered the signed-in email in Settings' "Default landing page").
  // A read-only input is never autofilled; typing is already off
  // (filter_mode=None), and clicking and arrow keys still work.
  let lockQueued = false;
  const lockDropdowns = () => {
    lockQueued = false;
    document.querySelectorAll('[data-testid="stSelectbox"] input, [data-testid="stMultiSelect"] input')
      .forEach(el => {
        if (!el.readOnly) { el.readOnly = true; el.setAttribute("autocomplete", "off"); }
      });
  };
  lockDropdowns();
  new MutationObserver(() => {
    if (!lockQueued) { lockQueued = true; requestAnimationFrame(lockDropdowns); }
  }).observe(document.body, { childList: true, subtree: true });
})();
</script>
"""
st.html(MOTION_JS, unsafe_allow_javascript=True)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def svg_mark(size=22, stroke="currentColor"):
    return f"""
    <svg width="{size}" height="{size}" viewBox="0 0 24 24"
         fill="none" xmlns="http://www.w3.org/2000/svg"
         aria-hidden="true">
      <path d="M12 3L19 6V11C19 15.6 16.1 19.1 12 21C7.9 19.1 5 15.6 5 11V6L12 3Z"
            stroke="{stroke}" stroke-width="1.7" stroke-linejoin="round"/>
      <path d="M8.5 9.5H15.5M8.5 12H15.5M9.5 14.5H14.5"
            stroke="{stroke}" stroke-width="1.35" stroke-linecap="round"/>
    </svg>
    """


@st.cache_resource
def get_engine(db_role: str):
    """One pooled engine per governed role, shared by every rerun; creating a
    fresh engine (and connection) on each rerun made every click slower."""
    # hide_parameters: a failed query's error (which gets logged) would
    # otherwise include its bound values -- passwords, for sign-in.
    return create_engine(role_url(db_role), pool_pre_ping=True, hide_parameters=True)


@st.cache_data(ttl=30, show_spinner=False)
def cached_read(_engine, role: str, sql: str, params: tuple) -> pd.DataFrame:
    """Query results are cached per role for 30s, so theme switches, page
    changes and filter clicks rerun instantly instead of re-querying.
    `role` is part of the key, so one role never sees another's cached rows;
    failures raise and are therefore never cached."""
    with _engine.connect() as conn:
        return pd.read_sql(text(sql), conn, params=dict(params))


def try_query(engine, sql: str, params: dict | None = None, fresh: bool = False) -> pd.DataFrame | None:
    """Run a query; permission failures remain visible as a governance result.
    fresh=True skips the 30s cache (pages that must show events as they happen).

    Only a real permission error (SQLSTATE 42501) is reported as one; any
    other failure (database down, broken query) used to be mislabelled
    "no permission", hiding the actual fault."""
    try:
        if fresh:
            with engine.connect() as conn:
                return pd.read_sql(text(sql), conn, params=params)
        return cached_read(engine, engine.url.username, sql, tuple(sorted((params or {}).items())))
    except DBAPIError as exc:
        if getattr(exc.orig, "pgcode", None) == "42501":
            st.error("This role does not have permission to access this dataset.")
        else:
            log.exception("Query failed for %s", engine.url.username)
            st.error("The data could not be loaded right now. Please try again shortly.")
        return None


def naira(value) -> str:
    if value is None or pd.isna(value):
        return "₦0"
    return f"₦{value:,.0f}"


def session_delta(engine, table: str, value_expr: str, session_filter: str | None):
    """% change of value_expr between the selected session and the one
    before it, in one query. None when no single session is selected: the
    old version compared the latest two sessions and printed that next to
    the all-sessions total, which made "15,000 students" read "-16.2%"."""
    if not session_filter:
        return None, None
    df = try_query(
        engine,
        f"""
        SELECT v, LAG(v) OVER (ORDER BY session) AS prev, session
        FROM (SELECT session, {value_expr} AS v FROM {table} GROUP BY session) per_session
        """,
    )
    row = df[df["session"] == session_filter] if df is not None else None
    if row is None or row.empty:
        return None, None
    cur, prev = row["v"].iloc[0], row["prev"].iloc[0]
    return cur, ((cur - prev) / prev * 100) if prev else None


def metric_card(label, value, delta=None, delta_kind="neutral"):
    # Card, KPI and heading text is always plain text (some of it comes from
    # source data, e.g. names in Match Review), so it's escaped here, once.
    label, value = html.escape(str(label)), html.escape(str(value))
    delta_html = ""
    if delta is not None:
        delta_html = f'<div class="metric-delta {delta_kind}">{html.escape(str(delta))}</div>'
    html_md(
        f"""
        <div class="metric-card">
            <div class="metric-label">{label}</div>
            <div class="metric-value">{value}</div>
            {delta_html}
        </div>
        """)


def metric_row(*cards):
    """One row of KPI cards; each card is a tuple of metric_card arguments."""
    for col, card in zip(st.columns(len(cards), gap="medium"), cards):
        with col:
            metric_card(*card)


def delta_args(delta_pct):
    """(text, kind) for a session-over-session change, or (None, neutral)."""
    if delta_pct is None or pd.isna(delta_pct) or not prefs()["show_deltas"]:
        return None, "neutral"
    return f"{delta_pct:+.1f}% vs previous session", "positive" if delta_pct >= 0 else "negative"


def section_header(title, caption=None):
    title = html.escape(title)
    caption_html = f'<div class="section-caption">{html.escape(caption)}</div>' if caption else ""
    html_md(
        f"""
        <div class="section-head">
            <div class="section-title">{title}</div>
            {caption_html}
        </div>
        """)


def card(title, caption=None):
    """A bordered panel with a title; use as `with card(...):`."""
    container = st.container(key="card_" + re.sub(r"\W+", "_", title.lower()))
    caption_html = f'<div class="card-caption">{html.escape(caption)}</div>' if caption else ""
    container.markdown(
        re.sub(r">\s+<", "><", f'<div><div class="card-title">{html.escape(title)}</div>{caption_html}</div>'),
        unsafe_allow_html=True,
    )
    return container


def chart_layout(fig, height=320, money_axis=None):
    # A legend for a single bar/line series (e.g. the only fee type) is noise.
    show_legend = len(fig.data) > 1 or any(trace.type == "pie" for trace in fig.data)
    # Deliberately theme-neutral: nothing here depends on T. Text, grid and
    # axis colors are applied by CSS from the active palette (see the
    # ".js-plotly-plot" rules), so switching theme leaves the figure unchanged
    # and Streamlit doesn't tear down and redraw every chart (it used to blank
    # them for a moment mid-switch).
    fig.update_layout(
        height=height,
        template="plotly_white",
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(family="Inter, Segoe UI, sans-serif", size=12),
        margin=dict(l=4, r=4, t=36 if show_legend else 8, b=4),
        showlegend=show_legend,
        legend=dict(
            orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0,
            title_text="", font=dict(size=12),
        ),
        hoverlabel=dict(font_size=13),
        colorway=CHART_COLORS,
        bargap=0.28,
    )
    fig.update_xaxes(zeroline=False, showline=True, title_font_size=12)
    fig.update_yaxes(zeroline=False, title_font_size=12)
    # "2019/2020" -> "2019/20" on axes, so eight sessions fit without slanting.
    sessions = {v for trace in fig.data for v in (() if getattr(trace, "x", None) is None else trace.x)
                if isinstance(v, str) and re.fullmatch(r"\d{4}/\d{4}", v)}
    if sessions:
        fig.update_xaxes(labelalias={s: s[:5] + s[-2:] for s in sessions}, tickangle=0,
                         categoryorder="category ascending")
    if money_axis == "x":
        fig.update_xaxes(tickprefix="₦", tickformat="~s")
    elif money_axis == "y":
        fig.update_yaxes(tickprefix="₦", tickformat="~s")
    return fig


def chart_card(title, fig, caption=None, height=320, money_axis=None):
    with card(title, caption):
        st.plotly_chart(
            chart_layout(fig, height, money_axis),
            theme=None,  # keep our palette; Streamlit's chart theme recolors everything light blue
            width="stretch",
            config={"displayModeBar": False},
        )


# Column-name -> heading overrides; anything else is "snake_case" -> "Snake case".
COLUMN_LABELS = {
    "matric_no": "Matric no.",
    "full_name": "Full name",
    "department_name": "Department",
    "course_code": "Course",
    "log_id": "ID",
    "changed_by": "Changed by",
    "changed_at": "Time",
}
MONEY_COLUMNS = {
    "amount_paid", "salary", "funding_amount", "total_collected", "average_payment",
    "average_salary", "total_salary", "total_funding", "average_funding", "fees_collected",
}


def column_label(col: str) -> str:
    label = COLUMN_LABELS.get(col, col.replace("_", " ").capitalize())
    return f"{label} (₦)" if col in MONEY_COLUMNS else label


def data_table(df: pd.DataFrame, key: str = "table", height: int | str = "auto"):
    """Every record list in the app: readable headings, thousands separators,
    naira columns marked, and the table's own virtual scrolling instead of
    page buttons (it handles all 15,000 students without paging)."""
    if df is None or df.empty:
        st.info("No records to show.")
        return

    df = df.copy()
    column_config = {}
    for col in df.columns:
        label = column_label(col)
        if not pd.api.types.is_numeric_dtype(df[col]):
            column_config[col] = st.column_config.Column(label)
        elif col in MONEY_COLUMNS:
            df[col] = df[col].round(0)
            column_config[col] = st.column_config.NumberColumn(label, format="localized")
        elif "year" in col or col.endswith("_id"):
            column_config[col] = st.column_config.NumberColumn(label, format="%d")
        else:
            if pd.api.types.is_float_dtype(df[col]):
                df[col] = df[col].round(1)
            column_config[col] = st.column_config.NumberColumn(label, format="localized")

    st.dataframe(df, width="stretch", height=height, hide_index=True,
                 column_config=column_config)


def filter_by_search(df: pd.DataFrame, query: str) -> pd.DataFrame:
    """Case-insensitive contains-match across all text-like columns."""
    if not query:
        return df
    query = query.strip().lower()
    if not query:
        return df
    text_cols = df.select_dtypes(include=["object"]).columns
    if len(text_cols) == 0:
        return df
    mask = pd.Series(False, index=df.index)
    for col in text_cols:
        mask = mask | df[col].astype(str).str.lower().str.contains(query, na=False)
    return df[mask]


# ---------------------------------------------------------------------------
# Authentication
# ---------------------------------------------------------------------------

def get_auth_engine():
    """Logins run as dgbi_auth_role, which can only call the dgbi_authenticate
    and dgbi_active_user functions (sql/dgbi_auth_setup.sql). No dashboard role
    can read dgbi_users itself, so password hashes never leave the database;
    previously the management connection could read every hash."""
    return get_engine("dgbi_auth_role")


def authenticate_user(
    email: str,
    password: str,
    expected_role: str | None = None,
):
    """Checks the password in PostgreSQL (dgbi_authenticate), which also
    applies the lockout: 5 failures in 15 minutes lock the email, and the
    count is stored, so a server restart no longer clears it."""
    email = (email or "").strip().lower()
    if not email or not password:
        return None, "Enter your employment email and password."

    try:
        with get_auth_engine().begin() as conn:
            result = conn.execute(
                text("SELECT * FROM dgbi_authenticate(:email, :password)"),
                {"email": email, "password": password},
            ).mappings().first()
    except Exception:
        # Details go to the server log, never to the sign-in screen.
        log.exception("Sign-in check failed")
        return None, "Sign-in is unavailable right now. Please try again shortly."

    if result["status"] == "locked":
        minutes = -(-result["retry_after"] // 60)
        return None, f"Too many failed sign-in attempts. Try again in {minutes} minute(s)."
    if result["status"] != "ok":
        return None, "Invalid employment email or password."

    actual_role = result["role_key"]
    if actual_role not in ROLES:
        return None, "Your account has an invalid DGBI role assignment."

    # The role selected on the login screen is a verification step.
    # It never grants permissions and never changes the account's
    # database role. The authenticated role stored in dgbi_users remains
    # the source of truth.
    if expected_role and actual_role != expected_role:
        return None, (
            f"Wrong role selected. This account is registered as "
            f"{actual_role}, but you selected {expected_role}. "
            "Please select the correct role and try again."
        )

    return dict(result), None


def log_event(engine, action: str, who: str, notes: str, row_count: int = 0):
    try:
        with engine.begin() as conn:
            conn.execute(
                text("""
                    INSERT INTO audit_log
                        (table_name, action, changed_by, row_count, notes)
                    VALUES
                        ('application_access', :action, :who, :row_count, :notes)
                """),
                {"action": action, "who": who, "row_count": row_count, "notes": notes},
            )
    except Exception:
        # The page still works if auditing fails, but the failure is recorded.
        log.warning("Audit event %s for %s could not be written", action, who, exc_info=True)


def topbar_brand(toggles_sidebar: bool):
    """Shield + product name at the top-left of the top bar. In the app the
    shield is a button that collapses/expands the sidebar (handled in
    MOTION_JS, which clicks Streamlit's hidden sidebar toggle)."""
    mark = (
        f'<button class="brand-mark brand-toggle" type="button" aria-label="Toggle sidebar" '
        f'title="Toggle sidebar">{svg_mark(23, "white")}</button>'
        if toggles_sidebar else f'<div class="brand-mark">{svg_mark(23, "white")}</div>'
    )
    html_md(
        f"""
        <div class="topbar-brand">
            {mark}
            <div class="brand-text">
                <div class="brand-name">University DGBI System</div>
                <div class="brand-sub">Data Governance & Business Intelligence</div>
            </div>
        </div>
        """)


def theme_toggle():
    """Light/dark switch shown in the top navbar on every screen."""
    other = "Light" if st.session_state.theme == "Dark" else "Dark"
    if st.button(
        "",
        icon=":material/light_mode:" if other == "Light" else ":material/dark_mode:",
        key="theme_toggle",
        help=f"Switch to {other.lower()} mode",
    ):
        st.session_state.theme = other
        st.rerun()


# ---------------------------------------------------------------------------
# Remembered sign-in
# A page refresh starts a brand-new Streamlit session, so after login the
# browser keeps a signed, expiring token in a cookie and we restore from it.
# ---------------------------------------------------------------------------

SESSION_COOKIE = "dgbi_session"
SESSION_SECONDS = 8 * 3600    # absolute limit: sign in again after 8 hours...
IDLE_SECONDS = 30 * 60        # ...or after 30 minutes without any activity
ACCOUNT_RECHECK_SECONDS = 60  # a disabled account or changed role takes effect within this


@st.cache_resource
def session_secret() -> bytes:
    """DGBI_SESSION_SECRET from .env, so sessions survive a server restart;
    without it, a random per-process secret (restarts sign everyone out)."""
    return (os.getenv("DGBI_SESSION_SECRET") or "").encode() or secrets.token_bytes(32)


def sign(payload: str) -> str:
    return hmac.new(session_secret(), payload.encode(), hashlib.sha256).hexdigest()


def make_session_token(user_id: int, epoch: int, expires: int) -> str:
    """user_id.epoch.absolute_expiry.idle_expiry.signature. The epoch is the
    account's session_epoch in PostgreSQL: signing out, changing the password,
    or an admin disabling the account bumps it, which voids every token issued
    before, even after a server restart (the old in-memory revocation list
    was forgotten on restart)."""
    idle = min(expires, int(time.time()) // 60 * 60 + IDLE_SECONDS)
    payload = f"{user_id}.{epoch}.{expires}.{idle}"
    return f"{payload}.{sign(payload)}"


def read_session_token(token: str | None) -> tuple[int, int, int] | None:
    """(user_id, epoch, absolute_expiry) of a validly signed, unexpired token."""
    parts = (token or "").split(".")
    if len(parts) != 5 or not all(p.isdigit() for p in parts[:4]):
        return None
    if not hmac.compare_digest(parts[4], sign(".".join(parts[:4]))):
        return None
    user_id, epoch, expires, idle = map(int, parts[:4])
    return (user_id, epoch, expires) if min(expires, idle) > time.time() else None


def load_user(user_id: int, epoch: int):
    """The account, if it is still active and the session epoch is current."""
    try:
        with get_auth_engine().connect() as conn:
            row = conn.execute(text("SELECT * FROM dgbi_active_user(:id, :epoch)"),
                               {"id": user_id, "epoch": epoch}).mappings().first()
    except Exception:
        log.exception("Session check failed")
        return None
    return dict(row) if row and row["role_key"] in ROLES else None


@st.cache_data(ttl=ACCOUNT_RECHECK_SECONDS, show_spinner=False)
def current_account(user_id: int, epoch: int):
    return load_user(user_id, epoch)


def end_sessions(user_id: int, epoch: int):
    try:
        with get_auth_engine().begin() as conn:
            conn.execute(text("SELECT dgbi_end_sessions(:id, :epoch)"), {"id": user_id, "epoch": epoch})
    except Exception:
        log.exception("Ending sessions failed")
    current_account.clear()


SESSION_KEYS = ["logged_in", "user_id", "user_email", "full_name", "department",
                "role_label", "session_token", "session_epoch", "session_expires", "last_seen",
                "dev_view_role"]


def sign_out(reason: str | None = None):
    """Clear this browser session; the login page then deletes the cookie."""
    for key in SESSION_KEYS:
        st.session_state.pop(key, None)
    st.session_state.logged_in = False
    st.session_state.signed_out = True
    st.session_state.signout_reason = reason
    st.session_state.page = "dashboard"
    st.query_params.clear()
    st.rerun()


def start_session(user: dict):
    st.session_state.logged_in = True
    st.session_state.signed_out = False
    st.session_state.user_id = user["user_id"]
    st.session_state.user_email = user["employment_email"]
    st.session_state.full_name = user["full_name"]
    st.session_state.role_label = user["role_key"]
    st.session_state.last_role = user["role_key"]
    st.session_state.department = user.get("department") or ""
    st.session_state.session_epoch = user["session_epoch"]
    st.session_state.session_expires = int(time.time()) + SESSION_SECONDS
    st.session_state.last_seen = time.time()
    # Keep the page from the URL, so a refresh lands where the user was;
    # otherwise open the user's chosen landing page.
    st.session_state.page = st.query_params.get("page", prefs()["landing"])


if "logged_in" not in st.session_state:
    st.session_state.logged_in = False

# st.context.cookies still holds the token after logging out (it's a
# snapshot from page load), so signed_out stops it logging straight back in.
if not st.session_state.logged_in and not st.session_state.get("signed_out"):
    restored = read_session_token(cookie(SESSION_COOKIE))
    restored_user = load_user(*restored[:2]) if restored else None
    if restored_user:
        start_session(restored_user)
        st.session_state.session_expires = restored[2]   # a refresh never extends the 8-hour limit

if not st.session_state.logged_in:
    write_cookies({
        "dgbi_theme": (st.session_state.theme, ONE_YEAR),
        **({SESSION_COOKIE: None} if st.session_state.get("signed_out") else {}),
    })

    with st.container(key="topbar"):
        topbar_brand(toggles_sidebar=False)
        with st.container(key="topnav", horizontal=True, vertical_alignment="center", gap="small"):
            theme_toggle()

    login_left, login_right = st.container(key="login_card").columns(
        [1.05, 1], gap=None, vertical_alignment="center"
    )

    with login_left:
        html_md(
            f"""
            <div class="login-card-wrap login-visual" style="min-height:720px;background-image:linear-gradient(180deg,rgba(6,25,52,.48),rgba(6,25,52,.82)),url(data:image/png;base64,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enICOyrLMrLZNDawY8XCWKE4N71YyBYK2eLsxHQpl08pclpS0ookkrHV6fz5H//Rn/7eb/+Hf/nrf/Dv/s1v/u//9D/+q//zd/71//V7v/lrf/jv/+V//o//+k9/5ze/+Lv//s9+/z/8u1/7p7/xf/zjb/7p7//eb/zz577751/8vX/79T/9g//ye7/1nS/+5x9/7St/8aUv3is/+fqff//L/+VHX/3yS9/9Ftq/8cf/Ce0vfPsbz3/r6z/4yp995fd/5+Xvffu1H3zva3/4+89982v/5bd/C93Q/voP/wLd8PW9l57H89pbr3/5934bPb/2x3/w9gs/eeF733r/jVe+/Wd/8u4rL3znS3/63He+8cOvf+Un3/ran/3+b//oG3/+O//61996/sff/OIfv/yD7/7ZH/zeC9//7is//sGLP/jOqz/+4cs/+eHzP/jeiz/5/k9/+O0L514799bLly68xVL+javv1Subr73yUyK09s8Vv/2VP7x87sX23p0//p1/9c7LP3r9+b+49t7rty+/80e//Rtvv/zD3/23v3b9vTduX3pn9eqFK++9+e2vf/H986+5Zqe2u8KGzrtvvaz3Gjevvrd261p1e/W73/gyGTivvfzTf/9vfh1T/G//5B/cunHlq1/78re+8VXfs955+/U//qM/mB4vfvRDzxCR1201a5W9henpE0cOh473s595Kp/NMTTNsez21ma/3WYp+uSJE0899kStvKdK8o9/+KPXXn3jvvvux/nS9avXJscnP/D0MzBjpFaGNqCIiDp28sTE1NSBgwfHx8fX1tbW19YmSmNx6IsCP17I91rN8bGCaQyN4eDh++9/8Oz9e7X6o08+Lsmq44aikpSV5PtXrn/w2Y/KSuqhR5448+DDgFqaE3p9PaaZg0ePFoulXK4QR2Q6zSUSiWw2QZIkTB/ICCwvlXjf95E3IfIjETBGPw127zjOUNf8MICTAyA6/cHM3FQQhZoBwPXhb6ZpwhlYlqvXmxgI98AGCkYMiAGqYggImo5bb7WHAzOdzU9NzcQkfeXy1XffPX/9+tVmuwHrr9UrtVplbn4G5zKvvf7KE088dvPmjdWV25BLMZ8vFfOyDIdiCTJiOZogIlSAs+l0MpvLDIZ9QFi9UW21GmgUJQEQppkaduscJyAZWphfnJmeXVtbwwKRAZm21Wo3XnrphWw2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fuPFO9cv37l56aWf/vDF576PnhfffWNva/UbX/0v9fLmF//z79d2N1587gfrt69ha4znhfNvhI5+7fK7/Vb1jVeff/edVy9fPPfKiz+5dPHtb37tSz/96ff+7E//8Itf/PP//Ie/f+7c63/xnW+++urz3/7GV7e2Vs699fq777751a/82SsvPPfmqy+/+srz595GcvLCW2+89NpLP331xZ98++tffv/i+X63kVClq1cu+J712GMPHT9xmGEpQEoYeMViMakqF9+74DrO4vzCoNeXJakD06zX4zDc3lpPqHKjUev2Wv1hX07IzU4zImJN1xsty3Y923bhers7W/Ajyxwaw95YPr166/pPf/j9WrncbTfPn3v7Jz/9wcbaKjYN8Ag/9JBU/ac/+sMG5uh2ktn09Nw0lHHj5k2YHAI2bJWm6dm5GZ5n4XemqbturOtDeNDNmzc6/e7G9ubIzlx3qBtBFMPiKM8c3rpxqba3dfLEkbn56YV9s37k8xIPdjDlmTMn52Ymh93W0UPL26u31m5dVxKimlQ4kXvyyce7vTYcEpjFccLE+OTZsw+Pj03/x9/94/0HTzz4yDMPPvrsr/zN/yWdmzp1/+O5sRleyXzgI598/Jln231jAndBJNvumZyY8EK2OLbES8WZueOyPGYaXqkwNhzqmmEHISFIaqurqemCbrgsx0YxSxBcNpNNqBnPDuKYJAk6jMjtnQbLqaKYY5hkt+3ZJvCTaDU6qkzbZj/wjDu3rviOrnAc4RB6xzA6xluvvhnYbujaUWBqgzrHBQ8/dELBRpkN+4P20aOH6/X6voWlhJQcNPu9dnff/L5iLmuZekIVcLA9GLZpJioUstiu2qaOY4GdrS1YQDKVIGO/VMiQUUhE4a3rNxbn5jEwn0wmBErlOSrwe809vddYmi116ruhp29s3MJ97/R0QRKZifE8EQcT48Vup9FsVBg6HvS7OImcmZos5nOAmKSaMHVja3NzojQGBJdkBikgcr3trY2V29fbrYbIstPjE9NjE91W++a1q6++9pJhDgkiRLqdL2RhCrBd1/U9L+AYnoypwPMRhF995aVmrRp5LmQic+JUaULhpbSSDMMQe/wwiB0cDgZRtz+sNVrtbr/d6w8M048JQUlwAiKZQFAsxfC8iNQ8lUznoLhEKispSbSjyOrdRiURkgTJs6KiKskUQrLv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AmgmMQuQMuhPQMH1qe178f5R3zTN1klnb2/v0aNH29sHvV7v/t3tgiaANh3tHwAz9/dPbt++DemvYkECPSMIIkmSVqu182gbNBQhxLIskc5cCt/1+t1eGidZkg4GA57nQWcpCkOhafg8EzuAxwhhTMGitunYtu0CBFsmMR5HhwcTMG83Pu3t7U2ikC8UFqGeTpNux7l1a+9P//X9n/3sMYzUNDbw8eFB9/HuSegThXxdlgphgADWEsCTDJlGOByYxtR3nQTY7bloeZ6TONm3I8fwoY58hBIksOjeZ3tHez3opDHKKTivlARGRgnV65p96Na9NCFZWqEpCabqdadZygR+5tghxnQUpo7t6roRPAEeOKHvh3GEohiORyYxFoUcDHa92PczRcknYcSCPtOOAigAABAASURBVFgmSpPpeGLb9mQycRy4SMfz/DCMZZmVJBUREPexilqWlUIMIVOQEiQnChpDwx5iQ4fxfq87bJ2ATkFqjgBwFARW12ESL8sy4HgUJgsLK4Ef61ML4I9hWNt24jjhWEFVcvPz8xDvb2xswH3AzgmCmJubK+S1SqmoKXKxkKMoCq4TTAXcK0mSMCdLc9PxdDo20CxeZmVRS0OIHTPQFkwwluXA/PVqfTwYBp7f73Rd04Kcqz6egBBA56g3iBwvcpwn9b9pxI7jTg1zOHanOooiHKeB5RhDCD0m0Agsq3dyDF4VmE2oPdMYd7vDTnvYbo+6nUmvB6bJHI3gKRgDz/Is3WqftI8PTwa94clR68G9h9sPt/e39w53D072D9snrX63Nx5OjIlhT40Mbp8Tq+UaYOjWxmalUCzl8iovnt86fWZ19dTy8vVz57/yuZe/9cU3v/H517/x+Tdeff6ZV69ffe25Z4BevHLxpauXPvfsNeh59sLZL736EjSunT0lU0RkTqedk3H3BKdptVhKghDg27edp7U5mbaPjrsnLX00dk0Lfvbbnb3tnds3bt67/WB7e++41Ts+6dz87N677//i/sMd23JvfPyJIojNai3xw+O9g89uflosFj755JPDkw5B83C9H316++NPbu4+Prx398HNT2/e/OTmzU9vPLh/d2f74cnB/j4Y4Z2d/d3tTz/86BZ4HJ9+cuvTT+7cvHH/zu2H9+8+vHvn5iefvvfuu3/0//yv/uSP//jw8Khea3AcB1LR6XRc1/744w+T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rWq9nBKRaY0+u/1Ro1lUc9zuzh2SCCtleTrufftbXz1/duvqlQvPP/fMd7719d/65jd+57e//q1vfvG3v/vG73zny9/9rW//u//wt/69f/SdL3z+9Wa9srYy/4e///2vvvX5L3z+1S998bXXXnv+rbfeePONV77webDrL37zG19987XXvvTFL3zjq1/6ype/9M2vf/Vb3/jqG6+9+uUvfeGrX/nS17/2Fkz+29//xh/+3rf+wR9857/zd7/zra+99drLr7760otfevONr335y1/+/Juvv/Lyl77wxt/7u7//e7/zfVj6ueeunz9/vt5slGtVWVNLZQjBtl597bUvv/XVL375K9efe/7MufPLq2svv/q5l197/XNvfv7NL3zpS1/56le//o2vf+vb3/yt7zz7wovPvfjSCy++/OIrr77y6muvvPb6a6+/+bk33nzp5VdfePmV51946Znnnr/2zLNXnrn+tD53/uK5CxfPnrsA04J92QKA2Dq9eeq0JKuyqmm5Qr5YKhTBw6jATkrlcqFcUvO5IIqCCKUIQSwuqQrP84BrxUq5VK2UADaA4AJq1Uq1qqg5OZefeYiVaqXRrM3NN5+E8HCExZXVuaXl5uJSfX4B+qvNuRoMaDYac83m4uLi2tr61qnNM2fPwPYuXrn+wssZxs35xQ8+/Og//V//0//kP/lP/rP/7D/7D//D/+H/8b/4zw+Oj+Cwm2fOQCbsrW98+4tvfb2xsPzsK6+88Nprb37+i1/4yltf+urXvvTWVz//pS/Dz6vXn33+xZfOX7h06syZucWlOElkWc4QmqUdVpZX1tfWNjbnl5YXl1dX1tZlUTp9+jScBvKqoigTBJlhkpckmuHKdbigerFSVQtFXpYyEntRYDp2RlIUw/GiLKs5LV8slsrVeg1OJKtKvdkAFBuPx1mcaLKCkkSWZcywtCAwYKhUlRIFiuczhkY0fdBpH3U67dFwqOtj25pYlu65XhRRJF0plWuV6sryoihw/W5nZ/vBZzc/frzzoN9rDfpdAqXf/ebXyqWCY5sP7939kz/5k+bc3O/87u+CDX68v+f6npbLgSEhSAy4LEpSRqSyKs0vNkuVgigxxTJLYL0/2j5q3T44uHF8fPukc68/2m2175907kLnSeveUevucftOq3uv1Xnw7s//4t33f/DOe385o5//5Ts//8t3f/4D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);background-size:cover;background-position:center;">
                <div>
                    <div class="login-crest">{svg_mark(28, "white")}</div>
                    <div class="login-brand">MASTERS UNIVERSITY</div>
                </div>
                <div>
                    <h1 class="login-big">University data.<br>Governance.<br>Intelligence.</h1>
                    <p class="login-copy">
                        A secure, unified platform for university data,
                        performance monitoring and governed decision-making.
                    </p>
                </div>
                <div class="login-features">
                    <span>Secure access</span>
                    <span>Governed data</span>
                    <span>Business intelligence</span>
                </div>
            </div>
            """)

    with login_right:
        with st.container(key="login_form"):
            html_md(
                """
                <div>
                    <div class="login-form-title">Welcome back</div>
                    <div class="login-form-sub">Sign in with your university employment account.</div>
                </div>
                """)
            # A form, not loose widgets: Streamlit only commits a text input on
            # typing/blur, and browser autofill does neither, so a plain button
            # click used to submit empty fields. A form submits what's on screen
            # (and also lets Enter sign in).
            with st.form("login", border=False):
                role_options = list(ROLES.keys())
                last_role = st.session_state.get("last_role") or cookie("dgbi_last_role")
                selected_role = st.selectbox(
                    "Sign in as",
                    role_options,
                    index=role_options.index(last_role) if last_role in ROLES else 0,
                    key="login_role",
                    filter_mode=None,  # a plain dropdown: no typing into it
                    help=(
                        "Select the university role associated with this account. "
                        "The selection is checked against the role stored in PostgreSQL."
                    ),
                )

                email = st.text_input(
                    "Employment email",
                    placeholder="name@university.edu",
                    key="login_email",
                    autocomplete="username",
                    max_chars=254,
                )
                password = st.text_input(
                    "Password",
                    placeholder="Enter your password",
                    type="password",
                    key="login_password",
                    autocomplete="current-password",
                    max_chars=128,
                )
                submitted = st.form_submit_button("Sign in", width="stretch", type="primary", key="sign_in")

            if st.session_state.get("signout_reason") and not submitted:
                st.info(st.session_state.signout_reason)
            if submitted:
                st.session_state.signout_reason = None
                user, error = authenticate_user(email, password, selected_role)
                if user:
                    st.query_params.clear()
                    start_session(user)
                    # The login event is recorded using the actual person, not the DB role.
                    log_event(
                        get_engine(ROLES[user["role_key"]]),
                        "LOGIN",
                        user["employment_email"],
                        f"{user['full_name']} signed in as {user['role_key']}.",
                    )
                    st.rerun()
                else:
                    st.error(error)

            html_md(
                """
                <div class="login-note">
                    Authorized university personnel only. Your identity and dashboard access are recorded for governance and audit purposes.
                </div>
                """)
    st.stop()

# ---------------------------------------------------------------------------
# Authenticated shell
# ---------------------------------------------------------------------------

role_label = st.session_state.role_label
user_email = st.session_state.get("user_email", "")
full_name = st.session_state.get("full_name", "University User")
department = st.session_state.get("department", "")
db_user = ROLES[role_label]
engine = get_engine(db_user)

# Every rerun: the account must still be active with the same role (an
# admin's change applies within ACCOUNT_RECHECK_SECONDS), and the session
# must be inside both the idle and absolute limits.
_now = time.time()
_account = current_account(st.session_state.user_id, st.session_state.session_epoch)
if _account is None or _account["role_key"] != role_label:
    sign_out("Your session has ended. Please sign in again.")
if _now - st.session_state.get("last_seen", _now) > IDLE_SECONDS:
    sign_out("You were signed out after 30 minutes of inactivity.")
if _now > st.session_state.session_expires:
    sign_out("Your session reached its 8-hour limit. Please sign in again.")
st.session_state.last_seen = _now

write_cookies({
    SESSION_COOKIE: (make_session_token(st.session_state.user_id, st.session_state.session_epoch,
                                        st.session_state.session_expires), IDLE_SECONDS),
    "dgbi_last_role": (role_label, ONE_YEAR),
    "dgbi_theme": (st.session_state.theme, ONE_YEAR),
    "dgbi_landing": (prefs()["landing"], ONE_YEAR),
})

# Development only: with DGBI_DEV_MODE=1 in .env, a University Management
# account can preview any role's dashboard from the top bar's eye button. The
# preview runs on that role's own database connection, so it shows exactly
# what the role is allowed to see -- never more. Off unless set.
def dev_mode() -> bool:
    """Read on every rerun, so editing .env needs no server restart."""
    value = os.getenv("DGBI_DEV_MODE") or dotenv_values(ENV_FILE).get("DGBI_DEV_MODE") or ""
    return value.strip().lower() in ("1", "true", "yes")


real_role = role_label
can_preview = real_role == "University Management" and dev_mode()
if can_preview and st.session_state.get("dev_view_role") in ROLES:
    role_label = st.session_state.dev_view_role
    db_user = ROLES[role_label]
    engine = get_engine(db_user)

if "page" not in st.session_state:
    st.session_state.page = "dashboard"
if "search_query" not in st.session_state:
    st.session_state.search_query = ""

# Log page views with the authenticated person's identity.
#
# IMPORTANT: Streamlit re-executes this whole script on EVERY interaction —
# each pagination click, filter change or search keystroke. Logging
# unconditionally here wrote a duplicate VIEW row per rerun, which is why
# audit_log showed several identical entries within the same second.
# Only log when the page the user is actually looking at has changed.
_viewing = st.session_state.get("page", "dashboard")
if st.session_state.get("_last_logged_page") != _viewing:
    log_event(
        engine,
        "VIEW",
        user_email,
        f"{full_name} viewed {_viewing} as {role_label}."
    )
    st.session_state._last_logged_page = _viewing

# ---------------------------------------------------------------------------
# Sidebar — icon nav driven entirely by NAV_CONFIG
# ---------------------------------------------------------------------------

with st.sidebar:
    nav_groups = NAV_CONFIG.get(db_user, [("Overview", [("dashboard", "Dashboard")])])
    flat_items = [item for _, items in nav_groups for item in items]
    # Guard against a stale page id if the role changed between logins.
    valid_ids = {page_id for page_id, _ in flat_items}
    if st.session_state.page not in valid_ids:
        st.session_state.page = flat_items[0][0]
    # Mirror the page into the URL (?page=finance) so a refresh keeps it.
    if st.query_params.get("page") != st.session_state.page:
        st.query_params["page"] = st.session_state.page

    for group_name, items in nav_groups:
        html_md(f'<div class="nav-group-label">{group_name}</div>')
        for page_id, label in items:
            is_active = st.session_state.page == page_id
            icon_name = ICON.get(page_id, "circle")
            if st.button(
                label,
                key=f"nav_{page_id}",
                icon=f":material/{icon_name}:",
                width="stretch",
                type="primary" if is_active else "secondary",
            ):
                st.session_state.page = page_id
                st.session_state.search_query = ""
                st.rerun()


# ---------------------------------------------------------------------------
# Top navbar — search, theme toggle, notifications, account menu.
# Pinned into Streamlit's header bar next to its Deploy button (see .st-key-topnav).
# ---------------------------------------------------------------------------

current_page = st.session_state.page
nav_groups_current = NAV_CONFIG.get(db_user, [])
flat_nav_current = {pid: label for _, items in nav_groups_current for pid, label in items}
page_title = flat_nav_current.get(current_page, "Dashboard")
page_subtitle = PAGE_SUBTITLES.get(current_page, ROLE_SUBTITLES.get(role_label, ""))


def get_notifications():
    """Small, honest set of role-appropriate notifications — only queries
    tables the current role actually has SELECT on."""
    notes = []
    if db_user != "management_role":
        return notes
    status = try_query(
        engine,
        """
        SELECT r.run_id, r.status, r.finished_at,
               (SELECT COUNT(*) FROM dq_issue i WHERE i.run_id = r.run_id AND i.severity = 'High') AS rejected,
               (SELECT COUNT(*) FROM mdm_match_review) AS open_reviews
        FROM etl_run r ORDER BY r.run_id DESC LIMIT 1
        """,
    )
    if status is None or status.empty:
        return notes
    run = status.iloc[0]
    if prefs()["notify_etl"]:
        when = str(run["finished_at"])[:16] if run["finished_at"] is not None else "—"
        notes.append(f"Warehouse load #{run['run_id']} {run['status']} ({when}).")
    if prefs()["notify_quality"]:
        if run["open_reviews"]:
            notes.append(f"{run['open_reviews']:,} record(s) are waiting in Match Review.")
        if run["rejected"]:
            notes.append(f"{run['rejected']:,} source row(s) were rejected by the last load.")
    return notes


with st.container(key="topbar"):
    topbar_brand(toggles_sidebar=True)
    with st.container(key="topsearch", horizontal=True, vertical_alignment="center"):
        st.session_state.search_query = st.text_input(
            "Search",
            value=st.session_state.search_query,
            placeholder=f"Search {page_title.lower()}…",
            label_visibility="collapsed",
            icon=":material/search:",
            key=f"search_{current_page}",
            autocomplete="off",
            width="stretch",
        )
        if can_preview:
            def preview_as(option: str):
                # A callback runs before the rerun, so it may still close the
                # picker (its open state can't change once it's drawn).
                st.session_state.dev_view_role = None if option == real_role else option
                st.session_state.search_query = ""
                st.session_state.role_picker = False
                log_event(engine, "DEV_PREVIEW", user_email, f"{full_name} previewed the {option} dashboard.")

            # Joined to the end of the search bar (see .st-key-topsearch CSS).
            with st.popover(ROLE_SHORT.get(role_label, role_label), icon=":material/visibility:",
                            help="Dev mode: preview another role's dashboard",
                            key="role_picker", on_change="rerun"):
                st.caption("Preview the dashboard as")
                for option in ROLES:
                    st.button(ROLE_SHORT[option], key=f"preview_{option}", width="stretch",
                              type="primary" if option == role_label else "secondary",
                              disabled=option == role_label, on_click=preview_as, args=(option,))

    with st.container(key="topnav", horizontal=True, vertical_alignment="center", gap="small"):
        theme_toggle()

        notifications = get_notifications()
        with st.popover(
            str(len(notifications)) if notifications else "",
            icon=":material/notifications:",
            help="Notifications",
        ):
            if notifications:
                for note in notifications:
                    st.write(md_escape(note))
            else:
                st.caption("No new notifications.")

        with st.popover(full_name, icon=":material/account_circle:"):
            st.markdown(f"**{md_escape(full_name)}**")
            st.caption(f"{ROLE_SHORT.get(real_role, real_role)} · {md_escape(user_email)}")
            if st.button("Log out", icon=":material/logout:", width="stretch",
                         help="Signs this account out on every device"):
                log_event(
                    engine,
                    "LOGOUT",
                    user_email,
                    f"{full_name} signed out of the DGBI system."
                )
                end_sessions(st.session_state.user_id, st.session_state.session_epoch)
                sign_out()

html_md(
    f"""
    <div class="page-head">
        <div class="page-kicker">{ROLE_SHORT.get(role_label, role_label)}{" · dev preview" if role_label != real_role else ""}</div>
        <div class="page-title">{page_title}</div>
        <div class="page-sub">{page_subtitle}</div>
    </div>
    """)


# ===========================================================================
# Page renderers
# ===========================================================================

def session_select(table: str, key: str):
    """Session filter shared by the session-based pages; None means all sessions."""
    all_sessions = try_query(engine, f"SELECT DISTINCT session FROM {table} ORDER BY session DESC")
    sessions = all_sessions["session"].tolist() if all_sessions is not None else []
    chosen = st.selectbox("Session", ["All sessions"] + sessions, key=key, width=260, filter_mode=None)
    return None if chosen == "All sessions" else chosen


def short_faculty(series: pd.Series) -> pd.Series:
    """'Faculty of Science' -> 'Science', so legends fit on one line."""
    return series.str.replace("Faculty of ", "", regex=False)


# Fixed order so each faculty keeps the same color on every chart.
FACULTY_ORDER = {"faculty": [
    "Arts and Humanities", "Computing and Information Technology",
    "Management and Social Sciences", "Science",
]}


def render_dashboard_registry():
    session_filter = session_select("fact_enrolment", "enr_session")

    df = try_query(
        engine,
        """
        SELECT d.department_name, d.faculty, f.session, COUNT(*) AS students
        FROM fact_enrolment f
        JOIN dim_department d ON d.department_key = f.department_key
        WHERE (:session IS NULL OR f.session = :session)
        GROUP BY d.department_name, d.faculty, f.session
        ORDER BY f.session
        """,
        {"session": session_filter},
    )
    if df is None or df.empty:
        return

    gender_df = try_query(
        engine,
        """
        SELECT s.gender, COUNT(*) AS students
        FROM fact_enrolment f
        JOIN dim_student_master s ON s.student_key = f.student_key
        WHERE (:session IS NULL OR f.session = :session)
        GROUP BY s.gender
        """,
        {"session": session_filter},
    )
    _, delta_pct = session_delta(engine, "fact_enrolment", "COUNT(*)", session_filter)
    female = 0
    if gender_df is not None and not gender_df.empty:
        female = gender_df.loc[gender_df["gender"] == "Female", "students"].sum() / gender_df["students"].sum() * 100

    metric_row(
        ("Total students", f"{df['students'].sum():,}", *delta_args(delta_pct)),
        ("Faculties", f"{df['faculty'].nunique():,}"),
        ("Departments", f"{df['department_name'].nunique():,}"),
        ("Female students", f"{female:.0f}%"),
    )

    left, right = st.columns([2, 1], gap="medium")
    with left:
        faculty_df = df.groupby(["session", "faculty"], as_index=False)["students"].sum()
        faculty_df["faculty"] = short_faculty(faculty_df["faculty"])
        fig = px.bar(
            faculty_df, x="session", y="students", color="faculty", category_orders=FACULTY_ORDER,
            labels={"session": "Session", "students": "Students", "faculty": "Faculty"},
        )
        chart_card("Enrolment by session", fig, "Stacked by faculty")
    with right:
        if gender_df is not None and not gender_df.empty:
            fig = px.pie(gender_df, names="gender", values="students", hole=0.62)
            fig.update_traces(textinfo="percent", sort=False)
            chart_card("Gender split", fig, "Share of enrolled students")

    dept_df = df.groupby("department_name", as_index=False)["students"].sum().sort_values("students")
    fig = px.bar(
        dept_df, x="students", y="department_name", orientation="h",
        labels={"students": "Students", "department_name": ""},
    )
    chart_card("Students by department", fig, height=440)


def render_dashboard_management():
    """Cross-domain institutional overview — management_role has SELECT on
    every table, so this pulls one headline figure from each domain rather
    than reusing the Audit Log page as a stand-in dashboard."""
    totals = try_query(engine, """
        SELECT (SELECT COUNT(DISTINCT student_key) FROM fact_enrolment) AS students,
               (SELECT COALESCE(SUM(amount_paid), 0) FROM fact_finance) AS fees,
               (SELECT COUNT(*) FROM dim_staff_master) AS staff,
               (SELECT COUNT(*) FROM fact_research_output) AS research
    """)
    if totals is None or totals.empty:
        return
    t = totals.iloc[0]
    metric_row(
        ("Total students", f"{int(t['students']):,}"),
        ("Fees collected", naira(t["fees"])),
        ("Staff", f"{int(t['staff']):,}"),
        ("Research outputs", f"{int(t['research']):,}"),
    )

    enrol_df = try_query(
        engine,
        "SELECT session, COUNT(*) AS students FROM fact_enrolment GROUP BY session ORDER BY session",
    )
    finance_df = try_query(
        engine,
        "SELECT session, SUM(amount_paid) AS collected FROM fact_finance GROUP BY session ORDER BY session",
    )

    ch1, ch2 = st.columns(2, gap="medium")
    with ch1:
        if enrol_df is not None and not enrol_df.empty:
            fig = px.line(enrol_df, x="session", y="students", markers=True,
                          labels={"session": "Session", "students": "Students"})
            fig.update_traces(line_width=3, marker_size=8)
            chart_card("Student population", fig, "Enrolled students per session")
    with ch2:
        if finance_df is not None and not finance_df.empty:
            fig = px.bar(finance_df, x="session", y="collected",
                         labels={"session": "Session", "collected": "Collected (₦)"})
            chart_card("Fees collected", fig, "Total payments per session", money_axis="y")

    staff_dept_df = try_query(
        engine,
        """
        SELECT d.department_name, COUNT(*) AS staff
        FROM dim_staff_master s
        JOIN dim_department d ON d.department_key = s.department_key
        GROUP BY d.department_name ORDER BY staff
        """,
    )
    pass_df = try_query(
        engine,
        """
        SELECT session, AVG(CASE WHEN score >= 40 THEN 100.0 ELSE 0 END) AS pass_rate
        FROM fact_exam_results GROUP BY session ORDER BY session
        """,
    )

    ch3, ch4 = st.columns(2, gap="medium")
    with ch3:
        if staff_dept_df is not None and not staff_dept_df.empty:
            fig = px.bar(staff_dept_df, x="staff", y="department_name", orientation="h",
                         labels={"staff": "Staff", "department_name": ""})
            chart_card("Staff by department", fig, "Headcount per department", height=420)
    with ch4:
        if pass_df is not None and not pass_df.empty:
            fig = px.line(pass_df, x="session", y="pass_rate", markers=True,
                          labels={"session": "Session", "pass_rate": "Pass rate (%)"})
            fig.update_traces(line_width=3, marker_size=8, line_color=CHART_COLORS[1])
            fig.update_yaxes(ticksuffix="%")
            chart_card("Exam pass rate", fig, "Share of results scoring 40 or above", height=420)


def render_students():
    """Student records list with search. Columns reflect the real
    dim_student_master / fact_enrolment schema — there is no cgpa or level
    column in the warehouse, so status (from fact_enrolment) stands in for
    the mockup's status badge instead."""
    df = try_query(
        engine,
        """
        SELECT s.matric_no, s.full_name, d.department_name,
               s.gender, s.admission_year, f.status,
               CASE s.match_method
                   WHEN 'auto' THEN 'Verified'
                   WHEN 'steward' THEN 'Verified by steward'
                   WHEN 'pending_review' THEN 'Awaiting match review'
                   ELSE 'No admission record'
               END AS record_check
        FROM dim_student_master s
        JOIN dim_department d ON d.department_key = s.department_key
        LEFT JOIN fact_enrolment f ON f.student_key = s.student_key
        ORDER BY s.matric_no
        """,
    )
    if df is None:
        return
    df = filter_by_search(df, st.session_state.search_query)
    with card("Student records", f"{len(df):,} students match the current search."):
        data_table(df, key="students", height=560)


def render_admissions():
    """Admissions by intake year, sourced straight from dim_student_master's
    admission_year — there is no separate admissions fact table, so this is
    deliberately a different cut of the data than the Enrolment page (which
    is grouped by academic session instead of admission year)."""
    df = try_query(
        engine,
        """
        SELECT s.admission_year, d.department_name, d.faculty, COUNT(*) AS admitted
        FROM dim_student_master s
        JOIN dim_department d ON d.department_key = s.department_key
        WHERE s.admission_year IS NOT NULL
        GROUP BY s.admission_year, d.department_name, d.faculty
        ORDER BY s.admission_year DESC
        """,
    )
    if df is None:
        return
    df = filter_by_search(df, st.session_state.search_query)
    if df.empty:
        st.info("No admissions match the current search.")
        return

    by_year = df.groupby("admission_year", as_index=False)["admitted"].sum()
    metric_row(
        ("Admissions on record", f"{df['admitted'].sum():,}"),
        ("Intake years covered", f"{df['admission_year'].nunique():,}"),
        ("Largest intake", f"{int(by_year.loc[by_year['admitted'].idxmax(), 'admission_year'])}"),
    )

    left, right = st.columns([2, 1], gap="medium")
    with left:
        year_faculty = df.groupby(["admission_year", "faculty"], as_index=False)["admitted"].sum()
        year_faculty["faculty"] = short_faculty(year_faculty["faculty"])
        fig = px.bar(
            year_faculty, x="admission_year", y="admitted", color="faculty", category_orders=FACULTY_ORDER,
            labels={"admission_year": "Intake year", "admitted": "Admitted", "faculty": "Faculty"},
        )
        fig.update_xaxes(type="category")
        chart_card("Admissions by intake year", fig, "Stacked by faculty")
    with right:
        by_faculty = df.groupby("faculty", as_index=False)["admitted"].sum()
        by_faculty["faculty"] = short_faculty(by_faculty["faculty"])
        fig = px.pie(by_faculty, names="faculty", values="admitted", color="faculty",
                     category_orders=FACULTY_ORDER, hole=0.62)
        fig.update_traces(textinfo="percent")
        chart_card("Share by faculty", fig)

    section_header("Admissions by department")
    data_table(df, key="admissions", height=420)


def render_financials():
    session_filter = session_select("fact_finance", "fin_session")

    # Aggregated in PostgreSQL: the page used to pull every payment row
    # (15,000) into Python just to total them.
    summary = try_query(
        engine,
        """
        SELECT session, fee_type, COUNT(*) AS payments,
               SUM(amount_paid) AS total_collected, AVG(amount_paid) AS average_payment
        FROM fact_finance
        WHERE (:session IS NULL OR session = :session)
        GROUP BY session, fee_type
        ORDER BY session, fee_type
        """,
        {"session": session_filter},
    )
    if summary is None or summary.empty:
        return

    _, delta_pct = session_delta(engine, "fact_finance", "SUM(amount_paid)", session_filter)
    total, payments = summary["total_collected"].sum(), summary["payments"].sum()
    metric_row(
        ("Total collected", naira(total), *delta_args(delta_pct)),
        ("Payments", f"{payments:,}"),
        ("Average payment", naira(total / payments)),
    )
    left, right = st.columns(2, gap="medium")
    with left:
        fig = px.bar(summary, x="session", y="total_collected", color="fee_type",
                     labels={"session": "Session", "total_collected": "Collected (₦)", "fee_type": "Fee type"})
        chart_card("Fees collected by session", fig, money_axis="y")
    with right:
        fig = px.line(summary, x="session", y="average_payment", color="fee_type", markers=True,
                      labels={"session": "Session", "average_payment": "Average (₦)", "fee_type": "Fee type"})
        fig.update_traces(line_width=3, marker_size=8)
        chart_card("Average payment by session", fig, money_axis="y")

    section_header("Collection summary", "Payments grouped by session and fee type.")
    data_table(filter_by_search(summary, st.session_state.search_query), key="finance")


def render_staffing():
    all_depts = try_query(
        engine, "SELECT department_name, faculty FROM dim_department ORDER BY faculty, department_name"
    )
    faculties = sorted(all_depts["faculty"].unique().tolist()) if all_depts is not None else []

    with st.container(horizontal=True, gap="medium"):
        chosen_faculty = st.selectbox("Faculty", ["All faculties"] + faculties, key="hr_faculty", width=340, filter_mode=None)
        faculty_filter = None if chosen_faculty == "All faculties" else chosen_faculty

        depts_in_scope = (
            all_depts[all_depts["faculty"] == faculty_filter]["department_name"].tolist()
            if faculty_filter and all_depts is not None
            else (all_depts["department_name"].tolist() if all_depts is not None else [])
        )
        chosen = st.selectbox("Department", ["All departments"] + depts_in_scope, key="hr_dept", width=300, filter_mode=None)
        dept_filter = None if chosen == "All departments" else chosen

    df = try_query(
        engine,
        """
        SELECT d.department_name, d.faculty, s.designation, s.gender, f.salary
        FROM fact_staffing f
        JOIN dim_staff_master s ON s.staff_key = f.staff_key
        JOIN dim_department d ON d.department_key = f.department_key
        WHERE (:faculty IS NULL OR d.faculty = :faculty)
          AND (:dept IS NULL OR d.department_name = :dept)
        """,
        {"faculty": faculty_filter, "dept": dept_filter},
    )
    if df is None or df.empty:
        return

    metric_row(
        ("Total staff", f"{len(df):,}"),
        ("Average salary", naira(df["salary"].mean())),
        ("Departments shown", f"{df['department_name'].nunique():,}"),
        ("Professors", f"{(df['designation'] == 'Professor').sum():,}"),
    )

    rank_order = ["Assistant Lecturer", "Lecturer II", "Lecturer I", "Senior Lecturer", "Professor"]
    left, right = st.columns([2, 1], gap="medium")
    with left:
        summary = df.groupby(["department_name", "designation"], as_index=False).size()
        dept_order = df["department_name"].value_counts(ascending=True).index.tolist()
        fig = px.bar(
            summary, x="size", y="department_name", color="designation", orientation="h",
            category_orders={"department_name": dept_order[::-1], "designation": rank_order},
            labels={"size": "Staff", "department_name": "", "designation": "Designation"},
        )
        chart_card("Staff by department", fig, "Stacked by designation", height=460)
    with right:
        gender_summary = df.groupby("gender", as_index=False).size()
        fig = px.pie(gender_summary, names="gender", values="size", hole=0.62)
        fig.update_traces(textinfo="percent", sort=False)
        chart_card("Gender split", fig, height=200)

        salary = df.groupby("designation", as_index=False)["salary"].mean()
        fig = px.bar(salary, x="salary", y="designation", orientation="h",
                     category_orders={"designation": rank_order[::-1]},
                     labels={"salary": "Average salary (₦)", "designation": ""})
        chart_card("Average salary by rank", fig, height=180, money_axis="x")

    section_header("Staff records")
    data_table(filter_by_search(df, st.session_state.search_query), key="staff", height=420)


def render_exams():
    session_filter = session_select("fact_exam_results", "exam_session")

    # Aggregated in PostgreSQL. The page used to pull all ~52,000 scores into
    # Python, and the box plot shipped every one of them to the browser;
    # now the database returns per-course figures and each session's quartiles.
    params = {"session": session_filter}
    summary = try_query(
        engine,
        """
        SELECT course_code, session, COUNT(*) AS results, AVG(score) AS average_score,
               AVG(CASE WHEN score >= 40 THEN 100.0 ELSE 0 END) AS pass_rate
        FROM fact_exam_results
        WHERE (:session IS NULL OR session = :session)
        GROUP BY course_code, session
        ORDER BY session, course_code
        """,
        params,
    )
    spread = try_query(
        engine,
        """
        SELECT session, MIN(score) AS lo, MAX(score) AS hi,
               percentile_cont(ARRAY[0.25, 0.5, 0.75]) WITHIN GROUP (ORDER BY score) AS q
        FROM fact_exam_results
        WHERE (:session IS NULL OR session = :session)
        GROUP BY session ORDER BY session
        """,
        params,
    )
    if summary is None or summary.empty or spread is None:
        return

    results = summary["results"].sum()
    weighted = lambda col: (summary[col] * summary["results"]).sum() / results
    pass_rate = weighted("pass_rate")
    metric_row(
        ("Average score", f"{weighted('average_score'):.1f}"),
        ("Pass rate", f"{pass_rate:.1f}%", "Pass mark: 40", "positive" if pass_rate >= 50 else "negative"),
        ("Courses", f"{summary['course_code'].nunique():,}"),
        ("Results recorded", f"{results:,}"),
    )

    left, right = st.columns([3, 2], gap="medium")
    with left:
        quartiles = spread["q"].tolist()
        fig = go.Figure(go.Box(
            x=spread["session"], lowerfence=spread["lo"], upperfence=spread["hi"],
            q1=[q[0] for q in quartiles], median=[q[1] for q in quartiles], q3=[q[2] for q in quartiles],
            marker_color=CHART_COLORS[0], name="Score",
        ))
        fig.update_layout(xaxis_title="Session", yaxis_title="Score")
        fig.add_hline(y=40, line_dash="dot", line_color=CHART_COLORS[4],
                      annotation_text="Pass mark", annotation_font_color=CHART_COLORS[4])
        chart_card("Score distribution", fig, "Spread of scores per session", height=380)
    with right:
        by_course = (summary.assign(total=summary["average_score"] * summary["results"])
                     .groupby("course_code", as_index=False)[["total", "results"]].sum())
        by_course["score"] = by_course["total"] / by_course["results"]
        by_course = by_course.nsmallest(10, "score")
        fig = px.bar(by_course.sort_values("score", ascending=False), x="score", y="course_code",
                     orientation="h", text_auto=".1f",
                     labels={"score": "Average score", "course_code": ""})
        fig.update_traces(marker_color=CHART_COLORS[3], textposition="outside", cliponaxis=False)
        # Averages sit within a few points of each other; a zero baseline hides the gaps.
        fig.update_xaxes(range=[by_course["score"].min() - 3, by_course["score"].max() + 1.5])
        chart_card("Lowest-scoring courses", fig, "Ten courses with the lowest average", height=380)

    section_header("Course performance", "Average score and pass rate per course and session.")
    data_table(filter_by_search(summary, st.session_state.search_query), key="exams", height=420)


def render_research():
    year_bounds = try_query(engine, "SELECT MIN(year) AS lo, MAX(year) AS hi FROM fact_research_output")
    if year_bounds is None or year_bounds.empty or year_bounds["lo"][0] is None:
        st.info("No research outputs recorded yet.")
        return

    lo, hi = int(year_bounds["lo"][0]), int(year_bounds["hi"][0])
    yr_range = st.slider("Year range", lo, hi, (lo, hi), key="res_years", width=420)

    df = try_query(
        engine,
        "SELECT year, funding_amount FROM fact_research_output WHERE year BETWEEN :lo AND :hi",
        {"lo": yr_range[0], "hi": yr_range[1]},
    )
    if df is None or df.empty:
        return

    metric_row(
        ("Total outputs", f"{len(df):,}"),
        ("Total funding", naira(df["funding_amount"].sum())),
        ("Average funding / output", naira(df["funding_amount"].mean())),
    )

    summary = df.groupby("year", as_index=False).agg(
        outputs=("year", "size"), total_funding=("funding_amount", "sum"),
        average_funding=("funding_amount", "mean"),
    )
    left, right = st.columns(2, gap="medium")
    with left:
        fig = px.bar(summary, x="year", y="outputs", labels={"year": "Year", "outputs": "Outputs"})
        fig.update_xaxes(type="category")
        chart_card("Research outputs per year", fig)
    with right:
        fig = px.line(summary, x="year", y="total_funding", markers=True,
                      labels={"year": "Year", "total_funding": "Funding (₦)"})
        fig.update_traces(line_width=3, marker_size=8, line_color=CHART_COLORS[2])
        fig.update_xaxes(type="category")
        chart_card("Funding per year", fig, money_axis="y")

    section_header("Funding by year")
    data_table(filter_by_search(summary, st.session_state.search_query), key="research")


AUDIT_ROW_LIMIT = 5000


def render_audit_log():
    today = pd.Timestamp.today().date()
    with st.container(horizontal=True, gap="medium", vertical_alignment="bottom"):
        days = st.date_input("Period", (today - pd.Timedelta(days=30), today), max_value=today,
                             key="audit_period", width=280)
        actions = try_query(engine, "SELECT DISTINCT action FROM audit_log ORDER BY action")
        chosen = st.multiselect("Actions", actions["action"].tolist() if actions is not None else [],
                                key="audit_actions", placeholder="All actions", filter_mode=None, width=420)
    if not isinstance(days, tuple) or len(days) != 2:
        st.caption("Pick an end date.")
        return
    df = try_query(engine, f"""
        SELECT log_id, changed_at, action, changed_by, table_name, row_count, notes
        FROM audit_log
        WHERE changed_at >= :start AND changed_at < :end
          AND (CAST(:actions AS TEXT[]) IS NULL OR action = ANY(CAST(:actions AS TEXT[])))
        ORDER BY changed_at DESC
        LIMIT {AUDIT_ROW_LIMIT}
    """, {"start": days[0], "end": days[1] + pd.Timedelta(days=1), "actions": chosen or None}, fresh=True)
    if df is None:
        return
    df = filter_by_search(df, st.session_state.search_query)
    if df.empty:
        st.info("No audit events match these filters.")
        return
    metric_row(
        ("Events", f"{len(df):,}" + ("+" if len(df) == AUDIT_ROW_LIMIT else "")),
        ("People", f"{df['changed_by'].nunique():,}"),
        ("Exports", f"{(df['action'] == 'EXPORT').sum():,}"),
        ("Latest event", str(df["changed_at"].max())[:16]),
    )
    per_day = (df.assign(day=df["changed_at"].dt.strftime("%d %b"), sort=df["changed_at"].dt.date)
               .groupby(["sort", "day", "action"], as_index=False).size())
    fig = px.bar(per_day, x="day", y="size", color="action", labels={"day": "", "size": "Events", "action": ""})
    fig.update_xaxes(type="category")
    chart_card("Activity per day", fig, height=260)

    section_header("Events", f"Newest first, up to {AUDIT_ROW_LIMIT:,}.")
    data_table(df, key="audit", height=520)
    period = f"{days[0]} to {days[1]}" + (f"; actions: {', '.join(chosen)}" if chosen else "")
    export_buttons(df, "Audit log", period, key="audit_export")


# What the Access Control page checks, in display order.
ACCESS_DATASETS = [
    ("Students", "dim_student_master"),
    ("Enrolment", "fact_enrolment"),
    ("Exams", "fact_exam_results"),
    ("Finance", "fact_finance"),
    ("Staff", "dim_staff_master"),
    ("Staffing", "fact_staffing"),
    ("Research", "fact_research_output"),
    ("Source systems", "src_admissions"),
    ("Data quality", "dq_issue"),
    ("Audit log", "audit_log"),
]


def render_access_control():
    """Read live from PostgreSQL's privilege functions, so it can never drift
    from the real GRANTs (the old matrix was typed in by hand)."""
    roles = list(ROLES.values())
    tables = [t for _, t in ACCESS_DATASETS]
    grants = try_query(engine, """
        SELECT r AS role, t AS tbl,
               has_table_privilege(r, t, 'SELECT') AS full_read,
               has_any_column_privilege(r, t, 'SELECT') AS some_read,
               has_table_privilege(r, t, 'INSERT') AS can_insert,
               (SELECT string_agg(a.attname, ', ' ORDER BY a.attnum) FROM pg_attribute a
                 WHERE a.attrelid = t::regclass AND a.attnum > 0 AND NOT a.attisdropped
                   AND has_column_privilege(r, t, a.attname, 'SELECT')) AS readable_columns,
               (SELECT COUNT(*) FROM pg_attribute a
                 WHERE a.attrelid = t::regclass AND a.attnum > 0 AND NOT a.attisdropped) AS total_columns
        FROM unnest(CAST(:roles AS TEXT[])) r CROSS JOIN unnest(CAST(:tables AS TEXT[])) t
    """, {"roles": roles, "tables": tables})
    admin = try_query(engine, """
        SELECT r AS role,
               has_table_privilege(r, 'mdm_match_decision', 'INSERT') AS steward,
               has_function_privilege(r, 'dgbi_list_users()', 'EXECUTE') AS user_admin
        FROM unnest(CAST(:roles AS TEXT[])) r
    """, {"roles": roles})
    if grants is None or admin is None:
        return
    by_cell = {(g.role, g.tbl): g for g in grants.itertuples(index=False)}
    label_of = {db: label for label, db in ROLES.items()}

    def cell(g):
        if g.full_read:
            return '<span class="tick-yes">✓</span>'
        if g.some_read:
            readable = len((g.readable_columns or "").split(", "))
            return f'<span class="tick-part">◐<span class="sub">{readable}/{g.total_columns} columns</span></span>'
        if g.can_insert:
            return '<span class="tick-part">✎<span class="sub">add only</span></span>'
        return '<span class="tick-no">✗</span>'

    section_header("Who can read what",
                   "Live from PostgreSQL. ✓ every column · ◐ some columns (listed below) · "
                   "✎ can add entries but not read them · ✗ no access.")
    head = "".join(f"<th>{html.escape(label)}</th>" for label, _ in ACCESS_DATASETS)
    body = "".join(
        f"<tr><td>{html.escape(ROLE_SHORT.get(label_of[r], r))}</td>"
        + "".join(f"<td>{cell(by_cell[(r, t)])}</td>" for t in tables) + "</tr>"
        for r in roles)
    html_md(f'''<div class="panel access-scroll"><table class="access-table">
        <thead><tr><th>Role</th>{head}</tr></thead><tbody>{body}</tbody></table></div>''')

    partial = grants[grants["some_read"] & ~grants["full_read"]]
    if not partial.empty:
        dataset_of = {t: label for label, t in ACCESS_DATASETS}
        section_header("Column-level grants", "Where a role sees only part of a table, exactly which columns.")
        data_table(pd.DataFrame({
            "role": [ROLE_SHORT.get(label_of[r], r) for r in partial["role"]],
            "dataset": partial["tbl"].map(dataset_of),
            "readable_columns": partial["readable_columns"],
            "hidden_columns": partial["total_columns"] - partial["readable_columns"].str.count(",") - 1,
        }), key="column_grants")

    section_header("Write access", "Beyond the audit log, only these changes can be made from the dashboard.")
    data_table(pd.DataFrame({
        "role": [ROLE_SHORT.get(label_of[r], r) for r in admin["role"]],
        "match_decisions": admin["steward"].map({True: "Can record", False: "—"}),
        "user_accounts": admin["user_admin"].map({True: "Can administer", False: "—"}),
    }), key="write_access")
    st.caption("Password hashes and sign-in attempts can't be read by any dashboard role; "
               "accounts are reached only through audited database functions.")


MATCH_LABELS = {
    "auto": "Linked automatically",
    "steward": "Decided in Match Review",
    "pending_review": "Awaiting match review",
    "unmatched": "No record in the other system",
    "review": "Awaiting match review",
    "steward_rejected": "Ruled not the same person",
}


def latest_run():
    """The most recent warehouse load (etl_run row as a Series), or None."""
    runs = try_query(engine, "SELECT * FROM etl_run ORDER BY run_id DESC LIMIT 1")
    return runs.iloc[0] if runs is not None and not runs.empty else None


def render_data_quality():
    """What the warehouse loads found and did. Every figure comes from the
    tracking tables load_warehouse.py writes on each run (etl_run, dq_issue,
    mdm_match_review) -- nothing here is invented or illustrative."""
    run = latest_run()
    if run is None:
        st.info("No warehouse load has run yet. Run python setup_db.py --load to populate this page.")
        return
    stats = run["stats"] or {}
    if run["status"] != "succeeded":
        st.error(f"Load #{run['run_id']} {run['status']}: {md_escape(stats.get('error', 'no details recorded'))}")
        return

    students = stats.get("students_by_match", {})
    research = stats.get("research_by_match", {})
    issues = stats.get("issues_by_severity", {})
    reviews = stats.get("review_queue", {})
    student_total = sum(students.values()) or 1
    linked = students.get("auto", 0) + students.get("steward", 0)
    metric_row(
        ("Student records verified", f"{linked / student_total * 100:.1f}%",
         f"{linked:,} of {student_total:,}", "positive"),
        ("Awaiting match review", f"{sum(reviews.values()):,}",
         f"{reviews.get('student', 0)} students · {reviews.get('staff', 0)} research", "neutral"),
        ("Source rows rejected", f"{issues.get('High', 0):,}", "Never loaded into the warehouse", "negative"
         if issues.get("High") else "positive"),
        ("Last load", f"#{run['run_id']}", str(run["finished_at"])[:16], "neutral"),
    )

    by_rule = try_query(engine, """
        SELECT rule, severity, COUNT(*) AS issues FROM dq_issue
        WHERE run_id = :run GROUP BY rule, severity ORDER BY issues
    """, {"run": int(run["run_id"])})
    left, right = st.columns([3, 2], gap="medium")
    with left:
        if by_rule is not None and not by_rule.empty:
            fig = px.bar(by_rule, x="issues", y="rule", color="severity", orientation="h",
                         category_orders={"severity": ["High", "Medium", "Low"]},
                         color_discrete_map={"High": CHART_COLORS[4], "Medium": CHART_COLORS[3],
                                             "Low": CHART_COLORS[0]},
                         labels={"issues": "Issues", "rule": "", "severity": "Severity"})
            chart_card("Issues found in the last load", fig,
                       "High = row rejected · Medium = loaded, needs attention · Low = for information",
                       height=360)
    with right:
        links = pd.DataFrame(
            [(MATCH_LABELS.get(k, k), v, "Students") for k, v in students.items()]
            + [(MATCH_LABELS.get(k, k), v, "Research outputs") for k, v in research.items()],
            columns=["outcome", "records", "dataset"],
        )
        fig = px.bar(links, x="dataset", y="records", color="outcome",
                     labels={"dataset": "", "records": "Records", "outcome": ""})
        chart_card("How records were linked", fig,
                   "Across the systems that share no ID", height=360)

    section_header("Issues in the last load", "Each row is one source record and the rule it broke.")
    issue_rows = try_query(engine, """
        SELECT severity, dataset, rule, record_ref, detail FROM dq_issue
        WHERE run_id = :run
        ORDER BY CASE severity WHEN 'High' THEN 0 WHEN 'Medium' THEN 1 ELSE 2 END, dataset, issue_id
    """, {"run": int(run["run_id"])})
    issue_rows = filter_by_search(issue_rows, st.session_state.search_query)
    data_table(issue_rows, key="dq_issues", height=420)
    if issue_rows is not None:
        export_buttons(issue_rows, f"Data quality issues - load {run['run_id']}",
                       f"search '{st.session_state.search_query}'" if st.session_state.search_query else "None",
                       key="dq_export")

    trend = try_query(engine, """
        SELECT r.run_id, i.severity, COUNT(*) AS issues
        FROM dq_issue i JOIN etl_run r ON r.run_id = i.run_id
        GROUP BY r.run_id, i.severity ORDER BY r.run_id
    """)
    if trend is not None and trend["run_id"].nunique() > 1:
        fig = px.line(trend, x="run_id", y="issues", color="severity", markers=True,
                      category_orders={"severity": ["High", "Medium", "Low"]},
                      color_discrete_map={"High": CHART_COLORS[4], "Medium": CHART_COLORS[3],
                                          "Low": CHART_COLORS[0]},
                      labels={"run_id": "Load", "issues": "Issues", "severity": ""})
        fig.update_xaxes(type="category")
        chart_card("Issues per load", fig, "Is the source data getting cleaner?", height=280)

    section_header("Load history", "Every warehouse load, with what it loaded and found.")
    history = try_query(engine, """
        SELECT r.run_id, r.status, r.started_at, r.finished_at,
               COUNT(i.issue_id) FILTER (WHERE i.severity = 'High') AS rejected_rows,
               COUNT(i.issue_id) FILTER (WHERE i.severity <> 'High') AS other_issues
        FROM etl_run r LEFT JOIN dq_issue i ON i.run_id = r.run_id
        GROUP BY r.run_id ORDER BY r.run_id DESC LIMIT 50
    """)
    data_table(history, key="dq_history")


def render_match_review():
    """The data steward's queue. Records the loader would not link on its own
    (namesakes, contested records, weak name matches) are listed here; a
    decision is stored in mdm_match_decision and applied on the next load.
    The warehouse itself is never edited from the dashboard."""
    run = latest_run()
    queue = try_query(engine, """
        SELECT review_id, entity, source_table, source_key, source_name, source_context, candidates, reason
        FROM mdm_match_review ORDER BY entity DESC, source_key
    """)
    decisions = try_query(engine, """
        SELECT entity, source_key, target_key, decided_by, decided_at, note
        FROM mdm_match_decision ORDER BY decided_at DESC
    """)
    if queue is None or decisions is None:
        return

    last_load_start = run["started_at"] if run is not None else None
    pending = decisions if last_load_start is None else decisions[decisions["decided_at"] > last_load_start]
    pending_keys = set(zip(pending["entity"], pending["source_key"]))
    open_items = queue[[(e, k) not in pending_keys for e, k in zip(queue["entity"], queue["source_key"])]]

    metric_row(
        ("Open items", f"{len(open_items):,}",
         f"{(open_items['entity'] == 'student').sum()} students · {(open_items['entity'] == 'staff').sum()} research",
         "neutral"),
        ("Decided, applies on next load", f"{len(pending):,}"),
        ("Decisions applied so far", f"{len(decisions) - len(pending):,}"),
    )

    if open_items.empty:
        st.success("Nothing is waiting for review.")
    else:
        kind = st.selectbox("Show", ["All", "Students", "Research outputs"], key="review_kind",
                            width=260, filter_mode=None)
        shown = open_items if kind == "All" else open_items[
            open_items["entity"] == ("student" if kind == "Students" else "staff")]
        shown = filter_by_search(shown, st.session_state.search_query)
        overview = pd.DataFrame({
            "Record": shown["source_name"],
            "Type": shown["entity"].map({"student": "Student", "staff": "Research output"}),
            "Source": shown["source_context"],
            "Why it needs a person": shown["reason"],
            "Candidates": shown["candidates"].map(len),
        })
        with card("Waiting for a decision", "Select a row to compare it with its candidates."):
            event = st.dataframe(overview, hide_index=True, width="stretch", height=320,
                                 on_select="rerun", selection_mode="single-row", key="review_table")
        rows = event.selection.rows
        if rows:
            resolve_item(shown.iloc[rows[0]])

    section_header("Decisions", "Every ruling made here, newest first.")
    if decisions.empty:
        st.caption("No decisions yet.")
    else:
        log_table = decisions.assign(
            status=[("Applies on next load" if last_load_start is None or d > last_load_start
                     else "Applied") for d in decisions["decided_at"]],
            target_key=decisions["target_key"].fillna("Not the same person"),
        ).rename(columns={"source_key": "record", "target_key": "linked_to"})
        data_table(log_table, key="decisions", height=300)


def resolve_item(item):
    """Side-by-side comparison of one queued record and its candidates, with
    the decision form."""
    candidates = item["candidates"]
    target_label = "admission record" if item["entity"] == "student" else "staff record"
    with card(f"Resolve: {item['source_name']}", item["reason"]):
        st.markdown(f"**This record** · {md_escape(item['source_context'])}")
        st.dataframe(
            pd.DataFrame({
                "Candidate": [c["name"] for c in candidates],
                "Details": [c["context"] for c in candidates],
                "Name similarity": [c["score"] for c in candidates],
            }),
            hide_index=True, width="stretch",
            column_config={"Name similarity": st.column_config.ProgressColumn(
                "Name similarity", min_value=0, max_value=1, format="%.2f")},
        )
        labels = {c["key"]: md_escape(f"{c['name']} — {c['context']}") for c in candidates}
        labels[NOT_SAME_PERSON] = "None of them (not the same person)"
        with st.form(f"decide_{item['review_id']}", border=False):
            choice = st.radio(f"Which {target_label} is this the same person as?",
                              list(labels), format_func=labels.get, index=None)
            note = st.text_input("Note (optional)", max_chars=300, autocomplete="off",
                                 placeholder="e.g. confirmed against the student's file")
            submitted = st.form_submit_button("Save decision", type="primary")
        if submitted:
            save_decision(item, choice, note, list(labels))


NOT_SAME_PERSON = "__none__"


def save_decision(item, choice, note: str, allowed: list):
    # The target must be one of the candidates the loader offered (or none);
    # nothing typed by a user ever becomes a link target.
    if choice not in allowed:
        st.error("Pick one of the listed candidates, or 'None of them'.")
        return
    target = None if choice == NOT_SAME_PERSON else choice
    try:
        with engine.begin() as conn:
            conn.execute(text("""
                INSERT INTO mdm_match_decision (entity, source_key, target_key, decided_by, note)
                VALUES (:entity, :source_key, :target_key, :decided_by, :note)
                ON CONFLICT (entity, source_key) DO UPDATE
                SET target_key = EXCLUDED.target_key, decided_by = EXCLUDED.decided_by,
                    decided_at = NOW(), note = EXCLUDED.note
            """), {"entity": item["entity"], "source_key": item["source_key"], "target_key": target,
                   "decided_by": user_email, "note": note.strip() or None})
    except DBAPIError:
        log.exception("Saving match decision failed")
        st.error("The decision could not be saved. Please try again.")
        return
    log_event(engine, "MATCH_DECISION", user_email,
              f"{full_name} linked {item['entity']} {item['source_key']} to "
              f"{target or 'nobody (not the same person)'}.")
    cached_read.clear()   # the queue and counts on screen must reflect the decision now
    st.toast("Decision saved. It will be applied on the next warehouse load.")
    st.rerun()


def csv_safe(df: pd.DataFrame) -> pd.DataFrame:
    """Neutralise spreadsheet formulas in exported text (CSV injection): a cell
    starting with = + - @ would otherwise run as a formula in Excel. Also
    drops timezones, which Excel can't store."""
    out = df.copy()
    for col in out.select_dtypes(include="object"):
        out[col] = out[col].map(lambda v: f"'{v}" if isinstance(v, str) and v and v[0] in "=+-@\t\r" else v)
    for col in out.select_dtypes(include="datetimetz"):
        out[col] = out[col].dt.tz_localize(None)
    return out


PDF_ROW_LIMIT = 1000   # a PDF is for reading; full data goes to CSV/Excel


def pdf_text(value) -> str:
    """fpdf's built-in fonts are Latin-1 only."""
    if isinstance(value, float):
        value = f"{value:,.1f}" if abs(value) < 1e4 else f"{value:,.0f}"
    elif isinstance(value, int) and not isinstance(value, bool):
        value = f"{value:,}"
    elif value is None or (not isinstance(value, str) and pd.isna(value)):
        value = ""
    return str(value).replace("₦", "NGN ").encode("latin-1", "replace").decode("latin-1")


class ReportPDF(FPDF):
    def footer(self):
        self.set_y(-10)
        self.set_font("Helvetica", size=7)
        self.set_text_color(120)
        self.cell(0, 5, f"University DGBI System  -  page {self.page_no()}/{{nb}}", align="C")


def to_pdf(df: pd.DataFrame, title: str, meta: list[tuple[str, str]]) -> bytes:
    pdf = ReportPDF(orientation="L" if len(df.columns) > 5 else "P", format="A4")
    pdf.set_margins(10, 10)
    pdf.set_auto_page_break(True, 14)
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 15)
    pdf.cell(0, 9, pdf_text(title), new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", size=8.5)
    pdf.set_text_color(90)
    for label, value in meta:
        pdf.cell(0, 4.6, pdf_text(f"{label}: {value}"), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)
    pdf.set_text_color(0)
    pdf.set_font("Helvetica", size=7.5)
    shown = df.head(PDF_ROW_LIMIT)
    numeric = [pd.api.types.is_numeric_dtype(shown[c]) for c in shown.columns]
    with pdf.table(text_align=tuple("RIGHT" if n else "LEFT" for n in numeric),
                   line_height=4.4, padding=1.2, repeat_headings=1) as table:
        table.row([pdf_text(column_label(c).replace("₦", "NGN")) for c in shown.columns])
        for record in shown.itertuples(index=False):
            table.row([pdf_text(v) for v in record])
    if len(df) > PDF_ROW_LIMIT:
        pdf.ln(2)
        pdf.set_font("Helvetica", "I", 8)
        pdf.cell(0, 5, f"First {PDF_ROW_LIMIT:,} of {len(df):,} rows. Export Excel or CSV for all rows.")
    return bytes(pdf.output())


def to_excel(df: pd.DataFrame, meta: list[tuple[str, str]]) -> bytes:
    buffer = io.BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        safe = csv_safe(df).rename(columns=column_label)
        safe.to_excel(writer, sheet_name="Report", index=False, freeze_panes=(1, 0))
        pd.DataFrame(meta).to_excel(writer, sheet_name="About", index=False, header=False)
        sheet = writer.sheets["Report"]
        for i, col in enumerate(safe.columns, start=1):
            longest = max([len(str(col))] + [len(str(v)) for v in safe[col].head(500)])
            sheet.column_dimensions[sheet.cell(1, i).column_letter].width = min(60, longest + 3)
        writer.sheets["About"].column_dimensions["A"].width = 16
        writer.sheets["About"].column_dimensions["B"].width = 70
    return buffer.getvalue()


def export_buttons(df: pd.DataFrame, title: str, filters: str = "None", key: str = "export"):
    """CSV / Excel / PDF downloads of exactly the rows on screen. Each file is
    built only when its button is clicked, carries who generated it and when,
    and is recorded in the audit log."""
    meta = [
        ("Report", title),
        ("Generated", time.strftime("%Y-%m-%d %H:%M")),
        ("Generated by", f"{full_name} <{user_email}>"),
        ("Role", ROLE_SHORT.get(role_label, role_label)),
        ("Filters", filters),
        ("Rows", f"{len(df):,}"),
    ]
    stem = re.sub(r"\W+", "_", title.lower()).strip("_") + time.strftime("_%Y%m%d")

    def build(fmt: str, make):
        def run():
            log_event(engine, "EXPORT", user_email,
                      f"{full_name} exported '{title}' as {fmt} (filters: {filters}).", len(df))
            return make()
        return run

    formats = [
        ("CSV", "csv", "text/csv", lambda: csv_safe(df).to_csv(index=False).encode("utf-8-sig")),
        ("Excel", "xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
         lambda: to_excel(df, meta)),
        ("PDF", "pdf", "application/pdf", lambda: to_pdf(df, title, meta)),
    ]
    with st.container(horizontal=True, gap="small"):
        for label, ext, mime, make in formats:
            st.download_button(label, build(label, make), file_name=f"{stem}.{ext}", mime=mime,
                               icon=":material/download:", key=f"{key}_{ext}", on_click="ignore",
                               disabled=df.empty)


def render_reports():
    """Role-specific live reports. Each report uses a query already backed by
    the warehouse and can be exported as CSV, so Reports is not a placeholder.
    """
    report_sets = {
        "registry_role": {
            "Enrolment by session": (
                "Student population grouped by academic session and faculty.",
                """SELECT f.session, d.faculty, COUNT(*) AS students
                   FROM fact_enrolment f
                   JOIN dim_department d ON d.department_key = f.department_key
                   GROUP BY f.session, d.faculty ORDER BY f.session, d.faculty""",
            ),
            "Admissions by intake year": (
                "Admissions volume grouped by intake year and department.",
                """SELECT s.admission_year, d.faculty, d.department_name, COUNT(*) AS admitted
                   FROM dim_student_master s
                   JOIN dim_department d ON d.department_key = s.department_key
                   WHERE s.admission_year IS NOT NULL
                   GROUP BY s.admission_year, d.faculty, d.department_name
                   ORDER BY s.admission_year DESC, d.department_name""",
            ),
            "Student demographics": (
                "Gender distribution across the student master records.",
                """SELECT gender, COUNT(*) AS students
                   FROM dim_student_master GROUP BY gender ORDER BY students DESC""",
            ),
            "Unverified enrolments": (
                "Students whose exam record could not yet be linked to an admission record. "
                "They are resolved in Match Review by University Management.",
                """SELECT s.matric_no, s.full_name, d.faculty, d.department_name, f.session, f.status
                   FROM fact_enrolment f
                   JOIN dim_student_master s ON s.student_key = f.student_key
                   JOIN dim_department d ON d.department_key = f.department_key
                   WHERE f.status <> 'Active'
                   ORDER BY f.session, s.matric_no""",
            ),
        },
        "bursary_role": {
            "Fee collection by session": (
                "Total payments received, grouped by academic session.",
                """SELECT session, SUM(amount_paid) AS total_collected, COUNT(*) AS payments
                   FROM fact_finance GROUP BY session ORDER BY session""",
            ),
            "Payment activity by fee type": (
                "Payment count and collected amount grouped by fee type.",
                """SELECT fee_type, COUNT(*) AS payments, SUM(amount_paid) AS total_collected,
                          AVG(amount_paid) AS average_payment
                   FROM fact_finance GROUP BY fee_type ORDER BY total_collected DESC""",
            ),
            "Fee type by session": (
                "Collected amounts grouped by fee type and academic session.",
                """SELECT session, fee_type, SUM(amount_paid) AS total_collected, COUNT(*) AS payments
                   FROM fact_finance GROUP BY session, fee_type ORDER BY session, total_collected DESC""",
            ),
            "Collection by department": (
                "Payments grouped by the paying student's faculty and department.",
                """SELECT f.session, d.faculty, d.department_name, COUNT(*) AS payments,
                          SUM(f.amount_paid) AS total_collected
                   FROM fact_finance f
                   JOIN dim_student_master s ON s.student_key = f.student_key
                   JOIN dim_department d ON d.department_key = s.department_key
                   GROUP BY f.session, d.faculty, d.department_name
                   ORDER BY f.session, total_collected DESC""",
            ),
            "Payment register": (
                "Every payment loaded into the warehouse, with the student it belongs to.",
                """SELECT f.session, s.matric_no, s.full_name, f.fee_type, f.amount_paid
                   FROM fact_finance f
                   JOIN dim_student_master s ON s.student_key = f.student_key
                   ORDER BY f.session, s.matric_no""",
            ),
        },
        "hr_role": {
            "Staffing by department": (
                "Staff counts grouped by department and designation.",
                """SELECT d.department_name, d.faculty, s.designation, COUNT(*) AS staff
                   FROM fact_staffing f
                   JOIN dim_staff_master s ON s.staff_key = f.staff_key
                   JOIN dim_department d ON d.department_key = f.department_key
                   GROUP BY d.department_name, d.faculty, s.designation
                   ORDER BY staff DESC""",
            ),
            "Salary summary": (
                "Average and total salary by department.",
                """SELECT d.department_name, COUNT(*) AS staff, AVG(f.salary) AS average_salary,
                          SUM(f.salary) AS total_salary
                   FROM fact_staffing f
                   JOIN dim_department d ON d.department_key = f.department_key
                   GROUP BY d.department_name ORDER BY d.department_name""",
            ),
            "Staff demographics": (
                "Staff gender distribution.",
                """SELECT s.gender, COUNT(*) AS staff
                   FROM fact_staffing f
                   JOIN dim_staff_master s ON s.staff_key = f.staff_key
                   GROUP BY s.gender ORDER BY staff DESC""",
            ),
        },
        "exams_role": {
            "Examination performance": (
                "Average score and pass-rate indicators by session.",
                """SELECT session, COUNT(*) AS results, AVG(score) AS average_score,
                          AVG(CASE WHEN score >= 40 THEN 1.0 ELSE 0.0 END) * 100 AS pass_rate
                   FROM fact_exam_results GROUP BY session ORDER BY session""",
            ),
            "Course performance": (
                "Average score by course and session.",
                """SELECT course_code, session, COUNT(*) AS results, AVG(score) AS average_score,
                          AVG(CASE WHEN score >= 40 THEN 1.0 ELSE 0.0 END) * 100 AS pass_rate
                   FROM fact_exam_results GROUP BY course_code, session
                   ORDER BY session, course_code""",
            ),
            "Score distribution": (
                "Number of results in each 10-point score band, per session.",
                """SELECT session,
                          CASE WHEN score >= 90 THEN '90-100'
                               ELSE (FLOOR(score / 10) * 10)::INT || '-' || (FLOOR(score / 10) * 10 + 9)::INT
                          END AS score_band,
                          COUNT(*) AS results
                   FROM fact_exam_results GROUP BY 1, 2 ORDER BY 1, 2""",
            ),
            "Students at risk": (
                "Students averaging under 45, or failing two or more courses, in a session.",
                """SELECT s.matric_no, s.full_name, d.department_name, r.session,
                          COUNT(*) AS courses, AVG(r.score) AS average_score,
                          COUNT(*) FILTER (WHERE r.score < 40) AS failed_courses
                   FROM fact_exam_results r
                   JOIN dim_student_master s ON s.student_key = r.student_key
                   JOIN dim_department d ON d.department_key = s.department_key
                   GROUP BY s.matric_no, s.full_name, d.department_name, r.session
                   HAVING AVG(r.score) < 45 OR COUNT(*) FILTER (WHERE r.score < 40) >= 2
                   ORDER BY failed_courses DESC, average_score""",
            ),
            "Pass rate by department": (
                "Pass rate (score 40 or above) per department and session.",
                """SELECT r.session, d.faculty, d.department_name, COUNT(*) AS results,
                          AVG(r.score) AS average_score,
                          AVG(CASE WHEN r.score >= 40 THEN 100.0 ELSE 0 END) AS pass_rate
                   FROM fact_exam_results r
                   JOIN dim_student_master s ON s.student_key = r.student_key
                   JOIN dim_department d ON d.department_key = s.department_key
                   GROUP BY r.session, d.faculty, d.department_name
                   ORDER BY r.session, pass_rate""",
            ),
        },
        "research_role": {
            "Research outputs by year": (
                "Research output volume across the available years.",
                """SELECT year, COUNT(*) AS outputs, SUM(funding_amount) AS total_funding,
                          AVG(funding_amount) AS average_funding
                   FROM fact_research_output GROUP BY year ORDER BY year""",
            ),
            "Research funding": (
                "Funding totals and average funding per research output.",
                """SELECT year, SUM(funding_amount) AS total_funding, AVG(funding_amount) AS average_funding,
                          COUNT(*) AS outputs
                   FROM fact_research_output GROUP BY year ORDER BY year""",
            ),
            "Annual research activity": (
                "Year-by-year research activity and funding.",
                """SELECT year, COUNT(*) AS outputs, SUM(funding_amount) AS total_funding
                   FROM fact_research_output GROUP BY year ORDER BY year""",
            ),
            "Research by department": (
                "Outputs and funding per department, attributed through the staff master record.",
                """SELECT d.faculty, d.department_name, COUNT(*) AS outputs,
                          SUM(r.funding_amount) AS total_funding
                   FROM fact_research_output r
                   JOIN dim_staff_master s ON s.staff_key = r.staff_key
                   JOIN dim_department d ON d.department_key = s.department_key
                   GROUP BY d.faculty, d.department_name ORDER BY outputs DESC""",
            ),
            "Research register": (
                "Every attributed output with its author.",
                """SELECT r.year, s.staff_no, s.full_name, s.designation, r.title, r.funding_amount
                   FROM fact_research_output r
                   JOIN dim_staff_master s ON s.staff_key = r.staff_key
                   ORDER BY r.year DESC, s.full_name""",
            ),
        },
        "management_role": {
            "Institutional performance": (
                "Cross-domain headline measures for university management.",
                """SELECT
                       (SELECT COUNT(DISTINCT student_key) FROM fact_enrolment) AS students,
                       (SELECT COALESCE(SUM(amount_paid), 0) FROM fact_finance) AS fees_collected,
                       (SELECT COUNT(*) FROM dim_staff_master) AS staff,
                       (SELECT COUNT(*) FROM fact_research_output) AS research_outputs""",
            ),
            "Financial trend": (
                "Fees collected by academic session.",
                """SELECT session, SUM(amount_paid) AS total_collected, COUNT(*) AS payments
                   FROM fact_finance GROUP BY session ORDER BY session""",
            ),
            "Governance and data quality": (
                "Issues found by the latest warehouse load, by rule.",
                """SELECT i.severity, i.dataset, i.rule, COUNT(*) AS issues
                   FROM dq_issue i
                   WHERE i.run_id = (SELECT MAX(run_id) FROM etl_run WHERE status = 'succeeded')
                   GROUP BY i.severity, i.dataset, i.rule
                   ORDER BY CASE i.severity WHEN 'High' THEN 0 WHEN 'Medium' THEN 1 ELSE 2 END, issues DESC""",
            ),
            "Students at risk": (
                "Students averaging under 45, or failing two or more courses, in a session.",
                """SELECT s.matric_no, s.full_name, d.department_name, r.session,
                          COUNT(*) AS courses, AVG(r.score) AS average_score,
                          COUNT(*) FILTER (WHERE r.score < 40) AS failed_courses
                   FROM fact_exam_results r
                   JOIN dim_student_master s ON s.student_key = r.student_key
                   JOIN dim_department d ON d.department_key = s.department_key
                   GROUP BY s.matric_no, s.full_name, d.department_name, r.session
                   HAVING AVG(r.score) < 45 OR COUNT(*) FILTER (WHERE r.score < 40) >= 2
                   ORDER BY failed_courses DESC, average_score""",
            ),
            "Data inconsistencies": (
                "Every disagreement between systems found by the latest load, and how it was resolved.",
                """SELECT i.dataset, i.rule, i.severity, i.record_ref, i.detail
                   FROM dq_issue i
                   WHERE i.run_id = (SELECT MAX(run_id) FROM etl_run WHERE status = 'succeeded')
                   ORDER BY CASE i.severity WHEN 'High' THEN 0 WHEN 'Medium' THEN 1 ELSE 2 END,
                            i.rule, i.issue_id""",
            ),
            "Student record verification": (
                "How every student master record was linked across Admissions and Exams.",
                """SELECT d.faculty, d.department_name, s.match_method, COUNT(*) AS students
                   FROM dim_student_master s
                   JOIN dim_department d ON d.department_key = s.department_key
                   GROUP BY d.faculty, d.department_name, s.match_method
                   ORDER BY d.faculty, d.department_name, s.match_method""",
            ),
        },
    }

    reports = report_sets.get(db_user, {})
    if not reports:
        st.info("No reports are configured for this role.")
        return

    selected = st.selectbox("Report", list(reports.keys()), key=f"report_select_{db_user}", width=360, filter_mode=None)
    description, sql = reports[selected]
    st.caption(description)
    df = try_query(engine, sql)
    if df is None:
        return

    if df.empty:
        st.info("The selected report has no records in the current warehouse.")
        return

    # Filters for whichever of these columns the report has; the export is
    # exactly what's on screen, and the file records the filters applied.
    applied = []
    filterable = [c for c in ("session", "faculty", "department_name", "severity", "year") if c in df.columns]
    if filterable:
        with st.container(horizontal=True, gap="medium"):
            for col in filterable:
                options = sorted(df[col].dropna().unique().tolist())
                chosen = st.multiselect(column_label(col), options, key=f"rf_{selected}_{col}",
                                        placeholder="All", filter_mode=None, width=280)
                if chosen:
                    df = df[df[col].isin(chosen)]
                    applied.append(f"{column_label(col)}: {', '.join(map(str, chosen))}")
    if st.session_state.search_query:
        df = filter_by_search(df, st.session_state.search_query)
        applied.append(f"search '{st.session_state.search_query}'")

    with card(selected, f"{len(df):,} row" + ("" if len(df) == 1 else "s")):
        data_table(df, key="report", height=min(560, 38 + 35 * max(len(df), 1)))
        export_buttons(df, selected, "; ".join(applied) or "None", key="report_export")


def change_password(current_pw: str, new_pw: str, confirm_pw: str):
    if new_pw != confirm_pw:
        st.error("The new passwords don't match.")
        return
    if len(new_pw) < 10 or not re.search(r"[A-Za-z]", new_pw) or not re.search(r"\d", new_pw):
        st.error("Use at least 10 characters, with a letter and a digit.")
        return
    if new_pw == current_pw:
        st.error("Choose a password different from the current one.")
        return
    try:
        with get_auth_engine().begin() as conn:
            epoch = conn.execute(text("SELECT dgbi_change_password(:id, :epoch, :old, :new)"), {
                "id": st.session_state.user_id, "epoch": st.session_state.session_epoch,
                "old": current_pw, "new": new_pw}).scalar()
    except Exception:
        log.exception("Password change failed")
        st.error("The password could not be changed right now. Please try again.")
        return
    if epoch is None:
        # Guessing the current password from a hijacked session ends it.
        st.session_state._pw_failures = st.session_state.get("_pw_failures", 0) + 1
        log_event(engine, "PASSWORD_CHANGE_FAILED", user_email, f"{full_name} entered a wrong current password.")
        if st.session_state._pw_failures >= 5:
            end_sessions(st.session_state.user_id, st.session_state.session_epoch)
            sign_out("Signed out after repeated wrong passwords.")
        st.error("Your current password is incorrect.")
        return
    # This session continues under the new epoch; every other one is now void.
    st.session_state.session_epoch = epoch
    current_account.clear()
    log_event(engine, "PASSWORD_CHANGE", user_email, f"{full_name} changed their password.")
    st.session_state._password_changed = True
    st.rerun()


def render_settings():
    # Appearance lives in the top navbar's theme toggle, so it has no tab here.
    tab_dashboard, tab_notifications, tab_account, tab_access = st.tabs(
        ["Dashboard", "Notifications", "Account", "Access"]
    )

    # Each control writes straight into prefs(), which the rest of the app
    # reads (KPI deltas, the notification bell, the page opened after sign-in).
    p = prefs()
    with tab_dashboard:
        st.subheader("Dashboard preferences")
        pages = list(LANDING_PAGES)
        current = next(k for k, v in LANDING_PAGES.items() if v == p["landing"])
        p["landing"] = LANDING_PAGES[st.selectbox(
            "Default landing page", pages, index=pages.index(current), width=320, filter_mode=None)]
        p["show_deltas"] = st.checkbox("Show comparison indicators on KPI cards", value=p["show_deltas"])

    with tab_notifications:
        st.subheader("Notifications")
        p["notify_quality"] = st.checkbox("Data quality alerts (rejected rows, records awaiting match review)",
                                          value=p["notify_quality"])
        p["notify_etl"] = st.checkbox("Warehouse load status", value=p["notify_etl"])
        st.caption("Notification preferences control what the interface surfaces; they do not change database permissions.")

    with tab_account:
        st.subheader("Account information")
        c1, c2 = st.columns(2)
        with c1:
            st.text_input("Full name", value=full_name, disabled=True)
            st.text_input("Employment email", value=user_email, disabled=True)
        with c2:
            st.text_input("Role", value=ROLE_SHORT.get(role_label, role_label), disabled=True)
            st.text_input("Department", value=department or "Not specified", disabled=True)
        st.subheader("Change password")
        with st.form("change_password", border=False, clear_on_submit=True):
            # "new-password" on all three: the browser won't fill the saved
            # sign-in here, or put the account's email into other fields.
            current_pw = st.text_input("Current password", type="password", max_chars=128,
                                       autocomplete="new-password")
            new_pw = st.text_input("New password", type="password", max_chars=128, autocomplete="new-password",
                                   help="At least 10 characters, with a letter and a digit.")
            confirm_pw = st.text_input("Confirm new password", type="password", max_chars=128,
                                       autocomplete="new-password")
            change = st.form_submit_button("Change password", type="primary")
        if change:
            change_password(current_pw, new_pw, confirm_pw)
        if st.session_state.pop("_password_changed", False):
            st.success("Password changed. Your other sessions were signed out.")

    with tab_access:
        st.subheader("Access and governance")
        html_md(
            f"""
            <div class="panel">
                <div class="section-title">Current database role</div>
                <div style="font-size:14px;font-weight:700;margin-top:6px;">{db_user}</div>
                <div class="muted" style="font-size:12px;margin-top:5px;">
                    Navigation reflects the role's expected access, while PostgreSQL permissions remain the final enforcement boundary.
                </div>
            </div>
            """)
        if db_user == "management_role":
            st.caption("Management users can review the full access matrix from Governance → Access Control.")

# ---------------------------------------------------------------------------
# Student profile -- one student across every system (management)
# ---------------------------------------------------------------------------

def like_pattern(text_: str) -> str:
    """A user's text as a literal ILIKE substring (no wildcards of their own)."""
    return "%" + re.sub(r"([%_\\])", r"\\\1", text_) + "%"


def render_student_profile():
    query = st.text_input("Find a student", placeholder="Matric number or name, e.g. 2021/0034 or Treasure Okafor",
                          key="profile_query", max_chars=100, autocomplete="off", icon=":material/person_search:", width=520).strip()
    if len(query) < 3:
        st.caption("Type at least three characters of a matric number or name.")
        return
    matches = try_query(engine, """
        SELECT s.matric_no, s.full_name, d.department_name, s.admission_year
        FROM dim_student_master s JOIN dim_department d ON d.department_key = s.department_key
        WHERE s.matric_no = :q OR s.full_name ILIKE :like OR s.matric_no LIKE :like
        ORDER BY s.full_name, s.matric_no LIMIT 50
    """, {"q": query, "like": like_pattern(query)})
    if matches is None:
        return
    if matches.empty:
        st.info("No student matches that search.")
        return
    if len(matches) == 1:
        matric = matches["matric_no"].iloc[0]
    else:
        with card("Matching students", f"{len(matches)} found" + (" (first 50)" if len(matches) == 50 else "")
                  + ". Select one."):
            event = st.dataframe(matches.rename(columns=column_label), hide_index=True, width="stretch",
                                 height=min(320, 38 + 35 * len(matches)),
                                 on_select="rerun", selection_mode="single-row", key="profile_pick")
        if not event.selection.rows:
            return
        matric = matches["matric_no"].iloc[event.selection.rows[0]]
    student_profile(matric)


def student_profile(matric: str):
    master = try_query(engine, """
        SELECT s.*, d.department_name, d.faculty, f.status AS enrolment_status
        FROM dim_student_master s
        JOIN dim_department d ON d.department_key = s.department_key
        LEFT JOIN fact_enrolment f ON f.student_key = s.student_key
        WHERE s.matric_no = :m
    """, {"m": matric})
    if master is None or master.empty:
        return
    m = master.iloc[0]
    # Viewing one person's full record is logged (once per student per session).
    viewed = st.session_state.setdefault("_profiles_logged", set())
    if matric not in viewed:
        log_event(engine, "VIEW_RECORD", user_email, f"{full_name} opened the student profile of {matric}.")
        viewed.add(matric)

    results = try_query(engine, """
        SELECT session, semester, course_code, score,
               CASE WHEN score >= 40 THEN 'Pass' ELSE 'Fail' END AS outcome
        FROM fact_exam_results WHERE student_key = :k ORDER BY session, semester, course_code
    """, {"k": int(m["student_key"])})
    payments = try_query(engine, """
        SELECT session, fee_type, amount_paid, source_payment_id
        FROM fact_finance WHERE student_key = :k ORDER BY session
    """, {"k": int(m["student_key"])})
    systems = try_query(engine, """
        SELECT 'Registry' AS system, 'Admission #' || a.admission_id AS record, a.applicant_name AS name,
               a.date_of_birth::TEXT AS date_of_birth, a.department, a.email AS other
        FROM src_admissions a WHERE a.admission_id = :aid
        UNION ALL
        SELECT 'Exams', 'Matric ' || e.matric_no, e.student_name, e.date_of_birth::TEXT,
               '—', COUNT(*) || ' result row(s)'
        FROM src_examinations e WHERE e.matric_no = :m
        GROUP BY e.matric_no, e.student_name, e.date_of_birth
        UNION ALL
        SELECT 'Bursary', f.reg_number, f.student_name, '—', '—', COUNT(*) || ' payment(s)'
        FROM src_finance f WHERE f.reg_number = :reg
        GROUP BY f.reg_number, f.student_name
    """, {"aid": int(m["source_admission_id"]) if pd.notna(m["source_admission_id"]) else -1,
          "m": matric, "reg": m["source_reg_number"] or ""})
    issues = try_query(engine, """
        SELECT i.severity, i.rule, i.detail
        FROM dq_issue i
        WHERE i.run_id = (SELECT MAX(run_id) FROM etl_run WHERE status = 'succeeded')
          AND (i.record_ref = 'student ' || :m
               OR i.record_ref = 'src_admissions #' || :aid
               OR i.record_ref IN (SELECT 'src_examinations #' || exam_record_id FROM src_examinations
                                   WHERE matric_no = :m)
               OR i.record_ref IN (SELECT 'src_finance #' || payment_id FROM src_finance
                                   WHERE reg_number = :reg))
        ORDER BY CASE i.severity WHEN 'High' THEN 0 WHEN 'Medium' THEN 1 ELSE 2 END
    """, {"m": matric, "aid": str(int(m["source_admission_id"])) if pd.notna(m["source_admission_id"]) else "",
          "reg": m["source_reg_number"] or ""})

    average = results["score"].mean() if results is not None and not results.empty else None
    metric_row(
        (m["full_name"], matric, f"{m['department_name']} · {m['admission_year']} intake"),
        ("Record check", MATCH_LABELS.get(m["match_method"], m["match_method"]),
         f"Name match {m['match_score']:.2f}" if pd.notna(m["match_score"]) else None,
         "positive" if m["match_method"] in ("auto", "steward") else "negative"),
        ("Average score", f"{average:.1f}" if average is not None else "—",
         f"{(results['outcome'] == 'Fail').sum()} failed course(s)" if average is not None else None,
         "positive" if average is not None and average >= 45 else "negative"),
        ("Fees paid", naira(payments["amount_paid"].sum() if payments is not None else 0),
         f"{len(payments) if payments is not None else 0} payment(s)"),
    )

    left, right = st.columns([2, 3], gap="medium")
    with left:
        with card("Master record", "The trusted record every dashboard uses."):
            facts = [
                ("Matric no.", matric), ("Full name", m["full_name"]), ("Gender", m["gender"] or "—"),
                ("Date of birth", str(m["date_of_birth"] or "—")), ("Faculty", m["faculty"]),
                ("Department", m["department_name"]), ("Enrolment", m["enrolment_status"] or "—"),
                ("Admission record", f"#{int(m['source_admission_id'])}" if pd.notna(m["source_admission_id"]) else "—"),
                ("Bursary reg. no.", m["source_reg_number"] or "—"),
            ]
            st.dataframe(pd.DataFrame(facts, columns=["Field", "Value"]), hide_index=True, width="stretch")
    with right:
        with card("How each system knows this student",
                  "Differences here were resolved by the load: Registry's name and date of birth win."):
            data_table(systems, key="profile_systems")
        with card("Data issues", "Found by the latest load for this student's records."):
            if issues is None or issues.empty:
                st.caption("No issues.")
            else:
                data_table(issues, key="profile_issues")

    c1, c2 = st.columns(2, gap="medium")
    with c1:
        with card("Results", f"{len(results) if results is not None else 0} result(s)"):
            data_table(results, key="profile_results", height=300)
    with c2:
        with card("Payments"):
            data_table(payments, key="profile_payments", height=300)


# ---------------------------------------------------------------------------
# User management (management)
# ---------------------------------------------------------------------------

def temporary_password() -> str:
    """Random, meets dgbi_password_ok (10+ chars, a letter and a digit)."""
    while True:
        candidate = secrets.token_urlsafe(12)
        if re.search(r"[A-Za-z]", candidate) and re.search(r"\d", candidate):
            return candidate


def run_account_change(sql: str, params: dict, audit_action: str, audit_note: str) -> bool:
    """Run one of the dgbi_* account functions as management_role; audit it."""
    try:
        with engine.begin() as conn:
            conn.execute(text(sql), params)
    except DBAPIError as exc:
        code = getattr(exc.orig, "pgcode", None)
        message = {
            "23505": "An account with that email already exists.",
            "23514": "That role isn't valid.",
            "22023": "Use a valid email, and a password of 10+ characters with a letter and a digit.",
            "42501": "This role cannot administer accounts.",
        }.get(code)
        if not message:
            log.exception("Account change failed")
            message = "The change could not be saved. Please try again."
        st.error(message)
        return False
    log_event(engine, audit_action, user_email, f"{full_name} {audit_note}")
    cached_read.clear()
    current_account.clear()   # a changed role or deactivation applies at the user's next click
    return True


def render_users():
    users = try_query(engine, "SELECT * FROM dgbi_list_users()")
    if users is None:
        return
    week_ago = pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=7)
    metric_row(
        ("Accounts", f"{len(users):,}"),
        ("Active", f"{users['is_active'].sum():,}"),
        ("Signed in this week", f"{(users['last_login_at'] > week_ago).sum():,}"),
        ("Failed sign-ins (24h)", f"{users['failed_logins_24h'].sum():,}", None,
         "negative" if users["failed_logins_24h"].sum() else "positive"),
    )

    note = st.session_state.pop("_account_note", None)
    if note:
        st.success(md_escape(note[0]))
        if note[1]:
            st.code(note[1], language=None)
            st.caption("Shown once. Give it to the person securely; they should change it under Settings → Account.")

    shown = filter_by_search(users, st.session_state.search_query)
    view = shown.assign(
        status=shown["is_active"].map({True: "Active", False: "Disabled"}),
        last_login_at=shown["last_login_at"].dt.tz_convert(None).dt.strftime("%Y-%m-%d %H:%M").fillna("Never"),
    )[
        ["full_name", "employment_email", "role_key", "status", "last_login_at", "failed_logins_24h"]]
    with card("Accounts", "Select an account to change its role, disable it or reset its password."):
        event = st.dataframe(view.rename(columns={"role_key": "Role", "employment_email": "Email",
                                                  "full_name": "Name", "status": "Status",
                                                  "last_login_at": "Last sign-in",
                                                  "failed_logins_24h": "Failed (24h)"}),
                             hide_index=True, width="stretch", height=380,
                             on_select="rerun", selection_mode="single-row", key="users_table")

    if event.selection.rows:
        u = shown.iloc[event.selection.rows[0]]
        uid, who = int(u["user_id"]), f"{u['full_name']} <{u['employment_email']}>"
        is_self = uid == st.session_state.user_id
        with card(f"Manage: {u['full_name']}", u["employment_email"]):
            if is_self:
                st.caption("You can't change your own role or disable your own account. "
                           "Change your password under Settings → Account.")
            c1, c2, c3 = st.columns(3, gap="medium", vertical_alignment="bottom")
            with c1:
                roles = list(ROLES)
                new_role = st.selectbox("Role", roles, index=roles.index(u["role_key"]), key=f"role_{uid}",
                                        filter_mode=None, disabled=is_self)
                if st.button("Save role", key=f"save_role_{uid}", disabled=is_self or new_role == u["role_key"]):
                    if run_account_change("SELECT dgbi_set_user_role(:id, :role)", {"id": uid, "role": new_role},
                                          "USER_ROLE", f"changed the role of {who} from {u['role_key']} to {new_role}."):
                        st.session_state._account_note = (f"{u['full_name']} is now {new_role}. "
                                                          "Their open sessions were signed out.", None)
                        st.rerun()
            with c2:
                label = "Disable account" if u["is_active"] else "Enable account"
                if st.button(label, key=f"active_{uid}", disabled=is_self, width="stretch"):
                    active = not u["is_active"]
                    if run_account_change("SELECT dgbi_set_user_active(:id, :a)", {"id": uid, "a": active},
                                          "USER_ENABLE" if active else "USER_DISABLE",
                                          f"{'enabled' if active else 'disabled'} the account of {who}."):
                        st.session_state._account_note = (f"{u['full_name']}'s account is now "
                                                          f"{'enabled' if active else 'disabled'}.", None)
                        st.rerun()
            with c3:
                if st.button("Reset password", key=f"reset_{uid}", disabled=is_self, width="stretch"):
                    password = temporary_password()
                    if run_account_change("SELECT dgbi_reset_password(:id, :pw)", {"id": uid, "pw": password},
                                          "PASSWORD_RESET", f"reset the password of {who}."):
                        st.session_state._account_note = (f"Temporary password for {u['full_name']}:", password)
                        st.rerun()

    with st.expander("Add an account", icon=":material/person_add:"):
        with st.form("new_user", border=False):
            c1, c2 = st.columns(2)
            new_email = c1.text_input("Employment email", max_chars=254, autocomplete="off")
            new_name = c2.text_input("Full name", max_chars=150, autocomplete="off")
            new_role = c1.selectbox("Role", list(ROLES), filter_mode=None)
            new_office = c2.text_input("Office / department", max_chars=150, autocomplete="off")
            create = st.form_submit_button("Create account", type="primary")
        if create:
            if not new_email.strip() or not new_name.strip():
                st.error("Email and full name are required.")
            else:
                password = temporary_password()
                if run_account_change(
                        "SELECT dgbi_create_user(:e, :n, :r, :d, :pw)",
                        {"e": new_email, "n": new_name, "r": new_role, "d": new_office, "pw": password},
                        "USER_CREATE", f"created the {new_role} account {new_name.strip()} <{new_email.strip().lower()}>."):
                    st.session_state._account_note = (f"Account created. Temporary password for {new_name.strip()}:",
                                                      password)
                    st.rerun()

    failed = try_query(engine, "SELECT * FROM dgbi_failed_logins(24)")
    section_header("Failed sign-ins, last 24 hours",
                   "Five failures within 15 minutes lock an email. Unknown emails can mean someone is guessing.")
    data_table(failed, key="failed_logins")


# ---------------------------------------------------------------------------
# Router
# ---------------------------------------------------------------------------

PAGE_RENDERERS = {
    "dashboard": {
        "registry_role": render_dashboard_registry,
        "bursary_role": render_financials,
        "hr_role": render_staffing,
        "exams_role": render_exams,
        "research_role": render_research,
        "management_role": render_dashboard_management,
    },
    "students": render_students,
    "admissions": render_admissions,
    "enrolment": render_dashboard_registry,
    "financials": render_financials,
    "staffing": render_staffing,
    "exams": render_exams,
    "research": render_research,
    "audit": render_audit_log,
    "access": render_access_control,
    "quality": render_data_quality,
    "review": render_match_review,
    "profile": render_student_profile,
    "users": render_users,
    "reports": render_reports,
    "settings": render_settings,
}

renderer = PAGE_RENDERERS.get(current_page)
if isinstance(renderer, dict):
    renderer = renderer.get(db_user)

if renderer:
    renderer()
else:
    st.info("This page has no view configured for the current role yet.")


# ---------------------------------------------------------------------------
# Footer
# ---------------------------------------------------------------------------

html_md(
    """
    <div style="
        margin-top:34px;
        padding-top:16px;
        border-top:1px solid var(--border);
        color:var(--muted);
        font-size:10px;
        line-height:1.6;
    ">
        University DGBI System &nbsp;•&nbsp; Data Governance & Business Intelligence
    </div>
    """)