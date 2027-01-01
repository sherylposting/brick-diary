// The entry list: drawing it, scroll position, selecting several entries, and deleting.
const timeline = find("timeline");
const selectButton = find("select");
const actionButtons = [...timeline.querySelectorAll(".select-action")];
const askDialog = find("ask");
let items = []; // the links in the list, once it is drawn

// --- Drawing -------------------------------------------------------------------

function drawItem(entry, isCurrent) {
  const { heading, snippet, photos, videos } = summary(entry);
  const day = readDay(entry.written_at);
  const details = [timeText(entry)];
  if (entry.is_draft) details.push("draft");
  if (entry.is_double) details.push("changed on both, open it to choose");
  if (entry.is_waiting) details.push("waiting");
  if (videos) details.push(videos === 1 ? "1 video" : videos + " videos");
  if (photos) details.push(photos === 1 ? "1 photo" : photos + " photos");
  const item = make("a", { className: isCurrent ? "item current" : "item", href: "/entry/" + entry.id },
    make("input", { type: "checkbox", tabIndex: -1, ariaLabel: "Select " + heading, hidden: true }),
    make("span", { className: "date" }, make("b", {}, String(day.getDate())), weekday(day, "short")),
    make("span", { className: "words" }, make("b", {}, heading), make("small", {}, details.join(" · ")),
         make("span", {}, snippet)));
  item.dataset.id = entry.id;
  return item;
}

// current is the id of the entry that is open beside the list, if any.
function showTimeline(entries, { trash = false, current = null } = {}) {
  let month = null;
  for (const entry of entries) {
    const itsMonth = monthAndYear(readDay(entry.written_at));
    if (itsMonth !== month) find("list").append(make("h2", {}, itsMonth));
    month = itsMonth;
    find("list").append(drawItem(entry, entry.id === current));
  }
  if (!entries.length) find("list").append(make("p", {}, "No entries here."));
  items = [...timeline.querySelectorAll(".item")];
  items.forEach(letClickSelect);
  selectButton.hidden = false;
  find("trash-link").hidden = trash;
  for (const button of actionButtons) button.hidden = (button.dataset.action === "delete") === trash;

  // Keep the list where it was when another entry is opened.
  const list = find("list");
  list.scrollTop = Number(sessionStorage.getItem("timelineScroll")); // only a number, no text
  const currentItem = timeline.querySelector(".current");
  if (currentItem) {
    const top = currentItem.offsetTop - list.scrollTop;
    if (top < 0 || top > list.clientHeight - 60) list.scrollTop = currentItem.offsetTop - 100;
  }
  // After Save or Back, the page returns to where it was. A normal link starts at the top.
  const scrollName = "scroll " + location.pathname;
  const { type } = performance.getEntriesByType("navigation")[0]; // "navigate", "reload" or "back_forward"
  if (type !== "navigate" && scrollY === 0) scrollTo(0, Number(sessionStorage.getItem(scrollName)));
  window.addEventListener("pagehide", () => {
    sessionStorage.setItem("timelineScroll", list.scrollTop);
    sessionStorage.setItem(scrollName, scrollY);
  });
}

// --- Delete, restore, delete forever -----------------------------------------

const QUESTIONS = { // action: [button, explanation]
  delete: ["Delete", "You can restore from Trash later."],
  erase: ["Delete forever", "This erases the text, its History and its photos. It cannot be undone."],
};

async function moveNow(action, ids) {
  try {
    await source.move(action, ids);
  } catch (error) {
    if (error.loginNeeded) location.href = "/login";
    find("ask-title").textContent = "That did not work";
    find("ask-text").textContent = `Check that the app is still running, then try again (${error.message}).`;
    find("ask-yes").hidden = true;
    if (!askDialog.open) askDialog.showModal();
    return;
  }
  if (action === "erase") location.href = "/trash";
  else location.href = action === "restore" && ids.length === 1 ? "/entry/" + ids[0] : "/";
}

function act(action, ids) {
  if (action === "restore") return moveNow(action, ids); // harmless, so no question
  const [button, explanation] = QUESTIONS[action];
  const what = ids.length === 1 ? "this entry" : `${ids.length} entries`;
  find("ask-title").textContent = `${button.replace("Delete", "Delete " + what)}?`;
  find("ask-text").textContent = explanation;
  find("ask-yes").textContent = button;
  find("ask-yes").hidden = false;
  find("ask-yes").onclick = () => moveNow(action, ids);
  askDialog.showModal();
  find("ask-cancel").focus(); // Enter by accident deletes nothing
}

find("ask-cancel").onclick = () => askDialog.close();

// --- Selecting ---------------------------------------------------------------

let selecting = false;
let lastClicked = null; // for Shift+click
const checkbox = (item) => item.querySelector("input");
const selected = () => items.filter((item) => checkbox(item).checked);

function showSelection() {
  find("select-count").textContent = `${selected().length} selected`;
  for (const button of actionButtons) button.disabled = selected().length === 0;
}

selectButton.onclick = () => {
  selecting = !selecting;
  selectButton.textContent = selecting ? "Cancel" : "Select";
  find("select-tools").hidden = !selecting;
  for (const item of items) {
    checkbox(item).hidden = !selecting;
    checkbox(item).checked = false;
  }
  lastClicked = null;
  showSelection();
};

find("select-all").onclick = () => {
  const everything = selected().length < items.length; // a second click clears them all
  for (const item of items) checkbox(item).checked = everything;
  showSelection();
};

for (const button of actionButtons) {
  button.onclick = () => act(button.dataset.action, selected().map((item) => item.dataset.id));
}

function letClickSelect(item, index) {
  item.addEventListener("click", (event) => {
    if (!selecting) return;
    event.preventDefault(); // select the entry instead of opening it
    // The browser undoes its own tick after preventDefault, so set ours afterwards.
    const wasChecked = event.target === checkbox(item) ? !checkbox(item).checked : checkbox(item).checked;
    const from = event.shiftKey && lastClicked !== null ? lastClicked : index;
    lastClicked = index;
    setTimeout(() => {
      const range = items.slice(Math.min(from, index), Math.max(from, index) + 1);
      for (const each of range) checkbox(each).checked = !wasChecked;
      showSelection();
    });
  });
}
