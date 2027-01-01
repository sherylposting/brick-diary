*THIS IS ACTIVELY BEING VIBE-CODED AND WIP*

The concept is a minimal, open source, understandable diary which I can see the entirety of the code of. Inspired by the Journey app, with Obsidian / CodeMirror-style WYSIWYG markdown formatting. It will be hosted only on my laptop, no cloud services, occasional sync between phone and PC as webapp.

<img width="480" height="270" alt="videkasdsdo" src="https://github.com/user-attachments/assets/16e7b322-b9c5-4f6d-be30-dd5cc50fa359" />

### TODOs

- Check import success
- New "questionnaire" / "conversation" shippable vibe app concept which considers a few popular diary formats (other than Journey)
- Backups... eh, lol
- Sanity check / de-vibe everything at the end
- The password 10 char thing is kind of annoying
- Add a claude disclaimer at the bottom

## What it does

- Separate entries with titles, in a scrolling list like the Journey app's, plus a calendar and search
- Drafts save themselves while you type; Save or Ctrl+S makes an entry official
- Markdown that is formatted as you type, and photos and mp4 videos by button, paste or drag
- History of older versions for every entry, and a Trash
- Import from a Journey zip, and export of everything as text files, photos and JSON

- An app for your Android phone that keeps its own copy, works while the PC is off, and syncs through Tailscale

Not there yet: automatic backups.

## Running it

You need [Python](https://www.python.org/downloads/) 3.11 or newer. In PowerShell, inside this folder:

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python src/app.py
```

On a Mac or Linux, use `python3` in the first line and `.venv/bin/python` in the other two.

The first start asks you to choose a password. Then open http://127.0.0.1:5000. After that, only the
last line is needed to start the app. The Help page explains the rest.

To try it first, run `.venv\Scripts\python src/app.py --test`. That starts the same app with a new, empty
diary at http://127.0.0.1:5001, and never opens your own. To fill it, click Import and choose
`example-journey-big.zip` from this folder, a made-up export from the Journey app. Ctrl+C stops the
test diary and deletes it, so every start is a fresh one.

### Start it with one word (optional)

This adds a `brick-diary` command, so you don't have to remember the folder or the full command.

**Windows:** in PowerShell, inside this folder, run this once:

```powershell
if (!(Test-Path $PROFILE)) { New-Item -Force -ItemType File $PROFILE }
Add-Content $PROFILE "`nfunction brick-diary { & '$PWD\.venv\Scripts\python.exe' '$PWD\src\app.py' @args }"
```

**Mac:** in Terminal, inside this folder, run this once (on Linux with bash, use `~/.bashrc` instead):

```bash
echo "brick-diary() { '$PWD/.venv/bin/python' '$PWD/src/app.py' \"\$@\"; }" >> ~/.zshrc
```

Then open a new window. From any folder:

- `brick-diary` starts your diary. Open http://127.0.0.1:5000. Ctrl+C stops it.
- `brick-diary --test` starts a new, empty test diary, at http://127.0.0.1:5001.

If Windows says that running scripts is disabled, run
`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once and open a new window.

If you move this folder, run the step again from the new place.

## Using it on your phone

The phone keeps its own copy of your entries, so you can read and write there while the PC is off. The
copy is behind your diary password, but not encrypted, so use a screen lock as well.
[Tailscale](https://tailscale.com) connects your own devices privately for the sync, so the diary stays
off the public internet.

1. Install Tailscale on the PC and the phone, and sign in to the same account on both.
2. On the PC, run `tailscale serve --bg 5000`. The first time, it may ask you to allow HTTPS.
3. In Chrome on the phone, open the address it prints, ending in `.ts.net`, with `/phone` behind it.
   Type your diary password and wait for the copy to finish.
4. Tap ⋮, then **Add to Home screen**, then **Install**. From now on, open the diary from its icon.

`tailscale serve reset` switches it off again. Never use `tailscale funnel`: it would put the login
page on the public internet.

```
 PHONE                                                              PC
+-----------------------------+                                    +---------------------------+
|  the same pages as on the PC|     Tailscale (encrypted,          |                           |
|     |                       |     only your own devices)         |                           |
|  phone-source.js  password  |                                    |                           |
|     |                       |  1. sends photos, entries, Trash   |                           |
|  phone-copy.js    own copy  |  ------------------------------->  |  app.py  -->  store.py    |
|     |                       |  2. "what changed since 1240?"     |  127.0.0.1:5000           |
|  offline.js       sync      |  <-------------------------------  |                           |
+-----------------------------+                                    +---------------------------+
```

It syncs once each time you open the diary on the phone, and when you tap **Sync**. Something counts as
sent only after the PC has confirmed it. If an entry changed on both since the last sync, both texts are
kept and the phone asks which one to use. History, Import, Export, Delete forever and photos that were
added on the PC need the PC.

## What's in this folder

```
src/                the app
    app.py              start here: login and pages
    store.py            the database
    marks.py            small helpers for photos
    import_journey.py   the Journey import
    templates/          the pages (HTML)
    static/             styles and browser code (CSS, JavaScript)
tests/              automatic checks
codemirror-build/   how the text editor file was made; not needed to run the app
example-journey-big.zip   made-up entries to try the import with
requirements.txt    the Python packages the app needs
CLAUDE.md           rules for the AI that helps write the code
```

## How it works

```
 YOUR BROWSER  (http://127.0.0.1:5000)
+--------------------------------------------------------------+
|  templates/*.html        the pages, without any diary text   |
|  static/home.js          fills in the entry list and Trash   |
|  static/calendar.js      fills in the calendar               |
|  static/search.js        searches your entries               |
|  static/entry.js         opens one entry                     |
|  static/timeline.js      draws lists; select and delete      |
|  static/editor.js        drafts, Save, retries, photos       |
|  static/richtext.js      shows **bold** as bold              |
|    `- vendor/codemirror.js   ready-made text editor          |
|  static/helpers.js       dates and short texts for lists     |
|  static/style.css        how the pages look                  |
|  static/source.js        the only script that asks Python    |
|                          (a phone has phone-*.js, offline.js)|
+-------------------------------+------------------------------+
                                |
        asks for entries, sends |   never leaves this computer
        drafts and photos       |
                                v
 PYTHON  (python src/app.py)
+--------------------------------------------------------------+
|  app.py                  checks the login on every request,  |
|     |                    then answers it                     |
|     +-- marks.py             which photo files are allowed   |
|     +-- import_journey.py    reads a Journey zip             |
|     `-- store.py             the only file that uses the     |
|            |                 database                        |
+------------|-------------------------------------------------+
             |
             v
 YOUR FILES  (brick-diary-data, in your home folder, not in this one)
+--------------------------------------------------------------+
|  diary.db      entries, versions, settings                   |
|  photos/       pictures and videos, as normal files          |
+--------------------------------------------------------------+
```

### Inside the database

`diary.db` is one SQLite file with four tables. An entry's text is never stored in `entries`; it is
in `versions`, which is what makes History possible.

```
 entries                          versions
+----------------------------+   +--------------------------------------+
| id          "a1b2c3..."    |<--| entry_id     which entry             |
| written_at  date and time  |   | rev          1, 2, 3, ...            |
| trashed_at  empty, or when |   | title, text  Markdown, never HTML    |
|             it was deleted |   | started_at   when it was begun       |
+----------------------------+   | saved_at     when it last changed    |
   one row per entry             | is_saved     1 = you pressed Save    |
                                 |              0 = draft               |
 settings                        | is_conflict  1 = kept from a second  |
+----------------------------+   |                  window              |
| password    hashed         |   +--------------------------------------+
| secret_key  signs logins   |      many rows per entry
+----------------------------+
                                 changes
                                +--------------------------------------+
                                | number    1, 2, 3, ... never reused  |
                                | entry_id  what changed: this is how  |
                                |           the phone catches up       |
                                +--------------------------------------+

 A photo is a line in the text:   [photo: beach.jpg]  -->  photos/beach.jpg
```

### What happens when you type

```
 you stop typing for 1 second
          |
          v
 editor.js sends the text, plus the rev it started from
          |
          +-- no answer? ----------> "Not saved", keeps your text, tries again
          v
 store.py: is that still the newest rev?
          |
          +-- no, changed in ------> keeps both texts and asks you
          |   another window
          v
         yes: does it only add text to a draft less than 10 minutes old?
          |
          +-- yes --> updates that draft
          `-- no ---> adds a new version, so nothing you removed is lost
          |
          v
 "Draft saved"      (Save does the same, but marks the version is_saved = 1)
```

## Good to know

- Your diary is stored in a folder called `brick-diary-data` in your home folder, not in this folder.
- The password protects the web page. The files in `brick-diary-data` are not encrypted.
- There are no automatic backups yet. Copy `brick-diary-data` somewhere safe while the app is stopped.
- Formatting while you type uses [CodeMirror](https://codemirror.net), included in `src/static/vendor`
  with its licenses.
- To run the tests: `.venv\Scripts\python -m unittest`. They never touch your diary.
