// Where the pages get entries from and send changes to. This is the PC's version: it asks app.py.
// A phone uses phone-source.js instead, which reads and writes the copy stored on the phone.
// There, only the sync in offline.js uses this file.

async function ask(address, options = {}) {
  const reply = await fetch(address, { signal: AbortSignal.timeout(60000), ...options });
  if (reply.ok || reply.status === 409) return reply.json(); // 409 is a conflict, see save()
  const answer = await reply.json().catch(() => ({})); // some error pages are not JSON
  const error = new Error(answer.error || "error " + reply.status);
  error.status = reply.status;
  error.loginNeeded = reply.status === 401;
  throw error;
}

function sendJson(address, data, options = {}) {
  return ask(address, { method: "POST", headers: { "Content-Type": "application/json" },
                        body: JSON.stringify(data), ...options });
}

const source = {
  // All entries, newest first, as { id, written_at, title, text, is_draft }.
  entries: (trash = false) => ask("/api/entries" + (trash ? "?trash=yes" : "")),

  // One entry, with both its newest and its last saved text. An unknown id is a new, empty entry.
  entry: (id) => ask("/api/entry/" + id),

  // change is { title, text, base, final, written_at }, explained at save() in store.py.
  // The answer has conflict: true if the entry was changed somewhere else. Both texts are kept.
  save: (id, change) => sendJson("/api/entry/" + id, change, {
    signal: AbortSignal.timeout(10000),
    keepalive: change.title.length + change.text.length < 20000, // finish even if the tab closes
  }),

  // action is "delete" (to Trash), "restore" or "erase".
  move: (action, ids) => sendJson("/api/entries/" + action, { ids }),

  // Stores a photo or video. The answer has its new name, which only the phone chooses itself.
  addPhoto(file, name = "") {
    const form = new FormData();
    form.append("photo", file);
    form.append("name", name);
    return ask("/api/photo", { method: "POST", body: form, signal: AbortSignal.timeout(600000) });
  },
  photoAddress: (name) => "/photo/" + encodeURIComponent(name),
};
