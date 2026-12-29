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
const ATTACHMENT = /^\s*\[(photo|video|file): ([^\]\/\\]+)\]\s*$/;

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

// --- Drawing them -----------------------------------------------------------------

class Bullet extends CM.WidgetType {
  eq() { return true; }
  toDOM() {
    const dot = document.createElement("span");
    dot.textContent = "• ";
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
    image.src = "/photo/" + encodeURIComponent(this.name);
    image.alt = this.name;
    image.className = "photo";
    image.onload = () => view.requestMeasure();
    image.onerror = () => {
      holder.textContent = "Photo not found: " + this.name;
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
    video.src = "/photo/" + encodeURIComponent(this.name);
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
  const start = /^(?:(#{1,3}) |(> ?)|(\s*)- )/.exec(line.text);
  if (start) {
    const end = line.from + start[0].length;
    if (start[1]) lineStyle("fmt-h" + start[1].length);
    if (start[2]) lineStyle("fmt-quote");
    if (start[3] !== undefined) mark(end - 2, end, new Bullet());
    else mark(line.from, end);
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

// Enter continues a list or quote. Enter on an empty item ends it.
function continueList(view) {
  const { from, to } = view.state.selection.main;
  const line = view.state.doc.lineAt(from);
  const start = /^(\s*)(- |> |(\d+)\. )/.exec(line.text);
  if (!start || from !== to || from < line.from + start[0].length) return false;
  if (line.text.trim() === start[0].trim()) {
    view.dispatch({ changes: { from: line.from, to: line.to } });
  } else {
    const next = start[1] + (start[3] ? `${Number(start[3]) + 1}. ` : start[2]);
    view.dispatch({ changes: { from, insert: "\n" + next },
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
        ...CM.defaultKeymap, ...CM.historyKeymap,
      ]),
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
