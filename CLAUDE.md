# Brick diary

Private single-user diary web app. Runs on my Windows PC. My Android phone has an offline copy that syncs with the PC through Tailscale.
Friends can run their own separate copy.
Priorities, in order: privacy, never lose writing, code I can read in full, ease of use.

## Working with me
- Do not open any folder on my computer except this one (`brick-diary`). That includes searching and listing. If you need something outside it, ask first. Put temporary test files in `.venv/tmp` and delete them afterwards.
- I know Python. Explain in plain language with a concrete example; define technical terms.
- Make small decisions yourself and tell me what you picked. Ask only if the choice affects privacy, could lose entries, or is hard to undo.
- If I ask what you think, answer first. Don't change anything until I say so.
- When we're discussing ideas, take one topic at a time. Answer my question, then pause and ask what I think or what's unclear. Don't move to the next topic or treat something as decided until I say so.
- When I'm confused or just telling you what I prefer, that is not a go-ahead. Example: "I don't really know what you mean? I think it's fine if it blinks after saving, I just didn't want it to blink when I collapsed the list." That is me clarifying. Explain more simply, restate the plan, and wait for me to say go. If my answer could mean two things (like "sure i want 2"), ask which one I meant.
- Ask only a few key questions, one at a time.
- Do one build step at a time, then stop so I can try it.

## Privacy
- All diary data stays on my PC and my phone. No cloud storage, analytics, or error reporting.
- The page loads nothing from other sites: no CDNs, web fonts, or remote scripts.
- Never open, read, or print my real diary: `brick-diary-data` in my home folder (`diary.db` and `photos/`), or my real Journey zip.
- Test only with temporary databases and made-up entries. `python src/app.py` always opens the real diary, so don't use it for testing. `python src/app.py --test` is a separate diary that starts new and empty every time; import `example-journey-big.zip` to fill it.
- Keep the real diary outside this project folder and out of Git. The only zip allowed in Git is `example-journey-big.zip`.
- Never put my real writing, dates, or locations in code, tests, or examples, even if I pasted them in chat.
- Server listens on 127.0.0.1 only. Phone access is through Tailscale Serve. Never enable Funnel or open router ports.
- Require login even on Tailscale. Check it on every request that reads or writes entries or photos.
- The phone asks for the password every time the diary is opened there. Its copy is not encrypted (I chose that); it stores only a slow hash of the password.
- Hash the password with an established library. Rate-limit failed logins.
- Entries are stored as Markdown text. Never store or render HTML from an entry; the app draws the formatting itself.

## Code
- Flask, SQLite, plain HTML/CSS/JS. No frontend framework, and no build step to run the app.
- Allowed extras: `tzdata` (timezones for the import) and CodeMirror (the text editor, in `src/static/vendor`; rebuild notes in `codemirror-build/`). Ask before adding another.
- Stay under 3100 lines of app code, excluding tests and `src/static/vendor`. Tell me before going over.
- App code goes in `src/`, tests in `tests/`.
- The phone uses the same pages offline. So the list, day, calendar, search, Trash and entry pages are built in the browser: their templates contain no diary text, and they get entries only through `source`. That is `static/source.js` on the PC (asks Python) and `static/phone-source.js` on the phone (reads its own copy). History, Import, Export, Help and Password are built by Python and need the PC.
- Put an entry's text into a page with `textContent` or `make()`, never `innerHTML`.
- Favor obvious code over clever code.
- `README.md` has diagrams of how it fits together. Keep it and the Help page up to date.

## Scope
- Built: login, separate entries with optional titles, scrolling entry list, calendar, search, Markdown formatting while typing, photos and mp4 videos (button, paste, drag), version history, Trash, selecting several entries, Journey import, export all, Help page, offline phone app with sync.
- Not built yet: backups, and small copies on the phone of photos that were added on the PC.
- Out: tags, reminders, mood, weather, location.

## Reading, writing, saving
- An entry opens for reading. Click it to edit; click off it or press Esc to stop.
- Drafts autosave to the server 1s after typing stops. Save or Ctrl+S makes the entry official and returns to reading.
- Show "Draft saved" or "Saved" only after the server confirms. If a save fails, show "Not saved", keep the text on screen, and retry.
- Ask before leaving an entry with unsaved changes. Keep popups rare, and fade them in.
- Each save includes the version it was based on. If the server's is newer, never overwrite: keep both, let me choose.
- Keep old versions so accidental deletion can be undone. Group rapid autosaves into one version only if they purely add text. Never change a version I pressed Save on.

## Syncing with the phone
- Sync once after the password is typed on the phone, and when I tap Sync. Never at intervals.
- The phone sends first, then receives. Something counts as sent only after the PC confirms it.
- Changed on both: keep both, let me choose. Nothing I wrote may be lost or doubled when the connection breaks at any moment.
- Delete forever, History, Import and Export need the PC.

## Deleting
- Delete moves an entry to Trash, where it can be read and restored. Nothing leaves Trash by itself.
- Only "Delete forever" erases, only from Trash, and only after asking. Keep any photo that another entry or old version still uses.

## Journey import
- The export is a zip of JSON files and photos. Read everything from inside the JSON, not from its file name.
- Keep text, formatting, photos, date, and local time. Keep entries from the same day separate.
- Preview first. Skip entries that were already imported, and never overwrite one.
- Characters I typed literally, like `*sigh*`, must still look the same.

## Required tests
Run with `.venv\Scripts\python -m unittest`.
- Requests for entries or photos without login are rejected.
- Same entry edited in two windows: both versions survive.
- Failed save, then reconnect: nothing lost or duplicated.
- Cleared entry can be restored.
- Delete forever erases only what it should.
- Importing the same zip twice adds nothing and overwrites nothing.
- Page makes no requests to other sites.
- Phone: reading and writing without the PC, a change on both sides, and requests or answers lost during a sync.
- Backup restores successfully. <- not written yet, comes with backups

## Build order
1. Working app on my PC. <- done
2. Automatic backups to a folder outside `brick-diary-data`. <- next
3. Import my real Journey zip.
4. Walk me through every file.
5. Phone app. <- built, I am testing it with the `--test` diary. Then small photo copies, then my real diary.
