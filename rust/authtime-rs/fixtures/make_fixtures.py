import json
import struct
from pathlib import Path

ROOT = Path(r"C:\Users\Mfree\OneDrive\Desktop\spacebunny\zaku")
OUT = ROOT / "rust" / "authtime-rs" / "fixtures"
OUT.mkdir(parents=True, exist_ok=True)

OID = b"\x2a\x86\x48\x86\xf7\x0d\x01\x09\x05"


def tlv(tag, content):
    n = len(content)
    if n < 0x80:
        return bytes([tag, n]) + content
    if n < 0x100:
        return bytes([tag, 0x81, n]) + content
    return bytes([tag, 0x82, (n >> 8) & 0xFF, n & 0xFF]) + content


def seq(c):
    return tlv(0x30, c)


def setof(c):
    return tlv(0x31, c)


def oid_tlv():
    return b"\x06\x09" + OID


def utc(text):
    if isinstance(text, str):
        text = text.encode()
    return tlv(0x17, text)


def gen(text):
    if isinstance(text, str):
        text = text.encode()
    return tlv(0x18, text)


def attribute(time_tlv_bytes):
    return seq(oid_tlv() + setof(time_tlv_bytes))


def signed_der(time_tlv_bytes):
    return seq(attribute(time_tlv_bytes))


def pe(magic=0x10B, der=b"", count_override=None, cert_offset_override=None,
       cert_size_override=None, dwlength_override=None, cert_bytes=None):
    e_lfanew = 0x80
    opt_size = 224 if magic == 0x10B else 240
    dirs_at = 96 if magic == 0x10B else 112
    count_at = 92 if magic == 0x10B else 108
    optional = e_lfanew + 24
    header = bytearray(optional + opt_size)
    header[0:2] = b"MZ"
    struct.pack_into("<I", header, 0x3C, e_lfanew)
    header[e_lfanew:e_lfanew + 4] = b"PE\0\0"
    struct.pack_into("<H", header, optional, magic)
    count = count_override if count_override is not None else (5 if cert_bytes is not None or der else 16)
    struct.pack_into("<I", header, optional + count_at, count)
    cert_at = optional + opt_size
    if cert_bytes is None:
        if der:
            dwlen = dwlength_override if dwlength_override is not None else 8 + len(der)
            cert_bytes = struct.pack("<IHH", dwlen, 0x0200, 0x0002) + der
        else:
            cert_bytes = b""
    coff = cert_offset_override if cert_offset_override is not None else cert_at
    csize = cert_size_override if cert_size_override is not None else len(cert_bytes)
    struct.pack_into("<II", header, optional + dirs_at + 4 * 8, coff, csize)
    return bytes(header) + cert_bytes


def truncated_pe(magic, keep_optional_bytes):
    """PE sig present, file cut at optional+keep_optional_bytes."""
    e_lfanew = 0x80
    optional = e_lfanew + 24
    data = bytearray(optional + keep_optional_bytes)
    data[0:2] = b"MZ"
    struct.pack_into("<I", data, 0x3C, e_lfanew)
    data[e_lfanew:e_lfanew + 4] = b"PE\0\0"
    if keep_optional_bytes >= 2:
        struct.pack_into("<H", data, optional, magic)
    if magic == 0x10B and keep_optional_bytes >= 92 + 4:
        struct.pack_into("<I", data, optional + 92, 16)
    if magic == 0x20B and keep_optional_bytes >= 108 + 4:
        struct.pack_into("<I", data, optional + 108, 16)
    return bytes(data)


fixtures = {}


def add(name, data):
    fixtures[name] = data


add("pe32_valid_utc.bin", pe(der=signed_der(utc("151123000000Z"))))
add("pe32plus_valid_utc.bin", pe(magic=0x20B, der=signed_der(utc("230601120000Z"))))
add("pe32_valid_generalized.bin", pe(der=signed_der(gen("20151123000000Z"))))
add("pe32_generalized_fraction.bin", pe(der=signed_der(gen("20151123000000.123Z"))))
add("pe32_utc_no_seconds.bin", pe(der=signed_der(utc("1511230000Z"))))
add("pe32_utc_year49.bin", pe(der=signed_der(utc("490101000000Z"))))
add("pe32_utc_year50.bin", pe(der=signed_der(utc("500101000000Z"))))
add("pe32_generalized_no_seconds.bin", pe(der=signed_der(gen("201511230000Z"))))
add("unsigned_count4.bin", pe(count_override=4))
add("unsigned_count0.bin", pe(count_override=0))
add("cert_size0.bin", pe(der=signed_der(utc("151123000000Z")), cert_size_override=0))
add("no_mz.bin", b"this is not a PE file at all, just some text padding....")
add("empty.bin", b"")
add("short_mz.bin", b"MZ")
bad_sig = bytearray(pe(der=signed_der(utc("151123000000Z"))))
bad_sig[0x80:0x84] = b"PX\0\0"
add("bad_pe_sig.bin", bytes(bad_sig))
add("truncated_optional_magic.bin", truncated_pe(0x10B, 0))
bad_magic = bytearray(pe(der=signed_der(utc("151123000000Z"))))
struct.pack_into("<H", bad_magic, 0x98, 0x107)
add("unknown_magic.bin", bytes(bad_magic))
add("truncated_count.bin", truncated_pe(0x10B, 90))
add("truncated_count_plus.bin", truncated_pe(0x20B, 100))
add("truncated_datadir.bin", truncated_pe(0x10B, 96 + 32 + 4))
add("cert_offset_past_eof.bin", pe(der=signed_der(utc("151123000000Z")), cert_offset_override=0x10000))
add("cert_length8.bin", pe(der=signed_der(utc("151123000000Z")), dwlength_override=8))
add("cert_length0.bin", pe(der=signed_der(utc("151123000000Z")), dwlength_override=0))
add("cert_body_past_eof.bin", pe(der=signed_der(utc("151123000000Z")), dwlength_override=0x7FFFFFFF, cert_size_override=0x7FFFFFFF))
add("cert_offset_at_eof.bin", pe(der=b"", cert_bytes=b"", cert_offset_override=0x98 + 224, cert_size_override=16))
add("der_no_oid.bin", pe(der=seq(tlv(0x04, b"hello"))))
wrong_oid = tlv(0x06, b"\x2a\x03\x04")
add("der_oid_wrong.bin", pe(der=seq(wrong_oid + setof(utc("151123000000Z")))))
add("der_oid_at_end.bin", pe(der=seq(oid_tlv())))
add("der_oid_value_not_time.bin", pe(der=seq(seq(oid_tlv() + setof(tlv(0x02, b"\x05"))))))
add("der_oid_value_nested_seq.bin", pe(der=seq(seq(oid_tlv() + setof(seq(utc("151123000000Z")))))))
deep = attribute(utc("151123000000Z"))
for _ in range(5):
    deep = seq(deep)
add("der_deep_nest_valid.bin", pe(der=deep))
deep30 = attribute(utc("151123000000Z"))
for _ in range(30):
    deep30 = seq(deep30)
add("der_too_deep.bin", pe(der=deep30))
deep_time = utc("151123000000Z")
for _ in range(30):
    deep_time = seq(deep_time)
add("der_time_too_deep.bin", pe(der=seq(oid_tlv() + setof(deep_time))))
add("utc_invalid_month.bin", pe(der=signed_der(utc("151323000000Z"))))
add("utc_invalid_day.bin", pe(der=signed_der(utc("150230000000Z"))))
add("utc_feb29_nonleap.bin", pe(der=signed_der(utc("150229000000Z"))))
add("utc_feb29_leap.bin", pe(der=signed_der(utc("160229000000Z"))))
add("utc_invalid_hour.bin", pe(der=signed_der(utc("151123240000Z"))))
add("utc_bad_length.bin", pe(der=signed_der(utc("15112300000Z"))))
add("gen_bad_length.bin", pe(der=signed_der(gen("2015112300000Z"))))
add("utc_nondigit.bin", pe(der=signed_der(utc("15112X000000Z"))))
add("gen_underscore_valid.bin", pe(der=signed_der(gen("20_11123000000Z"))))
add("gen_underscore_bad.bin", pe(der=signed_der(gen("2__11123000000Z"))))
add("utc_whitespace.bin", pe(der=signed_der(utc(b" 151123000000Z "))))
add("utc_nonascii.bin", pe(der=signed_der(utc(b"15112300000\xffZ"))))
add("gen_year0000.bin", pe(der=signed_der(gen("00001123000000Z"))))
pad = tlv(0x04, b"P" * 200)
add("der_long_form_length.bin", pe(der=seq(pad + attribute(utc("151123000000Z")))))
add("der_indefinite_length.bin", pe(der=b"\x30\x80" + attribute(utc("151123000000Z")) + b"\x00\x00"))
add("der_length_past_end.bin", pe(der=b"\x30\x82\x01\xf4" + attribute(utc("151123000000Z"))))
add("der_truncated_tag.bin", pe(der=b"\x30\x05\x06\x09\x2a"))
add("der_long_length_5bytes.bin", pe(der=b"\x30\x85\x01\x02\x03\x04\x05" + attribute(utc("151123000000Z"))))
add("utc_plus_month.bin", pe(der=signed_der(utc("15+123000000Z"))))
add("utc_tab_day.bin", pe(der=signed_der(utc(b"1511\t3000000Z"))))
add("der_value_malformed_tlv.bin", pe(der=seq(oid_tlv() + setof(b"\x30\x05\x06"))))
add("der_sibling_malformed.bin", pe(der=seq(oid_tlv() + b"\x31\x7f\x17\x0d151123000000Z")))
add("der_oid_sibling_truncated.bin", pe(der=seq(oid_tlv() + b"\x31")))

for name, data in fixtures.items():
    (OUT / name).write_bytes(data)

inputs = []
for name in fixtures:
    inputs.append({"fn": "signing_time", "args": [str(OUT / name)]})
# $path form, directory, NUL, and a plain relative missing name
inputs.append({"fn": "signing_time", "args": [{"$path": str(OUT / "pe32_valid_utc.bin")}]})
inputs.append({"fn": "signing_time", "args": [str(OUT)]})
inputs.append({"fn": "signing_time", "args": ["bad\u0000path"]})
inputs.append({"fn": "signing_time", "args": [str(OUT / "pe32plus_valid_utc.bin")]})

inp = ROOT / "rust" / "authtime-rs" / "authtime_inputs.jsonl"
with open(inp, "w", encoding="utf-8") as f:
    for row in inputs:
        f.write(json.dumps(row) + "\n")

print(f"wrote {len(fixtures)} fixtures to {OUT}")
print(f"wrote {len(inputs)} input cases to {inp}")
