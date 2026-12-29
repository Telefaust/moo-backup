"""Check the restore runtime before transmitting database credentials."""

import shlex
from tkinter import simpledialog, ttk


INSTALL_COMMANDS = {
    "apt-get install -y --no-remove python3",
    "dnf install -y python3", "dnf install -y python39",
    "yum install -y python3", "yum install -y python39",
    "zypper --non-interactive install python3",
    "apk add python3",
}


class InstallDialog(simpledialog.Dialog):
    def __init__(self, parent, host, distro, version, command, sudo, package="Python"):
        self.package = package
        requirement = "Python 3.8+" if package == "Python" else "rsync"
        self.details = (f"{host} — {distro}\n{requirement} required. Detected: {version}.\n\n"
                        f"Install from configured system repositories?\n"
                        f"{'sudo ' if sudo else ''}{command}")
        self.sudo = sudo
        super().__init__(parent, f"Restore — {package} required")

    def body(self, master):
        ttk.Label(master, text=self.details, wraplength=480).pack(anchor="w", padx=12, pady=10)
        if self.sudo:
            ttk.Label(master, text="sudo password (leave blank for passwordless sudo):").pack(anchor="w", padx=12)
            self.password = ttk.Entry(master, show="*", width=40)
            self.password.pack(fill="x", padx=12, pady=6)
            return self.password

    def buttonbox(self):
        buttons = ttk.Frame(self)
        buttons.pack(pady=10)
        ttk.Button(buttons, text=f"Install {self.package}", command=self.ok).pack(side="left", padx=6)
        ttk.Button(buttons, text="Cancel restore", command=self.cancel).pack(side="left", padx=6)
        self.bind("<Escape>", self.cancel)

    def apply(self):
        self.result = self.password.get() if self.sudo else ""


def ensure_python(ssh, executable, log, confirm):
    return ensure_dependency(ssh, executable, log, confirm, "Python")


def ensure_dependency(ssh, executable, log, confirm, package):
    python = package == "Python"
    required = "Python 3.8+" if python else "rsync"
    allowed = INSTALL_COMMANDS if python else {c.rsplit(" ", 1)[0] + " rsync" for c in INSTALL_COMMANDS}
    probe = "bash -lc " + shlex.quote(executable + " --check-" + package.lower())
    lines = []
    status = ssh.exec_without_pty(probe, lines.append)
    if status == 0:
        for line in lines:
            log(line)
        return True
    marker = next((line for line in lines if line.startswith("@" + package.upper() + "|")), "")
    for line in lines:
        if line != marker:
            log(line)
    if status != (7 if python else 8) or marker.count("|") < 4:
        raise RuntimeError(f"{package} check failed. Check the restore path and update scripts via Deploy scripts.")
    _, version, access, command, distro = marker.split("|", 4)
    if command not in allowed:
        raise RuntimeError(f"Unsupported package manager. Install {required} manually.")
    if access not in ("sudo", "root"):
        raise RuntimeError(f"Installing {package} requires root or sudo. Restore cancelled.")
    password = confirm(distro, version, command, access == "sudo")
    if password is None:
        log(f"Restore cancelled. {package} installation skipped.")
        return False
    payload = b""
    if access == "sudo":
        if password:
            command = "sudo -S -p '' -- " + command
            payload = password.encode("utf-8") + b"\n"
        else:
            command = "sudo -n -- " + command
    log(f"Installing {package}: " + command)
    if ssh.exec_without_pty(command, log, payload):
        raise RuntimeError(f"{package} installation failed. Check privileges and package manager output in the log.")
    if ssh.exec_without_pty(probe, log):
        raise RuntimeError(f"{required} is still unavailable after installation. Restore cancelled.")
    return True
