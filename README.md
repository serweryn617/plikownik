# plikownik
Local-first file explorer for Windows and Linux. Indexes text, Markdown and PDF files, tags them with a local LLM, and helps you find them fast. Your data stays on your machine.

> **Work in progress.** Stage 1 is a command line indexer with search and manual
> tags. File watching, LLM tagging and a graphical explorer are not there yet.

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
