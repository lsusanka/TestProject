// The editor of the Lean project panel.
// This file is bundled, together with CodeMirror 6 (MIT licence), into
// page/editor.bundle.js.  See src/README.md for how to rebuild the bundle.
//
// The typing of symbols (\otimes -> ⊗) follows the rules of the Lean 4
// extension for VS Code (package @leanprover/unicode-input, Apache-2.0),
// re-implemented here for CodeMirror; the table of abbreviations is that
// package's abbreviations.json.

import { EditorState, Compartment, StateField, StateEffect, Prec } from "@codemirror/state";
import { EditorView, keymap, lineNumbers, highlightActiveLine, highlightActiveLineGutter,
         drawSelection, Decoration } from "@codemirror/view";
import { defaultKeymap, history, historyKeymap, indentWithTab } from "@codemirror/commands";
import { StreamLanguage, syntaxHighlighting, indentUnit, bracketMatching } from "@codemirror/language";
import { classHighlighter } from "@lezer/highlight";
import { setDiagnostics, lintGutter } from "@codemirror/lint";
import { searchKeymap, search, highlightSelectionMatches } from "@codemirror/search";

// ---------------------------------------------------------------- Lean colours

const KEYWORDS = new Set(("theorem lemma def abbrev example instance structure class inductive axiom opaque " +
  "namespace section end open variable universe import private protected noncomputable partial unsafe mutual " +
  "where deriving extends by calc have show from fun match with at do let in if then else for return " +
  "set_option attribute local scoped macro syntax notation infixl infixr infix prefix postfix export " +
  "termination_by decreasing_by suffices").split(" "));

const leanMode = {
  name: "lean4",
  startState() { return { depth: 0 }; },
  copyState(s) { return { depth: s.depth }; },
  token(stream, state) {
    if (state.depth > 0) {
      while (!stream.eol()) {
        if (stream.match("/-")) state.depth++;
        else if (stream.match("-/")) { state.depth--; if (state.depth === 0) break; }
        else stream.next();
      }
      return "comment";
    }
    if (stream.eatSpace()) return null;
    if (stream.match("--")) { stream.skipToEnd(); return "comment"; }
    if (stream.match("/-")) {
      state.depth = 1;
      while (!stream.eol()) {
        if (stream.match("/-")) state.depth++;
        else if (stream.match("-/")) { state.depth--; if (state.depth === 0) break; }
        else stream.next();
      }
      return "comment";
    }
    if (stream.match(/^"(?:[^"\\]|\\.)*"?/)) return "string";
    if (stream.match(/^#[a-z_]+/)) return "keyword";
    if (stream.match(/^\d+(?:\.\d+)?/)) return "number";
    if (stream.match(/^[\p{L}_][\p{L}\p{N}_'!?]*/u)) {
      const w = stream.current();
      if (w === "sorry") return "invalid";
      return KEYWORDS.has(w) ? "keyword" : null;
    }
    stream.next();
    return null;
  },
};

// ---------------------------------------------------------- symbol abbreviations

function makeAbbreviations(table) {
  const keys = Object.keys(table);
  const cache = new Map();
  function byPrefix(p) {
    let hit = cache.get(p);
    if (hit === undefined) {
      hit = keys.filter(k => k.startsWith(p)).sort((a, b) => a.length - b.length);
      if (cache.size < 5000) cache.set(p, hit);
    }
    return hit;
  }
  function replacement(abbr) {
    if (abbr.length === 0) return undefined;
    const m = byPrefix(abbr)[0];
    if (m !== undefined) return table[m];
    const pre = replacement(abbr.slice(0, abbr.length - 1));
    return pre === undefined ? undefined : pre + abbr.slice(abbr.length - 1);
  }
  return {
    prefixExists: p => byPrefix(p).length > 0,
    uniqueAndComplete: p => byPrefix(p).length === 1 && Object.prototype.hasOwnProperty.call(table, p),
    replacement,
  };
}

const setAbbr = StateEffect.define();
const abbrMark = Decoration.mark({ class: "cm-abbr" });
const abbrField = StateField.define({
  create() { return null; },
  update(v, tr) {
    for (const e of tr.effects) if (e.is(setAbbr)) return e.value;
    if (v && tr.docChanged) {
      const from = tr.changes.mapPos(v.from, 1), to = tr.changes.mapPos(v.to, 1);
      if (to <= from || tr.state.doc.sliceString(from, from + 1) !== "\\") return null;
      return { from, to };
    }
    return v;
  },
  provide: f => EditorView.decorations.from(f, v => v ? Decoration.set([abbrMark.range(v.from, v.to)]) : Decoration.none),
});

function abbreviationSupport(table) {
  const A = makeAbbreviations(table);

  // Replace the tracked abbreviation by its symbol.  `then` is text typed right after it.
  function finish(view, v, then, keepSelection) {
    const abbr = view.state.doc.sliceString(v.from + 1, v.to);
    const sym = A.replacement(abbr);
    if (sym === undefined) {
      if (then) {
        view.dispatch({ changes: { from: v.to, insert: then }, selection: { anchor: v.to + then.length },
                        effects: setAbbr.of(then === "\\" ? { from: v.to, to: v.to + 1 } : null), userEvent: "input.type" });
      } else {
        view.dispatch({ effects: setAbbr.of(null) });
      }
      return true;
    }
    const cur = sym.indexOf("$CURSOR");
    const text = sym.replace("$CURSOR", "");
    const insert = text + (then || "");
    const spec = { changes: { from: v.from, to: v.to, insert }, userEvent: "input.type",
                   effects: setAbbr.of(then === "\\" ? { from: v.from + text.length, to: v.from + text.length + 1 } : null) };
    if (!keepSelection) spec.selection = { anchor: (cur >= 0 && !then) ? v.from + cur : v.from + insert.length };
    view.dispatch(spec);
    return true;
  }

  const input = EditorView.inputHandler.of((view, from, to, text) => {
    if (view.state.readOnly || view.composing || view.state.selection.ranges.length !== 1) return false;
    const v = view.state.field(abbrField);
    if (v && from === to && from === v.to) {
      const next = view.state.doc.sliceString(v.from + 1, v.to) + text;
      if (A.prefixExists(next)) {
        if (A.uniqueAndComplete(next)) {
          const sym = table[next];
          const cur = sym.indexOf("$CURSOR");
          const out = sym.replace("$CURSOR", "");
          view.dispatch({ changes: { from: v.from, to: v.to, insert: out }, effects: setAbbr.of(null),
                          selection: { anchor: cur >= 0 ? v.from + cur : v.from + out.length }, userEvent: "input.type" });
        } else {
          view.dispatch({ changes: { from, insert: text }, selection: { anchor: from + text.length },
                          effects: setAbbr.of({ from: v.from, to: v.to + text.length }), userEvent: "input.type" });
        }
        return true;
      }
      return finish(view, v, text, false);
    }
    if (text === "\\") {
      view.dispatch({ changes: { from, to, insert: "\\" }, selection: { anchor: from + 1 },
                      effects: setAbbr.of({ from, to: from + 1 }), userEvent: "input.type" });
      return true;
    }
    return false;
  });

  const keys = Prec.highest(keymap.of([
    { key: "Tab", run(view) { const v = view.state.field(abbrField); return v ? finish(view, v, "", false) : false; } },
    { key: "Enter", run(view) { const v = view.state.field(abbrField); if (v) finish(view, v, "", false); return false; } },
    { key: "Escape", run(view) { const v = view.state.field(abbrField); if (!v) return false; view.dispatch({ effects: setAbbr.of(null) }); return true; } },
  ]));

  // When the cursor leaves an abbreviation, replace it, as VS Code does.
  const leave = EditorView.updateListener.of(u => {
    const v = u.state.field(abbrField);
    if (!v || !u.selectionSet) return;
    const head = u.state.selection.main.head;
    if (head > v.from && head <= v.to) return;
    Promise.resolve().then(() => {
      const now = u.view.state.field(abbrField, false);
      if (now && now.from === v.from && now.to === v.to) finish(u.view, now, "", true);
    });
  });

  return [abbrField, input, keys, leave];
}

// ---------------------------------------------------------------------- the editor

const theme = EditorView.theme({
  "&": { height: "100%", fontSize: "var(--code-size, 14px)", backgroundColor: "var(--code-bg)", color: "var(--text)" },
  ".cm-scroller": { fontFamily: "var(--mono)", lineHeight: "1.55" },
  ".cm-content": { caretColor: "var(--text)" },
  ".cm-gutters": { backgroundColor: "var(--code-bg)", color: "var(--muted)", border: "none", borderRight: "1px solid var(--line)" },
  ".cm-activeLine": { backgroundColor: "var(--active-line)" },
  ".cm-activeLineGutter": { backgroundColor: "var(--active-line)", color: "var(--text)" },
  "&.cm-focused": { outline: "none" },
  "&.cm-focused .cm-cursor": { borderLeftColor: "var(--text)" },
  ".cm-selectionBackground, &.cm-focused .cm-selectionBackground": { backgroundColor: "var(--selection) !important" },
  ".cm-abbr": { textDecoration: "underline", textDecorationColor: "var(--accent)" },
  ".cm-tooltip": { backgroundColor: "var(--panel)", color: "var(--text)", border: "1px solid var(--line)", maxWidth: "640px" },
  ".cm-diagnostic": { fontFamily: "var(--mono)", fontSize: "12.5px", whiteSpace: "pre-wrap" },
  ".cm-panels": { backgroundColor: "var(--panel)", color: "var(--text)", borderColor: "var(--line)" },
});

const SEVERITY = { 1: "error", 2: "warning", 3: "info", 4: "hint" };

export function create(options) {
  const editable = new Compartment();
  const language = new Compartment();
  let quiet = false;

  function languageFor(isLean) {
    return isLean ? [StreamLanguage.define(leanMode), syntaxHighlighting(classHighlighter)] : [];
  }

  function extensions(isLean, canEdit) {
    return [
      lineNumbers(), highlightActiveLineGutter(), history(), drawSelection(), highlightActiveLine(),
      bracketMatching(), highlightSelectionMatches(), search({ top: true }), lintGutter(),
      EditorState.tabSize.of(2), indentUnit.of("  "),
      isLean ? abbreviationSupport(options.abbreviations || {}) : [],
      keymap.of([
        { key: "Mod-s", preventDefault: true, run() { if (options.onSave) options.onSave(); return true; } },
        indentWithTab, ...defaultKeymap, ...historyKeymap, ...searchKeymap,
      ]),
      language.of(languageFor(isLean)),
      editable.of([EditorState.readOnly.of(!canEdit), EditorView.editable.of(canEdit)]),
      theme,
      EditorView.updateListener.of(u => {
        if (quiet) return;
        if (u.docChanged && options.onChange) options.onChange();
        if ((u.docChanged || u.selectionSet) && options.onCursor) options.onCursor(cursorOf(u.state));
      }),
    ];
  }

  function cursorOf(state) {
    const head = state.selection.main.head;
    const line = state.doc.lineAt(head);
    return { line: line.number - 1, col: head - line.from };
  }

  const view = new EditorView({
    parent: options.parent,
    state: EditorState.create({ doc: options.text || "", extensions: extensions(!!options.lean, options.editable !== false) }),
  });

  function position(line, col) {
    const doc = view.state.doc;
    const n = Math.min(Math.max(line + 1, 1), doc.lines);
    const l = doc.line(n);
    return Math.min(l.from + Math.max(col, 0), l.to);
  }

  return {
    view,
    getText() { return view.state.doc.toString(); },
    // Load another text: forgets the undo history, as opening a file does.
    load(text, isLean, canEdit) {
      quiet = true;
      view.setState(EditorState.create({ doc: text, extensions: extensions(!!isLean, canEdit !== false) }));
      quiet = false;
    },
    // Replace the text but keep the place of the cursor where possible (the file changed on disk).
    replaceText(text) {
      const head = Math.min(view.state.selection.main.head, text.length);
      quiet = true;
      view.dispatch({ changes: { from: 0, to: view.state.doc.length, insert: text }, selection: { anchor: head } });
      quiet = false;
    },
    setEditable(canEdit) {
      view.dispatch({ effects: editable.reconfigure([EditorState.readOnly.of(!canEdit), EditorView.editable.of(canEdit)]) });
    },
    setMessages(list) {
      const diags = [];
      for (const m of list || []) {
        let from = position(m.line, m.col), to = position(m.endLine, m.endCol);
        if (to < from) to = from;
        if (to === from) { const l = view.state.doc.lineAt(from); to = Math.min(from + 1, l.to); if (to === from && from > l.from) from = from - 1; }
        diags.push({ from, to, severity: SEVERITY[m.severity] || "info", message: m.text });
      }
      view.dispatch(setDiagnostics(view.state, diags));
    },
    cursor() { return cursorOf(view.state); },
    lineCount() { return view.state.doc.lines; },
    gotoLine(line, col) {
      const pos = position(line, col || 0);
      view.dispatch({ selection: { anchor: pos }, effects: EditorView.scrollIntoView(pos, { y: "center" }) });
      view.focus();
    },
    focus() { view.focus(); },
  };
}
