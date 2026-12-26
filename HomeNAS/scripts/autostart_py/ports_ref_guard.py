"""HomeNAS autostart guard: keep the "Ports & dashboards on this PC" panel installed.

Runs at hub start (scripts/autostart_py/) and re-applies scripts/homenas_ports_ref.py
if a HomeNAS update replaced hub/web/index.html. Does nothing when already installed.
"""
import runpy
import sys
from pathlib import Path

home = Path(__file__).resolve().parents[2]
patcher = home / "scripts" / "homenas_ports_ref.py"
if patcher.is_file():
    sys.argv = [str(patcher), "--root", str(home), "--quiet"]
    runpy.run_path(str(patcher), run_name="__main__")
