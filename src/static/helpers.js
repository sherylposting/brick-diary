// Small helpers shared by all pages: making elements, dates, and the short text in lists.
const find = (id) => document.getElementById(id);

// make("p", { className: "bad" }, "words") is <p class="bad">words</p>.
// Words are always added as text, so an entry can never put HTML into a page.
function make(tag, properties = {}, ...children) {
  const element = Object.assign(document.createElement(tag), properties);
  element.append(...children);
  return element;
}

const randomId = (bytes) => [...crypto.getRandomValues(new Uint8Array(bytes))]
  .map((number) => number.toString(16).padStart(2, "0")).join("");

// Runs a page's script. If something cannot be loaded, say so: never show an empty diary instead.
async function start(page) {
  document.body.ariaBusy = "true";
  try {
    await page();
  } catch (error) {
    if (error.loginNeeded) location.href = "/login";
    document.querySelector("main").prepend(make("p", { className: "bad" },
      `This page could not be loaded (${error.message}). Your entries are safe. Reload to try again.`));
  }
  document.body.ariaBusy = "false";
}

// --- Dates ---------------------------------------------------------------------
// Entries store local time as "2026-12-29T21:40:00". The time is only ever shown, never
// calculated with, so an entry written in another country keeps the time it had there.

// The day as a date at noon, so that summer time cannot shift it, or null if it is not a day.
function readDay(text) {
  const [, year, month, day] = /^(\d{4})-(\d\d)-(\d\d)/.exec(text) || [];
  const date = new Date(year, month - 1, day, 12);
  return date.getMonth() === month - 1 ? date : null; // "2026-02-31" would become March
}

function dayText(date) {
  const two = (number) => String(number).padStart(2, "0");
  return `${String(date.getFullYear()).padStart(4, "0")}-${two(date.getMonth() + 1)}-${two(date.getDate())}`;
}

const timeText = (entry) => entry.written_at.slice(11, 16);
const weekday = (date, length) => date.toLocaleDateString("en-GB", { weekday: length });
const monthAndYear = (date) => date.toLocaleDateString("en-GB", { month: "long", year: "numeric" });

// --- What lists show of an entry ---------------------------------------------------

const ATTACHMENT = /^\s*\[(photo|video|file): ([^\]\/\\]+)\]\s*$/;
const MARKS = [/(?<!\\)\*\*(\S(?:.*?\S)?)(?<!\\)\*\*/g, /(?<!\\)~~(\S(?:.*?\S)?)(?<!\\)~~/g,
               /(?<!\\)\*(\S(?:.*?\S)?)(?<!\\)\*/g];

// "- **a** \*b\*" becomes "a *b*".
function withoutMarks(line) {
  line = line.replace(/^\s*(- |> ?|#{1,3} )/, "");
  for (const mark of MARKS) line = line.replace(mark, "$1");
  return line.replace(/\\([*~#>])/g, "$1").trim();
}

// The first characters of a text. Counting this way never cuts an emoji in half.
const firstPart = (text, length) => [...text].slice(0, length).join("");

// A heading, the first line of text below it, and how many photos and videos there are.
function summary({ title, text }) {
  const all = text.split("\n");
  const lines = all.filter((line) => line.trim() && !ATTACHMENT.test(line) && !/^\s*\d\d:\d\d\s*$/.test(line))
    .map(withoutMarks);
  const heading = title || lines.shift() || "Untitled"; // like Journey, the first line stands in for a title
  const names = all.map((line) => ATTACHMENT.exec(line)?.[2] || "");
  return { heading: firstPart(heading, 80), snippet: firstPart(lines[0] || "", 120),
           photos: names.filter((name) => /\.(png|jpe?g|gif|webp)$/i.test(name)).length,
           videos: names.filter((name) => /\.mp4$/i.test(name)).length };
}
