import streamlit as st
import streamlit.components.v1 as components
import pdfplumber
import re
import pandas as pd
import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin, urlparse
from datetime import datetime, timedelta, time
import urllib3
import random
from supabase import create_client, Client

# --- DEFINE PAGE NAMES GLOBALLY ---
VIEW_LOGGER = "⏱ Live Race Logger"
VIEW_OVERVIEW = "📊 Coach Overview"
VIEW_SUMMARY = "📈 Team Summary"
VIEW_WALL = "📋 Swimmer Wall Planner"
VIEW_TM = "🚩 TM Marshalling Info"

st.set_page_config(page_title="Swim Gala Hub", layout="wide")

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
st.markdown("""
<style>
    .block-container { padding-top: 1rem !important; padding-bottom: 1rem !important; }
    div[role="radiogroup"] label[data-baseweb="radio"] > div:first-child { display: none !important; }
    div[role="radiogroup"] label[data-baseweb="radio"] { background-color: #1e293b; border: 1px solid #334155; border-radius: 8px; padding: 12px 15px; margin-bottom: 8px; cursor: pointer; transition: all 0.2s ease; width: 100%; }
    div[role="radiogroup"] label[data-baseweb="radio"]:hover { background-color: #334155; border-color: #facc15; }
    div[role="radiogroup"] label[data-baseweb="radio"]:has(input:checked) { background-color: #facc15 !important; border-color: #facc15 !important; box-shadow: 0 4px 6px rgba(0, 0, 0, 0.3); }
    div[role="radiogroup"] label[data-baseweb="radio"]:has(input:checked) p { color: #0b0b0b !important; font-weight: 800 !important; }
    table { white-space: nowrap !important; width: 100%; font-size: 0.9em; }
    th { font-size: 0.85em; text-transform: uppercase; color: #94a3b8; }
    .app-header { background-color: #0b0b0b; border-radius: 12px; padding: 20px 25px; display: grid; grid-template-columns: 1fr 1fr; align-items: center; margin-top: 10px; margin-bottom: 20px; border-bottom: 4px solid #facc15; box-shadow: 0 4px 6px rgba(0,0,0,0.1); }
    .header-left { text-align: left; }
    .header-right { text-align: right; }
    .view-title { color: #facc15 !important; font-weight: 800; font-size: clamp(1rem, 2.5vw, 1.4rem); text-transform: uppercase; letter-spacing: 1px; margin: 0; line-height: 1.2; }
    .meet-name { color: #ffffff !important; font-weight: 700; font-size: clamp(0.9rem, 2vw, 1.2rem); margin: 0; line-height: 1.2; }
    .sync-status { font-size: clamp(0.7rem, 1.5vw, 0.85rem); margin-top: 4px; font-weight: 600; }
    .sync-live { color: #4ade80 !important; }
    .sync-offline { color: #94a3b8 !important; }
    .kpi-container { display: flex; gap: 15px; margin-bottom: 25px; flex-wrap: wrap; }
    .kpi-card { flex: 1; min-width: 140px; background-color: var(--secondary-background-color); border-top: 4px solid #facc15; border-radius: 8px; padding: 15px 20px; box-shadow: 0 1px 3px rgba(0,0,0,0.1); }
    .kpi-val { font-size: 2.2em; font-weight: 800; color: var(--text-color) !important; line-height: 1; margin-bottom: 5px; }
    .kpi-val.green { color: #4ade80 !important; }
    .kpi-val.red { color: #ef4444 !important; }
    .kpi-val.orange { color: #f97316 !important; }
    .kpi-label { font-size: 0.75em; color: gray !important; text-transform: uppercase; letter-spacing: 0.5px; font-weight: 600; }
    
    /* --- STRICT MOBILE NO-WRAP MATH OVERRIDES --- */
    @media (max-width: 768px) {
        div#nav-row-marker + div[data-testid="stHorizontalBlock"] {
            flex-direction: row !important;
            flex-wrap: nowrap !important;
            gap: 10px !important;
        }
        div#nav-row-marker + div[data-testid="stHorizontalBlock"] > div[data-testid="column"] {
            width: calc(50% - 5px) !important;
            flex: 0 0 calc(50% - 5px) !important;
            min-width: 0 !important;
        }
        
        div#action-row-marker + div[data-testid="stHorizontalBlock"] {
            flex-direction: row !important;
            flex-wrap: nowrap !important;
            gap: 8px !important;
            align-items: flex-end !important;
        }
        div#action-row-marker + div[data-testid="stHorizontalBlock"] > div[data-testid="column"]:nth-child(1) {
            width: calc(50% - 4px) !important;
            flex: 0 0 calc(50% - 4px) !important;
            min-width: 0 !important;
        }
        div#action-row-marker + div[data-testid="stHorizontalBlock"] > div[data-testid="column"]:nth-child(2),
        div#action-row-marker + div[data-testid="stHorizontalBlock"] > div[data-testid="column"]:nth-child(3) {
            width: calc(25% - 4px) !important;
            flex: 0 0 calc(25% - 4px) !important;
            min-width: 0 !important;
        }
    }
</style>
""", unsafe_allow_html=True)

if "gala_df" not in st.session_state: st.session_state["gala_df"] = pd.DataFrame()
if "target_df" not in st.session_state: st.session_state["target_df"] = pd.DataFrame()
if "meet_name" not in st.session_state: st.session_state["meet_name"] = "Swim Gala Live"
if "redraw_counter" not in st.session_state: st.session_state["redraw_counter"] = 0
if "room_pin" not in st.session_state: st.session_state["room_pin"] = None
if "last_url" not in st.session_state: st.session_state["last_url"] = ""
if "active_race_key" not in st.session_state: st.session_state["active_race_key"] = None

# --- HYBRID ANCHOR STATE ---
if "live_anchor_time" not in st.session_state: st.session_state["live_anchor_time"] = None
if "live_anchor_session" not in st.session_state: st.session_state["live_anchor_session"] = None
if "live_anchor_event" not in st.session_state: st.session_state["live_anchor_event"] = None
if "live_anchor_heat" not in st.session_state: st.session_state["live_anchor_heat"] = None

st.sidebar.title("Navigation")
page_selection = st.sidebar.radio("Select View", [VIEW_LOGGER, VIEW_OVERVIEW, VIEW_SUMMARY, VIEW_WALL, VIEW_TM])

st.sidebar.markdown("---")
st.sidebar.markdown("🔍 **Search Swimmer**")

if "search_query" not in st.session_state:
    st.session_state["search_query"] = ""

def clear_search():
    st.session_state["search_query"] = ""

search_col1, search_col2 = st.sidebar.columns([5, 1])
with search_col1:
    swimmer_search = st.text_input("Search", key="search_query", placeholder="Type a name...", label_visibility="collapsed")
with search_col2:
    st.button("✖", on_click=clear_search, use_container_width=True, help="Clear search filter")

icon_title = "⏱ LOGGER" if page_selection == VIEW_LOGGER else "📊 OVERVIEW" if page_selection == VIEW_OVERVIEW else "📈 SUMMARY" if page_selection == VIEW_SUMMARY else "📋 PLANNER" if page_selection == VIEW_WALL else "🚩 TRACKER"
sync_class = "sync-live" if st.session_state["room_pin"] else "sync-offline"
sync_text = f"🟢 Room: {st.session_state['room_pin']}" if st.session_state["room_pin"] else "⚪ Offline"

st.markdown(f"""
<div class="app-header">
    <div class="header-left"><div class="view-title">{icon_title}</div></div>
    <div class="header-right">
        <div class="meet-name">{st.session_state['meet_name']}</div>
        <div class="sync-status {sync_class}">{sync_text}</div>
    </div>
</div>
""", unsafe_allow_html=True)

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
    try:
        res = supabase.table("live_gala_data").select("room_pin").execute()
        existing_pins = [row["room_pin"] for row in res.data] if res.data else []
    except:
        existing_pins = []
        
    while True:
        new_pin = str(random.randint(10000, 99999))
        if new_pin not in existing_pins:
            return new_pin

def create_room(df, gala_url=""):
    pin = get_unique_pin()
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
    try:
        batch_size = 100
        for i in range(0, len(records), batch_size):
            supabase.table("live_gala_data").insert(records[i:i+batch_size]).execute()
        return pin, None
    except Exception as e:
        return None, str(e)

def fetch_room(pin):
    try:
        response = supabase.table("live_gala_data").select("*").eq("room_pin", str(pin)).execute()
        data = response.data
        if not data: return pd.DataFrame()
        
        df = pd.DataFrame(data).rename(columns={"session": "Session", "swimmer": "Swimmer", "age": "Age", "event": "Event", "heat": "Heat", "lane": "Lane", "entry_time": "Entry Time", "achieved_time": "Achieved Time", "coach_notes": "Coach Notes", "checked_in": "Checked In", "checked_out": "Checked Out", "seen_coach": "Seen Coach", "in_marshalling": "In Marshalling", "official_placement": "Placement"})
        
        if "id" in df.columns:
            df = df.sort_values("id").reset_index(drop=True)
            
        return df
    except Exception as e:
        st.error(f"Failed to pull from cloud: {e}")
        return pd.DataFrame()

def fetch_room_targets(pin):
    try:
        res = supabase.table("target_times").select("*").eq("room_pin", str(pin)).execute()
        if res.data: return pd.DataFrame(res.data).rename(columns={"gender": "Gender", "age": "Age", "event": "Event", "county_time": "County_Time", "regional_time": "Regional_Time"})
    except: pass
    return pd.DataFrame()

def safe_update_db(row_id, field, value):
    if st.session_state.get("room_pin") and row_id is not None:
        try: supabase.table("live_gala_data").update({field: value}).eq("id", int(row_id)).execute()
        except: pass

st.sidebar.divider()
st.sidebar.header("☁️ Live Cloud Sync")

if st.session_state.get("room_pin"):
    st.sidebar.success(f"🟢 Connected to Room: **{st.session_state['room_pin']}**")
    if st.sidebar.button("🔄 Refresh Live Data"):
        with st.spinner("Syncing latest data..."):
            st.session_state["gala_df"] = fetch_room(st.session_state["room_pin"])
            st.session_state["target_df"] = fetch_room_targets(st.session_state["room_pin"])
        st.rerun()
    if st.sidebar.button("🚪 Disconnect"):
        st.session_state["room_pin"] = None
        st.session_state["gala_df"] = pd.DataFrame()
        st.session_state["target_df"] = pd.DataFrame()
        st.rerun()
        
    st.sidebar.markdown("---")
    with st.sidebar.expander("🎯 Room Target Times", expanded=False):
        if not st.session_state["target_df"].empty: st.success(f"{len(st.session_state['target_df'])} Targets active.")
        else: st.info("No targets loaded.")
        target_file = st.file_uploader("Upload Targets (CSV)", type=["csv"])
        if target_file and st.button("Link Targets"):
            with st.spinner("Uploading..."):
                try:
                    upload_df = pd.read_csv(target_file)
                    records = [{"room_pin": st.session_state["room_pin"], "gender": safe_str(r.get("Gender")), "age": safe_int(r.get("Age"), -1), "event": safe_str(r.get("Event")), "county_time": safe_str(r.get("County_Time")), "regional_time": safe_str(r.get("Regional_Time"))} for _, r in upload_df.iterrows()]
                    supabase.table("target_times").delete().eq("room_pin", st.session_state["room_pin"]).execute()
                    for i in range(0, len(records), 100): supabase.table("target_times").insert(records[i:i+100]).execute()
                    st.session_state["target_df"] = fetch_room_targets(st.session_state["room_pin"])
                    st.rerun()
                except Exception as e: st.error(f"Upload failed: {e}")
else:
    st.sidebar.info("Sync across devices by creating a new room or rejoining an existing one.")
    
    if not st.session_state["gala_df"].empty and "id" not in st.session_state["gala_df"].columns:
        if st.sidebar.button("🎲 Generate New PIN & Upload Gala"):
            with st.spinner("Securing unique room & uploading data..."):
                original_df = st.session_state["gala_df"].copy()
                pin, err = create_room(st.session_state["gala_df"], st.session_state.get("last_url", ""))
                if pin:
                    new_df = fetch_room(pin)
                    if not new_df.empty:
                        st.session_state["room_pin"] = pin
                        st.session_state["gala_df"] = new_df
                        st.session_state["target_df"] = pd.DataFrame()
                        st.rerun()
                    else:
                        st.sidebar.error("Upload succeeded, but could not read data back.")
                        st.session_state["gala_df"] = original_df 
                else:
                    st.sidebar.error(f"Upload Failed: {err}")
                    st.session_state["gala_df"] = original_df
                    
    st.sidebar.markdown("---")
    join_pin = st.sidebar.text_input("Enter 5-Digit Room PIN to Rejoin:")
    if st.sidebar.button("Join Room") and join_pin:
        with st.spinner("Joining..."):
            new_df = fetch_room(join_pin)
            if not new_df.empty:
                st.session_state["gala_df"] = new_df
                st.session_state["room_pin"] = join_pin
                st.session_state["target_df"] = fetch_room_targets(join_pin)
                st.rerun()
            else: st.sidebar.error("Invalid PIN.")

st.sidebar.divider()
with st.sidebar.expander("🔐 Owner Tools"):
    admin_pin = st.text_input("Enter Owner PIN", type="password")
    if admin_pin == st.secrets.get("ADMIN_PIN", "9999"):
        st.success("Owner Access Granted")
        if st.button("🚨 Wipe All Cloud Rooms"):
            with st.spinner("Clearing database..."):
                try:
                    supabase.table("live_gala_data").delete().gt("id", 0).execute()
                    supabase.table("target_times").delete().gt("id", 0).execute()
                    st.session_state["room_pin"] = None
                    st.session_state["gala_df"] = pd.DataFrame()
                    st.session_state["target_df"] = pd.DataFrame()
                    st.rerun()
                except Exception as e: st.error(f"Failed to clear database: {e}")
    elif admin_pin: st.error("Incorrect PIN")

st.sidebar.divider()
st.sidebar.header("⚙ Gala Settings")
session_start_map = {}
pace_factor = st.sidebar.slider("Heat Timing Speed Factor", 0.8, 1.3, 1.0, 0.05)
st.sidebar.header("Load Data Source")
club_filter = st.sidebar.text_input("Club Keyword", placeholder="e.g. Warrington")
input_method = st.sidebar.radio("Input Method", ["Web Link (URL)", "Upload PDF", "Paste Text"])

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

def extract_meet_name_from_soup(soup):
    if soup.title and soup.title.get_text(strip=True):
        title_text = soup.title.get_text(strip=True)
        if title_text and "sportsystems" not in title_text.lower() and len(title_text) > 3: return title_text
    return None

def is_valid_swimmer_name(name):
    if not name or len(name) < 2: return False
    if not re.search(r'[a-zA-Z]', name): return False
    blocked = {'name', 'swimmer', 'aad', 'lane', 'comp.no', 'comp no', 'comp', 'club', 'event', 'heat', 'entry', 'time', 'place', 'pos'}
    if name.lower().strip() in blocked: return False
    return True

def estimate_heat_duration_seconds(event_str):
    event_lower = str(event_str).lower()
    if '50m' in event_lower: return 90
    elif '100m' in event_lower: return 150
    elif '200m' in event_lower: return 270
    elif '400m' in event_lower: return 480
    elif '800m' in event_lower: return 840
    elif '1500m' in event_lower: return 1320
    return 180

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
                name, age = "", ""
                for i in range(1, len(cells)):
                    val = cells[i].strip()
                    if not val: continue
                    if not name and is_valid_swimmer_name(val):
                        if target_keyword and target_keyword.lower() in val.lower(): continue
                        name = val.title()
                    elif name and not age and val.isdigit() and 7 <= int(val) <= 99: age = val
                if name and lane_str.isdigit():
                    entries.append({"Session": infer_session_number(current_event, current_session), "Swimmer": name, "Age": age, "Event": current_event, "Heat": int(current_heat) if current_heat.isdigit() else current_heat, "Lane": int(lane_str), "Entry Time": entry_time, "Achieved Time": "", "Coach Notes": "", "Checked In": False, "Checked Out": False, "Seen Coach": False, "In Marshalling": False})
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

# --- HYBRID SCHEDULE CALCULATION ENGINE ---
def compute_gala_schedule_times(df_input, session_starts, pace):
    if df_input.empty: return df_input
    calc_df = df_input.copy()
    calc_df["Coach Time"], calc_df["Marshalling Time"], calc_df["Est. Race Time"] = "", "", ""
    
    # Retrieve the Live Anchor if one exists
    anchor_s = st.session_state.get("live_anchor_session")
    anchor_e = st.session_state.get("live_anchor_event")
    anchor_h = str(st.session_state.get("live_anchor_heat", ""))
    anchor_t = st.session_state.get("live_anchor_time")

    for sess in sorted(calc_df["Session"].unique()):
        start_t = session_starts.get(sess, time(9, 0) if sess % 2 != 0 else time(14, 0))
        base_dt = datetime.combine(datetime.today(), start_t)
        current_dt = base_dt
        
        sess_mask = calc_df["Session"] == sess
        
        # Pass 1: Build the relative timelines assuming 09:00 default start
        heat_dts = {}
        event_dts = {}
        
        events = sorted(calc_df[sess_mask]["Event"].unique(), key=get_event_num)
        for event in events:
            event_mask = sess_mask & (calc_df["Event"] == event)
            heats = sorted(calc_df[event_mask]["_sort_heat"].unique())
            heat_dur = estimate_heat_duration_seconds(event) * pace
            
            for h in heats:
                heat_key = (event, str(h))
                heat_dts[heat_key] = current_dt
                if event not in event_dts:
                    event_dts[event] = current_dt
                current_dt += timedelta(seconds=heat_dur)

        # Calculate time shift if an anchor was logged in this session
        shift = timedelta(0)
        if anchor_s == sess and anchor_t:
            key = (anchor_e, anchor_h)
            if key in heat_dts:
                # The difference between real-world logged time and original projected time
                shift = anchor_t - heat_dts[key]
                
        # Pass 2: Apply the dynamic time shift and calculate offsets
        for idx, row in calc_df[sess_mask].iterrows():
            e = row["Event"]
            h = str(row["_sort_heat"])
            
            race_dt = heat_dts.get((e, h), base_dt) + shift
            event_start_dt = event_dts.get(e, base_dt) + shift
            
            # Event-based Coach briefing (30 mins before Heat 1 of the event)
            calc_df.loc[idx, "Coach Time"] = (event_start_dt - timedelta(minutes=30)).strftime("%H:%M")
            # Heat-based Marshalling call (20 mins before this specific heat)
            calc_df.loc[idx, "Marshalling Time"] = (race_dt - timedelta(minutes=20)).strftime("%H:%M")
            calc_df.loc[idx, "Est. Race Time"] = race_dt.strftime("%H:%M")
            
    return calc_df

def get_target_analysis(row, target_df, has_targets, multiline=True):
    ach_sec, ent_sec = time_to_seconds(row.get('Achieved Time')), time_to_seconds(row.get('Entry Time'))
    c_sec, r_sec = None, None
    if has_targets:
        match = target_df[(target_df['Gender'] == extract_gender(row.get('Event', ''))) & (target_df['Age'] == safe_int(row.get('Age'), -1)) & (target_df['Event'].str.lower() == extract_standard_event(row.get('Event', '')).lower())]
        if not match.empty:
            c_sec = time_to_seconds(match.iloc[0].get('County_Time', ""))
            r_sec = time_to_seconds(match.iloc[0].get('Regional_Time', ""))
            
    separator = "<br>" if multiline else " | "
            
    if ach_sec is not None:
        res = []
        v = calculate_variance(ach_sec, ent_sec)
        if v and v != "N/A": res.append(f"PB: {v}")
        if has_targets:
            v_c, v_r = calculate_variance(ach_sec, c_sec), calculate_variance(ach_sec, r_sec)
            if v_c and v_c != "N/A": res.append(f"County: {v_c}")
            if v_r and v_r != "N/A": res.append(f"Region: {v_r}")
        return separator.join(res) if res else "Logged"
    else:
        if has_targets:
            res = []
            v_c, v_r = calculate_variance(ent_sec, c_sec), calculate_variance(ent_sec, r_sec)
            if v_c and v_c != "N/A": res.append(f"County: {v_c}")
            if v_r and v_r != "N/A": res.append(f"Region: {v_r}")
            return separator.join(res) if res else "No Targets"
        return ""

# --- SMART TM PLACEMENT SCRAPER ENGINE ---
def scrape_and_update_all_placements(room_pin, gala_url, club_keyword=""):
    if not gala_url or not room_pin: return 0, "Missing Gala URL or Room PIN."
    
    try:
        urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
        headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'}
        resp = requests.get(gala_url, headers=headers, verify=False, timeout=10)
        soup = BeautifulSoup(resp.text, 'html.parser')
        
        links = [urljoin(gala_url, a['href']) for a in soup.find_all('a', href=True) if 'event' in a['href'].lower() or re.match(r'^\d+\.htm', a['href'])]
        for f in soup.find_all(['frame', 'iframe']):
            if f.get('src'):
                try:
                    fsoup = BeautifulSoup(requests.get(urljoin(gala_url, f.get('src')), headers=headers, verify=False, timeout=5).text, 'html.parser')
                    links.extend([urljoin(gala_url, a['href']) for a in fsoup.find_all('a', href=True)])
                except: continue

        updated_count = 0
        target_club = club_keyword.strip().lower() if club_keyword else ""

        for link in set(links):
            try:
                psoup = BeautifulSoup(requests.get(link, headers=headers, verify=False, timeout=4).text, 'html.parser')
                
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

                                parts = swimmer_name.split()
                                if len(parts) >= 2:
                                    first_name, last_name = parts[0], parts[-1]
                                    
                                    res = None
                                    
                                    if evt_num:
                                        res = supabase.table("live_gala_data").update({"official_placement": badge})\
                                            .eq("room_pin", str(room_pin))\
                                            .ilike("swimmer", f"%{first_name}%")\
                                            .ilike("swimmer", f"%{last_name}%")\
                                            .ilike("event", f"%Event {evt_num}%")\
                                            .execute()
                                            
                                    if raw_stroke and (not res or not res.data):
                                        res = supabase.table("live_gala_data").update({"official_placement": badge})\
                                            .eq("room_pin", str(room_pin))\
                                            .ilike("swimmer", f"%{first_name}%")\
                                            .ilike("swimmer", f"%{last_name}%")\
                                            .ilike("event", f"%{raw_stroke}%")\
                                            .execute()
                                            
                                    if res and res.data:
                                        updated_count += 1
            except Exception as scrape_err: 
                print(f"Scraper sub-link error: {scrape_err}")
                continue

        return updated_count, None
    except Exception as e: return 0, str(e)

parsed_entries = []
if input_method == "Web Link (URL)":
    url_input = st.sidebar.text_input("SPORTSYSTEMS URL", value=st.session_state["last_url"])
    if url_input and st.sidebar.button("Process URL"):
        st.session_state["last_url"] = url_input
        with st.spinner("Processing..."):
            try:
                visited = set([url_input])
                pages = [url_input]
                resp = fetch_url_content(url_input)
                soup = BeautifulSoup(resp.text, 'html.parser')
                name = extract_meet_name_from_soup(soup)
                if name: st.session_state["meet_name"] = name
                for frame in soup.find_all(['frame', 'iframe']):
                    if frame.get('src'): pages.append(urljoin(url_input, frame.get('src')))
                links = []
                for p in pages:
                    try:
                        p_soup = BeautifulSoup(fetch_url_content(p).text, 'html.parser')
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
                    st.session_state["gala_df"] = pd.DataFrame(parsed_entries).drop_duplicates()
                    st.session_state["room_pin"] = None
                    st.rerun()
                else:
                    st.sidebar.warning("⚠️ Could not detect standard Sportsystems race tables in this URL. The layout might be unsupported. Please try using the 'Paste Text' method instead.")
            except Exception as e: st.sidebar.error(f"Error: {e}")

elif input_method == "Upload PDF":
    up = st.sidebar.file_uploader("Upload PDF", type=["pdf"])
    if up and st.sidebar.button("Process PDF"):
        with st.spinner("Processing..."):
            lines = []
            with pdfplumber.open(up) as pdf:
                for page in pdf.pages:
                    if page.extract_text(): lines.extend(page.extract_text().split("\n"))
            parsed_entries = parse_text_lines(lines, club_filter)
            
            if parsed_entries: 
                st.session_state["gala_df"] = pd.DataFrame(parsed_entries).drop_duplicates()
                st.session_state["room_pin"] = None
                st.rerun()
            else:
                st.sidebar.warning("⚠️ Could not detect swimmers matching your filters in this PDF. Please check the 'Club Keyword' or try using the 'Paste Text' method.")

elif input_method == "Paste Text":
    txt = st.sidebar.text_area("Paste Text", height=200)
    if txt and st.sidebar.button("Process Text"):
        with st.spinner("Processing..."):
            parsed_entries = parse_text_lines(txt.split("\n"), club_filter)
            
            if parsed_entries: 
                st.session_state["gala_df"] = pd.DataFrame(parsed_entries).drop_duplicates()
                st.session_state["room_pin"] = None
                st.rerun()
            else:
                st.sidebar.warning("⚠️ Could not detect swimmers in the pasted text. Ensure the text includes standard Event, Heat, and Lane information.")

df = st.session_state["gala_df"]
if not df.empty:
    df["_sort_heat"] = pd.to_numeric(df["Heat"], errors='coerce').fillna(9999)
    df["_sort_lane"] = pd.to_numeric(df["Lane"], errors='coerce').fillna(9999)
    if "Checked In" not in df.columns: df["Checked In"] = False
    if "Checked Out" not in df.columns: df["Checked Out"] = False
    
    # --- SMART CACHE: Rebuilds if live anchor or pace changes ---
    cache_key = f"sched_{len(df)}_{pace_factor}_{st.session_state.get('room_pin')}_{st.session_state.get('live_anchor_time')}"
    if st.session_state.get("sched_cache_key") != cache_key:
        st.session_state["sched_cache_df"] = compute_gala_schedule_times(df, session_start_map, pace_factor)
        st.session_state["sched_cache_key"] = cache_key
        
    # Load the frozen schedule instantly
    df_final = st.session_state["sched_cache_df"].copy()
    
    # OVERLAY LIVE DATA SAFELY: Use Database ID lock-and-key method so rows never shuffle
    live_cols = ["Achieved Time", "Coach Notes", "Seen Coach", "In Marshalling", "Checked In", "Checked Out", "Placement"]
    
    if "id" in df.columns and "id" in df_final.columns:
        df_final = df_final.set_index("id")
        df_live = df.set_index("id")
        
        for col in live_cols:
            if col in df_live.columns:
                df_final[col] = df_live[col]
                
        df_final = df_final.reset_index()
    else: 
        for col in live_cols:
            if col in df.columns:
                df_final[col] = df[col]
            
    # Quickly calculate variance
    var_entry = []
    for _, row in df_final.iterrows():
        var_entry.append(calculate_variance(time_to_seconds(row.get("Achieved Time")), time_to_seconds(row.get("Entry Time"))))
    df_final["Var vs Entry"] = var_entry

    # --- APPLY GLOBAL SWIMMER SEARCH FILTER ---
    if st.session_state.get("search_query", ""):
        df_final = df_final[df_final["Swimmer"].str.contains(st.session_state["search_query"], case=False, na=False)].copy()

else: 
    df_final = df


# --- ⏱ LIVE RACE LOGGER (ULTRA-COMPACT MOBILE UI) ---
if page_selection == VIEW_LOGGER:
    
    if not df_final.empty:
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
        
        if live_races.empty:
            if st.session_state.get("search_query", ""):
                st.warning(f"No races found matching '{st.session_state['search_query']}'.")
            else:
                st.success("All active races have been logged or withdrawn!")
        else:
            if "race_idx" not in st.session_state: st.session_state.race_idx = 0
            
            # Search for the previously locked key. If it exists in the re-sorted dataframe, snap back to its correct row
            if "active_race_key" in st.session_state and st.session_state.active_race_key is not None:
                matches = live_races.index[live_races["_stable_key"] == st.session_state.active_race_key].tolist()
                if matches:
                    st.session_state.race_idx = matches[0]

            if st.session_state.race_idx >= len(live_races): st.session_state.race_idx = len(live_races) - 1
            if st.session_state.race_idx < 0: st.session_state.race_idx = 0

            current_race = live_races.iloc[st.session_state.race_idx]
            
            # Lock this current key into memory for the next screen redraw
            st.session_state.active_race_key = current_race["_stable_key"]
            
            original_id = current_race.get("id", None)
            time_key = f"time_{original_id}_{st.session_state.race_idx}"
            notes_key = f"notes_{original_id}_{st.session_state.race_idx}"

            # --- 1. TOP CAROUSEL NAVIGATION ---
            st.markdown(f"<div style='text-align: center; color: #94a3b8; font-size: 1.1rem; margin-bottom: 15px; margin-top: -10px;'>Race <b>{st.session_state.race_idx + 1}</b> of {len(live_races)}</div>", unsafe_allow_html=True)
            
            st.markdown("<div id='nav-row-marker'></div>", unsafe_allow_html=True)
            nav1, nav2 = st.columns(2)
            with nav1:
                if st.button("⬅️ Prev Swimmer", use_container_width=True, disabled=(st.session_state.race_idx == 0)):
                    st.session_state.race_idx -= 1
                    st.session_state.active_race_key = live_races.iloc[st.session_state.race_idx]["_stable_key"]
                    st.rerun()
            with nav2:
                if st.button("Next Swimmer ➡️", type="primary", use_container_width=True, disabled=(st.session_state.race_idx == len(live_races) - 1)):
                    st.session_state.race_idx += 1
                    st.session_state.active_race_key = live_races.iloc[st.session_state.race_idx]["_stable_key"]
                    st.rerun()
            
            # --- 2. LOCAL STATUS DETERMINATION ---
            ach_val = str(current_race.get('Achieved Time', '')).strip().upper()
            if 'DQ' in ach_val:
                card_bg, badge = "#450a0a", "🔴 DQ"
            elif any(x in ach_val for x in ["DNS", "WD", "DNC", "WITHDRAWN"]):
                card_bg, badge = "#334155", "⚪ DNS / WD"
            elif ach_val and ach_val not in ["NAN", "NONE"]:
                card_bg, badge = "#064e3b", "🟢 RACED"
            else:
                card_bg, badge = "#1e293b", "⏳ UPCOMING"
            
            target_str = get_target_analysis(current_race, st.session_state["target_df"], not st.session_state["target_df"].empty, multiline=True)
            target_html = f"<div style='margin-top: 5px; color: #4ade80; font-size: 1rem; font-weight: bold; background: rgba(0,0,0,0.3); padding: 6px; border-radius: 6px; display: inline-block;'>{target_str}</div>" if target_str else ""
            
            # Extract clean event number and stroke
            raw_event = str(current_race.get('Event', ''))
            e_match = re.search(r'Event\s+(\d+)', raw_event, re.IGNORECASE)
            event_num_str = f"Event {e_match.group(1)}" if e_match else "Event"
            short_stroke = extract_standard_event(raw_event) or raw_event
            
            # --- 3. COMPACT RACE CARD ---
            st.markdown(f"""
            <div style="background-color: {card_bg}; padding: 12px 15px; border-radius: 12px; border-top: 4px solid #facc15; box-shadow: 0 4px 6px rgba(0,0,0,0.3); text-align: center; margin-bottom: 10px;">
                <div style="display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid rgba(255,255,255,0.1); padding-bottom: 8px; margin-bottom: 8px;">
                    <div style="color: #cbd5e1; font-size: 0.95rem; font-weight: bold;">Sess {current_race.get('Session', '')} | {event_num_str}</div>
                    <div style="font-size: 0.85rem; font-weight: bold; background: rgba(0,0,0,0.2); padding: 3px 8px; border-radius: 4px;">{badge}</div>
                </div>
                <div style="color: #facc15; font-size: 1.1rem; font-weight: 700; margin-bottom: 2px;">{short_stroke}</div>
                <div style="color: #ffffff; margin-top: 0px; margin-bottom: 5px; font-weight: 900; font-size: 1.8rem; width: 100%; text-align: center;">{current_race.get('Swimmer', '')}</div>
                <div style="display: flex; justify-content: center; gap: 20px; color: #cbd5e1; font-size: 1.1rem; margin-bottom: 5px;">
                    <div><b>H:</b> {current_race.get('Heat', '')}</div>
                    <div><b>L:</b> {current_race.get('Lane', '')}</div>
                </div>
                <div style="color: #94a3b8; font-size: 1rem;">Entry: <strong style="color: white;">{current_race.get('Entry Time', 'NT')}</strong></div>
                {target_html}
            </div>
            """, unsafe_allow_html=True)
            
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
                        
                    # FORCE UI TO INSTANTLY SHOW THE FORMATTED STRING
                    st.session_state[time_key] = formatted_time
                    
                    # --- ESTABLISH THE HYBRID LIVE ANCHOR ---
                    if formatted_time != "":
                        st.session_state["live_anchor_time"] = datetime.now()
                        st.session_state["live_anchor_session"] = current_race.get("Session")
                        st.session_state["live_anchor_event"] = current_race.get("Event")
                        st.session_state["live_anchor_heat"] = current_race.get("_sort_heat")
                        st.session_state["sched_cache_key"] = None # Force a full schedule rebuild

            def on_time_change():
                update_race_time(original_id, st.session_state[time_key])
                
            def on_note_change():
                update_race_time(original_id, current_race.get('Achieved Time', ''), st.session_state[notes_key])

            # --- 5. COMPACT ACTION ROW ---
            st.markdown("<div id='action-row-marker'></div>", unsafe_allow_html=True)
            col_time, col_dq, col_dns = st.columns([2, 1, 1])
            with col_time:
                # By tying the value directly to session state fallback, it syncs instantly on Enter
                st.text_input("Logged Time", value=st.session_state.get(time_key, current_race.get('Achieved Time', '')), placeholder="Time (hit Enter)", label_visibility="collapsed", key=time_key, on_change=on_time_change)
            with col_dq:
                if st.button("⚠️ DQ", key=f"dq_{original_id}", use_container_width=True):
                    update_race_time(original_id, "DQ")
                    st.rerun()
            with col_dns:
                if st.button("🚫 DNS", key=f"dns_{original_id}", use_container_width=True):
                    update_race_time(original_id, "DNS")
                    st.rerun()
            
            # --- 6. HIDDEN COACH NOTES ---
            with st.expander("📝 Add Coach Notes"):
                st.text_input("Notes", value=st.session_state.get(notes_key, current_race.get('Coach Notes', '')), label_visibility="collapsed", placeholder="Type notes here...", key=notes_key, on_change=on_note_change)
            
    else: 
        if st.session_state.get("search_query", ""):
            st.warning(f"No races found matching '{st.session_state['search_query']}'.")
        else:
            st.info("👈 Load data to begin.")

# --- 📊 COACH OVERVIEW (INTERACTIVE BULK EDIT GRID) ---
elif page_selection == VIEW_OVERVIEW:
    if not df_final.empty:
        st.markdown("### 📊 Full Heat Sheet Overview")
        st.info("💡 **Bulk Data Entry:** You can type times and notes directly into this table. Changes will save automatically when you click off the box or press enter.")
        
        cfg = {
            "id": None, 
            "Heat": st.column_config.TextColumn("Heat", disabled=True), 
            "Lane": st.column_config.TextColumn("Lane", disabled=True), 
            "Age": st.column_config.TextColumn("Age", disabled=True), 
            "Entry Time": st.column_config.TextColumn("Entry Time", disabled=True), 
            "Achieved Time": st.column_config.TextColumn("Achieved Time"), 
            "Swimmer": st.column_config.TextColumn("Swimmer", disabled=True), 
            "Target +/-": st.column_config.TextColumn("Target +/-", disabled=True), 
            "Coach Notes": st.column_config.TextColumn("Coach Notes")
        }
        
        for sess in sorted(df_final["Session"].unique()):
            st.markdown(f"<h3>Session {sess}</h3>", unsafe_allow_html=True)
            sess_df = df_final[df_final["Session"] == sess]
            
            for event in sorted(sess_df["Event"].unique(), key=get_event_num):
                edf = sess_df[sess_df["Event"] == event].sort_values(by=["_sort_heat", "_sort_lane"]).copy()
                edf["Target +/-"] = [get_target_analysis(r, st.session_state["target_df"], not st.session_state["target_df"].empty, multiline=False) for _, r in edf.iterrows()]
                
                with st.expander(f"🏊 {event} ({len(edf)} Swimmers)", expanded=True if st.session_state.get("search_query", "") else False):
                    
                    display_cols = ["Heat", "Lane", "Swimmer", "Age", "Entry Time", "Achieved Time", "Target +/-", "Coach Notes"]
                    # Add ID column only if the database is online and connected
                    if "id" in edf.columns:
                        display_cols.insert(0, "id")
                    
                    edited_edf = st.data_editor(
                        edf[display_cols],
                        column_config=cfg,
                        hide_index=True,
                        use_container_width=True,
                        key=f"grid_{sess}_{event}_{st.session_state['redraw_counter']}" 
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
                            
                            # Log new Live Anchor from the grid as well
                            if formatted != "":
                                st.session_state["live_anchor_time"] = datetime.now()
                                st.session_state["live_anchor_session"] = sess
                                st.session_state["live_anchor_event"] = event
                                st.session_state["live_anchor_heat"] = r["Heat"]
                                st.session_state["sched_cache_key"] = None
                                
                            grid_changes = True
                            
                        if new_notes != orig_notes and new_notes != "nan":
                            st.session_state["gala_df"].loc[mask, "Coach Notes"] = new_notes
                            safe_update_db(row_id, "coach_notes", new_notes)
                            grid_changes = True
                    
                    # Force the PB math to recalculate and display instantly
                    if grid_changes:
                        st.session_state['redraw_counter'] += 1
                        st.rerun()
    else:
        if st.session_state.get("search_query", ""):
            st.warning(f"No races found matching '{st.session_state['search_query']}'.")
        else:
            st.info("👈 Load data to begin.")


# --- 📈 TEAM SUMMARY (HEAD COACH DASHBOARD) ---
elif page_selection == VIEW_SUMMARY:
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
        new_qualifiers = []
        
        if not st.session_state["target_df"].empty:
            for _, r in df_final.iterrows():
                ach_sec = time_to_seconds(r.get("Achieved Time"))
                ent_sec = time_to_seconds(r.get("Entry Time"))
                
                if ach_sec is not None:
                    match = st.session_state["target_df"][(st.session_state["target_df"]['Gender'] == extract_gender(r.get('Event', ''))) & (st.session_state["target_df"]['Age'] == safe_int(r.get('Age'), -1)) & (st.session_state["target_df"]['Event'].str.lower() == extract_standard_event(r.get('Event', '')).lower())]
                    if not match.empty:
                        c_sec = time_to_seconds(match.iloc[0].get('County_Time', ""))
                        r_sec = time_to_seconds(match.iloc[0].get('Regional_Time', ""))
                        
                        swimmer_name = r.get("Swimmer", "Unknown")
                        event_name = extract_standard_event(r.get("Event", "")) or r.get("Event", "")
                        
                        # County Checks
                        if c_sec and ach_sec <= c_sec: 
                            county_achieved += 1
                            # Did they beat the target today for the first time?
                            if ent_sec and ent_sec > c_sec:
                                new_qualifiers.append(f"**{swimmer_name}** — {event_name} *(New County Time!)*")
                                
                        # Regional Checks
                        if r_sec and ach_sec <= r_sec: 
                            regional_achieved += 1
                            # Did they beat the target today for the first time?
                            if ent_sec and ent_sec > r_sec:
                                new_qualifiers.append(f"**{swimmer_name}** — {event_name} *(New Regional Time!)*")

        st.markdown(f"""
        <div class="status-pill"><span class="status-dot">●</span> Live tracking active · {datetime.now().strftime("%H:%M")}</div>
        
        <h4 style="margin-top: 20px; color: #cbd5e1;">General Metrics</h4>
        <div class="kpi-container">
            <div class="kpi-card"><div class="kpi-val">{s_done}</div><div class="kpi-label">SWIMS DONE</div></div>
            <div class="kpi-card"><div class="kpi-val green">{pb_count}</div><div class="kpi-label">FASTER THAN ENTRY</div></div>
            <div class="kpi-card"><div class="kpi-val green">{pb_rate}%</div><div class="kpi-label">PB RATE</div></div>
            <div class="kpi-card"><div class="kpi-val red">{dq}</div><div class="kpi-label">DISQUALIFIED</div></div>
            <div class="kpi-card"><div class="kpi-val orange">{dnc}</div><div class="kpi-label">WITHDRAWN</div></div>
            <div class="kpi-card"><div class="kpi-val">{s_rem}</div><div class="kpi-label">SWIMS REMAINING</div></div>
        </div>
        
        <h4 style="margin-top: 10px; color: #cbd5e1;">🎯 Target Metrics</h4>
        <div class="kpi-container">
            <div class="kpi-card" style="border-top-color: #3b82f6;"><div class="kpi-val" style="color: #3b82f6 !important;">{county_achieved}</div><div class="kpi-label">COUNTY QUALIFIERS</div></div>
            <div class="kpi-card" style="border-top-color: #8b5cf6;"><div class="kpi-val" style="color: #8b5cf6 !important;">{regional_achieved}</div><div class="kpi-label">REGIONAL QUALIFIERS</div></div>
        </div>
        
        <h4 style="margin-top: 10px; color: #cbd5e1;">🏅 Official Hardware</h4>
        <div class="kpi-container">
            <div class="kpi-card" style="border-top-color: #fbbf24;"><div class="kpi-val" style="color: #fbbf24 !important;">{gold}</div><div class="kpi-label">GOLD MEDALS</div></div>
            <div class="kpi-card" style="border-top-color: #94a3b8;"><div class="kpi-val" style="color: #94a3b8 !important;">{silver}</div><div class="kpi-label">SILVER MEDALS</div></div>
            <div class="kpi-card" style="border-top-color: #b45309;"><div class="kpi-val" style="color: #b45309 !important;">{bronze}</div><div class="kpi-label">BRONZE MEDALS</div></div>
        </div>
        """, unsafe_allow_html=True)
        
        # --- BRAND NEW QUALIFIERS FEED ---
        st.markdown("---")
        st.markdown("### 🎉 Brand New Qualifiers")
        if not new_qualifiers:
            st.info("No brand new qualifiers yet... keep pushing!")
        else:
            # Display unique achievements so we don't spam the list if they edit the time
            for nq in list(set(new_qualifiers)):
                st.success(f"🚀 {nq}")
    else: 
        st.info("👈 Load data to begin.")


# --- 📋 SWIMMER WALL PLANNER VIEW ---
elif page_selection == VIEW_WALL:
    if not df_final.empty:
        ui, dl = f"## {club_filter.upper()} GALA SCHEDULE\n\n", f"{club_filter.upper()} GALA SCHEDULE\n{'='*65}\n"
        curr = None
        for _, r in df_final.sort_values(by=["Swimmer", "Session", "Event"]).iterrows():
            if r["Swimmer"] != curr:
                curr = r["Swimmer"]
                ui += f"\n### 👤 {curr} *(Age: {r.get('Age', 'N/A')})*\n| Sess | Event | H/L | Entry | Call | Race |\n| :--- | :--- | :--- | :--- | :--- | :--- |\n"
                dl += f"\n{curr.upper()} (Age: {r.get('Age', 'N/A')})\n{'-'*65}\n"
            evt = extract_standard_event(r['Event']) or r['Event']
            ui += f"| {r['Session']} | {evt} | H{r['Heat']}/L{r['Lane']} | {r['Entry Time']} | **{r['Marshalling Time']}** | {r['Est. Race Time']} |\n"
            dl += f"Sess {r['Session']} | {evt:<18} | H{r['Heat']}/L{r['Lane']:<7} | Entry: {r['Entry Time']:<8} | Call: {r['Marshalling Time']:<5} | Race: {r['Est. Race Time']}\n"
        st.markdown(ui)
        st.download_button("Download (.txt)", dl, "wall_schedule.txt")


# --- 🚩 TM MARSHALLING INFO VIEW ---
elif page_selection == VIEW_TM:
    if not df_final.empty:
        
        has_id_col = "id" in st.session_state["gala_df"].columns
        
        # --- DYNAMIC DUAL-ALERT SYSTEM WITH INLINE CHECKBOXES ---
        current_time_str = datetime.now().strftime("%H:%M")
        coach_dict = {}
        marsh_dict = {}
        
        for _, r in df_final.iterrows():
            ach_val = str(r.get('Achieved Time', '')).strip().upper()
            
            # Skip if they've already swum, withdrew, or left the gala completely
            if ach_val != "" or r.get("Checked Out", False) or "DNS" in ach_val or "WD" in ach_val:
                continue
                
            c_time = str(r.get("Coach Time", "23:59"))
            m_time = str(r.get("Marshalling Time", "23:59"))
            
            evt_name = extract_standard_event(r['Event']) or str(r['Event'])
            
            swimmer_payload = {
                "name": r['Swimmer'],
                "heat": r['Heat'],
                "lane": r['Lane'],
                "session": r['Session'],
                "event_raw": r['Event'],
                "id": r.get('id', None)
            }
            
            # Level 1: Coach Briefing (Event-level, stays until ALL are checked)
            if not r.get("Seen Coach") and current_time_str >= c_time:
                if evt_name not in coach_dict:
                    coach_dict[evt_name] = []
                coach_dict[evt_name].append(swimmer_payload)

            # Level 2: Marshalling Call (Grouped by Event, stays until checked)
            if not r.get("In Marshalling") and current_time_str >= m_time:
                if evt_name not in marsh_dict:
                    marsh_dict[evt_name] = []
                marsh_dict[evt_name].append(swimmer_payload)

        if coach_dict or marsh_dict:
            st.markdown("### ⏰ Action Required")
            
            if marsh_dict:
                st.error("🚨 **MARSHALLING CALL**")
                for evt, swimmers in marsh_dict.items():
                    st.markdown(f"**{evt}**")
                    cols = st.columns(3)
                    for i, sw in enumerate(swimmers):
                        with cols[i % 3]:
                            # Callback function to mark swimmer as marshalled
                            def mark_marsh(s=sw['session'], e=sw['event_raw'], h=sw['heat'], n=sw['name'], db_id=sw['id']):
                                mask = (st.session_state["gala_df"]["Session"] == s) & \
                                       (st.session_state["gala_df"]["Event"] == e) & \
                                       (st.session_state["gala_df"]["Swimmer"] == n) & \
                                       (st.session_state["gala_df"]["Heat"].astype(str) == str(h))
                                st.session_state["gala_df"].loc[mask, "In Marshalling"] = True
                                if has_id_col and pd.notna(db_id):
                                    safe_update_db(db_id, "in_marshalling", True)
                                st.session_state['redraw_counter'] += 1
                                
                            st.checkbox(f"{sw['name']} (H{sw['heat']}/L{sw['lane']})", 
                                        key=f"m_{sw['session']}_{sw['event_raw']}_{sw['name']}_{st.session_state['redraw_counter']}", 
                                        on_change=mark_marsh)
                st.write("") # Formatting space
                
            if coach_dict:
                st.warning("🗣️ **SEE COACH**")
                for evt, swimmers in sorted(coach_dict.items()):
                    st.markdown(f"**{evt}**")
                    cols = st.columns(3)
                    for i, sw in enumerate(swimmers):
                        with cols[i % 3]:
                            # Callback function to mark swimmer as seen coach
                            def mark_coach(s=sw['session'], e=sw['event_raw'], h=sw['heat'], n=sw['name'], db_id=sw['id']):
                                mask = (st.session_state["gala_df"]["Session"] == s) & \
                                       (st.session_state["gala_df"]["Event"] == e) & \
                                       (st.session_state["gala_df"]["Swimmer"] == n) & \
                                       (st.session_state["gala_df"]["Heat"].astype(str) == str(h))
                                st.session_state["gala_df"].loc[mask, "Seen Coach"] = True
                                if has_id_col and pd.notna(db_id):
                                    safe_update_db(db_id, "seen_coach", True)
                                st.session_state['redraw_counter'] += 1
                                
                            st.checkbox(f"{sw['name']} (H{sw['heat']})", 
                                        key=f"c_{sw['session']}_{sw['event_raw']}_{sw['name']}_{st.session_state['redraw_counter']}", 
                                        on_change=mark_coach)
                st.write("") # Formatting space
                    
            st.divider()

        st.markdown("### 🏅 Official Results Sync")

        rc_cfg = {"Swimmer": st.column_config.TextColumn("Swimmer", width="medium"), "Age": st.column_config.TextColumn("Age", width="small")}
        ev_cfg = {"Heat": st.column_config.TextColumn("Heat", width="small"), "Lane": st.column_config.TextColumn("Lane", width="small"), "Swimmer": st.column_config.TextColumn("Swimmer", width="medium"), "Seen Coach": st.column_config.CheckboxColumn("Seen Coach?", width="small"), "In Marshalling": st.column_config.CheckboxColumn("In Marshalling?", width="small")}
        
        has_id_col = "id" in st.session_state["gala_df"].columns

        for sess in sorted(df_final["Session"].unique()):
            st.markdown(f"<h3>Session {sess}</h3>", unsafe_allow_html=True)
            sess_df = df_final[df_final["Session"] == sess]
            rc_df = sess_df.drop_duplicates(subset=["Swimmer"])[["Swimmer", "Age", "Checked In", "Checked Out"]].sort_values("Swimmer")
            
            with st.expander(f"📝 Roll Call ({rc_df['Checked In'].sum()}/{len(rc_df)})", expanded=True if st.session_state.get("search_query", "") else False):
                edited_rc = st.data_editor(rc_df, key=f"rc_s{sess}_{st.session_state['redraw_counter']}", disabled=["Swimmer", "Age"], column_config=rc_cfg, hide_index=True, use_container_width=True)
                rc_changes = False
                for _, r in edited_rc.iterrows():
                    mask = (st.session_state["gala_df"]["Session"] == sess) & (st.session_state["gala_df"]["Swimmer"] == r["Swimmer"])
                    if mask.any():
                        if r["Checked In"] != st.session_state["gala_df"].loc[mask, "Checked In"].iloc[0]:
                            st.session_state["gala_df"].loc[mask, "Checked In"] = r["Checked In"]
                            if st.session_state["room_pin"]: supabase.table("live_gala_data").update({"checked_in": bool(r["Checked In"])}).eq("room_pin", st.session_state["room_pin"]).eq("session", sess).eq("swimmer", r["Swimmer"]).execute()
                            rc_changes = True
                        if r["Checked Out"] != st.session_state["gala_df"].loc[mask, "Checked Out"].iloc[0]:
                            st.session_state["gala_df"].loc[mask, "Checked Out"] = r["Checked Out"]
                            if st.session_state["room_pin"]: supabase.table("live_gala_data").update({"checked_out": bool(r["Checked Out"])}).eq("room_pin", st.session_state["room_pin"]).eq("session", sess).eq("swimmer", r["Swimmer"]).execute()
                            rc_changes = True
                if rc_changes: st.session_state['redraw_counter'] += 1; st.rerun()

            for event in sorted(sess_df["Event"].unique(), key=get_event_num):
                edf = sess_df[sess_df["Event"] == event].sort_values(by=["_sort_heat", "_sort_lane"]).copy()
                with st.expander(f"🏊 {event} — Call: {edf.iloc[0]['Coach Time']} ({len(edf)})", expanded=True if st.session_state.get("search_query", "") else False):
                    edited_tm = st.data_editor(edf[["Heat", "Lane", "Swimmer", "Age", "Coach Time", "Seen Coach", "Marshalling Time", "In Marshalling", "Est. Race Time"]], key=f"tm_s{sess}_{event}_{st.session_state['redraw_counter']}", disabled=["Heat", "Lane", "Swimmer", "Age", "Coach Time", "Marshalling Time", "Est. Race Time"], column_config=ev_cfg, hide_index=True, use_container_width=True)
                    tm_changes = False
                    for _, r in edited_tm.iterrows():
                        mask = (st.session_state["gala_df"]["Session"] == sess) & (st.session_state["gala_df"]["Event"] == event) & (st.session_state["gala_df"]["Swimmer"] == r["Swimmer"]) & (st.session_state["gala_df"]["Heat"].astype(str) == str(r["Heat"]))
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
                    if tm_changes: st.session_state['redraw_counter'] += 1; st.rerun()