"""E4b probe: dump `*_DC.db` schema / sample rows from a .gx3 archive (read-only).

Usage: python tools/probe_e4b_dc.py [path.gx3]
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
        ROOT, "tests", "archive", "sample_FX5U.gx3")
    out = {"path": path, "dbs": []}
    tmp = tempfile.mkdtemp(prefix="e4b_")
    with zipfile.ZipFile(path) as zf:
        names = [n for n in zf.namelist() if n.lower().endswith(".db")]
        out["db_members"] = [{"name": n, "size": zf.getinfo(n).file_size} for n in names]
        for i, name in enumerate(names):
            if not name.endswith("_DC.db"):
                continue
            db = os.path.join(tmp, "dc_%d.db" % i)
            with open(db, "wb") as fh:
                fh.write(zf.read(name))
            con = sqlite3.connect("file:%s?mode=ro" % db, uri=True)
            info = {"member": name, "tables": []}
            for (table,) in con.execute(
                    "select name from sqlite_master where type in ('table','view') "
                    "order by name").fetchall():
                cols = con.execute('pragma table_info("%s")' % table).fetchall()
                count = con.execute('select count(*) from "%s"' % table).fetchone()[0]
                sample = con.execute('select * from "%s" limit 3' % table).fetchall()
                info["tables"].append({
                    "name": table, "rows": count,
                    "columns": [{"name": c[1], "type": c[2], "notnull": c[3],
                                 "pk": c[5]} for c in cols],
                    "sample": [list(map(str, r)) for r in sample]})
            con.close()
            out["dbs"].append(info)
    state = os.path.join(ROOT, "tests", "work", "e4b_schema.json")
    os.makedirs(os.path.dirname(state), exist_ok=True)
    with open(state, "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, indent=2)
    print(json.dumps({"output": state, "dbs": [d["member"] for d in out["dbs"]]},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
