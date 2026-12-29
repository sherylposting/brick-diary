// The entry list: scroll position, selecting several entries, and deleting.
const timeline = document.getElementById("timeline");
const items = [...timeline.querySelectorAll(".item")];
const selectButton = document.getElementById("select");
const actionButtons = [...timeline.querySelectorAll(".select-action")];
const askDialog = document.getElementById("ask");
const idsForm = document.getElementById("ids-form");

// --- Keep the list where it was when another entry is opened ----------------

const currentItem = timeline.querySelector(".current");
timeline.scrollTop = Number(sessionStorage.getItem("timelineScroll")); // only a number, no text
if (currentItem) {
  const top = currentItem.offsetTop - timeline.scrollTop;
  if (top < 0 || top > timeline.clientHeight - 60) timeline.scrollTop = currentItem.offsetTop - 100;
}
window.addEventListener("pagehide", () => sessionStorage.setItem("timelineScroll", timeline.scrollTop));

// --- Delete, restore, delete forever -----------------------------------------

const QUESTIONS = { // action: [button, explanation]
  delete: ["Delete", "You can restore from Trash later."],
  erase: ["Delete forever", "This erases the text, its History and its photos. It cannot be undone."],
};

function act(action, ids) {
  idsForm.querySelectorAll("input").forEach((input) => input.remove());
  for (const id of ids) {
    const input = document.createElement("input");
    input.type = "hidden";
    input.name = "id";
    input.value = id;
    idsForm.append(input);
  }
  idsForm.action = "/entries/" + action;
  if (action === "restore") return idsForm.submit(); // harmless, so no question
  const [button, explanation] = QUESTIONS[action];
  const what = ids.length === 1 ? "this entry" : `${ids.length} entries`;
  document.getElementById("ask-title").textContent = `${button.replace("Delete", "Delete " + what)}?`;
  document.getElementById("ask-text").textContent = explanation;
  document.getElementById("ask-yes").textContent = button;
  askDialog.showModal();
  document.getElementById("ask-cancel").focus(); // Enter by accident deletes nothing
}

document.getElementById("ask-cancel").onclick = () => askDialog.close();
// The buttons on an entry that is in Trash.
document.addEventListener("click", (event) => {
  const button = event.target.closest("[data-entry-action]");
  if (button) act(button.dataset.entryAction, [button.dataset.id]);
});

// --- Selecting ---------------------------------------------------------------

let selecting = false;
let lastClicked = null; // for Shift+click
const checkbox = (item) => item.querySelector("input");
const selected = () => items.filter((item) => checkbox(item).checked);

function showSelection() {
  document.getElementById("select-count").textContent = `${selected().length} selected`;
  for (const button of actionButtons) button.disabled = selected().length === 0;
}

selectButton.onclick = () => {
  selecting = !selecting;
  selectButton.textContent = selecting ? "Cancel" : "Select";
  document.getElementById("select-tools").hidden = !selecting;
  for (const item of items) {
    checkbox(item).hidden = !selecting;
    checkbox(item).checked = false;
  }
  lastClicked = null;
  showSelection();
};

document.getElementById("select-all").onclick = () => {
  const everything = selected().length < items.length; // a second click clears them all
  for (const item of items) checkbox(item).checked = everything;
  showSelection();
};

for (const button of actionButtons) {
  button.onclick = () => act(button.dataset.action, selected().map((item) => item.dataset.id));
}

items.forEach((item, index) => {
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
});
