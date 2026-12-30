// The pages that are mainly a list: all entries, one day, or Trash. The address says which.
start(async () => {
  const trash = location.pathname === "/trash";
  const day = readDay(location.pathname.replace("/day/", ""));
  find("about-trash").hidden = !trash;
  find("about-day").hidden = !day;
  find("about-all").hidden = trash || day !== null;
  if (day) {
    find("day").textContent = `${day.getDate()} ${monthAndYear(day)}`;
    find("write-for-day").href = "/new?day=" + dayText(day);
  }
  const entries = await source.entries(trash);
  showTimeline(day ? entries.filter((entry) => entry.written_at.startsWith(dayText(day))) : entries, { trash });
});
