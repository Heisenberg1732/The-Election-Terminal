"""Install the every-two-days municipality data check with native Windows Task Scheduler.

No PowerShell execution policy changes, passwords or administrator run level.
"""
from __future__ import annotations

import csv
from datetime import datetime, timedelta
import io
import os
from pathlib import Path
import subprocess
import sys
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from ingestion.municipal_weekly_check import OLD_TASK_NAMES, SLOT_ANCHOR, SLOT_DAYS, TASK_NAME  # noqa: E402
NS = "http://schemas.microsoft.com/windows/2004/02/mit/task"


def build_task_xml(root, identity, now):
    local = now.astimezone(ZoneInfo("America/New_York"))
    # The next 03:00 Eastern on the check's own two-day rhythm, so the trigger and the
    # checker's slot rule (check_slot) always agree.
    first = datetime.combine(SLOT_ANCHOR.date(), SLOT_ANCHOR.timetz()).replace(tzinfo=ZoneInfo("America/New_York"))
    steps = max(0, (local.date() - first.date()).days // SLOT_DAYS)
    first = (first + timedelta(days=steps * SLOT_DAYS)).replace(hour=3)
    while first <= local:
        first += timedelta(days=SLOT_DAYS)
    ET.register_namespace("", NS)
    task = ET.Element(f"{{{NS}}}Task", {"version": "1.4"})

    def node(parent, name, text=None, **attributes):
        element = ET.SubElement(parent, f"{{{NS}}}{name}", attributes)
        element.text = text
        return element

    registration = node(task, "RegistrationInfo")
    node(registration, "Description", "Every 2 days at 03:00 Eastern, look for new municipality results (primaries, generals, runoffs, ballot measures) "
         "in the nine states with county and municipality maps. Read-only election DB; writes a review queue, no AI credits.")
    triggers = node(task, "Triggers")
    every_two_days = node(triggers, "CalendarTrigger")
    # Floating local boundary follows Windows Eastern daylight saving time.
    node(every_two_days, "StartBoundary", first.replace(tzinfo=None).isoformat())
    node(every_two_days, "Enabled", "true")
    node(node(every_two_days, "ScheduleByDay"), "DaysInterval", str(SLOT_DAYS))
    login = node(triggers, "LogonTrigger")
    node(login, "Enabled", "true")
    node(login, "UserId", identity)
    principal = node(node(task, "Principals"), "Principal", id="Owner")
    node(principal, "UserId", identity)
    node(principal, "LogonType", "InteractiveToken")
    node(principal, "RunLevel", "LeastPrivilege")
    settings = node(task, "Settings")
    for key, value in {"MultipleInstancesPolicy": "IgnoreNew", "DisallowStartIfOnBatteries": "false",
            "StopIfGoingOnBatteries": "false", "StartWhenAvailable": "true", "Enabled": "true",
            "Hidden": "true", "WakeToRun": "true", "ExecutionTimeLimit": "PT2H", "Priority": "7"}.items():
        node(settings, key, value)
    action = node(node(task, "Actions", Context="Owner"), "Exec")
    node(action, "Command", str(root / ".venv/Scripts/pythonw.exe"))
    node(action, "Arguments", "-B -m ingestion.municipal_weekly_check --scheduled")
    node(action, "WorkingDirectory", str(root))
    return ET.tostring(task, encoding="utf-16", xml_declaration=True)


def main():
    if os.name != "nt":
        raise RuntimeError("This installer is for Windows Task Scheduler")
    import winreg
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\TimeZoneInformation") as key:
        zone = winreg.QueryValueEx(key, "TimeZoneKeyName")[0]
    if zone != "Eastern Standard Time":
        raise RuntimeError("Windows must remain set to Eastern Time for this 03:00 schedule")
    if not (ROOT / ".venv/Scripts/pythonw.exe").is_file():
        raise RuntimeError("Project Python windowless executable not found")
    identity_csv = subprocess.run(["whoami.exe", "/user", "/fo", "csv", "/nh"],
        check=True, capture_output=True, text=True).stdout
    username, sid = next(csv.reader(io.StringIO(identity_csv.strip())))
    if "sandbox" in username.lower() or not sid.startswith("S-1-"):
        raise RuntimeError("Refusing to register under an unverified/sandbox account")
    output = ROOT / "output/municipal_weekly_check"
    output.mkdir(parents=True, exist_ok=True)
    xml = output / "scheduled_task.xml"
    xml.write_bytes(build_task_xml(ROOT, sid, datetime.now(ZoneInfo("America/New_York"))))
    for old_name in OLD_TASK_NAMES:  # the weekly task this one replaces
        subprocess.run(["schtasks.exe", "/Delete", "/TN", old_name, "/F"], capture_output=True, text=True)
    registered = subprocess.run(["schtasks.exe", "/Create", "/TN", TASK_NAME, "/XML", str(xml), "/F"],
                               check=True, capture_output=True, text=True)
    print(registered.stdout.strip())
    print(f"Task owner: {username}; every 2 days at 03:00 Eastern; daylight-saving-time aware")
    subprocess.run(["schtasks.exe", "/Query", "/TN", TASK_NAME, "/FO", "LIST"], check=True)


if __name__ == "__main__":
    main()
