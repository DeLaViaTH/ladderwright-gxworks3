"""E4b live (U-13, M1): row-level `_DC.db` device-comment editing.

Cases on copies made from the GX-saved E4a work copy (original sample never
touched):
  A. update an existing comment text in COMMENT_DATA (D100)
  B. insert rows: new device D101 + comment, and re-add SM0 comment (device
     row 1 exists without a comment row after the E4a merge/remove)
  C. set DelFlag=1 on the D100 comment row

Each case: edit `*_DC.db` inside the archive, repack, open in GX Works3 and read
device comments back via export.  Also records the offline reader and the DB
rows after GX has loaded/saved the file.
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
import zipfile
from contextlib import contextmanager

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from gxw3ctl import gate, state  # noqa: E402
from gxw3ctl.api import GxWorks3  # noqa: E402
from gxw3ctl.errors import Gx3Error  # noqa: E402
from gxw3ctl.host import Host  # noqa: E402
from gxw3ctl.gx3file import Gx3Reader  # noqa: E402

RUN = time.strftime("%Y%m%dT%H%M%S")
WORK = os.path.join(ROOT, "tests", "work", "live_e4b", RUN)
RESULTS = os.path.join(WORK, "results.json")
SOURCE = os.path.join(ROOT, "tests", "work", "live_e1_e4a", "e4a_comments.gx3")


@contextmanager
def own_gx(tag="e4b"):
    host = Host(use_env_port=False, log=os.path.join(WORK, tag + ".log"))
    gx = GxWorks3(host=host)
    try:
        yield gx
    finally:
        try:
            gx.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            host.close()
        except Exception:  # noqa: BLE001
            pass


def _db_member(path):
    with zipfile.ZipFile(path) as zf:
        members = [n for n in zf.namelist() if n.endswith("_DC.db")]
        if not members:
            raise RuntimeError("no *_DC.db member")
        return members[0], zf.read(members[0])


def extract_db(path):
    member, raw = _db_member(path)
    tmp = tempfile.mkdtemp(prefix="e4b_")
    db = os.path.join(tmp, "dc.db")
    with open(db, "wb") as fh:
        fh.write(raw)
    return member, db


def repack(src, dst, member, db_bytes):
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(
            dst, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            buf = zin.read(item.filename)
            if item.filename == member:
                buf = db_bytes
            zout.writestr(item, buf)


def export_comments(path):
    with own_gx() as gx:
        project = gx.open(path)
        try:
            flags = project.flags()
            try:
                text = project.export_xml_text()
                comments = gate.device_comments(text)
                out = {"flags": flags, "D100": comments.get("D100"),
                       "SM0": comments.get("SM0"), "D101": comments.get("D101"),
                       "count": len(comments)}
            except Gx3Error as exc:
                out = {"flags": flags, "code": exc.code,
                       "message": str(exc)[:400],
                       "receipt": getattr(exc, "receipt", None)}
        finally:
            try:
                project.close()
            except Exception:  # noqa: BLE001
                pass
    return out


def offline_comments(path):
    with Gx3Reader(path) as archive:
        off = archive.device_comments()
    return {"D100": next((r["comment"] for r in off["rows"] if r["device"] == "D100"), None),
            "SM0": next((r["comment"] for r in off["rows"] if r["device"] == "SM0"), None),
            "D101": next((r["comment"] for r in off["rows"] if r["device"] == "D101"), None),
            "count": off["comments"]}


def case_files(name):
    copy = os.path.join(WORK, name + ".gx3")
    shutil.copy2(SOURCE, copy)
    member, db = extract_db(copy)
    return copy, member, db


def main():
    os.makedirs(WORK, exist_ok=True)
    results = {"ts": state.now_iso(), "engine": "GX Works3 1.130.0.1 / FX5U",
               "source": SOURCE, "cases": {}}
    if not os.path.isfile(SOURCE):
        results["blocked"] = "source copy missing: %s" % SOURCE
        state.write_json(RESULTS, results)
        print(json.dumps(results))
        return
    results["source_sha"] = state.sha256_file(SOURCE)

    # Case A: update existing D100 comment text.
    copy, member, db = case_files("A_update")
    con = sqlite3.connect(db)
    row = con.execute(
        "select c.SEQ, c.CmtData from COMMENT_DATA c join DEVICE_DATA d "
        "on c.DeviceSEQ=d.SEQ where d.DevCode=32 and d.DevNoLow=100 and d.BitNo=0"
    ).fetchone()
    cur = con.execute("update COMMENT_DATA set CmtData=? where DeviceSEQ=(select SEQ "
                      "from DEVICE_DATA where DevCode=32 and DevNoLow=100 and BitNo=0)",
                      ("E4B ROW EDIT",))
    con.commit()
    con.close()
    with open(db, "rb") as fh:
        edited = fh.read()
    work = os.path.join(WORK, "A_update_rowedit.gx3")
    repack(copy, work, member, edited)
    results["cases"]["A_update"] = {
        "member": member, "db_rows_updated": cur.rowcount,
        "row_before": list(row), "before_export": export_comments(copy),
        "offline_after_edit": offline_comments(work),
        "after_open_export": export_comments(work),
        "copy_sha": state.sha256_file(copy), "worked_sha": state.sha256_file(work)}

    # Case B: insert new device row D101 + comment; re-add SM0 comment.
    copy, member, db = case_files("B_insert")
    con = sqlite3.connect(db)
    dev_max = con.execute("select max(SEQ) from DEVICE_DATA").fetchone()[0]
    cmt_max = con.execute("select max(SEQ) from COMMENT_DATA").fetchone()[0]
    sm0_seq = con.execute(
        "select SEQ from DEVICE_DATA where DevCode=2 and DevNoLow=0 and BitNo=0"
    ).fetchone()[0]
    new_dev = dev_max + 1
    c1 = cmt_max + 1
    c2 = cmt_max + 2
    con.execute("insert into DEVICE_DATA (SEQ, DevCode, ExtCode, ExtNo, IsLocal, "
                "DevNoHigh, DevNoLow, BitNo) values (?, ?, 0, 0, 0, 0, 101, 0)",
                (new_dev, 32))
    con.execute("insert into COMMENT_DATA (SEQ, DeviceSEQ, CmtNo, CmtData, DelFlag) "
                "values (?, ?, 6, ?, NULL)", (c1, new_dev, "E4B ADD D101"))
    con.execute("insert into COMMENT_DATA (SEQ, DeviceSEQ, CmtNo, CmtData, DelFlag) "
                "values (?, ?, 6, ?, NULL)", (c2, sm0_seq, "E4B ADD SM0"))
    con.commit()
    con.close()
    with open(db, "rb") as fh:
        edited = fh.read()
    work = os.path.join(WORK, "B_insert_rowedit.gx3")
    repack(copy, work, member, edited)
    results["cases"]["B_insert"] = {
        "member": member, "new_device_seq": new_dev, "comment_seqs": [c1, c2],
        "sm0_device_seq": sm0_seq,
        "before_export": export_comments(copy),
        "offline_after_edit": offline_comments(work),
        "after_open_export": export_comments(work),
        "copy_sha": state.sha256_file(copy), "worked_sha": state.sha256_file(work)}

    # Case C: DelFlag=1 on D100 comment row.
    copy, member, db = case_files("C_delflag")
    con = sqlite3.connect(db)
    cur = con.execute("update COMMENT_DATA set DelFlag=1 where DeviceSEQ=(select SEQ "
                      "from DEVICE_DATA where DevCode=32 and DevNoLow=100 and BitNo=0)")
    con.commit()
    con.close()
    with open(db, "rb") as fh:
        edited = fh.read()
    work = os.path.join(WORK, "C_delflag_rowedit.gx3")
    repack(copy, work, member, edited)
    results["cases"]["C_delflag"] = {
        "member": member, "db_rows_updated": cur.rowcount,
        "before_export": export_comments(copy),
        "offline_after_edit": offline_comments(work),
        "after_open_export": export_comments(work),
        "copy_sha": state.sha256_file(copy), "worked_sha": state.sha256_file(work)}

    # Case D: delete the D100 comment row (GX's own explicit remove left the
    # device row in place and deleted only the comment row; verify that shape).
    copy, member, db = case_files("D_delete")
    con = sqlite3.connect(db)
    dev_seq = con.execute(
        "select SEQ from DEVICE_DATA where DevCode=32 and DevNoLow=100 and BitNo=0"
    ).fetchone()[0]
    cur = con.execute("delete from COMMENT_DATA where DeviceSEQ=?", (dev_seq,))
    con.commit()
    con.close()
    with open(db, "rb") as fh:
        edited = fh.read()
    work = os.path.join(WORK, "D_delete_rowedit.gx3")
    repack(copy, work, member, edited)
    results["cases"]["D_delete"] = {
        "member": member, "db_rows_deleted": cur.rowcount,
        "device_seq": dev_seq,
        "before_export": export_comments(copy),
        "offline_after_edit": offline_comments(work),
        "after_open_export": export_comments(work),
        "copy_sha": state.sha256_file(copy), "worked_sha": state.sha256_file(work)}

    results["source_sha_after"] = state.sha256_file(SOURCE)
    state.write_json(RESULTS, results)
    print(json.dumps({"results": RESULTS, "keys": sorted(results)},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
