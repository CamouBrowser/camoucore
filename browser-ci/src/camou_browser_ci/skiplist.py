"""The skiplist and the shards, as a browser's pytest plugin applies them.

Standalone (stdlib, plus PyYAML to read the list), and needing no configured
Browser: the plugins import it from inside the Playwright suite's own
interpreter, where nothing but this package is on the path
(junit.run_pytest puts it there).

`ci/skiplist.yml` deselects, rather than xfails, the tests a browser cannot pass
by design, so they stay out of the totals and the pass rate means something.
`CI_SHARD=i/n` keeps a deterministic slice, hashed by node id, so a shard's
contents do not shift when upstream adds a test in the middle of a file.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Dict, List, Optional, Tuple

SKIPLIST_ENV = "CI_SKIPLIST"
SHARD_ENV = "CI_SHARD"


def skiplist_path(path: Optional[Path] = None, *, default: Optional[Path] = None) -> Path:
    """Where the skiplist is read from: `path`, else $CI_SKIPLIST, else `default`."""
    if path is not None:
        return path
    # Path("") is Path("."), which exists and is a directory -- so an unset
    # CI_SKIPLIST must be treated as unset, not as a path.
    override = os.environ.get(SKIPLIST_ENV, "").strip()
    if override:
        return Path(override)
    if default is None:
        raise RuntimeError(f"no skiplist: set {SKIPLIST_ENV}")
    return default


def load_skiplist(
    path: Optional[Path] = None, *, default: Optional[Path] = None, label: str = "ci"
) -> List[Dict[str, str]]:
    path = skiplist_path(path, default=default)
    if not path.is_file():
        print(f"{label}: skiplist not found at {path}; running with no skips")
        return []
    try:
        import yaml
    except ImportError as exc:  # pragma: no cover -- environment problem
        raise RuntimeError(
            "PyYAML is missing from the interpreter running this suite, so "
            f"{path} cannot be read. Refusing to continue: without the skiplist "
            "the tests the browser cannot pass by design would run and fail, "
            "which looks like a broken browser rather than a broken environment."
        ) from exc

    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    entries = []
    for entry in data.get("skip") or []:
        if not isinstance(entry, dict):
            continue
        if not str(entry.get("reason", "")).strip():
            # Mirrors summarize.py, which fails the run on an unreasoned
            # entry. Ignoring it here would let one skip tests silently.
            raise RuntimeError(f"skiplist entry has no reason: {entry!r}")
        entries.append(entry)
    return entries


def skip_reason(nodeid: str, entries: List[Dict[str, str]]) -> Optional[str]:
    """The reason this node id is skipped, or None to run it."""
    # Node ids arrive as `...[firefox]`; matching the bare id too keeps a `test:`
    # entry copied from a failure report from being a silent no-op.
    base = nodeid.partition("[")[0]
    # pytest node ids are posix-style even on Windows.
    for entry in entries:
        if "module" in entry:
            module = str(entry["module"]).lstrip("./")
            if nodeid.startswith(module + "::") or nodeid == module:
                return str(entry["reason"])
        elif "test" in entry:
            target = str(entry["test"]).lstrip("./")
            if nodeid == target or base == target:
                return str(entry["reason"])
        elif "pattern" in entry:
            if str(entry["pattern"]) in nodeid:
                return str(entry["reason"])
    return None


def parse_shard(raw: Optional[str]) -> Optional[Tuple[int, int]]:
    """"3/6" -> (3, 6). One-based, like every CI UI that will display it."""
    if not raw:
        return None
    try:
        index, _, total = raw.partition("/")
        shard, count = int(index), int(total)
    except ValueError:
        raise RuntimeError(f"a shard must look like '3/6', got {raw!r}") from None
    if not (1 <= shard <= count):
        raise RuntimeError(f"shard {raw!r} is out of range")
    return shard, count


def shard_of(nodeid: str, count: int) -> int:
    """Stable one-based shard for a node id.

    Hashed rather than positional: adding a test in the middle of a file must
    not reshuffle which shard every later test lands in.
    """
    digest = hashlib.sha256(nodeid.encode("utf-8")).digest()
    return (int.from_bytes(digest[:8], "big") % count) + 1
