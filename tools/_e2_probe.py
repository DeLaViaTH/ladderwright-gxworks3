"""Offline build check for the E2 payload shape (no GX needed)."""
import os, sys, xml.etree.ElementTree as ET
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from gxw3ctl import authoring, validators, gate

NS_TC6 = "http://www.plcopen.org/xml/tc6_0201"
NS_MM = "http://www.mitsubishielectric.com/xml/"
EXPORT = os.path.join(ROOT, "tests", "work", "live_e1_e4a",
                      "run_apply_noprm_20261226T152252", "export_before.xml")
text, enc = authoring.read_xml(EXPORT)
print("export encoding:", enc, "chars:", len(text))
print("pous:", sorted(gate.pous(text)))

decl_spec = {"name": "FB_E2", "pou_type": "function_block", "language": "st",
             "local_labels": [{"name": "iVal", "data_type": "BOOL", "class": "VAR_INPUT"},
                              {"name": "oVal", "data_type": "BOOL", "class": "VAR_OUTPUT"}],
             "st_text": "oVal := iVal;"}
decl_payload = authoring.build_import(text, {"pous": [decl_spec]})
print("decl payload bytes:", len(decl_payload))
decl_text = decl_payload.decode("utf-16")
rep = validators.validate_export(decl_text)
print("decl validator:", rep["ok"], rep["errors"], [(f["code"], f["severity"]) for f in rep["findings"]][:5])

call_list = [";*;FB BLK START", "LD SM400", "OUT FB_E2_1.EN", "LD X0",
             "OUT FB_E2_1.iVal", "FBCALL FB_E2 (FB_E2_1)", "EN IN:BOOL",
             "iVal IN:BOOL", "ENO OUT:BOOL", "oVal OUT:BOOL", ";*;FB BLK END",
             "LD FB_E2_1.oVal", "OUT M0", "END"]

# synthetic export that already contains the FB declaration (so the label type is known)
decl_root = ET.fromstring(decl_text.lstrip("\ufeff"))
proj = ET.fromstring(text.lstrip("\ufeff"))
ns = {"p": NS_TC6}
pous = proj.find("./p:types/p:pous", ns)
for pou in decl_root.findall("./p:types/p:pous/p:pou", ns):
    pous.append(pou)
ET.register_namespace("", NS_TC6)
ET.register_namespace("html", "http://www.w3.org/1999/xhtml")
synth_text = ET.tostring(proj, encoding="unicode")
print("synth pous:", sorted(gate.pous(synth_text)))

call_payload = authoring.build_pou_update_import(
    synth_text, "ProgPou", call_list,
    [{"name": "FB_E2_1", "data_type": "FB_E2", "class": "VAR"}], allow_fb_call=True)
call_text = call_payload.decode("utf-16")
rep2 = validators.validate_export(call_text)
print("call validator:", rep2["ok"], rep2["errors"], [(f["code"], f["severity"]) for f in rep2["findings"]][:8])
print(gate.pous(call_text))

# combined same-import payload: caller payload + FB declaration POU + FBFILE folder metadata
call_root = ET.fromstring(call_text.lstrip("\ufeff"))
cpous = call_root.find("./p:types/p:pous", ns)
for index, pou in enumerate(decl_root.findall("./p:types/p:pous/p:pou", ns)):
    cpous.insert(index, pou)
ET.register_namespace("", NS_TC6)
ET.register_namespace("html", "http://www.w3.org/1999/xhtml")
folders = None
for data in call_root.findall("./p:addData/p:data", ns):
    if data.get("name", "").endswith("projectFolders"):
        folders = data
print("folders before:", ET.tostring(folders, encoding="unicode") if folders is not None else None)
if folders is None:
    add = call_root.find("./p:addData", ns)
    if add is None:
        add = ET.SubElement(call_root, "{%s}addData" % NS_TC6)
    data = ET.SubElement(add, "{%s}data" % NS_MM,
                         {"name": NS_MM + "projectFolders", "handleUnknown": "implementation"})
    folders = data
ET.SubElement(folders, "{%s}folder" % NS_MM, {"name": "FBFILE", "type": "functionBlock",
                                              "functionBlockType": "subroutine"})
combined = ET.tostring(call_root, encoding="utf-16", xml_declaration=True)
combined_text = combined.decode("utf-16")
rep3 = validators.validate_export(combined_text)
print("combined validator:", rep3["ok"], rep3["errors"], [(f["code"], f["severity"]) for f in rep3["findings"]][:8])
print("combined pous:", sorted(gate.pous(combined_text)))
outdir = os.path.join(ROOT, "tests", "work", "e2_probe")
os.makedirs(outdir, exist_ok=True)
open(os.path.join(outdir, "decl.xml"), "wb").write(decl_payload)
open(os.path.join(outdir, "call.xml"), "wb").write(call_payload)
open(os.path.join(outdir, "combined.xml"), "wb").write(combined)
print("written", outdir)
