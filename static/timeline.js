// Keep the entry list where it was when another entry is opened.
const timeline = document.getElementById("timeline");
const currentItem = timeline.querySelector(".current");
timeline.scrollTop = Number(sessionStorage.getItem("timelineScroll")); // only a number, no text
if (currentItem) {
  const top = currentItem.offsetTop - timeline.scrollTop;
  if (top < 0 || top > timeline.clientHeight - 60) timeline.scrollTop = currentItem.offsetTop - 100;
}
window.addEventListener("pagehide", () => sessionStorage.setItem("timelineScroll", timeline.scrollTop));
