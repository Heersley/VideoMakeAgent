"""Build a private, local-only review index from audited answers."""
import sys
from pathlib import Path
from html import escape
from audit_trials import audit
from study import read

LABELS = {"A": "共享 A · 交付", "2B": "002 B · 视觉与创意", "2C": "002 C · 参考水准",
          "2D": "002 D · 理解数学", "2E": "002 E · 手机阅读", "3B": "003 B · 去掉抖音",
          "3C": "003 C · 数学动画", "4B": "004 B · 每三秒", "4C": "004 C · 固定加密",
          "4D": "004 D · 自主选窗"}

HEAD = """<!doctype html><html lang="zh-CN"><meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Critic 实验手记 · 002–004</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f6f5f0;color:#162c39;font:16px/1.7 system-ui,"Microsoft Yahei",sans-serif}
main{max-width:1250px;margin:3vw auto;padding:0 3vw}h1{font-size:clamp(24px,3vw,36px);margin:6px 0}
h2{font-size:19px;margin:0}small,summary{color:#486273}header{border-top:4px solid #154658;padding:15px 0}
section{display:grid;grid-template-columns: 48% 1fr;gap:2vw;align-items:start}
table,article{background:white;border-radius:12px}table{width:100%;table-layout:fixed;padding:8px}
th{width:39%;text-align:left;font-weight:500;font-size:14px;padding-left:7px}
td{text-align:center;font-size:14px}button{font:inherit;display:block;width:100%;padding:7px 1px;
border:2px solid transparent;border-radius:6px;cursor:pointer;color:#34404c}
.f1{background:#ffe5bd;color:#784100}.f2{background:#c4eddf;color:#105644}
button:hover,button[aria-pressed=true]{border-color:#142b42;font-weight:700}
article{padding:22px;overflow-wrap:anywhere}p{white-space:pre-wrap;margin:12px 0}
details{padding:8px 0;border-top:1px solid #ddd}summary{cursor:pointer}a{color:#10654d}
img{width:100%;display:block}footer{margin:18px 0}span{padding:3px 7px;border-radius:4px}
@media(max-width:840px){section{display:block}article{margin-top:16px}table{padding:2px}th,td{font-size:12px}}
</style><main><header><small>VideoMakeAgent　 /　 PHASE 0　 /　 002–004</small>
<h1>同一对作品，换个问题会怎么选？</h1>
<span class="f1">第一版 · 68 秒竖屏</span>　<span class="f2">第二版 · 168 秒横屏</span>
<p>点击任一格查看原文和附件。正序先放第一版，反序先放第二版。数字表示第几次重复。</p></header>
<section><table><thead><tr><th>条件</th><td>正 1</td><td>反 1</td><td>正 2</td><td>反 2</td></tr></thead><tbody>"""
TAIL = """</section><footer><small>本机私有资料 · 四次观察共用一对作品。三项实验共用同一行 A。所有输入均为静帧，未启用音频组。</small></footer></main>
<script>
const buttons = [...document.querySelectorAll("button")];
function display(btn){
 buttons.forEach(b=>{
   const active=b===btn;
   b.setAttribute("aria-pressed",String(active));
   document.getElementById(b.value).hidden=!active;
 });
}
buttons.forEach(b=>b.onclick=()=>display(b));
display(buttons[0]);
</script></html>"""


def card(batch, row):
    rid = row["id"]
    base = Path("runs") / rid
    folder = base / "final"
    retried = bool(row["final"]["failures"])
    result = folder / ("retry" if retried else "answer")
    body = (batch / result / "raw.md").read_text(encoding="utf8")
    text = (batch / result / "prompt.txt").read_text(encoding="utf8")
    order = "第二版、第一版" if row["reverse"] else "第一版、第二版"
    sub = " · 首次因额度中断，补跑" if retried else ""
    slots = "反" if row["reverse"] else "正"
    html = f"""<article id="r{rid}" hidden>
    <h2>{LABELS[row['key']]}　{slots} {row['rep']}</h2>
    <small>{rid} · C1、C2 依次为{order}{sub}</small>
    <p>{escape(body)}</p><details><summary>完整任务</summary><p>{escape(text)}</p></details>"""
    if "starts" in row:
        for i, (label, start) in enumerate(row["starts"].items()):
            src = (base / "extra" / f"{i}.jpg").as_posix()
            html += f'<details><summary>{label} 自主复看 · {start} 至 {start+4} 秒</summary><a href="{src}"><img loading="lazy" alt="复看帧" src="{src}"></a></details>'
    html += '<details><summary>按输入顺序查看全部附件</summary>'
    for i, item in enumerate(read(batch / folder / "attachments.json")):
        url = (folder / "packet" / item["name"]).as_posix()
        html += f'<a href="{url}">第 {i+1} 页</a>　'
    return html + "</details></article>"


def build(batch):
    rows = audit(batch)
    table, cards = [], []
    for key, label in LABELS.items():
        table.append(f"<tr><th>{label}</th>")
        for row in (r for r in rows if r["key"] == key):
            name = {1: "第一版", 2: "第二版"}.get(row["film"], row["film"])
            table.append(f'<td><button class="f{row["film"]}" value="r{row["id"]}">{name}</button></td>')
            cards.append(card(batch, row))
        table.append("</tr>")
    (batch / "index.html").write_text(HEAD + "".join(table) + "</tbody></table>" +
                                     "".join(cards) + TAIL, encoding="utf8")


if __name__ == "__main__":
    build(Path(sys.argv[1]).resolve())
