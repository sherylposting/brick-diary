// The page that puts a copy of the diary on a phone, or removes it again.
function progress(text, bad = false) {
  find("progress").textContent = text;
  find("progress").className = bad ? "bad" : "";
}

async function showWhatIsKept() {
  const isKept = await phoneCopy.fact("password") !== undefined;
  find("keep").hidden = isKept;
  find("kept").hidden = !isKept;
}

// Waits for the newest version of offline.js, also if an older one is already there.
async function startOfflineScript() {
  const registration = await navigator.serviceWorker.register("/offline.js");
  const fresh = registration.installing || registration.waiting;
  if (fresh) await new Promise((done) => {
    const check = () => { if (fresh.state === "activated") done(); };
    fresh.addEventListener("statechange", check);
    check();
  });
  return (await navigator.serviceWorker.ready).active;
}

find("keep").onsubmit = async (event) => {
  event.preventDefault();
  const password = find("password").value;
  try {
    progress("Checking the password…");
    if (!await logInOnPc(password)) return progress("Wrong password.", true);
    const isPromised = await navigator.storage.persist();
    const worker = await startOfflineScript();
    progress("Copying your diary to this phone. Keep this page open…");
    const answer = await new Promise((done) => {
      navigator.serviceWorker.onmessage = ({ data }) => done(data);
      worker.postMessage({ sync: true });
    });
    if (!answer.done) throw new Error(answer.text);
    await keepPassword(password); // last, because this marks the copy as complete
    sessionStorage.setItem("open", "yes");
    await showWhatIsKept();
    progress(`${answer.received} entries are now on this phone.` + (isPromised ? ""
      : " Chrome may delete them if the phone runs out of space, so sync often."));
  } catch (error) {
    progress(`That did not work: ${error.message}`, true);
  }
};

find("remove").onclick = async () => {
  const waiting = (await phoneCopy.waiting()).entries.length;
  const question = waiting ? `${waiting} entries are NOT on your PC yet and would be lost. Remove everything anyway?`
    : "Remove the diary from this phone? It stays on your PC.";
  if (!confirm(question)) return;
  for (const registration of await navigator.serviceWorker.getRegistrations()) await registration.unregister();
  for (const name of await caches.keys()) await caches.delete(name);
  await answered(indexedDB.deleteDatabase("diary"));
  sessionStorage.clear();
  find("kept").hidden = true;
  progress("Removed. You can now also delete the icon from your home screen.");
};

find("on-pc").hidden = !["127.0.0.1", "localhost"].includes(location.hostname);
showWhatIsKept();
