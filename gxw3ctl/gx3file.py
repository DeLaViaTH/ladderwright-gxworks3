"""Offline read-only `.gx3` reader (U-15, M2).

The `.gx3` archive is a ZIP containing configuration XML and SQLite databases.
This module extracts selected databases to a cache under the state dir and
reads them read-only; it never writes to the `.gx3` and never needs GX Works3.

* ``config()`` — !!Config.xml (unit/unit id/title)
* ``progress()`` — ConvertData/Progress.txt errors/warnings/stages
* ``device_comments()`` — ``*_DC.db`` DEVICE_DATA + COMMENT_DATA
* ``labels()`` — ``LabelData.db`` RowTbl/ColumnDataTbl rows (with a ``mapped``
  class/name/data-type-id view when columns 1/2/3 are present)
* ``programs()`` — ``*_LDDB.db`` LadderBlocks (``V1:`` DSL) + ``*_MilDB.db``

The `*_DC.db` device-comment layout was verified read-only by E4b on 1.130
FX5U (update/insert/delete rows are reflected in GX's export).  U-15 run
``live_u15_reader`` verified the ``LabelData`` column roles on 1.130 for ST
local labels (column 1 class string, 2 name, 3 data-type id) and the LDDB
layout (blocks = live ``read_ladder`` rungs); the V1 DSL itself is still an
opaque readback oracle.  Unknown schemas raise ``GX3_SCHEMA_UNSUPPORTED``
instead of guessing.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import sqlite3
import tempfile
import zipfile

from . import state
from .errors import EXIT_REFUSED, Gx3Error

DEV_PREFIX = {
    1: "M", 2: "SM", 16: "X", 17: "Y", 32: "D", 33: "SD", 48: "W", 66: "T",
}
BIT_FAMILIES = {"X", "Y", "M", "L", "B", "SM"}
SCHEMA = "gx3.reader/1"


class Gx3Reader:
    def __init__(self, path, *, cache_dir=None, force_reunpack=False):
        self.path = os.path.abspath(path)
        if not os.path.isfile(self.path):
            raise Gx3Error("NOT_FOUND", "archive not found: %s" % self.path,
                           stage="offline", exit_code=EXIT_REFUSED)
        self.cache_dir = cache_dir
        self.force_reunpack = force_reunpack
        try:
            self.zf = zipfile.ZipFile(self.path)
        except (zipfile.BadZipFile, OSError) as exc:
            raise Gx3Error("GX3_SCHEMA_UNSUPPORTED", "not a .gx3 ZIP archive: %s" % exc,
                           stage="offline", exit_code=EXIT_REFUSED)
        self.names = self.zf.namelist()
        self._unpacked = None

    def close(self):
        try:
            self.zf.close()
        except Exception:  # noqa: BLE001
            pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # -- archive helpers ----------------------------------------------------
    def _member(self, suffix=None, exact=None):
        for name in self.names:
            if exact and name == exact:
                return name
            if suffix and name.endswith(suffix):
                return name
        return None

    def _read_text(self, name):
        if name is None:
            return None
        raw = self.zf.read(name)
        return raw.decode("utf-16") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") \
            else raw.decode("utf-8-sig", errors="replace")

    def _cache_path(self):
        if self.cache_dir:
            return self.cache_dir
        digest = hashlib.sha256(self.path.encode("utf-8")).hexdigest()[:16]
        st = os.stat(self.path)
        base = os.path.join(state.work_root(), "gx3cache", digest,
                            "%d_%d" % (st.st_mtime_ns, st.st_size))
        return base

    def _unpack(self, members):
        """Extract the given members into the cache (read-only usage)."""
        target = self._cache_path()
        os.makedirs(target, exist_ok=True)
        for name in members:
            dest = os.path.join(target, os.path.basename(name))
            if self.force_reunpack or not os.path.isfile(dest):
                state.write_bytes(dest, self.zf.read(name))
        self._unpacked = target
        return target

    def _sqlite(self, member):
        if member is None:
            return None
        target = self._unpack([member])
        path = os.path.join(target, os.path.basename(member)).replace("\\", "/")
        try:
            con = sqlite3.connect("file:%s?mode=ro" % path, uri=True)
        except sqlite3.Error as exc:
            raise Gx3Error("GX3_SCHEMA_UNSUPPORTED", "cannot open %s: %s" % (member, exc),
                           stage="offline", exit_code=EXIT_REFUSED)
        return con

    @staticmethod
    def _tables(con):
        return [r[0] for r in con.execute(
            "select name from sqlite_master where type='table'")]

    # -- public sections ----------------------------------------------------
    def config(self):
        name = self._member(exact="!!Config.xml") or self._member(exact="Config.xml")
        text = self._read_text(name)
        if text is None:
            raise Gx3Error("GX3_SCHEMA_UNSUPPORTED", "Config.xml missing",
                           stage="offline", exit_code=EXIT_REFUSED)
        import re
        attrs = {}
        match = re.search(r"<Config\b([^>]*)>", text)
        if match:
            attrs = dict(re.findall(r"(\w+)\s*=\s*\"([^\"]*)\"", match.group(1)))
        return {"member": name, "unit": attrs.get("Unit"), "unit_id": attrs.get("UnitId"),
                "title": attrs.get("Title"), "attrs": attrs}

    def progress(self):
        from . import fingerprint as fp
        if self._member(exact=fp.PROGRESS_NAME) is None:
            raise Gx3Error("GX3_SCHEMA_UNSUPPORTED", "ConvertData/Progress.txt missing",
                           stage="offline", exit_code=EXIT_REFUSED)
        return fp._read_progress(self.zf)

    def device_comments(self):
        member = self._member(suffix="_DC.db")
        if member is None:
            return {"member": None, "devices": 0, "comments": 0, "rows": [],
                    "note": "no *_DC.db member"}
        con = self._sqlite(member)
        try:
            tables = self._tables(con)
            if "DEVICE_DATA" not in tables or "COMMENT_DATA" not in tables:
                raise Gx3Error("GX3_SCHEMA_UNSUPPORTED",
                               "%s has no DEVICE_DATA/COMMENT_DATA" % member,
                               stage="offline", exit_code=EXIT_REFUSED)
            rows = con.execute(
                "select d.DevCode, d.DevNoHigh, d.DevNoLow, d.BitNo, c.CmtNo, c.CmtData "
                "from DEVICE_DATA d join COMMENT_DATA c on c.DeviceSEQ = d.SEQ "
                "where c.CmtData is not null order by d.DevCode, d.DevNoHigh, d.DevNoLow, d.BitNo"
            ).fetchall()
        finally:
            con.close()
        out = []
        for code, high, low, bit, cmtno, text in rows:
            prefix = DEV_PREFIX.get(int(code))
            number = (int(high or 0) << 16) | int(low or 0)
            if prefix and prefix in BIT_FAMILIES:
                device = "%s%d" % (prefix, number)
                if bit:
                    device += ".%d" % int(bit)
            elif prefix:
                device = "%s%d" % (prefix, number)
            else:
                device = "DEV%d:%d.%d" % (int(code), number, int(bit or 0))
            out.append({"device": device, "dev_code": int(code), "number": int(cmtno) + 1,
                        "comment": str(text)})
        return {"member": member, "device_rows": len(out), "comments": len(out),
                "rows": out,
                "note": "DB CmtNo 6 maps to the XML comment number 7; layout verified on "
                        "1.130 FX5U (E4b: row update/insert/delete shown in GX export; "
                        "DelFlag=1 is NOT honored)"}

    def labels(self):
        member = self._member(exact="LabelData.db")
        if member is None:
            return {"member": None, "rows": [], "note": "no LabelData.db"}
        con = self._sqlite(member)
        try:
            tables = self._tables(con)
            if "RowTbl" not in tables or "ColumnDataTbl" not in tables:
                raise Gx3Error("GX3_SCHEMA_UNSUPPORTED",
                               "LabelData.db has an unknown layout",
                               stage="offline", exit_code=EXIT_REFUSED)
            rows = con.execute(
                "select r.LabelID, r.RowID, r.RowNo, r.VarType, l.LabelTypeID "
                "from RowTbl r left join LabelTbl l on l.LabelID = r.LabelID "
                "order by r.LabelID, r.RowID").fetchall()
            columns = con.execute(
                "select LabelID, RowID, ColumnID, ColumnStrValue, ColumnIntValue "
                "from ColumnDataTbl").fetchall()
        finally:
            con.close()
        values = {}
        for label_id, row_id, column_id, text_value, int_value in columns:
            values.setdefault((label_id, row_id), {})[str(column_id)] = (
                text_value if text_value not in (None, "") else int_value)
        result = []
        for label_id, row_id, row_no, var_type, label_type in rows:
            row_values = values.get((label_id, row_id), {})
            mapped = None
            if all(str(col) in row_values for col in (1, 2, 3)):
                mapped = {"class": row_values.get("1"),
                          "name": row_values.get("2"),
                          "data_type_id": row_values.get("3")}
            result.append({"label_id": label_id, "row_id": row_id, "row_no": row_no,
                           "var_type": var_type, "label_type_id": label_type,
                           "mapped": mapped, "values": row_values})
        return {"member": member, "rows": result,
                "note": "1.130 FX5U: column 1 class, 2 name, 3 data-type id "
                        "(verified for ST-local labels, LabelType 5126); other label "
                        "types keep the raw column dump"}

    def programs(self):
        member = self._member(suffix="_LDDB.db")
        if member is None:
            return {"member": None, "blocks": [], "mil": [], "note": "no *_LDDB.db"}
        con = self._sqlite(member)
        try:
            tables = self._tables(con)
            if "LadderBlocks" not in tables:
                raise Gx3Error("GX3_SCHEMA_UNSUPPORTED",
                               "LDDB has no LadderBlocks table",
                               stage="offline", exit_code=EXIT_REFUSED)
            blocks = con.execute(
                "select id, pos, blocktype, data, rowsize, translated from LadderBlocks "
                "order by pos").fetchall()
        finally:
            con.close()
        mil = []
        mil_member = self._member(suffix="_MilDB.db")
        if mil_member:
            con = self._sqlite(mil_member)
            try:
                if "MIL" in self._tables(con):
                    mil = con.execute("select id, pos, data from MIL order by pos").fetchall()
            finally:
                con.close()
        return {
            "member": member,
            "blocks": [{"id": r[0], "pos": r[1], "blocktype": r[2], "data": r[3],
                        "rowsize": r[4], "translated": r[5]} for r in blocks],
            "mil": [{"id": r[0], "pos": r[1], "data": r[2]} for r in mil],
            "note": "1.130 FX5U: LadderBlocks row count matches live read_ladder "
                    "rungs; V1: DSL is an opaque readback oracle, never used for authoring",
        }

    def summary(self):
        result = {"schema": SCHEMA, "path": self.path, "members": len(self.names),
                  "sha256": state.sha256_file(self.path)}
        try:
            result["config"] = self.config()
        except Gx3Error as exc:
            result["config_error"] = str(exc)
        try:
            result["progress"] = self.progress()
        except Gx3Error as exc:
            result["progress_error"] = str(exc)
        for key in ("_DC.db", "LabelData.db", "_LDDB.db", "_STDB.db"):
            result[key] = sum(1 for n in self.names if n.endswith(key))
        return result
