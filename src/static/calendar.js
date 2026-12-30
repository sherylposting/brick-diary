// The calendar: one month, with the days that have entries filled in.
start(async () => {
  const today = new Date();
  const first = readDay(location.pathname.replace("/calendar/", "") + "-01")
    || new Date(today.getFullYear(), today.getMonth(), 1, 12);
  const dayOfMonth = (number) => new Date(first.getFullYear(), first.getMonth(), number, 12);
  const monthLink = (date) => "/calendar/" + dayText(date).slice(0, 7);
  find("month").textContent = monthAndYear(first);
  find("month-before").href = monthLink(dayOfMonth(0)); // day 0 is the last day of the month before
  find("month-after").href = monthLink(dayOfMonth(32));

  const written = new Set((await source.entries()).map((entry) => entry.written_at.slice(0, 10)));
  const lastNumber = new Date(first.getFullYear(), first.getMonth() + 1, 0).getDate();
  // Weeks start on Monday. The first Monday can be 0 or less: that is still the month before.
  for (let monday = 1 - (first.getDay() + 6) % 7; monday <= lastNumber; monday += 7) {
    const week = make("tr");
    for (let number = monday; number < monday + 7; number++) {
      const date = dayOfMonth(number), day = dayText(date), cell = make("td");
      if (date.getMonth() === first.getMonth()) {
        const link = make("a", { href: "/day/" + day }, String(number));
        link.classList.toggle("written", written.has(day));
        link.classList.toggle("today", day === dayText(today));
        cell.append(link);
      }
      week.append(cell);
    }
    find("weeks").append(week);
  }
});
