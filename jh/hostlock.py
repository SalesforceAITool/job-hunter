"""Run on one laptop only (Akshay, 9 Dec: "it should run on the Dell laptop only, not on the Krishna laptop").

config.json -> run_host holds the name of the computer Job Hunter may work on. It is empty until the first start of
this build, which fills in the computer it starts on (the Dell, where Job Hunter is installed). After that, a copy of
the same data folder on any other computer (copied, synced by OneDrive / Google Drive, or the app started there)
starts no run, sends no email and no report by itself: the watcher only logs why, once an hour.

The Chrome side is separate and already locked: engine.chrome_device_id is the Claude extension of the Chrome on the
Dell; a Chrome signed in to the same Google profile on another laptop has another deviceId and is never used
(engine/browser_guard.py).
"""
import os
import platform

from . import config


def this_host() -> str:
    return (os.environ.get("COMPUTERNAME") or platform.node() or "").strip().upper()


def claim(cfg=None):
    """Fill run_host with this computer when it is empty. -> the run_host now saved."""
    cfg = cfg if cfg is not None else config.load()
    cur = str(cfg.get("run_host") or "").strip().upper()
    if cur or not this_host():
        return cur
    raw = config.load()
    raw["run_host"] = this_host()
    config.save(raw)
    return raw["run_host"]


def check(cfg=None):
    """(ok, why): ok on the run_host (or while none is set)."""
    cfg = cfg if cfg is not None else config.load()
    want = str(cfg.get("run_host") or "").strip().upper()
    here = this_host()
    if not want or not here or want == here:
        return True, None
    return False, ("Job Hunter is locked to the laptop %s; this is %s, so nothing runs here by itself"
                   " (change run_host in config.json only if Job Hunter really moved to this laptop)" % (want, here))
