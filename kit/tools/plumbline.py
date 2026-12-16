#!/usr/bin/env python3
"""Plumbline starter-kit checks (kit v0.3.3, Plumbline Guide v0.3.1).

Python 3.11+ and the standard library only. Plain names and the codes used in plumbline.toml:
  risk classes  R0 Auto-checked · R1 Reviewed · R2 Double-checked
  autonomy      L0 Suggest · L1 Draft · L2 Self-merge with spot checks · L3 Autonomous

Commands:
  collect         read one pull request from GitHub (all files, diff, queue, reviews, commits) for the checks
  pr-check        risk class, outcome card, size, review budget, autonomy, hotfix: check one pull request
  approvals       are the human approvals this change needs there (class, autonomy level, hotfix)?
  budget          compute the review budget cap from review history
  rubber-stamp    flag approvals that were too fast to be real reviews (team totals by default)
  freshness       report stale files in the context pack
  export-reviews  build the review-history CSV from GitHub, via the gh CLI
  autonomy        per class of agent work: level, promotion readiness, demotions, hands-on share
  spend           AI spend per outcome card against the card's cap (from a usage CSV)
  forecast        50% / 85% ranges for card flow time, from review history (never a commitment)
  baseline        weekly median wait to first review, from review history (for templates/baseline.md)
  codeowners      write CODEOWNERS from the risk rules, or check that it matches them

Run `python tools/plumbline.py <command> --help` for options, `--version` for the kit version.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import fnmatch
import hashlib
import hmac
import json
import math
import os
import posixpath
import re
import statistics
import subprocess
import sys
import tomllib
from pathlib import Path

__version__ = "0.3.3"

CLASSES = ["R0", "R1", "R2"]
CLASS_NAMES = {"R0": "Auto-checked", "R1": "Reviewed", "R2": "Double-checked"}
LEVEL_NAMES = {0: "Suggest", 1: "Draft", 2: "Self-merge with spot checks", 3: "Autonomous"}
LABEL_PREFIX = "plumbline:"
HOTFIX_LABEL = "plumbline:hotfix"
PLACEHOLDER = re.compile(r"^\s*<[^>]*>?")


def cname(cls: str) -> str:
    return f"{CLASS_NAMES.get(cls, cls)} ({cls})"


def lname(level: int) -> str:
    return f"{LEVEL_NAMES.get(level, '?')} (L{level})"


# ---------------------------------------------------------------- config
def load_config(path: str | Path) -> dict:
    with open(path, "rb") as fh:
        return tomllib.load(fh)


def _match(path: str, patterns: list[str]) -> bool:
    """fnmatch, ignoring case (v0.3.1: src/Payments/ is still payments). `**/x` also matches `x` at the root."""
    p = path.lower()
    for pat in patterns:
        pat = pat.lower()
        if fnmatch.fnmatchcase(p, pat):
            return True
        if pat.startswith("**/") and fnmatch.fnmatchcase(p, pat[3:]):
            return True
        if "/**/" in pat and fnmatch.fnmatchcase(p, pat.replace("/**/", "/")):
            return True       # docs/**/*.md also matches docs/a.md
    return False


def _rank(cls: str) -> int:
    return CLASSES.index(cls)


def _max_class(a: str, b: str) -> str:
    return a if _rank(a) >= _rank(b) else b


def weight(cls: str, cfg: dict) -> int:
    return int(cfg["risk"]["weights"][cls])


def _date(value) -> dt.date:
    return value if isinstance(value, dt.date) else dt.date.fromisoformat(str(value)[:10])


# ---------------------------------------------------------------- diff parsing
def parse_diff(text: str | None) -> dict[str, dict]:
    """Unified diff (e.g. `gh pr diff`) -> {path: {added, removed, new_file, deleted, old_path}}.

    v0.3.1: reads renames ('rename from'), deleted files, and only treats +/- lines inside hunks as content."""
    out: dict[str, dict] = {}
    if not text:
        return out
    cur: str | None = None
    in_hunk = False

    def entry(path: str) -> dict:
        return out.setdefault(path, {"added": [], "removed": [], "new_file": False, "deleted": False, "old_path": None})

    for line in text.splitlines():
        if line.startswith("diff --git "):
            m = re.match(r"diff --git a/(.*) b/(.*)$", line)
            cur = m.group(2) if m else None
            in_hunk = False
            if cur is not None:
                e = entry(cur)
                if m.group(1) != m.group(2):
                    e["old_path"] = m.group(1)
            continue
        if not in_hunk:
            if line.startswith("@@"):
                in_hunk = True
            elif cur is None and line.startswith("+++ "):
                p = line[4:].strip()
                cur = p[2:] if p.startswith("b/") else (None if p == "/dev/null" else p)
                if cur is not None:
                    entry(cur)
            elif cur is not None:
                if line.startswith("new file mode"):
                    out[cur]["new_file"] = True
                elif line.startswith("deleted file mode"):
                    out[cur]["deleted"] = True
                elif line.startswith("rename from "):
                    out[cur]["old_path"] = line[len("rename from "):].strip()
            continue
        if cur is None or line.startswith("@@"):
            continue
        if line.startswith("+"):
            out[cur]["added"].append(line[1:])
        elif line.startswith("-"):
            out[cur]["removed"].append(line[1:])
        elif line.startswith("\\"):
            continue
    return out


# ---------------------------------------------------------------- risk class
def file_rule(path: str, cfg: dict) -> dict | None:
    for rule in cfg["risk"].get("rules", []):
        if _match(path, rule["paths"]):
            return rule
    return None


def file_class(path: str, cfg: dict) -> str:
    rule = file_rule(path, cfg)
    return rule["class"] if rule else cfg["risk"]["default"]


def label_class(labels: list[str]) -> str | None:
    found = [l[len(LABEL_PREFIX):] for l in labels if l.startswith(LABEL_PREFIX) and l[len(LABEL_PREFIX):] in CLASSES]
    return max(found, key=_rank) if found else None


def _any_line(lines: list[str], patterns: list[str]) -> str | None:
    for pat in patterns:
        rx = re.compile(pat, re.I)
        for line in lines:
            if rx.search(line):
                return line.strip()[:60]
    return None


def classify_file(f: dict, cfg: dict, diff: dict | None) -> tuple[str, list[str]]:
    """Class of one changed file, with the reasons it was raised above its path rule.

    v0.3.1 (red-team critical finding): renames take the class of the old path; any change to an EXISTING test file is
    Reviewed; a conftest.py above a Double-checked test folder is Double-checked; test files and test settings whose
    changed lines name a Double-checked domain, or settings that change which tests run, are Double-checked."""
    p = f["path"]
    d = (diff or {}).get(p, {})
    old = f.get("previous_filename") or d.get("old_path")
    cls = file_class(p, cfg)
    why: list[str] = []
    if old and old != p:
        oc = file_class(old, cfg)
        if _rank(oc) > _rank(cls):
            cls = oc
            why.append(f"{p}: renamed from {old}, which is {cname(oc)}")
    t = cfg.get("tests", {})
    tpaths = t.get("paths", [])
    is_test = _match(p, tpaths) or bool(old and _match(old, tpaths))
    rule = file_rule(p, cfg) or (file_rule(old, cfg) if old else None) or {}
    is_settings = rule.get("kind") == "test-settings"
    added, removed = d.get("added", []), d.get("removed", [])

    def raise_to(c: str, reason: str) -> None:
        nonlocal cls
        if _rank(c) > _rank(cls):
            cls = c
            why.append(reason)

    if is_test:
        ec = t.get("edit_class", "R1")
        status = f.get("status")
        if diff is None:
            new = status == "added" or (status is None and int(f.get("deletions", 0)) == 0 and not old)
        else:
            new = status == "added" or bool(d.get("new_file"))
        if not new or status == "removed" or d.get("deleted"):
            raise_to(ec, f"{p}: an existing test file was changed, renamed or removed")
        hit = _any_line(added, t.get("weakening_patterns", []))
        if hit:
            raise_to(ec, f"{p}: added line can switch tests off ({hit})")
    if posixpath.basename(p).lower() == "conftest.py":
        folder = posixpath.dirname(p).lower()
        for r2dir in t.get("r2_test_dirs", []):
            r2dir = r2dir.lower().rstrip("/")
            if folder == "" or r2dir == folder or r2dir.startswith(folder + "/"):
                raise_to("R2", f"{p}: this conftest.py can change the Double-checked tests in {r2dir}/")
    if is_test or is_settings:
        hit = _any_line(added + removed, t.get("r2_patterns", []))
        if hit:
            raise_to("R2", f"{p}: test code or settings that name a Double-checked domain ({hit})")
    if is_settings:
        hit = _any_line(added, t.get("selection_patterns", []))
        if hit:
            raise_to("R2", f"{p}: changes which tests run ({hit})")
    return cls, why


def change_class(paths: list[str], labels: list[str], cfg: dict, files: list[dict] | None = None,
                 diff: dict | None = None) -> tuple[str, list[str]]:
    """Class of a change = highest class of its files (raised as above), raised (never lowered) by a label."""
    warnings: list[str] = []
    by_path = {f["path"]: f for f in (files or [])}
    classes = []
    for p in paths:
        c, why = classify_file(by_path.get(p, {"path": p}), cfg, diff)
        warnings += [f"Raised to {cname(c)}: {w}." for w in why]
        classes.append(c)
    base = max(classes, key=_rank) if classes else cfg["risk"]["default"]
    declared = label_class(labels)
    if declared is None:
        return base, warnings
    if _rank(declared) < _rank(base):
        warnings.append(f"Label {LABEL_PREFIX}{declared} is lower than the path rules ({cname(base)}); "
                        f"classes can be raised, never lowered. Using {cname(base)}.")
        return base, warnings
    return declared, warnings


def budget_only_config_edit(files: list[dict], diff: dict, cfg: dict) -> bool:
    """A change whose only edit is `current_cap` in plumbline.toml (the weekly evidence-review update)."""
    if [f["path"] for f in files] != ["plumbline.toml"] or "plumbline.toml" not in diff:
        return False
    d = diff["plumbline.toml"]
    changed = [l for l in d["added"] + d["removed"] if l.strip()]
    return bool(changed) and all(re.match(r"\s*current_cap\s*=", l) for l in changed)


def budget_weight(cls: str, files: list[dict], diff: dict, cfg: dict) -> tuple[int, str | None]:
    zero = cfg["risk"].get("zero_weight_paths", [])
    if files and zero and all(_match(f["path"], zero) for f in files):
        return 0, "Only outcome cards changed: human review, no budget use."
    if budget_only_config_edit(files, diff, cfg):
        return 0, "Only current_cap changed: reviewed at weight 0, so the cap can be fixed when the queue is full."
    return weight(cls, cfg), None


# ---------------------------------------------------------------- small batches
def counted_lines(files: list[dict], cfg: dict) -> int:
    """Changed lines without lock files and generated code. v0.3.1: excludes never apply to Double-checked files."""
    exclude = cfg["batch"].get("exclude", [])
    total = 0
    for f in files:
        old = f.get("previous_filename")
        r2 = file_class(f["path"], cfg) == "R2" or bool(old and file_class(old, cfg) == "R2")
        if r2 or not _match(f["path"], exclude):
            total += int(f.get("additions", 0)) + int(f.get("deletions", 0))
    return total


# ---------------------------------------------------------------- review budget queue
def queue_load(open_prs: list[dict], current_number: int | None, current_ready: str | None, cfg: dict) -> int:
    """Weighted count of open, non-draft, not-yet-approved changes that became ready before this one.

    v0.3.1: no label hides a change from the queue (hotfixes count too); a change is weighed by the highest of its
    class label and its paths; the order is the time a change became ready for review, not when it was opened."""
    load = 0
    cutoff = _parse_ts(current_ready) if current_ready else None
    zero = cfg["risk"].get("zero_weight_paths", [])
    for pr in open_prs:
        if pr.get("number") == current_number or pr.get("isDraft") or pr.get("reviewDecision") == "APPROVED":
            continue
        ready = pr.get("readyAt") or pr.get("createdAt")
        if cutoff and ready and _parse_ts(ready) >= cutoff:
            continue
        names = [l["name"] if isinstance(l, dict) else l for l in pr.get("labels", [])]
        cls = label_class(names) or cfg["risk"]["default"]
        pfiles = pr.get("files")
        if pfiles:
            paths = [f["path"] if isinstance(f, dict) else f for f in pfiles]
            cls = _max_class(cls, change_class(paths, [], cfg)[0])
            if zero and all(_match(p, zero) for p in paths):
                continue
        load += weight(cls, cfg)
    return load


# ---------------------------------------------------------------- outcome cards
def _card_fields(text: str) -> dict[str, str]:
    return {k: v[0] for k, v in _card_rows(text).items()}


def _card_rows(text: str) -> dict[str, list[str]]:
    rows: dict[str, list[str]] = {}
    for m in re.finditer(r"(?m)^\|\s*([^|]+?)\s*\|\s*([^|]*?)\s*\|\s*$", text):
        rows.setdefault(m.group(1).strip().lower(), []).append(m.group(2).strip())
    return rows


def strip_comments(text: str) -> str:
    """Remove HTML comments, so unedited PR-template placeholders never count."""
    return re.sub(r"<!--.*?-->", "", text, flags=re.S)


def _line_value(body: str, key: str) -> str | None:
    """Value of a 'Key: value' line, or None when missing, empty or still a <placeholder>."""
    m = re.search(rf"(?im)^{key}:[ \t]*(.*)$", body)
    if not m:
        return None
    v = m.group(1).strip()
    return None if (not v or PLACEHOLDER.match(v)) else v


def find_card(title: str, body: str, pattern: str) -> str | None:
    """v0.3.1: the card ID counts only in the title, on a 'Card: OC-14' line, or on a line holding only the ID.
    A sentence such as 'Not related to OC-014' no longer counts."""
    m = re.search(pattern, title)
    if m:
        return m.group(0)
    for line in body.splitlines():
        m = re.fullmatch(rf"\s*(?:card:\s*)?({pattern})\s*", line, flags=re.I)
        if m:
            return m.group(1).upper()
    return None


def check_card(card_id: str, cards_dir: Path | None, body: str, today: dt.date,
               new_card_text: str | None = None, cfg: dict | None = None) -> tuple[list[str], list[str]]:
    """The card must exist, be active, not past its kill date, with at most one extension.
    K1: a card that is not on the base branch may be added as a NEW file in the same pull request; the base copy wins.
    v0.3.1: strict fields. Unknown status, unreadable kill date or extensions, and duplicate rows fail."""
    errors, notes = [], []
    path = cards_dir / f"{card_id}.md" if cards_dir is not None else None
    if path is not None and path.exists():
        text, is_new = path.read_text(encoding="utf-8"), False
    elif new_card_text is not None:
        text, is_new = new_card_text, True
        what = ("learning goal and kill date" if "learning goal" in _card_rows(text)
                else "hypothesis, metric and kill criterion")
        notes.append(f"Card {card_id} is new in this pull request. The card file is Reviewed: a human checks the "
                     f"{what} before the work merges.")
    elif cards_dir is None or not cards_dir.is_dir():
        notes.append("Card file not checked: no cards directory found (set [outcome].cards_dir).")
        return errors, notes
    else:
        errors.append(f"Card {card_id} not found in {cards_dir}/ or added as a new file in this pull request.")
        return errors, notes
    rows = _card_rows(text)
    f = {k: v[0] for k, v in rows.items()}
    for key in ("status", "kill date", "extensions", "hypothesis", "kill criterion"):
        if len(rows.get(key, [])) > 1:
            errors.append(f"Card {card_id} has the '{key}' row more than once. Keep one.")
    if is_new:
        # A discovery card funds learning, not a metric move: it needs a learning goal instead of a hypothesis.
        required = ("learning goal", "kill date") if "learning goal" in f else ("hypothesis", "kill criterion", "kill date")
        for field in required:
            if not f.get(field, "").strip() or PLACEHOLDER.match(f.get(field, "")):
                errors.append(f"New card {card_id} has no '{field}'. Fill it in before work starts.")
    statuses = [s.lower() for s in (cfg or {}).get("outcome", {}).get(
        "statuses", ["active", "paused", "killed", "closed", "done"])]
    raw = f.get("status", "")
    status = (raw.split() or [""])[0].strip(".,;:").lower()
    if status not in statuses:
        errors.append(f"Card {card_id} has status '{raw or '(none)'}'. Use one of: {', '.join(statuses)}.")
        return errors, notes
    if status in ("killed", "closed", "done"):
        if _line_value(body, "fix-of-shipped"):
            notes.append(f"Card {card_id} is {status}; allowed as a fix of shipped work (Fix-of-shipped line).")
        else:
            errors.append(f"Card {card_id} is {status}. Use an active card, or add 'Fix-of-shipped: <what>' "
                          "for a fix to work it shipped.")
    elif status == "paused":
        errors.append(f"Card {card_id} is paused. Resume it in the evidence review before new work.")
    kd = f.get("kill date", "")
    if status in ("active", "paused"):
        try:
            kill = dt.date.fromisoformat(kd)
        except ValueError:
            kill = None
            errors.append(f"Card {card_id}: kill date '{kd or '(none)'}' is not a date like 2027-01-31.")
        if kill and today > kill:
            errors.append(f"Card {card_id} passed its kill date ({kill}). Decide keep, pivot or kill in the "
                          "evidence review.")
    ext = f.get("extensions", "0").strip()
    if not re.fullmatch(r"\d+", ext):
        errors.append(f"Card {card_id}: extensions '{ext}' is not a number.")
    elif int(ext) > 1:
        errors.append(f"Card {card_id} has been extended more than once. One extension at most.")
    return errors, notes


# ---------------------------------------------------------------- autonomy
def sampled(pr_number: int | None, rate: float, key: str | None = None) -> bool:
    """v0.3.1: keyed with a secret (HMAC) when PLUMBLINE_SAMPLING_KEY is set, so the sample can't be predicted without the key."""
    if pr_number is None or rate <= 0:
        return False
    msg = str(pr_number).encode()
    digest = hmac.new(key.encode(), msg, hashlib.sha256).hexdigest() if key else hashlib.sha256(msg).hexdigest()
    return int(digest, 16) % 10000 < rate * 10000


def load_autonomy(path: Path | None) -> dict:
    if path and path.exists():
        return load_config(path)
    return {}


def _level(cls: dict) -> int:
    return int(str(cls.get("level", "L0")).upper().lstrip("L") or 0)


def effective_level(cls: dict) -> int:
    """v0.3.1: each breach dated on or after `since` costs one level (it was one level in total)."""
    level = _level(cls)
    since = cls.get("since")
    breaches = cls.get("breaches", [])
    if not breaches:
        return level
    since_d = _date(since) if since else dt.date.min
    later = [b for b in breaches if _date(b) >= since_d]
    return max(level - len(later), 0)


def autonomy_class_for(paths: list[str], auto: dict) -> dict | None:
    for c in auto.get("classes", []):
        if paths and all(_match(p, c.get("paths", [])) for p in paths):
            return c
    return None


def autonomy_changes(base: dict, head: dict, today: dt.date) -> tuple[list[str], bool]:
    """Check an edit of autonomy.toml (red-team high finding 8). Returns (errors, breach_only).

    Rejected: removing a breach, a future breach, moving `since` without a level change, a `since` that is not today
    or yesterday, a level change without a new `since`, a rise of more than one level, a promotion while a breach
    counts or before the minimum weeks, and a new class above L1 (Draft)."""
    errors: list[str] = []
    min_weeks = int(base.get("promotion_min_weeks", 6))
    strip = lambda d: {k: v for k, v in d.items() if k != "classes"}
    breach_only = strip(base) == strip(head)
    bcls = {c.get("name"): c for c in base.get("classes", [])}
    hnames = set()
    for c in head.get("classes", []):
        name = c.get("name")
        hnames.add(name)
        b = bcls.get(name)
        if b is None:
            breach_only = False
            if _level(c) > 1:
                errors.append(f"New autonomy class '{name}' starts at {lname(_level(c))}. New classes start at "
                              "Suggest (L0) or Draft (L1).")
            continue
        if {k: v for k, v in c.items() if k != "breaches"} != {k: v for k, v in b.items() if k != "breaches"}:
            breach_only = False
        bb = {str(x) for x in b.get("breaches", [])}
        hb = {str(x) for x in c.get("breaches", [])}
        if not bb <= hb:
            errors.append(f"Autonomy class '{name}': a recorded breach was removed ({', '.join(sorted(bb - hb))}). "
                          "Breaches are never removed; a promotion with a new `since` makes old ones stop counting.")
        for x in hb - bb:
            if _date(x) > today:
                errors.append(f"Autonomy class '{name}': breach {x} is in the future.")
        if hb != bb and not hb > bb:
            breach_only = False
        bl, hl = _level(b), _level(c)
        bs, hs = str(b.get("since", "")), str(c.get("since", ""))
        if hl != bl and hs == bs:
            errors.append(f"Autonomy class '{name}': level changed without a new `since` date (today).")
        if hs != bs:
            if hl == bl:
                errors.append(f"Autonomy class '{name}': `since` moved without a level change. That would hide "
                              "recorded breaches.")
            elif not (today - dt.timedelta(days=1) <= _date(hs) <= today):
                errors.append(f"Autonomy class '{name}': `since` must be today or yesterday when the level changes, "
                              f"not {hs}.")
        if hl > bl:
            if hl > effective_level(b) + 1:
                errors.append(f"Autonomy class '{name}': {lname(hl)} is more than one level above its current "
                              f"{lname(effective_level(b))}.")
            if effective_level(b) < bl:
                errors.append(f"Autonomy class '{name}': can't promote while a breach counts. Record the demotion "
                              "first, then wait the minimum weeks.")
            elif bs and (today - _date(bs)).days < 7 * min_weeks:
                errors.append(f"Autonomy class '{name}': promotion needs {min_weeks} weeks at the current level "
                              f"(since {bs}).")
    if set(bcls) - hnames:
        breach_only = False
    return errors, breach_only and not errors


# ---------------------------------------------------------------- working time
def _parse_ts(value: str) -> dt.datetime:
    ts = dt.datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    return ts if ts.tzinfo else ts.replace(tzinfo=dt.timezone.utc)


# ---------------------------------------------------------------- pr-check
def _section_words(body: str, heading: str) -> int:
    m = re.search(rf"(?ims)^##\s*{re.escape(heading)}\s*$(.*?)(?=^##\s|\Z)", body)
    return len(m.group(1).split()) if m else 0


def pr_check(event: dict, files: list[dict], open_prs: list[dict] | None, cfg: dict, diff_text: str | None = None,
             cards_dir: str | Path | None = None, autonomy: dict | None = None, today: dt.date | None = None,
             extra: dict | None = None, now: dt.datetime | None = None) -> dict:
    """Check one pull request. `extra` (from `collect`) may hold: problems, ready_at, owner_info, commits,
    head_autonomy (text of autonomy.toml on the PR branch) and sampling_key."""
    extra = extra or {}
    pr = event.get("pull_request", event)
    title, body = pr.get("title") or "", strip_comments(pr.get("body") or "")
    labels = [l["name"] if isinstance(l, dict) else l for l in pr.get("labels", [])]
    draft = bool(pr.get("draft") or pr.get("isDraft"))
    today = today or dt.date.today()
    now = now or dt.datetime.now(dt.timezone.utc)
    diff = parse_diff(diff_text) if diff_text is not None else None
    dd = diff or {}
    errors: list[str] = list(extra.get("problems", []))
    notes: list[str] = []
    paths = [f["path"] for f in files]

    cls, warns = change_class(paths, labels, cfg, files, diff)
    notes += warns

    # autonomy.toml edits (high finding 8)
    breach_only = False
    if "autonomy.toml" in paths:
        if extra.get("head_autonomy") is not None:
            try:
                head_auto = tomllib.loads(extra["head_autonomy"])
                e, breach_only = autonomy_changes(autonomy or {}, head_auto, today)
                errors += e
            except tomllib.TOMLDecodeError as exc:
                errors.append(f"autonomy.toml on this branch can't be read: {exc}")
        else:
            notes.append("autonomy.toml changed, but its new content was not available to check (run `collect`).")
        if breach_only and paths == ["autonomy.toml"]:
            cls = _max_class("R1", label_class(labels) or "R1")
            notes.append("Only breaches were added to autonomy.toml: Reviewed at weight 0, never blocked by the queue.")

    # Who made it, who owns it
    agent_raw = re.search(r"(?im)^agent:[ \t]*(.*)$", body)
    agent = _line_value(body, "agent")
    agent_made = bool(agent) and agent.lower() not in ("none", "no", "-", "n/a")
    owner_m = re.search(r"(?im)^owner:\s*@([A-Za-z0-9-]+(?:\[bot\])?)", body)
    owner = owner_m.group(1) if owner_m else None
    if cfg.get("autonomy", {}).get("require_agent_line", True) and agent is None:
        errors.append("Add a line 'Agent: <tool name>' or 'Agent: none' to the description."
                      + (" The line is still a placeholder." if agent_raw else ""))
    if (cls != "R0" or agent_made) and not owner:
        errors.append("Add a line 'Owner: @<github login>': the human accountable for this change.")
    if owner and (owner.lower().endswith("[bot]") or owner.lower() in _bot_logins(cfg)):
        errors.append(f"Owner @{owner} is a bot. The owner must be a human.")
    info = extra.get("owner_info")
    if owner and info is not None:
        if not info.get("exists"):
            errors.append(f"Owner @{owner} is not a collaborator on this repository.")
        elif info.get("type") != "User":
            errors.append(f"Owner @{owner} is not a person's account (type {info.get('type')}).")
        elif info.get("permission") not in ("write", "maintain", "admin"):
            errors.append(f"Owner @{owner} can't merge here (permission {info.get('permission')}). "
                          "The owner must be someone who can.")
    if not agent_made and agent is not None:
        pats = cfg.get("autonomy", {}).get("ai_trailer_patterns", [])
        for c in extra.get("commits", []):
            hit = c.get("author_type") == "Bot" or _any_line((c.get("message") or "").splitlines(), pats)
            if hit:
                errors.append("Description says 'Agent: none', but a commit shows AI help "
                              f"({'bot author' if hit is True else hit}). Name the agent.")
                break

    # Hotfix lane (high finding 4)
    hcfg = cfg.get("hotfix", {})
    hotfix = HOTFIX_LABEL in labels
    incident = _line_value(body, "incident")
    incident_ok = bool(incident) and _match(incident.split()[0], hcfg.get("incident_url_patterns", ["https://*"]))
    if hotfix and not incident_ok:
        errors.append("Hotfix label needs a line 'Incident: <link to your incident tracker>' "
                      "(allowed links: [hotfix].incident_url_patterns).")

    # Outcome card reference (Reviewed and Double-checked changes, and every agent-made change)
    pattern = cfg["outcome"]["card_pattern"]
    card = find_card(title, body, pattern)
    hotfix_card = cfg["outcome"].get("hotfix_card", "OC-HOTFIX")
    if (cls != "R0" or agent_made) and not card:
        errors.append("No outcome card ID found. Put it in the title, or on a line 'Card: OC-<number>'.")
    if card:
        if card == hotfix_card:
            if not hotfix:
                errors.append(f"{hotfix_card} is only allowed on a change with the {HOTFIX_LABEL} label.")
            else:
                ready = extra.get("ready_at") or pr.get("created_at") or pr.get("createdAt")
                max_h = float(hcfg.get("max_age_working_hours", 8))
                if ready and working_hours_between(_parse_ts(ready), now, cfg) > max_h:
                    errors.append(f"{hotfix_card} is older than {max_h:.0f} working hours. Replace it with the real card.")
                else:
                    notes.append(f"{hotfix_card} used: replace it with the real card within one working day.")
        else:
            cdir = Path(cards_dir) if cards_dir else None
            rel = f"{cfg['outcome'].get('cards_dir', 'cards').rstrip('/')}/{card}.md"
            nd = dd.get(rel)
            new_text = "\n".join(nd["added"]) if nd and nd.get("new_file") else None
            e, n = check_card(card, cdir, body, today, new_text, cfg)
            errors += e
            notes += n

    # Small batches: size limit per class
    lines = counted_lines(files, cfg)
    limit = int(cfg["batch"]["max_lines"][cls])
    override = _line_value(body, "size override")
    if limit and lines > limit:
        if override:
            notes.append(f"Size {lines} lines is over the {cname(cls)} limit of {limit}; override reason given "
                         f"('{override[:60]}'). This shows up in the evidence review.")
        else:
            errors.append(f"Change has {lines} counted lines; the {cname(cls)} limit is {limit}. Split it, "
                          "or add a line 'Size override: <reason>' to the description.")

    # Review budget
    cap = int(cfg["budget"]["current_cap"])
    w, why = budget_weight(cls, files, dd, cfg)
    if breach_only and paths == ["autonomy.toml"]:
        w, why = 0, None
    if why:
        notes.append(why)
    load = None
    if open_prs is not None and not draft and w > 0:
        ready = extra.get("ready_at") or pr.get("created_at") or pr.get("createdAt")
        load = queue_load(open_prs, pr.get("number"), ready, cfg)
        if load + w > cap:
            if hotfix and incident_ok:
                notes.append(f"Review budget full ({load}/{cap}) but hotfix with incident link: budget skipped, "
                             "card and review still apply.")
            else:
                errors.append(f"Review budget full: {load} weighted changes already wait for review, cap is {cap}. "
                              "Convert this change to a draft and switch to queue-shrinking work.")
    if cls == "R2":
        notes.append("Double-checked change: needs two human approvals or one domain expert (see the approvals check).")

    # Autonomy level and sampling
    sample = None
    level = None
    if agent_made and autonomy is not None:
        ac = autonomy_class_for(paths, autonomy)
        if ac is None:
            notes.append(f"Agent-made change outside any autonomy class: treated as {lname(0)}, a human reviews it.")
            level = 0
        else:
            level = effective_level(ac)
            rate = float(autonomy.get("l2_sample_rate", 0.10))
            if level >= 2:
                sample = sampled(pr.get("number"), rate, extra.get("sampling_key"))
                notes.append(f"Autonomy class '{ac.get('name')}' at {lname(level)}: "
                             + (f"SAMPLED for a human check by {ac.get('sampler', '?')}." if sample
                                else f"not sampled this time (rate {rate:.0%})."))
            else:
                notes.append(f"Autonomy class '{ac.get('name')}' at {lname(level)}.")
            if level < _level(ac):
                notes.append(f"Class '{ac.get('name')}' demoted after a recorded breach (now {lname(level)}).")

    # Skills: the owner explains agent-made work in their own words
    sk = cfg.get("skills", {})
    if agent_made and cls in sk.get("explain_back_classes", []):
        need = int(sk.get("min_explain_words", 40))
        if _section_words(body, "Owner's explanation") < need:
            errors.append(f"Agent-made {cname(cls)} change: add a section '## Owner's explanation' with at least "
                          f"{need} words from the owner on how the change works and what could go wrong.")

    return {"class": cls, "class_name": CLASS_NAMES[cls], "card": card, "lines": lines, "limit": limit,
            "queue_load": load, "cap": cap, "weight": w, "draft": draft, "agent": agent, "agent_made": agent_made,
            "owner": owner, "hotfix": hotfix, "autonomy_level": level, "sampled": sample,
            "errors": errors, "notes": notes, "ok": not errors}


# ---------------------------------------------------------------- approvals (v0.3.1)
def approvals_check(result: dict, pr: dict, reviews: list[dict], cfg: dict) -> dict:
    """Required human approvals: Reviewed 1, Double-checked 2 (or 1 domain expert), agent work at Suggest/Draft or a
    sampled spot check at least 1, a hotfix at least 1 from on-call. Bots (GitHub bot accounts and the logins in
    [autonomy].bots) and the author never count. With
    [review].require_approval_on_head, an approval counts only for the latest commit."""
    author = (pr.get("user") or {}).get("login", "")
    head = (pr.get("head") or {}).get("sha")
    on_head = bool(cfg.get("review", {}).get("require_approval_on_head", True)) and head
    latest: dict[str, dict] = {}
    for r in sorted(reviews, key=lambda r: r.get("submitted_at") or ""):
        u = r.get("user") or {}
        login = u.get("login", "")
        if not _is_human(u, cfg) or login.lower() == author.lower():
            continue
        if r.get("state") in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):
            latest[login] = r
    approvers, stale = [], []
    for login, r in latest.items():
        if r.get("state") != "APPROVED":
            continue
        if on_head and r.get("commit_id") and r.get("commit_id") != head:
            stale.append(login)
        else:
            approvers.append(login)
    cls = result["class"]
    need, why = 0, []
    if cls == "R1":
        need, why = 1, [f"{cname(cls)}"]
    if cls == "R2":
        experts = {x.lstrip("@").lower() for x in cfg.get("review", {}).get("domain_experts", [])}
        need = 1 if any(a.lower() in experts for a in approvers) else 2
        why = [f"{cname(cls)}" + (" (domain expert approved)" if need == 1 else "")]
    if result.get("agent_made"):
        lvl = result.get("autonomy_level")
        if lvl is None or lvl <= 1:
            need = max(need, 1); why.append(f"agent work at {lname(lvl or 0)}")
        elif result.get("sampled"):
            need = max(need, 1); why.append("sampled for a spot check")
    errors, notes = [], []
    if stale:
        notes.append(f"Approvals from {', '.join('@' + s for s in stale)} were for an older commit and don't count.")
    if len(approvers) < need:
        errors.append(f"Waiting for {need - len(approvers)} more human approval(s): needs {need} "
                      f"({'; '.join(why)}), has {len(approvers)}.")
    if result.get("hotfix"):
        oncall = {x.lstrip("@").lower() for x in cfg.get("hotfix", {}).get("on_call", [])}
        if oncall and not any(a.lower() in oncall for a in approvers):
            errors.append("Hotfix: waiting for an approval from on-call ([hotfix].on_call).")
        elif not approvers:
            errors.append("Hotfix: waiting for a human approval.")
    return {"required": need, "approvers": approvers, "errors": errors, "notes": notes, "ok": not errors}


# ---------------------------------------------------------------- collect (v0.3.1)
def _gh_raw(path: str, accept: str) -> str:
    return subprocess.run(["gh", "api", "-H", f"Accept: {accept}", path], capture_output=True, text=True,
                          check=True).stdout


def collect(repo: str, number: int, out_dir: str | Path, fetch=None, fetch_raw=None, cfg: dict | None = None) -> dict:
    """Read everything pr-check and approvals need through the GitHub REST API. Never runs code from the PR branch.

    Fails closed (problems are reported as errors by pr-check): the file list is paginated and must match the PR's
    changed_files count (red-team high finding 9); a diff that can't be read is an error."""
    fetch = fetch or _gh_api
    fetch_raw = fetch_raw or _gh_raw
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    problems: list[str] = []
    pr = fetch(f"repos/{repo}/pulls/{number}")
    author = (pr.get("user") or {}).get("login", "")
    files = _gh_pages(f"repos/{repo}/pulls/{number}/files", fetch)
    if len(files) != int(pr.get("changed_files", len(files))):
        problems.append(f"Only {len(files)} of {pr.get('changed_files')} changed files could be read. "
                        "Split the change (GitHub lists at most 3,000 files).")
    flist = [{"path": f.get("filename"), "additions": f.get("additions", 0), "deletions": f.get("deletions", 0),
              "status": f.get("status"), **({"previous_filename": f["previous_filename"]}
                                             if f.get("previous_filename") else {})} for f in files]
    (out / "pr_files.json").write_text(json.dumps(flist, indent=1), encoding="utf-8")
    (out / "pr.json").write_text(json.dumps(pr, indent=1), encoding="utf-8")
    try:
        diff = fetch_raw(f"repos/{repo}/pulls/{number}", "application/vnd.github.diff")
    except (subprocess.CalledProcessError, OSError):
        diff = ""
        problems.append("The diff could not be read (GitHub refuses very large diffs). Split the change.")
    (out / "pr.diff").write_text(diff, encoding="utf-8")

    def ready_time(n: int, created: str) -> str:
        ev = [e.get("created_at") for e in _gh_pages(f"repos/{repo}/issues/{n}/timeline", fetch)
              if e.get("event") == "ready_for_review" and e.get("created_at")]
        return max(ev) if ev else created

    def approved(n: int, pauthor: str) -> bool:
        latest = {}
        for r in sorted(_gh_pages(f"repos/{repo}/pulls/{n}/reviews", fetch), key=lambda r: r.get("submitted_at") or ""):
            u = r.get("user") or {}
            if _is_human(u, cfg) and u.get("login") != pauthor and r.get("state") in ("APPROVED", "CHANGES_REQUESTED",
                                                                                   "DISMISSED"):
                latest[u.get("login")] = r.get("state")
        return any(s == "APPROVED" for s in latest.values())

    queue = []
    for o in _gh_pages(f"repos/{repo}/pulls?state=open", fetch):
        n = o.get("number")
        item = {"number": n, "isDraft": bool(o.get("draft")), "labels": [{"name": l.get("name")} for l in o.get("labels", [])],
                "createdAt": o.get("created_at"), "reviewDecision": ""}
        if n != number and not o.get("draft"):
            item["readyAt"] = ready_time(n, o.get("created_at"))
            item["reviewDecision"] = "APPROVED" if approved(n, (o.get("user") or {}).get("login", "")) else ""
            item["files"] = [{"path": f.get("filename")} for f in _gh_pages(f"repos/{repo}/pulls/{n}/files", fetch)]
        queue.append(item)
    (out / "open_prs.json").write_text(json.dumps(queue, indent=1), encoding="utf-8")
    reviews = _gh_pages(f"repos/{repo}/pulls/{number}/reviews", fetch)
    (out / "pr_reviews.json").write_text(json.dumps(reviews, indent=1), encoding="utf-8")
    commits = [{"message": (c.get("commit") or {}).get("message", ""), "author_type": (c.get("author") or {}).get("type")}
               for c in _gh_pages(f"repos/{repo}/pulls/{number}/commits", fetch)]
    ctx: dict = {"problems": problems, "ready_at": ready_time(number, pr.get("created_at")), "commits": commits,
                 "author": author, "head_sha": (pr.get("head") or {}).get("sha")}
    body = strip_comments(pr.get("body") or "")
    om = re.search(r"(?im)^owner:\s*@([A-Za-z0-9-]+)\s*$", body) or re.search(r"(?im)^owner:\s*@([A-Za-z0-9-]+)", body)
    if om:
        try:
            perm = fetch(f"repos/{repo}/collaborators/{om.group(1)}/permission")
            ctx["owner_info"] = {"exists": True, "type": (perm.get("user") or {}).get("type"),
                                 "permission": perm.get("permission")}
        except (subprocess.CalledProcessError, KeyError, ValueError):
            ctx["owner_info"] = {"exists": False}
    auto = next((f for f in flist if f["path"] == "autonomy.toml" and f["status"] != "removed"), None)
    if auto:
        try:
            ctx["head_autonomy"] = fetch_raw(f"repos/{repo}/contents/autonomy.toml?ref={ctx['head_sha']}",
                                             "application/vnd.github.raw")
        except (subprocess.CalledProcessError, OSError):
            problems.append("autonomy.toml changed but its new content could not be read.")
    (out / "context.json").write_text(json.dumps(ctx, indent=1), encoding="utf-8")
    return ctx


# ---------------------------------------------------------------- CODEOWNERS (v0.3.1)
def codeowners_text(cfg: dict) -> str:
    """CODEOWNERS from the risk rules: every Double-checked path to the R2 pool, steering files to the tech lead.
    CODEOWNERS matching is case-sensitive; pr-check's class is not, so the class still catches src/Payments/."""
    owners = cfg.get("owners", {})
    lines = ["# Generated by `python tools/plumbline.py codeowners` from plumbline.toml. Don't edit by hand.",
             "# Later lines win in CODEOWNERS, so Double-checked paths come last."]
    blocks = []
    for rule in cfg["risk"].get("rules", []):
        who = owners.get("R2") if rule["class"] == "R2" else (owners.get("steering") if rule.get("kind") == "steering" else None)
        if not who:
            continue
        blocks.append((rule["class"], [(p if p.startswith("**/") else "/" + p, " ".join(who)) for p in rule["paths"]]))
    for _, entries in sorted(blocks, key=lambda b: _rank(b[0])):
        lines += [f"{p:<40} {w}" for p, w in entries]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- history helpers
def read_history(path: str | Path) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def working_days_back(end: dt.date, n: int) -> list[dt.date]:
    days, d = [], end
    while len(days) < n:
        if d.weekday() < 5:
            days.append(d)
        d -= dt.timedelta(days=1)
    return sorted(days)


def working_hours_between(start: dt.datetime, end: dt.datetime, cfg: dict) -> float:
    """Hours inside the team's working day (Mon-Fri, [budget].working_hours, local offset)."""
    b = cfg["budget"]
    h0, h1 = b.get("working_hours", [9, 17])
    off = dt.timedelta(hours=float(b.get("utc_offset_hours", 0)))
    s, e = start.astimezone(dt.timezone.utc) + off, end.astimezone(dt.timezone.utc) + off
    if e <= s:
        return 0.0
    total = 0.0
    day = s.date()
    while day <= e.date():
        if day.weekday() < 5:
            ws = dt.datetime.combine(day, dt.time(int(h0)), tzinfo=s.tzinfo)
            we = dt.datetime.combine(day, dt.time(int(h1)), tzinfo=s.tzinfo)
            lo, hi = max(ws, s), min(we, e)
            if hi > lo:
                total += (hi - lo).total_seconds() / 3600
        day += dt.timedelta(days=1)
    return total


def compute_budget(rows: list[dict], cfg: dict, today: dt.date) -> dict:
    b = cfg["budget"]
    n = int(b.get("history_days", 20))
    window = working_days_back(today, n)
    counts = {d: 0 for d in window}
    approved_dates = []
    waits = []
    for r in rows:
        cls = (r.get("risk_class") or cfg["risk"]["default"]).strip()
        if weight(cls, cfg) == 0 or not r.get("approved_at"):
            continue
        day = _parse_ts(r["approved_at"]).date()
        approved_dates.append(day)
        if day in counts:
            counts[day] += weight(cls, cfg)
            if r.get("ready_at") and r.get("first_review_at"):
                waits.append(working_hours_between(_parse_ts(r["ready_at"]), _parse_ts(r["first_review_at"]), cfg))
    history_ok = bool(approved_dates) and sum(1 for d in window if d >= min(approved_dates)) >= 10
    if history_ok:
        throughput = statistics.mean(counts.values())   # v0.3: mean, so teams that review in batches are not capped at 0-1
        source = f"mean of last {n} working days"
    else:
        throughput = float(b["fallback_review_hours_per_day"]) * float(b["fallback_changes_per_review_hour"])
        source = "team estimate (less than 10 working days of history)"
    t = float(b["target_wait_days"])
    raw = max(1, math.ceil(throughput * t))
    floor = 2 if int(b.get("reviewers", 1)) >= 2 else 1
    raw = max(raw, floor)
    current = int(b["current_cap"])
    step = int(b.get("max_step", 1))
    cap = min(max(raw, current - step), current + step) if step > 0 else raw
    p85 = None
    if len(waits) >= 2:
        p85 = statistics.quantiles(waits, n=20)[16]  # 85th percentile
    h0, h1 = b.get("working_hours", [9, 17])
    target_hours = t * (float(h1) - float(h0))
    return {"throughput_per_day": throughput, "throughput_source": source, "target_wait_days": t,
            "cap": cap, "raw_cap": raw, "floor": floor, "current_cap": current, "p85_wait_hours": p85,
            "target_wait_hours": target_hours, "wait_signal_ok": (p85 is not None and p85 <= target_hours)}


# ---------------------------------------------------------------- baseline (v0.3.2)
def review_baseline(rows: list[dict], cfg: dict) -> list[dict]:
    """Weekly review numbers for templates/baseline.md, from reviews.csv (export-reviews: merged changes only).
    Per week in which changes became ready (team time zone): how many, how many got a first human review, and the
    median wait from ready to first review in working hours (and in working days)."""
    b = cfg["budget"]
    h0, h1 = b.get("working_hours", [9, 17])
    day_hours = float(h1) - float(h0)
    off = dt.timedelta(hours=float(b.get("utc_offset_hours", 0)))
    weeks: dict[dt.date, dict] = {}
    for r in rows:
        if not r.get("ready_at"):
            continue
        ready = _parse_ts(r["ready_at"])
        local = (ready.astimezone(dt.timezone.utc) + off).date()
        w = weeks.setdefault(local - dt.timedelta(days=local.weekday()), {"changes": 0, "waits": []})
        w["changes"] += 1
        if r.get("first_review_at"):
            w["waits"].append(working_hours_between(ready, _parse_ts(r["first_review_at"]), cfg))
    out = []
    for week in sorted(weeks):
        w = weeks[week]
        med = statistics.median(w["waits"]) if w["waits"] else None
        out.append({"week": week.isoformat(), "changes": w["changes"], "reviewed": len(w["waits"]),
                    "median_wait_hours": med, "median_wait_days": (med / day_hours if med is not None else None)})
    return out


# ---------------------------------------------------------------- rubber stamps
def rubber_stamps(rows: list[dict], cfg: dict) -> dict:
    max_rate = float(cfg["review"]["rubber_stamp_lines_per_hour"])
    r2_needs_comments = bool(cfg["review"].get("r2_requires_comments", True))
    min_words = int(cfg["review"].get("min_comment_words", 0))
    flagged, total = [], 0
    for r in rows:
        if not r.get("approved_at") or not r.get("ready_at"):
            continue
        cls = (r.get("risk_class") or cfg["risk"]["default"]).strip()
        if weight(cls, cfg) == 0:      # R0: verified by automated gates, no human review to check
            continue
        total += 1
        hours = max((_parse_ts(r["approved_at"]) - _parse_ts(r["ready_at"])).total_seconds() / 3600, 1 / 60)
        lines = int(r.get("lines_changed") or 0)
        rate = lines / hours
        reasons = []
        if rate > max_rate:
            reasons.append(f"{rate:,.0f} lines/hour of wall time (limit {max_rate:,.0f})")
        n_comments = int(r.get("review_comments") or 0)
        if cls == "R2" and r2_needs_comments and n_comments == 0:
            reasons.append("R2 approved with no review comments")
        if reasons:
            flagged.append({"pr": r.get("pr"), "class": cls, "lines": lines, "reasons": reasons})
    share = (len(flagged) / total) if total else 0.0
    by_class: dict[str, int] = {}
    for f in flagged:
        by_class[f["class"]] = by_class.get(f["class"], 0) + 1
    return {"approvals": total, "flagged": flagged, "share": share, "by_class": by_class,
            "target_share": float(cfg["review"].get("max_flagged_share", 0.05))}


# ---------------------------------------------------------------- review history export (GitHub)
HISTORY_COLUMNS = ["pr", "risk_class", "ready_at", "first_review_at", "approved_at", "lines_changed",
                   "review_comments", "made_by", "card", "autonomy_class"]


def _bot_logins(cfg: dict | None) -> set[str]:
    """Logins listed in [autonomy].bots (with or without '@'), lower case."""
    return {str(b).lstrip("@").lower() for b in ((cfg or {}).get("autonomy", {}).get("bots", []) or [])}


def _is_human(user: dict | None, cfg: dict | None = None) -> bool:
    """A review or account counts as human only if GitHub doesn't mark it as a bot (type Bot, login ending in [bot])
    and the login is not listed in [autonomy].bots (v0.3.2). The kit can't tell when an AI acts through a person's
    own account."""
    if not user or user.get("type") == "Bot":
        return False
    login = str(user.get("login", ""))
    return not login.lower().endswith("[bot]") and login.lower() not in _bot_logins(cfg)


def made_by(pr: dict, cfg: dict | None = None) -> str:
    """'agent' or 'human', from the PR description's 'Agent:' line. No names are stored."""
    body = strip_comments(pr.get("body") or "")
    m = re.search(r"(?im)^agent:\s*(.+)$", body)
    if m and m.group(1).strip().lower() not in ("none", "no", "-", "n/a"):
        return "agent"
    if not _is_human(pr.get("user"), cfg):
        return "agent"
    return "human"


def history_row(pr: dict, files: list[dict], reviews: list[dict], comments: list[dict],
                events: list[dict], cfg: dict, auto: dict | None = None) -> dict:
    """One reviews.csv row from GitHub REST data for a merged pull request.

    ready_at        last ready_for_review event, else the creation time
    first_review_at first submitted review by a human who is not the author
    approved_at     first human approval; for R2 the second distinct human approval (Double-checked needs two)
    lines_changed   additions + deletions, without files excluded by [batch].exclude (same as the size limit)
    review_comments inline comments plus non-empty review bodies from human reviewers who are not the author
    made_by         agent or human (no names: measurement stays on the system, never on people)
    card            outcome card ID found in title or description
    """
    author = (pr.get("user") or {}).get("login")
    paths = [f.get("filename", "") for f in files]
    labels = [lb.get("name", "") for lb in pr.get("labels", [])]
    flist = [{"path": f.get("filename", ""), "additions": f.get("additions", 0), "deletions": f.get("deletions", 0)}
             for f in files]
    cls, _ = change_class(paths, labels, cfg, flist)
    ready = [e.get("created_at") for e in events if e.get("event") == "ready_for_review" and e.get("created_at")]
    ready_at = max(ready) if ready else pr.get("created_at")
    human = sorted((r for r in reviews if _is_human(r.get("user"), cfg) and r.get("user", {}).get("login") != author
                    and r.get("submitted_at") and r.get("state") != "PENDING"), key=lambda r: r["submitted_at"])
    first_review_at = human[0]["submitted_at"] if human else ""
    approvers, approvals = set(), []
    for r in human:
        if r.get("state") == "APPROVED" and r["user"]["login"] not in approvers:
            approvers.add(r["user"]["login"])
            approvals.append(r["submitted_at"])
    need = 2 if cls == "R2" else 1
    approved_at = approvals[need - 1] if len(approvals) >= need else (approvals[0] if approvals else "")
    excl = cfg["batch"].get("exclude", [])
    lines = sum(int(f.get("additions", 0)) + int(f.get("deletions", 0))
                for f in files if not _match(f.get("filename", ""), excl))
    min_words = int(cfg["review"].get("min_comment_words", 0))
    n_comments = sum(1 for c in comments if _is_human(c.get("user"), cfg) and c["user"].get("login") != author)
    n_comments += sum(1 for r in human if len((r.get("body") or "").split()) > max(min_words - 1, 0)
                      and (r.get("body") or "").strip())
    card = re.search(cfg["outcome"]["card_pattern"], f"{pr.get('title') or ''}\n{pr.get('body') or ''}")
    return {"pr": pr.get("number"), "risk_class": cls, "ready_at": ready_at or "", "first_review_at": first_review_at,
            "approved_at": approved_at, "lines_changed": lines, "review_comments": n_comments,
            "made_by": made_by(pr, cfg), "card": card.group(0) if card else "",
            "autonomy_class": ((autonomy_class_for(paths, auto) or {}).get("name", "") if auto else "")}


def _gh_api(path: str) -> list | dict:
    out = subprocess.run(["gh", "api", "-H", "Accept: application/vnd.github+json", path],
                         capture_output=True, text=True, check=True).stdout
    return json.loads(out)


def _gh_pages(path: str, fetch=_gh_api, max_pages: int = 30) -> list:
    sep = "&" if "?" in path else "?"
    items: list = []
    for page in range(1, max_pages + 1):
        batch = fetch(f"{path}{sep}per_page=100&page={page}")
        items.extend(batch)
        if len(batch) < 100:
            break
    return items


def export_history(repo: str, since: dt.date, cfg: dict, fetch=_gh_api, auto: dict | None = None) -> list[dict]:
    rows = []
    for page in range(1, 31):
        prs = fetch(f"repos/{repo}/pulls?state=closed&sort=updated&direction=desc&per_page=100&page={page}")
        for pr in prs:
            if not pr.get("merged_at") or _parse_ts(pr["merged_at"]).date() < since:
                continue
            n = pr["number"]
            rows.append(history_row(pr,
                                    _gh_pages(f"repos/{repo}/pulls/{n}/files", fetch),
                                    _gh_pages(f"repos/{repo}/pulls/{n}/reviews", fetch),
                                    _gh_pages(f"repos/{repo}/pulls/{n}/comments", fetch),
                                    _gh_pages(f"repos/{repo}/issues/{n}/timeline", fetch), cfg, auto))
        if len(prs) < 100 or (prs and _parse_ts(prs[-1]["updated_at"]).date() < since):
            break
    return sorted(rows, key=lambda r: r["pr"])


def write_history(rows: list[dict], path: str | Path) -> None:
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=HISTORY_COLUMNS)
        w.writeheader()
        w.writerows(rows)


# ---------------------------------------------------------------- context freshness
def git_last_change(path: Path) -> dt.date | None:
    try:
        out = subprocess.run(["git", "log", "-1", "--format=%cs", "--", path.name],
                             cwd=path.parent, capture_output=True, text=True, check=True).stdout.strip()
        return dt.date.fromisoformat(out) if out else None
    except (subprocess.CalledProcessError, FileNotFoundError, ValueError):
        return None


def freshness(context_dir: str | Path, cfg: dict, today: dt.date) -> dict:
    d = Path(context_dir)
    meta_path = d / "context.toml"
    meta = load_config(meta_path).get("files", {}) if meta_path.exists() else {}
    stale_days = int(cfg["freshness"]["stale_days"])
    files = []
    for p in sorted(d.iterdir()):
        if not p.is_file() or p.name.startswith(".") or p.name == "context.toml":
            continue
        last_git = git_last_change(p)
        entry = meta.get(p.name, {})
        reviewed = entry.get("reviewed")
        if isinstance(reviewed, str):
            reviewed = dt.date.fromisoformat(reviewed)
        # a confirmation counts only with a real note of what was checked (v0.3.1: no placeholders, no future dates)
        note = str(entry.get("checked", "")).strip()
        min_chars = int(cfg["freshness"].get("min_checked_chars", 15))
        if reviewed and (len(note) < min_chars or PLACEHOLDER.match(note) or reviewed > today):
            reviewed = None
        candidates = [x for x in (last_git, reviewed) if x]
        last = max(candidates) if candidates else None
        age = (today - last).days if last else None
        files.append({"file": p.name, "last_change": last.isoformat() if last else None, "age_days": age,
                      "owner": entry.get("owner"),
                      "stale": age is None or age > stale_days})
    stale = sum(f["stale"] for f in files)
    share = stale / len(files) if files else 0.0
    return {"files": files, "stale_share": share, "max_stale_share": float(cfg["freshness"]["max_stale_share"]),
            "ok": share <= float(cfg["freshness"]["max_stale_share"])}


# ---------------------------------------------------------------- autonomy report
def autonomy_report(auto: dict, rows: list[dict], today: dt.date, min_hands_on: float = 0.0) -> list[dict]:
    """Per class only, never per person. Promotion needs min changes AND min weeks with no breach.
    Skills (v0.3.1): hands-on share = changes in the class made without an agent, over all changes in the
    class in the history. Below min_hands_on the class is flagged, so the team keeps doing some of this work itself."""
    min_changes = int(auto.get("promotion_min_changes", 30))
    min_weeks = int(auto.get("promotion_min_weeks", 6))
    min_report = int(auto.get("min_prs_to_report", 5))
    agent_rows = [r for r in rows if r.get("made_by") == "agent"]
    out = []
    for c in auto.get("classes", []):
        since = c.get("since")
        since_d = since if isinstance(since, dt.date) else (dt.date.fromisoformat(str(since)) if since else None)
        n = sum(1 for r in agent_rows if r.get("autonomy_class") == c.get("name")
                and (not since_d or (r.get("approved_at") and _parse_ts(r["approved_at"]).date() >= since_d)))
        weeks = ((today - since_d).days // 7) if since_d else 0
        lvl = effective_level(c)
        demoted = lvl < int(str(c.get("level", "L0")).lstrip("L"))
        ready = (not demoted) and n >= min_changes and weeks >= min_weeks
        in_class = [r for r in rows if r.get("autonomy_class") == c.get("name")]
        hands_on = (sum(1 for r in in_class if r.get("made_by") == "human") / len(in_class)) if in_class else None
        enough = len(in_class) >= min_report
        out.append({"class": c.get("name"), "level": f"L{lvl}", "level_name": LEVEL_NAMES.get(lvl), "demoted": demoted,
                    "promoter": c.get("promoter"), "sampler": c.get("sampler"),
                    "changes": n if n >= min_report else f"<{min_report}", "weeks": weeks, "promotion_ready": ready,
                    "hands_on_share": hands_on if enough else None,
                    "skill_flag": bool(enough and hands_on is not None and hands_on < min_hands_on)})
    return out


# ---------------------------------------------------------------- spend
def spend_report(usage_rows: list[dict], cards_dir: Path, alert_share: float = 0.8) -> list[dict]:
    totals: dict[str, float] = {}
    for r in usage_rows:
        totals[r.get("card", "").strip() or "(no card)"] = totals.get(r.get("card", "").strip() or "(no card)", 0.0) \
            + float(r.get("eur") or 0)
    out = []
    for card, eur in sorted(totals.items()):
        cap = None
        p = cards_dir / f"{card}.md"
        if p.exists():
            v = _card_fields(p.read_text(encoding="utf-8")).get("ai spend cap (eur)")
            try:
                cap = float(re.sub(r"[^\d.]", "", v)) if v else None
            except ValueError:
                cap = None
        status = "no cap" if cap is None else ("OVER" if eur > cap else ("ALERT" if eur >= alert_share * cap else "ok"))
        out.append({"card": card, "eur": round(eur, 2), "cap": cap, "status": status})
    return out


# ---------------------------------------------------------------- forecast
def forecast(rows: list[dict]) -> dict:
    spans: dict[str, list[dt.datetime]] = {}
    for r in rows:
        c = (r.get("card") or "").strip()
        if not c or not r.get("ready_at") or not r.get("approved_at"):
            continue
        spans.setdefault(c, []).extend([_parse_ts(r["ready_at"]), _parse_ts(r["approved_at"])])
    days = sorted(max(1, (max(v) - min(v)).days) for v in spans.values())
    if len(days) < 5:
        return {"cards": len(days), "p50": None, "p85": None}
    q = statistics.quantiles(days, n=20)
    return {"cards": len(days), "p50": statistics.median(days), "p85": q[16]}


# ---------------------------------------------------------------- CLI
def _today(arg: str | None) -> dt.date:
    return dt.date.fromisoformat(arg) if arg else dt.date.today()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="plumbline", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default="plumbline.toml")
    ap.add_argument("--version", action="version", version=f"plumbline kit v{__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("budget", help="compute the review budget cap")
    s.add_argument("--history", required=True, help="CSV of reviews (see examples/reviews.csv)")
    s.add_argument("--today")

    s = sub.add_parser("pr-check", help="check one pull request (class, card, size, budget, autonomy, hotfix)")
    s.add_argument("--event", required=True, help="GitHub pull_request event JSON, or gh pr view JSON")
    s.add_argument("--files", required=True, help="JSON from `gh pr view <n> --json files`")
    s.add_argument("--open-prs", help="JSON from `gh pr list --json number,isDraft,labels,reviewDecision,createdAt`")
    s.add_argument("--diff", help="unified diff from `gh pr diff <n>` (needed for test-weakening and cap-only checks)")
    s.add_argument("--cards", default=None, help="directory with outcome cards (default [outcome].cards_dir)")
    s.add_argument("--autonomy", default="autonomy.toml", help="autonomy table (default autonomy.toml)")
    s.add_argument("--context", help="context.json from `collect` (ready time, owner, commits, problems)")
    s.add_argument("--today")
    s.add_argument("--json", action="store_true", help="print the result as JSON")

    s = sub.add_parser("collect", help="read one pull request from GitHub for pr-check and approvals (needs gh)")
    s.add_argument("--repo", required=True, help="owner/name")
    s.add_argument("--pr", type=int, required=True)
    s.add_argument("--out", default=".plumbline", help="folder for the JSON files (default .plumbline)")

    s = sub.add_parser("approvals", help="are the human approvals this change needs there?")
    for arg in ("--event", "--files", "--reviews"):
        s.add_argument(arg, required=True)
    s.add_argument("--diff")
    s.add_argument("--cards", default=None)
    s.add_argument("--autonomy", default="autonomy.toml")
    s.add_argument("--context")
    s.add_argument("--today")

    s = sub.add_parser("codeowners", help="write CODEOWNERS from the risk rules (or --check it)")
    s.add_argument("--out", default=".github/CODEOWNERS")
    s.add_argument("--check", action="store_true", help="exit 1 when the file differs from the rules")

    s = sub.add_parser("rubber-stamp", help="flag approvals that were too fast (team totals)")
    s.add_argument("--history", required=True)
    s.add_argument("--re-review", action="store_true",
                   help="list flagged R2 changes for the R2 pool's re-review queue (PR numbers, never reviewers)")
    s.add_argument("--strict", action="store_true", help="exit 1 when the flagged share is over target")

    s = sub.add_parser("freshness", help="stale files in the context pack")
    s.add_argument("--dir")
    s.add_argument("--today")
    s.add_argument("--strict", action="store_true", help="exit 1 when the stale share is over target")

    s = sub.add_parser("export-reviews", help="write the review-history CSV from GitHub (needs the gh CLI)")
    s.add_argument("--repo", required=True, help="owner/name")
    s.add_argument("--days", type=int, default=42, help="merged in the last N calendar days (default 42)")
    s.add_argument("--out", default="reviews.csv")
    s.add_argument("--today")

    s = sub.add_parser("autonomy", help="per-class autonomy level, sampling and promotion readiness")
    s.add_argument("--file", default="autonomy.toml")
    s.add_argument("--history", help="reviews.csv with made_by and autonomy_class columns")
    s.add_argument("--today")

    s = sub.add_parser("spend", help="AI spend per card against the card's cap")
    s.add_argument("--usage", required=True, help="CSV with columns date,card,eur (from billing tagged by card)")
    s.add_argument("--cards", default=None)

    s = sub.add_parser("forecast", help="50%%/85%% ranges of card flow time (never a commitment)")
    s.add_argument("--history", required=True)

    s = sub.add_parser("baseline", help="weekly median wait to first review, for templates/baseline.md")
    s.add_argument("--history", required=True, help="reviews.csv from export-reviews")

    a = ap.parse_args(argv)
    cfg = load_config(a.config)
    cards_default = cfg.get("outcome", {}).get("cards_dir", "cards")

    if a.cmd == "budget":
        r = compute_budget(read_history(a.history), cfg, _today(a.today))
        print(f"Throughput: {r['throughput_per_day']:.1f} weighted changes verified per working day ({r['throughput_source']})")
        print(f"Target wait before review: {r['target_wait_days']} working day(s) = {r['target_wait_hours']:.0f} working hours")
        print(f"Review budget cap:         {r['cap']}   (configured now: {r['current_cap']}; "
              f"unsmoothed {r['raw_cap']}, floor {r['floor']}, moves at most "
              f"{cfg['budget'].get('max_step', 1)} a week)")
        if r["p85_wait_hours"] is not None:
            status = "OK" if r["wait_signal_ok"] else "OVER TARGET"
            print(f"85th-percentile wait before first review: {r['p85_wait_hours']:.1f} working hours  [{status}]")
        if r["cap"] != r["current_cap"]:
            print(f"-> Update [budget].current_cap to {r['cap']} in the evidence review. "
                  "A cap-only edit does not use the budget.")
        return 0

    if a.cmd == "pr-check":
        event = json.loads(Path(a.event).read_text(encoding="utf-8"))
        files = json.loads(Path(a.files).read_text(encoding="utf-8"))
        files = files.get("files", files) if isinstance(files, dict) else files
        open_prs = json.loads(Path(a.open_prs).read_text(encoding="utf-8")) if a.open_prs else None
        diff_text = Path(a.diff).read_text(encoding="utf-8") if a.diff else None
        auto = load_autonomy(Path(a.autonomy))
        extra = json.loads(Path(a.context).read_text(encoding="utf-8")) if a.context else {}
        extra["sampling_key"] = os.environ.get("PLUMBLINE_SAMPLING_KEY") or None
        if not extra["sampling_key"]:
            print("::notice::No PLUMBLINE_SAMPLING_KEY secret: spot-check sampling is predictable. Add the secret.",
                  file=sys.stderr)
        r = pr_check(event, files, open_prs, cfg, diff_text, a.cards or cards_default, auto, _today(a.today), extra)
        if a.json:
            print(json.dumps(r, indent=2))
        else:
            print(f"Risk class: {cname(r['class'])} | card: {r['card']} | counted lines: {r['lines']} (limit {r['limit'] or 'none'})"
                  + (f" | queue: {r['queue_load']}/{r['cap']}" if r["queue_load"] is not None else "")
                  + f" | budget weight: {r['weight']}")
            for n in r["notes"]:
                print(f"::notice::{n}")
            for e in r["errors"]:
                print(f"::error::{e}")
        return 0 if r["ok"] else 1

    if a.cmd == "collect":
        try:
            ctx = collect(a.repo, a.pr, a.out, cfg=cfg)
        except FileNotFoundError:
            print("collect needs the GitHub CLI (gh), logged in with read access to the repository.")
            return 2
        except subprocess.CalledProcessError as e:
            print(f"gh api failed: {(e.stderr or '').strip()}")
            return 2
        print(f"Collected pull request {a.pr} into {a.out}/" + (f" with {len(ctx['problems'])} problem(s)" if ctx["problems"] else ""))
        return 0

    if a.cmd == "approvals":
        event = json.loads(Path(a.event).read_text(encoding="utf-8"))
        files = json.loads(Path(a.files).read_text(encoding="utf-8"))
        files = files.get("files", files) if isinstance(files, dict) else files
        diff_text = Path(a.diff).read_text(encoding="utf-8") if a.diff else None
        extra = json.loads(Path(a.context).read_text(encoding="utf-8")) if a.context else {}
        extra["sampling_key"] = os.environ.get("PLUMBLINE_SAMPLING_KEY") or None
        res = pr_check(event, files, None, cfg, diff_text, a.cards or cards_default, load_autonomy(Path(a.autonomy)),
                       _today(a.today), extra)
        reviews = json.loads(Path(a.reviews).read_text(encoding="utf-8"))
        ap_r = approvals_check(res, event.get("pull_request", event), reviews, cfg)
        print(f"{cname(res['class'])}: needs {ap_r['required']} human approval(s); has "
              f"{len(ap_r['approvers'])} ({', '.join('@' + x for x in ap_r['approvers']) or 'none'})")
        for n in ap_r["notes"]:
            print(f"::notice::{n}")
        for e in ap_r["errors"]:
            print(f"::error::{e}")
        return 0 if ap_r["ok"] else 1

    if a.cmd == "codeowners":
        text = codeowners_text(cfg)
        if a.check:
            cur = Path(a.out).read_text(encoding="utf-8") if Path(a.out).exists() else ""
            if cur != text:
                print(f"{a.out} does not match the risk rules. Run: python tools/plumbline.py codeowners")
                return 1
            print(f"{a.out} matches the risk rules.")
            return 0
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(text, encoding="utf-8")
        print(f"Wrote {a.out}")
        return 0

    if a.cmd == "rubber-stamp":
        r = rubber_stamps(read_history(a.history), cfg)
        print(f"Approvals checked: {r['approvals']} | flagged: {len(r['flagged'])} ({r['share']:.0%}, target under {r['target_share']:.0%})")
        for c, n in sorted(r["by_class"].items()):
            print(f"  {c}: {n} flagged")
        if a.re_review:
            r2 = [f for f in r["flagged"] if f["class"] == "R2"]
            print("R2 re-review queue for the R2 pool (changes, not people):")
            for f in r2:
                print(f"  PR {f['pr']} ({f['lines']} lines): " + "; ".join(f["reasons"]))
        print("Team totals only. Discuss as a team pattern, never as an individual ranking.")
        return 1 if (a.strict and r["share"] > r["target_share"]) else 0

    if a.cmd == "freshness":
        r = freshness(a.dir or cfg["freshness"]["context_dir"], cfg, _today(a.today))
        for f in r["files"]:
            mark = "STALE" if f["stale"] else "ok   "
            age = f"{f['age_days']} days" if f["age_days"] is not None else "never committed or reviewed"
            print(f"  {mark} {f['file']:<20} {age:<28} owner: {f['owner'] or '-'}")
        print(f"Stale share: {r['stale_share']:.0%} (target at most {r['max_stale_share']:.0%})")
        return 1 if (a.strict and not r["ok"]) else 0

    if a.cmd == "export-reviews":
        since = _today(a.today) - dt.timedelta(days=a.days)
        try:
            rows = export_history(a.repo, since, cfg, auto=load_autonomy(Path("autonomy.toml")))
        except FileNotFoundError:
            print("export-reviews needs the GitHub CLI (gh), logged in with read access to the repository.")
            return 2
        except subprocess.CalledProcessError as e:
            print(f"gh api failed: {(e.stderr or '').strip()}")
            return 2
        write_history(rows, a.out)
        approved = sum(1 for r in rows if r["approved_at"])
        print(f"Wrote {len(rows)} merged pull requests ({approved} with a human approval) since {since} to {a.out}")
        return 0

    if a.cmd == "autonomy":
        auto = load_autonomy(Path(a.file))
        rows = read_history(a.history) if a.history else []
        rep = autonomy_report(auto, rows, _today(a.today), float(cfg.get("skills", {}).get("min_hands_on_share", 0)))
        if not rep:
            print(f"No autonomy classes in {a.file}: every agent change is at {lname(0)}.")
        for c in rep:
            ho = "-" if c["hands_on_share"] is None else f"{c['hands_on_share']:.0%}"
            print(f"  {c['class']:<20} {c['level_name']} ({c['level']}){' DEMOTED' if c['demoted'] else ''} | changes "
                  f"{c['changes']!s} | weeks {c['weeks']} | promotion ready: {'yes' if c['promotion_ready'] else 'no'} "
                  f"| hands-on {ho}{' SKILL CHECK' if c['skill_flag'] else ''} "
                  f"| promoter {c['promoter'] or '-'} | sampler {c['sampler'] or '-'}")
        print("Per class only. Promotion needs the minimum changes AND weeks with no breach. "
              "SKILL CHECK: the team made too little of this work without an agent; plan some hands-on changes.")
        return 0

    if a.cmd == "spend":
        rows = read_history(a.usage)
        for r in spend_report(rows, Path(a.cards or cards_default)):
            cap = f"{r['cap']:.0f}" if r["cap"] is not None else "-"
            print(f"  {r['card']:<12} EUR {r['eur']:>9.2f} / cap {cap:>6}  {r['status']}")
        print("Alert at 80% of a card's cap. No hard stop: an alert makes the card a kill-or-extend candidate.")
        return 0

    if a.cmd == "baseline":
        weeks = review_baseline(read_history(a.history), cfg)
        print("Review numbers per week (merged changes, by the week they became ready), for your baseline record.")
        print("| Week of | Changes | With a first review | Median wait to first review |")
        print("| --- | --- | --- | --- |")
        for w in weeks:
            med = ("-" if w["median_wait_hours"] is None
                   else f"{w['median_wait_hours']:.1f} working hours ({w['median_wait_days']:.1f} working days)")
            print(f"| {w['week']} | {w['changes']} | {w['reviewed']} | {med} |")
        return 0

    if a.cmd == "forecast":
        r = forecast(read_history(a.history))
        if r["p50"] is None:
            print(f"Only {r['cards']} finished cards in the history: need at least 5 for a range.")
        else:
            print(f"Card flow time over {r['cards']} cards: 50% within {r['p50']:.0f} days, 85% within {r['p85']:.0f} days.")
            print("A range from past cards, never a commitment.")
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
