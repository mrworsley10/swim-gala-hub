"""Scheduled job: keep a gala room's official placements (and any blank times) up to date from the results site.

Runs from GitHub Actions (.github/workflows/auto-results.yml) with no app open. It reuses the app's own functions: they are lifted out of
Swim-Gala-App.app.py so there is one copy of the results reader and the name matching.

Environment:
  SUPABASE_URL, SUPABASE_KEY   same values as the app's secrets
  ROOM_PINS                    optional extra room PIN(s), comma separated, updated whatever their tick-box says. "off" = stop everything.
  Rooms with the "Keep official results up to date automatically" tick-box on (gala_settings.auto_results_until in the future) are always updated.
  GALA_URL                     optional: the results link; otherwise the link saved in the room is used
  CLUB_KEYWORD                 optional: otherwise the room's saved club is used
  FILL_ONLY                    default 1: only fill times that are blank and never replace a time a coach logged. 0 = same as the app button.
"""
import ast, os, re, sys
from collections import defaultdict

APP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "Swim-Gala-App.app.py")
NEEDED = ["scrape_results_pages", "match_placements", "plan_official_times", "plan_guide_results"]


def load_app_functions():
    """Execute only the app functions this job needs (and what they call), skipping every Streamlit screen line."""
    src = open(APP, encoding="utf-8").read().replace("\r\n", "\n")
    tree = ast.parse(src)
    defs, imports = {}, []
    for n in tree.body:
        if isinstance(n, (ast.Import, ast.ImportFrom)): imports.append(n)
        elif isinstance(n, (ast.FunctionDef, ast.ClassDef)): defs[n.name] = n
        elif isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name): defs[n.targets[0].id] = n
    keep, todo = set(), list(NEEDED)
    while todo:
        name = todo.pop()
        if name in keep or name not in defs: continue
        keep.add(name)
        for sub in ast.walk(defs[name]):
            if isinstance(sub, ast.Name) and sub.id in defs and sub.id not in keep: todo.append(sub.id)
    ns = {}
    safe_imports = [i for i in imports if not any(a.name.split(".")[0] in ("streamlit", "supabase", "pdfplumber") for a in (i.names if isinstance(i, ast.Import) else [ast.alias(name=i.module or "")]))]
    exec(compile(ast.Module(body=safe_imports, type_ignores=[]), APP, "exec"), ns)
    ordered = [defs[n] for n in sorted(keep, key=lambda k: defs[k].lineno)]
    exec(compile(ast.Module(body=ordered, type_ignores=[]), APP, "exec"), ns)
    return ns


def run_room(sb, fn, pin, url_env, club_env, fill_only):
    rows = sb.table("live_gala_data").select("id,swimmer,event,official_placement,achieved_time,coach_notes,gala_url").eq("room_pin", pin).execute().data or []
    if not rows:
        print(f"[{pin}] no rows in this room"); return
    url = url_env or next((str(r.get("gala_url")).strip() for r in rows if str(r.get("gala_url") or "").strip()), "")
    if not url:
        print(f"[{pin}] no results link saved in the room and GALA_URL not set"); return
    club = club_env
    if not club:
        try:
            g = sb.table("gala_settings").select("club_keyword").eq("room_pin", pin).execute().data
            club = (g[0].get("club_keyword") or "").strip() if g else ""
        except Exception: club = ""
    found, official = fn["scrape_results_pages"](url, club)
    matched, to_update = fn["match_placements"](rows, found)
    n_badges = sum(len(ids) for ids in to_update.values())
    for badge, ids in to_update.items():
        sb.table("live_gala_data").update({"official_placement": badge}).in_("id", ids).execute()
    updates, summary = fn["plan_official_times"](rows, official)
    chosen = [u for u in updates if (u[2] is None or not fill_only)]
    by_value = defaultdict(list)
    for _id, new, _n in chosen: by_value[new].append(_id)
    for new, ids in by_value.items():
        sb.table("live_gala_data").update({"achieved_time": new}).in_("id", ids).execute()
    for _id, _new, notes in chosen:
        if notes is not None: sb.table("live_gala_data").update({"coach_notes": notes}).eq("id", _id).execute()
    skipped = len(updates) - len(chosen)
    try:   # the parents' race guide (every club), if one is published for this room
        guide, start = [], 0
        while True:
            g = sb.table("race_guide").select("id,event_no,event,swimmer,result_time,placing").eq("room_pin", pin).order("id").range(start, start + 999).execute().data or []
            guide.extend(g)
            if len(g) < 1000: break
            start += 1000
        if guide:
            f2, o2 = (found, official) if not club else fn["scrape_results_pages"](url, "")
            changes, gm, cur = fn["plan_guide_results"](guide, f2, o2)
            for i in range(0, len(changes), 200):
                sb.table("race_guide").upsert([dict(c, room_pin=pin) for c in changes[i:i+200]], on_conflict="id").execute()
            if cur is not None:
                try: sb.table("gala_settings").update({"current_event": int(cur)}).eq("room_pin", pin).execute()
                except Exception: pass
            print(f"[{pin}] race guide: {gm} results matched, {len(changes)} guide swims updated" + (f", racing now = event {cur}" if cur is not None else ""))
    except Exception as e: print(f"[{pin}] race guide results failed: {e}")
    print(f"[{pin}] read {len(found)} placings / {len(official)} times from {url} (club '{club}'): "
          f"{n_badges} placements updated, {len(chosen)} times written" + (f", {skipped} coach-logged times left alone" if skipped else ""))


def main():
    pins = [p.strip() for p in os.environ.get("ROOM_PINS", "").split(",") if p.strip()]
    if [p.lower() for p in pins] == ["off"]:
        print("ROOM_PINS is 'off': nothing to do."); return 0
    from supabase import create_client
    from datetime import datetime, timezone
    sb = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_KEY"])
    try:
        opted = sb.table("gala_settings").select("room_pin").gt("auto_results_until", datetime.now(timezone.utc).isoformat()).execute().data or []
    except Exception as e:
        print(f"Could not read which rooms have automatic updates on: {e}"); opted = []
    pins = list(dict.fromkeys(pins + [str(r["room_pin"]) for r in opted]))
    if not pins:
        print("No room has automatic results switched on: nothing to do."); return 0
    print(f"Updating {len(pins)} room(s): {', '.join(pins)}")
    fn = load_app_functions()
    fill_only = os.environ.get("FILL_ONLY", "1").strip() != "0"
    bad = 0
    for pin in pins:
        try: run_room(sb, fn, pin, os.environ.get("GALA_URL", "").strip(), os.environ.get("CLUB_KEYWORD", "").strip(), fill_only)
        except Exception as e:
            bad += 1; print(f"[{pin}] failed: {e}")
    return 1 if bad == len(pins) else 0


if __name__ == "__main__":
    sys.exit(main())
