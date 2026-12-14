"""Rules for scripts/oss_vet.py, pinned to the real decisions already logged in wiki/log.md."""

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.oss_vet import MIN_AGE_DAYS, STALE_DAYS, Facts, classify, parse_target  # noqa: E402

NOW = datetime(2026, 12, 9, tzinfo=timezone.utc)


def facts(repo="o/r", spdx="MIT", text="MIT License", age=1000, idle=1, archived=False):
    return Facts(repo, spdx, text, NOW - timedelta(days=age), NOW - timedelta(days=idle), archived, 10)


def verdict(f, registered=frozenset()):
    return classify(f, NOW, set(registered))


def test_permissive_and_old_passes():  # botdirectory / plannotator
    v = verdict(facts(spdx="Apache-2.0"))
    assert v.verdict == "PASS" and v.warnings == []


def test_agpl_with_extra_terms_rejected():  # inbox-zero: GitHub reports NOASSERTION
    text = "GNU AFFERO GENERAL PUBLIC LICENSE\nADDITIONAL TERMS FOR INBOX ZERO\nCOMMERCIAL MONETIZATION RESTRICTION"
    v = verdict(facts(spdx="NOASSERTION", text=text))
    assert v.verdict == "REJECT" and "restrictive" in v.reasons[0]


def test_plain_copyleft_rejected():  # Heretic
    assert verdict(facts(spdx="AGPL-3.0")).verdict == "REJECT"


def test_noncommercial_terms_on_permissive_spdx_rejected():  # Opuscar-style CC BY-NC docs
    assert verdict(facts(spdx="MIT", text="MIT, but docs are CC BY-NC 4.0")).verdict == "REJECT"


@pytest.mark.parametrize(
    "phrase",
    ["Commons Clause", "Non-Commercial use only", "noncommercial", "monetization restriction",
     "Business Source License", "CC-BY-NC"],
)
def test_each_restrictive_phrase_alone_rejects(phrase):
    assert verdict(facts(spdx="MIT", text=f"MIT License. {phrase}.")).verdict == "REJECT"


# Real sentences from standard license bodies that once tripped the regex (rakazo, n8n-io/nod).
STANDARD_LICENSE_SENTENCES = [
    "shall be under the terms and conditions of this License, without any additional terms or conditions.",  # Apache-2.0
    "This alternative is allowed only occasionally and noncommercially, and only if you received the object code",  # GPL-3.0
    "7. Additional Terms. \"Additional permissions\" are terms that supplement the terms of this License",  # GPL-3.0
]


@pytest.mark.parametrize("sentence", STANDARD_LICENSE_SENTENCES)
def test_standard_license_wording_is_not_restrictive(sentence):
    assert verdict(facts(spdx="Apache-2.0", text=sentence)).verdict == "PASS"


def test_unknown_license_needs_review():
    assert verdict(facts(spdx="NOASSERTION", text="Custom terms")).verdict == "REVIEW"


def test_no_license_rejected():
    assert verdict(facts(spdx=None, text="")).verdict == "REJECT"


def test_archived_rejected_even_if_permissive():
    assert verdict(facts(archived=True)).verdict == "REJECT"


@pytest.mark.parametrize("age,expected", [(MIN_AGE_DAYS - 1, "DEFER"), (MIN_AGE_DAYS, "PASS")])
def test_new_repo_deferred_at_boundary(age, expected):  # rakazo: 118 days
    assert verdict(facts(age=age)).verdict == expected


def test_new_repo_with_bad_license_is_rejected_not_deferred():
    assert verdict(facts(spdx="GPL-3.0", age=10)).verdict == "REJECT"


@pytest.mark.parametrize("idle,warned", [(STALE_DAYS, False), (STALE_DAYS + 1, True)])
def test_stale_is_only_a_warning(idle, warned):  # learn-from-open-source
    v = verdict(facts(idle=idle))
    assert v.verdict == "PASS" and bool(v.warnings) is warned


def test_already_registered_is_case_insensitive():
    assert verdict(facts(repo="Meta/Astryx"), {"meta/astryx"}).verdict == "ALREADY"


def test_every_verdict_has_a_fix_hint():
    for f in [facts(), facts(spdx=None), facts(spdx="X"), facts(age=1)]:
        assert verdict(f).fix


@pytest.mark.parametrize(
    "text",
    ["elie222/rakazo", "https://github.com/elie222/rakazo", "https://github.com/elie222/rakazo.git", "github.com/elie222/rakazo/"],
)
def test_parse_target_forms(text):
    assert parse_target(text) == "elie222/rakazo"


def test_parse_target_keeps_dots_in_name():
    assert parse_target("https://github.com/elie222/botdirectory.ai") == "elie222/botdirectory.ai"


def test_parse_target_rejects_garbage():
    with pytest.raises(ValueError):
        parse_target("not a repo")
