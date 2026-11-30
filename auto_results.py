"""Scheduled job: keep a gala room's official placements (and any blank times) up to date from the results site.

Runs from GitHub Actions (.github/workflows/auto-results.yml) with no app open. It reuses the app's own functions: they are lifted out of
Swim-Gala-App.app.py so there is one copy of the results reader and the name matching.

Environment:
  SUPABASE_URL, SUPABASE_KEY   same values as the app's secrets
  ROOM_PINS                    optional. Empty = the newest room that has a results link (so nothing to set up each gala).
                               A PIN (or several, comma separated) = those rooms instead. "off" = do nothing.
  GALA_URL                     optional: the results link; otherwise the link saved in the room is used
  CLUB_KEYWORD                 optional: otherwise the room's saved club is used
  FILL_ONLY                    default 1: only fill times that are blank and never replace a time a coach logged. 0 = same as the app button.
"""
import ast, os, re, sys
from collections import defaultdict

APP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "Swim-Gala-App.app.py")
NEEDED = ["scrape_results_pages", "match_placements", "plan_official_times"]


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
    print(f"[{pin}] read {len(found)} placings / {len(official)} times from {url} (club '{club}'): "
          f"{n_badges} placements updated, {len(chosen)} times written" + (f", {skipped} coach-logged times left alone" if skipped else ""))


def main():
    pins = [p.strip() for p in os.environ.get("ROOM_PINS", "").split(",") if p.strip()]
    if [p.lower() for p in pins] == ["off"]:
        print("ROOM_PINS is 'off': nothing to do."); return 0
    from supabase import create_client
    sb = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_KEY"])
    if not pins:
        # No PIN given: the newest room (highest row id) that has a results link saved
        try:
            r = sb.table("live_gala_data").select("room_pin,gala_url,id").neq("gala_url", "").order("id", desc=True).limit(1).execute().data
        except Exception as e:
            print(f"Could not look up the newest room: {e}"); return 1
        if not r or not r[0].get("gala_url"):
            print("No room with a results link was found: nothing to do."); return 0
        pins = [str(r[0]["room_pin"])]
        print(f"No ROOM_PINS set: using the newest room with a results link, {pins[0]}.")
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
