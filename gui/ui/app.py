"""Tkinter GUI for Moodle backup management."""

from __future__ import annotations

import json
import shlex
import re
import sys
import threading
from datetime import datetime, timezone
import tkinter as tk
from tkinter import messagebox, scrolledtext, ttk

from gui.config import BackuperConfig, PROJECT_ROOT
from gui.profiles import ProfileStore
from gui.restore_python import InstallDialog, ensure_dependency
from gui.ssh_client import SSHClient
from gui.version import get_version
from restore.restore_components import AVAILABLE, FILES, LABELS
from gui.ui.settings_dialog import SettingsDialog


DB_FIELDS = ("host", "name", "user", "password")
MOODLE_COMPONENTS = {"database", "moodlecode", "moodledata"}
SSLPROXY_MODES = ("auto", "local", "archive", "direct", "tls")
REVERSEPROXY_MODES = ("auto", "on", "off")


class RestoreDialog(tk.Toplevel):
    def __init__(
        self,
        parent: tk.Misc,
        default_webroot: str,
        default_dataroot: str,
        inventory: dict[str, str],
        previous: dict | None = None,
    ) -> None:
        super().__init__(parent)
        self.title("Restore — credentials")
        self.resizable(False, False)
        self.result: dict | None = None

        frame = ttk.Frame(self, padding=12)
        frame.grid(row=0, column=0, sticky="nsew")

        previous = previous or {}
        has_extra = any(k.startswith("extra") for k in inventory)
        rows = [
            ("Restore user (SSH login):", "login", ""),
            ("Password:", "password", ""),
            ("Webroot:", "webroot", default_webroot),
            ("Moodledata:", "dataroot", default_dataroot),
        ]
        if has_extra:
            rows.extend([("Extra code (blank = original):", "extra_code", ""),
                         ("Extra data (blank = original):", "extra_data", "")])
        self.vars: dict[str, tk.StringVar] = {}
        for i, (label, key, default) in enumerate(rows):
            ttk.Label(frame, text=label).grid(row=i, column=0, sticky="w", pady=4)
            var = tk.StringVar(value=previous.get(key, default))
            show = "*" if key == "password" else None
            entry = ttk.Entry(frame, textvariable=var, width=40, show=show)
            entry.grid(row=i, column=1, sticky="ew", pady=4, padx=(8, 0))
            self.vars[key] = var

        db = ttk.LabelFrame(frame, text="Database overrides (blank = automatic)", padding=6)
        db.grid(row=len(rows), column=0, columnspan=2, sticky="ew", pady=6)
        for column, title in enumerate(("Moodle", "Extra") if has_extra else ("Moodle",), 1):
            ttk.Label(db, text=title).grid(row=0, column=column)
            for row, field in enumerate(DB_FIELDS, 1):
                if column == 1:
                    ttk.Label(db, text=field.title()).grid(row=row, column=0, sticky="w")
                key = title.lower() + "_" + field
                var = tk.StringVar(value=previous.get(key, ""))
                self.vars[key] = var
                ttk.Entry(db, textvariable=var, width=23, show="*" if field == "password" else "").grid(
                    row=row, column=column, padx=4, pady=2)
        what = ttk.LabelFrame(frame, text="Restore components", padding=10)
        what.grid(row=0, column=2, rowspan=len(rows) + 1, sticky="nsew", padx=(12, 0))
        self.components = {}
        for i, (key, status) in enumerate(inventory.items()):
            available = status == AVAILABLE
            var = tk.BooleanVar(value=available and key in previous.get("components", inventory))
            self.components[key] = var
            option = ttk.Checkbutton(what, text=LABELS[key], variable=var, command=self._selection_changed)
            option.grid(row=i * 2, column=0, sticky="w", pady=(3, 0))
            if not available:
                option.state(["disabled"])
            ttk.Label(what, text=f"{FILES[key]} — {status}",
                      foreground="#257044" if available else "#a33020").grid(
                          row=i * 2 + 1, column=0, sticky="w", padx=(20, 0), pady=(0, 4))
        if not any(status == AVAILABLE for status in inventory.values()):
            ttk.Label(what, text="No components available for restore.").grid(sticky="w", pady=6)

        access = ttk.LabelFrame(frame, text="Moodle access", padding=6)
        access.grid(row=len(rows) + 1, column=0, columnspan=3, sticky="ew", pady=6)
        access.columnconfigure(1, weight=1)
        self.vars["new_url"] = tk.StringVar(value=previous.get("new_url", ""))
        ttk.Label(access, text="New site URL (optional):").grid(row=0, column=0, sticky="w")
        self.new_url = ttk.Entry(access, textvariable=self.vars["new_url"])
        self.new_url.grid(row=0, column=1, sticky="ew", padx=(8, 0), pady=2)
        self.proxy_fields = []
        for row, (key, modes) in enumerate(
            (("sslproxy", SSLPROXY_MODES), ("reverseproxy", REVERSEPROXY_MODES)), 1
        ):
            self.vars[key] = tk.StringVar(value=previous.get(key, "auto"))
            ttk.Label(access, text=f"{key}:").grid(row=row, column=0, sticky="w")
            field = ttk.Combobox(access, textvariable=self.vars[key], values=modes, width=14)
            field.grid(row=row, column=1, sticky="w", padx=(8, 0), pady=2)
            self.proxy_fields.append(field)

        self.keep = tk.BooleanVar(value=previous.get("keep", False))
        ttk.Checkbutton(frame, text="Keep previous state (files and databases)",
                        variable=self.keep).grid(row=len(rows) + 2, columnspan=3, sticky="w")
        btn_frame = ttk.Frame(frame)
        btn_frame.grid(row=len(rows) + 3, column=0, columnspan=3, pady=(12, 0))
        ttk.Button(btn_frame, text="Cancel", command=self.destroy).pack(side=tk.LEFT, padx=4)
        self.run_button = ttk.Button(btn_frame, text="Run restore", command=self._ok)
        self.run_button.pack(side=tk.LEFT, padx=4)
        self._selection_changed()

        self.transient(parent)
        self.grab_set()
        self.wait_window()

    def _selection_changed(self) -> None:
        selected = {key for key, var in self.components.items() if var.get()}
        self.run_button.configure(state="normal" if selected else "disabled")
        self.new_url.configure(state="normal" if MOODLE_COMPONENTS <= selected else "disabled")
        for field in self.proxy_fields:
            field.configure(state="readonly" if "moodlecode" in selected else "disabled")

    def _ok(self) -> None:
        selected = [k for k, v in self.components.items() if v.get()]
        if not selected:
            return
        if ("database" in selected) != ("moodlecode" in selected):
            if not messagebox.askokcancel(
                "Restore",
                "Restoring Moodle code or its database separately can leave incompatible versions. "
                "Save the previous state for rollback. Moodle caches will be purged.\n\nContinue?",
                parent=self,
            ):
                return
        login = self.vars["login"].get().strip()
        password = self.vars["password"].get()
        if not login or not password:
            messagebox.showerror("Error", "Login and password are required", parent=self)
            return
        self.result = {k: v.get() if k.endswith("password") else v.get().strip() for k, v in self.vars.items()}
        self.result["keep"] = self.keep.get()
        self.result["components"] = selected
        self.destroy()


class UrlSettingsDialog(tk.Toplevel):
    def __init__(self, parent: tk.Misc, settings: list[dict], urls: tuple[str, str]) -> None:
        super().__init__(parent)
        self.title("Moodle URL settings")
        self.result = ""
        self.geometry("660x420")
        self.minsize(480, 300)
        self.protocol("WM_DELETE_WINDOW", self.destroy)

        frame = ttk.Frame(self, padding=12)
        frame.pack(fill=tk.BOTH, expand=True)
        ttk.Label(frame, text=f"Database imported. Select settings to update.\nFrom {urls[0]}\nTo {urls[1]}",
                  wraplength=440).pack(anchor="w", pady=(0, 8))
        area = ttk.Frame(frame)
        area.pack(fill=tk.BOTH, expand=True)
        canvas = tk.Canvas(area, highlightthickness=0)
        scrollbar = ttk.Scrollbar(area, orient=tk.VERTICAL, command=canvas.yview)
        canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        content = ttk.Frame(canvas)
        content_id = canvas.create_window((0, 0), window=content, anchor="nw")
        content.bind("<Configure>", lambda _: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda event: canvas.itemconfigure(content_id, width=event.width))

        self.choices: dict[int, tk.BooleanVar] = {}
        for setting in settings:
            plugin = setting["plugin"] or "core"
            label = f"{plugin} / {setting['name']} ({setting['count']})"
            safe = setting["safe"]
            if safe:
                var = tk.BooleanVar(value=False)
                self.choices[setting["id"]] = var
                option = ttk.Checkbutton(content, text=label, variable=var)
            else:
                option = ttk.Checkbutton(content, text=label + " — manual review", state="disabled")
            option.pack(anchor="w")

        buttons = ttk.Frame(frame)
        buttons.pack(fill=tk.X, pady=(8, 0))
        ttk.Button(buttons, text="Select all safe", command=lambda: self._select(True)).pack(side=tk.LEFT)
        ttk.Button(buttons, text="Select none", command=lambda: self._select(False)).pack(side=tk.LEFT, padx=4)
        ttk.Button(buttons, text="Apply selection", command=self._apply).pack(side=tk.RIGHT)
        ttk.Button(buttons, text="Skip", command=self.destroy).pack(side=tk.RIGHT, padx=4)
        self.transient(parent)
        self.grab_set()
        self.wait_window()

    def _select(self, selected: bool) -> None:
        for var in self.choices.values():
            var.set(selected)

    def _apply(self) -> None:
        self.result = ",".join(str(key) for key, var in self.choices.items() if var.get())
        self.destroy()


class SslProxyDialog(tk.Toplevel):
    def __init__(self, parent: tk.Misc) -> None:
        super().__init__(parent)
        self.title("Moodle HTTPS configuration")
        self.result = ""
        frame = ttk.Frame(self, padding=12)
        frame.pack()
        ttk.Label(frame, wraplength=420,
                  text="Choose where HTTPS terminates for the restored Moodle site.").pack(anchor="w")
        buttons = ttk.Frame(frame)
        buttons.pack(pady=(12, 0))
        ttk.Button(buttons, text="Direct HTTPS", command=lambda: self._choose("direct")).pack(side=tk.LEFT)
        ttk.Button(buttons, text="TLS at proxy", command=lambda: self._choose("tls")).pack(side=tk.LEFT, padx=4)
        ttk.Button(buttons, text="Cancel", command=self.destroy).pack(side=tk.LEFT)
        self.transient(parent)
        self.grab_set()
        self.wait_window()

    def _choose(self, mode: str) -> None:
        self.result = mode
        self.destroy()


class BackuperApp(tk.Tk):
    def __init__(self, config: BackuperConfig, store: ProfileStore) -> None:
        super().__init__()
        self.config_data = config
        self.store = store
        self.ssh: SSHClient | None = None
        self._busy = False
        self._last_progress_pct = -1
        self._profile_ids: list[str] = []
        self._switching_profile = False
        self._backup_dir: str | None = None
        self._quiz_error = ""
        self._quiz_poll_after: str | None = None
        self._backup_waiting_quiz = False

        self.title(f"Moo-backup v{get_version()} — Moodle Backup Manager")
        self.geometry("960x680")
        self.minsize(800, 560)

        self._build_ui()
        self._refresh_local()
        self.after(200, self._auto_connect)

    def _build_ui(self) -> None:
        self.status_var = tk.StringVar(value="Disconnected")
        self.info_var = tk.StringVar()
        status_bar = ttk.Frame(self, padding=(8, 4))
        ttk.Label(status_bar, textvariable=self.info_var, font=("", 8)).pack(
            side=tk.LEFT, fill=tk.X, expand=True
        )
        ttk.Label(status_bar, textvariable=self.status_var, font=("", 9)).pack(side=tk.RIGHT)
        status_bar.pack(side=tk.BOTTOM, fill=tk.X)
        ttk.Separator(self, orient=tk.HORIZONTAL).pack(side=tk.BOTTOM, fill=tk.X)

        conn_bar = ttk.Frame(self, padding=8)
        conn_bar.pack(fill=tk.X)

        ttk.Label(conn_bar, text="Connection:").pack(side=tk.LEFT, padx=(0, 4))
        self.profile_var = tk.StringVar()
        self.profile_combo = ttk.Combobox(
            conn_bar, textvariable=self.profile_var, state="readonly", width=28
        )
        self.profile_combo.pack(side=tk.LEFT, padx=(0, 4))
        self.profile_combo.bind("<<ComboboxSelected>>", self._on_profile_selected)

        self.conn_ok_label = tk.Label(
            conn_bar, text="✓", fg="#1a8f1a", font=("Segoe UI Symbol", 12, "bold")
        )
        # packed when connected

        ttk.Button(conn_bar, text="Connections…", command=self._open_settings).pack(
            side=tk.LEFT, padx=(4, 4)
        )
        ttk.Button(conn_bar, text="Connect", command=self._connect).pack(side=tk.LEFT)
        ttk.Button(conn_bar, text="Check site markers…", command=self._check_markers).pack(side=tk.LEFT, padx=8)

        self._reload_profile_combo()

        host_info_bar = ttk.Frame(self, padding=(8, 0))
        host_info_bar.pack(fill=tk.X)
        self.host_info_var = tk.StringVar(value="")
        ttk.Label(
            host_info_bar,
            textvariable=self.host_info_var,
            font=("", 9),
            wraplength=900,
        ).pack(anchor=tk.W)

        backup_bar = ttk.Frame(self, padding=(8, 4))
        backup_bar.pack(fill=tk.X)
        self.full_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(backup_bar, text="Full moodledata (--full)", variable=self.full_var).pack(
            side=tk.LEFT
        )
        self.simulate_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            backup_bar,
            text="Simulate backup (--simulate)",
            variable=self.simulate_var,
            command=self._update_simulate_controls,
        ).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Label(backup_bar, text="Delay (s):").pack(side=tk.LEFT, padx=(8, 0))
        self.simulate_seconds_var = tk.StringVar(value="5")
        self.simulate_seconds_spin = ttk.Spinbox(
            backup_bar,
            from_=1,
            to=86400,
            width=6,
            textvariable=self.simulate_seconds_var,
            state=tk.DISABLED,
        )
        self.simulate_seconds_spin.pack(side=tk.LEFT)
        ttk.Button(backup_bar, text="Run Backup", command=self._run_backup).pack(side=tk.LEFT, padx=8)
        self.force_backup_btn = ttk.Button(
            backup_bar, text="Force backup", command=self._force_backup, state=tk.DISABLED
        )
        self.force_backup_btn.pack(side=tk.LEFT, padx=4)
        self.cancel_backup_btn = ttk.Button(
            backup_bar, text="Cancel backup", command=self._cancel_backup, state=tk.DISABLED
        )
        self.cancel_backup_btn.pack(side=tk.LEFT, padx=4)
        ttk.Button(backup_bar, text="Restore", command=self._run_restore).pack(side=tk.LEFT, padx=4)
        ttk.Button(backup_bar, text="Deploy scripts", command=self._deploy).pack(side=tk.LEFT, padx=4)

        lists = ttk.Frame(self, padding=8)
        lists.pack(fill=tk.BOTH, expand=True)

        remote_frame = ttk.LabelFrame(lists, text="Remote backups (host)")
        remote_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 4))
        self.remote_list = tk.Listbox(remote_frame, exportselection=False)
        self.remote_list.pack(fill=tk.BOTH, expand=True, padx=4, pady=4)
        rf_btns = ttk.Frame(remote_frame)
        rf_btns.pack(fill=tk.X, padx=4, pady=(0, 4))
        ttk.Button(rf_btns, text="Refresh", command=self._refresh_remote).pack(side=tk.LEFT, padx=2)
        ttk.Button(rf_btns, text="Download", command=self._download).pack(side=tk.LEFT, padx=2)
        ttk.Button(rf_btns, text="Delete", command=self._delete_remote).pack(side=tk.LEFT, padx=2)
        ttk.Button(rf_btns, text="View log", command=lambda: self._view_log(remote=True)).pack(side=tk.LEFT, padx=2)

        local_frame = ttk.LabelFrame(lists, text="Local backups (Windows)")
        local_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(4, 0))
        self.local_list = tk.Listbox(local_frame, exportselection=False)
        self.local_list.pack(fill=tk.BOTH, expand=True, padx=4, pady=4)
        lf_btns = ttk.Frame(local_frame)
        lf_btns.pack(fill=tk.X, padx=4, pady=(0, 4))
        ttk.Button(lf_btns, text="Refresh", command=self._refresh_local).pack(side=tk.LEFT, padx=2)
        ttk.Button(lf_btns, text="Upload", command=self._upload).pack(side=tk.LEFT, padx=2)
        ttk.Button(lf_btns, text="Delete", command=self._delete_local).pack(side=tk.LEFT, padx=2)
        ttk.Button(lf_btns, text="View log", command=lambda: self._view_log(remote=False)).pack(side=tk.LEFT, padx=2)

        progress_frame = ttk.Frame(self, padding=(8, 0))
        progress_frame.pack(fill=tk.X, padx=8)
        self.progress_stage_var = tk.StringVar(value="")
        ttk.Label(progress_frame, textvariable=self.progress_stage_var).pack(anchor=tk.W)
        self.progress_var = tk.DoubleVar(value=0.0)
        self.progress_bar = ttk.Progressbar(
            progress_frame, variable=self.progress_var, maximum=100, mode="determinate"
        )
        self.progress_bar.pack(fill=tk.X, pady=(2, 0))

        quiz_frame = ttk.LabelFrame(self, text="Open quiz attempts (live)", padding=4)
        quiz_frame.pack(fill=tk.X, padx=8, pady=(4, 0))
        cols = ("user", "quiz", "course", "state", "left")
        self.quiz_tree = ttk.Treeview(quiz_frame, columns=cols, show="headings", height=4)
        self.quiz_tree.heading("user", text="User")
        self.quiz_tree.heading("quiz", text="Quiz")
        self.quiz_tree.heading("course", text="Course")
        self.quiz_tree.heading("state", text="State")
        self.quiz_tree.heading("left", text="Time left")
        self.quiz_tree.column("user", width=160, stretch=True)
        self.quiz_tree.column("quiz", width=180, stretch=True)
        self.quiz_tree.column("course", width=100, stretch=False)
        self.quiz_tree.column("state", width=80, stretch=False)
        self.quiz_tree.column("left", width=80, stretch=False)
        self.quiz_tree.pack(fill=tk.X, expand=False)

        log_frame = ttk.LabelFrame(self, text="Log", padding=4)
        log_frame.pack(fill=tk.BOTH, expand=False, padx=8, pady=(8, 4))
        self.log_text = scrolledtext.ScrolledText(log_frame, height=8, state=tk.DISABLED)
        self.log_text.pack(fill=tk.BOTH, expand=True)

        self._update_info_line()
        self._set_connection_disconnected()

    def _update_info_line(self) -> None:
        self.info_var.set(
            f"Profile: {self.config_data.profile_name} | Host: {self.config_data.host} | "
            f"Storage: {self.config_data.storage_path} | Local: {self.config_data.archive_path}"
        )

    @staticmethod
    def _parse_connection_info(raw: str) -> tuple[str, str]:
        lines = [line.strip() for line in raw.splitlines() if line.strip()]
        if not lines:
            return "", ""
        if lines[0].lower() == "ok" and len(lines) > 1:
            return lines[1], lines[1]
        if lines[0].lower() == "ok":
            return "", ""
        return raw.strip(), raw.strip()

    def _set_connection_connected(self, auth: str, host_info: str) -> None:
        status = "Connected ok"
        if auth and auth != "unknown":
            status = f"Connected ok ({auth})"
        self.status_var.set(status)
        self.host_info_var.set(host_info)
        self.conn_ok_label.pack(side=tk.LEFT, padx=(0, 4), after=self.profile_combo)

    def _set_connection_disconnected(self) -> None:
        self.status_var.set("Disconnected")
        self.host_info_var.set("")
        if self.conn_ok_label.winfo_ismapped():
            self.conn_ok_label.pack_forget()

    def _reload_profile_combo(self) -> None:
        profiles = self.store.list_profiles()
        self._profile_ids = [p.id for p in profiles]
        names = [p.name for p in profiles]
        self.profile_combo["values"] = names
        if self.config_data.profile_id in self._profile_ids:
            idx = self._profile_ids.index(self.config_data.profile_id)
        elif self.store.active_id in self._profile_ids:
            idx = self._profile_ids.index(self.store.active_id)
        else:
            idx = 0 if names else -1
        if idx >= 0:
            self._switching_profile = True
            self.profile_combo.current(idx)
            self.profile_var.set(names[idx])
            self._switching_profile = False

    def _open_settings(self) -> None:
        if self._busy:
            messagebox.showwarning("Busy", "Wait for the current operation to finish.")
            return
        dialog = SettingsDialog(self, self.store)
        if not dialog.saved:
            return
        self.store = ProfileStore.load()
        profile = self.store.get_active_profile()
        if not profile:
            return
        try:
            config = BackuperConfig.from_profile(profile)
        except ValueError as exc:
            messagebox.showerror("Configuration", str(exc))
            return
        self._apply_profile(config, reconnect=True)

    def _on_profile_selected(self, _event: object | None = None) -> None:
        if self._switching_profile or self._busy:
            return
        idx = self.profile_combo.current()
        if idx < 0 or idx >= len(self._profile_ids):
            return
        profile_id = self._profile_ids[idx]
        if profile_id == self.store.active_id:
            return
        profile = self.store.profiles.get(profile_id)
        if not profile:
            return
        missing = profile.validate()
        if missing:
            messagebox.showerror(
                "Incomplete profile",
                f"Connection '{profile.name}' is missing: {', '.join(missing)}.\n"
                "Open Connections to edit it.",
            )
            self._reload_profile_combo()
            return
        self.store.set_active(profile_id)
        self.store.save()
        self._apply_profile(BackuperConfig.from_profile(profile), reconnect=True)

    def _apply_profile(self, config: BackuperConfig, reconnect: bool) -> None:
        if self.ssh:
            self.ssh.close()
            self.ssh = None
        self.config_data = config
        self._reload_profile_combo()
        self._update_info_line()
        self._set_connection_disconnected()
        self.remote_list.delete(0, tk.END)
        self._refresh_local()
        self.log(f"Switched to connection: {config.profile_name} ({config.host})")
        if reconnect:
            self.after(100, self._connect)

    def log(self, message: str) -> None:
        if message.startswith("@QUIZ_ERROR "):
            self._quiz_error = message.removeprefix("@QUIZ_ERROR ").strip()
            message = self._quiz_error
        if "@PROGRESS" in message:
            idx = message.find("@PROGRESS")
            self._handle_progress(message[idx:])
            return
        if "@BACKUP_DIR" in message:
            parts = message.split("@BACKUP_DIR", 1)[-1].strip().split()
            if parts:
                self._backup_dir = parts[0]
            return
        if "@QUIZ_ATTEMPTS" in message:
            payload = message.split("@QUIZ_ATTEMPTS", 1)[-1].strip()
            self._apply_quiz_attempts_json(payload)
            return
        if "@BACKUP_WAIT" in message:
            self._handle_backup_wait(message.split("@BACKUP_WAIT", 1)[-1].strip())
            return

        def _append() -> None:
            self.log_text.configure(state=tk.NORMAL)
            self.log_text.insert(tk.END, message + "\n")
            self.log_text.see(tk.END)
            self.log_text.configure(state=tk.DISABLED)

        self.after(0, _append)

    def _handle_progress(self, message: str) -> None:
        # Format: @PROGRESS step percent [detail...]
        payload = message.split("@PROGRESS", 1)[-1].strip()
        parts = payload.split(maxsplit=2)
        if len(parts) < 2:
            return
        step = parts[0]
        try:
            pct = float(parts[1])
        except ValueError:
            return
        detail = parts[2] if len(parts) > 2 else ""
        labels = {
            "database": "Database dump",
            "moodlecode": "Moodle code",
            "moodledata": "Moodledata",
            "extrabase": "Extra database dump",
            "extracode": "Extra code",
            "extradata": "Extra data",
            "quizwait": "Waiting for quiz attempts",
            "complete": "Complete",
            "download": "Download",
            "upload": "Upload",
        }
        label = labels.get(step, step)

        def _update() -> None:
            self.progress_stage_var.set(f"{label}: {pct:.0f}% {detail}".strip())
            self.progress_var.set(max(0.0, min(100.0, pct)))

        self.after(0, _update)

    def _update_progress(self, step: str, pct: float, detail: str = "") -> None:
        self._handle_progress(f"@PROGRESS {step} {pct} {detail}".strip())

    def _reset_progress(self) -> None:
        self.progress_var.set(0.0)
        self.progress_stage_var.set("")
        self._last_progress_pct = -1
        self._clear_quiz_tree()

    @staticmethod
    def _format_seconds_left(seconds: int | None, deadline_known: bool) -> str:
        if not deadline_known or seconds is None:
            return "—"
        if seconds <= 0:
            return "0:00"
        return f"{seconds // 60}:{seconds % 60:02d}"

    def _clear_quiz_tree(self) -> None:
        for item in self.quiz_tree.get_children():
            self.quiz_tree.delete(item)

    def _apply_quiz_attempts_json(self, payload: str) -> None:
        try:
            data = json.loads(payload)
        except json.JSONDecodeError:
            return

        def _update() -> None:
            self._clear_quiz_tree()
            for att in data.get("attempts", []):
                left = self._format_seconds_left(
                    att.get("seconds_left"),
                    bool(att.get("deadline_known")),
                )
                self.quiz_tree.insert(
                    "",
                    tk.END,
                    values=(
                        att.get("user_name", ""),
                        att.get("quiz_name", ""),
                        att.get("course_shortname", ""),
                        att.get("state", ""),
                        left,
                    ),
                )

        self.after(0, _update)

    def _handle_backup_wait(self, payload: str) -> None:
        parts = payload.split()
        if not parts:
            return
        phase = parts[0]
        waiting = phase in ("start", "poll")
        self._backup_waiting_quiz = waiting
        self.after(0, lambda: self._set_backup_control_buttons(waiting))
        if waiting:
            self.after(0, self._schedule_quiz_poll)

    def _set_backup_control_buttons(self, enabled: bool) -> None:
        state = tk.NORMAL if enabled and self._busy else tk.DISABLED
        self.force_backup_btn.configure(state=state)
        self.cancel_backup_btn.configure(state=state)

    def _stop_quiz_poll(self) -> None:
        if self._quiz_poll_after is not None:
            try:
                self.after_cancel(self._quiz_poll_after)
            except tk.TclError:
                pass
            self._quiz_poll_after = None

    def _schedule_quiz_poll(self) -> None:
        self._stop_quiz_poll()
        if not self._busy or not self._backup_waiting_quiz:
            return
        self._quiz_poll_after = self.after(30_000, self._poll_quiz_sessions)

    def _poll_quiz_sessions(self) -> None:
        self._quiz_poll_after = None
        if not self._busy or not self.ssh or not self._backup_waiting_quiz:
            return
        try:
            data = self.ssh.list_quiz_attempts(
                self.config_data.remote_bin,
                self.config_data.location,
            )
            self._apply_quiz_attempts_json(json.dumps(data))
        except Exception as exc:
            self.log(f"Quiz poll error: {exc}")
        self._schedule_quiz_poll()

    def _force_backup(self) -> None:
        if not self._backup_dir or not self.ssh:
            return
        if not messagebox.askyesno(
            "Force backup",
            "Proceed with backup while quiz attempts may still be open?\n"
            "Active sessions will be interrupted by maintenance mode.",
            icon=messagebox.WARNING,
        ):
            return
        try:
            self.ssh.send_backup_control(self._backup_dir, "force")
            self.log("Sent force backup request to host")
            self._backup_waiting_quiz = False
            self._set_backup_control_buttons(False)
        except Exception as exc:
            messagebox.showerror("Force backup", str(exc))

    def _cancel_backup(self) -> None:
        if not self._backup_dir or not self.ssh:
            return
        if not messagebox.askyesno(
            "Cancel backup",
            "Cancel the running backup?\nThe backup-notice banner will be removed.",
            icon=messagebox.WARNING,
        ):
            return
        try:
            self.ssh.send_backup_control(self._backup_dir, "cancel")
            self.log("Sent cancel backup request to host")
        except Exception as exc:
            messagebox.showerror("Cancel backup", str(exc))

    def _confirm_delete(self, name: str, location: str) -> bool:
        return messagebox.askyesno(
            "Delete backup",
            f"Delete backup {name} on {location}?\n\nThis cannot be undone.",
            icon=messagebox.WARNING,
        )

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        state = tk.DISABLED if busy else tk.NORMAL
        for w in self.winfo_children():
            try:
                for c in w.winfo_children():
                    if isinstance(c, (ttk.Button, ttk.Checkbutton)):
                        if c in (self.force_backup_btn, self.cancel_backup_btn):
                            continue
                        c.configure(state=state)
            except tk.TclError:
                pass
        if not busy:
            self._backup_dir = None
            self._backup_waiting_quiz = False
            self._stop_quiz_poll()
            self._set_backup_control_buttons(False)
        else:
            self._set_backup_control_buttons(self._backup_waiting_quiz)
        if not busy:
            self._update_simulate_controls()

    def _update_simulate_controls(self) -> None:
        if self._busy:
            return
        spin_state = tk.NORMAL if self.simulate_var.get() else tk.DISABLED
        self.simulate_seconds_spin.configure(state=spin_state)

    def _parse_simulate_seconds(self) -> int | None:
        raw = self.simulate_seconds_var.get().strip()
        try:
            secs = int(raw)
        except ValueError:
            return None
        if secs < 1:
            return None
        return secs

    def _auto_connect(self) -> None:
        try:
            self._connect()
        except Exception as exc:
            self.log(f"Auto-connect failed: {exc}")

    def _connect(self) -> None:
        self.log(f"Connecting to {self.config_data.host} ...")
        try:
            if self.ssh:
                self.ssh.close()
                self.ssh = None
            self.ssh = SSHClient(
                self.config_data.host,
                self.config_data.login,
                self.config_data.password,
                private_key_path=self.config_data.ssh_private_key,
            )
            info = self.ssh.test_connection()
            auth = self.ssh.auth_method or "unknown"
            _, host_info = self._parse_connection_info(info)
            self._set_connection_connected(auth, host_info)
            self.log(f"Connected to {self.config_data.host} via {auth}")
            if host_info:
                self.log(host_info)
            self._refresh_remote()
            self._refresh_local()
        except Exception as exc:
            self._set_connection_disconnected()
            self.log(f"Connection to {self.config_data.host} failed: {exc}")
            messagebox.showerror("Connection error", str(exc))

    def _require_ssh(self) -> SSHClient:
        if not self.ssh:
            raise RuntimeError("Not connected — click Connect first")
        return self.ssh

    def _deploy(self) -> None:
        if self._busy:
            return
        try:
            ssh = self._require_ssh()
            self.log("Deploying scripts...")
            ssh.deploy_scripts(PROJECT_ROOT, self.config_data.remote_bin)
            ssh.write_remote_env(
                self.config_data.remote_bin,
                self.config_data.location,
                self.config_data.storage_path,
                extra=self.config_data.extra_env(),
            )
            ssh.mkdir_p(self.config_data.storage_path)
            self.log("Scripts deployed to ~/moobackup/bin")
            messagebox.showinfo("Deploy", "Scripts deployed successfully")
        except Exception as exc:
            messagebox.showerror("Deploy error", str(exc))
            self.log(f"Deploy error: {exc}")

    def _refresh_remote(self) -> None:
        self.remote_list.delete(0, tk.END)
        try:
            if not self.ssh:
                return
            backups = self.ssh.list_backup_dirs(self.config_data.storage_path)
            self._remote_backups = backups
            for b in backups:
                self.remote_list.insert(tk.END, self._backup_list_text(b))
        except Exception as exc:
            self.log(f"Remote list error: {exc}")

    def _refresh_local(self) -> None:
        self.local_list.delete(0, tk.END)
        backups = SSHClient.list_local_backups(self.config_data.archive_path)
        self._local_backups = backups
        for b in backups:
            self.local_list.insert(tk.END, self._backup_list_text(b))

    @staticmethod
    def _backup_list_text(backup: dict) -> str:
        extra = "[EXTRA] " if backup.get("has_extra") else ""
        err = " [ERROR]" if backup["has_error"] else ""
        size = SSHClient.format_size(backup["size"])
        return f"{extra}{backup['name']}  ({size}){err}"

    def _selected_backup(self, listbox: tk.Listbox, backups: list[dict]) -> dict | None:
        sel = listbox.curselection()
        if not sel or sel[0] >= len(backups):
            return None
        return backups[sel[0]]

    def _selected_remote_backup(self) -> dict | None:
        return self._selected_backup(self.remote_list, getattr(self, "_remote_backups", []))

    def _selected_remote_name(self) -> str | None:
        backup = self._selected_remote_backup()
        return backup["name"] if backup else None

    def _selected_local_name(self) -> str | None:
        backup = self._selected_backup(self.local_list, getattr(self, "_local_backups", []))
        return backup["name"] if backup else None

    def _check_markers(self) -> None:
        if self._busy:
            return
        try:
            ssh = self._require_ssh()
            script = ssh.expand_path(self.config_data.remote_backup_script())

            def execute(*args: str) -> str:
                out, err, code = ssh.exec(shlex.join(["bash", script, *args]))
                if code == 75:
                    raise RuntimeError("Site busy. Retry when all operations and quiz starts have finished.")
                if code:
                    raise RuntimeError(err or out or f"Marker check failed ({code})")
                return out

            status = json.loads(execute("--marker-status"))
            root = status["dataroot"]
            if not status["markers"]:
                messagebox.showinfo("Site markers", f"No markers in {root}.")
            for entry in status["markers"]:
                name = entry["name"]
                path = f"{self.config_data.host}:{root}/{name}"
                if not entry["owned"]:
                    messagebox.showwarning("Site markers", f"{path}\nUnknown or changed marker. Manual investigation required.")
                    continue
                created = datetime.fromtimestamp(entry["created"], timezone.utc)
                if messagebox.askyesno(
                    "Remove site marker?",
                    f"{path}\nCreated by this backup account at {created:%Y-%m-%d %H:%M:%S UTC}.\n"
                    "Verify that maintenance has ended. Removing this marker may reopen the site or allow new attempts.\n"
                    "Remove this file now?", default=messagebox.NO,
                ):
                    self.log(execute("--clear-marker", name, entry["confirmation"]).strip())
                    messagebox.showinfo("Site markers", f"Removed {path}")
        except Exception as exc:
            messagebox.showerror("Site markers", str(exc))

    def _run_backup(self) -> None:
        if self._busy:
            return
        try:
            ssh = self._require_ssh()
        except Exception as exc:
            messagebox.showerror("Error", str(exc))
            return

        full = " --full" if self.full_var.get() else ""
        simulate = ""
        if self.simulate_var.get():
            secs = self._parse_simulate_seconds()
            if secs is None:
                messagebox.showerror("Error", "Simulate delay must be a positive integer (seconds).")
                return
            simulate = f" --simulate --simulate-seconds {secs}"
        try:
            script = ssh.expand_path(self.config_data.remote_backup_script())
        except Exception as exc:
            messagebox.showerror("Error", str(exc))
            return
        cmd = "bash -lc " + shlex.quote(shlex.quote(script) + full + simulate)

        self._set_busy(True)
        self._backup_dir = None
        self._backup_waiting_quiz = False
        self._reset_progress()
        self._clear_quiz_tree()
        self._quiz_error = ""
        self.log(f"Starting backup: {cmd}")

        def on_done(code: int) -> None:
            self.after(0, lambda: self._on_backup_done(code))

        ssh.exec_stream(cmd, self.log, on_done)

    def _on_backup_done(self, code: int) -> None:
        self._stop_quiz_poll()
        self._set_busy(False)
        if code == 0:
            self.progress_var.set(100.0)
            self.progress_stage_var.set("Complete: 100%")
        self.log(f"Backup finished with exit code {code}")
        self._refresh_remote()
        if code == 5:
            messagebox.showinfo("Backup", "Backup cancelled.")
        elif code in (129, 130, 137, 143, -1):
            messagebox.showwarning("Backup", "Backup interrupted or connection lost. "
                                   "Check the server log and use Check site markers before retrying.")
        elif code == 6:
            messagebox.showwarning("Backup", self._quiz_error or "Quiz preparation failed (exit 6). See log.")
        elif code == 77:
            messagebox.showerror("Backup", "Cannot acquire site lock. Check permissions, filesystem and site_fs.py in the log.")
        elif code == 75:
            self.progress_stage_var.set("Site busy")
            messagebox.showwarning(
                "Backup",
                "Site busy: another operation, maintenance notice or quiz start is active. "
                "Retry later. After a crash, use Check site markers.",
            )
        elif code != 0:
            messagebox.showwarning("Backup", f"Backup failed (exit {code}). See log.")

    def _run_restore(self) -> None:
        if self._busy:
            return
        name = self._selected_remote_name()
        if not name:
            messagebox.showinfo("Restore", "Select a remote backup first")
            return

        self._load_restore(name)

    def _load_restore(self, name: str, previous: dict | None = None) -> None:
        ssh = self.ssh
        if not ssh:
            messagebox.showerror("Restore", "Connect to the backup server first.")
            return
        source = f"{self.config_data.storage_path}/{name}"
        self._set_busy(True)

        def show(archive, inventory):
            self._set_busy(False)
            if self.ssh is ssh:
                self._restore_dialog(name, archive, inventory, previous)

        def read():
            try:
                archive, inventory = ssh.restore_inventory(source)
                self.after(0, show, archive, inventory)
            except Exception as exc:
                self.after(0, self._on_restore_error, f"Cannot check manifest.json for {name}: {exc}")

        threading.Thread(target=read, daemon=True).start()

    def _restore_dialog(self, name: str, archive: str, inventory: dict[str, str],
                        previous: dict | None = None) -> None:
        dlg = RestoreDialog(self, self.config_data.location, "", inventory, previous)
        result = dlg.result
        if not result:
            return

        script = self.config_data.remote_restore_script()
        selected = result["components"]
        args = ["--archive", archive, "--components", ",".join(selected), "--db-stdin"]
        new_url = result.get("new_url", "") if MOODLE_COMPONENTS <= set(selected) else ""
        if new_url:
            args.extend(["--replace-with", new_url, "--url-settings", "gui"])
        sslproxy = result.get("sslproxy", "auto")
        reverseproxy = result.get("reverseproxy", "auto")
        if result["webroot"]:
            args.extend(["--webroot", result["webroot"]])
        if result["dataroot"]:
            args.extend(["--dataroot", result["dataroot"]])
        if result["keep"]:
            args.append("--keep-previous")
        for key, component, option in (("extra_code", "extracode", "--extra-code-path"),
                                       ("extra_data", "extradata", "--extra-data-path")):
            if component in selected and result.get(key):
                args.extend([option, result[key]])
        use_moodle = any(k in selected for k in ("moodlecode", "database", "extrabase"))
        values = [result.get(prefix + "_" + field, "") if use else ""
                  for prefix, use in (("moodle", use_moodle), ("extra", "extrabase" in selected))
                  for field in DB_FIELDS]
        self._set_busy(True)
        self.log(f"Starting restore as {result['login']}...")
        restore_ssh = SSHClient(self.config_data.host, result["login"], result["password"])
        moodle_warnings: list[str] = []
        state_path = ""
        remaining = 0
        urls = ("", new_url)

        def ask_gui(callback):
            from concurrent.futures import Future
            answer = Future()

            def ask():
                try:
                    answer.set_result(callback())
                except Exception as exc:
                    answer.set_exception(exc)

            self.after(0, ask)
            return answer.result()

        def ensure(package, executable):
            def confirm(*details):
                return ask_gui(lambda: InstallDialog(self, restore_ssh.host, *details, package=package).result)
            return ensure_dependency(restore_ssh, executable, self.log, confirm, package)

        def select_url_settings(raw):
            settings = json.loads(raw)
            if not isinstance(settings, list) or not all(
                isinstance(row, dict) and type(row.get("id")) is int
                and isinstance(row.get("plugin"), str) and isinstance(row.get("name"), str)
                and type(row.get("count")) is int and type(row.get("safe")) is bool
                for row in settings
            ):
                raise RuntimeError("Invalid Moodle URL settings response")
            return ask_gui(lambda: UrlSettingsDialog(self, settings, urls).result) if settings else ""

        def done(code: int) -> None:
            self._set_busy(False)
            self.log(f"Restore finished with exit code {code}")
            location = f"\n\nPrevious state directory:\n{state_path}" if state_path else ""
            if code == 6:
                if messagebox.askretrycancel("Restore", "Database check failed. See log. Edit database settings?"):
                    self._load_restore(name, result)
            elif code == 77:
                messagebox.showerror("Restore", "Cannot acquire site lock. Check permissions, filesystem and site_fs.py in the log.")
            elif code == 75:
                messagebox.showwarning("Restore", "Site busy. Check other operations, maintenance and quiz starts before retrying.")
            elif code:
                messagebox.showwarning("Restore", f"Restore failed (exit {code})" + location)
            else:
                warnings = list(moodle_warnings)
                if remaining:
                    warnings.append(f"Moodle URL replacement left {remaining} matching entries for manual review.")
                if any(k.startswith("extra") for k in selected):
                    warnings.append("Check the Extra application configuration and database credentials manually.")
                if warnings:
                    messagebox.showwarning("Restore", "Restore completed.\n\n" + "\n".join(warnings) + location)
                else:
                    messagebox.showinfo("Restore", "Restore completed" + location)

        def run() -> None:
            nonlocal sslproxy, reverseproxy
            try:
                restore_ssh.connect()
                executable = shlex.quote(script)
                if script.startswith("~/"):
                    executable = '"$HOME"/' + shlex.quote(script[2:])
                if not ensure("Python", executable):
                    self.after(0, self._set_busy, False)
                    return
                checked_rsync = False
                approval = []
                while True:
                    requests = []
                    choose_proxy = False
                    choose_shorten = False
                    choose_reverse = False

                    def output(line):
                        nonlocal state_path, remaining, choose_proxy, choose_shorten, urls
                        nonlocal choose_reverse
                        if line.startswith("@OVERWRITE|"):
                            requests.append(line)
                        elif line.startswith("@MOODLE_WARNING|"):
                            warning = line.split("|", 1)[1]
                            moodle_warnings.append(warning)
                            self.log(warning)
                        elif line.startswith("@PREVIOUS_STATE|"):
                            state_path = line.split("|", 1)[1]
                            self.log("Previous state directory: " + state_path)
                        elif line == "@PROXY|choose":
                            choose_proxy = True
                        elif line == "@SHORTEN|choose":
                            choose_shorten = True
                        elif line == "@REVERSE|choose":
                            choose_reverse = True
                        elif line.startswith("@URL_PAIR|"):
                            old, new = json.loads(line.split("|", 1)[1])
                            urls = (old, new)
                        elif re.fullmatch(r"@URL_REMAINING\|[0-9]+", line):
                            remaining = int(line.split("|", 1)[1])
                            if remaining:
                                self.log(f"Moodle URL matches requiring manual review: {remaining}")
                        else:
                            self.log(line)

                    proxy_args = (["--sslproxy", sslproxy, "--reverseproxy", reverseproxy]
                                  if "moodlecode" in selected else [])
                    command = "bash -lc " + shlex.quote(executable + " " + shlex.join(args + proxy_args + approval))
                    if new_url:
                        code = restore_ssh.exec_restore(command, values, output, select_url_settings)
                    else:
                        code = restore_ssh.exec_restore(command, values, output)
                    if code == 12 and choose_reverse and reverseproxy == "auto":
                        keep = ask_gui(lambda: messagebox.askyesnocancel(
                            "Moodle reverse proxy",
                            "Keep the inherited reverseproxy=true? This can block direct access.\n\n"
                            "Yes — keep reverseproxy enabled.\nNo — disable it for direct access.\n"
                            "Cancel — stop before import.", parent=self, default="cancel"))
                        if keep is None:
                            self.after(0, self._set_busy, False)
                            return
                        reverseproxy = "on" if keep else "off"
                        result["reverseproxy"] = reverseproxy
                        continue
                    if code == 11 and choose_shorten and "--allow-shorten" not in args:
                        if not ask_gui(lambda: messagebox.askyesno(
                                "Longer Moodle URL", "The new URL is longer. Moodle may truncate database "
                                "values that exceed field limits. Allow --shorten and continue?",
                                parent=self, default="no")):
                            self.log("Restore cancelled before import.")
                            self.after(0, self._set_busy, False)
                            return
                        args.append("--allow-shorten")
                        continue
                    if code == 10 and choose_proxy and sslproxy not in ("direct", "tls"):
                        sslproxy = ask_gui(lambda: SslProxyDialog(self).result)
                        if not sslproxy:
                            self.log("Restore cancelled.")
                            self.after(0, self._set_busy, False)
                            return
                        result["sslproxy"] = sslproxy
                        continue
                    if code == 8 and not checked_rsync:
                        if not ensure("rsync", executable):
                            self.after(0, self._set_busy, False)
                            return
                        checked_rsync = True
                        continue
                    if code == 9 and len(requests) == 1:
                        _, token, raw = requests[0].split("|", 2)
                        if not re.fullmatch("[0-9a-f]{64}", token):
                            raise RuntimeError("Invalid target confirmation")
                        paths = "\n".join(json.loads(raw))
                        note = ("Previous files and selected databases will be saved." if result["keep"]
                                else "Previous files and databases will not be saved.")
                        prompt = (f"Replace all contents of these non-empty directories on {restore_ssh.host}?"
                                  f"\n\n{paths}\n\nFiles absent from the backup will be removed.\n{note}")
                        if not ask_gui(lambda: messagebox.askyesno("Restore", prompt, default="no", parent=self)):
                            self.log("Restore cancelled. No files replaced.")
                            self.after(0, self._set_busy, False)
                            return
                        approval = ["--confirm-targets", token]
                        continue
                    self.after(0, done, code)
                    break
            except Exception as exc:
                self.after(0, self._on_restore_error, str(exc))
            finally:
                restore_ssh.close()

        threading.Thread(target=run, daemon=True).start()

    def _on_restore_error(self, msg: str) -> None:
        self._set_busy(False)
        self.log(f"Restore error: {msg}")
        messagebox.showerror("Restore error", msg)

    def _download(self) -> None:
        if self._busy:
            return
        name = self._selected_remote_name()
        if not name:
            messagebox.showinfo("Download", "Select a remote backup")
            return

        remote = f"{self.config_data.storage_path}/{name}"
        local = self.config_data.archive_path / name

        def run() -> None:
            try:
                ssh = self._require_ssh()
                self.after(0, lambda: self._set_busy(True))
                self.after(0, self._reset_progress)
                self.log(f"Downloading {name} -> {local}...")

                def on_progress(pct: int, msg: str) -> None:
                    if pct != self._last_progress_pct or pct >= 100:
                        self._last_progress_pct = pct
                        self.after(0, lambda p=pct, m=msg: self._update_progress("download", p, m))

                ssh.download_dir(remote, local, on_progress=on_progress)
                self.log(f"Saved to {local}")
                self.after(0, self._refresh_local)
            except Exception as exc:
                self.after(0, lambda: messagebox.showerror("Download error", str(exc)))
                self.log(f"Download error: {exc}")
            finally:
                self.after(0, lambda: self._set_busy(False))

        threading.Thread(target=run, daemon=True).start()

    def _upload(self) -> None:
        if self._busy:
            return
        name = self._selected_local_name()
        if not name:
            messagebox.showinfo("Upload", "Select a local backup")
            return

        local = self.config_data.archive_path / name
        remote = f"{self.config_data.storage_path}/{name}"

        def run() -> None:
            try:
                ssh = self._require_ssh()
                self.after(0, lambda: self._set_busy(True))
                self.after(0, self._reset_progress)
                self.log(f"Uploading {local} -> {remote}...")

                def on_progress(pct: int, msg: str) -> None:
                    if pct != self._last_progress_pct or pct >= 100:
                        self._last_progress_pct = pct
                        self.after(0, lambda p=pct, m=msg: self._update_progress("upload", p, m))

                ssh.upload_dir(local, remote, on_progress=on_progress)
                self.log(f"Uploaded to {remote}")
                self.after(0, self._refresh_remote)
            except Exception as exc:
                self.after(0, lambda: messagebox.showerror("Upload error", str(exc)))
                self.log(f"Upload error: {exc}")
            finally:
                self.after(0, lambda: self._set_busy(False))

        threading.Thread(target=run, daemon=True).start()

    def _delete_remote(self) -> None:
        if self._busy:
            return
        name = self._selected_remote_name()
        if not name:
            messagebox.showinfo("Delete", "Select a remote backup")
            return
        if not self._confirm_delete(name, "remote host"):
            return
        try:
            ssh = self._require_ssh()
            self.log(f"Deleting remote backup {name}...")
            ssh.delete_remote_backup(self.config_data.storage_path, name)
            self.log(f"Deleted {name}")
            self._refresh_remote()
        except Exception as exc:
            messagebox.showerror("Delete error", str(exc))
            self.log(f"Delete error: {exc}")

    def _delete_local(self) -> None:
        if self._busy:
            return
        name = self._selected_local_name()
        if not name:
            messagebox.showinfo("Delete", "Select a local backup")
            return
        if not self._confirm_delete(name, "local archive"):
            return
        try:
            self.log(f"Deleting local backup {name}...")
            SSHClient.delete_local_backup(self.config_data.archive_path, name)
            self.log(f"Deleted {name}")
            self._refresh_local()
        except Exception as exc:
            messagebox.showerror("Delete error", str(exc))
            self.log(f"Delete error: {exc}")

    def _view_log(self, remote: bool) -> None:
        if remote:
            name = self._selected_remote_name()
            if not name:
                return
            try:
                ssh = self._require_ssh()
                folder = shlex.quote(ssh.expand_path(f"{self.config_data.storage_path}/{name}"))
                out, _, _ = ssh.exec(
                    f'tail -n 100 -- {folder}/backup.log 2>/dev/null; '
                    f'tail -n 50 -- {folder}/backup.error.log 2>/dev/null'
                )
                self._show_text_window(f"Log: {name}", out or "(empty)")
            except Exception as exc:
                messagebox.showerror("Error", str(exc))
        else:
            name = self._selected_local_name()
            if not name:
                return
            log_path = self.config_data.archive_path / name / "backup.log"
            err_path = self.config_data.archive_path / name / "backup.error.log"
            content = ""
            if log_path.exists():
                content += log_path.read_text(encoding="utf-8", errors="replace")
            if err_path.exists():
                content += "\n--- ERROR ---\n" + err_path.read_text(encoding="utf-8", errors="replace")
            self._show_text_window(f"Log: {name}", content or "(empty)")

    def _show_text_window(self, title: str, content: str) -> None:
        win = tk.Toplevel(self)
        win.title(title)
        win.geometry("700x400")
        txt = scrolledtext.ScrolledText(win)
        txt.pack(fill=tk.BOTH, expand=True)
        txt.insert(tk.END, content)
        txt.configure(state=tk.DISABLED)


def _profile_ready(store: ProfileStore) -> bool:
    profile = store.get_active_profile()
    return profile is not None and not profile.validate()


def run_app() -> None:
    store = ProfileStore.load()

    while not _profile_ready(store):
        bootstrap = tk.Tk()
        bootstrap.title(f"Moo-backup v{get_version()}")
        bootstrap.geometry("1x1+0+0")
        bootstrap.overrideredirect(True)
        bootstrap.update_idletasks()

        SettingsDialog(bootstrap, store)
        store = ProfileStore.load()
        bootstrap.destroy()

        if _profile_ready(store):
            break

        prompt = tk.Tk()
        prompt.withdraw()
        prompt.update_idletasks()
        retry = messagebox.askretrycancel(
            "Connections",
            "No connection configured.\n\n"
            "Configure at least one connection to use Moo-backup.\n"
            "Settings are stored in gui/profiles.json next to the application.",
            parent=prompt,
        )
        prompt.destroy()
        if not retry:
            return

    try:
        config = BackuperConfig.load(store)
    except ValueError as exc:
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror("Configuration", str(exc))
        sys.exit(1)

    app = BackuperApp(config, store)
    app.mainloop()
