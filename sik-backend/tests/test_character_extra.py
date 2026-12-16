"""character_state.extra 与人设 notes 的互转单测（曾丢失人设字的回归测试）。"""

from __future__ import annotations

import json

from src.persistence.sqlite_character_repo import _extra_to_notes, _notes_to_extra


def test_notes_roundtrip_keeps_profile_fields() -> None:
    notes = json.dumps({"identity": "酒馆老板", "talkativeness": 2,
                        "interest_tags": ["酒馆", "打听"]}, ensure_ascii=False)
    extra = _notes_to_extra(notes)
    assert json.loads(extra)["notes"]["identity"] == "酒馆老板"
    restored = json.loads(_extra_to_notes(extra))
    assert restored["talkativeness"] == 2
    assert restored["interest_tags"] == ["酒馆", "打听"]


def test_empty_notes_uses_empty_object() -> None:
    assert _notes_to_extra("") == "{}"
    assert _extra_to_notes("{}") == ""


def test_invalid_json_is_kept_raw() -> None:
    extra = _notes_to_extra("酒馆老板|话密")
    assert _extra_to_notes(extra) == "酒馆老板|话密"


def test_non_dict_json_is_kept_raw() -> None:
    assert _extra_to_notes(_notes_to_extra("[1, 2]")) == "[1, 2]"


def test_garbage_extra_is_tolerated() -> None:
    assert _extra_to_notes("not-json") == ""
    assert _extra_to_notes(None) == ""
