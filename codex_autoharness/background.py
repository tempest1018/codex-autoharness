"""Bounded pending-proposal collection under a live, user-verified GUI lease."""

from contextlib import contextmanager, ExitStack
from dataclasses import dataclass
import os
from pathlib import Path
import threading
import time
import unicodedata

from .store import Store, safe_path
from .validation import HarnessError, digest, read_episode, slug
from .user_presence import _UserGrant, window_visible


@dataclass(frozen=True)
class Scope:
    store: str
    inbox: str
    project: str
    minutes: int = 15
    budget: int = 20
    owner: str = ""

    def checked(self):
        store, inbox = Path(os.path.abspath(self.store)), Path(os.path.abspath(self.inbox))
        if any(len(str(path)) > 240 or any(unicodedata.category(character).startswith("C")
                   or unicodedata.category(character) in {"Zl", "Zp"} for character in str(path))
               for path in (store, inbox)):
            raise HarnessError("Scope paths must be short, printable paths without display controls")
        store, inbox = safe_path(store), safe_path(inbox)
        slug(self.project, "project")
        if (type(self.minutes) is not int or not 1 <= self.minutes <= 60
                or type(self.budget) is not int or not 1 <= self.budget <= 100):
            raise HarnessError("Choose 1-60 minutes and 1-100 file attempts")
        if not inbox.is_dir() or not store.is_dir():
            raise HarnessError("Choose existing, dedicated store and inbox directories")
        if store == inbox or store in inbox.parents or inbox in store.parents:
            raise HarnessError("Store and inbox must be separate, non-nested directories")
        library = Store(store)
        library.audit()
        if self.owner and self.owner != library.owner:
            raise HarnessError("The selected store changed; review the scope again")
        return Scope(str(store), str(inbox), self.project, self.minutes, self.budget, library.owner)

    def fingerprint(self):
        return digest(self.__dict__)


@contextmanager
def pin_path(path, *, directory=True):
    """Pin directories against rename; pin inputs against writes and replacement."""
    if os.name != "nt":
        raise HarnessError("Background collection requires Windows 11")
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32.dll", winmode=0x800, use_last_error=True)
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                   ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.GetFileInformationByHandleEx.argtypes = [wintypes.HANDLE, ctypes.c_int,
                                                   ctypes.c_void_p, wintypes.DWORD]
    class Attributes(ctypes.Structure):
        _fields_ = [("attributes", wintypes.DWORD), ("tag", wintypes.DWORD)]
    with ExitStack() as stack:
        target = safe_path(path)
        for item in reversed((target, *target.parents)):
            is_directory = directory or item != target
            handle = kernel.CreateFileW(str(item), 0x80000000, 3 if is_directory else 1,
                                        None, 3, 0x02200000, None)
            if handle == ctypes.c_void_p(-1).value:
                raise HarnessError("Cannot securely hold the selected directories")
            stack.callback(kernel.CloseHandle, handle)
            attributes = Attributes()
            if (not kernel.GetFileInformationByHandleEx(handle, 9, ctypes.byref(attributes), ctypes.sizeof(attributes))
                    or attributes.attributes & 0x400
                    or bool(attributes.attributes & 0x10) != is_directory):
                raise HarnessError("Selected directory changed or is a reparse point")
        safe_path(target)
        yield


class Session:
    """No persisted ON state. Constructing a session leaves it OFF."""
    def __init__(self, scope, hwnd):
        self.scope = scope.checked()
        self.hwnd = hwnd
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread = None
        self._active = False
        self._heartbeat = 0
        self._deadline = 0
        self._seen = set()
        self.attempts = 0
        self.proposals = 0
        self.reason = "OFF - no user approval"

    def start(self, grant):
        with self._lock:
            if self._active or self._thread is not None:
                raise HarnessError("A session cannot be started twice; obtain fresh user approval")
            if type(grant) is not _UserGrant:
                raise HarnessError("Fresh Windows user verification is required")
            grant.consume(self.scope.fingerprint())
            if not window_visible(self.hwnd):
                raise HarnessError("The ACTIVE notification must be visible before collection")
            self._deadline = time.monotonic() + self.scope.minutes * 60
            self._heartbeat = time.monotonic()
            self._active = True
            self.reason = "ACTIVE - pending proposals only"
            self._thread = threading.Thread(target=self._work, name="autoharness-pending", daemon=True)
            self._thread.start()

    def stop(self, reason="OFF - stopped by user"):
        self._stop.set()
        with self._lock:
            self._active = False
            self.reason = reason

    def status(self):
        with self._lock:
            running = self._thread is not None and self._thread.is_alive()
            return {"active": self._active, "running": running,
                    "seconds_left": max(0, int(self._deadline - time.monotonic())),
                    "attempts": self.attempts, "proposals": self.proposals, "reason": self.reason}

    def _check(self):
        if (not self._active or self._stop.is_set() or time.monotonic() >= self._deadline
                or time.monotonic() - self._heartbeat > 1.5 or not window_visible(self.hwnd)):
            raise HarnessError("Consent expired, notification unavailable, or collection stopped")

    @contextmanager
    def _commit_guard(self):
        with self._lock:
            self._check()
            yield

    def _collect_one(self):
        with self._lock:
            self._check()
        count = 0
        candidate = None
        with os.scandir(self.scope.inbox) as entries:
            for entry in entries:
                count += 1
                if count > 1000:
                    raise HarnessError("Inbox exceeds the 1000-entry safety limit")
                if entry.name.lower().endswith(".json") and entry.name not in self._seen:
                    candidate = Path(entry.path)
                    break
        if candidate is None:
            return
        self._seen.add(candidate.name)  # one attempt per filename per approved session
        with self._lock:
            self._check()
            if self.attempts >= self.scope.budget:
                raise HarnessError("The user-approved file-attempt budget was exhausted")
            self.attempts += 1
        try:
            # read_episode rejects linked/nonregular/oversized inputs and duplicate JSON keys.
            # The inbox and ancestors remain pinned for the whole session.
            with pin_path(candidate, directory=False):
                with self._lock:
                    self._check()
                    episode = read_episode(candidate)
            if episode["scope"] != "project" or episode["project"] != self.scope.project:
                raise HarnessError("Episode is outside the user-approved project scope")
            with self._lock:
                self._check()
            library = Store(self.scope.store)
            if library.owner != self.scope.owner:
                raise HarnessError("The approved store identity changed")
            library.propose(episode, commit_guard=self._commit_guard)
            with self._lock:
                self.proposals += 1
        except (HarnessError, OSError, ValueError):
            # Invalid inputs are never executed or logged verbatim. Cancellation is
            # rechecked outside this catch so errors cannot keep a revoked lease alive.
            pass
        with self._lock:
            self._check()
            if self.attempts >= self.scope.budget:
                raise HarnessError("The user-approved file-attempt budget was exhausted")

    def _work(self):
        try:
            with pin_path(self.scope.inbox), pin_path(self.scope.store):
                while not self._stop.is_set():
                    self._collect_one()
                    self._stop.wait(0.5)
        except Exception:
            self.stop("OFF - expired, stopped, notification lost, or safety check failed")
        finally:
            self.stop(self.reason if self._stop.is_set() else "OFF - collection ended")
