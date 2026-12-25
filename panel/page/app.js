// The page of the Lean project panel.  Plain JavaScript, no framework.
// It only talks to the panel's own program on this computer (see panel.py).
(function () {
  "use strict";

  // ------------------------------------------------------------ small helpers

  const $ = id => document.getElementById(id);

  function el(tag, attrs) {
    const n = document.createElement(tag);
    if (attrs) {
      for (const k in attrs) {
        const v = attrs[k];
        if (v === null || v === undefined || v === false) continue;
        if (k === "class") n.className = v;
        else if (k === "text") n.textContent = v;
        else if (k.slice(0, 2) === "on") n.addEventListener(k.slice(2), v);
        else n.setAttribute(k, v === true ? "" : v);
      }
    }
    for (let i = 2; i < arguments.length; i++) {
      const c = arguments[i];
      if (c === null || c === undefined || c === false) continue;
      n.appendChild(typeof c === "string" ? document.createTextNode(c) : c);
    }
    return n;
  }
  function clear(n) { while (n.firstChild) n.removeChild(n.firstChild); return n; }
  const plural = (n, word) => n + " " + word + (n === 1 ? "" : "s");
  function ago(t, now) {
    const s = Math.max(0, Math.round((now || Date.now() / 1000) - t));
    if (s < 50) return "just now";
    if (s < 3000) return Math.max(1, Math.round(s / 60)) + " min ago";
    return Math.round(s / 3600) + " h ago";
  }
  function clock(t) {
    const d = new Date(t * 1000);
    return String(d.getHours()).padStart(2, "0") + ":" + String(d.getMinutes()).padStart(2, "0");
  }
  function extLink(text, url) {
    if (typeof url !== "string" || url.indexOf("https://") !== 0) return el("span", { text });
    return el("a", { href: url, target: "_blank", rel: "noopener noreferrer", text });
  }

  // ------------------------------------------------------------ state

  const S = {
    st: null, files: [], file: null, saved: "", dirty: false, version: 0,
    leanSent: null, leanBusy: false, leanAgain: false, leanTimer: null, leanView: null, lastLean: null,
    editor: null, abbr: {}, busy: false, down: false, stopped: false, notice: null, noticeTimer: null,
    showActivity: false, pollTimer: null, refreshing: null, noteKind: null, keepMine: null, loading: 0, rev: null,
  };

  let KEY = null;
  (function () {
    const u = new URL(location.href);
    const k = u.searchParams.get("k");
    if (k) {
      KEY = k;
      try { sessionStorage.setItem("leanPanelKey", k); } catch (e) { /* private mode */ }
      u.searchParams.delete("k");
      history.replaceState(null, "", u.pathname + u.search);
    } else {
      try { KEY = sessionStorage.getItem("leanPanelKey"); } catch (e) { /* private mode */ }
    }
  })();

  async function api(path, body) {
    const opt = { headers: { "X-Panel-Key": KEY || "" }, cache: "no-store" };
    if (body !== undefined) {
      opt.method = "POST";
      opt.headers["Content-Type"] = "application/json";
      opt.body = JSON.stringify(body);
    }
    let resp;
    try {
      resp = await fetch(path, opt);
    } catch (e) {
      if (!S.stopped) showDown();
      throw e;
    }
    if (S.down) hideDown();
    let data = null;
    try { data = await resp.json(); } catch (e) { /* not JSON */ }
    if (resp.status === 403) { showStopped("key"); throw new Error("key"); }
    if (!resp.ok) throw new Error((data && data.error) || ("The panel answered with code " + resp.status + "."));
    return data;
  }

  // ------------------------------------------------------------ notices, toast, stopped

  function notice(ok, text) {
    clearTimeout(S.noticeTimer);
    S.notice = text ? { ok, text } : null;
    renderNotice();
    if (ok && text) S.noticeTimer = setTimeout(() => { S.notice = null; renderNotice(); }, 20000);
  }
  function renderNotice() {
    const n = $("notice");
    if (!S.notice) { n.hidden = true; return; }
    clear(n);
    n.className = S.notice.ok ? "ok" : "bad";
    n.appendChild(el("div", { class: "text", text: S.notice.text }));
    n.appendChild(el("button", { type: "button", class: "quiet", text: "Close", onclick: () => notice(true, "") }));
    n.hidden = false;
  }
  let toastTimer = null;
  function toast(text) {
    const t = $("toast");
    t.textContent = text;
    t.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { t.hidden = true; }, 5000);
  }
  function showDown() {
    S.down = true;
    $("lastText").textContent = "The panel's program does not answer. If its Terminal window was closed, start the panel again with Start Panel.command.";
  }
  function hideDown() { S.down = false; }
  function showStopped(why) {
    if (S.stopped) return;
    S.stopped = true;
    clearTimeout(S.pollTimer);
    window.removeEventListener("beforeunload", beforeUnload);
    const text = why === "key"
      ? "This page no longer has the key of a running panel. Start the panel again by double-clicking Start Panel.command; a new page opens by itself. You can close this tab."
      : "The panel has stopped. You can close this tab and the Terminal window. To use the panel again, double-click Start Panel.command.";
    clear(document.body);
    document.body.style.display = "block";
    document.body.appendChild(el("div", { id: "stopped" }, el("h1", { text: "Lean panel" }), el("p", { text })));
  }

  // ------------------------------------------------------------ dialogs and menu

  let dialogClose = null;
  function openDialog(title, content, buttons) {
    return new Promise(resolve => {
      const d = clear($("dialog"));
      const err = el("div", { class: "err" });
      const close = v => { $("overlay").hidden = true; dialogClose = null; resolve(v); };
      dialogClose = () => close(null);
      d.appendChild(el("h1", { text: title }));
      d.appendChild(content);
      d.appendChild(err);
      const row = el("div", { class: "buttons" });
      for (const b of buttons) {
        row.appendChild(el("button", {
          type: "button", class: b.primary ? "primary" : "", text: b.label, "data-dialog": b.id || b.label,
          onclick: async () => {
            err.textContent = "";
            if (!b.check) return close(b.value === undefined ? b.label : b.value);
            const r = await b.check();
            if (typeof r === "string") { err.textContent = r; return; }
            close(r);
          },
        }));
      }
      d.appendChild(row);
      content.addEventListener("input", () => { err.textContent = ""; });
      $("overlay").hidden = false;
      const first = d.querySelector("input[type=text], textarea") || d.querySelector("button.primary") || d.querySelector("button");
      if (first) first.focus();
    });
  }
  document.addEventListener("keydown", e => {
    if (e.key === "Escape") {
      if (dialogClose) dialogClose();
      closeMenu();
    }
    if ((e.metaKey || e.ctrlKey) && e.key === "s") { e.preventDefault(); save(); }
  });
  $("overlay").addEventListener("mousedown", e => { if (e.target === $("overlay") && dialogClose) dialogClose(); });

  function closeMenu() { $("menu").hidden = true; }
  document.addEventListener("mousedown", e => {
    if (!$("menu").hidden && !$("menu").contains(e.target) && e.target !== $("branchBtn")) closeMenu();
  });

  // ------------------------------------------------------------ top of the page

  function chip(label, value, sub, tone, title) {
    const c = el("div", { class: "chip " + (tone || ""), title: title || null });
    c.appendChild(el("div", { class: "k", text: label }));
    const v = el("div", { class: "v" });
    if (typeof value === "string") v.textContent = value; else v.appendChild(value);
    c.appendChild(v);
    if (sub) {
      const s = el("div", { class: "s" });
      if (typeof sub === "string") s.textContent = sub; else s.appendChild(sub);
      c.appendChild(s);
    }
    return c;
  }

  function leanStatusText() {
    const v = S.leanView || (S.st && S.st.lean) || { status: "stopped" };
    if (S.file && !S.file.lean) return { text: "Not a Lean file", tone: "" };
    if (v.status === "ready") {
      if (S.lastLean && !S.lastLean.done) {
        const line = S.lastLean.checking && S.lastLean.checking.line;
        return { text: "Checking" + (line ? " from line " + line : "") + " …", tone: "accent" };
      }
      return { text: "Ready", tone: "ok" };
    }
    if (v.status === "starting") return { text: "Starting …", tone: "accent", title: v.stderr, note: leanStartNote(v.stderr) };
    if (v.status === "failed") return { text: "Did not start", tone: "bad", title: v.detail };
    return { text: "Not running", tone: "", title: v.detail };
  }

  // What Lean's installer last said while Lean starts, in plain words.  On a Mac that does not
  // have the project's version of Lean yet, the first start downloads it, which can take long.
  function leanStartNote(stderr) {
    const lines = String(stderr || "").split("\n").map(s => s.split("\r").pop().trim()).filter(Boolean);
    for (let i = lines.length - 1; i >= 0; i--) {
      if (/\binstalling\b/i.test(lines[i])) return "Unpacking Lean …";
      if (/\bdownloading\b/i.test(lines[i])) return "Downloading Lean for this project (several hundred MB). This can take long.";
    }
    const last = lines.length ? lines[lines.length - 1] : "";
    return last.length > 100 ? last.slice(0, 100) + "…" : last;
  }

  function renderTop() {
    const st = S.st;
    if (!st) return;
    const g = st.git, gh = st.github || {};
    $("projName").textContent = st.project.name;
    document.title = st.project.name + " · Lean panel";
    $("branchBtn").textContent = (g.branch ? "Branch: " + g.branch : "No branch") + " ▾";
    const chips = clear($("chips"));

    // Your Mac
    let tone = "ok", val = "Nothing waiting";
    const n = g.files.length, u = (g.unsent || []).length;
    if (["ok", "diverged", "gone"].indexOf(g.situation.code) < 0) {
      tone = "bad"; val = "Needs attention";
    } else if (n || u) {
      const parts = [];
      if (n) parts.push(plural(n, "file") + " changed, not recorded");
      if (u) parts.push(plural(u, "recorded change") + " not sent");
      tone = "warn"; val = parts.join(" · ");
    } else if (S.dirty) {
      tone = "warn"; val = "Edits not saved yet";
    }
    chips.appendChild(chip("Your Mac", val, S.dirty && (n || u) ? "and edits not saved yet" : "", tone));

    // GitHub
    const lf = g.last_fetch || {};
    tone = ""; let title = null;
    if (!lf.time) val = "Not looked yet";
    else if (!lf.ok) { tone = "warn"; val = "Could not look"; title = lf.text; }
    else if (g.situation.code === "gone") { tone = "warn"; val = "Branch removed there"; }
    else if (g.situation.code === "diverged") { tone = "warn"; val = "Both sides changed"; }
    else if (g.behind > 0) { tone = "accent"; val = plural(g.behind, "new change") + " for you"; }
    else if (!g.on_github) val = "Branch not there yet";
    else { tone = "ok"; val = "Nothing new for you"; }
    chips.appendChild(chip("GitHub", val, lf.time ? "Looked " + ago(lf.time, st.now) : "", tone, title));

    // GitHub's rebuild
    const rb = gh.rebuild || { state: "none", text: "Not known" };
    const missed = gh.unseen === "Could not look";      // the reason is given in the left column
    tone = { passed: "ok", failed: "bad", running: "accent", unknown: missed ? "warn" : "" }[rb.state] || "";
    chips.appendChild(chip("GitHub's rebuild", rb.url ? extLink(rb.text, rb.url) : rb.text,
                           rb.sha ? "of change " + rb.sha : (missed && rb.state === "unknown" ? "Reason at the left, On GitHub" : ""), tone, gh.error || null));

    // Pull request
    if (gh.pr) {
      chips.appendChild(chip("Pull request", extLink("#" + gh.pr.number + (gh.unseen ? ", open when last seen" : " open"), gh.pr.url), gh.pr.title, gh.unseen ? "warn" : "accent"));
    } else {
      const can = gh.compare_url && g.on_github && !g.on_default;
      chips.appendChild(chip("Pull request", gh.unseen || "None for this branch", can ? extLink("Open one on GitHub", gh.compare_url) : "", missed ? "warn" : ""));
    }

    // Lean
    const ls = leanStatusText();
    let sub = null;
    const b = st.build || {};
    if (b.running) sub = "Whole project: checking …";
    else if (b.time) sub = "Whole project: " + (b.ok ? "passed" : "failed") + " at " + clock(b.time);
    if (ls.tone === "bad" || ls.text === "Not running") {
      sub = el("span", null, el("a", { href: "#", text: "Start Lean again", onclick: e => { e.preventDefault(); restartLean(); } }));
    } else if (ls.note) {
      sub = ls.note;
    }
    chips.appendChild(chip("Lean", ls.text, sub, ls.tone, ls.title));

    // Buttons
    const busy = S.busy || !!st.busy;
    document.querySelectorAll("#buttons button[data-act]").forEach(btn => {
      btn.className = (!busy && st.next === btn.getAttribute("data-act")) ? "primary" : "";
      btn.disabled = busy;
    });

    // Banner for situations the panel refuses to touch
    const ban = $("banner");
    const info = st.project;
    let text = "";
    if (g.situation.code === "diverged") {
      text = g.situation.text + " Press Get latest: the panel will offer to put your changes after GitHub's.";
    } else if (g.situation.code !== "ok") {
      text = g.situation.text + (g.situation.code === "gone" ? "" : " Press \"Copy report for Claude\" and paste the report into your chat.");
    } else if (info.mathlib && !info.mathlib_built) {
      text = "This project uses Mathlib, and Mathlib's compiled files are not on this Mac yet. Lean cannot check files that use Mathlib until they are fetched. Ask Claude how (the command is lake exe cache get).";
    }
    ban.className = (g.situation.code === "diverged" || g.situation.code === "ok") ? "warn" : "";
    if (text) { clear(ban).appendChild(el("div", { class: "text", text })); ban.hidden = false; } else ban.hidden = true;
  }

  // ------------------------------------------------------------ left column

  const MARK = { proved: "✓", open: "○", rests: "△", error: "✗", axiom: "△", axioms: "△", unknown: "?" };
  function statusText(r) {
    switch (r.status) {
      case "proved": {
        const how = !r.axioms ? "" : r.axioms.length === 0 ? " · no axioms" : " · standard axioms only";
        return (r.kind === "theorem" ? "Proved" : "Complete") + how;
      }
      case "open": return r.kind === "theorem" ? "Open: proof missing" : "Open: not finished";
      case "rests": return r.uses && r.uses.length ? "Rests on " + r.uses.join(", ") : "Rests on an open result";
      case "error": return "Error";
      case "axiom": return "Assumed without proof (axiom)";
      case "axioms": return "Rests on the assumption " + (r.extra || []).join(", ");
      default: return "Not determined";
    }
  }

  function renderResults() {
    const box = clear($("results"));
    const res = S.lastLean && S.lastLean.results;
    const sum = $("resultsSummary");
    if (!S.file || !S.file.lean) { sum.textContent = S.file ? "Not a Lean file." : ""; return; }
    if (!res) { sum.textContent = "Waiting for Lean …"; return; }
    box.className = (S.lastLean.done && S.lastLean.version === S.version) ? "" : "stale";
    const count = {};
    for (const r of res) count[r.status] = (count[r.status] || 0) + 1;
    const parts = [];
    const good = count.proved || 0;
    if (good) parts.push(good + " complete");
    if (count.open) parts.push(count.open + " open");
    if (count.rests) parts.push(count.rests + " resting on open ones");
    if (count.error) parts.push(plural(count.error, "error"));
    if ((count.axiom || 0) + (count.axioms || 0)) parts.push(((count.axiom || 0) + (count.axioms || 0)) + " assumed or resting on assumptions");
    if (count.unknown) parts.push(count.unknown + " not determined");
    sum.textContent = res.length ? plural(res.length, "result") + ": " + parts.join(", ") + "." : "No named results in this file.";
    for (const r of res) {
      box.appendChild(el("button", { type: "button", class: "item st-" + r.status, title: r.name + " (line " + (r.line + 1) + ")",
                                      onclick: () => S.editor.gotoLine(r.line, 0) },
        el("span", { class: "mark", text: MARK[r.status] || "?" }),
        el("span", null, el("div", { class: "name", text: r.short }), el("div", { class: "sub", text: statusText(r) }))));
    }
  }

  function renderFiles() {
    const box = clear($("files"));
    for (const f of S.files) {
      const cur = S.file && S.file.path === f.path;
      const name = el("span", { class: "name", text: f.path });
      if (f.change) name.appendChild(el("span", { class: "badge", text: f.change === "new" ? "new" : f.change === "deleted" ? "deleted" : "changed" }));
      if (cur && S.dirty) name.appendChild(el("span", { class: "badge", text: "unsaved" }));
      box.appendChild(el("button", { type: "button", class: "item" + (cur ? " current" : ""), onclick: () => openFile(f.path) },
        el("span", { class: "mark", text: f.lean ? "L" : "·" }), name));
    }
    if (!S.files.length) box.appendChild(el("div", { class: "small muted", text: "No text files found." }));
  }

  function commitRow(c) {
    return el("div", { class: "commit" }, el("div", { text: c.subject }),
              el("div", { class: "who", text: c.author + ", " + c.when + " (" + c.sha + ")" }));
  }

  function renderGithub() {
    const st = S.st;
    if (!st) return;
    const g = st.git, gh = st.github || {};
    const box = clear($("github"));
    if (gh.repo) box.appendChild(el("div", { class: "line" }, extLink(gh.repo, gh.url)));
    if (gh.error) box.appendChild(el("div", { class: "line small muted", text: gh.error }));
    if (gh.pr) box.appendChild(el("div", { class: "line" }, "Pull request: ", extLink("#" + gh.pr.number + " " + gh.pr.title, gh.pr.url)));
    else if (gh.compare_url && g.on_github && !g.on_default) {
      box.appendChild(el("div", { class: "line" }, gh.unseen ? "Whether this branch has a pull request was not seen. " : "No pull request for this branch yet. ", extLink("Open one on GitHub", gh.compare_url)));
    }
    for (const p of (gh.prs || [])) {
      if (gh.pr && p.number === gh.pr.number) continue;
      box.appendChild(el("div", { class: "line small" }, "Other pull request: ", extLink("#" + p.number + " " + p.title, p.url), " (branch " + p.head + ")"));
    }
    if (g.incoming && g.incoming.length) {
      box.appendChild(el("div", { class: "line", text: "New on GitHub for this branch (press Get latest):" }));
      g.incoming.forEach(c => box.appendChild(commitRow(c)));
    }
    const others = (g.branches && g.branches.remote_only) || [];
    if (others.length) box.appendChild(el("div", { class: "line small", text: "Branches on GitHub that are not on your Mac: " + others.map(b => b.name).join(", ") + ". Use the Branch button to open one." }));
    const rec = clear($("recent"));
    if (g.unsent && g.unsent.length) rec.appendChild(el("div", { class: "line small", text: "The first " + g.unsent.length + " below " + (g.unsent.length === 1 ? "is" : "are") + " on your Mac only." }));
    (g.recent || []).forEach(c => rec.appendChild(commitRow(c)));
  }

  // ------------------------------------------------------------ bottom: what the panel did

  function renderActivity() {
    const st = S.st;
    if (!st || S.down) return;
    const last = st.activity.length ? st.activity[st.activity.length - 1] : null;
    const t = $("lastText");
    if (st.busy) {
      t.textContent = "Working: " + st.busy.label + " … (" + Math.round(st.now - st.busy.since) + " s)";
    } else if (last) {
      t.textContent = "Last action, " + clock(last.time) + ": " + last.label + ". " + last.summary;
    } else {
      t.textContent = "Nothing done yet. Each button shows here which command it ran and what the command answered.";
    }
    $("activityBtn").textContent = S.showActivity ? "Hide commands" : "Show commands";
    const list = $("activityList");
    list.hidden = !S.showActivity;
    if (!S.showActivity) return;
    clear(list);
    if (st.busy && st.build && st.build.live) list.appendChild(el("pre", { id: "live", text: st.build.live }));
    st.activity.slice().reverse().forEach(e => {
      const a = el("div", { class: "act" });
      a.appendChild(el("div", null, el("span", { class: "t", text: clock(e.time) + "  " }),
                       el("b", { text: e.label }), el("span", { class: e.ok ? "" : "bad", text: "  " + e.summary })));
      e.commands.forEach(c => {
        a.appendChild(el("div", { class: "cmd", text: "$ " + c.cmd + "   (" + (c.code === 0 ? "worked" : "exit " + c.code) + ", " + c.seconds + " s)" }));
        if (c.output) a.appendChild(el("pre", { text: c.output }));
      });
      list.appendChild(a);
    });
  }

  // ------------------------------------------------------------ the file in the editor

  function renderFileBar() {
    const f = S.file;
    $("fileName").textContent = f ? f.path : "No file open";
    const s = $("fileState");
    if (!f) { s.textContent = ""; s.className = "small"; }
    else if (!f.editable) { s.textContent = "Shown only (the panel does not change files of this kind)"; s.className = "small muted"; }
    else if (S.dirty) { s.textContent = "Edited, not saved"; s.className = "small dirty"; }
    else { s.textContent = "Saved"; s.className = "small muted"; }
    $("saveBtn").disabled = !f || !f.editable || !S.dirty;
    $("saveBtn").className = S.dirty ? "primary" : "";
  }

  function setNote(kind, text, buttons) {
    const n = $("fileNote");
    S.noteKind = kind;
    if (!kind) { n.hidden = true; return; }
    clear(n).appendChild(el("span", { text }));
    (buttons || []).forEach(b => n.appendChild(el("button", { type: "button", text: b.label, onclick: b.run })));
    n.hidden = false;
  }

  function onChange() {
    const text = S.editor.getText();
    S.dirty = text !== S.saved;
    S.version++;
    renderFileBar();
    if (S.st) renderTop();
    renderFiles();
    if (S.file && S.file.lean) scheduleLean(350);
  }
  // Which abbreviation types the symbol next to the cursor?  (As VS Code tells on hovering.)
  function symbolHint() {
    if (!S.rev || !S.file || !S.file.lean) return "";
    const st = S.editor.view.state, pos = st.selection.main.head;
    const after = Array.from(st.doc.sliceString(pos, pos + 2))[0];
    const before = Array.from(st.doc.sliceString(Math.max(0, pos - 2), pos)).pop();
    for (const ch of [after, before]) {
      if (ch && S.rev.has(ch)) return " · " + ch + " is typed \\" + S.rev.get(ch);
    }
    return "";
  }

  // The text beside Save.  It is drawn afresh whenever the cursor moves, and also when the panel
  // itself puts another text into the editor: the editor does not report those as a move.
  function showCursor(c) {
    $("cursorPos").textContent = "Line " + (c.line + 1) + ", column " + (c.col + 1) + symbolHint();
  }

  function onCursor(c) {
    showCursor(c);
    if (S.file && S.file.lean && (!S.lastLean || !S.lastLean.goals || S.lastLean.goals.line !== c.line || S.lastLean.version !== S.version)) scheduleLean(120);
  }

  async function loadFile(path, keepCursor) {
    const v0 = S.version, same0 = S.file && S.file.path === path;
    let f;
    S.loading++;
    try { f = await api("/api/file?path=" + encodeURIComponent(path)); } finally { S.loading--; }
    // Typed while the file was being read again?  Then the typing wins; the page will
    // notice that the disk differs and ask.
    if (keepCursor && same0 && S.file && S.file.path === path && S.version !== v0) return;
    const same = S.file && S.file.path === path;
    S.file = f;
    S.saved = f.text;
    S.dirty = false;
    S.version++;
    S.leanSent = null;
    S.keepMine = null;
    if (same && keepCursor) S.editor.replaceText(f.text);
    else { S.editor.load(f.text, f.lean, f.editable); S.lastLean = null; }
    showCursor(S.editor.cursor());
    setNote(null);
    try { localStorage.setItem("leanPanel.last." + (S.st ? S.st.project.root : ""), path); } catch (e) { /* ignore */ }
    renderFileBar(); renderFiles(); renderResults(); renderGoals(); renderMessages();
    if (S.st) renderTop();
    if (f.lean) scheduleLean(0);
    else { api("/api/lean/close", {}).catch(() => {}); S.editor.setMessages([]); }
  }

  async function openFile(path) {
    if (S.file && S.file.path === path) return;
    if (!(await settleUnsaved("open another file", true))) return;
    try { await loadFile(path, false); } catch (e) { notice(false, "Could not open " + path + ": " + e.message); }
  }

  async function save() {
    const f = S.file;
    if (!f || !f.editable || !S.dirty || S.saving) return true;
    S.saving = true;
    const text = S.editor.getText();
    try {
      let r = await api("/api/save", { path: f.path, text, sha: f.sha, eol: f.eol });
      if (r.conflict) {
        const pick = await openDialog("The file changed on disk", el("p", { text: f.path + " was changed by another program since the panel read it. Saving now would overwrite that change." }),
          [{ label: "Cancel", value: null }, { label: "Save mine anyway", value: "force", primary: true }]);
        if (pick !== "force") return false;
        r = await api("/api/save", { path: f.path, text, sha: f.sha, eol: f.eol, force: true });
      }
      if (!r.ok) { notice(false, r.summary); return false; }
      f.sha = r.sha;
      S.saved = text;
      S.dirty = S.editor.getText() !== text;
      setNote(null);
      renderFileBar(); renderFiles();
      refresh();
      return true;
    } catch (e) {
      notice(false, "Not saved: " + e.message);
      return false;
    } finally {
      S.saving = false;
    }
  }

  // Before an action that reads or replaces files: deal with unsaved edits in the editor.
  async function settleUnsaved(what, mayDiscard) {
    if (!S.dirty) return true;
    const buttons = [{ label: "Cancel", value: null }];
    if (mayDiscard) buttons.push({ label: "Discard my unsaved edits", value: "discard" });
    buttons.push({ label: "Save, then continue", value: "save", primary: true });
    const pick = await openDialog("Unsaved edits", el("p", { text: "You have edits in " + S.file.path + " that are not saved yet. What should happen to them before you " + what + "?" }), buttons);
    if (pick === "save") return await save();
    if (pick === "discard") { await loadFile(S.file.path, true); return true; }
    return false;
  }

  // Has the open file vanished from disk?  (Another branch lacks it, or it was removed.)
  function fileGone() {
    const st = S.st, f = S.file;
    return !!(st && f && st.file && st.file.path === f.path && !st.file.exists);
  }

  function goneNote() {
    if (S.noteKind !== "gone") setNote("gone", "This file does not exist on disk any more (another branch, or it was removed). What you see is the last text the panel read.");
  }

  // The file to show when none is asked for: a changed Lean file, else one in a folder, else any.
  function pickFile() {
    const changed = S.files.find(f => f.lean && f.change);
    const deep = S.files.find(f => f.lean && f.path.indexOf("/") >= 0);
    return (changed || deep || S.files.find(f => f.lean) || S.files[0] || {}).path;
  }

  // The open file is gone and held no unsaved edits: open one that exists, and say so.
  async function openInstead() {
    if (S.replacing) return;
    S.replacing = true;
    const gone = S.file.path;
    try {
      await loadFiles();
      renderFiles();
      const next = pickFile();
      if (!next || next === gone) { goneNote(); return; }
      await loadFile(next, false);
      setNote("instead", gone + " is not here any more (another branch, or it was removed). The panel opened " + next + " instead.",
              [{ label: "Close", run: () => setNote(null) }]);
    } catch (e) {
      goneNote();
    } finally {
      S.replacing = false;
    }
  }

  function checkFileOnDisk() {
    const st = S.st, f = S.file;
    if (!st || !f || !st.file || st.file.path !== f.path || S.saving) return;
    if (!st.file.exists) {
      // With unsaved edits the text in the editor is the only copy left: keep it and say so.
      // Without them there is nothing to keep, and the panel shows a file that does exist.
      if (S.dirty) goneNote();
      else openInstead();
      return;
    }
    if (st.file.sha === f.sha || st.file.sha === S.keepMine) { if (S.noteKind === "gone" || S.noteKind === "changed") setNote(null); return; }
    if (!S.dirty) { loadFile(f.path, true).catch(() => {}); return; }
    if (S.noteKind !== "changed") {
      setNote("changed", "This file was changed on disk by another program while you have unsaved edits here.", [
        { label: "Load the version on disk", run: () => loadFile(f.path, true) },
        { label: "Keep mine", run: () => { S.keepMine = st.file.sha; setNote(null); } },
      ]);
    }
  }

  // ------------------------------------------------------------ Lean

  function scheduleLean(delay) {
    clearTimeout(S.leanTimer);
    S.leanTimer = setTimeout(runLean, delay);
  }

  async function runLean() {
    const f = S.file;
    if (!f || !f.lean || S.stopped) return;
    if (fileGone()) return;                  // nothing to ask Lean about
    if (S.leanBusy) { S.leanAgain = true; return; }
    S.leanBusy = true;
    const v = S.version, line = S.editor.cursor().line, path = f.path;
    const body = { path, version: v, line, wait: 6 };
    if (S.leanSent !== v) body.text = S.editor.getText();
    let res = null;
    try { res = await api("/api/lean", body); } catch (e) { /* shown elsewhere */ }
    S.leanBusy = false;
    if (!S.file || S.file.path !== path) { if (S.file && S.file.lean) scheduleLean(0); return; }
    if (!res) { if (!fileGone()) scheduleLean(3000); return; }
    S.leanView = res.lean || S.leanView;
    if (res.need_text) { S.leanSent = null; scheduleLean(0); return; }
    if (!res.stale) {
      S.leanSent = v;
      if (res.done || res.messages) {
        const keep = S.lastLean || {};
        S.lastLean = { version: v, done: !!res.done, checking: res.checking, messages: res.messages || keep.messages || [],
                       results: res.done ? res.results : keep.results, goals: res.done ? res.goals : keep.goals };
        if (v === S.version) S.editor.setMessages(S.lastLean.messages);
      } else if (S.lastLean) {
        S.lastLean.done = false;
        S.lastLean.checking = res.checking;
      } else {
        S.lastLean = { version: v, done: false, checking: res.checking, messages: [], results: null, goals: null };
      }
      renderResults(); renderGoals(); renderMessages();
    }
    if (S.st) renderTop();
    const again = S.leanAgain || S.version !== v || S.editor.cursor().line !== line;
    S.leanAgain = false;
    if (!res.done) scheduleLean(res.lean && res.lean.status !== "ready" ? 1200 : 300);
    else if (again) scheduleLean(0);
  }

  async function restartLean() {
    try { await api("/api/lean/restart", {}); } catch (e) { /* shown elsewhere */ }
    S.leanSent = null;
    S.lastLean = null;
    renderResults(); renderGoals(); renderMessages();
    scheduleLean(300);
  }

  function goalBlock(b, compareWith) {
    const block = el("div", { class: "goalblock" });
    let head = b.title;
    if (b.kind === "tactic" && b.goals.length > 1) head += " · " + b.goals.length + " goals";
    block.appendChild(el("div", { class: "head", text: head }));
    if (b.kind === "note") {
      block.appendChild(el("pre", { class: "muted", text: b.text }));
      return block;
    }
    if (b.kind === "tactic" && b.goals.length === 0) {
      block.appendChild(el("pre", { text: "No goals left: this part is finished." }));
      return block;
    }
    const old = new Set();
    if (compareWith) compareWith.goals.forEach(t => t.split("\n").forEach(l => old.add(l)));
    b.goals.forEach(t => {
      const pre = el("pre");
      t.split("\n").forEach(l => {
        let cls = l.indexOf("⊢") === 0 ? "turn" : l.indexOf("case ") === 0 ? "case" : "";
        if (compareWith && !old.has(l)) cls += " new";
        pre.appendChild(el("div", { class: cls.trim(), text: l || " " }));
      });
      block.appendChild(pre);
    });
    return block;
  }

  function renderGoals() {
    const box = clear($("goals"));
    const f = S.file;
    if (!f || !f.lean) { $("goalTitle").textContent = "Lean at this line"; box.appendChild(el("div", { class: "small muted", text: f ? "This is not a Lean file." : "" })); return; }
    const g = S.lastLean && S.lastLean.goals;
    if (!g) {
      $("goalTitle").textContent = "Lean at this line";
      const v = S.leanView || (S.st && S.st.lean) || {};
      if (v.status === "failed") {
        // The reason must be readable without hovering over the box at the top.
        const block = el("div", { class: "goalblock" });
        block.appendChild(el("div", { class: "head", text: "Lean did not start" }));
        block.appendChild(el("pre", { class: "muted", text: v.detail || "Lean gave no reason." }));
        box.appendChild(block);
        box.appendChild(el("div", { class: "small muted", text: "In the box Lean at the top right, press Start Lean again. If it fails again, press Copy report for Claude and paste the report into your chat." }));
        return;
      }
      box.appendChild(el("div", { class: "small muted", text: "Waiting for Lean …" }));
      const note = v.status === "starting" ? leanStartNote(v.stderr) : "";
      if (note) box.appendChild(el("div", { class: "small muted", text: note }));
      return;
    }
    $("goalTitle").textContent = "Lean at line " + (g.line + 1);
    if (!g.blocks.length) {
      box.appendChild(el("div", { class: "small muted", text: "Nothing to show at this line. Click a line inside a proof to see what is known there and what remains to be shown." }));
      return;
    }
    g.blocks.forEach((b, i) => {
      const first = g.blocks[0];
      box.appendChild(goalBlock(b, i > 0 && first.kind === "tactic" && b.kind === "tactic" && first.goals.length ? first : null));
    });
  }

  const SEV = { 1: "Error", 2: "Warning", 3: "Note", 4: "Hint" };
  function renderMessages() {
    const box = clear($("messages"));
    const f = S.file;
    const ms = (S.lastLean && S.lastLean.messages) || [];
    const c = { 1: 0, 2: 0, 3: 0, 4: 0 };
    ms.forEach(m => { c[m.severity] = (c[m.severity] || 0) + 1; });
    $("msgTitle").textContent = "Lean's messages" + (f && f.lean && S.lastLean ? ": " + plural(c[1], "error") + ", " + plural(c[2], "warning") + ", " + plural(c[3] + c[4], "note") : "");
    if (!f || !f.lean) return;
    if (!ms.length && S.lastLean && S.lastLean.done) box.appendChild(el("div", { class: "small muted", text: "No messages: Lean accepts the file as it stands in the editor." }));
    ms.forEach(m => {
      box.appendChild(el("div", { class: "msg sev" + m.severity, onclick: () => S.editor.gotoLine(m.line, m.col) },
        el("div", { class: "where", text: (SEV[m.severity] || "Note") + " at line " + (m.line + 1) }),
        el("pre", { text: m.text })));
    });
  }

  // ------------------------------------------------------------ actions

  async function doAction(name, extra) {
    if (S.busy) return null;
    S.busy = true;
    notice(true, "");
    renderTop();
    const body = Object.assign({ name, file: S.file ? S.file.path : null }, extra || {});
    $("lastText").textContent = "Working …";
    const tick = setInterval(refresh, 1500);
    let res = null;
    try {
      res = await api("/api/action", body);
    } catch (e) {
      notice(false, "The action did not run: " + e.message);
    }
    clearInterval(tick);
    S.busy = false;
    if (res) {
      S.st = null;                       // the answer to an action is always the newest state
      const shown = applyState(res.state);
      notice(!!res.ok, res.summary || "");
      await shown;
      // Files may have changed under Lean's feet: let it look at the open file afresh.
      if (["get", "switch", "undo", "replay"].indexOf(name) >= 0 && S.file && S.file.lean) { S.leanSent = null; scheduleLean(50); }
    } else {
      renderTop();
    }
    return res;
  }

  async function getFlow() {
    if (!(await settleUnsaved("get the latest changes", true))) return;
    const res = await doAction("get");
    if (!res || res.offer !== "replay") return;
    const g = S.st.git;
    const content = el("div");
    content.appendChild(el("p", { text: "Your Mac has " + plural(g.ahead, "recorded change") + " that GitHub lacks, and GitHub has " + plural(g.behind, "change") + " that your Mac lacks." }));
    content.appendChild(el("p", { text: "The panel can put your changes after GitHub's (Git calls this a rebase). Nothing is lost. If both sides changed the same lines, Git cannot do it by itself; the panel then withdraws the attempt and leaves everything as it is now." }));
    const pick = await openDialog("Both sides changed", content, [
      { label: "Cancel", value: null }, { label: "Put my changes after GitHub's", value: "go", primary: true }]);
    if (pick === "go") await doAction("replay");
  }

  function fileChecks(files, checked) {
    const wrap = el("div");
    const boxes = [];
    files.forEach(f => {
      const cb = el("input", { type: "checkbox" });
      cb.checked = checked;
      boxes.push({ cb, f });
      wrap.appendChild(el("label", { class: "check" }, cb, el("span", { class: "mono", text: f.path }), el("span", { class: "muted", text: " (" + f.label + ")" })));
    });
    return { wrap, picked: () => boxes.filter(b => b.cb.checked).map(b => b.f) };
  }
  const KIND = { edited: "changed", new: "new file", deleted: "deleted", renamed: "renamed", conflict: "conflict" };

  function colourDiff(pre, text) {
    clear(pre);
    text.split("\n").forEach(l => {
      const cls = l.startsWith("+++") || l.startsWith("---") || l.startsWith("diff ") || l.startsWith("index ") || l.startsWith("@@") ? "hdr"
        : l.startsWith("+") ? "add" : l.startsWith("-") ? "del" : "";
      pre.appendChild(el("div", { class: cls, text: l || " " }));
    });
  }

  async function recordFlow() {
    if (S.dirty && !(await settleUnsaved("record", false))) return;
    await refresh();
    const g = S.st.git;
    if (g.situation.code !== "ok" && g.situation.code !== "diverged") return notice(false, g.situation.text);
    if (!g.files.length) return notice(true, "Nothing to record: every file is as last recorded.");
    const content = el("div");
    content.appendChild(el("p", { text: "Recording keeps the present state of the chosen files on your Mac, with your name (" + (g.identity.name || "not set") + "), the time and your message. GitHub does not see it until you press Send to GitHub." }));
    const checks = fileChecks(g.files.map(f => ({ path: f.path, label: KIND[f.kind] || f.kind })), true);
    content.appendChild(el("label", { text: "Files to record" }));
    content.appendChild(checks.wrap);
    let branchInput = null;
    if (g.on_default) {
      content.appendChild(el("label", { text: "Name for a new branch" }));
      content.appendChild(el("p", { class: "small muted", text: "You are on " + g.default + ", which changes only through a pull request. Your change will be recorded on a new branch with this name." }));
      branchInput = el("input", { type: "text", value: g.suggest_branch || "", id: "dlgBranch", spellcheck: "false" });
      content.appendChild(branchInput);
    }
    content.appendChild(el("label", { text: "Message: what did you change, in a few words?" }));
    const msg = el("input", { type: "text", id: "dlgMessage", placeholder: "For example: Lemma 3, second case" });
    content.appendChild(msg);
    content.appendChild(el("label", { text: "What changed" }));
    const pre = el("pre", { class: "diff", text: "Loading …" });
    content.appendChild(pre);
    api("/api/diff").then(d => colourDiff(pre, d.diff || "(no differences)")).catch(() => { pre.textContent = "(could not load the differences)"; });
    const pick = await openDialog("Record my change", content, [
      { label: "Cancel", value: null },
      { label: "Record", primary: true, check: () => {
        const files = checks.picked();
        if (!files.length) return "Choose at least one file.";
        if (!msg.value.trim()) return "Write a short message first.";
        if (branchInput && !branchInput.value.trim()) return "Give a name for the new branch.";
        return { paths: files.map(f => f.path), message: msg.value.trim(), new_branch: branchInput ? branchInput.value.trim() : null };
      } },
    ]);
    if (pick) await doAction("record", pick);
  }

  async function undoFlow() {
    await refresh();
    const g = S.st.git;
    const list = g.files.filter(f => f.kind === "edited" || f.kind === "deleted").map(f => ({ path: f.path, label: KIND[f.kind] }));
    const onlyUnsaved = S.dirty && !list.some(f => f.path === S.file.path);
    if (onlyUnsaved) list.unshift({ path: S.file.path, label: "unsaved edits only", unsaved: true });
    if (!list.length) return notice(true, "Nothing to undo: no file differs from what is recorded. (New files are left alone.)");
    const content = el("div");
    content.appendChild(el("p", { text: "This puts the chosen files back as they were last recorded. Your changes to them are lost and cannot be brought back." }));
    const checks = fileChecks(list, false);
    content.appendChild(checks.wrap);
    const pick = await openDialog("Undo my edits", content, [
      { label: "Cancel", value: null },
      { label: "Put the chosen files back", primary: true, check: () => { const p = checks.picked(); return p.length ? p : "Choose at least one file."; } },
    ]);
    if (!pick) return;
    const paths = pick.filter(f => !f.unsaved).map(f => f.path);
    const mine = S.file && pick.some(f => f.path === S.file.path);
    if (paths.length) await doAction("undo", { paths });
    if (mine) await loadFile(S.file.path, true);
    if (!paths.length) notice(true, "Your unsaved edits in " + S.file.path + " were dropped.");
  }

  async function branchMenu() {
    const m = $("menu");
    if (!m.hidden) return closeMenu();
    await refresh();
    const g = S.st.git;
    clear(m);
    const add = (label, sub, run, cur) => m.appendChild(el("button", { type: "button", class: "item" + (cur ? " current" : ""), onclick: () => { closeMenu(); run(); } },
      el("span", { class: "mark", text: cur ? "●" : "" }), el("span", null, el("div", { class: "name", text: label }), sub ? el("div", { class: "sub", text: sub }) : null)));
    m.appendChild(el("div", { class: "head", text: "On your Mac" }));
    (g.branches.local || []).forEach(b => add(b.name, b.name === g.branch ? "You are here" : b.subject, () => switchTo(b.name), b.name === g.branch));
    if ((g.branches.remote_only || []).length) {
      m.appendChild(el("div", { class: "head", text: "On GitHub only (opening one copies it to your Mac)" }));
      g.branches.remote_only.forEach(b => add(b.name, b.subject + " · " + b.when, () => switchTo(b.name), false));
    }
    m.appendChild(el("div", { class: "head", text: "New" }));
    add("Start a new branch …", "For changes of your own. Your edited files come along.", newBranchFlow, false);
    const r = $("branchBtn").getBoundingClientRect();
    m.style.left = r.left + "px";
    m.style.top = (r.bottom + 4) + "px";
    m.hidden = false;
  }

  async function switchTo(name) {
    if (S.st.git.branch === name) return;
    if (!(await settleUnsaved("switch branch", true))) return;
    await doAction("switch", { branch: name });
  }

  async function newBranchFlow() {
    const g = S.st.git;
    const content = el("div");
    content.appendChild(el("p", { text: "A branch is a separate line of recorded changes. The new branch starts from where you are now (" + (g.branch || "?") + ") and exists only on your Mac until you send it." }));
    content.appendChild(el("label", { text: "Name" }));
    const input = el("input", { type: "text", value: g.suggest_branch || "", id: "dlgBranch", spellcheck: "false" });
    content.appendChild(input);
    const pick = await openDialog("Start a new branch", content, [
      { label: "Cancel", value: null },
      { label: "Start the branch", primary: true, check: () => input.value.trim() ? input.value.trim() : "Give a name." },
    ]);
    if (pick) await doAction("newbranch", { branch: pick });
  }

  async function copyReport() {
    let text;
    try { text = (await api("/api/report")).report; } catch (e) { return notice(false, "Could not make the report: " + e.message); }
    if (S.file) text += "\nOpen in the editor: " + S.file.path + (S.dirty ? " (unsaved edits)" : "") + "; Lean's messages: " + (((S.lastLean || {}).messages) || []).length + "\n";
    try {
      await navigator.clipboard.writeText(text);
      toast("Report copied. Paste it into your chat with Claude (Command-V).");
    } catch (e) {
      const ta = el("textarea", { readonly: true });
      ta.value = text;
      const p = openDialog("Report for Claude", el("div", null, el("p", { text: "Press Command-C to copy the selected text, then paste it into your chat with Claude." }), ta), [{ label: "Close", value: null, primary: true }]);
      ta.focus(); ta.select();
      await p;
    }
  }

  async function quit() {
    if (S.dirty) {
      const pick = await openDialog("Unsaved edits", el("p", { text: "You have edits in " + S.file.path + " that are not saved yet." }),
        [{ label: "Cancel", value: null }, { label: "Quit without saving", value: "quit" }, { label: "Save, then quit", value: "save", primary: true }]);
      if (!pick) return;
      if (pick === "save" && !(await save())) return;
    }
    try { await api("/api/quit", {}); } catch (e) { /* it is stopping */ }
    showStopped("quit");
  }

  // ------------------------------------------------------------ keeping the page up to date

  async function loadFiles() {
    try { S.files = (await api("/api/files")).files; } catch (e) { /* shown elsewhere */ }
  }

  function renderAll() {
    renderTop(); renderFiles(); renderGithub(); renderActivity(); renderFileBar(); renderNotice();
  }

  // Take a description of the state from the panel's program, unless a newer one is already shown.
  async function applyState(st) {
    if (S.st && st.now < S.st.now) return;
    const changed = !S.st || JSON.stringify(st.git.files) !== JSON.stringify(S.st.git.files) || st.git.branch !== S.st.git.branch;
    S.st = st;
    if (!S.leanBusy && st.lean) S.leanView = st.lean;
    renderAll();
    if (!(S.lastLean && S.lastLean.goals)) renderGoals();   // until Lean is ready, that column says why
    checkFileOnDisk();
    if (changed) { await loadFiles(); renderFiles(); }
  }

  // Fetch the state afresh.  A caller that asks while a fetch is under way waits for it
  // and then fetches again, so that what it sees is never older than its own request.
  async function refresh() {
    if (S.stopped) return;
    while (S.refreshing) { try { await S.refreshing; } catch (e) { /* ignore */ } }
    S.refreshing = (async () => {
      try {
        await applyState(await api("/api/state" + (S.file ? "?file=" + encodeURIComponent(S.file.path) : "")));
      } catch (e) {
        /* api() already told the user */
      }
    })();
    try { await S.refreshing; } finally { S.refreshing = null; }
  }

  function poll() {
    clearTimeout(S.pollTimer);
    if (S.stopped) return;
    refresh().then(() => { S.pollTimer = setTimeout(poll, document.hidden ? 8000 : 2500); });
  }

  function beforeUnload(e) {
    if (S.dirty) { e.preventDefault(); e.returnValue = ""; }
  }

  async function start() {
    if (!KEY) return showStopped("key");
    try { S.abbr = await (await fetch("abbreviations.json", { cache: "no-store" })).json(); } catch (e) { S.abbr = {}; }
    S.rev = new Map();
    for (const k of Object.keys(S.abbr)) {
      const sym = S.abbr[k].replace("$CURSOR", "");
      if (Array.from(sym).length !== 1 || sym.charCodeAt(0) < 128) continue;
      const cur = S.rev.get(sym);
      if (!cur || (k.length >= 2 && (cur.length < 2 || k.length < cur.length))) S.rev.set(sym, k);
    }
    S.editor = window.LeanEditor.create({ parent: $("editor"), text: "", lean: false, editable: false, abbreviations: S.abbr,
                                           onChange, onCursor, onSave: save });
    document.querySelectorAll("#buttons button[data-act]").forEach(btn => {
      btn.addEventListener("click", () => {
        const a = btn.getAttribute("data-act");
        if (a === "record") recordFlow();
        else if (a === "undo") undoFlow();
        else if (a === "get") getFlow();
        else doAction(a);
      });
    });
    $("branchBtn").addEventListener("click", branchMenu);
    $("saveBtn").addEventListener("click", save);
    $("reportBtn").addEventListener("click", copyReport);
    $("quitBtn").addEventListener("click", quit);
    $("activityBtn").addEventListener("click", () => { S.showActivity = !S.showActivity; renderActivity(); });
    window.addEventListener("beforeunload", beforeUnload);
    document.addEventListener("visibilitychange", () => { if (!document.hidden) poll(); });
    await refresh();
    await loadFiles();
    renderAll();
    let first = null;
    try { first = localStorage.getItem("leanPanel.last." + (S.st ? S.st.project.root : "")); } catch (e) { /* ignore */ }
    const paths = S.files.map(f => f.path);
    if (!first || paths.indexOf(first) < 0) first = pickFile();
    if (first) { try { await loadFile(first, false); } catch (e) { notice(false, "Could not open " + first + ": " + e.message); } }
    poll();
  }

  window.LeanPanel = { state: S };          // for tests and for looking around in the browser's console
  start();
})();
