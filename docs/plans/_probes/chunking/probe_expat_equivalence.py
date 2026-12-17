"""Probe (registers, verify attempt 2, V1-1 fix): load_svd parses with raw pyexpat + TreeBuilder. For valid files it
must give exactly the model an ElementTree parse gives, and the same model in every encoding expat reads natively:
comments, processing instructions and CDATA inside text elements, whitespace/CRLF around numbers, char references,
extra attributes, the CMSIS xmlns:xs schema attributes, prolog comments/PIs, BOMs (UTF-8, UTF-16 LE/BE) and declared
UTF-8 / UTF-16 / ISO-8859-1 / windows-1252 / none. Exit 0 = correct, 1 = defect."""
import codecs
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
try:
    from ingest import svd
except Exception as exc:  # noqa: BLE001
    print(f"DEFECT: cannot import ingest.svd: {type(exc).__name__}: {exc}")
    sys.exit(1)

BASE = ('<device schemaVersion="1.1" xmlns:xs="http://www.w3.org/2001/XMLSchema-instance" '
        'xs:noNamespaceSchemaLocation="CMSIS-SVD.xsd">\n'
        '<name>Dév</name><version>1</version><vendor>V &amp; Co</vendor><size>32</size><resetValue>0</resetValue>\n'
        '<peripherals><peripheral><name>P</name><groupName>G</groupName><baseAddress>0x40000000</baseAddress>'
        '<description>p µs</description>\n<registers><cluster><name>C[%s]</name><addressOffset>0x10</addressOffset>'
        '<dim>2</dim><dimIncrement>0x20</dimIncrement>\n<register><name>R%s</name><description>X</description>'
        '<addressOffset>0</addressOffset><dim>2</dim><dimIncrement>4</dimIncrement>\n<fields><field><name>F</name>'
        '<description>d</description><bitOffset>0</bitOffset><bitWidth>2</bitWidth>\n<enumeratedValues>'
        '<enumeratedValue><name>E</name><value>#01</value></enumeratedValue></enumeratedValues></field></fields>'
        '</register></cluster>\n</registers></peripheral><peripheral derivedFrom="P"><name>P2</name>'
        '<baseAddress>0x40001000</baseAddress></peripheral></peripherals></device>')
SAME_MODEL = {
    "plain": BASE,
    "whitespace": BASE.replace("<bitWidth>2</bitWidth>", "<bitWidth>\n\t 2 \r\n</bitWidth>")
                      .replace("<name>F</name>", "<name>  F\n</name>"),
    "crlf": BASE.replace("\n", "\r\n"),
    "extra_attributes": BASE.replace("<register>", "<register foo=\"1\" bar='x'>"),
    "prolog_comment_pi": "<!-- top -->\n<?xml-stylesheet href=\"a\"?>\n" + BASE + "\n<!-- end -->",
    "comment_pi_in_number": BASE.replace("<bitWidth>2</bitWidth>", "<bitWidth><!--c-->2<?p?></bitWidth>"),
    "cdata_number": BASE.replace("<bitOffset>0</bitOffset>", "<bitOffset><![CDATA[0]]></bitOffset>"),
    "charref_name": BASE.replace("<name>F</name>", "<name>&#70;</name>"),
}
TEXT = {  # variant -> expected description of the first register
    "comment_in_text": (BASE.replace("<description>X</description>", "<description>X<!--a-->Y</description>"), "XY"),
    "pi_in_text": (BASE.replace("<description>X</description>", "<description>X<?pi d?>Y</description>"), "XY"),
    "cdata_text": (BASE.replace("<description>X</description>", "<description><![CDATA[a < b & c]]>t</description>"),
                   "a < b & ct"),
    "mixed": (BASE.replace("<description>X</description>", "<description>A<![CDATA[B]]>C<!--x-->D</description>"),
              "ABCD"),
    "charrefs": (BASE.replace("<description>X</description>", "<description>&lt;x&gt;&#x263A;&apos;</description>"),
                 "<x>☺'"),
}
ENCODINGS = [("utf-8", b"", "UTF-8"), ("utf-8", codecs.BOM_UTF8, "UTF-8"), ("utf-8", codecs.BOM_UTF8, None),
             ("utf-8", b"", None), ("utf-16-le", codecs.BOM_UTF16_LE, "UTF-16"),
             ("utf-16-be", codecs.BOM_UTF16_BE, "UTF-16"), ("utf-16-le", codecs.BOM_UTF16_LE, None),
             ("iso-8859-1", b"", "ISO-8859-1"), ("cp1252", b"", "windows-1252")]


def et_parse(data):
    try:
        return ET.fromstring(data)
    except ET.ParseError as exc:
        raise svd.SvdError(str(exc)) from None


tmp = Path(tempfile.mkdtemp())
bad, n, ref = [], 0, None
for name, text in {**SAME_MODEL, **{k: v[0] for k, v in TEXT.items()}}.items():
    for enc, bom, decl in ENCODINGS:
        path = tmp / f"{name}.svd"
        path.write_bytes(bom + ((f'<?xml version="1.0" encoding="{decl}"?>\n' if decl else "") + text).encode(enc))
        n += 1
        try:
            got = svd.load_svd(path)
            orig, svd._parse_xml = svd._parse_xml, et_parse
            try:
                want = svd.load_svd(path)
            finally:
                svd._parse_xml = orig
        except Exception as exc:  # noqa: BLE001
            bad.append((name, enc, decl, f"{type(exc).__name__}: {exc}"[:80]))
            continue
        if got != want:
            bad.append((name, enc, decl, "differs from ElementTree"))
        ref = ref or (got if name == "plain" else None)
        if name in SAME_MODEL and ref is not None and got != ref:
            bad.append((name, enc, decl, "model differs from plain UTF-8"))
        if name in TEXT and got.peripherals[0].registers[0].description != TEXT[name][1]:
            bad.append((name, enc, decl, repr(got.peripherals[0].registers[0].description)))
if bad:
    print(f"DEFECT: raw-expat model differs for valid files: {bad[:4]} ({len(bad)} total)")
    sys.exit(1)
print(f"OK: {n} valid variant x encoding files: raw-expat model == ElementTree model, encoding-independent")
sys.exit(0)
