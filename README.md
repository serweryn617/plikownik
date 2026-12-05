# plikownik
Local-first file explorer for Windows and Linux. Indexes text, Markdown and PDF files, tags them with a local LLM, and helps you find them fast. Your data stays on your machine.

> **Work in progress.** There is a command line indexer with search, manual tags
> and file watching. LLM tagging and a graphical explorer are not there yet.

## Install

Requires [uv](https://docs.astral.sh/uv/) and Python 3.10+ with SQLite 3.34+.

```sh
uv sync                         # creates .venv and installs dependencies
```

## Use

```sh
uv run plikownik add ~/Documents
uv run plikownik scan           # run again after files change; -v lists them
uv run plikownik search lacze   # also finds "łącze"
uv run plikownik tag notes/router.md network home
uv run plikownik search --tag network
uv run plikownik tag notes/router.md -r home
uv run plikownik roots
uv run plikownik remove ~/Documents    # forgets the folder and its tags
```

`uv run python -m plikownik` works too. The index is stored in
`%LOCALAPPDATA%\plikownik\index.db` on Windows and
`~/.local/share/plikownik/index.db` on Linux. Use `--db FILE` (before the
command) or `PLIKOWNIK_DB` to choose another file. The index holds the text of
your documents unencrypted.

## Watching for changes

```sh
uv run plikownik watch                  # Ctrl+C stops it
uv run plikownik watch --interval 10    # full scan every 10 minutes (default 30)
uv run plikownik watch --delay 10 -v    # wait 10 quiet seconds, print files
```

`watch` scans at start, a few seconds after files change, and periodically to
catch missed events (for example on network drives). It runs with lowered CPU
priority; this does not cap CPU use or lower disk priority. Folders added while
it runs are picked up at the next scan. `search` and `tag` work meanwhile.

Each change triggers a pass over all indexed folders, so very large folders mean
a longer reaction time: after a slow scan `watch` rests for up to a minute. On Linux, big trees (including skipped folders such as
`node_modules`) may exceed the inotify watch limit; you then get a warning and
only periodic scans for that folder.

To start `watch` automatically at login, see [docs/autostart.md](docs/autostart.md).

## What gets indexed

- Names of all files; content of `.txt`, `.md` and `.pdf` up to 20 MB.
- Markdown frontmatter `tags` and `#hashtags` become tags.
- Skipped: symlinks, `.git`, `node_modules`, virtual environments, temporary
  files and likely secrets (`.env`, keys, password databases).
- Add your own patterns to `.plikownikignore` in the root of an indexed folder:

```
# one pattern per line, case-insensitive
private/
*.log
archive/old/*
```

Moved and renamed files keep their tags. The exception: a file that was both
renamed and edited between two scans is treated as a new one. Deleted files are
marked as missing and get their tags back if they reappear at the same path.

## Tests

```sh
uv run python -m unittest -v
```
