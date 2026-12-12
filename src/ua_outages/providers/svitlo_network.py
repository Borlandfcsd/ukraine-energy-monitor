"""Unofficial: the «<МІСТО> СВІТЛО | Графіки Світла» Telegram channels, for operators whose own
schedule is closed to automated clients.

A network of channels (one contact, @online_administratorr, one template) reposts each region's
schedule, about ten minutes after it appears elsewhere. It is not the operator's own, so it is a
mirror (``Kind.MIRROR``): never linked, and only a fallback after the operator's source. The
public preview ``https://t.me/s/<channel>`` shows the latest ~20 posts, ``?before=<post>`` the
ones before them. Two kinds of posts, every group on its own line::

    💡 Графік відключень світла на завтра, 12.12
    1️⃣ черга:
    🔺1.1. 06:00–08:00; 10:00–14:00; 18:00–22:00
    🔺1.2. відключень не заплановано
    …
    💡 Житомир Світло | Графіки відключень

    💡 🔁Оновлено графіки відключень на сьогодні, 11.12
    Зміни для черг: 4.2, 6.1                    (or «усі 12»)
    🔺4.1. 20:00–22:00
    🔺4.2. 20:00–22:00; можливо 22:00–22:30
    …                                            (or «Відключень більше не заплановано.»)

- A day exists only with its «на завтра» post: without one it is not published, whatever
  updates follow.
- An update shows only what has not ended when it is made (groups with nothing left are left
  out), so it changes only the groups «Зміни для черг» names: their outages that ended by the
  time of the post stay, the rest are the update's. Every other group must agree with it on
  definite outages for the rest of the day (one that does not is unknown: a post was missed,
  edited or deleted).
- An outage under way when an update is posted has begun: what the update says of the rest
  of it does not undo that. It keeps the time up to the half-hour the post falls in (posts
  come minutes after a change, and schedules change by the half-hour): on 12.12.2026 a post at
  01:16 dropped the rest of 4.2's 00:00–03:30, and the operator's API showed 00:00–01:00.
- «можливо 21:00–21:30» is a possible outage (Ternopil). Possible outages come and go in every
  group without being named a change: for the rest of the day they are the latest post's.
- Anything outside the template (a line, a time, a group missing from the «на завтра» post or
  from the update that changes it) makes those groups unknown rather than guessed.
- A channel without a schedule post for ``MAX_SILENCE`` has stopped: an error, not "nothing
  published".
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from ..http import Fetcher
from ..models import KYIV, DaySchedule, Outage, at, merge_outages
from ._html import Node, parse_html
from .base import Kind, Provider, fail

URL = "https://t.me/s/{channel}"
GROUPS = tuple(f"{q}.{s}" for q in range(1, 7) for s in (1, 2))
#: How the source is named to users: the channel is not linked or named.
NAME = "неофіційне джерело (Telegram)"
UNRECOGNISED = "Нерозпізнаний графік"
#: An update contradicts what the posts before it add up to.
INCONSISTENT = "Графік у неофіційному джерелі суперечливий"
MAX_POST = 5000
#: Preview pages read at most per fetch: the latest and the ones before it, back to the day's
#: «на завтра» post.
MAX_PAGES = 3
#: The network posts every evening and on every change while schedules apply.
MAX_SILENCE = timedelta(hours=36)

_CHANNEL_RE = re.compile(r"[A-Za-z0-9_]{5,32}")
_NUMBER_RE = re.compile(r"[0-9]{1,12}")
#: Emoji, variation selectors and spaces before the text.
_LEAD = r"[^\w]{0,8}"
_FULL_RE = re.compile(_LEAD + r"Графік відключень світла на завтра, (\d{2})\.(\d{2})")
_UPDATE_RE = re.compile(_LEAD + r"Оновлено графіки відключень на (сьогодні|завтра), (\d{2})\.(\d{2})")
_CHANGES_RE = re.compile(r"Зміни для черг: (усі 12|[1-6]\.[12](?:, [1-6]\.[12]){0,11})")
_NONE_LEFT_RE = re.compile(r"Відключень більше не заплановано\.?")
_QUEUE_RE = re.compile(r"[1-6]️?⃣ черга:")
_GROUP_RE = re.compile(_LEAD + r"([1-6])\.([12])\. (.{1,300})")
_NO_OUTAGES_RE = re.compile(r"відключень не заплановано")
_SPAN_RE = re.compile(r"(можливо )?(\d{2}):(\d{2})[–—-](\d{2}):(\d{2})")
_FOOTER_RE = re.compile(_LEAD + r"[\w' -]{2,40} Світло \| Графіки відключень")


@dataclass(frozen=True)
class City:
    channel: str
    #: How the channel's title starts: "ЖИТОМИР" for «ЖИТОМИР СВІТЛО | Графіки Світла».
    title: str


ZHYTOMYR = City("svetagrafikzhutomur", "ЖИТОМИР")
VINNYTSIA = City("vinnitsa_svetagrafik", "ВІННИЦЯ")
TERNOPIL = City("ternopole_svetagrafik", "ТЕРНОПІЛЬ")
KROPYVNYTSKYI = City("kropivnitskiy_svetagrafik", "КРОПИВНИЦЬКИЙ")


@dataclass(frozen=True)
class Post:
    number: int
    published: datetime
    day: date
    #: «на завтра»: the whole day; otherwise an update.
    full: bool
    #: The groups the post sets: every group for «на завтра», «Зміни для черг» for an update.
    changed: frozenset[str]
    #: Each group line: its outages, or None when they could not be read.
    groups: dict[str, tuple[Outage, ...] | None]
    #: «Відключень більше не заплановано.»: nothing left for anyone.
    none_left: bool = False
    #: Nothing outside the template.
    readable: bool = True


@dataclass(frozen=True)
class Page:
    posts: list[Post]
    #: The number and time of the oldest post of any kind on the page.
    oldest: tuple[int, datetime] | None


def _lines(node: Node) -> list[str]:
    """The text of a post, one line per ``<br>``."""
    parts: list[str] = []
    stack: list[Node | str] = [node]
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            parts.append(item)
        elif item.tag == "br":
            parts.append("\n")
        else:
            stack.extend(reversed(item.children))
    return [" ".join(line.split()) for line in "".join(parts)[:MAX_POST].split("\n")]


def _text(node: Node) -> str:
    return " ".join("".join(_lines(node)).split())


def _day(day: int, month: int, published: datetime, leads: tuple[int, ...]) -> date | None:
    """The day "DD.MM" means, ``leads`` days from when it was posted (no year to guess)."""
    around = published.date()
    for lead in leads:
        candidate = around + timedelta(days=lead)
        if (candidate.day, candidate.month) == (day, month):
            return candidate
    return None


def _outages(day: date, text: str) -> tuple[Outage, ...] | None:
    """"06:00–08:00; можливо 22:00–22:30" or "відключень не заплановано"; None if unreadable."""
    if _NO_OUTAGES_RE.fullmatch(text):
        return ()
    outages = []
    for part in text.split(";"):
        if (m := _SPAN_RE.fullmatch(part.strip())) is None:
            return None
        h1, m1, h2, m2 = (int(m[n]) for n in range(2, 6))
        if h1 > 23 or m1 > 59 or h2 > 24 or m2 > 59 or (h2 == 24 and m2) or (h1, m1) >= (h2, m2):
            return None
        outages.append(Outage(at(day, h1, m1), at(day, h2, m2), possible=m[1] is not None))
    return merge_outages(outages)


def parse_post(lines: list[str], number: int, published: datetime) -> Post | None:
    """A schedule post, or None for anything else (ads, news, a date it cannot be)."""
    text = [line for line in lines if line]
    if not text:
        return None
    rest = text[1:]
    if m := _FULL_RE.fullmatch(text[0]):
        day, full = _day(int(m[1]), int(m[2]), published, (1, 0)), True
    elif m := _UPDATE_RE.fullmatch(text[0]):
        day, full = _day(int(m[2]), int(m[3]), published, (1, 0) if m[1] == "завтра" else (0, -1)), False
    else:
        return None
    if day is None:
        return None
    readable = True
    changed = frozenset(GROUPS)
    if not full:
        changes = _CHANGES_RE.fullmatch(rest[0]) if rest else None
        if changes is None:
            readable = False  # which groups it changes is unknown: all of them
        else:
            rest = rest[1:]
            if changes[1] != "усі 12":
                changed = frozenset(changes[1].split(", "))
    groups: dict[str, tuple[Outage, ...] | None] = {}
    none_left = False
    for line in rest:
        if g := _GROUP_RE.fullmatch(line):
            group = f"{g[1]}.{g[2]}"
            readable &= group not in groups
            groups[group] = _outages(day, g[3])
        elif _NONE_LEFT_RE.fullmatch(line) and not full:
            none_left = True
        elif not (_QUEUE_RE.fullmatch(line) or _FOOTER_RE.fullmatch(line)):
            readable = False
    if none_left and groups:
        readable = False
    return Post(number, published, day, full, changed, groups, none_left, readable)


def parse_channel(markup: str, city: City) -> Page:
    """The schedule posts on one preview page of ``city``'s channel."""
    root = parse_html(markup)
    if root.find(cls="tgme_channel_history") is None:
        fail(f"{city.channel}: not a Telegram channel preview")
    title = root.find(cls="tgme_channel_info_header_title")
    if title is not None and not _text(title).startswith(f"{city.title} СВІТЛО"):
        fail(f"{city.channel}: not the {city.title} channel of the network")
    posts: list[Post] = []
    oldest: tuple[int, datetime] | None = None
    for node in root.find_all("div", cls="tgme_widget_message"):
        channel, _, number = node.attrs.get("data-post", "").rpartition("/")
        body, moment = node.find("div", cls="tgme_widget_message_text"), node.find("time")
        if channel.lower() != city.channel.lower() or not _NUMBER_RE.fullmatch(number) or moment is None:
            continue
        try:
            published = datetime.fromisoformat(moment.attrs.get("datetime", "")).astimezone(KYIV)
        except (ValueError, OverflowError):  # OverflowError: out of range in Kyiv time
            continue
        if oldest is None or int(number) < oldest[0]:
            oldest = (int(number), published)
        if body is not None and (post := parse_post(_lines(body), int(number), published)) is not None:
            posts.append(post)
    return Page(posts, oldest)


def _begun(outages: tuple[Outage, ...], moment: datetime) -> list[Outage]:
    """What had happened of ``outages`` by ``moment``: the ones that ended, and the part of one
    under way up to the half-hour ``moment`` falls in."""
    local = moment.astimezone(KYIV)
    cut = local.replace(minute=local.minute // 30 * 30, second=0, microsecond=0)
    return [o if o.end <= moment else Outage(o.start, cut, o.possible) for o in outages if o.start < cut]


def _definite_after(outages: tuple[Outage, ...], moment: datetime) -> tuple[Outage, ...]:
    """What is left of the definite ``outages`` from ``moment`` on."""
    return merge_outages(Outage(max(o.start, moment), o.end) for o in outages if o.end > moment and not o.possible)


def fold(day: date, posts: list[Post]) -> DaySchedule | None:
    """The day's schedule: its latest «на завтра» post with the updates after it; None without one."""
    posts = sorted(posts, key=lambda p: p.number)
    starts = [n for n, post in enumerate(posts) if post.full]
    if not starts:
        return None
    base = posts[starts[-1]]
    groups: dict[str, tuple[Outage, ...]] = {}
    unknown: dict[str, str] = {}
    for group in GROUPS:
        outages = base.groups.get(group) if base.readable else None
        if outages is None:
            unknown[group] = UNRECOGNISED
        else:
            groups[group] = outages
    for post in posts[starts[-1] + 1 :]:
        moment = post.published
        # Without group lines an update shows nothing to check the other groups against.
        shows_rest = post.readable and (bool(post.groups) or post.none_left)
        for group in GROUPS:
            if group in unknown:
                continue
            if group in post.changed:
                left = () if post.none_left else post.groups.get(group)
                if not post.readable or left is None:
                    del groups[group]
                    unknown[group] = UNRECOGNISED
                    continue
            elif shows_rest:
                left = post.groups.get(group, ())
                # Possible outages come and go without being named a change (Ternopil adds them
                # to every group in the morning); definite ones may not.
                if left is None or _definite_after(left, moment) != _definite_after(groups[group], moment):
                    del groups[group]
                    unknown[group] = INCONSISTENT
                    continue
            else:
                continue
            groups[group] = merge_outages([*_begun(groups[group], moment), *left])
    return DaySchedule(day, posts[-1].published, groups, unknown)


def schedules(posts: list[Post], now: datetime, city: City) -> dict[date, DaySchedule]:
    """Every day's schedule the posts add up to; an error if the channel has gone quiet."""
    if not posts or max(post.published for post in posts) < now - MAX_SILENCE:
        fail(f"{city.channel}: no schedule posts for {MAX_SILENCE.total_seconds() / 3600:g} hours")
    by_day: dict[date, list[Post]] = {}
    for post in {post.number: post for post in posts}.values():
        by_day.setdefault(post.day, []).append(post)
    folded = {day: fold(day, day_posts) for day, day_posts in sorted(by_day.items())}
    return {day: schedule for day, schedule in folded.items() if schedule is not None}


class SvitloNetwork(Provider):
    hosts = frozenset({"t.me"})
    min_interval = 300
    kind = Kind.MIRROR

    def __init__(self, city: City) -> None:
        if not _CHANNEL_RE.fullmatch(city.channel):
            raise ValueError(f"not a Telegram channel name: {city.channel!r}")
        self.city = city

    @property
    def name(self) -> str:
        return NAME

    def __repr__(self) -> str:
        return f"SvitloNetwork({self.city.channel})"

    async def fetch(self, http: Fetcher, now: datetime) -> dict[date, DaySchedule]:
        today = now.astimezone(KYIV).date()
        url = URL.format(channel=self.city.channel)
        page = await asyncio.to_thread(parse_channel, (await http.get(url)).text(), self.city)
        posts = page.posts
        for _ in range(MAX_PAGES - 1):
            # Today's «на завтра» post is from yesterday or today: earlier pages cannot have it.
            if page.oldest is None or any(p.full and p.day == today for p in posts):
                break
            number, published = page.oldest
            if published < datetime.combine(today - timedelta(days=1), time(), KYIV):
                break
            resp = await http.get(url, params={"before": str(number)})
            page = await asyncio.to_thread(parse_channel, resp.text(), self.city)
            posts = page.posts + posts
        found = await asyncio.to_thread(schedules, posts, now, self.city)
        return {day: s for day, s in found.items() if today <= day <= today + timedelta(days=1)}
