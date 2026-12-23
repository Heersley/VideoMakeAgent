"""The whole library as one page on this computer, for its owner to read and decide. Changes nothing.

An optional page.json beside the database gives the films their names and adds the Director's advice:
{"names": {"demo": "《样片》"}, "advice": {"2": {"choice": "底线", "why": "..."}, "9": {"drop": ["..."], "why": "..."}}}
"""

from collections import Counter
from datetime import datetime, timezone
from html import escape
from pathlib import Path

from creative_library import consent
from creative_library.catalog import read_json
from creative_library.memory import recall

CLASSES = dict(consent.LEVELS.values()) | {"撤回": "不再生效，历史仍保留"}
DROP = "删掉划线部分"
OTHERS = {"experience": "经验", "feedback": "反馈", "inference": "推断"}  # in the order of the chart's colours


def everything(db):
    found = []
    while more := recall(db, limit=100, offset=len(found)):
        found += more
    return found


def date(moment):
    return f"{moment.year} 年 {moment.month} 月 {moment.day} 日"


def day(note):
    return date(datetime.fromisoformat(note["created"]).replace(tzinfo=timezone.utc).astimezone())


def source(note):
    return f"<details><summary>出处</summary><p>{escape(note['source'])}</p></details>"


def pick(note, options):
    radios = "".join(
        f'<label><input type="radio" name="n{note["id"]}" value="{o}"><span>{o}</span></label>' for o in options
    )
    return f'<fieldset class="pick" aria-label="第 {note["id"]} 条归到哪一类">{radios}</fieldset>'


def preference(note, advice, name):
    """One preference, with choices when the Director has said where it belongs."""
    say = advice.get(str(note["id"]))
    head = f'<p class="meta">第 {note["id"]} 条 · {escape(name(note["scope"]))} · {day(note)}</p><p class="body">{escape(note["body"])}</p>'
    if not say:
        return f'<article class="item">{head}{source(note)}</article>'
    wording = ""
    if new := say.get("wording"):
        wording = f'<label class="wording">建议改成（可以直接改）<textarea rows="2" data-now="{escape(note["body"])}">{escape(new)}</textarea></label>'
    return (
        f'<article class="item" data-id="{note["id"]}" data-advice="{escape(say["choice"])}">{head}'
        f'<p class="why">我会归到<b>{escape(say["choice"])}</b>。{escape(say["why"])}</p>{wording}{pick(note, CLASSES)}{source(note)}</article>'
    )


def preferences(notes, advice, name):
    """By how far they bind. Those nobody has sorted yet come first."""
    if not notes:
        return ""
    asked = any(str(n["id"]) in advice for n in notes)
    classes = "".join(f"<dt>{k}</dt><dd>{v}</dd>" for k, v in CLASSES.items())
    groups = {}
    for n in sorted(notes, key=lambda n: (n["scope"] != "*", n["scope"], n["id"])):
        groups.setdefault(n["level"], []).append(preference(n, advice, name))
    shown = ""
    for level in filter(groups.get, (None, *consent.LEVELS)):
        title = consent.LEVELS[level][0] if level else "还没分类"
        meaning = f'<p class="meta">{CLASSES[title]}</p>' if level and not asked else ""
        shown += f"<h3>{title}，{len(groups[level])} 条</h3>{meaning}{''.join(groups[level])}"
    return (
        f"<section><h2>{'请你定：' if asked else ''}偏好，{len(notes)} 条</h2>"
        + (f'<dl class="classes">{classes}</dl>' if asked else "")
        + f"{shown}</section>"
    )


def revision(note, say):
    """A record from which the Director would drop some sentences."""
    body = escape(note["body"])
    for part in map(escape, say["drop"]):
        if body.count(part) != 1:
            raise ValueError(f"page.json: the sentence to drop is not in record {note['id']}")
        body = body.replace(part, f"<del>{part}</del>")
    return (
        f'<article class="item" data-id="{note["id"]}" data-advice="{DROP}"><p class="meta">第 {note["id"]} 条 · {day(note)}</p>'
        f'<p class="body">{body}</p>{pick(note, (DROP, "保持原样"))}{source(note)}</article>'
    )


def revisions(notes, advice):
    changed = [n for n in notes if "drop" in advice.get(str(n["id"]), {})]
    if not changed:
        return ""
    return (
        f'<section><h2>请你定：想改写的经验，{len(changed)} 条</h2>'
        '<p class="lede">经验应该只记发生过什么。这几条里夹着规矩，我想删掉划线的部分，把判断留给以后的 Director。</p>'
        + "".join(revision(n, advice[str(n["id"])]) for n in changed)
        + "</section>"
    )


def overview(notes, name):
    """How many records of each kind every film has left. A row is also a filter for the list below it."""
    films = {}
    for n in notes:
        films.setdefault(n["scope"], Counter())[n["kind"]] += 1
    order = sorted(films, key=lambda s: -films[s].total())
    longest = films[order[0]].total()

    def bar(scope):
        c = films[scope]
        parts = "".join(
            f'<i class="{k}" data-n="{c[k]}" data-name="{label}" style="width:{c[k] / longest:.2%}"></i>'
            for k, label in OTHERS.items() if c[k]
        )
        return (
            f'<button type="button" class="bar" value="{escape(scope)}" aria-pressed="false"><span>{escape(name(scope))}</span>'
            f'<span class="track">{parts}</span><span class="total">{c.total()}</span></button>'
        )

    def row(scope):
        c = films[scope]
        return f"<tr><th>{escape(name(scope))}</th>{''.join(f'<td>{c[k]}</td>' for k in OTHERS)}<td>{c.total()}</td></tr>"

    legend = "".join(f'<span><span class="key {k}"></span>{label}</span>' for k, label in OTHERS.items())
    head = "".join(f"<th>{label}</th>" for label in OTHERS.values())
    chart = (
        f'<div class="legend">{legend}</div>{"".join(map(bar, order))}<details><summary>看具体数字</summary>'
        f'<table><tr><th>作品</th>{head}<th>合计</th></tr>{"".join(map(row, order))}</table></details>'
    )
    return chart, '<option value="">全部作品</option>' + "".join(
        f'<option value="{escape(s)}">{escape(name(s))}</option>' for s in order
    )


def records(notes, name):
    if not notes:
        return ""
    chart, films = overview(notes, name)
    kinds = "".join(
        f'<button type="button" value="{k}" aria-pressed="true"><span class="key {k}"></span>{label}</button>' for k, label in OTHERS.items()
    )
    listed = "".join(
        f'<article class="record" data-kind="{n["kind"]}" data-film="{escape(n["scope"])}">'
        f'<p class="meta"><span class="key {n["kind"]}"></span>{OTHERS[n["kind"]]} · {escape(name(n["scope"]))} · 第 {n["id"]} 条 · {day(n)}</p>'
        f'<p class="body">{escape(n["body"])}</p>{source(n)}</article>'
        for n in sorted(notes, key=lambda n: -n["id"])
    )
    return (
        f'<section><h2>经验、反馈和推断，{len(notes)} 条</h2><p class="lede">点一行，下面就只看这部作品。</p>{chart}'
        f'<div class="filters"><select id="film" aria-label="作品">{films}</select>{kinds}'
        '<input type="search" id="find" placeholder="搜索文字" aria-label="搜索文字"></div>'
        f'<p class="count" aria-live="polite"></p>{listed}</section>'
    )


def drafts(waiting):
    if not waiting:
        return ""
    shown = "".join(f'<article class="item"><p class="body">{escape(consent.describe(d))}</p></article>' for d in waiting)
    return f"<section><h2>等你确认的草稿，{len(waiting)} 份</h2>{shown}</section>"


def write(root, db):
    """Writes the page beside the database and returns its path."""
    side = Path(root) / "page.json"
    extra = read_json(side) if side.is_file() else {}
    names, advice = extra.get("names", {}), extra.get("advice", {})

    def name(scope):
        return "所有作品" if scope == "*" else names.get(scope, scope)

    notes, now = everything(db), datetime.now()
    prefs = [n for n in notes if n["kind"] == "preference"]
    others = [n for n in notes if n["kind"] != "preference"]
    parts = {
        "INTRO": f'<p class="lede">共 {len(notes)} 条记录，来自我们做过的片子。开工时 Director 会看到全部偏好和类别：底线必须遵守，方向和建议怎么用由它决定。经验、反馈和推断，它想查时再查。</p>'
        f'<p class="lede meta">读取于 {date(now)} {now:%H:%M}。这一页只在这台电脑上，没有上传。</p>',
        "DRAFTS": drafts(consent.waiting(root)),
        "PREFERENCES": preferences(prefs, advice, name),
        "REVISIONS": revisions(others, advice),
        "RECORDS": records(others, name),
    }
    html = Path(__file__).with_name("page.html").read_text(encoding="utf-8")
    for key, value in parts.items():
        html = html.replace(f"<!--{key}-->", value)
    out = Path(root) / "创作库.html"
    out.write_text(html, encoding="utf-8")
    return out
