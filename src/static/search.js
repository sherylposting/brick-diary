// Search. It happens here in the browser, so the words are not sent anywhere or put in the address.
find("search").onsubmit = (event) => {
  event.preventDefault();
  start(async () => {
    const entries = await source.entries();
    const words = find("words").value.trim();
    if (!words) return;
    // Characters like "?" have a meaning in a search pattern. A backslash takes it away.
    const pattern = new RegExp(words.replace(/[\\^$.*+?()[\]{}|]/g, "\\$&"), "iu");
    const results = [];
    for (const entry of entries) {
      const everything = entry.title + "\n" + entry.text;
      const match = pattern.exec(everything);
      if (!match) continue;
      const before = [...everything.slice(0, match.index)].slice(-60).join("");
      const after = firstPart(everything.slice(match.index + match[0].length), 60);
      results.push(
        make("h2", {}, make("a", { href: "/entry/" + entry.id }, summary(entry).heading),
             ` · ${entry.written_at.slice(0, 10)} ${timeText(entry)}`),
        make("pre", {}, `…${before}${match[0]}${after}…`));
    }
    find("results").replaceChildren(...results.length ? results : [make("p", {}, "Nothing found.")]);
  });
};
