"""What the daily report needs from Windows: the router's hardware
address, a notification, and the schedule.

Run: python -m netdash.windows install   (or remove)
"""
from __future__ import annotations

import ctypes
import json
import os
import socket
import subprocess
import sys
import webbrowser
from pathlib import Path
from typing import Optional

from .config import DATA_DIR, ROOT, load_config

TASK = "Home network daily report"

# Windows shows a notification only for an app it knows. This is the
# name it gives its own PowerShell.
TOAST = r"""
$ErrorActionPreference = 'Stop'
$app = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe'
[void][Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]
[void][Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom, ContentType = WindowsRuntime]
$xml = New-Object Windows.Data.Xml.Dom.XmlDocument
$xml.LoadXml('<toast activationType="protocol"><visual><binding template="ToastGeneric"><text/><text/></binding></visual></toast>')
$xml.DocumentElement.SetAttribute('launch', $env:NETDASH_PAGE)
$lines = $xml.GetElementsByTagName('text')
$lines.Item(0).InnerText = $env:NETDASH_TITLE
$lines.Item(1).InnerText = $env:NETDASH_TEXT
$notifier = [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($app)
# Empty until the first notification, so only a clear "Disabled..." counts.
if ("$($notifier.Setting)" -like 'Disabled*') { throw "Notifications are off: $($notifier.Setting)" }
$notifier.Show((New-Object Windows.UI.Notifications.ToastNotification $xml))
"""

INSTALL = r"""
$ErrorActionPreference = 'Stop'
$action = New-ScheduledTaskAction -Execute $env:NETDASH_PYTHON -Argument '-m netdash.daily' -WorkingDirectory $env:NETDASH_ROOT
$trigger = New-ScheduledTaskTrigger -Daily -At '11:00'
$trigger.Repetition = (New-ScheduledTaskTrigger -Once -At '11:00' -RepetitionInterval (New-TimeSpan -Minutes 5) -RepetitionDuration (New-TimeSpan -Minutes 59)).Repetition
$trigger.Repetition.StopAtDurationEnd = $false
# Without an offset, 11:00 follows the clock on the wall. PowerShell
# writes one, which would move the hour when the clocks change.
$trigger.StartBoundary = ([datetime]'11:00').ToString('s')
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 30)
$user = New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
[void](Register-ScheduledTask -TaskName $env:NETDASH_TASK -Action $action -Trigger $trigger -Settings $settings -Principal $user -Force)
"""

REMOVE = r"""
$ErrorActionPreference = 'Stop'
if (Get-ScheduledTask -TaskName $env:NETDASH_TASK -ErrorAction SilentlyContinue) {
    Unregister-ScheduledTask -TaskName $env:NETDASH_TASK -Confirm:$false
}
"""


def _powershell(script: str, **values) -> None:
    """Values travel as environment variables, never inside the script."""
    done = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
        env={**os.environ, **{"NETDASH_" + key.upper(): str(value) for key, value in values.items()}},
        stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if done.returncode:
        raise OSError(done.stderr.strip() or "PowerShell stopped with code %d" % done.returncode)


def hardware_address(host: str) -> Optional[str]:
    """The hardware address of the device that answers at this address on
    the local network, or None. It asks who is there and sends nothing
    else."""
    try:
        target = int.from_bytes(socket.inet_aton(socket.gethostbyname(host)), "little")
    except OSError:
        return None
    answer = ctypes.create_string_buffer(8)
    size = ctypes.c_ulong(len(answer))
    failed = ctypes.windll.iphlpapi.SendARP(
        ctypes.c_ulong(target), ctypes.c_ulong(0), answer, ctypes.byref(size))
    if failed or size.value != 6:
        return None
    return ":".join("%02x" % byte for byte in answer.raw[:6])


def notify(title: str, text: str, page: Path) -> None:
    """A notification that opens the page on a click. If Windows cannot
    show one, a plain question with the same words takes its place."""
    try:
        _powershell(TOAST, title=title, text=text, page=page.resolve().as_uri())
    except (OSError, subprocess.SubprocessError):
        yes_no, on_top, yes = 0x4, 0x40000, 6
        if ctypes.windll.user32.MessageBoxW(None, text + "\n\nOpen it now?", title,
                                            yes_no | on_top) == yes:
            webbrowser.open(page.resolve().as_uri())


def install() -> int:
    from .daily import router_host
    host = router_host(load_config()["router"])
    if input("Is this computer on your home network now? (y/n) ").strip().lower() != "y":
        print("Nothing was installed. Run this again at home.")
        return 1
    home = hardware_address(host)
    if home is None:
        print("The router did not answer at %s. Nothing was installed." % host)
        return 1
    DATA_DIR.mkdir(exist_ok=True)
    (DATA_DIR / "daily.json").write_text(json.dumps({"home": home}), encoding="utf-8")
    _powershell(INSTALL, python=Path(sys.executable).with_name("pythonw.exe"), root=ROOT, task=TASK)
    print("Installed. The report runs between 11:00 and 12:00, on this network only.")
    return 0


def remove() -> int:
    _powershell(REMOVE, task=TASK)
    (DATA_DIR / "daily.json").unlink(missing_ok=True)
    print("Removed. The history and the dashboard stay as they are.")
    return 0


if __name__ == "__main__":
    commands = {"install": install, "remove": remove}
    if len(sys.argv) != 2 or sys.argv[1] not in commands:
        sys.exit("Use: python -m netdash.windows install   (or remove)")
    sys.exit(commands[sys.argv[1]]())
