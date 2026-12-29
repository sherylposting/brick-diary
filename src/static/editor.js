// The entry page: reading, writing, draft autosave and the real Save.
const find = (id) => document.getElementById(id);
const box = find("box");
const titleBox = find("title");
const editor = find("editor");
const statusText = find("status");
const conflictBox = find("conflict");
const leaveDialog = find("leave");

let rev = Number(box.dataset.rev);        // the server revision our text is based on
// Title and text always travel together, packed into one string to compare.
const pack = (title, text) => JSON.stringify({ title, text });
const content = () => pack(titleBox.value, box.value);
const EMPTY = pack("", "");
let stored = content();                   // the last content the server confirmed
let official = pack(titleBox.dataset.saved, find("saved-text").value); // the last real Save
let pending = null;                       // a request without an answer yet
let busy = false;                         // true while waiting for the server
let failed = false;                       // true after a failure, until one works
let conflict = null;                      // the server's newer text, if there is one
let timer = null;
let editing = editor.className === "writing"; // false while reading
let plain = localStorage.getItem("plainEditor") === "yes"; // your choice, no diary text
let addingPhotos = false;                 // true while photos are being sent
let destination = null;                   // link to follow after saving, if any

const unsaved = () => pending !== null || conflict !== null || content() !== stored;
const isDraft = () => content() !== official;
const pause = (milliseconds) => new Promise((done) => setTimeout(done, milliseconds));

function setContent(packed) {
  const { title, text } = JSON.parse(packed);
  titleBox.value = title;
  box.value = text;
  copyIntoRich(); // this and the other "Rich" functions are in richtext.js
}

function lockTyping(locked) {
  titleBox.readOnly = box.readOnly = locked || !editing;
  setRichEditable(editing && !locked);
}

function show(message, bad = false) {
  statusText.textContent = message;
  statusText.className = bad ? "bad" : "";
}

function showStored() {
  if (isDraft()) show("Draft saved");
  else show(official !== EMPTY ? "Saved" : "");
}

function sendIn(milliseconds) {
  clearTimeout(timer);
  timer = setTimeout(() => send(), milliseconds);
}

// --- Talking to the server --------------------------------------------------

// send() stores a draft. send(true) is the real Save.
async function send(final = false) {
  clearTimeout(timer);
  if (busy || conflict) return;
  if (!final && !unsaved()) return showStored();
  busy = true;
  // A retry sends exactly what was sent before, even if you typed more since.
  // If the first try did arrive, the server recognises it and stores no copy.
  if (pending === null) pending = { content: content(), base: rev, final: final };
  try {
    const reply = await fetch("/api/entry/" + box.dataset.id, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...JSON.parse(pending.content), base: pending.base,
                             final: pending.final, written_at: box.dataset.written }),
      signal: AbortSignal.timeout(10000),
      keepalive: pending.content.length < 20000, // finish even if the tab closes
    });
    find("login-again").hidden = reply.status !== 401;
    if (!reply.ok && reply.status !== 409) throw new Error("not saved");
    const answer = await reply.json();
    const sent = pending;
    pending = null;
    failed = false;
    if (reply.status === 409) {
      lockTyping(true);
      if (content() !== sent.content) sendIn(0); // first store what was typed meanwhile
      else askWhichToKeep(answer);
      return;
    }
    rev = answer.rev;
    stored = sent.content;
    if (sent.final) official = sent.content;
    if (content() !== stored) sendIn(1000);
    else if (sent.final) openPage(destination);
    else showStored();
  } catch {
    failed = true;
    show("Not saved. Retrying…", true);
    sendIn(3000);
  } finally {
    busy = false;
  }
}

// Send everything now. True means the server has all of it.
async function sendAll() {
  do {
    while (busy) await pause(50);
    await send();
  } while (unsaved() && !failed && !conflict);
  return !unsaved();
}

// --- Finishing: save, discard or leave --------------------------------------

// Loading the page again shows the saved entry for reading.
function openPage(link) {
  if (link) location.href = link;
  else location.reload();
}

async function saveEntry(link = null) {
  if (addingPhotos) return show("Wait until the file is added, then save.", true);
  if (!isDraft()) return stopEditing();
  destination = link;
  lockTyping(true); // nothing can be typed between the draft and the Save
  if (await sendAll()) await send(true);
  lockTyping(conflict !== null);
}

async function stopEditing() {
  if (official !== EMPTY && await sendAll()) openPage();
}

// A new entry has no saved text to go back to, so the whole entry goes to Trash.
async function trashNewEntry(link) {
  try {
    const reply = await fetch("/entries/delete", {
      method: "POST", body: new URLSearchParams({ id: box.dataset.id }) });
    if (!reply.ok) throw new Error("not moved");
    openPage(link || "/");
  } catch {
    show("Could not discard. Your draft is still here.", true);
  }
}

async function discard(link) {
  if (!await sendAll()) return; // the draft must be in History first
  if (official === EMPTY) return trashNewEntry(link);
  setContent(official);
  if (await sendAll()) openPage(link);
}

function askBeforeLeaving(link = null) {
  const answer = (id, action) => {
    find(id).onclick = () => { leaveDialog.close(); action(); };
  };
  answer("leave-save", () => saveEntry(link));
  answer("leave-draft", async () => { if (await sendAll()) openPage(link); });
  answer("leave-discard", () => discard(link));
  answer("leave-cancel", () => focusText());
  find("leave-draft").hidden = link === null; // only makes sense when going elsewhere
  leaveDialog.showModal();
}

function clickedOff() {
  if (isDraft()) askBeforeLeaving();
  else stopEditing();
}

// --- The same page changed in two windows -----------------------------------

function askWhichToKeep(answer) {
  conflict = answer;
  find("other").textContent = (answer.title + "\n" + answer.text).trim() || "(empty)";
  conflictBox.hidden = false;
  show("Choose which text to keep", true);
}

function choose(title, text) {
  rev = conflict.rev;
  stored = pack(conflict.title, conflict.text);
  conflict = null;
  conflictBox.hidden = true;
  lockTyping(false);
  setContent(pack(title, text));
  send();
}

find("use-mine").onclick = () => choose(titleBox.value, box.value);
find("use-other").onclick = () => choose(conflict.title, conflict.text);
find("use-both").onclick = () => choose(
  titleBox.value || conflict.title, box.value + "\n\n" + find("other").textContent);

// --- Typing and clicking ----------------------------------------------------

function focusText(place = box.value.length) {
  if (!plain) return focusRich(place);
  box.focus();
  box.setSelectionRange(place, place);
}

function startEditing(event) {
  if (event.target.closest("video")) return; // playing is not editing
  if (editing || String(getSelection())) return; // or you were selecting text to copy
  let place = box.value.length;
  if (event.target === box) place = box.selectionStart;
  else if (event.type === "click") place = view.posAtCoords({ x: event.clientX, y: event.clientY }) ?? place;
  editing = true;
  editor.className = "writing";
  richBox.removeAttribute("tabindex");
  lockTyping(false);
  if (event.target === titleBox) titleBox.focus();
  else focusText(place);
}

// --- Photos and videos: button, paste and drag --------------------------------------------

// Put the line for a photo or video below the line the cursor is on.
function insertPhotoLine(name) {
  const text = box.value;
  const place = plain ? box.selectionEnd : view.state.selection.main.head;
  const lineStart = text.slice(0, place).lastIndexOf("\n") + 1;
  const nextBreak = text.indexOf("\n", place);
  const lineEnd = nextBreak < 0 ? text.length : nextBreak;
  const emptyLine = text.slice(lineStart, lineEnd).trim() === "";
  const insert = (emptyLine ? "" : "\n") + `[${name.endsWith(".mp4") ? "video" : "photo"}: ${name}]\n`;
  if (plain) {
    box.setRangeText(insert, lineEnd, lineEnd, "end");
    box.dispatchEvent(new Event("input")); // start the autosave
  } else {
    view.dispatch({ changes: { from: lineEnd, insert }, scrollIntoView: true,
                    selection: { anchor: lineEnd + insert.length } });
  }
}

async function addPhotos(files) {
  if (box.readOnly || addingPhotos) return show("Not added. Try again in a moment.", true);
  addingPhotos = true;
  let problem = null;
  for (const file of files) {
    show(`Adding ${file.name}…`);
    try {
      const form = new FormData();
      form.append("photo", file);
      const reply = await fetch("/api/photo", {
        method: "POST", body: form, signal: AbortSignal.timeout(600000) });
      find("login-again").hidden = reply.status !== 401;
      const answer = await reply.json();
      if (!reply.ok) throw new Error(answer.error);
      insertPhotoLine(answer.name); // only now, when the PC has the whole photo
    } catch (error) {
      problem = `${file.name} was not added: ${error.message}`;
    }
  }
  addingPhotos = false;
  if (await sendAll() && problem) show(problem, true);
}

find("add-photo").onclick = () => find("photo-files").click();
find("photo-files").onchange = (event) => {
  addPhotos([...event.target.files]);
  event.target.value = ""; // so the same photo can be chosen again
};
// "true" means before CodeMirror, which would insert a dropped file as text.
document.addEventListener("paste", (event) => {
  const files = [...event.clipboardData.files];
  if (!editing || !files.length || event.clipboardData.getData("text/plain")) return;
  event.preventDefault();
  event.stopPropagation();
  addPhotos(files);
}, true);
const hasFiles = (event) => event.dataTransfer.types.includes("Files");
document.addEventListener("dragover", (event) => {
  if (hasFiles(event)) event.preventDefault(); // allow dropping
}, true);
document.addEventListener("drop", (event) => {
  if (!hasFiles(event)) return;
  event.preventDefault(); // otherwise the browser leaves the diary and opens the file
  event.stopPropagation();
  const files = [...event.dataTransfer.files];
  startEditing(event);
  const place = plain ? null : view.posAtCoords({ x: event.clientX, y: event.clientY });
  if (place !== null) focusRich(place);
  addPhotos(files);
}, true);

// --- Plain text or formatted ------------------------------------------------------

function showPlainOrRich() {
  box.hidden = !plain;
  richBox.hidden = plain;
  find("plain").textContent = plain ? "Formatted" : "Plain text";
}

find("plain").onclick = () => {
  plain = !plain;
  localStorage.setItem("plainEditor", plain ? "yes" : "no");
  copyIntoRich(); // it may have missed typing in the plain box
  showPlainOrRich();
  focusText();
};
editor.addEventListener("click", startEditing);
richBox.addEventListener("keydown", (event) => {
  if (editing || event.key !== "Enter") return;
  event.preventDefault();
  startEditing(event);
});
find("save").onclick = () => saveEntry();
find("delete").onclick = async () => {
  if (content() === EMPTY && official === EMPTY) return openPage("/"); // nothing to delete
  if (await sendAll()) act("delete", [box.dataset.id]); // act() is in timeline.js
};

for (const field of [titleBox, box]) {
  field.addEventListener("input", () => {
    if (!failed) show("Typing…");
    sendIn(1000);
  });
  // Do not wait the full second when you leave the field or switch apps.
  field.addEventListener("blur", () => send());
}
titleBox.addEventListener("keydown", (event) => {
  if (event.key !== "Enter") return;
  event.preventDefault();
  focusText(0);
});
document.addEventListener("visibilitychange", () => send());

document.addEventListener("keydown", (event) => {
  const popup = document.querySelector("dialog[open]");
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "s") {
    event.preventDefault(); // not the browser's own "save page"
    if (editing && !popup) saveEntry();
  } else if (event.key === "Escape" && editing && !popup) {
    event.preventDefault();
    clickedOff();
  }
});

// A click counts as "off" only if it also began outside the editor. Otherwise
// selecting text and letting go of the mouse outside the box would count too.
let beganOutside = false;
document.addEventListener("pointerdown", (event) => {
  beganOutside = editing && !event.target.closest("#editor, #timeline, dialog, a, button");
});
document.addEventListener("click", (event) => {
  const link = event.target.closest("a[href]");
  if (event.defaultPrevented) return; // the list is selecting entries
  if (link) {
    const staysHere = link.target || "stays" in link.dataset || event.ctrlKey || event.metaKey || event.shiftKey;
    if (!editing || staysHere || !isDraft()) return;
    event.preventDefault();
    askBeforeLeaving(link.href);
  } else if (beganOutside && !event.target.closest("#editor, dialog")) {
    clickedOff();
  }
});
// Closing the tab: the browser asks, but only if the draft has not reached the PC.
window.addEventListener("beforeunload", (event) => {
  if (unsaved() || addingPhotos) event.preventDefault();
});

showPlainOrRich();
lockTyping(false);
if (editing) {
  focusText();
  if (isDraft()) show("Draft, not saved yet");
} else {
  richBox.tabIndex = 0; // so the keyboard can reach it; Enter starts editing
}
