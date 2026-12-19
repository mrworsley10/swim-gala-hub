import os
import io
import streamlit as st
import streamlit.components.v1 as components
import pdfplumber
import re
import pandas as pd
import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin, urlparse
from datetime import datetime, timedelta, time, timezone, date
import urllib3
import random
from concurrent.futures import ThreadPoolExecutor
from html import escape as html_escape
from zoneinfo import ZoneInfo
from supabase import create_client, Client

# --- DEFINE PAGE NAMES GLOBALLY ---
VIEW_LOGGER = "⏱ Live Race Logger"
VIEW_OVERVIEW = "📊 Coach Overview"
VIEW_SUMMARY = "📈 Team Summary"
VIEW_WALL = "📋 Swimmer Race Info"
VIEW_ROLL = "✅ Roll Call"
VIEW_TM = "🚩 TM Marshalling"
VIEW_TMGRP = "🚩 TM"   # the single sidebar entry for Roll Call, Marshalling and Race Info (the button row switches between them)
VIEW_GALA = "🏆 Gala Summary"
VIEW_MEDALS = "🏅 Medal Table"
VIEW_GUIDE = "📋 Race guide"   # team-manager app only: the whole-meet race guide
VIEW_OFFICIAL = "📥 Official Results"   # fetch/publish official placings, times and DQs (was a box in the left menu)

# --- ROLE-BASED LINKS: ?view=logger|overview|summary|wall|tm  and  ?room=12345 ---
VIEW_SLUGS = {"logger": VIEW_LOGGER, "overview": VIEW_OVERVIEW, "summary": VIEW_SUMMARY, "wall": VIEW_WALL, "roll": VIEW_ROLL, "tm": VIEW_TM, "guide": VIEW_GUIDE, "gala": VIEW_GALA, "medals": VIEW_MEDALS, "official": VIEW_OFFICIAL}
_qp_view = str(st.query_params.get("view", "")).lower()
# TEAM MANAGER APP: the same code deployed a second time with the secret APP_MODE = "tm". It shows only the team manager screens
# (Roll Call, Marshalling, Race Info, Race guide) and hides every setup / admin tool. Without the secret the app is the full hub, as before.
try: TM_MODE = str(st.secrets.get("APP_MODE", "")).strip().lower() == "tm"
except Exception: TM_MODE = False
# The coaches' app: the same code deployed a third time with the secret APP_MODE = "coach" (entry file Swim-Gala-Coach.app.py).
# Coaches join a room by PIN and see only the Live Race Logger and the Coach Overview; setup and admin tools are hidden, as in the TM app.
try: COACH_MODE = str(st.secrets.get("APP_MODE", "")).strip().lower() == "coach"
except Exception: COACH_MODE = False

# When someone opens a role link the sidebar starts closed so they land straight in their screen
_ASSETS = os.path.join(os.path.dirname(os.path.abspath(globals().get("__file__", ""))), "assets")
_ICON = os.path.join(_ASSETS, "icon.png")
st.set_page_config(page_title="Gala Team Manager" if TM_MODE else "Gala Coaches" if COACH_MODE else "Swim Gala Hub", page_icon=_ICON if os.path.exists(_ICON) else "⏱️", layout="wide", initial_sidebar_state="collapsed" if _qp_view in VIEW_SLUGS else "auto")
try:
    if os.path.exists(os.path.join(_ASSETS, "logo.png")) and not TM_MODE: st.logo(os.path.join(_ASSETS, "logo.png"), icon_image=_ICON, size="large")
except Exception:
    pass   # an older Streamlit without st.logo: the app simply shows no logo

# --- CENTRAL COLOUR PALETTE (dark / light) ---
# The theme is fixed in .streamlit/config.toml, so read it from there. Asking the browser (st.context.theme) is not
# reliable on the first run after a refresh: it can briefly say "light" and draw white cards on a dark page.
try:
    _theme_type = st.get_option("theme.base")
except Exception:
    _theme_type = None
if _theme_type not in ("light", "dark"):
    try:
        _theme_type = st.context.theme.type
    except Exception:
        _theme_type = None
IS_LIGHT = (_theme_type == "light")

PALETTES = {
    "dark": {
        "accent": "#facc15", "accent-ink": "#0b0b0b", "accent-text": "#facc15",
        "surface": "#1e293b", "surface-hover": "#334155", "border": "#334155",
        "text-strong": "#ffffff", "text-soft": "#cbd5e1", "muted": "#94a3b8",
        "success": "#4ade80", "danger": "#ef4444", "warn": "#f97316", "amber": "#fbbf24", "info": "#60a5fa",
        "county": "#3b82f6", "regional": "#8b5cf6",
        "gold": "#fbbf24", "silver": "#cbd5e1", "bronze": "#d97706",
        "card-upcoming": "#1e293b", "card-raced": "#064e3b", "card-amber": "#78350f", "card-dq": "#450a0a", "card-dns": "#334155",
        "chip-bg": "rgba(0,0,0,0.3)", "line": "rgba(255,255,255,0.12)", "shadow": "rgba(0,0,0,0.3)",
    },
    "light": {
        "accent": "#facc15", "accent-ink": "#0b0b0b", "accent-text": "#a16207",
        "surface": "#f1f5f9", "surface-hover": "#e2e8f0", "border": "#cbd5e1",
        "text-strong": "#0f172a", "text-soft": "#334155", "muted": "#475569",
        "success": "#15803d", "danger": "#b91c1c", "warn": "#c2410c", "amber": "#b45309", "info": "#1d4ed8",
        "county": "#2563eb", "regional": "#7c3aed",
        "gold": "#a16207", "silver": "#64748b", "bronze": "#92400e",
        "card-upcoming": "#e2e8f0", "card-raced": "#bbf7d0", "card-amber": "#fde68a", "card-dq": "#fecaca", "card-dns": "#cbd5e1",
        "chip-bg": "rgba(0,0,0,0.06)", "line": "rgba(0,0,0,0.12)", "shadow": "rgba(0,0,0,0.15)",
    },
}
PAL = PALETTES["light" if IS_LIGHT else "dark"]

# --- WAKE LOCK: KEEP MOBILE SCREEN ON ---
components.html("""
<script>
async function keepAwake() {
    if ('wakeLock' in navigator) {
        try {
            const wakeLock = await navigator.wakeLock.request('screen');
            console.log('Wake Lock active!');
            document.addEventListener('visibilitychange', async () => {
                if (document.visibilityState === 'visible') {
                    await navigator.wakeLock.request('screen');
                }
            });
        } catch (err) {
            console.error(`${err.name}, ${err.message}`);
        }
    }
}
keepAwake();

// Numeric keypad for the Logged Time box (phones show digits instead of the full keyboard)
try {
    const pdoc = window.parent.document;
    // Coach overview table: remember which table was touched last, so we can tell which column its cell editor belongs to
    if (!window.parent.__gridPtrBound) {
        window.parent.__gridPtrBound = true;
        pdoc.addEventListener('pointerdown', (e) => {
            const g = e.target && e.target.closest ? e.target.closest('[data-testid="stDataFrame"], [data-testid="stDataEditor"]') : null;
            if (g) window.parent.__lastGrid = g;
        }, true);
    }
    const activeGridColumn = () => {
        const g = window.parent.__lastGrid;
        if (!g) return '';
        const td = g.querySelector('td[role="gridcell"][aria-selected="true"]');
        if (!td) return '';
        const th = g.querySelector('th[role="columnheader"][aria-colindex="' + td.getAttribute('aria-colindex') + '"]');
        return th ? (th.textContent || '').trim() : '';
    };
    const tagTimeInputs = () => {
        pdoc.querySelectorAll('input[aria-label="Logged Time"]').forEach(el => {
            if (el.getAttribute('inputmode') !== 'decimal') {
                el.setAttribute('inputmode', 'decimal');
                el.setAttribute('enterkeyhint', 'done');
            }
        });
        // Event and swimmer drop-downs: tapping opens the list without the phone keyboard
        pdoc.querySelectorAll('.st-key-hv_events input, .st-key-search_pick input, .st-key-wall_pick input, .st-key-md_event input').forEach(el => {
            if (el.getAttribute('inputmode') !== 'none') { el.setAttribute('inputmode', 'none'); el.setAttribute('readonly', 'readonly'); }
        });
        // Digit pad only while the "Time" cell of an overview table is being edited (Notes keeps the full keyboard)
        pdoc.querySelectorAll('.gdg-clip-region textarea.gdg-input, .gdg-clip-region input.gdg-input').forEach(el => {
            if (el.getAttribute('data-numpad-checked')) return;
            el.setAttribute('data-numpad-checked', '1');
            if (activeGridColumn() === 'Time') {
                el.setAttribute('inputmode', 'decimal');
                el.setAttribute('enterkeyhint', 'done');
            }
        });
    };
    tagTimeInputs();
    if (window.parent.__timeKeypadObserver) { window.parent.__timeKeypadObserver.disconnect(); }
    // Short buzz (Android phones) whenever a "Saved" message pops up
    const buzzOnSave = (muts) => {
        for (const m of muts) {
            for (const n of m.addedNodes) {
                if (n.nodeType === 1 && n.getAttribute && (n.getAttribute('data-testid') || '').toLowerCase().includes('toast')
                    && (n.textContent || '').includes('Saved')) {
                    try { window.parent.navigator.vibrate(60); } catch (e) {}
                    return;
                }
            }
        }
    };
    window.parent.__timeKeypadObserver = new MutationObserver((muts) => { tagTimeInputs(); buzzOnSave(muts); });
    window.parent.__timeKeypadObserver.observe(pdoc.body, {childList: true, subtree: true});
} catch (err) { console.error(err); }
</script>
""", height=0, width=0)

# --- SUPABASE CLOUD CONNECTION ---
@st.cache_resource
def init_supabase() -> Client:
    url = st.secrets["SUPABASE_URL"]
    key = st.secrets["SUPABASE_KEY"]
    return create_client(url, key)

try:
    supabase = init_supabase()
except Exception as e:
    st.error(f"Database Connection Failed: {e}")

# --- MODERN CUSTOM CSS ---
st.markdown("<style>:root{" + "".join(f"--{k}:{v};" for k, v in PAL.items()) + "}</style>", unsafe_allow_html=True)

_CSS = """
<style>
    .block-container { padding-top: 1rem !important; padding-bottom: 1rem !important; }
    /* On a laptop or big screen keep the content in a neat centred column instead of stretching edge to edge */
    @media (min-width: 1100px) { .block-container { max-width: 960px !important; margin-left: auto !important; margin-right: auto !important; } }
    [data-testid="stSidebar"] hr { margin: 0.4rem 0 !important; }
    [data-testid="stSidebar"] [data-testid="stVerticalBlock"] { gap: 0.6rem !important; }
    [data-testid="stSidebar"] h2, [data-testid="stSidebar"] h3 { padding: 0.3rem 0 0.2rem 0 !important; }
    /* Menu: big full-width buttons (52px), text on the left; the chosen view is the highlighted (primary) one */
    .st-key-nav_buttons { gap: 8px !important; }
    .st-key-nav_buttons button { min-height: 52px !important; font-size: 1.05rem !important; justify-content: flex-start !important; text-align: left !important; padding: 0 16px !important; }
    div[role="radiogroup"] label[data-baseweb="radio"] > div:first-child { display: none !important; }
    div[role="radiogroup"] label[data-baseweb="radio"] { background-color: var(--surface); border: 1px solid var(--border); border-radius: 8px; padding: 12px 15px; margin-bottom: 8px; cursor: pointer; transition: all 0.2s ease; width: 100%; }
    div[role="radiogroup"] label[data-baseweb="radio"]:hover { background-color: var(--surface-hover); border-color: var(--accent); }
    div[role="radiogroup"] label[data-baseweb="radio"]:has(input:checked) { background-color: var(--accent) !important; border-color: var(--accent) !important; box-shadow: 0 4px 6px var(--shadow); }
    div[role="radiogroup"] label[data-baseweb="radio"]:has(input:checked) p { color: var(--accent-ink) !important; font-weight: 800 !important; }
    table { white-space: nowrap !important; width: 100%; font-size: 0.9em; }
    th { font-size: 0.85em; text-transform: uppercase; color: var(--muted); }

    /* Main buttons use the app's yellow instead of Streamlit's default red */
    button[kind="primary"], button[data-testid="stBaseButton-primary"] { background-color: var(--accent) !important; border-color: var(--accent) !important; }
    button[kind="primary"]:hover, button[data-testid="stBaseButton-primary"]:hover { filter: brightness(0.92); }
    button[kind="primary"] p, button[data-testid="stBaseButton-primary"] p { color: var(--accent-ink) !important; font-weight: 800; }
    /* Header: long meet names are trimmed with an ellipsis instead of wrapping */
    .app-header { background-color: #0b0b0b; border-radius: 12px; padding: 20px 25px; display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 12px; align-items: center; margin-top: 10px; margin-bottom: 20px; border-bottom: 4px solid var(--accent); box-shadow: 0 4px 6px rgba(0,0,0,0.1); }
    .header-left { text-align: left; }
    .header-right { text-align: right; min-width: 0; }
    .view-title { color: #facc15 !important; font-weight: 800; font-size: clamp(1rem, 2.5vw, 1.4rem); text-transform: uppercase; letter-spacing: 1px; margin: 0; line-height: 1.2; }
    .meet-name { color: #ffffff !important; font-weight: 700; font-size: clamp(0.9rem, 2vw, 1.2rem); margin: 0; line-height: 1.2; overflow: hidden; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; word-break: break-word; }
    .sync-status { font-size: clamp(0.7rem, 1.5vw, 0.85rem); margin-top: 4px; font-weight: 600; }
    .sync-live { color: #4ade80 !important; }
    .sync-offline { color: #94a3b8 !important; }

    /* KPI cards */
    .kpi-container { display: flex; gap: 15px; margin-bottom: 25px; flex-wrap: wrap; }
    .kpi-card { flex: 1; min-width: 140px; background-color: var(--surface); border-top: 4px solid var(--accent); border-radius: 8px; padding: 15px 20px; box-shadow: 0 1px 3px var(--shadow); }
    .kpi-val { font-size: 2.2em; font-weight: 800; color: inherit !important; line-height: 1; margin-bottom: 5px; }
    .kpi-val.green { color: var(--success) !important; }
    .kpi-val.red { color: var(--danger) !important; }
    .kpi-val.orange { color: var(--warn) !important; }
    .kpi-sub { font-size: 0.72rem; color: var(--muted); margin-top: 3px; }
    .kpi-label { font-size: 0.75em; color: var(--muted) !important; text-transform: uppercase; letter-spacing: 0.5px; font-weight: 600; }
    /* a button that cannot be pressed (first / last race) must look switched off */
    .st-key-nav_row button:disabled { background: var(--surface, #1e293b) !important; color: var(--muted, #94a3b8) !important; border: 1px solid var(--border, #475569) !important; opacity: 0.7; }
    .kpi-h { margin: 18px 0 10px 0; color: var(--text-soft); font-size: 1.1rem; font-weight: 700; }
    /* Tappable Team Summary tiles: the card is drawn as before and an invisible button is laid exactly over it */
    [class*="st-key-tile_"] { position: relative; }
    [class*="st-key-tile_"] .kpi-card { margin: 0; height: 100%; cursor: pointer; transition: transform 0.08s; }
    [class*="st-key-tile_"]:active .kpi-card { transform: scale(0.97); }
    [class*="st-key-tilebtn_"] { position: absolute; top: 0; left: 0; right: 0; bottom: 0; z-index: 3; }
    [class*="st-key-tilebtn_"] > div, [class*="st-key-tilebtn_"] .stButton { height: 100%; }
    [class*="st-key-tilebtn_"] button { height: 100%; width: 100%; min-height: 0; opacity: 0; cursor: pointer; }
    /* Roll Call cards: avatar, name, age and swim count, with an invisible button laid over the whole card */
    .rc-card { display: flex; align-items: center; gap: 10px; background: var(--surface); border: 1px solid var(--border); border-left: 5px solid var(--accent); border-radius: 12px; padding: 9px 12px; min-height: 60px; box-shadow: 0 1px 3px var(--shadow); cursor: pointer; transition: transform 0.08s; }
    .rc-card.rc-out { background: var(--card-raced); border-left-color: var(--success); }
    .rc-av { flex: 0 0 38px; width: 38px; height: 38px; border-radius: 50%; display: flex; align-items: center; justify-content: center; color: #fff; font-weight: 800; font-size: 0.95rem; letter-spacing: 0.5px; }
    .rc-txt { flex: 1 1 auto; min-width: 0; }
    .rc-name { color: var(--text-strong); font-weight: 800; font-size: 0.98rem; line-height: 1.2; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
    .rc-sub { color: var(--muted); font-size: 0.72rem; margin-top: 2px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
    .rc-act { flex: 0 0 26px; width: 26px; height: 26px; border-radius: 50%; display: flex; align-items: center; justify-content: center; font-size: 0.85rem; font-weight: 800; border: 2px solid var(--accent-text); color: var(--accent-text); }
    .rc-out .rc-act { border-color: var(--success); color: var(--success); }
    .rc-prog { margin: 2px 0 12px 0; }
    .rc-prog-top { display: flex; justify-content: space-between; color: var(--text-soft); font-size: 0.8rem; font-weight: 700; margin-bottom: 5px; }
    .rc-prog-bar { height: 10px; background: var(--chip-bg); border-radius: 6px; overflow: hidden; border: 1px solid var(--border); }
    .rc-prog-fill { height: 100%; background: var(--success); border-radius: 6px; }
    .rc-heat { display: flex; align-items: center; gap: 10px; margin: 14px 0 8px 0; color: var(--text-soft); font-weight: 800; font-size: 0.8rem; text-transform: uppercase; letter-spacing: 1px; }
    .rc-heat::after { content: ""; flex: 1; border-top: 1px solid var(--line); }
    .rc-heat span.n { color: var(--muted); font-weight: 600; letter-spacing: 0; text-transform: none; }
    .rc-wrap { white-space: normal !important; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; font-size: 0.9rem !important; }
    .rc-lane { font-size: 1.15rem !important; }
    .sec-title { display: flex; align-items: center; gap: 10px; font-size: 1.35rem; font-weight: 800; color: var(--text-strong); margin: 4px 0 8px 0; line-height: 1.2; }
    .sec-title::before { content: ""; width: 5px; height: 22px; background: var(--accent); border-radius: 3px; flex: 0 0 5px; }
    [data-testid="stDivider"] hr, hr { margin: 0.6rem 0 !important; }
    .st-key-tm_pills button { border-radius: 999px !important; font-weight: 700 !important; padding-left: 0.2rem !important; padding-right: 0.2rem !important; white-space: nowrap; }
    .st-key-ov_tools button { border-radius: 999px !important; background: var(--surface) !important; border: 1px solid var(--border) !important; min-height: 2.3rem !important; font-weight: 700 !important; padding-left: 0.3rem !important; padding-right: 0.3rem !important; white-space: nowrap; }
    .st-key-ov_tools button p { font-size: 0.82rem !important; color: var(--muted) !important; font-weight: 700 !important; }
    .st-key-ov_tools button:hover { border-color: var(--accent) !important; }
    .ov-sess { display: flex; align-items: center; justify-content: space-between; margin: 14px 0 6px 0; }
    .ov-sess b { font-size: 1.25rem; font-weight: 800; color: var(--text-strong); }
    .ov-sess span { font-size: 0.82rem; font-weight: 700; color: var(--muted); }
    .ov-bar { height: 6px; border-radius: 999px; background: rgba(0,0,0,0.35); overflow: hidden; margin: 0 0 10px 0; }
    .ov-bar i { display: block; height: 100%; background: var(--success); border-radius: 999px; }
    [class*="st-key-ovc_"] { background: var(--surface); border: 1px solid var(--border); border-left: 5px solid var(--border); border-radius: 14px; padding: 10px 12px 4px 12px; margin-bottom: 8px; gap: 0.4rem; }
    [class*="st-key-ovc_done_"] { border-left-color: var(--success); border-color: rgba(74,222,128,0.35); background: rgba(74,222,128,0.07); }
    [class*="st-key-ovc_part_"] { border-left-color: var(--warn); }
    [class*="st-key-ovc_"] [data-testid="stExpander"] details { background: transparent !important; border: none !important; border-radius: 0 !important; }
    [class*="st-key-ovc_"] [data-testid="stExpander"] summary { padding: 2px 0 6px 0; font-size: 0.82rem; font-weight: 700; color: var(--muted); }
    .ov-t { display: flex; align-items: center; gap: 10px; }
    .ov-n { flex: 0 0 44px; height: 34px; border-radius: 10px; background: rgba(0,0,0,0.3); display: flex; align-items: center; justify-content: center; font-weight: 800; color: var(--info); font-size: 0.95rem; }
    .ov-nm { font-weight: 800; font-size: 0.98rem; color: var(--text-strong); line-height: 1.2; }
    .ov-cat { font-size: 0.74rem; color: var(--muted); margin-top: 1px; }
    .ov-pl { margin-left: auto; font-weight: 800; font-size: 0.76rem; padding: 3px 10px; border-radius: 999px; white-space: nowrap; background: rgba(0,0,0,0.3); color: var(--muted); border: 1px solid var(--border); }
    .ov-pl.done { background: rgba(74,222,128,0.14); color: var(--success); border-color: rgba(74,222,128,0.45); }
    .ov-pl.part { background: rgba(245,158,11,0.15); color: var(--warn); border-color: rgba(245,158,11,0.45); }
    .ov-card-bar { height: 5px; border-radius: 999px; background: rgba(0,0,0,0.35); overflow: hidden; margin: 8px 0 2px 0; }
    .ov-card-bar i { display: block; height: 100%; background: var(--warn); border-radius: 999px; }
    .ov-card-bar.done i { background: var(--success); }
    /* every expander gets the same rounded card look */
    [data-testid="stExpander"] details { background: var(--surface) !important; border: 1px solid var(--border) !important; border-radius: 14px !important; overflow: hidden; }
    [data-testid="stExpander"] summary { font-weight: 700; padding-top: 0.65rem; padding-bottom: 0.65rem; }
    [data-testid="stExpander"] summary:hover { background: var(--surface-hover); }
    /* Search is a full-width rounded bar */
    .st-key-search_row [data-testid="stButton"] button { border-radius: 999px !important; justify-content: flex-start !important; padding-left: 1rem !important; background: var(--surface) !important; border: 1px solid var(--border) !important; min-height: 2.6rem; }
    [class*="st-key-sent_rows_"] div[data-testid="stHorizontalBlock"] { flex-direction: row !important; flex-wrap: nowrap !important; gap: 8px !important; align-items: center !important; border-bottom: 1px solid var(--border); }
    [class*="st-key-sent_rows_"] div[data-testid="stHorizontalBlock"] > div:nth-child(1) { flex: 1 1 0 !important; min-width: 0 !important; width: auto !important; }
    [class*="st-key-sent_rows_"] div[data-testid="stHorizontalBlock"] > div:nth-child(2) { flex: 0 0 92px !important; width: 92px !important; min-width: 92px !important; }
    .st-key-hv_rows div[data-testid="stHorizontalBlock"] { flex-direction: row !important; flex-wrap: nowrap !important; gap: 8px !important; align-items: center !important; }
    .st-key-hv_rows div[data-testid="stHorizontalBlock"] > div:nth-child(1) { flex: 1 1 0 !important; min-width: 0 !important; width: auto !important; }
    .st-key-hv_rows div[data-testid="stHorizontalBlock"] > div:nth-child(2) { flex: 0 0 108px !important; width: 108px !important; min-width: 108px !important; }
    .st-key-hv_rows div[data-testid="stHorizontalBlock"] > div:nth-child(2) { margin-bottom: 4px; }
    .st-key-hv_rows [class*="st-key-hv_note_"] { margin-bottom: 10px; }
    .st-key-hv_rows [class*="st-key-hv_note_"] button { min-height: 32px; padding: 2px 10px; font-size: 0.8rem; }
    .st-key-hv_rows { margin-bottom: 6px; }
    .st-key-hv_rows input { text-align: center; font-weight: 800; font-size: 1.15rem; }
    .st-key-search_row [data-baseweb="select"] > div, .st-key-search_row input { border-radius: 999px !important; background: var(--surface) !important; min-height: 2.6rem; }
    .st-key-search_row [data-testid="stButton"] button p { color: var(--muted) !important; font-weight: 600; text-align: left; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .rc-here { background: var(--surface); border: 1px solid var(--border); border-left: 5px solid var(--success); border-radius: 12px; overflow: hidden; box-shadow: 0 1px 3px var(--shadow); }
    .rc-here-top { display: flex; align-items: center; gap: 10px; padding: 9px 12px; min-height: 56px; }
    .rc-here-act { display: grid; grid-template-columns: 1fr 1fr; border-top: 1px solid var(--border); height: 40px; }
    .rc-here-act div { display: flex; align-items: center; justify-content: center; font-weight: 800; font-size: 0.8rem; }
    .rc-here-act div:first-child { color: var(--warn); border-right: 1px solid var(--border); }
    .rc-here-act div:last-child { color: var(--success); }
    .rc-card.rc-away { border-left-color: var(--warn); background: rgba(245,158,11,0.12); border-color: rgba(245,158,11,0.4); }
    .rc-card.rc-away.late { border-left-color: var(--danger); background: rgba(239,68,68,0.12); border-color: rgba(239,68,68,0.5); }
    .rc-away .rc-timer { color: var(--warn); font-weight: 800; font-size: 0.8rem; }
    .rc-away.late .rc-timer { color: var(--danger); }
    .rc-away-tag { color: var(--warn); font-weight: 800; }
    .rc-away-tag.late { color: var(--danger); }
    .rc-sub.wrap { white-space: normal; }
    .rc-ent { white-space: nowrap; }
    .rc-sub b { color: var(--text-strong); font-weight: 800; font-size: 0.85rem; }
    .rc-banner.red { background: rgba(239,68,68,0.13); border: 1px solid rgba(239,68,68,0.55); border-left: 5px solid var(--danger); }
    .rc-banner.red .ico { background: var(--danger); }
    [class*="st-key-rcbtnA_"], [class*="st-key-rcbtnB_"] { position: absolute; bottom: 0; height: 40px; width: 50%; z-index: 3; }
    [class*="st-key-rcbtnA_"] { left: 0; }
    [class*="st-key-rcbtnB_"] { right: 0; }
    [class*="st-key-rcbtnA_"] > div, [class*="st-key-rcbtnA_"] .stButton, [class*="st-key-rcbtnB_"] > div, [class*="st-key-rcbtnB_"] .stButton { height: 100%; }
    [class*="st-key-rcbtnA_"] button, [class*="st-key-rcbtnB_"] button { height: 100%; width: 100%; min-height: 0; opacity: 0; cursor: pointer; }
    .st-key-undo_more button { background: transparent !important; border: none !important; box-shadow: none !important; min-height: 1.8rem; justify-content: flex-start !important; padding-left: 0.2rem !important; }
    .st-key-undo_more button p { color: var(--muted) !important; font-size: 0.82rem; font-weight: 600; }
    .st-key-undo_list { background: var(--chip-bg); border: 1px solid var(--border); border-radius: 14px; padding: 8px; margin-bottom: 8px; }
    .rc-banner.info { background: rgba(96,165,250,0.12); border: 1px solid rgba(96,165,250,0.45); border-left: 5px solid var(--info); }
    .rc-banner.info .ico { background: var(--info); }
    .rc-banner.info .go { color: var(--info); }
    .st-key-rc_list, .st-key-bc_panel { background: var(--chip-bg); border: 1px solid var(--border); border-radius: 14px; padding: 12px; margin: 4px 0 12px 0; }
    .st-key-undo_bar { position: fixed !important; left: 50%; transform: translateX(-50%); bottom: calc(14px + env(safe-area-inset-bottom, 0px)); width: min(94vw, 560px) !important; z-index: 999990; filter: drop-shadow(0 6px 16px rgba(0,0,0,0.45)); }
    .st-key-undo_bar button { border: 2px solid var(--accent) !important; background: var(--surface) !important; border-radius: 14px !important; min-height: 3rem; }
    .st-key-undo_bar button p { color: var(--accent-text) !important; font-weight: 800; }
    .rc-banner.slim { padding: 9px 12px; gap: 10px; margin-bottom: 8px; }
    .rc-banner.slim .ico { flex: 0 0 26px; height: 26px; font-size: 0.85rem; }
    .rc-banner.slim .big { font-size: 0.92rem; }
    .rc-banner { display: flex; align-items: center; gap: 12px; border-radius: 14px; padding: 12px 14px; cursor: pointer; }
    .rc-banner.warn { background: rgba(245,158,11,0.12); border: 1px solid rgba(245,158,11,0.5); border-left: 5px solid var(--warn); }
    .rc-banner.ok { background: rgba(74,222,128,0.12); border: 1px solid rgba(74,222,128,0.45); border-left: 5px solid var(--success); }
    .rc-banner .ico { flex: 0 0 34px; height: 34px; border-radius: 50%; display: flex; align-items: center; justify-content: center; font-weight: 800; color: #fff; }
    .rc-banner.warn .ico { background: var(--warn); }
    .rc-banner.ok .ico { background: var(--success); }
    .rc-banner .big { font-weight: 800; font-size: 1.02rem; color: var(--text-strong); line-height: 1.2; }
    .rc-banner .sm { font-size: 0.76rem; color: var(--muted); margin-top: 2px; line-height: 1.25; }
    .rc-banner .go { margin-left: auto; font-weight: 800; font-size: 0.8rem; white-space: nowrap; }
    .rc-banner.warn .go { color: var(--warn); }
    .rc-banner.ok .go { color: var(--success); }
    .rc-panel { background: var(--surface); border: 1px solid var(--border); border-radius: 14px; padding: 12px 14px; margin: 10px 0; }
    .rc-panel .rc-prog { margin: 0; }
    .evt-row { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; margin: 16px 0 8px 0; }
    .evt-name { font-weight: 800; font-size: 1.05rem; color: var(--info); }
    .evt-head { display: flex; align-items: center; flex-wrap: wrap; gap: 8px 10px; margin: 24px 0 10px 0; padding-top: 16px; border-top: 1px solid var(--border); }
    .evt-head .evt-num { min-width: 48px; height: 38px; padding: 0 8px; border-radius: 11px; background: rgba(0,0,0,0.32); border: 1px solid var(--border); display: inline-flex; align-items: center; justify-content: center; font-weight: 800; font-size: 1.05rem; color: var(--info); }
    .evt-head .evt-title { font-weight: 800; font-size: 1.4rem; line-height: 1.15; color: var(--text-strong); flex: 1 1 auto; min-width: 0; }
    .evt-head .evt-chip { margin-left: auto; }
    .evt-chip { font-size: 0.72rem; font-weight: 800; padding: 3px 9px; border-radius: 999px; background: rgba(245,158,11,0.15); color: var(--warn); border: 1px solid rgba(245,158,11,0.45); }
    .evt-chip.ok { background: rgba(74,222,128,0.14); color: var(--success); border-color: rgba(74,222,128,0.45); }
    .evt-strip { display: flex; align-items: center; gap: 10px; background: rgba(74,222,128,0.10); border: 1px solid rgba(74,222,128,0.35); border-left: 5px solid var(--success); border-radius: 12px; padding: 10px 12px; margin-bottom: 8px; font-size: 0.9rem; color: var(--text-strong); }
    .evt-strip b { color: var(--success); }
    .evt-strip.compact { padding: 6px 12px; margin: 6px 0; font-size: 0.85rem; opacity: 0.85; }
    .evt-strip .r { margin-left: auto; color: var(--muted); font-size: 0.75rem; text-align: right; }
    .sess-done { margin-top: 10px; text-align: center; border-radius: 16px; padding: 22px 16px; background: linear-gradient(180deg, rgba(74,222,128,0.18), rgba(74,222,128,0.06)); border: 1px solid rgba(74,222,128,0.45); }
    .sess-done .b { font-size: 2rem; }
    .sess-done .h { font-weight: 800; font-size: 1.15rem; margin-top: 4px; color: var(--text-strong); }
    .sess-done .t { color: var(--muted); font-size: 0.85rem; margin-top: 4px; }
    /* Race Logger: the time box is the main job on this screen, so it is big and outlined; DQ / DNS are quieter */
    .st-key-time_box [data-baseweb="input"], .st-key-time_box [data-baseweb="base-input"] { border: 2px solid var(--accent) !important; border-radius: 14px !important; box-shadow: 0 0 0 4px rgba(250,204,21,0.14); background: var(--chip-bg) !important; }
    .st-key-time_box input { font-size: 1.6rem !important; font-weight: 800 !important; text-align: center !important; padding-top: 0.8rem !important; padding-bottom: 0.8rem !important; color: var(--text-strong) !important; }
    [class*="st-key-dq_"] button { border-color: rgba(239,68,68,0.55) !important; background: rgba(239,68,68,0.12) !important; border-radius: 999px !important; min-height: 2.5rem; }
    [class*="st-key-dq_"] button p { color: var(--danger) !important; font-weight: 700; }
    [class*="st-key-dns_"] button { border-color: rgba(245,158,11,0.5) !important; background: rgba(245,158,11,0.12) !important; border-radius: 999px !important; min-height: 2.5rem; }
    [class*="st-key-dns_"] button p { color: var(--warn) !important; font-weight: 700; }
    .st-key-notes_grid button { border-radius: 999px !important; background: var(--chip-bg) !important; border: 1px solid var(--border) !important; min-height: 2.1rem !important; padding-left: 0.4rem !important; padding-right: 0.4rem !important; }
    .st-key-notes_grid button p { font-size: 0.82rem !important; font-weight: 700 !important; color: var(--text) !important; }
    .st-key-notes_grid button[kind="primary"], .st-key-notes_grid button[data-testid="stBaseButton-primary"] { background: rgba(74,222,128,0.14) !important; border-color: rgba(74,222,128,0.5) !important; }
    .st-key-notes_grid button[kind="primary"] p, .st-key-notes_grid button[data-testid="stBaseButton-primary"] p { color: var(--success) !important; }
    .st-key-notes_box [data-baseweb="input"], .st-key-notes_box [data-baseweb="base-input"] { border-radius: 999px !important; border: 1px solid var(--border) !important; background: var(--surface) !important; }
    .st-key-notes_box input { padding-left: 1rem !important; }
    .lg-chips { display: flex; justify-content: center; gap: 8px; margin-top: 4px; flex-wrap: wrap; }
    .lg-chip { background: var(--chip-bg); border-radius: 10px; padding: 7px 13px; text-align: center; min-width: 64px; }
    .lg-chip small { display: block; font-size: 0.62rem; color: var(--muted); text-transform: uppercase; letter-spacing: 0.8px; font-weight: 700; }
    .lg-chip b { font-size: 1.1rem; color: var(--text-strong); }
    .lg-tgt { margin-top: 10px; display: inline-block; color: var(--success); font-size: 0.9rem; font-weight: 800; background: var(--chip-bg); border: 1px solid var(--border); padding: 5px 14px; border-radius: 999px; }
    .rc-card.att-late { border-left-color: var(--warn); }
    .rc-card.att-withdrawn, .rc-card.att-noshow { border-left-color: var(--danger); background: rgba(239,68,68,0.08); }
    .rc-card.att-told { border-left-color: var(--success); background: rgba(74,222,128,0.07); }
    .att-tag { margin-left: auto; flex: 0 0 auto; font-size: 0.68rem; font-weight: 800; padding: 4px 9px; border-radius: 999px; border: 1px solid var(--border); color: var(--muted); white-space: nowrap; }
    .att-tag.late { color: var(--warn); border-color: rgba(245,158,11,0.55); background: rgba(245,158,11,0.14); }
    .att-tag.out { color: #fca5a5; border-color: rgba(239,68,68,0.55); background: rgba(239,68,68,0.14); }
    .att-tag.told { color: var(--success); border-color: rgba(74,222,128,0.5); background: rgba(74,222,128,0.14); }
    [class*="st-key-rccard_"] { position: relative; }
    [class*="st-key-rccard_"]:active .rc-card { transform: scale(0.97); }
    [class*="st-key-rcbtn_"] { position: absolute; top: 0; left: 0; right: 0; bottom: 0; z-index: 3; }
    [class*="st-key-rcbtn_"] > div, [class*="st-key-rcbtn_"] .stButton { height: 100%; }
    [class*="st-key-rcbtn_"] button { height: 100%; width: 100%; min-height: 0; opacity: 0; cursor: pointer; }
    [class*="st-key-rcbtnT_"], [class*="st-key-rcbtnN_"] { position: absolute !important; top: 0 !important; bottom: 0 !important; z-index: 3; margin: 0 !important; }
    [class*="st-key-rcbtnT_"] { left: auto !important; right: 0 !important; width: calc(100% - 56px) !important; min-width: 0 !important; max-width: none !important; }
    [class*="st-key-rcbtnN_"] { left: 0 !important; right: auto !important; width: 56px !important; min-width: 56px !important; max-width: 56px !important; z-index: 4; }
    [class*="st-key-rcbtnT_"] > div, [class*="st-key-rcbtnT_"] .stButton, [class*="st-key-rcbtnN_"] > div, [class*="st-key-rcbtnN_"] .stButton { height: 100%; }
    [class*="st-key-rcbtnT_"] button, [class*="st-key-rcbtnN_"] button { height: 100%; width: 100%; min-height: 0; opacity: 0; cursor: pointer; }
    .kpi-progress { margin: 14px 0 4px 0; }
    .kpi-progress-text { color: var(--text-soft); font-size: 0.95rem; margin-bottom: 6px; }

    /* Thin progress bar (Logger + Summary) */
    .race-count { text-align: center; color: var(--muted); font-size: 1rem; line-height: 1.3; }
    .prog { height: 10px; border-radius: 999px; background: var(--chip-bg); border: 1px solid var(--border); overflow: hidden; margin-top: 6px; }
    .prog-fill { height: 100%; border-radius: 999px; background: var(--success); transition: width 0.3s ease; }

    /* Heat strip (other lanes in the same heat) */
    .heat-strip { display: flex; gap: 6px; overflow-x: auto; margin: 0 0 8px 0; padding-bottom: 2px; }
    .hchip { flex: 0 0 auto; font-size: 0.8rem; padding: 3px 9px; border-radius: 999px; border: 1px solid var(--border); background: var(--surface); color: var(--text-soft); white-space: nowrap; }
    .hchip.done { border-color: var(--success); }
    .hchip.dq { border-color: var(--danger); }
    .hchip.dns { opacity: 0.6; }
    .hchip.cur { background: var(--accent); border-color: var(--accent); color: var(--accent-ink); font-weight: 800; }

    /* Summary status pill */
    .status-pill { display: inline-block; padding: 4px 12px; border-radius: 999px; background: var(--surface); border: 1px solid var(--border); color: var(--text-soft); font-size: 0.85rem; font-weight: 600; }
    .status-dot { color: var(--success); margin-right: 4px; animation: pulse 2s ease-in-out infinite; }
    @keyframes pulse { 0%, 100% { opacity: 1; } 50% { opacity: 0.3; } }
    @media (prefers-reduced-motion: reduce) { .status-dot { animation: none; } }

    /* Warning under the Logger time box */
    .time-warn { background: var(--surface); border-left: 6px solid var(--warn); border-radius: 8px; padding: 6px 10px; margin: 4px 0 6px 0; color: var(--text-soft); font-size: 0.9rem; }
    /* Live broadcast banner + empty state card */
    .live-banner { background: var(--surface); border-left: 6px solid var(--accent); border-radius: 8px; padding: 10px 14px; margin-bottom: 10px; color: var(--text-soft); }
    .live-banner-label { font-size: 0.8rem; color: var(--muted); font-weight: 700; margin-bottom: 2px; }
    .wp-card { background: var(--surface); border: 1px solid var(--border); border-top: 5px solid var(--accent); border-radius: 12px; padding: 14px 14px 8px 14px; margin: 10px 0 14px 0; box-shadow: 0 1px 3px var(--shadow); }
    .wp-name { font-size: 1.25rem; font-weight: 800; color: var(--text-strong); line-height: 1.2; }
    .lds-card { border-radius: 12px; border: 1px solid rgba(74,222,128,0.35); border-left: 5px solid var(--success); background: rgba(74,222,128,0.07); padding: 10px 12px; margin-bottom: 10px; }
    .lds-card .h { font-weight: 800; font-size: 0.88rem; color: var(--success); }
    .lds-card .n { font-weight: 800; font-size: 0.95rem; color: var(--text-strong); margin-top: 4px; }
    .lds-card .t { font-size: 0.78rem; color: var(--muted); margin-top: 3px; line-height: 1.4; }
    .lds-card .w { font-size: 0.78rem; color: var(--warn); margin-top: 6px; font-weight: 700; line-height: 1.35; }
    .wp-head { display: flex; align-items: center; gap: 12px; margin-bottom: 8px; }
    .wp-club { color: var(--muted); font-weight: 700; font-size: 0.9rem; margin: -4px 0 10px 15px; text-transform: uppercase; letter-spacing: 0.5px; }
    .wp-empty { text-align: center; padding: 22px 16px; border-radius: 14px; background: var(--surface); border: 1px dashed var(--border); margin: 8px 0 14px 0; }
    .wp-empty .b { font-size: 2rem; } .wp-empty .h { font-weight: 800; font-size: 1.1rem; margin-top: 4px; color: var(--text-strong); } .wp-empty .t { color: var(--muted); font-size: 0.85rem; margin-top: 4px; }
    .st-key-wall_form [data-baseweb="input"], .st-key-wall_form [data-baseweb="base-input"] { border-radius: 999px !important; border: 1px solid var(--border) !important; background: var(--surface) !important; }
    .st-key-wall_form input { padding-left: 1rem !important; }
    .st-key-wall_form button { border-radius: 999px !important; min-height: 2.4rem !important; font-weight: 700 !important; }
    .st-key-wall_dl button { border-radius: 999px !important; background: var(--surface) !important; border: 1px solid var(--border) !important; min-height: 2.4rem !important; }
    .st-key-wall_dl button p { color: var(--muted) !important; font-weight: 700 !important; font-size: 0.85rem !important; }
    .wp-medal { background: linear-gradient(90deg, #facc15, #f59e0b); color: #1c1400; font-weight: 900; font-size: 1.15rem; border-radius: 10px; padding: 8px 12px; margin: 6px 0; }
    .wp-medal span { font-weight: 700; font-size: 0.9rem; opacity: 0.85; margin-left: 6px; }
    .wp-age { font-size: 1rem; font-weight: 600; color: var(--muted); margin-left: 6px; }
    .wp-prog { color: var(--text-soft); font-size: 0.95rem; margin: 2px 0 6px 0; }
    .wp-sess { font-size: 0.8rem; text-transform: uppercase; letter-spacing: 0.5px; font-weight: 800; color: var(--muted); margin: 12px 0 4px 0; }
    .wp-row { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 6px 10px; padding: 10px 12px; margin-bottom: 8px; border: 1px solid var(--border); border-left: 6px solid var(--info); border-radius: 10px; background: var(--chip-bg); }
    .wp-row.fin { border-left-color: var(--success); opacity: 0.8; }
    .wp-row.dq { border-left-color: var(--danger); }
    .wp-row.wd { border-left-color: var(--muted); }
    .wp-row.next { border-color: var(--accent); border-left: 8px solid var(--accent); box-shadow: 0 2px 6px var(--shadow); }
    .wp-main { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
    .wp-evno { font-size: 0.8rem; font-weight: 700; color: var(--muted); }
    .wp-evt { font-size: 1.25rem; font-weight: 800; color: var(--text-strong); }
    .wp-hl { font-size: 1.1rem; font-weight: 800; color: var(--text-strong); }
    .wp-side { display: flex; flex-direction: column; align-items: flex-end; gap: 4px; }
    .wp-entry { font-size: 0.8rem; color: var(--muted); }
    .wp-pill { display: inline-block; padding: 3px 10px; border-radius: 999px; border: 1px solid var(--border); background: var(--surface); color: var(--text-soft); font-size: 0.9rem; font-weight: 700; }
    .wp-pill.done { border-color: var(--success); color: var(--success); }
    .wp-pill.dq { border-color: var(--danger); color: var(--danger); }
    .wp-pill.wd { color: var(--muted); }
    .wp-pill.next { background: var(--accent); border-color: var(--accent); color: var(--accent-ink); font-weight: 800; }
    .empty-card { background: var(--surface); border: 1px dashed var(--border); border-radius: 12px; padding: 20px 22px; margin-top: 10px; color: var(--text-soft); }
    .empty-title { font-size: 1.2rem; font-weight: 800; color: var(--text-strong); margin-bottom: 6px; }
    .empty-card ol { margin: 8px 0 8px 18px; padding: 0; }
    .empty-card li { margin-bottom: 4px; }

    /* --- MOBILE: keep key rows on one line and make tap targets finger-sized --- */
    @media (max-width: 768px) {
        .rc-ent { display: block; }
        .rc-ent .rc-dot { display: none; }
        /* Rows that must stay side by side on a phone (columns normally stack) */
        .st-key-search_row div[data-testid="stHorizontalBlock"],
        .st-key-hv_heats div[data-testid="stHorizontalBlock"],
        .st-key-hv_events div[data-testid="stHorizontalBlock"],
        .st-key-tm_nav div[data-testid="stHorizontalBlock"],
        .st-key-search_panel div[data-testid="stHorizontalBlock"],
        .st-key-nav_row div[data-testid="stHorizontalBlock"],
        .st-key-ci_grid div[data-testid="stHorizontalBlock"],
        .st-key-co_grid div[data-testid="stHorizontalBlock"],
        [class*="st-key-heat_grid_"] div[data-testid="stHorizontalBlock"],
        .st-key-ov_tools div[data-testid="stHorizontalBlock"],
        .st-key-wall_form div[data-testid="stHorizontalBlock"],
        .st-key-notes_grid div[data-testid="stHorizontalBlock"],
        .st-key-tm_pills div[data-testid="stHorizontalBlock"],
        .st-key-here_grid div[data-testid="stHorizontalBlock"],
        .st-key-away_grid div[data-testid="stHorizontalBlock"],
        .st-key-action_row div[data-testid="stHorizontalBlock"] { flex-direction: row !important; flex-wrap: nowrap !important; gap: 8px !important; align-items: flex-end !important; }
        .st-key-search_row div[data-testid="stHorizontalBlock"] { align-items: center !important; }
        .st-key-search_row div[data-testid="stHorizontalBlock"] > div,
        .st-key-hv_heats div[data-testid="stHorizontalBlock"] > div,
        .st-key-hv_events div[data-testid="stHorizontalBlock"] > div,
        .st-key-tm_nav div[data-testid="stHorizontalBlock"] > div,
        .st-key-search_panel div[data-testid="stHorizontalBlock"] > div,
        .st-key-nav_row div[data-testid="stHorizontalBlock"] > div,
        .st-key-ci_grid div[data-testid="stHorizontalBlock"] > div,
        .st-key-co_grid div[data-testid="stHorizontalBlock"] > div,
        [class*="st-key-heat_grid_"] div[data-testid="stHorizontalBlock"] > div,
        .st-key-ov_tools div[data-testid="stHorizontalBlock"] > div,
        .st-key-wall_form div[data-testid="stHorizontalBlock"] > div,
        .st-key-notes_grid div[data-testid="stHorizontalBlock"] > div,
        .st-key-tm_pills div[data-testid="stHorizontalBlock"] > div,
        .st-key-here_grid div[data-testid="stHorizontalBlock"] > div,
        .st-key-away_grid div[data-testid="stHorizontalBlock"] > div,
        .st-key-action_row div[data-testid="stHorizontalBlock"] > div { min-width: 0 !important; width: auto !important; flex: 1 1 0 !important; }
        .st-key-ov_tools div[data-testid="stHorizontalBlock"] > div:nth-child(3) { flex: 0 0 56px !important; width: 56px !important; }
        .st-key-hv_events div[data-testid="stHorizontalBlock"] > div:nth-child(1), .st-key-hv_events div[data-testid="stHorizontalBlock"] > div:nth-child(3) { flex: 0 0 52px !important; width: 52px !important; }
        .st-key-hv_events div[data-testid="stHorizontalBlock"] { align-items: center !important; }
        .st-key-tm_nav button { padding-left: 4px !important; padding-right: 4px !important; }
        .st-key-tm_nav button { min-height: 52px !important; }
        .st-key-tm_nav button p { font-size: 0.74rem !important; line-height: 1.15 !important; white-space: normal !important; margin: 0 !important; }
        .st-key-tm_nav button [data-testid="stMarkdownContainer"] { display: flex !important; flex-direction: column !important; align-items: center !important; gap: 2px !important; }
        .st-key-tm_nav button [data-testid="stMarkdownContainer"] p:first-child { font-size: 1.15rem !important; }   /* the icon sits above the words */
        .st-key-search_row div[data-testid="stHorizontalBlock"] > div:nth-child(1) { flex: 1 1 0 !important; }
        .st-key-search_row div[data-testid="stHorizontalBlock"] > div:nth-child(2) { flex: 0 0 112px !important; width: 112px !important; }
        .rc-act { display: none; }
        .rc-av { flex: 0 0 34px; width: 34px; height: 34px; font-size: 0.85rem; }
        .rc-card { padding: 8px 10px; gap: 8px; }
        /* Summary tiles: two per row on a phone */
        [class*="st-key-tilegrid_"] div[data-testid="stHorizontalBlock"] { flex-direction: row !important; flex-wrap: wrap !important; gap: 8px !important; }
        [class*="st-key-tilegrid_"] div[data-testid="stHorizontalBlock"] > div { flex: 0 0 calc(50% - 4px) !important; width: calc(50% - 4px) !important; min-width: 0 !important; }
        /* Slimmer header on phones so the Logger fits without scrolling */
        .app-header { padding: 8px 14px; margin-top: 0; margin-bottom: 8px; border-radius: 10px; border-bottom-width: 3px; }
        .app-header .view-title { font-size: 0.95rem; }
        .app-header .meet-name { font-size: 0.85rem; }
        .app-header .sync-status { margin-top: 0; font-size: 0.7rem; }
        /* Quick-note buttons: two per row */
        .st-key-notes_grid div[data-testid="stHorizontalBlock"] { flex-direction: row !important; flex-wrap: nowrap !important; gap: 8px !important; }
        .st-key-notes_grid div[data-testid="stHorizontalBlock"] > div { min-width: 0 !important; width: auto !important; flex: 1 1 0 !important; }
        /* Bigger tap targets */
        .stButton > button { min-height: 46px; }
        div[data-testid="stCheckbox"] label { min-height: 44px; align-items: center; }
    }

    /* Printing the Wall Planner: hide the app chrome, keep each swimmer card on one page */
    @media print {
        section[data-testid="stSidebar"], header[data-testid="stHeader"], div[data-testid="stToolbar"], .app-header,
        .st-key-search_row, .st-key-search_panel { display: none !important; }
        div[data-testid="stVerticalBlockBorderWrapper"] { break-inside: avoid; page-break-inside: avoid; }
        .block-container { padding: 0 !important; }
    }
</style>
"""
st.markdown(_CSS, unsafe_allow_html=True)

if "gala_df" not in st.session_state: st.session_state["gala_df"] = pd.DataFrame()
if "target_df" not in st.session_state: st.session_state["target_df"] = pd.DataFrame()
if "meet_name" not in st.session_state: st.session_state["meet_name"] = "Swim Gala Live"
if "redraw_counter" not in st.session_state: st.session_state["redraw_counter"] = 0
if "room_pin" not in st.session_state: st.session_state["room_pin"] = None
if "last_url" not in st.session_state: st.session_state["last_url"] = ""
if "active_race_key" not in st.session_state: st.session_state["active_race_key"] = None

# The hub with no club room open: only the screens that work for the whole gala (Gala Summary, Medal Table) are offered; the club-room screens
# (Logger, Coach Overview, TM, Official Results, Team Summary) appear once a room is joined (add ?old=1 to the address to show them all)
_hub_noroom = bool((not TM_MODE) and (not COACH_MODE) and not st.session_state.get("room_pin") and st.query_params.get("old") != "1")
# Until a main gala room has been created (or picked) the hub offers nothing but the main gala box; the buttons come back once it exists
_hub_nogala = bool(_hub_noroom and not str(st.session_state.get("_gala_open_pin") or "").strip())
if _hub_noroom and not _hub_nogala: st.session_state["meet_name"] = st.session_state.get("_gala_open_name") or "Swim Gala Live"   # the header names the gala, not the last team looked at
st.sidebar.title("Navigation")
_TM_SUBS = (VIEW_ROLL, VIEW_TM, VIEW_WALL)
if "nav_selection" not in st.session_state:
    _first_view = VIEW_SLUGS.get(_qp_view, VIEW_LOGGER)
    st.session_state["nav_selection"] = VIEW_TMGRP if _first_view in _TM_SUBS else _first_view
    st.session_state["tm_sub"] = _first_view if _first_view in _TM_SUBS else VIEW_ROLL
# Before the start lists arrive (no heats yet) the only useful screen is the TM roll call, so it is the only one offered
_gd_nav = st.session_state.get("gala_df")
_pre_nav = bool(_gd_nav is not None and not _gd_nav.empty and "Heat" in _gd_nav.columns and pd.to_numeric(_gd_nav["Heat"], errors="coerce").isna().all())
_nav_views = ([] if _hub_nogala else [VIEW_SUMMARY, VIEW_GALA, VIEW_MEDALS]) if _hub_noroom else [VIEW_LOGGER, VIEW_OVERVIEW] if COACH_MODE else [VIEW_TMGRP] if _pre_nav else [VIEW_TMGRP] if TM_MODE else [VIEW_LOGGER, VIEW_OVERVIEW, VIEW_TMGRP, VIEW_OFFICIAL, VIEW_SUMMARY, VIEW_GALA, VIEW_MEDALS]
_tm_subs_ok = (VIEW_ROLL, VIEW_TM) if _pre_nav else _TM_SUBS   # pages the TM button row may offer
if st.session_state.get("nav_selection") not in _nav_views: st.session_state["nav_selection"] = (_nav_views[0] if _nav_views else VIEW_GALA) if _hub_noroom else VIEW_LOGGER if COACH_MODE else VIEW_TMGRP if (_pre_nav or TM_MODE) else VIEW_LOGGER
if st.session_state.get("tm_sub") not in _tm_subs_ok: st.session_state["tm_sub"] = VIEW_ROLL
def _pick_view(v): st.session_state["nav_selection"] = v
# Team manager app with a room joined: no sidebar at all. The view buttons sit at the top of the page and a small gear menu holds
# Refresh / Heats & lanes / Disconnect. Before joining, the sidebar still holds the PIN box. Add ?sidebar=1 to the address to get it back.
_tm_menu = bool(TM_MODE and st.session_state.get("room_pin") and st.query_params.get("sidebar") != "1")
if not _tm_menu and _nav_views:
    st.sidebar.caption("Select view")
    with st.sidebar.container(key="nav_buttons"):   # big full-width buttons, the chosen view is the highlighted one
        for _i, _v in enumerate(_nav_views):
            st.button(_v, key=f"nav_btn_{_i}", on_click=_pick_view, args=(_v,), use_container_width=True, type="primary" if st.session_state["nav_selection"] == _v else "secondary")
_nav_pick = st.session_state["nav_selection"]
page_selection = st.session_state["tm_sub"] if _nav_pick == VIEW_TMGRP else _nav_pick   # the page actually shown

# Keep the address bar in step with the chosen view so any screen can be saved as a link
_view_slug = next((k for k, v in VIEW_SLUGS.items() if v == page_selection), "logger")
def _view_slug_of(v): return next((k for k, vv in VIEW_SLUGS.items() if vv == v), "view")
if st.query_params.get("view") != _view_slug:
    st.query_params["view"] = _view_slug

# Logger-only "Jump to event" control is filled in further down; reserving its spot keeps it at the top of the sidebar
jump_slot = st.sidebar.container()

if "search_query" not in st.session_state:
    st.session_state["search_query"] = ""

def clear_search():
    st.session_state["search_query"] = ""

# The search bar opens under the header (not a pop-up that can cover the screen). "search_box" is only the text being typed;
# "search_query" is the active filter that every view reads, so closing the bar never loses it.
def toggle_search():
    st.session_state["search_open"] = not st.session_state.get("search_open", False)
    st.session_state["search_box"] = st.session_state.get("search_query", "")

def apply_search():
    st.session_state["search_query"] = str(st.session_state.get("search_box", "") or "").strip()
    st.session_state["search_open"] = False

def clear_and_close_search():
    st.session_state["search_query"] = ""
    st.session_state["search_box"] = ""
    st.session_state["search_open"] = False

def keyed_container(name):
    """A container that gets a CSS class (.st-key-<name>) so the mobile row rules can target it.
    On older Streamlit versions without container keys it simply falls back to a plain container."""
    try: return st.container(key=name)
    except TypeError: return st.container()

def _search_names():
    """Every swimmer in the room, A to Z, for the search drop-down."""
    g = st.session_state.get("gala_df")
    if g is None or g.empty or "Swimmer" not in g.columns: return []
    return sorted(g["Swimmer"].dropna().astype(str).unique(), key=str.lower)

def _on_pick_swimmer():
    st.session_state["search_query"] = str(st.session_state.get("search_pick") or "")

def _on_type_search():
    st.session_state["search_query"] = str(st.session_state.get("search_text") or "").strip()

def search_row():
    """Top row of every view: a full-width search bar, with the view's info text (returned as a slot) underneath.
    A drop-down of the room's swimmers (tap it, pick a name, or type to narrow the list; its small x clears it).
    The Medal Table covers every club, so it keeps a plain text bar (one tap, type, Enter) that also matches club and event."""
    with keyed_container("search_row"):
        _q = st.session_state.get("search_query", "")
        if page_selection == VIEW_MEDALS:
            if st.session_state.get("search_text") != _q: st.session_state["search_text"] = _q
            st.text_input("Search", key="search_text", placeholder="🔍 Search a swimmer, club or event", on_change=_on_type_search, label_visibility="collapsed")
        else:
            _names = _search_names()
            _want = _q if _q in _names else None
            if st.session_state.get("search_pick") != _want: st.session_state["search_pick"] = _want
            st.selectbox("Search for a swimmer", _names, index=None, placeholder="🔍 Search for a swimmer", key="search_pick", on_change=_on_pick_swimmer, label_visibility="collapsed")
        slot = st.empty()
    return slot

def render_empty_state():
    q = st.session_state.get("search_query", "")
    if q and not st.session_state["gala_df"].empty:
        st.warning(f"No swimmers found matching '{q}'.")
        return
    if TM_MODE or COACH_MODE: return   # the team manager app already says "enter the room PIN"; the hub's setup steps do not apply
    st.markdown("""<div class="empty-card"><div class="empty-title">No gala loaded yet</div>
<div>Open the sidebar (☰ at the top left) and:</div>
<ol><li><b>Load Data Source</b> - paste a Sportsystems link, upload a PDF or paste text.</li>
<li><b>Generate New PIN</b> - this creates a room so every device stays in sync.</li>
<li><b>Share role links</b> - coaches and team managers can open straight into their own screen.</li></ol>
<div>Already have a room? Use your link, or enter the PIN under <b>Join Room</b>.</div></div>""", unsafe_allow_html=True)

def progress_label(event, done, total, extra=""):
    if total and done >= total: mark = "✅"
    elif done: mark = "⏳"
    else: mark = "🏊"
    return f"{mark} {event} · {done}/{total}{extra}"

def count_logged(series):
    s = series.fillna("").astype(str).str.strip().str.upper()
    return int((~s.isin(["", "NAN", "NONE"])).sum())

def time_check(achieved, entry, limit=0.25):
    """Returns (percent, 'faster' or 'slower') when a logged time is more than `limit` away from the entry time, else None."""
    a, e = time_to_seconds(achieved), time_to_seconds(entry)
    if a is None or not e: return None
    off = (a - e) / e
    if abs(off) <= limit: return None
    return int(abs(off) * 100), ("faster" if off < 0 else "slower")

# One-tap coaching comments in the Logger notes drawer (edit these to suit your squad)
QUICK_NOTES = ["Great swim", "Good turns", "Strong finish", "Went out too fast", "Missed fly kicks", "Breaststroke underwater phase"]

# One-tap messages for the TM "Broadcast to Parents" box (button label -> text put in the box). Edit to suit.
QUICK_BROADCASTS = {
    "⏱ Running late": "We are running about 15 minutes behind schedule.",
    "🏊 Warm-up now": "Warm-up is starting now.",
    "📋 To marshalling": "Swimmers, please make your way to marshalling when your event is called.",
    "🏆 Presentations": "Presentations are about to start.",
}

# County/Regional times are for the age the swimmer will be on 31 December of the "county cut-off year". It is a setting saved with the
# room (Load Data section > County age). Until one is saved: Sep-Dec -> next year, Jan-Aug -> this year.
def default_cutoff_year():
    t = date.today()
    return t.year + 1 if t.month >= 9 else t.year

def county_cutoff_year():
    """The saved cut-off year for the connected room (read once per room, then kept in the session)."""
    pin = st.session_state.get("room_pin")
    if st.session_state.get("_cut_key") != pin:
        val = None
        if pin:
            try:
                res = supabase.table("room_settings").select("county_cutoff_year").eq("room_pin", str(pin)).execute()
                if res.data and res.data[0].get("county_cutoff_year"): val = int(res.data[0]["county_cutoff_year"])
            except Exception: pass
        st.session_state["_cut_val"], st.session_state["_cut_key"] = val, pin
    return st.session_state.get("_cut_val") or default_cutoff_year()

# Regional times are LONG course (50m) and Regionals accept 25m times converted to 50m. A room swum in a 25m pool therefore has its swim
# times converted before they are compared with the Regional time (County is left as it is). Room setting "Pool length"; no setting = 50m
# (no conversion, as before). Conversion = Swim England / British Swimming Equivalent Time Algorithm: T50 = (T25 + sqrt(T25^2 + 4NF)) / 2,
# N = 2 (distance/100)^2, F = turn factor per event, rounded to 0.1s.
_TURN_FACTORS = {("free", 50): 42.245, ("free", 100): 42.245, ("free", 200): 43.786, ("free", 400): 44.233, ("free", 800): 45.525, ("free", 1500): 46.221,
                 ("breast", 50): 63.616, ("breast", 100): 63.616, ("breast", 200): 66.598,
                 ("fly", 50): 38.269, ("fly", 100): 38.269, ("fly", 200): 39.76,
                 ("back", 50): 40.5, ("back", 100): 40.5, ("back", 200): 41.98,
                 ("im", 200): 49.7, ("im", 400): 55.366}

def room_pool_saved():
    """'25' / '50' if the room has one on record, else None (read once per room). Order: the Pool length setting (room_settings.pool_length),
    then the pool length chosen when the Gala Summary was built for this room."""
    pin = st.session_state.get("room_pin")
    if st.session_state.get("_pool_key") != pin:
        val = None
        if pin:
            try:
                res = supabase.table("room_settings").select("pool_length").eq("room_pin", str(pin)).execute()
                if res.data and str(res.data[0].get("pool_length") or "") in ("25", "50"): val = str(res.data[0]["pool_length"])
            except Exception: pass
            if val is None:
                try:
                    _gsum = load_gala_summary(pin)
                    if _gsum and str(_gsum[2]) in ("25m", "50m"): val = str(_gsum[2])[:2]
                except Exception: pass
        st.session_state["_pool_val"], st.session_state["_pool_key"] = val, pin
    return st.session_state.get("_pool_val")

def room_pool_length():
    """'25' or '50' for the connected room. Nothing on record = '50' (no conversion, as before)."""
    return room_pool_saved() or "50"

def sc_to_lc(sec, event_str):
    """25m time (seconds) -> 50m equivalent for an event like '100m Free' or a full event name. None if there is no factor (e.g. 100m IM)."""
    std = extract_standard_event(event_str) or ""
    m = re.match(r"(\d+)m\s+([A-Za-z]+)", std)
    f = _TURN_FACTORS.get((m.group(2).lower(), int(m.group(1)))) if m else None
    if sec is None or not f: return None
    n = 2 * (int(m.group(1)) / 100) ** 2
    return round((sec + (sec * sec + 4 * n * f) ** 0.5) / 2, 1)

def reg_basis(sec, row):
    """The time to compare with a REGIONAL time: converted to 50m when the room is a 25m gala (unchanged if it cannot be converted)."""
    if sec is None or room_pool_length() != "25": return sec
    conv = sc_to_lc(sec, row.get("Event", "") if hasattr(row, "get") else row)
    return conv if conv is not None else sec

def target_age(row):
    """Age used to look up County/Regional times: the age the swimmer will be on 31 Dec of the cut-off year (cut-off year minus birth year,
    the birth year being read from the accepted-entries report). Without a birth year: their age on the day."""
    try: by = row.get("Birth Year", "")
    except Exception: by = ""
    by = safe_int(by, 0) if str(by).strip() not in ("", "nan", "None") else 0
    return county_cutoff_year() - by if by > 1950 else safe_int(row.get("Age"), -1)

def target_seconds(row, target_df):
    """(county_seconds, regional_seconds) for this swimmer's event, or (None, None) when there is no matching target."""
    if target_df is None or target_df.empty: return None, None
    match = target_df[(target_df['Gender'] == extract_gender(row.get('Event', ''))) & (target_df['Age'] == target_age(row)) & (target_df['Event'].str.lower() == extract_standard_event(row.get('Event', '')).lower())]
    if match.empty: return None, None
    return time_to_seconds(match.iloc[0].get('County_Time', "")), time_to_seconds(match.iloc[0].get('Regional_Time', ""))

def short_name(name, max_first=10):
    """'Gabriel Zajac' -> 'Gabriel Z.' (long first names are trimmed so the button label stays short)"""
    parts = str(name).strip().split()
    if not parts: return "swimmer"
    first = parts[0] if len(parts[0]) <= max_first else parts[0][:max_first - 1] + "…"
    return f"{first} {parts[-1][0]}." if len(parts) > 1 else first

icon_title = "⏱ LOGGER" if page_selection == VIEW_LOGGER else "📊 OVERVIEW" if page_selection == VIEW_OVERVIEW else "📈 SUMMARY" if page_selection == VIEW_SUMMARY else "📋 RACE INFO" if page_selection == VIEW_WALL else "✅ ROLL CALL" if page_selection == VIEW_ROLL else "🏆 GALA" if page_selection == VIEW_GALA else "🏅 MEDALS" if page_selection == VIEW_MEDALS else "📥 OFFICIAL" if page_selection == VIEW_OFFICIAL else "📋 RACE GUIDE" if page_selection == VIEW_GUIDE else "🚩 MARSHALLING"
_header_slot = st.empty()
_tm_menu_slot = None
if _tm_menu:
    st.markdown("""<style>
    [data-testid="stSidebar"], [data-testid="stSidebarCollapsedControl"], [data-testid="collapsedControl"], [data-testid="stSidebarCollapseButton"] { display: none !important; }
    .st-key-tm_bar [data-testid="stHorizontalBlock"] { flex-wrap: nowrap !important; gap: 6px !important; }
    .st-key-tm_bar [data-testid="stColumn"] { min-width: 0 !important; }
    .st-key-tm_bar button { padding: 4px 6px !important; min-height: 44px !important; font-size: 0.8rem !important; white-space: normal !important; line-height: 1.15 !important; }
    </style>""", unsafe_allow_html=True)
    _tm_bar = st.container(key="tm_bar")
    with _tm_bar:
        if len(_nav_views) > 1 or _nav_views:   # (one view is still drawn as a button, so the ⚙️ menu sits beside it exactly as before)
            _tm_cols = st.columns([2] * len(_nav_views) + [1])
            for _i, _v in enumerate(_nav_views):
                _tm_cols[_i].button(_v, key=f"nav_btn_{_i}", on_click=_pick_view, args=(_v,), use_container_width=True, type="primary" if st.session_state["nav_selection"] == _v else "secondary")
        else:
            _tm_cols = st.columns([4, 1])
        _tm_menu_slot = _tm_cols[-1]

def draw_header():
    """Draw (or redraw) the top bar. Called again once a room link has been joined, so it never shows 'Offline' by mistake."""
    sync_class = "sync-live" if st.session_state["room_pin"] else "sync-offline"
    sync_text = f"🟢 Room: {st.session_state['room_pin']}" if st.session_state["room_pin"] else "⚪ Offline"
    _header_slot.markdown(f"""
<div class="app-header">
    <div class="header-left"><div class="view-title">{icon_title}</div></div>
    <div class="header-right">
        <div class="meet-name">{html_escape(str(st.session_state['meet_name']))}</div>
        <div class="sync-status {sync_class}">{sync_text}</div>
    </div>
</div>
""", unsafe_allow_html=True)
_mk_typed = str(st.session_state.get("meet_kw", "") or "").strip()
if _mk_typed and not st.session_state.get("room_pin"): st.session_state["meet_name"] = _mk_typed
draw_header()

# TM-side pages: big buttons to flip between Roll Call, Marshalling and Race Info without opening the sidebar menu
def _go_view(v): st.session_state["tm_sub"] = v
def _open_broadcast(): st.session_state["_open_bc"] = True

@st.dialog("📢 Broadcast to parents")
def broadcast_dialog():
    """Write / push / remove the live announcement every parent screen shows (moved here from the TM Marshalling page)."""
    _bpin = str(st.session_state.get("room_pin") or "")
    if not _bpin:
        st.warning("You must be connected to a live room (PIN) to broadcast."); return
    if st.session_state.get("live_broadcast_pin") != _bpin:
        st.session_state["live_broadcast_pin"] = _bpin
        st.session_state["live_broadcast"] = None
        st.session_state["live_broadcast_time"] = None
    if st.session_state.get("live_broadcast") is None:
        try:
            _bres = supabase.table("gala_settings").select("announcement").eq("room_pin", _bpin).execute()
            st.session_state["live_broadcast"] = (_bres.data[0].get("announcement") or "") if _bres.data else ""
        except Exception:
            st.session_state["live_broadcast"] = False
    _live_msg = st.session_state.get("live_broadcast")
    if _live_msg:
        _pushed_at = st.session_state.get("live_broadcast_time")
        _when = ""
        if _pushed_at:
            _mins = int((datetime.now() - _pushed_at).total_seconds() // 60)
            _when = " · pushed just now" if _mins < 1 else f" · pushed {_mins} min ago"
        st.markdown(f'<div class="live-banner"><div class="live-banner-label">📢 Parents currently see{_when}</div><div>{html_escape(str(_live_msg))}</div></div>', unsafe_allow_html=True)
    elif _live_msg == "":
        st.caption("No announcement is live for parents right now.")
    def _use_quick_broadcast(msg): st.session_state["broadcast_text"] = msg
    if st.session_state.pop("_clear_broadcast_box", False): st.session_state["broadcast_text"] = ""
    st.caption("Tap a message to fill the box, change it if you like, then push it.")
    with keyed_container("notes_grid"):
        _bcols = st.columns(2)
        for _bi, (_blabel, _bmsg) in enumerate(QUICK_BROADCASTS.items()):
            with _bcols[_bi % 2]:
                st.button(_blabel, key=f"qb_{_bi}", use_container_width=True, on_click=_use_quick_broadcast, args=(_bmsg,))
    announcement_text = st.text_area("Live Gala Update:", placeholder="e.g., Session 2 delayed by 15 mins...", key="broadcast_text")
    col1, col2 = st.columns(2)
    with col1:
        if st.button("Push Announcement", type="primary", use_container_width=True):
            try:
                supabase.table("gala_settings").upsert({"room_pin": _bpin, "announcement": announcement_text}).execute()
                st.session_state["live_broadcast"] = announcement_text
                st.session_state["live_broadcast_time"] = datetime.now()
                st.toast("Announcement pushed to all parent devices ✓")
                st.rerun()
            except Exception as e:
                if "Rerun" in type(e).__name__: raise
                st.error(f"Failed to push announcement: {e}")
    with col2:
        if st.button("Remove Broadcast", use_container_width=True):
            try:
                supabase.table("gala_settings").upsert({"room_pin": _bpin, "announcement": ""}).execute()
                st.session_state["_clear_broadcast_box"] = True   # box is emptied on the next run, before it is drawn
                st.session_state["live_broadcast"] = ""
                st.session_state["live_broadcast_time"] = None
                st.toast("Broadcast removed from parent screens ✓")
                st.rerun()
            except Exception as e:
                if "Rerun" in type(e).__name__: raise
                st.error(f"Failed to clear announcement: {e}")

if page_selection in (VIEW_ROLL, VIEW_TM, VIEW_WALL):
    _tmv = [(v, lbl) for v, lbl in ((VIEW_ROLL, "✅\n\nRoll Call"), (VIEW_TM, "🚩\n\nMarshalling"), (VIEW_WALL, "📋\n\nRace Info")) if v in _tm_subs_ok]
    if len(_tmv) > 1:
        with keyed_container("tm_nav"):
            for _tc, (_tv, _tl) in zip(st.columns(len(_tmv) + 1), _tmv + [(None, "📢\n\nBroadcast")]):
                if _tv is None:
                    _tc.button(_tl, key="tmnav_broadcast", use_container_width=True, on_click=_open_broadcast)
                else:
                    _tc.button(_tl, key="tmnav_" + _view_slug_of(_tv), type="primary" if _tv == page_selection else "secondary", use_container_width=True, on_click=_go_view, args=(_tv,))
        if st.session_state.pop("_open_bc", False): broadcast_dialog()

search_info_slot = st.empty() if ((page_selection == VIEW_WALL and not st.session_state.get("search_query")) or page_selection == VIEW_GALA) else search_row()

def safe_int(val, default=0):
    try: return int(float(val))
    except: return default

def safe_str(val, default=""):
    if pd.isna(val): return default
    return str(val).strip()

def safe_bool(val):
    if pd.isna(val): return False
    return bool(val)

def extract_gender(event_str):
    e_lower = str(event_str).lower()
    return 'F' if 'female' in e_lower or 'girl' in e_lower or 'women' in e_lower else 'M'

def extract_standard_event(event_str):
    m = re.search(r'(\d+m\s+[A-Za-z]+(?:\s+IM)?)', str(event_str), re.IGNORECASE)
    if m: 
        val = m.group(1).title()
        val = re.sub(r'Breast\w*', 'Breast', val, flags=re.IGNORECASE)
        val = re.sub(r'Back\w*', 'Back', val, flags=re.IGNORECASE)
        val = re.sub(r'Fly\w*|Butterfly\w*', 'Fly', val, flags=re.IGNORECASE)
        val = re.sub(r'Free\w*|Freestyle\w*', 'Free', val, flags=re.IGNORECASE)
        val = val.replace('Ind. Medley', 'IM').replace('Ind Medley', 'IM')
        return val.replace('M ', 'm ').replace(' Im', ' IM').strip()
    return ""

def get_unique_pin():
    """Pick a 5-digit PIN that no room uses yet. Each candidate is checked directly in the database, so it stays
    correct however many galas are stored. Returns None if the check could not be done (never guesses)."""
    for _ in range(20):
        candidate = str(random.randint(10000, 99999))
        try:
            res = supabase.table("live_gala_data").select("id").eq("room_pin", candidate).limit(1).execute()
        except Exception:
            return None
        if not res.data:
            return candidate
    return None

# --- THE MAIN GALA IS A ROOM: every club's swims for the whole gala live in live_gala_data, like a club room, with the club and the event
# number filled in (a club room leaves them blank). These two functions translate between a "guide row" {event_no, event, session, heat, lane,
# swimmer, club, age, entry_time, result_time, placing} and a live_gala_data row, so everything that reads or writes the gala shares one shape.
MAIN_ROOM_COLS = "id,room_pin,event_no,event,session,heat,lane,swimmer,club,age,entry_time,achieved_time,official_placement"

def guide_to_db(r, pin):
    h, ln = r.get("heat"), r.get("lane")
    return {"room_pin": str(pin), "gala_url": "", "event_no": int(r["event_no"]), "event": safe_str(r.get("event")), "session": safe_int(r.get("session"), 1),
            "heat": "" if h is None else str(h), "lane": safe_int(ln, 0) if ln is not None else 0, "swimmer": safe_str(r.get("swimmer")), "club": safe_str(r.get("club")),
            "age": safe_str(r.get("age")), "entry_time": safe_str(r.get("entry_time")), "achieved_time": safe_str(r.get("result_time")), "coach_notes": "",
            "checked_in": False, "checked_out": False, "seen_coach": False, "in_marshalling": False, "official_placement": safe_str(r.get("placing"))}

def db_to_guide(r):
    h = str(r.get("heat") or "").strip()
    hv = int(h) if h.isdigit() and int(h) > 0 else None
    return {"id": r.get("id"), "event_no": r.get("event_no"), "event": r.get("event"), "session": r.get("session"), "heat": hv,
            "lane": (r.get("lane") or None) if hv is not None else None, "swimmer": r.get("swimmer"), "club": r.get("club"), "age": r.get("age"),
            "entry_time": r.get("entry_time"), "result_time": r.get("achieved_time") or None, "placing": r.get("official_placement") or None, "age_group": r.get("age_group") or None}

def fetch_main_room(sb, pin, cols="*"):
    """(guide-shaped rows, {id: full database row}) of the main gala room, every club. Pages through it 1000 rows at a time."""
    full, start = [], 0
    while True:
        r = sb.table("live_gala_data").select(cols).eq("room_pin", str(pin)).neq("club", "").order("id").range(start, start + 999).execute().data or []
        full.extend(r)
        if len(r) < 1000: break
        start += 1000
    return [db_to_guide(x) for x in full], {x["id"]: x for x in full if "id" in x}

def main_room_change_rows(changes, full_by_id):
    """Rows to write back for results found by plan_guide_results ({id, result_time, placing}): the whole existing row with the time and placing replaced."""
    return [dict(full_by_id[c["id"]], achieved_time=c.get("result_time") or "", official_placement=c.get("placing") or "", **({"age_group": c["age_group"]} if "age_group" in c else {})) for c in changes if c["id"] in full_by_id]

def publish_race_guide(pin, rows, replace_all=True):
    """Publish these rows as the main gala room. replace_all=True swaps the whole gala; False only replaces the events in rows,
    so a heat sheet that covers one session does not wipe the others. Returns (ok, message)."""
    try:
        _ex = supabase.table("live_gala_data").select("id,club").eq("room_pin", str(pin)).limit(1).execute().data or []
        if _ex and not str(_ex[0].get("club") or "").strip():
            return False, f"Not published: PIN {pin} is a club room, not a main gala. Leave the Guide PIN empty to make a new gala."
        if replace_all: supabase.table("live_gala_data").delete().eq("room_pin", str(pin)).execute()
        else:
            _evs = sorted({int(r["event_no"]) for r in rows})
            for i in range(0, len(_evs), 50): supabase.table("live_gala_data").delete().eq("room_pin", str(pin)).in_("event_no", _evs[i:i+50]).execute()
        recs = [guide_to_db(r, pin) for r in rows]
        for i in range(0, len(recs), 200): supabase.table("live_gala_data").insert(recs[i:i+200]).execute()
        return True, f"Main gala room published: {len(recs)} swims in {len({r['event_no'] for r in rows})} events."
    except Exception as e:
        return False, f"Not published: {e}. Check that the club and event_no columns have been added to live_gala_data in Supabase."

def entries_programme_rows(lines):
    """Every club's swims from an ENTRIES list (accepted entries, confirmation of entry, team entries), as race guide rows. These lists
    have no heats or lanes yet (heat/lane None), so the guide shows them as entries until the heat sheet is published."""
    if is_confirmation_entries(lines): clubs, fn = list(hytek_clubs(lines)), (lambda c: parse_confirmation_lines(lines, c))
    elif is_hytek_entries(lines): clubs, fn = list(hytek_clubs(lines)), (lambda c: parse_hytek_entry_lines(lines, c))
    elif is_snowpen_entries(lines): clubs, fn = list(snowpen_clubs(lines)), (lambda c: parse_snowpen_lines(lines, c, exact=True))
    elif any(ACC_SW.match(l.strip()) for l in lines[:600]): clubs, fn = list(acc_clubs(lines)), (lambda c: parse_acceptance_lines(lines, c, exact=True))   # Sportsystems accepted-entries list
    else: return []
    keep_note = st.session_state.get("_import_note")
    rows = []
    for c in clubs:
        for e in fn(c):
            en = _evt_no(e.get("Event"))
            if en == -1: continue
            h = str(e.get("Heat", "") or "").strip()
            has_heat = h.isdigit() and int(h) > 0
            rows.append({"event_no": en, "event": e.get("Event"), "session": safe_int(e.get("Session"), 1), "heat": int(h) if has_heat else None,
                         "lane": (safe_int(e.get("Lane"), 0) or None) if has_heat else None, "swimmer": e.get("Swimmer"), "club": c,
                         "age": safe_str(e.get("Age")), "entry_time": safe_str(e.get("Entry Time"))})
    if keep_note is None: st.session_state.pop("_import_note", None)
    else: st.session_state["_import_note"] = keep_note
    return rows

def _rg_stash_entries(lines):
    """Called by the entries readers: remember every club's swims so the room's race guide (and so every club's team manager) has them."""
    if st.session_state.get("_rg_inner"): return
    st.session_state["_rg_inner"] = True
    try: rows = entries_programme_rows(lines)
    except Exception: rows = []
    finally: st.session_state["_rg_inner"] = False
    if rows:
        d = st.session_state.get("_rg_pending") or {}
        for r in rows: d[(r["event_no"], r["heat"], r["lane"], r["swimmer"] if r["heat"] is None else "", r["club"] if r["heat"] is None else "")] = r
        st.session_state["_rg_pending"] = d

def _rg_reset():
    st.session_state.pop("_rg_pending", None)
    st.session_state.pop("_link_heat_lines", None)

def _rg_stash(lines):
    """Remember the whole-meet programme of a Hy-Tek heat sheet that is being loaded, so the race guide is published when the room is made or updated."""
    try: rows = hytek_programme_rows(lines, st.session_state.get("session_starts", ""))
    except Exception: return
    if rows:
        d = st.session_state.get("_rg_pending") or {}
        for r in rows: d[(r["event_no"], r["heat"], r["lane"], r["swimmer"] if r["heat"] is None else "", r["club"] if r["heat"] is None else "")] = r
        st.session_state["_rg_pending"] = d

def _rg_publish_pending(pin):
    """Publish the remembered heat sheet as this room's race guide. Returns a short sentence for the user ('' if there was nothing to publish)."""
    st.session_state.pop("_rg_pending", None)
    return ""   # the gala for every club is made in the Main gala room box now; a club room no longer publishes a guide of its own

def _evt_no(event):
    m = re.search(r'Event\s+(\d+)', str(event), re.IGNORECASE)
    return int(m.group(1)) if m else -1

def clean_import(entries):
    """Turn parsed rows into the gala table. The same swim can be read from more than one page of the meet site (e.g. a start
    list and a heat sheet whose event titles differ slightly). A swim is identified by event number + heat + lane + swimmer;
    only one row is kept, preferring the one that has an entry time, and each event keeps a single name."""
    df = pd.DataFrame(entries)
    if df.empty: return df
    df["_en"] = df["Event"].map(_evt_no)
    df["_has_time"] = (df["Entry Time"].astype(str).str.strip().str.upper() != "N/A")
    df = df.sort_values("_has_time", ascending=False, kind="stable")
    df = df.drop_duplicates(subset=["Session", "Swimmer", "_en", "Heat", "Lane"])
    first_name = {}
    for en, ev in zip(df["_en"], df["Event"]): first_name.setdefault(en, ev)
    df["Event"] = [first_name.get(en, ev) if en != -1 else ev for en, ev in zip(df["_en"], df["Event"])]
    return df.drop(columns=["_en", "_has_time"]).reset_index(drop=True)

def merge_same_swim_events(df):
    """Some meets list the same race under two event numbers (e.g. the fastest eight of event 101 are repeated as event 111, with
    the same entry times). The swimmer swims once, so keep only the lowest event number. A swim is treated as the same only when
    session, swimmer, gender, distance + stroke AND the entry time are identical (swims with no entry time are never merged).
    Returns (table, [(kept event, left-out event, number of swims)])."""
    if df is None or df.empty: return df, []
    d = df.copy()
    d["_en"] = d["Event"].map(_evt_no)
    d["_std"] = d["Event"].map(lambda e: (extract_standard_event(e) or "").lower())
    d["_g"] = d["Event"].map(extract_gender)
    et = d["Entry Time"].astype(str).str.strip().str.upper()
    elig = (d["_en"] != -1) & (d["_std"] != "") & (~et.isin(["N/A", "", "NT", "S/T", "NONE", "NAN"]))
    d["_k"] = list(zip(d["Session"], d["Swimmer"].astype(str).str.lower(), d["_std"], d["_g"], et))
    d["_min"] = d[elig].groupby("_k")["_en"].transform("min")
    drop = elig & (d["_en"] > d["_min"])
    pairs = {}
    for kept, gone in zip(d.loc[drop, "_min"], d.loc[drop, "_en"]): pairs[(int(kept), int(gone))] = pairs.get((int(kept), int(gone)), 0) + 1
    out = d.loc[~drop].drop(columns=["_en", "_std", "_g", "_k", "_min"]).reset_index(drop=True)
    return out, [(k, g, n) for (k, g), n in sorted(pairs.items(), key=lambda x: (x[0][1], x[0][0]))]

def save_room_club(pin, club):
    """Remember the club keyword with the room so later sessions and results default to it. Needs the optional
    gala_settings.club_keyword column; without it this quietly does nothing (the club is then only remembered while the page stays open)."""
    if not club or not str(club).strip(): return
    try:
        _ex = supabase.table("gala_settings").select("room_pin").eq("room_pin", str(pin)).execute()
        if _ex.data: supabase.table("gala_settings").update({"club_keyword": str(club).strip()}).eq("room_pin", str(pin)).execute()
        else: supabase.table("gala_settings").insert({"room_pin": str(pin), "announcement": "", "club_keyword": str(club).strip()}).execute()
    except Exception: pass

def save_room_meet(pin, meet):
    """Remember the gala's name with the room so every device shows it. Needs the optional gala_settings.meet_name column;
    without it this quietly does nothing (the name is then only shown on the device that loaded the gala)."""
    if not meet or not str(meet).strip() or str(meet).strip() == "Swim Gala Live": return False
    try:
        _ex = supabase.table("gala_settings").select("room_pin").eq("room_pin", str(pin)).execute()
        if _ex.data: supabase.table("gala_settings").update({"meet_name": str(meet).strip()}).eq("room_pin", str(pin)).execute()
        else: supabase.table("gala_settings").insert({"room_pin": str(pin), "announcement": "", "meet_name": str(meet).strip()}).execute()
        return True
    except Exception:
        return False

def load_room_meet(pin):
    try:
        r = supabase.table("gala_settings").select("meet_name").eq("room_pin", str(pin)).execute()
        if r.data and r.data[0].get("meet_name"): return str(r.data[0]["meet_name"]).strip()
    except Exception: pass
    return ""

def save_gala_summary(pin, rows, host, course):
    """Keep the last Gala Summary read with the room (just the swims read; the totals are worked out again on load).
    Needs the optional gala_settings.gala_summary column; without it this quietly returns False."""
    import json
    try:
        payload = json.dumps({"cols": list(rows.columns), "rows": rows.values.tolist(), "host": str(host or ""), "course": str(course), "built": datetime.now(timezone.utc).strftime("%d %b %Y %H:%M UTC")}, separators=(",", ":"))
        _ex = supabase.table("gala_settings").select("room_pin").eq("room_pin", str(pin)).execute()
        if _ex.data: supabase.table("gala_settings").update({"gala_summary": payload}).eq("room_pin", str(pin)).execute()
        else: supabase.table("gala_settings").insert({"room_pin": str(pin), "announcement": "", "gala_summary": payload}).execute()
        return True
    except Exception:
        return False

def load_gala_summary(pin):
    import json
    try:
        r = supabase.table("gala_settings").select("gala_summary").eq("room_pin", str(pin)).execute()
        if r.data and r.data[0].get("gala_summary"):
            d = json.loads(r.data[0]["gala_summary"])
            return pd.DataFrame(d["rows"], columns=d["cols"]), d.get("host", ""), d.get("course", "25m"), d.get("built", "")
    except Exception: pass
    return None

def load_room_club(pin):
    try:
        r = supabase.table("gala_settings").select("club_keyword").eq("room_pin", str(pin)).execute()
        if r.data and r.data[0].get("club_keyword"): return str(r.data[0]["club_keyword"]).strip()
    except Exception: pass
    return ""

def import_report(df):
    """Plain-language check of a freshly imported gala: (summary lines, warning lines)."""
    summary, warns = [], []
    summary.append(f"{len(df)} swims · {df['Swimmer'].nunique()} swimmers · {df['Event'].map(_evt_no).nunique()} events")
    for sess, g in df.groupby("Session"):
        summary.append(f"Session {sess}: {len(g)} swims in {g['Event'].map(_evt_no).nunique()} events")
    age_missing = int((df["Age"].astype(str).str.strip() == "").sum())
    if age_missing: warns.append(f"{age_missing} swims have no age.")
    no_entry = int((df["Entry Time"].astype(str).str.strip().str.upper().isin(["N/A", "", "NAN"])).sum())
    if no_entry: warns.append(f"{no_entry} swims have no entry time (NT is normal for a first swim).")
    dup_swims = int(df.duplicated(subset=["Swimmer", "Event"], keep=False).sum())
    if dup_swims: warns.append(f"{dup_swims} rows show the same swimmer twice in one event - the page may have been read twice.")
    no_heats = bool((df["Heat"].astype(str).str.strip() == "").all())
    if no_heats:
        summary.append("Accepted entries only: heats and lanes will arrive with the start lists.")
    else:
        lane_clash = int(df.duplicated(subset=["Event", "Heat", "Lane"], keep=False).sum())
        if lane_clash: warns.append(f"{lane_clash} rows share a lane in the same heat - check the heat numbers.")
        if df["Event"].map(_evt_no).nunique() > 1 and df["Heat"].astype(str).nunique() == 1:
            warns.append("Every swim is in the same heat - the heat headings may not have been read.")
    no_evt = int((df["Event"].map(_evt_no) == -1).sum())
    if no_evt: warns.append(f"{no_evt} swims have no recognisable event number, so their session was guessed.")
    return summary, warns

def room_records(df, pin, gala_url=""):
    """Database rows for a table of swims (used when creating a room and when adding to one)."""
    records = []
    for _, row in df.iterrows():
        records.append({
            "room_pin": pin,
            "gala_url": gala_url,
            "session": safe_int(row.get("Session"), 1),
            "swimmer": safe_str(row.get("Swimmer")),
            "age": safe_str(row.get("Age")),
            "event": safe_str(row.get("Event")),
            "heat": safe_str(row.get("Heat")),
            "lane": safe_int(row.get("Lane"), 0),
            "entry_time": safe_str(row.get("Entry Time")),
            "achieved_time": safe_str(row.get("Achieved Time")),
            "coach_notes": safe_str(row.get("Coach Notes")),
            "checked_in": safe_bool(row.get("Checked In")),
            "checked_out": safe_bool(row.get("Checked Out")),
            "seen_coach": safe_bool(row.get("Seen Coach")),
            "in_marshalling": safe_bool(row.get("In Marshalling")),
            "official_placement": ""
        })
        _by = safe_str(row.get("Birth Year")).strip() if "Birth Year" in df.columns else ""
        if _by: records[-1]["birth_year"] = _by
    return records

def create_room(df, gala_url=""):
    pin = get_unique_pin()
    if not pin:
        return None, "Couldn't confirm that a free room PIN is available (connection problem?). Nothing was uploaded - please try again."
    records = room_records(df, pin, gala_url)
    try:
        batch_size = 100
        for i in range(0, len(records), batch_size):
            supabase.table("live_gala_data").insert(records[i:i+batch_size]).execute()
        return pin, None
    except Exception as e:
        return None, str(e)

def plan_add(room_df, new_df):
    """Which swims from a new import are not in the room yet. A swimmer swims an event once, so a swim already in the room
    (same swimmer + event number) is skipped even if its heat or lane differs; existing rows are never touched.
    New rows take the room's own name for an event number. Returns (rows to add, number skipped)."""
    if new_df is None or new_df.empty: return pd.DataFrame(), 0
    key = lambda sw, ev: (str(sw).strip().lower(), _evt_no(ev) if _evt_no(ev) != -1 else str(ev).strip().lower())
    have, names = set(), {}
    if room_df is not None and not room_df.empty:
        for sw, ev in zip(room_df["Swimmer"], room_df["Event"]):
            have.add(key(sw, ev))
            if _evt_no(ev) != -1: names.setdefault(_evt_no(ev), ev)
    keep, skipped = [], 0
    for _, r in new_df.iterrows():
        if key(r["Swimmer"], r["Event"]) in have: skipped += 1; continue
        r = r.copy()
        if _evt_no(r["Event"]) != -1: r["Event"] = names.get(_evt_no(r["Event"]), r["Event"])
        keep.append(r)
    return (pd.DataFrame(keep).reset_index(drop=True) if keep else pd.DataFrame()), skipped

def _name_key(n):
    """A swimmer's name in a form that matches however it is written: 'Lucy Shore' and 'Shore, Lucy' give the same key."""
    return " ".join(sorted(re.sub(r"[^a-z\s]", " ", str(n).lower()).split()))

def room_is_prestart(df):
    """True while a room only holds accepted entries: nobody has a heat yet."""
    return bool(df is not None and not df.empty and "Heat" in df.columns and pd.to_numeric(df["Heat"], errors="coerce").isna().all())

def plan_update(room_df, new_df):
    """Fit a start list onto a room that only has accepted entries. A swimmer swims an event once, so a swim is matched by swimmer
    name + event number. Matched swims get their heat and lane (and session); nothing else in the room row changes, so attendance,
    ticks and times stay. Swims in the room that are not in the start list are left alone (withdrawn swimmers). Swims only in the
    start list are returned to be added. Returns a dict."""
    key = lambda sw, ev: (_name_key(sw), _evt_no(ev) if _evt_no(ev) != -1 else str(ev).strip().lower())
    out = {"updates": [], "to_add": pd.DataFrame(), "missing": pd.DataFrame(), "matched": 0, "no_heat": 0, "fuzzy": [], "new_swimmers": []}
    if new_df is None or new_df.empty or room_df is None or room_df.empty: return out
    rows = {}
    for _, r in room_df.iterrows(): rows.setdefault(key(r["Swimmer"], r["Event"]), r)
    seen, add = set(), []
    def _fit(r, n, h):
        out["matched"] += 1
        f = {}
        if str(r.get("Heat", "")).strip() != h: f["heat"] = h
        if safe_int(r.get("Lane"), 0) != safe_int(n.get("Lane"), 0): f["lane"] = safe_int(n.get("Lane"), 0)
        if safe_int(r.get("Session"), 1) != safe_int(n.get("Session"), 1): f["session"] = safe_int(n.get("Session"), 1)
        if f and r.get("id") is not None: out["updates"].append((r["id"], f))
    names = {}
    for ev in room_df["Event"]:
        if _evt_no(ev) != -1: names.setdefault(_evt_no(ev), ev)
    for _, n in new_df.iterrows():
        k = key(n["Swimmer"], n["Event"])
        if k in seen: continue
        seen.add(k)
        h = str(n.get("Heat", "")).strip()
        if k in rows:
            r = rows[k]
            if not h.isdigit(): out["no_heat"] += 1; continue
            _fit(r, n, h)
        else:
            n = n.copy()
            if _evt_no(n["Event"]) != -1: n["Event"] = names.get(_evt_no(n["Event"]), n["Event"])
            add.append(n)
    miss = [(k, r) for k, r in rows.items() if k not in seen]
    # A name spelt slightly differently in the start list (Jon / John, a typo): same event, nearly the same name, nobody else fits.
    # Matched to the room's swimmer so attendance stays on them; listed in the summary so it can be checked.
    import difflib
    still_add, used = [], set()
    for n in add:
        h = str(n.get("Heat", "")).strip()
        ev_no = _evt_no(n["Event"])
        best, best_r, runner = None, 0.0, 0.0
        if ev_no != -1 and h.isdigit():
            for mk, mr in miss:
                if mk in used or mk[1] != ev_no: continue
                ratio = difflib.SequenceMatcher(None, _name_key(n["Swimmer"]), mk[0]).ratio()
                if ratio > best_r: best, best_r, runner = (mk, mr), ratio, best_r
                elif ratio > runner: runner = ratio
        if best is not None and best_r >= 0.85 and best_r - runner >= 0.05:
            used.add(best[0]); _fit(best[1], n, h)
            if (str(best[1]["Swimmer"]), str(n["Swimmer"])) not in out["fuzzy"]: out["fuzzy"].append((str(best[1]["Swimmer"]), str(n["Swimmer"])))
        elif _name_key(n["Swimmer"]) in {k[0] for k in rows}: still_add.append(n)   # a swimmer we have, in an event the room lacks: add it
        elif bool(n.get("_ours", False)) and h.isdigit(): still_add.append(n)   # in our club in the start list but not on the roll call: added (late entry)
        # (a near-name from another club that fitted nobody is somebody else's swimmer: left out, never added)
    if still_add:
        out["to_add"] = pd.DataFrame(still_add).drop(columns=["_ours"], errors="ignore").reset_index(drop=True)
        _have_n = {k[0] for k in rows}
        out["new_swimmers"] = sorted({str(n["Swimmer"]) for n in still_add if _name_key(n["Swimmer"]) not in _have_n})
    miss = [r for k, r in miss if k not in used]
    if miss: out["missing"] = pd.DataFrame(miss).reset_index(drop=True)
    return out

def room_gala_url(df):
    """The link saved in the room: the first non-blank one. (The first row can be blank when the room was built from a PDF.)"""
    if df is None or df.empty or "gala_url" not in df.columns: return ""
    u = df["gala_url"].dropna().astype(str).str.strip()
    u = u[u != ""]
    return u.iloc[0] if len(u) else ""

def save_room_url(pin, url):
    """Remember the link on every row of the room that has none, so Official Results and the Gala Summary can find it later."""
    try:
        supabase.table("live_gala_data").update({"gala_url": url}).eq("room_pin", str(pin)).is_("gala_url", "null").execute()
        supabase.table("live_gala_data").update({"gala_url": url}).eq("room_pin", str(pin)).eq("gala_url", "").execute()
        return None
    except Exception as e: return str(e)

def apply_room_updates(updates):
    """Save heat/lane/session changes. Rows needing identical changes go in one call. Returns an error text or None."""
    groups = {}
    for rid, f in updates: groups.setdefault(tuple(sorted(f.items())), []).append(int(rid))
    try:
        for f, ids in groups.items():
            for i in range(0, len(ids), 100):
                chunk = ids[i:i+100]
                res = supabase.table("live_gala_data").update(dict(f)).in_("id", chunk).execute()
                if len(res.data or []) < len(chunk): return "the database did not confirm every change"
        return None
    except Exception as e:
        return str(e)

def plan_acceptance_update(room_df, new_df):
    """A newer accepted-entries list for a room that only holds accepted entries. A swim is swimmer name + event number.
    New swims are added, swims no longer on the list are returned for removal (swimmers marked withdrawn are never touched),
    and changed entry times are returned as updates. 'overlap' is the share of the room's swims still on the list: a low
    figure means this is probably the wrong list or club."""
    key = lambda sw, ev: (_name_key(sw), _evt_no(ev) if _evt_no(ev) != -1 else str(ev).strip().lower())
    out = {"to_add": pd.DataFrame(), "remove": pd.DataFrame(), "updates": [], "overlap": 1.0, "kept": 0}
    if room_df is None or room_df.empty or new_df is None or new_df.empty: return out
    rows = {}
    for _, r in room_df.iterrows(): rows.setdefault(key(r["Swimmer"], r["Event"]), r)
    seen, add = set(), []
    names = {}
    for ev in room_df["Event"]:
        if _evt_no(ev) != -1: names.setdefault(_evt_no(ev), ev)
    for _, n in new_df.iterrows():
        k = key(n["Swimmer"], n["Event"])
        if k in seen: continue
        seen.add(k)
        if k in rows:
            out["kept"] += 1
            r = rows[k]
            et = str(n.get("Entry Time", "")).strip()
            if et and et != str(r.get("Entry Time", "")).strip() and r.get("id") is not None: out["updates"].append((r["id"], {"entry_time": et}))
        else:
            n = n.copy()
            if _evt_no(n["Event"]) != -1: n["Event"] = names.get(_evt_no(n["Event"]), n["Event"])
            add.append(n)
    if add: out["to_add"] = pd.DataFrame(add).reset_index(drop=True)
    att = room_df["Attendance"].fillna("").astype(str) if "Attendance" in room_df.columns else pd.Series([""] * len(room_df), index=room_df.index)
    gone = [r for (k, r), a in zip(((key(r["Swimmer"], r["Event"]), r) for _, r in room_df.iterrows()), att) if k not in seen and a not in ("withdrawn", "noshow")]
    if gone: out["remove"] = pd.DataFrame(gone).reset_index(drop=True)
    out["overlap"] = out["kept"] / max(len(rows), 1)
    return out

def delete_room_rows(ids):
    """Remove specific swims from the room. Returns an error text or None."""
    ids = [int(i) for i in ids]
    try:
        for i in range(0, len(ids), 100):
            chunk = ids[i:i+100]
            res = supabase.table("live_gala_data").delete().in_("id", chunk).execute()
            if len(res.data or []) < len(chunk): return "the database did not confirm every removal"
        return None
    except Exception as e:
        return str(e)

def add_rows_to_room(pin, df, gala_url=""):
    """Insert new swims into an existing room. Only inserts: nothing already in the room is changed. Returns an error text or None."""
    try:
        records = room_records(df, str(pin), gala_url)
        for i in range(0, len(records), 100):
            supabase.table("live_gala_data").insert(records[i:i+100]).execute()
        return None
    except Exception as e:
        return str(e)

ROOM_COLS_RENAME = {"session": "Session", "swimmer": "Swimmer", "age": "Age", "event": "Event", "heat": "Heat", "lane": "Lane", "entry_time": "Entry Time", "achieved_time": "Achieved Time", "coach_notes": "Coach Notes", "checked_in": "Checked In", "checked_out": "Checked Out", "seen_coach": "Seen Coach", "in_marshalling": "In Marshalling", "official_placement": "Placement", "away_since": "Away Since", "attendance": "Attendance", "attendance_at": "Attendance At", "officials_told": "Officials Told", "birth_year": "Birth Year"}

def fetch_room(pin):
    flush_saves()
    try:
        response = supabase.table("live_gala_data").select("*").eq("room_pin", str(pin)).execute()
        data = response.data
        if not data: return pd.DataFrame()
        
        df = pd.DataFrame(data).rename(columns=ROOM_COLS_RENAME)
        st.session_state["_away_ok"] = "Away Since" in df.columns   # False until the away_since column exists in Supabase
        st.session_state["_att_ok"] = "Attendance" in df.columns    # False until the attendance columns exist in Supabase
        
        if "id" in df.columns:
            df = df.sort_values("id").reset_index(drop=True)
            
        return df
    except Exception as e:
        st.error(f"Failed to pull from cloud: {e}")
        return pd.DataFrame()

def fetch_gala_club(pin, club):
    """One club's swims out of the main gala room, shaped exactly like a club room's data so the club screens (Team Summary) can read it."""
    try:
        data, start = [], 0
        while True:
            r = supabase.table("live_gala_data").select("*").eq("room_pin", str(pin)).eq("club", club).order("id").range(start, start + 999).execute().data or []
            data.extend(r)
            if len(r) < 1000: break
            start += 1000
        if not data: return pd.DataFrame()
        df = pd.DataFrame(data).rename(columns=ROOM_COLS_RENAME)
        for c in ("Heat", "Lane"):   # a swim with no heat yet is stored as heat "" / lane 0
            if c in df.columns: df[c] = pd.to_numeric(df[c], errors="coerce"); df[c] = df[c].where(df[c] > 0)
        return df.sort_values("id").reset_index(drop=True)
    except Exception as e:
        st.error(f"Failed to pull the team from the gala: {e}")
        return pd.DataFrame()

_TARGET_COLS = {"gender": "Gender", "age": "Age", "event": "Event", "county_time": "County_Time", "regional_time": "Regional_Time"}

def club_key(name):
    """A club's name boiled down so 'Warrington W', 'Warrington' and 'WARRINGTON SC' all match: lower case, no punctuation, trailing single letters and SC/ASC dropped."""
    w = re.sub(r"[^a-z0-9 ]+", " ", str(name or "").lower()).split()
    while len(w) > 1 and (len(w[-1]) == 1 or w[-1] in ("sc", "asc")): w.pop()
    return " ".join(w)

def fetch_club_targets(club):
    """The county / regional times saved for a CLUB (kept across galas), shaped like a room's targets. Empty if none."""
    k = club_key(club)
    if not k: return pd.DataFrame()
    try:
        res = supabase.table("club_target_times").select("*").eq("club_key", k).execute()
        if res.data: return pd.DataFrame(res.data).rename(columns=_TARGET_COLS)
    except Exception: pass
    return pd.DataFrame()

def save_club_targets(club, records):
    """Replace a club's saved times. records = dicts with gender, age, event, county_time, regional_time. True if saved (False when the club_target_times table is missing)."""
    k = club_key(club)
    if not k or not records: return False
    try:
        supabase.table("club_target_times").delete().eq("club_key", k).execute()
        rows = [dict({c: r.get(c) for c in _TARGET_COLS}, club_key=k, club=str(club).strip()) for r in records]
        for i in range(0, len(rows), 100): supabase.table("club_target_times").insert(rows[i:i+100]).execute()
        return True
    except Exception: return False

def fetch_room_targets(pin):
    try:
        res = supabase.table("target_times").select("*").eq("room_pin", str(pin)).execute()
        if res.data: return pd.DataFrame(res.data).rename(columns=_TARGET_COLS)
    except: pass
    return fetch_club_targets(load_room_club(pin))   # none of its own: use the club's saved times

# --- SAVING IN THE BACKGROUND -------------------------------------------------------------------------------------------
# A tap changes the screen straight away (the app keeps its own copy of the gala), and the save to the cloud is sent off in
# the background, one at a time and in order, so the next tap never waits for it. A save that fails is kept in
# "pending_writes" exactly as before (the red "not saved - tap to retry" banner). Anything that READS the cloud calls
# flush_saves() first so it never reads a half-saved gala.
def _save_pool():
    if st.session_state.get("_save_pool") is None:
        st.session_state["_save_pool"] = ThreadPoolExecutor(max_workers=1, thread_name_prefix="save")
        st.session_state["_save_futs"] = []
    return st.session_state["_save_pool"]

def _save_later(fn, *args):
    pool = _save_pool()
    futs = st.session_state["_save_futs"]
    futs[:] = [f for f in futs if not f.done()]
    futs.append(pool.submit(fn, *args))

def flush_saves(timeout=20):
    """Wait for any saves still on their way to the cloud (normally a fraction of a second)."""
    futs = st.session_state.get("_save_futs") or []
    for f in list(futs):
        try: f.result(timeout=timeout)
        except Exception: pass
    futs[:] = [f for f in futs if not f.done()]

def _store_one(client, pending, rid, field, value):
    """Save one field for one row (runs in the background). True if stored; on failure it is remembered in pending."""
    try:
        res = client.table("live_gala_data").update({field: value}).eq("id", rid).execute()
        if not res.data: raise RuntimeError("save not stored")  # the database refused it without an error (e.g. wrong key)
        pending.pop((rid, field), None)
    except Exception:
        pending[(rid, field)] = value
        return False
    # A save just worked, so the connection is back: replay anything that failed earlier
    for (p_rid, p_field), p_val in list(pending.items()):
        try:
            p_res = client.table("live_gala_data").update({p_field: p_val}).eq("id", p_rid).execute()
            if not p_res.data: raise RuntimeError("save not stored")
            pending.pop((p_rid, p_field), None)
        except Exception:
            break
    return True

def _store_many(client, pending, ids, field, value):
    try:
        res = client.table("live_gala_data").update({field: value}).in_("id", ids).execute()
        if len(res.data or []) < len(set(ids)): raise RuntimeError("save not stored")  # some rows were refused without an error
        for i in ids: pending.pop((i, field), None)
        return True
    except Exception:
        for i in ids: pending[(i, field)] = value
        return False

def safe_update_db(row_id, field, value, quiet=False, wait=False):
    """Save one field to the cloud (in the background unless wait=True). A failed save is remembered and replayed as soon as any later save works."""
    if st.session_state.get("room_pin") and row_id is not None:
        rid = safe_int(row_id, -1)
        if rid < 0: return True
        pending = st.session_state.setdefault("pending_writes", {})
        if not wait:
            _save_later(_store_one, supabase, pending, rid, field, value)
            return True
        flush_saves()
        ok = _store_one(supabase, pending, rid, field, value)
        if not ok and not quiet: st.toast("Couldn't save to the cloud - it will retry. Check your connection.", icon="⚠️")
        return ok
    return True

def retry_pending_writes():
    flush_saves()
    for (rid, field), value in list(st.session_state.get("pending_writes", {}).items()):
        safe_update_db(rid, field, value, quiet=True, wait=True)

def safe_bulk_update(ids, field, value):
    """Save one field for many rows in a single call (in the background). If it fails, every row is queued so it retries later (same as safe_update_db)."""
    if not st.session_state.get("room_pin"): return True
    ids = [int(i) for i in ids if i is not None]
    if not ids: return True
    pending = st.session_state.setdefault("pending_writes", {})
    _save_later(_store_many, supabase, pending, ids, field, value)
    return True

def gala_csv(df):
    """Whole gala as CSV text (every session, ignoring any search filter): a keep-safe copy of the times before a room is wiped.
    Opens cleanly in Excel (UTF-8 with a byte-order mark so accents and medal symbols survive)."""
    cols = ["Session", "Event", "Heat", "Lane", "Swimmer", "Age", "Entry Time", "Achieved Time", "Placement", "Coach Notes",
            "Checked In", "Checked Out", "Seen Coach", "In Marshalling"]
    out = df.copy()
    for c in cols:
        if c not in out.columns: out[c] = ""
    out["_en"] = out["Event"].map(lambda e: (lambda m: int(m.group(1)) if m else 9999)(re.search(r'Event\s+(\d+)', str(e), re.IGNORECASE)))
    out["_h"] = pd.to_numeric(out["Heat"], errors="coerce").fillna(9999)
    out["_l"] = pd.to_numeric(out["Lane"], errors="coerce").fillna(9999)
    out = out.sort_values(["Session", "_en", "_h", "_l"])[cols]
    return "\ufeff" + out.to_csv(index=False)

def tm_event_label(event):
    """Tidy one-line name for an event: '101 · 200m IM · Open/Male 9+'."""
    raw = str(event)
    m = re.search(r'Event\s+(\d+)', raw, re.IGNORECASE)
    std = extract_standard_event(raw)
    if not (m and std): return raw.strip().rstrip("-").strip()
    mid = re.sub(r'^\s*Event\s+\d+\s*', '', raw, flags=re.IGNORECASE)
    mid = re.split(r'\d+\s*m\b', mid, maxsplit=1)[0]
    mid = re.sub(r'0?(\d+)\s*(?:Yrs?)?\s*/\s*Over', r'\1+', mid, flags=re.IGNORECASE)
    mid = re.sub(r'\s+', ' ', mid).strip(" -·")
    return f"{m.group(1)} · {std}" + (f" · {mid}" if mid else "")

def help_popover(text, label="ℹ️ How this works"):
    """Small 'ℹ️ How this works' button that opens the long explanation in a floating window instead of taking up space."""
    try:
        with st.popover(label):
            st.markdown(text)
    except Exception:
        st.caption(text)

GUIDE_TABS = [
    ("🛠 Set up", """**Team manager - do this once, before the gala**

**Before the gala: the accepted-entries list**

1. Open **Load acceptance sheet** (left menu) and upload the accepted-entries PDF the chairman sends.
2. Pick your club from the list and tap **Load this club**.
3. Check the totals in the *Check import* box, then tap **Generate New PIN & Upload Gala**. This makes your room.
4. Open **Roll Call**. Tap a swimmer to mark them **Withdrawn**. **Tell the officials** lists the withdrawals to pass on.

**When the start lists are published**

1. Open **Heat info, start lists & settings** while connected to your room. Upload the start-list PDF (or use a link or pasted text); it is added to your room, which keeps your PIN and attendance.
2. Paste the **Sportsystems link** or upload the PDFs, then tap **Process**.
3. Check the summary, then tap **Update room**. Heats and lanes are added. Your PIN, links and attendance marks stay as they are. Withdrawn swimmers stay on the Tell the officials list.
4. The Logger, Overview and Swimmer Race Info appear in the menu. Optional: open **Room Target Times** to add county / regional qualifying times.

**No acceptance sheet?** Open **Load acceptance sheet**, then **No acceptance sheet? Use a link or pasted text**, paste the link or upload the PDFs, pick your club from the list, then tap **Generate New PIN & Upload Gala**, then send each person their link from **Role links**.
"""),
    ("🚩 Team manager", """**On the day**

1. Open **Roll Call** and choose the session.
2. Tap swimmers in as they arrive. **Check All In** does everyone at once. The *Not here yet* line shows who is missing.
3. When a swimmer is finished for the session, tap their name under **Ready to check out**.
4. Open **TM Marshalling**. **Action Required** lists each event by heat. Tick each swimmer as they are marshalled. **✅ All seen coach** marks a whole event as briefed by the coach.
5. **Broadcast to Parents** (the 📢 Broadcast button at the top of the TM pages): tap a ready-made message (or write your own) and push it.
6. Ticked the wrong swimmer? Use **Undo a tick**, or open the *Full register* to fix it."""),
    ("⏱ Coaches", """**Race Logger**

1. Open **Race Logger**. It always starts on the **first swimmer who has no time yet**.
2. Type their time on the swim card with no punctuation: **2851** becomes 28.51. Press Enter or tap away and it saves.
3. Tap **Next** for the next swimmer. Want it to move on by itself? Turn on **Auto-advance after saving a time**.
4. Swimmer disqualified or didn't swim? Tap **⚠️ DQ** or **🚫 DNS**. Each one has an Undo.

*Extras, only if you need them:* 🔍 search for a particular swimmer, **Next unlogged swimmer** to jump to the next swim with no time (handy for adding DNS), and quick notes to add a comment on a swim.

**Coach Overview**

The full heat sheet: every event with its swimmers, heats, lanes and times as they come in. Use **Expand all / Collapse all**. A ⚠️ means a time looks more than 25% away from the entry time, so it is worth a check."""),
    ("👪 Parents", """Open the parents' link from the WhatsApp group to follow your swimmer's races and times, and to read announcements from the team manager.

**Swimmer Race Info** (in the left menu): type a name to see that swimmer's races, and print or download the full schedule."""),
    ("🏅 Results posted", """**When the official results are published**

Tap **📥 Official Results** in the menu (between TM and Team Summary).

- **Results on a web link:** tap **Fetch & Publish Official Placements**. That is all you need to do.
- **Results as PDFs:** upload them, then tap **Publish placements & times from PDFs**. Add more PDFs later: they add up and never overwrite each other.

Official times and DQs are filled in for you. If a coach logged something different, the official result replaces it and the coach's is kept in the Coach Notes.

Then open **Team Summary** to see medals, new qualifying times and DQs. Tap any tile for the detail, and **Create PDF report** to print or share."""),
]

def _guide_body():
    _tabs = st.tabs([t for t, _ in GUIDE_TABS])
    for _tb, (_, _txt) in zip(_tabs, GUIDE_TABS):
        with _tb: st.markdown(_txt)

if hasattr(st, "dialog"):
    @st.dialog("📖 Quick start guide", width="large")
    def quick_guide_dialog(): _guide_body()
else:
    quick_guide_dialog = None

def quick_guide_button():
    """Sidebar button that opens the step-by-step guide (a pop-up window; a pop-over on very old Streamlit)."""
    if TM_MODE or COACH_MODE: return
    if quick_guide_dialog:
        if st.sidebar.button("📖 Quick start guide", key="open_guide", use_container_width=True): quick_guide_dialog()
    else:
        with st.sidebar.popover("📖 Quick start guide"): _guide_body()

# --- AUTO-JOIN FROM A ROLE LINK (?room=12345) ---
_qp_room = str(st.query_params.get("room", "")).strip()
if _qp_room and not st.session_state.get("room_pin") and not st.session_state.get("_room_qp_tried"):
    st.session_state["_room_qp_tried"] = True
    _link_df = fetch_room(_qp_room)
    if not _link_df.empty:
        st.session_state["gala_df"] = _link_df
        st.session_state["room_pin"] = _qp_room
        st.session_state["target_df"] = fetch_room_targets(_qp_room)
        st.session_state["room_club"] = load_room_club(_qp_room)
        st.session_state["meet_name"] = load_room_meet(_qp_room) or st.session_state.get("meet_name") or "Swim Gala Live"
        draw_header()
        if TM_MODE: st.rerun()   # the top buttons and the ⚙️ menu were decided before this join happened: run the page again so they show (a refreshed page brings the side menu back otherwise)

quick_guide_button()
st.sidebar.divider()
st.sidebar.header("☁️ Live Cloud Sync")

if _tm_menu and st.session_state.get("room_pin"):
    _am = st.session_state.pop("_add_msg", None)
    if _am: _tm_bar.success(_am)
    with _tm_menu_slot.popover("⚙️", use_container_width=True):
        st.caption(f"Room {st.session_state['room_pin']}")
        if st.button("🔄 Refresh live data", key="tm_m_refresh", use_container_width=True):
            with st.spinner("Syncing latest data..."):
                st.session_state["_res_pull_t"] = 0   # the results pull further down the page (once its functions exist) runs straight away
                st.session_state["_res_pull_say"] = True
                st.session_state["gala_df"] = fetch_room(st.session_state["room_pin"])
                st.session_state["target_df"] = fetch_room_targets(st.session_state["room_pin"])
                st.session_state.pop("_cut_key", None)
            st.rerun()
        _cu = str(st.secrets.get("COACH_APP_URL", "")).strip().rstrip("/")
        st.markdown("**🔗 Coach link**")
        if _cu:
            st.caption("Paste into your coaches' group. It opens this room in the coaches' app.")
            st.code(f"{_cu}/?room={st.session_state['room_pin']}&view=logger", language=None)
        else: st.caption("Add COACH_APP_URL (the coaches' app address) to this app's secrets to show the coach link here.")
        st.markdown("**🏁 Heats & lanes out?**")
        st.caption("Fills in your heats and lanes from the gala. Your roll call ticks stay. Refresh live data also pulls official times from this gala.")
        if not st.session_state.get("tm_sync_pin"): st.session_state["tm_sync_pin"] = str(st.session_state.get("_tm_guide_pin") or st.query_params.get("guide", "") or "")   # the gala found for this room fills the box
        _sgp = st.text_input("Gala PIN", key="tm_sync_pin").strip()
        if st.button("Update heats & lanes", key="tm_sync_go", disabled=not (_sgp and st.session_state.get("room_club")), use_container_width=True):
            st.session_state["_tm_sync_req"] = (st.session_state["room_pin"], _sgp, st.session_state.get("room_club"))   # done further down the page, where sync_room_from_guide exists
            st.rerun()
        if not st.session_state.get("room_club"): st.caption("This room has no club saved, so it cannot be updated from the guide.")
        if st.button("🚪 Disconnect", key="tm_m_disc", use_container_width=True):
            st.session_state["room_pin"] = None
            st.session_state["gala_df"] = pd.DataFrame()
            st.session_state["target_df"] = pd.DataFrame()
            st.rerun()
elif st.session_state.get("room_pin"):
    st.sidebar.success(f"🟢 Connected to Room: **{st.session_state['room_pin']}**")
    _am = st.session_state.pop("_add_msg", None)
    if _am: st.sidebar.success(_am)
    if st.sidebar.button("🔄 Refresh Live Data"):
        with st.spinner("Syncing latest data..."):
            st.session_state["_res_pull_t"] = 0
            st.session_state["_res_pull_say"] = True
            st.session_state["gala_df"] = fetch_room(st.session_state["room_pin"])
            st.session_state["target_df"] = fetch_room_targets(st.session_state["room_pin"])
            st.session_state.pop("_cut_key", None)
        st.rerun()
    if COACH_MODE:
        with st.sidebar.expander("🎯 County & regional times"):
            _tn = len(st.session_state["target_df"]) if st.session_state.get("target_df") is not None else 0
            st.caption(f"{_tn} times loaded for this room." if _tn else "None loaded yet, so county and regional flags are off. Upload your county's times (CSV).")
            st.download_button("⬇️ Example file", "Gender,Age,Event,County_Time,Regional_Time\nF,13,100m Free,1:05.20,1:01.50\nM,14,200m IM,2:30.00,2:22.00\n", "target_times_example.csv", "text/csv", key="co_dl_targets", use_container_width=True)
            st.file_uploader("Times (CSV: Gender, Age, Event, County_Time, Regional_Time)", type=["csv"], key="tm_targets_file")
            if st.button("Save times", key="tm_targets_go", disabled=st.session_state.get("tm_targets_file") is None, use_container_width=True):
                st.session_state["_tm_targets_req"] = True   # saved further down the page, where the helper functions exist
                st.rerun()
    if TM_MODE:
        with st.sidebar.expander("🏁 Heats & lanes out? Update"):
            st.caption("When the heat sheet has been published, this fills in your heats and lanes. Your roll call ticks stay.")
            _sgp = st.text_input("Meet guide PIN", value=str(st.session_state.get("_tm_guide_pin") or st.query_params.get("guide", "") or ""), key="tm_sync_pin").strip()
            if st.button("Update heats & lanes", key="tm_sync_go", disabled=not (_sgp and st.session_state.get("room_club"))):
                st.session_state["_tm_sync_req"] = (st.session_state["room_pin"], _sgp, st.session_state.get("room_club"))
                st.rerun()
            if not st.session_state.get("room_club"): st.caption("This room has no club saved, so it cannot be updated from the guide.")
    if st.sidebar.button("🚪 Disconnect"):
        st.session_state["room_pin"] = None
        st.session_state["gala_df"] = pd.DataFrame()
        st.session_state["target_df"] = pd.DataFrame()
        st.rerun()
    # The results link this room was loaded from, so it can be compared with the Sportsystems page at a glance
    _rl_url = room_gala_url(st.session_state.get("gala_df"))
    if _rl_url.lower().startswith(("http://", "https://")):
        st.sidebar.markdown(f"<div style='font-size:0.72rem;color:var(--muted);font-weight:700;margin-top:4px;'>Results link in use</div>"
                            f"<a href='{html_escape(_rl_url, quote=True)}' target='_blank' rel='noopener' style='font-size:0.78rem;word-break:break-all;'>{html_escape(_rl_url)}</a>", unsafe_allow_html=True)
else:
    if not _hub_nogala: st.sidebar.info("Enter your room PIN below to join." if TM_MODE else "Sync across devices by creating a new room or rejoining an existing one.")
    
    def _gen_block():
        # Shown right under the load box (see _gen_slot below) so the next step is next to the Load button
        if not st.session_state["gala_df"].empty and "id" not in st.session_state["gala_df"].columns:
            with st.expander("🔎 Check import before uploading", expanded=True):
                _sum, _warn = import_report(st.session_state["gala_df"])
                _warn = _warn + ([f"No swimmers found in: {', '.join(st.session_state['_pdf_empty_files'])}"] if st.session_state.get("_pdf_empty_files") else [])
                if st.session_state.get("_import_note"): st.info(st.session_state["_import_note"])
                for _k, _g, _n in (st.session_state.get("_import_merged") or []):
                    st.info(f"Event {_g} repeats event {_k} (same swimmers, same entry times): {_n} duplicate swims left out so they are not counted twice.")
                for _l in _sum: st.write(_l)
                if _warn:
                    for _w in _warn: st.warning(_w)
                else:
                    st.success("No problems spotted.")
                st.caption("Compare these totals with the entry list before you upload.")
            if st.button("🎲 Generate New PIN & Upload Gala", key="gen_room", type="primary", use_container_width=True):
                with st.spinner("Securing unique room & uploading data..."):
                    original_df = st.session_state["gala_df"].copy()
                    pin, err = create_room(st.session_state["gala_df"], st.session_state.get("last_url", ""))
                    if pin:
                        new_df = fetch_room(pin)
                        if not new_df.empty:
                            st.session_state["room_pin"] = pin
                            st.session_state["gala_df"] = new_df
                            st.session_state["target_df"] = pd.DataFrame()
                            st.session_state["room_club"] = str(st.session_state.get("_acc_club") or st.session_state.get("club_kw", "") or "").strip()
                            save_room_club(pin, st.session_state["room_club"])
                            _mk = str(st.session_state.get("meet_kw", "") or "").strip()
                            if _mk: st.session_state["meet_name"] = _mk
                            save_room_meet(pin, st.session_state.get("meet_name"))
                            _gm = _rg_publish_pending(pin)
                            if _gm: st.session_state["_add_msg"] = "Room created." + _gm
                            st.rerun()
                        else:
                            st.error("Upload succeeded, but could not read data back.")
                            st.session_state["gala_df"] = original_df 
                    else:
                        st.error(f"Upload Failed: {err}")
                        st.session_state["gala_df"] = original_df
                    
    if _hub_nogala: st.markdown("<style>.st-key-join_box{display:none !important;}</style>", unsafe_allow_html=True)
    _join_box = st.sidebar.container(key="join_box")
    _join_box.markdown("---")
    join_pin = _join_box.text_input("Enter 5-Digit Room PIN to Rejoin:")
    if _join_box.button("Join Room") and join_pin:
        with st.spinner("Joining..."):
            new_df = fetch_room(join_pin)
            if not new_df.empty:
                st.session_state["gala_df"] = new_df
                st.session_state["room_pin"] = join_pin
                st.session_state["target_df"] = fetch_room_targets(join_pin)
                st.session_state["room_club"] = load_room_club(join_pin)
                st.session_state["meet_name"] = load_room_meet(join_pin) or "Swim Gala Live"
                st.session_state["meet_kw"] = "" if st.session_state["meet_name"] == "Swim Gala Live" else st.session_state["meet_name"]
                st.rerun()
            else: _join_box.error("Invalid PIN.")

if st.session_state.get("room_pin"):
    if st.query_params.get("room") != str(st.session_state["room_pin"]):
        st.query_params["room"] = str(st.session_state["room_pin"])
elif "room" in st.query_params:
    del st.query_params["room"]

st.sidebar.divider()
# Sidebar order, top to bottom: ... Official Results, Load Data Source, (Add to this room), Role links, Owner Tools. Streamlit places things in the
# order they are created, so these empty slots reserve the places for expanders whose content is filled in further down the script.
if TM_MODE or COACH_MODE:   # setup and admin tools still exist in the code, but live in a hidden box the team manager / coach never sees
    st.markdown("<style>.st-key-tm_hidden{display:none !important;}</style>", unsafe_allow_html=True)
    _hide = st.sidebar.container(key="tm_hidden")
_tool_host = _hide if (TM_MODE or COACH_MODE) else st.sidebar
_pre_slot = _tool_host.container()
# Setup tools: open until a room is connected, then tucked away so nobody loads a new gala by accident
_old_host = _tool_host
if not TM_MODE and not COACH_MODE and not st.session_state.get("room_pin") and st.query_params.get("old") != "1":
    # The single-club "Load acceptance sheet" box is hidden in the hub until a room is open (add ?old=1 to the address to bring it back).
    # The main gala room box below does the setup for every club now.
    st.markdown("<style>.st-key-old_single{display:none !important;}</style>", unsafe_allow_html=True)
    _old_host = _tool_host.container(key="old_single")
_load_box = _old_host.expander("📋 Heat info, start lists & settings" if st.session_state.get("room_pin") else "📄 Load acceptance sheet", expanded=not st.session_state.get("room_pin"))
_gen_slot = _old_host.container()   # holds the Check import box and the Generate New PIN button, directly under the load box
if not st.session_state.get("room_pin"):
    with _gen_slot: _gen_block()
_rg_slot = _tool_host.container()   # the "race guide only" box; filled in once rg_publish_ui is defined further down
_live_slot = _tool_host.container()   # live results for the race guide; filled in once the results reader is defined further down
_add_slot = _tool_host.container()
_role_slot = _tool_host.container()
if st.session_state.get("room_pin"):
    with _role_slot.expander("🔗 Role links", expanded=False):
        try: _host = st.context.headers.get("Host", "")
        except Exception: _host = ""
        _scheme = "http" if _host.startswith(("localhost", "127.")) else "https"
        _base = f"{_scheme}://{_host}/" if _host else "/"
        help_popover("Save one on each person's home screen. Each link joins this room and opens their screen.")
        _tm_url = str(st.secrets.get("TM_APP_URL", "")).strip().rstrip("/") + "/" if str(st.secrets.get("TM_APP_URL", "")).strip() else ""
        _coach_url = str(st.secrets.get("COACH_APP_URL", "")).strip().rstrip("/")
        _coach_url = _coach_url + "/" if _coach_url else ""
        for _label, _slug in [("Coach - Race Logger", "logger"), ("Coach - Overview", "overview"), ("Team manager - Roll Call", "roll"), ("Team manager - TM Marshalling", "tm"), ("Head coach - Summary", "summary"), ("Swimmer Race Info", "wall")] + ([("Team manager - Race guide", "guide")] if _tm_url else []):
            st.caption(_label)
            st.code(f"{(_tm_url if _slug in ('roll', 'tm', 'wall', 'guide') and _tm_url else _coach_url if _slug in ('logger', 'overview') and _coach_url else _base)}?room={st.session_state['room_pin']}&view={_slug}", language=None)
        _gpin = str(st.session_state.get("_tm_guide_pin") or "").strip()
        if _tm_url and _gpin:
            st.caption("Other clubs' team managers (they pick their own club and get their own room)")
            st.code(f"{_tm_url}?guide={_gpin}", language=None)
        if not _tm_url: st.caption("To give the team manager their own app, add TM_APP_URL (its web address) to this app's secrets.")
        if not _coach_url: st.caption("To give the coaches their own app, add COACH_APP_URL (its web address) to this app's secrets.")
        st.caption("Parents - paste into the parents' WhatsApp group")
        _parents_url = str(st.secrets.get("PARENTS_APP_URL", "")).strip().rstrip("/")
        if _parents_url: st.code(f"{_parents_url}/?pin={st.session_state['room_pin']}", language=None)
        else: st.caption("Add PARENTS_APP_URL (the parents' app web address) to this app's secrets to show the parents' link here.")
_gdf_now = st.session_state.get("gala_df")
if st.session_state.get("room_pin") and _gdf_now is not None and not _gdf_now.empty:
    _g_url = ""
    if "gala_url" in _gdf_now.columns:
        _u = _gdf_now["gala_url"].dropna().astype(str).str.strip()
        _u = _u[_u != ""]
        if len(_u): _g_url = _u.iloc[0]
    _g_name = str(st.session_state.get("meet_name") or "")
    _g_name_html = f"<div class='n'>{html_escape(_g_name)}</div>" if _g_name and _g_name != "Swim Gala Live" else ""
    _g_src = "Loaded from a link" if _g_url else "Loaded from PDFs or pasted text"
    _g_pre = room_is_prestart(_gdf_now)
    _g_warn = ("No heats yet. When start lists are out, load them here with <b>Update this room</b> ticked." if _g_pre else "")
    _g_stats = f"{len(_gdf_now)} swims · {_gdf_now['Swimmer'].nunique()} swimmers · {_gdf_now['Event'].map(_evt_no).nunique()} events"
    _load_box.markdown(f"<div class='lds-card'><div class='h'>✅ Gala loaded</div>{_g_name_html}<div class='t'>{html_escape(_g_stats)}</div>" + (f"<div class='w'>{_g_warn}</div>" if _g_warn else "") + "</div>", unsafe_allow_html=True)
# Add-to-room preview sits directly under Load Data Source so it is seen straight after Process.
_pa0 = st.session_state.get("pending_add")
_upd_view = bool(st.session_state.get("room_pin") and _pa0 is not None and len(_pa0) and room_is_prestart(st.session_state.get("gala_df")) and pd.to_numeric(_pa0["Heat"], errors="coerce").notna().any())
_acc_view = bool(st.session_state.get("room_pin") and _pa0 is not None and len(_pa0) and room_is_prestart(st.session_state.get("gala_df")) and not _upd_view)
def _render_acc_panel():
    """A newer accepted-entries list for a room that has no heats yet: add new swims, remove swims that are no longer accepted."""
    with _load_box:
        st.markdown("---")
        st.markdown("#### 🔄 Update this room with the new list")
        _room_now = fetch_room(st.session_state["room_pin"])
        _p = plan_acceptance_update(_room_now, st.session_state["pending_add"])
        _add, _rem = _p["to_add"], _p["remove"]
        if _p["overlap"] < 0.5:
            st.error(f"Only {round(_p['overlap'] * 100)}% of the swims in your room are on this list. It looks like the wrong list or the wrong club, so nothing was changed.")
        else:
            st.write(f"**{len(_add)} new swims**" + (f" · {_add['Swimmer'].nunique()} swimmers" if len(_add) else "") + f" · **{len(_rem)} swims removed** · {len(_p['updates'])} entry times changed")
            st.caption("Your PIN, links and attendance marks stay as they are. Swimmers you marked withdrawn are never removed.")
            if len(_add):
                _an = sorted(_add["Swimmer"].astype(str).unique())
                st.caption("Added: " + ", ".join(_an[:10]) + (f" and {len(_an) - 10} more" if len(_an) > 10 else ""))
            if len(_rem):
                _lines = [f"{r['Swimmer']} · {extract_standard_event(r['Event']) or r['Event']}" for _, r in _rem.head(10).iterrows()]
                st.warning(f"{len(_rem)} swims are no longer on the list and will be removed: " + "; ".join(_lines) + (f" and {len(_rem) - 10} more" if len(_rem) > 10 else ""))
            if not len(_add) and not len(_rem) and not _p["updates"]: st.info("Nothing has changed: the room already matches this list.")
        if _p["overlap"] >= 0.5 and (len(_add) or len(_rem) or _p["updates"]) and st.button("✅ Update room", key="confirm_acc", use_container_width=True, type="primary"):
            with st.spinner("Updating the room..."):
                _err = apply_room_updates(_p["updates"]) if _p["updates"] else None
                if not _err and len(_add):
                    _url = ""
                    if "gala_url" in _room_now.columns and not _room_now.empty and pd.notna(_room_now["gala_url"].iloc[0]): _url = str(_room_now["gala_url"].iloc[0])
                    _err = add_rows_to_room(st.session_state["room_pin"], _add, _url)
                if not _err and len(_rem): _err = delete_room_rows(_rem["id"].tolist())
            if _err:
                st.error(f"The update did not finish: {_err}. Press Update room again, it is safe to repeat.")
            else:
                st.session_state["gala_df"] = fetch_room(st.session_state["room_pin"])
                st.session_state.pop("pending_add", None)
                st.session_state["_add_msg"] = f"Room updated: {len(_add)} swims added, {len(_rem)} removed."
                st.rerun()
        if st.button("Cancel", key="cancel_acc", use_container_width=True):
            st.session_state.pop("pending_add", None)
            st.rerun()

def _render_update_panel():
    """The start-list summary sits inside the Load box, right under the Process button, so it is seen straight away."""
    with _load_box:
        st.markdown("---")
        st.markdown("#### 🔄 Update this room with the start lists")
        _room_now = fetch_room(st.session_state["room_pin"])
        _pl = plan_update(_room_now, _pa0)
        _nup, _nadd, _miss = len(_pl["updates"]), len(_pl["to_add"]), _pl["missing"]
        if _pl["matched"] == 0:
            st.error("None of the swimmers in this start list match the room. Check it is the right gala and the right club. Nothing was changed.")
        else:
            st.write(f"**{_pl['matched']} swims** now have a heat and lane" + (f" · {_nadd} new swims will be added" if _nadd else ""))
            if _pl.get("fuzzy"): st.info("Spelt differently in the start list, matched anyway (check these): " + "; ".join(f"{a} → {b}" for a, b in _pl["fuzzy"][:12]) + (f" and {len(_pl['fuzzy']) - 12} more" if len(_pl["fuzzy"]) > 12 else ""))
            if _pl.get("new_swimmers"):
                _ns = _pl["new_swimmers"]
                st.warning(f"{len(_ns)} new swimmer{'s' if len(_ns) != 1 else ''} in the start list, not on your roll call. They will be added as not checked in: " + ", ".join(_ns[:15]) + (f" and {len(_ns) - 15} more" if len(_ns) > 15 else "") + ". Check this list before you press Update room.")
            st.caption("Your PIN, links and every attendance mark stay exactly as they are.")
            if _nup == 0 and not _nadd: st.info("Everything in the room already has these heats and lanes.")
            if _pl["no_heat"]: st.caption(f"{_pl['no_heat']} swims in the list had no heat number and were skipped.")
            if len(_miss):
                _att = _miss["Attendance"].fillna("").astype(str) if "Attendance" in _miss.columns else pd.Series([""] * len(_miss), index=_miss.index)
                _out = _miss[_att.isin(["withdrawn", "noshow"])]
                _left = _miss[~_att.isin(["withdrawn", "noshow"])]
                if len(_out): st.caption(f"{_out['Swimmer'].nunique()} withdrawn / no-show swimmers are not in the start lists. That is expected. They stay on your Tell the officials list.")
                if len(_left):
                    _sess_of = _left.groupby(_left["Swimmer"].astype(str))["Session"].apply(lambda x: ", ".join(str(int(v)) for v in sorted(set(x)))).to_dict()
                    _nm = sorted(_sess_of)
                    _lab = [f"{n} (session {_sess_of[n]})" for n in _nm]
                    st.warning(f"{len(_nm)} swimmers not marked as withdrawn are missing from the start lists, so they have no heat yet: " + ", ".join(_lab[:12]) + (f" and {len(_nm) - 12} more" if len(_nm) > 12 else "") + ". Check with the officials.")
            for _w in (st.session_state.get("_pdf_empty_files") or []): st.warning(f"No swimmers found in: {_w}")
        if _pl["matched"] and st.button("✅ Update room", key="confirm_upd", use_container_width=True, type="primary"):
            with st.spinner("Updating the room..."):
                _err = apply_room_updates(_pl["updates"]) if _nup else None
                if not _err and _nadd:
                    _url = ""
                    if "gala_url" in _room_now.columns and not _room_now.empty and pd.notna(_room_now["gala_url"].iloc[0]): _url = str(_room_now["gala_url"].iloc[0])
                    _err = add_rows_to_room(st.session_state["room_pin"], _pl["to_add"], _url or room_gala_url(_room_now))
                if not _err and not room_gala_url(_room_now) and st.session_state.get("load_method") == "Web Link (URL)" and str(st.session_state.get("last_url", "")).strip():
                    save_room_url(st.session_state["room_pin"], str(st.session_state["last_url"]).strip())   # so Official Results can find it later
            if _err:
                st.error(f"The update did not finish: {_err}. Press Update room again, it is safe to repeat.")
            else:
                st.session_state["gala_df"] = fetch_room(st.session_state["room_pin"])
                st.session_state.pop("pending_add", None)
                st.session_state.pop("_pdf_empty_files", None)
                st.session_state["_add_msg"] = f"Start lists loaded: {_pl['matched']} swims updated" + (f", {_nadd} added" if _nadd else "") + ". Other devices see them after 'Refresh Live Data'." + _rg_publish_pending(st.session_state["room_pin"])
                st.rerun()
        if st.button("Cancel", key="cancel_upd", use_container_width=True):
            st.session_state.pop("pending_add", None)
            st.session_state.pop("_pdf_empty_files", None)
            st.rerun()
if st.session_state.get("room_pin"):
    if st.session_state.get("pending_add") is not None and not _upd_view and not _acc_view:
        with _add_slot.expander("➕ Add to this room", expanded=True):
            _pa = st.session_state["pending_add"]
            _room_now = fetch_room(st.session_state["room_pin"])
            _to_add, _skipped = plan_add(_room_now, _pa)
            if _to_add.empty:
                st.info(f"Nothing new to add: all {len(_pa)} swims read are already in the room." if len(_pa) else "No swims were read.")
            else:
                _evts = sorted({_evt_no(e) for e in _to_add["Event"] if _evt_no(e) != -1})
                st.write(f"**{len(_to_add)} new swims** · {_to_add['Swimmer'].nunique()} swimmers" + (f" · events {_evts[0]}–{_evts[-1]}" if _evts else ""))
                st.caption("Sessions: " + ", ".join(f"{int(k)} ({v})" for k, v in _to_add.groupby("Session").size().items()))
            if st.session_state.get("_pending_club"): st.caption(f"Club keyword used: {st.session_state['_pending_club']}")
            if _skipped: st.caption(f"{_skipped} swims already in the room were skipped (nothing there is changed).")
            for _k, _g, _n in (st.session_state.get("_import_merged") or []):
                st.info(f"Event {_g} repeats event {_k} (same swimmers, same entry times): {_n} duplicate swims left out so they are not counted twice.")
            for _w in (st.session_state.get("_pdf_empty_files") or []): st.warning(f"No swimmers found in: {_w}")
            _c1, _c2 = st.columns(2)
            if not _to_add.empty and _c1.button(f"✅ Add {len(_to_add)}", key="confirm_add"):
                _url = ""
                if "gala_url" in _room_now.columns and not _room_now.empty and pd.notna(_room_now["gala_url"].iloc[0]): _url = str(_room_now["gala_url"].iloc[0])
                _err = add_rows_to_room(st.session_state["room_pin"], _to_add, _url)
                if _err:
                    st.error(f"Nothing was confirmed as added: {_err}")
                else:
                    st.session_state["gala_df"] = fetch_room(st.session_state["room_pin"])
                    st.session_state.pop("pending_add", None)
                    st.session_state["_add_msg"] = f"Added {len(_to_add)} swims to the room. Other devices see them after 'Refresh Live Data'." + _rg_publish_pending(st.session_state["room_pin"])
                    st.session_state.pop("_pdf_empty_files", None)
                    st.rerun()
            if _c2.button("Cancel", key="cancel_add"):
                st.session_state.pop("pending_add", None)
                st.session_state.pop("_pdf_empty_files", None)
                st.rerun()
if "load_method" not in st.session_state and (_pre_nav or _gd_nav is None or _gd_nav.empty): st.session_state["load_method"] = "Upload PDF"
# The keyword is only needed for links, pasted text and ordinary PDFs: an accepted-entries PDF has a club drop-down, and a connected room already knows its club
# Links and PDFs offer a "Which club are you?" list, so the keyword is only asked for when the club names can't be read (or for pasted text)
_hide_kw = (st.session_state.get("load_method") in ("Web Link (URL)", "Upload PDF") and not st.session_state.get("_need_kw")) or bool(st.session_state.get("room_pin") and st.session_state.get("room_club"))
if st.session_state.get("_need_kw") and not _hide_kw:
    _load_box.warning("⚠️ Couldn't find club names in that link or file. Type your club below and press Process again.")
club_filter = "" if _hide_kw else _load_box.text_input("Club Keyword", placeholder="e.g. Warrington", key="club_kw")
def _on_meet_name_change():
    """Typing a gala name (or fixing a typo) takes effect straight away and, when connected to a room, is saved for every device."""
    _n = str(st.session_state.get("meet_kw", "") or "").strip()
    if not _n: return
    st.session_state["meet_name"] = _n
    _pin = st.session_state.get("room_pin")
    if _pin:
        st.session_state["_meet_msg"] = "✅ Gala name saved for everyone." if save_room_meet(_pin, _n) else "Saved on this device only. To share it, run the gala_settings meet_name line in Supabase."
    else:
        st.session_state["_meet_msg"] = ""
if st.session_state.get("room_pin") and not st.session_state.get("meet_kw") and st.session_state.get("meet_name") not in (None, "", "Swim Gala Live"):
    st.session_state["meet_kw"] = st.session_state["meet_name"]
_load_box.text_input("Gala name (optional)", placeholder="Filled in from a link. Type it for PDFs.", key="meet_kw", on_change=_on_meet_name_change, help="Shown at the top of the app on every device. A SportSystems link fills this in for you; type it yourself when loading PDFs. Fix a typo here any time and it saves for everyone.")
if st.session_state.get("room_pin") and str(st.session_state.get("meet_kw", "") or "").strip() and str(st.session_state.get("meet_kw", "")).strip() != st.session_state.get("meet_name"):
    if _load_box.button("💾 Save gala name", key="save_meet", use_container_width=True, type="primary"):
        _on_meet_name_change()
        st.rerun()
if st.session_state.get("_meet_msg"): _load_box.caption(st.session_state["_meet_msg"])
if st.session_state.get("room_pin") and not (club_filter or "").strip() and st.session_state.get("room_club"):
    club_filter = st.session_state["room_club"]
    pass
# Updating a room that only has accepted entries: the swimmers are matched by name against the room, so the club does not have to be spelled the same in the start lists
if st.session_state.get("room_pin") and room_is_prestart(st.session_state.get("gala_df")): st.session_state["add_mode"] = True   # accepted entries only: start lists always update this room
_upd_mode = bool(st.session_state.get("room_pin") and st.session_state.get("add_mode") and room_is_prestart(st.session_state.get("gala_df")))
if _upd_mode:
    club_filter = ""
    pass
_METHODS = ["Upload PDF", "Web Link (URL)", "Paste Text"]
if st.session_state.get("load_method") not in _METHODS: st.session_state["load_method"] = "Upload PDF"
if st.session_state.get("room_pin"):
    # connected room: the load controls sit in their own box, closed once the heat info is in and open while the room has none
    _heat_in = not room_is_prestart(st.session_state.get("gala_df"))
    _in_box = _load_box.expander("📋 Heat info & start lists · " + ("loaded" if _heat_in else "not loaded yet"), expanded=not _heat_in)
    input_method = _in_box.radio("Where are they?", _METHODS, key="load_method")
else:
    _in_box = _load_box
    # no room yet: the acceptance sheet is always a PDF, so that is all that shows; the other ways to load are one tap away
    with _load_box.expander("No acceptance sheet? Use a link or pasted text", expanded=st.session_state.get("load_method") != "Upload PDF"):
        input_method = st.radio("Input Method", _METHODS, key="load_method")
_in_box.text_input("Session starts at event no. (Hy-Tek lists only)", placeholder="e.g. 1, 5, 20", key="session_starts",
                   help="Hy-Tek lists do not say which session each event is in. Type the first event of each session, separated by commas. Xmas meet: 1, 5, 20 = Friday, Saturday, Sunday.")
if st.session_state.get("room_pin") and not room_is_prestart(st.session_state.get("gala_df")):
    _in_box.checkbox("➕ Add to the connected room (don't replace it)", key="add_mode", help="Tick this to add a later session to the room you are connected to. You see a preview first and nothing already in the room is changed.")

# --- ROBUST FETCH FUNCTION ---
def fetch_url_content(url):
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/114.0.0.0 Safari/537.36',
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8',
        'Accept-Language': 'en-GB,en;q=0.9,en-US;q=0.8'
    }
    response = requests.get(url, headers=headers, timeout=20, verify=False)
    response.raise_for_status()
    return response

_GENERIC_MEET_WORDS = ("sportsystems", "results service", "live results", "services", "start list", "session", "heat", "pdf", "results", "welcome", "index", "menu", "untitled")

def acc_meet_name(lines):
    """The gala's name from an accepted-entries PDF: the heading above the 'Report generated' line on each page."""
    for _i in range(len(lines) - 1):
        if str(lines[_i + 1]).strip().lower().startswith("report generated") and str(lines[_i]).strip(): return str(lines[_i]).strip()
    for _l in lines[:12]:   # Hy-Tek: "Meet name - 11/12/2026 to 13/12/2026"
        _m = re.match(r"^(.{8,}?)\s+-\s+\d\d/\d\d/\d{4}\s+to\s+\d\d/\d\d/\d{4}\s*$", str(_l).strip())
        if _m: return _m.group(1).strip()
    for _i in range(len(lines) - 1):   # "Speedo Manchester Snowpen 2026" above "Accepted Entries"
        if str(lines[_i + 1]).strip() == "Accepted Entries" and str(lines[_i]).strip(): return str(lines[_i]).strip()
    return ""

def _good_meet_name(txt):
    t = re.sub(r"\s+", " ", str(txt or "")).strip()
    if len(t) < 4 or len(t) > 80: return None
    low = t.lower()
    if any(re.search(r"\b" + re.escape(w) + r"s?\b", low) for w in _GENERIC_MEET_WORDS): return None
    if re.fullmatch(r"[\d\W_]+", t): return None
    return t

def extract_meet_name_from_soup(soup):
    """The gala's name from a SportSystems page: the page title if it is a real name, otherwise the first big heading
    that is not a generic one such as 'Services' or 'SPORTSYSTEMS Results Service'."""
    if soup.title:
        good = _good_meet_name(soup.title.get_text(strip=True))
        if good: return good
    for tag in soup.find_all(["h1", "h2", "h3", "h4", "b", "strong", "font", "caption", "th"], limit=40):
        good = _good_meet_name(tag.get_text(" ", strip=True))
        if good: return good
    return None

def is_valid_swimmer_name(name):
    if not name or len(name) < 2: return False
    if not re.search(r'[a-zA-Z]', name): return False
    blocked = {'name', 'swimmer', 'aad', 'lane', 'comp.no', 'comp no', 'comp', 'club', 'event', 'heat', 'entry', 'time', 'place', 'pos'}
    if name.lower().strip() in blocked: return False
    return True

def get_event_num(event_str):
    m = re.search(r'Event\s+(\d+)', str(event_str), re.IGNORECASE)
    return int(m.group(1)) if m else 9999

def infer_session_number(event_str, current_session=1):
    e_num = get_event_num(event_str)
    if e_num != 9999 and e_num >= 100: return e_num // 100
    return current_session

def parse_html_soup(soup, club_keyword):
    entries = []
    current_event, current_heat, current_session = None, "1", 1
    target_keyword = club_keyword.strip().lower() if club_keyword else ""
    for elem in soup.find_all(['h1', 'h2', 'h3', 'h4', 'h5', 'p', 'div', 'tr']):
        text = elem.get_text(strip=True)
        if not text: continue
        session_match = re.search(r'Session\s+(\d+)', text, re.IGNORECASE)
        if session_match: current_session = int(session_match.group(1))
        event_match = re.search(r'(Event\s+\d+.*?)(?=\s+Heat|\n|$)', text, re.IGNORECASE)
        if event_match and elem.name in ['h1', 'h2', 'h3', 'h4', 'h5', 'p', 'div']: current_event = event_match.group(1).strip()
        heat_match = re.search(r'Heat(?:\s+Number\s*-\s*|\s+)(\d+)', text, re.IGNORECASE)
        if heat_match and elem.name in ['h1', 'h2', 'h3', 'h4', 'h5', 'p', 'div', 'tr']: current_heat = heat_match.group(1)
        
        if elem.name == 'tr' and current_event is not None:
            tds = elem.find_all(['td', 'th'])
            cells = [td.get_text(strip=True) for td in tds]
            row_text = " ".join(cells)
            
            if not target_keyword or target_keyword in row_text.lower():
                if not cells: continue
                lane_str = cells[0].strip()
                if not lane_str.isdigit(): continue
                entry_time = "N/A"
                for i in range(len(cells)-1, 0, -1):
                    val = cells[i].strip()
                    if not val: continue
                    if re.match(r'^[\d\:\.]+$', val) or val.upper() in ["NT", "S/T", "NONE"]:
                        entry_time = val
                        break
                    if target_keyword and target_keyword.lower() in val.lower(): break
                name, age, name_i = "", "", 0
                for i in range(1, len(cells)):
                    val = cells[i].strip()
                    if not val: continue
                    if not name and is_valid_swimmer_name(val):
                        if target_keyword and target_keyword.lower() in val.lower(): continue
                        name = val.title(); name_i = i
                    elif name and not age and val.isdigit() and 7 <= int(val) <= 99: age = val
                club = ""
                for j in range(name_i + 1, len(cells)) if name else []:
                    v = cells[j].strip()
                    if not v or v.isdigit() or re.match(r"^[\d:\.]+$", v) or v.upper() in ("NT", "S/T", "NONE", "N/A") or re.match(r"^S[BM]?\d{1,2}$", v, re.IGNORECASE): continue   # (S6 / SB8 = a para 'Cat' column, not a club)
                    club = v; break
                if name and lane_str.isdigit():
                    entries.append({"_Club": club, "Session": infer_session_number(current_event, current_session), "Swimmer": name, "Age": age, "Event": current_event, "Heat": int(current_heat) if current_heat.isdigit() else current_heat, "Lane": int(lane_str), "Entry Time": entry_time, "Achieved Time": "", "Coach Notes": "", "Checked In": False, "Checked Out": False, "Seen Coach": False, "In Marshalling": False})
    return entries

def parse_text_lines(lines, club_keyword):
    entries = []
    current_event, current_heat, current_session = None, "1", 1
    target_keyword = club_keyword.strip().lower() if club_keyword else ""
    for line in lines:
        line_str = line.strip()
        if not line_str: continue
        session_match = re.search(r'Session\s+(\d+)', line_str, re.IGNORECASE)
        if session_match: current_session = int(session_match.group(1))
        event_match = re.search(r'(Event\s+\d+.*?)(?=\s+Heat|\n|$)', line_str, re.IGNORECASE)
        if event_match: current_event = event_match.group(1).strip()
        heat_match = re.search(r'Heat(?:\s+Number\s*-\s*|\s+)(\d+)', line_str, re.IGNORECASE)
        if heat_match: current_heat = heat_match.group(1)
        if current_event is not None and (not target_keyword or target_keyword in line_str.lower()):
            m = re.search(r'^\s*(\d+)\s+(?:(\d+)\s+)?([A-Za-z\s\-\'\.]+?)\s+(\d{1,2})\s+.*?(?:' + (re.escape(club_keyword) if target_keyword else r'[A-Za-z]+') + r')\s*([\d\:\.]+|S/T|NT)?', line_str, re.IGNORECASE)
            if m:
                lane, name, age, entry_time = m.group(1), m.group(3).strip(), m.group(4), m.group(5) if m.group(5) else "N/A"
                if lane.isdigit() and is_valid_swimmer_name(name):
                    entries.append({"Session": infer_session_number(current_event, current_session), "Swimmer": name.title(), "Age": age, "Event": current_event, "Heat": int(current_heat) if current_heat.isdigit() else current_heat, "Lane": int(lane), "Entry Time": entry_time, "Achieved Time": "", "Coach Notes": "", "Checked In": False, "Checked Out": False, "Seen Coach": False, "In Marshalling": False})
    return entries

# --- MEET CENTRE (Swim England) START LIST FORMAT ---
# Rows look like "H1 L3 (2) Lucy Shore S14 19 Crewe Flyers 5:11.11" and the PDF page has two columns of heats.
MC_ROW = re.compile(r"^(?:H(\d+)\s+)?L(\d+)\s+\((\d+)\)\s+(.+?)(?:\s*(S[BM]?\d{1,2}))?\s+(\d{1,2})\s+(.+?)\s+(\d+:\d{2}\.\d{2}|\d{1,3}\.\d{2}|NT|S/T)?\s*$")
MC_START = re.compile(r"^(?:H\d+\s+)?L\d+\s+\(\d+\)\s")

def pdf_to_lines(pdf):
    """Text lines from a PDF. Meet Centre start lists put two columns of heats on each page, so those pages are read
    left column then right column (plain extraction would mix the two). Any other PDF is read the normal way."""
    lines = []
    for page in pdf.pages:
        words = page.extract_words()
        half = page.width / 2
        _wt = {w["text"] for w in words}
        if "Finals" in _wt and "Heat" in _wt and any(t.startswith("HY-TEK") for t in _wt):
            # Hy-Tek heat sheet: two columns of heats per page. Read the left column, then the right column, word by word
            # (a team name or time can run a little past the middle, so words are placed by where they start).
            for _col in ([w for w in words if w["x0"] < half], [w for w in words if w["x0"] >= half]):
                _rows = {}
                for w in sorted(_col, key=lambda w: w["top"]):
                    _k = next((k for k in _rows if abs(k - w["top"]) < 3), w["top"])
                    _rows.setdefault(_k, []).append(w)
                lines.extend(" ".join(x["text"] for x in sorted(_rows[k], key=lambda x: x["x0"])) for k in sorted(_rows))
            continue
        if any(re.fullmatch(r"H-\d+", w["text"]) for w in words) and sum(1 for w in words if w["text"] == "Event") >= 1 and any(w["text"] == "Start" for w in words):
            # club 'Start List' printout (rows like 'H-1 L 1 Name 11 Club 2:18.63'): two events side by side. Heading lines stay whole, then left column, then right column
            _ev_tops = [w["top"] for w in words if w["text"] == "Event" or w["text"] == "L" or re.fullmatch(r"H-\d+", w["text"])]   # first heading OR first lane row (a carried-over heat starts a page with lane rows)
            _y = max(min(_ev_tops) - 1, 1)
            _head = [w for w in words if w["top"] < _y]
            _body = [w for w in words if w["top"] >= _y]
            _rows = {}
            for w in sorted(_head, key=lambda w: w["top"]):
                _k = next((k for k in _rows if abs(k - w["top"]) < 3), w["top"]); _rows.setdefault(_k, []).append(w)
            lines.extend(" ".join(x["text"] for x in sorted(_rows[k], key=lambda x: x["x0"])) for k in sorted(_rows))
            for _col in ([w for w in _body if w["x0"] < half], [w for w in _body if w["x0"] >= half]):
                _rows = {}
                for w in sorted(_col, key=lambda w: w["top"]):
                    _k = next((k for k in _rows if abs(k - w["top"]) < 3), w["top"]); _rows.setdefault(_k, []).append(w)
                lines.extend(" ".join(x["text"] for x in sorted(_rows[k], key=lambda x: x["x0"])) for k in sorted(_rows))
            continue
        lanes = [w for w in words if re.fullmatch(r"L\d", w["text"])]
        if any(w["x0"] < half for w in lanes) and any(w["x0"] > half for w in lanes):
            tops = [w["top"] for w in words if re.fullmatch(r"Event|H\d+", w["text"])]
            y = max(min(tops) - 1, 1) if tops else 1
            for box in ((0, 0, page.width, y), (0, y, half, page.height), (half, y, page.width, page.height)):
                t = page.crop(box).extract_text()
                if t: lines.extend(t.split("\n"))
        else:
            t = page.extract_text()
            if t: lines.extend(t.split("\n"))
    return lines

def parse_meet_centre_lines(lines, club_keyword):
    entries = []
    current_event, current_heat, current_session = None, "1", 1
    kw = club_keyword.strip().lower() if club_keyword else ""
    for line in lines:
        line_str = line.strip()
        if not line_str: continue
        sm = re.search(r"Session\s+(\d+)", line_str, re.IGNORECASE)
        if sm: current_session = int(sm.group(1))
        if re.match(r"Event\s+\d+", line_str, re.IGNORECASE):
            current_event = line_str
            continue
        m = MC_ROW.match(line_str)
        if not m or current_event is None: continue
        heat, lane, _seed, name, _cls, age, club, entry = m.groups()
        if heat: current_heat = heat
        if kw and kw not in club.lower(): continue
        if not is_valid_swimmer_name(name): continue
        entries.append({"_Club": club.strip(), "Session": infer_session_number(current_event, current_session), "Swimmer": name.strip().title(), "Age": age, "Event": current_event, "Heat": int(current_heat), "Lane": int(lane), "Entry Time": entry if entry else "N/A", "Achieved Time": "", "Coach Notes": "", "Checked In": False, "Checked Out": False, "Seen Coach": False, "In Marshalling": False})
    return entries

# --- ACCEPTED ENTRIES (sent to clubs before the gala) ---
# One block per club, then per swimmer: "Sophia Relph 08/02/13 Env.No - 0088" followed by one line per accepted event:
# "Event 402 Female 09 Yrs/Over 200m IM Comp.No 53 2:46.96 Session 04 (29/11/26 - Start at 09:30 am)".
# There are no heats or lanes yet, so Heat is left blank and Lane is 0 until the start lists are loaded.
ACC_SW = re.compile(r"^(.+?) (\d\d/\d\d/\d\d) Env\.No")
ACC_EV = re.compile(r"^Event (\d+) (.*?)\s*C ?omp\.No ?([\d ]*?)\s*(\d{1,2}:\d\d\.\d\d|\d{1,2}\.\d\d|\d:\d\d:\d\d\.\d\d)?\s*Session (\d+) \((\d\d)/(\d\d)/(\d\d) - Start at (\d\d:\d\d [ap]m)\)")

def _acc_year(yy):
    yy = int(yy)
    return 2000 + yy if yy <= 40 else 1900 + yy

def _fix_entry_time(t, desc, comp=""):
    """The accepted-entries report can run the Comp.No and the time together, in either direction.
    Up to 400m a time never has two-digit minutes, so an extra leading digit (Comp.No 10 + 1:24.33 read as 11:24.33) is dropped.
    From 800m a time is never faster than about 7:30 (800m) or 14:00 (1500m), so a time shorter than that has lost its first digit to the
    Comp.No (Comp.No 261 + 1:24.60 is Comp.No 26 + 11:24.60; Comp.No 91 + 0:38.89 is 10:38.89): the Comp.No's last digit goes back on the time."""
    tt = (t or "").strip()
    d = re.search(r"(\d+)\s*m\b", str(desc or ""), re.IGNORECASE)
    dist = int(d.group(1)) if d else 0
    m = re.match(r"^(\d{2}):(\d\d\.\d\d)$", tt)
    if m and dist and dist <= 400: return f"{int(m.group(1)[1])}:{m.group(2)}"
    if dist >= 800 and tt:
        def _secs(x):
            q = re.match(r"^(?:(\d{1,2}):)?(\d{1,2}):?(\d\d\.\d\d)?$", x)
            mm = re.match(r"^(\d{1,2}):(\d\d\.\d\d)$", x)
            if mm: return int(mm.group(1)) * 60 + float(mm.group(2))
            return float(x) if re.match(r"^\d{1,3}\.\d\d$", x) else None
        lo = 840 if dist >= 1500 else 450
        sec = _secs(tt)
        last = re.sub(r"\D", "", str(comp or ""))[-1:]
        if sec is not None and sec < lo and last:
            cand = last + tt
            cs = _secs(cand)
            if cs is not None and lo <= cs < 2400: return cand
    return tt

def acc_clubs(lines):
    """Club headings in an accepted-entries list with how many swimmers each has: {club: swimmers}."""
    club, seen = None, {}
    for raw in lines:
        l = raw.strip()
        if not l or l.startswith("Report generated"): continue
        m = ACC_SW.match(l)
        if m:
            if club: seen.setdefault(club, set()).add((m.group(1).strip(), m.group(2)))
            continue
        if re.fullmatch(r"[A-Za-z][A-Za-z .'&()/-]*", l) and not l.startswith(("Event", "Warriors")): club = l
    return {c: len(v) for c, v in sorted(seen.items(), key=lambda kv: kv[0].lower())}

def parse_acceptance_lines(lines, club_keyword, exact=False):
    """Read an accepted-entries list and keep the swimmers of one club. The club is picked by the Club Keyword: an exact match to a
    club heading wins (so 'Warrington' is not mixed up with 'Warrington W'), otherwise any heading containing the keyword."""
    _rg_stash_entries(lines)
    kw = (club_keyword or "").strip().lower()
    if not kw:
        st.session_state["_acc_need_club"] = True
        return []
    club, sw, recs = None, None, []
    for raw in lines:
        l = raw.strip()
        if not l or l.startswith("Report generated"): continue
        m = ACC_SW.match(l)
        if m:
            sw = (club, m.group(1).strip(), m.group(2))
            continue
        m = ACC_EV.match(l)
        if m and sw:
            recs.append((sw, m))
            continue
        if re.fullmatch(r"[A-Za-z][A-Za-z .'&()/-]*", l) and not l.startswith(("Event", "Warriors")):
            club = l
    clubs = sorted({r[0][0] for r in recs if r[0][0]})
    use = [c for c in clubs if c.lower() == kw] or ([] if exact else [c for c in clubs if kw in c.lower()])
    entries = []
    for (c, name, dob), m in recs:
        if c not in use or not is_valid_swimmer_name(name): continue
        en, desc, _comp, t, sess, dd, mm, yy, _start = m.groups()
        try:
            d0 = date(_acc_year(dob[6:8]), int(dob[3:5]), int(dob[0:2]))
            g = date(_acc_year(yy), int(mm), int(dd))
            age = str(g.year - d0.year - ((g.month, g.day) < (d0.month, d0.day)))
            birth_year = str(d0.year)   # kept so the County/Regional age can follow the cut-off-year setting
        except Exception:
            age, birth_year = "", ""
        t = _fix_entry_time(t, desc, _comp)
        if t.startswith("0:"): t = t[2:]
        entries.append({"Session": int(sess), "Swimmer": name.title(), "Age": age, "Birth Year": birth_year, "Event": f"Event {en} {desc}".strip(), "Heat": "", "Lane": 0,
                        "Entry Time": t if t else "N/A", "Achieved Time": "", "Coach Notes": "", "Checked In": False, "Checked Out": False, "Seen Coach": False, "In Marshalling": False})
    if entries:
        st.session_state["_import_note"] = (f"Accepted-entries list read for: {', '.join(use)}. Heats and lanes are not in this list, so they stay blank "
                                            f"until you load the start lists.")
    return entries

# --- ACCEPTED ENTRIES, "Version 1 Page 1 of 67" FORMAT (e.g. Speedo Manchester Snowpen 2026) ---
# Each page starts "Meet name" / "Accepted Entries". A club heading follows only where a new club begins (it is NOT repeated
# on the next page). Swimmer line: "Alba Vazzana 13" (the number is the 2-digit BIRTH YEAR, so 13 = 2013), then one line per event:
# "Event 101 Female 11 Yrs/Over 400m Freestyle 4:51.87 Session 01 - 19/12/26". No heats or lanes yet.
SN_SW = re.compile(r"^(.+?[A-Za-z)].*?) (\d\d)$")
SN_EV = re.compile(r"^Event (\d+) (.+?)\s+(\d{1,2}:\d\d\.\d\d|\d{1,3}\.\d\d|NT)?\s*Session (\d+) - (\d\d)/(\d\d)/(\d\d)\s*$")
SN_PAGE = re.compile(r"^Version \d+ Page \d+ of \d+$")

def is_snowpen_entries(lines):
    return sum(1 for l in lines[:400] if l.strip() == "Accepted Entries") >= 1 and any(SN_EV.match(l.strip()) for l in lines[:400])

def _snowpen_records(lines):
    """[(club, name, birth year 'yy', event match)] in the order of the list."""
    club, sw, recs, after_head = None, None, [], False
    for raw in lines:
        l = raw.strip()
        if not l or SN_PAGE.match(l): continue
        if l == "Accepted Entries":
            after_head = True
            continue
        m = SN_EV.match(l)
        if m:
            if sw: recs.append((sw[0], sw[1], sw[2], m))
            after_head = False
            continue
        m = SN_SW.match(l)
        if m and not l.startswith("Event"):
            sw = (club, m.group(1).strip(), m.group(2))
            after_head = False
            continue
        if after_head:   # the line under "Accepted Entries" that is not a swimmer is a new club heading
            club, sw, after_head = l, None, False
    return recs

def snowpen_clubs(lines):
    seen = {}
    for c, name, yy, _m in _snowpen_records(lines):
        if c: seen.setdefault(c, set()).add((name, yy))
    return {c: len(v) for c, v in sorted(seen.items(), key=lambda kv: kv[0].lower())}

def parse_snowpen_lines(lines, club_keyword, exact=False):
    _rg_stash_entries(lines)
    kw = (club_keyword or "").strip().lower()
    if not kw:
        st.session_state["_acc_need_club"] = True
        return []
    recs = _snowpen_records(lines)
    clubs = sorted({r[0] for r in recs if r[0]})
    use = [c for c in clubs if c.lower() == kw] or ([] if exact else [c for c in clubs if kw in c.lower()])
    entries, done = [], set()
    for c, name, yy, m in recs:
        if c not in use or not is_valid_swimmer_name(name): continue
        en, desc, t, sess, _dd, _mm, gyy = m.groups()
        if (name.lower(), en) in done: continue   # the list sometimes prints the same event twice
        done.add((name.lower(), en))
        desc = re.sub(r"(\d\d)\s*/Over", r"\1 Yrs/Over", desc)   # "09 /Over" and "09/Over" -> "09 Yrs/Over"
        birth_year = str(_acc_year(yy))
        age = str(_acc_year(gyy) - int(birth_year))   # age at 31 Dec of the gala year (the list gives no full birth date)
        t = (t or "").strip()
        entries.append({"Session": int(sess), "Swimmer": name.title(), "Age": age, "Birth Year": birth_year, "Event": f"Event {en} {desc}".strip(), "Heat": "", "Lane": 0,
                        "Entry Time": t if t and t != "NT" else "N/A", "Achieved Time": "", "Coach Notes": "", "Checked In": False, "Checked Out": False, "Seen Coach": False, "In Marshalling": False})
    if entries:
        st.session_state["_import_note"] = (f"Accepted-entries list read for: {', '.join(use)}. Heats and lanes are not in this list, so they stay blank "
                                            f"until you load the start lists.")
    return entries

def _hytek_session(en):
    """Hy-Tek lists carry no sessions. The 'Session starts at event no.' box (e.g. '1, 5, 20') says where each one begins."""
    try: starts = sorted({int(x) for x in re.findall(r"\d+", str(st.session_state.get("session_starts", "") or ""))})
    except Exception: starts = []
    return max(sum(1 for x in starts if x <= int(en)), 1)

def _hytek_session_note():
    return ("Sessions follow your 'Session starts at event no.' box." if re.search(r"\d", str(st.session_state.get("session_starts", "") or ""))
            else "The list has no sessions, so every swim is in Session 1 (fill in 'Session starts at event no.' to split them).")

def _hytek_birth_year(lines, age):
    """Hy-Tek lists give an age but no birth date. The age is as at the meet, so the birth year is the meet's year minus the age
    (right unless the birthday falls between the end of the meet and 31 Dec). It lets the County age setting work. '' if unknown."""
    try:
        ref = next(int(m.group(1)) for l in lines[:120] for m in [re.search(r"\bto\s+\d\d/\d\d/(\d{4})\b", l)] if m)
        return str(ref - int(age))
    except Exception:
        return ""

# --- HY-TEK MEET MANAGER "Team Entries - All Events" FORMAT ---
# Club heading, then one block per swimmer: " 5 Wade, Isla - Female - Age: 9 - Ind/Rel: 8 / 0" followed by lines of
# "#8 Girls 9-18 50 Breast 41.80 9/3" (event number, event, entry time, heat/lane). Sessions and birth dates are not in the list.
HT_SW = re.compile(r"^\s*\d+\s+(.+?)\s+-\s+(Female|Male)\s+-\s+Age:\s*(\d+)\s+-\s+Ind/Rel:\s*\d+\s*/\s*\d+\s*$")
HT_EV = re.compile(r"#(\d+)\s+((?:Girls|Boys|Women|Men|Female|Male|Mixed)\s+\d+-\d+\s+)(\d+)\s+(Free|Back|Breast|Fly|IM)\s+(NT|\d{1,2}:\d\d\.\d\d|\d{1,3}\.\d\d)\s+(\d+)/(\d+)")
HT_TOTAL = re.compile(r"Total Individual Entries:\s*(\d+)")

def is_hytek_entries(lines):
    return any("MEET MANAGER" in l.upper() and "HY-TEK" in l.upper() for l in lines[:40]) and any(HT_SW.match(l) for l in lines[:400])

def parse_hytek_entry_lines(lines, club_keyword):
    _rg_stash_entries(lines)
    kw = (club_keyword or "").strip().lower()
    if not kw:
        st.session_state["_acc_need_club"] = True
        return []
    club, sw, recs = None, None, []
    for raw in lines:
        l = raw.strip()
        if not l: continue
        m = HT_SW.match(l)
        if m:
            sw = (club, m.group(1).strip(), m.group(3))
            continue
        evs = list(HT_EV.finditer(l))
        if evs and sw:
            recs.extend((sw, e) for e in evs)
            continue
        if HT_TOTAL.search(l):
            sw = None
            continue
        # anything else that is not a page header can be a club heading (it is the line just before a club's first swimmer)
        if not re.search(r"MEET MANAGER|Team Entries|^If you don't|\d{2}/\d{2}/\d{4}", l):
            club = l
    clubs = sorted({r[0][0] for r in recs if r[0][0]})
    use = [c for c in clubs if c.lower() == kw] or [c for c in clubs if kw in c.lower()]
    entries = []
    for (c, name, age), m in recs:
        if c not in use: continue
        en, grp, dist, stroke, t, heat, lane = m.groups()
        if "," in name:
            sur, first = name.split(",", 1)
            name = f"{first.strip()} {sur.strip()}"
        entries.append({"Session": _hytek_session(en), "Swimmer": name.title(), "Age": age, "Birth Year": _hytek_birth_year(lines, age), "Event": f"Event {en} {grp}{dist}m {stroke}".strip(),
                        "Heat": int(heat), "Lane": int(lane), "Entry Time": "N/A" if t == "NT" else t, "Achieved Time": "", "Coach Notes": "",
                        "Checked In": False, "Checked Out": False, "Seen Coach": False, "In Marshalling": False})
    if entries:
        st.session_state["_import_note"] = (f"Hy-Tek entry list read for: {', '.join(use)}. Heats and lanes come from the list, so check them against "
                                            f"the final start lists. " + _hytek_session_note())
    return entries

# Hy-Tek "Meet Program" heat sheet: "Event 4 Girls 9-18 200 LC Meter IM", "Heat 2 of 7 Finals", then "lane Surname, First age Team seed".
# A heat that runs over a page break is headed "Heat 6 Finals (#4 Girls 9-18 200 LC Meter IM)" with no "of N".
HH_EVENT = re.compile(r"^Event\s+(\d+)\s+(Girls|Boys|Women|Men|Female|Male|Mixed)\s+(\d+-\d+)\s+(\d+)\s+(?:LC|SC)\s+Meter\s+(Freestyle|Backstroke|Breaststroke|Butterfly|IM)\s*$")
HH_HEAT = re.compile(r"^Heat\s+(\d+)(?:\s+of\s+\d+)?\s+Finals(?:\s+\(#(\d+)\s+.*\))?\s*$")
HH_ROW = re.compile(r"^(\d{1,2})\s+([^,]+),\s+(.+?)\s+(\d{1,2})\s+(\D.*?)\s+(NT|\d{1,2}:\d\d\.\d\d|\d{1,3}\.\d\d)\s*$")
_HH_STROKE = {"Freestyle": "Free", "Backstroke": "Back", "Breaststroke": "Breast", "Butterfly": "Fly", "IM": "IM"}

def is_hytek_heats(lines):
    return any("MEET MANAGER" in l.upper() and "HY-TEK" in l.upper() for l in lines[:400]) and any(HH_EVENT.match(l.strip()) for l in lines[:400]) and any(HH_HEAT.match(l.strip()) for l in lines[:400])

def parse_hytek_heat_lines(lines, club_keyword):
    _rg_stash(lines)
    kw = (club_keyword or "").strip().lower()
    if not kw:
        st.session_state["_acc_need_club"] = True
        return []
    events, cur, heat, entries = {}, None, None, []
    for raw in lines:
        l = raw.strip()
        m = HH_EVENT.match(l)
        if m:
            en, sex, grp, dist, stroke = m.groups()
            events[en] = f"Event {en} {sex} {grp} {dist}m {_HH_STROKE[stroke]}"
            cur = en
            continue
        m = HH_HEAT.match(l)
        if m:
            heat = int(m.group(1))
            if m.group(2) and m.group(2) in events: cur = m.group(2)
            continue
        m = HH_ROW.match(l)
        if m and cur and heat:
            lane, sur, first, age, team, seed = m.groups()
            if int(lane) > 10: continue
            entries.append({"_team": team.strip(), "Session": _hytek_session(cur), "Swimmer": f"{first.strip()} {sur.strip()}".title(), "Age": age, "Birth Year": _hytek_birth_year(lines, age), "Event": events[cur],
                            "Heat": heat, "Lane": int(lane), "Entry Time": "N/A" if seed == "NT" else seed, "Achieved Time": "", "Coach Notes": "",
                            "Checked In": False, "Checked Out": False, "Seen Coach": False, "In Marshalling": False})
    teams = {e["_team"] for e in entries}
    use = [t for t in teams if t.lower() == kw] or [t for t in teams if kw in t.lower()]
    entries = [{k: v for k, v in e.items() if k != "_team"} for e in entries if e["_team"] in use]
    if entries:
        st.session_state["_import_note"] = ("Hy-Tek heat sheet read. " + _hytek_session_note() +
                                            " If a newer heat sheet comes out, load it again to update heats and lanes.")
    return entries

# --- HY-TEK MEET MANAGER "Swimmers' Confirmation of Entry" FORMAT (e.g. Manchester Snow'pen) ---
# Club heading, then per swimmer "Alise Lea Sulaimana 15 (Year of Birth)" and lines like
# "Event 103 Female 50m Butterfly Comp.No 43 46.60 S01 20/12/25 - W/U 07.45am, Start 08.50am". Has birth year and session, but no heats or lanes.
CE_SW = re.compile(r"^(.+?)\s+(\d{2})\s+\(Year of Birth\)\s*$")
CE_EV = re.compile(r"^Event\s+(\d+)\s+(.+?)\s+Comp\.No\s+\d+\s+(NT|\d{1,2}:\d\d\.\d\d|\d{1,3}\.\d\d)\s+S(\d+)\s+\d\d/\d\d/(\d\d)\b")
CE_PAGE = re.compile(r"^Page\s+\d+\s+of\s+\d+\s*$")

def is_confirmation_entries(lines):
    return any("CONFIRMATION OF ENTRY" in str(l).upper() for l in lines[:40]) and any(CE_SW.match(str(l).strip()) for l in lines[:400])

def _ce_scan(lines):
    """[(club, name, birth yy, event no, event text, entry time, session, meet yy)] for every swim in a Confirmation of Entry list."""
    clean = [str(l).strip() for l in lines if str(l).strip() and not CE_PAGE.match(str(l).strip())]
    club, sw, recs = None, None, []
    for i, l in enumerate(clean):
        m = CE_SW.match(l)
        if m:
            sw = (club, m.group(1).strip(), int(m.group(2)))
            continue
        e = CE_EV.match(l)
        if e:
            if sw: recs.append((sw[0], sw[1], sw[2], e.group(1), e.group(2), e.group(3), int(e.group(4)), int(e.group(5))))
            continue
        if i + 1 < len(clean) and CE_SW.match(clean[i + 1]): club = l
    return recs

def parse_confirmation_lines(lines, club_keyword):
    _rg_stash_entries(lines)
    kw = (club_keyword or "").strip().lower()
    if not kw:
        st.session_state["_acc_need_club"] = True
        return []
    recs = _ce_scan(lines)
    def _tidy(d):
        d = re.sub(r"Breaststrok\b", "Breaststroke", d)
        return re.sub(r"Ov(\d)", r"Ov \1", d).strip()
    full = {r[3]: _tidy(r[4]) for r in recs if re.search(r"\d+m", r[4])}   # a few lines lose the distance ("Female Breaststroke"): use the same event's full name
    clubs = sorted({r[0] for r in recs if r[0]})
    use = [c for c in clubs if c.lower() == kw] or [c for c in clubs if kw in c.lower()]
    entries = []
    for club, name, yy, en, desc, t, sess, myy in recs:
        if club not in use: continue
        by = (2000 + yy) if yy <= myy else (1900 + yy)
        name = " ".join(w.capitalize() if w.islower() else w for w in name.split())
        entries.append({"Session": sess, "Swimmer": name, "Age": str(2000 + myy - by), "Birth Year": str(by), "Event": f"Event {en} " + (_tidy(desc) if re.search(r"\d+m", desc) else full.get(en, _tidy(desc))),
                        "Heat": "", "Lane": 0, "Entry Time": "N/A" if t == "NT" else t, "Achieved Time": "", "Coach Notes": "",
                        "Checked In": False, "Checked Out": False, "Seen Coach": False, "In Marshalling": False})
    if entries:
        st.session_state["_import_note"] = (f"Confirmation-of-entry list read for: {', '.join(use)}. Sessions and birth years come from the list. "
                                            f"Heats and lanes are not in it, so they stay blank until you load the heat sheet.")
    return entries

# --- RACE GUIDE VIEWER (same as the parents' app; used by the team manager app) ---
RG_CSS = """<style>
.rg-now { background:#7f1d1d; border:2px solid #fca5a5; border-radius:12px; padding:12px 14px; margin-bottom:14px; text-align:center; }
.rg-now b { color:#fff; font-size:1.1rem; } .rg-now span { color:#fecaca; font-size:0.85rem; }
.rg-heat { background:#1e293b; border-radius:12px; padding:10px 12px; margin-bottom:12px; border-left:5px solid #334155; }
.rg-heat-title { font-weight:800; color:#94a3b8; font-size:0.85rem; margin-bottom:6px; }
.rg-row { display:grid; grid-template-columns:34px 1fr auto; gap:8px; align-items:center; padding:6px 4px; border-top:1px solid #334155; font-size:0.95rem; }
.rg-lane { color:#64748b; font-weight:800; text-align:center; }
.rg-club { color:#94a3b8; font-size:0.78rem; }
.rg-time { color:#94a3b8; font-weight:700; text-align:right; }
.rg-res { color:#4ade80; font-weight:900; text-align:right; }
.rg-res.rg-bad { color:#f87171; }
.rg-ours { background:#3b2f06; border-left:4px solid #facc15; border-radius:6px; }
.rg-ours .rg-name { color:#facc15; font-weight:800; }
.st-key-rg_event label p, .st-key-rg_find label p, .st-key-rg_session label p, .st-key-rg_club label p, .st-key-rg_swimmer label p { color:#e2e8f0 !important; font-weight:700; }
.st-key-rg_event div[data-baseweb="select"] > div, .st-key-rg_club div[data-baseweb="select"] > div, .st-key-rg_swimmer div[data-baseweb="select"] > div { background:#1e293b !important; border:1px solid #475569 !important; }
.st-key-rg_event div[data-baseweb="select"] div, .st-key-rg_event div[data-baseweb="select"] span, .st-key-rg_club div[data-baseweb="select"] div, .st-key-rg_club div[data-baseweb="select"] span, .st-key-rg_swimmer div[data-baseweb="select"] div, .st-key-rg_swimmer div[data-baseweb="select"] span { color:#f8fafc !important; }
.st-key-rg_event div[data-baseweb="select"] svg, .st-key-rg_club div[data-baseweb="select"] svg, .st-key-rg_swimmer div[data-baseweb="select"] svg { fill:#f8fafc !important; }
</style>"""

def rg_key(n):
    return re.sub(r"[^a-z]", "", str(n).lower())

def rg_is_ours(r, ours):
    """A swim is ours if the swimmer's name is in `ours`, or name|club is (used when a club has been picked, so two people with the same name in different clubs are not mixed up)."""
    k = rg_key(r.get("swimmer"))
    return k in ours or (k + "|" + rg_key(r.get("club"))) in ours

def rg_event_title(ev):
    return re.sub(r"^Event\s+\d+\s*", "", str(ev), flags=re.IGNORECASE).strip(" -\u2013\u2014\t")

def rg_secs(t):
    """Entry time text to seconds for sorting ('1:05.30' -> 65.3); unknown times sort last."""
    m = re.match(r"^\s*(?:(\d+):)?(\d+(?:\.\d+)?)\s*$", str(t or ""))
    return (int(m.group(1) or 0) * 60 + float(m.group(2))) if m else 1e9

def rg_where(r):
    """'Heat 3 · Lane 4', or a note while only the entries are known (no heat sheet yet)."""
    return "Heats not out yet" if r.get("heat") is None else f"Heat {r.get('heat')} · Lane {r.get('lane')}"

def rg_heats_html(rows, ours):
    """HTML cards, one per heat, for the swims of ONE event. Swimmers in `ours` (name keys) are highlighted."""
    out, by_heat = [], {}
    for r in rows: by_heat.setdefault(r.get("heat"), []).append(r)
    n_heats = len(by_heat)
    for h in sorted(by_heat, key=lambda x: (x is None, x)):
        cells = []
        for r in sorted(by_heat[h], key=(lambda x: rg_secs(x.get("entry_time"))) if h is None else (lambda x: x.get("lane") or 0)):
            mine = rg_is_ours(r, ours)
            res = str(r.get("result_time") or "").strip()
            plc = str(r.get("placing") or "").strip()
            right = (f"<div class='rg-res{' rg-bad' if res.upper() in ('DQ', 'DNS', 'DNC', 'WD') else ''}'>{html_escape(res)}{(' · ' + html_escape(plc)) if plc else ''}</div>" if res
                     else f"<div class='rg-time'>{html_escape(str(r.get('entry_time') or ''))}</div>")
            cells.append(f"<div class='rg-row{' rg-ours' if mine else ''}'><div class='rg-lane'>{html_escape(str(r.get('lane') or ''))}</div>"
                         f"<div><div class='rg-name'>{'⭐ ' if mine else ''}{html_escape(str(r.get('swimmer') or ''))}</div>"
                         f"<div class='rg-club'>{html_escape(str(r.get('club') or ''))} · age {html_escape(str(r.get('age') or ''))}</div></div>{right}</div>")
        title = "ENTRIES (fastest first) · the heats are not out yet" if h is None else f"HEAT {h} of {n_heats}"
        out.append(f"<div class='rg-heat'><div class='rg-heat-title'>{title}</div>{''.join(cells)}</div>")
    return "".join(out)

@st.cache_data(ttl=25)
def load_race_guide(pin):
    """Every swim in this room's published race guide, or None if the table is missing. Pages through it: the database returns 1000 rows at a time."""
    rows, start = [], 0
    try:
        while True:
            r = (supabase.table("live_gala_data").select(MAIN_ROOM_COLS).eq("room_pin", str(pin)).neq("club", "")
                 .order("id").range(start, start + 999).execute())
            rows.extend(db_to_guide(x) for x in (r.data or []))
            if len(r.data or []) < 1000: break
            start += 1000
    except Exception:
        return None
    rows.sort(key=lambda g: (g["event_no"] if g["event_no"] is not None else 10**6, g["heat"] if g["heat"] is not None else 10**6, g["lane"] or 0, g["id"] or 0))
    return rows

def load_current_event(pin):
    """The event the Team Manager says the meet has reached (None if not set)."""
    try:
        r = supabase.table("gala_settings").select("current_event").eq("room_pin", str(pin)).execute()
        v = (r.data or [{}])[0].get("current_event")
        return int(v) if v is not None else None
    except Exception:
        return None

def render_race_guide(pin, our_names):
    st.markdown(RG_CSS, unsafe_allow_html=True)
    rows = load_race_guide(pin)
    if rows is None:
        st.info("The race guide is not available yet.")
        return
    if not rows:
        st.info("The race guide has not been published yet. It appears once the Team Manager has loaded the entries or the heat sheet.")
        return
    ours = {rg_key(n) for n in our_names}
    cur = load_current_event(pin)
    events = {}
    for r in rows: events.setdefault(r["event_no"], (r.get("event"), r.get("session") or 1))
    nos = sorted(events)
    st.caption(f"Last updated {datetime.now(ZoneInfo('Europe/London')):%H:%M:%S} · updates every 30 seconds · ⭐ = our swimmers")
    if cur in events:
        nxt = events.get(cur + 1)
        st.markdown(f"<div class='rg-now'><span>RACING NOW</span><br><b>Event {cur} · {html_escape(rg_event_title(events[cur][0]))}</b>"
                    f"{('<br><span>Up next: Event ' + str(cur + 1) + ' · ' + html_escape(rg_event_title(nxt[0])) + '</span>') if nxt else ''}</div>", unsafe_allow_html=True)

    # Pick your club (all its swimmers are highlighted), then optionally your swimmer (only they are highlighted, and their races are listed)
    clubs = sorted({str(r.get("club") or "").strip() for r in rows if str(r.get("club") or "").strip()}, key=str.lower)
    if "rg_club" not in st.session_state:
        _qc = st.query_params.get("gclub", "")
        if _qc not in clubs and ours:   # the room's own swimmers tell us which club this is
            _cnt = {}
            for r in rows:
                if rg_key(r.get("swimmer")) in ours and str(r.get("club") or "").strip(): _cnt[str(r["club"]).strip()] = _cnt.get(str(r["club"]).strip(), 0) + 1
            _qc = max(_cnt, key=_cnt.get) if _cnt else None
        st.session_state["rg_club"] = _qc if _qc in clubs else None
        _qs = st.query_params.get("gswim", "")
        if _qs: st.session_state["rg_swimmer"] = _qs
    if st.session_state.get("rg_club") not in clubs: st.session_state["rg_club"] = None
    club = st.selectbox("🏊 Your club", clubs, index=None, placeholder="Choose your club to highlight its swimmers", key="rg_club")
    names = sorted({str(r.get("swimmer") or "").strip() for r in rows if club and str(r.get("club") or "").strip() == club and str(r.get("swimmer") or "").strip()}, key=str.lower)
    if st.session_state.get("rg_swimmer") not in names: st.session_state["rg_swimmer"] = None
    swimmer = st.selectbox("Your swimmer", names, index=None, placeholder=(f"All {club} swimmers" if club else "Choose a club first"), key="rg_swimmer", disabled=not club)
    for _k, _v in (("gclub", club), ("gswim", swimmer)):
        try:
            if _v: st.query_params[_k] = _v
            elif _k in st.query_params: del st.query_params[_k]
        except Exception: pass
    if club:
        if swimmer: ours = {rg_key(swimmer) + "|" + rg_key(club)}
        else: ours = {rg_key(n) + "|" + rg_key(club) for n in names}
    if swimmer:
        mine_rows = sorted([r for r in rows if rg_is_ours(r, ours)], key=lambda r: r["event_no"])
        st.markdown(f"**{html_escape(swimmer)}: {len(mine_rows)} race{'s' if len(mine_rows) != 1 else ''}**")
        for r in mine_rows:
            icon = "✅" if cur and r["event_no"] < cur else "🔴" if r["event_no"] == cur else "⏳" if cur else ""
            st.markdown(f"<div class='rg-heat rg-ours'><div class='rg-heat-title'>{icon} EVENT {r['event_no']} · {html_escape(rg_event_title(r.get('event')))} · Session {r.get('session') or 1}</div>"
                        f"<div class='rg-club'>{rg_where(r)} · entry {html_escape(str(r.get('entry_time') or ''))}</div></div>", unsafe_allow_html=True)

    find = st.text_input("🔎 Find a swimmer or club", key="rg_find", placeholder="e.g. Isla or Warrington").strip().lower()
    if len(find) >= 2:
        hits = [r for r in rows if find in str(r.get("swimmer", "")).lower() or find in str(r.get("club", "")).lower()]
        if not hits:
            st.warning("No one found with that name.")
            return
        st.caption(f"{len(hits)} race{'s' if len(hits) != 1 else ''} found" + (" (showing the first 60)" if len(hits) > 60 else ""))
        for r in hits[:60]:
            mine = rg_is_ours(r, ours)
            icon = "✅" if cur and r["event_no"] < cur else "🔴" if r["event_no"] == cur else "⏳" if cur else ""
            st.markdown(f"<div class='rg-heat{' rg-ours' if mine else ''}'><div class='rg-heat-title'>{icon} EVENT {r['event_no']} · {html_escape(rg_event_title(r.get('event')))} · Session {r.get('session') or 1}</div>"
                        f"<div class='rg-name'>{'⭐ ' if mine else ''}<b>{html_escape(str(r.get('swimmer') or ''))}</b> <span class='rg-club'>{html_escape(str(r.get('club') or ''))}</span></div>"
                        f"<div class='rg-club'>{rg_where(r)} · entry {html_escape(str(r.get('entry_time') or ''))}</div></div>", unsafe_allow_html=True)
        return

    sessions = sorted({events[n][1] for n in nos})
    if st.session_state.get("rg_session") not in sessions:
        st.session_state["rg_session"] = events[cur][1] if cur in events else sessions[0]
    sess = st.radio("Session", sessions, horizontal=True, key="rg_session", format_func=lambda x: f"Session {x}")
    sess_nos = [n for n in nos if events[n][1] == sess]
    if st.session_state.get("rg_event") not in sess_nos:
        st.session_state["rg_event"] = cur if cur in sess_nos else sess_nos[0]
    def _label(n):
        mark = "✅ " if cur and n < cur else "🔴 " if n == cur else ""
        return f"{mark}Event {n} · {rg_event_title(events[n][0])}"
    if cur in events:
        def _jump(): st.session_state["rg_session"], st.session_state["rg_event"] = events[cur][1], cur
        st.button("📍 Jump to the race on now", on_click=_jump, key="rg_jump")
    ev = st.selectbox("Event", sess_nos, format_func=_label, key="rg_event")
    st.markdown(rg_heats_html([r for r in rows if r["event_no"] == ev], ours), unsafe_allow_html=True)

# --- RACE GUIDE: the whole meet (every club) from a Hy-Tek heat sheet, published for the parents' app ---
RACE_GUIDE_SQL = """create table if not exists race_guide (
  id bigserial primary key,
  room_pin text not null,
  event_no int, event text, session int, heat int, lane int,
  swimmer text, club text, age text, entry_time text,
  result_time text, "placing" text
);
create index if not exists race_guide_room on race_guide (room_pin, event_no, heat, lane);
alter table race_guide enable row level security;
create policy "parents read race_guide" on race_guide for select to anon using (true);
alter table gala_settings add column if not exists current_event int;"""

def hytek_programme_rows(lines, session_starts=""):
    """Every swim in a Hy-Tek heat sheet, all clubs: [{event_no, event, session, heat, lane, swimmer, club, age, entry_time}]."""
    try: starts = sorted({int(x) for x in re.findall(r"\d+", str(session_starts or ""))})
    except Exception: starts = []
    events, cur, heat, rows = {}, None, None, []
    for raw in lines:
        l = raw.strip()
        m = HH_EVENT.match(l)
        if m:
            en, sex, grp, dist, stroke = m.groups()
            events[en] = f"Event {en} {sex} {grp} {dist}m {_HH_STROKE[stroke]}"
            cur = en
            continue
        m = HH_HEAT.match(l)
        if m:
            heat = int(m.group(1))
            if m.group(2) and m.group(2) in events: cur = m.group(2)
            continue
        m = HH_ROW.match(l)
        if m and cur and heat:
            lane, sur, first, age, team, seed = m.groups()
            if int(lane) > 10: continue
            rows.append({"event_no": int(cur), "event": events[cur], "session": max(sum(1 for x in starts if x <= int(cur)), 1), "heat": heat, "lane": int(lane),
                         "swimmer": f"{first.strip()} {sur.strip()}".title(), "club": team.strip(), "age": age, "entry_time": "N/A" if seed == "NT" else seed})
    return rows

WS_ROW = re.compile(r"^(?:H-(\d+)\s+)?L\s*(\d+)\s+(.+?)\s+(\d{1,2})\s+(.+?)(?:\s+(\d+:\d{2}\.\d{2}|\d{1,3}\.\d{2}|NT|S/T))?\s*$")
def warriors_startlist_rows(lines):
    """Every swim in a club 'Start List' printout (Event 101 ... / H-1 L 1 Name 11 Club 2:18.63), all clubs: same row shape as hytek_programme_rows."""
    session, cur, ename, heat, last_lane, rows = 1, None, "", 1, 0, []
    for raw in lines:
        l = raw.strip()
        sm = re.search(r"Session\s+(\d+)", l, re.IGNORECASE)
        if sm and not l.lower().startswith("event"): session = int(sm.group(1)); continue
        em = re.match(r"^Event\s+(\d+)\s+(.+)$", l, re.IGNORECASE)
        if em:
            cur, ename, heat, last_lane = int(em.group(1)), f"Event {em.group(1)} {em.group(2).strip()}", 1, 0
            continue
        m = WS_ROW.match(l)
        if not m or cur is None: continue
        h, lane, name, age, club, seed = m.groups()
        if h: heat = int(h)
        elif int(lane) <= last_lane: heat += 1   # the 'H-4' label is dropped where a heat carries over a page break: lanes starting again = the next heat
        last_lane = int(lane)
        if int(lane) > 10: continue
        rows.append({"event_no": cur, "event": ename, "session": session, "heat": heat, "lane": int(lane), "swimmer": name.strip().title(), "club": club.strip(), "age": age,
                     "entry_time": "N/A" if (not seed or seed in ("NT", "S/T")) else seed})
    return rows

def heat_sheet_lines_from_url(url, likely_pdfs_only=False):
    """Lines of a Hy-Tek heat sheet from a web link. The link can be the PDF itself, a page that holds the sheet as text, or a page
    that links to it (a results page listing PDFs): same-site links and frames are followed, the likely ones (program / heat / start / session) first.
    likely_pdfs_only=True (used when loading a gala) only follows up to 6 PDF links that look like a heat sheet, so an ordinary results page is not slowed down."""
    def _read(u):
        resp = fetch_url_content(u)
        if resp.content[:5] == b"%PDF-" or "pdf" in resp.headers.get("content-type", "").lower():
            with pdfplumber.open(io.BytesIO(resp.content)) as _p: return pdf_to_lines(_p), None
        soup = BeautifulSoup(resp.text, "html.parser")
        return [l.strip() for l in soup.get_text("\n").split("\n") if l.strip()], soup
    lines, soup = _read(url)
    if is_hytek_heats(lines) or soup is None: return lines
    base, cands, seen = urlparse(url).netloc, [], {url}
    for tag in soup.find_all(["frame", "iframe", "a"]):
        href = tag.get("src") or tag.get("href")
        if not href: continue
        full = urljoin(url, href).split("#")[0]
        if full in seen or urlparse(full).netloc != base or not re.search(r"\.(pdf|html?)(\?|$)", full, re.IGNORECASE): continue
        seen.add(full)
        label = (tag.get_text(" ", strip=True) + " " + full).lower()
        likely = bool(re.search(r"program|heat|start|session", label))
        if likely_pdfs_only and not (likely and re.search(r"\.pdf(\?|$)", full, re.IGNORECASE)): continue
        cands.append((0 if likely else 1, len(cands), full))
    got = []
    for _, _, full in sorted(cands)[:(6 if likely_pdfs_only else 25)]:
        try: ln, _s = _read(full)
        except Exception: continue
        if is_hytek_heats(ln): got.extend(ln)
    return got or lines

def _ss_rows(entries):
    """Race guide rows from entries read by the Sportsystems readers (parse_html_soup / parse_meet_centre_lines) with club '' (every club)."""
    rows, seen = [], set()
    for e in entries:
        en = _evt_no(e.get("Event"))
        h = str(e.get("Heat", "") or "").strip()
        if en == -1 or not h.isdigit() or int(h) < 1: continue
        lane = safe_int(e.get("Lane"), 0)
        club = str(e.get("_Club") or "").strip()
        k = (en, int(h), lane, e.get("Swimmer"), club)
        if not lane or k in seen: continue
        seen.add(k)
        rows.append({"event_no": en, "event": e.get("Event"), "session": safe_int(e.get("Session"), 1), "heat": int(h), "lane": lane, "swimmer": e.get("Swimmer"),
                     "club": club, "age": safe_str(e.get("Age")), "entry_time": safe_str(e.get("Entry Time"))})
    return rows

def sportsystems_programme_from_url(url, only_events=None):
    """Every club's heats and lanes from a SPORTSYSTEMS 'Meet Results Service' site (frames of start-list pages): the same walk the Web Link
    loader makes (the page, its frames, then same-site .htm links), reading each page's start-list tables for ALL clubs. Returns (rows, meet name)."""
    visited, pages, rows, name = {url}, [url], [], None
    def _page(u):
        return BeautifulSoup(fetch_url_content(u).text, "html.parser")
    root = _page(url)
    _wrap = False   # a site whose page builds its menu with script (e.g. live.cityofmanchesterswimteam.co.uk/?page=SB4H201): the menu is the plain file before.htm
    if "page=" in (urlparse(url).query or "").lower() or (not root.find_all(["frame", "iframe"]) and not any(str(a["href"]).lower().endswith((".htm", ".html")) for a in root.find_all("a", href=True))):
        try:
            _bu = urljoin(url, "before.htm")
            _bs = _page(_bu)
            if any(re.search(r"\.htm$", str(a["href"]), re.IGNORECASE) for a in _bs.find_all("a", href=True)):
                url, root, _wrap = _bu, _bs, True
                visited.add(_bu); pages = [_bu]
        except Exception: pass
    name = extract_meet_name_from_soup(root)
    for fr in root.find_all(["frame", "iframe"]):
        if fr.get("src"):
            full = urljoin(url, fr.get("src"))
            if full not in visited: visited.add(full); pages.append(full)
    links = []
    for p in pages:
        try: ps = root if p == url else _page(p)
        except Exception: continue
        if not name: name = extract_meet_name_from_soup(ps)
        rows.extend(_ss_rows(parse_html_soup(ps, "")))
        for a in ps.find_all("a", href=True):
            full = urljoin(p, a["href"]).split("#")[0]
            if _wrap and a.get_text(strip=True).lower() != "start": continue   # only the start lists (heats and lanes), not the results pages
            if _wrap and only_events is not None:   # only the events asked for (the file name ends H<event number>.HTM)
                _fm = re.search(r"H(\d+)\.html?$", full.split("?")[0].rsplit("/", 1)[-1], re.IGNORECASE)
                if not _fm or int(_fm.group(1)) not in only_events: continue
            if urlparse(full).netloc == urlparse(url).netloc and full not in visited and full.lower().endswith((".htm", ".html")):
                links.append(full); visited.add(full)
    def _one(lk):
        try: return _ss_rows(parse_html_soup(_page(lk), ""))
        except Exception: return []
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=6) as _ex:
        for _r in _ex.map(_one, links[:(500 if _wrap else 300)]): rows.extend(_r)
    return rows, name

def _guide_rows(guide_pin, cols, club=None):
    """Rows of a published race guide (paged: the database returns 1000 at a time), optionally one club only."""
    out, start = [], 0
    keys = [c.strip() for c in cols.split(",")]
    while True:
        q = supabase.table("live_gala_data").select(MAIN_ROOM_COLS).eq("room_pin", str(guide_pin)).neq("club", "")
        if club: q = q.eq("club", club)
        r = q.order("id").range(start, start + 999).execute()
        out.extend({k: g.get(k) for k in keys} for g in (db_to_guide(x) for x in (r.data or [])))
        if len(r.data or []) < 1000: break
        start += 1000
    return out

def guide_clubs(guide_pin):
    """{club: number of swimmers} for a published race guide ({} if there is none)."""
    seen = {}
    for r in _guide_rows(guide_pin, "club,swimmer"):
        c = str(r.get("club") or "").strip()
        if c: seen.setdefault(c, set()).add(str(r.get("swimmer") or "").strip())
    return {c: len(v) for c, v in sorted(seen.items(), key=lambda kv: kv[0].lower())}

def room_from_guide(guide_pin, club):
    """Make a new room for ONE club out of the published race guide (every club's swims, heats and lanes are in it), so any club's
    team manager can set themselves up without a heat sheet. Returns (new PIN, error)."""
    rows = _guide_rows(guide_pin, "event,session,heat,lane,swimmer,age,entry_time", club)
    if not rows: return None, "No swims found for that club in the race guide."
    entries = [{"Session": r.get("session") or 1, "Swimmer": r.get("swimmer"), "Age": r.get("age") or "", "Event": r.get("event"),
                "Heat": r.get("heat") if r.get("heat") is not None else "", "Lane": r.get("lane") or 0, "Entry Time": r.get("entry_time") or "N/A", "Achieved Time": "", "Coach Notes": "",
                "Checked In": False, "Checked Out": False, "Seen Coach": False, "In Marshalling": False} for r in rows]
    df, _merged = merge_same_swim_events(clean_import(entries))
    pin, err = create_room(df, "")
    if not pin: return None, err
    save_room_club(pin, club)
    st.session_state["_tm_guide_pin"] = str(guide_pin)
    try: save_room_meet(pin, load_room_meet(guide_pin))
    except Exception: pass
    return pin, None

def sync_room_from_guide(room_pin, guide_pin, club):
    """After the heat sheet is published, give a club's room its heats and lanes (and any new swims) from the race guide. Attendance,
    ticks and times stay as they are. Returns a message."""
    rows = [r for r in _guide_rows(guide_pin, "event,session,heat,lane,swimmer,age,entry_time", club) if r.get("heat") is not None]
    if not rows: return "The race guide has no heats for your club yet. Try again once the heat sheet has been loaded."
    entries = [{"Session": r.get("session") or 1, "Swimmer": r.get("swimmer"), "Age": r.get("age") or "", "Event": r.get("event"), "Heat": r.get("heat"),
                "Lane": r.get("lane") or 0, "Entry Time": r.get("entry_time") or "N/A", "Achieved Time": "", "Coach Notes": "",
                "Checked In": False, "Checked Out": False, "Seen Coach": False, "In Marshalling": False} for r in rows]
    new_df, _m = merge_same_swim_events(clean_import(entries))
    room_now = fetch_room(room_pin)
    pl = plan_update(room_now, new_df)
    if pl["matched"] == 0: return "None of the swims matched your room. Check the guide PIN and your club."
    err = apply_room_updates(pl["updates"]) if pl["updates"] else None
    if not err and len(pl["to_add"]):
        _u = str(room_now["gala_url"].iloc[0]) if "gala_url" in room_now.columns and not room_now.empty and pd.notna(room_now["gala_url"].iloc[0]) else ""
        err = add_rows_to_room(room_pin, pl["to_add"], _u)
    if err: return f"The update did not finish: {err}. It is safe to press it again."
    st.session_state["gala_df"] = fetch_room(room_pin)
    return f"Heats and lanes updated for {pl['matched']} swims" + (f", {len(pl['to_add'])} new swims added" if len(pl["to_add"]) else "") + "."

def plan_results_for_room(room_df, guide_rows):
    """Times and placings the main gala has for a club's swims that the club room does not have yet. room_df: the club room (fetch_room shape);
    guide_rows: that club's rows from the main gala ({event_no, swimmer, result_time, placing}). Swims match on swimmer name + event number.
    Where the room already holds a different time (a coach's), the official time replaces it and the coach's goes into Coach Notes.
    Returns [(room row id, {db fields})]."""
    if room_df is None or room_df.empty: return []
    have = {}
    for _, r in room_df.iterrows():
        n = _evt_no(r["Event"])
        if n != -1: have.setdefault((_name_key(r["Swimmer"]), n), r)
    out = []
    for g in guide_rows:
        t, pl = str(g.get("result_time") or "").strip(), str(g.get("placing") or "").strip()
        if not (t or pl) or g.get("event_no") is None: continue
        r = have.get((_name_key(g.get("swimmer")), int(g["event_no"])))
        if r is None or r.get("id") is None: continue
        f = {}
        cur_t, cur_p = str(r.get("Achieved Time") or "").strip(), str(r.get("Placement") or "").strip()
        if t and t != cur_t:
            f["achieved_time"] = t
            if cur_t and cur_t.lower() not in ("nan", "none"):
                note = str(r.get("Coach Notes") or "").strip()
                if "nan" == note.lower(): note = ""
                if f"Coach logged: {cur_t}" not in note: f["coach_notes"] = (note + " | " if note else "") + f"Coach logged: {cur_t}"
        if pl and pl != cur_p: f["official_placement"] = pl
        if f: out.append((r["id"], f))
    return out

def sync_results_to_room(room_pin, guide_pin, club):
    """Copy the main gala's official times and placings for this club into the club's room. Returns how many swims changed (None on a problem)."""
    try:
        rows = _guide_rows(guide_pin, "event_no,swimmer,result_time,placing", club)
        _rd = st.session_state.get("gala_df")   # the room as already on screen: no second read of it
        ups = plan_results_for_room(_rd if (_rd is not None and not _rd.empty and "id" in _rd.columns) else fetch_room(room_pin), rows)
        if ups and apply_room_updates(ups) is not None: return None
        return len(ups)
    except Exception:
        return None

def existing_club_room(gala_name, club):
    """PIN of a room already made for this club at this gala (rooms carry the gala's name and the club), else ''. A room with no swims left does not count."""
    if not str(gala_name or "").strip() or not str(club or "").strip(): return ""
    try:
        for x in (supabase.table("gala_settings").select("room_pin").eq("meet_name", str(gala_name).strip()).eq("club_keyword", str(club).strip()).execute().data or []):
            k = str(x["room_pin"])
            if supabase.table("live_gala_data").select("id").eq("room_pin", k).limit(1).execute().data: return k
    except Exception: pass
    return ""

def tm_guide_pin_for_room():
    """The main gala a club room was made from: remembered this session, from the link, or the gala whose name matches the room's name."""
    gp = str(st.session_state.get("tm_sync_pin") or st.session_state.get("_tm_guide_pin") or st.query_params.get("guide", "") or "").strip()   # a PIN typed in the ⚙️ menu wins
    if gp: return gp
    nm = str(st.session_state.get("meet_name") or "").strip()
    if nm and nm != "Swim Gala Live":
        try:   # two small look-ups (the gala names saved by PIN, then one row each to tell a gala from a club room), not a read of every gala
            pins = [str(x["room_pin"]) for x in (supabase.table("gala_settings").select("room_pin").eq("meet_name", nm).execute().data or [])]
            hit = [k for k in pins if (supabase.table("live_gala_data").select("id").eq("room_pin", k).neq("club", "").limit(1).execute().data or [])]
            if len(hit) == 1:
                st.session_state["_tm_guide_pin"] = hit[0]
                return hit[0]
        except Exception: pass
    return ""

def get_unique_guide_pin():
    """A 5-digit PIN used by no room and no race guide. None if that could not be checked."""
    for _ in range(20):
        cand = str(random.randint(10000, 99999))
        try:
            a = supabase.table("live_gala_data").select("id").eq("room_pin", cand).limit(1).execute()
        except Exception:
            return None
        if not a.data: return cand
    return None

def delete_pin_data(pin):
    """Delete everything held under ONE PIN (a main gala room or a club room): its swims, county/regional times, gala name and room settings. Returns the number of swims removed."""
    pin = str(pin).strip()
    n = len(supabase.table("live_gala_data").delete().eq("room_pin", pin).execute().data or [])
    for t in ("target_times", "gala_settings", "room_settings"):
        try: supabase.table(t).delete().eq("room_pin", pin).execute()
        except Exception: pass
    st.session_state.pop("_gl_cache", None)
    if str(st.session_state.get("_gala_open_pin") or "") == pin:
        for k in ("_gala_open_pin", "_gala_open_name"): st.session_state.pop(k, None)
    if str(st.session_state.get("room_pin") or "") == pin:
        st.session_state["room_pin"] = None; st.session_state["gala_df"] = pd.DataFrame(); st.session_state["target_df"] = pd.DataFrame()
    return n

def guide_list(force=False):
    """The galas that already have a race guide: [(pin, name, swims, has_heats)], newest first. Kept in the session; force=True re-reads it."""
    if not force and "_gl_cache" in st.session_state: return st.session_state["_gl_cache"]
    agg, out = {}, []
    try:
        _from = 0
        while _from < 30000:
            _r = supabase.table("live_gala_data").select("id,room_pin,heat").neq("club", "").order("id").range(_from, _from + 999).execute().data or []
            for g in _r:
                a = agg.setdefault(str(g["room_pin"]), [0, False, 0])
                a[0] += 1; a[1] = a[1] or str(g.get("heat") or "").strip().isdigit(); a[2] = max(a[2], int(g["id"]))
            if len(_r) < 1000: break
            _from += 1000
        _names = {}
        try:
            for g in (supabase.table("gala_settings").select("room_pin,meet_name").in_("room_pin", list(agg)).execute().data or [] if agg else []): _names[str(g["room_pin"])] = str(g.get("meet_name") or "").strip()
        except Exception: pass
        out = [(k, _names.get(k, ""), v[0], v[1]) for k, v in sorted(agg.items(), key=lambda kv: -kv[1][2])]
    except Exception:
        out = []
    st.session_state["_gl_cache"] = out
    return out

def rg_publish_ui(pin, kp):
    """Race-guide publisher: a heat sheet PDF or a link, the session starts, then Publish. pin=None means a guide with no room
    and no club: it gets a new PIN, or a PIN typed in to update an earlier guide."""
    _src = st.radio("Entries list / heat sheet from", ["PDF", "Web link"], horizontal=True, key=kp + "_src")
    _f, _u = None, ""
    if _src == "PDF": _f = st.file_uploader("Entries list or heat sheet PDF", type=["pdf"], key=kp + "_pdf")
    else: _u = st.text_input("Link to the heat sheet (the PDF, or the results page that lists it)", key=kp + "_url").strip()
    _ss = ""   # session start numbers are not asked for any more
    _pin_in, _gname = "", ""
    _lab = {}
    if pin is None:
        _gl = guide_list()
        if _gl:
            _lab = {f"{(n or 'No name yet')} · PIN {k} · {c} swims · {'heats loaded' if h else 'entries only'}": (k, n) for k, n, c, h in _gl}
            def _pick_gala():
                _v = _lab.get(st.session_state.get(kp + "_pick"))
                if _v: st.session_state[kp + "_pin"], st.session_state[kp + "_name"], st.session_state["_gala_open_pin"], st.session_state["_gala_open_name"] = _v[0], _v[1], _v[0], (_v[1] or "")
            st.selectbox("Update an existing gala", list(_lab), index=None, placeholder="Pick one to update it (or leave empty for a new gala)", key=kp + "_pick", on_change=_pick_gala)
        _gname = st.text_input("Gala name (optional)", placeholder="Filled in from the PDF when it names the meet. Type it if not.", key=kp + "_name").strip()
        _pk = st.session_state.get(kp + "_pick")
        _pin_in = str((_lab.get(_pk) or ("",))[0]).strip() if _pk else ""   # the gala picked in the drop-down above, read from the drop-down itself on every run; empty = a new gala
        if _pk and not _pin_in: st.warning("That gala is not in the list any more (the list has changed). Pick it again in the drop-down above before pressing the button, so a new gala is not made by mistake.")
    if pin is None and _pin_in and _gname and st.button("💾 Save the gala name only", key=kp + "_savename"):
        if save_room_meet(_pin_in, _gname):
            st.session_state.pop("_gl_cache", None)
            st.success(f"Gala name saved for guide {_pin_in}: {_gname}")
        else: st.error("Could not save the name (the gala_settings table needs its meet_name column).")
    _ssname = ""
    if st.session_state.get(kp + "_flash"): (st.success if st.session_state[kp + "_flash"][0] else st.error)(st.session_state[kp + "_flash"][1])
    if st.button("🏁 Update this gala" if (pin is None and _pin_in) else "🏁 Create room", key=kp + "_go", disabled=((_f is None if _src == "PDF" else not _u) or (pin is None and bool(st.session_state.get(kp + "_pick")) and not _pin_in))):
        st.session_state.pop(kp + "_flash", None)
        try:
            with st.spinner("Reading the heat sheet..."):
                if _src == "PDF":
                    _f.seek(0)
                    with pdfplumber.open(_f) as _p: _ln = pdf_to_lines(_p)
                else: _ln = heat_sheet_lines_from_url(_u)
            _rows = hytek_programme_rows(_ln, _ss) if is_hytek_heats(_ln) else entries_programme_rows(_ln)
            if not _rows and any(MC_START.match(str(l).strip()) for l in _ln): _rows = _ss_rows(parse_meet_centre_lines(_ln, ""))   # Sportsystems start-list PDF/text, every club
            if not _rows: _rows = warriors_startlist_rows(_ln)   # a club 'Start List' printout (H-1 / L 1 rows)
            if not _rows and _src != "PDF":   # a Sportsystems Meet Results Service site: walk its pages
                with st.spinner("Reading the heats and lanes from the results site (this can take a minute)..."):
                    _rows, _ssname = sportsystems_programme_from_url(_u)
                _ssname = _ssname if (_ssname and _good_meet_name(_ssname)) else ""
        except Exception as _e:
            _rows = []
            st.error(f"Could not read that {'PDF' if _src == 'PDF' else 'link'}: {_e}")
        if not _rows:
            st.warning("⚠️ No races were found. This needs a Hy-Tek heat sheet (the 'Meet Program' with Event / Heat / lane rows) or an entries list (accepted entries / confirmation of entry)" + (", or a page that links to it." if _src != "PDF" else "."))
        else:
            _rows = list({(r["event_no"], r["heat"], r["lane"], r["swimmer"] if r["heat"] is None else "", r["club"] if r["heat"] is None else ""): r for r in _rows}.values())
            _pn = pin or _pin_in or get_unique_guide_pin()
            _entries_only = any(r["heat"] is None for r in _rows)
            if _pn and not _entries_only and (pin or _pin_in):   # a heat sheet has no session numbers: keep the ones the entries list already gave each event
                try:
                    _sess = {int(g["event_no"]): g.get("session") for g in _guide_rows(_pn, "event_no,session") if g.get("session")}
                    for r in _rows:
                        if int(r["event_no"]) in _sess: r["session"] = _sess[int(r["event_no"])]
                except Exception: pass
            if _pn and _entries_only and (pin or _pin_in):
                try:
                    _have = {int(g["event_no"]) for g in _guide_rows(_pn, "event_no,heat") if g.get("heat") is not None}
                except Exception: _have = set()
                _rows = [r for r in _rows if r["heat"] is not None or int(r["event_no"]) not in _have]
            if not _pn: st.error("Could not set up a PIN (connection problem, or the race_guide table is missing - run the SQL once). Nothing was published.")
            else:
                _ok, _msg = publish_race_guide(_pn, _rows, replace_all=not (pin or _pin_in))
                if _ok: st.session_state.pop("_gl_cache", None)
                if _ok and pin is None:
                    _nm = _gname or acc_meet_name(_ln) or _ssname
                    st.session_state["_gala_open_name"] = _nm or ""
                    if _nm:
                        save_room_meet(_pn, _nm)
                        _msg += f" Gala name: {_nm}."
                if _ok and pin is None:
                    st.session_state[kp + "_last"] = _pn
                    st.session_state["_gala_open_pin"] = str(_pn)
                    st.session_state[kp + "_flash"] = (True, _msg)
                    st.rerun()   # the buttons that need a gala appear now; the message above is kept across the rerun
                (st.success if _ok else st.error)(_msg)
    if pin is None and (st.session_state.get("_gala_open_pin") or st.session_state.get(kp + "_last")):
        _lp = st.session_state.get("_gala_open_pin") or st.session_state[kp + "_last"]   # the gala that is open now (just created or picked)
        st.markdown(f"**Gala PIN: {_lp}** (parents enter this. To update this gala later, pick it in the drop-down above)")
        _pu = str(st.secrets.get("PARENTS_APP_URL", "")).strip().rstrip("/")
        if _pu: st.code(f"{_pu}/?pin={_lp}&view=guide", language=None)
        else: st.caption("Parents open the parents' app, enter this PIN and pick Race guide. (Add PARENTS_APP_URL to the secrets to show a ready-made link here.)")
        _tu = str(st.secrets.get("TM_APP_URL", "")).strip().rstrip("/")
        if _tu:
            st.caption("Team managers (they pick this gala, then their club)")
            st.code(f"{_tu}/?guide={_lp}", language=None)

if not st.session_state.get("room_pin"):
    with _rg_slot.expander("🏁 Main gala room - all clubs (no club needed)"):
        rg_publish_ui(None, "rgo")
        st.divider()
        st.markdown("**📡 Live results**")
        _rg_live_holder = st.container()   # filled in once rg_live_ui is defined further down

def hytek_clubs(lines):
    """Clubs in a Hy-Tek entry list (club headings) or heat sheet (team names on the rows) with their swimmer counts: {club: swimmers}."""
    seen = {}
    if is_confirmation_entries(lines):
        for r in _ce_scan(lines):
            if r[0]: seen.setdefault(r[0], set()).add((r[1], r[2]))
    elif is_hytek_entries(lines):
        club = None
        for raw in lines:
            l = raw.strip()
            if not l or HT_EV.search(l) or HT_TOTAL.search(l): continue
            if HT_SW.match(l):
                if club: seen.setdefault(club, set()).add(l)
            elif not re.search(r"MEET MANAGER|Team Entries|^If you don't|\d{2}/\d{2}/\d{4}", l): club = l
    elif is_hytek_heats(lines):
        for raw in lines:
            m = HH_ROW.match(raw.strip())
            if m: seen.setdefault(m.group(5).strip(), set()).add((m.group(2), m.group(3)))
    return {c: len(v) for c, v in sorted(seen.items(), key=lambda kv: kv[0].lower())}

def parse_any_lines(lines, club_keyword):
    """Use the Meet Centre reader when the text is in that format, otherwise the original Sportsystems reader."""
    if is_confirmation_entries(lines):
        return parse_confirmation_lines(lines, club_keyword)
    if is_hytek_entries(lines):
        return parse_hytek_entry_lines(lines, club_keyword)
    if is_hytek_heats(lines):
        return parse_hytek_heat_lines(lines, club_keyword)
    if any(ACC_SW.match(l.strip()) for l in lines[:600]):
        return parse_acceptance_lines(lines, club_keyword)
    if is_snowpen_entries(lines):
        return parse_snowpen_lines(lines, club_keyword)
    if any(MC_START.match(l.strip()) for l in lines):
        return parse_meet_centre_lines(lines, club_keyword)
    return parse_text_lines(lines, club_keyword)

def time_to_seconds(t_str):
    if not t_str or str(t_str).strip().upper() in ["N/A", "S/T", "NT", "", "-", "—", "NONE", "DQ", "DNC", "WD", "WITHDRAWN"]: return None
    t_str = re.sub(r'[^\d:\.]', '', str(t_str).strip())
    if not t_str: return None
    try:
        if t_str.isdigit():
            if len(t_str) >= 5: return int(t_str[:-4]) * 60 + int(t_str[-4:-2]) + (int(t_str[-2:]) / 100.0)
            elif len(t_str) >= 3: return int(t_str[:-2]) + (int(t_str[-2:]) / 100.0)
            else: return float(t_str)
        parts = re.split(r'[:\.]', t_str)
        if len(parts) == 3: return float(parts[0]) * 60 + float(parts[1]) + float(parts[2].ljust(2,'0')[:2]) / 100.0
        elif len(parts) == 2:
            ms_val = parts[1].ljust(2,'0')[:2]
            if ":" in t_str or len(parts[0]) < 3: return float(parts[0]) * 60 + float(parts[1]) if ":" in t_str else float(parts[0]) + float(ms_val) / 100.0
            else: return int(parts[0][:-2]) * 60 + int(parts[0][-2:]) + float(ms_val) / 100.0
        elif len(parts) == 1: return float(parts[0])
    except Exception: return None
    return None

def seconds_to_time(sec):
    if sec is None or sec < 0: return "N/A"
    return f"{int(sec // 60)}:{sec % 60:05.2f}" if sec >= 60 else f"{sec % 60:05.2f}"

def format_time_input(t_str):
    if not t_str or str(t_str).strip().lower() in ["", "none", "nan"]: return ""
    sec = time_to_seconds(t_str)
    return seconds_to_time(sec) if sec is not None else str(t_str)

def calculate_variance(achieved_sec, target_sec):
    if achieved_sec is None or target_sec is None: return "N/A"
    diff = achieved_sec - target_sec
    if diff < 0: return f"✅ -{seconds_to_time(abs(diff))}" 
    elif diff > 0: return f"🔺 +{seconds_to_time(abs(diff))}" 
    else: return f"⏸️ 0.00"

def get_target_analysis(row, target_df, has_targets, multiline=True):
    ach_sec, ent_sec = time_to_seconds(row.get('Achieved Time')), time_to_seconds(row.get('Entry Time'))
    c_sec, r_sec = None, None
    if has_targets:
        match = target_df[(target_df['Gender'] == extract_gender(row.get('Event', ''))) & (target_df['Age'] == target_age(row)) & (target_df['Event'].str.lower() == extract_standard_event(row.get('Event', '')).lower())]
        if not match.empty:
            c_sec = time_to_seconds(match.iloc[0].get('County_Time', ""))
            r_sec = time_to_seconds(match.iloc[0].get('Regional_Time', ""))
            
    separator = "<br>" if multiline else " | "
            
    if ach_sec is not None:
        res = []
        v = calculate_variance(ach_sec, ent_sec)
        if v and v != "N/A": res.append(f"PB: {v}")
        if has_targets:
            v_c, v_r = calculate_variance(ach_sec, c_sec), calculate_variance(reg_basis(ach_sec, row), r_sec)
            if v_c and v_c != "N/A": res.append(f"County: {v_c}")
            if v_r and v_r != "N/A": res.append(f"Region: {v_r}")
        return separator.join(res) if res else "Logged"
    else:
        if has_targets:
            res = []
            v_c, v_r = calculate_variance(ent_sec, c_sec), calculate_variance(reg_basis(ent_sec, row), r_sec)
            if v_c and v_c != "N/A": res.append(f"County: {v_c}")
            if v_r and v_r != "N/A": res.append(f"Region: {v_r}")
            return separator.join(res) if res else "No Targets"
        return ""

def _name_tokens(name):
    return re.sub(r"[^a-z\s\-']", " ", str(name).lower()).split()

def match_placements(room_rows, found):
    """room_rows: list of dicts (id, swimmer, event, official_placement). found: list of (evt_num, raw_stroke, swimmer_name, badge)
    from the results pages. A result matches a swimmer only when the FIRST and LAST name are exactly equal (middle names are ignored,
    so 'Horia Mazni' still matches 'Horia Constantin Mazni' but 'Ann Smith' never matches 'Joann Smithson'), and the event number
    matches. If a results page has no event number, the stroke (e.g. '200m IM') is used instead.
    Returns (matched_row_count, {badge: [ids that need updating]})."""
    prepared = []
    for r in room_rows:
        t = _name_tokens(r.get("swimmer", ""))
        if len(t) >= 2:
            prepared.append((r, t[0], t[-1], get_event_num(r.get("event", "")), (extract_standard_event(r.get("event", "")) or "").lower()))
    matched, to_update, seen = 0, {}, set()
    for evt_num, raw_stroke, swimmer_name, badge, *_ag in found:
        t = _name_tokens(swimmer_name)
        if len(t) < 2: continue
        first, last = t[0], t[-1]
        stroke = (extract_standard_event(raw_stroke) or "").lower()
        hits = [r for (r, f, l, en, es) in prepared if f == first and l == last and evt_num and str(en) == str(evt_num)]
        if not hits and stroke:
            hits = [r for (r, f, l, en, es) in prepared if f == first and l == last and es == stroke]
        for r in hits:
            if r["id"] in seen: continue
            seen.add(r["id"]); matched += 1
            if str(r.get("official_placement") or "") != badge:
                to_update.setdefault(badge, []).append(r["id"])
    return matched, to_update

def target_parts(row, target_df, has_targets):
    """Overview columns: (vs entry time, vs county time, vs regional time). Same maths as get_target_analysis, one value per column.
    A leading warning sign on the first value means the logged time is more than 25% away from the entry time (likely a typo)."""
    ach_sec, ent_sec = time_to_seconds(row.get('Achieved Time')), time_to_seconds(row.get('Entry Time'))
    c_sec, r_sec = None, None
    if has_targets:
        match = target_df[(target_df['Gender'] == extract_gender(row.get('Event', ''))) & (target_df['Age'] == target_age(row)) & (target_df['Event'].str.lower() == extract_standard_event(row.get('Event', '')).lower())]
        if not match.empty:
            c_sec = time_to_seconds(match.iloc[0].get('County_Time', ""))
            r_sec = time_to_seconds(match.iloc[0].get('Regional_Time', ""))
    clean = lambda v: "" if v in (None, "N/A") else v
    logged = ach_sec is not None
    base = ach_sec if logged else ent_sec
    v_entry = clean(calculate_variance(ach_sec, ent_sec)) if logged else ""
    suspect = bool(logged and time_check(row.get('Achieved Time'), row.get('Entry Time')))
    if suspect: v_entry = f"⚠️ {v_entry}".strip()
    v_c = clean(calculate_variance(base, c_sec)) if has_targets else ""
    v_r = clean(calculate_variance(reg_basis(base, row), r_sec)) if has_targets else ""
    return v_entry, v_c, v_r, suspect

# --- SMART TM PLACEMENT SCRAPER ENGINE ---
def parse_mcr_results_page(html, evt_no, club_keyword=""):
    """One results page of a Manchester-style site (Sportsystems pages behind a script menu, e.g. RB4H201.HTM). Each page lists every swimmer in several
    tables (the overall 'Open Age Group', then one table per age group, plus a para 'Combined' table). The placing wanted is the AGE GROUP one: the smallest
    table a swimmer is in, apart from Open (Open only if that is the only one). The event number comes from the file name (the page never prints it).
    Returns (found, official) in the same shape as scrape_results_pages."""
    soup = BeautifulSoup(html, "html.parser")
    tabs, cur, cols = [], None, {}
    for el in soup.find_all(["h3", "tr"]):
        if el.name == "h3":
            cur = {"title": el.get_text(" ", strip=True), "rows": []}; tabs.append(cur); cols = {}; continue
        if cur is None: continue
        cells = [td.get_text(strip=True) for td in el.find_all("td")]
        if el.find("td", class_="t2") and "Place" in cells and "Name" in cells:
            cols = {c: i for i, c in enumerate(cells)}; continue
        if not cols or len(cells) < len(cols) - 1: continue
        def _c(n):
            i = cols.get(n)
            return cells[i] if i is not None and i < len(cells) else ""
        nm, tm, pl = _c("Name"), _c("Time"), _c("Place").rstrip(".")
        if not nm or (club_keyword and club_keyword.strip().lower() not in " ".join(cells).lower()): continue
        cur["rows"].append((int(pl) if pl.isdigit() else None, nm, tm))
    best, official, seen = {}, [], set()
    for t in tabs:
        low = t["title"].lower()
        if "combined" in low or "multi-class" in low or "declared" in low: continue
        is_open = low.startswith("open")
        n = sum(1 for r in t["rows"] if r[0] is not None)
        for place, nm, tm in t["rows"]:
            if place is not None:
                rank = (1 if is_open else 0, 1 if "under" in low else 0, n)   # Open last; a '16 Yrs/Under' table is an extra category, so the real age group (15/16 Yrs) wins even when it is the same size
                if nm not in best or rank < best[nm][0]: best[nm] = (rank, place, (re.sub(r"\s*Age\s*Group.*$", "", t["title"], flags=re.IGNORECASE).strip() if re.search(r"age\s*group", t["title"], re.IGNORECASE) else ""))   # a finals page has just 'Full Results': no age group
            if nm not in seen:
                if re.fullmatch(r"\d+:\d{2}\.\d{2}|\d{1,3}\.\d{2}", tm) or tm in RES_STATUSES:
                    seen.add(nm); official.append((str(evt_no), "", nm, tm))
    found = []
    for nm, (_r, place, _ag) in best.items():
        if place == 1: badge = "🥇 1st"
        elif place == 2: badge = "🥈 2nd"
        elif place == 3: badge = "🥉 3rd"
        elif place % 100 in (11, 12, 13): badge = f"🏅 {place}th"
        else: badge = f"🏅 {place}" + {1: "st", 2: "nd", 3: "rd"}.get(place % 10, "th")
        found.append((str(evt_no), "", nm, badge, _ag))
    return found, official

RES_STATUSES = ("DQ", "DNS", "DNC", "WD")   # defined here, before rg_live_ui runs (it reads results while the page is still being built)
LAST_RESULTS_DIAG = ""

def scrape_results_pages(gala_url, club_keyword=""):
    """Read the results site and return (found, official): found = [(event no, stroke, swimmer, place badge)], official = [(event no, stroke, swimmer, time or DQ/DNS/DNC/WD)].
    Pure web reading with no Streamlit, so the GitHub job (auto_results.py) uses exactly the same reader as the app."""
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
    headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'}
    resp = requests.get(gala_url, headers=headers, verify=False, timeout=10)
    soup = BeautifulSoup(resp.text, 'html.parser')
    _mcr = {}   # Manchester-style site (page built by script): its menu is the plain file before.htm; result pages are R<gender><n><H/F><event>.HTM
    if "page=" in (urlparse(gala_url).query or "").lower() or (not soup.find_all(['frame', 'iframe']) and not any(re.search(r"\.html?$", a['href'], re.IGNORECASE) for a in soup.find_all('a', href=True))):
        try:
            _bu = urljoin(gala_url, "before.htm")
            _bs = BeautifulSoup(requests.get(_bu, headers=headers, verify=False, timeout=10).text, 'html.parser')
            for a in _bs.find_all('a', href=True):
                _full = urljoin(_bu, a['href']).split("#")[0]
                _m = re.search(r"/R[A-Z]\d+[HFCD](\d+)\.htm$", _full, re.IGNORECASE)
                if _m: _mcr[_full] = _m.group(1)
        except Exception: _mcr = {}
    
    links = list(_mcr) if _mcr else [urljoin(gala_url, a['href']) for a in soup.find_all('a', href=True) if 'event' in a['href'].lower() or re.match(r'^\d+\.htm', a['href'])]
    for f in ([] if _mcr else soup.find_all(['frame', 'iframe'])):
        if f.get('src'):
            try:
                fsoup = BeautifulSoup(requests.get(urljoin(gala_url, f.get('src')), headers=headers, verify=False, timeout=5).text, 'html.parser')
                links.extend([urljoin(gala_url, a['href']) for a in fsoup.find_all('a', href=True)])
            except: continue

    found, official = [], []
    target_club = club_keyword.strip().lower() if club_keyword else ""

    _errs, _empty = [], []   # for the diagnostics line (LAST_RESULTS_DIAG): pages that failed, pages that gave nothing
    def _one(link):
        found, official = [], []
        if link in _mcr:
            try:
                _r = parse_mcr_results_page(requests.get(link, headers=headers, verify=False, timeout=10).text, _mcr[link], target_club)
                if not _r[0] and not _r[1]: _empty.append(link.rsplit("/", 1)[-1])
                return _r
            except Exception as scrape_err:
                print(f"Scraper sub-link error: {scrape_err}"); _errs.append(f"{link.rsplit('/', 1)[-1]}: {scrape_err}"); return [], []
        try:
            psoup = BeautifulSoup(requests.get(link, headers=headers, verify=False, timeout=8).text, 'html.parser')
            
            evt_num = ""
            raw_stroke = ""
            is_results = False
            
            for elem in psoup.find_all(['tr', 'pre', 'p', 'div', 'h1', 'h2', 'h3', 'h4']):
                rows = []
                if elem.name == 'tr':
                    cells = [td.get_text(strip=True) for td in elem.find_all(['td', 'th'])]
                    rows.append(" ".join(cells))
                else:
                    for line in elem.get_text(separator='\n').split('\n'):
                        rows.append(line)
                        
                for row_text in rows:
                    row_text = row_text.strip()
                    if not row_text: continue
                    
                    m_evt = re.search(r'Event\s+(\d+)', row_text, re.IGNORECASE)
                    if m_evt: evt_num = m_evt.group(1)
                        
                    m_stroke = re.search(r'(\d+m\s+[A-Za-z\.]+(?:\s+[A-Za-z]+)?)', row_text, re.IGNORECASE)
                    if m_stroke: raw_stroke = m_stroke.group(1).strip()
                        
                    lower_text = row_text.lower()
                    
                    if re.search(r'\b(place|pos|position|rank)\b', lower_text):
                        is_results = True
                        continue
                    if re.search(r'\blane\b', lower_text) and not re.search(r'\b(place|pos|position|rank)\b', lower_text):
                        is_results = False
                        continue
                        
                    if is_results and (not target_club or target_club in lower_text):
                        m = re.search(r'^\s*(\d+)\.?\s+(?:\d+\s+)?([A-Za-z\-\'\s]+?)\s+\d{1,2}\s+', row_text)
                        if m:
                            place = int(m.group(1))
                            swimmer_name = m.group(2).strip()
                            
                            if place == 1: badge = "🥇 1st"
                            elif place == 2: badge = "🥈 2nd"
                            elif place == 3: badge = "🥉 3rd"
                            else:
                                if place % 100 in [11, 12, 13]: badge = f"🏅 {place}th"
                                elif place % 10 == 1: badge = f"🏅 {place}st"
                                elif place % 10 == 2: badge = f"🏅 {place}nd"
                                elif place % 10 == 3: badge = f"🏅 {place}rd"
                                else: badge = f"🏅 {place}th"

                            found.append((evt_num, raw_stroke, swimmer_name, badge))
                            m_t = re.search(r"\b(\d+:\d{2}\.\d{2}|\d{1,3}\.\d{2})\b", row_text[m.end():])
                            if m_t: official.append((evt_num, raw_stroke, swimmer_name, m_t.group(1)))
                        else:
                            # a row with no place: the DQ / DNS / DNC / WD word can be in the time cell (or before the name)
                            m_tok = re.search(r"\b(DQ|DNS|DNC|WD)\b", row_text)
                            m_nm = re.match(r"^\s*(?:(?:DQ|DNS|DNC|WD)\s+)?([^\d]+?)\s+\d{1,2}\b", row_text) if m_tok else None
                            if m_nm: official.append((evt_num, raw_stroke, m_nm.group(1).strip(), m_tok.group(1)))
        except Exception as scrape_err: 
            print(f"Scraper sub-link error: {scrape_err}")
        return found, official

    from concurrent.futures import ThreadPoolExecutor   # the pages are read 8 at a time instead of one after another
    with ThreadPoolExecutor(max_workers=8) as _pool:
        for _f, _o in _pool.map(_one, sorted(set(links))):
            found.extend(_f); official.extend(_o)
    global LAST_RESULTS_DIAG
    LAST_RESULTS_DIAG = f"menu read: {'yes' if _mcr else 'no'} · result pages: {len(set(links))} · pages with nothing in them: {len(_empty)}" + (f" (e.g. {_empty[0]})" if _empty else "") + (f" · {len(_errs)} failed, first: {_errs[0]}" if _errs else "")
    return found, official

def scrape_and_update_all_placements(room_pin, gala_url, club_keyword=""):
    if not gala_url or not room_pin: return 0, "Missing Gala URL or Room PIN."
    
    try:
        found, official = scrape_results_pages(gala_url, club_keyword)

        # Match everything in one go against the room's rows, then save each badge with one bulk update
        flush_saves()
        res = supabase.table("live_gala_data").select("id,swimmer,event,official_placement").eq("room_pin", str(room_pin)).execute()
        matched, to_update = match_placements(res.data or [], found)
        for badge, ids in to_update.items():
            safe_bulk_update(ids, "official_placement", badge)
        try:
            _sum = publish_official_times(room_pin, official) if official else None
            if _sum is not None: _sum["status_seen"] = sum(1 for _o in official if _o[3] in RES_STATUSES)
            st.session_state["_scrape_times"] = _sum
        except Exception as _te: st.session_state["_scrape_times"] = {"error": str(_te)}
        return matched, None
    except Exception as e: return 0, str(e)

# --- LIVE RESULTS INTO THE RACE GUIDE (every club, not just ours) ---
def plan_guide_results(guide_rows, found, official):
    """guide_rows: race_guide rows (id, event_no, swimmer, result_time, placing). found / official: from scrape_results_pages.
    A result matches a guide swim when the event number and the FIRST and LAST name match (either order).
    Returns (rows that need writing [{id, result_time, placing}], results matched, the event after the newest one with a result or None).
    Pure function: the GitHub job uses it too."""
    def _k(name):
        t = _name_tokens(name)
        return frozenset((t[0], t[-1])) if len(t) >= 2 else None
    def _ev(e):
        m = re.search(r"\d+", str(e or ""))
        return int(m.group()) if m else None
    def _canon(text):
        """'Event 202 Male 09 Yrs/Over 50m Butterfly' and '50m Butterfly' both become '50|fly' (distance + stroke), so a results page with no event number can still be matched."""
        t = str(text or "").lower()
        d = re.search(r"(\d+)\s*m\b", t)
        if not d: return None
        st_ = next((v for kw, v in (("medley", "im"), ("individual", "im"), (" im", "im"), ("butter", "fly"), ("fly", "fly"), ("free", "free"), ("back", "back"), ("breast", "breast")) if kw in t[d.end():] + " "), None)
        return f"{d.group(1)}|{st_}" if st_ else None
    idx, idx2 = {}, {}
    for r in guide_rows:
        k = _k(r.get("swimmer"))
        if k and r.get("event_no") is not None: idx.setdefault((int(r["event_no"]), k), []).append(r)
        c = _canon(r.get("event"))
        if k and c: idx2.setdefault((c, k), []).append(r)
    def _rows(evt, stroke, name):
        if _ev(evt) is not None: return idx.get((_ev(evt), _k(name)), [])
        c = _canon(stroke)   # no event number on the results page: distance + stroke + name, only when that picks exactly one guide swim
        hit = idx2.get((c, _k(name)), []) if c else []
        return hit if len(hit) == 1 else []
    want = {}
    for evt, _stroke, name, badge, *_ag in found:   # (a Manchester-style reader adds the age group as a 5th item)
        for r in _rows(evt, _stroke, name):
            want.setdefault(r["id"], {})["placing"] = badge
            if _ag: want[r["id"]]["age_group"] = _ag[0] or ""   # "" clears an age group saved earlier
    for evt, _stroke, name, val in official:
        for r in _rows(evt, _stroke, name): want.setdefault(r["id"], {})["result_time"] = val
    out, done_events = [], set()
    for r in guide_rows:
        w = want.get(r["id"], {})
        t = w.get("result_time", r.get("result_time")); pl = w.get("placing", r.get("placing"))
        if (t or pl) and r.get("event_no") is not None: done_events.add(int(r["event_no"]))
        if w and ((t or "") != (r.get("result_time") or "") or (pl or "") != (r.get("placing") or "") or ("age_group" in w and w["age_group"] != (r.get("age_group") or ""))):
            out.append(dict({"id": r["id"], "result_time": t, "placing": pl}, **({"age_group": w["age_group"]} if "age_group" in w else {})))
    cur = None
    if done_events:
        later = sorted({int(r["event_no"]) for r in guide_rows if r.get("event_no") is not None and int(r["event_no"]) > max(done_events)})
        cur = later[0] if later else max(done_events)
    return out, len(want), cur

def update_guide_results(pin, url):
    """Read the results link and write times and placings into the room's race guide (every club), then move the 'racing now' marker
    to the event after the newest result. Returns a short message."""
    guide, full = fetch_main_room(supabase, pin)
    if not guide: return "No main gala room is published for this PIN yet, so there is nothing to fill in."
    found, official = scrape_results_pages(url, "")
    changes, matched, cur = plan_guide_results(guide, found, official)
    _why = ""
    if matched == 0 and (found or official):   # something was read but nothing lined up: show an example of each side so the cause is visible
        try:
            _re = sorted({int(re.search(r"\d+", str(x[0])).group()) for x in (found or official) if re.search(r"\d+", str(x[0]))})
            _ge = sorted({int(g["event_no"]) for g in guide if g.get("event_no") is not None})
            _rs = (found or official)[0]
            _gs = next((g for g in guide if g.get("event_no") is not None), {})
            _why = (f" NOTHING MATCHED. Result events {_re[:4]}..{_re[-1:]} ({len(_re)}), guide events {_ge[:4]}..{_ge[-1:]} ({len(_ge)}). "
                    f"Example result: event {_rs[0]} '{_rs[2]}'. Example guide swim: event {_gs.get('event_no')} '{_gs.get('swimmer')}'.")
        except Exception: pass
    _wr = main_room_change_rows(changes, full)
    for i in range(0, len(_wr), 200):
        supabase.table("live_gala_data").upsert(_wr[i:i+200], on_conflict="id").execute()
    note = ""
    if cur is not None:
        try:
            ex = supabase.table("gala_settings").select("room_pin").eq("room_pin", str(pin)).execute()
            if ex.data: supabase.table("gala_settings").update({"current_event": int(cur)}).eq("room_pin", str(pin)).execute()
            else: supabase.table("gala_settings").insert({"room_pin": str(pin), "announcement": "", "current_event": int(cur)}).execute()
            note = f" 'Racing now' set to event {cur}."
        except Exception: note = " (Could not move the 'racing now' marker: the current_event column may be missing.)"
    return f"{len(found)} placings and {len(official)} times read; {matched} guide swims matched, {len(changes)} updated.{note}{_why}" + ("" if found or official else " Nothing was read from that link yet: results may not be up. (" + LAST_RESULTS_DIAG + ")")

def update_guide_heats(pin, url):
    """Events of a published main gala that still have NO heats (entries only): look for their start lists on the results site and, where
    the heat sheet is out, give them heats and lanes. Events that already have heats are not touched. Returns a short message ('' if there was nothing to do)."""
    guide, _full = fetch_main_room(supabase, pin)
    if not guide: return ""
    by_ev = {}
    for g in guide:
        if g.get("event_no") is None: continue
        by_ev.setdefault(int(g["event_no"]), []).append(g)
    missing = {e for e, gl in by_ev.items() if not any(g.get("heat") is not None for g in gl)}
    if not missing: return ""
    rows, _nm = sportsystems_programme_from_url(url, only_events=missing)
    rows = [r for r in rows if int(r["event_no"]) in missing]
    if not rows:
        return f"Heats: none out yet for {len(missing)} event{'s' if len(missing) != 1 else ''}."
    for r in rows:   # a heat sheet has no session numbers: keep the ones the entries gave each event
        _se = next((g.get("session") for g in by_ev.get(int(r["event_no"]), []) if g.get("session")), None)
        if _se: r["session"] = _se
    ok, msg = publish_race_guide(pin, rows, replace_all=False)
    if ok: st.session_state.pop("_gl_cache", None)
    return ("Heats: " + (f"{len({r['event_no'] for r in rows})} new event(s) now have heats and lanes ({len(rows)} swims)." if ok else msg))

def rg_live_ui(pin, kp):  # (called just after its definition below)
    """Live results for the race guide: an 'Update now' button, and optionally a refresh every 2 minutes while the hub is open."""
    _u0 = ""
    try: _u0 = room_gala_url(st.session_state.get("gala_df")) if pin else ""
    except Exception: _u0 = ""
    if pin is None:   # fill the link from the one used for the heat sheet above (when it is a web link), whenever that changes
        _hl = str(st.session_state.get("rgo_url", "") or "").strip()
        if _hl and st.session_state.get(kp + "_url_src") != _hl:
            st.session_state[kp + "_url"] = _hl
            st.session_state[kp + "_url_src"] = _hl
    _url = st.text_input("Results link", value=str(_u0 or st.session_state.get("last_url", "") or ""), key=kp + "_url", help="The Sportsystems results link for the meet.").strip()
    _pn = pin
    if pin is None:   # the gala that was just created or picked above (no PIN to type)
        _pn = str(st.session_state.get("_gala_open_pin", "") or st.session_state.get("rgo_last", "") or "").strip()
        if not _pn: st.caption("Create or pick a gala above first.")
    _auto = st.checkbox("Keep updating every 2 minutes while the hub is open", value=True, key=kp + "_auto")   # on by default (untick to stop)
    def _go(_force=False):
        try:
            with st.spinner("Reading the results..."): st.session_state[kp + "_msg"] = update_guide_results(_pn, _url)
            if _force or datetime.now().timestamp() - st.session_state.get(kp + "_ht", 0) >= 600:   # events still without heats: look for their start lists (every 10 minutes, and whenever the button is pressed)
                st.session_state[kp + "_ht"] = datetime.now().timestamp()
                try:
                    with st.spinner("Looking for new heats..."): _hm = update_guide_heats(_pn, _url)
                except Exception as _he: _hm = f"Heats: could not check ({_he})."
                if _hm: st.session_state[kp + "_msg"] += " " + _hm
        except Exception as _e:
            st.session_state[kp + "_msg"] = f"Could not update: {_e}"
        st.session_state[kp + "_t"] = datetime.now().timestamp()
    if st.button("🔄 Update results now", key=kp + "_now", disabled=not (_url and _pn)): _go(True)
    @st.fragment(run_every=120 if (_auto and _url and _pn) else None)
    def _tick():
        if _auto and _url and _pn and datetime.now().timestamp() - st.session_state.get(kp + "_t", 0) >= 100: _go()
        _m = st.session_state.get(kp + "_msg")
        if _m: st.caption(f"{datetime.now():%H:%M:%S} · {_m}")
    _tick()

if not st.session_state.get("room_pin"):
    with _rg_live_holder: rg_live_ui(None, "rglo")


# --- OFFICIAL RESULTS FROM A MEET CENTRE RESULTS PDF (one PDF per event) ---
RES_TIME = r"(?:\d+:\d{2}\.\d{2}|\d{1,3}\.\d{2})"
RES_STATUS = re.compile(r"^(.+?)\s+(\d{1,2})\s+(.+?)\s+(DQ|DNS|DNC|WD)$")
RES_ROW = re.compile(r"^(\d+)\s+(.+?)\s+(\d{1,2})\s+(.+?)\s+(" + RES_TIME + r")(?:\s+\d+)?(?:\s+[\d:\.\|\s]*)?$")

def placement_badge(place):
    if place == 1: return "🥇 1st"
    if place == 2: return "🥈 2nd"
    if place == 3: return "🥉 3rd"
    if place % 100 in (11, 12, 13): return f"🏅 {place}th"
    return f"🏅 {place}" + {1: "st", 2: "nd", 3: "rd"}.get(place % 10, "th")

def parse_results_pdf_lines(lines, club_keyword="", official=None):
    """Official results PDFs from the Meet Centre: one event (header 'EVENT 400m IM' then the event number on its own line)
    or a whole session. Returns [(event number, stroke text, swimmer name, badge, place)] for match_placements (plus the place).
    - Normal events: the place in the results table.
    - Events with A/B finals: the PDF's 'Combined A/B Final Classification' is what medals are given by, so that is used and the
      separate A Final / B Final tables are ignored (a B-final '1st' is not a medal). A swimmer in both the Junior (16/Under) and
      Open tables gets the better of the two places, so a junior medal is never missed.
    - Swimmers who swam the heats of such an event but did not reach a final keep their heats place.
    - Para 'Multi-Classification' tables and split times are ignored.
    If a list is passed as `official`, the official result of each club swimmer is also added to it as
    (event number, stroke text, swimmer name, value) where value is the time ('5:16.50') or DQ / DNS / DNC / WD. A swimmer
    who swam heats and a final gets the heat time (the heat swim is the one kept in the room); final-table rows are ignored."""
    sections, cur = [], None
    for line in lines:
        t = line.strip()
        if not t: continue
        if t.upper().startswith("COMBINED A/B FINAL CLASSIFICATION"):
            cur = {"kind": "combined", "stroke": "", "evt": "", "final": "", "gender": "", "cls": "", "rows": []}; sections.append(cur); continue
        m = re.match(r"^EVENT\s+(\d+m\s+.+)$", t, re.IGNORECASE)
        if m:
            cur = {"kind": "table", "stroke": m.group(1).strip(), "evt": "", "final": "", "gender": "", "cls": "", "rows": []}; sections.append(cur); continue
        if cur is None: continue
        if t.lower().startswith("multi-classification"):
            cur = {"kind": "para", "stroke": "", "evt": "", "final": "", "gender": "", "cls": "", "rows": []}; sections.append(cur); continue
        row = RES_ROW.match(t)
        if row:
            if cur["kind"] in ("table", "combined"): cur["rows"].append((int(row.group(1)), row.group(2).strip(), row.group(4), cur["cls"], row.group(5)))
            continue
        st_row = RES_STATUS.match(t)
        if st_row and cur["kind"] == "table":
            cur.setdefault("status", []).append((st_row.group(1).strip(), st_row.group(3), st_row.group(4)))
            continue
        if cur["kind"] == "combined":
            if re.match(r"^\d+m\s+[A-Za-z\.]+(?:\s+[A-Za-z]+)?$", t) and not cur["stroke"]: cur["stroke"] = t
            elif re.match(r"^Junior\b", t, re.IGNORECASE): cur["cls"] = "Junior"
            elif re.match(r"^Open\s*\(", t, re.IGNORECASE): cur["cls"] = "Open"
            elif not cur["gender"] and re.match(r"^(Female|Male|Open/Male|Open/Female|Mixed)\b", t, re.IGNORECASE): cur["gender"] = t
        elif cur["kind"] == "table":
            mm = re.match(r"^(\d+)(?:\s+(A FINAL|B FINAL))?$", t, re.IGNORECASE)
            if mm and not cur["evt"]: cur["evt"], cur["final"] = mm.group(1), (mm.group(2) or "").upper()
            elif not cur["gender"] and re.match(r"^(Female|Male|Open/Male|Open/Female|Mixed|Open)$", t, re.IGNORECASE): cur["gender"] = t
    kw = club_keyword.strip().lower() if club_keyword else ""
    keep = lambda club: (not kw) or kw in club.lower()
    std = lambda stroke: (extract_standard_event(stroke) or stroke).lower()
    gen = lambda g: "F" if "female" in g.lower() else "M"
    covered = {(std(c["stroke"]), gen(c["gender"])) for c in sections if c["kind"] == "combined"}
    heat_evt, heat_rows, found = {}, {}, []
    for sec in sections:
        if sec["kind"] != "table" or sec["final"]: continue
        key = (std(sec["stroke"]), gen(sec["gender"]))
        if key in covered:
            heat_evt.setdefault(key, sec["evt"]); heat_rows.setdefault(key, []).extend(sec["rows"])
            continue
        for place, name, club, _c, _t in sec["rows"]:
            if keep(club):
                found.append((sec["evt"], sec["stroke"], name, placement_badge(place), place))
                if official is not None: official.append((sec["evt"], sec["stroke"], name, _t))
    for sec in sections:
        if sec["kind"] != "combined": continue
        best, club_of, ctime = {}, {}, {}
        for place, name, club, cls, _t in sec["rows"]:
            k = name.lower()
            if place < best.get(k, 10**6): ctime[k] = _t
            best[k] = min(best.get(k, 10**6), place); club_of[k] = (name, club)
        ckey = (std(sec["stroke"]), gen(sec["gender"]))
        evt = heat_evt.get(ckey, "")
        heat_time = {name.lower(): _t for _p, name, _club, _c, _t in heat_rows.get(ckey, [])}
        for k, place in best.items():
            name, club = club_of[k]
            if keep(club):
                found.append((evt, sec["stroke"], name, placement_badge(place), place))
                if official is not None: official.append((evt, sec["stroke"], name, heat_time.get(k, ctime.get(k, ""))))
        # swimmers who swam the heats but did not reach a final are not in the classification: use their heats place
        for place, name, club, _c, _t in heat_rows.get(ckey, []):
            if name.lower() not in best and keep(club):
                found.append((evt, sec["stroke"], name, placement_badge(place), place))
                if official is not None: official.append((evt, sec["stroke"], name, _t))
    if official is not None:
        for sec in sections:
            if sec["kind"] != "table" or sec["final"]: continue
            for name, club, status in sec.get("status", []):
                if keep(club): official.append((sec["evt"], sec["stroke"], name, status))
    return found


def match_results_rows(room_rows, found):
    """Same matching rule as match_placements (exact first + last name and event number; the stroke is used only if the results line has no event number), but returns
    [(room row, value)] for found = [(event number, stroke text, swimmer name, value)]. Each room row is used once."""
    prepared = []
    for r in room_rows:
        t = _name_tokens(r.get("swimmer", ""))
        if len(t) >= 2: prepared.append((r, t[0], t[-1], get_event_num(r.get("event", "")), (extract_standard_event(r.get("event", "")) or "").lower()))
    out, seen = [], set()
    for evt_num, raw_stroke, swimmer_name, value in found:
        t = _name_tokens(swimmer_name)
        if len(t) < 2 or not value: continue
        first, last = t[0], t[-1]
        stroke = (extract_standard_event(raw_stroke) or "").lower()
        hits = [r for (r, f, l, en, es) in prepared if f == first and l == last and evt_num and str(en) == str(evt_num)]
        if not hits and stroke and not evt_num: hits = [r for (r, f, l, en, es) in prepared if f == first and l == last and es == stroke]  # stroke only when the results line has no event number: a time must never land on another session's swim
        for r in hits:
            if r["id"] in seen: continue
            seen.add(r["id"]); out.append((r, value))
    return out

def plan_official_times(room_rows, official):
    """Decide what the official results change. Returns (updates, summary). updates = [(id, new achieved time, new coach notes or None)].
    - nothing logged yet: the official time (or DQ/DNS) is filled in
    - a different result already logged: the official one replaces it and the coach's is kept in the Coach Notes
    - the same result: nothing changes (so re-uploading the same PDF is harmless)"""
    updates, filled, replaced, dqs, same = [], 0, [], 0, 0
    for r, v in match_results_rows(room_rows, official):
        v = str(v).strip()
        new = v.upper() if v.upper() in RES_STATUSES else format_time_input(v)
        cur = str(r.get("achieved_time") or "").strip()
        if cur.upper() in ("NAN", "NONE"): cur = ""
        a, b = time_to_seconds(cur), time_to_seconds(new)
        if cur.upper() == new.upper() or (a is not None and b is not None and abs(a - b) < 0.005):
            same += 1; continue
        notes = None
        if cur:
            # Worded without DQ / DNS / DNC / WD / WITHDRAWN: the Summary counts any note containing those as a DQ or withdrawal
            _words = {"DQ": "disqualified", "DNS": "did not start", "DNC": "did not compete", "WD": "pulled out"}
            old_note = f"Coach logged {_words[cur.upper()]}" if cur.upper() in RES_STATUSES else f"Coach time {cur}"
            existing = str(r.get("coach_notes") or "").strip()
            if existing.upper() in ("NAN", "NONE"): existing = ""
            notes = existing if old_note in existing else ((existing + "; " if existing else "") + old_note)
            replaced.append((r.get("swimmer", ""), r.get("event", ""), cur, new))
        else: filled += 1
        if new in RES_STATUSES: dqs += 1
        updates.append((r["id"], new, notes))
    return updates, {"filled": filled, "replaced": replaced, "status": dqs, "same": same}

def publish_official_times(room_pin, official):
    """Save official times / DQs from results PDFs to the room's swims (see plan_official_times). Returns the summary."""
    flush_saves()
    res = supabase.table("live_gala_data").select("id,swimmer,event,achieved_time,coach_notes").eq("room_pin", str(room_pin)).execute()
    updates, summary = plan_official_times(res.data or [], official)
    by_value = {}
    for _id, new, _n in updates: by_value.setdefault(new, []).append(_id)
    for new, ids in by_value.items(): safe_bulk_update(ids, "achieved_time", new)
    for _id, _new, notes in updates:
        if notes is not None: safe_update_db(_id, "coach_notes", notes, quiet=True)
    return summary

def _get_ev(e):
    n = get_event_num(e)
    return n if n != 9999 else e

def publish_results_found(room_pin, found, list_unmatched=True):
    """Match results to this room's swimmers and save the placements. Returns (matched count, unmatched [(name, event, place)])."""
    flush_saves()
    res = supabase.table("live_gala_data").select("id,swimmer,event,official_placement").eq("room_pin", str(room_pin)).execute()
    rows = res.data or []
    matched, to_update = match_placements(rows, [f[:4] for f in found])
    unmatched = [(f[2], f[0], f[4]) for f in found if match_placements(rows, [f[:4]])[0] == 0] if list_unmatched else []
    for badge, ids in to_update.items():
        safe_bulk_update(ids, "official_placement", badge)
    return matched, unmatched

if st.session_state.get("room_pin") and page_selection == VIEW_OFFICIAL:
    with st.container():
        st.markdown("### 📥 Official Results")
        st.caption("After the gala: fetch the official placings, times and DQs from the results link, or upload the results PDFs. Official results replace the coaches' logged times (the coach's time goes into Coach Notes).")
        if st.button("🔄 Fetch & Publish Official Placements", key="sync_placements"):
            _gdf = st.session_state["gala_df"]
            room_url = room_gala_url(_gdf)
            if not room_url:
                room_url = st.session_state.get("last_url", "")
            with st.spinner("Scraping official placements from Sportsystems..."):
                count, err = scrape_and_update_all_placements(st.session_state["room_pin"], room_url, club_filter)
            _gnote = ""
            try:
                _gm = update_guide_results(st.session_state["room_pin"], room_url) if room_url else ""
                if _gm and not _gm.startswith("No race guide"): _gnote = "\n\nParents' race guide (every club): " + _gm
            except Exception as _ge: _gnote = f"\n\nParents' race guide could not be updated: {_ge}"
            if err:
                st.session_state["_placement_msg"] = ("error", f"Sync error: {err}" + _gnote)
            elif count == 0:
                st.session_state["_placement_msg"] = ("warning", "No official medals were found yet. Check back when the club uploads results!" + _gnote)
            else:
                _msg = f"Successfully published placements for {count} races!"
                _ts = st.session_state.pop("_scrape_times", None)
                if _ts and _ts.get("error"): _msg += f"\n\nOfficial times could not be updated: {_ts['error']}"
                elif _ts:
                    _msg += f"\n\nOfficial times: {_ts['filled']} filled in, {len(_ts['replaced'])} replaced a different logged result, {_ts['same']} already matched."
                    _msg += f" DQ/DNS rows read from the pages: {_ts.get('status_seen', 0)}" + (f" ({_ts['status']} set)." if _ts["status"] else ".")
                    if _ts["replaced"]: _msg += "\n\nReplaced (coach's result kept in Coach Notes): " + "; ".join(f"{n} (event {_get_ev(e)}): {o} → {w}" for n, e, o, w in _ts["replaced"][:12]) + (" ..." if len(_ts["replaced"]) > 12 else "")
                st.session_state["_placement_msg"] = ("success", _msg + _gnote)
                st.session_state["gala_df"] = fetch_room(st.session_state["room_pin"])
            st.rerun()
        # Optional repeat: re-reads the results for the parents' race guide every 2 minutes while this page is open
        _auto_g = st.checkbox("Re-check the results for the parents' race guide every 2 minutes while this page is open", key="rg_auto_page")
        @st.fragment(run_every=120 if _auto_g else None)
        def _guide_tick():
            if not _auto_g: return
            _u = room_gala_url(st.session_state.get("gala_df")) or st.session_state.get("last_url", "")
            if _u and datetime.now().timestamp() - st.session_state.get("_rg_auto_t", 0) >= 100:
                st.session_state["_rg_auto_t"] = datetime.now().timestamp()
                try: st.session_state["_rg_auto_msg"] = update_guide_results(st.session_state["room_pin"], _u)
                except Exception as _e: st.session_state["_rg_auto_msg"] = f"Could not update: {_e}"
            if st.session_state.get("_rg_auto_msg"): st.caption(f"{datetime.now():%H:%M:%S} · {st.session_state['_rg_auto_msg']}")
        _guide_tick()
        st.markdown("**Or upload results PDFs**")
        help_popover("For meets where results are PDFs (one per event or one per session). Pick them all at once, or come back and add more later: placings add up, they don't replace each other. Official times and DQs are filled in too; if a coach logged something different, the official result replaces it and the coach's is kept in the Coach Notes. Uses the Club Keyword from Load Data Source.")
        _res_files = st.file_uploader("Results PDFs", type=["pdf"], accept_multiple_files=True, key="results_pdfs")
        if _res_files and st.button("🏅 Publish placements & times from PDFs", key="publish_results_pdfs"):
            with st.spinner("Reading results..."):
                _found, _bad, _official = [], [], []
                for _f in _res_files:
                    try:
                        with pdfplumber.open(_f) as _pdf:
                            _lines = []
                            for _pg in _pdf.pages:
                                _t = _pg.extract_text()
                                if _t: _lines.extend(_t.split("\n"))
                        _got = parse_results_pdf_lines(_lines, club_filter, _official)
                        if not _got and not any(re.search(r"EVENT\s+\d+", _l, re.IGNORECASE) for _l in _lines): _bad.append(_f.name)
                        _found.extend(_got)
                    except Exception: _bad.append(_f.name)
                _msgs, _kind = [], "success"
                if _bad:
                    _kind = "warning"; _msgs.append("Could not read as a results PDF: " + ", ".join(_bad))
                if not _found and not _official:
                    _kind = "warning"; _msgs.append("No placings found" + (f" for club '{club_filter}'." if club_filter else "."))
                else:
                    _matched, _unmatched = publish_results_found(st.session_state["room_pin"], _found, bool(club_filter and club_filter.strip()))
                    st.session_state["gala_df"] = fetch_room(st.session_state["room_pin"])
                    _msgs.insert(0, f"Published {_matched} placings from {len(_res_files)} PDF(s).")
                    try:
                        _ts = publish_official_times(st.session_state["room_pin"], _official)
                        st.session_state["gala_df"] = fetch_room(st.session_state["room_pin"])
                        _line = f"Official times: {_ts['filled']} filled in, {len(_ts['replaced'])} replaced a different logged result, {_ts['same']} already matched."
                        if _ts["status"]: _line += f" {_ts['status']} DQ/DNS/DNC set."
                        _msgs.insert(1, _line)
                        if _ts["replaced"]:
                            _msgs.insert(2, "Replaced (coach's result kept in Coach Notes): " + "; ".join(f"{n} (event {_get_ev(e)}): {o} → {w}" for n, e, o, w in _ts["replaced"][:12]) + (" ..." if len(_ts["replaced"]) > 12 else ""))
                    except Exception as _e:
                        _kind = "warning"; _msgs.insert(1, f"Placings saved, but official times could not be updated: {_e}")
                    if not (club_filter and club_filter.strip()):
                        _msgs.append("Tip: type your Club Keyword (e.g. Warrington) in Load Data Source first, and I will also list any of your swimmers who could not be matched.")
                    if _unmatched:
                        _kind = "warning"
                        _msgs.append(f"{len(_unmatched)} result(s) not matched to a swimmer in this gala: " + "; ".join(f"{n} (event {e}, place {p})" for n, e, p in _unmatched[:15]) + (" ..." if len(_unmatched) > 15 else ""))
                st.session_state["_placement_msg"] = (_kind, "\n\n".join(_msgs))
            st.rerun()
        _pm = st.session_state.pop("_placement_msg", None)
        if _pm: getattr(st, _pm[0])(_pm[1])

# Owner tools sit at the very bottom of the left menu
st.sidebar.divider()
with (_hide if (TM_MODE or COACH_MODE) else st.sidebar).expander("🔐 Owner Tools"):
    admin_pin = st.text_input("Enter Owner PIN", type="password")
    if admin_pin == st.secrets.get("ADMIN_PIN", "9999"):
        st.success("Owner Access Granted")
        if st.session_state.get("room_pin"):
            _wpin = str(st.session_state["room_pin"])
            _wn = len(st.session_state["gala_df"]) if not st.session_state["gala_df"].empty else 0
            st.caption(f"Connected to room {_wpin} ({_wn} swims). Only this room is affected; other rooms are not touched.")
            _wok = st.checkbox(f"Yes, delete room {_wpin}: all its swims, times and targets", key="wipe_room_confirm")
            if st.button("🧹 Wipe current room", disabled=not _wok):
                _wdone = False
                try:
                    _res = supabase.table("live_gala_data").delete().eq("room_pin", _wpin).execute()
                    _gone = len(_res.data or [])
                    supabase.table("target_times").delete().eq("room_pin", _wpin).execute()
                    supabase.table("gala_settings").delete().eq("room_pin", _wpin).execute()
                    if _gone == 0 and _wn > 0:
                        st.error("Nothing was deleted. The database refused it or the room had already gone, so nothing has been changed here.")
                    else:
                        for _k in ("room_pin", "room_club", "pending_add", "_pending_club"): st.session_state.pop(_k, None)
                        st.session_state["room_pin"] = None
                        st.session_state["gala_df"] = pd.DataFrame()
                        st.session_state["target_df"] = pd.DataFrame()
                        _wdone = True
                except Exception as e: st.error(f"Failed to wipe the room: {e}")
                if _wdone: st.rerun()
        if st.session_state.get("_wipe_note"): st.warning(st.session_state.pop("_wipe_note"))
        st.markdown("**Delete one gala or one club room**")
        _dl = guide_list(True)
        _dlab = {f"{(n or 'Unnamed gala')} · {c} swims · PIN {pn}": pn for pn, n, c, _h in _dl}
        _dpick = st.selectbox("Main gala to delete", list(_dlab), index=None, placeholder="Pick a gala", key="del_gala_pick")
        _dclub = st.text_input("...or a club room PIN to delete", max_chars=5, key="del_room_pin").strip()
        _dtarget = _dlab.get(_dpick) or (_dclub if _dclub.isdigit() and len(_dclub) == 5 else "")
        _dok = st.checkbox(f"Yes, delete everything under PIN {_dtarget}" if _dtarget else "Yes, delete it (pick a gala or type a PIN first)", key="del_one_confirm", disabled=not _dtarget)
        if st.button("🗑️ Delete this gala / room", disabled=not (_dtarget and _dok), key="del_one_go"):
            try:
                _dn = delete_pin_data(_dtarget)
                st.session_state["_wipe_note"] = f"Deleted PIN {_dtarget}: {_dn} swims removed." if _dn else f"Nothing found under PIN {_dtarget}."
                for _k in ("del_gala_pick", "del_room_pin", "del_one_confirm"): st.session_state.pop(_k, None)
                st.rerun()
            except Exception as _e: st.error(f"Could not delete: {_e}")
        st.divider()
        st.caption("Wipes EVERYTHING for every gala: all club rooms, target times, race guides (all guide PINs), gala names, broadcasts and room settings. It cannot be undone.")
        if st.button("🚨 Wipe ALL gala data (every room and guide)"):
            with st.spinner("Clearing database..."):
                try:
                    supabase.table("live_gala_data").delete().gt("id", 0).execute()
                    supabase.table("target_times").delete().gt("id", 0).execute()
                    _wipe_skipped = []
                    for _wt, _wc, _wv in (("race_guide", "id", None), ("gala_settings", "room_pin", ""), ("room_settings", "room_pin", "")):   # whole-gala guides, names, broadcasts, room settings
                        try:
                            _wq = supabase.table(_wt).delete()
                            (_wq.gt("id", 0) if _wv is None else _wq.neq(_wc, _wv)).execute()
                        except Exception: _wipe_skipped.append(_wt)
                    if _wipe_skipped: st.session_state["_wipe_note"] = "Cleared, but could not clear: " + ", ".join(_wipe_skipped)
                    st.session_state["room_pin"] = None
                    st.session_state["gala_df"] = pd.DataFrame()
                    st.session_state["target_df"] = pd.DataFrame()
                    st.rerun()
                except Exception as e: st.error(f"Failed to clear database: {e}")
    elif admin_pin: st.error("Incorrect PIN")

def finish_import(entries):
    """End of every import. Normally the new gala replaces the one on screen; with 'Add to the connected room' ticked it is held
    for a preview instead and the room is left alone."""
    new_df, merged = merge_same_swim_events(clean_import(entries))
    _club_s = new_df["_Club"].fillna("").astype(str).str.strip() if "_Club" in new_df.columns else pd.Series([""] * len(new_df), index=new_df.index)
    new_df = new_df.drop(columns=["_Club"], errors="ignore")
    st.session_state.pop("_need_kw", None)
    st.session_state["_import_merged"] = merged
    if _upd_mode and not pd.to_numeric(new_df["Heat"], errors="coerce").notna().any():
        # another accepted-entries list: keep everything, so new swimmers can be added
        st.session_state["pending_add"] = new_df
        st.session_state["_pending_club"] = str(st.session_state.get("_acc_club") or "")
    elif _upd_mode:
        _have = {_name_key(n) for n in st.session_state["gala_df"]["Swimmer"]}
        _all_n = len(new_df)
        import difflib
        _have_l = sorted(_have)
        _near = {}   # a name spelt slightly differently from a room swimmer is kept too, so the update can match it (plan_update decides)
        def _is_ours(n):
            k = _name_key(n)
            if k in _have: return True
            if k not in _near: _near[k] = any(difflib.SequenceMatcher(None, k, h).ratio() >= 0.85 for h in _have_l)
            return _near[k]
        # The start list is the final word. Our club is whatever club (as the start list spells it) holds the swimmers that exactly match
        # the room, so it works however the club is written. Anyone else in that club is a swimmer added since the roll call.
        _ex = new_df["Swimmer"].map(lambda n: _name_key(n) in _have)
        _cnt = pd.DataFrame({"s": new_df.loc[_ex & (_club_s != ""), "Swimmer"], "c": _club_s[_ex & (_club_s != "")]}).drop_duplicates().groupby("c").size()
        _top = int(_cnt.max()) if len(_cnt) else 0
        _our_clubs = {c for c, n in _cnt.items() if n >= max(min(2, _top), 0.5 * _top)} if _top else set()
        _in_club = _club_s.isin(_our_clubs) if _our_clubs else pd.Series(False, index=new_df.index)
        new_df["_ours"] = (_ex | _in_club).astype(bool)
        st.session_state["_upd_clubs"] = sorted(_our_clubs)
        _keep = new_df["Swimmer"].map(_is_ours) | _in_club
        new_df = new_df[_keep].reset_index(drop=True)
        st.session_state["_upd_unmatched"] = _all_n - len(new_df)
        if new_df.empty:
            _in_box.warning(f"⚠️ None of the {_all_n} swimmers read match a swimmer in this room, so nothing was changed. Check it is the right gala." if _all_n else "⚠️ No swimmers were read from this link or file.")
            return
        st.session_state["pending_add"] = new_df
        st.session_state["_pending_club"] = ""
    elif st.session_state.get("room_pin") and st.session_state.get("add_mode"):
        if not (club_filter or "").strip():
            _in_box.warning("Type your Club Keyword (e.g. Warrington) above first. Without it every swimmer from every club would be added to your room. Nothing was added.")
            return
        st.session_state["pending_add"] = new_df
        st.session_state["_pending_club"] = club_filter.strip()
        if not st.session_state.get("room_club"):
            st.session_state["room_club"] = club_filter.strip()
            save_room_club(st.session_state["room_pin"], club_filter.strip())
    else:
        st.session_state["gala_df"] = new_df
        st.session_state["room_pin"] = None
    st.rerun()

def import_or_offer_clubs(entries):
    """With no club keyword typed, a link or PDF that names the clubs offers a 'Which club are you?' list instead of loading everyone."""
    if (club_filter or "").strip() or _upd_mode or st.session_state.get("room_pin"): return finish_import(entries)
    _cc = {}
    for _e in entries:
        _c = str(_e.get("_Club", "") or "").strip()
        if _c: _cc.setdefault(_c, set()).add(_e["Swimmer"])
    if not _cc:
        st.session_state["_need_kw"] = True
        st.rerun()
    if len(_cc) < 2: return finish_import(entries)
    st.session_state["_club_entries"] = entries
    st.session_state["_club_counts"] = {c: len(v) for c, v in _cc.items()}
    st.rerun()

parsed_entries = []
if input_method == "Web Link (URL)":
    url_input = _in_box.text_input("SPORTSYSTEMS URL", value=st.session_state["last_url"])
    if url_input and _in_box.button("Process URL"):
        _rg_reset()
        st.session_state["last_url"] = url_input
        st.session_state["_acc_club"] = None
        st.session_state.pop("_club_entries", None)
        with _in_box, st.spinner("⏳ Reading the link, one moment... your clubs will appear below."):
            try:
                _hl = None
                try: _hl = heat_sheet_lines_from_url(url_input, likely_pdfs_only=True)
                except Exception: _hl = None
                if _hl and is_hytek_heats(_hl):
                    st.session_state["_link_heat_lines"] = _hl
                    _t = acc_meet_name(_hl)
                    if _t and not st.session_state.get("room_pin") and not str(st.session_state.get("meet_kw", "") or "").strip(): st.session_state["meet_name"] = _t
                    _rc = str(st.session_state.get("room_club") or "").strip()
                    if st.session_state.get("room_pin") and _rc:   # a room already knows its club: no need to ask
                        st.session_state.pop("_link_heat_lines", None)
                        _le = parse_hytek_heat_lines(_hl, _rc)
                        if _le:
                            st.session_state["_acc_club"] = _rc
                            finish_import(_le)
                        else: _in_box.warning(f"⚠️ No swims for {_rc} were found in that heat sheet.")
                    else:
                        st.rerun()
                    raise StopIteration
                visited = set([url_input])
                pages = [url_input]
                resp = fetch_url_content(url_input)
                soup = BeautifulSoup(resp.text, 'html.parser')
                st.session_state["meet_name"] = "Swim Gala Live"
                name = extract_meet_name_from_soup(soup)
                if name: st.session_state["meet_name"] = name
                for frame in soup.find_all(['frame', 'iframe']):
                    if frame.get('src'): pages.append(urljoin(url_input, frame.get('src')))
                links = []
                for p in pages:
                    try:
                        p_soup = BeautifulSoup(fetch_url_content(p).text, 'html.parser')
                        if not name:
                            name = extract_meet_name_from_soup(p_soup)
                            if name: st.session_state["meet_name"] = name
                        parsed_entries.extend(parse_html_soup(p_soup, club_filter))
                        for a in p_soup.find_all('a', href=True):
                            full = urljoin(p, a['href'])
                            if urlparse(full).netloc == urlparse(url_input).netloc and full not in visited and full.lower().endswith(('.htm', '.html')):
                                links.append(full)
                                visited.add(full)
                    except: continue
                for link in links:
                    try: parsed_entries.extend(parse_html_soup(BeautifulSoup(fetch_url_content(link).text, 'html.parser'), club_filter))
                    except: continue
                
                if parsed_entries:
                    import_or_offer_clubs(parsed_entries)
                else:
                    _in_box.warning("⚠️ Could not detect standard Sportsystems race tables in this URL. The layout might be unsupported. Please try using the 'Paste Text' method instead.")
            except StopIteration: pass
            except Exception as e: _in_box.error(f"Error: {e}")
    _lh = st.session_state.get("_link_heat_lines")
    if _lh:
        _lc = hytek_clubs(_lh)
        _ll = {f"{c} ({n} swimmer{'s' if n != 1 else ''})": c for c, n in _lc.items()}
        _in_box.caption("Hy-Tek heat sheet found. It lists every club, and the race guide for parents is published from it. Pick your club below.")
        _lp = _in_box.selectbox("Which club are you?", list(_ll), index=None, placeholder="Choose your club", key="link_club_pick")
        if _in_box.button("Load this club", disabled=_lp is None, key="link_club_load"):
            _le = parse_hytek_heat_lines(_lh, _ll[_lp])
            if _le:
                st.session_state["_acc_club"] = _ll[_lp]
                st.session_state.pop("_link_heat_lines", None)
                finish_import(_le)
            else: _in_box.warning("⚠️ Nothing was found for that club.")

elif input_method == "Upload PDF":
    up = _in_box.file_uploader("Upload PDF", type=["pdf"], accept_multiple_files=True, key="pdf_up")
    # A single accepted-entries PDF (every club's entries): offer a drop-down of the clubs in it, so no keyword has to be typed
    _acc = None
    if up and len(up) == 1:
        _f0 = up[0]
        _k0 = (getattr(_f0, "name", ""), getattr(_f0, "size", 0))
        if st.session_state.get("_acc_key") != _k0:
            st.session_state["_acc_key"], st.session_state["_acc_clubs"], st.session_state["_acc_lines"] = _k0, None, None
            try:
                with _in_box, st.spinner("⏳ Reading the PDF, one moment... your clubs will appear below."):
                    _f0.seek(0)
                    with pdfplumber.open(_f0) as _pdf0: _ln0 = pdf_to_lines(_pdf0)
                    _f0.seek(0)
                    if any(ACC_SW.match(l.strip()) for l in _ln0[:600]):
                        st.session_state["_acc_lines"], st.session_state["_acc_clubs"] = _ln0, acc_clubs(_ln0)
                        st.session_state["_acc_just_found"] = True
                    elif is_confirmation_entries(_ln0) or is_hytek_entries(_ln0) or is_hytek_heats(_ln0):
                        st.session_state["_acc_lines"], st.session_state["_acc_clubs"] = _ln0, hytek_clubs(_ln0)
                        st.session_state["_acc_just_found"] = True
                    elif is_snowpen_entries(_ln0):
                        st.session_state["_acc_lines"], st.session_state["_acc_clubs"] = _ln0, snowpen_clubs(_ln0)
                        st.session_state["_acc_just_found"] = True
            except Exception:
                pass
        _acc = st.session_state.get("_acc_clubs") or None
        if st.session_state.pop("_acc_just_found", False): st.rerun()
    if _acc:
        _labels = {f"{c} ({n} swimmer{'s' if n != 1 else ''})": c for c, n in _acc.items()}
        _kwl = (club_filter or "").strip().lower()
        _idx = next((i for i, c in enumerate(_labels.values()) if c.lower() == _kwl), None) if _kwl else None
        _in_box.caption("This is the accepted-entries list for every club. Pick your club below.")
        _pick = _in_box.selectbox("Which club are you?", list(_labels), index=_idx, placeholder="Choose your club", key="acc_club_pick")
        if _in_box.button("Load this club", disabled=_pick is None, key="acc_load"):
            _chosen = _labels[_pick]
            _rg_reset()
            _ln_c = st.session_state.get("_acc_lines") or []
            if is_confirmation_entries(_ln_c): _acc_entries = parse_confirmation_lines(_ln_c, _chosen)
            elif is_hytek_entries(_ln_c): _acc_entries = parse_hytek_entry_lines(_ln_c, _chosen)
            elif is_hytek_heats(_ln_c): _acc_entries = parse_hytek_heat_lines(_ln_c, _chosen)
            elif is_snowpen_entries(_ln_c): _acc_entries = parse_snowpen_lines(_ln_c, _chosen, exact=True)
            else: _acc_entries = parse_acceptance_lines(_ln_c, _chosen, exact=True)
            if _acc_entries:
                st.session_state["_acc_club"] = _chosen
                _t = acc_meet_name(st.session_state.get("_acc_lines") or [])
                if _t and not st.session_state.get("room_pin") and not str(st.session_state.get("meet_kw", "") or "").strip(): st.session_state["meet_name"] = _t
                finish_import(_acc_entries)
            else:
                _in_box.warning("⚠️ Nothing was found for that club.")
    if up and not _acc and _in_box.button("Process PDF" if len(up) == 1 else f"Process {len(up)} PDFs"):
        with _in_box, st.spinner("⏳ Reading the PDF, one moment... your clubs will appear below."):
            _rg_reset()
            st.session_state["_acc_club"] = None
            st.session_state.pop("_club_entries", None)
            empty_files = []
            st.session_state.pop("_pdf_empty_files", None)
            for _f in up:
                try:
                    with pdfplumber.open(_f) as pdf:
                        lines = pdf_to_lines(pdf)
                    got = parse_any_lines(lines, club_filter)
                except Exception:
                    got = []
                if not got: empty_files.append(getattr(_f, "name", "file"))
                parsed_entries.extend(got)

            if parsed_entries: 
                if empty_files: st.session_state["_pdf_empty_files"] = empty_files
                import_or_offer_clubs(parsed_entries)
            else:
                if st.session_state.pop("_acc_need_club", False):
                    st.session_state["_need_kw"] = True   # shows the Club Keyword box (hidden for PDFs until the club names could not be read)
                    st.rerun()
                else:
                    _in_box.warning("⚠️ Could not detect swimmers matching your filters in this PDF. Please check the 'Club Keyword' or try using the 'Paste Text' method.")

elif input_method == "Paste Text":
    txt = _in_box.text_area("Paste Text", height=200)
    if txt and _in_box.button("Process Text"):
        with st.spinner("Processing..."):
            _rg_reset()
            st.session_state["_acc_club"] = None
            parsed_entries = parse_any_lines(txt.split("\n"), club_filter)
            
            if parsed_entries: 
                finish_import(parsed_entries)
            else:
                _in_box.warning("⚠️ Could not detect swimmers in the pasted text. Ensure the text includes standard Event, Heat, and Lane information.")

if _upd_view: _render_update_panel()
if _acc_view: _render_acc_panel()

_ce = st.session_state.get("_club_entries")
if _ce:
    with _in_box:
        st.markdown("---")
        st.markdown("#### Which club are you?")
        _cc = st.session_state.get("_club_counts") or {}
        _clab = {f"{c} ({n} swimmer{'s' if n != 1 else ''})": c for c, n in sorted(_cc.items(), key=lambda kv: kv[0].lower())}
        _clab["Everyone (all clubs)"] = None
        _cpick = st.selectbox("Club", list(_clab), index=None, placeholder="Choose your club", key="url_club_pick", label_visibility="collapsed")
        if st.button("Load this club", disabled=_cpick is None, key="url_club_load", use_container_width=True, type="primary"):
            _chosen = _clab[_cpick]
            _sel = [dict(e) for e in _ce if _chosen is None or str(e.get("_Club", "")).strip() == _chosen]
            st.session_state.pop("_club_entries", None)
            st.session_state["_acc_club"] = _chosen
            finish_import(_sel)
        if st.button("Cancel", key="url_club_cancel", use_container_width=True):
            st.session_state.pop("_club_entries", None)
            st.rerun()

# The menu above was drawn before a room's data arrived (joining by link or PIN, refreshing). If that changes whether heats exist, draw it again.
if room_is_prestart(st.session_state.get("gala_df")) != _pre_nav: st.rerun()

# ---------------------------------------------------------
# DATA PREPARATION & STATE MANAGEMENT
# ---------------------------------------------------------
if st.session_state.pop("_tm_targets_req", False) and st.session_state.get("room_pin"):   # "Save times" was tapped in the menu above
    _tf = st.session_state.get("tm_targets_file")
    try:
        _tdf = pd.read_csv(_tf)
        _need = [c for c in ("Gender", "Age", "Event", "County_Time") if c not in _tdf.columns]
        if _need: st.session_state["_add_msg"] = "Times not saved: the file needs the columns " + ", ".join(_need) + "."
        else:
            _trec = [{"room_pin": str(st.session_state["room_pin"]), "gender": safe_str(r.get("Gender")), "age": safe_int(r.get("Age"), -1), "event": safe_str(r.get("Event")), "county_time": safe_str(r.get("County_Time")), "regional_time": safe_str(r.get("Regional_Time"))} for _, r in _tdf.iterrows()]
            supabase.table("target_times").delete().eq("room_pin", str(st.session_state["room_pin"])).execute()
            for _i in range(0, len(_trec), 100): supabase.table("target_times").insert(_trec[_i:_i+100]).execute()
            st.session_state["target_df"] = fetch_room_targets(st.session_state["room_pin"])
            st.session_state["_add_msg"] = f"{len(_trec)} county and regional times saved for this room."
            if st.session_state.get("room_club") and save_club_targets(st.session_state["room_club"], _trec):
                st.session_state["_add_msg"] += f" Also kept for {st.session_state['room_club']}, so the main gala's Team Summary can use them."
    except Exception as _te:
        st.session_state["_add_msg"] = f"Times not saved: {_te}"
    st.rerun()
_sync_req = st.session_state.pop("_tm_sync_req", None)   # "Update heats & lanes" was tapped in the menu above
if _sync_req:
    with st.spinner("Updating..."): st.session_state["_add_msg"] = sync_room_from_guide(*_sync_req)
    st.rerun()
if TM_MODE and st.session_state.get("room_pin") and st.session_state.get("room_club") and datetime.now().timestamp() - st.session_state.get("_res_pull_t", 0) >= 60:
    _forced = bool(st.session_state.pop("_res_pull_say", False))   # only when Refresh live data was tapped: say what happened (loading the page stays quiet)
    st.session_state["_res_pull_t"] = datetime.now().timestamp()   # the TM's room picks up the main gala's official results, at most once a minute
    _pm = ""
    try:
        _rgp = tm_guide_pin_for_room()
        if _rgp and not st.session_state.get("tm_sync_pin") and not _forced: st.session_state["_res_pull_t"] = datetime.now().timestamp(); st.rerun()   # run again so the menu's Gala PIN box shows the gala that was found
        if not _rgp: _pm = "Could not tell which gala this room belongs to, so no results were pulled. Open ⚙️ and type the Gala PIN in the box."
        else:
            _chg = sync_results_to_room(st.session_state["room_pin"], _rgp, st.session_state["room_club"])
            if _chg is None: _pm = f"Could not read or save results for gala {_rgp}."
            else:
                if _chg: st.session_state["gala_df"] = fetch_room(st.session_state["room_pin"])
                _pm = f"Official results from gala {_rgp}: {_chg} swim{'s' if _chg != 1 else ''} updated." if _chg else f"Gala {_rgp} found: no new official results for your club yet."
            _hd = st.session_state.get("gala_df")
            if _hd is not None and not _hd.empty and "Heat" in _hd.columns and pd.to_numeric(_hd["Heat"], errors="coerce").isna().any():   # some swims still have no heat: pick the heats and lanes up as soon as the main gala has them
                _hm = sync_room_from_guide(st.session_state["room_pin"], _rgp, st.session_state["room_club"])
                if _hm.startswith("Heats and lanes updated"):
                    st.session_state["_add_msg"] = _hm
                    st.rerun()
    except Exception as _pe:
        _pm = f"Could not pull results: {_pe}"
    if _forced and _pm:
        st.session_state["_add_msg"] = _pm
        st.rerun()
_gala_pin = str(st.session_state.get("_gala_open_pin") or "").strip()
if _hub_noroom and _gala_pin:   # no club room: Team Summary reads one club out of the main gala room, picked here
    if page_selection == VIEW_SUMMARY:
        _gcl = list(guide_clubs(_gala_pin))
        _gteam = st.selectbox("Team", _gcl, index=None, placeholder="Pick a team to see its summary", key="gsum_club")
        if _gteam:
            st.session_state["gala_df"] = fetch_gala_club(_gala_pin, _gteam)
            st.session_state["target_df"] = fetch_club_targets(_gteam)   # this club's county / regional times, saved once and used at every gala
            st.session_state["room_club"] = _gteam
            st.session_state["meet_name"] = f"{_gteam} - {st.session_state.get('_gala_open_name') or 'Gala'}"
        else:
            st.session_state["gala_df"] = pd.DataFrame()
            st.session_state["target_df"] = pd.DataFrame()
    elif not st.session_state["gala_df"].empty: st.session_state["gala_df"] = pd.DataFrame()
df = st.session_state["gala_df"]
if not df.empty:
    df["_sort_heat"] = pd.to_numeric(df["Heat"], errors='coerce').fillna(9999)
    df["_sort_lane"] = pd.to_numeric(df["Lane"], errors='coerce').fillna(9999)
    if "Checked In" not in df.columns: df["Checked In"] = False
    if "Checked Out" not in df.columns: df["Checked Out"] = False
    if "Away Since" not in df.columns: df["Away Since"] = None
    if "Attendance" not in df.columns: df["Attendance"] = ""
    if "Attendance At" not in df.columns: df["Attendance At"] = None
    if "Officials Told" not in df.columns: df["Officials Told"] = False
    df["Attendance"] = df["Attendance"].fillna("").astype(str).str.strip().str.lower().replace({"nan": "", "none": ""})
    df["Officials Told"] = df["Officials Told"].fillna(False).astype(bool)
        
    df_final = df.copy()
            
    # Quickly calculate variance
    var_entry = []
    for _, row in df_final.iterrows():
        var_entry.append(calculate_variance(time_to_seconds(row.get("Achieved Time")), time_to_seconds(row.get("Entry Time"))))
    df_final["Var vs Entry"] = var_entry

    # --- APPLY GLOBAL SWIMMER SEARCH FILTER ---
    if st.session_state.get("search_query", ""):
        df_final = df_final[df_final["Swimmer"].str.contains(st.session_state["search_query"], case=False, na=False)].copy()
        search_info_slot.markdown(f"<div class='race-count' style='text-align: left;'>🔍 Showing <b>{html_escape(st.session_state['search_query'])}</b> · {len(df_final)} swims</div>", unsafe_allow_html=True)

else: 
    df_final = df


# --- Load Data section (continued): target times and the county age setting live inside the Load box ---
if st.session_state.get("room_pin"):
    with _load_box:
        st.markdown("---")
        # Closed once targets are loaded; open when the room has none
        _tg_n = len(st.session_state["target_df"])
        with st.expander(f"🎯 Room Target Times · {_tg_n} active" if _tg_n else "🎯 Room Target Times · none loaded", expanded=_tg_n == 0):
            st.markdown("#### 🎯 Room Target Times")
            if not st.session_state["target_df"].empty: st.success(f"{len(st.session_state['target_df'])} Targets active.")
            else: st.info("No targets loaded.")
            help_popover("""Targets are the county / regional qualifying times. With them loaded, the app can flag swimmers who beat a qualifying time.

Upload a **CSV file** (made in Excel or Google Sheets, saved as CSV) with these five columns, one row per age and event:

- **Gender**: M or F
- **Age**: a number, e.g. 13
- **Event**: e.g. 100m Free, 200m IM, 400m Back
- **County_Time**: e.g. 1:05.20
- **Regional_Time**: e.g. 1:01.50 (leave blank if there isn't one)

Tap **Download example file** to get a ready-made template to fill in, then upload it and tap **Link Targets**. Uploading again replaces the old targets.""")
            st.download_button("⬇️ Download example file", "Gender,Age,Event,County_Time,Regional_Time\nF,13,100m Free,1:05.20,1:01.50\nM,14,200m IM,2:30.00,2:22.00\n", "target_times_example.csv", "text/csv", key="dl_targets_example", use_container_width=True)
            target_file = st.file_uploader("Upload Targets (CSV)", type=["csv"])
            if target_file and st.button("Link Targets"):
                with st.spinner("Uploading..."):
                    try:
                        upload_df = pd.read_csv(target_file)
                        records = [{"room_pin": st.session_state["room_pin"], "gender": safe_str(r.get("Gender")), "age": safe_int(r.get("Age"), -1), "event": safe_str(r.get("Event")), "county_time": safe_str(r.get("County_Time")), "regional_time": safe_str(r.get("Regional_Time"))} for _, r in upload_df.iterrows()]
                        supabase.table("target_times").delete().eq("room_pin", st.session_state["room_pin"]).execute()
                        for i in range(0, len(records), 100): supabase.table("target_times").insert(records[i:i+100]).execute()
                        st.session_state["target_df"] = fetch_room_targets(st.session_state["room_pin"])
                        if st.session_state.get("room_club"): save_club_targets(st.session_state["room_club"], records)   # kept for the club too (Team Summary in the main gala)
                        st.rerun()
                    except Exception as e: st.error(f"Upload failed: {e}")

    _ca_room = st.session_state.get("gala_df")
    with _load_box:
        st.markdown("---")
        # County age + Pool length live in a closed box once the room has them (open when no pool length is on record yet)
        with st.expander(f"⚙️ County age {int(county_cutoff_year())} · {room_pool_length()}m pool", expanded=room_pool_saved() is None):
            st.markdown("#### 🎂 County age")
            st.caption("County and Regional times use the age each swimmer will be on 31 December of this year. Change it and every swimmer updates straight away.")
            _ca_cur_year = county_cutoff_year()
            _ca_year = st.number_input("Age on 31 Dec of", min_value=2020, max_value=2050, value=int(_ca_cur_year), step=1, key="ca_year")
            if int(_ca_year) != int(_ca_cur_year) and st.button("✅ Save year", key="ca_year_save", type="primary", use_container_width=True):
                try:
                    supabase.table("room_settings").upsert({"room_pin": str(st.session_state["room_pin"]), "county_cutoff_year": int(_ca_year)}).execute()
                    st.session_state["_cut_val"], st.session_state["_cut_key"] = int(_ca_year), st.session_state["room_pin"]
                    st.rerun()
                except Exception as _e:
                    st.error(f"Not saved: {_e}. The room_settings table may be missing in Supabase.")
            st.markdown("#### 🏊 Pool length")
            st.caption("Regional times are 50m (long course) and accept 25m times converted to 50m. For a 25m gala, pick 25m: swims are converted to 50m before they are compared with Regional times (County is not changed).")
            _pl_cur = room_pool_length()   # saved setting, else the pool length chosen for the Gala Summary, else 50m
            _pl_new = st.radio("This gala was swum in a", ["25m pool", "50m pool"], index=0 if _pl_cur == "25" else 1, horizontal=True, key="pool_len_pick")
            _pl_val = "25" if _pl_new.startswith("25") else "50"
            if _pl_val != _pl_cur and st.button("✅ Save pool length", key="pool_len_save", type="primary", use_container_width=True):
                try:
                    supabase.table("room_settings").upsert({"room_pin": str(st.session_state["room_pin"]), "pool_length": _pl_val}).execute()
                    st.session_state["_pool_val"], st.session_state["_pool_key"] = _pl_val, st.session_state["room_pin"]
                    st.rerun()
                except Exception as _e:
                    st.error(f"Not saved: {_e}. The room_settings table may need the pool_length column (see the SQL in the notes).")
        if _ca_room is not None and not _ca_room.empty:
            _ca_has = int((_ca_room["Birth Year"].astype(str).str.strip().replace({"nan": "", "None": ""}) != "").sum()) if "Birth Year" in _ca_room.columns else 0
            if _ca_has < len(_ca_room):
                _ca_missing = len(_ca_room) - _ca_has
                if st.checkbox(f"Fill in missing birth years ({_ca_missing} swim{'s' if _ca_missing != 1 else ''})", key="ca_fill"):
                    _ca_blank = _ca_room["Birth Year"].astype(str).str.strip().replace({"nan": "", "None": ""}) == "" if "Birth Year" in _ca_room.columns else _ca_room["Swimmer"].astype(bool)
                    _ca_who = sorted(_ca_room.loc[_ca_blank, "Swimmer"].astype(str).unique())
                    st.caption("No birth year (they use today's age): " + ", ".join(_ca_who))
                    _ca_f = st.file_uploader("Accepted-entries PDF (to fill in birth years)", type=["pdf"], key="ca_up")
                    if _ca_f is not None:
                        try:
                            _ca_f.seek(0)
                            with pdfplumber.open(_ca_f) as _ca_p: _ca_l = pdf_to_lines(_ca_p)
                            _ca_clubs = acc_clubs(_ca_l) if any(ACC_SW.match(l.strip()) for l in _ca_l[:600]) else {}
                        except Exception:
                            _ca_l, _ca_clubs = [], {}
                        if not _ca_clubs:
                            st.warning("This does not look like an accepted-entries list (no dates of birth found).")
                        else:
                            _ca_names = list(_ca_clubs)
                            _ca_kw = str(st.session_state.get("room_club") or club_filter or "").strip().lower()
                            _ca_i = next((i for i, c in enumerate(_ca_names) if c.lower() == _ca_kw), None)
                            _ca_pick = st.selectbox("Which club are you?", _ca_names, index=_ca_i, placeholder="Choose your club", key="ca_club")
                            if _ca_pick:
                                _ca_ent = parse_acceptance_lines(_ca_l, _ca_pick, exact=True)
                                st.session_state.pop("_import_note", None)
                                _ca_map = {_name_key(e["Swimmer"]): e["Birth Year"] for e in _ca_ent if e.get("Birth Year")}
                                _ca_now = fetch_room(st.session_state["room_pin"])
                                _ca_upd, _ca_have, _ca_none = [], set(), set()
                                for _, _r in _ca_now.iterrows():
                                    _k = _name_key(_r["Swimmer"])
                                    if _k in _ca_map:
                                        _ca_have.add(_k)
                                        if _r.get("id") is not None and not pd.isna(_r.get("id")): _ca_upd.append((_r["id"], {"birth_year": _ca_map[_k]}))
                                    else:
                                        _ca_none.add(str(_r["Swimmer"]))
                                st.write(f"**{len(_ca_have)} swimmers** matched · {len(_ca_upd)} swims will be saved")
                                if _ca_none: st.caption("Not found in the list (they keep today's age): " + ", ".join(sorted(_ca_none)[:12]) + (f" and {len(_ca_none) - 12} more" if len(_ca_none) > 12 else ""))
                                if _ca_upd and st.button("✅ Save birth years", key="ca_save", type="primary", use_container_width=True):
                                    with st.spinner("Saving..."):
                                        _ca_err = apply_room_updates(_ca_upd)
                                    if _ca_err:
                                        st.error(f"Not saved: {_ca_err}. The birth_year column may be missing in Supabase.")
                                    else:
                                        st.session_state["gala_df"] = fetch_room(st.session_state["room_pin"])
                                        st.success("Birth years saved.")
                                        st.rerun()


# --- Team Summary: tappable tiles + the list behind each number ---
def kpi_card_html(val, label, val_class="", colour=None, sub=""):
    """The same card the Summary has always drawn (colour = a CSS variable name such as 'gold')."""
    top = f' style="border-top-color: var(--{colour});"' if colour else ""
    vcol = f' style="color: var(--{colour}) !important;"' if colour else ""
    subh = f'<div class="kpi-sub">{sub}</div>' if sub else ""
    return f'<div class="kpi-card"{top}><div class="kpi-val {val_class}"{vcol}>{val}</div><div class="kpi-label">{label}</div>{subh}</div>'

def pick_summary_detail(name):
    st.session_state["summary_detail"] = name

_AVATAR_COLOURS = ["#3b82f6", "#8b5cf6", "#ec4899", "#f97316", "#14b8a6", "#ca8a04", "#16a34a", "#dc2626"]

def roll_card_html(name, age, swims, mode):
    """A Roll Call card: coloured initials, short name, age and swim count (mode 'in' = waiting to check in, 'out' = ready to go home)."""
    parts = str(name).strip().split()
    ini = ((parts[0][0] + (parts[-1][0] if len(parts) > 1 else "")) if parts else "?").upper()
    col = _AVATAR_COLOURS[sum(ord(c) for c in str(name)) % len(_AVATAR_COLOURS)]
    bits = []
    if str(age).strip() not in ("", "nan", "None"): bits.append(f"Age {html_escape(str(age))}")
    if swims: bits.append(f"{swims} swim{'s' if swims != 1 else ''}")
    out = (mode == "out")
    return (f'<div class="rc-card{" rc-out" if out else ""}" title="{html_escape(str(name))}"><div class="rc-av" style="background:{col}">{html_escape(ini)}</div>'
            f'<div class="rc-txt"><div class="rc-name">{html_escape(short_name(name))}</div><div class="rc-sub">{" · ".join(bits)}</div></div>'
            f'<div class="rc-act">{"🏠" if out else "✓"}</div></div>')

AWAY_ALERT_MIN = 20   # an away swimmer turns red after this many minutes

def away_minutes(val):
    """Minutes since an 'Away Since' time, or None when the swimmer is not away."""
    if val is None: return None
    try:
        if pd.isna(val): return None
    except Exception: pass
    sv = str(val).strip()
    if sv in ("", "nan", "None", "NaT"): return None
    ts = pd.to_datetime(sv, utc=True, errors="coerce")
    if pd.isna(ts): return None
    return max(0, int((pd.Timestamp.now(tz="UTC") - ts).total_seconds() // 60))

def _initials_colour(name):
    parts = str(name).strip().split()
    ini = ((parts[0][0] + (parts[-1][0] if len(parts) > 1 else "")) if parts else "?").upper()
    return ini, _AVATAR_COLOURS[sum(ord(c) for c in str(name)) % len(_AVATAR_COLOURS)]

def away_card_html(name, mins):
    ini, col = _initials_colour(name)
    late = " late" if mins >= AWAY_ALERT_MIN else ""
    return (f'<div class="rc-card rc-away{late}" title="{html_escape(str(name))}"><div class="rc-av" style="background:{col}">{html_escape(ini)}</div>'
            f'<div class="rc-txt"><div class="rc-name">{html_escape(short_name(name))}</div><div class="rc-sub rc-timer">{mins} min away</div></div></div>')

def here_card_html(name, age, swims):
    ini, col = _initials_colour(name)
    bits = []
    if str(age).strip() not in ("", "nan", "None"): bits.append(f"Age {html_escape(str(age))}")
    if swims: bits.append(f"{swims} swim{'s' if swims != 1 else ''}")
    return (f'<div class="rc-here" title="{html_escape(str(name))}"><div class="rc-here-top"><div class="rc-av" style="background:{col}">{html_escape(ini)}</div>'
            f'<div class="rc-txt"><div class="rc-name">{html_escape(short_name(name))}</div><div class="rc-sub">{" · ".join(bits)}</div></div></div>'
            f'<div class="rc-here-act"><div>Away</div><div>Check out</div></div></div>')

def here_grid(rows, session, swim_counts, on_away, on_out):
    """Checked-in swimmers: each card has two tap zones, Away (left) and Check out (right)."""
    with keyed_container("here_grid"):
        for _i in range(0, len(rows), 2):
            for _c, (_, _m) in zip(st.columns(2), rows[_i:_i + 2]):
                with _c:
                    _safe = re.sub(r"[^A-Za-z0-9]", "_", f"here_{session}_{_m['Swimmer']}")
                    with keyed_container(f"rccard_{_safe}"):
                        st.markdown(here_card_html(_m["Swimmer"], _m["Age"], swim_counts.get(_m["Swimmer"], 0)), unsafe_allow_html=True)
                        st.button("Away", key=f"rcbtnA_{_safe}", on_click=on_away, args=(_m["Swimmer"], session), use_container_width=True)
                        st.button("Check out", key=f"rcbtnB_{_safe}", on_click=on_out, args=(_m["Swimmer"], session), use_container_width=True)

def away_grid(away_list, session, on_back):
    """Swimmers who are away with parents: tap the card when they are back. away_list = [(name, minutes), ...]"""
    with keyed_container("away_grid"):
        for _i in range(0, len(away_list), 2):
            for _c, (_nm, _mn) in zip(st.columns(2), away_list[_i:_i + 2]):
                with _c:
                    _safe = re.sub(r"[^A-Za-z0-9]", "_", f"away_{session}_{_nm}")
                    with keyed_container(f"rccard_{_safe}"):
                        st.markdown(away_card_html(_nm, _mn), unsafe_allow_html=True)
                        st.button("Back", key=f"rcbtn_{_safe}", on_click=on_back, args=(_nm, session), use_container_width=True)

def heat_card_html(name, lane, age, away_min=None, heat=None, entry=None):
    """A marshalling card: the swimmer's name, then Heat and Lane in plain bold text, and age. Tap = into marshalling."""
    ln = str(lane).strip()
    hl = (f"Heat {html_escape(str(heat).strip())} · " if heat is not None and str(heat).strip() not in ("", "nan", "None") else "") + f"Lane {html_escape(ln)}"
    _en = str(entry).strip() if entry is not None else ""
    _age = f" · Age {html_escape(str(age))}" if str(age).strip() not in ("", "nan", "None") else ""
    if _en and _en.upper() not in ("NT", "N/A", "NAN", "NONE"):
        # Entry time (with the age) is kept together; on a phone it drops to its own line (see .rc-ent in the CSS)
        sub = f'<b>{hl}</b><span class="rc-ent"><span class="rc-dot"> · </span><b>Entry {html_escape(_en)}</b>{_age}</span>'
    else:
        sub = f"<b>{hl}</b>" + _age
    if away_min is not None: sub += f' · <span class="rc-away-tag{" late" if away_min >= AWAY_ALERT_MIN else ""}">Away {away_min} min</span>'
    return (f'<div class="rc-card" title="{html_escape(str(name))}">'
            f'<div class="rc-txt"><div class="rc-name rc-wrap">{html_escape(str(name))}</div><div class="rc-sub wrap">{sub}</div></div>'
            f'<div class="rc-act">→</div></div>')

def att_events_text(rows_df):
    """'201 100m IM · 207 50m Fly' for the events a swimmer has in a session."""
    items = sorted({(_evt_no(e), extract_standard_event(e) or str(e)) for e in rows_df["Event"]})
    return " · ".join((f"{n} {t}" if n != -1 else t) for n, t in items)

def att_when(val):
    """'Wed 9:40 pm' (UK time) for a saved attendance timestamp."""
    ts = pd.to_datetime(str(val), utc=True, errors="coerce")
    if pd.isna(ts): return ""
    return ts.tz_convert("Europe/London").strftime("%a %-I:%M %p").replace("AM", "am").replace("PM", "pm")

def att_row_html(name, ev_txt, status, when="", told=None, sub_text=None):
    """A swimmer card for the attendance list (told=None) or the 'tell the officials' list (told True/False)."""
    ini, col = _initials_colour(name)
    if told is None:
        cls, tagc, tag = {"late": ("att-late", "late", "Late"), "withdrawn": ("att-withdrawn", "out", "Withdrawn"), "noshow": ("att-noshow", "out", "No-show")}.get(status, ("", "", "Attending"))
        sub = ev_txt + (f" · {when}" if when and status in ("withdrawn", "noshow") else "")
    else:
        cls, tagc, tag = ("att-told", "told", "✓ Told") if told else ("att-withdrawn", "out", "Not told yet")
        sub = ("Withdrawn" if status == "withdrawn" else "No-show") + (f" {when}" if when else "") + (f" · {ev_txt}" if ev_txt else "")
    if sub_text is not None: sub = sub_text + (f" · {when}" if when else "")
    return (f'<div class="rc-card {cls}" title="{html_escape(str(name))}"><div class="rc-av" style="background:{col}">{html_escape(ini)}</div>'
            f'<div class="rc-txt"><div class="rc-name">{html_escape(str(name))}</div><div class="rc-sub wrap">{html_escape(sub)}</div></div>'
            f'<span class="att-tag {tagc}">{html_escape(tag)}</span></div>')

def rc_banner_html(kind, big, small, go, icon=None):
    return (f'<div class="rc-banner {kind}"><div class="ico">{icon or ("!" if kind.split()[0] == "warn" else "✓")}</div>'
            f'<div><div class="big">{html_escape(big)}</div><div class="sm">{html_escape(small)}</div></div><div class="go">{html_escape(go)}</div></div>')

def section_title(text):
    st.markdown(f'<div class="sec-title">{html_escape(text)}</div>', unsafe_allow_html=True)

def roll_grid(grid_key, mode, rows, session, swim_counts, on_click, on_name=None):
    """Two cards per row; tapping a card (invisible button on top) runs on_click(swimmer, session). With on_name, only the tick on the right runs on_click and the rest of the card (the name) runs on_name."""
    with keyed_container(grid_key):
        for _i in range(0, len(rows), 2):
            for _c, (_, _m) in zip(st.columns(2), rows[_i:_i + 2]):
                with _c:
                    _safe = re.sub(r"[^A-Za-z0-9]", "_", f"{mode}_{session}_{_m['Swimmer']}")
                    with keyed_container(f"rccard_{_safe}"):
                        st.markdown(roll_card_html(_m["Swimmer"], _m["Age"], swim_counts.get(_m["Swimmer"], 0), mode), unsafe_allow_html=True)
                        if on_name:
                            st.button("More", key=f"rcbtnN_{_safe}", on_click=on_name, args=(_m["Swimmer"], session), use_container_width=True)
                            st.button("Check in", key=f"rcbtnT_{_safe}", on_click=on_click, args=(_m["Swimmer"], session), use_container_width=True)
                        else:
                            st.button("Check in" if mode == "in" else "Check out", key=f"rcbtn_{_safe}", on_click=on_click, args=(_m["Swimmer"], session), use_container_width=True)

def kpi_grid(group, tiles):
    """A row of cards; tapping a card asks for its detail list (tiles = [(name, card html), ...])."""
    with keyed_container(f"tilegrid_{group}"):
        for col, (name, card) in zip(st.columns(len(tiles)), tiles):
            with col:
                with keyed_container(f"tile_{name}"):
                    st.markdown(card, unsafe_allow_html=True)
                    st.button("Details ›", key=f"tilebtn_{name}", on_click=pick_summary_detail, args=(name,), use_container_width=True)

def _event_label(e):
    n, std = get_event_num(e), extract_standard_event(e)
    return f"{n} · {std}" if (n != 9999 and std) else (str(n) if n != 9999 else str(e))

def summary_detail_table(key, df, county_list=(), regional_list=(), newc_list=(), newr_list=()):
    """The swims behind one Team Summary tile -> (heading, note, DataFrame). Uses the same rules as the tile numbers."""
    ach_u, not_u = df["Achieved Time"].astype(str).str.upper(), df["Coach Notes"].astype(str).str.upper()
    is_dq = ach_u.str.contains("DQ") | not_u.str.contains("DQ")
    is_out = ach_u.str.contains("DNC|WD|WITHDRAWN|DNS") | not_u.str.contains("DNC|WD|WITHDRAWN|DNS")
    is_done = (df["Achieved Time"] != "") & (~ach_u.str.contains("DNC|WD|WITHDRAWN|DNS|DQ")) & (~not_u.str.contains("DNC|WD|WITHDRAWN|DNS|DQ"))
    faster = df["Var vs Entry"].astype(str).str.startswith("✅")
    plc = df["Placement"].fillna("") if "Placement" in df.columns else pd.Series("", index=df.index)

    def frame(d, cols):
        d = d.copy()
        d["_s"] = pd.to_numeric(d["Session"], errors="coerce").fillna(0) if "Session" in d.columns else 0
        d["_e"] = d["Event"].map(get_event_num)
        d["_h"] = pd.to_numeric(d["Heat"], errors="coerce").fillna(0) if "Heat" in d.columns else 0
        d["_l"] = pd.to_numeric(d["Lane"], errors="coerce").fillna(0) if "Lane" in d.columns else 0
        d = d.sort_values(["_s", "_e", "_h", "_l"])
        out = pd.DataFrame({"Swimmer": d["Swimmer"], "Event": d["Event"].map(_event_label)})
        for c in cols:
            if c == "Time": out["Time"] = d["Achieved Time"]
            elif c == "Entry": out["Entry"] = d["Entry Time"]
            elif c == "vs Entry": out["vs Entry"] = d["Var vs Entry"]
            elif c in d.columns: out[c] = d[c]
        return out.reset_index(drop=True)

    if key == "done":
        return "✅ Swims done", "", frame(df[is_done], ["Entry", "Time", "vs Entry"])
    if key in ("faster", "pct"):
        d = df[faster].copy()
        d["_gain"] = d.apply(lambda r: (time_to_seconds(r.get("Achieved Time")) or 0) - (time_to_seconds(r.get("Entry Time")) or 0), axis=1)
        d = d.sort_values("_gain")
        out = pd.DataFrame({"Swimmer": d["Swimmer"], "Event": d["Event"].map(_event_label), "Entry": d["Entry Time"], "Time": d["Achieved Time"], "Faster by": d["Var vs Entry"].astype(str).str.replace("✅ -", "", regex=False)}).reset_index(drop=True)
        done_n = int(is_done.sum())
        note = f"{len(out)} of {done_n} finished swims were faster than their entry time ({int(len(out) / done_n * 100) if done_n else 0}%). Biggest gains first."
        return ("⚡ Faster than entry" if key == "faster" else "📈 % faster than entry"), note, out
    if key == "dq":
        return "🔴 Disqualified", "", frame(df[is_dq], ["Session", "Heat", "Lane"])
    if key == "out":
        return "🚫 Withdrawn / did not start", "", frame(df[is_out], ["Session", "Heat", "Lane"])
    if key == "rem":
        return "⏳ Swims remaining", "In race order.", frame(df[~(is_done | is_dq | is_out)], ["Session", "Heat", "Lane", "Entry"])
    if key in ("county", "regional"):
        rows = county_list if key == "county" else regional_list
        out = pd.DataFrame(rows, columns=["Swimmer", "Event", "Time", "Standard"]) if rows else pd.DataFrame(columns=["Swimmer", "Event", "Time", "Standard"])
        out["Event"] = out["Event"].map(_event_label)
        note = "Swims at or under the county time (includes regional)." if key == "county" else "Swims at or under the regional time."
        return ("County consideration time achieved" if key == "county" else "Regional consideration time achieved"), note, out
    if key in ("newcounty", "newregional"):
        rows = newc_list if key == "newcounty" else newr_list
        _nc = ["Swimmer", "Event", "Entry", "Time", "Standard", "Under by"]
        out = pd.DataFrame(rows, columns=_nc) if rows else pd.DataFrame(columns=_nc)
        out["Event"] = out["Event"].map(_event_label)
        note = "Swims that beat the " + ("county" if key == "newcounty" else "regional") + " time today, where the ENTRY time was slower than the standard. Swimmers who already had the time on entry are not listed."
        return ("🚀 New county times" if key == "newcounty" else "🚀 New regional times"), note, out
    if key in ("gold", "silver", "bronze"):
        badge = {"gold": "🥇 1st", "silver": "🥈 2nd", "bronze": "🥉 3rd"}[key]
        return f"{badge[:1]} {key.title()} medals", "", frame(df[plc == badge], ["Time"])
    return "Details", "", pd.DataFrame()

def _render_summary_detail(title, note, table):
    st.subheader(title)
    if note: st.caption(note)
    if table.empty: st.info("Nothing here yet.")
    else:
        st.caption(f"{len(table)} swim{'s' if len(table) != 1 else ''}")
        st.dataframe(table, hide_index=True, use_container_width=True)

_st_dialog = getattr(st, "dialog", None)
if _st_dialog:
    @_st_dialog("Details")
    def open_summary_detail(title, note, table): _render_summary_detail(title, note, table)
else:
    def open_summary_detail(title, note, table):  # older Streamlit: show it in an open panel instead of a pop-up window
        with st.expander("Details", expanded=True): _render_summary_detail(title, note, table)

def build_gala_report(df, target_df, meet="", full_names=False):
    """One-click PDF of how the team did (A4): headline numbers, charts, medals, new qualifying times, DQs and every swim.
    Uses the whole gala (not the search filter). Same rules as the Team Summary tiles. Needs the 'reportlab' package."""
    import unicodedata
    from io import BytesIO
    from datetime import datetime
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, KeepTogether, PageBreak
    from reportlab.graphics.shapes import Drawing, Rect, String, Circle

    def T(x):  # the built-in PDF fonts only know Latin-1: keep é, ö... and drop anything else; escape for Paragraph
        s = "" if x is None else str(x)
        try: s.encode("latin-1")
        except UnicodeEncodeError: s = unicodedata.normalize("NFKD", s).encode("latin-1", "ignore").decode("latin-1")
        return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    def raw(x): return T(x).replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")

    NAVY, GOLD, SILVER, BRONZE = colors.HexColor("#0f172a"), colors.HexColor("#d4a017"), colors.HexColor("#94a3b8"), colors.HexColor("#b45309")
    GREEN, RED, AMBER, SLATE, LIGHT, BLUE, PURPLE = (colors.HexColor(c) for c in ("#16a34a", "#dc2626", "#d97706", "#64748b", "#f1f5f9", "#2563eb", "#7c3aed"))
    def _rep_name(n):   # first name in full + surname initial ("Aurora-Noelle M."), so long first names are not cut off
        parts = str(n).strip().split()
        return f"{parts[0]} {parts[-1][0]}." if len(parts) > 1 else str(n)
    nm = (lambda n: str(n)) if full_names else _rep_name
    meet = meet or "Gala"

    d = df.copy()
    for c in ("Swimmer", "Event", "Entry Time", "Achieved Time", "Coach Notes", "Placement", "Heat", "Lane", "Session"):
        if c not in d.columns: d[c] = ""
        d[c] = d[c].fillna("").astype(str)
    ach_u, not_u = d["Achieved Time"].str.upper(), d["Coach Notes"].str.upper()
    is_dq = ach_u.str.contains("DQ") | not_u.str.contains("DQ")
    is_out = ach_u.str.contains("DNC|WD|WITHDRAWN|DNS") | not_u.str.contains("DNC|WD|WITHDRAWN|DNS")
    is_done = (d["Achieved Time"].str.strip() != "") & ~ach_u.str.contains("DNC|WD|WITHDRAWN|DNS|DQ") & ~not_u.str.contains("DNC|WD|WITHDRAWN|DNS|DQ")
    has_t = target_df is not None and not target_df.empty

    faster, notfaster, odd, by_event = [], 0, 0, {}
    medals = {"1st": [], "2nd": [], "3rd": []}
    reg, cou, n_reg, n_cou = [], [], 0, 0
    for i, r in d.iterrows():
        evt = extract_standard_event(r["Event"]) or r["Event"]
        pl = r["Placement"].strip()
        _medal = {"🥇 1st": "1st", "🥈 2nd": "2nd", "🥉 3rd": "3rd"}.get(pl)  # exactly 1st / 2nd / 3rd: 21st, 22nd, 23rd... are not medals
        if _medal and not is_dq[i]: medals[_medal].append((nm(r["Swimmer"]), evt, r["Achieved Time"], r["Swimmer"]))
        if not is_done[i]: continue
        ach, ent = time_to_seconds(r["Achieved Time"]), time_to_seconds(r["Entry Time"])
        bucket = by_event.setdefault(evt, [0, 0])
        if ent and ach is not None and time_check(r["Achieved Time"], r["Entry Time"]): odd += 1
        if ent and ach is not None and ach < ent and not time_check(r["Achieved Time"], r["Entry Time"]):
            faster.append((ent - ach, nm(r["Swimmer"]), evt, r["Entry Time"], r["Achieved Time"])); bucket[0] += 1
        else: notfaster += 1; bucket[1] += 1
        if has_t and ach is not None:
            m = target_df[(target_df["Gender"] == extract_gender(r["Event"])) & (target_df["Age"] == target_age(r)) & (target_df["Event"].str.lower() == (extract_standard_event(r["Event"]) or "").lower())]
            if not m.empty:
                c_sec, r_sec = time_to_seconds(m.iloc[0].get("County_Time", "")), time_to_seconds(m.iloc[0].get("Regional_Time", ""))
                if c_sec and ach <= c_sec: n_cou += 1
                _ach_r, _ent_r = reg_basis(ach, r), reg_basis(ent, r)
                if r_sec and _ach_r <= r_sec: n_reg += 1
                if r_sec and _ach_r <= r_sec and _ent_r and _ent_r > r_sec: reg.append((nm(r["Swimmer"]), evt, r["Achieved Time"], m.iloc[0].get("Regional_Time", ""), seconds_to_time(_ach_r) if _ach_r != ach else ""))
                elif c_sec and ach <= c_sec and ent and ent > c_sec: cou.append((nm(r["Swimmer"]), evt, r["Achieved Time"], m.iloc[0].get("County_Time", ""), ""))
    faster.sort(key=lambda x: -x[0])
    total, n_done, n_dq, n_out = len(d), int(is_done.sum()), int(is_dq.sum()), int(is_out.sum())
    n_rem = max(0, total - n_done - n_dq - n_out)
    finished = min(total, n_done + n_dq + n_out)
    n_fast = len(faster)

    W = A4[0] - 2 * 18 * mm
    base = ParagraphStyle("b", fontName="Helvetica", fontSize=9, leading=12, textColor=NAVY)
    h2 = ParagraphStyle("h2", parent=base, fontName="Helvetica-Bold", fontSize=13, leading=16, spaceBefore=10, spaceAfter=5, keepWithNext=1)
    small = ParagraphStyle("s", parent=base, fontSize=7.5, leading=10, textColor=SLATE)
    cell = ParagraphStyle("c", parent=base, fontSize=8, leading=10)

    story = []
    # Title gets its own paragraph with proper line spacing; long titles use a smaller size so they wrap neatly
    _tsize = 20 if len(meet) <= 28 else (17 if len(meet) <= 45 else 14)
    _ttl = ParagraphStyle("ttl", parent=base, fontName="Helvetica-Bold", fontSize=_tsize, leading=_tsize * 1.25, textColor=colors.white, spaceAfter=4)
    _sub = ParagraphStyle("sub", parent=base, fontSize=10, leading=13, textColor=colors.HexColor("#cbd5e1"))
    band = Table([[[Paragraph(T(meet), _ttl), Paragraph(f'Team report &nbsp;|&nbsp; {datetime.now().strftime("%d %B %Y")}', _sub)]]], colWidths=[W], hAlign="LEFT")
    band.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), NAVY), ("LEFTPADDING", (0, 0), (-1, -1), 14), ("TOPPADDING", (0, 0), (-1, -1), 14), ("BOTTOMPADDING", (0, 0), (-1, -1), 14), ("LINEBELOW", (0, 0), (-1, -1), 4, GOLD)]))
    story += [band, Spacer(1, 10)]

    # headline tiles
    tile_style = ParagraphStyle("t", parent=base, leading=15)
    def tile(big, label, colour):
        return Paragraph(f'<font size="22" color="{colour.hexval().replace("0x", "#")}"><b>{T(big)}</b></font><br/><font size="7" color="#64748b">{T(label)}</font>', ParagraphStyle("t2", parent=base, leading=25))
    pct = lambda a, b: f"{int(a / b * 100)}%" if b else "-"
    tiles = [tile(f"{finished}/{total}", "SWIMS FINISHED", NAVY), tile(f"{n_fast}", f"FASTER THAN ENTRY ({pct(n_fast, n_done)})", GREEN),
             tile(f"{len(medals['1st'])}-{len(medals['2nd'])}-{len(medals['3rd'])}", "GOLD - SILVER - BRONZE", GOLD)]
    if has_t: tiles.append(tile(f"{n_cou} / {n_reg}", "COUNTY / REGIONAL CONSIDERATION TIMES", PURPLE))
    else: tiles.append(tile(f"{n_dq}", "DISQUALIFIED", RED))
    tt = Table([tiles], colWidths=[W / 4] * 4, hAlign="LEFT")
    tt.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), LIGHT), ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#e2e8f0")), ("INNERGRID", (0, 0), (-1, -1), 0.5, colors.white),
                            ("TOPPADDING", (0, 0), (-1, -1), 9), ("BOTTOMPADDING", (0, 0), (-1, -1), 9), ("LEFTPADDING", (0, 0), (-1, -1), 10), ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
    story += [tt]

    # chart 1: how the swims went (one stacked bar)
    story.append(Paragraph("How the swims went", h2))
    segs = [("Faster than entry", n_fast, GREEN), ("Not faster", notfaster, SLATE), ("Disqualified", n_dq, RED), ("Withdrawn / DNS", n_out, AMBER), ("Still to swim", n_rem, colors.HexColor("#cbd5e1"))]
    dr = Drawing(W, 62)
    x = 0
    for label, n, col in segs:
        if total and n:
            w = W * n / total
            dr.add(Rect(x, 30, w, 24, fillColor=col, strokeColor=colors.white, strokeWidth=1))
            if w > 22: dr.add(String(x + w / 2, 38, str(n), fontName="Helvetica-Bold", fontSize=10, fillColor=colors.white if col != colors.HexColor("#cbd5e1") else NAVY, textAnchor="middle"))
            x += w
    lx = 0
    for label, n, col in segs:
        txt = f"{label} ({n})"
        dr.add(Rect(lx, 8, 8, 8, fillColor=col, strokeColor=None)); dr.add(String(lx + 11, 9, txt, fontName="Helvetica", fontSize=7.5, fillColor=NAVY)); lx += 11 + 4.0 * len(txt) + 12
    dr.hAlign = "LEFT"; story.append(dr)

    # chart 2: medals
    if any(medals.values()):
        story.append(Paragraph("Medals", h2))
        dm = Drawing(W, 70)
        for k, (lab, col) in enumerate((("1st", GOLD), ("2nd", SILVER), ("3rd", BRONZE))):
            cx = W / 6 + k * W / 3
            dm.add(Circle(cx, 40, 26, fillColor=col, strokeColor=colors.white, strokeWidth=2))
            dm.add(String(cx, 34, str(len(medals[lab])), fontName="Helvetica-Bold", fontSize=22, fillColor=colors.white, textAnchor="middle"))
            dm.add(String(cx, 4, {"1st": "Gold", "2nd": "Silver", "3rd": "Bronze"}[lab], fontName="Helvetica-Bold", fontSize=9, fillColor=NAVY, textAnchor="middle"))
        dm.hAlign = "LEFT"; story.append(dm)

    # chart 3: biggest improvements
    if faster:
        top = faster[:8]
        story.append(Paragraph("Biggest improvements on entry time (seconds faster)", h2))
        dh = Drawing(W, 17 * len(top) + 4)
        mx = max(g for g, *_ in top) or 1
        lab_w, bar_max = 215, W - 215 - 50
        for k, (g, who, evt, ent, ach) in enumerate(top):
            y = 17 * (len(top) - 1 - k) + 4
            dh.add(String(lab_w - 6, y + 3, T(f"{who} - {evt}")[:42], fontName="Helvetica", fontSize=8, fillColor=NAVY, textAnchor="end"))
            dh.add(Rect(lab_w, y, max(2, bar_max * g / mx), 11, fillColor=GREEN, strokeColor=None))
            dh.add(String(lab_w + max(2, bar_max * g / mx) + 4, y + 2.5, f"-{g:.2f}s", fontName="Helvetica-Bold", fontSize=8, fillColor=NAVY))
        dh.hAlign = "LEFT"; story.append(dh)

    # chart 4: by event type
    ev = sorted(by_event.items(), key=lambda kv: -(kv[1][0] + kv[1][1]))[:8]
    if ev:
        story.append(Paragraph("Faster than entry, by event", h2))
        de = Drawing(W, 17 * len(ev) + 4)
        mx = max(a + b for _, (a, b) in ev) or 1
        lab_w, bar_max = 110, W - 110 - 60
        for k, (evt, (a, b)) in enumerate(ev):
            y = 17 * (len(ev) - 1 - k) + 4
            de.add(String(lab_w - 6, y + 3, T(evt)[:24], fontName="Helvetica", fontSize=8, fillColor=NAVY, textAnchor="end"))
            wa, wb = bar_max * a / mx, bar_max * b / mx
            if a: de.add(Rect(lab_w, y, wa, 11, fillColor=GREEN, strokeColor=None))
            if b: de.add(Rect(lab_w + wa, y, wb, 11, fillColor=colors.HexColor("#cbd5e1"), strokeColor=None))
            de.add(String(lab_w + wa + wb + 4, y + 2.5, f"{a} of {a + b}", fontName="Helvetica", fontSize=8, fillColor=NAVY))
        lg = Drawing(W, 14)
        lg.add(Rect(lab_w, 3, 8, 8, fillColor=GREEN, strokeColor=None)); lg.add(String(lab_w + 12, 4, "faster than entry", fontName="Helvetica", fontSize=7.5, fillColor=NAVY))
        lg.add(Rect(lab_w + 95, 3, 8, 8, fillColor=colors.HexColor("#cbd5e1"), strokeColor=None)); lg.add(String(lab_w + 107, 4, "not faster", fontName="Helvetica", fontSize=7.5, fillColor=NAVY))
        de.hAlign = "LEFT"; lg.hAlign = "LEFT"; story += [de, lg]
    if odd: story.append(Paragraph(f"{odd} logged time{'s are' if odd != 1 else ' is'} more than 25% away from the entry time and left out of the 'faster' figures: please check {'them' if odd != 1 else 'it'}.", small))

    def table(head, rows, widths, hdr_colour=NAVY):
        data = [[Paragraph(f'<font color="white"><b>{T(h)}</b></font>', cell) for h in head]] + [[Paragraph(T(c), cell) for c in row] for row in rows]
        t = Table(data, colWidths=widths, repeatRows=1, hAlign="LEFT")
        t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), hdr_colour), ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, LIGHT]), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                               ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3), ("LINEBELOW", (0, -1), (-1, -1), 0.5, colors.HexColor("#e2e8f0"))]))
        return t

    # the lists follow straight on from the charts (no forced page break, so no half-empty page)
    story.append(Paragraph("Medal winners", h2))
    # one row per swimmer: how many of each, then which events
    _mw = {}
    for lab, key in (("Gold", "1st"), ("Silver", "2nd"), ("Bronze", "3rd")):
        for (who, evt, tm, full) in medals[key]:
            e = _mw.setdefault(str(full).strip().lower(), {"name": who, "Gold": [], "Silver": [], "Bronze": []})
            e[lab].append(evt)
    _mrows = []
    for e in sorted(_mw.values(), key=lambda e: (-len(e["Gold"]), -len(e["Silver"]), -len(e["Bronze"]), e["name"].lower())):
        evs = "; ".join(f"{lab}: {', '.join(e[lab])}" for lab in ("Gold", "Silver", "Bronze") if e[lab])
        _mrows.append((e["name"], str(len(e["Gold"])), str(len(e["Silver"])), str(len(e["Bronze"])), evs))
    story.append(table(["Swimmer", "Gold", "Silver", "Bronze", "Events"], _mrows, [100, 32, 36, 40, W - 208]) if _mrows else Paragraph("No official placements yet.", base))
    story.append(Paragraph("New qualifying times (beat the standard today for the first time)", h2))
    _conv = room_pool_length() == "25" and any(x[4] for x in reg)
    if _conv:
        qrows = [("Regional", w, e, t, c, s) for (w, e, t, s, c) in reg] + [("County", w, e, t, "", s) for (w, e, t, s, c) in cou]
        story.append(table(["Standard", "Swimmer", "Event", "Time (25m)", "In 50m", "Target"], qrows, [58, 110, 110, 70, 62, W - 410]))
        story.append(Paragraph("Regional times are 50m. Swims in a 25m pool are converted to 50m with the Swim England equivalent-time algorithm before they are compared.", small))
    else:
        qrows = [("Regional", w, e, t, s) for (w, e, t, s, c) in reg] + [("County", w, e, t, s) for (w, e, t, s, c) in cou]
        story.append(table(["Standard", "Swimmer", "Event", "Time", "Target"], qrows, [60, 130, 150, 90, W - 430]) if qrows else Paragraph("None yet." if has_t else "No target times loaded for this room.", base))
    story.append(Paragraph("Disqualified and withdrawn", h2))
    # one line per swimmer: what they were DQ'd or withdrawn from
    _ow = {}
    for i, r in d.iterrows():
        if is_dq[i] or is_out[i]:
            e = _ow.setdefault(str(r["Swimmer"]).strip().lower(), {"name": nm(r["Swimmer"]), "dq": [], "wd": []})
            e["dq" if is_dq[i] else "wd"].append(extract_standard_event(r["Event"]) or r["Event"])
    orows = [(e["name"], ", ".join(e["dq"]), ", ".join(e["wd"])) for e in sorted(_ow.values(), key=lambda e: e["name"].lower())]
    story.append(table(["Swimmer", "Disqualified", "Withdrawn / DNS"], orows, [100, (W - 100) / 2, (W - 100) / 2], RED) if orows else Paragraph("None.", base))

    # every swim: one block per swimmer, the name once as the heading
    story.append(Paragraph("Every swim", h2))
    story.append(Paragraph("+/- is against the entry time (green = faster, red = slower). Withdrawn swims are listed in grey under each swimmer.", small))
    story.append(Spacer(1, 4))
    cell_r = ParagraphStyle("cr", parent=cell, alignment=2)
    cell_w = ParagraphStyle("cw", parent=cell, textColor=SLATE, fontSize=7.5)
    d["_n"] = d["Swimmer"].str.strip().str.lower(); d["_e"] = d["Event"].map(get_event_num)
    _bw = [W - 250, 65, 70, 55, 60]
    for _key, grp in d.sort_values(["_n", "_e"]).groupby("_n", sort=True):
        _who = nm(grp.iloc[0]["Swimmer"])
        data = [[Paragraph(f'<font color="white"><b>{T(_who)}</b></font>', cell)] + [Paragraph(f'<font color="white" size="7">{h}</font>', cell_r) for h in ("Entry", "Time", "+/- s", "Place")]]
        wd = []
        for i, r in grp.iterrows():
            _en = get_event_num(r["Event"])
            _evt = f"{'' if _en == 9999 else str(_en) + ' '}{extract_standard_event(r['Event']) or r['Event']}".strip()
            if is_out[i] and not is_dq[i]: wd.append(_evt); continue
            a, e = time_to_seconds(r["Achieved Time"]), time_to_seconds(r["Entry Time"])
            diff = ""
            if is_done[i] and a is not None and e:
                _c = "#16a34a" if a < e else "#dc2626"
                diff = f'<font color="{_c}">{"-" if a < e else "+"}{abs(a - e):.2f}</font>'
            place = "" if is_dq[i] else re.sub(r"^[^0-9]+", "", r["Placement"].strip())
            data.append([Paragraph(T(_evt), cell), Paragraph(T(r["Entry Time"]), cell_r), Paragraph("DQ" if is_dq[i] else T(r["Achieved Time"]), cell_r), Paragraph(diff, cell_r), Paragraph(T(place), cell_r)])
        if wd: data.append([Paragraph("Withdrawn / DNS: " + T(", ".join(wd)), cell_w), "", "", "", ""])
        t = Table(data, colWidths=_bw, hAlign="LEFT")
        sty = [("BACKGROUND", (0, 0), (-1, 0), NAVY), ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, LIGHT]), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
               ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2), ("LINEBELOW", (0, -1), (-1, -1), 0.5, colors.HexColor("#e2e8f0"))]
        if wd: sty.append(("SPAN", (0, len(data) - 1), (-1, len(data) - 1)))
        t.setStyle(TableStyle(sty))
        story += [KeepTogether([t]), Spacer(1, 5)]

    def footer(canvas, doc):
        canvas.saveState(); canvas.setFont("Helvetica", 7.5); canvas.setFillColor(SLATE)
        canvas.drawString(18 * mm, 10 * mm, T(f"{meet} - team report"))
        canvas.drawRightString(A4[0] - 18 * mm, 10 * mm, f"Page {doc.page}")
        canvas.restoreState()
    buf = BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm, bottomMargin=18 * mm, title=f"{raw(meet)} - team report", author="Swim Gala Hub").build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()

# --- 🏆 GALA SUMMARY: World Aquatics ("FINA") points for every swimmer at the gala -----------------------------------
# Base times (1000 points) for the 25m course, from the official World Aquatics table "SCM (25m) 2026", valid 1 Sep 2026 - 31 Aug 2027.
# The table is fixed for the season (not live): add the next one each September.
WA_TABLES = {
    ("25m", "2026"): {
        "label": "World Aquatics points, short course (25m) 2026/27 (valid 1 Sep 2026 - 31 Aug 2027)",
        "M": {"50 Free": 19.90, "100 Free": 44.84, "200 Free": 98.61, "400 Free": 212.25, "800 Free": 440.46, "1500 Free": 846.88,
              "50 Back": 22.11, "100 Back": 48.16, "200 Back": 105.12, "50 Breast": 24.95, "100 Breast": 55.28, "200 Breast": 119.52,
              "50 Fly": 21.32, "100 Fly": 47.68, "200 Fly": 106.85, "100 IM": 49.28, "200 IM": 108.88, "400 IM": 234.81},
        "F": {"50 Free": 22.83, "100 Free": 49.93, "200 Free": 109.36, "400 Free": 230.25, "800 Free": 474.00, "1500 Free": 908.24,
              "50 Back": 25.23, "100 Back": 54.02, "200 Back": 117.33, "50 Breast": 28.37, "100 Breast": 62.36, "200 Breast": 132.50,
              "50 Fly": 23.72, "100 Fly": 52.71, "200 Fly": 119.32, "100 IM": 55.11, "200 IM": 121.63, "400 IM": 255.48},
    },
}

def wa_event_key(title):
    """'Event 402 Female 09 Yrs/Over 200m IM' -> '200 IM'. None for relays and anything that is not a standard individual event."""
    t = str(title).lower()
    if "relay" in t or re.search(r"\d\s*x\s*\d", t): return None
    m = re.search(r"(\d{2,4})\s*m?(?:etre|eter)?s?\s+(free\w*|back\w*|breast\w*|fly|butter\w*|ind\w*\.?\s*medl\w*|medl\w*|im)\b", t)
    if not m: return None
    stroke = m.group(2)
    stroke = "Free" if stroke.startswith("free") else "Back" if stroke.startswith("back") else "Breast" if stroke.startswith("breast") else "Fly" if (stroke == "fly" or stroke.startswith("butter")) else "IM"
    return f"{m.group(1)} {stroke}"

def wa_gender(title):
    t = str(title).lower()
    if re.search(r"female|girl|women|ladies", t): return "F"
    if re.search(r"\bmale\b|\bboy|\bmen\b", t): return "M"
    return None

def wa_time_seconds(txt):
    m = re.match(r"^(?:(\d+):)?(\d{1,3})\.(\d{2})$", str(txt).strip())
    return (int(m.group(1) or 0) * 60 + int(m.group(2)) + int(m.group(3)) / 100) if m else None

def wa_points(base, seconds):
    """World Aquatics points: 1000 x (base time / swim time) cubed, whole points (rounded down)."""
    return int((1000.0 * (base / seconds) ** 3) // 1)

_GALA_TIME = re.compile(r"\b(\d+:\d{2}\.\d{2}|\d{1,3}\.\d{2})\b")
_GALA_ROW = re.compile(r"^\s*(\d+)\.?\s+(?:\d+\s+)?([A-Za-z\-\'\s]+?)\s+(\d{1,2})\s+(.*)$")

def _read_results_page(link, headers):
    """Every placed swim on one results page (all clubs): event, place, name, age, club, time. Same page layout the medal fetch reads."""
    rows, evt_no, stroke, gender, is_results, saw_header, recent = [], "", "", "", False, False, []
    try:
        psoup = BeautifulSoup(requests.get(link, headers=headers, verify=False, timeout=8).text, "html.parser")
    except Exception:
        return rows, False, []
    page_lines = [" ".join(l.split())[:140] for l in psoup.get_text(separator="\n").split("\n") if l.strip()][:30]
    for elem in psoup.find_all(["tr", "pre", "p", "div", "h1", "h2", "h3", "h4"]):
        lines = [" ".join(td.get_text(strip=True) for td in elem.find_all(["td", "th"]))] if elem.name == "tr" else elem.get_text(separator="\n").split("\n")
        for row_text in lines:
            row_text = row_text.strip()
            if not row_text: continue
            low = row_text.lower()
            if not (_GALA_ROW.match(row_text) and _GALA_TIME.search(row_text)):   # a heading line, not a swimmer row
                if len(row_text) < 120 and not re.search(r"\b(place|pos|lane)\b", low) and not re.match(r"^\d{2,4}m\b", row_text): recent = (recent + [row_text])[-3:]   # split-time lines ("50m 33.32 ..." and "1250m - 1300m - ... 18:37.17") are not headings
                _me = re.search(r"Event\s+(\d+)", row_text, re.IGNORECASE)
                _ms = re.search(r"(\d{2,4})\s*m?\s+(free\w*|back\w*|breast\w*|fly|butter\w*|ind\w*\.?\s*medl\w*|medl\w*|im)\b", row_text, re.IGNORECASE)
                if _me: gender = ""
                if _me: evt_no, is_results = _me.group(1), False
                if _ms: stroke, is_results = _ms.group(0), False
                _mg = wa_gender(row_text)
                if _mg: gender = {"M": "Male", "F": "Female"}[_mg]
            if not _GALA_TIME.search(row_text):   # a heading row has no time, so a swimmer called Lane or Place is not mistaken for one
                if re.search(r"\b(place|pos|position|rank)\b", low): is_results = True; saw_header = True; continue
                if re.search(r"\blane\b", low): is_results = False; continue
            if not is_results: continue
            m = _GALA_ROW.match(row_text)
            if not m: continue
            rest = m.group(4)
            mt = _GALA_TIME.search(rest)
            if not mt: continue
            club = re.sub(r"\s+", " ", rest[:mt.start()]).strip(" -")
            rows.append({"Event": f"Event {evt_no} {gender} {stroke}".replace("  ", " ").strip(), "Place": int(m.group(1)), "Swimmer": re.sub(r"\s+", " ", m.group(2)).strip(), "Age": m.group(3), "Club": club, "Time": mt.group(1), "Heading": " | ".join(recent)})
    return rows, saw_header, page_lines

def read_gala_results(gala_url):
    """Read the whole results site for the gala (every club). Returns (DataFrame, diagnostics dict)."""
    from concurrent.futures import ThreadPoolExecutor
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    resp = requests.get(gala_url, headers=headers, verify=False, timeout=10)
    soup = BeautifulSoup(resp.text, "html.parser")
    links = [urljoin(gala_url, a["href"]) for a in soup.find_all("a", href=True) if "event" in a["href"].lower() or re.match(r"^\d+\.htm", a["href"])]
    for f in soup.find_all(["frame", "iframe"]):
        if f.get("src"):
            try:
                fsoup = BeautifulSoup(requests.get(urljoin(gala_url, f.get("src")), headers=headers, verify=False, timeout=6).text, "html.parser")
                links.extend([urljoin(gala_url, a["href"]) for a in fsoup.find_all("a", href=True)])
            except Exception: continue
    pages = sorted(set(links))
    with ThreadPoolExecutor(max_workers=8) as ex: got = list(ex.map(lambda l: _read_results_page(l, headers), pages))
    allrows = [r for rows, _, _ in got for r in rows]
    df = pd.DataFrame(allrows, columns=["Event", "Place", "Swimmer", "Age", "Club", "Time", "Heading"])
    df = df.drop_duplicates(subset=["Event", "Swimmer", "Club", "Time"]).reset_index(drop=True)
    sample = next((pl for _, h, pl in got if h), [])
    return df, {"pages": len(pages), "pages_with_results": sum(1 for _, h, _ in got if h), "sample": sample, "start_page_links": len(links)}

def build_gala_awards(res_df, course, season, host=""):
    """Points per swim -> per swimmer and per club. Returns a dict (tables + counts of swims left out)."""
    table = WA_TABLES[(course, season)]
    d = res_df.copy()
    if d.empty:
        _e = pd.DataFrame()
        return {"swim": _e, "swimmers": _e, "clubs": _e, "left_out": {}, "label": table["label"], "medal_swimmers": _e, "medal_clubs": _e}
    d["Key"], d["G"], d["Secs"] = d["Event"].map(wa_event_key), d["Event"].map(wa_gender), d["Time"].map(wa_time_seconds)
    left = {"relays or events without a points table": int(d["Key"].isna().sum()), "event with no men/women in its title": int((d["Key"].notna() & d["G"].isna()).sum()),
            "no readable time": int((d["Key"].notna() & d["G"].notna() & d["Secs"].isna()).sum())}
    def _why(r):
        if pd.isna(r["Key"]): return "Relay, or the event was not recognised"
        if pd.isna(r["G"]): return "Event has no men/women in its title"
        if pd.isna(r["Secs"]) or r["Secs"] <= 0: return "No readable time"
        if r["Key"] not in table[r["G"]]: return "Distance/stroke not in the points table"
        return ""
    d["Why"] = d.apply(_why, axis=1)
    left_swims = d[d["Why"] != ""][["Swimmer", "Club", "Event", "Time", "Why"] + (["Heading"] if "Heading" in d.columns else [])].reset_index(drop=True)
    v = d[d["Key"].notna() & d["G"].notna() & d["Secs"].notna() & (d["Secs"] > 0)].copy()
    _ok = [k in table[g] for k, g in zip(v["Key"], v["G"])]
    left["event distance or stroke not in the points table"] = int(len(v) - sum(_ok))
    v = v.loc[pd.Series(_ok, index=v.index, dtype=bool)]
    v["Points"] = [wa_points(table[g][k], t) for k, g, t in zip(v["Key"], v["G"], v["Secs"])]
    sw = v.groupby(["Swimmer", "Club", "G"]).agg(Swims=("Points", "size"), Points=("Points", "sum")).reset_index().sort_values("Points", ascending=False).reset_index(drop=True)
    cl = v.groupby("Club").agg(Swimmers=("Swimmer", "nunique"), Swims=("Points", "size"), Points=("Points", "sum")).reset_index().sort_values("Points", ascending=False).reset_index(drop=True)
    hk = str(host or "").strip().lower()
    # An exact club name wins ("Warrington W" is the host, the separate "Warrington" club is not); otherwise match loosely as before
    _exact = bool(hk) and any(str(c).strip().lower() == hk for c in cl["Club"])
    _is_host = (lambda c: str(c).strip().lower() == hk) if _exact else (lambda c: bool(hk) and (hk in str(c).lower() or str(c).lower() in hk))
    cl["Host"] = [_is_host(c) for c in cl["Club"]]
    # Medal version: gold 3, silver 2, bronze 1 (individual events only; the place is the place in each age group's results)
    m = d[d["Key"].notna() & d["G"].notna() & d["Place"].between(1, 3)].copy()
    m["Gold"], m["Silver"], m["Bronze"] = (m["Place"] == 1).astype(int), (m["Place"] == 2).astype(int), (m["Place"] == 3).astype(int)
    msw = m.groupby(["Swimmer", "Club", "G"]).agg(Gold=("Gold", "sum"), Silver=("Silver", "sum"), Bronze=("Bronze", "sum")).reset_index()
    msw["Swims"], msw["Points"] = msw["Gold"] + msw["Silver"] + msw["Bronze"], msw["Gold"] * 3 + msw["Silver"] * 2 + msw["Bronze"]
    msw = msw.sort_values(["Points", "Gold", "Silver"], ascending=False).reset_index(drop=True)
    mcl = d.groupby("Club").size().reset_index()[["Club"]].merge(msw.groupby("Club").agg(Swimmers=("Swimmer", "nunique"), Swims=("Swims", "sum"), Gold=("Gold", "sum"), Silver=("Silver", "sum"), Bronze=("Bronze", "sum"), Points=("Points", "sum")).reset_index(), on="Club", how="left").fillna(0)
    for _c in ["Swimmers", "Swims", "Gold", "Silver", "Bronze", "Points"]: mcl[_c] = mcl[_c].astype(int)
    mcl = mcl.sort_values(["Points", "Gold", "Silver"], ascending=False).reset_index(drop=True)
    mcl["Host"] = [_is_host(c) for c in mcl["Club"]]
    return {"swim": v, "swimmers": sw, "clubs": cl, "left_out": left, "label": table["label"], "medal_swimmers": msw, "medal_clubs": mcl, "left_swims": left_swims}

def build_gala_summary_pdf(aw, meet="", course="25m", host="", built=""):
    """A4 PDF of the Gala Summary: page 1 World Aquatics points, page 2 medals (3-2-1). Needs the 'reportlab' package."""
    import unicodedata
    from io import BytesIO
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, PageBreak, KeepTogether

    def T(x):
        t = "" if x is None else str(x)
        try: t.encode("latin-1")
        except UnicodeEncodeError: t = unicodedata.normalize("NFKD", t).encode("latin-1", "ignore").decode("latin-1")
        return t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    NAVY, GOLD, SLATE, LIGHT, LINE = colors.HexColor("#0f172a"), colors.HexColor("#d4a017"), colors.HexColor("#64748b"), colors.HexColor("#f1f5f9"), colors.HexColor("#e2e8f0")
    W = A4[0] - 2 * 18 * mm
    base = ParagraphStyle("b", fontName="Helvetica", fontSize=9, leading=12, textColor=NAVY)
    h2 = ParagraphStyle("h2", parent=base, fontName="Helvetica-Bold", fontSize=12, leading=15, spaceBefore=10, spaceAfter=4, keepWithNext=1)
    small = ParagraphStyle("s", parent=base, fontSize=7.5, leading=10, textColor=SLATE)
    cell = ParagraphStyle("c", parent=base, fontSize=8, leading=10)
    meet = meet or "Gala"
    _ts = 20 if len(meet) <= 28 else (17 if len(meet) <= 45 else 14)

    def band(title, sub):
        _t = ParagraphStyle("t", parent=base, fontName="Helvetica-Bold", fontSize=_ts, leading=_ts * 1.25, textColor=colors.white, spaceAfter=4)
        _s = ParagraphStyle("u", parent=base, fontSize=10, leading=13, textColor=colors.HexColor("#fccf14"))
        b = Table([[[Paragraph(T(title), _t), Paragraph(T(sub), _s)]]], colWidths=[W], hAlign="LEFT")
        b.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), NAVY), ("LEFTPADDING", (0, 0), (-1, -1), 14), ("TOPPADDING", (0, 0), (-1, -1), 14), ("BOTTOMPADDING", (0, 0), (-1, -1), 14)]))
        return b

    def award(kind, rows, label, sub, medals=False):
        if rows is None or rows.empty or rows["Points"].max() == 0: return Paragraph(f'<font size="7" color="#64748b">{T(kind)}</font><br/>Nobody to show', cell)
        top = rows[rows["Points"] == rows["Points"].max()]
        names = ", ".join(str(x) for x in top[label])
        detail = sub(top.iloc[0]) if len(top) == 1 else f"tied on {int(top.iloc[0]['Points']):,} pts: " + "; ".join(f"{r['Club'] if 'Club' in top.columns and label != 'Club' else ''}".strip() for _, r in top.iterrows()).strip("; ")
        tag = " (tied)" if len(top) > 1 else ""
        return Paragraph(f'<font size="7" color="#64748b">{T(kind.upper() + tag)}</font><br/><font size="12"><b>{T(names)}</b></font><br/><font size="8" color="#475569">{T(detail)}</font>', ParagraphStyle("a", parent=base, leading=13))

    def awards_row(sw, cl, medals):
        pts = lambda r: f"{int(r['Points']):,} pts"
        club_of = lambda r: f"{r['Club']} - {pts(r)}"
        if medals: club_of = lambda r: f"{r['Club']} - {pts(r)} ({int(r['Gold'])}-{int(r['Silver'])}-{int(r['Bronze'])})"
        vis = cl[~cl["Host"]]
        boy, girl = award("Top boy", sw[sw["G"] == "M"], "Swimmer", club_of), award("Top girl", sw[sw["G"] == "F"], "Swimmer", club_of)
        vc = award("Top visiting club", vis, "Club", lambda r: f"{int(r['Points']):,} pts - {int(r['Swimmers'])} swimmer{'s' if r['Swimmers'] != 1 else ''}" + (f" ({int(r['Gold'])}-{int(r['Silver'])}-{int(r['Bronze'])})" if medals else ""))
        t = Table([[boy, girl], [vc, ""]], colWidths=[W / 2, W / 2], hAlign="LEFT")
        t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), LIGHT), ("BOX", (0, 0), (-1, -1), 0.5, LINE), ("INNERGRID", (0, 0), (-1, -1), 0.5, colors.white), ("LINEBEFORE", (0, 0), (0, -1), 3, GOLD),
                               ("SPAN", (0, 1), (1, 1)), ("TOPPADDING", (0, 0), (-1, -1), 7), ("BOTTOMPADDING", (0, 0), (-1, -1), 7), ("LEFTPADDING", (0, 0), (-1, -1), 10), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
        return t

    def grid(header, data, widths, right_cols=()):
        rows = [[Paragraph(f"<b>{T(h)}</b>", cell) for h in header]] + [[Paragraph(T(v), cell) for v in r] for r in data]
        t = Table(rows, colWidths=widths, repeatRows=1, hAlign="LEFT")
        st_ = [("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e2e8f0")), ("LINEBELOW", (0, 0), (-1, -1), 0.25, LINE), ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3), ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4)]
        for i in range(1, len(rows)):
            if i % 2 == 0: st_.append(("BACKGROUND", (0, i), (-1, i), colors.HexColor("#f8fafc")))
        t.setStyle(TableStyle(st_))
        return t

    def section(title, sw, cl, medals, foot):
        out = [band(f"{meet}", title), Spacer(1, 10), awards_row(sw, cl, medals), Paragraph("All clubs", h2)]
        if medals: hdr, widths = ["Club", "", "Swimmers", "Medals", "Gold", "Silver", "Bronze", "Points"], [W * .30, W * .10, W * .12, W * .10, W * .09, W * .09, W * .09, W * .11]
        else: hdr, widths = ["Club", "", "Swimmers", "Swims", "Points"], [W * .40, W * .12, W * .16, W * .14, W * .18]
        rows = []
        for _, r in cl.iterrows():
            tag = "Host" if r["Host"] else ""
            rows.append([r["Club"], tag, int(r["Swimmers"]), int(r["Swims"])] + ([int(r["Gold"]), int(r["Silver"]), int(r["Bronze"])] if medals else []) + [f"{int(r['Points']):,}"])
        out.append(grid(hdr, rows, widths))
        half = (W - 8) / 2
        def top10(g, title2):
            t = sw[sw["G"] == g].head(10)
            if medals: data = [[i + 1, r["Swimmer"], r["Club"], f"{int(r['Gold'])}-{int(r['Silver'])}-{int(r['Bronze'])}", int(r["Points"])] for i, (_, r) in enumerate(t.iterrows())]; hd, ws = ["#", "Swimmer", "Club", "G-S-B", "Pts"], [half * .10, half * .35, half * .26, half * .17, half * .12]
            else: data = [[i + 1, r["Swimmer"], r["Club"], f"{int(r['Points']):,}"] for i, (_, r) in enumerate(t.iterrows())]; hd, ws = ["#", "Swimmer", "Club", "Pts"], [half * .10, half * .38, half * .30, half * .22]
            return [Paragraph(title2, h2), grid(hd, data, ws)]
        two = Table([[top10("M", "Top 10 boys"), top10("F", "Top 10 girls")]], colWidths=[half + 4, half + 4], hAlign="LEFT")
        two.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 4)]))
        out += [KeepTogether([two]), Spacer(1, 8), Paragraph(T(foot), small)]
        return out

    left = int(sum(aw.get("left_out", {}).values())) if aw.get("left_out") else 0
    note = f"Pool: {course}. Whole points, rounded down. Ties are shown together." + (f" Host club ({host}) is left out of the visiting club award." if str(host or "").strip() else "")
    story = section("World Aquatics points" + (f" - built {built}" if built else ""), aw["swimmers"], aw["clubs"], False,
                    "Points: " + aw["label"] + ". Every swim counts. Relays, disqualifications and swims with no time are not scored" + (f" ({left} swims left out)." if left else ".") + " " + note)
    story.append(PageBreak())
    story += section("Medals: gold 3, silver 2, bronze 1" + (f" - built {built}" if built else ""), aw["medal_swimmers"], aw["medal_clubs"], True,
                     "Medals are the places in each age group's results (1st, 2nd, 3rd). Individual events only: relays are left out. " + note)
    buf = BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm, bottomMargin=16 * mm, title=f"{meet} Gala Summary").build(story)
    return buf.getvalue()

def _hv_open_note(rid):
    st.session_state["_hv_note_rid"] = rid
    st.session_state.pop(f"hv_notes_txt_{rid}", None)   # start from what is saved, not a stale box

@st.dialog("📝 Coach notes")
def hv_notes_dialog(rid):
    """Quick-note buttons and a free note for one swim, from the Heat view. Saves straight away, same field as the swimmer card."""
    g = st.session_state["gala_df"]
    mask = g["id"].astype(str) == str(rid)
    if not mask.any():
        st.caption("That swim is no longer in the room.")
        return
    row = g[mask].iloc[0]
    txt_key = f"hv_notes_txt_{rid}"
    cur0 = str(row.get("Coach Notes", "") or "").strip()
    if cur0.lower() in ("nan", "none"): cur0 = ""
    st.markdown(f"**{row.get('Swimmer', '')}** · {extract_standard_event(row.get('Event')) or row.get('Event')}")
    def _save(new):
        st.session_state["gala_df"].loc[mask, "Coach Notes"] = new
        safe_update_db(rid, "coach_notes", new)
        st.session_state[txt_key] = new
    def _toggle(tag):
        cur = str(st.session_state.get(txt_key, cur0) or "").strip()
        parts = [x.strip() for x in cur.split(";") if x.strip()]
        parts = [x for x in parts if x.lower() != tag.lower()] if any(x.lower() == tag.lower() for x in parts) else parts + [tag]
        _save("; ".join(parts))
    def _typed(): _save(str(st.session_state.get(txt_key, "") or "").strip())
    have = [x.strip().lower() for x in str(st.session_state.get(txt_key, cur0) or "").split(";") if x.strip()]
    with keyed_container("notes_grid"):
        _qc = st.columns(2)
        for _i, _tag in enumerate(QUICK_NOTES):
            with _qc[_i % 2]:
                st.button(f"✓ {_tag}" if _tag.lower() in have else _tag, key=f"hvqn_{_i}_{rid}", use_container_width=True, type="primary" if _tag.lower() in have else "secondary", on_click=_toggle, args=(_tag,))
    with keyed_container("notes_box"):
        st.text_input("Notes", value=cur0, label_visibility="collapsed", placeholder="Type notes here...", key=txt_key, on_change=_typed)

def render_heat_view(all_races, current_race):
    """Logger alternative to the one-swimmer card: every swimmer of the current heat on one screen, a time box each, one Save button.
    Only this club's swimmers are in the data, so a heat shows 1 to 4 rows. Rows take the same colours as the logger card once saved."""
    sess, evt = current_race["Session"], current_race["Event"]
    heat = str(current_race["Heat"]).strip()
    ev_rows = all_races[(all_races["Session"] == sess) & (all_races["Event"] == evt)]
    heat_first = {}
    for _hk, _hv in zip(ev_rows["_stable_key"], ev_rows["Heat"]): heat_first.setdefault(str(_hv).strip(), _hk)
    def _go(key): st.session_state["active_race_key"] = key
    # Event picker: ‹ previous event, a drop-down of every event, next event ›
    _evs, _seen = [], set()
    for _s0, _e0, _k0 in zip(all_races["Session"], all_races["Event"], all_races["_stable_key"]):
        if (_s0, _e0) in _seen: continue
        _seen.add((_s0, _e0))
        _m0 = re.search(r"Event\s+(\d+)", str(_e0), re.IGNORECASE)
        _evs.append((f"Sess {_s0} · " + (f"Event {_m0.group(1)} · " if _m0 else "") + (extract_standard_event(_e0) or str(_e0)), _k0, (_s0, _e0)))
    _ci = next((i for i, v in enumerate(_evs) if v[2] == (sess, evt)), 0)
    _lbls = [v[0] for v in _evs]
    def _pick_event(_k):
        _v = st.session_state.get(_k)
        if _v in _lbls: st.session_state["active_race_key"] = _evs[_lbls.index(_v)][1]
    with keyed_container("hv_events"):
        _ec1, _ec2, _ec3 = st.columns([1, 5, 1])
        _ec1.button("‹", key="hv_ev_prev", use_container_width=True, disabled=(_ci == 0), on_click=_go, args=(_evs[max(_ci - 1, 0)][1],))
        _pk = "hv_evpick_" + re.sub(r"[^A-Za-z0-9]", "_", _lbls[_ci])   # new key per event so the box always shows the event on screen
        _ec2.selectbox("Event", _lbls, index=_ci, key=_pk, label_visibility="collapsed", on_change=_pick_event, args=(_pk,))
        _ec3.button("›", key="hv_ev_next", use_container_width=True, disabled=(_ci >= len(_evs) - 1), on_click=_go, args=(_evs[min(_ci + 1, len(_evs) - 1)][1],))
    if len(heat_first) > 1:
        _hl = list(heat_first.items())
        with keyed_container("hv_heats"):
            for _r0 in range(0, len(_hl), 6):
                _chunk = _hl[_r0:_r0 + 6]
                for _hc, (_hn, _hkey) in zip(st.columns(6 if len(_hl) > 6 else len(_chunk)), _chunk):
                    with _hc:
                        st.button(f"H{_hn}", key=f"hv_nav_{_hn}", use_container_width=True, type="primary" if _hn == heat else "secondary", on_click=_go, args=(_hkey,))
    mates = ev_rows[ev_rows["Heat"].astype(str).str.strip() == heat].sort_values("_sort_lane")
    _em = re.search(r"Event\s+(\d+)", str(evt), re.IGNORECASE)
    _short = extract_standard_event(evt) or str(evt)
    st.markdown(f"<div style='margin:6px 0 8px;'><div style='font-weight:800;font-size:1.05rem;color:var(--text-strong);'>Event {_em.group(1) if _em else ''} · {html_escape(_short)}</div>"
                f"<div style='font-size:0.8rem;color:var(--muted);'>Session {sess} · Heat {html_escape(heat)} · {len(mates)} of ours</div></div>", unsafe_allow_html=True)
    tdf = st.session_state["target_df"]
    has_t = not tdf.empty
    meta = []
    with keyed_container("hv_rows"):
        for _, r in mates.iterrows():
            rid = r.get("id")
            saved = str(r.get("Achieved Time", "") or "").strip()
            if saved.upper() in ("NAN", "NONE"): saved = ""
            key = "hv_t_" + str(rid) + "_" + re.sub(r"[^A-Za-z0-9]", "_", saved)
            au = saved.upper()
            is_dq = "DQ" in au
            is_dns = any(x in au for x in ["DNS", "WD", "DNC", "WITHDRAWN"])
            badge = ""
            if is_dq: card_bg, status_col, badge = "var(--card-dq)", "var(--danger)", "DQ"
            elif is_dns: card_bg, status_col, badge = "var(--card-dns)", "var(--muted)", "DNS / WD"
            elif saved:
                card_bg, status_col, badge = "var(--card-raced)", "var(--success)", "RACED"
                _a, _e = time_to_seconds(saved), time_to_seconds(r.get("Entry Time"))
                _c, _g = target_seconds(r, tdf)
                if _a is not None:
                    if _g and reg_basis(_a, r) <= _g: badge += " · Regional!"
                    elif _c and _a <= _c: badge += " · County!"
                    elif _e and _a < _e: badge += " · PB!"
                    if _e and _a >= _e: card_bg, status_col = "var(--card-amber)", "var(--amber)"
            else: card_bg, status_col = "var(--card-upcoming)", "var(--info)"
            ent = str(r.get("Entry Time", "") or "").strip() or "NT"
            cty, reg = target_seconds(r, tdf)
            tgt = " · ".join(x for x in [f"Entry {ent}", f"County {seconds_to_time(cty)}" if cty else "", f"Region {seconds_to_time(reg)}" if reg else ""] if x)
            ana = get_target_analysis(r, tdf, has_t, multiline=False) if (saved and not is_dq and not is_dns) else ""
            off = time_check(saved, r.get("Entry Time")) if (saved and not is_dq and not is_dns) else None
            _by = str(r.get("Birth Year", "") or "").strip()
            _cage = f" · C{target_age(r)}" if _by not in ("", "nan", "None") and str(target_age(r)) != str(r.get("Age", "")).strip() else ""
            warn = f"<div style='font-size:0.75rem;color:var(--danger);font-weight:700;'>⚠️ {off[0]}% {off[1]} than entry. Check it.</div>" if off else ""
            badge_html = f"<span style='font-size:0.68rem;font-weight:800;border:2px solid {status_col};border-radius:999px;padding:1px 8px;color:var(--text-strong);background:var(--chip-bg);white-space:nowrap;'>{html_escape(badge)}</span>" if badge else ""
            c1, c2 = st.columns([3, 1.4])
            c1.markdown(f"<div style='background:{card_bg};border:1px solid var(--border);border-left:6px solid {status_col};border-radius:12px;padding:8px 10px;margin-bottom:4px;'>"
                        f"<div style='display:flex;align-items:center;gap:8px;flex-wrap:wrap;'><span style='font-weight:900;background:var(--chip-bg);border-radius:8px;padding:1px 8px;color:var(--text-strong);'>L{html_escape(str(r.get('Lane', '')))}</span>"
                        f"<b style='color:var(--text-strong);'>{html_escape(str(r.get('Swimmer', '')))}</b><span style='color:var(--muted);font-size:0.8rem;'>({html_escape(str(r.get('Age', '')))}{_cage})</span>{badge_html}</div>"
                        f"<div style='font-size:0.75rem;color:var(--muted);margin-top:2px;'>{html_escape(tgt)}</div>"
                        + (f"<div style='font-size:0.78rem;color:var(--text-strong);margin-top:2px;'>{ana}</div>" if ana else "") + warn + "</div>", unsafe_allow_html=True)
            with c2:
                st.text_input("Logged Time", value=saved, placeholder="Time", label_visibility="collapsed", key=key)
            _nt = str(r.get("Coach Notes", "") or "").strip()
            _np = [x for x in ([] if _nt.lower() in ("nan", "none") else _nt.split(";")) if x.strip()]
            st.button("📝 Notes" + (f" ({len(_np)})" if _np else ""), key=f"hv_note_{rid}", use_container_width=True, type="primary" if _np else "secondary", on_click=_hv_open_note, args=(rid,))
            meta.append((rid, key, saved))
    def _save_heat(meta_rows, next_key=None):
        n = 0
        for rid, key, saved in meta_rows:
            typed = str(st.session_state.get(key, "") or "").strip()
            if typed == saved: continue
            up = typed.upper()
            val = up if up in ("DQ", "DNS", "WD", "DNC") else format_time_input(typed)
            safe_update_db(rid, "achieved_time", val)
            mask = st.session_state["gala_df"]["id"].astype(str) == str(rid)
            st.session_state["gala_df"].loc[mask, "Achieved Time"] = val
            n += 1
        if next_key: st.session_state["active_race_key"] = next_key
        if n: st.toast(f"Saved {n} time{'s' if n != 1 else ''}")
    if meta:
        dirty = sum(1 for rid, key, saved in meta if str(st.session_state.get(key, "") or "").strip() != saved)
        last = int(mates.index.max())
        next_key = all_races["_stable_key"].iloc[last + 1] if last + 1 < len(all_races) else None
        b1, b2 = st.columns(2)
        b1.button(f"Save heat {heat}" + (f" ({dirty})" if dirty else ""), key="hv_save", type="primary", use_container_width=True, on_click=_save_heat, args=(meta,))
        if next_key: b2.button("Save & next heat ›", key="hv_save_next", use_container_width=True, on_click=_save_heat, args=(meta, next_key))
        st.caption("Type each time (digits only is fine, e.g. 12391), then Save. Moving to another heat without saving drops what you typed.")
        _n_unsaved = len(st.session_state.get("pending_writes", {}))
        if _n_unsaved: st.button(f"⚠️ {_n_unsaved} not saved to the cloud - tap to retry", key="retry_pending_hv", use_container_width=True, on_click=retry_pending_writes)
    _hv_nrid = st.session_state.pop("_hv_note_rid", None)
    if _hv_nrid is not None: hv_notes_dialog(_hv_nrid)

# --- ⏱ LIVE RACE LOGGER (ULTRA-COMPACT MOBILE UI) ---
if _hub_nogala:
    st.info("👈 Open the left menu and create the main gala room: pick the entries list or heat sheet and tap Create room. The other screens appear once it exists.")
    st.stop()
if (TM_MODE or COACH_MODE) and not st.session_state.get("room_pin"):
    st.info("👋 Enter your room PIN in the sidebar (or open the link you were given) to start.")
    if COACH_MODE: st.stop()   # coaches only join a room: setting up a club is for the team manager app
    with st.expander("🏊 First time? Set up your club", expanded=True):
        st.caption("Any club can use this. Pick the gala, then your club, and your own room is made from the published heats and lanes.")
        _qg = str(st.query_params.get("guide", "") or "").strip()
        _gala_list = guide_list()
        if _gala_list:
            _names = [(n or "Gala") for _k, n, _c, _h in _gala_list]
            _glab = {(f"{n} · PIN {k}" if _names.count(n or "Gala") > 1 else (n or "Gala")) + f" · {c} swims": k for k, n, c, h in _gala_list}
            _gidx = next((i for i, k in enumerate(_glab.values()) if k == _qg), None)   # a link from the gala PIN opens with that gala already chosen
            _gsel = st.selectbox("Gala", list(_glab), index=_gidx, placeholder="Choose the gala", key="tm_gala_pick")
            _gp = _glab.get(_gsel, "") if _gsel else ""
        else:
            _gp = st.text_input("Gala PIN", value=_qg, key="tm_guide_pin").strip()
        _gc = {}
        if _gp:
            try: _gc = guide_clubs(_gp)
            except Exception: _gc = {}
            if not _gc: st.warning("No race guide found for that PIN. Check the PIN with whoever gave it to you.")
        _gl = {f"{c} ({n} swimmer{'s' if n != 1 else ''})": c for c, n in _gc.items()}
        _gpick = st.selectbox("Your club", list(_gl), index=None, placeholder="Choose your club", key="tm_guide_club") if _gl else None
        _have = ""
        if _gpick and _gp:
            _gnm = next((n for k, n, c, h in _gala_list if k == _gp), "") if _gala_list else ""
            _have = existing_club_room(_gnm, _gl[_gpick])
            if _have: st.warning(f"A room already exists for {_gl[_gpick]} at {_gnm}. Ask whoever set it up for the room PIN (it is in their ⚙️ menu) and enter it in the sidebar, rather than making a second one.")
        if st.button("Create my club's room", disabled=(_gpick is None or bool(_have)), key="tm_make_room", type="primary"):
            with st.spinner("Setting up your room..."):
                _np, _ne = room_from_guide(_gp, _gl[_gpick])
            if _np:
                _nd = fetch_room(_np)
                if not _nd.empty:
                    st.session_state["gala_df"] = _nd
                    st.session_state["room_pin"] = _np
                    st.session_state["target_df"] = fetch_room_targets(_np)
                    st.session_state["room_club"] = load_room_club(_np)
                    st.session_state["meet_name"] = load_room_meet(_np) or "Swim Gala Live"
                    st.session_state["_add_msg"] = f"Room {_np} created for {_gl[_gpick]}. Keep this PIN: it is how you (and anyone else from your club) rejoin."
                    st.rerun()
                else: st.error("The room was made but could not be read back. Try joining it with its PIN.")
            else: st.error(f"Could not set up the room: {_ne}")
if page_selection == VIEW_LOGGER:
    
    if not df_final.empty:
        # Sidebar switches (only matter on this screen)
        _swimmer_mode = st.session_state.get("logger_mode", "👥 Heat") == "🏊 Swimmer"   # these two only apply to the one-swimmer card
        with jump_slot:
            if _swimmer_mode:
                st.toggle("🙈 Hide logged races", key="hide_logged", help="Skip races that already have a time")
                st.toggle("⏭ Auto-advance after saving a time", key="auto_advance", help="Moves on to the next swimmer once a time is saved")
        # Determine live races
        live_races = df_final.copy()
        live_races["_event_num"] = live_races["Event"].apply(get_event_num)
        live_races = live_races.sort_values(by=["Session", "_event_num", "_sort_heat", "_sort_lane"]).reset_index(drop=True)
        
        # --- INDEX LOCKING PREPARATION ---
        # Create a stable unique key so the carousel never drifts to the wrong swimmer
        if "id" in live_races.columns:
            live_races["_stable_key"] = live_races["id"].astype(str)
        else:
            live_races["_stable_key"] = live_races["Session"].astype(str) + "_" + live_races["Event"].astype(str) + "_" + live_races["Swimmer"].astype(str)

        all_races = live_races   # full list: used for the counters and the heat strip

        # "Hide logged races": keep races with no time yet, plus the one on screen (so it doesn't vanish the moment you save it)
        if st.session_state.get("hide_logged") and _swimmer_mode:
            _blank = live_races["Achieved Time"].fillna("").astype(str).str.strip().str.upper().isin(["", "NAN", "NONE"])
            _on_screen = live_races["_stable_key"] == st.session_state.get("active_race_key")
            live_races = live_races[_blank | _on_screen].reset_index(drop=True)        
        if live_races.empty:
            if st.session_state.get("search_query", ""):
                st.warning(f"No races found matching '{st.session_state['search_query']}'.")
            else:
                st.success("All active races have been logged or withdrawn!")
        else:
            if "race_idx" not in st.session_state: st.session_state.race_idx = 0

            # First visit in this session: open on the first race that has no time yet
            if st.session_state.get("active_race_key") is None:
                _blank_now = live_races["Achieved Time"].fillna("").astype(str).str.strip().str.upper().isin(["", "NAN", "NONE"])
                _pos_q = str(st.query_params.get("pos", "") or "")
                if _pos_q and _pos_q in set(live_races["_stable_key"]):
                    st.session_state.active_race_key = _pos_q   # this phone's page address remembers where it was (survives a reload or the phone sleeping)
                elif _blank_now.any():
                    st.session_state.active_race_key = live_races.loc[_blank_now, "_stable_key"].iloc[0]            
            # Search for the previously locked key. If it exists in the re-sorted dataframe, snap back to its correct row
            if "active_race_key" in st.session_state and st.session_state.active_race_key is not None:
                matches = live_races.index[live_races["_stable_key"] == st.session_state.active_race_key].tolist()
                if matches:
                    st.session_state.race_idx = matches[0]

            if st.session_state.race_idx >= len(live_races): st.session_state.race_idx = len(live_races) - 1
            if st.session_state.race_idx < 0: st.session_state.race_idx = 0

            current_race = live_races.iloc[st.session_state.race_idx]
            st.session_state["_race_keys"] = live_races["_stable_key"].tolist()  # lets Prev / Next move before the page is drawn (one pass, no flash)
            
            # Lock this current key into memory for the next screen redraw
            st.session_state.active_race_key = current_race["_stable_key"]
            if str(st.query_params.get("pos", "")) != str(current_race["_stable_key"]): st.query_params["pos"] = str(current_race["_stable_key"])
            
            original_id = current_race.get("id", None)
            time_key = f"time_{original_id}_{st.session_state.race_idx}"
            notes_key = f"notes_{original_id}_{st.session_state.race_idx}"

            # --- JUMP TO EVENT (sidebar, so it costs no screen space on the logger) ---
            _jump_map = {}
            for _, _jr in live_races.iterrows():
                _jm = re.search(r'Event\s+(\d+)', str(_jr.get("Event", "")), re.IGNORECASE)
                _jlabel = f"Sess {_jr.get('Session', '')} · " + (f"Event {_jm.group(1)} - " if _jm else "") + (extract_standard_event(_jr.get("Event", "")) or str(_jr.get("Event", "")))
                if _jlabel not in _jump_map:
                    _jump_map[_jlabel] = _jr["_stable_key"]

            def _jump_to_event(mapping):
                picked = st.session_state.get("jump_evt")
                if picked in mapping:
                    st.session_state["active_race_key"] = mapping[picked]
                st.session_state["jump_evt"] = None

            with jump_slot:
                if _swimmer_mode:   # the Heat view has its own event drop-down with arrows
                    st.selectbox("⏭ Jump to event", list(_jump_map.keys()), index=None, placeholder="Choose an event...", key="jump_evt", on_change=_jump_to_event, args=(_jump_map,))

            # --- NEXT UNLOGGED RACE (sidebar) ---
            # The next swim with no time AFTER the one on screen (looping back to the start): press it again and again to walk through the gaps,
            # including swimmers who did not turn up, so a DNS can be put in. In Heat view it goes to the next heat that has a blank (this heat is on screen already).
            _blank_all = all_races["Achieved Time"].fillna("").astype(str).str.strip().str.upper().isin(["", "NAN", "NONE"])
            def _go_first_unlogged(key):
                st.session_state["active_race_key"] = key
            _n_all = len(all_races)
            _keys_all = all_races["_stable_key"].tolist()
            _ck = current_race["_stable_key"]
            _ci = _keys_all.index(_ck) if _ck in _keys_all else 0
            _grp = all_races[["Session", "Event", "Heat"]].astype(str).agg("|".join, axis=1).tolist()
            _start = _ci + 1
            if not _swimmer_mode:
                while _start < _n_all and _grp[_start] == _grp[_ci]: _start += 1
            _next_key = None
            for _off in range(_n_all):
                _k = (_start + _off) % _n_all
                if _blank_all.iloc[_k] and (_swimmer_mode and _k != _ci or (not _swimmer_mode and _grp[_k] != _grp[_ci])):
                    _next_key = _keys_all[_k]; break
            if _next_key is not None:
                with jump_slot:
                    st.button(f"Next unlogged swimmer ({int(_blank_all.sum())} left) ›", key="go_first_unlogged", use_container_width=True, on_click=_go_first_unlogged, args=(_next_key,))

            # --- 1. TOP CAROUSEL NAVIGATION ---
            n_logged = count_logged(all_races["Achieved Time"])
            n_total = len(all_races)
            pct_logged = int(n_logged / n_total * 100) if n_total else 0
            filter_tag = " · filtered" if st.session_state.get("search_query", "") else ""
            n_unsaved = len(st.session_state.get("pending_writes", {}))
            unsaved_tag = f" · ⚠️ {n_unsaved} unsaved" if n_unsaved else ""
            if st.session_state.get("hide_logged") and _swimmer_mode:
                count_text = f"<b>{n_total - n_logged}</b> to go · {n_logged} of {n_total} logged"
            else:
                count_text = f"Race <b>{st.session_state.race_idx + 1}</b> of {n_total} · {n_logged} logged"
            search_info_slot.markdown(f"""<div class="race-count">{count_text}{filter_tag}{unsaved_tag}</div><div class="prog"><div class="prog-fill" style="width: {pct_logged}%;"></div></div>""", unsafe_allow_html=True)

            _nxt_i = st.session_state.race_idx + 1
            next_label = f"Next: {short_name(live_races.iloc[_nxt_i].get('Swimmer', ''))} ›" if _nxt_i < len(live_races) else "Last race"
            def _step_race(delta):
                keys = st.session_state.get("_race_keys") or []
                cur = st.session_state.get("active_race_key")
                if cur in keys:
                    i = keys.index(cur) + delta
                    if 0 <= i < len(keys): st.session_state["active_race_key"] = keys[i]
            # Swimmer card (one at a time) or Heat view (everyone in the heat on one screen)
            if "logger_mode" not in st.session_state: st.session_state["logger_mode"] = "👥 Heat"   # Heat view is the default
            st.radio("Logger view", ["👥 Heat", "🏊 Swimmer"], horizontal=True, key="logger_mode", label_visibility="collapsed")
            if st.session_state.get("logger_mode") == "👥 Heat":
                render_heat_view(all_races, current_race)
                st.stop()
            with keyed_container("nav_row"):
                nav1, nav2 = st.columns(2)
                with nav1:
                    st.button("First race" if st.session_state.race_idx == 0 else "‹ Prev swimmer", key="nav_prev", use_container_width=True, disabled=(st.session_state.race_idx == 0), on_click=_step_race, args=(-1,))
                with nav2:
                    st.button(next_label, key="nav_next", type="primary", use_container_width=True, disabled=(st.session_state.race_idx == len(live_races) - 1), on_click=_step_race, args=(1,))
                # Heat buttons for this event: one tap jumps to the first swimmer of that heat (events are chosen with "Jump to event" in the sidebar)
                _cur_row = live_races.iloc[st.session_state.race_idx]
                _ev_rows = live_races[(live_races["_event_num"] == _cur_row["_event_num"]) & (live_races["Session"] == _cur_row["Session"])]
                _heat_first = {}
                for _hk, _hv in zip(_ev_rows["_stable_key"], _ev_rows["Heat"]):
                    _heat_first.setdefault(str(_hv).strip(), _hk)
                def _go_heat(key): st.session_state["active_race_key"] = key
                if len(_heat_first) > 1:
                    _hl = list(_heat_first.items())
                    _cur_heat = str(_cur_row["Heat"]).strip()
                    for _r0 in range(0, len(_hl), 6):
                        _chunk = _hl[_r0:_r0 + 6]
                        for _hc, (_hn, _hkey) in zip(st.columns(6 if len(_hl) > 6 else len(_chunk)), _chunk):
                            with _hc:
                                st.button(f"H{_hn}", key=f"heat_nav_{_hn}", use_container_width=True, type="primary" if _hn == _cur_heat else "secondary", on_click=_go_heat, args=(_hkey,))
            
            # --- 2. LOCAL STATUS DETERMINATION ---
            ach_val = str(current_race.get('Achieved Time', '')).strip().upper()
            is_dq = 'DQ' in ach_val
            is_dns = any(x in ach_val for x in ["DNS", "WD", "DNC", "WITHDRAWN"])
            if is_dq:
                card_bg, badge, status_col = "var(--card-dq)", "DQ", "var(--danger)"
            elif is_dns:
                card_bg, badge, status_col = "var(--card-dns)", "DNS / WD", "var(--muted)"
            elif ach_val and ach_val not in ["NAN", "NONE"]:
                card_bg, badge, status_col = "var(--card-raced)", "RACED", "var(--success)"
            else:
                card_bg, badge, status_col = "var(--card-upcoming)", "UPCOMING", "var(--info)"

            # Flag on the badge once a good time is logged: Regional! > County! > PB! (faster than entry time).
            # Colour key: grey = DNS / withdrawn, red = DQ, green = PB (or a County / Regional time), amber = swam on the entry time or slower.
            if not is_dq and not is_dns and ach_val and ach_val not in ["NAN", "NONE"]:
                _ach_s, _ent_s = time_to_seconds(current_race.get("Achieved Time")), time_to_seconds(current_race.get("Entry Time"))
                _cty_s, _reg_s = target_seconds(current_race, st.session_state["target_df"])
                if _ach_s is not None:
                    if _reg_s and reg_basis(_ach_s, current_race) <= _reg_s: badge += " · Regional!"
                    elif _cty_s and _ach_s <= _cty_s: badge += " · County!"
                    elif _ent_s and _ach_s < _ent_s: badge += " · PB!"
                    # Colour follows the PB only: on the entry time or slower is amber, even if a County/Regional time was hit
                    if _ent_s and _ach_s >= _ent_s: card_bg, status_col = "var(--card-amber)", "var(--amber)"
            
            target_str = get_target_analysis(current_race, st.session_state["target_df"], not st.session_state["target_df"].empty, multiline=True)
            target_html = f"<div><div class='lg-tgt'>{target_str}</div></div>" if target_str else ""
            
            # Extract clean event number and stroke
            raw_event = str(current_race.get('Event', ''))
            e_match = re.search(r'Event\s+(\d+)', raw_event, re.IGNORECASE)
            event_num_str = f"Event {e_match.group(1)}" if e_match else "Event"
            short_stroke = extract_standard_event(raw_event) or raw_event
            
            # --- 3. COMPACT RACE CARD (status colour bar on the left + bold status badge) ---
            st.markdown(f"""
            <div style="background-color: {card_bg}; border-radius: 16px; overflow: hidden; box-shadow: 0 4px 14px var(--shadow); margin-bottom: 10px;">
            <div style="border-left: 8px solid {status_col}; padding: 14px 16px 16px; text-align: center;">
                <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px; gap: 8px;">
                    <div style="color: var(--muted); font-size: 0.75rem; font-weight: 800; letter-spacing: 1px; text-transform: uppercase; text-align: left;">Session {current_race.get('Session', '')} · {event_num_str}</div>
                    <div style="font-size: 0.8rem; font-weight: 800; letter-spacing: 0.5px; color: var(--text-strong); background: var(--chip-bg); border: 2px solid {status_col}; padding: 3px 12px; border-radius: 999px; white-space: nowrap;">{badge}</div>
                </div>
                <div style="color: var(--accent-text); font-size: 1.05rem; font-weight: 800; margin-bottom: 2px;">{short_stroke}</div>
                <div style="color: var(--text-strong); margin: 0 0 10px 0; font-weight: 900; font-size: 1.9rem; line-height: 1.1; width: 100%; text-align: center;">{html_escape(str(current_race.get('Swimmer', '')))}</div>
                <div class="lg-chips">
                    <div class="lg-chip"><small>Heat</small><b>{html_escape(str(current_race.get('Heat', '')))}</b></div>
                    <div class="lg-chip"><small>Lane</small><b>{html_escape(str(current_race.get('Lane', '')))}</b></div>
                    <div class="lg-chip"><small>Entry</small><b>{html_escape(str(current_race.get('Entry Time', 'NT')))}</b></div>
                </div>
                {target_html}
            </div>
            </div>
            """, unsafe_allow_html=True)

            # --- 3b. HEAT STRIP: the other lanes in this heat (only shown when there is more than one) ---
            heat_mates = all_races[(all_races["Session"] == current_race["Session"]) & (all_races["Event"] == current_race["Event"]) & (all_races["Heat"].astype(str) == str(current_race["Heat"]))].sort_values("_sort_lane")
            if len(heat_mates) > 1:
                chips = []
                for _, hm in heat_mates.iterrows():
                    hm_ach = str(hm.get("Achieved Time", "")).strip().upper()
                    if hm_ach in ["", "NAN", "NONE"]: css, mark = "", ""
                    elif 'DQ' in hm_ach: css, mark = " dq", " ✕"
                    elif any(x in hm_ach for x in ["DNS", "WD", "DNC", "WITHDRAWN"]): css, mark = " dns", " –"
                    else: css, mark = " done", " ✓"
                    if hm["_stable_key"] == current_race["_stable_key"]: css += " cur"
                    first_name = html_escape(str(hm.get("Swimmer", "")).strip().split(" ")[0])
                    chips.append(f'<span class="hchip{css}">L{hm.get("Lane", "")} {first_name}{mark}</span>')
                st.markdown('<div class="heat-strip">' + "".join(chips) + '</div>', unsafe_allow_html=True)
            
            # --- 4. AUTO-SAVE DATABASE HELPERS ---
            def update_race_time(orig_id, new_time, new_notes=None):
                formatted_time = format_time_input(new_time) if new_time.upper() not in ["DQ", "DNS", "WD", "DNC"] else new_time.upper()
                if orig_id is not None:
                    safe_update_db(orig_id, "achieved_time", formatted_time)
                    mask = st.session_state["gala_df"]["id"].astype(str) == str(orig_id)
                    st.session_state["gala_df"].loc[mask, "Achieved Time"] = formatted_time
                    if new_notes is not None:
                        safe_update_db(orig_id, "coach_notes", new_notes)
                        st.session_state["gala_df"].loc[mask, "Coach Notes"] = new_notes
                        st.session_state[notes_key] = new_notes
                        
                    st.session_state[time_key] = formatted_time

            def on_time_change():
                update_race_time(original_id, st.session_state[time_key])
                # Optional auto-advance (sidebar switch). Skipped when the time looks wrong, so the warning stays on screen.
                typed = str(st.session_state.get(time_key, "")).strip()
                if st.session_state.get("auto_advance") and typed and not time_check(typed, current_race.get("Entry Time")) and st.session_state.race_idx < len(live_races) - 1:
                    st.session_state.race_idx += 1
                    st.session_state.active_race_key = live_races.iloc[st.session_state.race_idx]["_stable_key"]
                
            def on_note_change():
                update_race_time(original_id, current_race.get('Achieved Time', ''), st.session_state[notes_key])

            # --- 5. TIME BOX (big, its own row) + DQ / DNS ---
            with keyed_container("time_box"):
                # By tying the value directly to session state fallback, it syncs instantly on Enter
                st.text_input("Logged Time", value=st.session_state.get(time_key, current_race.get('Achieved Time', '')), placeholder="Time e.g. 2851", label_visibility="collapsed", key=time_key, on_change=on_time_change)
            with keyed_container("action_row"):
                col_dq, col_dns = st.columns(2)
                with col_dq:
                    # The DQ / DNS buttons turn into Undo once they've been used, in the same slot
                    if is_dq:
                        st.button("↩ Undo DQ", key=f"dq_{original_id}", use_container_width=True, help="Remove the DQ", on_click=update_race_time, args=(original_id, ""))
                    else:
                        st.button("DQ", key=f"dq_{original_id}", use_container_width=True, on_click=update_race_time, args=(original_id, "DQ"))
                with col_dns:
                    if is_dns:
                        st.button("↩ Undo DNS", key=f"dns_{original_id}", use_container_width=True, help="Remove the DNS / withdrawal", on_click=update_race_time, args=(original_id, ""))
                    else:
                        st.button("DNS", key=f"dns_{original_id}", use_container_width=True, on_click=update_race_time, args=(original_id, "DNS"))

            # --- 5b. CHECKS UNDER THE TIME BOX (they only take up space when there is something to say) ---
            _off = time_check(current_race.get("Achieved Time"), current_race.get("Entry Time"))
            if _off:
                st.markdown(f"<div class='time-warn'>⚠️ {html_escape(str(current_race.get('Achieved Time')))} is {_off[0]}% {_off[1]} than the entry time ({html_escape(str(current_race.get('Entry Time')))}). Check it's right.</div>", unsafe_allow_html=True)
            _n_unsaved = len(st.session_state.get("pending_writes", {}))
            if _n_unsaved:
                st.button(f"⚠️ {_n_unsaved} not saved to the cloud - tap to retry", key="retry_pending", use_container_width=True, on_click=retry_pending_writes)

            # --- 6. HIDDEN COACH NOTES ---
            def _note_parts():
                cur = str(st.session_state.get(notes_key, current_race.get('Coach Notes', '')) or "").strip()
                if cur.lower() in ("nan", "none"): cur = ""
                return [x.strip() for x in cur.split(";") if x.strip()]

            def toggle_quick_note(tag):
                if original_id is None: return
                parts = _note_parts()
                if any(x.lower() == tag.lower() for x in parts):
                    parts = [x for x in parts if x.lower() != tag.lower()]
                else:
                    parts.append(tag)
                new = "; ".join(parts)
                mask = st.session_state["gala_df"]["id"].astype(str) == str(original_id)
                st.session_state["gala_df"].loc[mask, "Coach Notes"] = new
                safe_update_db(original_id, "coach_notes", new)
                st.session_state[notes_key] = new

            with st.expander("📝 Coach notes"):
                _have = [x.lower() for x in _note_parts()]
                with keyed_container("notes_grid"):
                    _qcols = st.columns(2)
                    for _i, _tag in enumerate(QUICK_NOTES):
                        _on = _tag.lower() in _have
                        with _qcols[_i % 2]:
                            st.button(f"✓ {_tag}" if _on else _tag, key=f"qn_{_i}_{original_id}", use_container_width=True, type="primary" if _on else "secondary", on_click=toggle_quick_note, args=(_tag,))
                with keyed_container("notes_box"):
                    st.text_input("Notes", value=st.session_state.get(notes_key, current_race.get('Coach Notes', '')), label_visibility="collapsed", placeholder="Type notes here...", key=notes_key, on_change=on_note_change)
            
    else: 
        if st.session_state.get("search_query", ""):
            st.warning(f"No races found matching '{st.session_state['search_query']}'.")
        else:
            render_empty_state()

# --- 📊 COACH OVERVIEW (INTERACTIVE BULK EDIT GRID) ---
elif page_selection == VIEW_OVERVIEW:
    if not df_final.empty:
        section_title("Full Heat Sheet Overview")
        _csv_room = str(st.session_state.get("room_pin") or "local")
        def _set_exp_mode(mode_key, mode):
            st.session_state[mode_key] = mode
            st.session_state["last_edit_evt"] = None

        def _toggle_ov_all():
            st.session_state["ov_exp_mode"] = "none" if st.session_state.get("ov_exp_mode") == "all" else "all"
            st.session_state["last_edit_evt"] = None

        with keyed_container("ov_tools"):
            ex0, ex1, ex2 = st.columns([2, 2, 1])
            with ex0:
                st.download_button("⬇️ CSV", gala_csv(st.session_state["gala_df"]), file_name=f"gala_{_csv_room}_{datetime.now().strftime('%Y-%m-%d_%H%M')}.csv", mime="text/csv", use_container_width=True, key="ov_csv")
            with ex1:
                _all_open = st.session_state.get("ov_exp_mode") == "all"
                st.button("⏫ Collapse all" if _all_open else "⏬ Expand all", key="ov_exp_toggle", use_container_width=True, on_click=_toggle_ov_all)
            with ex2:
                help_popover("**Bulk data entry.** Open an event and type times and notes straight into the table. Changes save when you click off the box or press enter. Type DQ, DNS, WD or DNC for those results.", label="ℹ️")
        ov_exp_mode = st.session_state.get("ov_exp_mode")
        ov_searching = bool(st.session_state.get("search_query", ""))
        ov_first_open_taken = False
        
        try:
            _swimmer_col = st.column_config.TextColumn("Swimmer", disabled=True, width="medium", pinned=True)
        except TypeError:
            _swimmer_col = st.column_config.TextColumn("Swimmer", disabled=True, width="medium")

        # Exact pixel widths (Streamlit 1.40+) so the three "vs" columns show their full values; older versions fall back to "small"
        try: _px_ok = tuple(int(x) for x in str(st.__version__).split(".")[:2]) >= (1, 40)
        except Exception: _px_ok = False
        def _cw(px, word="small"): return px if _px_ok else word
        cfg = {
            "id": None, 
            "Heat · Lane": st.column_config.TextColumn("H·L", disabled=True, width=_cw(66)),
            "Entry Time": st.column_config.TextColumn("Entry", disabled=True, width=_cw(76)), 
            "Achieved Time": st.column_config.TextColumn("Time", width=_cw(80)), 
            "Swimmer": _swimmer_col,
            "vs Entry": st.column_config.TextColumn("vs Entry", disabled=True, width=_cw(112)),
            "vs County": st.column_config.TextColumn("County", disabled=True, width=_cw(92)),
            "vs Regional": st.column_config.TextColumn("Region", disabled=True, width=_cw(92)),
            "Coach Notes": st.column_config.TextColumn("Notes", width=_cw(110, "medium"))
        }
        
        @st.fragment
        def _ov_event_card(sess, event, edf, ov_open, _ov_n):
            """One event card. A fragment: typing a time re-draws only this card, not the whole page (that is what made entry slow)."""
            edf = edf.copy()
            if "id" in edf.columns:
                _gd = st.session_state["gala_df"]
                _gmap = {c: dict(zip(_gd["id"].astype(str), _gd[c])) for c in ("Achieved Time", "Coach Notes")}
                for _c in ("Achieved Time", "Coach Notes"):
                    edf[_c] = [_gmap[_c].get(str(i), v) for i, v in zip(edf["id"], edf[_c])]
            _parts = [target_parts(r, st.session_state["target_df"], not st.session_state["target_df"].empty) for _, r in edf.iterrows()]
            edf["vs Entry"] = [x[0] for x in _parts]
            edf["vs County"] = [x[1] for x in _parts]
            edf["vs Regional"] = [x[2] for x in _parts]
            ov_suspect = sum(1 for x in _parts if x[3])
            ov_done = count_logged(edf["Achieved Time"])
            _pt = [x.strip() for x in tm_event_label(event).split(" · ")]
            _num, _nm, _cat = (_pt[0], _pt[1], " · ".join(_pt[2:])) if len(_pt) >= 2 and _pt[0].isdigit() else ("", tm_event_label(event), "")
            _st = "done" if (len(edf) and ov_done >= len(edf)) else ("part" if ov_done else "none")
            _pct = int(100 * ov_done / len(edf)) if len(edf) else 0
            edf["Heat · Lane"] = ["H" + str(h) + " · L" + str(l) for h, l in zip(edf["Heat"], edf["Lane"])]
            with keyed_container(f"ovc_{_st}_{_ov_n}_{sess}"):
                st.markdown(f"<div class='ov-t'><div class='ov-n'>{html_escape(_num or '#')}</div><div><div class='ov-nm'>{html_escape(_nm)}</div><div class='ov-cat'>{html_escape(_cat)}</div></div><div class='ov-pl {_st}'>{'✓ ' if _st == 'done' else ''}{ov_done}/{len(edf)}</div></div><div class='ov-card-bar {_st}'><i style='width:{_pct}%'></i></div>", unsafe_allow_html=True)
                with st.expander("Show times and notes", expanded=ov_open):
            
                    # Most-used columns first so they are visible without sideways scrolling on a phone
                    display_cols = ["Swimmer", "Heat · Lane", "Achieved Time", "vs Entry", "vs County", "vs Regional", "Entry Time", "Coach Notes"]
                    # Add ID column only if the database is online and connected
                    if "id" in edf.columns:
                        display_cols.insert(0, "id")
            
                    if ov_suspect:
                        st.caption(f"⚠️ {ov_suspect} time{'s are' if ov_suspect != 1 else ' is'} more than 25% away from the entry time - worth a check.")
                    # The swimmer's name is the table's index: the index column is always frozen, so the name stays on screen while scrolling sideways
                    # (works on every Streamlit version; the "pinned" column option only exists from 1.41).
                    # Age goes after the name ("Conrad Chan (11)") so the table has one column less and fits the screen better
                    _grid = edf[display_cols].copy()
                    _cas = [str(target_age(_rr)) if str(_rr.get("Birth Year", "")).strip() not in ("", "nan", "None") else "" for _, _rr in edf.iterrows()]
                    _grid["Swimmer"] = [(f"{n} ({a} · C{c})" if str(c).strip() not in ("", "nan", "None") and str(c).strip() != str(a).strip() else f"{n} ({a})") if str(a).strip() not in ("", "nan", "None") else str(n) for n, a, c in zip(edf["Swimmer"], edf["Age"], _cas)]
                    edited_edf = st.data_editor(
                        _grid.set_index("Swimmer"),
                        column_config={k: v for k, v in cfg.items() if k != "Swimmer"},
                        hide_index=False,
                        use_container_width=True,
                        height=min(40 + 35 * len(_grid), 2600),   # as tall as its rows, so the table never traps a phone swipe (the page scrolls instead)
                        key=f"grid_{sess}_{event}_{st.session_state.setdefault('_ov_rc', {}).get(f'{sess}_{event}', 0)}"   # per-event counter: only this card resets after a save
                    )
            
                    # Track if we need to force a screen refresh
                    grid_changes = False
            
                    # Use database ID lock-and-key method to prevent random row swapping
                    for idx, r in edited_edf.iterrows():
                        row_id = r.get("id")
                        if pd.isna(row_id): continue
                
                        mask = st.session_state["gala_df"]["id"].astype(str) == str(row_id)
                        if not mask.any(): continue
                
                        orig_time = str(st.session_state["gala_df"].loc[mask, "Achieved Time"].values[0])
                        new_time = str(r["Achieved Time"]) if pd.notna(r["Achieved Time"]) else ""
                
                        orig_notes = str(st.session_state["gala_df"].loc[mask, "Coach Notes"].values[0])
                        new_notes = str(r["Coach Notes"]) if pd.notna(r["Coach Notes"]) else ""
                
                        if new_time != orig_time and new_time != "nan":
                            formatted = format_time_input(new_time) if new_time.upper() not in ["DQ", "DNS", "WD", "DNC"] else new_time.upper()
                            st.session_state["gala_df"].loc[mask, "Achieved Time"] = formatted
                            safe_update_db(row_id, "achieved_time", formatted)
                            grid_changes = True
                    
                        if new_notes != orig_notes and new_notes != "nan":
                            st.session_state["gala_df"].loc[mask, "Coach Notes"] = new_notes
                            safe_update_db(row_id, "coach_notes", new_notes)
                            grid_changes = True
            
                    # Force the PB math to recalculate and display instantly
                    if grid_changes:
                        st.session_state["last_edit_evt"] = f"ov_{sess}_{event}"
                        _rc = st.session_state.setdefault("_ov_rc", {})
                        _rc[f"{sess}_{event}"] = _rc.get(f"{sess}_{event}", 0) + 1
                        try: st.rerun(scope="fragment")
                        except Exception: st.rerun()

        for sess in sorted(df_final["Session"].unique()):
            sess_df = df_final[df_final["Session"] == sess]
            _s_done, _s_tot = count_logged(sess_df["Achieved Time"]), len(sess_df)
            _s_pct = int(100 * _s_done / _s_tot) if _s_tot else 0
            st.markdown(f"<div class='ov-sess'><b>Session {html_escape(str(sess))}</b><span>{_s_done} of {_s_tot} logged</span></div><div class='ov-bar'><i style='width:{_s_pct}%'></i></div>", unsafe_allow_html=True)
            _ov_n = 0
            
            for event in sorted(sess_df["Event"].unique(), key=get_event_num):
                edf = sess_df[sess_df["Event"] == event].sort_values(by=["_sort_heat", "_sort_lane"]).copy()
                ov_done = count_logged(edf["Achieved Time"])
                ov_auto_open = (ov_exp_mode is None) and (not ov_first_open_taken) and ov_done < len(edf)
                if ov_auto_open: ov_first_open_taken = True
                ov_open = ov_searching or ov_exp_mode == "all" or ov_auto_open or st.session_state.get("last_edit_evt") == f"ov_{sess}_{event}"
                
                _ov_n += 1
                _ov_event_card(sess, event, edf, ov_open, _ov_n)
    else:
        if st.session_state.get("search_query", ""):
            st.warning(f"No races found matching '{st.session_state['search_query']}'.")
        else:
            render_empty_state()


# --- 📈 TEAM SUMMARY (HEAD COACH DASHBOARD) ---
elif page_selection == VIEW_SUMMARY:
    _gs_club = str(st.session_state.get("gsum_club") or "").strip() if _hub_noroom else ""
    if _gs_club:   # main gala: the club's county / regional times live here, saved once and used at every gala
        _gs_n = len(st.session_state["target_df"])
        with st.expander(f"🎯 County & regional times for {_gs_club} · {_gs_n} loaded" if _gs_n else f"🎯 County & regional times for {_gs_club} · none yet", expanded=_gs_n == 0):
            st.caption(("Saved for this club and used at every gala. Upload a new file to replace them." if _gs_n else "None saved for this club yet, so county and regional flags are off. Upload your county's times once (CSV) and they are kept for every gala."))
            st.download_button("⬇️ Example file", "Gender,Age,Event,County_Time,Regional_Time\nF,13,100m Free,1:05.20,1:01.50\nM,14,200m IM,2:30.00,2:22.00\n", "target_times_example.csv", "text/csv", key="gs_dl_targets", use_container_width=True)
            _gs_f = st.file_uploader("Times (CSV: Gender, Age, Event, County_Time, Regional_Time)", type=["csv"], key="gs_targets_file")
            if st.button("Save times for this club", key="gs_targets_go", disabled=_gs_f is None, use_container_width=True, type="primary"):
                try:
                    _gs_df = pd.read_csv(_gs_f)
                    _gs_need = [c for c in ("Gender", "Age", "Event", "County_Time") if c not in _gs_df.columns]
                    if _gs_need: st.error("The file needs the columns " + ", ".join(_gs_need) + ".")
                    else:
                        _gs_rec = [{"gender": safe_str(r.get("Gender")), "age": safe_int(r.get("Age"), -1), "event": safe_str(r.get("Event")), "county_time": safe_str(r.get("County_Time")), "regional_time": safe_str(r.get("Regional_Time"))} for _, r in _gs_df.iterrows()]
                        if save_club_targets(_gs_club, _gs_rec):
                            st.session_state["target_df"] = fetch_club_targets(_gs_club)
                            st.rerun()
                        else: st.error("Could not save. The club_target_times table may not exist yet (run the SQL from the update notes).")
                except Exception as _ge: st.error(f"Times not saved: {_ge}")
    if not df_final.empty:
        st.markdown("### 🏆 Gala Performance Dashboard")
        
        # Calculate standard KPIs
        ach_u, not_u = df_final["Achieved Time"].astype(str).str.upper(), df_final["Coach Notes"].astype(str).str.upper()
        dq, dnc = int((ach_u.str.contains("DQ") | not_u.str.contains("DQ")).sum()), int((ach_u.str.contains("DNC|WD|WITHDRAWN|DNS") | not_u.str.contains("DNC|WD|WITHDRAWN|DNS")).sum())
        s_done = len(df_final[(df_final["Achieved Time"] != "") & (~ach_u.str.contains("DNC|WD|WITHDRAWN|DNS|DQ")) & (~not_u.str.contains("DNC|WD|WITHDRAWN|DNS|DQ"))])
        s_rem = max(0, len(df_final) - s_done - dq - dnc)
        
        # PB Rate Calculation
        pb_count = int(df_final["Var vs Entry"].str.startswith("✅").sum())
        pb_rate = int((pb_count / s_done) * 100) if s_done > 0 else 0
        
        # Official Hardware Tally (From the Results Scraper)
        placements = df_final.get("Placement", pd.Series(dtype=str)).fillna("")
        gold = int((placements == "🥇 1st").sum())
        silver = int((placements == "🥈 2nd").sum())
        bronze = int((placements == "🥉 3rd").sum())
        
        # Calculate Target Achievements & Brand New Qualifiers
        county_achieved = 0
        regional_achieved = 0
        new_regional, new_county = [], []
        county_list, regional_list = [], []
        newc_list, newr_list = [], []   # swims that beat the standard today although their ENTRY time had not (swimmer, event, entry, time, standard, under by)
        
        if not st.session_state["target_df"].empty:
            for _, r in df_final.iterrows():
                ach_sec = time_to_seconds(r.get("Achieved Time"))
                ent_sec = time_to_seconds(r.get("Entry Time"))
                
                if ach_sec is not None:
                    match = st.session_state["target_df"][(st.session_state["target_df"]['Gender'] == extract_gender(r.get('Event', ''))) & (st.session_state["target_df"]['Age'] == target_age(r)) & (st.session_state["target_df"]['Event'].str.lower() == extract_standard_event(r.get('Event', '')).lower())]
                    if not match.empty:
                        c_sec = time_to_seconds(match.iloc[0].get('County_Time', ""))
                        r_sec = time_to_seconds(match.iloc[0].get('Regional_Time', ""))
                        
                        swimmer_name = r.get("Swimmer", "Unknown")
                        event_name = extract_standard_event(r.get("Event", "")) or r.get("Event", "")
                        
                        got_county = bool(c_sec and ach_sec <= c_sec)
                        got_regional = bool(r_sec and reg_basis(ach_sec, r) <= r_sec)
                        if got_county:
                            county_achieved += 1
                            county_list.append((swimmer_name, r.get("Event", ""), r.get("Achieved Time"), match.iloc[0].get("County_Time", "")))
                        if got_regional:
                            regional_achieved += 1
                            regional_list.append((swimmer_name, r.get("Event", ""), r.get("Achieved Time"), match.iloc[0].get("Regional_Time", "")))
                        _under = lambda a, t: f"{t - a:.2f}s"
                        if got_county and ent_sec and ent_sec > c_sec: newc_list.append((swimmer_name, r.get("Event", ""), r.get("Entry Time"), r.get("Achieved Time"), match.iloc[0].get("County_Time", ""), _under(ach_sec, c_sec)))
                        if got_regional and ent_sec and reg_basis(ent_sec, r) > r_sec: newr_list.append((swimmer_name, r.get("Event", ""), r.get("Entry Time"), r.get("Achieved Time"), match.iloc[0].get("Regional_Time", ""), _under(reg_basis(ach_sec, r), r_sec)))
                        # "Brand new" = they beat the standard today for the first time (entry time was slower).
                        # One line per swim: a regional time is also a county time, so only the higher one is listed.
                        if got_regional and ent_sec and reg_basis(ent_sec, r) > r_sec:
                            new_regional.append(f"**{swimmer_name}** — {event_name} *(New Regional Time!)*")
                        elif got_county and ent_sec and ent_sec > c_sec:
                            new_county.append(f"**{swimmer_name}** — {event_name} *(New County Time!)*")

        total_swims = len(df_final)
        finished = min(total_swims, s_done + dq + dnc)
        pct_finished = int(finished / total_swims * 100) if total_swims else 0
        now_str = datetime.now().strftime("%H:%M")
        has_placements = bool((placements.astype(str).str.strip() != "").any())

        st.markdown(f"""
        <div class="status-pill"><span class="status-dot">●</span> Live tracking active · {now_str}</div>
        <div class="kpi-progress"><div class="kpi-progress-text"><b>{finished}</b> of {total_swims} swims finished · {pct_finished}%</div><div class="prog"><div class="prog-fill" style="width: {pct_finished}%;"></div></div></div>
        <div class="kpi-h">📊 General Metrics <span style="font-weight:400;font-size:0.8rem;color:var(--muted);">· tap a tile for the list</span></div>
        """, unsafe_allow_html=True)
        kpi_grid("general", [
            ("done", kpi_card_html(s_done, "✅ SWIMS DONE")),
            ("faster", kpi_card_html(pb_count, "⚡ FASTER THAN ENTRY", "green")),
            ("pct", kpi_card_html(f"{pb_rate}%", "📈 % FASTER THAN ENTRY", "green")),
            ("dq", kpi_card_html(dq, "🔴 DISQUALIFIED", "red")),
            ("out", kpi_card_html(dnc, "🚫 WITHDRAWN", "orange")),
            ("rem", kpi_card_html(s_rem, "⏳ SWIMS REMAINING")),
        ])
        st.markdown('<div class="kpi-h">🎯 Target Metrics</div>', unsafe_allow_html=True)
        kpi_grid("target", [
            ("county", kpi_card_html(county_achieved, "COUNTY CONSIDERATION TIME ACHIEVED", colour="county", sub="swims at or under the county time (includes regional)")),
            ("regional", kpi_card_html(regional_achieved, "REGIONAL CONSIDERATION TIME ACHIEVED", colour="regional", sub="swims at or under the regional time")),
        ])
        st.markdown('<div class="kpi-h">🚀 New this gala <span style="font-weight:400;font-size:0.8rem;color:var(--muted);">· not already on their entry time</span></div>', unsafe_allow_html=True)
        kpi_grid("newtimes", [
            ("newcounty", kpi_card_html(len(newc_list), "NEW COUNTY TIMES", colour="county", sub="beat the county time today; their entry time was slower")),
            ("newregional", kpi_card_html(len(newr_list), "NEW REGIONAL TIMES", colour="regional", sub="beat the regional time today; their entry time was slower")),
        ])
        # Medals only appear once official placements exist (a row of zeros reads as bad news)
        if has_placements:
            st.markdown('<div class="kpi-h">🏅 Official Hardware</div>', unsafe_allow_html=True)
            kpi_grid("medals", [
                ("gold", kpi_card_html(gold, "🥇 GOLD MEDALS", colour="gold")),
                ("silver", kpi_card_html(silver, "🥈 SILVER MEDALS", colour="silver")),
                ("bronze", kpi_card_html(bronze, "🥉 BRONZE MEDALS", colour="bronze")),
            ])
        _picked = st.session_state.pop("summary_detail", None)
        if _picked:
            _t, _n, _tbl = summary_detail_table(_picked, df_final, county_list, regional_list, newc_list, newr_list)
            open_summary_detail(_t, _n, _tbl)
        
        # --- BRAND NEW QUALIFIERS FEED ---
        st.markdown("---")
        st.markdown("### 🎉 Brand New Qualifiers")
        # Regional times first, then county; each swim appears once. Same order every refresh.
        new_qualifiers = list(dict.fromkeys(new_regional + new_county))
        if not new_qualifiers:
            st.info("No brand new qualifiers yet... keep pushing!")
        else:
            for nq in new_qualifiers[:5]:
                st.success(f"🚀 {nq}")
            if len(new_qualifiers) > 5:
                with st.expander(f"Show all {len(new_qualifiers)} qualifiers"):
                    for nq in new_qualifiers[5:]:
                        st.success(f"🚀 {nq}")
        # --- PDF REPORT (print / share) ---
        _meet = st.session_state.get("meet_name")
        _meet = club_filter if (not _meet or _meet == "Swim Gala Live") else _meet
        st.markdown("---")
        st.markdown("### 📄 PDF report")
        rp_full = st.toggle("Show full names (otherwise first name + initial)", value=False, key="report_full")
        rp_title = (st.text_input("Report title (shown at the top of the PDF)", key="report_title", placeholder=str(_meet or "Gala")) or "").strip() or _meet
        if st.button("📄 Create PDF report", key="make_report", use_container_width=True):
            try:
                st.session_state["report_pdf"] = (build_gala_report(st.session_state["gala_df"], st.session_state["target_df"], rp_title, rp_full), rp_full, rp_title)
            except ImportError:
                st.error("The PDF tool (reportlab) isn't installed on this app yet. Add 'reportlab' to requirements.txt and reboot the app.")
            except Exception as _re:
                st.error(f"Couldn't make the report: {_re}")
        _rp = st.session_state.get("report_pdf")
        if _rp:
            if _rp[1] != rp_full or _rp[2] != rp_title:
                st.info("You changed the names or title: tap Create PDF report again.")
            else:
                st.download_button("⬇️ Download PDF report", data=_rp[0], file_name=re.sub(r"[^A-Za-z0-9]+", "-", str(rp_title or "gala")).strip("-").lower() + "-team-report.pdf", mime="application/pdf", use_container_width=True, key="dl_report")
        st.caption("A printable team report: headline numbers, charts, medals, new qualifying times, DQs and every swim. Covers the whole gala (not the search filter) and opens in your phone's PDF viewer, where you can print or share it.")
    else: 
        if _hub_noroom: st.info("Pick a team above to see its summary.")
        else: render_empty_state()


# --- 📋 SWIMMER WALL PLANNER VIEW ---
elif page_selection == VIEW_GUIDE:
    section_title("Race guide")
    _g_names = st.session_state["gala_df"]["Swimmer"].dropna().unique().tolist() if not st.session_state["gala_df"].empty else []
    @st.fragment(run_every=30)
    def _tm_guide(): render_race_guide(st.session_state["room_pin"], _g_names)
    _tm_guide()
elif page_selection == VIEW_WALL:
    if not df_final.empty:
        wall_df = df_final.sort_values(by=["Swimmer", "Session", "Event"])
        section_title("Gala schedule")
        if str(club_filter).strip():
            st.markdown(f"<div class='wp-club'>{html_escape(str(club_filter))}</div>", unsafe_allow_html=True)

        # Plain-text version for the download button (everyone, always)
        dl = f"{club_filter.upper()} GALA SCHEDULE\n{'='*65}\n"
        for name, grp in wall_df.groupby("Swimmer", sort=False):
            dl += f"\n{name.upper()} (Age: {grp.iloc[0].get('Age', 'N/A')})\n{'-'*65}\n"
            for _, r in grp.iterrows():
                evt = extract_standard_event(r['Event']) or r['Event']
                dl += f"Sess {r['Session']} | {evt:<18} | H{r['Heat']}/L{r['Lane']:<7} | Entry: {r['Entry Time']:<8}\n"

        # Search first: a swimmer's card only appears once a name is picked
        all_names = sorted(dict.fromkeys(wall_df["Swimmer"].tolist()), key=lambda n: str(n).lower())
        st.selectbox("Find a swimmer", all_names, index=None, placeholder="🔍 Pick your name...", key="wall_pick", label_visibility="collapsed")
        wall_q = str(st.session_state.get("wall_pick") or "").strip()
        hits = [n for n in all_names if str(n) == wall_q] if wall_q else []

        if not wall_q:
            st.markdown(f"<div class='wp-empty'><div class='b'>🏊</div><div class='h'>Find your swimmer</div><div class='t'>Pick your name above to see your races ({len(all_names)} swimmers).</div></div>", unsafe_allow_html=True)
        elif not hits:
            st.warning(f"No swimmers found matching '{wall_q}'.")
        elif len(hits) > 6:
            st.caption(f"{len(hits)} swimmers match - keep typing to narrow it down.")
            st.markdown(" · ".join(html_escape(str(n)) for n in hits[:12]) + (" ..." if len(hits) > 12 else ""))
        else:
            for name in hits:
                grp = wall_df[wall_df["Swimmer"] == name].copy()
                grp["_en"] = grp["Event"].map(get_event_num)
                grp = grp.sort_values(by=["Session", "_en"])
                age = grp.iloc[0].get("Age", "N/A")

                def _wall_state(r):
                    v = str(r.get("Achieved Time", "")).strip().upper()
                    if "DQ" in v: return "dq"
                    if any(x in v for x in ["DNS", "WD", "DNC", "WITHDRAWN"]): return "wd"
                    if v and v not in ["NAN", "NONE", "NA"]: return "done"
                    return "todo"
                states = [_wall_state(r) for _, r in grp.iterrows()]
                n_done = sum(1 for x in states if x in ("done", "dq"))
                n_total = sum(1 for x in states if x != "wd")
                next_i = next((i for i, x in enumerate(states) if x == "todo"), None)

                body = ""
                last_sess = None
                for i, (_, r) in enumerate(grp.iterrows()):
                    if r["Session"] != last_sess:
                        last_sess = r["Session"]
                        body += f"<div class='wp-sess'>Session {html_escape(str(last_sess))}</div>"
                    en = r["_en"]
                    evt_name = extract_standard_event(r["Event"]) or str(r["Event"])
                    st_ = states[i]
                    if st_ == "done":
                        placed = str(r.get("Placement", "") or "").strip()
                        pill = f"<span class='wp-pill done'>✓ {html_escape(str(r['Achieved Time']))}" + (f" · {html_escape(placed)}" if placed and placed.lower() != "nan" else "") + "</span>"
                    elif st_ == "dq": pill = "<span class='wp-pill dq'>DQ</span>"
                    elif st_ == "wd": pill = "<span class='wp-pill wd'>Withdrawn</span>"
                    elif i == next_i: pill = "<span class='wp-pill next'>▶ Next</span>"
                    else: pill = "<span class='wp-pill'>Upcoming</span>"
                    cls = "wp-row next" if i == next_i else "wp-row" + {"done": " fin", "dq": " fin dq", "wd": " fin wd"}.get(st_, "")
                    ev_no = f"<span class='wp-evno'>{en}</span>" if en != 9999 else ""
                    body += (f"<div class='{cls}'><div class='wp-main'>{ev_no}<span class='wp-evt'>{html_escape(evt_name)}</span>"
                             f"<span class='wp-hl'>Heat {html_escape(str(r['Heat']))} · Lane {html_escape(str(r['Lane']))}</span></div>"
                             f"<div class='wp-side'>{pill}<span class='wp-entry'>Entry {html_escape(str(r['Entry Time']))}</span></div></div>")
                _ini, _col = _initials_colour(name)
                _pct = int(100 * n_done / n_total) if n_total else 0
                _medal_html = ""
                for _, _mr in grp.iterrows():   # a swimmer who won a medal sees it first, before the race list
                    _pl = str(_mr.get("Placement", "") or "")
                    for _mi, _mw in (("🥇", "Gold"), ("🥈", "Silver"), ("🥉", "Bronze")):
                        if _mi in _pl: _medal_html += f"<div class='wp-medal'>{_mi} {_mw}! <span>{html_escape(extract_standard_event(_mr['Event']) or str(_mr['Event']))}</span></div>"
                st.markdown(f"<div class='wp-card'><div class='wp-head'><div class='rc-av' style='background:{_col}'>{html_escape(_ini)}</div>"
                            f"<div><div class='wp-name'>{html_escape(str(name))} <span class='wp-age'>Age {html_escape(str(age))}</span></div>"
                            f"<div class='wp-prog'>{n_done} of {n_total} races done</div></div></div>"
                            f"<div class='ov-bar'><i style='width:{_pct}%'></i></div>{_medal_html}{body}</div>", unsafe_allow_html=True)

        with keyed_container("wall_dl"):
            st.download_button("⬇️ Download full schedule (.txt)", dl, "wall_schedule.txt", use_container_width=True)
    else:
        render_empty_state()


# --- 🚩 TM MARSHALLING INFO VIEW ---
elif page_selection == VIEW_MEDALS:
    st.markdown("""<style>
    .md-ev { background: var(--surface); border: 1px solid var(--border); border-left: 5px solid var(--accent); border-radius: 12px; padding: 10px 14px; margin-bottom: 12px; }
    .md-ev .t { color: var(--text-strong); font-weight: 800; font-size: 1.05rem; }
    .md-grp { margin-top: 8px; padding-top: 6px; border-top: 1px solid var(--line); }
    .md-grp .h { color: var(--muted); font-size: 0.74rem; font-weight: 700; margin-bottom: 3px; }
    .md-row { display: flex; gap: 10px; align-items: baseline; padding: 3px 0; color: var(--text-soft); font-size: 0.95rem; }
    .md-row .m { width: 1.6rem; flex: none; }
    .md-row .n { color: var(--text-strong); font-weight: 700; flex: 1; }
    .md-row .c { color: var(--muted); font-size: 0.85rem; }
    .md-row .x { font-variant-numeric: tabular-nums; font-weight: 700; }
    @media print { section[data-testid="stSidebar"], header, .stButton, .app-header { display: none !important; } }
    </style>""", unsafe_allow_html=True)
    st.markdown("### 🏅 Medal Table")
    _md_gala = str(st.session_state.get("_gala_open_pin") or "").strip() if _hub_noroom else ""   # no club room: the medals come from the main gala room itself
    st.caption("Gold, silver and bronze for every event (all clubs), from the results already in the main gala room." if _md_gala else "Gold, silver and bronze for every event and age group (all clubs), read from the official results link. Press Refresh when new results are published.")
    _md_url = room_gala_url(st.session_state.get("gala_df")) or st.session_state.get("last_url", "") or str(st.session_state.get("rglo_url", "") or st.session_state.get("rgo_url", "") or "").strip()
    if not _md_url and not _md_gala:
        _md_url = st.text_input("Results link", value="", key="md_url", placeholder="https://...  (the Sportsystems results link; no room is open, so it is needed here)").strip()
    def _md_read():
        try:
            if _md_gala:
                _gr, _ = fetch_main_room(supabase, _md_gala)
                _rr = []
                for _g in _gr:
                    _pm = re.search(r"(\d+)\s*(?:st|nd|rd|th)", str(_g.get("placing") or ""))
                    if _pm: _rr.append((f"Event {_g['event_no']} " + re.sub(r"\s*-\s*(?:Final|Heats?)?\s*$", "", re.sub(r"^Event\s*\d*\s*", "", str(_g.get("event") or ""), flags=re.IGNORECASE)).strip() + (f" · {_g['age_group']}" if _g.get("age_group") else ""), int(_pm.group(1)), _g.get("swimmer"), _g.get("age"), _g.get("club"), _g.get("result_time") or "", ""))
                _r = pd.DataFrame(_rr, columns=["Event", "Place", "Swimmer", "Age", "Club", "Time", "Heading"])
                st.session_state["_medals"] = {"df": _r, "at": datetime.now().strftime("%H:%M:%S")}
                st.session_state.pop("_medals_err", None)
                return
            _r, _d = read_gala_results(_md_url)
            st.session_state["_medals"] = {"df": _r, "at": datetime.now().strftime("%H:%M:%S")}
            st.session_state.pop("_medals_err", None)
        except Exception as _e:
            st.session_state["_medals_err"] = str(_e)
    _md_c1, _md_c2 = st.columns([1, 1])
    with _md_c1:
        _md_refresh = st.button("🔄 Refresh results", key="md_refresh", use_container_width=True, type="primary", disabled=not (_md_url or _md_gala))
    with _md_c2:
        _md_latest = st.checkbox("Latest events first", value=True, key="md_latest")
    if (_md_url or _md_gala) and (_md_refresh or _md_gala or "_medals" not in st.session_state):
        with st.spinner("⏳ Reading the results, one moment..."): _md_read()
    if st.session_state.get("_medals_err"): st.error(f"Couldn't read the results link: {st.session_state['_medals_err']}")
    _md = st.session_state.get("_medals")
    if _md is not None:
        _mdf = _md["df"]
        _q = str(st.session_state.get("search_query", "") or "").strip().lower()
        # The results site's event titles carry no event number ("Event Male 200m Butterfly"), so the running order comes from the room:
        # gender + distance/stroke -> the event number in the programme. Events the room does not have go last, in the site's order.
        _num_map = {}
        _gd0 = st.session_state.get("gala_df")
        if _gd0 is not None and len(_gd0):
            for _e0 in _gd0["Event"].dropna().unique():
                _k0, _n0 = wa_event_key(_e0), get_event_num(_e0)
                if _k0 and _n0 != 9999: _num_map.setdefault((wa_gender(_e0) or extract_gender(_e0), _k0), _n0)
        def _ev_pos(_e):
            _n = get_event_num(_e)
            if _n == 9999: _n = _num_map.get((wa_gender(_e), wa_event_key(_e)), 9999)
            return _n
        def _order_events(_names, _newest_first=None):
            _all = list(dict.fromkeys(_names))   # the site's order
            _kn = sorted([e for e in _all if _ev_pos(e) != 9999], key=_ev_pos, reverse=bool(_md_latest if _newest_first is None else _newest_first))
            return _kn + [e for e in _all if _ev_pos(e) == 9999]
        _top = _mdf[_mdf["Place"].between(1, 3)].copy() if len(_mdf) else _mdf
        # Event drop-down (no phone keyboard): pick one event, or "All events"
        _ev_lab = {}
        if len(_top):
            for _e in _order_events(_top["Event"], False):   # the drop-down always runs 501, 502, 503...
                _en = _ev_pos(_e)
                _ev_lab[(f"Event {_en} · " if _en != 9999 else "") + re.sub(r"^Event\s*\d*\s*", "", str(_e), flags=re.IGNORECASE).strip()] = _e
        _ev_pick = st.selectbox("Event", ["All events"] + list(_ev_lab), key="md_event", label_visibility="collapsed")
        if _ev_pick in _ev_lab and len(_top): _top = _top[_top["Event"] == _ev_lab[_ev_pick]]
        # Swimmer search: say plainly how many medals each matching swimmer has won (a swimmer at the table just asks "did I win anything?")
        if _q and len(_mdf):
            _hit = _mdf[_mdf["Swimmer"].astype(str).str.lower().str.contains(re.escape(_q), na=False)]
            if len(_hit):
                _lines = []
                for (_sn, _sc), _sg in list(_hit.groupby(["Swimmer", "Club"], sort=False))[:6]:
                    _pl = _sg["Place"]
                    _g, _sv, _br = int((_pl == 1).sum()), int((_pl == 2).sum()), int((_pl == 3).sum())
                    _res = " &nbsp; ".join(x for x in [f"🥇 {_g}" if _g else "", f"🥈 {_sv}" if _sv else "", f"🥉 {_br}" if _br else ""] if x) or "No medals yet"
                    _lines.append(f"<div class='md-row'><span class='n'>{html_escape(str(_sn))} <span class='c'>({html_escape(str(_sc))})</span></span><span class='x'>{_res}</span></div>")
                st.markdown("<div class='md-ev'><div class='t'>Medals won</div>" + "".join(_lines) + "</div>", unsafe_allow_html=True)
        if _q and len(_top): _top = _top[_top.apply(lambda r: _q in f"{r['Event']} {r['Swimmer']} {r['Club']}".lower(), axis=1)]
        st.caption(f"Read at {_md['at']} · {len(_mdf)} placed swims on the results site" + (f" · filtered by '{_q}'" if _q else ""))
        if _top.empty:
            st.info("No medal places to show for this selection.")
        else:
            _evs = _order_events(_top["Event"])
            _medal_icon = {1: "🥇", 2: "🥈", 3: "🥉"}
            for _ev in _evs:
                _eg = _top[_top["Event"] == _ev]
                _html = f"<div class='md-ev'><div class='t'>{html_escape(str(_ev))}</div>"
                for _hd, _g in _eg.groupby("Heading", sort=False):
                    _lab = re.sub(r"\s*-\s*Full Results\s*$", "", str(_hd).split(" | ")[-1], flags=re.IGNORECASE) if _hd else ""
                    _html += f"<div class='md-grp'><div class='h'>{html_escape(_lab[:90])}</div>"
                    for _, _r in _g.sort_values("Place").iterrows():
                        _html += (f"<div class='md-row'><span class='m'>{_medal_icon.get(int(_r['Place']), '')}</span><span class='n'>{html_escape(str(_r['Swimmer']))}"
                                  f" <span class='c'>({html_escape(str(_r['Age']))})</span></span><span class='c'>{html_escape(str(_r['Club']))}</span><span class='x'>{html_escape(str(_r['Time']))}</span></div>")
                    _html += "</div>"
                st.markdown(_html + "</div>", unsafe_allow_html=True)

elif page_selection == VIEW_GALA:
    st.markdown("""<style>
    .gs-card { background: var(--surface); border: 1px solid var(--border); border-left: 5px solid var(--accent); border-radius: 12px; padding: 12px 14px; margin-bottom: 10px; }
    .gs-card .k { color: var(--muted); font-size: 0.72rem; font-weight: 800; letter-spacing: 0.08em; text-transform: uppercase; }
    .gs-card .n { color: var(--text-strong); font-weight: 800; font-size: 1.05rem; margin-top: 2px; }
    .gs-card .s { color: var(--muted); font-size: 0.82rem; margin-top: 1px; }
    .gs-card .p { color: var(--accent-text); font-weight: 800; font-size: 1.1rem; float: right; margin-left: 8px; }
    </style>""", unsafe_allow_html=True)
    st.markdown("### 🏆 Gala Summary")
    st.caption("Awards for the whole gala (every club), from the official results link. Uses World Aquatics (FINA) points: every swim a swimmer does counts.")
    _g_df = st.session_state.get("gala_df")
    _g_url = room_gala_url(_g_df) or st.session_state.get("last_url", "") or str(st.session_state.get("rglo_url", "") or st.session_state.get("rgo_url", "") or "").strip()
    _gs_url = _g_url
    if _g_url:
        st.caption("Using the gala link already saved in this room. Nothing to paste.")
        if st.checkbox("Use a different link", key="gs_other"):
            _gs_url = st.text_input("Results link", value=_g_url, key="gs_url", placeholder="https://...")
    else:
        _gs_url = st.text_input("Results link", value="", key="gs_url", placeholder="https://...  (the same Sportsystems link; no room is open, so it is needed here)")
    _gs_known = room_pool_saved() if st.session_state.get("room_pin") else None   # pre-select when this room already has a pool length
    _gs_course = st.radio("Pool length (required)", ["25m", "50m"], index=None if _gs_known is None else (0 if _gs_known == "25" else 1), horizontal=True, key="gs_course")
    _gs_host = st.text_input("Host club (left out of the visiting club award)", value=st.session_state.get("room_club") or "", key="gs_host", placeholder="e.g. Warrington W")
    if st.button("Build gala summary", key="gs_build", use_container_width=True, type="primary"):
        if not _gs_url.strip(): st.warning("Paste the results link first.")
        elif _gs_course is None: st.warning("Choose the pool length first. The points depend on it.")
        elif (_gs_course, "2026") not in WA_TABLES: st.warning("Only the 25m points table is added so far. The 50m table can be added next.")
        else:
            with st.spinner("⏳ Reading every results page, one moment..."):
                try:
                    _gs_rows, _gs_diag = read_gala_results(_gs_url.strip())
                    _built = {"awards": build_gala_awards(_gs_rows, _gs_course, "2026", _gs_host), "rows": _gs_rows, "diag": _gs_diag, "host": _gs_host, "course": _gs_course}
                    if st.session_state.get("room_pin") and len(_gs_rows):
                        _built["note"] = "Saved to this room, so it shows on any device." if save_gala_summary(st.session_state["room_pin"], _gs_rows, _gs_host, _gs_course) else "Could not save to the room (the database column has not been added yet), so it is only on this device."
                    st.session_state["_gala_sum"] = _built
                    st.session_state.pop("_pool_key", None)   # re-read the room's pool length (it may now come from this summary)
                except Exception as _ge:
                    st.session_state.pop("_gala_sum", None)
                    st.error(f"Couldn't read that link: {_ge}")
    _gs_pin = st.session_state.get("room_pin")
    if _gs_pin and "_gala_sum" not in st.session_state and not st.session_state.get("_gs_tried_load"):
        st.session_state["_gs_tried_load"] = True
        _saved = load_gala_summary(_gs_pin)
        if _saved is not None and not _saved[0].empty:
            st.session_state["_gala_sum"] = {"awards": build_gala_awards(_saved[0], _saved[2], "2026", _saved[1]), "rows": _saved[0], "diag": {"pages": "saved copy", "pages_with_results": "saved copy"}, "host": _saved[1], "course": _saved[2], "note": f"Showing the copy saved in this room (built {_saved[3]}). Press Build gala summary to read the results again."}
    _gs = st.session_state.get("_gala_sum")
    if _gs:
        _aw, _gd = _gs["awards"], _gs["diag"]
        if _gs.get("note"): st.caption(_gs["note"])
        if len(_aw["swim"]) == 0:
            st.error("No swims with times were read from that link, so there is nothing to total. Open 'What was read' below and send me a screenshot.")
        else:
            def _gs_show(_sw, _cl, noun, key, medals=False):
                def _gs_card(kind, rows, label_cols):
                    if rows.empty or rows["Points"].max() == 0:
                        st.markdown(f"<div class='gs-card'><div class='k'>{kind}</div><div class='s'>Nobody to show.</div></div>", unsafe_allow_html=True); return
                    top = rows[rows["Points"] == rows["Points"].max()]
                    for _, r in top.iterrows():
                        st.markdown(f"<div class='gs-card'><div class='k'>{kind}{' (tied)' if len(top) > 1 else ''}</div><span class='p'>{int(r['Points']):,} pts</span><div class='n'>{html_escape(str(r[label_cols[0]]))}</div><div class='s'>{html_escape(str(r[label_cols[1]]))}</div></div>", unsafe_allow_html=True)
                def _sub(d):
                    n = d["Swims"].astype(str) + " " + noun + d["Swims"].map(lambda x: "" if x == 1 else "s")
                    return d["Club"] + " · " + (d["Gold"].astype(str) + "🥇 " + d["Silver"].astype(str) + "🥈 " + d["Bronze"].astype(str) + "🥉" if medals else n)
                _gs_card("Top boy", _sw[_sw["G"] == "M"].assign(Sub=_sub), ("Swimmer", "Sub"))
                _gs_card("Top girl", _sw[_sw["G"] == "F"].assign(Sub=_sub), ("Swimmer", "Sub"))
                _vis = _cl[~_cl["Host"]].assign(Sub=lambda d: d["Swimmers"].astype(str) + (" swimmer · " if (d["Swimmers"] == 1).all() else " swimmers · ") + (d["Gold"].astype(str) + "🥇 " + d["Silver"].astype(str) + "🥈 " + d["Bronze"].astype(str) + "🥉" if medals else d["Swims"].astype(str) + (" swim" if (d["Swims"] == 1).all() else " swims")))
                _gs_card("Top visiting club", _vis, ("Club", "Sub"))
                if (_cl["Host"]).any(): st.caption("Left out of the visiting award as the host: " + ", ".join(_cl[_cl["Host"]]["Club"]))
                elif str(_gs.get("host", "")).strip(): st.caption(f"The host club '{_gs['host']}' was not found in the results, so every club is counted as visiting.")
                st.markdown("**All clubs**")
                _cols = ["Club", "Visiting", "Swimmers", "Swims"] + (["Gold", "Silver", "Bronze"] if medals else []) + ["Points"]
                _cl_show = _cl.assign(Visiting=lambda d: d["Host"].map({True: "Host", False: "Visiting"}))[_cols]
                if medals: _cl_show = _cl_show.rename(columns={"Swims": "Medals"})
                st.dataframe(_cl_show, hide_index=True, use_container_width=True)
                _tb, _tg = st.columns(2)
                _t10 = ["Swimmer", "Club"] + (["Gold", "Silver", "Bronze"] if medals else []) + ["Points"]
                def _t10_view(g):
                    t = _sw[_sw["G"] == g].head(10).copy()
                    if medals:
                        t["G-S-B"] = t["Gold"].astype(str) + "-" + t["Silver"].astype(str) + "-" + t["Bronze"].astype(str)
                        t = t[["Swimmer", "Club", "G-S-B", "Points"]]
                    else: t = t[_t10]
                    return t
                _tb.markdown("**Top 10 boys**"); _tb.dataframe(_t10_view("M"), hide_index=True, use_container_width=True)
                _tg.markdown("**Top 10 girls**"); _tg.dataframe(_t10_view("F"), hide_index=True, use_container_width=True)
                if medals: st.caption("G-S-B = gold-silver-bronze medals.")
                st.download_button("⬇️ Download swimmers (CSV)", _sw.rename(columns={"G": "Gender"}).to_csv(index=False).encode("utf-8"), file_name=f"gala_swimmers_{key}.csv", mime="text/csv", use_container_width=True, key=f"dl_sw_{key}")
                st.download_button("⬇️ Download clubs (CSV)", _cl_show.to_csv(index=False).encode("utf-8"), file_name=f"gala_clubs_{key}.csv", mime="text/csv", use_container_width=True, key=f"dl_cl_{key}")
            _tab_wa, _tab_med = st.tabs(["World Aquatics points", "Medals (3-2-1)"])
            with _tab_wa:
                _gs_show(_aw["swimmers"], _aw["clubs"], "swim", "points")
                st.caption("Points: " + _aw["label"] + ". Whole points, rounded down. Every swim counts. If two swimmers tie, both are shown.")
            with _tab_med:
                _gs_show(_aw["medal_swimmers"], _aw["medal_clubs"], "medal", "medals", medals=True)
                st.caption("Medals: gold 3, silver 2, bronze 1, from the places in each age group's results. Individual events only (relays left out). If two swimmers tie, both are shown.")
            st.markdown("---")
            _gs_meet = st.session_state.get("meet_name")
            _gs_meet = "" if (not _gs_meet or _gs_meet == "Swim Gala Live") else _gs_meet
            if st.button("📄 Create PDF report", key="gs_make_pdf", use_container_width=True):
                try:
                    st.session_state["_gs_pdf"] = build_gala_summary_pdf(_aw, _gs_meet, _gs.get("course", "25m"), _gs.get("host", ""), datetime.now().strftime("%d %b %Y"))
                except ImportError:
                    st.error("The PDF tool (reportlab) isn't installed on this app yet. Add 'reportlab' to requirements.txt and reboot the app.")
                except Exception as _pe:
                    st.error(f"Couldn't make the report: {_pe}")
            if st.session_state.get("_gs_pdf"):
                st.download_button("⬇️ Download PDF report", data=st.session_state["_gs_pdf"], file_name=re.sub(r"[^A-Za-z0-9]+", "-", str(_gs_meet or "gala")).strip("-").lower() + "-gala-summary.pdf", mime="application/pdf", use_container_width=True, key="gs_dl_pdf")
            st.caption("A two-page printable report: page 1 World Aquatics points, page 2 medals. It uses what is on screen. Tap Create PDF report again after you rebuild the summary.")
        with st.expander("What was read", expanded=False):
            st.write(f"Pages found: {_gd['pages']} · pages with results: {_gd['pages_with_results']} · placed swims read: {len(_gs['rows'])} · swims scored: {len(_aw['swim'])} · clubs: {_aw['clubs']['Club'].nunique() if len(_aw['clubs']) else 0}")
            for _k, _v in _aw["left_out"].items():
                if _v: st.write(f"Left out: {_v} swims ({_k})")
            _le = _aw.get("left_swims")
            if _le is not None and len(_le): st.write("Swims left out of the World Aquatics points:"); st.dataframe(_le, hide_index=True, use_container_width=True)
            if len(_gs["rows"]): st.dataframe(_gs["rows"].head(8), hide_index=True, use_container_width=True)
            if _gd.get("sample") and (not len(_gs["rows"]) or len(_aw["swim"]) == 0): st.code("\n".join(_gd["sample"]))

elif page_selection in (VIEW_TM, VIEW_ROLL):
    if not df_final.empty:
        _is_roll = page_selection == VIEW_ROLL   # Roll Call and TM Marshalling share the session buttons and the undo bar
        _is_tm = not _is_roll
        
        has_id_col = "id" in st.session_state["gala_df"].columns
        
        section_title("Active Swimmers Hub" if _is_tm else "Roll Call")
        _tm_unsaved = len(st.session_state.get("pending_writes", {}))
        if _tm_unsaved:
            st.button(f"⚠️ {_tm_unsaved} not saved to the cloud - tap to retry", key="retry_pending_tm", use_container_width=True, on_click=retry_pending_writes)
        
        # Determine the default active session by finding the lowest session with unchecked/unraced swimmers
        default_session = int(df_final["Session"].min())
        for sess in sorted(df_final["Session"].unique()):
            sess_df = df_final[df_final["Session"] == sess]
            valid_times = sess_df["Achieved Time"].astype(str).str.strip().str.upper()
            unswum = (valid_times == "") | (valid_times.isin(["NAN", "NONE", "NA"]))
            if unswum.any():
                default_session = int(sess)
                break
                
        _sess_opts = sorted(df_final["Session"].unique())
        if st.session_state.get("tm_session") not in _sess_opts: st.session_state["tm_session"] = default_session
        def _set_tm_session(x): st.session_state["tm_session"] = x
        with keyed_container("tm_pills"):
            for _pc, _so in zip(st.columns(len(_sess_opts)), _sess_opts):
                with _pc:
                    st.button(f"Session {_so}" if len(_sess_opts) <= 3 else f"Sess {_so}", key=f"tm_sess_{_so}", type="primary" if _so == st.session_state["tm_session"] else "secondary", use_container_width=True, on_click=_set_tm_session, args=(_so,))
        active_session = st.session_state["tm_session"]
        st.divider()

        # --- UNDO LIST for mistaken ticks (check-ins, marshalling ticks and "All seen coach") ---
        def push_undo(item):
            st.session_state["undo_uid"] = st.session_state.get("undo_uid", 0) + 1
            item["uid"] = st.session_state["undo_uid"]
            st.session_state.setdefault("undo_stack", []).insert(0, item)
            del st.session_state["undo_stack"][6:]

        def run_undo(uid):
            stack = st.session_state.get("undo_stack", [])
            item = next((x for x in stack if x["uid"] == uid), None)
            if item is None: return
            g = st.session_state["gala_df"]
            if item["kind"] == "marsh":
                mask = (g["Session"] == item["session"]) & (g["Event"] == item["event"]) & (g["Swimmer"] == item["swimmer"]) & (g["Heat"].astype(str) == str(item["heat"]))
                g.loc[mask, "In Marshalling"] = False
                if has_id_col and item.get("db_id") is not None and pd.notna(item["db_id"]):
                    safe_update_db(item["db_id"], "in_marshalling", False)
            elif item["kind"] == "checkout":
                mask = (g["Session"] == item["session"]) & (g["Swimmer"] == item["swimmer"])
                g.loc[mask, "Checked Out"] = False
                if has_id_col:
                    for _rid in g.loc[mask, "id"].dropna().tolist():
                        safe_update_db(_rid, "checked_out", False)
            elif item["kind"] == "checkin":
                mask = (g["Session"] == item["session"]) & (g["Swimmer"] == item["swimmer"])
                g.loc[mask, "Checked In"] = False
                if has_id_col:
                    for _rid in g.loc[mask, "id"].dropna().tolist():
                        safe_update_db(_rid, "checked_in", False)
            elif item["kind"] in ("away", "back"):
                mask = (g["Session"] == item["session"]) & (g["Swimmer"] == item["swimmer"])
                _restore = None if item["kind"] == "away" else (item.get("prev") or datetime.now(timezone.utc).isoformat())
                g.loc[mask, "Away Since"] = _restore
                if has_id_col:
                    for _rid in g.loc[mask, "id"].dropna().tolist():
                        safe_update_db(_rid, "away_since", _restore)
            elif item["kind"] == "attendance":
                set_attendance(item["swimmer"], item["session"], item.get("prev", ""), _record=False)
            else:  # "coach": put back only the swimmers that the button changed
                mask = (g["Session"] == item["session"]) & (g["Event"] == item["event"]) & (g["Swimmer"].isin(item["swimmers"]))
                g.loc[mask, "Seen Coach"] = False
                if has_id_col and item["ids"] and st.session_state.get("room_pin"):
                    safe_bulk_update(item["ids"], "seen_coach", False)
            stack.remove(item)
            st.session_state['redraw_counter'] += 1
            st.toast("Undone ✓")

        # --- UNDO BAR: at the very top so a wrong tap can be reversed without hunting for it ---
        _undo_stack = st.session_state.get("undo_stack", [])
        if _undo_stack:
            _u0 = _undo_stack[0]
            with keyed_container("undo_bar"):
                st.button(f"↩ Undo last tap: {_u0['label']}", key=f"undo_{_u0['uid']}", use_container_width=True, on_click=run_undo, args=(_u0["uid"],), help="Reverses your most recent tap")
            if len(_undo_stack) > 1:
                def _toggle_undo_more(): st.session_state["undo_more"] = not st.session_state.get("undo_more", False)
                _um = bool(st.session_state.get("undo_more"))
                with keyed_container("undo_more"):
                    st.button(f"Earlier taps ({len(_undo_stack) - 1}) {'‹' if _um else '›'}", key="undo_more_btn", on_click=_toggle_undo_more)
                if _um:
                    with keyed_container("undo_list"):
                        for _u in _undo_stack[1:]:
                            st.button(f"↩ {_u['label']}", key=f"undo_{_u['uid']}", use_container_width=True, on_click=run_undo, args=(_u["uid"],))

        # ---------------------------------------------------------
        # 1. ROLL CALL 
        # ---------------------------------------------------------

        rc_cfg = {"Swimmer": st.column_config.TextColumn("Swimmer", width="medium"), "Age": st.column_config.TextColumn("Age", width="small")}
        
        sess_df = df_final[df_final["Session"] == active_session]
        rc_df = sess_df.drop_duplicates(subset=["Swimmer"])[["Swimmer", "Age", "Checked In", "Checked Out"]].sort_values("Swimmer")

        # Swimmers who should be here but haven't checked in (swimmers withdrawn from every event this session are left out)
        _withdrawn = sess_df["Achieved Time"].astype(str).str.upper().str.contains("DNS|WD|DNC|WITHDRAWN")
        _expected = set(sess_df.loc[~_withdrawn, "Swimmer"])
        _expected -= set(sess_df.loc[sess_df["Attendance"].isin(["withdrawn", "noshow"]), "Swimmer"])
        missing_df = rc_df[(~rc_df["Checked In"].fillna(False).astype(bool)) & rc_df["Swimmer"].isin(_expected)]
        _late_set = set(sess_df.loc[sess_df["Attendance"] == "late", "Swimmer"])
        _att_ok = bool(st.session_state.get("_att_ok", True))
        _att_df = sess_df.drop_duplicates(subset=["Swimmer"])[["Swimmer", "Age", "Attendance", "Attendance At", "Officials Told"]].sort_values("Swimmer")
        _n_late, _n_wd, _n_ns = (int((_att_df["Attendance"] == k).sum()) for k in ("late", "withdrawn", "noshow"))
        _att_bits = " · ".join(b for b in (f"{_n_wd} withdrawn" if _n_wd else "", f"{_n_ns} no-show" if _n_ns else "", f"{_n_late} late" if _n_late else "") if b)

        # Swimmers who are in but not yet checked out
        ready_out_df = rc_df[rc_df["Checked In"].fillna(False).astype(bool) & ~rc_df["Checked Out"].fillna(False).astype(bool)]

        def check_out_swimmer(name, sess):
            g = st.session_state["gala_df"]
            mask = (g["Session"] == sess) & (g["Swimmer"] == name)
            g.loc[mask, "Checked Out"] = True
            if has_id_col:
                for _rid in g.loc[mask, "id"].dropna().tolist():
                    safe_update_db(_rid, "checked_out", True)
            push_undo({"kind": "checkout", "session": sess, "swimmer": name, "label": f"{name} · checked out"})
            st.session_state['redraw_counter'] += 1
            st.toast(f"{name} checked out ✓")

        def check_in_swimmer(name, sess):
            g = st.session_state["gala_df"]
            mask = (g["Session"] == sess) & (g["Swimmer"] == name)
            g.loc[mask, "Checked In"] = True
            if has_id_col:
                for _rid in g.loc[mask, "id"].dropna().tolist():
                    safe_update_db(_rid, "checked_in", True)
            push_undo({"kind": "checkin", "session": sess, "swimmer": name, "label": f"{name} · checked in"})
            st.session_state['redraw_counter'] += 1
            st.toast(f"{name} checked in ✓")

        def mark_away(name, sess):
            g = st.session_state["gala_df"]
            mask = (g["Session"] == sess) & (g["Swimmer"] == name)
            _now = datetime.now(timezone.utc).isoformat()
            g.loc[mask, "Away Since"] = _now
            if has_id_col:
                for _rid in g.loc[mask, "id"].dropna().tolist():
                    safe_update_db(_rid, "away_since", _now)
            push_undo({"kind": "away", "session": sess, "swimmer": name, "label": f"{name} · away"})
            st.session_state['redraw_counter'] += 1

        def mark_back(name, sess):
            g = st.session_state["gala_df"]
            mask = (g["Session"] == sess) & (g["Swimmer"] == name)
            _prev = next((v for v in g.loc[mask, "Away Since"].tolist() if away_minutes(v) is not None), None)
            g.loc[mask, "Away Since"] = None
            if has_id_col:
                for _rid in g.loc[mask, "id"].dropna().tolist():
                    safe_update_db(_rid, "away_since", None)
            push_undo({"kind": "back", "session": sess, "swimmer": name, "prev": _prev, "label": f"{name} · back"})
            st.session_state['redraw_counter'] += 1

        # Who is away with parents right now (checked in, not checked out), and for how long
        _away_ok = bool(st.session_state.get("_away_ok", True))
        _away_map = {}
        if _away_ok:
            _here_names = set(ready_out_df["Swimmer"])
            for _nm, _grp in sess_df.groupby("Swimmer"):
                if _nm not in _here_names: continue
                _vals = [m for m in (away_minutes(v) for v in _grp["Away Since"]) if m is not None]
                if _vals: _away_map[_nm] = max(_vals)

        if _is_roll:
            _rc_in, _rc_all = int(rc_df["Checked In"].fillna(False).astype(bool).sum()), len(rc_df)
            _rc_pct = round(100 * _rc_in / _rc_all) if _rc_all else 0
            def _toggle_rc(): st.session_state["rc_open"] = not st.session_state.get("rc_open", False)
            _rc_show = bool(st.session_state.get("rc_open") or st.session_state.get("search_query", ""))
            _go = "Hide list ‹" if _rc_show else "Show list ›"
            st.markdown(f'<div class="rc-panel"><div class="rc-prog"><div class="rc-prog-top"><span>Swimmers arrived</span><span>{_rc_in} of {_rc_all} checked in · {_rc_pct}%</span></div><div class="rc-prog-bar"><div class="rc-prog-fill" style="width:{_rc_pct}%"></div></div></div></div>', unsafe_allow_html=True)
            if not missing_df.empty:
                _names = [short_name(n) for n in missing_df["Swimmer"].tolist()]
                _shown = ", ".join(_names[:4]) + (f" +{len(_names) - 4} more" if len(_names) > 4 else "")
                if _att_bits: _shown += f" · {_att_bits}"
                with keyed_container("rccard_banner"):
                    st.markdown(rc_banner_html("warn", f"{len(_names)} not here yet", _shown, _go), unsafe_allow_html=True)
                    st.button("Show or hide the roll call list", key="rcbtn_banner", on_click=_toggle_rc, use_container_width=True)
            elif _rc_all:
                with keyed_container("rccard_banner"):
                    st.markdown(rc_banner_html("ok", "Everyone's here", "Everyone expected has checked in" + (f" · {_att_bits}" if _att_bits else ""), _go), unsafe_allow_html=True)
                    st.button("Show or hide the roll call list", key="rcbtn_banner", on_click=_toggle_rc, use_container_width=True)
            # Swimmers left out of "not here yet" because every swim is DNS/WD (and nobody pressed Withdrawn / No-show for them)
            _flagged = set(sess_df.loc[sess_df["Attendance"].isin(["withdrawn", "noshow"]), "Swimmer"])
            _not_swimming = rc_df[(~rc_df["Swimmer"].isin(_expected)) & (~rc_df["Swimmer"].isin(_flagged)) & (~rc_df["Checked In"].fillna(False).astype(bool))]["Swimmer"].tolist()
            if _not_swimming:
                st.caption(f"{len(_not_swimming)} not swimming (every swim is DNS or WD): " + ", ".join(short_name(n) for n in _not_swimming))
            if _away_map:
                _worst = max(_away_map.items(), key=lambda kv: kv[1])
                _late = _worst[1] >= AWAY_ALERT_MIN
                with keyed_container("rccard_awaybanner"):
                    st.markdown(rc_banner_html("red slim" if _late else "warn slim", f"{len(_away_map)} away with parents", f"Longest: {short_name(_worst[0])} · {_worst[1]} min", "", icon="!"), unsafe_allow_html=True)
                    st.button("Show or hide the roll call list", key="rcbtn_awaybanner", on_click=_toggle_rc, use_container_width=True)

            # --- ATTENDANCE: late / withdrawn / no-show, and the "tell the officials" list ---
            def _toggle_att(): st.session_state["att_open"] = not st.session_state.get("att_open", False)
            def _open_rc(): st.session_state["rc_open"] = True
            def _pick_att(name): st.session_state["att_pick"] = name
            def _pick_ci(name, sess): st.session_state["att_pick"] = name

            def set_attendance(name, sess, status, _record=True):
                """status: '' (attending), 'late', 'withdrawn' or 'noshow'. Withdrawn writes WD and no-show writes DNS on the swimmer's events
                that have no result yet, so the roll call, marshalling and results all treat them as out. Going back to attending only
                clears the WD / DNS that this button wrote."""
                g = st.session_state["gala_df"]
                mask = (g["Session"] == sess) & (g["Swimmer"] == name)
                if not mask.any(): return
                prev = str(g.loc[mask, "Attendance"].iloc[0] or "").strip().lower()
                ach = g["Achieved Time"].astype(str).str.strip()
                blank = ach.isin(["", "nan", "None", "NaN", "NA"])
                old_code = {"withdrawn": "WD", "noshow": "DNS"}.get(prev)
                new_code = {"withdrawn": "WD", "noshow": "DNS"}.get(status)
                if old_code and old_code != new_code:
                    clear = mask & (ach == old_code)
                    g.loc[clear, "Achieved Time"] = ""
                    if has_id_col: safe_bulk_update(g.loc[clear, "id"].dropna().astype(int).tolist(), "achieved_time", "")
                    ach = g["Achieved Time"].astype(str).str.strip(); blank = ach.isin(["", "nan", "None", "NaN", "NA"])
                if new_code:
                    setm = mask & blank
                    g.loc[setm, "Achieved Time"] = new_code
                    if has_id_col: safe_bulk_update(g.loc[setm, "id"].dropna().astype(int).tolist(), "achieved_time", new_code)
                now = datetime.now(timezone.utc).isoformat() if status else None
                if _record:
                    _what = {"withdrawn": "withdrawn", "noshow": "no-show", "late": "late", "": "back to attending"}.get(status, status or "attending")
                    push_undo({"kind": "attendance", "session": sess, "swimmer": name, "prev": prev if prev in ("late", "withdrawn", "noshow") else "", "label": f"{name} · {_what}"})
                g.loc[mask, "Attendance"] = status
                g.loc[mask, "Attendance At"] = now
                g.loc[mask, "Officials Told"] = False
                if has_id_col:
                    _ids = g.loc[mask, "id"].dropna().astype(int).tolist()
                    safe_bulk_update(_ids, "attendance", status)
                    safe_bulk_update(_ids, "attendance_at", now)
                    safe_bulk_update(_ids, "officials_told", False)
                st.session_state["redraw_counter"] += 1

            def toggle_told(name, sess):
                g = st.session_state["gala_df"]
                mask = (g["Session"] == sess) & (g["Swimmer"] == name)
                if not mask.any(): return
                new = not bool(g.loc[mask, "Officials Told"].iloc[0])
                g.loc[mask, "Officials Told"] = new
                if has_id_col: safe_bulk_update(g.loc[mask, "id"].dropna().astype(int).tolist(), "officials_told", new)

            def _is_blank_time(series):
                return series.astype(str).str.strip().isin(["", "nan", "None", "NaN", "NA", "NaT"])

            def race_withdrawals(df):
                """Swims pulled out one race at a time (WD stamped by the Withdraw-from-one-race button), not whole-swimmer withdrawals."""
                if df.empty: return df
                _w = df["Achieved Time"].astype(str).str.strip().str.upper() == "WD"
                _stamped = ~_is_blank_time(df["Attendance At"])
                return df[_w & _stamped & ~df["Attendance"].isin(["withdrawn", "noshow"])]

            def race_withdrawals_by_swimmer(df):
                """One entry per swimmer: (name, their withdrawn swims, withdrawn from every swim?, officials told for all of them?)."""
                _rw = race_withdrawals(df)
                out = []
                for _nm, _g in _rw.groupby("Swimmer", sort=False):
                    _all = len(_g) >= int((df["Swimmer"] == _nm).sum())
                    out.append((_nm, _g, _all, bool(_g["Officials Told"].astype(bool).all())))
                return out

            def withdraw_from_race(rid, on=True):
                """Pull ONE swim (not the whole swimmer) out: WD in the time, stamped so it shows on the tell-the-officials list. on=False brings it back."""
                g = st.session_state["gala_df"]
                m = g["id"].astype(str) == str(rid)
                if not m.any(): return
                now = datetime.now(timezone.utc).isoformat() if on else None
                g.loc[m, "Achieved Time"] = "WD" if on else ""
                g.loc[m, "Attendance At"] = now
                g.loc[m, "Officials Told"] = False
                if has_id_col:
                    safe_update_db(rid, "achieved_time", "WD" if on else "")
                    safe_update_db(rid, "attendance_at", now)
                    safe_update_db(rid, "officials_told", False)
                st.session_state["redraw_counter"] += 1

            def toggle_race_told(rid):
                g = st.session_state["gala_df"]
                m = g["id"].astype(str) == str(rid)
                if not m.any(): return
                new = not bool(g.loc[m, "Officials Told"].iloc[0])
                g.loc[m, "Officials Told"] = new
                if has_id_col: safe_update_db(rid, "officials_told", new)

            def _race_label(r):
                _n = _evt_no(r["Event"])
                return f"{_n} {extract_standard_event(r['Event']) or r['Event']} · Heat {r['Heat']} · Lane {r['Lane']}"

            @st.dialog("Update swimmer")
            def attendance_dialog(name, sess):
                g = st.session_state["gala_df"]
                rows = g[(g["Session"] == sess) & (g["Swimmer"] == name)]
                cur = str(rows["Attendance"].iloc[0] or "") if len(rows) else ""
                st.markdown(f"**{name}** · Session {sess}")
                if len(rows): st.caption(att_events_text(rows))
                if cur in ("withdrawn", "noshow"):
                    st.caption("Marked " + ("withdrawn" if cur == "withdrawn" else "as not turning up") + ".")
                    _told = bool(rows["Officials Told"].iloc[0]) if len(rows) else False
                    if st.button("↩ Undo: officials not told" if _told else "✅ Officials have been told", key="att_told", use_container_width=True, type="secondary" if _told else "primary"):
                        toggle_told(name, sess)
                        st.rerun()
                    if st.button("↩ Back to attending (turned up)", key="att_set_ok", use_container_width=True):
                        set_attendance(name, sess, "")
                        st.rerun()
                else:
                    if st.button("✅ Check in", key="att_ci", use_container_width=True, type="primary"):
                        check_in_swimmer(name, sess)
                        st.rerun()
                    if st.button("🚫 Withdraw from all races", key="att_set_wd", use_container_width=True):
                        set_attendance(name, sess, "withdrawn")
                        st.rerun()
                if cur not in ("withdrawn", "noshow") and len(rows) and "id" in rows.columns:
                    _open = rows[_is_blank_time(rows["Achieved Time"])]
                    _gone_r = race_withdrawals(rows)
                    _done = rows[~_is_blank_time(rows["Achieved Time"])]
                    _done = _done[~_done["id"].isin(_gone_r["id"])]   # races that already have a time (shown greyed, cannot be withdrawn)
                    if len(_open) or len(_gone_r) or len(_done):
                        st.divider()
                        st.markdown("**Out of one race only**")
                        if not len(_open) and len(_done): st.caption("Every race below already has a time, so there is nothing left to withdraw from.")
                    for _, _r in _open.assign(_n=_open["Event"].map(get_event_num)).sort_values(["_n", "Heat"]).iterrows():
                        if st.button(f"🚫 Withdraw: {_race_label(_r)}", key=f"rw_{_r['id']}", use_container_width=True):
                            withdraw_from_race(_r["id"], True)
                            st.rerun()
                    for _, _r in _done.assign(_n=_done["Event"].map(get_event_num)).sort_values(["_n", "Heat"]).iterrows():
                        st.caption(f"Has a time ({_r['Achieved Time']}): {_race_label(_r)}")
                    for _, _r in _gone_r.iterrows():
                        _t = bool(_r["Officials Told"])
                        st.caption(f"Withdrawn: {_race_label(_r)}")
                        _a, _b = st.columns(2)
                        if _a.button("↩ Officials not told" if _t else "✅ Officials told", key=f"rwt_{_r['id']}", use_container_width=True, type="secondary" if _t else "primary"):
                            toggle_race_told(_r["id"])
                            st.rerun()
                        if _b.button("↩ Bring back", key=f"rwb_{_r['id']}", use_container_width=True):
                            withdraw_from_race(_r["id"], False)
                            st.rerun()

            if not _att_ok:
                st.caption("Attendance (late / withdrawn / no-show) needs three extra columns adding in Supabase. Ask whoever looks after the database.")
            elif not _att_df.empty:
                _gone = _att_df[_att_df["Attendance"].isin(["withdrawn", "noshow"])]
                if not _gone.empty:
                    _untold = _gone[~_gone["Officials Told"]]
                    _off_show = _rc_show
                    if _untold.empty:
                        _obanner = rc_banner_html("ok", "Officials told", f"{len(_gone)} withdrawal{'s' if len(_gone) != 1 else ''} passed on", "" if _off_show else "Show ›")
                    else:
                        _un = ", ".join(short_name(n) for n in _untold["Swimmer"].tolist()[:3]) + (f" +{len(_untold) - 3} more" if len(_untold) > 3 else "")
                        _obanner = rc_banner_html("warn", f"{len(_untold)} to tell the officials", _un, "" if _off_show else "Show ›")
                    with keyed_container("rccard_offbanner"):
                        st.markdown(_obanner, unsafe_allow_html=True)
                        st.button("Open the roll call list", key="rcbtn_offbanner", on_click=_open_rc, use_container_width=True)
                _rw_df = race_withdrawals_by_swimmer(sess_df)
                if _rw_df:
                    _rw_un = [x for x in _rw_df if not x[3]]
                    if not _rw_un:
                        _rbanner = rc_banner_html("ok", "Officials told", f"{len(_rw_df)} swimmer{'s' if len(_rw_df) != 1 else ''} out of races, passed on", "" if _rc_show else "Show ›")
                    else:
                        _rn = ", ".join(short_name(x[0]) + (" (all races)" if x[2] else " (" + ", ".join(str(_evt_no(e)) for e in x[1]["Event"]) + ")") for x in _rw_un[:3]) + (f" +{len(_rw_un) - 3} more" if len(_rw_un) > 3 else "")
                        _rbanner = rc_banner_html("warn", f"{len(_rw_un)} swimmer{'s' if len(_rw_un) != 1 else ''} out of races to tell the officials", _rn, "" if _rc_show else "Show ›")
                    with keyed_container("rccard_rwbanner"):
                        st.markdown(_rbanner, unsafe_allow_html=True)
                        st.button("Open the roll call list", key="rcbtn_rwbanner", on_click=_open_rc, use_container_width=True)

            _pk = st.session_state.pop("att_pick", None)
            if _pk and _att_ok: attendance_dialog(_pk, active_session)

            if _rc_show:
                with keyed_container("rc_list"):
                    _swc = sess_df.groupby("Swimmer").size().to_dict()
                    # --- NEW: CHECK ALL IN BUTTON (RESPECTS SEARCH FILTER) ---
                    if rc_df['Checked In'].sum() < len(rc_df):
                        if st.button("✅ Check All In", key=f"rc_all_{active_session}", use_container_width=True):
                            visible_swimmers = rc_df["Swimmer"].tolist()
                            mask = (st.session_state["gala_df"]["Session"] == active_session) & (st.session_state["gala_df"]["Swimmer"].isin(visible_swimmers))
                            st.session_state["gala_df"].loc[mask, "Checked In"] = True
                    
                            if has_id_col and st.session_state.get("room_pin"):
                                ids_to_update = st.session_state["gala_df"].loc[mask, "id"].dropna().astype(int).tolist()
                                if ids_to_update:
                                    safe_bulk_update(ids_to_update, "checked_in", True)
                                
                            st.session_state['redraw_counter'] += 1
                            st.rerun()
            
                    _wd_df = _att_df[_att_df["Attendance"].isin(["withdrawn", "noshow"])] if _att_ok else _att_df.iloc[0:0]
                    if not _wd_df.empty:
                        st.markdown(f"<div class='rc-heat'>Withdrawn <span class='n'>{len(_wd_df)} · tap to mark as told or bring back</span></div>", unsafe_allow_html=True)
                        for _i, (_, _r) in enumerate(_wd_df.iterrows()):
                            _nm = _r["Swimmer"]
                            with keyed_container(f"rccard_att_{_i}"):
                                st.markdown(att_row_html(_nm, "", _r["Attendance"], att_when(_r["Attendance At"]), told=bool(_r["Officials Told"]), sub_text=("Withdrawn from all races" if _r["Attendance"] == "withdrawn" else "No-show, did not turn up")), unsafe_allow_html=True)
                                st.button(f"Update {_nm}", key=f"rcbtn_att_{_i}", on_click=_pick_att, args=(_nm,), use_container_width=True)

                    _rw_list = race_withdrawals_by_swimmer(sess_df) if _att_ok else []
                    if _rw_list:
                        st.markdown(f"<div class='rc-heat'>Out of races <span class='n'>{len(_rw_list)} · tap to mark as told or bring back</span></div>", unsafe_allow_html=True)
                        for _i, (_nm, _g, _all, _told) in enumerate(_rw_list):
                            with keyed_container(f"rccard_rw_{_i}"):
                                _sub = "Withdrawn from all races" if _all else "Out of: " + att_events_text(_g)
                                st.markdown(att_row_html(_nm, "", "withdrawn", att_when(_g["Attendance At"].iloc[0]), told=_told, sub_text=_sub), unsafe_allow_html=True)
                                st.button(f"Update {_nm}", key=f"rcbtn_rw_{_i}", on_click=_pick_att, args=(_nm,), use_container_width=True)

                    if not missing_df.empty:
                        st.markdown(f"<div class='rc-heat'>Not checked in <span class='n'>{len(missing_df)}</span></div>", unsafe_allow_html=True)
                        _miss = list(missing_df.iterrows())
                        if _att_ok: st.caption("Tap a swimmer to check them in. Tap their circle to mark them withdrawn.")
                        roll_grid("ci_grid", "in", _miss, active_session, _swc, check_in_swimmer, on_name=_pick_ci if _att_ok else None)

                    if _away_map:
                        st.markdown(f"<div class='rc-heat'>Away with parents <span class='n'>{len(_away_map)} · tap when back</span></div>", unsafe_allow_html=True)
                        away_grid(sorted(_away_map.items(), key=lambda kv: -kv[1]), active_session, mark_back)

                    _here_df = ready_out_df[~ready_out_df["Swimmer"].isin(_away_map)]
                    if not _here_df.empty:
                        st.markdown(f"<div class='rc-heat'>{'Here now' if _away_ok else 'Ready to check out'} <span class='n'>{len(_here_df)}</span></div>", unsafe_allow_html=True)
                        _ro = list(_here_df.iterrows())
                        if _away_ok:
                            here_grid(_ro, active_session, _swc, mark_away, check_out_swimmer)
                        else:
                            roll_grid("co_grid", "out", _ro, active_session, _swc, check_out_swimmer)
                    if not _away_ok:
                        st.caption("Away tracking needs one extra setting in Supabase (the away_since column). Until it is added, only Check out is available.")

                    _show_reg = st.toggle("Edit full register (fix mistakes)", value=bool(st.session_state.get("search_query", "")), key=f"rc_full_{active_session}")
                    if _show_reg:
                        edited_rc = st.data_editor(rc_df, key=f"rc_top_s{active_session}_{st.session_state['redraw_counter']}", disabled=["Swimmer", "Age"], column_config=rc_cfg, hide_index=True, use_container_width=True)
                        rc_changes = False
                        for _, r in edited_rc.iterrows():
                            mask = (st.session_state["gala_df"]["Session"] == active_session) & (st.session_state["gala_df"]["Swimmer"] == r["Swimmer"])
                            if mask.any():
                                if r["Checked In"] != st.session_state["gala_df"].loc[mask, "Checked In"].iloc[0]:
                                    st.session_state["gala_df"].loc[mask, "Checked In"] = r["Checked In"]
                                    if has_id_col: safe_bulk_update(st.session_state["gala_df"].loc[mask, "id"].dropna().astype(int).tolist(), "checked_in", bool(r["Checked In"]))
                                    rc_changes = True
                                if r["Checked Out"] != st.session_state["gala_df"].loc[mask, "Checked Out"].iloc[0]:
                                    st.session_state["gala_df"].loc[mask, "Checked Out"] = r["Checked Out"]
                                    if has_id_col: safe_bulk_update(st.session_state["gala_df"].loc[mask, "id"].dropna().astype(int).tolist(), "checked_out", bool(r["Checked Out"]))
                                    rc_changes = True
                        if rc_changes: st.session_state['redraw_counter'] += 1; st.rerun()

            st.divider()

        if _is_tm:
            # ---------------------------------------------------------
            # 2. ACTION REQUIRED HUB (UNIFIED LIST)
            # ---------------------------------------------------------
            section_title("Action Required")

            # Group data by event
            _pre_gala = bool((df_final["Heat"].astype(str).str.strip() == "").all())
            events_in_session = [] if _pre_gala else sorted(sess_df["Event"].unique(), key=get_event_num)
            action_items_exist = False
        
            def unsend_marsh(s_, e_, n_, h_, db_id, kprefix=None):
                """Took a swimmer by mistake: put them back in the list (the same change the Undo bar makes)."""
                _g = st.session_state["gala_df"]
                _m = (_g["Session"] == s_) & (_g["Event"] == e_) & (_g["Swimmer"] == n_) & (_g["Heat"].astype(str) == str(h_))
                _g.loc[_m, "In Marshalling"] = False
                if has_id_col and pd.notna(db_id): safe_update_db(db_id, "in_marshalling", False)
                st.session_state["_sent_open"] = kprefix  # keep this menu open after the rerun
                st.session_state['redraw_counter'] += 1

            def _render_sent_rows(sdf, kprefix):
                """Swimmers already sent to marshalling: name, then Heat, Lane and entry time in plain bold text, and an Undo for a tap made by accident."""
                with keyed_container("sent_rows_" + re.sub(r"[^A-Za-z0-9]", "_", str(kprefix))):
                    for _, _sw in sdf.sort_values(by=["_sort_heat", "_sort_lane"]).iterrows():
                        _ent = str(_sw.get("Entry Time", "") or "").strip()
                        _ent_txt = f" · Entry {html_escape(_ent)}" if _ent and _ent.upper() not in ("NT", "N/A", "NAN", "NONE") else ""
                        _c1, _c2 = st.columns([4, 1.4])
                        _c1.markdown(f"<div style='padding:4px 2px;'><div style='font-weight:700;color:var(--text-strong);'>✓ {html_escape(str(_sw['Swimmer']))}</div>"
                                     f"<div style='font-weight:800;color:var(--text-strong);font-size:0.9rem;'>Heat {html_escape(str(_sw['Heat']))} · Lane {html_escape(str(_sw['Lane']))}{_ent_txt}</div></div>", unsafe_allow_html=True)
                        _uk = re.sub(r"[^A-Za-z0-9]", "_", f"unsend_{_sw['Session']}_{_sw['Event']}_{_sw['Heat']}_{_sw['Swimmer']}")
                        _c2.button("↩ Undo", key=_uk, use_container_width=True, on_click=unsend_marsh, args=(_sw["Session"], _sw["Event"], _sw["Swimmer"], _sw["Heat"], _sw.get("id"), kprefix))

            for evt_raw in events_in_session:
                evt_df = sess_df[sess_df["Event"] == evt_raw]

                # Filter out swimmers who have already swum, withdrawn, or checked out
                active_mask = evt_df["Achieved Time"].astype(str).str.strip().str.upper().isin(["", "NAN", "NONE", "NA"]) & \
                              ~evt_df["Checked Out"] & \
                              ~evt_df["Achieved Time"].astype(str).str.strip().str.upper().str.contains("DNS|WD")

                active_evt_df = evt_df[active_mask]
                if active_evt_df.empty:
                    # Everyone in this event has a result (or has left): keep it on the list as a slim "Completed" line
                    _cm = re.search(r'Event\s+(\d+)', str(evt_raw), re.IGNORECASE)
                    _cs = extract_standard_event(evt_raw) or str(evt_raw)
                    _cn = f"Event {_cm.group(1)} - {_cs}" if _cm else _cs
                    st.markdown(f"<div class='evt-strip compact'><span>✓</span><b>{html_escape(_cn)}</b><span class='r'>Completed · {len(evt_df)} swim{'s' if len(evt_df) != 1 else ''}</span></div>", unsafe_allow_html=True)
                    continue

                needs_coach = not active_evt_df["Seen Coach"].all()
                unmarshalled_df = active_evt_df[~active_evt_df["In Marshalling"]]
                _n_act = len(active_evt_df)
                _n_in = _n_act - len(unmarshalled_df)
                _all_in = unmarshalled_df.empty

                e_match = re.search(r'Event\s+(\d+)', str(evt_raw), re.IGNORECASE)
                e_num = e_match.group(1) if e_match else ""
                short_evt = extract_standard_event(evt_raw) or str(evt_raw)
                evt_name = f"Event {e_num} - {short_evt}" if e_num else short_evt
                _evt_tag = f"E{e_num}" if e_num else short_evt
                _plural = "s" if _n_act != 1 else ""
                def _evt_head(_chip_html):
                    _badge = f"<span class='evt-num'>{html_escape(e_num)}</span>" if e_num else ""
                    return f"<div class='evt-head'>{_badge}<span class='evt-title'>{html_escape(short_evt)}</span>{_chip_html}</div>"
                _sent_txt = "Swimmer sent to marshalling" if _n_act == 1 else f"All {_n_act} swimmers sent to marshalling"

                # Finished events stay on screen as a slim green strip instead of vanishing
                if _all_in and not needs_coach:
                    st.markdown(_evt_head("<span class='evt-chip ok'>Done</span>") +
                                f"<div class='evt-strip'><span>✓</span><b>{_sent_txt}</b><span class='r'>Coach briefed</span></div>", unsafe_allow_html=True)
                    with st.expander(f"✓ Sent to marshalling ({len(active_evt_df)})", expanded=(st.session_state.get("_sent_open") == f"{active_session}_{evt_raw}_all")):
                        _render_sent_rows(active_evt_df, f"{active_session}_{evt_raw}_all")
                    continue

                action_items_exist = True
                _chip = f"<span class='evt-chip{' ok' if _all_in else ''}'>{('Sent to marshalling' if _n_act == 1 else 'All sent to marshalling') if _all_in else f'{_n_in} of {_n_act} in marshalling'}</span>"
                st.markdown(_evt_head(_chip), unsafe_allow_html=True)
                if _all_in:
                    st.markdown(f"<div class='evt-strip'><span>✓</span><b>{_sent_txt}</b></div>", unsafe_allow_html=True)

                if needs_coach:
                    def mark_event_coach(s=active_session, e=evt_raw, lbl=f"All seen coach · {_evt_tag}"):
                        g = st.session_state["gala_df"]
                        mask = (g["Session"] == s) & (g["Event"] == e)
                        changed = mask & ~g["Seen Coach"].fillna(False).astype(bool)
                        changed_swimmers = g.loc[changed, "Swimmer"].tolist()
                        changed_ids = g.loc[changed, "id"].dropna().astype(int).tolist() if has_id_col else []
                        g.loc[mask, "Seen Coach"] = True

                        # BULK CLOUD UPDATE: 1 fast network call instead of 15 slow ones
                        if has_id_col:
                            ids_to_update = st.session_state["gala_df"].loc[mask, "id"].dropna().astype(int).tolist()
                            if ids_to_update and st.session_state.get("room_pin"):
                                safe_bulk_update(ids_to_update, "seen_coach", True)

                        if changed_swimmers:
                            push_undo({"kind": "coach", "session": s, "event": e, "swimmers": changed_swimmers, "ids": changed_ids, "label": lbl})
                        st.session_state['redraw_counter'] += 1

                    _csafe = re.sub(r"[^A-Za-z0-9]", "_", f"coach_{active_session}_{evt_raw}")
                    with keyed_container(f"rccard_{_csafe}"):
                        st.markdown(rc_banner_html("warn slim", "Coach hasn't seen this event", "Tap to mark everyone as seen", "Mark seen ›"), unsafe_allow_html=True)
                        st.button("Mark seen by coach", key=f"rcbtn_{_csafe}", use_container_width=True, on_click=mark_event_coach)
                else:
                    st.markdown("<div class='evt-strip'><span>✓</span><b>Coach briefed</b></div>", unsafe_allow_html=True)

                # Individual Marshalling Checkboxes - grouped by heat, lowest heat first (swimmers go to marshalling heat by heat)
                if not active_evt_df.empty:
                    for _hnum, heat_all in active_evt_df.sort_values(by=["_sort_heat", "_sort_lane"]).groupby("_sort_heat", sort=True):
                        heat_df = heat_all[~heat_all["In Marshalling"]]
                        _sent_df = heat_all[heat_all["In Marshalling"]]
                        _nh = len(heat_df)
                        _nh_txt = f"{_nh} swimmer{'s' if _nh != 1 else ''}" if _nh else "all sent"
                        st.markdown(f"<div class='rc-heat'>Heat {html_escape(str(heat_all.iloc[0]['Heat']))} <span class='n'>{_nh_txt}</span></div>", unsafe_allow_html=True)
                        _hrows = list(heat_df.iterrows())
                        with keyed_container("heat_grid_" + re.sub(r"[^A-Za-z0-9]", "_", f"{active_session}_{evt_raw}_{_hnum}")):
                            for _hi in range(0, len(_hrows), 2):
                                for _hc, (_, sw) in zip(st.columns(2), _hrows[_hi:_hi + 2]):
                                    with _hc:
                                        def mark_marsh(s=sw['Session'], e=sw['Event'], h=sw['Heat'], n=sw['Swimmer'], db_id=sw.get('id'), lbl=f"{sw['Swimmer']} · {_evt_tag} · Heat {sw['Heat']} · Lane {sw['Lane']}"):
                                            mask = (st.session_state["gala_df"]["Session"] == s) & \
                                                   (st.session_state["gala_df"]["Event"] == e) & \
                                                   (st.session_state["gala_df"]["Swimmer"] == n) & \
                                                   (st.session_state["gala_df"]["Heat"].astype(str) == str(h))
                                            st.session_state["gala_df"].loc[mask, "In Marshalling"] = True
                                            if has_id_col and pd.notna(db_id):
                                                safe_update_db(db_id, "in_marshalling", True)
                                            push_undo({"kind": "marsh", "session": s, "event": e, "heat": h, "swimmer": n, "db_id": db_id, "label": lbl})
                                            st.session_state['redraw_counter'] += 1

                                        _hsafe = re.sub(r"[^A-Za-z0-9]", "_", f"h_{sw['Session']}_{sw['Event']}_{sw['Heat']}_{sw['Swimmer']}")
                                        with keyed_container(f"rccard_{_hsafe}"):
                                            st.markdown(heat_card_html(sw["Swimmer"], sw["Lane"], sw.get("Age", ""), _away_map.get(sw["Swimmer"]), sw.get("Heat", ""), sw.get("Entry Time", "")), unsafe_allow_html=True)
                                            st.button("To marshalling", key=f"rcbtn_{_hsafe}", on_click=mark_marsh, use_container_width=True)
                        if len(_sent_df):
                            with st.expander(f"✓ Sent to marshalling ({len(_sent_df)})", expanded=(st.session_state.get("_sent_open") == f"{active_session}_{evt_raw}_{_hnum}")):
                                _render_sent_rows(_sent_df, f"{active_session}_{evt_raw}_{_hnum}")

            if _pre_gala:
                st.markdown("<div class='sess-done'><div class='b'>📋</div><div class='h'>Waiting for the start lists</div><div class='t'>These swimmers come from the accepted-entries list, so there are no heats or lanes yet. Load the start lists when they are published and the marshalling cards appear here.</div></div>", unsafe_allow_html=True)
            elif not action_items_exist:
                st.markdown(f"<div class='sess-done'><div class='b'>🎉</div><div class='h'>Session {html_escape(str(active_session))} is all sorted</div><div class='t'>Every active swimmer has seen the coach and is in marshalling.</div></div>", unsafe_allow_html=True)

            st.divider()

            # ---------------------------------------------------------
            # 4. MANUAL OVERRIDE / EVENT GRIDS
            # ---------------------------------------------------------
            st.markdown("### ⚙️ Manual Override Grids")
            ev_cfg = {"Heat": st.column_config.TextColumn("Heat", width="small"), "Lane": st.column_config.TextColumn("Lane", width="small"), "Swimmer": st.column_config.TextColumn("Swimmer", width="medium"), "Seen Coach": st.column_config.CheckboxColumn("Seen Coach?", width="small"), "In Marshalling": st.column_config.CheckboxColumn("In Marshalling?", width="small")}
        
            def _set_tm_exp_mode(mode):
                st.session_state["tm_exp_mode"] = mode
                st.session_state["last_edit_evt"] = None

            with keyed_container("nav_row"):
                tx1, tx2 = st.columns(2)
                with tx1: st.button("⏬ Expand all", key="tm_exp_all", use_container_width=True, on_click=_set_tm_exp_mode, args=("all",))
                with tx2: st.button("⏫ Collapse all", key="tm_exp_none", use_container_width=True, on_click=_set_tm_exp_mode, args=("none",))
            tm_exp_mode = st.session_state.get("tm_exp_mode")
            tm_searching = bool(st.session_state.get("search_query", ""))

            for event in events_in_session:
                edf = sess_df[sess_df["Event"] == event].sort_values(by=["_sort_heat", "_sort_lane"]).copy()
                tm_n = len(edf)
                tm_seen = int(edf["Seen Coach"].fillna(False).astype(bool).sum())
                tm_marsh = int(edf["In Marshalling"].fillna(False).astype(bool).sum())
                tm_label = ("✅" if (tm_seen >= tm_n and tm_marsh >= tm_n) else "🏊") + f" {tm_event_label(event)} · coach {tm_seen}/{tm_n} · marsh {tm_marsh}/{tm_n}"
                tm_open = tm_searching or tm_exp_mode == "all" or st.session_state.get("last_edit_evt") == f"tm_{active_session}_{event}"
                with st.expander(tm_label, expanded=tm_open):
                    edited_tm = st.data_editor(edf[["Heat", "Lane", "Swimmer", "Age", "Seen Coach", "In Marshalling"]], key=f"tm_s{active_session}_{event}_{st.session_state['redraw_counter']}", disabled=["Heat", "Lane", "Swimmer", "Age"], column_config=ev_cfg, hide_index=True, use_container_width=True)
                    tm_changes = False
                    for _, r in edited_tm.iterrows():
                        mask = (st.session_state["gala_df"]["Session"] == active_session) & (st.session_state["gala_df"]["Event"] == event) & (st.session_state["gala_df"]["Swimmer"] == r["Swimmer"]) & (st.session_state["gala_df"]["Heat"].astype(str) == str(r["Heat"]))
                        if mask.any():
                            curr_seen = st.session_state["gala_df"].loc[mask, "Seen Coach"].values[0]
                            curr_marsh = st.session_state["gala_df"].loc[mask, "In Marshalling"].values[0]
                        
                            if r["Seen Coach"] != curr_seen:
                                st.session_state["gala_df"].loc[mask, "Seen Coach"] = r["Seen Coach"]
                                if has_id_col:
                                    row_id = st.session_state["gala_df"].loc[mask, "id"].values[0]
                                    safe_update_db(row_id, "seen_coach", bool(r["Seen Coach"]))
                                tm_changes = True
                            if r["In Marshalling"] != curr_marsh:
                                st.session_state["gala_df"].loc[mask, "In Marshalling"] = r["In Marshalling"]
                                if has_id_col:
                                    row_id = st.session_state["gala_df"].loc[mask, "id"].values[0]
                                    safe_update_db(row_id, "in_marshalling", bool(r["In Marshalling"]))
                                tm_changes = True
                    if tm_changes:
                        st.session_state["last_edit_evt"] = f"tm_{active_session}_{event}"
                        st.session_state['redraw_counter'] += 1
                        st.rerun()

    else:
        render_empty_state()