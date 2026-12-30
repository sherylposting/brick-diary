// The phone's own copy of the diary, in Chrome's built-in database (IndexedDB).
// Used by the pages (through phone-source.js) and by the background script (offline.js).
//
// entries: one record for each entry
//   id, written_at, title, text, saved_title, saved_text, trashed    the same as on the PC
//   rev      goes up by 1 with every change here, so that two open pages notice each other
//   pcRev    the PC's version that our text is based on
//   steps    saves the PC does not have yet, oldest first: { title, text, final, tried }
//            tried: it was sent, but the answer may have got lost. So it must stay as it is
//   moved    true if it went to Trash or back and the PC does not know yet
//   aside    texts that lost a conflict. They only still have to reach the PC's History
//   mine     after a change on both sides: the phone's text, until you have chosen
//   since    when it began waiting to be sent
// photos: names of photos the PC does not have yet. The pictures are in Chrome's cache "photos"
// facts:  single values: password, newest (the PC's change number), version, sync (how the last one went)

const answered = (request) => new Promise((done, failed) => {
  request.onsuccess = () => done(request.result);
  request.onerror = () => failed(request.error);
});

const phoneDb = (async () => {
  const request = indexedDB.open("diary", 1);
  request.onupgradeneeded = () => {
    request.result.createObjectStore("entries", { keyPath: "id" });
    request.result.createObjectStore("photos");
    request.result.createObjectStore("facts");
  };
  const db = await answered(request);
  db.onversionchange = () => db.close(); // so that /phone can remove everything
  return db;
})();

// Runs work() as one all-or-nothing step. "strict" waits until it is really on the phone's storage,
// because the page says "Saved" right after this.
async function inOneStep(work) {
  const names = ["entries", "photos", "facts"];
  const step = (await phoneDb).transaction(names, "readwrite", { durability: "strict" });
  const finished = new Promise((done, failed) => {
    step.oncomplete = done;
    step.onabort = () => failed(step.error || new Error("not stored"));
  });
  finished.catch(() => {}); // reported below
  let result;
  try {
    result = await work(Object.fromEntries(names.map((name) => [name, step.objectStore(name)])));
  } catch (error) {
    try { step.abort(); } catch { /* it has already stopped by itself */ }
    throw error;
  }
  await finished;
  return result;
}

const newRecord = (id) => ({ id, written_at: null, title: "", text: "", saved_title: "", saved_text: "",
                             trashed: false, rev: 0, pcRev: 0, steps: [], moved: false, aside: [], mine: null });
const isWaiting = (entry) => entry.steps.length > 0 || entry.moved || entry.aside.length > 0;

// The same as only_adds() in store.py: text was put in at one place and nothing was removed.
function onlyAdds(old, now) {
  let same = 0;
  while (same < old.length && old[same] === now[same]) same++;
  return now.length >= old.length && now.endsWith(old.slice(same));
}

// Changes one entry: work(entry) edits it. If work returns false, nothing is stored.
const changeEntry = (id, work) => inOneStep(async ({ entries }) => {
  const entry = await answered(entries.get(id)) || newRecord(id);
  if (work(entry) === false) return entry;
  entry.since = isWaiting(entry) ? entry.since || Date.now() : null;
  entries.put(entry);
  return entry;
});

const phoneCopy = {
  fact: (name) => inOneStep(({ facts }) => answered(facts.get(name))),
  setFact: (name, value) => inOneStep(({ facts }) => { facts.put(value, name); }),

  // --- For the pages -------------------------------------------------------------

  entry: (id) => inOneStep(async ({ entries }) => await answered(entries.get(id)) || newRecord(id)),

  async entries(trash) {
    const all = await inOneStep(({ entries }) => answered(entries.getAll()));
    return all.filter((entry) => entry.trashed === trash).map((entry) => {
      const { id, written_at, title, text, saved_title, saved_text } = entry;
      const shown = title || text ? { title, text } : { title: saved_title, text: saved_text };
      return { id, written_at, ...shown, is_draft: title !== saved_title || text !== saved_text,
               is_waiting: isWaiting(entry), is_double: entry.mine !== null };
    }).sort((a, b) => a.written_at === b.written_at ? (a.id < b.id ? -1 : 1) : a.written_at < b.written_at ? 1 : -1);
  },

  // The same rules as save() in store.py, but it remembers the steps for the PC.
  async save(id, { title, text, base, final, written_at }) {
    let conflict = false;
    const entry = await changeEntry(id, (entry) => {
      const last = entry.steps.at(-1);
      if (title === entry.title && text === entry.text) {
        if (!final || (title === entry.saved_title && text === entry.saved_text)) return false;
        if (last) last.final = true;
        else entry.steps.push({ title, text, final });
      } else if (entry.rev && base !== entry.rev) { // changed by another page, or by a sync
        conflict = true;
        entry.aside.push({ title, text });
        return true;
      } else {
        const grows = last && !last.final && !last.tried && onlyAdds(last.title, title) && onlyAdds(last.text, text);
        if (grows) entry.steps.pop();
        entry.steps.push({ title, text, final });
        entry.written_at ??= written_at;
        entry.rev += 1;
        Object.assign(entry, { title, text, trashed: false, moved: false }); // saving takes it out of Trash
      }
      if (final) Object.assign(entry, { saved_title: title, saved_text: text });
    });
    return { rev: entry.rev, title: entry.title, text: entry.text, conflict };
  },

  async move(ids, trashed) {
    for (const id of ids) {
      await changeEntry(id, (entry) => {
        if (!entry.written_at || entry.trashed === trashed) return false;
        entry.trashed = trashed;
        entry.moved = !entry.moved; // there and back again is nothing to send
      });
    }
  },

  chosen: (id) => changeEntry(id, (entry) => { entry.mine = null; }),
  forget: (ids) => inOneStep(({ entries }) => { for (const id of ids) entries.delete(id); }),

  // How much the PC does not have yet, and since when.
  waiting: () => inOneStep(async ({ entries, photos }) => {
    const list = (await answered(entries.getAll())).filter(isWaiting);
    return { entries: list, photos: await answered(photos.getAllKeys()),
             since: Math.min(...list.map((entry) => entry.since)) };
  }),

  addPhoto: (name) => inOneStep(({ photos }) => { photos.put(true, name); }),
  photoSent: (name) => inOneStep(({ photos }) => { photos.delete(name); }),

  // --- For the sync in offline.js --------------------------------------------------

  // Marks the oldest step as tried, and returns the entry.
  tryStep: (id) => changeEntry(id, (entry) => {
    if (!entry.steps.length) return false;
    entry.steps[0].tried = true;
  }),
  // The PC has this step. If you pressed Save on it meanwhile, it has to go once more.
  stepSent: (id, sent, rev) => changeEntry(id, (entry) => {
    entry.pcRev = rev;
    if (entry.steps[0].final === sent.final) entry.steps.shift();
  }),
  asideSent: (id) => changeEntry(id, (entry) => { entry.aside.shift(); }),
  moveSent: (id, trashed) => changeEntry(id, (entry) => { if (entry.trashed === trashed) entry.moved = false; }),

  // The entry was also changed on the PC. Show the PC's text, and keep ours until you choose.
  changedOnBoth: (id, pc) => changeEntry(id, (entry) => {
    entry.mine = { title: entry.title, text: entry.text };
    entry.aside.push(...entry.steps);
    entry.steps = [];
    entry.pcRev = pc.rev;
    entry.rev += 1;
    Object.assign(entry, { title: pc.title, text: pc.text, saved_title: pc.title, saved_text: pc.text });
  }),

  // Stores what the PC sent and returns how many entries are new or different.
  takeChanges: ({ entries: changed, gone, newest }) => inOneStep(async ({ entries, facts }) => {
    let received = 0;
    for (const pc of changed) {
      const old = await answered(entries.get(pc.id));
      if (old && isWaiting(old)) continue; // typed during this sync: that goes to the PC first
      const same = (...names) => old && names.every((name) => old[name] === pc[name]);
      if (!same("title", "text", "saved_title", "saved_text", "trashed")) received += 1;
      const rev = same("title", "text") ? old.rev : (old ? old.rev : 0) + 1;
      entries.put({ ...newRecord(pc.id), ...pc, rev, pcRev: pc.rev, mine: old ? old.mine : null });
    }
    for (const id of gone) {
      const old = await answered(entries.get(id));
      if (old && !isWaiting(old)) {
        entries.delete(id);
        received += 1;
      }
    }
    facts.put(newest, "newest");
    return received;
  }),
};

// --- The password ----------------------------------------------------------------

// The phone keeps a code made from the password, so it can check it without the PC.
// 600000 rounds make guessing slow.
async function passwordCode(password, salt) {
  const key = await crypto.subtle.importKey("raw", new TextEncoder().encode(password), "PBKDF2", false, ["deriveBits"]);
  const bits = await crypto.subtle.deriveBits({ name: "PBKDF2", hash: "SHA-256", salt, iterations: 600000 }, key, 256);
  return new Uint8Array(bits).join(" ");
}

async function keepPassword(password) {
  const salt = crypto.getRandomValues(new Uint8Array(16));
  await phoneCopy.setFact("password", { salt, code: await passwordCode(password, salt) });
}

async function isKeptPassword(password) {
  const kept = await phoneCopy.fact("password");
  return kept !== undefined && await passwordCode(password, kept.salt) === kept.code;
}

// Logs in on the PC. False means a wrong password. Throws an error if the PC cannot be reached.
async function logInOnPc(password) {
  const reply = await fetch("/login", { method: "POST", body: new URLSearchParams({ password }),
                                        signal: AbortSignal.timeout(10000) });
  if (reply.status === 429) throw new Error("Too many wrong passwords. Wait 5 minutes.");
  return reply.ok;
}
