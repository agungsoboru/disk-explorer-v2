#!/usr/bin/env python3
"""
Disk Explorer v2 - Indexed Edition
Single-file, standard-library-only disk usage explorer for Linux.

Usage:
    sudo python3 disk-explorer-v2.py /
    sudo python3 disk-explorer-v2.py / --refresh
    sudo python3 disk-explorer-v2.py / --db /var/cache/disk-explorer/index.db
    sudo python3 disk-explorer-v2.py / --one-file-system

Keys:
    Up/Down       Move
    Enter/Right   Open directory
    Backspace     Parent directory
    F5 or 5       Top 100 largest files in indexed tree
    /             Search indexed paths
    s             Toggle sort by size/name
    r             Rebuild index
    i             Show selected item details
    h             Toggle hidden entries
    q             Quit

The index database is stored separately from this single Python script.
No files are deleted or modified by this program.
"""

from __future__ import annotations

import argparse
import curses
import os
import sqlite3
import stat
import sys
import time
from pathlib import Path
from typing import Optional

APP_NAME = "Disk Explorer v2"
DEFAULT_EXCLUDES = ("/proc", "/sys", "/dev", "/run")
SCHEMA = """
CREATE TABLE IF NOT EXISTS entries (
    path TEXT PRIMARY KEY,
    parent_path TEXT NOT NULL,
    name TEXT NOT NULL,
    kind TEXT NOT NULL,
    size INTEGER NOT NULL DEFAULT 0,
    mtime REAL NOT NULL DEFAULT 0,
    mode INTEGER NOT NULL DEFAULT 0,
    uid INTEGER NOT NULL DEFAULT 0,
    gid INTEGER NOT NULL DEFAULT 0,
    inode INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_entries_parent ON entries(parent_path);
CREATE INDEX IF NOT EXISTS idx_entries_size ON entries(size DESC);
CREATE INDEX IF NOT EXISTS idx_entries_name ON entries(name COLLATE NOCASE);
CREATE TABLE IF NOT EXISTS scan_info (
    id INTEGER PRIMARY KEY CHECK(id = 1),
    root_path TEXT NOT NULL,
    started_at REAL NOT NULL,
    completed_at REAL NOT NULL,
    files_count INTEGER NOT NULL,
    dirs_count INTEGER NOT NULL,
    errors_count INTEGER NOT NULL,
    total_size INTEGER NOT NULL,
    one_file_system INTEGER NOT NULL
);
"""


def allocated_size(st: os.stat_result) -> int:
    """Allocated disk bytes, matching du-style accounting when available."""
    if hasattr(st, "st_blocks"):
        return int(st.st_blocks) * 512
    return int(st.st_size)


def human_size(value: int) -> str:
    units = ("B", "kB", "MB", "GB", "TB", "PB")
    amount = float(max(0, value))
    for unit in units:
        if amount < 1000 or unit == "PB":
            return f"{int(amount):,} {unit}" if unit == "B" else f"{amount:,.1f} {unit}"
        amount /= 1000.0
    return f"{amount:.1f} PB"


def excluded(path: str) -> bool:
    path = os.path.abspath(path)
    return any(path == p or path.startswith(p + os.sep) for p in DEFAULT_EXCLUDES)


def default_db_path() -> str:
    base = os.environ.get("XDG_CACHE_HOME")
    if not base:
        base = os.path.join(os.path.expanduser("~"), ".cache")
    return os.path.join(base, "disk-explorer", "index.db")


class Indexer:
    def __init__(self, db: sqlite3.Connection, root: str, one_file_system: bool):
        self.db = db
        self.root = os.path.abspath(root)
        self.one_file_system = one_file_system
        self.files = 0
        self.dirs = 0
        self.errors = 0
        self.bytes = 0
        self.started = time.time()
        self.root_dev: Optional[int] = None
        self.last_progress = 0.0
        self.current = ""

    def add_entry(self, path: str, parent: str, name: str, kind: str, st: os.stat_result, size: int):
        self.db.execute(
            """INSERT OR REPLACE INTO entries
               (path,parent_path,name,kind,size,mtime,mode,uid,gid,inode)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (path, parent, name, kind, size, st.st_mtime, st.st_mode,
             st.st_uid, st.st_gid, st.st_ino)
        )

    def scan(self, progress):
        root_st = os.stat(self.root, follow_symlinks=False)
        self.root_dev = root_st.st_dev

        # One transaction: if the scan fails, the previous committed index remains intact.
        self.db.execute("BEGIN IMMEDIATE")
        self.db.execute("DELETE FROM entries")
        root_parent = os.path.dirname(self.root.rstrip(os.sep)) or os.sep
        root_name = os.path.basename(self.root.rstrip(os.sep)) or os.sep
        self.add_entry(self.root, root_parent, root_name, "dir", root_st, 0)

        # Explicit iterative post-order traversal avoids Python recursion depth limits.
        # Each directory is indexed after its children, allowing a single SQL SUM for
        # its immediate children (whose directory sizes are already final).
        stack = [(self.root, False)]
        while stack:
            path, visited = stack.pop()
            self.current = path
            now = time.monotonic()
            if now - self.last_progress >= 0.15:
                progress(self)
                self.last_progress = now

            if not visited:
                stack.append((path, True))
                try:
                    with os.scandir(path) as it:
                        children = list(it)
                except OSError:
                    self.errors += 1
                    continue

                dirs_to_visit = []
                for item in children:
                    child = item.path
                    if excluded(child):
                        continue
                    try:
                        st = item.stat(follow_symlinks=False)
                        if stat.S_ISLNK(st.st_mode):
                            kind = "symlink"
                            size = allocated_size(st)
                        elif stat.S_ISDIR(st.st_mode):
                            if self.one_file_system and st.st_dev != self.root_dev:
                                continue
                            kind = "dir"
                            size = 0
                            dirs_to_visit.append(child)
                        elif stat.S_ISREG(st.st_mode):
                            kind = "file"
                            size = allocated_size(st)
                        else:
                            kind = "other"
                            size = allocated_size(st)

                        self.add_entry(child, path, item.name, kind, st, size)
                        if kind == "dir":
                            self.dirs += 1
                        else:
                            self.files += 1
                            self.bytes += size
                    except OSError:
                        self.errors += 1

                # Stack is LIFO. Directory post-order is guaranteed because each
                # directory's visited marker sits below all its descendants.
                for child_dir in reversed(dirs_to_visit):
                    stack.append((child_dir, False))
            else:
                row = self.db.execute(
                    "SELECT COALESCE(SUM(size),0) FROM entries WHERE parent_path=?",
                    (path,)
                ).fetchone()
                total = int(row[0] or 0)
                self.db.execute("UPDATE entries SET size=? WHERE path=?", (total, path))

        root_total = self.db.execute(
            "SELECT size FROM entries WHERE path=?", (self.root,)
        ).fetchone()
        total_size = int(root_total[0] or 0) if root_total else 0
        completed = time.time()
        self.db.execute("DELETE FROM scan_info")
        self.db.execute(
            """INSERT INTO scan_info
               (id,root_path,started_at,completed_at,files_count,dirs_count,
                errors_count,total_size,one_file_system)
               VALUES (1,?,?,?,?,?,?,?,?)""",
            (self.root, self.started, completed, self.files, self.dirs,
             self.errors, total_size, int(self.one_file_system))
        )
        self.db.commit()
        return total_size


class Explorer:
    def __init__(self, stdscr, db: sqlite3.Connection, root: str, show_hidden: bool):
        self.stdscr = stdscr
        self.db = db
        self.root = os.path.abspath(root)
        self.path = self.root
        scan_row = self.db.execute("SELECT one_file_system FROM scan_info WHERE id=1").fetchone()
        self.one_file_system = bool(scan_row[0]) if scan_row else False
        self.show_hidden = show_hidden
        self.sort_size = True
        self.items = []
        self.selected = 0
        self.top = 0
        self.mode = "browse"
        self.message = "Ready"
        self.search_term = ""
        self.load_items()

    def add(self, y, x, text, attr=0, limit=None):
        h, w = self.stdscr.getmaxyx()
        if y < 0 or y >= h or x >= w:
            return
        n = max(0, w - x - 1)
        if limit is not None:
            n = min(n, limit)
        if n:
            try:
                self.stdscr.addnstr(y, x, str(text), n, attr)
            except curses.error:
                pass

    def scan_info(self):
        return self.db.execute("SELECT * FROM scan_info WHERE id=1").fetchone()

    def load_items(self):
        if self.mode == "top":
            self.items = self.db.execute(
                """SELECT path,parent_path,name,kind,size,mtime,mode,uid,gid,inode
                   FROM entries WHERE kind='file'
                   ORDER BY size DESC LIMIT 100"""
            ).fetchall()
        elif self.mode == "search":
            term = "%" + self.search_term.replace("%", "\\%").replace("_", "\\_") + "%"
            self.items = self.db.execute(
                """SELECT path,parent_path,name,kind,size,mtime,mode,uid,gid,inode
                   FROM entries WHERE path LIKE ? ESCAPE '\\'
                   ORDER BY size DESC LIMIT 500""", (term,)
            ).fetchall()
        else:
            order = "size DESC, kind='dir' DESC, name COLLATE NOCASE" if self.sort_size else "kind='dir' DESC, name COLLATE NOCASE"
            sql = f"""SELECT path,parent_path,name,kind,size,mtime,mode,uid,gid,inode
                      FROM entries WHERE parent_path=? {'' if self.show_hidden else "AND name NOT LIKE '.%' "}
                      ORDER BY {order}"""
            self.items = self.db.execute(sql, (self.path,)).fetchall()
        self.selected = min(self.selected, max(0, len(self.items) - 1))
        self.top = 0

    def draw(self):
        self.stdscr.erase()
        h, w = self.stdscr.getmaxyx()
        if h < 8 or w < 55:
            self.add(0, 0, "Please resize terminal to at least 55 columns x 8 rows.")
            self.stdscr.refresh()
            return

        info = self.scan_info()
        title_path = "TOP 100 LARGEST FILES" if self.mode == "top" else (
            f"SEARCH: {self.search_term}" if self.mode == "search" else self.path
        )
        self.add(0, 0, f" {APP_NAME} | {title_path} ", curses.A_REVERSE | curses.A_BOLD)
        self.add(1, 0, "Name", curses.A_BOLD)
        size_x = max(30, w - 29)
        self.add(1, size_x, "Size", curses.A_BOLD)
        self.add(1, size_x + 14, "Type", curses.A_BOLD)
        self.add(2, 0, "-" * (w - 1), curses.A_DIM)

        rows = h - 6
        if self.selected < self.top:
            self.top = self.selected
        elif self.selected >= self.top + rows:
            self.top = self.selected - rows + 1

        for i in range(rows):
            idx = self.top + i
            if idx >= len(self.items):
                break
            row = self.items[idx]
            path, parent, name, kind, size = row[:5]
            y = i + 3
            prefix = "[DIR] " if kind == "dir" else ("[LNK] " if kind == "symlink" else "      ")
            label = prefix + name
            attr = curses.A_BOLD if kind == "dir" else curses.A_NORMAL
            if idx == self.selected:
                attr |= curses.A_REVERSE
            self.add(y, 0, label, attr, size_x - 2)
            self.add(y, size_x, human_size(size), attr, 13)
            self.add(y, size_x + 14, kind.upper(), attr, 12)

        if info:
            total = human_size(info[7])
            self.add(h - 3, 0,
                     f"Indexed: {total} | Files: {info[4]:,} | Dirs: {info[5]:,} | "
                     f"Errors: {info[6]:,} | Items: {len(self.items):,}",
                     curses.A_DIM)
        self.add(h - 2, 0, self.message, curses.A_BOLD)
        self.add(h - 1, 0,
                 "↑↓ Move  Enter Open  Backspace Parent  F5/5 Top100  / Search  S Sort  R Rebuild  I Info  H Hidden  Q Quit",
                 curses.A_REVERSE)
        self.stdscr.refresh()

    def detail(self):
        if not self.items:
            self.message = "No item selected"
            return
        row = self.items[self.selected]
        path, parent, name, kind, size, mtime, mode, uid, gid, inode = row
        self.message = (f"{kind} | {human_size(size)} | uid:{uid} gid:{gid} | "
                        f"inode:{inode} | modified:{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(mtime))} | {path}")

    def open_selected(self):
        if not self.items:
            return
        row = self.items[self.selected]
        path, kind = row[0], row[3]
        if kind == "dir":
            self.path = path
            self.mode = "browse"
            self.selected = 0
            self.load_items()
            self.message = "Loaded from SQLite index"
        else:
            self.detail()

    def parent(self):
        if self.mode != "browse":
            self.mode = "browse"
            self.load_items()
            return
        if self.path != self.root:
            self.path = os.path.dirname(self.path.rstrip(os.sep)) or os.sep
            self.selected = 0
            self.load_items()
            self.message = "Loaded from SQLite index"

    def prompt_search(self):
        curses.echo()
        self.add(curses.LINES - 2, 0, "Search path/name: ")
        self.stdscr.refresh()
        try:
            value = self.stdscr.getstr(curses.LINES - 2, 18, 200).decode("utf-8", "replace")
        finally:
            curses.noecho()
        if value:
            self.search_term = value
            self.mode = "search"
            self.load_items()
            self.message = f"{len(self.items)} matching indexed entries (maximum 500 shown)"

    def confirm_rebuild(self):
        self.message = "Rebuild entire index? Press Y to confirm, any other key to cancel."
        self.draw()
        key = self.stdscr.getch()
        if key in (ord("y"), ord("Y")):
            return True
        self.message = "Rebuild cancelled"
        return False

    def rebuild_index(self):
        self.message = "Rebuilding filesystem index..."
        self.draw()
        indexer = Indexer(self.db, self.root, self.one_file_system)

        def progress(state):
            self.stdscr.erase()
            h, w = self.stdscr.getmaxyx()
            lines = [
                f" {APP_NAME} - REBUILDING INDEX ",
                "",
                "Scanning filesystem. Please wait.",
                "",
                f"Current: {state.current}",
                "",
                f"Files indexed: {state.files:,}",
                f"Directories indexed: {state.dirs:,}",
                f"Allocated file data: {human_size(state.bytes)}",
                f"Read/stat errors: {state.errors:,}",
            ]
            for y, line in enumerate(lines):
                if y < h:
                    try:
                        self.stdscr.addnstr(y, 0, line, max(0, w - 1))
                    except curses.error:
                        pass
            self.stdscr.refresh()

        total = indexer.scan(progress)
        self.mode = "browse"
        self.path = self.root
        self.selected = 0
        self.load_items()
        self.message = f"Index rebuilt: {human_size(total)} | {indexer.files:,} files | {indexer.errors:,} errors"

    def run(self):
        curses.curs_set(0)
        self.stdscr.keypad(True)
        # Discard keys typed/click-generated while the initial scan screen was active.
        curses.flushinp()
        self.draw()
        while True:
            key = self.stdscr.getch()
            if key in (ord("q"), ord("Q"), 27):
                break
            elif key in (curses.KEY_UP, ord("k")):
                self.selected = max(0, self.selected - 1)
            elif key in (curses.KEY_DOWN, ord("j")):
                self.selected = min(max(0, len(self.items) - 1), self.selected + 1)
            elif key in (curses.KEY_ENTER, 10, 13, curses.KEY_RIGHT):
                self.open_selected()
            elif key in (curses.KEY_BACKSPACE, 127, 8, curses.KEY_LEFT):
                self.parent()
            elif key in (curses.KEY_F5, ord("5")):
                self.mode = "top"
                self.selected = 0
                self.load_items()
                self.message = "Top 100 largest regular files across indexed tree"
            elif key in (ord("/"),):
                self.prompt_search()
            elif key in (ord("s"), ord("S")) and self.mode == "browse":
                self.sort_size = not self.sort_size
                self.load_items()
            elif key in (ord("i"), ord("I")):
                self.detail()
            elif key in (ord("h"), ord("H")) and self.mode == "browse":
                self.show_hidden = not self.show_hidden
                self.load_items()
            elif key in (ord("r"), ord("R")):
                if self.confirm_rebuild():
                    self.rebuild_index()
            self.draw()


def run_scan(db, root, one_file_system):
    stdscr = curses.initscr()
    try:
        curses.noecho()
        curses.cbreak()
        stdscr.keypad(True)
        try:
            curses.curs_set(0)
        except curses.error:
            pass

        def progress(indexer):
            stdscr.erase()
            h, w = stdscr.getmaxyx()
            lines = [
                f" {APP_NAME} - BUILDING FILE INDEX ",
                "",
                "Scanning filesystem. The first scan can take some time.",
                "",
                f"Current: {indexer.current}",
                "",
                f"Files indexed: {indexer.files:,}",
                f"Directories indexed: {indexer.dirs:,}",
                f"Allocated file data: {human_size(indexer.bytes)}",
                f"Read/stat errors: {indexer.errors:,}",
                "",
                "Do not close the terminal while the index is being committed.",
            ]
            for y, line in enumerate(lines):
                if y < h:
                    try:
                        stdscr.addnstr(y, 0, line, max(0, w - 1))
                    except curses.error:
                        pass
            stdscr.refresh()

        indexer = Indexer(db, root, one_file_system)
        total = indexer.scan(progress)
        return total
    finally:
        try:
            curses.nocbreak()
            stdscr.keypad(False)
            curses.echo()
        except curses.error:
            pass
        curses.endwin()


def main():
    parser = argparse.ArgumentParser(description="Single-file indexed disk usage explorer")
    parser.add_argument("path", nargs="?", default="/", help="filesystem root to index (default: /)")
    parser.add_argument("--db", default=default_db_path(), help="SQLite index database path")
    parser.add_argument("--refresh", action="store_true", help="force a complete rebuild before browsing")
    parser.add_argument("--one-file-system", "-x", action="store_true",
                        help="do not cross filesystem/mount boundaries")
    args = parser.parse_args()

    root = os.path.abspath(args.path)
    if not os.path.isdir(root):
        parser.error(f"not a directory: {root}")

    db_path = os.path.abspath(os.path.expanduser(args.db))
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    db = sqlite3.connect(db_path)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA synchronous=NORMAL")
    db.execute("PRAGMA temp_store=MEMORY")
    db.executescript(SCHEMA)

    info = db.execute("SELECT root_path,one_file_system FROM scan_info WHERE id=1").fetchone()
    needs_scan = (
        args.refresh or info is None or info[0] != root
        or int(info[1]) != int(args.one_file_system)
    )

    try:
        if needs_scan:
            run_scan(db, root, args.one_file_system)
        curses.wrapper(lambda stdscr: Explorer(stdscr, db, root, True).run())
    except KeyboardInterrupt:
        print("\nInterrupted.")
    except Exception as exc:
        print(f"\nDisk Explorer error: {exc}", file=sys.stderr)
        return 1
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
