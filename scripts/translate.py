#!/usr/bin/env python3
"""Translate HTB Academy writeup index.md files.

The AI only translates small text units. Python owns markdown/YAML/table/code
structure, placeholder protection, validation, retries, batching, and resume.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import sys
import time
import tokenize
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable


ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = ROOT / ".env"

MAX_RETRIES = 3
MAX_FILE_PASSES = 5
RETRY_DELAY = 2
DEFAULT_WORKERS = 8
DEFAULT_BATCH_SIZE = 16

LANG_NAMES = {"cn": "Chinese", "en": "English"}
SOURCE_LANG = "cn"
TARGET_LANG = "en"
CJK_RE = re.compile(r"[\u4e00-\u9fff]")
CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")
CJK_PUNCT_RE = re.compile(r"[：，、（）]")
KEEP_RE = re.compile(r"__HTB_KEEP_(?:\d+|N)__")
CODE_RE = re.compile(r"`[^`\n]+`")
FLAG_RE = re.compile(r"HTB\{[^}]+\}")
TARGET_RE = re.compile(r"<TARGET_IP>")
ANGLE_URL_RE = re.compile(r"<https?://[^>\s]+>")
URL_RE = re.compile(r"https?://[^\s)>\"']+")
LINK_TARGET_RE = re.compile(r"\]\(([^)]+)\)")
EN_CJK_NOTE_RE = re.compile(
    r"(?P<term>[A-Za-z][A-Za-z0-9_+/#.-]*(?:\s+[A-Za-z][A-Za-z0-9_+/#.-]*)*)"
    r"(?P<close>\*\*|__|\*|_)?"
    r"(?P<note>（[^）]*[\u4e00-\u9fff][^）]*）|\([^)]*[\u4e00-\u9fff][^)]*\))"
)


@dataclass
class Unit:
    block: int
    kind: str
    text: str
    loc: dict[str, object]
    out: str | None = None
    protected: str = ""
    keep: dict[str, str] = field(default_factory=dict)


TextTranslator = Callable[[str, str, str], str]
BatchTranslator = Callable[[list[str], str, str], list[str]]


def has_cjk(text: str) -> bool:
    return bool(CJK_RE.search(text))


def needs_translation(text: str) -> bool:
    return has_cjk(text)


def load_env() -> None:
    if not ENV_FILE.exists():
        return
    for raw in ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


def modules_in() -> list[Path]:
    base = ROOT / TARGET_LANG
    if not base.exists():
        return []
    return sorted(
        path / "index.md"
        for path in base.iterdir()
        if path.is_dir() and path.name[:1].isdigit() and (path / "index.md").exists()
    )


def module_path(module_id: str) -> Path | None:
    if not (ROOT / TARGET_LANG).exists():
        return None
    exact = ROOT / TARGET_LANG / module_id / "index.md"
    if exact.exists():
        return exact
    for path in (ROOT / TARGET_LANG).iterdir():
        if path.is_dir() and path.name.startswith(f"{module_id}-") and (path / "index.md").exists():
            return path / "index.md"
    return None


def split_blocks(text: str) -> list[dict[str, str]]:
    lines = text.split("\n")
    blocks: list[dict[str, str]] = []
    i = 0

    if lines and lines[0].strip() == "---":
        end = next((n for n in range(1, len(lines)) if lines[n].strip() == "---"), -1)
        if end > 0:
            blocks.append({"kind": "frontmatter", "text": "\n".join(lines[: end + 1])})
            i = end + 1

    while i < len(lines):
        line = lines[i]
        stripped = line.strip()

        if stripped == "":
            blocks.append({"kind": "raw", "text": line})
            i += 1
        elif stripped.startswith("```"):
            chunk = [line]
            i += 1
            while i < len(lines):
                chunk.append(lines[i])
                if lines[i].strip().startswith("```") and len(chunk) > 1:
                    i += 1
                    break
                i += 1
            blocks.append({"kind": "code", "text": "\n".join(chunk)})
        elif stripped.startswith("|"):
            chunk = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                chunk.append(lines[i])
                i += 1
            blocks.append({"kind": "table", "text": "\n".join(chunk)})
        elif re.match(r"^#{1,6}\s", line):
            blocks.append({"kind": "heading", "text": line})
            i += 1
        elif stripped.startswith(">"):
            blocks.append({"kind": "quote", "text": line})
            i += 1
        elif re.match(r"^\s*(?:[-*+]\s|\d+\.\s)", line):
            blocks.append({"kind": "list", "text": line})
            i += 1
        elif re.match(r"^-{3,}\s*$", line):
            blocks.append({"kind": "raw", "text": line})
            i += 1
        else:
            chunk = []
            while i < len(lines) and not is_boundary(lines[i]):
                chunk.append(lines[i])
                i += 1
            blocks.append({"kind": "para", "text": "\n".join(chunk)})

    return blocks


def is_boundary(line: str) -> bool:
    stripped = line.strip()
    return (
        stripped == ""
        or stripped.startswith(("```", "|", ">"))
        or re.match(r"^#{1,6}\s", line)
        or re.match(r"^-{3,}\s*$", line)
        or re.match(r"^\s*(?:[-*+]\s|\d+\.\s)", line)
    )


def units_from(blocks: list[dict[str, str]]) -> list[Unit]:
    units: list[Unit] = []
    for idx, block in enumerate(blocks):
        kind, text = block["kind"], block["text"]
        if kind == "frontmatter":
            units += frontmatter_units(idx, text)
        elif kind == "table":
            units += table_units(idx, text)
        elif kind == "code":
            units += code_units(idx, text)
        elif kind in {"heading", "list", "quote"}:
            prefix, body = split_prefix(kind, text)
            if needs_translation(body):
                units.append(Unit(idx, kind, body, {"type": "prefix", "prefix": prefix}))
        elif kind == "para" and needs_translation(text):
            units.append(Unit(idx, kind, text, {"type": "whole"}))
    return units


def normalize_units(units: list[Unit]) -> None:
    for unit in units:
        unit.text = normalize_en_source(unit.text)
        if not has_cjk(unit.text) and not CJK_PUNCT_RE.search(unit.text):
            unit.out = unit.text


def normalize_en_source(text: str) -> str:
    """Drop Chinese glossary notes after existing English terms before translation."""

    def replace_note(match: re.Match[str]) -> str:
        term = match.group("term")
        if any(char.isdigit() for char in term):
            return match.group(0)
        return term + (match.group("close") or "")

    return EN_CJK_NOTE_RE.sub(replace_note, text)


def split_prefix(kind: str, text: str) -> tuple[str, str]:
    patterns = {
        "heading": r"^(#{1,6}\s+)(.*)$",
        "list": r"^(\s*(?:[-*+]\s+|\d+\.\s+))(.*)$",
        "quote": r"^(\s*>\s?)(.*)$",
    }
    match = re.match(patterns[kind], text)
    return (match.group(1), match.group(2)) if match else ("", text)


def frontmatter_units(block_idx: int, text: str) -> list[Unit]:
    units: list[Unit] = []
    for line_idx, line in enumerate(text.split("\n")):
        if line.strip() in {"", "---"} or ":" not in line:
            continue
        _, _, raw_value = line.partition(":")
        value = raw_value.strip()
        if not value:
            continue
        items = parse_inline_list(value)
        if items is not None:
            for item_idx, item in enumerate(items):
                body = item["body"]
                if needs_translation(body):
                    units.append(Unit(block_idx, "frontmatter item", body, {
                        "type": "fm_list",
                        "line": line_idx,
                        "item": item_idx,
                    }))
        else:
            quote, body = unquote(value)
            if needs_translation(body):
                units.append(Unit(block_idx, "frontmatter value", body, {
                    "type": "fm_value",
                    "line": line_idx,
                    "quote": quote,
                }))
    return units


def parse_inline_list(value: str) -> list[dict[str, str]] | None:
    if not (value.startswith("[") and value.endswith("]")):
        return None
    items = []
    for raw in value[1:-1].split(","):
        lead = raw[: len(raw) - len(raw.lstrip())]
        trail = raw[len(raw.rstrip()) :]
        quote, body = unquote(raw.strip())
        items.append({"lead": lead, "trail": trail, "quote": quote, "body": body})
    return items


def unquote(value: str) -> tuple[str, str]:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
        return value[0], value[1:-1]
    return "", value


def table_units(block_idx: int, text: str) -> list[Unit]:
    units = []
    for row_idx, line in enumerate(text.split("\n")):
        if table_separator(line):
            continue
        parts = line.split("|")
        start = 1 if line.startswith("|") else 0
        end = len(parts) - 1 if line.endswith("|") else len(parts)
        for part_idx in range(start, end):
            cell = parts[part_idx].strip()
            if cell and needs_translation(cell):
                units.append(Unit(block_idx, "table cell", cell, {
                    "type": "cell",
                    "row": row_idx,
                    "part": part_idx,
                }))
    return units


def table_separator(line: str) -> bool:
    cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
    return bool(cells) and all(re.fullmatch(r":?-{3,}:?", cell or "") for cell in cells)


def code_units(block_idx: int, text: str) -> list[Unit]:
    language = text.split("\n", 1)[0].strip()[3:].split(maxsplit=1)[0].lower()
    if language in {"python", "py"}:
        return python_comment_units(block_idx, text)
    if language in {"bash", "sh", "shell", "zsh", "yaml", "yml"}:
        return hash_comment_units(block_idx, text)
    if language in {"", "text", "txt", "plain"}:
        return text_code_units(block_idx, text)
    return []


def python_comment_units(block_idx: int, text: str) -> list[Unit]:
    lines = text.split("\n")
    body = "\n".join(lines[1:-1])
    units = []
    try:
        for tok in tokenize.generate_tokens(io.StringIO(body).readline):
            if tok.type != tokenize.COMMENT:
                continue
            prefix, comment = split_hash_comment(tok.string)
            if needs_translation(comment):
                units.append(Unit(block_idx, "python comment", comment, {
                    "type": "code_replace",
                    "line": tok.start[0],
                    "start": tok.start[1],
                    "end": tok.end[1],
                    "prefix": prefix,
                }))
    except tokenize.TokenError:
        return hash_comment_units(block_idx, text)
    return units


def hash_comment_units(block_idx: int, text: str) -> list[Unit]:
    units = []
    for line_idx, line in enumerate(text.split("\n")[1:-1], start=1):
        stripped = line.lstrip()
        if not stripped.startswith("#") or stripped.startswith("#!"):
            continue
        prefix, comment = split_hash_comment(stripped)
        if needs_translation(comment):
            start = len(line) - len(stripped)
            units.append(Unit(block_idx, "code comment", comment, {
                "type": "code_replace",
                "line": line_idx,
                "start": start,
                "end": len(line),
                "prefix": prefix,
            }))
    return units


def text_code_units(block_idx: int, text: str) -> list[Unit]:
    units = []
    for line_idx, line in enumerate(text.split("\n")[1:-1], start=1):
        prefix, body = split_tree_prefix(line)
        if needs_translation(body):
            units.append(Unit(block_idx, "text code line", body, {
                "type": "code_replace",
                "line": line_idx,
                "start": 0,
                "end": len(line),
                "prefix": prefix,
            }))
    return units


def split_hash_comment(comment: str) -> tuple[str, str]:
    rest = comment[1:]
    spaces = len(rest) - len(rest.lstrip())
    return "#" + rest[:spaces], rest[spaces:]


def split_tree_prefix(line: str) -> tuple[str, str]:
    match = re.match(r"^(\s*(?:[|+`'._/\\\-─│├└┌┐┘┴┬]+[>+]?\s*)?)(.*)$", line)
    return (match.group(1), match.group(2)) if match else ("", line)


def protect(text: str) -> tuple[str, dict[str, str]]:
    keep: dict[str, str] = {}

    def add(value: str) -> str:
        token = f"__HTB_KEEP_{len(keep)}__"
        keep[token] = value
        return token

    text = LINK_TARGET_RE.sub(lambda m: f"]({add(m.group(1))})", text)
    for pattern in (CODE_RE, FLAG_RE, TARGET_RE, ANGLE_URL_RE, URL_RE):
        text = pattern.sub(lambda m: add(m.group(0)), text)
    return text, keep


def restore(text: str, keep: dict[str, str]) -> str:
    for token, value in keep.items():
        text = text.replace(token, value)
    return text


def prompt_one(text: str, source: str, target: str) -> str:
    return (
        f"Translate this one fragment from {LANG_NAMES[source]} to {LANG_NAMES[target]}. "
        "Keep __HTB_KEEP_0__ style placeholders exactly unchanged. "
        "Preserve existing English technical terms, product names, and markdown emphasis. "
        "Return only the translated fragment.\n\n"
        f"{text}"
    )


def prompt_batch(texts: list[str], source: str, target: str) -> str:
    return (
        f"Translate each JSON array string from {LANG_NAMES[source]} to {LANG_NAMES[target]}. "
        "Keep __HTB_KEEP_0__ style placeholders exactly unchanged. "
        "Preserve existing English technical terms, product names, and markdown emphasis. "
        "Return only a JSON array of strings with the same length and order.\n\n"
        f"{json.dumps(texts, ensure_ascii=False)}"
    )


def post_json(url: str, headers: dict[str, str], payload: dict) -> dict:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))


def gemini(text: str, source: str, target: str) -> str:
    key = os.environ["GEMINI_API_KEY"]
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={key}"
    data = post_json(url, {"Content-Type": "application/json"}, {
        "contents": [{"parts": [{"text": prompt_one(text, source, target)}]}],
        "generationConfig": {"temperature": 0.1},
    })
    return data["candidates"][0]["content"]["parts"][0]["text"].strip()


def gemini_batch(texts: list[str], source: str, target: str) -> list[str]:
    key = os.environ["GEMINI_API_KEY"]
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={key}"
    data = post_json(url, {"Content-Type": "application/json"}, {
        "contents": [{"parts": [{"text": prompt_batch(texts, source, target)}]}],
        "generationConfig": {"temperature": 0.1},
    })
    return parse_array(data["candidates"][0]["content"]["parts"][0]["text"], len(texts))


def claude(text: str, source: str, target: str) -> str:
    data = post_json("https://api.anthropic.com/v1/messages", {
        "Content-Type": "application/json",
        "x-api-key": os.environ["ANTHROPIC_API_KEY"],
        "anthropic-version": "2023-06-01",
    }, {
        "model": "claude-sonnet-4-20250514",
        "max_tokens": 4096,
        "messages": [{"role": "user", "content": prompt_one(text, source, target)}],
    })
    return data["content"][0]["text"].strip()


def claude_batch(texts: list[str], source: str, target: str) -> list[str]:
    data = post_json("https://api.anthropic.com/v1/messages", {
        "Content-Type": "application/json",
        "x-api-key": os.environ["ANTHROPIC_API_KEY"],
        "anthropic-version": "2023-06-01",
    }, {
        "model": "claude-sonnet-4-20250514",
        "max_tokens": 8192,
        "messages": [{"role": "user", "content": prompt_batch(texts, source, target)}],
    })
    return parse_array(data["content"][0]["text"], len(texts))


def openai(text: str, source: str, target: str) -> str:
    data = post_json("https://api.openai.com/v1/chat/completions", {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}",
    }, {
        "model": "gpt-4o-mini",
        "messages": [{"role": "user", "content": prompt_one(text, source, target)}],
        "temperature": 0.1,
    })
    return data["choices"][0]["message"]["content"].strip()


def openai_batch(texts: list[str], source: str, target: str) -> list[str]:
    data = post_json("https://api.openai.com/v1/chat/completions", {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}",
    }, {
        "model": "gpt-4o-mini",
        "messages": [{"role": "user", "content": prompt_batch(texts, source, target)}],
        "temperature": 0.1,
    })
    return parse_array(data["choices"][0]["message"]["content"], len(texts))


def parse_array(raw: str, expected: int) -> list[str]:
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start, end = text.find("["), text.rfind("]")
    if start < 0 or end < start:
        raise ValueError("batch response is not a JSON array")
    items = json.loads(text[start : end + 1])
    if not isinstance(items, list) or len(items) != expected or not all(isinstance(x, str) for x in items):
        raise ValueError("batch response has wrong shape")
    return items


SINGLE: dict[str, TextTranslator] = {"gemini": gemini, "claude": claude, "openai": openai}
BATCH: dict[str, BatchTranslator] = {"gemini": gemini_batch, "claude": claude_batch, "openai": openai_batch}
ENV_KEYS = {"gemini": "GEMINI_API_KEY", "claude": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY"}


def prep(unit: Unit) -> None:
    if not unit.protected:
        unit.protected, unit.keep = protect(unit.text)


def validate_output(unit: Unit, raw: str, single: TextTranslator, source: str, target: str) -> str:
    missing = [token for token in unit.keep if token not in raw]
    if missing:
        raise ValueError("missing placeholder: " + ", ".join(missing))
    text = restore(raw, unit.keep)
    if has_cjk(text):
        text = translate_cjk_fragments(text, single, source, target)
    leaked = KEEP_RE.findall(text)
    if leaked:
        raise ValueError("leaked placeholder: " + ", ".join(sorted(set(leaked))))
    if has_cjk(text):
        raise ValueError("translated output still contains Chinese")
    return text


def translate_cjk_fragments(text: str, single: TextTranslator, source: str, target: str) -> str:
    for fragment in sorted(set(CJK_RUN_RE.findall(text)), key=len, reverse=True):
        translated = single(fragment, source, target).strip()
        if translated and not has_cjk(translated) and not KEEP_RE.search(translated):
            text = text.replace(fragment, translated)
    return text


def single_with_retry(unit: Unit, single: TextTranslator, source: str, target: str) -> bool:
    prep(unit)
    last_error = ""
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            unit.out = validate_output(unit, single(unit.protected, source, target), single, source, target)
            return True
        except Exception as exc:  # noqa: BLE001 - retry boundary for external API.
            last_error = str(exc)
            if attempt < MAX_RETRIES:
                time.sleep(RETRY_DELAY * attempt)
    unit.out = unit.text
    print(f"      single failed: {preview(unit.text)} ({last_error})")
    return False


def batch_job(
    batch_no: int,
    numbered: list[tuple[int, Unit]],
    batcher: BatchTranslator,
    single: TextTranslator,
    source: str,
    target: str,
) -> tuple[int, int, int, int]:
    for _, unit in numbered:
        prep(unit)
    protected = [unit.protected for _, unit in numbered]

    for attempt in range(1, MAX_RETRIES + 1):
        try:
            raw_items = batcher(protected, source, target)
            fallback = 0
            failed = 0
            for (_, unit), raw in zip(numbered, raw_items):
                try:
                    unit.out = validate_output(unit, raw, single, source, target)
                except Exception:
                    fallback += 1
                    failed += 0 if single_with_retry(unit, single, source, target) else 1
            return batch_no, len(numbered) - failed, failed, fallback
        except Exception:
            if attempt < MAX_RETRIES:
                time.sleep(RETRY_DELAY * attempt)

    failed = 0
    for _, unit in numbered:
        failed += 0 if single_with_retry(unit, single, source, target) else 1
    return batch_no, len(numbered) - failed, failed, len(numbered)


def chunks(units: list[Unit], size: int) -> list[list[tuple[int, Unit]]]:
    numbered = list(enumerate(units, start=1))
    return [numbered[i : i + size] for i in range(0, len(numbered), size)]


def render(blocks: list[dict[str, str]], units: list[Unit]) -> str:
    by_block: dict[int, list[Unit]] = {}
    for unit in units:
        by_block.setdefault(unit.block, []).append(unit)

    output = []
    for idx, block in enumerate(blocks):
        text = block["text"]
        block_units = by_block.get(idx, [])
        if block_units:
            if block["kind"] == "frontmatter":
                text = render_frontmatter(text, block_units)
            elif block["kind"] == "table":
                text = render_table(text, block_units)
            elif block["kind"] == "code":
                text = render_code(text, block_units)
            else:
                unit = block_units[0]
                text = f"{unit.loc.get('prefix', '')}{unit.out or unit.text}" if unit.loc["type"] == "prefix" else unit.out or unit.text
        output.append(text)
    return "\n".join(output)


def render_frontmatter(text: str, units: list[Unit]) -> str:
    lines = text.split("\n")
    for unit in units:
        line_no = int(unit.loc["line"])
        line = lines[line_no]
        key, _, raw_value = line.partition(":")
        indent = raw_value[: len(raw_value) - len(raw_value.lstrip())]
        if unit.loc["type"] == "fm_value":
            quote = str(unit.loc["quote"])
            lines[line_no] = f"{key}:{indent}{quote}{unit.out or unit.text}{quote}"
        else:
            items = parse_inline_list(raw_value.strip()) or []
            item_no = int(unit.loc["item"])
            items[item_no]["body"] = unit.out or unit.text
            rendered = [
                f"{item['lead']}{item['quote']}{item['body']}{item['quote']}{item['trail']}"
                for item in items
            ]
            lines[line_no] = f"{key}:{indent}[{','.join(rendered)}]"
    return "\n".join(lines)


def render_table(text: str, units: list[Unit]) -> str:
    lines = text.split("\n")
    for unit in units:
        row, part = int(unit.loc["row"]), int(unit.loc["part"])
        pieces = lines[row].split("|")
        cell = pieces[part]
        pieces[part] = cell[: len(cell) - len(cell.lstrip())] + (unit.out or unit.text) + cell[len(cell.rstrip()) :]
        lines[row] = "|".join(pieces)
    return "\n".join(lines)


def render_code(text: str, units: list[Unit]) -> str:
    lines = text.split("\n")
    for unit in sorted(units, key=lambda u: (int(u.loc["line"]), int(u.loc["start"])), reverse=True):
        line_no, start, end = int(unit.loc["line"]), int(unit.loc["start"]), int(unit.loc["end"])
        replacement = f"{unit.loc['prefix']}{unit.out or unit.text}"
        lines[line_no] = lines[line_no][:start] + replacement + lines[line_no][end:]
    return "\n".join(lines)


def preview(text: str, limit: int = 70) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 3] + "..."


def dirty_lines(path: Path) -> list[tuple[int, str]]:
    dirty = []
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if has_cjk(line) or KEEP_RE.search(line):
            dirty.append((line_no, line.strip()))
    return dirty


def verify_clean(path: Path) -> None:
    dirty = dirty_lines(path)
    if not dirty:
        print("  PASS: no Chinese and no placeholder leaks")
        return
    print(f"  FAIL: {len(dirty)} dirty line(s):")
    for line_no, line in dirty[:20]:
        print(f"    L{line_no}: {preview(line)}")
    if len(dirty) > 20:
        print(f"    ... and {len(dirty) - 20} more")
    raise SystemExit(1)


def display_path(path: Path) -> str:
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


def translate_file(path: Path, model: str, workers: int, batch_size: int, dry_run: bool) -> None:
    source = SOURCE_LANG
    target = TARGET_LANG
    single, batcher = SINGLE[model], BATCH[model]

    for pass_no in range(1, MAX_FILE_PASSES + 1):
        blocks = split_blocks(path.read_text(encoding="utf-8"))
        units = units_from(blocks)
        normalize_units(units)
        pending = [unit for unit in units if unit.out is None]
        pre_resolved = len(units) - len(pending)
        suffix = f", pass {pass_no}/{MAX_FILE_PASSES}" if pass_no > 1 else ""
        resolved_note = f", {pre_resolved} pre-resolved" if pre_resolved else ""
        print(f"  {len(blocks)} markdown block(s), {len(units)} atomic unit(s){resolved_note}{suffix}")

        if not units:
            verify_clean(path)
            return

        batches = chunks(pending, batch_size)
        if dry_run:
            for no, unit in enumerate(pending[:12], start=1):
                print(f"    [{no}] {unit.kind}: {preview(unit.text)}")
            if len(pending) > 12:
                print(f"    ... and {len(pending) - 12} more")
            print(f"  Would run {len(batches)} batch request(s), up to {workers} concurrently")
            return

        if not pending:
            path.write_text(render(blocks, units), encoding="utf-8")
            verify_clean(path)
            return

        ok = failed = fallback = 0
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [
                pool.submit(batch_job, no, batch, batcher, single, source, target)
                for no, batch in enumerate(batches, start=1)
            ]
            for future in as_completed(futures):
                batch_no, batch_ok, batch_failed, batch_fallback = future.result()
                ok += batch_ok
                failed += batch_failed
                fallback += batch_fallback
                print(
                    f"    batch #{batch_no}/{len(batches)}: {batch_ok} ok, {batch_failed} failed"
                    + (f", {batch_fallback} single fallback" if batch_fallback else "")
                )

        path.write_text(render(blocks, units), encoding="utf-8")
        print(f"  Written -> {display_path(path)} ({ok} ok, {failed} failed, {fallback} fallback)")

        if not dirty_lines(path):
            print("  PASS: no Chinese and no placeholder leaks")
            return
        print("  Remaining dirty lines found; retrying from current file")

    verify_clean(path)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Translate HTB Academy writeups in place.")
    parser.add_argument("modules", nargs="*", help="Module IDs, for example: 015 290 292")
    parser.add_argument("--all", action="store_true", help="Translate all modules in en/.")
    parser.add_argument("--model", default="gemini", choices=sorted(SINGLE), help="Translation backend.")
    parser.add_argument("--workers", type=int, default=DEFAULT_WORKERS, help="Concurrent batch requests.")
    parser.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE, help="Atomic units per request.")
    parser.add_argument("--dry-run", action="store_true", help="Parse only; do not call an API.")
    return parser.parse_args()


def targets_for(args: argparse.Namespace) -> list[Path]:
    if args.all:
        return modules_in()
    targets = []
    for module_id in args.modules:
        path = module_path(module_id)
        if path:
            targets.append(path)
        else:
            print(f"Warning: module '{module_id}' not found in {TARGET_LANG}/")
    return targets


def main() -> None:
    load_env()
    args = parse_args()
    if args.all and args.modules:
        raise SystemExit("Error: use either module IDs or --all, not both.")
    if args.workers < 1 or args.batch_size < 1:
        raise SystemExit("Error: --workers and --batch-size must be at least 1.")
    if not args.dry_run and not os.environ.get(ENV_KEYS[args.model]):
        raise SystemExit(f"Error: {ENV_KEYS[args.model]} not set. Add it to {ENV_FILE}.")

    targets = targets_for(args)
    if not targets:
        raise SystemExit("Error: no target modules found.")

    print(
        f"[*] {len(targets)} module(s), {LANG_NAMES[SOURCE_LANG]} -> {LANG_NAMES[TARGET_LANG]}, "
        f"backend={args.model}, workers={args.workers}, batch_size={args.batch_size}"
    )
    for path in targets:
        print(f"\n[*] {path.parent.name}")
        translate_file(path, args.model, args.workers, args.batch_size, args.dry_run)
    print("\n[+] Done")


if __name__ == "__main__":
    main()
