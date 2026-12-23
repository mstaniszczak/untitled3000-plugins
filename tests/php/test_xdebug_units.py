"""The sans-IO parts of the Xdebug adapter: DBGp packets, command lines, values and paths."""

from __future__ import annotations

import base64
import os
import xml.etree.ElementTree as ET

import pytest

from php.xdebug import dbgp, paths


def _packet(xml: str) -> bytes:
    body = xml.encode()
    return str(len(body)).encode() + b"\0" + body + b"\0"


def test_packets_are_split_whatever_the_chunks() -> None:
    init = '<init xmlns="urn:debugger_protocol_v1" fileuri="file:///srv/a.php"/>'
    resp = '<response xmlns:xdebug="https://xdebug.org/dbgp/xdebug" status="break"/>'
    data = _packet(init) + _packet(resp)
    parser = dbgp.PacketParser()
    out: list[ET.Element] = []
    for i in range(len(data)):
        out += parser.feed(data[i : i + 1])
    assert [el.tag for el in out] == ["init", "response"]
    assert out[0].get("fileuri") == "file:///srv/a.php"


def test_the_buffer_never_grows_without_bound() -> None:
    with pytest.raises(dbgp.PacketTooLarge, match="bytes"):
        dbgp.PacketParser().feed(str(dbgp.MAX_PACKET_BYTES + 1).encode() + b"\0<x")
    parser = dbgp.PacketParser()
    with pytest.raises(dbgp.ProtocolError, match="length"):
        for _ in range(100):
            parser.feed(b"1" * 1000)  # digits, but never a NUL
    with pytest.raises(dbgp.ProtocolError):
        dbgp.PacketParser().feed(b"9" * 40 + b"\0")
    with pytest.raises(dbgp.ProtocolError):
        dbgp.PacketParser().feed(b"junk\0")
    big = "<response>" + "x" * 100_000 + "</response>"  # a large packet is still fine
    assert dbgp.PacketParser().feed(_packet(big))[0].tag == "response"
    just = dbgp.MAX_PACKET_BYTES - len("<r></r>")
    assert len(dbgp.PacketParser().feed(_packet("<r>" + "x" * just + "</r>"))) == 1


def test_a_failed_parser_is_emptied_and_usable_again() -> None:
    parser = dbgp.PacketParser()
    with pytest.raises(dbgp.ProtocolError):
        parser.feed(b"nope\0")
    assert parser.feed(_packet("<response/>"))[0].tag == "response"


@pytest.mark.parametrize(
    "xml", ['<!DOCTYPE r [<!ENTITY a "x">]><r>&a;</r>', "<r><!ENTITY a 'x'></r>", "<broken"]
)
def test_dtds_and_broken_xml_are_refused(xml: str) -> None:
    with pytest.raises(dbgp.ProtocolError):
        dbgp.PacketParser().feed(_packet(xml))


def test_a_packet_must_be_as_long_as_it_says() -> None:
    with pytest.raises(dbgp.ProtocolError, match="long"):
        dbgp.PacketParser().feed(b"3\0<r/>\0")


def test_command_lines() -> None:
    assert dbgp.command("run", 7) == b"run -i 7\0"
    line = dbgp.command(
        "breakpoint_set", 3, {"t": "line", "f": "file:///a b.php", "n": 4, "h": None}, "$a > 1"
    )
    data = base64.b64encode(b"$a > 1").decode()
    assert line == f'breakpoint_set -i 3 -t line -f "file:///a b.php" -n 4 -- {data}\0'.encode()
    assert (
        dbgp.command("property_get", 1, {"n": '$a["k"]'})
        == rb'property_get -i 1 -n "$a[\"k\"]"' + b"\0"
    )


def test_error_responses_raise() -> None:
    ok = ET.fromstring('<response status="break"/>')
    assert dbgp.check(ok) is ok
    bad = ET.fromstring(
        '<response><error code="206"><message>parse error</message></error></response>'
    )
    with pytest.raises(dbgp.DbgpError, match="parse error") as e:
        dbgp.check(bad)
    assert e.value.code == 206
    odd = ET.fromstring('<response><error code="x"/></response>')
    with pytest.raises(dbgp.DbgpError):
        dbgp.check(odd)


def test_properties() -> None:
    text = base64.b64encode("zażółć".encode()).decode()
    el = ET.fromstring(
        '<property name="$o" fullname="$o" type="object" classname="App\\Entity\\User" '
        'children="1" numchildren="3" pagesize="100">'
        '<property name="name" fullname="$o-&gt;name" type="string" encoding="base64">'
        f"{text}</property>"
        '<property name="active" fullname="$o-&gt;active" type="bool">1</property>'
        '<property name="tags" fullname="$o-&gt;tags" type="array" children="1" numchildren="2"/>'
        "</property>"
    )
    prop = dbgp.parse_property(el)
    assert (prop.value, prop.type, prop.children) == ("App\\Entity\\User", "App\\Entity\\User", 3)
    name, active, tags = prop.inline
    assert (name.value, name.type, name.fullname) == ('"zażółć"', "string", "$o->name")
    assert (active.value, tags.value, tags.children) == ("true", "array(2)", 2)
    null = dbgp.parse_property(ET.fromstring('<property name="$n" type="null"/>'))
    assert (null.value, null.children) == ("null", 0)
    odd = dbgp.parse_property(ET.fromstring('<property name="$n" children="1" numchildren="x"/>'))
    assert odd.children == 0


def test_deeply_nested_values_are_cut() -> None:
    xml = "<property name='a' type='array' children='1' numchildren='1'>" * 200
    xml += "</property>" * 200
    prop = dbgp.parse_property(ET.fromstring(xml))
    depth = 0
    while prop.inline:
        prop, depth = prop.inline[0], depth + 1
    assert depth == dbgp.MAX_NESTING


# == paths =====================================================================================
def test_file_uris() -> None:
    assert paths.path_to_uri("/srv/my app/a.php") == "file:///srv/my%20app/a.php"
    assert paths.path_to_uri("C:\\www\\a.php") == "file:///C:/www/a.php"
    assert paths.path_to_uri("C:\\projekty żółte\\a.php") == (
        "file:///C:/projekty%20%C5%BC%C3%B3%C5%82te/a.php"
    )
    assert paths.path_to_uri("\\\\host\\share\\a b.php") == "file://host/share/a%20b.php"
    assert paths.uri_to_path("file:///srv/my%20app/a.php") == "/srv/my app/a.php"
    assert paths.uri_to_path("file:///C:/www/a.php") == "C:/www/a.php"
    assert paths.uri_to_path("file:///c:/projekty%20%C5%BC%C3%B3%C5%82te/a.php") == (
        "c:/projekty żółte/a.php"
    )
    assert paths.uri_to_path("file://host/share/a.php") == "//host/share/a.php"
    assert paths.uri_to_path("file:////host/share/a.php") == "//host/share/a.php"
    assert paths.uri_to_path("file://localhost/srv/a.php") == "/srv/a.php"
    assert paths.uri_to_path("dbgp://1") == "dbgp://1"


def test_clean_resolves_dots_and_drive_letters() -> None:
    assert paths.clean("c:\\a\\b\\..\\c\\.\\d.php") == "C:/a/c/d.php"
    assert paths.clean("/a/b/../../../etc") == "/etc"
    assert paths.clean("//host/share/x/../y.php") == "//host/share/y.php"
    assert paths.clean("C:/") == "C:/" and paths.clean("/") == "/"


def test_path_mappings() -> None:
    m = paths.PathMap.from_launch({"/var/www/html": "/home/me/app", "/var/www/html/vendor": "/v"})

    def local(path: str) -> str:
        return paths.native(path)

    assert m.to_local("/var/www/html/src/A.php") == local("/home/me/app/src/A.php")
    assert m.to_local("/var/www/html/vendor/x.php") == local("/v/x.php")  # the longest root wins
    assert m.to_local("/var/www/htmlx/a.php") == "/var/www/htmlx/a.php"
    assert (
        m.to_local("/var/www/html/../../etc/passwd") == "/var/etc/passwd"
    )  # resolved before mapping
    assert m.to_remote("/home/me/app/src/A.php") == "/var/www/html/src/A.php"
    assert m.to_remote("/elsewhere/a.php") == "/elsewhere/a.php"
    as_list = paths.PathMap.from_launch([{"localRoot": "/home/me/app", "remoteRoot": "/app/"}])
    assert as_list.to_remote("/home/me/app/a.php") == "/app/a.php"
    assert paths.PathMap.from_launch(None).to_local("/a.php") == "/a.php"
    assert paths.PathMap.from_launch("nonsense").pairs == ()


def test_windows_paths_ignore_case_and_use_backslashes_on_windows() -> None:
    m = paths.PathMap.from_launch({"C:\\www": "D:\\Work\\App"})
    assert m.to_local("c:/WWW/src/a.php") == paths.native("D:/Work/App/src/a.php")
    assert m.to_remote("d:\\work\\app\\src\\a.php") == "C:/www/src/a.php"
    assert paths.PathMap().to_local("c:/x/a.php") == paths.native("C:/x/a.php")


def test_frames_open_only_files_of_the_roots() -> None:
    roots = ["/home/me/app", "/srv/tools"]
    assert paths.is_inside("/home/me/app/src/A.php", roots)
    assert paths.is_inside("/home/me/app", roots)
    assert not paths.is_inside("/etc/passwd", roots)
    assert not paths.is_inside("/home/me/app/../.ssh/id_rsa", roots)
    assert not paths.is_inside("/home/me/application/a.php", roots)  # a sibling, not inside
    assert not paths.is_inside("/anything.php", [])  # nothing to compare with: nothing opens
    assert paths.is_inside("c:\\work\\app\\src\\a.php", ["C:\\Work\\App"])
    assert not paths.is_inside("C:\\Windows\\win.ini", ["C:\\Work\\App"])
    assert paths.is_inside("//host/share/a.php", ["//HOST/share"])
    assert os.sep in ("/", "\\")


def test_the_declared_iso_8859_1_is_ignored_php_sends_utf_8() -> None:
    body = '<?xml version="1.0" encoding="iso-8859-1"?>\n<response>boom ż</response>'.encode()
    assert dbgp.PacketParser().feed(_packet_bytes(body))[0].text == "boom ż"
    bad = b'<?xml version="1.0" encoding="iso-8859-1"?><response>\xff</response>'
    assert dbgp.PacketParser().feed(_packet_bytes(bad))[0].text == "\ufffd"


def _packet_bytes(body: bytes) -> bytes:
    return str(len(body)).encode() + b"\0" + body + b"\0"
