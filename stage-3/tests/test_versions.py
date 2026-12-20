"""The four ecosystem version orders (Stage 2 spec, Versions), as pure units."""
from __future__ import annotations

import pytest

from app import versions as V


def ordered(ecosystem, texts):
    return sorted(texts, key=lambda text: V.order(ecosystem, text))


def test_plain_is_stage_one_order():
    assert ordered("plain", ["2.0.0", "1.10.0", "1.9.0", "1.0.0", "0.0.0"]) == [
        "0.0.0", "1.0.0", "1.9.0", "1.10.0", "2.0.0"]
    assert V.same("plain", "1.0.0", "1.0.0")
    assert not V.same("plain", "1.0.0", "1.0.1")


def test_wren_order():
    assert ordered("wren", [
        "1.0.1", "1.0.0", "1.0.0-rc.1", "1.0.0-beta.11", "1.0.0-beta.2",
        "1.0.0-beta", "1.0.0-alpha.1", "1.0.0-alpha.beta", "1.0.0-alpha"]) == [
        "1.0.0-alpha", "1.0.0-alpha.beta", "1.0.0-alpha.1", "1.0.0-beta",
        "1.0.0-beta.2", "1.0.0-beta.11", "1.0.0-rc.1", "1.0.0", "1.0.1"]


def test_wren_numeric_identifiers_and_build_metadata():
    assert ordered("wren", ["1.0.0-11", "1.0.0-2", "1.0.0-a"]) == [
        "1.0.0-a", "1.0.0-2", "1.0.0-11"]
    assert V.same("wren", "1.0.0+exp.1", "1.0.0+exp.2")
    assert V.order("wren", "1.0.0+build") == V.order("wren", "1.0.0")


def test_heron_order():
    assert ordered("heron", [
        "1!0.1", "2.0", "1.0.post1", "1.0", "1.0rc1", "1.0b1", "1.0a1",
        "1.0.dev1"]) == [
        "1.0.dev1", "1.0a1", "1.0b1", "1.0rc1", "1.0", "1.0.post1", "2.0", "1!0.1"]


def test_heron_release_components_are_zero_padded():
    assert V.same("heron", "1.0", "1.0.0")
    assert V.same("heron", "1", "1.0.0.0.0")
    assert V.order("heron", "1.0.2") < V.order("heron", "1.1")
    assert V.order("heron", "1.0a2") < V.order("heron", "1.0a10")


def test_crane_order():
    assert ordered("crane", [
        "2:0.9", "1.10", "1.0+dfsg", "1.0.1", "1.0a", "1.0-1", "1.0",
        "1.0~rc1"]) == [
        "1.0~rc1", "1.0", "1.0-1", "1.0a", "1.0.1", "1.0+dfsg", "1.10", "2:0.9"]


def test_crane_numeric_runs_compare_as_numbers():
    assert V.same("crane", "1.02", "1.2")
    assert V.same("crane", "1.0-1", "1.0-01")
    assert V.same("crane", "1.0", "1.0-0")
    assert V.order("crane", "1.9") < V.order("crane", "1.10")


@pytest.mark.parametrize("ecosystem,text", [
    ("plain", "1.0"), ("plain", "01.0.0"), ("plain", "1.0.0.0"),
    ("wren", "1.0"), ("wren", "1.0.0-"), ("wren", "1.0.0-01"),
    ("wren", "1.0.0-alpha..1"), ("wren", "1.0.0+"), ("wren", "v1.0.0"),
    ("heron", ""), ("heron", "1.0.0.0.0.0"), ("heron", "1.0rc"),
    ("heron", "1.0.post"), ("heron", "01.0"), ("heron", "1.0-1"),
    ("heron", "1.0rc01"),
    ("crane", "a1"), ("crane", "1.0-"), ("crane", "1.0-1-2"),
    ("crane", "1000000000.0"), ("crane", "1.0_1"),
])
def test_invalid_versions(ecosystem, text):
    with pytest.raises(ValueError):
        V.order(ecosystem, text)


def test_versions_are_at_most_64_characters():
    assert V.order("crane", "1" + "a" * 63)
    with pytest.raises(ValueError):
        V.order("crane", "1" + "a" * 64)
    with pytest.raises(ValueError):
        V.order("wren", "1.0.0-" + "a" * 60)


def test_inside_uses_the_ecosystem_order():
    ranges = [{"introduced": "1.0", "fixed": "2.0"}]
    assert V.inside("heron", "1.5", ranges)
    assert V.inside("heron", "1.0.0", ranges)
    assert not V.inside("heron", "2.0", ranges)
    assert not V.inside("heron", "0.9", ranges)
