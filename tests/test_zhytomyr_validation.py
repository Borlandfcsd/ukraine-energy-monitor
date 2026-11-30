import asyncio
from datetime import date

import pytest

from conftest import FIXTURES, FakeHttp, kyiv, spans
from ua_outages.providers import zhytomyr
from ua_outages.providers.base import SourceBlocked, SourceFormatError


def row(*, group: str = "1.1", color: str = "#ffffff", count: int = 48) -> str:
    cells = f'<td style="background: {color}"></td>' * count
    return f'<tr><td><a href="?pidcherga_id=1">{group}</a></td>{cells}</tr>'


def header(day: str, *, colspan: int | None = 48) -> str:
    attrs = f' colspan="{colspan}"' if colspan is not None else ""
    return f'<tr><td{attrs}><b>{day}</b></td></tr>'


@pytest.mark.parametrize("same_table", [False, True])
@pytest.mark.parametrize("layout_colspan", [48, 49])
def test_multiple_dates_inside_layout_tables(same_table, layout_colspan):
    boundary = "" if same_table else "</table><table>"
    first = f'<table>{header("18.10.2026")}{row(color="#ff3333")}'
    second = f'{header("19.10.2026")}{row()}</table>'
    page = f'<table><tr><td colspan="{layout_colspan}">{first}{boundary}{second}</td></tr></table>'

    schedules = zhytomyr.parse(page)

    assert list(schedules) == [date(2026, 10, 18), date(2026, 10, 19)]
    assert spans(schedules[date(2026, 10, 18)], "1.1") == [("00:00", "24:00", False)]
    assert schedules[date(2026, 10, 19)].groups == {"1.1": ()}


@pytest.mark.parametrize("same_table", [False, True])
@pytest.mark.parametrize("day", ["19.10.2026 (завтра)", "19.10.2026 / 20.10.2026", "31.11.2026", ""])
def test_unrecognized_date_header_cannot_overwrite_previous_day(day, same_table):
    boundary = "" if same_table else "</table><table>"
    page = f'<table>{header("18.10.2026")}{row(color="#ff3333")}{boundary}{header(day)}{row()}</table>'

    with pytest.raises(SourceFormatError, match="Zhytomyr: invalid date"):
        zhytomyr.parse(page)


@pytest.mark.parametrize("same_table", [False, True])
@pytest.mark.parametrize("next_header", ["", header("19.10.2026", colspan=49)])
def test_missing_or_changed_header_cannot_overwrite_previous_day(next_header, same_table):
    boundary = "" if same_table else "</table><table>"
    page = (
        f'<table>{header("18.10.2026")}{row(color="#ff3333")}'
        f"{boundary}{next_header}{row()}</table>"
    )

    reason = "invalid date header" if next_header else "duplicate group" if same_table else "schedule row has no date header"
    with pytest.raises(SourceFormatError, match=reason):
        zhytomyr.parse(page)


@pytest.mark.parametrize("day", ["19.10.2026", "19.10.2026 (завтра)", "На 19.10.2026"])
@pytest.mark.parametrize("colspan", [49, None])
def test_changed_header_cannot_assign_a_different_group_to_previous_day(day, colspan):
    page = (
        f'<table>{header("18.10.2026")}{row(group="1.1", color="#ff3333")}'
        f'{header(day, colspan=colspan)}{row(group="1.2")}</table>'
    )

    with pytest.raises(SourceFormatError, match="invalid date header"):
        zhytomyr.parse(page)


@pytest.mark.parametrize("same_table", [False, True])
@pytest.mark.parametrize("first, second", [
    (row(), row()),
    (row(), row(count=47)),
    (row(), row(color="#123456")),
    (row(count=47), row(color="#ff3333")),
])
def test_duplicate_group_is_ambiguous_even_if_one_row_is_malformed(first, second, same_table):
    boundary = "" if same_table else f'</table><table>{header("18.10.2026")}'
    page = f'<table>{header("18.10.2026")}{first}{boundary}{second}</table>'

    with pytest.raises(SourceFormatError, match="duplicate group '1.1' for 2026-10-18"):
        zhytomyr.parse(page)


NOV30 = date(2026, 11, 30)


def frozen_page() -> bytes:
    """What this library got from the page on 30.11.2026 at 15:41: «На 30.11.2026р. … буде застосовано»
    and the same table as on 29.11 (1.1 without power 12:00–16:00 and 20:00–24:00), updated
    «15:30 30.11.2026». A browser showed 1.1 at 06:00–09:00, 13:00–16:00 and 20:00–24:00 then."""
    return (FIXTURES / "zhytomyr_frozen.html").read_bytes()


def test_frozen_copy_for_automated_clients_is_blocked_not_an_old_plan():
    with pytest.raises(SourceBlocked, match="frozen copy"):
        zhytomyr.parse(frozen_page().decode("cp1251"))
    # The way a service reads it: a refusal, never this table under today's date.
    with pytest.raises(SourceBlocked):
        asyncio.run(zhytomyr.Zhytomyr().fetch(FakeHttp({zhytomyr.URL: frozen_page()}), kyiv(NOV30, 15, 41)))


@pytest.mark.parametrize("day", ["29.11.2026", "01.12.2026"])
def test_frozen_copy_is_recognised_under_any_date(day):
    """The copies of 29.11 (17:00, 17:30) and 30.11 differ only in their dates."""
    with pytest.raises(SourceBlocked):
        zhytomyr.parse(frozen_page().decode("cp1251").replace("30.11.2026", day))


def test_any_other_table_in_the_same_layout_is_a_schedule():
    """Only that exact table is refused: one half-hour more with power, and it is read as usual."""
    page = frozen_page().decode("cp1251").replace("background: #ff3333", "background: #ffffff", 1)
    [(day, schedule)] = zhytomyr.parse(page).items()
    assert day == NOV30 and schedule.updated_at == kyiv(NOV30, 15, 30)
    assert sorted(schedule.groups) == sorted(zhytomyr.GROUPS) and not schedule.unknown
    assert spans(schedule, "1.1") == [("12:30", "16:00", False), ("20:00", "24:00", False)]
    assert spans(schedule, "2.1") == [("06:00", "08:00", False), ("16:00", "20:00", False)]
