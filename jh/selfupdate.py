"""Self-restart on a new build (27 Nov: "consider this laptop as a server ... improve daily").

Fixes are copied onto the laptop while Job Hunter runs. Prompts, the MCP tool server and the resume builder are read
fresh by every run, but the app process itself (watcher, outbox, server) keeps the code it started with — on 26/27 Nov
the page kept saying "restart to load the update" and double-clicking the icon only reused the old process.

Now the watcher compares the BUILD in jh/__init__.py on disk with the one it loaded, once a minute. When they differ
and no run is going, it checks that the new code imports cleanly (a separate python process), starts a fresh copy of
the app that waits for the port to be free (app.py --takeover), and exits. A new build that does not import is
never started: the old process keeps running and says why.

9 Dec ("if something is not working, fix it the next day"): fixes are made in GitHub by the daily check. When the app
folder is a git checkout, git_pull_tick() fast-forwards it from GitHub once an hour while no run is going; the BUILD
check above then restarts into it. Local edits or a diverged branch -> nothing is pulled (only logged).
"""
import shutil
import time
import logging
import os
import re
import subprocess
import sys
from pathlib import Path

from . import BUILD

log = logging.getLogger("jobhunter.selfupdate")
ROOT = Path(__file__).resolve().parent.parent
_BUILD_RX = re.compile(r'^BUILD\s*=\s*["\']([^"\']+)["\']', re.M)


def disk_build(root=None):
    try:
        text = (Path(root or ROOT) / "jh" / "__init__.py").read_text(encoding="utf-8")
    except OSError:
        return None
    m = _BUILD_RX.search(text)
    return m.group(1) if m else None


def pending(root=None):
    """The build on disk when it differs from the running one, else None."""
    b = disk_build(root)
    return b if b and b != BUILD else None


def imports_ok(py=None, root=None, timeout=90):
    """(ok, error): the code on disk imports in a fresh interpreter (catches a half-copied or broken update)."""
    py = py or sys.executable
    code = "import jh, jh.server, jh.watch, jh.runner, jh.engine, jh.outbox, jh.followups, jh.actions, jh.report"
    try:
        r = subprocess.run([py, "-c", code], cwd=str(root or ROOT), capture_output=True, text=True, timeout=timeout,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception as e:
        return False, "%s: %s" % (type(e).__name__, e)
    if r.returncode != 0:
        return False, (r.stderr or r.stdout or "exit %s" % r.returncode).strip()[-600:]
    return True, None


def spawn_takeover(py=None, root=None):
    """Start `app.py --takeover --no-browser` detached; it waits for this process to free the port."""
    py = py or sys.executable
    argv = [py, str(Path(root or ROOT) / "app.py"), "--takeover", "--no-browser"]
    kw = {"cwd": str(root or ROOT), "close_fds": True, "stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL,
          "stderr": subprocess.DEVNULL}
    if os.name == "nt":
        kw["creationflags"] = 0x00000008 | 0x00000200      # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        kw["start_new_session"] = True
    return subprocess.Popen(argv, **kw)


def restart(exit_fn=None, py=None, root=None):
    """Check, spawn the new process, exit this one. -> (False, why) if the new build is not started."""
    new = pending(root)
    if not new:
        return False, "no new build"
    ok, err = imports_ok(py, root)
    if not ok:
        return False, "new build %s does not import: %s" % (new, err)
    spawn_takeover(py, root)
    log.info("restarting: running %s, new build %s", BUILD, new)
    (exit_fn or os._exit)(0)
    return True, None


PULL_EVERY_S = 3600


def _restore_deployed(run, kw, root):
    """A pull refused because files copied in by a deploy (daily review) would be overwritten: each such file whose
    content already equals the incoming version (FETCH_HEAD) goes back to HEAD (or, if new, is removed), so the
    fast-forward can bring the same content. A file with any other content is left alone. -> (restored, kept)."""
    restored, kept = [], []
    names = run(["git", "diff", "-z", "--name-only", "HEAD", "FETCH_HEAD"], **kw).stdout or ""
    for f in names.split("\0"):
        f = f.strip()
        if not f or f.replace("\\", "/").startswith("data/"):
            continue
        path = Path(root) / f
        if not path.is_file():
            continue
        want = (run(["git", "ls-tree", "FETCH_HEAD", "--", f], **kw).stdout or "").split()
        have = (run(["git", "hash-object", "--", f], **kw).stdout or "").strip()
        head = (run(["git", "ls-tree", "HEAD", "--", f], **kw).stdout or "").split()
        if len(head) >= 3 and have and have == head[2] and not (len(want) >= 3 and have == want[2]):
            continue                    # 17 Dec: unchanged since HEAD, so it cannot block (laptop-only log)
        if len(want) < 3 or not have or have != want[2]:
            kept.append(f)
            continue
        if head:
            run(["git", "checkout", "HEAD", "--", f], **kw)
        else:
            path.unlink()
        restored.append(f)
    return restored, kept


def _adopt_fetched(run, kw):
    """14 Dec: the laptop folder was `git init`-ed over deployed files and never got a first commit (unborn main, no
    index), so every hourly pull aborted on 'untracked working tree files would be overwritten' and the restore step
    could not even diff against HEAD. Point main at the fetched commit with a mixed reset: the branch and index move,
    no working file is touched or deleted. Files whose content differs from GitHub then show as local changes and the
    next pull keeps them (never discards). -> (False, note): no restart, the running code is what is on disk."""
    if run(["git", "rev-parse", "--verify", "-q", "FETCH_HEAD"], **kw).returncode != 0:
        return False, "unborn branch and nothing fetched"
    r = run(["git", "reset", "-q", "--mixed", "FETCH_HEAD"], **kw)
    if r.returncode != 0:
        return False, ("adopting the fetched commit failed: %s" % (r.stderr or r.stdout or "")).strip()[-300:]
    head = (run(["git", "rev-parse", "--short=8", "HEAD"], **kw).stdout or "").strip()
    diff = [f for f in (run(["git", "diff", "--name-only"], **kw).stdout or "").splitlines() if f.strip()]
    return False, "adopted %s as the first commit; %d file%s differ from GitHub" % (
        head, len(diff), "" if len(diff) == 1 else "s")


# 17 Dec: files the laptop's own daily check (jh/doctor.py) may commit without blocking GitHub updates.
LAPTOP_ONLY_FILES = ("docs/DAILY_CHECK_LOG.md",)


def _blob(run, kw, rev, f):
    out = (run(["git", "ls-tree", rev, "--", f], **kw).stdout or "").split()
    return out[2] if len(out) >= 3 else ""


def _github_had(run, kw, base, f, blob):
    """18 Dec: the 17 Dec laptop check committed deployed build 2026-12-16.1 files; GitHub then moved to 17.1, so
    those files no longer equalled FETCH_HEAD and blocked every merge ("laptop-only changes: jh/__init__.py,
    web/app.js"). A laptop version GitHub itself had at some commit since the merge base is an old deploy copy,
    not a local fix: GitHub's newer version wins."""
    revs = (run(["git", "rev-list", "%s..FETCH_HEAD" % base, "--", f], **kw).stdout or "").split()
    return any(_blob(run, kw, rev, f) == blob for rev in revs[:50])


def _take_github_side(run, kw, superseded, r):
    """Merge stopped on conflicts: if every conflicted file is a superseded deploy copy, take GitHub's side of each
    and finish the merge; otherwise leave r (failed) so the caller aborts."""
    if run(["git", "rev-parse", "--verify", "-q", "MERGE_HEAD"], **kw).returncode != 0:
        return r
    conflicted = [f.strip() for f in (run(["git", "diff", "-z", "--name-only", "--diff-filter=U"], **kw).stdout
                                      or "").split("\0") if f.strip()]
    if not conflicted or any(f not in superseded for f in conflicted):
        return r
    for f in conflicted:
        run(["git", "checkout", "--theirs", "--", f], **kw)
        run(["git", "add", "--", f], **kw)
    done = run(["git", "commit", "--no-edit", "-q"], **kw)
    return done if done.returncode != 0 else subprocess.CompletedProcess(done.args, 0, "", "")


def _merge_laptop_log(run, kw, root):
    """17 Dec: the laptop's daily check commits its log (and, on 17 Dec, the files a deploy had copied in) on the
    laptop and never pushes, so main diverged from GitHub and every hourly `pull --ff-only` failed ("Not possible to
    fast-forward"), 16 Dec 14:24 onwards. When every file the laptop-only commits changed is either its own log
    (LAPTOP_ONLY_FILES) or already identical to GitHub's version, merging GitHub in brings exactly GitHub's code plus
    the laptop log. Any other laptop-only change (a real local fix) -> nothing is merged, only logged. A merge that
    stops (conflict, local edits) is aborted. -> (merged, note)."""
    if run(["git", "rev-parse", "--verify", "-q", "FETCH_HEAD"], **kw).returncode != 0:
        return False, "diverged from GitHub and nothing fetched"
    base = (run(["git", "merge-base", "HEAD", "FETCH_HEAD"], **kw).stdout or "").strip()
    if not base:
        return False, "diverged from GitHub with no common commit"
    names = (run(["git", "diff", "-z", "--name-only", base, "HEAD"], **kw).stdout or "").split("\0")
    other, superseded = [], []
    for f in (n.strip() for n in names):
        if not f or f.replace("\\", "/") in LAPTOP_ONLY_FILES:
            continue
        mine = _blob(run, kw, "HEAD", f)
        if mine == _blob(run, kw, "FETCH_HEAD", f):
            continue
        if mine and _github_had(run, kw, base, f, mine):
            superseded.append(f)
            continue
        other.append(f)
    if other:
        return False, "diverged from GitHub; laptop-only changes not on GitHub: %s" % ", ".join(other[:5])
    merge = ["git", "merge", "--no-edit", "-q", "-m", "Merge GitHub into the laptop check log", "FETCH_HEAD"]
    r = run(merge, **kw)
    if r.returncode != 0 and "would be overwritten" in ((r.stderr or "") + (r.stdout or "")):
        restored, kept = _restore_deployed(run, kw, root)      # deploy copies equal to GitHub's version
        if restored and not kept:
            r = run(merge, **kw)
    if r.returncode != 0 and superseded:
        r = _take_github_side(run, kw, superseded, r)
    if r.returncode != 0:
        if run(["git", "rev-parse", "--verify", "-q", "MERGE_HEAD"], **kw).returncode == 0:
            run(["git", "merge", "--abort"], **kw)
        return False, ("merging GitHub into the laptop log failed: %s" % (r.stderr or r.stdout or "")).strip()[-300:]
    return True, "merged"


def git_pull(root=None, timeout=120, run=None):
    """(changed, note): `git pull --ff-only origin <branch>` in the app folder. Never discards local edits; merges only
    when the laptop's own commits hold nothing but its check log or files equal to GitHub's (17 Dec). 10 Dec: the laptop's main had no upstream, so a plain `git pull` failed every hour; files a deploy copied
    in that already match GitHub no longer block the pull."""
    root = Path(root or ROOT)
    if not (root / ".git").exists() or not (run or shutil.which("git")):
        return False, "not a git checkout"
    run = run or subprocess.run
    kw = {"cwd": str(root), "capture_output": True, "text": True, "timeout": timeout,
          "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
    try:
        before = run(["git", "rev-parse", "HEAD"], **kw).stdout.strip()
        br = (run(["git", "symbolic-ref", "--short", "-q", "HEAD"], **kw).stdout or "").strip() or "main"
        pull = ["git", "pull", "--ff-only", "--quiet", "origin", br]
        r = run(pull, **kw)
        if r.returncode != 0 and "would be overwritten" in ((r.stderr or "") + (r.stdout or "")):
            if run(["git", "rev-parse", "--verify", "-q", "HEAD"], **kw).returncode != 0:
                return _adopt_fetched(run, kw)
            restored, kept = _restore_deployed(run, kw, root)
            if restored and not kept:
                r = run(pull, **kw)
        err = ((r.stderr or "") + (r.stdout or "")).lower()
        if r.returncode != 0 and ("not possible to fast-forward" in err or "diverg" in err):
            merged, note = _merge_laptop_log(run, kw, root)
            if not merged:
                return False, note
            r = subprocess.CompletedProcess(pull, 0, "", "")
        after = run(["git", "rev-parse", "HEAD"], **kw).stdout.strip()
        if r.returncode == 0 and after == before and err:
            r = subprocess.CompletedProcess(pull, 1, "", err)       # "merged" but HEAD did not move
    except Exception as e:
        return False, "%s: %s" % (type(e).__name__, e)
    if r.returncode != 0:
        return False, (r.stderr or r.stdout or "git pull failed").strip()[-300:]
    return (bool(after) and after != before), after[:8]


def git_pull_tick(state, now=None, **kw):
    """At most once an hour: pull; -> the new commit (short) when the code changed, else None."""
    now = time.time() if now is None else now
    if now - state.get("git_pull_at", 0) < PULL_EVERY_S:
        return None
    state["git_pull_at"] = now
    changed, note = git_pull(**kw)
    state["git_pull_last"] = "%s %s: %s" % (time.strftime("%d %b %H:%M", time.localtime(now)),
                                            "updated" if changed else "no update", note)
    if not changed and note and note != "not a git checkout" and len(note) != 8:
        log.warning("git pull: %s", note)
    return note if changed else None
