"""Loads the raw SQL statements of db/crud/*.sql by their '-- @TAG'.

The CRUD files are the single source of the SQL: the routes run exactly
the statements that are documented and demoed there, never a copy.
Same block format as Yusuf's participation_crud_demo.py: a '-- @TAG' line
starts a statement, comment lines are skipped and the statement ends at
the first line ending with ';'.
"""
import re
from functools import lru_cache
from pathlib import Path

CRUD_DIR = Path(__file__).resolve().parent.parent / "db" / "crud"
_TAG = re.compile(r"--\s*@(\S+)")


@lru_cache(maxsize=None)
def load(filename):
    """Return {tag: sql} for every '-- @TAG' block of db/crud/<filename>."""
    stmts, tag, buf = {}, None, []
    for line in (CRUD_DIR / filename).read_text(encoding="utf-8").splitlines():
        m = _TAG.match(line)
        if m:
            tag, buf = m.group(1), []
            continue
        if tag is None or line.lstrip().startswith("--"):
            continue
        buf.append(line)
        if line.rstrip().endswith(";"):
            stmts[tag] = "\n".join(buf).strip().rstrip(";")
            tag = None
    return stmts
