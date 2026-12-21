# Rebuilding the editor bundle

`page/editor.bundle.js` is CodeMirror 6 together with `editor-entry.js`, bundled into one file so that the page needs no network. It is rebuilt only when `editor-entry.js` or the CodeMirror version changes. This needs Node.js; using the panel does not.

In an empty folder, with `editor-entry.js` and `package.json` copied from here:

```
npm install
npx esbuild editor-entry.js --bundle --minify --format=iife --global-name=LeanEditor --target=firefox102,safari15,chrome100 --outfile=editor.bundle.js
```

Then copy `editor.bundle.js` to `page/`.

`page/abbreviations.json` is `dist/abbreviations.json` from the npm package `@leanprover/unicode-input` (version 0.1.13).
