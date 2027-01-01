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
    if (s < 129600) return Math.round(s / 3600) + " h ago";
    return Math.round(s / 86400) + " days ago";
  }
  function clock(t) {
    const d = new Date(t * 1000);
    return String(d.getHours()).padStart(2, "0") + ":" + String(d.getMinutes()).padStart(2, "0");
  }
  function extLink(text, url) {
    if (typeof url !== "string" || url.indexOf("https://") !== 0) return el("span", { text });
    // What the person does on GitHub's own pages (open a pull request, merge one) is read on their return.
    return el("a", { href: url, target: "_blank", rel: "noopener noreferrer", text, onclick: () => { S.wentOut = true; } });
  }
  const nowS = () => Date.now() / 1000;
  // A length of time in words: 45 s, 1 min 32 s, 2 h 5 min.
  function span(seconds) {
    const s = Math.round(Math.max(0, seconds));
    if (s < 60) return s + " s";
    if (s < 3600) return Math.floor(s / 60) + " min " + (s % 60) + " s";
    return Math.floor(s / 3600) + " h " + Math.floor(s % 3600 / 60) + " min";
  }
  // A running clock: 0:07, 1:32, 1:02:05.
  function clockText(seconds) {
    const s = Math.floor(Math.max(0, seconds)), m = Math.floor(s / 60) % 60, h = Math.floor(s / 3600);
    const two = n => String(n).padStart(2, "0");
    return h ? h + ":" + two(m) + ":" + two(s % 60) : m + ":" + two(s % 60);
  }
  // A clock that counts up from the moment `since` (seconds since 1970).  It is filled in and
  // kept running by tick(); `from` hides it during the first seconds of a wait.
  function clockEl(since, from) {
    return el("span", { class: "clock", "data-since": String(Math.round(since * 10) / 10), "data-from": from ? String(from) : null });
  }

  // ------------------------------------------------------------ state

  const S = {
    st: null, files: [], file: null, saved: "", dirty: false, version: 0,
    leanSent: null, leanBusy: false, leanAgain: false, leanTimer: null, leanView: null, lastLean: null,
    editor: null, abbr: {}, busy: false, down: false, stopped: false, notice: null, noticeTimer: null,
    showActivity: false, pollTimer: null, refreshing: null, noteKind: null, keepMine: null, loading: 0, rev: null,
    back: 1,             // the person has just come to the page, or back to it (2: from GitHub's pages): said with the next request
    wentOut: false,      // a link to one of GitHub's pages was clicked
    // Waits and their ends (see "waits and their ends" below).
    rebuildWait: null, rebuildHead: null, leanWait: null, fetching: false, fetchSeen: undefined, marks: {}, busyName: null,
    titleNote: "", seenFor: 0, notify: false, sampleDue: false, loads: 0, chipsSig: null, bannerSig: null,
    sound: false, lastSound: null, githubSig: null,
    about: null, aboutTimer: null, aboutWait: null, aboutBusy: false, aboutAgain: false, aboutLive: false,      // Lean's word about the place at the cursor
    long: 5,          // seconds; a wait shorter than this ends without pulse, mark or notification
    arrived: null, began: Date.now(), settled: false,     // work that came to GitHub from someone else (see watchArrivals)
    pull: null, pullBusy: false,                          // the pull request that the page shows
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

  // `stays`: the notice tells the end of a long wait, which may be read much later; it does
  // not go away by itself.
  function notice(ok, text, stays) {
    clearTimeout(S.noticeTimer);
    S.notice = text ? { ok, text, stays: !!stays } : null;
    renderNotice();
    if (ok && text && !stays) S.noticeTimer = setTimeout(() => { S.notice = null; renderNotice(); }, 20000);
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

  // ------------------------------------------------------------ waits and their ends
  //
  // Some things take long enough to walk away from: GitHub's rebuild, Lean reading Mathlib,
  // a check of the whole project, the fetch of Mathlib's compiled files.  While one of them
  // runs, its box at the top shows a moving stripe and a clock.  When it ends, the box pulses
  // and keeps the mark "new" until it is clicked, the band says what ended, and, if this page
  // is not in front, the tab's title changes and (if switched on) the Mac shows a notification.

  const away = () => document.hidden || !document.hasFocus();
  function baseTitle() { return (S.st ? S.st.project.name + " · " : "") + "Lean panel"; }
  function showTitle() { document.title = (S.titleNote ? S.titleNote + " · " : "") + baseTitle(); }

  // After how long a band about an ended wait stays until it is closed by hand: when the wait was
  // long enough to have walked away from, or the page was not in front when it ended.
  const staysAfter = took => away() || took === undefined || took >= 20;

  // A wait has ended.  e: { box, ok, text, short, took, band, stays, sign }.  The caller draws the top afterwards.
  function waitEnded(e) {
    playSound(!!e.ok);
    if (e.box) S.marks[e.box] = { at: Date.now(), ok: !!e.ok, took: e.took };
    if (e.band !== false && e.text) notice(!!e.ok, e.text, e.stays !== undefined ? e.stays : staysAfter(e.took));
    if (!away()) return;
    S.titleNote = (e.sign || (e.ok ? "✓" : "✗")) + " " + e.short;
    S.seenFor = 0;
    showTitle();
    sendNotification(e.text);
  }
  function clearMark(box) {
    if (!S.marks[box]) return;
    delete S.marks[box];
    if (S.st) renderTop();
  }

  function sendNotification(text) {
    if (!S.notify || !("Notification" in window) || Notification.permission !== "granted") return;
    try {
      const n = new Notification("Lean panel" + (S.st ? ": " + S.st.project.name : ""), { body: text });
      n.onclick = () => { window.focus(); n.close(); };
    } catch (e) { /* not every browser lets a page do this */ }
  }
  function renderNotify() {
    const on = S.notify && "Notification" in window && Notification.permission === "granted";
    $("notifyBtn").textContent = "Notifications: " + (on ? "on" : "off");
  }
  const SAMPLE = "Notifications are on. This is how the end of a long wait is announced while this page is not in front.";
  const SAMPLE_WHERE = "Whether it appears on the screen depends on the browser and on the Mac's settings.";

  // The sample is sent when the page is no longer in front, because that is when the real ones
  // are sent.
  function sendSample(now) {
    S.sampleDue = false;
    try {
      const n = new Notification("Lean panel", { body: SAMPLE });
      n.onclick = () => { window.focus(); n.close(); };
    } catch (e) { /* ignore */ }
    notice(true, (now ? "Notifications are on, and a sample was sent just now. " : "A sample notification was sent when this page was no longer in front. ") + SAMPLE_WHERE, true);
  }
  function sampleIfDue() {
    if (S.sampleDue && S.notify && away()) sendSample(false);
  }

  async function toggleNotify() {
    if (!("Notification" in window)) return notice(false, "This browser does not let a page show notifications.");
    if (S.notify && Notification.permission === "granted") {
      S.notify = false;
      S.sampleDue = false;
      try { localStorage.removeItem("leanPanel.notify"); } catch (e) { /* ignore */ }
      renderNotify();
      return notice(true, "Notifications are off. The boxes at the top, this band and the tab's title still tell when a wait has ended.");
    }
    let p = Notification.permission;
    const asked = p === "default";
    if (asked) {
      try {
        p = await new Promise(done => { const r = Notification.requestPermission(done); if (r && r.then) r.then(done, () => done("denied")); });
      } catch (e) { p = "denied"; }
    }
    if (p !== "granted") {
      renderNotify();
      if (p === "default") return notice(false, "The browser's question was closed without an answer, so notifications stay off. Press this button again to be asked once more.");
      return notice(false, "The browser does not allow this page to show notifications. If you want them, allow them for this page in the browser's settings, then press this button again.");
    }
    S.notify = true;
    try { localStorage.setItem("leanPanel.notify", "1"); } catch (e) { /* ignore */ }
    renderNotify();
    // After the browser's own question the page may not have the keyboard back yet: give it a moment.
    if (asked) await new Promise(done => setTimeout(done, 600));
    if (!S.notify) return;
    if (away()) return sendSample(true);       // not in front even now, so there is nothing to wait for
    S.sampleDue = true;
    notice(true, "Notifications are on. A sample is sent the moment this page is no longer in front.", true);
  }

  // ---- sound
  // Two short notes at the end of a wait: rising when it ended well, falling when it did not.
  // The browser's own tone generator makes them, so no sound file is needed.  Two things shape
  // the code.  A browser lets a page make a sound only after a click or a key press in it, so
  // the generator is set going at the first of those (see start()).  And a generator left
  // running keeps the Mac's sound output busy, which can keep the Mac from going to sleep, so
  // it is put to rest after each sound and woken for the next.
  const NOTES = { good: [[659.25, 0.16], [880, 0.36]], bad: [[392, 0.20], [293.66, 0.42]] };   // [pitch in Hz, length in s]
  let audio = null, audioFree = false, audioRest = null, audioUntil = 0;

  // Puts the notes on the generator `ac`, from its time `t0` on; returns their length in seconds.
  // Each note comes in quickly, holds, and dies away; the second begins as the first dies.
  function scheduleNotes(ac, ok, t0) {
    let t = t0, end = t0;
    for (const [pitch, len] of (ok ? NOTES.good : NOTES.bad)) {
      const osc = ac.createOscillator(), gain = ac.createGain();
      osc.type = "triangle";
      osc.frequency.setValueAtTime(pitch, t);
      gain.gain.setValueAtTime(0.0001, t);
      gain.gain.exponentialRampToValueAtTime(0.3, t + 0.015);
      gain.gain.setValueAtTime(0.3, t + len * 0.5);
      gain.gain.exponentialRampToValueAtTime(0.0001, t + len);
      osc.connect(gain);
      gain.connect(ac.destination);
      osc.start(t);
      osc.stop(t + len + 0.02);
      end = t + len + 0.02;
      t += len * 0.8;
    }
    return end - t0;
  }
  function restSoon(after) {
    clearTimeout(audioRest);
    audioRest = setTimeout(() => { try { if (audio && audio.state === "running") audio.suspend(); } catch (e) { /* ignore */ } }, Math.round(after * 1000));
  }
  // Wakes the generator and calls `then` once it runs.  If it does not run within a moment
  // (no click or key press in the page yet), nothing is played later in its stead.
  // Returns false when this browser has no tone generator.
  function withAudio(then) {
    const AC = window.AudioContext || window.webkitAudioContext;
    if (!AC) return false;
    try {
      if (!audio || audio.state === "closed") { audio = new AC(); audioFree = false; audioUntil = 0; }
      const ac = audio, asked = Date.now();
      const go = () => {
        if (ac.state !== "running") return;
        audioFree = true;
        if (then && Date.now() - asked <= 1500) then(ac);
        restSoon(Math.max(0.2, audioUntil - ac.currentTime + 0.4));     // not before the last note has ended
      };
      // Always by way of resume(), also when the generator runs: a rest that is just setting in is undone by it.
      const r = ac.resume();
      if (r && r.then) r.then(go, () => {}); else go();
    } catch (e) { return false; }
    return true;
  }
  // The notes for one ended wait.  Two waits that end together are heard one after the other.
  function sounding(ac, ok) {
    const t0 = Math.max(ac.currentTime + 0.03, audioUntil + 0.12);
    if (t0 - ac.currentTime > 2) return false;                          // enough is sounding already
    audioUntil = t0 + scheduleNotes(ac, ok, t0);
    return true;
  }
  function playSound(ok) {
    if (!S.sound) return;
    const rec = S.lastSound = { ok: !!ok, at: Date.now(), played: false };
    withAudio(ac => { rec.played = sounding(ac, ok); });
  }
  function renderSound() {
    $("soundBtn").textContent = "Sound: " + (S.sound ? "on" : "off");
  }
  async function toggleSound() {
    if (S.sound) {
      S.sound = false;
      try { localStorage.removeItem("leanPanel.sound"); } catch (e) { /* ignore */ }
      renderSound();
      return notice(true, "Sound is off.");
    }
    S.sound = true;
    renderSound();
    // The sample, which also shows whether this browser lets the page make a sound at all.
    const rec = S.lastSound = { ok: true, at: Date.now(), played: false };
    const can = withAudio(ac => { rec.played = sounding(ac, true); });
    for (let i = 0; can && !rec.played && i < 15; i++) await new Promise(done => setTimeout(done, 100));
    if (!S.sound) return;                          // switched off again meanwhile
    if (!rec.played) {
      S.sound = false;
      renderSound();
      return notice(false, "This browser did not let the page make a sound, so Sound stays off.");
    }
    try { localStorage.setItem("leanPanel.sound", "1"); } catch (e) { /* ignore */ }
    notice(true, "Sound is on. You have just heard how the end of a wait sounds. When something failed, the two notes fall instead of rising.");
  }
  // A click or a key press in the page: from now on the browser lets the page make a sound.
  function freeAudio() {
    if (S.sound && !audioFree) withAudio(null);
  }

  // Once a second: the clocks, the tab's title, and a wait that GitHub never took up.
  function tick() {
    if (S.stopped) return;
    sampleIfDue();
    const now = nowS();
    document.querySelectorAll(".clock[data-since]").forEach(n => {
      const t = Math.max(0, now - Number(n.getAttribute("data-since")));
      const text = t >= Number(n.getAttribute("data-from") || 0) ? clockText(t) : "";
      if (n.textContent !== text) n.textContent = text;
    });
    if (S.titleNote) {
      S.seenFor = away() ? 0 : S.seenFor + 1;
      if (S.seenFor >= 4) { S.titleNote = ""; showTitle(); }
    }
    const w = S.rebuildWait;
    if (w && !w.running && now - w.since > 300) { S.rebuildWait = null; if (S.st) renderTop(); }
  }

  // GitHub rebuilds a change as it was sent ("alone") and, when the change belongs to a pull
  // request, also as the project would be after merging.  The words that say which of the two
  // a result is about: short for the box at the top, long for the band.
  function rebuildForm(rb, long) {
    if (!rb || !rb.merged) return "";
    const merged = (long ? "as it would be after merging into " : "merged into ") + (rb.into || "main");
    const a = rb.alone, m = rb.merged;
    if (rb.state === "failed" && a === "passed" && m === "failed") return long ? " " + merged + "; alone it passed" : ": " + merged + " it fails; alone it passed";
    if (rb.state === "failed" && a === "failed" && m === "passed") return long ? " alone; " + merged + " it passed" : ": alone it fails; " + merged + " it passed";
    if (!a) return (long ? " " : ", ") + merged;
    return ", alone and " + merged;
  }

  // GitHub's rebuild of this branch's newest change: from sending, or from "Running", to its result.
  function watchRebuild(st) {
    const gh = st.github;
    if (!gh) { S.rebuildWait = null; return; }
    const rb = gh.rebuild || {}, head = gh.head || null;
    let w = S.rebuildWait;
    if (S.rebuildHead !== head) {                                // the box is about another change now:
      S.rebuildHead = head;                                      // another branch, or a newer change
      delete S.marks.rebuild;
      w = S.rebuildWait = null;
    }
    if (rb.state === "running") {
      if (!w) { w = S.rebuildWait = { head, since: nowS() }; delete S.marks.rebuild; }
      w.running = true;
      if (rb.started && rb.started < w.since && rb.started > nowS() - 6 * 3600) w.since = rb.started;
    } else if (w && ["passed", "failed", "other"].indexOf(rb.state) >= 0) {
      S.rebuildWait = null;
      const ok = rb.state === "passed", known = rb.seconds !== undefined && rb.seconds !== null;
      const how = ok ? "passed" : rb.state === "failed" ? "failed" : "ended (" + String(rb.text).toLowerCase() + ")";
      waitEnded({ box: "rebuild", ok, took: known ? rb.seconds : undefined, stays: true,
                  short: "Rebuild " + (ok ? "passed" : rb.state === "failed" ? "failed" : "ended"),
                  text: "GitHub's rebuild of change " + rb.sha + " " + how + rebuildForm(rb, true) + "." + (known ? " It took GitHub " + span(rb.seconds) + "." : "")
                        + (ok ? "" : " Click \"" + rb.text + "\" in the box GitHub's rebuild to read GitHub's own account.") });
    }
  }

  // The fetch of Mathlib's compiled files, started here or in another window of the panel.
  // Its end is known by its outcome, not by having seen it run: a fetch that is refused at
  // once (a firewall) is over before the page has looked a single time.
  function watchFetch(st) {
    const mf = st.mathlib || {}, r = mf.result || null, id = r ? r.time : null;
    if (S.fetchSeen === undefined) {            // what happened before this page looked is no news
      S.fetchSeen = id;
      S.fetching = !!mf.running;
      return;
    }
    if (mf.running) {
      if (!S.fetching) {
        S.fetching = true;
        S.leanSent = null; S.lastLean = null;                  // Lean is stopped meanwhile
        renderResults(); renderGoals(); renderMessages();
      }
      return;
    }
    if (!S.fetching && id === S.fetchSeen) return;
    S.fetching = false;
    S.fetchSeen = id;
    const end = r || { ok: false, summary: "The fetch of Mathlib's compiled files ended, and the panel cannot tell how." };
    waitEnded({ box: null, ok: end.ok, stays: true, text: end.summary, short: end.ok ? "Mathlib fetched" : "Mathlib not fetched" });
    S.leanSent = null; S.lastLean = null;
    renderResults(); renderGoals(); renderMessages();
    if (S.file && S.file.lean) scheduleLean(100);
  }

  // Lean: from "Starting" or "Checking" to "Ready".  Typing starts the count afresh, so that
  // only a check that kept you waiting is announced.  One exception: a key pressed during a
  // wait that has lasted five seconds already does not silence its end.  (Whether that key made
  // Lean begin again the page cannot know, so such an end is told without a time.)
  function watchLean() {
    const ls = leanStatusText(), now = nowS();
    let w = S.leanWait;
    if (ls.wait) {
      if (!w || w.load !== S.loads) w = S.leanWait = { since: now, version: S.version, load: S.loads, waited: false };
      else if (w.version !== S.version) {
        if (now - w.since >= S.long) w.waited = true;
        w.version = S.version;
        w.since = now;
      }
      delete S.marks.lean;
      return;
    }
    if (!w) return;
    S.leanWait = null;
    const span0 = now - w.since, timed = span0 >= S.long, took = timed ? span0 : undefined;
    if (!timed && !w.waited) return;
    if (ls.text === "Ready" && S.file) {
      const errors = ((S.lastLean && S.lastLean.messages) || []).filter(m => m.severity === 1).length;
      waitEnded({ box: "lean", ok: !errors, took, stays: timed ? undefined : away(), short: errors ? "Lean: " + plural(errors, "error") : "Lean has checked",
                  text: "Lean has checked " + S.file.path + (timed ? " (it took " + span(took) + ")" : "") + ". " + $("resultsSummary").textContent
                        + (errors ? " Lean's messages hold " + plural(errors, "error") + "." : "") });
    } else if (ls.tone === "bad") {
      waitEnded({ box: "lean", ok: false, took, short: "Lean did not start",
                  text: "Lean did not start. The reason is in the column at the right." });
    }
  }

  // ------------------------------------------------------------ dialogs and menu

  let dialogClose = null;
  // A button of a window that goes ahead with something (every button but Cancel and Close) does not answer
  // at once.  It answers once the window has been open for DIALOG_WAIT, and never to the second click of a
  // double click.  If the click that opened the window lies on or beside the button, it answers a click only
  // after the pointer has been moved as well.  So a double click on the button that opened the window cannot
  // also answer the window, and neither can any number of clicks in one place.  (On 31 December 2026 a test
  // found that in a small page the window's "Merge into main" opened exactly under the page's own
  // "Merge into main …", and a double click there merged.)
  // Until it answers, such a button is drawn pale (class "notyet").  It is not switched off with `disabled`:
  // browsers differ in what they report about the pointer over a disabled button.
  const DIALOG_WAIT = 1000, DIALOG_NEAR = 12, DIALOG_MOVE = 8, DIALOG_FROM = 1500;
  let lastPress = null;                                       // where and when the pointer was last pressed
  document.addEventListener("pointerdown", e => { lastPress = { x: e.clientX, y: e.clientY, at: performance.now() }; }, true);

  function openDialog(title, content, buttons) {
    return new Promise(resolve => {
      const d = clear($("dialog"));
      const err = el("div", { class: "err" });
      const opened = performance.now();
      // The click that opened this window, if a click did.  (A key leaves no place.)
      const from = lastPress && opened - lastPress.at < DIALOG_FROM ? { x: lastPress.x, y: lastPress.y } : null;
      const guarded = [];                                     // { btn, held }: held = the opening click lies on or beside it
      let moved = false, timer = null;
      const onPointer = e => {
        if (from && !moved && Math.hypot(e.clientX - from.x, e.clientY - from.y) > DIALOG_MOVE) { moved = true; release(); }
      };
      // drawn as answering: the first second is over, and the pointer has left the place of the opening click
      const ready = g => performance.now() - opened >= DIALOG_WAIT && !(g.held && !moved);
      // A click answers if the button is ready and the click is not the second of a double click (detail 2 or more).
      // The Return key and the space bar (detail 0) are not clicks in a place: for them the first second is enough.
      const answers = (g, ev) => performance.now() - opened >= DIALOG_WAIT && !(ev && ev.detail > 1) && (ready(g) || !!(ev && ev.detail === 0));
      const release = () => {
        for (const g of guarded) {
          if (!ready(g)) continue;
          g.btn.classList.remove("notyet");
          g.btn.removeAttribute("aria-disabled");
          if (g.held) g.btn.removeAttribute("title");
        }
      };
      const close = v => {
        clearTimeout(timer);
        document.removeEventListener("pointermove", onPointer, true);
        document.removeEventListener("pointerdown", onPointer, true);
        $("overlay").hidden = true; dialogClose = null; resolve(v);
      };
      dialogClose = () => close(null);
      d.appendChild(el("h1", { text: title }));
      d.appendChild(content);
      d.appendChild(err);
      const row = el("div", { class: "buttons" });
      for (const b of buttons) {
        const g = b.value === null ? null : { btn: null, held: false };      // Cancel and Close answer at once
        const btn = el("button", {
          type: "button", class: (b.primary ? "primary" : "") + (g ? " notyet" : ""), text: b.label, "data-dialog": b.id || b.label, "data-focus": b.focus ? "1" : null,
          "aria-disabled": g ? "true" : null,
          onclick: async ev => {
            if (g && !answers(g, ev)) return;
            err.textContent = "";
            if (!b.check) return close(b.value === undefined ? b.label : b.value);
            const r = await b.check();
            if (typeof r === "string") { err.textContent = r; return; }
            close(r);
          },
        });
        if (g) { g.btn = btn; guarded.push(g); }
        row.appendChild(btn);
      }
      d.appendChild(row);
      content.addEventListener("input", () => { err.textContent = ""; });
      $("overlay").hidden = false;
      for (const g of guarded) {
        const r = g.btn.getBoundingClientRect();
        g.held = !!from && from.x >= r.left - DIALOG_NEAR && from.x <= r.right + DIALOG_NEAR && from.y >= r.top - DIALOG_NEAR && from.y <= r.bottom + DIALOG_NEAR;
        if (g.held) g.btn.title = "This button opened under the pointer. Move the pointer, then click it.\nA second click in the same place does not answer this window.";
      }
      document.addEventListener("pointermove", onPointer, true);
      document.addEventListener("pointerdown", onPointer, true);
      timer = setTimeout(release, DIALOG_WAIT + 20);
      // The Return key presses the button that has the focus.  As a rule that is the button of the step asked
      // for; where the step cannot be taken back, the window names another one (`focus`).
      const first = d.querySelector("button[data-focus]") || d.querySelector("input[type=text], textarea") || d.querySelector("button.primary") || d.querySelector("button");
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

  // opt: { box, waiting }.  `box` names a box whose waits the page follows ("rebuild", "lean");
  // such a box can carry the mark "new".  `waiting` draws the moving stripe.
  function chip(label, value, sub, tone, title, opt) {
    const o = opt || {}, mark = o.box ? S.marks[o.box] : null;
    const pulsing = !!mark && Date.now() - mark.at < 2400;
    const tip = (title || "") + (mark ? (title ? "\n" : "") + "Click this box to remove the mark \"new\"." : "");
    const c = el("div", { class: "chip " + (tone || "") + (o.waiting ? " waiting" : "") + (mark ? " marked" : "") + (pulsing ? " ended" : ""),
                          title: tip || null, "data-box": o.box || null, "data-ended": pulsing ? String(mark.at) : null });
    if (mark) c.addEventListener("click", () => clearMark(o.box));
    const k = el("div", { class: "k", text: label });
    if (mark) k.appendChild(el("span", { class: "newmark", text: "new" }));
    c.appendChild(k);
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

  const leanView = () => S.leanView || (S.st && S.st.lean) || { status: "stopped" };

  // `wait` is set while Lean keeps you waiting ("start" or "check").
  function leanStatusText() {
    const v = leanView();
    if (S.file && !S.file.lean) return { text: "Not a Lean file", tone: "" };
    if (v.status === "waiting") return { text: "Waiting for Mathlib", tone: "", title: v.detail, note: "Starts again by itself" };
    if (v.status === "ready") {
      // "Ready" means that Lean has checked the text as it stands in the editor now.
      const L = S.lastLean;
      if (S.file && !fileGone() && (!L || !L.done || L.version !== S.version)) {
        const line = L && !L.done && L.checking && L.checking.line;
        return { text: "Checking" + (line ? " from line " + line : "") + " …", tone: "accent", wait: "check" };
      }
      return { text: "Ready", tone: "ok" };
    }
    if (v.status === "starting") return { text: "Starting …", tone: "accent", title: v.stderr, note: leanStartNote(v.stderr), wait: "start" };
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
    watchLean();                      // may set a mark, the band and the tab's title; all drawn below
    const g = st.git, gh = st.github || {};
    $("projName").textContent = st.project.name;
    showTitle();
    $("branchBtn").textContent = (g.branch ? "Branch: " + g.branch : "No branch") + " ▾";
    const fresh = [];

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
    fresh.push(chip("Your Mac", val, S.dirty && (n || u) ? "and edits not saved yet" : "", tone));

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
    fresh.push(chip("GitHub", val, lf.time ? "Looked " + ago(lf.time, st.now) : "", tone, title));

    // GitHub's rebuild
    const rb = gh.rebuild || { state: "none", text: "Not known" };
    const missed = gh.unseen === "Could not look";      // the reason is given in the left column
    tone = { passed: "ok", failed: "bad", running: "accent", unknown: missed ? "warn" : "" }[rb.state] || "";
    const rw = S.rebuildWait;
    let rsub = rb.sha ? "of change " + rb.sha + rebuildForm(rb, false) : (missed && rb.state === "unknown" ? "Reason at the left, On GitHub" : "");
    let rwaiting = false;
    if (rb.state === "running") {
      rwaiting = true;
      rsub = el("span", null, rsub + " · ", clockEl(rw ? rw.since : st.now));
    } else if (rw && !rw.running && rb.state === "none") {
      rwaiting = true; tone = "accent";
      rsub = el("span", null, "Sent ", clockEl(rw.since), " ago. GitHub has not begun yet.");
    } else if (rb.seconds !== undefined && rb.seconds !== null) {
      rsub += " · took " + span(rb.seconds);
    }
    fresh.push(chip("GitHub's rebuild", rb.url ? extLink(rb.text, rb.url) : rb.text, rsub, tone, gh.error || null,
                    { box: "rebuild", waiting: rwaiting }));

    // Pull request
    if (gh.pr) {
      // What it asks of its readers, if its description says so; otherwise its title.
      const asked = gh.pr.asked ? el("span", { class: "asked", text: "Asked: " + gh.pr.asked }) : gh.pr.title;
      fresh.push(chip("Pull request", pullLink("#" + gh.pr.number + (gh.unseen ? ", open when last seen" : " open"), gh.pr),
                      asked, gh.unseen ? "warn" : "accent", gh.pr.asked ? gh.pr.title : null));
    } else {
      const can = gh.compare_url && g.on_github && !g.on_default;
      fresh.push(chip("Pull request", gh.unseen || "None for this branch", can ? extLink("Open one on GitHub", gh.compare_url) : "", missed ? "warn" : ""));
    }

    // Lean
    const ls = leanStatusText();
    const b = st.build || {}, lm = S.marks.lean;
    let sub = null;
    if (ls.tone === "bad" || ls.text === "Not running") {
      sub = el("span", null, el("a", { href: "#", text: "Start Lean again", onclick: e => { e.preventDefault(); restartLean(); } }));
    } else if (b.running) {
      sub = el("span", null, "Whole project: checking … ", clockEl((st.busy && st.busy.since) || st.now));
    } else if (ls.wait) {
      sub = el("span", null, ls.note ? ls.note + " " : "", clockEl(S.leanWait ? S.leanWait.since : nowS(), 2));
    } else if (ls.note) {
      sub = ls.note;
    } else {
      const parts = [];
      if (b.time) parts.push("Whole project: " + (b.ok ? "passed" : "failed") + " at " + clock(b.time));
      if (lm && lm.took !== undefined) parts.push("took " + span(lm.took));
      sub = parts.join(" · ");
    }
    fresh.push(chip("Lean", ls.text, sub, ls.tone, ls.title, { box: "lean", waiting: !!ls.wait || !!b.running }));

    // The boxes are put on the page only when something in them has changed.  So a click on a
    // link inside one is never lost to a redraw, and the stripe and the pulse run on undisturbed.
    const holder = el("div");
    fresh.forEach(c => holder.appendChild(c));
    const sig = holder.innerHTML;
    if (sig !== S.chipsSig) {
      S.chipsSig = sig;
      const chips = clear($("chips")), ms = Date.now();
      fresh.forEach(c => {
        // A box drawn anew takes up the movement where the old one was.
        if (c.classList.contains("waiting")) c.style.setProperty("--phase", (-(ms % 1600) / 1000) + "s");
        if (c.classList.contains("ended")) c.style.setProperty("--pulse", (-(ms - Number(c.getAttribute("data-ended"))) / 1000) + "s");
        chips.appendChild(c);
      });
      tick();
    }

    // Buttons
    const busy = S.busy || !!st.busy;
    document.querySelectorAll("#buttons button[data-act]").forEach(btn => {
      const a = btn.getAttribute("data-act");
      btn.className = ((!busy && st.next === a) ? "primary" : "") + (S.busyName === a ? " working" : "");
      btn.disabled = busy;
    });
    $("branchBtn").classList.toggle("working", S.busyName === "branch");

    // The band under the buttons: the fetch of Mathlib, a situation the panel refuses to
    // touch, or Mathlib's compiled files missing.
    const ban = $("banner");
    const info = st.project, mf = st.mathlib || {};
    let text = "", kind = "";
    if (mf.running) {
      kind = "fetching";
    } else if (g.situation.code === "diverged") {
      text = g.situation.text + " Press Get latest: the panel will offer to put your changes after GitHub's.";
    } else if (g.situation.code !== "ok") {
      text = g.situation.text + (g.situation.code === "gone" ? "" : " Press \"Copy report for Claude\" and paste the report into your chat.");
    } else if (info.mathlib && !info.mathlib_built) {
      kind = "mathlib";
      text = info.mathlib_partial
        ? "An earlier fetch of Mathlib's compiled files did not finish. Press Fetch Mathlib to go on with it; what was downloaded then is kept."
        : "This project uses Mathlib, and Mathlib's compiled files are not on this Mac yet. Lean cannot check files that use Mathlib until they are fetched: about half a gigabyte to download, 7 GB on the disk, a few minutes.";
    }
    const bsig = JSON.stringify([kind, text, busy, g.situation.code, mf.running ? [mf.phase, mf.percent, mf.since] : 0]);
    if (bsig !== S.bannerSig) {
      S.bannerSig = bsig;
      clear(ban);
      ban.className = (kind || g.situation.code === "diverged" || g.situation.code === "ok") ? "warn" : "";
      if (kind === "fetching") {
        const known = mf.percent !== undefined && mf.percent !== null;
        const fill = el("div", { class: "fill" });
        if (known) fill.style.width = Math.max(1, Math.min(100, mf.percent)) + "%";
        ban.appendChild(el("div", { class: "text" },
          el("div", null, "Fetching Mathlib's compiled files. ", el("span", { id: "mathlibPhase", text: mf.phase || "" }),
             known ? " (" + mf.percent + "%)" : "", " · ", clockEl(mf.since || st.now)),
          el("div", { class: "bar" + (known ? "" : " moving"), id: "mathlibBar" }, fill),
          el("div", { class: "small", text: "You can read and edit meanwhile. Lean is stopped until this has finished, then starts again by itself. Quitting the panel stops the fetch." })));
      } else if (text) {
        ban.appendChild(el("div", { class: "text", text }));
        if (kind === "mathlib") {
          ban.appendChild(el("button", { type: "button", id: "mathlibBtn", class: busy ? "" : "primary", disabled: busy, text: "Fetch Mathlib",
                                         title: "Fetches Mathlib's compiled files from Mathlib's own server.\nRuns: lake exe cache get", onclick: () => doAction("mathlib") }));
        }
      }
      ban.hidden = !(text || kind === "fetching");
      tick();
    }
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
    if (!res) { sum.textContent = leanView().status === "waiting" ? "Lean is waiting for Mathlib's compiled files." : "Waiting for Lean …"; return; }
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
                                      onclick: () => S.editor.gotoLine(r.line, nameCol(r.line, r.short)) },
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

  // One branch of the work that waits on GitHub: who changed it last, how GitHub's rebuild of it
  // ended, and its pull request.
  function waitingRow(w, g, gh, now) {
    const here = w.name === g.branch;
    const pr = (gh.prs || []).find(p => p.head === w.name);
    const b = (gh.builds || {})[w.sha];
    const name = el("div", { class: "name" });
    if (here) {
      name.appendChild(document.createTextNode(w.name));
      name.appendChild(el("span", { class: "here", text: "you are on it" }));
    } else {
      name.appendChild(el("a", { href: "#", text: w.name, title: "Open this branch in the panel", onclick: e => { e.preventDefault(); markSeen(w.name); switchTo(w.name); } }));
    }
    // Someone else put it there, or changed it, and you have not looked at it on this Mac.
    if (w.new) name.appendChild(el("button", { type: "button", class: "newtag", text: "new", "data-new": w.new,
                                                title: NEW_WHY[w.new] + "\nClick this mark to remove it.", onclick: () => markSeen(w.name, true) }));
    const last = el("div", { class: "sub" });
    if (b === "passed" || b === "failed" || b === "running") {
      // A rebuild that ran when GitHub was last read may have ended since: say how old that is.
      const old = b === "running" && gh.runs_seen && now - gh.runs_seen > 90;
      last.appendChild(el("span", { class: b === "failed" ? "bad" : "", text: "rebuild " + b + (old ? " " + ago(gh.runs_seen, now) : "") }));
    }
    if (gh.unseen !== "Not shown") {
      if (last.firstChild) last.appendChild(document.createTextNode(" · "));
      if (pr) last.appendChild(pullLink("pull request #" + pr.number, pr));
      else last.appendChild(document.createTextNode(gh.unseen ? "pull request not seen" : "no pull request yet"));
    }
    return el("div", { class: "waiting" + (here ? " current" : "") + (w.new ? " fresh" : ""), "data-branch": w.name }, name,
      el("div", { class: "sub", text: plural(w.ahead, "change") + " · last by " + w.author + (w.time ? ", " + ago(w.time, now) : "") }), last,
      pr && pr.asked ? el("div", { class: "sub asked", text: "Asked: " + pr.asked }) : null);
  }

  // A link that opens a pull request on the panel's own page (see "one pull request" below).
  function pullLink(text, pr) {
    return el("a", { href: "#", text, title: "Shows this pull request here: what it says, what was written under it, and Merge.\n" + (pr.title || ""),
                     onclick: e => { e.preventDefault(); openPull(pr.number); } });
  }

  const NEW_WHY = {
    branch: "This branch is new on GitHub since you last looked on this Mac.",
    changes: "This branch has changes on GitHub that you have not looked at on this Mac.",
    pull: "A pull request was opened for this branch since you last looked on this Mac.",
    asked: "What its pull request asks of you has changed since you last looked on this Mac.",
  };

  // You have looked at this branch as it now stands: its mark "new" goes.
  async function markSeen(branch, redraw) {
    try { await api("/api/seen", { branch }); } catch (e) { return; }
    if (redraw) refresh();
  }

  // Work that someone else has put on GitHub, or changed there, since you last looked.  What is
  // found when the page opens is said in the band; what arrives while the page is open is
  // announced like the end of a wait: sound, the tab's title and a notification as well.
  function watchArrivals(st) {
    const g = st.git || {}, gh = st.github || {};
    const list = (g.waiting || []).filter(w => w.new), now = {};
    list.forEach(w => { now[w.name] = w.new + " " + w.sha; });
    const fresh = list.filter(w => !S.arrived || S.arrived[w.name] !== now[w.name]);
    const first = !S.settled;
    // "At the start" lasts until the pull requests have been read once (or twenty seconds).
    if (!gh.unseen || Date.now() - S.began > 20000) S.settled = true;
    S.arrived = now;
    if (!fresh.length) return;
    const prOf = w => (gh.prs || []).find(p => p.head === w.name);
    let text;
    if (fresh.length === 1) {
      const w = fresh[0], pr = prOf(w), ask = pr && pr.asked ? " It asks: " + pr.asked : "";
      const n = pr ? "pull request #" + pr.number : "";
      text = w.new === "pull" ? "New on GitHub: " + n + " was opened for the branch " + w.name + "." + ask
           : w.new === "asked" ? "New on GitHub: " + n + " (branch " + w.name + ") now asks: " + ((pr && pr.asked) || "nothing in particular")
           : w.new === "changes" ? "New on GitHub: the branch " + w.name + " has changes, the last by " + w.author + "." + (pr ? " Its " + n + " is open." + ask : "")
           : "New on GitHub: the branch " + w.name + ", last changed by " + w.author + "." + (pr ? " Its " + n + " is open." + ask : "");
    } else {
      text = "New on GitHub: " + fresh.length + " branches hold something you have not looked at (" + fresh.map(w => w.name).join(", ") + ").";
    }
    text += " Marked \"new\" at the left, under On GitHub.";
    if (first) notice(true, text, true);
    else waitEnded({ ok: true, text, short: "New work on GitHub", stays: true, sign: "●" });
  }

  // When the pull requests and rebuilds were last read from GitHub.  The line stands apart from the
  // list below it, so that the passing minutes do not redraw that list under a click.
  function renderGhRead() {
    const st = S.st, gh = (st && st.github) || {}, n = $("ghRead");
    let text = "", title = "";
    if (gh.repo && gh.seen) {
      // "signed in": the reading was signed with the GitHub token that Git keeps, so GitHub counts it
      // for the person and not for the internet address.
      text = "Pull requests and rebuilds: read " + ago(gh.seen, st.now) + (gh.signed ? ", signed in" : "") + ".";
      const every = gh.idle && gh.idle < 600 ? "two minutes" : "ten minutes";
      title = "The panel reads them when it starts, after Get latest, when you come back to this page, and every " + every
            + " while the page is shown. After Send to GitHub it follows the rebuild until it has ended.";
      const c = gh.count;
      if (c) title += (gh.signed ? " Signed in with the token that Git keeps, you are allowed " + c.of + " readings an hour; "
                                 : " GitHub allows " + c.of + " readings an hour from one internet address; ")
                    + c.left + " are left until " + clock(c.until + 59) + ".";
      if (!gh.signed && gh.unsigned_why) title += " The readings are not signed: " + gh.unsigned_why;
    }
    if (n.textContent !== text) n.textContent = text;
    if (n.title !== title) n.title = title;
    n.hidden = !text;
  }

  function renderGithub() {
    const st = S.st;
    if (!st) return;
    renderGhRead();
    const g = st.git, gh = st.github || {};
    const box = el("div");
    if (gh.repo) box.appendChild(el("div", { class: "line" }, extLink(gh.repo, gh.url)));
    if (gh.error) box.appendChild(el("div", { class: "line small muted", id: "ghError", text: gh.error }));
    if (gh.note) box.appendChild(el("div", { class: "line small muted", id: "ghNote", text: gh.note }));
    if (gh.sign_note) box.appendChild(el("div", { class: "line small muted", id: "ghSign", text: gh.sign_note }));
    if (gh.pr) box.appendChild(el("div", { class: "line" }, "Pull request: ", pullLink("#" + gh.pr.number + " " + gh.pr.title, gh.pr)));
    else if (gh.compare_url && g.on_github && !g.on_default) {
      box.appendChild(el("div", { class: "line" }, gh.unseen ? "Whether this branch has a pull request was not seen. " : "No pull request for this branch yet. ", extLink("Open one on GitHub", gh.compare_url)));
    }
    // The default branch has moved on since this branch left it.
    const da = g.default_ahead;
    if (da && da.count > 0 && g.situation.code === "ok") {
      box.appendChild(el("div", { class: "line", id: "defaultAhead" }, da.name + " has " + plural(da.count, "change") + " that this branch lacks. ",
        el("a", { href: "#", id: "bringMain", text: "Bring " + (da.count === 1 ? "it" : "them") + " into this branch", onclick: e => { e.preventDefault(); bringMainFlow(); } })));
    }
    if (g.incoming && g.incoming.length) {
      box.appendChild(el("div", { class: "line", text: "New on GitHub for this branch (press Get latest):" }));
      g.incoming.forEach(c => box.appendChild(commitRow(c)));
    }
    // The work that waits: branches on GitHub with changes that the default branch does not hold yet.
    const waiting = g.waiting || [], lf = g.last_fetch || {}, def = g.default || "main";
    const named = new Set(waiting.map(w => w.name));
    if (waiting.length) {
      box.appendChild(el("div", { class: "line", id: "waitingHead", text: "Waiting on GitHub (not in " + def + " yet):" }));
      waiting.forEach(w => box.appendChild(waitingRow(w, g, gh, st.now)));
    } else if (lf.time && lf.ok) {
      box.appendChild(el("div", { class: "line small muted", id: "waitingHead", text: "Nothing waits on GitHub: " + def + " holds every branch that is there." }));
    }
    for (const p of (gh.prs || [])) {
      if (named.has(p.head) || (gh.pr && p.number === gh.pr.number)) continue;
      box.appendChild(el("div", { class: "line small" }, "Pull request ", pullLink("#" + p.number + " " + p.title, p), " (branch " + p.head + ")"));
    }
    const done = ((g.branches && g.branches.remote) || []).filter(n => n !== def && !named.has(n)).length;
    if (done && waiting.length) box.appendChild(el("div", { class: "line small muted", text: done === 1 ? "1 other branch on GitHub is already in " + def + "." : done + " other branches on GitHub are already in " + def + "." }));
    // Put on the page only when something in it has changed, so that a click on a link in it is
    // never lost to a redraw.
    const sig = box.innerHTML;
    if (sig !== S.githubSig) {
      S.githubSig = sig;
      const real = clear($("github"));
      while (box.firstChild) real.appendChild(box.firstChild);
    }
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
    if (S.file && S.file.lean) { scheduleLean(350); scheduleAbout(200); }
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
    S.aboutLive = true;
    scheduleAbout(200);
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
    if (!same) delete S.marks.lean;          // that mark was about the file shown until now
    S.file = f;
    S.saved = f.text;
    S.dirty = false;
    S.version++;
    S.loads++;
    S.leanSent = null;
    S.keepMine = null;
    if (same && keepCursor) S.editor.replaceText(f.text);
    else { S.editor.load(f.text, f.lean, f.editable); S.lastLean = null; }
    showCursor(S.editor.cursor());
    setNote(null);
    try { localStorage.setItem("leanPanel.last." + (S.st ? S.st.project.root : ""), path); } catch (e) { /* ignore */ }
    S.about = null;
    if (!(same && keepCursor)) S.aboutLive = false;
    renderFileBar(); renderFiles(); renderResults(); renderGoals(); renderAbout(); renderMessages();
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
      S.goneWas = gone;
      setNote("instead", gone + " is not among the files as they now stand on your Mac (another branch, or it was removed). The panel opened "
              + next + " instead. If the file is on GitHub in this branch, Get latest brings it.",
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
    if (res.done && !res.stale && v === S.version) scheduleAbout(0);          // Lean knows the text now: ask about the place at the cursor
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
      if (v.status === "waiting") {
        box.appendChild(el("div", { class: "small muted", text: "Lean is stopped while Mathlib's compiled files are fetched. It starts again by itself when they are here." }));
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

  // ------------------------------------------------------------ the place at the cursor

  // Lean's own word about the place the cursor is at: for a name its statement and the comment
  // written above it, for a tactic Lean's description of it, for an expression its type.  It is
  // what an editor shows when the mouse rests on a word.

  const isWordChar = s => /[\p{L}\p{N}_'.!?]/u.test(s);
  // The whole character at index i of a line (an index may point into the second half of a pair).
  function charAt(text, i) {
    if (i < 0 || i >= text.length) return null;
    const c = text.charCodeAt(i);
    if (c >= 0xDC00 && c <= 0xDFFF && i > 0) i--;
    return { at: i, s: String.fromCodePoint(text.codePointAt(i)) };
  }
  // Where to ask, for a cursor at column `col` of a line: the character under the cursor, or the
  // one before it when the cursor stands just behind a word.  Null on empty ground.
  function placeAt(text, col) {
    let here = charAt(text, col);
    const before = charAt(text, col - 1);
    if (!here || /\s/.test(here.s)) {
      if (!before || /\s/.test(before.s)) return null;
      here = before;
    } else if (!isWordChar(here.s) && before && isWordChar(before.s)) {
      here = before;
    }
    let a = here.at, b = here.at + here.s.length;
    if (isWordChar(here.s)) {
      for (let p = charAt(text, a - 1); p && isWordChar(p.s); p = charAt(text, a - 1)) a = p.at;
      for (let q = charAt(text, b); q && isWordChar(q.s); q = charAt(text, b)) b = q.at + q.s.length;
    }
    return { col: here.at, word: text.slice(a, b) };
  }
  // Where a result's name stands in the line that begins it.  A click on the result puts the cursor
  // there, so that the right column shows the result's whole statement, with the variables that
  // are declared further up.  0 when that line does not show the name.
  function nameCol(line0, name) {
    const doc = S.editor.view.state.doc;
    if (!name || line0 + 1 > doc.lines) return 0;
    const text = doc.line(line0 + 1).text;
    for (let k = text.indexOf(name); k >= 0; k = text.indexOf(name, k + 1)) {
      if (k > 0 && /\s/.test(text[k - 1]) && !isWordChar(text[k + name.length] || " ")) return k;
    }
    return 0;
  }
  // Is this place of a Lean text inside a comment?  (-- to the end of its line, or /- ... -/,
  // which may hold further ones.)  Lean answers for the proof around a comment, not for its words.
  function inComment(text, offset) {
    const DASH = 45, SLASH = 47, QUOTE = 34, BACK = 92, NL = 10;
    let depth = 0, i = 0;
    while (i < offset) {
      const c = text.charCodeAt(i), d = text.charCodeAt(i + 1);
      if (depth) {
        if (c === SLASH && d === DASH) { depth++; i += 2; }
        else if (c === DASH && d === SLASH) { depth--; i += 2; }
        else i++;
      } else if (c === DASH && d === DASH) {
        const end = text.indexOf("\n", i);
        if (end < 0 || end >= offset) return true;
        i = end + 1;
      } else if (c === SLASH && d === DASH) { depth++; i += 2; }
      else if (c === QUOTE) {
        for (i++; i < text.length && text.charCodeAt(i) !== QUOTE && text.charCodeAt(i) !== NL; i++) if (text.charCodeAt(i) === BACK) i++;
        i++;
      } else i++;
    }
    return depth > 0;
  }

  function scheduleAbout(delay) {
    clearTimeout(S.aboutTimer);
    S.aboutTimer = setTimeout(runAbout, delay);
  }

  async function runAbout() {
    const f = S.file;
    if (!f || !f.lean || S.stopped) { S.about = null; renderAbout(); return; }
    const c = S.editor.cursor(), doc = S.editor.view.state.doc, row = doc.line(c.line + 1);
    // Not before the person has put the cursor somewhere: a file opens with it at the very top.
    const p = S.aboutLive ? placeAt(row.text, c.col) : null;
    if (!p || inComment(S.editor.getText(), row.from + p.col)) { S.about = null; renderAbout(); return; }
    const key = S.version + ":" + c.line + ":" + p.col;
    if (S.about && S.about.key === key && !S.about.pending) return;
    const waiting = { key, pending: true, word: p.word };
    const L = S.lastLean;
    // Lean must have read the text as it stands; runLean asks again when it has.
    if (!L || !L.done || L.version !== S.version) { S.about = waiting; renderAbout(); return; }
    if (S.aboutBusy) { S.aboutAgain = true; return; }
    S.aboutBusy = true;
    S.about = waiting;
    renderAbout();
    let res = null;
    try { res = await api("/api/lean/about", { path: f.path, version: S.version, line: c.line, col: p.col }); } catch (e) { /* shown elsewhere */ }
    S.aboutBusy = false;
    const again = S.aboutAgain;
    S.aboutAgain = false;
    if (S.about === waiting) {
      if (!res) S.about = null;                              // the panel's program did not answer
      else if (res.stale) scheduleLean(0);                   // Lean has another text than the page thought
      else if (res.none) S.about = { key, none: true, word: p.word };
      else S.about = { key, word: p.word, text: res.text, cut: !!res.cut, range: res.range || null };
      renderAbout();
    }
    if (again) scheduleAbout(0);
  }

  // Lean writes its descriptions in Markdown.  The page draws the small part of Markdown that they
  // use, as text: nothing in a description is run or loaded.
  // `breaks`: the line breaks inside a paragraph are kept, as GitHub keeps them in a pull request.
  function mdBlocks(text, breaks) {
    const out = [], lines = String(text).replace(/\r\n?/g, "\n").split("\n");
    let para = [], list = null;
    const endPara = () => { if (para.length) { out.push({ t: "p", text: para.join(breaks ? "\n" : " ") }); para = []; } };
    const endList = () => { if (list) { out.push({ t: "ul", items: list }); list = null; } };
    for (let i = 0; i < lines.length; i++) {
      const l = lines[i];
      const fence = /^\s*(`{3,}|~{3,})\s*([\w-]*)\s*$/.exec(l);
      if (fence) {
        endPara(); endList();
        const body = [], close = new RegExp("^\\s*" + fence[1][0] + "{" + fence[1].length + ",}\\s*$");
        for (i++; i < lines.length && !close.test(lines[i]); i++) body.push(lines[i]);
        out.push({ t: "code", text: body.join("\n") });
        continue;
      }
      if (/^\s*(\*\s*\*\s*\*[\s*]*|-\s*-\s*-[\s-]*|_\s*_\s*_[\s_]*)$/.test(l)) { endPara(); endList(); out.push({ t: "hr" }); continue; }
      if (!l.trim()) { endPara(); endList(); continue; }
      const h = /^\s{0,3}#{1,6}\s+(.*?)\s*#*\s*$/.exec(l);
      if (h) { endPara(); endList(); out.push({ t: "h", text: h[1] }); continue; }
      const li = /^\s*(?:[-*+]|\d+[.)])\s+(.*)$/.exec(l);
      if (li) { endPara(); (list = list || []).push(li[1]); continue; }
      if (list && /^\s+\S/.test(l)) { list[list.length - 1] += " " + l.trim(); continue; }
      endList();
      para.push(l.trim());
    }
    endPara(); endList();
    // No rule at the top or the bottom, and never two in a row.
    return out.filter((b, i) => b.t !== "hr" || (i > 0 && i < out.length - 1 && out[i - 1].t !== "hr"));
  }
  function mdInline(parent, s) {
    let i = 0, plain = "";
    const flush = () => { if (plain) { parent.appendChild(document.createTextNode(plain)); plain = ""; } };
    const letter = ch => !!ch && /[\p{L}\p{N}]/u.test(ch);
    while (i < s.length) {
      const c = s[i];
      if (c === "`") {
        let k = 1;
        while (s[i + k] === "`") k++;
        const j = s.indexOf("`".repeat(k), i + k);
        if (j > i) { flush(); parent.appendChild(el("code", { text: s.slice(i + k, j).trim() || s.slice(i + k, j) })); i = j + k; continue; }
      } else if (c === "[") {
        const m = /^\[([^\]\n]+)\]\(([^)\s]+)\)/.exec(s.slice(i));
        if (m) {
          flush();
          if (m[2].indexOf("https://") === 0) parent.appendChild(el("a", { href: m[2], title: m[2], target: "_blank", rel: "noopener noreferrer", text: m[1] }));
          else parent.appendChild(document.createTextNode(m[1]));
          i += m[0].length;
          continue;
        }
      } else if (c === "*" || c === "_") {
        const mark = s[i + 1] === c ? c + c : c;
        const j = s.indexOf(mark, i + mark.length);
        const inner = j > i ? s.slice(i + mark.length, j) : "";
        // (A mark beside a letter or a digit is left as it is written: the underscore of left_inv is
        // part of the name, and the stars of 2*k and 3*m are signs.  In doubt the text stays whole.)
        if (inner && !/^\s|\s$/.test(inner) && !letter(s[i - 1]) && !letter(s[j + mark.length])) {
          flush();
          const n = el(mark.length === 2 ? "strong" : "em");
          mdInline(n, inner);
          parent.appendChild(n);
          i = j + mark.length;
          continue;
        }
      } else if (c === "\\" && i + 1 < s.length && /[\\`*_\[\](){}#+.!<>-]/.test(s[i + 1])) {
        plain += s[i + 1];
        i += 2;
        continue;
      }
      plain += c;
      i++;
    }
    flush();
  }
  function mdNodes(blocks) {
    return blocks.map(b => {
      if (b.t === "code") return el("pre", { text: b.text });
      if (b.t === "hr") return el("hr");
      if (b.t === "ul") { const u = el("ul"); b.items.forEach(x => { const li = el("li"); mdInline(li, x); u.appendChild(li); }); return u; }
      const n = el(b.t === "h" ? "h3" : "p");
      mdInline(n, b.text);
      return n;
    });
  }

  // "Preview.idempotent_eq_e.{u} {G : Type u} ... : x = e" names what it states; "G" or
  // "∀ (x : G), x ⊗ x = x" is a type alone.  The name, or null.
  function signatureName(code) {
    const m = /^([^\s:(){}\[\]⦃⦄,]+?)(?:\.\{[^}]*\})?(?=\s|$)/u.exec(code);
    if (!m || m[1] === "fun" || /^[∀∃λΣΠ¬]/u.test(m[1])) return null;
    let depth = 0;
    for (let i = 0; i < code.length; i++) {
      const ch = code[i];
      if ("([{⦃⟨".indexOf(ch) >= 0) depth++;
      else if (")]}⦄⟩".indexOf(ch) >= 0) depth = Math.max(0, depth - 1);
      else if (ch === ":" && !depth && /\s/.test(code[i - 1] || "") && /\s/.test(code[i + 1] || "")) return m[1];
    }
    return null;
  }
  // Lean prints a statement as one long run.  Here each hypothesis gets a line of its own and the
  // conclusion the last line.  Only the breaks between words change, never a character of the text.
  // Null when the text is short, has no hypotheses in brackets, or does not have that shape.
  function flowSignature(code) {
    const flat = code.replace(/\s*\n\s*/g, " ").trim();
    const parts = [];
    let depth = 0, cur = "", colon = -1;
    for (let i = 0; i < flat.length; i++) {
      const ch = flat[i];
      if (colon < 0 && !depth && ch === ":" && flat[i - 1] === " " && flat[i + 1] === " ") {
        parts.push(cur.trim());
        cur = "";
        colon = parts.length;
        continue;
      }
      if ("([{⦃⟨".indexOf(ch) >= 0) {
        if (colon < 0 && !depth && ch !== "⟨" && cur.trim() && /\s$/.test(cur)) { parts.push(cur.trim()); cur = ""; }
        depth++;
      } else if (")]}⦄⟩".indexOf(ch) >= 0) depth = Math.max(0, depth - 1);
      cur += ch;
    }
    if (colon < 2 || flat.length <= 44 || !cur.trim()) return null;
    const lines = [{ cls: "", text: parts[0] }];
    parts.slice(1, colon).forEach((b, i, all) => lines.push({ cls: "b", text: b + (i === all.length - 1 ? " :" : "") }));
    lines.push({ cls: "c", text: cur.trim() });
    return lines;
  }
  // The text of the file that an answer of Lean's is about, if it is short enough to show.
  function rangeText(r) {
    if (!r) return null;
    const doc = S.editor.view.state.doc;
    if (r.line + 1 > doc.lines) return null;
    const line = doc.line(r.line + 1).text;
    let t = r.end_line === r.line ? line.slice(r.col, r.end_col) : line.slice(r.col) + " …";
    t = t.trim();
    if (!t) return null;
    return t.length > 90 ? t.slice(0, 88) + " …" : t;
  }

  function renderAbout() {
    const sec = $("aboutBox"), f = S.file, a = S.about;
    clearTimeout(S.aboutWait);
    if (!f || !f.lean) { sec.hidden = true; return; }
    sec.hidden = false;
    const draw = (title, nodes) => {
      $("aboutTitle").textContent = "At the cursor" + (title ? ": " + title : "");
      const box = clear($("about"));
      box.className = nodes ? "about" : "";
      (nodes || [el("div", { class: "small muted", text: "Click on a name, a tactic or a symbol in the file. What Lean says about it appears here: the statement of a name, the description of a tactic, the type of an expression." })])
        .forEach(x => box.appendChild(x));
    };
    if (!a) return draw("", null);
    if (a.pending) {
      // Lean usually answers at once.  Only a longer wait is worth saying.
      S.aboutWait = setTimeout(() => { if (S.about === a) draw(a.word, [el("p", { class: "muted", text: "Waiting for Lean …" })]); }, 700);
      return;
    }
    if (a.none) return draw(a.word, [el("p", { class: "muted", text: "Lean has nothing to say about this place." })]);
    const blocks = mdBlocks(a.text);
    let title = a.word, nodes;
    if (blocks.length && blocks[0].t === "code") {
      const name = signatureName(blocks[0].text);
      if (name) {
        title = name;
        nodes = mdNodes(blocks);
        const lines = flowSignature(blocks[0].text);
        if (lines) {
          nodes[0] = el("pre", { class: "sig" });
          lines.forEach(l => nodes[0].appendChild(el("div", { class: l.cls, text: l.text })));
        }
      } else {
        // A type and no name: Lean gives the type of the expression that the cursor is in.
        const expr = rangeText(a.range);
        nodes = expr ? [el("div", { class: "lead", text: "The expression" }), el("pre", { text: expr }), el("div", { class: "lead", text: "has the type" })]
                     : [el("div", { class: "lead", text: "The expression around the cursor has the type" })];
        nodes = nodes.concat(mdNodes(blocks));
      }
    } else {
      // A description.  It is about the tactic or the notation that the place belongs to, which
      // begins where Lean's answer begins: the word `only` in `simp only [h]` belongs to `simp`.
      const r = a.range, doc = S.editor.view.state.doc;
      const head = r && r.line + 1 <= doc.lines ? placeAt(doc.line(r.line + 1).text, r.col) : null;
      if (head && head.word) title = head.word;
      nodes = mdNodes(blocks);
    }
    if (a.cut) nodes.push(el("p", { class: "muted", text: "(The rest is left out here: it is longer than the panel shows.)" }));
    draw(title, nodes);
  }

  // ------------------------------------------------------------ new files

  // Put the cursor at the end of the open file, ready for typing.
  function endOfFile() {
    const t = S.editor.getText().split("\n");
    S.editor.gotoLine(t.length - 1, t[t.length - 1].length);
  }

  async function openNew(res) {
    if (!res || !res.ok || !res.open) return;
    await loadFiles();
    renderFiles();
    try { await loadFile(res.open, false); } catch (e) { return notice(false, "The file was made, but the panel could not open it: " + e.message); }
    if (res.at_end) endOfFile(); else S.editor.focus();
  }

  async function newFileFlow() {
    if (S.busy) return;
    const cur = S.file ? S.file.path : "";
    const content = el("div");
    content.appendChild(el("p", { text: "The file is made on your Mac, empty, and opened here. GitHub does not see it until you record and send it." }));
    content.appendChild(el("label", { text: "Folder and name, ending in .lean, .md or .txt" }));
    const input = el("input", { type: "text", id: "dlgNewPath", spellcheck: "false", autocomplete: "off",
                                value: cur.indexOf("/") >= 0 ? cur.slice(0, cur.lastIndexOf("/") + 1) : "", placeholder: "For example: Preview/RightGroup.lean" });
    content.appendChild(input);
    const say = el("p", { class: "small muted plan", id: "dlgNewSay" });
    content.appendChild(say);
    const care = el("p", { class: "small caution", id: "dlgNewCare", hidden: true });
    content.appendChild(care);
    const tick = el("input", { type: "checkbox", id: "dlgNewImport", checked: true });
    const tickText = el("span");
    const tickRow = el("label", { class: "tick", hidden: true }, tick, tickText);
    content.appendChild(tickRow);
    let plan = null, seq = 0, timer = null;
    const draw = () => {
      say.className = "small plan " + (plan && !plan.ok && !plan.unfinished ? "bad" : "muted");
      say.textContent = !plan ? "" : plan.ok ? "Makes " + plan.path + "." + (plan.note ? " " + plan.note : "") : plan.problem;
      care.hidden = !(plan && plan.ok && plan.caution);
      care.textContent = care.hidden ? "" : plan.caution;
      const imp = plan && plan.ok && plan.imports;
      tickRow.hidden = !imp;
      if (imp) tickText.textContent = "Also add the line \"" + imp.line + "\" to " + imp.file + ". Without it, the check of the whole project and GitHub's rebuild do not read the new file.";
    };
    const ask = async () => {
      const mine = ++seq;
      let p = null;
      try { p = await api("/api/newfile/plan?path=" + encodeURIComponent(input.value)); } catch (e) { /* shown when the button is pressed */ }
      if (mine === seq) { plan = p; draw(); }
      return p;
    };
    input.addEventListener("input", () => { plan = null; draw(); clearTimeout(timer); timer = setTimeout(ask, 250); });
    ask();
    setTimeout(() => { input.focus(); input.setSelectionRange(input.value.length, input.value.length); }, 0);
    const pick = await openDialog("New file", content, [
      { label: "Cancel", value: null },
      { label: "Make the file", primary: true, check: async () => {
        clearTimeout(timer);
        const p = await ask();
        if (!p) return "The panel's program did not answer. Try again.";
        if (!p.ok) return p.problem;
        return { path: p.path, add_import: p.imports ? tick.checked : false };
      } },
    ]);
    clearTimeout(timer);
    if (!pick) return;
    // The new file takes the place of the open one in the editor.
    if (!(await settleUnsaved("make the new file", true))) return;
    await openNew(await doAction("newfile", pick));
  }

  async function logTodayFlow() {
    if (S.busy) return;
    let p = null;
    try { p = await api("/api/log/today"); } catch (e) { return notice(false, "Could not look for today's log: " + e.message); }
    if (S.file && S.file.path === p.path) { notice(true, "Today's log, " + p.path + ", is the file that is open."); return endOfFile(); }
    if (!p.exists && p.problem) return notice(false, "No log file was made. " + p.problem, true);
    if (!(await settleUnsaved(p.exists ? "open today's log" : "make today's log", true))) return;
    if (!p.exists) return openNew(await doAction("logtoday"));
    try { await loadFile(p.path, false); } catch (e) { return notice(false, "Could not open " + p.path + ": " + e.message); }
    notice(true, "Opened today's log, " + p.path + ".");
    endOfFile();
  }

  // ------------------------------------------------------------ actions

  // Which button shows the moving stripe while an action runs, and what the action is called.
  const BUTTON_OF = { get: "get", replay: "get", build: "build", record: "record", send: "send", undo: "undo", switch: "branch", newbranch: "branch", bringmain: "branch",
                      review: "review" };
  const NAME_OF = { get: "Get latest", replay: "Get latest", build: "Check whole project", record: "Record my change", send: "Send to GitHub",
                    undo: "Undo my edits", switch: "Switch branch", newbranch: "New branch", bringmain: "Bring main into this branch", review: "Review",
                    merge: "Merge" };

  async function doAction(name, extra) {
    if (S.busy) return null;
    S.busy = true;
    S.busyName = BUTTON_OF[name] || null;
    notice(true, "");
    renderTop();
    const body = Object.assign({ name, file: S.file ? S.file.path : null }, extra || {});
    $("lastText").textContent = "Working …";
    const t0 = nowS();
    const again = setInterval(refresh, 1500);
    let res = null;
    try {
      res = await api("/api/action", body);
    } catch (e) {
      notice(false, "The action did not run: " + e.message);
    }
    clearInterval(again);
    S.busy = false;
    S.busyName = null;
    if (res) {
      const took = nowS() - t0, long = took >= S.long && !res.started && !res.busy;
      S.st = null;                       // the answer to an action is always the newest state
      // The action's own words first: if the new state brings the end of a wait, that is said after.
      notice(!!res.ok, res.summary || "", !!res.stays || (long && staysAfter(took)));
      await applyState(res.state);
      // Files may have changed under Lean's feet: let it look at the open file afresh.
      if (["get", "switch", "undo", "replay", "bringmain"].indexOf(name) >= 0 && S.file && S.file.lean) { S.leanSent = null; scheduleLean(50); }
      // After sending, GitHub rebuilds the branch.  That wait begins now, before GitHub lists it.
      const gh = S.st && S.st.github;
      if (res.pushed && gh && !gh.unseen && gh.head && !S.rebuildWait && (gh.rebuild || {}).state === "none") {
        S.rebuildWait = { head: gh.head, since: nowS(), sent: true };
        delete S.marks.rebuild;
      }
      if (long) {
        const build = name === "build";
        waitEnded({ box: build ? "lean" : null, ok: !!res.ok, took, band: false, text: res.summary || "",
                    short: build ? (res.ok ? "Whole project passes" : "Whole project fails") : (NAME_OF[name] || "Action") + (res.ok ? ": done" : ": not done") });
      }
      renderTop();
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

  // The default branch has changes that the branch you are on lacks: bring them in (git merge).
  async function bringMainFlow() {
    if (S.busy || !S.st) return;
    const d0 = S.st.git.default || "main";
    if (!(await settleUnsaved("bring " + d0 + " into this branch", true))) return;
    await refresh();
    const g = S.st.git, da = g.default_ahead, d = g.default || "main";
    if (g.situation.code !== "ok") return notice(false, g.situation.text);
    if (!da || !da.count) return notice(true, "Nothing to bring: this branch already holds everything that " + d + " holds on GitHub.");
    const edited = g.files.filter(f => f.kind !== "new").map(f => f.path);
    if (edited.length) return notice(false, "Not done: you have changes that are not recorded yet (" + edited.join(", ") + "). Record or undo them first, then bring " + d + " in.");
    const content = el("div");
    content.appendChild(el("p", { text: d + " has " + plural(da.count, "change") + " that this branch (" + g.branch + ") lacks" + (da.count > da.commits.length ? ". The newest:" : ":") }));
    const list = el("div", { class: "commits" });
    da.commits.forEach(c => list.appendChild(commitRow(c)));
    content.appendChild(list);
    content.appendChild(el("p", { text: da.own > 0
      ? "The panel will combine them with your branch on your Mac (Git calls this a merge) and record the result as one more change of your branch."
      : "Your branch has no changes of its own, so it will simply move up to where " + d + " stands." }));
    content.appendChild(el("p", { text: "Nothing goes to GitHub until you press Send to GitHub. If " + d + " and your branch changed the same lines, Git cannot combine them by itself; the panel then withdraws the attempt and leaves everything as it is now." }));
    const pick = await openDialog("Bring " + d + " into this branch", content, [
      { label: "Cancel", value: null }, { label: "Bring " + (da.count === 1 ? "it" : "them") + " in", value: "go", primary: true }]);
    if (pick === "go") await doAction("bringmain");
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
    const da = g.default_ahead;
    if (da && da.count > 0 && g.situation.code === "ok") {
      m.appendChild(el("div", { class: "head", text: "This branch" }));
      add("Bring " + da.name + " into this branch …", da.name + " has " + plural(da.count, "change") + " that this branch lacks.", bringMainFlow, false);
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
      // The answer is an object, not the bare name: a text coming back from a check is shown as what is wrong.
      { label: "Start the branch", primary: true, check: () => input.value.trim() ? { name: input.value.trim() } : "Give a name." },
    ]);
    if (pick) await doAction("newbranch", { branch: pick.name });
  }

  async function copyReport() {
    let text;
    try { text = (await api("/api/report")).report; } catch (e) { return notice(false, "Could not make the report: " + e.message); }
    if (S.file) text += "\nOpen in the editor: " + S.file.path + (S.dirty ? " (unsaved edits)" : "") + "; Lean's messages: " + (((S.lastLean || {}).messages) || []).length + "\n";
    await copyText(text, "Report copied. Paste it into your chat with Claude (Command-V).", "Report for Claude");
  }

  // Put a text on the clipboard.  Where the browser refuses, show it, to be copied by hand.
  async function copyText(text, done, title) {
    try {
      await navigator.clipboard.writeText(text);
      toast(done);
    } catch (e) {
      const ta = el("textarea", { readonly: true });
      ta.value = text;
      const p = openDialog(title, el("div", null, el("p", { text: "Press Command-C to copy the selected text, then paste it into your chat with Claude." }), ta), [{ label: "Close", value: null, primary: true }]);
      ta.focus(); ta.select();
      await p;
    }
  }

  // The line the cursor is on, as a text for a chat with Claude: where it stands, the lines around
  // it, what Lean knows before and after it, and Lean's messages about those lines.
  function lineForClaude() {
    const f = S.file, st = S.st;
    if (!f || !st) return null;
    const g = st.git, n = S.editor.cursor().line, lines = S.editor.getText().split("\n");
    const L = S.lastLean, fresh = !!(L && L.version === S.version);
    const decl = ((fresh && L.results) || []).find(r => r.start !== undefined && r.start <= n && n <= r.end);
    let a, b;
    if (decl && decl.end - decl.start < 60) { a = decl.start; b = Math.min(decl.end, lines.length - 1); }
    else { a = Math.max(0, n - 12); b = Math.min(lines.length - 1, n + 6); }
    const out = [];
    out.push("From the Lean panel " + String((st.panel || {}).version || "").split(" ")[0] + ": project " + st.project.name + ", branch " + (g.branch || "none") + ".");
    out.push("File " + f.path + ", line " + (n + 1) + (decl ? ", in the " + decl.kind + " " + decl.name : "") + ".");
    // Can Claude read this very text on GitHub, or only here?
    const notes = [];
    if (S.dirty) notes.push("The file has edits that are not saved.");
    else if (g.files.some(x => x.path === f.path)) notes.push("The file has edits that are saved on this computer and not recorded.");
    if (g.branch && !g.on_github) notes.push("This branch is not on GitHub yet.");
    else if ((g.unsent || []).length) notes.push("This branch has " + plural(g.unsent.length, "recorded change") + " that GitHub does not have yet.");
    if (g.behind > 0) notes.push("GitHub has " + plural(g.behind, "change") + " of this branch that this computer lacks.");
    out.push(notes.length ? notes.join(" ") : "The file is as it stands on GitHub in this branch.");
    out.push("");
    const width = String(b + 1).length;
    for (let i = a; i <= b; i++) out.push((i === n ? "> " : "  ") + String(i + 1).padStart(width) + " | " + lines[i]);
    out.push("");
    if (!f.lean) {
      out.push("This is not a Lean file.");
    } else {
      const gl = fresh && L.goals;
      if (gl && gl.line === n) {
        if (!gl.blocks.length) out.push("Lean shows nothing at line " + (n + 1) + ": it is not inside a proof.", "");
        gl.blocks.forEach(bk => {
          out.push(bk.title + (bk.kind === "tactic" && bk.goals.length > 1 ? " (" + bk.goals.length + " goals)" : "") + ":");
          if (bk.kind === "note") out.push("    " + bk.text);
          else if (bk.kind === "tactic" && !bk.goals.length) out.push("    No goals left: this part is finished.");
          else bk.goals.forEach((t, i) => { if (i) out.push(""); t.split("\n").forEach(l => out.push("    " + l)); });
          out.push("");
        });
      } else {
        out.push("Lean has not answered for this line yet.", "");
      }
      const ms = (fresh && L.messages) || [];
      const here = ms.filter(m => m.line >= a && m.line <= b);
      if (here.length) {
        out.push("Lean's messages about these lines:");
        here.forEach(m => { out.push("  " + (SEV[m.severity] || "Note") + " at line " + (m.line + 1) + ":"); String(m.text).split("\n").forEach(l => out.push("    " + l)); });
      } else if (fresh && L.done) {
        out.push("Lean has no message about these lines.");
      }
      if (fresh && L.done) out.push("The whole file: " + $("resultsSummary").textContent);
      else out.push("Lean was still checking the file when this was copied.");
    }
    out.push("", "My question: ");
    return out.join("\n");
  }

  async function copyLine() {
    const text = lineForClaude();
    if (!text) return notice(false, "No file is open.");
    const what = "line " + (S.editor.cursor().line + 1) + (S.file.lean ? ", with what Lean says about it" : " of " + S.file.path);
    await copyText(text, "Copied: " + what + ". Paste it into your chat with Claude (Command-V) and add your question.", "This line, for Claude");
  }

  async function quit() {
    if (S.st && S.st.mathlib && S.st.mathlib.running) {
      const pick = await openDialog("Mathlib is still being fetched", el("p", { text: "Quitting the panel stops the fetch. What has been downloaded so far is kept: the next time, press Fetch Mathlib again and it goes on from there." }),
        [{ label: "Cancel", value: null, primary: true }, { label: "Quit and stop the fetch", value: "quit" }]);
      if (pick !== "quit") return;
    }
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
    // The file that was missing is back (Get latest brought it, or its branch is open again): the
    // notice about it has nothing left to say.
    if (S.noteKind === "instead" && S.goneWas && (S.files || []).some(f => f.path === S.goneWas)) { S.goneWas = null; setNote(null); }
  }

  // ------------------------------------------------------------ the review
  //
  // What to read before a branch goes into main.  The panel's program gathers it (see Review in
  // panel.py); the page only sets it out.  Every text is drawn as text.

  const TONE_OF = { proved: "ok", open: "warn", rests: "warn", axiom: "warn", axioms: "warn", unknown: "warn" };

  function showReview(on) {
    if (on) $("pull").hidden = true;
    document.querySelector("main").classList.toggle("reviewing", !!on || !$("pull").hidden);
    $("review").hidden = !on;
    if (on) { $("review").scrollTop = 0; reviewAge(); }
    else if (S.editor && $("pull").hidden) S.editor.focus();
  }

  // A review is of one state of the files.  When the branch has changed since, or a file has been
  // saved, recorded or brought from GitHub, the line beside the title says so.
  function reviewAge() {
    const d = S.review, st = S.st, w = $("reviewWhen");
    if (!d || !st || !st.git) return;
    // (both lists are put in order here, in the same way, so that the order the program used does not matter)
    const key = (branch, oid, files) => JSON.stringify([branch, oid || null, files.map(f => f[0] + "\n" + f[1]).sort()]);
    const now = key(st.git.branch, st.git.oid, (st.git.files || []).map(f => [f.path, f.kind]));
    const stale = !!(d.of && d.of[1]) && key(d.of[0], d.of[1], d.of[2] || []) !== now;
    const text = "made at " + clock(d.made) + ", change " + (d.head || "?") + (stale ? ". The branch or its files have changed since: click Review again." : "");
    if (w.textContent !== text) w.textContent = text;
    w.className = stale ? "small stale" : "small muted";
  }

  async function reviewFlow() {
    if (S.busy) return;
    // The review reads the files on your Mac, so what stands only in the editor has to be saved first.
    if (S.dirty && !(await settleUnsaved("make the review", false))) return;
    const res = await doAction("review");
    if (!res || !res.review) return;
    S.review = res.review;
    renderReview();
    showReview(true);
  }

  // From the review to the place in a file.
  async function openAt(path, line1) {
    showReview(false);
    try {
      if (!S.file || S.file.path !== path) await loadFile(path, false);
      S.editor.gotoLine(Math.max(0, line1 - 1), 0);
    } catch (e) { notice(false, "Could not open " + path + ": " + e.message); }
  }

  // A statement as Lean prints it: one hypothesis to a line when it is long.
  function sigNode(sig, plain) {
    const lines = plain ? null : flowSignature(sig);
    if (!lines) return el("pre", { text: sig });
    const pre = el("pre", { class: "sig" });
    lines.forEach(l => pre.appendChild(el("div", { class: l.cls, text: l.text })));
    return pre;
  }

  function diffNode(places) {
    const box = el("div", { class: "rdiff" });
    (places || []).forEach(p => {
      box.appendChild(el("div", { class: "at", text: "line " + p.at }));
      p.minus.forEach(l => box.appendChild(el("div", { class: "minus", text: "- " + l })));
      p.plus.forEach(l => box.appendChild(el("div", { class: "plus", text: "+ " + l })));
      if (p.more) box.appendChild(el("div", { class: "at", text: "… " + p.more + " more lines" }));
    });
    return box;
  }

  const EXAMPLES_SHOWN = 12;
  const CHANGED_HOW = {
    body: "Lean prints its statement as before. What changed is its body: what it is defined to be.",
    statement: "Lean prints the statement as before. The difference is in what is not printed: an implicit argument, a universe or an instance.",
    parts: "Lean prints its statement as before. What changed is one of its parts: a constructor, or something Lean made for it.",
    kind: "It is now a different kind of thing.",
  };

  // One result: its kind and name, where it stands, its comment, its statement, its state.
  function resultCard(r, how) {
    const card = el("div", { class: "rcard" });
    const gone = how === "removed";
    const label = r.name || (r.kind === "notation" ? "" : r.short);
    card.appendChild(el("div", { class: "rhead" },
      el("span", { class: "rkind", text: (r.private ? "private " : "") + r.kind }),
      label ? (gone ? el("span", { class: "rname", text: label })
                    : el("a", { href: "#", class: "rname", text: label, title: "Opens " + r.path + " at line " + r.line,
                                onclick: e => { e.preventDefault(); openAt(r.path, r.line); } })) : null,
      gone ? el("span", { class: "rwhere", text: r.path + ", line " + r.line + " (as it was)" })
           : el("a", { href: "#", class: "rwhere", text: r.path + ", line " + r.line, onclick: e => { e.preventDefault(); openAt(r.path, r.line); } }),
      r.paper ? el("span", { class: "rpaper", text: "Paper: " + r.paper, title: "The place in the paper that this result's comment names, on its line \"Paper: …\"." }) : null,
      el("span", { class: "spacer" }),
      r.state ? el("span", { class: "rmark " + (typeof TONE_OF[r.status] === "string" ? TONE_OF[r.status] : ""), text: r.state }) : null));
    const body = el("div", { class: "about" });
    if (r.doc) {
      const doc = el("div", { class: "rdoc" });
      mdNodes(mdBlocks(r.doc)).forEach(n => doc.appendChild(n));
      body.appendChild(doc);
    }
    const differs = how === "changed" && r.before && r.before.sig !== r.sig;
    if (differs) body.appendChild(el("div", { class: "rlabel", text: "Now, as Lean reads it" }));
    if (r.sig) body.appendChild(sigNode(r.sig, r.kind === "notation" || !r.name));
    (r.also || []).forEach(a => body.appendChild(el("p", { class: "lead", text: "Made with it: " + a.kind + " " + a.sig })));
    const ex = gone ? [] : (r.examples || []);
    if (ex.length) {
      body.appendChild(el("div", { class: "rlabel", text: "Worked examples that mention it (" + ex.length + ")",
                                   title: "Lean checks an example and then forgets it, so the panel finds the examples in the text of the files\nand ties one to this result when the example's statement names it." }));
      const ul = el("ul", { class: "rexamples" });
      ex.slice(0, EXAMPLES_SHOWN).forEach(e => ul.appendChild(el("li", null,
        el("code", { text: e.statement }),
        el("a", { href: "#", class: "where", text: e.path + ", line " + e.line, onclick: v => { v.preventDefault(); openAt(e.path, e.line); } }),
        e.sorry ? el("span", { class: "hollow", text: "contains sorry" }) : null)));
      if (ex.length > EXAMPLES_SHOWN) ul.appendChild(el("li", { class: "where", text: "… and " + (ex.length - EXAMPLES_SHOWN) + " more" }));
      body.appendChild(ul);
    }
    if (how === "changed") {
      if (differs) {
        body.appendChild(el("div", { class: "rlabel", text: "Before, as Lean read it" }));
        body.appendChild(sigNode(r.before.sig, false));
      } else if (r.before) {
        body.appendChild(el("p", { class: "rnote", text: CHANGED_HOW[r.what] || CHANGED_HOW.statement }));
      }
      if ((r.places || []).length) {
        body.appendChild(el("div", { class: "rlabel", text: "The lines that changed" }));
        body.appendChild(diffNode(r.places));
      }
    }
    if (how === "rests") body.appendChild(el("p", { class: "rnote", text: "Its wording is unchanged. It rests on: " + (r.why || []).join(", ") + "." }));
    if ((r.used_by || []).length) body.appendChild(el("p", { class: "rnote", text: "These rest on it, their wording unchanged: " + r.used_by.join(", ") + "." }));
    card.appendChild(body);
    return card;
  }

  function renderReview() {
    const d = S.review, box = clear($("reviewBody"));
    if (!d) return;
    const branchReview = d.mode !== "none" && !d.on_default;
    $("reviewTitle").textContent = branchReview ? "Review of the branch " + d.branch + ", against " + d.default : "Review of " + (d.branch || d.project);
    reviewAge();
    const h = t => box.appendChild(el("h3", { text: t }));

    h("The state of things");
    const ul = el("ul", { class: "rstate" });
    const MARKS = { ok: "✓", warn: "!", bad: "✗", info: "·" };
    d.state.forEach(l => ul.appendChild(el("li", { class: l.kind }, el("span", { class: "m", text: MARKS[l.kind] || "·" }), el("span", { text: l.text }))));
    box.appendChild(ul);

    const c = d.changes;
    if (c) {
      h(d.on_default ? "What is changed on this Mac" : "What this branch changes");
      const sum = el("div", { class: "rsum" });
      [["added", "new"], ["changed", "changed"], ["rests", "resting on a change"], ["removed", "removed"]].forEach(([k, w]) =>
        sum.appendChild(el("span", { class: c[k].length ? "n" : "", text: c[k].length + " " + w })));
      box.appendChild(sum);
      box.appendChild(el("p", { class: "small muted", text: c.exact
        ? "Compared result by result, as Lean holds them. A result is listed as changed when Lean's own form of it differs, whether or not its lines were touched."
        : "Compared by the text of the files only. The panel cannot tell here whether a statement whose lines are untouched still means the same." }));
      if (!(c.added.length || c.changed.length || c.rests.length || c.removed.length))
        box.appendChild(el("p", { text: "No statement or definition is new, changed or removed." }));
      [["added", "New"], ["changed", "Changed"], ["rests", "Wording unchanged, resting on something changed"], ["removed", "Removed"]].forEach(([k, title]) => {
        if (!c[k].length) return;
        box.appendChild(el("h4", { text: title + " (" + c[k].length + ")" }));
        c[k].forEach(r => box.appendChild(resultCard(r, k)));
      });
      if (c.quiet.length) {
        box.appendChild(el("h4", { text: "Changed without a change of meaning" }));
        const proofs = c.quiet.filter(q => q.what === "proof").map(q => q.name), texts = c.quiet.filter(q => q.what !== "proof").map(q => q.name);
        if (proofs.length) box.appendChild(el("p", { text: "Proof changed, statement " + (c.exact ? "the same" : "untouched") + ": " + proofs.join(", ") + "." }));
        if (texts.length) box.appendChild(el("p", { text: "Text changed, the same to Lean: " + texts.join(", ") + "." }));
      }
      if (c.comments.length) {
        box.appendChild(el("h4", { text: "Comments changed" }));
        c.comments.forEach(m => {
          const card = el("div", { class: "rcard" });
          card.appendChild(el("div", { class: "rhead" },
            el("a", { href: "#", class: "rname", text: m.name, onclick: e => { e.preventDefault(); openAt(m.path, m.line); } }),
            el("span", { class: "rwhere", text: m.path + ", line " + m.line })));
          card.appendChild(diffNode([{ at: m.line, minus: (m.before || "").split("\n").filter(x => x.trim()), plus: (m.after || "").split("\n").filter(x => x.trim()) }]));
          box.appendChild(card);
        });
      }
      if (c.lines.length) {
        box.appendChild(el("h4", { text: "Other changed lines in Lean files" }));
        box.appendChild(el("p", { class: "small muted", text: "Lines outside any single result: imports, variables, namespaces, options. They can change what the statements below them mean."
          + (c.exact ? " Lean's reading of every statement was compared, so such an effect shows above." : "") }));
        c.lines.forEach(f => {
          box.appendChild(el("div", { class: "rfile", text: f.path + (f.kind === "new" ? " (new file)" : f.kind === "removed" ? " (removed)" : "") }));
          box.appendChild(diffNode(f.places));
        });
      }
      const others = c.files.filter(f => f.group !== "lean");
      if (others.length) {
        box.appendChild(el("h4", { text: "Other files" }));
        const l = el("ul", { class: "rlist" });
        others.forEach(f => l.appendChild(el("li", { text: f.path + " (" + f.kind + ")" })));
        box.appendChild(l);
      }
    }

    if (d.listed) {
      h("Proofs that are missing");
      if (!d.waiting.length) box.appendChild(el("p", { text: "None." }));
      else {
        const l = el("ul", { class: "rlist" });
        d.waiting.forEach(r => l.appendChild(el("li", null,
          el("a", { href: "#", class: "mono", text: r.name || r.short, onclick: e => { e.preventDefault(); openAt(r.path, r.line); } }),
          " (" + r.path + ", line " + r.line + "): " + r.state)));
        box.appendChild(l);
      }
      h("Axioms");
      box.appendChild(el("p", { text: d.axioms.text }));
      if (d.axioms.declared.length || d.axioms.beyond.length) {
        const l = el("ul", { class: "rlist" });
        d.axioms.declared.forEach(n => l.appendChild(el("li", { text: n + " is declared as an axiom: assumed without proof." })));
        d.axioms.beyond.forEach(b => l.appendChild(el("li", { text: b.name + " rests on " + b.axioms.join(", ") + "." })));
        box.appendChild(l);
      }
    }
    if (d.flags.length) {
      h("Worth a look");
      d.flags.forEach(f => {
        const w = el("div", { class: "rflag" }, el("div", { text: f.text }));
        const l = el("ul");
        f.items.forEach(i => l.appendChild(el("li", { class: "mono", text: i })));
        w.appendChild(l);
        box.appendChild(w);
      });
    }
    if ((d.paper || []).length) {
      h("By the paper's numbering");
      box.appendChild(el("p", { class: "small muted", text: "Each of these results names its place in the paper, on a line \"Paper: …\" of its comment. "
        + "The panel shows what the comment says; whether the Lean statement says what the paper says is for you to read." }));
      const t = el("table", { class: "rtable" }, el("tr", null, el("th", { text: "In the paper" }), el("th", { text: "In Lean" }), el("th", { text: "Where" }), el("th", { text: "State" })));
      d.paper.forEach(p => t.appendChild(el("tr", null,
        el("td", { text: p.paper }),
        el("td", { class: "mono" }, el("a", { href: "#", text: p.name, onclick: e => { e.preventDefault(); openAt(p.path, p.line); } }), " (" + p.kind + ")"),
        el("td", { text: p.path + ", line " + p.line }),
        el("td", { text: p.state || "" }))));
      box.appendChild(t);
    }
    if (d.listed) {
      // (looked up with `has`: one of Lean's kinds is called "constructor", which every object of the browser answers to)
      const MANY = { class: "classes", inductive: "inductive types", opaque: "opaque declarations" }, ONE = { inductive: "inductive type", opaque: "opaque declaration" };
      const has = (table, k) => Object.prototype.hasOwnProperty.call(table, k);
      const kinds = Object.keys(d.counts).map(k => d.counts[k] + " " + (d.counts[k] === 1 ? (has(ONE, k) ? ONE[k] : k) : (has(MANY, k) ? MANY[k] : k + "s"))).join(", ");
      h("Every result of the project (" + d.total + ")");
      box.appendChild(el("p", { class: "small muted", text: kinds + ". Each is shown as Lean reads it, with every hypothesis written out. A click on a name opens its file there."
        + (d.examples ? " The files that Lean reads hold " + plural(d.examples, "worked example") + "." : "") }));
      d.every.forEach(f => {
        box.appendChild(el("div", { class: "rfile", text: f.path }));
        f.results.forEach(r => box.appendChild(resultCard(r, "all")));
      });
    }
  }

  // ------------------------------------------------------------ one pull request
  //
  // What a pull request says, what was written under it, how things stand with it, and the one
  // step the panel takes on GitHub at your word: the merge.  The panel's program reads it from
  // GitHub (see pull_page in panel.py); every text of it is drawn as text.

  function showPull(on) {
    if (on) $("review").hidden = true;
    document.querySelector("main").classList.toggle("reviewing", !!on || !$("review").hidden);
    $("pull").hidden = !on;
    if (on) $("pull").scrollTop = 0;
    else if (S.editor && $("review").hidden) S.editor.focus();
  }

  // `quiet`: the page stays as it is until the answer is there.  `fresh`: the pull requests and
  // rebuilds are read anew first (the button Read again).
  async function openPull(number, quiet, fresh) {
    if (S.pullBusy) return;
    S.pullBusy = true;
    if (!quiet) {
      S.pull = { number, title: S.pull && S.pull.number === number ? S.pull.title : null, loading: true };
      renderPull();
      showPull(true);
    }
    let p = null;
    try {
      p = await api("/api/pull?number=" + encodeURIComponent(number) + (fresh ? "&fresh=1" : ""));
    } catch (e) {
      p = { ok: false, number, summary: "The panel could not read the pull request: " + e.message };
    }
    S.pullBusy = false;
    S.pull = p;
    renderPull();
    refresh();                 // its mark "new" at the left goes
  }

  const FACT_MARKS = { ok: "✓", warn: "!", bad: "✗", info: "·" };
  function factList(facts) {
    const ul = el("ul", { class: "rstate" });
    (facts || []).forEach(l => ul.appendChild(el("li", { class: l.kind }, el("span", { class: "m", text: FACT_MARKS[l.kind] || "·" }), el("span", { text: l.text }))));
    return ul;
  }
  const dayClock = t => {
    const d = new Date(t * 1000);
    return d.getDate() + " " + ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"][d.getMonth()] + ", " + clock(t);
  };

  // What the page shows of a pull request is of one moment.  When GitHub's list no longer shows it
  // open, or shows its branch in another state, the page says so and Merge waits for Read again.
  function pullAge(st) {
    const p = S.pull, gh = (st && st.github) || {};
    if (!p || !p.ok || p.loading || gh.unseen) return;
    const now = (gh.prs || []).find(x => x.number === p.number);
    const stale = !now ? "It is no longer open on GitHub: it was merged or closed."
                : (now.sha && p.sha && now.sha !== p.sha) ? "Its branch has changed on GitHub since this page read it. Click Read again." : null;
    if ((p.stale || null) !== stale) { p.stale = stale; renderPull(); }
  }

  function renderPull() {
    const p = S.pull, box = clear($("pullBody")), btn = $("pullMergeBtn");
    if (!p) return;
    const busy = S.busy || !!(S.st && S.st.busy);
    const can = !!(p.ok && p.can_merge && !p.stale), why = p.stale || p.why_not || "";
    $("pullTitle").textContent = "Pull request #" + p.number + (p.title ? ": " + p.title : "");
    $("pullWhen").textContent = p.loading ? "reading it from GitHub …" : p.read ? "read from GitHub at " + clock(p.read) : "";
    btn.textContent = "Merge into " + ((p.default) || (S.st && S.st.git.default) || "main") + " …";
    btn.disabled = !can || busy || !!p.loading;
    btn.className = can && !busy ? "primary" : "";
    $("pullBackBtn").className = can ? "" : "primary";
    btn.title = can
      ? "Asks GitHub to merge this pull request into " + p.default + ".\nThe panel first shows what it knows and asks you to confirm."
      : (why ? "The panel will not merge it now: " + why : "Asks GitHub to merge this pull request.");
    if (p.loading) return;
    if (!p.ok) { box.appendChild(el("p", { class: "pnote", text: p.summary || "The pull request could not be shown." })); return; }
    const h = t => box.appendChild(el("h3", { text: t }));

    const facts = el("div", { class: "pfacts" }, "Branch ", el("span", { class: "mono", text: p.head || "?" }), " into ", el("span", { class: "mono", text: p.base || "?" }),
      p.author ? " · opened by " + p.author : "", p.created ? ", " + dayClock(p.created) : "",
      p.updated && p.created && p.updated - p.created > 60 ? " · last changed " + dayClock(p.updated) : "", " · ");
    facts.appendChild(extLink("Open it on GitHub", p.url));
    box.appendChild(facts);
    if (p.stale) box.appendChild(el("p", { class: "pnote", id: "pullStale", text: p.stale }));
    if (p.note) box.appendChild(el("p", { class: "pnote", text: p.note }));
    if (p.asked) box.appendChild(el("div", { class: "pasked", id: "pullAsked" }, el("span", { class: "k", text: "Asked of its readers" }), p.asked));

    h("How things stand");
    box.appendChild(factList(p.facts));
    box.appendChild(el("p", { class: "pmerge" + (can ? "" : " no"), id: "pullMergeLine",
      text: can ? "The panel can merge it at your word: the button \"" + btn.textContent + "\" is at the top right of this page."
                : "The panel will not merge it now. " + why }));

    h("What it says");
    if ((p.body || "").trim()) {
      const card = el("div", { class: "rcard" }), doc = el("div", { class: "about rdoc", id: "pullText" });
      mdNodes(mdBlocks(p.body, true)).forEach(n => doc.appendChild(n));
      card.appendChild(doc);
      box.appendChild(card);
    } else {
      box.appendChild(el("p", { class: "muted", text: "It has no description." }));
    }

    const said = p.comments || [];
    h("What was written under it" + (p.comments_read ? " (" + said.length + ")" : ""));
    if (!p.comments_read) box.appendChild(el("p", { class: "muted", text: "The comments were not read this time. Click Read again." }));
    else if (!said.length) box.appendChild(el("p", { class: "muted", text: "Nothing yet." }));
    said.forEach(c => {
      const card = el("div", { class: "rcard pcomment" });
      card.appendChild(el("div", { class: "pwho" }, el("b", { text: c.author || "someone" }),
        " " + (c.kind === "review" ? c.state : "commented") + (c.time ? " · " + dayClock(c.time) : "")));
      if ((c.body || "").trim()) {
        const doc = el("div", { class: "about rdoc" });
        mdNodes(mdBlocks(c.body, true)).forEach(n => doc.appendChild(n));
        card.appendChild(doc);
      }
      box.appendChild(card);
    });
    box.appendChild(el("p", { class: "small muted", text: "To write a comment, open the pull request on GitHub: the panel shows comments and does not write them." }));
  }

  // The merge: asked of GitHub only after you have seen what the panel knows and confirmed.
  async function mergeFlow() {
    const p = S.pull;
    if (!p || !p.ok || !p.can_merge || p.stale || S.busy) return;
    const content = el("div");
    content.appendChild(el("p", null, "Pull request #" + p.number + ": ", el("b", { text: p.title || "" })));
    content.appendChild(el("p", null, "Branch ", el("span", { class: "mono", text: p.head }), " into ", el("span", { class: "mono", text: p.default }), ", as the branch stands on GitHub now (change " + p.short + ")."));
    if (p.asked) content.appendChild(el("p", { text: "It asks: " + p.asked }));
    content.appendChild(factList(p.facts));
    content.appendChild(el("p", { text: "Merging changes " + p.default + " for everyone who works on the project. The panel cannot take a merge back." }));
    // (the Return key is Cancel here: a merge is not to happen by a stray key)
    const pick = await openDialog("Merge this pull request into " + p.default + "?", content, [
      { label: "Cancel", value: null, focus: true }, { label: "Merge into " + p.default, value: "go", primary: true, id: "merge" }]);
    if (pick !== "go") return;
    const res = await doAction("merge", { number: p.number, sha: p.sha });
    if (res && res.ok && res.merged) { S.pull = null; showPull(false); return; }
    renderPull();
    if (res && !res.busy) openPull(p.number, true);         // show how things stand now
  }

  // Bottom row: which version of the panel is running, and whether a newer one has come to the Mac
  // meanwhile (by Get latest, or with another branch).  The running program stays what it was.
  function renderVersion() {
    const p = (S.st && S.st.panel) || {};
    const text = p.version ? "Lean panel " + p.version : "";
    if ($("panelVersion").textContent !== text) $("panelVersion").textContent = text;
    const newer = p.newer ? "Version " + String(p.newer).split(" ")[0] + " is on your Mac: click Quit, then start the panel again" : "";
    const n = $("panelNewer");
    if (n.textContent !== newer) n.textContent = newer;
    n.hidden = !newer;
  }

  function renderAll() {
    renderTop(); renderFiles(); renderGithub(); renderActivity(); renderFileBar(); renderNotice(); renderVersion();
  }

  // Take a description of the state from the panel's program, unless a newer one is already shown.
  async function applyState(st) {
    if (S.st && st.now < S.st.now) return;
    const changed = !S.st || JSON.stringify(st.git.files) !== JSON.stringify(S.st.git.files) || st.git.branch !== S.st.git.branch;
    S.st = st;
    if (!S.leanBusy && st.lean) S.leanView = st.lean;
    watchRebuild(st);
    watchFetch(st);
    watchArrivals(st);
    renderAll();
    if (!$("review").hidden) reviewAge();
    if (!$("pull").hidden && S.pull && !S.pull.loading) {
      pullAge(st);
      const b = $("pullMergeBtn"), off = !(S.pull.ok && S.pull.can_merge && !S.pull.stale) || S.busy || !!st.busy;
      if (b.disabled !== off) renderPull();                     // (its Merge button follows what the panel is doing)
    }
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
        // The program reads GitHub's public information of its own accord only while this page is
        // shown, and afresh when the person comes back to it.
        const q = [];
        if (S.file) q.push("file=" + encodeURIComponent(S.file.path));
        if (!document.hidden) q.push("shown=1");
        if (S.back) { q.push("back=" + S.back); S.back = 0; }
        await applyState(await api("/api/state" + (q.length ? "?" + q.join("&") : "")));
      } catch (e) {
        /* api() already told the user */
      }
    })();
    try { await S.refreshing; } finally { S.refreshing = null; }
  }

  // A page that is not shown asks less often, except while something is awaited: the end of a
  // wait is what such a page is there to tell.
  function poll() {
    clearTimeout(S.pollTimer);
    if (S.stopped) return;
    const awaited = !!S.rebuildWait || S.fetching || !!(S.st && S.st.busy);
    refresh().then(() => { S.pollTimer = setTimeout(poll, document.hidden && !awaited ? 8000 : 2500); });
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
        else if (a === "review") reviewFlow();
        else doAction(a);
      });
    });
    $("branchBtn").addEventListener("click", branchMenu);
    $("saveBtn").addEventListener("click", save);
    $("reportBtn").addEventListener("click", copyReport);
    $("copyLineBtn").addEventListener("click", copyLine);
    $("newFileBtn").addEventListener("click", newFileFlow);
    $("logBtn").addEventListener("click", logTodayFlow);
    $("reviewBackBtn").addEventListener("click", () => showReview(false));
    $("reviewAgainBtn").addEventListener("click", reviewFlow);
    $("reviewCopyBtn").addEventListener("click", () => { if (S.review) copyText(S.review.text, "Review copied. Paste it where you want to keep it (Command-V).", "The review as text"); });
    $("pullBackBtn").addEventListener("click", () => showPull(false));
    $("pullAgainBtn").addEventListener("click", () => { if (S.pull) openPull(S.pull.number, false, true); });
    $("pullMergeBtn").addEventListener("click", mergeFlow);
    $("quitBtn").addEventListener("click", quit);
    $("activityBtn").addEventListener("click", () => { S.showActivity = !S.showActivity; renderActivity(); });
    $("notifyBtn").addEventListener("click", toggleNotify);
    $("soundBtn").addEventListener("click", toggleSound);
    document.addEventListener("pointerdown", freeAudio, true);
    document.addEventListener("keydown", freeAudio, true);
    window.addEventListener("blur", sampleIfDue);
    document.addEventListener("visibilitychange", sampleIfDue);
    try { S.notify = localStorage.getItem("leanPanel.notify") === "1"; } catch (e) { /* ignore */ }
    renderNotify();
    try { S.sound = localStorage.getItem("leanPanel.sound") === "1"; } catch (e) { /* ignore */ }
    renderSound();
    setInterval(tick, 1000);
    window.addEventListener("beforeunload", beforeUnload);
    const cameBack = () => { if (!document.hidden) { S.back = S.wentOut ? 2 : (S.back || 1); S.wentOut = false; poll(); } };
    document.addEventListener("visibilitychange", cameBack);       // from another tab
    window.addEventListener("focus", cameBack);                     // from another window or program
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

  window.LeanPanel = { state: S, scheduleNotes, playSound, lineForClaude, placeAt, inComment, mdBlocks, signatureName, flowSignature, nameCol,
                       renderReview, showReview, openPull, renderPull, showPull };          // for tests and for looking around in the browser's console
  start();
})();
