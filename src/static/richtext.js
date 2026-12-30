// Shows an entry's Markdown as formatted text while you write, using CodeMirror.
// The normal text box (#box) keeps the real text: every change is copied into it,
// so saving works the same with or without this file's formatting.
const plainBox = document.getElementById("box");
const richBox = document.getElementById("rich");

// --- Finding the marks in one line --------------------------------------------

// \* is a literal star. Then **bold**, *italic* and ~~strikethrough~~.
const INLINE = new RegExp([
  /(?<escape>\\[*~#>])/,
  /\*\*(?=\S)(?<bold>.+?)(?<=[^\s\\])\*\*(?!\*)/,
  /(?<!\*)\*(?=[^\s*])(?<italic>.+?)(?<=[^\s\\*])\*(?!\*)/,
  /~~(?=\S)(?<strike>.+?)(?<=[^\s\\])~~/,
].map((part) => part.source).join("|"), "g");

// Calls mark(from, to) for characters to hide and style(from, to, name) for text.
function findInline(text, start, mark, style) {
  for (const match of text.matchAll(INLINE)) {
    const from = start + match.index;
    const to = from + match[0].length;
    if (match.groups.escape) {
      mark(from, from + 1);
      continue;
    }
    const name = ["bold", "italic", "strike"].find((each) => match.groups[each] !== undefined);
    const size = name === "italic" ? 1 : 2;
    mark(from, from + size);
    mark(to - size, to);
    style(from + size, to - size, "fmt-" + name);
    findInline(match.groups[name], from + size, mark, style); // bold inside italic, and so on
  }
}

// --- Lists ------------------------------------------------------------------------

const ITEM = /^(\s*)(- |(\d+)\. )/;
const levelOf = (item) => Math.floor(item[1].replace(/\t/g, "  ").length / 2); // two spaces or a tab per level

// Visits every numbered line. `next` is its number if it counts on from the item above it at the same
// level. Blank lines do not end a list, other text does. each() returns the number to count on from.
function eachNumber(doc, each) {
  let above = []; // above[1] is the last number one level in
  for (let i = 1; i <= doc.lines; i++) {
    const line = doc.line(i);
    const item = ITEM.exec(line.text);
    if (!item && line.text.trim()) above = [];
    if (!item) continue;
    const isFirst = above.length === 0;
    const level = levelOf(item);
    above.length = level + 1; // the next deeper list starts at 1 again
    above[level] = item[3] ? each(line, item[3], (above[level] || 0) + 1, isFirst) : above[level];
  }
}

// After you add, delete or move an item, the numbers below it follow. Only numbers that were counting
// on before are changed, so one you chose yourself stays, like "3. October" and "5. October".
const keepCounting = CM.EditorState.transactionFilter.of((edit) => {
  const deleting = edit.isUserEvent("delete");
  if (!edit.docChanged || !(deleting || edit.isUserEvent("input"))) return edit; // loading an entry changes nothing
  const counted = new Map(); // where the line is after the edit, and the number it had
  eachNumber(edit.startState.doc, (line, number, next) => {
    if (Number(number) === next) counted.set(edit.newDoc.lineAt(edit.changes.mapPos(line.to)).number, number);
    return Number(number);
  });
  const changes = [];
  eachNumber(edit.newDoc, (line, number, next, isFirst) => {
    const keep = counted.get(line.number) !== number || (isFirst && !deleting);
    if (keep || Number(number) === next) return Number(number);
    const from = line.from + line.text.indexOf(number);
    changes.push({ from, to: from + number.length, insert: String(next) });
    return next;
  });
  return changes.length ? [edit, { changes, sequential: true }] : edit; // one step, also for Ctrl+Z
});

// --- Drawing them -----------------------------------------------------------------

class Bullet extends CM.WidgetType {
  eq() { return true; }
  toDOM() {
    const dot = document.createElement("span");
    dot.textContent = "• ";
    dot.className = "fmt-marker";
    return dot;
  }
  ignoreEvent() { return false; }
}

class Photo extends CM.WidgetType {
  constructor(name) { super(); this.name = name; }
  eq(other) { return other.name === this.name; }
  toDOM(view) {
    const holder = document.createElement("span");
    const image = document.createElement("img");
    image.src = source.photoAddress(this.name);
    image.alt = this.name;
    image.className = "photo";
    image.onload = () => view.requestMeasure();
    image.onerror = () => {
      holder.textContent = (find("sync-status") ? "Photo is only on the PC: " : "Photo not found: ") + this.name;
      holder.className = "bad";
    };
    holder.append(image);
    return holder;
  }
  ignoreEvent() { return false; }
}

class Video extends CM.WidgetType {
  constructor(name) { super(); this.name = name; }
  eq(other) { return other.name === this.name; } // so typing elsewhere does not restart it
  toDOM(view) {
    const holder = document.createElement("span");
    const video = document.createElement("video");
    video.src = source.photoAddress(this.name);
    video.className = "photo";
    video.controls = true;
    video.preload = "metadata"; // only the first picture and the length, until you press play
    video.playsInline = true;
    video.onloadedmetadata = () => view.requestMeasure();
    video.onerror = () => {
      holder.textContent = "Video not found, or this browser cannot play it: " + this.name;
      holder.className = "bad";
    };
    holder.append(video);
    return holder;
  }
  ignoreEvent() { return true; } // clicks are for the play button, not for the text
}

const isEditable = (state) => state.facet(CM.EditorView.editable);

function drawLine(line, active, add) {
  const { Decoration } = CM;
  const lineStyle = (name) => add(Decoration.line({ class: name }), line.from);
  // On the line you are editing the marks stay visible, only paler.
  const mark = (from, to, widget) => add(active ? Decoration.mark({ class: "fmt-mark" })
    : Decoration.replace(widget ? { widget } : {}), from, to);
  const style = (from, to, name) => add(Decoration.mark({ class: name }), from, to);

  const [, kind, name] = ATTACHMENT.exec(line.text) || [];
  const isVideo = /\.mp4$/i.test(name); // also for "[file: x.mp4]" from older imports
  if (isVideo || kind === "photo") {
    const widget = isVideo ? new Video(name) : new Photo(name);
    if (active) add(Decoration.widget({ widget, side: 1 }), line.to);
    else add(Decoration.replace({ widget }), line.from, line.to);
    return;
  }
  const item = ITEM.exec(line.text);
  const start = item || /^(?:(#{1,3}) |(> ?))/.exec(line.text);
  if (item) {
    const end = line.from + item[0].length;
    add(Decoration.line({ class: "fmt-item", attributes: { style: "--level: " + levelOf(item) } }), line.from);
    if (item[1]) add(Decoration.replace({}), line.from, end - item[2].length); // style.css indents instead
    style(end - item[2].length, end, "fmt-marker");
    if (!item[3]) mark(end - 2, end, new Bullet());
  } else if (start) {
    lineStyle(start[1] ? "fmt-h" + start[1].length : "fmt-quote");
    mark(line.from, line.from + start[0].length);
  } else if (/^\s*\d\d:\d\d\s*$/.test(line.text)) {
    lineStyle("fmt-h3");
  }
  const skip = start ? start[0].length : 0;
  findInline(line.text.slice(skip), line.from + skip, mark, style);
}

function drawVisible(view) {
  const found = [];
  const add = (decoration, from, to = from) => found.push(decoration.range(from, to));
  const { doc, selection } = view.state;
  const writing = isEditable(view.state) && view.hasFocus;
  for (const visible of view.visibleRanges) {
    for (let place = visible.from; place <= visible.to;) {
      const line = doc.lineAt(place);
      const active = writing && selection.ranges.some((r) => r.from <= line.to && r.to >= line.from);
      drawLine(line, active, add);
      place = line.to + 1;
    }
  }
  return CM.Decoration.set(found, true);
}

const formatting = CM.ViewPlugin.fromClass(class {
  constructor(view) { this.decorations = drawVisible(view); }
  update(update) {
    if (update.docChanged || update.selectionSet || update.viewportChanged || update.focusChanged
        || isEditable(update.startState) !== isEditable(update.state)) {
      this.decorations = drawVisible(update.view);
    }
  }
}, { decorations: (plugin) => plugin.decorations });

// --- Keys -------------------------------------------------------------------------

// Ctrl+B and Ctrl+I: put marks around the selection, or take them away again.
function toggleMark(mark) {
  return (view) => {
    const { from, to } = view.state.selection.main;
    const size = mark.length;
    const before = view.state.sliceDoc(0, from);
    const after = view.state.sliceDoc(to);
    const stars = Math.min(/\**$/.exec(before)[0].length, /^\**/.exec(after)[0].length);
    const present = mark === "**" ? stars >= 2 : stars === 1 || stars === 3;
    view.dispatch(present
      ? { changes: [{ from: from - size, to: from }, { from: to, to: to + size }] }
      : { changes: [{ from, insert: mark }, { from: to, insert: mark }],
          selection: { anchor: from + size, head: to + size } });
    return true;
  };
}

// Tab and Shift+Tab: move list items in or out one level, together with the items under them.
// In normal text, Tab puts in a tab, and Shift+Tab takes one away from the start of the line.
function moveItems(inwards) {
  return (view) => {
    const { doc, selection, readOnly } = view.state;
    const { from, to, empty } = selection.main;
    if (readOnly) return false;
    if (inwards && empty && !ITEM.test(doc.lineAt(from).text)) {
      view.dispatch(view.state.replaceSelection("\t"), { userEvent: "input" });
      return true;
    }
    const last = doc.lineAt(to).number;
    const changes = [];
    let level = Infinity; // of the last selected item
    for (let i = doc.lineAt(from).number; i <= doc.lines; i++) {
      const line = doc.line(i);
      const item = ITEM.exec(line.text);
      if (i > last && !(item && levelOf(item) > level)) break;
      if (i <= last) level = item ? levelOf(item) : Infinity;
      if (!inwards) changes.push({ from: line.from, to: line.from + /^(\t| {0,2})/.exec(line.text)[0].length });
      else if (item) changes.push({ from: line.from, insert: "  " });
      else if (line.text) changes.push({ from: line.from, insert: "\t" });
    }
    view.dispatch({ changes, userEvent: "input" });
    return true;
  };
}

// Backspace at the start of an item moves it out one level, or makes it normal text.
function leaveItem(view) {
  const { from, empty } = view.state.selection.main;
  const line = view.state.doc.lineAt(from);
  const item = ITEM.exec(line.text);
  if (!item || !empty || from !== line.from + item[0].length) return false;
  if (item[1]) return moveItems(false)(view);
  view.dispatch({ changes: { from: line.from, to: from }, userEvent: "delete" });
  return true;
}

// Enter continues a list, quote or indented text. Enter on an empty item leaves it.
function continueList(view) {
  const { from, to } = view.state.selection.main;
  const line = view.state.doc.lineAt(from);
  const start = /^(\s*)(- |> |(\d+)\. )?/.exec(line.text);
  if (!start[0] || from !== to || from < line.from + start[0].length) return false;
  if (line.text.trim() === start[0].trim()) {
    if (!leaveItem(view)) view.dispatch({ changes: { from: line.from, to: line.to }, userEvent: "delete" });
  } else {
    const next = start[1] + (start[3] ? `${Number(start[3]) + 1}. ` : start[2] || "");
    view.dispatch({ changes: { from, insert: "\n" + next }, userEvent: "input",
                    selection: { anchor: from + 1 + next.length }, scrollIntoView: true });
  }
  return true;
}

// --- The editor itself --------------------------------------------------------------

const lockSetting = new CM.Compartment();
const lockValue = (on) => [CM.EditorView.editable.of(on), CM.EditorState.readOnly.of(!on)];
let copying = false; // true while text goes from the plain box into CodeMirror

const view = new CM.EditorView({
  parent: richBox,
  state: CM.EditorState.create({
    doc: plainBox.value,
    extensions: [
      CM.EditorView.cspNonce.of(plainBox.dataset.nonce), // lets it add its own styles
      CM.EditorView.lineWrapping,
      CM.EditorView.contentAttributes.of({
        "aria-label": "Entry", spellcheck: "true", autocorrect: "on", autocapitalize: "sentences" }),
      lockSetting.of(lockValue(false)),
      CM.history(),
      CM.keymap.of([
        { key: "Mod-b", run: toggleMark("**") },
        { key: "Mod-i", run: toggleMark("*") },
        { key: "Enter", run: continueList },
        { key: "Tab", run: moveItems(true), shift: moveItems(false) },
        { key: "Backspace", run: leaveItem },
        ...CM.defaultKeymap, ...CM.historyKeymap,
      ]),
      keepCounting,
      formatting,
      CM.EditorView.updateListener.of((update) => {
        if (!update.docChanged || copying) return;
        plainBox.value = update.state.doc.toString();
        plainBox.dispatchEvent(new Event("input")); // editor.js autosaves from here
      }),
      CM.EditorView.domEventHandlers({ blur: () => { plainBox.dispatchEvent(new Event("blur")); } }),
    ],
  }),
});

function copyIntoRich() {
  copying = true;
  view.dispatch({ changes: { from: 0, to: view.state.doc.length, insert: plainBox.value } });
  copying = false;
}

function setRichEditable(on) {
  view.dispatch({ effects: lockSetting.reconfigure(lockValue(on)) });
}

function focusRich(place) {
  view.dispatch({ selection: { anchor: place }, scrollIntoView: true });
  view.focus();
}

plainBox.hidden = true;
richBox.hidden = false;
