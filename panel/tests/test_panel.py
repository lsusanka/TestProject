#!/usr/bin/env python3
"""Tests for the panel's program.  Standard library only.

Run from the project folder:   python3 panel/tests/test_panel.py
The Lean tests are skipped when the program `lake` is not on the PATH.
A local folder stands in for GitHub, so nothing here touches the network.
"""
import http.server
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
PANEL_DIR = os.path.dirname(HERE)
PROJECT = os.path.dirname(PANEL_DIR)
sys.dont_write_bytecode = True
sys.path.insert(0, PANEL_DIR)
import panel  # noqa: E402

HAVE_LAKE = shutil.which("lake", path=panel.child_env()["PATH"]) is not None
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def sh(args, cwd, check=True, env=None):
    e = dict(os.environ)
    e.update({"GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_NOSYSTEM": "1"})
    e.update(env or {})
    r = subprocess.run(args, cwd=cwd, env=e, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if check and r.returncode != 0:
        raise AssertionError("%s failed: %s" % (args, r.stderr.decode()))
    return r.stdout.decode()


class Sandbox:
    """A stand-in for GitHub (a bare repository) and two computers that share it."""

    def __init__(self, with_project=True):
        self.tmp = tempfile.mkdtemp(prefix="panel-test-")
        self.home = os.path.join(self.tmp, "home")
        os.mkdir(self.home)
        self.origin = os.path.join(self.tmp, "origin.git")
        self.work = os.path.join(self.tmp, "TestProject")
        self.other = os.path.join(self.tmp, "other")
        seed = os.path.join(self.tmp, "seed")
        os.mkdir(seed)
        if with_project:
            for name in ("Preview.lean", "lakefile.toml", "lake-manifest.json", "lean-toolchain", ".gitignore"):
                shutil.copy(os.path.join(PROJECT, name), os.path.join(seed, name))
            shutil.copytree(os.path.join(PROJECT, "Preview"), os.path.join(seed, "Preview"))
            shutil.copytree(os.path.join(PROJECT, "log"), os.path.join(seed, "log"))
        else:
            with open(os.path.join(seed, "notes.md"), "w") as f:
                f.write("first line\n")
        sh(["git", "init", "-q", "-b", "main"], seed)
        self.ident(seed, "Seed Person")
        sh(["git", "add", "-A"], seed)
        sh(["git", "commit", "-q", "-m", "Start"], seed)
        sh(["git", "clone", "-q", "--bare", seed, self.origin], self.tmp)
        sh(["git", "clone", "-q", self.origin, self.work], self.tmp)
        sh(["git", "clone", "-q", self.origin, self.other], self.tmp)
        self.ident(self.work, "Larry Tester")
        self.ident(self.other, "Other Person")

    @staticmethod
    def ident(repo, name):
        sh(["git", "config", "user.name", name], repo)
        sh(["git", "config", "user.email", name.split()[0].lower() + "@example.org"], repo)

    def other_commit(self, path, text, message, branch=None, new_branch=False):
        if branch:
            sh(["git", "fetch", "-q", "origin"], self.other)
            if new_branch:
                sh(["git", "checkout", "-q", "-b", branch], self.other)
            else:
                sh(["git", "checkout", "-q", branch], self.other)
                sh(["git", "merge", "-q", "--ff-only", "origin/" + branch], self.other, check=False)
        full = os.path.join(self.other, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as f:
            f.write(text)
        sh(["git", "add", "-A"], self.other)
        sh(["git", "commit", "-q", "-m", message], self.other)
        sh(["git", "push", "-q", "-u", "origin", "HEAD"], self.other)

    def write(self, path, text):
        with open(os.path.join(self.work, path), "w", encoding="utf-8") as f:
            f.write(text)

    def read(self, path):
        with open(os.path.join(self.work, path), "r", encoding="utf-8") as f:
            return f.read()

    def close(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


class GitTests(unittest.TestCase):
    def setUp(self):
        self.sb = Sandbox(with_project=False)
        self.app = panel.App(self.sb.work)
        self.g = self.app.git

    def tearDown(self):
        self.app.shutdown()
        self.sb.close()

    def act(self, body):
        return self.app.do_action(body)

    def test_clean_state(self):
        st = self.g.status()
        self.assertEqual((st["branch"], st["default"], st["on_default"]), ("main", "main", True))
        self.assertEqual((st["ahead"], st["behind"], st["files"]), (0, 0, []))
        self.assertEqual(st["situation"]["code"], "ok")
        self.assertIsNone(self.app.state()["next"])

    def test_record_needs_a_branch_then_send(self):
        self.sb.write("notes.md", "first line\nmy line\n")
        with open(os.path.join(self.sb.work, ".DS_Store"), "w") as f:
            f.write("x")
        st = self.app.state()
        self.assertEqual(st["git"]["files"], [{"path": "notes.md", "kind": "edited"}])
        self.assertEqual(st["next"], "record")
        r = self.act({"name": "record", "paths": ["notes.md"], "message": "My note"})
        self.assertFalse(r["ok"])
        self.assertIn("pull request", r["summary"])
        r = self.act({"name": "record", "paths": ["notes.md"], "message": "  "})
        self.assertFalse(r["ok"])
        r = self.act({"name": "record", "paths": ["notes.md"], "message": "My note", "new_branch": "bad name"})
        self.assertFalse(r["ok"])
        name = st["git"]["suggest_branch"]
        self.assertTrue(name.startswith("larry-"))
        r = self.act({"name": "record", "paths": ["notes.md"], "message": "My note", "new_branch": name})
        self.assertTrue(r["ok"], r["summary"])
        st = r["state"]
        self.assertEqual(st["git"]["branch"], name)
        self.assertEqual(st["git"]["files"], [])
        self.assertEqual([c["subject"] for c in st["git"]["unsent"]], ["My note"])
        self.assertFalse(st["git"]["on_github"])
        self.assertEqual(st["next"], "send")
        # the commit carries the identity of this computer and only the chosen file
        self.assertEqual(sh(["git", "log", "-1", "--format=%an|%s", name], self.sb.work).strip(), "Larry Tester|My note")
        r = self.act({"name": "send"})
        self.assertTrue(r["ok"], r["summary"])
        self.assertIn("new branch", r["summary"])
        self.assertEqual(sh(["git", "rev-parse", name], self.sb.origin), sh(["git", "rev-parse", name], self.sb.work))
        st = r["state"]
        self.assertTrue(st["git"]["on_github"])
        self.assertEqual((st["git"]["ahead"], st["git"]["unsent"], st["next"]), (0, [], None))
        r = self.act({"name": "send"})
        self.assertTrue(r["ok"])
        self.assertIn("Nothing to send", r["summary"])
        cmds = [c["cmd"] for e in st["activity"] for c in e["commands"]]
        self.assertIn("git push -u origin " + name, cmds)

    def test_send_on_main_is_refused(self):
        r = self.act({"name": "send"})
        self.assertFalse(r["ok"])
        self.assertIn("pull request", r["summary"])

    def test_get_latest_brings_changes(self):
        self.sb.other_commit("notes.md", "first line\nfrom the other side\n", "Other change")
        st = self.app.state()
        self.assertEqual(st["git"]["behind"], 0)       # not looked yet
        r = self.act({"name": "get"})
        self.assertTrue(r["ok"], r["summary"])
        self.assertIn("Brought 1 change", r["summary"])
        self.assertEqual(self.sb.read("notes.md"), "first line\nfrom the other side\n")
        self.assertEqual(r["state"]["git"]["behind"], 0)
        r = self.act({"name": "get"})
        self.assertIn("Nothing new", r["summary"])

    def test_get_latest_refuses_when_my_edit_is_in_the_way(self):
        self.sb.other_commit("notes.md", "first line\nfrom the other side\n", "Other change")
        self.sb.write("notes.md", "first line\nmine, unrecorded\n")
        r = self.act({"name": "get"})
        self.assertFalse(r["ok"])
        self.assertIn("notes.md", r["summary"])
        self.assertIn("Nothing has been changed", r["summary"])
        self.assertEqual(self.sb.read("notes.md"), "first line\nmine, unrecorded\n")
        st = r["state"]
        self.assertEqual((st["git"]["behind"], st["next"]), (1, "get"))
        self.assertEqual([c["subject"] for c in st["git"]["incoming"]], ["Other change"])
        # undo my edit, then it works
        r = self.act({"name": "undo", "paths": ["notes.md"]})
        self.assertTrue(r["ok"], r["summary"])
        self.assertEqual(self.sb.read("notes.md"), "first line\n")
        self.assertTrue(self.act({"name": "get"})["ok"])

    def both_sides(self, their_path, their_text):
        self.assertTrue(self.act({"name": "newbranch", "branch": "work-1"})["ok"])
        self.sb.write("notes.md", "first line\nmine\n")
        self.assertTrue(self.act({"name": "record", "paths": ["notes.md"], "message": "Mine"})["ok"])
        self.assertTrue(self.act({"name": "send"})["ok"])
        self.sb.other_commit(their_path, their_text, "Theirs", branch="work-1")
        self.sb.write("notes.md", "first line\nmine\nmine again\n")
        self.assertTrue(self.act({"name": "record", "paths": ["notes.md"], "message": "Mine again"})["ok"])
        r = self.act({"name": "send"})
        self.assertFalse(r["ok"])
        self.assertIn("Get latest first", r["summary"])
        r = self.act({"name": "get"})
        self.assertFalse(r["ok"])
        self.assertEqual(r.get("offer"), "replay")
        st = r["state"]
        self.assertEqual((st["git"]["situation"]["code"], st["git"]["ahead"], st["git"]["behind"], st["next"]),
                         ("diverged", 1, 1, "get"))
        r = self.act({"name": "send"})
        self.assertFalse(r["ok"])
        self.assertIn("Get latest first", r["summary"])

    def test_both_sides_changed_different_files(self):
        self.both_sides("other.md", "theirs\n")
        # an unrecorded edit is in the way: refused, nothing touched
        self.sb.write("notes.md", "first line\nmine\nmine again\nnot recorded\n")
        head = sh(["git", "rev-parse", "HEAD"], self.sb.work)
        r = self.act({"name": "replay"})
        self.assertFalse(r["ok"])
        self.assertIn("not recorded yet", r["summary"])
        self.assertEqual(sh(["git", "rev-parse", "HEAD"], self.sb.work), head)
        self.assertTrue(self.act({"name": "undo", "paths": ["notes.md"]})["ok"])
        r = self.act({"name": "replay"})
        self.assertTrue(r["ok"], r["summary"])
        st = r["state"]["git"]
        self.assertEqual((st["situation"]["code"], st["ahead"], st["behind"]), ("ok", 1, 0))
        self.assertEqual(self.sb.read("notes.md"), "first line\nmine\nmine again\n")
        self.assertEqual(self.sb.read("other.md"), "theirs\n")
        self.assertEqual([c["subject"] for c in r["state"]["git"]["recent"]][:3], ["Mine again", "Theirs", "Mine"])
        self.assertTrue(self.act({"name": "send"})["ok"])
        self.assertFalse(self.act({"name": "replay"})["ok"])

    def test_both_sides_changed_same_lines(self):
        self.both_sides("notes.md", "first line\ntheirs instead\n")
        head = sh(["git", "rev-parse", "HEAD"], self.sb.work)
        r = self.act({"name": "replay"})
        self.assertFalse(r["ok"])
        self.assertIn("same place in notes.md", r["summary"])
        self.assertIn("as it was before", r["summary"])
        # exactly as before: same commit, same text, no half-finished operation
        self.assertEqual(sh(["git", "rev-parse", "HEAD"], self.sb.work), head)
        self.assertEqual(self.sb.read("notes.md"), "first line\nmine\nmine again\n")
        st = r["state"]["git"]
        self.assertEqual((st["situation"]["code"], st["files"]), ("diverged", []))
        cmds = [c["cmd"] for e in r["state"]["activity"] for c in e["commands"]]
        self.assertIn("git rebase --abort", cmds)

    def test_new_branch_on_github_and_switching(self):
        self.sb.other_commit("extra.md", "x\n", "Extra", branch="claude-work", new_branch=True)
        r = self.act({"name": "get"})
        self.assertTrue(r["ok"])
        self.assertIn("New on GitHub: branch claude-work", r["summary"])
        st = r["state"]
        self.assertEqual([b["name"] for b in st["git"]["branches"]["remote_only"]], ["claude-work"])
        r = self.act({"name": "switch", "branch": "claude-work"})
        self.assertTrue(r["ok"], r["summary"])
        st = r["state"]
        self.assertEqual((st["git"]["branch"], st["git"]["upstream"]), ("claude-work", "origin/claude-work"))
        self.assertTrue(os.path.exists(os.path.join(self.sb.work, "extra.md")))
        r = self.act({"name": "switch", "branch": "main"})
        self.assertTrue(r["ok"])
        self.assertFalse(os.path.exists(os.path.join(self.sb.work, "extra.md")))
        self.assertFalse(self.act({"name": "switch", "branch": "no-such"})["ok"])
        self.assertFalse(self.act({"name": "newbranch", "branch": "main"})["ok"])
        self.assertFalse(self.act({"name": "newbranch", "branch": "-x"})["ok"])

    def test_switch_refused_when_edit_in_the_way(self):
        self.sb.other_commit("notes.md", "changed there\n", "There", branch="side", new_branch=True)
        self.act({"name": "get"})
        self.sb.write("notes.md", "first line\nmine\n")
        r = self.act({"name": "switch", "branch": "side"})
        self.assertFalse(r["ok"])
        self.assertIn("notes.md", r["summary"])
        self.assertEqual(self.g.status()["branch"], "main")

    def test_branch_removed_on_github(self):
        self.assertTrue(self.act({"name": "newbranch", "branch": "gone-soon"})["ok"])
        self.sb.write("notes.md", "first line\nmine\n")
        self.act({"name": "record", "paths": ["notes.md"], "message": "Mine"})
        self.assertTrue(self.act({"name": "send"})["ok"])
        sh(["git", "branch", "-D", "gone-soon"], self.sb.origin)
        r = self.act({"name": "get"})
        self.assertFalse(r["ok"])
        self.assertIn("no longer on GitHub", r["summary"])
        self.assertEqual(r["state"]["git"]["situation"]["code"], "gone")

    def test_new_and_deleted_files(self):
        self.assertTrue(self.act({"name": "newbranch", "branch": "files"})["ok"])
        self.sb.write("added.md", "new\n")
        os.unlink(os.path.join(self.sb.work, "notes.md"))
        kinds = {f["path"]: f["kind"] for f in self.g.status()["files"]}
        self.assertEqual(kinds, {"added.md": "new", "notes.md": "deleted"})
        self.assertIn("+new", self.g.diff())
        r = self.act({"name": "undo", "paths": ["added.md", "notes.md"]})
        self.assertTrue(r["ok"])
        self.assertIn("left alone", r["summary"])
        self.assertTrue(os.path.exists(os.path.join(self.sb.work, "notes.md")))
        self.assertTrue(os.path.exists(os.path.join(self.sb.work, "added.md")))
        r = self.act({"name": "record", "paths": ["added.md"], "message": "Add a file"})
        self.assertTrue(r["ok"], r["summary"])
        self.assertEqual(self.g.status()["files"], [])
        # recording a deletion
        os.unlink(os.path.join(self.sb.work, "notes.md"))
        r = self.act({"name": "record", "paths": ["notes.md"], "message": "Remove the notes"})
        self.assertTrue(r["ok"], r["summary"])
        self.assertEqual(self.g.status()["files"], [])
        self.assertIn("notes.md", sh(["git", "show", "--stat", "--format=", "HEAD"], self.sb.work))
        self.assertFalse(os.path.exists(os.path.join(self.sb.work, "notes.md")))

    def test_names_with_spaces_and_accents(self):
        self.assertTrue(self.act({"name": "newbranch", "branch": "names"})["ok"])
        name = "my notes/Sätze über ⊗.md"
        os.makedirs(os.path.join(self.sb.work, "my notes"))
        self.sb.write(name, "erste Zeile\n")
        self.assertEqual(self.g.status()["files"], [{"path": name, "kind": "new"}])
        self.assertIn(name, [f["path"] for f in self.app.files(fresh=True)])
        f = self.app.read_file(name)
        r = self.app.save_file(name, f["text"] + "zweite Zeile ⊢\n", f["sha"], f["eol"], False)
        self.assertTrue(r["ok"], r)
        r = self.act({"name": "record", "paths": [name], "message": "Sätze: ⊗ und ⊢"})
        self.assertTrue(r["ok"], r["summary"])
        self.assertEqual(self.g.status()["files"], [])
        self.assertEqual(sh(["git", "log", "-1", "--format=%s"], self.sb.work).strip(), "Sätze: ⊗ und ⊢")
        self.assertEqual(r["state"]["git"]["recent"][0]["subject"], "Sätze: ⊗ und ⊢")
        self.sb.write(name, "geändert\n")
        self.assertTrue(self.act({"name": "undo", "paths": [name]})["ok"])
        self.assertEqual(self.sb.read(name), "erste Zeile\nzweite Zeile ⊢\n")

    def test_windows_line_ends_are_kept(self):
        with open(os.path.join(self.sb.work, "crlf.md"), "wb") as fh:
            fh.write(b"one\r\ntwo\r\n")
        f = self.app.read_file("crlf.md")
        self.assertEqual((f["text"], f["eol"]), ("one\ntwo\n", "crlf"))
        self.assertTrue(self.app.save_file("crlf.md", "one\ntwo\nthree\n", f["sha"], f["eol"], False)["ok"])
        with open(os.path.join(self.sb.work, "crlf.md"), "rb") as fh:
            self.assertEqual(fh.read(), b"one\r\ntwo\r\nthree\r\n")

    def test_only_chosen_files_are_recorded(self):
        self.assertTrue(self.act({"name": "newbranch", "branch": "two"})["ok"])
        self.sb.write("notes.md", "first line\nchanged\n")
        self.sb.write("second.md", "second\n")
        r = self.act({"name": "record", "paths": ["notes.md", "../outside", "nope.md"], "message": "One of two"})
        self.assertTrue(r["ok"], r["summary"])
        self.assertEqual(self.g.status()["files"], [{"path": "second.md", "kind": "new"}])
        self.assertEqual(sh(["git", "show", "--stat", "--format=", "HEAD"], self.sb.work).split()[0], "notes.md")

    def test_unfinished_merge_blocks_everything(self):
        gd = self.g.git_dir()
        with open(os.path.join(gd, "MERGE_HEAD"), "w") as f:
            f.write(sh(["git", "rev-parse", "HEAD"], self.sb.work))
        st = self.app.state()
        self.assertEqual(st["git"]["situation"]["code"], "merge")
        self.assertIsNone(st["next"])
        for body in ({"name": "get"}, {"name": "send"}, {"name": "record", "paths": ["notes.md"], "message": "x"},
                     {"name": "undo", "paths": ["notes.md"]}, {"name": "switch", "branch": "main"},
                     {"name": "newbranch", "branch": "zz"}):
            r = self.act(body)
            self.assertFalse(r["ok"], body)
            self.assertIn("does not handle", r["summary"])

    def test_name_set_while_the_panel_runs(self):
        # The name in the Record box, and the branch name proposed from it, follow a change made
        # in a terminal while the panel runs.  (On 20 December 2026 the box still showed the
        # name the panel had read when it started.)
        sh(["git", "config", "user.name", "oldname"], self.sb.work)
        self.g._identity = None
        self.assertEqual(self.g.identity()["name"], "oldname")
        self.assertTrue(self.g.suggest_branch().startswith("oldname-"), self.g.suggest_branch())
        sh(["git", "config", "user.name", "New Name"], self.sb.work)
        self.assertEqual(self.g.identity()["name"], "oldname")      # within the few seconds, not read again
        self.g._identity_at -= 60                                    # some seconds later
        self.assertEqual(self.g.identity()["name"], "New Name")
        self.assertTrue(self.g.suggest_branch().startswith("new-"), self.g.suggest_branch())

    def test_no_identity(self):
        sh(["git", "config", "--unset", "user.name"], self.sb.work)
        sh(["git", "config", "--unset", "user.email"], self.sb.work)
        empty = os.path.join(self.sb.home, "empty-gitconfig")
        open(empty, "w").close()
        old = {k: os.environ.get(k) for k in ("HOME", "XDG_CONFIG_HOME", "GIT_CONFIG_NOSYSTEM", "GIT_CONFIG_GLOBAL")}
        os.environ.update({"HOME": self.sb.home, "XDG_CONFIG_HOME": self.sb.home, "GIT_CONFIG_NOSYSTEM": "1",
                           "GIT_CONFIG_GLOBAL": empty})
        try:
            self.sb.write("notes.md", "first line\nx\n")
            r = self.act({"name": "record", "paths": ["notes.md"], "message": "x", "new_branch": "idless"})
            self.assertFalse(r["ok"])
            self.assertIn("user.name", r["summary"])
            self.assertEqual(self.g.status()["branch"], "main")
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


class ProjectTests(unittest.TestCase):
    def setUp(self):
        self.sb = Sandbox(with_project=False)
        self.app = panel.App(self.sb.work)

    def tearDown(self):
        self.app.shutdown()
        self.sb.close()

    def test_mathlib_without_its_compiled_files(self):
        self.sb.write("lake-manifest.json", json.dumps({"packages": [{"name": "mathlib"}, {"name": "batteries"}]}))
        info = self.app.project_info()
        self.assertEqual((info["mathlib"], info["mathlib_built"]), (True, False))
        self.assertTrue(self.app.lean._mathlib_missing())
        r = self.app.do_action({"name": "build"})
        self.assertFalse(r["ok"])
        self.assertIn("lake exe cache get", r["summary"])
        self.assertEqual(r["state"]["activity"][-1]["commands"], [])      # nothing was run
        lib = os.path.join(self.sb.work, ".lake", "packages", "mathlib", ".lake", "build", "lib")
        os.makedirs(lib)
        open(os.path.join(lib, "Mathlib.olean"), "w").close()
        self.assertTrue(self.app.project_info()["mathlib_built"])
        self.assertFalse(self.app.lean._mathlib_missing())

    def test_hidden_folders_are_not_listed(self):
        os.makedirs(os.path.join(self.sb.work, ".github", "workflows"))
        self.sb.write(".github/workflows/build.yml", "on: push\n")
        self.sb.write("visible.lean", "-- a file\n")
        paths = [f["path"] for f in self.app.files(fresh=True)]
        self.assertEqual(paths, ["visible.lean", "notes.md"])

    def test_lean_not_installed(self):
        self.sb.write("x.lean", "theorem t : True := trivial\n")
        old = {k: os.environ.get(k) for k in ("PATH", "HOME")}
        os.environ.update({"PATH": "/usr/bin:/bin", "HOME": self.sb.home})
        try:
            if shutil.which("lake", path=panel.child_env()["PATH"]):
                self.skipTest("lake is installed system-wide here")
            r = self.app.lean.check("x.lean", "theorem t : True := trivial\n", 1, 0, 1)
            deadline = time.time() + 15
            while r["lean"]["status"] == "starting" and time.time() < deadline:
                time.sleep(0.2)
                r = self.app.lean.check("x.lean", None, 1, 0, 1)
            self.assertFalse(r["done"])
            self.assertEqual(r["lean"]["status"], "failed")
            self.assertIn(".elan", r["lean"]["detail"])
        finally:
            for k, v in old.items():
                os.environ[k] = v


class RefusingServer(http.server.BaseHTTPRequestHandler):
    """Answers every request the way GitHub answers a wrong or missing token."""

    def do_GET(self):
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="GitHub"')
        self.send_header("Content-Length", "0")
        self.end_headers()

    do_POST = do_GET

    def log_message(self, *a):
        pass


class RemoteTroubleTests(unittest.TestCase):
    def setUp(self):
        self.sb = Sandbox(with_project=False)
        self.app = panel.App(self.sb.work)
        # No stored credentials and none of this machine's own Git settings: the panel alone
        # must keep Git from stopping to ask a question.
        empty = os.path.join(self.sb.home, "empty-gitconfig")
        open(empty, "w").close()
        self.saved = {k: os.environ.get(k) for k in list(os.environ) if k.startswith("GIT_")}
        self.saved["HOME"] = os.environ.get("HOME")
        for k in list(os.environ):
            if k.startswith("GIT_"):
                del os.environ[k]
        os.environ.update({"HOME": self.sb.home, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": empty})

    def tearDown(self):
        for k in ("GIT_CONFIG_NOSYSTEM", "GIT_CONFIG_GLOBAL"):
            os.environ.pop(k, None)
        for k, v in self.saved.items():
            if v is not None:
                os.environ[k] = v
        self.app.shutdown()
        self.sb.close()

    def test_sign_in_refused_does_not_hang(self):
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), RefusingServer)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            sh(["git", "remote", "set-url", "origin", "http://127.0.0.1:%d/x/y.git" % srv.server_address[1]], self.sb.work)
            sh(["git", "config", "http.proxy", ""], self.sb.work)
            self.assertTrue(self.app.do_action({"name": "newbranch", "branch": "b1"})["ok"])
            t0 = time.time()
            r = self.app.do_action({"name": "send"})
            self.assertLess(time.time() - t0, 20)
            self.assertFalse(r["ok"])
            self.assertIn("refused the sign-in", r["summary"])
            self.assertIn("GIT_ASKPASS= git push -u origin HEAD", r["summary"])     # the line that worked on the Mac
            r = self.app.do_action({"name": "get"})
            self.assertFalse(r["ok"])
            self.assertIn("refused the sign-in", r["summary"])
        finally:
            srv.shutdown()
            srv.server_close()

    def test_unreachable(self):
        sh(["git", "remote", "set-url", "origin", "http://127.0.0.1:9/x/y.git"], self.sb.work)
        sh(["git", "config", "http.proxy", ""], self.sb.work)
        r = self.app.do_action({"name": "get"})
        self.assertFalse(r["ok"])
        self.assertIn("Could not reach GitHub", r["summary"])
        self.assertEqual(self.app.state()["git"]["last_fetch"]["ok"], False)

    def test_secrets_never_reach_the_page(self):
        secret = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
        sh(["git", "remote", "set-url", "origin", "http://someone:%s@127.0.0.1:9/x/y.git" % secret], self.sb.work)
        sh(["git", "config", "http.proxy", ""], self.sb.work)
        self.app.do_action({"name": "get"})
        blob = json.dumps(self.app.state()) + self.app.report()
        self.assertNotIn(secret, blob)
        self.assertNotIn("someone:", blob)
        self.assertEqual(panel.redact("x https://u:p@h/y github_pat_11ABCDEFG0abcdefgh z"), "x https://***@h/y github_pat_*** z")


class FakeGitHub(http.server.BaseHTTPRequestHandler):
    mode = "normal"
    sha = ""
    hits = 0

    def do_GET(self):
        FakeGitHub.hits += 1
        if FakeGitHub.mode == "private":
            return self.reply(404, {"message": "Not Found"})
        if FakeGitHub.mode == "limited":
            return self.reply(403, {"message": "API rate limit exceeded"}, {"X-RateLimit-Remaining": "0"})
        if "/pulls" in self.path:
            if self.headers.get("If-None-Match") == '"pulls-1"':
                return self.reply(304, None)
            return self.reply(200, [{"number": 7, "title": "My work", "html_url": "https://github.com/o/r/pull/7",
                                     "head": {"ref": "work-1"}, "base": {"ref": "main"}, "user": {"login": "someone"}}],
                              {"ETag": '"pulls-1"'})
        if "/actions/runs" in self.path:
            runs = [{"head_branch": "work-1", "head_sha": FakeGitHub.sha, "status": "completed",
                     "conclusion": {"normal": "success", "failed": "failure"}.get(FakeGitHub.mode, "success"),
                     "html_url": "https://github.com/o/r/actions/runs/1", "created_at": "2026-12-19T00:00:00Z",
                     "name": "Lean build", "event": "push"}]
            if FakeGitHub.mode == "running":
                runs[0].update(status="in_progress", conclusion=None)
            return self.reply(200, {"workflow_runs": runs})
        return self.reply(404, {})

    def reply(self, code, obj, headers=None):
        body = b"" if obj is None else json.dumps(obj).encode()
        self.send_response(code)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


@unittest.skipUnless(shutil.which("curl"), "curl is not installed")
class GitHubTests(unittest.TestCase):
    def setUp(self):
        self.sb = Sandbox(with_project=False)
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeGitHub)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        os.environ["PANEL_GITHUB_API"] = "http://127.0.0.1:%d" % self.srv.server_address[1]
        self.saved = {k: os.environ.pop(k, None) for k in ("http_proxy", "HTTP_PROXY", "all_proxy", "ALL_PROXY")}
        os.environ["no_proxy"] = "127.0.0.1"
        self.app = panel.App(self.sb.work)
        self.assertTrue(self.app.do_action({"name": "newbranch", "branch": "work-1"})["ok"])
        self.sb.write("notes.md", "first line\nmine\n")
        self.app.do_action({"name": "record", "paths": ["notes.md"], "message": "Mine"})
        self.assertTrue(self.app.do_action({"name": "send"})["ok"])
        # the address of the stand-in looks like GitHub's to the panel
        self.app.git.remote_url = lambda: "https://github.com/o/r.git"
        FakeGitHub.sha = sh(["git", "rev-parse", "HEAD"], self.sb.work).strip()
        FakeGitHub.mode = "normal"

    def tearDown(self):
        os.environ.pop("PANEL_GITHUB_API", None)
        for k, v in self.saved.items():
            if v is not None:
                os.environ[k] = v
        self.app.shutdown()
        self.srv.shutdown()
        self.srv.server_close()
        self.sb.close()

    def view(self):
        self.app.github.refresh()
        return self.app.state()["github"]

    def test_pull_request_and_rebuild(self):
        v = self.view()
        self.assertIsNone(v["error"])
        self.assertEqual(v["repo"], "o/r")
        self.assertEqual((v["pr"]["number"], v["pr"]["url"]), (7, "https://github.com/o/r/pull/7"))
        self.assertEqual(v["rebuild"]["state"], "passed")
        self.assertEqual(v["compare_url"], "https://github.com/o/r/compare/main...work-1?expand=1")
        FakeGitHub.mode = "failed"
        self.assertEqual(self.view()["rebuild"]["state"], "failed")
        FakeGitHub.mode = "running"
        self.assertEqual(self.view()["rebuild"]["state"], "running")
        # a commit GitHub has not rebuilt
        FakeGitHub.sha = "0" * 40
        self.assertEqual(self.view()["rebuild"]["state"], "none")

    def test_private_and_limited(self):
        FakeGitHub.mode = "private"
        self.assertIn("private", self.view()["error"])
        FakeGitHub.mode = "limited"
        self.assertIn("limits how often", self.view()["error"])

    def test_not_github(self):
        self.app.git.remote_url = lambda: "/some/folder/origin.git"
        v = self.view()
        self.assertIsNone(v["repo"])
        self.assertIn("not on github.com", v["error"])
        self.assertEqual((v["rebuild"]["state"], v["rebuild"]["text"], v["unseen"]), ("unknown", "Not shown", "Not shown"))

    def test_what_was_not_seen_is_not_called_none(self):
        # 23 December 2026: on one Mac curl could not reach api.github.com, though Git reached github.com.
        # The boxes then read "None yet for this branch" and "None for this branch", which was untrue.
        v = self.app.state()["github"]                       # before the first look
        self.assertEqual((v["unseen"], v["rebuild"]["text"]), ("Not looked yet", "Not looked yet"))
        good = self.app.github.api
        self.app.github.api = "http://127.0.0.1:9"           # nothing answers here
        v = self.view()
        self.assertIn("Could not reach GitHub's public information", v["error"])
        self.assertEqual((v["rebuild"]["state"], v["rebuild"]["text"]), ("unknown", "Could not look"))
        self.assertEqual((v["unseen"], v["pr"]), ("Could not look", None))
        self.assertIn("pull request for this branch: Could not look; rebuild: Could not look", self.app.report())
        # The hint about a firewall appears only when Git itself has reached GitHub.
        self.app.git.last_fetch = {"time": 1.0, "ok": False, "text": "x"}
        self.assertNotIn("firewall", self.view()["error"])
        self.app.git.last_fetch = {"time": 1.0, "ok": True, "text": ""}
        self.assertIn("let the program curl reach api.github.com", self.view()["error"])
        # Reached again: the boxes know.
        self.app.github.api = good
        v = self.view()
        self.assertEqual((v["unseen"], v["rebuild"]["state"], v["pr"]["number"]), (None, "passed", 7))
        # Lost again: a finished rebuild of this very change stays true, and a pull request was seen earlier.
        self.app.github.api = "http://127.0.0.1:9"
        v = self.view()
        self.assertEqual((v["unseen"], v["rebuild"]["state"], v["pr"]["number"]), ("Could not look", "passed", 7))
        # But a rebuild that was running when last seen may have ended since.
        self.app.github.api = good
        FakeGitHub.mode = "running"
        self.assertEqual(self.view()["rebuild"]["state"], "running")
        self.app.github.api = "http://127.0.0.1:9"
        self.assertEqual(self.view()["rebuild"]["text"], "Could not look")
        # That a branch is not on GitHub is known from Git, not from the public information.
        self.assertTrue(self.app.do_action({"name": "newbranch", "branch": "work-2"})["ok"])
        self.assertEqual(self.view()["rebuild"]["text"], "Branch not on GitHub")
        # And after sending, the panel does not promise a result it cannot see.
        r = self.app.do_action({"name": "send"})
        self.assertTrue(r["ok"])
        self.assertIn("cannot see the result at present", r["summary"])
        self.app.github.api = good
        self.view()
        self.sb.write("notes.md", "first line\nmine\nagain\n")
        self.app.do_action({"name": "record", "paths": ["notes.md"], "message": "Again"})
        self.assertIn("the result appears in the panel", self.app.do_action({"name": "send"})["summary"])


class WebTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sb = Sandbox(with_project=True)
        cls.app = panel.App(cls.sb.work)
        cls.app.serve(port=0)
        cls.base = "http://127.0.0.1:%d" % cls.app.port

    @classmethod
    def tearDownClass(cls):
        cls.app.shutdown()
        cls.sb.close()

    def call(self, path, body=None, key=True, headers=None):
        h = {"X-Panel-Key": self.app.key} if key else {}
        h.update(headers or {})
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            h["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base + path, data=data, headers=h)
        try:
            with OPENER.open(req, timeout=60) as resp:
                raw = resp.read()
                return resp.status, (json.loads(raw) if resp.headers.get("Content-Type", "").startswith("application/json") else raw)
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                return e.code, json.loads(raw)
            except ValueError:
                return e.code, raw

    def test_key_host_and_origin_are_required(self):
        self.assertEqual(self.call("/api/state", key=False)[0], 403)
        self.assertEqual(self.call("/api/state", key=False, headers={"X-Panel-Key": "wrong"})[0], 403)
        self.assertEqual(self.call("/api/state")[0], 200)
        self.assertEqual(self.call("/api/state", headers={"Host": "evil.example:%d" % self.app.port})[0], 403)
        self.assertEqual(self.call("/", key=False, headers={"Host": "evil.example"})[0], 403)
        code, _ = self.call("/api/action", {"name": "get"}, headers={"Origin": "http://evil.example"})
        self.assertEqual(code, 403)
        code, _ = self.call("/api/action", {"name": "nonsense"}, headers={"Origin": self.base})
        self.assertEqual(code, 200)

    def test_only_listed_files_can_be_opened(self):
        code, files = self.call("/api/files")
        paths = [f["path"] for f in files["files"]]
        self.assertIn("Preview/LeftGroup.lean", paths)
        self.assertEqual(paths[0][-5:], ".lean")
        self.assertFalse(any(p.startswith("panel/") or p.startswith(".git") for p in paths))
        for bad in ("../origin.git/HEAD", "/etc/passwd", ".git/config", "panel/panel.py", "", "Preview/../.git/config"):
            code, ans = self.call("/api/file?path=" + urllib.request.quote(bad))
            self.assertEqual(code, 400, bad)
            code, ans = self.call("/api/save", {"path": bad, "text": "x"})
            self.assertEqual(code, 400, bad)
        code, ans = self.call("/api/save", {"path": "lakefile.toml", "text": "x"})
        self.assertEqual(code, 400)

    def test_read_save_and_outside_change(self):
        code, f = self.call("/api/file?path=log/2026-12-14-larry.md")
        self.assertEqual(code, 200)
        self.assertTrue(f["editable"] and not f["lean"])
        new = f["text"] + "\nA line from the test.\n"
        code, r = self.call("/api/save", {"path": f["path"], "text": new, "sha": f["sha"], "eol": f["eol"]})
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.sb.read(f["path"]), new)
        code, st = self.call("/api/state?file=" + f["path"])
        self.assertEqual(st["file"]["sha"], r["sha"])
        self.assertIn({"path": f["path"], "kind": "edited"}, st["git"]["files"])
        # another program changes the file: the old checksum is refused
        self.sb.write(f["path"], "changed elsewhere\n")
        code, r2 = self.call("/api/save", {"path": f["path"], "text": "mine", "sha": r["sha"], "eol": "lf"})
        self.assertFalse(r2["ok"])
        self.assertTrue(r2["conflict"])
        self.assertEqual(self.sb.read(f["path"]), "changed elsewhere\n")
        code, r3 = self.call("/api/save", {"path": f["path"], "text": "mine\n", "sha": r["sha"], "eol": "lf", "force": True})
        self.assertTrue(r3["ok"])
        self.assertEqual(self.sb.read(f["path"]), "mine\n")
        sh(["git", "checkout", "HEAD", "--", f["path"]], self.sb.work)

    def test_report(self):
        code, r = self.call("/api/report")
        self.assertEqual(code, 200)
        for word in ("Lean panel report", "Branch main", "git status --short --branch", "Recent actions"):
            self.assertIn(word, r["report"])


LAB = """namespace Lab

class Op (G : Type u) where
  op : G → G → G

infixl:70 " ⊗ " => Op.op

variable {G : Type u} [Op G]

section Basics

def twice (x : G) : G := x ⊗ x

theorem easy (x : G) : twice x = x ⊗ x := rfl

theorem gap (x y : G) : x ⊗ y = y ⊗ x := by
  sorry

theorem uses_gap (x y : G) : y ⊗ x = x ⊗ y := (gap x y).symm

theorem uses_more (x y : G) : y ⊗ x = x ⊗ y := uses_gap x y

end Basics

namespace Inner

axiom assumed (x : G) : x ⊗ x = x

theorem from_axiom (x : G) : twice x = x := by
  unfold twice
  exact assumed x

theorem classical_one (p : Prop) : p ∨ ¬p := Classical.em p

end Inner

theorem broken (x : G) : x ⊗ x = x := by
  rfl

theorem calc_demo (a b c : Nat) (h1 : a = b) (h2 : b = c) : a = c :=
  calc a = b := h1
    _ = c := h2

end Lab
"""


@unittest.skipUnless(HAVE_LAKE, "Lean (the program lake) is not installed")
class LeanTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sb = Sandbox(with_project=True)
        cls.sb.write("Lab.lean", LAB)
        cls.app = panel.App(cls.sb.work)
        cls.version = 0

    @classmethod
    def tearDownClass(cls):
        cls.app.shutdown()
        cls.sb.close()

    def check(self, path, text, line=None):
        LeanTests.version += 1
        v = LeanTests.version
        t0 = time.time()
        r = self.app.lean.check(path, text, v, line, 5)
        while not r.get("done"):
            self.assertLess(time.time() - t0, 300, r)
            self.assertNotEqual(r["lean"]["status"], "failed", r)
            time.sleep(0.3)
            r = self.app.lean.check(path, text if r.get("need_text") else None, v, line, 5)
        return r

    def test_preview_file(self):
        path = "Preview/LeftGroup.lean"
        text = self.sb.read(path)
        r = self.check(path, text, line=50)
        self.assertEqual([m["severity"] for m in r["messages"]], [3, 3, 3, 3])
        self.assertEqual([m["line"] for m in r["messages"]], [94, 95, 96, 97])
        self.assertEqual([(x["name"], x["status"], x["axioms"]) for x in r["results"]],
                         [("Preview.Op", "proved", []), ("Preview.idempotent_eq_e", "proved", []),
                          ("Preview.left_inv_is_right_inv", "proved", []), ("Preview.e_is_right_id", "proved", []),
                          ("Preview.left_group", "proved", [])])
        self.assertEqual([x["line"] for x in r["results"]][1:], [26, 42, 58, 74])
        def shown(line1):
            g = self.check(path, text, line=line1 - 1)["goals"]
            return [(b["title"], b["kind"], [x.splitlines()[-1] for x in b["goals"]]) for b in g["blocks"]]
        self.assertEqual(shown(51), [("Before this line", "tactic", ["⊢ g ⊗ g' = e"]),
                                     ("After this line", "tactic", ["⊢ g ⊗ g' ⊗ (g ⊗ g') = g ⊗ g'"])])
        # line 83 leaves two goals; a comment line changes nothing; the last step of a part leaves none
        self.assertEqual([len(b[2]) for b in shown(83)], [1, 2])
        self.assertEqual(shown(50), [("Before and after this line (the line changes nothing)", "tactic", ["⊢ g ⊗ g' = e"])])
        self.assertEqual(shown(86)[1], ("After this line", "tactic", []))
        # the last line of a statement: what the proof has to show
        self.assertEqual(shown(33), [("To be shown after := on this line", "tactic", ["⊢ x = e"])])
        # a calc chain: its first line, a step proved by tactics, a step proved by a term
        self.assertEqual(shown(36), [("The whole chain has to show", "tactic", ["⊢ x = e"])])
        self.assertEqual(shown(37), [("To be shown after := on this line", "tactic", ["⊢ e ⊗ x = x' ⊗ x ⊗ x"]),
                                     ("After this line", "tactic", [])])
        self.assertEqual(shown(38), [("At this line", "note", [])])
        # outside any proof there is nothing to show
        self.assertEqual(shown(27), [])
        self.assertEqual(shown(11), [])
        # delete line 38 without saving: Lean objects, and three results now rest on the first
        lines = text.split("\n")
        broken = "\n".join(lines[:37] + lines[38:])
        r = self.check(path, broken, line=37)
        errs = [m for m in r["messages"] if m["severity"] == 1]
        self.assertEqual(len(errs), 1)
        self.assertEqual(errs[0]["line"], 37)
        self.assertIn("Did not find an occurrence of the pattern", errs[0]["text"])
        st = {x["short"]: (x["status"], x["uses"]) for x in r["results"]}
        self.assertEqual(st["idempotent_eq_e"], ("error", []))
        self.assertEqual(st["left_inv_is_right_inv"], ("rests", ["idempotent_eq_e"]))
        self.assertEqual(st["e_is_right_id"], ("rests", ["left_inv_is_right_inv"]))
        self.assertEqual(st["left_group"], ("rests", ["left_inv_is_right_inv", "e_is_right_id"]))
        self.assertEqual(self.sb.read(path), text)          # the file on disk was never touched
        # put the line back
        r = self.check(path, text)
        self.assertEqual({x["status"] for x in r["results"]}, {"proved"})

    def test_statuses(self):
        r = self.check("Lab.lean", LAB, line=LAB.split("\n").index("  calc a = b := h1"))
        st = {x["short"]: x for x in r["results"]}
        self.assertEqual(st["twice"]["status"], "proved")
        self.assertEqual(st["twice"]["kind"], "definition")
        self.assertEqual(st["gap"]["status"], "open")
        self.assertEqual((st["uses_gap"]["status"], st["uses_gap"]["uses"]), ("rests", ["gap"]))
        self.assertEqual((st["uses_more"]["status"], st["uses_more"]["uses"]), ("rests", ["uses_gap"]))
        self.assertEqual((st["assumed"]["status"], st["assumed"]["kind"], st["assumed"]["name"]),
                         ("axiom", "axiom", "Lab.Inner.assumed"))
        self.assertEqual((st["from_axiom"]["status"], st["from_axiom"]["extra"]), ("axioms", ["Lab.Inner.assumed"]))
        self.assertEqual((st["classical_one"]["status"], st["classical_one"]["axioms"]),
                         ("proved", ["propext", "Classical.choice", "Quot.sound"]))
        self.assertEqual(st["broken"]["status"], "error")
        self.assertEqual(st["calc_demo"]["status"], "proved")
        # a step proved by a formula has no before and after: the panel says so instead of guessing
        self.assertEqual([b["kind"] for b in r["goals"]["blocks"]], ["note"])
        # nothing from the hidden lines leaks into the messages
        self.assertTrue(all("axioms" not in m["text"] for m in r["messages"]))
        self.assertTrue(all(m["line"] <= LAB.count("\n") for m in r["messages"]))

    def test_unfinished_end_of_file(self):
        text = LAB + "\ntheorem last_one : True := by\n  apply\n"
        r = self.check("Lab.lean", text)
        tail_msgs = [m for m in r["messages"] if m["line"] >= text.count("\n") - 2]
        self.assertTrue(tail_msgs)
        self.assertTrue(all("#print" not in m["text"] for m in r["messages"]), r["messages"])
        self.assertTrue(any("unexpected end of the file" in m["text"] for m in tail_msgs), tail_msgs)

    def test_file_that_imports_another(self):
        r = self.check("Preview.lean", self.sb.read("Preview.lean"))
        self.assertEqual([m for m in r["messages"] if m["severity"] == 1], [])

    def test_change_in_an_imported_file_is_seen(self):
        # A file that uses a theorem of another file.  The other file then changes on disk,
        # as it does after Get latest; the panel must make Lean look again.
        user = "import Preview.LeftGroup\n\n#check @Preview.idempotent_eq_e\n"
        self.sb.write("Uses.lean", user)
        path = "Preview/LeftGroup.lean"
        text = self.sb.read(path)
        try:
            r = self.check("Uses.lean", user)
            self.assertEqual([m["severity"] for m in r["messages"]], [3], r["messages"])
            self.sb.write(path, text.replace("idempotent_eq_e", "idempotent_eq_e_renamed"))
            self.app.lean.close_doc()          # what an action that changes files does
            r = self.check("Uses.lean", user)
            errs = [m for m in r["messages"] if m["severity"] == 1]
            self.assertEqual(len(errs), 1, r["messages"])
            self.assertIn("idempotent_eq_e", errs[0]["text"])
        finally:
            self.sb.write(path, text)
            self.app.lean.close_doc()
            os.unlink(os.path.join(self.sb.work, "Uses.lean"))

    def test_whole_project_check(self):
        path = "Preview/LeftGroup.lean"
        text = self.sb.read(path)
        try:
            r = self.app.do_action({"name": "build"})
            self.assertTrue(r["ok"], r["summary"])
            self.assertIn("No proof is missing", r["summary"])
            self.assertEqual(r["state"]["build"]["ok"], True)
            self.assertIn("lake build", [c["cmd"] for e in r["state"]["activity"] for c in e["commands"]])
            # leave one proof out
            lines = text.split("\n")
            i = next(k for k, l in enumerate(lines) if l.startswith("theorem e_is_right_id"))
            j = next(k for k in range(i, len(lines)) if lines[k].rstrip().endswith(":= by"))
            e = next(k for k in range(j + 1, len(lines)) if not lines[k].strip())
            self.sb.write(path, "\n".join(lines[:j + 1] + ["  sorry"] + lines[e:]))
            r = self.app.do_action({"name": "build"})
            self.assertTrue(r["ok"], r["summary"])
            self.assertIn("1 result still open", r["summary"])
            probs = r["state"]["build"]["problems"]
            self.assertIn(("warning", path, 59), [(p["severity"], p["path"], p["line"]) for p in probs])
            # and break another
            self.sb.write(path, self.sb.read(path).replace("  apply idempotent_eq_e assoc e left_id left_inv",
                                                           "  apply idempotent_eq_e assoc e left_id"))
            r = self.app.do_action({"name": "build"})
            self.assertFalse(r["ok"])
            self.assertIn("failed: 1 error", r["summary"])
            err = [p for p in r["state"]["build"]["problems"] if p["severity"] == "error"][0]
            self.assertEqual((err["path"], err["line"]), (path, 52))
            self.assertIn("but is expected to have type", err["text"])
        finally:
            self.sb.write(path, text)


class CommandLineTests(unittest.TestCase):
    """The program as it is really started: from the command line, and by the launcher."""

    def setUp(self):
        self.sb = Sandbox(with_project=HAVE_LAKE)
        self.procs = []

    def tearDown(self):
        for p in self.procs:
            if p.poll() is None:
                p.kill()
            p.wait()
            p.stdout.close()
        self.sb.close()

    def start(self, argv, cwd=None):
        p = subprocess.Popen(argv, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.procs.append(p)
        seen = []
        deadline = time.time() + 30
        while time.time() < deadline:
            line = p.stdout.readline().decode()
            if not line:
                break
            seen.append(line)
            if "http://127.0.0.1:" in line:
                url = line.strip()
            if "To stop the panel" in line:
                port = int(url.split(":")[2].split("/")[0])
                return p, port, url.split("k=")[1], "".join(seen)
        self.fail("no address printed: %r" % seen)

    def call(self, port, key, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path), data=data,
                                     headers={"X-Panel-Key": key, "Content-Type": "application/json"})
        with OPENER.open(req, timeout=30) as resp:
            return json.loads(resp.read())

    def test_start_twice_then_quit(self):
        exe = [sys.executable, "-B", os.path.join(PANEL_DIR, "panel.py"), self.sb.work, "--no-browser", "--port", "0"]
        p, port, key, text = self.start(exe)
        self.assertIn("Leave this window open", text)
        self.assertEqual(self.call(port, key, "/api/ping")["project"], os.path.realpath(self.sb.work))
        self.assertEqual(self.call(port, key, "/api/state")["git"]["branch"], "main")
        again = subprocess.run(exe, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30)
        self.assertEqual(again.returncode, 0)
        self.assertIn("already running", again.stdout.decode())
        self.assertIn("127.0.0.1:%d/?k=%s" % (port, key), again.stdout.decode())
        inst = panel._instance_path(os.path.realpath(self.sb.work))
        self.assertTrue(os.path.exists(inst))
        self.assertEqual(os.stat(inst).st_mode & 0o077, 0)        # readable by its owner only
        self.assertTrue(self.call(port, key, "/api/quit", {})["ok"])
        self.assertEqual(p.wait(timeout=15), 0)
        self.assertIn("The panel has stopped", p.stdout.read().decode())
        self.assertFalse(os.path.exists(inst))
        self.assertFalse(os.path.exists(os.path.join(PANEL_DIR, "__pycache__")))

    @unittest.skipUnless(os.name == "posix", "the launcher is a shell script")
    def test_launcher(self):
        launcher = os.path.join(PANEL_DIR, "Start Panel.command")
        self.assertTrue(os.access(launcher, os.X_OK), "the launcher must be executable")
        p, port, key, text = self.start([launcher, self.sb.work, "--no-browser", "--port", "0"])
        self.assertEqual(self.call(port, key, "/api/ping")["project"], os.path.realpath(self.sb.work))
        self.call(port, key, "/api/quit", {})
        self.assertEqual(p.wait(timeout=15), 0)

    @unittest.skipUnless(os.name == "posix", "the launcher is a shell script")
    def test_panel_kept_outside_the_project(self):
        # As when the panel lies in Dropbox and the project elsewhere.
        away = os.path.join(self.sb.tmp, "Lean App Created by Claude")
        os.mkdir(away)
        shutil.copy(os.path.join(PANEL_DIR, "panel.py"), away)
        shutil.copy(os.path.join(PANEL_DIR, "Start Panel.command"), away)
        shutil.copytree(os.path.join(PANEL_DIR, "page"), os.path.join(away, "page"))
        real = os.path.realpath(self.sb.work)
        # 1. started in a terminal that stands in the project, without naming the project
        p = subprocess.Popen([sys.executable, "-B", os.path.join(away, "panel.py"), "--no-browser", "--port", "0"],
                             cwd=os.path.join(self.sb.work), stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.procs.append(p)
        url = ""
        for _ in range(12):
            line = p.stdout.readline().decode()
            if "http://127.0.0.1:" in line:
                url = line.strip()
            if "To stop the panel" in line or not line:
                break
        port, key = int(url.split(":")[2].split("/")[0]), url.split("k=")[1]
        self.assertEqual(self.call(port, key, "/api/ping")["project"], real)
        page = OPENER.open("http://127.0.0.1:%d/" % port, timeout=10).read().decode()
        self.assertIn("editor.bundle.js", page)
        self.call(port, key, "/api/quit", {})
        self.assertEqual(p.wait(timeout=15), 0)
        self.assertEqual(os.listdir(away).count("__pycache__"), 0)
        # 2. started in a terminal that stands nowhere in particular: a plain explanation
        r = subprocess.run([sys.executable, "-B", os.path.join(away, "panel.py"), "--no-browser"], cwd=self.sb.tmp,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30)
        self.assertEqual(r.returncode, 2)
        self.assertIn("does not know which project", r.stdout.decode())
        # 3. the launcher, told the project by the file beside it
        with open(os.path.join(away, "project-folder.txt"), "w") as f:
            f.write(self.sb.work + "  \n")
        p, port, key, text = self.start([os.path.join(away, "Start Panel.command"), "--no-browser", "--port", "0"])
        self.assertEqual(self.call(port, key, "/api/ping")["project"], real)
        self.call(port, key, "/api/quit", {})
        self.assertEqual(p.wait(timeout=15), 0)

    def test_panel_kept_under_a_folder_that_is_under_git(self):
        # Dropbox, or the home folder above it, may itself be under Git.  The panel still shows
        # the project the terminal stands in, not that outer folder.
        outer = os.path.join(self.sb.tmp, "home")
        away = os.path.join(outer, "Dropbox", "Lean App Created by Claude")
        os.makedirs(away)
        sh(["git", "init", "-q"], outer)
        shutil.copy(os.path.join(PANEL_DIR, "panel.py"), away)
        shutil.copytree(os.path.join(PANEL_DIR, "page"), os.path.join(away, "page"))
        p, port, key, text = self.start([sys.executable, "-B", os.path.join(away, "panel.py"), "--no-browser", "--port", "0"],
                                        cwd=self.sb.work)
        self.assertEqual(self.call(port, key, "/api/ping")["project"], os.path.realpath(self.sb.work))
        self.call(port, key, "/api/quit", {})
        self.assertEqual(p.wait(timeout=15), 0)
        # With the terminal standing nowhere in particular, the outer folder is all there is.
        elsewhere = tempfile.mkdtemp(prefix="nowhere-")
        try:
            p, port, key, text = self.start([sys.executable, "-B", os.path.join(away, "panel.py"), "--no-browser", "--port", "0"],
                                            cwd=elsewhere)
            self.assertEqual(self.call(port, key, "/api/ping")["project"], os.path.realpath(outer))
            self.call(port, key, "/api/quit", {})
            self.assertEqual(p.wait(timeout=15), 0)
        finally:
            shutil.rmtree(elsewhere, ignore_errors=True)

    @unittest.skipUnless(HAVE_LAKE and os.name == "posix", "needs Lean")
    def test_closing_the_window_stops_lean_too(self):
        import signal
        exe = [sys.executable, "-B", os.path.join(PANEL_DIR, "panel.py"), self.sb.work, "--no-browser", "--port", "0"]
        p, port, key, text = self.start(exe)
        body = {"path": "Preview/LeftGroup.lean", "text": self.sb.read("Preview/LeftGroup.lean"), "version": 1, "line": 50, "wait": 5}
        deadline = time.time() + 240
        r = self.call(port, key, "/api/lean", body)
        while not r.get("done"):
            self.assertLess(time.time(), deadline)
            time.sleep(0.3)
            r = self.call(port, key, "/api/lean", body)

        def descendants(pid):
            out = subprocess.run(["ps", "-e", "-o", "pid=,ppid="], stdout=subprocess.PIPE).stdout.decode()
            kids = {}
            for line in out.splitlines():
                a, b = line.split()
                kids.setdefault(int(b), []).append(int(a))
            found, todo = [], [pid]
            while todo:
                for k in kids.get(todo.pop(), []):
                    found.append(k)
                    todo.append(k)
            return found

        lean_procs = descendants(p.pid)
        self.assertTrue(lean_procs, "Lean's server should be running under the panel")
        p.send_signal(signal.SIGHUP)                    # what closing the Terminal window sends
        self.assertEqual(p.wait(timeout=20), 0)
        time.sleep(1.5)
        alive = []
        for pid in lean_procs:
            try:
                os.kill(pid, 0)
                alive.append(pid)
            except OSError:
                pass
        self.assertEqual(alive, [], "Lean's processes must not outlive the panel")


if __name__ == "__main__":
    unittest.main(verbosity=2)
