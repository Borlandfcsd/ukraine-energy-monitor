"""Zhytomyroblenergo's open API (``ZhytomyrApi``): one answer per subqueue, saved 12.12.2026 00:25."""

import asyncio
import copy
import json
from datetime import date

import pytest
from conftest import FakeHttp, fixture_json, fixture_text, kyiv, spans

from ua_outages.http import FetchError
from ua_outages.providers import svitlo_network, zhytomyr
from ua_outages.providers.base import Kind, SourceBlocked, SourceFormatError
from ua_outages.registry import STANDARD_GROUPS

DAY = date(2026, 12, 12)


def answers():
    return copy.deepcopy(fixture_json("zhytomyr_api.json"))


def _http(answers_by_group: dict) -> FakeHttp:
    def answer(call):
        body = answers_by_group[f"{call.params['cherga_id']}.{call.params['pidcherga_id']}"]
        return body if isinstance(body, (str, bytes)) else json.dumps(body)

    return FakeHttp({"/gpv/api/api-schedule.php": answer})


def test_every_subqueue_is_asked_for_and_read():
    http = _http(answers())
    found = asyncio.run(zhytomyr.ZhytomyrApi().fetch(http, kyiv(DAY, 0, 25)))
    assert [(c.params["cherga_id"], c.params["pidcherga_id"]) for c in http.calls] == [
        tuple(g.split(".")) for g in STANDARD_GROUPS
    ]
    s = found[DAY]
    assert list(found) == [DAY] and not s.unknown and s.updated_at is None
    assert spans(s, "1.1") == [("06:00", "08:00", False), ("10:00", "14:00", False), ("18:00", "22:00", False)]
    assert spans(s, "4.2") == [("00:00", "03:30", False), ("08:00", "10:00", False), ("14:00", "18:00", False), ("22:00", "24:00", False)]


def test_it_agrees_with_the_network_channel_that_day():
    """Saved at 00:25 and 00:10 the same night: every subqueue the same."""
    found = zhytomyr.parse_api_answers(answers())[DAY]
    page = svitlo_network.parse_channel(fixture_text("svitlo_network_zhytomyr.html"), svitlo_network.ZHYTOMYR)
    channel = svitlo_network.schedules(page.posts, kyiv(DAY, 0, 10), svitlo_network.ZHYTOMYR)[DAY]
    assert found.groups == channel.groups


def test_what_it_cannot_read_is_unknown():
    data = answers()
    data["1.1"][12]["color"] = "yellow"  # a colour it does not know
    del data["1.2"][5]  # a half-hour missing
    data["2.1"][0]["span"] = "00:00-01:00"
    s = zhytomyr.parse_api_answers(data)[DAY]
    assert sorted(s.unknown) == ["1.1", "1.2", "2.1"] and spans(s, "2.2") == [("10:00", "14:00", False), ("18:00", "22:00", False)]
    # A day only some subqueues have: the others are unknown for it, not without outages.
    data = answers()
    data["3.1"] += [dict(row, date="13.12.2026") for row in data["3.1"]]
    tomorrow = zhytomyr.parse_api_answers(data)[date(2026, 12, 13)]
    assert list(tomorrow.groups) == ["3.1"] and len(tomorrow.unknown) == 11


@pytest.mark.parametrize(
    "broken",
    [
        [],  # nothing (29.11.2026 answered with an empty body)
        {"error": "no"},
        [{"cherga": "2", "pidcherga": "1", "date": "12.12.2026", "span": "00:00-00:30", "color": "white"}],
        [{"cherga": "1", "pidcherga": "1", "date": "31.02.2026", "span": "00:00-00:30", "color": "white"}],
        [{"cherga": "1", "pidcherga": "1", "date": "2026-12-12", "span": "00:00-00:30", "color": "white"}],
        ["x"] * 500,
    ],
)
def test_an_answer_that_is_not_the_subqueue_is_an_error(broken):
    data = answers()
    data["1.1"] = broken
    with pytest.raises(SourceFormatError):
        zhytomyr.parse_api_answers(data)


def test_an_empty_body_is_an_error_so_the_next_source_takes_over():
    data = answers()
    data["6.2"] = b""
    with pytest.raises(FetchError):
        asyncio.run(zhytomyr.ZhytomyrApi().fetch(_http(data), kyiv(DAY, 0, 25)))


def test_the_frozen_copys_table_is_blocked():
    data = answers()
    for group, grid in zhytomyr.FROZEN.items():
        for row, cell in zip(data[group], grid, strict=True):
            row["color"] = "red" if cell == "x" else "white"
    with pytest.raises(SourceBlocked):
        zhytomyr.parse_api_answers(data)


def test_official_api():
    source = zhytomyr.ZhytomyrApi()
    assert source.kind is Kind.API and source.official and source.link == "https://www.ztoe.com.ua/gpv/api/"
