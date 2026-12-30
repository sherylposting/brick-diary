*THIS IS ACTIVELY BEING VIBE-CODED AND WIP*

The concept is a minimal, open source, understandable diary which I can see the entirety of the code of. Inspired by the Journey app, with Obsidian / CodeMirror-style WYSIWYG markdown formatting. It will be hosted only on my laptop, no cloud services, occasional sync between phone and PC as webapp.

<img width="480" height="308" alt="videkasdsdo" src="https://github.com/user-attachments/assets/e6e29da5-dfa8-40ac-8ea5-ed9aec2e292d" />

### TODOs

- Add the phone functionality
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

- Access from your phone through Tailscale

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

To see it with entries in it, open Import and choose `example-journey-big.zip`, a made-up export from
the Journey app.

## Using it on your phone

[Tailscale](https://tailscale.com) connects your own devices privately, so the diary stays off the
public internet. The app must be running on the PC, and the PC must be awake.

1. Install Tailscale on the PC and the phone, and sign in to the same account on both.
2. On the PC, run `tailscale serve --bg 5000`. The first time, it may ask you to allow HTTPS.
3. Open the address it prints, ending in `.ts.net`, on the phone and log in.

`tailscale serve reset` switches it off again. Never use `tailscale funnel`: it would put the login
page on the public internet.

```
 phone  ==(encrypted, your devices only)==>  Tailscale on the PC  -->  127.0.0.1:5000 (the diary)
```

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

`diary.db` is one SQLite file with three tables. An entry's text is never stored in `entries`; it is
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
