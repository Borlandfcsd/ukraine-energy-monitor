"""The unofficial «<МІСТО> СВІТЛО | Графіки Світла» Telegram channels (providers/svitlo_network.py)."""

import asyncio
from datetime import date, datetime, timedelta

import pytest
from conftest import FakeHttp, fixture_text, kyiv, spans

from ua_outages.models import KYIV
from ua_outages.providers import svitlo_network as network
from ua_outages.providers.base import Kind, SourceFormatError
from ua_outages.registry import STANDARD_GROUPS

FETCHED = kyiv(date(2026, 12, 12), 0, 10)  # when the fixtures were saved
DEC_10, DEC_11, DEC_12 = date(2026, 12, 10), date(2026, 12, 11), date(2026, 12, 12)


def folded(name: str, city: network.City, now: datetime = FETCHED):
    page = network.parse_channel(fixture_text(f"svitlo_network_{name}.html"), city)
    return network.schedules(page.posts, now, city)


def test_zhytomyr_days_are_the_evening_post_with_the_updates_after_it():
    schedules = folded("zhytomyr", network.ZHYTOMYR)
    # 9.12's «на завтра» post is older than the page: that day is not published here.
    assert list(schedules) == [DEC_10, DEC_11, DEC_12]
    assert all(not s.unknown and sorted(s.groups) == sorted(STANDARD_GROUPS) for s in schedules.values())
    tomorrow = schedules[DEC_12]
    assert tomorrow.updated_at.replace(second=0) == kyiv(DEC_11, 21, 0)
    assert spans(tomorrow, "1.1") == [("06:00", "08:00", False), ("10:00", "14:00", False), ("18:00", "22:00", False)]
    assert spans(tomorrow, "4.2") == [("00:00", "03:30", False), ("08:00", "10:00", False), ("14:00", "18:00", False), ("22:00", "24:00", False)]
    today = schedules[DEC_11]
    assert today.updated_at.replace(second=0) == kyiv(DEC_11, 22, 0)
    # «Оновлено … на завтра» (23:54) added 00:00–03:30, «на сьогодні» at 00:52 took back the
    # rest of it (what had begun stays, to 00:30); at 21:14 nothing was left: 22:00–24:00 is
    # gone, what had ended stays.
    assert spans(today, "2.1") == [("00:00", "00:30", False), ("06:00", "08:00", False), ("10:00", "13:00", False), ("15:00", "18:00", False)]
    # Two changes of 4.1 in the afternoon: 13:00–17:00 became 13:00–15:00, 16:00–17:00, then
    # 16:00–17:00 went; the morning stays as it was.
    assert spans(today, "4.1") == [("00:00", "03:30", False), ("06:00", "10:00", False), ("13:00", "15:00", False), ("20:00", "22:00", False)]
    # 1.1 changed at 17:54 to "18:00–20:00": 18:00–22:00 is cut, the morning kept.
    assert spans(today, "1.1") == [("08:00", "10:00", False), ("13:00", "16:00", False), ("18:00", "20:00", False)]
    # Never named in a change: shown again and again, it stays the evening post's.
    assert spans(today, "5.2") == [("03:30", "06:00", False), ("08:00", "10:00", False), ("13:00", "15:00", False), ("17:00", "20:00", False)]


def test_vinnytsia():
    schedules = folded("vinnytsia", network.VINNYTSIA)
    assert list(schedules) == [DEC_11, DEC_12]
    assert all(not s.unknown for s in schedules.values())
    assert spans(schedules[DEC_12], "6.1") == [("10:00", "12:00", False), ("14:00", "18:00", False), ("22:00", "24:00", False)]
    # Changed at 21:14 to «відключень не заплановано» during 18:00–22:00: it ended by 21:00 at the
    # latest, so 18:00–21:00 stays with the day before it.
    assert spans(schedules[DEC_11], "4.2") == [("08:00", "10:00", False), ("14:00", "16:00", False), ("18:00", "21:00", False)]


def test_ternopil_possible_outages_come_from_the_latest_post():
    schedules = folded("ternopil", network.TERNOPIL)
    assert list(schedules) == [DEC_11, DEC_12]
    assert all(not s.unknown for s in schedules.values())
    # The evening post has only definite hours; updates add «можливо» edges to every group
    # without naming it a change, and they are taken for the rest of the day.
    assert spans(schedules[DEC_12], "4.1") == [("06:00", "08:00", False), ("14:00", "17:00", False)]
    today = schedules[DEC_11]
    assert spans(today, "1.1") == [("14:30", "15:00", True), ("15:30", "16:00", True), ("16:00", "18:00", False), ("18:00", "18:30", True)]
    # «Відключень більше не заплановано.» at 18:54 during 18:00–20:00, then «можливо 19:00–19:30»
    # at 19:00: what had begun stays, to 18:30.
    assert spans(today, "3.2") == [("17:30", "18:00", True), ("18:00", "18:30", False), ("19:00", "19:30", True)]


def test_posts_without_group_lines_are_unknown_not_power_all_day():
    # The Kropyvnytskyi channel sometimes posts only the heading (the hours are on its picture).
    schedules = folded("kropyvnytskyi", network.KROPYVNYTSKYI)
    assert not schedules[date(2026, 12, 9)].unknown
    for day in (DEC_10, DEC_11, DEC_12):
        assert schedules[day].groups == {} and set(schedules[day].unknown.values()) == {network.UNRECOGNISED}


def _page(title: str, *posts: tuple[int, str, list[str]], channel: str = "svetagrafikzhutomur") -> str:
    """A channel preview with posts of (number, ISO time, lines)."""
    items = "".join(
        f'<div class="tgme_widget_message" data-post="{channel}/{n}"><div class="tgme_widget_message_text">'
        f'{"<br/>".join(lines)}</div><time datetime="{when}"></time></div>'
        for n, when, lines in posts
    )
    return (
        f'<div class="tgme_channel_info_header_title"><span>{title}</span></div>'
        f'<section class="tgme_channel_history">{items}</section>'
    )


TITLE = "ЖИТОМИР СВІТЛО | Графіки Світла"
FOOTER = "💡 Житомир Світло | Графіки відключень"
EVENING = "2026-12-11T19:00:00+00:00"  # 21:00 Kyiv


def _full(day: str = "12.12", **changes: str) -> list[str]:
    lines = {g: "10:00–12:00" for g in STANDARD_GROUPS} | changes
    body = [f"🔺{g}. {text}" for g, text in lines.items() if text is not None]
    return [f"💡 Графік відключень світла на завтра, {day}", "", "1️⃣ черга:", *body, "", FOOTER]


def _update(changed: str, *lines: str, day: str = "сьогодні, 12.12") -> list[str]:
    return [f"💡 🔁Оновлено графіки відключень на {day}", f"Зміни для черг: {changed}", "", *lines, "", FOOTER]


def _fold(*posts, now=kyiv(DEC_12, 12)):
    page = network.parse_channel(_page(TITLE, *posts), network.ZHYTOMYR)
    return network.schedules(page.posts, now, network.ZHYTOMYR)


def test_anything_outside_the_template_is_unknown():
    s = _fold((1, EVENING, _full(**{"1.1": "з обіду", "1.2": "25:00–26:00", "2.1": "12:00–10:00", "2.2": None})))[DEC_12]
    assert sorted(s.unknown) == ["1.1", "1.2", "2.1", "2.2"] and spans(s, "3.1") == [("10:00", "12:00", False)]
    # A line it does not know: nothing in the post is trusted.
    s = _fold((1, EVENING, [*_full()[:-1], "Увага! Можливі зміни", FOOTER]))[DEC_12]
    assert s.groups == {} and len(s.unknown) == 12
    # The same group twice.
    s = _fold((1, EVENING, [*_full()[:-1], "🔺1.1. 13:00–14:00", FOOTER]))[DEC_12]
    assert s.groups == {}


def test_an_update_changes_only_the_groups_it_names():
    morning = "2026-12-12T07:00:00+00:00"  # 09:00 Kyiv
    rest = [f"🔺{g}. 10:00–12:00" for g in STANDARD_GROUPS if g not in ("1.1", "1.2")]
    s = _fold((1, EVENING, _full()), (2, morning, _update("1.1, 1.2", "🔺1.1. 11:00–12:00", "🔺1.2. можливо 10:00–10:30", *rest)))[DEC_12]
    assert s.updated_at == kyiv(DEC_12, 9) and not s.unknown
    assert spans(s, "1.1") == [("11:00", "12:00", False)] and spans(s, "1.2") == [("10:00", "10:30", True)]
    assert spans(s, "2.1") == [("10:00", "12:00", False)]
    # A group it names without a line for it is unknown; one it reads differently is unknown too.
    s = _fold((1, EVENING, _full()), (2, morning, _update("1.1", *rest)))[DEC_12]
    assert s.unknown == {"1.1": network.UNRECOGNISED, "1.2": network.INCONSISTENT}
    # «Зміни для черг» it cannot read: every group.
    s = _fold((1, EVENING, _full()), (2, morning, [_update("1.1")[0], "Зміни: 1.1", "🔺1.1. 11:00–12:00"]))[DEC_12]
    assert s.groups == {}
    # «усі 12» and «Відключень більше не заплановано.»: nothing left for anyone after noon.
    noon = "2026-12-12T10:30:00+00:00"  # 12:30 Kyiv
    s = _fold((1, EVENING, _full()), (2, noon, _update("усі 12", "Відключень більше не заплановано.")))[DEC_12]
    assert spans(s, "6.2") == [("10:00", "12:00", False)] and not s.unknown


def test_an_update_shows_only_what_is_left():
    # Posted at 11:00: the ongoing 10:00–12:00 is shown, groups that ended are left out.
    posted = "2026-12-12T09:00:00+00:00"
    evening = _full(**{"1.1": "06:00–08:00; 10:00–12:00", "1.2": "06:00–08:00"})
    left = [f"🔺{g}. 10:00–12:00" for g in STANDARD_GROUPS if g != "1.2"]
    s = _fold((1, EVENING, evening), (2, posted, _update("1.1", *left)))[DEC_12]
    assert spans(s, "1.1") == [("06:00", "08:00", False), ("10:00", "12:00", False)]
    assert spans(s, "1.2") == [("06:00", "08:00", False)] and not s.unknown


def test_what_had_begun_when_an_update_came_stays():
    """12.12.2026: 4.2's 00:00–03:30 changed at 01:16 to the outages after it; the operator's API
    showed 00:00–01:00. The rest of an outage under way is the update's, its start is not."""
    evening = _full(**{"4.2": "00:00–03:30; 08:00–10:00", "5.1": "00:00–03:30"})
    rest = [f"🔺{g}. 10:00–12:00" for g in STANDARD_GROUPS if g not in ("4.2", "5.1")]
    posted = "2026-12-11T23:16:00+00:00"  # 01:16 Kyiv
    s = _fold((1, EVENING, evening), (2, posted, _update("4.2", "🔺4.2. 08:00–10:00", "🔺5.1. 00:00–03:30", *rest)))[DEC_12]
    assert spans(s, "4.2") == [("00:00", "01:00", False), ("08:00", "10:00", False)]
    assert spans(s, "5.1") == [("00:00", "03:30", False)] and not s.unknown
    # Posted on the half-hour: nothing of the half-hour that starts then had begun.
    s = _fold((1, EVENING, evening), (2, "2026-12-11T23:00:00+00:00", _update("4.2", "🔺4.2. 08:00–10:00", "🔺5.1. 00:00–03:30", *rest)))[DEC_12]
    assert spans(s, "4.2") == [("00:00", "01:00", False), ("08:00", "10:00", False)]
    # An update that names the outage under way keeps it whole.
    s = _fold((1, EVENING, evening), (2, posted, _update("4.2", "🔺4.2. 00:00–02:00; 08:00–10:00", "🔺5.1. 00:00–03:30", *rest)))[DEC_12]
    assert spans(s, "4.2") == [("00:00", "02:00", False), ("08:00", "10:00", False)]


def test_a_day_without_its_evening_post_is_not_published():
    s = _fold((2, "2026-12-12T07:00:00+00:00", _update("1.1", "🔺1.1. 11:00–12:00")))
    assert s == {}
    # Dates that are not today or tomorrow are not schedules (no year to guess).
    assert network.parse_post(_full("15.12"), 1, kyiv(DEC_11, 21)) is None
    assert network.parse_post(_full("31.02"), 1, kyiv(DEC_11, 21)) is None
    assert network.parse_post(_update("1.1", "🔺1.1. 11:00–12:00", day="сьогодні, 12.12"), 1, kyiv(DEC_11, 21)) is None


def test_a_quiet_channel_is_an_error():
    with pytest.raises(SourceFormatError, match="no schedule posts"):
        _fold((1, EVENING, _full()), now=kyiv(DEC_12, 12) + timedelta(days=2))
    with pytest.raises(SourceFormatError):
        _fold(now=kyiv(DEC_12, 12))


def test_only_the_expected_channel():
    with pytest.raises(SourceFormatError, match="not the ЖИТОМИР channel"):
        network.parse_channel(_page("ВІННИЦЯ СВІТЛО | Графіки Світла"), network.ZHYTOMYR)
    with pytest.raises(SourceFormatError):
        network.parse_channel("<html><body>Just a moment...</body></html>", network.ZHYTOMYR)
    # Posts of another channel (a forward) are not read.
    page = network.parse_channel(_page(TITLE, (1, EVENING, _full()), channel="someone_else"), network.ZHYTOMYR)
    assert page.posts == [] and page.oldest is None
    with pytest.raises(ValueError):
        network.SvitloNetwork(network.City("../evil", "ЖИТОМИР"))


def test_hostile_posts_are_skipped():
    good = (1, EVENING, _full())
    for hostile in [
        ("²", EVENING, _full()),  # isdigit() but not int()
        ("1" * 5000, EVENING, _full()),  # over int()'s 4300 digits
        (2, "0001-01-01T00:00:00+01:00", _full()),  # before year 1 in Kyiv time
        (2, "9999-12-31T23:59:59-05:00", _full()),  # after 9999 in Kyiv time
    ]:
        page = network.parse_channel(_page(TITLE, good, hostile), network.ZHYTOMYR)
        assert [p.number for p in page.posts] == [1]


def test_unofficial_and_unlinked():
    source = network.SvitloNetwork(network.ZHYTOMYR)
    assert source.kind is Kind.MIRROR and not source.official
    assert source.name == "неофіційне джерело (Telegram)" and source.link is None


def test_fetch_reads_earlier_pages_back_to_todays_evening_post():
    morning = "2026-12-12T07:00:00+00:00"
    latest = _page(TITLE, *[(10 + n, morning, _update("1.1", *[f"🔺{g}. 10:00–12:00" for g in STANDARD_GROUPS])) for n in range(3)])
    earlier = _page(TITLE, (5, "2026-12-10T19:00:00+00:00", ["інше"]), (7, EVENING, _full(**{"1.1": "06:00–08:00"})))

    def answer(call):
        return {None: latest, "10": earlier}.get(call.params.get("before"))

    http = FakeHttp({"/s/svetagrafikzhutomur": answer})
    found = asyncio.run(network.SvitloNetwork(network.ZHYTOMYR).fetch(http, kyiv(DEC_12, 12)))
    assert [call.params for call in http.calls] == [{}, {"before": "10"}]
    assert list(found) == [DEC_12]
    assert spans(found[DEC_12], "1.1") == [("06:00", "08:00", False), ("10:00", "12:00", False)]
    # Its oldest post is from the day before yesterday: no third page.
    assert found[DEC_12].updated_at == datetime(2026, 12, 12, 9, tzinfo=KYIV)


def test_fetch_keeps_today_and_tomorrow():
    http = FakeHttp({"/s/svetagrafikzhutomur": fixture_text("svitlo_network_zhytomyr.html")})
    found = asyncio.run(network.SvitloNetwork(network.ZHYTOMYR).fetch(http, FETCHED))
    assert list(found) == [DEC_12] and len(http.calls) == 1
    found = asyncio.run(network.SvitloNetwork(network.ZHYTOMYR).fetch(http, kyiv(DEC_11, 23)))
    assert list(found) == [DEC_11, DEC_12]
