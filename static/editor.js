// Autosave for the day page.
const box = document.getElementById("box");
const statusText = document.getElementById("status");
const conflictBox = document.getElementById("conflict");
const loginLink = document.getElementById("login-again");

let rev = Number(box.dataset.rev); // the server revision our text is based on
let savedText = box.value;         // the last text the server confirmed
let pending = null;                // a save we sent but have no answer to yet
let busy = false;                  // true while waiting for the server
let failed = false;                // true after a failed save, until one works
let conflict = null;               // the server's newer text, if there is one
let timer = null;

function show(message, bad = false) {
  statusText.textContent = message;
  statusText.className = bad ? "bad" : "";
}

function unsaved() {
  return pending !== null || conflict !== null || box.value !== savedText;
}

function saveIn(milliseconds) {
  clearTimeout(timer);
  timer = setTimeout(save, milliseconds);
}

async function save() {
  clearTimeout(timer);
  if (busy || conflict) return;
  if (!unsaved()) return show("Saved");
  busy = true;
  // A retry sends exactly what was sent before, even if you typed more since.
  // If the first try did arrive, the server recognises it and stores no copy.
  if (pending === null) pending = { text: box.value, base: rev };
  try {
    const reply = await fetch("/api/entry/" + box.dataset.day, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(pending),
      signal: AbortSignal.timeout(10000),
      keepalive: pending.text.length < 20000, // finish even if the tab closes
    });
    loginLink.hidden = reply.status !== 401;
    if (!reply.ok && reply.status !== 409) throw new Error("not saved");
    const answer = await reply.json();
    const sent = pending.text;
    pending = null;
    failed = false;
    if (reply.status === 409) {
      box.readOnly = true;
      if (box.value !== sent) saveIn(0); // first store what was typed meanwhile
      else askWhichToKeep(answer);
    } else {
      rev = answer.rev;
      savedText = sent;
      if (box.value === savedText) show("Saved");
      else saveIn(1000);
    }
  } catch {
    failed = true;
    show("Not saved. Retrying…", true);
    saveIn(3000);
  } finally {
    busy = false;
  }
}

function askWhichToKeep(answer) {
  conflict = answer;
  document.getElementById("other").textContent = answer.text || "(empty)";
  conflictBox.hidden = false;
  show("Choose which text to keep", true);
}

function choose(text) {
  rev = conflict.rev;
  savedText = conflict.text;
  conflict = null;
  conflictBox.hidden = true;
  box.readOnly = false;
  box.value = text;
  if (unsaved()) save();
  else show("Saved");
}

document.getElementById("use-mine").onclick = () => choose(box.value);
document.getElementById("use-other").onclick = () => choose(conflict.text);
document.getElementById("use-both").onclick = () => choose(box.value + "\n\n" + conflict.text);

box.addEventListener("input", () => {
  if (!failed) show("Typing…");
  saveIn(1000);
});
// Put the time on its own line where the cursor is, or at the end at first.
box.setSelectionRange(box.value.length, box.value.length);
document.getElementById("add-time").onclick = () => {
  if (box.readOnly) return;
  const now = new Date();
  const time = [now.getHours(), now.getMinutes()].map((n) => String(n).padStart(2, "0")).join(":");
  const place = box.selectionEnd;
  const before = box.value.slice(0, place);
  const gap = before === "" || before.endsWith("\n") ? "" : "\n\n";
  box.setRangeText(gap + time + "\n", place, place, "end");
  box.focus();
  box.dispatchEvent(new Event("input")); // start the autosave
};
// Do not wait the full second when you leave the text box or switch apps.
box.addEventListener("blur", save);
document.addEventListener("visibilitychange", save);
// Ask before closing the page while something is not saved.
window.addEventListener("beforeunload", (event) => {
  if (unsaved()) event.preventDefault();
});
