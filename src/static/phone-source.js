// The phone's version of source.js: the pages read and write the phone's own copy, so they work
// without the PC. It also asks for the password and shows how the last sync went.

// --- The lock: a password every time the diary is opened -------------------------------

const LOCK_AFTER = 10 * 60 * 1000; // also after 10 minutes in the background, in milliseconds
const REMIND_AFTER = 3 * 24 * 60 * 60 * 1000; // 3 days of waiting to be sent

// sessionStorage is empty again after the app is closed. It holds no diary text.
function isLocked() {
  const left = Number(sessionStorage.getItem("leftAt"));
  return sessionStorage.getItem("open") !== "yes" || (left > 0 && Date.now() - left > LOCK_AFTER);
}

function lock() {
  sessionStorage.removeItem("open");
  location.href = "/";
}

async function isPassword(password) {
  if (await isKeptPassword(password)) return true;
  if (!await logInOnPc(password).catch(() => false)) return false;
  await keepPassword(password); // it was changed on the PC
  return true;
}

// Covers the page until the right password is typed, and returns it.
function askPassword(explanation = "") {
  return new Promise((done) => {
    const input = make("input", { type: "password", autocomplete: "current-password", required: true, ariaLabel: "Password" });
    const message = make("p", { role: "status" }, explanation);
    const form = make("form", { className: "row" }, input, make("button", { className: "main-button" }, "Open"));
    const icon = make("img", { src: "/static/icon-192.png", alt: "", width: 96, height: 96 });
    const screen = make("section", { id: "lock" }, icon, make("h1", {}, "Brick Diary"), form, message);
    form.onsubmit = async (event) => {
      event.preventDefault();
      message.textContent = "Checking…";
      if (!await isPassword(input.value)) {
        message.textContent = "Wrong password. If you changed it on the PC, the phone has to reach the PC once.";
        return;
      }
      screen.remove();
      done(input.value);
    };
    document.body.append(screen);
    input.focus();
  });
}

let letPageRead; // called once the password is right
const opened = new Promise((done) => { letPageRead = done; });

document.addEventListener("visibilitychange", () => {
  if (document.hidden) return sessionStorage.setItem("leftAt", Date.now());
  if (sessionStorage.getItem("open") && isLocked()) lock();
  sessionStorage.removeItem("leftAt");
});

// --- Sync ----------------------------------------------------------------------------------

const syncButton = make("button", {}, "Sync");
const syncStatus = make("span", { id: "sync-status", role: "status" });
let syncAsked = false; // true after a tap on Sync

async function showSync() {
  const { entries, since } = await phoneCopy.waiting();
  const last = await phoneCopy.fact("sync");
  const parts = [last.text, entries.length ? `${entries.length} waiting` : ""];
  const late = entries.length > 0 && Date.now() - since > REMIND_AFTER;
  if (late) parts.push("for days now. Start the diary on your PC, then tap Sync");
  syncStatus.textContent = parts.filter(Boolean).join(" · ");
  syncStatus.className = late || last.bad ? "bad" : "";
}

async function syncNow(password) {
  await phoneCopy.setFact("sync", { text: "Syncing…" });
  await showSync();
  (await navigator.serviceWorker.ready).active.postMessage({ sync: true, password }); // to offline.js
}

navigator.serviceWorker.onmessage = async ({ data }) => {
  await showSync();
  if (data.passwordNeeded && syncAsked) {
    syncAsked = false;
    return syncNow(await askPassword("The PC wants your password again before it syncs."));
  }
  syncAsked = false;
  // Show new entries, but never touch a page where you are writing, searching or selecting.
  const busyHere = find("words") || find("select-tools")?.hidden === false || (typeof editing !== "undefined" && editing);
  if (data.received && !busyHere) location.reload();
};

syncButton.onclick = () => { syncAsked = true; syncNow(); };

document.addEventListener("DOMContentLoaded", async () => {
  const logOut = document.querySelector('nav form[action="/logout"]');
  logOut.querySelector("button").textContent = "Lock";
  logOut.onsubmit = (event) => { event.preventDefault(); lock(); };
  document.querySelector("nav").append(syncButton, syncStatus);
  if (isLocked()) {
    const password = await askPassword();
    sessionStorage.setItem("open", "yes");
    syncNow(password); // once, each time the diary is opened
  } else if (/\/(history|import)/.test(document.referrer)) {
    syncNow(); // something may just have been changed on the PC's own pages
  } else {
    showSync();
  }
  sessionStorage.removeItem("leftAt");
  letPageRead();
});

// --- What the pages use, the same as in source.js -------------------------------------------

const PHOTO_ENDINGS = { "image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif", "image/webp": ".webp",
                        "video/mp4": ".mp4" };

const source = {
  async entries(trash = false) {
    await opened;
    return phoneCopy.entries(trash);
  },
  async entry(id) {
    await opened;
    return phoneCopy.entry(id);
  },
  async save(id, change) {
    const answer = await phoneCopy.save(id, change);
    showSync();
    return answer;
  },
  chosen: (id) => phoneCopy.chosen(id),

  async move(action, ids) {
    if (action !== "erase") return phoneCopy.move(ids, action === "delete");
    // Delete forever has to happen on both at once, so nothing half-erased stays behind.
    const waiting = (await phoneCopy.waiting()).entries;
    if (waiting.some((entry) => ids.includes(entry.id))) throw new Error("tap Sync first");
    const reply = await fetch("/api/entries/erase", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ids }),
      signal: AbortSignal.timeout(20000) }).catch(() => { throw new Error("this needs the PC"); });
    if (!reply.ok) throw new Error(reply.status === 401 ? "tap Sync first" : "error " + reply.status);
    await phoneCopy.forget(ids);
  },

  async addPhoto(file) {
    const ending = PHOTO_ENDINGS[file.type];
    if (!ending) throw new Error("Only png, jpg, gif, webp and mp4 files work.");
    const name = `${dayText(new Date())}-${randomId(6)}${ending}`;
    const cache = await caches.open("photos");
    await cache.put(source.photoAddress(name), new Response(file, { headers: { "Content-Type": file.type } }));
    await phoneCopy.addPhoto(name);
    return { name };
  },
  photoAddress: (name) => "/photo/" + encodeURIComponent(name),
};
