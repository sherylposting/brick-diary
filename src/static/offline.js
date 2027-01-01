// Runs in the background on a phone that keeps a copy of the diary, also when the PC is off.
// It answers with the pages stored on the phone, and it does the syncing. Doing that here and not
// in a page means that opening another entry cannot interrupt it.
importScripts("/static/source.js", "/static/phone-copy.js"); // here, "source" is the PC

// --- Pages and photos --------------------------------------------------------------

self.addEventListener("install", () => self.skipWaiting()); // use a new version straight away
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));

// One stored page serves many addresses: its script looks at the address and fills it in.
function storedAs(path) {
  if (path === "/trash" || path.startsWith("/day/")) return "/";
  if (path.startsWith("/entry/")) return "/new";
  if (path.startsWith("/calendar/")) return "/calendar/";
  return path;
}

const NEEDS_PC = `<!doctype html><meta name="viewport" content="width=device-width"><link rel="stylesheet" href="/static/style.css"><title>Diary</title>
<h1>This needs the PC</h1><p>History, Import, Export, Help and Password only work while the phone can
reach the diary on the PC.</p><p><a href="/">Back to the entries</a></p>`;

// A video player asks for a part of the file, like "bytes=5000-", when you jump ahead.
async function onePart(stored, range) {
  const file = await stored.blob();
  const [start, last] = range.replace("bytes=", "").split("-");
  const end = last ? Number(last) + 1 : file.size;
  return new Response(file.slice(Number(start), end), { status: 206, headers: {
    "Content-Type": file.type, "Content-Range": `bytes ${start}-${end - 1}/${file.size}` } });
}

// Stored files come first, so that opening the diary never waits for the PC.
async function answer(request) {
  const stored = await caches.match(storedAs(new URL(request.url).pathname), { ignoreVary: true });
  const range = request.headers.get("Range");
  if (stored) return range ? onePart(stored, range) : stored;
  try {
    return await fetch(request);
  } catch {
    if (request.mode !== "navigate") return Response.error();
    return new Response(NEEDS_PC, { headers: { "Content-Type": "text/html; charset=utf-8" } });
  }
}

self.addEventListener("fetch", (event) => {
  if (event.request.method === "GET") event.respondWith(answer(event.request));
});

async function storeFiles({ version, files }) {
  const name = "files " + version;
  const cache = await caches.open(name);
  for (const path of files) {
    const reply = await fetch(path.startsWith("/static/") ? path : path + "?phone=yes", { cache: "no-store" });
    if (!reply.ok || reply.redirected) throw new Error(`${path} could not be stored`);
    await cache.put(path, reply);
  }
  for (const old of await caches.keys()) if (old !== "photos" && old !== name) await caches.delete(old);
  await phoneCopy.setFact("version", version);
  self.registration.update(); // this script may have a new version too
}

// Removes stored photos that no entry on the phone mentions any more.
async function cleanPhotos() {
  const entries = await inOneStep(({ entries }) => answered(entries.getAll()));
  const waiting = (await phoneCopy.waiting()).photos;
  const everything = JSON.stringify(entries);
  const cache = await caches.open("photos");
  for (const request of await cache.keys()) {
    const name = decodeURIComponent(new URL(request.url).pathname.replace("/photo/", ""));
    if (!waiting.includes(name) && !everything.includes(name)) await cache.delete(request);
  }
}

// --- Syncing -------------------------------------------------------------------------

async function sendPhoto(name) {
  const stored = await (await caches.open("photos")).match(source.photoAddress(name));
  if (stored) await source.addPhoto(await stored.blob(), name);
  await phoneCopy.photoSent(name);
}

// Every step is crossed off as soon as the PC has it. If the connection breaks, the next sync
// goes on from there, and the PC recognises a step that did arrive but was not confirmed.
async function sendEntry({ id, written_at }) {
  let entry = await phoneCopy.tryStep(id);
  while (entry.steps.length) {
    const step = entry.steps[0];
    const reply = await source.save(id, { ...step, base: entry.pcRev, written_at });
    if (reply.conflict) await phoneCopy.changedOnBoth(id, reply);
    else await phoneCopy.stepSent(id, step, reply.rev);
    entry = await phoneCopy.tryStep(id); // read again, because you may be typing during the sync
  }
  for (const text of entry.aside) { // base -1 is never the newest, so the PC only adds it to History
    await source.save(id, { ...text, base: -1, final: false, written_at });
    await phoneCopy.asideSent(id);
  }
  if (entry.moved) {
    await source.move(entry.trashed ? "delete" : "restore", [id]);
    await phoneCopy.moveSent(id, entry.trashed);
  }
}

async function sync(password) {
  if (password && !await logInOnPc(password)) throw new Error("the PC did not accept the password");
  const now = await ask("/api/version", { signal: AbortSignal.timeout(10000) });
  const waiting = await phoneCopy.waiting();
  let sent = 0;
  const problems = [];
  const attempt = async (step) => { // one refused photo or entry must not hold up the others
    try {
      await step();
      return true;
    } catch (error) {
      if (!error.status || error.loginNeeded) throw error;
      problems.push(error.message);
      return false;
    }
  };
  for (const name of waiting.photos) await attempt(() => sendPhoto(name)); // before the entries that show them
  for (const entry of waiting.entries) if (await attempt(() => sendEntry(entry))) sent += 1;
  const received = await phoneCopy.takeChanges(await ask("/api/changes?since=" + (await phoneCopy.fact("newest") || 0)));
  if (now.version !== await phoneCopy.fact("version")) await storeFiles(now);
  await cleanPhotos();
  const text = `${sent} sent, ${received} received`;
  return { done: true, sent, received, bad: problems.length > 0,
           text: problems.length ? `${text}. Not sent: ${problems.join(", ")}` : text };
}

async function syncAndTell(password) {
  let result;
  try {
    result = await sync(password);
  } catch (error) {
    const unreachable = error instanceof TypeError || error.name === "TimeoutError";
    result = { passwordNeeded: error.loginNeeded === true, bad: !unreachable && !error.loginNeeded,
               text: unreachable ? "PC not reached" : error.loginNeeded ? "Password needed" : "Not synced: " + error.message };
  }
  await phoneCopy.setFact("sync", result); // for a page that opens just now and misses the message
  for (const page of await self.clients.matchAll({ type: "window", includeUncontrolled: true })) page.postMessage(result);
}

let running = null; // never two syncs at once
self.addEventListener("message", (event) => {
  if (!event.data.sync) return;
  running ??= syncAndTell(event.data.password).finally(() => { running = null; });
  event.waitUntil(running);
});
