# -*- coding: utf-8 -*-
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FS = ROOT / "freeswitch"


def test_park_extension_skips_handled_calls():
    text = (FS / "00_ccis.xml").read_text(encoding="utf-8")
    assert "ccis_park_unscreened" in text
    assert "^(?!true$).*$" in text
    assert "park" in text


def test_lab_extensions_cover_demo_callers():
    text = (FS / "lab_extensions.xml").read_text(encoding="utf-8")
    assert "200[0-2]" in text
    assert "user/${destination_number}@${domain_name}" in text


def test_softphone_scripts_do_not_embed_passwords():
    for name in ("enable_softphone.ps1", "sip_lab_ua.py", "esl_controller.py"):
        text = (FS / name).read_text(encoding="utf-8")
        assert "CcisSipLab" not in text
        assert "CcisEslLab8021" not in text
