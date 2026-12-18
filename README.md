# disk-explorer-v2
A lightweight, single-file Python disk usage explorer for Linux. Indexes files and directories into SQLite for fast browsing, recursive folder size analysis, global search, and Top 100 largest files. Midnight Commander-inspired TUI. No external Python dependencies.


# Disk Explorer v2 – Indexed Edition

A lightweight, interactive disk usage explorer for Linux, written entirely in Python.

Disk Explorer helps system administrators identify large files, analyze directory sizes, and investigate disk usage across Linux servers through a terminal-based interface inspired by Midnight Commander (MC).

Unlike traditional disk usage commands that repeatedly scan directories, Disk Explorer builds a local SQLite index of filesystem entries and their calculated sizes. Once indexed, directory navigation, file browsing, sorting, and searching use the database instead of rescanning the filesystem.

**Scan once. Browse instantly. Find what consumes your disk space.**

---

## Features

- **Full Filesystem Indexing** – Scan a directory tree and index files, directories, and their metadata.
- **SQLite Storage** – Store filesystem information in a local SQLite database.
- **Recursive Directory Sizes** – Calculate directory sizes, including their contents and subdirectories.
- **Fast Directory Navigation** – Browse indexed directories without rescanning them.
- **Human-Readable Sizes** – Display sizes in B, kB, MB, GB, TB, and PB.
- **Top 100 Largest Files** – Quickly identify the largest regular files in the indexed filesystem.
- **Global Search** – Search indexed file and directory paths.
- **Size Sorting** – Sort directory contents by size or name.
- **File Information** – Inspect file metadata, including size, permissions, ownership IDs, inode, and modification time.
- **Hidden Files** – Toggle visibility of hidden entries.
- **Index Rebuilding** – Rebuild the filesystem index when needed.
- **Mount Boundary Control** – Optionally prevent scanning across filesystem boundaries.
- **Permission Error Handling** – Continue scanning when inaccessible files or directories are encountered.
- **Symbolic Link Protection** – Do not follow symbolic links during indexing.
- **No External Python Dependencies** – Uses Python standard library modules only.

## Screenshots

Example:

```markdown
![Disk Explorer Main Interface](screenshots/main.png)
```

## Requirements

- Linux operating system
- Python 3.8 or newer recommended
- Terminal with curses support
- SQLite support (included with most standard Python installations)

No third-party Python packages are required.

For Ubuntu/Debian systems, if the curses module is missing:

```bash
sudo apt update
sudo apt install python3
```

## Installation

Disk Explorer is distributed as a single Python script.

Clone the repository:


Enter the directory:

```bash
cd disk-explorer
```

Make the script executable:

```bash
chmod +x disk-explorer-v2.py
```

## Usage

### Scan the root filesystem

Run with root privileges to access as much filesystem metadata as possible:

```bash
sudo python3 disk-explorer-v2.py /
```

The first run performs a full scan and creates a SQLite index.

The initial scan duration depends on the number of files, directories, storage performance, and filesystem characteristics.

### Scan a specific directory

```bash
sudo python3 disk-explorer-v2.py /var
```

```bash
sudo python3 disk-explorer-v2.py /home
```

```bash
sudo python3 disk-explorer-v2.py /var/www
```

### Rebuild the index

To force a complete rebuild:

```bash
sudo python3 disk-explorer-v2.py / --refresh
```

Alternatively, press `R` inside the application and confirm with `Y`.

### Do not cross filesystem boundaries

To restrict scanning to the filesystem containing the selected root:

```bash
sudo python3 disk-explorer-v2.py / --one-file-system
```

This is useful when the server has multiple mounted filesystems.

### Custom database location

By default, the database is stored under the current user's cache directory:

```text
~/.cache/disk-explorer/index.db
```

When running with sudo, this normally becomes:

```text
/root/.cache/disk-explorer/index.db
```

You can specify another location:

```bash
sudo python3 disk-explorer-v2.py / \
  --db /var/cache/disk-explorer/index.db
```

Keep the database outside the directory tree being analyzed when practical.

## Keyboard Shortcuts

| Key | Action |
|---|---|
| Up / Down | Navigate entries |
| Enter / Right | Open selected directory |
| Backspace / Left | Return to parent directory |
| F5 / 5 | Show Top 100 largest files |
| `/` | Search indexed paths |
| S | Toggle size/name sorting |
| R | Rebuild filesystem index (confirmation required) |
| I | Show selected item information |
| H | Toggle hidden entries |
| Q / Esc | Exit application |

## How It Works

Disk Explorer uses a two-stage architecture.

### 1. Filesystem Indexing

During the initial scan, the application:

1. Traverses the selected directory tree.
2. Reads filesystem metadata using Python's `os.scandir()` and `stat`.
3. Records file and directory information.
4. Calculates allocated file sizes.
5. Calculates directory sizes recursively, from child directories upward.
6. Stores the results in SQLite.

### 2. Indexed Browsing

After indexing, the application retrieves directory contents and file information from SQLite.

This means:

- Opening an indexed directory does not require a new filesystem scan.
- Directory sizes are retrieved from the existing index.
- Sorting is performed using indexed database queries.
- Top 100 largest files are retrieved directly from SQLite.
- Search queries operate on indexed filesystem paths.

The index is a snapshot of the filesystem at the time of scanning. Changes made after indexing are not automatically reflected.

Rebuild the index to refresh its contents.

## Disk Usage Calculation

Disk Explorer uses allocated disk blocks when the operating system provides `st_blocks`.

The calculation is:

```python
allocated_bytes = st_blocks * 512
```

This is closer to the disk space reported by tools such as `du` than simply using the logical file size.

Displayed sizes use decimal (SI) units:

| Unit | Conversion |
|---|---:|
| kB | 1,000 bytes |
| MB | 1,000,000 bytes |
| GB | 1,000,000,000 bytes |
| TB | 1,000,000,000,000 bytes |

Directory sizes are calculated from indexed child entries.

## Default Exclusions

The following virtual filesystem directories are excluded by default:

```text
/proc
/sys
/dev
/run
```

These locations contain virtual or runtime filesystem information and are generally not useful for ordinary disk usage analysis.

Symbolic links are indexed as links but are not followed.

## Safety

Disk Explorer is designed as a read-only filesystem analysis tool.

- It does not delete files.
- It does not modify file contents.
- It does not change file permissions.
- It does not follow symbolic links.
- It does not automatically clean up disk space.

The SQLite index is stored separately from the filesystem entries being analyzed.

Running as root is recommended for more complete filesystem visibility. Without sufficient permissions, some entries may be inaccessible.

## Limitations

- The first scan can take a significant amount of time on large filesystems.
- The SQLite database requires additional disk space.
- The index is a snapshot and can become outdated when files change.
- A complete rebuild is required to refresh the entire index.
- Search currently returns up to 500 matching entries.
- Top 100 Largest Files currently lists regular files.
- Virtual filesystem directories listed in the default exclusions are not indexed.
- Filesystem changes occurring during a scan can result in an inconsistent snapshot.
- Hard-linked files may be counted more than once when they appear at different paths.
- Allocated size can differ from filesystem-wide usage reported by `df`, because filesystem metadata, reserved blocks, and other overhead are not represented as ordinary indexed files.

## Project Structure

The application is intentionally distributed as one Python file:

```text
disk-explorer/
│
├── disk-explorer-v2.py
└── README.md
```

The SQLite database is generated automatically when the application runs.

No separate application modules or external Python packages are required.

