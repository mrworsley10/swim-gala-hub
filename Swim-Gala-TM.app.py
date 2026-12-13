"""Team manager app entry point.

Streamlit Cloud will not deploy the same file twice, so this small file runs the Swim Gala Hub code under its own name.
Deploy it as a second app with this as the main file and the secret APP_MODE = "tm" (plus the same SUPABASE_URL and SUPABASE_KEY as the hub).
All the screens live in Swim-Gala-App.app.py, so there is only one copy of the code to maintain.
"""
import os

_HUB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "Swim-Gala-App.app.py")
with open(_HUB, encoding="utf-8") as _f:
    _SRC = _f.read()
exec(compile(_SRC, _HUB, "exec"), globals())
