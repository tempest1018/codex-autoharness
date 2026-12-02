"""Visible user-only controls. Opening this window never starts learning."""

import ctypes
import os
import time

from .background import Scope, Session
from .user_presence import UserVerification, window_visible
from .validation import HarnessError


class Control:
    def __init__(self, root, scope):
        import tkinter as tk
        self.root = root
        self.scope = scope.checked()
        scope = self.scope
        self.session = None
        self.verification = None
        self.closing = False
        self.root.title("AutoHarness - background learning OFF")
        self.root.geometry("760x480")
        self.root.minsize(760, 480)
        self.root.attributes("-topmost", True)
        self.banner = tk.Label(root, text="OFF - user approval required", bg="#343434", fg="white",
                               font=("Segoe UI", 16, "bold"), pady=14)
        self.banner.pack(fill="x")
        details = (f"Project: {scope.project}\nRead only from: {scope.inbox}\n"
                   f"Pending proposals in: {scope.store}\n"
                   f"Session limit: {scope.minutes} minutes / {scope.budget} file attempts\n\n"
                   "Only structured JSON episodes in this inbox will be read.\n"
                   "No chats, model training, automatic skill activation, or installation.\n"
                   "Keep this notification visible. Hiding, minimizing, locking, or closing stops it.")
        tk.Label(root, text=details, justify="left", wraplength=730, padx=15, pady=12).pack(anchor="w")
        self.agreement = tk.BooleanVar(value=False)
        tk.Checkbutton(root, text="I am the user and approve this exact scope for this session only.",
                       variable=self.agreement).pack(anchor="w", padx=15)
        tk.Label(root, text="Type ENABLE BACKGROUND LEARNING, then verify with Windows Hello:").pack(anchor="w", padx=15)
        self.phrase = tk.Entry(root, width=45)
        self.phrase.pack(anchor="w", padx=15, pady=6)
        self.enable = tk.Button(root, text="User: approve and verify", command=self.request)
        self.enable.pack(side="left", padx=15, pady=10)
        tk.Button(root, text="STOP / cancel approval", command=self.stop).pack(side="left", padx=10)
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.update_idletasks()
        user = ctypes.WinDLL("user32.dll", winmode=0x800)
        user.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        user.GetAncestor.restype = ctypes.c_void_p
        self.hwnd = user.GetAncestor(root.winfo_id(), 2)
        self.root.after(100, self.tick)

    def request(self):
        if self.closing or self.verification or (self.session and self.session.status()["running"]):
            return
        if not self.agreement.get() or self.phrase.get() != "ENABLE BACKGROUND LEARNING":
            self.banner.configure(text="OFF - explicit scope agreement and typed confirmation required")
            return
        try:
            self.session = Session(self.scope, self.hwnd)
            self.verification = UserVerification(
                self.hwnd, self.scope.fingerprint(),
                f"Enable AutoHarness pending-proposal collection for {self.scope.project}, "
                f"{self.scope.minutes} minutes, {self.scope.budget} file attempts. You may stop at any time.")
            self.banner.configure(text="OFF - awaiting the user's Windows Hello approval")
            self.enable.configure(state="disabled")
        except Exception:
            self.stop()
            self.banner.configure(text="OFF - user verification unavailable; activation refused")

    def stop(self):
        if self.verification:
            self.verification.close()
            self.verification = None
        if self.session:
            self.session.stop("OFF - stopped by user")
        self.agreement.set(False)
        self.phrase.delete(0, "end")
        self.enable.configure(state="normal")
        self.banner.configure(text="STOPPING - waiting for collection to exit", bg="#785100")

    def close(self):
        self.closing = True
        self.stop()

    def tick(self):
        try:
            if self.verification:
                grant = self.verification.poll()
                if grant is not None:
                    self.verification = None
                    if grant is False or not window_visible(self.hwnd):
                        self.stop()
                    else:
                        # Render the mandatory ACTIVE notice BEFORE starting any worker.
                        self.banner.configure(text="ACTIVE - background collection; pending proposals only", bg="#865000")
                        self.root.title("ACTIVE - AutoHarness background learning")
                        self.root.update_idletasks()
                        self.session.start(grant)
                        self.agreement.set(False)
                        self.phrase.delete(0, "end")
            if self.session:
                with self.session._lock:
                    if self.session._active:
                        self.session._check()
                        self.session._heartbeat = time.monotonic()
                status = self.session.status()
                if status["active"]:
                    self.banner.configure(text=f"ACTIVE - {status['seconds_left']}s left / "
                                          f"{status['attempts']} attempts / {status['proposals']} pending", bg="#865000")
                elif status["running"]:
                    self.banner.configure(text="STOPPING - waiting for collection to exit", bg="#785100")
                else:
                    self.banner.configure(text="OFF - fresh user approval required", bg="#343434")
                    self.root.title("AutoHarness - background learning OFF")
                    self.enable.configure(state="normal")
            if self.closing and not (self.session and self.session.status()["running"]):
                self.root.destroy()
                return
        except Exception:
            self.stop()
        self.root.after(250, self.tick)


def launch(scope):
    if os.name != "nt":
        raise HarnessError("Background controls require Windows 11 and Windows Hello")
    shell = ctypes.WinDLL("shell32.dll", winmode=0x800)
    if shell.IsUserAnAdmin():
        raise HarnessError("Background learning must run as a normal user, never elevated")
    import tkinter as tk
    root = tk.Tk()
    try:
        Control(root, scope)
        root.mainloop()
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass
    return {"background_active": False, "installed": False}
