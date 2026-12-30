// Opens one entry: fills the page first, and only then starts the scripts that work with the text.
const addScript = (name) => new Promise((done, failed) => {
  document.body.append(make("script", { src: "/static/" + name, onload: done,
                                        onerror: () => failed(new Error(name + " is missing")) }));
});

start(async () => {
  if (location.pathname === "/new") {
    // Choose an id now, so that retrying the first save cannot make two entries.
    const id = [...crypto.getRandomValues(new Uint8Array(8))].map((n) => n.toString(16).padStart(2, "0")).join("");
    history.replaceState(null, "", "/entry/" + id + location.search);
  }
  const id = location.pathname.replace("/entry/", "");
  const entry = await source.entry(id);
  const now = new Date();
  const chosenDay = readDay(new URLSearchParams(location.search).get("day")) || now;
  const written = entry.written_at || dayText(chosenDay) + "T" + now.toTimeString().slice(0, 8);
  const day = readDay(written);
  find("when").textContent = `${weekday(day, "long")} ${day.getDate()} ${monthAndYear(day)}, ${written.slice(11, 16)}`;
  for (const element of document.querySelectorAll(entry.trashed ? ".not-in-trash" : ".only-in-trash")) element.remove();

  const titleBox = find("title"), box = find("box");
  titleBox.value = entry.title;
  titleBox.dataset.saved = entry.saved_title;
  box.value = entry.text;
  find("saved-text").value = entry.saved_text;
  Object.assign(box.dataset, { id, rev: entry.rev, written });
  // An unfinished draft or an empty entry opens ready for writing.
  const isDraft = entry.title !== entry.saved_title || entry.text !== entry.saved_text;
  const writing = !entry.trashed && (isDraft || !(entry.saved_title || entry.saved_text));
  titleBox.readOnly = box.readOnly = !writing;
  find("editor").className = entry.trashed ? "in-trash" : writing ? "writing" : "reading";
  find("editor").hidden = false;

  await addScript("vendor/codemirror.js");
  await addScript("richtext.js");
  if (entry.trashed) {
    for (const button of document.querySelectorAll("[data-entry-action]")) {
      button.onclick = () => act(button.dataset.entryAction, [id]); // act() is in timeline.js
    }
  } else {
    find("history").href = "/history/" + id;
    await addScript("editor.js");
  }
  showTimeline(await source.entries(entry.trashed), { trash: entry.trashed, current: id });
});
