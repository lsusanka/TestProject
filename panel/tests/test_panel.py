#!/usr/bin/env python3
"""Tests for the panel's program.  Standard library only.

Run from the project folder:   python3 panel/tests/test_panel.py
The Lean tests are skipped when the program `lake` is not on the PATH.
A local folder stands in for GitHub, so nothing here touches the network.
"""
import collections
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
import urllib.parse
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
            # (without a log of today: the tests of Today's log make that file themselves)
            today = time.strftime("%Y-%m-%d")
            shutil.copytree(os.path.join(PROJECT, "log"), os.path.join(seed, "log"),
                            ignore=lambda folder, names: [n for n in names if n.startswith(today)])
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
                     {"name": "newbranch", "branch": "zz"}, {"name": "bringmain"}):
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

    # ---- version 0.9: the work that waits on GitHub, and bringing main into a branch

    def test_work_that_waits_on_github(self):
        self.assertEqual(self.app.state()["git"]["waiting"], [])
        # a branch whose last change is old, and one that is new
        old = {"GIT_COMMITTER_DATE": "2020-01-01T12:00:00+0000", "GIT_AUTHOR_DATE": "2020-01-01T12:00:00+0000"}
        sh(["git", "checkout", "-q", "-b", "old-work"], self.sb.other)
        with open(os.path.join(self.sb.other, "old.md"), "w") as f:
            f.write("old\n")
        sh(["git", "add", "-A"], self.sb.other)
        sh(["git", "commit", "-q", "-m", "Old"], self.sb.other, env=old)
        sh(["git", "push", "-q", "-u", "origin", "HEAD"], self.sb.other)
        sh(["git", "checkout", "-q", "main"], self.sb.other)
        self.sb.other_commit("extra.md", "x\n", "Extra", branch="claude-work", new_branch=True)
        self.sb.other_commit("extra.md", "x\ny\n", "More", branch="claude-work")
        self.assertEqual(self.app.state()["git"]["waiting"], [])                  # not looked at GitHub yet
        st = self.act({"name": "get"})["state"]["git"]
        self.assertEqual([(w["name"], w["ahead"], w["author"], w["subject"]) for w in st["waiting"]],
                         [("claude-work", 2, "Other Person", "More"), ("old-work", 1, "Other Person", "Old")])
        self.assertEqual(st["waiting"][0]["sha"], sh(["git", "rev-parse", "claude-work"], self.sb.origin).strip())
        self.assertEqual(st["waiting"][1]["time"], 1577880000)
        self.assertLess(abs(st["waiting"][0]["time"] - time.time()), 600)
        self.assertIsNone(st["default_ahead"])                # on main itself there is nothing to compare
        # a branch of mine waits once it is on GitHub, not before
        self.assertTrue(self.act({"name": "newbranch", "branch": "mine"})["ok"])
        self.sb.write("notes.md", "first line\nmine\n")
        self.act({"name": "record", "paths": ["notes.md"], "message": "Mine"})
        self.assertEqual(sorted(w["name"] for w in self.app.state()["git"]["waiting"]), ["claude-work", "old-work"])
        st = self.act({"name": "send"})["state"]["git"]
        self.assertEqual(sorted(w["name"] for w in st["waiting"]), ["claude-work", "mine", "old-work"])
        self.assertEqual([w["author"] for w in st["waiting"] if w["name"] == "mine"], ["Larry Tester"])
        # merged into main on GitHub: it waits no longer
        sh(["git", "checkout", "-q", "main"], self.sb.other)
        sh(["git", "merge", "-q", "--no-ff", "-m", "Merge pull request #1", "claude-work"], self.sb.other)
        sh(["git", "push", "-q", "origin", "main"], self.sb.other)
        st = self.act({"name": "get"})["state"]["git"]
        self.assertEqual(sorted(w["name"] for w in st["waiting"]), ["mine", "old-work"])
        self.assertIn("claude-work", st["branches"]["remote"])              # still on GitHub, but it is in main now
        rp = self.app.report()
        self.assertIn("mine (1 change(s), last by Larry Tester)", rp)
        self.assertIn("Compared with main on GitHub: main has 3 change(s) that this branch lacks; this branch has 1 that main lacks", rp)

    def branch_and_main_both_move(self, their_path, their_text):
        """A branch of mine with one recorded change, sent; then main gets a change from the other side."""
        self.assertTrue(self.act({"name": "newbranch", "branch": "mine"})["ok"])
        self.sb.write("notes.md", "first line\nmine\n")
        self.assertTrue(self.act({"name": "record", "paths": ["notes.md"], "message": "Mine"})["ok"])
        self.assertTrue(self.act({"name": "send"})["ok"])
        self.sb.other_commit(their_path, their_text, "Theirs")

    def test_bring_main_into_my_branch(self):
        self.branch_and_main_both_move("other.md", "theirs\n")
        da = self.app.state()["git"]["default_ahead"]
        self.assertEqual((da["name"], da["count"], da["own"]), ("main", 0, 1))         # not looked at GitHub yet
        r = self.act({"name": "get"})
        self.assertEqual(r["summary"], "Nothing new on GitHub for this branch. main has 1 change(s) that this branch lacks: "
                                       "see \"On GitHub\" at the left.")
        st = r["state"]["git"]
        da = st["default_ahead"]
        self.assertEqual((st["behind"], da["count"], da["own"], [c["subject"] for c in da["commits"]]), (0, 1, 1, ["Theirs"]))
        head = sh(["git", "rev-parse", "HEAD"], self.sb.work)
        r = self.act({"name": "bringmain"})
        self.assertTrue(r["ok"], r["summary"])
        self.assertIn("Brought 1 change(s) from main into mine", r["summary"])
        self.assertIn("one more change of this branch", r["summary"])
        self.assertIn("until you press Send to GitHub", r["summary"])
        st = r["state"]["git"]
        self.assertEqual((st["situation"]["code"], st["files"], st["ahead"], st["default_ahead"]["count"]), ("ok", [], 2, 0))
        self.assertEqual(r["state"]["next"], "send")
        self.assertEqual((self.sb.read("other.md"), self.sb.read("notes.md")), ("theirs\n", "first line\nmine\n"))
        self.assertEqual(sh(["git", "log", "-1", "--format=%an|%s"], self.sb.work).strip(), "Larry Tester|Merge branch 'main' into mine")
        self.assertEqual(sh(["git", "rev-parse", "HEAD^1"], self.sb.work), head)         # the branch's own history is kept
        last = r["state"]["activity"][-1]
        self.assertEqual(last["label"], "Bring main into this branch")
        self.assertEqual([c["cmd"].split()[1] for c in last["commands"]], ["fetch", "merge"])
        self.assertTrue(last["commands"][1]["cmd"].endswith(" origin/main"))
        self.assertTrue(self.act({"name": "send"})["ok"])
        self.assertEqual(sh(["git", "rev-parse", "mine"], self.sb.origin), sh(["git", "rev-parse", "HEAD"], self.sb.work))
        r = self.act({"name": "bringmain"})
        self.assertTrue(r["ok"])
        self.assertIn("Nothing to bring", r["summary"])
        # on main itself there is nothing to bring main into
        self.assertTrue(self.act({"name": "switch", "branch": "main"})["ok"])
        r = self.act({"name": "bringmain"})
        self.assertFalse(r["ok"])
        self.assertIn("you are on main itself", r["summary"])

    def test_bring_main_into_a_branch_without_changes_of_its_own(self):
        self.assertTrue(self.act({"name": "newbranch", "branch": "idle"})["ok"])
        self.sb.other_commit("other.md", "theirs\n", "Theirs")
        r = self.act({"name": "bringmain"})
        self.assertTrue(r["ok"], r["summary"])
        self.assertIn("no changes of its own", r["summary"])
        self.assertEqual(sh(["git", "rev-parse", "HEAD"], self.sb.work), sh(["git", "rev-parse", "main"], self.sb.origin))
        self.assertEqual(sh(["git", "log", "-1", "--format=%s"], self.sb.work).strip(), "Theirs")      # nothing extra was recorded
        self.assertEqual(self.g.status()["branch"], "idle")

    def test_bring_main_is_withdrawn_when_both_changed_the_same_lines(self):
        self.branch_and_main_both_move("notes.md", "first line\ntheirs instead\n")
        head = sh(["git", "rev-parse", "HEAD"], self.sb.work)
        r = self.act({"name": "bringmain"})
        self.assertFalse(r["ok"])
        self.assertIn("main and this branch changed the same place in notes.md", r["summary"])
        self.assertIn("as it was before", r["summary"])
        self.assertIn("Copy report for Claude", r["summary"])
        # exactly as before: same change, same text, no half-finished operation
        self.assertEqual(sh(["git", "rev-parse", "HEAD"], self.sb.work), head)
        self.assertEqual(self.sb.read("notes.md"), "first line\nmine\n")
        st = r["state"]["git"]
        self.assertEqual((st["situation"]["code"], st["files"], st["default_ahead"]["count"]), ("ok", [], 1))
        cmds = [c["cmd"] for e in r["state"]["activity"] for c in e["commands"]]
        self.assertIn("git merge --abort", cmds)
        self.assertFalse(os.path.exists(os.path.join(self.g.git_dir(), "MERGE_HEAD")))

    def test_bring_main_refuses_what_it_cannot_do_safely(self):
        self.branch_and_main_both_move("other.md", "theirs\n")
        head = sh(["git", "rev-parse", "HEAD"], self.sb.work)
        # an edit that is not recorded
        self.sb.write("notes.md", "first line\nmine\nnot recorded\n")
        r = self.act({"name": "bringmain"})
        self.assertFalse(r["ok"])
        self.assertIn("not recorded yet (notes.md)", r["summary"])
        self.assertTrue(self.act({"name": "undo", "paths": ["notes.md"]})["ok"])
        # a new file of mine that has the name of a file main brings
        self.sb.write("other.md", "mine, new\n")
        r = self.act({"name": "bringmain"})
        self.assertFalse(r["ok"])
        self.assertIn("new and not recorded (other.md)", r["summary"])
        self.assertEqual(self.sb.read("other.md"), "mine, new\n")
        self.assertEqual((r["state"]["git"]["situation"]["code"], sh(["git", "rev-parse", "HEAD"], self.sb.work)), ("ok", head))
        os.unlink(os.path.join(self.sb.work, "other.md"))
        # GitHub has changes of this very branch that this Mac lacks
        self.sb.other_commit("third.md", "x\n", "Theirs, on my branch", branch="mine")
        r = self.act({"name": "bringmain"})
        self.assertFalse(r["ok"])
        self.assertIn("Press Get latest first", r["summary"])
        self.assertEqual(sh(["git", "rev-parse", "HEAD"], self.sb.work), head)
        self.assertTrue(self.act({"name": "get"})["ok"])
        r = self.act({"name": "bringmain"})
        self.assertTrue(r["ok"], r["summary"])
        self.assertEqual((self.sb.read("other.md"), self.sb.read("third.md")), ("theirs\n", "x\n"))

    def test_bring_main_needs_my_name_when_it_records(self):
        self.branch_and_main_both_move("other.md", "theirs\n")
        head = sh(["git", "rev-parse", "HEAD"], self.sb.work)
        sh(["git", "config", "--unset", "user.name"], self.sb.work)
        sh(["git", "config", "--unset", "user.email"], self.sb.work)
        empty = os.path.join(self.sb.home, "empty-gitconfig")
        open(empty, "w").close()
        old = {k: os.environ.get(k) for k in ("HOME", "XDG_CONFIG_HOME", "GIT_CONFIG_NOSYSTEM", "GIT_CONFIG_GLOBAL")}
        os.environ.update({"HOME": self.sb.home, "XDG_CONFIG_HOME": self.sb.home, "GIT_CONFIG_NOSYSTEM": "1",
                           "GIT_CONFIG_GLOBAL": empty})
        try:
            r = self.act({"name": "bringmain"})
            self.assertFalse(r["ok"])
            self.assertIn("user.name", r["summary"])
            self.assertEqual(sh(["git", "rev-parse", "HEAD"], self.sb.work), head)
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_branch_removed_on_github_has_nothing_to_bring(self):
        self.branch_and_main_both_move("other.md", "theirs\n")
        sh(["git", "branch", "-D", "mine"], self.sb.origin)
        r = self.act({"name": "bringmain"})
        self.assertFalse(r["ok"])
        self.assertIn("no longer on GitHub", r["summary"])


class VersionTests(unittest.TestCase):
    """The page shows which version runs, and says when a newer one has come to the Mac."""

    def setUp(self):
        self.sb = Sandbox(with_project=False)
        # A panel inside the project, as in the real one: the same version as the one running.
        self.sb.other_commit("panel/panel.py", self.program(panel.VERSION), "The panel")
        sh(["git", "pull", "-q"], self.sb.work)
        self.program_before = panel.PROGRAM
        panel.PROGRAM = os.path.join(self.sb.work, "panel", "panel.py")
        self.app = panel.App(self.sb.work)

    def tearDown(self):
        panel.PROGRAM = self.program_before
        self.app.shutdown()
        self.sb.close()

    @staticmethod
    def program(version):
        return '"""A stand-in for the panel\'s program."""\nimport os\n\nVERSION = "%s"\n' % version

    def test_comparing_versions(self):
        key = panel.version_key
        self.assertEqual(key("0.7 (26 December 2026)"), (0, 7))
        self.assertTrue(key("0.10 (1 March 2027)") > key("0.9 (1 February 2027)"))
        self.assertTrue(key("0.8.1") > key("0.8"))
        self.assertTrue(key("1.0") > key("0.12"))
        for bad in (None, "", "soon"):
            self.assertIsNone(key(bad))

    def test_the_same_version_on_the_disk(self):
        self.assertEqual(panel.version_on_disk(), panel.VERSION)
        st = self.app.state()
        self.assertEqual(st["panel"]["version"], panel.VERSION)
        self.assertIsNone(st["panel"]["newer"])
        self.assertNotIn("is on the disk", self.app.report())

    def test_get_latest_brings_a_newer_panel(self):
        self.sb.other_commit("panel/panel.py", self.program("9.1 (1 January 2027)"), "Panel 9.1")
        r = self.app.do_action({"name": "get"})
        self.assertTrue(r["ok"], r["summary"])
        self.assertEqual(r["summary"], "Brought 1 change(s) from GitHub to your Mac. A newer version of the panel (9.1) is on your Mac now. "
                                       "To use it, click Quit, then start the panel again.")
        self.assertTrue(r.get("stays"))
        self.assertEqual(r["state"]["panel"]["version"], panel.VERSION)          # the one running is what it was
        self.assertEqual(r["state"]["panel"]["newer"], "9.1 (1 January 2027)")
        self.assertIn("9.1", self.app.activity.recent(1)[0]["summary"])
        self.assertIn("a newer one, 9.1 (1 January 2027), is on the disk and not running", self.app.report())
        # said once, with the action that brought it; the state goes on saying it
        r = self.app.do_action({"name": "get"})
        self.assertIn("Nothing new", r["summary"])
        self.assertNotIn("newer version", r["summary"])
        self.assertFalse(r.get("stays"))
        self.assertEqual(r["state"]["panel"]["newer"], "9.1 (1 January 2027)")

    def test_an_older_panel_on_a_branch_is_no_news(self):
        self.sb.other_commit("panel/panel.py", self.program("0.3 (20 December 2026)"), "An old panel", branch="old-days", new_branch=True)
        r = self.app.do_action({"name": "get"})                      # the panel learns of the branch
        self.assertNotIn("newer version", r["summary"])
        r = self.app.do_action({"name": "switch", "branch": "old-days"})
        self.assertTrue(r["ok"], r["summary"])
        self.assertEqual(panel.version_on_disk(), "0.3 (20 December 2026)")
        self.assertNotIn("newer version", r["summary"])
        self.assertIsNone(r["state"]["panel"]["newer"])
        # back on main the panel on the disk is the one running again
        r = self.app.do_action({"name": "switch", "branch": "main"})
        self.assertTrue(r["ok"], r["summary"])
        self.assertNotIn("newer version", r["summary"])
        self.assertIsNone(r["state"]["panel"]["newer"])

    def test_a_newer_panel_on_a_branch(self):
        self.sb.other_commit("panel/panel.py", self.program("9.2 (2 January 2027)"), "A panel to try", branch="try-panel", new_branch=True)
        r = self.app.do_action({"name": "get"})                      # the panel learns of the branch; main itself has nothing new
        self.assertNotIn("newer version", r["summary"])
        self.assertIsNone(r["state"]["panel"]["newer"])
        r = self.app.do_action({"name": "switch", "branch": "try-panel"})
        self.assertTrue(r["ok"], r["summary"])
        self.assertTrue(r["summary"].endswith("A newer version of the panel (9.2) is on your Mac now. To use it, click Quit, then start the panel again."), r["summary"])
        self.assertEqual(r["state"]["panel"]["newer"], "9.2 (2 January 2027)")

    def test_a_program_file_that_cannot_be_read(self):
        os.remove(panel.PROGRAM)
        self.assertIsNone(panel.version_on_disk())
        self.assertIsNone(panel.newer_version())
        self.assertIsNone(self.app.state()["panel"]["newer"])
        with open(panel.PROGRAM, "w", encoding="utf-8") as f:
            f.write("nothing that names a version\n")
        self.assertIsNone(panel.version_on_disk())
        self.assertIsNone(self.app.state()["panel"]["newer"])

    def test_the_page_has_a_place_for_it(self):
        with open(os.path.join(panel.PAGE_DIR, "index.html"), encoding="utf-8") as f:
            page = f.read()
        self.assertIn('id="panelVersion"', page)
        self.assertIn('id="panelNewer"', page)



class PageTests(unittest.TestCase):
    """The page's frame and the page's program fit together."""

    def setUp(self):
        with open(os.path.join(PANEL_DIR, "page", "index.html"), encoding="utf-8") as f:
            self.html = f.read()
        with open(os.path.join(PANEL_DIR, "page", "app.js"), encoding="utf-8") as f:
            self.js = f.read()

    def test_every_place_the_program_reaches_for_exists(self):
        import re as _re
        made_by_the_program = {"mathlibPhase", "mathlibBar", "mathlibBtn", "stopped", "live", "dlgBranch", "dlgMessage",
                               "defaultAhead", "bringMain", "waitingHead"}
        for name in sorted(set(_re.findall(r'\$\("([A-Za-z]+)"\)', self.js))):
            if name not in made_by_the_program:
                self.assertIn('id="%s"' % name, self.html, name)

    def test_a_dialog_never_answers_with_a_bare_text(self):
        # Up to version 0.8 "Start a new branch" in the Branch menu answered with the name itself.  The box
        # takes a text for a complaint, showed the name under the field and stayed open.  (Found 28 December 2026.)
        self.assertNotIn("? input.value.trim() :", self.js)
        self.assertIn("branch: pick.name", self.js)

    def test_version_0_9_4_has_its_places(self):
        for word in ('data-act="review"', 'id="review"', 'id="reviewTitle"', 'id="reviewWhen"', 'id="reviewBody"', 'id="reviewCopyBtn"',
                     'id="reviewAgainBtn"', 'id="reviewBackBtn"'):
            self.assertIn(word, self.html)
        for word in ('doAction("review")', "function renderReview()", "function resultCard(", "S.review.text", 'review: "review"', "S.goneWas",
                     '"Now, as Lean reads it"', '"Before, as Lean read it"', "function reviewAge()"):
            self.assertIn(word, self.js)
        # Lean calls one of its kinds "constructor".  A table of the page that is looked up by kind must not
        # answer with what every object of a browser carries under that name.
        self.assertIn("Object.prototype.hasOwnProperty.call(table, k)", self.js)
        self.assertNotIn("MANY[k] ||", self.js)
        with open(os.path.join(PANEL_DIR, "page", "style.css"), "r", encoding="utf-8") as f:
            self.assertIn("main.reviewing > #left", f.read())

    def test_version_0_9_3_has_its_places(self):
        for word in ('id="newFileBtn"', 'id="logBtn"', 'id="aboutBox"', 'id="aboutTitle"', 'id="about"'):
            self.assertIn(word, self.html)
        for word in ('"/api/lean/about"', '"/api/newfile/plan?path="', '"/api/log/today"', 'doAction("newfile"', 'doAction("logtoday")',
                     "flowSignature(", "inComment(", "plan.caution"):
            self.assertIn(word, self.js)

    def test_what_lean_and_git_say_is_drawn_as_text(self):
        # Lean's descriptions come from the libraries a project uses, and are written in Markdown.  The page
        # draws them piece by piece as text.  It never hands a text to the browser to read as a page.
        import re as _re
        for way in (r"\.innerHTML\s*[+]?=[^=]", r"\.outerHTML\s*[+]?=[^=]", r"insertAdjacentHTML", r"document\.write", r"\beval\(", r"new Function\("):
            self.assertIsNone(_re.search(way, self.js), way)
        # a link in a description opens only an https address, and shows where it leads
        self.assertIn('if (m[2].indexOf("https://") === 0) parent.appendChild(el("a", { href: m[2], title: m[2], target: "_blank", rel: "noopener noreferrer"', self.js)

    def test_version_0_9_2_has_its_places(self):
        for word in ('gh.signed ? ", signed in" : ""', '"ghSign"', "gh.unsigned_why", "gh.idle"):
            self.assertIn(word, self.js)

    def test_version_0_9_1_has_its_places(self):
        self.assertIn('id="ghRead"', self.html)
        for word in ('q.push("shown=1")', 'q.push("back=" + S.back)', 'window.addEventListener("focus", cameBack)', "S.wentOut = true",
                     "renderGhRead", '"ghNote"'):
            self.assertIn(word, self.js)

    def test_version_0_9_has_its_places(self):
        self.assertIn('id="copyLineBtn"', self.html)
        self.assertIn("Copy this line for Claude", self.html)
        for word in ("bringMainFlow", "lineForClaude", "waitingRow", '"bringmain"'):
            self.assertIn(word, self.js)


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
        self.assertIn("Fetch Mathlib", r["summary"])
        self.assertEqual(r["state"]["activity"][-1]["commands"], [])      # nothing was run
        lib = os.path.join(self.sb.work, ".lake", "packages", "mathlib", ".lake", "build", "lib")
        # The program that fetches the files is compiled into the same folder first.  A fetch that
        # then downloads nothing (a firewall) leaves only that; Mathlib is not here for it.
        os.makedirs(os.path.join(lib, "lean", "Cache"))
        open(os.path.join(lib, "lean", "Cache", "Cli.olean"), "w").close()
        self.assertFalse(self.app.project_info()["mathlib_built"])
        self.assertTrue(self.app.lean._mathlib_missing())
        open(os.path.join(lib, "lean", "Mathlib.olean"), "w").close()
        self.assertTrue(self.app.project_info()["mathlib_built"])
        self.assertFalse(self.app.lean._mathlib_missing())
        # a fetch that was cut short leaves the panel's note behind: not counted as complete
        open(self.app._mathlib_marker(), "w").close()
        info = self.app.project_info()
        self.assertEqual((info["mathlib_built"], info["mathlib_partial"]), (False, True))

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


FAKE_LAKE = r"""#!/bin/sh
# Stand-in for lake in the panel's tests.  It prints what `lake exe cache get` prints
# (lines copied from real runs) and leaves the same folders behind.
if [ "$1 $2 $3" != "exe cache get" ]; then echo "stand-in lake: unexpected $*" >&2; exit 64; fi
lib=.lake/packages/mathlib/.lake/build/lib/lean
mkdir -p "$lib/Cache"; : > "$lib/Cache/Cli.olean"
if [ "$FAKE_FETCH" = "silent" ]; then
  # As when the files were downloaded on an earlier day: the program unpacks them, and what it
  # has to say arrives only at its end.
  sleep 0.3; mkdir -p "$lib/Mathlib"; sleep 2.5; : > "$lib/Mathlib.olean"
  echo "Decompressing 9031 already-cached file(s)"; echo "No files to download"
  echo "Decompressed 9031 already-cached file(s)"; echo "Completed successfully in 2800 ms!"; exit 0
fi
echo "info: mathlib: checking out revision '56a005855e'"
echo "[43/43] Built cache:exe (1.4s)"
echo "Current branch: HEAD"
echo "Using cache from origin: (some leanprover-community/mathlib4)"
echo "Attempting to download 9031 file(s) from leanprover-community/mathlib4 cache at https://cache.mathlib.org/mathlib4-master"
case "$FAKE_FETCH" in
  refused)
    printf 'Downloaded: 0 file(s) [attempted 1/9031 = 0%%], 1 download failed'
    echo "/x/932e03bb02a060c1.ltar.6737.part: Transfer failed (error code: 0) (curl exit code: 7): Failed to connect to cache.mathlib.org port 443 after 0 ms: Couldn't connect to server"
    echo "Decompressed 0 file(s)"; echo "9031 download(s) failed"; echo "Downloading 9031 files failed"; exit 1 ;;
  absent)
    echo "Warning: 9031 file(s) were not found in the cache."
    echo "This usually means that your local checkout of mathlib4 has diverged from upstream."
    echo "Decompressed 0 file(s)"; echo "No cache files to decompress"; exit 0 ;;
  partial)
    printf 'Downloaded: 8994 file(s) [attempted 9031/9031 = 100%%], 37 downloads failed\r'
    mkdir -p "$lib/Mathlib"; : > "$lib/Mathlib/Init.olean"
    echo "Decompressed 8994 file(s)"; echo "37 download(s) failed"; echo "Downloading 37 files failed"; exit 1 ;;
  hang)
    printf 'Downloaded: 51 file(s) [attempted 51/9031 = 0%%, 11832 KB/s]\r'
    mkdir -p "$lib/Mathlib"; : > "$lib/Mathlib/Init.olean"
    ( while :; do echo beat >> "$FAKE_BEAT"; sleep 0.1; done ) &
    wait; exit 1 ;;
esac
pause="${FAKE_PAUSE:-0.5}"
printf 'Downloaded: 51 file(s) [attempted 51/9031 = 0%%, 11832 KB/s]\r'
sleep "$pause"
printf 'Downloaded: 4000 file(s) [attempted 4000/9031 = 44%%, 386 KB/s]\r'
sleep "$pause"
printf 'Downloaded: 9031 file(s) [attempted 9031/9031 = 100%%, 359 KB/s]\n'
echo "Still decompressing downloaded files..."
sleep "$pause"
mkdir -p "$lib/Mathlib"; : > "$lib/Mathlib.olean"; : > "$lib/Mathlib/Init.olean"
echo "Decompressed 9031 file(s)"
echo "Already decompressed 9031 file(s)"
"""

FAKE_CURL = r"""#!/bin/sh
# Stand-in for curl in the panel's tests: Mathlib's server answers, or is refused.
if [ "$FAKE_CURL" = "refused" ]; then
  echo "curl: (7) Failed to connect to cache.mathlib.org port 443 after 2 ms: Couldn't connect to server" >&2; exit 7
fi
exit 0
"""


class NewFileTests(unittest.TestCase):
    """Version 0.9.3: the panel makes a file when it is asked to, and today's log."""

    def setUp(self):
        self.sb = Sandbox(with_project=True)
        self.app = panel.App(self.sb.work)
        self.day = time.strftime("%Y-%m-%d")

    def tearDown(self):
        self.app.shutdown()
        self.sb.close()

    def plan(self, path):
        return self.app.new_file_plan(path)

    def there(self, path):
        return os.path.exists(os.path.join(self.sb.work, *path.split("/")))

    def test_a_name_not_typed_to_its_end_is_no_mistake(self):
        for typed in ("", "   ", "Preview/", "blueprint/notes/", None):
            p = self.plan(typed)
            self.assertEqual((p["ok"], p["unfinished"]), (False, True), typed)
        self.assertIn("for example Preview/RightGroup.lean", self.plan("")["problem"])
        self.assertEqual(self.plan("Preview/")["problem"], "Now type the file's name after Preview/, ending in .lean, .md or .txt.")

    def test_names_that_are_refused_and_why(self):
        for typed, why in (
                ("/etc/x.md", "inside the project"), ("~/x.md", "inside the project"), ("C:x.md", "inside the project"),
                ("Preview\\X.lean", "inside the project"), ("//x.md", "inside the project"),
                ("../x.md", "No part of the place"), ("Preview/../x.md", "No part of the place"), (".github/x.md", "No part of the place"),
                ("Preview//X.lean", "No part of the place"), ("Preview/ X.lean", "No part of the place"), ("a/b./c.md", "No part of the place"),
                ("Preview/.hidden.md", "No part of the place"),
                ("a/a/a/a/a/a/a/a/x.md", "too long"), ("x" * 198 + ".md", "too long"),
                ("Preview/RightGroup", "End the name with .lean, .md or .txt"), ("Preview/x.py", "End the name with"),
                ("Preview/RightGroup.LEAN", "Write the ending in small letters: .lean."), ("notes.Md", "small letters: .md."),
                ("panel/x.md", "holds the panel itself"), ("Panel/tests/x.md", "holds the panel itself"),
                ("Preview/right group.lean", "For a Lean file"), ("Preview/2nd.lean", "For a Lean file"), ("Preview/Right-Group.lean", "For a Lean file"),
                ("Preview/Right.Group.lean", "For a Lean file"), ("my notes/X.lean", "For a Lean file"), ("Preview/Größe.lean", "For a Lean file"),
                ("notes/über.md", "Use only letters, digits"), ("notes/a*b.md", "Use only letters, digits"), ("notes/-x.md", "Use only letters, digits"),
                ("Preview/LeftGroup.lean", "Preview/LeftGroup.lean is already there."), ("Preview/leftgroup.lean", "Preview/LeftGroup.lean is already there."),
                ("preview/RightGroup.lean", "The folder preview is spelled Preview here. Type it the same way."),
                ("LOG/x.md", "The folder LOG is spelled log here."), ("Preview.lean/x.md", "Preview.lean is a file, not a folder."),
                ("lakefile.toml/x.md", "lakefile.toml is a file, not a folder."), ("log/2026-12-14-LARRY.md", "log/2026-12-14-larry.md is already there.")):
            p = self.plan(typed)
            self.assertEqual((p["ok"], p["unfinished"]), (False, False), typed)
            self.assertIn(why, p["problem"], typed)
        # nothing was made by asking
        self.assertEqual(sh(["git", "status", "--porcelain"], self.sb.work), "")

    def test_names_that_are_taken(self):
        for typed, lean, imports, note in (
                ("Preview/RightGroup.lean", True, {"file": "Preview.lean", "line": "import Preview.RightGroup"}, None),
                ("  Preview/RightGroup.lean ", True, {"file": "Preview.lean", "line": "import Preview.RightGroup"}, None),
                ("Preview/Sub/Deep_er'.lean", True, {"file": "Preview.lean", "line": "import Preview.Sub.Deep_er'"}, None),
                ("Other/First.lean", True, None, "No file Other.lean is here to import the new file."),
                ("Top.lean", True, None, "only if the project's settings name it or another file imports it"),
                ("README.md", False, None, None), ("blueprint/my notes 2.md", False, None, None), ("log/extra.txt", False, None, None)):
            p = self.plan(typed)
            self.assertTrue(p["ok"], (typed, p["problem"]))
            self.assertEqual((p["path"], p["lean"], p["imports"], p["caution"]), (typed.strip(), lean, imports, None), typed)
            if note:
                self.assertIn(note, p["note"], typed)
            else:
                self.assertIsNone(p["note"], typed)

    def test_a_place_that_git_leaves_alone(self):
        self.sb.write(".gitignore", self.sb.read(".gitignore") + "scratch/\n*.tmp.md\n")
        for typed in ("scratch/x.md", "scratch/deep/X.lean", "notes/a.tmp.md"):
            p = self.plan(typed)
            self.assertFalse(p["ok"], typed)
            self.assertIn("could never record the file", p["problem"])
        self.assertTrue(self.plan("notes/a.md")["ok"])

    @unittest.skipUnless(os.name == "posix", "needs a link to a folder")
    def test_a_folder_that_leads_out_of_the_project(self):
        os.symlink(self.sb.home, os.path.join(self.sb.work, "out"))
        p = self.plan("out/x.md")
        self.assertEqual((p["ok"], p["problem"]), (False, "The folder out lies outside the project."))
        r = self.app.do_action({"name": "newfile", "path": "out/x.md"})
        self.assertFalse(r["ok"])
        self.assertEqual(os.listdir(self.sb.home), [])

    def test_a_lean_file_and_the_line_that_imports_it(self):
        r = self.app.do_action({"name": "newfile", "path": "Preview/RightGroup.lean"})
        self.assertTrue(r["ok"], r["summary"])
        self.assertEqual(r["summary"], 'Made the new file Preview/RightGroup.lean. Added the line "import Preview.RightGroup" to Preview.lean, '
                         "so that the check of the whole project and GitHub's rebuild read the new file. "
                         "Both are on your Mac only, until you record and send them.")
        self.assertEqual((r["open"], r["files_changed"], r["stays"]), ("Preview/RightGroup.lean", True, False))
        self.assertEqual(self.sb.read("Preview/RightGroup.lean"), "")
        self.assertEqual(self.sb.read("Preview.lean"), "import Preview.LeftGroup\nimport Preview.RightGroup\n")
        self.assertEqual(r["state"]["git"]["files"], [{"path": "Preview.lean", "kind": "edited"}, {"path": "Preview/RightGroup.lean", "kind": "new"}])
        # the action is in the list of what was done, and it ran no command
        last = r["state"]["activity"][-1]
        self.assertEqual((last["label"], last["ok"], last["commands"]), ("New file", True, []))
        # the new file can be opened and saved like any other
        self.assertIn("Preview/RightGroup.lean", [f["path"] for f in self.app.files(fresh=True)])
        f = self.app.read_file("Preview/RightGroup.lean")
        self.assertEqual((f["text"], f["lean"], f["editable"]), ("", True, True))
        self.assertTrue(self.app.save_file("Preview/RightGroup.lean", "namespace Preview\nend Preview\n", f["sha"], f["eol"], False)["ok"])
        # a second time: nothing is made and nothing is added
        r = self.app.do_action({"name": "newfile", "path": "Preview/RightGroup.lean"})
        self.assertEqual((r["ok"], r["summary"]), (False, "No file was made. Preview/RightGroup.lean is already there."))
        self.assertEqual(self.sb.read("Preview/RightGroup.lean"), "namespace Preview\nend Preview\n")
        self.assertEqual(self.sb.read("Preview.lean"), "import Preview.LeftGroup\nimport Preview.RightGroup\n")
        # Record takes the two together
        r = self.app.do_action({"name": "record", "paths": ["Preview.lean", "Preview/RightGroup.lean"], "message": "A file for right groups",
                                "new_branch": "right-groups"})
        self.assertTrue(r["ok"], r["summary"])
        self.assertEqual(sorted(sh(["git", "show", "--name-only", "--format=", "HEAD"], self.sb.work).split()), ["Preview.lean", "Preview/RightGroup.lean"])

    def test_without_the_import_and_where_none_is_needed(self):
        r = self.app.do_action({"name": "newfile", "path": "Preview/Third.lean", "add_import": False})
        self.assertTrue(r["ok"], r["summary"])
        self.assertIn("No file imports it yet, as you chose.", r["summary"])
        self.assertIn("It is on your Mac only", r["summary"])
        self.assertEqual(self.sb.read("Preview.lean"), "import Preview.LeftGroup\n")
        # the line is there already
        self.sb.write("Preview.lean", "import Preview.LeftGroup\n  import Preview.Fourth  \n")
        self.assertEqual(self.plan("Preview/Fourth.lean")["note"], "Preview.lean already has the line that imports it.")
        r = self.app.do_action({"name": "newfile", "path": "Preview/Fourth.lean"})
        self.assertTrue(r["ok"], r["summary"])
        self.assertIn("Preview.lean already has the line that imports it.", r["summary"])
        self.assertEqual(self.sb.read("Preview.lean"), "import Preview.LeftGroup\n  import Preview.Fourth  \n")
        # a line that only looks like it, in a longer name, does not count
        self.assertEqual(self.plan("Preview/Four.lean")["imports"], {"file": "Preview.lean", "line": "import Preview.Four"})
        # a folder without a main file, and folders that are not there yet
        r = self.app.do_action({"name": "newfile", "path": "Other/Deep/First.lean"})
        self.assertTrue(r["ok"], r["summary"])
        self.assertIn("No file Other.lean is here to import the new file.", r["summary"])
        self.assertTrue(self.there("Other/Deep/First.lean"))
        # a text file
        r = self.app.do_action({"name": "newfile", "path": "blueprint/notes/overview.md"})
        self.assertEqual(r["summary"], "Made the new file blueprint/notes/overview.md. It is on your Mac only, until you record and send it.")
        self.assertEqual(self.sb.read("blueprint/notes/overview.md"), "")

    def test_where_the_import_line_goes(self):
        w = panel.App._with_import
        self.assertEqual(w("import A\n", "import B"), "import A\nimport B\n")
        self.assertEqual(w("import A", "import B"), "import A\nimport B\n")
        self.assertEqual(w("", "import B"), "import B\n")
        self.assertEqual(w("theorem t : True := trivial\n", "import B"), "import B\ntheorem t : True := trivial\n")
        self.assertEqual(w("import A\nimport C\n\nnamespace X\nend X\n", "import B"), "import A\nimport C\nimport B\n\nnamespace X\nend X\n")
        # a comment before the imports stays before them; an import inside a comment is no import
        self.assertEqual(w("/- The main file. -/\nimport A\n\n-- import Old\ndef x := 1\n", "import B"),
                         "/- The main file. -/\nimport A\nimport B\n\n-- import Old\ndef x := 1\n")
        self.assertEqual(w("/-\nimport Old\n-/\nimport A\n/- import Older -/\n", "import B"), "/-\nimport Old\n-/\nimport A\nimport B\n/- import Older -/\n")
        self.assertEqual(w("/- a /- nested -/ import No -/\n", "import B"), "import B\n/- a /- nested -/ import No -/\n")
        # the line ends of the file are kept
        self.assertEqual(w("import A\r\nimport C\r\n", "import B"), "import A\r\nimport C\r\nimport B\r\n")

    def test_nothing_is_ever_written_over(self):
        with self.assertRaises(FileExistsError):
            self.app._make("Preview.lean", "gone")
        self.assertEqual(self.sb.read("Preview.lean"), "import Preview.LeftGroup\n")
        # a file that appears between the look and the making is left as it is, and no import is added
        real = self.app.new_file_plan

        def late(path):
            p = real(path)
            self.sb.write("Preview/Late.lean", "-- made by another program\n")
            return p
        self.app.new_file_plan = late
        r = self.app.do_action({"name": "newfile", "path": "Preview/Late.lean"})
        self.assertFalse(r["ok"])
        self.assertTrue(r["summary"].startswith("No file was made"), r["summary"])
        self.assertEqual(self.sb.read("Preview/Late.lean"), "-- made by another program\n")
        self.assertEqual(self.sb.read("Preview.lean"), "import Preview.LeftGroup\n")

    def test_no_file_is_made_while_git_is_in_a_state_the_panel_does_not_handle(self):
        sh(["git", "checkout", "-q", "--detach"], self.sb.work)
        for body in ({"name": "newfile", "path": "Preview/X.lean"}, {"name": "logtoday"}):
            r = self.app.do_action(body)
            self.assertFalse(r["ok"], body)
            self.assertIn("not on any branch", r["summary"])
        self.assertFalse(self.there("Preview/X.lean"))
        self.assertEqual(sh(["git", "status", "--porcelain"], self.sb.work), "")

    def test_todays_log(self):
        name = "log/%s-larry.md" % self.day
        p = self.app.log_today_plan()
        self.assertEqual(p, {"path": name, "exists": False, "problem": None, "day": self.day, "who": "Larry"})
        r = self.app.do_action({"name": "logtoday"})
        self.assertTrue(r["ok"], r["summary"])
        self.assertEqual(r["summary"], "Made today's log, %s. It is on your Mac only, until you record and send it." % name)
        self.assertEqual((r["open"], r["at_end"], r["files_changed"]), (name, True, True))
        self.assertEqual(self.sb.read(name), "# %s, Larry\n\n" % self.day)
        self.assertEqual(r["state"]["activity"][-1]["label"], "Today's log")
        # asked again, it is the same file, and nothing in it is touched
        self.sb.write(name, "# %s, Larry\n\nA first paragraph.\n" % self.day)
        self.assertEqual(self.app.log_today_plan()["exists"], True)
        r = self.app.do_action({"name": "logtoday"})
        self.assertEqual((r["ok"], r["summary"], r["open"]), (True, "Today's log is %s." % name, name))
        self.assertNotIn("files_changed", r)
        self.assertEqual(self.sb.read(name), "# %s, Larry\n\nA first paragraph.\n" % self.day)
        # a log written with other capitals is the same log on a Mac
        os.rename(os.path.join(self.sb.work, name), os.path.join(self.sb.work, "log", "%s-Larry.md.tmp" % self.day))
        os.rename(os.path.join(self.sb.work, "log", "%s-Larry.md.tmp" % self.day), os.path.join(self.sb.work, "log", "%s-Larry.md" % self.day))
        p = self.app.log_today_plan()
        self.assertEqual((p["path"], p["exists"]), ("log/%s-Larry.md" % self.day, True))

    def test_the_name_of_the_log_is_in_plain_letters(self):
        for person, tail, who in (("José María Pérez", "-jose", "José"), ("O'Brien", "-o-brien", "O'Brien"), ("  Émile  Borel", "-emile", "Émile"),
                                  ("李 雷", "", "李"), ("Pat Example", "-pat", "Pat")):
            sh(["git", "config", "user.name", person], self.sb.work)
            self.app.git.identity(refresh=True)
            p = self.app.log_today_plan()
            self.assertEqual((p["path"], p["who"], p["problem"]), ("log/%s%s.md" % (self.day, tail), who, None), person)
        sh(["git", "config", "user.name", "José María Pérez"], self.sb.work)
        self.app.git.identity(refresh=True)
        r = self.app.do_action({"name": "logtoday"})
        self.assertTrue(r["ok"], r["summary"])
        self.assertEqual(self.sb.read("log/%s-jose.md" % self.day), "# %s, José\n\n" % self.day)

    def test_no_log_folder_yet(self):
        shutil.rmtree(os.path.join(self.sb.work, "log"))
        r = self.app.do_action({"name": "logtoday"})
        self.assertTrue(r["ok"], r["summary"])
        self.assertTrue(self.there("log/%s-larry.md" % self.day))

    def test_one_name_in_two_branches(self):
        name = "log/%s-larry.md" % self.day
        self.assertEqual(self.app.git.elsewhere(name), [])
        # someone, or Claude in a session, has sent today's log in a branch of its own
        self.sb.other_commit(name, "# %s, Larry: a session\n" % self.day, "The log of a session", branch="side", new_branch=True)
        self.assertEqual(self.app.git.elsewhere(name), [])                       # this Mac has not looked yet
        sh(["git", "fetch", "-q", "origin"], self.sb.work)
        self.assertEqual(self.app.git.elsewhere(name), [{"name": "side", "here": False}])
        self.assertEqual(self.app.git.elsewhere("log/another.md"), [])
        p = self.app.log_today_plan()
        self.assertEqual((p["path"], p["exists"]), (name, False))
        self.assertEqual(p["problem"], "Today's log, %s, is already in the branch side, and this branch does not have that branch's changes yet. "
                         "A second file of the same name would clash with it when both branches go into main. "
                         "To add to that log, open the branch side from the Branch menu." % name)
        r = self.app.do_action({"name": "logtoday"})
        self.assertFalse(r["ok"])
        self.assertTrue(r["summary"].startswith("No log file was made. Today's log, %s, is already in the branch side" % name), r["summary"])
        self.assertFalse(self.there(name))
        # in that branch it is simply today's log
        sh(["git", "checkout", "-q", "side"], self.sb.work)
        self.assertEqual(self.app.log_today_plan()["exists"], True)
        sh(["git", "checkout", "-q", "main"], self.sb.work)
        self.assertEqual(self.app.git.elsewhere(name), [{"name": "side", "here": False}])      # on this Mac and on GitHub: named once
        # New file … leaves the choice to the person, and says what would follow
        p = self.plan(name)
        self.assertTrue(p["ok"])
        self.assertEqual(p["caution"], "Take care: the branch side already holds a file of this name, and this branch does not have that "
                         "branch's changes yet. Two files of one name, made apart, clash when both branches go into main.")
        self.assertIsNone(self.plan("log/another.md")["caution"])
        r = self.app.do_action({"name": "newfile", "path": name})
        self.assertTrue(r["ok"], r["summary"])
        self.assertTrue(r["summary"].endswith(p["caution"]), r["summary"])
        self.assertTrue(r["stays"])

    def test_the_same_branch_is_ahead_on_github(self):
        name = "log/%s-larry.md" % self.day
        self.sb.other_commit(name, "# %s, Larry: a session\n" % self.day, "The log of a session", branch="main")
        self.sb.other_commit("Preview/New.lean", "-- new\n", "A new file", branch="main")
        sh(["git", "fetch", "-q", "origin"], self.sb.work)
        self.assertEqual(self.app.git.elsewhere(name), [{"name": "main", "here": True}])
        p = self.app.log_today_plan()
        self.assertEqual(p["problem"], "Today's log, %s, is already on GitHub in this branch. Click Get latest to bring it to your Mac, "
                         "then click Today's log again." % name)
        self.assertFalse(self.app.do_action({"name": "logtoday"})["ok"])
        self.assertIn("on GitHub this branch already holds a file of this name. Click Get latest first", self.plan("Preview/New.lean")["caution"])
        r = self.app.do_action({"name": "get"})
        self.assertTrue(r["ok"], r["summary"])
        self.assertEqual(self.app.git.elsewhere(name), [])
        p = self.app.log_today_plan()
        self.assertEqual((p["exists"], p["problem"]), (True, None))
        self.assertEqual(self.plan("Preview/New.lean")["problem"], "Preview/New.lean is already there.")

    def test_a_branch_that_is_already_in_this_one_is_no_clash(self):
        # a file that was recorded in a branch, came into main, and was then taken out again
        sh(["git", "checkout", "-q", "-b", "mine"], self.sb.work)
        self.sb.write("notes.md", "a note\n")
        sh(["git", "add", "-A"], self.sb.work)
        sh(["git", "commit", "-q", "-m", "A note"], self.sb.work)
        sh(["git", "checkout", "-q", "main"], self.sb.work)
        self.assertEqual(self.app.git.elsewhere("notes.md"), [{"name": "mine", "here": False}])
        self.assertEqual(self.app.git.elsewhere("Preview/LeftGroup.lean"), [{"name": "mine", "here": False}])
        sh(["git", "merge", "-q", "--no-ff", "-m", "Merge mine", "mine"], self.sb.work)
        sh(["git", "rm", "-q", "notes.md"], self.sb.work)
        sh(["git", "commit", "-q", "-m", "Take the note out"], self.sb.work)
        self.assertEqual(self.app.git.elsewhere("notes.md"), [])
        self.assertIsNone(self.plan("notes.md")["caution"])


def const(name, kind="theorem", rng=None, own=None, **more):
    """One line of Lean's listing as the panel keeps it, for made-up projects."""
    c = {"name": name, "user": name, "private": False, "module": "Demo", "kind": kind, "safety": "", "proj": False, "internal": False,
         "own": own or (kind + ":t-" + name + (":v-" + name if kind in panel.DEF_LIKE else "")), "tu": [], "vu": [], "pu": [],
         "sorry": False, "ctors": [], "sig": name + " : True", "doc": "", "axioms": [], "range": rng}
    c.update(more)
    return c


DEMO = """namespace Demo

/-- A thing with a point. -/
structure Thing where
  /-- the point -/
  pt : Nat

infixl:65 " ⋆ " => Nat.add

/-- Twice. -/
def twice (n : Nat) : Nat := n ⋆ n

/-- Twice two is four. -/
theorem twice_two :
    twice 2 = 4 := by
  rfl

theorem later : twice 3 = 6 := sorry

theorem last : twice 3 = 6 := later

end Demo
""".split("\n")


def demo_listing():
    """What Lean would say of DEMO: a structure with its field, a notation, a definition, three theorems."""
    cs = [
        const("Demo.Thing", "structure", [3, 0, 6, 10, 4, 10, 4, 15], ctors=["Demo.Thing.mk"], sig="Demo.Thing : Type", doc="A thing with a point."),
        const("Demo.Thing.mk", "constructor", [4, 10, 4, 15, 4, 10, 4, 15], tu=["Demo.Thing"]),
        const("Demo.Thing.rec", "recursor", [3, 0, 6, 10, 4, 10, 4, 15], tu=["Demo.Thing"]),
        const("Demo.Thing.casesOn", "definition", [3, 0, 6, 10, 4, 10, 4, 15], internal=True, tu=["Demo.Thing"], vu=["Demo.Thing.rec"]),
        const("Demo.Thing.ctorIdx", "definition", None, tu=["Demo.Thing"]),
        const("Demo.Thing.pt", "definition", [6, 2, 6, 4, 6, 2, 6, 4], proj=True, tu=["Demo.Thing"], vu=["Demo.Thing"], sig="Demo.Thing.pt (self : Thing) : Nat", doc="the point"),
        const("Demo.term_⋆_", "definition", [8, 0, 8, 28, 8, 0, 8, 28]),
        const("Demo._aux_Demo___macroRules_Demo_term_⋆__1", "definition", [8, 0, 8, 28, 8, 0, 8, 28], internal=True),
        const("Demo.twice", "definition", [10, 0, 11, 33, 11, 4, 11, 9], sig="Demo.twice (n : Nat) : Nat", doc="Twice."),
        const("Demo.twice_two", "theorem", [13, 0, 16, 5, 14, 8, 14, 17], tu=["Demo.twice"], sig="Demo.twice_two : twice 2 = 4", doc="Twice two is four."),
        const("Demo.later", "theorem", [18, 0, 18, 37, 18, 8, 18, 13], tu=["Demo.twice"], sorry=True, axioms=["sorryAx"], sig="Demo.later : twice 3 = 6"),
        const("Demo.last", "theorem", [20, 0, 20, 36, 20, 8, 20, 12], tu=["Demo.twice"], pu=["Demo.later"], axioms=["sorryAx"], sig="Demo.last : twice 3 = 6"),
    ]
    listing = {"format": panel.REVIEW_FORMAT, "lean": "4.0.0", "read": ["Demo"], "files": {"Demo": "Demo.lean"},
               "consts": {c["name"]: c for c in cs}, "failed": []}
    listing["results"] = panel.Review.shape(listing, lambda path: DEMO)
    return listing


class MadeUpReview(panel.Review):
    """A review whose files and changed places are given, so that the comparison can be tried without Git and Lean."""

    def __init__(self, files, hunks, texts=None, old=None):
        self.files_, self.hunks_, self.texts_, self.old_ = files, hunks, texts or {}, old or {}

    def changed_files(self, st, base_sha):
        return collections.OrderedDict(self.files_)

    def hunks_of(self, base_sha, path, kind):
        return self.hunks_.get(path, [])

    def text_of(self, path):
        return self.texts_.get(path, DEMO)

    def old_text_of(self, sha, path):
        return self.old_.get(path, DEMO)


class ReviewTextTests(unittest.TestCase):
    """Version 0.9.4: the parts of the review that need neither Lean nor a browser."""

    def test_reading_a_lakefile(self):
        t = panel.toml_tables('name = "x" # the name\nversion = "0.1.0"\ndefaultTargets = [\n  "A",\n  "B"\n]\n\n[leanOptions]\npp.unicode.fun = true\n'
                              '[[require]]\nname = "mathlib"\nscope = "leanprover-community"\n\n[[lean_lib]]\nname = "A"\nsrcDir = \'src\'\nroots = ["A", "A2"]\n'
                              '[[lean_exe]]\nname = "m"\nroot = "Main"\n')
        self.assertEqual(t[0], ("", {"name": "x", "version": "0.1.0", "defaultTargets": ["A", "B"]}))
        self.assertEqual(t[3], ("lean_lib", {"name": "A", "srcDir": "src", "roots": ["A", "A2"]}))
        d = tempfile.mkdtemp(prefix="panel-test-")
        try:
            lay = lambda: panel.lake_layout(d)
            self.assertEqual(lay(), {"libs": [], "found": False})
            with open(os.path.join(d, "lakefile.toml"), "w", encoding="utf-8") as f:
                f.write('name = "P"\ndefaultTargets = ["Preview"]\n\n[[lean_lib]]\nname = "Preview"\n\n[[lean_lib]]\nname = "Extra"\nsrcDir = "./more/"\nroots = ["Extra", "Tools"]\n')
            self.assertEqual(lay()["libs"], [{"name": "Preview", "roots": ["Preview"], "src": "", "default": True},
                                             {"name": "Extra", "roots": ["Extra", "Tools"], "src": "more", "default": False}])
            # a program has one root file: the one named by `root`, else one named as the program
            with open(os.path.join(d, "lakefile.toml"), "a", encoding="utf-8") as f:
                f.write('\n[[lean_exe]]\nname = "run"\nroot = "Main"\n\n[[lean_exe]]\nname = "Preview"\n')
            self.assertEqual(lay()["libs"][2:], [{"name": "run", "roots": ["Main"], "src": "", "default": False},
                                                 {"name": "Preview", "roots": ["Preview"], "src": "", "default": True}])
            os.unlink(os.path.join(d, "lakefile.toml"))
            with open(os.path.join(d, "lakefile.lean"), "w", encoding="utf-8") as f:
                f.write('import Lake\nopen Lake DSL\n\npackage «p» where\n  srcDir := "lean"\n\n-- lean_lib Commented\n@[default_target]\nlean_lib «My Lib» where\n'
                        '  roots := #[`A, `B.C]\n\nlean_lib Other where\n  srcDir := "o"\n\nlean_exe run where\n  root := `Main\n')
            self.assertEqual(lay()["libs"], [{"name": "My Lib", "roots": ["A", "B.C"], "src": "lean", "default": True},
                                             {"name": "Other", "roots": ["Other"], "src": "lean/o", "default": False},
                                             {"name": "run", "roots": ["Main"], "src": "lean", "default": False}])
        finally:
            shutil.rmtree(d)

    def test_the_lean_files_of_a_project(self):
        sb = Sandbox(with_project=True)
        app = panel.App(sb.work)
        try:
            m = panel.Review(app).modules()
            self.assertEqual(m, {"files": {"Preview": "Preview.lean", "Preview.LeftGroup": "Preview/LeftGroup.lean"}, "roots": ["Preview"]})
            # a file that nobody imports is a file of the project all the same; the panel's own folder is not
            os.makedirs(os.path.join(sb.work, "Other"))
            sb.write("Other/First.lean", "theorem t : True := trivial\n")
            sb.write("lakefile.lean", "-- not a module\n")
            m = panel.Review(app).modules()
            self.assertEqual(m["files"].get("Other.First"), "Other/First.lean")
            self.assertNotIn("lakefile", m["files"])
            self.assertEqual(m["roots"], ["Preview"])
            self.assertFalse(any(p.startswith("panel/") for p in m["files"].values()))
            # with no settings to read, the files at the top are where the check begins
            os.unlink(os.path.join(sb.work, "lakefile.toml"))
            os.unlink(os.path.join(sb.work, "lakefile.lean"))
            self.assertEqual(panel.Review(app).modules()["roots"], ["Preview"])
        finally:
            app.shutdown()
            sb.close()
        self.assertEqual(panel.lean_module_text("Preview.LeftGroup"), "Preview.LeftGroup")
        self.assertEqual(panel.lean_module_text("My Lib.A-1.B'"), "«My Lib».«A-1».B'")

    def test_changed_places(self):
        d = ("diff --git a/x.lean b/x.lean\nindex 1..2 100644\n--- a/x.lean\n+++ b/x.lean\n@@ -3 +3,2 @@ theorem t\n-old\n+new1\n+new2\n"
             "@@ -10,2 +10,0 @@\n-a\n-b\n@@ -20,0 +19 @@\n+ins\n\\ No newline at end of file\n")
        self.assertEqual(panel.parse_hunks(d), [
            {"old": 3, "old_n": 1, "new": 3, "new_n": 2, "minus": ["old"], "plus": ["new1", "new2"]},
            {"old": 10, "old_n": 2, "new": 10, "new_n": 0, "minus": ["a", "b"], "plus": []},
            {"old": 20, "old_n": 0, "new": 19, "new_n": 1, "minus": [], "plus": ["ins"]}])
        self.assertEqual(panel.parse_hunks(""), [])
        # a line of the file that itself begins with --- or +++ is a line of the file
        self.assertEqual(panel.parse_hunks("@@ -1 +1 @@\n--- a rule\n+++ another\n")[0]["minus"], [])

    def test_where_a_statement_ends(self):
        e = panel.statement_end
        t = ["theorem foo (h : a = b := by simp) {s : Set (α × β)} -- := no", "    /- := -/ (x : \"a := b\") :", "    ∀ n, P n", "  | 0 => trivial", "  | n+1 => sorry"]
        self.assertEqual(e(t, 0, 8, 4), (3, 2))                       # the first line that begins with |
        self.assertEqual(e(["theorem t (x : Nat) :", "    x = x := by", "  rfl"], 0, 8, 2), (1, 10))
        self.assertEqual(e(["class Op (G : Type u) where", "  op : G → G → G"], 0, 6, 1), (0, 22))
        self.assertEqual(e(["def f : Nat :=", "  1"], 0, 4, 1), (0, 12))
        self.assertEqual(e(["theorem t : somewhere = elsewhere := rfl"], 0, 8, 0), (0, 34))    # `where` inside a word is no end
        self.assertIsNone(e(["axiom a : True"], 0, 6, 0))
        self.assertIsNone(e(["theorem t /- := -/ : (a := b)"], 0, 8, 0))

    def test_a_statement_set_line_by_line(self):
        f = panel.flow_signature
        self.assertEqual(f("Preview.idempotent_eq_e.{u} {G : Type u} [Op G] (assoc : ∀ (a b c : G), a ⊗ b ⊗ c = a ⊗ (b ⊗ c)) (e : G) (hx : x ⊗ x = x) : x = e"),
                         ["Preview.idempotent_eq_e.{u}", "    {G : Type u}", "    [Op G]", "    (assoc : ∀ (a b c : G), a ⊗ b ⊗ c = a ⊗ (b ⊗ c))", "    (e : G)",
                          "    (hx : x ⊗ x = x) :", "    x = e"])
        long = "foo.{u_1, u_2} {α : Type u_1} ⦃β : Type u_2⦄ (f : α → β) (h : ∀ x : α, f x = f x) :\n  Function.Injective f → ⟨f, h⟩ = ⟨f, h⟩"
        self.assertEqual(f(long), ["foo.{u_1, u_2}", "    {α : Type u_1}", "    ⦃β : Type u_2⦄", "    (f : α → β)", "    (h : ∀ x : α, f x = f x) :",
                                   "    Function.Injective f → ⟨f, h⟩ = ⟨f, h⟩"])
        for short in ("Nat.succ (n : ℕ) : ℕ", "G", "Nat.zero_lt_one : 0 < 1", "h : a = b"):
            self.assertEqual(f(short), [short])
        # nothing but the breaks changes
        self.assertEqual(" ".join(x.strip() for x in f(long)), " ".join(long.split()))

    def test_results_from_leans_lines(self):
        listing = demo_listing()
        got = [(r["kind"], r["name"], r["line"], r["start"], r["end"], r["status"]) for r in listing["results"]]
        self.assertEqual(got, [("structure", "Demo.Thing", 4, 3, 6, "proved"), ("field", "Demo.Thing.pt", 6, 6, 6, "proved"),
                               ("notation", None, 8, 8, 8, "notation"), ("definition", "Demo.twice", 11, 10, 11, "proved"),
                               ("theorem", "Demo.twice_two", 14, 13, 16, "proved"), ("theorem", "Demo.later", 18, 18, 18, "open"),
                               ("theorem", "Demo.last", 20, 20, 20, "rests")])
        by = {r["name"] or "notation": r for r in listing["results"]}
        # what Lean makes beside a structure stays with it, and its own constructor is not shown apart
        self.assertEqual(by["Demo.Thing"]["consts"], ["Demo.Thing", "Demo.Thing.casesOn", "Demo.Thing.mk", "Demo.Thing.rec"])
        self.assertEqual(by["Demo.Thing"]["also"], [])
        self.assertEqual(listing["owner"]["Demo.Thing.ctorIdx"], "Demo.Thing")          # no place in the file: by its name
        self.assertEqual(listing["owner"]["Demo.Thing.rec"], "Demo.Thing")
        # a notation is shown as it is written
        self.assertEqual((by["notation"]["id"], by["notation"]["sig"], by["notation"]["kw"]),
                         ('notation infixl:65 " ⋆ " => Nat.add', 'infixl:65 " ⋆ " => Nat.add', "infixl"))
        self.assertEqual(by["Demo.twice"]["kw"], "def")
        # the states, in the words of the list of results
        words = panel.Review.state_words
        self.assertEqual([words(r) for r in listing["results"]],
                         ["Complete · no axioms", "Complete · no axioms", "", "Complete · no axioms", "Proved · no axioms",
                          "Open: proof missing", "Rests on Demo.later"])
        self.assertEqual(words({"status": "axioms", "kind": "theorem", "extra": ["Demo.ax"]}), "Rests on the assumption Demo.ax")
        self.assertEqual(words({"status": "proved", "kind": "theorem", "axioms": ["propext"]}), "Proved · standard axioms only")
        # what a statement rests on: through definitions, not through proofs unless asked
        reach = panel.Review.reach
        self.assertEqual(reach(listing["consts"], "Demo.last"), {"Demo.last", "Demo.twice"})
        self.assertEqual(reach(listing["consts"], "Demo.last", proofs=True), {"Demo.last", "Demo.twice", "Demo.later"})
        self.assertEqual(reach(listing["consts"], "Demo.Thing.pt"), {"Demo.Thing.pt", "Demo.Thing", "Demo.Thing.mk"})

    def test_comparing_as_lean_holds_the_results(self):
        base = demo_listing()
        new = demo_listing()
        c = new["consts"]
        c["Demo.twice"]["own"] = "definition:t-Demo.twice:v-CHANGED"                 # the body of the definition
        c["Demo.later"]["own"] = "theorem:t-CHANGED"                                 # a statement
        c["Demo.later"]["sig"] = "Demo.later : twice 3 = 7"
        c["Demo.twice_two"]["doc"] = "Twice two makes four."                         # a comment
        del c["Demo.last"]                                                           # a result taken out
        c["Demo.fresh"] = const("Demo.fresh", "theorem", [20, 0, 20, 30, 20, 8, 20, 13], tu=["Demo.Thing"])     # and a new one in its place
        new["results"] = panel.Review.shape(new, lambda path: DEMO)
        hunks = {"Demo.lean": [
            {"old": 1, "old_n": 1, "new": 1, "new_n": 1, "minus": ["namespace Demo"], "plus": ["namespace Demo   -- a remark"]},       # outside every result
            {"old": 11, "old_n": 1, "new": 11, "new_n": 1, "minus": ["def twice (n : Nat) : Nat := n ⋆ n"], "plus": ["def twice (n : Nat) : Nat := n ⋆ n ⋆ 0"]},
            {"old": 13, "old_n": 1, "new": 13, "new_n": 1, "minus": ["/-- Twice two is four. -/"], "plus": ["/-- Twice two makes four. -/"]},
            {"old": 16, "old_n": 1, "new": 16, "new_n": 1, "minus": ["  rfl"], "plus": ["  decide"]},
            {"old": 18, "old_n": 1, "new": 18, "new_n": 1, "minus": ["theorem later : twice 3 = 6 := sorry"], "plus": ["theorem later : twice 3 = 7 := sorry"]},
            {"old": 20, "old_n": 1, "new": 20, "new_n": 1, "minus": ["theorem last : twice 3 = 6 := later"], "plus": ["theorem fresh : True := trivial"]}]}
        out = MadeUpReview({"Demo.lean": "changed", "lakefile.toml": "changed", "log/x.md": "new", ".github/workflows/build.yml": "changed"}, hunks) \
            .compare(new, {"files": []}, "abc", base)
        self.assertTrue(out["exact"])
        names = lambda key: [r["name"] or r["short"] for r in out[key]]
        self.assertEqual(names("added"), ["Demo.fresh"])
        self.assertEqual(names("changed"), ["Demo.twice", "Demo.later"])
        self.assertEqual(names("removed"), ["Demo.last"])
        # the theorem whose own lines were not touched in their statement, but whose definition changed
        self.assertEqual([(r["name"], r["why"]) for r in out["rests"]], [("Demo.twice_two", ["Demo.twice"])])
        twice, later = out["changed"]
        self.assertEqual((twice["what"], twice["used_by"], twice["before"]["sig"] == twice["sig"]), ("body", ["Demo.twice_two"], True))
        self.assertEqual(twice["places"][0]["minus"], ["def twice (n : Nat) : Nat := n ⋆ n"])
        self.assertEqual((later["what"], later["before"]["sig"], later["sig"]), ("statement", "Demo.later : twice 3 = 6", "Demo.later : twice 3 = 7"))
        self.assertEqual(out["comments"], [{"name": "Demo.twice_two", "path": "Demo.lean", "line": 14, "before": "Twice two is four.", "after": "Twice two makes four."}])
        self.assertEqual(out["quiet"], [])                                           # twice_two is listed already, as resting on a change
        self.assertEqual(out["removed"][0]["status"], None)
        # the line that belongs to no result is not lost
        self.assertEqual(out["lines"], [{"path": "Demo.lean", "kind": "changed", "places": [
            {"at": 1, "minus": ["namespace Demo"], "plus": ["namespace Demo   -- a remark"], "more": 0}]}])
        self.assertEqual([(f["path"], f["group"]) for f in out["files"]],
                         [("lakefile.toml", "settings"), (".github/workflows/build.yml", "workflow"), ("Demo.lean", "lean"), ("log/x.md", "other")])
        # a proof alone: the same to Lean, and said so
        new2 = demo_listing()
        out = MadeUpReview({"Demo.lean": "changed"}, {"Demo.lean": [hunks["Demo.lean"][3]]}).compare(new2, {"files": []}, "abc", base)
        self.assertEqual((out["added"], out["changed"], out["rests"], out["removed"], out["comments"], out["lines"]), ([], [], [], [], [], []))
        self.assertEqual(out["quiet"], [{"name": "Demo.twice_two", "path": "Demo.lean", "line": 14, "what": "proof"}])
        # nothing touched and nothing different: nothing to say, whatever Git lists
        out = MadeUpReview({"README.md": "changed"}, {}).compare(demo_listing(), {"files": []}, "abc", base)
        self.assertEqual([len(out[k]) for k in ("added", "changed", "rests", "removed", "quiet", "comments", "lines")], [0] * 7)
        # a changed constructor is a change of the structure, though Lean prints the structure as before
        new3 = demo_listing()
        new3["consts"]["Demo.Thing.mk"]["own"] = "constructor:t-CHANGED"
        out = MadeUpReview({"Demo.lean": "changed"}, {}).compare(new3, {"files": []}, "abc", base)
        self.assertEqual([(r["name"], r["what"]) for r in out["changed"]], [("Demo.Thing", "parts")])
        self.assertEqual([(r["name"], r["why"]) for r in out["rests"]], [("Demo.Thing.pt", ["Demo.Thing"])])

    def test_comparing_by_the_text_alone(self):
        new = demo_listing()
        old = list(DEMO)
        old[10] = "def twice (n : Nat) : Nat := n + n"
        old[17] = "theorem later : twice 3 = 5 := sorry"
        old[19] = "theorem gone : True := trivial"
        hunks = {"Demo.lean": [
            {"old": 11, "old_n": 1, "new": 11, "new_n": 1, "minus": [old[10]], "plus": [DEMO[10]]},
            {"old": 13, "old_n": 1, "new": 13, "new_n": 1, "minus": ["/-- Twice two. -/"], "plus": [DEMO[12]]},
            {"old": 16, "old_n": 1, "new": 16, "new_n": 1, "minus": ["  decide"], "plus": ["  rfl"]},
            {"old": 18, "old_n": 1, "new": 18, "new_n": 1, "minus": [old[17]], "plus": [DEMO[17]]},
            {"old": 20, "old_n": 1, "new": 20, "new_n": 1, "minus": [old[19]], "plus": [DEMO[19]]}]}
        out = MadeUpReview({"Demo.lean": "changed"}, hunks, old={"Demo.lean": old}).compare(new, {"files": []}, "abc", None)
        self.assertFalse(out["exact"])
        names = lambda key: [r["name"] or r["short"] for r in out[key]]
        self.assertEqual(names("added"), ["Demo.last"])                        # no such name in the old text
        self.assertEqual(names("changed"), ["Demo.twice", "Demo.later"])
        self.assertEqual([r["what"] for r in out["changed"]], ["text", "text"])
        self.assertEqual(names("removed"), ["gone"])
        self.assertEqual([(r["name"], r["why"]) for r in out["rests"]], [("Demo.twice_two", ["Demo.twice"])])
        self.assertEqual(out["quiet"], [])                                       # twice_two: its proof changed too, but it is listed already
        self.assertEqual([(m["name"], m["before"], m["after"]) for m in out["comments"]],
                         [("Demo.twice_two", "/-- Twice two. -/", "/-- Twice two is four. -/")])
        # a proof alone
        out = MadeUpReview({"Demo.lean": "changed"}, {"Demo.lean": [hunks["Demo.lean"][2]]}, old={"Demo.lean": old}).compare(new, {"files": []}, "abc", None)
        self.assertEqual((names("changed"), out["quiet"]), ([], [{"name": "Demo.twice_two", "path": "Demo.lean", "line": 14, "what": "proof"}]))
        # a file that is new: all it states is new
        out = MadeUpReview({"Demo.lean": "new"}, {"Demo.lean": [{"old": 0, "old_n": 0, "new": 1, "new_n": len(DEMO), "minus": [], "plus": list(DEMO)}]}) \
            .compare(new, {"files": []}, "abc", None)
        self.assertEqual(len(out["added"]), 7)
        self.assertEqual([p["plus"] for p in out["lines"][0]["places"]], [["namespace Demo", "end Demo"]])
        # without Lean's listing (its check fails) the changed lines are still all there
        out = MadeUpReview({"Demo.lean": "changed"}, hunks, old={"Demo.lean": old}).compare(None, {"files": []}, "abc", None)
        self.assertEqual(sum(len(p["plus"]) for p in out["lines"][0]["places"]), 5)
        self.assertEqual([len(out[k]) for k in ("added", "changed", "rests", "removed")], [0, 0, 0, 0])

    def test_the_listings_the_panel_keeps(self):
        sb = Sandbox(with_project=True)
        app = panel.App(sb.work)
        try:
            rv = panel.Review(app)
            # where Git leaves the folder .lake alone and it is there, the listings go into it
            self.assertTrue(rv.keep_dir().startswith(tempfile.gettempdir()))
            os.makedirs(os.path.join(sb.work, ".lake"))
            self.assertEqual(rv.keep_dir(), os.path.join(app.root, ".lake", "panel-review"))
            tree = rv.tree_of("HEAD")
            self.assertRegex(tree, r"^[0-9a-f]{40}$")
            self.assertIsNone(rv.tree_of("no-such-branch"))
            self.assertIsNone(rv.kept(tree))
            self.assertTrue(rv.keep(tree, demo_listing()))
            got = rv.kept(tree)
            self.assertEqual((got["tree"], got["lean"], sorted(got["consts"]) == sorted(demo_listing()["consts"])), (tree, "4.0.0", True))
            self.assertEqual(sh(["git", "status", "--porcelain"], sb.work), "")          # nothing Git would record
            # a listing of another make, or a damaged one, counts as none
            path = os.path.join(rv.keep_dir(), "%s-f%d.json" % (tree, panel.REVIEW_FORMAT))
            with open(path, "w", encoding="utf-8") as f:
                f.write("{not json")
            self.assertIsNone(rv.kept(tree))
            # only so many are kept, the newest; and nothing else in the folder is touched
            with open(os.path.join(rv.keep_dir(), "notes.txt"), "w") as f:
                f.write("mine")
            for i in range(panel.REVIEW_KEEP + 5):
                name = "%040x" % i
                self.assertTrue(rv.keep(name, demo_listing()))
                os.utime(os.path.join(rv.keep_dir(), "%s-f%d.json" % (name, panel.REVIEW_FORMAT)), (1000 + i, 1000 + i))
            rv.keep("%040x" % 999, demo_listing())
            left = sorted(os.listdir(rv.keep_dir()))
            self.assertEqual(len([x for x in left if x.endswith(".json")]), panel.REVIEW_KEEP)
            self.assertIn("notes.txt", left)
            self.assertIsNone(rv.kept("%040x" % 0))
            self.assertIsNotNone(rv.kept("%040x" % (panel.REVIEW_KEEP + 4)))
        finally:
            app.shutdown()
            sb.close()

    def test_no_review_while_git_is_in_a_state_the_panel_does_not_handle(self):
        sb = Sandbox(with_project=True)
        app = panel.App(sb.work)
        try:
            sh(["git", "checkout", "-q", "--detach"], sb.work)
            r = app.do_action({"name": "review"})
            self.assertFalse(r["ok"])
            self.assertTrue(r["summary"].startswith("No review was made. The project is not on any branch"), r["summary"])
            self.assertNotIn("review", r)
            self.assertEqual(r["state"]["activity"][-1]["commands"], [])               # and nothing was run for it
        finally:
            app.shutdown()
            sb.close()

    def test_the_review_as_text(self):
        new = demo_listing()
        res = [panel.Review.view(r, state=panel.Review.state_words(r)) for r in new["results"]]
        d = {"made": 0, "panel": "0.9.4 (30 December 2026)", "project": "Demo", "by": "Larry Tester", "branch": "work", "default": "main",
             "on_default": False, "head": "abc1234", "base": "def5678", "mode": "exact", "built": True, "listed": True,
             "state": [{"kind": "ok", "text": "Lean's check passes."}, {"kind": "warn", "text": "1 result is not finished."}],
             "changes": {"exact": True, "added": [dict(res[4], used_by=[])],
                         "changed": [dict(res[3], before={"sig": res[3]["sig"], "doc": "", "kind": "definition"}, what="body", used_by=["Demo.twice_two"],
                                          places=[{"at": 11, "minus": ["def twice (n : Nat) : Nat := n + n"], "plus": [DEMO[10]], "more": 0}])],
                         "rests": [dict(res[6], why=["Demo.twice"])], "removed": [],
                         "quiet": [{"name": "Demo.later", "path": "Demo.lean", "line": 18, "what": "proof"}], "comments": [],
                         "lines": [{"path": "Demo.lean", "kind": "changed", "places": [{"at": 1, "minus": [], "plus": ["set_option autoImplicit true"], "more": 0}]}],
                         "files": [{"path": "Demo.lean", "kind": "changed", "group": "lean"}, {"path": "log/x.md", "kind": "new", "group": "other"}]},
             "waiting": [res[5], res[6]], "axioms": {"text": "No result rests on an axiom.", "declared": [], "beyond": [], "standard": []},
             "flags": [{"kind": "warn", "text": "New or changed set_option lines.", "items": ["Demo.lean, line 1: set_option autoImplicit true"]}],
             "every": [{"path": "Demo.lean", "results": res}], "counts": {"theorem": 3}, "total": 7}
        t = panel.Review.text(d)
        for piece in ("# Review of the branch work against main\n", "Project Demo, change abc1234. Made ", " by the Lean panel 0.9.4 for Larry Tester.",
                      "## The state of things\n\n- [ok] Lean's check passes.\n- [LOOK] 1 result is not finished.\n",
                      "## What this branch changes\n\nCompared result by result, as Lean holds them.\n",
                      "### New (1)\n\n**theorem `Demo.twice_two`** (Demo.lean, line 14) · Proved · no axioms\n\n> Twice two is four.\n\n```lean\nDemo.twice_two : twice 2 = 4\n```\n",
                      "### Changed (1)\n\n**definition `Demo.twice`**", "Lean prints its statement as before. What changed is its body: what it is defined to be.",
                      "```diff\n@@ line 11 @@\n-def twice (n : Nat) : Nat := n + n\n+def twice (n : Nat) : Nat := n ⋆ n\n```",
                      "These rest on it, their wording unchanged: `Demo.twice_two`.",
                      "### Wording unchanged, resting on something changed (1)", "It rests on: `Demo.twice`.",
                      "Proof changed, statement the same: `Demo.later`.",
                      "### Other changed lines in Lean files", "+set_option autoImplicit true", "### Other files\n\n- log/x.md (new)\n",
                      "## Proofs that are missing\n\n- `Demo.later` (Demo.lean, line 18): Open: proof missing\n- `Demo.last` (Demo.lean, line 20): Rests on Demo.later\n",
                      "## Axioms\n\nNo result rests on an axiom.\n", "## Worth a look\n\n- New or changed set_option lines.\n  - Demo.lean, line 1: set_option autoImplicit true\n",
                      "## Every result of the project (7)\n\n### Demo.lean\n\n**structure `Demo.Thing`**",
                      "**notation** (Demo.lean, line 8)\n\n```lean\ninfixl:65 \" ⋆ \" => Nat.add\n```"):
            self.assertIn(piece, t)
        self.assertTrue(t.endswith("```\n"))
        self.assertNotIn("Now, as Lean reads it", t)          # the definition's statement is printed as before: one form is shown
        # a statement that reads differently is shown twice, each form with its label
        was = "Demo.twice_two : twice 2 = 5"
        d["changes"]["changed"] = [dict(res[4], before={"sig": was, "doc": "", "kind": "theorem"}, what="statement", used_by=[], places=[])]
        t = panel.Review.text(d)
        self.assertIn("**theorem `Demo.twice_two`** (Demo.lean, line 14) · Proved · no axioms\n\n> Twice two is four.\n\nNow, as Lean reads it:\n\n"
                      "```lean\nDemo.twice_two : twice 2 = 4\n```\n\nBefore, as Lean read it:\n\n```lean\nDemo.twice_two : twice 2 = 5\n```\n", t)
        # a review without Lean's listing says what there is to say and no more
        d.update(listed=False, changes=None, waiting=[], axioms=None, flags=[], every=[], total=0, mode="none", on_default=True, branch="main")
        t = panel.Review.text(d)
        self.assertTrue(t.startswith("# Review of main\n"))
        self.assertNotIn("## Every result", t)
        self.assertNotIn("## Axioms", t)


class AnswerTests(unittest.TestCase):
    def test_the_three_shapes_of_an_answer_from_lean(self):
        said = panel.Lean._said
        self.assertEqual(said({"contents": {"kind": "markdown", "value": "x : G"}}), "x : G")
        self.assertEqual(said({"contents": "plain words"}), "plain words")
        self.assertEqual(said({"contents": [{"language": "lean", "value": "G"}, "words", {"value": "more"}, 7]}), "```lean\nG\n```\n\nwords\n\nmore")
        for nothing in (None, {}, [], "text", {"contents": None}, {"contents": 3}, {"contents": {"value": 3}}, {"contents": []}):
            self.assertEqual(said(nothing), "", nothing)

    def test_no_lean_running_means_ask_again(self):
        sb = Sandbox(with_project=False)
        app = panel.App(sb.work)
        try:
            self.assertEqual(app.lean.about("notes.md", 1, 0, 0), {"stale": True})
            self.assertIsNone(app.lean.client)                 # and the question did not start Lean
        finally:
            app.shutdown()
            sb.close()


@unittest.skipUnless(os.name == "posix", "the stand-ins are shell scripts")
class MathlibFetchTests(unittest.TestCase):
    """The Fetch Mathlib button.  Stand-ins take the place of lake and curl, so nothing is downloaded."""

    def setUp(self):
        self.sb = Sandbox(with_project=False)
        self.sb.write("lake-manifest.json", json.dumps({"packages": [{"name": "mathlib"}]}))
        self.bin = os.path.join(self.sb.tmp, "bin")
        os.mkdir(self.bin)
        for name, text in (("lake", FAKE_LAKE), ("curl", FAKE_CURL)):
            with open(os.path.join(self.bin, name), "w", encoding="utf-8") as f:
                f.write(text)
            os.chmod(os.path.join(self.bin, name), 0o755)
        self.old = {k: os.environ.get(k) for k in ("PATH", "HOME", "FAKE_FETCH", "FAKE_CURL", "FAKE_BEAT", "FAKE_PAUSE")}
        os.environ.update({"PATH": self.bin + os.pathsep + "/usr/bin:/bin", "HOME": self.sb.home})
        for k in ("FAKE_FETCH", "FAKE_CURL", "FAKE_BEAT", "FAKE_PAUSE"):
            os.environ.pop(k, None)
        self.app = panel.App(self.sb.work)
        self.app.MATHLIB_FREE_GB = 0                      # the tests do not depend on this machine's disk

    def tearDown(self):
        self.app.shutdown()
        for k, v in self.old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.sb.close()

    def fetch(self, seen=None, timeout=30):
        """Press the button and wait for the end.  `seen` collects what the page would be shown on the way."""
        r = self.app.do_action({"name": "mathlib"})
        if not r.get("started"):
            return r
        deadline = time.time() + timeout
        while time.time() < deadline:
            m = self.app.state()["mathlib"]
            if seen is not None and m["running"]:
                seen.append((m["phase"], m["percent"]))
            if not m["running"]:
                return m["result"]
            time.sleep(0.05)
        self.fail("the fetch did not end")

    def test_fetch_from_start_to_end(self):
        st = self.app.state()
        self.assertEqual((st["project"]["mathlib"], st["project"]["mathlib_built"]), (True, False))
        self.assertFalse(st["mathlib"]["running"])
        r = self.app.do_action({"name": "mathlib"})
        self.assertTrue(r["ok"] and r["started"], r)
        self.assertTrue(r["state"]["mathlib"]["running"])
        self.assertEqual(r["state"]["busy"]["label"], "Fetch Mathlib")
        # while it runs: no second fetch, no other action, and Lean keeps away from the folder
        again = self.app.do_action({"name": "mathlib"})
        self.assertTrue(again.get("busy"), again)
        self.assertIn("Fetch Mathlib", self.app.do_action({"name": "get"})["summary"])
        self.assertFalse(self.app.lean.ensure())
        self.assertEqual(self.app.lean.status()["status"], "waiting")
        self.assertFalse(self.app.project_info()["mathlib_built"])
        seen, deadline = [], time.time() + 30
        while self.app.state()["mathlib"]["running"]:
            m = self.app.state()["mathlib"]
            if m["running"]:
                seen.append((m["phase"], m["percent"]))
            self.assertLess(time.time(), deadline)
            time.sleep(0.05)
        st = self.app.state()
        res = st["mathlib"]["result"]
        self.assertTrue(res["ok"], res)
        self.assertIn("on this Mac now", res["summary"])
        self.assertTrue(st["project"]["mathlib_built"])
        self.assertFalse(st["project"]["mathlib_partial"])
        self.assertIsNone(st["busy"])
        self.assertFalse(os.path.exists(self.app._mathlib_marker()))
        percents = [p for _, p in seen if p is not None]
        self.assertEqual(percents, sorted(percents))
        self.assertTrue(any(ph.startswith("Downloaded") for ph, _ in seen), seen)
        self.assertIn("Unpacking the files …", [ph for ph, _ in seen])
        entry = st["activity"][-1]
        self.assertEqual((entry["label"], entry["ok"]), ("Fetch Mathlib", True))
        self.assertEqual([c["cmd"].split()[0] for c in entry["commands"]], ["curl", "lake"])
        self.assertEqual(entry["commands"][1]["cmd"], "lake exe cache get")
        out = entry["commands"][1]["output"]
        self.assertEqual(out.count("Downloaded:"), 1)                 # of the progress lines only the last is kept
        self.assertIn("Decompressed 9031 file(s)", out)
        # Lean may start again, and a second press finds nothing to do
        self.assertNotEqual(self.app.lean.status()["status"], "waiting")
        self.assertIn("already", self.app.do_action({"name": "mathlib"})["summary"])
        self.assertIn("Mathlib's compiled files: present", self.app.report())

    def test_server_not_reached_is_told_before_anything_runs(self):
        os.environ["FAKE_CURL"] = "refused"
        res = self.fetch()
        self.assertFalse(res["ok"])
        self.assertIn("cache.mathlib.org", res["summary"])
        self.assertIn("firewall", res["summary"])
        self.assertIn("Couldn't connect to server", res["summary"])
        entry = self.app.state()["activity"][-1]
        self.assertEqual(len(entry["commands"]), 1)                   # lake was not run at all
        self.assertFalse(os.path.exists(os.path.join(self.sb.work, ".lake")))
        info = self.app.project_info()
        self.assertEqual((info["mathlib_built"], info["mathlib_partial"]), (False, False))

    def test_downloads_refused_midway(self):
        os.environ["FAKE_FETCH"] = "refused"
        res = self.fetch()
        self.assertFalse(res["ok"])
        self.assertIn("could not be downloaded", res["summary"])
        self.assertIn("firewall", res["summary"])
        info = self.app.project_info()                    # the fetching program was compiled; Mathlib is not here
        self.assertEqual((info["mathlib_built"], info["mathlib_partial"]), (False, False))

    def test_server_lacks_the_files(self):
        os.environ["FAKE_FETCH"] = "absent"               # the command itself ends without complaint
        res = self.fetch()
        self.assertFalse(res["ok"])
        self.assertIn("None of Mathlib's compiled files arrived", res["summary"])
        self.assertFalse(self.app.project_info()["mathlib_built"])

    def test_partial_fetch_is_not_taken_for_complete(self):
        os.environ["FAKE_FETCH"] = "partial"
        res = self.fetch()
        self.assertFalse(res["ok"])
        self.assertIn("37 of the files could not be downloaded", res["summary"])
        self.assertIn("Press Fetch Mathlib again", res["summary"])
        info = self.app.project_info()                    # some of Mathlib is there: Lean must not build the rest
        self.assertEqual((info["mathlib_built"], info["mathlib_partial"]), (False, True))
        self.assertTrue(self.app.lean._mathlib_missing())
        self.assertIn("cut short", self.app.report())
        os.environ.pop("FAKE_FETCH")
        res = self.fetch()                                # pressed again, it goes through
        self.assertTrue(res["ok"], res)
        info = self.app.project_info()
        self.assertEqual((info["mathlib_built"], info["mathlib_partial"]), (True, False))

    def test_unpacking_is_shown_even_when_the_program_says_nothing(self):
        os.environ["FAKE_FETCH"] = "silent"
        seen = []
        res = self.fetch(seen)
        self.assertTrue(res["ok"], res)
        self.assertIn("Unpacking the files …", [ph for ph, _ in seen])

    def test_quitting_stops_the_fetch(self):
        beat = os.path.join(self.sb.tmp, "beat")          # a program started by the stand-in writes here while it lives
        os.environ.update({"FAKE_FETCH": "hang", "FAKE_BEAT": beat})
        self.assertTrue(self.app.do_action({"name": "mathlib"})["started"])
        deadline = time.time() + 20
        while not os.path.exists(beat) or not os.path.getsize(beat):
            self.assertLess(time.time(), deadline)
            time.sleep(0.05)
        self.app.shutdown()
        deadline = time.time() + 10
        while self.app.fetch_state["running"]:
            self.assertLess(time.time(), deadline)
            time.sleep(0.05)
        time.sleep(0.3)
        size = os.path.getsize(beat)
        time.sleep(0.6)
        self.assertEqual(os.path.getsize(beat), size)     # the programs that lake had started are gone too
        self.assertTrue(os.path.exists(self.app._mathlib_marker()))   # and the half-filled folder is known as such
        self.assertIn("stopped with the panel", self.app.fetch_state["result"]["summary"])

    def test_refused_when_the_disk_is_too_full(self):
        self.app.MATHLIB_FREE_GB = 10 ** 9
        r = self.app.do_action({"name": "mathlib"})
        self.assertFalse(r["ok"])
        self.assertNotIn("started", r)
        self.assertRegex(r["summary"], r"This disk has [0-9.]+ GB free\.$")
        self.assertFalse(r["state"]["mathlib"]["running"])
        self.assertFalse(os.path.exists(os.path.join(self.sb.work, ".lake")))

    def test_not_a_mathlib_project(self):
        self.sb.write("lake-manifest.json", json.dumps({"packages": []}))
        r = self.app.do_action({"name": "mathlib"})
        self.assertFalse(r["ok"])
        self.assertIn("does not use Mathlib", r["summary"])

    def test_words_for_the_progress(self):
        self.assertEqual(panel.mathlib_phase("Downloaded: 1372 file(s) [attempted 1372/9031 = 15%, 6138 KB/s]"),
                         ("Downloaded 1372 of 9031 files", 15))
        self.assertEqual(panel.mathlib_phase("Downloaded: 8000 file(s) [attempted 8037/9031 = 88%], 37 downloads failed"),
                         ("Downloaded 8000 of 9031 files, 37 did not arrive", 88))
        self.assertEqual(panel.mathlib_phase("Attempting to download 9031 file(s) from x cache at y")[1], 0)
        self.assertEqual(panel.mathlib_phase("Still decompressing downloaded files...")[0], "Unpacking the files …")
        self.assertIsNone(panel.mathlib_phase("Current branch: HEAD"))
        self.assertEqual([panel.span(x) for x in (0.4, 45, 92, 3600, 7500)], ["0 s", "45 s", "1 min 32 s", "1 h 0 min", "2 h 5 min"])
        self.assertEqual(panel.iso_epoch("1970-01-02T00:00:10Z"), 86410)
        self.assertIsNone(panel.iso_epoch(None))
        self.assertIsNone(panel.iso_epoch("yesterday"))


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
    pull = None             # how the rebuild of the pull request ended ("success", "failure", "running"), if there is one
    sha = ""
    hits = 0
    paths = []              # every address that was asked for, in order
    left = None             # GitHub's count of the readings left to this address, if it is to keep one
    reset_in = 1800         # ... and in how many seconds its hour is over
    began = None            # when the rebuild began (seconds since 1970), for one that is to be recent
    no_pulls = False        # no pull request is open
    auth = []               # the sign-in that came with each request (None: none)
    good = None             # the token that this GitHub accepts
    signed_left = 5000      # its count for the signed-in person

    @classmethod
    def fresh(cls):
        cls.mode, cls.pull, cls.left, cls.reset_in, cls.began, cls.no_pulls = "normal", None, None, 1800, None, False
        cls.good, cls.signed_left = None, 5000
        del cls.paths[:]
        del cls.auth[:]

    def do_GET(self):
        FakeGitHub.hits += 1
        FakeGitHub.paths.append(self.path)
        sign_in = self.headers.get("Authorization")
        FakeGitHub.auth.append(sign_in)
        if sign_in is not None and sign_in != "Bearer %s" % FakeGitHub.good:
            return self.reply(401, {"message": "Bad credentials"})
        if FakeGitHub.mode == "private" and sign_in is None:
            return self.reply(404, {"message": "Not Found"})
        if FakeGitHub.mode == "limited":
            return self.reply(403, {"message": "API rate limit exceeded"}, {"X-RateLimit-Remaining": "0"})
        if FakeGitHub.mode == "pause":
            return self.reply(429, {"message": "You have exceeded a secondary rate limit."}, {"Retry-After": "90"})
        count = {}
        if sign_in is not None:
            # A signed reading is counted for the person: 5,000 an hour.
            reset = str(int(time.time()) + 3600)
            if FakeGitHub.signed_left <= 0:
                return self.reply(403, {"message": "API rate limit exceeded for user ID 1."},
                                  {"X-RateLimit-Limit": "5000", "X-RateLimit-Remaining": "0", "X-RateLimit-Reset": reset})
            FakeGitHub.signed_left -= 1
            count = {"X-RateLimit-Limit": "5000", "X-RateLimit-Remaining": str(FakeGitHub.signed_left), "X-RateLimit-Reset": reset}
        elif FakeGitHub.left is not None:
            # As GitHub does it: every answer carries the count, and at nought it refuses until the hour is over.
            reset = str(int(time.time()) + FakeGitHub.reset_in)
            if FakeGitHub.left <= 0:
                return self.reply(403, {"message": "API rate limit exceeded for 203.0.113.7."},
                                  {"X-RateLimit-Limit": "60", "X-RateLimit-Remaining": "0", "X-RateLimit-Reset": reset})
            FakeGitHub.left -= 1
            count = {"X-RateLimit-Limit": "60", "X-RateLimit-Remaining": str(FakeGitHub.left), "X-RateLimit-Reset": reset}
        if "/pulls" in self.path:
            etag = '"pulls-0"' if FakeGitHub.no_pulls else '"pulls-1"'
            if self.headers.get("If-None-Match") == etag:
                return self.reply(304, None, count)
            pulls = [] if FakeGitHub.no_pulls else [{"number": 7, "title": "My work", "html_url": "https://github.com/o/r/pull/7",
                                                     "head": {"ref": "work-1"}, "base": {"ref": "main"}, "user": {"login": "someone"}}]
            return self.reply(200, pulls, dict(count, ETag=etag))
        if "/actions/runs" in self.path:
            runs = [{"head_branch": "work-1", "head_sha": FakeGitHub.sha, "status": "completed",
                     "conclusion": {"normal": "success", "failed": "failure"}.get(FakeGitHub.mode, "success"),
                     "html_url": "https://github.com/o/r/actions/runs/1", "created_at": "2026-12-19T00:00:00Z",
                     "run_started_at": "2026-12-19T00:00:02Z", "updated_at": "2026-12-19T00:01:34Z",
                     "name": "Lean build", "event": "push"}]
            if FakeGitHub.began is not None:
                iso = lambda t: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))
                runs[0].update(created_at=iso(FakeGitHub.began), run_started_at=iso(FakeGitHub.began + 2),
                               updated_at=iso(FakeGitHub.began + 94))
            if FakeGitHub.mode == "running":
                runs[0].update(status="in_progress", conclusion=None, updated_at="2026-12-19T00:00:20Z")
            if FakeGitHub.pull:
                # The same change, rebuilt as the project would be after merging its pull request.  Newest first.
                done = FakeGitHub.pull != "running"
                runs.insert(0, {"head_branch": "work-1", "head_sha": FakeGitHub.sha,
                                "status": "completed" if done else "in_progress", "conclusion": FakeGitHub.pull if done else None,
                                "html_url": "https://github.com/o/r/actions/runs/2", "created_at": "2026-12-19T00:05:00Z",
                                "run_started_at": "2026-12-19T00:05:01Z", "updated_at": "2026-12-19T00:05:41Z",
                                "name": "Lean build", "event": "pull_request"})
            return self.reply(200, {"workflow_runs": runs}, count)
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


class GitHubCase(unittest.TestCase):
    """A project whose branch work-1 is on GitHub, and a stand-in for GitHub's public information."""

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
        FakeGitHub.fresh()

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

    # The tests of how often GitHub is read move the panel's clock by hand: step(t) is what its
    # thread does t seconds after the start of the test.
    t0 = 0

    def step(self, after, shown=False, back=False):
        now = self.t0 + after
        if shown or back:
            self.app.page_seen(shown, back, now=now)
        why = self.app._gh_due(now)
        if why:
            self.app._gh_look(why, now)
        return why

    def asked(self):
        """What was asked of GitHub since the last call: P for the pull requests, R for the rebuilds."""
        got = "".join("P" if "/pulls" in p else "R" if "/actions/runs" in p else "?" for p in FakeGitHub.paths)
        del FakeGitHub.paths[:]
        return got

    def send_more(self, at=None):
        """Record one more change and send it.  Returns when it was sent, and the answer to Send.
        With `at`, the sending is set to that moment of the test's clock."""
        self.sb.write("notes.md", self.sb.read("notes.md") + "more\n")
        self.assertTrue(self.app.do_action({"name": "record", "paths": ["notes.md"], "message": "More"})["ok"])
        r = self.app.do_action({"name": "send"})
        self.assertTrue(r["ok"], r)
        w = self.app._gh_watch
        if at is not None:
            w["since"], w["next"] = self.t0 + at, self.t0 + at + w["times"][0]
        return w["since"] - self.t0, r


@unittest.skipUnless(shutil.which("curl"), "curl is not installed")
class GitHubTests(GitHubCase):
    def test_pull_request_and_rebuild(self):
        v = self.view()
        self.assertIsNone(v["error"])
        self.assertEqual(v["repo"], "o/r")
        self.assertEqual((v["pr"]["number"], v["pr"]["url"]), (7, "https://github.com/o/r/pull/7"))
        self.assertEqual(v["rebuild"]["state"], "passed")
        self.assertEqual(v["compare_url"], "https://github.com/o/r/compare/main...work-1?expand=1")
        # for the page's clock: how long GitHub took, and which change the box is about
        self.assertEqual(v["rebuild"]["seconds"], 92)
        self.assertNotIn("started", v["rebuild"])
        self.assertEqual(v["head"], FakeGitHub.sha[:7])
        FakeGitHub.mode = "failed"
        self.assertEqual(self.view()["rebuild"]["state"], "failed")
        FakeGitHub.mode = "running"
        v = self.view()
        self.assertEqual(v["rebuild"]["state"], "running")
        self.assertEqual(v["rebuild"]["started"], panel.iso_epoch("2026-12-19T00:00:02Z"))
        self.assertNotIn("seconds", v["rebuild"])
        # a commit GitHub has not rebuilt
        FakeGitHub.sha = "0" * 40
        self.assertEqual(self.view()["rebuild"]["state"], "none")

    def test_a_pull_request_is_rebuilt_twice(self):
        # GitHub rebuilds the change as it was sent, and as the project would be after merging.
        v = self.view()
        self.assertNotIn("merged", v["rebuild"])
        self.assertEqual(v["builds"], {FakeGitHub.sha: "passed"})
        FakeGitHub.pull = "success"
        v = self.view()["rebuild"]
        self.assertEqual((v["state"], v["alone"], v["merged"], v["into"]), ("passed", "passed", "passed", "main"))
        self.assertEqual((v["seconds"], v["url"]), (40, "https://github.com/o/r/actions/runs/2"))       # the one that ended last
        FakeGitHub.pull = "running"
        v = self.view()["rebuild"]
        self.assertEqual((v["state"], v["text"], v["alone"], v["merged"]), ("running", "Running", "passed", "running"))
        self.assertEqual(v["started"], panel.iso_epoch("2026-12-19T00:05:01Z"))
        self.assertNotIn("seconds", v)
        FakeGitHub.pull = "failure"
        v = self.view()
        self.assertEqual((v["rebuild"]["state"], v["rebuild"]["text"], v["rebuild"]["alone"], v["rebuild"]["merged"]),
                         ("failed", "Failed", "passed", "failed"))
        self.assertEqual(v["rebuild"]["url"], "https://github.com/o/r/actions/runs/2")                  # GitHub's account of the failure
        self.assertEqual(v["builds"], {FakeGitHub.sha: "failed"})
        FakeGitHub.mode, FakeGitHub.pull = "failed", "success"
        v = self.view()["rebuild"]
        self.assertEqual((v["state"], v["alone"], v["merged"], v["url"]),
                         ("failed", "failed", "passed", "https://github.com/o/r/actions/runs/1"))
        # A rebuild that ran when GitHub was last seen is not shown as running once GitHub cannot be read.
        FakeGitHub.mode, FakeGitHub.pull = "normal", "running"
        self.assertEqual(self.view()["builds"], {FakeGitHub.sha: "running"})
        self.app.github.api = "http://127.0.0.1:9"
        v = self.view()
        self.assertEqual((v["rebuild"]["text"], v["builds"]), ("Could not look", {}))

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


@unittest.skipUnless(shutil.which("curl"), "curl is not installed")
class ReadingTests(GitHubCase):
    """How often the panel reads GitHub's public information.

    29 December 2026: on one Mac the 60 readings an hour that GitHub allows an internet address were
    used up within the hour.  The panel asked twice after every action, twice every 15 seconds for four
    minutes after each Send, and twice every five minutes besides.  The tests move the panel's clock
    by hand: step(t) is what its thread does t seconds after the start of the test."""

    def setUp(self):
        super().setUp()
        self.app._gh_watch = None           # the Send that prepared the project is over and done with
        self.t0 = time.time()

    def test_when_to_ask_about_a_rebuild(self):
        blind = panel.watch_times()
        self.assertEqual(blind[:6], [10, 25, 45, 75, 120, 180])
        short = panel.watch_times(32)                              # this project: about half a minute
        self.assertEqual(short[:6], [10, 44, 57, 77, 107, 152])
        long_ = panel.watch_times(240)                             # with Mathlib: some minutes
        self.assertEqual(long_[:8], [10, 60, 180, 252, 265, 285, 315, 360])
        for times in (blind, short, long_, panel.watch_times(5), panel.watch_times(5000)):
            self.assertEqual(times, sorted(set(times)))
            self.assertTrue(times[0] == 10 and times[-1] < panel.GH_WATCH_FOR, times)
            self.assertLessEqual(max(b - a for a, b in zip(times, times[1:])), 120, times)    # never more than two minutes apart
        # A rebuild that takes as long as the last one costs few readings, and one that hangs not many.
        self.assertEqual(len([t for t in short if t <= 32 + 15]), 2)
        self.assertEqual(len([t for t in long_ if t <= 240 + 15]), 4)
        self.assertEqual([len(t) for t in (blind, short, long_)], [12, 12, 12])

    def test_how_long_a_rebuild_is_expected_to_take(self):
        def run(branch, event, took, ok=True, done=True):
            return {"branch": branch, "event": event, "status": "completed" if done else "in_progress",
                    "conclusion": ("success" if ok else "failure") if done else None,
                    "started": "2026-12-29T10:00:00Z", "updated": "2026-12-29T10:%02d:%02dZ" % divmod(took, 60)}
        runs = [run("b", "push", 0, done=False), run("b", "pull_request", 50, ok=False), run("a", "push", 300),
                run("b", "pull_request", 41), run("b", "push", 33), run("b", "push", 999)]
        self.assertEqual(panel.GitHub.expected_seconds(runs, "b"), 41)      # the longer of its two newest that passed
        self.assertEqual(panel.GitHub.expected_seconds(runs, "c"), 300)     # never rebuilt: as the others were
        self.assertIsNone(panel.GitHub.expected_seconds(runs[:2], "b"))
        self.assertIsNone(panel.GitHub.expected_seconds([], "b"))

    def test_after_send_only_the_rebuild_is_asked_for_until_it_has_ended(self):
        self.assertEqual((self.step(0), self.asked()), ("full", "PR"))      # the first look, when the panel starts
        self.app.state()
        self.assertIsNone(self.app._gh_watch)                               # a pull request that was there already is no news
        sent, r = self.send_more()
        self.assertIn("the result appears in the panel", r["summary"])
        new = sh(["git", "rev-parse", "HEAD"], self.sb.work).strip()
        w = self.app._gh_watch
        self.assertEqual((w["sha"], w["times"][:3]), (new, [10, 60, 104]))  # the last rebuild took 92 seconds
        self.assertIsNone(self.step(sent + 5))
        self.assertEqual((self.step(sent + 10.5), self.asked()), ("runs", "R"))     # GitHub does not list it yet ...
        self.assertIsNone(self.step(sent + 15))
        FakeGitHub.sha, FakeGitHub.mode = new, "running"
        self.assertEqual((self.step(sent + 23), self.asked()), ("runs", "R"))       # ... so the panel asks again soon
        self.assertEqual(self.app.state()["github"]["rebuild"]["state"], "running")
        self.assertIsNone(self.step(sent + 50))
        self.assertEqual((self.step(sent + 60.5), self.asked()), ("runs", "R"))
        FakeGitHub.mode = "normal"
        self.assertIsNone(self.step(sent + 100))
        self.assertEqual((self.step(sent + 104.5), self.asked()), ("runs", "R"))    # when the last one had ended
        self.assertEqual(self.app.state()["github"]["rebuild"]["state"], "passed")
        self.assertIsNone(self.app._gh_watch)                               # it has ended: no more questions
        # A question that falls within seconds of another reading is answered from that reading.
        sent2, _ = self.send_more(at=sent + 300)
        self.app.do_action({"name": "get"})
        self.assertEqual((self.step(sent2 + 9), self.asked()), ("full", "PR"))      # (Get latest, as it happens)
        self.app._gh_watch["next"] = self.t0 + sent2 + 10                   # (as if that look had not known of the Send)
        self.assertIsNone(self.step(sent2 + 10.5))
        self.assertEqual(self.asked(), "")
        self.assertGreater(self.app._gh_watch["next"], self.t0 + sent2 + 15)
        self.app._gh_watch = None
        for later in (120, 200, 400, 900, 3000):
            self.assertIsNone(self.step(sent + later))
        self.assertEqual(self.asked(), "")                                  # four readings in all; version 0.9 took 32

    def test_a_change_that_github_does_not_rebuild(self):
        self.step(0)
        sent, _ = self.send_more()
        FakeGitHub.sha = "0" * 40                                           # GitHub lists nothing for what was sent
        self.asked()
        looks = [t for t in (k * 0.7 for k in range(1, 600)) if self.step(sent + t)]
        self.assertEqual((len(looks), self.asked()), (5, "RRRRR"))
        self.assertTrue(10 <= looks[0] < 11 and looks[-1] < 110, looks)
        self.assertIsNone(self.app._gh_watch)

    def test_of_its_own_accord_only_while_the_page_is_shown(self):
        self.assertEqual(self.step(0), "full")
        for t in (5, 300, 700, 3000):
            self.assertIsNone(self.step(t))                                 # no page is shown: nobody would see it
        self.assertEqual(self.step(3001, shown=True), "full")
        self.assertIsNone(self.step(3300, shown=True))                      # five minutes later: not yet
        self.assertIsNone(self.step(3590, shown=True))
        self.assertEqual(self.step(3602, shown=True), "full")               # ten minutes later
        self.assertEqual(self.asked(), "PRPRPR")
        self.app.page_seen(True, False, now=self.t0 + 4300)
        self.assertIsNone(self.step(4330))                                  # shown half a minute ago is not shown
        self.assertEqual(self.step(4331, shown=True), "full")

    def test_coming_back_to_the_page(self):
        self.assertEqual(self.step(0), "full")
        self.assertIsNone(self.step(40, shown=True, back=True))             # it looked less than a minute ago
        self.assertIsNone(self.step(70, shown=True))                        # and the return is not kept for later
        self.assertEqual(self.step(100, shown=True, back=True), "full")
        self.assertIsNone(self.step(130, shown=True, back=True))
        self.assertIsNone(self.step(110, shown=True, back=2))
        self.assertEqual(self.step(135, shown=True, back=2), "full")        # back from GitHub's own pages: sooner
        # With fewer than half of the hour's readings left: at most every five minutes.
        FakeGitHub.left = 27
        self.assertEqual(self.step(200, shown=True, back=True), "full")
        self.assertEqual(self.app.github.left(self.t0 + 201)[:2], (25, 60))
        self.assertIsNone(self.step(300, shown=True, back=True))
        self.assertIsNone(self.step(490, shown=True, back=True))
        self.assertEqual(self.step(510, shown=True, back=True), "full")
        self.assertIsNone(self.app.state()["github"]["note"])
        self.assertEqual(self.step(540, shown=True, back=2), "full")
        # With fewer than 15 left the panel no longer looks of its own accord ...
        FakeGitHub.left = 16
        self.assertEqual(self.step(900, shown=True, back=True), "full")
        self.asked()
        for t in (1300, 1550, 1700):
            self.assertIsNone(self.step(t, shown=True, back=True))
        v = self.app.state()["github"]
        self.assertIn("Only 14 of this hour's 60 readings", v["note"])
        self.assertIn("only when you press Get latest or Send to GitHub", v["note"])
        self.assertEqual((v["count"]["left"], v["count"]["of"]), (14, 60))
        # ... but Get latest and Send are served,
        self.app.do_action({"name": "get"})
        self.assertEqual((self.step(1710), self.asked()), ("full", "PR"))
        sent, _ = self.send_more(at=1720)
        self.assertIsNone(self.step(sent + 5, shown=True, back=True))
        self.assertEqual((self.step(sent + 10.5), self.asked()), ("runs", "R"))
        self.assertEqual(self.app.github.left(self.t0 + 1750)[0], 11)
        # and when the hour is over the panel looks as before.
        self.app._gh_watch = None
        self.assertIsNone(self.step(3500, shown=True))
        self.assertEqual(self.step(3600, shown=True), "full")

    def test_get_latest_asks_and_other_actions_do_not(self):
        self.assertEqual(self.step(0), "full")
        self.app.do_action({"name": "get"})
        self.assertIsNone(self.step(5))                                     # it looked five seconds ago
        self.assertIsNone(self.step(60))                                    # and that Get latest is done with
        self.app.do_action({"name": "get"})
        self.assertEqual(self.step(61), "full")
        self.asked()
        self.app.git.commit_time = lambda sha: time.time() - 3600           # (the changes on GitHub are not of this hour)
        self.sb.write("notes.md", "first line\nmine\nedited\n")
        for body in ({"name": "undo", "paths": ["notes.md"]}, {"name": "switch", "branch": "main"},
                     {"name": "switch", "branch": "work-1"}, {"name": "newbranch", "branch": "work-9"}, {"name": "bringmain"}):
            self.app.do_action(body)
            self.assertIsNone(self.app._gh_ask, body)
            self.assertIsNone(self.step(200), body)
        self.sb.write("notes.md", "first line\nmine\nrecorded\n")
        self.app.do_action({"name": "record", "paths": ["notes.md"], "message": "Recorded"})
        self.assertIsNone(self.step(210))
        self.assertEqual(self.asked(), "")

    def test_when_the_hours_readings_are_used_up_the_panel_waits_for_githubs_time(self):
        FakeGitHub.left, FakeGitHub.reset_in = 0, 1500
        self.assertEqual(self.step(0, shown=True), "full")
        gh = self.app.github
        self.assertEqual(self.asked(), "P")                                 # refused at the first question: no second one
        self.assertAlmostEqual(gh.wait_until - self.t0, 1502, delta=2)
        v = self.app.state()["github"]
        self.assertIn("limits how often its public information may be read: 60 times an hour from one internet address", v["error"])
        self.assertIn("GitHub answers again at %s, and the panel will look then." % panel.hhmm(gh.wait_until), v["error"])
        self.assertIn("Get latest and Send are not affected.", v["error"])
        self.assertEqual((v["unseen"], v["rebuild"]["text"], v["note"]), ("Could not look", "Could not look", None))
        # Until that time nothing is asked, whatever happens.
        self.app.do_action({"name": "get"})
        sent, r = self.send_more()
        self.assertIn("cannot see the result at present", r["summary"])
        for t in (10, 30, 100, 700, 1400, 1499):
            self.assertIsNone(self.step(t, shown=True, back=True))
        self.assertEqual(self.asked(), "")
        self.assertIn("GitHub answers again at %s" % time.strftime("%H:%M:%S", time.localtime(gh.wait_until)), self.app.report())
        # When it has come, the panel looks by itself.
        FakeGitHub.left = 60
        self.assertEqual((self.step(1505, shown=True), self.asked()), ("full", "PR"))
        v = self.app.state()["github"]
        self.assertEqual((v["error"], v["unseen"], v["pr"]["number"]), (None, None, 7))
        self.assertEqual(v["count"]["left"], 58)

    def test_githubs_time_comes_while_no_page_is_shown(self):
        FakeGitHub.left, FakeGitHub.reset_in = 0, 300
        self.assertEqual(self.step(0, shown=True), "full")
        self.asked()
        FakeGitHub.left = 60
        self.assertIsNone(self.step(400))                                   # nobody is there to see it
        self.assertIsNone(self.step(5000))
        self.assertEqual((self.step(5001, shown=True), self.asked()), ("full", "PR"))

    def test_a_pause_that_github_asks_for(self):
        FakeGitHub.mode = "pause"                                           # "wait 90 seconds"
        self.assertEqual(self.step(0, shown=True), "full")
        gh = self.app.github
        self.assertAlmostEqual(gh.wait_until - self.t0, 92, delta=1)
        self.assertIn("has asked the panel to wait. The panel will look again at %s." % panel.hhmm(gh.wait_until), gh.data["error"])
        self.assertIsNone(self.step(60, shown=True, back=True))
        FakeGitHub.mode = "normal"
        self.assertEqual(self.step(93, shown=True), "full")
        self.assertIsNone(gh.data["error"])
        # A refusal that names no time: a minute, and longer each time it happens again.
        FakeGitHub.mode = "limited"
        waits, t = [], 800
        for _ in range(5):
            self.assertEqual(self.step(t, shown=True), "full")
            self.assertIn("limits how often", gh.data["error"])
            waits.append(round(gh.wait_until - self.t0 - t))
            self.assertIsNone(self.step(gh.wait_until - self.t0 - 1, shown=True, back=True))
            t = gh.wait_until - self.t0 + 1
        self.assertEqual(waits, [62, 122, 302, 602, 602])
        FakeGitHub.mode = "normal"
        self.assertEqual(self.step(t, shown=True), "full")
        self.assertEqual((gh.data["error"], gh.refusals), (None, 0))

    def test_a_question_that_github_would_refuse_is_not_put(self):
        FakeGitHub.left = 3
        self.assertEqual((self.step(0, shown=True), self.asked()), ("full", "PR"))      # two readings: one is left
        self.assertEqual(self.app.github.left(self.t0 + 1)[0], 1)
        self.app.do_action({"name": "get"})
        self.assertEqual((self.step(100), self.asked()), ("full", ""))                  # two would be needed
        self.assertIn("This hour's readings are used up.", self.app.github.data["error"])
        self.assertAlmostEqual(self.app.github.wait_until - self.t0, 1802, delta=2)
        self.assertEqual(self.app.state()["github"]["pr"]["number"], 7)                 # what was seen stays

    def test_when_git_shows_that_something_changed_on_github(self):
        self.assertEqual(self.step(0, shown=True), "full")
        self.app._auto_fetch()
        self.assertIsNone(self.app._gh_ask)                                 # nothing changed there
        self.sb.other_commit("theirs.md", "x\n", "Theirs", branch="their-work", new_branch=True)
        self.app._auto_fetch()
        self.assertEqual(self.app._gh_ask, "changed")
        self.assertIsNone(self.step(30, shown=True))                        # not within a minute of the last look,
        self.assertIsNone(self.step(90))                                    # and not while no page is shown
        self.asked()
        self.assertEqual((self.step(95, shown=True), self.asked()), ("full", "PR"))
        self.app._auto_fetch()
        self.assertIsNone(self.app._gh_ask)
        self.send_more()                                                    # what this Mac sends is no news to it
        self.app._auto_fetch()
        self.assertIsNone(self.app._gh_ask)

    def test_a_rebuild_that_runs_when_the_panel_looks_is_followed_to_its_end(self):
        # It was sent from elsewhere, or before the panel started.
        FakeGitHub.mode = "running"                                         # one that began on 19 December: too long ago
        self.assertEqual(self.step(0, shown=True), "full")
        self.app.state()
        self.assertIsNone(self.app._gh_watch)
        FakeGitHub.began = time.time() - 40                                 # one that began 38 seconds ago
        self.app.github.refresh()
        self.assertEqual(self.app.state()["github"]["rebuild"]["state"], "running")     # the page shows it as running
        w, base = self.app._gh_watch, time.time() - self.t0
        self.assertEqual(w["sha"], FakeGitHub.sha)
        self.assertEqual(w["times"], panel.watch_times())                   # nothing is known of earlier rebuilds
        self.assertAlmostEqual(w["next"] - time.time(), 45 - 38, delta=2.5)
        self.asked()
        self.assertIsNone(self.step(base + 3))
        self.assertEqual((self.step(base + 10), self.asked()), ("runs", "R"))
        self.assertAlmostEqual(self.app._gh_watch["next"] - self.t0 - base, 75 - 38, delta=2.5)
        FakeGitHub.mode = "normal"
        self.assertIsNone(self.step(base + 30))
        self.assertEqual((self.step(base + 40), self.asked()), ("runs", "R"))
        self.assertIsNone(self.app._gh_watch)
        self.assertEqual(self.app.state()["github"]["rebuild"]["state"], "passed")
        self.assertIsNone(self.app._gh_watch)
        # What the panel read a while ago is asked for at once.
        FakeGitHub.mode, FakeGitHub.began = "running", time.time() - 40
        self.app.github.refresh()
        self.app.github.data["runs_seen"] -= 100
        self.app.state()
        self.assertLessEqual(self.app._gh_watch["next"], time.time())

    def test_a_pull_request_that_was_just_opened_is_rebuilt_once_more(self):
        # Opening a pull request makes GitHub rebuild the branch as the project would be after merging.
        FakeGitHub.no_pulls = True
        self.assertEqual(self.step(0, shown=True), "full")
        self.assertIsNone(self.app.state()["github"]["pr"])
        self.assertIsNone(self.app._gh_watch)
        FakeGitHub.no_pulls = False                                         # it is opened on GitHub's page,
        self.assertEqual((self.step(25, shown=True, back=2), self.asked()), ("full", "PRPR"))    # and the person comes back
        v = self.app.state()["github"]
        self.assertEqual((v["pr"]["number"], v["rebuild"]["state"], "merged" in v["rebuild"]), (7, "passed", False))
        w = self.app._gh_watch                                              # GitHub does not list that rebuild yet
        self.assertEqual((w["sha"], w["merged"]), (FakeGitHub.sha, True))
        base = w["since"] - self.t0
        self.assertEqual((self.step(base + 10.5), self.asked()), ("runs", "R"))
        self.assertIsNotNone(self.app._gh_watch)                            # the rebuild of the change alone is not the one awaited
        FakeGitHub.pull = "running"
        self.assertEqual((self.step(base + 23), self.asked()), ("runs", "R"))
        self.assertEqual(self.app.state()["github"]["rebuild"]["merged"], "running")
        FakeGitHub.pull = "success"
        self.assertIsNone(self.step(base + 50))
        self.assertEqual((self.step(base + 60.5), self.asked()), ("runs", "R"))
        self.assertIsNone(self.app._gh_watch)
        v = self.app.state()["github"]["rebuild"]
        self.assertEqual((v["state"], v["alone"], v["merged"]), ("passed", "passed", "passed"))
        self.assertIsNone(self.app._gh_watch)
        # GitHub makes no such rebuild when the branch and main changed the same lines: the panel does not wait for ever.
        self.app._pr_opened[7] = self.t0 + 1000
        FakeGitHub.pull = None
        self.app.github.refresh()
        self.app._follow_if_running(self.app.state()["github"], "work-1", FakeGitHub.sha, self.t0 + 1001)
        base = self.app._gh_watch["since"] - self.t0
        looks = [t for t in (k * 0.7 for k in range(1, 300)) if self.step(base + t)]
        self.assertTrue(len(looks) <= 6 and looks[-1] < 110, looks)
        self.assertIsNone(self.app._gh_watch)

    def test_get_latest_that_brings_something_is_followed_by_a_look_and_by_its_rebuild(self):
        # A pull request is merged on GitHub's page; the person presses Get latest seconds after a look.
        self.assertEqual((self.step(0, shown=True), self.asked()), ("full", "PR"))
        self.app.do_action({"name": "get"})
        self.assertIsNone(self.step(4))                                     # nothing new came: no second look
        self.sb.other_commit("theirs.md", "x\n", "Theirs", branch="work-1")
        new = sh(["git", "rev-parse", "HEAD"], self.sb.other).strip()
        self.assertIn("Brought 1 change", self.app.do_action({"name": "get"})["summary"])
        self.assertEqual((self.step(8), self.asked()), ("full", "PR"))      # something new came: a look at once
        v = self.app.state()["github"]
        self.assertEqual((v["head"], v["rebuild"]["text"]), (new[:7], "None yet for this branch"))
        w = self.app._gh_watch                                              # GitHub is about to list its rebuild
        self.assertEqual(w["sha"], new)
        base = w["next"] - self.t0
        self.assertTrue(8 < base < 8 + 13, base)                            # so the panel asks again within seconds
        self.assertEqual((self.step(base + 0.5), self.asked()), ("runs", "R"))
        FakeGitHub.sha, FakeGitHub.mode = new, "running"
        self.assertEqual((self.step(self.app._gh_watch["next"] - self.t0 + 0.5), self.asked()), ("runs", "R"))
        self.assertEqual(self.app.state()["github"]["rebuild"]["state"], "running")
        FakeGitHub.mode = "normal"
        self.assertEqual((self.step(self.app._gh_watch["next"] - self.t0 + 0.5), self.asked()), ("runs", "R"))
        self.assertIsNone(self.app._gh_watch)
        self.assertEqual(self.app.state()["github"]["rebuild"]["state"], "passed")
        # A change that GitHub never rebuilds is looked for once, and an old one not at all.
        FakeGitHub.sha = "0" * 40
        self.app.github.refresh()
        self.app.state()
        self.assertIsNone(self.app._gh_watch)                               # this one has had its turn
        old = {"GIT_COMMITTER_DATE": "2026-12-01T12:00:00+0000", "GIT_AUTHOR_DATE": "2026-12-01T12:00:00+0000"}
        with open(os.path.join(self.sb.other, "older.md"), "w") as f:
            f.write("x\n")
        sh(["git", "add", "-A"], self.sb.other)
        sh(["git", "commit", "-q", "-m", "Recorded weeks ago"], self.sb.other, env=old)
        sh(["git", "push", "-q", "origin", "HEAD"], self.sb.other)
        self.app.do_action({"name": "get"})
        self.assertEqual(self.app.state()["github"]["rebuild"]["text"], "None yet for this branch")
        self.assertIsNone(self.app._gh_watch)

    def test_a_repository_that_github_does_not_show_is_not_asked_about_again_and_again(self):
        FakeGitHub.mode = "private"
        self.assertEqual((self.step(0), self.asked()), ("full", "P"))
        sent, _ = self.send_more()
        self.assertEqual((self.step(sent + 10.5), self.asked()), ("full", "P"))
        self.assertIsNone(self.app._gh_watch)                               # the answer would be the same each time
        for t in (25, 60, 104, 300, 1000):
            self.assertIsNone(self.step(sent + t))
        self.assertEqual(self.asked(), "")

    def test_a_look_that_does_not_reach_github_is_tried_again_sooner(self):
        good, gh = self.app.github.api, self.app.github
        gh.api = "http://127.0.0.1:9"                                       # nothing answers here
        tried = [t for t in range(0, 1500, 7) if self.step(t, shown=True)]
        self.assertEqual(tried, [0, 63, 189, 490, 1092])                    # after 1, 2, 5 and 10 minutes
        self.assertEqual((self.asked(), gh.asks), ("", 0))                  # none of it reached GitHub, so none of it counts
        self.assertIn("Could not reach GitHub's public information", gh.data["error"])
        gh.api = good
        self.assertIsNone(self.step(1600, shown=True))
        self.assertEqual((self.step(1700, shown=True), self.asked()), ("full", "PR"))
        self.assertEqual((gh.data["error"], gh.misses), (None, 0))
        self.assertIsNone(self.step(2200, shown=True))                      # and every ten minutes again
        self.assertEqual(self.step(2301, shown=True), "full")

    def test_the_report_says_how_often_the_panel_asked(self):
        FakeGitHub.left = 40
        self.step(0)
        rep = self.app.report()
        self.assertIn("this panel asked 2 time(s) in the last hour, 2 since it started", rep)
        self.assertIn("GitHub's count for this internet address: 38 of 60 left until", rep)
        self.assertIn("pull requests and rebuilds last read: " + time.strftime("%H:%M:%S", time.localtime(self.t0)), rep)


@unittest.skipUnless(shutil.which("curl"), "curl is not installed")
class SignedTests(GitHubCase):
    """Readings signed with the GitHub token that Git keeps (version 0.9.2).  Signed, a reading is
    counted for the person, 5,000 an hour, and not for the internet address, 60 an hour for everyone
    there.  The token of these tests is made up, and Git keeps it in a file of the test."""

    TOKEN = "ghp_" + "panelTest0123456789abcdefghijklmnopqr"[:36]

    def setUp(self):
        super().setUp()
        self.app._gh_watch = None
        self.t0 = time.time()
        # The empty first entry makes Git forget every helper that this computer has, so that no
        # test can ever ask a keychain for a real token.
        self.creds = os.path.join(self.sb.tmp, "git-credentials")
        sh(["git", "config", "--add", "credential.helper", ""], self.sb.work)
        sh(["git", "config", "--add", "credential.helper", "store --file=" + self.creds], self.sb.work)
        self.keep(self.TOKEN)
        FakeGitHub.good = self.TOKEN
        self.app.github.may_sign = lambda: True             # (the stand-in is not api.github.com)
        self.ran = []
        real = panel.run
        def spy(argv, *a, **kw):
            self.ran.append(" ".join(argv) + " | " + str(kw.get("shown")))
            return real(argv, *a, **kw)
        panel.run = spy
        self.addCleanup(setattr, panel, "run", real)

    def keep(self, token):
        """What Git keeps as the sign-in for github.com."""
        with open(self.creds, "w") as f:
            f.write("https://someone:%s@github.com\n" % token if token else "")

    def test_the_token_goes_to_github_and_nowhere_else(self):
        self.assertEqual((self.step(0, shown=True), self.asked()), ("full", "PR"))
        self.assertEqual(FakeGitHub.auth, ["Bearer " + self.TOKEN] * 2)
        v = self.app.state()["github"]
        self.assertEqual((v["signed"], v["unsigned_why"], v["sign_note"], v["error"]), (True, None, None, None))
        self.assertEqual((v["count"]["of"], v["count"]["left"], v["idle"]), (5000, 4998, panel.GH_IDLE_AMPLE))
        self.send_more()
        self.app.do_action({"name": "get"})
        self.step(60, shown=True)
        # Git was asked for it, and curl was given it, but not on their command lines;
        asked_git = [r for r in self.ran if "credential fill" in r]
        curls = [r for r in self.ran if r.startswith("curl ")]
        self.assertTrue(asked_git and len(curls) >= 3 and all(" -K - " in c for c in curls), self.ran)
        # and it is in nothing that the panel shows, reports or keeps.
        told = json.dumps(self.app.state()) + self.app.report() + repr(self.ran) + repr(list(self.app.errors)) + repr(self.app.github.data)
        told += repr(vars(self.app.github)) + repr(list(self.app._looks))
        for part in (self.TOKEN, self.TOKEN[4:24], self.TOKEN[-16:]):
            self.assertNotIn(part, told)
        holding = []
        for folder in (self.sb.tmp, PANEL_DIR):
            for base, _, names in os.walk(folder):
                for name in names:
                    with open(os.path.join(base, name), "rb") as f:
                        if self.TOKEN.encode() in f.read():
                            holding.append(os.path.join(base, name))
        self.assertEqual(holding, [self.creds])
        # curl's answers were in a folder of their own, which is gone; the panel's notes of where it runs do not hold it.
        tmp = tempfile.gettempdir()
        mine = [os.path.join(tmp, d) for d in os.listdir(tmp) if d.startswith("lean-panel-")]
        self.assertEqual([d for d in mine if os.path.isdir(d)], [])
        for path in mine:
            with open(path, "rb") as f:
                self.assertNotIn(self.TOKEN.encode(), f.read(), path)
        rep = self.app.report()
        self.assertIn("Signed with the token that Git keeps: yes", rep)
        self.assertIn("pull requests and rebuilds  (the panel started)  ok", rep)
        self.assertIn("pull requests 200 signed", rep)

    def test_only_github_itself_is_given_the_token(self):
        gh = panel.GitHub(self.app)
        for api, ok in (("https://api.github.com", True), ("https://api.github.com:443", True), ("https://API.github.com", True),
                        ("http://api.github.com", False), ("https://api.github.com:8443", False),
                        ("https://api.github.com.example.org", False), ("https://example.org/api.github.com", False),
                        ("https://api.github.com@example.org", False), ("https://github.com", False),
                        ("http://127.0.0.1:8000", False), ("https://localhost", False), ("", False)):
            gh.api = api
            self.assertEqual(gh.may_sign(), ok, api)
        # A panel that reads from elsewhere (as every other test here does) never asks Git for the token.
        del self.app.github.may_sign
        self.assertEqual((self.step(0, shown=True), self.asked()), ("full", "PR"))
        self.assertEqual(FakeGitHub.auth, [None, None])
        self.assertEqual([r for r in self.ran if "credential" in r], [])
        v = self.app.state()["github"]
        self.assertEqual((v["signed"], v["unsigned_why"]), (False, "This panel does not read from api.github.com."))

    def test_git_is_asked_as_git_asks_itself(self):
        # Git keeps the tokens of two people.  Which one is the project's depends on its address.
        other = "ghp_" + "secondPerson0123456789abcdefghijklmnopq"[:36]
        with open(self.creds, "w") as f:
            f.write("https://someone:%s@github.com\nhttps://larry-s:%s@github.com\n" % (self.TOKEN, other))
        put = []
        spy = panel.run
        def listen(argv, *a, **kw):
            if "credential" in argv:
                put.append((kw.get("stdin") or b"").decode())
            return spy(argv, *a, **kw)
        panel.run = listen
        self.addCleanup(setattr, panel, "run", spy)
        gh, now = self.app.github, time.time()
        self.assertEqual(gh._token(now), self.TOKEN)                 # the address names nobody: Git's first
        self.assertEqual(put[-1], "protocol=https\nhost=github.com\npath=o/r.git\n\n")
        self.app.git.remote_url = lambda: "https://larry-s@github.com/o/r.git"
        self.assertEqual(gh._token(now), other)                      # the address names a person: that person's
        self.assertEqual(put[-1], "protocol=https\nhost=github.com\nusername=larry-s\npath=o/r.git\n\n")
        # A token or a password written into the address is not passed on as a name.
        for url in ("https://%s@github.com/o/r.git" % self.TOKEN, "https://larry-s:%s@github.com/o/r.git" % self.TOKEN,
                    "https://a%0Ab@github.com/o/r.git", "git@github.com:o/r.git", "https://larry-s@example.org/github.com/o/r.git"):
            self.app.git.remote_url = lambda url=url: url
            gh._token(now)
            self.assertNotIn("username=", put[-1], url)
            self.assertNotIn(self.TOKEN, put[-1], url)

    def test_a_message_from_curl_cannot_carry_the_token(self):
        # curl does not repeat what it is given.  Were it ever to (a setting of the person's own, say),
        # the token would still not get into the panel's message, its page or its report.
        real = panel.run
        def loud(argv, *a, **kw):
            if argv[0] == "curl":
                given = (kw.get("stdin") or b"").decode().strip()
                return {"argv": argv, "shown": "curl", "code": 7, "out": "", "timed_out": False, "seconds": 0.1,
                        "err": "curl: (7) Failed to connect\n> " + given}
            return real(argv, *a, **kw)
        panel.run = loud
        self.addCleanup(setattr, panel, "run", real)
        self.step(0, shown=True)
        v = self.app.state()["github"]
        self.assertIn("Could not reach GitHub's public information", v["error"])
        self.assertIn("Bearer (the token)", v["error"])
        told = json.dumps(self.app.state()) + self.app.report() + repr(list(self.app.errors)) + repr(list(self.app._looks))
        self.assertNotIn(self.TOKEN, told)
        self.assertNotIn(self.TOKEN[4:24], told)

    def test_without_a_token_the_readings_go_unsigned(self):
        self.keep(None)
        FakeGitHub.left = 60
        self.assertEqual((self.step(0, shown=True), self.asked()), ("full", "PR"))
        self.assertEqual(FakeGitHub.auth, [None, None])
        v = self.app.state()["github"]
        self.assertEqual((v["signed"], v["unsigned_why"], v["sign_note"]), (False, "Git keeps no GitHub token on this Mac.", None))
        self.assertEqual((v["count"]["of"], v["idle"], v["pr"]["number"]), (60, panel.GH_IDLE, 7))
        self.assertIn("Signed with the token that Git keeps: no. Git keeps no GitHub token on this Mac.", self.app.report())
        self.assertIsNone(self.step(300, shown=True))                       # and it reads as sparingly as before
        self.keep(self.TOKEN)                                               # the token arrives (the first Send, say)
        del FakeGitHub.auth[:]
        self.assertEqual(self.step(601, shown=True), "full")
        self.assertEqual(FakeGitHub.auth, ["Bearer " + self.TOKEN] * 2)
        self.assertTrue(self.app.state()["github"]["signed"])
        self.keep("not a token: it has spaces")
        del FakeGitHub.auth[:]
        self.assertEqual(self.step(800, shown=True), "full")
        self.assertEqual(FakeGitHub.auth, [None, None])
        v = self.app.state()["github"]
        self.assertIn("does not look like a token", v["unsigned_why"])
        self.assertEqual(v["sign_note"], v["unsigned_why"])                 # that one the person should see

    def test_a_sign_in_that_github_refuses(self):
        self.keep("ghp_" + "x" * 36)                                        # an expired token, say
        self.assertEqual((self.step(0, shown=True), self.asked()), ("full", "PPR"))
        self.assertEqual(FakeGitHub.auth, ["Bearer ghp_" + "x" * 36, None, None])       # offered once, then read without
        v = self.app.state()["github"]
        self.assertEqual((v["signed"], v["error"], v["pr"]["number"]), (False, None, 7))
        self.assertEqual(v["sign_note"], "GitHub refused the sign-in that Git keeps for it (the token may have expired). "
                                         "The panel reads without it until Git keeps another token.")
        # The refused token is not offered again, however long the panel runs: GitHub shuts out for a
        # while whoever keeps coming with a wrong sign-in.
        del FakeGitHub.auth[:]
        for t in (700, 1400, 5000):
            self.assertEqual(self.step(t, shown=True), "full")
        self.assertEqual(FakeGitHub.auth, [None] * 6)
        self.assertNotIn("x" * 12, repr(vars(self.app.github)) + self.app.report() + json.dumps(self.app.state()))
        self.keep(self.TOKEN)                                               # a new token is stored
        del FakeGitHub.auth[:]
        self.assertEqual(self.step(5700, shown=True), "full")
        self.assertEqual(FakeGitHub.auth, ["Bearer " + self.TOKEN] * 2)
        v = self.app.state()["github"]
        self.assertEqual((v["signed"], v["sign_note"], v["unsigned_why"]), (True, None, None))

    def test_githubs_limit_is_not_taken_for_a_refused_sign_in(self):
        FakeGitHub.signed_left = 1
        self.assertEqual((self.step(0, shown=True), self.asked()), ("full", "PR"))      # the second question is refused
        gh = self.app.github
        self.assertEqual(gh.sign_off_until, 0)
        self.assertIn("5000 times an hour for one signed-in person. This hour's readings are used up.", gh.data["error"])
        self.assertAlmostEqual(gh.wait_until - self.t0, 3602, delta=2)
        self.assertEqual(FakeGitHub.auth, ["Bearer " + self.TOKEN] * 2)     # and nothing was tried without the sign-in

    def test_with_a_sign_in_the_panel_looks_more_often(self):
        self.assertEqual(self.step(0, shown=True), "full")
        self.assertTrue(self.app.github.ample(self.t0 + 1))
        self.assertIsNone(self.step(100, shown=True))
        self.assertEqual(self.step(121, shown=True), "full")                # every two minutes, not every ten
        self.assertIsNone(self.step(126, shown=True, back=True))
        self.assertEqual(self.step(132, shown=True, back=True), "full")     # back on the page: after ten seconds
        self.assertEqual(self.step(145, shown=True, back=2), "full")        # back from GitHub's own page:
        self.assertIsNone(self.step(160, shown=True))
        self.assertEqual(self.step(176), "full")                            # once more half a minute later
        self.assertIn("(once more after the return from GitHub's page)", self.app.report())
        self.app.do_action({"name": "get"})
        self.assertIsNone(self.step(179))
        self.app.do_action({"name": "get"})
        self.assertEqual(self.step(182), "full")
        self.asked()
        sent, _ = self.send_more(at=300)
        self.assertEqual(self.app._gh_watch["times"][:4] + self.app._gh_watch["times"][17:20], [10, 20, 30, 40, 180, 210, 240])
        FakeGitHub.sha, FakeGitHub.mode = sh(["git", "rev-parse", "HEAD"], self.sb.work).strip(), "running"
        looks = [t for t in (k * 0.7 for k in range(1, 60)) if self.step(sent + t) == "runs"]
        self.assertEqual([round(t / 10) for t in looks], [1, 2, 3, 4])      # every ten seconds while it runs
        FakeGitHub.mode = "normal"
        self.assertEqual(self.step(sent + 51), "runs")
        self.assertIsNone(self.app._gh_watch)
        self.assertEqual(self.asked(), "RRRRR")
        self.assertIn("following the rebuild of", self.app.report())
        # With the allowance nearly spent, sparing again.
        FakeGitHub.signed_left = 150
        self.assertEqual(self.step(600, shown=True), "full")
        self.assertFalse(self.app.github.ample(self.t0 + 601))
        self.assertIsNone(self.step(800, shown=True))
        self.assertEqual(self.app.state()["github"]["idle"], panel.GH_IDLE)

    def test_git_that_does_not_answer(self):
        real = panel.run
        def slow(argv, *a, **kw):
            if "credential" in argv:
                self.ran.append("git credential fill (no answer)")
                return {"argv": argv, "shown": "git credential fill", "code": -9, "out": "", "err": "", "timed_out": True, "seconds": 10.0}
            return real(argv, *a, **kw)
        panel.run = slow
        self.assertEqual((self.step(0, shown=True), self.asked()), ("full", "PR"))
        self.assertEqual(FakeGitHub.auth, [None, None])
        v = self.app.state()["github"]
        self.assertEqual((v["signed"], v["error"]), (False, None))
        self.assertIn("Git did not answer when the panel asked it for the GitHub token.", v["sign_note"])
        self.assertEqual(self.step(700, shown=True), "full")
        self.assertEqual(len([r for r in self.ran if "credential" in r]), 1)            # not asked again for a quarter of an hour
        self.assertEqual(self.step(1400, shown=True), "full")
        self.assertEqual(len([r for r in self.ran if "credential" in r]), 2)

    def test_a_private_repository_is_shown_to_the_sign_in(self):
        FakeGitHub.mode = "private"
        self.assertEqual((self.step(0, shown=True), self.asked()), ("full", "PR"))
        v = self.app.state()["github"]
        self.assertEqual((v["signed"], v["error"], v["pr"]["number"], v["rebuild"]["state"]), (True, None, 7, "passed"))
        self.keep(None)
        self.assertEqual(self.step(200, shown=True), "full")
        self.assertIn("GitHub does not show this repository without a sign-in", self.app.github.data["error"])


class RunTests(unittest.TestCase):
    def test_a_program_is_given_its_standard_input_and_no_record_holds_it(self):
        r = panel.run([sys.executable, "-c", "import sys; print(sys.stdin.read().upper())"], tempfile.gettempdir(), stdin=b"quiet words")
        self.assertEqual((r["code"], r["out"].strip()), (0, "QUIET WORDS"))
        self.assertNotIn("quiet", (repr(r["argv"]) + r["shown"]).lower())
        r = panel.run([sys.executable, "-c", "import sys; print(len(sys.stdin.read()))"], tempfile.gettempdir())
        self.assertEqual(r["out"].strip(), "0")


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

    def test_the_page_says_when_it_is_shown(self):
        # Of its own accord the panel reads GitHub's public information only while its page is shown.
        self.app._page_shown = 0
        self.assertEqual(self.call("/api/state")[0], 200)
        self.assertEqual(self.app._page_shown, 0)
        self.assertEqual(self.call("/api/state?shown=1&back=2&file=Preview.lean")[0], 200)
        self.assertAlmostEqual(self.app._page_shown, time.time(), delta=5)

    def test_report(self):
        code, r = self.call("/api/report")
        self.assertEqual(code, 200)
        for word in ("Lean panel report", "Branch main", "git status --short --branch", "Recent actions"):
            self.assertIn(word, r["report"])

    def test_the_routes_of_version_0_9_3(self):
        code, p = self.call("/api/newfile/plan?path=" + urllib.parse.quote("Preview/RightGroup.lean"))
        self.assertEqual((code, p["ok"], p["imports"]), (200, True, {"file": "Preview.lean", "line": "import Preview.RightGroup"}))
        code, p = self.call("/api/newfile/plan")
        self.assertEqual((code, p["ok"], p["unfinished"]), (200, False, True))
        code, p = self.call("/api/log/today")
        self.assertEqual((code, p["exists"], p["path"]), (200, False, "log/%s-larry.md" % time.strftime("%Y-%m-%d")))
        self.assertEqual(self.call("/api/newfile/plan?path=x.md", key=False)[0], 403)
        # the place of the cursor is two whole numbers
        for body in ({"path": "Preview.lean", "version": 1, "line": "3", "col": 0}, {"path": "Preview.lean", "version": 1, "line": 1},
                     {"path": "Preview.lean", "version": 1, "line": True, "col": 0}, {"path": "Preview.lean", "version": 1, "line": 1.5, "col": 0}):
            self.assertEqual(self.call("/api/lean/about", body)[0], 400, body)
        self.assertEqual(self.call("/api/lean/about", {"path": "Preview.lean", "version": 1, "line": 0, "col": 0}, key=False)[0], 403)
        # Lean has not been shown the file: the page is told to ask again, and Lean is not started for it
        code, r = self.call("/api/lean/about", {"path": "Preview.lean", "version": 1, "line": 0, "col": 0})
        self.assertEqual((code, r), (200, {"stale": True}))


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


SQUARE = """import Preview.LeftGroup

/-! Squares, for a trial of the review. -/

namespace Preview

universe u

variable {G : Type u} [Op G]

/-- The square of an element. -/
def sq (x : G) : G := x ⊗ x

/-- An element that is its own square is the identity. -/
theorem sq_eq_self
    (assoc : ∀ a b c : G, (a ⊗ b) ⊗ c = a ⊗ (b ⊗ c))
    (e : G)
    (left_id : ∀ g : G, e ⊗ g = g)
    (left_inv : ∀ g : G, ∃ g' : G, g' ⊗ g = e)
    (x : G) (hx : sq x = x) :
    x = e :=
  idempotent_eq_e assoc e left_id left_inv x hx

/-- The identity is its own square. -/
theorem sq_e (e : G) (left_id : ∀ g : G, e ⊗ g = g) : sq e = e :=
  left_id e

end Preview
"""


@unittest.skipUnless(HAVE_LAKE, "Lean (the program lake) is not installed")
class ReviewLeanTests(unittest.TestCase):
    """Version 0.9.4: the review, with Lean itself listing the results."""

    def setUp(self):
        self.sb = Sandbox(with_project=True)
        self.app = panel.App(self.sb.work)

    def tearDown(self):
        self.app.shutdown()
        self.sb.close()

    def review(self):
        r = self.app.do_action({"name": "review"})
        self.assertTrue(r["ok"], r["summary"])
        self.assertEqual(self.app.errors, collections.deque(maxlen=20))
        return r, r["review"]

    def swap(self, path, old, new):
        text = self.sb.read(path)
        self.assertEqual(text.count(old), 1, (path, old))
        self.sb.write(path, text.replace(old, new))

    def names(self, d, key):
        return [x["name"] or x["short"] for x in d["changes"][key]]

    def test_main_then_a_branch_then_changes(self):
        work = self.sb.work
        # ---- main as it stands: nothing to compare, every result listed, and the listing kept ----
        r, d = self.review()
        self.assertEqual(r["summary"], "Review made of the project: 7 results. No proof is missing.")
        self.assertEqual((d["mode"], d["base"], d["changes"], d["listed"], d["built"], d["kept"], d["total"]), ("none", None, None, True, True, True, 7))
        self.assertEqual(dict(d["counts"]), {"class": 1, "field": 1, "notation": 1, "theorem": 4})
        every = d["every"][0]
        self.assertEqual((len(d["every"]), every["path"]), (1, "Preview/LeftGroup.lean"))
        self.assertEqual([(x["kind"], x["name"], x["line"], x["state"]) for x in every["results"]], [
            ("class", "Preview.Op", 18, "Complete · no axioms"), ("field", "Preview.Op.op", 20, "Complete · no axioms"),
            ("notation", None, 22, ""), ("theorem", "Preview.idempotent_eq_e", 27, "Proved · no axioms"),
            ("theorem", "Preview.left_inv_is_right_inv", 43, "Proved · no axioms"), ("theorem", "Preview.e_is_right_id", 59, "Proved · no axioms"),
            ("theorem", "Preview.left_group", 75, "Proved · no axioms")])
        first = every["results"][3]
        # the statement as Lean reads it: the variables of the file written out, the names of its own namespace short
        self.assertTrue(first["sig"].startswith("Preview.idempotent_eq_e.{u} {G : Type u} [Op G] (assoc : ∀ (a b c : G), a ⊗ b ⊗ c = a ⊗ (b ⊗ c))"), first["sig"])
        self.assertTrue(first["sig"].endswith("(hx : x ⊗ x = x) : x = e"))
        self.assertEqual(first["doc"], "Lemma 1.  If `x ⊗ x = x` then `x = e`.")
        self.assertEqual(every["results"][2]["sig"], 'infixl:70 " ⊗ " => Op.op')
        self.assertEqual([l["kind"] for l in d["state"]][:3], ["ok", "ok", "info"])
        self.assertIn("This is main as it stands on this Mac.", d["state"][2]["text"])
        self.assertEqual((d["waiting"], d["flags"], d["axioms"]["text"]), ([], [], "No result rests on an axiom."))
        self.assertIn("## Every result of the project (7)", d["text"])
        # what was run: Lean's check, then the panel's own Lean program; and nothing of it is left in the project
        cmds = [c["cmd"] for c in r["state"]["activity"][-1]["commands"]]
        self.assertEqual(cmds[0], "lake build")
        self.assertTrue(cmds[1].startswith("lake env lean PanelReview.lean"), cmds)
        self.assertEqual(sh(["git", "status", "--porcelain"], work), "")
        self.assertFalse([x for x in os.listdir(tempfile.gettempdir()) if x.startswith("lean-panel-review-") and
                          os.path.isdir(os.path.join(tempfile.gettempdir(), x)) and "PanelReview.lean" in os.listdir(os.path.join(tempfile.gettempdir(), x))])
        rv = panel.Review(self.app)
        self.assertIsNotNone(rv.kept(rv.tree_of("HEAD")))

        # ---- a branch that adds a file and a lemma: compared as Lean holds the results ----
        sh(["git", "checkout", "-q", "-b", "squares"], work)
        self.sb.write("Preview/Square.lean", SQUARE)
        self.swap("Preview.lean", "import Preview.LeftGroup\n", "import Preview.LeftGroup\nimport Preview.Square\n")
        self.swap("Preview/LeftGroup.lean", "/-- Theorem.  A semigroup with a left identity",
                  "/-- Lemma 4.  A left identity and a right identity are equal. -/\n"
                  "theorem left_id_unique (e e' : G) (h : ∀ g : G, e ⊗ g = g) (h' : ∀ g : G, g ⊗ e' = g) : e = e' := by\n"
                  "  calc e = e ⊗ e' := (h' e).symm\n    _ = e' := h e'\n\n/-- Theorem.  A semigroup with a left identity")
        sh(["git", "add", "-A"], work)
        sh(["git", "commit", "-q", "-m", "Squares"], work)
        r, d = self.review()
        self.assertEqual(r["summary"], "Review made of the branch squares against main: 11 results (4 new). No proof is missing.")
        self.assertEqual((d["mode"], d["kept"], d["changes"]["exact"]), ("exact", True, True))
        self.assertEqual(self.names(d, "added"), ["Preview.left_id_unique", "Preview.sq", "Preview.sq_eq_self", "Preview.sq_e"])
        self.assertEqual([len(d["changes"][k]) for k in ("changed", "rests", "removed", "quiet", "comments")], [0, 0, 0, 0, 0])
        # the lines between the results are not lost: the import, and the frame of the new file
        lines = {f["path"]: [l for p in f["places"] for l in p["plus"]] for f in d["changes"]["lines"]}
        self.assertEqual(lines["Preview.lean"], ["import Preview.Square"])
        self.assertEqual(lines["Preview/Square.lean"], ["import Preview.LeftGroup", "/-! Squares, for a trial of the review. -/", "namespace Preview",
                                                        "universe u", "variable {G : Type u} [Op G]", "end Preview"])
        self.assertNotIn("Preview/LeftGroup.lean", lines)
        self.assertIn("Compared with main where this branch left it", d["state"][2]["text"])
        self.assertTrue(any(l["text"] == "This branch is on this Mac only. GitHub does not have it." for l in d["state"]))
        base_tree = rv.tree_of("HEAD")
        # the branch goes into main, as GitHub would merge it: main then holds what the branch held, and its listing serves
        sh(["git", "checkout", "-q", "main"], work)
        sh(["git", "merge", "-q", "--no-ff", "-m", "Merge squares", "squares"], work)
        sh(["git", "push", "-q", "origin", "main"], work)
        self.assertEqual(rv.tree_of("HEAD"), base_tree)
        # the branch itself, once it is in main: nothing of its own is left to compare
        sh(["git", "checkout", "-q", "squares"], work)
        r, d = self.review()
        self.assertEqual((d["mode"], d["changes"], d["total"]), ("none", None, 11))
        said = " ".join(l["text"] for l in d["state"])
        self.assertIn("This branch holds nothing that main does not hold.", said)
        self.assertIn("main has moved on by 1 change since. This page lists the branch, not main.", said)
        sh(["git", "checkout", "-q", "main"], work)

        # ---- further changes, not recorded: a definition, a statement, a proof, a comment, a result taken out ----
        self.swap("Preview/Square.lean", "def sq (x : G) : G := x ⊗ x\n", "def sq (x : G) : G := x ⊗ x ⊗ x\n")
        self.swap("Preview/Square.lean", "  idempotent_eq_e assoc e left_id left_inv x hx\n", "  sorry\n")
        text = self.sb.read("Preview/Square.lean")
        self.sb.write("Preview/Square.lean", text[:text.index("/-- The identity is its own square. -/")] + text[text.index("end Preview"):])
        self.swap("Preview/Square.lean", "universe u\n", "universe u\n\nset_option autoImplicit false\n")
        self.swap("Preview/LeftGroup.lean", ": e = e' := by\n  calc e = e ⊗ e' := (h' e).symm\n    _ = e' := h e'\n",
                  ": e' = e := by\n  calc e' = e ⊗ e' := (h e').symm\n    _ = e := h' e\n")
        self.swap("Preview/LeftGroup.lean", "    _ = g                    := left_id g\n", "    _ = g                    := by rw [left_id g]\n")
        self.swap("Preview/LeftGroup.lean", "/-- Lemma 2.  A left inverse is also a right inverse. -/", "/-- Lemma 2.  Every left inverse is a right inverse. -/")
        r, d = self.review()
        c = d["changes"]
        self.assertEqual((d["mode"], d["kept"], c["exact"]), ("exact", False, True))
        self.assertEqual(r["summary"], "Review made of the project: 10 results (2 changed, 1 resting on a change, 1 removed). 1 not finished.")
        self.assertEqual(self.names(d, "changed"), ["Preview.left_id_unique", "Preview.sq"])
        unique, sq = c["changed"]
        self.assertEqual((unique["what"], unique["before"]["sig"].endswith(": e = e'"), unique["sig"].endswith(": e' = e")), ("statement", True, True))
        self.assertEqual((sq["what"], sq["before"]["sig"] == sq["sig"], sq["used_by"]), ("body", True, ["Preview.sq_eq_self"]))
        self.assertEqual(sq["places"][0]["minus"], ["def sq (x : G) : G := x ⊗ x"])
        self.assertEqual(sq["places"][0]["plus"], ["def sq (x : G) : G := x ⊗ x ⊗ x"])
        self.assertEqual([(x["name"], x["why"], x["state"]) for x in c["rests"]], [("Preview.sq_eq_self", ["Preview.sq"], "Open: proof missing")])
        self.assertEqual(self.names(d, "removed"), ["Preview.sq_e"])
        self.assertEqual(c["quiet"], [{"name": "Preview.e_is_right_id", "path": "Preview/LeftGroup.lean", "line": 59, "what": "proof"}])
        self.assertEqual([(m["name"], m["before"], m["after"]) for m in c["comments"]],
                         [("Preview.left_inv_is_right_inv", "Lemma 2.  A left inverse is also a right inverse.", "Lemma 2.  Every left inverse is a right inverse.")])
        self.assertEqual([(f["path"], [p["plus"] for p in f["places"]]) for f in c["lines"]], [("Preview/Square.lean", [["set_option autoImplicit false"]])])
        self.assertEqual([(x["name"], x["state"]) for x in d["waiting"]], [("Preview.sq_eq_self", "Open: proof missing")])
        self.assertEqual([f["items"] for f in d["flags"] if "set_option" in f["text"]], [["Preview/Square.lean, line 9: set_option autoImplicit false"]])
        said = " ".join(l["text"] for l in d["state"])
        self.assertIn("1 result is not finished", said)
        self.assertIn("2 files on this Mac are changed and not recorded.", said)
        self.assertIn("Compared with main as last recorded", said)
        for piece in ("### Changed (2)", "Now, as Lean reads it:", "Before, as Lean read it:", "Lean prints its statement as before. What changed is its body",
                      "These rest on it, their wording unchanged: `Preview.sq_eq_self`.", "It rests on: `Preview.sq`.", "### Removed (1)",
                      "Proof changed, statement the same: `Preview.e_is_right_id`.", "+set_option autoImplicit false",
                      "- `Preview.sq_eq_self` (Preview/Square.lean, line 17): Open: proof missing"):
            self.assertIn(piece, d["text"])

        # ---- the same, when Lean's reading of main is not kept: by the text, and said so ----
        os.unlink(os.path.join(rv.keep_dir(), "%s-f%d.json" % (base_tree, panel.REVIEW_FORMAT)))
        r, d = self.review()
        c = d["changes"]
        self.assertEqual((d["mode"], c["exact"]), ("text", False))
        self.assertEqual(self.names(d, "changed"), ["Preview.left_id_unique", "Preview.sq"])
        self.assertEqual([x["what"] for x in c["changed"]], ["text", "text"])
        self.assertEqual([(x["name"], x["why"]) for x in c["rests"]], [("Preview.sq_eq_self", ["Preview.sq"])])
        self.assertEqual(self.names(d, "removed"), ["sq_e"])
        self.assertEqual([q["name"] for q in c["quiet"]], ["Preview.e_is_right_id"])
        self.assertEqual([m["name"] for m in c["comments"]], ["Preview.left_inv_is_right_inv"])
        self.assertTrue(any(l["kind"] == "warn" and "by the text of the files only" in l["text"] and "For the exact comparison:" in l["text"] for l in d["state"]))

        # ---- a variable line alone: no statement is touched, and Lean reads three of them differently ----
        sh(["git", "checkout", "-q", "--", "."], work)
        r, d = self.review()                                         # main once more, clean: its listing is kept again
        self.assertEqual((d["mode"], d["kept"], d["total"]), ("none", True, 11))
        self.swap("Preview/Square.lean", "variable {G : Type u} [Op G]\n", "variable {G : Type} [Op G]\n")
        r, d = self.review()
        c = d["changes"]
        self.assertEqual((d["mode"], self.names(d, "changed"), [x["what"] for x in c["changed"]]),
                         ("exact", ["Preview.sq", "Preview.sq_eq_self", "Preview.sq_e"], ["statement"] * 3))
        self.assertEqual([x["places"] for x in c["changed"]], [[], [], []])
        self.assertTrue(c["changed"][0]["before"]["sig"].startswith("Preview.sq.{u} {G : Type u}"))
        self.assertTrue(c["changed"][0]["sig"].startswith("Preview.sq {G : Type}"))
        self.assertEqual([(f["path"], f["places"][0]["minus"], f["places"][0]["plus"]) for f in c["lines"]],
                         [("Preview/Square.lean", ["variable {G : Type u} [Op G]"], ["variable {G : Type} [Op G]"])])
        self.assertEqual((c["rests"], c["quiet"], c["removed"], c["added"]), ([], [], [], []))

    def test_what_is_added_above_leaves_the_results_below_as_they_were(self):
        """Lean invents names for bound variables, and they shift when declarations are added above.
        The comparison must not take that for a change."""
        work = self.sb.work
        r, d = self.review()                                          # main, clean: its listing is kept
        self.assertEqual((d["mode"], d["kept"]), ("none", True))
        sh(["git", "checkout", "-q", "-b", "above"], work)
        self.swap("Preview/LeftGroup.lean", "variable {G : Type u} [Op G]\n",
                  "variable {G : Type u} [Op G]\n\n/-- A first remark. -/\ntheorem first_remark (x : G) : x ⊗ x = x ⊗ x := rfl\n\n"
                  "local notation \"𝟙\" => (1 : Nat)\n\ntheorem one_is_one : 𝟙 = 1 := rfl\n\nopen Nat in\ntheorem two : succ 1 = 2 := rfl\n\n"
                  "private theorem kept_here (x : G) : x = x := rfl\n")
        sh(["git", "add", "-A"], work)
        sh(["git", "commit", "-q", "-m", "Things above the rest"], work)
        r, d = self.review()
        c = d["changes"]
        self.assertEqual((d["mode"], c["exact"]), ("exact", True))
        self.assertEqual([(x["kind"], x["name"], x["line"], x["private"]) for x in c["added"]],
                         [("theorem", "Preview.first_remark", 27, False), ("notation", None, 29, False), ("theorem", "Preview.one_is_one", 31, False),
                          ("theorem", "Preview.two", 34, False), ("theorem", "Preview.kept_here", 36, True)])
        # a name that a file keeps to itself is listed too, under the name a person reads, and marked
        kept = c["added"][4]
        self.assertTrue(kept["sig"].startswith("Preview.kept_here.{u} {G : Type u}"), kept["sig"])
        self.assertIn("**private theorem `Preview.kept_here`** (Preview/LeftGroup.lean, line 36)", d["text"])
        self.assertEqual([len(c[k]) for k in ("changed", "rests", "removed", "quiet", "comments")], [0, 0, 0, 0, 0])
        self.assertEqual(r["summary"], "Review made of the branch above against main: 12 results (5 new). No proof is missing.")

    def test_what_lean_does_not_read_and_what_it_cannot_check(self):
        work = self.sb.work
        # a file that nobody imports; an axiom and what rests on it; a line that stops Lean
        os.makedirs(os.path.join(work, "Other"))
        self.sb.write("Other/Alone.lean", "theorem alone : 1 + 1 = 3 := sorry\n")
        self.swap("Preview/LeftGroup.lean", "end Preview\n",
                  "axiom every_element_is_e (e x : G) : x = e\n\ntheorem all_equal (e x y : G) : x = y :=\n"
                  "  (every_element_is_e e x).trans (every_element_is_e e y).symm\n\n"
                  "def one_pos : {n : Nat // n > 0} := ⟨1, by sorry⟩\n\ntheorem uses_one_pos : one_pos.val > 0 := one_pos.property\n\n"
                  "end Preview\n\n#exit\n\ntheorem never_read : False := sorry\n")
        text = self.sb.read("Preview/LeftGroup.lean")
        r, d = self.review()
        self.assertEqual((d["mode"], d["changes"]["exact"], d["total"]), ("text", False, 11))
        states = {x["name"]: x["state"] for f in d["every"] for x in f["results"] if x["name"]}
        # a `sorry` inside a definition is the definition's own, wherever Lean keeps it; what uses the definition rests on it
        self.assertEqual((states["Preview.one_pos"], states["Preview.uses_one_pos"]), ("Open: not finished", "Rests on Preview.one_pos"))
        self.assertEqual([(x["name"], x["state"]) for x in d["waiting"]], [("Preview.one_pos", "Open: not finished"), ("Preview.uses_one_pos", "Rests on Preview.one_pos")])
        self.assertEqual(states["Preview.every_element_is_e"], "Assumed without proof (axiom)")
        self.assertEqual(states["Preview.all_equal"], "Rests on the assumption Preview.every_element_is_e")
        self.assertNotIn("never_read", " ".join(states))
        self.assertNotIn("alone", states)
        self.assertEqual(d["axioms"], {"text": "Some results rest on more than Lean's three standard axioms.", "declared": ["Preview.every_element_is_e"],
                                       "beyond": [{"name": "Preview.all_equal", "axioms": ["Preview.every_element_is_e"]}], "standard": []})
        flags = {f["text"].split(".")[0].split(":")[0]: f["items"] for f in d["flags"]}
        self.assertEqual(flags["Lean files that no other file imports"], ["Other/Alone.lean"])
        self.assertEqual(flags["#exit"], ["Preview/LeftGroup.lean, line %d" % (text[:text.index("#exit")].count("\n") + 1)])
        # the new file is listed among the changed files, and its lines among the changed lines
        self.assertIn(("Other/Alone.lean", "new", "lean"), [(f["path"], f["kind"], f["group"]) for f in d["changes"]["files"]])
        self.assertEqual([p["plus"] for f in d["changes"]["lines"] if f["path"] == "Other/Alone.lean" for p in f["places"]],
                         [["theorem alone : 1 + 1 = 3 := sorry"]])

        # ---- Lean's check fails: no list of results, and the review says so and still shows the changed lines ----
        self.sb.write("Preview/LeftGroup.lean", self.sb.read("Preview/LeftGroup.lean").replace("#exit\n", "this is no Lean\n", 1))
        r, d = self.review()
        self.assertTrue(r["summary"].startswith("Review made, without the list of results: Lean's check of the whole project failed"), r["summary"])
        self.assertEqual((d["built"], d["listed"], d["total"], d["every"], d["axioms"], d["kept"]), (False, False, 0, [], None, False))
        self.assertEqual(d["state"][0]["kind"], "bad")
        self.assertIn("The results cannot be listed until the check passes.", d["state"][0]["text"])
        self.assertTrue(any("this is no Lean" in l for f in d["changes"]["lines"] for p in f["places"] for l in p["plus"]))
        self.assertNotIn("## Every result", d["text"])
        self.assertEqual(len(r["state"]["activity"][-1]["commands"]), 1)                 # lake build alone: the listing was not tried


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
        # where each result begins and ends: line 51 lies in left_inv_is_right_inv and in no other
        self.assertTrue(all(x["start"] <= x["line"] <= x["end"] for x in r["results"]))
        self.assertEqual([x["short"] for x in r["results"] if x["start"] <= 50 <= x["end"]], ["left_inv_is_right_inv"])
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

    def test_what_lean_says_about_a_place(self):
        path = "Preview/LeftGroup.lean"
        text = self.sb.read(path)
        lines = text.split("\n")
        self.check(path, text, line=50)
        v = LeanTests.version

        def about(line1, needle, off=0):
            return self.app.lean.about(path, v, line1 - 1, lines[line1 - 1].index(needle) + off)
        # a name: its statement and the comment written above it
        a = about(51, "idempotent_eq_e", 4)
        self.assertTrue(a["text"].startswith("```lean\nPreview.idempotent_eq_e.{u} {G : Type u} [Op G]"), a)
        self.assertIn("(hx : x ⊗ x = x) : x = e", a["text"])
        self.assertIn("Lemma 1.", a["text"])
        self.assertFalse(a["cut"])
        col = lines[50].index("idempotent_eq_e")
        self.assertEqual(a["range"], {"line": 50, "col": col, "end_line": 50, "end_col": col + len("idempotent_eq_e")})
        # a tactic: Lean's description; a sign: the type of the expression around it
        self.assertIn("tries to match the current goal against the conclusion", about(51, "apply", 1)["text"])
        t = about(52, "⊗")
        self.assertTrue(t["text"].startswith("```lean\nG\n```"), t)
        self.assertEqual((t["range"]["line"], lines[51][t["range"]["col"]:t["range"]["end_col"]]), (51, "g ⊗ g'"))
        # a place Lean says nothing about
        self.assertEqual(about(43, "theorem", 2), {"none": True})
        self.assertEqual(self.app.lean.about(path, v, 100000, 0), {"none": True})
        self.assertEqual(self.app.lean.about(path, v, -1, 0), {"none": True})
        self.assertEqual(self.app.lean.about(path, v, "50", 0), {"none": True})
        # a column beyond the end of the line is the end of the line
        self.assertEqual(self.app.lean.about(path, v, 50, 100000), self.app.lean.about(path, v, 50, len(lines[50])))
        # asked about another text or another file than Lean has, the answer is: ask again
        self.assertEqual(self.app.lean.about(path, v + 1, 50, col), {"stale": True})
        self.assertEqual(self.app.lean.about("Preview.lean", v, 0, 0), {"stale": True})
        # a very long description is cut, and says so
        old = panel.Lean.ABOUT_MAX
        try:
            panel.Lean.ABOUT_MAX = 40
            a = about(51, "idempotent_eq_e", 4)
            self.assertEqual((len(a["text"]), a["cut"]), (40, True))
        finally:
            panel.Lean.ABOUT_MAX = old
        # the lines the panel adds below the text are no part of what is shown
        self.assertNotIn("#print axioms", str(self.app.lean.about(path, v, len(lines) - 1, 0)))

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
