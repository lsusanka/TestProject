#!/usr/bin/env python3
"""Lean project panel: a small web server that runs on your own computer.

It shows one page with the state of a Lean project that is kept in Git and
on GitHub, and it runs a fixed set of Git and Lean commands when a button on
that page is pressed.  Every command it runs is shown on the page.

Standard library only.  Python 3.8 or later.
Start it with:   python3 panel/panel.py        (from the project folder)
"""
import calendar
import collections
import email.utils
import hashlib
import hmac
import json
import os
import re
import secrets
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import unicodedata
import platform
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs, quote, unquote

VERSION = "0.10.1 (31 December 2026)"
PROGRAM = os.path.abspath(__file__)
HERE = os.path.dirname(PROGRAM)
PAGE_DIR = os.path.join(HERE, "page")
STANDARD_AXIOMS = ("propext", "Classical.choice", "Quot.sound")
EDITABLE = (".lean", ".md", ".txt")
VIEWABLE = EDITABLE + (".toml", ".json", ".yml", ".yaml")
MAX_FILE = 2 * 1024 * 1024
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/editor.bundle.js": ("editor.bundle.js", "text/javascript; charset=utf-8"),
    "/abbreviations.json": ("abbreviations.json", "application/json; charset=utf-8"),
}


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------

_SECRETS = [
    (re.compile(r"(https?://)[^/\s:@]+(?::[^/\s@]*)?@"), r"\1***@"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{6,}"), "gh*_***"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{6,}"), "github_pat_***"),
]


def redact(text):
    """Remove anything that looks like a credential before text is shown or copied."""
    for pat, rep in _SECRETS:
        text = pat.sub(rep, text)
    return text


def tail(text, lines=60, chars=6000):
    parts = text.rstrip("\n").split("\n")
    if len(parts) > lines:
        parts = ["... (%d earlier lines not shown)" % (len(parts) - lines)] + parts[-lines:]
    out = "\n".join(parts)
    if len(out) > chars:
        out = "... " + out[-chars:]
    return out


def utf16_len(s):
    return len(s.encode("utf-16-le")) // 2


def utf16_to_index(s, col):
    """Convert a column counted in UTF-16 units (as Lean and browsers count) to a Python index."""
    n = 0
    for i, ch in enumerate(s):
        if n >= col:
            return i
        n += 2 if ord(ch) > 0xFFFF else 1
    return len(s)


def child_env(for_git=False):
    env = dict(os.environ)
    parts = [p for p in env.get("PATH", "").split(os.pathsep) if p]
    elan = os.path.join(os.path.expanduser("~"), ".elan", "bin")
    if os.path.isdir(elan) and elan not in parts:
        parts.insert(0, elan)
    for extra in ("/usr/local/bin", "/opt/homebrew/bin"):
        if os.path.isdir(extra) and extra not in parts:
            parts.append(extra)
    env["PATH"] = os.pathsep.join(parts)
    if for_git:
        # Git must never stop to ask a question in a window nobody can see.
        env["GIT_TERMINAL_PROMPT"] = "0"
        env["GCM_INTERACTIVE"] = "never"
        env["GIT_EDITOR"] = "true"
        env["GIT_PAGER"] = "cat"
        env["LC_ALL"] = "C"
        for k in ("GIT_ASKPASS", "SSH_ASKPASS"):
            env.pop(k, None)
    return env


def run(argv, cwd, env=None, timeout=60, shown=None, stdin=None):
    """Run one program and wait for it.  Never uses a shell.  `stdin`: bytes for its standard input;
    they are in no record of the run."""
    t0 = time.time()
    res = {"argv": argv, "shown": shown or " ".join(shlex.quote(a) for a in argv),
           "code": None, "out": "", "err": "", "timed_out": False}
    try:
        p = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL if stdin is None else subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             start_new_session=(os.name == "posix"))
    except OSError as e:
        res.update(code=127, err="%s could not be started: %s" % (argv[0], e))
        res["seconds"] = 0.0
        return res
    try:
        out, err = p.communicate(input=stdin, timeout=timeout)
    except subprocess.TimeoutExpired:
        res["timed_out"] = True
        try:
            if os.name == "posix":
                os.killpg(p.pid, signal.SIGKILL)
            else:
                p.kill()
        except OSError:
            pass
        out, err = p.communicate()
    res["code"] = p.returncode
    res["out"] = out.decode("utf-8", "replace")
    res["err"] = err.decode("utf-8", "replace")
    if res["timed_out"]:
        res["err"] += "\n(stopped by the panel: no answer after %d seconds)" % timeout
    res["seconds"] = round(time.time() - t0, 2)
    return res


def sha1_text(data):
    return hashlib.sha1(data).hexdigest()


def iso_epoch(text):
    """GitHub's times, such as 2026-12-25T21:53:48Z, as seconds since 1970.  None when unreadable."""
    try:
        return calendar.timegm(time.strptime(text, "%Y-%m-%dT%H:%M:%SZ"))
    except (TypeError, ValueError):
        return None


def span(seconds):
    """A length of time in words: 45 s, 1 min 32 s, 2 h 5 min."""
    s = int(round(max(0, seconds)))
    if s < 60:
        return "%d s" % s
    if s < 3600:
        return "%d min %d s" % (s // 60, s % 60)
    return "%d h %d min" % (s // 3600, s % 3600 // 60)


def kill_group(p):
    """Stop a program together with the programs it started."""
    try:
        if os.name == "posix":
            os.killpg(p.pid, signal.SIGKILL)
        else:
            p.kill()
    except OSError:
        pass


def mathlib_phase(line):
    """What a line of `lake exe cache get` says about its progress, in plain words.
    Returns (text, percent or None), or None when the line says nothing about it."""
    m = re.search(r"Downloaded: (\d+) file\(s\) \[attempted (\d+)/(\d+) = (\d+)%\]?(?:, (\d+) download)?", line)
    if m:
        lost = ", %s did not arrive" % m.group(5) if m.group(5) else ""
        return ("Downloaded %s of %s files%s" % (m.group(1), m.group(3), lost), int(m.group(4)))
    m = re.search(r"Attempting to download (\d+) file", line)
    if m:
        return ("Downloading %s files …" % m.group(1), 0)
    if re.search(r"No files to download", line):
        return ("Nothing to download: the files were fetched earlier", None)
    if re.search(r"[Dd]ecompress|[Uu]npack", line):
        return ("Unpacking the files …", None)
    if re.search(r"Completed successfully", line):
        return ("Finishing …", None)
    if re.search(r"materializing|cloning|fetching revision|checking out revision", line):
        return ("Copying Mathlib's source from GitHub …", None)
    if re.search(r"\[\d+/\d+\] (Built|Building|Compiling|Linking|Replayed|Running)", line):
        return ("Preparing …", None)
    return None


# --------------------------------------------------------------------------
# The panel's own version: the one running, and the one on the disk
# --------------------------------------------------------------------------

def version_key(version):
    """'0.7 (26 December 2026)' gives (0, 7), for comparing; None when no number leads the text."""
    m = re.match(r"\s*(\d+(?:\.\d+)*)", version or "")
    return tuple(int(x) for x in m.group(1).split(".")) if m else None


_disk_version = [None, None]          # (what the file looked like, the version read from it)


def version_on_disk():
    """The version named in the program's file as it stands on the disk now.

    The running program keeps the version it was started with.  "Get latest", or a change of
    branch, can put another panel.py in its place meanwhile; this is how the panel notices."""
    try:
        st = os.stat(PROGRAM)
        seen = (PROGRAM, st.st_ino, st.st_mtime, st.st_size)
        if _disk_version[0] != seen:
            found = None
            with open(PROGRAM, "r", encoding="utf-8", errors="replace") as f:
                for i, line in enumerate(f):
                    m = re.match(r'VERSION\s*=\s*"([^"]+)"', line)
                    if m:
                        found = m.group(1)
                        break
                    if i > 200:
                        break
            _disk_version[0], _disk_version[1] = seen, found
        return _disk_version[1]
    except OSError:
        return None


def newer_version():
    """The version on the disk if it is newer than the one running, else None."""
    disk = version_on_disk()
    a, b = version_key(disk), version_key(VERSION)
    return disk if (a and b and a > b) else None


NEWER_PANEL = (" A newer version of the panel (%s) is on your Mac now. "
               "To use it, click Quit, then start the panel again.")


# --------------------------------------------------------------------------
# Activity: what the panel did, with the exact commands and their answers
# --------------------------------------------------------------------------

class Activity:
    def __init__(self):
        self.items = collections.deque(maxlen=80)
        self.lock = threading.Lock()
        self.seq = 0

    def add(self, label, ok, summary, commands, quiet=False, detail=None):
        cmds = []
        for c in commands:
            text = (c["out"] + ("\n" if c["out"] and c["err"] else "") + c["err"]).strip("\n")
            cmds.append({"cmd": redact(c["shown"]), "code": c["code"], "seconds": c.get("seconds"),
                         "output": redact(tail(text))})
        with self.lock:
            self.seq += 1
            entry = {"id": self.seq, "time": time.time(), "label": label, "ok": bool(ok),
                     "summary": redact(summary or ""), "commands": cmds, "quiet": quiet, "detail": detail}
            self.items.append(entry)
        return entry

    def recent(self, n=15, include_quiet=False):
        with self.lock:
            items = [e for e in self.items if include_quiet or not e["quiet"]]
        return items[-n:]


# --------------------------------------------------------------------------
# Git
# --------------------------------------------------------------------------

MATHLIB_SERVER = "https://cache.mathlib.org/"      # where `lake exe cache get` downloads from

BLOCKING = ("merge", "rebase", "cherry-pick", "revert", "bisect", "conflict", "detached", "nogit", "locked")

SITUATION_TEXT = {
    "merge": "Git is in the middle of combining two lines of work (a merge). The panel does not handle this.",
    "rebase": "Git is in the middle of replaying changes (a rebase). The panel does not handle this.",
    "cherry-pick": "Git is in the middle of copying a change (a cherry-pick). The panel does not handle this.",
    "revert": "Git is in the middle of reversing a change (a revert). The panel does not handle this.",
    "bisect": "Git is in the middle of a search through old versions (a bisect). The panel does not handle this.",
    "conflict": "Two versions of a file disagree and Git has marked the conflict inside the file. The panel does not handle this.",
    "detached": "The project is not on any branch (Git calls this a detached HEAD). The panel does not handle this.",
    "locked": "Another Git program is running in this folder, or one stopped halfway and left its lock behind.",
    "nogit": "This folder is not a Git project.",
    "diverged": "Your Mac and GitHub have each recorded changes that the other lacks.",
    "gone": "This branch is no longer on GitHub. It was probably merged and removed. Use the Branch button to switch to another branch.",
}
ASK_CLAUDE = " Nothing has been changed. Press \"Copy report for Claude\" and paste the report into your chat."


def explain_remote_error(r):
    """Turn Git's answer about a failed talk with GitHub into plain words."""
    t = (r["err"] + "\n" + r["out"]).lower()
    if r.get("timed_out"):
        return "GitHub did not answer in time. Check the internet connection and try again."
    if ("authentication failed" in t or "could not read username" in t or "terminal prompts disabled" in t
            or "invalid username or token" in t or "could not read password" in t
            or "password authentication is not supported" in t):
        return ("GitHub refused the sign-in. The token in your keychain is missing, wrong or expired. "
                "If you have no token at hand, make one at github.com/settings/tokens (classic, scope repo). "
                "Then run this line once in a terminal that stands in the project, and give your user name "
                "and the token when asked:   GIT_ASKPASS= git push -u origin HEAD   "
                "That line also sends what was waiting, and stores the token for the panel.")
    if "permission to" in t and "denied" in t or "error: 403" in t or "requested url returned error: 403" in t:
        return ("GitHub says this account may not write to the repository. "
                "The owner has to invite the account as a collaborator, or the token lacks the scope repo.")
    if "could not resolve host" in t or "failed to connect" in t or "connection timed out" in t \
            or "network is unreachable" in t or "couldn't connect" in t or "could not connect" in t:
        return "Could not reach GitHub. Check the internet connection and try again."
    if "repository not found" in t or "does not appear to be a git repository" in t:
        return "GitHub does not show this repository to you. It may be private, renamed or removed."
    if "non-fast-forward" in t or "fetch first" in t or "[rejected]" in t:
        return "GitHub has changes that your Mac does not have. Press Get latest first, then send again."
    if "protected branch" in t:
        return "GitHub refused: this branch is protected and takes changes only through a pull request."
    first = (r["err"].strip() or r["out"].strip() or "no message").splitlines()[0]
    return "Git reported a problem the panel does not recognise: " + first


class Git:
    def __init__(self, app):
        self.app = app
        self.root = app.root
        self.last_fetch = {"time": None, "ok": None, "text": "Not checked yet."}
        self._default = None
        self._identity = None
        self._identity_at = 0.0
        self._git_dir = None

    def git(self, *args, **kw):
        timeout = kw.get("timeout", 30)
        record = kw.get("record")
        argv = ["git", "-c", "core.quotepath=off", "-c", "color.ui=never", "-c", "core.askPass="] + list(args)
        shown = "git " + " ".join(shlex.quote(a) for a in args)
        env = child_env(for_git=True)
        if kw.get("background"):
            env["GIT_OPTIONAL_LOCKS"] = "0"
        r = run(argv, self.root, env=env, timeout=timeout, shown=shown, stdin=kw.get("stdin"))
        if record is not None:
            record.append(r)
        return r

    # ---- reading -------------------------------------------------------

    def git_dir(self):
        if self._git_dir is None:
            r = self.git("rev-parse", "--absolute-git-dir", background=True)
            self._git_dir = r["out"].strip() if r["code"] == 0 else None
        return self._git_dir

    def default_branch(self):
        if self._default:
            return self._default
        r = self.git("symbolic-ref", "--short", "-q", "refs/remotes/origin/HEAD", background=True)
        name = r["out"].strip()
        if r["code"] == 0 and name.startswith("origin/"):
            self._default = name[len("origin/"):]
            return self._default
        for cand in ("main", "master"):
            if self.git("rev-parse", "--verify", "-q", "refs/heads/" + cand, background=True)["code"] == 0:
                return cand
        return "main"

    def identity(self, refresh=False):
        # Read afresh every few seconds: the name may be set in a terminal while the panel runs,
        # and the Record box and the proposed branch name must not show the old one.
        if self._identity is None or refresh or time.time() - self._identity_at > 5:
            n = self.git("config", "user.name", background=True)["out"].strip()
            e = self.git("config", "user.email", background=True)["out"].strip()
            self._identity = {"name": n, "email": e}
            self._identity_at = time.time()
        return self._identity

    def remote_url(self):
        r = self.git("config", "--get", "remote.origin.url", background=True)
        return r["out"].strip() if r["code"] == 0 else ""

    def ref_exists(self, ref):
        return self.git("rev-parse", "--verify", "-q", ref + "^{commit}", background=True)["code"] == 0

    def rev(self, ref):
        r = self.git("rev-parse", "--verify", "-q", ref + "^{commit}", background=True)
        return r["out"].strip() if r["code"] == 0 else None

    def branches(self):
        r = self.git("for-each-ref", "--format=%(refname)%00%(objectname:short)%00%(committerdate:relative)%00%(subject)%00%(objectname)",
                     "refs/heads", "refs/remotes/origin", background=True)
        local, remote, remote_sha, local_sha = [], [], {}, {}
        for line in r["out"].splitlines():
            f = line.split("\0")
            if len(f) < 5:
                continue
            ref = f[0]
            item = {"sha": f[1], "when": f[2], "subject": f[3]}
            if ref.startswith("refs/heads/"):
                item["name"] = ref[len("refs/heads/"):]
                local.append(item)
                local_sha[item["name"]] = f[4]
            elif ref.startswith("refs/remotes/origin/"):
                name = ref[len("refs/remotes/origin/"):]
                if name != "HEAD":
                    item["name"] = name
                    remote.append(item)
                    remote_sha[name] = f[4]
        names = {b["name"] for b in local}
        return {"local": local, "remote_only": [b for b in remote if b["name"] not in names],
                "remote": [b["name"] for b in remote], "remote_sha": remote_sha, "local_sha": local_sha}

    def elsewhere(self, path):
        """The branches that hold a file of this name while the open branch does not have their
        changes yet: on this Mac, or on GitHub as this Mac last saw it.  A second file of the same
        name, made here, would clash with theirs when both branches go into main.
        A list of {"name", "here"}; `here`: it is the open branch itself, as it stands on GitHub.
        Empty when there is none, or when Git cannot tell."""
        r = self.git("for-each-ref", "--no-merged=HEAD", "--format=%(refname)", "refs/heads", "refs/remotes/origin", background=True)
        refs = [x for x in r["out"].splitlines() if x and x != "refs/remotes/origin/HEAD"] if r["code"] == 0 else []
        if not refs or "\n" in path:
            return []
        ask = "".join("%s:%s\n" % (ref, path) for ref in refs).encode("utf-8")
        r = self.git("cat-file", "--batch-check=%(objecttype)", stdin=ask, background=True)
        kinds = r["out"].splitlines() if r["code"] == 0 else []
        if len(kinds) != len(refs):
            return []
        b = self.git("symbolic-ref", "--short", "-q", "HEAD", background=True)
        cur, out, seen = (b["out"].strip() if b["code"] == 0 else ""), [], set()
        for ref, kind in zip(refs, kinds):
            if kind.strip() != "blob":
                continue
            remote = ref.startswith("refs/remotes/origin/")
            name = ref[len("refs/remotes/origin/"):] if remote else ref[len("refs/heads/"):]
            if name not in seen:
                seen.add(name)
                out.append({"name": name, "here": bool(remote and cur and name == cur)})
        return out

    def missing(self, shas):
        """Those of the named changes that this Mac does not hold."""
        shas = [x for x in shas if isinstance(x, str) and re.fullmatch(r"[0-9a-f]{7,64}", x)]
        if not shas:
            return set()
        r = self.git("cat-file", "--batch-check=%(objecttype)", stdin="".join(x + "^{commit}\n" for x in shas).encode("ascii"), background=True)
        kinds = r["out"].splitlines() if r["code"] == 0 else []
        if len(kinds) != len(shas):
            return set()
        return {x for x, k in zip(shas, kinds) if k.strip() != "commit"}

    def commit_time(self, sha):
        """When a change was recorded (for one merged on GitHub's page: when it was merged).  None if unknown."""
        r = self.git("log", "-1", "--format=%ct", sha, background=True)
        try:
            return int(r["out"].strip())
        except ValueError:
            return None

    def commits(self, rng, n=30):
        r = self.git("log", "-n", str(n), "--format=%h%x00%an%x00%ar%x00%s", rng, background=True)
        out = []
        for line in r["out"].splitlines():
            f = line.split("\0")
            if len(f) == 4:
                out.append({"sha": f[0], "author": f[1], "when": f[2], "subject": f[3]})
        return out

    def default_ahead(self, st):
        """What the default branch, as it stands on GitHub, holds and the branch you are on lacks.

        None on the default branch itself, and when GitHub's copy of it has not been seen.
        `count`: its changes that this branch lacks; `own`: this branch's changes that it lacks."""
        if not st.get("branch") or st.get("on_default") or not st.get("default"):
            return None
        base = "origin/" + st["default"]
        if not self.ref_exists("refs/remotes/" + base):
            return None
        c = self.git("rev-list", "--left-right", "--count", "HEAD..." + base, background=True)
        f = c["out"].split()
        if c["code"] != 0 or len(f) != 2:
            return None
        own, count = int(f[0]), int(f[1])
        return {"name": st["default"], "count": count, "own": own,
                "commits": self.commits("HEAD.." + base, n=6) if count else []}

    def waiting(self, default):
        """Branches on GitHub with changes that the default branch does not hold yet: the work that waits.

        Known from Git alone, as of the last look at GitHub.  Newest first."""
        base = "refs/remotes/origin/" + default
        if not self.ref_exists(base):
            return []
        r = self.git("for-each-ref", "--no-merged=" + base, "--sort=-committerdate",
                     "--format=%(refname)%00%(objectname)%00%(authorname)%00%(committerdate:unix)%00%(subject)",
                     "refs/remotes/origin", background=True)
        out = []
        for line in r["out"].splitlines():
            f = line.split("\0")
            if len(f) < 5 or not f[0].startswith("refs/remotes/origin/"):
                continue
            name = f[0][len("refs/remotes/origin/"):]
            if name in ("HEAD", default):
                continue
            n = self.git("rev-list", "--count", base + ".." + f[0], background=True)
            try:
                ahead = int(n["out"].strip())
            except ValueError:
                ahead = 0
            try:
                when = int(f[3])
            except ValueError:
                when = None
            out.append({"name": name, "sha": f[1], "author": f[2], "time": when, "subject": f[4], "ahead": ahead})
            if len(out) >= 20:
                break
        return out

    def status(self):
        st = {"ok": True, "branch": None, "oid": None, "upstream": None, "ahead": 0, "behind": 0,
              "gone": False, "files": [], "situation": {"code": "ok", "text": ""}}
        r = self.git("status", "--porcelain=v2", "--branch", "-z", "--untracked-files=all", background=True)
        if r["code"] != 0:
            st["ok"] = False
            st["situation"] = {"code": "nogit", "text": SITUATION_TEXT["nogit"] + " " + r["err"].strip()[:300]}
            return st
        parts = r["out"].split("\0")
        i, have_ab, conflict = 0, False, False
        while i < len(parts):
            p = parts[i]
            i += 1
            if not p:
                continue
            if p.startswith("# "):
                f = p.split(" ")
                if f[1] == "branch.oid":
                    st["oid"] = f[2]
                elif f[1] == "branch.head":
                    st["branch"] = None if f[2] == "(detached)" else f[2]
                elif f[1] == "branch.upstream":
                    st["upstream"] = f[2]
                elif f[1] == "branch.ab":
                    st["ahead"], st["behind"], have_ab = int(f[2][1:]), int(f[3][1:]), True
                continue
            tag = p[0]
            if tag == "1":
                f = p.split(" ", 8)
                self._add_file(st, f[8], f[1])
            elif tag == "2":
                f = p.split(" ", 9)
                orig = parts[i] if i < len(parts) else ""
                i += 1
                self._add_file(st, f[9], f[1], orig)
            elif tag == "u":
                f = p.split(" ", 10)
                conflict = True
                st["files"].append({"path": f[10], "kind": "conflict"})
            elif tag == "?":
                self._add_file(st, p[2:], "??")
        st["default"] = self.default_branch()
        st["on_default"] = st["branch"] is not None and st["branch"] == st["default"]
        if st["upstream"] and not have_ab:
            st["gone"] = True
        if st["branch"] and not st["upstream"] and self.ref_exists("refs/remotes/origin/" + st["branch"]):
            # Same name exists on GitHub but Git was not told to follow it: compare by hand.
            up = "origin/" + st["branch"]
            c = self.git("rev-list", "--left-right", "--count", "HEAD..." + up, background=True)
            f = c["out"].split()
            if c["code"] == 0 and len(f) == 2:
                st["upstream"], st["ahead"], st["behind"] = up, int(f[0]), int(f[1])
        # Situations in which the panel refuses to act.
        code = "ok"
        gd = self.git_dir()
        if gd:
            for name, what in (("MERGE_HEAD", "merge"), ("rebase-merge", "rebase"), ("rebase-apply", "rebase"),
                               ("CHERRY_PICK_HEAD", "cherry-pick"), ("REVERT_HEAD", "revert"), ("BISECT_LOG", "bisect")):
                if os.path.exists(os.path.join(gd, name)):
                    code = what
                    break
            lock = os.path.join(gd, "index.lock")
            try:
                if code == "ok" and os.path.exists(lock) and time.time() - os.path.getmtime(lock) > 15:
                    code = "locked"
            except OSError:
                pass
        if code == "ok" and conflict:
            code = "conflict"
        if code == "ok" and st["branch"] is None:
            code = "detached"
        if code == "ok" and st["gone"]:
            code = "gone"
        if code == "ok" and st["ahead"] > 0 and st["behind"] > 0:
            code = "diverged"
        if code != "ok":
            st["situation"] = {"code": code, "text": SITUATION_TEXT[code]}
        return st

    @staticmethod
    def _add_file(st, path, xy, orig=None):
        base = os.path.basename(path)
        if base == ".DS_Store" or base.startswith(".panel-save-"):
            return
        if xy == "??" or "A" in xy:
            kind = "new"
        elif "D" in xy:
            kind = "deleted"
        elif "R" in xy or "C" in xy:
            kind = "renamed"
        else:
            kind = "edited"
        item = {"path": path, "kind": kind}
        if orig:
            item["orig"] = orig
        st["files"].append(item)

    def tracked_files(self):
        r = self.git("ls-files", "-z", "-co", "--exclude-standard", background=True)
        return [p for p in r["out"].split("\0") if p]

    def diff(self, path=None):
        args = ["diff", "--no-ext-diff", "HEAD", "--"]
        if path:
            args.append(path)
        r = self.git(*args, background=True)
        text = r["out"]
        st = self.status()
        for f in st["files"]:
            if f["kind"] == "new" and (path is None or f["path"] == path):
                full = os.path.join(self.root, f["path"])
                try:
                    with open(full, "rb") as fh:
                        body = fh.read(200000).decode("utf-8", "replace")
                except OSError:
                    body = ""
                if not any(line.startswith("+++ b/" + f["path"]) for line in text.splitlines()):
                    text += "\nnew file: %s\n" % f["path"] + "".join("+" + l + "\n" for l in body.split("\n"))
        return text[:300000]

    # ---- actions (each appends the commands it ran to `rec`) -----------

    def fetch(self, rec, background=False):
        if not self.remote_url():
            self.last_fetch = {"time": time.time(), "ok": False,
                               "text": "This project has no GitHub address (no remote named origin)."}
            return self.last_fetch
        r = self.git("fetch", "--prune", "origin", record=rec, timeout=90, background=background)
        ok = r["code"] == 0
        self.last_fetch = {"time": time.time(), "ok": ok, "text": "" if ok else explain_remote_error(r)}
        return self.last_fetch

    def _default_note(self):
        """A sentence for the end of Get latest's answer, when the default branch has moved on."""
        da = self.default_ahead(self.status())
        if not da or not da["count"]:
            return ""
        return " %s has %d change(s) that this branch lacks: see \"On GitHub\" at the left." % (da["name"], da["count"])

    def get_latest(self, rec):
        st = self.status()
        if st["situation"]["code"] in BLOCKING:
            return {"ok": False, "summary": st["situation"]["text"] + ASK_CLAUDE}
        before = set(self.branches()["remote"])
        f = self.fetch(rec)
        if not f["ok"]:
            return {"ok": False, "summary": f["text"]}
        new_br = sorted(set(self.branches()["remote"]) - before)
        extra = (" New on GitHub: branch " + ", ".join(new_br) + ".") if new_br else ""
        st = self.status()
        if st["gone"]:
            return {"ok": False, "summary": SITUATION_TEXT["gone"] + extra}
        if not st["upstream"]:
            return {"ok": True, "summary": "This branch exists only on your Mac so far, so there is nothing to bring." + extra
                    + self._default_note()}
        if st["behind"] == 0:
            return {"ok": True, "summary": "Nothing new on GitHub for this branch." + extra + self._default_note()}
        if st["ahead"] > 0:
            return {"ok": False, "offer": "replay", "summary":
                    "Not brought yet: your Mac has %d recorded change(s) that GitHub lacks, and GitHub has %d that your Mac lacks. "
                    "The panel can put yours after GitHub's, if the two sides did not change the same lines."
                    % (st["ahead"], st["behind"])}
        incoming = self.commits("HEAD.." + st["upstream"])
        r = self.git("merge", "--ff-only", st["upstream"], record=rec, timeout=60)
        if r["code"] != 0:
            if "would be overwritten" in r["err"]:
                files = [l.strip() for l in r["err"].splitlines() if l.startswith("\t")]
                return {"ok": False, "summary":
                        "GitHub has %d new change(s), but they touch %s, which you have changed on your Mac (%s). "
                        "Record or undo your own change first, then press Get latest again. Nothing has been changed."
                        % (st["behind"], "a file" if len(files) == 1 else "files", ", ".join(files) or "see below")}
            return {"ok": False, "summary": "Git could not bring the changes: "
                    + (r["err"].strip() or r["out"].strip()).splitlines()[0] + ASK_CLAUDE}
        return {"ok": True, "summary": "Brought %d change(s) from GitHub to your Mac.%s%s" % (len(incoming), extra, self._default_note()),
                "detail": {"commits": incoming}, "files_changed": True}

    def replay(self, rec):
        """Both sides changed: put my unsent recorded changes after GitHub's (git rebase).

        If the two sides changed the same lines Git cannot do it; the attempt is then
        withdrawn and everything is left exactly as it was.
        """
        st = self.status()
        if st["situation"]["code"] in BLOCKING:
            return {"ok": False, "summary": st["situation"]["text"] + ASK_CLAUDE}
        if not (st["upstream"] and st["ahead"] > 0 and st["behind"] > 0):
            return {"ok": False, "summary": "Nothing to do: your Mac and GitHub have not both changed."}
        edited = [f["path"] for f in st["files"] if f["kind"] != "new"]
        if edited:
            return {"ok": False, "summary": "Not done: you have changes that are not recorded yet (%s). "
                    "Record or undo them first. Nothing has been changed." % ", ".join(edited)}
        orig = self.rev("HEAD")
        mine, theirs = st["ahead"], st["behind"]
        r = self.git("rebase", st["upstream"], record=rec, timeout=180)
        if r["code"] == 0:
            return {"ok": True, "files_changed": True, "summary":
                    "Done: your %d recorded change(s) now come after GitHub's %d. Nothing was lost. "
                    "Press Send to GitHub when you are ready." % (mine, theirs)}
        text = r["out"] + "\n" + r["err"]
        files = sorted(set(re.findall(r"Merge conflict in (.+)", text)))
        gd = self.git_dir()
        if gd and (os.path.exists(os.path.join(gd, "rebase-merge")) or os.path.exists(os.path.join(gd, "rebase-apply"))):
            self.git("rebase", "--abort", record=rec, timeout=60)
        after = self.status()
        if self.rev("HEAD") == orig and after["situation"]["code"] == "diverged":
            why = ("both sides changed the same place in " + ", ".join(files)) if files else \
                (r["err"].strip() or r["out"].strip() or "no reason given").splitlines()[0]
            return {"ok": False, "summary": "Git could not do it by itself: %s. The attempt was withdrawn and everything is "
                    "as it was before.%s" % (why, ASK_CLAUDE.replace(" Nothing has been changed.", ""))}
        return {"ok": False, "summary": "The attempt failed and could not be withdrawn cleanly." + ASK_CLAUDE.replace(" Nothing has been changed.", "")}

    def bring_default(self, rec):
        """Bring the default branch, as it stands on GitHub, into the branch you are on (git merge).

        If the two changed the same lines Git cannot do it by itself; the attempt is then
        withdrawn and everything is left exactly as it was.
        """
        st = self.status()
        if st["situation"]["code"] in BLOCKING:
            return {"ok": False, "summary": st["situation"]["text"] + ASK_CLAUDE}
        d = st["default"]
        if st["on_default"]:
            return {"ok": False, "summary": "Nothing to do: you are on %s itself. Get latest brings its new changes." % d}
        f = self.fetch(rec)
        if not f["ok"]:
            return {"ok": False, "summary": "Not done. " + f["text"]}
        st = self.status()
        if st["situation"]["code"] in BLOCKING:
            return {"ok": False, "summary": st["situation"]["text"] + ASK_CLAUDE}
        if st["gone"]:
            return {"ok": False, "summary": SITUATION_TEXT["gone"]}
        if st["upstream"] and st["behind"] > 0:
            return {"ok": False, "summary": "Not done: GitHub has changes of this branch that your Mac lacks. "
                    "Press Get latest first, then try again. Nothing has been changed."}
        news = self.default_ahead(st)
        if news is None:
            return {"ok": False, "summary": "Not done: the panel does not see a branch named %s on GitHub." % d}
        if news["count"] == 0:
            return {"ok": True, "summary": "Nothing to bring: this branch already holds everything that %s holds on GitHub." % d}
        edited = [x["path"] for x in st["files"] if x["kind"] != "new"]
        if edited:
            return {"ok": False, "summary": "Not done: you have changes that are not recorded yet (%s). "
                    "Record or undo them first. Nothing has been changed." % ", ".join(edited)}
        if news["own"] > 0:
            ident = self.identity(refresh=True)
            if not ident["name"] or not ident["email"]:
                return {"ok": False, "summary":
                        "Not done: the result is recorded with your name, and Git does not know your name and address yet. "
                        "Run these two lines once in a terminal, with your own name and address: "
                        "git config --global user.name \"Your Name\"   and   git config --global user.email \"your-address\""}
        orig, n, branch = self.rev("HEAD"), news["count"], st["branch"]
        r = self.git("merge", "--no-edit", "-m", "Merge branch '%s' into %s" % (d, branch), "origin/" + d,
                     record=rec, timeout=180)
        if r["code"] == 0:
            if news["own"] > 0:
                how = "The result is recorded as one more change of this branch. It is on your Mac only, until you press Send to GitHub."
            else:
                how = "The branch had no changes of its own, so it now stands where %s stands." % d
                if st["upstream"]:
                    how += " On GitHub the branch is as it was, until you press Send to GitHub."
            return {"ok": True, "files_changed": True, "summary": "Brought %d change(s) from %s into %s. %s" % (n, d, branch, how)}
        text = r["out"] + "\n" + r["err"]
        gd = self.git_dir()
        begun = bool(gd) and os.path.exists(os.path.join(gd, "MERGE_HEAD"))
        if not begun and "would be overwritten" in text:
            files = [l.strip() for l in text.splitlines() if l.startswith("\t")]
            return {"ok": False, "summary":
                    "Not done: %s brings %s that you also have on your Mac, new and not recorded (%s). "
                    "Record your own, or move it out of the project, then try again. Nothing has been changed."
                    % (d, "a file" if len(files) == 1 else "files", ", ".join(files) or "see the commands")}
        files = set(re.findall(r"Merge conflict in (.+)", text))
        if begun:
            u = self.git("diff", "--name-only", "--diff-filter=U", "-z", background=True)
            files |= {p for p in u["out"].split("\0") if p}
            self.git("merge", "--abort", record=rec, timeout=60)
        after = self.status()
        if self.rev("HEAD") == orig and after["situation"]["code"] not in BLOCKING \
                and not [x for x in after["files"] if x["kind"] != "new"]:
            why = ("%s and this branch changed the same place in %s" % (d, ", ".join(sorted(files)))) if files else \
                (r["err"].strip() or r["out"].strip() or "no reason given").splitlines()[0]
            return {"ok": False, "summary": "Git could not do it by itself: %s. The attempt was withdrawn and everything is "
                    "as it was before. Bringing the two together by hand is work for VS Code or for Claude: "
                    "press \"Copy report for Claude\" and paste the report into your chat." % why}
        return {"ok": False, "summary": "The attempt failed and could not be withdrawn cleanly."
                + ASK_CLAUDE.replace(" Nothing has been changed.", "")}

    def check_branch_name(self, name):
        if not re.match(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,80}$", name or ""):
            return "Use letters, digits, hyphens, dots or slashes, starting with a letter or digit."
        if self.git("check-ref-format", "--branch", name)["code"] != 0:
            return "Git does not accept this as a branch name."
        b = self.branches()
        if name in [x["name"] for x in b["local"]] or name in b["remote"]:
            return "A branch with this name already exists."
        return None

    def suggest_branch(self, b=None):
        who = re.sub(r"[^a-z0-9]+", "-", (self.identity()["name"].split() or ["work"])[0].lower()).strip("-") or "work"
        base = "%s-%s" % (who, time.strftime("%Y-%m-%d"))
        b = b or self.branches()
        taken = {x["name"] for x in b["local"]} | set(b["remote"])
        name, k = base, 2
        while name in taken:
            name, k = "%s-%d" % (base, k), k + 1
        return name

    def new_branch(self, rec, name):
        st = self.status()
        if st["situation"]["code"] in BLOCKING:
            return {"ok": False, "summary": st["situation"]["text"] + ASK_CLAUDE}
        bad = self.check_branch_name(name)
        if bad:
            return {"ok": False, "summary": "The branch was not made. " + bad}
        r = self.git("checkout", "-b", name, record=rec)
        if r["code"] != 0:
            return {"ok": False, "summary": "Git could not make the branch: " + r["err"].strip().splitlines()[0]}
        return {"ok": True, "summary": "Now on the new branch %s. It exists only on your Mac until you send it." % name}

    def switch(self, rec, name):
        st = self.status()
        if st["situation"]["code"] in BLOCKING:
            return {"ok": False, "summary": st["situation"]["text"] + ASK_CLAUDE}
        b = self.branches()
        if name in [x["name"] for x in b["local"]]:
            r = self.git("checkout", name, "--", record=rec)
        elif name in b["remote"]:
            r = self.git("checkout", "-b", name, "--track", "origin/" + name, record=rec)
        else:
            return {"ok": False, "summary": "There is no branch named %s." % name}
        if r["code"] != 0:
            if "would be overwritten" in r["err"]:
                files = [l.strip() for l in r["err"].splitlines() if l.startswith("\t")]
                return {"ok": False, "summary":
                        "Not switched: you have changed %s, and the other branch holds a different version. "
                        "Record or undo your change first. Nothing has been changed." % (", ".join(files) or "a file")}
            return {"ok": False, "summary": "Git could not switch: " + r["err"].strip().splitlines()[0]}
        return {"ok": True, "summary": "Now on branch %s." % name, "files_changed": True}

    def record(self, rec, paths, message, new_branch=None):
        message = (message or "").strip()
        st = self.status()
        if st["situation"]["code"] in BLOCKING:
            return {"ok": False, "summary": st["situation"]["text"] + ASK_CLAUDE}
        known = {}
        for f in st["files"]:
            known[f["path"]] = f
        chosen = [p for p in (paths or []) if p in known]
        if not chosen:
            return {"ok": False, "summary": "Nothing was recorded: no changed file was selected."}
        if not message:
            return {"ok": False, "summary": "Nothing was recorded: the message is empty. Say in a few words what you changed."}
        if len(message) > 2000:
            return {"ok": False, "summary": "Nothing was recorded: the message is too long."}
        ident = self.identity(refresh=True)
        if not ident["name"] or not ident["email"]:
            return {"ok": False, "summary":
                    "Nothing was recorded: Git does not know your name and address yet. Run these two lines once in a terminal, "
                    "with your own name and address: git config --global user.name \"Your Name\"   and   "
                    "git config --global user.email \"your-address\""}
        if st["on_default"] and not new_branch:
            return {"ok": False, "summary":
                    "Nothing was recorded: you are on %s, which changes only through a pull request. "
                    "Give a name for a new branch in the Record box." % st["default"]}
        if new_branch:
            bad = self.check_branch_name(new_branch)
            if bad:
                return {"ok": False, "summary": "Nothing was recorded. " + bad}
            r = self.git("checkout", "-b", new_branch, record=rec)
            if r["code"] != 0:
                return {"ok": False, "summary": "Nothing was recorded: Git could not make the branch: "
                        + r["err"].strip().splitlines()[0]}
        allp = []
        for p in chosen:
            allp.append(p)
            if known[p].get("orig"):
                allp.append(known[p]["orig"])
        r = self.git("add", "-A", "--", *allp, record=rec)
        if r["code"] != 0:
            return {"ok": False, "summary": "Nothing was recorded: " + (r["err"].strip().splitlines() or ["git add failed"])[0]}
        r = self.git("commit", "-m", message, "--", *allp, record=rec, timeout=60)
        if r["code"] != 0:
            return {"ok": False, "summary": "Nothing was recorded: "
                    + ((r["err"].strip() or r["out"].strip()).splitlines() or ["git commit failed"])[0]}
        where = (" on the new branch %s" % new_branch) if new_branch else ""
        return {"ok": True, "summary": "Recorded%s: \"%s\" (%d file%s). It is on your Mac only, until you press Send to GitHub."
                % (where, message.splitlines()[0][:80], len(chosen), "" if len(chosen) == 1 else "s")}

    def send(self, rec):
        st = self.status()
        if st["situation"]["code"] in BLOCKING:
            return {"ok": False, "summary": st["situation"]["text"] + ASK_CLAUDE}
        if st["situation"]["code"] == "diverged":
            return {"ok": False, "summary": "Not sent: GitHub has changes that your Mac does not have. Press Get latest first."}
        if st["on_default"]:
            return {"ok": False, "summary":
                    "Not sent: you are on %s, which changes only through a pull request. "
                    "Use the Branch button to start a new branch, then send that." % st["default"]}
        on_github = self.ref_exists("refs/remotes/origin/" + st["branch"])
        if on_github and st["upstream"] and st["ahead"] == 0:
            return {"ok": True, "summary": "Nothing to send: GitHub already has everything that is recorded on your Mac."
                    + (" Your edited files are not recorded yet." if st["files"] else "")}
        n = st["ahead"] if on_github else len(self.commits("origin/%s..HEAD" % st["default"], n=200))
        r = self.git("push", "-u", "origin", st["branch"], record=rec, timeout=120)
        if r["code"] != 0:
            return {"ok": False, "summary": "Not sent. " + explain_remote_error(r)}
        what = ("Sent %d recorded change%s to GitHub." % (n, "" if n == 1 else "s")) if on_github else \
            "Sent the new branch %s to GitHub (%d recorded change%s)." % (st["branch"], n, "" if n == 1 else "s")
        gh = self.app.github.data
        if gh.get("repo") and gh.get("error"):
            after = (" GitHub now rebuilds the project. The panel cannot see the result at present; "
                     "it appears on the pull request's page.")
        else:
            after = " GitHub now rebuilds the project; the result appears in the panel."
        return {"ok": True, "summary": what + after, "pushed": True}

    def undo(self, rec, paths):
        st = self.status()
        if st["situation"]["code"] in BLOCKING:
            return {"ok": False, "summary": st["situation"]["text"] + ASK_CLAUDE}
        known = {f["path"]: f for f in st["files"]}
        back = [p for p in (paths or []) if p in known and known[p]["kind"] in ("edited", "deleted")]
        left = [p for p in (paths or []) if p in known and known[p]["kind"] not in ("edited", "deleted")]
        if not back:
            return {"ok": False, "summary": "Nothing was put back." + (" New files are left alone: " + ", ".join(left) + "." if left else "")}
        r = self.git("checkout", "HEAD", "--", *back, record=rec)
        if r["code"] != 0:
            return {"ok": False, "summary": "Git could not put the files back: " + r["err"].strip().splitlines()[0]}
        msg = "Put back %d file%s as last recorded: %s." % (len(back), "" if len(back) == 1 else "s", ", ".join(back))
        if left:
            msg += " New files are left alone: " + ", ".join(left) + "."
        return {"ok": True, "summary": msg, "files_changed": True}


# --------------------------------------------------------------------------
# Lean: a client for Lean's own language server (`lake serve`)
# --------------------------------------------------------------------------

class LeanError(Exception):
    pass


class LeanClient:
    def __init__(self, root, env):
        self.root = root
        self.proc = subprocess.Popen(["lake", "serve", "--"], cwd=root, env=env, stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.wlock = threading.Lock()
        self.pending = {}
        self.next_id = 0
        self.diags = {}
        self.progress = {}
        self.dead = False
        self.stderr_tail = collections.deque(maxlen=60)
        threading.Thread(target=self._read_out, daemon=True).start()
        threading.Thread(target=self._read_err, daemon=True).start()

    def initialize(self, timeout=1800):
        r = self.request("initialize", {"processId": os.getpid(), "rootUri": "file://" + self.root,
                                        "capabilities": {}}, timeout=timeout)
        self.notify("initialized", {})
        return r

    def alive(self):
        return not self.dead and self.proc.poll() is None

    def diags_for(self, uri):
        hit = self.diags.get(uri)
        if hit is None:
            want = unquote(uri).lower()
            for k, v in list(self.diags.items()):
                if k and unquote(k).lower() == want:
                    return v
            return (None, [])
        return hit

    def progress_for(self, uri):
        hit = self.progress.get(uri)
        if hit is None:
            want = unquote(uri).lower()
            for k, v in list(self.progress.items()):
                if k and unquote(k).lower() == want:
                    return v
            return []
        return hit

    def _read_err(self):
        try:
            for line in self.proc.stderr:
                self.stderr_tail.append(line.decode("utf-8", "replace").rstrip())
        except (OSError, ValueError):
            pass

    def _read_out(self):
        out = self.proc.stdout
        try:
            while True:
                length = None
                while True:
                    line = out.readline()
                    if not line:
                        raise EOFError
                    line = line.strip()
                    if not line:
                        break
                    if line.lower().startswith(b"content-length:"):
                        length = int(line.split(b":")[1])
                if length is None:
                    continue
                body = out.read(length)
                if len(body) < length:
                    raise EOFError
                self._dispatch(json.loads(body.decode("utf-8")))
        except (EOFError, OSError, ValueError):
            pass
        self.dead = True
        for ev, box in list(self.pending.values()):
            box["error"] = {"message": "Lean's server stopped"}
            ev.set()

    def _dispatch(self, msg):
        if "method" in msg and "id" in msg:
            self._send({"jsonrpc": "2.0", "id": msg["id"], "result": None})
        elif "method" in msg:
            m, p = msg["method"], msg.get("params") or {}
            if m == "textDocument/publishDiagnostics":
                self.diags[p.get("uri")] = (p.get("version"), p.get("diagnostics") or [])
            elif m == "$/lean/fileProgress":
                self.progress[(p.get("textDocument") or {}).get("uri")] = p.get("processing") or []
        elif "id" in msg:
            ent = self.pending.pop(msg["id"], None)
            if ent:
                ev, box = ent
                if msg.get("error") is not None:
                    box["error"] = msg["error"]
                else:
                    box["result"] = msg.get("result")
                ev.set()

    def _send(self, obj):
        data = json.dumps(obj).encode("utf-8")
        with self.wlock:
            try:
                self.proc.stdin.write(b"Content-Length: %d\r\n\r\n" % len(data) + data)
                self.proc.stdin.flush()
            except (OSError, ValueError):
                self.dead = True
                raise LeanError("Lean's server stopped")

    def notify(self, method, params):
        self._send({"jsonrpc": "2.0", "method": method, "params": params})

    def request(self, method, params, timeout=30):
        if self.dead:
            raise LeanError("Lean's server stopped")
        with self.wlock:
            self.next_id += 1
            rid = self.next_id
        ev, box = threading.Event(), {}
        self.pending[rid] = (ev, box)
        self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        if not ev.wait(timeout):
            self.pending.pop(rid, None)
            raise TimeoutError(method)
        if "error" in box:
            raise LeanError(str((box["error"] or {}).get("message", box["error"])))
        return box.get("result")

    def close(self):
        try:
            if self.alive():
                self.request("shutdown", None, timeout=3)
                self.notify("exit", None)
        except Exception:
            pass
        for _ in range(10):
            if self.proc.poll() is not None:
                break
            time.sleep(0.1)
        if self.proc.poll() is None:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=3)
            except (OSError, subprocess.TimeoutExpired):
                pass
        self.dead = True
        for pipe in (self.proc.stdin, self.proc.stdout, self.proc.stderr):
            try:
                pipe.close()
            except (OSError, ValueError):
                pass


DECL_KW = "theorem|lemma|def|abbrev|axiom|structure|class|inductive|instance|opaque|example"
KIND_WORD = {"theorem": "theorem", "lemma": "theorem", "def": "definition", "abbrev": "definition",
             "opaque": "definition", "axiom": "axiom", "structure": "structure", "class": "structure",
             "inductive": "structure", "instance": "instance"}


def declarations(symbols, text):
    """Flatten Lean's outline of a file into a list of named results with full names."""
    lines = text.split("\n")
    out = []

    def between(a, b):
        if a["line"] >= len(lines):
            return ""
        if a["line"] == b["line"]:
            s = lines[a["line"]]
            return s[utf16_to_index(s, a["character"]):utf16_to_index(s, b["character"])]
        s = lines[a["line"]]
        chunk = [s[utf16_to_index(s, a["character"]):]] + lines[a["line"] + 1:b["line"]]
        if b["line"] < len(lines):
            e = lines[b["line"]]
            chunk.append(e[:utf16_to_index(e, b["character"])])
        return "\n".join(chunk)

    def walk(syms, ns):
        for s in syms or []:
            r = s.get("range") or {}
            sel = s.get("selectionRange") or r
            name = s.get("name") or ""
            if "start" not in r:
                continue
            if s.get("kind") == 3:
                first = lines[r["start"]["line"]] if r["start"]["line"] < len(lines) else ""
                first = first[utf16_to_index(first, r["start"]["character"]):]
                m = re.match(r"\s*(?:(?:public|private|protected|noncomputable|meta|scoped|local)\s+)*namespace\s+(\S+)", first)
                walk(s.get("children"), ns + [m.group(1)] if m else ns)
                continue
            head = between(r["start"], sel["start"])
            head = re.sub(r"/-.*?-/", " ", head, flags=re.S)
            head = re.sub(r"--[^\n]*", " ", head)
            kws = re.findall(r"(?<![\w.])(%s)(?![\w.'])" % DECL_KW, head)
            kw = kws[-1] if kws else None
            printable = bool(re.match(r"^[^\s:()\[\]{},]+$", name)) and name != "example" and kw != "example" and kw is not None
            if not printable:
                continue
            full = name[len("_root_."):] if name.startswith("_root_.") else ".".join(ns + [name])
            end_line = min((r.get("end") or r["start"])["line"], len(lines) - 1)
            out.append({"name": name, "full": full, "kw": kw, "kind": KIND_WORD.get(kw, kw),
                        "line": sel["start"]["line"], "start": r["start"]["line"], "end": end_line})
            walk(s.get("children"), ns)

    walk(symbols, [])
    return out


class Lean:
    """Keeps one file open in Lean's server and answers questions about it."""

    def __init__(self, app):
        self.app = app
        self.root = app.root
        self.lock = threading.RLock()
        self.client = None
        self.starting = None
        self.pending_client = None
        self.state = "stopped"
        self.detail = ""
        self.doc = None
        self.failed_at = 0
        self.sig = self._signature()

    def _signature(self):
        h = hashlib.sha1()
        for name in ("lean-toolchain", "lakefile.toml", "lakefile.lean", "lake-manifest.json"):
            try:
                with open(os.path.join(self.root, name), "rb") as f:
                    h.update(name.encode() + b"\0" + f.read() + b"\0")
            except OSError:
                pass
        return h.hexdigest()

    def status(self):
        c = self.client or self.pending_client
        if self.app.fetch_state["running"] and self.state == "stopped":
            return {"status": "waiting", "stderr": "",
                    "detail": "Lean starts again by itself when Mathlib's compiled files are here."}
        return {"status": self.state, "detail": self.detail,
                "stderr": redact("\n".join(list(c.stderr_tail)[-8:])) if c else ""}

    def ensure(self):
        """Start Lean's server in the background if it is not running.  True when ready."""
        with self.lock:
            if self.app.fetch_state["running"]:
                # Lean and the fetch would both write the packages' folder; one at a time.
                return self.client is not None and self.client.alive()
            if self.client is not None and self.client.alive():
                return True
            if self.starting is not None and self.starting.is_alive():
                return False
            if self.state == "failed" and time.time() - self.failed_at < 20:
                return False
            if self.client is not None:
                self.client.close()
            self.client, self.doc = None, None
            self.state, self.detail = "starting", ""
            self.starting = threading.Thread(target=self._start, daemon=True)
            self.starting.start()
            return False

    def _start(self):
        try:
            c = LeanClient(self.root, child_env())
        except OSError as e:
            with self.lock:
                self.state, self.failed_at = "failed", time.time()
                self.detail = ("Lean's program lake could not be started (%s). Lean is normally installed by the "
                               "Lean extension of VS Code, into the folder .elan in your home folder." % e)
            return
        self.pending_client = c
        try:
            c.initialize()
        except Exception as e:
            with self.lock:
                self.state, self.failed_at = "failed", time.time()
                self.detail = "Lean's server did not start: %s. %s" % (e, " ".join(list(c.stderr_tail)[-3:]))
                self.pending_client = None
            c.close()
            return
        with self.lock:
            self.client, self.pending_client = c, None
            self.state, self.detail = "ready", ""
            self.sig = self._signature()

    def stop(self):
        with self.lock:
            for c in (self.client, self.pending_client):
                if c is not None:
                    c.close()
            self.client, self.pending_client, self.doc = None, None, None
            self.state, self.detail, self.failed_at = "stopped", "", 0

    def restart_if_project_changed(self):
        if self._signature() != self.sig:
            self.stop()
            self.sig = self._signature()
            return True
        return False

    def _mathlib_missing(self):
        info = self.app.project_info()
        return info["mathlib"] and not info["mathlib_built"]

    @staticmethod
    def _full_text(doc):
        base = doc["text"] if doc["text"].endswith("\n") else doc["text"] + "\n"
        doc["nbase"] = base.count("\n")
        if not doc["names"]:
            return base
        return base + "\n" + "".join("#print axioms %s\n" % n for n in doc["names"])

    def _push(self, doc):
        """Send the document (the user's text plus the hidden lines that ask for axioms) to Lean."""
        c = self.client
        doc["lv"] += 1
        full = self._full_text(doc)
        if not doc["opened"]:
            params = {"textDocument": {"uri": doc["uri"], "languageId": "lean4", "version": doc["lv"], "text": full},
                      "dependencyBuildMode": "never" if self._mathlib_missing() else "once"}
            c.notify("textDocument/didOpen", params)
            doc["opened"] = True
        else:
            c.notify("textDocument/didChange", {"textDocument": {"uri": doc["uri"], "version": doc["lv"]},
                                                "contentChanges": [{"text": full}]})

    def close_doc(self):
        with self.lock:
            d, c = self.doc, self.client
            self.doc = None
            if d and d["opened"] and c is not None and c.alive():
                try:
                    c.notify("textDocument/didClose", {"textDocument": {"uri": d["uri"]}})
                except LeanError:
                    pass

    def check(self, path, text, pv, line, wait):
        """Bring Lean up to date with `text` (if given) and report messages, results and goals."""
        base = {"version": pv, "done": False, "lean": None}
        if not self.ensure():
            base["lean"] = self.status()
            return base
        deadline = time.time() + max(0.2, min(wait, 25))
        try:
            with self.lock:
                c = self.client
                d = self.doc
                if d is None or d["path"] != path:
                    if text is None:
                        base.update(need_text=True, lean=self.status())
                        return base
                    self.close_doc()
                    d = {"path": path, "uri": "file://" + quote(os.path.join(self.root, path)), "text": text, "pv": pv,
                         "lv": 0, "names": [], "decls": [], "opened": False, "nbase": 0}
                    self.doc = d
                    self._push(d)
                elif text is not None and (text != d["text"] or pv != d["pv"]):
                    changed = text != d["text"]
                    d["text"], d["pv"] = text, pv
                    if changed:
                        self._push(d)
                elif pv != d["pv"]:
                    base.update(need_text=True, lean=self.status())
                    return base
            for _ in range(3):
                with self.lock:
                    if self.doc is not d or d["pv"] != pv:
                        base.update(stale=True, lean=self.status())
                        return base
                    lv = d["lv"]
                try:
                    c.request("textDocument/waitForDiagnostics", {"uri": d["uri"], "version": lv},
                              timeout=max(0.2, deadline - time.time()))
                except TimeoutError:
                    base.update(lean=self.status(), checking=self._progress(c, d),
                                messages=self._messages(c, d)[0])
                    return base
                syms = c.request("textDocument/documentSymbol", {"textDocument": {"uri": d["uri"]}}, timeout=20)
                with self.lock:
                    if self.doc is not d or d["lv"] != lv:
                        continue
                    decls = declarations(syms or [], d["text"])
                    names = [x["full"] for x in decls]
                    d["decls"] = decls
                    if names != d["names"]:
                        d["names"] = names
                        self._push(d)
                        continue
                break
            else:
                base.update(lean=self.status(), checking=self._progress(c, d), messages=self._messages(c, d)[0])
                return base
            messages, suffix = self._messages(c, d)
            base.update(done=True, lean=self.status(), messages=messages,
                        results=self._results(d, messages, suffix),
                        goals=self._goals(c, d, line) if line is not None else None)
            return base
        except TimeoutError:
            base["lean"] = self.status()
            return base
        except LeanError as e:
            with self.lock:
                if self.client is c and not c.alive():
                    self.state, self.detail = "stopped", "Lean's server stopped: %s" % e
                    base["error"] = str(e)
            base["lean"] = self.status()
            return base

    @staticmethod
    def _progress(c, d):
        rngs = c.progress_for(d["uri"])
        if rngs:
            return {"line": min(r["range"]["start"]["line"] for r in rngs) + 1}
        return {"line": None}

    @staticmethod
    def _messages(c, d):
        ver, diags = c.diags_for(d["uri"])
        nbase = d["nbase"]
        ulines = d["text"].split("\n")
        last_text = max([i for i, l in enumerate(ulines) if l.strip()] or [0])
        user, suffix = [], {}
        for g in diags:
            rng = g.get("range") or {}
            s, e = rng.get("start") or {}, rng.get("end") or {}
            sl = s.get("line", 0)
            text = g.get("message") or ""
            if sl > nbase:
                suffix[sl - nbase - 1] = text
                continue
            if "unexpected token '#print'" in text and sl >= last_text and d["names"]:
                text = text.replace("unexpected token '#print'", "unexpected end of the file")
            el, ec = e.get("line", sl), e.get("character", 0)
            if el > nbase:
                el, ec = nbase, 0
            user.append({"line": sl, "col": s.get("character", 0), "endLine": el, "endCol": ec,
                         "severity": g.get("severity", 1), "text": text[:6000]})
        user.sort(key=lambda m: (m["line"], m["col"]))
        return user, suffix

    @staticmethod
    def _results(d, messages, suffix):
        out, tainted = [], []
        lines = d["text"].split("\n")
        for k, decl in enumerate(d["decls"]):
            mine = [m for m in messages if decl["start"] <= m["line"] <= decl["end"]]
            has_error = any(m["severity"] == 1 for m in mine)
            has_sorry = any(m["severity"] == 2 and re.search(r"declaration uses .?sorry", m["text"]) for m in mine)
            axioms, known = None, False
            ans = " ".join((suffix.get(k) or "").split())
            m = re.match(r"^'.*' depends on axioms: \[(.*)\]$", ans)
            if m:
                axioms, known = [a.strip() for a in m.group(1).split(",") if a.strip()], True
            elif re.match(r"^'.*' does not depend on any axioms$", ans):
                axioms, known = [], True
            extra = [a for a in (axioms or []) if a not in STANDARD_AXIOMS and a != "sorryAx"]
            item = {"name": decl["full"], "short": decl["name"], "kind": decl["kind"], "line": decl["line"],
                    "start": decl["start"], "end": decl["end"], "axioms": axioms, "uses": []}
            body = "\n".join(lines[decl["start"]:decl["end"] + 1])
            if has_error:
                item["status"] = "error"
            elif has_sorry:
                item["status"] = "open"
            elif decl["kw"] == "axiom":
                item["status"] = "axiom"
            elif known and "sorryAx" in axioms:
                item["status"] = "rests"
                item["uses"] = [t for t in tainted
                                if re.search(r"(?<![\w.'!?])%s(?![\w'!?])" % re.escape(t), body)]
            elif known and extra:
                own = [a for a in extra if a != decl["full"] and not a.endswith("." + decl["name"])]
                item["status"] = "axioms" if own else "proved"
                item["extra"] = own
            elif known:
                item["status"] = "proved"
            else:
                item["status"] = "unknown"
            if item["status"] in ("error", "open", "rests"):
                tainted.append(decl["name"])
            out.append(item)
        return out

    def _probe(self, c, d, line, col):
        """Lean's tactic state at a place (a list of goals, or None) and the type it expects there."""
        pos = {"textDocument": {"uri": d["uri"]}, "position": {"line": line, "character": col}}
        g = c.request("$/lean/plainGoal", pos, timeout=20)
        tactic = None if g is None else (g.get("goals") or [])
        term = None
        if not tactic:
            t = c.request("$/lean/plainTermGoal", pos, timeout=20)
            term = (t or {}).get("goal") or None
        return tactic, term

    ABOUT_MAX = 12000

    def about(self, path, pv, line, col):
        """What Lean says about the name, the tactic or the expression at one place of the open file:
        for a name its statement and the comment written above it, for a tactic Lean's description
        of it, for an expression its type.  It is Lean's answer to `textDocument/hover`, the
        question an editor asks when the mouse rests on a word.  `col` counts as the editor does."""
        with self.lock:
            c, d = self.client, self.doc
            if c is None or not c.alive() or d is None or d["path"] != path or d["pv"] != pv or not d["opened"]:
                return {"stale": True}
            uri, lines = d["uri"], d["text"].split("\n")
        if not isinstance(line, int) or not isinstance(col, int) or line < 0 or line >= len(lines):
            return {"none": True}
        col = max(0, min(col, utf16_len(lines[line])))
        try:
            r = c.request("textDocument/hover", {"textDocument": {"uri": uri},
                                                 "position": {"line": line, "character": col}}, timeout=15)
        except (TimeoutError, LeanError):
            return {"stale": True}              # Lean is busy with a newer text, or has stopped: the page asks again
        said = self._said(r)
        if not said.strip():
            return {"none": True}
        out = {"text": said[:self.ABOUT_MAX], "cut": len(said) > self.ABOUT_MAX}
        try:
            a, b = r["range"]["start"], r["range"]["end"]
            a, b = (int(a["line"]), int(a["character"])), (int(b["line"]), int(b["character"]))
            if 0 <= a[0] <= b[0] < len(lines):
                out["range"] = {"line": a[0], "col": a[1], "end_line": b[0], "end_col": b[1]}
        except (TypeError, KeyError, ValueError):
            pass
        return out

    @staticmethod
    def _said(r):
        """The text of an answer to a hover, in whichever of the protocol's three shapes it comes."""
        def one(x):
            if isinstance(x, str):
                return x
            if isinstance(x, dict) and isinstance(x.get("value"), str):
                if isinstance(x.get("language"), str):
                    return "```%s\n%s\n```" % (x["language"], x["value"])
                return x["value"]
            return ""
        c = r.get("contents") if isinstance(r, dict) else None
        if isinstance(c, list):
            return "\n\n".join(t for t in map(one, c) if t)
        return one(c)

    def _goals(self, c, d, line):
        """What to show for one line: usually the state before it and the state after it.

        Lean answers by cursor position.  At the start of a line's text it gives the state
        before the line acts, at the end the state after.  Lines that prove something after
        `:=` (the steps of a calc chain, or `theorem ... := by`) are asked there instead.
        """
        lines = d["text"].split("\n")
        if line < 0 or line >= len(lines):
            return None
        s = lines[line]
        body = s.strip()
        indent = len(s) - len(s.lstrip())
        tac0, term0 = self._probe(c, d, line, indent)
        blocks = []
        assign = s.find(":=")
        after_assign = None
        if assign >= 0:
            k = assign + 2
            while k < len(s) and s[k] == " ":
                k += 1
            after_assign = utf16_len(s[:min(k, len(s))])

        def tactic_block(title, goals):
            return {"title": title, "kind": "tactic", "goals": goals}

        def term_block(title, goal):
            return {"title": title, "kind": "term", "goals": [goal]}

        # After `:=` Lean can only say what it expects at the first symbol of the proof, which
        # may be a part of the proof and not the whole.  Showing that as "the claim" would mislead.
        formula_note = {"title": "At this line", "kind": "note", "goals": [],
                        "text": "The proof after := on this line is a single formula, not a sequence of steps, "
                                "so there is no state before and after it to show. Lean's messages say whether it is accepted."}

        if re.match(r"calc\b", body) and tac0:
            blocks.append(tactic_block("The whole chain has to show", tac0))
            if after_assign is not None:
                tac1, term1 = self._probe(c, d, line, after_assign)
                if tac1:
                    blocks.append(tactic_block("The first step has to show", tac1))
        elif tac0:
            tac_end, term_end = self._probe(c, d, line, utf16_len(s))
            if tac_end is not None and tac_end == tac0:
                blocks.append(tactic_block("Before and after this line (the line changes nothing)", tac0))
            else:
                blocks.append(tactic_block("Before this line", tac0))
                if tac_end is not None:
                    blocks.append(tactic_block("After this line", tac_end))
                elif term_end:
                    blocks.append(term_block("After this line", term_end))
        elif after_assign is not None and body:
            tac1, term1 = self._probe(c, d, line, after_assign)
            if tac1:
                blocks.append(tactic_block("To be shown after := on this line", tac1))
                tac_end, _ = self._probe(c, d, line, utf16_len(s))
                if tac_end is not None and tac_end != tac1:
                    blocks.append(tactic_block("After this line", tac_end))
            elif term1:
                blocks.append(formula_note)
            elif tac0 is not None:
                blocks.append(tactic_block("At this line", []))
        elif tac0 is not None:
            blocks.append(tactic_block("At this line", []))
        elif term0 and body:
            blocks.append(term_block("Lean expects, at the first symbol of this line", term0))
        return {"line": line, "blocks": blocks}


# --------------------------------------------------------------------------
# GitHub: its public information, read with curl; and one request that changes something
# --------------------------------------------------------------------------
#
# Everything here reads, with one exception: the merge of a pull request, which the panel asks of
# GitHub only when the person clicks Merge and confirms (see App.merge_pull).

# GitHub answers only so many requests for its public information: 60 an hour from one internet
# address when nobody is signed in, and everyone at that address shares them.  An answer of "nothing
# has changed" counts as well.  So the panel reads seldom, keeps GitHub's own count of what is left,
# and when GitHub names a time before which it will not answer, the panel stays away until then.
GH_IDLE = 600                # of the panel's own accord, while its page is shown: every ten minutes
GH_BACK = 60                 # when the person comes back to the page, unless it looked this recently ...
GH_BACK_LOW = 300            # ... or this recently, once fewer than GH_COMFORT readings are left
GH_COMFORT = 30
GH_RESERVE = 15              # the hour's last readings are kept for Get latest and Send
GH_AGAIN = 20                # Get latest right after a look needs no second one; nor does a return from GitHub's pages
GH_RETRY = (60, 120, 300, 600)      # after a look that did not reach GitHub, or a refusal that names no time
# Signed with the person's token, readings are counted for the person: 5,000 an hour.  Then the panel
# can afford to look more often.
GH_AMPLE = 1000              # an allowance of at least this many an hour, with at least GH_AMPLE_LEFT left, is ample
GH_AMPLE_LEFT = 200
GH_IDLE_AMPLE = 120          # of its own accord, while its page is shown: every two minutes
GH_BACK_AMPLE = 10           # when the person comes back to the page, unless it looked this recently
GH_AGAIN_AMPLE = 5
GH_SECOND = 30               # and once more this long after a return from GitHub's own pages
GH_WATCH_AMPLE = (10, 180, 30)      # a rebuild: every 10 seconds for three minutes, then every 30
GH_SIGN_PAUSE = 900          # Git did not answer when asked for the token: not asked again for a quarter of an hour
GH_WATCH_FOR = 900           # GitHub's rebuild of a change is followed for a quarter of an hour at most
GH_WATCH_BLIND = (10, 25, 45, 75, 120, 180, 240)
GH_WATCH_LATE = (12, 25, 45, 75, 120)
GH_WATCH_STEP = 120          # and never more seldom than this, so that its end shows at most two minutes late
PR_TEXT_MAX = 60000          # of a pull request's description, and of each comment, this many characters are kept
PR_COMMENTS_MAX = 100        # and this many comments and reviews
PR_MERGEABLE_PAUSE = 1.5     # seconds before GitHub is asked a second time whether a branch can be merged
GH_PULL_FRESH = 20           # showing a pull request reads the rebuilds anew when they were read longer ago than this (signed in)


def watch_times(expected=None, ample=False):
    """When to ask GitHub about its rebuild of a change, in seconds after the change was sent.

    Without an expectation: often at first, then every two minutes.  When an earlier rebuild shows how
    long one takes: once at the start, every two minutes until that long has passed, then closely.
    With an ample allowance (a sign-in): every ten seconds at first, whatever is expected."""
    if ample:
        step, until, later = GH_WATCH_AMPLE
        return list(range(step, until + 1, step)) + list(range(until + later, GH_WATCH_FOR, later))
    if not expected or expected <= 0:
        times = list(GH_WATCH_BLIND)
    else:
        d = min(float(expected), GH_WATCH_FOR - 300.0)
        times, t = [GH_WATCH_BLIND[0]], 60
        while t < d - 15:
            times.append(t)
            t += GH_WATCH_STEP
        times += [d + late for late in GH_WATCH_LATE]
    t = times[-1] + GH_WATCH_STEP
    while t < GH_WATCH_FOR:
        times.append(t)
        t += GH_WATCH_STEP
    return sorted(set(times))


def hhmm(t):
    """A moment as the clock shows it, rounded up to the minute: what begins at 08:44:31 is promised for 08:45."""
    return time.strftime("%H:%M", time.localtime(t + 59))


class GitHub:
    def __init__(self, app):
        self.app = app
        self.api = os.environ.get("PANEL_GITHUB_API", "https://api.github.com").rstrip("/")
        self.cache = {}
        self.lock = threading.Lock()
        # "seen": when the pull requests and the rebuilds were last read together; "runs_seen": the rebuilds.
        self.data = {"repo": None, "url": None, "checked": None, "error": "Not checked yet.", "prs": [], "runs": [],
                     "seen": None, "runs_seen": None}
        self.rate = {"limit": None, "left": None, "until": None}      # GitHub's own count, from its answers
        self.wait_until = 0             # GitHub has said: not before this time
        self.wait_kind = None           # "hour": the hour's readings are used up; "asked": GitHub asked for a pause
        self.wait_due = False           # a look is owed once that time has come
        self.refusals = 0               # refusals in a row that named no time
        self.misses = 0                 # looks in a row that did not reach GitHub
        self.asks = 0                   # how often this panel has asked GitHub since it started
        self.asked = collections.deque(maxlen=600)       # when this panel asked GitHub, for the report
        self.readings = collections.deque(maxlen=60)     # (when, what, GitHub's answer, signed or not), for the report
        self.signed = False             # GitHub's last answer was to a signed reading
        self.unsigned_why = None        # why the readings are not signed, in words for the person
        self.sign_trouble = False       # ... and that reason is one the person should see on the page
        self.sign_off_until = 0         # Git did not answer: it is not asked again before this time
        self.refused = None             # a digest of the token that GitHub refused, so that it is not offered again

    def repo(self):
        url = self.app.git.remote_url()
        m = re.search(r"github\.com[:/]+([^/\s]+)/([^/\s]+?)(?:\.git)?/?$", url)
        return (m.group(1), m.group(2)) if m else None

    # ---- the sign-in -----------------------------------------------------
    #
    # Git keeps the person's GitHub token (on a Mac in the keychain) and uses it for Get latest and
    # Send.  The panel asks Git for it each time it reads, hands it to GitHub with that reading, and
    # forgets it.  A signed reading is counted for the person (5,000 an hour), not for the internet
    # address (60 an hour, shared by everyone there).  The token goes to api.github.com and nowhere
    # else.  It is never written to a file, never put on a command line or into the environment of a
    # program, never shown on the page and never put into a report.

    def may_sign(self):
        """The token goes to GitHub alone: to api.github.com, over https."""
        u = urlparse(self.api)
        return u.scheme == "https" and u.hostname == "api.github.com" and u.port in (None, 443)

    def _token(self, now):
        """Ask Git for the GitHub token that it keeps.  None when the reading is to go unsigned;
        self.unsigned_why then says why."""
        if not self.may_sign():
            self.unsigned_why = "This panel does not read from api.github.com."
            return None
        if now < self.sign_off_until:
            return None                                     # (Git did not answer a while ago: unsigned_why stands)
        # The question is put as Git itself puts it before Get latest: for github.com, with the project's
        # path, and for the person whom the project's address names, if it names one.
        rp = self.repo()
        who = re.match(r"https://([A-Za-z0-9][A-Za-z0-9-]{0,38})@github\.com/", self.app.git.remote_url() or "")
        ask = ("protocol=https\nhost=github.com\n" + ("username=%s\n" % who.group(1) if who else "")
               + ("path=%s/%s.git\n" % rp if rp else "") + "\n")
        r = run(["git", "-c", "core.askPass=", "credential", "fill"], self.app.root, env=child_env(for_git=True),
                timeout=10, stdin=ask.encode("utf-8"), shown="git credential fill")
        token = None
        if r["code"] == 0:
            for line in r["out"].splitlines():
                if line.startswith("password="):
                    token = line[len("password="):]
        late = r["timed_out"]
        r.clear()                                           # nothing of Git's answer is kept
        if late:
            self.sign_off_until = now + GH_SIGN_PAUSE
            self.unsigned_why, self.sign_trouble = "Git did not answer when the panel asked it for the GitHub token.", True
            return None
        if not token:
            self.unsigned_why, self.sign_trouble = "Git keeps no GitHub token on this Mac.", False
            return None
        if not re.fullmatch(r"[A-Za-z0-9_.~+/=-]{8,400}", token):
            self.unsigned_why, self.sign_trouble = "What Git keeps as the password for GitHub does not look like a token.", True
            return None
        if self._digest(token) == self.refused:
            return None                                     # GitHub refused this very token: not offered a second time
        self.unsigned_why, self.sign_trouble = None, False
        return token

    @staticmethod
    def _digest(token):
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    def ample(self, now=None):
        """GitHub's count shows an allowance in the thousands: that of a signed-in person."""
        c = self.left(now)
        return bool(c) and (c[1] or 0) >= GH_AMPLE and c[0] >= GH_AMPLE_LEFT

    # ---- GitHub's limit --------------------------------------------------

    def left(self, now=None):
        """GitHub's count as it stands: (readings left, of how many, until when).  None when it is not
        known, or when the hour it belonged to is over."""
        now = time.time() if now is None else now
        r = self.rate
        if r["left"] is None or not r["until"] or now >= r["until"]:
            return None
        return r["left"], r["limit"], r["until"]

    def sparing(self, now=None):
        """Few readings are left: the panel then looks only when the person asks for it."""
        c = self.left(now)
        return bool(c) and c[0] < GH_RESERVE

    def comfortable(self, now=None):
        c = self.left(now)
        return not c or c[0] >= GH_COMFORT

    def _note_rate(self, headers, now):
        """Keep GitHub's count from one of its answers.  True when the answer carried it."""
        try:
            limit, left, reset = (int(headers[k]) for k in ("x-ratelimit-limit", "x-ratelimit-remaining", "x-ratelimit-reset"))
        except (KeyError, ValueError):
            return False
        theirs = now
        try:
            theirs = email.utils.parsedate_to_datetime(headers["date"]).timestamp()      # the time by GitHub's clock
        except (KeyError, TypeError, ValueError, OverflowError):
            pass
        # GitHub gives the end of the hour by its own clock; this Mac's clock may differ.
        self.rate = {"limit": limit, "left": left, "until": now + min(3700.0, max(0.0, reset - theirs))}
        return True

    def _wait(self, until, kind):
        self.wait_until = until + 2
        self.wait_kind = kind
        self.wait_due = True

    @staticmethod
    def _said(raw):
        try:
            return str(json.loads(raw.decode("utf-8")).get("message", "")).lower()
        except (ValueError, AttributeError):
            return ""

    def _is_limit(self, code, headers, raw):
        """GitHub's refusal is about how often it is asked, not about who asks."""
        return (headers.get("retry-after", "").isdigit() or headers.get("x-ratelimit-remaining") == "0"
                or code == "429" or "rate limit" in self._said(raw))

    def _refused(self, code, headers, raw, counted, now):
        """GitHub refused to answer.  If it did so because of its limit, note until when the panel must
        stay away and return True."""
        after = headers.get("retry-after", "")
        if after.isdigit():
            self._wait(now + min(3700, int(after)), "asked")
            return True
        said = self._said(raw)
        used_up = headers.get("x-ratelimit-remaining") == "0"
        if used_up and counted:
            self._wait(self.rate["until"], "hour")
            return True
        if used_up or code == "429" or "rate limit" in said:
            # No time was named: at least a minute, and longer each time it happens again.
            self.refusals += 1
            self._wait(now + GH_RETRY[min(self.refusals, len(GH_RETRY)) - 1], "asked")
            return True
        return False

    def wait_text(self):
        at = hhmm(self.wait_until)
        if self.wait_kind == "hour":
            n = self.rate.get("limit")
            whose = ("for one signed-in person" if (n or 0) >= GH_AMPLE
                     else "from one internet address, counting everyone at that address")
            return ("GitHub limits how often its public information may be read: %s %s. This hour's readings are "
                    "used up. GitHub answers again at %s, and the panel will look then. Get latest and Send are not affected."
                    % ("%d times an hour" % n if n else "only so many times an hour", whose, at))
        return ("GitHub limits how often its public information may be read, and has asked the panel to wait. "
                "The panel will look again at %s. Get latest and Send are not affected." % at)

    # ---- reading ---------------------------------------------------------

    def _get(self, path, now=None, token=None):
        url = self.api + path
        began = time.time()
        if token and self._digest(token) == self.refused:
            token = None                                    # GitHub refused this sign-in a moment ago
        etag, cached = self.cache.get(url, (None, None))
        with tempfile.TemporaryDirectory(prefix="lean-panel-") as tmp:
            hdr, body = os.path.join(tmp, "h"), os.path.join(tmp, "b")
            argv = ["curl", "-sS", "-m", "20", "-D", hdr, "-o", body, "-w", "%{http_code}",
                    "-H", "Accept: application/vnd.github+json", "-H", "X-GitHub-Api-Version: 2022-11-28",
                    "-H", "User-Agent: lean-project-panel"]
            if etag:
                argv += ["-H", "If-None-Match: " + etag]
            feed = None
            if token:
                # The token reaches curl on its standard input: not on its command line, where other
                # programs on the Mac could read it, and not in a file.
                argv += ["-K", "-"]
                feed = ('header = "Authorization: Bearer %s"\n' % token).encode("ascii")
            r = run(argv + [url], self.app.root, env=child_env(), timeout=30, stdin=feed)
            feed = None
            if token:
                r["err"] = r["err"].replace(token, "(the token)")       # (curl does not repeat it; were it to, it stops here)
            if r["code"] != 0:
                self.misses += 1
                hint = ""
                if self.app.git.last_fetch.get("ok"):
                    hint = (" Git did reach GitHub, so the internet connection works. If a firewall runs on this Mac, "
                            "let the program curl reach api.github.com.")
                raise RuntimeError("Could not reach GitHub's public information (%s).%s"
                                   % ((r["err"].strip().splitlines() or ["curl failed"])[-1][:200], hint))
            code = r["out"].strip()[-3:]
            headers = {}
            try:
                with open(hdr, "r", encoding="utf-8", errors="replace") as f:
                    for line in f:
                        if ":" in line:
                            k, v = line.split(":", 1)
                            headers[k.strip().lower()] = v.strip()
                with open(body, "rb") as f:
                    raw = f.read()
            except OSError:
                raw = b""
        now = (began if now is None else now) + (time.time() - began)       # the moment of GitHub's answer
        self.misses = 0
        self.asks += 1
        self.asked.append(now)
        self.readings.append((now, self._what(path), code, bool(token)))
        if token and code in ("401", "403") and not self._is_limit(code, headers, raw):
            # GitHub does not accept the sign-in that Git keeps.  Read without it, and do not offer this
            # token again: repeated refusals could make GitHub shut out the person for a while.
            self.refused = self._digest(token)
            self.unsigned_why, self.sign_trouble = ("GitHub refused the sign-in that Git keeps for it (the token may have expired). "
                                                    "The panel reads without it until Git keeps another token."), True
            return self._get(path, now, None)
        counted = self._note_rate(headers, now)
        if code in ("200", "304"):
            self.signed = bool(token)
        if code == "304" and cached is not None:
            self.refusals = 0
            return cached
        if code == "200":
            self.refusals = 0
            data = json.loads(raw.decode("utf-8"))
            if headers.get("etag"):
                self.cache[url] = (headers["etag"], data)
            return data
        if code in ("403", "429") and self._refused(code, headers, raw, counted, now):
            raise RuntimeError(self.wait_text())
        if code == "404" and token:
            raise RuntimeError("GitHub does not show this repository to the sign-in that Git keeps (the token may not "
                               "reach it). Pull requests and rebuild results cannot be shown.")
        if code == "404":
            raise RuntimeError("GitHub does not show this repository without a sign-in (it may be private). "
                               "Pull requests and rebuild results cannot be shown.")
        raise RuntimeError("GitHub answered with code %s." % code)

    @staticmethod
    def _link(url):
        return url if isinstance(url, str) and url.startswith("https://github.com/") else None

    @staticmethod
    def _what(path):
        """What a request to GitHub was about, in the words of the report."""
        bare = path.split("?")[0]
        if "/actions/runs" in bare:
            return "rebuilds"
        if re.search(r"/issues/\d+/comments$", bare):
            return "comments"
        if re.search(r"/pulls/\d+/reviews$", bare):
            return "reviews"
        if re.search(r"/pulls/\d+/merge$", bare):
            return "merge"
        if re.search(r"/pulls/\d+$", bare):
            return "one pull request"
        return "pull requests" if "/pulls" in bare else "?"

    # ---- what a pull request says ------------------------------------------
    #
    # A pull request can say what it asks of its readers: the first line of its description then
    # begins "Asked:", as in "Asked: approve the statements." or "Asked: read and merge.".  The panel
    # shows that line beside the branch.  It is the author's word and nothing more: the panel
    # neither checks it nor acts on it.

    ASKED = re.compile(r"^\s*(?:[*_]{1,2}\s*)?Asked(?:\s+of\s+you)?\s*(?:[*_]{1,2}\s*)?:\s*(?:[*_]{1,2}\s*)?(.+?)\s*$", re.I)

    @classmethod
    def asked_of(cls, body):
        """What a description asks of its readers: the rest of its first line when that line begins
        "Asked:".  None when it does not."""
        for line in (body if isinstance(body, str) else "").replace("\r\n", "\n").split("\n"):
            if not line.strip():
                continue
            m = cls.ASKED.match(line)
            if not m:
                return None
            # (shown as plain text in a box, a list and a window: without the backticks that Markdown puts around a name)
            text = re.sub(r"\s*[*_]{1,2}\s*$", "", m.group(1)).replace("`", "").strip()
            return (text[:300] or None)
        return None

    def _pr_record(self, p):
        """One open pull request, as the panel keeps it between its readings of GitHub."""
        head, base = p.get("head") or {}, p.get("base") or {}
        body = p.get("body") if isinstance(p.get("body"), str) else ""
        there = [((x.get("repo") or {}).get("full_name") or "").lower() for x in (head, base)]
        return {"number": p.get("number"), "title": p.get("title"), "url": self._link(p.get("html_url")),
                "head": head.get("ref"), "base": base.get("ref"),
                "author": (p.get("user") or {}).get("login"), "draft": bool(p.get("draft")),
                "sha": head.get("sha"),
                # its branch lies in this repository, not in someone's copy of it
                "same_repo": bool(there[0]) and there[0] == there[1],
                "created": iso_epoch(p.get("created_at")), "updated": iso_epoch(p.get("updated_at")),
                "body": body[:PR_TEXT_MAX], "asked": self.asked_of(body)}

    def refresh(self, runs_only=False, now=None):
        """Read GitHub's public information: the open pull requests and the newest rebuilds (two readings),
        or, with runs_only, the rebuilds alone (one reading).  What cannot be read stays as it was last seen."""
        rp = self.repo()
        with self.lock:
            now = time.time() if now is None else now
            if not rp:
                self.data = {"repo": None, "url": None, "checked": now, "prs": [], "runs": [], "seen": None, "runs_seen": None,
                             "error": "The project's address is not on github.com, so GitHub's side is not shown."}
                return self.data
            full = "%s/%s" % rp
            old = self.data if self.data.get("repo") in (None, full) else {}
            d = {"repo": full, "url": "https://github.com/" + full, "checked": now, "error": None,
                 "prs": old.get("prs", []), "runs": old.get("runs", []),
                 "seen": old.get("seen"), "runs_seen": old.get("runs_seen")}
            try:
                # A request that GitHub is known to refuse is not sent.
                c = self.left(now)
                if now >= self.wait_until and c and c[0] < (1 if runs_only else 2):
                    self._wait(c[2], "hour")
                if now < self.wait_until:
                    raise RuntimeError(self.wait_text())
                real = time.time()
                at = lambda: now + (time.time() - real)             # the present moment, by the caller's clock
                token = self._token(now)                            # asked of Git for this look, and forgotten after it
                prs = None
                if not runs_only:
                    prs = [self._pr_record(p) for p in self._get("/repos/%s/pulls?state=open&per_page=30" % full, at(), token) or []]
                runs = [{"branch": w.get("head_branch"), "sha": w.get("head_sha"),
                         "status": w.get("status"), "conclusion": w.get("conclusion"),
                         "url": self._link(w.get("html_url")), "created": w.get("created_at"),
                         "started": w.get("run_started_at") or w.get("created_at"),
                         "updated": w.get("updated_at"),
                         "name": w.get("name"), "event": w.get("event")}
                        for w in (self._get("/repos/%s/actions/runs?per_page=25" % full, at(), token) or {}).get("workflow_runs") or []]
                if prs is not None:
                    d["prs"], d["seen"] = prs, now
                d["runs"], d["runs_seen"] = runs, now
            except (RuntimeError, ValueError) as e:
                d["error"] = str(e)
            token = None
            self.data = d
            return d

    REVIEW_WORDS = {"approved": "approved", "changes_requested": "asked for changes", "commented": "commented", "dismissed": "review set aside"}

    def pull(self, number, comments=True, now=None):
        """One open pull request, for the page that shows it: its description, whether GitHub can
        merge it (one reading), and, with `comments`, what was written under it (two readings more).
        None when no such pull request was open at the last look.  What could not be read is said in "note"."""
        rp = self.repo()
        with self.lock:
            now = time.time() if now is None else now
            kept = next((dict(p) for p in self.data.get("prs") or [] if p.get("number") == number), None)
            if not rp or kept is None:
                return None
            full = "%s/%s" % rp
            out = dict(kept, comments=[], comments_read=False, note=None, mergeable=None, held=False, closed=None, read=now)
            if now < self.wait_until:
                out["note"] = self.wait_text()
                return out
            real = time.time()
            at = lambda: now + (time.time() - real)
            token = self._token(now)
            try:
                one = self._get("/repos/%s/pulls/%d" % (full, number), at(), token)
                if (isinstance(one, dict) and one.get("state") == "open" and one.get("mergeable") is None
                        and self.signed and not self.sparing(at())):
                    # GitHub works out whether the branch can be merged only when it is asked, and
                    # answers "not known yet" meanwhile.  One more question, a moment later.
                    time.sleep(PR_MERGEABLE_PAUSE)
                    one = self._get("/repos/%s/pulls/%d" % (full, number), at(), token)
                if isinstance(one, dict):
                    if one.get("state") and one.get("state") != "open":
                        out["closed"] = "merged" if one.get("merged") else "closed"
                    m = one.get("mergeable")
                    out["mergeable"] = m if isinstance(m, bool) else None
                    # GitHub's own word for a pull request that its rules for the branch hold back
                    out["held"] = one.get("mergeable_state") == "blocked"
                    # (the list may be a little older than this reading)
                    body = one.get("body") if isinstance(one.get("body"), str) else ""
                    out["body"], out["asked"] = body[:PR_TEXT_MAX], self.asked_of(body)
                    out["sha"] = (one.get("head") or {}).get("sha") or out.get("sha")
                    out["title"] = one.get("title") or out.get("title")
                    out["draft"] = bool(one.get("draft"))
                if comments and self.sparing(at()):
                    out["note"] = "The comments were not read: only a few of this hour's readings of GitHub are left."
                elif comments:
                    said = []
                    for c in self._get("/repos/%s/issues/%d/comments?per_page=%d" % (full, number, PR_COMMENTS_MAX), at(), token) or []:
                        said.append({"kind": "comment", "author": (c.get("user") or {}).get("login"),
                                     "time": iso_epoch(c.get("created_at")), "body": (c.get("body") or "")[:PR_TEXT_MAX]})
                    for c in self._get("/repos/%s/pulls/%d/reviews?per_page=%d" % (full, number, PR_COMMENTS_MAX), at(), token) or []:
                        state = (c.get("state") or "").lower()
                        if state in self.REVIEW_WORDS:
                            said.append({"kind": "review", "author": (c.get("user") or {}).get("login"),
                                         "time": iso_epoch(c.get("submitted_at")), "state": self.REVIEW_WORDS[state],
                                         "body": (c.get("body") or "")[:PR_TEXT_MAX]})
                    said.sort(key=lambda c: c["time"] or 0)
                    out["comments"], out["comments_read"] = said[-PR_COMMENTS_MAX:], True
            except (RuntimeError, ValueError) as e:
                out["note"] = str(e)
            token = None
            return out

    def put_merge(self, number, sha, token, rec):
        """Ask GitHub to merge the open pull request `number`, whose branch stands at the change `sha`.
        GitHub refuses when the branch has moved on from that change.  The request is signed with the
        person's token, which reaches curl on its standard input and is kept nowhere.

        Returns (GitHub's code, or None when it was not reached; its answer; curl's complaint)."""
        rp = self.repo()
        if not rp or not token or not self.may_sign():
            return None, {}, "the panel signs requests to api.github.com alone"
        url = "%s/repos/%s/%s/pulls/%d/merge" % (self.api, rp[0], rp[1], number)
        code, headers, raw = None, {}, b""
        with tempfile.TemporaryDirectory(prefix="lean-panel-") as tmp:
            hdr, body = os.path.join(tmp, "h"), os.path.join(tmp, "b")
            argv = ["curl", "-sS", "-m", "40", "-X", "PUT", "-D", hdr, "-o", body, "-w", "%{http_code}",
                    "-H", "Accept: application/vnd.github+json", "-H", "X-GitHub-Api-Version: 2022-11-28",
                    "-H", "User-Agent: lean-project-panel", "-H", "Content-Type: application/json",
                    "-d", json.dumps({"sha": sha, "merge_method": "merge"}), "-K", "-"]
            r = run(argv + [url], self.app.root, env=child_env(), timeout=50,
                    stdin=('header = "Authorization: Bearer %s"\n' % token).encode("ascii"),
                    shown="curl -X PUT %s   (asks GitHub to merge; signed with the token that Git keeps)" % url)
            r["err"] = r["err"].replace(token, "(the token)")
            if r["code"] == 0:
                code = r["out"].strip()[-3:]
                try:
                    with open(hdr, "r", encoding="utf-8", errors="replace") as f:
                        for line in f:
                            if ":" in line:
                                k, v = line.split(":", 1)
                                headers[k.strip().lower()] = v.strip()
                    with open(body, "rb") as f:
                        raw = f.read()
                except OSError:
                    raw = b""
        try:
            data = json.loads(raw.decode("utf-8")) if raw else {}
        except ValueError:
            data = {}
        if not isinstance(data, dict):
            data = {}
        now = time.time()
        if code:
            self.asks += 1
            self.asked.append(now)
            self.readings.append((now, "merge", code, True))
            self._note_rate(headers, now)
        if code == "401":
            # GitHub does not accept the sign-in that Git keeps: it is not offered again (see _get).
            self.refused = self._digest(token)
            self.unsigned_why, self.sign_trouble = ("GitHub refused the sign-in that Git keeps for it (the token may have expired). "
                                                    "The panel reads without it until Git keeps another token."), True
        said = " ".join(str(data.get("message") or "").split())[:300]
        r["out"] = ("GitHub answered with code %s%s" % (code, ": " + said if said else "")) if code else ""
        rec.append(r)
        return code, data, (None if code else (r["err"].strip().splitlines() or ["curl failed"])[-1][:200])

    @staticmethod
    def expected_seconds(runs, branch):
        """How long GitHub took over a rebuild the last time one passed: on this branch if it has been
        rebuilt before, else on any.  A pull request is rebuilt twice at once; the longer one counts."""
        def took(w):
            if w.get("status") != "completed" or w.get("conclusion") != "success":
                return None
            a, b = iso_epoch(w.get("started")), iso_epoch(w.get("updated"))
            return (b - a) if (a is not None and b is not None and b >= a) else None
        for pool in ([w for w in runs if w.get("branch") == branch], runs):
            last = {}
            for w in pool:                                   # newest first
                kind = "merged" if w.get("event") == "pull_request" else "alone"
                if kind not in last and took(w) is not None:
                    last[kind] = took(w)
            if last:
                return max(last.values())
        return None

    @staticmethod
    def _run_state(w):
        if w["status"] != "completed":
            return "running", "Running"
        if w["conclusion"] == "success":
            return "passed", "Passed"
        if w["conclusion"] in ("failure", "timed_out", "startup_failure"):
            return "failed", "Failed"
        return "other", (w["conclusion"] or "unknown").replace("_", " ").capitalize()

    @classmethod
    def _rebuilds(cls, runs, sha):
        """GitHub's rebuilds of one change.  It rebuilds a change as it was sent ("alone"), and, when the
        change belongs to a pull request, also as the project would be after merging ("merged").

        Returns (state, text, the rebuild that decides, alone, merged), or None when there is none."""
        mine = [w for w in runs if w["sha"] == sha]
        alone = next((w for w in mine if w.get("event") != "pull_request"), None)
        merged = next((w for w in mine if w.get("event") == "pull_request"), None)
        both = [w for w in (alone, merged) if w]
        if not both:
            return None
        states = [(cls._run_state(w), w) for w in both]
        for want in ("running", "failed", "other"):
            hit = [(s_, w) for s_, w in states if s_[0] == want]
            if hit:
                return hit[0][0][0], hit[0][0][1], hit[0][1], alone, merged
        last = max(both, key=lambda w: iso_epoch(w.get("updated")) or 0)        # all passed: the one that ended last
        return "passed", "Passed", last, alone, merged

    def view(self, st, remote_sha=None):
        """GitHub's side as it concerns the current branch."""
        with self.lock:
            d = dict(self.data)
        # What the panel has not seen must not read as "there is none".
        if d.get("checked") is None:
            unseen = "Not looked yet"
        elif not d.get("repo"):
            unseen = "Not shown"
        elif d.get("error"):
            unseen = "Could not look"
        else:
            unseen = None
        d["unseen"] = unseen
        # GitHub's count of the readings left to this internet address, and a word when they run low.
        now = time.time()
        c = self.left(now)
        d["count"] = {"left": c[0], "of": c[1], "until": c[2]} if c else None
        d["note"] = None
        if c and c[0] < GH_RESERVE and now >= self.wait_until and not d.get("error"):
            d["note"] = ("Only %d of this hour's %s readings of GitHub's public information are left%s. "
                         "Until %s the panel looks there only when you press Get latest or Send to GitHub."
                         % (c[0], c[1], "" if self.signed else " at this internet address", hhmm(c[2])))
        # Signed with the token that Git keeps, or not, and why not.
        d["signed"] = bool(self.signed)
        d["unsigned_why"] = None if self.signed else self.unsigned_why
        d["sign_note"] = self.unsigned_why if (self.sign_trouble and not self.signed) else None
        d["idle"] = GH_IDLE_AMPLE if self.ample(now) else GH_IDLE
        branch = st.get("branch")
        # (the descriptions stay here: the page asks for one when it shows that pull request)
        d["prs"] = [{k: v for k, v in p.items() if k != "body"} for p in d["prs"]]
        d["pr"] = next((p for p in d["prs"] if p["head"] == branch), None)
        d["compare_url"] = None
        if d.get("url") and branch and not st.get("on_default"):
            d["compare_url"] = "%s/compare/%s...%s?expand=1" % (d["url"], quote(st.get("default") or "main"), quote(branch))
        if remote_sha is None and branch:
            remote_sha = self.app.git.rev("refs/remotes/origin/" + branch)
        d["head"] = remote_sha[:7] if remote_sha else None      # this branch's newest change on GitHub
        found = self._rebuilds(d["runs"], remote_sha) if remote_sha else None
        if not remote_sha:
            d["rebuild"] = {"state": "none", "text": "Branch not on GitHub"}        # known from Git itself
        elif unseen and (found is None or found[0] == "running"):
            d["rebuild"] = {"state": "unknown", "text": unseen}
        elif found is None:
            d["rebuild"] = {"state": "none", "text": "None yet for this branch"}
        else:
            state, text, run_, alone, merged = found
            d["rebuild"] = {"state": state, "text": text, "url": run_["url"], "sha": run_["sha"][:7]}
            # For the page's clock: when it began, and once it has ended, how long it took.
            began, ended = iso_epoch(run_.get("started")), iso_epoch(run_.get("updated"))
            if state == "running":
                d["rebuild"]["started"] = began
            elif began is not None and ended is not None and ended >= began:
                d["rebuild"]["seconds"] = ended - began
            if merged is not None:
                # A pull request: GitHub rebuilt the change as the project would be after merging, too.
                d["rebuild"]["merged"] = self._run_state(merged)[0]
                d["rebuild"]["alone"] = self._run_state(alone)[0] if alone is not None else None
                d["rebuild"]["into"] = (d["pr"] or {}).get("base") or st.get("default") or "main"
        # For the list of work that waits: how GitHub's rebuild of each change it knows ended.
        builds = {}
        for sha in {w["sha"] for w in d["runs"] if w.get("sha")}:
            r_ = self._rebuilds(d["runs"], sha)
            if r_ and not (unseen and r_[0] == "running"):      # what ran when last seen may have ended since
                builds[sha] = r_[0]
        d["builds"] = builds
        del d["runs"]
        return d


# --------------------------------------------------------------------------
# The review: what the project states, and what a branch changes
# --------------------------------------------------------------------------
#
# Lean checks proofs.  Whether a statement says what was meant, only a person can check.  The review
# puts in one place what a person has to read before a branch goes into main: the statements and
# definitions the branch adds or changes, the proofs that are missing, the axioms, and every result
# of the project as Lean reads it.
#
# The facts come from Lean itself.  After the check of the whole project the panel runs a small Lean
# program (REVIEW_LEAN, below) that reads the compiled project and prints one line for each thing
# the project's own files declare.  Nothing is taken from a reading of the source by the panel,
# except where a result stands in its file and which lines changed.
#
# To compare with main, the panel keeps what Lean printed for a state of the files (a listing) under
# the name of that state.  When the listing of the point where the branch left main is there, the
# comparison is of Lean's terms, and so exact.  When it is not, the comparison is of the text, and
# the page says so.

REVIEW_FORMAT = 1
REVIEW_KEEP = 30                # listings kept for a project; the oldest go first

NOTATION_KW = ("notation", "notation3", "infixl", "infixr", "infix", "prefix", "postfix", "macro", "macro_rules",
               "syntax", "elab", "elab_rules", "declare_syntax_cat", "binder_predicate")
DEF_LIKE = ("definition", "instance", "opaque")
KIND_ORDER = ("class", "structure", "inductive", "instance", "definition", "theorem", "axiom", "opaque", "constructor")
SETTINGS_FILES = ("lakefile.toml", "lakefile.lean", "lake-manifest.json", "lean-toolchain")

REVIEW_LEAN = r'''import Lean
--IMPORTS--

/-! Written by the Lean panel for a review.  It lists what the project's own files declare,
as Lean holds it after the check of the whole project.  It changes nothing. -/

open Lean Meta

namespace PanelReview

def mine : Array String := #[--MODULES--]

def str (n : Name) : String := n.toString (escape := false)

def moduleOf (env : Environment) (n : Name) : Option String := do
  let idx ← env.getModuleIdxFor? n
  let m ← env.header.moduleNames[idx.toNat]?
  let s := str m
  if mine.contains s then some s else none

def kindOf (env : Environment) (c : ConstantInfo) : String :=
  match c with
  | .axiomInfo _  => "axiom"
  | .thmInfo _    => "theorem"
  | .opaqueInfo _ => "opaque"
  | .quotInfo _   => "quot"
  | .ctorInfo _   => "constructor"
  | .recInfo _    => "recursor"
  | .inductInfo _ => if isClass env c.name then "class" else if isStructure env c.name then "structure" else "inductive"
  | .defnInfo _   => if Meta.isInstanceCore env c.name then "instance" else "definition"

def safetyOf (c : ConstantInfo) : String :=
  match c with
  | .defnInfo v => (match v.safety with | .unsafe => "unsafe" | .partial => "partial" | .safe => "")
  | .opaqueInfo v => if v.isUnsafe then "unsafe" else ""
  | .axiomInfo v => if v.isUnsafe then "unsafe" else ""
  | _ => ""

def usesIn (env : Environment) (e : Expr) : Array String :=
  e.getUsedConstants.filterMap fun d => (moduleOf env d).map fun _ => str d

def one (c : ConstantInfo) (m : String) : MetaM Json := do
  let env ← getEnv
  let n := c.name
  -- (a name that a file keeps to itself carries a mark in front; a person reads it without)
  let user := (privateToUserName? n).getD n
  let kind := kindOf env c
  let rng ← findDeclarationRanges? n
  let doc ← try findDocString? env n catch _ => pure none
  let sig ← try
      let f ← withTheReader Core.Context (fun ctx => { ctx with currNamespace := n.getPrefix, openDecls := [] })
        (PrettyPrinter.ppSignature n)
      pure (f.fmt.pretty 1000000)
    catch _ => pure ""
  let wantsAxioms := kind == "theorem" || kind == "definition" || kind == "instance" || kind == "axiom" || kind == "opaque"
  let ax ← if wantsAxioms then (try (do let a ← collectAxioms n; pure (some (a.map str))) catch _ => pure none) else pure (some #[])
  let val? : Option Expr := match c with
    | .defnInfo v => some v.value
    | .opaqueInfo v => some v.value
    | _ => none
  let proof? : Option Expr := match c with
    | .thmInfo v => some v.value
    | _ => none
  let body? : Option Expr := match val? with | some v => some v | none => proof?
  let direct := (c.type.getUsedConstants.contains ``sorryAx) || ((body?.map fun v => v.getUsedConstants.contains ``sorryAx).getD false)
  let ctors : Array String := match c with
    | .inductInfo v => (v.ctors.map str).toArray
    | _ => #[]
  let cut (s : String) : String := if s.length > 400000 then s!"(a text of {s.length} characters)" else s
  return Json.mkObj [
    ("name", toJson (str n)),
    ("user", toJson (str user)),
    ("private", toJson (isPrivateName n)),
    ("module", toJson m),
    ("kind", toJson kind),
    ("safety", toJson (safetyOf c)),
    ("proj", toJson (env.isProjectionFn n)),
    ("internal", toJson (user.isInternalDetail || isAuxRecursor env n || isNoConfusion env n)),
    ("th", toJson (toString c.type.hash)),
    ("ts", toJson (cut c.type.dbgToString)),
    ("vh", toJson ((val?.map fun v => toString v.hash).getD "")),
    ("vs", toJson ((val?.map fun v => cut v.dbgToString).getD "")),
    ("tu", toJson (usesIn env c.type)),
    ("vu", toJson ((val?.map (usesIn env)).getD #[])),
    ("pu", toJson ((proof?.map (usesIn env)).getD #[])),
    ("sorry", toJson direct),
    ("ctors", toJson ctors),
    ("sig", toJson sig),
    ("doc", toJson (doc.getD "")),
    ("axioms", match ax with | some a => toJson a | none => Json.null),
    ("range", match rng with
      | some r => toJson [r.range.pos.line, r.range.pos.column, r.range.endPos.line, r.range.endPos.column,
                          r.selectionRange.pos.line, r.selectionRange.pos.column,
                          r.selectionRange.endPos.line, r.selectionRange.endPos.column]
      | none => Json.null)]

def all : MetaM Unit := do
  let env ← getEnv
  IO.println ("PANEL-REVIEW-HEAD " ++ (Json.mkObj [
    ("lean", toJson Lean.versionString),
    ("modules", toJson ((env.header.moduleNames.map str).filter mine.contains))]).compress)
  -- (file by file, from Lean's own record of what each file declares: the libraries are not walked through)
  let names := env.header.moduleNames
  for i in [0:names.size] do
    let m := str names[i]!
    if mine.contains m then
      if let some data := env.header.moduleData[i]? then
        for n in data.constNames do
          if let some c := env.find? n then
            let j ← try one c m catch e => pure (Json.mkObj [("name", toJson (str n)), ("module", toJson m),
                                                             ("failed", toJson (← e.toMessageData.toString))])
            IO.println ("PANEL-REVIEW-ROW " ++ j.compress)
  IO.println "PANEL-REVIEW-END"

end PanelReview

#eval PanelReview.all
'''

_HYGIENE = re.compile(r"\._@\.[^\s()\[\]{},:]*?_hyg\.\d+")


def lean_module_text(module):
    """A module's name as an import line writes it."""
    return ".".join(p if re.match(r"^[A-Za-z_][A-Za-z0-9_'!?]*$", p) else "«%s»" % p for p in module.split("."))


def toml_tables(text):
    """The plain parts of a TOML file: its top table and each further table, as pairs (name, dict) of
    strings and lists of strings.  Enough for a lakefile; what it does not understand is left out."""
    tables = [("", {})]
    key, buf = None, None

    def value(v):
        v = v.strip()
        if v.startswith("["):
            return [a or b for a, b in re.findall(r'"((?:[^"\\]|\\.)*)"|\'([^\']*)\'', v)]
        m = re.match(r'^"((?:[^"\\]|\\.)*)"|^\'([^\']*)\'', v)
        if m:
            return m.group(1) if m.group(1) is not None else m.group(2)
        return v.split("#")[0].strip()

    for raw in text.split("\n"):
        line = raw.strip()
        if buf is not None:
            buf += " " + line
            if buf.count("[") <= buf.count("]"):
                tables[-1][1][key] = value(buf)
                buf = None
            continue
        if not line or line.startswith("#"):
            continue
        m = re.match(r"^\[\[?\s*([A-Za-z0-9_.\-]+)\s*\]\]?\s*(#.*)?$", line)
        if m:
            tables.append((m.group(1), {}))
            continue
        m = re.match(r"^([A-Za-z0-9_\-]+)\s*=\s*(.*)$", line)
        if m:
            key, v = m.group(1), m.group(2)
            if v.startswith("[") and v.count("[") > v.count("]"):
                buf = v
            else:
                tables[-1][1][key] = value(v)
    return tables


def lake_layout(root):
    """What the project's settings say about its Lean files: the libraries (and programs) with
    their folders and root files, and which of them `lake build` builds.  From lakefile.toml; from
    lakefile.lean as far as plain patterns go.  {"libs": [{"name", "roots", "src", "default"}], "found": bool}."""
    libs = []

    def text_of(name):
        try:
            with open(os.path.join(root, name), "r", encoding="utf-8") as f:
                return f.read()
        except (OSError, UnicodeDecodeError):
            return None

    def clean(d):
        d = (d or "").strip().replace("\\", "/")
        while d.startswith("./"):
            d = d[2:]
        d = d.strip("/")
        return "" if d in (".", "") else d

    t = text_of("lakefile.toml")
    if t is not None:
        tables = toml_tables(t)
        top = tables[0][1]
        defaults = top.get("defaultTargets") if isinstance(top.get("defaultTargets"), list) else []
        pkg_src = clean(top.get("srcDir") if isinstance(top.get("srcDir"), str) else "")
        for name, tab in tables[1:]:
            if name not in ("lean_lib", "lean_exe") or not isinstance(tab.get("name"), str):
                continue
            src = clean(tab.get("srcDir") if isinstance(tab.get("srcDir"), str) else "")
            if name == "lean_exe":           # a program: one root file, named by `root`, else as the program
                roots = [tab["root"] if isinstance(tab.get("root"), str) and tab["root"] else tab["name"]]
            else:
                roots = tab["roots"] if isinstance(tab.get("roots"), list) and tab["roots"] else [tab["name"]]
            libs.append({"name": tab["name"], "roots": roots, "src": "/".join(x for x in (pkg_src, src) if x), "default": tab["name"] in defaults})
    else:
        t = text_of("lakefile.lean")
        if t is not None:
            t = re.sub(r"/-.*?-/", " ", t, flags=re.S)
            t = re.sub(r"--[^\n]*", "", t)
            pkg = re.search(r"(?m)^package\b[^\n]*(?:\n[ \t]+[^\n]*)*", t)
            m = re.search(r'srcDir\s*:=\s*"([^"]*)"', pkg.group(0)) if pkg else None
            pkg_src = clean(m.group(1)) if m else ""
            for m in re.finditer(r"(?m)^((?:@\[[^\]]*\]\s*)*)lean_(lib|exe)\s+(«[^»]+»|[A-Za-z_][A-Za-z0-9_.]*)([^\n]*(?:\n[ \t]+[^\n]*)*)", t):
                name = m.group(3).strip("«»")
                body = m.group(4)
                s = re.search(r'srcDir\s*:=\s*"([^"]*)"', body)
                if m.group(2) == "exe":
                    r = re.search(r"\broot\s*:=\s*`(«[^»]+»|[A-Za-z_][A-Za-z0-9_.]*)", body)
                    roots = [r.group(1).strip("«»")] if r else []
                else:
                    r = re.search(r"roots\s*:=\s*#\[([^\]]*)\]", body)
                    roots = [x.strip("«»") for x in re.findall(r"`((?:«[^»]+»|[A-Za-z_][A-Za-z0-9_.]*))", r.group(1))] if r else []
                libs.append({"name": name, "roots": roots or [name], "src": "/".join(x for x in (pkg_src, clean(s.group(1)) if s else "") if x),
                             "default": "default_target" in m.group(1)})
    return {"libs": libs, "found": bool(libs)}


def parse_hunks(text):
    """The changed places of one file, from `git diff -U0`: a list of
    {"old": first line, "old_n": lines, "new": first line, "new_n": lines, "minus": [...], "plus": [...]}.
    Lines count from 1.  A place where lines were only taken out has new_n 0 and `new` the line before it."""
    out, cur = [], None
    for line in text.split("\n"):
        m = re.match(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", line)
        if m:
            cur = {"old": int(m.group(1)), "old_n": int(m.group(2)) if m.group(2) is not None else 1,
                   "new": int(m.group(3)), "new_n": int(m.group(4)) if m.group(4) is not None else 1, "minus": [], "plus": []}
            out.append(cur)
        elif cur is not None and line.startswith("-") and not line.startswith("---"):
            cur["minus"].append(line[1:])
        elif cur is not None and line.startswith("+") and not line.startswith("+++"):
            cur["plus"].append(line[1:])
        elif cur is not None and line.startswith("\\"):
            continue
        elif line.startswith("diff --git"):
            cur = None
    return out


def statement_end(lines, line0, col0, last0):
    """Where the statement of a result ends and its proof or body begins: the place of the first
    `:=` (or `where`, or a line that begins with `|`) that stands outside every bracket, comment
    and string, looking from (line0, col0) to the line last0.  Lines count from 0.
    Returns (line, col), or None when there is no such place."""
    depth, comment = 0, 0
    opens, closes = "([{⦃⟨", ")]}⦄⟩"
    for i in range(line0, min(last0, len(lines) - 1) + 1):
        s = lines[i]
        j = col0 if i == line0 else 0
        if not comment and depth == 0 and i > line0 and s.lstrip().startswith("|"):
            return (i, len(s) - len(s.lstrip()))
        while j < len(s):
            two = s[j:j + 2]
            if comment:
                if two == "/-":
                    comment += 1
                    j += 2
                elif two == "-/":
                    comment -= 1
                    j += 2
                else:
                    j += 1
                continue
            if two == "--":
                break
            if two == "/-":
                comment += 1
                j += 2
                continue
            c = s[j]
            if c == '"':
                j += 1
                while j < len(s) and s[j] != '"':
                    j += 2 if s[j] == "\\" else 1
                j += 1
                continue
            if c in opens:
                depth += 1
            elif c in closes:
                depth = max(0, depth - 1)
            elif depth == 0 and two == ":=":
                return (i, j)
            elif depth == 0 and s.startswith("where", j) and (j == 0 or not (s[j - 1].isalnum() or s[j - 1] in "_.'")) \
                    and (j + 5 >= len(s) or not (s[j + 5].isalnum() or s[j + 5] in "_.'")):
                return (i, j)
            j += 1
    return None


# ---- the paper's numbering, and worked examples ------------------------------
#
# Two conventions help a reader check that the Lean text says what the paper says.
#
# A result's comment can name its place in the paper, on a line of its own:
#       /-- Every left identity is a right identity.
#       Paper: Lemma 2.3 -/
# The review shows that place beside the result and lists the results by the paper's numbering.
#
# A worked example is a Lean `example` that computes a definition on a small case, so that the
# definition is pinned to a value the paper gives.  Lean checks an `example` and then forgets it,
# so the panel cannot ask Lean for them: it finds them in the text of the files, and it ties one
# to a definition when the example's statement names the definition.  That is a reading by name.

PAPER_LINE = re.compile(r"(?m)(?:^|(?<=[\s>*_(.;,-]))Paper[ \t]*(?:[*_]{1,2})?[ \t]*:[ \t]*(?:[*_]{1,2})?[ \t]*(\S.*?)[ \t]*$")
PAPER_KIND = re.compile(r"(?i)\b(theorem|thm|lemma|lem|proposition|prop|corollary|cor|definition|defn|def|remark|example|equation|eq|"
                        r"claim|conjecture|section|sec)\b\.?\s*\(?\s*(\d+(?:\.\d+)*)")


def paper_of(doc):
    """The place in the paper that a result's comment names: what follows "Paper:" (with a capital
    P, at the start of a line or after a space) up to the end of that line.  None when there is none."""
    m = PAPER_LINE.search(doc or "")
    if not m:
        return None
    text = " ".join(m.group(1).split())
    while text.endswith(")") and text.count(")") > text.count("("):
        text = text[:-1].rstrip()                   # "(Paper: Lemma 2.3)"
    return text[:120] or None


def paper_key(text):
    """For putting such places in the paper's own order: by what stands before the kind (a paper's
    name, if several are cited), then by the number, read as numbers."""
    text = text or ""
    m = PAPER_KIND.search(text)
    if m:
        return (text[:m.start()].strip().lower(), tuple(int(x) for x in m.group(2).split(".")), m.group(1).lower(), text.lower())
    return (re.sub(r"\d.*", "", text).strip().lower(), tuple(int(x) for x in re.findall(r"\d+", text)[:6]), "", text.lower())


def blank_comments(lines, strings=True):
    """The lines of a Lean file with each comment, and (with `strings`) the inside of each string,
    replaced by spaces: a search then finds only what Lean reads.  Every place stays where it was."""
    out, depth = [], 0
    for s in lines:
        row, j = [], 0
        while j < len(s):
            two = s[j:j + 2]
            if depth:
                if two in ("/-", "-/"):
                    depth += 1 if two == "/-" else -1
                    row.append("  ")
                    j += 2
                else:
                    row.append(" ")
                    j += 1
                continue
            if two == "--":
                row.append(" " * (len(s) - j))
                break
            if two == "/-":
                depth += 1
                row.append("  ")
                j += 2
                continue
            c = s[j]
            if c == '"':
                row.append('"')
                j += 1
                while j < len(s) and s[j] != '"':
                    step = min(2 if s[j] == "\\" else 1, len(s) - j)
                    row.append(" " * step if strings else s[j:j + step])
                    j += step
                if j < len(s):
                    row.append('"')
                    j += 1
                continue
            row.append(c)
            j += 1
        out.append("".join(row))
    return out


_LEAN_WORD = r"[^\W\d][\w'!?]*"
LEAN_NAME = re.compile(r"%s(?:\.%s)*" % (_LEAN_WORD, _LEAN_WORD))
EXAMPLE_AT = re.compile(r"^([ \t]*)(?:@\[[^\]\n]*\][ \t]*)*(?:(?:private|protected|noncomputable|unsafe|partial|nonrec)[ \t]+)*example(?![\w'.!?])")
VARIABLE_AT = re.compile(r"^[ \t]*variable(?![\w'.!?])")
BINDER_GROUP = re.compile(r"[({⦃\[]\s*((?:%s\s+)*%s)\s*:(?!=)" % (_LEAN_WORD, _LEAN_WORD))
BINDER_WORD = re.compile(r"(?:∀|∃!|∃|\bfun\b|λ|∑|∏|⨆|⨅|⋃|⋂)\s*((?:%s\s*)+?)\s*(?:,|:|=>|↦|∈)" % _LEAN_WORD)
COMMAND_GOES_ON = (":=", "|", "where", "termination_by", "decreasing_by", ")", "]", "}", "⟩", "⦄", ":", "<;>", "·")
COMMAND_BEGINS = re.compile(r"(?:@\[[^\]\n]*\]\s*)*(?:(?:private|protected|public|noncomputable|unsafe|partial|nonrec|scoped|local)\s+)*"
                            r"(?:(?:theorem|lemma|def|abbrev|instance|structure|class|inductive|axiom|opaque|example|namespace|section|end|"
                            r"variable|universe|import|set_option|attribute|notation|notation3|infixl|infixr|infix|prefix|postfix|macro|"
                            r"macro_rules|syntax|mutual|deriving)(?![\w'.!?])|#[A-Za-z_])")
EXAMPLE_KINDS = ("definition", "class", "structure", "inductive", "opaque", "instance", "field", "constructor")
EXAMPLE_WANTED = ("definition", "class", "structure", "inductive")       # kinds that a worked example should pin down
EXAMPLES_SHOWN = 12             # on one result's card


def command_end(clean, i):
    """The last line of the command that begins at line i (lines count from 0, comments blanked):
    it runs on while the lines are indented deeper than its first, or begin with a word that
    continues it, and ends before a line that begins another command."""
    indent = len(clean[i]) - len(clean[i].lstrip())
    last = i
    for j in range(i + 1, len(clean)):
        t = clean[j].strip()
        if not t:
            continue
        if COMMAND_BEGINS.match(t):
            break
        if len(clean[j]) - len(clean[j].lstrip()) <= indent and not t.startswith(COMMAND_GOES_ON) and not re.match(r"by(?![\w'.!?])", t):
            break
        last = j
    return last


def bound_names(text):
    """The names that a piece of Lean text binds itself: (a b : T), {x : T}, ∀ x y, fun x =>, ..."""
    names = set()
    for rx in (BINDER_GROUP, BINDER_WORD):
        for m in rx.finditer(text):
            names.update(m.group(1).split())
    return names


def worked_examples(lines):
    """The `example`s of a Lean file, in its order: a list of {"line" (counted from 1),
    "statement", "sorry", "tokens" (the names its statement uses), "bound" (the names that are
    variables there, not things of the project)}."""
    clean = blank_comments(lines)
    shown = blank_comments(lines, strings=False)        # for showing a statement: its strings as they are written
    variables, out, i = set(), [], 0
    while i < len(clean):
        row = clean[i]
        if VARIABLE_AT.match(row):
            end = command_end(clean, i)
            variables |= bound_names(" ".join(clean[i:end + 1]))
            i = end + 1
            continue
        m = EXAMPLE_AT.match(row)
        if not m:
            i += 1
            continue
        end = command_end(clean, i)
        se = statement_end(clean, i, m.end(), end)

        def cut(rows):
            if se is None:
                parts = [rows[i][m.end():]] + rows[i + 1:end + 1]
            elif se[0] == i:
                parts = [rows[i][m.end():se[1]]]
            else:
                parts = [rows[i][m.end():]] + rows[i + 1:se[0]] + [rows[se[0]][:se[1]]]
            return " ".join(" ".join(parts).split())
        statement, written = cut(clean), cut(shown)
        block = "\n".join(clean[i:end + 1])
        out.append({"line": i + 1, "statement": ("example " + written).strip()[:400] + ("…" if len(written) > 392 else ""),
                    "sorry": bool(re.search(r"(?<![\w'.])(?:sorry|admit)(?![\w'.])", block)),
                    "tokens": sorted(set(LEAN_NAME.findall(statement))),
                    "bound": bound_names(statement) | variables})
        i = end + 1
    return out


def flow_signature(sig):
    """A statement as Lean prints it, set with one hypothesis to a line and the conclusion last.
    Only the breaks between words change.  A list of lines."""
    flat = " ".join(sig.split())
    parts, depth, cur, colon = [], 0, "", -1
    for i, ch in enumerate(flat):
        if colon < 0 and not depth and ch == ":" and flat[i - 1:i] == " " and flat[i + 1:i + 2] == " ":
            parts.append(cur.strip())
            cur, colon = "", len(parts)
            continue
        if ch in "([{⦃⟨":
            if colon < 0 and not depth and ch != "⟨" and cur.strip() and cur[-1:].isspace():
                parts.append(cur.strip())
                cur = ""
            depth += 1
        elif ch in ")]}⦄⟩":
            depth = max(0, depth - 1)
        cur += ch
    if colon < 2 or len(flat) <= 44 or not cur.strip():
        return [flat]
    return [parts[0]] + ["    " + b + (" :" if k == colon - 2 else "") for k, b in enumerate(parts[1:colon])] + ["    " + cur.strip()]


class ReviewError(Exception):
    pass


def _digest(*parts):
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()[:24]


class Review:
    """One review of the project as it stands on this Mac.  See the note above REVIEW_LEAN."""

    def __init__(self, app):
        self.app = app
        self.root = app.root
        self.git = app.git
        self._texts = {}

    # ---- the project's Lean files ----------------------------------------

    def modules(self):
        """The project's Lean files by the names Lean has for them, and the root files that the
        check of the whole project begins with.  {"files": {module: path}, "roots": [module]}"""
        lay = lake_layout(self.root)
        srcs = sorted({lib["src"] for lib in lay["libs"]} | {""}, key=len, reverse=True)
        files = {}
        for f in self.app.files(fresh=True):
            p = f["path"]
            if not f["lean"] or p == "lakefile.lean":
                continue
            for s in srcs:
                if not s or p.startswith(s + "/"):
                    rel = p[len(s) + 1:] if s else p
                    files.setdefault(rel[:-5].replace("/", "."), p)
                    break
        libs = [l for l in lay["libs"] if l["default"]] or lay["libs"]
        roots = [r for l in libs for r in l["roots"] if r in files]
        if not roots:
            roots = sorted(m for m in files if "." not in m)
        return {"files": files, "roots": roots}

    def text_of(self, path):
        """The lines of a file as it stands on this Mac ([] when it cannot be read)."""
        if path not in self._texts:
            try:
                with open(os.path.join(self.root, path), "r", encoding="utf-8", errors="replace") as f:
                    self._texts[path] = f.read().replace("\r\n", "\n").split("\n")
            except OSError:
                self._texts[path] = []
        return self._texts[path]

    def old_text_of(self, sha, path):
        """The lines of a file as a recorded change holds it ([] when it is not there)."""
        key = (sha, path)
        if key not in self._texts:
            r = self.git.git("show", "%s:%s" % (sha, path), background=True)
            self._texts[key] = r["out"].replace("\r\n", "\n").split("\n") if r["code"] == 0 else []
        return self._texts[key]

    # ---- what Lean says the project declares -------------------------------

    def listing(self, rec, mods):
        """Run the panel's Lean program and read its lines.  Raises ReviewError with words for the page."""
        if not mods["roots"]:
            raise ReviewError("The panel found no Lean file that the check of the whole project begins with.")
        folder = tempfile.mkdtemp(prefix="lean-panel-review-")
        path = os.path.join(folder, "PanelReview.lean")
        text = (REVIEW_LEAN.replace("--IMPORTS--", "\n".join("import " + lean_module_text(m) for m in mods["roots"]))
                .replace("--MODULES--", ", ".join(json.dumps(m, ensure_ascii=False) for m in sorted(mods["files"]))))
        try:
            with open(path, "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
            r = run(["lake", "env", "lean", path], self.root, env=child_env(), timeout=3600,
                    shown="lake env lean PanelReview.lean   (the panel's own Lean program: it lists what the project declares)")
        finally:
            for undo in (lambda: os.unlink(path), lambda: os.rmdir(folder)):
                try:
                    undo()
                except OSError:
                    pass
        head, rows, ended, rest = None, [], False, []
        for line in r["out"].split("\n"):
            try:
                if line.startswith("PANEL-REVIEW-ROW "):
                    rows.append(json.loads(line[len("PANEL-REVIEW-ROW "):]))
                elif line.startswith("PANEL-REVIEW-HEAD "):
                    head = json.loads(line[len("PANEL-REVIEW-HEAD "):])
                elif line.startswith("PANEL-REVIEW-END"):
                    ended = True
                elif line.strip():
                    rest.append(line.replace(folder + os.sep, ""))
            except ValueError:
                rest.append(line[:300])
        shown = dict(r)
        shown["out"] = "\n".join(["(%d lines about the project, read by the panel)" % len(rows)] + rest[:60])
        shown["err"] = r["err"].replace(folder + os.sep, "")
        rec.append(shown)
        if r["timed_out"]:
            raise ReviewError("Lean did not finish listing the project's results within an hour.")
        if r["code"] != 0 or head is None or not ended:
            said = " ".join((" ".join(rest[:6]) or r["err"].strip() or "no answer").split())[:600]
            raise ReviewError("Lean could not list the project's results. Its message: " + said)
        consts = {}
        for c in rows:
            if c.get("failed") or not c.get("name"):
                continue
            kind = c.get("kind") or ""
            own = kind + ":" + _digest(c.get("th") or "", _HYGIENE.sub("", c.get("ts") or ""))
            if kind in DEF_LIKE:
                own += ":" + _digest(c.get("vh") or "", _HYGIENE.sub("", c.get("vs") or ""))
            user, sig = c.get("user") or c["name"], c.get("sig") or ""
            if c.get("private") and sig.startswith(user + "✝"):
                sig = user + sig[len(user) + 1:]           # Lean marks a name that a file keeps to itself with a dagger; the page says "private"
            consts[c["name"]] = {"name": c["name"], "user": user, "private": bool(c.get("private")),
                                 "module": c.get("module"), "kind": kind,
                                 "safety": c.get("safety") or "", "proj": bool(c.get("proj")), "internal": bool(c.get("internal")),
                                 "own": own, "tu": c.get("tu") or [], "vu": c.get("vu") or [], "pu": c.get("pu") or [],
                                 "sorry": bool(c.get("sorry")), "ctors": c.get("ctors") or [], "sig": sig,
                                 "doc": (c.get("doc") or "").strip(), "axioms": c.get("axioms"), "range": c.get("range")}
        out = {"format": REVIEW_FORMAT, "lean": head.get("lean") or "", "read": head.get("modules") or [],
               "files": dict(mods["files"]), "consts": consts,
               "failed": [c.get("name") for c in rows if c.get("failed")]}
        out["results"] = self.shape(out, self.text_of)
        return out

    @staticmethod
    def reach(consts, start, proofs=False):
        """Everything of the project that the meaning of `start` rests on: what its statement names,
        and through each definition what that names in turn.  With `proofs`, also through proofs."""
        seen, todo = set(), [start]
        while todo:
            n = todo.pop()
            c = consts.get(n)
            if c is None or n in seen:
                continue
            seen.add(n)
            todo.extend(c["tu"])
            todo.extend(c["ctors"])
            if c["kind"] in DEF_LIKE or proofs:
                todo.extend(c["vu"])
            if proofs:
                todo.extend(c["pu"])
        return seen

    @staticmethod
    def shape(listing, text_of):
        """Lean's lines, gathered into the results a person reads: one for each thing written in a
        file, in the order of the files.  What Lean makes beside it (recursors and the like) stays
        with it and is not shown."""
        consts, files = listing["consts"], listing["files"]
        groups = collections.OrderedDict()
        for c in consts.values():
            r = c.get("range")
            if r and c["module"] in files:
                groups.setdefault((c["module"], r[4], r[5]), []).append(c)
        results, owner = [], {}
        for (module, sl, sc), members in groups.items():
            shown = [c for c in members if not c["internal"] and c["kind"] not in ("recursor", "quot")]
            if not shown:
                continue
            path = files[module]
            lines = text_of(path)
            start = min(c["range"][0] for c in members)
            end = max(c["range"][2] for c in members)
            sel = shown[0]["range"]
            row = lines[sl - 1] if 1 <= sl <= len(lines) else ""
            written = row[sc:sel[7]] if sel[6] == sl else row[sc:]
            # the word that begins it: theorem, def, class ... or infixl, notation, macro ...
            head = "\n".join(lines[start - 1:sl - 1] + [row[:sc]]) if 1 <= start <= sl else ""
            head = re.sub(r"/-.*?-/", " ", head, flags=re.S)
            head = re.sub(r"--[^\n]*", " ", head)
            kws = re.findall(r"(?<![\w.])(%s|%s)(?![\w.'])" % (DECL_KW, "|".join(NOTATION_KW)), head)
            kw = kws[-1] if kws else None
            if kw is None:
                m = re.match(r"\s*(?:@\[[^\]]*\]\s*)*(?:(?:scoped|local|private|protected|public|noncomputable|unsafe|partial|nonrec)\s+)*([A-Za-z_][A-Za-z0-9_]*)", row[sc:])
                kw = m.group(1) if m else ""
            plain = bool(re.match(r"^[^\s:()\[\]{},]+$", written))
            named = [c for c in shown if plain and (c["user"] == written or c["user"].endswith("." + written))]
            pick = sorted(named or shown, key=lambda c: (KIND_ORDER.index(c["kind"]) if c["kind"] in KIND_ORDER else 99, len(c["name"])))[0]
            notation = kw in NOTATION_KW and not named
            kind = "notation" if notation else "field" if pick["proj"] else pick["kind"]
            text = "\n".join(lines[start - 1:end])
            first = " ".join(row.split())
            res = {"id": ("notation " + first) if notation else pick["name"],
                   "name": None if notation else pick["user"], "short": first if notation else written,
                   "kind": kind, "kw": kw, "path": path, "module": module, "line": sl, "col": sc, "sel_end": sel[7] if sel[6] == sl else len(row),
                   "start": start, "end": end, "main": pick["name"], "consts": sorted(c["name"] for c in members),
                   "sig": text if notation else pick["sig"], "doc": "" if notation else pick["doc"],
                   "safety": pick["safety"], "private": bool(pick.get("private")) and not notation,
                   "also": [{"name": c["user"], "kind": c["kind"], "sig": c["sig"]} for c in shown
                            if c is not pick and not (c["kind"] == "constructor" and pick["kind"] in ("class", "structure"))]}
            for c in members:
                owner[c["name"]] = res["id"]
            results.append(res)
        results.sort(key=lambda r: (r["path"].lower(), r["start"], r["line"], r["col"]))
        # what Lean made without a place in a file belongs to the result whose name begins its own
        mains = sorted(((r["main"], r["id"]) for r in results), key=lambda x: -len(x[0]))
        for name in consts:
            if name not in owner:
                owner[name] = next((rid for main, rid in mains if name.startswith(main + ".")), None)
        listing["owner"] = owner
        by_id = {r["id"]: r for r in results}
        owned = collections.defaultdict(list)
        for name, rid in owner.items():
            owned[rid].append(name)
        # the state of each: proved, open, resting on something open, or resting on further axioms
        for r in results:
            c = consts[r["main"]]
            ax = c["axioms"]
            r["axioms"] = ax
            r["extra"] = [a for a in (ax or []) if a not in STANDARD_AXIOMS and a != "sorryAx"]
            r["rests_on"] = []
            if r["kind"] == "notation":
                r["status"], r["axioms"], r["extra"] = "notation", [], []
            elif ax is None:
                r["status"] = "unknown"
            elif c["kind"] == "axiom":
                r["status"] = "axiom"
            elif "sorryAx" in ax:
                # (a `sorry` inside a definition can sit in a lemma that Lean split off from it, such as x._proof_1)
                r["status"] = "open" if any(consts[n]["sorry"] for n in owned[r["id"]]) else "rests"
            elif r["extra"]:
                r["status"] = "axioms"
            else:
                r["status"] = "proved"
        for r in results:
            if r["status"] == "rests":
                deep = Review.reach(consts, r["main"], proofs=True)
                for n in r["consts"]:
                    deep |= Review.reach(consts, n, proofs=True)
                ids = {owner.get(n) for n in deep}
                r["rests_on"] = sorted(by_id[i]["name"] or by_id[i]["short"] for i in ids
                                       if i and i != r["id"] and by_id[i]["status"] == "open")
        # the place in the paper that each result's comment names, and the worked examples
        for r in results:
            r["paper"] = paper_of(r["doc"])
            r["examples"] = []
        listing["examples"] = Review.examples(listing, results, text_of)
        return results

    @staticmethod
    def by_paper(results):
        """The results that name their place in the paper, in the paper's order."""
        return [{"paper": r["paper"], "name": r["name"] or r["short"], "id": r["id"], "kind": r["kind"], "path": r["path"],
                 "line": r["line"], "state": r.get("state") or ""}
                for r in sorted((r for r in results if r.get("paper")), key=lambda r: paper_key(r["paper"]))]

    @staticmethod
    def example_flags(results, examples):
        """What "Worth a look" says about the worked examples: those that prove nothing, and the
        definitions that none of them mentions."""
        flags = []
        hollow = [e for e in examples if e["sorry"]]
        if hollow:
            flags.append({"kind": "warn", "text": "Worked examples that contain sorry. Lean accepts such an example without a proof, so it pins "
                          "nothing down. They are not counted among the missing proofs.",
                          "items": ["%s, line %d: %s" % (e["path"], e["line"], e["statement"][:160]) for e in hollow]})
        bare = [r["name"] for r in results if r["kind"] in EXAMPLE_WANTED and r["name"] and not r.get("private") and not r.get("examples")]
        if bare:
            flags.append({"kind": "info", "text": "Definitions that no worked example mentions. A worked example is a Lean `example` that "
                          "computes the definition on a small case: it pins the definition to a value you can check against the paper.",
                          "items": bare})
        return flags

    @staticmethod
    def examples(listing, results, text_of):
        """The worked examples in the files that Lean read, each tied to the definitions that its
        statement names.  Returns them all, in the order of the files: {"path", "line",
        "statement", "sorry", "of" (the names of those definitions)}; and puts each on its results."""
        by_last = collections.defaultdict(list)
        for r in results:
            if r["name"] and r["kind"] in EXAMPLE_KINDS:
                by_last[r["name"].split(".")[-1]].append(r)
        project_terms = {r["name"].split(".")[-1] for r in results if r["name"]}
        # An example that is written with a notation of the project (x ⊗ y) names what the notation
        # stands for (Op.op), though that name is not in its text.
        notations = []
        for r in results:
            if r["kind"] != "notation":
                continue
            head, arrow, body = (r.get("sig") or "").partition("=>")
            atoms = [a.strip() for a in re.findall(r'"([^"\n]*)"', head) if a.strip()]
            names = LEAN_NAME.findall(blank_comments([body])[0]) if arrow else []
            if atoms and names:
                notations.append((atoms, names))

        def written_with(atoms, text):
            for a in atoms:
                found = re.search(r"(?<![\w'.])%s(?![\w'])" % re.escape(a), text) if re.match(r"[\w']", a) else a in text
                if not found:
                    return False
            return True

        def common(r, sub):
            a, n = r["name"].split("."), 0
            while n < min(len(a), len(sub)) and a[-1 - n] == sub[-1 - n]:
                n += 1
            return n

        found = []
        files = listing["files"]
        for path in sorted({files[m] for m in listing.get("read") or [] if m in files}, key=str.lower):
            for ex in worked_examples(text_of(path)):
                hit = {}
                through = {n for atoms, names in notations if written_with(atoms, ex["statement"]) for n in names}
                for tok in sorted(set(ex["tokens"]) | through):
                    comps = tok.split(".")
                    for k in range(1, len(comps) + 1):
                        sub = comps[:k]
                        cands = by_last.get(sub[-1])
                        if not cands:
                            continue
                        if k == 1:
                            if sub[0] in ex["bound"] and tok not in through:
                                continue            # a variable of the example, not a thing of the project
                            ok = list(cands)
                        else:
                            # x.name: either a fuller name of the thing (Graph.degree), or the thing
                            # applied to x in Lean's dot notation (g.degree).  A foreign namespace
                            # before the dot (Nat.succ) is neither.
                            q = sub[-2]
                            dotted = q in ex["bound"] or q in project_terms or not q[:1].isupper()
                            ok = [r for r in cands if common(r, sub) >= 2 or dotted]
                        if ok:
                            best = max(common(r, sub) for r in ok)
                            for r in ok:
                                if common(r, sub) == best:
                                    hit[r["id"]] = r
                item = {"path": path, "line": ex["line"], "statement": ex["statement"], "sorry": ex["sorry"],
                        "of": sorted(r["name"] for r in hit.values())}
                found.append(item)
                for r in hit.values():
                    r["examples"].append({k: item[k] for k in ("path", "line", "statement", "sorry")})
        return found

    # ---- the listings the panel keeps ------------------------------------

    def keep_dir(self):
        """Where the listings are kept: in the project's folder .lake when Git leaves that alone
        (it holds what Lean builds), otherwise among the temporary files of this Mac."""
        if os.path.isdir(os.path.join(self.root, ".lake")):
            r = self.git.git("check-ignore", "-q", "--", ".lake/panel-review/x.json", background=True)
            if r["code"] == 0:
                return os.path.join(self.root, ".lake", "panel-review")
        return os.path.join(tempfile.gettempdir(), "lean-panel-review-%s" % hashlib.sha1(self.root.encode("utf-8")).hexdigest()[:12])

    def kept(self, tree):
        """The listing kept for a state of the files, or None."""
        if not tree:
            return None
        try:
            with open(os.path.join(self.keep_dir(), "%s-f%d.json" % (tree, REVIEW_FORMAT)), "r", encoding="utf-8") as f:
                data = json.load(f)
            if data.get("format") == REVIEW_FORMAT and data.get("tree") == tree and isinstance(data.get("consts"), dict):
                return data
        except (OSError, ValueError):
            pass
        return None

    def keep(self, tree, listing):
        """Keep a listing under the name of the state of the files it was made from."""
        d = self.keep_dir()
        data = dict(listing, tree=tree, made=time.time())
        try:
            os.makedirs(d, exist_ok=True)
            tmp = os.path.join(d, ".writing-%d" % os.getpid())
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
            os.replace(tmp, os.path.join(d, "%s-f%d.json" % (tree, REVIEW_FORMAT)))
            mine = sorted((x for x in os.listdir(d) if re.match(r"^[0-9a-f]{40,64}-f\d+\.json$", x)),
                          key=lambda x: os.path.getmtime(os.path.join(d, x)))
            for x in mine[:-REVIEW_KEEP]:          # the panel's own notes only: never a file of the project
                os.unlink(os.path.join(d, x))
        except OSError:
            return False
        return True

    def tree_of(self, ref):
        r = self.git.git("rev-parse", "-q", "--verify", ref + "^{tree}", background=True)
        return r["out"].strip() if r["code"] == 0 else None

    # ---- what a branch changes ---------------------------------------------

    VIEW_KEYS = ("id", "name", "short", "kind", "kw", "path", "line", "start", "end", "sig", "doc", "status",
                 "axioms", "extra", "rests_on", "safety", "private", "also", "paper", "examples")
    # a changed result whose statement Lean prints exactly as before: where the difference lies
    CHANGED_HOW = {
        "body": "Lean prints its statement as before. What changed is its body: what it is defined to be.",
        "statement": "Lean prints the statement as before. The difference is in what is not printed: an implicit argument, a universe or an instance.",
        "parts": "Lean prints its statement as before. What changed is one of its parts: a constructor, or something Lean made for it.",
        "kind": "It is now a different kind of thing.",
    }
    DECLARED = re.compile(r"(?m)^[ \t]*(?:@\[[^\]\n]*\][ \t]*)*(?:(?:private|protected|public|noncomputable|unsafe|partial|nonrec|scoped|local)[ \t]+)*"
                          r"(theorem|lemma|def|abbrev|instance|structure|class|inductive|axiom|opaque)[ \t]+([^\s:(\[{⦃]+)")

    @classmethod
    def view(cls, r, **more):
        v = {k: r.get(k) for k in cls.VIEW_KEYS}
        v.update(more)
        return v

    @staticmethod
    def _inside(h, start, end):
        """Does a changed place lie wholly inside the lines start..end?"""
        if h["new_n"]:
            return h["new"] >= start and h["new"] + h["new_n"] - 1 <= end
        return start <= h["new"] < end

    @staticmethod
    def _touches(h, start, end):
        if h["new_n"]:
            return h["new"] <= end and h["new"] + h["new_n"] - 1 >= start
        return start <= h["new"] < end

    def changed_files(self, st, base_sha):
        """The files that differ from the recorded change `base_sha`: {path: "new" | "changed" | "removed"}."""
        files = collections.OrderedDict()
        r = self.git.git("diff", "--no-ext-diff", "--no-renames", "--name-status", "-z", base_sha, "--", background=True)
        parts = r["out"].split("\0") if r["code"] == 0 else []
        for i in range(0, len(parts) - 1, 2):
            base = os.path.basename(parts[i + 1])
            if base != ".DS_Store" and not base.startswith(".panel-save-"):
                files[parts[i + 1]] = {"A": "new", "D": "removed"}.get(parts[i][:1], "changed")
        for f in st["files"]:
            if f["kind"] == "new":
                files.setdefault(f["path"], "new")
        return files

    def hunks_of(self, base_sha, path, kind):
        if kind == "new":
            lines = self.text_of(path)
            if lines and lines[-1] == "":
                lines = lines[:-1]
            return [{"old": 0, "old_n": 0, "new": 1, "new_n": len(lines), "minus": [], "plus": list(lines)}] if lines else []
        r = self.git.git("diff", "--no-ext-diff", "--no-renames", "-U0", base_sha, "--", path, background=True)
        return parse_hunks(r["out"]) if r["code"] == 0 else []

    def compare(self, new, st, base_sha, base):
        """What the files on this Mac change against the recorded change `base_sha`.
        `new`: Lean's listing of the files as they are, or None when Lean's check does not pass.
        `base`: the listing kept for `base_sha`, or None.  With both, results are compared as Lean
        holds them; otherwise by the text of the files."""
        exact = bool(new and base)
        files = self.changed_files(st, base_sha)
        hunks = {p: self.hunks_of(base_sha, p, k) for p, k in files.items() if p.lower().endswith(".lean")}
        out = {"exact": exact, "added": [], "changed": [], "rests": [], "removed": [], "quiet": [], "comments": [],
               "lines": [], "files": [],
               "plus": [(p, h["new"] + k, l) for p, hs in hunks.items() for h in hs for k, l in enumerate(h["plus"])]}
        results = new["results"] if new else []
        by_id = {r["id"]: r for r in results}
        base_by_id = {r["id"]: r for r in base["results"]} if exact else {}

        def places(r):
            """The changed places that touch a result, each cut down to the lines of the result:
            the new lines inside it, and the old lines that stood inside it before."""
            b = base_by_id.get(r["id"])
            out_ = []
            for h in hunks.get(r["path"], []):
                if not self._touches(h, r["start"], r["end"]):
                    continue
                plus = [(h["new"] + k, l) for k, l in enumerate(h["plus"]) if r["start"] <= h["new"] + k <= r["end"]]
                if b is not None and b["path"] == r["path"]:
                    minus = [(h["old"] + k, l) for k, l in enumerate(h["minus"]) if b["start"] <= h["old"] + k <= b["end"]]
                    doc_only = all(n < r["line"] for n, _ in plus) and all(n < b["line"] for n, _ in minus)
                else:
                    minus = [(h["old"] + k, l) for k, l in enumerate(h["minus"])]
                    doc_only = bool(plus) and all(n < r["line"] for n, _ in plus)
                if any(l.strip() for _, l in plus + minus):
                    out_.append({"at": max(r["start"], h["new"] + (0 if h["new_n"] else 1)), "minus": [l for _, l in minus[:60]],
                                 "plus": [l for _, l in plus[:60]], "more": max(0, len(minus) - 60) + max(0, len(plus) - 60),
                                 "new": h["new"], "new_n": h["new_n"], "doc_only": doc_only})
            return out_

        def name_of(r):
            return r["name"] or r["short"]

        if exact:
            nc, bc = new["consts"], base["consts"]

            def content(listing, main):
                c = listing["consts"].get(main)
                return None if c is None else [(n, listing["consts"][n]["own"]) for n in [main] + sorted(c["ctors"])
                                                 if n in listing["consts"]]
            for r in results:
                hs = places(r)
                b = base_by_id.get(r["id"])
                if b is None:
                    out["added"].append(self.view(r, places=[]))
                    continue
                mine = {r["main"]} | set(nc[r["main"]]["ctors"])
                differs = [n for n in self.reach(nc, r["main"]) - mine if n not in bc or bc[n]["own"] != nc[n]["own"]]
                why = sorted({name_of(by_id[i]) for i in {new["owner"].get(n) for n in differs} if i and i != r["id"] and i in by_id})
                was, now = content(base, b["main"]), content(new, r["main"])
                if r["kind"] != "notation" and (now != was or (differs and not why)):
                    # what differs: the statement, the body of a definition, or a part (a constructor, a helper Lean made)
                    o, n = bc[b["main"]]["own"].split(":"), nc[r["main"]]["own"].split(":")
                    what = "kind" if o[0] != n[0] else "statement" if o[1] != n[1] else "body" if o[2:] != n[2:] else "parts"
                    out["changed"].append(self.view(r, before={"sig": b["sig"], "doc": b["doc"], "kind": b["kind"]}, what=what,
                                                    places=[h for h in hs if not h["doc_only"]]))
                elif why:
                    out["rests"].append(self.view(r, why=why))
                elif any(not h["doc_only"] for h in hs):
                    out["quiet"].append({"name": name_of(r), "path": r["path"], "line": r["line"],
                                         "what": "proof" if r["kind"] == "theorem" else "text"})
                if r["kind"] != "notation" and r["doc"] != b["doc"]:
                    out["comments"].append({"name": name_of(r), "path": r["path"], "line": r["line"],
                                            "before": b["doc"], "after": r["doc"]})
            for b in base["results"]:
                if b["id"] not in by_id:
                    out["removed"].append(self.view(b, status=None, axioms=None))
        else:
            touched = set()
            for r in results:
                hs = places(r)
                kind = files.get(r["path"])
                if kind == "new":
                    out["added"].append(self.view(r, places=[]))
                    touched.add(r["id"])
                    continue
                if not hs:
                    continue
                old = "\n".join(self.old_text_of(base_sha, r["path"]))
                was = {m.group(2).split(".")[-1] for m in self.DECLARED.finditer(old)}
                if r["kind"] == "notation":
                    was = set() if all(" ".join(l.split()) != r["short"] for l in old.split("\n")) else {r["short"]}
                if r["short"].split(".")[-1] not in was and r["short"] not in was:
                    out["added"].append(self.view(r, places=[]))
                    touched.add(r["id"])
                    continue
                lines = self.text_of(r["path"])
                e = statement_end(lines, r["line"] - 1, r["sel_end"], r["end"] - 1) if r["kind"] in ("theorem", "axiom") else None
                last = e[0] + 1 if e else r["end"]
                in_doc = [h for h in hs if self._inside(h, r["start"], r["line"] - 1)] if r["line"] > r["start"] else []
                in_doc = [h for h in in_doc if h["new_n"]]
                in_statement = [h for h in hs if h not in in_doc and self._touches(h, r["line"], last)]
                if r["kind"] in ("theorem", "axiom") and not in_statement and len(in_doc) < len(hs):
                    out["quiet"].append({"name": name_of(r), "path": r["path"], "line": r["line"], "what": "proof"})
                elif len(in_doc) < len(hs):
                    out["changed"].append(self.view(r, before=None, what="text", places=[h for h in hs if h not in in_doc]))
                    touched.add(r["id"])
                if in_doc:
                    out["comments"].append({"name": name_of(r), "path": r["path"], "line": r["line"],
                                            "before": "\n".join(l for h in in_doc for l in h["minus"]),
                                            "after": "\n".join(l for h in in_doc for l in h["plus"])})
            if new:
                moved = {n for r in results if r["id"] in touched for n in r["consts"]}
                for r in results:
                    if r["id"] in touched:
                        continue
                    deep = self.reach(new["consts"], r["main"]) & moved
                    why = sorted({name_of(by_id[i]) for i in {new["owner"].get(n) for n in deep} if i and i != r["id"] and i in by_id})
                    if why:
                        out["rests"].append(self.view(r, why=why))
                        out["quiet"] = [q for q in out["quiet"] if q["name"] != name_of(r)]
            # what the old files declared and the new ones do not, by name
            for p, kind in files.items():
                if not p.lower().endswith(".lean") or kind == "new":
                    continue
                now = {r["short"].split(".")[-1] for r in results if r["path"] == p}
                old_lines = self.old_text_of(base_sha, p)
                for m in self.DECLARED.finditer("\n".join(old_lines)):
                    short = m.group(2).split(".")[-1]
                    if new and (short not in now or kind == "removed"):
                        line = "\n".join(old_lines)[:m.start(2)].count("\n") + 1
                        out["removed"].append({"id": m.group(2), "name": m.group(2), "short": short, "kind": KIND_WORD.get(m.group(1), m.group(1)),
                                               "kw": m.group(1), "path": p, "line": line, "sig": " ".join(old_lines[line - 1].split()),
                                               "doc": "", "status": None, "axioms": None, "extra": [], "rests_on": [], "safety": "", "also": []})
        # under each new or changed thing, the results that rest on it
        for r in out["added"] + out["changed"]:
            r["used_by"] = sorted(x["name"] or x["short"] for x in out["rests"] if (r["name"] or r["short"]) in x["why"])
        # the changed lines that belong to no result: imports, variables, namespaces, options, and
        # whatever stands in a file that Lean does not read
        for p, hs in hunks.items():
            spans = [(r["start"], r["end"]) for r in results if r["path"] == p]
            old_spans = [(r["start"], r["end"]) for r in base["results"] if r["path"] == p] if exact else None
            rest = []
            for h in hs:
                plus = [l for k, l in enumerate(h["plus"]) if l.strip() and not any(a_ <= h["new"] + k <= b_ for a_, b_ in spans)]
                if old_spans is not None:
                    minus = [l for k, l in enumerate(h["minus"]) if l.strip() and not any(a_ <= h["old"] + k <= b_ for a_, b_ in old_spans)]
                else:
                    minus = [] if any(self._touches(h, a_, b_) for a_, b_ in spans) else [l for l in h["minus"] if l.strip()]
                if plus or minus:
                    rest.append({"at": h["new"] + (0 if h["new_n"] else 1), "minus": minus[:60], "plus": plus[:60],
                                 "more": max(0, len(minus) - 60) + max(0, len(plus) - 60)})
            if rest:
                out["lines"].append({"path": p, "kind": files.get(p), "places": rest})
        for p, kind in files.items():
            low = p.lower()
            if low.endswith(".lean") and os.path.basename(p) != "lakefile.lean":
                group = "lean"
            elif os.path.basename(p) in SETTINGS_FILES:
                group = "settings"
            elif p.startswith(".github/"):
                group = "workflow"
            elif p.startswith("panel/"):
                group = "panel"
            else:
                group = "other"
            out["files"].append({"path": p, "kind": kind, "group": group})
        out["files"].sort(key=lambda f: (("settings", "workflow", "lean", "other", "panel").index(f["group"]), f["path"].lower()))
        return out

    # ---- the review itself -------------------------------------------------

    @staticmethod
    def state_words(r):
        """The state of a result in the words of the list of results."""
        s = r.get("status")
        if s == "proved":
            how = "" if r.get("axioms") is None else " · no axioms" if not r["axioms"] else " · standard axioms only"
            return ("Proved" if r["kind"] == "theorem" else "Complete") + how
        if s == "open":
            return "Open: proof missing" if r["kind"] == "theorem" else "Open: not finished"
        if s == "rests":
            return "Rests on " + ", ".join(r["rests_on"]) if r.get("rests_on") else "Rests on an open result"
        if s == "axiom":
            return "Assumed without proof (axiom)"
        if s == "axioms":
            return "Rests on the assumption " + ", ".join(r.get("extra") or [])
        if s == "notation":
            return ""
        return "Not determined" if s else ""

    def run(self, rec):
        app, git = self.app, self.git
        st = git.status()
        if st["situation"]["code"] in BLOCKING:
            return {"ok": False, "summary": "No review was made. " + st["situation"]["text"]}
        made = time.time()
        built = app.build(rec)
        st = git.status()
        mods = self.modules()
        new, trouble = None, None
        if built["ok"]:
            try:
                new = self.listing(rec, mods)
            except ReviewError as e:
                trouble = str(e)
        branch = st["branch"]
        default = st.get("default") or "main"
        ref = "origin/" + default if git.ref_exists("refs/remotes/origin/" + default) else default
        head, tip = git.rev("HEAD"), git.rev(ref)
        base_sha, main_ahead = None, 0
        if head and tip:
            mb = git.git("merge-base", "HEAD", ref, background=True)["out"].strip() or None
            if mb and (mb != head or st["files"]):
                base_sha = mb
            c = git.git("rev-list", "--count", "HEAD.." + ref, background=True)
            main_ahead = int(c["out"].strip() or 0) if c["code"] == 0 and c["out"].strip().isdigit() else 0
        base = self.kept(self.tree_of(base_sha)) if base_sha and new else None
        if new and not st["files"]:
            self.keep(self.tree_of("HEAD"), new)
        changes = self.compare(new, st, base_sha, base) if base_sha else None
        mode = "none" if not base_sha else "exact" if (new and base) else "text"
        remote_sha = git.rev("refs/remotes/origin/" + branch) if branch else None
        gh = app.github.view(st, remote_sha) if st["ok"] else {}

        results = [self.view(r) for r in new["results"]] if new else []
        for r in results:
            r["state"] = self.state_words(r)
        if changes:
            for key in ("added", "changed", "rests", "removed"):
                for r in changes[key]:
                    r["state"] = self.state_words(r)

        # ---- the state of things ----
        lines = []

        def say(kind, text):
            lines.append({"kind": kind, "text": text})
        secs = next((c.get("seconds") for c in rec if c.get("argv") == ["lake", "build"]), None)
        if built["ok"]:
            say("ok", "Lean's check of the whole project passes on this Mac (lake build%s)." % (", %s" % span(secs) if secs is not None else ""))
        else:
            say("bad", built["summary"] + " The results cannot be listed until the check passes.")
        if trouble:
            say("bad", trouble)
        waiting = [r for r in results if r["status"] in ("open", "rests")]
        examples = (new.get("examples") or []) if new else []
        hollow = [e for e in examples if e["sorry"]]
        if new:
            say("ok" if not waiting else "warn", "No proof is missing." if not waiting else
                "%d result%s not finished: a proof is missing, or it rests on one that is." % (len(waiting), " is" if len(waiting) == 1 else "s are"))
            if hollow:
                say("warn", "%d worked example%s sorry: Lean accepts %s without a proof. See \"Worth a look\"."
                    % (len(hollow), " contains" if len(hollow) == 1 else "s contain", "it" if len(hollow) == 1 else "them"))
        short = lambda sha: (sha or "")[:7]
        if mode == "none":
            if st.get("on_default"):
                say("info", "This is %s as it stands on this Mac. There is nothing to compare it with; the page lists the project." % default)
            else:
                say("info", "This branch holds nothing that %s does not hold. The page lists the project as it stands." % default)
        else:
            on_main = bool(st.get("on_default"))
            against = ("%s as last recorded (change %s)" if on_main else "%s where this branch left it (change %s)") % (default, short(base_sha))
            if mode == "exact":
                say("ok", "Compared with %s: result by result, as Lean holds them." % against)
            elif new:
                if on_main:
                    way = ("record your change (the panel asks for a new branch). Then open %s from the Branch menu, click Review there, "
                           "come back to the new branch and click Review again." % default)
                elif main_ahead:
                    way = ("bring %s into this branch first (Branch menu). Then open %s, click Review there, come back to this branch "
                           "and click Review again." % (default, default))
                else:
                    way = "open %s from the Branch menu, click Review there, come back to this branch and click Review again." % default
                say("warn", "Compared with %s by the text of the files only. Lean's reading of %s in that state is not kept on this Mac, "
                    "so the panel cannot tell whether a statement means the same as before. For the exact comparison: %s" % (against, default, way))
            else:
                say("warn", "Compared with %s by the text of the files only." % against)
            if mode == "exact" and (base.get("lean") or "") != new["lean"]:
                say("warn", "Lean's version differs: %s for %s, %s now. The forms that Lean holds can differ for that reason alone, so "
                    "results may be listed as changed that mean the same." % (base.get("lean") or "not known", against, new["lean"]))
        if main_ahead and base_sha:
            say("warn", "%s has %d change%s that this branch does not have. After a merge, %s holds both; this review does not cover "
                "the two together. To cover them, bring %s into this branch (Branch menu) and review again."
                % (default, main_ahead, "" if main_ahead == 1 else "s", default, default))
        elif main_ahead and st.get("on_default"):
            say("warn", "GitHub has %d change%s in %s that this Mac does not have. Click Get latest." % (main_ahead, "" if main_ahead == 1 else "s", default))
        elif main_ahead:
            say("info", "%s has moved on by %d change%s since. This page lists the branch, not %s." % (default, main_ahead, "" if main_ahead == 1 else "s", default))
        n_files = len(st["files"])
        unsent = st["ahead"] if st["upstream"] and not st["gone"] else None
        if n_files:
            say("warn", "%d file%s on this Mac %s changed and not recorded. The review reads the files as they are now. GitHub does not have these changes."
                % (n_files, "" if n_files == 1 else "s", "is" if n_files == 1 else "are"))
        if branch and not st.get("on_default"):
            if not remote_sha:
                say("warn", "This branch is on this Mac only. GitHub does not have it.")
            elif unsent:
                say("warn", "%d recorded change%s not sent. GitHub would merge an older state than the one reviewed here."
                    % (unsent, " is" if unsent == 1 else "s are"))
            elif st["behind"]:
                say("warn", "GitHub has %d change%s in this branch that this Mac does not have. Click Get latest and review again."
                    % (st["behind"], "" if st["behind"] == 1 else "s"))
            elif not n_files:
                say("ok", "This Mac and GitHub hold the same state of this branch (change %s)." % short(head))
            pr = gh.get("pr")
            if pr:
                say("info", "Pull request #%s is open: %s" % (pr.get("number"), pr.get("title") or ""))
            elif gh.get("unseen"):
                say("info", "Pull requests: %s." % gh["unseen"].lower())
            else:
                say("info", "No pull request is open for this branch.")
            rb = gh.get("rebuild") or {}
            if rb.get("state") in ("passed", "failed", "running"):
                both = ""
                if rb.get("merged") is not None:
                    both = ", alone and as %s would be after the merge" % (rb.get("into") or default) if rb.get("merged") == rb.get("state") \
                        and rb.get("alone") in (None, rb.get("state")) else " (alone: %s; as merged: %s)" % (rb.get("alone") or "not known", rb.get("merged"))
                older = "" if not remote_sha or rb.get("sha") == short(remote_sha) else ", which is not the newest change of this branch"
                say({"passed": "ok", "failed": "bad", "running": "info"}[rb["state"]],
                    "GitHub's rebuild of change %s%s: %s%s." % (rb.get("sha") or "?", older, {"passed": "passed", "failed": "failed", "running": "still running"}[rb["state"]], both))
            elif remote_sha:
                say("info", "GitHub's rebuild: %s." % (rb.get("text") or "not known").lower())
        info = app.project_info()
        say("info", "Lean: %s%s." % (new["lean"] if new else info.get("toolchain") or "version not known", "; the project uses Mathlib" if info.get("mathlib") else ""))

        # ---- worth a look ----
        flags = []
        unread = []
        if new:
            read = set(new["read"])
            unread = sorted(p for m, p in mods["files"].items() if m not in read)
            if unread:
                flags.append({"kind": "warn", "text": "Lean files that no other file imports. The check of the whole project and GitHub's rebuild "
                              "do not read them, and this review does not list what they state.", "items": unread})
            exits = []
            for m in new["read"]:
                p = mods["files"].get(m)
                for i, l in enumerate(self.text_of(p) if p else []):
                    if re.match(r"^\s*#exit\b", l):
                        exits.append("%s, line %d" % (p, i + 1))
            if exits:
                flags.append({"kind": "bad", "text": "#exit: Lean stops reading a file at this line. Whatever stands below it is not checked.", "items": exits})
            risky = ["%s (%s)" % (r["name"] or r["short"], r["safety"]) for r in results if r.get("safety")]
            if risky:
                flags.append({"kind": "warn", "text": "Definitions marked unsafe or partial. Lean does not check them as it checks the rest.", "items": risky})
            opaque = [r["name"] for r in results if r["kind"] == "opaque"]
            if opaque:
                flags.append({"kind": "info", "text": "Things declared opaque: they have a statement, and Lean hides what they are.", "items": opaque})
            native = [r["name"] or r["short"] for r in results
                      if any(a in ("Lean.ofReduceBool", "Lean.trustCompiler") or "native_decide" in a for a in (r.get("axioms") or []))]
            if native:
                flags.append({"kind": "warn", "text": "Results that rest on running compiled code (native_decide) and not on Lean's kernel alone.", "items": native})
            flags.extend(self.example_flags(results, examples))
        if changes:
            plus = changes.pop("plus", [])
            opts = ["%s, line %d: %s" % (p, n, " ".join(l.split())[:120]) for p, n, l in plus if re.match(r"^\s*set_option\b", l)]
            if opts:
                flags.append({"kind": "warn", "text": "New or changed set_option lines. They change how Lean reads what follows.", "items": opts})
            attrs = ["%s, line %d: %s" % (p, n, " ".join(l.split())[:120]) for p, n, l in plus if re.search(r"@\[[^\]]*\b(implemented_by|extern|csimp)\b", l)]
            if attrs:
                flags.append({"kind": "warn", "text": "New lines that tell Lean to run other code than the definition says (implemented_by, extern, csimp).", "items": attrs})
            sets = [f["path"] for f in changes["files"] if f["group"] == "settings"]
            whose = "The changes on this Mac touch" if st.get("on_default") else "This branch changes"
            if sets:
                flags.append({"kind": "warn", "text": whose + " the project's settings: which Lean, which libraries, which files are checked. "
                              "With other libraries a statement can mean something else although no line of it changed.", "items": sets})
            flows = [f["path"] for f in changes["files"] if f["group"] == "workflow"]
            if flows:
                flags.append({"kind": "warn", "text": whose + " what GitHub runs for its rebuild.", "items": flows})

        # ---- axioms ----
        axioms = None
        if new:
            with_ax = [r for r in results if r.get("axioms")]
            declared = [r["name"] for r in results if r["kind"] == "axiom"]
            beyond = [{"name": r["name"] or r["short"], "axioms": r["extra"]} for r in results if r.get("extra") and r["kind"] != "axiom"]
            standard = sorted({a for r in results for a in (r.get("axioms") or []) if a in STANDARD_AXIOMS}, key=STANDARD_AXIOMS.index)
            if declared or beyond:
                word = "Some results rest on more than Lean's three standard axioms."
            elif standard:
                word = "%d result%s on axioms, and only on Lean's standard ones: %s." % (
                    len([r for r in with_ax if r["status"] == "proved"]), " rests" if len([r for r in with_ax if r["status"] == "proved"]) == 1 else "s rest",
                    ", ".join(standard))
            else:
                word = "No result rests on an axiom."
            axioms = {"text": word, "declared": declared, "beyond": beyond, "standard": standard}

        # ---- every result, file by file ----
        every = []
        if new:
            for p in sorted({r["path"] for r in results}, key=str.lower):
                every.append({"path": p, "results": [r for r in results if r["path"] == p]})
        counts = collections.OrderedDict()
        for r in results:
            counts[r["kind"]] = counts.get(r["kind"], 0) + 1
        paper = self.by_paper(results)

        ident = git.identity()
        data = {"made": made, "panel": VERSION, "project": app.name, "by": ident.get("name") or "",
                "of": [branch, st.get("oid"), sorted((f["path"], f["kind"]) for f in st["files"])],
                "branch": branch, "default": default, "on_default": bool(st.get("on_default")),
                "head": short(head), "base": short(base_sha) if base_sha else None, "mode": mode,
                "built": bool(built["ok"]), "listed": bool(new), "state": lines,
                "changes": changes, "waiting": [r for r in results if r["status"] in ("open", "rests", "unknown")],
                "axioms": axioms, "flags": flags, "every": every, "counts": counts, "total": len(results),
                "paper": paper, "examples": len(examples),
                "kept": bool(new and not st["files"])}
        data["text"] = self.text(data)
        if not new:
            summary = "Review made, without the list of results: " + (trouble or built["summary"])
        else:
            bits = []
            if changes:
                for key, one, many in (("added", "1 new", "%d new"), ("changed", "1 changed", "%d changed"),
                                       ("rests", "1 resting on a change", "%d resting on a change"), ("removed", "1 removed", "%d removed")):
                    n = len(changes[key])
                    if n:
                        bits.append(one if n == 1 else many % n)
            what = ("of the branch %s against %s" % (branch, default)) if base_sha and not st.get("on_default") else "of the project"
            summary = "Review made %s: %d result%s%s. %s" % (what, len(results), "" if len(results) == 1 else "s",
                                                           (" (" + ", ".join(bits) + ")") if bits else "",
                                                           "No proof is missing." if not waiting else "%d not finished." % len(waiting))
        return {"ok": True, "summary": summary, "review": data}

    # ---- the review as text ------------------------------------------------

    @staticmethod
    def text(d):
        """The review as text, for the clipboard: Markdown that also reads well as it stands."""
        out = []
        w = out.append
        title = ("Review of the branch %s against %s" % (d["branch"], d["default"])) if d["mode"] != "none" and not d["on_default"] \
            else "Review of %s" % (d["branch"] or d["project"])
        w("# " + title)
        w("")
        w("Project %s, change %s. Made %s by the Lean panel %s%s." % (
            d["project"], d["head"] or "?", time.strftime("%Y-%m-%d %H:%M", time.localtime(d["made"])), d["panel"].split(" ")[0],
            (" for " + d["by"]) if d["by"] else ""))
        w("")
        w("## The state of things")
        w("")
        mark = {"ok": "ok", "warn": "LOOK", "bad": "FAILS", "info": "note"}
        for l in d["state"]:
            w("- [%s] %s" % (mark.get(l["kind"], "note"), l["text"]))

        def block(r, label=None):
            where = "%s, line %s" % (r["path"], r["line"])
            head = "**%s%s %s**" % ("private " if r.get("private") else "", r["kind"], ("`%s`" % r["name"]) if r["name"] else "")
            w("%s (%s)%s" % (head.replace("  ", " ").replace(" **", "**"), where, (" · " + r["state"]) if r.get("state") else ""))
            if r.get("doc"):
                w("")
                for l in r["doc"].split("\n"):
                    w("> " + l)
            w("")
            if label:
                w(label)
                w("")
            w("```lean")
            for l in (flow_signature(r["sig"]) if r["kind"] != "notation" else r["sig"].split("\n")):
                w(l)
            w("```")
            for a in r.get("also") or []:
                w("Made with it: %s `%s`" % (a["kind"], " ".join(a["sig"].split())))
            ex = r.get("examples") or []
            if ex:
                w("")
                w("Worked examples that mention it (%d):" % len(ex))
                w("")
                for e in ex[:EXAMPLES_SHOWN]:
                    w("- `%s` (%s, line %d)%s" % (e["statement"], e["path"], e["line"], " — contains sorry" if e["sorry"] else ""))
                if len(ex) > EXAMPLES_SHOWN:
                    w("- ... and %d more" % (len(ex) - EXAMPLES_SHOWN))
            w("")

        def diff(places):
            if not places:
                return
            w("```diff")
            for p in places:
                w("@@ line %d @@" % p["at"])
                for l in p["minus"]:
                    w("-" + l)
                for l in p["plus"]:
                    w("+" + l)
                if p.get("more"):
                    w("... %d more lines" % p["more"])
            w("```")
            w("")

        c = d["changes"]
        if c:
            w("")
            w("## What is changed on this Mac" if d["on_default"] else "## What this branch changes")
            w("")
            w("Compared %s." % ("result by result, as Lean holds them" if c["exact"] else "by the text of the files only"))
            w("")
            if not (c["added"] or c["changed"] or c["rests"] or c["removed"]):
                w("No statement or definition is new, changed or removed.")
                w("")
            for key, label in (("added", "New"), ("changed", "Changed"), ("rests", "Wording unchanged, resting on something changed"), ("removed", "Removed")):
                if not c[key]:
                    continue
                w("### %s (%d)" % (label, len(c[key])))
                w("")
                for r in c[key]:
                    block(r, "Now, as Lean reads it:" if key == "changed" and r.get("before") and r["before"]["sig"] != r["sig"] else None)
                    if key == "changed" and r.get("before"):
                        if r["before"]["sig"] != r["sig"]:
                            w("Before, as Lean read it:")
                            w("")
                            w("```lean")
                            for l in flow_signature(r["before"]["sig"]):
                                w(l)
                            w("```")
                        else:
                            w(Review.CHANGED_HOW.get(r.get("what"), Review.CHANGED_HOW["statement"]))
                        w("")
                    if key == "changed":
                        diff(r.get("places"))
                    if key == "rests":
                        w("It rests on: %s." % ", ".join("`%s`" % x for x in r["why"]))
                        w("")
                    if r.get("used_by"):
                        w("These rest on it, their wording unchanged: %s." % ", ".join("`%s`" % x for x in r["used_by"]))
                        w("")
            if c["quiet"]:
                proofs = [q["name"] for q in c["quiet"] if q["what"] == "proof"]
                texts = [q["name"] for q in c["quiet"] if q["what"] != "proof"]
                w("### Changed without a change of meaning")
                w("")
                if proofs:
                    w("Proof changed, statement %s: %s." % ("the same" if c["exact"] else "untouched", ", ".join("`%s`" % x for x in proofs)))
                if texts:
                    w("Text changed, the same to Lean: %s." % ", ".join("`%s`" % x for x in texts))
                w("")
            if c["comments"]:
                w("### Comments changed")
                w("")
                for m in c["comments"]:
                    w("`%s` (%s, line %s)" % (m["name"], m["path"], m["line"]))
                    w("")
                    w("```diff")
                    for l in (m["before"] or "").split("\n"):
                        if l.strip():
                            w("-" + l)
                    for l in (m["after"] or "").split("\n"):
                        if l.strip():
                            w("+" + l)
                    w("```")
                    w("")
            if c["lines"]:
                w("### Other changed lines in Lean files")
                w("")
                w("Lines outside any single result: imports, variables, namespaces, options. They can change what the statements below them mean."
                  + (" Lean's reading of every statement was compared, so such an effect shows above." if c["exact"] else ""))
                w("")
                for f in c["lines"]:
                    w("%s%s" % (f["path"], " (new file)" if f["kind"] == "new" else " (removed)" if f["kind"] == "removed" else ""))
                    w("")
                    diff(f["places"])
            others = [f for f in c["files"] if f["group"] != "lean"]
            if others:
                w("### Other files")
                w("")
                for f in others:
                    w("- %s (%s)" % (f["path"], f["kind"]))
                w("")
        if d["listed"]:
            w("")
            w("## Proofs that are missing")
            w("")
            if not d["waiting"]:
                w("None.")
            for r in d["waiting"]:
                w("- `%s` (%s, line %s): %s" % (r["name"] or r["short"], r["path"], r["line"], r["state"]))
            w("")
            w("## Axioms")
            w("")
            a = d["axioms"]
            w(a["text"])
            for n in a["declared"]:
                w("- `%s` is declared as an axiom: assumed without proof." % n)
            for b in a["beyond"]:
                w("- `%s` rests on %s." % (b["name"], ", ".join("`%s`" % x for x in b["axioms"])))
            w("")
        if d["flags"]:
            w("## Worth a look")
            w("")
            for f in d["flags"]:
                w("- " + f["text"])
                for i in f["items"]:
                    w("  - " + i)
            w("")
        if d.get("paper"):
            w("## By the paper's numbering")
            w("")
            w("Each of these results names its place in the paper, on a line \"Paper: ...\" of its comment.")
            w("")
            w("| In the paper | In Lean | Where | State |")
            w("| --- | --- | --- | --- |")
            for p in d["paper"]:
                w("| %s | `%s` (%s) | %s, line %s | %s |" % (p["paper"].replace("|", "/"), p["name"], p["kind"], p["path"], p["line"], p["state"] or "-"))
            w("")
        if d["listed"]:
            w("## Every result of the project (%d)" % d["total"])
            w("")
            for f in d["every"]:
                w("### " + f["path"])
                w("")
                for r in f["results"]:
                    block(r)
        return "\n".join(out).rstrip() + "\n"


# --------------------------------------------------------------------------
# The application
# --------------------------------------------------------------------------

class App:
    _UNREAD = object()

    def __init__(self, root):
        self.root = os.path.realpath(root)
        self.name = os.path.basename(self.root)
        self.key = secrets.token_urlsafe(24)
        self.port = None
        self.started = time.time()
        self.activity = Activity()
        self.action_lock = threading.Lock()
        self.busy = None
        self.errors = collections.deque(maxlen=20)
        self.fetch_proc = None
        self.fetch_state = {"running": False, "phase": "", "percent": None, "since": None, "result": None}
        self.git = Git(self)
        self.lean = Lean(self)
        self.github = GitHub(self)
        self.build_state = {"running": False, "time": None, "ok": None, "summary": "Not checked yet in this session.",
                            "problems": [], "live": ""}
        self.httpd = None
        self.stopping = threading.Event()
        # Looks at GitHub's public information (see GH_IDLE and its neighbours for the rules).
        self._gh_wanted = threading.Event()     # wakes the thread that looks
        self._gh_ask = "start"                  # a look that is owed: at the start, after Get latest, after a change there
        self._gh_watch = None                   # GitHub's rebuild of one change, followed until it has ended
        self._gh_full = 0                       # when the pull requests and rebuilds were last asked for together
        self._gh_sig = None                     # GitHub's branches as they stood at that look
        self._prs_known = None                  # the pull requests that were open at that look
        self._pr_opened = {}                    # pull requests opened since the look before: number -> when it was seen
        self._gh_followed = set()               # changes whose rebuild has been followed, or looked for, once
        self._gh_second = 0                     # when to look once more after a return from GitHub's pages
        self._gh_why = None                     # why the look that is due is made, for the report
        self._looks = collections.deque(maxlen=40)      # the looks: when, why, at what, with what result
        self._page_shown = 0                    # when a page that is shown last asked for the state
        self._page_back = 0                     # the person has just come back to the page (2: from GitHub's pages)
        self._files_cache = (0, None)
        self._waiting = (None, [])
        self.build_proc = None
        self._fetch_soon = False                # GitHub's lists name a change that this Mac does not hold: ask Git soon
        self._gh_unknown = set()                # ... such changes, each asked about once
        self._seen = self._UNREAD               # what the person has looked at of the work that waits (see _arrivals)
        self._seen_now = {}
        self._seen_lock = threading.Lock()

    # ---- project facts -------------------------------------------------

    def project_info(self, fetching=None):
        """`fetching`: whether a fetch of Mathlib runs, when the caller has looked that up already."""
        if fetching is None:
            fetching = self.fetch_state["running"]
        info = {"name": self.name, "root": self.root, "toolchain": "", "mathlib": False, "mathlib_built": False,
                "mathlib_partial": False}
        try:
            with open(os.path.join(self.root, "lean-toolchain"), "r", encoding="utf-8") as f:
                info["toolchain"] = f.read().strip()
        except OSError:
            pass
        try:
            with open(os.path.join(self.root, "lake-manifest.json"), "r", encoding="utf-8") as f:
                man = json.load(f)
            info["mathlib"] = any((p.get("name") or "").lower() == "mathlib" for p in man.get("packages", []))
        except (OSError, ValueError):
            pass
        if info["mathlib"]:
            cut_short = os.path.exists(self._mathlib_marker())
            info["mathlib_partial"] = not fetching and cut_short
            info["mathlib_built"] = not fetching and not cut_short and self._mathlib_files()
        return info

    def _mathlib_marker(self):
        """A note the panel leaves while it fetches Mathlib's compiled files.  One that is still
        there when no fetch runs tells that a fetch was cut short."""
        return os.path.join(self.root, ".lake", "panel-mathlib-fetch")

    def _mathlib_files(self):
        """Is anything of Mathlib's compiled files on this Mac?  That their folder holds something
        does not tell: the program that fetches them is compiled into the same folder (as Cache)
        before anything is downloaded.  So look for Mathlib's own files."""
        lib = os.path.join(self.root, ".lake", "packages", "mathlib", ".lake", "build", "lib")
        for d in (os.path.join(lib, "lean"), lib):
            if os.path.isdir(os.path.join(d, "Mathlib")) or os.path.isfile(os.path.join(d, "Mathlib.olean")):
                return True
        return False


    def files(self, fresh=False):
        now = time.time()
        if not fresh and self._files_cache[1] is not None and now - self._files_cache[0] < 2.0:
            return self._files_cache[1]
        st_files = {f["path"]: f["kind"] for f in self.git.status()["files"]}
        out = []
        for p in self.git.tracked_files():
            low = p.lower()
            if p.startswith("panel/") or not low.endswith(VIEWABLE):
                continue
            if any(part.startswith(".") for part in p.split("/")):
                continue                    # .github, .lake and the like are not for reading here
            if not os.path.isfile(os.path.join(self.root, p)):
                continue
            out.append({"path": p, "lean": low.endswith(".lean"), "editable": low.endswith(EDITABLE),
                        "change": st_files.get(p)})
        out.sort(key=lambda f: (0 if f["lean"] else 1, f["path"].lower()))
        self._files_cache = (now, out)
        return out

    def _resolve(self, path, must_edit=False):
        """Accept only files that the file list offers.  Returns the absolute path."""
        allowed = {f["path"]: f for f in self.files()}
        if path not in allowed:
            raise PermissionError("The panel does not open this file.")
        if must_edit and not allowed[path]["editable"]:
            raise PermissionError("The panel does not change files of this kind.")
        full = os.path.realpath(os.path.join(self.root, path))
        if not full.startswith(self.root + os.sep):
            raise PermissionError("The file lies outside the project.")
        return full

    def read_file(self, path):
        full = self._resolve(path)
        if os.path.getsize(full) > MAX_FILE:
            raise ValueError("The file is too large for the panel.")
        with open(full, "rb") as f:
            raw = f.read()
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            raise ValueError("The file is not plain text.")
        eol = "crlf" if "\r\n" in text else "lf"
        low = path.lower()
        return {"path": path, "text": text.replace("\r\n", "\n"), "sha": sha1_text(raw), "eol": eol,
                "lean": low.endswith(".lean"), "editable": low.endswith(EDITABLE)}

    def save_file(self, path, text, sha, eol, force):
        full = self._resolve(path, must_edit=True)
        with open(full, "rb") as f:
            current = f.read()
        if sha and sha1_text(current) != sha and not force:
            return {"ok": False, "conflict": True,
                    "summary": "Not saved: the file on disk was changed by another program since the panel read it."}
        data = (text.replace("\n", "\r\n") if eol == "crlf" else text).encode("utf-8")
        if len(data) > MAX_FILE:
            return {"ok": False, "summary": "Not saved: the text is too large."}
        fd, tmp = tempfile.mkstemp(prefix=".panel-save-", dir=os.path.dirname(full))
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            try:
                os.chmod(tmp, os.stat(full).st_mode & 0o777)
            except OSError:
                pass
            os.replace(tmp, full)
        except OSError as e:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            return {"ok": False, "summary": "Not saved: %s" % e}
        return {"ok": True, "sha": sha1_text(data), "summary": "Saved %s." % path}

    # ---- new files -----------------------------------------------------
    #
    # The panel makes a file only when it is asked to.  It never writes over a file that is there,
    # and it never deletes one.  A new Lean file is read by the check of the whole project, and by
    # GitHub's rebuild, only if another file imports it: so, where the folder has a main file
    # (Preview.lean for the folder Preview), the panel offers to add the line there.

    LEAN_PART = re.compile(r"^[A-Za-z][A-Za-z0-9_']*$")
    TEXT_PART = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._'-]*$")
    NEW_EXAMPLE = "for example Preview/RightGroup.lean"

    def new_file_plan(self, path):
        """Whether a file of this name can be made, and what making it would do."""
        plan = {"ok": False, "path": None, "problem": None, "lean": False, "imports": None, "note": None,
                "caution": None, "unfinished": False}

        def no(text):
            plan["problem"] = text
            return plan

        raw = path.strip() if isinstance(path, str) else ""
        # A name that is not typed to its end yet is no mistake.
        if not raw:
            plan["unfinished"] = True
            return no("Type the folder and the name of the new file, %s." % self.NEW_EXAMPLE)
        if raw.endswith("/") and "\\" not in raw and ":" not in raw and raw[0] not in "/~" and "//" not in raw:
            plan["unfinished"] = True
            return no("Now type the file's name after %s, ending in .lean, .md or .txt." % raw)
        if "\\" in raw or ":" in raw or raw[0] in "/~":
            return no("Give the place inside the project, with forward slashes, %s." % self.NEW_EXAMPLE)
        parts = raw.split("/")
        if len(raw) > 200 or len(parts) > 8:
            return no("This name is too long.")
        if any(x in ("", "..") or x[0] == "." or x != x.strip() or x[-1] == "." for x in parts):
            return no("No part of the place may be empty, begin with a dot, or end with a dot or a space.")
        name = parts[-1]
        ext = os.path.splitext(name)[1]
        if ext not in EDITABLE:
            if ext.lower() in EDITABLE:
                return no("Write the ending in small letters: %s." % ext.lower())
            return no("End the name with .lean, .md or .txt. The panel makes Lean files and text files.")
        lean = ext == ".lean"
        stem = name[:-len(ext)]
        if parts[0].lower() == "panel":
            return no("The folder panel holds the panel itself. Choose another place.")
        if lean:
            if not all(self.LEAN_PART.match(x) for x in parts[:-1] + [stem]):
                return no("For a Lean file, each folder and the name itself must begin with a letter and hold only "
                          "letters, digits, _ and '. Lean reads the place as the file's name: Preview/RightGroup.lean "
                          "is Preview.RightGroup.")
        elif not all(self.TEXT_PART.match(x) for x in parts):
            return no("Use only letters, digits, spaces, hyphens, dots, _ and ' in the names.")
        # What is there already?  A Mac does not tell Preview from preview, so neither does this.
        here = self.root
        for i, part in enumerate(parts):
            try:
                names = os.listdir(here)
            except OSError:
                names = []
            same = [x for x in names if x.lower() == part.lower()]
            if not same:
                break
            so_far = "/".join(parts[:i + 1])
            if i == len(parts) - 1:
                return no("%s is already there." % "/".join(parts[:i] + [same[0]]))
            if part not in same:
                return no("The folder %s is spelled %s here. Type it the same way." % (so_far, same[0]))
            here = os.path.join(here, part)
            if not os.path.isdir(here):
                return no("%s is a file, not a folder." % so_far)
            if not (os.path.realpath(here) + os.sep).startswith(self.root + os.sep):
                return no("The folder %s lies outside the project." % so_far)
        if self.git.git("check-ignore", "-q", "--", raw, background=True)["code"] == 0:
            return no("Git is told to leave files in this place alone (the project's file .gitignore), so the panel "
                      "could never record the file. Choose another place.")
        plan.update(ok=True, path=raw, lean=lean)
        there = self.git.elsewhere(raw)
        if there and there[0]["here"]:
            plan["caution"] = ("Take care: on GitHub this branch already holds a file of this name. Click Get latest "
                               "first, and the file comes to your Mac.")
        elif there:
            plan["caution"] = ("Take care: the branch %s already holds a file of this name, and this branch does not "
                               "have that branch's changes yet. Two files of one name, made apart, clash when both "
                               "branches go into main." % self._named(there))
        if lean:
            module = ".".join(parts[:-1] + [stem])
            if len(parts) == 1:
                plan["note"] = ("A Lean file at the top of the project is read by the check of the whole project "
                                "only if the project's settings name it or another file imports it.")
            else:
                main = parts[0] + ".lean"
                try:
                    with open(os.path.join(self.root, main), "r", encoding="utf-8") as f:
                        text = f.read()
                except (OSError, UnicodeDecodeError):
                    text = None
                if text is None:
                    plan["note"] = ("No file %s is here to import the new file. The check of the whole project will "
                                    "read it only when another file imports it." % main)
                elif re.search(r"(?m)^[ \t]*import[ \t]+%s[ \t]*\r?$" % re.escape(module), text):
                    plan["note"] = "%s already has the line that imports it." % main
                else:
                    plan["imports"] = {"file": main, "line": "import " + module}
        return plan

    @staticmethod
    def _named(there):
        """"larry-2026-12-29", or "larry-2026-12-29 (and 2 more)"."""
        return there[0]["name"] + (" (and %d more)" % (len(there) - 1) if len(there) > 1 else "")

    @staticmethod
    def _import_place(text):
        """After which line of a Lean file a new import goes: the number (from 0) of its last import
        line that is not inside a comment, or -1 when it has none.  Then the import goes first."""
        depth, last = 0, -1
        for i, line in enumerate(text.split("\n")):
            code, j = "", 0
            while j < len(line):
                two = line[j:j + 2]
                if two == "/-":
                    depth, j = depth + 1, j + 2
                elif two == "-/" and depth:
                    depth, j = depth - 1, j + 2
                elif two == "--" and not depth:
                    break
                else:
                    if not depth:
                        code += line[j]
                    j += 1
            if re.match(r"\s*import\s+\S", code):
                last = i
        return last

    @classmethod
    def _with_import(cls, text, line):
        eol = "\r\n" if "\r\n" in text else "\n"
        lines = text.replace("\r\n", "\n").split("\n")
        lines.insert(cls._import_place("\n".join(lines)) + 1, line)
        out = "\n".join(lines)
        if not out.endswith("\n"):
            out += "\n"
        return out.replace("\n", eol)

    def _make(self, rel, text):
        """Write a new file.  Fails if anything of that name is there."""
        full = os.path.join(self.root, *rel.split("/"))
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "x", encoding="utf-8", newline="") as f:
            f.write(text)

    def new_file(self, rec, path, add_import=True):
        st = self.git.status()
        if st["situation"]["code"] in BLOCKING:
            return {"ok": False, "summary": st["situation"]["text"] + ASK_CLAUDE}
        plan = self.new_file_plan(path)
        if not plan["ok"]:
            return {"ok": False, "summary": "No file was made. " + plan["problem"]}
        rel, imp = plan["path"], plan["imports"] if add_import else None
        try:
            self._make(rel, "")
        except OSError as e:
            return {"ok": False, "summary": "No file was made: %s" % (e.strerror or e)}
        said = "Made the new file %s." % rel
        both = False
        if imp:
            main = os.path.join(self.root, imp["file"])
            try:
                with open(main, "r", encoding="utf-8", newline="") as f:
                    text = f.read()
                fd, tmp = tempfile.mkstemp(prefix=".panel-save-", dir=self.root)
                try:
                    with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
                        f.write(self._with_import(text, imp["line"]))
                    os.chmod(tmp, os.stat(main).st_mode & 0o777)
                    os.replace(tmp, main)
                except OSError:
                    try:
                        os.unlink(tmp)
                    except OSError:
                        pass
                    raise
                said += (" Added the line \"%s\" to %s, so that the check of the whole project and GitHub's "
                         "rebuild read the new file." % (imp["line"], imp["file"]))
                both = True
            except (OSError, UnicodeDecodeError) as e:
                said += (" The line \"%s\" could not be added to %s (%s). Until a file imports the new one, the "
                         "check of the whole project does not read it." % (imp["line"], imp["file"], getattr(e, "strerror", None) or e))
        elif plan["lean"] and plan["imports"]:
            said += (" No file imports it yet, as you chose. Until one does, the check of the whole project and "
                     "GitHub's rebuild do not read it.")
        elif plan["note"]:
            said += " " + plan["note"]
        said += (" Both are on your Mac only, until you record and send them." if both
                 else " It is on your Mac only, until you record and send it.")
        if plan["caution"]:
            said += " " + plan["caution"]
        return {"ok": True, "summary": said, "files_changed": True, "open": rel, "stays": bool(plan["caution"])}

    def log_today_plan(self):
        """The person's log file for today: log/2026-12-30-larry.md, from the date and the first word
        of the name that Git has.  One file for each person and day, so that two people never add
        to the same file at once."""
        who = (self.git.identity()["name"].split() or [""])[0]
        # (plain letters for the file's name: José gives jose)
        plain = unicodedata.normalize("NFKD", who).encode("ascii", "ignore").decode("ascii")
        tag = re.sub(r"[^a-z0-9]+", "-", plain.lower()).strip("-")
        day = time.strftime("%Y-%m-%d")
        name = "%s%s.md" % (day, "-" + tag if tag else "")
        try:
            there = [x for x in os.listdir(os.path.join(self.root, "log")) if x.lower() == name.lower()]
        except OSError:
            there = []
        if there:
            return {"path": "log/" + there[0], "exists": True, "problem": None, "day": day, "who": who}
        path = "log/" + name
        problem = self.new_file_plan(path)["problem"]
        there = [] if problem else self.git.elsewhere(path)
        if there and there[0]["here"]:
            problem = ("Today's log, %s, is already on GitHub in this branch. Click Get latest to bring it to your "
                       "Mac, then click Today's log again." % path)
        elif there:
            problem = ("Today's log, %s, is already in the branch %s, and this branch does not have that branch's "
                       "changes yet. A second file of the same name would clash with it when both branches go into "
                       "main. To add to that log, open the branch %s from the Branch menu."
                       % (path, self._named(there), there[0]["name"]))
        return {"path": path, "exists": False, "problem": problem, "day": day, "who": who}

    def log_today(self, rec):
        st = self.git.status()
        if st["situation"]["code"] in BLOCKING:
            return {"ok": False, "summary": st["situation"]["text"] + ASK_CLAUDE}
        plan = self.log_today_plan()
        if plan["exists"]:
            return {"ok": True, "summary": "Today's log is %s." % plan["path"], "open": plan["path"], "at_end": True}
        if plan["problem"]:
            return {"ok": False, "summary": "No log file was made. " + plan["problem"]}
        head = "# %s%s\n\n" % (plan["day"], ", " + plan["who"] if plan["who"] else "")
        try:
            self._make(plan["path"], head)
        except OSError as e:
            return {"ok": False, "summary": "No log file was made: %s" % (e.strerror or e)}
        return {"ok": True, "files_changed": True, "open": plan["path"], "at_end": True,
                "summary": "Made today's log, %s. It is on your Mac only, until you record and send it." % plan["path"]}

    # ---- actions -------------------------------------------------------

    def act(self, label, fn, look=False):
        """Run one action.  `look`: the action asks what is new on GitHub, so its public information
        is read afterwards as well."""
        if not self.action_lock.acquire(False):
            return {"ok": False, "busy": True,
                    "summary": "Still working on \"%s\". Wait for it to finish." % ((self.busy or {}).get("label") or "another action")}
        self.busy = {"label": label, "since": time.time()}
        rec = []
        newer_before = newer_version()
        try:
            res = fn(rec) or {}
        except Exception as e:
            self.errors.append(traceback.format_exc())
            res = {"ok": False, "summary": "The panel itself failed during this action (%s: %s).%s"
                   % (type(e).__name__, e, ASK_CLAUDE)}
        finally:
            self.busy = None
            self.action_lock.release()
        self._files_cache = (0, None)
        newer = newer_version()
        if newer and newer != newer_before:
            res["summary"] = (res.get("summary") or "").rstrip() + NEWER_PANEL % newer.split(" ")[0]
            res["stays"] = True
        entry = self.activity.add(label, res.get("ok"), res.get("summary", ""), rec, detail=res.get("detail"))
        res["entry"] = entry["id"]
        if res.get("files_changed") and not self.lean.restart_if_project_changed():
            self.lean.close_doc()          # what the open file imports may have changed
        if res.get("pushed"):
            try:
                self.follow_rebuild()           # GitHub now rebuilds what was sent
            except Exception:
                self.errors.append(traceback.format_exc())
        elif look and self._gh_ask != "start":
            self._gh_ask = "asked"
        self._gh_wanted.set()
        return res

    # ---- looks at GitHub's public information -----------------------------
    #
    # Each look costs one or two of the 60 readings an hour that GitHub allows an internet address.
    # The panel looks: when it starts; after Get latest; while GitHub rebuilds a change that was
    # sent (the rebuilds alone, at growing intervals, until the rebuild has ended); when the person
    # comes back to the page; when its own fetch finds that something changed on GitHub; and every
    # ten minutes while the page is shown.  It keeps the hour's last readings for Get latest and
    # Send, and it does not ask before a time that GitHub has named.

    def page_seen(self, shown, back, now=None):
        """The page asked for the state: `shown` when it is in front of the person; `back` when the
        person has just returned to it (2: from one of GitHub's pages, reached by a link of the panel)."""
        if shown:
            self._page_shown = time.time() if now is None else now
        if back:
            self._page_back = max(int(self._page_back), int(back))
            self._gh_wanted.set()

    def _remote_sig(self):
        return tuple(sorted(self.git.branches()["remote_sha"].items()))

    def follow_rebuild(self, sha=None, branch=None, since=None, read=None, merged=False, soon=False):
        """Follow GitHub's rebuild of one change until it has ended: the change that was just sent;
        or (with `sha`, begun at `since`, last read at `read`) one that the page shows as running;
        or (with `merged`) the rebuild "as merged" that GitHub makes when a pull request is opened;
        or (with `soon`) one that GitHub does not list yet but is about to."""
        now = time.time()
        sent = sha is None
        if not self.github.repo():
            return
        if sent:
            branch = self.git.status().get("branch")
            sha = self.git.rev("refs/remotes/origin/" + branch) if branch else None
            if self._gh_sig is not None:
                self._gh_sig = self._remote_sig()          # that this branch moved on GitHub is no news
        if not sha:
            return
        with self.github.lock:
            runs = list(self.github.data.get("runs") or [])
        times = watch_times(GitHub.expected_seconds(runs, branch), ample=self.github.ample(now))
        since = now if since is None else min(since, now)
        ahead = next((t for t in times if t > now - since), None)
        if ahead is None:
            return                                          # it began too long ago: the ordinary looks will do
        stale = not sent and not merged and (read is None or now - read > 30)
        first = now if stale else min(since + ahead, now + 10) if soon else since + ahead
        self._gh_watch = {"sha": sha, "since": since, "times": times, "next": first, "merged": merged}
        self._gh_followed.add(sha)
        self._gh_wanted.set()

    def _gh_due(self, now):
        """The look that is due now: "full" (the pull requests and the rebuilds: two readings),
        "runs" (the rebuilds alone: one reading), or None.  self._gh_why says why, for the report."""
        gh = self.github
        shown = now - self._page_shown < 20
        back, self._page_back = self._page_back, 0
        w = self._gh_watch
        ask = self._gh_ask
        ample = gh.ample(now)                               # a signed-in person's allowance: look more often

        def due(kind, why):
            self._gh_why = why
            return kind

        if now < gh.wait_until:                             # GitHub has named a time: not before then
            return None
        if gh.wait_due:                                     # that time has come
            if not (shown or w or ask == "start"):
                return None                                 # nobody is there to see it: when the page is shown again
            gh.wait_due, self._gh_ask = False, None
            return due("full", "GitHub's time has come")
        if ask == "start":
            self._gh_ask = None
            return due("full", "the panel started")
        if ask == "asked":
            self._gh_ask = None
            # Not twice within seconds, unless Get latest has just brought something new from GitHub.
            if (now - self._gh_full >= (GH_AGAIN_AMPLE if ample else GH_AGAIN)
                    or (self._gh_sig is not None and self._remote_sig() != self._gh_sig)):
                return due("full", "Get latest")
        if self._gh_second and now >= self._gh_second:
            self._gh_second = 0
            if ample:
                return due("full", "once more after the return from GitHub's page")
        if w and now >= w["next"]:
            read = gh.data.get("runs_seen") or 0
            if 0 <= now - read < 8 and not gh.data.get("error"):
                self._gh_watched(gh.data, now)              # the rebuilds were read seconds ago, by another look: that will do
            else:
                return due("runs" if (gh.data.get("seen") and not gh.data.get("error")) else "full",
                           "following the rebuild of " + w["sha"][:7])
        if gh.sparing(now):                                 # few readings left: only what the person asks for
            return None
        if ask == "changed" and shown and now - self._gh_full >= (GH_BACK_AMPLE if ample else GH_BACK):
            return due("full", "Git showed a change on GitHub")
        if back:
            # Back from GitHub's own pages, where a pull request may just have been opened or merged:
            # that is worth a look almost at once.  Back from anywhere else: not within a minute.
            least = GH_BACK_AMPLE if ample else GH_AGAIN if back == 2 else GH_BACK if gh.comfortable(now) else GH_BACK_LOW
            if now - self._gh_full >= least:
                if back == 2 and ample:
                    self._gh_second = now + GH_SECOND       # GitHub may not show at once what was just done there
                return due("full", "back from GitHub's page" if back == 2 else "back on the page")
        if shown:
            if gh.misses:
                every, why = GH_RETRY[min(gh.misses, len(GH_RETRY)) - 1], "tried again"
            else:
                every, why = (GH_IDLE_AMPLE if ample else GH_IDLE), "of its own accord"
            if now - self._gh_full >= every:
                return due("full", why)
        return None

    def _gh_look(self, why, now):
        reason, self._gh_why = self._gh_why, None
        d = self.github.refresh(runs_only=(why == "runs"), now=now)
        if why != "runs":
            self._gh_full = now
            if self._gh_ask == "changed":
                self._gh_ask = None
            if not d.get("error"):
                self._gh_sig = self._remote_sig()
                # GitHub's lists name a change that this Mac does not hold: a branch was sent there, or
                # moved on.  Git is asked for it now, not at its next five minutes.
                named = [p.get("sha") for p in d["prs"]] + [w.get("sha") for w in (d.get("runs") or [])[:12]]
                tips = {sha for _, sha in self._gh_sig}
                ask = [x for x in dict.fromkeys(named) if x and x not in tips and x not in self._gh_unknown]
                if ask:
                    self._gh_unknown.update(ask)
                    if self.git.missing(ask):
                        self._fetch_soon = True
                # A pull request that was not there at the look before has been opened meanwhile.
                numbers = {p.get("number") for p in d["prs"]}
                opened = {k: t for k, t in self._pr_opened.items() if now - t < 600}
                if self._prs_known is not None:
                    opened.update({k: now for k in numbers - self._prs_known})
                self._prs_known, self._pr_opened = numbers, opened
        saw = self._gh_watched(d, now)
        self._looks.append((now, "rebuilds" if why == "runs" else "pull requests and rebuilds", reason or "",
                            (d.get("error") or "")[:90] or saw or "ok"))
        return d

    def _gh_watched(self, d, now):
        """After a look: has the rebuild that is being followed ended?  If not, when to ask next."""
        w, gh = self._gh_watch, self.github
        if not w:
            return None
        el = now - w["since"]
        seen = not d.get("error")
        found = GitHub._rebuilds(d["runs"], w["sha"]) if seen else None
        if not seen:
            saw = "could not look"
        elif w.get("merged") and not (found and found[4] is not None):
            saw = "%s: its rebuild as merged is not on GitHub's list yet" % w["sha"][:7]
        else:
            saw = "%s: %s" % (w["sha"][:7], found[0]) if found else "%s: not on GitHub's list yet" % w["sha"][:7]
        # Is the rebuild that is awaited on GitHub's list?  (For a pull request just opened: the one "as merged".)
        listed = bool(found) and (found[4] is not None or not w.get("merged"))
        ahead = next((t for t in w["times"] if t > el + 3), None)
        if seen and not listed and el < 30:
            ahead = min(ahead or GH_WATCH_FOR, el + 12)     # GitHub lists a rebuild within seconds: ask again soon
        over = (ahead is None                               # followed long enough: the ordinary looks go on
                or (seen and listed and found[0] != "running" and el >= 20)        # it has ended
                or (seen and not listed and el >= 90)       # GitHub lists no such rebuild
                # GitHub answered, and not with its limit: a private repository, say.  Asking again changes nothing.
                or (not seen and not gh.misses and not gh.wait_due))
        if not over:
            w["next"] = w["since"] + ahead
        elif self._gh_watch is w:                           # (a newer Send may have replaced it meanwhile)
            self._gh_watch = None
        return saw + ("" if not over else "; no longer followed")

    def _follow_if_running(self, view, branch, remote_sha, now):
        """The page shows a rebuild as running that is not being followed: it was sent from elsewhere,
        or before the panel started.  Follow it, so that its end is seen."""
        rb = view.get("rebuild") or {}
        began = rb.get("started")
        if self._gh_watch or not remote_sha or view.get("unseen"):
            return
        if rb.get("state") == "running":
            if began is not None and -120 <= now - began < GH_WATCH_FOR:
                self.follow_rebuild(sha=remote_sha, branch=branch, since=began, read=view.get("runs_seen"))
            return
        # The pull request of this branch was opened since the look before.  GitHub then rebuilds the
        # branch once more, as the project would be after merging: follow that as after a Send.
        opened = self._pr_opened.pop((view.get("pr") or {}).get("number"), None)
        if opened is not None and "merged" not in rb and now - opened < 120:
            self.follow_rebuild(sha=remote_sha, branch=branch, since=opened, merged=True)
            return
        # A change that reached GitHub minutes ago and has no rebuild on GitHub's list yet: one that was
        # merged on GitHub's page, say, and that Get latest has just brought.  GitHub is about to list
        # its rebuild.  Looked for once.
        if rb.get("state") == "none" and remote_sha not in self._gh_followed:
            self._gh_followed.add(remote_sha)
            when = self.git.commit_time(remote_sha)
            if when is not None and -120 <= now - when < 600:
                self.follow_rebuild(sha=remote_sha, branch=branch, since=when, read=view.get("runs_seen"), soon=True)

    def do_action(self, body):
        res = self._do_action(body)
        res["state"] = self.state(body.get("file"))
        return res

    def _do_action(self, body):
        name = body.get("name")
        g = self.git
        if name == "get":
            return self.act("Get latest", g.get_latest, look=True)
        if name == "replay":
            return self.act("Put my changes after GitHub's", g.replay)
        if name == "record":
            return self.act("Record my change",
                            lambda rec: g.record(rec, body.get("paths"), body.get("message"), body.get("new_branch") or None))
        if name == "send":
            return self.act("Send to GitHub", g.send)
        if name == "undo":
            return self.act("Undo my edits", lambda rec: g.undo(rec, body.get("paths")))
        if name == "switch":
            return self.act("Switch branch", lambda rec: g.switch(rec, body.get("branch") or ""))
        if name == "newbranch":
            return self.act("Start a new branch", lambda rec: g.new_branch(rec, body.get("branch") or ""))
        if name == "bringmain":
            return self.act("Bring %s into this branch" % g.default_branch(), g.bring_default)
        if name == "build":
            return self.act("Check whole project", self.build)
        if name == "newfile":
            return self.act("New file", lambda rec: self.new_file(rec, body.get("path"), body.get("add_import") is not False))
        if name == "logtoday":
            return self.act("Today's log", self.log_today)
        if name == "review":
            return self.act("Review", lambda rec: Review(self).run(rec))
        if name == "merge":
            return self.act("Merge pull request", lambda rec: self.merge_pull(rec, body.get("number"), body.get("sha")), look=True)
        if name == "mathlib":
            return self.start_mathlib()
        return {"ok": False, "summary": "Unknown action."}

    # ---- one pull request, and its merge -----------------------------------
    #
    # The panel merges a pull request only when the person clicks Merge on its page and confirms.
    # It merges only one that brings a branch of this repository into the main branch, in a state
    # that GitHub has rebuilt and whose rebuild passed.  The request goes to GitHub with the
    # person's own token and names that state, so that GitHub refuses if the branch has moved since.
    # Apart from Send, nothing else of the panel changes anything on GitHub.

    def _merge_check(self, number, st, d):
        """May the panel ask GitHub to merge this pull request?  (yes or no, why not, the pull request)"""
        pr = next((p for p in d.get("prs") or [] if p.get("number") == number), None)
        default = st.get("default") or "main"
        if pr is None:
            return False, "Pull request #%s is not open on GitHub." % number, None
        if pr.get("base") != default:
            return False, "It asks to put its branch into %s. The panel merges only into %s." % (pr.get("base") or "another branch", default), pr
        if pr.get("same_repo") is not True:
            return False, ("Its branch lies in a copy of the repository under another account. The panel does not merge "
                           "such a pull request. GitHub's page can."), pr
        if pr.get("draft"):
            return False, "It is marked as a draft on GitHub: not ready to be merged.", pr
        sha = pr.get("sha")
        found = GitHub._rebuilds(d.get("runs") or [], sha) if sha else None
        short = (sha or "?")[:7]
        if not found:
            return False, ("GitHub has not rebuilt this state of the branch (change %s), or its rebuild is not on GitHub's list yet. "
                           "The panel merges only what GitHub has rebuilt." % short), pr
        if found[0] == "running":
            return False, "GitHub's rebuild of this state (change %s) is still running. Merge when it has passed." % short, pr
        if found[0] != "passed":
            return False, "GitHub's rebuild of this state (change %s) did not pass. The panel merges only a state whose rebuild passed." % short, pr
        if found[4] is None and any(w.get("event") == "pull_request" for w in d.get("runs") or []):
            # This repository has GitHub rebuild a pull request as the project would be after the merge.
            return False, ("GitHub's rebuild of this state as %s would be after the merge is not on GitHub's list yet. "
                           "It usually appears within a minute of the pull request. Click Read again then." % default), pr
        return True, "", pr

    def pull_page(self, number, comments=True, fresh=False):
        """One pull request as the page shows it: what it says, what was written under it, how things
        stand with it, and whether the panel may merge it.  With `fresh` (the button Read again) the
        list of pull requests and the rebuilds are read anew first; without it, only when that costs
        nothing to speak of (a signed-in person's allowance) and they were read more than 20 seconds ago."""
        try:
            number = int(number)
        except (TypeError, ValueError):
            raise ValueError("No pull request was named.")
        gh = self.github
        now = time.time()
        if gh.repo() and now >= gh.wait_until and (fresh or (gh.ample(now) and now - self._gh_full > GH_PULL_FRESH)):
            self._gh_why = "Read again, on a pull request's page" if fresh else "a pull request was shown on the page"
            self._gh_look("full", now)
        st = self.git.status()
        p = gh.pull(number, comments=comments)
        if p is None:
            return {"ok": False, "number": number,
                    "summary": ("Pull request #%d is not among the open ones that the panel last saw on GitHub. "
                                "It may have been merged or closed since. Click Get latest." % number)}
        with gh.lock:
            d = {"prs": [dict(x) for x in gh.data.get("prs") or []], "runs": list(gh.data.get("runs") or [])}
        for x in d["prs"]:
            if x.get("number") == number:              # judge by the state just read: the list may be a little older
                x.update(sha=p.get("sha") or x.get("sha"), draft=bool(p.get("draft")))
        can, why, _ = self._merge_check(number, st, d)
        default = st.get("default") or "main"
        head, sha = p.get("head") or "", p.get("sha") or ""
        short = sha[:7] or "?"
        facts = []

        def say(kind, text):
            facts.append({"kind": kind, "text": text})
        if p.get("closed"):
            say("info", "GitHub now shows this pull request as %s." % p["closed"])
            can, why = False, "It is %s already." % p["closed"]
        if p.get("draft"):
            say("warn", "It is marked as a draft on GitHub: not ready to be merged.")
        found = GitHub._rebuilds(d["runs"], sha) if sha else None
        if found:
            words = {"passed": "passed", "failed": "failed", "running": "is still running"}
            word = words.get(found[0], "ended as: " + found[1].lower())
            a = GitHub._run_state(found[3])[0] if found[3] is not None else None
            m = GitHub._run_state(found[4])[0] if found[4] is not None else None
            if m is None:
                both = ""
            elif a is None and m == found[0]:
                both = ", as %s would be after the merge" % default
            elif a == m == found[0]:
                both = ", alone and as %s would be after the merge" % default
            else:
                word, both = "", "alone: %s; as %s would be after the merge: %s" % (
                    {"running": "still running"}.get(a, a) or "not on GitHub's list", default, {"running": "still running"}.get(m, m))
            say({"passed": "ok", "failed": "bad", "running": "info"}.get(found[0], "warn"),
                ("GitHub's rebuild of this state (change %s) %s%s." % (short, word, both)) if word
                else "GitHub's rebuilds of this state (change %s): %s." % (short, both))
        else:
            say("warn", "GitHub's list shows no rebuild of this state (change %s)." % short)
        if p.get("mergeable") is False:
            say("bad", "GitHub reports that the branch clashes with %s: both changed the same lines. Bring %s into the branch first." % (default, default))
            if can:
                can, why = False, "The branch clashes with %s. Bring %s into the branch first." % (default, default)
        elif p.get("mergeable") is True and p.get("held"):
            say("ok", "The branch does not clash with %s." % default)
            say("warn", "GitHub reports that its rules for %s hold this pull request back: a required approval or check is missing. "
                "GitHub's page says which. If you merge now, GitHub will probably refuse and say why." % default)
        elif p.get("mergeable") is True:
            say("ok", "The branch does not clash with %s: GitHub can merge it." % default)
        elif not p.get("closed") and not p.get("note"):
            say("info", "GitHub has not said yet whether the branch clashes with %s. Click Read again in a moment." % default)
        there = self.git.rev("refs/remotes/origin/" + head) if head else None
        local = self.git.rev("refs/heads/" + head) if head else None
        on_it = bool(head) and st.get("branch") == head
        if there != sha:
            say("info", "This Mac has not been told of this state of the branch yet. Click Get latest.")
        elif on_it and local == sha and not st["files"]:
            say("ok", "This Mac holds this very state: it is the branch that is open.")
        elif on_it:
            say("warn", "The branch is open on this Mac, but not in this state: %s"
                % ("files are changed and not recorded." if local == sha else "click Get latest."))
        else:
            say("info", "To read this state on this Mac: click the branch's name at the left, under On GitHub%s."
                % ("" if local in (None, sha) else ", then Get latest"))
        rv = Review(self)
        kept = rv.kept(rv.tree_of(sha)) if (sha and there == sha) else None
        if kept:
            when = kept.get("made")
            open_ = [r for r in kept.get("results") or [] if r.get("status") in ("open", "rests")]
            say("ok" if not open_ else "warn", "A review of exactly this state of the files was made on this Mac%s. It found %s."
                % (time.strftime(" (%d %B, %H:%M)", time.localtime(when)).replace(" (0", " (") if when else "",
                   "no missing proof" if not open_ else "%d result%s not finished: a proof is missing, or it rests on one that is"
                   % (len(open_), "" if len(open_) == 1 else "s")))
        else:
            say("warn", "No review of this state has been made on this Mac. To make one: open the branch, then click Review.")
        if can and not gh.signed:
            can, why = False, "Merging needs the GitHub token that Git keeps for Send. " + (gh.unsigned_why or "The panel could not use it just now.")
        out = {k: p.get(k) for k in ("number", "title", "url", "author", "head", "base", "draft", "asked", "body", "created", "updated",
                                      "comments", "comments_read", "note", "closed", "read")}
        out.update(ok=True, sha=sha, short=short, default=default, facts=facts, can_merge=bool(can), why_not=why or None,
                   on_it=on_it, signed=bool(gh.signed))
        self.mark_seen(head)
        return out

    def merge_pull(self, rec, number, sha):
        """Ask GitHub to merge a pull request: only on the person's click, and only what _merge_check allows."""
        gh = self.github
        try:
            number = int(number)
        except (TypeError, ValueError):
            return {"ok": False, "summary": "Not merged: no pull request was named."}
        if not gh.repo():
            return {"ok": False, "summary": "Not merged: the project's address is not on github.com."}
        # What is merged is what GitHub holds at this moment: look afresh first.
        self._gh_why = "before a merge"
        d = self._gh_look("full", time.time())
        if d.get("error"):
            return {"ok": False, "summary": "Not merged: the panel could not read GitHub just now. " + d["error"]}
        st = self.git.status()
        ok, why, pr = self._merge_check(number, st, d)
        if not ok:
            return {"ok": False, "summary": "Not merged. " + why}
        if not isinstance(sha, str) or pr.get("sha") != sha:
            return {"ok": False, "summary": ("Not merged: the branch has changed on GitHub since this page read it. "
                                             "Click Read again, look at what is new, and merge then.")}
        default = st.get("default") or "main"
        token = gh._token(time.time())
        if not token:
            return {"ok": False, "summary": "Not merged: merging needs the GitHub token that Git keeps for Send. %s"
                    % (gh.unsigned_why or "GitHub refused it a moment ago.")}
        code, data, trouble = gh.put_merge(number, sha, token, rec)
        token = None
        said = str(data.get("message") or "").strip()
        what = "pull request #%d (branch %s)" % (number, pr.get("head"))
        if code == "200" and data.get("merged"):
            self.git.fetch(rec)
            try:                                    # GitHub now rebuilds the main branch as it stands after the merge
                if isinstance(data.get("sha"), str):
                    self.follow_rebuild(sha=data["sha"], branch=default, since=time.time(), soon=True)
            except Exception:
                self.errors.append(traceback.format_exc())
            note = ""
            if st.get("branch") == pr.get("head"):
                note = (" This Mac is still on the branch %s. To go on from the merged state: open %s with the Branch button and click Get latest."
                        % (pr.get("head"), default))
            elif st.get("on_default"):
                note = " Click Get latest to bring the merged state to this Mac."
            return {"ok": True, "merged": number, "stays": True,
                    "summary": "Merged %s into %s. GitHub now rebuilds %s.%s" % (what, default, default, note)}
        if code is None:
            return {"ok": False, "summary": "Not merged: GitHub could not be reached (%s). Nothing was changed." % trouble}
        if code == "409":
            why = "the branch changed on GitHub while the merge was asked for. Click Read again, look at what is new, and merge then."
        elif code == "405":
            why = ("GitHub cannot merge it as it stands%s. If the branch clashes with %s, bring %s into the branch first."
                   % ((" (it says: %s)" % said) if said else "", default, default))
        elif code == "401":
            why = "GitHub refused the sign-in that Git keeps (the token may have expired)."
        elif code in ("403", "404"):
            why = ("GitHub does not let this sign-in merge here%s. The token needs the scope repo, and the account the right "
                   "to write to the repository." % ((" (it says: %s)" % said) if said else ""))
        else:
            why = "GitHub answered with code %s%s." % (code, (": " + said) if said else "")
        return {"ok": False, "summary": "Not merged: " + why}

    # ---- word of new work on GitHub ----------------------------------------
    #
    # A branch that waits on GitHub is marked "new" on the page when someone else has put it there
    # or changed it, has opened its pull request, or has changed what that asks, since the person
    # last looked at it on this Mac.  What was looked at is noted in one small file among the panel's
    # own notes.  Work of the person's own, and a state this Mac already holds, is never news.

    def _seen_paths(self):
        """Where the note of what was seen lies: in the project's folder .lake when Git leaves that
        alone (it holds what Lean builds), otherwise among the temporary files of this Mac.  The
        place to write to comes first."""
        temp = os.path.join(tempfile.gettempdir(), "lean-panel-seen-%s.json" % hashlib.sha1(self.root.encode("utf-8")).hexdigest()[:12])
        if os.path.isdir(os.path.join(self.root, ".lake")):
            r = self.git.git("check-ignore", "-q", "--", ".lake/panel-seen.json", background=True)
            if r["code"] == 0:
                return [os.path.join(self.root, ".lake", "panel-seen.json"), temp]
        return [temp]

    def _seen_load(self):
        if self._seen is self._UNREAD:
            self._seen = None
            for path in self._seen_paths():
                try:
                    with open(path, "r", encoding="utf-8") as f:
                        data = json.load(f)
                    if isinstance(data, dict) and isinstance(data.get("branches"), dict):
                        self._seen = {str(k): v for k, v in data["branches"].items() if isinstance(v, dict)}
                        break
                except (OSError, ValueError):
                    pass
        return self._seen

    def _seen_store(self, branches):
        self._seen = branches
        path = self._seen_paths()[0]
        try:
            tmp = "%s.writing-%d" % (path, os.getpid())
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"format": 1, "branches": branches}, f, ensure_ascii=False)
            os.replace(tmp, path)
        except OSError:
            pass                                    # the marks then last as long as the panel runs

    def mark_seen(self, name):
        """The person has looked at this branch as it now stands."""
        with self._seen_lock:
            seen, now = self._seen_load(), self._seen_now.get(name)
            if seen is not None and now is not None and seen.get(name) != now:
                seen[name] = dict(now)
                self._seen_store(seen)
        return {"ok": True}

    def _arrivals(self, waiting, prs, local_sha, unseen):
        """Which of the branches that wait hold something the person has not looked at on this Mac:
        {name: "branch" (it is new there), "changes" (it has moved on), "pull" (its pull request was
        opened) or "asked" (what that asks has changed)}."""
        me = (self.git.identity().get("name") or "").strip()
        by_head = {p.get("head"): p for p in prs or []}
        with self._seen_lock:
            seen = self._seen_load()
            cur = {}
            for w in waiting:
                old = (seen or {}).get(w["name"]) or {}
                if unseen:
                    # The pull requests could not be read: as they were when last seen ("?": never seen).
                    cur[w["name"]] = {"sha": w["sha"], "pr": old.get("pr", "?"), "asked": old.get("asked")}
                else:
                    p = by_head.get(w["name"])
                    cur[w["name"]] = {"sha": w["sha"], "pr": p.get("number") if p else None,
                                      "asked": (p.get("asked") or None) if p else None}
            self._seen_now = cur
            if seen is None:
                # The first time on this Mac: what waits now is not news.  ("Now": once Git has asked
                # GitHub what is there, which it does as the panel starts.)
                if self.git.last_fetch.get("time") is None and time.time() - self.started < 30:
                    return {}
                self._seen_store({k: dict(v) for k, v in cur.items()})
                return {}
            new, changed = {}, False
            for w in waiting:
                name = w["name"]
                c, s = cur[name], seen.get(name)
                mine = bool(me) and w.get("author") == me
                have = local_sha.get(name) == c["sha"]
                has_pr = c["pr"] not in (None, "?")
                what = None
                if s is None:
                    what = None if (mine or have) else "branch"
                elif s.get("sha") != c["sha"]:
                    what = None if (mine or have) else "changes"
                elif s.get("pr") == "?":
                    what = None                     # whether it had a pull request was not known then: no news now
                elif has_pr and c["pr"] != s.get("pr"):
                    what = None if mine else "pull"
                elif has_pr and c["asked"] != (s.get("asked") or None):
                    what = None if mine else "asked"
                if what:
                    new[name] = what
                elif s != c:
                    seen[name], changed = dict(c), True
            if len(seen) > 300:                     # (never in practice) forget branches that no longer wait
                for name in [n for n in seen if n not in cur]:
                    del seen[name]
                changed = True
            if changed:
                self._seen_store(seen)
            return new

    # ---- Mathlib's compiled files ----------------------------------------

    MATHLIB_FREE_GB = 9        # what the files need on the disk, with a margin

    def start_mathlib(self):
        """Fetch Mathlib's compiled files (lake exe cache get).  This can take many minutes, so it
        runs beside the page's requests; the page follows it through the state."""
        info = self.project_info()
        if not info["mathlib"]:
            return {"ok": False, "summary": "This project does not use Mathlib, so there is nothing to fetch."}
        if info["mathlib_built"]:
            return {"ok": True, "summary": "Mathlib's compiled files are already on this Mac."}
        try:
            free = shutil.disk_usage(self.root).free / 1e9
        except OSError:
            free = None
        if free is not None and free < self.MATHLIB_FREE_GB:
            return {"ok": False, "summary": "Not started: Mathlib's compiled files take about 8 GB, and the panel wants "
                                            "%d GB free before it begins. This disk has %.1f GB free."
                                            % (self.MATHLIB_FREE_GB, free)}
        if not self.action_lock.acquire(False):
            return {"ok": False, "busy": True,
                    "summary": "Still working on \"%s\". Wait for it to finish." % ((self.busy or {}).get("label") or "another action")}
        self.busy = {"label": "Fetch Mathlib", "since": time.time()}
        self.fetch_state.update(running=True, phase="Starting …", percent=None, since=time.time())
        threading.Thread(target=self._mathlib_thread, daemon=True).start()
        return {"ok": True, "started": True,
                "summary": "Fetching Mathlib's compiled files. The yellow band shows how far it is."}

    def _mathlib_thread(self):
        rec, t0 = [], time.time()
        try:
            res = self.fetch_mathlib(rec)
        except Exception as e:
            self.errors.append(traceback.format_exc())
            res = {"ok": False, "summary": "The panel itself failed while fetching Mathlib (%s: %s).%s"
                   % (type(e).__name__, e, ASK_CLAUDE.replace(" Nothing has been changed.", ""))}
        try:
            self._files_cache = (0, None)
            entry = self.activity.add("Fetch Mathlib", res.get("ok"), res.get("summary", ""), rec)
            # The page learns of the end and of its outcome in one piece.
            self.fetch_state.update(running=False, phase="", percent=None,
                                    result={"ok": bool(res.get("ok")), "summary": redact(res.get("summary", "")),
                                            "time": time.time(), "seconds": round(time.time() - t0), "entry": entry["id"]})
        finally:
            self.fetch_state["running"] = False
            self.busy = None
            self.action_lock.release()

    def fetch_mathlib(self, rec):
        t0 = time.time()
        env = child_env()
        # 1. Can the files' server be reached at all?  Asked first because the fetch itself tells
        #    a refusal badly: it tries each of some nine thousand files several times, which can
        #    take very long behind a firewall that lets the attempts hang.
        self.fetch_state.update(phase="Asking whether Mathlib's server answers …")
        probe = run(["curl", "-sS", "-m", "20", "-o", os.devnull, "-I", MATHLIB_SERVER], self.root, env=env, timeout=30)
        rec.append(probe)
        if probe["code"] != 0:
            why = (probe["err"].strip().splitlines() or ["no answer"])[-1]
            return {"ok": False, "summary":
                    "Not started: the program curl did not reach Mathlib's server, cache.mathlib.org (%s). "
                    "If a firewall runs on this Mac, allow curl to reach cache.mathlib.org, then press "
                    "Fetch Mathlib again." % why}
        # 2. While Lean starts it may be copying the packages' source from GitHub.  Let that finish,
        #    then stop Lean: it must not look at Mathlib's folder while the folder is being filled.
        while self.lean.state == "starting" and time.time() - t0 < 1800 and not self.stopping.is_set():
            self.fetch_state.update(phase="Waiting for Lean to finish starting …")
            time.sleep(0.3)
        if self.stopping.is_set():
            return {"ok": False, "summary": "Not started: the panel is stopping."}
        self.lean.stop()
        had = self._mathlib_files()            # some of it is here already: an earlier fetch was cut short
        self.fetch_state.update(phase="Going on with the earlier fetch …" if had else "Starting …")
        marker = self._mathlib_marker()
        try:
            os.makedirs(os.path.dirname(marker), exist_ok=True)
            with open(marker, "w", encoding="utf-8") as f:
                f.write("The Lean panel began to fetch Mathlib's compiled files at %s.\n"
                        "This note is removed when the fetch has finished.\n" % time.strftime("%Y-%m-%d %H:%M:%S"))
        except OSError:
            pass

        def unmark():
            try:
                os.remove(marker)
            except OSError:
                pass

        # 3. The fetch.
        t1 = time.time()
        r = {"argv": ["lake", "exe", "cache", "get"], "shown": "lake exe cache get",
             "code": None, "out": "", "err": "", "timed_out": False}
        try:
            p = subprocess.Popen(r["argv"], cwd=self.root, env=env, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                 start_new_session=(os.name == "posix"))
        except OSError as e:
            unmark()
            return {"ok": False, "summary": "Lean's program lake could not be started: %s" % e}
        self.fetch_proc = p
        killer = threading.Timer(3 * 3600, kill_group, [p])
        killer.daemon = True
        killer.start()

        def watch():
            # The fetch program holds back some of its lines until it ends (it does so whenever it
            # does not write to a terminal).  When the files were downloaded on an earlier day it
            # then says nothing for a minute.  That unpacking has begun shows on the disk.
            while p.poll() is None:
                if self.fetch_state["phase"] in ("Starting …", "Preparing …") and self._mathlib_files():
                    self.fetch_state.update(phase="Unpacking the files …", percent=None)
                time.sleep(1.0)

        if not had:
            threading.Thread(target=watch, daemon=True).start()
        lines, buf = [], b""
        try:
            while True:
                chunk = p.stdout.read1(4096)
                if not chunk:
                    break
                buf += chunk
                parts = re.split(b"[\r\n]", buf)       # progress lines end in a carriage return
                buf = parts.pop()
                for raw in parts:
                    line = raw.decode("utf-8", "replace").strip()
                    if not line:
                        continue
                    # of a run of progress lines, keep the last one only
                    if lines and line.startswith("Downloaded:") and lines[-1].startswith("Downloaded:"):
                        lines[-1] = line
                    else:
                        lines.append(line)
                    ph = mathlib_phase(line)
                    if ph:
                        self.fetch_state.update(phase=ph[0], percent=ph[1])
        finally:
            p.wait()
            killer.cancel()
            p.stdout.close()
            self.fetch_proc = None
        if buf.strip():
            lines.append(buf.decode("utf-8", "replace").strip())
        out = "\n".join(lines)
        r["code"], r["out"], r["seconds"] = p.returncode, out, round(time.time() - t1, 1)
        rec.append(r)

        # 4. What came of it.  The command's exit code alone does not tell: files the server
        #    lacks are only warned about.
        have = self._mathlib_files()
        m = re.search(r"Warning: (\d+) file\(s\) were not found in the cache", out)
        missing = int(m.group(1)) if m else 0
        m = re.search(r"Downloading (\d+) files failed", out) or re.search(r"(\d+) download\(s\) failed", out)
        failed = int(m.group(1)) if m else 0
        if (p.returncode == 0 and not missing and have) or not have:
            unmark()               # complete, or nothing of Mathlib here: no half-filled folder to warn of
        if self.stopping.is_set():
            return {"ok": False, "summary": "The fetch of Mathlib's compiled files was stopped with the panel."}
        if p.returncode == 0 and not missing and have:
            return {"ok": True, "summary": "Mathlib's compiled files are on this Mac now (it took %s). "
                                           "Lean starts again by itself." % span(time.time() - t0)}
        again = " Press Fetch Mathlib again to fetch the rest; what has arrived is kept."
        if "uses a different lean-toolchain" in out:
            return {"ok": False, "summary": "Not fetched: the project's version of Lean (the file lean-toolchain) differs "
                                            "from the one its Mathlib needs, so the compiled files would not fit."
                                            + ASK_CLAUDE.replace(" Nothing has been changed.", "")}
        if failed:
            what = "%d of the files could not be downloaded." % failed if have else \
                "Mathlib's compiled files could not be downloaded (%d attempts failed)." % failed
            hint = (" If a firewall runs on this Mac, allow curl to reach cache.mathlib.org."
                    if re.search(r"failed to connect|couldn.t connect|could not resolve|timed out|curl exit code", out.lower()) else "")
            return {"ok": False, "summary": what + hint + (again if have else " The command's answer is under Show commands.")}
        if missing:
            if have:
                return {"ok": False, "summary": "%d of Mathlib's compiled files did not arrive.%s" % (missing, again)}
            return {"ok": False, "summary":
                    "None of Mathlib's compiled files arrived: the server answers, but it does not hold the %d files "
                    "this project asks for. That happens when the project asks for a state of Mathlib for which no "
                    "compiled files are kept.%s" % (missing, ASK_CLAUDE.replace(" Nothing has been changed.", ""))}
        if p.returncode == 0:
            return {"ok": False, "summary": "The command finished without complaint, but Mathlib's compiled files are "
                                            "not where they belong. The command's answer is under Show commands."
                                            + ASK_CLAUDE.replace(" Nothing has been changed.", "")}
        text, hint = out.lower(), ""
        if re.search(r"could not resolve host|failed to connect|couldn.t connect|connection refused|"
                     r"timed out|unable to access|bad file descriptor", text):
            hint = (" The download did not get through. If a firewall runs on this Mac, allow the programs curl and git "
                    "to reach cache.mathlib.org and github.com, then press Fetch Mathlib again.")
        elif "no space left" in text:
            hint = " The disk is full."
        return {"ok": False, "summary": "Mathlib's compiled files could not be fetched.%s "
                                        "The command's answer is under Show commands." % hint}

    def build(self, rec):
        info = self.project_info()
        if info["mathlib"] and not info["mathlib_built"]:
            return {"ok": False, "summary":
                    "Not started: this project uses Mathlib, and Mathlib's compiled files are not on this Mac yet. "
                    "Building them here would take hours. Press Fetch Mathlib in the yellow band."}
        self.build_state.update(running=True, live="")
        t0 = time.time()
        r = {"argv": ["lake", "build"], "shown": "lake build", "code": None, "out": "", "err": "", "timed_out": False}
        try:
            p = subprocess.Popen(["lake", "build"], cwd=self.root, env=child_env(), stdin=subprocess.DEVNULL,
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        except OSError as e:
            self.build_state.update(running=False)
            return {"ok": False, "summary": "Lean's program lake could not be started: %s" % e}
        self.build_proc = p
        chunks = []
        killer = threading.Timer(3600, p.kill)
        killer.daemon = True
        killer.start()
        try:
            for raw in p.stdout:
                line = raw.decode("utf-8", "replace")
                chunks.append(line)
                self.build_state["live"] = "".join(chunks[-12:])
        finally:
            p.wait()
            killer.cancel()
            p.stdout.close()
            self.build_proc = None
        r["code"], r["out"], r["seconds"] = p.returncode, "".join(chunks), round(time.time() - t0, 1)
        rec.append(r)
        problems = parse_build(r["out"])
        errors = [x for x in problems if x["severity"] == "error"]
        opens = [x for x in problems if x["severity"] == "warning" and re.search(r"declaration uses .?sorry", x["text"])]
        ok = r["code"] == 0
        if ok:
            summary = "The whole project passes Lean's check (%.0f s)." % r["seconds"]
            summary += (" %d result%s still open (proof missing)." % (len(opens), "" if len(opens) == 1 else "s")
                        if opens else " No proof is missing.")
        else:
            summary = "Lean's check of the whole project failed: %d error%s." % (len(errors), "" if len(errors) == 1 else "s") \
                if errors else "Lean's check of the whole project failed. See the command's answer."
        self.build_state.update(running=False, time=time.time(), ok=ok, summary=summary,
                                problems=problems[:200], live="")
        return {"ok": ok, "summary": summary}

    # ---- state for the page ---------------------------------------------

    def state(self, file_path=None):
        # The time is taken before anything is read, so that the page can tell which of two
        # descriptions is the older one even when their answers arrive out of order.
        now = time.time()
        # Read once, and in this order: the fetch may end while this description is put together,
        # and the page must not be told half of the old state and half of the new one.
        busy = self.busy
        fetch = dict(self.fetch_state)
        st = self.git.status()
        info = self.project_info(fetching=fetch["running"])
        g = {"ok": st["ok"], "branch": st["branch"], "oid": st.get("oid"), "default": st.get("default"), "on_default": st.get("on_default"),
             "upstream": st["upstream"], "ahead": st["ahead"], "behind": st["behind"], "files": st["files"],
             "situation": st["situation"], "last_fetch": self.git.last_fetch, "identity": self.git.identity()}
        remote_sha = None
        if st["ok"]:
            b = self.git.branches()
            shas = b.pop("remote_sha")
            local_shas = b.pop("local_sha")
            remote_sha = shas.get(st["branch"]) or ""
            g["branches"] = b
            # The work that waits on GitHub changes only when a branch there does.
            sig = (st.get("default"), tuple(sorted(shas.items())))
            if sig != self._waiting[0]:
                self._waiting = (sig, self.git.waiting(st.get("default") or "main"))
            g["waiting"] = self._waiting[1]
            g["default_ahead"] = self.git.default_ahead(st)
            g["on_github"] = bool(st["branch"]) and st["branch"] in g["branches"]["remote"]
            g["incoming"] = self.git.commits("HEAD.." + st["upstream"]) if st["upstream"] and st["behind"] and not st["gone"] else []
            if st["upstream"] and st["ahead"] and not st["gone"]:
                g["unsent"] = self.git.commits(st["upstream"] + "..HEAD")
            elif st["branch"] and not g["on_github"] and not st["on_default"]:
                g["unsent"] = self.git.commits("origin/%s..HEAD" % st.get("default"))
            else:
                g["unsent"] = []
            g["recent"] = self.git.commits("HEAD", n=8)
            g["suggest_branch"] = self.git.suggest_branch(b)
        nxt = None
        if st["ok"] and st["situation"]["code"] == "diverged":
            nxt = "get"
        if st["ok"] and st["situation"]["code"] == "ok":
            if st["behind"] > 0:
                nxt = "get"
            elif st["files"]:
                nxt = "record"
            elif g.get("unsent") and not st.get("on_default"):
                nxt = "send"
        gh = self.github.view(st, remote_sha) if st["ok"] else None
        if gh:
            try:
                self._follow_if_running(gh, st["branch"], remote_sha, now)
            except Exception:
                self.errors.append(traceback.format_exc())
            # Which of the work that waits is news to the person on this Mac.
            try:
                news = self._arrivals(g["waiting"], gh.get("prs"), local_shas, gh.get("unseen"))
            except Exception:
                self.errors.append(traceback.format_exc())
                news = {}
            g["waiting"] = [dict(w, new=news.get(w["name"])) for w in g["waiting"]]
        out = {"panel": {"version": VERSION, "newer": newer_version(), "python": platform.python_version(), "system": platform.platform()},
               "project": info, "git": g, "github": gh,
               "lean": self.lean.status(), "build": {k: v for k, v in self.build_state.items()},
               "mathlib": fetch,
               "busy": busy, "activity": self.activity.recent(12), "next": nxt, "now": now}
        if file_path:
            try:
                full = self._resolve(file_path)
                with open(full, "rb") as f:
                    out["file"] = {"path": file_path, "exists": True, "sha": sha1_text(f.read())}
            except (OSError, PermissionError):
                out["file"] = {"path": file_path, "exists": False, "sha": None}
        return out

    def report(self):
        st = self.git.status()
        info = self.project_info()
        lines = ["Lean panel report, " + time.strftime("%Y-%m-%d %H:%M:%S %Z"),
                 "Panel %s%s; Python %s; %s" % (VERSION, " (a newer one, %s, is on the disk and not running)" % newer_version() if newer_version() else "",
                                                platform.python_version(), platform.platform()),
                 "Project %s at %s; toolchain %s; Mathlib %s" % (info["name"], info["root"], info["toolchain"] or "?",
                                                                 "yes" if info["mathlib"] else "no")]
        for argv in (["git", "--version"], ["lake", "--version"]):
            r = run(argv, self.root, env=child_env(), timeout=20)
            lines.append("%s -> %s" % (" ".join(argv), (r["out"].strip() or r["err"].strip() or "no answer").splitlines()[0]))
        lines += ["", "Branch %s; follows %s; ahead %s, behind %s; situation: %s %s"
                  % (st["branch"], st["upstream"], st["ahead"], st["behind"], st["situation"]["code"], st["situation"]["text"])]
        lines.append("Changed files: " + (", ".join("%s (%s)" % (f["path"], f["kind"]) for f in st["files"]) or "none"))
        if st["ok"]:
            da = self.git.default_ahead(st)
            if da:
                lines.append("Compared with %s on GitHub: %s has %d change(s) that this branch lacks; this branch has %d that %s lacks"
                             % (da["name"], da["name"], da["count"], da["own"], da["name"]))
            wt = self.git.waiting(st.get("default") or "main")
            # (which of them the page marks "new", as of its last question: see _arrivals)
            seen, cur = self._seen, self._seen_now
            fresh = lambda w: isinstance(seen, dict) and w["name"] in cur and seen.get(w["name"]) != cur[w["name"]]
            lines.append("Branches on GitHub not yet in %s: %s" % (st.get("default"), ", ".join(
                "%s (%d change(s), last by %s%s)" % (w["name"], w["ahead"], w["author"], "; marked new" if fresh(w) else "") for w in wt) or "none"))
        r = self.git.git("status", "--short", "--branch", background=True)
        lines += ["git status --short --branch:", r["out"].rstrip() or r["err"].rstrip()]
        lf = self.git.last_fetch
        lines += ["", "Last look at GitHub: %s %s" % ("never" if not lf["time"] else time.strftime("%H:%M:%S", time.localtime(lf["time"])),
                                                      "ok" if lf["ok"] else lf["text"])]
        gh = self.github.view(st) if st["ok"] else {}
        lines.append("GitHub: repo %s; pull request for this branch: %s; rebuild: %s; note: %s"
                     % (gh.get("repo"), (gh.get("pr") or {}).get("number") or gh.get("unseen"),
                        (gh.get("rebuild") or {}).get("text"), gh.get("error")))
        hub, t_, followed = self.github, time.time(), self._gh_watch
        clock_ = lambda t: time.strftime("%H:%M:%S", time.localtime(t))
        c = hub.left(t_)
        lines.append("GitHub's public information: this panel asked %d time(s) in the last hour, %d since it started; "
                     "GitHub's count for %s: %s; pull requests and rebuilds last read: %s%s%s"
                     % (sum(1 for a in list(hub.asked) if a > t_ - 3600), hub.asks,
                        "the signed-in person" if hub.signed else "this internet address",
                        "%d of %s left until %s" % (c[0], c[1], clock_(c[2])) if c else "not known",
                        clock_(gh["seen"]) if gh.get("seen") else "never",
                        "; GitHub answers again at %s" % clock_(hub.wait_until) if t_ < hub.wait_until else "",
                        "; following the rebuild of %s" % followed["sha"][:7] if followed else ""))
        lines.append("Signed with the token that Git keeps: %s" % ("yes" if hub.signed else "no. %s" % (hub.unsigned_why or "Not read yet.")))
        if self._looks:
            lines.append("Looks at GitHub's pull requests and rebuilds (oldest first):")
            lines.extend("- %s  %s  (%s)  %s" % (clock_(at), what, why, result) for at, what, why, result in list(self._looks))
            lines.append("Readings, as GitHub answered them: " + "; ".join(
                "%s %s %s%s" % (clock_(at), what, code, " signed" if signed else "") for at, what, code, signed in list(hub.readings)[-30:]))
        ls = self.lean.status()
        lines += ["", "Lean: %s %s" % (ls["status"], ls["detail"])]
        if ls["stderr"]:
            lines += ["Lean's own notes:", ls["stderr"]]
        b = self.build_state
        lines.append("Whole-project check: %s" % b["summary"])
        if info["mathlib"]:
            fs = self.fetch_state
            lines.append("Mathlib's compiled files: %s%s" % (
                "being fetched (%s)" % fs["phase"] if fs["running"] else "present" if info["mathlib_built"]
                else "a fetch was cut short" if info["mathlib_partial"] else "not present",
                "; last fetch by the panel: %s" % fs["result"]["summary"] if fs["result"] else ""))
        lines += ["", "Recent actions (oldest first):"]
        for e in self.activity.recent(8, include_quiet=True):
            lines.append("- %s  %s  [%s]  %s" % (time.strftime("%H:%M:%S", time.localtime(e["time"])), e["label"],
                                                  "ok" if e["ok"] else "NOT ok", e["summary"]))
            for c in e["commands"]:
                lines.append("    $ %s   (exit %s, %s s)" % (c["cmd"], c["code"], c["seconds"]))
                for ol in tail(c["output"], lines=25, chars=2500).splitlines():
                    lines.append("      " + ol)
        if self.errors:
            lines += ["", "Errors inside the panel:"] + [tail(x, lines=12) for x in list(self.errors)[-3:]]
        return redact("\n".join(lines)) + "\n"

    # ---- background work -------------------------------------------------

    def _auto_fetch(self):
        """Every five minutes Git asks GitHub what is new.  That goes through Git's own sign-in and
        does not count against the readings of GitHub's public information."""
        if not self.action_lock.acquire(False):
            return None
        try:
            rec = []
            f = self.git.fetch(rec, background=True)
            self.activity.add("Look at GitHub (automatic)", f["ok"], f["text"] or "Looked at GitHub.", rec, quiet=True)
            # Git has shown that something changed on GitHub since its pull requests and rebuilds
            # were read: they may have changed too.
            if f["ok"] and self._gh_sig is not None and not self._gh_ask and self._remote_sig() != self._gh_sig:
                self._gh_ask = "changed"
            return f
        finally:
            self.action_lock.release()

    def _background(self):
        next_fetch = time.time() + 1.5
        first_look = time.time() + 1.5
        while not self.stopping.is_set():
            now = time.time()
            try:
                if now >= next_fetch or self._fetch_soon:
                    soon, self._fetch_soon = self._fetch_soon, False
                    if self._auto_fetch() is None and soon:
                        self._fetch_soon = True         # an action was running: once it has ended
                    else:
                        next_fetch = now + 300
                if now >= first_look:
                    why = self._gh_due(time.time())
                    if why:
                        self._gh_look(why, time.time())
            except Exception:
                self.errors.append(traceback.format_exc())
            self._gh_wanted.wait(1.0 if self._gh_watch else 2.0)
            self._gh_wanted.clear()

    # ---- running ---------------------------------------------------------

    def serve(self, port=None, host="127.0.0.1"):
        Handler.app = self
        last = None
        for cand in ([port] if port is not None else list(range(8765, 8786)) + [0]):
            try:
                self.httpd = ThreadingHTTPServer((host, cand), Handler)
                break
            except OSError as e:
                last = e
        if self.httpd is None:
            raise last
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self._background, daemon=True).start()
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        return self.url()

    def url(self):
        return "http://127.0.0.1:%d/?k=%s" % (self.port, self.key)

    def shutdown(self):
        if self.stopping.is_set():
            return
        self.stopping.set()
        self._gh_wanted.set()
        try:
            self.lean.stop()
        except Exception:
            pass
        bp = self.build_proc
        if bp is not None and bp.poll() is None:
            try:
                bp.kill()
            except OSError:
                pass
        fp = self.fetch_proc
        if fp is not None and fp.poll() is None:
            kill_group(fp)
        if self.httpd is not None:
            try:
                self.httpd.shutdown()
                self.httpd.server_close()
            except Exception:
                pass


def parse_build(text):
    """Pick the located messages out of `lake build` output."""
    out, cur = [], None
    for line in text.splitlines():
        m = re.match(r"^(error|warning|info): (?:\./)*(.+?\.lean):(\d+):(\d+): ?(.*)$", line)
        if m:
            cur = {"severity": m.group(1), "path": m.group(2), "line": int(m.group(3)), "col": int(m.group(4)),
                   "text": m.group(5)}
            out.append(cur)
        elif cur is not None and line and not re.match(r"^(✔|✖|⚠|ℹ|error:|warning:|info:|trace:|Build |Some required|- )", line):
            if len(cur["text"]) < 1500:
                cur["text"] += "\n" + line
        else:
            cur = None
    return out


# --------------------------------------------------------------------------
# The web side
# --------------------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    app = None
    server_version = "LeanPanel"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    # ---- plumbing --------------------------------------------------------

    def _send(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                         "frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _answer_error(self, code, text):
        try:
            self._json(code, {"error": text})
        except ConnectionError:
            pass

    def _json(self, code, obj):
        self._send(code, json.dumps(obj).encode("utf-8"), "application/json; charset=utf-8")

    def _host_ok(self):
        host = (self.headers.get("Host") or "").strip().lower()
        return host in ("127.0.0.1:%d" % self.app.port, "localhost:%d" % self.app.port)

    def _key_ok(self):
        given = self.headers.get("X-Panel-Key") or ""
        return hmac.compare_digest(given.encode("utf-8"), self.app.key.encode("utf-8"))

    def _origin_ok(self):
        origin = self.headers.get("Origin")
        if origin is None:
            return True
        return origin.lower() in ("http://127.0.0.1:%d" % self.app.port, "http://localhost:%d" % self.app.port)

    def _guard(self):
        if not self._host_ok():
            self._json(403, {"error": "This address is not the panel's own."})
            return False
        if not self._origin_ok() or not self._key_ok():
            self._json(403, {"error": "The page's key is missing or wrong. Start the panel again from its launcher."})
            return False
        return True

    # ---- GET -------------------------------------------------------------

    def do_GET(self):
        try:
            u = urlparse(self.path)
            if u.path in STATIC:
                if not self._host_ok():
                    return self._json(403, {"error": "This address is not the panel's own."})
                name, ctype = STATIC[u.path]
                try:
                    with open(os.path.join(PAGE_DIR, name), "rb") as f:
                        return self._send(200, f.read(), ctype)
                except OSError:
                    return self._send(404, b"missing", "text/plain; charset=utf-8")
            if not u.path.startswith("/api/"):
                return self._send(404, b"not found", "text/plain; charset=utf-8")
            if not self._guard():
                return
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            app = self.app
            if u.path == "/api/ping":
                return self._json(200, {"ok": True, "project": app.root, "version": VERSION})
            if u.path == "/api/state":
                app.page_seen(q.get("shown") == "1", {"1": 1, "2": 2}.get(q.get("back"), 0))
                return self._json(200, app.state(q.get("file")))
            if u.path == "/api/files":
                return self._json(200, {"files": app.files(fresh=True)})
            if u.path == "/api/file":
                return self._json(200, app.read_file(q.get("path", "")))
            if u.path == "/api/diff":
                return self._json(200, {"diff": redact(app.git.diff(q.get("path") or None))})
            if u.path == "/api/report":
                return self._json(200, {"report": app.report()})
            if u.path == "/api/pull":
                return self._json(200, app.pull_page(q.get("number"), comments=q.get("comments") != "0", fresh=q.get("fresh") == "1"))
            if u.path == "/api/newfile/plan":
                return self._json(200, app.new_file_plan(q.get("path", "")))
            if u.path == "/api/log/today":
                return self._json(200, app.log_today_plan())
            return self._json(404, {"error": "Unknown address."})
        except ConnectionError:
            pass                       # the browser closed the connection; nothing to answer
        except (PermissionError, ValueError, OSError) as e:
            self._answer_error(400, str(e))
        except Exception as e:
            self.app.errors.append(traceback.format_exc())
            self._answer_error(500, "The panel failed: %s: %s" % (type(e).__name__, e))

    # ---- POST ------------------------------------------------------------

    def do_POST(self):
        try:
            u = urlparse(self.path)
            if not u.path.startswith("/api/"):
                return self._send(404, b"not found", "text/plain; charset=utf-8")
            if not self._guard():
                return
            n = int(self.headers.get("Content-Length") or 0)
            if n > 6 * 1024 * 1024:
                return self._json(413, {"error": "Too large."})
            body = json.loads(self.rfile.read(n).decode("utf-8") or "{}") if n else {}
            if not isinstance(body, dict):
                return self._json(400, {"error": "Bad request."})
            app = self.app
            if u.path == "/api/lean":
                path = body.get("path", "")
                app._resolve(path)
                if not path.lower().endswith(".lean"):
                    return self._json(400, {"error": "Not a Lean file."})
                text = body.get("text")
                line = body.get("line")
                return self._json(200, app.lean.check(path, text if isinstance(text, str) else None,
                                                      int(body.get("version") or 0),
                                                      int(line) if isinstance(line, int) else None,
                                                      float(body.get("wait") or 8)))
            if u.path == "/api/lean/about":
                line, col = body.get("line"), body.get("col")
                if isinstance(line, bool) or isinstance(col, bool) or not isinstance(line, int) or not isinstance(col, int):
                    return self._json(400, {"error": "Bad request."})
                return self._json(200, app.lean.about(body.get("path", ""), int(body.get("version") or 0), line, col))
            if u.path == "/api/lean/close":
                app.lean.close_doc()
                return self._json(200, {"ok": True})
            if u.path == "/api/lean/restart":
                app.lean.stop()
                app.lean.ensure()
                return self._json(200, {"ok": True, "lean": app.lean.status()})
            if u.path == "/api/save":
                res = app.save_file(body.get("path", ""), body.get("text") if isinstance(body.get("text"), str) else "",
                                    body.get("sha"), body.get("eol") or "lf", bool(body.get("force")))
                return self._json(200, res)
            if u.path == "/api/action":
                return self._json(200, app.do_action(body))
            if u.path == "/api/seen":
                return self._json(200, app.mark_seen(str(body.get("branch") or "")))
            if u.path == "/api/quit":
                self._json(200, {"ok": True})
                threading.Thread(target=_quit_soon, args=(app,), daemon=True).start()
                return
            return self._json(404, {"error": "Unknown address."})
        except ConnectionError:
            pass                       # the browser closed the connection; nothing to answer
        except (PermissionError, ValueError, OSError) as e:
            self._answer_error(400, str(e))
        except Exception as e:
            self.app.errors.append(traceback.format_exc())
            self._answer_error(500, "The panel failed: %s: %s" % (type(e).__name__, e))


def _quit_soon(app):
    time.sleep(0.3)
    app.shutdown()          # main() notices this, tidies up and ends the program


# --------------------------------------------------------------------------
# Starting from the command line
# --------------------------------------------------------------------------

def _instance_path(root):
    return os.path.join(tempfile.gettempdir(), "lean-panel-%s.json" % hashlib.sha1(root.encode("utf-8")).hexdigest()[:12])


def _remove_instance_file(app):
    try:
        os.unlink(_instance_path(app.root))
    except OSError:
        pass


def _running_instance(root):
    """If a panel for this project is already running, return its address."""
    try:
        with open(_instance_path(root), "r", encoding="utf-8") as f:
            inst = json.load(f)
        import urllib.request
        req = urllib.request.Request("http://127.0.0.1:%d/api/ping" % inst["port"], headers={"X-Panel-Key": inst["key"]})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(req, timeout=2) as resp:
            ans = json.loads(resp.read().decode("utf-8"))
        if ans.get("ok") and ans.get("project") == root:
            return "http://127.0.0.1:%d/?k=%s" % (inst["port"], inst["key"])
    except Exception:
        pass
    return None


def find_project(start):
    d = os.path.realpath(start)
    while True:
        if os.path.exists(os.path.join(d, "lean-toolchain")) or os.path.exists(os.path.join(d, ".git")):
            return d
        parent = os.path.dirname(d)
        if parent == d:
            return None
        d = parent


def is_lean_project(d):
    return any(os.path.exists(os.path.join(d, n)) for n in ("lean-toolchain", "lakefile.toml", "lakefile.lean"))


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="Lean project panel")
    ap.add_argument("project", nargs="?", help="the project folder (default: the folder you are in, "
                                               "or the project that holds this panel)")
    ap.add_argument("--port", type=int, default=None)
    ap.add_argument("--no-browser", action="store_true", help="do not open the page in a browser")
    args = ap.parse_args(argv)
    # Which project?  The one named on the command line; else the Lean project this panel lies
    # in (its folder `panel`); else the one the terminal is in, for the panel may be kept
    # elsewhere, for example in Dropbox.  A folder above the panel that merely happens to be
    # under Git (a home folder, say) does not outrank the terminal's project.
    if args.project:
        root = find_project(args.project)
    else:
        own = find_project(os.path.dirname(HERE))
        here = find_project(os.getcwd())
        root = own if own and is_lean_project(own) else (here or own)
    if root is None:
        print("The panel does not know which project to show.")
        print("")
        print("Start it from inside the project folder. In VS Code: open the project, then in the")
        print("menu bar click Terminal, then New Terminal. Type  python3  and a space, drag the file")
        print("panel.py from the Finder into the terminal, and press Return.")
        return 2
    root = os.path.realpath(root)
    existing = _running_instance(root)
    if existing:
        print("The panel for this project is already running. Opening its page again:\n  " + existing)
        if not args.no_browser:
            import webbrowser
            webbrowser.open(existing)
        return 0
    app = App(root)
    url = app.serve(port=args.port)
    try:
        fd = os.open(_instance_path(root), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"pid": os.getpid(), "port": app.port, "key": app.key}, f)
    except OSError:
        pass

    def stop(*_):
        app.shutdown()

    for sig in ("SIGINT", "SIGTERM", "SIGHUP"):
        if hasattr(signal, sig):
            signal.signal(getattr(signal, sig), stop)
    print("Lean panel %s for the project %s" % (VERSION, app.name))
    print("")
    print("The page should open in your browser by itself. Its address is:")
    print("  " + url)
    print("")
    print("Leave this window open while you use the panel.")
    print("To stop the panel: press Quit on the page, or close this window.")
    sys.stdout.flush()
    if not args.no_browser:
        import webbrowser
        webbrowser.open(url)
    while not app.stopping.is_set():
        time.sleep(0.3)
    _remove_instance_file(app)
    print("")
    print("The panel has stopped. You can close this window.")
    return 0


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    _code = main()
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(_code)
