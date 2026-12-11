import subprocess


DAEMONS = ("libvirtd", "virtqemud")
UNITS = tuple(daemon + suffix for daemon in DAEMONS for suffix in (".service", ".socket"))


def libvirt_daemon_status():
    try:
        result = subprocess.run(
            ["systemctl", "show", "--property=ActiveState,UnitFileState", *UNITS],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, universal_newlines=True,
        )
    except OSError:
        result = None

    if result is not None:
        properties = result.stdout.splitlines()
        if "ActiveState=active" in properties:
            return "active"
        if "UnitFileState=enabled" in properties or "UnitFileState=enabled-runtime" in properties:
            return "enabled"
        if result.returncode == 0:
            return "inactive"

    try:
        result = subprocess.run(
            ["ps", "-A", "-o", "comm="],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, universal_newlines=True,
        )
    except OSError:
        return "inactive"

    if result.returncode == 0 and any(process.strip() in DAEMONS for process in result.stdout.splitlines()):
        return "active"
    return "inactive"
