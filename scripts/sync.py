#!/usr/bin/env python3
"""Synchronize cn/ writeup modules and shared assets into en/."""

from __future__ import annotations

import argparse
import filecmp
import shutil
from dataclasses import dataclass
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parent.parent
SOURCE_DIR = REPO_ROOT / "cn"
TARGET_DIR = REPO_ROOT / "en"
INDEX_FILE = "index.md"
IGNORED_NAMES = {".DS_Store"}
IGNORED_PREFIXES = ("._",)


@dataclass(frozen=True)
class SyncOptions:
    dry_run: bool
    force: bool


@dataclass
class SyncStats:
    modules_seen: int = 0
    modules_created: int = 0
    files_copied: int = 0
    files_skipped: int = 0

    def add(self, other: "SyncStats") -> None:
        self.modules_seen += other.modules_seen
        self.modules_created += other.modules_created
        self.files_copied += other.files_copied
        self.files_skipped += other.files_skipped


def is_module_dir(path: Path) -> bool:
    return path.is_dir() and path.name[:1].isdigit()


def module_id(module_dir: Path) -> str:
    return module_dir.name.split("-", 1)[0]


def find_modules(language_dir: Path) -> dict[str, Path]:
    if not language_dir.exists():
        return {}

    return {
        module_id(path): path
        for path in sorted(language_dir.iterdir())
        if is_module_dir(path)
    }


def should_ignore(path: Path) -> bool:
    return path.name in IGNORED_NAMES or path.name.startswith(IGNORED_PREFIXES)


def iter_module_files(module_dir: Path) -> list[Path]:
    return [
        path
        for path in sorted(module_dir.rglob("*"))
        if path.is_file() and not should_ignore(path)
    ]


def files_match(source: Path, destination: Path) -> bool:
    return destination.exists() and filecmp.cmp(source, destination, shallow=False)


def copy_reason(source: Path, destination: Path, relative_path: Path, force: bool) -> str | None:
    if relative_path.name == INDEX_FILE and destination.exists() and not force:
        return None
    if not destination.exists():
        return "missing"
    if not destination.is_file():
        return "not a regular file"
    if files_match(source, destination):
        return None
    return "changed"


def ensure_module_dir(destination: Path, options: SyncOptions) -> bool:
    if destination.exists():
        return False

    if options.dry_run:
        print(f"  MKDIR {destination}")
    else:
        destination.mkdir(parents=True, exist_ok=True)
        print(f"  created {destination}")
    return True


def copy_file(source: Path, destination: Path, relative_path: Path, reason: str, options: SyncOptions) -> None:
    if options.dry_run:
        print(f"  COPY {relative_path} ({reason})")
        return

    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)
    print(f"  copied {relative_path} ({reason})")


def sync_module(source: Path, destination: Path, options: SyncOptions) -> SyncStats:
    stats = SyncStats(modules_seen=1)
    if ensure_module_dir(destination, options):
        stats.modules_created += 1

    for source_file in iter_module_files(source):
        relative_path = source_file.relative_to(source)
        destination_file = destination / relative_path
        reason = copy_reason(source_file, destination_file, relative_path, options.force)

        if reason is None:
            stats.files_skipped += 1
            continue

        copy_file(source_file, destination_file, relative_path, reason, options)
        stats.files_copied += 1

    return stats


def sync_direction(source_dir: Path, destination_dir: Path, options: SyncOptions) -> SyncStats:
    stats = SyncStats()
    source_modules = find_modules(source_dir)
    destination_modules = find_modules(destination_dir)

    for module_key, source_module in source_modules.items():
        destination_module = destination_modules.get(module_key, destination_dir / source_module.name)
        if module_key not in destination_modules:
            print(f"[+] {source_dir.name} -> {destination_dir.name}: new module {source_module.name}")

        stats.add(sync_module(source_module, destination_module, options))

    return stats


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Sync cn/ module structure and shared assets into en/."
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Overwrite index.md and changed files instead of preserving existing translations.",
    )
    parser.add_argument("--dry-run", action="store_true", help="Print actions without copying files.")
    return parser.parse_args()


def print_summary(stats: SyncStats) -> None:
    print(
        "\n[+] Sync complete: "
        f"{stats.modules_seen} module(s), "
        f"{stats.modules_created} created, "
        f"{stats.files_copied} copied, "
        f"{stats.files_skipped} skipped"
    )


def main() -> None:
    args = parse_args()
    options = SyncOptions(dry_run=args.dry_run, force=args.force)
    mode = "force" if options.force else "incremental"

    print(f"[*] Syncing cn/ -> en/ ({mode})")
    print_summary(sync_direction(SOURCE_DIR, TARGET_DIR, options))


if __name__ == "__main__":
    main()
